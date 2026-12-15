"""Claude Code's user settings, and a folder's local ones for its task tools, leaving every foreign hook and setting intact."""
from __future__ import annotations

import contextlib
from dataclasses import replace
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import unicodedata

from . import MARKER, Report, connection as binding, mcp, sender_options, senders_of
from .watcher import read, state_path, write as write_state
from .. import STARTED, agents, credentials, portable, service, skill
from ..errors import CliError

EVENTS = ("SessionStart", "UserPromptSubmit", "Stop", "StopFailure", "PermissionRequest", "Notification",
          "PostToolUse", "PostToolUseFailure", "TaskCreated", "TaskCompleted", "SessionEnd")
# Claude Code writes its session's names again every 32 KiB of transcript and reads them from its last 64 KiB.
TITLE_TAIL = 64 * 1024
# Claude Code gives current models its task tools (TaskCreate/TaskUpdate, TodoWrite), whose step oo reports, only with this.
PLAN = "CLAUDE_CODE_ENABLE_TODO_TOOLS"
# Claude Code cancels a hook it waits on at its timeout and drops its output, mail oo acknowledged included. Python starts
# in 0.3 seconds, but took seconds at load 95: at 5, Claude Code cancelled a prompt hook. The hook's own work ends 30
# seconds after its process started (hooks.cli.MAIL_SECONDS), well before this; in the normal case it ends in about one.
TIMEOUT = 60
# Hooks that hand the prompt its mail, which only a hook Claude Code waits on can do. Every other hook only reports, so
# Claude Code runs it without waiting (async) and never cancels it: at load 24 a Stop's Python took over 5 seconds and
# Claude Code cancelled it, and its session said running for minutes after the turn ended.
CONTEXT = ("UserPromptSubmit",)


def settings() -> Path:
    return skill.tool_home(skill.TOOLS["claude"]) / "settings.json"


def folder_settings(directory: str) -> Path:
    """The settings Claude Code reads for sessions started in a folder, which it keeps out of git."""
    return Path(directory) / ".claude" / "settings.local.json"


def plan_folders() -> Path:
    return credentials.config_root() / "session-hooks" / "claude-code-plan.json"


@contextlib.contextmanager
def locked():
    """Claude Code's hooks on this computer, one at a time: two tasks created at once would each keep only its own."""
    path = credentials.config_root() / "session-hooks" / "claude-code.lock"
    # parents=True gives only the last folder the mode: oo's own must be private too, or its config can't be written.
    credentials.config_root().mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | portable.NOFOLLOW, 0o600)
    try:
        portable.lock(descriptor)
        yield
    finally:
        os.close(descriptor)


def config(path: Path | None = None) -> dict:
    path = path or settings()
    if path.is_symlink():
        raise CliError("hooks_unsafe", "Claude settings is a symlink; edit its hooks yourself.")
    try:
        value = json.loads(path.read_text()) if path.exists() else {}
    except ValueError:
        raise CliError("hooks_invalid_settings", "Claude Code settings are not valid JSON; nothing was changed.") from None
    if not isinstance(value, dict) or not isinstance(value.get("hooks", {}), dict) or not isinstance(value.get("env", {}), dict):
        raise CliError("hooks_invalid_settings", "Claude Code settings must contain hooks and env objects; nothing was changed.")
    return value


def ours(entry) -> bool:
    return mcp.ours(entry) or isinstance(entry, dict) and MARKER in entry.get("command", "")


def remove(data: dict) -> None:
    for event, groups in list(data.get("hooks", {}).items()):
        kept = []
        for group in groups:
            hooks = group.get("hooks", [])
            remaining = [entry for entry in hooks if not ours(entry)]
            if remaining == hooks:
                kept.append(group)
            elif remaining:
                kept.append({**group, "hooks": remaining})
        if kept:
            data["hooks"][event] = kept
        else:
            del data["hooks"][event]
    if not data.get("hooks"):
        data.pop("hooks", None)


