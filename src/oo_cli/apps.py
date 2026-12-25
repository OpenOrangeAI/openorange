"""Hosted apps: an app such as Forgejo on a service VM of its own, at an address under the Sunport's domain.

The commands call the /api/v1/hosted-apps routes as the signed-in caller, so
who may see, use and set up an app is the Sunport's: services.read or services.use on services/<id> to see
one, and services.write on it with hosts.manage to set it up and create its VM, as Compute does. In an app that
keeps its own accounts, people's are the Sunport's: a person
reads theirs and gets a new password, shown once, and whoever manages the app brings them in step. An administrator
makes access tokens for their own account there, shown once to them.
"""

from __future__ import annotations

import argparse
import re
import time

from . import confirm, transport
from .display import dumps
from .errors import CliError

PATH = "/api/v1/hosted-apps"
# An added app's ID, which is also its VM's name and its Services resource (services/<id>).
APP_ID = re.compile(r"app-[a-z0-9]{8,32}")
# A person, as the Sunport names them (oo people list), and a token in an app, as oo apps tokens list names it.
PERSON_ID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
# A catalog app's ID, as oo apps catalog lists it.
CATALOG_ID = re.compile(r"[a-z][a-z0-9-]{1,30}")
# An address's first label, and a region, size or node, as the Sunport takes them.
LABEL = re.compile(r"[a-z](?:[a-z0-9-]{0,46}[a-z0-9])?")
PLACEMENT = re.compile(r"[a-z0-9-]{1,80}")
# A region, size or node as oo vm inventory lists it, and a provider.
CATALOG_PLACE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
PROVIDER = re.compile(r"[a-z][a-z0-9_]{0,39}")
# The routes' own 404s; any other 404 means the Sunport doesn't serve hosted apps yet.
NOT_FOUND = {"hosted_app_not_found", "hosted_app_unknown", "hosted_app_keeps_no_accounts", "hosted_app_account_not_found",
             "hosted_app_makes_no_tokens", "hosted_app_token_not_found", "oidc_client_not_found", "hosted_app_agent_credentials_disabled",
             "edge_gateway_not_found"}
# The list carries every catalog app's icon as a data URL.
RESPONSE_BYTES = 4 * 1024 * 1024
STEPS = ("plan", "vm", "install", "retry", "stop", "start")
# Apps the Sunport doesn't run that offer its sign-in, and one's ID, as oo apps clients list shows it.
CLIENTS = "/api/v1/oidc-clients"
CLIENT_ID = re.compile(r"client-[a-z0-9]{12}")
# An account's ID in the app, as oo apps existing lists it.
PROVIDER_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
# What a new token is for, as the app lists it: one line.
DESCRIPTION = re.compile(r"[^\x00-\x1f\x7f]{1,64}")


