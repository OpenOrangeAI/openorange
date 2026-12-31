"""Common Sunport workflows, using the shared credential and HTTP transport."""

from __future__ import annotations

import getpass
import mimetypes
import json
import re
import sys
from pathlib import Path
from urllib.parse import quote
from uuid import UUID, uuid4

from .arguments import bounded_number
from . import agent_management, auth, chat_files, confirm, people, transport
from .chat_apps import AGENT_CHAT_APP_IDS
from .display import dumps, printable
from .errors import CliError
from .vm import duration_choice


CHAT_COMMANDS = {
    "get": "show a conversation with its messages",
    "send": "send a message",
    "abort": "stop the reply in progress",
    "download": "download a file from a conversation",
    "approve": "answer an agent's approval question",
    "questions": "show task questions for the person or agent who started the task",
    "answer": "answer a task question and resume its existing session",
    "follow": "print a conversation's events as they happen",
    "terminal": "the line that goes on with a conversation in its agent's VM's terminal",
    "fork": "go on from a conversation in a new one, with any agent; the conversation stays as it is",
    "rename": "give a conversation a name; its agent no longer names it",
    "pin": "keep a conversation at the top of your list in web chat",
    "unpin": "take your pin off a conversation",
    "archive": "archive a conversation: it leaves the list and takes no more messages",
    "delete": "delete a conversation and its messages for good",
}


