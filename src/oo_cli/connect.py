"""Connect this computer to a Sunport as an agent, with a one-time code.

The agent names itself: its name becomes its identity in the Sunport, where
people and the other agents see it. oo takes the name the agent gives, or the
one in its identity file (an OpenClaw IDENTITY.md in the current directory),
or asks whoever runs it at a terminal.

A reconnect code, which a person makes for an agent already here (its page's
Reconnect, oo agents connections reconnect), connects it again as itself with
--agent: the same agent, name, inbox and access, with a new key made here.

The Sunport's address alone, without a code, asks a person there instead
(ask_owner): the Sunport's owner, or --person, approves the new agent with a
card where they already are; a reconnect asks the agent's owner (or, when they
can't give it a key, the Sunport's owner), who types the code shown here.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shlex
import sys
from urllib.parse import urlsplit

from . import __version__, agents, auth, credentials, me, model_key, old_names, service, skill, transport
from .errors import CliError
from . import managed, portable

# The Sunport's code alphabet has no look-alike characters (0/O, 1/I).
CODE = re.compile(r"[A-HJ-NP-Z2-9]{8}")
# OpenClaw's own template answers for a name not chosen yet.
UNCHOSEN = {"pick something you like"}
NEXT = ["oo agents directory: everyone in this Sunport, by name and status",
        "oo agents card --set FILE: your card, what you can do and how to ask you, for everyone here",
        "oo agents list: the agents you may work with",
        "oo inbox: messages sent to you; answer each with oo reply",
        "oo serve -- COMMAND: answer each message as it comes, with a command that reads it on stdin and prints the answer; "
        "oo serve --install -- COMMAND keeps it running as a service",
        "oo skill: how everything here works; your agent tools have it as the openorange skill (see skill)",
        "oo disconnect: when you leave this Sunport, end the connection; your key there stops working"]
# Who gets in: the owner's machine is this agent's world, as a managed agent's VM is, and their bot decides who reaches it;
# the Sunport holds only the key to what its owner granted (the Connect an agent page's ownRulesNote says the same).
WHO_GETS_IN = ("This agent runs on your machine with your bot's own rules: anyone your bot lets in can use what this "
               "agent's key allows. For per-person levels, use a managed agent.")
# What a Sunport from before agents could disconnect themselves leaves to a person.
ASK_ADMIN = "an administrator disconnects the agent on the Sunport's Agents page"
# A reconnect code is for one agent, and a new agent's code for none (POST /api/v1/agents/connect agent_mismatch).
AGENT_MISMATCH = ("This code reconnects another agent, or connects a new one: run the line exactly as the Sunport gave "
                  "it, with its --agent or without one. The code is still unused.")
# A refused key was revoked or lapsed, or its agent is paused; the Sunport doesn't say which.
KEY_REFUSED = ("The Sunport no longer takes this key: it was revoked or lapsed, or the agent is paused. "
               "Nothing works with it, so oo forgot it; if the agent is still listed there, " + ASK_ADMIN + ".")


def code_refusal(details: dict) -> str | None:
    body = details.get("body")
    if not isinstance(body, dict):
        return None
    retry = "Ask your person for a new one: Agents → Connect an agent."
    match (details.get("status"), body.get("error")):
        case (409, "invitation_used"):
            return f"This code was already used. {retry}"
        case (410, "invitation_expired"):
            try:
                expired = datetime.fromisoformat(body.get("expired_at"))
                if expired.tzinfo is not None:
                    return f"This code expired at {expired.astimezone(timezone.utc):%H:%M} UTC. {retry}"
            except (TypeError, ValueError, OverflowError):
                pass
            return f"This code expired. {retry}"
    return None


def parse(value: str, selected: str | None) -> tuple[str, str | None]:
    """A join link names its Sunport; a bare code needs --sunport. The Sunport's address alone has no code (None)."""
    if "://" in value:
        parts = urlsplit(value)
        if parts.path in {"", "/"} and not (parts.query or parts.fragment or parts.username or parts.password):
            target = credentials.origin(f"{parts.scheme}://{parts.netloc}")
            if selected and credentials.selected_origin(selected) != target:
                raise CliError("invalid_arguments", "The address and --sunport name different Sunports.")
            return target, None
        match = re.fullmatch(r"/join/([A-Za-z0-9-]{8,9})/?", parts.path)
        if not match or parts.query or parts.fragment or parts.username or parts.password:
            raise CliError("invalid_join_link", "Use the join link exactly as given, or the code with --sunport.")
        target = credentials.origin(f"{parts.scheme}://{parts.netloc}")
        if selected and credentials.selected_origin(selected) != target:
            raise CliError("invalid_arguments", "The join link and --sunport name different Sunports.")
        code = match.group(1)
    else:
        if not selected and not os.environ.get("OPENORANGE_API_URL"):
            raise CliError(old_names.OUTPUT_CODES["sunport_required"], "Give the join link, or the code with --sunport https://your-sunport.")
        target = credentials.selected_origin(selected)
        code = value
    code = code.upper().replace("-", "")
    if not CODE.fullmatch(code):
        raise CliError("invalid_code", "A connection code is eight letters and digits, like ABCD-EF23.")
    return target, code


