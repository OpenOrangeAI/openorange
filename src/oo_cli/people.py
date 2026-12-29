"""`oo people` beyond list and get: what Users and a person's page do in the dashboard.

Invite someone, change a person, manage their sign-in (the dashboard's login, its account), their pending
invitation, their Telegram, Mattermost and Slack accounts and their limits. Each command calls the /api/v1
route the dashboard's action reaches, which checks the caller's permissions, and prints its JSON.
"""

from __future__ import annotations

import argparse
import math
import re
import sys
from urllib.parse import quote

from . import api_access, confirm, person_access, teams, transport
from .agents import OWNER_CHANGE_WARNING
from .chat_apps import CHAT_APP_IDS
from .display import dumps
from .errors import CliError

# Spending caps by the periods the API keeps them under, as the dashboard's Limits card shows them.
CAPS = {"daily": "1d", "weekly": "7d", "monthly": "30d"}
# --apps takes this app by name, for an account in it.
MATTERMOST = "mattermost"
# Changing who signs in, or whose chat accounts are whose, needs this: the invite command says it too.
UNRESTRICTED = "It needs unrestricted credentials: an administrator's own key, or Clem in administrator mode."
LOGIN_ID = "the login's ID: account.id in oo people list or oo people get PERSON_ID"
DELETE_LOGIN_QUESTION = "Delete the login {login}? It can't sign in anymore; the person stays."
PERSON_ID = "the person's ID: employeeId in oo people list"
INVITE_ID = "the invitation's ID from oo people invites list"
REQUEST_ID = "the request's ID: id in oo people requests list"
CHAT_ACCOUNT = "the chat account as APP:ID, such as telegram:123456789: user_id in oo people chats list"
LIMITS_ACCOUNT = ("one of the person's accounts, from usageIds in oo people get PERSON_ID: a chat account such as "
                  "telegram:123456789, or webchat:LOGIN_ID for their sign-in")