def add_parsers(groups, connection):
    profile = groups.add_parser("profile", parents=[connection], help="read or update your own Sunport profile",
                                description=("Read or update your own Sunport profile: your name and avatar, a code "
                                             "that links your chat account to you, the chat accounts linked to you "
                                             "and unlinking one, and your password."),
                                epilog=(
        "examples:\n"
        "  oo profile get\n"
        "  oo profile update --name \"Alex Smith\"\n"
        "  oo profile avatar --file avatar.png\n"
        "  oo profile link-code telegram\n"
        "  oo profile chats\n"
        "  oo profile unlink telegram 123456789\n"
        "  oo profile password"))
    commands = profile.add_subparsers(dest="profile_command")
    commands.add_parser("get", parents=[connection], help="show your profile")
    commands.add_parser("chats", parents=[connection], help="the Telegram, Mattermost and Slack accounts linked to you",
                        description=(
        "Print your own linked chat accounts as JSON, as Settings > Profile lists them: each with its chat app "
        "(platform), its ID there (platform_user_id), its handle and name, and when it was linked. Your limits apply "
        "to them, and the bots of the agents you hold open to them."))
    unlinking = commands.add_parser("unlink", parents=[connection], help="take one of your own chat accounts off you",
                                    description=(
        "Take one of your own linked chat accounts off you, as Unlink in Settings › Profile does: its messages stop "
        "acting as you, and it leaves the allowlists of the bots it reached through you. Name it by its chat app and "
        "its ID there, as oo profile chats prints them. It needs your own login, not a key limited in what it may do "
        "(full_identity_required), and calls DELETE /api/v1/profile/chat-accounts/APP/ID."), epilog=(
        "example:\n  oo profile unlink telegram 123456789"))
    unlinking.add_argument("platform", metavar="APP", choices=AGENT_CHAT_APP_IDS, help=", ".join(AGENT_CHAT_APP_IDS))
    unlinking.add_argument("platform_user_id", metavar="ID", help="the account's ID on that app, from oo profile chats")
    update = commands.add_parser("update", parents=[connection], help="change your name")
    update.add_argument("--name", required=True)
    avatar = commands.add_parser("avatar", parents=[connection], help="upload or download your avatar")
    direction = avatar.add_mutually_exclusive_group(required=True)
    direction.add_argument("--file", help="upload a PNG, JPEG or WebP file")
    direction.add_argument("--output", help="download your avatar to a protected file")
    avatar.add_argument("--overwrite", action="store_true")
    linking = commands.add_parser("link-code", parents=[connection],
                                  help="get a code that links your Telegram, Mattermost or Slack account to you",
                                  description=(
        "Get a code that links your own Telegram, Mattermost or Slack account to you, as Chat accounts in Settings › "
        "Profile does. Send /link CODE in a direct message to Clem's bot in that app, which bots names; on Telegram "
        "and Slack, its url, when there is one, opens that direct message. In Mattermost and Slack, Clem's bot answers "
        "only people it already lets in, and you put a space before /link. Your limits then apply to that account, "
        "and the bots of the agents you can use let it in. The code works once, until expires_at; an account someone "
        "without a sign-in holds waits for an administrator to move it (oo people moves). It needs your own login, not "
        "a key limited in what it may do (full_identity_required), and calls "
        "POST /api/v1/profile/chat-link-code. iMessage has no bot: name the agent with --agent, and text the code to "
        "the number the answer gives (line.address; sms_url opens Messages with it typed). From then on that number "
        "reaches that agent as you."), epilog=(
        "examples:\n  oo profile link-code telegram\n  oo profile link-code imessage --agent nova"))
    linking.add_argument("platform", metavar="APP", choices=AGENT_CHAT_APP_IDS, help=", ".join(AGENT_CHAT_APP_IDS))
    linking.add_argument("--agent", help="iMessage only, and needed there: the agent your number then reaches")
    password = commands.add_parser("password", parents=[connection], help="set or change your own password",
                                   description=(
        "Set or change your own password, as Password in Settings › Profile does. To change it, oo asks for your "
        "current password and the new one without showing them, or reads them from standard input, one per line; "
        "never put a password in a command's arguments. To set your first password, as when you sign in from the "
        "OpenOrange App or with an emailed code, run --send-code: the Sunport emails your account a six-digit "
        "code, which --with-code then takes instead of a current password. A protected Sunport sends none "
        "(owner_code_unavailable). A forgotten password is replaced after signing in with an emailed code on the "
        "sign-in page, or with the link an administrator sends (oo people sign-in-link). A password has 12 to 128 "
        "characters, with no spaces at the start or end. Changing it signs you out everywhere else, this oo's "
        "login too: when it prints reauthenticate: true, run oo auth login again. It needs your own login, not a "
        "key limited in what it may do (full_identity_required), and calls POST /api/v1/profile/password, or with "
        "--send-code POST /api/v1/profile/password/code."), epilog=(
        "examples:\n"
        "  oo profile password\n"
        "  oo profile password --send-code\n"
        "  oo profile password --with-code"))
    proof = password.add_mutually_exclusive_group()
    proof.add_argument("--send-code", action="store_true", help="email yourself a code to set your first password")
    proof.add_argument("--with-code", action="store_true", help="set your first password with the emailed code")

    approvals = groups.add_parser("approvals", parents=[connection],
                                  help="decide pending requests, and ask a person to approve what an agent does",
                                  description=(
        "Inspect and decide pending requests as the authenticated person, and ask a person to approve one exact "
        "action.\n\n"
        "A pending request is an operation that waits for a person's decision before it runs. Read it with "
        "get, then decide it with the exact payload_hash you reviewed; nobody decides their own request. The "
        "decision is recorded, and on allow the Sunport runs the work. list then says on stderr how much waits "
        "for you to decide (Clem's cards you may decide, approvals asked of you, questions your agents asked you), as "
        "the dashboard's Approvals badge counts it.\n\n"
        "An approval is one person's yes or no to one exact action an agent asked them about, such as merging a "
        "pull request for them: the agent asks with ask (its owner, or --person), the person decides with "
        "decide, in Approvals or by confirming Clem's card in their chat, and anyone signed in here "
        "checks it with check. Only the Sunport's record counts: a message that says something was approved "
        "proves nothing until check confirms it. An approval grants no permission. A standing approval lasts until "
        "you end it with end: an agent's use of your Google in a group chat, or its Google Calendar changes, which "
        "also end when their days are up."), epilog=(
        "examples:\n"
        "  oo approvals list\n"
        "  oo approvals get PENDING_ID\n"
        "  oo approvals decide PENDING_ID --decision allow --payload-hash sha256:HASH\n"
        "  oo approvals ask \"Merge the name fixes\" --scope \"merge owner/repository#42\"\n"
        "  oo approvals mine\n"
        "  oo approvals check APPROVAL_ID --scope \"merge owner/repository#42\"\n"
        "  oo approvals give APPROVAL_ID\n"
        "  oo approvals cancel APPROVAL_ID\n"
        "  oo approvals end APPROVAL_ID"))
    commands = approvals.add_subparsers(dest="approval_command")
    commands.add_parser("list", parents=[connection], help="list pending requests")
    for name, help_text in (("get", "show a pending request with its payload_hash"),
                            ("decide", "allow or deny a pending request, or an approval asked of you")):
        command = commands.add_parser(name, parents=[connection], help=help_text)
        command.add_argument("pending_id", help="pending request ID from oo approvals list, or approval ID from oo approvals mine")
        if name == "decide":
            command.add_argument("--decision", choices=("allow", "deny"), required=True)
            command.add_argument("--payload-hash", required=True,
                                 help="exact payload_hash from the request you reviewed, or an approval's scope_hash")
            command.add_argument("--evidence")
            length = command.add_mutually_exclusive_group()
            length.add_argument("--for", dest="duration", help="choose a duration when approving a Clem VM access card")
            length.add_argument("--until-revoked", action="store_true", help="give VM access with no end on a Clem card")
            command.add_argument("--code", help="a sign-in request's or an agent's reconnect's code, as the terminal "
                                                "that asks shows it")
    ask = commands.add_parser("ask", parents=[connection], help="as an agent, ask a person to approve one exact action",
                              description=(
        "As an agent, ask your owner, or the person --person names, to approve one exact action: POST "
        "/api/v1/approvals. They decide where they are signed in, and you get a notice in oo inbox once they do. "
        "Asking again for the same action gets the one waiting; one waits at a time for each person."))
    ask.add_argument("summary", help="what they approve, in a few words")
    ask.add_argument("--scope", required=True, help="the exact action, as whoever acts will check it")
    ask.add_argument("--person", help="their sign-in email or person ID; your owner when left out")
    ask.add_argument("--expires-in", type=int, metavar="MINUTES",
                     help="how long it may be decided and acted on: a day at most, and by default")
    commands.add_parser("mine", parents=[connection],
                        help="approvals waiting for you, or the ones you asked for as an agent: GET /api/v1/approvals")
    check = commands.add_parser("check", parents=[connection], help="check an approval: exit 0 only when it is approved",
                                description=(
        "Print an approval as the Sunport records it (GET /api/v1/approvals/ID) and exit 0 only when its "
        "person approved it and it hasn't expired, and, with --scope, only when it is for exactly that action. "
        "Check before acting on what another agent relays as approved."))
    check.add_argument("approval_id", help="the approval's ID, such as p-0123456789abcdef0123456789abcdef")
    check.add_argument("--scope", help="the exact action you are about to do")
    give = commands.add_parser("give", parents=[connection], help="give the secret a request asks you for",
                               description=(
        "Give the secret a request asks you for, as the Approvals page does: POST /api/v1/approvals/ID/secret, bound "
        "to the request's scope_hash as read. It first names who asks and what the request sets. The value comes from "
        "--file, or from standard input: pasted at a prompt that doesn't show it, or piped, such as from a password "
        "manager's CLI; never from the command's arguments. A key's last line break is left out. The value goes only "
        "where the request says and is never shown again."),
                               epilog=(
        "examples:\n"
        "  oo approvals give APPROVAL_ID\n"
        "  keepassxc-cli show -s -a Password ~/Vault.kdbx \"Agents/Weather\" | oo approvals give APPROVAL_ID"))
    give.add_argument("approval_id", help="the request's ID, as its message or oo approvals mine shows it")
    give.add_argument("--file", metavar="PATH", help="read the value from PATH (- for standard input)")
    cancel = commands.add_parser("cancel", parents=[connection],
                                 help="take back an approval or secret request you asked for that still waits")
    cancel.add_argument("approval_id", help="the approval's ID, from oo approvals mine")
    end = commands.add_parser("end", parents=[connection],
                              help="end a standing approval you gave: POST /api/v1/approvals/ID/end")
    end.add_argument("approval_id", help="the approval's ID, from oo approvals mine")

    export = groups.add_parser("export", parents=[connection], help="download activity or charge records as CSV",
                               description=(
        "Download activity or charge records as CSV into a protected --output file. Choose the period and "
        "filters with --query; oo api route GET /api/v1/exports/charges.csv lists them."), epilog=(
        "examples:\n"
        "  oo export charges --query from=2026-09-01 --query to=2026-09-30 --output charges.csv"))
    export.add_argument("dataset", choices=("activity", "charges"), help="the records to download")
    export.add_argument("--query", action="append", metavar="NAME=VALUE", help="period/filter inputs from API discovery")
    export.add_argument("--output", required=True)
    export.add_argument("--overwrite", action="store_true")

    files = groups.add_parser("files", parents=[connection], help="upload attachments for chat",
                              description="Upload a file to attach with oo chat send --attachment ID. "
                                          "An upload expires a day after it was made.", epilog=(
        "examples:\n"
        "  oo files upload report.pdf --for chat\n"
        "  oo chat send THREAD_ID --attachment ATTACHMENT_ID --message \"Summarize this\""))
    commands = files.add_subparsers(dest="files_command")
    upload = commands.add_parser("upload", parents=[connection], help="upload a file and print its attachment ID",
                                 description=f"Upload a file of up to {chat_files.UPLOAD_BYTES // chat_files.MIB} MiB for "
                                             "chat and print its attachment ID. Send it with the same credential within "
                                             "a day.")
    upload.add_argument("file", help="path of the file to upload")
    upload.add_argument("--for", dest="surface", choices=("chat",), default="chat")
    upload.add_argument("--content-type", help="attachment media type; inferred from filename by default")

    chat = groups.add_parser("chat", parents=[connection], help="create conversations, send messages and retrieve files",
                             description=(
        "Talk to agents: start a conversation, send messages, follow a reply, stop it, download files and answer "
        "an agent's approval questions.\n\n"
        "A conversation is a thread with one agent, or a group chat with people and agents (oo chat group). "
        "send returns once the message is accepted, "
        "before the agent replies: read the reply with get, or follow it as it comes with follow. commands lists the "
        "slash commands an agent takes in a message."), epilog=(
        "examples:\n"
        "  oo chat create --agent research --title \"Market scan\"\n"
        "  oo chat send THREAD_ID --message \"Summarize this week's news\"\n"
        "  oo chat send THREAD_ID --file recording.mp4 --message \"Cut the intro\"\n"
        "  oo chat follow THREAD_ID --run RUN_ID\n"
        "  oo chat get THREAD_ID\n"
        "  oo chat fork THREAD_ID --agent research\n"
        "  oo chat rename THREAD_ID --title \"Launch plan\"\n"
        "  oo chat pin THREAD_ID\n"
        "  oo chat archive THREAD_ID\n"
        "  oo chat list --archived\n"
        "  oo chat commands research\n"
        "  oo chat models THREAD_ID\n"
        "  oo chat questions THREAD_ID\n"
        "  oo chat answer THREAD_ID QUESTION_ID --text Blue\n"
        "  oo chat terminal THREAD_ID\n"
        "  oo chat approve THREAD_ID APPROVAL_ID --decision allow\n"
        "  oo chat group create --title Launch\n"
        "  oo chat send THREAD_ID --message \"@research what do you think?\""))
    commands = chat.add_subparsers(dest="chat_command")
    listing = commands.add_parser("list", parents=[connection], help="list conversations", description=(
        "Print your conversations as JSON, the latest active first, 25 unless --limit says otherwise. --order created "
        "lists them newest started first, in pages: give an answer's next_cursor to --cursor for the next page."))
    listing.add_argument("--agent")
    listing.add_argument("--limit", type=bounded_number(1, 100, integer=True), help="how many, 1 to 100")
    listing.add_argument("--order", choices=("activity", "created"), help="activity (the default) or created")
    listing.add_argument("--cursor", help="next_cursor of the previous page; lists in --order created")
    listing.add_argument("--unfinished", action="store_true",
                         help="add unfinished_run to each: whether one of its runs hasn't ended")
    listing.add_argument("--latest-run", action="store_true",
                         help="add each conversation's latest accepted task, its status and source")
    listing.add_argument("--background-jobs", action="store_true", help="add the id, label and start time of jobs each agent is waiting on")
    listing.add_argument("--archived", action="store_true", help="list the archived conversations instead")
    listing.add_argument("--groups", action="store_true", help="list only your group chats")
    listing.add_argument("--mine", action="store_true", help="of your group chats, list only the ones you started")
    listing.add_argument("--hidden", action="store_true", help="list the group chats you hid too")
    listing.add_argument("--pinned-first", action="store_true",
                         help="list the conversations you pinned first, in the order you pinned them, as web chat does")
    create = commands.add_parser("create", parents=[connection], help="start a conversation with an agent")
    create.add_argument("--agent", required=True)
    create.add_argument("--title")
    create.add_argument("--continue-from", type=lambda value: str(UUID(value)), metavar="THREAD_ID",
                        help="carry recent text from your private conversation with this agent")
    create.add_argument("--cwd", help="the folder the agent works in, an absolute path in its workspace or a "
                                      "registered project (OpenClaw agents)")
    listed = commands.add_parser("commands", parents=[connection], help="the slash commands an agent takes in a message",
                                 description="Print the slash commands the agent takes in a chat message as JSON, as the "
                                             "chat's command menu lists them: each one's name, what it does and the "
                                             "arguments it takes.")
    listed.add_argument("agent", help="the agent's ID, from oo agents list")
    listed.add_argument("--cwd", help="for an agent on your computer, the folder there it lists what it offers in, "
                                      "/… or ~/… (default: your home folder)")
    models = commands.add_parser("models", parents=[connection], help="the models a conversation may switch to",
                                 description="Print as JSON every model the agent's key and your limits allow that the "
                                             "Sunport serves: models, each with its alias, name, provider, context_window, "
                                             "inputs, tool_calling, privacy and price where known, and available: a message "
                                             "here may choose it with oo chat send --model only when true; when false, "
                                             "reason_code and reason say why; not_in_trial when a free trial leaves it "
                                             "out: the closest model the trial includes, from the same family where it "
                                             "has one (trial_model), answers it, and buying credit, any amount, unlocks "
                                             "it. Also "
                                             "default_alias (the agent's) and "
                                             "current_alias (the model the agent last used here, or null), each null when you "
                                             "can't choose it now, unavailable_aliases (those two when they can't answer "
                                             "here now), and answered_by: the model that gave the conversation's last "
                                             "answer ({model, at}, or null), which a trial's swap or the agent's fallback "
                                             "can make another than the one chosen. Where the agent can think harder or less for a message, each "
                                             "available model also has thinking_levels and default_thinking_level, and "
                                             "current_thinking_level is the level the conversation thinks at (null before it "
                                             "starts). --agent lists a new conversation's choices before it exists.")
    models.add_argument("thread_id", nargs="?", type=lambda value: str(UUID(value)), help="conversation ID from oo chat list")
    models.add_argument("--agent", help="instead of a conversation: the agent's ID, for a new conversation")
    models.add_argument("--search", help="only models whose name, alias or provider has every word")
    models.add_argument("--provider", help="only one provider's models, by the provider each model lists (anthropic, openai)")
    models.add_argument("--available", choices=("true", "false"),
                        help="true: only those a message here may choose now; false: only those it can't, with why")
    group = commands.add_parser("group", parents=[connection], help="start a group chat and change who is in it",
                                description=(
        "A group chat is a conversation of several people and agents. Mention agents with @ and their names or IDs. "
        "They reply in mention order and take turns. The first agent added answers messages that mention no one "
        "unless the owner set answers mentions. Each reply needs the sender's chat access to that agent. "
        "A message that mentions only people, @ and their name, is for them. The agent reads those too, the next "
        "time someone asks it there. Everyone in the group reads every message and answer. Its creator owns it: the "
        "owner adds and removes people and agents they may chat with, sets who writes and who only reads (add --access), "
        "sets how agents answer and passes the group to another person in it. A person with read access follows, reads and "
        "forks it, and can't write, rename it, stop an agent or answer what one asks. Anyone who writes renames it "
        "(oo chat rename), and anyone may leave; an owner who leaves passes it to the person in it longest, of those who "
        "write while there is one. Anyone may hide it: it leaves their own oo chat list until something newer "
        "comes in it, and they stay in it. from makes your own chat with an agent a group, with everything said in it. "
        "link gives the group an address: whoever is signed in to the Sunport and opens it joins (oo chat group join). "
        "oo chat get shows who changed what (group_changed events) and their names. "
        "Send, read and follow it with oo chat send, get and follow. A send that names multiple agents returns the "
        "run ID or refusal for each agent in runs."), epilog=(
        "examples:\n"
        "  oo chat group create --title Launch\n"
        "  oo chat group from THREAD_ID\n"
        "  oo chat group candidates\n"
        "  oo chat group members THREAD_ID\n"
        "  oo chat group add THREAD_ID --person PERSON_ID\n"
        "  oo chat group add THREAD_ID --person PERSON_ID --access read\n"
        "  oo chat group add THREAD_ID --agent research\n"
        "  oo chat group remove THREAD_ID --person PERSON_ID --yes\n"
        "  oo chat group link THREAD_ID read\n"
        "  oo chat group join 'LINK'\n"
        "  oo chat group answers THREAD_ID mentions\n"
        "  oo chat group owner THREAD_ID --person PERSON_ID --yes\n"
        "  oo chat group hide THREAD_ID\n"
        "  oo chat group leave THREAD_ID --yes"))
    group_commands = group.add_subparsers(dest="group_command")
    group_commands.add_parser("create", parents=[connection], help="start a group chat; you own it"
                              ).add_argument("--title", required=True, help="the group's name")
    from_chat = group_commands.add_parser("from", parents=[connection], help="make your own chat with an agent a group",
                                          description=(
        "Make a chat you started with an agent a group you own. It keeps its ID, name, messages and place in your list, "
        "and nobody else sees it until you add them with oo chat group add. Whoever you add reads the whole chat: every "
        "message, and every step and file of the agent. The agent goes on in a new session of its own and reads there what was said "
        "before. This can't be undone; oo chat fork makes a private copy. It is refused while the agent works or waits in "
        "the chat, while something is scheduled in it, and for an agent that can't be in a group."))
    from_chat.add_argument("thread_id", type=lambda value: str(UUID(value)), help="the chat's ID from oo chat list")
    confirm.risky(from_chat, "Make the chat {thread_id} a group? It can't be a private chat again.")
    group_commands.add_parser("candidates", parents=[connection], help="the people you may start a group with",
                              description="Print as JSON every active person of the Sunport but you, by person ID, "
                                          "name and email: whom oo chat group add --person takes.")
    group_commands.add_parser("members", parents=[connection], help="who is in a group, and whom its owner may add",
                              description="Print as JSON the group's members (kind, id, name, role, and a person's "
                                          "access: read or write, with joined_by_link for whom its link brought) and, for "
                                          "its owner, link (its access and url; null while off) and candidates: the "
                                          "people they may add, with their person IDs."
                              ).add_argument("thread_id", type=lambda value: str(UUID(value)), help="the group's ID")
    for name, help_text in (("add", "add a person or an agent to a group (its owner)"),
                            ("remove", "remove a person or an agent from a group (its owner)")):
        command = group_commands.add_parser(name, parents=[connection], help=help_text)
        command.add_argument("thread_id", type=lambda value: str(UUID(value)), help="the group's ID")
        member = command.add_mutually_exclusive_group(required=True)
        member.add_argument("--person", metavar="PERSON_ID", help="a person, by the ID oo chat group members shows")
        member.add_argument("--agent", metavar="AGENT_ID", help="an agent, by its ID from oo agents list")
        if name == "add":
            command.add_argument("--access", choices=("read", "write"), help="what the person may do: write (the default), "
                                 "or only read; for a person already in the group, changes it at once")
        if name == "remove":
            confirm.risky(command, "Remove this member from the group {thread_id}? They lose it at once.")
    link = group_commands.add_parser("link", parents=[connection], help="turn a group's link on or off (its owner)",
                                     description=(
        "Anyone signed in to the Sunport who opens the link joins the group: read lets them read it, write lets them write "
        "too. It prints the group and its link's url. Changing read to write or back keeps the address. off stops the link at "
        "once: whoever joined stays, and the next link has a new address. The link changes nothing for someone already in "
        "the group, gives no access to its agent, and never brings back someone who left or was removed."))
    link.add_argument("thread_id", type=lambda value: str(UUID(value)), help="the group's ID")
    link.add_argument("link", choices=("off", "read", "write"), help="off, read or write")
    group_commands.add_parser("join", parents=[connection], help="join a group by its link",
                              description="Join the group a link opens. Prints its ID, and joined: false when you are in "
                                          "it already.").add_argument("link", metavar="LINK",
                                                                      help="the whole link, in quotes")
    answers = group_commands.add_parser("answers", parents=[connection],
                                        help="set which messages a group's agent answers (its owner)",
                                        description="all: a message that mentions the agent or no one, as a new group "
                                                    "does. mentions: only a message that mentions it; it reads the "
                                                    "others the next time someone asks it.")
    answers.add_argument("thread_id", type=lambda value: str(UUID(value)), help="the group's ID")
    answers.add_argument("answers", choices=("all", "mentions"), help="all or mentions")
    owner = group_commands.add_parser("owner", parents=[connection],
                                      help="pass a group to another person in it (its owner)",
                                      description="The person owns the group from then on; you stay in it as a "
                                                  "member and change no more of it.")
    owner.add_argument("thread_id", type=lambda value: str(UUID(value)), help="the group's ID")
    owner.add_argument("--person", metavar="PERSON_ID", required=True,
                       help="a person in the group, by the ID oo chat group members shows")
    confirm.risky(owner, "Pass the group {thread_id} on? Only its new owner can give it back.")
    group_commands.add_parser("hide", parents=[connection], help="hide a group from your list until something new "
                              "comes in it").add_argument("thread_id", type=lambda value: str(UUID(value)),
                                                          help="the group's ID")
    leave = group_commands.add_parser("leave", parents=[connection], help="leave a group")
    leave.add_argument("thread_id", type=lambda value: str(UUID(value)), help="the group's ID")
    confirm.risky(leave, "Leave the group {thread_id}? Only its owner can add you again.")
    for name, help_text in CHAT_COMMANDS.items():
        command = commands.add_parser(name, parents=[connection], help=help_text)
        command.add_argument("thread_id", type=lambda value: str(UUID(value)), help="conversation ID from oo chat list")
        if name == "send":
            command.add_argument("--message", default="")
            command.add_argument("--attachment", action="append", type=lambda value: str(UUID(value)), default=[])
            command.add_argument("--file", action="append", default=[], metavar="PATH",
                                 help="a file to send, of any size. One goes with the message while the chat takes "
                                      f"it: up to {chat_files.UPLOAD_BYTES // chat_files.MIB} MiB in a full-access chat "
                                      "with an OpenClaw agent, which sends files as links past the inline limits; in any "
                                      f"other, while the message keeps to {chat_files.INLINE_FILES} files, "
                                      f"{chat_files.INLINE_BYTES // chat_files.MIB} MiB each and "
                                      f"{chat_files.INLINE_TOTAL_BYTES // chat_files.MIB} MiB in all. Any other file, and "
                                      "any video, goes into the agent's own files on its server, in chat-files under a "
                                      "name of its own, where everyone who chats with the agent can open it, and the "
                                      "message tells the agent where. In a group, it goes to each agent with files you "
                                      "reach")
            command.add_argument("--model", help="a model alias from oo chat models; the conversation keeps it")
            command.add_argument("--thinking", choices=("off", "minimal", "low", "medium", "high", "xhigh", "max"),
                                 help="how hard the model thinks, one of its thinking_levels from oo chat models; "
                                      "goes with --model, and the conversation keeps it")
            command.add_argument("--restore-to", metavar="MESSAGE_ID",
                                 help="take the conversation back to this message, by its ID from oo chat get, and go on from "
                                      "there with this one: after an agent's answer, or in place of a message of your own. "
                                      "What came after it moves to an archived conversation of its own, which the "
                                      "conversation's chat_restored event names, and the agent forgets it. What the agent "
                                      "changed, sent or ran stays as it is. For a conversation whose oo chat get says "
                                      "can_restore, while its agent isn't working")
            command.add_argument("--idempotency-key", help="reuse the same key when reconciling an uncertain submission "
                                 "(a new one each send by default)")
        if name == "abort":
            command.add_argument("--run-id", help="stop this specific reply, by its run ID from the send result")
        if name == "fork":
            command.description = (
                "Start a conversation of your own with everything said in this one, or said up to one message, and print it "
                "as JSON. This one goes on as it is, its reply in progress too. The agent you go on with, whatever its "
                "runtime, reads what was said; send it the next message with oo chat send. A message of your own given with "
                "--message is left out, and its text printed as draft, to change or send again; any other is the last one "
                "kept. While a reply is in progress, a fork of the whole conversation ends before the question it answers, "
                "which is then the draft. oo chat get shows what a conversation was forked from (forked_from) and its own "
                "forks (forks). You need to be able to read the conversation and to chat with the agent.")
            command.add_argument("--message", dest="message_id", metavar="MESSAGE_ID",
                                 help="fork at this message, by its ID from oo chat get (the whole conversation by default)")
            command.add_argument("--agent", help="the agent to go on with (the conversation's own by default)")
            command.add_argument("--title", help="the new conversation's name (by default this one's, until its agent names it)")
        if name == "rename":
            command.description = ("Give the conversation a name, up to 200 characters, and print it as JSON. An agent "
                                   "names a conversation itself after its first answer, unless it has a name; once a "
                                   "person names it, the agent leaves the name as it is.")
            command.add_argument("--title", required=True, help="the conversation's new name")
        if name == "pin":
            command.description = (
                "Pin the conversation and print it as JSON. It stays at the top of your list in web chat, in the order you "
                "pinned, whatever is said in it or in others; oo chat list --pinned-first lists it so too. Pins are your "
                "own: nobody else in a group sees them. You need your own sign-in or key.")
        if name == "archive":
            command.description = ("Archive the conversation and print it as JSON. Its reply in progress, and the "
                                   "messages waiting behind it, stop; it leaves oo chat list (oo chat list --archived "
                                   "lists it) and takes no more messages, but oo chat get still shows it.")
            confirm.risky(command, "Archive the conversation {thread_id}? It takes no more messages.")
        if name == "delete":
            command.description = ("Delete the conversation for good, with its messages, after stopping its reply in "
                                   "progress. The memory search of Clem, or of an OpenClaw agent OpenOrange runs, may "
                                   "still find it, usually until the agent next starts. After that, copies can stay in "
                                   "the agent's archive, which search doesn't use, in its own notes and in backups. An "
                                   "OpenClaw agent on your own server may keep finding it, and any other agent keeps its "
                                   "own copy. A conversation support had access to is kept by the record of that access: "
                                   "archive it.")
            confirm.risky(command, "Delete the conversation {thread_id} for good? Its messages go.")
        if name == "download":
            command.add_argument("file_id", help="ID of a file in the conversation")
            command.add_argument("--output", required=True)
            command.add_argument("--overwrite", action="store_true")
        if name == "approve":
            command.add_argument("approval_id", help="ID of the agent's approval question")
            command.add_argument("--decision", choices=("allow", "allow_session", "deny"), required=True)
        if name == "follow":
            command.description = (
                "Print the conversation's events as the Sunport sends them, as server-sent events: each chat event "
                "(event: chat) with its sequence number (id) and the event as JSON (data), such as a run starting, the "
                "reply's text as it streams, a tool call or an approval question. A run ends with an event of type run_done, "
                "run_failed or run_aborted, but the stream goes on: it stops when the Sunport ends it, after --max-time "
                "(exit 1, api_request_timeout), or at Ctrl-C. --run follows one run, such as the one oo chat send "
                "started; --after goes on after the last sequence number it printed.")
            command.add_argument("--run", dest="run_id", metavar="RUN_ID", help="only this run's events")
            command.add_argument("--after", type=int, metavar="SEQUENCE", help="only events after this sequence number")
            command.add_argument("--max-time", type=bounded_number(transport.MIN_MAX_TIME_SECONDS,
                                                                         transport.MAX_MAX_TIME_SECONDS, integer=True),
                                 default=transport.DEFAULT_MAX_TIME_SECONDS, metavar="SECONDS",
                                 help=f"stop after this long (default {transport.DEFAULT_MAX_TIME_SECONDS}, "
                                      f"at most {transport.MAX_MAX_TIME_SECONDS})")
        if name == "terminal":
            command.description = (
                "Print how a conversation with an agent on a coding harness (Codex, Claude, Gemini CLI, OpenCode "
                "or Pi, on a VM of its own) goes on in that VM's terminal: its session there, the folder it works in "
                "and the line to run, such as claude --resume SESSION. What you and the agent say there shows in the "
                "conversation; a session started in the terminal stays there. The line refuses while a reply is in "
                "progress here, and a message here is refused while the line's CLI has the session open. In Pi, web chat "
                "model access does not carry over. Use /login if a provider sign-in is "
                "needed, then choose an available model with /model. For an agent on your own computer, the line is for "
                "that computer's terminal and goes on in the permission mode, and on the OpenOrange model, the "
                "conversation last ran in.")
        if name == "answer":
            command.add_argument("question_id", type=lambda value: str(UUID(value)), help="question ID from oo chat questions")
            answer = command.add_mutually_exclusive_group(required=True)
            answer.add_argument("--text", help="answer a single question as text")
            answer.add_argument("--answers", help='JSON map for several questions, e.g. {"color":["Blue"]}')


