"""An agent's messenger channels: connecting its bot, who may message it, and pairing requests.

Each command queues the public job the agent's Channels tab queues
(agents.channel-add, agents.channel-allow, agents.channel-identity-resolve,
agents.pairing-list, agents.pairing-approve, agents.pairing-revoke), follows it to its end and prints
its result; pairing waiting, let-in and ignore read and decide the requests the
Sunport kept 24 hours before access requests (oo people requests) (GET /api/v1/pairing-requests, POST
/api/v1/pairing-requests/:id/decision), as Settings › Approvals does; open admits everyone on a Mattermost server; groups is agents.channel-allow's Groups switch, and trust its
trusted groups. remove releases the agent's bot so another agent can take it (agents.channel-remove), which no page
queues yet. link makes a one-time link instead (POST
/api/v1/agents/:id/channel-links), whose page takes the bot's tokens and
connects it as you, or with --for as you for someone else; an agent runs it
on itself for the person it is talking with, and --ask asks for an approval
when that person may not connect it. Connecting a bot needs agents.update
on the agent; deciding who may message it, and where, needs agents.access. None of them takes Clem: its own bots are managed in
the Channels tab of Clem's agent page and with oo clem bots (link for a field in chat), so the API
refuses Clem in every one of these jobs (409 clem_agent) and says where.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from urllib.parse import quote

from . import agents, auth, billing, confirm, jobs, slack_app, transport
from .buzz_keys import BUZZ_DESKTOP_STEPS
from .chat_apps import AGENT_CHAT_APP_IDS, CHAT_APPS
from .display import dumps
from .errors import CliError

CHANNELS = AGENT_CHAT_APP_IDS
# An OpenClaw pairing code, as the dashboard reads it: eight of these letters and digits, in capitals.
PAIRING_CODE = re.compile(r"[A-HJ-NP-Z2-9]{8}")
# A request the Sunport keeps (GET /api/v1/pairing-requests).
UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
# How often, and how long, connect asks for your code while iMessage turns on: the agent takes iMessage once its job's
# report reaches the Sunport.
CODE_RETRY_SECONDS = 4
CODE_WAIT_SECONDS = 180


def outcome(agent: str, result: dict) -> str:
    """The job's result as JSON: these jobs answer with data."""
    return json.dumps(result)


def opening_question(args) -> str:
    """What open asks before it runs: either way it changes who may reach the agent."""
    where = "by direct message" if args.scope == "dms" else "in its groups"
    if args.open == "on":
        return f"Let anyone on {args.channel} reach {args.agent} {where}? Tool access still follows the sender's level and the group's trust settings."
    return f"Stop letting anyone on {args.channel} reach {args.agent} {where}?"


