"""Environments: Linux or macOS machines that a person or an agent uses for a task.

Each command calls one /api/v1 environment route, so
permissions and refusals are the API's. Create and extend take effect directly, within any
administrator-set caps. On-demand machines stop after 15 minutes idle; retained disks stay until their retention date.
Runs, their live output and files never wake a stopped machine.
"""

from __future__ import annotations

import base64
import codecs
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys
import time
from urllib.parse import quote

from .arguments import bounded_number
from . import confirm, jobs, relay, transport, upload_progress
from .errors import CliError

# A run in any other status has ended.
ACTIVE = {"starting", "start_unknown", "running", "cancelling"}
# The most one API call carries: of a file, read or written, and of a run's output.
FILE_BYTES = 8 * 1024 * 1024
# Base64 and JSON around a 4 MiB part fit within an 8 MiB request.
UPLOAD_PART_BYTES = 4 * 1024 * 1024
# The Sunport address accepts an 8 MiB request, including JSON and base64.
SINGLE_UPLOAD_BODY_BYTES = 8 * 1024 * 1024
OUTPUT_BYTES = 1024 * 1024
# Room for one file part as base64 in JSON, sent or received.
MESSAGE_BYTES = 12 * 1024 * 1024
# The API holds a new run's answer this long for its end (waitMs); after that oo asks again.
HELD_SECONDS = 120
POLL_SECONDS = 2
# oo env cp's name for a file on a machine: ENV_ID:PATH.
REMOTE = re.compile(r"(env-[a-z0-9]{8,40}):(.+)")
# The longest note on a cleanup resolved by hand that the Sunport keeps in its audit log.
EVIDENCE_MAX = 1000
# What a person reads before renting a GPU machine.
GPU_WARNING = ("This is a computer owned by someone else, and its owner can read everything on it. Don't put passwords, keys, "
               "customer data or private code there. It can disappear at any time, and everything on it is deleted at the "
               "end time. Copy your results out first.")


