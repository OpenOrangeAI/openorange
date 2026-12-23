"""Administrator reads of the Sunport's main server, through the typed diagnostics job."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from time import sleep

from . import jobs
from .errors import CliError


def add_parsers(commands, connection, wait_options) -> None:
    for view in ("logs", "events", "storage", "properties"):
        command = commands.add_parser(view, parents=[connection], help=f"read the main server's {view}", description=(
            "Read main-server diagnostics or selected agent VM gateway logs, lifecycle events and service settings. Only administrators, and Clem in an administrator's own "
            "turn, may run this. Request and response content is never shown. Logs and events default to the last "
            "hour; the maximum window is 6 hours. The command submits a job and follows it to its end."))
        if view not in ("storage", "properties"):
            command.add_argument("--since", default="1h", metavar="1h|30m|ISO", help="window start (default: 1h ago)")
            command.add_argument("--until", metavar="ISO", help="window end (defaults to the next whole second, which oo waits for)")
        if view != "storage":
            command.add_argument("--service", action="append", help="agent:<id> reads its VM; logs accepts main-server services; properties accepts jobs/updater/clem; repeat to narrow")
        if view == "logs":
            command.add_argument("--grep", help="literal text to match, at most 200 characters")
        wait_options(command)


def timestamp(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError()
        return parsed
    except ValueError as error:
        raise CliError("invalid_arguments", "Use an ISO datetime with a time zone.") from error


def run(args, credential) -> int:
    params = {"view": args.sunport_command}
    if args.sunport_command not in ("storage", "properties"):
        max_window = timedelta(hours=6)
        if args.until:
            until = timestamp(args.until)
        else:
            now = datetime.now(timezone.utc)
            current_second = now.replace(microsecond=0)
            until = current_second + timedelta(seconds=1)
        relative = re.fullmatch(r"([0-9]+)([hm])", args.since)
        since = (until - timedelta(**{"hours" if relative[2] == "h" else "minutes": int(relative[1])})
                 if relative else timestamp(args.since))
        if not args.until and not relative and current_second - since <= max_window < until - since:
            until = since + max_window
        if not timedelta(0) <= until - since <= max_window:
            raise CliError("invalid_arguments", "The window must be ordered and at most 6 hours.")
        if not args.until and until > now:
            sleep((until - now).total_seconds())
        params.update(since=since.isoformat(timespec="seconds"), until=until.isoformat(timespec="seconds"))
    if args.sunport_command != "storage":
        if args.service:
            params["services"] = args.service
    if args.sunport_command == "logs":
        if args.grep is not None:
            params["grep"] = args.grep
    result = jobs.submit(credential, "hosts.server-diagnostics", params)
    return jobs.wait(credential, result["job"]["id"], getattr(args, "timeout", 300.0), getattr(args, "interval", 2.0),
                     token_file=getattr(args, "token_file", None), conversation_bound=result.get("conversationBound"))
