# Chat Workflows

MCP `ask_agent` API refusals include `status: "failed"`, a string `error` code
when the API supplies one, and a `message` explanation in `structuredContent`,
as well as the text result. `connected_agent_runtime_unsupported` means the
target cannot enforce restricted execution for connected callers: no task is
dispatched. Use a runtime that supports restricted execution; do not broaden
permissions to bypass the refusal.

A failed answer from MCP `ask_agent` or `get_result` names a known cause in
`failure_kind`, such as `agent_budget_exceeded` or `run_timed_out`.

An agent on a person's computer whose plan is used up fails with
`own_plan_limit_reached`. Its message, in `oo agents ask`, the API and MCP,
says when the limit resets, in UTC, if the agent names a time. Until then ask
another agent, or wait.

An answer that says `stopped_by: "restart"` (`oo agents ask`, MCP `ask_agent`
and `get_result`; `stoppedBy` in `get_agent_result`) means a restart stopped
the other agent's run before it answered. A message an agent sent isn't run
again: ask again in the same conversation
(`oo agents ask NAME --thread CONVERSATION_ID`) and have the agent check what
its stopped run already did. A person's own message goes on by itself:
OpenOrange posts a note in that chat and the agent finishes there, so read the
conversation (`oo chat get CONVERSATION_ID`) before asking again.

## Chat and files

Hermes chat accepts text files, text PDFs and PNG, JPEG, GIF or WebP images.
PDFs are read in the API's isolated document reader and their text goes in the
user message; layout and embedded images are not delivered, and no OCR runs.
A PDF with no readable text, or one that cannot be read, fails the run before
the question is sent. Extracted text and images must fit Hermes's request limit.
The original upload reference stays on the chat message with its existing access
checks; the Hermes runtime does not receive a downloadable original file.

```sh
oo chat list --agent research --order created --limit 100
oo chat create --agent research --title "Market scan"
oo chat create --agent research --continue-from THREAD_ID
oo chat send THREAD_ID --message "Summarize this week's news"
oo chat follow THREAD_ID --run RUN_ID
oo chat get THREAD_ID
oo chat fork THREAD_ID --message MESSAGE_ID --agent research
oo chat rename THREAD_ID --title "Launch plan"
oo chat pin THREAD_ID
oo chat archive THREAD_ID
oo chat delete THREAD_ID
oo chat commands research
oo chat models THREAD_ID
oo chat abort THREAD_ID
oo chat abort THREAD_ID --run-id RUN_ID
oo chat approve THREAD_ID APPROVAL_ID --decision allow
oo chat questions THREAD_ID
oo chat answer THREAD_ID QUESTION_ID --text "Use the staging data"
oo chat terminal THREAD_ID
oo chat download THREAD_ID FILE_ID --output report.pdf
oo chat send THREAD_ID --file recording.mp4 --message "Cut the intro"
oo files upload report.pdf
oo agents ask CODING_AGENT "Add a health check endpoint"
```

When an OpenClaw agent's turn is refused by a spend limit, `oo agents ask`
exits with an error. The API response in the error body has `status: "refused"`
and `error.code: "budget_exceeded"`. With `--no-wait`, the initial reply can
still be accepted. The later result reports the failure.

A managed OpenClaw image can finish after `oo agents ask` returns the turn's
reply. Use the returned thread and run IDs with
`oo chat follow THREAD_ID --run RUN_ID` to see its `delivery_outcome` event.
`oo chat get THREAD_ID` also reads the event after it arrives. The event status
is `complete` when the image was delivered or `refused` with
`payload.failureKind: "budget_exceeded"` when an image model hit a spending
limit and no image was delivered, or `"picture_refused"` when the model's
safety filter turned the picture down: describe it differently, use another
picture or another model. `payload.budgetRefusals` lists the models that hit a
limit, including when a fallback delivers the image. Match the originating
turn using `payload.openorangeRunId`. The event's `runId` identifies the image task.
The MCP `get_result` tool also returns settled image results in
`delivery_outcomes`.

`oo chat fork THREAD_ID` goes on from a chat in a new one, which starts with
everything said in it, or said up to `--message`. The chat itself goes on as it
is, its reply in progress too. `--agent` takes any agent you chat with, whatever
its runtime; it reads what was said and answers from there. A message of your own
given with `--message` is left out and printed as `draft`, to change or send
again. `oo chat get` shows what a chat was forked from (`forked_from`) and its
own forks (`forks`). What the chat was waiting on, such as an approval or a
question, stays there.

`oo chat send THREAD_ID --restore-to MESSAGE_ID --message TEXT` takes a chat back
to an earlier message and goes on from there with the new one, in the same chat.
Given an agent's answer, the new message follows it; given a message of your own,
the new one takes its place. What came after moves, with its steps, to an archived
chat of its own, and the agent forgets it. The chat's `chat_restored` event names
that chat (`payload.restored.set_aside_thread_id`), and `oo chat fork` goes on from
it. Files the agent changed since, and what it sent or ran, stay as they are, and
the agent is told so. It works in a chat whose `oo chat get` says `can_restore`:
your own chat with one agent, not a group, a chat app's conversation or a connected
agent's. It is refused while the agent works (`chat_still_working`), while something
is scheduled in the chat (`chat_has_schedule`) and when nothing comes after the
message (`nothing_to_restore`).

