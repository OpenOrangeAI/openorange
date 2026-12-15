"""How oo move-in copies to the agent's VM: one SSH connection through the Sunport's relay, and rsync over it.

The SSH settings are oo vm ssh-config's Host block in a private temporary folder, never ~/.ssh: its ProxyCommand runs
this oo, which carries SSH through the relay with the person's credential, and its known_hosts stays there too. Every
command shares one connection (ControlMaster), as each new one costs the Sunport a key job. On an agent's VM the
owner logs in as the agent's user, so everything lands in the agent's home.

rsync takes exactly the files the scan chose (--files-from), resumes a broken file (--partial) and shows its own
progress. macOS ships openrsync, so what this computer's rsync can do is tried with a real local copy first. Where it
can't, or the VM has no rsync, each repo goes whole as a tar built here, streamed over one SSH session into tar -x on
the VM (stream_repo): a rerun sends a changed repo whole again. Either way a repo goes only into a folder oo move-in
made: it leaves its mark
there (MARK), and a ~/code/NAME the VM had already stays as it was. The mark also records the VM copy's state, its
contents included, when oo's last copy ended or started, and a later move copies into the folder only while the VM
copy is still in that state: what the agent did there since stays.

A file that can't be read here, or written or named on the VM, is skipped, by rsync and by each tar alike, and the
copy goes on: each copy returns those files with why, and oo move-in's report lists them.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid

from . import portable, relay, vm_files
from .credentials import Credential
from .errors import CliError

# Unix socket paths are short (104 bytes on macOS): the shared connection's lives in a folder with a short path.
SOCKET_PATH_MAX = 90
# Every remote command but a copy is quick: listing, making a folder, setting git config.
COMMAND_SECONDS = 300
RELAY_LOG_BYTES = 65536
# The ssh command connect() runs, before its own settings; the tests point it at their stand-in VM.
SSH: tuple[str, ...] = ("ssh",)
# The mark oo move-in leaves in a repo's folder on the VM when it makes it, in its .git, where git status doesn't see
# it: which laptop repo moves there (move_in.repo_mark) on its first line, and on its second the VM copy's STATE when
# oo's last copy there ended ("copied STATE", rsync's partial-transfer exits included) or, while a copy is under way,
# when it started ("copying STATE"). A later move continues into that folder, and into no other, and only while the VM
# copy's state still equals the recorded one. A state oo can't read is "unknown", which never equals one.
MARK = ".git/oo-move-in"
# The VM copy's state as one line, read in its folder: "empty" while it holds nothing but oo's mark, as a folder oo
# just made does; else its HEAD ("-" for none), a hash of its refs, the tree of its contents and a hash of its index.
# Remote-tracking refs are left out: a fetch on the VM loses nothing when they are copied over. The tree covers every
# file git doesn't ignore, tracked or not, by content: git add -A into a temporary index read from HEAD, so the
# agent's own index stays as it is (the blobs land in its object store, as git stash's do, for git gc to prune). The
# global excludes file is left out, so a dotfile copied later doesn't change it. Only that folder's .git counts, never
# a repo around it. Fails where git or a repo isn't there.
STATE = ("export GIT_DIR=.git GIT_WORK_TREE=.; "
         f"if [ -z \"$(find . ! -path . ! -path ./.git ! -path ./{MARK} -print | head -n 1)\" ]; then echo empty; "
         "exit 0; fi; git --no-optional-locks rev-parse --git-dir >/dev/null 2>&1 || exit 1; "
         "h=$(git --no-optional-locks rev-parse -q --verify HEAD) || h=-; "
         "r=$(git --no-optional-locks for-each-ref --format='%(objectname) %(refname)') || exit 1; "
         "r=$(printf '%s\\n' \"$r\" | grep -v '^[0-9a-f]* refs/remotes/' | git hash-object --stdin) || exit 1; "
         "i=$(git --no-optional-locks -c core.quotePath=true ls-files -s) || exit 1; "
         "i=$(printf '%s\\n' \"$i\" | git hash-object --stdin) || exit 1; "
         "t=$(mktemp) || exit 1; if [ \"$h\" = - ]; then x=--empty; else x=$h; fi; "
         "w=$(export GIT_INDEX_FILE=\"$t\"; git --no-optional-locks read-tree \"$x\" && "
         "git --no-optional-locks -c core.excludesFile=\"$t.none\" add -A && git --no-optional-locks write-tree); "
         "e=$?; rm -f \"$t\"; [ \"$e\" = 0 ] || exit 1; echo \"$h $r $w $i\"")
# Each leaves the global excludes file out by naming as its excludes file one that is never there, "$t.none" beside its
# temporary index: git skips a missing excludes file without a word (access_or_warn is quiet on ENOENT), as it read
# /dev/null as empty. Not /dev/null itself: Git for Windows' shell hands git that as `nul`, which git refuses as an
# excludes file, so the move-in tests' stand-in VM couldn't read a state there.
# A plain folder's state as one line, read in it with the git dir G kept apart from it (apart()): "empty" while it
# holds nothing, as a folder oo just made does; else a hash of each file git doesn't ignore there, with its mode and
# the hash of its content. Unlike STATE it stores nothing: update-index --info-only hashes each file into a temporary
# index without writing it as an object, so G never holds a copy of the folder's files. The global excludes file is
# left out, as for STATE. Fails where git isn't there.
FOLDER_STATE = ("export GIT_DIR=\"$G\" GIT_WORK_TREE=.; "
                "if [ -z \"$(find . ! -path . -print | head -n 1)\" ]; then echo empty; exit 0; fi; "
                "t=$(mktemp) || exit 1; s=$(export GIT_INDEX_FILE=\"$t\"; git --no-optional-locks read-tree --empty "
                "&& git --no-optional-locks -c core.excludesFile=\"$t.none\" ls-files -z --others --exclude-standard "
                "| git --no-optional-locks update-index --add --info-only -z --stdin "
                "&& git --no-optional-locks ls-files -s -z | git hash-object --stdin); "
                "e=$?; rm -f \"$t\"; [ \"$e\" = 0 ] || exit 1; echo \"folder $s\"")


@dataclass(frozen=True)
class Rsync:
    """This computer's rsync, and how it shows progress: --info=progress2 (one line for the whole copy) where it has
    it, else --progress (a line a file), as openrsync does. OWNER is --no-owner --no-group where it takes them, as
    openrsync does too: the VM's rsync, run as root, would otherwise keep this computer's user and group IDs, which
    the VM has no account for, and git there refuses a repo another user owns. record() makes the VM's user the owner
    either way."""
    path: str
    progress: str
    owner: tuple[str, ...] = ()


class Remote:
    """Commands on the agent's VM over one SSH connection: SSH is the ssh command with its settings, HOST its host.
    SHARED False is ssh that can't share one (portable.SSH_MULTIPLEXING): each command opens its own session."""

    def __init__(self, ssh: list[str], host: str, folder: Path | None = None, shared: bool = True) -> None:
        self.ssh, self.host, self.folder, self.shared = ssh, host, folder, shared
        # What probe() read of the VM, once.
        self.probed: tuple[int | None, bool] | None = None

    def run(self, command: str, *, data: bytes | None = None, timeout: int = COMMAND_SECONDS) -> subprocess.CompletedProcess:
        """Run COMMAND in the VM's shell, from the home folder, with DATA on its standard input."""
        try:
            return subprocess.run([*self.ssh, self.host, command], input=data or b"", capture_output=True,
                                  timeout=timeout, check=False)
        except subprocess.TimeoutExpired:
            raise CliError("vm_command_timeout", "The VM didn't answer in time; run oo move-in again to go on.") from None
        except OSError:
            raise CliError("ssh_unavailable", "oo move-in needs the ssh command (OpenSSH), which isn't installed here.") \
                from None

    def check(self, command: str, *, data: bytes | None = None) -> bytes:
        """Run COMMAND, which must succeed, and return what it printed."""
        done = self.run(command, data=data)
        if done.returncode != 0:
            self.relay_failure("vm_command_failed")
            said = done.stderr.decode("utf-8", "replace").strip().splitlines()
            raise CliError("vm_command_failed", f"A command on the VM failed: {said[-1] if said else done.returncode}. "
                                                "Run oo move-in again to go on from there.")
        return done.stdout

    def relay_failure(self, code: str) -> None:
        """The persistent proxy writes its refusal here, not to each SSH command's stderr."""
        if self.folder is not None:
            try:
                said = _relay_log(self.folder / "relay.log")
            except OSError:
                return
            _relay_failure(said.splitlines(), code)

    def close(self) -> None:
        """End the shared connection and remove the private SSH settings."""
        if self.folder is None:
            return
        try:
            if self.shared:
                subprocess.run([*self.ssh, "-O", "exit", self.host], capture_output=True, timeout=30, check=False)
        except (OSError, subprocess.SubprocessError):
            pass
        shutil.rmtree(self.folder, ignore_errors=True)

    def attached(self, command: str, terminal) -> int:
        """Run COMMAND on the VM in the person's own TERMINAL (ssh -t, over the same connection), such as a sign-in
        that shows them a code; what it prints goes to stderr's side, so stdout keeps oo's own output."""
        shown = _stderr()
        try:
            return subprocess.run([*self.ssh, "-t", self.host, command], stdin=terminal, check=False,
                                  stdout=subprocess.DEVNULL if shown is None else shown,
                                  stderr=subprocess.DEVNULL if shown is None else shown).returncode
        except OSError:
            raise CliError("ssh_unavailable", "oo move-in needs the ssh command (OpenSSH), which isn't installed "
                                              "here.") from None