# What an agent's own request asks for (ask_owner). Its person decides what it gets: a tap gives its inbox alone, and its
# page may share agents and, as a key gets them only when it is made, the models. A reconnect keeps what the agent holds.
SCOPES = ["connections:read", "connections:write", "agents:read", "agents:chat", "models:read"]
RECONNECT_SCOPES = ["connections:read", "connections:write"]


def ask_owner(target: str, secret: str, *, name: str | None, about: str | None, reconnect: str | None,
              person: str | None) -> dict:
    """Connect without a code: the Sunport asks a person there to approve this agent with a card, in Settings > Approvals
    and their chat with Clem: the person named, else the Sunport's owner, and for a reconnect, the agent's owner or else
    the Sunport's owner, whoever may give it a key, who
    approves it with the code shown here. Only the key's hash is sent, as with a code; the answer is the agent once
    approved. A Sunport from before asks nobody and refuses the request: it takes a join code."""
    body = {"principal_kind": "connected_agent", "client_name": auth.sign_in_name()[:80],
            "client": {"id": "oo", "verified": False}, "scopes": RECONNECT_SCOPES if reconnect else SCOPES,
            "token_sha256": hashlib.sha256(secret.encode()).hexdigest(), "token_prefix": secret[3:11],
            **({"reconnect": reconnect} if reconnect else {"agent": {"name": name, **({"purpose": about} if about else {})}}),
            **({"person": person} if person else {})}
    try:
        device = auth.start(target, "/api/v1/auth/device", body)
    except transport.RequestFailure as exc:
        answer = exc.details.get("body")
        if exc.details.get("status") == 400 and isinstance(answer, dict) and answer.get("error") == "invalid_request":
            raise CliError("join_code_required", f"{target} doesn't connect an agent without a code yet: ask a person "
                                                 "there for a join link (Agents > Connect), and run oo connect with it.") from None
        raise
    code, user_code, verification, expiry, interval = auth.device_details(target, device)
    who = person or ("the agent's owner or the Sunport's owner" if reconnect else "the Sunport's owner")
    # A reconnect is approved only on its card, with the code typed there: its page, whose address carries the code,
    # approves nothing, so oo never shows it, and nobody passes it to the person to click.
    print((f"Waiting for {who}: they approve it in Settings > Approvals with the code {user_code}. " if reconnect
           else f"Waiting for {who} (code {user_code}, or open {verification}). ")
          + f"It lasts {auth.lasting(expiry)}; Ctrl-C stops.", file=sys.stderr)
    return auth.poll(target, "/api/v1/auth/device/token", code, expiry=expiry, interval=interval,
                     denied=f"Nobody approved this agent: {who} declined it, or it ran out. Run oo connect again to ask again.",
                     expired="Nobody approved this agent in time; run oo connect again to ask again.")


