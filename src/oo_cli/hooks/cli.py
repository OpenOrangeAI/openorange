"""Install session-bound reporters; hook failures must never become harness failures."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import os
import signal
import subprocess
import sys
import time

from . import ADAPTER_MODULES, MODES, adapter, connection
from .. import STARTED, credentials, service, session
from ..errors import CliError


def available():
    for name in ADAPTER_MODULES:
        try:
            yield adapter(name)
        except ModuleNotFoundError as exc:
            if exc.name != f"oo_cli.hooks.{ADAPTER_MODULES[name]}":
                raise


def add_parser(groups) -> None:
    hooks = groups.add_parser("hooks", help="let your harness report sessions and progress, with your permission",
        description="Install session hooks in your agent tools. Report mode shows state and the current plan step to "
        "your connected agent and its person, never prompts, answers or paths. Other hooks stay untouched. "
        "Without --for, use every detected harness. OO_HOOKS=0 disables command reporting for one launch. "
        "oo update refreshes installed hooks; oo disconnect removes them. Restart the harness after installing. "
        "For Claude Code, install also turns on its task tools everywhere (CLAUDE_CODE_ENABLE_TODO_TOOLS=1), whose active "
        "step is what it reports, and each session says so as it starts; --no-plan or oo hooks plan off leaves them off.",
        epilog="examples:\n  oo hooks install\n  oo hooks install --for claude-code pi\n"
               "  oo hooks install --for codex --mode inject --from ext-claude-code-0a1b2c\n  oo hooks status --json\n"
               "  oo hooks plan off --dir ~/private-project\n  oo hooks uninstall")
    commands = hooks.add_subparsers(dest="hooks_command")
    for name in ("install", "uninstall"):
        command = commands.add_parser(name, help=("install or refresh reporters" if name == "install" else "remove only oo's reporters"))
        command.add_argument("--for", dest="harnesses", choices=ADAPTER_MODULES, nargs="+", action="extend",
                             help="harnesses to change (repeatable); otherwise every detected harness")
        if name == "install":
            command.add_argument("--mode", choices=MODES, default="report", help="report (default), inject inbox context, or wake an open session where supported")
            command.add_argument("--from", dest="senders", action="append", default=[], metavar="ID",
                                 help="with --mode inject or wake: also deliver this person's messages, or this agent's when "
                                      "no person is behind it (repeatable); otherwise only the agent's owner's")
            command.add_argument("--mcp-server", help="use this configured native MCP server instead of oo credentials (Claude Code/Codex, report only)")
            command.add_argument("--no-plan", action="store_true", help="leave Claude Code's task tools off (CLAUDE_CODE_ENABLE_TODO_TOOLS)")
            command.add_argument("--refresh", action="store_true", help=argparse.SUPPRESS)
    plan = commands.add_parser("plan", help="turn Claude Code's task tools on or off, everywhere or in one folder",
        description="Claude Code gives current models its task tools, whose active step the hooks report, only with "
        "CLAUDE_CODE_ENABLE_TODO_TOOLS=1. Without --dir this sets it in Claude Code's user settings, for every folder; "
        "with --dir, in that folder's .claude/settings.local.json, which wins there. oo hooks status says where they are on.")
    plan.add_argument("state", choices=("on", "off"), help="on, or off")
    plan.add_argument("--dir", dest="directory", help="only for Claude Code sessions started in this folder")
    status = commands.add_parser("status", help="show detected harnesses and installed reporters")
    status.add_argument("--json", action="store_true", help="print machine-readable status")


def change(command: str, names=None, mode="report", *, refresh=False, connection_options=None, mcp_server=None,
           plan: bool | None = None, senders=()) -> list[dict]:
    if mcp_server is not None and (not mcp_server.strip() or not names or
            any(name not in {"claude-code", "codex"} for name in names) or mode != "report"):
        raise CliError("hooks_mcp_unsupported", "--mcp-server requires --for claude-code and/or codex in report mode.")
    if senders and mode == "report":
        raise CliError("hooks_from_needs_delivery", "--from goes with --mode inject or wake: report hooks deliver no messages.")
    results = []
    for item in available():
        if names and item.name not in names:
            continue
        try:
            current = item.status()
            # Folders oo turned Claude Code's task tools on or off in are oo's to remove, with or without hooks.
            present = current["installed"] or command == "uninstall" and bool(current.get("plan", {}).get("folders"))
            if not names and not (present if refresh or command == "uninstall" else item.detect()):
                continue
            server = current.get("mcp_server") if refresh else mcp_server
            options = {"mcp_server": server} if server is not None else {}
            approved = None
            if command == "install" and server is None:
                # oo keeps the approved connection for every harness where it is an agent's (connection.of_agent), and
                # Claude Code's and Pi's commands name it too. A refresh keeps it; one installed before, or with only
                # the person's login here, has none, and gets the current Sunport's one connected agent, read from the
                # config alone, so a pinned shell or an oo serve worker running the update doesn't choose.
                approved = connection_options if not refresh else (
                    current.get("connection") or connection.stored(item.name)
                    or (["--sunport", agent, "--hook-bound"] if (agent := credentials.current_agent()) else None))
                if "connection" in current:
                    if not approved:
                        raise CliError("hooks_connection_required", "Reinstall hooks with the agent's --sunport profile or --token-file to approve their destination.")
                    options["connection"] = approved
            if command == "install" and not refresh and server is None and plan is not None and item.name == "claude-code":
                options["plan"] = plan
            if command == "install" and server is None and "senders" in current:
                # Only the owner's messages reach a session unless its person named more; a refresh keeps who they named.
                options["senders"] = current["senders"] if refresh else list(dict.fromkeys(senders))
            files = item.install(current.get("mode") or mode, **options) if refresh else (
                item.install(mode, **options) if command == "install" else item.uninstall())
            if approved and connection.of_agent(approved):
                connection.store(item.name, approved)
            elif not refresh or server is not None:
                connection.forget(item.name)
            results.append({"harness": item.name, **shown(item), "changed": files})
        except CliError as exc:
            results.append({"harness": item.name, "error": exc.result["error"]["code"], "message": str(exc)})
        except (OSError, ValueError):
            results.append({"harness": item.name, "error": "hooks_write_failed",
                            "message": "Configuration was not changed. Check its JSON, owner and permissions."})
    return results


def shown(item) -> dict:
    """The harness's status, naming the connection oo keeps for it where the harness's own files name none."""
    status = item.status()
    if status["installed"] and not status.get("connection") and (kept := connection.stored(item.name)):
        status["connection"] = kept
    return status


def refresh() -> list[dict]:
    return change("install", refresh=True)


def offer(credential, token_file: str | None = None) -> list[dict] | None:
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        return None
    found = [item.name for item in available() if item.detect() and not item.status()["installed"]]
    if not found:
        return None
    print(f"Let these tools report session state and plan progress to {credential.origin} "
          f"as {credential.profile or token_file}? "
          + ", ".join(found) + (" (Claude Code also gets its task tools everywhere; oo hooks plan off turns them off)"
                                if "claude-code" in found else "") + " [y/N] ", end="", file=sys.stderr, flush=True)
    if sys.stdin.readline().strip().lower() not in {"y", "yes"}:
        return None
    return change("install", found, connection_options=connection.pinned(credential, token_file), plan=True)


def run(args) -> int:
    if args.hooks_command == "status":
        results = [{"harness": item.name, "detected": item.detect(), **shown(item)} for item in available()]
        if args.json:
            print(json.dumps({"hooks": results}))
        else:
            for result in results:
                print(f"{result['harness']}: " + (f"installed ({result['mode']})" if result["installed"] else "not installed")
                      + (f"; connection: {' '.join(result['connection'])}" if result.get("connection") else "")
                      + (f"; also delivers from: {', '.join(result['senders'])}" if result.get("senders") else "")
                      + (f"; task tools: {result['plan']['where']}" if result.get("plan") else "")
                      + (f"; {result['note']}" if result.get("note") else ""))
        return 0
    if args.hooks_command == "plan":
        from .claude_code import ADAPTER as claude
        try:
            files = claude.plan(args.state == "on", args.directory)
        except (OSError, ValueError):
            raise CliError("hooks_write_failed", "Configuration was not changed. Check its JSON, owner and permissions.") from None
        print(json.dumps({"hooks": [{"harness": claude.name, **claude.status(), "changed": files}]}))
        return 0
    refresh = getattr(args, "refresh", False)
    reference = connection.selected(args) if args.hooks_command == "install" and not refresh and not getattr(args, "mcp_server", None) else None
    results = change(args.hooks_command, args.harnesses, getattr(args, "mode", "report"),
                     refresh=refresh, connection_options=reference, mcp_server=getattr(args, "mcp_server", None),
                     plan=not args.no_plan if args.hooks_command == "install" and not refresh else None,
                     senders=getattr(args, "senders", None) or ())
    print(json.dumps({"hooks": results}))
    return 1 if any("error" in result for result in results) else 0


def debug(exc: BaseException) -> None:
    if os.environ.get("OO_HOOKS_DEBUG") == "1":
        # Exception messages can contain credentials or a harness's input.
        print(f"oo session hook: {type(exc).__name__} (report skipped)", file=sys.stderr)


def detached(argv: list[str], payload: dict | None = None) -> None:
    child = subprocess.Popen([*service.oo_command(), *argv], stdin=subprocess.PIPE if payload is not None else subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=None if os.environ.get("OO_HOOKS_DEBUG") == "1" else subprocess.DEVNULL,
                             start_new_session=True)
    if payload is not None:
        child.stdin.write(json.dumps(payload).encode())
        child.stdin.close()


def fields(value, seq: int, index: int) -> dict:
    """The index-th report of a hook whose order is seq, as oo_cli.session.report takes it: as far past seq as its adapter
    placed it past this process's start (Report.seq, by oo_cli.STARTED), which is seq unless the hook was given one."""
    return {**asdict(value), "seq": seq + value.seq - STARTED if value.seq else seq + index}


