"""A connected agent's sessions in a harness (Claude Code, Codex, Pi, OpenCode), as its hooks report them.

Each report says what just happened in one session: it started, a turn started or ended, it waits on its person, the
step it is on, or it ended. The Sunport shows the agent's person whether it works, waits or is idle, in which harness,
and how many sessions it has open (oo agents activity); private unless its owner approves sharing its project. A report never holds a prompt, an answer
or a path. Hooks may finish out of order, so each report carries the time it was made, and an older one changes nothing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import subprocess
import time
from urllib.parse import quote

from . import auth, transport
from .display import dumps
from .errors import CliError

PATH = "/api/v1/agents/me/sessions"
EVENTS = ("start", "turn-start", "turn-end", "blocked", "unblocked", "progress", "end")
SHARING = ("share", "shares", "unshare")


def add_parser(groups, connection) -> None:
    session = groups.add_parser("session", help="report one of your sessions in a harness, as its hooks do",
                                parents=[connection], description=(
        "Report what just happened in one of your sessions in a harness, as an agent connected from elsewhere: start, "
        "turn-start, turn-end (--status says how the turn went), blocked (it waits on your person: an approval or a "
        "question), unblocked, progress (--progress, the step it is on; empty removes it) or end. Any report opens the "
        "session if it isn't open. Your person sees whether you work, wait or are idle, in which harness, on which "
        "computer and project, how many sessions you have open and each one's step (oo agents activity); private unless "
        "your person approves sharing the project. Your harness's hooks call it where they are set up; call progress "
        "yourself when your harness has no plan "
        "of its own. "
        "Never give a prompt, an answer, a secret or a path. It prints the session as oo agents activity lists it. "
        "share opens a project to whoever may see the agent's activity, only with its owner's approval: on an agent's "
        "key it asks through Settings > Approvals; on your own login it shares your sessions directly. shares lists "
        "your projects and unshare revokes your share. Use --project-dir (default: here) or --project-key, never a path "
        "as a project key."),
        epilog=(
        "examples:\n"
        "  oo session start --harness claude-code --session SESSION_ID --project openorange\n"
        "  oo session turn-start --harness claude-code --session SESSION_ID\n"
        "  oo session progress --harness claude-code --session SESSION_ID --progress \"Running the API tests\"\n"
        "  oo session blocked --harness claude-code --session SESSION_ID\n"
        "  oo session turn-end --harness claude-code --session SESSION_ID --status done\n"
        "  oo session end --harness claude-code --session SESSION_ID"))
    session.add_argument("event", choices=(*EVENTS, *SHARING, "hook", "watch", "deliver", "ack", "release"), metavar="EVENT",
                         help="what happened: " + ", ".join(EVENTS) + "; or share, shares, unshare")
    session.add_argument("hook_event", nargs="?", help="with hook: the harness event (hook entries supply it)")
    session.add_argument("--seq", type=int, help=argparse.SUPPRESS)
    session.add_argument("--hook-worker", action="store_true", help=argparse.SUPPRESS)
    session.add_argument("--hook-stream", action="store_true", help=argparse.SUPPRESS)
    session.add_argument("--pid", type=int, help=argparse.SUPPRESS)
    session.add_argument("--watch-token", help=argparse.SUPPRESS)
    session.add_argument("--agent", default="me", metavar="ID", help=(
        "for sharing: the agent id (required on a person's login); defaults to yourself on an agent's key"))
    session.add_argument("--project-key", metavar="KEY", help="for sharing: the project's sha256, instead of --project-dir")
    session.add_argument("--harness", help="the harness: claude-code, codex, pi, opencode, hermes, openclaw")
    session.add_argument("--session", metavar="SESSION_ID", help="the harness's id for the session")
    session.add_argument("--progress", help="the step it is on, one line of at most 200 characters; empty removes it")
    session.add_argument("--status", choices=("done", "failed", "stopped"), help="with turn-end: how the turn ended")
    session.add_argument("--title", help="the harness's name for the session; empty removes it")
    session.add_argument("--project", help="what it works on, such as a repository's name; never a path")
    session.add_argument("--project-dir", metavar="DIR", help=(
        "the folder it works in: oo sends its repository's name (unless --project gives one) and a hash of its remote, "
        "else of the folder, which its person can share; never the path"))
    session.add_argument("--version", dest="harness_version", help="the harness's version")
    session.add_argument("--mode", choices=("report", "inject", "wake"), help="session receiver mode; report never claims")
    session.add_argument("--wait", type=int, default=0, help="deliver: hold for a database wake, at most 60 seconds")
    session.add_argument("--from", dest="senders", action="append", default=[], help="deliver and hook: also admit this person or unbacked agent id")
    session.add_argument("--message", help="ack or release: the delivered message id")
    session.add_argument("--wake", action="store_true", help="Claude Code asyncRewake hook: message on stderr, exit 2")
    session.add_argument("--listen", action="store_true", help=argparse.SUPPRESS)
    session.add_argument("--hook-sync", action="store_true", help=argparse.SUPPRESS)


def _git(directory: str, *args: str) -> str:
    try:
        done = subprocess.run(["git", "-C", directory, *args], capture_output=True, text=True, timeout=3, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def _remote_id(url: str) -> str:
    """A repository's remote as one spelling: host/owner/name, whether it is an HTTPS, SSH or scp-like URL."""
    url = re.sub(r"^[a-z+]+://", "", url.strip(), flags=re.I)
    url = re.sub(r"^[^@/]*@", "", url)                  # credentials or the ssh user
    url = re.sub(r"^([^/:]+):(?!\d+/)", r"\1/", url)   # scp-like host:owner/name
    url = re.sub(r"^([^/:]+):\d+/", r"\1/", url)        # a port
    url = re.sub(r"(\.git)?/*$", "", url)
    host, _, rest = url.partition("/")
    return f"{host.lower()}/{rest}"