def add_parsers(groups, connection) -> None:
    apps = groups.add_parser("apps", parents=[connection], help="hosted apps such as Forgejo: add and run them",
                             description=(
        "A hosted app is an app such as Forgejo on a VM of its own, at an address under this Sunport's domain, "
        "with its own sign-in. An administrator adds one from the catalog and creates its VM, on the app's page or "
        "with oo apps vm, and the Sunport then publishes its address and installs it by itself. The address shows "
        "only once it answers there.\n\n"
        "On Mattermost an agent's own account is its bot (oo agents channels mattermost); in another app it is made "
        "with the app's own admin CLI on the app's VM (oo vm exec). In an app that "
        "keeps its own accounts, such as Mattermost, the Sunport makes each person who may sign in an account there "
        "(oo apps account), and gives it a new password, shown once (oo apps password)."), epilog=(
        "examples:\n"
        "  oo apps list\n"
        "  oo apps show APP_ID\n"
        "  oo apps catalog\n"
        "  oo apps add forgejo\n"
        "  oo apps vm APP_ID\n"
        "  oo apps update APP_ID\n"
        "  oo apps address APP_ID chat.example.com\n"
        "  oo apps alias APP_ID chat.old-server.example.com\n"
        "  oo apps people APP_ID\n"
        "  oo apps account APP_ID\n"
        "  oo apps password APP_ID\n"
        "  oo apps password APP_ID --reveal --output chat-password.json\n"
        "  oo apps first-admin APP_ID --output forgejo-admin.json\n"
        "  oo apps remove APP_ID"))
    commands = apps.add_subparsers(dest="apps_command")
    settings = commands.add_parser("agent-credentials", parents=[connection], help="read or enable agent credential enrollment")
    settings.add_argument("--set", choices=("on", "off"), help="administrator's own full identity only; default off")
    credential = commands.add_parser("credential", parents=[connection], help="save your own agent account credential",
                                     description=(
        "An agent with an explicit services.use grant on this app saves its own account credential to a protected "
        "file. Never a person's account or another agent's. Requires the default-off hosted-app agent credential "
        "feature. Use --wait SECONDS to follow enrollment through this same endpoint, not oo jobs. Without it, "
        "state creating means repeat with --overwrite. Tokens never print. "
        "A 409 hosted_app_agent_busy means retry. For hosted_app_agent_username_taken, ask an administrator to "
        "resolve the Forgejo username conflict and remove then restore the app grant before retrying."))
    _app(credential)
    credential.add_argument("--output", required=True, metavar="FILE", help="write the answer to this mode-0600 file")
    credential.add_argument("--overwrite", action="store_true", help="replace an existing --output file")
    credential.add_argument("--wait", type=int, metavar="SECONDS", help="wait for enrollment, saving only a ready credential")
    commands.add_parser("catalog", parents=[connection], help="the apps this Sunport can add", description=(
        "Print the apps this Sunport's release can add, as JSON: each with its id, name and what it is, its "
        "version and license, the smallest VM it runs on (size), how people sign in (signIn), whether it has an "
        "OpenOrange plugin to leave out or not (plugin), without its icon. canAdd says whether you may add one."))
    commands.add_parser("list", parents=[connection], help="the apps added here that you may see, with their status",
                        description=(
        "Print the apps added here that you may see, as JSON: each with its ID, app and label, its status "
        "(planning, awaiting_approval, creating, awaiting_install, installing, going_live, live, stopping, stopped, "
        "starting, failed or removing) and setup steps, its address (url) once it is live and never before, its "
        "version (installed, available, update), who may sign in (everyone), whether its OpenOrange plugin runs "
        "(plugin, null in an app without one) and its backups. Only those who manage "
        "an app see its plan, price and job IDs. canAdd says whether you may add one."))
    _app(commands.add_parser("show", parents=[connection], help="one app, with your access to it", description=(
        "Print one app as JSON: the app as oo apps list has it, and your access to it (view, use, manage).")))
    adding = commands.add_parser("add", parents=[connection], help="add an app and plan its VM",
                                 description=(
        "Add an app from oo apps catalog and plan its VM. Create the VM with oo apps vm, or with Create VM on the "
        "app's page in the dashboard, whose link this prints. Once the VM is made, the Sunport publishes the app's "
        "address and installs it by itself, and oo apps show reads creating, installing, going_live and then live, "
        "with its address.\n\n"
        "An app with an OpenOrange plugin, such as Mattermost's, which shows people their agents and limits in its "
        "chats, runs it unless --no-plugin; oo services mattermost-plugin turns it on or off later.\n\n"
        "The VM is on OpenOrange capacity, without a public IP; --node puts it on one node. --provider puts it on "
        "another provider oo vm inventory lists, in --region there, where a VM takes web traffic itself; one where it "
        "can't answers hosted_app_provider_unsupported. The Sunport picks the smallest size the app fits there, unless --size, and "
        "answers hosted_app_size_unavailable when none does. Its address is the app's own first label under the "
        "Sunport's domain, such as git, or that with -2 and on while it is taken, unless --name. With --provider, --edge "
        "reaches it through one of the Sunport's own edge gateways (oo vm edges list), as the Sunport's web may be, "
        "instead of straight; it is chosen here only. Unless --chosen-only, everyone in the Sunport may sign in."),
        epilog=(
        "examples:\n"
        "  oo apps add forgejo\n"
        "  oo apps add forgejo --name code --chosen-only\n"
        "  oo apps add forgejo --size standard-4-8-60 --node gra-1\n"
        "  oo apps add forgejo --provider hetzner_cloud --region fsn1\n"
        "  oo apps add mattermost --provider hetzner_cloud --region fsn1 --edge EDGE_ID\n"
        "  oo apps add mattermost --no-plugin"))
    adding.add_argument("app", metavar="APP", help="the app, such as forgejo, from oo apps catalog")
    adding.add_argument("--name", metavar="LABEL", help="the address's first label, such as code")
    adding.add_argument("--size", help="the VM's size, such as standard-4-8-60; by default the smallest the app fits")
    adding.add_argument("--provider", help="on this provider, as oo vm inventory names it, instead of OpenOrange capacity")
    adding.add_argument("--region", help="with --provider, the region there; by default one with the smallest size the app fits")
    adding.add_argument("--hetzner", metavar="REGION", help="the same as --provider hetzner_cloud --region REGION")
    adding.add_argument("--node", metavar="NODE", help="on this OpenOrange capacity node, instead of any with room")
    adding.add_argument("--edge", metavar="EDGE_ID", help="with --provider, reach it through this edge gateway of the Sunport's")
    adding.add_argument("--chosen-only", action="store_true",
                        help="only administrators and the people given access sign in, not everyone in the Sunport")
    adding.add_argument("--no-plugin", action="store_true",
                        help="leave out the app's OpenOrange plugin, in an app with one (plugin in oo apps catalog)")
    _app(commands.add_parser("plan", parents=[connection], help="plan its VM again, when the last plan failed or expired",
                             description=(
        "Plan the app's VM again, when its plan expired before anyone created the VM, or the plan or the VM's "
        "creation failed. It prints the link to the app's page; create the VM there, or with oo apps vm.")))
    _app(commands.add_parser("vm", parents=[connection], help="create its planned VM, with the compute permissions",
                             description=(
        "Create the app's planned VM, as Create VM on its page does: whoever manages the app (services.write on it) "
        "and holds the compute permissions (hosts.manage and jobs.create) may, a person's key or an agent's. Clem "
        "does it as the administrator who asked it in chat, when one did. The app then installs by itself as the "
        "person who created the VM; a VM an agent's key created gets no root for that agent, and the app reads "
        "awaiting_install until someone who may installs it: an administrator on its page, whose link this prints, "
        "or an agent with a person's root grant on the VM (oo apps install).")))
    _app(commands.add_parser("install", parents=[connection], help="install the app, or install it again to repair it",
                             description=(
        "Install the app on its VM, as its page does: an app that reads awaiting_install, or again to repair it or "
        "bring it to the version this release carries. The app keeps its data, its secrets and its accounts. The "
        "install runs as root on the app's VM, so an agent needs a person's root grant there (oo vm request).")))
    _app(commands.add_parser("update", parents=[connection], help="install the newer version this release carries",
                             description=(
        "Update the app to the version this release carries, when the app runs an older one (version.update in "
        "oo apps show). It is the same call as install, and keeps the app's data and accounts; an app with a backup "
        "hook takes a consistent copy of its database and settings first. It prints update: the version it moves "
        "from and to, or null when the app runs that version already, and the install repairs it.")))
    _app(commands.add_parser("retry", parents=[connection], help="run the step that failed again", description=(
        "Run the app's failed step again, as Retry on its page does: a new plan for a failed plan or VM creation, "
        "whose VM is then created again (oo apps vm, or at the link it prints); publishing its address; the "
        "install; a stop or start; or its removal. It is refused when nothing failed (hosted_app_nothing_failed); failure in oo apps "
        "show says which step failed and why.")))
    stop = commands.add_parser("stop", parents=[connection], help="power the app's VM off and keep its data", description=(
        "Stop the app: its VM powers off and keeps the app's data, still billed as compute and still backed up, "
        "until oo apps start or oo apps remove."))
    _app(stop)
    confirm.risky(stop, "Stop the app {app_id}? Nobody reaches it until it starts again.")
    _app(commands.add_parser("start", parents=[connection], help="power a stopped app's VM on again"))
    access = commands.add_parser("access", parents=[connection], help="who may sign in: everyone in the Sunport, or those chosen",
                                 description=(
        "Choose who may sign in to the app: everyone in the Sunport, or chosen: administrators and the people "
        "given access to it (services.use on services/APP_ID). Administrators always may."))
    _app(access)
    access.add_argument("who", choices=("everyone", "chosen"), help="everyone or chosen")
    address = commands.add_parser("address", parents=[connection], help="serve the app at a name of yours too",
                                  description=(
        "Serve an app on its own server (one added with --provider) at a name of yours as well as its Sunport address, as Own address on its "
        "page does. First point a CNAME record from your name to the app's Sunport address (oo apps show prints it as "
        "ownAddress.target); the Sunport takes the name only once it points there, then installs the app again, which "
        "restarts it for up to a minute. The name becomes the app's own address: its URL, and a Mattermost's site "
        "URL. --remove serves the Sunport address alone again. An app on OpenOrange capacity can't take one "
        "(hosted_app_own_address_unsupported), nor can a name under the Sunport's own domain."), epilog=(
        "examples:\n"
        "  oo apps address APP_ID chat.example.com\n"
        "  oo apps address APP_ID --remove"))
    _app(address)
    address.add_argument("hostname", nargs="?", metavar="NAME", help="your name for the app, such as chat.example.com")
    address.add_argument("--remove", action="store_true", help="serve the Sunport address alone again")
    alias = commands.add_parser("alias", parents=[connection], help="keep an old name of the app's working",
                                description=(
        "Keep an old name of an app's working, such as the one the server it moved from had, so whatever still calls "
        "it, a bot, a webhook, a phone, goes on working: the app's VM serves what calls the name as the app's own "
        "address, and sends people's page loads there. First point the name at the app's Sunport address (a CNAME, or "
        "the same IPv4 addresses); the Sunport takes it only once it points there, then installs the app again, which "
        "restarts it for up to a minute. The app's own name (oo apps address) may become its alias in one step, and "
        "back: its own URL changes, and the name never stops answering. --remove stops serving it. For an app on its "
        "own server whose app keeps one, such as Mattermost (hosted_app_alias_unsupported otherwise)."), epilog=(
        "examples:\n"
        "  oo apps alias APP_ID chat.old-server.example.com\n"
        "  oo apps alias APP_ID --remove"))
    _app(alias)
    alias.add_argument("hostname", nargs="?", metavar="NAME", help="the app's old name, such as chat.old-server.example.com")
    alias.add_argument("--remove", action="store_true", help="stop serving the old name")
    _app(commands.add_parser("people", parents=[connection], help="who may sign in to the app, and why", description=(
        "Print everyone in the Sunport as JSON, as the app's page lists them, each with whether they may sign in "
        "(access: administrator, granted by their own or their team's grant, everyone while everyone in the Sunport "
        "may, or null) and their own exact grants on the app (grants), which oo permissions remove takes away. It lists "
        "everyone, so it needs people.read on everything, with no person denied, besides managing the app.\n\n"
        "In an app that keeps its own accounts, each person also has their account there (account: state waiting, "
        "creating, changing, ready, suspended, refused, failed, or conflict when someone else holds it as their chat "
        "account, with error, username and temporaryPassword), and "
        "people with an account but no active Sunport login are listed too. personStatus gives their Sunport status: "
        "active, invited, removed, or no_login.")))
    _app(commands.add_parser("account", parents=[connection], help="your own account in an app that keeps its own", description=(
        "Print your account in an app that keeps its own accounts, as JSON: state (ready, creating, changing, "
        "suspended, refused, failed, conflict, waiting or none), username, the app's address (url, once it is live), and a "
        "temporary password if you have one (temporaryPassword: when it was issued, when it ends unless you change it "
        "in the app, and waiting, whether it waits for you to see it with oo apps password --reveal).")))
    password = commands.add_parser("password", parents=[connection], help="request a new app password or a password reset email",
                                   description=(
        "Give your account in the app a new password, or with --person someone else's, as whoever manages the app. "
        "It prints the job that makes it; once it is done, --reveal shows it once, to whoever asked, then forgets it: "
        "keep it, or --output it to a protected file. For a self-installed Mattermost, instead ask Mattermost to send "
        "the person a password reset email; there is no password to --reveal. A temporary password ends after 7 days unless changed in the "
        "app. Only a person with their own sign-in or an unrestricted key of their own asks for or reads one "
        "(full_identity_required otherwise), never an agent. An account that is suspended or changing is refused "
        "(hosted_app_account_suspended, hosted_app_account_busy)."), epilog=(
        "examples:\n"
        "  oo apps password APP_ID\n"
        "  oo apps password APP_ID --reveal\n"
        "  oo apps password APP_ID --person PERSON_ID\n"
        "  oo apps password APP_ID --person PERSON_ID --reveal --output password.json"))
    _app(password)
    password.add_argument("--person", metavar="PERSON_ID", help="someone else's account, as whoever manages the app")
    password.add_argument("--reveal", action="store_true", help="show the new password once, after its job is done")
    password.add_argument("--output", metavar="FILE", help="with --reveal: write it to a protected file instead of printing it")
    password.add_argument("--overwrite", action="store_true", help="replace an existing --output file")
    password.set_defaults(workflow_secret=True)
    sync = commands.add_parser("sync", parents=[connection], help="bring people's accounts in the app in step with who may sign in",
                               description=(
        "Compare people's accounts in an app that keeps its own accounts with who may sign in now, and make, change, "
        "suspend or bring back each one that differs, one at a time: everyone with an account or who may sign in, or "
        "only each --person. It prints how many it marked; oo apps people shows how each stands. It needs "
        "services.write on the app."))
    _app(sync)
    sync.add_argument("--person", metavar="PERSON_ID", action="append", help="only this person; repeat for more")
    existing = commands.add_parser("existing", parents=[connection], help="the app's own accounts, matched to people by email",
                                   description=(
        "The accounts people made in an app that keeps its own accounts before the Sunport kept them, as JSON: each "
        "with its username, email, whether it is the app's administrator and active, the person it belongs to "
        "(linked), or the person here whose address it has (match), whom oo apps adopt links it to. --refresh asks the "
        "app to list them again first, as the Sunport's own job; the answer then has job while it runs, and the "
        "accounts the last list found. It needs services.write on the app and people.read on everyone."))
    _app(existing)
    existing.add_argument("--refresh", action="store_true", help="ask the app to list its accounts again first")
    adopt = commands.add_parser("adopt", parents=[connection], help="link the app's own accounts to their people",
                                description=(
        "Link each of the app's accounts to the person whose address it has, as oo apps existing matched them: the "
        "account becomes theirs, gets their role there, and their agents' bots let them in. Only a match is linked, "
        "never an account by its email alone (hosted_app_account_not_theirs). It asks first, or takes --yes."), epilog=(
        "examples:\n"
        "  oo apps existing APP_ID --refresh\n"
        "  oo apps adopt APP_ID --link PERSON_ID=USER_ID --link PERSON_ID=USER_ID"))
    _app(adopt)
    adopt.add_argument("--link", metavar="PERSON_ID=USER_ID", action="append", required=True, type=_adoption,
                       help="a person and the app account to link to them, from oo apps existing; repeat for more")
    confirm.risky(adopt, lambda args: f"Link {len(args.link)} account{'s' if len(args.link) != 1 else ''} in {args.app_id} to "
                  "their people? Each becomes that person's there.")
    tokens = commands.add_parser("tokens", parents=[connection], help="access tokens for your own account in the app",
                                 description=(
        "Access tokens for your own account in an app that makes them, such as Mattermost, for a script or a bot that "
        "acts as you there. Only a Sunport administrator makes one, for their own account, with their own sign-in or "
        "an unrestricted key of their own (full_identity_required otherwise), never an agent. create prints the token "
        "being made; once it is ready, reveal shows it once, to its owner, then forgets it: keep it, or --output it to "
        "a protected file. list shows yours, or with --all everyone's as whoever manages the app, never their values. "
        "revoke ends one, yours or as whoever manages the app anyone's; it asks first, or takes --yes. A token stops "
        "working when its owner is no longer an administrator, or their account in the app is suspended."), epilog=(
        "examples:\n"
        "  oo apps tokens list APP_ID\n"
        "  oo apps tokens create APP_ID --description \"deploy bot\"\n"
        "  oo apps tokens reveal APP_ID TOKEN_ID --output token.json\n"
        "  oo apps tokens revoke APP_ID TOKEN_ID"))
    token_commands = tokens.add_subparsers(dest="tokens_command")
    listing = token_commands.add_parser("list", parents=[connection], help="your tokens, or everyone's with --all")
    _app(listing)
    listing.add_argument("--all", action="store_true", help="everyone's, as whoever manages the app")
    creating = token_commands.add_parser("create", parents=[connection], help="make a token for your own account")
    _app(creating)
    creating.add_argument("--description", required=True, help="what it is for, as the app lists it: one line, at most 64 characters")
    revealing = token_commands.add_parser("reveal", parents=[connection], help="show a new token once, to its owner")
    _app(revealing)
    revealing.add_argument("token_id", metavar="TOKEN_ID", help="the token's ID, from oo apps tokens list")
    revealing.add_argument("--output", metavar="FILE", help="write it to a protected file instead of printing it")
    revealing.add_argument("--overwrite", action="store_true", help="replace an existing --output file")
    revealing.set_defaults(workflow_secret=True)
    revoking = token_commands.add_parser("revoke", parents=[connection], help="end a token")
    _app(revoking)
    revoking.add_argument("token_id", metavar="TOKEN_ID", help="the token's ID, from oo apps tokens list")
    confirm.risky(revoking, "Revoke token {token_id} in {app_id}? Whatever uses it stops working there.")
    clients = commands.add_parser("clients", parents=[connection], help="let an app you run yourself offer Sign in with OpenOrange",
                                  description=(
        "Apps you run yourself, such as your own Forgejo, that offer Sign in with OpenOrange beside their own sign-in, "
        "through this Sunport's OpenID Connect provider. add registers one by the exact https address it sends people "
        "back to, and saves what the app's settings need to a protected file: its client ID, its secret, shown only "
        "this once, and the discovery address (discoveryUrl). The app then learns the name, email and role of whoever "
        "opens its sign-in, without asking them, so only an administrator registers one, with their own sign-in or an "
        "unrestricted key of their own (own_administrator_required otherwise), never an agent. remove ends its sign-in "
        "at once; sessions people already have in the app, and their passwords there, are the app's own."), epilog=(
        "examples:\n"
        "  oo apps clients add \"Company Git\" https://git.example.com/user/oauth2/OpenOrange/callback --output git-sign-in.json\n"
        "  oo apps clients list\n"
        "  oo apps clients remove CLIENT_ID"))
    client_commands = clients.add_subparsers(dest="clients_command")
    client_commands.add_parser("list", parents=[connection], help="the registered apps, never their secrets")
    registering = client_commands.add_parser("add", parents=[connection], help="register an app and save its secret")
    registering.add_argument("name", metavar="NAME", help="the app's name, as people see it: one line, at most 64 characters")
    registering.add_argument("redirect_uri", metavar="CALLBACK_URL", help="the https address the app sends people back to, exactly")
    registering.add_argument("--chosen-only", action="store_true",
                             help="only administrators and people given services.use on services/CLIENT_ID sign in, not everyone")
    registering.add_argument("--output", metavar="FILE", required=True, help="write the client ID and secret to this protected file")
    registering.add_argument("--overwrite", action="store_true", help="replace an existing --output file")
    registering.set_defaults(workflow_secret=True)
    unregistering = client_commands.add_parser("remove", parents=[connection], help="end an app's Sign in with OpenOrange")
    unregistering.add_argument("client_id", metavar="CLIENT_ID", help="the app's client ID, from oo apps clients list")
    confirm.risky(unregistering, "Remove client {client_id}? Nobody signs in to that app with OpenOrange any more.")
    first_admin = commands.add_parser("first-admin", parents=[connection], help="the app's first administrator account, once",
                                      description=(
        "Print the administrator account the app made when it was installed, as JSON: username, password and the "
        "app's address (url, once it is live). It is shown once, to whoever added the app, created its VM or "
        "installed it, then forgotten (hosted_app_first_admin_gone): keep it, or --output it to a protected file. "
        "Only that person reads it, with their own sign-in or an unrestricted key of their own "
        "(full_identity_required otherwise), never an agent."))
    _app(first_admin)
    first_admin.set_defaults(workflow_secret=True)
    first_admin.add_argument("--output", metavar="FILE", help="write it to a protected file instead of printing it")
    first_admin.add_argument("--overwrite", action="store_true", help="replace an existing --output file")
    removing = commands.add_parser("remove", parents=[connection], help="remove the app and its VM, with all its data",
                                   description=(
        "Remove the app: its VM goes, with all the app's data and accounts. To keep the data, stop it instead "
        "(oo apps stop). It asks first, or takes --yes."))
    _app(removing)
    confirm.risky(removing, "Remove the app {app_id}? Its VM goes, with all the app's data and accounts.")


