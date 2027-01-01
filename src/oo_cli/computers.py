"""`oo computers`: a person's own computers with OpenOrange for Mac.

Each lists only to its owner, who changes its name, its icon and color, who may start work there, whether its agents list
their Terminal sessions, which agents its agents may message, and which models each runs on, or removes it. Access widens only in
OpenOrange on that computer; the API refuses it from here (widen_on_computer). Its own chats, once its owner shares them,
come from the computer live and go on there from here (C11). These commands call /api/v1/computers and print its JSON.
"""

from __future__ import annotations

import json
import secrets
import uuid
from urllib.parse import quote, urlencode

from . import agents, transport

PATH = "/api/v1/computers"
ENGINES = ("claude-code", "codex", "gemini-cli", "antigravity", "opencode", "pi", "hermes", "openclaw")
# What a computer may show as in the chat; the API takes null for the standard one.
STANDARD = "standard"
ICONS = ("laptop", "desktop", "server", "home", "work", "globe")
COLORS = ("blue", "violet", "green", "yellow", "pink", "orange")
# What each command makes of a computer's own chat.
STATUSES = {"archive": "archived", "unarchive": "active", "delete": "deleted"}


def add_parsers(groups, connection) -> None:
    computers = groups.add_parser("computers", parents=[connection], help="your computers with OpenOrange for Mac and "
                                  "their agents", description=(
        "Your own computers with OpenOrange for Mac: each one's name, status, who may start work there, whether its "
        "agents list the sessions started in Terminal, the coding agents found there, and the agents they may "
        "message. Only you see and change them, with your own login; an agent's key has none (person_required).\n\n"
        "Each agent on a computer uses oo there as itself. It may message the agents you choose here: agents that "
        "you may chat with, your own on computers included. Agents not on a computer, in the cloud or connected, and "
        "your agents on computers that you let, may message it while its computer takes work from anywhere, it is "
        "connected and signed in, and the computer is online; a run they start works without asking you first, in "
        "the agent's own mode for that, and what it still asks comes to you.\n\n"
        "Each agent runs on its own sign-in as installed, or on OpenOrange models: every model your Sunport serves, "
        "your own keys (BYOK) included, within your own limits, with its spend yours.\n\n"
        "A computer's own chats, begun in OpenOrange there or in Terminal, show on your other devices once you share "
        "them and while it takes work from anywhere. Your Sunport passes them on and keeps no copy."), epilog=(
        "examples:\n"
        "  oo computers list\n"
        "  oo computers models COMPUTER_ID claude-code openorange\n"
        "  oo computers set COMPUTER_ID --message-agent Sol --message-agent Juno\n"
        "  oo computers set COMPUTER_ID --access local --terminal-sessions off\n"
        "  oo computers set COMPUTER_ID --no-message-agents\n"
        "  oo computers set COMPUTER_ID --share-chats on\n"
        "  oo computers set COMPUTER_ID --icon server --color green\n"
        "  oo computers chats COMPUTER_ID claude-code --working\n"
        "  oo computers send COMPUTER_ID claude-code CHAT_ID 'Also run the linter'\n"
        "  oo computers remove COMPUTER_ID"))
    commands = computers.add_subparsers(dest="computers_command")
    commands.add_parser("list", parents=[connection], help="your computers, with their settings and agents",
                        description=(
        "Print your computers as JSON: each one's computer_id, name, os, app_version, status (online, asleep or off), "
        "access, terminal_sessions, share_chats (null until you choose), icon and color (null for the standard ones), the "
        "coding agents found there (harnesses), "
        "their agents here (agents), and message_agents: the IDs of the agents they may message."))
    change = commands.add_parser("set", parents=[connection], help="rename a computer or change its settings",
                                 description=(
        "Change one of your computers and print it as JSON. --access narrows from anywhere and widens only in "
        "OpenOrange on that computer (widen_on_computer). --message-agent gives the agents its agents may message, "
        "by name or ID as oo agents directory lists them; repeat it for each: they replace the ones before. Each is "
        "an agent that you may chat with, not on another person's computer; any other is refused "
        "(message_agent_unavailable). "
        "That choice starts no work on the computer, so it changes from anywhere."))
    change.add_argument("id", metavar="COMPUTER_ID", help="the computer's ID (computer_id in oo computers list)")
    change.add_argument("--name", help="its name, at most 80 characters")
    change.add_argument("--access", choices=("off", "local", "anywhere"),
                        help="who may start work there: nobody, only OpenOrange on it, or any of your devices too")
    change.add_argument("--terminal-sessions", choices=("on", "off"),
                        help="whether its agents list the sessions started in Terminal")
    change.add_argument("--share-chats", choices=("on", "off"),
                        help="whether its own chats show on your other devices while it takes work from anywhere")
    change.add_argument("--icon", choices=(STANDARD, *ICONS),
                        help="its icon in your chat, by its name and on its agents' pictures, on all your devices")
    change.add_argument("--color", choices=(STANDARD, *COLORS),
                        help="its color there; standard: one given by its place among your computers")
    messaging = change.add_mutually_exclusive_group()
    messaging.add_argument("--message-agent", action="append", metavar="NAME",
                           help="an agent its agents may message, by name or ID; repeat for each")
    messaging.add_argument("--no-message-agents", action="store_true", help="its agents may message no agent")
    models = commands.add_parser("models", parents=[connection], help="run one of its agents on OpenOrange models or its "
                                 "own sign-in", description=(
        "Choose which models one of the computer's agents runs on and print the computer as JSON. openorange: every "
        "model your Sunport serves, your own keys (BYOK) included, within your own limits, with a model key of yours "
        "that only that computer is given (it needs models.key: model_key_not_allowed); its spend is yours. own: its "
        "own sign-in, as installed, and that key is revoked. It starts no work on the computer, so it changes from "
        "anywhere. Gemini CLI, Antigravity CLI, Hermes and OpenClaw run on their own sign-in only, and so does Pi with an OpenOrange "
        "app from before it could (models_unavailable); openorange_models in oo computers list says which can."))
    models.add_argument("id", metavar="COMPUTER_ID", help="the computer's ID (computer_id in oo computers list)")
    models.add_argument("engine", metavar="AGENT", choices=ENGINES, help="the agent: " + ", ".join(ENGINES))
    models.add_argument("models", metavar="MODELS", choices=("openorange", "own"),
                        help="openorange: OpenOrange models; own: its own sign-in")
    chats = commands.add_parser("chats", parents=[connection], help="one agent's own chats on a computer, live from it",
                                description=(
        "Print the chats one of the computer's agents has there, begun in OpenOrange on it or, while it lists them, in "
        "Terminal: each one's id, title, folder (cwd), origin, updatedAt, and thread_id, the Sunport chat it is, if any; "
        "and under pins, when each chat you pinned was, by its id (none from an app from before pins), and under wrote, "
        "when you last wrote in each. Those you archived or deleted are left out; --archived prints the archived ones. "
        "With --chat, what was said in that one instead, without the agent's steps. They come from the computer as you "
        "ask and your Sunport keeps no copy, so it must be online (computer_offline), take work from anywhere "
        "(computer_local_only) and share its chats (computer_chats_not_shared: oo computers set COMPUTER_ID "
        "--share-chats on). Only you read them, with your own login; nobody else and no agent does."))
    chats.add_argument("id", metavar="COMPUTER_ID", help="the computer's ID (computer_id in oo computers list)")
    chats.add_argument("engine", metavar="AGENT", choices=ENGINES, help="the agent: " + ", ".join(ENGINES))
    shown = chats.add_mutually_exclusive_group()
    shown.add_argument("--working", action="store_true", help="only the chats at work now, and those whose turn just ended")
    shown.add_argument("--archived", action="store_true", help="only the chats you archived")
    shown.add_argument("--chat", metavar="CHAT_ID", help="what was said in this chat (its id in the list)")
    send = commands.add_parser("send", parents=[connection], help="a message into one of a computer's own chats",
                               description=(
        "Send a message into one of the computer's own chats, which goes on there as one sent in OpenOrange on that "
        "computer: in Terminal, where the chat is open there. Prints its run as JSON; read the answer with oo computers "
        "chats COMPUTER_ID AGENT --chat CHAT_ID. As for reading them, the computer shares its chats and takes work from "
        "anywhere, and your login may chat with its agent (chat_not_allowed). A chat at work answers session_busy."))
    send.add_argument("id", metavar="COMPUTER_ID", help="the computer's ID (computer_id in oo computers list)")
    send.add_argument("engine", metavar="AGENT", choices=ENGINES, help="the agent: " + ", ".join(ENGINES))
    send.add_argument("chat", metavar="CHAT_ID", help="the chat's id in oo computers chats")
    send.add_argument("message", metavar="MESSAGE", help="what to say")
    send.add_argument("--restore-to", metavar="MESSAGE_ID", help="first take the chat back to this message (its id in oo "
                      "computers chats --chat): after an agent's answer, or to before a message of yours. The agent goes on in a "
                      "copy of its session, the run's nativeSessionId, and the chat as it was is archived. Claude Code, Codex, "
                      "OpenCode and Pi do; the computer's files stay as they are")
    send.add_argument("--model", help="one of the agent's models there, by its id")
    send.add_argument("--mode", metavar="MODE", help="one of the agent's own permission modes for this message, by its id, "
                      "such as Claude Code's acceptEdits or Codex's read-only")
    stop = commands.add_parser("stop", parents=[connection], help="stop the turn under way in one of a computer's own chats",
                               description=(
        "Stop the turn under way in one of the computer's own chats, as the chat's Stop does: a run OpenOrange began, or "
        "the turn in Terminal there, where the agent can be stopped from outside it. Prints the computer's answer."))
    stop.add_argument("id", metavar="COMPUTER_ID", help="the computer's ID (computer_id in oo computers list)")
    stop.add_argument("engine", metavar="AGENT", choices=ENGINES, help="the agent: " + ", ".join(ENGINES))
    stop.add_argument("chat", metavar="CHAT_ID", help="the chat's id in oo computers chats")
    pinned, status = "when it was pinned (pinned_at)", "its status"
    for name, help_text, what, printed, sunport in (
            ("pin", "pin one of a computer's own chats", "Pin one of the computer's own chats: it stands under Pinned in "
             "your chat list, on that computer and on your other devices. Pinned again, it keeps its place.", pinned, "pin"),
            ("unpin", "take your pin off one of a computer's own chats", "Take your pin off one of the computer's own chats, "
             "on every device.", pinned, "unpin"),
            ("archive", "archive one of a computer's own chats", "Archive one of the computer's own chats: it leaves your "
             "chat lists on that computer and on your other devices, and stands among the archived ones in Search.", status,
             "archive"),
            ("unarchive", "bring back one of a computer's own chats", "Bring one of the computer's own chats you archived or "
             "deleted back to your chat lists, on every device.", status, None),
            ("delete", "delete one of a computer's own chats from your lists", "Delete one of the computer's own chats from "
             "your chat lists and the archived ones, on every device. Its agent keeps the session's files, which still open "
             "in Terminal there.", status, "delete"),
            ("rename", "rename one of a computer's own chats", "Rename one of the computer's own chats, on that computer and on "
             "your other devices. A name you give it in its agent afterwards, as with Claude Code's /rename, shows instead.",
             "its name (title)", "rename")):
        mark = commands.add_parser(name, parents=[connection], help=help_text, description=(
            f"{what} The computer keeps this with the chat, so it must be online (computer_offline), as for reading "
            f"its chats. Prints {printed} as JSON."
            + (f" For a chat with a thread_id in oo computers chats, use oo chat {sunport}." if sunport else "")))
        mark.add_argument("id", metavar="COMPUTER_ID", help="the computer's ID (computer_id in oo computers list)")
        mark.add_argument("engine", metavar="AGENT", choices=ENGINES, help="the agent: " + ", ".join(ENGINES))
        mark.add_argument("chat", metavar="CHAT_ID", help="the chat's id in oo computers chats")
        if name == "rename":
            mark.add_argument("--title", required=True, help="the new name, at most 200 characters")
    remove = commands.add_parser("remove", parents=[connection], help="remove a computer, signing out what it signed in "
                                 "with", description=(
        "Remove one of your computers from anywhere. Its agents stop taking messages, and OpenOrange for Mac, oo and "
        "the agents on it are signed out: their sign-ins and keys are revoked, and its agents' model keys too. "
        "model_keys_not_revoked names any model key that couldn't be revoked; revoke it in Settings › Personal keys › "
        "Model keys. To use it here again, sign in on it and link it. Lost or stolen: first change your password "
        "(oo profile password), which signs you out everywhere else, then remove it, and remove it again if it shows "
        "up again."))
    remove.add_argument("id", metavar="COMPUTER_ID", help="the computer's ID (computer_id in oo computers list)")


