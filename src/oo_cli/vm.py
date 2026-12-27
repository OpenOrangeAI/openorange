"""VM commands use the existing API job and human approval paths."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import quote

from . import auth, compute, confirm, jobs, managed, portable, relay, transport, vm_files, vm_firewall, vm_keys
from .credentials import Credential
from .display import dumps, printable
from .errors import CliError


def add_parser(groups, connection, wait_options):
    description = ("Plan, create and remove service VMs, power, resize and rename any VM and change service VMs' domains,\n"
                   "as Compute does. "
                   "That takes hosts.manage and jobs.create, on vms/NAME alone to plan, create and remove that service VM;\n"
                   "renaming, hosts.manage on the VM; refreshing the machine list,\n"
                   "hosts.read and jobs.create. Check which VM is meant in oo vm inventory before asking for any grant.\n"
                   "An external VM (external: not managed by OpenOrange) can't be powered, resized or removed from here,\n"
                   "whatever the grants.\n\n"
                   "Run bounded commands on service VMs and on the VMs agents run on. Agents need a human-approved grant;\n"
                   "administrators don't. A command without one asks for it at the level it needs (root to run, write or\n"
                   "restart; read for status and logs) and exits with code 3. A task that will install, run or change\n"
                   "anything asks for root once, first, with oo vm request: root covers status and logs, and replaces\n"
                   "your request for read still waiting. --agent makes NAME an agent ID. An agent\n"
                   "works on its own VM in its own shell, with no grant: a command there asks for none and says so, and\n"
                   "only root on it needs one. An administrator opens a root terminal on any of them with oo vm shell,\n"
                   "copies files and folders of any size with oo vm cp, and lets rsync, scp and IDEs in over SSH with\n"
                   "oo vm ssh-config. The same people read its live CPU, memory, disk, network and processes with oo vm stats.\n\n"
                   "  oo vm inventory\n"
                   "  oo vm plan build-1 --purpose \"Build tools\" --size standard-4-8-60\n"
                   "  oo vm create <plan-job-id>\n  oo vm requests\n  oo vm power web-1 reboot\n"
                   "  oo vm resize support-bot --agent --size <size>\n  oo vm grow-disk support-bot 60 --price 1.80\n"
                   "  oo vm rename web-1 \"Blog\"\n  oo vm domains list\n"
                   "  oo vm move support-bot --agent --provider PROVIDER --region REGION --size SIZE\n"
                   "  oo vm list\n  oo vm status web-1\n"
                   "  oo vm exec web-1 -- id\n  oo vm exec --agent support-bot -- uname -r\n"
                   "  oo vm shell web-1\n  oo vm shell --agent support-bot\n  oo vm stats web-1\n"
                   "  oo vm cp --agent ./report.pdf support-bot:docs/\n"
                   "  oo vm ssh-config --agent support-bot\n"
                   "  oo vm request web-1 --level read --for 2h --reason check\n"
                   "  oo vm request --agent support-bot --level root --for 1h --reason restart\n"
                   "  oo vm approve <request-id>\n  oo vm grant web-1 --to support-bot --level root --until-revoked --reason deploy\n"
                   "  oo vm grants web-1\n  oo vm revoke <grant-id>")
    parser = groups.add_parser("vm", parents=[connection], description=description,
                               help="the Sunport's VMs: create, power, resize, rename and remove them, their domains, and commands on them")
    commands = parser.add_subparsers(dest="vm_command")
    parser.set_defaults(command_dest="vm_command", help_parser=parser)
    for operation in ("list", "grants", "grant", "revoke", "access", "status", "logs", "restart", "exec", "put", "shell", "cp",
                      "ls", "stats", "ssh-config", "ssh-proxy", "request", "approve"):
        descriptions = {"list": "Find where apps run by server description and domain, and see your VM grants and requests.",
                        "access": "Inspect a VM's access, or set up or check Sunport access to a service VM.",
                        "grants": "List current access grants, on every VM or one.",
                        "grant": "Give an agent read or root access to a service VM, for a time or until someone revokes "
                                 "it, as Grant access on the VM's Access tab in Compute does: an administrator's, with "
                                 "their own oo sign-in or a key with nothing taken off it. A grant the agent already holds "
                                 "there is replaced. It asks first, or takes --yes.",
                        "revoke": "Revoke an access grant. An administrator needs a key with hosts.manage; an agent can revoke its own.",
                        "status": "Read a VM's status.", "logs": "Read bounded unit or container logs.",
                        "restart": "Restart a unit or container with approved root access. It asks first, or takes --yes.",
                        "exec": "Run literal command arguments or a bounded script with approved root access. It asks first, or "
                                "takes --yes.",
                        "put": "Write a bounded file atomically with approved root access. It asks first, or takes --yes.",
                        "shell": "Open a root terminal on the VM, in this terminal, as the dashboard's Terminal does: "
                                 "an administrator's own, with hosts.manage and hosts.vm.admin on the VM, or on an agent's "
                                 "VM its owner's, never an agent's. The VM's log and the Sunport's "
                                 "audit name you. It asks first, or takes --yes. It ends when the shell exits or your access "
                                 "ends; oo then exits 0 if it ended normally, 1 otherwise.",
                        "cp": "Copy a file, or a folder with -r, between this computer and the VM through the Sunport. "
                              "A file can use the space available on the VM. A folder upload is limited to 16 GiB. "
                              "NAME:PATH is the VM's side, PATH from the home of the user "
                              "the copy runs as: on an agent's VM the agent's user, so what you copy is the agent's, or "
                              "root with --root; on a service VM root. Root writes only where no one else can change a "
                              "folder on the way: into another user's, such as the agent's home, an upload goes as that "
                              "user. An upload replaces a file there only once all of it arrived and its sha256 matched, "
                              "and a folder goes to a new folder. A broken file transfer goes on from where it stopped with "
                              "--continue. Whoever may open oo vm shell there may copy, and on a service VM an agent "
                              "under its root grant there; the Sunport's audit names you. An upload asks first, or "
                              "takes --yes.",
                        "ls": "List a folder on the VM as the user oo vm cp copies as: its entries, each with its type, "
                              "and a file's size. NAME:PATH, PATH from that user's home; NAME alone lists the home. The "
                              "people who may copy may list.",
                        "stats": "Read one live sample of the VM, as its Monitor in the dashboard shows it: CPU over the last "
                                 "second, each vCPU's and the load, memory and swap, the root disk and I/O, network rates and "
                                 "totals, and the busiest and largest processes. The people who may copy may read it. A "
                                 "process's command line, which can carry secrets, shows only to those who work there as root. "
                                 "--json prints the Sunport's answer.",
                        "ssh-config": "Print a Host block for your SSH config, by which rsync, scp, sftp and IDEs such as "
                                      "VS Code Remote-SSH reach the VM through the Sunport's relay with your credential; "
                                      "the VM's own keys never leave the Sunport. Whoever may open oo vm shell there may "
                                      "use it, and on a service VM an agent under its root grant there; the VM's log and "
                                      "the Sunport's audit name you. On an agent's VM it logs "
                                      "in as the user the agent runs as, so what you copy is the agent's; --root logs in "
                                      "as root, as the host NAME-root. It asks first, or takes --yes. Append it to "
                                      "~/.ssh/config, then use the host named NAME.",
                        "ssh-proxy": "Carry SSH over standard input and output, as the Host block from oo vm ssh-config runs it.",
                        "request": "Only managed agents can request access. People with access can use oo vm shell or oo vm exec; "
                                   "for access, ask a Sunport administrator. They approve or deny agent requests on the VM's Access tab in Compute, "
                                   "or for an agent VM in the VM access section of that agent's page. On an agent's VM its "
                                   "owner also decides, by asking Clem. Ask once, at the level the whole task needs: "
                                   "root covers read, and replaces your request for read still waiting there. Clem's "
                                   "request goes on the card of the administrator asking in web chat.",
                        "approve": "Approve or deny an agent's VM access request: an administrator with their own oo "
                                   "sign-in or a key with nothing taken off it, or Clem for the person who asked in web "
                                   "chat, an administrator or the owner of an agent for what it asks on its own VM; "
                                   "Clem's own request waits for an administrator's click. Any other key is refused: an "
                                   "administrator decides in Compute."}
        command = commands.add_parser(operation, parents=[connection], help=descriptions[operation], description=descriptions[operation],
                                      epilog={"ssh-config": SSH_EXAMPLES, "cp": CP_EXAMPLES}.get(operation))
        if operation == "grants": command.add_argument("name", nargs="?", help="exact service VM name, or agent ID with --agent; default every VM")
        elif operation == "revoke":
            command.add_argument("grant_id", help="grant ID from oo vm grants")
            command.add_argument("--reason", help="recorded with the revocation")
        elif operation == "approve":
            command.add_argument("request_id", help="request ID from oo vm request or oo vm list")
            command.add_argument("--payload-hash", help="the request's payload_hash; read from oo vm list when left out")
            command.add_argument("--deny", action="store_true", help="deny it instead")
            length = command.add_mutually_exclusive_group()
            length.add_argument("--for", dest="duration", help="approve for another duration, such as 1h, 1d, 7d or 30d")
            length.add_argument("--until-revoked", action="store_true",
                                help="approve it with no end: an administrator's choice")
        elif operation == "cp":
            command.add_argument("source", help="a path on this computer, or NAME:PATH on the VM")
            command.add_argument("destination", help="NAME:PATH on the VM, or a path on this computer")
            command.add_argument("-r", "--recursive", action="store_true", help="copy a folder, as a tar packed and unpacked on the fly")
            command.add_argument("--continue", dest="resume", action="store_true",
                                 help="continue a stopped transfer")
            command.add_argument("--upload-id", help="transfer ID from an interrupted upload")
            command.add_argument("--overwrite", action="store_true", help="replace a file already at the local destination")
            confirm.risky(command, copy_change)
        elif operation == "ls":
            command.add_argument("folder", metavar="NAME[:PATH]", help="the VM, and a folder on it")
            command.add_argument("--offset", type=int, help="nextOffset from the preceding page")
        elif operation == "stats":
            command.add_argument("name", help="exact service VM name, or agent ID with --agent")
            command.add_argument("--json", action="store_true", dest="json_output", help="print the Sunport's JSON")
        elif operation != "list": command.add_argument("name", help="exact service VM name" + (", or agent ID with --agent" if operation in AGENT_OPERATIONS else ""))
        if operation in AGENT_OPERATIONS:
            # A flag, not an option value: exec's positional argv would otherwise take the first command word as the name.
            command.add_argument("--agent", action="store_true", help="NAME is an agent ID: run on that agent's VM")
        if operation == "access":
            action = command.add_mutually_exclusive_group()
            action.add_argument("--check", action="store_true", help="admin: independently pin and verify certificate login")
            action.add_argument("--setup", action="store_true", help="admin: get the existing-VM opt-in command")
        if operation in {"logs", "restart"}:
            target = command.add_mutually_exclusive_group(required=True)
            target.add_argument("--unit"); target.add_argument("--container")
        if operation == "logs":
            command.add_argument("--lines", type=int, default=200); command.add_argument("--since-minutes", type=int)
        if operation == "exec":
            command.add_argument("--script", metavar="FILE|-", help="bounded script file, or stdin; otherwise use -- argv...")
            command.add_argument("--cwd", default="/"); command.add_argument("--runtime", type=int, default=120, help="remote runtime in seconds")
            command.add_argument("--background", action="store_true", help="run in the background and keep the full log on the VM")
            command.add_argument("argv", nargs="*", help="literal command arguments after --")
        if operation == "put":
            command.add_argument("path", help="normalized absolute remote file path")
            command.add_argument("--file", default="-", metavar="FILE|-", help="content file, default stdin (up to 256 KiB)")
            command.add_argument("--mode", default="0644"); command.add_argument("--owner", default="root")
            # Not dest "group": that is the top-level command group, and "root" would send oo vm put elsewhere.
            command.add_argument("--group", dest="file_group", default="root")
        if operation == "request":
            command.add_argument("--level", choices=["read", "root"], required=True)
            length = command.add_mutually_exclusive_group()
            length.add_argument("--for", dest="duration", help="duration such as 1h, 1d, 7d or 30d; defaults read=7d, root=8h")
            length.add_argument("--until-revoked", action="store_true", help="ask for access with no end; an administrator decides")
            command.add_argument("--reason", required=True)
        if operation == "grant":
            command.add_argument("--to", dest="principal", required=True, metavar="AGENT_ID", help="the agent it is for")
            command.add_argument("--level", choices=["read", "root"], required=True)
            length = command.add_mutually_exclusive_group()
            length.add_argument("--for", dest="duration", help="duration such as 1h, 1d, 7d or 30d; defaults read=7d, root=8h")
            length.add_argument("--until-revoked", action="store_true", help="no end: it lasts until someone revokes it")
            command.add_argument("--reason", required=True)
            confirm.risky(command, grant_change)
        if operation == "shell":
            confirm.risky(command, lambda args: f"Open a root terminal on {args.name}'s VM as you?" if args.agent
                          else f"Open a root terminal on {args.name} as you?")
        if operation in {"ssh-config", "ssh-proxy", "cp", "ls"}:
            command.add_argument("--root", action="store_true", help="on an agent's VM, log in as root, not as the agent's user")
        if operation == "ssh-config":
            confirm.risky(command, ssh_login)
        if operation not in {"list", "grants", "grant", "revoke", "request", "approve", "shell", "cp", "ls", "stats", "ssh-config",
                             "ssh-proxy"}:
            command.add_argument("--no-wait", action="store_true", help="print the accepted job instead of following it")
            wait_options(command)
        if operation in ROOT_OPERATIONS:
            confirm.risky(command, root_change)
    mail = commands.add_parser("mail-submission", parents=[connection],
                               help="Read, opt into or revoke approved service VM mail submission.")
    mail.add_argument("name", help="exact service VM name")
    action = mail.add_mutually_exclusive_group()
    action.add_argument("--provider", help="approved provider ID from the status; stays off until OpenOrange enables it")
    action.add_argument("--revoke", action="store_true", help="revoke the VM's submission policy")
    mail.add_argument("--no-wait", action="store_true", help="print the accepted job instead of following it")
    wait_options(mail)
    vm_firewall.add_parser(commands, connection, wait_options)
    vm_keys.add_parser(commands, connection, wait_options)
    compute.add_parsers(commands, connection, wait_options)
    move = commands.add_parser(
        "move", parents=[connection], help="quote or move an agent to a new VM, on any provider",
        description="A Sunport administrator can move a managed OpenClaw agent and its side bots to a new VM, on any "
        "provider, region and size the agent VM catalog offers (oo agents capacity, as a new agent's VM has them; a service "
        "VM's in oo vm inventory differ), from any VM OpenOrange made "
        "for it. Run without --apply to see the current and new VM, the new VM's monthly price, both VMs' while "
        "they overlap, the VM access grants and the reply pause. After reviewing the quote, run with --apply and "
        "--quote-job. The agent keeps its ID, channels, logins, memory, schedules, workspace, state, secrets and access.",
    )
    move.add_argument("name", help="managed OpenClaw agent ID")
    move.add_argument("--agent", action="store_true", required=True, help="move the agent and its side bots")
    # Left out, as before moves to any provider: a Hetzner VM.
    move.add_argument("--provider", default="hetzner_cloud",
                      help="destination provider, as oo agents capacity names it (default: hetzner_cloud)")
    move.add_argument("--region", required=True, help="destination region")
    move.add_argument("--size", required=True, help="destination size")
    move.add_argument("--apply", action="store_true", help="confirm and queue the move after reading its quote")
    move.add_argument("--quote-job", help="reuse an existing quote for this selection, including for a recovery retry")
    move.add_argument("--no-wait", action="store_true", help="print the accepted move job without waiting for it")
    confirm.risky(move, None)  # Only applying a verified quote asks for confirmation.
    wait_options(move)
    move.set_defaults(timeout=240)  # Leave time for both the quote and move waits within a 10-minute agent command.


def _ago(seconds: float) -> str:
    """A length of time as top shows uptime, to its two largest units."""
    seconds = int(seconds)
    days, hours, minutes = seconds // 86400, seconds // 3600 % 24, seconds // 60 % 60
    return f"{days}d {hours}h" if days else f"{hours}h {minutes}m" if hours else f"{minutes}m" if minutes else f"{seconds}s"


def stats_text(name: str, sample: dict) -> str:
    """One live sample, as a person reads it: the VM's totals, then its processes by CPU, as top lists them."""
    cpu, memory, disk, network, processes = (sample[key] for key in ("cpu", "memory", "disk", "network", "processes"))
    lines = [
        f"{name}: sampled {sample['sampledAt']} over {sample['intervalS']:g} s, up {_ago(sample['uptimeS'])}",
        f"CPU        {cpu['pct']:g}% of {len(cpu['cores'])} vCPU ({', '.join(f'{core:g}%' for core in cpu['cores'])}), "
        f"load {' '.join(f'{value:g}' for value in cpu['load'])}",
        f"Memory     {memory['usedMb']:g} of {memory['totalMb']:g} MB used, {memory['cacheMb']:g} MB cache, "
        f"{memory['availableMb']:g} MB available; swap {memory['swapUsedMb']:g} of {memory['swapTotalMb']:g} MB",
        f"Disk       {disk['usedGb']:g} of {disk['totalGb']:g} GB used; read {disk['readKBs']:g} KB/s, write {disk['writeKBs']:g} KB/s",
        f"Network    in {network['rxKBs']:g} KB/s, out {network['txKBs']:g} KB/s; "
        f"{network['rxTotalMb']:g} MB in, {network['txTotalMb']:g} MB out since it started",
        f"Processes  {processes['total']}", "",
        f"{'PID':>8}  {'USER':<12} {'CPU%':>6} {'MEM MB':>8} {'UP':>7}  COMMAND",
    ]
    for row in sorted(processes["top"], key=lambda row: (-row["cpuPct"], -row["memMb"])):
        lines.append(f"{row['pid']:>8}  {printable(row['user'][:12]):<12} {row['cpuPct']:>6g} {row['memMb']:>8g} "
                     f"{_ago(row['startedAgoS']):>7}  {printable(row['command'] or row['name'])}")
    return "\n".join(lines)


