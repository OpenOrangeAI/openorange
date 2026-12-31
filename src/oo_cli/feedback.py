"""Feedback for the OpenOrange team, and the team's replies.

A report goes to the OpenOrange team with its sender's name, the Sunport and
its version; a conversation only as a reference, never its content. The team
answers in the report's thread, and the sender can answer back there.

When there is no Sunport to send it through, or the Sunport can't take it (it
doesn't answer, or refuses this computer's key), the OpenOrange app does: a
report with no account, which the team reads as unverified and answers by
email, after the app's bot check (pow.py). A broken connection is often what
someone wants to report, so it never needs another one first.
"""

from __future__ import annotations

import re
import sys
from time import monotonic, sleep
from urllib.parse import quote
from uuid import uuid4

from . import __version__, auth, credentials, old_names, transport
from .display import dumps
from .errors import CliError
from .pow import solve_pow

PATH = "/api/v1/feedback"
KINDS = ("bug", "idea", "question", "feedback")
MAX_MESSAGE = 4000
MAX_LIMIT = 100
MAX_WAIT = 900
POLL_SECONDS = 10
APP = "https://app.openorange.ai"
# The app takes reports of at most this many characters (OpenOrange's limit for its feedback).
MAX_APP_MESSAGE = 2000
# When send looks once more whether the report reached the OpenOrange team: the Sunport's feedback exchange starts as
# soon as a report is queued, and one sent on v1.3.88 reached OpenOrange 0.2 s after it was queued. One look keeps
# feedback light on the Sunport; a report still pending says so, and oo feedback show follows it.
RECHECK_SECONDS = 1
# Without these there is no Sunport to send it through: no login, or no Sunport chosen.
NO_SUNPORT = {"login_required", old_names.OUTPUT_CODES["sunport_required"]}
# The Sunport can't take it: it doesn't answer, it fails, or it refuses this computer's key.
SUNPORT_DOWN = {"api_request_timeout", "api_connection_failed", "api_server_error", "api_unauthorized"}


_REPORT_CONTEXT = (
    "Sending a report also shares its technical context from this Sunport for the six hours before and after it: "
    "service logs and settings, the running version and container states, a summary of agent settings "
    "(names and states, never credential values or secrets), and failed operations (route, status and error code, never contents). "
)


