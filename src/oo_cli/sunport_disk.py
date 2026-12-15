"""`oo sunport disk`: the Sunport's own server disk, as Settings › Server disk shows it, as the hosts.disk,
hosts.disk-grow and hosts.disk-prune jobs, and Grow disks automatically (`auto-grow`, /api/v1/disk-auto-grow).

Reading it takes hosts.read; growing it and freeing up space on it hosts.manage, all with jobs.create, and those two
are an administrator's. A grow is handed to OpenOrange, which applies it in a job of its own: the grow's job ends at
once, and the disk read again shows `busy` until OpenOrange's is done. Freeing up space runs the host's low-disk prune
now and ends when it does.
"""

from __future__ import annotations

import argparse
import json
import sys

from . import confirm, jobs
from .api_access import Client
from .errors import CliError
from .transport import RequestFailure


PRUNE_REMOVAL = (
    "It deletes for good the images newer ones replaced, Docker's build cache, install downloads and journal files "
    "over 1 GB. It may also clear just enough of the oldest request text to rewrite the request log, unless its disk "
    "budget is No limit. Usage and billing data, files and running services stay. Nothing restarts."
)


def add_parser(commands, connection, wait_options) -> None:
    disk = commands.add_parser("disk", parents=[connection], help="the Sunport's own server disk: growing it, freeing space",
                               description=(
        "The Sunport's own server disk, as Settings › Server disk shows it: the disk its database, agents' workspaces "
        "and release images live on. Only a Sunport on OpenOrange's own servers can grow it for now. Each command runs "
        "a job and follows it to its end: exit 0 done, 1 failed, 124 timed out while the job continues (oo jobs wait "
        "JOB_ID). Reading it needs hosts.read; growing it and freeing up space on it hosts.manage, all with jobs.create. "
        "Only an administrator grows it or frees space, and Clem's request waits for an administrator's click."), epilog=(
        "examples:\n"
        "  oo sunport disk show\n"
        "  oo sunport disk prune\n"
        "  oo sunport disk grow 80 --price 1.20 --restart\n"
        "  oo sunport disk grow 100 --price 2.40\n"
        "  oo sunport disk auto-grow on --max-gb 200"), formatter_class=argparse.RawDescriptionHelpFormatter)
    actions = disk.add_subparsers(dest="disk_command")
    show = actions.add_parser("show", parents=[connection], help="the disk, and the sizes it can grow to", description=(
        "Print the disk as the job's result: its size (diskGb), its size's disk (profileGb), the GB beyond it (extraGb, "
        "billed at priceUsdPerGbMonth: extraMonthlyListUsd a month), the sizes it can grow to now with the monthly price "
        "of each (sizes), the biggest (maxGb), whether a bigger disk applies while it runs (growsLive) and whether "
        "another job runs on the Sunport (busy). diskGb is null where it can't grow yet. prune says whether the disk is "
        "low (under limitBytes free, or a tenth of it) and what the host's last low-disk prune freed (lastPrune)."))
    prune = actions.add_parser("prune", parents=[connection], help="free up space on a low disk",
                               description=(
        f"Free up space now. {PRUNE_REMOVAL} It frees nothing unless the disk is low. While an update, or the agent "
        "refreshes after one, holds it, it says busy at once: the update frees space itself, so try again after it. "
        "The job's result says what it freed (pruned, "
        "freedBytes), the disk after it (freeBytes, limitBytes, low), and without a prune why (reason: not_low or busy). "
        "If the disk stays low, grow it (oo sunport disk grow). It asks first, or takes --yes. "
        "To run the cleanup while keeping all request text, use oo run hosts.disk-prune."))
    confirm.risky(prune, prune_change)
    grow = actions.add_parser("grow", parents=[connection], help="grow the disk; it never shrinks again", description=(
        "Grow the disk to GB, one of the sizes oo sunport disk show lists. It never shrinks again, and the GB beyond its "
        "size's disk are charged each month to the prepaid balance, counting toward the monthly server budget. --price "
        "is that size's monthlyListUsd, which you accept; without it the job fails with the price "
        "(sunport_disk_price_confirmation_required). --restart restarts the Sunport so the bigger disk applies now: "
        "everything here is offline for about 20 seconds, then chats, agents and the dashboard pick up again. Without "
        "it, the disk applies when the Sunport next starts. The job ends once OpenOrange took the grow (platformJobId, "
        "fromGb, toGb, applies: live, restart or next_start); oo sunport disk show then says busy until it is done. It "
        "asks first, or takes --yes."))
    grow.add_argument("size", type=int, metavar="GB", help="the new size in GB")
    grow.add_argument("--price", metavar="USD", help="that size's monthly price in USD (monthlyListUsd), which you accept")
    grow.add_argument("--restart", action="store_true",
                      help="restart the Sunport so the disk applies now: offline for about 20 seconds")
    confirm.risky(grow, grow_change)
    auto = actions.add_parser("auto-grow", parents=[connection], help="grow disks automatically when they stay low",
                              description=(
        "Grow disks automatically: a disk of this Sunport's, its own server disk or an agent's, that stays nearly full "
        "after its own cleanup grows by one step of 10 GB, once each time it runs low, at that size's listed monthly "
        "price, counting toward the monthly server budget and without a restart; then administrators hear what grew "
        "and its new monthly price. Where it can't grow, or with it off, they hear why and how to make room. It is on "
        "unless an administrator turned it off. Without STATE it prints the setting (enabled, maxGb: the biggest size "
        "it grows a disk to, null for no limit of its own; changedBy, changedAt). Reading it needs settings.read; "
        "changing it is an administrator's, and Clem's change waits for an administrator's click."))
    auto.add_argument("state", nargs="?", choices=("on", "off"), help="turn it on or off")
    limit = auto.add_mutually_exclusive_group()
    limit.add_argument("--max-gb", type=int, metavar="GB", help="with on: grow no disk past GB (10 or more)")
    limit.add_argument("--no-max", action="store_true", help="with on: no limit of its own")
    for command in (show, prune, grow):
        command.add_argument("--no-wait", action="store_true", help="print the accepted job instead of following it")
        wait_options(command)