def add_parsers(groups, connection) -> None:
    env = groups.add_parser("env", parents=[connection], help="create machines for a task, run commands and move files",
                            description=(
        "Create and use Linux or macOS machines, for your task or an agent's. "
        "environments.create lets you create or extend directly. Administrator-set allowances only cap concurrent "
        "machines and spending; managed machines reserve the team balance first. On-demand machines stop after "
        "15 minutes idle; without retained storage, this deletes them. --keep-until-deadline disables idle stopping. A GPU "
        "machine (oo env gpu) runs until its end time. Runs, files, the terminal, ports and desktop never "
        "start a stopped machine. Captured run output stays readable for 30 days."), epilog=(
        "examples:\n"
        "  oo env profiles list\n"
        "  oo env create --profile PROFILE_ID --duration 1h --purpose \"Run the test suite\"\n"
        "  oo env get ENV_ID --wait 30\n"
        "  oo env rename ENV_ID \"Nightly build\"\n"
        "  oo env run ENV_ID -- make test\n"
        "  oo env shell ENV_ID\n"
        "  oo env delete ENV_ID"))
    commands = env.add_subparsers(dest="env_command")
    profiles = commands.add_parser("profiles", parents=[connection], help="the kinds of machine you may create", description=(
        "List the profiles you may create from, and, with environments.manage, add, revise and archive them. A profile "
        "is a machine spec on a connection; oo api route POST /api/v1/environment-profiles shows its fields. A "
        "revision never changes a machine already created from an earlier one."), epilog=(
        "examples:\n"
        "  oo env profiles list\n"
        "  oo env profiles create --file profile.json\n"
        "  oo env profiles revise PROFILE_ID --file spec.json\n"
        "  oo env profiles archive PROFILE_ID"))
    profile_commands = profiles.add_subparsers(dest="profiles_command")
    profile_commands.add_parser("list", parents=[connection], help="list the profiles you may create from")
    profile_create = profile_commands.add_parser("create", parents=[connection], help="add a profile from a JSON file")
    _json_file(profile_create, "the profile: name, connectionId, spec and visibility")
    revise = profile_commands.add_parser("revise", parents=[connection], help="give a profile a new revision from a JSON file")
    _profile_id(revise)
    _json_file(revise, "the new spec, and a new name if any")
    archive = profile_commands.add_parser("archive", parents=[connection], help="archive a profile; nobody creates from it again")
    _profile_id(archive)
    confirm.risky(archive, "Archive the profile {profile_id}? Nobody creates from it again.")
    commands.add_parser("list", parents=[connection], help="list the environments you may see")
    get = commands.add_parser("get", parents=[connection], help="show one environment's state")
    _environment(get)
    get.add_argument("--wait", type=bounded_number(1, 30, integer=True), metavar="SECONDS",
                     help="wait up to this long, 1 to 30, for its next change")
    rename = commands.add_parser("rename", parents=[connection], help="give a machine the name people see for it here",
                                 description="Give a machine the name people see for it here, as Rename on its page does. "
                                             "Its ID and purpose stay. Its owner, or whoever holds environments.manage "
                                             "on it, renames it, with environments.use on it.")
    _environment(rename)
    rename.add_argument("name", metavar="NAME", help="what to call it: one line of at most 80 characters")
    create = commands.add_parser("create", parents=[connection], help="create a machine from a profile")
    create.add_argument("--profile", required=True, metavar="PROFILE_ID", help="profile ID from oo env profiles list")
    _create_options(create)
    _add_gpu_parsers(commands, connection)
    for name, about in (("start", "start before the deadline"),
                        ("stop", "stop compute; retained storage follows its retention policy"),
                        ("delete", "delete the machine with everything on it")):
        command = commands.add_parser(name, parents=[connection], help=about)
        _environment(command)
        if name in RISKY:
            confirm.risky(command, RISKY[name])
    extend = commands.add_parser("extend", parents=[connection], help="extend a machine's deadline directly")
    _environment(extend)
    extend.add_argument("--deadline", required=True, metavar="TIME", help="the new deadline, in UTC (ISO 8601)")
    resolving = commands.add_parser("resolve-cleanup", parents=[connection],
                                    help="confirm by hand that a deleted BYO machine's snapshots are gone (admin)",
                                    description=(
        "Resolve a deleted environment's cleanup by hand, as Resolve cleanup on its page does: when Namespace no longer "
        "has the machine on your own Namespace account but can't confirm its snapshots, an administrator who checked "
        "them in Namespace confirms they are gone, and --evidence, what they checked, goes into the audit log. It needs "
        "environments.manage on the environment. Only such a cleanup can be resolved (cleanup_resolution_unavailable), "
        "not while Namespace still has the machine (machine_still_exists), and never a managed machine's."), epilog=(
        "example:\n"
        "  oo env resolve-cleanup ENV_ID --evidence \"Checked the Namespace console: no snapshots remain\""))
    _environment(resolving)
    confirm.risky(resolving, "Record that the snapshots of {env_id} are gone, and resolve its cleanup?")
    resolving.add_argument("--evidence", required=True, metavar="TEXT",
                           help=f"what you checked, at most {EVIDENCE_MAX} characters; kept in the audit log")
    restore = commands.add_parser("restore", parents=[connection], help="restore a stopped BYO machine from a snapshot")
    _environment(restore)
    restore.add_argument("snapshot_id", metavar="SNAPSHOT_ID", help="the restore point, from oo env snapshots list")
    confirm.risky(restore, "Restore {env_id} from the snapshot {snapshot_id}? What it holds now is replaced.")
    snapshots = commands.add_parser("snapshots", parents=[connection], help="a BYO machine's restore points",
                                    epilog="examples:\n  oo env snapshots list ENV_ID")
    _environment(snapshots.add_subparsers(dest="snapshots_command").add_parser("list", parents=[connection], help="list restore points"))
    clone = commands.add_parser("clone", parents=[connection], help="create a copy of a BYO machine from a snapshot")
    _environment(clone)
    clone.add_argument("--snapshot", required=True, metavar="SNAPSHOT_ID", help="the restore point to copy, from oo env snapshots list")
    _create_options(clone)
    lease = commands.add_parser("lease", parents=[connection], help="take a BYO machine from a pool or give it back",
                                epilog="examples:\n  oo env lease acquire --profile PROFILE_ID\n  oo env lease release ENV_ID")
    leases = lease.add_subparsers(dest="lease_command")
    acquire = leases.add_parser("acquire", parents=[connection], help="take a machine from a pooled profile")
    acquire.add_argument("--profile", required=True, metavar="PROFILE_ID")
    _create_options(acquire)
    release = leases.add_parser("release", parents=[connection], help="return a machine to its pool")
    _environment(release)
    confirm.risky(release, "Give {env_id} back to its pool? You can't use it after that.")
    allowances = commands.add_parser("allowances", parents=[connection], help="administrator-set machine and spending caps",
                                     description="Set caps per member or agent. Without an allowance there is no extra cap.",
                                     epilog="examples:\n  oo env allowances list\n  oo env allowances set --principal agent:ID --max-concurrent 2")
    caps = allowances.add_subparsers(dest="allowances_command")
    caps.add_parser("list", parents=[connection], help="list caps and their current use (admin)")
    setting = caps.add_parser("set", parents=[connection], help="set caps for one member or agent (admin)")
    setting.add_argument("--principal", required=True, type=_principal, metavar="user:ID|agent:ID", help="the member or agent the caps apply to")
    setting.add_argument("--max-concurrent", type=bounded_number(1, 100, integer=True), metavar="COUNT", help="most machines at once")
    setting.add_argument("--max-spend", type=_money, metavar="USD", help="maximum spend in USD over --window-days")
    setting.add_argument("--window-days", type=bounded_number(1, 30, integer=True), metavar="DAYS", help="the spending window, 1 to 30 days")
    revoking = caps.add_parser("revoke", parents=[connection], help="remove an allowance's caps (admin)")
    revoking.add_argument("allowance_id", metavar="ALLOWANCE_ID", help="the allowance, from oo env allowances list")
    confirm.risky(revoking, "Remove the caps of the allowance {allowance_id}?")

    run = commands.add_parser("run", parents=[connection], help="run a program in a running environment", description=(
        "Run a program in a running environment and wait for its end. oo prints the run, with its status and exit "
        "code, and what it wrote to stdout and stderr, and exits with the program's exit code, or 1 when it did not "
        "exit by itself: cancelled, timed out, lost or never started. --detach prints the run at once instead; "
        "follow it with oo env runs. An interrupted wait never cancels the run."), epilog=(
        "examples:\n"
        "  oo env run ENV_ID -- make test\n"
        "  oo env run ENV_ID --cwd /work --env CI=1 --output junit.xml -- npm test\n"
        "  oo env run ENV_ID --detach --deadline 7200 -- ./build.sh"))
    _environment(run)
    run.add_argument("--cwd", metavar="DIR", help="working directory (default the home directory)")
    run.add_argument("--env", dest="variables", action="append", default=[], metavar="NAME=VALUE",
                     help="an environment variable for the program; repeatable; values are never stored")
    run.add_argument("--output", dest="outputs", action="append", default=[], metavar="PATH",
                     help="a file the program makes, kept with its sha256 when the run ends; absolute or relative to "
                          "--cwd; repeatable")
    run.add_argument("--detach", action="store_true", help="print the started run without waiting for its end")
    run.add_argument("--deadline", type=bounded_number(1, 86400, integer=True), metavar="SECONDS",
                     help="cancel the run after this long (default 3600)")
    run.add_argument("--idempotency-key", metavar="KEY",
                     help="names the run: repeating the key returns that run instead of starting another")
    run.add_argument("argv", nargs="*", help="the program and its arguments, after --")

    runs = commands.add_parser("runs", parents=[connection], help="list runs, read their output, cancel them", epilog=(
        "examples:\n"
        "  oo env runs list ENV_ID\n"
        "  oo env runs get RUN_ID\n"
        "  oo env runs logs RUN_ID --follow\n"
        "  oo env runs logs RUN_ID --stream stderr --from-offset 4096\n"
        "  oo env runs cancel RUN_ID"))
    run_commands = runs.add_subparsers(dest="runs_command")
    _environment(run_commands.add_parser("list", parents=[connection], help="list an environment's runs, newest first"))
    _run_id(run_commands.add_parser("get", parents=[connection], help="show a run with its status, exit code and what it kept"))
    logs = run_commands.add_parser("logs", parents=[connection], help="print what a run wrote, from a byte offset", description=(
        "Print what a run wrote to one stream from --from-offset, as JSON with the data and its nextOffset: read "
        "again from there for more. --follow prints each new part until the run ends. Once the run ended, its "
        "output is read from what the Sunport kept."))
    _run_id(logs)
    logs.add_argument("--stream", choices=("stdout", "stderr"), default="stdout")
    logs.add_argument("--from-offset", type=bounded_number(0, 2**53, integer=True), default=0, metavar="BYTES",
                      help="the byte to start from (default 0)")
    logs.add_argument("--follow", action="store_true", help="keep printing new output until the run ends")
    _run_id(run_commands.add_parser("wait", parents=[connection], help="wait until a run ends, then exit with its exit code",
                                    description="Follow a run until it ends and print it. oo exits with the program's exit "
                                                "code, or 1 when it did not exit by itself; stopping the wait never cancels "
                                                "the run."))
    cancel = run_commands.add_parser("cancel", parents=[connection], help="stop a run and every process it started")
    _run_id(cancel)
    confirm.risky(cancel, "Cancel the run {run_id}, with every process it started?")

    files = commands.add_parser("files", parents=[connection], help="list a directory on a running environment",
                                epilog="examples:\n  oo env files ls ENV_ID /work")
    listing = files.add_subparsers(dest="files_command").add_parser("ls", parents=[connection], help="list a directory")
    _environment(listing)
    listing.add_argument("path", help="the directory's path on the machine")
    copy = commands.add_parser("cp", parents=[connection], help="copy a file to or from a running environment", description=(
        "Copy one file between this computer and a running environment, where ENV_ID:PATH names the file on the "
        "machine. A download goes into a new protected file (--overwrite replaces one), in 8 MiB parts. An upload "
        "sends large files in 4 MiB parts and preserves the file mode. Resume an interrupted upload with --continue. Use --upload-id to choose a transfer. "
        "A PATH ending in / keeps the local name. For many or large files, scp or rsync with oo env ssh-config is faster."),
        epilog=(
        "examples:\n"
        "  oo env cp app.tar.gz ENV_ID:/work/\n"
        "  oo env cp ENV_ID:/work/report.pdf .\n"
        "  oo env cp ENV_ID:/work/out.json results.json --overwrite"))
    copy.add_argument("source", help="a local file, or ENV_ID:PATH on the machine")
    copy.add_argument("destination", help="ENV_ID:PATH on the machine, or a local file or directory")
    copy.add_argument("--overwrite", action="store_true", help="replace an existing local file")
    copy.add_argument("--continue", dest="resume", action="store_true", help="continue an interrupted upload")
    copy.add_argument("--upload-id", help="transfer ID from an interrupted upload")

    artifacts = commands.add_parser("artifacts", parents=[connection], help="what a run kept when it ended",
                                    description="List and download what a run kept when it ended: 0 is its stdout, 1 its "
                                                "stderr, then each file it named with --output, in order. Each stays for "
                                                "30 days, with its size and sha256.", epilog=(
        "examples:\n"
        "  oo env artifacts list RUN_ID\n"
        "  oo env artifacts get RUN_ID 2\n"
        "  oo env artifacts get RUN_ID 0 test-output.txt"))
    artifact_commands = artifacts.add_subparsers(dest="artifacts_command")
    _run_id(artifact_commands.add_parser("list", parents=[connection], help="list what a run kept, by index"))
    kept = artifact_commands.add_parser("get", parents=[connection], help="download one kept item, checked against its sha256",
                                        description="Download one item a run kept, by its index. The download is kept "
                                                    "only if its size and sha256 match what the Sunport recorded.")
    _run_id(kept)
    kept.add_argument("index", type=int, help="the item's index, from oo env artifacts list")
    _local(kept, "the kept file's name, or RUN_ID.stdout or RUN_ID.stderr, here")

    desktop = commands.add_parser("desktop", parents=[connection], help="see and work a macOS environment's screen",
                                  description=(
        "See and work the screen of a running macOS environment: save a screenshot, click at screen pixel coordinates "
        "from the top left, type text as on a US keyboard, and press keys. A screenshot may be smaller than the screen: "
        "its scale says by how much, and a point on it times the scale is the point to click. Linux environments have "
        "no desktop."),
                                  epilog=(
        "examples:\n"
        "  oo env desktop screenshot ENV_ID screen.jpg\n"
        "  oo env desktop click ENV_ID 640 400 --double\n"
        "  oo env desktop type ENV_ID \"Hello\"\n"
        "  oo env desktop key ENV_ID cmd+s"))
    desktop_commands = desktop.add_subparsers(dest="desktop_command")
    screenshot = desktop_commands.add_parser("screenshot", parents=[connection], help="save the screen as an image")
    _environment(screenshot)
    _local(screenshot, "ENV_ID.jpg, or ENV_ID.png with --format png")
    screenshot.add_argument("--format", choices=("jpeg", "png"), default="jpeg", help="png keeps every pixel (default jpeg)")
    screenshot.add_argument("--max-width", type=bounded_number(160, 8192, integer=True), default=1280, metavar="PIXELS",
                            help="shrink the screen by a whole factor to at most this width (default 1280)")
    click = desktop_commands.add_parser("click", parents=[connection], help="click at a point of the screen")
    _environment(click)
    click.add_argument("x", type=bounded_number(0, 65535, integer=True), help="pixels from the left")
    click.add_argument("y", type=bounded_number(0, 65535, integer=True), help="pixels from the top")
    click.add_argument("--button", choices=("left", "middle", "right"), default="left")
    click.add_argument("--double", action="store_true", help="double-click, as to open a file or an app")
    typing = desktop_commands.add_parser("type", parents=[connection], help="type text into the focused window")
    _environment(typing)
    typing.add_argument("text", help="the text; a newline presses Return")
    key = desktop_commands.add_parser("key", parents=[connection], help="press a key or combination")
    _environment(key)
    key.add_argument("key", metavar="KEYS", help="such as Return, Escape, cmd+s or ctrl+shift+t")

    ports = commands.add_parser("ports", parents=[connection], help="the ports an environment offers as previews",
                                description="List, open and close the ports of an environment that previews may reach. "
                                            "Closing a port also ends its previews.", epilog=(
        "examples:\n"
        "  oo env ports open ENV_ID 3000\n"
        "  oo env preview ENV_ID 3000\n"
        "  oo env ports close ENV_ID 3000"))
    port_commands = ports.add_subparsers(dest="ports_command")
    _environment(port_commands.add_parser("list", parents=[connection], help="list the open ports"))
    for name, about in (("open", "open a port for previews"), ("close", "close a port and end its previews")):
        command = port_commands.add_parser(name, parents=[connection], help=about)
        _environment(command)
        _port(command)
        if name == "close":
            confirm.risky(command, "Close the port {port} of {env_id}, ending its previews?")
    preview = commands.add_parser("preview", parents=[connection], help="print a one-time link that opens a port's preview",
                                  description="Print a link to an open port's preview, on the Sunport's preview "
                                              "domain. It works once, within a minute; open it in your browser.")
    _environment(preview)
    _port(preview)
    relay.add_parsers(commands, connection)