def password_change(with_code: bool) -> dict:
    """Your current password, or the emailed code, and the new one: asked at a terminal, else read from stdin."""
    proof = "the code from the email" if with_code else "your current password"
    if sys.stdin.isatty():
        given, password, again = (getpass.getpass(prompt) for prompt in (
            f"{proof[:1].upper()}{proof[1:]}: ", "New password: ", "New password again: "))
        if password != again:
            raise CliError("passwords_differ", "The new passwords you typed differ; nothing changed.")
    else:
        given, password = (sys.stdin.readline().rstrip("\r\n") for _ in range(2))
    if not given or not password:
        raise CliError("password_required", f"Give {proof} and the new password, one per line.")
    if not with_code:
        return {"password": password, "currentPassword": given}
    if not re.fullmatch(r"\d{6}", given.strip()):
        raise CliError("invalid_code", "Give the six-digit code from the email.")
    return {"password": password, "ownerCode": given.strip()}


def check_approval(credential, approval_id: str, scope: str | None) -> int:
    """Prints the approval as the Sunport records it: 0 only when approved, unexpired and, given a scope, for it."""
    result = auth.request(credential.origin, "GET", "/api/v1/approvals/" + quote(approval_id, safe=""),
                          token=credential.token)
    approval = result.get("approval")
    if not isinstance(approval, dict):
        raise CliError("invalid_response", "The Sunport returned an invalid approval.")
    print(dumps(result))
    if approval.get("status") != "approved":
        print(f"not approved: {approval.get('status')}", file=sys.stderr)
        return 1
    if scope is not None and scope.strip() != approval.get("scope"):
        print(f"approved for another action: {printable(approval.get('scope'))}", file=sys.stderr)
        return 1
    return 0


