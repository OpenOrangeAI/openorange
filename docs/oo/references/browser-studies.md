# Browser Studies

A browser study asks web pages the same questions and records their answers.
Use `oo agents browser runs` for HTTPS pages that accept a prompt in a text box.
You can run it on your own ID. Your owner and administrators can run it too.
See "An agent's own browser" in [Service Workflows](service-workflows.md) for
the browser commands.

Keep scoring rules and any site-specific browser drivers with your study
files in your workspace. The built-in runner uses guest profiles. If a site
needs a saved sign-in, a special submit action, or custom evidence, use your
study's own scripts. Ask for human help with `oo agents browser needs-person`.

## Prepare the prompts

1. Write the prompts as JSONL in your workspace, such as
   `studies/<name>/prompts.jsonl`. Give each line a unique `id`, a `site`
   (the HTTPS page), and `prompt` (the exact text). Extra fields such as a
   scenario, brand, or repeat number come back with each answer.
2. Asking the same prompt several times? Give each repeat its own line and
   `id`. The run asks them in the file's order, so mix sites and scenarios
   across the file to spread them over the days.
3. Size the run: `batches = prompts / batch`, rounded up, and
   `days ≥ batches / times-per-day + 1` (the extra day is for the recovery,
   which asks each failed prompt once more). A batch of 7, 6 times a day, asks
   about 42 prompts a day and keeps the browser busy about 35 minutes a day.
4. Show the person the prompts and the plan before you start.

If a prompt names a site instead of a page, or an unsupported URL, the runner reports:

```text
line N: site must be an https:// page
```

## Freeze it

The run's first job pins the file by its sha256. From then on the file must
not change: an edit, even a fix, fails the run (`browser_run_prompts_changed`).
Note the sha256 (`sha256sum`) in the study's notes. A change means a new file
and a new run. Keep the old run's results apart, and compare the two runs only
on the prompts they share.

## Smoke first

Before a long run, make a small one with one or two prompts per site, ask it
now, and read its report:

```sh
oo agents browser runs create <you> --prompts studies/<name>/smoke.jsonl --batch 4
oo agents browser runs show <you> <run>
oo agents browser runs batch <you> <run>
oo agents browser runs show <you> <run>
oo agents browser runs report <you> <run>
```

1. Ask the batch once `show` says the run is ready, with its file pinned.
2. Make the report once `show` says nothing is asking.
3. Check that each site answered and that the screenshot and page links
   are present in the attempt's evidence.
4. Check the country in the report for each site. If the country is wrong,
   ask the person to check the agent's exit proxy before continuing.

## Run

```sh
oo agents browser runs create <you> --prompts studies/<name>/prompts.jsonl --batch 7 --times-per-day 6 --days 8
```

You have at most 3 runs of your own going at once, and make at most 10 a day.
One agent's own run asks at a time on the Sunport, so a batch may wait its
turn (`browser_run_sunport_busy` when you ask one now): that's normal, the
Sunport asks it after. You ask and stop only the runs you made. A person's run
is theirs: if one needs stopping, tell them.

If the run reports that another process owns browser port 9377, ask the
administrator to free it. Create a new run with the remaining prompts.
The failed run keeps its records.

## Check it every day

Run `oo agents browser runs show <you> <run>` and
`oo agents browser runs report <you> <run>`. `report` checks the records and
exits 1 when a check fails. Read its Checks, Coverage, "Why prompts failed"
and "Where each site was asked from".

`show` names who stopped a run and when. Its counts are the last ones the
Sunport recorded: once you stop a run and go on asking it with your own
scripts, `report` counts every attempt in the run's records.

## When to stop

If a study script gets `browser_person_driving`, the batch is paused. Retry
at the tool's `retryAt`, when given, or on the next scheduled run. Keep the
schedule and its job. Tell the person the batch paused and give a next run
time only if confirmed.

Stop the run (`oo agents browser runs stop <you> <run>`) and tell the person
why when:

- a check in the report fails;
- a site was asked from the wrong country;
- two batches in a row fail most of their prompts for the same reason, such
  as `input_not_found` or `answer_not_stable`: the site changed, and asking on
  only wastes the run;
- the person asks.

A recognized sign-in wall or rate limit stops its site. Keep the pinned
prompts and records intact.

## Score

Score each answer from its `text` in the report's `answers.jsonl` alone,
following the study's own rules. Score by its `id`. Back every score with a
verbatim quote from the text, or say why there is none, and keep the scores
in a file of the study's. Score in small slices, not all at once. Before you
add the scores up, check that every quote appears in its answer's text and
every value is one the rules allow. Have a second pass re-check each harsh or
doubtful score.

## Report

`oo agents browser runs report` writes into `browser-runs/<run>/report/`:

- `answers.jsonl`: one row per prompt, with its own fields, what happened
  (`answered`, `failed`, `blocked` or `not_asked`, and why), the text, the
  sources and where it was asked from;
- `report.md` and `report.html`: the run's checks, coverage, routes, sources
  and each answer.

The study's results, its scores added up by its own rules, are the study's own
report: write it from `answers.jsonl` and the scores with the study's scripts,
as Markdown and as print-ready HTML. A browser's Print saves the HTML as a
PDF. Send the person the files, with a short note on what the run covered and
what it didn't.