def add_parsers(commands, connection, wait_options) -> None:
    channels = commands.add_parser("channels", parents=[connection], help="connect an agent's messenger bot, and who may message it",
                                   description=(
        "Connect an agent's bot on Telegram, Mattermost, Slack, Discord, LINE or Buzz, or turn on its iMessage number, "
        "which takes no token, and decide who may message it there, as the agent's "
        "Channels tab does. add gives the agent its bot: oo reads the bot's token from a file, or stdin for -, "
        "never from its arguments; a Slack bot also needs its app-level token (xapp-) with --app-token, and a LINE bot "
        "its channel secret the same way, beside its channel access token. A Buzz bot takes its community with --relay "
        "and the rooms it answers in with --room, and no token: the Sunport makes the bot's key, or keeps the one it made "
        "(a file with a key of your own, nsec1…, connects that one instead); the result names the bot's public key, which "
        "a room's owner gives the Bot role in Buzz. A community hosted by Buzz refuses the bot "
        f"(relay_requires_federated_identity). {BUZZ_DESKTOP_STEPS} slack-app "
        "prints the link that opens Slack's Create dialog with the agent's Slack app filled in, named after the agent, as "
        "Create the Slack app on its page does, and connects nothing. link makes you a one-time link to paste the bot's "
        "tokens in instead, on your phone or wherever you made the bot, which connects it as you once you press Connect; "
        "Clem sends you one privately when you ask it to, so the tokens never go through a chat. --groups also turns the "
        "Groups switch below on once it is connected. link --for PERSON makes one for someone else here (sign-in email "
        "or person ID), carrying your access, and Clem sends it to them privately. An agent runs link on itself when "
        "someone asks it to connect it: the person its turn names gets their own link privately, or as a field in its "
        "web chat, when they may connect it; the link never comes back to the agent. Otherwise it answers who may "
        "(state ask, who_can), and --ask asks the agent's owner, or --person, to approve: their yes sends the person a "
        "link that carries the approver's access. remove releases an OpenClaw or Hermes agent's bot there, so another "
        "agent can take the same bot with add: the agent stops answering on it (on Mattermost its model companions' own "
        "bots go too), its token is deleted on the Sunport but never revoked, and adding it to the first agent again "
        "moves it back. oo asks first. allow and revoke add people to the channel's "
        "allowlist and take them off, by their user ID on that messenger; allowing someone "
        "also turns the channel's direct messages to the allowlist. Every account an agent lets in is someone's here "
        "who can chat with it: allow takes an account linked to a person with a sign-in, who is given chat with the "
        "agent if they can't yet and you may give it (else chat_grant_denied). allow --person PERSON_ID links that one "
        "account to its person first, as oo people chats link does (it takes full identity authority, as linking "
        "does). An account that is nobody's is refused (person_required): name its person, or invite them with oo "
        "people chat-access, which gives them a sign-in and chat with the agent, and the sync lets their account in; "
        "a person with no sign-in is refused too (login_required) until they have chat access. revoke --owner takes one person off the command "
        "owners of an OpenClaw agent's own gateway instead, as oo agents pairing list reports them, and leaves the "
        "allowlist as it is; allow --owner makes one person a command owner there (OpenClaw's owner-only commands, "
        "such as /config), on a chat app the agent is connected to. Only the agent's owner, a co-owner or an "
        "administrator adds one (owner_required), with their login or an unrestricted key of theirs "
        "(full_identity_required), never an agent with its own key (person_required). Adding one "
        "leaves the allowlist as it is and survives agent updates. Linking their account to an owner-level person "
        "(--person) is the usual way to give someone owner authority. groups on lets the people who may message an OpenClaw agent there reach it in the groups and "
        "channels its bot is in too, when they mention it. off keeps it to private messages. "
        "open lets anyone on an OpenClaw agent's Mattermost server message it (dms) or reach it in the groups "
        "and channels its bot is in when they mention it (groups), on an agent on its own VM. This opens messages, not "
        "tool permissions, which still follow the sender's level and the group's trust settings. off closes it again: "
        "direct messages to the people on its allowlist, groups to the "
        "Groups switch's people. Adding or removing people leaves it open. "
        "thread-mentions on requires an @mention in replies under the OpenClaw VM agent's own Mattermost posts. "
        "off lets those replies reach the bot without a mention. "
        "every-message on lets an OpenClaw VM agent answer every message in one Mattermost channel, by the channel's ID "
        "(its View Info shows it), or in one LINE group, by the group's ID (ask the agent for it there), with no "
        "@mention, as a channel for one person with the agent wants, while its Groups switch is on; off answers only "
        "mentions there again. Every other channel or group answers mentions. "
        "trust on lets everyone in one group of an OpenClaw agent on its own VM, or of a Hermes agent, make the agent act with "
        "full access there, as the administrator who trusted it, whoever writes; only an administrator turns it on, "
        "and oo asks first; off takes it back, on the next turn. GROUP is the group's ID on that messenger: a Telegram "
        "group's chat ID, or a Slack, Mattermost or Discord channel's ID. resolve finds a person's account on that "
        "messenger by their email: the one they linked to "
        "OpenOrange (Settings › Profile › Connect, or People), or on Mattermost the Sunport's own Mattermost account; with "
        "none, it fails with chat_account_not_connected and says what to do next. mattermost makes the agent's bot on "
        "the Sunport's Mattermost. The bot joins the team used for people's accounts and each --channel CHANNEL you name. "
        "For private channels, have a Sunport administrator run this command or ask a member to add the bot in Mattermost. "
        "OpenClaw starts with Groups on and keeps your earlier choice. Running it again keeps a working token and existing "
        "memberships. Use --for without --channel to make a bot for another agent on the same OpenClaw gateway. "
        "That bot gets a new token each time. Neither command prints the token.\n\n"
        "Each command runs its job, follows it to its end and prints its result as JSON; --json prints the finished job "
        "instead; link prints the link as JSON. Exit 0 done, 1 refused or failed, 124 timed out while the job continues: "
        "follow it with oo jobs wait JOB_ID. add, remove, link and mattermost need agents.update on the agent, the others "
        "agents.access, as link --groups does too; all need jobs.create. None of "
        "them takes Clem, whose own bots are oo clem bots and the Channels tab of its agent page: each refuses Clem "
        "(clem_agent) and says where."), epilog=(
        "examples:\n"
        "  oo agents channels add nova telegram bot-token.txt\n"
        "  oo agents channels slack-app nova\n"
        "  oo agents channels add nova slack bot-token.txt --app-token app-token.txt\n"
        "  oo agents channels add nova line access-token.txt --app-token channel-secret.txt\n"
        "  oo agents channels add nova buzz --relay https://buzz.example.com "
        "--room 0a1b0a1b-0a1b-4a1b-8a1b-0a1b0a1b0a1b\n"
        "  oo agents channels link nova slack --groups\n"
        "  oo agents channels link nova telegram --for mia@example.com\n"
        "  oo agents channels link nova telegram --ask\n"
        "  oo agents channels allow nova telegram 123456789\n"
        "  oo agents channels groups nova slack on\n"
        "  oo agents channels thread-mentions AGENT mattermost on\n"
        "  oo agents channels every-message nova mattermost 4xp9fgkwwfdbmx3rqkzbjh8a1e on\n"
        "  oo agents channels open nova mattermost dms on\n"
        "  oo agents channels trust nova telegram -1001234567890 on\n"
        "  oo agents channels trust-bot nova slack U0123ABCD on\n"
        "  oo agents channels resolve nova telegram sam@example.com\n"
        "  oo agents channels mattermost nova --channel launch\n"
        "  oo agents channels revoke nova telegram 123456789\n"
        "  oo agents channels revoke nova telegram 123456789 --owner\n"
        "  oo agents channels allow nova telegram 123456789 --owner\n"
        "  oo agents channels remove nova telegram"))
    channel_commands = channels.add_subparsers(dest="channels_command")
    adding = channel_commands.add_parser("add", parents=[connection], help="give an agent its bot on a messenger")
    removing = channel_commands.add_parser("remove", parents=[connection],
                                           help="release an agent's bot on a messenger, so another agent can take it")
    allowing = channel_commands.add_parser("allow", parents=[connection], help="let people message an agent on a messenger")
    revoking = channel_commands.add_parser("revoke", parents=[connection], help="take people off an agent's allowlist on a messenger")
    grouping = channel_commands.add_parser("groups", parents=[connection],
                                           help="let an agent's people reach it in groups too, or not")
    bot_threads = channel_commands.add_parser(
        "thread-mentions", parents=[connection],
        help="control whether replies under the bot's own Mattermost posts need an @mention")
    bot_threads.add_argument("agent", help="the OpenClaw VM agent's ID, from oo agents list")
    bot_threads.add_argument("channel", choices=("mattermost",), metavar="CHANNEL", help="mattermost")
    bot_threads.add_argument("mentions", choices=("on", "off"),
                             help="on requires an @mention in those replies. off allows unmentioned replies.")
    every_message = channel_commands.add_parser(
        "every-message", parents=[connection],
        help="let an agent answer every message in one Mattermost channel or LINE group, with no @mention, or only "
             "mentions again")
    every_message.add_argument("agent", help="the OpenClaw VM agent's ID, from oo agents list")
    every_message.add_argument("channel", choices=("mattermost", "line"), metavar="CHANNEL", help="mattermost or line")
    every_message.add_argument("channel_id", metavar="CHANNEL_ID",
                               help="the Mattermost channel's ID, 26 letters and digits, from its View Info, or the LINE "
                                    "group's, C or R and 32 characters, which the agent tells you when asked there")
    every_message.add_argument("every", choices=("on", "off"),
                               help="on answers every message there. off answers only mentions there again.")
    opening = channel_commands.add_parser("open", parents=[connection],
                                          help="let anyone on a Mattermost server reach an agent, or not")
    trusting = channel_commands.add_parser("trust", parents=[connection],
                                           help="let everyone in one group make an agent act with full access, or not")
    trusting_bot = channel_commands.add_parser(
        "trust-bot", parents=[connection],
        help="let an OpenClaw VM agent read another agent's Slack bot in its channels, or not")
    resolving = channel_commands.add_parser("resolve", parents=[connection],
                                            help="find a person's account on a messenger by their email")
    linking = channel_commands.add_parser("link", parents=[connection],
                                          help="a one-time link to paste an agent's bot tokens in, which connects it")
    provisioning = channel_commands.add_parser("mattermost", parents=[connection],
                                               help="make an agent its bot on the Sunport's own Mattermost")
    provisioning.add_argument("agent", help="the agent's ID, from oo agents list")
    target = provisioning.add_mutually_exclusive_group()
    target.add_argument("--for", dest="vm_agent", metavar="GATEWAY_AGENT",
                        help="another agent on this agent's OpenClaw gateway, by the id its config gives it")
    target.add_argument("--channel", dest="channels", action="append", metavar="CHANNEL",
                        help="a channel the agent's own bot joins, by name. Repeat for each channel. Omit with --for")
    provisioning.add_argument("--username", help="the bot's Mattermost username; --for's id, or the agent's, by default")
    provisioning.add_argument("--name", dest="display_name", metavar="NAME", help="the bot's display name")
    for command in (adding, removing, allowing, revoking, grouping, opening, trusting, resolving, linking):
        command.add_argument("agent", help="the agent's ID, from oo agents list")
        command.add_argument("channel", choices=CHANNELS, metavar="CHANNEL", help=", ".join(CHANNELS))
    adding.add_argument("token", metavar="TOKEN_FILE", nargs="?",
                        help="a file with the bot's token, or - for stdin; none for iMessage, whose number OpenOrange "
                             "holds, and none for Buzz, where the Sunport makes the bot's key unless you bring one")
    adding.add_argument("--app-token", metavar="FILE", help="a file with the second secret: Slack's app-level token (xapp-), LINE's channel secret")
    adding.add_argument("--relay", metavar="ADDRESS",
                        help="Buzz: the community's address, as the Buzz app shows it, an invite link, or its relay's")
    adding.add_argument("--room", dest="rooms", action="append", metavar="ROOM",
                        help="Buzz: a room the bot answers in, by its UUID or a link to it; once for each room")
    confirm.risky(removing, lambda args: f"Release {args.agent}'s {args.channel} bot, so another agent can take it? "
                                         f"{args.agent} stops answering there until a bot is connected to it again.")
    linking.add_argument("--groups", action="store_true",
                         help="also turn the Groups switch on once it is connected (an OpenClaw agent's)")
    linking.add_argument("--for", dest="for_person", metavar="PERSON",
                         help="make the link for someone else here, by sign-in email or person ID: it carries your access")
    linking.add_argument("--ask", action="store_true",
                         help="when the person may not connect the agent, ask its owner (or --person) to approve it")
    linking.add_argument("--person", metavar="PERSON", help="with --ask, whom to ask, by sign-in email or person ID")
    making = channel_commands.add_parser("slack-app", parents=[connection], help="the link that creates an agent's Slack app")
    making.add_argument("agent", help="the agent's ID, from oo agents list")
    making.add_argument("--json", action="store_true", dest="json_output", help="print the link and the app's manifest")
    for command in (allowing, revoking):
        command.add_argument("subjects", nargs="+", metavar="USER_ID", help="a person's user ID on that messenger; repeat for more")
    revoking.add_argument("--owner", action="store_true",
                          help="take this one person off the command owners of the agent's own gateway instead")
    allowing.add_argument("--owner", action="store_true",
                          help="make this one person a command owner of the agent's own gateway instead, kept by updates")
    confirm.risky(allowing, lambda args: args.owner and (
        f"Make {', '.join(args.subjects)} a command owner of {args.agent} on {args.channel}? They can run its gateway's "
        "owner-only commands, such as /config, which change the agent for everyone."))
    confirm.risky(revoking, lambda args: f"Take {', '.join(args.subjects)} off the "
                                         f"{'command owners' if args.owner else 'allowlist'} of {args.agent} on {args.channel}?")
    grouping.add_argument("groups", choices=("on", "off"), help="on: groups and channels too, when mentioned; off: private "
                                                              "messages only")
    confirm.risky(grouping, lambda args: args.groups == "on" and (
        f"Let {args.agent} answer in the groups of {args.channel}? Everyone posting in this bot's groups, apps and "
        "webhooks included, is context for each person's turn there, which runs at that person's level. Turn Groups on "
        "only where posting is limited to people you'd trust with that."))
    opening.add_argument("scope", choices=("dms", "groups"), help="dms: its direct messages; groups: the groups and "
                                                                 "channels its bot is in, when mentioned")
    opening.add_argument("open", choices=("on", "off"), help="on: anyone on the server; off: closed again")
    confirm.risky(opening, opening_question)
    trusting.add_argument("trusted_group", metavar="GROUP", help="the group's ID on that messenger")
    trusting.add_argument("trust", choices=("on", "off"), help="on: everyone there gets the agent with full access; off: "
                                                             "the group gets the read-only tools again")
    confirm.risky(trusting, lambda args: args.trust == "on" and (
        f"Trust the group {args.trusted_group} of {args.agent} on {args.channel}? Everyone in this group, and any app or "
        "webhook posting there, can make the agent act with full access, as you. Trust only a group where posting is "
        "limited to people you'd trust with that."))
    trusting_bot.add_argument("agent", help="the agent's ID, from oo agents list")
    trusting_bot.add_argument("channel", choices=("slack",), metavar="CHANNEL", help="slack")
    trusting_bot.add_argument("bot", metavar="BOT_USER_ID", help="the other agent's bot by its Slack user ID (U…)")
    trusting_bot.add_argument("trust", choices=("on", "off"), help="on: its own posts in the agent's channels reach it; "
                                                                 "off: they are refused again")
    confirm.risky(trusting_bot, lambda args: args.trust == "on" and (
        f"Let the bot {args.bot} reach {args.agent} on slack? That bot's own posts in the channels and threads this bot "
        "is in reach the agent, which answers them only reading its files and searching the web, with no owner "
        "commands. Trust only a bot whose posts you'd let start its work."))
    resolving.add_argument("email", help="the person's email: their sign-in or contact email in OpenOrange")
    numbering = channel_commands.add_parser("number", parents=[connection], help="an agent's own iMessage number",
                                            description=(
        "An agent's dedicated iMessage number, as its Channels tab shows it: a phone number of its own that "
        "people text to reach it. show prints today's offer (the monthly price in US dollars, and whether one can be "
        "bought now, with unavailable saying why not), the agent's number and whether the agent takes iMessage, as "
        "JSON. get buys one at today's price, which oo shows and asks you to accept first (--price USD accepts a "
        "price you saw, and is refused if it changed): OpenOrange buys it, binds it to the agent and turns "
        "iMessage on for it; show follows it from buying to ready. It is charged that price a month at a "
        "time, the first month when it is ready, until it is released. release releases it at the end of the month it was charged for: it keeps "
        "working, and is charged, until then; keep takes that back before it starts. show needs billing.read; get, "
        "release and keep need billing.write and are an administrator's own: an agent's key can't use them."),
                                            epilog=(
        "examples:\n"
        "  oo agents channels number show nova imessage\n"
        "  oo agents channels number get nova imessage\n"
        "  oo agents channels number get nova imessage --price 98.00 --yes\n"
        "  oo agents channels number release nova imessage\n"
        "  oo agents channels number keep nova imessage"))
    number_commands = numbering.add_subparsers(dest="number_command")
    for name, help_text in (("show", "today's price, and the agent's number"), ("get", "buy the agent its own number"),
                            ("release", "release it at the end of its paid month"), ("keep", "take a release back")):
        number_command = number_commands.add_parser(name, parents=[connection], help=help_text)
        number_command.add_argument("agent", help="the agent's ID, from oo agents list")
        number_command.add_argument("channel", choices=("imessage",), metavar="CHANNEL", help="imessage")
        if name == "get":
            number_command.add_argument("--price", metavar="USD", help="the monthly price in USD you accept, as show gives it")
            # The question names today's price, which run() reads first.
            confirm.risky(number_command, None)
        if name == "release":
            confirm.risky(number_command, lambda args: f"Release {args.agent}'s iMessage number? It stays until the end of "
                                                       "the month already paid for, then it's gone for good and its "
                                                       "charge stops.")

    texting = commands.add_parser("imessage", parents=[connection], help="turn on an agent's iMessage and link your number",
                                  description=(
        "An agent's iMessage, as the iMessage card on its Channels page does. connect turns it on (Clem's too) and, "
        "once it is on, prints your code and the number to text it to: line.address, with sms_url opening Messages "
        "with the code typed. Texting it from your iPhone, or an Android phone over RCS, links your number to you and "
        "sends it to the agent. link prints your code for an agent that is already on, as Link my number does. An "
        "Android phone's SMS reaches no one: anyone can write any sender on an SMS. A linked number reaches the "
        "agents you can use; on Clem, an administrator's own code lets their number in at once, and anyone else's "
        "waits for an administrator's Approve on Clem's card (oo clem bots approve CHANNEL SENDER). On the shared "
        "line (line.shared), a text that starts with another agent's @name reaches that agent. connect needs "
        "agents.update on the agent, or for Clem an administrator; both need your own login, not a key limited in "
        "what it may do (full_identity_required), and call POST /api/v1/profile/chat-link-code. group-code prints a "
        "code for an agent without a number of its own, as Add to a group chat on its card does: add the shared number "
        "(line.address) to a group chat from your phone and text the code there, and the group waits for an "
        "administrator's approval (oo agents channels imessage-groups), then the agent answers there when someone "
        "names it. Its Groups switch must be on (imessage_groups_off); an agent with its own number takes its "
        "number's groups with no code (imessage_own_number). Only an administrator gets one, signed in as "
        "themselves; it calls POST /api/v1/agents/AGENT/imessage/group-code."),
                                  epilog="examples:\n  oo agents imessage connect nova\n  oo agents imessage connect clem\n"
                                         "  oo agents imessage link nova\n  oo agents imessage group-code atlas")
    texting_commands = texting.add_subparsers(dest="imessage_command")
    for name, help_text in (("connect", "turn iMessage on, then print your code and the number"),
                            ("link", "print your code and the number for an agent that takes iMessage"),
                            ("group-code", "print a code that adds the agent to a group chat on the shared number")):
        command = texting_commands.add_parser(name, parents=[connection], help=help_text)
        command.add_argument("agent", help="the agent's ID, from oo agents list; clem for Clem")
        if name == "connect":
            wait_options(command)

    wechat = commands.add_parser("wechat", parents=[connection], help="your own WeChat on an agent: where it points, moving it, ending it",
                                 description=(
        "Your own WeChat, as the WeChat card on an agent's Channels page shows it. You connect it there, by scanning a "
        "code in WeChat: that needs a QR code on a screen, so oo has no connect. WeChat allows it for accounts "
        "registered in mainland China and Hong Kong. Your WeChat bot follows your own conversation with each "
        "agent you talk to there. In the bot chat, /agents lists the agents you can reach, /use NAME switches "
        "to that agent's conversation, and @NAME followed by your message switches and sends it. Earlier "
        "conversations still send replies. /new and /stop act on the current agent. status prints the current "
        "recipient in connection (agent_id, here, state connected or stale) and a login under way. use switches "
        "the recipient and continues your conversation with that agent. It needs your own login "
        "(full_identity_required). disconnect ends the connection. Each needs agents.chat on the agent and calls "
        "/api/v1/agents/AGENT/wechat (GET, PUT, DELETE)."),
                                 epilog="examples:\n  oo agents wechat status nova\n  oo agents wechat use atlas\n"
                                        "  oo agents wechat disconnect nova")
    wechat_commands = wechat.add_subparsers(dest="wechat_command")
    for name, help_text in (("status", "print your WeChat connection, as this agent's page shows it"),
                            ("use", "switch to this agent and continue your conversation"),
                            ("disconnect", "end your WeChat connection")):
        wechat_commands.add_parser(name, parents=[connection], help=help_text).add_argument(
            "agent", help="the agent's ID, from oo agents list")

    teams = commands.add_parser("microsoft-teams", parents=[connection], help="an agent on Microsoft Teams, and linking your own account",
                                description=(
        "An agent's bot on Microsoft Teams, as the Microsoft Teams card on its Channels page shows it. Your company "
        "registers the bot with Microsoft, one for each agent; Clem has none. status prints it: bot (app_id, tenant_id), sign_in, registration "
        "(what goes into Microsoft: issuer, subject and audience for the app's federated credential, and the Azure "
        "Bot's messaging_endpoint; null on a Sunport without a public https address) and linked, whether your own "
        "Microsoft account is. There is no client secret. connect saves the bot's two IDs and signs in to Microsoft as "
        "it: sign_in.ok false means it is saved but Microsoft didn't accept the sign-in yet, with its code in "
        "sign_in.problem. A new federated credential can take a few minutes, so run it again to check. app saves the "
        "app package a Teams administrator uploads. Then each person writes anything to the bot in Teams, and it answers "
        "with a page in OpenOrange where they press Link my Microsoft account. link does the same here: it prints a "
        "one-time message, good for 10 minutes, and a url that opens Teams with it typed in, to send from your own "
        "Microsoft account. That links you for every agent in that Microsoft organization, and unlink ends it for all "
        "of them. What you write to the bot is your own chat with the agent, with what you may do in it, and what the "
        "agent writes there reaches you in Teams. In Teams, /new starts a new conversation, /stop stops the agent and "
        "/help lists these. It takes text, pictures and files, in direct messages only. disconnect takes the agent off "
        "Teams for everyone. connect and disconnect need "
        "agents.update on the agent, the rest agents.chat; link and unlink need your own login, not a key limited in "
        "what it may do (full_identity_required). They call /api/v1/agents/AGENT/microsoft-teams (GET, PUT, DELETE), "
        "its /app (GET) and its /link (POST, DELETE)."),
                                epilog="examples:\n  oo agents microsoft-teams status nova\n"
                                       "  oo agents microsoft-teams connect nova --app-id APP_ID --tenant-id TENANT_ID\n"
                                       "  oo agents microsoft-teams app nova --output nova-teams.zip\n"
                                       "  oo agents microsoft-teams link nova\n  oo agents microsoft-teams unlink nova\n"
                                       "  oo agents microsoft-teams disconnect nova")
    teams_commands = teams.add_subparsers(dest="teams_command")
    for name, help_text in (("status", "print the agent's bot, what Microsoft's registration takes, and whether you're linked"),
                            ("connect", "connect the bot you registered with Microsoft, or check its sign-in again"),
                            ("app", "save the Teams app package to upload in the Teams admin center"),
                            ("link", "print the message that links your own Microsoft account"),
                            ("unlink", "end your Microsoft account's link, for every agent in that organization"),
                            ("disconnect", "take the agent off Microsoft Teams")):
        command = teams_commands.add_parser(name, parents=[connection], help=help_text)
        command.add_argument("agent", help="the agent's ID, from oo agents list")
        if name == "connect":
            command.add_argument("--app-id", required=True, metavar="ID", help="the app's Application (client) ID in Microsoft Entra")
            command.add_argument("--tenant-id", required=True, metavar="ID", help="its Directory (tenant) ID")
        if name == "app":
            command.add_argument("--output", required=True, metavar="FILE", help="write the zip to this file")
            command.add_argument("--overwrite", action="store_true", help="replace an existing --output file")

    grouping_imessage = channel_commands.add_parser(
        "imessage-groups", parents=[connection], help="the iMessage group chats an agent's own number is in, and deciding on them",
        description=(
            "Anyone with an agent's own iMessage number can add it to a group chat, so a group's conversation reaches the "
            "agent only once an administrator approved that group, while its iMessage Groups switch is on (oo agents "
            "channels groups AGENT imessage on). list prints the agent's groups as JSON: those pending, with their name, "
            "when they were first and last seen and how many messages came meanwhile (none of which is kept), then those "
            "approved and declined, with who decided and when. approve lets that group's conversation reach the agent: "
            "the people who may message it can make it act there when they name it. decline drops the group's messages "
            "from then on. Each takes the group chat's ID (chat_…) as list shows it. Reading takes agents.access; "
            "approving is an administrator's own, confirmed first."),
        epilog=(
            "examples:\n"
            "  oo agents channels imessage-groups list nova\n"
            "  oo agents channels imessage-groups approve nova chat_0f2b1c3d-4e5f-6a7b-8c9d-0e1f2a3b4c5d\n"
            "  oo agents channels imessage-groups decline nova chat_0f2b1c3d-4e5f-6a7b-8c9d-0e1f2a3b4c5d"))
    group_commands = grouping_imessage.add_subparsers(dest="imessage_groups_command")
    group_list = group_commands.add_parser("list", parents=[connection], help="the agent's group chats, pending and decided")
    group_list.add_argument("agent", help="the agent's ID, from oo agents list")
    for name, help_text in (("approve", "let one group's conversation reach the agent"),
                            ("decline", "drop one group's messages from now on")):
        decision = group_commands.add_parser(name, parents=[connection], help=help_text)
        decision.add_argument("agent", help="the agent's ID, from oo agents list")
        decision.add_argument("chat", metavar="CHAT_ID", help="the group chat's ID, as list shows it")
        decision.add_argument("--json", action="store_true", dest="json_output", help="print the finished job's JSON")
        wait_options(decision)
        if name == "approve":
            confirm.risky(decision, lambda args: (
                f"Let the iMessage group {args.chat} reach {args.agent}? Everyone in this group is context for each turn "
                "there, and the people who may message the agent can make it act there when they name it. Approve only a "
                "group where posting is limited to people you'd trust with that."))

    pairing = commands.add_parser("pairing", parents=[connection], help="requests to message an agent, and approving them",
                                  description=(
        "Someone who messages an agent's bot before they are allowed gets a pairing code, and their request waits. list "
        "asks the agent's runtime for the requests waiting on one channel and prints them as JSON, with the people already "
        "approved and, for an OpenClaw agent on its own VM, its command owners (command_owners). approve lets the person "
        "with that code message the agent, as Approve on the agent's page does. Every account an agent lets in is "
        "someone's here who can chat with it: the request's account must be linked to a person with a sign-in, who is "
        "given chat with the agent if they can't yet and you may give it (else chat_grant_denied). Its --person "
        "PERSON_ID, with --sender naming the account, says whose account it is: the account is linked to them first, as "
        "oo people chats link does; it takes full identity authority, and an account someone else holds stops it "
        "(identity_conflict). An account that is nobody's is refused (person_required): name its person, or invite "
        "them with oo people chat-access, which gives them a sign-in and chat with the agent, and the sync lets their "
        "account in. A code the agent's last read of its requests doesn't have yet needs --sender (sender_required). "
        "revoke takes one approved person back off, by their ID as list "
        "shows it in approved, as Remove beside them on the agent's page does: they need a new approval to message the "
        "agent again, and its allowlist stays as it is; oo asks first. Its result's status is revoked, or not_approved "
        "when the runtime had no such approval.\n\n"
        "Each runs its job, follows it to its end and prints its result; --json prints the finished job instead. Exit 0 "
        "done, 1 refused or failed, 124 timed out while the job continues. Each needs agents.access and jobs.create on "
        "the agent. Clem's requests wait on Clem's agent page and in oo clem bots list instead (clem_agent).\n\n"
        "OpenClaw keeps a request an hour. The agent's bot now also sends the person a link to ask for access, which "
        "an administrator decides with oo people requests. Before that, the Sunport kept its own record 24 hours from "
        "the first message; waiting, let-in and ignore decide the ones kept then, until their 24 hours end. waiting "
        "lists them on the agents whose "
        "allowlist you may change, one agent's with AGENT, as JSON: waiting ones first, then the ones decided. let-in "
        "puts the sender on the agent's allowlist, keeping its DM policy, so it works for the whole 24 hours with no "
        "code, under the same rule as approve, with --person PERSON_ID to say whose account it is; ignore lets nobody "
        "in, and a later let-in still can until the record expires. Both take the request's "
        "ID and need agents.access on the agent; let-in also "
        "jobs.create there, and prints the request with the job it queued."), epilog=(
        "examples:\n"
        "  oo agents pairing list nova telegram\n"
        "  oo agents pairing approve nova telegram ABCD2345\n"
        "  oo agents pairing approve nova telegram ABCD2345 --sender 138631913 --person "
        "6f1c2b3a-0000-4000-8000-000000000003\n"
        "  oo agents pairing revoke nova telegram 138631913\n"
        "  oo agents pairing waiting\n"
        "  oo agents pairing let-in 6f1c2b3a-0000-4000-8000-0000000000aa --person "
        "6f1c2b3a-0000-4000-8000-000000000003"))
    pairing_commands = pairing.add_subparsers(dest="pairing_command")
    listing = pairing_commands.add_parser("list", parents=[connection], help="the requests waiting on one channel")
    approving = pairing_commands.add_parser("approve", parents=[connection], help="approve a request by its code")
    unpairing = pairing_commands.add_parser("revoke", parents=[connection], help="take one approved person back off")
    for command in (listing, approving, unpairing):
        command.add_argument("agent", help="the agent's ID, from oo agents list")
        command.add_argument("channel", choices=CHANNELS, metavar="CHANNEL", help=", ".join(CHANNELS))
    approving.add_argument("code", help="the request's code, as oo agents pairing list shows it (a Hermes request's "
                                        "approvalTarget); never its id, which is the person's account ID for --sender")
    keeping = pairing_commands.add_parser("waiting", parents=[connection],
                                          help="the requests the Sunport kept 24 hours before access requests")
    keeping.add_argument("agent", nargs="?", help="only this agent's, by its ID from oo agents list")
    for name, help_text in (("let-in", "let the sender in: onto the agent's allowlist, with no code"),
                            ("ignore", "ignore the request: nobody is let in")):
        deciding = pairing_commands.add_parser(name, parents=[connection], help=help_text)
        deciding.add_argument("request_id", metavar="REQUEST_ID", help="the request's ID, from oo agents pairing waiting")
        if name == "let-in":
            deciding.add_argument("--person", metavar="PERSON_ID", help="whose account it is (oo people list): it is "
                                                                        "linked to them first")
    approving.add_argument("--sender", help="the person's account ID as oo agents pairing list shows it with the request "
                                            "(its id, or a Hermes request's providerUserId): if the request is gone but "
                                            "they are approved already, it is done")
    unpairing.add_argument("sender", metavar="USER_ID", help="the approved person's ID, as oo agents pairing list shows "
                                                             "it in approved")
    confirm.risky(unpairing, lambda args: f"Take {args.sender}'s approval to message {args.agent} on {args.channel} "
                                          "back? They need a new approval to message it again.")
    for command in (approving, allowing):
        command.add_argument("--person", metavar="PERSON_ID", help="whose account it is (oo people list): it is linked to "
                                                                    "them first, and they get chat with the agent")
    for command in (adding, removing, allowing, revoking, grouping, bot_threads, every_message, opening, trusting, trusting_bot, resolving, provisioning,
                    listing, approving, unpairing):
        command.add_argument("--json", action="store_true", dest="json_output", help="print the finished job's JSON")
        wait_options(command)