When `oo chat models THREAD_ID` reports `new_chat_needed`, use `--continue-from`
to carry recent text from your private chat with the same agent. Send the next
message to the new conversation with `oo chat send NEW_THREAD_ID --model MODEL`.
Images and files stay in the original chat.

For a chat on your computer, `oo chat models THREAD_ID` includes the
runner's permission report when available. `oo chat send` continues with the
session's permission policy. The mode picker in Chat changes that policy for
its next turn; the native Terminal's own resume settings still apply there.

A message sent while signed in as yourself (`oo auth login`, a works-as-you
tool's sign-in, or OpenOrange for Mac) goes as you, as your web chat's does:
the agent sees you, with your level on it, and the chat is in your web Chat
too. `oo chat send` and `oo agents ask` go the same way. A key you made, an
agent's own key and a task's key send as themselves.

`oo chat send` returns once the message is accepted, before the agent replies;
read the reply with `oo chat get`, or follow it as it comes with
`oo chat follow THREAD_ID --run RUN_ID`. That prints the conversation's events
as server-sent events; a run ends with `run_done`, `run_failed` or
`run_aborted`, but the stream goes on until `--max-time` (exit 1,
`api_request_timeout`). A `run_status` event says what a run waits for:
`waiting` `rate_limit` (the model is rate limited, with `attempt` and
`maxAttempts`), `earlier_work` (an OpenClaw agent is still busy with earlier
work in that conversation; `oo chat abort` stops that work too) or `quiet`
(a Hermes agent keeps working after two minutes without new output, with
`quietMs` giving the time since its last event).
After a run, a `context_usage` event's `contextUsage` says how full the model's
context window is: `totalTokens` of `modelContextWindow`. An agent on a person's
computer says it during the run too.
`oo api request GET /chat/threads/THREAD_ID --query include=context_usage` reads
the latest one as `context_usage`. For an OpenClaw agent it has a `breakdown`, an
estimate of what fills the window: `systemPromptTokens`, `workspaceFilesTokens`
(`AGENTS.md` and the other workspace files in the prompt), `skillsTokens`,
`toolsTokens` and `messagesTokens`, which sum to `totalTokens`. There is none
while the agent's gateway has no fresh count or doesn't answer in time.
A `compaction` event says that the agent sums its conversation up to free its
context: its `compaction` has an `id`, the `state` (`running`, then `done`,
`nothing`, `again`, `failed` or `stopped`; `again` is one with nothing new since
the last) and, when the agent gives them, the tokens `before` and `after`, the
`summary` it goes on from and the `error`. `own` marks one it began by itself.
An OpenClaw agent answers a `/compact` in words too: they alone say how much it
freed, and the event, with the summary, comes only once it is `done`. Kimi Code,
Grok Build, Antigravity and Devin agents answer in words alone.
`oo chat commands AGENT` lists the slash commands an
agent takes in a message. An agent on your computer offers what it does in a
folder there: name it with `--cwd ~/code/shop`, or get your home folder's. `oo chat abort` stops the reply in progress.
Pass `--run-id RUN_ID` to stop a specific reply from a send result.
For Codex, Claude Code, Gemini CLI, OpenCode, Pi and Hermes agents these are
`/skills` and one `/<skill>` for each skill the agent reads: a message that is
just `/skills` gets the list as the answer, with no model call, and
`/<skill> request` reaches the agent as a request to use that skill (Claude
Code runs it as its own command). A
person's own message only: another agent's, a group's or an external task's
goes as text. An agent not yet updated lists none and takes them as text.
An agent names a conversation itself right after its first answer, unless it
has a name, with its own primary model through the Sunport's model proxy (the
proxy books it to `chat-titles`); a connected agent's conversations stay
unnamed. `oo chat rename THREAD_ID --title NAME` gives it a name of your own,
up to 200 characters, which its agent then leaves as it is. Each new name is a
`thread_renamed` event in the conversation, with `title` and `by` (`agent` or
`person`). `oo chat pin THREAD_ID` (`PATCH` on the thread with `pinned: true`)
keeps a conversation at the top of the person's own sidebar, in the order they
pinned, whatever is said since; `oo chat unpin` takes the pin off, and
`oo chat list --pinned-first` (`pinned=first`) lists pinned ones first, each with
its `pinned_at`. Each conversation `oo chat list` prints also has
`your_last_message_at`, when you last wrote in it from any app, or null for
never: the order of **Recent** in web chat. A pin is one person's: an agent's, a task's or a service key
gets `403 pin_person_required`. `oo chat archive THREAD_ID` (`POST /api/v1/chat/threads/:threadId/archive`)
archives a conversation: its reply in progress and
the messages waiting behind it stop, it leaves `oo chat list` (`--archived`, or
`status=archived` on the API, lists those) and a message to it is refused
(`409 thread_archived`), while `oo chat get` still shows it.
`oo chat delete THREAD_ID` (`DELETE /api/v1/chat/threads/:threadId`) deletes it
with its messages at once, and then its session on an OpenClaw agent's runtime;
while the agent's VM is off that part waits until it is back. On Clem, and on
an OpenClaw agent OpenOrange runs, the agent's memory search may still find the
chat, or what the agent remembered from it, usually until the agent next
starts, for example with an update. Then OpenOrange removes it from that
search; if one start can't finish that, it waits for the next. The agent's
archive keeps a copy that search doesn't use, notes the agent wrote itself can
stay and still be found, and backups keep a copy for up to six months. On an
OpenClaw agent on a person's own server, memory search may keep finding the
chat. Any other agent, or one on a person's computer, keeps its own copy, which
OpenOrange can't remove. One that support had access to is kept by the record
of that access (`409 thread_support_access`): archive it instead. Anyone who
may rename a conversation may archive or delete it, and both ask first (`--yes`
once the person confirmed it).

