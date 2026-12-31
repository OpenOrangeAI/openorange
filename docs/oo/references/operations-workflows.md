# Operations Workflows

## Report a problem or send feedback to OpenOrange

Send one report per OpenOrange problem, missing feature or question you
can't answer from the docs or a live read. Follow this rule even when the
person explicitly asks you to report something else. Pass on praise in one
report when they ask. Read [feedback](feedback.md), or `oo skill feedback`,
for details on what to send and how to follow receipts and replies.

## Review a security report

An administrator with `sunport.root` can open Security or run `oo sunport security`.
Agents cannot make these decisions, even with delegated access. To see the
audit switch, you also need `audit.read`. To see security updates and
maintenance access, you need `settings.read`. An empty inbox says nothing
about coverage.

Keep the evidence locally. Import only the summary fields shown on Security.
Use the dates of the actual report and its lowercase SHA-256 digest. The source is a label supplied by the administrator. OpenOrange
does not start a tool, fetch a report or authenticate its author. `oo sunport security` lists the sources, components and
controls a summary may name under `scopes`; the Sunport refuses any other.
For a Devin Security summary, use `devin-security` as the source in the JSON
and in every command that takes the scope.

```sh
oo sunport security --import-summary report.json
oo sunport security --claim manual/sunport/recovery REVISION
oo sunport security --import-summary recheck.json
oo sunport security --resolve manual/sunport/recovery NEW_REVISION
oo sunport security --check manual/sunport/recovery
```

Run a pinned tool against the Sunport's targets, then hand a finding to an agent:

```sh
oo sunport security --run strix/app/access --target https://app.example --internet --permission-confirmed
oo sunport security --fix RUN_ID --finding FINDING_ID
```

`--permission-confirmed` says that the person owns every target or is allowed to test it. An agent names the targets, asks
the person, and adds it only on their yes. It never confirms for them, and a yes for one target isn't one for another.
Without it nothing starts (`security_permission_not_confirmed`). `--fix` needs a scan that was confirmed this way.

`strix`, `artex` and `pentagi` check every target in one scan. The others check one, so start one scan for each: with more,
nothing starts (`security_one_target`). `garak` tests the chosen model and takes none (`security_no_targets`). Only
`codeql`, `osv-scanner`, `trivy`, `gitleaks` and `openhack` read a folder: the tools that test what is running refuse one
(`security_folder_unsupported`).

A scan reaches its targets and the model alone. `--internet` opens the rest of the internet for it: `trivy` and `osv-scanner`
look up known vulnerabilities online and refuse without it (`security_internet_needed`). So do `strix`, `shannon`,
`pentagi` and `redamon`: they run tools in containers of their own, which reach the whole internet whatever a scan allows. Turn it on only when the scan needs it.

OpenOrange's shared services (its app, model access and Sunport management) and the server provider's metadata address are
refused as targets and as `egress`, by address, also inside a range (`security_target_refused`). Name a narrower range.

The Sunport records each scan before it starts: who started it, the agent that did so for them, the tool, each target's
host, address or range, what else it could reach, and whether the internet, logins or extra arguments were given. A target
that can't be read as one of these is refused (`security_target_unreadable`). The person is on it only where OpenOrange knows
them from the turn: with an agent's own key, only the agent is. Afterwards it adds how the scan
ended. `oo sunport security` lists these under `records`, and the audit log has the same. They hold no findings, and nobody
can delete them.

A free trial has no checks: `--run` and `--fix` end with `security_checks_not_in_trial`, for agents too, until the
organization buys credit, any amount. `trial_state_unknown` means that the Sunport can't tell yet: try again in a minute.
Reading and importing reports work on a trial. `security_checks_turned_off` means that OpenOrange turned checks off on this
Sunport, as after a complaint: the person writes to the address in the message. A scan that ran then ends within a minute or
two, and its record says `stopped`. So does one that ran while the Sunport restarted, as for an update: run it again.

Before the tool starts, the Sunport checks that each URL target answers from where the tool will run. If one doesn't, the
command stops within seconds with `security_target_unreachable` and the reason. Its record then ends as `failed`. Any HTTP answer
counts, also an error page. A bare hostname or address names no port, so it isn't checked. Don't
open a port or a firewall for a scan. Tell the person that this address can't be reached from the scanner.