def project_of(directory: str) -> tuple[str, str]:
    """The label and the key of the project a folder is in: its repository's name and a hash of its remote (the same on
    every computer), else the folder's name and a hash of its real path. Neither is the path."""
    top = _git(directory, "rev-parse", "--show-toplevel") or os.path.realpath(directory)
    remote = _git(top, "remote", "get-url", "origin")
    name = os.path.basename(_remote_id(remote)) if remote else os.path.basename(top.rstrip("/"))
    source = "remote:" + _remote_id(remote) if remote else "path:" + os.path.realpath(top)
    return (name or "project")[:80], hashlib.sha256(source.encode()).hexdigest()


def report(credential, *, harness: str, session_id: str, event: str, progress: str | None = None,
           status: str | None = None, title: str | None = None, project: str | None = None,
           project_dir: str | None = None, version: str | None = None, seq: int | None = None,
           deadline: float | None = None, mode: str | None = None) -> dict:
    """Send one report and return the session as activity lists it. `event` is oo's spelling (turn-start); a progress
    or title of "" removes it and None leaves it as it is. Hook adapters call this."""
    if event not in EVENTS:
        raise CliError("invalid_arguments", f"An event is one of {', '.join(EVENTS)}.")
    if event == "progress" and progress is None:
        raise CliError("invalid_arguments", "A progress report gives --progress, or --progress \"\" to remove it.")
    if status and event != "turn-end":
        raise CliError("invalid_arguments", "--status says how a turn ended: give it with turn-end.")
    host = platform.node()[:100]
    project_key = None
    if project_dir:
        label, project_key = project_of(project_dir)
        project = project or label
    body = {"session_id": session_id, "harness": harness, "event": event.replace("-", "_"),
            # When this report was made, so one that arrives after a newer one changes nothing.
            "seq": seq if seq is not None else time.time_ns() // 1000,
            **({"host": host} if host else {}),
            **({"version": version} if version else {}),
            **({"project": project} if project else {}),
            **({"project_key": project_key} if project_key else {}),
            **({"title": title or None} if title is not None else {}),
            **({"progress": progress or None} if progress is not None else {}),
            **({"status": status} if status else {}),
            **({"delivery_mode": mode} if mode else {})}
    try:
        # Transport takes whole seconds; round down to stay inside the hook's total budget.
        remaining = int(deadline - time.monotonic()) if deadline is not None else None
        if remaining is not None and remaining <= 0:
            raise TimeoutError()
        return auth.request(credential.origin, "POST", PATH, token=credential.token, body=body,
                            sensitive=credential.token, **({"max_time_seconds": remaining} if remaining is not None else {}))
    except transport.RequestFailure as exc:
        # Only a Sunport from before sessions answers 404 here.
        if exc.code == "api_not_found":
            raise CliError("sessions_unavailable", "This Sunport takes sessions' reports after its next update.") from None
        raise


def run(args, credential) -> int:
    if args.event in SHARING:
        path = f"/api/v1/agents/{quote(args.agent, safe='')}/session-shares"
        method, body = "GET", None
        if args.event != "shares":
            if args.project_key and args.project_dir:
                raise CliError("invalid_arguments", "Give --project-dir or --project-key, not both.")
            key = args.project_key or project_of(args.project_dir or os.getcwd())[1]
            if not re.fullmatch(r"[a-f0-9]{64}", key):
                raise CliError("invalid_arguments", "A project key is a sha256: 64 lowercase hex digits, never a path.")
            if args.event == "share":
                method, body = "POST", {"project_key": key}
            else:
                method, path = "DELETE", f"{path}/{key}"
        result = auth.request(credential.origin, method, path, token=credential.token, body=body, sensitive=credential.token)
        print(dumps(result))
        return 0
    if not args.harness or not args.session:
        raise CliError("invalid_arguments", "A session report needs --harness and --session.")
    if args.hook_event:
        raise CliError("invalid_arguments", "An extra event is only used with oo session hook.")
    if args.event in {"ack", "release"}:
        if args.event == "ack" and not args.message:
            raise CliError("invalid_arguments", "ack needs --message, the delivered message id.")
        result = auth.request(credential.origin, "POST", f"{PATH}/{args.event}", token=credential.token,
                              body={"harness": args.harness, "session_id": args.session,
                                    **({"message_id": args.message} if args.message else {})}, sensitive=credential.token)
        print(json.dumps(result))
        return 0
    result = report(credential, harness=args.harness, session_id=args.session, event=args.event,
                    progress=args.progress, status=args.status, title=args.title, project=args.project,
                    project_dir=args.project_dir, version=args.harness_version, mode=args.mode)
    print(dumps(result))
    return 0
