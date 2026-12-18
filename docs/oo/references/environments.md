# Environments and Namespace

An environment is a Linux or macOS machine for one task, yours or an agent's:
one of OpenOrange's managed machines, or one in your own Namespace account.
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