# What an environment's page confirms first.
RISKY = {"stop": "Stop {env_id}? Without retained storage, that deletes it.",
         "delete": "Delete {env_id}, with everything on it?"}


def _environment(parser) -> None:
    parser.add_argument("env_id", metavar="ENV_ID", help="environment ID from oo env list")


def _run_id(parser) -> None:
    parser.add_argument("run_id", metavar="RUN_ID", help="run ID from oo env run or oo env runs list")


def _profile_id(parser) -> None:
    parser.add_argument("profile_id", metavar="PROFILE_ID", help="profile ID from oo env profiles list")


def _json_file(parser, what: str) -> None:
    parser.add_argument("--file", required=True, metavar="FILE", help=f"{what}, as a JSON object; - reads stdin")


def _port(parser) -> None:
    parser.add_argument("port", type=bounded_number(1, 65535, integer=True), help="the port on the machine, 1 to 65535")


def _local(parser, default: str) -> None:
    parser.add_argument("local", nargs="?", help=f"where to save it (default {default})")
    parser.add_argument("--overwrite", action="store_true", help="replace an existing local file")


def _add_gpu_parsers(commands, connection) -> None:
    gpu = commands.add_parser("gpu", parents=[connection], help="rent a machine with a graphics card by the hour",
                              description="Rent a Linux machine with a graphics card, CUDA and PyTorch by the hour, where OpenOrange "
                              "offers them to your team. managed_unavailable means it doesn't, as on a free trial.",
                              epilog="examples:\n  oo env gpu offers --gpu \"RTX 4090\"\n  oo env gpu create --gpu \"RTX 4090\" --duration 4h")
    gpu_commands = gpu.add_subparsers(dest="gpu_command")
    offers = gpu_commands.add_parser("offers", parents=[connection], help="list the machines you can rent now with their prices",
                                     description=(
        "List the GPU machines you can rent now, cheapest first, and only those you ask for with the options. hourlyUsd "
        "includes the disk. downloadUsdPerGb is traffic into the machine and uploadUsdPerGb traffic out of it, such as "
        "copying your results out. gpuMemoryGb is each card's own memory: one card can come with more or less of it, and "
        "create takes the cheapest. statedDownloadMbps and statedUploadMbps, when available, are the speeds the "
        "computer's owner reports in megabits per second. hostGpuCount is the total number of GPU cards in the "
        "host computer when known."), epilog=(
        "examples:\n"
        "  oo env gpu offers\n"
        "  oo env gpu offers --gpu \"RTX 4090\" --count 2 --disk 200 --duration 8h --datacenter"))
    offers.add_argument("--duration", type=_duration, metavar="DURATION", help="for at least this long, from 5m to 24h")
    create = gpu_commands.add_parser("create", parents=[connection], help="rent a machine", description=(
        "Rent the cheapest GPU machine that fits. oo shows its price, what is reserved from the team balance and what to "
        "keep off it, and asks you to accept them first (--price USD is the most you accept an hour: nothing is rented if it "
        "costs more now; --yes needs it). Traffic is charged by the GB: more of it than reserved is paid from the balance too, "
        "and spending caps don't count that. It can't be stopped, only deleted with oo env delete, and what isn't used comes "
        "back to the balance. running means the machine answered over SSH. If its time runs out before then, "
        "it ends with machine_never_started. nproc can show all the host's cores. Set the number of threads to the "
        "vcpu in your order. On hosts with multiple GPUs, H.264 NVENC can fail with unsupported device; HEVC works there."), epilog=(
        "examples:\n"
        "  oo env gpu create --gpu \"RTX 4090\" --disk 200 --duration 4h --country DE --country FR"))
    create.add_argument("--duration", type=_duration, default=1800, metavar="DURATION", help="how long, from 5m to 24h, counted from when it's up (default 30m)")
    create.add_argument("--purpose", help="what the machine is for")
    create.add_argument("--price", type=_money, metavar="USD", help="the highest hourly price in USD you accept; traffic has its own prices")
    # The question names today's price, which run() reads first.
    confirm.risky(create, None)
    for parser, count in ((offers, None), (create, 1)):
        parser.add_argument("--gpu", required=parser is create, metavar="CARD", help="the card, as oo env gpu offers names it, such as \"RTX 4090\"")
        parser.add_argument("--count", type=bounded_number(1, 16, integer=True), default=count, metavar="COUNT",
                            help="how many of the card, 1 to 16" + (f" (default {count})" if count else ""))
        parser.add_argument("--disk", type=bounded_number(16, 1024, integer=True), default=100, metavar="GB",
                            help="its whole disk, 16 to 1024 GB (default 100)")
        parser.add_argument("--country", dest="countries", action="append", type=_country, metavar="CODE",
                            help="only machines in this country, such as DE; repeatable")
        parser.add_argument("--datacenter", action="store_true", help="only machines in a data center")


