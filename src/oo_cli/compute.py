"""Compute: the Sunport's VMs and their domains, as the dashboard's Servers page manages them.

Each change is the public job the page queues (hosts.compute-plan, hosts.compute-create, hosts.power, hosts.resize,
the volume jobs (hosts.volume-*), hosts.service-remove, hosts.service-enroll) under the same grants:
hosts.manage and jobs.create, on vms/NAME for planning, creating and removing a service VM; so is growing an agent's VM's disk alone (hosts.agent-disk-grow), an administrator's; so is forgetting a gone server (hosts.forget), an administrator's, which has no page. A
domain's route to a VM (hosts.domain-put, hosts.domain-remove) takes hosts.routes.manage and jobs.create on that VM,
agents/AGENT or vms/NAME, and opening one to anyone (--public, an edge or direct route, sign-in off) hosts.routes.public
there too; hosts.manage on everything holds both. Refreshing the machine list or the domains takes hosts.read and jobs.create
(hosts.compute, hosts.domains), reading the last domain list settings.read (GET /api/v1/service-domains), or, for the
routes of the VMs one may route, hosts.routes.manage on them, and
listing connected agents' server requests hosts.read (GET /api/v1/agent-server-requests). The API, the job runner
and OpenOrange decide what a VM's state allows, and declining a connected agent's server request is an
administrator's own decision. A VM OpenOrange lists as external runs on a server OpenOrange doesn't manage: no grant
lets anyone power, resize or remove it here, and oo vm inventory notes it (EXTERNAL_NOTE). Renaming a VM is no job: PUT /api/v1/vm-names, with hosts.manage on the VM, gives it
the name people see for it here, and the inventory shows each VM's (GET /api/v1/vm-names). Nor is bringing a person's
own server in as a service VM: POST /api/v1/hosts/own-servers, with hosts.manage and a person's own login, makes the
one-time line they run on it (oo vm join), and oo vm remove takes it out again. Nor is turning a route
through the Sunport's OpenOrange sign-in on or off: POST /api/v1/service-domains/sign-in, under the grants
hosts.domain-put takes on the route's VM. Who may sign in at such a route is GET /api/v1/service-domains/people, with people.read and
settings.read; people, teams and agents are let in there by services.use on services/HOSTNAME (oo permissions add).
An agent goes through as itself with its own key: POST /api/v1/service-domains/route-token makes a token for its API
calls (oo vm domains token), POST /api/v1/service-domains/route-open a one-time link for its managed browser (oo vm
domains open).
"""

from __future__ import annotations

import json
import re
import sys

from . import auth, confirm, jobs, servers, transport
from .display import dumps
from .errors import CliError

# The provider name the API gives OpenOrange capacity, where a VM goes unless --provider names another.
CAPACITY = "incus"
POWER_ACTIONS = ("start", "stop", "reboot")
PROFILE = re.compile(r"[a-z0-9][a-z0-9-]{1,79}")
# The short names oo took for sizes before it read them from OpenOrange: refused with the VM's own sizes instead.
SHORT_SIZES = ("XS", "S", "M", "L")
# How long a refused size waits for the Compute read that lists the VM's sizes, so a mistyped one isn't held behind a
# busy or updating Sunport for the whole --timeout.
SIZES_READ_SECONDS = 30
# What oo vm inventory adds to a VM on a server OpenOrange doesn't manage, so no one asks for grants that can't change it.
EXTERNAL_NOTE = "external: not managed by OpenOrange; it can't be powered, resized or removed from here"
OWN_SERVER_NOTE = ("your own server, in the Sunport's network (oo vm join): it takes Sunport routes; OpenOrange can't "
                   "power or resize it; oo vm remove takes it out, its domains first")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
COMMANDS = {"inventory", "plan", "create", "requests", "decline", "power", "resize", "grow-disk", "rename", "for-agent", "describe", "get", "remove", "enroll", "forget",
            "join", "domains", "edges", "volumes"}
# Where the line oo vm join prints runs, and what it does there.
JOIN_WHERE = ("Run it as root on your own Debian or Ubuntu server, within an hour. The server joins the Sunport's private "
              "network as this service VM; give it a route with oo vm domains put NAME ROUTE HOST --port N, to the port "
              "your app listens on, and only the Sunport reaches that port then. oo vm remove NAME takes it out again, "
              "its domains first.")
# Each oo vm edges command's job: the Sunport's own edge gateways (hosts.read to list, hosts.manage to change them).
EDGE_JOBS = {"list": "hosts.edges", "create": "hosts.edge-create", "status": "hosts.edge-status",
             "remove": "hosts.edge-remove", "route": "hosts.edge-routing", "failover": "hosts.edge-failover"}
# Each oo vm volumes command's job: the extra disks of agents' and service VMs (hosts.read to list, hosts.manage to
# change them).
VOLUME_JOBS = {"list": "hosts.volumes", "add": "hosts.volume-create", "grow": "hosts.volume-resize",
               "attach": "hosts.volume-attach", "detach": "hosts.volume-detach", "delete": "hosts.volume-delete",
               "cancel-delete": "hosts.volume-delete"}