def _private_folder() -> Path:
    folder = Path(tempfile.mkdtemp(prefix="oo-move-in-"))
    if len(str(folder / "cm")) > SOCKET_PATH_MAX and Path("/tmp").is_dir():
        shutil.rmtree(folder, ignore_errors=True)
        folder = Path(tempfile.mkdtemp(prefix="oom-", dir="/tmp"))
    return folder


def _relay_log(path: Path) -> str:
    with path.open("rb") as log:
        log.seek(0, os.SEEK_END)
        log.seek(max(0, log.tell() - RELAY_LOG_BYTES))
        return log.read(RELAY_LOG_BYTES).decode("utf-8", "replace")


def _legacy_relay_refusal(error: dict) -> str:
    # refusal-copy: legacy producer without code: the Sunport API's VM terminal route
    if error["code"] == "vm_ssh_closed" and "status" not in error and "body" not in error:
        close = error.get("closeCode"), error.get("message")
        if close == (1008, "Access ended"):
            return "vm_access_ended"
        if close == (1013, "Relay busy"):
            return "vm_terminal_busy"
        if close == (1008, "job_in_flight"):
            return "job_in_flight"
    return error["code"]


def _relay_failure(lines: list[str], wrapper: str) -> None:
    """Read oo ssh-proxy's JSON envelope, ignoring OpenSSH's unstructured trailers."""
    text = "\n".join(lines)
    offset = len(text) + 1
    for line in reversed(lines):
        offset -= len(line) + 1
        try:
            result, _ = json.JSONDecoder().raw_decode(text, offset)
        except ValueError:
            continue
        error = result.get("error") if isinstance(result, dict) else None
        if not isinstance(error, dict) or not isinstance(error.get("code"), str):
            continue
        body = error.get("body")
        if isinstance(body, dict):
            code = body.get("error")
        elif "refusalCode" in error:
            code = error["refusalCode"]
        else:
            code = _legacy_relay_refusal(error)
        if not isinstance(code, str):
            continue
        if code == "agent_vm_not_found":
            if wrapper == "vm_ssh_unavailable":
                raise CliError(code, "The Sunport doesn't list the agent's VM yet, so SSH to it couldn't "
                                     "open. Nothing was copied; run oo move-in again.")
            continue
        if error.get("status") == 401:
            raise CliError(wrapper, "Your oo key was rejected. Run oo login or use a new key before trying again.")
        if error.get("status") == 403:
            raise CliError(wrapper, "Your key has no access to the agent's VM. Ask a Sunport administrator "
                           "to check your access before trying again.")
        if code == "vm_access_ended":
            raise CliError(wrapper, "Your access to the agent's VM ended. Ask a Sunport administrator "
                           "to check your access before trying again.")
        if code in {"vm_terminal_busy", "job_in_flight"}:
            raise CliError(wrapper, "Another operation is in progress on the Sunport's SSH relay. "
                           "Run oo move-in again once it ends.")


def _config_path(path: Path) -> str:
    """PATH as SSH's config reads it: as it is where it needs no quoting, as the temporary folders of Linux and macOS
    do; else in double quotes, with the forward slashes Windows' OpenSSH reads too, as a space would end it and a
    backslash escape what follows."""
    return str(path) if re.fullmatch(r"[\w./+-]+", str(path)) else f'"{path.as_posix()}"'


def connect(args, credential: Credential, agent: str, vm: bool = False) -> Remote:
    """One SSH connection to AGENT's VM, as its owner, or with VM to the service VM named AGENT, kept open for every
    command after it; or, where this computer's ssh can't share one (portable.SSH_MULTIPLEXING), the same settings for
    each command's own session, tried first."""
    folder, shared = _private_folder(), portable.SSH_MULTIPLEXING
    sunport = credential.profile or credential.origin
    # The shared connection's proxy outlives each command, so it writes what the relay refused to a file
    # (relay_failure); a session's own proxy says it on that command's stderr, and needs no shell to redirect it.
    block = relay.host_block(args, credential, agent, ["vm", "ssh-proxy", *([] if vm else ["--agent"]), agent],
                             sunport=sunport, proxy_stderr=str(folder / "relay.log") if shared else None)
    settings = "\n".join([
        block,
        # Only this run's own files: no known_hosts, keys or agent of the person's. The relay takes SSH's "none"
        # login, so no key is offered or read.
        f"  UserKnownHostsFile {_config_path(folder / 'known_hosts')}",
        "  GlobalKnownHostsFile /dev/null",
        "  IdentityAgent none",
        "  IdentitiesOnly yes",
        "  IdentityFile none",
        "  CertificateFile none",
        "  PubkeyAuthentication no",
        "  HostbasedAuthentication no",
        "  PasswordAuthentication no",
        "  KbdInteractiveAuthentication no",
        "  BatchMode yes",
        "  LogLevel ERROR",
        "  ServerAliveInterval 30",
        *(["  ControlMaster auto", f"  ControlPath {_config_path(folder / 'cm')}", "  ControlPersist 600"]
          if shared else []),
        ""])
    config = folder / "config"
    config.write_text(settings, encoding="utf-8")
    config.chmod(0o600)
    remote = Remote([*SSH, "-F", str(config)], agent, folder, shared)
    # The shared connection, in the background: -f returns once it is up, and its output goes to a file, never to a
    # pipe this process would wait on. Without one, the first command is the probe the preflight reads (probe), so
    # the same errors come first and it costs no session of its own.
    log = folder / "connect.log"
    try:
        with log.open("wb") as output:
            done = subprocess.run([*remote.ssh, *(["-f", "-N", agent] if shared else [agent, PROBE])],
                                  stdin=subprocess.DEVNULL, stdout=output if shared else subprocess.PIPE,
                                  stderr=output, timeout=300, check=False)
        if not shared and done.returncode == 0:
            remote.probed = _probed(done.stdout)
    except subprocess.TimeoutExpired:
        remote.close()
        raise unreachable(agent, "it didn't answer in five minutes") from None
    except OSError:
        remote.close()
        raise CliError("ssh_unavailable", "oo move-in needs the ssh command (OpenSSH), which isn't installed here.") from None
    if done.returncode != 0:
        said = _relay_log(log).strip().splitlines()
        try:
            said += _relay_log(folder / "relay.log").strip().splitlines()
        except OSError:
            pass
        remote.close()
        _relay_failure(said, "vm_ssh_unavailable")
        raise unreachable(agent, said[-1] if said else None)
    return remote