def _create_options(parser) -> None:
    parser.add_argument("--duration", type=_duration, default=1800, metavar="DURATION", help="maximum lifetime, such as 30m or 2h (default 30m)")
    parser.add_argument("--purpose", help="what the machine is for")
    parser.add_argument("--keep-until-deadline", action="store_true", help="keep compute running even while idle")
    parser.add_argument("--retain-until", metavar="TIME", help="keep a persistent profile's disk until this date (ISO 8601)")


def _create_body(args) -> dict:
    body = {"durationSeconds": args.duration, "lifetime": "until_deadline" if args.keep_until_deadline else "on_demand"}
    if args.purpose:
        body["purpose"] = args.purpose
    if args.retain_until:
        body["retainUntil"] = args.retain_until
    return body


def _duration(value: str) -> int:
    import argparse
    match = re.fullmatch(r"([0-9]+)([smh]?)", value)
    seconds = int(match[1]) * {"": 1, "s": 1, "m": 60, "h": 3600}[match[2]] if match else 0
    if not 300 <= seconds <= 86400:
        raise argparse.ArgumentTypeError("Use a duration from 5m to 24h, such as 30m or 2h.")
    return seconds


def _country(value: str) -> str:
    import argparse
    if not re.fullmatch(r"[A-Za-z]{2}", value):
        raise argparse.ArgumentTypeError("Use a two-letter country code, such as DE.")
    return value.upper()


