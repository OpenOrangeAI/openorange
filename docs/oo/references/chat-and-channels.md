# Chat and channels

Web Chat lets an authorized user talk to an agent.
`oo chat` uses the same conversations from the CLI: create one with an agent,
send messages and attachments, follow its events as they happen, stop a reply,
download files and answer an agent's approval questions. External channels have
separate setup and access controls. A listed agent is not a successful
conversation test. Do not assume web and
external-channel readiness are identical.

If chat returns `507 chat_storage_full`, the Sunport's database could not write
because its disk is full. Ask a Sunport administrator to free disk space, then
retry the message. A message refused during admission is not saved or sent to
the agent; do not treat the error as an accepted turn.

For an OpenClaw reply, read `content_json.attachments[].delivery_state` in
`oo chat get THREAD_ID`. A file confirmed at delivery has state `available`.
If the runtime confirms the file is missing, it has state `not_delivered`
and its chat file route returns `404 chat_file_unavailable`. A reply can omit
the state when the runtime could not confirm the source at delivery.
A file with `mentioned: true` is one the answer only names by its path. The
agent didn't send it.
For files in progress updates, read `payload.files` on `assistant_delta`
events from `oo chat follow THREAD_ID`. Download by file ID as for a final reply.
OpenClaw progress files use the original path named in the progress update.
A run can report `failureKind: reply_saved` when interrupted after producing
an answer. The failure event's summary says whether the reply was recovered.

## Access is layered

Dashboard account access, permission to use an agent, external-channel identity,
and runtime pairing or allowlists are distinct controls. A channel provider's
user ID is not automatically the same identity as a dashboard login.

Channel allowlists and pairing grants are separate access controls. Inspect the
selected agent's supported channels and access settings before
explaining which control is blocking a sender: `oo agents people AGENT_ID`
says who can use it, how far their chat accounts are synced to its
messengers (`oo agents sync`) and the level each account carries there
(`runtime_level`: `owner` while the runtime holds it so, or `user`), and `oo agents pairing list AGENT_ID CHANNEL`
shows the requests waiting on one channel; `oo people requests list` shows
the people who asked an agent's bot for access with the link it sent them.
The Sunport's administrators are on every agent's lists by their role, at owner
level, once they link a chat account.

OpenOrange supports Telegram, Mattermost, Slack, Discord, LINE, Buzz, iMessage
and Microsoft Teams, and each person's own WeChat. An OpenClaw agent takes LINE,
Buzz and iMessage only on a VM of its own, and a Hermes agent takes no Buzz
([agent-workflows](agent-workflows.md)). An owner may connect
any other chat app the agent's runtime supports with the runtime's own setup
(OpenClaw's WhatsApp or Signal, Hermes' email or a webhook route, say): there a
managed agent only chats, whoever writes and at any level. No tool runs there,
OpenOrange's included, nor a runtime command but OpenClaw's `/new` and `/reset`
or Hermes' `/help`, `/whoami` and `/start` (on OpenClaw, a message that starts
with a slash counts as one, also after a `[tag]` or whatever comes before a
colon on its first line), and whoever the runtime's pairing lets in still
only chats. OpenClaw runs its own `/stop` and `/approve` there
before OpenOrange's checks, and its plain words for stop ("stop", "abort" and
the like); a managed agent waits on no approval unless someone with
`hosts.vm.admin` turns exec approvals on or adds a plugin that asks for them.
On its owner's own server an agent's chat apps keep the runtime's own rules.

Groups and channels are one more layer. An OpenClaw agent's bot answers only
direct messages until its channel's Groups switch is on (**Channels**,
or `oo agents channels groups AGENT CHANNEL on`); then it answers the same
people where its bot is a member, when they mention it, and everyone there
reads the answer. The switch starts on for a Buzz bot, which has no direct
messages, and for a Mattermost bot the Sunport makes. Someone who isn't on the
channel's list gets no answer in a
group either, unless its Mattermost groups were explicitly opened (below).
A Hermes agent answers its people in groups without a switch, but not on LINE
or iMessage, where it takes direct messages only.