def grant_change(args) -> str:
    """What oo vm grant asks once first: which access, for whom, for how long."""
    length = "until someone revokes it" if args.until_revoked else f"for {args.duration}" if args.duration \
        else "for 8 hours" if args.level == "root" else "for 7 days"
    return f"Give {args.principal} {args.level} access to {args.name} {length}?"


def ssh_login(args) -> str:
    """What oo vm ssh-config asks once first, as oo vm shell does."""
    if not args.agent:
        return f"Let rsync, scp and IDEs log in to {args.name} as root, in your name?"
    user = "root" if args.root else "the agent's user"
    return f"Let rsync, scp and IDEs log in to {args.name}'s VM as {user}, in your name?"


def copy_change(args) -> str | None:
    """What oo vm cp asks first: an upload, which replaces a file already there; a download asks nothing."""
    if not vm_files.is_upload(args):
        return None
    name, path = args.destination.split(":", 1)
    vm = f"{name}'s VM" if args.agent else name
    user = "root" if not args.agent or args.root else "the agent's user"
    return f"Copy {args.source} to {path or 'the home folder'} on {vm} as {user}? A file already at that path is replaced."


def root_change(args) -> str:
    """What a command run as root changes, asked once first, as the VM's Commands in Compute asks."""
    name = f"{args.name}'s VM" if args.agent else args.name
    if args.vm_command == "restart":
        return f"Restart {args.unit or args.container} on {name}? Whatever it is doing now is interrupted."
    if args.vm_command == "put":
        return f"Write {args.path} on {name}? A file already at that path is replaced."
    return f"Run this command as root on {name}?"


