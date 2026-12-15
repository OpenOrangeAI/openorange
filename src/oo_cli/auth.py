"""Browser authorization and noninteractive token import for a Sunport."""

from __future__ import annotations

import hashlib
import json
import os
from secrets import token_hex
import shlex
import socket
import sys
import time
from urllib.parse import urlsplit
import webbrowser

from . import credentials, old_names, transport
from .display import printable
from .errors import CliError
from . import managed

CLIENT_NAME = "OO CLI"
# Agent tools that mark the commands they run (the variables @vercel/detect-agent reads), by the name a
# person knows them by.
AGENT_TOOLS = (
    (("CLAUDECODE", "CLAUDE_CODE"), "Claude Code"),
    (("CODEX_SANDBOX", "CODEX_CI", "CODEX_THREAD_ID"), "Codex"),
    (("GEMINI_CLI",), "Gemini CLI"),
    (("OPENCODE_CLIENT",), "OpenCode"),
    (("CURSOR_AGENT",), "Cursor"),
)


def client_name() -> str:
    """Who asks to sign in: the agent tool running oo, when it marks its commands. The Sunport's approval page
    shows it, and the sign-in keeps it as its name, with the computer's (sign_in_name)."""
    for variables, tool in AGENT_TOOLS:
        if any(os.environ.get(variable) for variable in variables):
            return tool
    return CLIENT_NAME


def request(origin: str, method: str, path: str, *, token: str | None = None, body: dict | None = None,
            sensitive: str | tuple[str, ...] | None = None, headers: tuple[str, ...] = (), held_seconds: int = 0,
            max_response_bytes: int = 128 * 1024, max_body_bytes: int = transport.DEFAULT_MAX_BODY_BYTES,
            max_time_seconds: int = 30) -> dict:
    """`held_seconds` is how long the Sunport may hold its answer (jobs.HELD_SECONDS): oo waits for it as long."""
    try:
        raw = transport.run_buffered(transport.Request(
            method=method, path=path, base_url=origin, token=token, json_value=body, headers=headers,
            timeout_seconds=max(transport.DEFAULT_TIMEOUT_SECONDS, held_seconds), max_time_seconds=max(max_time_seconds, held_seconds),
            max_response_bytes=max_response_bytes, max_body_bytes=max_body_bytes,
        ))
    except transport.RequestFailure as exc:
        secrets = (sensitive,) if isinstance(sensitive, str) else sensitive or ()
        if any(transport.contains_secret(json.dumps(exc.details).encode(), secret) for secret in secrets):
            raise CliError("api_secret_output_rejected", "Authentication response reflected a credential.") from None
        raise
    if not raw:
        return {}
    try:
        value = transport.decode_json(raw)
        if not isinstance(value, dict):
            raise ValueError
        return value
    except (ValueError, UnicodeError):
        raise CliError("invalid_response", "The API returned an invalid authentication response.") from None