def add_parsers(resource, commands, connection) -> None:
    resource.description += (
        "\n\nAn administrator also invites people, changes a person's name or contact email, manages their sign-in "
        "(its role, whether it signs in, a new sign-in link, which person it belongs to, deleting it), their pending "
        "invitation, their chat accounts and their limits, as Users and a person's page do, decides who asked an "
        "agent's bot for access (requests), removes someone from "
        "the Sunport altogether (remove), and deletes someone removed with no history permanently (delete). Nobody changes their own "
        "sign-in that way (self_change): their own password is oo profile password. The Sunport owner's sign-in, and "
        "their invitation while it waits, are the owner's alone (owner_login_protected): it can only be made an "
        "administrator again or turned back on, and a new owner is set in the OpenOrange app. Teams are oo teams; "
        "their API permissions are oo permissions. Clem makes these changes for the administrator who asks; one "
        "that waits for their click, such as making someone an administrator, answers approval_required and "
        "exits with code 3 (oo clem waiting).")
    resource.epilog += "".join(f"\n  oo people {line}" for line in (
        "invite sam@example.com --agents nova,vega", "update PERSON_ID --email sam@example.com",
        "role LOGIN_ID admin", "sign-in-link PERSON_ID", "remove PERSON_ID --preview", "list --removed",
        "delete PERSON_ID", "invites resend INVITE_ID",
        "chats link PERSON_ID telegram:123456789", "requests approve REQUEST_ID", "limits set telegram:123456789 --daily 5"))
    _invite_parser(commands, connection)

    listing = commands.choices["list"]
    listing.description = (
        "List people in this Sunport, as Users does, with their sign-in, invitation, chat accounts and usage in the "
        "period. People removed from the Sunport are left out and counted in removedCount: --removed lists only "
        "them, --include-removed everyone. --query passes other filters, such as search=NAME.")
    removed = listing.add_mutually_exclusive_group()
    removed.add_argument("--removed", dest="removed", action="store_const", const="only",
                         help="list only the people removed from the Sunport")
    removed.add_argument("--include-removed", dest="removed", action="store_const", const="include",
                         help="list the people removed from the Sunport too")
    deleting = commands.choices["delete"]
    deleting.description = (
        "Delete someone already removed from the Sunport permanently, as Delete permanently on their page does: their "
        "archived person record, their sign-ins and their limits go for good. Only someone with no history is deleted: "
        "no requests, chats, agents, keys or actions, and nothing else that names them. Anyone else stays archived "
        "(person_has_history, with where their history is in reasons); someone not removed is refused "
        "(person_not_removed). When their requests can't be checked, nothing is deleted (history_unavailable). "
        "It needs unrestricted credentials: an administrator's own key, or Clem in administrator mode, which then waits "
        "for the administrator's click. It calls DELETE /api/v1/people/PERSON_ID and prints the JSON.")
    deleting.epilog = "example:\n  oo people delete 6f1c2b3a-0000-4000-8000-000000000003"

    finding = commands.add_parser("find", parents=[connection], help="whom a name, an email, an ID or a chat tag means",
                                  description=(
        "Print as JSON the people with a login whom one name means, as every command that takes a person finds them: "
        "their full name, sign-in email, account ID or person ID, or their linked chat account's ID or tag in any case, "
        "with or without the @. Write mattermost:@sam for a tag on one app: two people can have the same tag on two. A "
        "tag counts only while its app confirms the account still has it, so one that changed hands finds nobody or its "
        "holder now, never who had it before. An ID or an email goes before a name or a tag. Several people are all "
        "printed: ask which one. Nobody is user_not_found. It gives nothing: check the name with whoever asked before "
        "you give access. An administrator, or a person who manages access to an agent, may ask it; only an "
        "administrator sees emails. It calls GET /api/v1/auth/principals."), epilog=(
        "examples:\n"
        "  oo people find @sam\n"
        "  oo people find mattermost:@sam\n"
        "  oo people find \"Sam Lee\""))
    finding.add_argument("person", metavar="PERSON", help=api_access.PERSON)

    updating = commands.add_parser("update", parents=[connection], help="change a person's name or contact email",
                                   description=(
        "Change a person's name or contact email, as Edit profile on their page does. The contact email is where "
        "they are reached, not the address they sign in with; another person's contact email is refused "
        "(employee_email_conflict). Two people may have the same name: name a person by their ID, and where two "
        "match a name, ask which one, by email. oo teams join and leave change their team. "
        + UNRESTRICTED + " It calls PATCH /api/v1/employees/PERSON_ID and prints the person."), epilog=(
        "examples:\n"
        "  oo people update 6f1c2b3a-0000-4000-8000-000000000003 --name \"Sam Lee\"\n"
        "  oo people update 6f1c2b3a-0000-4000-8000-000000000003 --email sam@example.com\n"
        "  oo people update 6f1c2b3a-0000-4000-8000-000000000003 --no-email"))
    updating.add_argument("person", metavar="PERSON_ID", help=PERSON_ID)
    updating.add_argument("--name", help="their name")
    email = updating.add_mutually_exclusive_group()
    email.add_argument("--email", help="their contact email")
    email.add_argument("--no-email", action="store_true", help="remove their contact email")

    reading = commands.add_parser("agents", parents=[connection], help="the agents a person can use, and why",
                                  description=(
        "Print the agents a person can use as JSON, as Agents on their page shows them: each with its level, where "
        "the access comes from (their own grants, their team's, or owning it), the grants that taking it away "
        "removes, and how their chat accounts stand on its messenger bots. oo permissions add and remove --user "
        "change it. It needs people.read on the person and calls GET /api/v1/people/PERSON_ID/agents."))
    reading.add_argument("person", metavar="PERSON_ID", help=PERSON_ID)

    role = commands.add_parser("role", parents=[connection], help="make a login an administrator or a user",
                               description=(
        "Make a login an administrator or a user, as Make administrator and Make user on the person's page do. The last "
        "active administrator's login can't be made a user (last_active_admin), nor the Sunport owner's "
        "(owner_login_protected). Making an administrator a user ends the agent grants they can no longer give and the "
        "VM access they approved for their agents. The preview and result list grants that stay in kept_agent_grants. "
        + UNRESTRICTED + " It calls PUT /api/v1/dashboard-accounts/LOGIN_ID/role and prints the login."), epilog=(
        "example:\n  oo people role 6f1c2b3a-0000-4000-8000-000000000004 admin"))
    role.add_argument("login", metavar="LOGIN_ID", help=LOGIN_ID)
    role.add_argument("role", choices=("admin", "user"), help="admin or user")
    role.add_argument("--preview", action="store_true", help="list the agent grants that stay and make no change")
    confirm.risky(role, lambda args: None if args.preview else (
        f"Make the login {args.login} {'an administrator' if args.role == 'admin' else 'a user'}?"))
    for name, status, text, description in (
            ("disable", "disabled", "turn a login's sign-in off; the person stays",
             "Turn a login's sign-in off, as Disable sign-in on the person's page does: it can't sign in, and the "
             "person, their chats and their agents stay. Administrator-only grants and VM access they gave to their own "
             "agents are suspended until enable. The preview and result list grants that stay in kept_agent_grants. "
             "The last active administrator's login can't be "
             "turned off (last_active_admin), nor the Sunport owner's (owner_login_protected). "),
            ("enable", "active", "turn a login's sign-in back on",
             "Turn a disabled login's sign-in back on, as Enable sign-in on the person's page does. ")):
        command = commands.add_parser(name, parents=[connection], help=text, description=(
            description + "A login of someone removed from the Sunport returns person_removed. "
            + UNRESTRICTED + " It calls PUT /api/v1/dashboard-accounts/LOGIN_ID/status and prints the login."))
        command.add_argument("login", metavar="LOGIN_ID", help=LOGIN_ID)
        command.set_defaults(status=status)
        if name == "disable":
            command.add_argument("--preview", action="store_true", help="list the agent grants that stay and make no change")
            confirm.risky(command, lambda args: None if args.preview else (
                f"Turn the sign-in of the login {args.login} off? It can't sign in until it is enabled."))
        else:
            command.add_argument("--yes", action="store_true", help="accepted for scripts; enabling sign-in needs no confirmation")
    link = commands.add_parser("sign-in-link", parents=[connection], help="email a person a link to set a new password",
                               description=(
        "Email a person's login a link to set a new password, as Send a new sign-in link on their page does. The "
        "link works once and expires; their password and passkeys keep working until they use it. Nobody sees the "
        "link, and this command doesn't print it. The login must be on (account_disabled) and the Sunport's mail set up "
        "(mail_unavailable), and it is never the Sunport owner's (owner_login_protected). " + UNRESTRICTED +
        " It calls POST /api/v1/employees/PERSON_ID/password-reset and "
        "prints where it went and when it expires."), epilog=(
        "example:\n  oo people sign-in-link 6f1c2b3a-0000-4000-8000-000000000003"))
    link.add_argument("person", metavar="PERSON_ID", help=PERSON_ID)
    relink = commands.add_parser("relink", parents=[connection], help="move a login to another person",
                                 description=(
        "Move a login to another person, as Move sign-in to another person does, when it belongs to a different "
        "person record. Moving an administrator's login ends grants it gave to the previous person's agents. Agent "
        "access, chats and usage otherwise follow the person record. The person must be "
        "active (invalid_employee), and the last active administrator's login stays theirs (last_active_admin), as "
        "the Sunport owner's does (owner_login_protected). "
        + UNRESTRICTED + " It calls PUT /api/v1/dashboard-accounts/LOGIN_ID/employee "
        "and prints the login."), epilog=(
        "example:\n  oo people relink 6f1c2b3a-0000-4000-8000-000000000004 6f1c2b3a-0000-4000-8000-000000000005"))
    relink.add_argument("login", metavar="LOGIN_ID", help=LOGIN_ID)
    relink.add_argument("person", metavar="PERSON_ID", help="the person it moves to: employeeId in oo people list")
    delete = commands.add_parser("delete-login", parents=[connection], help="delete a login; the person stays",
                                 description=(
        "Delete a login, as Delete account on the person's page does: it can't sign in anymore. Their person "
        "record, chats and usage history stay, so they can be invited again. Grants an administrator's login gave to "
        "their own agents end. The last active administrator's "
        "login can't be deleted (last_active_admin), nor the Sunport owner's (owner_login_protected), nor one that "
        "records still name, such as a VM job or a pairing it approved. The dashboard_account_in_use refusal "
        "lists the kinds of records in references. The confirmation shows how many device sign-ins will be unlinked. "
        + UNRESTRICTED + " It calls GET /api/v1/dashboard-accounts/LOGIN_ID for the count and DELETE for the change."),
        epilog="example:\n  oo people delete-login 6f1c2b3a-0000-4000-8000-000000000004")
    delete.add_argument("login", metavar="LOGIN_ID", help=LOGIN_ID)
    # At a terminal, ask after reading the count. Without one, refuse an unconfirmed change before making any request.
    confirm.risky(delete, lambda args: None if sys.stdin.isatty() else DELETE_LOGIN_QUESTION.format(login=args.login))
    delete.set_defaults(workflow_live_confirmation=True)
    removing = commands.add_parser("remove", parents=[connection], help="remove a person from the Sunport",
                                   description=(
        "Remove a person from the Sunport, as Remove from Sunport on their page does. Their logins stop signing in, "
        "and their grants, sessions, CLI sign-ins and keys are revoked. Every chat account linked to them is unlinked "
        "and taken off every agent's allowlist and pairing approvals on Telegram, Mattermost and Slack, the entries "
        "someone added by hand included; an agent whose updates are held takes its allowlist change once the hold is "
        "released. The agents they own become yours and keep running, with their memory and settings. "
        f"{OWNER_CHANGE_WARNING} Agents they connected from elsewhere are disconnected. "
        "Grants their administrator logins gave to their own agents end. "
        "The result lists them in revoked_agent_grants. The preview and result list grants that stay in kept_agent_grants. "
        "Their person record stays, archived, with their chats and web usage; "
        "spend from their chat app accounts stays on an unnamed row. "
        "--preview prints what it would do, as the dialog lists it, and changes nothing; it needs access.manage on "
        "them. Nobody removes themselves (self_change), nor the Sunport's owner (owner_login_protected), whose owner "
        "is set in the OpenOrange app. Removing someone takes unrestricted credentials: an administrator's own key, or "
        "Clem in administrator mode, which then waits for the administrator's click. It calls GET (--preview) or POST "
        "/api/v1/people/PERSON_ID/removal and prints the JSON."), epilog=(
        "examples:\n"
        "  oo people remove 6f1c2b3a-0000-4000-8000-000000000003 --preview\n"
        "  oo people remove 6f1c2b3a-0000-4000-8000-000000000003"))
    removing.add_argument("person", metavar="PERSON_ID", help=PERSON_ID)
    removing.add_argument("--preview", action="store_true", help="print what removing them does, and change nothing")
    confirm.risky(removing, lambda args: None if args.preview else (
        f"Remove the person {args.person} from the Sunport? Their sign-in, chat links, allow-list entries and pairing "
        f"approvals go, and the agents they own become yours. --preview lists each. {OWNER_CHANGE_WARNING}"))

    invites = commands.add_parser("invites", parents=[connection],
                                  help="list, resend, correct or revoke invitations, or give chat access now",
                                  description=(
        "List pending invitations with their inviter, resend one, correct its address, or revoke it. Members "
        "with people.invite manage their own pending invitations. Giving chat access requires unrestricted "
        "administrator credentials. Sending needs the Sunport's mail setup. The Sunport owner's waiting "
        "invitation is theirs alone. The result is JSON without a sign-up link."), epilog=(
        "examples:\n"
        "  oo people invites resend 6f1c2b3a-0000-4000-8000-000000000002\n"
        "  oo people invites email 6f1c2b3a-0000-4000-8000-000000000002 sam.lee@example.com\n"
        "  oo people invites revoke 6f1c2b3a-0000-4000-8000-000000000002\n"
        "  oo people invites chat-access 6f1c2b3a-0000-4000-8000-000000000002"))
    invite_commands = invites.add_subparsers(dest="invites_command")
    invite_commands.add_parser("list", parents=[connection], help="list pending invitations and who invited each person",
                               description="GET /api/v1/dashboard-invites. Administrators and people with "
                               "people.read:* see all pending invitations. Members with people.invite see their own. "
                               "For unrestricted administrators, mattermost_recovery lists accepted invitations whose Mattermost setup failed.")
    resend = invite_commands.add_parser("resend", parents=[connection], help="email the invitation again with a new link",
                                        description=(
        "Email a pending invitation with a new link. For an accepted invitation listed under mattermost_recovery, "
        "an unrestricted administrator retries Mattermost setup and requests a password reset email without a new "
        "registration. It calls POST /api/v1/dashboard-invites/INVITE_ID/resend."))
    readdress = invite_commands.add_parser("email", parents=[connection], help="send the invitation to a corrected address",
                                           description=(
        "Send the invitation to a corrected address: a new link goes there, and the old link stops working. The "
        "new invitation keeps the role, agents and person; its ID is new (replaced_invite_id names the old one). "
        "An address belonging to someone removed from the Sunport returns person_removed. "
        "It calls PUT /api/v1/dashboard-invites/INVITE_ID/email."))
    revoke = invite_commands.add_parser("revoke", parents=[connection], help="revoke the invitation; its link stops working",
                                        description=(
        "Revoke the invitation: its link stops working. It calls POST /api/v1/dashboard-invites/INVITE_ID/revoke."))
    chat_access = invite_commands.add_parser("chat-access", parents=[connection],
                                             help="give an invited person whose chat accounts are linked chat access now",
                                             description=(
        "Give the invitation's person, whose chat accounts are linked but who never registered, what registering "
        "would: a login without a password under the invitation's address, with its role, agents, team and "
        "permissions. Until then the agents give them no tools in chat (Read-only in chat in Users); their next "
        "message works with them, and they can open the dashboard later with an emailed code. The invitation is "
        "accepted. A person with no chat account linked gets it when they register (no_chat_accounts). It calls "
        "POST /api/v1/dashboard-invites/INVITE_ID/chat-access."))
    for command in (resend, readdress, revoke, chat_access):
        command.add_argument("invite", metavar="INVITE_ID", help=INVITE_ID)
    # It makes a login, an administrator's for an administrator's invitation, which the CLI can't tell without a read.
    confirm.risky(chat_access, "Give the person of the invitation {invite} what registering would, now? An "
                  "administrator's invitation makes them an administrator.")
    readdress.add_argument("email", help="the corrected address")

    chats = commands.add_parser("chats", parents=[connection], help="the chat accounts the Sunport saw, and whose they are",
                                description=(
        "A person's Telegram, Mattermost and Slack accounts are links to that person: their limits apply to the "
        "accounts, the accounts' usage shows under them, and the bots of the agents they can use let them in. A "
        "person links their own with a code from oo profile link-code. These commands list the accounts the "
        "Sunport saw, and link one to a person or unlink it, as a person's Chats section and Link to a person "
        "do. Listing needs people.read on everyone; linking and unlinking change the person. " + UNRESTRICTED),
                                epilog=(
        "examples:\n"
        "  oo people chats list --query linked=unlinked\n"
        "  oo people chats list --query linked=unlinked --query admitted=true\n"
        "  oo people chats link 6f1c2b3a-0000-4000-8000-000000000003 telegram:123456789\n"
        "  oo people chats link-many telegram:123456789=6f1c2b3a-0000-4000-8000-000000000003\n"
        "  oo people chats unlink 6f1c2b3a-0000-4000-8000-000000000003 telegram:123456789"))
    chat_commands = chats.add_subparsers(dest="chats_command")
    listing = chat_commands.add_parser("list", parents=[connection], help="the chat accounts the Sunport saw, newest first",
                                       description=(
        "Print the chat accounts that wrote to an agent, are in the Mattermost directory or wait for a bot's "
        "approval, most recently seen first, as JSON: each with its user_id (APP:ID), handle, name, where it was "
        "seen and the person it is linked to (person), or null. --query filters them: q=TEXT (a handle, name, ID "
        "or person's name), platform=APP, linked=linked or unlinked, employee_id=PERSON_ID (one person's), "
        "match_employee_id=PERSON_ID (Mattermost members with that person's email first), admitted=true (only "
        "accounts an agent's bot lets in, seen_in approved, or that wrote to an agent) and limit=N; truncated says "
        "more matched. Whose each account is, an administrator decides: a chat app's name or email can be anyone's, "
        "so nothing here says. It calls GET /api/v1/chat-accounts."))
    listing.add_argument("--query", action="append", metavar="NAME=VALUE")
    linking = chat_commands.add_parser("link", parents=[connection], help="link a chat account to a person",
                                       description=(
        "Link a chat account to a person, as Link to a person does: their limits and allowed models apply to it "
        "within a minute, its spend counts toward their limits, its past usage shows under them, and the bots of "
        "the agents they can use let it in. A Telegram ID is a number, not the @username; Mattermost's has 26 "
        "letters and digits; Slack's starts with U or W. An account another person holds is refused "
        "(identity_conflict): unlink it there first. To link an account to someone not here yet, invite them with "
        "their name (oo people invite EMAIL --name NAME) and link it to the employee_id the invitation prints. "
        "It calls POST /api/v1/employees/PERSON_ID/chat-accounts."), epilog=(
        "example:\n  oo people chats link 6f1c2b3a-0000-4000-8000-000000000003 telegram:123456789 --handle samlee"))
    many = chat_commands.add_parser("link-many", parents=[connection], help="link several chat accounts, each to its person",
                                    description=(
        "Link several chat accounts at once, each to its own person, as Link approved accounts in Users does: such as "
        "the ones oo people chats list --query admitted=true lists, once you know whose each is. Each links as oo "
        "people chats link does; one that can't (identity_conflict, held by someone else) leaves the others linked, "
        "and the answer says what happened to each, in order. It calls POST /api/v1/chat-accounts/links."),
                                    epilog=(
        "example:\n  oo people chats link-many telegram:123456789=6f1c2b3a-0000-4000-8000-000000000003 "
        "slack:U0123ABCD=6f1c2b3a-0000-4000-8000-000000000004"))
    many.add_argument("links", nargs="+", metavar="APP:ID=PERSON_ID", type=chat_link,
                      help="a chat account and its person's ID; repeat for more")
    matching = chat_commands.add_parser("email-matches", parents=[connection],
                                        help="Mattermost accounts linked to nobody whose Mattermost email is a person's",
                                        description=(
        "The Mattermost members linked to nobody whose email their Mattermost server proves (from its sign-in "
        "service, verified there, or on a server that requires verifying emails) is the login or contact email of "
        "exactly one person here who has no Mattermost account yet: "
        "each with that person, never the email. As Users' Chat accounts linked to nobody offers them. The emails come "
        "from the Mattermost identity sync, which an administrator runs on the Sunport. It calls GET "
        "/api/v1/chat-accounts/email-matches."))
    matching.add_argument("--agent", help="limit matches to people who can chat with an agent you administer, by ID")
    by_email = chat_commands.add_parser("link-by-email", parents=[connection],
                                        help="link Mattermost accounts to the people whose email they have",
                                        description=(
        "Link Mattermost members, each to the person oo people chats email-matches showed with it, as Link them in "
        "Users does: only a pair that still matches links (match_changed when the email is someone else's now, "
        "no_email_match when it matches nobody). Each links as oo people chats link does, and nothing a bot lets the "
        "account do today is taken away. It calls POST /api/v1/chat-accounts/email-matches."), epilog=(
        "example:\n  oo people chats email-matches\n"
        "  oo people chats link-by-email k3j2h1g9f8d7s6a5p4o3i2u1y0=6f1c2b3a-0000-4000-8000-000000000004"))
    by_email.add_argument("--agent", help="the agent you administer, by ID, as passed to email-matches")
    by_email.add_argument("matches", nargs="+", metavar="MATTERMOST_ID=PERSON_ID", type=email_match,
                          help="a Mattermost user ID and its person's ID from oo people chats email-matches; "
                               "repeat for more")
    unlinking = chat_commands.add_parser("unlink", parents=[connection], help="unlink a chat account from a person",
                                         description=(
        "Unlink a chat account from a person: their limits stop applying to it within a minute, bots that let it "
        "in for them stop letting it in, and its usage shows on its own instead of under them. It calls DELETE "
        "/api/v1/employees/PERSON_ID/chat-accounts/APP/ID."))
    for command in (linking, unlinking):
        command.add_argument("person", metavar="PERSON_ID", help=PERSON_ID)
        command.add_argument("account", metavar="APP:ID", type=chat_account, help=CHAT_ACCOUNT)
    confirm.risky(unlinking, lambda args: f"Unlink the chat account {':'.join(args.account)} from the person {args.person}?")
    linking.add_argument("--handle", help="its @handle, if you know it")
    linking.add_argument("--display-name", metavar="NAME", help="its own display name, if you know it")

    moves = commands.add_parser("moves", parents=[connection], help="chat accounts that a /link code asks to move",
                                description=(
        "A /link code sent from an account that a person without a sign-in holds doesn't link it: it asks to move "
        "the account, and waits here for an administrator. Approving moves it, with its usage and limits, to the "
        "person whose code asked, while they still have an active sign-in (dashboard_account_required); a person "
        "without a sign-in left with no chat account, sign-in or invitation is retired. An account that a person "
        "with a sign-in holds is never moved this way (identity_conflict). Listing needs people.read on everyone; "
        "deciding changes the people. " + UNRESTRICTED), epilog=(
        "examples:\n"
        "  oo people moves list\n"
        "  oo people moves decide 6f1c2b3a-0000-4000-8000-000000000006 --decision approve"))
    move_commands = moves.add_subparsers(dest="moves_command")
    waiting = move_commands.add_parser("list", parents=[connection], help="the moves that wait for a decision",
                                       description=(
        "Print the moves that wait as JSON: each with its id, the account, the person who holds it (from) and the "
        "person whose code asked for it (to). --query employee_id=PERSON_ID lists one person's. It calls GET "
        "/api/v1/chat-account-moves."))
    waiting.add_argument("--query", action="append", metavar="NAME=VALUE")
    deciding = move_commands.add_parser("decide", parents=[connection], help="approve or refuse a move",
                                        description=(
        "Approve a move, which moves the account, or refuse it, which leaves it where it is. It calls POST "
        "/api/v1/chat-account-moves/MOVE_ID/decision."))
    deciding.add_argument("move", metavar="MOVE_ID", help="the move's ID: id in oo people moves list")
    deciding.add_argument("--decision", choices=("approve", "refuse"), required=True)

    requests = commands.add_parser("requests", parents=[connection], help="people who asked an agent's bot for access",
                                   description=(
        "Someone the Sunport doesn't know who writes to an agent's bot gets one private link from it to ask for "
        "access. What they send waits here 14 days for an administrator: their name and email, confirmed with an "
        "emailed code or by their sign-in, or not; the chat account they wrote from, as its app named it; and the "
        "agent. Nobody becomes a person before it is approved. Approving makes the person, or takes the one the "
        "request names (whose chat account it is, who signed in, or whose confirmed email it is), gives them a login "
        "without a password when they have none, the agents (the one they wrote to without --agent) or the "
        "administrator role, and links the chat account: chat works without signing in. An email nobody confirmed "
        "that is someone's here links to them only with --person (email_not_confirmed). Declining lets nobody in, "
        "and that account can't ask for that agent again for 14 days. " + UNRESTRICTED), epilog=(
        "examples:\n"
        "  oo people requests list\n"
        "  oo people requests approve 6f1c2b3a-0000-4000-8000-000000000007\n"
        "  oo people requests approve 6f1c2b3a-0000-4000-8000-000000000007 --agent nova --agent vega:manage --email\n"
        "  oo people requests approve 6f1c2b3a-0000-4000-8000-000000000007 --admin --yes\n"
        "  oo people requests decline 6f1c2b3a-0000-4000-8000-000000000007"))
    request_commands = requests.add_subparsers(dest="requests_command")
    listed = request_commands.add_parser("list", parents=[connection], help="the requests that wait for an administrator",
                                         description=(
        "Print the requests that wait as JSON, newest first: each with its id, the agent, the chat account, the name "
        "and email sent, whether the email was confirmed, and the person it names (person, with via: chat_account, "
        "sign_in or email). --all adds the ones decided or expired lately. It calls GET /api/v1/access-requests."))
    listed.add_argument("--all", action="store_true", help="also the requests decided or expired lately")
    approving = request_commands.add_parser("approve", parents=[connection], help="let them in",
                                            description=(
        "Let them in, as a user with the agents given or as an administrator, who uses every agent. It calls POST "
        "/api/v1/access-requests/REQUEST_ID/approve and prints the request, the person, the login and the agents."))
    approving.add_argument("request", metavar="REQUEST_ID", help=REQUEST_ID)
    approving.add_argument("--admin", action="store_true", help="make them a Sunport administrator")
    approving.add_argument("--agent", action="append", metavar="AGENT[:LEVEL]", type=agent_access,
                           help="an agent a user gets, at chat; :manage also everything done with it but its server, "
                                ":full its server too (:settings is :manage); the agent they wrote to without any")
    approving.add_argument("--email", action="store_true", help="email them that they're in, with where they sign in")
    approving.add_argument("--person", metavar="PERSON_ID",
                           help="the person whose unconfirmed email the request names: your word that the account is "
                                "theirs")
    confirm.risky(approving, lambda args: f"Make the person who sent {args.request} an administrator?" if args.admin
                  else None)
    declining = request_commands.add_parser("decline", parents=[connection], help="let nobody in",
                                            description=(
        "Decline the request: nobody is let in, and that chat account can't ask for that agent again for 14 days. "
        "It calls POST /api/v1/access-requests/REQUEST_ID/decline."))
    declining.add_argument("request", metavar="REQUEST_ID", help=REQUEST_ID)

    giving = commands.add_parser("chat-access", parents=[connection],
                                 help="give a chat-only person a sign-in, and agents or the administrator role",
                                 description=(
        "Give a chat-only person what an access request's approval would, as Give chat access in Users does: someone "
        "whose chat account is linked to a person with no sign-in and no invitation (--person), or linked to nobody "
        "(--account, with --name for the person it makes). Until then the agents give them no tools in chat. They get "
        "a login without a password under --email (or the person's contact email), the agents given (the ones their "
        "account wrote to lately without --agent) or the administrator role with --admin, and the account linked. "
        "Their next message works with the agents, and they can open the dashboard later with an emailed code. An "
        "address nobody confirmed goes only as the person it vouches for, named with --person: one that is someone "
        "else's here, or a new one for a person with no sign-in (email_not_confirmed). A person with an invitation "
        "takes oo people invites chat-access (invite_pending). It asks first. " + UNRESTRICTED +
        " It calls POST /api/v1/chat-access."), epilog=(
        "examples:\n"
        "  oo people chat-access --account telegram:123456789 --name 'Sam Lee' --email sam.lee@example.com --yes\n"
        "  oo people chat-access --person 6f1c2b3a-0000-4000-8000-000000000003 --email sam.lee@example.com "
        "--agent nova --yes\n"
        "  oo people chat-access --person 6f1c2b3a-0000-4000-8000-000000000003 --admin --yes"))
    giving.add_argument("--person", metavar="PERSON_ID",
                        help="the person: the chat account's, or the one whose email an unconfirmed address is")
    giving.add_argument("--account", metavar="APP:ID", type=chat_account, help=CHAT_ACCOUNT)
    giving.add_argument("--name", help="the name of the person it makes, for an account linked to nobody")
    giving.add_argument("--email", help="the address they sign in with; without, the person's contact email")
    giving.add_argument("--admin", action="store_true", help="make them a Sunport administrator")
    giving.add_argument("--agent", action="append", metavar="AGENT[:LEVEL]", type=agent_access,
                        help="an agent a user gets, at chat; :manage also everything done with it but its server, "
                             ":full its server too (:settings is :manage); the agents their account wrote to lately "
                             "without any")
    def confirm_chat_access(args):
        account = ':'.join(args.account) if isinstance(args.account, tuple) else args.account
        target = args.person or account or 'them'
        return f"Make {target} an administrator?" if args.admin else f"Give {target} a sign-in now?"

    confirm.risky(giving, confirm_chat_access)

    limits = commands.add_parser("limits", parents=[connection], help="a person's spending caps, models and access",
                                 description=(
        "A person's limits, as Limits on their page shows and changes them: spending caps on their model requests "
        "per day, week and month in US dollars, caps for single models, the models they may use, and whether their "
        "requests are blocked. "
        "They cover every account of theirs, whichever names them. Reading needs billing.read; changing them "
        "needs billing.write and is an administrator's, as on their page (admin_required). A chat account no person holds has none (chat_account_not_linked): link it first "
        "(oo people chats link)."), epilog=(
        "examples:\n"
        "  oo people limits get\n"
        "  oo people limits get telegram:123456789\n"
        "  oo people limits set telegram:123456789 --daily 5 --monthly 50\n"
        "  oo people limits set telegram:123456789 --model-cap MODEL monthly 50\n"
        "  oo people limits set webchat:6f1c2b3a-0000-4000-8000-000000000004 --models MODEL,MODEL\n"
        "  oo people limits set telegram:123456789 --block\n"
        "  oo people limits clear telegram:123456789\n"
        "  oo people limits new-people set --monthly 100"))
    limit_commands = limits.add_subparsers(dest="limits_command")
    getting = limit_commands.add_parser("get", parents=[connection], help="show a person's limits",
                                        description=(
        "Print your own limits, what was spent so far in each cap's window (window_spends) and when each window "
        "starts again (resets_at), as JSON. The day starts at 00:00 UTC, the week on Monday at 00:00 UTC and the "
        "month on the 1st at 00:00 UTC. With billing.read you can name an account to see its limits. limits is null "
        "when no caps or restrictions are set. model_budgets_usd holds caps for single models, and model_spends what "
        "each capped model has cost in the same windows. It calls GET /api/v1/user-limits/ACCOUNT, with me as the "
        "default account."))
    getting.add_argument("account", metavar="ACCOUNT", nargs="?", default="me",
                         help=f"me for your own limits (the default), or {LIMITS_ACCOUNT}")
    setting = limit_commands.add_parser("set", parents=[connection], help="change a person's caps, models or access",
                                        description=(
        "Change what you give and keep the rest, as saving the Limits card does: --daily, --weekly and --monthly "
        "set a cap in US dollars, or none removes it; requests stop once the spend in that period reaches it, until "
        "the period starts again: the day at 00:00 UTC, the week on Monday at 00:00 UTC, the month on the 1st at "
        "00:00 UTC. --models allows only those models; --all-models allows every "
        "model, including ones added later. --model-cap caps one model by itself, inside their overall caps: "
        "requests to that model stop once what it has cost them in that period reaches the cap, and their other "
        "models keep working; none removes the cap, and it can be given more than once. A model with a cap has to be "
        "one they may use (model_budget_not_allowed). --clear-model-caps removes every model cap. --block stops all "
        "their model requests, whatever the caps; --unblock allows them again. It takes effect within 30 seconds. It "
        "calls PUT /api/v1/user-limits/ACCOUNT, after reading the current caps when you change one, and prints the "
        "limits."))
    for option, period in CAPS.items():
        # Left out, a cap stays as it is; none removes it.
        setting.add_argument(f"--{option}", dest=f"cap_{period}", type=cap, metavar="USD", default=argparse.SUPPRESS,
                             help=f"the {option} cap in US dollars, or none")
    setting.add_argument("--model-cap", dest="model_caps", action="append", nargs=3, metavar=("MODEL", "PERIOD", "USD"),
                         help="a cap for one model: its period (daily, weekly or monthly) and US dollars, or none; "
                              "can be given more than once")
    setting.add_argument("--clear-model-caps", action="store_true", help="remove every model cap")
    models = setting.add_mutually_exclusive_group()
    models.add_argument("--models", metavar="MODEL,MODEL", type=model_list, help="allow only these models, separated by commas")
    models.add_argument("--all-models", action="store_true", help="allow every model")
    access = setting.add_mutually_exclusive_group()
    access.add_argument("--block", dest="active", action="store_const", const=False, help="stop all their model requests")
    access.add_argument("--unblock", dest="active", action="store_const", const=True, help="allow their model requests again")
    clearing = limit_commands.add_parser("clear", parents=[connection], help="remove all of a person's limits",
                                         description=(
        "Remove all of the person's limits, as Clear all limits does. It calls DELETE /api/v1/user-limits/ACCOUNT."))
    for command in (setting, clearing):
        command.add_argument("account", metavar="ACCOUNT", help=LIMITS_ACCOUNT)

    new_people = limit_commands.add_parser("new-people", parents=[connection],
                                           help="the default monthly limit for new people", description=(
        "The default monthly limit for new people, as Settings > Billing shows and changes it: someone new starts with "
        "a monthly cap of this many US dollars when they get their first sign-in or linked chat account, whoever "
        "invited them, before they can make a model request. Someone who already has limits keeps them, and "
        "administrators start with none. Setting it changes no one who is already here, and changing or clearing it "
        "later changes no one's limits: change a person's own with oo people limits set. Reading needs billing.read; "
        "changing it needs billing.write and is an administrator's (admin_required)."), epilog=(
        "examples:\n"
        "  oo people limits new-people get\n"
        "  oo people limits new-people set --monthly 100\n"
        "  oo people limits new-people clear"))
    new_people_commands = new_people.add_subparsers(dest="new_people_command")
    new_people_commands.add_parser("get", parents=[connection], help="show the default monthly limit for new people",
                                   description=(
        "Print it as JSON: monthly_usd in US dollars, null while there is none, and who changed it last and when "
        "(changed_by, changed_at). It calls GET /api/v1/user-limits/new-people."))
    new_people_commands.add_parser("set", parents=[connection], help="set the default monthly limit for new people",
                                   description=(
        "Set it: from now on, someone new starts with a monthly cap of --monthly US dollars. It calls PUT "
        "/api/v1/user-limits/new-people and prints it.")).add_argument(
        "--monthly", type=dollars, metavar="USD", required=True, help="the monthly cap in US dollars")
    new_people_commands.add_parser("clear", parents=[connection],
                                   help="clear the default monthly limit for new people: someone new starts with none",
                                   description=(
        "Clear it: from now on, someone new starts with no monthly cap. Whoever started with it keeps it. It calls "
        "DELETE /api/v1/user-limits/new-people."))


