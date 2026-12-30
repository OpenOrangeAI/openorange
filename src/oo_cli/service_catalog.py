"""oo services catalog: what each service the Sunport offers is for.

The words are the dashboard's service catalog's: what a service is, when to
use it, what you get, what it costs here, how long it takes to set up and who
may add it, with the command or dashboard page that adds it. Any key reads it,
an agent's own included. It names nothing added here: oo services list and
oo apps list show those.
"""

from __future__ import annotations

import textwrap

from . import auth, transport
from .display import dumps
from .errors import CliError

PATH = "/api/v1/service-catalog"
WIDTH = 100


def add_parser(commands, connection):
    catalog = commands.add_parser("catalog", parents=[connection], help="every service the catalog offers: what it's for and its cost",
                                  description=(
        "Print every service in the service catalog, in the dashboard's words: what it is, when to use it, what you "
        "get, what it costs here, how long it takes to set up and who may add it, with the oo command or the "
        "dashboard page that adds it. Any key reads it, an agent's own included. It names nothing added here: "
        "oo services list and oo apps list show those. A cost names prices only for a key that may read billing "
        "(billing.read), as an administrator's does; for any other it says how the service is paid for. When someone "
        "describes a need, suggest the service that fits, with its cost; add it only if they may. --json prints the "
        "API's JSON, with each page as a full link."), epilog=(
        "examples:\n"
        "  oo services catalog\n"
        "  oo services catalog --json"))
    catalog.add_argument("--json", action="store_true", dest="json_output", help="print the API's JSON")


def read(credential) -> list[dict]:
    try:
        result = auth.request(credential.origin, "GET", PATH, token=credential.token)
    except transport.RequestFailure as exc:
        if exc.code == "api_not_found":
            raise CliError("service_catalog_unavailable", "This Sunport has the service catalog after its next update. "
                                                          "Its Apps & tools page lists the services meanwhile.") from None
        raise
    services = result.get("services") if isinstance(result, dict) else None
    if not isinstance(services, list):
        raise CliError("invalid_response", "The Sunport returned an invalid answer.")
    return [service for service in services if isinstance(service, dict)]


def linked(service: dict, origin: str) -> dict:
    """The service with its dashboard page as a full link, as oo apps prints an app's page."""
    add = service.get("add")
    if isinstance(add, dict) and isinstance(add.get("page"), str) and add["page"].startswith("/"):
        return {**service, "add": {**add, "link": origin + add["page"]}}
    return service


def text(service: dict) -> str:
    """One service as a few readable lines."""
    lines = [f"{service.get('name')} ({service.get('id')})"]

    def field(label: str, value) -> None:
        if isinstance(value, str) and value:
            lines.append(textwrap.fill(value, WIDTH, initial_indent=f"  {label}", subsequent_indent="    "))

    field("", service.get("summary"))
    use_when = [item for item in service.get("useWhen") or [] if isinstance(item, str)]
    if use_when:
        lines.append("  Use it when:")
        lines.extend(textwrap.fill(item, WIDTH, initial_indent="    - ", subsequent_indent="      ") for item in use_when)
    field("You get: ", service.get("youGet"))
    field("Cost: ", service.get("cost"))
    field("Setup: ", service.get("setupTime"))
    field("Needs: ", service.get("needs"))
    add = service.get("add")
    if isinstance(add, dict):
        ways = [way for way in (add.get("command"), add.get("link")) if isinstance(way, str) and way]
        field("Add: ", " or ".join(ways))
    return "\n".join(lines)


def run(args, credential) -> int:
    services = [linked(service, credential.origin) for service in read(credential)]
    if args.json_output:
        print(dumps({"services": services}))
    else:
        print("\n\n".join(text(service) for service in services))
    return 0