def run(args) -> int:
    if args.auth_command == "login":
        if managed.injected():
            raise CliError("runtime_login_forbidden", "Managed agents use their provisioned credential; interactive login is unavailable in this runtime.")
        selected = getattr(args, "sunport", None)
        app = getattr(args, "app", None)
        if app and (selected or args.with_token or getattr(args, "token_file", None)):
            raise CliError("invalid_arguments", "Choose App sign-in or an explicit Sunport/token, not both.")
        use_app = bool(app) or not (selected or os.environ.get("OPENORANGE_API_URL") or args.with_token or getattr(args, "token_file", None))
        person = getattr(args, "person", None)
        if person and (use_app or args.with_token or getattr(args, "token_file", None)):
            raise CliError("invalid_arguments", "--person asks that person to approve a sign-in to --sunport; "
                                                "it takes no App sign-in or token.")
        new = moved_from = None
        if use_app:
            target, value, new = app_login(app or "https://app.openorange.ai", no_browser=args.no_browser)
        elif args.with_token:
            target = credentials.selected_origin(selected)
            value = credentials.token(sys.stdin.read(4097).rstrip("\r\n"))
        elif getattr(args, "token_file", None):
            target = credentials.selected_origin(selected)
            value = credentials.resolve(target, args.token_file).token
        else:
            moved_from = credentials.selected_origin(selected)
            target, value, new = device_login(moved_from, no_browser=args.no_browser, person=person, name=args.name)
        identity, failure = check(target, value)
        saved = credentials.save(target, value, insecure_storage=args.insecure_storage, name=args.name,
                                 verified=failure is None, moved_from=moved_from)
        current = saved["current"]
        if current != saved["profile"] and (old := refused(current)) is not None:
            # The current login's Sunport refuses it, so this one takes over. A renamed Sunport's old address redirects
            # to its new one: there it is the same Sunport, and the person's login keeps its name rather than become two.
            moved = not args.name and credentials.profile_for(old) == current and moved_to(old) == target
            saved = {**credentials.supersede(current, saved["profile"], moved=moved), "refused": current}
        line = signed_in(target, identity, new, saved)
        if failure is not None:
            line += (f"\nNot verified yet: {reason(failure)} when oo checked this login. It is saved; your next oo "
                     "command checks it, and removes it if the Sunport refuses it.")
        print(line, file=sys.stderr)
        print(json.dumps({**credentials.sunport_keys(target), "sunport_name": identity.get("sunport_name"),
                          **({} if new is None else {"new_sunport": new}), "principal": identity.get("principal"),
                          "storage": saved["storage"], "profile": saved["profile"], "current": saved["current"],
                          **({} if failure is None else {"verified": False})}))
        return 0
    if args.auth_command == "use":
        print(json.dumps(credentials.use(args.profile) if args.profile else credentials.profiles()))
        return 0
    if args.auth_command == "logout" and managed.injected():
        raise CliError("runtime_logout_forbidden", "Managed agents keep their provisioned credential; an administrator revokes it.")
    credential = credentials.resolve(getattr(args, "sunport", None), getattr(args, "token_file", None))
    if args.auth_command == "status":
        identity = request(credential.origin, "GET", "/api/v1/auth/me", token=credential.token)
        print(json.dumps({**credentials.sunport_keys(credential.origin), "source": credential.source,
                          **({"profile": credential.profile} if credential.profile else {}), **identity}))
        return 0
    person = credentials.profile_for(credential.origin) if credential.profile else None
    if person and person != credential.profile:
        # Signing the agent out would end its connection: a person who means themselves chooses their login first.
        raise CliError("login_choice_required", "oo acts as the agent here; to sign out as yourself, run "
                                                f"oo auth use {shlex.quote(person)} first. oo disconnect ends the agent.")
    try:
        request(credential.origin, "DELETE", "/api/v1/auth/session", token=credential.token)
    except transport.RequestFailure as exc:
        if exc.details.get("status") != 401:
            raise
    result = {**credentials.sunport_keys(credential.origin), "logged_out": True}
    if credential.source in {"file", "keychain"} and not getattr(args, "token_file", None):
        # Which saved login later commands use now, if any is left.
        result["current"] = credentials.forget(credential.profile)
    print(json.dumps(result))
    return 0


def signed_in(target: str, identity: dict, new: bool | None, saved: dict) -> str:
    """Which Sunport the login is for, by its name and address, whether it was just made, and what stays current."""
    name, principal = identity.get("sunport_name"), identity.get("principal")
    who = principal.get("display_name") if isinstance(principal, dict) else None
    line = f"Signed in to {printable(name)} ({target})" if isinstance(name, str) and name else f"Signed in to {target}"
    line += f" as {printable(who)}" if isinstance(who, str) and who else ""
    line += {True: ": a new Sunport.", False: ": an existing Sunport."}.get(new, ".")
    # Whom oo acts as with a person's login: that person, never an agent of its own (which gets messages).
    if isinstance(principal, dict) and principal.get("kind") == "user":
        line += ("\noo works as you here: what it does is done as you, with your access, and no messages come to it. "
                 "An agent of its own connects with an invite code (oo connect).")
    if saved.get("refused") == saved["profile"]:
        line += (f"\nThis login replaces {saved['profile']}, your login at the Sunport's old address, which it no "
                 "longer takes, and is current under that name.")
    elif saved.get("refused"):
        line += f"\nThe Sunport of {saved['refused']}, the current login, no longer takes it, so this one is current now."
    elif saved["current"] != saved["profile"]:
        line += (f"\nThe current Sunport is still {saved['current']}; switch with: "
                 f"oo auth use {shlex.quote(saved['profile'])}")
    return line


def refused(name: str) -> str | None:
    """The address of the saved login `name`, when its Sunport no longer takes it: a 401 to one cheap read. Any other
    answer or none (a network failure), or a login this shell can't read, proves nothing. oo asks for at most 5
    seconds: a read nothing answers goes out again for 30 (transport._RESEND_SECONDS), which a current Sunport that
    is gone would add to every login."""
    try:
        credential = credentials.profile_credential(name)
        request(credential.origin, "GET", "/api/v1/auth/me", token=credential.token, max_time_seconds=5)
    except transport.RequestFailure as exc:
        return credential.origin if exc.details.get("status") == 401 else None
    except CliError:
        return None
    return None