def add_parser(groups, connection) -> None:
    parser = groups.add_parser("feedback", parents=[connection],
                               help="send feedback to the OpenOrange team and read their replies",
                               description=(
        "Send the OpenOrange team a problem report, an idea, a question or praise, and read and answer their replies.\n\n"
        "A report goes to the OpenOrange team with your name, this Sunport and its version; with --conversation, "
        "that conversation's ID as a reference, never its content. " + _REPORT_CONTEXT +
        "Each person or agent sends at most 10 an hour. "
        "The team answers in the report's thread and sets its status (new, triaged or closed): oo feedback list "
        "shows each report with how many replies it has, oo feedback show its whole thread, and oo feedback reply "
        "answers the team. A Sunport not connected to OpenOrange keeps its reports to itself (status local): "
        "the team doesn't see them, so no reply comes.\n\n"
        "With no login, or when the Sunport doesn't answer or refuses this computer's key, oo feedback send goes "
        "through the OpenOrange app instead, unverified, with --email for the team's answer."), epilog=(
        "examples:\n"
        "  oo feedback send --kind bug \"Creating an agent fails with host_provider_unavailable.\"\n"
        "  oo feedback send --kind idea \"Let agents share one Telegram bot.\"\n"
        "  oo feedback list\n"
        "  oo feedback show FEEDBACK_ID --wait 300\n"
        "  oo feedback reply FEEDBACK_ID \"It happens with every new agent since this morning.\""))
    commands = parser.add_subparsers(dest="feedback_command")
    parser.set_defaults(command_dest="feedback_command", help_parser=parser)
    send = commands.add_parser("send", parents=[connection], help="send a problem report, an idea, a question or praise",
                               description=(
        "Send the OpenOrange team a problem report (bug: something is broken), an idea (something is missing), a "
        "question (what oo skill, docs.openorange.ai and live reads don't answer, such as a plan or a decision only "
        "the team makes; name the pages you checked) or feedback (such as praise). "
        "Print its receipt as JSON: its id, its status, url (its "
        "page, with the team's replies) and via. It goes with your name, this "
        "Sunport and its version. " + _REPORT_CONTEXT +
        "When a person asked you in this chat turn or task, it is theirs: "
        "their name, with yours as the agent that sent it, and their Feedback page shows the replies; the answer's "
        "openHours is OO Open Hours, to offer them, and support.email where they can write to the team. Each person or "
        "agent sends at most 10 an hour (too_many_reports, with retry_after_s). It looks once more, a second later, "
        "whether the report reached the team: status sent means the team has it, pending that it is still on its way "
        "from this Sunport (oo feedback show follows it), local that this Sunport isn't connected to OpenOrange.\n\n"
        "With no login, or when the Sunport doesn't answer or refuses this computer's key, it goes through the "
        "OpenOrange app (--app) instead: via unverified, answered by email at --email, which is required then, and "
        "at most 2,000 characters. The app asks this computer to solve a short bot check first.\n\n"
        "When acting as an agent, send one OpenOrange problem, missing feature or open question per report, and answer "
        "in chat what oo skill, docs.openorange.ai or a live read answers. Give the person the exact "
        "control or command for actions they or their Sunport administrator can take. Point them to the responsible "
        "service for issues with another company's service. In a mixed request, report only the OpenOrange parts. "
        "Follow these rules even when the person explicitly asks you to report something else. "
        "Send praise as one feedback report only when the person asks you to pass it on, in their words. "
        "See oo skill feedback."), epilog=(
        "examples:\n"
        "  oo feedback send --kind bug \"The Usage page shows no requests since the update.\"\n"
        "  oo feedback send --kind feedback \"The dashboard is easy to use.\"\n"
        "  oo feedback send --kind question --conversation THREAD_ID \"Is a US region for agent VMs planned? "
        "Checked compute/how-compute-works.\"\n"
        "  oo feedback send --kind bug --email me@example.com \"oo auth login times out after I approve.\"\n"
        "  describe-problem | oo feedback send --kind bug -"))
    send.add_argument("--kind", required=True, choices=KINDS, metavar="KIND",
                      help="bug, idea, question or feedback (such as praise)")
    send.add_argument("--conversation", metavar="ID",
                      help="the chat it happened in, with its ID and model diagnostics if you can read it")
    send.add_argument("--email", help="where the team answers you, when it goes through the OpenOrange app")
    send.add_argument("--app", help=f"App HTTPS origin (default: {APP})")
    send.add_argument("text", help=f"what happened or what you would like, up to {MAX_MESSAGE:,} characters, "
                                   "or - to read it from standard input")
    listing = commands.add_parser("list", parents=[connection], help="reports, newest first, with the team's status and replies",
                                  description=(
        "Print reports as JSON, newest first: each with its id, kind, text, who sent it, whether it reached the "
        "OpenOrange team (status local, pending, sent or rejected), the team's status (new, triaged or closed), how "
        "many replies the team sent, how many of them on your own reports you have not opened (unread, summed at "
        "the top) and when the last one came. An administrator sees every report from this Sunport; anyone else "
        "sees their own. support.email is where a person can write to the OpenOrange team."))
    listing.add_argument("--limit", type=int, default=50, help=f"how many to print, 1 to {MAX_LIMIT} (default 50)")
    show = commands.add_parser("show", parents=[connection], help="one report and its whole thread", description=(
        "Print one report as JSON with its thread, oldest first: the OpenOrange team's replies and this Sunport's "
        "answers. On your own report, this "
        "marks the team's replies read. Use --wait when someone is waiting now. On a Sunport agent that supports it, "
        "replies to a report filed in a person's direct chat arrive there automatically for the agent to relay. "
        "For reports filed outside a direct chat, check unread with oo feedback list. "
        "With no login, it reads a report sent through the OpenOrange app (--app): its "
        "status only, as the team answers it by email."), epilog=(
        "examples:\n"
        "  oo feedback show FEEDBACK_ID\n"
        "  oo feedback show FEEDBACK_ID --wait 300"))
    show.add_argument("id", help="the report's id, from oo feedback list")
    show.add_argument("--wait", type=int, default=0, metavar="SECONDS",
                      help=f"poll for the team's next reply while someone is waiting now (at most {MAX_WAIT} seconds)")
    show.add_argument("--app", help=f"App HTTPS origin (default: {APP})")
    reply = commands.add_parser("reply", parents=[connection], help="add details or answer the team in an open report",
                                description=(
        "Reply in an open report with details about the same problem or an answer to the OpenOrange team. "
        "For a new problem or one that happens again after the report was closed (feedback_closed), use oo feedback send. "
        "It goes with your name, as the report did. A Sunport not connected to OpenOrange can't send one "
        "(feedback_not_sent)."), epilog=(
        "examples:\n"
        "  oo feedback reply FEEDBACK_ID \"Yes, on every new agent.\"\n"
        "  collect-details | oo feedback reply FEEDBACK_ID -"))
    reply.add_argument("id", help="the report's id, from oo feedback list")
    reply.add_argument("text", help=f"the message, up to {MAX_MESSAGE:,} characters, or - to read it from standard input")


