# Environments and Namespace

An environment is a Linux or macOS machine for one task, yours or an agent's:
one of OpenOrange's managed machines, a rented GPU machine, or one in your own
Namespace account.
`oo env` creates and uses environments; `oo namespace` connects
your own Namespace account and runs its advanced operations. Commands call the
versioned API as the signed-in identity; permission checks and caps apply there.

## Permissions and caps

`environments.read` lists and reads environments. `environments.create` creates
and extends them directly, without a per-machine approval. `environments.use`
runs programs, moves files and opens terminal, desktop and port sessions.
`environments.delete` deletes machines. People and agents see their own
machines; `environments.manage` adds everyone's. With `environments.use`, a
machine's owner, or whoever manages it, gives it the name people see for it
with `oo env rename`; its ID and purpose stay. Advanced operations need
`namespace.read` or `namespace.manage` on their exact area; deny wins.

Managed machines reserve the team balance upfront, including any retained
storage on the provisioned volume, then settle to actual use. BYO machines are
billed by Namespace. An administrator can set caps per member or agent for
concurrent machines and spending over a window. Caps never grant permission.
Without an allowance there is no extra cap.

```sh
oo env profiles list
oo env list
oo env create --profile PROFILE_ID --duration 1h --purpose "Run the test suite"
oo env get ENV_ID --wait 30
oo env rename ENV_ID "Nightly build"
oo env allowances list
oo env allowances set --principal agent:AGENT_ID --max-concurrent 2 --max-spend 50.00 --window-days 7
oo env allowances revoke ALLOWANCE_ID
```

The allowance commands are administrator-only. Set one or both caps; a spending
cap requires `--window-days` (1–30). `list` shows current use against each cap.
`allowance_exceeded` names the limit that refused a request. Removing caps does
not remove permission or stop existing machines.

A profile is an immutable machine spec on a connection. With
`environments.manage`, create, revise or archive it. A revision changes only new
machines; it never changes an existing machine's spec.

```sh
oo env profiles create --file profile.json
oo env profiles revise PROFILE_ID --file spec.json
oo env profiles archive PROFILE_ID
```

## Lifetime and retained storage

On-demand is the default. Compute stops after 15 minutes idle, at the deadline,
or when stopped explicitly. Idle means no running command and no terminal,
desktop, SSH or port session. A running `oo-run` command marks the task active.
Without retained storage, the machine is ephemeral and an idle stop deletes it.

`--keep-until-deadline` chooses `lifetime: until_deadline`: no idle stop, with the
full duration reserved upfront for managed machines. The default duration is
30 minutes; `--duration` accepts seconds or values such as `30m` and `2h`.

A profile with `retain_until` keeps its disk until the chosen date. With
on-demand lifetime it is persistent, with a 900-second idle timeout: idleness
stops compute and its compute charges, while the prepaid disk stays. At the
retention date the disk is deleted. Managed storage is finite and prepaid on
the provisioned volume; BYO also supports `retain_until_deleted`. Existing
retention notices remain. Delete removes the disk immediately.

```sh
oo env create --profile PROFILE_ID --duration 2h --keep-until-deadline
oo env create --profile PERSISTENT_PROFILE_ID --retain-until 2026-10-10T18:00:00Z
oo env stop ENV_ID
oo env start ENV_ID
oo env extend ENV_ID --deadline 2026-10-06T18:00:00Z
oo env delete ENV_ID
```

An extension applies directly, within permission and caps. Managed extensions
reserve the added time upfront. Start works only before the deadline and never
revives a deleted machine. Ephemeral machines cannot be stopped while keeping
their disk: use delete.

## GPU machines

A GPU machine is a rented Linux machine with one or more graphics cards, CUDA
and PyTorch. Before you rent one, the person must know this:

> This is a computer owned by someone else, and its owner can read everything
> on it. Don't put passwords, keys, customer data or private code there. It can
> disappear at any time, and everything on it is deleted at the end time. Copy
> your results out first.

```sh
oo env gpu offers --gpu "RTX 4090" --duration 4h
oo env gpu create --gpu "RTX 4090" --disk 200 --duration 4h --country DE --country FR
oo env gpu create --gpu "RTX 4090" --count 2 --duration 8h --datacenter --price 1.10 --yes
```

`oo env gpu offers` needs `environments.read` and lists what can be rented now,
cheapest first. `hourlyUsd` includes the disk. `downloadUsdPerGb` is traffic
into the machine; `uploadUsdPerGb` is traffic out of it, such as copying results
out. One card can come with different amounts of its own memory (`gpuMemoryGb`),
and `create` takes the cheapest: read the memory it shows before you confirm.
When available, `statedDownloadMbps` and `statedUploadMbps` are speeds the
computer's owner reports in megabits per second. `hostGpuCount` is the total
number of GPU cards in the host computer when known. Offers and `quote.gpu` can
include these fields.