def connection_options(args) -> list[str]:
    options = [word for key, value in (("--sunport", getattr(args, "sunport", None)),
                                      ("--token-file", getattr(args, "token_file", None))) if value for word in (key, value)]
    return [*options, *(["--hook-bound"] if getattr(args, "hook_bound", False) else [])]


# The Sunport has taken up to 1.8 seconds to answer a report, and a request gets whole seconds only: in a 1.8-second
# budget it had 1 and such reports were lost. Nothing waits on a detached report or a watcher's end; Claude Code waits its
# hooks' longer timeout, so its start and turn start, which report before the prompt goes on, get 2 for their request.
DETACHED_SECONDS = 10
CLAUDE_SECONDS = 3
# Claude Code and Codex wait 60 seconds on a hook that hands the prompt its mail (claude_code.TIMEOUT, codex.PROMPT_TIMEOUT)
# and drop its output after that, mail oo acknowledged included. Such a hook's work ends this long after its process
# started (oo_cli.STARTED), however slowly Python started, so starting Python before that and exiting have the other 30.
MAIL_SECONDS = 30


def bounded(action, seconds: float = 1.8) -> int:
    if os.environ.get("OO_HOOKS") == "0" or seconds <= 0:
        return 0
    def expired(_signum, _frame):
        raise TimeoutError()
    previous = signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        action(time.monotonic() + seconds)
    except Exception as exc:
        debug(exc)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
    return 0


