"""The changes Clem asked to make that wait for an administrator's one click, and Clem's own chat bots.

Clem does what an administrator asks it in web chat, as them, and
everything else on its own permissions. Only deleting, making or removing a
key, changing who is an administrator, more access for itself and most of what
the dashboard and oo confirm first, such as stopping a VM, wait for one click: on
its card in the chat, in Settings > Clem, or with oo clem approve.

Which messages Clem writes people without being asked is chosen in Settings > Clem's Alerts from Clem or with
oo clem alerts, for the whole Sunport. oo clem notes reads what Clem noted for administrators, sent or not.

Clem's own chat bots are managed on the Channels tab of Clem's agent page,
or with oo clem bots: connecting and disconnecting one and who may message Clem
are an administrator's own decisions, with their sign-in or their own
unrestricted key; Clem never makes them. oo clem bots link is Clem's: a field for a bot's token in the web chat of the
administrator who asked.
"""

from __future__ import annotations

from pathlib import Path
import re
import sys
from urllib.parse import quote

from . import auth, confirm, jobs, old_names, transport
from .agents import TOKEN_MAX
from .buzz_keys import BUZZ_DESKTOP_STEPS
from .chat_apps import CHAT_APPS, CLEM_CHAT_APP_IDS
from .display import dumps
from .vm import duration_choice
from .errors import CliError

CLEM_ID = "openorange-clem"
ACTIONS_PATH = "/api/v1/clem-actions"
ALERTS_PATH = "/api/v1/clem-alerts"
NOTES_PATH = "/api/v1/clem-notes"
# A change Clem asked for, as its card and oo clem waiting name it.
ACTION_ID = re.compile(r"p-[0-9a-f]{32}")
# The chat apps Clem's bots run on.
CHANNELS = CLEM_CHAT_APP_IDS
# Those whose bot brings tokens a person pastes: iMessage has none, and the Sunport makes a Buzz bot's key.
TOKEN_CHANNELS = tuple(app for app in CHANNELS if CHAT_APPS[app]["botToken"] and not CHAT_APPS[app]["botTokenMade"])


