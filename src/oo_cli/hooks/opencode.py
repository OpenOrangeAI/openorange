"""OpenCode's global JavaScript plugin (XDG_CONFIG_HOME/opencode/plugins)."""

from importlib.resources import files
import json
import re
import os
from pathlib import Path
import shutil

from .. import service
from ..distribution import write_artifact
from ..errors import CliError
from . import MARKER, Report


def home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "opencode"


def plugin() -> Path:
    return home() / "plugins" / f"{MARKER}.js"


class OpenCode:
    name, label = "opencode", "OpenCode"

    def detect(self) -> bool:
        return home().is_dir() or shutil.which("opencode") is not None

    def install(self, mode: str, *, senders=()) -> list[str]:
        path = plugin()
        if path.is_symlink() or path.exists() and MARKER not in path.read_text():
            raise CliError("hooks_file_exists", f"{path} is not oo's plugin; it was left alone.")
        source = files(__package__).joinpath("assets/opencode/plugin.js").read_text()
        content = source.replace("__OO_MODE__", json.dumps(mode)).replace("__OO_COMMAND__", json.dumps(service.oo_command())).replace(
            "__OO_SENDERS__", json.dumps(list(senders))).encode()
        if path.exists() and path.read_bytes() == content:
            return []
        path.parent.mkdir(parents=True, exist_ok=True)
        write_artifact(path, content, 0o644)
        return [str(path)]

    def status(self) -> dict:
        path = plugin()
        installed = path.is_file() and not path.is_symlink() and MARKER in path.read_text()
        mode = re.search(r'^const mode = "(report|inject|wake)";', path.read_text(), re.M) if installed else None
        senders = re.search(r'^const senders = (.+);$', path.read_text(), re.M) if installed else None
        return {"installed": installed, "mode": (mode[1] if mode else "report") if installed else None,
                "senders": json.loads(senders[1]) if senders else [],
                "files": [str(path)] if installed else [], "note": "Restart OpenCode to load the plugin."}

    def uninstall(self) -> list[str]:
        if self.status()["installed"]:
            plugin().unlink()
            return [str(plugin())]
        return []

    def parse(self, event: str, payload: dict) -> list[Report]:
        props = payload.get("properties", {})
        if not isinstance(props, dict):
            return []
        info = props.get("info", {})
        session = info.get("id") if event in {"session.created", "session.deleted"} and isinstance(info, dict) else props.get("sessionID")
        if not isinstance(session, str) or not session:
            return []
        mapped = {"session.created": "start", "session.deleted": "end", "dispose": "end",
                  "session.idle": "turn-end", "permission.asked": "blocked", "permission.replied": "unblocked",
                  "question.asked": "blocked", "question.replied": "unblocked", "question.rejected": "unblocked",
                  "permission.v2.asked": "blocked", "permission.v2.replied": "unblocked",
                  "question.v2.asked": "blocked", "question.v2.replied": "unblocked", "question.v2.rejected": "unblocked",
                  "session.error": "turn-end", "todo.updated": "progress"}.get(event)
        extra = {"project_dir": payload.get("directory") if isinstance(payload.get("directory"), str) else None}
        if event == "session.status":
            state = props.get("status", {})
            if not isinstance(state, dict):
                return []
            mapped = "turn-end" if state.get("type") == "idle" else "turn-start" if state.get("type") in {"busy", "retry"} else None
        if event == "session.error":
            extra["status"] = "failed"
        if event == "todo.updated":
            todos = props.get("todos")
            if not isinstance(todos, list):
                return []
            step = next((t.get("content", "") for t in todos if isinstance(t, dict) and t.get("status") == "in_progress"), "")
            extra["progress"] = " ".join(step.split())[:200] if isinstance(step, str) else ""
        return [Report(mapped, session, **extra)] if mapped else []


ADAPTER = OpenCode()