def lasting(seconds: int) -> str:
    """How long a code lasts, from the lifetime the App or the Sunport gave it."""
    minutes = seconds // 60
    return f"{minutes} minutes" if minutes > 1 else "a minute" if minutes else f"{seconds} seconds"


def unanswered(exc: transport.RequestFailure) -> bool:
    """Nothing came from the Sunport or the App itself: a timeout, a refused or dropped connection, a proxy that
    failed, or a gateway's 502, 503 or 504."""
    return exc.code in {"api_request_timeout", "api_connection_failed", "api_proxy_failed"} or transport.restarting(exc)


def reason(exc: transport.RequestFailure) -> str:
    if exc.code == "api_proxy_failed":
        return f"the proxy {exc.details['proxy']} failed"
    return {"api_request_timeout": "the request timed out", "api_connection_failed": "the connection failed"}.get(
        exc.code, f"a gateway answered {exc.details.get('status')}")


def network_error(target: str, exc: transport.RequestFailure, then: str) -> CliError:
    """A network failure as its own error, never a denial: what failed on the way to target, and what to do."""
    if exc.code == "api_proxy_failed":
        return CliError("proxy_failed", f"{exc.details['message']} {then}", proxy=exc.details["proxy"])
    return CliError("network_failed", f"oo could not reach {target}: {reason(exc)}. {then}", cause=exc.code)


def start(target: str, path: str, body: dict) -> dict:
    try:
        return request(target, "POST", path, body=body)
    except transport.RequestFailure as exc:
        if unanswered(exc):
            raise network_error(target, exc, "Nothing was approved yet; check the connection and run oo login again.") from None
        raise


def check(target: str, value: str) -> tuple[dict, transport.RequestFailure | None]:
    """Who the credential signs in as; or nothing and the network failure that kept the Sunport from answering. A
    login is saved unverified then, rather than lost (credentials.save), and its first answer settles it."""
    try:
        return request(target, "GET", "/api/v1/auth/me", token=value), None
    except transport.RequestFailure as exc:
        if exc.details.get("status") == 401:
            raise CliError("login_rejected", f"{target} rejected this credential, so oo saved nothing: check it, or "
                                             "sign in with oo login.", status=401) from None
        if unanswered(exc):
            return {}, exc
        raise


def poll(target: str, path: str, code: str, *, expiry: int, interval: int, denied: str, expired: str,
         held: dict | None = None) -> dict:
    """The approved answer for a device code, asked for every interval while the code lasts.

    A request nobody answered (unanswered) is asked again at the next turn: the server redeems a code once, so asking
    again never redeems it twice. The lost answer may have been the approval: `held`, the hash of a secret oo keeps,
    lets the Sunport tell it again without a secret. A Sunport from before refuses `held` (invalid_request) and is
    asked without it; its expired_token after a lost answer says that answer is gone.
    """
    deadline = time.monotonic() + expiry
    lost = None
    while time.monotonic() < deadline:
        time.sleep(min(interval, max(0, deadline - time.monotonic())))
        if time.monotonic() >= deadline:
            break
        try:
            return request(target, "POST", path, body={"device_code": code, **(held or {})}, sensitive=code)
        except transport.RequestFailure as exc:
            body = exc.details.get("body")
            error = body.get("error") if isinstance(body, dict) else None
            if exc.details.get("status") == 400 and error in {"authorization_pending", "slow_down"}:
                lost = None
                if error == "slow_down":
                    interval = min(60, interval + 5)
                continue
            if exc.details.get("status") == 400 and error == "invalid_request" and held:
                # Such a Sunport took nothing for a poll with `held`, a lost one included.
                held, lost = None, None
                continue
            if error == "expired_token" and lost is not None:
                raise CliError("approval_answer_lost", f"{target} no longer accepts this code: its answer to your "
                                                       f"approval was lost ({reason(lost)}), or the code ran out. "
                                                       "Run oo login again.") from None
            if error in {"access_denied", "expired_token"}:
                raise CliError(error, denied) from None
            if not unanswered(exc):
                raise
            if lost is None:
                print(f"No answer from {target}: {reason(exc)}. oo keeps asking while the code lasts; Ctrl-C stops.",
                      file=sys.stderr)
            lost = exc
    if lost is not None:
        raise network_error(target, lost, f"The code ran out meanwhile. {expired}")
    raise CliError("expired_token", expired)


