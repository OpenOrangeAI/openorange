"""`oo artifacts`: HTML pages an agent or a person publishes on the Sunport and keeps changing.

An artifact is a Megabrain source holding one HTML page, published: the Sunport serves its newest version live, from an
origin of its own, to its owner, or to anyone who has its link without signing in, while its owner shares it. Publishing
keeps the page in Megabrain (oo megabrain), and a republish keeps its next version; open live pages reload automatically.
The commands call /api/v1/megabrain/sources and /api/v1/artifacts and print their JSON. Only a search for public templates
needs no sign-in.
"""

from __future__ import annotations

import base64
from contextlib import contextmanager
from pathlib import Path
import re
import sys
from urllib.parse import quote, urlsplit

from . import confirm, credentials, managed, megabrain, transport
from .display import dumps
from .errors import CliError
from .megabrain import CONTENT_BYTES, REQUEST_BYTES, ROUTES as MEGABRAIN

ROUTES = {"artifacts": "/api/v1/artifacts"}
# Who may open a page, in the words people see beside it, and the API's audience for each.
WHO = {"me": "owner", "link": "link"}
# An artifact by its ID, its megabrain:source/ reference, or its link: the source's ID at the end.
ID = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?:@[0-9]+)?/?$")
# Or a link an earlier release gave, on the page's own host: art-<the ID without dashes>.
HOST = re.compile(r"^art-([0-9a-f]{8})([0-9a-f]{4})([0-9a-f]{4})([0-9a-f]{4})([0-9a-f]{12})\.")


def _artifact(parser) -> None:
    # Resolve links before confirmation so the prompt names just the ID, never a private URL.
    parser.add_argument("artifact", type=_artifact_id, help="its ID, megabrain:source/ reference or link")


