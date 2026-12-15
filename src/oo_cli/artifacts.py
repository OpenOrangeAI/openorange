"""`oo artifacts`: HTML pages an agent or a person publishes on the Sunport and keeps changing.

An artifact is a Megabrain source holding one HTML page, published: the Sunport serves its newest version live, from an
origin of its own, to whoever may read the source, at one link that never changes. Publishing keeps the page in
Megabrain (oo megabrain), and a republish keeps its next version; open live pages reload automatically. The
commands call /api/v1/megabrain/sources and /api/v1/artifacts as the signed-in caller and print their JSON, so who may
publish or open a page is the API's.
"""

from __future__ import annotations

import base64
from contextlib import contextmanager
from pathlib import Path
import re
import sys
from urllib.parse import quote, urlsplit

from . import megabrain, transport
from .display import dumps
from .errors import CliError
from .megabrain import CONTENT_BYTES, REQUEST_BYTES, ROUTES as MEGABRAIN

ROUTES = {"artifacts": "/api/v1/artifacts"}
# Who may open a page, in the words people see beside it, and the Megabrain audience each one is. `chat` (the people in
# the conversation it was made in) and `link` (anyone with the link, no sign-in) aren't served yet: WHO_LATER says what
# to use instead.
WHO = {"me": "owner", "team": "team", "org": "sunport"}
WHO_LATER = {
    "chat": "Megabrain has no audience for a conversation's people yet. In a person's own web chat, me is them and their "
            "agents; in a shared channel, use org.",
    "link": "Pages open only for people signed in to this Sunport; there is no public link yet. Use org.",
}
# An artifact by its ID, its megabrain:source/ reference, or its link: the source's ID at the end.
ID = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?:@[0-9]+)?/?$")


def add_parsers(groups, connection) -> None:
    artifacts = groups.add_parser("artifacts", parents=[connection], help="HTML pages you publish and change live",
                                  description=(
        "Publish an HTML page (a mockup, a report, a small tool) on this Sunport and share its link: it opens for "
        "whoever may read it, in the web chat, from Mattermost or Slack, or in a browser, after they sign in. Change it "
        "by publishing the same file again with --to: the link stays, and open live pages reload automatically. "
        "The page is kept in Megabrain as a source with every version, so oo megabrain search finds it.\n\n"
        "Write one self-contained HTML file: its own CSS and JavaScript inline or from https CDNs; it can't call "
        "other hosts (fetch, XHR and WebSocket reach only its own origin), post forms or reach the Sunport's "
        "session. Who may open it: me (the default: you, or the person you work for, and their agents), team (their "
        "teams) or org (everyone signed in to this Sunport, as people in a shared channel need); these are Megabrain's "
        "audiences owner, team and sunport. chat and link aren't served yet."), epilog=(
        "examples:\n"
        "  oo artifacts publish mockup.html --title \"Pricing page mockup\" --audience org\n"
        "  oo artifacts publish mockup.html --to ARTIFACT_ID --note \"Bigger sign-up button\"\n"
        "  oo artifacts versions ARTIFACT_ID\n"
        "  oo artifacts share ARTIFACT_ID --to org\n"
        "  oo artifacts get ARTIFACT_ID --output mockup.html\n"
        "  oo artifacts list"))
    commands = artifacts.add_subparsers(dest="artifacts_command")
    publish = commands.add_parser("publish", parents=[connection], help="publish a page, or its next version",
                                  description=(
        "Keep FILE in Megabrain as an HTML page and publish it, then print the artifact: its id, version and url, the "
        "link to post. With --to, keep FILE as the next version of that artifact instead: its link stays and open "
        "pages reload. Only its owner, or an agent acting for them, adds a version. Pages are at most just under 6 MiB; "
        "the API refuses larger sources with artifact_too_large."))
    publish.add_argument("file", help="the HTML file")
    publish.add_argument("--title", help="its title, at most 200 characters (default: the file's name); a new page only")
    publish.add_argument("--to", metavar="ARTIFACT_ID", help="publish FILE as the next version of this artifact")
    publish.add_argument("--audience", choices=[*WHO, *WHO_LATER],
                         help="who may open a new page: me (default), team or org; a republish keeps it "
                              "(oo artifacts share changes it)")
    publish.add_argument("--note", help="what this version changed, in a line people read beside it")
    commands.add_parser("list", parents=[connection], help="the artifacts you may open, newest change first")
    show = commands.add_parser("show", parents=[connection], help="one artifact: title, version, audience, link")
    show.add_argument("artifact", help="its ID, megabrain:source/ reference or link")
    versions = commands.add_parser("versions", parents=[connection], help="the artifact's HTML versions, with notes",
                                   description="Print the artifact's HTML versions, oldest first: number, note, when "
                                               "and by whom. Incompatible file versions remain in Megabrain. The link "
                                               "opens the newest; LINK?v=N opens version N held still.")
    versions.add_argument("artifact", help="its ID, megabrain:source/ reference or link")
    share = commands.add_parser("share", parents=[connection], help="set who may open a page",
                                description="Set who may open the artifact, and find it in Megabrain: me (its owner: "
                                            "you, or the person you work for, and their agents), team (their teams) "
                                            "or org (everyone signed in to this Sunport). People who lose access cannot "
                                            "open or reload it, but a copy already loaded may remain visible. Its owner, "
                                            "or who may change its source, sets it.")
    share.add_argument("artifact", help="its ID, megabrain:source/ reference or link")
    share.add_argument("--to", dest="who", choices=[*WHO, *WHO_LATER], required=True, help="me, team or org")
    get = commands.add_parser("get", parents=[connection], help="print a version's exact HTML, to edit it",
                              description="Print the HTML of the artifact's newest version, or of --version N, to "
                                          "standard output or --output.")
    get.add_argument("artifact", help="its ID, megabrain:source/ reference or link")
    get.add_argument("--version", dest="number", metavar="N", type=int, help="that version instead of the newest")
    get.add_argument("--output", help="write it to this file instead of standard output")
    unpublish = commands.add_parser("unpublish", parents=[connection], help="stop serving a page; Megabrain keeps it",
                                    description="Stop serving the artifact. A copy already loaded may remain visible. "
                                                "Its source stays in Megabrain; delete it there with oo megabrain source "
                                                "delete.")
    unpublish.add_argument("artifact", help="its ID, megabrain:source/ reference or link")


