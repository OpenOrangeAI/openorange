"""`oo backups`: Settings › Backups, as the hosts.backups and hosts.backup-*/snapshot-* jobs.

Nightly backups copy the Sunport off its server; daily backups and snapshots copy a machine's whole disk. Each
command runs its job as you, follows it to its end and prints the finished job, whose result is the backups as they
stand: recovery.read reads them, recovery.manage changes them, both with jobs.create.
"""

from __future__ import annotations

import json

from . import confirm, jobs

SWITCH = ("on", "off")


def add_parser(groups, connection, wait_options) -> None:
    backups = groups.add_parser("backups", parents=[connection], help="nightly backups, daily backups and snapshots",
                                description=(
        "Nightly backups of this Sunport, and daily backups and snapshots of its machines, as Settings › Backups "
        "shows them. Nightly backups copy the Sunport's database, settings and files off its server every night. "
        "Daily backups and snapshots copy a machine's whole disk while it runs: the provider keeps the last seven "
        "daily backups, and a snapshot until you delete it. Only machines on Hetzner have them. Daily "
        "backups you turn on and snapshots you take are charged to the prepaid balance, and count toward the monthly "
        "server budget (server_budget_limit); so are nightly backups, unless they come with the Sunport, as on "
        "OpenOrange capacity. An administrator restores an agent or service VM with oo backups restore.\n\n"
        "Each command runs a job and follows it to its end: exit 0 done, 1 failed, 124 timed out while the job "
        "continues (oo jobs wait JOB_ID). The finished job's result is the backups as they stand. Reading needs "
        "recovery.read and changing recovery.manage, both with jobs.create. MACHINE is a machine's resource from "
        "oo backups list."), epilog=(
        "examples:\n"
        "  oo backups list\n"
        "  oo backups nightly on\n"
        "  oo backups daily MACHINE on\n"
        "  oo backups snapshot MACHINE --name \"Before the upgrade\"\n"
        "  oo backups delete-snapshot SNAPSHOT_ID\n"
        "  oo backups restore MACHINE IMAGE_ID --name VM_NAME\n"
        "  oo backups restore MACHINE nightly:TIME --name AGENT_ID"))
    commands = backups.add_subparsers(dest="backups_command")
    listing = commands.add_parser("list", parents=[connection], help="the backups and snapshots, checked again",
                                  description=(
        "Check this Sunport's machines again, as Check again does, and print their backups as the job's result: "
        "nightly backups, then each machine (resource, kind, provider) with its daily backups and snapshots, and "
        "snapshots of machines that are gone. An agent VM on OpenOrange capacity lists its nightly copies "
        "(nightlyPoints, newest first: id nightly:TIME and createdAt, each its whole disk as it was that night, "
        "without its attached volumes), or why it has none yet (nightlyUnavailable). Prices and who asked show to "
        "administrators."))
    nightly = commands.add_parser("nightly", parents=[connection], help="turn nightly backups on or off",
                                  description=(
        "Turn nightly off-server backups of this Sunport on or off. Turning them off deletes every one of them, "
        "which can't be undone: it asks first, or takes --yes."))
    nightly.add_argument("state", choices=SWITCH, help="on or off")
    daily = commands.add_parser("daily", parents=[connection], help="turn a machine's daily backups on or off",
                                description=(
        "Turn a machine's daily backups on or off. Turning them off deletes the machine's backups now, which "
        "can't be undone: it asks first, or takes --yes. Daily backups OpenOrange set up can't be turned off "
        "(daily_backups_not_owner) until you turn them on here, which takes them over, charged from then on."))
    _machine(daily)
    daily.add_argument("state", choices=SWITCH, help="on or off")
    confirm.risky(nightly, lambda args: "Turn nightly backups off? That deletes every one of them, which can't be "
                                        "undone." if args.state == "off" else None)
    confirm.risky(daily, lambda args: f"Turn the daily backups of {args.machine} off? That deletes its backups now, "
                                      "which can't be undone." if args.state == "off" else None)
    snapshot = commands.add_parser("snapshot", parents=[connection], help="take a snapshot of a machine",
                                   description=(
        "Take a snapshot of a machine's whole disk. It is kept, and charged by its size each month, until you "
        "delete it; a machine keeps a limited number (snapshot_limit)."))
    _machine(snapshot)
    snapshot.add_argument("--name", help="its name: letters, digits, spaces and . _ : ( ) / -")
    delete = commands.add_parser("delete-snapshot", parents=[connection], help="delete a snapshot taken here",
                                 description="Delete a snapshot taken here. It asks first, or takes --yes.")
    delete.add_argument("snapshot", metavar="SNAPSHOT_ID", help="the snapshot's ID, from oo backups list")
    confirm.risky(delete, "Delete the snapshot {snapshot}? It can't be undone.")
    restore = commands.add_parser("restore", parents=[connection], help="put a VM back to one of its backups or snapshots",
                                  description=(
        "Put an agent or service VM back to one of its own daily backups or snapshots. This overwrites everything on "
        "the VM. A snapshot of the VM is taken first, which is the way back: it is charged until you delete it and "
        "counts toward the machine's limit (snapshot_limit: delete one first). The job follows the restore "
        "to success or failure. If the wait expires, refresh with oo backups list before retrying: the restore "
        "may still complete. An agent or service VM on OpenOrange capacity goes back to a snapshot an update took of it instead: "
        "IMAGE_ID is pre-update:JOB_ID, from preUpdateSnapshots in oo backups list. That overwrites its disk, and the VM "
        "restarts. Its current state is kept first as a snapshot for 7 days (kind restore), and restoring from that "
        "one undoes it. An agent's VM on OpenOrange capacity also goes back to one of its nightly copies: IMAGE_ID is "
        "nightly:TIME, from nightlyPoints in oo backups list, and VM_NAME is the agent's ID. Its whole disk goes back to "
        "that night: everything since is lost, attached volumes aren't included, and a secret deleted since comes back. "
        "Its current state is kept first as a safety snapshot, and the result's way_back undoes it (oo backups restore MACHINE "
        "pre-update:JOB_ID --name VM_NAME). The agent is then brought up to date, even while its updates are held, "
        "which stay held, and must answer a test message: the job succeeds only then. Otherwise it fails "
        "(nightly_restore_incomplete) saying what the re-seed did, what the test message got back and that way back; "
        "the same restore again within a day only brings the agent up to date. Only OpenClaw and Hermes agents, on a VM "
        "no other agent runs on (nightly_restore_shared_vm), for now. Only a "
        "person who is an administrator can ask; an agent's key is refused (administrator_required). It asks first, "
        "or takes --yes."))
    _machine(restore)
    restore.add_argument("image", metavar="IMAGE_ID",
                         help="the backup's or snapshot's ID, pre-update:JOB_ID for an update's or a restore's snapshot, or nightly:TIME for an agent VM's nightly copy, from oo backups list")
    restore.add_argument("--name", required=True, metavar="VM_NAME", help="the VM's name, to confirm which one is overwritten")
    confirm.risky(restore, lambda args: (
        f"Restore {args.name} from {args.image}? This overwrites its disk. Its current state is kept for 7 days first."
        if args.image.startswith("pre-update:") else
        f"Restore {args.name} from its nightly copy {args.image}? Its whole disk goes back to that night: everything since "
        "is lost, attached volumes aren't included, and a secret deleted since comes back. Then the agent is brought up "
        "to date and must answer a test message. Its current state is kept first as a safety snapshot, your way back."
        if args.image.startswith("nightly:") else
        f"Restore {args.name} from {args.image}? This overwrites everything on the VM. A snapshot is taken first."))
    for command in (listing, nightly, daily, snapshot, delete, restore):
        command.add_argument("--no-wait", action="store_true", help="print the accepted job instead of following it")
        wait_options(command)