Telegram starts every bot in privacy mode, where it sees only replies to its
own messages and commands in a group, not mentions. In BotFather, send
`/setprivacy`, choose the bot and **Disable**, then remove the bot from each
group and add it back so the change applies, or make it a group admin.

`oo agents channels open AGENT mattermost dms|groups on|off` opens or closes a
managed OpenClaw VM agent's Mattermost messages to everyone on that server.
It requires `agents.access` and `jobs.create` and asks for confirmation in
either direction (`--yes` only after the person confirmed). The manifest
preserves the choice across refreshes and resets. Closing DMs restores the
allowlist, or disables them when empty; closing groups restores its Groups
switch's people. Adding or removing people keeps it open. This changes message
admission only: unlinked senders get no tools, and group tool access still
follows trust settings. Release an update hold before changing it. Clem and
other runtimes or chat apps cannot be opened by this command.

For an OpenClaw agent, a Mattermost allowlist entry added by hand or an unrevoked
pairing approval also permits ordinary work in that sender's own DM once
Mattermost confirms they typed the post, without a dashboard level. This is
not an owner or dashboard grant: OpenClaw owner-only tools, `sessions_spawn`
(which hands owner authority to its child), and the plugin's
Sunport tools (schedules, agent messaging, API and keys/secrets) stay refused.
Entries added by the dashboard-holder messenger sync do not count, even while
their removal is pending; those senders need a current dashboard level or
separate pairing admission. An open policy alone grants none. Groups and other
channels keep their rules. Unlinked named senders still get Clem's connect
link offer, including on Hermes and older plugins that ignore `dmAccess`.

Clem's own bots have their Groups switch on Clem's own page (**Agents** →
**Clem** → **Channels**).
In those groups, and in a web group chat, Clem reads only its rules and the
Sunport's instructions for it, whoever writes, an administrator too: never what
it keeps about people or from other chats. Ask private things in a direct message.
An administrator can trust one of those groups too (**Trusted groups** there, or
`oo clem bots trust CHANNEL GROUP on`): Clem then acts as them for whoever writes
there, as in their own direct message with Clem, and reads all it keeps.

A group of an OpenClaw VM agent's that an administrator trusted (**Trusted
groups** under the switch, or `oo agents channels trust AGENT CHANNEL GROUP
on`) gives a turn there every tool, whoever writes, as in that administrator's
own direct message; in every other group each person's message runs as a turn
of its own, at their own level, and someone with no level gets no tools. A
Hermes agent's groups can be trusted the same way. In its other groups, and in
a topic or thread in one, a Slack group's direct message or a web group chat, it
reads only its rules and the Sunport's instructions for it, whoever writes, an
owner too: never its memory, what it knows about its user or its other
conversations, and its tools there only read. Ask private things in a direct
message.
Only an administrator trusts
one, after the warning "Everyone in this group, and any app or webhook posting
there, can make the agent act with full access, as you."; `off` takes it back,
on the next turn. Trust only a group where posting is limited to people you'd
trust with that. Turning it on is the person's decision: never trust a group for
them from a chat.

Another agent's Slack bot reaches an OpenClaw VM agent in its channels only
once an administrator trusts that bot on it (`oo agents channels trust-bot
AGENT slack BOT_USER_ID on`). Its own posts there then start turns as that
bot, which only read and run no owner commands; anything else a bot or an app
posts is refused, as before.