`oo env gpu create` needs `environments.create`. It takes the cheapest machine
that fits and shows its price, what is reserved from the team balance, split into
the time and the downloads, and the warning above, then asks. An agent shows the
person all three, and only once they confirmed passes `--yes` with `--price`, the
hourly price they accepted.
Nothing is rented if it costs more by then. `--price` doesn't cover traffic,
whose prices are the machine's own. The whole time and one download that fills
the disk are reserved first, and what isn't used comes back. Only the time it
runs is charged, not while it starts or its computer is away, and traffic by the
gigabyte. Traffic is counted a little later, so a last charge for it can come up
to 24 hours after the machine is gone. More traffic than reserved is paid from
the team balance too, and spending caps don't count it. A machine whose traffic
uses up both is deleted. `oo billing charges` shows what each machine cost this
UTC month (`servicesThisMonth`).

It takes a few minutes to start: follow it with `oo env get ENV_ID --wait 30`.
The machine is `running` once it answers over SSH. Its time begins once it is up:
until then `deadlineAt` moves along, and `oo env extend` answers
`environment_not_running`. One that isn't up after 30 minutes is given up and
costs nothing; one that is up but doesn't answer 45 minutes after its order is
deleted too. Programs, files, the terminal and ports then work as on any
environment, as `root`. `nproc` can show all the host's cores. Set the number of
threads to the `vcpu` in your order. On hosts with multiple GPUs, H.264 NVENC can
fail with `unsupported device`, while HEVC works.

It has no stop, start, idle stop or retained disk, and its end time is at
most 24 hours from now, extensions included. `oo env delete` ends it. Until that
is confirmed its `failure` is `machine_ending`, and it may still cost money.

| Code | What it means |
| --- | --- |
| `managed_unavailable` | your team can't rent GPU machines now; `message` says what to do, and `reason` is `trial` on a free trial and `postpaid` when it pays by invoice |
| `gpu_unavailable` | no machine like this is free: try another card or country, or later |
| `price_required` | `--yes` came without `--price`: give the hourly price the person accepted |
| `gpu_price_changed` | it costs more an hour now than the price accepted |
| `machine_limit` | no more GPU machines can run at once right now: delete one of yours or try later |
| `extension_unavailable` | it isn't offered for that long; its deadline stays |
| `host_key_changed` | another machine answers at its address, so nothing was sent to it |
| `machine_never_started` | the machine never ran and either its rental time expired or it failed to come up in time, regardless of rental duration |

`gpu_unavailable` and `machine_limit` can also come after the create answered: the
environment then ends, nothing is charged, and its `failure` says so. Its
`failure` is `machine_offline` while the computer is away, which may come back
with everything on it, and `machine_host_removed`, `machine_stopped` or
`machine_balance_empty` once it is gone.

## BYO snapshots, restore, clone and pools

These features remain available for your own Namespace account. Managed
machines refuse them until prepaid snapshot and lease billing is supported.
Clones and leases create directly with permission and caps, without approval.

```sh
oo env snapshots list ENV_ID
oo env restore ENV_ID SNAPSHOT_ID
oo env clone ENV_ID --snapshot SNAPSHOT_ID --duration 1h --purpose "Try the fix"
oo env lease acquire --profile POOLED_PROFILE_ID --duration 30m --purpose "Run CI"
oo env lease release ENV_ID
```

Clone and lease acquire accept the same lifetime and retain-until options as
create. A released lease returns to its partitioned pool after sanitation, or
is deleted when the pool is full or sanitation fails.

When Namespace no longer has a deleted BYO machine but can't confirm its
snapshots, its cleanup stays pending. An administrator with
`environments.manage` on it checks them in Namespace and resolves it by hand,
as Resolve cleanup on its page does; the note goes into the audit log:

```sh
oo env resolve-cleanup ENV_ID --evidence "Checked the Namespace console: no snapshots remain"
```

Only such a cleanup can be resolved (`cleanup_resolution_unavailable`), not
while Namespace still has the machine (`machine_still_exists`), and never a
managed machine's.

## Running programs and files

```sh
oo env run ENV_ID --cwd /work --env CI=1 --output junit.xml -- make test
oo env run ENV_ID --detach --deadline 7200 -- ./build.sh
oo env runs list ENV_ID
oo env runs get RUN_ID
oo env runs wait RUN_ID
oo env runs logs RUN_ID --follow
oo env runs cancel RUN_ID
oo env artifacts list RUN_ID
oo env artifacts get RUN_ID 2
oo env cp app.tar.gz ENV_ID:/work/
oo env cp ENV_ID:/work/report.pdf .
oo env files ls ENV_ID /work
```

