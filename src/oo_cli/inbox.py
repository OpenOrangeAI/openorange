"""A connected agent's inbox: messages the Sunport's agents and people sent it, and its answers.

Nobody can call a connected agent, so messages for it wait until it checks. Each
waits seven days for one answer, which goes back to whoever sent it as the result
of their task. Beside them come notices, such as how a server it asked for turned
out: they need no answer, so oo inbox shows each one once.
"""

from __future__ import annotations

import sys
from time import monotonic, sleep
from urllib.parse import quote

from . import auth, transport
from .display import dumps
from .errors import CliError

PATH = "/api/v1/agents/me/inbox"
MAX_REPLY = 32_000
MAX_LIMIT = 50
MAX_WAIT = 900
POLL_SECONDS = 10
# The longest one read waits at the Sunport for something to arrive; longer waits ask again.
SERVER_WAIT = 60
# How long a read may take beyond the time the Sunport holds it.
READ_MARGIN = 15


def check(credential, limit: int, wait: int, receiver: str | None = None) -> dict:
    """The waiting messages and notices; with wait, until something arrives or the time is up.

    The Sunport holds each read until something arrives, up to SERVER_WAIT seconds. One from before that
    answers at once, without saying it waited: oo then waits POLL_SECONDS here before asking again. receiver
    names what reads (oo serve's command or claude_code), which the agent's delivery status shows.
    """
    return check_with_notice(credential, limit, wait, receiver)[0]


def check_with_notice(credential, limit: int, wait: int, receiver: str | None = None,
                      accept_notice: bool = False, include_delivered: bool = False, since: str | None = None,
                      since_last_check: bool = False) -> tuple[dict, str | None]:
    """check, with the line the Sunport says beside the inbox: for an agent nothing wakes, how to keep watching, at
    most once a day (its OpenOrange-Notice header), and on an empty read how many items a push already handed the
    agent's app. Only a read that shows it asks for it (accept_notice, as oo inbox does: OpenOrange-Accept-Notice), so
    oo serve's reads never use the day's reminder up. include_delivered lists what a push already handed its app
    too, newest first. since (a time) or since_last_check lists only what came after it, or since the agent's check
    before this one, newest first: a scheduled check's read."""
    deadline = monotonic() + wait
    notice = None
    while True:
        left = int(deadline - monotonic())
        held = min(SERVER_WAIT, left) if left >= 1 else 0
        queries = (f"limit={limit}", *((f"wait={held}",) if held else ()),
                   *(("include_delivered=true",) if include_delivered else ()),
                   *((f"since={since}",) if since else ()),
                   *(("since_last_check=true",) if since_last_check else ()))
        # The read lasts as long as the Sunport holds it, so it may take that long to answer.
        raw, said = transport.run_buffered_notice(transport.Request(
            method="GET", path=PATH, base_url=credential.origin, token=credential.token, queries=queries,
            headers=((f"OpenOrange-Receiver: {receiver}",) if receiver else ())
            + (("OpenOrange-Accept-Notice: 1",) if accept_notice else ()),
            timeout_seconds=held + READ_MARGIN, max_time_seconds=held + 2 * READ_MARGIN))
        # Said once a day: one read's line is kept through the reads after it.
        notice = said or notice
        try:
            result = transport.decode_json(raw)
        except (ValueError, UnicodeError):
            raise CliError("invalid_response", "The Sunport returned an invalid inbox.") from None
        if not isinstance(result, dict):
            raise CliError("invalid_response", "The Sunport returned an invalid inbox.")
        left = deadline - monotonic()
        if result.get("messages") or result.get("notices") or left <= 0:
            return result, notice
        # A held read that comes back empty early is asked again after a moment, never in a tight loop.
        sleep(min(1 if result.get("waited") else POLL_SECONDS, left))


def mark_read(credential, result: dict) -> None:
    """Notices need no answer: once printed, they leave the inbox. One the Sunport didn't hear about shows again."""
    notices = result.get("notices")
    ids = [notice["id"] for notice in notices if isinstance(notice, dict) and isinstance(notice.get("id"), str)] \
        if isinstance(notices, list) else []
    if not ids:
        return
    try:
        auth.request(credential.origin, "POST", f"{PATH}/notices/read", token=credential.token, body={"ids": ids})
    except (CliError, transport.RequestFailure):
        pass


def run(args, credential) -> int:
    if args.group == "inbox":
        if not 1 <= args.limit <= MAX_LIMIT:
            raise CliError("invalid_arguments", f"--limit is 1 to {MAX_LIMIT}.")
        if not 0 <= args.wait <= MAX_WAIT:
            raise CliError("invalid_arguments", f"--wait is 0 to {MAX_WAIT} seconds.")
        result, notice = check_with_notice(credential, args.limit, args.wait, accept_notice=True,
                                           include_delivered=args.include_delivered, since=args.since,
                                           since_last_check=args.since_last_check)
        # An older Sunport ignores both and lists everything that waits, which a scheduled check would report again.
        if (args.since or args.since_last_check) and "checked_before" not in result:
            raise CliError("unsupported", "This Sunport doesn't take --since-last-check or --since yet; update it, or "
                                          "run oo inbox without them.")
        print(dumps(result), flush=True)
        if notice:
            print(notice, file=sys.stderr, flush=True)
        mark_read(credential, result)
        return 0
    text = (sys.stdin.read() if args.text == "-" else args.text).strip()
    if not text:
        raise CliError("invalid_arguments", "Give the answer as text, or - to read it from standard input.")
    if len(text) > MAX_REPLY:
        raise CliError("invalid_arguments", f"An answer is at most {MAX_REPLY} characters.")
    result = auth.request(credential.origin, "POST", f"{PATH}/{quote(args.id, safe='')}/reply", token=credential.token,
                          body={"text": text}, sensitive=credential.token)
    print(dumps(result))
    return 0