A person's direct messages with an agent on a chat app (iMessage, Telegram,
Slack, Discord, Mattermost, LINE), Clem's and an OpenClaw side bot's too, are a
conversation of theirs in the dashboard's Chat once their account there is
linked to them, named after the app, with the files they sent. Only they see
it, as their web chat: not an administrator, and not a key. `oo chat list`
lists it for them signed in with `oo auth login`. A deny on its agent, or on the
side bot it is with, hides it until the deny is taken off. Its `channel` is the
app (`imessage`, `telegram`, …; `null` on any other conversation). It is
answered in the app: browser mutations (including sends, rename and delete) are
refused (`409 channel_conversation_read_only`). Adoption requires the gateway's
original channel creator and the current account link; a conversation begun
before that link shows only what came from the link on, never anything earlier.
A conversation kept before such conversations recorded their link shows again
once it passes the same checks and began after the link; otherwise it stays
hidden. Groups and missing provenance stay hidden. Unlinking, relinking or disabling
the linked person or login hides the history and files and ends open event
streams. The agent keeps the conversation in the app.

**Save what's useful, then delete.** In the dashboard's web chat a person can ask
their agent for this. The agent proposes a few notes (its `propose_chat_cleanup`
tool, `POST /api/v1/chat/cleanup-requests` with `{items: [{text}]}`, only in that
person's own web chat turn) and the chat shows a card that only the person
decides, signed in: they edit or untick the notes, the ones they keep are saved
to their own Megabrain (owner audience; the agent as author, or the person for a
note they edited) and read back, and
then the same delete as above, with the same confirmation. A note that fails
deletes nothing. From a terminal the person does the same in two steps:
`oo megabrain source add --title TITLE --text NOTE` for each note, then
`oo chat delete THREAD_ID`. An agent never deletes the chat it is in.
An OpenClaw agent tries the model selected for the chat first. If the provider cannot answer, the turn can continue on one of the agent's fallback models: only on those once its owner set them, else on a similar model that costs the same or less, unless that is turned off (`oo agents models`).

`oo chat models THREAD_ID` lists every chat model the Sunport serves that the
agent's key and your limits allow, not only the agent's own. `models` includes
the ones a message here can't choose: choose only those with `available` true.
One with `available: false` says why in `reason_code` and `reason`: it calls no
tools (`not_tool_calling`), its settings don't fit the agent (`not_supported`),
this conversation can't move to it but a new one can start on it
(`new_chat_needed`: `oo chat create`, then `oo chat send --model`), or the agent
can't switch to it at all (`not_offered`). Each model
also has its `name`, `provider`, `context_window` (`null` when not stated),
`inputs` (`image` when it reads images), `tool_calling`, `privacy` and
`uncensored` where known, and `price` in USD per million input and output
tokens when you can read billing and OpenOrange lists both. `price.input` and
`price.output` are the standard rates. When a rate changes with prompt size or
peak hours, `price.input_range` or `price.output_range` gives its low and high
in that order. See `oo models usage --mine` for thresholds and UTC hours.
On a free trial, a model the trial leaves
out has `not_in_trial: true`: a message may still choose it, and the closest
model the trial includes, from the same family where the trial has one (named
in `trial_model`), answers it; buying credit, any amount, unlocks it. A routing pool also has `routing`, with its
type and the `members` it picks from for each new chat. `--search WORDS` keeps the models whose name,
alias or provider has every word, `--provider PROVIDER` one provider's, and
`--available true|false` the choosable ones or the others. The answer also has
`default_alias` and `current_alias` (the model the agent last used there, or
`null`), `unavailable_aliases`: the conversation's model or the agent's
default when you can't choose it now, and `answered_by`: the model that gave the
conversation's last answer, from the Sunport's request log (`{model, at}`, or
`null`), which a trial's swap or the agent's fallback can make another than the
one chosen. In `oo chat get`, an answer that another model gave has
`content_json.answered_by`: `model` and `name` of the one that answered, and
`asked`, the one that wasn't available. `oo chat follow` shows the same on
`assistant_done` as `payload.answeredBy`, also on a `compaction` whose summary
another model wrote, and `oo agents ask` as `message.answered_by`. In a chat app, the answer says it in a line under it. An
answer without it doesn't prove that the model asked for gave it: a trial's swap
leaves none. A
model whose provider doesn't answer can be left the same way: send with
another `--model`. `oo chat send THREAD_ID --model ALIAS --message ...`
switches the conversation to one; it keeps it for the following messages, and
`--agent AGENT` instead of a conversation lists a new one's choices. Where the
agent can think harder or less for a message (OpenClaw agents, Clem's
included, Hermes agents, and Codex, Claude, Gemini CLI, OpenCode and Pi agents), each model also lists its `thinking_levels` and
`default_thinking_level`, and `current_thinking_level` is the level the
conversation thinks at (`null` before it starts). `--thinking LEVEL` with
`--model` sets it, and the conversation keeps it too: a level is its model's,
so `--thinking` alone is refused before anything is sent.
An OpenClaw agent's `/model`, Clem's included, takes its scope after the model:
`/model <provider/model> -s` changes only this conversation's model, and
answers without a model call. With the scope first, `/model -s <provider/model>`
sends the model's name to the agent as a message, a model turn billed as one.
Managed Chat verifies a model identity against current person limits before
forwarding a selection, including inline `/model MODEL` and `/model:MODEL`
directives, including after other inline directives and model references with JSON-quoted auth-profile suffixes. If a fuzzy name, another provider or an unavailable
native resolver prevents verification, it returns `model_selection_unavailable`
without changing the session. Choose an exact model from the conversation's
model picker instead.
Exact own-provider references still use current person limits without that
native lookup. Unqualified IDs and configured aliases need the lookup to
establish their identity and are refused while it is unavailable.
`oo chat approve` answers an agent's approval question (`--decision allow`,
`allow_session` or `deny`); `oo chat questions` shows a task's questions for
the person or agent who started it, and `oo chat answer` answers one
(`--text`, or `--answers`) and resumes its session. `oo chat terminal` prints
how a conversation with an agent on a coding harness (Codex, Claude,
Gemini CLI, OpenCode or Pi, on a VM of its own) goes on in that VM's terminal:
`terminal.command` is the line to run there, which starts the CLI in the
folder the session works in, as `claude --resume SESSION` does. Via `oo vm shell`,
Pi uses its own provider access. Use `/login` if Pi needs a provider sign-in,
then use `/model` to choose an available model. A non-admin owner of a managed Pi
agent can run the same command in the dashboard terminal on the agent's
**Server** tab to use their own Sunport model access during that terminal session. What the person
and the agent say there shows in the conversation; a session a person starts
in that terminal stays there. The line refuses while a reply is in progress,
and while its CLI has the session open a message fails with
`managed_harness_session_in_terminal`: quit the CLI, then send again. For an
agent on the person's own computer, the line is for that computer's terminal:
it goes on in the permission mode, and on the OpenOrange model, the
conversation last ran in. That line starts whatever the chat does:
`terminal.replying` says that a reply is in progress, so wait for it. An
agent that keeps no such session answers `409 chat_terminal_unavailable`.

