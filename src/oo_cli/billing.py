"""Billing: the Sunport's balance and a trial's top-up, the low-balance alert, the charge records, the usage by
source, the spend estimate and the monthly server budget, as the dashboard's Billing pages show and change them."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from functools import partial
import re

from . import auth, old_names, transport
from .api_access import Client
from .display import dumps
from .errors import CliError


PATH = "/api/v1/billing/server-budget"
BALANCE = "/team-balance"
CHARGES = "/billing/platform-charges"
READS = {"charges": CHARGES, "usage": "/billing/usage-by-source", "estimate": "/billing/estimate"}
PERIOD = ("The period is this month in UTC unless --query gives range (today, current_week or current_month), or from "
          "and to (its first and last day), and timeZone.")
MAX_USD = Decimal("1000000")
CENTS = Decimal("0.01")


def add_parsers(groups, connection):
    billing = groups.add_parser("billing", parents=[connection],
                                help="the balance, alert, trial top-up, charges, usage by source, estimate and server budget",
                                description=(
        "Read the Sunport's balance with OpenOrange and what OpenOrange charged, set the low-balance "
        "alert, ask for a free trial's next free top-up, read the usage by source and the spend estimate, and read or "
        "change the monthly server budget, as Billing does. "
        "Reading needs billing.read and changing billing.write; setting the low-balance alert and asking for a top-up "
        "are also an administrator's, as on Billing (admin_required). Money is in US dollars."), epilog=(
        "examples:\n"
        "  oo billing balance\n"
        "  oo billing alert --below 25\n"
        "  oo billing top-up\n"
        "  oo billing charges --query range=current_month\n"
        "  oo billing charges --summary\n"
        "  oo billing usage\n"
        "  oo billing estimate --query range=current_week\n"
        "  oo billing server-budget --set 250"))
    billing.formatter_class = partial(billing.formatter_class, max_help_position=30)
    commands = billing.add_subparsers(dest="billing_command")
    commands.add_parser("balance", parents=[connection], help="the balance, this month's usage, the trial and its top-ups",
                        description=(
        "Print the Sunport's balance as JSON, as Billing shows it, with every amount in US dollars. balance "
        "has the balance (balanceUsd, heldUsd), its state (ok, low or empty), billingMode postpaid for an organization "
        "that is billed afterwards (then a balance below zero is what it owes), whether OpenOrange-paid models stop "
        "when it runs out (enforced) and are stopped now (paused), this month's OpenOrange usage (usage: calls and "
        "usageUsd by UTC day, by model and by service meter), a free trial's credit and next top-up (trial) and the "
        "latest top-ups (credits). balance is null when OpenOrange doesn't bill this Sunport. Next to it: the "
        "low-balance alert (alert), a top-up request still on its way (pendingTopUp) and the health of the charge "
        "records (chargeMirror). On a paid Sunport, computeAllowance is this UTC month's use against the allowance "
        "included per Sunport (busy vCPU-hours, egress GB, burst vCPU-hours), and machines is each machine's "
        "share: an agent or service VM by name, a removed VM (name null), and the Sunport's own server, whose "
        "traffic isn't counted in egress (countsEgress false). Going over never slows, blocks or charges anything; "
        "overAllowance only says whether allowance emails go out (allowance-notifications)."))
    allowance = commands.add_parser("allowance-notifications", parents=[connection], help="show or change notification-only compute allowance emails")
    allowance.add_argument("--set", choices=("off", "notify"), help="email at 80%% and 100%%, or turn emails off; never blocks traffic or charges overages")
    alert = commands.add_parser("alert", parents=[connection], help="show or change the low-balance alert",
                                description=(
        "Without options, print the low-balance alert in US dollars (belowUsd), who set it and when. "
        "--below sets the threshold in US dollars. --off and --default restore OpenOrange's own warning "
        "below 20% of the last top-up."), epilog=(
        "examples:\n"
        "  oo billing alert\n"
        "  oo billing alert --below 25\n"
        "  oo billing alert --off"))
    change = alert.add_mutually_exclusive_group()
    change.add_argument("--below", metavar="USD", help="warn below this balance, in US dollars, such as 25 or 12.50")
    change.add_argument("--default", "--off", action="store_true", help="go back to OpenOrange's own warning")
    commands.add_parser("top-up", parents=[connection], help="ask for a free trial's next free top-up", description=(
        "Ask OpenOrange for a free trial's next free top-up, as Top up for free on Billing does. A trial "
        "gets one while it has one left (trial.topUpsLeft in oo billing balance, null without a limit; none once the "
        "limit is used, or while trial.topUpEnabled is false), once its balance is used up and its cooldown has "
        "passed (trial.nextTopUpAt); otherwise the answer is top_up_not_available. The request goes to OpenOrange "
        "with the Sunport's next heartbeat: oo billing balance shows it as pendingTopUp, then OpenOrange's answer "
        "as trial.topUp, granted or refused with its reason: too_soon, balance_left, not_enrolled, or used_up when "
        "the free top-up is already used, for example taken in the OpenOrange app first. With none left, buy credit "
        "in the OpenOrange app to keep going. Asking again before then answers the same request."))
    charges = commands.add_parser("charges", parents=[connection], help="what OpenOrange charged, call by call or in totals",
                                  description=(
        "Print what OpenOrange charged for this Sunport's calls as JSON, as Billing › Charge records "
        "shows it: each charge with the request it matches (records; nextCursor reads the next page), or with "
        "--summary the period's totals, by line, by model and by day. The period is this month unless --query gives "
        "range (today, current_week or current_month), or from and to (its first and last day), and timeZone; "
        "filter=unmatched or filter=unpriced, limit and cursor choose the records. Charges name the key and the "
        "person behind each request. Services aren't calls: servicesThisMonth has what GPU machines, web search, "
        "backups and the others were charged this UTC month, whatever the period, in US dollars (usd), by meter and, "
        "where it counts them, by resource, such as a machine. gpu-hours is a GPU machine's running time and gpu-traffic its traffic, "
        "each with the environmentId it was rented as. A Sunport OpenOrange doesn't bill has no charges, and is "
        "refused. oo export charges saves the call records as CSV, without services."), epilog=(
        "examples:\n"
        "  oo billing charges\n"
        "  oo billing charges --query from=2026-09-01 --query to=2026-09-30 --query filter=unmatched\n"
        "  oo billing charges --summary --query range=current_week"))
    charges.add_argument("--summary", action="store_true", help="the period's totals by line, model and day instead")
    charges.add_argument("--query", action="append", metavar="NAME=VALUE", help="a period or filter input; repeatable")
    usage = commands.add_parser("usage", parents=[connection], help="the requests on keys no agent or API key holds, by source",
                                description=(
        "Print Billing's usage by source as JSON: the requests made with keys that are neither an agent's nor a "
        "registered API key, under the Sunport service whose keys they are (source: code, clem, chat_titles, security_scans, "
        "apps_builder, local_openclaw, proxy_admin or other), each key with its alias (null for requests without a "
        "key), its Code project or session, its requests and when it was last used (lastSeen). Where OpenOrange "
        "bills this Sunport, each source and key has what OpenOrange charged (charged; "
        "null when the charges can't be read), and sunportServices is the charge records' Sunport services line; "
        "elsewhere each has the model proxy's spend estimate in US dollars (spend). " + PERIOD + " Billing shows this month in "
        "UTC where OpenOrange bills."), epilog=(
        "examples:\n"
        "  oo billing usage\n"
        "  oo billing usage --query from=2026-09-01 --query to=2026-09-30"))
    estimate = commands.add_parser("estimate", parents=[connection], help="the period's spend as the model proxy estimated it",
                                   description=(
        "Print the spend estimate Billing and Overview show where OpenOrange doesn't bill this Sunport, "
        "as JSON: what the model proxy priced the period's requests at in US dollars (amountUsd), split between agents' keys, "
        "inference API keys and keys of no known type (breakdown), the requests without a known caller "
        "(unattributedRequests), the prompt cache's use (cache) and each day's amount (daily). A Sunport OpenOrange "
        "bills is refused: what it charged is in oo billing balance and oo billing charges. "
        + PERIOD), epilog=(
        "examples:\n"
        "  oo billing estimate\n"
        "  oo billing estimate --query range=current_week --query timeZone=Europe/Berlin"))
    for command in (usage, estimate):
        command.add_argument("--query", action="append", metavar="NAME=VALUE", help="a period input; repeatable")
    budget = commands.add_parser("server-budget", parents=[connection], help="show the budget and this month's servers, or change it",
                                 description=(
        "Read or change the Sunport's monthly server budget: what its agent VMs, service VMs, volumes, grown "
        "disks, own edge gateways, backups and snapshots may cost in a month, in US dollars: at the prices you pay "
        "once OpenOrange charges the Sunport for compute, at list price before. OpenOrange refuses a new VM that would take the month past it (server_budget_limit), unless "
        "enforced is false: the default then only warns. Without options, print the budget, who set it, this month's "
        "servers so "
        "far and by the end of the month, and a change still on its way to OpenOrange. --set changes it; --default "
        "goes back to the plan's default. Changing it needs a person signed in as themselves, never an agent's key, "
        "and the change reaches OpenOrange within a minute. Clem changes it as the administrator who asks; raising "
        "it waits for an administrator's click."), epilog=(
        "examples:\n"
        "  oo billing server-budget\n"
        "  oo billing server-budget --set 250\n"
        "  oo billing server-budget --default"))
    change = budget.add_mutually_exclusive_group()
    change.add_argument("--set", dest="monthly_usd", metavar="USD", help="the new budget in US dollars, such as 250 or 99.50")
    change.add_argument("--default", action="store_true", help="go back to the default for the Sunport's plan")


def dollars(value: str) -> Decimal | None:
    """US dollars as written, such as 250, $99.50 or 1,250; None when it is not a finite amount."""
    number = value.strip().removeprefix("$").strip()
    if "," in number:
        # Decimal accepts signs, digit separators and exponents; only commas have to group thousands.
        if not re.fullmatch(r"[+-]?\d{1,3}(?:,\d{3})+(?:\.\d*)?(?:[eE][+-]?\d+)?", number.replace("_", "")):
            return None
        number = number.replace(",", "")
    try:
        amount = Decimal(number)
    except InvalidOperation:
        return None
    return amount if amount.is_finite() else None


def amount(value: str) -> float:
    """US dollars with at most cents, from 0 to 1,000,000."""
    budget = dollars(value)
    if budget is None or budget < 0 or budget > MAX_USD or budget != budget.quantize(CENTS):
        raise CliError("invalid_server_budget", "Give the budget in US dollars from 0 to 1,000,000 with at most cents, such as 250.")
    return float(budget)


def below_cents(value: str) -> str:
    """The alert as Billing takes it: dollars with at most cents, above 0 and up to 1,000,000, counted in cents."""
    below = dollars(value)
    if below is None or below <= 0 or below > MAX_USD or below != below.quantize(CENTS):
        raise CliError("invalid_billing_alert", "Give the alert in US dollars above 0 and up to 1,000,000 with at most cents, such as 25.")
    return str(int(below * 100))


def customer_view(value):
    """VALUE as people see it: each amount the API counts in cents as the same field ending in Usd, in dollars, and
    left out where the API gives that field in dollars too; burst vCPU-hours by that name (the API
    names them after the capacity they come from)."""
    if isinstance(value, list):
        return [customer_view(item) for item in value]
    if not isinstance(value, dict):
        return value
    shown = {}
    for key, item in value.items():
        if not key.endswith("Ju"):
            shown["burstVcpuHours" if key.endswith("SurplusVcpuHours") else key] = customer_view(item)
        elif (usd := key.removesuffix("Ju") + "Usd") not in value:
            shown[usd] = None if item is None else in_dollars(item)
    return shown


def in_dollars(cents) -> str:
    """An amount the API counts in cents, in dollars, exactly."""
    try:
        amount = Decimal(str(cents))
    except InvalidOperation:
        amount = None
    if amount is None or not amount.is_finite():
        raise CliError("api_response_invalid", "The Sunport answered with an amount that isn't a number.")
    return format(amount.scaleb(-2), "f")


def print_customer_view(request: transport.Request) -> int:
    """Print what REQUEST answers as customer_view shows it."""
    raw = transport.run_buffered(request)
    if raw.strip():
        try:
            result = transport.decode_json(raw)
        except (ValueError, UnicodeError) as exc:
            raise CliError("api_response_invalid", "The Sunport did not return a readable answer.") from exc
        print(dumps(customer_view(result)))
    return 0


def run(args, credential) -> int:
    command = args.billing_command
    if command == "server-budget":
        return server_budget(args, credential)
    if command == "balance":
        print(dumps(customer_view(Client(credential).call("GET", BALANCE))))
        return 0
    if command in READS:
        path = READS[command] + ("/summary" if getattr(args, "summary", False) else "")
        return transport.run_request(transport.Request(method="GET", path="/api/v1" + path, base_url=credential.origin,
                                                   token=credential.token, queries=tuple(getattr(args, "query", None) or ())))
    client = Client(credential)
    if command == "allowance-notifications":
        result = client.call("PUT", BALANCE + "/allowance-notifications", {"overAllowance": args.set}) if args.set else client.call("GET", BALANCE + "/allowance-notifications")
    elif command == "top-up":
        result = client.call("POST", BALANCE + "/top-up", {})
    elif args.below is not None or args.default:
        result = client.call("PUT", BALANCE + "/alert",
                             {old_names.BALANCE_ALERT_KEY: None if args.default else below_cents(args.below)})
    else:
        result = {"alert": client.call("GET", BALANCE).get("alert")}
    print(dumps(customer_view(result)))
    return 0


def server_budget(args, credential) -> int:
    try:
        if args.monthly_usd is None and not args.default:
            result = auth.request(credential.origin, "GET", PATH, token=credential.token)
        else:
            body = {"monthlyUsd": None if args.default else amount(args.monthly_usd)}
            result = auth.request(credential.origin, "PUT", PATH, token=credential.token, body=body, sensitive=credential.token)
    except transport.RequestFailure as exc:
        # These routes answer 404 for nothing else: the Sunport doesn't have them yet.
        if exc.code == "api_not_found":
            raise CliError("server_budget_unavailable", "This Sunport shows its server budget only after its next update.") from None
        raise
    print(dumps(result))
    return 0
