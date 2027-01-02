# Models, configuration, and usage

A **served alias** is the model name you can use on the Sunport. Your access,
the agent's default model, and the model selected in your chat determine
what you can use there.

## Model calls outside an agent's key

Run `oo agents models AGENT --outside-key` for a managed OpenClaw VM agent.
The report lists explicitly configured model references with another provider
prefix, including gateway defaults, side-bot roles and schedule overrides.
It reads the gateway live and needs `agents.read`, `models.read` and
`models.write` on the agent. Pipe the output for the API document. The
dashboard shows the same report under Agents › the agent › Models.

An administrator can move references from a provider added on that VM to the
same model on the bot's own key. Preview first, then pass the exact revision.
The preview shows every edit, any model the key cannot use, and any unused
provider the apply will remove. A move creates a checkpoint on that VM.

```bash
oo agents models AGENT --preview-move
oo agents models AGENT --move-to-own-key REVISION
oo agents models AGENT --rollback-move CHECKPOINT
```

Moving and rolling back ask for confirmation. For a non-interactive call,
pass `--yes` once the person has confirmed the change.

A chat whose model was picked by hand keeps that model across `/new` and never
falls back. If it uses a provider the move takes away, or one the gateway no
longer has, the move points it at the same model on the bot's own key; the
preview lists it by its session key. A chat whose agent may use that model only
once the move updates its allowlist moves on the next preview. A rollback
returns such a chat only to a provider the restored configuration still has.
A gateway whose model picks apply to the whole agent or gateway, not one chat,
refuses moving chats.

The move and rollback check both the gateway config and affected schedules.
If the operation finds a conflicting edit, the result names the affected
configuration or schedule. A new preview shows the live state and any
checkpoint available for recovery.

## Which models the Sunport serves

The dashboard **Models** page shows models and past usage. A past call
alone does not mean a model is still available.

When explaining a model to someone, use the product name or the name shown on
**Models**. Keep the exact alias for tool inputs and saved choices.

Use the list for the caller and task.

- With `models.read` on the Sunport, `oo models list` returns `served_models`
  under your personal model limits. If model access is disabled or the caller
  has no personal identity, that list is empty. Use `name` for display and
  `model_name` as the exact alias. Check `mode` before choosing a model for
  chat, images or another task. A missing mode is `null`. Where known,
  `tool_calling` says whether the model supports tools. The `models` array contains
  models added here, with `model_id` for updates and deletion. Built-in pools
  and routers also have their own lists, `builtin_pools` and `routers`.
- For one model key, use `GET /v1/models` in the OpenAI-compatible client
  configured with that key. A key may have tighter limits than your sign-in.
  Keep the key out of command arguments.
- For a new chat, use `oo chat models --agent AGENT --available true`.
  For an existing chat, use `oo chat models THREAD_ID --available true`.
  Choose an `alias` from that response for `oo chat send --model ALIAS`.
  Omit the filter to see unavailable choices and their reasons.

An agent denied the Sunport-wide list can get its own view from
`oo models list` if it may read its configuration. A `note` identifies this
view. Here `models` holds chat aliases and `media` holds image and video
aliases. Check `access` and `allowedModels` in `oo agents models self` before
calling a model. If both reads are refused, ask the Sunport's owner or
an administrator. The examples here write a served alias as `MODEL`.

```bash
oo models catalog --query q=sonnet          # the provider models a model can be made from
oo models create --json @model.json         # add a model or routing pool, as Add model does
oo models update MODEL_ID --json @change.json
oo models delete MODEL_ID
oo models health MODEL
oo models usage --query range=current_week  # each model's requests, tokens and spend
oo models usage --mine                      # your own requests and spend on each model
```