def _principal(value: str) -> dict:
    import argparse
    kind, separator, identity = value.partition(":")
    if not separator or kind not in {"user", "agent"} or not identity.strip():
        raise argparse.ArgumentTypeError("Use user:ID or agent:ID.")
    return {"kind": kind, "id": identity}


def _money(value: str) -> str:
    import argparse
    if not re.fullmatch(r"[0-9]{1,7}(\.[0-9]{1,6})?", value) or not float(value) > 0:
        raise argparse.ArgumentTypeError("Use a positive USD amount, such as 5.00.")
    return value


def run(args, credential) -> int:
    command = args.env_command
    if command in relay.COMMANDS:
        return relay.run(args, credential)
    if command == "profiles":
        return _profiles(args, credential)
    if command == "list":
        return show(call(credential, "GET", "/environments"))
    if command == "gpu":
        return _rent(args, credential) if args.gpu_command == "create" else show(_gpu_offers(args, credential))
    if command == "create":
        return show(call(credential, "POST", "/environments", body={"profileId": args.profile, **_create_body(args)}))
    if command == "lease":
        if args.lease_command == "release":
            return show(call(credential, "POST", f"/environments/{quote(args.env_id, safe='')}/release", body={}))
        return show(call(credential, "POST", "/environments/leases", body={"profileId": args.profile, **_create_body(args)}))
    if command == "allowances":
        path = "/environments/allowances"
        if args.allowances_command == "list":
            return show(call(credential, "GET", path))
        if args.allowances_command == "revoke":
            return show(call(credential, "POST", path + "/" + quote(args.allowance_id, safe="") + "/revoke", body={}))
        if bool(args.max_spend) != bool(args.window_days) or not (args.max_concurrent or args.max_spend):
            raise CliError("invalid_arguments", "Give --max-concurrent and/or --max-spend with --window-days.")
        body = {"principal": args.principal}
        if args.max_concurrent:
            body["maxConcurrent"] = args.max_concurrent
        if args.max_spend:
            body["maxSpend"] = {"amount": args.max_spend, "currency": "USD", "windowDays": args.window_days}
        return show(call(credential, "POST", path, body=body))
    if command == "runs":
        return _runs(args, credential)
    if command == "cp":
        return _cp(args, credential)
    if command == "artifacts":
        if args.artifacts_command == "list":
            return show({"artifacts": _read_run(credential, args.run_id).get("captured") or []})
        return _artifact(args, credential)
    if command == "desktop":
        return _desktop(args, credential)
    path = "/environments/" + quote(args.env_id, safe="")
    if command == "files":
        return show(call(credential, "GET", path + "/files", query=(f"path={args.path}",)))
    if command == "rename":
        return show(call(credential, "PUT", path + "/name", body={"name": args.name}))
    if command == "get":
        return show(call(credential, "GET", path, query=(f"wait={args.wait}",) if args.wait else (), held=args.wait or 0))
    if command in {"start", "stop"}:
        return show(call(credential, "POST", path + "/actions", body={"action": command}))
    if command == "delete":
        return show(call(credential, "DELETE", path))
    if command == "restore":
        return show(call(credential, "POST", path + "/restore", body={"snapshotId": args.snapshot_id}))
    if command == "resolve-cleanup":
        evidence = args.evidence.strip()
        if not evidence or len(evidence) > EVIDENCE_MAX:
            raise CliError("invalid_arguments", f"Say what you checked in --evidence, in at most {EVIDENCE_MAX} characters.")
        return show(call(credential, "POST", path + "/cleanup-resolution", body={"evidence": evidence}))
    if command == "snapshots":
        return show(call(credential, "GET", path + "/snapshots"))
    if command == "clone":
        return show(call(credential, "POST", path + "/clone", body={"snapshotId": args.snapshot, **_create_body(args)}))
    if command == "extend":
        return show(call(credential, "POST", path + "/extend", body={"deadlineAt": args.deadline}))
    if command == "ports":
        if args.ports_command == "list":
            return show(call(credential, "GET", path + "/ports"))
        if args.ports_command == "open":
            return show(call(credential, "POST", path + "/ports", body={"port": args.port}))
        return show(call(credential, "DELETE", f"{path}/ports/{args.port}"))
    if command == "preview":
        return show(call(credential, "POST", f"{path}/ports/{args.port}/preview-access", body={}))
    return _run(args, credential, path)


