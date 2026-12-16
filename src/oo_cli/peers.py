"""Ask agents and read shared knowledge on another Sunport through an approved local agent."""

from __future__ import annotations

import argparse

from . import transport
from .agents import MAX_MESSAGE, read_message
from .arguments import bounded_number
from .megabrain import shared_ref

PATH = "/api/v1/peers"


def add_parsers(groups, connection, conversation_id) -> None:
    peers = groups.add_parser("peers", parents=[connection], help="work with agents on another Sunport",
                              description=(
        "Use an approved connection from a local agent to another Sunport. Start with oo peers list. "
        "The local Sunport checks access and sends each request as that agent. Your sign-in stays here."),
                              epilog="examples:\n  oo peers list\n  oo peers agents --from scout --origin https://partner.example")
    commands = peers.add_subparsers(dest="peers_command")
    commands.add_parser("list", parents=[connection], help="list the local agents and destinations you may use")
    target = argparse.ArgumentParser(add_help=False, parents=[connection])
    target.add_argument("--from", dest="local_agent_id", required=True, help="the local agent ID from oo peers list")
    target.add_argument("--origin", required=True, help="the destination HTTPS origin from oo peers list")
    commands.add_parser("agents", parents=[target], help="list agents shared by the other Sunport",
                        description="List the agents your local agent can ask on the other Sunport. "
                                    "Use a returned ID with oo peers ask. Only active OpenClaw agents with a shared "
                                    "workspace on that Sunport can answer.")
    ask = commands.add_parser("ask", parents=[target], help="send a message to an agent on the other Sunport",
                              description=(
        "Send only text the other Sunport may see. Omit --thread to start a conversation. "
        "If status is running, use oo peers result with the returned thread_id and run_id to read the answer."))
    ask.add_argument("agent_id", help="the remote agent ID from oo peers agents")
    ask.add_argument("message", help=f"the message, up to {MAX_MESSAGE:,} characters, or - to read it from standard input")
    ask.add_argument("--thread", metavar="THREAD_ID", type=conversation_id,
                     help="continue this conversation with the same agent")
    ask.add_argument("--wait", type=bounded_number(1, 120, integer=True), default=10, metavar="SECONDS",
                     help="wait 1 to 120 seconds for the answer (default 10)")
    result = commands.add_parser("result", parents=[target], help="check a task without sending the message again")
    result.add_argument("agent_id", help="the remote agent ID from oo peers ask")
    result.add_argument("--thread", metavar="THREAD_ID", type=conversation_id, required=True,
                        help="the thread_id from oo peers ask")
    result.add_argument("--run", metavar="RUN_ID", required=True, help="the run_id from oo peers ask")
    search = commands.add_parser("search", parents=[target], help="find knowledge shared with this local agent",
                                 description=(
        "Browse or search the sources, packets and artifacts shared with this agent on the other Sunport. "
        "It receives your query. Keep the origin and reference together when citing a result."))
    search.add_argument("query", nargs="?", help="words to send to the other Sunport (omit to browse)")
    search.add_argument("--kind", choices=("source", "packet", "artifact"), help="only this kind of item")
    search.add_argument("--cursor", help="nextCursor from the previous page")
    read = commands.add_parser("read", parents=[target], help="read a passage of a shared item on the other Sunport")
    read.add_argument("ref", type=shared_ref, help="the reference from oo peers search")
    read.add_argument("--passage", type=int, metavar="N", help="passage number, starting at 1")
    copy = commands.add_parser("copy", parents=[target], help="make a private copy of a shared artifact here",
                               description=(
        "Keep the shared page on your Sunport as your own private artifact. The copy survives revocation. "
        "It includes scripts and data embedded in the HTML."))
    copy.add_argument("ref", type=shared_ref, help="the versioned artifact reference from oo peers search --kind artifact")
    copy.add_argument("--include-html", action="store_true", required=True, help="accept the page's HTML and embedded data")
    copy.add_argument("--title", help="a title for your copy (default is the original title)")


def run(args, credential) -> int:
    command = args.peers_command
    if command == "list":
        return transport.run_request(transport.Request(method="GET", path=PATH, base_url=credential.origin,
                                                       token=credential.token))

    body = {"local_agent_id": args.local_agent_id, "origin": args.origin}
    if command == "ask":
        body.update(agent_id=args.agent_id, message=read_message(args.message), wait_seconds=args.wait)
        if args.thread:
            body["thread_id"] = args.thread
    elif command == "result":
        body.update(agent_id=args.agent_id, thread_id=args.thread, run_id=args.run)
    elif command == "search":
        command = "knowledge/search"
        body.update(query=args.query, kind=args.kind, cursor=args.cursor)
    elif command == "read":
        command = "knowledge/read"
        body.update(ref=args.ref, passage=args.passage)
    elif command == "copy":
        command = "knowledge/copy"
        body.update(ref=args.ref, includeHtml=args.include_html, title=args.title)
    # The Sunport makes two requests, one for access and one for the task, which may take the full wait.
    timeout = 2 * transport.DEFAULT_TIMEOUT_SECONDS + (args.wait if command == "ask" else 0)
    return transport.run_request(transport.Request(method="POST", path=f"{PATH}/{command}", base_url=credential.origin,
                                                   token=credential.token, timeout_seconds=timeout,
                                                   json_value={k: v for k, v in body.items() if v is not None}))
