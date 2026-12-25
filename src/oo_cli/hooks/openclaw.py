"""OpenClaw's external-session plugin. Managed chat app days keep their existing state-only reports."""

from importlib.resources import files
import json
from pathlib import Path
import shutil

from .. import service, skill
from ..distribution import write_artifact
from ..errors import CliError
from . import MARKER, Report


def plugin() -> Path:
    return skill.tool_home(skill.TOOLS["openclaw"]) / "extensions" / MARKER


class OpenClaw:
    name, label = "openclaw", "OpenClaw"

    def detect(self) -> bool:
        return plugin().parent.parent.is_dir() or shutil.which("openclaw") is not None

    def install(self, mode: str) -> list[str]:
        if mode != "report":
            raise CliError("hooks_mode_unavailable", "OpenClaw has no verified connected-session injection API. Use report hooks and keep oo inbox/check_inbox for delivery.")
        path = plugin()
        marker = path / "openclaw.plugin.json"
        if path.is_symlink() or marker.is_symlink() or path.exists() and (not marker.is_file() or MARKER not in marker.read_text()):
            raise CliError("hooks_file_exists", f"{path} is not oo's plugin; it was left alone.")
        changed = []
        for name in ("openclaw.plugin.json", "package.json", "index.js"):
            target = path / name
            source = files(__package__).joinpath(f"assets/openclaw/{name}").read_text()
            content = source.replace("__OO_COMMAND__", json.dumps(service.oo_command())).encode()
            if target.is_symlink():
                raise CliError("hooks_path_unsafe", f"Refusing the linked hook file {target}.")
            if not target.exists() or target.read_bytes() != content:
                path.mkdir(parents=True, exist_ok=True)
                write_artifact(target, content, 0o644)
                changed.append(str(target))
        return changed

    def status(self) -> dict:
        path = plugin()
        marker = path / "openclaw.plugin.json"
        installed = (marker.is_file() and not marker.is_symlink() and MARKER in marker.read_text()
                     and (path / "index.js").is_file() and not (path / "index.js").is_symlink()
                     and not path.is_symlink())
        return {"installed": installed, "mode": "report" if installed else None,
                "files": [str(path)] if installed else [], "note": (
                    "Files alone do not activate hooks. Review and enable with openclaw plugins enable oo-session-hook. "
                    "Explicitly grant plugins.entries.oo-session-hook.hooks.allowConversationAccess: true in OpenClaw's "
                    "config for before_agent_run/agent_end. If plugins.allow is set, include oo-session-hook there. "
                    "Restart OpenClaw after approval. Chat-app sessions are excluded. "
                    "Exec approval-pending is blocked until the next run; OpenClaw has no approval-resolved plugin hook "
                    "or native plan tool.")}

    def uninstall(self) -> list[str]:
        path = plugin()
        marker = path / "openclaw.plugin.json"
        if path.is_symlink() or marker.is_symlink() or not marker.is_file() or MARKER not in marker.read_text():
            return []
        changed = []
        for name in ("openclaw.plugin.json", "package.json", "index.js"):
            target = path / name
            if target.is_file() and not target.is_symlink():
                target.unlink()
                changed.append(str(target))
        if path.is_dir() and not any(path.iterdir()):
            path.rmdir()
        return changed

    def parse(self, event: str, payload: dict) -> list[Report]:
        context = payload.get("context", {})
        data = payload.get("event", {})
        if not isinstance(context, dict) or not isinstance(data, dict):
            return []
        session = data.get("sessionId") if event in {"session_start", "session_end"} else context.get("sessionId")
        if not isinstance(session, str) or not session:
            return []
        # A chat's session key encodes its app and peer; never turn a group chat's plan into owner-visible progress.
        key = context.get("sessionKey") or data.get("sessionKey") or ""
        if isinstance(key, str) and any(f":{kind}:" in key for kind in ("direct", "group", "channel")):
            return []
        mapped = {"session_start": "start", "session_end": "end", "before_agent_run": "turn-start",
                  "agent_end": "turn-end"}.get(event)
        extra = {"project_dir": context.get("workspaceDir") if isinstance(context.get("workspaceDir"), str) else None}
        if event == "agent_end":
            extra["status"] = "stopped" if data.get("aborted") else "failed" if data.get("success") is False else "done"
        if event == "after_tool_call" and data.get("toolName") == "exec":
            result = data.get("result", {})
            if isinstance(result, dict) and isinstance(result.get("details"), dict) and result["details"].get("status") == "approval-pending":
                mapped = "blocked"
        return [Report(mapped, session, **extra)] if mapped else []


ADAPTER = OpenClaw()
