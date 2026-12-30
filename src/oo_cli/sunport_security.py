"""The security review inbox. Only a typed summary is sent to the Sunport."""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

from . import transport
from .api_access import Client
from .display import dumps
from .errors import CliError

PATH = "/security/reviews"
FIX_PATH = "/security/fix"
RUNNABLE = ("codeql", "osv-scanner", "trivy", "gitleaks", "strix", "shannon", "artex", "pentagi", "redamon", "hexstrike-ai", "openhack", "garak")
# Tools that test the chosen model itself and need no --target.
MODEL_TARGET = ("garak",)
# A review's scope. The Sunport lists the names each part may take (scopes, in oo sunport security) and refuses others.
SCOPE = ("source", "component", "control")
SCOPE_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")


def add_parser(commands, connection) -> None:
    parser = commands.add_parser("security", parents=[connection], help="review the Sunport's security checks",
        description="Read the current controls and evidence, and under scopes the sources, components and controls "
        "a review may name. Requires an administrator with sunport.root. "
        "Import only a summary. A complete, clean recheck must precede resolution.",
        epilog="examples:\n  oo sunport security\n  oo sunport security --import-summary receipt.json\n"
               "  oo sunport security --check manual/sunport/recovery\n"
               "  oo sunport security --run strix/app/access --target https://app.example --internet --permission-confirmed\n"
               "  oo sunport security --fix RUN_ID")
    choices = parser.add_mutually_exclusive_group()
    choices.add_argument("--import-summary", metavar="FILE", help="a JSON summary file, or - for stdin")
    choices.add_argument("--check", nargs="+", metavar="SOURCE/COMPONENT/CONTROL",
                         help="exit 1 if any named scope lacks a current, clear or closed review")
    for action, label in (("claim", "take ownership"), ("release", "give up ownership"),
                          ("resolve", "confirm a clean recheck and close")):
        choices.add_argument("--" + action, nargs=2, metavar=("SOURCE/COMPONENT/CONTROL", "REVISION"), help=label)
    choices.add_argument("--run", metavar="SOURCE/COMPONENT/CONTROL",
                         help="run a scanner: strix, artex and pentagi check several targets in one scan, the others one; "
                              "garak tests the chosen model and takes none")
    choices.add_argument("--fix", metavar="RUN_ID", help="hand a finding from a scan to an agent")
    parser.add_argument("--target", action="append", metavar="TARGET", help="URL, host, CIDR or local path; repeatable")
    parser.add_argument("--permission-confirmed", action="store_true",
                        help="needed by --run: you own every target or are allowed to test it. "
                             "An agent asks the person first and never confirms for them")
    parser.add_argument("--model", metavar="MODEL", help="any model the Sunport proxy serves; default is uncensored")
    parser.add_argument("--internet", action="store_true", help="allow internet egress during this run")
    parser.add_argument("--arg", action="append", metavar="ARG", help="extra argument passed to the tool; repeatable")
    parser.add_argument("--credential", action="append", metavar="NAME=VALUE", help="environment credential; repeatable")
    parser.add_argument("--finding", metavar="FINDING_ID", help="finding to fix; default is the run's first finding")
    parser.add_argument("--agent", metavar="AGENT_ID", help="agent to give the fix to; default is Clem")


def _summary(source: str) -> dict:
    # Validate the whole document before opening a request. Never include file contents in an error.
    error = CliError("invalid_security_review", "Supply a security summary JSON file. Leave out raw evidence.")
    try:
        if source == "-":
            text = sys.stdin.read(1_048_577)
        else:
            with Path(source).open(encoding="utf-8") as file:
                text = file.read(1_048_577)
        if len(text) > 1_048_576:
            raise error
        data = json.loads(text)
        if (not isinstance(data, dict) or set(data) != {*SCOPE, "observedAt", "validUntil", "sha256", "complete", "counts"}
                or not all(isinstance(data[k], str) and SCOPE_NAME.fullmatch(data[k]) for k in SCOPE)
                or not all(isinstance(data[k], str) and re.fullmatch(r"[0-9T:.+Z-]+", data[k]) for k in ("observedAt", "validUntil"))
                or not isinstance(data["sha256"], str) or not re.fullmatch("[0-9a-f]{64}", data["sha256"])
                or not isinstance(data["complete"], bool) or not isinstance(data["counts"], dict)
                or set(data["counts"]) != {"critical", "high", "medium", "low"}
                or not all(type(n) is int and 0 <= n < 2**53 for n in data["counts"].values())):
            raise error
        start, end = (datetime.fromisoformat(data[k]) for k in ("observedAt", "validUntil"))
        if start.tzinfo is None or end.tzinfo is None or end <= start:
            raise error
    except (ValueError, OSError, RecursionError, OverflowError):
        raise error from None
    return data