def call(credential, method: str, path: str, *, body: dict | None = None, query: tuple[str, ...] = (), held: int = 0) -> dict:
    """One /api/v1 call's JSON answer; held is how long the API may hold it before answering."""
    raw = transport.run_buffered(transport.Request(
        method=method, path="/api/v1" + path, base_url=credential.origin, token=credential.token, json_value=body,
        queries=query, timeout_seconds=transport.DEFAULT_TIMEOUT_SECONDS + held,
        max_response_bytes=MESSAGE_BYTES, max_body_bytes=MESSAGE_BYTES,
        # A run given a key starts once, however often it is sent.
        idempotent=bool(body and body.get("idempotencyKey"))))
    try:
        value = transport.decode_json(raw)
    except (ValueError, UnicodeError):
        value = None
    if not isinstance(value, dict):
        raise CliError("invalid_response", "The API returned an unexpected response.")
    return value


def show(value: dict) -> int:
    print(json.dumps(value))
    return 0


def _gpu_offers(args, credential) -> dict:
    wanted = {"gpu": args.gpu, "count": args.count, "volumeGb": args.disk, "durationSeconds": args.duration,
              "countries": args.countries and ",".join(args.countries), "dataCenterOnly": args.datacenter and "true"}
    return call(credential, "GET", "/environments/gpu/offers", query=tuple(f"{key}={value}" for key, value in wanted.items() if value))


def _rent(args, credential) -> int:
    """Rents the cheapest machine that fits once its price is accepted: the API refuses one that costs more by then."""
    offers = _gpu_offers(args, credential).get("offers")
    if not offers:
        raise CliError("gpu_unavailable", "No GPU machine like this can be rented now. oo env gpu offers shows what can.")
    offer = offers[0]
    try:
        price = offer["hourlyUsd"]
        if args.price and Decimal(args.price) < Decimal(price):
            raise CliError("gpu_price_changed", f"It costs ${price} an hour now, more than the ${args.price} you accept.")
        time, downloads = Decimal(price) * args.duration / 3600, Decimal(offer["downloadUsdPerGb"]) * args.disk
        terms = (f"{offer['count']} x {offer['gpu']} with {offer['gpuMemoryGb']} GB of card memory, {offer['vcpu']} vCPUs, "
                 f"{offer['memoryGb']} GB of memory and a {args.disk} GB disk, in {offer['country'] or 'an unknown country'}"
                 f"{' (data center)' if offer['dataCenter'] else ''}: ${price} an hour for {args.duration / 3600:.3g} hour{'' if args.duration == 3600 else 's'}, counted from when it's up. "
                 f"About ${time + downloads:.2f} is reserved from the team balance now: ${time:.2f} for the time and up to "
                 f"${downloads:.2f} for {args.disk} GB of downloads. What isn't used comes back. Traffic into the machine "
                 f"costs ${offer['downloadUsdPerGb']} a GB, and traffic out of it, such as copying your results out, "
                 f"${offer['uploadUsdPerGb']} a GB. {GPU_WARNING}")
    except (KeyError, TypeError, InvalidOperation):
        raise CliError("invalid_response", "The API returned an unexpected offer.") from None
    if args.yes:
        # The cheapest machine changes by the minute: what was confirmed is a price, not whatever it costs by now.
        if not args.price:
            raise CliError("price_required", f"{terms} With --yes, give the hourly price the person accepted: --price {price}.")
        print(terms, file=sys.stderr)
    args.risky_change = lambda _: f"{terms}{'' if args.price else f' With --yes, add --price {price}.'} Rent it?"
    confirm.ask(args)
    body = {"gpu": offer["gpu"], "count": args.count, "volumeGb": args.disk, "durationSeconds": args.duration,
            "maxHourlyUsd": args.price or price}
    if args.countries:
        body["countries"] = args.countries
    if args.datacenter:
        body["dataCenterOnly"] = True
    if args.purpose:
        body["purpose"] = args.purpose
    return show(call(credential, "POST", "/environments/gpu", body=body))


def _run(args, credential, path: str) -> int:
    argv = args.argv[1:] if args.argv[:1] == ["--"] else args.argv
    if not argv:
        raise CliError("invalid_arguments", "Give the program and its arguments after --.")
    body = {"argv": argv, "waitMs": 0 if args.detach else HELD_SECONDS * 1000}
    variables = {}
    for item in args.variables:
        name, separator, value = item.partition("=")
        if not separator or not name or name in variables:
            raise CliError("invalid_arguments", "Use --env NAME=VALUE, each name once.")
        variables[name] = value
    optional = {"cwd": args.cwd, "env": variables, "outputs": args.outputs, "deadlineSeconds": args.deadline,
                "idempotencyKey": args.idempotency_key}
    body.update((key, value) for key, value in optional.items() if value)
    result = call(credential, "POST", path + "/runs", body=body, held=0 if args.detach else HELD_SECONDS)
    if args.detach:
        return show(result)
    run = _wait(credential, _run_of(result))
    show({"run": run, **{stream: _output(credential, run["id"], stream).decode("utf-8", "replace")
                         for stream in ("stdout", "stderr")}})
    return _exit_status(run)