Each Sunport's bots are its own: their messages never pass through OpenOrange
(those of OpenOrange's own Slack app do: OpenOrange in Slack, below).
Wherever a bot is connected, the dashboard guides making it. **Create the Slack
app** opens Slack's Create dialog with the app filled in, named after the bot
(Clem, or the agent), with Socket Mode, the scopes and events for direct
messages and channels, and the Messages tab; the person installs it, copies its
bot token, generates an app-level token with `connections:write` and pastes
both. `oo clem bots slack-app` and `oo agents channels slack-app AGENT` print
the same link. Where OpenOrange's own Slack app is offered, choosing Slack
in the dashboard shows it first, with **Add to Slack** for an administrator or
**Link my Slack** once it's added; the bot's own app is under **Or give NAME its own Slack app**. **Open
BotFather** makes a Telegram bot. **Open the Developer Portal** makes a Discord
one: under **Bot**, turn on Message Content Intent, then
reset the token and copy it. Once it's connected, the agent's page has **Add
to a server**, the link that adds the bot to a server. On an agent's page, where the Sunport has its
own Mattermost, **Make its bot on this Sunport's Mattermost** makes it in one
click, as `oo agents channels mattermost AGENT` does: the bot joins the team
the Sunport's Mattermost puts its people in and starts with its Groups switch
on, and `--channel NAME` adds each channel it should answer in. So nobody
makes a bot account or pastes a token there. Another Mattermost server, one the
Sunport cannot administer, keeps the server and token form, and the one-time
link.

That Slack app is a plain bot: Slack lists it with direct messages, and each
person's direct messages with it are one conversation. A Slack bot listed under
Apps that starts a thread for each message and forgets the earlier ones runs on
an app made with Slack's Agents & AI Apps on, as OpenClaw's own Slack manifest
makes it. OpenClaw keeps each such message as a conversation of its own for as
long as the bot runs on that app, even once the feature is off in Slack. Move
the bot to a new app: **Create the Slack app**, then give the bot its tokens
(Clem's on Clem's own page: **Channels** › **Replace the token**, then
**Switch to the new bot**; an agent's with a one-time link), and delete the old
app in Slack.

Channel credentials are managed secrets. Never request a token in chat, have a
user create a host file, or walk someone through dashboard steps they may not
take.

Asked to connect yourself to a chat app, run `oo agents channels link
<your agent id> telegram|slack|mattermost|discord|line` in that person's turn (with
`--groups` if they want you in groups too). OpenOrange looks at who is asking:

- **They may change your channels** (your owner, an administrator, or someone
  given Manage or Full access on you): they get a one-time link of their own,
  privately from Clem, or as a field in your web chat (`state` `private` or
  `field`). The link never comes back to you. Its page shows how to make the
  bot (BotFather, **Create the Slack app**, Discord's Developer Portal), takes the tokens and connects the
  bot with their access. Tell them to check their messages from Clem.
- **They may not** (`state: ask`): `who_can` names who may. Say so, and offer
  to ask for them. With their yes, run it again with `--ask`, which asks your
  owner, or `--person` someone in `who_can`, on an approval card. Once that
  person approves, the one who asked gets a link that carries the approver's
  access.
- **OpenOrange doesn't know who is asking** (`state: unknown`), such as an
  account linked to nobody: say who may connect you, never how.

Someone who may connect an agent also makes a link for someone else with
`oo agents channels link AGENT APP --for PERSON` (sign-in email or person ID).
It carries their access, and Clem sends it to that person privately.

A person can also enter an agent's Telegram or Discord bot token, or its Slack
bot and app-level tokens, on its **Channels** page, or in their own terminal with
`oo agents channels add`, which reads them from a file. A one-time link makes
them one too: `oo agents channels link AGENT slack` for themselves
(`--groups` also turns the Groups switch on once the bot is connected), and
Clem sends them one privately when they ask it, or puts a field in its web
chat. The link's page takes the tokens and connects the bot with the access the
link carries, or gives a connected bot new tokens; when it is done, the agent
that asked in a web chat hears it there, and anyone else hears it from Clem
privately.

Clem's own bot tokens go in **Channels** on Clem's own page, where every
Clem bot is managed, also one set up with the Sunport: a Slack bot takes its bot token
and app-level token together, as for moving it to another Slack app. An
administrator can also ask Clem in their own web chat: Clem runs
`oo clem bots link APP`, and a field for the tokens opens in that chat, for them
alone. Or they connect Clem's bots from their own terminal, with the
token in a file of theirs (`oo clem bots connect` and `oo clem bots token`, see
the guide's "Clem's own chat bots").

A token someone pastes or attaches in a chat stays in its history. Don't use it:
tell them to replace it where they made it (`/revoke` in BotFather for a
Telegram bot), and to enter the new one in the field, link or page above.

### Other agents through Clem's bots

In a direct message with one of Clem's bots, a message that starts with `@`
and an agent's name (`@Research what changed this week?`) goes to that agent,
not to Clem. It is the person's own conversation with that agent, the one in
their **Chat**, at their own level, and the agent's answer comes back in the
same direct message under its name (`Research:`). Clem doesn't read either.
A message without an `@name`, and one to `@Clem`, are Clem's as before.

- It works once the person's chat account is linked to them (`/link` to Clem).
- A name that isn't an agent they can chat with here, or a message from an
  account nobody linked, goes to Clem as an ordinary message. Clem answers it as
  one and never says whether an agent by that name exists.
- `@Research new` starts a new conversation with it, and `@Research stop` stops
  its turn. If the agent can't take the message (it is stopped, or a limit is
  reached), the reason comes back under its name.
- Text only. A file sent with an `@name` message doesn't reach the agent, and a
  file the agent sends comes as a link to the conversation in OpenOrange.
- In Slack, a name Slack turns into a person's mention is a message to Clem.
- In Slack, the answer shows under the agent's own name and picture when Clem's
  Slack app has the `chat:write.customize` scope; without it, under Clem's,
  starting with the agent's name in bold. Clem's app template includes the
  scope; an app made before December 2026 gets it under **OAuth & Permissions**
  at api.slack.com/apps and a reinstall, and if Slack gives a new bot token,
  replace it on Clem's Slack card in **Channels** or with `oo clem bots token`.
  The picture is the one set for the agent, at a public address of the Sunport
  named by a hash of its bytes; an agent with none shows the app's icon. Clem
  doesn't read a thread under an answer shown under an agent's name, which it
  would take for its own words: a reply there is asked to come in the chat.
- In a Slack or Mattermost channel or a Telegram group where Clem's bot is and
  its Groups switch is on, `@Clem @Research …` does the same, for the person who
  wrote it and at their level. It goes into a conversation of theirs with that
  agent for that group, kept apart from their direct messages' so nothing private
  is answered there, and the answer goes under their message (a reply in a Slack
  or Mattermost thread, a reply on Telegram), always under Clem's name with the
  agent's name first. The agent is told its answer is posted in the group. Only
  what answers their group messages goes there: a turn they also wrote in from
  Chat (the conversation is "Slack group" and so on), and the rest of a turn that
  asked them something, stay in Chat. On Telegram the message
  must start with Clem's handle (`@clem_bot @Research …`). A Telegram group's
  anonymous administrator names no one, so theirs stays Clem's. Other apps'
  groups and LINE groups stay Clem's.

## OpenOrange in Slack

One Slack app of OpenOrange's reaches the agents on a Sunport, beside the bots
agents have of their own. Its messages and answers pass through OpenOrange's
servers. Linking and adding take a person's own sign-in: an agent can't do either,
and tells the person what to run.

- An administrator adds it: `oo slack install` opens the page in their browser,
  where Slack asks them to allow it. `oo slack status` lists the Slack workspaces.
- Each person links their own account: `oo slack link` prints a code, which they
  send to OpenOrange in Slack themselves. What they write there then goes to
  their agents as them. `@Research …` or `/openorange use Research` switches.
- An administrator adds an agent to a channel: `oo slack channel-code AGENT`,
  invite OpenOrange there, then write `@OpenOrange` and the code. People with a
  linked account and access to the agent ask it with `@OpenOrange …`, each at their
  own level, and the whole channel sees the answer. For whoever may do more than
  chat, the agent's turn there is read-only, which most coding agents refuse.
  With Clem and a Hermes agent it is read-only for everybody.
- `oo slack channels` lists the channels with their agents, and
  `oo slack channel-remove NAME` ends one. `oo slack unlink` ends a person's own
  link, and `oo slack remove NAME` takes OpenOrange out of a Slack workspace.
- Text only. A file the agent makes comes as a link to the chat in OpenOrange.

## Zed, Buzz and other ACP apps

An app that speaks the Agent Client Protocol (ACP), such as Zed or Buzz, adds
an agent of the Sunport by command: `oo acp --agent AGENT`, on a computer where
`oo` is signed in. In Zed's `settings.json`:

```json
{"agent_servers": {"OpenOrange": {"type": "custom", "command": "oo", "args": ["acp", "--agent", "clem"]}}}
```

Another ACP app takes the same command and arguments,
`{"command": "oo", "args": ["acp", "--agent", "clem"]}`. To try it in a terminal:

```sh
oo acp --agent clem
```

Each session the app starts is a new conversation with the agent, which the
web chat and `oo chat list` show too; one that never got a prompt is deleted
when the app closes `oo acp`. It shows the app it came through (`via`): the
name and title the app gives itself in ACP's `initialize`, and where in the
app it is when the app's `session/new` says so in `_meta.openorange.place`.
A chat app's, such as Buzz's, shows with its mark. `oo acp` leaves out what
the Sunport doesn't keep: a name other than a-z, 0-9, `.`, `_` and `-` (up to
40), a title over 80 characters or a place over 120. The app also lists your conversations with the
agent, newest first, and opens one with its messages; closing it in the app
leaves the conversation as it is. Each prompt is a turn in it: the answer
streams into the app as the agent writes it, with each tool call, how it
stands and its latest output, how much of the model's context the
conversation fills, and the conversation's name once the agent gives it one.
Stopping it in the app stops the turn. The app offers the models the
conversation may switch to and, where the model can, how hard it thinks, as
`oo chat models` lists them; the next turns use your choice, and the
conversation keeps it.

When the agent asks for approval, the app asks you (allow, allow in this
conversation, or deny) and `oo acp` sends your decision; a task question
shows as the app's form where the app takes forms. An app that answers
approvals by itself, such as Buzz's harness, is never asked, nor is an app
without forms asked a question: it waits in the web chat, and the app shows
its link and the `oo chat approve` or `oo chat answer` line.
The question text stays in web chat when the app shows this handoff.

A prompt is text. The agent works on the Sunport, so a file the app attaches
reaches it as a link only, and the app's folder and MCP servers stay on that
computer.

`oo acp` acts as other `oo` commands do: as you, or as the agent this computer
connected where it has one (`oo auth use` chooses), and on an agent's own
server with the key its Sunport gave it. Without a login, the app shows ACP's
authentication required: run `oo login`, then start a new session. An agent
`--agent` doesn't name and a turn that fails are the app's errors too, with the
Sunport's reason.

### Buzz Desktop

Buzz Desktop takes OpenOrange's plugin instead of a command, and it is the way
into a community hosted by Buzz, which lets in only agents made in Buzz Desktop
and so refuses a Buzz bot (`relay_requires_federated_identity`). On a computer
where `oo` is signed in, open the link the refusal prints (as
`oo clem bots connect --help` does, and **Add to Buzz Desktop** on the Buzz
connect form), or in Buzz open Settings › Plugins › Manage plugins › Add with
the repository and folder that link names, and choose Install plugin. Then in Buzz open
Agents, choose New agent, then Custom, Harness and OpenOrange · while Buzz is
open, and add the agent to a channel. It runs `oo acp --agent clem` there: it answers only its
owner's own mentions, while Buzz Desktop is open, and each thread is one
continuing conversation with Clem.

### Always on in a community Buzz hosts

An always-on agent runs on the Sunport instead. It answers its owner's own
mentions in a community Buzz hosts (`NAME.communities.buzz.xyz`) while Buzz
Desktop is closed and the computer is off. Anyone else who mentions it gets
one short note, once a day in a channel, that it answers only its owner; no
turn is made of their words. The owner makes it in Buzz Desktop:
Agents, New agent, then OpenOrange · always on under Remote. The plugin runs
`oo buzz hosted provision|activate|profile|remove|interrupt`, each with one
JSON object on standard input and one on standard output, and the owner signs
in to Buzz once in their browser. That sign-in has to be the Buzz account their
Buzz Desktop uses. A community Buzz doesn't host is refused; connect Buzz in
the Sunport for it instead.

```sh
oo buzz list
oo buzz renew
oo buzz remove Nova
oo buzz revoke --pubkey HEX --community wss://NAME.communities.buzz.xyz
```

`oo buzz list` shows each agent's state (`provisioned`, `active`,
`needs_renewal` or `stopped`), community, when its grant ends and its last
error. It also says whether the agent is connected to its community now
(`connected`, and `connected_since`), the channels it is in there by name
(`channels`: `null` just after it connects, while it is still finding them),
and when it was last mentioned (`last_mention_at`). An `active`
agent that isn't connected is reconnecting by itself, and its `last_error` says
why; a connected one whose `channels` is `[]` hears nothing until its owner adds
it to a channel in Buzz. Buzz's grant lasts about 8 days. Once it ends the agent stops answering
and shows `needs_renewal`, and `oo buzz renew [AGENT]` signs in again: without
AGENT it renews the one that needs it. When an agent stops this way, or its
community turns it away (`stopped`), Clem tells its owner once, privately, on
their linked chat app; with none linked, only this list and the Connections page show it. `oo buzz remove AGENT` takes the agent
off the Sunport for good: the Sunport deletes its key and grant, and Buzz's
permission for the agent can't be used without that key, so nothing else is
needed. It asks first, or takes `--yes` once the person has confirmed.
`oo buzz revoke AGENT` is only for a key the person thinks was copied: it signs
in and ends the grant at Buzz for good, and it asks first as well. With
`--pubkey` and `--community` it works for an agent the Sunport no longer has,
without asking the Sunport. `oo` keeps nothing of the Buzz sign-in. These commands act with the
person's own login, never an agent's key, so an agent tells its person to run
them.