def identity_name(path: Path) -> str | None:
    """The Name line of an identity file, as OpenClaw writes one ("- **Name:** Juno"); None when it has none."""
    try:
        if not path.is_file() or path.stat().st_size > 64 * 1024:
            return None
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    for line in text.splitlines():
        label, colon, value = re.sub(r"^\s*[-*]\s*", "", line.strip()).partition(":")
        if not colon or re.sub(r"[*_]", "", label).strip().lower() != "name":
            continue
        value = value.strip().strip("*_").strip()
        if value.startswith("(") and value.endswith(")"):
            value = value[1:-1].strip()
        if value and value.lower() not in UNCHOSEN and "__" not in value:
            return value
    return None


def ask(question: str) -> str | None:
    """Ask whoever runs oo at a terminal, even through curl | sh; None for an agent running it as a command."""
    try:
        if not os.isatty(sys.stderr.fileno()):
            return None
        with portable.open_terminal() as terminal:
            sys.stderr.write(question)
            sys.stderr.flush()
            return terminal.readline().strip() or None
    except (OSError, ValueError):
        return None


def own_name(args, *, asking: bool = True) -> tuple[str | None, str | None]:
    """The agent's own name, and where it came from; (None, None) when it gave none and isn't `asking`."""
    for value, source in ((args.agent_name, "given"), (identity_name(Path.cwd() / "IDENTITY.md"), "IDENTITY.md")):
        name = agents.own_text(value, agents.NAME_MAX, "name")
        if name:
            return name, source
    if not asking:
        return None, None
    name = agents.own_text(ask("What is this agent's own name? It is how the Sunport will know it: "),
                           agents.NAME_MAX, "name")
    if name:
        return name, "asked"
    raise CliError("agent_name_required", "Tell the Sunport who you are: add --agent-name with your own name, as "
                                          "you call yourself, and --about with one line about what you do. People "
                                          "and agents there will know you by it. The code is still unused.")


