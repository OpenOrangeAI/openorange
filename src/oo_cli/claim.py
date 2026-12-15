"""Keep the current trial through email verification, with saved retry state."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
import re
import secrets
import sys
from urllib.parse import quote
from uuid import UUID
import webbrowser

from . import auth, credentials, old_names, portable, transport, trial
from .errors import CliError
from .keychain import Keychain
from .pow import solve_pow
from . import managed


def call(origin: str, path: str, *, token: str | None = None, body: dict | None = None, method="POST",
         headers: tuple[str, ...] = ()) -> dict:
    """Never echo an upstream body that might reflect a code, ticket or new key."""
    try:
        return auth.request(origin, method, path, token=token, body=body, headers=headers)
    except transport.RequestFailure as exc:
        error = exc.details.get("body", {})
        code = error.get("error") if isinstance(error, dict) else None
        # The App's own pages, on the origin oo claims through: where an account verifies, and where it starts paid.
        verify, paid = f"{origin}/verify", f"{origin}/sunports/new"
        messages = {
            "wrong_code": "Check the email code and retry oo claim --code-stdin.",
            "expired": "Request a fresh email code with oo claim --email. Your trial and saved claim are retained.",
            "claim_expired": "This claim expired. OpenOrange is checking whether the Sunport completed it.",
            "trial_expired": "This trial has ended.",
            "trial_already_used": f"This account has used its free trial. Start on a paid plan at {paid}.",
            "x_step_required": f"Verify your account with GitHub, Apple, X or a card (no charge) at {verify}, then claim again "
                               "with oo claim: nothing was reserved, and your trial and saved claim are retained. Or "
                               f"start on a paid plan at {paid}.",
            "claim_conflict": "Resume the original claim using the same saved connection and email account.",
            "trial_not_offered": "We can't offer a free trial for this account. You can still start on a paid plan: "
                                 "write to contact@openorange.ai from this account's email.",
            "too_many_codes": "Too many email codes were requested. Try again later.",
            "too_many_tries": "Too many attempts. Try again later.",
        }
        links = {"trial_already_used": {"paid_url": paid},
                 "x_step_required": {"verify_url": verify, "paid_url": paid}}
        if isinstance(code, str) and code in messages:
            raise CliError(code, messages[code], **links.get(code, {})) from None
        raise CliError("claim_interrupted", "The claim was interrupted. Retry oo claim; if email verification was interrupted, request a fresh code with --email. Your saved connection is retained.") from None


class ClaimState:
    def __init__(self, origin: str, storage: str):
        self.account = origin + "#trial-claim"
        self.storage = storage
        self.path = credentials.config_root() / "credentials" / (hashlib.sha256(self.account.encode()).hexdigest() + ".claim.json")

    def read(self) -> dict | None:
        config = credentials.read_config()
        if self.account not in config.get("trial_claims", {}):
            return None
        try:
            value = credentials.protected_read(self.path) if self.storage == "file" else Keychain().get(self.account)
            state = json.loads(value)
            if not isinstance(state, dict) or not re.fullmatch(r"oo_[a-f0-9]{48,96}", state.get("token", "")) \
                    or not isinstance(state.get("guest_token"), str):
                raise ValueError
            return state
        except (ValueError, TypeError):
            raise CliError("invalid_config", "The saved claim state is invalid.") from None

    def save(self, state: dict) -> None:
        if self.storage == "file":
            credentials.atomic_write(self.path, state)
        else:
            value = json.dumps(state)
            store = Keychain()
            store.set(self.account, value)
            if store.get(self.account) != value:
                raise CliError("keychain_unavailable", "The credential store could not retain the claim.")
        config = credentials.read_config()
        config.setdefault("trial_claims", {})[self.account] = self.storage
        credentials.atomic_write(credentials.config_root() / "config.json", config)

    def remove(self) -> None:
        if self.storage == "file":
            self.path.unlink(missing_ok=True)
        else:
            Keychain().delete(self.account)
        config = credentials.read_config()
        config.get("trial_claims", {}).pop(self.account, None)
        credentials.atomic_write(credentials.config_root() / "config.json", config)


def typed(question: str) -> str | None:
    """What a person at this terminal types after QUESTION, even with the code piped to stdin; None for an agent
    running oo as a command, or once input ends."""
    try:
        if not os.isatty(sys.stderr.fileno()):
            return None
        with portable.open_terminal() as terminal:
            sys.stderr.write(question)
            sys.stderr.flush()
            line = terminal.readline()
    except (OSError, ValueError):
        return None
    return line.strip() if line else None


def keep(app: str, guest: str, body: dict, headers: tuple[str, ...]) -> dict:
    """The App's claim of this trial for the verified email's account. Until the account is verified (GitHub, Apple, X or a
    card), the App refuses it (x_step_required) and reserves nothing: at a terminal, oo offers to open where to verify, and
    claims again each time the person presses Enter; an agent gets the refusal with its links."""
    waited = False
    while True:
        try:
            return call(app, "/api/trial/claim", token=guest, body=body, headers=headers)
        except CliError as exc:
            error = exc.result["error"]
            if error["code"] != "x_step_required":
                raise
            if not waited:
                opening = typed(f"{error['message']}\nOpen the verification page in your browser? [Y/n] ")
                if opening is None:
                    raise
                if opening.lower() not in {"n", "no"}:
                    webbrowser.open(error["verify_url"])
            if typed(("Not verified yet. " if waited else "Sign in there with the same email. ")
                     + "Once your account is verified, press Enter to keep your trial: ") is None:
                raise
            waited = True


def sealed(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{40,8192}", value):
        raise CliError("invalid_claim_response", "The sign-up service returned an invalid response.")
    return value


def run(args) -> int:
    if getattr(args, "token_file", None) or managed.injected():
        raise CliError("trial_existing_identity", "Managed agents cannot claim a person's trial.")
    if args.email and args.code_stdin:
        raise CliError("invalid_arguments", "Request an email code first, then submit it with --code-stdin.")
    name = " ".join((args.name or "").split())
    if args.name is not None and (not name or not name.isprintable()):
        raise CliError("invalid_name", "Give your name with --name.")
    with trial.start_lock():
        current = credentials.resolve(getattr(args, "sunport", None))
        config = credentials.read_config()
        connection = config.get("trial_connections", {}).get(current.origin)
        if not isinstance(connection, dict) or current.source not in {"file", "keychain"}:
            raise CliError("trial_connection_required", "Select a trial created by oo start before claiming it.")
        app = credentials.origin(connection.get("app"))
        if connection.get("claimed"):
            call(current.origin, "/api/v1/auth/me", method="GET", token=current.token)
            print(json.dumps({**credentials.sunport_keys(current.origin), "claimed": True, "connected": True}))
            return 0
        guest = trial.guest_secret(app, current.source == "file", existing=True)
        saved = ClaimState(current.origin, current.source)
        state = saved.read() or {"token": "oo_" + secrets.token_hex(24), "guest_token": current.token}
        # Persist the new token before any request can reserve or redeem it.
        saved.save(state)
        if args.email:
            if len(args.email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", args.email):
                raise CliError("invalid_email", "Enter a valid email address.")
            challenge = call(app, "/api/pow", method="GET")
            sent = call(app, "/api/trial/claim/code", token=guest, body={"email": args.email, "pow": solve_pow(challenge)})
            state["ticket"] = sealed(sent.get("ticket"))
            state.pop("proof", None)
            saved.save(state)
            print(json.dumps({"code_sent": True, "next": "Enter the six-digit email code on stdin to oo claim --code-stdin."}))
            return 0
        if args.code_stdin:
            if not state.get("ticket"):
                raise CliError("email_code_required", "Request a code with oo claim --email first.")
            code = sys.stdin.read(32).strip()
            if not re.fullmatch(r"\d{6}", code):
                raise CliError("wrong_code", "Provide only the six-digit email code on stdin.")
            verified = call(app, "/api/trial/claim/verify", token=guest, body={"ticket": state["ticket"], "code": code})
            state["proof"] = sealed(verified.get("proof"))
            saved.save(state)
        if not state.get("proof"):
            raise CliError("email_code_required", "Run oo claim --email, then submit the code with --code-stdin. If verification was interrupted, request a fresh code; your trial is retained.")
        # The kept Sunport's person (and its agent's owner) takes the name, as the App passes an account's own on.
        response = keep(app, guest,
                        {"proof": state["proof"], "token_hash": hashlib.sha256(state["token"].encode()).hexdigest()},
                        (f"X-OpenOrange-Account-Name: {quote(name, safe='')}",) if name else ())
        try:
            target = credentials.origin(old_names.read(response, "sunport"))
            claim_id = str(UUID(response.get("claim_id")))
            expires = datetime.fromisoformat(response["expires_at"].replace("Z", "+00:00"))
            ticket = response.get("ticket")
            if target != current.origin or response.get("agent_id") != connection["agent_id"] \
                    or not 0 < (expires - datetime.now(timezone.utc)).total_seconds() <= 30 * 86400 \
                    or not isinstance(ticket, str) or len(ticket) > 4096 \
                    or not re.fullmatch(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", ticket):
                raise ValueError
        except (ValueError, TypeError, AttributeError, KeyError):
            raise CliError("invalid_claim_response", "The claim does not match this saved trial.") from None
        redeemed = call(target, "/api/v1/auth/trial/claim", body={"ticket": ticket,
                        "guest_token": state["guest_token"], "access_token": state["token"]})
        if redeemed.get("claimed") is not True or redeemed.get("claim_id") != claim_id:
            raise CliError("invalid_claim_response", "The Sunport did not confirm this claim. Retry oo claim.")
        finished = call(app, "/api/trial/claim/finish", token=guest, body={"proof": state["proof"]})
        if finished.get("claimed") is not True or old_names.read(finished, "sunport_registration_id") != claim_id:
            raise CliError("claim_interrupted", "The claim is being checked. Retry oo claim.")
        call(target, "/api/v1/auth/me", token=state["token"], method="GET")
        # The trial's own login, never an agent's this computer connected to the same Sunport.
        credentials.save(target, state["token"], insecure_storage=current.source == "file",
                         name=credentials.profile_for(target))
        config = credentials.read_config()
        config["trial_connections"][target].update({"claimed": True, "expires_at": response["expires_at"]})
        credentials.atomic_write(credentials.config_root() / "config.json", config)
        saved.remove()
        print(json.dumps({**credentials.sunport_keys(target), "agent_id": connection["agent_id"], "claimed": True, "connected": True,
                          "expires_at": response["expires_at"]}))
        return 0