def stream(args) -> int:
    """Pi writes a small ordered event stream, so process startup cannot reorder its reports."""
    if os.environ.get("OO_HOOKS") == "0":
        return 0
    from . import watcher
    for raw in sys.stdin.buffer:
        payload, event, sent = {}, None, False
        def send(deadline):
            nonlocal payload, event, sent
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                payload = {}
                return
            event = payload.pop("event")
            seq = payload.pop("seq")
            reports = adapter(args.harness).parse(event, payload)
            for value in reports:
                if value.event == "start":
                    watcher.start(args, value.session_id, payload["pid"])
                elif value.event == "end":
                    watcher.finish(args.harness, value.session_id)
            credential = connection.resolve(args)
            for index, value in enumerate(reports):
                session.report(credential, **fields(value, seq, index), harness=args.harness, deadline=deadline,
                               mode=args.mode)
            sent = True
        bounded(send)
        if args.mode in {"inject", "wake"}:
            print(json.dumps({"event": event, "session_id": payload.get("session_id"), "ok": sent}), flush=True)
    return 0


def hook(args) -> int:
    if args.hook_stream:
        return stream(args)
    if args.hook_event == "wake" and args.harness == "claude-code":
        from .delivery import wake_hook
        return wake_hook(args)
    if args.hook_event == "notice" and args.harness == "claude-code":
        from .claude_code import notice
        text = notice()
        if text:
            print(json.dumps({"systemMessage": text}))
        return 0
    def dispatch(deadline):
        seq = args.seq or STARTED
        payload = json.loads(sys.stdin.buffer.read(1024 * 1024 + 1))
        if not isinstance(payload, dict):
            return
        if args.hook_worker:
            credential = connection.resolve(args)
            for index, value in enumerate(payload["reports"]):
                session.report(credential, **{"seq": seq + index, **value}, harness=args.harness, deadline=deadline,
                               mode=args.mode)
            return
        from . import watcher
        if args.harness == "claude-code":
            sid = payload.get("session_id")
            if isinstance(sid, str) and sid and not payload.get("agent_id") and payload.get("permission_mode") in {
                "bypassPermissions", "dontAsk", "auto"
            }:
                watcher.state_path(args.harness, sid, "delivery").unlink(missing_ok=True)
        reports = adapter(args.harness).parse(args.hook_event, payload)
        if not reports:
            return
        for value in reports:
            if value.event == "start":
                pid = payload.get("pid")
                if not isinstance(pid, int):
                    pid = watcher.harness_pid(args.harness)
                if isinstance(pid, int) and pid > 1:
                    watcher.start(args, value.session_id, pid)
            elif value.event == "end":
                watcher.finish(args.harness, value.session_id)
        mode = args.mode or "report"
        # Mail goes with a turn's prompt. Claude Code holds SessionStart context until the first prompt, so a session
        # closed before one would acknowledge mail its model never saw, and no other session would get it.
        inject = mode in {"inject", "wake"} and args.hook_event == "UserPromptSubmit"
        if inject or args.hook_sync:
            credential = connection.resolve(args)
            for index, value in enumerate(reports):
                session.report(credential, **fields(value, seq, index), harness=args.harness, deadline=deadline, mode=mode)
            if inject:
                from .delivery import claim, handoff, replying
                result = claim(credential, args.harness, reports[0].session_id, 0, args.senders, deadline=deadline)
                handoff(credential, args.harness, reports[0].session_id, result, hook_event=args.hook_event, deadline=deadline,
                        command=replying(args))
        else:
            detached([*connection_options(args), "session", "hook", args.hook_event, "--harness", args.harness,
                      "--mode", mode, "--seq", str(seq), "--hook-worker"],
                     {"reports": [fields(value, seq, index) for index, value in enumerate(reports)]})
    # Codex waits on its prompt hook in inject mode, which claims mail before the prompt goes on, as Claude Code waits on its.
    prompt = args.harness == "codex" and args.hook_event == "UserPromptSubmit" and args.mode in {"inject", "wake"}
    seconds = DETACHED_SECONDS if args.hook_worker else CLAUDE_SECONDS if args.harness == "claude-code" or prompt else 1.8
    if not args.hook_worker and args.mode in {"inject", "wake"} and args.hook_event in {"SessionStart", "UserPromptSubmit"}:
        seconds = min(seconds, MAIL_SECONDS - (time.time_ns() // 1000 - STARTED) / 1_000_000)
    return bounded(dispatch, seconds)