# These take an agent VM too. Sunport access setup and checks are service-VM only.
AGENT_OPERATIONS = {"status", "logs", "restart", "exec", "put", "shell", "cp", "ls", "stats", "ssh-config", "ssh-proxy", "access",
                    "request", "grants"}
SSH_EXAMPLES = ("examples:\n  oo vm ssh-config --agent nova >> ~/.ssh/config\n"
                "  rsync -a ./docs/ nova:~/.openclaw/workspace/docs/\n  oo vm ssh-config web-1 >> ~/.ssh/config")
CP_EXAMPLES = ("examples:\n  oo vm cp --agent ./report.pdf nova:.openclaw/workspace/docs/\n"
               "  oo vm cp --agent nova:.openclaw/workspace/out/video.mp4 .\n"
               "  oo vm cp --agent -r ./site nova:sites/blog\n  oo vm cp web-1:/var/log/app.log ./app.log\n"
               "  oo vm cp --agent --continue nova:.openclaw/workspace/out/video.mp4 .")
PUT_LIMIT = ("oo vm put writes up to 256 KiB. An administrator or the agent's owner copies a bigger file, or a folder, "
             "with oo vm cp, or with rsync and scp set up once with oo vm ssh-config.")


def bounded_file(source: str, maximum: int, too_big: str = "VM command input exceeds its size limit.") -> bytes:
    if source == "-":
        data = sys.stdin.buffer.read(maximum + 1)
    else:
        with Path(source).open("rb") as handle: data = handle.read(maximum + 1)
    if len(data) > maximum: raise CliError("invalid_vm_request", too_big)
    return data


