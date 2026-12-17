"""Shared browsers: one browser on its own machine that agents and people use together.

The commands call the /api/v1/browsers routes as the signed-in caller, so access
(browsers.view and browsers.use on browsers/<id>) and the driver lock are the
Sunport's. People log in to sites on the browser's screen in the dashboard,
never through oo.

Setting one up (create, plan, install, remove) needs browsers.manage on it and
hosts.manage, as Compute does; the Sunport checks the jobs' own grants too.
Creating its VM is a person's decision, on the browser's page in the dashboard,
and so is giving an agent access: `access` prints the link where a signed-in
person confirms it. Clem makes both decisions for the
administrator who asked it in chat (`vm`, `access`).
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import sys
from pathlib import Path
from urllib.parse import quote, urlencode

from . import confirm, transport, vm_files
from .compute import CAPACITY
from .display import dumps
from .errors import CliError

PATH = "/api/v1/browsers"
BROWSER_ID = re.compile(r"^brw-[a-z0-9]{8,40}$")
AGENT_ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
ACTIONS = ("tabs", "open", "navigate", "snapshot", "click", "type", "press", "scroll", "screenshot", "close", "upload")
# An action may include a cold browser start: the Sunport answers within 100 seconds, so oo waits a little longer.
# A screenshot is at most 8 MiB, sent as base64.
ACTION_SECONDS = 120
ACTION_BYTES = 12 * 1024 * 1024
PNG_HEADER = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR"
PNG_END = b"\0\0\0\0IEND\xaeB\x60\x82"
# needs-person and done were handoff and release, as commands and as routes: new → old. The old commands keep
# working for a while, and a Sunport from before the rename serves only the old routes.
OLD_NAMES = {"needs-person": "handoff", "done": "release"}


def add_parsers(groups, connection) -> None:
    browser = groups.add_parser("browser", parents=[connection], help="use a shared browser with people", description=(
        "A shared browser is one browser on its own machine that agents and the people an administrator chooses use "
        "together; people watch it on its screen in the dashboard, and browse there in tabs of their own. An agent's "
        "action takes its turn, and waits while another agent works or a person helps one (browser_person_driving). A "
        "person's own action takes no turn: it acts in their own tabs while agents go on. needs-person asks for a "
        "person, such as to log in: they help on the screen and press Done, and the agent's turn goes on. done ends an "
        "agent's turn and withdraws its ask, or gives the browser back for the person helping; an administrator who "
        "manages the browser ends someone else's help with it, as End their help on its page does. Typed text is never "
        "logged. upload sends a file from this computer to a page's file input; it stays on the browser's machine until "
        "that tab closes. "
        "create, plan, vm, install and remove set one up and take it down; creating its VM takes the compute "
        "permissions, as Create VM in Compute does. "
        "access gives an agent access when you manage access, or prints the link where such a person gives it."),
        epilog=(
        "examples:\n"
        "  oo browser list\n"
        "  oo browser create \"Supplier portals\" --size standard-4-8-60\n"
        "  oo browser act BROWSER_ID open --page https://example.com\n"
        "  oo browser act BROWSER_ID snapshot --tab TAB_ID\n"
        "  oo browser act BROWSER_ID click --tab TAB_ID --ref e12\n"
        "  oo browser act BROWSER_ID screenshot --tab TAB_ID --out page.png\n"
        "  oo browser act BROWSER_ID upload --tab TAB_ID --ref e15 --file video.mp4\n"
        "  oo browser needs-person BROWSER_ID \"Log in to the supplier site\"\n"
        "  oo browser done BROWSER_ID\n"
        "  oo browser people BROWSER_ID\n"
        "  oo browser access BROWSER_ID --agent sales-assistant\n"
        "  oo browser remove BROWSER_ID"))
    commands = browser.add_subparsers(dest="browser_command")
    commands.add_parser("list", parents=[connection], help="the shared browsers you may see")
    _browser(commands.add_parser("show", parents=[connection], help="one browser: its status, who drives, any ask for a person"))
    act = commands.add_parser("act", parents=[connection], help="one action in the browser")
    _browser(act)
    act.add_argument("action", choices=ACTIONS, help="tabs lists tabs; open opens one at --page; the rest act on --tab: "
                     "snapshot it, then click or type by a --ref from the snapshot; upload attaches --file to the "
                     "file input at --ref or --selector")
    act.add_argument("--tab", dest="tab_id", metavar="TAB_ID", help="the tab, from open or tabs")
    # --url already names the Sunport, as --sunport does.
    act.add_argument("--page", help="an http(s) address, for open and navigate")
    act.add_argument("--ref", help="an element ref from the latest snapshot, for click and type; for upload, the file "
                     "input, its label or the button that opens its picker (needed when the page has several)")
    act.add_argument("--selector", help="a CSS selector when no ref fits, for click, type and upload")
    act.add_argument("--text", help="for type: the field's new value, or - to read it from standard input")
    act.add_argument("--key", help="for press: a key such as Enter, Tab or Escape")
    act.add_argument("--direction", choices=("up", "down", "left", "right"), help="for scroll")
    act.add_argument("--amount", type=int, help="for scroll: pixels, 1 to 10000")
    act.add_argument("--offset", type=int, help="for snapshot: where a long snapshot continues")
    act.add_argument("--full-page", action="store_true", help="for screenshot: the whole page, not just the screen")
    act.add_argument("--out", metavar="FILE", help="save the screenshot as a PNG; without one in the answer, an existing file stays")
    act.add_argument("--file", metavar="FILE", help="for upload: the file to attach, up to 16 GiB, sent as it's read; the "
                     "page sees its name")
    _asking(commands.add_parser("needs-person", parents=[connection],
                                help="as an agent, ask for a person, such as to log in: prints the link to send them"))
    _browser(commands.add_parser("done", parents=[connection],
                                 help="end your turn and withdraw your ask, or give the browser back after helping "
                                 "(an administrator: end someone's help)"))
    _browser(commands.add_parser("people", parents=[connection], help="who may use a browser: people and agents, with their grants",
                                 description=(
        "Print who may use the browser as JSON, as its page lists them: everyone in the Sunport, each with their "
        "level on it (manage, control or view, or null) and their own exact grants on it, which oo permissions "
        "remove takes away (people); and the agents, each with use, view or null and its grants (agents, null unless "
        "you may read the list of agents). It lists everyone, so it needs people.read on everything, with no person "
        "denied, besides managing the browser (browsers.manage on it).")))
    access = commands.add_parser("access", parents=[connection], help="give an agent access, or print the link a person confirms",
                                 description=(
        "Only a person changes who may use a browser. A person who manages access (access.manage) gives it at once "
        "with their own key, and Clem does for the administrator who asked it in chat. Anyone "
        "else gets the link to the browser's page in the dashboard, where such a person checks the agent and its "
        "access and confirms: send them the link."))
    _browser(access)
    access.add_argument("--agent", required=True, metavar="AGENT_ID", help="the agent to give access, as oo agents list names it")
    access.add_argument("--level", choices=("use", "view"), default="use",
                        help="use drives the browser, taking turns with other agents (the default); view only sees it")
    create = commands.add_parser("create", parents=[connection], help="set up a shared browser: plan its VM",
                                 description=(
        "Plan a new shared browser's VM. Create it with oo browser vm, or with Create VM on the browser's page in "
        "the dashboard, whose link this prints. Once the VM is made, oo browser install installs the browser, or the "
        "page does. On OpenOrange capacity the VM has no public IP unless --public-ip."))
    create.add_argument("name", help="the browser's name, at most 60 characters")
    create.add_argument("--size", required=True, help="the VM's size, as oo vm inventory lists it")
    create.add_argument("--provider",
                        help="the provider: OpenOrange capacity when left out, or another provider oo vm inventory lists with Sunport access")
    create.add_argument("--region", help="the region: required off OpenOrange capacity, which picks a node with room")
    create.add_argument("--public-ip", action="store_true", help="on OpenOrange capacity, a VM with a public IP")
    _browser(commands.add_parser("plan", parents=[connection], help="plan its VM again, when the last plan failed or expired"))
    _browser(commands.add_parser("vm", parents=[connection], help="create its planned VM, with the compute permissions",
                                 description=(
        "Create the browser's planned VM, as Create VM on its page does: whoever manages the browser "
        "(browsers.manage) and holds the compute permissions (hosts.manage and jobs.create) may, an agent's key or "
        "an administrator's. Clem does it as the administrator who asked it in chat, when one did.")))
    _browser(commands.add_parser("install", parents=[connection], help="install the browser on its new VM, or again to repair it"))
    remove = commands.add_parser("remove", parents=[connection], help="remove a browser and its VM, with its logins and downloads")
    _browser(remove)
    confirm.risky(remove, "Remove the browser {browser}? Its VM goes, with its logins and downloads.")
    # Their old names, which keep working for a while.
    _asking(commands.add_parser("handoff", parents=[connection], help="old name of needs-person, kept for a while"))
    _browser(commands.add_parser("release", parents=[connection], help="old name of done, kept for a while"))


def _browser(parser) -> None:
    parser.add_argument("browser", metavar="BROWSER_ID", help="the browser's ID, from oo browser list")


def _asking(parser) -> None:
    _browser(parser)
    parser.add_argument("reason", help="what the person should do, at most 500 characters")
    parser.add_argument("--person", help="who should, by name, if someone in particular")


def _path(browser: str, *rest: str) -> str:
    if not BROWSER_ID.match(browser):
        raise CliError("invalid_arguments", "A browser's ID looks like brw-…; oo browser list shows them.")
    return "/".join((PATH, quote(browser, safe=""), *rest))


def _call(credential, method: str, path: str, body: dict | None = None, *, seconds: int = 30, limit: int = 256 * 1024):
    # The Sunport may say nothing until the browser answers, so the wait for its first byte is the whole limit too.
    raw = transport.run_buffered(transport.Request(method=method, path=path, base_url=credential.origin, token=credential.token,
                                                   json_value=body, timeout_seconds=seconds, max_time_seconds=seconds,
                                                   max_response_bytes=limit))
    try:
        result = transport.decode_json(raw) if raw else {}
    except (ValueError, UnicodeError):
        raise CliError("invalid_response", "The Sunport returned an invalid answer.") from None
    if not isinstance(result, dict):
        raise CliError("invalid_response", "The Sunport returned an invalid answer.")
    return result


def _linked(result: dict, credential) -> dict:
    """The browser's page on this Sunport, from the path the Sunport answers with."""
    if isinstance(result.get("url"), str) and result["url"].startswith("/"):
        result["link"] = credential.origin + result["url"]
    return result


