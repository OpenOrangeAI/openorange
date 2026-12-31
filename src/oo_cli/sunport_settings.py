"""`oo sunport`: the Sunport's own settings, as Settings › Updates, Privacy, Data sharing, Maintenance access,
Sign-in, Megabrain and Billing's team limits show them.

Each command prints the setting as JSON, and with an option changes it; every change is audited. The API
takes the update preference and the privacy settings whole, so a change that leaves part out reads it first,
and that part stays as it is.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from functools import partial
from pathlib import Path
from urllib.parse import quote

from . import confirm, megabrain, sunport_disk, sunport_security, sunport_server
from .api_access import Client
from .display import dumps
from .errors import CliError

PREFERENCE = "/managed-update-preference"
UPDATE_NOW = "/update-now"
VM_AGENTS = "/vm-agents"
POLICY = ("automatic", "windows", "timeZone", "holdUntil", "security")
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
PRIVACY = "/request-content-settings"
ARCHIVE = "/request-content-archive"
# Each archive option and its key in the API.
ARCHIVE_FIELDS = (("endpoint", "endpoint"), ("region", "region"), ("bucket", "bucket"), ("prefix", "prefix"),
                  ("access_key_id", "accessKeyId"))
SECRET_MAX = 256
BEHAVIOR_SETTINGS = "/sunport-behavior-settings"
BEHAVIOR_SWITCHES = (
    ("agent-messaging", "agentMessaging", "agent messaging"),
    ("scheduled-tool-runs", "scheduledToolRuns", "scheduled runs with web tools"),
    ("browser-check-help", "browserCheckHelp", "asking people to pass websites' checks (CAPTCHAs)"),
    ("chat-sharing", "chatSharing", "sharing people's own chats"),
    ("automatic-model-switch", "automaticModelSwitch", "switching models automatically"),
)
DATA_SHARING = "/data-sharing"
KEY_CUSTODY = "/key-custody"
# Each optional sharing choice: its option, its key in the API, and its name in a confirmation.
SHARING = (("diagnostic_evidence", "diagnosticEvidence", "diagnostic evidence"),
           ("investigator_access", "investigatorAccess", "investigator access"),
           ("ai_triage", "aiTriage", "AI triage of alerts"),
           ("error_reports", "errorReports", "error reports"),
           ("assistant_use", "assistantUse", "assistant use"),
           # The one choice that is on until an administrator turns it off; its confirmation is its own sentence.
           ("key_handoff", "keyHandoff", None))
SIGN_IN = "/member-sign-in"
SIGN_IN_CODES = "/sign-in-codes/settings"
MAINTENANCE = "/maintenance-access"
# How long --open lets OpenOrange in; an older Sunport opens grants for 1h only.
MAINTENANCE_DURATIONS = ("1h", "24h", "until-closed")
# The team's limits, and an administrator's request to the OpenOrange team for more: each option and its key in the API.
QUOTA = "/quota"
QUOTA_REQUESTS = "/quota-requests"
QUOTA_CAPS = (("vms", "vms"), ("names", "names"), ("weekly_names", "weeklyNewNames"))
RETENTION = ("0", "7", "14", "30", "90", "forever")
WINDOW = re.compile(r"(?:([a-z,-]+) +)?(\d{2}:\d{2})-(\d{2}:\d{2})")
UTC_HOURS = re.compile(r"(\d{1,2})-(\d{1,2})")


def add_parsers(groups, connection, wait_options) -> None:
    sunport = groups.add_parser("sunport", parents=[connection],
                                help="updates, privacy, data sharing, maintenance access, server disk and other Sunport settings",
                                description=(
        "Read and change the Sunport's own settings, as Settings › Updates, Privacy, Data sharing, Megabrain, "
        "Maintenance access and Server disk do. "
        "Each command prints the setting as JSON (oo sunport disk prints its finished job); with an option it changes "
        "it, and every change is audited."),
                                epilog=(
        "examples:\n"
        "  oo sunport updates\n"
        "  oo sunport updates --window mon-fri 22:00-04:00 --time-zone Europe/Berlin\n"
        "  oo sunport update-now\n"
        "  oo sunport vm-agents\n"
        "  oo sunport update-history --limit 5\n"
        "  oo sunport desired-state\n"
        "  oo sunport health\n"
        "  oo sunport privacy --retention 30 --admin-view off\n"
        "  oo sunport data-sharing --ai-triage on\n"
        "  oo sunport keys --export recovery.json\n"
        "  oo sunport megabrain on\n"
        "  oo sunport maintenance --open --for 24h\n"
        "  oo sunport quota show\n"
        "  oo sunport quota request --vms 10 --reason \"We run one agent per customer.\"\n"
        "  oo sunport console-password --reveal\n"
        "  oo sunport owner-hop --set off\n"
        "  oo sunport sign-in-codes --set off\n"
        "  oo sunport sign-in --set on\n"
        "  oo sunport host-forget --unseen-minutes 10\n"
        "  oo sunport disk grow 80 --price 1.20 --restart"))
    sunport.formatter_class = partial(sunport.formatter_class, max_help_position=28)
    commands = sunport.add_subparsers(dest="sunport_command")
    sunport_disk.add_parser(commands, connection, wait_options)
    sunport_server.add_parsers(commands, connection, wait_options)
    updates = commands.add_parser("updates", parents=[connection], help="whether and when updates install themselves",
                                  description=(
        "Without options, print the update policy: whether OpenOrange's updates install automatically "
        "(automatic), the weekly windows they may start in (windows), the time zone those and the hold date follow "
        "(timeZone), the day before which none starts (holdUntil), whether security updates wait for the windows "
        "or install at once (security), who changed it and when, and its revision. --hold puts updates on hold and "
        "--automatic lets them install again. Each --window adds a window: its days (mon-fri, or sat,sun; every "
        "day without them) and its HH:MM times; one that ends at or before its start runs past midnight, and "
        "00:00-00:00 is the whole day. --any-time lifts the windows. The old --window START-END in whole UTC hours "
        "still works and sets the time zone to UTC. An update already running may finish, and manual updates are "
        "not affected. agentRefreshWave shows how many eligible agents refresh at once. It is read-only and names a "
        "host override if one is active. Reading needs settings.read and changing settings.write."), epilog=(
        "examples:\n"
        "  oo sunport updates --hold\n"
        "  oo sunport updates --window mon-fri 22:00-04:00 --window sat,sun 00:00-00:00 --time-zone Europe/Berlin\n"
        "  oo sunport updates --hold-until 2026-11-01\n"
        "  oo sunport updates --security asap\n"
        "  oo sunport updates --any-time"))
    switch = updates.add_mutually_exclusive_group()
    switch.add_argument("--automatic", dest="automatic", action="store_const", const=True,
                        help="install updates automatically")
    switch.add_argument("--hold", dest="automatic", action="store_const", const=False, help="put updates on hold")
    hours = updates.add_mutually_exclusive_group()
    hours.add_argument("--window", action="append", nargs="+", metavar="WINDOW",
                       help="[DAYS] START-END, once per window, such as mon-fri 22:00-04:00")
    hours.add_argument("--any-time", action="store_true", help="at any time")
    updates.add_argument("--time-zone", metavar="ZONE", help="the IANA time zone, such as Europe/Berlin")
    until = updates.add_mutually_exclusive_group()
    until.add_argument("--hold-until", metavar="YYYY-MM-DD", help="start no automatic update before this day")
    until.add_argument("--no-hold-until", dest="hold_until", action="store_const", const="", help="drop the hold date")
    updates.add_argument("--security", choices=("window", "asap"),
                         help="whether security updates wait for the windows or install at once")
    vm_agents = commands.add_parser("vm-agents", parents=[connection], help="turn on VM agents for this Sunport, if it may",
                                    description=(
        "Without options, print where VM agents stand, as Settings › Updates shows it: on, or refusal (why they can't "
        "be turned on, with a code and a message), and last, how the last request ended. --enable asks for them. "
        "OpenOrange decides, and refuses through a hold of its own. It can't be turned off again, and the "
        "dashboard and Clem restart during it. It costs nothing by itself: each VM is then billed by the hour and counts "
        "toward the monthly server budget. Reading needs settings.read and asking settings.write; Clem's request waits "
        "for an administrator's click, and an agent's own key is refused."), epilog=(
        "examples:\n"
        "  oo sunport vm-agents\n"
        "  oo sunport vm-agents --enable"), formatter_class=argparse.RawDescriptionHelpFormatter)
    vm_agents.add_argument("--enable", action="store_true", help="ask to turn VM agents on")
    confirm.risky(vm_agents, lambda args: ("Turn on VM agents? It can't be turned off again, and the dashboard and Clem restart."
                                           if args.enable else None))
    update_now = commands.add_parser("update-now", parents=[connection], help="update this Sunport now, if it may update",
                                     description=(
        "Without options, print what an update now would do, as Settings › Updates shows it: available (the release "
        "it would install), or refusal (why not, with a code and a message), and last, how the last request ended. "
        "Each agent's live activity is busy, idle or unknown with a reason (activity.agents). "
        "--install asks for that release and pauses agents before installation. The waiting status shows the maintenance "
        "phase, deadline, each agent's pause state and whether it has a saved continuation. Paused or interrupted runs can "
        "receive a message to continue in their original conversation when the wait ends. "
        "New web chat messages wait during maintenance. --now can install over running work on older releases. "
        "--cancel drops an update that still waits. With --snapshot-first, every machine is snapshotted "
        "before anything is installed (snapshot says whether that's offered, and the update never runs without the "
        "snapshot asked for). "
        "OpenOrange decides, and picks the release: the newest on this "
        "Sunport's channel, never another. It refuses through a hold OpenOrange set, and while a rollout is stopped; "
        "this Sunport's own hold (oo sunport updates --hold) stops only automatic updates. While OpenOrange is still "
        "trying the release on "
        "its first Sunports (a refusal such as release_rolling_out, with available naming it), --install waits: the "
        "request starts by itself the moment it may, within the hour. The request reaches it within a minute; follow "
        "the update with oo sunport update-history. The dashboard and Clem restart during it, and each agent restarts "
        "in turn. Reading needs settings.read and asking settings.write; Clem's request waits for an "
        "administrator's click."), epilog=(
        "examples:\n"
        "  oo sunport update-now\n"
        "  oo sunport update-now --install\n"
        "  oo sunport update-now --install --now\n"
        "  oo sunport update-now --cancel\n"
        "  oo sunport update-now --install --snapshot-first"), formatter_class=argparse.RawDescriptionHelpFormatter)
    update_now.add_argument("--install", action="store_true", help="ask for the release on offer now")
    update_now.add_argument("--now", action="store_true",
                            help="with --install: on older Sunports, install at once and stop running work")
    update_now.add_argument("--cancel", action="store_true", help="drop an update that still waits for agents' work")
    update_now.add_argument("--json", action="store_true", help="print the JSON result (also the default)")
    update_now.add_argument("--snapshot-first", action="store_true", help="with --install: snapshot every machine first")
    # --now asks once it has read whose work it stops (update_now).
    confirm.risky(update_now, lambda args: ("Request an update for this Sunport? The dashboard, Clem and its "
                                            "agents restart during it." if args.install and not args.now else None))
    history = commands.add_parser("update-history", parents=[connection], help="the installed release and the last updates",
                                  description=(
        "Print the release installed now (installed) and the last installs and updates as JSON, newest first "
        "(updates): each with its kind, the release it went from and to, when it started and finished, and how it "
        "ended, with a failed one's phase, exit code and reason. Needs sunport.read."))
    history.add_argument("--limit", type=int, metavar="N", help="only the latest N updates")
    commands.add_parser("desired-state", parents=[connection],
                        help="what OpenOrange manages for this Sunport, and whether it runs it",
                        description=(
        "Print what OpenOrange manages for this Sunport and whether the Sunport runs it, as Managed by OpenOrange "
        "in Settings › Updates shows it: in_sync, differences or not_reported overall (state), how many fields are "
        "pending or differ (differences), when the Sunport last checked (checkedAt), and each field with its desired "
        "value and status: applied, pending (on its way), drift (the next update or redeploy applies the desired "
        "value) or not_reported. The dashboard shows US dollars, and each person chooses its language. Request "
        "privacy belongs to the Sunport. This view is read-only and needs sunport.read."))
    commands.add_parser("health", parents=[connection], help="the Sunport's health in one read", description=(
        "Print the Sunport's health as JSON: the release installed now and the latest updates with how each ended "
        "(release, updates), whether its configuration is in sync (configuration), the last 24 hours' model requests "
        "and failures per model with p95 and the commonest error code (requests), each service's state, health and "
        "this month's calls and failed calls (services), each server's state and when it was last seen "
        "(servers), and the bots whose web search and browser use isn't being counted, with the agent whose "
        "machine they run on, why and since when (refusedCounts). A part that can't be read now is null. No messages, "
        "keys, people or spend. Needs "
        "sunport.observe, which an administrator may give an agent connected from elsewhere (oo permissions add "
        "--agent AGENT --permission sunport.observe:*); every read is audited."))
    privacy = commands.add_parser("privacy", parents=[connection], help="how long request content is kept, and who sees it",
                                  description=(
        "Without options, print the privacy settings for the text of model requests and replies: how many days it "
        "is kept (retentionDays: 0 keeps none, forever disables age clearing), whether administrators can open other "
        "people's (adminView; everyone can always open their own), and whether the Sunport holds its own key to "
        "open encrypted content (sunportKey). Usage and billing numbers are always kept. Content older than a "
        "new period is removed within the next quarter hour. Before the first change, give both options. Reading "
        "needs settings.read and changing settings.write. Spend-log retention is shown alongside request-content "
        "retention, and can be changed separately. A setting forced by the host is read-only."), epilog=(
        "examples:\n"
        "  oo sunport privacy\n"
        "  oo sunport privacy --retention 30\n"
        "  oo sunport privacy --admin-view on"))
    privacy.add_argument("--retention", choices=RETENTION, help="days to keep it: 0, 7, 14, 30, 90 or forever (14 until chosen)")
    privacy.add_argument("--disk-budget", choices=("10", "25", "40", "none"),
                         help="maximum share of server disk for request content (default 25 percent), or none")
    privacy.add_argument("--admin-view", choices=("on", "off"), help="whether administrators can open other people's")
    privacy.add_argument("--spend-log-retention", metavar="DAYS",
                         help="how long to keep full spend-log entries, such as 90d or never")
    privacy.add_argument("--allow-shorten-spend-logs", action="store_true",
                         help="confirm deletion of spend logs older than the shorter retention")
    archive = commands.add_parser("archive", parents=[connection],
                                  help="move request content past its retention to an S3 bucket instead of deleting it",
                                  description=(
        "Without options, print where request text goes instead of being deleted: the S3-compatible bucket (endpoint, "
        "region, bucket, prefix, accessKeyId; never the secret key), whether it is on (enabled), and what it holds "
        "(status: files, requests, bytes, the last file, and how this Sunport's last pass went). While it is on, text "
        "past its retention or the disk budget goes to the bucket as encrypted Parquet files, one or more per day, "
        "and leaves the Sunport only once the bucket holds it; a file the bucket doesn't take leaves its text where "
        "it is. The files are encrypted with a key the Sunport keeps and recovers with its other secrets; the bucket "
        "holds only ciphertext. Any S3-compatible store works: Hetzner Object Storage, AWS S3, Cloudflare R2, MinIO. "
        "Turning it on checks the bucket with a small file, and creates the bucket when it is missing. It needs "
        "request text kept at least 7 days, and spend logs kept forever or more than a day longer than the text. "
        "Options left out keep what was saved; the first change needs every one, the secret key read from a file or "
        "stdin (-), never the command line. Reading needs settings.read; changing it is a person's own, with "
        "sunport.root, never an agent's, and is audited."), epilog=(
        "examples:\n"
        "  oo sunport archive\n"
        "  oo sunport archive --set on --endpoint https://hel1.your-objectstorage.com --region hel1 \\\n"
        "      --bucket my-request-archive --access-key-id KEY_ID --secret-access-key-file -\n"
        "  oo sunport archive --set off --yes"))
    archive.add_argument("--set", dest="enabled", choices=("on", "off"), help="turn the archive on or off")
    confirm.risky(archive, lambda args: args.enabled == "off" and (
        "Turn the request archive off? Request text past its retention, or over the disk budget, is deleted again "
        "from the next pass, including any the bucket hasn't taken yet.") or None)
    archive.add_argument("--endpoint", help="the store's HTTPS origin on the public internet, such as "
                                            "https://hel1.your-objectstorage.com")
    archive.add_argument("--region", help="the store's region, such as hel1")
    archive.add_argument("--bucket", help="the bucket; made when it doesn't exist")
    archive.add_argument("--prefix", help="where in the bucket the files go (the Sunport's ID unless set; '' for none)")
    archive.add_argument("--access-key-id", help="the bucket's access key ID")
    archive.add_argument("--secret-access-key-file", metavar="FILE",
                         help="a file with the bucket's secret access key, or - for stdin")
    for command, key, label in BEHAVIOR_SWITCHES:
        # The host forces every one but these two.
        note = {"browserCheckHelp": "",
                "automaticModelSwitch": "If a model is down, an agent whose fallbacks nobody set goes on with a similar one "
                                        "that costs the same or less. It is on until turned off, for every agent here or "
                                        "for one with oo agents models AGENT --automatic-model-switch off. "}.get(
            key, "An active override is forced by the host and makes the saved setting read-only. ")
        switch = commands.add_parser(command, parents=[connection], help=f"whether the Sunport allows {label}",
                                     description=f"Read or change whether this Sunport allows {label}. {note}"
                                     "Reading needs settings.read and changing needs settings.write.")
        switch.add_argument("--set", dest="enabled", choices=("on", "off"), help=f"turn {label} on or off")
        switch.set_defaults(behavior_key=key)
    commands.add_parser("usage-summary", parents=[connection], help="daily usage counts for this Sunport (settings.read)")
    sunport_security.add_parser(commands, connection)
    sharing = commands.add_parser("data-sharing", parents=[connection], help="what this Sunport shares with OpenOrange",
                                  description=(
        "Without options, print what this Sunport shares with OpenOrange: what it always sends and why (required), "
        "the optional sharing an administrator may turn on (optional), and the choices now (dataSharing), each off "
        "until an administrator turns it on; OpenOrange refuses those without it. Automatic key handoff is the "
        "exception, on until an administrator turns it off: the Sunport's server then refuses to hand its keys over, "
        "and keyHandoffs lists what it answered each time it was asked. Error reports follow the Sunport's tier until "
        "an administrator chooses: on for a public Sunport (from a sign-up), off for an enterprise one; "
        "errorReportsDefault says whether it is still the default. Assistant use starts the same way, and off once an "
        "administrator turned error reports off (assistantUseDefault). Nightly backups to OpenOrange "
        "are their own setting: oo backups nightly. Each option turns one choice on or off and leaves the others "
        "as they are; turning one on asks for confirmation. "
        "Every change is audited, and one Clem asks for waits for an administrator. Reading needs settings.read and "
        "changing sunport.root."), epilog=(
        "examples:\n"
        "  oo sunport data-sharing\n"
        "  oo sunport data-sharing --ai-triage on\n"
        "  oo sunport data-sharing --investigator-access off --diagnostic-evidence off\n"
        "  oo sunport data-sharing --key-handoff off"))
    sharing.add_argument("--diagnostic-evidence", choices=("on", "off"),
                         help="whether OpenOrange may collect redacted logs from the server to investigate a problem")
    sharing.add_argument("--investigator-access", choices=("on", "off"),
                         help="whether an OpenOrange investigator may read conversations, files and personal data")
    sharing.add_argument("--ai-triage", choices=("on", "off"),
                         help="whether this Sunport's alerts may go to an AI model that suggests a cause")
    sharing.add_argument("--key-handoff", choices=("on", "off"),
                         help="whether the server may hand the Sunport's keys over, sealed, to the server that takes "
                              "the Sunport over (on by default; off means such a move needs your recovery file)")
    sharing.add_argument("--error-reports", choices=("on", "off"),
                         help="whether the server may send its own errors, scrubbed and counted by hour, with its "
                              "health check-in")
    sharing.add_argument("--assistant-use", choices=("on", "off"),
                         help="whether the daily usage counts include how many people use this Sunport from ChatGPT, "
                              "Claude or another assistant, and how many came back")
    confirm.risky(sharing, sharing_question)
    keys = commands.add_parser("keys", parents=[connection], help="who holds this Sunport's keys, and holding them yourself",
                               description=(
        "Without options, print who holds this Sunport's keys: held is true once OpenOrange has deleted its "
        "copy, with since when, and the answer to the last request. To hold them yourself, --export saves the "
        "recovery file (the keys, and a new password for the nightly backups), then --hold sends that file back "
        "and OpenOrange deletes its copy; its own backups from before then keep one until they expire. Restoring "
        "the Sunport "
        "onto a new server then needs your recovery file if the "
        "Sunport can't hand its keys over itself. Only the Sunport's owner does this, signed in as themselves "
        "(where there is no owner, an administrator with sunport.root); never with an API key or through Clem. "
        "Every step is audited."), epilog=(
        "examples:\n"
        "  oo sunport keys\n"
        "  oo sunport keys --export recovery.json\n"
        "  oo sunport keys --hold recovery.json"))
    keys.add_argument("--export", metavar="FILE", help="save the recovery file as FILE, which must not exist yet")
    keys.add_argument("--hold", metavar="FILE", help="send back the recovery file you exported last, to hold the keys")
    confirm.risky(keys, lambda args: "Hold this Sunport's keys yourself? OpenOrange deletes its copy, and this can't be "
                                     "undone." if args.hold else None)
    cancellation = commands.add_parser("job-cancellation", parents=[connection],
                                       help="whether experimental job cancellation is enabled", description=(
        "Without options, print whether experimental job cancellation is enabled (jobs.read). --set on or off "
        "changes the Sunport's default-on switch (sunport.root), with an audit entry. An explicit off stays off across updates. The host administrator's "
        "OPENORANGE_JOB_CANCELLATION_ENABLED=1 overrides off. A request never deletes VMs or data, and "
        "already-dispatched work may finish normally."))
    cancellation.add_argument("--set", dest="enabled", choices=("on", "off"), help="enable cancellation requests, or not")
    persistent_grants = commands.add_parser("persistent-vm-grants", parents=[connection],
        help="whether administrators can grant Clem persistent access to agent VMs", description=(
        "Print the effective setting and its source (settings.read). --enable or --disable changes the saved choice "
        "(sunport.root), as Settings > Clem does. Off by default; the host can override it. Disabling leaves existing "
        "grants in place until revoked."))
    persistent_toggle = persistent_grants.add_mutually_exclusive_group()
    persistent_toggle.add_argument("--enable", dest="enabled", action="store_true", default=None, help="allow new persistent grants")
    persistent_toggle.add_argument("--disable", dest="enabled", action="store_false", help="stop new persistent grants")
    host_forget = commands.add_parser("host-forget", parents=[connection],
                                      help="how long a server must go unseen before oo vm forget forgets it",
                                      description=(
        "Without options, print how many minutes a server OpenOrange doesn't manage must go unseen before oo vm "
        "forget forgets it (unseenMinutes, hosts.read): 1440, 24 hours, unless the Sunport set its own. "
        "--unseen-minutes changes it (sunport.root), from 5 to 43200, with an audit entry; a test Sunport shortens it "
        "for an end-to-end run, and 1440 puts it back."))
    host_forget.add_argument("--unseen-minutes", type=int, metavar="MINUTES", help="the new threshold, 5 to 43200")
    dashboard_chat = commands.add_parser("dashboard-chat", parents=[connection],
                                         help="managed chat from native dashboards, which is always on", description=(
        "Managed chat from agents' native dashboards is always on: a person's send into a managed chat runs through "
        "Chat as them, with their own permissions, spend and limits. Without options, print it (agents.dashboard). "
        "--set on turns it on for a Sunport on an older release (sunport.root) and changes nothing on a newer one; "
        "--set off is refused, since it can't be turned off."))
    dashboard_chat.add_argument("--set", dest="enabled", choices=("on", "off"),
                                help="on: turn it on on an older release; off is refused")
    approvals = commands.add_parser("schedule-approvals", parents=[connection],
                                    help="whether messenger schedule owner approvals are enabled", description=(
        "Without options, print the default-off schedule owner approvals switch (agents.chat). --set on or off "
        "changes it (sunport.root), with an audit entry. A linked current owner must still approve each DM session "
        "before it may read all reminder text and cancel the agent's schedules for up to 30 minutes. "
        "The host administrator's OPENORANGE_SCHEDULE_OWNER_APPROVALS=1 overrides off."))
    approvals.add_argument("--set", dest="enabled", choices=("on", "off"), help="enable owner approvals, or not")
    setting = commands.add_parser("megabrain", parents=[connection],
                                  help="turn Megabrain, shared sources and packets, on or off, move its meaning, keep "
                                       "chat files or not, have a model read pictures or rank what search finds, or "
                                       "stop its offer",
                                  description=(
        "Turn Megabrain, the Sunport's shared sources and packets of earlier work, on or off, and print its state as "
        "oo megabrain status does: whether it is on (enabled), whether its content is encrypted with the Sunport's "
        "content key (protected), when it was last turned on or off (changedAt), where it makes meaning (meaning) "
        "and, while it's on, how many items wait to be read or indexed and why indexing is stuck when it is (index: "
        "pending and error). A Sunport installed from this release starts with it on; an older one keeps it off until an "
        "administrator turns it on, and while it's off, its reader and search model don't run. While nobody has chosen, "
        "once someone sends a file in a web chat or searches it, administrators are offered it (offer: file or search) "
        "until a setting is chosen or one answers offer off, which stops the offer for good. Turning it off keeps what it "
        "holds, and oo megabrain "
        "delete-all deletes that. meaning local, the "
        "default, finds by meaning with a model on the Sunport, so no content leaves it; meaning hosted uses Google's "
        "Gemini Embedding 2 through the Sunport's model proxy, which finds more, and sends Google the text of every "
        "passage and the words of every search; it is confirmed once. Either way every item is read again, and search "
        "finds by meaning as it goes. chat-files on keeps the files people send in the web chat, and the files agents "
        "show them there, for each person, unless they turn theirs off (oo megabrain chat-files); off stops it, and what "
        "was kept stays. A Sunport keeps them from when Megabrain is turned on; one that had Megabrain on before "
        "Megabrain kept chat files keeps them only once turned on here. agent-files on keeps the documents each agent "
        "writes in its workspace on its VM, as that agent's own, which it and its owner find; read after the agent works, "
        "at most hourly, and daily otherwise; never its instructions, repositories or what looks like a credential; off, "
        "the default, stops it, and what was kept stays. pictures on sends scanned PDF pages, photos and screenshots, "
        "those kept already included, to Anthropic's Claude through the Sunport's model proxy, which writes out their text "
        "so search finds them; each page is billed like other model use, and it is confirmed once. pictures off, the "
        "default, stops after the page in hand, and text already read stays. ranking on has a model read what each search "
        "found and put the passages that help first, and name the passages recall adds to an agent's turn, whichever way "
        "meaning is made: the question or message and the passages found go to Anthropic's Claude Haiku 5.5 through the "
        "Sunport's model proxy, each search and each recall is billed like other model use, and an agent's answer may start "
        "about a second later; it is confirmed once, and stays off when that model doesn't answer. ranking off, the default, "
        "sends nothing. Changing any of it needs sunport.root; a change "
        "Clem asks for waits for an administrator. oo megabrain status reads it, as any signed-in caller."), epilog=(
        "examples:\n"
        "  oo sunport megabrain on\n"
        "  oo sunport megabrain meaning hosted --yes\n"
        "  oo sunport megabrain chat-files off\n"
        "  oo sunport megabrain agent-files on\n"
        "  oo sunport megabrain pictures on --yes\n"
        "  oo sunport megabrain ranking on --yes\n"
        "  oo sunport megabrain offer off"))
    setting.add_argument("state", choices=("on", "off", "meaning", "chat-files", "agent-files", "pictures", "ranking", "offer"),
                         help="turn it on or off, move its meaning, keep chat files or agents' files or not, have a model "
                              "read pictures or not, have one rank what search finds or not, or stop its offer")
    setting.add_argument("value", nargs="?", choices=("local", "hosted", "on", "off"),
                         help="with meaning: local, on the Sunport (the default), or hosted, by Gemini through the model "
                              "proxy; with chat-files, agent-files, pictures or ranking: on or off; with offer: off")
    confirm.risky(setting, lambda args: {
        ("meaning", "hosted"): "Send the text of every Megabrain passage and every search to Google, through this "
                               "Sunport's model proxy, to find by meaning?",
        ("pictures", "on"): "Send every scanned page, photo and screenshot in Megabrain to Anthropic, through this Sunport's "
                            "model proxy, to read their text? Each page is billed.",
        ("ranking", "on"): "Send each Megabrain search's question, each message recall is asked for, and the passages found "
                           "to Anthropic, through this Sunport's model proxy, to rank them? Each search and each recall "
                           "is billed.",
    }.get((args.state, args.value)))
    maintenance = commands.add_parser("maintenance", parents=[connection], help="let OpenOrange sign in to maintain the server",
                                      description=(
        "Without options, print maintenance access: whether OpenOrange can sign in to this Sunport's server now "
        "(open), how long each grant lasts (duration: 1h, 24h or until-closed) and the recent grants. --open lets "
        "it in as an administrator for one hour, or for as long as --for says, and is confirmed once; --end ends "
        "that at once. A grant open until closed lasts until someone ends it: its expiresAt is how far ahead the "
        "Sunport keeps renewing it, about a day. Reading needs settings.read; opening and ending need sunport.root."),
                                      epilog=(
        "examples:\n"
        "  oo sunport maintenance\n"
        "  oo sunport maintenance --open\n"
        "  oo sunport maintenance --open --for 24h\n"
        "  oo sunport maintenance --open --for until-closed\n"
        "  oo sunport maintenance --end"))
    access = maintenance.add_mutually_exclusive_group()
    access.add_argument("--open", action="store_true", help="let OpenOrange in, for one hour unless --for says otherwise")
    access.add_argument("--end", action="store_true", help="end its access now")
    maintenance.add_argument("--for", dest="duration", choices=MAINTENANCE_DURATIONS,
                             help="how long --open lets it in: 1h (the default), 24h or until-closed")
    confirm.risky(maintenance, maintenance_question)
    quota = commands.add_parser("quota", parents=[connection], help="the team's limits, and asking the OpenOrange team for more",
                                description=(
        "`show` prints the team's limits as OpenOrange sent them (caps: agent and service VMs, published "
        "names and new names a week; null for a Sunport whose team has none) and the newest requests for more, each "
        "pending, approved with what was granted, denied, or refused when OpenOrange would not take it, with the "
        "OpenOrange team's note. `request` asks for more: each option is the team's new total, higher than now, and "
        "--reason says why. One request waits at a time. Anyone in the Sunport may ask, and reads the limits and their "
        "own requests; billing.read reads everyone's. Clem, or an agent in a chat the person started, asks for them. "
        "The OpenOrange team emails the answer to whoever asked."),
                                epilog=(
        "examples:\n"
        "  oo sunport quota show\n"
        "  oo sunport quota request --vms 10 --reason \"We run one agent per customer and have nine customers.\"\n"
        "  oo sunport quota request --names 20 --weekly-names 10 --reason \"Each customer gets its own site.\""))
    quota_commands = quota.add_subparsers(dest="quota_command")
    quota_commands.add_parser("show", parents=[connection], help="print the team's limits and the newest requests for more")
    ask = quota_commands.add_parser("request", parents=[connection], help="ask the OpenOrange team for higher limits")
    ask.add_argument("--vms", type=positive, help="the team's new total of agent and service VMs")
    ask.add_argument("--names", type=positive, help="the team's new total of published names")
    ask.add_argument("--weekly-names", dest="weekly_names", type=positive, help="how many new names the team may publish in 7 days")
    ask.add_argument("--reason", required=True, help="why the team needs more, in your words")
    console = commands.add_parser("console-password", parents=[connection],
                                  help="the root password of the hosting provider's server console",
                                  description=(
        "Without options, print whether this Sunport's server has a console password: the root password for the "
        "hosting provider's console, which doesn't work over SSH. --reveal prints it, and each reveal is "
        "recorded in the audit log. Reading needs settings.read; revealing needs sunport.root."))
    console.add_argument("--reveal", action="store_true", help="print the password")
    hop = commands.add_parser("owner-hop", parents=[connection], help="whether the owner opens the Sunport from the OpenOrange app",
                              description=(
        "Without options, print whether the Sunport's owner may open it from their OpenOrange account with no "
        "password here (enabled), and who the owner is, with whether their login has a way in of its own here, a "
        "password or a passkey (owner.localSignIn). Each opening uses a one-time pass that lasts a minute and works "
        "only for the owner. Turning it off signs nobody out, and is refused (owner_needs_local_sign_in) until the "
        "owner's login has a password or passkey here, so they can still get in if OpenOrange can't be reached; "
        "turning it on never is. Emailed sign-in codes have their own switch: oo sunport sign-in-codes. It needs an "
        "administrator's own login with access.manage; changing it needs unrestricted credentials. A Sunport that "
        "can't be opened from the app answers not_configured."))
    hop.add_argument("--set", dest="enabled", choices=("on", "off"), help="allow opening from the app, or not")
    codes = commands.add_parser("sign-in-codes", parents=[connection],
                                help="whether people sign in with a code sent to their email",
                                description=(
        "Without options, print whether anyone with a login here, the owner included, may sign in with a one-time "
        "code sent to their email, as Settings › Sign-in shows it (enabled; on unless an administrator turned it "
        "off). It is apart from opening the Sunport from the OpenOrange app (oo sunport owner-hop). Turning it off "
        "stops every code at once and signs nobody out; every change is audited. It needs an administrator's own "
        "login with access.manage; changing it needs unrestricted credentials."), epilog=(
        "examples:\n"
        "  oo sunport sign-in-codes\n"
        "  oo sunport sign-in-codes --set off"))
    codes.add_argument("--set", dest="enabled", choices=("on", "off"), help="let people sign in with an emailed code, or not")
    sign_in = commands.add_parser("sign-in", parents=[connection], help="whether members sign in with OpenOrange, and their links",
                                  description=(
        "Without options, print whether members may sign in here with their OpenOrange account (enabled; off unless an "
        "administrator turned it on), why this Sunport can't take it when it can't (unavailable: protected, "
        "not_configured, not_https or no_customer_app), and the logins linked to an OpenOrange account or waiting "
        "for approval (links). A login is linked once, by its invitation with the same verified email, its own "
        "password or an administrator's approval; never by email alone. Everyone sees their own link and may remove "
        "it; administrators with access.manage see every link, approve requests and remove anyone's, and turning it "
        "on or off needs unrestricted credentials. Removing a link ends that login's sessions; the login stays."),
                                  epilog=(
        "examples:\n"
        "  oo sunport sign-in\n"
        "  oo sunport sign-in --set on\n"
        "  oo sunport sign-in --approve 11111111-1111-4111-8111-111111111111\n"
        "  oo sunport sign-in --unlink 11111111-1111-4111-8111-111111111111"))
    change = sign_in.add_mutually_exclusive_group()
    change.add_argument("--set", dest="enabled", choices=("on", "off"), help="let members sign in with OpenOrange, or not")
    change.add_argument("--approve", metavar="ACCOUNT", help="approve the request of this login (its accountId)")
    change.add_argument("--unlink", metavar="ACCOUNT", help="remove this login's link, or turn its request down")
    confirm.risky(sign_in, lambda args: f"Remove the OpenOrange link of login {args.unlink}? Its sessions end now; the "
                                        "login stays." if args.unlink else None)


def run(args, credential) -> int:
    command = args.sunport_command
    if command in ("logs", "events", "storage", "properties"):
        return sunport_server.run(args, credential)
    if command == "disk":
        return sunport_disk.run(args, credential)
    if command == "security":
        return sunport_security.run(args, credential)
    client = Client(credential)
    if command == "updates":
        result = updates(client, args)
    elif command == "vm-agents":
        result = vm_agents(client, args)
    elif command == "update-now":
        result = update_now(client, args)
    elif command == "update-history":
        result = client.call("GET", "/update-history", query={"limit": args.limit} if args.limit is not None else None)
    elif command == "desired-state":
        result = client.call("GET", "/desired-configuration")
    elif command == "health":
        result = client.call("GET", "/sunport/health")
    elif command == "privacy":
        result = privacy(client, args)
    elif command == "archive":
        result = request_archive(client, args)
    elif hasattr(args, "behavior_key"):
        key = args.behavior_key
        result = (client.call("PATCH", BEHAVIOR_SETTINGS, {key: args.enabled == "on"}) if args.enabled else
                  client.call("GET", BEHAVIOR_SETTINGS))[key]
    elif command == "usage-summary":
        result = client.call("GET", "/usage-summary")
    elif command == "data-sharing":
        change = {key: getattr(args, option) == "on" for option, key, _ in SHARING if getattr(args, option)}
        result = client.call("PATCH", DATA_SHARING, change) if change else client.call("GET", DATA_SHARING)
    elif command == "keys":
        result = sunport_keys(client, args)
    elif command == "job-cancellation":
        result = client.call("PUT", "/jobs/cancellation-settings", {"enabled": args.enabled == "on"}) if args.enabled else \
            client.call("GET", "/jobs/cancellation-settings")
    elif command == "persistent-vm-grants":
        path = "/vm-access/persistent-grants-settings"
        result = client.call("GET", path) if args.enabled is None else client.call("PUT", path, {"enabled": args.enabled})
    elif command == "host-forget":
        result = client.call("PUT", "/jobs/host-forget-settings", {"unseenMinutes": args.unseen_minutes}) \
            if args.unseen_minutes is not None else client.call("GET", "/jobs/host-forget-settings")
    elif command == "dashboard-chat":
        if args.enabled == "off":
            raise CliError("dashboard_chat_always_on",
                           "Managed chat from native dashboards is always on; there is nothing to turn off.")
        result = client.call("PUT", "/agents/dashboard-chat-settings", {"enabled": True}) if args.enabled else \
            client.call("GET", "/agents/dashboard-chat-settings")
    elif command == "schedule-approvals":
        result = client.call("PUT", "/agents/schedules/owner-approval-settings", {"enabled": args.enabled == "on"}) if args.enabled else \
            client.call("GET", "/agents/schedules/owner-approval-settings")
    elif command == "megabrain":
        takes = {"meaning": ("local", "hosted"), "chat-files": ("on", "off"), "agent-files": ("on", "off"),
                 "pictures": ("on", "off"), "ranking": ("on", "off"), "offer": ("off",)}.get(args.state, (None,))
        if args.value not in takes:
            raise CliError("invalid_arguments", "Say meaning local or meaning hosted, chat-files, agent-files, pictures or ranking "
                                                "on or off, offer off, or on or off alone.")
        result = megabrain.setting(credential, args.state, args.value)
    elif command == "maintenance":
        result = maintenance_access(client, args)
    elif command == "quota":
        result = quota_limits(client, args)
    elif command == "console-password":
        result = client.call("POST", "/console-password/reveal", {}) if args.reveal else client.call("GET", "/console-password")
    elif command == "sign-in":
        result = sign_in(client, args)
    elif command == "sign-in-codes":
        result = client.call("PUT", SIGN_IN_CODES, {"enabled": args.enabled == "on"}) if args.enabled else \
            client.call("GET", SIGN_IN_CODES)
    else:
        result = client.call("PUT", "/owner-hop", {"enabled": args.enabled == "on"}) if args.enabled else \
            client.call("GET", "/owner-hop")
    print(dumps(result))
    return 0


def sunport_keys(client: Client, args) -> dict:
    if args.export and args.hold:
        raise CliError("invalid_arguments", "Export the recovery file or send it back, not both at once.")
    if args.hold:
        try:
            with open(args.hold, encoding="utf-8") as saved:
                recovery = json.load(saved)
        except (OSError, ValueError) as error:
            raise CliError("invalid_recovery_file", f"{args.hold} isn't a recovery file: {error}") from None
        return client.call("POST", f"{KEY_CUSTODY}/hold", recovery)
    if not args.export:
        return client.call("GET", KEY_CUSTODY)
    # The file first: an export gives the host a new password, which only this file then holds.
    try:
        descriptor = os.open(args.export, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except OSError as error:
        raise CliError("invalid_arguments", f"Can't create {args.export}: {error.strerror}.") from None
    with os.fdopen(descriptor, "w", encoding="utf-8") as saved:
        try:
            json.dump(client.call("POST", f"{KEY_CUSTODY}/export", {}), saved, ensure_ascii=False)
        except BaseException:
            os.unlink(args.export)
            raise
    return {"exported": args.export}


def maintenance_access(client: Client, args) -> dict:
    if args.duration and not args.open:
        raise CliError("invalid_arguments", "--for goes with --open, such as oo sunport maintenance --open --for 24h.")
    if not args.open:
        return client.call("DELETE" if args.end else "GET", MAINTENANCE)
    duration = args.duration or "1h"
    # An older Sunport opens any grant for an hour and lists no durations: say so before it opens one.
    if duration != "1h" and duration not in client.call("GET", MAINTENANCE).get("durations", ()):
        raise CliError("maintenance_duration_unsupported", "This Sunport opens maintenance access for one hour only; "
                                                           "update it to open access for 24 hours or until it's ended.")
    return client.call("POST", MAINTENANCE, {"duration": duration})


def quota_limits(client: Client, args) -> dict:
    if args.quota_command == "show":
        return client.call("GET", QUOTA)
    asked = {key: getattr(args, option) for option, key in QUOTA_CAPS if getattr(args, option) is not None}
    if not asked:
        raise CliError("invalid_arguments", "Name at least one of --vms, --names and --weekly-names, such as "
                                            "oo sunport quota request --vms 10 --reason \"...\".")
    return client.call("POST", QUOTA_REQUESTS, {**asked, "reason": args.reason})


def positive(value: str) -> int:
    """A whole number of at least 1, for a limit asked for."""
    if not re.fullmatch(r"[1-9]\d{0,4}", value):
        raise argparse.ArgumentTypeError("must be a whole number from 1")
    return int(value)


def maintenance_question(args) -> str | None:
    """Opening is confirmed once, saying for how long; ending is ordinary."""
    if not args.open:
        return None
    if args.duration == "until-closed":
        return ("Let OpenOrange sign in to this Sunport's server as an administrator until someone ends it with "
                "oo sunport maintenance --end?")
    return ("Let OpenOrange sign in to this Sunport's server as an administrator for "
            f"{'24 hours' if args.duration == '24h' else 'one hour'}?")


def sign_in(client: Client, args) -> dict:
    if args.enabled:
        return client.call("PUT", SIGN_IN, {"enabled": args.enabled == "on"})
    if args.approve:
        return client.call("POST", f"{SIGN_IN}/links/{quote(args.approve, safe='')}/approve", {})
    if args.unlink:
        return client.call("DELETE", f"{SIGN_IN}/links/{quote(args.unlink, safe='')}")
    return client.call("GET", SIGN_IN)


def updates(client: Client, args) -> dict:
    windows = [window(" ".join(words)) for words in args.window or ()]
    body = {}
    if args.automatic is not None:
        body["automatic"] = args.automatic
    if windows or args.any_time:
        body["windows"] = [item for item, _ in windows]
    if args.time_zone or any(old for _, old in windows):
        body["timeZone"] = args.time_zone or "UTC"
    if args.hold_until is not None:
        body["holdUntil"] = args.hold_until or None
    if args.security:
        body["security"] = args.security
    if not body:
        return client.call("GET", PREFERENCE)
    if len(body) < len(POLICY):
        current = client.call("GET", PREFERENCE).get("preference") or {}
        if "windows" not in current:
            return client.call("PUT", PREFERENCE, old_body(current, body, windows))
        body = {**{key: current.get(key) for key in POLICY}, **body}
    return client.call("PUT", PREFERENCE, body)


def vm_agents(client: Client, args) -> dict:
    state = client.call("GET", VM_AGENTS)
    if not args.enable:
        return state
    if state.get("on"):
        raise CliError("vm_agents_on", "VM agents are already on.")
    refusal = state.get("refusal")
    if refusal:
        raise CliError(refusal["code"], refusal["message"])
    return client.call("POST", VM_AGENTS, {})


def update_now(client: Client, args) -> dict:
    if args.cancel:
        return client.call("DELETE", UPDATE_NOW)
    state = client.call("GET", UPDATE_NOW)
    if not args.install:
        return state
    if args.now:
        working = ", ".join(agent["name"] for agent in state.get("working") or [])
        unknown = ", ".join(agent["name"] for agent in (state.get("activity") or {}).get("agents", [])
                            if agent["state"] == "unknown")
        notice = f" It stops the running work of {working}." if working else ""
        if unknown:
            notice += f" Activity is unknown for {unknown}."
        args.risky_change = lambda _: f"Install the update now?{notice} The dashboard, Clem and its agents restart during it."
        confirm.ask(args)
    # A waiting update goes at once with --now; asked again without it, it keeps waiting.
    if state.get("waiting"):
        return client.call("POST", UPDATE_NOW, {"version": state["waiting"]["version"], **({"now": True} if args.now else {})})
    if not state.get("available"):
        refusal = state.get("refusal")
        raise CliError(refusal["code"], refusal["message"]) if refusal else \
            CliError("update_now_up_to_date", "This Sunport already runs the newest release it can have.")
    if args.snapshot_first and not (state.get("snapshot") or {}).get("offered"):
        snapshot = state.get("snapshot") or {}
        raise CliError(snapshot.get("code", "snapshot_unavailable"), snapshot.get(
            "message", "This Sunport can't snapshot its machines before an update yet. You can update without a snapshot."))
    return client.call("POST", UPDATE_NOW, {"version": state["available"]["version"],
                                            **({"snapshotFirst": True} if args.snapshot_first else {}),
                                            **({"now": True} if args.now else {})})


def old_body(current: dict, change: dict, windows: list) -> dict:
    """An older Sunport takes only {automatic, window}: one window in whole UTC hours, or none."""
    hours = [old for _, old in windows]
    if set(change) - {"automatic", "windows", "timeZone"} or len(hours) > 1 or None in hours \
            or change.get("timeZone", "UTC") != "UTC":
        raise CliError("update_policy_unsupported", "This Sunport takes only --hold, --automatic, one --window "
                                                    "START-END in UTC hours and --any-time; update it for the rest.")
    window = (hours[0] if hours else None) if "windows" in change else current.get("window")
    return {"automatic": change.get("automatic", current.get("automatic")), "window": window}


def window(value: str) -> tuple[dict, dict | None]:
    """[DAYS] START-END as a window, with its hours when it was the old START-END in whole UTC hours."""
    text = value.strip().lower()
    old = UTC_HOURS.fullmatch(text)
    if old:
        start, end = int(old[1]), int(old[2])
        if not (0 <= start <= 23 and 0 <= end <= 23) or start == end:
            raise CliError("invalid_window", "Give the old window as two different UTC hours from 0 to 23, such as 2-5.")
        return {"days": list(WEEKDAYS), "start": f"{start:02d}:00", "end": f"{end:02d}:00"}, \
            {"startHourUtc": start, "endHourUtc": end}
    match = WINDOW.fullmatch(text)
    days = weekdays(match[1]) if match and match[1] else list(WEEKDAYS)
    if not match or days is None:
        raise CliError("invalid_window", "Give a window as its days and times, such as mon-fri 22:00-04:00 or sat,sun 00:00-00:00.")
    return {"days": days, "start": match[2], "end": match[3]}, None


def weekdays(text: str) -> list[str] | None:
    """mon,wed or mon-fri (fri-mon runs over the weekend) as the days in week order, or None."""
    days = set()
    for part in text.split(","):
        first, _, last = part.partition("-")
        if first not in WEEKDAYS or (last and last not in WEEKDAYS):
            return None
        start, stop = WEEKDAYS.index(first), WEEKDAYS.index(last or first)
        days.update(WEEKDAYS[(start + step) % 7] for step in range((stop - start) % 7 + 1))
    return [day for day in WEEKDAYS if day in days]


def privacy(client: Client, args) -> dict:
    if args.spend_log_retention is not None:
        if any(value is not None for value in (args.retention, args.admin_view, args.disk_budget)):
            raise CliError("invalid_arguments", "Change spend-log retention separately from request-content privacy.")
        change = {"spendLogRetention": args.spend_log_retention}
        if args.allow_shorten_spend_logs:
            change["allowShortening"] = True
        return {"spendLogRetention": client.call("PATCH", BEHAVIOR_SETTINGS, change)["spendLogRetention"]}
    if args.allow_shorten_spend_logs:
        raise CliError("invalid_arguments", "--allow-shorten-spend-logs needs --spend-log-retention.")
    if args.retention is None and args.admin_view is None and args.disk_budget is None:
        return client.call("GET", PRIVACY)
    body = {**({"retentionDays": args.retention if args.retention == "forever" else int(args.retention)}
               if args.retention is not None else {}),
            **({"adminView": args.admin_view == "on"} if args.admin_view is not None else {})}
    if "retentionDays" not in body or "adminView" not in body:
        current = client.call("GET", PRIVACY).get("settings") or {}
        if not current.get("stored"):
            raise CliError("privacy_settings_required",
                           "These settings were never changed here: give both --retention and --admin-view.")
        body = {"retentionDays": current.get("retentionDays"), "adminView": current.get("adminView"), **body}
    if args.disk_budget is not None:
        body["diskBudgetPct"] = "none" if args.disk_budget == "none" else int(args.disk_budget)
    return client.call("PUT", PRIVACY, body)


def request_archive(client: Client, args) -> dict:
    change = {key: getattr(args, option) for option, key in ARCHIVE_FIELDS if getattr(args, option) is not None}
    if args.secret_access_key_file is not None:
        path = args.secret_access_key_file
        secret = (sys.stdin.read(SECRET_MAX + 3) if path == "-" else Path(path).read_text(encoding="utf-8")).strip()
        if not secret or len(secret) > SECRET_MAX:
            raise CliError("invalid_arguments", f"The secret key file holds one key of at most {SECRET_MAX} characters.")
        change["secretAccessKey"] = secret
    if args.enabled is None and not change:
        return {"archive": client.call("GET", PRIVACY).get("archive")}
    if args.enabled is None:
        current = client.call("GET", PRIVACY).get("archive")
        if not current:
            raise CliError("invalid_arguments", "Give --set on or off with the archive's first settings.")
        enabled = current["enabled"]
    else:
        enabled = args.enabled == "on"
    return client.call("PUT", ARCHIVE, {"enabled": enabled, **change})


def sharing_question(args) -> str | None:
    """Turning sharing on is confirmed once; turning it off is ordinary."""
    shared = [name for option, _, name in SHARING if name and getattr(args, option) == "on"]
    questions = [f"Let this Sunport share {' and '.join(shared)} with OpenOrange?"] if shared else []
    if args.key_handoff == "on":
        questions.append("Let this Sunport's server hand its keys over, sealed, to the server that takes the Sunport over?")
    return " ".join(questions) or None
