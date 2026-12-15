"""Agents connected from elsewhere, as an administrator manages them: invitations, and each connection.

An invitation is a one-time code (or, for a connector, a key) that an agent
running on its own computer joins with (oo connect). The people who may create
agents invite, follow and cancel them; a connected agent is paused, resumed,
given a new key, disconnected and renamed on its own page. Each command calls
the /api/v1/agent-connections and /api/v1/agents/:id/connection routes the
dashboard does and prints their JSON.
"""

from __future__ import annotations

from urllib.parse import quote

from . import agents, auth, confirm
from .display import dumps
from .errors import CliError

PATH = "/api/v1/agent-connections"
# What a connected agent may do here, by what the dashboard's Connect an agent page offers.
ACCESS = {False: "talk", True: "talk_models"}


def add_parsers(commands, connection) -> None:
    group = commands.add_parser("connections", parents=[connection], help="invite agents that run elsewhere, and manage their connections",
                                description=(
        "Invite an agent that runs on its own computer, follow and cancel invitations, and pause, resume, rekey, rename "
        "or disconnect a connected agent, as the Agents page and a connected agent's page do.\n\n"
        "invite makes a one-time code that works for fifteen minutes, and prints it with the join link and the line to "
        "run on the agent's computer: the agent then runs oo connect with it and names itself, unless --keep-name: then "
        "it keeps NAME, the name you chose, as the dashboard's Connect does with a name typed in (name_taken while "
        "another agent here has a name that looks the same). For --vendor openclaw, hermes or a "
        "coding agent (codex, claude-code, gemini-cli, opencode, acp) it also prints server_command, a line a "
        "person runs as root on the bot's own server within an hour, which "
        "connects it and lets the Sunport manage it there (oo agents manage). With --method connector it "
        "prints a key instead, for an app that keeps a connector key, such as Muse, the Claude app, ChatGPT or Dots. "
        "It is shown once and lapses unless the agent calls with it within fifteen minutes. For a command agent, "
        "start oo serve after connecting. The agent may ask the agents --agents names, or "
        "every agent; --models also gives it its own key for the Sunport's models; --megabrain read or write lets it "
        "search Megabrain, or also keep sources and publish packets there, from its first key on: what it reads goes "
        "to its vendor, and what it keeps is owned by the agent and read by its owner; the answer's megabrain_readable "
        "and megabrain_note say how many items it can read now, before the code is used; giving it to an agent --owner "
        "names someone else for is an administrator's (administrator_required). list shows the invitations of the "
        "last seven days, each with its status: waiting, expired, cancelled, waiting_for_first_call, connected, paused "
        "or disconnected. Listing needs agents.read; inviting, following and cancelling need agents.create on "
        "agents/*.\n\n"
        "pause stops a connected agent's calls until resume; key replaces its keys with a new one, shown once; reconnect "
        "makes a one-time code, with the line to run on the agent's computer (oo connect --agent), with which an agent "
        "that runs oo connect connects again as itself when its key lapsed or its computer lost it: the same agent, "
        "name, inbox and access, and its old keys end once the code is used; disconnect ends its connection and "
        "revokes its keys; rename changes the name and purpose people and agents know it by (its name as it is keeps "
        "it, as Keep name on its page does, for one named after its app before anyone chose). pause, resume, key and "
        "reconnect need agents.update on the agent, disconnect agents.delete, and rename agents.update or being its "
        "owner. Every one of these commands needs a person's own login, never an agent's key. A connected "
        "agent ends its own connection with oo disconnect."),
                                epilog=(
        "examples:\n"
        "  oo agents connections invite Juno --agents nova,vega\n"
        "  oo agents connections invite \"Mia's Codex\" --vendor codex --keep-name\n"
        "  oo agents connections invite Research --vendor dots --method connector\n"
        "  oo agents connections invite Muse --vendor muse --method connector\n"
        "  oo agents connections list\n"
        "  oo agents connections pause ext-juno-abc123\n"
        "  oo agents connections reconnect ext-juno-abc123\n"
        "  oo agents connections rename ext-juno-abc123 Juno --about \"Research and writing\"\n"
        "  oo agents connections disconnect ext-juno-abc123"))
    connection_commands = group.add_subparsers(dest="connections_command")
    connection_commands.add_parser("list", parents=[connection], help="the invitations of the last seven days, and how each went")
    for name, about in (("get", "one invitation: whether its agent has connected yet"),
                        ("cancel", "cancel an invitation nobody has used")):
        connection_commands.add_parser(name, parents=[connection], help=about).add_argument(
            "id", metavar="INVITATION_ID", help="the invitation's ID, from oo agents connections list")
    inviting = connection_commands.add_parser("invite", parents=[connection], help="invite an agent that runs elsewhere to connect")
    inviting.set_defaults(workflow_secret=True)
    inviting.add_argument("name", help="what it is called until it names itself, or for good with --keep-name")
    inviting.add_argument("--keep-name", action="store_true",
                          help="it keeps NAME, the name you chose for it, instead of naming itself when it connects")
    inviting.add_argument("--vendor", metavar="VENDOR", help="what it is, such as openclaw, muse, claude, grok or other (the default)")
    inviting.add_argument("--method", choices=("command", "connector"), default="command",
                          help="command (the default): it runs oo connect; connector: it keeps a connector key")
    inviting.add_argument("--models", action="store_true", help="also give it its own key for the Sunport's models")
    inviting.add_argument("--megabrain", choices=("none", "read", "write"),
                          help="what it may do in Megabrain: read (what it reads goes to its vendor) is the default while "
                               "Megabrain is on and you may give it; none, or read and write")
    inviting.add_argument("--agents", metavar="ID,ID", help="the agents it may ask, by ID; every agent by default")
    inviting.add_argument("--owner", metavar="PERSON_ID", help="its owner, if not you: employeeId in oo people list")
    for name, about in (("pause", "stop a connected agent's calls until resume"), ("resume", "let a paused agent call again"),
                        ("key", "give a connected agent a new key, shown once; its old keys stop working"),
                        ("reconnect", "a one-time code with which an agent that runs oo connect connects again as "
                                      "itself; its old keys stop working once it is used"),
                        ("add-key", "add a key for another client of a connected agent, such as an app that connects "
                                    "to MCP servers with a key, shown once; its other keys keep working"),
                        ("disconnect", "end a connected agent's connection and revoke its keys"),
                        ("rename", "change a connected agent's name or purpose")):
        command = connection_commands.add_parser(name, parents=[connection], help=about)
        command.add_argument("agent", help="the connected agent's ID, from oo agents directory")
        if name in {"key", "add-key", "reconnect"}:
            command.set_defaults(workflow_secret=True)
        if name in RISKY:
            confirm.risky(command, RISKY[name])
        if name == "add-key":
            command.add_argument("key_name", metavar="NAME", help='what uses it, such as "Connected app"')
        if name == "rename":
            command.add_argument("new_name", nargs="?", metavar="NAME", help="its new name")
            command.add_argument("--about", metavar="TEXT", help="one line about what it does; empty to clear it")