def _invite_parser(commands, connection) -> None:
    inviting = commands.add_parser("invite", parents=[connection],
                                   help="invite someone by email, with the agents, team and permissions they get",
                                   description=(
        "Invite someone by email, as Users > Invite does: they get an email with a sign-up link, which "
        "works once and expires. A user can use the agents --agents names as soon as they sign up, at "
        "--level: chat (the default) sees an agent, chats with it and works with the files in its workspace folder; "
        "manage also does everything with it but use its server, as Manage does; full also uses its server, as "
        "administrators do (settings, its older name, is manage). Each agent must be active. An admin uses every agent, so an admin "
        "invitation names none. --team puts them in a team when they register, so a user holds its "
        "permissions from their first sign-in (oo teams). --permission ACTION:RESOURCE gives a user an exact "
        "permission, and --deny-permission an exact deny, as oo permissions add does once they are here. "
        "--apps lets a user sign in to hosted apps (oo apps list) besides those "
        "everyone signs in to. In an app that keeps its own accounts, such as Mattermost, their account is made "
        "now, and the invitation's email waits for it, to carry its address, login and temporary password: the "
        "invitation then prints delivery_status waiting. Passwords not included in the email wait under Profile > Services. "
        "--language writes its email in English (en, the default), "
        "Russian (ru), Spanish (es), German (de) or Japanese (ja): Clem uses the language of the person who asked it, "
        "and sending it again keeps it. --monthly gives a user a monthly limit in US dollars, which they start with "
        "when they register instead of the default monthly limit for new people (oo people limits new-people); "
        "naming one takes an administrator with billing.write. An administrator can replace a pending invitation. "
        "A member granted "
        "people.invite can invite a new user, with Chat on non-Clem agents and hosted apps they can grant. "
        "An agent's administrators can invite a new user with Chat on that agent and exact services.use permissions "
        "on its routes, and a service VM's administrators (hosts.vm.admin on exactly vms/NAME), or those of the agent it "
        "was made for (oo vm for-agent), with those on its routes. "
        "An agent can't invite: it asks the person it is talking with, in their own direct chat, who gets a card and whose yes "
        "sends it as theirs, or the administrators where that person may not. It asks for --agents one agent (itself "
        "without it) at chat, with --name, --language (that person's without it) and --apps mattermost for a Mattermost account; exit 3 "
        "means it was asked. "
        "Members use oo people invites to manage their own pending invitations. Sending needs the Sunport's "
        "mail setup. It calls POST /api/v1/dashboard-invites and "
        "prints the invitation as JSON, with its agents, team and permissions; never its link."), epilog=(
        "examples:\n"
        "  oo people invite sam@example.com --agents nova,vega\n"
        "  oo people invite sam@example.com --team Sales --permission billing.read:*\n"
        "  oo people invite sam@example.com --name \"Sam Lee\" --agents nova --level manage\n"
        "  oo people invite sam@example.com --apps APP_ID\n"
        "  oo people invite sam@example.com --name \"Sam Lee\" --apps mattermost\n"
        "  oo people invite sam@example.com --language ru\n"
        "  oo people invite sam@example.com --monthly 250\n"
        "  oo people invite ops@example.com --role admin"))
    inviting.add_argument("email", help="their email address, which they sign in with")
    inviting.add_argument("--role", choices=("user", "admin"), default="user", help="user (the default) or admin")
    inviting.add_argument("--name", metavar="NAME",
                          help="their name, if you know it; otherwise they enter it when they sign up")
    inviting.add_argument("--agents", metavar="ID,ID", type=agent_ids,
                          help="the agents a user can use, by ID from oo agents list, separated by commas")
    inviting.add_argument("--level", choices=("chat", "manage", "full", "settings"), default="chat",
                          help="what they can do with those agents: chat (the default), manage or full; settings is "
                               "manage")
    inviting.add_argument("--apps", metavar="APP_ID,APP_ID", type=app_ids,
                          help="hosted apps a user may sign in to, by ID from oo apps list, or mattermost, separated by commas")
    inviting.add_argument("--team", metavar="TEAM", help="the team they join when they register, by name or ID")
    inviting.add_argument("--permission", action="append", metavar="ACTION:RESOURCE",
                          help="an exact permission a user holds once they register; repeatable")
    inviting.add_argument("--deny-permission", action="append", metavar="ACTION:RESOURCE",
                          help="an exact deny a user holds once they register; repeatable")
    inviting.add_argument("--language", choices=person_access.LANGUAGES,
                          help="the language of the invitation's email: en (the default), ru, es, de or ja")
    person_access.asked_in_option(inviting)
    inviting.add_argument("--monthly", type=dollars, metavar="USD",
                          help="a user's monthly limit in US dollars, instead of the default for new people")