def unreachable(agent: str, said: str | None = None) -> CliError:
    """SSH to AGENT's VM didn't open, or didn't answer: what ssh or the relay said last (SAID), and how to check it."""
    return CliError("vm_ssh_unavailable", "oo couldn't reach the agent's VM over SSH through the Sunport"
                    + (f": {said[:300]}" if said else "") + f". Nothing was copied: oo vm status --agent {agent} shows "
                    "how it is; then run oo move-in again.")


# What the move needs to know of the VM before it changes anything, in one command: a POSIX df of its home, then
# "rsync" where it has one. It exits 0 whatever it found, so connect() can run it as its first command.
PROBE = "df -Pk .; if command -v rsync >/dev/null 2>&1; then echo rsync; fi"


def _probed(output: bytes) -> tuple[int | None, bool]:
    """PROBE's OUTPUT: the bytes free in the VM's home (None when df's answer can't be read), and whether it has
    rsync."""
    lines = output.decode("utf-8", "replace").strip().splitlines()
    rsync = bool(lines) and lines[-1] == "rsync"
    # df -P prints a heading, then one line: filesystem, 1024-blocks, used, available, capacity and where it is mounted.
    lines = lines[:-1] if rsync else lines
    fields = lines[-1].split() if len(lines) > 1 else []
    if len(fields) < 6 or not (fields[-3].isascii() and fields[-3].isdigit()) or not fields[-2].endswith("%"):
        return None, rsync
    return int(fields[-3]) * 1024, rsync


def probe(remote: Remote) -> tuple[int | None, bool]:
    """The VM's free disk in its home, where everything moves, and whether it has rsync (_probed), from one PROBE over
    the connection, once; connect() reads it first where ssh can't share one. A VM that doesn't answer (ssh's own exit
    255) stops here, with what ssh said last; a relay's refusal shows already when the connection opens (connect)."""
    if remote.probed is None:
        done = remote.run(PROBE)
        if done.returncode == 255:
            said = done.stderr.decode("utf-8", "replace").strip().splitlines()
            raise unreachable(remote.host, said[-1] if said else None)
        remote.probed = _probed(done.stdout if done.returncode == 0 else b"")
    return remote.probed


def free_disk(remote: Remote) -> int | None:
    """The bytes free in the VM's home (probe); None when its answer can't be read."""
    return probe(remote)[0]


_rsync: list[Rsync | None] = []


def local_rsync() -> Rsync | None:
    """This computer's rsync, when a real local copy shows it takes --files-from and --partial and copies exactly the
    files listed; None otherwise. Found once a run."""
    if _rsync:
        return _rsync[0]
    _rsync.append(_try_rsync(shutil.which("rsync")))
    return _rsync[0]


def _try_rsync(path: str | None) -> Rsync | None:
    if not path:
        return None
    with tempfile.TemporaryDirectory(prefix="oo-rsync-") as work:
        source, listing = Path(work, "source"), Path(work, "list")
        (source / "folder").mkdir(parents=True)
        (source / "listed").write_text("listed\n")
        (source / "folder" / "listed").write_text("listed\n")
        (source / "unlisted").write_text("unlisted\n")
        listing.write_text("listed\nfolder/listed\n")

        def copies(*options: str) -> Path | None:
            target = Path(work, f"copy{len(list(Path(work).glob('copy*')))}")
            try:
                done = subprocess.run([path, "-a", "--partial", f"--files-from={listing}", *options, f"{source}/",
                                       f"{target}/"], capture_output=True, timeout=30, check=False)
            except (OSError, subprocess.SubprocessError):
                return None
            return target if done.returncode == 0 else None

        copied = copies()
        if copied is None or not (copied / "folder" / "listed").is_file() or (copied / "unlisted").exists():
            return None
        owner = ("--no-owner", "--no-group")
        return Rsync(path, "--info=progress2" if copies("--info=progress2") else "--progress",
                     owner if copies(*owner) else ())


# A file rsync names in its errors on exit 23 or 24, or tar on the VM in its own: in quotes, as GNU rsync writes it
# (send_files failed to open "/…/x": Permission denied (13), file has vanished: "/…/x"), after "error:", as openrsync
# does (error: x: open (2) in /…: Permission denied), or after "tar:" (tar: x: Cannot open: Permission denied). rsync
# goes again without the files it named, at most RSYNC_PASSES times in all; then the tar stream copies the rest.
NAMED_FILE = re.compile(r"\"([^\"\n]+)\"|(?:error|tar): (.+?): ")
RSYNC_PASSES = 3


def rsync_command(rsync: Rsync, remote: Remote, source: Path, listing: Path, destination: str, *,
                  progress: bool) -> list[str]:
    """The rsync that copies the files LISTING names from SOURCE into DESTINATION on the VM, over the shared
    connection: -a keeps modes, times and links, but not this computer's owner where OWNER says so, and with
    --files-from never recurses into a folder it lists."""
    return [rsync.path, "-a", *rsync.owner, "--partial", f"--files-from={listing}", "-e", shlex.join(remote.ssh),
            *([rsync.progress] if progress else []), f"{source}/", f"{remote.host}:{destination}/"]


def remote_rsync(remote: Remote) -> bool:
    return probe(remote)[1]


@dataclass(frozen=True)
class Folder:
    """A repo's folder on the VM, as claim() found it. STATUS is "made" (now, for this repo), "new" (nothing there, and
    asked only to look), "ours" (oo move-in made it, and the VM copy is as oo left it), "changed" (oo move-in made it,
    and the VM copy changed since its last copy there: a commit, a moved branch or tag, an edit or a new file),
    "interrupted" (a copy oo started there stopped part way, and the VM copy isn't as it was when it started),
    "unpacked" (ours, but its refs couldn't be packed: NOTE says why) or "taken" (the VM's own). BESIDE is a free name
    next to it to suggest. clone_repo's are "cloned", "fetched", "taken" and "failed" (NOTE: git's last line)."""
    status: str
    beside: str | None = None
    note: str | None = None


def _write_mark(mark: str, sign: str, record: str) -> str:
    """The command that writes MARK and RECORD, a shell word, as the mark at SIGN, in one step."""
    return f"printf '%s\\n' {shlex.quote(mark)} {record} > {sign}.new && mv -f {sign}.new {sign}"


def apart(destination: str) -> str:
    """Where a plain folder's git dir lives on the VM, relative to its home, apart from the folder, which gets no .git:
    it holds oo's mark and nothing of the folder's files (FOLDER_STATE writes no object)."""
    return f".local/state/oo-move-in/{hashlib.sha256(destination.encode('utf-8', 'surrogateescape')).hexdigest()[:32]}"