def _renamed(credential, browser: str, route: str, body: dict) -> dict:
    """A route by its new name, or by its old one on a Sunport from before the rename."""
    try:
        return _call(credential, "POST", _path(browser, route), body)
    except transport.RequestFailure as exc:
        answer = exc.details.get("body")
        # The route's own 404 says browser_not_found; any other means the Sunport doesn't serve the new name yet.
        if exc.code != "api_not_found" or isinstance(answer, dict) and answer.get("error") == "browser_not_found":
            raise
    return _call(credential, "POST", _path(browser, OLD_NAMES[route]), body)


def create_body(args) -> dict:
    """New shared browser's request: a name and the VM's size, private on OpenOrange capacity unless asked otherwise."""
    name = args.name.strip()
    if not name or len(name) > 60:
        raise CliError("invalid_arguments", "Give the browser a name of at most 60 characters.")
    provider = args.provider or CAPACITY
    if provider != CAPACITY and args.public_ip:
        raise CliError("invalid_arguments", "--public-ip is for OpenOrange capacity; a VM elsewhere has one anyway.")
    if provider != CAPACITY and not args.region:
        raise CliError("invalid_arguments", "A VM off OpenOrange capacity needs --region.")
    compute = {"provider": provider, "size": args.size, **({"region": args.region} if args.region else {})}
    body = {"name": name, "compute": compute}
    if provider == CAPACITY and not args.public_ip:
        body["networkMode"] = "private_nat"
    return body


