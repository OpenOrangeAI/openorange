"""Codex 0.163 command hooks. Trust belongs to the person, never to this installer."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import shlex
import shutil
import tomllib

from .. import service, skill
from ..distribution import write_artifact
from ..errors import CliError
from . import MARKER, Report, mcp, sender_options, senders_of

EVENTS = {"SessionStart": "start", "UserPromptSubmit": "turn-start", "PermissionRequest": "blocked",
          "PostToolUse": "progress", "Stop": "turn-end", "Interrupt": "turn-end", "SessionEnd": "end"}
# Codex cancels a hook at its timeout and drops what it printed, mail oo acknowledged included. In inject mode the prompt's
# hook claims mail before the prompt goes on: at 5 seconds and load 95 Codex dropped one whose mail oo had acknowledged at
# 4. Its own work ends 30 seconds after its process started (hooks.cli.MAIL_SECONDS), well before this.
PROMPT_TIMEOUT = 60
# Every other hook only reports, so Codex runs it without waiting (async). At 2 seconds it killed them on a busy computer
# before Python had even started (2.3 to 3.3 seconds there) and their reports were lost. 30 still ends one that hangs: a
# session runs 8 at a time. Codex caps SessionEnd and Interrupt at 3 seconds and runs SessionEnd only synchronously.
REPORT_TIMEOUT = 30
END_TIMEOUT = 3
# Codex writes a thread's name here when it names it (about 10 seconds after its first prompt) and on /rename, newest
# last: one short line each, so the last 64 KiB hold many sessions' names.
NAMES_TAIL = 64 * 1024


def home() -> Path:
    return skill.tool_home(skill.TOOLS["codex"])


def version(payload: dict) -> str | None:
    """The CLI version from the first line of the session's rollout (session_meta), once Codex wrote it: not always by
    a new session's SessionStart, so each turn reads it too."""
    path = payload.get("transcript_path")
    if not isinstance(path, str):
        return None
    try:
        with open(path, "rb") as file:
            meta = json.loads(file.readline(1024 * 1024))
    except (OSError, ValueError):
        return None
    value = meta.get("payload", {}).get("cli_version") if isinstance(meta, dict) and meta.get("type") == "session_meta" else None
    return value[:100] if isinstance(value, str) and value else None


def title(session: str) -> str | None:
    """The thread's name as Codex shows it: the newest one session_index.jsonl keeps for it, if Codex named it yet."""
    try:
        with open(home() / "session_index.jsonl", "rb") as file:
            file.seek(max(0, file.seek(0, 2) - NAMES_TAIL))
            lines = file.read().decode(errors="replace").splitlines()
    except OSError:
        return None
    for raw in reversed(lines):
        if session not in raw:
            continue
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("id") == session:
            from .claude_code import name
            return name(entry.get("thread_name")) or None
    return None


def read_hooks() -> dict:
    path = home() / "hooks.json"
    if path.is_symlink():
        raise CliError("hooks_path_unsafe", f"Refusing the linked hook file {path}.")
    if not path.exists():
        return {"hooks": {}}
    try:
        data = json.loads(path.read_text())
    except ValueError:
        raise CliError("hooks_config_invalid", "Codex hooks.json is not JSON; nothing was changed.") from None
    if not isinstance(data, dict) or not isinstance(data.get("hooks", {}), dict):
        raise CliError("hooks_config_invalid", "Codex hooks.json must hold a hooks object; nothing was changed.")
    data.setdefault("hooks", {})
    return data


def ours(handler: dict) -> bool:
    if mcp.ours(handler):
        return True
    command = handler.get("command") if isinstance(handler, dict) else None
    marker = f" # {MARKER}"
    if not isinstance(command, str) or not command.endswith(marker):
        return False
    try:
        argv = shlex.split(command[:-len(marker)])
    except ValueError:
        return False
    while argv and argv[-1].startswith("--from="):
        argv = argv[:-1]
    if len(argv) >= 2 and argv[-2] == "--mode" and argv[-1] in {"report", "inject", "wake"}:
        argv = argv[:-2]
    # Executable, Python/archive, or Python/module launchers; the old bare oo form remains owned.
    return (len(argv) in {6, 7, 8} and argv[-5:-3] == ["session", "hook"] and argv[-3] in EVENTS
            and argv[-2:] == ["--harness", "codex"]
            and (len(argv) < 8 or argv[1:3] == ["-m", "oo_cli"]))


def write(path: Path, content: bytes) -> list[str]:
    if path.is_symlink():
        raise CliError("hooks_path_unsafe", f"Refusing to replace the linked hook file {path}.")
    if path.exists() and path.read_bytes() == content:
        return []
    path.parent.mkdir(parents=True, exist_ok=True)
    write_artifact(path, content, 0o644)
    return [str(path)]


def remove_owned(groups: list[dict]) -> bool:
    # Native trust keys include both indices. Preserve foreign slots, as the command adapter does.
    changed, emptied = False, []
    for i, group in enumerate(groups):
        handlers = group.get("hooks", [])
        owned = [j for j, handler in enumerate(handlers) if ours(handler)]
        if not owned:
            continue
        if any(not ours(handler) for handler in handlers[owned[0]:]):
            raise CliError("hooks_shared_group", "Codex has an oo hook before a foreign hook in a shared group. "
                           "Nothing was changed; remove oo's entry manually and review that group's trust in Codex.")
        group["hooks"] = handlers[:owned[0]]
        if not group["hooks"]:
            emptied.append(i)
        changed = True
    while groups and len(groups) - 1 in emptied:
        groups.pop()
    return changed


