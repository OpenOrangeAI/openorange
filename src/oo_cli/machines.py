"""Machines: computers that join this Sunport's VM agents as OpenClaw nodes.

Each command calls one /api/v1/machines route, so permissions
and refusals are the API's: services.read to see machines, services.write to change them. Clem and
managed agents with the grant may read them; only people add, approve, change, revoke and remove them.

On a VM machine everyone works as its one Linux account:
ssh, cp and ls find the machine's VM in the list, then use the VM's terminal and files routes. The API lets
whoever works on it in as the machine's account, and a Sunport administrator's terminal as root; cp and ls
ask for the machine's account (as=member), as everyone there works.
"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path
from urllib.parse import quote

from . import auth, confirm, relay, transport, vm_files
from .display import dumps
from .errors import CliError

PATH = "/api/v1/machines"
# The machine's side of a copy: NAME:PATH, NAME its name or ID.
REMOTE = re.compile(r"([A-Za-z0-9][A-Za-z0-9 ._-]{0,47}):(.*)", re.DOTALL)
MACHINE_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
AGENT_ID = re.compile(r"[a-z0-9][a-z0-9_.-]{1,62}")
# How long oo machines env waits for the machine's answer: a read takes seconds once the executor takes it. An install
# it waits for can take longer; then it shows how far that got.
ENVIRONMENT_WAIT = 120
NOT_FOUND = {"machine_not_found", "pairing_not_found", "member_not_found", "person_not_found", "team_not_found",
             "vm_not_found", "agent_vm_not_found"}


def add_parser(groups, connection) -> None:
    group = groups.add_parser("machines", parents=[connection], help="computers agents run commands on, as OpenClaw nodes",
                              description=(
        "Connect a computer, such as your laptop, to agents of this Sunport as an OpenClaw node. Each agent, "
        "and every side bot on its VM, may then run commands on it, within the level and allowlist set for that "
        "agent: run takes only the "
        "programs on the allowlist, full takes any, and read only finds programs. On Windows, agents use "
        "machine_run on the listed programs. It refuses known shells, interpreters and script extensions. "
        "Keep renamed copies of those programs off the allowlist. "
        "It needs the Sunport's "
        "Machines service, and works for the VM agents that service lists.\n\n"
        "oo machines add prints the line to run on the computer, with a one-time code that lasts 15 minutes: "
        "a shell line for Linux and macOS, a PowerShell line for Windows (--os windows). With --file-fetch an agent at "
        "level full may also fetch files from it with OpenClaw's file.fetch; oo machines rules --no-file-fetch ends that. "
        "The script there prints three match words: compare them with oo machines get before oo machines "
        "approve; it also says whether each node is connected now. Rules change once the node is connected. "
        "Clem and managed agents with the grant may read machines; only people add, approve, change, "
        "revoke and remove them.\n\n"
        "A service VM or an agent's VM of this Sunport can be a machine too, which people work on together: "
        "oo machines use-vm makes one, for whoever manages the VM, who becomes its first admin. Its admins add "
        "people and teams with oo machines members add, as members or admins. Everyone on a machine works as one "
        "Linux account there, and so can read and change what is on it: on a service VM the one chosen with "
        "--account, on an agent's VM the agent's own. Removing it leaves the VM, and it ends with the VM.\n\n"
        "Its people work on it as themselves, as its account: oo machines ssh opens a terminal there, and oo machines "
        "cp and ls copy and list its files, from the account's home; a Sunport administrator's terminal is root's, "
        "which it asks first. Removing someone ends their terminal within a minute.\n\n"
        "A VM machine starts with the Sunport's machine setup (oo machines setup), which the Sunport installs one step "
        "at a time; oo machines get shows the steps. What a machine has is its own: people change it on the machine, in "
        "its terminal or by asking an agent that works there, and oo machines env reads it.\n\n"
        "oo machines pair lets a managed OpenClaw agent work on an approved computer or an active VM machine. "
        "The person granting access must manage both. On a computer the helper syncs the grant. For an older install, "
        "run the upgrade line once from Apps & tools > Machines. On a VM machine the Sunport installs the node. "
        "oo agents machine chooses where every chat with the agent runs its commands. oo machines revoke ends the grant."), epilog=(
        "examples:\n"
        "  oo machines add laptop --agent nova --allow /usr/bin/git --allow /usr/bin/make\n"
        "  oo machines add reports-pc --agent nova --os windows --file-fetch\n"
        "  oo machines get MACHINE_ID\n"
        "  oo machines approve MACHINE_ID\n"
        "  oo machines rules MACHINE_ID nova --level full\n"
        "  oo machines revoke MACHINE_ID nova\n"
        "  oo machines remove MACHINE_ID\n"
        "  oo machines use-vm --vm build-1 --account machine\n"
        "  oo machines pair MACHINE_ID nova --allow /usr/bin/make\n"
        "  oo machines members add MACHINE_ID --team Builders\n"
        "  oo machines members list MACHINE_ID\n"
        "  oo machines ssh build-1\n"
        "  oo machines cp ./report.csv build-1:reports/\n"
        "  oo machines ls build-1:reports\n"
        "  oo machines setup set --package git --node 22 --python 3.13\n"
        "  oo machines env MACHINE_ID"))
    commands = group.add_subparsers(dest="machines_command")
    commands.add_parser("list", parents=[connection], help="list machines, with each agent's level and state")

    def machine(name: str, about: str) -> None:
        commands.add_parser(name, parents=[connection], help=about).add_argument(
            "machine_id", metavar="MACHINE_ID", help="ID from oo machines list")

    machine("get", "show one machine, with its match words and whether its nodes are connected")
    adding = commands.add_parser("add", parents=[connection], help="add a machine and print the line to run on it",
                                 description=(
        "Add a machine for one or more agents and print the line to run on it. Every agent "
        "given gets the same level and allowlist; change one later with oo machines rules.\n\n"
        "On Windows, --level run uses machine_run with the full program paths from --allow, "
        r"such as C:\Windows\System32\hostname.exe. "
        "The tool refuses known shells, interpreters and script extensions, even when listed. "
        "Keep renamed copies of those programs off the allowlist. An allowed program can still start another program."))
    adding.add_argument("name", help="the machine's name: letters, digits, spaces, dots, dashes and underscores")
    adding.add_argument("--agent", dest="agents", action="append", required=True, metavar="AGENT_ID",
                        help="an agent that may use it; repeat for more")
    adding.add_argument("--level", choices=("read", "run", "full"),
                        help="run (default on Linux and macOS): only the --allow programs; "
                             "full (default on Windows): any program; read: only find programs")
    adding.add_argument("--allow", dest="allowlist", action="append", default=[], metavar="PATH",
                        help="a program's full path the agents may run at level run; repeat for more")
    adding.add_argument("--os", choices=("linux", "macos", "windows"), default="linux",
                        help="linux (default), macos or windows")
    adding.add_argument("--lock-rules", action="store_true",
                        help="the computer keeps the rules it starts with: nobody changes them from the Sunport")
    adding.add_argument("--file-fetch", action="store_true",
                        help="the agents may fetch files from it at level full")
    adding.add_argument("--expires", metavar="TIME", help="when every agent's access ends, in UTC (ISO 8601), within a year")
    machine("approve", "approve a machine whose match words you compared")
    machine("reject", "reject a machine; its code no longer works")
    rules = commands.add_parser("rules", parents=[connection], help="change what one agent may run on a connected machine")
    revoke = commands.add_parser("revoke", parents=[connection], help="end one agent's access to a machine at once")
    rules.add_argument("machine_id", metavar="MACHINE_ID", help="ID from oo machines list")
    rules.add_argument("agent", metavar="AGENT_ID", help="the agent, as oo machines get lists it")
    rules.add_argument("--level", choices=("run", "full"), help="run or full. Revoke and pair the agent again to move to or from read.")
    rules.add_argument("--allow", dest="allowlist", action="append", metavar="PATH",
                       help="a program's full path; the ones given replace the allowlist; repeat for more")
    rules.add_argument("--no-file-fetch", dest="end_file_fetch", action="store_true",
                       help="end file fetch. To allow it again, revoke and pair the agent with --file-fetch.")
    pair = commands.add_parser("pair", parents=[connection], help="let an agent work on an approved computer or active VM machine",
                               description=(
        "Grant a managed OpenClaw agent access to a machine and print the pairing. On a computer it takes "
        "services.write on services/machines and permission to manage the agent. A computer with the owner lock "
        "refuses remote grants. On a VM machine, you must manage the agent and be an admin of the machine. "
        "On another agent's VM, that agent can read and change what the new agent does there. "
        "If a computer has not checked in for grant sync in the last five minutes, the result includes an upgradeLine "
        "to run once on that computer as the user who installed it."))
    agents = commands.add_parser("agents", parents=[connection], help="add or revoke individual machine grants", epilog=(
        "examples:\n"
        "  oo machines agents add MACHINE_ID nova --level full --file-fetch\n"
        "  oo machines agents remove MACHINE_ID nova"))
    agent_commands = agents.add_subparsers(dest="machine_agents_command")
    add_agent = agent_commands.add_parser("add", parents=[connection], help="grant access, as oo machines pair does")
    remove_agent = agent_commands.add_parser("remove", parents=[connection], help="revoke access, as oo machines revoke does")
    for command in (pair, revoke, add_agent, remove_agent):
        command.add_argument("machine_id", metavar="MACHINE_ID", help="ID from oo machines list")
        command.add_argument("agent", metavar="AGENT_ID", help="the agent's ID from oo agents list")
    for command in (pair, add_agent):
        command.add_argument("--level", choices=("read", "run", "full"),
                             help="run allows only --allow programs. Full allows any program and is the default on Windows or "
                                  "for a node running as root. Read only finds programs.")
        command.add_argument("--allow", dest="allowlist", action="append", default=[], metavar="PATH",
                             help="a program's full path for level run. Repeat for more.")
        command.add_argument("--file-fetch", action="store_true", help="allow file fetch at level full")
        command.add_argument("--expires", metavar="TIME", help="when this grant ends, in UTC (ISO 8601), within a year")
    machine("remove", "remove a machine, ending every agent's access to it; a VM machine leaves its VM")
    use_vm = commands.add_parser("use-vm", parents=[connection], help="make a service VM or an agent's VM a machine",
                                 description=(
        "Make a VM of this Sunport a machine people work on together. It takes hosts.manage on the VM, and only one "
        "the Sunport signs in to: a service VM made with Clem managing it, or an agent's VM. You become its first admin. "
        "Everyone on it works as one Linux account: on a service VM the one --account names, on an agent's VM the "
        "agent's own."))
    target = use_vm.add_mutually_exclusive_group(required=True)
    target.add_argument("--vm", metavar="NAME", help="a service VM, by the name it was made with (oo vm inventory)")
    target.add_argument("--agent", metavar="AGENT_ID", help="the VM an agent runs on, by the agent's ID")
    use_vm.add_argument("--name", help="the machine's name: letters, digits, spaces, dots, dashes and underscores")
    use_vm.add_argument("--account", choices=("root", "machine"),
                        help="with --vm, which it needs: root, or the user machine without sudo")
    members = commands.add_parser("members", parents=[connection], help="who works on a VM machine",
                                  description=(
        "List, add and remove the people and teams who work on a VM machine. Its admins change them: an admin also "
        "adds and removes people, a member only works on it."), epilog=(
        "examples:\n"
        "  oo machines members list MACHINE_ID\n"
        "  oo machines members add MACHINE_ID --person PERSON_ID\n"
        "  oo machines members add MACHINE_ID --team Builders --role admin\n"
        "  oo machines members remove MACHINE_ID --team TEAM_ID"))
    member_commands = members.add_subparsers(dest="members_command")
    member_commands.add_parser("list", parents=[connection], help="who works on it, and whom an admin may add").add_argument(
        "machine_id", metavar="MACHINE_ID", help="ID from oo machines list")
    for name, about in (("add", "add a person or a team, or change their role"), ("remove", "stop a person or a team working on it")):
        command = member_commands.add_parser(name, parents=[connection], help=about)
        command.add_argument("machine_id", metavar="MACHINE_ID", help="ID from oo machines list")
        who = command.add_mutually_exclusive_group(required=True)
        who.add_argument("--person", metavar="PERSON_ID", help="a person, by their ID from oo people list")
        who.add_argument("--team", metavar="TEAM", help="a team, by its name or ID" if name == "add"
                         else "a team, by its ID from oo machines members list")
        if name == "add":
            command.add_argument("--role", choices=("member", "admin"), default="member",
                                 help="member (default) works on it; admin also adds and removes who works on it")
    shell = commands.add_parser("ssh", parents=[connection], help="open a terminal on a VM machine, as you", description=(
        "Open a terminal on a VM machine in this terminal, as the machine's Terminal tab does: as the machine's "
        "account, from its home, or as root for a Sunport administrator, which it asks first, or takes --yes. The "
        "VM's log and the Sunport's audit name you. It ends when the shell exits or you no longer work on the "
        "machine; oo then exits 0 if it ended normally, 1 otherwise."))
    shell.add_argument("machine", metavar="NAME", help="the machine, by its name or ID from oo machines list")
    # A root terminal asks first, as oo vm shell does; whether it is root, the machine's login says (work).
    confirm.risky(shell, None)
    copying = commands.add_parser("cp", parents=[connection], help="copy a file or folder to or from a VM machine",
                                  description=(
        "Copy a file, or a folder with -r, between this computer and a VM machine, as the machine's Files tab does: "
        "as the machine's account, a Sunport administrator's too. "
        "NAME:PATH is the machine's side; PATH is absolute or from the account's home. An upload "
        "replaces a file there only once all of it arrived, and a folder goes to a new folder. A broken file transfer "
        "goes on from where it stopped with --continue."))
    copying.add_argument("source", help="a path on this computer, or NAME:PATH on the machine")
    copying.add_argument("destination", help="NAME:PATH on the machine, or a path on this computer")
    copying.add_argument("-r", "--recursive", action="store_true", help="copy a folder, as a tar packed and unpacked on the fly")
    copying.add_argument("--continue", dest="resume", action="store_true",
                         help="continue a stopped transfer")
    copying.add_argument("--upload-id", help="transfer ID from an interrupted upload")
    copying.add_argument("--overwrite", action="store_true", help="replace a file already at the local destination")
    listing = commands.add_parser("ls", parents=[connection], help="list a folder on a VM machine", description=(
        "List a folder on a VM machine as oo machines cp copies: its entries, each with its type, and a file's size. "
        "NAME:PATH, PATH absolute or from the account's home; NAME alone lists the home."))
    listing.add_argument("folder", metavar="NAME[:PATH]", help="the machine, and a folder on it")
    listing.add_argument("--offset", type=int, help="nextOffset from the preceding page")
    setup = commands.add_parser("setup", parents=[connection], help="what every VM machine starts with",
                                description=(
        "The Sunport's machine setup: Debian packages, runtimes (Node with pnpm, Python with uv) and a setup script. The "
        "Sunport installs it on a VM when it becomes a machine, one step at a time, and again when one of the "
        "machine's admins applies it. Each step skips what the machine has. Administrators change it (settings.write); "
        "a change leaves existing machines alone."), epilog=(
        "examples:\n"
        "  oo machines setup get\n"
        "  oo machines setup set --package build-essential --package git --node 22 --python 3.13 --script-file setup.sh\n"
        "  oo machines setup apply MACHINE_ID"))
    setup_commands = setup.add_subparsers(dest="setup_command")
    setup_commands.add_parser("get", parents=[connection], help="show the setup, and who changed it last")
    setting = setup_commands.add_parser("set", parents=[connection], help="replace the setup with the one given")
    setting.add_argument("--package", dest="packages", action="append", default=[], metavar="NAME",
                         help="a Debian package; repeat for more")
    setting.add_argument("--node", metavar="MAJOR", help="Node's major version, such as 22; it comes with pnpm")
    setting.add_argument("--python", metavar="VERSION", help="Python's version, such as 3.13; it comes with uv")
    setting.add_argument("--script-file", metavar="PATH",
                         help="the setup script, run as root with bash -e after the rest; - reads it from stdin. It "
                              "runs again each time the setup is applied, so it must be safe to run again")
    setup_commands.add_parser("apply", parents=[connection],
                              help="install the setup as it is now on a VM machine, from its first step; "
                                   "its admins only").add_argument(
        "machine_id", metavar="MACHINE_ID", help="ID from oo machines list")
    machine("env", "what a VM machine has, read from it now: its system, runtimes and tools, and when the setup "
                   "went on it")
    confirm.risky(commands.choices["reject"], "Reject the machine {machine_id}? Its code no longer works.")
    confirm.risky(revoke, "End the access of {agent} to the machine {machine_id} now?")
    confirm.risky(remove_agent, "End the access of {agent} to the machine {machine_id} now?")
    confirm.risky(commands.choices["remove"], "Remove the machine {machine_id}, ending every agent's access to it?")


def machine_path(machine_id: str) -> str:
    if not MACHINE_ID.fullmatch(machine_id):
        raise CliError("invalid_arguments", "Use a machine ID from oo machines list.")
    return f"{PATH}/{machine_id}"


def agent_path(machine_id: str, agent: str) -> str:
    if not AGENT_ID.fullmatch(agent):
        raise CliError("invalid_arguments", "Use an agent ID as oo machines get lists it.")
    return f"{machine_path(machine_id)}/agents/{quote(agent, safe='')}"


def vm_route(credential, name: str) -> tuple[str, dict]:
    """The VM access route of the VM machine NAME, by its name or ID, and the machine, as oo machines list shows it."""
    machines = auth.request(credential.origin, "GET", PATH, token=credential.token).get("machines") or []
    found = [machine for machine in machines if machine.get("kind") == "vm" and machine.get("state") == "active"
             and name in (machine.get("id"), machine.get("name"))]
    if not found:
        raise CliError("machine_not_found", f"You work on no VM machine called {name}: see oo machines list.")
    if len(found) > 1:
        raise CliError("invalid_arguments", f"More than one machine is called {name}: use its ID from oo machines list.")
    vm = found[0]["vm"]
    return f"/api/v1/vm-access/{'agents' if vm['kind'] == 'agent' else 'vms'}/{quote(vm['target'], safe='')}", found[0]


def work(args, credential) -> int:
    """ssh, cp and ls: as the VM's own terminal and files commands, on the machine's VM; copies as its account."""
    if args.machines_command == "ssh":
        route, machine = vm_route(credential, args.machine)
        if machine.get("login") == "root":
            args.risky_change = f"Open a root terminal on {machine.get('name')} as you?"
            confirm.ask(args)
        return relay.shell(credential, route, "vm_terminal_closed")
    if args.machines_command == "ls":
        name, _, path = args.folder.partition(":")
        query = {"path": path.rstrip("/") or ("/" if path else "."), "as": "member"}
        if args.offset is not None:
            query["offset"] = args.offset
        return vm_files.list_at(credential, vm_route(credential, name)[0] + "/files", query)
    source, destination = vm_files.copy_sides(args.source, args.destination, REMOTE)
    if bool(source) == bool(destination):
        raise CliError("invalid_arguments", "Name the machine's side as NAME:PATH and the other as a path on this computer.")
    name, path = (source or destination).groups()
    return vm_files.copy(credential, vm_route(credential, name)[0] + "/files/content", {"as": "member"}, path, args,
                         bool(destination))


def _windows_line(origin: str, argument: str) -> str:
    # Windows PowerShell 5.1 may not offer TLS 1.2 by itself.
    return (f"powershell -NoProfile -Command \"[Net.ServicePointManager]::SecurityProtocol = 'Tls12'; "
            f"& ([scriptblock]::Create((irm {origin}/machine.ps1))) {argument}\"")


def install_line(origin: str, code: str, system: str = "linux") -> str:
    """What the person runs on the computer, as the dashboard shows it."""
    origin = origin.rstrip("/")
    if system == "windows":
        return _windows_line(origin, f"-Code {code}")
    return f"curl -fsSL {origin}/machine | sh -s -- --code {code}"


def upgrade_line(origin: str, system: str) -> str:
    """The existing machine install script in upgrade mode."""
    origin = origin.rstrip("/")
    if system == "windows":
        return _windows_line(origin, "-Upgrade")
    return f"curl -fsSL {origin}/machine | sh -s -- --upgrade"


def setup_body(args) -> dict:
    script = ""
    if args.script_file == "-":
        script = sys.stdin.read()
    elif args.script_file:
        try:
            script = Path(args.script_file).read_text(encoding="utf-8")
        except OSError as exc:
            raise CliError("invalid_arguments", f"Can't read {args.script_file}: {exc.strerror}.") from None
    runtimes = [{"name": name, "version": version} for name, version in (("node", args.node), ("python", args.python))
                if version]
    return {"packages": args.packages, "runtimes": runtimes, "script": script}


def environment(call, machine_id: str) -> dict:
    """Asks the machine what it has, and waits for its answer. While the setup is being installed, the machine is
    read when that ends: this waits for that read too, as the Environment tab does."""
    path = machine_path(machine_id) + "/environment"
    try:
        call("POST", path)
    except transport.RequestFailure as exc:
        body = exc.details.get("body")
        if not (isinstance(body, dict) and body.get("error") == "machine_setup_running"):
            raise
    deadline = time.monotonic() + ENVIRONMENT_WAIT
    result = call("GET", path)
    while (result.get("reading") or (result.get("setup") or {}).get("status") == "running") \
            and time.monotonic() < deadline:
        time.sleep(2)
        result = call("GET", path)
    return result


def run(args, credential) -> int:
    operation = args.machines_command
    if operation == "agents":
        operation = "pair" if args.machine_agents_command == "add" else "revoke"

    def call(method: str, path: str, body: dict | None = None) -> dict:
        return auth.request(credential.origin, method, path, token=credential.token, body=body)

    try:
        if operation in {"ssh", "cp", "ls"}:
            return work(args, credential)
        if operation == "list":
            result = call("GET", PATH)
        elif operation == "get":
            result = call("GET", machine_path(args.machine_id))
        elif operation == "add":
            level = args.level or ("full" if args.os == "windows" else "run")
            body = {"name": args.name, "os": args.os, "rulesLocked": args.lock_rules,
                    "agents": [{"id": agent, "level": level, "allowlist": args.allowlist,
                                **({"fileFetch": True} if args.file_fetch else {})} for agent in args.agents]}
            if args.expires is not None:
                body["expiresAt"] = args.expires
            result = call("POST", PATH, body)
            if isinstance(result.get("code"), str):
                result["installLine"] = install_line(credential.origin, result["code"], args.os)
        elif operation in {"approve", "reject"}:
            result = call("POST", machine_path(args.machine_id) + "/decision", {"decision": operation})
        elif operation == "rules":
            if args.level is None and args.allowlist is None and not args.end_file_fetch:
                raise CliError("invalid_arguments", "Give --level, --allow or --no-file-fetch.")
            body = {key: value for key, value in (("level", args.level), ("allowlist", args.allowlist)) if value is not None}
            if args.end_file_fetch:
                body["fileFetch"] = False
            result = call("PATCH", agent_path(args.machine_id, args.agent), body)
        elif operation == "pair":
            if not AGENT_ID.fullmatch(args.agent):
                raise CliError("invalid_arguments", "Use an agent ID from oo agents list.")
            body = {"agent": args.agent, "allowlist": args.allowlist}
            if args.level:
                body["level"] = args.level
            if args.file_fetch:
                body["fileFetch"] = True
            if args.expires is not None:
                body["expiresAt"] = args.expires
            result = call("POST", machine_path(args.machine_id) + "/agents", body)
            machine = result.get("machine")
            if isinstance(machine, dict) and machine.get("syncActive") is False:
                system = machine.get("os")
                if system in ("windows", "linux", "macos"):
                    result["upgradeLine"] = upgrade_line(credential.origin, system)
                    result["note"] = ("Grant sync has not checked in recently. Run upgradeLine once on the computer "
                                      "as the user who installed it.")
        elif operation == "revoke":
            call("DELETE", agent_path(args.machine_id, args.agent))
            result = {"revoked": {"machine": args.machine_id, "agent": args.agent}}
        elif operation == "use-vm":
            body = {"vm": args.vm} if args.vm else {"agent": args.agent}
            for field in ("name", "account"):
                if getattr(args, field):
                    body[field] = getattr(args, field)
            result = call("POST", f"{PATH}/vms", body)
        elif operation == "setup":
            if args.setup_command == "set":
                result = call("PUT", f"{PATH}/setup", setup_body(args))
            elif args.setup_command == "apply":
                result = call("POST", machine_path(args.machine_id) + "/setup")
            else:
                result = call("GET", f"{PATH}/setup")
        elif operation == "env":
            result = environment(call, args.machine_id)
        elif operation == "members":
            path = machine_path(args.machine_id) + "/members"
            if args.members_command == "add":
                body = {"person": args.person} if args.person else {"team": args.team}
                result = call("PUT", path, {**body, "role": args.role})
            elif args.members_command == "remove":
                kind, principal = ("person", args.person) if args.person else ("team", args.team)
                call("DELETE", f"{path}/{kind}/{quote(principal, safe='')}")
                result = {"removed": {"machine": args.machine_id, kind: principal}}
            else:
                result = call("GET", path)
        else:
            call("DELETE", machine_path(args.machine_id))
            result = {"removed": args.machine_id}
    except transport.RequestFailure as exc:
        # These routes' own 404s name what is missing; any other 404 means the Sunport doesn't serve them yet.
        body = exc.details.get("body")
        if exc.code == "api_not_found" and not (isinstance(body, dict) and body.get("error") in NOT_FOUND):
            raise CliError("machines_unavailable", "This Sunport has machines only after its next update.") from None
        raise
    print(dumps(result))
    return 0