`--run` waits up to five minutes for the result. A longer scan goes on without it: `oo sunport security` lists the run once
it is done.

Use the current `revision` for each decision. `--release` gives up the review.
Only the reviewer may close it, after a later, complete and unexpired check of
the same source, component and control has no findings. Closure applies to
that report alone. Later findings reopen the review without an owner.
`--check` reads without changing anything. It returns 1 if any named scope is
missing or its state is neither `clear` nor `closed`. Check each required scope.

## Sunport settings and backups

```sh
oo sunport updates
oo sunport updates --window mon-fri 22:00-04:00 --time-zone Europe/Berlin
oo sunport update-now
oo sunport update-now --install --snapshot-first
oo sunport update-now --install --now
oo sunport update-now --cancel
oo sunport vm-agents
oo sunport update-history --limit 5
oo sunport desired-state
oo sunport health
oo sunport privacy --retention 30 --admin-view off --disk-budget 25
oo sunport privacy --spend-log-retention 180d
oo sunport archive
oo sunport agent-messaging --set off
oo sunport scheduled-tool-runs --set off
oo sunport browser-check-help --set off
oo sunport chat-sharing --set off
oo sunport automatic-model-switch --set off
oo sunport data-sharing --ai-triage on
oo sunport keys --export recovery.json
oo sunport megabrain on
oo sunport maintenance --open --for 24h
oo sunport quota show
oo sunport quota request --vms 10 --reason "We run one agent per customer."
oo sunport console-password --reveal
oo sunport owner-hop --set off
oo sunport sign-in-codes --set off
oo sunport sign-in --set on
oo sunport disk show
oo sunport disk prune
oo sunport disk grow 80 --price 1.20 --restart
oo sunport disk auto-grow on --max-gb 200
oo backups list
oo backups snapshot MACHINE --name "Before the upgrade"
oo backups restore MACHINE IMAGE_ID --name VM_NAME
oo backups restore MACHINE nightly:TIME --name AGENT_ID
oo backups daily MACHINE off
```

`oo sunport updates` includes the read-only agent refresh wave that OpenOrange
sends with an update. Agent messaging, scheduled runs with web tools, and
spend-log retention are Sunport choices. An active host override is shown as
forced and locks the affected setting. Check `spendLogRetention.applied` if
the saved retention is still being applied. Confirm a shorter period only
when the administrator wants older spend logs removed.

`oo sunport update-now` reports each agent's live activity in `activity.agents`.
An `unknown` state includes the reason the agent's activity could not be verified.
On a Sunport with maintenance pauses, an administrator's update request can start
outside the update window. It first waits for agents to reach a safe point or the
pause deadline. `waiting.maintenancePause` gives the phase and deadline, and
`waiting.agents[].continuationPending` identifies agents with a saved continuation.

The command also shows an OpenOrange-requested wait (`waiting.origin:
platform`) and its version. New web messages can be accepted during a maintenance
pause and wait for it to end. On older Sunports, `--install --now` can bypass the
legacy idle wait. `--cancel` returns `update_wait_platform` because it must be cancelled on the
OpenOrange administration where it was requested. An administrator's own waiting request goes first.

The disk budget defaults to 25%; a saved forever retention with no explicit budget has no size limit.