def duration(value: str) -> int:
    match = re.fullmatch(r"([1-9][0-9]{0,6})(m|h|d)", value)
    if not match: raise CliError("invalid_vm_request", "Use a duration such as 30m, 2h or 7d.")
    return int(match[1]) * {"m": 60, "h": 3600, "d": 86400}[match[2]]


def duration_choice(args) -> dict:
    if getattr(args, "until_revoked", False):
        return {"untilRevoked": True}
    value = getattr(args, "duration", None)
    return {"durationSeconds": duration(value)} if value else {}


# What a Sunport answers while it can't name its VMs yet, or the VM an agent runs on, with a sentence of its own: printed
# as that, not as an HTTP error.
INVENTORY_ANSWERS = {"vm_inventory_loading", "vm_inventory_unavailable", "agent_inventory_stale"}


def run(args, credential: Credential) -> int:
    try:
        return _run(args, credential)
    except transport.RequestFailure as exc:
        if args.vm_command == "request" and _refusal(exc) == "vm_access_managed_agent_required":
            raise transport.RequestFailure("vm_access_managed_agent_required", details={"status": 403, "message":
                "Only managed agents can request VM access. If you already have access, use oo vm shell or oo vm exec. "
                "For access, ask a Sunport administrator."}) from None
        message = (exc.details.get("body") or {}).get("message") if _refusal(exc) in INVENTORY_ANSWERS else None
        if not isinstance(message, str): raise
        raise transport.RequestFailure(_refusal(exc), details={"status": exc.details.get("status"), "message": message}) from None