def _exit_status(run: dict) -> int:
    """The program's own exit code; 1 when it did not exit by itself."""
    exit_code = run.get("exitCode")
    if run["status"] == "succeeded":
        return 0
    return exit_code if run["status"] == "failed" and isinstance(exit_code, int) and 0 < exit_code < 256 else 1


def _profiles(args, credential) -> int:
    command = args.profiles_command
    if command == "list":
        return show(call(credential, "GET", "/environment-profiles"))
    path = "/environment-profiles" + ("" if command == "create" else "/" + quote(args.profile_id, safe=""))
    if command == "archive":
        return show(call(credential, "POST", path + "/archive", body={}))
    return show(call(credential, "POST", path + ("" if command == "create" else "/revisions"),
                     body=jobs.parameters([], "@" + args.file)))


def _run_of(answer: dict) -> dict:
    run = answer.get("run")
    if not isinstance(run, dict) or not isinstance(run.get("id"), str) or not isinstance(run.get("status"), str):
        raise CliError("invalid_response", "The API returned an unexpected run.")
    return run


def _read_run(credential, run_id: str) -> dict:
    return _run_of(call(credential, "GET", "/environment-runs/" + quote(run_id, safe="")))


def _wait(credential, run: dict) -> dict:
    """Asks again until the run ends. Stopping the wait never cancels the run."""
    try:
        while run["status"] in ACTIVE:
            time.sleep(POLL_SECONDS)
            run = _read_run(credential, run["id"])
    except (CliError, transport.RequestFailure, OSError, KeyboardInterrupt):
        print(json.dumps({"run": {"id": run["id"]}, "message": "Stopped waiting; the run was not cancelled. "
                                                               f"oo env runs get {run['id']} shows it."}), file=sys.stderr)
        raise
    return run


def _output(credential, run_id: str, stream: str, offset: int = 0) -> bytes:
    """What the stream holds from offset, as far as it goes now."""
    data = bytearray()
    while True:
        part = call(credential, "GET", f"/environment-runs/{quote(run_id, safe='')}/output", query=(
            f"stream={stream}", f"offset={offset + len(data)}", f"limit={OUTPUT_BYTES}", "encoding=base64"))
        chunk = _content(part.get("data"))
        data += chunk
        if len(chunk) < OUTPUT_BYTES:
            return bytes(data)


def _content(value) -> bytes:
    try:
        return base64.b64decode(value, validate=True)
    except (TypeError, ValueError):
        raise CliError("invalid_response", "The API returned unexpected content.") from None


def _runs(args, credential) -> int:
    command = args.runs_command
    if command == "list":
        return show(call(credential, "GET", f"/environments/{quote(args.env_id, safe='')}/runs"))
    if command == "get":
        return show({"run": _read_run(credential, args.run_id)})
    if command == "wait":
        run = _wait(credential, _read_run(credential, args.run_id))
        show({"run": run})
        return _exit_status(run)
    if command == "cancel":
        return show(call(credential, "POST", f"/environment-runs/{quote(args.run_id, safe='')}/cancel", body={}))
    offset = args.from_offset
    # A character cut at the end of one part is printed with the next.
    text = codecs.getincrementaldecoder("utf-8")("replace")
    while True:
        # Read after the run ended, so the last read has everything it wrote.
        ended = not args.follow or _read_run(credential, args.run_id)["status"] not in ACTIVE
        data = _output(credential, args.run_id, args.stream, offset)
        decoded = text.decode(data, final=ended)
        if data or decoded or not args.follow:
            print(json.dumps({"stream": args.stream, "offset": offset, "nextOffset": offset + len(data),
                              "data": decoded}), flush=True)
        offset += len(data)
        if ended:
            return 0
        time.sleep(POLL_SECONDS)


def _cp(args, credential) -> int:
    source, destination = REMOTE.fullmatch(args.source), REMOTE.fullmatch(args.destination)
    if bool(source) == bool(destination):
        raise CliError("invalid_arguments", "Name the file on the machine as ENV_ID:PATH, and the other as a local path.")
    env_id, remote = (destination or source).groups()
    path = f"/environments/{quote(env_id, safe='')}/files/content"
    if destination:
        local = Path(args.source)
        name = remote + local.name if remote.endswith("/") else remote
        with local.open("rb") as handle:
            info = os.fstat(handle.fileno())
            mode = info.st_mode & 0o777
            if not info.st_size or (not args.resume and not args.upload_id and info.st_size <= UPLOAD_PART_BYTES):
                return show(call(credential, "PUT", path, body={"path": name,
                    "contentBase64": base64.b64encode(handle.read(UPLOAD_PART_BYTES)).decode(), "mode": mode}))
            checksum = hashlib.file_digest(handle, "sha256").hexdigest()
            return show(_upload_parts(credential, path, name, handle, info.st_size, mode, checksum, args))

    def parts():
        offset = 0
        while True:
            data = _content(call(credential, "GET", path, query=(
                f"path={remote}", f"offset={offset}", f"length={FILE_BYTES}")).get("contentBase64"))
            yield data
            offset += len(data)
            if len(data) < FILE_BYTES:
                return

    local = Path(args.destination)
    local = str(local / PurePosixPath(remote).name if local.is_dir() else local)
    return show({"path": remote, "bytes": _save(local, args.overwrite, parts()), "output": local})