def sign_in_name() -> str:
    """The sign-in's name: who asks and the computer it runs on, so a person's sign-ins tell their computers apart
    and the messages one sends say where they came from. The Sunport takes up to 100 characters."""
    host = socket.gethostname().strip()
    return f"{client_name()} on {host}"[:100] if host else client_name()


def device_login(target: str, *, no_browser: bool, person: str | None = None,
                 name: str | None = None) -> tuple[str, str, bool | None]:
    """With person, the Sunport also asks that person, by their sign-in email or person ID, with a card in Settings >
    Approvals and their chat with Clem, which they approve with the code shown here. It answers the same whether or
    not they have a login there. oo asks them once it knows where it signs in (followed), in the request whose code it
    shows: the Sunport keeps one card waiting for a person from each terminal address, so one asked for before would
    be the card they get, with a code oo never shows. A Sunport from before such cards refuses person
    (invalid_request), and the link below is the way to approve. A `name` (--name) another login keeps is refused once
    oo knows where it signs in, before anyone is asked or the code is shown, so nobody approves a sign-in oo couldn't
    keep. Returns the address signed in to, which is not target where the Sunport moved (followed), the credential and
    whether it is a new Sunport."""
    body = {"client_name": sign_in_name()}
    device = start(target, "/api/v1/auth/device", body)
    moved_from, target = target, followed(target, device)
    credentials.check_name(target, name, moved_from=moved_from)
    # oo finishes only with a code target itself gave it: a moved Sunport's old address may pass on another's.
    own = target == moved_from
    if person:
        try:
            device, own = start(target, "/api/v1/auth/device", {**body, "person": person}), True
        except transport.RequestFailure as exc:
            answer = exc.details.get("body")
            if exc.details.get("status") != 400 or not isinstance(answer, dict) \
                    or answer.get("error") != "invalid_request":
                raise
            print(f"{target} doesn't send sign-in cards yet, so nobody is asked: open the link below.", file=sys.stderr)
    if not own:
        device = start(target, "/api/v1/auth/device", body)
    asked = person if device.get("asked") is True else None
    return target, *finish_device_login(target, device, no_browser=no_browser, asked=asked)


def followed(target: str, device: dict) -> str:
    """Where to sign in: target, or the new address of the Sunport that was at target, where the Sunport vouches for
    its move. A renamed Sunport's API keeps answering at its old address and gives its sign-in page at its new one.
    The old address redirects its pages there (moved_to), and the new address knows the device code the old one gave.
    That code may be one the new address issued and the old one only passed on, so device_login never finishes with
    it: it asks the new address for a code of its own. A page on a host the old address doesn't redirect to is left to
    device_details, which refuses it."""
    verification = device.get("verification_uri_complete") or device.get("verification_uri")
    parsed = urlsplit(verification) if isinstance(verification, str) else None
    try:
        link = credentials.origin(f"{parsed.scheme}://{parsed.netloc}") if parsed else target
    except CliError:
        return target
    if link == target or moved_to(target) != link:
        return target
    code = device_details(link, device)[0]
    try:
        request(link, "POST", "/api/v1/auth/device/token", body={"device_code": code}, sensitive=code)
    except transport.RequestFailure as exc:
        body = exc.details.get("body")
        if exc.details.get("status") == 400 and isinstance(body, dict) \
                and body.get("error") in {"authorization_pending", "slow_down"}:
            print(f"{target} moved to {link}, the same Sunport: oo signs in there and uses that address from now on.",
                  file=sys.stderr)
            return link
        if unanswered(exc):
            raise network_error(link, exc, "Nothing was approved; run oo login again.") from None
    raise CliError("sunport_move_unconfirmed", f"{target} redirects to {link}, but {link} doesn't know this sign-in, so "
                                               "it isn't the same Sunport; nothing was approved.", sunport=link)


def device_details(target: str, device: dict) -> tuple[str, str, str, int, int]:
    code = device.get("device_code")
    user_code = device.get("user_code")
    verification = device.get("verification_uri_complete") or device.get("verification_uri")
    expiry, interval = device.get("expires_in"), device.get("interval", 5)
    if (
        not isinstance(code, str) or not 16 <= len(code) <= 4096
        or not isinstance(user_code, str) or not 1 <= len(user_code) <= 100
        or any(ord(char) < 32 or ord(char) > 126 for char in user_code)
        or not isinstance(verification, str) or len(verification) > 4096
        or any(ord(char) < 33 or ord(char) > 126 for char in verification)
        or not isinstance(expiry, int) or isinstance(expiry, bool) or not 1 <= expiry <= 3600
        or not isinstance(interval, int) or isinstance(interval, bool) or not 1 <= interval <= 60
    ):
        raise CliError("invalid_device_response", "The API returned invalid device authorization details.")
    parsed = urlsplit(verification)
    link = credentials.origin(f"{parsed.scheme}://{parsed.netloc}")
    if link != target or code in verification:
        raise CliError("invalid_device_response", "Device authorization must stay on the selected Sunport.")
    return code, user_code, verification, expiry, interval