OO Code is retired. After that update, each Code session went to its owner,
once: one that ran on an agent's VM machine is their own chat with that agent,
which the agent takes as the conversation so far, and its files are in
`~/code-sessions/<title>-<id>/` of the agent's account there (`checkout/`,
`session.jsonl`, `transcript.md`); one on a service VM machine is in that
folder of the machine's account; one on the Sunport host went to its
administrators, who hand it on. Go on with the work in a coding agent: `oo
agents ask`, or the chat. Chat carries over completed history recorded by the
Code API, not unfinished or cancelled turns. The file export may contain a
reply that Code did not record as complete before the update.
`oo chat download` streams a
file from a conversation into a new protected file, and replaces one only
with `--overwrite`. An agent may also write later on its own, for
example when a file it is making is ready: `oo chat list` marks a conversation
`unread` when its agent wrote since anybody last read it, and `oo chat get`
reads it. `oo files upload FILE` uploads an attachment and prints its ID for
`oo chat send --attachment`; upload it with the same credential that sends it.
An agent hands a file it uploaded in this very turn to another agent with
`send_agent`'s `attachmentIds`: its own upload from that run goes with the
message, though the message goes as the person or key that started the run.
Another agent's upload, or its own from an earlier turn, is not found
(`chat_attachment_not_found`). The same holds in a person's own direct message
with the agent on a chat app: a file the agent uploaded in that turn goes with
its handoff, and with `oo agents ask AGENT "..." --attachment ATTACHMENT_ID`
(`attachment_ids` on `POST /api/v1/agents/:agentId/responses`).
A ZIP archive reaches an OpenClaw or Hermes agent as its file list and the
text of each text or document file in it (up to 1,000 entries listed, 50 files
read, 6 MiB each and 48 MiB in all). An archive inside it, an encrypted file
and a symbolic link are listed but not opened, and a file compressed more than
100 to 1 is skipped. Names a Russian Windows writes in CP866 read right.
An upload expires a day after it was made. While retained, a sent
upload can be reopened from its conversation with `oo chat download THREAD_ID FILE_ID --output ./file`
by the original sender; the web chat restores its image preview and download link.
One credential keeps
at most 500 uploads or 250 MB of files from the last day
(`chat_attachment_quota_exceeded` past that), and a Sunport 5,000 uploads or
5 GB stored (`chat_attachment_storage_full`).
A chat upload can be up to 8 MiB. In a full-access chat with a supported
OpenClaw agent, more than five files, any file over 5 MiB, or a
total over 10 MiB goes as links. The agent can download those files during
the receiving turn with `oo chat download`. Other chats keep the inline
limits (`chat_attachment_total_too_large`).
Text over 50,000 characters in a task goes as one or more text files when
the agent accepts chat attachments. The chat API reports conversions in
`OpenOrange-Notice`. `oo chat send` and `oo agents ask` print these notices to stderr.
With `oo chat send`, repeat `--file PATH` for each file. oo checks every path for a
readable file before uploading the first one. A file goes with the message,
as a chat upload, only while the chat takes it: in
a full-access chat with an OpenClaw agent, which sends files as links past the
inline limits, one up to 8 MiB; in any other chat, or a group, only while the
message keeps to 5 files, 5 MiB each and 10 MiB in all. oo reads the
conversation (`runtime_kind`, `mode`) once a file doesn't fit inline. Any other
file, and any video, goes into the agent's own files on its VM instead, as the
dashboard's chat sends it, so no file goes up for the chat to refuse. It goes
into the `chat-files` folder of the agent's workspace, made when missing, under
the first name nothing there has (`scan.pdf`, then `scan (2).pdf`), never over
a file (`PUT /api/v1/vm-access/agents/:agentId/files/content?path=NAME&for=chat`,
which answers the path it went to; `oo vm cp` copies the same way). The message
then ends with a line the agent reads, `[File in your workspace: PATH (NAME,
TYPE, SIZE bytes)]` (in a group, `[File in AGENT's workspace: …]`), and keeps
the files in its metadata (`workspace_files`), from which the chat shows each as
the agent's file, downloaded with the reader's own Files access at Chat. Such a
file stays in the agent's files, where everyone who chats with the agent opens
it. In a group it goes to each of the group's agents with files the sender
reaches. An agent on a computer, Clem, or an agent with a workspace per person
(`chat_files_per_person`) has no such files: send it only files the message takes.
An agent on a managed coding CLI (Claude Code, Codex, Gemini CLI or OpenCode) reads a file sent in its chat and can
send one back. One not yet updated refuses the file (`managed_harness_files_unsupported`): paste the text, or keep the
file in Megabrain and give it the reference.
For a large file on an agent's own VM, ask the agent for its path and use
`oo vm cp --agent AGENT_ID:/path/to/file .` with Files access on the agent's VM.
On a full disk they refuse a message by name (`managed_harness_disk_full`); once there's room, send it again.
A file an agent showed in a reply can be kept in Megabrain from where it is,
by the same id `oo chat download` takes:
`oo megabrain source add --title TITLE --reply-file THREAD_ID FILE_ID`. The
API reads it under your access to the conversation and records the
conversation, and the message that names the file when one does
([megabrain](megabrain.md)).