def add_parsers(commands, connection, wait_options) -> None:
    def job(name: str, about: str):
        command = commands.add_parser(name, parents=[connection], help=about, description=about)
        command.add_argument("--no-wait", action="store_true", help="print the accepted job instead of following it")
        wait_options(command)
        return command

    job("inventory", "Refresh and print the Servers page's machine list: every VM with its status, provider, size and "
                     "addresses, displayName for one people named here, and the catalog of providers and sizes to plan "
                     "from.")
    plan = job("plan", "Plan a new service VM, as New server in Servers does. The finished job is the plan, with its price; "
                       "oo vm create JOB_ID creates the VM from it within 24 hours.")
    plan.add_argument("name", help="the VM's name: lowercase letters, digits and single dashes, from a letter")
    plan.add_argument("--purpose", required=True, help="what it is for, in one line")
    plan.add_argument("--size", required=True, help="the size, as oo vm inventory lists it")
    plan.add_argument("--provider",
                      help="the provider: OpenOrange capacity when left out, or another provider oo vm inventory lists; a HOSTKEY "
                           "plan takes its catalog preset with oo run hosts.compute-plan")
    plan.add_argument("--region", help="the region: required off OpenOrange capacity, which picks a node with room")
    plan.add_argument("--node", help="on OpenOrange capacity, this node instead of any with room")
    plan.add_argument("--ssh-key", metavar="PUBLIC_KEY_FILE", help="optional owner public SSH key file (.pub); omitted, no owner login")
    plan.add_argument("--ssh-from", action="append", default=[], metavar="IPV4",
                      help="a public IPv4 address SSH is taken from, besides the Sunport; repeat for more")
    plan.add_argument("--public-web", action="store_true", help="open public HTTP and HTTPS, which Domains & routes need")
    plan.add_argument("--no-public-ip", action="store_true", help="on OpenOrange capacity, a VM without a public IP")
    plan.add_argument("--owner-only", action="store_true",
                      help="no Sunport access or root for Clem; optional --ssh-key gives owner login")
    job("create", "Create the VM of a plan, as Create VM in Servers does; for a connected agent's server request, "
                  "this approves it.").add_argument("plan_id", metavar="PLAN_ID",
                                                    help="the plan's job ID, from oo vm plan, or a server request's "
                                                         "plan_id from oo vm requests")
    about = ("List the servers connected agents asked for this month, newest first, as the Servers page shows them: each "
             "with its ID and its plan's ID (plan_id), the agent, its name, purpose and size, the addresses it takes SSH "
             "from and its status (planning, waiting, creating, ready, declined, expired, withdrawn or failed); its price "
             "only for an administrator. It needs hosts.read. An administrator approves one that waits with oo vm create "
             "PLAN_ID, its plan_id, or declines it with oo vm decline REQUEST_ID, its id.")
    commands.add_parser("requests", parents=[connection], help=about, description=about)
    about = ("Decline a connected agent's request for a server, as Decline under VM plans in Servers does. It takes an "
             "administrator's own key; the agent hears it in its inbox.")
    commands.add_parser("decline", parents=[connection], help=about, description=about).add_argument(
        "request_id", metavar="REQUEST_ID", help="the request's ID, from oo vm requests or the agent's oo servers list")
    power = job("power", "Power a VM on or off, or reboot it, as its menu in Servers does. A VM that is off is still charged. "
                         "An external VM isn't OpenOrange's to power.")
    power.add_argument("name", help="the service VM's name, or with --agent the agent's ID")
    power.add_argument("power_action", choices=POWER_ACTIONS, metavar="ACTION", help="start, stop or reboot")
    power.add_argument("--agent", action="store_true", help="NAME is an agent ID: its VM")
    confirm.risky(power, power_change)
    resize = job("resize", "Move a VM on OpenOrange capacity to another size, as Resize in Servers does: one of the VM's "
                           "resize sizes in oo vm inventory. CPUs and more memory reach the running VM within seconds; "
                           "less memory needs --restart, which stops it for about 10 seconds. A bigger disk grows at the "
                           "VM's next start, or at once with --restart; disks never shrink. --keep-disk keeps the "
                           "disk and changes only CPUs and memory, for a size marked fitsOnlyKeepingDisk. --move moves an "
                           "agent's VM to another server with room, for a size marked fitsByMoving: it is off while its "
                           "disk copies. Sizes marked staffOnly, and any bigger size on a free trial, are support's to pick. An "
                           "external VM isn't OpenOrange's to resize.")
    resize.add_argument("name", help="the service VM's name, or with --agent the agent's ID")
    resize.add_argument("--size", required=True, help="a size's id from the VM's resize sizes in oo vm inventory")
    resize.add_argument("--agent", action="store_true", help="NAME is an agent ID: its VM")
    resize.add_argument("--price", metavar="USD",
                        help="a Hetzner VM: the new size's monthly price in USD, as its resize sizes show it, which you "
                             "accept")
    disk = resize.add_mutually_exclusive_group()
    disk.add_argument("--grow-disk", action="store_true",
                      help="a Hetzner VM: take the new size's bigger disk. It can't be undone, and the VM can't move "
                           "to a size with a smaller disk afterwards; without it the disk is kept")
    disk.add_argument("--keep-disk", action="store_true",
                      help="a VM on OpenOrange capacity: keep its current disk and change only its CPUs and memory, so its "
                           "server needs room for those alone (a size whose fitsOnlyKeepingDisk is true)")
    resize.add_argument("--restart", action="store_true",
                        help="accept a restart of about 10 seconds: less memory needs one, and a bigger disk grows at once")
    resize.add_argument("--move", action="store_true",
                        help="an agent's VM whose server has no room: move it to another server that has (a size whose "
                             "fitsByMoving is true). It is off while its disk copies, then starts there with everything on it")
    # Resize checks known capacity with credentials before asking for confirmation in run.
    confirm.risky(resize, None)
    grow_disk = job("grow-disk", "Grow the disk of an agent's VM on OpenOrange's own servers alone, keeping its size, as "
                                 "the low-disk warning's Grow the disk in Servers does: its server needs room for the disk "
                                 "only, not for a bigger size's CPUs and memory. GB is one of the VM's diskGrow sizes in oo "
                                 "vm inventory, and --price that size's monthlyListUsd, the monthly price of all the space "
                                 "its disk grows added, which you accept. The space arrives when the VM next starts, or "
                                 "now with --restart, which stops it for about 10 seconds plus its start. Disks never shrink. It "
                                 "takes an administrator. A VM elsewhere grows its disk with oo vm resize.")
    grow_disk.add_argument("agent", metavar="AGENT", help="the agent's ID: its VM's disk grows")
    grow_disk.add_argument("size_gb", metavar="GB", type=int, help="the new disk in GB, one of the VM's diskGrow sizes")
    grow_disk.add_argument("--price", metavar="USD",
                           help="that size's monthly price in USD, as the VM's diskGrow sizes show it, which you accept")
    grow_disk.add_argument("--restart", action="store_true",
                           help="restart a running VM now so its agent gets the space (about 10 seconds plus its start)")
    confirm.risky(grow_disk, grow_disk_change)
    about = ("Give a VM the name people see for it here, as Rename in Servers does: the Servers page, oo vm inventory "
             "and Clem show it. Wherever the VM is addressed it keeps the name it was made with, in oo vm NAME too. It "
             "takes hosts.manage on the VM.")
    rename = commands.add_parser("rename", parents=[connection], help=about, description=about)
    rename.add_argument("name", help="the service VM's name, or with --agent the agent's ID")
    rename.add_argument("display_name", metavar="NEW_NAME", help="what to call it: one line of at most 80 characters")
    rename.add_argument("--agent", action="store_true", help="NAME is an agent ID: its VM")
    about = ("Say which agent a service VM was made for, such as its project's staging or production: that agent's "
             "administrators (its owner, and whoever manages it or its access) may then give and take back sign-in at the "
             "VM's routes with oo permissions add|remove --user PERSON --permission services.use:services/HOSTNAME, and "
             "nothing else on the VM. It ends when the VM or the agent does. It takes access.manage, and hosts.vm.admin "
             "on the VM to pass on, with a person's own sign-in: an administrator's. oo vm get NAME shows it as forAgent. "
             "Right after oo vm create, run oo vm inventory first.")
    for_agent = commands.add_parser("for-agent", parents=[connection], help=about, description=about)
    for_agent.add_argument("name", help="the service VM's name")
    for_whom = for_agent.add_mutually_exclusive_group(required=True)
    for_whom.add_argument("agent", nargs="?", help="the agent's ID")
    for_whom.add_argument("--none", action="store_true", help="made for no agent: only its own administrators give sign-in")
    confirm.risky(for_agent, lambda args: None if args.none else (
        f"Let {args.agent}'s administrators give and take back sign-in at the routes of the service VM {args.name}?"))
    for operation, summary in (
        ("get", "Show a server's description and published domains."),
        ("describe", "Set the audited description of a server you administer or manage."),
    ):
        metadata = commands.add_parser(operation, parents=[connection], help=summary, description=summary)
        metadata.add_argument("name", help="the server name or ID as shown in oo vm list")
        target = metadata.add_mutually_exclusive_group()
        target.add_argument("--agent", action="store_true", help="NAME is an agent ID")
        target.add_argument("--sunport-server", action="store_true", help="NAME is the Sunport server ID")
        target.add_argument("--edge", action="store_true", help="NAME is an edge gateway ID")
        if operation == "describe":
            metadata.add_argument("description", help="what runs there and for whom, in one line of up to 240 characters")
    remove = job("remove", "Delete a service VM, with its data and no backup, as Delete VM in Servers does. "
                           "Remove its domains first. An external VM isn't OpenOrange's to remove, but your own server "
                           "brought in with oo vm join is: it leaves the Sunport, and the server itself stays as it is.")
    remove.add_argument("name", help="the service VM's name")
    confirm.risky(remove, "Delete the service VM {name}, with its data and no backup?")
    job("enroll", "Retry a service VM's enrollment in the Sunport network, as Retry enrollment in Servers does. "
                  "Nothing new is created.").add_argument("name", help="the service VM's name")
    forget = job("forget", "Forget a server OpenOrange doesn't manage that hasn't been seen for 24 hours, such as an "
                           "adopted agent's own server that was deleted: the Sunport stops trusting it and OpenOrange drops "
                           "its record of it, so deleting its agent can finish. An administrator's; a VM OpenOrange "
                           "manages is deleted with its agent or oo vm remove instead.")
    forget.add_argument("name", help="the server's enrolled name: an adopted agent's ID")
    confirm.risky(forget, "Forget the server {name}? The Sunport stops trusting it for good.")
    about = ("Bring your own server in as a service VM: print the one-time line you run as root on it, within an hour. "
             "It joins the Sunport's private network, and the Sunport's routes, with its sign-in, reach the one port they "
             "publish; the host agent there lets only the Sunport reach that port. The Sunport gets no way into the "
             "server. It takes hosts.manage, with a person's own login: an "
             "agent's key never makes the line (person_required), since the server it joins gets the traffic of the "
             "Sunport's signed-in people.")
    joining = commands.add_parser("join", parents=[connection], help=about, description=about, epilog=(
        "examples:\n"
        "  oo vm join erp --purpose \"Our ERP\"\n"
        "  oo vm domains put erp app erp.team.example.com --port 8080"))
    joining.add_argument("name", help="the service VM's name: lowercase letters, digits and single dashes, from a letter")
    joining.add_argument("--purpose", required=True, help="what it is for, in one line")
    joining.add_argument("--owner", help="who looks after it; your own name when left out")

    about = ("List, refresh, add, change and remove the domains of service VMs and agents' VMs, and forward domains on the "
             "Sunport's own edge gateways to any server, as Domains & routes in Servers does.")
    domains = commands.add_parser("domains", parents=[connection], help=about, description=about, epilog=(
        "examples:\n"
        "  oo vm domains list\n"
        "  oo vm domains refresh\n"
        "  oo vm domains put web-1 shop shop.example.com --gateway edge-1\n"
        "  oo vm domains put web-1 shop shop.example.com --gateway edge-2 --from-gateway edge-1\n"
        "  oo vm domains put web-1 docs docs.team.example.com --direct\n"
        "  oo vm domains put --agent hermes-desk desk desk.team.example.com --port 8642\n"
        "  oo vm domains put --agent hermes-desk hooks hooks.team.example.com --port 8643 --public\n"
        "  oo vm domains sign-in --agent hermes-desk desk on\n"
        "  oo permissions add --agent hermes-desk --permission hosts.routes.manage:agents/hermes-desk --permission jobs.create:agents/hermes-desk\n"
        "  oo vm domains people web-1 shop\n"
        "  oo permissions add --team Sales --permission services.use:services/shop.team.example.com\n"
        "  oo permissions add --agent ved-bot --permission services.use:services/shop.team.example.com\n"
        "  oo vm domains token shop.team.example.com\n"
        "  oo vm domains open shop.team.example.com --path /orders\n"
        "  oo vm domains remove web-1 shop\n"
        "  oo vm domains remove --agent hermes-desk desk\n"
        "  oo vm domains forward app app.team.example.com --gateway team-edge --to 203.0.113.10\n"
        "  oo vm domains forward vnc vnc.team.example.com --gateway team-edge --to 203.0.113.10 --tls-name 203.0.113.10 --path /ru/ --origin-check --no-cookies\n"
        "  oo vm domains unforward vnc"))
    routes = domains.add_subparsers(dest="domains_command")
    routes.add_parser("list", parents=[connection], help="the last domain list OpenOrange gave, with the latest route changes")
    refresh = routes.add_parser("refresh", parents=[connection], help="ask OpenOrange for the domain list again")
    put = routes.add_parser("put", parents=[connection], help="add a domain to a service VM or an agent's VM, or change its route",
                            description=(
        "Add a domain to a service VM, or with --agent to an agent's VM, or change the route it has. --gateway publishes "
        "it on that edge gateway, and with --from-gateway moves it there from another; once the new gateway serves it, "
        "--confirm-cutover finishes the move. --direct points a name under the Sunport's domain straight at the VM, and "
        "--port publishes one port of the VM through the Sunport. A new route through the Sunport asks for the "
        "OpenOrange sign-in at its name: only administrators, the people given access there (oo vm domains people) and, "
        "on an agent's VM, the people who may use the agent, signed in to this Sunport, reach the app, whose own login "
        "stays. --public serves it to anyone "
        "instead; a route the Sunport serves already keeps what it has, and oo vm domains sign-in changes it. It takes "
        "hosts.routes.manage and jobs.create on the VM (agents/AGENT or vms/NAME); --public, --gateway and --direct, "
        "which no sign-in guards, hosts.routes.public there too. The "
        "finished job says which DNS records the name needs, if any, and what it waits for."))
    remove_route = routes.add_parser("remove", parents=[connection], help="take a domain off its VM")
    for command in (put, remove_route):
        command.add_argument("service", metavar="VM", help="the service VM's name, or with --agent the agent's ID")
        command.add_argument("route", metavar="ROUTE", help="the route's name on the VM: lowercase letters, digits and "
                                                            "dashes, from a letter; an existing one changes that route")
        command.add_argument("--agent", action="store_true", help="VM is an agent's ID: its VM")
    put.add_argument("hostname", help="the domain, without a protocol or path")
    connection_options = put.add_mutually_exclusive_group(required=True)
    connection_options.add_argument("--gateway", metavar="GATEWAY", help="the edge gateway, from oo vm domains list")
    connection_options.add_argument("--direct", action="store_true", help="a name under the Sunport's domain, straight to the VM")
    connection_options.add_argument("--port", type=int, help="the VM's port to publish through the Sunport, not 22")
    put.add_argument("--from-gateway", metavar="GATEWAY", help="with --gateway: the gateway the route moves from")
    put.add_argument("--confirm-cutover", action="store_true", help="with --from-gateway: finish the move to --gateway")
    put.add_argument("--public", action="store_true", help="with --port: serve it to anyone, without the OpenOrange sign-in")
    confirm.risky(remove_route, remove_route_change)
    sign_in = routes.add_parser("sign-in", parents=[connection], help="turn a route's OpenOrange sign-in on or off",
                                description=(
        "Turn the OpenOrange sign-in at the name of a route through the Sunport (put --port) on or off, as its menu in "
        "Domains & routes does. On, only administrators, the people given access there (oo vm domains people) and, on an "
        "agent's VM, the people who may use the agent, signed in to this Sunport, reach the app, from the Sunport's next "
        "look at its routes, within a minute; off, anyone with its address does, at once. Edge and direct routes don't "
        "pass the Sunport's nginx and have no such sign-in. oo vm domains list says which routes are open to anyone. "
        "It takes hosts.routes.manage on the VM, and off hosts.routes.public there too."))
    sign_in.add_argument("service", metavar="VM", help="the service VM's name, or with --agent the agent's ID")
    sign_in.add_argument("route", metavar="ROUTE", help="the route's name on the VM")
    sign_in.add_argument("state", choices=("on", "off"), help="on asks for the sign-in; off serves the route to anyone")
    sign_in.add_argument("--agent", action="store_true", help="VM is an agent's ID: its VM")
    confirm.risky(sign_in, sign_in_change)
    people = routes.add_parser("people", parents=[connection], help="who may sign in at a route through the Sunport",
                               description=(
        "Print who may sign in at the name of a route through the Sunport while its OpenOrange sign-in is on, as Who can "
        "sign in in its menu in Domains & routes shows it: everyone in this Sunport with their access, administrator, "
        "granted (services.use at the route's name, by their own grant or their team's), agent (on an agent's VM, "
        "whoever may use the agent) or null, and the IDs of their own grants there. resource names what to grant: "
        "oo permissions add --user PERSON or --team TEAM with --permission services.use:RESOURCE lets them in, and oo "
        "permissions remove ID lets them out, from their next request. signIn says whether the route asks at all. "
        "The app hears who signed in from X-OpenOrange-Person-Id, -Login, -Email and -Name, all but the ID "
        "percent-encoded. It takes people.read and settings.read."))
    people.add_argument("service", metavar="VM", help="the service VM's name, or with --agent the agent's ID")
    people.add_argument("route", metavar="ROUTE", help="the route's name on the VM")
    people.add_argument("--agent", action="store_true", help="VM is an agent's ID: its VM")
    route_token = routes.add_parser("token", parents=[connection], help="a route token: an agent calls a route's app as itself",
                                    description=(
        "Make a route token, as the agent signed in here with its own key, for the name of a route through the Sunport "
        "whose OpenOrange sign-in is on. Send it in the X-OpenOrange-Route-Token header with each request to that name: "
        "the app hears this agent from X-OpenOrange-Agent-Id and -Name (percent-encoded), and the app's own Authorization "
        "header goes on to it as it is. The token works at that name alone, until expiresAt (an hour, or --expires-in "
        "seconds, at most 12 hours, never past the agent's key: made in a chat turn, with that turn's key, it ends with the "
        "turn), and only while the agent holds its own grant of "
        "services.use at that name exactly, which an administrator gives with oo permissions add --agent AGENT "
        "--permission services.use:services/HOSTNAME; a wider grant lets no agent in. --output FILE keeps the answer, "
        "the token in it, in a protected file instead of printing it, out of the chat it runs in. Never send it to "
        "another name. People sign in at the name instead."))
    route_token.add_argument("hostname", help="the route's name, without a protocol or path")
    route_token.add_argument("--expires-in", type=int, metavar="SECONDS", help="how long it lasts: 60 to 43200; an hour when left out")
    route_token.add_argument("--output", metavar="FILE", help="keep the answer, with the token, in this file (mode 0600) instead of printing it")
    route_open = routes.add_parser("open", parents=[connection], help="a one-time link that signs an agent's managed browser in at a route",
                                   description=(
        "Make a one-time link that signs the managed browser of the agent signed in here, with its own key, in at the "
        "name of a route through the Sunport whose OpenOrange sign-in is on, as itself: open url in that browser within "
        "a minute. The app hears this agent from X-OpenOrange-Agent-Id and -Name. The browser's session there lasts until "
        "sessionExpiresAt (12 hours at most, never past the agent's key, so a chat turn's ends with the turn), and only "
        "while the agent holds services.use there, as for oo vm domains token."))
    route_open.add_argument("hostname", help="the route's name, without a protocol or path")
    route_open.add_argument("--path", help="the page to open at that name, from /; its first page when left out")
    forward = routes.add_parser("forward", parents=[connection], help="forward a domain on the Sunport's own edge gateway to any server",
                                description=(
        "Publish a domain on an edge gateway this Sunport owns and forward it straight to a server by its public IPv4 "
        "address: an agent VM, a service VM or any other server. The gateway reaches it over HTTPS and checks its "
        "certificate for --tls-name, the domain itself unless given. The same ROUTE with the same domain and gateway "
        "changes the server and the options; --from-gateway moves it to another of the Sunport's gateways, and "
        "--confirm-cutover finishes the move. The finished job says which DNS records the domain needs, if any."))
    forward.add_argument("route", metavar="ROUTE", help="the route's name: lowercase letters, digits and dashes, from a letter")
    forward.add_argument("hostname", help="the domain, without a protocol or path")
    forward.add_argument("--gateway", metavar="GATEWAY", required=True, help="an edge gateway this Sunport owns, from oo vm domains list")
    forward.add_argument("--to", metavar="ADDRESS[:PORT]", required=True, help="the server's public IPv4 address, and its HTTPS port (443)")
    forward.add_argument("--tls-name", metavar="NAME", help="the name the server's certificate is for, such as its address for an IP certificate")
    forward.add_argument("--path", metavar="PREFIX", action="append", help="only this path prefix reaches the server, such as /app/; repeat it")
    forward.add_argument("--origin-check", action="store_true", help="refuse other sites' pages (403), as for WebSockets")
    forward.add_argument("--no-cookies", action="store_true", help="drop cookies in both directions")
    forward.add_argument("--from-gateway", metavar="GATEWAY", help="the gateway the route moves from to --gateway")
    forward.add_argument("--confirm-cutover", action="store_true", help="with --from-gateway: finish the move to --gateway")
    unforward = routes.add_parser("unforward", parents=[connection], help="stop forwarding a domain to its server")
    unforward.add_argument("route", metavar="ROUTE", help="the route's name")
    confirm.risky(unforward, "Stop forwarding the route {route}?")
    for command in (refresh, put, remove_route, forward, unforward):
        command.add_argument("--no-wait", action="store_true", help="print the accepted job instead of following it")
        wait_options(command)
    add_edge_parsers(commands, connection, wait_options)
    add_volume_parsers(commands, connection, wait_options)