def _run(args, credential: Credential) -> int:
    operation = args.vm_command
    if operation == "mail-submission":
        capability = "hosts.mail-submission" + ("-put" if args.provider is not None else "-revoke" if args.revoke else "")
        params = {"name": args.name, **({"provider": args.provider} if args.provider is not None else {})}
        return jobs.finish(args, credential, jobs.submit(credential, capability, params))
    if operation == "firewall":
        return vm_firewall.run(args, credential)
    if operation == "keys":
        return _keys(args, credential)
    if operation in compute.COMMANDS:
        return compute.run(args, credential)
    if operation == "move":
        return _move(args, credential)
    agent = getattr(args, "agent", False)
    if operation == "shell":
        target = ("agents/" if agent else "vms/") + quote(args.name, safe="")
        return relay.shell(credential, "/api/v1/vm-access/" + target, "vm_terminal_closed")
    if operation in {"ssh-config", "ssh-proxy"}:
        return _ssh(args, credential, agent)
    if operation == "cp":
        return vm_files.run(args, credential)
    if operation == "ls":
        return vm_files.list_folder(args, credential)
    if operation == "stats":
        target = ("agents/" if agent else "vms/") + quote(args.name, safe="")
        sample = auth.request(credential.origin, "GET", f"/api/v1/vm-access/{target}/stats", token=credential.token)
        print(json.dumps(sample) if args.json_output else stats_text(args.name, sample))
        return 0
    if operation == "access" and agent and (args.check or args.setup):
        raise CliError("invalid_vm_request", "Sunport access setup and checks are for service VMs; an agent VM needs none.")
    if operation in {"list", "grants"} or operation == "access" and not args.check and not args.setup:
        result = auth.request(credential.origin, "GET", "/api/v1/vm-access", token=credential.token)
        if operation == "access":
            listing, key = ("agentVms", "agent") if agent else ("vms", "name")
            result = {listing: [row for row in result.get(listing, []) if row.get(key) == args.name]}
        if operation == "grants":
            # A name picks one service VM, or with --agent one agent VM; without one, every VM.
            rows = [row for row in result.get("vms", []) if not agent and args.name in (None, row.get("name"))] + \
                [row for row in result.get("agentVms", []) if (agent or args.name is None) and args.name in (None, row.get("agent"))]
            result = {"grants": [grant for row in rows for grant in row.get("grants", [])
                                 if not grant.get("revoked_at") and not grant.get("suspended")]}
        print(dumps(result) if operation == "list" else json.dumps(result)); return 0
    if operation == "revoke":
        if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", args.grant_id, re.I):
            raise CliError("invalid_vm_request", "Use a grant ID from oo vm grants.")
        result = auth.request(credential.origin, "DELETE", f"/api/v1/vm-access/grants/{args.grant_id}", token=credential.token,
                              body={"reason": args.reason} if args.reason else None)
        print(json.dumps(result)); return 0
    if operation == "approve":
        if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", args.request_id, re.I):
            raise CliError("invalid_vm_request", "Use a request ID from oo vm request or oo vm list.")
        if args.deny and (args.until_revoked or args.duration):
            raise CliError("invalid_vm_request", "--for and --until-revoked apply to approvals.")
        payload_hash = args.payload_hash or _request_hash(credential, args.request_id)
        result = auth.request(credential.origin, "POST", f"/api/v1/vm-access/requests/{args.request_id}/decision",
                              token=credential.token, body={"decision": "deny" if args.deny else "allow", "payloadHash": payload_hash,
                                                            **duration_choice(args)})
        print(json.dumps(result)); return 0
    if operation == "grant":
        body = {"vm": args.name, "principal": {"kind": "agent", "id": args.principal},
                "level": "admin" if args.level == "root" else "read", "reason": args.reason}
        if args.until_revoked or args.duration:
            body["expiresIn"] = None if args.until_revoked else duration(args.duration)
        result = auth.request(credential.origin, "POST", "/api/v1/vm-access/grants", token=credential.token, body=body)
        print(json.dumps(result)); return 0
    params = {"agent": args.name} if agent else {"vm": args.name}
    if operation == "request":
        # Reading its own VM is what an agent's shell is for, and so is root there when it already runs as root.
        if agent and (args.level == "read" or portable.is_root()) \
                and _caller(credential) == {"kind": "agent", "id": args.name}:
            raise _own_vm(args.name)
        body = {**params, "level": "admin" if args.level == "root" else "read", "reason": args.reason}
        body.update(duration_choice(args))
        # Only the runtime supplies a receipt, to the current turn's commands.
        receipt = os.environ.get("OPENORANGE_JOB_CONVERSATION_RECEIPT")
        if receipt: body["conversationReceipt"] = receipt
        result = auth.request(credential.origin, "POST", "/api/v1/vm-access/requests", token=credential.token, body=body,
                              held_seconds=jobs.HELD_SECONDS)
        # Asked ahead of time, Clem's request goes on the card of the administrator asking, as a command's does.
        request = result.get("request") or {}
        if _persons_turn(receipt) and request.get("id") and request.get("payload_hash"):
            result = _put_on_card(credential, request, args.level, _vm_name(params),
                                  "Run the VM commands once it is approved.") or result
        print(json.dumps(result)); return 0
    capability = ("hosts.vm-agent-" if agent else "hosts.vm-") + {"put": "write-file"}.get(operation, operation)
    if operation == "access": params["action"] = "verify" if args.check else "snippet"
    if operation in {"logs", "restart"}:
        params.update({"unit": args.unit} if args.unit else {"container": args.container})
    if operation == "logs":
        params["lines"] = str(args.lines)
        if args.since_minutes is not None: params["sinceMinutes"] = str(args.since_minutes)
    if operation == "exec":
        argv = args.argv[1:] if args.argv[:1] == ["--"] else args.argv
        if args.script and argv or not args.script and not argv:
            raise CliError("invalid_vm_request", "Choose --script FILE|- or -- argv...")
        if args.script:
            try: params["script"] = bounded_file(args.script, 65536).decode("utf-8")
            except UnicodeError: raise CliError("invalid_vm_request", "Script must be UTF-8.") from None
        else:
            params["argv"] = json.dumps(argv, ensure_ascii=False, separators=(",", ":"))
            if len(params["argv"].encode()) > 32768: raise CliError("invalid_vm_request", "argv exceeds 32 KiB.")
        params.update(cwd=args.cwd, timeoutSeconds=str(args.runtime))
        if args.background:
            params["background"] = "true"
    if operation == "put":
        params.update(path=args.path, contentBase64=base64.b64encode(bounded_file(args.file, 262144, PUT_LIMIT)).decode(),
                      mode=args.mode, owner=args.owner, group=args.file_group)
    try:
        result = jobs.submit(credential, capability, params)
    except transport.RequestFailure as exc:
        if operation == "access" or _refusal(exc) not in NEEDS_GRANT: raise
        waits = _ask_for_access(credential, args, params, operation, exc)
        if waits is not None: return waits
        result = jobs.submit(credential, capability, params)
    return jobs.finish(args, credential, result)