def number(args, credential) -> int:
    """oo agents channels number: the agent's dedicated iMessage number (GET, POST and DELETE
    /api/v1/agents/:id/imessage/number, POST …/keep)."""
    path = f"/api/v1/agents/{quote(args.agent, safe='')}/imessage/number"

    def request(method: str, suffix: str = "", body: dict | None = None) -> transport.Request:
        return transport.Request(method=method, path=path + suffix, json_value=body, base_url=credential.origin,
                                 token=credential.token)

    if args.number_command == "show":
        return billing.print_customer_view(request("GET"))
    if args.number_command == "release":
        return transport.run_request(request("DELETE"))
    if args.number_command == "keep":
        return transport.run_request(request("POST", "/keep"))
    offer = transport.decode_json(transport.run_buffered(request("GET"))).get("offer") or {}
    if not offer.get("available") or not offer.get("monthlyUsd"):
        raise CliError("imessage_numbers_unavailable",
                       f"A dedicated number can't be bought now ({offer.get('unavailable') or 'unavailable'}).")
    price = (args.price or offer["monthlyUsd"]).strip()
    args.risky_change = lambda _: (f"Buy {args.agent} a dedicated iMessage number at ${price} a month, "
                                   "charged now, then each month until you release it?")
    confirm.ask(args)
    # One id for this purchase: a resend finds the same order instead of buying again.
    return transport.run_request(request("POST", body={"acceptMonthlyUsd": price, "requestId": str(uuid.uuid4())}))