def _app(parser) -> None:
    parser.add_argument("app_id", metavar="APP_ID", help="the app's ID, from oo apps list")


def _path(app_id: str, *rest: str) -> str:
    if not APP_ID.fullmatch(app_id):
        raise CliError("invalid_arguments", "An app's ID looks like app-…; oo apps list shows them.")
    return "/".join((PATH, app_id, *rest))


def _call(credential, method: str, path: str, body: dict | None = None) -> dict:
    raw = transport.run_buffered(transport.Request(method=method, path=path, base_url=credential.origin, token=credential.token,
                                                   json_value=body, timeout_seconds=30, max_time_seconds=60,
                                                   max_response_bytes=RESPONSE_BYTES))
    try:
        result = transport.decode_json(raw) if raw else {}
    except (ValueError, UnicodeError):
        raise CliError("invalid_response", "The Sunport returned an invalid answer.") from None
    if not isinstance(result, dict):
        raise CliError("invalid_response", "The Sunport returned an invalid answer.")
    return result


def _items(value) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _linked(result: dict, credential) -> dict:
    """The app's page on this Sunport, where its VM is created, from the path the Sunport answers with."""
    if isinstance(result.get("url"), str) and result["url"].startswith("/"):
        result["link"] = credential.origin + result["url"]
    return result