def add_edge_parsers(commands, connection, wait_options) -> None:
    about = ("List, create and remove the edge gateways this Sunport owns, take one offline or apply its settings again, "
             "choose which serves the Sunport's web and its model calls, and turn their failover on or off. Every "
             "finished job is the list: each gateway with its status, health, location, size, monthly price and whether "
             "it is in use, and the gateway and failover of the web and of model calls.")
    edges = commands.add_parser("edges", parents=[connection], help="the Sunport's own edge gateways", description=about,
                                epilog=(
        "examples:\n"
        "  oo vm edges list\n"
        "  oo vm edges create team-edge --name 'Team edge' --provider PROVIDER --region REGION --size SIZE --price USD\n"
        "  oo vm edges status team-edge offline\n"
        "  oo vm edges route --web team-edge --inference direct\n"
        "  oo vm edges failover web on --backup team-edge-2\n"
        "  oo vm edges remove team-edge"))
    actions = edges.add_subparsers(dest="edges_command")
    listed = actions.add_parser("list", parents=[connection], help="the gateways, and what serves the web and model calls")
    create = actions.add_parser("create", parents=[connection], help="create a gateway on a new paid server", description=(
        "Create an edge gateway this Sunport owns, on a new server of a size from oo vm inventory's catalog (any provider "
        "but AWS), charged monthly until it is removed. --price is that size's monthlyListUsd, which confirms it; leave it "
        "out for a size with none. A price that changed is refused with the price now (edge_price_changed)."))
    create.add_argument("gateway", metavar="ID", help="the gateway's ID: lowercase letters, digits and dashes")
    create.add_argument("--name", required=True, help="what to call it")
    create.add_argument("--provider", required=True, help="the provider, as oo vm inventory lists it")
    create.add_argument("--region", required=True, help="the region")
    create.add_argument("--size", required=True, help="the size")
    create.add_argument("--node", help="on OpenOrange capacity, this node")
    create.add_argument("--price", metavar="USD", help="the size's monthlyListUsd from oo vm inventory")
    confirm.risky(create, edge_create_change)
    status = actions.add_parser("status", parents=[connection], help="take a gateway offline, or apply its settings again")
    status.add_argument("gateway", metavar="ID", help="the gateway's ID")
    status.add_argument("state", choices=("onboarding", "offline"),
                        help="onboarding applies its settings again and tests it; offline takes it out of service")
    remove = actions.add_parser("remove", parents=[connection], help="remove a gateway and destroy its server")
    remove.add_argument("gateway", metavar="ID", help="the gateway's ID")
    confirm.risky(remove, "Remove the edge gateway {gateway} and destroy its server?")
    route = actions.add_parser("route", parents=[connection], help="choose the gateways serving the web and model calls")
    route.add_argument("--web", required=True, metavar="ID|direct", help="the gateway serving the Sunport's web, or direct")
    route.add_argument("--inference", required=True, metavar="ID|direct",
                       help="the gateway serving the Sunport's model calls, or direct")
    failover = actions.add_parser("failover", parents=[connection], help="turn edge failover on or off")
    failover.add_argument("surface", choices=("web", "inference"), help="the web or model calls")
    failover.add_argument("state", choices=("on", "off"), help="on or off")
    failover.add_argument("--backup", action="append", metavar="ID",
                          help="with on: a gateway it fails over to, in order; give one or two")
    paused = failover.add_mutually_exclusive_group()
    paused.add_argument("--pause", action="store_true", help="hold failover without turning it off")
    paused.add_argument("--resume", action="store_true", help="let a paused failover act again")
    for command in (listed, create, status, remove, route, failover):
        command.add_argument("--no-wait", action="store_true", help="print the accepted job instead of following it")
        wait_options(command)