def imessage_code(credential, agent: str, wait_seconds: float = 0) -> dict:
    """Your code for the agent, as Link my number gives it; while its iMessage is still turning on, asked again for up to
    wait_seconds (it answers imessage_agent_not_found until then)."""
    until = time.monotonic() + wait_seconds
    while True:
        try:
            return auth.request(credential.origin, "POST", "/api/v1/profile/chat-link-code", token=credential.token,
                                body={"platform": "imessage", "agent_id": agent}, sensitive=credential.token)
        except transport.RequestFailure as exc:
            refusal = exc.details.get("body")
            waiting = isinstance(refusal, dict) and refusal.get("error") == "imessage_agent_not_found"
            if not waiting or time.monotonic() + CODE_RETRY_SECONDS > until:
                raise
        time.sleep(CODE_RETRY_SECONDS)


def imessage(args, credential) -> int:
    """oo agents imessage: connect turns the agent's iMessage on, as its card does (agents.channel-add, or Clem's
    hosts.channel-connect), then prints your code; link prints your code."""
    agent = args.agent.strip()
    if args.imessage_command == "link":
        print(dumps(imessage_code(credential, agent)))
        return 0
    if args.imessage_command == "group-code":
        print(dumps(auth.request(credential.origin, "POST", f"/api/v1/agents/{quote(agent, safe='')}/imessage/group-code",
                                 token=credential.token, body={}, sensitive=credential.token)))
        return 0
    try:
        submitted = jobs.submit(credential, "agents.channel-add", {"botId": agent, "channel": "imessage"})
    except transport.RequestFailure as exc:
        refusal = exc.details.get("body")
        if not (isinstance(refusal, dict) and refusal.get("error") == "clem_agent"):
            raise
        # Clem's chat apps are its own channel jobs, as on its page.
        submitted = jobs.submit(credential, "hosts.channel-connect", {"channel": "imessage"})
    followed = jobs.follow(credential, submitted["job"]["id"], args.timeout, args.interval,
                           token_file=getattr(args, "token_file", None), conversation_bound=submitted.get("conversationBound"))
    status = jobs.exit_status(followed)
    if status:
        return agents.refused(followed, status)
    code = imessage_code(credential, agent, CODE_WAIT_SECONDS)
    print(dumps({"job": {"id": followed["job"]["id"], "status": followed["job"].get("status")}, **code}))
    return 0