def action_body(args) -> dict:
    """The action's request, from only the options given; the Sunport checks what each action needs."""
    body: dict = {"action": args.action}
    text = args.text
    if text == "-":
        text = sys.stdin.read()
    for key, value in (("tabId", args.tab_id), ("url", args.page), ("ref", args.ref), ("selector", args.selector),
                       ("text", text), ("key", args.key), ("direction", args.direction), ("amount", args.amount),
                       ("offset", args.offset)):
        if value is not None:
            body[key] = value
    if args.full_page:
        body["fullPage"] = True
    if args.out is not None and args.action != "screenshot":
        raise CliError("invalid_arguments", "--out is for screenshot only.")
    if args.file:
        raise CliError("invalid_arguments", "--file is for upload only.")
    return body


def upload(args, credential) -> dict:
    """The file at --file for the page's file input, sent as it's read, as oo vm cp sends one: never held in memory."""
    if not args.tab_id or not args.file:
        raise CliError("invalid_arguments", "upload needs --tab and --file.")
    file = Path(args.file)
    if not file.is_file():
        raise CliError("invalid_arguments", f"No file at {args.file}.")
    size = file.stat().st_size
    if size > vm_files.UPLOAD_LIMIT:
        raise CliError("invalid_arguments", "upload sends a file of up to 16 GiB.")
    query = {"tabId": args.tab_id, "name": file.name}
    for key, value in (("ref", args.ref), ("selector", args.selector)):
        if value is not None:
            query[key] = value
    return vm_files._send(credential, _path(args.browser, "upload") + "?" + urlencode(query), size,
                          lambda write: vm_files._write_file(file, write), method="POST")