`oo chat list` prints your conversations, the latest active first: 25 unless
`--limit` says otherwise, at most 100. To go through all of them, add
`--order created`: newest started first, in pages, each with a `next_cursor`
that `--cursor` takes for the next page (`null` on the last one).
`--unfinished` adds `unfinished_run` to each: true while one of its runs
hasn't surely ended, as one still running, held, or whose stop the runtime
didn't confirm. The API takes the same `limit`, `order`, `cursor` and
`include=unfinished_run` on `GET /api/v1/chat/threads`, MCP's `list_threads`
its `order`, `cursor` and `unfinished`, and the web chat's **Show older
chats**, under an agent's chats in the sidebar and in Search chats, reads those
pages.
Each conversation's `via` is the app it came through, or `null`: `client`, the
app's name (`buzz`, `zed`), and its `title` and `place` (where in the app, such
as `#general`) where the app gave them. An app gives it as it starts the
conversation (`POST /api/v1/chat/threads` with `via`; `oo acp` sends the ACP
app's). It is a label for people to read: it grants nothing. `oo chat get`
shows it too, and the web chat shows it beside the conversation's name, with
the app's mark where it is a chat app.
`--latest-run` adds `latest_run` (or `null` before any task): its `id`, `status`
(`running`, `queued`, `waiting`, `completed`, `failed`, `stopped`, `interrupted`),
`source` (`webchat` for a direct dashboard request, `other` for API, scheduled or
delegated work), `sequence`, `updated_at` and `unread`. It describes the newest
accepted task, not the last event of an older task. A run whose end the runtime
has not confirmed is `interrupted`, not completed. It is `waiting` while the task
waits for the person: an approval, a question, or a secret field in the web chat
not yet answered, past its time or declined. The API takes
`include=latest_run`, combined with the other includes by commas; MCP's
`list_threads` takes `latest_run: true`. Permissions are the same as listing
the conversations themselves. `unread` compares that task's latest state with
the conversation's persisted read state, including running and queued changes.
With `--unfinished --latest-run` (`unfinished: true` and `latest_run: true` in
MCP), a direct chat with an unfinished run and no activity for 30 minutes can
also include `quiet_run_unread`. It compares the read state with when the
chat fell quiet, not with when its last event arrived.

A group chat in the list has `people`, how many are in it, and `mine`, whether
you started it. `--groups` lists only groups, `--mine` only the groups you
started, among your chats or with `--groups` by themselves, and `--hidden` also
the ones you hid. In a group's `latest_run`, `by` is the person who asked for
that task; a task that waits for you comes before newer ones. The API takes `kind=group`, `groups=mine` and `hidden=1`.

`oo chat list --background-jobs` adds `background_jobs` to each cloud conversation.
Each entry has `id`, `label` and `startedAt`. The list includes live jobs that
can wake the agent, not detached processes or job output. Use `background_jobs=1`
on `GET /api/v1/chat/threads`. MCP `list_threads` includes job IDs and start times
with `latest_run: true`, without the agent’s label.
The same thread permissions apply. It does not read Terminal sessions on your Mac.
With `--unfinished`, a Claude Code run that answered and holds only for a
listening dev server reads as ended.

Webchat's **Inbox**, beside the profile in Chat, is a compact
non-modal flyout. Its
icon's badge counts only unseen changes from recent active conversations whose
`source` is `webchat`: no seen results, run history, schedules or agent-to-agent
tasks. A task that ends, or comes to wait for you (an approval or a question),
shows a toast with **Open chat** and plays a short sound: one for completed, one
for waiting and one for failed; a stopped task is silent. The speaker button in
the inbox's header turns its sounds off in that browser. The initial list does
not replay old notifications, and a run you are already viewing gets no toast.
Opening its
conversation reads it, using the chat's existing shared read state, and removes
that update from the inbox without removing the conversation. A newer unseen
state brings it back. Pointer opening has a short anchored reveal; keyboard
opening is instant and reduced motion uses only a fade. **Alt+I**
opens the inbox outside text fields; **Up/Down** or **J/K** moves between
conversations, **Home/End** goes to either end, **Enter** opens one and **Esc**
closes the inbox. Status changes refresh the list; while a webchat task is
still pending, the visible page also refreshes it every five seconds. While you
are in another tab or app, an update also shows as a desktop notification once
you allow them with **Turn on** at the bottom of the inbox; clicking one opens
its conversation. They come from the open chat page, not browser push: a closed
tab gets none.

`include=first_message` adds each one's first message from a person, or `null`, and takes `unfinished_run` with it (`include=unfinished_run,first_message`): the web chat's sidebar reads both from the list, not from each conversation, and Search chats' first read asks for `first_message` only.
`fields=list` sends each conversation as a list shows it: `id`, `agent_id`, `title`, `status`, `visibility`, `unread`, `last_message_at`, `your_last_message_at` and `created_at`, with no `metadata` or session keys, and a `first_message` with only its `role` and, as `content_preview`, its text's first 200 characters (cut ones end in `…`). The web chat's sidebar, which reads its list every half minute, and Search chats ask for it; without it, the list is as before.

A conversation an agent's messaging tool (`send_agent`) started is held for
the person or key the message acts for. In a web or API turn, that agent's
commands hold a key of their own, so `oo chat get` can't open its
`conversationId` (`thread_not_found` on OpenClaw and Hermes): the agent reads
the reply with `get_agent_result` and the `operationId`.

`oo chat create --cwd DIR` starts an OpenClaw agent's conversation in a
folder: an absolute path inside the agent's workspace or a project registered
with its OpenClaw (`cwd_not_allowed` otherwise), and one that exists
(`cwd_not_found`). Other runtimes refuse it (`cwd_unsupported`). The API takes
it as `cwd` on `POST /api/v1/chat/threads`.

In such a conversation OpenClaw keeps `write`, `edit` and `apply_patch` inside
that folder, so the agent can't save its workspace memory (`MEMORY.md`,
`memory/`) there: the write fails with "Path escapes sandbox root". A shell
write skips memory provenance, and the agent's later writes to that file then
count as untrusted. To have the agent save what it learned, send that turn to
a new conversation of the same agent without `--cwd`. OpenClaw's own memory flush before a compaction still
writes the day's `memory/` file.