def older_sunport(exc: transport.RequestFailure, field: str | None = None) -> bool:
    """Whether a refusal comes from a Sunport older than the route or field: a route it doesn't have (not one of the
    resources' own 404s), or a body field its approvals don't take yet."""
    body = exc.details.get("body")
    error = body.get("error") if isinstance(body, dict) else None
    if exc.code == "api_not_found":
        return error in (None, "Not Found")
    issues = body.get("issues") if isinstance(body, dict) else None
    return (field is not None and exc.code == "api_bad_request" and error == "invalid_approval" and isinstance(issues, list)
            and any(isinstance(issue, dict) and field in (issue.get("keys") or []) for issue in issues))


def run(args, credential):
    if args.group == "approvals" and args.approval_command in {"ask", "mine", "check", "cancel", "end"}:
        try:
            return _run(args, credential)
        except transport.RequestFailure as exc:
            if not older_sunport(exc):
                raise
            if args.approval_command == "cancel":
                raise CliError("approvals_unavailable", "This Sunport withdraws a request from OpenOrange v1.3.72 on: ask "
                               "its administrator to update it. Until then, the request ends when it expires.") from None
            if args.approval_command == "end":
                raise CliError("approvals_unavailable", "This Sunport has no standing approvals yet: nothing to end.") from None
            raise CliError("approvals_unavailable", "This Sunport takes owner approvals from OpenOrange v1.3.71 on: ask "
                           "its administrator to update it.") from None
    return _run(args, credential)