def add_parsers(groups, connection, wait_options) -> None:
    clem = groups.add_parser("clem", parents=[connection], help="Clem's changes that wait for a click, Clem's alerts, and Clem's chat bots",
                             description=(
        "The changes Clem asked to make that wait for an administrator's one click: deleting, "
        "making or removing a key, changing who is an administrator, more access for Clem itself, and most of "
        "what the dashboard and oo confirm first, such as stopping a VM or someone else's environment. "
        "Everything else it does at once, for the person who asked it and within their permissions, or on its "
        "own; a chat run that names no linked person only reads. "
        "oo clem alerts chooses which messages Clem writes people without being asked. "
        "oo clem bots manages Clem's own chat bots, as the Channels tab of Clem's agent page does."),
                             epilog=(
        "examples:\n"
        "  oo clem waiting\n"
        "  oo clem approve p-0123456789abcdef0123456789abcdef\n"
        "  oo clem approve --until-revoked p-0123456789abcdef0123456789abcdef\n"
        "  oo clem alerts secret-saved on\n"
        "  oo clem bots list"))
    commands = clem.add_subparsers(dest="clem_command")
    commands.add_parser("waiting", parents=[connection], help="the changes Clem asked for, waiting ones first",
                        description=(
        "Print the changes Clem asked for as JSON: those waiting for a click first, each with what it will "
        "do, why it waits and who asked; then the last ones decided, with who decided, how it went and, for a "
        "member's, whether they were told where they asked (confirm.told). Approve one "
        "with oo clem approve ID, or refuse it with oo clem decline ID; or do it on its card in the chat, or in "
        "Settings > Clem."))
    for name, help_text, verb in (("approve", "approve a change Clem asked for: it runs at once", "Approve"),
                                  ("decline", "refuse a change Clem asked for: nothing runs", "Refuse")):
        deciding = commands.add_parser(name, parents=[connection], help=help_text, description=(
            f"{verb} one of the changes Clem asked for, as Approve or Decline on its card does. oo sends the change "
            "exactly as oo clem waiting lists it, by its payloadHash, so a change that is no longer that one is "
            "refused (payload_changed). Only an administrator decides, as a person: with their own sign-in or an "
            "unrestricted key of their own (full_identity_admin_required otherwise), never Clem. An approved change "
            "runs at once, with the approver's permissions. It prints the change as decided, whether someone "
            "decided it already (already), and for an approval what running it answered (result)."))
        deciding.add_argument("action_id", metavar="ID", help="the change's ID, p-…, from oo clem waiting")
        if name == "approve":
            length = deciding.add_mutually_exclusive_group()
            length.add_argument("--for", dest="duration", help="choose the duration on a VM access card, such as 1h or 7d")
            length.add_argument("--until-revoked", action="store_true", help="give VM access with no end, on that VM alone")

    alerts = commands.add_parser("alerts", parents=[connection], help="which messages Clem sends without being asked",
                                 description=(
        "Print Alerts from Clem as JSON, or turn one on or off, as its switch in Settings > Clem does: for everyone "
        "on this Sunport, in every chat app Clem writes in. Each alert has its id, group, title, whether it is on "
        "(enabled) and who last changed it. What an alert that is off would have said still shows in the dashboard. "
        "Decisions that wait for a person, security messages and answers to what someone asked for have no switch. "
        "Reading needs settings.read; only an administrator changes one, and each change is in the audit log."), epilog=(
        "examples:\n"
        "  oo clem alerts\n"
        "  oo clem alerts secret-saved on\n"
        "  oo clem alerts disk-grew off"))
    alerts.add_argument("alert", metavar="ALERT", nargs="?", help="the alert's id, from oo clem alerts")
    alerts.add_argument("state", choices=("on", "off"), nargs="?", help="on: Clem sends it; off: Clem doesn't")
    commands.add_parser("notes", parents=[connection], help="what Clem noted for administrators, newest first",
                        description=(
        "Print Clem's latest notes for administrators as JSON: things to know with nothing to approve, such as an "
        "agent's iMessage number added to a group it can't answer in. Each is kept whether or not Clem sends Notes "
        "(oo clem alerts notes on). Settings > Approvals shows them too. Only an administrator reads them."))

    bots = commands.add_parser("bots", parents=[connection], help="Clem's own chat bots and who may message Clem",
                               description=(
        "Clem's own Telegram, Mattermost, Slack, LINE and Buzz bots, as the Channels tab of Clem's agent page shows them, whether connected there "
        "or set up with the Sunport: list reads them, with who may message Clem on each and who asked to. "
        "Connecting or disconnecting a bot, approving or removing who may message Clem and letting a bot take groups "
        "are an administrator's own decisions, with their sign-in or an unrestricted key of their own; Clem never "
        "makes them. By default a bot lets in every verified person, a chat account linked to an active person in "
        "Users (access); approval, for a bot that lets in only approved people, is for such an account too. Clem acts "
        "for each with their own permissions. Replacing a bot's token (token) needs hosts.manage and jobs.create.\n\n"
        "Each runs its job and follows it to its end, as oo run --wait does: exit 0 succeeded, 1 failed, 124 timed "
        "out while the job continues (follow it with oo jobs wait JOB_ID). A bot token is read from a file or "
        "stdin, never from an argument, and is never printed."), epilog=(
        "examples:\n"
        "  oo clem bots list\n"
        "  oo clem bots connect telegram telegram-token.txt\n"
        "  oo clem bots link telegram\n"
        "  oo clem bots connect mattermost mattermost-token.txt --server https://chat.example.com\n"
        "  oo clem bots slack-app\n"
        "  oo clem bots connect slack slack-bot-token.txt --app-token slack-app-token.txt\n"
        "  oo clem bots connect line line-access-token.txt --app-token line-channel-secret.txt\n"
        "  oo clem bots connect imessage\n"
        "  oo clem bots connect buzz --relay https://buzz.example.com "
        "--room 0a1b0a1b-0a1b-4a1b-8a1b-0a1b0a1b0a1b\n"
        "  oo clem bots approve telegram 123456789\n"
        "  oo clem bots approve imessage +14155550123\n"
        "  oo clem bots remove telegram 123456789\n"
        "  oo clem bots groups telegram on\n"
        "  oo clem bots access mattermost allowlist\n"
        "  oo clem bots token telegram new-token.txt\n"
        "  oo clem bots token slack slack-bot-token.txt --app-token slack-app-token.txt\n"
        "  oo clem bots disconnect telegram"))
    bot_commands = bots.add_subparsers(dest="bots_command")
    listing = bot_commands.add_parser("list", parents=[connection], help="Clem's bots, who may message Clem and who asked",
                                      description=(
        "Read Clem's bots again (hosts.channel-tokens) and print the finished job: its result lists each chat app's "
        "bot, whether it was connected here, who may message Clem on it (approved), who asked to (pending) and the groups an administrator trusted (trusted_groups), "
        "and the chat apps a bot can still be connected for (connectable). It never shows a token."))
    connecting = bot_commands.add_parser("connect", parents=[connection], help="connect a chat bot to Clem",
                                         description=(
        "Connect a bot to Clem, as Connect on Clem's agent page does: a Telegram bot with its token, a "
        "Mattermost bot with its token and --server, or a Slack app with its bot token (xoxb-) and --app-token "
        "(xapp-, Socket Mode). A LINE bot takes its channel access token and, with --app-token, its channel "
        "secret, and needs no agent or VM of its own: the Sunport gives LINE the bot's webhook address and has LINE "
        "try it, and the result's webhook says what came of it (ok; off: turn on Use webhook in the LINE Developers "
        "Console; secret_mismatch; unreachable; refused or unchecked: set the Webhook URL to webhook_url by hand), "
        "with a next_step in words. It needs a Sunport whose web address is public "
        "(channel_environment_unsupported otherwise), and takes direct messages only. "
        "iMessage takes nothing: Clem texts from a number OpenOrange holds. A Buzz bot takes "
        "its community with --relay and the rooms it answers in with --room, and no token: the Sunport makes the "
        "bot's key, and the result names its public key, which a room's owner gives the Bot role there. Clem's "
        "gateway restarts with it. oo clem bots slack-app makes that Slack app. A community hosted by Buzz refuses "
        f"the bot (relay_requires_federated_identity). {BUZZ_DESKTOP_STEPS}"))
    connecting.add_argument("channel", choices=CHANNELS, help="the chat app")
    _token_file(connecting, "the bot's token (Slack: its xoxb- bot token; LINE: its channel access token; "
                            "iMessage: none)", optional=True)
    connecting.add_argument("--app-token", metavar="FILE",
                            help="a file holding the second secret: Slack's app-level xapp- token, LINE's channel secret")
    connecting.add_argument("--server", metavar="URL", help="Mattermost: the server's https address")
    connecting.add_argument("--relay", metavar="ADDRESS",
                            help="Buzz: the community's address, as the Buzz app shows it, or an invite link")
    connecting.add_argument("--room", dest="rooms", action="append", metavar="ROOM",
                            help="Buzz: a room the bot answers in, by its ID or a link to it; once per room")
    linking = bot_commands.add_parser("link", parents=[connection], help="a field for a bot's token in an administrator's own chat with Clem",
                                      description=(
        "Clem runs it when an administrator asks it, in their own web chat, to connect its bot or to give the bot it has "
        "there a new token. A field for the token (Slack and LINE: both secrets; Mattermost: the server's address too) "
        "opens in that chat, for that administrator alone, for 15 minutes. Their Connect there runs what connect or token "
        "runs, as them, and Clem hears in the chat how it went, never the token. Nobody else gets a field: a member hears "
        "which administrators may (administrator_required), and a group, a chat app or a schedule where to ask "
        "(own_web_chat_required). With your own sign-in use connect or token instead (clem_agent)."))
    linking.add_argument("channel", choices=TOKEN_CHANNELS, help="the chat app")
    making = bot_commands.add_parser("slack-app", parents=[connection], help="the link that creates Clem's Slack app",
                                     description=(
        "Print the link that opens Slack's Create dialog with Clem's Slack app filled in, as Create the Slack app in "
        "Clem's agent page does; --json prints the link and the app's manifest. It needs no sign-in, so it also "
        "serves the Slack tokens a new Sunport's setup takes, and it connects nothing: choose the "
        "Slack workspace and create the app, install it and copy its Bot User OAuth Token (xoxb-), generate an "
        "App-Level Token with connections:write under Basic Information (xapp-), then connect it with oo clem bots "
        "connect slack."))
    making.add_argument("--json", action="store_true", dest="json_output", help="print the link and the app's manifest")
    disconnecting = bot_commands.add_parser("disconnect", parents=[connection], help="disconnect one of Clem's bots",
                                            description=(
        "Disconnect Clem's bot, as Disconnect on Clem's agent page does, whether it was connected there or set up "
        "with the Sunport: Clem stops answering there, its token is cleared, and updates leave the channel out (on a "
        "Sunport OpenOrange manages, a deploy may write OpenOrange's copy of the token back, unused). It asks "
        "first, or takes --yes."))
    disconnecting.add_argument("channel", choices=CHANNELS, help="the chat app")
    confirm.risky(disconnecting, "Disconnect Clem's {channel} bot? Clem stops answering there, and updates leave it "
                                 "out.")
    senders = [bot_commands.add_parser(name, parents=[connection], help=help_text) for name, help_text in (
        ("approve", "let a person's linked chat account message Clem"), ("remove", "stop a chat account messaging Clem"))]
    for sender in senders:
        sender.add_argument("channel", choices=CHANNELS, help="the chat app")
        sender.add_argument("sender", metavar="CHAT_ID", help="the chat account's ID, as oo clem bots list shows it")
    senders[0].add_argument("--person", metavar="PERSON_ID", help="whose account it is, for one linked to nobody (oo people "
                                                                   "list): it is linked to them first, as oo people chats "
                                                                   "link does")
    grouping = bot_commands.add_parser("groups", parents=[connection], help="let a bot take messages in groups, or not",
                                       description=(
        "Let Clem's bot take messages in the groups it is in, mentioning Clem (on), or keep it to private messages "
        "(off), as its Groups switch on Clem's agent page does. In a group, the people who may message it (on "
        "Slack, a channel's members) each ask as themselves, with their own permissions. A bot set up with the "
        "Sunport is then managed there like one connected there. Clem's LINE bot takes direct messages only "
        "(direct_only)."))
    grouping.add_argument("channel", choices=CHANNELS, help="the chat app")
    grouping.add_argument("groups", choices=("on", "off"), help="on: groups too; off: private messages only")
    opening = bot_commands.add_parser("access", parents=[connection], help="who may message Clem on a bot",
                                      description=(
        "Choose who may message Clem's bot, as its Every verified person switch on Clem's agent page does: verified, "
        "the default, lets in everyone with a chat account linked to an active person in Users, and people added "
        "later too, in one change and without restarting Clem; allowlist lets in only the people approved with oo "
        "clem bots approve, starting with the verified people as they are then. Either way Clem acts for each with "
        "their own permissions. While a bot lets in every verified person, remove is refused (access_is_verified): "
        "unlink the account in Users instead. iMessage always lets in the people approved there "
        "(access_not_offered), and a bot other agents share keeps its own rules (channel_shared)."))
    opening.add_argument("channel", choices=CHANNELS, help="the chat app")
    opening.add_argument("mode", choices=("verified", "allowlist"),
                         help="verified: every verified person; allowlist: only the people approved")
    trusting = bot_commands.add_parser("trust", parents=[connection],
                                       help="let everyone in one group make Clem act as you, or not", description=(
        "Trust one group of Clem's bot on that chat app, by its ID there (a Telegram group's chat ID, a Slack or "
        "Mattermost channel's ID), as Trusted groups on Clem's agent page does: there Clem acts as you, the "
        "administrator who trusted it, for whoever writes, as in your own direct message with it. on asks first, or "
        "takes --yes; off takes it back, on the next message."))
    trusting.add_argument("channel", choices=CHANNELS, help="the chat app")
    trusting.add_argument("trusted_group", metavar="GROUP", help="the group's ID on that chat app")
    trusting.add_argument("trust", choices=("on", "off"), help="on: Clem acts as you there; off: as each sender again")
    confirm.risky(trusting, lambda args: args.trust == "on" and (
        f"Trust the group {args.trusted_group} of Clem's {args.channel} bot? Everyone in this group, and any app or "
        "webhook posting there, can make Clem act with full access, as you. Trust only a group where posting is "
        "limited to people you'd trust with that."))
    replacing = bot_commands.add_parser("token", parents=[connection], help="give one of Clem's bots a new token",
                                        description=(
        "Replace the token of Clem's bot, as Replace token on Clem's agent page does, such as after the old one "
        "leaked; Slack takes its bot token (xoxb-) with --app-token (xapp-), as for moving to another Slack app. "
        "Both are checked first, and who may message Clem stays. LINE takes its channel access token with its "
        "channel secret as --app-token: LINE then tries the bot with them, and the result's webhook says what came "
        "of it. --new-bot says the token is another bot's: Clem then answers there, and it asks first, or takes "
        "--yes."))
    replacing.add_argument("channel", choices=CHANNELS, help="the chat app")
    _token_file(replacing, "the new token (Slack: its xoxb- bot token; LINE: its channel access token)")
    replacing.add_argument("--app-token", metavar="FILE",
                           help="a file holding the second secret: Slack's app-level xapp- token, LINE's channel secret")
    replacing.add_argument("--new-bot", action="store_true", help="the token is another bot's")
    confirm.risky(replacing, lambda args: f"Move Clem's {args.channel} bot to another bot? Clem then answers there."
                                          if args.new_bot else None)
    for command in (listing, connecting, disconnecting, replacing, grouping, opening, trusting, *senders):
        wait_options(command)