A follow-up in your direct chat steers into your current task: that is the
runtime's own default, and OpenOrange adds no queue. `oo chat send` then
returns `delivery: "steered"` and `steered_into`, the ID of the run to follow.
When the runtime takes it after the task instead (a file it reads only in a
new task, a runtime with no steering, or an agent whose owner set it to wait),
the message gets its own turn once the task ends (`delivery: "queued"`). So
does one sent while OpenClaw runs a command of its own, such as `/compact` or
a bare `/new`; an answer that `/new` with words or a skill began takes messages
as any other. A message that names another model or thinking level joins the
task too, and the task keeps its model. To have the next answer from the new
one, name it again with the next message, as Web Chat does. Web Chat shows both
as ordinary messages. An agent waits for the task only by its
runtime's own setting, in its config: `messages.queue.mode followup` on
OpenClaw, `display.busy_input_mode queue` on Hermes, which applies from its
next restart.

### Group chats

```sh
oo chat group create --title "Launch"
oo chat group from THREAD_ID
oo chat group candidates
oo chat group members THREAD_ID
oo chat group add THREAD_ID --person PERSON_ID
oo chat group add THREAD_ID --person PERSON_ID --access read
oo chat group add THREAD_ID --agent research
oo chat group link THREAD_ID read
oo chat group join 'LINK'
oo chat send THREAD_ID --message "@research what do we still need?"
oo chat list --groups
oo chat group remove THREAD_ID --person PERSON_ID
oo chat group answers THREAD_ID mentions
oo chat group owner THREAD_ID --person PERSON_ID
oo chat rename THREAD_ID --title "Launch prep"
oo chat group hide THREAD_ID
oo chat group leave THREAD_ID
```