def add_volume_parsers(commands, connection, wait_options) -> None:
    about = ("List, add, grow, attach, detach and delete volumes: extra disks for agents' and service VMs on OpenOrange "
             "capacity, as a VM's Disks in Servers does. A volume is paid by its size each month, at the price oo vm "
             "volumes list shows (priceUsdPerGbMonth), with the limits it shows. On an agent's VM it is formatted (only "
             "when new) and mounted; on a service VM the job's result gives the script that mounts it, for oo vm exec "
             "--script -. Volumes aren't in backups or pre-update snapshots. Grow a VM's own disk (oo vm resize) for the "
             "system and its apps; add a volume for data that grows on its own.")
    volumes = commands.add_parser("volumes", parents=[connection], help="the extra disks of agents' and service VMs",
                                  description=about, epilog=(
        "examples:\n"
        "  oo vm volumes list\n"
        "  oo vm volumes add web-1 --name files --size 50 --price USD\n"
        "  oo vm volumes add --agent support-bot --name data --size 20 --mount /srv/data --price USD\n"
        "  oo vm volumes grow VOLUME_ID --size 100 --price USD\n"
        "  oo vm volumes detach VOLUME_ID\n"
        "  oo vm volumes attach VOLUME_ID web-2\n"
        "  oo vm volumes delete VOLUME_ID --name files\n"
        "  oo vm volumes cancel-delete VOLUME_ID"))
    actions = volumes.add_subparsers(dest="volumes_command")
    listed = actions.add_parser("list", parents=[connection],
                                help="the volumes, their limits and price, and each VM's room for them")
    add = actions.add_parser("add", parents=[connection], help="add a volume to a VM, and mount it", description=(
        "Add a volume to a VM and mount it at --mount, /data/NAME by default. --price is its monthly list price, --size "
        "times priceUsdPerGbMonth from oo vm volumes list, which you accept; without it the job fails with the price to "
        "accept (vm_volume_price_confirmation_required). A VM whose server has no room fails with vm_volume_no_room; "
        "--move moves it first to a server that has, off while its disk copies. A volume the job added but couldn't "
        "mount, as on a VM that was off, is mounted by the same command again."))
    add.add_argument("vm", metavar="NAME", help="the service VM's name, or with --agent the agent's ID")
    add.add_argument("--agent", action="store_true", help="NAME is an agent ID: its VM")
    add.add_argument("--name", required=True, help="the volume's name: lowercase letters, digits and dashes, from a letter")
    add.add_argument("--size", required=True, type=int, metavar="GB", help="its size in GB")
    add.add_argument("--mount", metavar="PATH", help="where it is mounted, an empty folder outside the system's own")
    add.add_argument("--price", metavar="USD", help="its monthly list price, which you accept")
    add.add_argument("--move", action="store_true", help="move the VM to a server with room first; it is off meanwhile")
    confirm.risky(add, volume_add_change)
    grow = actions.add_parser("grow", parents=[connection], help="grow a volume; a running VM restarts for about a minute",
                              description=("Grow a volume to --size GB; volumes never shrink. Its VM, if running, restarts "
                                           "for about a minute, and its filesystem grows. --price is the new monthly list "
                                           "price, which you accept."))
    grow.add_argument("volume", metavar="VOLUME_ID", help="the volume's ID, from oo vm volumes list")
    grow.add_argument("--size", required=True, type=int, metavar="GB", help="its new size in GB")
    grow.add_argument("--price", metavar="USD", help="its new monthly list price, which you accept")
    confirm.risky(grow, volume_grow_change)
    attach = actions.add_parser("attach", parents=[connection], help="attach a detached volume to a VM on its server, and mount it")
    attach.add_argument("volume", metavar="VOLUME_ID", help="the volume's ID")
    attach.add_argument("vm", metavar="NAME", help="the service VM's name, or with --agent the agent's ID")
    attach.add_argument("--agent", action="store_true", help="NAME is an agent ID: its VM")
    confirm.risky(attach, "Attach the volume {volume} to the VM {vm}?")
    detach = actions.add_parser("detach", parents=[connection], help="unmount a volume and detach it from its VM",
                                description=("Unmount a volume on its VM and detach it. It keeps its files, and is charged "
                                             "while it is kept. On a running service VM, run the unmount script the "
                                             "refusal gives as root there first, then detach it again with --unmounted."))
    detach.add_argument("volume", metavar="VOLUME_ID", help="the volume's ID")
    detach.add_argument("--unmounted", action="store_true", help="a running service VM: you unmounted it there already")
    confirm.risky(detach, "Detach the volume {volume} from its VM? It stays charged while it is kept.")
    delete = actions.add_parser("delete", parents=[connection], help="delete a detached volume once its hold ends",
                                description=("Delete a detached volume. OpenOrange keeps it until deleteAfter, when its data "
                                             "is deleted for good; oo vm volumes cancel-delete takes it back meanwhile. It "
                                             "takes a person who is an administrator."))
    delete.add_argument("volume", metavar="VOLUME_ID", help="the volume's ID")
    delete.add_argument("--name", required=True, help="the volume's name, which confirms it")
    confirm.risky(delete, "Delete the volume {name} ({volume})? Its data is deleted once its hold ends, unless the "
                          "deletion is cancelled first.")
    cancel = actions.add_parser("cancel-delete", parents=[connection], help="take a volume's deletion back during its hold")
    cancel.add_argument("volume", metavar="VOLUME_ID", help="the volume's ID")
    for command in (listed, add, grow, attach, detach, delete, cancel):
        command.add_argument("--no-wait", action="store_true", help="print the accepted job instead of following it")
        wait_options(command)