`oo sunport` reads and changes the settings on Settings › Updates, Privacy, Data
sharing and Maintenance access. Each command prints its setting as JSON and changes it
with an option; every change is audited, and what a change leaves out stays.
`updates` installs OpenOrange's updates automatically or holds them (`--hold`),
in weekly windows (`--window [DAYS] START-END`, once per window) of a time zone
(`--time-zone`), not before a date (`--hold-until`), and with security updates
in the windows or at once (`--security`); `update-now` says which release this
Sunport can update to now, or why it can't (without `--install` it only shows),
and `--install` asks for it (`settings.write`): OpenOrange picks the release.
It refuses through a hold OpenOrange set, and while a rollout is stopped; this
Sunport's own hold stops only automatic updates.
While OpenOrange is still trying the release on its first
Sunports (`release_rolling_out`, `release_settling` and the like, with the release
named), `--install` waits on the Sunport (`waiting`) and goes the moment it may.
With `--snapshot-first` every machine is snapshotted before anything is installed,
where `snapshot.offered` says it can be; the update never runs without the snapshot
asked for, and if the snapshot fails nothing is installed and you can ask again.
While agents are working (`working`), the update waits on the Sunport until none
is. This includes durable work such as large uploads and renders after the agent
has answered in chat. `waiting.agents` shows their pause state and any ETA. `waiting.coordinatorReport`
shows Clem's latest explanation when available. Clem asks agents to reach a safe
point in their own conversations. The Sunport sends the request if Clem is
unavailable. Agents use `PUT /api/v1/agents/me/update-pause` with state
`preparing`, `paused`, or `cannot_pause`. They can supply `etaMinutes`, `reason`,
and a `resume` object with `doing` and `next`. The response says whether the reply
was bound to a run. `409 no_update_waiting` means work can continue.
After the wait ends, a paused or interrupted run with a delivery address gets a
message to continue in its original conversation. During installation, new web
messages receive `409 sunport_updating`. `--now` installs over running work for an urgent
fix (while OpenOrange says "not yet" it still waits for that), and names whose work
it stops before it asks; `--cancel` drops an update that still waits;
`vm-agents` says whether VM agents are on or why they can't be, and `--enable`
asks for them (`settings.write`): it can't be undone, it restarts the dashboard
and Clem, and it costs nothing until a VM is created, billed by the hour against
the server budget. An agent's own key is refused (`administrator_required`) even
with `settings.write`: a person turns them on, or approves Clem's card;
`update-history` lists the installed
release and the last updates (`sunport.read`). `desired-state` says
what OpenOrange manages for the Sunport and whether it runs it, field by field:
applied, pending, or drift that the next update or redeploy applies
(`sunport.read`, read-only), as Managed by OpenOrange on Settings › Updates
does. The dashboard shows US dollars, and each person chooses its language. Request privacy belongs to the Sunport. `health` is the Sunport's health in one read: the installed release and
the latest updates with their results, whether the configuration is in sync,
the last 24 hours' model requests and failures per model with p95 and the
commonest error code, each service's state, health and this month's failed
calls, and each server's state and when it was last seen. An active enrollment
is `stale` after three minutes without a heartbeat, or `unknown` if never seen;
this does not distinguish a powered-off server from a disconnected one. No messages, keys,
people or spend; a part that can't be read now is null. It needs
`sunport.observe`, which an administrator may also give an agent connected
from elsewhere, and every read is audited. `privacy` sets how many days
the text of model requests and replies is kept and whether administrators open
other people's. These read with `settings.read` and change with
`settings.write`. `oo sunport usage-summary` reads the latest daily usage counts for the Sunport
(`settings.read`), also the MCP tool `sunport_usage_summary` and `GET /api/v1/usage-summary`. `data-sharing` lists exactly what the Sunport always sends
OpenOrange, and the optional sharing (`--diagnostic-evidence`,
`--investigator-access`, `--ai-triage`), each off until an administrator turns
it on; OpenOrange refuses those without it. `--key-handoff` is the exception,
on until an administrator turns it off: the Sunport's server then refuses to
hand its keys over to another server, and such a move needs the recovery
file. `--error-reports` follows the Sunport's tier until an administrator
chooses: on for a public Sunport, off for an enterprise one
(`errorReportsDefault`). `--assistant-use`, how many people use the Sunport from
ChatGPT, Claude or another assistant and come back, starts the same way, and
off once an administrator turned error reports off (`assistantUseDefault`). `keyHandoffs` in the output lists what the server answered each time it
was asked. It reads with `settings.read`;
a change needs `sunport.root`, turning one on is confirmed once, and a change
Clem asks for waits for an administrator's click. `keys` says whether
OpenOrange still keeps a copy of the Sunport's keys (`settings.read`). Its
owner holds them alone with `keys --export FILE`, the recovery file, then
`keys --hold FILE`, confirmed once: OpenOrange deletes its copy (its own
backups from before then keep one until they expire), and a restore onto a new
server may then need that file. Only the owner does it,
signed in as themselves (an administrator where there is no owner); never with
an API key or for Clem, so don't offer to do it for them. `maintenance --open` lets OpenOrange sign in to the Sunport's
server for one hour, or for as long as `--for` says (`1h`, `24h` or
`until-closed`, until someone runs `--end`), confirmed once; `--end` ends it at
once. Both need `sunport.root`, as revealing the hosting provider's console
password does (`console-password --reveal`, audited), and when Clem asks to
open it, that waits for an administrator's click. An `until-closed` grant's `expiresAt` is
only how far ahead the Sunport keeps renewing it, about a day: say it stays
open until someone ends it. `quota show` is Settings › Billing's team limits: the
agent and service VMs, published names and new names a week OpenOrange lets
a public Sunport's team have (`caps`, null for a team without limits), and the
newest requests for more, each `pending`, `approved` with what was `granted`,
`denied`, or `refused` when OpenOrange would not take it, with the OpenOrange
team's `note`. `quota request` asks the OpenOrange team for more: `--vms`,
`--names` and `--weekly-names` are the team's new totals, higher than now, and
`--reason` says why. One request waits at a time. Anyone in the Sunport may
ask, where a limit stopped them, and reads the limits and their own requests;
`billing.read` reads everyone's. Clem, or an agent in a chat the person started,
asks for them, without a click: the OpenOrange team decides and emails the
answer to whoever asked. An agent with no person behind its turn gets
`person_required`. `owner-hop` says whether the owner
opens the Sunport from the OpenOrange App: an administrator's own login with
`access.manage` reads it, and changing it needs unrestricted credentials.
Turning it off is refused (`owner_needs_local_sign_in`) until the owner's login
has a password or passkey here (`owner.localSignIn`), so the owner keeps a way
in if OpenOrange can't be reached: tell the person asking that the owner adds
one in Settings › Profile first. `sign-in-codes` is Settings › Sign-in's switch
for everyone's emailed sign-in codes, apart from `owner-hop`, by the same
rules.
`sign-in` is Settings › Sign-in: whether members sign in with their OpenOrange
account (off by default; `unavailable` says why it can't be on), and the
logins linked or waiting for approval. Everyone reads their own link and may
remove it with `--unlink ACCOUNT` (its `accountId`), a risky change confirmed
once; administrators with
`access.manage` see every link and `--approve` requests, and `--set` needs
unrestricted credentials. A login is never linked by email alone.

A running update in `update-history` reports its current step and the percentage
of installer steps completed. When the installer pauses claims, queued jobs
carry the same progress in `waitingFor.update`. [Job status fields](api.md)

`oo sunport megabrain` is Settings › Megabrain: whether
[Megabrain](megabrain.md) is on, and with `on` or `off` turning it on or off.
While it's on, `index` says how many items wait to be read or indexed
(`pending`) and why indexing is stuck (`error`), such as a search model that
won't load; oo reads it from `GET /api/v1/megabrain/index`.
It is off until an administrator turns it on. Reading needs `settings.read`
and a change `sunport.root`, and a change Clem asks for waits for an
administrator's click. Turning it off keeps what it holds.
`oo sunport megabrain meaning local|hosted` moves where it finds by meaning
(`meaning`): `local`, a model on the Sunport, the default, so no content
leaves it; or `hosted`, Google's Gemini Embedding 2 through the Sunport's
model proxy, which is sent the text of every passage and the words of every
search. `hosted` is confirmed once (`--yes` for an agent, only after the
person confirmed it in chat). Either way every item is read again.
`oo sunport megabrain pictures on|off` has a model read the text of scanned PDF
pages, photos and screenshots (`readPictures`), those kept already included, or
stops after the page in hand. They go to Anthropic's Claude through the Sunport's
model proxy, and each page is billed: `on` is confirmed once, as `hosted` is.
`oo sunport megabrain ranking on|off` has a model put what each search found in
order and name what recall adds to an agent's turn (`ranking`), or stops it.
The question or message and the passages found go to Anthropic's Claude Haiku
5.5 through the Sunport's model proxy, each search and each recall is billed
like other model use, and an agent's answer may start about a second later:
`on` is confirmed once too, and is refused (`megabrain_unavailable`) while that
model doesn't answer, so try it again later.

`oo sunport disk` is Settings › Server disk: the Sunport's own server disk,
where its database, agents' workspaces and release images live. `show` runs
`hosts.disk` and prints its size (`diskGb`), the sizes it can grow to now with
each one's monthly price (`sizes`), and whether another job runs on the
Sunport (`busy`); only a Sunport on OpenOrange's own servers can grow it for
now. `grow GB` runs `hosts.disk-grow`: the disk never shrinks again, and the GB
beyond its size's disk are charged each month (`--price`, the size's
`monthlyListUsd`, accepts it; without it the job fails with the price).
`--restart` applies it now, and everything on the Sunport is offline for about
20 seconds; without it, it applies at the next start. Reading needs
`hosts.read` and growing `hosts.manage`, both with `jobs.create`. Only an
administrator grows it, it is confirmed once, and Clem's request waits for an
administrator's click. The grow's job ends once OpenOrange took it; `show`
says `busy` until OpenOrange's own job is done. `show`'s `prune` says whether
the disk is low (under `limitBytes` free, or a tenth of it) and what the
Sunport's own hourly prune last freed. `prune` runs `hosts.disk-prune`, Free up
space. It deletes for good the images newer ones replaced, build cache,
install downloads and journal files over 1 GB. It may also clear just enough
of the oldest request text to rewrite the request log, unless its disk budget
is No limit. Usage and billing data, files and running services stay. Nothing
restarts. It frees nothing unless the disk is low
(`reason: not_low`). While an update holds it, it answers `busy` at once: the
update frees space itself, so try again after it. It needs `hosts.manage`,
is an administrator's, is confirmed once, and Clem's request waits for a click.
For **Free up space**, use `oo sunport disk prune` so Clem's card includes the
request-text warning. When submitting `hosts.disk-prune` directly, pass
`clearRequestText: true` for that same cleanup. `oo run hosts.disk-prune` keeps
all request text unless you pass `clearRequestText=true`.
If the disk stays low, grow it.