def grow_change(args) -> str:
    price = f" at ${args.price} a month at list price for the disk beyond its size's" if args.price else ""
    when = ("The Sunport restarts to take it: everything here is offline for about 20 seconds (no restart where its "
            "server grows a running disk)." if args.restart
            else "It applies when the Sunport next starts, or at once where its server grows a running disk.")
    return f"Grow this Sunport's disk to {args.size} GB{price}? {when} A bigger disk can't be shrunk again."


def prune_change(_args) -> str:
    return f"Free up space on this Sunport's disk? {PRUNE_REMOVAL}"


def auto_grow(args, credential) -> int:
    if args.state != "on" and (args.max_gb is not None or args.no_max):
        raise CliError("invalid_arguments", "Say on with --max-gb or --no-max.")
    client = Client(credential)
    change = {"enabled": args.state == "on", **({"maxGb": args.max_gb} if args.max_gb is not None else {}),
              **({"maxGb": None} if args.no_max else {})}
    result = client.call("PUT", "/disk-auto-grow", change) if args.state else client.call("GET", "/disk-auto-grow")
    print(json.dumps(result))
    return 0


def run(args, credential) -> int:
    if getattr(args, "disk_command", None) == "auto-grow":
        return auto_grow(args, credential)
    if getattr(args, "disk_command", None) == "prune":
        capability, params = "hosts.disk-prune", {"clearRequestText": True}
    elif getattr(args, "disk_command", None) == "grow":
        capability, params = "hosts.disk-grow", {"sizeGb": args.size, **({"acceptMonthlyListUsd": args.price} if args.price else {}),
                                                 **({"restart": True} if args.restart else {})}
    else:
        capability, params = "hosts.disk", {}
    try:
        result = jobs.submit(credential, capability, params)
    except RequestFailure as failure:
        body = failure.details.get("body")
        issues = body.get("issues") if isinstance(body, dict) and body.get("error") == "invalid_job_params" else None
        if not ("clearRequestText" in params and failure.code == "api_bad_request"
                and isinstance(issues, list) and len(issues) == 1 and isinstance(issue := issues[0], dict)
                and issue.get("code") == "unrecognized_keys" and issue.get("path") == []
                and issue.get("keys") == ["clearRequestText"]):
            raise
        print("This Sunport release frees up space without clearing request text.", file=sys.stderr)
        result = jobs.submit(credential, capability, {})
    if getattr(args, "no_wait", False):
        print(json.dumps(result))
        return 0
    return jobs.wait(credential, result["job"]["id"], getattr(args, "timeout", 300.0), getattr(args, "interval", 2.0),
                     token_file=getattr(args, "token_file", None), conversation_bound=result.get("conversationBound"))
