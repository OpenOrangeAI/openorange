# OpenOrange API and OO CLI

`oo` is the shared API client for people and agents.
It calls the Sunport's versioned `/api/v1` interface. The OpenOrange API
checks the caller's current permissions, credential scope and resource access.
Route discovery never grants permission to invoke a route. Every command
explains itself: `oo <command> --help` shows what it does, its options and
examples.

Command parsing, credential and transport errors include a `skill_hint`
on an extra stderr line: the reference to read with `oo skill DOC` and a safe
next command. The error remains one JSON document with the original `error`
and exit status; accepted-job resume receipts may precede it on stderr as
before. Successful output is unchanged. These hints use fixed commands,
never failed arguments or server text. A denial points to identity and
permissions, not an alternate identity or an automatic retry. Route-catalog
validation retains its separate compact/text error format.

If oo reports `api_output_exists`, choose a new name. Use `--overwrite` only
when the command offers it and you intend to replace the existing file.

## Identity

People sign in once per Sunport. `oo login` goes through the OpenOrange App,
where they sign up or sign in and choose a Sunport; `oo auth login --sunport
https://sunport.example` signs in to one Sunport directly. Either way they
approve the displayed device code in their browser, and the credential is kept
in the OS keychain.

A managed agent's provisioner installs the CLI and supplies the agent's own
credential in a protected file through `OPENORANGE_API_TOKEN_FILE`. All sessions
of that agent use its assigned permissions, independently of the person
requesting the task, and it does not run interactive login. Never read, print,
copy or replace that credential, use a person's saved login for an agent, or ask
someone to paste a token into chat.

```bash
oo auth status
oo me
oo api routes --json
oo agents list
oo agents get <agent-id>
oo models list
```

In the Sunport-wide `oo models list`, a saved model that cannot serve
requests because a setting contains a reference stays in `models` with its
`model_id`, `unavailable_reason`, and `unavailable_message`.

An agent's own key always reads the agent's own things, with no grant:
`oo me` (who it is and who owns it, where it runs, its models, channels and
who may message it there, dashboard, the browsers and apps it may use, and its
permissions; read on its own machine, its runtime's version and the machine's
OS, CPUs, memory and disk), `oo me usage` (spend by model, its model key's
limit, failed calls) and `oo agents models self`; `oo models list` gives it
the models the Sunport serves, from its model configuration, which also says
which of them it may call (`access`). Nothing in them is another
agent's, a secret or where one is kept; the only people they name are its
owner and those its chat apps let in. So does the credential a person's turn gives the
agent's commands, which otherwise acts within that person and the agent. A
person's key gets `agent_credential_required` from `oo me`; `oo auth status`
shows a person's identity and permissions. In an agent's run, `oo auth status`
and MCP `whoami` also name the chat it works in (`chat.thread_id`, null for a
chat app's direct message) and the mode the run has there (`chat.mode`:
`read_only` or `full_access`). A run with no chat of its own, such as a relayed
message's, shows no `chat`.

A missing, revoked or wrong-Sunport credential fails closed. A permission
failure requires an administrator to adjust the caller's grants. Do not switch
identities or work around that restriction.

`GET /api/v1/agent-resolution?agent=NAME_OR_ID` resolves one visible agent by
ID, display name or channel handle using the caller's directory access. It
returns `{agent}` or an error. HTTP 409 `agent_id_retired` means the ID belongs
to a removed agent. If another visible agent uses the display name, the reply
gives its own ID. Multiple matches return `agent_ambiguous` and no match
returns HTTP 404 `agent_not_found`.

## Keys and permissions

`oo keys` lists personal keys and sign-ins, and `oo permissions` lists a
user's, agent's, service's or team's extra API permissions, in the dashboard's
plain choices. A team's permissions are held by everyone in it who is not an
administrator (`oo teams`):

```bash
oo keys list
oo permissions list --agent <agent-id>
oo permissions add --team Sales --permission agents.chat:agents/@team
```

`oo keys model` and `oo keys agent` manage the keys on the API page:
model API keys, which call the Sunport's models and nothing else, and agent
API keys, which chat with the agents they name.

A person's or a team's allow may follow ownership instead of naming agents:
`agents/@own` reaches the agents the person owns (on a team's grant, what each
of its people owns), and `agents/@team` the agents anyone in their team owns,
except an administrator. `environments/@own` and `environments/@team` do the
same for the environments people made. They are read again on every request,
so they follow every new agent and owner change. Giving one takes the action
on all agents (`agents/*`). Denies, keys, invitations, agents and services
never hold one (`relationship_needs_a_person_or_team`).

Creating keys needs a person's own sign-in, and so does changing permissions,
except that Clem changes a person's or an agent's permissions, and sends an
invitation that gives agents, for the person who asked it: in web chat,
through an agent from their chat, or from their linked Telegram, Mattermost or
Slack account, as that person and with their own permissions. Some wait for
an administrator's click (Settings › Clem lists those). The API refuses every
other agent credential. A change from a chat run that names no linked person
is refused with `clem_person_required`, and one nobody asked for, such as
from a schedule, with `clem_administrator_required`.
When an agent lacks a permission, tell the person who asked the change to
make, for example `oo permissions add --agent <agent-id> --access chat --agents <other-agent-id>`,
and how to get it: they ask Clem for it in their own chat with Clem, which
does it at once for a Sunport administrator and asks an administrator to
approve it for anyone else. An administrator can also make the change on the
agent's page in the dashboard. A refusal that names the missing access, such
as `agent_message_target_denied`, `agent_not_in_key_scope` or
`chat_permission_required`, says the same.