def _token_file(parser, what: str, *, optional: bool = False) -> None:
    parser.add_argument("token_path", metavar="FILE", nargs="?" if optional else None,
                        help=f"a file holding {what}, or - for stdin")


def _token(path: str, what: str) -> str:
    """A bot token from a file or stdin, as oo namespace connection reads one: never from an argument."""
    if path == "-":
        raw = sys.stdin.read(TOKEN_MAX + 2)
    else:
        with Path(path).open() as handle:
            raw = handle.read(TOKEN_MAX + 2)
    token = raw.strip()
    if not token or len(token) > TOKEN_MAX:
        raise CliError("invalid_arguments", f"The file holds no {what} of at most {TOKEN_MAX} characters.")
    return token


def _listing(credential) -> dict:
    try:
        return auth.request(credential.origin, "GET", ACTIONS_PATH, token=credential.token)
    except transport.RequestFailure as exc:
        if exc.code != "api_not_found":
            raise
        # A Sunport from before the rename lists them at the old path.
        return auth.request(credential.origin, "GET", old_names.CLEM_ACTIONS_PATH, token=credential.token)


def _alerts(args, credential) -> dict:
    if not args.alert:
        return auth.request(credential.origin, "GET", ALERTS_PATH, token=credential.token)
    if not args.state:
        raise CliError("invalid_arguments", f"Say on or off: oo clem alerts {args.alert} off")
    return auth.request(credential.origin, "PUT", f"{ALERTS_PATH}/{quote(args.alert, safe='')}", token=credential.token,
                        body={"enabled": args.state == "on"})


