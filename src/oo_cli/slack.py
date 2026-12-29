"""OpenOrange's own Slack app: linking your Slack account to talk to your agents there, and, for a Sunport administrator, the
Slack workspaces it is in and the channels where an agent answers, adding it and removing it."""

from __future__ import annotations

from urllib.parse import quote

from . import agents, buzz, confirm, transport
from .api_access import Client, _clean, _json_option, _print_json, _print_table
from .errors import CliError

PATH = "/connections/slack"
OWN = "/profile/slack"


def add_parsers(groups, connection) -> None:
    # No help line: oo doesn't name it, nor do the docs, until the app is offered to customers.
    parser = groups.add_parser("slack", parents=[connection], description=(
        "Talk to your agents in Slack: link your Slack account to you. Sunport administrators add OpenOrange to a Slack "
        "workspace or an agent to a channel there, see where they are, and remove them. An agent's own Slack bot is "
        "separate: see oo agents channels."), epilog=(
        "examples:\n"
        "  oo slack link\n"
        "  oo slack status\n"
        "  oo slack install\n"
        "  oo slack channel-code research\n"
        "  oo slack channel-remove launch\n"
        "  oo slack remove Brannoway"))
    commands = parser.add_subparsers(dest="slack_command")
    link = commands.add_parser("link", parents=[connection], help="link your Slack account to you", description=(
        "Get a code and send it to OpenOrange in Slack, as a message. What you write there then reaches your agents as you. "
        "The code works once, until expires_at. It needs your own login, not a key limited in what it may do "
        "(full_identity_required)."))
    _json_option(link)
    unlink = commands.add_parser("unlink", parents=[connection], help="unlink your Slack account", description=(
        "Unlink your Slack account in one Slack workspace: what you write to OpenOrange there no longer reaches your agents. "
        "It needs your own login, not a key limited in what it may do (full_identity_required)."))
    unlink.add_argument("workspace", metavar="NAME", nargs="?", help="the Slack workspace's name or ID; needed when you are linked in several")
    status = commands.add_parser("status", parents=[connection], help="the Slack workspaces OpenOrange is in", description=(
        "List the Slack workspaces OpenOrange is in: for an administrator, which of them they have to add it to again, and "
        "for anybody else, in which of them they are linked."))
    _json_option(status)
    commands.add_parser("install", parents=[connection], help="add OpenOrange to a Slack workspace, in your browser",
                        description=(
        "Open the page of your Sunport's dashboard where you add OpenOrange to a Slack workspace, and print its address. "
        "Slack asks you to allow it there, so start and finish it in the same browser."))
    remove = commands.add_parser("remove", parents=[connection], help="remove OpenOrange from a Slack workspace", description=(
        "Remove OpenOrange from a Slack workspace. Only an administrator can, with their own sign-in."))
    remove.add_argument("workspace", metavar="NAME", help="the Slack workspace's name or ID, as oo slack status shows it")
    confirm.risky(remove, "Remove OpenOrange from the Slack workspace {workspace}? Nobody there can write to your agents "
                          "through it any more.")
    channels = commands.add_parser("channels", parents=[connection], help="the Slack channels where an agent answers", description=(
        "List the Slack channels where an agent answers whoever mentions OpenOrange, and the agent of each."))
    _json_option(channels)
    code = commands.add_parser("channel-code", parents=[connection], help="add an agent to a Slack channel", description=(
        "Get a code that adds an agent to a Slack channel: invite OpenOrange to the channel, then mention it there with the "
        "code. People there who linked their Slack account then ask the agent by mentioning OpenOrange, each at their own "
        "access. The channel becomes a group chat in OpenOrange that you own. In a channel that has an agent already, the "
        "new one takes its place, in a new group chat. The code works once, until expires_at. Only an administrator can, "
        "with their own sign-in."))
    code.add_argument("agent", metavar="AGENT", help="the agent's ID or name")
    _json_option(code)
    leave = commands.add_parser("channel-remove", parents=[connection], help="remove OpenOrange's agent from a Slack channel", description=(
        "Stop answering in a Slack channel. Its group chat stays in OpenOrange. Only an administrator can, with their own "
        "sign-in."))
    leave.add_argument("channel", metavar="NAME", help="the channel's name or ID, as oo slack channels shows it")
    confirm.risky(leave, "Stop answering in the Slack channel {channel}? Nobody there can ask your agents any more.")