def agent_access(value: str) -> dict:
    """AGENT or AGENT:LEVEL, as an approval gives it: chat, manage or full, and settings, manage's older name."""
    agent, _, level = value.partition(":")
    if not agent or level not in ("", "chat", "manage", "full", "settings"):
        raise argparse.ArgumentTypeError("give an agent ID, or AGENT:manage or AGENT:full")
    return {"id": agent, "level": level or "chat"}


def app_ids(value: str) -> list[str]:
    apps = [app.strip() for app in value.split(",") if app.strip()]
    if not apps or not all(app == MATTERMOST or re.fullmatch(r"app-[a-z0-9]{8,32}", app) for app in apps):
        raise argparse.ArgumentTypeError("one or more app IDs from oo apps list, such as app-…, or mattermost, separated by commas")
    return apps


def agent_ids(value: str) -> list[str]:
    agents = [agent.strip() for agent in value.split(",") if agent.strip()]
    if not agents:
        raise argparse.ArgumentTypeError("one or more agent IDs, separated by commas")
    return agents


def model_list(value: str) -> list[str]:
    models = [model.strip() for model in value.split(",") if model.strip()]
    if not models:
        raise argparse.ArgumentTypeError("one or more models, separated by commas")
    return models


def mattermost_id(value: str) -> str:
    """A Mattermost user ID: 26 letters and digits."""
    found = value.strip().lower()
    if len(found) != 26 or not found.isalnum() or not found.isascii():
        raise argparse.ArgumentTypeError("a Mattermost user ID is 26 letters and digits")
    return found