def volume_add_change(args) -> str:
    vm = f"the VM of {args.vm}" if args.agent else f"the VM {args.vm}"
    price = (f" at ${args.price} a month at list price" if args.price
             else ", at its monthly list price (the job answers with it, to accept with --price)")
    move = " Its VM first moves to another server, off while its disk copies." if args.move else ""
    return f"Add a {args.size} GB volume {args.name} to {vm}{price}?{move}"


def volume_grow_change(args) -> str:
    price = f" at ${args.price} a month at list price" if args.price else ""
    return f"Grow the volume {args.volume} to {args.size} GB{price}? A running VM restarts for about a minute."


def volume_params(args) -> dict:
    """The job of an oo vm volumes command, as its parameters."""
    command = args.volumes_command
    vm = {"kind": "agent" if getattr(args, "agent", False) else "service", "name": getattr(args, "vm", None)}
    price = {"acceptMonthlyListUsd": args.price} if getattr(args, "price", None) else {}
    if command == "add":
        return {**vm, "volume": args.name, "sizeGb": args.size, **({"mountPath": args.mount} if args.mount else {}), **price,
                **({"move": True} if args.move else {})}
    if command == "grow":
        return {"volume": args.volume, "sizeGb": args.size, **price}
    if command == "attach":
        return {**vm, "volume": args.volume}
    if command == "detach":
        return {"volume": args.volume, **({"unmounted": True} if args.unmounted else {})}
    if command == "delete":
        return {"volume": args.volume, "confirmName": args.name}
    if command == "cancel-delete":
        return {"volume": args.volume, "cancel": True}
    return {}