def _decide(args, credential) -> dict:
    """Approve or refuse a change by the hash oo clem waiting lists it with, as its card sends it."""
    if not ACTION_ID.fullmatch(args.action_id):
        raise CliError("invalid_arguments", "A change's ID looks like p-…; oo clem waiting lists them.")
    actions = _listing(credential).get("actions")
    found = next((action for action in actions if isinstance(action, dict) and action.get("id") == args.action_id), None) \
        if isinstance(actions, list) else None
    if not found or not isinstance(found.get("payloadHash"), str):
        raise CliError("clem_action_not_found", "No change Clem asked for has this ID; oo clem waiting lists them.")
    decision = "allow" if args.clem_command == "approve" else "deny"
    choice = duration_choice(args)
    if "durationSeconds" in choice and not found.get("vmAccessDuration"):
        raise CliError("invalid_decision", "Choose a duration on a VM access card from oo clem waiting.")
    if "untilRevoked" in choice and not (found.get("vmAccessDuration") or found.get("untilRevokedChoice")):
        raise CliError("until_revoked_not_offered",
                       "Only an administrator's card for an agent's VM access can give it no end; this change doesn't offer it.")
    path = f"{ACTIONS_PATH}/{quote(args.action_id, safe='')}/decision"
    try:
        return auth.request(credential.origin, "POST", path, token=credential.token,
                            body={"decision": decision, "payloadHash": found["payloadHash"],
                                  **choice})
    except transport.RequestFailure as exc:
        body = exc.details.get("body")
        if exc.code != "api_not_found" or isinstance(body, dict) and body.get("error") == "clem_action_not_found":
            raise
        # A Sunport from before this update offers no such choice, so nothing is asked again without it.
        if choice:
            raise
    # A Sunport from before this update decides Clem's changes as pending requests (oo approvals decide).
    return auth.request(credential.origin, "POST", f"/api/v1/pending/{quote(args.action_id, safe='')}/decision",
                        token=credential.token, body={"decision": decision, "payload_hash": found["payloadHash"]})