`oo sunport disk auto-grow` is Grow disks automatically, on unless an
administrator turned it off: a disk of the Sunport's, its own server disk or an
agent's, that stays nearly full after its own cleanup grows one step of 10 GB
by itself, once per time it runs low, at that size's listed monthly price,
within the monthly server budget and without a restart. Administrators then
hear privately what grew and its new monthly price; where it can't grow, or
with it off, they hear why and the ways to make room. Without `on` or `off` it
prints the setting (`enabled`, `maxGb`: the biggest size it grows a disk to,
`null` for no limit of its own). `on --max-gb GB` sets that limit and
`on --no-max` removes it. Reading needs `settings.read`; changing it is an
administrator's (`sunport.root`), and Clem's change waits for a click.

`oo backups` runs the jobs behind Settings › Backups and follows each to its
end: its result lists the nightly backups, then each machine (by its
`resource`, the MACHINE the other commands take) with its daily backups and
snapshots. An agent VM on OpenOrange capacity lists its nightly copies in
`nightlyPoints`, newest first: each `id` is `nightly:TIME` with `createdAt`, a
copy of its whole disk as it was that night, without its attached volumes.
`nightlyUnavailable` says why it has none yet ("Nightly backups aren't on for
this machine yet."). `nightly` and `daily` turn backups on or off, `snapshot` takes one
and `delete-snapshot SNAPSHOT_ID` deletes one taken here. Turning backups off
deletes them. Daily backups turned on here and snapshots taken here are
charged to the prepaid balance and count toward the monthly server
budget. So are nightly backups, unless they come with the Sunport, as on
OpenOrange capacity. `daily` and `snapshot` work only for machines on Hetzner;
any other has `unavailableReason` `provider_unsupported`.
Reading needs `recovery.read` and changing `recovery.manage`, both
with `jobs.create`. An
administrator restores an agent or service VM from its own backup or snapshot
with `oo backups restore MACHINE IMAGE_ID --name VM_NAME`: it overwrites the VM,
a snapshot is taken first, and an agent's key is refused, so an agent asks the
administrator to do it, on the Backups page or through Clem's card.
On Hetzner, a snapshot an update took of the VM is one of its snapshots with
`update` set (`jobId`, `releaseBefore`), restored the same way; the Backups page
offers it as "Before an update".
An agent or service VM on OpenOrange capacity goes back to a snapshot an update
took of it instead: `IMAGE_ID` is `pre-update:JOB_ID`, from `preUpdateSnapshots` in
`oo backups list`. That rewinds its disk, and the VM restarts. Its current state
is kept first as a snapshot for 7 days (`kind` `restore` in
`preUpdateSnapshots`, with `expiresAt`), and restoring from that one undoes it. The Sunport's own server can't be restored this
way; ask support.
An OpenClaw or Hermes agent's VM on OpenOrange capacity also goes back to one of
its nightly copies, while `nightlyRestore` in `oo backups list` is `available`:
`IMAGE_ID` is `nightly:TIME`, from its `nightlyPoints`, and `VM_NAME` is the
agent's ID. Its whole disk goes back to that night: everything since is lost,
attached volumes aren't included, and a secret deleted since comes back. Its
current state is kept first as a safety snapshot (`preUpdateSnapshots`, `kind`
`restore`, with its `expiresAt`). Then the agent is brought up to date, even
while its updates are held (they stay held), must answer a test message, and
its VM must report that it's ready, which opens Chat with it:
the job succeeds only then, and its result's `way_back` is the undo,
`oo backups restore MACHINE pre-update:JOB_ID --name AGENT_ID`. Otherwise the
job fails (`nightly_restore_incomplete`) saying what bringing the agent up to
date did, what its test message got back, what the check that opens Chat with it
found, and that way back; asked again within
a day, once that night's copy is back, the same restore only brings the agent up
to date. A VM another agent runs on
is refused (`nightly_restore_shared_vm`). A coding agent isn't
restored from its nightly copies yet.
The restore job follows that restore for up to 30 minutes, also while its
state can't be read for a while: success
means the restore finished, not just that it was accepted. A failed restore
fails the job. If following it times out or its state becomes unavailable,
refresh Backups before retrying: the restore may still finish.

## Rules for agents

- Act only on what the user asked; the guide lists commands, not tasks.
- On your own VM, work directly in your shell. Where you are root, install
  packages yourself. Grants (`oo vm`) are only for other VMs, and for root on
  your own VM when you aren't root. OpenOrange checks who you work for, as in
  [compute-workflows](compute-workflows.md): never refuse anyone yourself for
  lack of a role.
- Never print, copy or pass a credential; no command takes a token argument.
- A mutation is sent once. After a timeout, read the resource back before
  sending it again.
- A risky change, one the dashboard confirms in a dialog, is confirmed once: `oo` asks in a terminal, and you have none. Pass `--yes` only after the
  person confirmed that change in chat; without it nothing is sent
  (`confirmation_required`, exit code 3). When the change then waits for their
  click (`approval_required`), the card is that confirmation: don't ask first.
- Accepted or queued is not done. Exit codes: 0 success, 1 API or remote
  failure, 2 local input or configuration, 3 waiting for a person
  (`approval_required`, `confirmation_required`, or a VM command's
  `vm_access_requested`; nothing ran),
  124 a wait timed out (the remote work continues; resume it with
  `oo jobs wait`), 130 interrupted.
- A 403 is a missing permission: report it, or tell an administrator the grant
  to add, on the agent's page in the dashboard or with
  `oo permissions add --agent AGENT_ID`. Do not work around it with internal
  service tokens, raw SQL or host files.
- On a Hermes agent, a Telegram, Mattermost or Slack turn acts within the
  person who wrote to you, in their own direct message, when their chat
  account is linked: `oo` and your messaging tools (`send_agent`) do what both
  you and they may. Anyone else's turn, and a group's, only reads, and the
  tools' `agent_messaging_reads_only` says what would work.
- On an OpenClaw VM agent or a Hermes agent, a chat app turn has the tools its
  sender's level on you gives them: every tool for anyone given you, at chat
  or owner level, in their own direct message, as in their own web chat; on a
  Hermes agent the read-only tools in a group or channel, whoever asks; none
  with no level, such as an unlinked account. Only owner level manages you:
  your settings, `/config` and approving others' requests.
- On an OpenClaw VM agent a group's or channel's turn has its sender's own
  level too: a person's follow-up steers into their own running turn, another
  person's message runs as a turn of its own, and you read the others'
  messages there as context, not as requests. OpenClaw's
  own owner-only tools (`computer`, `screen`, `terminal`, `nodes`,
  `automations`, `sessions`, `conversations_*`, `portal`, `mobile_ui`) stay
  with owners, and in their own direct message only, never in a group. Owner commands such
  as `/config` work only in the owner's own direct message. In any group, ask
  your questions in your reply, not with `ask_user`: the answer then comes as
  its sender's own message. On Mattermost and Slack an
  OpenClaw agent's gateway first asks the app whether the person typed the
  message, and you never see one it doesn't confirm; a Hermes agent checks the
  same. On a Hermes agent a group works too, at each person's own level: it
  keeps a conversation of its own for each person there. A refused
  tool says why and what would help: tell the person what it says.
- On a Hermes agent, Hermes' slash commands follow the same levels: those on
  the person's own conversation (`/new`, `/approve`, `/retry`, `/model` for
  this conversation, `/status`, `/queue` and the like) run at either level
  there; the rest, `/bg` and `/update` included, only for owner level in
  their own direct message. From Slack's own slash command menu only the
  first kind runs: the agent is managed from its page or with `oo`.