def run(args, credential) -> int:
    if args.computers_command == "list":
        return transport.run_request(transport.Request(method="GET", path=PATH, base_url=credential.origin,
                                                       token=credential.token))
    if args.computers_command == "remove":
        return transport.run_request(transport.Request(method="DELETE", path=f"{PATH}/{quote(args.id, safe='')}",
                                                       base_url=credential.origin, token=credential.token))
    if args.computers_command == "models":
        path = f"{PATH}/{quote(args.id, safe='')}/harnesses/{args.engine}"
        return transport.run_request(transport.Request(method="PATCH", path=path, json_value={"models": args.models},
                                                       base_url=credential.origin, token=credential.token))
    if args.computers_command == "chats":
        path = f"{PATH}/{quote(args.id, safe='')}/harnesses/{args.engine}/sessions"
        if args.chat is not None:
            path += "/messages?" + urlencode({"id": args.chat})
        elif args.working or args.archived:
            path += "?working=1" if args.working else "?archived=1"
        return transport.run_request(transport.Request(method="GET", path=path, base_url=credential.origin,
                                                       token=credential.token))
    if args.computers_command in ("send", "stop", "pin", "unpin", "rename", *STATUSES):
        return _work(args, credential)
    body = {**({"name": args.name} if args.name is not None else {}),
            **({"access": args.access} if args.access else {}),
            **({"terminal_sessions": args.terminal_sessions == "on"} if args.terminal_sessions else {}),
            **({"share_chats": args.share_chats == "on"} if args.share_chats else {}),
            **{key: None if value == STANDARD else value for key, value in (("icon", args.icon), ("color", args.color)) if value}}
    if args.no_message_agents:
        body["message_agents"] = []
    elif args.message_agent:
        body["message_agents"] = [agents.one_agent(credential, name)["id"] for name in args.message_agent]
    return transport.run_request(transport.Request(method="PATCH", path=f"{PATH}/{quote(args.id, safe='')}",
                                                   json_value=body, base_url=credential.origin, token=credential.token))