def set_plan(data: dict, value: str | None) -> None:
    """Turn the task tools on ("1"), off ("0") or back to Claude Code's default (None) in one settings file."""
    env = data.setdefault("env", {})
    if value is None:
        env.pop(PLAN, None)
    else:
        env[PLAN] = value
    if not env:
        del data["env"]


def enabled(value) -> bool:
    return isinstance(value, str) and value.strip().lower() in {"1", "true", "yes", "on"}


def plan_status() -> dict:
    """Where the task tools are on: everywhere (Claude Code's user settings), and each folder oo set either way."""
    def value(path: Path):
        try:
            return config(path).get("env", {}).get(PLAN) if path.exists() else None
        except CliError:
            return None
    folders = [{"dir": folder, "on": enabled(setting)} for folder in read(plan_folders()).get("folders", [])
               if (setting := value(folder_settings(folder))) is not None]
    return {"everywhere": enabled(value(settings())), "folders": folders}


def plan_where(plan: dict) -> str:
    on = [folder["dir"] for folder in plan["folders"] if folder["on"]]
    off = [folder["dir"] for folder in plan["folders"] if not folder["on"]]
    if plan["everywhere"]:
        return "everywhere" + (f" except {', '.join(off)}" if off else "")
    return f"in {', '.join(on)}" if on else "off"


def notice() -> str | None:
    """What a session's person sees as it starts when the task tools are on for it."""
    if os.environ.get("OO_HOOKS") == "0" or not enabled(os.environ.get(PLAN)):
        return None
    return ("OpenOrange: Claude Code's task tools are on here, so oo reports this session's active task step to your "
            "Sunport. Turn them off with `oo hooks plan off --dir .` for this folder, or `oo hooks plan off` everywhere.")


def write(data: dict, path: Path | None = None) -> list[str]:
    path = path or settings()
    wanted = json.dumps(data, indent=2) + "\n"
    if path.exists() and path.read_text() == wanted:
        return []
    path.parent.mkdir(parents=True, exist_ok=True)
    credentials.atomic_write(path, data, own_directory=False)
    return [str(path)]


def line(value, limit: int = 200) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def name(value) -> str:
    """A name as the Sunport keeps it, NFKC without what draws nothing: else it refuses the whole report."""
    if not isinstance(value, str):
        return ""
    return line("".join(c for c in unicodedata.normalize("NFKC", value) if c.isspace() or not agents.hidden(c)), 120)


def title(payload: dict) -> str | None:
    """The session's name as Claude Code shows it: the one its person gave (/rename, --name), else the one it made."""
    given = name(payload.get("session_title"))
    path = payload.get("transcript_path")
    if given or not isinstance(path, str):
        return given or None
    names = {}
    try:
        with open(path, "rb") as file:
            file.seek(max(0, file.seek(0, os.SEEK_END) - TITLE_TAIL))
            tail = file.read().decode(errors="replace").splitlines()
    except OSError:
        return None
    for raw in tail:
        if '"custom-title"' in raw or '"ai-title"' in raw:
            try:
                entry = json.loads(raw)
            except ValueError:
                continue
            if isinstance(entry, dict) and entry.get("type") in ("custom-title", "ai-title"):
                names[entry["type"]] = entry.get("customTitle", entry.get("aiTitle"))
    return name(names.get("custom-title")) or name(names.get("ai-title")) or None


def version() -> str | None:
    if os.environ.get("CLAUDE_CODE_VERSION"):
        return os.environ["CLAUDE_CODE_VERSION"]
    try:
        result = subprocess.run(["claude", "--version"], capture_output=True, text=True, timeout=0.5)
        return result.stdout.split()[0] if result.returncode == 0 and result.stdout.strip() else None
    except (OSError, subprocess.TimeoutExpired):
        return None