def _state_of(folder: str, kept_apart: bool, single: bool) -> str:
    """The command that reads the state at FOLDER, a quoted path: a repo's STATE, a plain folder's FOLDER_STATE, or a
    single file's content hash (git hash-object without -w, which writes nothing)."""
    if single:
        return f"GIT_DIR=\"$G\" git hash-object --no-filters -- {folder}"
    return f"cd {folder} && {FOLDER_STATE if kept_apart else STATE}"


def claim(remote: Remote, destination: str, mark: str, **options) -> Folder:
    """Make DESTINATION (relative to the VM's home) for a repo, with MARK in it and a copy under way; or find it there
    with the same mark, from an earlier move, and compare the VM copy's state with the one recorded there. Anything
    else there is the VM's own and stays as it was. OPTIONS are claim_command's."""
    return read_claim(remote.check(claim_command(destination, mark, **options)), destination)


def claim_command(destination: str, mark: str, *, make: bool = True, resume: bool = False, kept_apart: bool = False,
                  single: bool = False) -> str:
    """claim()'s one command on the VM, whose answer read_claim() reads. MAKE False only looks; RESUME takes an
    interrupted copy as ours. KEPT_APART is a plain folder's: its git dir, which holds the mark, is apart(DESTINATION),
    made with no template, and its state is FOLDER_STATE. SINGLE, with KEPT_APART, is a single file's: DESTINATION is
    the file, which only the copy makes, and its state is its content's hash (_state_of).

    Where MAKE copies into a folder it found as its own, the same command packs its loose refs into packed-refs (rsync
    deletes nothing, so a loose ref left there would win over one this computer has packed since; no ref changes) and
    records that a copy is under way, with the state it starts from. One command looks, packs and records, and the
    copy follows it, so no other command on the VM comes between the look and the copy."""
    git = apart(destination) if kept_apart else f"{destination}/.git"
    folder, sign = shlex.quote(destination), shlex.quote(f"{git}/oo-move-in")
    init = f"{{ git init -q --bare --template= {shlex.quote(git)} >/dev/null 2>&1 || mkdir -p {shlex.quote(git)}; }}"
    made = init if single else f"mkdir {folder} && {init}" if kept_apart else f"mkdir {folder} {folder}/.git"
    # DESTINATION is the VM's, a POSIX path, whatever this computer's paths are.
    create = (f"mkdir -p {shlex.quote(str(PurePosixPath(destination).parent))} && {made} && printf "
              f"'%s\\n' {shlex.quote(mark)} 'copying empty' > {sign} && printf 'made\\0'" if make else "printf 'new\\0'")
    same = "[ \"$s\" != unknown ] && { [ \"$r\" = \"copied $s\" ] || [ \"$r\" = \"copying $s\" ]; }" \
        + (" || [ \"${r%% *}\" = copying ]" if resume else "")
    started = _write_mark(mark, sign, "\"copying $s\"")
    go = (f"if p=$(cd {folder} && export GIT_DIR=.git GIT_WORK_TREE=. && if git rev-parse --git-dir >/dev/null 2>&1; "
          f"then git pack-refs --all 2>&1 >/dev/null; fi); then {started} && printf 'ours\\0'; "
          "else printf 'unpacked\\0%s\\0' \"$p\"; fi" if make else "printf 'ours\\0'")
    # A file has no refs to pack.
    go = f"{started} && printf 'ours\\0'" if single and make else go
    return ((f"G=\"$HOME\"/{shlex.quote(git)}; " if kept_apart else "")
            + f"if [ -e {folder} ] || [ -L {folder} ]; then "
            f"if [ ! -L {folder} ] && [ ! -L {shlex.quote(git)} ] && [ -f {sign} ] && [ ! -L {sign} ] "
            f"&& [ \"$(head -n 1 {sign})\" = {shlex.quote(mark)} ]; then r=$(sed -n 2p {sign}); "
            f"s=$({_state_of(folder, kept_apart, single)}) || s=unknown; if {same}; then {go}; "
            "elif [ \"${r%% *}\" = copying ]; then printf 'interrupted\\0'; else printf 'changed\\0'; fi; "
            "else printf 'taken\\0'; fi; "
            f"n=2; while [ -e {folder}-$n ] || [ -L {folder}-$n ]; do n=$((n+1)); done; printf '%s\\0' \"$n\"; "
            f"else {create}; fi")


def read_claim(answer: bytes, destination: str) -> Folder:
    """What claim_command's ANSWER says of DESTINATION; one oo can't read stops the move."""
    said = answer.split(b"\0")
    kind = said[0].decode("ascii", "replace")
    if kind in ("made", "new") and len(said) == 2:
        return Folder(kind)
    if kind in ("ours", "changed", "interrupted", "taken") and len(said) == 3 and said[1].isdigit():
        return Folder(kind, f"{destination}-{said[1].decode()}")
    if kind == "unpacked" and len(said) == 4 and said[2].isdigit():
        lines = said[1].decode("utf-8", "replace").strip().splitlines()
        return Folder(kind, f"{destination}-{said[2].decode()}", lines[-1][:300] if lines else "git pack-refs failed")
    raise CliError("vm_command_failed", f"oo couldn't make {destination} on the VM. Run oo move-in again.")


def record(remote: Remote, destination: str, mark: str, **options) -> None:
    """Record the state a copy that just ran left in DESTINATION (record_command, with OPTIONS)."""
    remote.check(record_command(destination, mark, **options))


def record_command(destination: str, mark: str, *, kept_apart: bool = False, single: bool = False) -> str:
    """record()'s one command on the VM: it records the state a copy that just ran left in DESTINATION, which the next
    move compares the VM copy with: after rsync finished, a partial transfer's exit included, or the tar stream. One
    oo can't read is "unknown".

    The same command makes the VM's user, the one this SSH runs as, the owner of everything in DESTINATION, a folder
    oo move-in made: rsync run as root there, or a tar unpacked as root, keeps this computer's user and group IDs,
    and git refuses a repo another user owns ("dubious ownership"). chown -R -P -h changes links themselves and
    follows none, so nothing outside DESTINATION changes, nor DESTINATION's parent. KEPT_APART and SINGLE are as
    claim()'s."""
    place = apart(destination) if kept_apart else f"{destination}/.git"
    folder, git, sign = shlex.quote(destination), shlex.quote(place), shlex.quote(f"{place}/oo-move-in")
    copied = _write_mark(mark, sign, "\"copied $s\"")
    own = f"chown -R -P -h -- \"$(id -u):$(id -g)\" {folder}"
    # A single file skipped as it was copied (it couldn't be read here) isn't there to own.
    own = f"{{ [ ! -e {folder} ] || {own}; }}" if single else own
    return ((f"G=\"$HOME\"/{git}; " if kept_apart else "")
            + f"if [ ! -L {folder} ] && [ -d {git} ] && [ ! -L {git} ]; then "
            f"s=$({_state_of(folder, kept_apart, single)}) || "
            f"s=unknown; {copied} && {own}; fi")


@dataclass
class Claimed:
    """A claim and a record that run in the same SSH session as a repo's tar (stream_repo): CLAIM and RECORD are
    claim_command's and record_command's for PLACE. FOLDER is what the claim found, and RECORDED whether the record
    ran, the tar having finished."""
    claim: str
    record: str
    place: str
    folder: Folder | None = None
    recorded: bool = False
    conflicted: bool = False
    recovery: str | None = None
    staged: str | None = None
    mark: str | None = None