def run(args, credential) -> int:
    if args.resource_command == "imessage":
        return imessage(args, credential)
    if args.resource_command == "wechat":
        method = {"status": "GET", "use": "PUT", "disconnect": "DELETE"}[args.wechat_command]
        return transport.run_request(transport.Request(
            method=method, path=f"/api/v1/agents/{quote(args.agent.strip(), safe='')}/wechat", base_url=credential.origin,
            token=credential.token, json_value={} if method == "PUT" else None))
    if args.resource_command == "microsoft-teams":
        method, path = {"status": ("GET", ""), "connect": ("PUT", ""), "disconnect": ("DELETE", ""), "app": ("GET", "/app"),
                        "link": ("POST", "/link"), "unlink": ("DELETE", "/link")}[args.teams_command]
        options = {}
        if args.teams_command == "connect":
            # The Sunport waits up to 15 seconds for Microsoft's sign-in before it answers.
            options = {"json_value": {"app_id": args.app_id.strip(), "tenant_id": args.tenant_id.strip()}, "timeout_seconds": 30}
        elif args.teams_command == "link":
            options = {"json_value": {}}
        elif args.teams_command == "app":
            options = {"output_path": args.output, "overwrite": args.overwrite}
        return transport.run_request(transport.Request(
            method=method, path=f"/api/v1/agents/{quote(args.agent.strip(), safe='')}/microsoft-teams{path}",
            base_url=credential.origin, token=credential.token, **options))
    if getattr(args, "channels_command", None) == "number":
        return number(args, credential)
    if getattr(args, "channels_command", None) == "imessage-groups":
        if args.imessage_groups_command == "list":
            return transport.run_request(transport.Request(
                method="GET", path=f"/api/v1/agents/{quote(args.agent, safe='')}/imessage/groups", base_url=credential.origin,
                token=credential.token))
        return agents.follow_job(args, credential, "agents.channel-allow", {
            "botId": args.agent, "channel": "imessage", "action": f"{args.imessage_groups_command}-group",
            "group": args.chat.strip()}, outcome)
    if getattr(args, "channels_command", None) == "slack-app":
        bot = agents.agent_record(credential, args.agent)["bot"]
        return slack_app.show(slack_app.manifest(args.agent, bot.get("display_name")), args.json_output)
    if getattr(args, "channels_command", None) == "link":
        if args.person and not args.ask:
            raise CliError("invalid_arguments", "--person names whom --ask asks: add --ask.")
        body = {"channel": args.channel, "groups": args.groups, **({"for": args.for_person.strip()} if args.for_person else {}),
                **({"ask": True} if args.ask else {}), **({"person": args.person.strip()} if args.person else {})}
        return transport.run_request(transport.Request(
            method="POST", path=f"/api/v1/agents/{quote(args.agent, safe='')}/channel-links",
            json_value=body, base_url=credential.origin, token=credential.token))
    if getattr(args, "channels_command", None) == "mattermost":
        options = (("vmAgent", args.vm_agent), ("username", args.username), ("displayName", args.display_name),
                   ("channels", args.channels))
        return agents.follow_job(args, credential, "agents.mattermost-account-provision",
                                 {"botId": args.agent, **{key: value for key, value in options if value}}, outcome)
    if args.resource_command == "pairing" and args.pairing_command == "waiting":
        return transport.run_request(transport.Request(
            method="GET", path="/api/v1/pairing-requests", base_url=credential.origin, token=credential.token,
            queries=(f"agent={args.agent}",) if args.agent else ()))
    if args.resource_command == "pairing" and args.pairing_command in {"let-in", "ignore"}:
        if not UUID.fullmatch(args.request_id.strip()):
            raise CliError("invalid_arguments", "Give the request's ID, as oo agents pairing waiting shows it.")
        return transport.run_request(transport.Request(
            method="POST", path=f"/api/v1/pairing-requests/{quote(args.request_id.strip().lower(), safe='')}/decision",
            json_value={"decision": "let_in" if args.pairing_command == "let-in" else "ignore",
                        **({"person": args.person.strip()} if getattr(args, "person", None) else {})},
            base_url=credential.origin, token=credential.token))
    params = {"botId": args.agent, "channel": args.channel}
    if args.resource_command == "pairing":
        if args.pairing_command == "list":
            return agents.follow_job(args, credential, "agents.pairing-list", params, outcome)
        if args.pairing_command == "revoke":
            return agents.follow_job(args, credential, "agents.pairing-revoke", {**params, "sender": args.sender.strip()},
                                     outcome)
        code = args.code.strip()
        params["code"] = code.upper() if PAIRING_CODE.fullmatch(code.upper()) else code
        if args.sender:
            params["sender"] = args.sender.strip()
        if args.person:
            if not args.sender:
                raise CliError("invalid_arguments", "--person names whose account it is: name the account with --sender.")
            params["person"] = args.person.strip()
        return agents.follow_job(args, credential, "agents.pairing-approve", params, outcome)
    command = args.channels_command
    if command == "add":
        if args.channel == "buzz":
            if not args.relay or not args.rooms:
                raise CliError("invalid_arguments", "A Buzz bot takes its community with --relay and a --room for each "
                                                    "room it answers in.")
            params.update(relayUrl=args.relay.strip(), rooms=[room.strip() for room in args.rooms])
        elif args.relay or args.rooms:
            raise CliError("invalid_arguments", "--relay and --room are a Buzz bot's.")
        # A Buzz bot's key is the Sunport's to make, unless the person brings one.
        if CHAT_APPS[args.channel]["botTokenMade"] and not args.token:
            if args.app_token:
                raise CliError("invalid_arguments", f"{args.channel} takes no second secret.")
            return agents.follow_job(args, credential, "agents.channel-add", params, outcome)
        # iMessage has no bot token: the agent's number is OpenOrange's, so adding it only turns it on.
        if CHAT_APPS[args.channel]["botToken"] is None:
            if args.token or args.app_token:
                raise CliError("invalid_arguments", f"{args.channel} takes no token: OpenOrange holds the agent's number.")
            return agents.follow_job(args, credential, "agents.channel-add", params, outcome)
        if not args.token:
            raise CliError("invalid_arguments", "Give the file with the bot's token, or - for stdin.")
        token = agents.token_file(args.token, "bot token")
        second = "channel secret" if args.channel == "line" else "app-level token"
        app_token = agents.token_file(args.app_token, second) if args.app_token else None
        params.update(token=token, **({"appToken": app_token} if app_token else {}))
        return agents.follow_job(args, credential, "agents.channel-add", params, outcome, sensitive=token)
    if command == "remove":
        return agents.follow_job(args, credential, "agents.channel-remove", params, outcome)
    if command == "groups":
        params.update(action="groups", enabled=args.groups == "on")
        return agents.follow_job(args, credential, "agents.channel-allow", params, outcome)
    if command == "thread-mentions":
        params.update(action=command, enabled=args.mentions == "on")
        return agents.follow_job(args, credential, "agents.channel-allow", params, outcome)
    if command == "every-message":
        params.update(action=command, group=args.channel_id.strip(), enabled=args.every == "on")
        return agents.follow_job(args, credential, "agents.channel-allow", params, outcome)
    if command == "open":
        params.update(action="open", scope="dm" if args.scope == "dms" else "group", enabled=args.open == "on")
        return agents.follow_job(args, credential, "agents.channel-allow", params, outcome)
    if command == "trust":
        params.update(action="trust" if args.trust == "on" else "untrust", group=args.trusted_group.strip())
        return agents.follow_job(args, credential, "agents.channel-allow", params, outcome)
    if command == "trust-bot":
        params.update(action="trust-bot" if args.trust == "on" else "untrust-bot", bot=args.bot.strip())
        return agents.follow_job(args, credential, "agents.channel-allow", params, outcome)
    if command == "resolve":
        params["email"] = args.email.strip().lower()
        return agents.follow_job(args, credential, "agents.channel-identity-resolve", params, outcome)
    action = "add" if command == "allow" else "remove"
    owner = getattr(args, "owner", False)
    if owner and len(args.subjects) != 1:
        raise CliError("invalid_arguments", "--owner adds or takes off one command owner at a time.")
    if owner and getattr(args, "person", None):
        raise CliError("invalid_arguments", "--owner and --person don't go together: a linked account carries its "
                                            "person's level instead.")
    person = getattr(args, "person", None)
    if person and len(args.subjects) != 1:
        raise CliError("invalid_arguments", "--person names whose one account it is: allow one user ID with it.")
    if len(args.subjects) == 1:
        params.update(subject=args.subjects[0], action=action, **({"scope": "owner"} if owner else {}),
                      **({"person": person.strip()} if person else {}))
    else:
        params[action] = args.subjects
    return agents.follow_job(args, credential, "agents.channel-allow", params, outcome)