def add_body(args) -> dict:
    """A new app's request: OpenOrange capacity unless --provider, in the size the Sunport picks unless --size;
    everyone may sign in unless --chosen-only."""
    if not CATALOG_ID.fullmatch(args.app):
        raise CliError("invalid_arguments", "Name the app as oo apps catalog lists it, such as forgejo.")
    label = args.name.strip().lower() if args.name is not None else None
    if label is not None and not LABEL.fullmatch(label):
        raise CliError("invalid_arguments", "--name takes a DNS label: lowercase letters, digits and dashes, from a letter.")
    for option, value in (("--size", args.size), ("--hetzner", args.hetzner), ("--region", args.region), ("--node", args.node)):
        if value is not None and not CATALOG_PLACE.fullmatch(value):
            raise CliError("invalid_arguments", f"{option} takes an ID oo vm inventory lists: letters, digits, dots, dashes and underscores.")
    if args.provider is not None and not PROVIDER.fullmatch(args.provider):
        raise CliError("invalid_arguments", "--provider takes a provider's ID, as oo vm inventory lists it, such as hetzner_cloud.")
    if args.hetzner is not None and (args.provider is not None or args.region is not None):
        raise CliError("invalid_arguments", "--hetzner names the provider and the region; leave out --provider and --region.")
    provider, region = ("hetzner_cloud", args.hetzner) if args.hetzner is not None else (args.provider, args.region)
    if provider is None and region is not None:
        raise CliError("invalid_arguments", "--region is a region of --provider's.")
    if provider is not None and args.node is not None:
        raise CliError("invalid_arguments", "--node is an OpenOrange capacity node; leave it out with --provider.")
    edge = getattr(args, "edge", None)
    if edge is not None and (provider is None or not PLACEMENT.fullmatch(edge)):
        raise CliError("invalid_arguments", "--edge names an edge gateway of the Sunport's, with --provider.")
    compute = ({"provider": provider, **({"region": region} if region else {})} if provider is not None
               else {"provider": "incus", **({"capacityNodeId": args.node} if args.node else {})})
    if args.size is not None:
        compute["size"] = args.size
    return {"app": args.app, **({"label": label} if label else {}), "compute": compute, "everyone": not args.chosen_only,
            **({"plugin": False} if getattr(args, "no_plugin", False) else {}), **({"edgeGatewayId": edge} if edge else {})}