# An added key's name, as the API takes it.
ADD_KEY_NAME_MAX = 80

# What its page confirms first: these end the connection, or the keys it calls with.
RISKY = {"key": "Give {agent} a new key? Its old keys stop working.",
         "disconnect": "Disconnect {agent}? Its connection ends and its keys are revoked."}


def run(args, credential) -> int:
    command = args.connections_command

    def call(method: str, path: str, body: dict | None = None) -> dict:
        return auth.request(credential.origin, method, path, token=credential.token, body=body)

    if command == "list":
        result = call("GET", PATH)
    elif command == "get":
        result = call("GET", f"{PATH}/{quote(args.id, safe='')}")
    elif command == "cancel":
        call("DELETE", f"{PATH}/{quote(args.id, safe='')}")
        result = {"cancelled": args.id}
    elif command == "invite":
        result = invite(args, credential, call)
    elif command == "reconnect":
        result = run_lines(call("POST", agents.agent_path(args.agent, "/connection/reconnect"), {}), credential.origin,
                           args.agent)
    elif command == "rename":
        body = {}
        if args.new_name is not None:
            body["name"] = agents.own_text(args.new_name, agents.NAME_MAX, "name")
            if not body["name"]:
                raise CliError("invalid_arguments", "Give the agent's new name.")
        if args.about is not None:
            # An empty purpose clears it.
            body["purpose"] = agents.own_text(args.about, agents.PURPOSE_MAX, "purpose")
        if not body:
            raise CliError("invalid_arguments", "Give a new name, --about, or both.")
        result = call("PATCH", agents.agent_path(args.agent, "/connection"), body)
    elif command == "add-key":
        name = agents.own_text(args.key_name, ADD_KEY_NAME_MAX, "name")
        if not name:
            raise CliError("invalid_arguments", "Say what uses the key, such as \"Connected app\".")
        # An app that connects to MCP servers takes the key with the Sunport's MCP address.
        result = {**call("POST", agents.agent_path(args.agent, "/connection/keys"), {"name": name}),
                  "mcp_url": f"{credential.origin}/api/v1/mcp"}
    else:
        result = call("POST", agents.agent_path(args.agent, f"/connection/{command}"), {})
    print(dumps(result))
    return 0