def add_parsers(groups, connection) -> None:
    artifacts = groups.add_parser("artifacts", parents=[connection], help="HTML pages you publish and change live",
                                  description=(
        "Publish an HTML page (a mockup, a report, a small tool) on this Sunport and share its link: it opens in the web "
        "chat, from Mattermost or Slack, or in a browser, without signing in. Change it "
        "by publishing the same file again with --to: the link stays, and open live pages reload automatically. "
        "The page is kept in Megabrain as its owner's source with every version, so oo megabrain search finds it for "
        "them.\n\n"
        "Write one self-contained HTML file: its own CSS and JavaScript inline or from https CDNs; it can't call "
        "other hosts (fetch, XHR and WebSocket reach only its own origin), post forms or reach the Sunport's "
        "session. Who may open it: me (the default: you, or the person you work for, and their agents) or link (anyone "
        "who has the link, without an account, as people in a shared channel need; it isn't listed or found in "
        "search). Post the link the command prints. For one reviewed version anyone can download, see oo artifacts "
        "public."), epilog=(
        "examples:\n"
        "  oo artifacts publish mockup.html --title \"Pricing page mockup\" --audience link\n"
        "  oo artifacts publish mockup.html --to ARTIFACT_ID --note \"Bigger sign-up button\"\n"
        "  oo artifacts versions ARTIFACT_ID\n"
        "  oo artifacts share ARTIFACT_ID --to link\n"
        "  oo artifacts list-on-explore ARTIFACT_ID on\n"
        "  oo artifacts explore --query pricing\n"
        "  oo artifacts explore --mine\n"
        "  oo artifacts explore --public --query calculator\n"
        "  oo artifacts copy ARTIFACT_ID --version 2 --include-html\n"
        "  oo artifacts get ARTIFACT_ID --output mockup.html\n"
        "  oo artifacts list"))
    commands = artifacts.add_subparsers(dest="artifacts_command")
    publish = commands.add_parser("publish", parents=[connection], help="publish a page, or its next version",
                                  description=(
        "Keep FILE in Megabrain as an HTML page and publish it, then print the artifact: its id, version, url (the page "
        "in the dashboard, for you) and, shared, link (the link to post). With --to, keep FILE as the next version of "
        "that artifact instead: its link stays and open "
        "pages reload. Only its owner, or an agent acting for them, adds a version. Pages are at most just under 6 MiB; "
        "the API refuses larger sources with artifact_too_large."))
    publish.add_argument("file", help="the HTML file")
    publish.add_argument("--title", help="its title, at most 200 characters (default: the file's name); a new page only")
    publish.add_argument("--to", metavar="ARTIFACT_ID", help="publish FILE as the next version of this artifact")
    publish.add_argument("--audience", choices=WHO,
                         help="who may open a new page: me (default) or link; a republish keeps it "
                              "(oo artifacts share changes it)")
    publish.add_argument("--note", help="what this version changed, in a line people read beside it")
    commands.add_parser("list", parents=[connection], help="your artifacts, and others you find in Megabrain, newest "
                                                           "change first")
    explore = commands.add_parser("explore", parents=[connection], help="find pages shared on Explore",
                                  description="Find pages their owners listed on Explore that you may open. Featured "
                                              "pages appear first. Open url to see the live page. With --public, find "
                                              "approved templates instead. With --mine, list your own pages and your "
                                              "agents' instead, on Explore or not, newest change first; audience "
                                              "says who may open each. Only public results show HTML as text at "
                                              "url and include downloadUrl to save the file. "
                                              "To continue, repeat the same filters with --cursor and the nextCursor "
                                              "from the last page.")
    explore.add_argument("--query", help="all these words in the title, ignoring case and accents (up to 500 characters)")
    scope = explore.add_mutually_exclusive_group()
    scope.add_argument("--author-of", metavar="ARTIFACT_ID", help="pages by the author of this listed page")
    scope.add_argument("--mine", action="store_true", help="your own pages and your agents', on Explore or not")
    scope.add_argument("--public", action="store_true", help="search this Sunport's public templates without signing in")
    explore.add_argument("--cursor", help="nextCursor from the previous page")
    listing = commands.add_parser("list-on-explore", parents=[connection], help="show or hide a page on Explore",
                                  description="List a page you own or one owned by your agent, so everyone who may open it "
                                              "finds it there. Share its link first. Removing it keeps its audience and "
                                              "link. "
                                              "With megabrain.manage you can remove any listed page you may read.")
    _artifact(listing)
    listing.add_argument("state", choices=("on", "off"), help="on lists the page, off removes it from Explore")
    confirm.risky(listing, lambda args: (f"Remove page {args.artifact} from Explore? Its link still works. "
                                        "To list it again, you must own the page or the agent that owns it.")
                  if args.state == "off" else None)
    feature = commands.add_parser("feature", parents=[connection], help="pin or unpin a listed page on Explore",
                                  description="Feature a listed page at the top of Explore or stop featuring it. "
                                              "Requires megabrain.manage and access to the page.")
    _artifact(feature)
    feature.add_argument("state", choices=("on", "off"), help="on features the page, off leaves it listed")
    copy = commands.add_parser("copy", parents=[connection], help="make a private copy of one HTML version",
                               description="Choose a version with oo artifacts versions or oo artifacts explore --public. "
                                           "Its HTML, including scripts and embedded data, becomes a new private page "
                                           "with its own link and history. Changes to either page leave the other alone.")
    _artifact(copy)
    copy.add_argument("--version", dest="number", metavar="N", type=int, required=True, help="the exact version to copy")
    copy.add_argument("--include-html", action="store_true", required=True,
                      help="confirm copying all the HTML, including embedded data and scripts")
    copy.add_argument("--title", help="up to 200 characters (default: the original title)")
    copy.add_argument("--public", action="store_true",
                      help="copy a template from oo artifacts explore --public. Check the HTML before opening your "
                           "copy. Scripts blocked in the preview can run in the copy.")
    pending = commands.add_parser("public-pending", parents=[connection],
                                  help="list public template submissions awaiting your review as an administrator")
    pending.add_argument("--cursor", help="nextCursor from the previous page")
    public = commands.add_parser("public", parents=[connection], help="submit, approve or remove a public template",
                                 description="Sign in as yourself. As the owner, share a page's link and submit "
                                             "its current version for an administrator's approval. If you're an "
                                             "administrator, submitting publishes it immediately. Check the exact HTML "
                                             "with oo artifacts get first. Anyone can see the title and download the "
                                             "file, including scripts and embedded data. A new version takes it down. "
                                             "Removing a template cannot recall copies.")
    _artifact(public)
    public.add_argument("action", choices=("submit", "approve", "remove"), help="the owner or an administrator can remove it")
    public.add_argument("--version", dest="number", metavar="N", type=int, help="reviewed version, required to submit or approve")
    public.add_argument("--include-html", action="store_true",
                        help="include the full file, required to submit or approve")
    confirm.risky(public, _public_question)
    show = commands.add_parser("show", parents=[connection], help="one artifact: title, version, audience, link")
    _artifact(show)
    versions = commands.add_parser("versions", parents=[connection], help="the artifact's HTML versions, with notes",
                                   description="Print the artifact's HTML versions, oldest first: number, note, when "
                                               "and by whom. Incompatible file versions remain in Megabrain. Its url "
                                               "opens the newest; URL?v=N opens version N held still for you. A shared "
                                               "link opens the newest alone.")
    _artifact(versions)
    share = commands.add_parser("share", parents=[connection], help="set who may open a page",
                                description="Set who may open the artifact: me (its owner: you, or the person you "
                                            "work for, and their agents) or link (anyone who has the link, without "
                                            "an account; only its owner finds it in Megabrain). It prints the artifact "
                                            "with its link to post: its page's address, which opens for anyone while "
                                            "it's shared. Setting me ends the link at once, and sharing again opens "
                                            "the same address again. A page shared with a "
                                            "team or everyone before stays so until you set this. People who lose "
                                            "access cannot open or reload it, but a copy already loaded may remain "
                                            "visible. Its owner, or who may change its source, sets it.")
    _artifact(share)
    share.add_argument("--to", dest="who", choices=WHO, required=True, help="me or link")
    get = commands.add_parser("get", parents=[connection], help="print a version's exact HTML, to edit it",
                              description="Print the HTML of the artifact's newest version, or of --version N, to "
                                          "standard output or --output.")
    _artifact(get)
    get.add_argument("--version", dest="number", metavar="N", type=int, help="that version instead of the newest")
    get.add_argument("--output", help="write it to this file instead of standard output")
    unpublish = commands.add_parser("unpublish", parents=[connection], help="stop serving a page; Megabrain keeps it",
                                    description="Stop serving the artifact. A copy already loaded may remain visible. "
                                                "Its source stays in Megabrain; delete it there with oo megabrain source "
                                                "delete.")
    _artifact(unpublish)