# A VM command refused for want of a grant asks for one itself, once, at the level that command needs:
# root to run, write or restart anything (an arbitrary command can't be shown to only read), read for status and logs.
NEEDS_GRANT = {"vm_access_grant_required", "vm_access_admin_required", "vm_access_grant_stale"}
ROOT_OPERATIONS = {"restart", "exec", "put", "keys"}


def _refusal(exc: transport.RequestFailure) -> str | None:
    body = exc.details.get("body")
    return body.get("error") if isinstance(body, dict) and isinstance(body.get("error"), str) else None


def _reason(args, operation: str) -> str:
    """Why the grant is needed, for the person who approves it: what kind of command, never its arguments, which can hold
    secrets and would read as consent to one command when the grant covers any for its length."""
    target = getattr(args, "unit", None) or getattr(args, "container", None)
    reason = {"exec": "To run commands as root", "put": "To write a file as root", "restart": f"To restart {target}",
              "keys": "To manage the SSH keys that log in as root",
              "status": "To read its status", "logs": f"To read the logs of {target}"}[operation]
    return reason[:200]


# How long an access a command asked for by itself lasts: enough for the task at hand, asked again after.
ASKED_SECONDS = 3600


def _ask_for_access(credential: Credential, args, params: dict, operation: str, refused: transport.RequestFailure) -> int | None:
    """Files the request a refused VM command needs, or finds the caller's own already waiting, and says who approves
    it. Only an agent asks: a person's refusal stands, and on its own VM an agent is told to use its shell. In an
    administrator's web chat or direct message with Clem (_persons_turn) Clem also puts its request on a card for their
    one click. Exit code 3: it waits for a person; run the command again once it is approved. None: approved now, so
    the command runs again."""
    me = _caller(credential)
    if me.get("kind") != "agent" or not isinstance(me.get("id"), str): raise refused
    if params.get("agent") == me["id"]: raise _own_vm(me["id"])
    level = "admin" if operation in ROOT_OPERATIONS else "read"
    target = {key: params[key] for key in ("agent", "vm") if key in params}
    body = {**target, "level": level, "durationSeconds": ASKED_SECONDS, "reason": _reason(args, operation)}
    receipt = os.environ.get("OPENORANGE_JOB_CONVERSATION_RECEIPT")
    if receipt: body["conversationReceipt"] = receipt
    try:
        filed = auth.request(credential.origin, "POST", "/api/v1/vm-access/requests", token=credential.token, body=body)
        request, url = filed.get("request") or {}, filed.get("approvalUrl")
    except transport.RequestFailure as exc:
        if _refusal(exc) != "vm_access_request_pending": raise
        request, url = _waiting_request(credential, target, me["id"]), None
    name = _vm_name(target)
    # A waiting request for root covers a command that only reads; said as what it is. A Sunport whose request for root
    # doesn't replace one for read still waiting refuses it.
    if request.get("level") not in (None, level, "admin"):
        raise CliError("vm_access_request_pending", f"A request for read access to {name} is already waiting; this command "
                       "needs root. It can be approved or turned down first, or it expires in a day.", request=request.get("id"))
    waiting = request.get("level") or level
    wanted = "root" if waiting == "admin" else "read"
    # Read asked for by a check, when the task needs root after all: one request for root replaces it.
    instead = _root_instead(target) if wanted == "read" else ""
    # A command that only reads never puts a root request on an administrator's card.
    if _persons_turn(receipt) and request.get("id") and request.get("payload_hash") and waiting == level:
        # The administrator who asked approves it with one click; any other agent's key, and any other turn, is refused
        # here and waits for a person below.
        if _put_on_card(credential, request, wanted, name, "Run the command again once it is approved." + instead):
            return None
    where = f" at {url}" if url else " on that agent's page" if "agent" in target else " in Compute"
    print(json.dumps({"error": {"code": "vm_access_requested", "request": request.get("id"), "level": wanted,
        "message": f"Asked for {wanted} access to {name}. An administrator approves it{where}; run the command "
                   f"again once they have.{instead}", **({"approvalUrl": url} if url else {})}}),
          file=sys.stderr)
    return 3