def moved_to(target: str) -> str | None:
    """Where the Sunport at target says it now is: the origin its own address redirects to, if it redirects."""
    try:
        transport.run_buffered(transport.Request(method="GET", path="/", base_url=target, timeout_seconds=10,
                                                 max_time_seconds=15))
    except transport.RequestFailure as exc:
        return exc.details.get("location") if exc.code == "api_redirect_denied" else None
    except CliError:
        return None
    return None


def finish_device_login(target: str, device: dict, *, no_browser: bool, browser_already_open: bool = False,
                        asked: str | None = None) -> tuple[str, bool | None]:
    """The Sunport's credential, and whether this sign-in took its owner's seat, which a new Sunport's first one does
    (None from a Sunport that doesn't say). asked: the person the Sunport asks with a card, as device_login named
    them."""
    code, user_code, verification, expiry, interval = device_details(target, device)
    print(f"Open {verification}\nEnter code: {user_code}\nThe code lasts {lasting(expiry)}; "
          "if it runs out, sign in again.", file=sys.stderr)
    if asked:
        print(f"A card asks {asked} too, if they sign in there: in Settings > Approvals and their chat with Clem. "
              f"They approve it in Settings > Approvals with the code {user_code}.", file=sys.stderr)
    if not no_browser and not browser_already_open:
        webbrowser.open(verification)
    # oo makes the session's secret and sends only its hash, so the Sunport can tell an approval whose answer was lost
    # again without ever sending a secret.
    secret = "oo_" + token_hex(24)
    held = {"token_sha256": hashlib.sha256(secret.encode()).hexdigest(), "token_prefix": secret[3:11]}
    result = poll(target, "/api/v1/auth/device/token", code, expiry=expiry, interval=interval, held=held,
                  denied="Device authorization was denied or expired.",
                  expired="Device authorization expired; run oo auth login again.")
    if not isinstance(result.get("token_type", "bearer"), str) or result.get("token_type", "bearer").lower() != "bearer":
        raise CliError("invalid_device_response", "Unsupported device credential type.")
    new = result.get("new_sunport")
    # A Sunport from before held secrets sends its own.
    return credentials.token(result.get("access_token", secret)), new if isinstance(new, bool) else None


def app_login(app: str, *, no_browser: bool) -> tuple[str, str, bool | None]:
    """The App selects a Sunport; only that Sunport issues our credential."""
    target = credentials.origin(app)
    # The App takes only this name.
    pending = start(target, "/api/cli/device", {"client_name": CLIENT_NAME})
    secret, user_code, verification, expiry, interval = device_details(target, pending)
    print(f"Open {verification}\nEnter code: {user_code}\nSign in or create your account, then choose a Sunport.\n"
          f"The code lasts {lasting(expiry)}, a new Sunport's setup included; if it runs out, run oo login again.",
          file=sys.stderr)
    opened = False
    if not no_browser:
        opened = bool(webbrowser.open(verification))
    # The App tells its answer again when asked again, so a lost one costs a turn.
    result = poll(target, "/api/cli/device/poll", secret, expiry=expiry, interval=interval,
                  denied="App sign-in was cancelled or expired; run oo login again.",
                  expired="App sign-in expired; run oo login again.")
    sunport, device = old_names.read(result, "sunport"), result.get("device")
    if not isinstance(sunport, str) or not isinstance(device, dict):
        raise CliError("invalid_device_response", "The App returned invalid Sunport details.")
    sunport = credentials.origin(sunport)
    parsed_app, parsed_sunport = urlsplit(target), urlsplit(sunport)
    if parsed_app.scheme == "https" and parsed_sunport.scheme != "https":
        raise CliError("invalid_device_response", "The App must select an HTTPS Sunport.")
    # The App is explicitly trusted for discovery, never for a Sunport
    # access token. Validate the new origin and public device challenge,
    # then poll that Sunport directly under its existing consent rules.
    device_details(sunport, device)
    print(f"Sunport: {sunport}\nApprove OO CLI access in your browser.", file=sys.stderr)
    value, new = finish_device_login(sunport, device, no_browser=no_browser, browser_already_open=opened)
    return sunport, value, new
