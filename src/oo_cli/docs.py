"""`oo docs`: OpenOrange's docs, as the signed-in Sunport's own release has them."""

from __future__ import annotations

from .api_access import Client
from .display import printable


def add_parser(groups, connection) -> None:
    docs = groups.add_parser("docs", parents=[connection], help="what OpenOrange can do: list its docs, or read a page",
                             description=(
        "Print OpenOrange's docs as this Sunport's release has them: what people and agents can do, where to click, the "
        "oo command, who may do it and the limits. Without a page, list every page's address with what it covers. "
        "docs.openorange.ai shows the latest release's pages at the same addresses."), epilog=(
        "examples:\n"
        "  oo docs\n"
        "  oo docs /compute/create-a-service-vm"))
    docs.add_argument("page", nargs="?", metavar="PAGE", help="a page's address from the list")


def run(args, credential) -> int:
    client = Client(credential)
    if args.page is None:
        for address, description in client.call("GET", "/docs")["pages"].items():
            print(printable(f"{address}: {description}"))
        return 0
    page = client.call("GET", "/docs", query={"page": "/" + args.page.strip("/")})
    for line in (f"# {page['title']}", "", *page["markdown"].split("\n")):
        print(printable(line))
    return 0