def _keys(args, credential: Credential) -> int:
    """oo vm keys: a VM command (hosts.vm-ssh-keys), asking for root on the VM as an exec does when refused."""
    params = vm_keys.params(args)
    try:
        submitted = jobs.submit(credential, vm_keys.CAPABILITY, params)
    except transport.RequestFailure as exc:
        if _refusal(exc) not in NEEDS_GRANT: raise
        # Listing only reads, so it never asks for root by itself: a request waiting would hold up the one the task needs.
        if args.keys_command == "list":
            raise CliError(_refusal(exc), "Listing a VM's keys needs root there, and asks for none by itself. A key an "
                           "administrator added for you shows in oo vm list (sshKeys). To list them all, ask for root "
                           f"once, for what the task needs: oo vm request {args.name} --level root --reason \"<why>\".") from None
        waits = _ask_for_access(credential, args, params, "keys", exc)
        if waits is not None: return waits
        submitted = jobs.submit(credential, vm_keys.CAPABILITY, params)
    if args.no_wait:
        print(json.dumps(submitted))
        return 0
    result = jobs.follow(credential, submitted["job"]["id"], args.timeout, args.interval,
                         token_file=getattr(args, "token_file", None), conversation_bound=submitted.get("conversationBound"),
                         completes_command=True)
    print(json.dumps(vm_keys.listing(args.name, result)))
    return jobs.exit_status(result)


def _placed(vm: dict) -> str:
    """A quoted VM as its provider, size and region; an older release's quote names no provider."""
    return " ".join(filter(None, (vm.get("provider"), vm.get("size"), "in", vm.get("region"))))


def _monthly(amounts: dict, prefix: str, charged: bool) -> str:
    """A quoted monthly price in dollars, as people see prices; a quote that gives none has no list price. One priced
    otherwise only is never shown as unpriced: nothing moves on it."""
    usd = amounts.get(prefix + "ListUsd")
    if usd is not None:
        return f"${usd} per month" + ("" if charged else " at list price")
    if any(key.startswith(prefix) and value is not None for key, value in amounts.items()):
        raise CliError("vm_move_price_unknown", "OpenOrange has no list price for this VM right now. Quote the move "
                                                "again later; nothing was moved.")
    return "no list price"


def _dollars_only(value):
    """VALUE with its amounts in US dollars only, as people see prices: a Sunport not yet updated quotes others too."""
    if isinstance(value, dict):
        return {key: _dollars_only(item) for key, item in value.items() if not key.endswith("Eur")}
    if isinstance(value, list):
        return [_dollars_only(item) for item in value]
    return value


def _left_behind(home: dict) -> str:
    """What of the agent's home folder the move leaves on the old VM, beside the keys and files only that VM uses."""
    def named(*reasons: str) -> str:
        return ", ".join(item["path"] + (f" ({max(item['bytes'] / 1e9, 0.1):.1f} GB)" if item.get("bytes") else "")
                         for item in home.get("left") or [] if item.get("reason") in reasons)
    caches, files = named("cache"), named("size", "mount", "processor")
    return ((f"Stays on the old VM, which the move deletes: {files}. First copy what the agent needs from there. " if files else "")
            + (f"Caches stay behind and fill again: {caches}. " if caches else ""))


def _move(args, credential: Credential) -> int:
    params = {"botId": args.name, "provider": args.provider, "region": args.region, "size": args.size}
    quote_job = args.quote_job
    if not quote_job:
        quote_job = jobs.submit(credential, "agents.move-vm", params)["job"]["id"]
    quoted = jobs.follow(credential, quote_job, args.timeout, args.interval,
                         token_file=getattr(args, "token_file", None))
    if jobs.exit_status(quoted) or not args.apply:
        print(json.dumps(_dollars_only(quoted)))
        return jobs.exit_status(quoted)
    result = quoted["job"].get("result") or {}
    price = result.get("quote") or {}
    charged = price.get("priceBasis") == "charged" or result.get("priceBasis") == "charged"
    current, destination = price.get("current") or {}, price.get("destination") or {}
    # An older release's quote names no provider: it moves agents only to Hetzner.
    if ((result.get("agent_id"), destination.get("provider", "hetzner_cloud"), destination.get("region"), destination.get("size"))
            != (args.name, args.provider, args.region, args.size)):
        raise CliError("vm_move_quote_mismatch", "Use a quote for the same agent, provider, region and size.")
    side_bots = ", ".join(result.get("side_bot_ids") or [])
    grants = result.get("grant_ids") or []
    exposed = current.get("networkMode") == "private_nat" and destination.get("networkMode") == "public_ipv4"
    processors = current.get("architecture"), destination.get("architecture")
    summary = (f"Move {args.name}{f' and {side_bots}' if side_bots else ''} from {_placed(current)} to {_placed(destination)}? "
               f"{'The new VM has a public IP address; the current one has none. ' if exposed else ''}"
               f"New VM: {_monthly(destination, 'monthly', charged)}. "
               f"Both VMs while they overlap: {_monthly(price, 'overlapMonthly', charged)}. "
               f"{_left_behind(result.get('home') or {})}"
               + (f"The new VM's processor is {processors[1]}, not {processors[0]}: programs the agent installed in its home "
                  "folder may need to be installed again. " if all(processors) and processors[0] != processors[1] else "")
               + f"{result['pause']} The move carries {len(grants)} active VM access grant(s). Quote job {quote_job}.")
    if args.yes:
        print(summary, file=sys.stderr)
    else:
        args.risky_change = lambda _args: summary
        confirm.ask(args)
    # Each list price the quote gave, as it gave it: the Sunport confirms the move against them.
    prices = {key: source[key] for source, key in ((destination, "monthlyListUsd"), (price, "overlapMonthlyListUsd"))
              if key in source}
    submitted = jobs.submit(credential, "agents.move-vm", {
        **params, "apply": True, "confirmAgentId": args.name, "sourceResourceId": price["sourceResourceId"],
        **prices, **({"priceBasis": "charged"} if charged else {}), "approvedGrantIds": grants,
    })
    return jobs.finish(args, credential, submitted)