def edge_create_change(args) -> str:
    price = f" at ${args.price} a month" if args.price else ""
    return f"Create the edge gateway {args.gateway} on a new paid server{price}?"


def edge_params(args) -> dict:
    """The job of an oo vm edges command, as its parameters."""
    command = args.edges_command
    if command == "create":
        compute = {"provider": args.provider, "region": args.region, "size": args.size,
                   **({"capacityNodeId": args.node} if args.node else {})}
        return {"id": args.gateway, "name": args.name, "compute": compute, "monthlyListUsd": args.price}
    if command == "status":
        return {"gatewayId": args.gateway, "status": args.state}
    if command == "remove":
        return {"gatewayId": args.gateway}
    if command == "route":
        return {"web": None if args.web == "direct" else args.web,
                "inference": None if args.inference == "direct" else args.inference}
    if command == "failover":
        return {"surface": args.surface, "enabled": args.state == "on", **({"backupGatewayIds": args.backup} if args.backup else {}),
                **({"paused": True} if args.pause else {"paused": False} if args.resume else {})}
    return {}


def remove_route_change(args) -> str:
    vm = f"the VM of {args.service}" if args.agent else f"the VM {args.service}"
    return f"Take the domain route {args.route} off {vm}?"


def sign_in_change(args) -> str | None:
    """Turning a route's sign-in off opens its app to anyone, so it is confirmed first; turning it on isn't."""
    if args.state != "off":
        return None
    vm = f"the VM of {args.service}" if args.agent else f"the VM {args.service}"
    return f"Turn off the OpenOrange sign-in of the route {args.route} on {vm}? Anyone with its address will reach it."


def public_routes(listing) -> list[str]:
    """A line for each route through the Sunport the list says is open to anyone (routeSignIn), with how to close it."""
    lines = []
    for item in (listing.get("routeSignIn") if isinstance(listing, dict) else None) or []:
        if not isinstance(item, dict) or item.get("signIn") != "public":
            continue
        vm = f"--agent {item['agent']}" if isinstance(item.get("agent"), str) else item.get("service")
        lines.append(f"{item.get('hostname')} is open to anyone. Turn its OpenOrange sign-in on with: "
                     f"oo vm domains sign-in {vm} {item.get('route')} on")
    return lines


def power_change(args) -> str | None:
    """Stopping and rebooting are confirmed first, as the power menu in Compute does; starting isn't."""
    vm = f"the VM {'of ' if args.agent else ''}{args.name}"
    return {"stop": f"Stop {vm}? It is still charged while it is off.", "reboot": f"Reboot {vm}?"}.get(args.power_action)


def is_size(size: str) -> bool:
    """An OpenOrange capacity profile's id, not a short name oo once took for one."""
    return PROFILE.fullmatch(size) is not None and size.upper() not in SHORT_SIZES


def resize_size(args, credential) -> str:
    """The size a resize names: an OpenOrange capacity profile's id. Any other, such as a short name oo once took, is
    refused with the sizes the VM can take, so the next try can name one."""
    if is_size(args.size):
        return args.size
    sizes = vm_sizes(args, credential)
    raise CliError("invalid_vm_size", f"{args.size} isn't a size's id. The VM's sizes are {listed(sizes)}." if sizes
                   else "Give a size's id from the VM's resize sizes in oo vm inventory.")


def listed(sizes: list[dict]) -> str:
    """The VM's sizes as a refusal names them: its own, the ones that fit only keeping its disk, and the ones its server
    has no room for marked."""
    return ", ".join(f"{size['size']} (its size now)" if size.get("current")
                     else f"{size['size']} (fits only with --keep-disk)" if keeps_disk(size)
                     else f"{size['size']} (fits on another server, with --move)" if moves(size)
                     else f"{size['size']} (no room on its server)" if size.get("fits") is False else size["size"]
                     for size in sizes)


def keeps_disk(size: dict) -> bool:
    """A size that doesn't fit with its disk but does when the VM keeps its own (--keep-disk)."""
    return size.get("fits") is False and size.get("fitsOnlyKeepingDisk") is True


def moves(size: dict) -> bool:
    """A size that doesn't fit on the VM's server but does on another, which the VM moves to (--move)."""
    return size.get("fits") is False and size.get("fitsByMoving") is True


def no_room(args, credential, refusal: dict, sizes: list[dict] | None = None) -> CliError:
    """A size the VM's server has no room for, which the Sunport refused before anything was queued or approved: its
    sentence and shortfall, with the sizes a Compute read now says fit, those that fit keeping the VM's disk, and those
    that fit on another server it moves to."""
    if sizes is None:
        sizes = vm_sizes(args, credential)
    fitting = [size["size"] for size in sizes if size.get("fits") is True and not size.get("current")]
    keeping = [size["size"] for size in sizes if keeps_disk(size)]
    moving = [size["size"] for size in sizes if moves(size)]
    message = str(refusal.get("message") or "The VM's server has no room for that size.")
    if fitting:
        message += f" Sizes that fit now: {', '.join(fitting)}."
    if keeping:
        message += f" Sizes that fit if it keeps its disk, with --keep-disk: {', '.join(keeping)}."
    if moving:
        message += (f" Sizes that fit on another server, with --move (the VM is off while its disk copies): "
                    f"{', '.join(moving)}.")
    if sizes and not fitting and not keeping and not moving:
        message += " No other size fits on its server now."
    return CliError("vm_resize_no_room", message, **{key: refusal[key] for key in ("short", "size", "fitsOnlyKeepingDisk",
                                                                                   "fitsByMoving")
                                                      if isinstance(refusal.get(key), (str, bool))})


def vm_sizes(args, credential) -> list[dict]:
    """The sizes the VM may move to, as a Compute read lists them now (its resize sizes, without support's), each with
    whether it is the VM's size now (`current`) and its server has room for it (`fits`). None with --no-wait, or when
    the read fails, isn't done within SIZES_READ_SECONDS or doesn't list the VM. It prints nothing of its own, so the
    refusal is the command's only answer."""
    if args.no_wait:
        return []
    try:
        submitted = jobs.submit(credential, "hosts.compute", {})
        result = jobs.poll(credential, submitted["job"]["id"], min(args.timeout, SIZES_READ_SECONDS), args.interval)
    except (CliError, transport.RequestFailure, OSError, UnicodeError):
        return []
    job = result.get("job") or {}
    inventory = (job.get("result") or {}).get("inventory") if job.get("status") == "succeeded" else None
    kind, key = ("agent", "botId") if args.agent else ("service", "name")
    for resource in (inventory or {}).get("resources") or []:
        if isinstance(resource, dict) and resource.get("kind") == kind and resource.get(key) == args.name:
            return [size for size in (resource.get("resize") or {}).get("sizes") or []
                    if isinstance(size, dict) and isinstance(size.get("size"), str) and not size.get("staffOnly")]
    return []