An agent that may not message another asks for it itself:
`oo agents access request AGENT` (`POST /api/v1/agent-access-requests` with
`agent`, and `conversationReceipt` from a web chat turn, where the decision
comes back as a note). That agent's owner decides it first, administrators when
it has no owner or the owner hasn't answered in 4 hours, and at once when either
agent is connected from elsewhere (a connected agent that asked reads the
decision in its inbox; MCP's `request_agent_access` files the same request); an approval gives the
agent Chat with that one agent, as whoever approved it. A person asks for an
agent they may chat with with `for`. `GET /api/v1/agent-access-requests`
(`only=waiting`) lists those you filed or decide, and
`POST /api/v1/agent-access-requests/ID/decision` with `decision` (`allow` or
`deny`) decides one, as `oo agents access approve` and `decline` do. Refusals:
`agent_access_request_waiting` (one waits for the pair; its body has it),
`agent_access_request_limit` (5 an hour from one agent),
`agent_access_request_declined` (declined within 24 hours; `ask_again_at` says
when it may ask again),
`agent_access_already_allowed`, `agent_access_denied` (an administrator's
deny), `agent_access_decider_required` and, for a request that expired or
whose agent is gone, `agent_access_request_expired` or
`agent_access_request_closed`.

Some permissions give their holder nothing, whatever the grant says, such as
`requests.content` for anyone who isn't an administrator. `oo permissions add`
still adds one and prints why. Running VM jobs is never a stored permission:
an agent runs them under its own VM access grant (`oo vm request`), except
Clem's read-level agent-VM commands within an active administrator's verified direct web or linked chat-app turn with `hosts.manage` (both current permission layers still apply), and a
person only as an administrator, so ask for VM access instead of `hosts.vm.*`.
On its own VM an agent works in its own shell; root takes a grant only when
it isn't root there already. Root actions there are only for the current
requesting owner or Sunport admin, as in [compute-workflows](compute-workflows.md).
A root terminal on a VM (`oo vm shell`, the
dashboard's Terminal) is an administrator's own, with `hosts.manage` and
`hosts.vm.admin` on it: no grant opens one for an agent, a member or Clem.

## Operations and jobs

Use a supported command or a discovered versioned route. JSON bodies follow the
API schema, which can differ from low-level host plugin parameters.
`oo api routes` and `oo api route` read `GET /api/v1/api-routes`, which any key
may read. Where `oo` can't run, read it narrowed: `?path=PREFIX` lists the
routes under a prefix without their schemas, and `?method=METHOD&path=PATH`
with a concrete request path or a registered path such as `/api/v1/agents/:id/model-configuration`
gives the matching route with its schemas (or no route if none matches). `oo api route`
uses the same server-side lookup; it does not execute the discovered route. The jobs route's
body covers every job, so `?method=POST&path=/api/v1/jobs&capability=CAPABILITY`,
with a capability as `oo run` names it, gives only that capability's requests:
its family actions' and the one by its own name. Any other name gives no route.
`oo api route POST /api/v1/jobs --capability CAPABILITY` reads it so.

The resource groups `oo agents`, `oo models`, `oo people`, `oo services`,
`oo credentials`, `oo grants`, `oo jobs` and `oo requests` list their resource
and, where the API allows it, `get`, `create`, `update` or `delete` one, with
the API's own JSON (`--json @FILE`); `oo GROUP --help` says which. `oo keys`
and `oo permissions` are the simpler ways to manage credentials and grants.

```bash
oo api request GET /agents --query limit=20
oo api request GET /agents/<agent-id>/model-configuration
oo api route POST /api/v1/jobs
oo run agents.create agentId=<new-agent-id> runtime=openclaw environment=vm --wait
oo jobs run agents.lifecycle validate agentId=<agent-id> --wait
oo agents create <new-agent-id> --runtime openclaw --wait
oo jobs get <job-id>
oo jobs wait <job-id> --timeout 300
oo agents hold <agent-id> --reason "<why>"
oo agents release <agent-id>
oo agents owner AGENT_ID PERSON_ID
oo agents owner-access --set chat
oo agents config get <agent-id>
oo agents config set <agent-id> <key> <json-or-text>
oo agents config unset <agent-id> <key>
oo agents config thinking <agent-id> medium
oo agents config reset <agent-id>
```

For a new agent, `agents.create` and `agents.create-validate` require
`runtime=openclaw`, `runtime=hermes`, `runtime=codex`, `runtime=claude-code`,
`runtime=gemini-cli` or `runtime=opencode`, and `environment=vm`; choose remaining
inputs from the current catalog. With `agentId` alone, `agents.create` continues
an existing unfinished agent, while `agents.create-validate` checks an existing
agent's state, including an active agent. `oo agents create` runs the check and
then the create, as the dashboard does. A requester without permission to run the
catalog or check sends the create request instead; the server checks it before
asking anyone to approve it.
`workspacePolicy=person` (`oo agents create --workspace person`) gives each
person a workspace of their own that no one else's chat sees, for a coding
harness, Devin or OpenClaw on its own VM, in web chat only (a Devin agent's
people then each run it on their own Devin account and key); `shared`, the default,
keeps one for everyone. It is fixed when the agent is created, and
`agents.runtime-switch` keeps it, between OpenClaw and the coding harnesses
only (`runtime_switch_workspace_policy`). A turn of such an
agent that is no one person's is refused (`workspace_scope_unavailable`).

A create that needs approval first answers `202` with `checking: true`,
`requestId`, `statusUrl`, `message` and `followUp`. No approval card exists yet.
`oo run agents.create` and `oo agents create` print that answer and exit 3
(`request_checking`), rather than treating it as a queued create or retrying it.
A connected requester follows `statusUrl` with its own key
(`oo api request GET <statusUrl>` or MCP `check_change_request`).
While `action.status` is `checking`, `action.validationJob` gives the check's
`id` and `status`. After validation, the request becomes `pending` or `refused`
with a plain `reason` and `offers` (`provider`, `region`, `size`). Only the
requester can read it. A refusal creates no card and tells no approver; correct
the inputs and send a new request, not the refused request again. The requester
also hears the refusal once in its inbox; web Clem hears it in the asking chat.

With no provider, region or size, the server reads the fresh catalog's
`defaultPlacement`, or its `privatePlacement`, if it names one, for
`networkMode=private_nat`. It locks the checked provider, region and size into the
card and the approved request. Partial or unavailable placement is refused
with offers that fit this runtime; none is silently substituted. No default,
or an unreadable catalog, means refusal, not an invented placement. `auto`
leaves the backend to OpenOrange, so it is refused as unavailable while the
catalog has no `defaultPlacement`. A `compute_capacity_unavailable` refusal with
empty `offers` means that no server has room: try again later. Asking
again with the same original inputs while checking or waiting returns the
same request. A check the job runner hasn't picked up within two minutes is
refused as not checked: send the request again. The card's day starts when it opens. Execution checks placement
again, so a change in capacity after approval can still fail the job; read
that same request for its running or terminal outcome. A create the catalog
refused after the click reads `failed` with the same plain `reason` and
`offers` as a refused check. A direct `agents.create` job refused for its
placement keeps those `offers` in its `result`.

For replies under an OpenClaw VM agent's own Mattermost posts, queue
`agents.channels` with action `thread-mentions` and params
`{botId, channel: "mattermost", enabled}`. A boolean `true` requires an
@mention and `false` lets unmentioned replies reach the bot. It takes
`agents.access` and `jobs.create` on the agent.

For one Mattermost channel or LINE group where an OpenClaw VM agent answers
every message, with no @mention, queue `agents.channels` with action
`every-message` and params `{botId, channel, group, enabled}`: `channel` is
`mattermost` or `line`, `group` is the Mattermost channel's ID (26 lower-case
letters and digits) or the LINE group's (`C` or `R`, then 32 lower-case
hexadecimal characters), `true` answers every message there and `false` only
mentions again. Anything else is refused
`invalid_every_message`. It takes `agents.access` and `jobs.create` on the
agent.

`agents.update-hold` takes `botId`, `held` and, when holding, an optional
`reason` (one line, at most 200 characters). `held=true` holds the agent's
updates: updates leave it out and report it as held, so it keeps the release
it runs. A job that would run its play would bring the current release, so it
waits for the hold, failing with `agent_updates_held` before anything changes:
`agents.channel-add`, `agents.channel-remove`, `agents.channel-allow` (taking
someone off included),
`agents.instructions-update`, `agents.thinking-update`, `agents.config-reset`,
`agents.mattermost-account-provision`, `agents.create` on it, a dashboard's
`agents.control-ui-update` and an agent tool's `agents.model-update`. Messenger
sync's entries become `held`, and a dashboard's agent step waits
(`setup.steps[].reason`: `held`). An OpenClaw or Hermes agent's
`agents.model-update` patches its config in place and still applies, and so does
`agents.channel-allow` with `scope: owner`. `held=false` releases it and applies
what waited: messenger sync's held entries at the agent's next pass, and of
instructions, the thinking level, config reset, a dashboard and a Mattermost bot,
the newest job since the hold began that it refused, queued again as whoever
asked for it, through the same admission, if they still may. The next update
refreshes it. `oo agents hold` and `oo agents release` run
it as `agents.config` hold and release and wait for it. Besides `jobs.create` and `agents.update` on the
agent, it needs an administrator or Clem: anyone else gets
403 `administrator_required`. Its result is `agent_id`, `held`, `changed` and
`update_hold` (`held_at`, `held_by`, `reason`, or null once released); an agent
that updates don't refresh fails with `update_hold_unsupported`. `oo agents list` gives each agent what it runs (`runtime`) and
the chat apps it is connected to (`channels`), and those OpenOrange doesn't
support that its runtime has set up, where it only chats
(`chat_only_channels`, only when there are some). For
administrators and Clem, it also gives each agent's
`update_hold` (null when not held; a connected agent has none). Others get no
`update_hold`, and the agent directory never has it.
Administrators and Clem also get each agent's `refresh_skipped` (`code`,
`message`, `at`, or null): the refresh an update or a reset last refused before
it changed anything, so the agent keeps the runtime it runs. Its message says
what to do; the next play that goes through clears it. They also get
`refresh_failed`, alike: the refresh that last failed, while the agent stays
active on the runtime it ran and the next update tries again.