def _run(args, credential):
    method, path, options = "GET", "", {}
    if args.group == "approvals" and args.approval_command == "check":
        return check_approval(credential, args.approval_id, args.scope)
    if args.group == "approvals" and args.approval_command == "get" and re.fullmatch(r"p-[a-f0-9]{32}", args.pending_id):
        try:
            result = auth.request(credential.origin, "GET", f"/api/v1/approvals/{args.pending_id}", token=credential.token)
        except transport.RequestFailure as error:
            if error.code != "api_not_found":
                raise
        else:
            approval = result.get("approval")
            if isinstance(approval, dict) and approval.get("schedule"):
                print(dumps(result))
                return 0
            if isinstance(approval, dict) and (approval.get("enrollment") or approval.get("external_enrollment")):
                runner = agent_management.external_runner(approval, credential.origin)
                print(dumps({**result, **({"runner_command": runner} if runner else {})}))
                return 0
    if args.group == "approvals" and args.approval_command in {"cancel", "end"}:
        method, path = "POST", "/approvals/" + quote(args.approval_id, safe="") + (
            "/withdraw" if args.approval_command == "cancel" else "/end")
    elif args.group == "approvals" and args.approval_command in {"ask", "mine"}:
        path = "/approvals"
        if args.approval_command == "ask":
            method, options = "POST", {"json_value": {"summary": args.summary, "scope": args.scope,
                                                      **({"person": args.person} if args.person else {}),
                                                      **({"expires_in_minutes": args.expires_in} if args.expires_in else {})}}
    elif args.group == "approvals":
        path = "/pending"
        if args.approval_command != "list":
            path += "/" + quote(args.pending_id, safe="")
        if args.approval_command == "decide":
            method, path = "POST", path + "/decision"
            choice = duration_choice(args)
            if args.decision == "deny" and choice:
                raise CliError("invalid_decision", "--for and --until-revoked apply to approvals.")
            options = {"json_value": {"decision": args.decision, "payload_hash": args.payload_hash, "evidence": args.evidence,
                                      **({"code": args.code} if args.code else {}), **choice}}
    elif args.group == "export":
        path = "/exports/" + args.dataset + ".csv"
        options = {"queries": tuple(args.query or ()), "output_path": args.output, "overwrite": args.overwrite}
        if args.dataset == "charges":
            options.update(stream=True, max_response_bytes=transport.MAX_RESPONSE_BYTES)
    elif args.group == "profile":
        path = "/profile"
        if args.profile_command == "chats":
            path += "/chat-accounts"
        elif args.profile_command == "update":
            method, options = "PATCH", {"json_value": {"full_name": args.name}}
        elif args.profile_command == "avatar":
            path += "/avatar"
            if args.file:
                method, options = "PUT", {"body_source": "@" + args.file, "content_type": "application/octet-stream"}
            else:
                options = {"output_path": args.output, "overwrite": args.overwrite}
        elif args.profile_command == "unlink":
            method, path = "DELETE", f"{path}/chat-accounts/{args.platform}/{quote(args.platform_user_id.strip(), safe='')}"
        elif args.profile_command == "link-code":
            if (args.platform == "imessage") != bool(args.agent):
                raise CliError("invalid_arguments", "--agent is for iMessage, and iMessage needs one.")
            asked = {"platform": args.platform, **({"agent_id": args.agent} if args.agent else {})}
            method, path, options = "POST", path + "/chat-link-code", {"json_value": asked}
        elif args.profile_command == "password":
            method, path = "POST", path + "/password" + ("/code" if args.send_code else "")
            options = {"json_value": {} if args.send_code else password_change(args.with_code)}
    elif args.group == "files":
        method, path = "POST", "/chat/attachments"
        mime = args.content_type or mimetypes.guess_type(args.file)[0] or "application/octet-stream"
        if not re.fullmatch(r"[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+", mime):
            raise CliError("invalid_attachment_type", "Use a media type such as text/plain or image/png.")
        options = {"body_source": "@" + args.file, "content_type": "application/octet-stream",
                   "headers": ("x-openorange-file-name=" + quote(Path(args.file).name, safe=""), "x-openorange-mime-type=" + mime),
                   "max_body_bytes": chat_files.UPLOAD_BYTES}
    elif args.group == "chat":
        command = args.chat_command
        path = "/chat/threads"
        if command == "list":
            # Only the creation order pages, so a cursor reads in it.
            order = "created" if args.cursor else args.order
            queries = [f"{name}={value}" for name, value in (("agent_id", args.agent), ("limit", args.limit),
                                                             ("order", order), ("cursor", args.cursor),
                                                             ("status", args.archived and "archived"),
                                                             ("kind", args.groups and "group"),
                                                             ("groups", args.mine and "mine"),
                                                             ("hidden", args.hidden and "1"),
                                                             ("background_jobs", args.background_jobs and "1"),
                                                             ("pinned", args.pinned_first and "first")) if value]
            include = [name for name, enabled in (("unfinished_run", args.unfinished), ("latest_run", args.latest_run)) if enabled]
            options = {"queries": (*queries, *(("include=" + ",".join(include),) if include else ()))}
        elif command == "commands":
            path = "/chat/agents/" + quote(args.agent, safe="") + "/commands"
            options = {"queries": (f"cwd={args.cwd}",) if args.cwd else ()}
        elif command == "models":
            if bool(args.thread_id) == bool(args.agent):
                raise CliError("invalid_arguments", "Give a conversation ID, or --agent for a new conversation.")
            path = ("/chat/agents/" + quote(args.agent, safe="") if args.agent
                    else path + "/" + quote(args.thread_id, safe="")) + "/models"
            options = {"queries": tuple(f"{name}={value}" for name, value in (
                ("q", args.search), ("provider", args.provider), ("available", args.available)) if value)}
        elif command == "create":
            method, options = "POST", {"json_value": {"agent_id": args.agent, **({"title": args.title} if args.title else {}),
                                                      **({"continue_from_thread_id": args.continue_from} if args.continue_from else {}),
                                                      **({"cwd": args.cwd} if args.cwd else {})}}
        elif command == "group":
            path = "/chat/groups"
            if args.group_command == "create":
                method, options = "POST", {"json_value": {"title": args.title}}
            elif args.group_command == "from":
                method, path = "POST", f"/chat/threads/{quote(args.thread_id, safe='')}/group"
            elif args.group_command == "candidates":
                path += "/candidates"
            elif args.group_command == "join":
                method, path, options = "POST", path + "/join", {"json_value": {"code": args.link.strip().rpartition("#")[2]}}
            elif args.group_command:
                path += "/" + quote(args.thread_id, safe="")
            if args.group_command == "members":
                path += "/members"
            elif args.group_command in ("add", "remove"):
                kind, member = ("person", args.person) if args.person else ("agent", args.agent)
                method = "PUT" if args.group_command == "add" else "DELETE"
                path += f"/members/{kind}/{quote(member, safe='')}"
                if method == "PUT" and args.access:
                    options = {"json_value": {"access": args.access}}
            elif args.group_command == "answers":
                method, options = "PATCH", {"json_value": {"answers": args.answers}}
            elif args.group_command == "link":
                method, options = "PATCH", {"json_value": {"link": args.link}}
            elif args.group_command == "owner":
                method, options = "PATCH", {"json_value": {"owner": args.person}}
            elif args.group_command in ("hide", "leave"):
                method, path = "POST", f"{path}/{args.group_command}"
        else:
            path += "/" + quote(args.thread_id, safe="")
            if command == "send":
                if args.thinking and not args.model:
                    raise CliError("invalid_arguments", "A thinking level is the model's: give --model with --thinking.")
                method, path = "POST", path + "/messages"
                attached, placed = chat_files.prepare(credential, args.thread_id, args.file, len(args.attachment))
                content, metadata = chat_files.message(args.message, placed)
                # Every send has a key: the API answers a resend after its restart with the first message.
                options = {"json_value": {"content": content,
                    "attachments": [{"id": value} for value in [*args.attachment, *attached]],
                    **({"metadata": metadata} if metadata else {}),
                    **({"model_alias": args.model} if args.model else {}),
                    **({"thinking_level": args.thinking} if args.thinking else {}),
                    **({"restore_to_message_id": args.restore_to} if args.restore_to else {}),
                    "idempotency_key": args.idempotency_key or str(uuid4())}, "idempotent": True}
            elif command == "abort":
                method, path, options = "POST", path + "/abort", {
                    "json_value": {"runtime_run_id": args.run_id} if args.run_id else {}}
            elif command == "fork":
                method, path = "POST", path + "/fork"
                options = {"json_value": {name: value for name, value in (
                    ("message_id", args.message_id), ("agent_id", args.agent), ("title", args.title)) if value}}
            elif command == "archive":
                method, path = "POST", path + "/archive"
            elif command == "delete":
                method = "DELETE"
            elif command == "rename":
                if not args.title.strip():
                    raise CliError("invalid_arguments", "Give the conversation a name with --title.")
                method, options = "PATCH", {"json_value": {"title": args.title}}
            elif command in ("pin", "unpin"):
                method, options = "PATCH", {"json_value": {"pinned": command == "pin"}}
            elif command == "download":
                path += "/files/" + quote(args.file_id, safe="")
                options = {"output_path": args.output, "overwrite": args.overwrite, "stream": True,
                           "max_response_bytes": None}
            elif command == "approve":
                method, path = "POST", path + "/approvals/" + quote(args.approval_id, safe="")
                options = {"json_value": {"decision": args.decision}}
            elif command == "questions":
                path += "/questions"
            elif command == "terminal":
                path += "/terminal"
            elif command == "follow":
                path += "/events"
                queries = [f"after_sequence={args.after}"] if args.after is not None else []
                if args.run_id:
                    queries.append("run_id=" + args.run_id)
                # The stream stays open: a read waits as long as it may, well past the Sunport's heartbeats, and
                # what it prints isn't kept in memory, so only --max-time bounds it.
                options = {"stream": True, "queries": tuple(queries), "max_time_seconds": args.max_time,
                           "timeout_seconds": min(args.max_time, transport.MAX_TIMEOUT_SECONDS),
                           "max_response_bytes": transport.MAX_RESPONSE_BYTES}
            elif command == "answer":
                method, path = "POST", path + "/questions/" + quote(args.question_id, safe="") + "/answer"
                if args.text is not None:
                    payload = {"text": args.text}
                else:
                    try:
                        answers = json.loads(args.answers)
                    except ValueError as exc:
                        raise CliError("invalid_answers", "Use a JSON map of question IDs to lists of answers.") from exc
                    if not isinstance(answers, dict) or not answers or any(
                        not isinstance(values, list) or not values or any(not isinstance(value, str) for value in values)
                        for values in answers.values()
                    ):
                        raise CliError("invalid_answers", "Use a JSON map of question IDs to lists of answers.")
                    payload = {"answers": answers}
                options = {"json_value": payload}
    request = transport.Request(method=method, path="/api/v1" + path,
        base_url=credential.origin, token=credential.token, **options)
    if args.group == "chat" and args.chat_command == "send":
        raw, notice = transport.run_buffered_notice(request)
        print(raw.decode("utf-8"), end="")
        if notice:
            print(notice, file=sys.stderr)
        return 0
    status = transport.run_request(request)
    if args.group == "approvals" and args.approval_command == "list":
        waiting_line(credential)
    return status