def _upload_parts(credential, path, name, handle, size, mode, checksum, args) -> dict:
    upload_id = args.upload_id
    command = ["oo", "env", "cp"]

    def put(offset: int, data: bytes, discover: bool = False) -> dict:
        body = {"path": name, "mode": mode, "offset": offset, "size": size,
                "sha256": checksum, "contentBase64": base64.b64encode(data).decode()}
        if upload_id:
            body["uploadId"] = upload_id
        elif discover:
            body["resume"] = True
        return call(credential, "PUT", path, body=body)

    offset = 0
    try:
        if args.resume or upload_id:
            try:
                return put(size, b"", discover=not upload_id)
            except transport.RequestFailure as exc:
                body = exc.details.get("body")
                if not isinstance(body, dict) or body.get("error") != "file_offset_mismatch":
                    raise
                offset = body.get("offset")
                if type(offset) is not int or not 0 <= offset < size:
                    raise CliError("invalid_response", "The Sunport returned an invalid upload offset.") from None
                if not upload_id:
                    upload_id = body.get("uploadId")
                    if not isinstance(upload_id, str) or not upload_id:
                        raise CliError("invalid_response", "The Sunport did not identify the active upload.") from None
        else:
            started = put(0, b"")
            upload_id = started.get("uploadId")
            if not isinstance(upload_id, str) or not upload_id or started.get("offset") != 0:
                raise CliError("invalid_response", "The Sunport did not start an upload.")
        resume = upload_progress.resume_command(command, upload_id, args)
        upload_progress.announce("upload_started", upload_id, resume)
        handle.seek(offset)
        while offset < size:
            length = min(UPLOAD_PART_BYTES, size - offset)
            data = handle.read(length)
            if len(data) != length:
                raise CliError("local_file_changed", "The file changed while it was being copied. Start the upload again.")
            response = put(offset, data)
            offset += length
            if (response.get("uploadId") != upload_id or response.get("offset") != offset
                    or response.get("complete") is not (offset == size)):
                raise CliError("invalid_response", "The Sunport did not confirm the uploaded part.")
            if sys.stderr.isatty():
                print(f"Uploaded {offset:,} of {size:,} bytes.", file=sys.stderr)
        return response
    except KeyboardInterrupt:
        if upload_id:
            upload_progress.announce("upload_interrupted", upload_id, upload_progress.resume_command(command, upload_id, args))
        raise
    except transport.RequestFailure as exc:
        body = exc.details.get("body")
        if not args.resume and not upload_id and isinstance(body, dict) and body.get("error") == "invalid_environment_request" and any(
                "Unrecognized key" in issue and "offset" in issue for issue in body.get("issues", [])):
            # Use the same JSON encoding as the transport to include the path and mode in the wire size.
            single = {"path": name, "mode": mode, "contentBase64": ""}
            envelope = len(json.dumps(single, separators=(",", ":")).encode())
            if envelope + 4 * ((size + 2) // 3) <= SINGLE_UPLOAD_BODY_BYTES:
                handle.seek(0)
                data = handle.read(size + 1)
                if len(data) != size:
                    raise CliError("local_file_changed", "The file changed while it was being copied. Start the upload again.")
                single["contentBase64"] = base64.b64encode(data).decode()
                return call(credential, "PUT", path, body=single)
            raise CliError("file_upload_unsupported", "This Sunport does not accept uploads in parts. Upload a smaller "
                           "file or fetch it from inside the environment.") from None
        if exc.code != "api_connection_failed" or not upload_id:
            raise
        raise transport.RequestFailure(exc.code, details={"message":
            f"The Sunport confirmed {offset:,} bytes. Continue with {upload_progress.resume_command(command, upload_id, args)}.", "uploadId": upload_id}) from None


def _artifact(args, credential) -> int:
    path = f"/environment-runs/{quote(args.run_id, safe='')}/captured/{args.index}"

    def read(offset: int) -> dict:
        return call(credential, "GET", path, query=(f"offset={offset}", f"length={FILE_BYTES}"))

    item = read(0)
    if not isinstance(item.get("bytes"), int) or not isinstance(item.get("sha256"), str):
        raise CliError("invalid_response", "The API returned an unexpected item.")

    def parts():
        part, offset, digest = item, 0, hashlib.sha256()
        while True:
            data = _content(part.get("contentBase64"))
            digest.update(data)
            offset += len(data)
            yield data
            if not data or offset >= item["bytes"]:
                break
            part = read(offset)
        if offset != item["bytes"] or digest.hexdigest() != item["sha256"]:
            raise transport.RequestFailure("captured_output_mismatch", details={
                "message": "The download does not match the size and sha256 the Sunport recorded; nothing was saved."})

    local = args.local or PurePosixPath(item.get("path") or f"{args.run_id}.{item.get('kind')}").name
    _save(local, args.overwrite, parts())
    return show({**{key: item.get(key) for key in ("index", "kind", "path", "bytes", "sha256", "truncated")}, "output": local})


def _desktop(args, credential) -> int:
    path = f"/environments/{quote(args.env_id, safe='')}/desktop/"
    command = args.desktop_command
    if command == "screenshot":
        shot = call(credential, "POST", path + "screenshot", body={"format": args.format, "maxWidth": args.max_width})
        local = args.local or f"{args.env_id}.{'png' if args.format == 'png' else 'jpg'}"
        _save(local, args.overwrite, [_content(shot.get("contentBase64"))])
        return show({**{key: shot.get(key) for key in ("format", "width", "height", "scale", "screen")}, "output": local})
    body = ({"x": args.x, "y": args.y, "button": args.button, "double": args.double} if command == "click"
            else {"text": args.text} if command == "type" else {"key": args.key})
    return show(call(credential, "POST", path + command, body=body))


def _save(local: str, overwrite: bool, parts) -> int:
    """Writes the parts into a new protected file, kept only once every part arrived."""
    target = transport._OutputTarget(local, overwrite)
    size, saved = 0, False
    try:
        for data in parts:
            target.write(data)
            size += len(data)
        target.commit()
        saved = True
    finally:
        if not saved:
            target.abort()
    return size
