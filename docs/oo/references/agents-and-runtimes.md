# Agents, runtimes, and placement

An **agent** is the assistant the user works with. Its **template** supplies
instructions; its **runtime** executes turns and tools; its **placement** is the
container or host environment where that execution runs. Changing one does not
automatically change the others.

Use the Sunport's current API catalog for supported templates, runtimes and
placement choices. Availability of channels, models and lifecycle operations
can differ by agent. Inspect the selected agent's reported capabilities rather
than assuming that every agent supports the same operations.

## Who is in the Sunport

`oo agents directory` lists every agent, wherever it runs: on a VM this
Sunport manages (`vm`), connected from elsewhere (`connected`), and Clem,
the Sunport's AI admin (`clem`), each with its name, runtime, owner,
status and purpose. A connected agent goes by the name it gave itself when it
connected. The directory says who is here and whether they are online; it is not
a list of agents you may ask (`oo agents list`), and it shows nothing they hold.

## An agent's own VM

A managed agent runs on a VM of its own; `oo me` names it under `runsOn`. There
the agent works directly in its own shell, as its own user, in its workspace
and home: no grant and no `oo vm` are needed. On a VM OpenOrange made for it,
that user is root (`oo me` says `"root": true` under `runsOn`), and the agent
installs system packages itself. OpenOrange checks who it works for, as in
[compute-workflows](compute-workflows.md), so it never refuses anyone itself
for lack of a role. Elsewhere that user has no sudo. VM grants
(`oo vm request`) are only for other VMs, and for root on its own VM when it
isn't root there, which its owner or an administrator decides. An agent that runs in a container on the Sunport has
no VM of its own.