def _run(args, credential) -> dict:
    command = args.apps_command
    if command == "agent-credentials":
        path = PATH + "/agent-credential-settings"
        return _call(credential, "PUT", path, {"enabled": args.set == "on"}) if args.set else _call(credential, "GET", path)
    if command in ("catalog", "list"):
        listing = _call(credential, "GET", PATH)
        if command == "list":
            return {"apps": listing.get("apps"), "canAdd": listing.get("canAdd")}
        catalog = [{key: value for key, value in app.items() if key != "icon"} for app in _items(listing.get("catalog"))]
        return {"catalog": catalog, "canAdd": listing.get("canAdd")}
    if command == "show":
        return _call(credential, "GET", _path(args.app_id))
    if command == "add":
        # The app's page, where its VM is created.
        return _linked(_call(credential, "POST", PATH, add_body(args)), credential)
    if command in STEPS:
        # A new plan, from plan or retry, and a new VM link the app's page.
        return _linked(_call(credential, "POST", _path(args.app_id, command)), credential)
    if command == "update":
        app = _call(credential, "GET", _path(args.app_id)).get("app")
        version = app.get("version") if isinstance(app, dict) else None
        result = _call(credential, "POST", _path(args.app_id, "install"))
        moves = isinstance(version, dict) and version.get("update") is True
        return {**result, "update": {"from": version.get("installed"), "to": version.get("available")} if moves else None}
    if command == "access":
        return _call(credential, "PATCH", _path(args.app_id), {"everyone": args.who == "everyone"})
    if command == "address":
        if bool(args.hostname) == args.remove:
            raise CliError("invalid_arguments", "Name the app's own address, or pass --remove.")
        return _call(credential, "PUT", _path(args.app_id, "address"), {"hostname": None if args.remove else args.hostname})
    if command == "alias":
        if bool(args.hostname) == args.remove:
            raise CliError("invalid_arguments", "Name the app's old name, or pass --remove.")
        return _call(credential, "PUT", _path(args.app_id, "alias"), {"hostname": None if args.remove else args.hostname})
    if command == "remove":
        # Confirmed already; the API takes the app's label, as the dashboard's dialog has it typed.
        app = _call(credential, "GET", _path(args.app_id)).get("app")
        label = app.get("label") if isinstance(app, dict) else None
        return _call(credential, "DELETE", _path(args.app_id), {"confirmName": label})
    if command == "people":
        return _call(credential, "GET", _path(args.app_id, "people"))
    if command == "account":
        return _call(credential, "GET", _path(args.app_id, "account"))
    if command == "password":
        if args.output is not None or args.overwrite:
            raise CliError("invalid_arguments", "--output goes with --reveal.")
        return _call(credential, "POST", _password_path(args))
    if command == "sync":
        people = [_person(person) for person in args.person or []]
        return _call(credential, "POST", _path(args.app_id, "people", "sync"), {"people": people} if people else {})
    if command == "tokens":
        return _tokens(args, credential)
    if command == "clients":
        if args.clients_command == "list":
            return _call(credential, "GET", CLIENTS)
        if args.clients_command == "remove":
            if not CLIENT_ID.fullmatch(args.client_id):
                raise CliError("invalid_arguments", "Name the app by its client ID, as oo apps clients list shows it.")
            return _call(credential, "DELETE", f"{CLIENTS}/{args.client_id}")
        raise CliError("invalid_arguments", "Choose list, add or remove; oo apps clients --help shows them.")
    if command == "existing":
        if args.refresh:
            asked = _call(credential, "POST", _path(args.app_id, "people", "existing"))
            return {**_call(credential, "GET", _path(args.app_id, "people", "existing")), "asked": asked.get("job")}
        return _call(credential, "GET", _path(args.app_id, "people", "existing"))
    if command == "adopt":
        links = [{"employeeId": person, "userId": user} for person, user in args.link]
        return _call(credential, "POST", _path(args.app_id, "people", "existing", "adopt"), {"links": links})
    raise CliError("invalid_arguments", "Choose catalog, list, show, add, plan, vm, install, update, retry, stop, start, "
                   "access, people, account, password, sync, existing, adopt, tokens, clients, first-admin or remove; "
                   "oo apps --help shows them.")