def _intact_png(data: bytes) -> bool:
    """Check chunk boundaries and checksums without decompressing the screenshot."""
    if not data.startswith(PNG_HEADER) or not data.endswith(PNG_END):
        return False
    offset = 8  # Skip the signature. Each chunk has a length, type, payload and CRC.
    limit = len(data) - len(PNG_END)
    pixels = False
    while offset < limit:
        size = int.from_bytes(data[offset:offset + 4], "big")
        end = offset + 8 + size
        if end + 4 > limit or binascii.crc32(data[offset + 4:end]) != int.from_bytes(data[end:end + 4], "big"):
            return False
        if size and data[offset + 4:offset + 8] == b"IDAT":
            pixels = True
        offset = end + 4
    return pixels


def _save_screenshot(path: str, image) -> None:
    try:
        data = base64.b64decode(image["data"], validate=True)
        if image["mimeType"] != "image/png" or not _intact_png(data):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise CliError("invalid_response", "The Sunport did not return a PNG screenshot.") from None
    # An ordinary write: the file keeps its permissions, owner and links, so a site that serves it still can.
    try:
        Path(path).write_bytes(data)
    except OSError:
        raise transport.RequestFailure("api_output_unwritable") from None


def run(args, credential) -> int:
    # An old command runs as its new name.
    command = {old: new for new, old in OLD_NAMES.items()}.get(args.browser_command, args.browser_command)
    if command == "list":
        print(dumps(_call(credential, "GET", PATH)))
        return 0
    if command == "show":
        print(dumps(_call(credential, "GET", _path(args.browser))))
        return 0
    if command == "act" and args.action == "upload":
        print(dumps(upload(args, credential)))
        return 0
    if command == "act":
        result = _call(credential, "POST", _path(args.browser, "actions"), action_body(args), seconds=ACTION_SECONDS,
                       limit=ACTION_BYTES)
        if args.out is not None:
            _save_screenshot(args.out, result.get("image"))
            print(json.dumps({"saved": args.out, "mimeType": "image/png"}))
            return 0
        print(dumps(result))
        return 0
    if command == "needs-person":
        if not args.reason.strip() or len(args.reason) > 500:
            raise CliError("invalid_arguments", "Give a reason of at most 500 characters.")
        body = {"reason": args.reason.strip(), **({"person": args.person.strip()} if args.person else {})}
        # The browser's page, for the person.
        print(dumps(_linked(_renamed(credential, args.browser, command, body), credential)))
        return 0
    if command == "done":
        print(dumps(_renamed(credential, args.browser, command, {})))
        return 0
    if command == "people":
        print(dumps(_call(credential, "GET", _path(args.browser, "people"))))
        return 0
    if command == "access":
        if not AGENT_ID.match(args.agent):
            raise CliError("invalid_arguments", "An agent's ID looks like sales-assistant; oo agents list shows them.")
        # The page where a person confirms it, unless the agent has that access already.
        body = {"agent": args.agent, "level": args.level}
        print(dumps(_linked(_call(credential, "POST", _path(args.browser, "access"), body), credential)))
        return 0
    if command == "create":
        # The browser's page, where its VM is created and its screen watched.
        print(dumps(_linked(_call(credential, "POST", PATH, create_body(args)), credential)))
        return 0
    if command in ("plan", "install", "vm"):
        print(dumps(_linked(_call(credential, "POST", _path(args.browser, command)), credential)))
        return 0
    if command == "remove":
        # Confirmed already; the API takes the browser's name, as the dashboard's dialog has it typed.
        browser = _call(credential, "GET", _path(args.browser)).get("browser")
        name = browser.get("name") if isinstance(browser, dict) else None
        print(dumps(_call(credential, "DELETE", _path(args.browser), {"confirmName": name})))
        return 0
    raise CliError("invalid_arguments", "Choose list, show, act, needs-person, done, people, access, create, plan, vm, install "
                   "or remove; oo browser --help shows them.")