Its `AGENTS.md`, `IDENTITY.md` and `SOUL.md` each hold one block between
`<!-- BEGIN OPENORANGE BLOCK ... -->` and `<!-- END OPENORANGE BLOCK -->`:
OpenOrange writes it again when it updates the agent, so a change made inside
does not last, and leaves everything outside it as the agent wrote it. The
saved instructions are SOUL.md's block and change only by saving them
(`oo agents instructions`; see An agent's own VM in the guide).

## Managed coding runtimes

On a Sunport that offers the managed ACP runtimes, use `oo agents create
AGENT --runtime RUNTIME --wait` with `github-copilot-cli`, `kimi-code`,
`qwen-code`, `goose`, `kilo`, `mistral-vibe`, `grok-build` or
`antigravity`. OpenOrange installs the selected CLI on its VM and supplies
the agent's configured Sunport model. Run `oo agents create --help` for the
display names and runtime IDs.

Codex, Claude Agent, Gemini CLI, OpenCode and Pi use the managed harness runner
on their own VMs. A new agent's tools run as root, in `/root` and
`/root/workspace`; an older agent moves there from `oo-harness` at its next update. One persistent HOME and
workspace is shared by all the agent's conversations, without per-chat
namespaces. Native sessions stay separate, but working files, `AGENTS.md`, skills
and locally stored history are not private between users. Different chats run at
the same time; a chat waits only for its own previous turn. Each turn receives
that task's API and model authority. Updates retain
legacy homes and native stores, merge missing working files without overwrites,
and record conflicts in `~/.openorange/workspace-migration.json`. Pi creation uses `runtime=pi` with `environment=vm`, on the
`pi-harness` transport; it does not restore retired shared-host Pi containers.
These runtimes support one primary model and full-access native tasks, not
managed channels or secondary model roles. An updated Claude Agent on its dedicated VM with one shared workspace also takes `oo agents ask AGENT --mode read_only`: it can list and read workspace files, not run commands, read host logs or change anything. For a failed runtime switch, add `--switch-job JOB_ID` to include its structured outcome if your key may read that exact job. Updates wait for active tasks,
including tasks awaiting answers, before activating. For task questions, see
[Chat Workflows](chat-workflows.md); for holding updates, see
[Agent Workflows](agent-workflows.md).

## Reading agent state

- **Registered** means inventory knows the agent. It does not prove a transport
  is reachable or that a model turn succeeds.
- **Desired configuration** records intent. **Observed configuration** records
  a read of the runtime at a particular time; check its timestamp and status.
- **Session state** may include a selected model or override different from the
  configured default. Updating a default need not replace active sessions.
- **Workspace** holds instructions and task files. It is not automatically a
  user-accessible download location or a shared store for all users' memories.

Creation can complete in stages. A failure may leave saved configuration and
resources; an allocated ID alone is not evidence of saved continuation state.
Continuation is not automatic rollback. Preserve the returned facts and
continue the recorded request (`oo agents create AGENT_ID` with its ID alone),
rather than recreate or delete resources blindly.

`oo agents health AGENT_ID` asks the agent's host to check its runtime's
gateway now. It tests that one layer: a passing check is not a successful
conversation, and a failing one names the layer to look at.

Neither a failed health check nor a stale observation authorizes a restart,
upgrade, migration, or cleanup on its own.

## Rotate a managed runtime model key

`oo agents rotate-model-key AGENT_ID --json` replaces a managed VM agent's
runtime model key with the models the agent may call and the current key's
budget, rate limits, metadata and spend. The old managed keys stay valid until
the runtime activates the replacement. The reset time is calculated from the
saved budget duration. The receipt reports `budget_reset_at_status: recalculated`.
Administrators and Clem can run the job with `agents.update` and `jobs.create`
on the agent. The receipt contains no key value. The job refuses held agents
and harnesses with an unrelated staged update. If a busy harness reports
`runtime_pending`, retry after its current turns finish. After a delivery or
revocation error, resolve the reported code and retry the rotation to finish
with the same persisted replacement.
This is the `agents.model-key-rotate` job, also reachable with `oo run`.

OpenClaw keeps its memory index when only the model key changes. A rebuild
for changed search settings gets a deadline of 90 seconds to 15 minutes,
depending on its size. A failure reports `memory_index_timeout` or
`memory_index_failed`, starts the gateway if indexing stopped it, and leaves
the rebuild for the next refresh.

## zram swap on an adopted agent's VM

`oo agents zram-swap AGENT_ID --json` gives the agent's VM zram swap with the
role every VM whose runtime the Sunport manages gets, and nothing else: no play
of its runtime and no gateway restart. It is for an adopted runtime the Sunport
doesn't manage, whose play never runs. A swap file stays below zram; a server
whose own swap is a disk partition, or whose kernel has no zram, is left as it
is, and the result says why. An owner's own server is refused. Only
administrators and Clem may, with `agents.update` and `jobs.create` on the
agent. This is the `agents.zram-swap` job, also reachable with `oo run`.

## Schedules

A reminder or a scheduled task lives in the agent's own scheduler: OpenClaw's
cron, behind its `automations` tool. `oo agents schedules`, and in chat the
agent's own `schedules` tool, make, list and
cancel them through OpenOrange, which reaches the agent's gateway as itself
and checks the asker's permissions first: anyone who may chat with the agent
for their own, owner level on it for all of them; a call that names no person
is refused. OpenOrange records who made
each job and where it posts; the job itself stays in the runtime. A job the
agent made outside Schedules shows to owner level, with no maker. The job is an
agent turn with no tools that writes the message. In a chat app, the agent's
owner may also have it make a job with `automations` itself, in their direct
message with the agent, on OpenClaw 2026.12.12 or later: that job runs the
agent's tools and commands, which only the owner may give. Anyone else, and the
owner in a group or channel, gets a reminder through `schedules`. Hermes isn't supported yet:
its job API runs a job with the agent's own tools, more than a person who only
chats with it has.

On managed OpenClaw VMs with the durable-work tool available, use
`/usr/local/libexec/openorange-agent-process durable start -- PROGRAM` for
work that must survive a gateway restart. Keep the job ID and use the same
conversation to stop it. On a Linux gateway with systemd 250 or later and a
reachable user manager, stock OpenClaw supports `exec` with
`background: true`, `durable: true`, and the `process` tool in ordinary
turns. Shell detachment with `nohup`, `setsid`, or `&` leaves the process
under OpenClaw's lifecycle.

Managed gateways disable script jobs by default. Where a gateway already
allows them, a script can run the workload directly with `exec` using
`background: true` and use `process` in the same job. On Linux, if the script
must hand work to a separate service and has an authorized user manager,
use `systemd-run --user --service-type=exec --unit UNIT -- COMMAND`.
Use a unique unit name, run the workload in the foreground of that service,
and check its outcome with `journalctl --user -u UNIT`.