class Codex:
    name, label = "codex", "Codex"

    def detect(self) -> bool:
        return home().is_dir() or shutil.which("codex") is not None

    def install(self, mode: str, *, mcp_server: str | None = None, senders=()) -> list[str]:
        if mode == "wake":
            mode = "inject"
        admit = sender_options(senders) if mode == "inject" else []
        data = read_hooks()
        selected = mcp.events(self.name) if mcp_server else EVENTS
        for event in EVENTS:
            if event not in selected and event in data["hooks"]:
                remove_owned(data["hooks"][event])
        for event in selected:
            groups = data["hooks"].setdefault(event, [])
            command = shlex.join([*service.oo_command(), "session", "hook", event, "--harness", "codex"]
                                 + (["--mode", mode] if mode != "report" else [])
                                 # Only the prompt's hook claims mail, so a change of senders asks to trust it alone again.
                                 + (admit if event == "UserPromptSubmit" else [])) + f" # {MARKER}"
            prompt = mode == "inject" and event == "UserPromptSubmit"
            timeout = PROMPT_TIMEOUT if prompt else END_TIMEOUT if event in {"SessionEnd", "Interrupt"} else REPORT_TIMEOUT
            entry = mcp.handler(self.name, event, mcp_server) if mcp_server else {
                "type": "command", "command": command, "timeout": timeout,
                **({} if prompt or event == "SessionEnd" else {"async": True})}
            found = False
            for group in groups:
                for handler in group.get("hooks", []):
                    if ours(handler):
                        handler.clear()
                        handler.update(entry)
                        found = True
            if not found:
                groups.append({"hooks": [entry]})
        return write(home() / "hooks.json", (json.dumps(data, indent=2) + "\n").encode())

    def status(self) -> dict:
        data = read_hooks()
        found = [(event, i, j, group, handler) for event, groups in data["hooks"].items()
                 for i, group in enumerate(groups) for j, handler in enumerate(group.get("hooks", [])) if ours(handler)]
        config_file = home() / "config.toml"
        config = tomllib.loads(config_file.read_text()) if config_file.exists() else {}
        states = config.get("hooks", {}).get("state", {})
        trust = []
        for event, i, j, group, handler in found:
            label = re.sub(r"(?<!^)(?=[A-Z])", "_", event).lower()
            key = f"{home().resolve() / 'hooks.json'}:{label}:{i}:{j}"
            identity = {"event_name": label, "hooks": [
                {key: handler[key] for key in ("type", "server", "tool", "input", "timeout")} if mcp.ours(handler) else
                {"type": "command", "command": handler["command"], "timeout": handler.get("timeout", 600),
                 "async": handler.get("async", False)}]}
            if group.get("matcher") is not None:
                identity["matcher"] = group["matcher"]
            for field in ("statusMessage", "commandWindows", "additionalContextLimit"):
                if handler.get(field) is not None:
                    identity["hooks"][0][field] = handler[field]
            digest = "sha256:" + hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":"),
                                                        ensure_ascii=False).encode()).hexdigest()
            state = states.get(key, {})
            trust.append(state.get("trusted_hash") == digest and state.get("enabled") is not False)
        server = mcp.server([item[4] for item in found])
        installed = set(mcp.events(self.name) if server else EVENTS).issubset({item[0] for item in found})
        note = ("Codex runs only hooks you reviewed and trusted. Open /hooks in Codex to review and trust oo's hooks. "
                + ("All oo hooks have matching trust in this home's config.toml." if trust and all(trust)
                   else "Some oo hooks are pending trust, changed, or disabled."))
        if config.get("features", {}).get("hooks") is False:
            note += " Hooks are disabled: enable features.hooks in Codex first."
        mode = "inject" if any("--mode inject" in item[4].get("command", "") for item in found) else "report"
        note += " Codex has no idle wake: a wake request installs inject, delivered at the next prompt only."
        if server:
            note += " " + mcp.NOTE
        senders = senders_of([word for item in found if isinstance(item[4].get("command"), str)
                              for word in shlex.split(item[4]["command"])])
        return {"installed": installed, "mode": mode if found else None, "mcp_server": server, "senders": senders,
                "files": [str(home() / "hooks.json")] if found else [], "note": note}

    def uninstall(self) -> list[str]:
        data, changed = read_hooks(), False
        for event, groups in list(data["hooks"].items()):
            changed = remove_owned(groups) or changed
            if not groups:
                del data["hooks"][event]
        return write(home() / "hooks.json", (json.dumps(data, indent=2) + "\n").encode()) if changed else []

    def parse(self, event: str, payload: dict) -> list[Report]:
        session = payload.get("session_id")
        if event not in EVENTS or not isinstance(session, str) or not session:
            return []
        extra = {"project_dir": payload.get("cwd") if isinstance(payload.get("cwd"), str) else None}
        if event == "PostToolUse":
            if payload.get("tool_name") != "update_plan":
                return [Report("unblocked", session, **extra)]
            plan = payload.get("tool_input", {})
            if not isinstance(plan, dict) or not isinstance(plan.get("plan"), list):
                return []
            step = next((s.get("step", "") for s in plan["plan"] if isinstance(s, dict)
                         and s.get("status") == "in_progress"), "")
            extra["progress"] = " ".join(step.split())[:200] if isinstance(step, str) else ""
            return [Report("unblocked", session), Report("progress", session, **extra)]
        if event == "Interrupt":
            extra["status"] = "stopped"
        if event in {"SessionStart", "UserPromptSubmit", "Stop"}:
            # As Claude Code's adapter does: its version and its name with its start and each turn's.
            extra["title"] = title(session)
            extra["version"] = version(payload)
        return [Report(EVENTS[event], session, **extra)]


ADAPTER = Codex()