## Interpreting conversation evidence

- A queued or accepted request is not a completed answer. `oo chat send`
  returns when the message is accepted, before the agent replies; a run has
  ended once `oo chat follow` prints its `run_done`, `run_failed` or
  `run_aborted` event.
- `agent_cannot_start_replies` (HTTP 503) on `oo chat send` or `oo agents ask`:
  the agent couldn't start its last two runs, so the message was refused before
  it was taken and nothing waits for it. The error's `unsent_message` is the
  text exactly as sent. A message two minutes after the last failure tries
  again. A run that failed to start names how on its `run_failed` event:
  `createFailure` (`http_status`, `reset`, `refused`, `timeout`,
  `missing_run_id` or `invalid_response`) and, for an HTTP error,
  `createFailureStatus` and the agent's own error code as `createFailureCode`
  when it named one (for example `storage_unavailable`).
- A runtime connection is not proof that inference or a tool succeeded.
- A model answer is not proof that an external message or attachment arrived.
- Internal delegation is work between agents, not delivery to a user.
- Configuration-only channel status does not establish a disconnected channel.
  A runtime gateway scope error belongs to that probe's authentication layer,
  not automatically to the dashboard user's permissions.

When diagnosing, report the tested layer, observed result, and any remaining
unknown, rather than declaring the entire agent healthy or broken from one check.

Keep private conversations and attachments scoped to their user and task.
Deliver through actual chat attachments or supported download links when exposed;
a host-local path is not a deliverable. Never promise browsing, scheduling,
delegation, channel messaging, or media support merely because another runtime
or agent has it.