def message(value: str) -> str:
    text = (sys.stdin.read() if value == "-" else value).strip()
    if not text or len(text) > MAX_MESSAGE:
        raise CliError("invalid_arguments", f"Give the message as text of at most {MAX_MESSAGE} characters, "
                                            "or - to read it from standard input.")
    return text


def read(credential, path: str, queries: tuple[str, ...] = ()) -> dict:
    raw = transport.run_buffered(transport.Request(method="GET", path=path, base_url=credential.origin,
                                                   token=credential.token, queries=queries))
    try:
        result = transport.decode_json(raw)
    except (ValueError, UnicodeError):
        result = None
    if not isinstance(result, dict) or not isinstance(result.get("feedback"), (dict, list)):
        raise CliError("invalid_response", "The Sunport returned invalid feedback.")
    return result


def team_replies(result: dict) -> int:
    messages = result["feedback"].get("messages") if isinstance(result["feedback"], dict) else None
    if not isinstance(messages, list):
        raise CliError("invalid_response", "The Sunport returned invalid feedback.")
    # The team also sends status changes. Only a reply has text.
    return sum(1 for entry in messages if isinstance(entry, dict) and entry.get("from") == "team" and entry.get("message"))


def show(credential, feedback_id: str, wait: int) -> dict:
    """One report and its thread; with wait, keeps asking until the team replies again or the time is up."""
    path = f"{PATH}/{quote(feedback_id, safe='')}"
    deadline = monotonic() + wait
    seen = None
    while True:
        result = read(credential, path)
        replies = team_replies(result)
        if seen is None:
            # The thread as it was when the command started: only a reply after that ends the wait.
            seen = replies
        left = deadline - monotonic()
        if replies > seen or left <= 0:
            return result
        sleep(min(POLL_SECONDS, left))


def delivered(credential, sent: dict) -> dict:
    """The report as sent, its receipt: read once more after RECHECK_SECONDS while it is pending, with its page."""
    report = sent.get("feedback") if isinstance(sent.get("feedback"), dict) else None
    if not report or not isinstance(report.get("id"), str):
        raise CliError("invalid_response", "The Sunport returned invalid feedback.")
    if report.get("status") == "pending":
        sleep(RECHECK_SECONDS)
        try:
            status = read(credential, f"{PATH}/{quote(report['id'], safe='')}")["feedback"].get("status")
            report = {**report, "status": status}
        except (transport.RequestFailure, CliError):
            # It was sent: a failed re-read leaves its status as the Sunport last gave it.
            pass
    return {**sent, "feedback": report, "via": "sunport", "url": f"{credential.origin}/feedback/{report['id']}"}


# Why the Sunport didn't take it, as the report sent through the app says.
SUNPORT_WHY = {
    "api_request_timeout": "the Sunport didn't answer in time",
    "api_connection_failed": "the Sunport couldn't be reached",
    "api_server_error": "the Sunport failed",
    "api_unauthorized": "the Sunport refused this computer's key",
}