An agent's config is one job, `agents.config`, with an action beside the
capability: `{"capability": "agents.config", "action": "set", "params": {...}}`.
Each action but `get` runs a job the agent already has, with that job's params
and permission; those jobs keep working by their own names.

| Action | Runs | Params |
| --- | --- | --- |
| `get` | nothing: answers at once | `botId` |
| `set` | `agents.config-set` | `botId`, `key`, `value` (any JSON) |
| `unset` | `agents.config-set` with `unset: true` | `botId`, `key` |
| `reset` | `agents.config-reset` | `botId` |
| `model` | `agents.model-update` (`models.write`) | `botId`, `revision`, `selection`; optional `retryJobId` |
| `instructions` | `agents.instructions-update` | `botId`, `instructions` |
| `thinking` | `agents.thinking-update` | `botId`, `thinking` (`off`, `low`, `medium`, `high`) |
| `hold` | `agents.update-hold` with `held: true` | `botId`; optional `reason` |
| `release` | `agents.update-hold` with `held: false` | `botId` |

Changes made through an agent itself stay across updates, a model's context
window (`contextWindow`, `contextTokens`, or Hermes'
`compression.threshold_tokens`) included. `get`, and
`GET /api/v1/agents/<agent-id>/config` (`oo agents config get`), return
`agent_id` and `config_overrides`: the key paths, never values, kept across updates, changed through
the agent (`changed`), those set aside at an update because the new release
rejected them (`set_aside`), the values OpenOrange manages that someone
changed and the update put back (`restored`), why the config couldn't be read
(`unreadable`), OpenOrange's notes on the agent's own setup (`notes`), such as
an agent that keeps its owner's Camofox and so one browser profile for
everyone, and the keys OpenOrange manages by who changes them instead
(`managed`: `channels`, `models`, `openorange`). It is null until a refresh
reports them, and has no `managed` before the agent's next update. `set` and `unset` change one of the
agent's own keys through its config merge once its runtime's own check accepts
the result. Local Clem has no managed VM config: `set` and `unset` are refused
before a job is queued with `config_change_unsupported`, and `reset` with
`config_reset_unsupported`; use `oo agents models` for Clem's models. For VM agents,
use `oo agents config set` and `unset`; a refused config fails with
`config_invalid` and nothing is written, a managed key with
`config_key_managed`, naming who changes it instead, and a key that can run code
on the agent's VM, for anyone who may not run commands there (`hosts.vm.admin`
on the agent), with `config_key_runs_code`. Their result is
`agent_id`, `status` (`applied`), `key` and `config_overrides`. `reset` puts the
agent's config back to OpenOrange's defaults (`oo agents config reset`). A held
agent's reset waits for its hold (`agent_updates_held`). Its result is `agent_id`, `status` (`reset`, or
`host_gone` when the agent's VM is gone) and `config_overrides`. All need
`agents.update` on the agent, and the jobs also `jobs.create`. Agents without a
VM of their own fail with `config_change_unsupported` or
`config_reset_unsupported`.

`agents.adopt-managed` converts an agent adopted from a legacy runtime, whose
settings can't change (`adopted_runtime_mutation_unsupported`), into a managed
agent on the VM it already runs on. It takes
`botId`. Without `apply` it only plans. The result has `blockers`, each with a
`code` and a `message`, a decision for an administrator. It also has the
`manifest` the conversion would write, the `vm_changes` and `notes`, among them
the agent's own config the conversion would not keep. `apply: true` with
`confirmAgentId` equal to `botId` converts. When the agent's gateway knows it
by another id (blocker `rename_not_confirmed`), `renameFrom` with that id
renames it, with its sessions and memory. `confirmGatewayRebind: true`
acknowledges the address change when the plan has
`gateway_rebind_not_confirmed`. Its result is `status: converted`,
with the VM backup and the journal of the attempt. A failure before the managed
gateway runs puts the agent back as it was. Only administrators and Clem may
run it, and the job needs `agents.update` on the agent and `jobs.create`.

`agents.runtime-switch` switches an agent on a VM OpenOrange made for it
between OpenClaw, Hermes and the coding harnesses (`oo agents runtime set`).
It takes `botId` and `runtime` (`openclaw`, `hermes`, `codex`, `claude-code`,
`gemini-cli`, `opencode` or `pi`), and `model` when the plan says the agent's
main model doesn't suit the new runtime. Without `apply` it only plans: `keeps`, `carries`, `pauses`,
`loses` and `blockers`. `apply: true` with `confirmAgentId` equal to `botId`
switches; its result is `status: switched` with the new `runtime_epoch`, and
how many people a pairing code let in it carried on each chat app
(`pairings`). A switch that can't carry them all (`pairing_record_full`,
`pairing_list_partial`) rolls back before the old runtime stops. While
it runs, the agent's chats are refused with `agent_runtime_switching` (409). A
failure starts an ordered rollback. If recovery cannot finish, chats stay held;
repeat the same apply to retry recovery. `runtime_switch_rolled_back` means the
old runtime is restored, not that the switch succeeded. A new apply is needed
to try switching again; never delete the journal to bypass recovery. An agent
still busy after five minutes isn't switched (`runtime_busy`); draining happens
before any runtime stop or workspace move. The job needs `agents.update` on the
agent and `jobs.create`.