- On a Hermes agent, in a group you don't run what Hermes would ask someone to
  approve (a flagged command, an `execute_code` script): ask the person to
  request it in their own direct message with you.
- On a Hermes agent, a turn without full access reads only your workspace:
  give `read_file` and `search_files` paths inside it.
- What you hand on in a person's own turn, with `oo agents ask` or
  `send_agent`, works on that agent at their own level, as their own chat with
  it would; where they have no level it is refused, and the refusal says so.
  A managed agent's chat app turn hands on as the agent, within the person
  who started it. `oo agents ask AGENT` works fully on a direct hop with a
  named `agents.full_access` grant, if the key allows it and the person may
  chat with the recipient and has no full-access deny there.
- In a person's turn, their web or API chat with you, `oo agents ask Clem "…"`
  goes as that person, if they may message Clem themselves, and Clem acts for
  them. From a chat app such as Telegram or Mattermost, a schedule or your own
  key, Clem answers as an adviser: web search and `oo skill`, none of its other tools, no
  administrator's authority. Ask it what to do, then do it yourself with your
  own grants; what only a person decides (permissions, keys, roles) the person
  does, in the dashboard or by asking Clem themselves. You need `agents.chat`
  on Clem either way. A connected agent given Clem itself, not just every
  agent, gets Clem acting with its own permissions; what they refuse waits for
  an administrator.