def _public_question(args) -> str:
    if args.action == "remove":
        if args.number is not None or args.include_html:
            raise CliError("invalid_arguments", "Leave --version and --include-html out when removing a template.")
        return f"Withdraw the submission or remove the public template for {args.artifact}? Existing copies remain."
    # A workflow preview may still have a placeholder for the version.
    if args.number is None or (isinstance(args.number, int) and args.number < 1) or not args.include_html:
        raise CliError("invalid_arguments", "Review the full HTML, then give --version N and --include-html.")
    version = f"version {args.number} of {args.artifact}"
    question = (f"Submit {version} for publication? If you're an administrator, it goes public immediately."
                if args.action == "submit" else f"Approve and publish {version} now?")
    return f"{question} After publication, anyone can download the full HTML, including scripts and embedded data."


def public_templates(args, credential) -> int:
    """An explicit key or managed run selects its own Sunport. The public list never sends the key."""
    selected, token_file = getattr(args, "sunport", None), getattr(args, "token_file", None)
    if credential is None and (token_file or managed.injected()):
        credential = credentials.resolve(selected, token_file)
    origin = credential.origin if credential else credentials.selected_origin(selected)
    query = megabrain._query(q=args.query, cursor=args.cursor)
    with _explained():
        return transport.run_request(transport.Request(method="GET", path=f"{ROUTES['artifacts']}/public",
                                                       base_url=origin, queries=query))


def run(args, credential) -> int:
    command = args.artifacts_command
    if command == "publish":
        return _publish(args, credential)
    if command == "list":
        return _call(credential, "GET", ROUTES["artifacts"])
    if command == "explore":
        author = _artifact_id(args.author_of) if args.author_of is not None else None
        return _call(credential, "GET", f"{ROUTES['artifacts']}/explore",
                     query=megabrain._query(q=args.query, author=author, cursor=args.cursor,
                                            whose="mine" if args.mine else None))
    if command == "public-pending":
        return _call(credential, "GET", f"{ROUTES['artifacts']}/public/pending", query=megabrain._query(cursor=args.cursor))
    artifact = args.artifact
    path = f"{ROUTES['artifacts']}/{artifact}"
    if command == "show":
        return _call(credential, "GET", path)
    if command == "versions":
        shown = _read(credential, "GET", path)["artifact"]
        print(dumps({"id": shown.get("id"), "version": shown.get("version"), "url": shown.get("url"),
                     "versions": shown.get("versions")}))
        return 0
    if command == "share":
        print(dumps(_read(credential, "PUT", path, {"audience": WHO[args.who]})["artifact"]))
        return 0
    if command in ("list-on-explore", "feature"):
        field = "listed" if command == "list-on-explore" else "featured"
        print(dumps(_read(credential, "PUT", f"{path}/explore", {field: args.state == "on"})["artifact"]))
        return 0
    if command == "copy":
        body = megabrain._given(version=args.number, includeHtml=args.include_html, title=args.title)
        if args.public:
            body["public"] = True
        print(dumps(_read(credential, "POST", f"{path}/copy", body)["artifact"]))
        return 0
    if command == "public":
        body = {"action": args.action}
        if args.action != "remove":
            body.update(version=args.number, includeHtml=args.include_html)
        print(dumps(_read(credential, "PUT", f"{path}/public", body)["artifact"]))
        return 0
    if command == "get":
        shown = _read(credential, "GET", path)["artifact"]
        version = shown["version"] if args.number is None else args.number
        if args.number is not None and not any(item["number"] == version for item in shown["versions"]):
            raise CliError("artifact_not_found", f"No HTML version {version} is available for that artifact.")
        content = f"{MEGABRAIN['sources']}/{artifact}/versions/{int(version)}/content"
        return megabrain._request(credential, "GET", content, output=args.output, response_bytes=CONTENT_BYTES)
    return _call(credential, "DELETE", path)