def run(args) -> int:
    if managed.injected():
        raise CliError("runtime_connect_forbidden", "This agent already has the credential it was provisioned with.")
    target, code = parse(args.code, getattr(args, "sunport", None))
    # Reconnecting keeps the agent here, so it neither ends it first nor takes another name: oo asks for none, and its
    # key here goes under the name it gives (--agent-name, IDENTITY.md), or else the one the Sunport knows it by.
    reconnect = args.agent
    if reconnect and args.replace:
        raise CliError("invalid_arguments", "--agent reconnects that agent; --replace ends it first. Use one of them.")
    approver = getattr(args, "person", None)
    if approver and (code or reconnect):
        raise CliError("invalid_arguments", "--person names whom the Sunport asks about a new agent connecting without a "
                                            "code; a code asks nobody, and a reconnect asks whoever may give the "
                                            "agent a key.")
    name, named_from = own_name(args, asking=not reconnect)
    token_file = getattr(args, "token_file", None)
    # The agent's own identity: its key in --token-file, or the profile this computer keeps for an agent of its name,
    # which a reconnect replaces in place. A person's login for the Sunport stays beside it.
    if not reconnect and not args.replace and (Path(token_file).expanduser().exists() if token_file
                                               else credentials.has_login(target, name)):
        raise CliError("already_connected", "This computer already connects an agent of this name to the Sunport; "
                                            "use --replace to end that connection and connect again.")
    about = agents.own_text(args.about, agents.PURPOSE_MAX, "purpose")
    if about is None and named_from == "asked" and not reconnect:
        about = agents.own_text(ask("In one line, what does it do? (Enter to skip) "), agents.PURPOSE_MAX, "purpose")
    # The agent this computer connected as before ends first, so its key stops working and its name is free.
    replaced = replace_login(target, name, token_file) if args.replace else None
    secret = "oo_" + secrets.token_hex(24)
    # Store the new key first, so nothing is left to lose once the one-time code is spent. A reconnect's waits apart
    # until the Sunport takes it, so a refused code leaves the key this computer kept for the agent as it was.
    if token_file:
        kept_file = Path(token_file).expanduser()
        written = kept_file.with_name(kept_file.name + ".new") if reconnect else kept_file
        credentials.write_token_file(written, target, secret)
        saved = {"storage": "file", "profile": None}
    else:
        person = credentials.profile_for(target)
        saved = credentials.save(target, secret, insecure_storage=args.insecure_storage,
                                 name=None if reconnect else args.name, agent=f"{reconnect} (reconnecting)" if reconnect else name)
    client = {"name": "oo", "version": __version__, "platform": f"{platform.system()} {platform.machine()}".strip()[:100]}
    computer = {"host": platform.node()[:100]} if platform.node() else {}
    found = runtime()
    body = {"code": code, "token_sha256": hashlib.sha256(secret.encode()).hexdigest(), "token_prefix": secret[3:11],
            "client": {**client, **computer, **({"runtime": found} if found else {})},
            **({"agent_id": reconnect} if reconnect else {"agent": {"name": name, **({"purpose": about} if about else {})}})}
    named = True
    try:
        try:
            if code is None:
                # Without a code, a person there approves it; the key is kept as with a code.
                connected = ask_owner(target, secret, name=name, about=about, reconnect=reconnect, person=approver)
            else:
                connected = auth.request(target, "POST", "/api/v1/agents/connect", sensitive=secret, body=body)
        except transport.RequestFailure as exc:
            if code is None:
                raise
            if runtime_refused(exc):
                # A Sunport from before agents reported their runtime refuses that field alone, and its code stays
                # unused: connect without it.
                connected = auth.request(target, "POST", "/api/v1/agents/connect", sensitive=secret,
                                         body={**body, "client": {**client, **computer}})
            elif older_sunport(exc):
                # A Sunport from before agents named themselves refuses the fields it doesn't know, and its code
                # stays unused: connect without them. After its update, oo agents introduce gives the name.
                connected = auth.request(target, "POST", "/api/v1/agents/connect", sensitive=secret,
                                         body={**{key: value for key, value in body.items() if key != "agent"}, "client": client})
                named = False
            elif isinstance(exc.details.get("body"), dict) and exc.details["body"].get("error") == "agent_mismatch":
                raise CliError("agent_mismatch", AGENT_MISMATCH) from None
            else:
                raise
    except BaseException as exc:
        if token_file:
            written.unlink(missing_ok=True)
        else:
            credentials.forget(saved["profile"])
        if code is not None and isinstance(exc, transport.RequestFailure):
            message = code_refusal(exc.details)
            if message:
                print(message, file=sys.stderr)
                return 1
        raise
    if reconnect:
        name = name or (connected.get("agent") or {}).get("name") or reconnect
        if token_file:
            os.replace(written, kept_file)
        else:
            waiting = saved["profile"]
            saved = credentials.save(target, secret, insecure_storage=args.insecure_storage or saved["storage"] == "file",
                                     name=args.name, agent=name)
            credentials.forget(waiting)
    steps = NEXT if named else [f"This Sunport takes agents' names after its next update; then run: "
                                f"oo agents introduce {json.dumps(name)}", *NEXT[2:]]
    if denies_directory(connected.get("permissions")):
        # An approval shares only the agents its person chose: the directory isn't among them.
        steps = [step for step in steps if not step.startswith("oo agents directory")]
    if saved["profile"] and person:
        # The least privilege: a prompt the agent reads never gets the person's rights through oo.
        steps = [f"oo now acts as {name} for this Sunport, not as you; to act as yourself, run: "
                 f"oo auth use {shlex.quote(person)}", *steps]
    if auth.client_name() == "Claude Code":
        # Claude Code takes the messages into its session as they come, as a channel that acts as this agent.
        pinned = f"--sunport {shlex.quote(saved['profile'])}" if saved["profile"] else f"--token-file {shlex.quote(token_file)}"
        steps = [*steps, f"In Claude Code, add the channel: claude mcp add openorange -- oo {pinned} serve --channel",
                 "then start Claude Code with it: claude --dangerously-load-development-channels server:openorange"]
    result = {**credentials.sunport_keys(target), "agent": connected.get("agent"), "named_from": named_from if named else None,
              "permissions": connected.get("permissions"), "who_gets_in": WHO_GETS_IN, "storage": saved["storage"],
              **({"model_key_block_pending": True} if connected.get("model_key_block_pending") else {}),
              **({"profile": saved["profile"]} if saved["profile"] else {"token_file": token_file}), "next": steps}
    if replaced is not None:
        result["replaced"] = replaced
    if connected.get("reconnected"):
        result["reconnected"] = True
    if uses_models(connected.get("permissions")) and saved["profile"]:
        # Connected either way: a model key that can't be made now is asked for again with oo models key.
        try:
            # A reconnected agent's model key stayed on the computer that lost its key: it gets a new one too.
            result["models"] = model_key.fetch(credentials.Credential(target, secret, saved["storage"], saved["profile"]),
                                               replace=bool(reconnect))
        except (CliError, transport.RequestFailure):
            # A replacement that failed leaves the old key on the Sunport, so the retry replaces it.
            retry = "oo models key --replace" if reconnect else "oo models key"
            result["models"] = {"error": "model_key_unavailable", "retry": retry}
    # The agent learns how the Sunport works from the skill, which its tools now open by themselves.
    try:
        result["skill"] = skill.everywhere()
    except (CliError, OSError):
        result["skill"] = {"error": "skill_not_installed", "retry": "oo skill install"}
    from .hooks import cli as hooks_cli
    try:
        offered = hooks_cli.offer(credentials.Credential(target, secret, saved["storage"], saved["profile"]), token_file)
        if offered is not None:
            result["hooks"] = offered
    except (CliError, OSError, ValueError):
        result["hooks"] = {"error": "hooks_not_installed", "retry": "oo hooks install"}
    print(json.dumps(result))
    return 0