def chat_account(value: str) -> tuple[str, str]:
    app, _, account = value.partition(":")
    if app not in CHAT_APP_IDS or not account.strip():
        raise argparse.ArgumentTypeError("a chat account as APP:ID")
    return app, account.strip()


def email_match(value: str) -> tuple[str, str]:
    """A Mattermost member and the person their email matched, as MATTERMOST_ID=PERSON_ID."""
    member, _, person = value.partition("=")
    if not person.strip():
        raise argparse.ArgumentTypeError("a Mattermost user ID and its person as MATTERMOST_ID=PERSON_ID")
    return mattermost_id(member), person.strip()


def chat_link(value: str) -> tuple[str, str, str]:
    """A chat account and the person it is linked to, as APP:ID=PERSON_ID."""
    account, _, person = value.rpartition("=")
    if not person.strip():
        raise argparse.ArgumentTypeError("a chat account and its person as APP:ID=PERSON_ID")
    return (*chat_account(account), person.strip())


def cap(value: str) -> float | None:
    """A cap in US dollars, 0 or more, as the Limits card takes it; none removes it."""
    if value.strip().lower() == "none":
        return None
    try:
        dollars = float(value)
    except ValueError:
        dollars = math.nan
    if not math.isfinite(dollars) or dollars < 0:
        raise argparse.ArgumentTypeError("an amount of 0 or more, or none")
    return dollars