A group chat is a conversation of several people and agents
(`POST /api/v1/chat/groups`; its thread has `kind: group` and `agent_id: null`).
Its creator owns it: the owner adds and removes people and agents
(`PUT` and `DELETE /api/v1/chat/groups/:threadId/members/person|agent/:id`), and
anyone leaves (`POST …/leave`); an owner who leaves passes the group to the
person in it longest, of those who write in it while there is one.
`oo chat group candidates` lists the people you may start
one with, any active person of the Sunport, by person ID, and
`oo chat group members THREAD_ID` lists who is in a group and, for its owner,
the people they may add and, as each person's `cannot_ask`, the agents in the
group that person can't ask, having no chat access to them. Adding an agent takes chat access to it (`403 agent_not_granted`). An agent connected
from elsewhere can't join (`409 group_agent_unsupported`), since its inbox takes
no group's messages. Nor can one on a person's computer, on one person's own
plan, or with a separate workspace for each person.

`oo chat group from THREAD_ID` (`POST /api/v1/chat/threads/:threadId/group`, no
body) makes a chat you started with an agent a group you own. It is the same
chat: its ID, name, messages, files, pin and place in your list stay. `201` the
first time; a chat that is a group already answers `200` unchanged. Nobody else
sees it until you add them, and whoever you add reads all of it: every message,
and every step and file of the agent, from before too. The agent goes on in a
session of its own for the group. With its first turn there it gets what was
said before, its own answers included, but not its earlier thinking and tool
work. It can't be undone; `oo chat fork THREAD_ID` makes a private copy. It
stays a private chat, with the reason in `message`, while:

- the agent works in it, or waits there for your answer
  (`409 chat_still_working`);
- something is scheduled in it (`409 chat_has_schedule`): cancel it, then ask
  for it again in the group;
- it is archived (`409 thread_archived`);
- it goes on in a chat app such as Slack (`409 group_chat_app_unsupported`);
- its agent can't be in a group (`409 group_agent_unsupported`), or it is
  another kind of chat, such as a side bot's (`409 group_chat_unsupported`);
- someone else started it (`403 chat_owner_required`);
- sharing chats is turned off on this Sunport (`403 chat_sharing_off`).

An administrator turns sharing chats off with `oo sunport chat-sharing --set off`,
or in Settings › Privacy. A host administrator forces it off with
`OPENORANGE_CHAT_SHARING_ENABLED=0` in the host's `.env`, which updates keep.
While it is off, nobody makes their own chat a group, and no person or agent is
added to a group that was somebody's own chat (`from_chat: true` in the list).
Groups started as groups work as before, and whoever is in a shared chat stays
and can still be removed. No group's link can be turned on, however the group
began, and one that is on lets nobody new in until sharing is on again.
`GET /api/v1/chat/threads` then answers with `chat_sharing: false` beside its
threads.

A message sent at the moment the chat becomes a group is refused
(`409 chat_became_group`): send it again, and everyone in the group reads it.