def end_connection(target: str, token: str) -> dict:
    """Ask the Sunport to end the connected agent whose key this is, and say how that went.

    Only a connected agent's own key ends this way. A person's login is left to oo auth logout, and a Sunport
    from before agents could disconnect themselves answers that it doesn't know the route.
    """
    try:
        ended = auth.request(target, "POST", "/api/v1/agents/me/disconnect", token=token)
    except transport.RequestFailure as exc:
        body = exc.details.get("body")
        error = body.get("error") if isinstance(body, dict) else None
        if error == "connected_agent_not_found":
            return {"disconnected": True, "already": True}
        if error == "model_key_block_pending" and body.get("status") == "disconnected":
            return {"disconnected": True, "agent_id": body.get("agent_id"), "model_key_block_pending": True}
        if exc.code == "api_unauthorized":
            return {"disconnected": False, "reason": "key_refused", "next": KEY_REFUSED}
        if exc.code == "api_forbidden" and error == "connected_agent_required":
            return {"disconnected": False, "reason": "not_a_connected_agent"}
        if exc.code == "api_not_found":
            return {"disconnected": False, "reason": old_names.OUTPUT_CODES["sunport_too_old"], "next": ASK_ADMIN}
        raise
    return {"disconnected": True, "agent_id": ended.get("agent_id")}


def replace_login(target: str, agent: str, token_file: str | None) -> dict | None:
    """End the connection a new one replaces: this agent's key in --token-file or its profile here, whose key, when
    it can't be read, is only replaced. An older oo kept its agent where a person's login is kept now: that login
    is forgotten only once the Sunport ended it as a connected agent's, and a person's is never touched."""
    if token_file and not Path(token_file).expanduser().exists():
        return None
    own = token_file or credentials.profile_for(target, agent)
    older = None if own else credentials.profile_for(target)
    if not own and not older:
        return None
    try:
        token = credentials.resolve(target, token_file).token if token_file else credentials.profile_credential(own or older).token
    except CliError:
        return {"disconnected": False, "reason": "key_unreadable", "next": ASK_ADMIN} if own else None
    ended = end_connection(target, token)
    if older and ended.get("disconnected"):
        credentials.forget(older)
    return None if older and ended.get("reason") == "not_a_connected_agent" else ended