def dollars(value: str) -> float:
    """An amount in US dollars, 0 or more."""
    amount = cap(value)
    if amount is None:
        raise argparse.ArgumentTypeError("an amount of 0 or more")
    return amount


COMMANDS = {"invite", "find", "update", "agents", "role", "disable", "enable", "sign-in-link", "relink", "delete-login",
            "remove", "invites", "chats", "moves", "requests", "chat-access", "limits"}


def run(args, credential) -> int:
    def request(method: str, path: str, body: dict | None = None, queries: tuple = ()) -> int:
        return transport.run_request(transport.Request(method=method, path="/api/v1" + path, json_value=body,
                                                       queries=queries, base_url=credential.origin,
                                                       token=credential.token))

    command = args.resource_command
    if command == "invite":
        return invite(args, credential)
    if command == "find":
        found = api_access.people_named(api_access.Client(credential), args.person)
        if not found:
            raise api_access.nobody()
        print(dumps({"people": [
            {"id": person["id"], "person": person.get("employee_id"), "name": person.get("display_name"),
             **({"email": person["email"]} if person.get("email") else {})} for person in found]}))
        return 0
    if command == "update":
        if args.name is None and args.email is None and not args.no_email:
            raise CliError("nothing_to_change", "Give --name, --email or --no-email.")
        body = {**({"full_name": args.name} if args.name is not None else {}),
                **({"email": None} if args.no_email else {"email": args.email} if args.email is not None else {})}
        return request("PATCH", f"/employees/{_id(args.person)}", body)
    if command == "agents":
        return request("GET", f"/people/{_id(args.person)}/agents")
    if command == "remove":
        path = f"/people/{_id(args.person)}/removal"
        return request("GET", path) if args.preview else request("POST", path, {})
    if command in {"role", "disable", "enable", "relink", "delete-login"}:
        login = f"/dashboard-accounts/{_id(args.login)}"
        if command in {"role", "disable"} and args.preview:
            return request("GET", login)
        if command == "role":
            return request("PUT", login + "/role", {"role": args.role})
        if command == "relink":
            return request("PUT", login + "/employee", {"employee_id": args.person})
        if command == "delete-login":
            if not args.yes:
                count = api_access.Client(credential).call("GET", login).get("device_sign_ins")
                if type(count) is not int or count < 0:
                    raise CliError("invalid_response", "The API did not give a device sign-in count.")
                sign_ins = "device sign-in" if count == 1 else "device sign-ins"
                question = DELETE_LOGIN_QUESTION.format(login=args.login)
                args.risky_change = lambda _: f"{question} This will unlink {count} {sign_ins}."
                confirm.ask(args)
            return request("DELETE", login)
        return request("PUT", login + "/status", {"status": args.status})
    if command == "sign-in-link":
        return request("POST", f"/employees/{_id(args.person)}/password-reset", {})
    if command == "invites":
        if args.invites_command == "list":
            return request("GET", "/dashboard-invites")
        path = f"/dashboard-invites/{_id(args.invite)}/{args.invites_command}"
        if args.invites_command == "email":
            return request("PUT", path, {"email": args.email})
        return request("POST", path, {})
    if command == "chats":
        if args.chats_command == "list":
            return request("GET", "/chat-accounts", queries=tuple(args.query or ()))
        if args.chats_command == "email-matches":
            return request("GET", "/chat-accounts/email-matches", queries=(f"agent={args.agent}",) if args.agent else ())
        if args.chats_command == "link-by-email":
            return request("POST", "/chat-accounts/email-matches", {"matches": [
                {"platform_user_id": member, "employee_id": person} for member, person in args.matches],
                **({"agent": args.agent} if args.agent else {})})
        if args.chats_command == "link-many":
            return request("POST", "/chat-accounts/links", {"links": [
                {"platform": app, "platform_user_id": account, "employee_id": person} for app, account, person in args.links]})
        app, account = args.account
        path = f"/employees/{_id(args.person)}/chat-accounts"
        if args.chats_command == "unlink":
            return request("DELETE", f"{path}/{app}/{_id(account)}")
        return request("POST", path, {"platform": app, "platform_user_id": account,
                                      **({"handle": args.handle} if args.handle else {}),
                                      **({"display_name": args.display_name} if args.display_name else {})})
    if command == "chat-access":
        if not args.person and not args.account:
            raise CliError("invalid_arguments", "Name the person (--person) or the chat account (--account).")
        return request("POST", "/chat-access", {**({"person": args.person} if args.person else {}),
                                               **({"platform": args.account[0], "platform_user_id": args.account[1]}
                                                  if args.account else {}),
                                               **({"name": args.name} if args.name else {}),
                                               **({"email": args.email} if args.email else {}),
                                               "role": "admin" if args.admin else "user",
                                               **({"agents": args.agent} if args.agent else {})})
    if command == "requests":
        if args.requests_command == "list":
            return request("GET", "/access-requests", queries=("all=true",) if args.all else ())
        path = f"/access-requests/{_id(args.request)}"
        if args.requests_command == "decline":
            return request("POST", path + "/decline", {})
        return request("POST", path + "/approve", {"role": "admin" if args.admin else "user",
                                                   **({"agents": args.agent} if args.agent else {}),
                                                   **({"email": True} if args.email else {}),
                                                   **({"person": args.person} if args.person else {})})
    if command == "moves":
        if args.moves_command == "list":
            return request("GET", "/chat-account-moves", queries=tuple(args.query or ()))
        return request("POST", f"/chat-account-moves/{_id(args.move)}/decision", {"decision": args.decision})
    if args.limits_command == "new-people":
        path = "/user-limits/new-people"
        if args.new_people_command == "set":
            return request("PUT", path, {"monthly_usd": args.monthly})
        return request("DELETE" if args.new_people_command == "clear" else "GET", path)
    path = f"/user-limits/{_id(args.account)}"
    if args.limits_command == "get":
        return request("GET", path)
    if args.limits_command == "clear":
        return request("DELETE", path)
    return request("PUT", path, limits_change(args, api_access.Client(credential), path))