def _publish(args, credential) -> int:
    path = Path(args.file)
    if not path.is_file():
        raise CliError("invalid_arguments", f"{args.file} is not a file.")
    with path.open("rb") as handle:
        data = megabrain._fits(handle.read(CONTENT_BYTES + 1))
    content = {"base64": base64.b64encode(data).decode("ascii"), "mediaType": "text/html", "name": path.name}
    if args.to is not None:
        if args.title or args.audience:
            raise CliError("invalid_arguments", "A republish keeps the page's title and audience: leave --title and "
                                                "--audience out with --to.")
        source = _artifact_id(args.to)
        _json(credential, "POST", f"{MEGABRAIN['sources']}/{source}/versions",
              {"content": content, **({"note": args.note} if args.note else {})}, explained=megabrain._explained)
    else:
        body = {"title": args.title or path.stem, "kind": "file", "content": content}
        if args.note:
            body["note"] = args.note
        source = _json(credential, "POST", MEGABRAIN["sources"], body, explained=megabrain._explained).get("id")
        if not isinstance(source, str):
            raise CliError("invalid_response", "The Sunport kept the page but returned no id.")
    artifact = _read(credential, "PUT", f"{ROUTES['artifacts']}/{quote(source, safe='')}",
                     {"audience": WHO[args.audience]} if args.audience else None)["artifact"]
    print(dumps(artifact))
    shown = artifact.get("link") or artifact.get("url")
    if shown:
        print(f"Published version {artifact['version']}: {shown}", file=sys.stderr)
    return 0


@contextmanager
def _explained():
    """Megabrain turned off, or a Sunport without these routes, as what to do about it; any other refusal as the API
    gave it."""
    try:
        yield
    except transport.RequestFailure as exc:
        body = exc.details.get("body")
        error = body.get("error") if isinstance(body, dict) else None
        if error == "megabrain_off":
            raise CliError("megabrain_off", "Artifacts are kept in Megabrain, which is off on this Sunport. A Sunport "
                                            "administrator turns it on with oo sunport megabrain on.") from None
        # The routes' own 404 says artifact_not_found; any other means the Sunport doesn't have them yet.
        if exc.code == "api_not_found" and error != "artifact_not_found":
            raise CliError("artifacts_unavailable", "This Sunport serves artifacts only after its next update.") from None
        raise


def _call(credential, method: str, path: str, *, query: tuple[str, ...] = ()) -> int:
    """One call to the artifact routes, its answer printed as the Sunport sent it."""
    with _explained():
        return transport.run_request(transport.Request(method=method, path=path, base_url=credential.origin,
                                                       token=credential.token, queries=query))


def _read(credential, method: str, path: str, body: dict | None = None) -> dict:
    """One call to the artifact routes, its artifact for oo to read."""
    value = _json(credential, method, path, body)
    if not isinstance(value.get("artifact"), dict):
        raise CliError("invalid_response", "The Sunport returned an invalid artifact.")
    return value


def _json(credential, method: str, path: str, body: dict | None = None, *, explained=_explained) -> dict:
    """One call's JSON answer; a page goes in a body as large as Megabrain keeps."""
    with explained():
        raw = transport.run_buffered(transport.Request(method=method, path=path, base_url=credential.origin,
                                                       token=credential.token, json_value=body,
                                                       max_body_bytes=REQUEST_BYTES))
    try:
        value = transport.decode_json(raw)
    except (ValueError, UnicodeError):
        value = None
    if not isinstance(value, dict):
        raise CliError("invalid_response", "The Sunport returned an invalid answer.")
    return value


def _artifact_id(value: str) -> str:
    try:
        parts = urlsplit(value.strip().lower())
    except ValueError:
        parts = None
    match = parts and ID.search(parts.path)
    if match:
        return match.group(1)
    shared = parts and HOST.match(parts.hostname or "")
    if not shared:
        raise CliError("invalid_arguments", "Give the artifact's ID, its megabrain:source/ reference or its link.")
    return "-".join(shared.groups())