`oo env run` waits for the program's end and exits with its exit code, or 1
when it did not exit by itself (cancelled, timed out, lost or never started);
`oo env runs wait` does the same for a detached run. `oo env runs list` lists
an environment's runs, newest first, and `oo env runs get` shows one with its
status, exit code and what it kept. `oo env runs logs` prints output from a byte offset as JSON with its
`nextOffset`. What a run printed, and the files it named with `--output`, stay
readable for 30 days after it ends, as its artifacts; `oo env artifacts get`
checks each against its recorded sha256. `oo env cp` copies one file either
way, naming the machine's side `ENV_ID:PATH`. Larger uploads go in 4 MiB parts.
Use `oo env cp --continue` with the original paths to resume the only active upload for that destination.
Pass `--upload-id ID` to choose among several active uploads.
A single request carries up to 8 MiB of file data, or about 6 MiB through the
Sunport address once JSON and base64 are included.

Runs, files, the terminal, ports and the desktop answer only while the
environment runs (`environment_not_running` otherwise). They never start a
stopped machine.

## Terminal, ports and IDEs

```sh
oo env shell ENV_ID
oo env port-forward ENV_ID 8080:3000
oo env ports open ENV_ID 3000
oo env preview ENV_ID 3000
oo env ports list ENV_ID
oo env ports close ENV_ID 3000
oo env ssh-config ENV_ID
```

These go through the Sunport's relay, with your credential, and need the
`websockets` package, which every oo the Sunport serves carries, the single
file too; an oo installed without it refuses them with `websockets_unavailable`
before it prints or listens. `oo env shell`
opens a terminal in this one and follows its size; it exits 0 when the session
ends normally and 1 when the relay ended it, with the reason.
`oo env port-forward` listens on `127.0.0.1` only. `oo env preview` prints a
link that works once, within a minute, for a port opened with
`oo env ports open`; `preview_unavailable` means the Sunport serves no
previews. `oo env ports list` lists the open ports, and `oo env ports close`
closes one and ends its previews. `oo env ssh-config` prints a Host block whose ProxyCommand runs
`oo env ssh-proxy`: append it to `~/.ssh/config` and connect an IDE such as
VS Code Remote-SSH to the host named after the environment. The machine's own
keys never leave the Sunport.

## The macOS desktop

```sh
oo env desktop screenshot ENV_ID screen.jpg
oo env desktop click ENV_ID 640 400 --double
oo env desktop type ENV_ID "Hello"
oo env desktop key ENV_ID cmd+s
```

On a running macOS environment, `oo env desktop screenshot` saves the screen,
as JPEG unless `--format png`, shrunk by a whole factor to at most
`--max-width` pixels (1280 by default), and prints that scale and the
screen's size. `click` takes screen pixels from the top left: a point on the
screenshot times its scale. `type` types text as on a US keyboard (a newline
presses Return), and `key` presses a key or a combination such as `Return` or
`cmd+s`. These are plain API calls and need no `websockets`. A Linux
environment has no desktop (`desktop_unavailable`). The dashboard's Desktop
tab shows the same screen live.

On macOS environments, Command shortcuts and left clicks work, but typed
characters don't arrive yet: not from `type`, not from `key` with a plain
character, and not from the Desktop tab. Right-click menus are unverified.
For now, put text in place with `oo env run` or `oo env cp`.

## Your own Namespace account

```sh
oo namespace connection connect namespace-token.txt
oo namespace connection list
oo namespace connection show CONNECTION_ID
oo namespace connection replace-token CONNECTION_ID new-token.txt
oo namespace console
oo namespace connection disconnect CONNECTION_ID
```

A connection keeps a Namespace revokable token (`nsc token create`), read from
a file or stdin, encrypted in the Sunport and never shown again. A connection
disconnects only once its environments are all cleaned up; `replace-token`
gives it a new token for the same account, for example after the old one
expires, and its environments carry on. `oo namespace console` prints the link
to the Sunport's Namespace console; a managed connection has none.

## Advanced Namespace operations

On a connection to your own account, `oo namespace AREA OPERATION` runs one
typed operation. The areas are images, templates, features, defaults,
integrations, egress, registry, storage, caches, builders, artifacts, audit,
usage, tests, vault and observability; `oo namespace AREA` lists each one's
operations. Give the request as `key=value` inputs (a value is JSON if it
parses) or `--json @FILE`. `oo api route GET /api/v1/namespace/AREA/OPERATION`
(`POST` for a write) shows its fields.

```sh
oo namespace images list-images --connection CONNECTION_ID
oo namespace caches get-bazel-cache --connection CONNECTION_ID key=compile
oo namespace egress create-egress-policy --connection CONNECTION_ID --json @policy.json
```

Answers never carry Vault values or the account's credentials: cache keys and
passwords, builder keys, signed artifact URLs or injected header values. A
write whose answer was lost fails with `namespace_operation_unknown` and its
`operationId`. If that answer names a `check`, use that read to see whether the
write applied before sending a new one. Without a `check`, the write is safe to
repeat: send it again with `--operation-id` set to that ID; it answers
`alreadyApplied` if the first one had landed.