def run(args, credential) -> int:
    client = Client(credential)
    if args.slack_command == "link":
        code = client.call("POST", f"{OWN}/code", {})
        if args.json_output:
            return _print_json(code)
        print(f"Send this code to OpenOrange in Slack, as a message: {_clean(code['code'])}")
        print("Send it yourself: whoever sends it writes as you.")
        return 0
    if args.slack_command == "unlink":
        linked = [one for one in client.call("GET", OWN)["workspaces"] if one["linked"]]
        if args.workspace is None and len(linked) > 1:
            raise CliError("ambiguous_slack_workspace", "You are linked in several Slack workspaces; name one.", ids=[one["id"] for one in linked])
        if not linked:
            raise CliError("slack_not_linked", "Your Slack account isn't linked; see oo slack link.")
        workspace = linked[0] if args.workspace is None else _named(linked, args.workspace, "workspace", "You aren't linked in a Slack workspace with that name or ID.")
        client.call("DELETE", f"{OWN}/{quote(workspace['id'], safe='')}")
        print(f"Unlinked your account in the Slack workspace {_clean(workspace['name'])}.")
        return 0
    if args.slack_command in ("channels", "channel-code", "channel-remove"):
        return _channels(client, credential, args)
    # Every command for administrators reads this first, so whoever can't use the app gets the Sunport's own answer.
    try:
        answer = client.call("GET", PATH)
    except transport.RequestFailure as exc:
        body = exc.details.get("body")
        if args.slack_command != "status" or not isinstance(body, dict) or body.get("error") != "administrator_required":
            raise
        answer = client.call("GET", OWN)
        if args.json_output:
            return _print_json(answer)
        _print_table(["NAME", "LINKED", "ID"], [[one["name"], "yes" if one["linked"] else "no", one["id"]] for one in answer["workspaces"]])
        return 0
    workspaces = answer.get("workspaces", [])
    if args.slack_command == "install":
        address = f"{credential.origin}/settings/connections#slack"
        print(f"Add OpenOrange to Slack in your browser. If it doesn't open, open this address:\n{address}")
        buzz.open_browser(address)
        return 0
    if args.slack_command == "remove":
        workspace = _named(workspaces, args.workspace, "workspace", "OpenOrange isn't in a Slack workspace with that name or ID; see oo slack status.")
        client.call("DELETE", f"{PATH}/{quote(workspace['id'], safe='')}")
        print(f"Removed OpenOrange from the Slack workspace {_clean(workspace['name'])}.")
        return 0
    if args.json_output:
        return _print_json(answer)
    if not workspaces:
        print("OpenOrange isn't in a Slack workspace yet. Add it with oo slack install.")
        return 0
    _print_table(["NAME", "STATUS", "ID"], [[one["name"], "add again" if one["needs_reinstall"] else "added", one["id"]]
                                            for one in workspaces])
    if any(one["needs_reinstall"] for one in workspaces):
        print("\nWhere it says add again, run oo slack install.")
    return 0


def _channels(client: Client, credential, args) -> int:
    path = f"{PATH}/channels"
    if args.slack_command == "channel-code":
        code = client.call("POST", f"{path}/code", {"agent_id": agents.one_agent(credential, args.agent)["id"]})
        if args.json_output:
            return _print_json(code)
        print(f"Invite OpenOrange to the Slack channel, then write there: @OpenOrange {_clean(code['code'])}")
        return 0
    answer = client.call("GET", path)
    if args.slack_command == "channel-remove":
        channel = _named(answer["channels"], args.channel.removeprefix("#"), "channel",
                         "No agent answers in a Slack channel with that name or ID; see oo slack channels.")
        client.call("DELETE", f"{path}/{quote(channel['workspace_id'], safe='')}/{quote(channel['id'], safe='')}")
        print(f"Stopped answering in #{_clean(channel['name'])}.")
        return 0
    if args.json_output:
        return _print_json(answer)
    if not answer["channels"]:
        print("No agent answers in a Slack channel yet. Add one with oo slack channel-code AGENT.")
        return 0
    _print_table(["CHANNEL", "AGENT", "SLACK WORKSPACE", "ID"], [[f"#{one['name']}", one["agent"], one["workspace"], one["id"]]
                                                                for one in answer["channels"]])
    return 0


def _named(places: list[dict], value: str, kind: str, none: str) -> dict:
    """The Slack workspace or channel (`kind`) with this ID, or this name ignoring case. Two can have the same name."""
    found = [one for one in places if one["id"] == value] or \
        [one for one in places if one["name"].casefold() == value.casefold()]
    if not found:
        raise CliError(f"slack_{kind}_not_found", none)
    if len(found) > 1:
        raise CliError(f"ambiguous_slack_{kind}", f"Several Slack {kind}s have that name; use the ID.",
                       ids=[one["id"] for one in found])
    return found[0]