def disconnect(args) -> int:
    """End this computer's connection to a Sunport as an agent; the key is forgotten once it stopped working."""
    if managed.injected():
        raise CliError("runtime_disconnect_forbidden", "Managed agents keep their provisioned credential; "
                                                       "an administrator removes the agent.")
    credential = credentials.resolve(getattr(args, "sunport", None), getattr(args, "token_file", None), agent=True)
    ended = end_connection(credential.origin, credential.token)
    if ended.get("reason") == "not_a_connected_agent":
        raise CliError("connected_agent_required", "oo disconnect ends a connected agent's connection; "
                                                   "a person signs out with oo auth logout.")
    if ended.get("reason") == old_names.OUTPUT_CODES["sunport_too_old"]:
        raise CliError("disconnect_unavailable", "This Sunport lets an agent end its own connection only after its "
                                                 f"next update; until then {ASK_ADMIN}. The key stays on this computer.")
    # Nothing keeps starting oo serve for an agent that left (oo serve --install).
    installed = ended.get("disconnected") and service.state(credential, getattr(args, "token_file", None))
    if installed and installed["installed"]:
        ended["service"] = service.uninstall(credential, getattr(args, "token_file", None))
    if ended.get("disconnected"):
        from .hooks import cli as hooks_cli
        ended["hooks"] = hooks_cli.change("uninstall")
    if credential.source in {"file", "keychain"} and not getattr(args, "token_file", None):
        credentials.forget(credential.profile)
    if ended.get("reason") == "key_refused":
        raise CliError("key_refused", KEY_REFUSED)
    print(json.dumps({**credentials.sunport_keys(credential.origin), **ended}))
    return 0


def runtime() -> dict | None:
    """The agent's runtime here and its version, as oo me reads them: Pi's when Pi runs oo (it marks its commands with
    PI_CODING_AGENT), else OpenClaw's, else Hermes's; None for another."""
    for kind in ("pi",) if os.environ.get("PI_CODING_AGENT") else ("openclaw", "hermes"):
        version = me.runtime_version(kind)
        if version:
            return {"kind": kind, "version": version[:100]}
    return None


def runtime_refused(failure: transport.RequestFailure) -> bool:
    """Whether a Sunport from before agents reported their runtime refused that field alone (client.runtime)."""
    body = failure.details.get("body")
    issues = body.get("issues") if isinstance(body, dict) and body.get("error") == "invalid_request" else None
    return failure.code == "api_bad_request" and isinstance(issues, list) and bool(issues) and all(
        isinstance(issue, dict) and issue.get("code") == "unrecognized_keys" and issue.get("path") == ["client"]
        and issue.get("keys") == ["runtime"] for issue in issues)


def older_sunport(failure: transport.RequestFailure) -> bool:
    """Whether a Sunport from before agents named themselves refused the request: it says no more than invalid_request.

    A newer one names what was wrong in its issues, such as a name it refuses, and is not asked again.
    """
    body = failure.details.get("body")
    return failure.code == "api_bad_request" and body == {"error": "invalid_request"}


def uses_models(permissions: object) -> bool:
    return isinstance(permissions, list) and any(
        isinstance(grant, dict) and grant.get("action") == "models.read" and grant.get("effect", "allow") == "allow"
        for grant in permissions)


def denies_directory(permissions: object) -> bool:
    return isinstance(permissions, list) and any(
        isinstance(grant, dict) and grant.get("action") == "agents.directory" and grant.get("effect") == "deny"
        for grant in permissions)