def run(args, credential) -> int:
    command = args.artifacts_command
    if command == "publish":
        return _publish(args, credential)
    if command == "list":
        return _call(credential, "GET", ROUTES["artifacts"])
    artifact = _artifact_id(args.artifact)
    path = f"{ROUTES['artifacts']}/{artifact}"
    if command == "show":
        return _call(credential, "GET", path)
    if command == "versions":
        shown = _read(credential, "GET", path)["artifact"]
        print(dumps({"id": shown.get("id"), "version": shown.get("version"), "url": shown.get("url"),
                     "versions": shown.get("versions")}))
        return 0
    if command == "share":
        print(dumps(_read(credential, "PUT", path, {"audience": _audience(args.who)})["artifact"]))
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
    if args.to:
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
        if args.audience:
            body["audience"] = _audience(args.audience)
        source = _json(credential, "POST", MEGABRAIN["sources"], body, explained=megabrain._explained).get("id")
        if not isinstance(source, str):
            raise CliError("invalid_response", "The Sunport kept the page but returned no id.")
    artifact = _read(credential, "PUT", f"{ROUTES['artifacts']}/{quote(source, safe='')}")["artifact"]
    print(dumps(artifact))
    if artifact.get("url"):
        print(f"Published version {artifact['version']}: {artifact['url']}", file=sys.stderr)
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


def _call(credential, method: str, path: str) -> int:
    """One call to the artifact routes, its answer printed as the Sunport sent it."""
    with _explained():
        return transport.run_request(transport.Request(method=method, path=path, base_url=credential.origin,
                                                       token=credential.token))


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


def _audience(who: str) -> str:
    """The Megabrain audience for who may open a page; one not served yet, refused with what to use instead."""
    if who in WHO_LATER:
        raise CliError("invalid_arguments", WHO_LATER[who])
    return WHO[who]


def _artifact_id(value: str) -> str:
    try:
        match = ID.search(urlsplit(value.strip()).path.lower())
    except ValueError:
        match = None
    if not match:
        raise CliError("invalid_arguments", "Give the artifact's ID, its megabrain:source/ reference or its link.")
    return match.group(1)