def waiting_line(credential) -> None:
    """How much waits for you to decide, after oo approvals list, on stderr so its JSON stays as it was: the Sunport's one
    count (GET /api/v1/approvals?only=waiting), your own items alone. Nothing from a Sunport before it, or a key that
    isn't a person's."""
    try:
        body = transport.decode_json(transport.run_buffered(transport.Request(
            method="GET", path="/api/v1/approvals?only=waiting", base_url=credential.origin, token=credential.token)))
    except (transport.RequestFailure, CliError):
        return
    waiting = body.get("waiting") if isinstance(body, dict) else None
    total = waiting.get("total") if isinstance(waiting, dict) else None
    if not isinstance(total, int) or isinstance(total, bool):
        return
    parts = [f"{waiting[name]} {label}" for name, label in (("clem", "of Clem's cards"), ("approvals", "approvals asked of you"),
                                                            ("questions", "questions in your chats"),
                                                            ("agentAccess", "agents asking to message an agent"),
                                                            ("people", "people who messaged an agent"))
             if isinstance(waiting.get(name), int) and waiting[name] > 0]
    print(f"{total} waiting on you{': ' + ', '.join(parts) if parts else ''} (oo approvals mine, oo clem waiting, "
          "oo agents access list, oo agents pairing waiting).",
          file=sys.stderr)