def _bot_job(args) -> tuple[str, dict, tuple[str, ...]]:
    """The job of Clem's own channels a bots command runs, its inputs, and the secrets they carry."""
    command = args.bots_command
    if command == "list":
        return "hosts.channel-tokens", {}, ()
    if command in ("approve", "remove"):
        person = getattr(args, "person", None)
        return "hosts.channel-allow", {"channel": args.channel, "sender": args.sender.strip(),
                                       "action": "add" if command == "approve" else "remove",
                                       **({"person": person.strip()} if person else {})}, ()
    if command == "groups":
        return "hosts.channel-allow", {"channel": args.channel, "action": "groups", "groups": args.groups}, ()
    if command == "access":
        return "hosts.channel-allow", {"channel": args.channel, "action": "access", "mode": args.mode}, ()
    if command == "trust":
        return "hosts.channel-allow", {"channel": args.channel, "action": "trust" if args.trust == "on" else "untrust",
                                       "group": args.trusted_group.strip()}, ()
    if command == "disconnect":
        return "hosts.channel-disconnect", {"channel": args.channel, "confirm": True}, ()
    server = getattr(args, "server", None)
    relay, rooms = getattr(args, "relay", None), getattr(args, "rooms", None) or []
    if command == "connect" and CHAT_APPS[args.channel]["botTokenMade"]:
        # A Buzz bot: the Sunport makes its key, so no token; its community and rooms instead.
        if args.token_path or args.app_token or server or not relay or not rooms:
            raise CliError("invalid_arguments", f"A {CHAT_APPS[args.channel]['label']} bot takes its community with "
                           "--relay and a --room for each room it answers in, and no token or --server.")
        return "hosts.channel-connect", {"channel": args.channel, "server": relay.strip(),
                                         "rooms": [room.strip() for room in rooms]}, ()
    if relay or rooms:
        raise CliError("invalid_arguments", "--relay and --room are a Buzz bot's.")
    if command == "connect" and CHAT_APPS[args.channel]["botToken"] is None:
        # A line OpenOrange holds (iMessage): connecting only turns it on.
        if args.token_path or args.app_token or server:
            raise CliError("invalid_arguments", f"{CHAT_APPS[args.channel]['label']} takes no token or server.")
        return "hosts.channel-connect", {"channel": args.channel}, ()
    if not args.token_path:
        raise CliError("invalid_arguments", "Give the file that holds the bot's token, or - for stdin.")
    if bool(CHAT_APPS[args.channel]["appToken"]) != bool(args.app_token) or (command == "connect" and (args.channel == "mattermost") != bool(server)):
        raise CliError("invalid_arguments", "Slack and LINE take --app-token, Mattermost --server to connect, and Telegram neither.")
    if args.app_token == "-" and args.token_path == "-":
        raise CliError("invalid_arguments", "Only one of the tokens can come from stdin.")
    tokens = {"token": _token(args.token_path, "bot token")}
    if args.app_token:
        tokens["appToken"] = _token(args.app_token, "channel secret" if args.channel == "line" else "app-level token")
    if command == "token":
        return "hosts.channel-token", {"channel": args.channel, **tokens, **({"newBot": True} if args.new_bot else {})}, \
            tuple(tokens.values())
    params = {"channel": args.channel, **tokens, **({"server": server.strip()} if server else {})}
    return "hosts.channel-connect", params, tuple(tokens.values())


def run(args, credential) -> int:
    if args.clem_command == "bots" and args.bots_command == "link":
        print(dumps(auth.request(credential.origin, "POST", f"/api/v1/agents/{CLEM_ID}/channel-links", token=credential.token,
                                 body={"channel": args.channel})))
        return 0
    if args.clem_command == "bots":
        capability, params, secrets = _bot_job(args)
        submitted = jobs.submit(credential, capability, params, sensitive=secrets)
        return jobs.wait(credential, submitted["job"]["id"], args.timeout, args.interval,
                         token_file=getattr(args, "token_file", None), conversation_bound=submitted.get("conversationBound"))
    if args.clem_command == "alerts":
        result = _alerts(args, credential)
    elif args.clem_command == "notes":
        result = auth.request(credential.origin, "GET", NOTES_PATH, token=credential.token)
    else:
        result = _decide(args, credential) if args.clem_command in ("approve", "decline") else _listing(credential)
    print(dumps(result))
    return 0
