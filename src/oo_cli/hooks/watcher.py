"""One disposable watcher per harness session; never launches or restarts a harness."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import time

from . import connection
from .. import credentials, session


def state_path(harness: str, session_id: str, suffix="watch") -> Path:
    key = hashlib.sha256(f"{harness}:{session_id}".encode()).hexdigest()
    return credentials.config_root() / "session-hooks" / f"{key}.{suffix}.json"


def write(path: Path, value: dict) -> None:
    credentials.config_root().mkdir(mode=0o700, parents=True, exist_ok=True)
    credentials.atomic_write(path, value)


def read(path: Path) -> dict:
    try:
        return json.loads(credentials.protected_read(path))
    except Exception:
        return {}


def identity(pid: int, unknown: str | None = None) -> str | None:
    """The process's start, None once it is gone or a zombie, or `unknown` when ps doesn't answer in time: a busy
    computer can take longer than that, which says nothing about the process."""
    try:
        if Path("/proc").is_dir():
            raw = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
            return None if raw[0] == "Z" else raw[19]
        result = subprocess.run(["ps", "-p", str(pid), "-o", "lstart=", "-o", "stat="],
                                capture_output=True, text=True, timeout=0.3)
        fields = result.stdout.split()
        return " ".join(fields[:-1]) if len(fields) > 1 and not fields[-1].startswith("Z") else None
    except (OSError, IndexError):
        return None
    except subprocess.TimeoutExpired:
        return unknown


def harness_pid(harness: str) -> int | None:
    """Walk past hook shells to the real harness, not the terminal or a transient sh -c."""
    pid = os.getppid()
    while pid > 1:
        if Path("/proc").is_dir():
            try:
                comm = Path(f"/proc/{pid}/comm").read_text().strip().lower()
                argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")[:2]
                names = [Path(word.decode(errors="replace")).name.lower() for word in argv]
                fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
                parent = int(fields[1])
            except (OSError, ValueError, IndexError):
                return None
        else:
            done = subprocess.run(["ps", "-p", str(pid), "-o", "ppid=", "-o", "comm="],
                                  capture_output=True, text=True, timeout=0.3)
            fields = done.stdout.strip().split(maxsplit=1)
            if len(fields) != 2:
                return None
            parent, comm = int(fields[0]), Path(fields[1]).name.lower()
            names = [comm]
        command = {"claude-code": "claude", "codex": "codex", "pi": "pi"}.get(harness, harness)
        if any(name in {command, command + ".exe"} for name in [comm, *names]):
            return pid
        pid = parent
    return None


def start(args, session_id: str, pid: int) -> None:
    from .cli import connection_options, detached
    stamp = identity(pid)
    if not stamp:
        return
    path = state_path(args.harness, session_id)
    token = secrets.token_hex(12)
    write(path, {"token": token, "identity": stamp})
    detached([*connection_options(args), "session", "watch", "--harness", args.harness, "--session", session_id,
              "--pid", str(pid), "--watch-token", token])


def finish(harness: str, session_id: str) -> None:
    state_path(harness, session_id).unlink(missing_ok=True)
    state_path(harness, session_id, "delivery").unlink(missing_ok=True)


def run(args) -> int:
    from .cli import DETACHED_SECONDS, bounded, debug
    if os.environ.get("OO_HOOKS") == "0" or not args.session or not args.pid:
        return 0
    path = state_path(args.harness, args.session)
    try:
        initial = read(path)
        if initial.get("token") != args.watch_token:
            return 0
        stamp = initial.get("identity")
        while read(path).get("token") == args.watch_token:
            if identity(args.pid, unknown=stamp) != stamp:
                def end(deadline):
                    credential = connection.resolve(args)
                    session.report(credential, harness=args.harness, session_id=args.session, event="end", deadline=deadline)
                bounded(end, DETACHED_SECONDS)
                finish(args.harness, args.session)
                state_path(args.harness, args.session, "adapter").unlink(missing_ok=True)
                break
            time.sleep(0.5)
    except Exception as exc:
        debug(exc)
    return 0