class ClaudeCode:
    name, label = "claude-code", "Claude Code"

    def detect(self) -> bool:
        return settings().parent.is_dir() or shutil.which("claude") is not None

    def install(self, mode: str, connection: list[str] | None = None, *, mcp_server: str | None = None,
                plan: bool | None = None, senders=()) -> list[str]:
        """plan turns the task tools on or off everywhere; None, as a refresh, leaves them as they are."""
        admit = sender_options(senders)
        data = config()
        before = json.dumps(data, sort_keys=True)
        remove(data)
        if plan is not None and not mcp_server:
            set_plan(data, "1" if plan else None)
        for event in mcp.events(self.name) if mcp_server else EVENTS:
            # Reports detach; context hooks make a bounded round trip before the prompt proceeds.
            command = shlex.join([*service.oo_command(), *(connection or []), "session", "hook", event, "--harness", self.name, "--mode", mode,
                                  *(admit if event in CONTEXT else [])]) + f" # {MARKER}"
            waits = mode in {"inject", "wake"} and event in CONTEXT
            entry = mcp.handler(self.name, event, mcp_server) if mcp_server else {
                "type": "command", "command": command, **({"timeout": TIMEOUT} if waits else {"async": True})}
            group = {"hooks": [entry]}
            if event == "Notification":
                group["matcher"] = "permission_prompt|elicitation_dialog"
            if event == "SessionStart" and not mcp_server:
                # Tells the person, as a session starts, when its task steps go to the Sunport.
                warn = shlex.join([*service.oo_command(), *(connection or []), "session", "hook", "notice", "--harness", self.name])
                data.setdefault("hooks", {}).setdefault(event, []).append({"matcher": "startup|resume", "hooks": [
                    {"type": "command", "command": warn + f" # {MARKER}", "timeout": TIMEOUT}]})
            data.setdefault("hooks", {}).setdefault(event, []).append(group)
            if mode == "wake" and event in {"SessionStart", "Stop"}:
                from .delivery import CLAUDE_WAKE_SECONDS
                wake = shlex.join([*service.oo_command(), *(connection or []), "session", "hook", "wake", "--harness", self.name, "--mode", mode, *admit])
                data["hooks"][event].append({"hooks": [{"type": "command", "command": wake + f" # {MARKER}",
                    "asyncRewake": True, "timeout": CLAUDE_WAKE_SECONDS}]})
        return write(data) if json.dumps(data, sort_keys=True) != before else []

    def plan(self, on: bool, directory: str | None = None) -> list[str]:
        """Turn the task tools on or off everywhere, or for sessions started in one folder, which oo remembers."""
        if directory is None:
            data = config()
            before = json.dumps(data, sort_keys=True)
            set_plan(data, "1" if on else None)
            return write(data) if json.dumps(data, sort_keys=True) != before else []
        folder = Path(directory).resolve()
        if not folder.is_dir():
            raise CliError("invalid_arguments", "--dir names an existing folder.")
        path = folder_settings(str(folder))
        data = config(path)
        set_plan(data, "1" if on else "0")
        files = write(data, path)
        folders = read(plan_folders()).get("folders", [])
        if str(folder) not in folders:
            write_state(plan_folders(), {"folders": sorted([*folders, str(folder)])})
        return files

    def status(self) -> dict:
        found = [entry for groups in config().get("hooks", {}).values()
                 for group in groups for entry in group.get("hooks", []) if ours(entry)]
        mode = next((word for entry in found for word in ("wake", "inject") if f"--mode {word}" in entry.get("command", "")), "report")
        server = mcp.server(found)
        plan = plan_status()
        where = plan_where(plan)
        warning = None if where == "off" else (
            f"Claude Code's task tools are on {where} ({PLAN}=1): Claude Code plans its work with them there, and oo "
            "reports each session's active step to the Sunport. oo hooks plan off [--dir DIR] turns them off.")
        note = mcp.NOTE if server else (
            "Wake lasts up to 2147483.647 seconds (about 24.9 days) after SessionStart or the last Stop; "
            "after expiry the next prompt injects mail. bypassPermissions/dontAsk/auto never wake." if mode == "wake" else None)
        return {"installed": bool(found), "mcp_server": server, "mode": mode if found else None, "files": [str(settings())] if found else [],
                "connection": binding.from_command(shlex.split(found[0]["command"])) if found and not server else None,
                "senders": senders_of([word for entry in found if "command" in entry for word in shlex.split(entry["command"])]),
                "plan": {**plan, "where": where}, "note": " ".join(filter(None, (note, warning))) or None}

    def uninstall(self) -> list[str]:
        data = config()
        before = json.dumps(data, sort_keys=True)
        remove(data)
        if data.get("env", {}).get(PLAN) == "1":
            set_plan(data, None)
        files = write(data) if json.dumps(data, sort_keys=True) != before else []
        for folder in read(plan_folders()).get("folders", []):
            path = folder_settings(folder)
            try:
                local = config(path) if path.exists() else {}
            except CliError:
                continue
            if PLAN not in local.get("env", {}):
                continue
            set_plan(local, None)
            if local:
                files += write(local, path)
            else:
                path.unlink()
                files.append(str(path))
                with contextlib.suppress(OSError):
                    path.parent.rmdir()
        plan_folders().unlink(missing_ok=True)
        return files

    def parse(self, event: str, payload: dict) -> list[Report]:
        sid = payload.get("session_id")
        if not isinstance(sid, str) or not sid or payload.get("agent_id"):
            return []
        path = state_path(self.name, sid, "adapter")
        # Claude Code runs these hooks at once (async): one at a time reads and writes a session's state.
        with locked():
            state = read(path)
            before = json.dumps(state, sort_keys=True)
            reports = []
            if event == "PermissionRequest" or event == "Notification" and payload.get("notification_type") in {
                "permission_prompt", "elicitation_dialog"
            }:
                state["blocked"] = True
                reports.append(Report("blocked", sid))
            else:
                if state.pop("blocked", False) and event not in {"SessionEnd", "Stop", "StopFailure"}:
                    reports.append(Report("unblocked", sid))
                mapped = {"SessionStart": "start", "UserPromptSubmit": "turn-start", "Stop": "turn-end",
                          "StopFailure": "turn-end", "SessionEnd": "end"}.get(event)
                if mapped:
                    reports.append(Report(mapped, sid, status=("failed" if event == "StopFailure" else "done")
                                          if mapped == "turn-end" else None))
                if event == "PostToolUse":
                    tool, inp, out = payload.get("tool_name"), payload.get("tool_input", {}), payload.get("tool_response", {})
                    progress = None
                    if tool == "TodoWrite":
                        progress = next((line(item.get("activeForm") or item.get("content"))
                                         for item in inp.get("todos", []) if item.get("status") == "in_progress"), "")
                    elif tool in {"TaskCreate", "TaskUpdate"}:
                        tasks = state.setdefault("tasks", {})
                        task = out.get("task", {}) if isinstance(out, dict) else {}
                        task_id = str(task.get("id") or inp.get("taskId") or "")
                        if task_id:
                            current = tasks.setdefault(task_id, {})
                            for key in ("subject", "activeForm", "status"):
                                if key in inp or key in task:
                                    current[key] = task.get(key, inp.get(key))
                            progress = next((line(item.get("activeForm") or item.get("subject"))
                                             for item in tasks.values() if item.get("status") == "in_progress"), "")
                    if progress is not None:
                        reports.append(Report("progress", sid, progress=progress))
            # These come from what other hooks changed, and one that started later may have got here first: order them
            # past its reports, so the last change, which knows the others, is the one the Sunport keeps.
            changed = {index for index, value in enumerate(reports) if value.event in {"blocked", "unblocked", "progress"}}
            if changed:
                at = max(STARTED, state.get("seq", 0) + 1)
                reports = [replace(value, seq=at + index) if index in changed else value for index, value in enumerate(reports)]
                state["seq"] = at + len(reports)
            if event == "SessionEnd":
                path.unlink(missing_ok=True)
            elif json.dumps(state, sort_keys=True) != before:
                write_state(path, state)
        named = {"start", "turn-start", "turn-end"}
        session_title = title(payload) if any(value.event in named for value in reports) else None
        # A turn's start names the project too: it opens the session again when its start was lost or it ended early.
        return [replace(value, project_dir=payload.get("cwd") if value.event in {"start", "turn-start"} else None,
                        version=version() if value.event == "start" else None,
                        title=session_title if value.event in named else None)
                for value in reports]


ADAPTER = ClaudeCode()