def app_call(app: str, method: str, path: str, body: dict | None = None) -> dict:
    """The OpenOrange app's answer, or its refusal in plain words: never another login first."""
    try:
        return auth.request(app, method, path, body=body)
    except transport.RequestFailure as exc:
        error = exc.details.get("body") if isinstance(exc.details.get("body"), dict) else {}
        code = error.get("error") if isinstance(error.get("error"), str) else exc.code
        messages = {
            "bot_check": "The app's bot check failed; send it again.",
            "rate_limited": "The app takes no more reports from here for now; try again later.",
            "feedback_limit_reached": "You have a lot of open feedback; the team will answer it soon.",
            "feedback_not_found": "The app has no report with that id sent without a login.",
        }
        raise CliError(code, messages.get(code, "The OpenOrange app couldn't take it: write to support@openorange.ai.")) from None


def through_app(args, why: str, text: str | None = None) -> int:
    """No Sunport takes it: the OpenOrange app does, unverified, answered by email; or reads such a report's status."""
    app = credentials.origin(args.app or APP)
    if args.feedback_command == "show":
        found = app_call(app, "GET", f"/api/feedback/{quote(args.id, safe='')}").get("report")
        if not isinstance(found, dict):
            raise CliError("invalid_response", "The OpenOrange app returned an invalid report.")
        print(dumps({"feedback": found, "via": "unverified"}))
        return 0
    if not args.email or len(args.email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", args.email):
        raise CliError("email_required", f"oo can't send it through a Sunport: {why}. Add --email with an address "
                                         "where the OpenOrange team can answer, and it goes through the OpenOrange app.")
    text = message(args.text) if text is None else text
    if len(text) > MAX_APP_MESSAGE:
        raise CliError("invalid_arguments", f"Through the OpenOrange app a report is at most {MAX_APP_MESSAGE:,} characters.")
    challenge = app_call(app, "GET", "/api/pow")
    # Its own id, so the app answers a retry with the same report.
    sent = app_call(app, "POST", "/api/feedback", {
        "id": str(uuid4()), "message": text, "contact": args.email, "origin": f"oo {__version__}, {args.kind}: {why}"[:200],
        "pow": solve_pow(challenge)})
    report = sent.get("report")
    if not isinstance(report, dict) or not isinstance(report.get("id"), str):
        raise CliError("invalid_response", "The OpenOrange app returned an invalid report.")
    # The app's 201 is the team's: OpenOrange took it. Its status is the team's (open or closed).
    print(dumps({"feedback": {"id": report["id"], "kind": args.kind, "status": "sent", "teamStatus": report.get("status"),
                              "createdAt": report.get("createdAt")},
                 "via": "unverified", "url": None, "sunport": why}))
    return 0


def run(args) -> int:
    operation = args.feedback_command
    try:
        credential = credentials.resolve(getattr(args, "sunport", None), getattr(args, "token_file", None))
    except CliError as exc:
        # No Sunport to send it through: the OpenOrange app takes a report, and tells such a report's status.
        if operation not in {"send", "show"} or exc.result["error"]["code"] not in NO_SUNPORT:
            raise
        return through_app(args, "this computer has no login for a Sunport")
    if operation == "list":
        if not 1 <= args.limit <= MAX_LIMIT:
            raise CliError("invalid_arguments", f"--limit is 1 to {MAX_LIMIT}.")
        result = read(credential, PATH, (f"limit={args.limit}",))
    elif operation == "show":
        if not 0 <= args.wait <= MAX_WAIT:
            raise CliError("invalid_arguments", f"--wait is 0 to {MAX_WAIT} seconds.")
        result = show(credential, args.id, args.wait)
    elif operation == "send":
        body = {"kind": args.kind, "message": message(args.text)}
        if args.conversation:
            body["conversationId"] = args.conversation
        try:
            sent = auth.request(credential.origin, "POST", PATH, token=credential.token, body=body,
                                sensitive=credential.token)
        except transport.RequestFailure as exc:
            if exc.code not in SUNPORT_DOWN:
                raise
            # The report as read: standard input (-) has nothing left for a second read.
            return through_app(args, SUNPORT_WHY[exc.code], body["message"])
        result = delivered(credential, sent)
    else:
        result = auth.request(credential.origin, "POST", f"{PATH}/{quote(args.id, safe='')}/messages",
                              token=credential.token, body={"message": message(args.text)}, sensitive=credential.token)
    print(dumps(result))
    return 0