`oo models create`, `update` and `delete` add, change and remove a model or a
routing pool from the API's JSON (`models.write`); `oo api route POST
/api/v1/models` shows the body.
With `models.write` you can use a saved key for a supported model in its
provider's catalog. A saved OpenAI-compatible address also supports custom
model names. Sending connection settings for a model requires
`credentials.manage` on `*`. If a route requires a key manager, ask one to
add or update the model. You can update prices and limits while keeping the
existing connection settings.

Buy credit before adding your own models or provider keys or changing their
connection settings. If `oo` returns `own_models_not_in_trial`, tell the
person to buy credit before continuing. On `trial_state_unknown`, ask them
to try again in a minute. Existing models still run. You can change prices
and other details, replace a saved secret, or delete a model or key.
When rotating a Bedrock key, send the new access key ID and secret access key
together. Include a session token for temporary credentials.
ChatGPT plans and routing pools remain available on a free trial.

`oo models catalog` searches the catalog Add model offers, with each model's
mode, token limits and per-token prices (`models.read`). `oo models health`
checks one model through the model proxy as **Models** › **Providers** does:
how many of its endpoints answered, with their errors. It makes a real call to
the provider, which can incur usage. `oo models usage` prints the **Models**
page's ledger for a period, with what OpenOrange charged where it bills the
Sunport (`billing.read`).
`oo models usage --mine` prints the same ledger over your own requests only,
made by you or for you through an agent, as **Models** shows a member: models
allowed by your personal model limits, with their prices, context windows,
abilities, and your use and spend (`models.read`, with a person's own credential).
Models used in the selected period remain visible after access is revoked,
marked **Access disabled** (`access_allowed: false` in the JSON). An absent or
empty allowlist permits all models; a disabled personal access switch permits
none, but keeps that history. This flag describes personal model permission,
not remaining budget, trial availability or an agent's own model restrictions.
The organization-wide ledger is unchanged. Like the organization-wide
Models ledger, it excludes live voice calls and their charges: those are
billed as services.

For a listed model, `price.per_million` includes `cache_write`,
`cache_write_1h` and `reasoning_output` when the catalog prices them separately.
Each entry in `price.input_tiers` gives the input token `threshold` and
the rates for that tier. An `inclusive` tier starts at the threshold.
Apply tiers in order. A missing rate keeps the previous rate. An explicit
zero means free. A tier’s `peak_per_million` fields apply only during
the UTC hours and weekdays in `price.peak`.
For a metered model, `price.rates` lists prices by unit, including cached
text and image input where available. An `image` or `image_edit` rate with a
`resolution` (`1K`, `2K` or `4K`) and a `quality` is for one image at both; an
edit's covers its first input image, and `image_edit_input` is each further one. A music model's rate is per `song` or per
`music_minute`, a minute of the length asked for. An audio rate can include
`minimum_billable_duration_seconds` per request. Use the request record for actual spend.

When a model request fails, the Sunport tries configured fallback models in
order, skipping any model outside the person's allowlist or without room
under its cap. The request fails if no eligible model can answer.
An OpenClaw agent, or Clem, moves only to the fallbacks its owner set, in that
order, and the turn then ends with "This model is unavailable right now". One
whose fallbacks nobody set, a Hermes agent or an agent tool goes on with a
similar model whose input, cached input and output prices are the same or less,
never a dearer one, and never an uncensored one unless its own is. A model without
a price here, such as one on a person's plan, stays: the turn then ends as above.
The answer names the model that gave it. What a schedule or a heartbeat posts by
itself can't, so its run stays on its model and ends with the error, unless
somebody set fallbacks.
`oo agents models AGENT --automatic-model-switch off` stops that for one agent,
and `oo sunport automatic-model-switch --set off` for every agent, whatever its own
switch says. A change counts within a minute; `automaticModelSwitch` in
`oo agents models AGENT` shows both. Fallbacks somebody set answer either way.
A new Sunport starts with it off when `OPENORANGE_AUTOMATIC_MODEL_SWITCH=0` is set
for its installer; what an administrator chooses later counts.

A free trial includes a set of chat models, web search and memory search: the
**Models** page marks every other model **Not in trial**. A chat call to one of
those is answered by the closest model the trial includes, from the same
family where the trial has one, and the answer names the model that answered,
so an agent already set to one keeps working. While `trial.freeUses.image` in
`oo billing balance` is `1`, the trial also makes one free picture, new or
changed from one picture without a mask, whichever image model the call names:
the trial's own image model draws it, in the shape asked for (square, wide or
tall). With `0`, or without the field, it makes none: don't promise one.
Its other calls (transcription, speech, more pictures, other embeddings) are
refused with `model_not_in_trial`, and so is
creating an agent on one or moving an agent to one: `agents.create`,
`agents.create-validate` and `agents.model-update` answer `model_not_in_trial`
and queue nothing. An agent's model configuration lists them in `notInTrial`.
Buying credit, any amount, unlocks them all.

In some regions a Sunport has fewer models. The model lists, `oo` and the
Sunport's keys then name only those, with one line in the dashboard saying so,
and buying credit doesn't add others. Such a Sunport may have no model for
pictures, video or speech, and its agents search memory by words.

Some models are marked **Private** or **Anonymized** by what their provider
keeps of a request, and some **Uncensored**, as they answer without refusing.
An agent's model configuration has them in `privacy` and `uncensored`.

A runtime's own model catalog is a different fact. A runtime's configured
provider models and its model picker describe what that runtime is configured
to route, not what the Sunport serves. They can list a model the Sunport does not
serve, or miss one it does. Never present a runtime catalog as the Sunport's
model list; when the two disagree, report the difference and treat the served
list as authoritative.

Agent model policy can name a primary model and runtime-specific roles such as
fallbacks, heartbeat, or subagent models. Not every runtime implements every role.
Inspect the installed capability and observed target configuration; do not infer
a scheduler or delegation tool from a model-policy field.

## Changing an agent's models and thinking

Use an alias from `oo agents models AGENT` that the agent may call. OpenClaw can
show a qualified reference such as `openorange/openai/gpt-6-sol`. The alias
for that model is `openai/gpt-6-sol`.

For an observed internal gateway agent, find its ID or handle in the agent
directory, then use the same model command. `memberOf` identifies its parent.
A member change uses grants on the member or parent (a deny on either wins),
and keeps the parent's key and budget. Change only the requested model roles;
thinking and media changes are not available on members. Do not edit native
gateway configuration to bypass the API's permissions or compare-and-set.

`oo agents models AGENT` prints an agent's model configuration: `selection`
(each role's model and, for an OpenClaw agent, its thinking level), the chat
models the Sunport serves (`models`) and which of them the agent may call
(`access`: `all`, or `allowlist` with the list in `allowedModels`; see Running
a request on another model), the levels each one offers (`thinkingChoices`), the
shipped profiles it can start from (`presets`), whether it can be edited now
(`editable`, `reason`), its latest configuration read (`observation`: `status`,
`errorCode`, `checkedAt`, and `lastFailure`, the latest read that failed, kept
after later good ones: `status`, `errorCode`, `jobErrorCode` for a read job
that failed, `at`), and its image and video models (`media`, below).
`reason` is `model_observation_required` while a first read is still to come,
and `model_observation_failed` when the latest read failed, with its code in
`observation.errorCode`: for `config_clem_model_override`, Clem's own agent
entry sets a model or thinking level, and an administrator on the host moves it
into `agents.defaults`; then `--refresh` reads it again. With
changes it queues the dashboard's **Edit models** change, an
`agents.model-update` job:

```bash
oo agents models <agent-id>
oo agents models <agent-id> primary=MODEL primary.thinking=high subagent=MODEL
oo agents models <agent-id> preset=NAME --wait
oo agents models self primary.thinking=high
```

`self` is the key's own agent, as `oo agents directory` marks it `you`: an
agent reads its own models with it, whatever its runtime calls it. An ID that
isn't an agent's is refused with `agent_not_found`, naming the agents it might
mean.

A change takes `models.write` on the agent, which administrators hold, and
people given **Manage** or **Full access** on it. An agent's own key holds it only on
Clem in administrator mode. Without it, an agent the Sunport runs may still move
one of its own roles off a model that is failing for it: each role whose model
or level changes was on a model that failed on the agent's own key in the last
hour as unavailable (rate-limited, timed out, its provider or the Sunport's
proxy failing, or gone), no role moves onto such a model, its fallbacks and its
subagents' own change only by dropping the one its primary or its subagents move
onto, never the last one (its subagents' last one may go while the agent has
fallbacks, which then are theirs), and its image, video and other models stay as they are. A deny on the agent and its key's other limits still apply: a
chat turn whose sender is linked to nobody only reads. The answer then carries `moved` and a `note` it can relay
("Moved heartbeat from X to Y: X failed for this agent N times since HH:MM
UTC."). Any other change is refused with `permission_denied`, and one of those
people makes it under **Agents** › the agent › **Edit models**.

Name only what changes; every other role keeps its model and level. A role
moved to another model keeps its level when that model offers it, else the
nearest one it offers. OpenClaw roles are `primary` (the main model),
`heartbeat`, `subagent` and `fallbacks`. A heartbeat runs at its model's own
level, so on the primary model it takes the primary level; subagents keep a
level of their own on any model. Hermes agents take models for `primary`,
`cron` and `subagent`, without levels. `fallbacks=MODEL[@LEVEL],...` names an
OpenClaw agent's fallbacks in order, each run at the level named, else the one
it had, else its model's default (`selection.thinking.fallbacks`). Moving the heartbeat
to an existing fallback uses the fallback's level unless you name a different level.
A self-switch off a failing heartbeat can't change the backup's level. Subagents fall back as the agent
does, to its fallbacks and then its primary, unless `subagent.fallbacks=A,B`
gives them their own (`selection.subagent_fallbacks`;
`subagent.fallbacks=default` goes back). Heartbeats always fall back as the agent
does. The fallbacks you set are the only models the agent moves to when its model
is unavailable; `fallbacks=` removes them, and the agent switches models
automatically again, unless that is off. `selection` lists only those a person set. An older
Sunport release takes neither a fallback's level nor
`subagent.fallbacks`: `oo` then fails with `sunport_release_too_old`; name
fallbacks without `@LEVEL` there. Clem's subagents fall back to Clem's fallbacks and then its main model, once you set any. An agent tool (Codex, Claude, Gemini
CLI, OpenCode) takes one, `primary`, within seconds: the tasks going on keep
their model and the next ones take the new one, and chats go on meanwhile. The
change is refused before anything changes while its updates are held
(`agent_updates_held`), while an earlier update still waits for tasks to end
(`runtime_busy`), or when the agent doesn't answer (`runtime_unreachable`); try
it again then. One the Sunport manages on its owner's own server runs on its
own models until its first change (`ownModels` in what `oo agents models
<agent-id>` prints), which moves it onto the Sunport's; while it is managed,
the only way back to its own models is Stop managing. An ACP agent's models
can't be changed. `preset=NAME` starts from a shipped profile; the fallbacks it
changes count as yours. A retired model
is refused with its replacement named. The saved models and levels stay
through updates. To reset Clem's models, choose **Start from** in Clem's model
editor or run `oo agents models clem preset=NAME --wait`.

An OpenClaw agent can also use models besides its roles: `selection.also`,
each with its level, the dashboard's **Can also use**. `also=MODEL[@LEVEL],...`
replaces them, each at the level named or its model's default, and
`also=none` removes them; a change that names no `also=` keeps them. A model a
role uses isn't one of them, and one outside the agent's allowed models is
refused (`model_not_allowed`). Clem and an agent's members have none. While
its key may call one, the agent finds it under Model Aliases in its
instructions, by the model's own name (its alias after the last `/`), runs it
at its level when it switches to it, and a person may pick it in a chat with
the agent.

```bash
oo agents models <agent-id> also=MODEL@high,MODEL
oo agents models <agent-id> also=none
```

A chat app can run on a model of its own: every DM and group on it uses that
model, at its level, instead of the primary; web chat and the other apps keep
the primary. `selection.channels`, the dashboard's **Per chat app**, names them
by app (`telegram`, `slack`, `discord`, `mattermost`, `imessage`, `line`, `buzz`).
`channel.APP=MODEL[@LEVEL]` sets one, at the level named, else the level a role
on that model runs at, else its model's default; `channel.APP=default` puts the
app back on the primary; a change that names neither keeps them.

Only the apps in `chatApps` take one. OpenClaw keeps one model per app for its
whole gateway, so another agent on it would use it too: an agent with a VM of
its own has one for each app it is on, Clem has one for iMessage (the agents in
containers on its gateway can't be on iMessage), and agents on Clem's gateway,
Hermes agents and an agent's members have none. Any other is refused with
`model_chat_app_unavailable`, saying why. A model has one thinking level
wherever it runs: an app on a role's model at another level, or two apps on one
model at different levels, is refused (`model_thinking_conflict`). A heartbeat,
a schedule and a conversation someone moved to another model with `/model` keep
theirs. An older thinking setting of the agent's own (`oo agents config thinking`)
outranks every model's level, the app's too, until the next change of its
models' levels.

```bash
oo agents models self channel.imessage=MODEL@medium
oo agents models self channel.imessage=default
```

A change the agent's own runtime refuses fails with `model_config_refused`,
naming the config keys it refused, and changes nothing: choose other models.

### Running a request on another model

An agent the Sunport runs calls models through its own runtime, with a key that
reaches every model the Sunport serves, as Clem's does; its runtime lists each
served chat model that calls tools. It has no model key to give a command: `oo
models key` and `oo models exec` are a connected agent's, and refuse it with
the way below. An OpenClaw agent runs a request on another model with
`sessions_spawn` and `model` set to the name its runtime gives it:
`oo-agent-<agent-id>/<alias>` for an agent with a model key of its own (one
without, on Clem's gateway: `openorange/<alias>`). In its web chat, `/model oo-agent-<agent-id>/<alias> -s`
(the model first) moves the conversation to one. That name always works. The
bare alias works too on a Sunport that runs this release; on an older one it
reaches OpenClaw's own provider, which has no key:
`sessions_spawn` fails with "no Anthropic API key", and `/model <alias> -s`
says the model is set but the next message fails.

Every call still meets the Sunport's other limits: the limits of the person
whose chat started it (a member whose allowed models leave a model out is
refused it in their chat with the agent, and in the subagents and agents that
chat starts), the key's budget, a free trial's models, the prepaid balance,
retired models and routing pools' members. A group chat, a schedule or a
heartbeat names no person: the agent's own Allowed models bounds work started
there.

An administrator may limit an agent to some models, on the agent's page under
**Models** › **Budget** › **Allowed models**: **All models the Sunport
serves** (the default) or **Only these**.

```bash
oo agents budget <agent-id> --models MODEL,MODEL
oo agents budget <agent-id> --models all
```

`--models` sets the list and `--models all` clears it (`billing.write`); the
API takes `models`, a list or `null`, on `PUT /api/v1/bot-budgets/<agent-id>`.
The list must hold every model the agent's roles use (primary, fallbacks,
heartbeat, cron, subagent, channel and companion models), else it is refused
with `model_not_allowed` and the missing ones in `missing`. An image or video
model, or a Hermes agent's helper model, outside the list isn't used: helper
tasks run on the primary. On such an agent, Edit models and `oo agents models`
refuse a role model outside the list with `model_not_allowed` and change
nothing.

### Testing a model before switching

A switch test shows how an agent answers on another model before anything
changes. `oo agents switch-test start` replays the prompts you give (1 to 20,
each of up to 50,000 characters) twice, one after the other, each in a private
chat of yours with the agent: on the agent
as it is now (current, `baseline` in the JSON), then on the candidate model
(`candidate`). Both turns only read: the agent may read its own files and, on
OpenClaw and Hermes, the web (a Claude agent reads its files only),
changes nothing, and says in its answer what it would have done.
`show` prints both answers for each prompt. A test changes nothing about the
agent: afterwards switch with `oo agents models`, or leave it. It tests one
model, the one chats run on (`primary`), on an OpenClaw, Hermes or Claude
agent, and an agent has one running test at a time. Only the person who started
a test reads, cancels or deletes it. Its turns are paid as that person's chat
turns with the agent are, under the cap given with `--max-usd`: no further
prompt starts once the test has spent it.

A prompt is typed (`--prompt`) or picked from your own earlier messages to the
agent (`--from THREAD:MESSAGE`); both mix, in the order given, 1 to 20
together. `oo agents switch-test prompts` lists what can be picked, newest
first, at most 50: the messages you sent in your own private web chats with the
agent, unless you took the message back or it never reached the agent, each
with its `THREAD:MESSAGE`, its time, its chat's title and its first 200
characters. A group's, a shared chat's or a chat app's messages, another
agent's, a scheduled task's message, and a message without text or sent with
files are never offered. A picked prompt is asked with the talk of its chat up
to it, on both sides, without the answer it got then or anything later. Until a
turn is asked, the test keeps a reference to the message, not its text, and
reads it as that turn starts: a turn that starts once the message is gone, for
example with its chat, is `skipped` and the test goes on. A turn that was asked
keeps what it asked.

`oo agents switch-test estimate` says before a test what it may cost, and
starts nothing: it takes a start's model and prompts, without a cap. Its figure
(`usd`) covers the picked prompts whose first answer's cost the Sunport still
has on record (`priced` of `prompts`): what those answers cost, plus the same
tokens at the candidate's listed price. A typed prompt was never answered, so
it is in no figure. `candidate_price` is `listed`, `unlisted` (no price per
token is listed for the model, so there is no figure) or `own_key` (the model
runs on the Sunport's own provider key: its provider bills it, a test's cap
doesn't count it, and only the number of prompts limits the test). A test's
turns only read and start afresh, so one can cost less or more.

`--like TEST_ID`, on `start` and `estimate`, asks an earlier test's prompts
again, on another model for example: its prompts in their order, at the
option's place among `--prompt` and `--from`, a picked one as its pick and a
typed one as its text. A prompt that was asked and whose message is gone since
comes back with its text and no `from`, so it is asked again as typed. Only a
prompt whose `prompt` is `null` is left out, which `oo` says on stderr; with
none left, or more than 20 in all, it starts nothing. Once a test has ended
with at least one prompt done, and the agent's chat model is still as the test
found it, `show` ends with the command that switches the agent:
`oo agents models <agent-id> primary=MODEL`.

```bash
oo agents switch-test start <agent-id> --model MODEL --prompt "Summarize this week's tickets" --prompt "Draft the reply" --max-usd 2
oo agents switch-test prompts <agent-id>
oo agents switch-test estimate <agent-id> --model MODEL --from 6f1f8f8e-2f53-4d7b-9a43-2b1f7c9e0a11:0b9c4d1e-7a52-4c3f-8e6d-5f4a3b2c1d0e --prompt "Draft the reply"
oo agents switch-test start <agent-id> --model MODEL --from 6f1f8f8e-2f53-4d7b-9a43-2b1f7c9e0a11:0b9c4d1e-7a52-4c3f-8e6d-5f4a3b2c1d0e --prompt "Draft the reply" --max-usd 2
oo agents switch-test start <agent-id> --model MODEL --like TEST_ID --max-usd 2
oo agents switch-test list <agent-id>
oo agents switch-test show <agent-id> TEST_ID
oo agents switch-test cancel <agent-id> TEST_ID
oo agents switch-test delete <agent-id> TEST_ID
```

`MODEL` is an alias from `oo chat models --agent <agent-id>`. Each command
prints sentences, or the Sunport's JSON with `--json`. A test is `running`,
`done` or `cancelled`, and `reason` says why it ended early: `cap_reached`, or
`access_ended` when the person may no longer chat with the agent. Each side of
a prompt is `waiting`, `running`, `done` (with its `answer`, up to 32,000
characters), `failed` (its `reason` says why), `interrupted` (stopped before it
ended, for example by a restart: run the test again) or `skipped` (never
started). `spent_usd` trails the turns by a few seconds and is `null` when the
Sunport can't read it. A side's `thread_id` is the private chat its turn ran
in; once that chat is deleted it is `null`, and the prompt's text is `null`
once both are. A picked prompt's case has `from` (`thread_id`, `message_id`;
`null` for a typed one), which names the message while it is there. A prompt
that was asked and whose message is gone since keeps its text and has no
`from`: it reads as a typed prompt and can be asked again as one. A case with
`from` and a `prompt` of `null` is one whose message was gone before it was
asked, and `show` says so. A skipped prompt doesn't count in `done`. `cancel`
lets no
further prompt start; `delete` cancels a
running test and deletes its chats and answers with it, for good: `oo` asks
first, and `--yes` confirms it.

Starting a test takes chat access to the agent (`agents.chat`) and
`models.write`, signed in as a person: an agent's key or a narrower key is
refused with `user_identity_required`, and a missing permission with
`permission_denied`. It is also refused with `invalid_switch_test` (no prompt,
more than 20, an empty or too long one, or a cap that isn't above 0: it has no
`message`, and its `issues` list what is wrong),
`switch_test_prompt_not_found` (a picked message that isn't one of yours to
this agent that can be asked again: its `message` says which prompt, and no
test is made), `agent_not_found`,
`agent_not_active` (the agent is paused or being changed),
`switch_test_running` (the agent has a running test: wait for it or cancel it),
`switch_test_runtime_unsupported` (Clem, or a runtime that can't keep a turn to
reading: Codex, Gemini CLI, OpenCode, Pi, Devin, an agent on a computer, a
connected agent), and with the model picker's own codes when the candidate
can't be chosen for a chat with the agent, such as `model_alias_invalid`,
`model_selection_not_allowed` and `model_selection_not_prepared`. A test that
isn't the caller's is `switch_test_not_found`. An estimate is refused as a
start is, and with `switch_test_estimate_unavailable` while the Sunport can't
read its record of model calls: a test can still be started.

### Testing a runtime before switching

A switch test can also try another runtime: `--runtime` (`openclaw`, `hermes`
or `claude-code`, not the one the agent runs) in place of `--model`, on `start`
and `estimate` (`candidate` is `{"runtime": …}` in the JSON). The Sunport first
makes a temporary copy of the agent on a VM of its own that runs that runtime:
the agent's files, instructions and models, without its chat apps, schedules,
secrets or connections. The candidate's answers come from the copy; the agent
itself is not touched and keeps working. Prompts, `--like` and `--max-usd` work
as for a model.

The test is `preparing` until the copy is ready, and no prompt is asked before,
on either side. `show` says how far the copy is (`shadow.phase` in the JSON:
`capacity` making its VM, `models`, `workspace` copying the agent's files,
`runtime` installing the runtime, `webchat`, `registration`, or `null` before
it starts). A copy that can't be made ends the test `failed`, with `reason`
`shadow_failed` and the job's `code` and `message` in `shadow.error`: no prompt
was asked, and `show` prints the command that tries again with `--like`. The
copy and its VM are removed once the test has ended, is cancelled, is deleted
or failed and none of its turns still runs (`shadow.state` `removing`, then
`removed`); a removal that fails is retried by itself. The VM is billed as any
agent's VM for the time it exists. `shadow.changed_while_copied` is true when
the agent's files changed while they were copied, so the copy may mix older and
newer files; `show` says so, and the test goes on. `baseline.runtime` is the
agent's runtime when the test started, and `show` prints it as the current
runtime; `baseline_changed` is also true once the agent runs another runtime.

For a runtime, `estimate`'s `usd` counts the candidate's answers at the price
of the agent's own model, which the copy runs on, and `vm.create_seconds` says
when the test's VM answers after the test starts, as measured on agent VMs made
before: the `median` and the time 9 in 10 answer within (`nine_in_ten`).
Installing the runtime and copying the agent's files come on top and have no
figure. Once a runtime test has ended with a prompt done, and the agent is as
the test found it, `show` ends with the command that switches the agent:
`oo agents runtime set <agent-id> RUNTIME --apply`, which without `--apply`
only prints the plan ([agent-workflows](agent-workflows.md)).

```bash
oo agents switch-test estimate <agent-id> --runtime hermes --prompt "Summarize this week's tickets"
oo agents switch-test start <agent-id> --runtime hermes --prompt "Summarize this week's tickets" --max-usd 2
```

A runtime test takes `agents.update` on the agent in place of `models.write`.
Besides a model test's refusals, it is refused with `switch_test_same_runtime`
(the agent already runs that runtime) and `switch_test_workspace_per_person`
(the agent has a workspace per person).

### Image and video models

Agents make images and videos with the Sunport's default models, as far as the
Sunport serves them. `media` in the configuration says
what the agent uses now (`current`), the kinds it may have models of its own for
(`roles`), each kind's served models (`models`), the Sunport's defaults
(`defaults`) and the kinds a person chose (`chosen`).

```bash
oo agents models <agent-id> image=MODEL video=MODEL
oo agents models <agent-id> image=MODEL image.fallbacks=MODEL
oo agents models <agent-id> image=default
```

`image=MODEL` makes the agent try that image model first, then its other image
models; `image.fallbacks=A,B` names them instead. `video=MODEL` sets its one
video model: a video is charged once it starts, so an agent never tries a
second one. `KIND=default` puts the agent back on the Sunport's defaults,
which can change as better models come. Name only models from `media.models`:
an image or video model the Sunport doesn't serve is refused with
`media_model_not_served`. An agent limited to some models (above) uses only
the image and video models in its list. A choice stays through updates and
refreshes.

The Grok Imagine Video models (1.5 Lite, the Sunport's default, 1.5 and the
first one) also animate one still image, as the video's first frame: give the
agent the image (a file, not a link) and say what should move. The video keeps
the image's shape, at 720p. An OpenClaw agent animates an image it is making in the same request: it
waits for the image with `wait_for_image` and gives its file to the video.

If `media.models` lists Gemini Omni 1.2 Flash, choose it with
`oo agents models <agent-id> video=gemini/gemini-omni-1.2-flash`. To switch
an agent that still uses Omni 1.1, select 1.2 explicitly.

Omni 1.2 makes a video with audio: from a text prompt in 720p or 1080p, or from
one still image as its first frame in 720p, landscape or portrait as the image
is. An agent can ask for 3, 4, 5, 6, 8, 10, 12 or 15 seconds, and the clip is
exactly that long; without a length it is 3. You pay for the seconds it makes at
the rate on **Models** and in `oo models usage`; a second of 1080p has its own,
higher rate. A failed video costs nothing.

To see the image, video and music models the Sunport serves now:

- `media.models` in the configuration has the image and video models, and
  `oo models list` the music ones (mode `music_generation`).
- Clem and OpenClaw agents list them in a chat, with the lengths each video and
  song can have: ask which ones they can use (`action=list` of `image_generate`,
  `video_generate` or `music_generate`). They name one as `openorange/MODEL`.
  An image model listed with `modes=generate` only makes new pictures: use
  another to change one.
  A new model is there for Clem and the
  agents on Clem's gateway as soon as the Sunport serves it, for an agent on a VM
  from its next update.

An agent on a VM that is limited to some models lists only those. One on Clem's
gateway sees Clem's list: a model outside its own is refused, and costs nothing.

Every video model takes a text prompt, and most also take one still image as the
video's first frame: an image is refused if the model takes none. Where the
Sunport offers it, Seedance 2.6 and its Flash also take, at the same price:

- a first and a last frame: the video moves from one to the other;
- up to 9 reference images of what the video shows, such as a person's drawing, a
  product or a place. They don't become frames, so the video has the size you ask
  for. Name one in the prompt by its place: `@Image 1`.

It is frames or references, never both in one video. An agent says what each
image is for with `imageRoles`; without them one image is the first frame, two
are the first and the last, and more are references. Another model refuses such a
video before anything is charged, and names the ones the agent can use instead,
if there are any. Seedance takes no picture that shows a real person's face.

With no length asked for, a model makes its shortest video, except Wan 3.0, which
makes 5 seconds. Another length becomes the nearest the model makes.

A video is 720p unless its size is nearer to 1080p, `1920x1080` or `1080x1920`,
which costs more a second. A video that starts from an image is 720p. A model
that makes no 720p has its own default size, and animates an image at the
smallest resolution it makes. Seedance and Wan videos have sound; LongCat's are silent, and one can run
a few seconds longer than asked at the price of the length asked for. A video can
take several minutes to make, LongCat's about ten.

OpenClaw agents and Clem also make songs and sound effects in a chat, where
`oo models list` has a model whose mode is `music_generation`. Say what to make
and how long it should be. Clem and agents on a VM use the Sunport's default
model, Lyria 4 at first; name another if it matters: a sound effect of 1 to 30
seconds is `elevenlabs/eleven_text_to_sound_v3` (5 seconds if you don't say),
and a song under 45 seconds is `elevenlabs/music_v2_5` (60 seconds if you don't
say). You get an MP3 made by AI. Each request makes and charges for one, and
counts toward the limits of the person who asked. If it fails, the agent doesn't
try another model by itself.

An agent on a VM, and Clem, have their own image and video models. Agents on
Clem's gateway use Clem's, so a change there is a change to Clem's
(`oo agents models self`); asking for theirs is refused with
`model_media_unsupported`. Hermes agents make images, not videos.

### Speech

A model whose `mode` is `audio_speech` reads a text aloud on `POST
/v1/audio/speech`. Each model has voices and formats of its own, and refuses
another voice or format with 400, uncharged. Most answer in MP3. Some make WAV
and no MP3: ask those for `"response_format": "wav"`.

**API** › **Examples** has the request in curl, Python and JavaScript.

### Music and sound effects

A model whose `mode` is `music_generation` makes a song or a sound effect.
Call it with a model key on `POST /v1/audio/speech`, as a speech model but
without a voice. The answer is an MP3 file, made by AI.

| Field | What it says |
| --- | --- |
| `input` | What to make: the style, mood and instruments, or the sound |
| `seconds` | How long it should be |
| `lyrics` | The words to sing, for a song |
| `instrumental` | `true` for a song without singing |

`oo models list` shows which of these the Sunport serves:

| Model | Makes | `seconds` |
| --- | --- | --- |
| Lyria 4 (`gemini/lyria-4`) | songs of about 45 seconds to 5 minutes | optional, a wish rather than an exact length |
| Lyria 3.5 (`gemini/lyria-3.5`) | songs of up to about 3 minutes | optional, as above |
| ElevenLabs Music 2.5 (`elevenlabs/music_v2_5`) | songs | needed, 3 to 300 |
| ElevenLabs Sound Effects 3 (`elevenlabs/eleven_text_to_sound_v3`) | sound effects | needed, 0.5 to 30; takes no `lyrics` or `instrumental` |

The list can have more, such as Lyria 3 Pro, MiniMax Music and Sonilo Sound
Effects. For a song, `seconds` is a wish there too, and MiniMax Music 2.0 needs
`lyrics`. A sound effect needs `seconds`, in whole ones.

For a song shorter than 45 seconds, use `elevenlabs/music_v2_5`. A Lyria or
MiniMax song costs the same at any length; an ElevenLabs one costs the seconds
asked for, as every sound effect does.
A song can take several minutes, so let the client wait six. Each request
makes and charges one song: it is never tried again or passed to another
model by itself.

**API** › **Examples** has the request in curl, Python and JavaScript.

### Unfinished changes

A change that didn't finish (`lastJob` with status `failed`) may be half
applied. `oo agents models AGENT --retry` finishes it as it was asked; another
change is refused with `model_update_pending` until it does. A change refused
before anything changed leaves no `lastJob`, and so does one that can't run
again because the agent or its stored models moved on since (an update that
re-syncs Clem's models, say): the next change starts afresh.

## Configuration is not execution evidence

Desired policy expresses intent. Observed policy reports a configuration read,
not the model used by every session or a successful inference test. Failed or
unsupported observations may retain last-known values: label them as stale and
include the successful-read time when relevant. Model-default changes may apply
to new sessions while existing sessions keep their selected model.

For a model on your own Aion Labs, Entrim or NEAR AI account, look up the exact
model ID with `oo models catalog --query provider=PROVIDER`, where `PROVIDER`
is `aion-labs`, `entrim-ai` or `near-ai`. These lookups use a public list and
send no key. Check for `catalog.source` of `aion_labs`, `entrim` or `near_ai`,
`ready` or `partial` status and a matching provider and model. An installed
snapshot for these filters means the Sunport needs an update first.
A person adds their provider key privately. Entrim
bills that account and may keep a cache derived from requests for up to
seven days by default. Ask the person to check Entrim's data terms.

For any of them, `oo models create --json @model.json` takes a separate
local alias and the named credential. For example, if the person has added
an Entrim key named `entrim-main`, the file can contain

```json
{"model_name":"own-entrim-flash","route_params":{"model":"zai-org/GLM-5.3-Flash","credential_name":"entrim-main"}}
```

The Sunport saves the destination, prices and token limits with the alias.
A catalog refresh or a key rotation leaves the saved rates in place.

Before updating, use **Manage providers** → **Review rates** or compare
`oo models list` with the provider's catalog above. Match the exact
`route_params.model` to `model_key` on the same provider. A model with
`-Uncensored` or `-abliterated` in its ID is a separate listing. Compare
input, cached input and output costs per token in `route_params` and the two
token limits in `model_info`. The dashboard shows costs per million tokens.

To apply current settings, put `{"route_params":{}}` in `change.json`.
Run `oo models update MODEL_ID --json @change.json` with the
`model_id` in the `models` array from `oo models list`.
The server checks the latest quote for the model on that route at save time.
The empty patch keeps its model and credential. Check the result with
`oo models list`.

`model_catalog_unavailable` leaves the route unchanged. If another writer
holds the route (`model_busy`), read it again before deciding whether to retry.
If the reply times out, the write may have succeeded. Check the saved model,
rates and limits first.

In **Models** → **Providers** → **Add model**, choose **Own address**, a saved key
or a provider. The person enters any new key. Use **Check** for an optional
provider call and **Add model** to save. Avoid sharing keys in chat.

`oo models create --json @FILE` takes `model_name` and `provider_model` as the
provider lists it, and either `credential_name` or a `credential` object with
`credential_name`, `provider`, `credential_values` and optional `description`.
The command saves the new key and model together. The existing `route_params`
form still works. To set a model's price, include `pricing` with
`input_cost_per_token` and `output_cost_per_token`, in USD per token. Creating a model needs `models.write`. Saving a new key
also needs `credentials.manage`.

`oo models check --json @FILE` accepts `provider_model` and `credential_name`,
or `provider_model`, `provider` and `credential_values`. Include `mode` for
a non-chat model. It makes one provider call and prints a result code.
For a provider model whose price OpenOrange does not know, **Check** and
**Add model** warn that chats need a price. The CLI writes the warning to
stderr and keeps the response on stdout. Example responses:

```json
{"result": "working", "price_required": true}
```

```json
{"model_name": "my-model", "price_required": true}
```

Include `pricing` in the check or create request if you know the price.
If you already created the model, find its `model_id` with `oo models list`
and run `oo models update MODEL_ID --json @price.json`. Prices are in dollars per
token, as your provider lists them:

```json
{"route_params": {"input_cost_per_token": INPUT_PRICE, "output_cost_per_token": OUTPUT_PRICE}}
```

`oo models offered --json @FILE` lists catalog models for a saved
`credential_name`. A saved key for your own server may return an empty list.
Use the exact model name from that server. To ask a server directly, give
`credential_values` with `api_base` and `api_key`. Both commands accept `@-`
for stdin. They need `models.write`, plus `credentials.manage` when sending
new key values or adding models that require a key manager. For a saved key,
the list shows models you have permission to add. If the API requires a key
manager, ask someone who manages provider keys to add the model.

`oo models providers` separately adds, lists, rotates and removes keys.
It shows only masked hints. A
ChatGPT plan (`--provider chatgpt`) takes no values: each person connects
their own with `oo models providers connect NAME`, which prints OpenAI's page
and a code for them to enter, and it then answers only their own calls. An
agent's key can't connect one; ask the person. The
owner of an agent people created may configure its harness itself, such as
plugins, a provider on their own key or a model's context window: refreshes
keep those changes, and OpenOrange keeps its protected keys. Clem's own config
stays OpenOrange's, but for a model's chat limit (`contextTokens`) set there.

## Reading usage without inventing prices

Use the account's Billing page for actual charges. A request's usage estimate,
a current catalog price and a customer charge are different records. Missing
usage or charges must not be described as free usage or filled with an
estimated price presented as fact.

Explain the record's time range, agent, attributed user where available, model,
token/cache quantities, and accounting status. Attribution can distinguish the
human owner from the executing agent/key and the external conversation peer;
do not assume they are the same actor. Avoid exposing another user's prompts or
responses while investigating totals. `oo requests list` and `oo export charges`
read the same records the dashboard shows, and `oo requests get REQUEST_ID`
one request, as its page does.

```bash
oo billing balance
oo billing charges --query range=current_month
oo billing charges --summary
oo billing usage
oo billing estimate --query range=current_week
oo requests failed --query range=today
oo requests content REQUEST_ID
oo observability requests --query range=current_week
oo observability services --from 2026-09-01 --to 2026-09-30
```

`oo billing balance` prints what the Billing page shows: the balance, this
month's OpenOrange usage by day, model and service meter, a free trial's
credit and next top-up, the latest top-ups and the low-balance alert. Every
amount is in US dollars, in a field ending in `Usd` (`balanceUsd`,
`usageUsd`, `belowUsd`). `balance` is `null` where OpenOrange doesn't bill the
Sunport. `billingMode` is `postpaid` for an organization that is billed
afterwards: a balance below zero is what it owes, and one above zero is credit
it has left. An organization that prepays has no `billingMode`.

**Compute allowance.** On a paid Sunport, `computeAllowance` shows this UTC month's use (`usage`) against the
allowance included with each Sunport (`allowance`): busy vCPU-hours, egress in decimal GB and burst vCPU-hours
(`burstVcpuHours`: CPU a VM uses above its size's baseline).
- **Going over changes nothing:** the Sunport's VMs, agents and hosted websites keep working at full speed. Nothing
  is throttled or blocked, no overage is charged, and there is no extra allowance to buy.
- **`overAllowance` is only an email setting:** `off` sends no allowance emails; `notify` emails administrators at
  80% and 100% (`oo billing allowance-notifications`). It is not a cap and not an overage switch.
- **What `egressGb` counts:** every byte the Sunport's agent and service VMs send, as their network interface
  counts it, to any destination, the Sunport itself included. The Sunport's own server isn't counted: it runs
  OpenOrange's service, its nightly backup upload included, and passes on what the Sunport's sites send from its VMs,
  which they count already. What Clem and any agent in the Sunport's containers send leaves through that server, so
  it isn't counted either.
- **Which machine used what:** `machines` lists each one's share of the month: `kind` (`agent`, `service`,
  `sunport` for the Sunport's own server, or `vm`), `name` (the agent's ID or the service VM's name; null for the
  Sunport's server and for a VM since removed), the three meters, and `countsEgress` (false only for the Sunport's
  own server). `usage` is their sum. Billing shows the same rows under the allowance.

`oo billing charges` lists what OpenOrange charged for calls, each with the
request it matches, or with `--summary` the period's totals by line, model and day.
Both add `servicesThisMonth`: what GPU machines, web search, backups and other
services were charged this UTC month, whatever the period. `gpu-hours` is a GPU
machine's running time and `gpu-traffic` its traffic, each with the
`environmentId` it was rented as. They appear a few minutes after the machine
is up, traffic last. The CSV export has no services.
`oo billing usage` lists the usage by source: the requests on keys that
are neither an agent's nor a registered API key, under the Sunport service
whose keys they are (Clem and the rest), with what
OpenOrange charged where it bills the Sunport (`charged`) and the model
proxy's estimate elsewhere (`spend`). `oo billing estimate` prints that
estimate for the period, split by key type and day, where OpenOrange
doesn't bill the Sunport; where it does, it is refused.
All four need `billing.read`. `oo requests failed` lists the failed calls with the
model proxy's error class and status code (`requests.read`), plus the recorded
`origin`, `normalized` classification, model response status (`upstream_status`), rate-limit category and
dimension, scope, configured limit and observed or remaining measurement, budget
limit/spend, `retry_after_seconds`, and retry counters. Missing facts stay `null`;
`kind: unknown` means classification was not recorded, not a proxy-origin failure.
When the proxy records a refusal, `error.refusal` names it. A direct model API
call stopped by its per-model cap returns HTTP 400 with the `budget_exceeded`
refusal. An empty balance has kind `billing` and no retry delay. A busy model
has kind `model_capacity` and refusal `model_capacity_reached`, or
`model_limit_reached` when its only supplier's plan is used up.
Encrypted logs keep only validated content-free diagnostics, never the provider
message or traceback in plaintext. Older rows are not decrypted or rewritten.
`attempted_retries` and `max_retries` describe one model group; `attempt_count` is
request-wide only when the producer measured it, never inferred by adding one to
a group's retry count. MCP `request_failures` reads the same list with the same
period/filter/page inputs and `requests.read` permission. Its protocol entry is
advanced; this does not enable the OpenOrange app's hosted relay or expand
connected-agent grants.
`oo requests content REQUEST_ID` opens one request's content as its page does,
content kept as it was or encrypted with the Sunport's own key, or moved to the
Sunport's request archive, which the Sunport reads back, and records each view
with a receipt; content encrypted with a key the customer holds opens
only on the request's page. Open content only for the request the person asked
about. `oo observability` prints the Observability page: request health and
prompt caching (`sunport.read`), the calls agents make to services such as web
search (`billing.read`), and the reliability snapshot.

```bash
oo billing alert --below 25
oo billing alert --off
oo billing top-up
```

`oo billing alert` shows or sets the low-balance threshold in US dollars.
On paid prepaid teams, OpenOrange emails the owner and billing admins when
the balance falls below the team's highest configured threshold. Trial teams
keep their existing notifications. `--off` and `--default` clear the custom
threshold for this Sunport. Billing still shows OpenOrange's own warning below
20% of the last top-up when no custom threshold is set. `oo billing top-up` asks
OpenOrange for a free trial's next top-up once its balance is used up, its
cooldown has passed, it has one left and the trial hasn't ended
(`top_up_not_available` otherwise; in `oo billing balance`, `trial.topUpsLeft`
says how many, `null` without a limit, and `trial.endsAt` when the trial ends,
`null` without an end date). The request travels
with the Sunport's next heartbeat, and `oo billing balance` shows it as
`pendingTopUp`, then OpenOrange's answer as `trial.topUp`. Both need
`billing.write` and are an administrator's, as on Billing (`admin_required`).
With no free top-up left, a Sunport from sign-up buys more credit by card in
the OpenOrange app.

Which agents or keys a person's requests went to: `oo people get PERSON_ID`
lists them for this month under `usage.byKey`, most requests first. Each has
the key's alias (an agent's key is named by the agent's ID; `null` for requests
without a key), its requests, the last one (`lastSeen`) and what they cost. The
requests themselves are in `oo requests list --query userId=USAGE_ID`, one
usage ID from the person's `usageIds` at a time, where each row names its
`key_alias` and the agent runtime that sent it (`runtime_agent_id`). With
`keyAliasMode=contains`, `keyAlias` searches as the Requests page's search box
does: all of a person's requests by their name or email at once, or an agent's
or API key's by its name.

```bash
oo people get PERSON_ID
oo api request GET /people/PERSON_ID --query range=today
oo requests list --query userId=mattermost:USER_ID --query keyAlias=AGENT_ID
oo requests list --query keyAlias="PERSON NAME" --query keyAliasMode=contains
```

An agent reads its own spend with `oo me usage`: this month and last month, or
one period of at most 93 days with `--from` and `--to`. Its total is what the
Requests page shows for its keys. Where OpenOrange bills the Sunport, that is
what it charged; the requests the page shows with
a `~$` estimate instead are counted apart (`estimated`): audio and image calls,
whose charges can't be matched to them, and calls from the last hour whose
charge isn't in yet (`notChargedYet`). Elsewhere it is the model proxy's
estimate (`source: estimate`). It also lists the spend by model, its model
key's limit (`limit`; `null` without one; its `models` say "all models the
Sunport serves" when it lists none), and its latest failed calls by model
and the same content-free error diagnostics and retry measurements, never their
text or another person's task/session attribution. It never splits
the spend by who asked. To keep an agent's spend to administrators, deny it
`billing.read`; `oo me` still works.

```bash
oo me usage
oo me usage --from 2026-08-01 --to 2026-08-31
```

Use actual retained usage and authorized billing views for amounts. Do not
promise fixed model prices, savings, unlimited use, or billing completeness.
Configuration checks and end-to-end model tests are different: the latter can
incur usage, so confirm a billed probe with the person first.

## The monthly server budget

The server budget tracks agent VMs, service VMs, volumes, grown disks, the
Sunport's own edge gateways, backups and snapshots in USD per month, and its
own server once compute is charged. A reply with `priceBasis: "charged"`
uses the team's charged prices, including priced OpenOrange capacity. With
`enforced: false`, the default only warns. A set budget is a limit, as is
the default when the field is absent. If OpenOrange refuses a VM, backup or
snapshot with `server_budget_limit`, pass on its sentence.
`server_budget_unavailable` means OpenOrange cannot currently read the
prices it needs for the check.

```sh
oo billing server-budget             # the budget, this month so far and by its end, each server
oo billing server-budget --set 250   # a person with billing.write; reaches OpenOrange within a minute
oo billing server-budget --default   # back to the plan's default
```

Only a person changes it, signed in as themselves: an agent's key is refused
with `user_credential_required`, whatever its grants, so an agent never lifts
the limit that holds it. Clem changes it as the
administrator who asks it in web chat, and raising it waits for an
administrator's click. On a free trial, the API refuses `--set` and `--default`
with `server_budget_trial_locked`. Tell the person that buying credit lets them
set their own budget. On other plans, if refused, tell the person they can
raise the budget in Settings › Billing.

## Who pays for project chats

A Sunport administrator can run `oo agents update AGENT --billing agent` so
the agent's chats count toward its own budget. A budget is optional. Project
agents work for the team. Both choices draw from the same Sunport balance. Project chat costs appear on
one budget line, and personal limits stay available for personal work.
`oo agents update AGENT --billing person` restores people's spending caps for
new calls. People keep their model access restrictions, and reviews of past
usage still show who paid. The Sunport audits each change.

The API reads the setting with `GET /api/v1/agents/{botId}/billing` and sets it
with `PUT /api/v1/agents/{botId}/billing` and `{"agent_pays":true}` or
`{"agent_pays":false}`.