def _tokens(args, credential) -> dict:
    command = args.tokens_command
    if command == "list":
        return _call(credential, "GET", _path(args.app_id, "tokens") + ("?all=true" if args.all else ""))
    if command == "create":
        description = args.description.strip()
        if not DESCRIPTION.fullmatch(description):
            raise CliError("invalid_arguments", "--description is one line of at most 64 characters.")
        return _call(credential, "POST", _path(args.app_id, "tokens"), {"description": description})
    if command == "revoke":
        return _call(credential, "DELETE", _path(args.app_id, "tokens", _token(args.token_id)))
    raise CliError("invalid_arguments", "Choose list, create, reveal or revoke; oo apps tokens --help shows them.")


def _adoption(value: str) -> tuple[str, str]:
    person, _, user = value.partition("=")
    if not PERSON_ID.fullmatch(person.strip()) or not PROVIDER_ID.fullmatch(user.strip()):
        raise argparse.ArgumentTypeError("PERSON_ID=USER_ID, as oo apps existing shows them")
    return person.strip().lower(), user.strip()


def _token(value: str) -> str:
    if not PERSON_ID.fullmatch(value):
        raise CliError("invalid_arguments", "Name the token by its ID, as oo apps tokens list shows it.")
    return value.lower()


def _person(value: str) -> str:
    if not PERSON_ID.fullmatch(value):
        raise CliError("invalid_arguments", "--person takes a person's ID, as oo people list shows it.")
    return value.lower()


