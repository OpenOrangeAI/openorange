"""Letting the Sunport manage a connected OpenClaw or Hermes bot on its own server, as its page and Connect do.

A person runs one line on the bot's server, as root: it connects the bot if it isn't yet, joins the server to the
Sunport's private network and lets the Sunport's executor convert the bot in place. The bot keeps its channels and
files, and the person can stop it any time. oo agents manage makes that line with a person's key. A connected
OpenClaw bot on an OpenOrange VM provisioned for it can instead request owner approval with oo agents enroll.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import shlex
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from . import agents, auth, confirm, transport
from .display import dumps
from .errors import CliError

# Where the line runs, and what it does there.
WHERE = ("Run it as root on the server the bot runs on, within an hour. It connects the bot if it isn't connected yet "
         "and makes it managed: it keeps its channels and files, and you can stop any time with oo agents unmanage.")


def add_parsers(commands, connection) -> None:
    managing = commands.add_parser("manage", parents=[connection], help="let the Sunport manage a connected bot on its own server",
                                   description=(
        "Make the line that lets the Sunport manage an OpenClaw or Hermes bot connected from its own server, as Let "
        "the Sunport manage it on its page does, and print it with where it runs and how far the bot's management got. A person "
        "runs the line as root on the bot's server, within an hour: it connects the bot if it isn't yet, joins the "
        "server to the Sunport's private network, and the Sunport converts the bot in place. It keeps its channels, "
        "files and other agents, and stays the same agent here. A new line replaces the last one nobody used, and a join "
        "that failed before its server was ready (superseded). Only its "
        "owner, or whoever may update it (agents.update), makes one, with a person's own login: a bot's key never does "
        "(person_required), so a bot never starts this itself.\n\n"
        "--status prints how far it got: state (none, enrolling, queued, checking, needs_answer, converting, managed, "
        "failed, stopping or stopped), the server, the runtime, notes, a question and an error. It needs agents.read on "
        "the bot, or being its owner. --answer yes or no answers the question it stopped at (needs_answer), such as "
        "updating an old OpenClaw first, or moving a Hermes API server other apps use: yes goes on, no puts the server "
        "back as it was. It takes the same people as the "
        "line."),
                                   epilog=(
        "examples:\n"
        "  oo agents manage ext-juno-3f2a\n"
        "  oo agents manage ext-juno-3f2a --status\n"
        "  oo agents manage ext-juno-3f2a --answer yes"))
    managing.add_argument("agent", help="the connected agent's ID, from oo agents directory")
    asking = managing.add_mutually_exclusive_group()
    asking.add_argument("--status", action="store_true", help="only print how far its management got")
    asking.add_argument("--answer", choices=("yes", "no"), help="answer the question its management stopped at")
    unmanaging = commands.add_parser("unmanage", parents=[connection], help="stop the Sunport managing a bot on its own server",
                                     description=(
        "Stop managing a bot the Sunport manages on its own server, as Stop managing on its page does: the Sunport "
        "takes its layer off the server, puts back what it changed, leaves the server's private network, and the bot "
        "becomes a connected agent again, with the same name and history and a new key in its oo. --disconnect "
        "disconnects it instead, which also takes agents.delete on it. It asks first, or takes --yes. Its owner, or "
        "whoever may update it (agents.update), stops it, with a person's own login."), epilog=(
        "examples:\n"
        "  oo agents unmanage ext-juno-3f2a\n"
        "  oo agents unmanage ext-juno-3f2a --disconnect --yes"))
    unmanaging.add_argument("agent", help="the managed agent's ID, from oo agents list")
    unmanaging.add_argument("--disconnect", action="store_true", help="disconnect it too, once the Sunport no longer manages it")
    confirm.risky(unmanaging, lambda args: f"Stop managing {args.agent}? The Sunport takes its layer off the server"
                                           + (", and disconnects it." if args.disconnect else
                                              ", and it becomes a connected agent again."))
    enrollment = commands.add_parser("enroll", parents=[connection],
                                     help="ask this Sunport's owner to enroll this bot on its current VM",
                                     description=("Ask this Sunport's owner to enroll this connected OpenClaw bot on the "
                                                  "VM provisioned for it. On a Sunport without an owner seat, the bot's owner "
                                                  "approves when they are an administrator who may manage it. The approval names "
                                                  "the bot, VM and attested SSH host key. "
                                                  "After the approver approves it on the Approvals page, the authorized root "
                                                  "runner on that VM can use the returned line once within five minutes. It "
                                                  "contains no join code."),
                                     epilog="example: oo agents enroll juno-server")
    enrollment.add_argument("vm", help="the VM name, from oo servers list")
    external = commands.add_parser("enroll-server", parents=[connection],
        help="ask the Sunport's owner to enroll this connected OpenClaw bot on an existing server",
        description=("Run on the server that runs the connected OpenClaw gateway, with its own connected credential "
                     "and root access. The Sunport checks the SSH identity where it can reach it. Otherwise its owner "
                     "must paste the fingerprint they verified from the server. Decide in Approvals. "
                     "After approval, oo approvals get returns the runner, valid for five minutes."))
    external.add_argument("endpoint", metavar="HOST[:PORT]", help="SSH host and optional port, 22 by default; bracket an IPv6 address with a port")


COMMANDS = {"manage", "unmanage", "enroll", "enroll-server"}


def request_enrollment(args, credential) -> int:
    result = auth.request(credential.origin, "POST", "/api/v1/agents/me/enrollment-requests",
                          token=credential.token, body={"vm": args.vm})
    approval = result.get("approval")
    target = approval.get("enrollment") if isinstance(approval, dict) else None
    if not isinstance(target, dict):
        raise CliError("invalid_response", "The Sunport did not return the enrollment target.")
    reference = [approval.get("id"), *(target.get(field) for field in ("sunport", "bot", "vm", "vm_id", "fingerprint"))]
    origin = target.get("origin")
    if (not isinstance(origin, str) or not origin.startswith("https://")
            or not all(isinstance(value, str) for value in reference)):
        raise CliError("invalid_response", "The Sunport did not return the enrollment target.")
    # Curl checks the response framing before the runner can start, including the endpoint's Content-Length.
    # '=https' is quoted for zsh, which would read a bare =https as the path of a command named https.
    download = "curl -fsSL --proto '=https' -w '%{content_type}' -o \"$f\" " + shlex.quote(f"{origin}/join/delegated/server")
    complete = ("{ [ -s \"$f\" ] && [ \"${type%%;*}\" = text/x-shellscript ] || "
                "{ echo 'The runner download was cut short: run this again.' >&2; false; }; }")
    cleanup = """trap 'rm -f "$f"' EXIT"""
    on_signal = """trap 'exit 129' HUP; trap 'exit 130' INT; trap 'exit 143' TERM"""
    runner = 'sudo sh "$f" ' + shlex.join(reference)
    command = f'(f="$(mktemp)" || exit $?; {cleanup}; {on_signal}; type="$({download})" && {complete} && {runner})'
    print(dumps({"approval": approval, "runner_command": command,
                 "where": "Run as root on the approved VM, once the approval is approved. "
                          "Check with oo approvals get; the grant lasts five minutes."}))
    return 0


def external_endpoint(endpoint: str) -> tuple[str, int]:
    host, port = endpoint, "22"
    try:
        if endpoint.startswith("["):
            match = re.fullmatch(r"\[([^\]]+)\](?::([0-9]+))?", endpoint)
            if not match:
                raise ValueError
            host, port = match[1], match[2] or port
            if ipaddress.ip_address(host).version != 6:
                raise ValueError
        elif endpoint.count(":") == 1:
            host, port = endpoint.rsplit(":", 1)
        if "%" in host:
            raise ValueError
        try:
            host = str(ipaddress.ip_address(host))
        except ValueError:
            host = host.removesuffix(".").encode("idna").decode("ascii").lower()
            if not host or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                                   for label in host.split(".")):
                raise ValueError from None
        if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
            raise ValueError
        return host, int(port)
    except (UnicodeError, ValueError):
        raise CliError("invalid_endpoint", "Use an SSH host and optional port, such as host.example:22 or [IPv6]:22.") from None


def request_external_enrollment(args, credential) -> int:
    host, port = external_endpoint(args.endpoint)
    origin = credential.origin
    if not origin.startswith("https://"):
        raise CliError("https_required", "Server enrollment requires the Sunport's HTTPS address.")
    command = [] if os.geteuid() == 0 else ["sudo", "-n"]
    with TemporaryDirectory(prefix="oo-enrollment-") as directory:
        runner = Path(directory) / "runner"
        try:
            subprocess.run(["curl", "-fsS", "--proto", "=https", "--max-time", "20", "-o", str(runner),
                            f"{origin}/join/delegated/server"], check=True, stdout=subprocess.DEVNULL)
            if not runner.read_bytes().endswith(b'main "$@"\n'):
                raise CliError("invalid_response", "The Sunport did not return a complete enrollment runner.")
            prepared = subprocess.run([*command, "sh", str(runner), "prepare-external", host, str(port)],
                                      input=hashlib.sha256(credential.token.encode()).hexdigest() + "\n",
                                      encoding="utf-8", stdout=subprocess.PIPE, timeout=150, check=True)
            result = json.loads(prepared.stdout)
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise CliError("invalid_response",
                           "The root enrollment helper must return exactly one JSON document on stdout.") from error
        except (OSError, subprocess.SubprocessError) as error:
            raise CliError("enrollment_prepare_failed", "The root helper could not prepare enrollment. "
                           "Run on the gateway server with root access and the gateway's connected oo credential.") from error
    approval = result.get("approval") if isinstance(result, dict) else None
    if not isinstance(approval, dict) or not isinstance(approval.get("id"), str) or not approval.get("external_enrollment"):
        raise CliError("invalid_response", "The Sunport did not return the external enrollment approval.")
    print(dumps({**result, "next": f"Decide in Approvals, then run oo approvals get {approval['id']}."}))
    return 0


def external_runner(approval: dict, origin: str) -> str | None:
    target = approval.get("external_enrollment")
    if (not isinstance(target, dict) or approval.get("status") != "approved" or approval.get("used_at")
            or not target.get("grant_expires_at")):
        return None
    reference = ["claim-external", approval.get("id"), *(target.get(field) for field in ("sunport", "bot", "host")),
                 str(target.get("port")), target.get("fingerprint")]
    if (target.get("origin") != origin or not origin.startswith("https://")
            or not all(isinstance(value, str) for value in reference)):
        raise CliError("invalid_response", "The Sunport did not return the approved enrollment target.")
    download = "curl -fsS --max-time 20 --proto '=https' -o \"$f\" " + shlex.quote(f"{origin}/join/delegated/server")
    complete = ("{ tail -n 1 \"$f\" | grep -qxF 'main \"$@\"' || "
                "{ echo 'The runner download was cut short: run this again.' >&2; false; }; }")
    runner = 'sudo sh "$f" ' + shlex.join(reference)
    cleanup = """trap 'rm -f "$f"' EXIT"""
    return f'(f="$(mktemp)" && {cleanup} && {download} && {complete} && {runner})'


def run(args, credential) -> int:
    if args.resource_command == "enroll-server":
        return request_external_enrollment(args, credential)
    if args.resource_command == "enroll":
        return request_enrollment(args, credential)

    def call(method: str, suffix: str, body: dict | None = None) -> dict:
        try:
            return auth.request(credential.origin, method, agents.agent_path(args.agent, suffix), token=credential.token,
                                body=body)
        except transport.RequestFailure as exc:
            answer = exc.details.get("body")
            # Only a Sunport without these routes answers 404 for an agent it knows.
            if exc.code == "api_not_found" and not (isinstance(answer, dict) and answer.get("error") == "agent_not_found"):
                raise CliError("management_unavailable", "This Sunport manages connected bots on their own servers only "
                                                         "after its next update.") from None
            raise

    if args.resource_command == "unmanage":
        result = call("POST", "/management/stop", {"disconnect": args.disconnect})
    elif args.status:
        result = call("GET", "/management")
    elif args.answer:
        state = call("GET", "/management")
        question = state.get("question") if isinstance(state.get("question"), dict) else None
        if state.get("state") != "needs_answer" or not question:
            raise CliError("question_not_open", f"{args.agent}'s management asks nothing now: oo agents manage "
                                                f"{args.agent} --status shows how far it got.")
        result = {"question": question, **call("POST", "/management/answer",
                                                {"question_id": question.get("id"), "answer": args.answer})}
    else:
        made = call("POST", "/server-code", {})
        if not isinstance(made.get("server_code"), str):
            raise CliError("invalid_response", "The Sunport returned no server code.")
        line = f"curl -fsSL {credential.origin.rstrip('/')}/join/{made['server_code']}/server | sudo sh"
        result = {**made, "command": line, "where": WHERE, "management": call("GET", "/management")}
    print(dumps(result))
    return 0