def _ssh(args, credential: Credential, agent: bool) -> int:
    """SSH through the relay: the Host block for SSH config, or the pipe its ProxyCommand runs. A name goes into both
    as it is, so it must be an exact service VM name or agent ID."""
    name = args.name
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,62}" if agent else r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", name) \
            or not agent and len(name) > 40:
        raise CliError("invalid_vm_request", "Use an exact service VM name, or an agent ID with --agent.")
    root = agent and args.root
    if args.vm_command == "ssh-proxy":
        path = "/api/v1/vm-access/" + ("agents/" if agent else "vms/") + name + "/ssh"
        query = {"refusals": "typed"}
        if root:
            query["as"] = "root"
        return relay.ssh_proxy(credential, path, query, "vm_ssh_closed")
    proxy = ["vm", "ssh-proxy", *(["--agent"] if agent else []), *(["--root"] if root else []), name]
    return relay.ssh_config(args, credential, name + ("-root" if root else ""), proxy)


def _vm_name(target: dict) -> str:
    """A VM as a person reads it: a service VM's name, or the agent's VM."""
    return f"{target['agent']}'s VM" if "agent" in target else target["vm"]


def _root_instead(target: dict) -> str:
    """How to ask for root instead of the read a command asked for: once, for a task that installs, runs or changes."""
    ask = f"oo vm request --agent {target['agent']}" if "agent" in target else f"oo vm request {target['vm']}"
    return (f" If the task will also install, run or change anything there, ask for root now instead: {ask} --level root "
            "--reason \"<why, in plain words>\". It replaces this request, and root covers this command too.")


def _persons_turn(receipt: str | None) -> bool:
    """Whether a person's turn may be running this command, so Clem's gate can put its request on their card: web chat
    gives the turn's commands its receipt, and a chat app's run its own key (OPENORANGE_RUN_CREDENTIAL). Only the gate
    knows that key's sender: an administrator's linked account in a direct message gets the card; a group, an unlinked
    or unconfirmed sender and a run nobody asked for don't (CARD_ELSEWHERE)."""
    return bool(receipt or managed.run_credential())


# Refusals that leave the request waiting for a person on its page: another agent's key, which a person decides, and
# a turn Clem's gate puts on no card: nobody, or nobody it can still confirm, asked; a decision only a person makes
# that no person asked for; a group.
CARD_ELSEWHERE = {"vm_access_dashboard_approval_required", "clem_person_required", "clem_sender_unconfirmed",
                  "clem_administrator_required", "clem_group_refused"}


def _put_on_card(credential: Credential, request: dict, wanted: str, name: str, then: str) -> dict | None:
    """Puts the caller's own request on the card of the administrator asking, in web chat or their direct message with
    Clem, for their one click: approval_required, exit code 3. The decision when it was
    approved at once; None when it waits for a person elsewhere, as any other agent's request does."""
    try:
        decided = auth.request(credential.origin, "POST", f"/api/v1/vm-access/requests/{request['id']}/decision",
                               token=credential.token, body={"decision": "allow", "payloadHash": request["payload_hash"]})
        return decided if (decided.get("request") or {}).get("status") == "approved" else None
    except transport.RequestFailure as exc:
        if exc.code == "approval_required":
            said = exc.details.get("message")
            raise transport.RequestFailure("approval_required", details={**exc.details,
                "message": f"{said if isinstance(said, str) and said else f'Asked for {wanted} access to {name}.'} {then}",
                "request": request.get("id")}) from None
        if _refusal(exc) not in CARD_ELSEWHERE: raise
    return None


def _caller(credential: Credential) -> dict:
    """Who calls: its kind and ID."""
    principal = auth.request(credential.origin, "GET", "/api/v1/auth/me", token=credential.token).get("principal") or {}
    return {"kind": principal.get("kind"), "id": principal.get("id")}


def _own_vm(agent: str) -> CliError:
    """An agent's command on its own VM: its shell does that with no grant. Root there is a person's decision, unless
    the agent already runs as root on it (oo runs as the agent, on that VM)."""
    if portable.is_root():
        return CliError("own_vm", "This is your own VM and you are root here: run it in your own shell, system "
                                  "packages included (apt-get update && apt-get install -y <package>); that needs no "
                                  "grant and no request. Confirm risky system changes with the person you work "
                                  "for first.")
    return CliError("own_vm", "This is your own VM: run it in your own shell; that needs no grant. Root needs your "
                              "owner's or an administrator's yes: ask with oo vm request --agent "
                              f"{agent} --level root --reason \"<why>\".")


def _waiting_request(credential: Credential, target: dict, principal: str) -> dict:
    """The caller's own request already waiting for this VM: never another's, which it must not decide."""
    listing = auth.request(credential.origin, "GET", "/api/v1/vm-access", token=credential.token)
    rows = listing.get("agentVms", []) if "agent" in target else listing.get("vms", [])
    key, name = ("agent", target["agent"]) if "agent" in target else ("name", target["vm"])
    for row in rows:
        if row.get(key) == name:
            for request in row.get("requests", []):
                if request.get("status") == "pending" and request.get("principal_id") == principal:
                    return request
    return {}


def _request_hash(credential: Credential, request_id: str) -> str:
    """A request's payload_hash, from the requests oo vm list shows the caller."""
    listing = auth.request(credential.origin, "GET", "/api/v1/vm-access", token=credential.token)
    for row in [*listing.get("vms", []), *listing.get("agentVms", [])]:
        for request in row.get("requests", []):
            if request.get("id") == request_id and isinstance(request.get("payload_hash"), str):
                return request["payload_hash"]
    raise CliError("vm_access_request_not_found", "No such request among yours; give its --payload-hash.")