def _password_path(args, *rest: str) -> str:
    """Your own account's password route, or with --person someone else's."""
    if args.person is not None:
        return _path(args.app_id, "people", _person(args.person), "password", *rest)
    return _path(args.app_id, "account", "password", *rest)


def _wait_credential(args, credential) -> int:
    if args.wait < 1:
        raise CliError("invalid_arguments", "--wait takes a positive number of seconds.")
    path = _path(args.app_id, "credential")
    target = transport._OutputTarget(args.output, args.overwrite)
    deadline = time.monotonic() + args.wait
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CliError("credential_wait_timeout", "Enrollment is still pending; repeat this command to check again.")
            raw = transport.run_buffered(transport.Request(method="POST", path=path, base_url=credential.origin,
                token=credential.token, json_value={}, max_time_seconds=max(1, min(60, int(remaining)))))
            try:
                answer = transport.decode_json(raw)
            except (ValueError, UnicodeError):
                raise CliError("invalid_response", "The Sunport returned an invalid answer.") from None
            if isinstance(answer, dict) and all(isinstance(answer.get(key), str) and answer[key]
                                                for key in ("username", "token", "url")):
                target.write(raw)
                target.commit()
                return 0
            if not (isinstance(answer, dict) and answer.get("state") == "creating"
                    and isinstance(answer.get("job"), str) and answer["job"]):
                raise CliError("invalid_response", "The Sunport returned neither a pending enrollment nor a credential.")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CliError("credential_wait_timeout", "Enrollment is still pending; repeat this command to check again.")
            time.sleep(min(1, remaining))
    finally:
        target.abort()