def model_caps_given(values) -> dict[str, dict[str, float | None]]:
    """--model-cap MODEL PERIOD USD, as {model: {window: dollars, or None to remove it}}."""
    given: dict[str, dict[str, float | None]] = {}
    for model, period, dollars in values or ():
        if period not in CAPS:
            raise CliError("invalid_model_cap", f"Give the period of {model}'s cap as daily, weekly or monthly, not {period}.")
        try:
            given.setdefault(model, {})[CAPS[period]] = cap(dollars)
        except argparse.ArgumentTypeError as error:
            raise CliError("invalid_model_cap", f"The cap for {model} is {error}.") from None
    return given


def limits_change(args, client, path: str) -> dict:
    """What saving the Limits card sends: the caps as they are with these changed, and the models and access given."""
    caps = {period: getattr(args, f"cap_{period}") for period in CAPS.values() if hasattr(args, f"cap_{period}")}
    model_caps = model_caps_given(args.model_caps)
    body = {**({"allowed_models": args.models} if args.models else {"allowed_models": []} if args.all_models else {}),
            **({"active": args.active} if args.active is not None else {})}
    if args.clear_model_caps and model_caps:
        raise CliError("conflicting_model_caps", "Give --model-cap or --clear-model-caps, not both.")
    if not caps and not model_caps and not args.clear_model_caps and not body:
        raise CliError("nothing_to_change", "Give a cap, --model-cap, --clear-model-caps, --models, --all-models, "
                       "--block or --unblock.")
    if caps or model_caps:
        # The API replaces all the caps at once: keep those this command doesn't name.
        current = client.call("GET", path).get("limits") or {}
    if caps:
        budgets = dict(current.get("budgets_usd") or {})
        for period, dollars in caps.items():
            if dollars is None:
                budgets.pop(period, None)
            else:
                budgets[period] = dollars
        body["budgets_usd"] = budgets
    if args.clear_model_caps:
        body["model_budgets_usd"] = None
    elif model_caps:
        by_model = {model: dict(windows) for model, windows in (current.get("model_budgets_usd") or {}).items()}
        for model, windows in model_caps.items():
            for period, dollars in windows.items():
                if dollars is None:
                    by_model.get(model, {}).pop(period, None)
                else:
                    by_model.setdefault(model, {})[period] = dollars
        body["model_budgets_usd"] = {model: windows for model, windows in by_model.items() if windows}
    return body


