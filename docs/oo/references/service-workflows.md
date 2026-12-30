# Service Workflows

## Services

```sh
oo services catalog
oo services list
oo services get webSearch
oo services add nova
oo services add nova --name nova-ui
oo services add --machines nova vega
oo services add --machines nova vega --name machines
oo services agents add SERVICE_ID atlas
oo services agents remove SERVICE_ID vega
oo services retry SERVICE_ID
oo services sign-in SERVICE_ID on
oo services remove SERVICE_ID
```

`oo services catalog` shows every service the Sunport offers, in the words
of its service catalog: what each is, when to use it, what you get, what it
costs here, how long setting it up takes and who may add it, with the `oo`
command or dashboard page that adds it (`--json` for JSON). Any key reads it,
an agent's own included; prices show only to a key that may read billing
(`billing.read`), and to anyone else each cost says how the service is paid
for. When someone describes a need, suggest the matching service with its
cost, and add it only if that person may.

`oo services list` shows what agents can use besides models (`services`), the
services added here from Apps & tools › Add a service with their address, agents and
status (`added`), and what can be added, for which agents (`canAdd`);
`oo services get ID` shows one of those `services` as its page does, with this
month's calls by agent. `oo
services add AGENT` adds what an administrator adds there: an OpenClaw 2.0
dashboard, the agent's own Control UI at an address of its own behind the
OpenOrange sign-in, for one OpenClaw agent on a VM of its own. Its first label
is the agent's ID unless `--name` gives one. It is `routing` until OpenOrange
says its name answers on public DNS, usually a minute or two, then `live`.
For an owner-managed site domain, `added` also returns `dnsManagement: "external"`
and `dnsRecords`: create those exact records at your DNS provider and update them
when the target changes. OpenOrange does not manage or remove those records;
readiness still waits for DNS and HTTPS checks. The service status page shows
the same instructions. This does not enable VM routes outside OpenOrange's managed zone.
Read it back with `oo services list`: while a service waits, the Sunport asks
OpenOrange again by itself, at most once a minute, and `oo vm domains
refresh` asks at once. Until it is `live` its `url` is null, and
an agent's own `url` stays null until its gateway accepts the dashboard:
before then the address doesn't resolve. `oo
services remove ID` takes it down, and its entry stays as history. Each item in
`added` has its `setup`: its steps (`reserve`, `publish`, each `agent`,
`live`), each `done`, `current`, `failed` or `waiting` with its times; a
`live` step still waiting may have `reason: question_failed` with the last
check's `code`, or a `note` from OpenOrange about why it isn't ready. Go live
fails if OpenOrange stops listing the address (`site_unlisted`), is taking
it down (`site_withdrawn`), or can't confirm it within 30 minutes
(`site_live_timeout`). Site safety failures (`site_taken_down`) need
OpenOrange support. The Sunport keeps checking and accepts a later ready
answer. A failed step has
`failure`: why (`reason`, such as `platform_update`, which
needs an update on OpenOrange's side that removing and adding it again doesn't fix),
whether a retry can help (`retry`), and the job's own `code` and `message`.
`oo services retry ID` runs the failed steps again, as Retry on its page does.
It can republish a missing or timed-out address. Only a person with
`services.write` on `services/machines` can retry the Machines service. Retry
also reconnects a dashboard whose gateway wasn't updated.
An `agent` step whose agent's updates are held stays `current` with `reason`
`held`, and the setup `waiting`, not failed: its gateway update waits for the
hold, and `oo agents release` sends it again.
All three need `services.write` and `jobs.create` on `services/*`:
administrators hold them, and an agent only when an administrator grants them.
Add, retry or remove a service only when someone asks for it.
`oo services sign-in ID on|off` sets whether the service asks for the
OpenOrange sign-in at its address, as the switch on its page does, with
`services.write` on it. `off` opens it to anyone with its address: turn it off
only when the person who manages it asks. An OpenClaw 2.0 dashboard always
asks (`sign_in_required`). `oo services add --machines AGENT...` adds the
Sunport's one Machines service, for the agents computers may be given to and
so their side bots, at `nodes.<domain>` (or `nodes-2` and on while that is
taken) unless `--name LABEL` names its first label, and `oo services remove ID`
takes it down once no machine uses it (`service_has_machines`). Both are a
person's, with `services.write` on `services/machines`, never an agent's own
key (`user_credential_required`); Clem makes them only as the person who asked.
`oo machines` handles its machines (below).

### Edit a live Machines service

`oo services agents add SERVICE_ID AGENT...` publishes eligible VM agents at the existing service address. Use `oo services agents remove SERVICE_ID AGENT...` after their live pairings have ended. Keep at least one agent on the service. A person's key needs `services.write` on `services/machines`, plus `services.write` and `jobs.create` on `services/*` for the publish job.

`oo machines pair MACHINE_ID AGENT` grants access to an approved computer or an active VM machine. Choose the level and allowlist, use `--file-fetch` at full access, and use `--expires` with a UTC timestamp if the grant ends. `oo machines revoke` ends one grant. `oo machines agents add` and `remove` are equivalent commands.

If a paired computer has never checked in for grant sync or its last check-in
is more than five minutes old, `oo machines pair` includes `upgradeLine`. Run
the line once on the computer as the user who originally installed it. The
command is also on the computer's **Apps & tools › Machines** card. Use the Sunport's
web address in the following commands. On Windows, run the command in a regular PowerShell or
command prompt.

```powershell
powershell -NoProfile -Command "[Net.ServicePointManager]::SecurityProtocol = 'Tls12'; & ([scriptblock]::Create((irm https://web.sunport.example/machine.ps1))) -Upgrade"
```

On Linux or macOS, run the shell command.

```sh
curl -fsSL https://web.sunport.example/machine | sh -s -- --upgrade
```

The upgrade reuses the saved credentials and profiles, so existing agents stay
connected and the machine keeps its approval. The helper then syncs grants about
once a minute. An owner-locked computer requires local control of its grants.

The Machines API includes the nullable `lastSyncedAt` and the boolean
`syncActive` on machine details. A successful computer pairing also returns
these fields with `os` under `machine`.

For web search, `oo services get webSearch` also has `providers`. It lists the
search engines a Sunport can use: the one in use (`current`), each one's price
per search in US dollars (`listUsd`, as OpenOrange priced this month's searches
through it, else the list price OpenOrange's served catalog gives its meter),
its meter's row this month (`usage`) and this Sunport's calls through it.
`listUsd` is null for an engine without a `meter`, which is free (DuckDuckGo),
and for a metered one whose price the catalog doesn't list yet, which is never
free: say its price isn't known. The service's own
`usage` adds up their meters, each search at its own engine's price, and
`unitListUsd` is the engine's in use. The prices and meter rows come with
`billing.read`; without it the service and its engines have no `listUsd`,
`unitListUsd` or `usage`.

An administrator switches the engine with `oo services search-engine
duckduckgo|brave|exa|youcom`, or with **Switch** in Apps & tools › Web search, with
`services.write` on `services/webSearch`. DuckDuckGo is free. Brave, Exa and
You.com (`youcom`) are charged to the team per search. Exa may use search
queries to train its models by default: say so when someone picks it. Nothing
asks again, and the Sunport doesn't redeploy: the dashboard stays up, Clem's
gateway restarts on the new engine, then each running OpenClaw agent on a VM
refreshes, one at a time.

Read how it went in `engineSwitch` on `oo services get webSearch`: `engine` is
the one in effect and `state` is `applying`, `waiting` (the Sunport is busy or
OpenOrange can't take it yet; it keeps trying), `refreshing` (with the agents
in `refreshing`), `done` or `failed` (with `error`; nothing changed).
`notReached` names every agent the engine didn't reach: tell the person who
asked, by name:

- `web_search:not_managed`: Hermes, a harness runtime or an adopted agent. It
  keeps its own search.
- `web_search:still_on_<engine>`, `web_search:not_refreshed`: the refresh didn't
  finish. The next update tries again.

A stopped agent isn't named; it takes the engine at the next update after it
starts. If `oo services search-engine` answers `web_search_switch_running`,
wait for the running one.
`error` says why a switch
failed: `web_search_provider_unsupported` means this release can't run that
engine (update the Sunport), `web_search_provider_not_configured` that
OpenOrange has no account with it (tell the OpenOrange team with `oo feedback
send`), and `web_search_switch_unavailable` that the Sunport or OpenOrange
predates switching, or the Sunport isn't connected to OpenOrange (update it, or connect it).
A local Sunport run from a checkout keeps the engine its install sets, so it
always answers `web_search_switch_unavailable`.

## Shared browsers

A shared browser is one browser on its own machine that agents and chosen
people use together. People watch it on its screen in the dashboard, and
browse there in a tab of their own; agents act in it with `oo browser` or the
MCP tools. An administrator sets one up in
the dashboard (Apps & tools › Shared browser) or with `oo browser create`, and
chooses who may watch it (`browsers.view`) and who may use it
(`browsers.use`), on `browsers/<id>`.

```sh
oo browser list
oo browser act BROWSER_ID open --page https://example.com/login
oo browser act BROWSER_ID snapshot --tab TAB_ID
oo browser act BROWSER_ID screenshot --tab TAB_ID --out page.png
oo browser act BROWSER_ID click --tab TAB_ID --ref e12
oo browser act BROWSER_ID type --tab TAB_ID --ref e14 --text "Quarterly report"
oo browser act BROWSER_ID upload --tab TAB_ID --ref e15 --file video.mp4
oo browser needs-person BROWSER_ID "Log in to the supplier site"
oo browser done BROWSER_ID
```

`screenshot --out` checks that the PNG is complete before it writes the file.
If the response lacks one, oo reports `invalid_response` and keeps the old file.
Without `--out`, oo prints the response as JSON.

To put a file in a site's file input, such as a video or a profile photo,
use `upload` with the file on your machine: never click the site's Choose File,
which opens the browser's own file picker on its screen. `--ref` (or
`--selector`) names the input from the snapshot: the file input, its label, or
the button that opens its picker, such as Change photo, so a profile's photo
and banner each go where you mean. Without either, a page with one file input
takes it there; one with several answers `browser_upload_choose_input`, and you
name one. The site sees the file's name, so give it the right
extension. A file is up to 16 GiB and stays on the browser's machine until
the tab closes; it takes your turn like any action, and an answer with
`"outcome": "not_sent"` means the page is untouched, so send it again. A
browser installed before uploads answers `browser_upload_needs_install`: ask
an administrator to install it again.

Each action takes your turn. While another agent works, an action answers
`browser_busy`, and while a person helps an agent, `browser_person_driving`.
In chat, wait for Done. For scheduled or background work, treat
`browser_person_driving` as a pause and retry at the tool's `retryAt`, if
provided, or on the next scheduled run. Keep the schedule and its job. Tell
the person the attempt paused and give a next run time only if confirmed.
People take no turn: they may browse in tabs of
their own while you work, on the screen or with their own key, so leave the
tabs you didn't open alone. When a site needs a person, such as to log in or
to pass a check you must not, `oo browser needs-person` asks for one and
returns the `link` to the browser's page: send it to them, and never ask for
passwords or codes in chat. In a web chat (`card: true`), the chat shows your
ask as a card with **Open the shared browser** instead: say only what you
need, in one short sentence without the link (`next`). You stay paused until the person who helps presses
Done there; then your turn goes on. An ask nobody takes up ends after 30
minutes. `oo browser done` ends your turn and withdraws your ask; a person
helping may run it with their own key instead of pressing Done.
An administrator who manages the browser ends someone else's help with it too,
as End their help on the page does.
`oo browser handoff` and `release` are the old names of `needs-person` and
`done`, and still work. An answer with `"outcome": "unknown"` means the action
may have happened: snapshot the tab before deciding what to do, and never
repeat a submission blindly. The browser's log records who did what, and on
which site, never typed text or a file's name.

### Setting one up

Setting a browser up and removing it need `browsers.manage` on it and
`hosts.manage`, as the Servers page does, and `jobs.create` for its jobs; a
person does it as an administrator. Clem does it with its own key.

```sh
oo browser create "Supplier portals" --size standard-4-8-60
oo browser show BROWSER_ID
oo browser install BROWSER_ID
oo browser remove BROWSER_ID
```

`oo browser create` plans the browser's VM, on OpenOrange capacity without a
public IP unless `--public-ip`, and prints the `link` to the browser's page.
Whoever manages the browser (`browsers.manage`) and holds the compute
permissions (`hosts.manage` and `jobs.create`) creates the VM with `oo browser
vm BROWSER_ID`, an agent's key or an administrator's (a member's is refused
with `admin_required`), and an administrator can with Create VM on that page; Clem does it as the administrator who
asked it in chat when one did (see "Clem acts for the administrator
who asked"). `oo browser show` then reads `awaiting_approval`, `creating`,
`awaiting_install`, `installing` and `ready`.

The page installs the browser once the VM is made, and `oo browser install`
does too; installing again repairs it and keeps its logins. The install runs as
root on the browser's VM. Clem installs it as the
administrator who asked it in chat; any other agent needs a root grant there,
which a person approves:

```sh
oo vm request BROWSER_ID --level root --for 1h --reason "Install the shared browser"
```

If you started the install, `oo jobs list` shows it while you have Sunport
access. Use `oo jobs get JOB_ID` for its status, phase and failure. Clem can
check it for you in a direct administrator turn. The browser's page shows the
same failure.

`oo browser plan` makes a new plan when the last one failed or expired.
`oo browser remove` takes the browser's name and removes its VM, with the
logins and downloads in it.

### Giving an agent access

Who may use a browser changes only with a person's decision: the API refuses an
agent's own grant changes. `oo browser access` gives the access at once for a
person who manages access (`access.manage`) with their own key, and for Clem
when an administrator asked it in web chat. Anyone else
gets the `link` to the browser's page with the agent and the access filled in:
send it to an administrator, who checks it and confirms in one click. That
works for a browser you can't see yet too, by the ID a person gave you: the
answer is the same whether or not the ID names a browser.

```sh
oo browser access BROWSER_ID --agent sales-assistant
oo browser access BROWSER_ID --agent sales-assistant --level view
```

`--level use`, the default, lets the agent drive the browser, taking turns with
other agents; `view` lets it see the browser and who drives, and nothing more.
When the agent has that access already, the answer is `"already": true`, with
no link.

```sh
oo browser people BROWSER_ID
```

`oo browser people` lists who may use the browser, as its page does: each
person with their level on it and their own exact grants on it, and the agents
with theirs (`agents` is null unless you may read the list of agents). It needs
`people.read` on everything, with no person denied, besides managing the
browser.

## An agent's own browser

A managed OpenClaw VM uses Camoufox by default. Change the default with
`oo agents browser engine AGENT camoufox|lightpanda`. Agents can set their own
default while a turn is running. Remove an exit proxy before choosing the
Lightpanda default.

In a `managed_browser` call to `direct`, choose `engine: "camoufox"` for saved
logins, live view, human help, and exit proxies. Choose `engine: "lightpanda"`
for quick reads, screenshots, and simple forms through evaluate. Use different
`browser` names with `open` or `cdp` for parallel Lightpanda journeys; `cdp`
returns a loopback WebSocket URL for scripts on the VM. Use `stop` for each
process when done.

An OpenClaw, Hermes, Claude, Codex, Gemini CLI, OpenCode or Pi agent on a VM of
its own has a Camoufox browser there, with one set of logins for all its chats.
A coding agent with a workspace per person has none. Its chat's Browser panel
shows it live to whoever may open the agent's dashboard. Someone who needs
logins of their own gets an agent of their own.

When a site needs a person (a login, 2FA, a CAPTCHA you must not solve), call
your `browser_needs_person` tool with a `reason`, and the `url` when it isn't
the page in front. Without that tool, use `oo` with your own agent ID (`oo me`
shows it):

```sh
oo agents browser needs-person nova --reason "Log in to the supplier portal" --page https://example.com/login
oo agents browser status nova
oo agents browser done nova
```

Asking requires the browser to be on its live screen. If the browser or display
does not answer, it returns `agent_screen_not_ready` instead of a help link:
report that blocker, without asking for a password or code in chat.

In a web chat, the chat shows the person your request with **Open ‹agent›'s
browser** and **Done**: say in one short line what you need, without the link or steps.
Anywhere else, put the `link` it returns in your reply exactly as it is, and
never just ask them to log in. Never ask for passwords or codes in chat. Your owner or an administrator presses Help, does it in
your browser and presses Done; the person whose message you're answering comes first, if they may act. Until then your browser waits: its calls answer
`browser_person_driving`. You're told as soon as they press Done, so don't ask
them to tell you. Done only means they pressed it, not that the sign-in or step
worked: check the page yourself before you say it succeeded; after `oo`, `oo agents browser status AGENT_ID` says whether
your ask is still open and how the last one ended. An ask nobody takes up ends after 30 minutes, and help
after 10 minutes without the helper's input. Asking again answers the open ask
(`"already": true`). If you no longer need the person, take your ask back while
nobody helps yet: your tool with `withdraw: true`, or `oo agents browser done`. Without a live view the ask is refused (`agent_screen_not_ready`):
ask the person to do it themselves, still never for a password or code in chat.

When only a website's "are you human" check (a CAPTCHA) is in the way, add
`--check`. People may have chosen not to be asked about those: then it returns
`agent_browser_check_help_off`, so close that page and take another way,
without asking in chat. `oo agents browser status` with your own ID says so
too. Your owner with settings access and the administrators choose it for you,
and the Sunport's settings for every agent without its own choice; you can't:

```sh
oo agents browser needs-person nova --reason "Pass the check on the search page" --check
oo agents browser check-help nova
oo agents browser check-help nova --off
oo agents browser check-help nova --default
```

Your browser stays open between your runs, with its tabs and logins: leave
them open. Your owner and the administrators watch the tab in front on your
screen and click and type in it, with your logins. When they mean the page on
the screen, work in that tab (OpenClaw's `tabs` marks it `front: true`; a
Hermes task starts in it), and read the page before acting, as they may have
changed it. They may click and type while you work: nothing locks.

```sh
oo agents browser open nova --page https://example.com
```

`oo agents browser open AGENT_ID` starts the browser when it isn't open, on
a search page when it has no tab, or opens `--page` in a new tab, and prints
the `link` to the agent's Screen page,
its browser without the chat. Acting in an agent's browser (opening it, typing in it,
helping, Done) takes `hosts.vm.admin` on the agent, which administrators hold,
and its owner where owners may change their agents' settings and they manage
every agent on its VM. It's a person's own, with their sign-in or key: never an
agent's, nor Clem's for them (`permission_denied`). Asked to open or show your
own browser, send the person the Screen page link your refusal names.
When the agent's VM has too little memory to start the browser, `open` explains
the refusal (`agent_browser_memory_low`).
New agents can chat while their own browser is being set up. Use `oo agents
browser status AGENT_ID` to see the progress. If setup fails, `oo agents
browser open AGENT_ID` without `--page` retries it with the same permissions
as **Retry browser setup** in the dashboard.
`oo agents browser status AGENT_ID` says whether it's open (on its screen, off
it, or not open) and prints that `link` for whoever may watch. If an OpenClaw
agent's browser closed because the VM ran out of memory, its status says why.
The browser restarts, closing its tabs (its logins stay), once it uses more
memory than its limit: 65% of the VM's memory by default. `status` says the
limit and how often it restarted for memory in the last 24 hours. If yours
restarts while you work, such as with many logged-in sites open, raise it
yourself; your owner (with settings access) and the administrators may too.
The VM bounds it; `default` goes back. It changes at once, with no restart,
and holds after updates. While a person uses the browser or you wait for one,
it doesn't restart for memory:

```sh
oo agents browser memory nova
oo agents browser memory nova 4800
oo agents browser memory nova default
```

`oo agents browser done AGENT_ID` gives the browser back, but doesn't tell a
web chat that asked to go on, as Done in that chat does. `oo agents browser
release AGENT_ID` lets the person helping go (yourself, or as an administrator
someone else) and keeps the ask open for someone else to press Help.

Each of these agents may also have a desktop beside its browser, a Hermes only
when native: XFCE on its VM, which it uses with its computer tool (OpenClaw's
`computer`, Hermes's `computer_use`, a coding agent's `desktop`), and which
people watch and use on its Screen page. A new agent has it on, and on a
public Sunport an agent made before gets it once, idle, in the 2 hours after
the Sunport's update, unless someone turned it off (`off` on one that has none
yet keeps it off); its owner (with settings access) or an administrator turns
it off or on, with `hosts.vm.admin` on the agent:

```sh
oo agents desktop status nova
oo agents desktop on nova
oo agents desktop open nova
oo agents desktop off nova
```

An owner holds `hosts.vm.admin` on an agent only while they manage every agent
on its VM, for the desktop and the exit proxy below alike.
If setup failed while the switch is on, `oo agents desktop open nova` retries it,
even if the Screen has never come up. Check `status` again after setup finishes.
`on` sets it up: the VM gets the desktop's
packages and an OpenClaw or Hermes agent restarts once onto it, a few minutes
the first time.
`off` stops it, closing whatever is open there, and frees its
memory. Both ask first (`--yes` once the person confirmed it in chat), and
turning it on through Clem waits for a click on its card. `status` says how it
is: off, being set up, on (and whether it runs), being turned off, or why its
last change failed. `open` prints its Screen page's link with the desktop in
front, for whoever may watch it, and starts a desktop that stopped again for
its owner and the administrators. On the desktop, take a screenshot before
acting: people may be using it too. Your browser keeps its own screen.
With your own agent ID, `status` says your own desktop's switch and state.

When a site blocks your VM's own address and you run on OpenClaw or Hermes, your
owner (with settings access) or an administrator, with the same
`hosts.vm.admin`, may send your browser out through an exit proxy: an
`http://` or `socks5://` host and port, such as a
forwarder on your VM or a remote proxy. An HTTP proxy's login is two of your
secrets, by name; a SOCKS proxy takes none. `--bypass` names sites you reach
directly instead, such as one that refuses the proxy's country: up to 32 domain names,
each covering every name under it:

```sh
oo agents browser proxy nova
oo agents browser proxy nova --server socks5://127.0.0.1:1080
oo agents browser proxy nova --server http://proxy.example.com:3128 --username-secret PROXY_USER --password-secret PROXY_PASSWORD
oo agents browser proxy nova --server http://192.0.2.80:3128 --bypass chatgpt.com,openai.com
oo agents browser proxy nova --off
```

The browser starts again on it once it's idle, with its logins; its open tabs
close. Setting one through Clem waits for a click on its card. A page that
fails with `browser_proxy_unavailable` didn't get through the proxy: that's
not the site blocking you, so say so instead of trying another way round it.

The same people make browser runs: a frozen list of prompts in the agent's
workspace, asked of web assistants in its browser a batch at a time, each in a
new profile of its own, now or a few times a day until the run ends. So does
the agent itself, on its own ID with its own key: at most 3 runs of its own
going at once and 10 a day (`browser_run_limit`), and it asks and stops only
the runs it made. For `browser_run_not_yours`, give the command from the
response to the run's creator, the agent's owner or a Sunport administrator.
One agent's own run asks at a time on
the Sunport; another waits its turn (`browser_run_sunport_busy` when you ask a
batch now). The file
is JSONL, one prompt a line with an `id`, a `site` (an HTTPS page with a
text box) and `prompt` (the exact text). The first job pins the file. If the
file changes, the run stops. A recognized sign-in wall or rate limit stops
its site for the run. A scheduled run ends when its days pass. Allow an extra day for the recovery that asks
each failed prompt once more. The answers and their evidence stay in
`browser-runs/<run>/` in the workspace.

```sh
oo agents browser runs create nova --prompts study/prompts.jsonl --batch 2
oo agents browser runs create nova --prompts study/prompts.jsonl --batch 7 --times-per-day 6 --days 7
oo agents browser runs list nova
oo agents browser runs show nova brn-1a2b3c4d5e6f7a8b
oo agents browser runs batch nova brn-1a2b3c4d5e6f7a8b
oo agents browser runs stop nova brn-1a2b3c4d5e6f7a8b
oo agents browser runs report nova brn-1a2b3c4d5e6f7a8b
```

`report`, in the agent's workspace or with `--dir` on a copy of its folder,
checks the run's records against the Sunport's pin and writes
`answers.jsonl` (one row per prompt), `report.md` and a print-ready
`report.html` into `browser-runs/<run>/report/`. A whole study, from the
prompts to its scored report: [browser-studies](browser-studies.md).

## Choosing an integration

To connect a tool or a service, use the first of these that does the job:

1. **A skill.** Your runtime ships skills and installs more: `openclaw skills
   search` and `openclaw skills install` on OpenClaw, `hermes skills search`
   and `hermes skills install` on Hermes.
2. **An MCP server**, the service's own if it has one (see Connect MCP servers
   and accounts).
3. **A command-line tool**, the service's own: install its official Linux
   release yourself, checking its published checksums.
4. **Its API**, with a key.

Prefer what your runtime ships to anything you write yourself. Connect as many
as people ask for: any number of skills, servers, tools and accounts, for any
service. A secret comes through `request_secret` (see An agent's secrets),
never through chat. An MCP server that needs one reads it so:

- **OpenClaw, a command (stdio) server:** set its env `OPENORANGE_KEYS_FILE`
  to `${OPENORANGE_KEYS_FILE}` and start it with
  `sh -c '. "$OPENORANGE_KEYS_FILE" && exec SERVER'`. A new key reaches it
  when OpenClaw next starts the server. A remote server's key header goes in
  Settings › MCP (below).
- **Hermes:** `${NAME}` in a server's headers comes from your `.env`, where
  your keys are written. A new key works from Hermes' next try, within about
  10 minutes.

A sign-in by link comes back to your own address, your dashboard. A person's
own sign-in happens only in their direct message with you: from web chat or a
group, ask them to message you directly.

### 3D worlds with World Labs

When a person asks for a 3D world, a space they can walk through, from words, a
photo, a few photos or a short video, make it with World Labs' World API
(Marble), on their own World Labs account and key.

- **Their key, for them alone.** Ask with `request_secret`:
  `name: "WORLDLABS_API_KEY"`, `why: "Make 3D worlds on your own World Labs
  account"`, `help_url: "https://platform.worldlabs.ai"`, and always
  `for: "me"`, even for someone who manages you: World Labs' terms forbid
  sharing a key, so it is used only for them, in their own direct message or web
  chat with you. They buy credits and create the key there; you never sign up or
  buy anything.
- **Ask before each paid run, with its price.** World Labs' prices (read
  2026-10-28; check https://docs.worldlabs.ai/api/pricing if in doubt): $1 buys
  1,250 credits. A draft world (`marble-1.0-draft`) costs 150–250 credits,
  about $0.12–0.20; a full world (`marble-1.1`) 1,500–1,600, about $1.20–1.30;
  `marble-1.1-plus` up to 3,100. A run started on a low balance can go below
  zero, which World Labs bills to their card. Offer a draft first, and name the
  model in every request.
- **Make it.** If `WORLDLABS_API_KEY` isn't set in your command, run
  `. "$OPENORANGE_KEYS_FILE"` first. Write the request to a file and send the
  file, never a photo inline in the command:

  ```sh
  python3 - > world.json <<'EOF'
  import json
  print(json.dumps({"display_name": "Lobby concept", "model": "marble-1.0-draft",
      "world_prompt": {"type": "text", "text_prompt": "A bright hotel lobby with plants"}}))
  EOF
  curl -sS https://api.worldlabs.ai/marble/v1/worlds:generate \
    -H "WLT-Api-Key: $WORLDLABS_API_KEY" -H 'content-type: application/json' -d @world.json
  ```

  - **A photo of up to 10 MB:** in the script, `import base64` and send
    `"world_prompt": {"type": "image",
    "image_prompt": {"source": "data_base64", "data_base64":
    base64.b64encode(open("photo.jpg", "rb").read()).decode(), "extension":
    "jpg"}}`.
  - **A public URL of up to 20 MB:** `{"source": "uri", "uri": "https://…"}`.
  - **Several photos:** `"type": "multi-image"` with up to 4
    `{"azimuth": <degrees>, "content": {…}}`.
  - **A larger file, or a video of up to 100 MB:** upload it first.
    1. `POST https://api.worldlabs.ai/marble/v1/media-assets:prepare_upload`
       with `{"file_name": "walkthrough.mp4", "kind": "video", "extension":
       "mp4"}`.
    2. PUT the file to the answer's `upload_info.upload_url`, with the headers
       in its `upload_info.required_headers`.
    3. Use `{"source": "media_asset", "media_asset_id":
       <media_asset.media_asset_id>}` in `"type": "video"` with
       `video_prompt`, or in an image prompt.
- **Wait for it.** The answer names an `operation_id`, and a world takes about
  5 minutes. Read `GET https://api.worldlabs.ai/marble/v1/operations/<id>`
  (same header) every 15 seconds until `done` is true. If `error` is set, tell
  the person its message. Never send the same request again: each start is
  charged. About 3 starts a minute and 60 an hour are allowed; after a 429,
  wait as `Retry-After` says.
- **Give it to them.** The finished operation's `response` holds the world, and
  `GET https://api.worldlabs.ai/marble/v1/worlds/<metadata.world_id>` reads it
  again later. It gives:
  - `world_marble_url`, the world in World Labs' viewer, private to their
    account unless they share it;
  - `assets.thumbnail_url` and `assets.imagery.pano_url`;
  - the 3D files: `assets.splats.spz_urls`, by size (`100k`, `500k`,
    `full_res`), and `assets.mesh.collider_mesh_url` (GLB).

  Download the thumbnail and panorama, and reply with the link and those two
  images as files. A `.spz` or `.glb` isn't a file a reply can carry. Zip the
  `500k` or `100k` splats or the mesh if the zip stays within 20 MB (zipping
  doesn't shrink a `.spz`), or give their links. Say the world was made with
  World Labs.
- **When it fails:**
  - 401 or 403: the key is wrong; use `report_secret_problem`.
  - 402: their credits ran out; they add credits.
  - 400 or 422: read `detail`. If it names a field of your request, fix the
    request. If World Labs refused the content, tell the person.
  - 500 when starting a world: none was started; wait a minute, then try once
    more.

## Connect MCP servers and accounts

An agent connects as many MCP servers, Google accounts and other services as
people ask for. It runs on a remote VM, so a sign-in that comes back to
`127.0.0.1` or `localhost` lands on the person's own computer and never
reaches it.

- **Your own address.** To finish sign-ins by link, you need your own
  dashboard: an OpenClaw 2.0 dashboard, whose address `oo services list` shows.
  Without one, ask your owner to add it in Apps & tools, or Clem with
  `oo services add AGENT_ID`. Your gateway then has that address as
  `gateway.publicOrigin`, and sign-ins come back to it by themselves. A
  dashboard that also opens other agents can't take them. If a sign-in still
  says `gateway.publicOrigin` is not configured, ask an administrator or Clem
  to run `oo services retry SERVICE_ID` for your dashboard once.
- **OpenClaw, an MCP server that signs in with OAuth.** Make its sign-in per
  person, so the provider sends each person back to you:

  ```sh
  openclaw mcp set NAME '{"url":"https://mcp.example.com/mcp","transport":"streamable-http","auth":"oauth","oauth":{"identity":"per-requester"}}'
  ```

  Its `connect` tool gives the person you're talking to their own sign-in
  link: send it to them. Once they sign in, its tools work from their next
  message. Each person connects their own account; a schedule has none. This
  works only in a person's own direct message with you (Telegram, Slack or
  Mattermost): such a server's tools refuse anywhere else. There it goes by the
  sender the chat app names, so a post an app makes there with the person's own
  access counts as them. Web chat can't tell
  people apart for it, other people's messages in a group could steer what it
  does with someone's account, and a schedule, a sub-agent or your dashboard
  has no one person. Ask the person to message you directly.
- **OpenClaw, one account for everyone, schedules included.** Run
  `openclaw mcp login NAME` and send your owner the link it prints. Their
  browser then ends on a `127.0.0.1` page that doesn't load: they send you the
  `code` from that page's address, and `openclaw mcp login NAME --code CODE`
  saves it. The dashboard's own Sign in (Settings › MCP) needs a newer OpenClaw.
- **Hermes.** Install its skill for remote gateways,
  `hermes skills install official/mcp/mcp-oauth-remote-gateway`, and follow
  it, or its paste-back: the person sends you the address their browser ended
  on.
- **An MCP server that takes an API key** gets it as a header
  (`"headers": {"Authorization": "Bearer …"}`), not OAuth. Ask your owner to
  enter it in your dashboard's Settings › MCP.
- **Other keys and passwords** (OpenClaw): ask with your `secrets` tool. In a
  chat app it sends a link to a form on your dashboard, which only people who
  may open your dashboard can use; the value never enters the chat or reaches
  you.
- When your logs say a server "requires OAuth authorization", start its
  sign-in and send your owner the link without being asked.
- Send sign-in links, and take codes back, only in a private chat with the
  person signing in, never in a group: whoever opens a link connects their
  account for the person it was made for.
- A skill that needs a command-line tool you don't have: install the tool's
  official Linux release yourself, checking its published checksums; there is
  no Homebrew. For example `gog`, the Google Workspace CLI that OpenClaw's gog
  skill uses and Hermes runs from its terminal, has Linux builds on its
  releases at github.com/openclaw/gogcli. It takes any number of Google
  accounts: `gog auth add EMAIL --remote --step 1` prints the link to send,
  `gog auth add EMAIL --remote --step 2 --auth-url URL` finishes with the
  address the person's browser ended on, and `--account EMAIL` picks one
  account for a command. That is your own sign-in, outside OpenOrange's
  Google connections: it gets none of their per-agent permissions, owner
  approvals or audit, as the skill's Connect Google Workspace says.

## Hosted apps

A hosted app is an app such as Forgejo on a VM of its own, at an address under
the Sunport's domain, with its own sign-in. People sign in there. Administrators
can follow the install job listed by `oo apps list` with `oo jobs get JOB_ID`
or `oo jobs wait JOB_ID`.

For an account of your own in Forgejo, the default-off agent credential feature works for
container and VM agents alike: an administrator enables it with their own
unrestricted `oo apps agent-credentials --set on` and gives your agent an
explicit `services.use` grant on `services/APP_ID`. With your own agent key,
not a person's turn credential, run `oo apps credential APP_ID --output FILE --wait 120`.
It follows the same credential endpoint until ready, saving a mode-0600 JSON file,
never printing the token. An API refusal or enrollment failure stops the wait;
a timeout leaves the file unchanged without cancelling enrollment. Without
`--wait`, `state: creating` means repeat this command with `--overwrite` to check
again. Its job ID is diagnostic, not readable through `oo jobs get` or `wait`.
API callers repeat `POST /api/v1/hosted-apps/APP_ID/credential` with `{}` as the
same agent, until it returns the credential or an error.
The ready file has `username`, `token` and `url`; use it locally, never show it
in a chat or put its token in a command argument or URL. Wildcard grants,
people, Clem, delegated/connected identities and another agent do not qualify.
Removing the exact app grant stops retrieval and queues token revocation even
when the feature is switched off; remote revocation waits for a reachable app.
`oo apps tokens` remains personal and ordinary secret-write refusals remain.
Existing Forgejo installations need **Install again** to receive package 15.0.9+1,
including its agent hook and people-job helper, before agent credentials work.
Run `oo apps update APP_ID` to apply the first-sign-in and administrator demotion
fix on an existing Forgejo app.
Updating Forgejo also enables access reconciliation. When a person loses
access, Forgejo blocks their existing sessions and revokes their personal
access tokens. If access returns, an unexpired browser session may work again.

For `oo apps credential`, 403 `hosted_app_agent_grant_required` means the agent
needs an exact `services.use` grant on the app. `agent_own_identity_required`
means the request needs the managed agent's own key.
409 `hosted_app_agent_busy` means retry.
`hosted_app_agent_username_taken` means an administrator must resolve the Forgejo
username conflict and remove then restore the app grant before retrying.

On Mattermost an agent's account is its bot, which `oo agents channels
mattermost AGENT` makes through the Sunport's Mattermost app
([chat-and-channels](chat-and-channels.md)), never on a VM. For other apps the
manual VM-only workflow still requires verified SSH access and records command
output/file contents in its jobs; do not try it for an agent without a VM.

```sh
oo apps list
oo apps show APP_ID
```

`oo apps list` shows the apps you may see, each with its `status`, and its
address (`url`) once it is `live`: before then it has none, so don't guess or
look one up. `oo apps show APP_ID` adds your access to it. Never ask anyone for
their own password in an app.

### Apps you run yourself

An app the Sunport doesn't run, such as your company's own Forgejo, can offer
Sign in with OpenOrange beside its own sign-in:

```sh
oo apps clients add "Company Git" https://git.example.com/user/oauth2/OpenOrange/callback --output git-sign-in.json
oo apps clients list
oo apps clients remove CLIENT_ID
```

The address is the one the app sends people back to, exactly. The file gets the
client ID, the secret, shown only this once, and the `discoveryUrl` for the
app's settings. Only an administrator does this, with their own sign-in or an
unrestricted key of their own (`own_administrator_required` otherwise): an agent
asks one to. `--chosen-only` leaves out everyone but administrators and the
people given `services.use` on `services/CLIENT_ID`. `remove` ends its sign-in
at once; sessions and passwords people have in the app stay the app's own.

### Setting one up

Adding, creating its VM, changing and removing an app need `services.write`
on it and `hosts.manage`, and `jobs.create` for its jobs; a person does it as
an administrator, and Clem with its own key.

```sh
oo apps catalog
oo apps add forgejo
oo apps add forgejo --name code --chosen-only
oo apps vm APP_ID
oo apps update APP_ID
oo apps people APP_ID
oo apps sync APP_ID
oo apps password APP_ID --person PERSON_ID
oo apps first-admin APP_ID --output forgejo-admin.json
oo apps stop APP_ID
oo apps remove APP_ID
```

`oo apps add` plans the app's VM, on OpenOrange capacity in the smallest size the
app fits (`--size` and `--node` choose; `--provider ID --region REGION` puts it on
another provider `oo vm inventory` lists), and prints the `link` to the app's page. Without `--size` it picks from
OpenOrange's catalog: a Sunport that hasn't read it yet answers
`409 vm_inventory_loading` and starts the read, so run it again in a minute.
`oo apps vm APP_ID` creates
the VM, as Create VM on that page does. Once a person created it, the
Sunport publishes the address and installs the app by itself: `oo apps show`
reads `creating`, `installing`, `going_live`, then `live` with its `url`. A VM
your own key created gives you no root, so the app reads `awaiting_install`
until someone who may installs it: send an administrator the `link` it prints
to install it there, or ask for root on its VM (`oo vm request`) and run
`oo apps install`. Publishing finishes before installation starts. An install or retry while publishing is still in progress returns `409 job_in_flight`; wait for Publish to finish in `oo apps show`, then try again.
`oo apps retry` runs a failed step again, and `oo apps plan` makes a new plan
when the last one expired; a new plan prints the `link` again. `oo apps update`
installs the newer version a release brings (`"update": true` under `version`)
and keeps the data. It and `oo apps install` run as root on the app's VM, so an
agent needs a person's root grant there, as for a shared browser's install.
`oo apps address APP_ID chat.example.com` serves an app on its own server at a name
of yours too, once a CNAME points it at the app's address (`ownAddress.target`
in `oo apps show`); it becomes the app's address and installs it again, and
`--remove` undoes it.
`oo apps alias APP_ID chat.old.example.com` keeps an old name of an app working
after it moved here, such as Mattermost's old server name: whatever still calls
it (bots, webhooks, phones, scripts) keeps working, and people's page loads go
to the app's own address. It needs the name pointed at the app first, and
installs it again; the app's own name becomes its alias in one step, and back
with `oo apps address`, so the name never stops answering. `--remove` stops
serving it; an app whose app keeps none answers `hosted_app_alias_unsupported`.
`oo apps add APP --provider ID --region REGION --edge EDGE_ID` reaches the app
through one of the Sunport's own edge gateways (`oo vm edges list`) instead of
straight; it is chosen when the app is added.
`oo apps access APP_ID chosen` lets only administrators and the people given
access sign in; `oo apps people` lists everyone with whether they may sign in
and their own grants on the app, and needs `people.read` on everything too.
`personStatus` gives their Sunport status, including `invited` and `removed`.
Mattermost's OpenOrange plugin runs unless left out: `oo apps add mattermost
--no-plugin`; `plugin` in `oo apps show` says which. Later, turn it on or off
with the Sunport's other Mattermost servers, below.

`oo services mattermost-plugin on|off [--server HOST]` turns the OpenOrange
plugin on or off on one of the Sunport's Mattermost servers. It needs
`services.write` on `services/mattermostPlugin`, and works on two kinds of
server:

- A hosted app is installed again for it, as `oo apps install` needs.
- The server the Sunport is connected to with an admin token gets a job that
  puts the plugin in through that server's API; it needs a person, not an
  agent's key. Each release updates the plugin there.

Either way the plugin's key is its own, an integration key listed under the
administrator who turned it on: it only reads cards on that server, and it
keeps working when that person leaves or is demoted.

Off removes the plugin and revokes its key. It prints the server, `on` and the
`job`, which is null when nothing changes. `servers` in `oo services get
mattermostPlugin` lists each server with:

- `app`: the hosted app, or null for the connected server;
- `state`: `on`, `off`, `changing` or `failed`;
- `version`;
- `error`: what the server lacks, such as uploads off, for its own
  administrators to change.

Without `--server`, it acts on the Sunport's only server; with several, it
answers `mattermost_server_required` and names them.
`oo apps first-admin` shows the administrator account the app made at its
install, once, to whoever added the app, created its VM or installed it, with
their own sign-in or unrestricted key: `--output FILE` keeps it in a protected
file. Never show it in a chat. In an app that keeps its own accounts, such as
Mattermost, the Sunport makes each person who may sign in an account and keeps
it in step: `oo apps people` shows each one's `account`, and `oo apps sync`
compares them again with who may sign in. A person reads their own with
`oo apps account APP_ID`, and gets a new password with `oo apps password APP_ID`,
then `oo apps password APP_ID --reveal`; whoever manages the app asks for
someone's with `--person PERSON_ID`, shown once to them. A Sunport
administrator makes an access token for their own account there with
`oo apps tokens create APP_ID --description "deploy bot"`, sees it once with
`oo apps tokens reveal APP_ID TOKEN_ID --output token.json`, and ends it with
`oo apps tokens revoke APP_ID TOKEN_ID`. People who had an account there
before the Sunport kept them are linked by whoever manages the app: `oo apps
existing APP_ID --refresh` lists the app's accounts with the person here
whose address each has (`match`), and `oo apps adopt APP_ID --link
PERSON_ID=USER_ID` links the ones the administrator chose; ask before linking. Neither is for an
agent: a password goes to a person, never through a chat. `oo apps stop` powers the VM off and keeps the data, still
billed as compute; an app with `canStop: false` can only be removed, as its provider powers no VM off. `oo apps start` powers it on again. On OpenOrange capacity, the address shows the stopped page
while the Sunport applies pending account changes and waits for the app to answer. `oo apps remove` takes the app's label and removes its VM
with all its data. `oo apps show` reports `removing` while the VM is being
destroyed. Its `removalNotice` explains that the VM remains billable until
it is deleted. When removal retires the Sunport's hosted Mattermost adapter, the
affected managed agents drop that channel at their next refresh.
If removal fails, the response shows why and `oo apps retry APP_ID`
tries it again. On OpenOrange capacity, the stop job waits for the Sunport to
serve the stopped page before it powers off the VM.

Add an app, create its VM, update, stop or remove it only when
someone asks for it.