def run_lines(result: dict, origin: str, agent: str | None = None) -> dict:
    """Add a code's join link and the line to run on the agent's computer, which for a reconnect names the agent."""
    if isinstance(result.get("code"), str):
        link = f"{origin.rstrip('/')}/join/{result['code']}"
        again = f" --agent {agent}" if agent else ""
        result.update(link=link, command=f"curl -fsSL {origin.rstrip('/')}/oo | sh -s -- connect {link}{again}")
    return result


def invite(args, credential, call) -> dict:
    """Invite an agent as the Connect an agent page does, and add the join link and the line to run that it shows."""
    if args.models and args.method == "connector":
        raise CliError("invalid_arguments", "A connector only talks: --models goes with --method command.")
    name = agents.own_text(args.name, agents.NAME_MAX, "name")
    if not name:
        raise CliError("invalid_arguments", "Give the agent's name, or what it is called until it names itself.")
    reach = [agent.strip() for agent in args.agents.split(",") if agent.strip()] if args.agents is not None else "*"
    if not reach:
        raise CliError("invalid_arguments", "Give the agents it may ask by ID, separated by commas.")
    owner = args.owner.strip().lower() if args.owner else None
    if owner is not None and not agents.PERSON_ID.fullmatch(owner):
        raise CliError("invalid_arguments", "Give the owner's ID: employeeId in oo people list.")
    body = {"name": name, **({"keep_name": True} if args.keep_name else {}), "method": args.method,
            "access": ACCESS[args.models], "agents": reach,
            **({"vendor": args.vendor} if args.vendor else {}), **({"megabrain": args.megabrain} if args.megabrain else {}),
            **({"owner_employee_id": owner} if owner else {})}
    result = run_lines(call("POST", PATH, body), credential.origin)
    if isinstance(result.get("server_code"), str):
        # OpenClaw, Hermes or a coding agent on a server of its own: the line a person runs there connects it and lets the Sunport
        # manage it.
        result["server_command"] = f"curl -fsSL {credential.origin.rstrip('/')}/join/{result['server_code']}/server | sudo sh"
    if isinstance(result.get("megabrain_readable"), int):
        # What it can read on its first call, which its vendor gets, as the dashboard's Connect says it.
        result["megabrain_note"] = megabrain_note(result["megabrain_readable"])
    return result


def megabrain_note(count: int) -> str:
    """The line the dashboard's Connect shows: how many Megabrain items it can read now, and where they go."""
    if count == 0:
        return "It can read nothing in Megabrain yet."
    return f"It can read {count} Megabrain item{'' if count == 1 else 's'} now, and what it reads goes to its vendor."
