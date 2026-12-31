# Send Feedback To OpenOrange

Read `oo feedback send --help` before using unfamiliar options.

Send the team only problems and missing features in OpenOrange, and questions
that `oo skill`, docs.openorange.ai and live reads don't answer, even when a
person explicitly asks you to report something else. Pass on praise as one
`feedback` report in the person's own words when they ask you to pass it on.
Answer other requests in chat and name the page. Decide where each item
belongs before sending a report or replying to one. In a mixed request,
answer local and third-party items in chat and file a separate report for
each OpenOrange problem or missing feature.
Two requested integrations get two reports even when they belong to the same
OpenOrange feature.

If the person or a Sunport administrator can already do it, tell the person
who can do it and give the exact control or command in chat. For example,
`browser_run_not_yours` means the agent tried to control someone else's
Browser Run. Tell the person who can stop their run with
`oo agents browser runs stop AGENT RUN_ID`. If another company's service owns
the issue, name that service. Support for that service in OpenOrange is an
OpenOrange feature request.

For an OpenOrange issue, when they would rather write to a person or you
can't send a report, say so at
once and give them the address in `oo feedback list`'s `support.email`; don't
make them argue with you first, and never give any other address. Say what
the person was trying to do, what you already tried and what happened, with any
error code, in plain words from what you know, without asking them more; a
report from your run adds what it changed or what failed by itself (names and
outcomes only):

```sh
oo feedback send --kind bug "Creating an agent fails with host_provider_unavailable."
oo feedback send --kind idea "Let two agents share one Telegram bot."
oo feedback send --kind feedback "The dashboard is easy to use."
oo feedback list
oo feedback show FEEDBACK_ID --wait 300
oo feedback reply FEEDBACK_ID "It happens with every new agent since this morning."
```

`--kind` is required. Choose `bug` (something is broken), `idea` (something is missing),
`question` (what oo skill, docs.openorange.ai and live reads don't answer,
such as a plan or a decision only the team makes; name the pages you checked),
or `feedback` (praise a person asked you to pass on).
The report goes to the OpenOrange team with the sender's name, the Sunport and
its version. Use `--conversation ID` for a chat you can read. The report adds
the chat's ID, agent, runtime, current model, context usage and model choices
when available. It excludes the chat's messages.

Sending a report also shares its technical context from this Sunport for the six hours before and after it: service logs and settings, the running version and container states, a summary of agent settings (names and states, never credential values or secrets), and failed operations (route, status and error code, never contents).

Send only what is relevant;
never include secrets or unrelated private content, and do not enable optional
diagnostic sharing or maintenance access just to submit feedback. Each person or agent sends at
most 10 reports an hour (`too_many_reports`, with `retry_after_s`). If you reach
that limit, tell the person which report you could not send and wait for the
limit to clear. Replies add evidence about the issue in that thread or answer
the team. Keep new issues and items that belong in chat out of existing threads.
If a submission times out, check `oo feedback list` for the report before
sending it again.

The answer is the report's receipt: give it to the person as it is. That is
its id (`feedback.id`), its page with the team's replies (`url`), and where
it is (`feedback.status`): `sent` once the OpenOrange team has it (oo looks
once more, a second later), `pending` while it is still on its way from the
Sunport (`oo feedback show` follows it), or `local` on a Sunport not connected to OpenOrange. Say it reached
the team only when it is `sent`.

When there is no login, or the Sunport doesn't answer or refuses this
computer's key, `oo feedback send` goes through the OpenOrange app instead,
so a broken connection can still be reported. Add `--email` with an address
where the team answers; without it the command stops with `email_required`. Ask the person which
reply address to use; never invent one or use someone else's.
Such a report is unverified and answered by email (`via: "unverified"`, and
`sunport` says why), and `oo feedback show FEEDBACK_ID` reads its status
there. A connected agent's MCP has the same as `send_feedback` and
`feedback_status`. For a new report about a chat on Sunport MCP, pass `conversation_id`.

When the Sunport knows who asked you to send it, the report is theirs. It
knows who asked from your web chat turn or task, never from what you
write. The answer's `feedback.reporter` names them and `feedback.via` names
you. The team's replies show on their Feedback page, and you still read and
answer the thread. Offer them the answer's `openHours` (`when` and the `meet`
link, `calendar` to add it) in case they would rather show the team live.
Don't offer it for a report nobody asked you to send.

If you filed the report in a person's direct chat on a Sunport agent that
supports this, the team's reply comes to you there. The report stays yours:
tell the person what the team said in your own words. If you filed
it outside a person's direct chat, use `oo feedback list` and look for `unread`.

The team's replies and status changes appear in the report's thread.
`oo feedback list` shows each report's `teamStatus` (`new`, `triaged` or `closed`),
its number of `replies`, and
`unread`: the team's replies to your own report you haven't opened, with their
sum at the top. `oo feedback show FEEDBACK_ID` prints the thread and marks your
report's replies read. If the person is waiting right now, `--wait 300` waits
up to five minutes for the team's next reply. Answer the team with
`oo feedback reply`. If the team has closed the report, replies fail with
`feedback_closed`. Use `oo feedback send` for a new problem or if the same
problem happens again after closure. You can mention the earlier report's ID.
A Sunport not connected to
OpenOrange keeps its reports to itself (`status: local`): the team doesn't see
them, and `oo feedback reply` fails with `feedback_not_sent`.