# The last member of a tar a claim and a record go with (_around): only a stream that reached its end leaves it, as
# tar can end well on a stream cut between two members, so only that stream is recorded. It is removed at once.
SENT = ".oo-move-in-sent"


def _tree_stamp(folder: str) -> str:
    """Hash the live snapshot's metadata, including ignored files and Git internals, without following links."""
    # The root's ctime changes at exchange; entries retain their inodes. NULs delimit even unusual filenames.
    manifest = "find . ! -path . ! -path ./.git/oo-move-in -printf '%P\\0%y %s %T@ %C@ %i %m %U %G %l\\0'"
    return (f't=$(mktemp) || exit 1; (cd {shlex.quote(folder)} && {manifest}) > "$t" && '
            'LC_ALL=C sort -z -o "$t" "$t" && h=$(sha256sum "$t") && printf "%s\\n" "${h%% *}"; '
            'c=$?; rm -f "$t"; exit "$c"')


def _around(tar: str, claimed: Claimed, sent: str, prepare: str = "true") -> str:
    """One command on the VM: the claim, the kind it found on a line of its own, then where the folder is oo's (made,
    or ours) TAR reading the stream, and the record once TAR exits 0 and the stream's last member, SENT, came (71 if
    the record failed, 72 if SENT didn't come); else claim's whole answer, for read_claim(), with nothing read. Its
    exit is TAR's, or the claim's."""
    if claimed.staged:
        stage = shlex.quote(claimed.staged)
        place = shlex.quote(claimed.place)
        # Keep the displaced directory: writers with an open file descriptor can still be using it after exchange.
        return (f'o=$(mktemp) || exit 1; ({claimed.claim}) > "$o"; c=$?; '
                f"k=$(tr '\\0' '\\n' < \"$o\" | head -n 1); printf '%s\\n' \"$k\"; "
                f'case "$c $k" in "0 made" | "0 ours") '
                f'snapshot=$({_tree_stamp(claimed.place)}) || exit 73; '
                f'mkdir {stage} && cp -a {place}/. {stage}/ || exit 1; '
                f'{tar}; t=$?; if [ -f {sent} ]; then rm -f {sent}; '
                f'if [ "$t" = 0 ]; then {prepare} && ({_publish_command(claimed)}); t=$?; fi; '
                f'elif [ "$t" = 0 ]; then t=72; fi;; *) cat "$o"; t=$c;; esac; '
                f'rm -f "$o"; exit "$t"')
    return (f"o=$(mktemp) || exit 1; ({claimed.claim}) > \"$o\"; c=$?; k=$(tr '\\0' '\\n' < \"$o\" | head -n 1); "
            f"printf '%s\\n' \"$k\"; case \"$c $k\" in \"0 made\" | \"0 ours\") "
            f"keep=; [ \"$k\" != made ] || keep=--keep-old-files; {tar} $keep; t=$?; if [ -f {sent} ]; then "
            f"rm -f {sent}; [ \"$t\" != 0 ] || ({claimed.record}) || t=71; elif [ \"$t\" = 0 ]; then t=72; fi;; "
            f"*) cat \"$o\"; t=$c;; esac; rm -f \"$o\"; exit \"$t\"")


def staged_claim(destination: str, mark: str, *, resume: bool = False) -> Claimed:
    """A repo tar is unpacked privately; the live directory is exchanged, never overwritten or deleted."""
    stage = destination + ".oo-transfer-" + uuid.uuid4().hex
    return Claimed(claim_command(destination, mark, resume=resume), record_command(destination, mark),
                   destination, staged=stage, mark=mark)


def _publish_command(claimed: Claimed) -> str:
    destination, stage, mark = claimed.place, claimed.staged, claimed.mark
    place, staging = shlex.quote(destination), shlex.quote(stage)
    # renameat2 is Linux's atomic directory exchange; fail closed on a VM/filesystem without it.
    exchange = ("import ctypes,os,sys; c=ctypes.CDLL(None,use_errno=True); "
                "r=c.renameat2(-100,os.fsencode(sys.argv[1]),-100,os.fsencode(sys.argv[2]),2); "
                "e=ctypes.get_errno(); "
                "sys.exit(0) if r==0 else sys.exit(os.strerror(e))")
    publish = (f'current=$({_tree_stamp(destination)}) && [ "$current" = "$snapshot" ] || exit 73; '
               f'({record_command(stage, mark)}) || exit 71; '
               f'python3 -c {shlex.quote(exchange)} {staging} {place} || exit 74; '
               f'current=$({_tree_stamp(stage)}) && [ "$current" = "$snapshot" ] || exit 75')
    return publish


def github_status(remote: Remote) -> dict | None:
    """What oo github status on the VM says once it is signed in to GitHub: its login, and the app's installations,
    each with the first 100 repos it reaches and their total (github.py _status). None while it isn't signed in (or
    has no oo): it prints an error instead."""
    done = remote.run("oo github status")
    try:
        said = json.loads(done.stdout.decode("utf-8", "replace") or "null")
    except ValueError:
        return None
    return said if done.returncode == 0 and isinstance(said, dict) and said.get("login") else None


def clone_repo(remote: Remote, destination: str, mark: str, url: str) -> Folder:
    """One command on the VM for a repo from GitHub: where nothing is at DESTINATION (relative to the VM's home), git
    clones URL there as the VM's user and oo leaves MARK in it, with the state the clone left; in a folder oo move-in
    made for it before, git fetches, which changes no branch, file or index of the agent's. Anything else there is the
    VM's own and stays ("taken"). git never asks for a password: the VM's oo github git-credential answers, or it
    fails."""
    folder, sign = shlex.quote(destination), shlex.quote(f"{destination}/{MARK}")
    git, cloned = "GIT_TERMINAL_PROMPT=0 git", _write_mark(mark, sign, "\"copied $s\"")
    said = remote.check(
        f"if [ -e {folder} ] || [ -L {folder} ]; then "
        f"if [ ! -L {folder} ] && [ ! -L {folder}/.git ] && [ -f {sign} ] && [ ! -L {sign} ] "
        f"&& [ \"$(head -n 1 {sign})\" = {shlex.quote(mark)} ]; then "
        f"if o=$({git} -C {folder} fetch -q 2>&1); then printf 'fetched\\0'; else printf 'failed\\0%s\\0' \"$o\"; fi; "
        f"else n=2; while [ -e {folder}-$n ] || [ -L {folder}-$n ]; do n=$((n+1)); done; "
        "printf 'taken\\0%s\\0' \"$n\"; fi; "
        f"elif mkdir -p {shlex.quote(str(PurePosixPath(destination).parent))} && o=$({git} clone -q {shlex.quote(url)} {folder} "
        f"2>&1); then s=$(cd {folder} && {STATE}) || s=unknown; {cloned} "
        "&& printf 'cloned\\0'; "
        "else printf 'failed\\0%s\\0' \"$o\"; fi").split(b"\0")
    kind = said[0].decode("ascii", "replace")
    if kind in ("cloned", "fetched") and len(said) == 2:
        return Folder(kind)
    if kind == "taken" and len(said) == 3 and said[1].isdigit():
        return Folder(kind, f"{destination}-{said[1].decode()}")
    if kind == "failed" and len(said) == 3:
        lines = said[1].decode("utf-8", "replace").strip().splitlines()
        return Folder(kind, note=lines[-1][:300] if lines else "git failed")
    raise CliError("vm_command_failed", f"oo couldn't clone into {destination} on the VM. Run oo move-in again.")