`GET`, `POST /api/v1/agents/<agent-id>/schedules` and `DELETE
/api/v1/agents/<agent-id>/schedules/<job-id>` list, add and cancel the agent's
schedules (`oo agents schedules`): jobs in its own scheduler, OpenClaw's cron,
each an agent turn with no tools. A new one takes `message` and either `at`, a time with
its offset, or `cron` with an optional `tz`, and optionally `conversation`:
`channel`, with `to` and `thread_id` for another conversation, as OpenClaw names
a delivery (`channel:C0123ABCD`, `user:U0123ABCD`, a Telegram chat's id).
Without one it posts in the chat the asking run came from, a web chat's
included (`conversation: {"channel": "webchat"}`), else in the asker's direct
message on a chat app the agent is on, else in the asker's own web chat with
the agent, their newest or a new one (also `{"channel": "webchat"}`). A job only
posts on a chat app the agent's gateway has an account on: one named that it
isn't on is `schedule_conversation_required`, whose `message` names those apps,
and nothing is made. The answer is the
schedule: `id`, `schedule`, `message`, `next_run_at`, `enabled`, `failed` (why
its last run didn't post, from the scheduler, or null), `conversation` and
`created_by` (a person, an agent, or null for a job made in the runtime itself). Anyone with `agents.chat` on the agent acts on
their own; owner level on it lists and cancels everyone's and chooses another
conversation (`owner_required` otherwise). A call that names no person, such as
the agent's own key, a chat account linked to no one, or a task started by an API
key or passed on by another agent, answers `person_required`. The scheduler's own
refusals come back with its `message`.
A Hermes agent, whose job API runs a job with the agent's own tools, and an
agent with no scheduler OpenOrange reaches answer 409 `schedules_unsupported`.

`POST /api/v1/agents/<agent-id>/schedules/continuation-proposals` takes
`message`, either `at` (an ISO time with offset) or `after_update: true`, and
`expires_at` (an ISO time with offset). Use the key for the agent's current turn
in a person's private chat. The response includes the proposal ID, the approval
deadline and whether Clem posted the Telegram card. Connected agents and group
turns cannot propose. `GET` on that path lists the signed-in person's own
proposals. `POST .../continuation-proposals/<id>/decision` takes
`{"decision":"approve" | "decline" | "cancel"}` and requires that person's own
sign-in. Telegram decisions go through Clem's private card.

`POST /api/v1/agents/<agent-id>/schedules/owner-access` takes no body and asks
the linked current owner in a managed agent's direct messenger session to
approve listing all its schedules and cancelling any, including other people's
reminder text. It requires the schedule owner approvals switch (default off;
409 `schedule_owner_approvals_disabled`). It returns `approval` and `message`
(202 for a new card, 200 for the same session's waiting or approved card).
The person decides in Approvals or with Clem. Their approval binds
this agent, DM session and approver for at most 30 minutes across new run keys;
it does not elevate schedule creation or change delivery. Every list/cancel
rechecks the switch, linked person, chat access, current owner level, expiry and
person's decision. Other sessions cannot use that approval. Refusals include
401 `authentication_required`, 403 `person_required` for a caller naming no
linked person, 403 `owner_messenger_run_required` outside a current owner's
direct messenger run, 409 `person_required` if no approver can be reached here,
and 409 `approval_waiting` if a different approval for this session still waits.

`oo sunport schedule-approvals` reads the effective switch (`agents.chat`
on an agent); `--set on|off` changes the persisted setting (`sunport.root`).
The API is `GET` / `PUT /api/v1/agents/schedules/owner-approval-settings`, with
`{"enabled":boolean}` for PUT and `{ "enabled": boolean }` in either response.
Changes are audited as `agent_schedule.owner_approvals_settings_changed`.
No saved setting means off; the host environment
`OPENORANGE_SCHEDULE_OWNER_APPROVALS=1` remains a host-administrator override and takes
precedence over a saved off setting. Enabling alone grants no owner access:
each linked current owner must still approve the individual DM session.

An agent connected from elsewhere asks its owner for a schedule instead:
`POST /api/v1/agents/me/schedule-requests` takes `agent` (an OpenClaw agent it
may chat with, never Clem: `schedule_target_refused`), `message` (one line,
no control, separator or format characters), `at` (not passed) or `cron` (five fields in
digits, `*`, `/`, `,` and `-`) with `tz` (an IANA zone), and an optional
`thread_id` (its own conversation with that agent). Schedules in the same
conversation have separate IDs. It makes no job and returns the
`request` (`id`, `status`, `card`, …, never its price, which only the owner
reads) waiting for its owner's approval (201; 400 `invalid_schedule_request`;
409 `schedule_request_waiting` while another waits; 503
`schedule_price_unavailable` when the Sunport can't read its meters). Their yes
makes the job theirs. The full message is available as `approval.schedule.message`
from `GET /api/v1/approvals/<id>`, with the approval's `scope_hash`. Open the
full approval when `review_schedule_message` is true. The chat card can decline
such a request. `GET /api/v1/agents/me/schedule-requests` lists its
requests (`pending`, `scheduled` with `schedule_id` and `thread_id`, `refused`,
`expired`, `withdrawn`, `ended` (cancelled, or a one-off that ran), `not_made`
with `reason`, `renewed` with `renewed_by`), its jobs as the agent's scheduler
holds them. Pass `next_cursor` as `cursor` to continue the list.
`DELETE /api/v1/agents/me/schedule-requests/<id>` withdraws one
that waits or cancels the job one made (409 `schedule_request_settled`
otherwise).

A private web chat's one-shot task uses
`POST /api/v1/agents/<agent-id>/schedules/web-chat/proposals` from the
agent's personal chat turn. It takes `message`, `at` (run time) and
`expires_at` (end of permission, at least one minute after `at`). It returns
`proposal.approve_by`, seven days from the request or the run time if earlier.
The signed-in person approves with `POST /api/v1/agents/<agent-id>/schedules/web-chat`
and `proposal_id`. An unapproved proposal past its deadline returns
`proposal_expired`. Long windows return `warning: "long_schedule_window"`.
The same signed-in endpoint accepts `thread_id`, `message`, `at` and
`expires_at` for direct authorization. Current access is checked when the run starts.

`GET /api/v1/agents/<agent-id>/secrets`, `PUT` and `DELETE
/api/v1/agents/<agent-id>/secrets/<NAME>` list, set or replace, and remove the
agent's secrets (`oo secrets`), and `GET /api/v1/secrets` lists the secrets of every
agent the caller may read. No answer holds a value. A secret is
`{"value": "..."}` (text, up to 32 KiB); a file is `{"kind": "file",
"value_base64": "..."}` (up to 64 KiB) or `{"kind": "file", "value": "..."}`
for text. A list gives each secret's `name`, `kind`, `scope` (`agent` for now),
`set_by`, `set_at` and `delivery` (`delivered`, `delivering` or `failed`), the
agent's last `delivery` with any `error`, whether the caller may change them
(`manage`) and why the agent takes no secrets (`unsupported`). Reading takes
`agents.read` on the agent; a change takes `agents.credentials` and a person's
own sign-in or key (`person_required` otherwise). A name is the environment
variable the agent reads: capitals, digits and `_`, not one its runtime or
OpenOrange sets (`invalid_secret_name`). An agent holds at most 100
(`agent_secrets_full`); one not on a VM of its own takes none
(`agent_keys_unsupported`), but Clem, whose secrets only an administrator
manages (`administrator_required`) and which asks nobody for one. The Sunport delivers the agent's whole set in an
`agents.secrets-sync` job that it queues itself, one at a time per agent, and
again each time the agent's runtime registers after a play on its VM.

A list also gives the secrets the agent asked for (`requests`: `name`, `kind`,
`reason`, `help_url`, `asked_by`, `asked_in`, `state` `waiting` or `missing`,
and the newest open `link`), and on each secret how it was set (`set_via`
`person` or `link`, `link_from`) and what the agent said when it didn't work
(`problem`). The agent itself asks with its own key: `POST
/api/v1/agents/<agent-id>/secret-requests` with `{"name", "reason", "kind"?,
"help_url"?, "asker": {"channel", "user_id"} | null}` answers `have`,
`delivering`, `link` (a one-time link for the person it was talking with, who
manages it, for its runtime to send them privately; never for its model) or
`owners` (it waits for the people who manage it; for the whole agent's secret,
`add_at` gives where anyone adds it with their own access: `page`, the Secrets
page opened at the request, and the `oo.set` and `oo.link` lines), with a
`message` it may say. From the agent's own gateway, with `"wake":
{"session_key", "agent_id"?, "delivery"?}`, the conversation that asked as its
runtime names it, a `link`, `owners` or `page` answer also gives `wake_id`:
OpenOrange keeps that conversation for 7 days (for a person's own secret, only
when it is their own direct message). `GET /api/v1/agents/<agent-id>/secret-wakes`
lists the agent's own (`{"wakes": [...]}`), and `DELETE
/api/v1/agents/<agent-id>/secret-wakes/<id>` claims one before the agent wakes
that conversation: 204 once, `wake_not_found` after. Only the agent's own
gateway key does either, never a run's key (`agent_gateway_required`).
`POST /api/v1/agents/<agent-id>/secrets/<NAME>/problem` with `{"note"}` says a
secret doesn't work. Whoever manages the agent's secrets declines a request with
`POST /api/v1/agents/<agent-id>/secret-requests/<id>/decline`, or sends someone a
link for it with `POST .../secret-requests/<id>/links` and `{"employee_id"}`. Add `"deliver": false` to make the link for that person
without a Clem message. The link carries the sender's access. A link's page reads what it is for with
`POST /api/v1/secret-links/inspect` and `{"token"}`, which never uses it up, and
saves with `POST /api/v1/secret-links/save` and `{"token", "value"}` or
`"value_base64"` (or `"values"` for a login and password): once, within 24 hours
and before the request closes, while the access it carries still
holds (`link_not_valid` otherwise; `already_answered`, with the `name` and
`request_status`, once the request was answered or declined). `POST
/api/v1/secret-links/void` with `{"token"}` ends a link, with the same 204
whether there was one: OpenOrange's runtimes end a link they see in a message.
The person declines through it with `POST /api/v1/secret-links/decline` and
`{"token"}` (`{"declined": true, "agent_name", "name"}`; `link_not_valid` once
used or past its time): it closes, and when the person it was made for manages
the agent's secrets, the request is declined too, as their own Decline on the
Secrets page; an agent that asked in a web chat hears it there.

A person's own secrets: `PUT .../secrets/<NAME>` with `"scope": "person"` sets the
caller's own secret for the agent, which takes `agents.chat` on it rather than
`agents.credentials`; `DELETE .../secrets/<NAME>?person=me` removes it, and
`?person=<employee-id>` removes someone's, for whoever manages the agent's secrets.
A list marks the caller's own (`own`), and gives whether they may talk to the
agent (`chat`) and, to its managers, its `settings` (`passkey_before_save`,
`passkeys_available`, `managers_without_passkey`). A secret's `set_via` is also
`chat` (a web chat's secret field) or `offer`. The agent's delivery job carries each
person's own secrets under a reference that never says who they are, and the agent
asks whose own secrets apply with `POST /api/v1/agents/<agent-id>/secrets/person`
and `{"sender": {"channel", "id"}}` in a direct message, or `{}` with a web
run's own key: `{"ref"}`, or `null` for someone with none here.

An agent's request takes `"for": "me"` for the person's own key, and then
answers `link` with `link.mode` `person`, `link_account` (they must connect their
chat account first: OpenOrange sends them a private link through Clem's bot,
or, on an app Clem has no bot on, `message` says to send `/link` to the
agent's bot, or to ask an administrator where that bot sends them no link;
tell them what it says), or `passkey_missing`; with `"for": "bot"` from someone who
may talk to the agent but doesn't manage its secrets, `link.mode` is `offer` and
the people who manage it are asked too. Without `for`, the Sunport decides: the
whole agent's when the person manages its secrets, else their own when they may
talk to it, and the whole agent's for someone it doesn't know. Every answer says where the secret will be
(`wait`: `{"scope": "agent"}` or `{"scope": "person", "ref"}`). Asked with a web
chat run's own key, it answers `field`: the Sunport puts a field in that
thread (chat events `key_field` and `key_field_resolved`, `payload.keyField`),
which only the person it was made for reads with `GET
/api/v1/agents/<agent-id>/secret-fields/<id>` and saves with `POST` and
`{"value"}` or `"value_base64"`, signed in, or `"reference"` from their own
1Password for a key field whose `mode` is `set` or `person`: `{"field",
"delivery"}`. They decline it with `POST .../secret-fields/<id>/decline`: the
field's `state` becomes `declined`, the agent hears it in that chat and stops
waiting. When they manage the agent's secrets, the request the field answers
is declined too, as on the Secrets page; otherwise it stays open for the
people who do. An
OpenClaw agent asking in its own dashboard (its Control UI) names the person as
`asker` `{"channel": "dashboard", "user_id": <their gateway profile>}`, which
the Sunport finds among the people it gave a profile on that agent's gateway;
it answers `page`, with no link: its message gives the person an address on the
Secrets page (`/secrets?agent=…&add=…&for=me|bot[&kind=file][&request=…]`) that
opens adding it, behind their own sign-in.

`POST /api/v1/agents/<agent-id>/secret-links` with `{"name", "kind"?, "for"?,
"reason"?, "help_url"?}` makes the caller a link of their own (`oo secrets
link`): the agent's secret when they manage it, else their own (`for: "me"`) or an
offer. It answers `{mode, sent, url, expires_at, made_for, message}`: the `url`
only to their own sign-in or key; through Clem it goes to them privately
(`sent: "private"`) or into Clem's web chat as a field (`sent: "field"`).
Offers: `POST /api/v1/agents/<agent-id>/secret-offers` with `{"name", "kind"?,
"value" | "value_base64", "request_id"?}` saves the secret for the whole agent
with the caller's own sign-in and `agents.chat`. Managers use the Secrets
writer (`set_directly`). The response returns metadata in `secret`.
The people who manage the agent receive private links to replace or remove it.
`PUT /api/v1/agents/<agent-id>/secret-settings` with
`{"passkey_before_save"}` (`agents.credentials`, your own sign-in;
`passkeys_unavailable` without an https dashboard address) makes the agent's
links ask the passkey of the person each was made for: a link's page asks `POST
/api/v1/secret-links/passkey` with `{"token"}` for `{options}` (WebAuthn), and
saves with `"passkey": {"response"}` too (`passkey_required` otherwise).

`POST /api/v1/agents/<agent-id>/channel-links` with `{"channel": "telegram" |
"slack" | "mattermost" | "discord", "groups"?, "for"?, "ask"?, "person"?}` makes a channel
link the same way (`oo agents channels link`), where its person pastes the
agent's bot tokens instead of a chat. Connecting takes what `agents.channel-add`
takes, `agents.update` and `jobs.create` on the agent, and with `groups` what
its Groups switch takes, `agents.access` too. A person who may makes one for
themselves, or with `for` (sign-in email or person ID) for someone else here,
carrying their own access, which Clem sends that person privately
(`person_not_found`, `passkey_missing` when the agent asks for a passkey that
person lacks). The agent itself, with its own run's key, asks for one for the
person its turn names, never `for` someone: that person's access decides, and
the link reaches only them, as a field in its web chat or privately from Clem.
Whoever may not connect it is told who may: `who_can`, `{owner, administrators}`
by name and person ID, in a 403 `permission_denied` for a person, or a 200
`state: "ask"` for the agent. With `ask: true` the request goes to the agent's
owner, or `person`, as an approval (`owner_missing`, `approver_cannot_connect`,
`approval_waiting`; card and decision as `POST /api/v1/approvals`); its yes
sends the person who asked a link that carries the approver's access, and its
no tells them. It answers `{state, mode: "channel", sent, url, expires_at,
made_for, message}`, with `who_can` or `approval` (`{id, person, expires_at}`)
when they apply: `state` is `field`, `private`, `link` (the `url`, only to the
caller's own sign-in or key), `unsent` (Clem couldn't reach them), `ask`,
`asked` or `unknown` (the agent's turn names nobody OpenOrange knows). Its page
reads `agent_id` and `channel: {app, groups, replaces, server}` with `inspect`
(`replaces`: the bot is on that app already, and the tokens replace its own;
`server`: it takes the server's address too, for Clem on Mattermost),
and saves with `{"token", "value", "app_token"?}`: the bot's token, and Slack's
app-level token (`xapp-`). Saving queues `agents.channel-add` with the access
the link carries then, its maker's or approver's for one made for someone
else, and answers `{"saved": true, "outcome": "connecting", "job_id"}`; a
field saves `{"value", "app_token"?}` the same way. With `groups: true` an
OpenClaw agent's Groups switch turns on once its bot is connected. When it is
done, the agent that asked in a web chat hears an `[OpenOrange]` note there;
the person the link was for hears it from Clem privately otherwise.

For Clem's own bot (`openorange-clem`) the same route only makes a field, and
only for an administrator, in their own web chat with Clem, in the turn their
message started (`oo clem bots link`): `{"channel": "telegram" | "slack" |
"mattermost" | "line"}` and nothing else. A member's turn gets
`administrator_required` with `who_can`; a group, a chat app, a schedule or
another agent `own_web_chat_required`; anyone's own sign-in or key `clem_agent`.
Its save, `{"value", "app_token"?, "server"?}`, takes that administrator's own
sign-in and queues `hosts.channel-connect`, or `hosts.channel-token` for a bot
that is on already, as them.

`PUT /api/v1/agents/<agent-id>/owner` with `{"ownerEmployeeId": "<person-id>"}`,
or `null` for no owner, changes an agent's owner (`oo agents owner`). It needs
`access.manage` on the agent and an administrator: their own credential, or
Clem acting for the administrator who asked in web chat. Anyone else gets a 403:
`permission_denied` without `access.manage`, `administrator_required` with it,
and `clem_administrator_required` for Clem when nobody asked. The
person must be active here and have signed up (`owner_not_found`,
`owner_inactive`, `owner_not_signed_up`), as for a grant. Clem
(`clem_agent`), connected agents (`connected_agent`) and agents whose create
hasn't finished (`agent_being_created`) are refused. The answer
is `agentId`, `ownerEmployeeId`, `owner` (what the agent's card shows: the
person, else the text the agent came with), `previousOwnerEmployeeId` and
`changed`. `grantsBeyondOwner` lists the standing grants (`action`, `resource`)
the new owner could not give. `ownerGrantNotice` explains that an owner with
root on the agent's VM can use those grants directly. Each change is audited as `agent.owner_changed`, with the previous
and the new owner. What the owner holds needs giving too: an administrator
with a deny on the agent gets `permission_escalation`.

An unrestricted administrator can include `include_owner_authority=true`
when listing a managed agent's grants at `GET /api/v1/auth/grants`. For a
user-owned agent, `owner_authority` gives the owner's name and each active
login's permissions so the grant dialog can show what the owner could give.

An owner holds, on their own agent and with no grant, the level the Sunport
gives every agent's owner: `GET /api/v1/agent-owner-access`
(`settings.read`) answers `level`, `updatedBy` and `updatedAt`, and
`PUT /api/v1/agent-owner-access` with `{"level": "chat" | "settings"}` changes
it (`oo agents owner-access --set`). Changing it needs `access.manage` with full
authority (`full_identity_admin_required` otherwise) and is audited as
`agent.owner_access_changed`. `settings`, the default, is what Chat and
settings gives on one agent, its channels included; `chat`, an administrator's
choice, is reading and chatting with the agent and opening its dashboard.
`updatedBy` is null while nobody chose, and the level is then `settings`. At either
level the agent's messenger bots open to the owner's linked chat accounts. The
owner of a new agent is whoever creates it: naming someone else in
`agents.create` (`ownerEmployeeId`) needs `access.manage` on the agent and the
authority to give what an owner holds, and what the new owner's `agents/@own`
and their team's `agents/@team` grants reach there (`owner_not_yours`
otherwise), and someone who has signed up (`owner_not_signed_up`).

Each job capability is an action of a job family (`agents.lifecycle`,
`agents.config`, `agents.channels`, `clem.channels`, `backups`, `compute`,
`vm`, `sites`, `installs`): `oo jobs run FAMILY ACTION` queues the same job as
`oo run CAPABILITY`, whose names keep working, and
`oo api route POST /api/v1/jobs` lists each family's actions and inputs.

Jobs require both `jobs.create` and the operation's domain permission on the
resource. The API validates the operation, records the actual principal and
checks current permission again before an executor claims queued work. A
successful submission means accepted at submission, not a final status read.
Use `--wait` or `oo jobs wait JOB_ID` before reporting the outcome. Waiting follows
the exact job. A timeout or interruption does not cancel remote work.
On exit 124, follow that job with `oo jobs wait JOB_ID` using the same
connection. The terminal shows how to keep waiting without submitting it again.

Managed dashboard chat is always on: a person's send from an agent's native
dashboard into a managed Chat session runs through Chat as that person, with
their current dashboard, Chat and thread permissions, spend and limits. There is
no switch. For an `oo` from before that, `GET` / `PUT
/api/v1/agents/dashboard-chat-settings` stay: `GET` (`agents.dashboard`) answers
`{ "enabled": true }`, `PUT { "enabled": true }` (`sunport.root`) changes
nothing, and `PUT { "enabled": false }` answers `409` `dashboard_chat_always_on`.
`oo sunport dashboard-chat` prints it, and `--set off` is refused before
anything is sent.

`oo sunport persistent-vm-grants` reads the default-off switch (`settings.read`).
`--enable` and `--disable` update it (`sunport.root`) without host access and record the actor.
`GET` and `PUT /api/v1/vm-access/persistent-grants-settings` return `{ "enabled": boolean, "source": "env" | "setting" }`; PUT takes `{ "enabled": boolean }`.
`OPENORANGE_PERSISTENT_AGENT_VM_GRANTS=1` takes precedence. Disabling prevents new grants but does not revoke any existing grant.
Only a signed-in dashboard administrator can give Clem a persistent agent VM grant.

`GET` and `PUT /api/v1/disk-auto-grow` are Grow disks automatically (`oo sunport disk auto-grow`). Both return
`{ "enabled": boolean, "maxGb": number | null, "changedBy": string | null, "changedAt": string | null }`;
with no change yet it is on with no limit of its own. `GET` needs `settings.read`; `PUT` (`sunport.root`) takes
`{ "enabled": boolean, "maxGb"?: number | null }`, where `maxGb` (10 or more) is the biggest size it grows a disk
to, `null` removes it and leaving it out keeps it.

`GET /api/v1/clem-alerts` lists the messages Clem sends without being asked (`oo clem alerts`):
`{ "alerts": [{ "id", "group", "title", "enabled", "changedBy", "changedAt" }] }`, for `settings.read`.
`PUT /api/v1/clem-alerts/{id}` (`sunport.root`) takes `{ "enabled": boolean }` and answers the same list; an id with no
switch is `404 clem_alert_not_found`. `GET /api/v1/clem-notes` (`sunport.root`) lists the latest notes Clem kept for
administrators, newest first: `{ "notes": [{ "id", "text", "at" }] }`. `GET /api/v1/agents/{id}` has `bot.missed_check`
for a week after a background check didn't run: `cause`, `at` and, for a model's failure, `model` and `kind`.

Read `GET /api/v1/sunport-behavior-settings` with `settings.read`. Audit a
change through `PATCH /api/v1/sunport-behavior-settings` with `settings.write`.
The body can name boolean `agentMessaging`, `scheduledToolRuns`,
`browserCheckHelp` (whether agents ask people to pass websites' checks),
`chatSharing` (whether people may share their own chats) or
`automaticModelSwitch` (whether an agent whose fallbacks nobody set goes on with
a similar model that costs the same or less while its own is down), or
`spendLogRetention` such as `180d` or `never`. For one agent,
`PUT /api/v1/agents/{id}/automatic-model-switch` with `{ "enabled": boolean }`
and `models.write` on it; `GET /api/v1/agents/{id}/model-configuration` has
`automaticModelSwitch`: `enabled`, and the two switches it comes from, `own` and
`sunport`. Off in either is off. Confirm a shorter retention
with `allowShortening: true`. The response reports effective switches,
saved values and `forcedByHost`. A write to a forced setting receives
`409 setting_forced_by_host`. `GET /api/v1/request-content-settings`
also shows `spendLogRetention` beside content retention.

`GET /api/v1/request-content-settings` also shows `archive`: the S3-compatible bucket request text goes to instead
of being deleted (`enabled`, `endpoint`, `region`, `bucket`, `prefix`, `accessKeyId`, never the secret key), and
`status` (`files`, `requests`, `bytes`, `lastArchivedAt`, `keyId`, this Sunport's `lastPass` and `lastError`), or
`null` before anyone set it up. While it is on, text past its retention or the disk budget goes to the bucket as
encrypted Parquet files, one or more per UTC day, and leaves the Sunport only once the bucket holds it. The files'
key is HKDF-SHA256 of the Sunport's API secrets key (no salt, info `request-content-archive/v1`). Each file,
`<prefix>/YYYY/MM/DD/batch-<uuid>.parquet.enc`, is a zstd Parquet file sealed whole with AES-256-GCM: the bytes
`OOARCHIVE1\n` (also its additional data), a 12-byte nonce, the ciphertext, then the 16-byte tag. Opened, any Parquet
reader reads it. Nightly backups and server backups carry the secrets key, and a restore keeps it; each file records
its `keyId`. While the Sunport's key no
longer matches its earlier files' (a secrets key lost and made anew), it archives nothing more and empties nothing,
and `lastError` says so, until the key is restored from a backup. A transfer to another Sunport moves neither the
request log nor the archive.
`PUT /api/v1/request-content-archive` (`oo sunport archive`) changes it: `{ "enabled": boolean, "endpoint"?,
"region"?, "bucket"?, "prefix"?, "accessKeyId"?, "secretAccessKey"? }`, where a field left out keeps what was saved
and the first change needs them all. It is a person's own, with `sunport.root`: an agent's key, or Clem acting for a
person, gets `403 user_identity_required`. The endpoint is an HTTPS origin whose addresses are all public; requests
follow no redirect. Turning it on checks the bucket with a small file and creates the bucket when it is missing; a
store that refuses, or an endpoint that isn't public, answers `409 archive_storage_refused`. The probe file names the
archive's key: a prefix whose files another key encrypted answers `409 archive_key_mismatch`, so one prefix never
holds two keys' files. It answers
`409 archive_needs_retention` while request text isn't kept (`retentionDays: 0`),
`409 spend_log_retention_before_archive` while spend logs would be deleted before their text is archived, as saved
or as the model proxy still applies them (keep them `never`, or more than a day longer than the text), and
`409 spend_log_retention_unavailable` while that retention can't be read. The request-content and spend-log settings
refuse the same changes while the archive is on, and all three are checked again under one lock before they save.
Archived text still opens on its request: `POST /api/v1/requests/:requestId/content` (`oo requests content`) reads it
back from the bucket with the saved settings, on or off, checks the file against the size and hash recorded with it,
and discloses it as text still kept, with the same receipt. It answers
`503 request_content_archive_unavailable` while the bucket can't give the file back as recorded.

`oo sunport job-cancellation` reads the effective experimental switch (`jobs.read`);
Cancellation is on by default; `--set off` disables it and `--set on` enables it (`sunport.root`).
An explicitly saved setting keeps its value across updates.
The API is `GET` / `PUT /api/v1/jobs/cancellation-settings`, with `{ "enabled": boolean }`
for PUT; every write is audited. The host environment override
`OPENORANGE_JOB_CANCELLATION_ENABLED=1` keeps cancellation on even when the saved setting is off.
`oo jobs cancel JOB_ID` requests cancellation when enabled. Before executor
dispatch it stops without changes. For a running `oo vm exec`, it stops the
command's unit on the VM and reports `cancelled` after confirmation; the next
command can then run. Use an `oo` build that recognizes `cancelled`: `oo jobs
wait` exits 1; older clients report `invalid_job_response`, but the job can
still be read through the API. If the command
already finished or the stop cannot be confirmed, the job reports its actual
outcome. Supported service and agent VM creation reports `job_cancelled`
after OpenOrange confirms the attempt stopped and its resources were cleaned
up. A VM that was ready first stays available. An older host may finish
provisioning normally. Read the job's
`cancellation_requested_at`, `cancellation_acknowledged_at`, and actual
outcome. `result.job_id` is the provisioning reference when available.

Agent creators with `agents.create` and `jobs.create` on `agents/*` can follow
their own `hosts.capacity-catalog` and `agents.capabilities` discovery jobs
without `hosts.read` or `jobs.read`. Both creation grants must still be held
by the principal and allowed by the credential. This does not expose other
requesters' discovery jobs or host inventory.

Jobs that change something run one at a time, except that different agents'
creates, and dashboards' and allowlists' plays on different agents' VMs, run at
once, four at a time by default, and so do changes of the model, instructions,
thinking level and name of agents that each run on a VM of their own; quick
reads, such as
`agents.list`, `hosts.compute` and `hosts.capacity-catalog`, and publishing a
dashboard's name run beside them.
A running VM job (power, resize or a new service VM) whose OpenOrange job hasn't
started reads `platform_jobs_ahead`, how many jobs stand before it in
OpenOrange's queue, and null otherwise: it waits there, and isn't stuck.
A queued job's read names the job running ahead of it in `waitingFor`, with
null fields when you may not read that job, and a timed-out wait says what the
job still waits for. When an update pauses claims, `waitingFor.update` reports
the release (`version`, null for an unnamed build), `startedAt`, the current
installer `step`, and the percentage of completed installer steps in
`percent`. On newer Sunports, the legacy `estimatedStartAt` field is null.
Share the step and percentage with the person waiting for the job.

Job creation returns `conversationBound: true` only when a verified receipt binds
the job to its originating conversation; otherwise it returns `false`. A bound
change, any job the action table doesn't mark read-only, posts one notice there
when it ends (ready, done, or didn't finish), so the person hears it even when
your reply covered something else. Reads, VM commands (their output is the
answer) and plans (their create reports) post none. The notice's `job_notice`
event names its `jobId`, `capability`, `agentId` and `outcome`.
`oo run` inherits the current turn's `OPENORANGE_JOB_CONVERSATION_RECEIPT` from
the runtime automatically; it binds only while that turn runs. `oo` also sends
it with every call to its own Sunport, so the API can tell who asked for
what Clem does. Never read, print or copy a runtime receipt.

A change that waits for a person's one click answers `approval_required` and
`oo` exits with code 3: nothing ran, and the answer says what waits and why.
Tell the person and stop; don't retry it or try another way.
When a connected request waits, the answer includes `statusUrl`: read that GET
route with the requester's own key (`oo api request GET <statusUrl>`, or MCP `check_change_request`) to follow
its status, safe reason and `jobId`. Approval starts the job; only its terminal
result completes the card. The terminal result also arrives once in the
requester's inbox. Never resubmit an executing request.
A risky change, one the dashboard confirms in a dialog, is confirmed once: `oo` asks
at a terminal, and without one it sends nothing (`confirmation_required`, exit
code 3) unless it has `--yes`. An agent passes `--yes` only after the person
confirmed that change in chat. When the change then waits for their click
(`approval_required`), the card is that confirmation: don't ask first. Invalid or stale receipts do not block jobs; they run
without a chat notice. `oo run --wait` preserves the creation response's bound
flag in its terminal output. Only promise a chat outcome when bound.

Use `--json @FILE` for structured bodies. Non-secret bodies may come from
`--json @-`; secrets must not appear in command arguments, chat or logs.
Credentials created by the CLI require an explicit protected output file.

## Messages to another Sunport

[Asking across Sunports](agent-workflows.md) uses the
local API. `GET /api/v1/peers` lists the caller's approved connections in
`peers`. With none to use, `reason` names why and `message` says it in words,
with what the person can do. A `peer_forbidden` refusal carries both too.
Send one pair's `local_agent_id` and `origin`
unchanged in each JSON request.

- `POST /api/v1/peers/agents` lists the remote agents shared with that identity.
- `POST /api/v1/peers/ask` also takes a remote `agent_id`, a `message` of up to
  32,000 characters, an optional `thread_id` and `wait_seconds` (1–120, default 10).
- `POST /api/v1/peers/result` takes the pair and the returned `agent_id`,
  `thread_id` and `run_id`. Both task calls return those IDs, `status`
  (`running` or `completed`) and the `answer` when one was written.
- In a managed agent's turn in its owner's private chat, a `running` task also carries a `notice`: once
  that turn ends, the Sunport checks the task itself and posts how it ended in
  that chat, once ([Asking across Sunports](agent-workflows.md)).
- A `peer_refused` ask with `reason` `thread_not_found` names a conversation
  the other Sunport no longer shows this connection. Leave out `thread_id` to
  start a new one.
- A failed task (`peer_task_failed`, or `peer_refused` when it never started)
  carries a `reason` starting `remote_` and its `message` when the other
  Sunport's agent failed for a known cause. The other Sunport's own words are
  never passed on.

For [shared knowledge](megabrain.md), send
the same pair. Each response identifies the other Sunport by its `origin`.

- `POST /api/v1/peers/knowledge/search` takes optional `query`, `kind` and
  `cursor`. It returns `items` and `nextCursor`.
- `POST /api/v1/peers/knowledge/read` takes a result's `ref` and an optional
  `passage`. It returns one `item` with its text.
- `POST /api/v1/peers/knowledge/copy` takes an artifact's `ref`,
  `includeHtml: true` and an optional `title`. It returns the original `ref`
  and the new private `artifact`.

On the sharing Sunport, the item's owner uses
`GET /api/v1/megabrain/shares?ref=ITEM_REF` to check eligible `bindings`.
To change access, `PUT /api/v1/megabrain/shares` takes `ref`, `bindingId`
and `shared`. Granting access to a published artifact also requires
`includeHtml: true`. Check the binding and the full HTML before granting.

## Keep oo current

Each Sunport serves its own CLI under `/cli/`. `oo` and `oo --version` report
when the Sunport serves a newer version. `oo update` installs a newer version
and keeps a newer local CLI when the Sunport serves an older one. A managed
agent's CLI updates with the Sunport release.

## Transport and errors

The CLI sends requests only to the selected Sunport origin and never follows
redirects. While an update restarts the Sunport's API, `/api/*` answers `503`
with `updating` (`sunport_unavailable` when no update runs) and `Retry-After`.
`oo` sends a read, or a write with an idempotency key (`oo chat send` always
has one), again for about 30 seconds, and never another mutation. If it still
answers `updating`, tell the person the Sunport is updating and try again in
a minute. HTTP is accepted only for loopback development. A configured agent
credential takes precedence over saved human logins; a missing managed file
never falls back to another identity.

Errors include safe HTTP status and API details on stderr. Inspect the target
and current state after an ambiguous timeout before resubmitting work. Exit
codes are 0 for success, 1 for API/remote failure, 2 for local input/configuration,
3 when a change waits for a person (`approval_required`,
`confirmation_required`, or a VM command's `vm_access_requested`; nothing
ran), 124 for a wait timeout and 130 for interruption.

A `401` whose body says `run_ended` or `run_stopped` means this run's own
OpenOrange access ended with the run, as it does for a subagent or background
command still going after its turn. `oo` gives `run_ended` itself, sending
nothing, when the credential file its runtime named for the run is gone. Tell
the person what didn't get done. In the ended run, avoid retries, sign-in or
switching identities. After `run_ended`, the next turn in this chat can start
with a person's message or a helper or background command finishing. The
new turn has its own access and can use its tools as usual. After
`run_stopped`, the person can send another message to start a new run.

Until every Sunport runs the Sunport and Clem renames, a key's answers on a path
without a new name (`sunports`, `clem-actions`) still give keys, values and error
codes under their old names, such as the old word in place of `clem` and `sunport`;
the names this guide gives are what new paths and the dashboard see.

## Approval audit diagnostics

A person using their own administrator credential and `audit.read` can read
`GET /api/v1/audit-events`. The reader is on by default; the host administrator
turns it off with `OPENORANGE_AUDIT_EVENTS_ENABLED=off` in the Sunport's `.env`,
then updates or recreates the stack, and updates keep it off. Member and agent credentials are refused even
with `audit.read`; delegated administrator context does not elevate agents.

```bash
oo api request GET /audit-events --query 'action=approvals.%' --query since=2026-11-01T00:00:00Z --query until=2026-11-02T00:00:00Z --query limit=100
```

Both bounds are required ISO timestamps with offsets. The start is inclusive,
the end exclusive, with a maximum seven-day window and 1-500 rows per page.
Pass the returned opaque `cursor` with the same filters to continue. Rows are
newest first, ordered by timestamp and ID, and every successful page read is
audited before returning. Invalid queries return 400; the view turned off returns
409 `audit_events_disabled`.

It accepts `approvals.%`, `approvals.notification_started`, or
`approvals.notification_finished`, not arbitrary audit actions. It returns ID,
action, actor type/ID, target type/ID, source and UTC creation timestamp. Of
the metadata, only a boolean `reached` on notification completion is shown;
other metadata is `{}`. Payloads, messages, card text, destinations and
credentials are never returned.


### Side bots

Submit `agents.side-bot-add` to `POST /api/v1/jobs` with `botId`, `suffix` and
the exact `model` alias. Submit `agents.side-bot-remove` with `botId` and
`suffix`. The `agents.side-bots` job family also accepts the `add` and
`remove` actions with those parameters. Both require `agents.update` and
`jobs.create` on the main agent.
Unsupported runtimes and placements return `409 side_bots_unsupported`.
Managed OpenClaw and Hermes VMs have no side-bot count limit. Read the job by
ID to see the applied result. A successful Hermes add can include
`result.memory_warning` with `available_gib` (null if unavailable) and
`estimated_per_side_bot_gib` (a rough estimate for an active side bot).
If the add ran through a Clem change request, its outcome includes the
advisory in the MCP `check_change_request` response.

Use the public side-bot ID as `agent_id` when creating or listing chat
threads. Responses identify the main agent in `agent_id` and the side bot in
`side_bot_id`. Starting a chat with a removed ID returns 404. Existing
conversations remain readable and refusals to continue them use
`side_bot_unavailable`.

### Compute allowance notifications

`oo billing allowance-notifications` reads the notification preference and a
pending change. `oo billing allowance-notifications --set notify` enables email
at 80% and 100%; `--set off` disables it. These call
`GET/PUT /api/v1/team-balance/allowance-notifications` (`billing.read` to read,
`billing.write` plus administrator role to change). PUT accepts only
`{"overAllowance":"off"}` or `{"overAllowance":"notify"}` and returns 202
while the host carries the choice to OpenOrange. When unavailable, OpenOrange
answers `allowance_notifications_unavailable` (409) rather than promising a
change.

The Billing page offers the same control after the enrolled host receives the
feature's availability. Emails are notification-only: crossing an allowance
does not stop VM or website traffic, add overage charges, or require an extra
egress purchase. Global plan allowances do not change.