def run(args, credential) -> int:
    try:
        if args.apps_command == "credential":
            if args.wait is not None:
                return _wait_credential(args, credential)
            return transport.run_request(transport.Request(
                method="POST", path=_path(args.app_id, "credential"), base_url=credential.origin, token=credential.token,
                json_value={}, output_path=args.output, overwrite=args.overwrite))
        if args.apps_command == "first-admin":
            # Shown once: printed as the Sunport sent it, or kept in a protected file.
            return transport.run_request(transport.Request(
                method="POST", path=_path(args.app_id, "first-admin"), base_url=credential.origin, token=credential.token,
                output_path=args.output, overwrite=args.overwrite))
        if args.apps_command == "password" and args.reveal:
            return transport.run_request(transport.Request(
                method="POST", path=_password_path(args, "reveal"), base_url=credential.origin, token=credential.token,
                output_path=args.output, overwrite=args.overwrite))
        if args.apps_command == "tokens" and args.tokens_command == "reveal":
            return transport.run_request(transport.Request(
                method="POST", path=_path(args.app_id, "tokens", _token(args.token_id), "reveal"), base_url=credential.origin,
                token=credential.token, output_path=args.output, overwrite=args.overwrite))
        if args.apps_command == "clients" and args.clients_command == "add":
            # Its secret is answered once, so only into a protected file.
            return transport.run_request(transport.Request(
                method="POST", path=CLIENTS, base_url=credential.origin, token=credential.token,
                json_value={"name": args.name, "redirectUri": args.redirect_uri, "everyone": not args.chosen_only},
                output_path=args.output, overwrite=args.overwrite))
        result = _run(args, credential)
    except transport.RequestFailure as exc:
        body = exc.details.get("body")
        if exc.code == "api_not_found" and not (isinstance(body, dict) and body.get("error") in NOT_FOUND):
            # A Sunport with hosted apps from before an app's people and first administrator were API routes.
            what = "this" if args.apps_command in ("people", "account", "password", "sync", "tokens", "existing", "adopt",
                                                   "first-admin", "address", "alias", "clients") else "hosted apps"
            raise CliError("apps_unavailable", f"This Sunport offers {what} only after its next update.") from None
        raise
    print(dumps(result))
    return 0