def write_new(remote: Remote, destination: str, files: dict[str, bytes]) -> None:
    """Write each of FILES, relative to DESTINATION on the VM, where nothing is there yet, readable by its owner only:
    a repo's git config without its secret, in place of the one that stayed behind."""
    for rel, data in files.items():
        path = shlex.quote(f"{destination}/{rel}")
        remote.check(f"if [ -e {path} ] || [ -L {path} ]; then cat >/dev/null; else (umask 077 && cat > {path}); fi",
                     data=data)


def _rsync_pass(remote: Remote, rsync: Rsync, source: Path, files: list[str], destination: str, *,
                progress: bool) -> subprocess.CompletedProcess:
    """One rsync of FILES, as rsync_repo runs it: what it did, whatever its exit."""
    with tempfile.NamedTemporaryFile("wb", prefix="oo-move-in-", suffix=".list", delete=False) as listing:
        listing.write(b"".join(name.encode("utf-8", "surrogateescape") + b"\n" for name in files))
    try:
        shown = _stderr() if progress else None
        command = rsync_command(rsync, remote, source, Path(listing.name), destination, progress=shown is not None)
        try:
            # rsync's progress goes to the terminal's stderr, never to stdout, which carries oo's own output.
            return subprocess.run(command, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL if shown is None else shown, stderr=subprocess.PIPE,
                                  check=False)
        except OSError:
            raise CliError("rsync_unavailable", "rsync couldn't start; run oo move-in again.") from None
    finally:
        os.unlink(listing.name)


def rsync_repo(remote: Remote, rsync: Rsync, source: Path, files: list[str], destination: str, *,
               progress: bool) -> tuple[list[tuple[str, str]], list[str]]:
    """Copy one repo with rsync into DESTINATION (relative to the VM's home), a folder claim() made, or found as its
    own and as it left it. Files the VM has there already are brought up to date; nothing else on the VM changes.
    Returns the files skipped, each (its path here, why), and warnings.

    A file rsync's errors name when it exits 23 or 24 (_named), one it couldn't read here or write there, or
    one that vanished while it ran, is skipped: rsync goes again without them, at most RSYNC_PASSES times in all, so
    the rest is copied however rsync went on after such a file (openrsync names one a pass, and stops at a listed
    file that is gone). Where rsync still names files then, rsync is the fast path no longer: the tar stream copies the
    rest into the same folder in one pass (stream_repo), skipping each file it can't read. A copy rsync can't finish
    for a reason it names no file for gives a warning, and the next run copies the repo again."""
    skipped: dict[str, str] = {}
    for _ in range(RSYNC_PASSES):
        done = _rsync_pass(remote, rsync, source, [name for name in files if name not in skipped], destination,
                           progress=progress)
        named = _named(done.stderr, set(files) - skipped.keys()) if done.returncode in (23, 24) else {}
        if not named:
            break
        skipped.update(named)
    gone = [(str(source / name), reason) for name, reason in skipped.items()]
    if named:
        return gone + stream_repo(remote, source, [name for name in files if name not in skipped], destination,
                                  progress=progress), []
    if done.returncode in (23, 24):
        return gone, [f"{source.name}: rsync couldn't copy every file (exit {done.returncode}); run oo move-in again "
                      "to copy the rest"]
    if done.returncode != 0:
        remote.relay_failure("rsync_failed")
        said = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise CliError("rsync_failed", f"rsync stopped copying {source.name} (exit {done.returncode}"
                       + (f": {said[-1][:300]}" if said else "") + "). Run oo move-in again: it goes on from there.")
    return gone, []


def _named(said: bytes, files: set[str]) -> dict[str, str]:
    """The FILES rsync's or tar's error lines (SAID) name, each with its words for why: a path in a line names the
    listed file it ends with, here or on the VM (NAMED_FILE), and the why is the line's last part (Permission denied
    (13) is permission denied; file has vanished: "…" is file has vanished)."""
    named = {}
    for line in said.decode("utf-8", "surrogateescape").splitlines():
        for quoted, bare in NAMED_FILE.findall(line):
            parts = (quoted or bare).split("/")
            name = next((rel for rel in ("/".join(parts[index:]) for index in range(len(parts))) if rel in files), None)
            if name:
                words = line.split(": ")
                last = words[-2] if len(words) > 1 and words[-1].startswith('"') else words[-1]
                named[name] = why(re.sub(r"\s*\(\d+\)$", "", last).strip())
    return named


def why(said: OSError | str) -> str:
    """Why a file was skipped, as the report gives it, from a small letter: an OSError's strerror (permission denied),
    or rsync's words."""
    text = said if isinstance(said, str) else said.strerror or str(said)
    return text[:1].lower() + text[1:]


def _stderr() -> int | None:
    try:
        return sys.stderr.fileno()
    except (OSError, ValueError):
        return None


def tar_entries(source: Path, files: list[str]) -> tuple[list[tuple[tarfile.TarInfo, Path | None]],
                                                         list[tuple[str, str]]]:
    """The listed files as tar members, with the folders on the way to them, as vm_files sends a folder; and the files
    skipped, each (its path here, why): one that is gone, or can't be read here (each is opened once to tell)."""
    entries: list[tuple[tarfile.TarInfo, Path | None]] = []
    skipped: list[tuple[str, str]] = []
    folders: set[str] = set()
    with tarfile.open(fileobj=io.BytesIO(), mode="w", format=tarfile.PAX_FORMAT) as probe:
        for name in files:
            parts, local = name.split("/"), source / name
            try:
                for depth in range(1, len(parts)):
                    folder = "/".join(parts[:depth])
                    if folder not in folders:
                        entries.append((probe.gettarinfo(str(source / folder), arcname=folder), None))
                        folders.add(folder)
                info = probe.gettarinfo(str(local), arcname=name)
                if info.isreg():
                    with local.open("rb"):
                        pass
            except OSError as error:
                skipped.append((str(local), why(error)))
                continue
            if info.isdir():
                if name not in folders:
                    folders.add(name)
                    entries.append((info, None))
            elif info.isreg() or info.issym():
                entries.append((info, local if info.isreg() else None))
    return entries, skipped