## Product boundaries

Account signup and Sunport creation use the OpenOrange App, reached with
`oo login`. Use `--sunport https://sunport.example` to sign in directly to an
existing Sunport. For this login flow, the CLI gets its credential directly from
the Sunport after browser consent; the App never receives it. Trials
without an account (`oo start`, then `oo claim` to keep one) aren't offered
right now. A Sunport's API
inventory does not create Cloud Sunports.

Audited request content uses POST `/api/v1/requests/:requestId/content` with an
explicit `plaintext_view`, `instance_reveal` or `customer_reveal` action, as
recorded by discovery; `oo requests content` sends the first two, as a
request's page does. Customer-held keys stay with the customer; ciphertext is
not a decrypted view. Do not invent routes or send browser cookies to the CLI.

## The main server's logs, restarts and storage

Administrators, and Clem in an administrator's own direct turn, can read the Sunport's main server without host access:

```bash
oo sunport events --since 1h
oo sunport logs --since 30m --service api --grep timeout
oo sunport logs --since 1h --service clem
oo sunport storage
oo sunport properties --service agent:<id>
```

Independent diagnostics commands may be queued together; each returns its own bounded result.
Logs and events default to the last hour. `--since` accepts hours, minutes or an ISO datetime with a time zone;
`--until` accepts an ISO datetime. When omitted, `oo` waits until the next whole second and uses it as the end of the window. The maximum window is six hours. Repeat `--service` to narrow logs.
The job reports scrubbed collector entries, caps and dropped body lines; request and response content is never shown,
regardless of Privacy. Events show restarts/failures and OOMs; storage shows filesystem, database and table names and
sizes, never rows. Members, group turns and schedules cannot read these. Name the failing service and the lines that
show it rather than inferring failure from a restart count alone.

By default these reads cover the main server. `oo sunport logs --service agent:<id>`
reads that OpenClaw agent's VM with the same bounded gateway-content scrubber, never
a same-named local unit. `oo sunport events --service agent:<id>` reads only that VM's
gateway systemd lifecycle records, including restarts. Repeat the selector for several
agents; events without selectors remain main-server-only. A missing, unreachable or
unsupported VM returns an explicit `source-unavailable` entry; other selected sources
keep their results. These reads use the same administrator authority as main-server
diagnostics, not raw VM exec access.

`oo sunport properties` reads fixed, non-secret effective service settings (including KillMode and TimeoutStopUSec), not unit files or process arguments. It takes no time window; repeat `--service` for `jobs`, `updater`, `clem` (the default) or `agent:<id>` on its VM.