Each person in a group writes in it or only reads it. The owner says which with
`--access write|read` on `oo chat group add`
(`{"access": "read"}` on the `PUT` of a person): the default is `write`, and for
someone already in the group it changes at once what they may do. A person with
`read` follows the group live, reads everything in it, files and the agent's
steps too, and can fork, pin, hide and leave it. They can't write, ask an agent,
steer or stop one, answer its questions, approve what it asks, rename the group
or change it, from the dashboard, `oo`, the API or MCP:
`403 group_read_only`, whose `message` names the owner to ask. A group's thread
carries the caller's `access`, and `oo chat group members` each person's. The
owner always writes (`409 group_owner_writes`), so a reader made the owner
writes from then on. An agent has no such setting
(`400 group_access_unsupported`). An answer already under way when its asker
becomes a reader still ends in the group.

A group can have a link, off until its owner turns it on with
`oo chat group link THREAD_ID read|write` (`PATCH …/groups/:threadId` with
`{"link": "read"}`, which returns `link`: its `access` and `url`). Anyone signed
in to the Sunport who opens it joins the group, to read it or to write in it as
the link says; without a sign-in it asks for one first. `oo chat group join LINK`
(`POST /api/v1/chat/groups/join` with the part after `#` as `code`) does the
same and returns the group's ID, with `joined: false` for someone in it already,
whom the link leaves as they are. It gives no access to the group's agent.
Changing `read` to `write` or back keeps the address. `off` stops it at once:
whoever joined stays, and the next link has a new address, so one sent before
never works again (`410 group_link_gone`). Someone who left or was removed can't
come back by any link (`403 group_link_left`), only when the owner adds them.
`oo chat group members` shows the owner the `link`, and everyone who came by it
(`joined_by_link`).

The owner also sets how agents answer and passes the group on,
both with `PATCH /api/v1/chat/groups/:threadId` (`403 group_owner_required` for
anyone else): `oo chat group answers THREAD_ID all|mentions` (`answers`), and
`oo chat group owner THREAD_ID --person PERSON_ID` (`owner`, a person in the
group, else `404 member_not_found`), after which the old owner stays in it as a
member. A group's thread carries its `owner` (`id` and `name`) and `answers`.
Every change is a `group_changed` event in the group, which `oo chat get` shows
with the `names` of the people and agents it mentions: `created`,
`became_group` (a person's chat that became this group), `added` and `joined`
(by the link; each with `access: read` for someone who only reads), `access`
(what a person may now do),
`removed`, `left`, `owner`, `renamed` (with its `title`), `answers` and `agent_mentions`.
The latter explains how each additional agent answers.

Each named agent answers a message that mentions it (`@` and its name or id).
They take turns in mention order. The first agent added answers a message that
mentions no one unless the owner set `answers` to `mentions`. A message
that mentions only people (`@` and their name,
as `oo chat group members` shows it) is for them: it asks no agent (a
`group_message` event, and `runtime_run_id: null`). A message the agent
answers runs it for the person who wrote it, who needs chat access to it; a
member without that reads its answers and gets `403 agent_not_granted` when
they ask it. A send with multiple agent mentions returns a `runs` array with
each `agent_id` and its `runtime_run_id` or `403` error. The same
idempotency key returns the original receipt. Use the individual run IDs to
stop a reply. The group detail lists each agent's `may_chat` for the reader.
Clem in administrator mode answers only an administrator or a person given Clem
itself (chat access to every agent isn't that): anyone else's messages that
mention no one don't ask it, and mentioning Clem is refused
(`403 sunport_clem_admin_required`). No message is hidden from the group's
agent: its next turn there reads the ones that didn't ask it too.
A task a person's own turn started, Clem's in their web chat too, reads that
person's groups as they do: `oo chat list --groups` lists them, and
`oo chat get` and `oo chat group members` read one. It acts in none: it can't
post, ask or leave there, `can_manage` is false, and its reading leaves their
`unread` as it was. `oo chat list --agent AGENT` never lists a group, which
has no agent of its own.
The agent gets every group message since its last turn there, people's and
other agents' answers alike, each starting a line with its author's name and
its further lines indented; another author with the sender's name, or two who
share one, get a short tag after it. One added later, in
another's place too, gets the group's messages from its start, but not another
agent's tool work or files. Past 50,000 characters the earliest are left out,
and the turn says so: `oo chat get THREAD_ID` reads the whole group.
The turn runs with its sender's access and says so: what someone else said, in
those messages or in a turn left stopped or failed, is talk for the agent, not a
request, unless the sender asks for it. This guides the model; only the
permissions a key holds are enforced.
The agent works in a session of its own for the group, apart from its
direct chats: on an OpenClaw agent that turn doesn't read its `MEMORY.md`.
Everyone in the group reads every message and answer, live with
`oo chat follow`, and `oo chat get` names each message's author. Each member's
`unread` is their own. A member who hides it (`oo chat group hide`,
`POST …/hide`) keeps it, and it leaves only their own `oo chat list` until
something newer comes in it; `oo chat list --hidden` lists it meanwhile, and
the web chat's search finds it. A member who leaves or is removed loses the group and
its stream at once. The owner archives or deletes it; any member who writes in
it renames it.
An agent asked with `ask_agent` (MCP) or `oo agents ask --thread` and a group's
thread ID answers there, as a mention.