def stream_repo(remote: Remote, source: Path, files: list[str], destination: str, *, progress: bool,
                again: bool = True, as_name: str = "", claimed: Claimed | None = None,
                rewrites: dict[str, bytes] | None = None) -> list[tuple[str, str]]:
    """Copy one repo where rsync isn't on both sides: the listed files as a tar built here (tar_entries) and streamed
    over one SSH session into tar -x in DESTINATION (relative to the VM's home), a folder claim() made, or found as its
    own and as it left it. Files the VM has there already are replaced; nothing else on the VM changes. Bytes go as
    they are, with the modes tar sets and never this computer's owner (--no-same-owner): record() makes the VM's user
    the owner. Returns the files skipped, each (its path here, why): those tar_entries skips, and those tar there names
    in its errors (_named) when it read the whole stream, a mode it couldn't set included, which stops nothing.
    AS_NAME is the name a single file gets there (--to), in place of its own.

    With CLAIMED, the claim and the record run in the same session (_around). A staged claim extracts away from the
    live Git repo, validates it again, records the staging tree's baseline, then atomically exchanges the directories.
    The displaced live tree is retained, including any writes through open descriptors after publication.

    A file that can't be read, or got shorter, while the tar is sent: the files are read again, and the repo is sent
    once more (AGAIN), in a session of its own. A tar on the VM that stopped before the end, or named no file, stops
    the move here."""
    entries, skipped = tar_entries(source, files)
    for info, _ in entries if as_name else []:
        info.name = as_name
    prepare = []
    configs = []
    if claimed and claimed.staged:
        # Like sanitized configs, ordinary Git configs fill only an absent VM config.
        for info, local in entries:
            if local and local.name in {"config", "config.worktree"} and (local.parent / "HEAD").is_file():
                configs.append((info.name, info))
                info.name = ".oo-move-rewrite-" + uuid.uuid4().hex
    rewritten = tempfile.TemporaryDirectory(prefix="oo-move-rewrites-") if rewrites else None
    if rewritten:
        for index, (name, data) in enumerate(rewrites.items()):
            path = Path(rewritten.name, str(index))
            path.write_bytes(data)
            temporary = ".oo-move-rewrite-" + uuid.uuid4().hex
            info = tarfile.TarInfo(temporary)
            info.size, info.mode = len(data), 0o600
            entries.append((info, path))
            configs.append((name, info))
    for name, info in configs:
        target = shlex.quote(f"{claimed.staged}/{name}")
        uploaded = shlex.quote(f"{claimed.staged}/{info.name}")
        prepare.append(f"if [ -e {target} ] || [ -L {target} ]; then rm -f {uploaded}; "
                       f"else mv -T -- {uploaded} {target}; fi")
    shown = vm_files._Progress(vm_files._tar_size(entries)) if progress else None
    command = tar = f"tar -x --no-same-owner -C {shlex.quote(destination)} -f -"
    if claimed:
        if claimed.staged:
            tar = f"tar -x --no-same-owner -C {shlex.quote(claimed.staged)} -f -"
        command = _around(tar, claimed, shlex.quote(f"{claimed.staged or destination}/{SENT}"),
                          " && ".join(prepare) or "true")
        last = tarfile.TarInfo(SENT)
        last.mode, last.mtime = 0o600, int(time.time())
        entries = [*entries, (last, None)]
    sent, failed, broken, kind, answer = 0, None, False, "made", b""
    with tempfile.TemporaryFile() as said:
        try:
            # tar's errors go to a file, so a long run of them never fills a pipe and stops the stream.
            process = subprocess.Popen([*remote.ssh, remote.host, command], stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE if claimed else subprocess.DEVNULL, stderr=said)
        except OSError:
            raise CliError("ssh_unavailable", "oo move-in needs the ssh command (OpenSSH), which isn't installed "
                                              "here.") from None

        def write(data: bytes) -> None:
            nonlocal sent
            process.stdin.write(data)
            sent += len(data)
            if shown:
                shown.update(sent)

        try:
            if claimed:
                kind = process.stdout.readline().strip().decode("ascii", "replace")
            if kind in ("made", "ours"):
                vm_files._write_tar(entries, write)
        except BrokenPipeError:
            broken = True
        except OSError as error:
            # A file here that can't be read, or got shorter: this tar of the repo doesn't count.
            failed = error
            process.kill()
        finally:
            # However the stream ended (Ctrl-C too), tar on the VM ends with what it got before anything goes on.
            try:
                process.stdin.close()
            except OSError:
                broken = True
            if claimed:
                with process.stdout:
                    answer = process.stdout.read()
            code = process.wait()
        said.seek(0)
        errors = said.read()
    if rewritten:
        rewritten.cleanup()
    if shown:
        shown.done(sent)
    if claimed:
        claimed.folder = Folder(kind) if kind in ("made", "ours") else None
        claimed.recorded = code == 0 and claimed.folder is not None and failed is None
    if claimed and claimed.staged and code in (0, 75):
        claimed.recovery = claimed.staged
    if claimed and claimed.staged and code in (73, 75):
        claimed.conflicted = True
        return skipped + [(str(source / name), "file exists") for name in files]
    if failed is not None:
        if claimed and claimed.staged and again:
            claimed.staged = destination + ".oo-transfer-" + uuid.uuid4().hex
            return stream_repo(remote, source, files, destination, progress=progress, again=False,
                               as_name=as_name, claimed=claimed, rewrites=rewrites)
        if again:
            return stream_repo(remote, source, files, destination, progress=progress, again=False, as_name=as_name)
        raise CliError("local_file_unreadable", f"Reading {source.name} here failed as it was copied ({why(failed)}). "
                       "Run oo move-in again: it goes on from there.")
    lines = errors.decode("utf-8", "replace").strip().splitlines()
    if code == 255:
        raise unreachable(remote.host, lines[-1] if lines else None)
    if claimed and claimed.folder is None:
        # The claim left the folder as it is, or failed (as remote.check would have it): no tar went.
        if code:
            raise CliError("vm_command_failed", f"A command on the VM failed: {lines[-1] if lines else code}. Run oo "
                                                "move-in again to go on from there.")
        claimed.folder = read_claim(answer, claimed.place)
        return []
    if code == 71 and claimed:
        raise CliError("vm_command_failed", f"Recording {source.name}'s copy on the VM failed. Run oo move-in again "
                                            "to go on from there.")
    named = _named(errors, {as_name} if as_name else set(files)) if code and not broken else {}
    if claimed and claimed.staged and code and named:
        claimed.conflicted = True
        return skipped + [(str(source / name), named.get(name, "not published")) for name in files]
    if claimed and kind == "made":
        claimed.conflicted = claimed.conflicted or any(reason == "file exists" for reason in named.values())
    if code and not named:
        raise CliError("tar_failed", f"tar on the VM stopped copying {source.name} (exit {code}"
                       + (f": {lines[-1][:300]}" if lines else "") + "). Run oo move-in again: it goes on from there.")
    return skipped + [(str(source / (files[0] if as_name else name)), reason) for name, reason in named.items()]


def missing(remote: Remote, paths: list[str]) -> set[str]:
    """Which of PATHS, relative to the VM's home, it has nothing at. A link or a non-directory parent blocks the
    path, and so does a line break in its name. The
    paths go on the command's input, one a line, so there is no limit to how many."""
    asked = [path for path in paths if "\n" not in path and "\r" not in path]
    if not asked:
        return set()
    script = ('while IFS= read -r p; do l=; d=$p; while case $d in */*) true;; *) false;; esac; do d=${d%/*}; '
              'if [ -L "$d" ] || { [ -e "$d" ] && [ ! -d "$d" ]; }; then l=1; break; fi; done; '
              'if [ -n "$l" ] || [ -e "$p" ] || [ -L "$p" ]; then printf \'%s\\n\' "$p"; fi; done')
    data = "".join(f"{path}\n" for path in asked).encode("utf-8", "surrogateescape")
    there = set(remote.check(script, data=data).decode("utf-8", "surrogateescape").split("\n"))
    return {path for path in asked if path not in there}


def copy_dotfiles(remote: Remote, items: list[tuple[str, list[tuple[str, str]]]]) -> tuple[list[str], list[str],
                                                                                           list[tuple[str, str]]]:
    """Copy each (DESTINATION, files) where the VM has nothing at DESTINATION, relative to its home: a file to its
    place, a folder whole, each file (its path here, its path on the VM). Returns what was copied, what the VM kept
    as it was, and the files skipped, each (its path here, why): one that can't be read here stays, and the rest of its
    folder goes. tar -k never replaces a file that turned up there meanwhile."""
    absent = missing(remote, [destination for destination, _ in items])
    buffer = io.BytesIO()
    copied, kept, skipped = [], [], []
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT) as archive:
        for destination, files in items:
            if destination not in absent:
                kept.append(destination)
                continue
            added = False
            for source, arcname in files:
                # Read whole before it goes in, so a file that fails part way adds nothing.
                try:
                    info = archive.gettarinfo(source, arcname=arcname)
                    data = Path(source).read_bytes() if info is not None and info.isreg() else None
                except OSError as error:
                    skipped.append((source, why(error)))
                    continue
                if info is None:
                    continue
                if data is not None:
                    info.size = len(data)
                archive.addfile(info, None if data is None else io.BytesIO(data))
                added = True
            if added:
                copied.append(destination)
    if copied:
        remote.check(UNTAR, data=buffer.getvalue())
    return copied, kept, skipped


