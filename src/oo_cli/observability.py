"""`oo observability`: the Observability page's reads, and the reliability snapshot.

Request health and prompt caching are per-model aggregates, with no people, keys or content in them. The
services section counts the calls agents make to services such as web search, as the Sunport records them.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from . import transport
from .errors import CliError
from .me import day

READS = {"requests": "/observability/request-health", "caching": "/observability/prompt-caching",
         "reliability": "/reliability/snapshot"}
PERIOD = ("The period is this month unless --query gives range (today, current_week or current_month), or from and to "
          "(its first and last day, at most 31 days), and timeZone.")


def add_parsers(groups, connection) -> None:
    observability = groups.add_parser("observability", parents=[connection],
                                      help="request health, prompt caching, service calls and reliability",
                                      description=(
        "Read what the Observability page shows, as JSON: request health, prompt caching and the calls agents make "
        "to services such as web search, and the Sunport's reliability snapshot. Services needs billing.read, and "
        "the others sunport.read."), epilog=(
        "examples:\n"
        "  oo observability requests --query range=today\n"
        "  oo observability caching\n"
        "  oo observability services --from 2026-09-01 --to 2026-09-30\n"
        "  oo observability reliability"))
    commands = observability.add_subparsers(dest="observability_command")
    requests = commands.add_parser("requests", parents=[connection], help="requests, failures and latency, by time and model",
                                   description=(
        "Print request health as JSON: how many model requests there were and how many of them failed, the median "
        "and 95th-percentile latency of those that succeeded, and each model's most common error status, in "
        "total, by model, and by hour or day. " + PERIOD))
    caching = commands.add_parser("caching", parents=[connection], help="how much of each model's input came from its cache",
                                  description=(
        "Print prompt caching as JSON: for each model that caches prompts, its requests and input tokens, how many "
        "were read from and written to the cache, its hit rate by hour or day, and what caching saved at list "
        "prices; and the models that don't cache. " + PERIOD))
    for command in (requests, caching):
        command.add_argument("--query", action="append", metavar="NAME=VALUE", help="a period input; repeatable")
    services = commands.add_parser("services", parents=[connection], help="calls to services such as web search, by service",
                                   description=(
        "Print the calls agents made to services such as web search, as JSON, as the Observability page's Services "
        "shows them: by service, provider and meter, each with its calls, errors, quantity, time taken and cost, "
        "and when it was last used. The period is this month by UTC days unless --from and --to give its first and "
        "last day; --daily splits it by day, for at most 31 days."))
    services.add_argument("--from", dest="period_from", metavar="DATE", help="the period's first day, such as 2026-09-01")
    services.add_argument("--to", dest="period_to", metavar="DATE", help="the period's last day, such as 2026-09-30")
    services.add_argument("--daily", action="store_true", help="one row per day, service and provider")
    commands.add_parser("reliability", parents=[connection], help="the Sunport's latest reliability snapshot",
                        description=(
        "Print the latest reliability snapshot the Sunport collected, as JSON. Until it has collected one, the "
        "answer is reliability_snapshot_unavailable with its reason."))


def period(args) -> tuple[str, str]:
    """The UTC days the services read counts: its first day, and the day after its last, as the route takes them."""
    if args.period_from is None and args.period_to is None:
        first = datetime.now(timezone.utc).date().replace(day=1)
        return first.isoformat(), date(first.year + first.month // 12, first.month % 12 + 1, 1).isoformat()
    if args.period_from is None or args.period_to is None:
        raise CliError("invalid_period", "Give both --from and --to, or neither.")
    first, last = date.fromisoformat(day(args.period_from, "--from")), date.fromisoformat(day(args.period_to, "--to"))
    if last < first:
        raise CliError("invalid_period", "--to is the period's last day, on or after --from.")
    return first.isoformat(), (last + timedelta(days=1)).isoformat()


def run(args, credential) -> int:
    command = args.observability_command
    if command == "services":
        first, after = period(args)
        path, queries = "/service-usage/" + ("daily" if args.daily else "summary"), (f"from={first}", f"to={after}")
    else:
        path, queries = READS[command], tuple(getattr(args, "query", None) or ())
    return transport.run_request(transport.Request(method="GET", path="/api/v1" + path, queries=queries,
                                                   base_url=credential.origin, token=credential.token))