def _scope(value: str) -> dict:
    parts = value.split("/")
    if len(parts) != len(SCOPE) or not all(SCOPE_NAME.fullmatch(part) for part in parts):
        raise CliError("invalid_security_review",
                       "Use a source/component/control that oo sunport security lists under scopes.")
    return dict(zip(SCOPE, parts))


def _credentials(values: list[str] | None) -> list[dict]:
    output = []
    for value in values or ():
        name, sep, secret = value.partition("=")
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) or not secret or "\x00" in secret:
            raise CliError("invalid_security_review", "Use --credential NAME=VALUE with an environment name.")
        output.append({"name": name, "value": secret, "transport": "env"})
    return output


def run(args, credential) -> int:
    client = Client(credential)
    if args.run is not None:
        scope = _scope(args.run)
        if scope["source"] not in RUNNABLE:
            raise CliError("invalid_security_review", "Use a runnable tool from Security for --run.")
        targets = [value for value in (args.target or ()) if value.strip()]
        if not targets and scope["source"] not in MODEL_TARGET:
            raise CliError("invalid_security_review", "Give at least one --target for --run.")
        if not args.permission_confirmed:
            raise CliError("security_permission_not_confirmed",
                           "Add --permission-confirmed if you own these targets or are allowed to test them. "
                           "An agent asks the person first and adds it only on their yes.")
        body: dict = {"action": "run", **scope, "targets": targets, "permissionConfirmed": True}
        if args.model:
            body["model"] = args.model
        if args.internet:
            body["internet"] = True
        if args.arg:
            body["arguments"] = list(args.arg)
        credentials = _credentials(args.credential)
        if credentials:
            body["credentials"] = credentials
        try:
            answer = client.call("POST", PATH, body, long_wait=True)
        except transport.RequestFailure as exc:
            refused = exc.details.get("body")
            # A Sunport from before scans were confirmed takes no permissionConfirmed, and lists no scan log.
            if (isinstance(refused, dict) and refused.get("error") == "invalid_security_review"
                    and "records" not in client.call("GET", PATH)):
                raise CliError("sunport_release_too_old", "This Sunport's OpenOrange is older than the confirmation a scan needs "
                                                          "now, so nothing started. Update the Sunport, then run this again.") from None
            raise
        print(dumps(answer))
        return 0
    if args.fix is not None:
        if not re.fullmatch("[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}", args.fix):
            raise CliError("invalid_security_review", "Use a scan run id for --fix.")
        body = {"runId": args.fix}
        if args.finding:
            body["findingId"] = args.finding
        if args.agent:
            body["agentId"] = args.agent
        print(dumps(client.call("POST", FIX_PATH, body)))
        return 0
    if args.import_summary is not None:
        print(dumps(client.call("POST", PATH, {"action": "import", "receipt": _summary(args.import_summary)})))
        return 0
    for action in ("claim", "release", "resolve"):
        if change := getattr(args, action):
            scope, revision = change
            if not re.fullmatch("[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}", revision):
                raise CliError("invalid_security_review", "Use the current review revision.")
            print(dumps(client.call("POST", PATH, {"action": action, "revision": revision, **_scope(scope)})))
            return 0
    required = [_scope(name) for name in args.check or ()]
    result = client.call("GET", PATH)
    # A Sunport from before scopes were listed leaves a name it doesn't know to read as a missing review.
    listed = result.get("scopes") or {}
    for scope in required:
        for part, name in scope.items():
            if part in listed and name not in listed[part]:
                raise CliError("invalid_security_review", f"{name} is not a {part} this Sunport lists under scopes.")
    print(dumps(result))
    for scope in required:
        if not any(row["state"] in ("clear", "closed") and all(row["latest"][k] == v for k, v in scope.items())
                   for row in result["reviews"]):
            return 1
    return 0