def copy_new(remote: Remote, items: list[tuple[str, str | None, bytes | None, int]]) -> tuple[list[str], list[str],
                                                                                            list[tuple[str, str]]]:
    """Copy each (DESTINATION, SOURCE, DATA, MODE), a file, to DESTINATION relative to the VM's home where the VM has
    nothing there: DATA with MODE, or the file at SOURCE here. Returns the destinations copied, those the VM kept as
    it had them, and the files skipped, each (SOURCE, why): gone from here since it was read, or unreadable. tar -k
    never replaces a file that turned up there meanwhile."""
    absent = missing(remote, sorted({item[0] for item in items}))
    buffer = io.BytesIO()
    copied, kept, skipped = [], [], []
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT) as archive:
        for destination, source, data, mode in items:
            if destination not in absent or destination in copied:
                kept.append(destination)
                continue
            if data is None:
                # Read whole before it goes in, so a file that fails part way adds nothing.
                try:
                    info = archive.gettarinfo(source, arcname=destination)
                    if not info.isreg():
                        continue
                    read = Path(source).read_bytes()
                except OSError as error:
                    skipped.append((source, why(error)))
                    continue
                info.size = len(read)
                archive.addfile(info, io.BytesIO(read))
            else:
                info = tarfile.TarInfo(destination)
                info.size, info.mode, info.mtime = len(data), mode, int(time.time())
                archive.addfile(info, io.BytesIO(data))
            copied.append(destination)
    if copied:
        remote.check(UNTAR, data=buffer.getvalue())
    return copied, kept, skipped


# Unpacks a tar from stdin in the VM's home, never over a file there: GNU tar, as on the VM, skips a file that is there;
# another tar's -k keeps it. --no-same-owner: tar run as root would keep this computer's user and group IDs, which the
# VM has no account for, so what it unpacks belongs to the VM's user.
UNTAR = ("if tar --version 2>/dev/null | grep -q GNU; then tar -x --no-same-owner --skip-old-files -f -; "
         "else tar -x -k --no-same-owner -f -; fi")
CLAUDE_JSON = ".claude.json"
# Claude Code saves ~/.claude.json under this lock (proper-lockfile's): it makes the folder, reads the file again,
# writes it and removes the folder, and it removes a folder over 10 s old, left by a Claude Code that stopped.
CLAUDE_JSON_LOCK = ".claude.json.lock"


def same(remote: Remote, path: str, data: bytes) -> bool:
    """Whether the VM has DATA at PATH, relative to its home, as a plain file."""
    quoted = shlex.quote(path)
    return remote.run(f"[ -f {quoted} ] && [ ! -L {quoted} ] && cmp -s - {quoted}", data=data).returncode == 0


def add_mcp_servers(remote: Remote, servers: dict) -> tuple[list[str], list[str], str | None]:
    """Add each of SERVERS to the VM's ~/.claude.json where it has no MCP server of that name, and change nothing else
    in it: the file is read, the missing servers added, and it is written back only while it is as it was read (the
    same cksum). One the VM doesn't have yet is made, mode 0600, never over one that turned up meanwhile. The check
    and the write happen while oo holds Claude Code's own lock (CLAUDE_JSON_LOCK), so a save of Claude Code's waits for
    them and then reads the file again; a lock still held after about a second keeps the file as it is. Only a Claude
    Code that writes without the lock (one too old to take it, or one that gave up waiting for it) could still land a
    save between the check and the write. Returns the servers added, those the VM kept as it had them, and why nothing
    was written, if so."""
    said = remote.check(f"if [ -L {CLAUDE_JSON} ]; then printf 'link\\n'; elif [ -f {CLAUDE_JSON} ]; then "
                        f"printf 'file %s\\n' \"$(cksum < {CLAUDE_JSON})\"; cat {CLAUDE_JSON}; "
                        f"elif [ -e {CLAUDE_JSON} ]; then printf 'other\\n'; else printf 'none\\n'; fi")
    first, _, content = said.partition(b"\n")
    kind, _, checksum = first.decode("utf-8", "replace").partition(" ")
    names = list(servers)
    if kind in {"link", "other"}:
        return [], names, "the VM's ~/.claude.json isn't a plain file, so it was left as it is"
    current: dict = {}
    if kind == "file":
        try:
            current = json.loads(content or b"{}")
        except ValueError:
            current = None
        if not isinstance(current, dict) or not isinstance(current.get("mcpServers", {}), dict):
            return [], names, "the VM's ~/.claude.json isn't JSON oo can add to, so it was left as it is"
    there = current.get("mcpServers") or {}
    added = [name for name in names if name not in there]
    if not added:
        return [], names, None
    merged = {**current, "mcpServers": {**there, **{name: servers[name] for name in added}}}
    data = (json.dumps(merged, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    # mktemp makes a new file of its own, mode 0600: never one there already, nor a link. mkdir takes the lock only
    # where nobody holds it; five tries 0.2 s apart outlast a save under way, and the lock goes when the command ends.
    write = [f"t=$(mktemp {CLAUDE_JSON}.oo-move-in.XXXXXX) && cat > \"$t\" || exit 1",
             f"n=0; until mkdir {CLAUDE_JSON_LOCK} 2>/dev/null; do n=$((n + 1)); "
             "if [ \"$n\" -ge 5 ]; then rm -f \"$t\"; printf changed; exit 0; fi; sleep 0.2; done",
             f"trap 'rmdir {CLAUDE_JSON_LOCK}' EXIT"]
    if kind == "file":
        write.append(f"if [ ! -L {CLAUDE_JSON} ] && [ \"$(cksum < {CLAUDE_JSON})\" = {shlex.quote(checksum)} ]; then "
                     f"mv -f \"$t\" {CLAUDE_JSON} && printf written; else rm -f \"$t\"; printf changed; fi")
    else:
        # ln makes the file only where nothing is, in one step.
        write.append(f"if ln \"$t\" {CLAUDE_JSON} 2>/dev/null; then rm -f \"$t\"; printf written; else rm -f \"$t\"; "
                     "printf changed; fi")
    if remote.check("\n".join(write), data=data).strip() != b"written":
        return [], names, "the VM's ~/.claude.json changed while oo read it, so it was left as it is; run oo move-in again"
    return added, [name for name in names if name not in added], None


def apply_git_config(remote: Remote, values: list[tuple[str, str]]) -> tuple[list[str], list[str]]:
    """Set each git config --global key the VM doesn't have yet; a key it has keeps its value. Returns what was set
    and what was kept, of the keys oo sent, as the VM says; nothing when the VM has no git."""
    if not values:
        return [], []
    keys = dict.fromkeys(key for key, _ in values)
    lines = ["command -v git >/dev/null 2>&1 || exit 0"]
    for key, value in values:
        key, value = shlex.quote(key), shlex.quote(value)
        lines.append(f"if git config --global --get {key} >/dev/null 2>&1; then printf 'kept %s\\n' {key}; "
                     f"else git config --global {key} {value} && printf 'set %s\\n' {key}; fi")
    said = set(remote.check("\n".join(lines)).decode("utf-8", "replace").splitlines())
    return [key for key in keys if f"set {key}" in said], [key for key in keys if f"kept {key}" in said]