def invite(args, credential) -> int:
    """Invite someone as Users > Invite does, with the agents, team and permissions they get. An agent asks the person it is
    talking with to."""
    client = api_access.Client(credential)
    try:
        return _invite(client, args, credential)
    except transport.RequestFailure as exc:
        if not api_access.given_by_people(client, exc):
            raise
        asked = _invite_askable(client, args)
        return person_access.ask_for_another(args, exc, args.email, asked, _invite_words(args, asked), {
            **({"name": args.name} if args.name else {}), **({"language": args.language} if args.language else {}),
            **({"mattermost": True} if args.apps else {})})


def _invite_askable(client, args) -> list | None:
    """What an agent asks for with an invitation: Chat with one agent, itself unless it names another. None for more."""
    if args.role != "user" or args.level != "chat" or args.team or args.permission or args.deny_permission \
            or args.monthly is not None or args.apps not in (None, [MATTERMOST]):
        return None
    return api_access.chat_on(client, args.agents or [str((client.me().get("principal") or {}).get("id"))])


def _invite_words(args, asked: list | None) -> str:
    """The invitation as a person would ask Clem for it, with the agent ASKED for where none was named."""
    agents = args.agents or sorted({one["resource"].removeprefix("agents/") for one in asked or ()})
    more = [*(f"{args.level} on {agent}" for agent in agents), *([f"role {args.role}"] if args.role != "user" else []),
            *([f"team {args.team}"] if args.team else []), *(args.permission or ()),
            *(f"no {denied}" for denied in args.deny_permission or ()), *(f"app {app}" for app in args.apps or ()),
            *([f"${args.monthly:g} a month"] if args.monthly is not None else []),
            *([f"its email in {args.language}"] if args.language else [])]
    return f"Invite {args.name + ' ' if args.name else ''}{args.email}{' with ' + ', '.join(more) if more else ''}"


def _app_ids(client, names: list[str]) -> list[str]:
    """--apps as IDs: Mattermost may be named instead."""
    if MATTERMOST not in names:
        return names
    found = [app["id"] for app in client.call("GET", "/hosted-apps").get("apps") or () if app.get("app") == MATTERMOST]
    if len(found) == 1:
        return [found[0] if name == MATTERMOST else name for name in names]
    if api_access.by_agent(client):
        # One it can't see may be here all the same: the person who is asked sees which it is.
        raise transport.RequestFailure("api_forbidden", details={"body": {"error": "user_credential_required"}})
    raise CliError("mattermost_not_found", "This Sunport has several Mattermost apps: give one's ID from oo apps list." if found
                   else "This Sunport has no Mattermost app that you can see (oo apps list).")


def _invite(client, args, credential) -> int:
    permissions = [{**api_access.exact_permission(value), "effect": "allow"} for value in args.permission or ()] + \
        [{**api_access.exact_permission(value), "effect": "deny"} for value in args.deny_permission or ()]
    team = teams.team_id(client, args.team) if args.team else None
    body = {"email": args.email, "role": args.role, **({"full_name": args.name} if args.name else {}),
            **({"agents": [{"id": agent, "level": args.level} for agent in args.agents]} if args.agents else {}),
            **({"apps": _app_ids(client, args.apps)} if args.apps else {}),
            **({"language": args.language} if args.language else {}),
            **({"monthly_usd": args.monthly} if args.monthly is not None else {}),
            # Under the names every Sunport accepts, as oo keys create sends them.
            **({"team_id": team} if team else {}), **({"permissions": api_access._sent(permissions)} if permissions else {})}
    return transport.run_request(transport.Request(method="POST", path="/api/v1/dashboard-invites", json_value=body,
                                                   base_url=credential.origin, token=credential.token))


def _id(value: str) -> str:
    return quote(value, safe="")