def _machine(parser) -> None:
    parser.add_argument("machine", metavar="MACHINE", help="the machine's resource, from oo backups list")


def _switch(args, field: str) -> dict:
    return {field: True} if args.state == "on" else {field: False, "confirmDeleteBackups": True}


def run(args, credential) -> int:
    command = args.backups_command
    if command == "list":
        capability, params = "hosts.backups", {}
    elif command == "nightly":
        capability, params = "hosts.backup-nightly", _switch(args, "nightly")
    elif command == "daily":
        capability, params = "hosts.backup-daily", {"machine": args.machine, **_switch(args, "daily")}
    elif command == "snapshot":
        capability, params = "hosts.snapshot-create", {"machine": args.machine, **({"name": args.name} if args.name else {})}
    elif command == "restore":
        # A nightly copy is the agent's own job: its VM's restore, then its re-seed and a test message.
        capability = "agents.nightly-restore" if args.image.startswith("nightly:") else "hosts.backup-restore"
        params = {"machine": args.machine, "image": args.image, "confirm": args.name,
                  # An agent VM's name is its agent's ID: the agent's job names it.
                  **({"botId": args.name} if capability == "agents.nightly-restore" else {})}
    else:
        capability, params = "hosts.snapshot-delete", {"snapshot": args.snapshot, "confirm": args.snapshot}
    result = jobs.submit(credential, capability, params)
    if args.no_wait:
        print(json.dumps(result))
        return 0
    return jobs.wait(credential, result["job"]["id"], args.timeout, args.interval, token_file=getattr(args, "token_file", None),
                     conversation_bound=result.get("conversationBound"))