def resize_change(args) -> str | None:
    """A new size is confirmed first, as Resize in Compute confirms it, and says when it restarts the VM. One that isn't
    a size asks nothing: it is refused, with the VM's sizes, before the resize is sent."""
    if not is_size(args.size):
        return None
    vm = f"the VM {'of ' if args.agent else ''}{args.name}"
    if args.price:
        # A Hetzner VM: Hetzner powers it off to change its type.
        restart = " It is powered off for one to three minutes, and everything on it stops meanwhile." if args.restart else ""
        disk = (" Its disk grows to the new size's, which can't be undone: it can't move back to a size with a smaller "
                "disk." if args.grow_disk else "")
        return f"Resize {vm} to {args.size} at ${args.price} a month?{restart}{disk}"
    if args.move:
        return (f"Resize {vm} to {args.size}, moving it to another server? Its server has no room: the VM is off while its "
                "disk copies, and everything on it stops meanwhile, then it starts there with everything on it.")
    restart = " It restarts, and everything on it stops for about 10 seconds." if args.restart else ""
    disk = " It keeps its current disk: only its CPUs and memory change." if args.keep_disk else ""
    return f"Resize {vm} to {args.size}?{restart}{disk}"


def grow_disk_change(args) -> str:
    """A disk grow is confirmed first, as Compute confirms it, with its price and whether it restarts the VM."""
    price = f" at ${args.price} a month at list price for all the space its grows added" if args.price else ""
    applies = (" It restarts now, and its agent is unavailable for about 10 seconds plus its start." if args.restart
               else " Nothing restarts now: the space arrives when the VM next starts.")
    return f"Grow the disk of the VM of {args.agent} to {args.size_gb} GB{price}? It can't shrink again.{applies}"


def plan_params(args) -> dict:
    """A plan request as New server sends it; Sunport and Clem access stay the API's defaults unless --owner-only."""
    provider = args.provider or CAPACITY
    if (args.node or args.no_public_ip) and provider != CAPACITY:
        raise CliError("invalid_vm_request", "--node and --no-public-ip are for OpenOrange capacity.")
    compute = {"provider": provider, "size": args.size, **({"region": args.region} if args.region else {}),
               **({"capacityNodeId": args.node} if args.node else {})}
    params = {"name": args.name, "purpose": args.purpose, "compute": compute}
    if args.ssh_key:
        params["sshPublicKey"] = servers.public_key(args.ssh_key)
    if args.ssh_from:
        params["sshSourceIps"] = servers.addresses(args.ssh_from)
    if args.public_web:
        params["publicWebIngressEnabled"] = True
    if args.no_public_ip:
        params["networkMode"] = "private_nat"
    if args.owner_only:
        params.update(sunportAccess=False, clemAccess=False)
    return params


def forward_params(args) -> dict:
    """A route to a server, as Routes to servers on Domains & routes sends it."""
    if args.domains_command == "unforward":
        return {"route": args.route, "confirmation": args.route}
    if args.confirm_cutover and not args.from_gateway:
        raise CliError("invalid_vm_request", "--confirm-cutover goes with --from-gateway.")
    address, _, port = args.to.partition(":")
    if port and not port.isdigit():
        raise CliError("invalid_vm_request", "--to takes ADDRESS or ADDRESS:PORT, such as 203.0.113.10:443.")
    upstream = {"address": address, **({"port": int(port)} if port else {}), **({"tlsServerName": args.tls_name} if args.tls_name else {})}
    return {"route": args.route, "specification": {
        "hostname": args.hostname, "gatewayId": args.gateway, "upstream": upstream,
        **({"paths": args.path} if args.path else {}), **({"originCheck": True} if args.origin_check else {}),
        **({"cookies": False} if args.no_cookies else {}),
        **({"fromGatewayId": args.from_gateway} if args.from_gateway else {}),
        **({"confirmDnsCutover": True} if args.confirm_cutover else {})}}


def route_params(args) -> dict:
    # An agent's VM goes by the agent's ID, a service VM by its name.
    vm = {"agent": args.service} if args.agent else {"service": args.service}
    if args.domains_command == "remove":
        return {**vm, "route": args.route, "confirmation": args.route}
    if (args.from_gateway or args.confirm_cutover) and not args.gateway or args.confirm_cutover and not args.from_gateway:
        raise CliError("invalid_vm_request", "--from-gateway goes with --gateway, and --confirm-cutover with both.")
    if args.public and args.port is None:
        raise CliError("invalid_vm_request", "--public goes with --port: only a route through the Sunport has the sign-in.")
    specification = ({"hostname": args.hostname, "mode": "direct"} if args.direct
                     else {"hostname": args.hostname, "mode": "sunport", "port": args.port} if args.port is not None
                     else {"hostname": args.hostname, "gatewayId": args.gateway,
                           **({"fromGatewayId": args.from_gateway} if args.from_gateway else {}),
                           **({"confirmDnsCutover": True} if args.confirm_cutover else {})})
    return {**vm, "route": args.route, "specification": specification, **({"signInRequired": False} if args.public else {})}