def _work(args, credential) -> int:
    """A message into one of the computer's own chats, a stop of its turn, a pin, its name or its status, as its chat on another device sends them."""
    base = f"{PATH}/{quote(args.id, safe='')}/harnesses/{args.engine}"

    def ask(method, path, value=None):
        return transport.Request(method=method, path=f"{base}/{path}", json_value=value, base_url=credential.origin,
                                 token=credential.token)
    if args.computers_command == "send":
        # The runner goes on in the chat's conversation: the one OpenOrange began, or the session itself.
        session = args.chat
        if args.restore_to:
            session = json.loads(transport.run_buffered(ask("POST", "sessions/restore", {"id": session, "message": args.restore_to})))["id"]
        chat = json.loads(transport.run_buffered(ask("GET", "sessions/messages?" + urlencode({"id": session}))))
        return transport.run_request(ask("POST", "runs", {
            "id": str(uuid.uuid4()), "sessionId": chat.get("sessionId") or session, "authority": secrets.token_hex(32),
            "content": args.message, "nativeSessionId": session,
            **({"model": args.model} if args.model else {}), **({"chatMode": args.mode} if args.mode else {})}))
    if args.computers_command in STATUSES:
        return transport.run_request(ask("POST", "sessions/status", {"id": args.chat, "status": STATUSES[args.computers_command]}))
    if args.computers_command == "rename":
        return transport.run_request(ask("POST", "sessions/title", {"id": args.chat, "title": args.title}))
    if args.computers_command != "stop":
        return transport.run_request(ask("POST", "sessions/pin", {"id": args.chat, "pinned": args.computers_command == "pin"}))
    listed = json.loads(transport.run_buffered(ask("GET", "sessions?working=1")))
    going = next((session.get("run") for session in listed.get("sessions") or [] if session.get("id") == args.chat), None)
    return transport.run_request(ask("POST", f"runs/{quote(going, safe='')}/abort", {}) if going
                                 else ask("POST", "sessions/stop", {"id": args.chat}))