def run(args, credential) -> int:
    command = args.vm_command
    domains = getattr(args, "domains_command", None)
    if command == "domains" and domains == "list":
        raw = transport.run_buffered(transport.Request(method="GET", path="/api/v1/service-domains",
                                                       base_url=credential.origin, token=credential.token))
        try:
            listing = transport.decode_json(raw)
        except (ValueError, UnicodeError):
            raise CliError("invalid_response", "The Sunport returned an invalid answer.") from None
        print(dumps(listing))
        # The list says it in its routeSignIn too; a person reads it here.
        for line in public_routes(listing):
            print(line, file=sys.stderr)
        return 0
    if command == "domains" and domains == "people":
        vm = {"agent": args.service} if args.agent else {"service": args.service}
        return transport.run_request(transport.Request(
            method="GET", path="/api/v1/service-domains/people", base_url=credential.origin, token=credential.token,
            queries=tuple(f"{name}={value}" for name, value in {**vm, "route": args.route}.items())))
    if command == "domains" and domains in ("token", "open"):
        option = ({"expiresIn": args.expires_in} if args.expires_in is not None else {}) if domains == "token" \
            else ({"path": args.path} if args.path else {})
        output = getattr(args, "output", None)
        return transport.run_request(transport.Request(
            method="POST", path=f"/api/v1/service-domains/route-{domains}", base_url=credential.origin, token=credential.token,
            json_value={"hostname": args.hostname, **option}, output_path=output, overwrite=bool(output)))
    if command == "domains" and domains == "sign-in":
        vm = {"agent": args.service} if args.agent else {"service": args.service}
        return transport.run_request(transport.Request(
            method="POST", path="/api/v1/service-domains/sign-in", base_url=credential.origin, token=credential.token,
            json_value={**vm, "route": args.route, "signInRequired": args.state == "on"}))
    if command == "requests":
        return transport.run_request(transport.Request(method="GET", path="/api/v1/agent-server-requests",
                                                       base_url=credential.origin, token=credential.token))
    if command == "join":
        return join(args, credential)
    if command in {"get", "describe"}:
        kind = "agent" if args.agent else "instance" if args.sunport_server else "edge" if args.edge else "vm"
        if command == "describe":
            return transport.run_request(transport.Request(method="PUT", path="/api/v1/vm-descriptions",
                                                           json_value={kind: args.name, "description": args.description},
                                                           base_url=credential.origin, token=credential.token))
        listing = auth.request(credential.origin, "GET", "/api/v1/vm-access", token=credential.token)
        resource_kind = "service" if kind == "vm" else kind
        row = next((row for row in listing.get("machines", [])
                    if row.get("kind") == resource_kind and row.get("name") == args.name), None)
        if row is None and kind in {"vm", "agent"}:
            collection, key = ("vms", "name") if kind == "vm" else ("agentVms", "agent")
            row = next((row for row in listing.get(collection, []) if row.get(key) == args.name), None)
        if row is None:
            raise CliError("vm_not_found", "Use the server name and kind from oo vm list.")
        print(dumps(row))
        return 0
    if command == "rename":
        target = {"agent": args.name} if args.agent else {"vm": args.name}
        return transport.run_request(transport.Request(method="PUT", path="/api/v1/vm-names",
                                                       json_value={**target, "name": args.display_name},
                                                       base_url=credential.origin, token=credential.token))
    if command == "for-agent":
        return transport.run_request(transport.Request(method="PUT", path="/api/v1/vm-for-agent",
                                                       json_value={"vm": args.name, "agent": None if args.none else args.agent},
                                                       base_url=credential.origin, token=credential.token))
    if command == "decline":
        if not UUID.fullmatch(args.request_id):
            raise CliError("invalid_vm_request", "Use the request's ID, from oo vm requests.")
        return transport.run_request(transport.Request(
            method="POST", path=f"/api/v1/agent-server-requests/{args.request_id}/decline", json_value={},
            base_url=credential.origin, token=credential.token))
    if command == "edges":
        capability, params = EDGE_JOBS[args.edges_command], edge_params(args)
    elif command == "volumes":
        capability, params = VOLUME_JOBS[args.volumes_command], volume_params(args)
    elif command == "domains":
        capability = {"refresh": "hosts.domains", "put": "hosts.domain-put", "remove": "hosts.domain-remove",
                      "forward": "hosts.edge-route-put", "unforward": "hosts.edge-route-remove"}[domains]
        params = ({} if domains == "refresh" else forward_params(args) if domains in ("forward", "unforward")
                  else route_params(args))
    elif command == "inventory":
        capability, params = "hosts.compute", {}
    elif command == "plan":
        capability, params = "hosts.compute-plan", plan_params(args)
    elif command == "create":
        if not UUID.fullmatch(args.plan_id):
            raise CliError("invalid_vm_request", "Use the plan's job ID, from oo vm plan, or a request's plan_id, from oo vm requests.")
        capability, params = "hosts.compute-create", {"planJobId": args.plan_id}
    elif command == "power":
        capability = "hosts.power"
        params = {"kind": "agent" if args.agent else "service", "name": args.name, "powerAction": args.power_action,
                  **({"confirmName": args.name} if args.power_action == "stop" else {})}
    elif command == "resize":
        if not args.yes and is_size(args.size):
            sizes = vm_sizes(args, credential)
            target = next((size for size in sizes if size["size"] == args.size), None)
            if (target and target.get("fits") is False and target.get("short")
                    and not (args.keep_disk and keeps_disk(target))
                    and not (args.move and moves(target))):
                raise no_room(args, credential, target, sizes)
        args.risky_change = resize_change
        confirm.ask(args)
        capability = "hosts.resize"
        params = {"kind": "agent" if args.agent else "service", "name": args.name, "size": resize_size(args, credential),
                  **({"restart": True} if args.restart else {}),
                  **({"acceptMonthlyListUsd": args.price} if args.price else {}),
                  **({"growDisk": True} if args.grow_disk else {}),
                  **({"keepDisk": True} if args.keep_disk else {}),
                  **({"move": True} if args.move else {})}
    elif command == "grow-disk":
        capability = "hosts.agent-disk-grow"
        params = {"name": args.agent, "sizeGb": args.size_gb, **({"acceptMonthlyListUsd": args.price} if args.price else {}),
                  **({"restart": True} if args.restart else {})}
    elif command == "remove":
        capability, params = "hosts.service-remove", {"name": args.name, "confirmName": args.name}
    elif command == "forget":
        capability, params = "hosts.forget", {"name": args.name}
    else:
        capability, params = "hosts.service-enroll", {"name": args.name}
    try:
        submitted = jobs.submit(credential, capability, params)
    except transport.RequestFailure as exc:
        refusal = exc.details.get("body")
        if command == "resize" and isinstance(refusal, dict) and refusal.get("error") == "vm_resize_no_room":
            raise no_room(args, credential, refusal) from None
        raise
    if command != "inventory" or args.no_wait:
        return jobs.finish(args, credential, submitted)
    result = jobs.follow(credential, submitted["job"]["id"], args.timeout, args.interval,
                         token_file=getattr(args, "token_file", None), conversation_bound=submitted.get("conversationBound"),
                         completes_command=True)
    print(json.dumps(named(credential, result)))
    return jobs.exit_status(result)


def join(args, credential) -> int:
    """The one-time line that brings a person's own server in as the service VM args.name (POST /api/v1/hosts/own-servers)."""
    body = {"name": args.name, "purpose": args.purpose, **({"owner": args.owner} if args.owner else {})}
    try:
        made = auth.request(credential.origin, "POST", "/api/v1/hosts/own-servers", token=credential.token, body=body)
    except transport.RequestFailure as exc:
        answer = exc.details.get("body")
        error = answer.get("error") if isinstance(answer, dict) else None
        if error == "person_required":
            raise CliError(error, "A person makes this line, with their own sign-in (oo auth login): the server it joins "
                                  "gets the traffic of the Sunport's signed-in people, so an agent's key never can.") from None
        # Only a Sunport without the route answers 404 for it.
        if exc.code == "api_not_found":
            raise CliError("own_servers_unavailable", "This Sunport brings in your own servers only after its next "
                                                      "update.") from None
        if error == "own_servers_unavailable":
            raise CliError(error, "This Sunport can't queue the job that records your server with OpenOrange, so it "
                                  "brings in no servers of yours here.") from None
        raise
    if not isinstance(made.get("server_code"), str):
        raise CliError("invalid_response", "The Sunport returned no code.")
    line = f"curl -fsSL {credential.origin.rstrip('/')}/join/{made['server_code']}/service | sudo sh"
    print(dumps({**made, "command": line, "where": JOIN_WHERE}))
    return 0


def named(credential, result: dict) -> dict:
    """The finished machine list with the name people gave each VM here, as its displayName, and a note on each external
    one that OpenOrange doesn't manage it (EXTERNAL_NOTE)."""
    inventory = (result["job"].get("result") or {}).get("inventory") if result["job"].get("status") == "succeeded" else None
    if not isinstance(inventory, dict) or not isinstance(inventory.get("resources"), list):
        return result
    for resource in inventory["resources"]:
        if isinstance(resource, dict) and resource.get("managementMode") == "external":
            resource["note"] = OWN_SERVER_NOTE if resource.get("ownServer") is True else EXTERNAL_NOTE
    try:
        names = auth.request(credential.origin, "GET", "/api/v1/vm-names", token=credential.token).get("names") or []
    except (transport.RequestFailure, CliError) as exc:
        # A Sunport from before VM names has no such route, and no VM there has one. Any other failure still lists the
        # machines the job read, by the names they were made with.
        if isinstance(exc, transport.RequestFailure):
            failure = exc.details.get("status") or exc.code
        else:
            failure = exc.result["error"]["code"]
        if failure != 404:
            print(f"oo: couldn't read the names people gave these VMs ({failure}); they are listed by the names they "
                  "were made with.", file=sys.stderr)
        return result
    # By OpenOrange's ID for each VM, which the list and the names share.
    by_id = {item["id"]: item["name"] for item in names if isinstance(item, dict) and "id" in item and "name" in item} \
        if isinstance(names, list) else {}
    for resource in inventory["resources"]:
        if isinstance(resource, dict) and resource.get("id") in by_id:
            resource["displayName"] = by_id[resource["id"]]
    return result
