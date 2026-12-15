"""Hermes lifecycle plugin for a connected local CLI, not a managed chat gateway."""

from importlib.resources import files
import json
from pathlib import Path
import shutil

from .. import service, skill
from ..distribution import write_artifact
from ..errors import CliError
from . import MARKER, Report


def home() -> Path:
    return skill.tool_home(skill.TOOLS["hermes"])


def plugin() -> Path:
    return home() / "plugins" / MARKER


class Hermes:
    name, label = "hermes", "Hermes"

    def detect(self) -> bool:
        return home().is_dir() or shutil.which("hermes") is not None

    def install(self, mode: str) -> list[str]:
        if mode != "report":
            raise CliError("hooks_mode_unavailable", "Hermes has no verified live CLI-session injection API. Use report hooks and keep oo inbox/check_inbox for delivery.")
        path = plugin()
        marker = path / "plugin.yaml"
        if path.is_symlink() or marker.is_symlink() or path.exists() and (not marker.is_file() or MARKER not in marker.read_text()):
            raise CliError("hooks_file_exists", f"{path} is not oo's plugin; it was left alone.")
        changed = []
        for name in ("plugin.yaml", "__init__.py"):
            target = path / name
            source = files(__package__).joinpath(f"assets/hermes/{name}").read_text()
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
        marker = path / "plugin.yaml"
        installed = (marker.is_file() and not marker.is_symlink() and MARKER in marker.read_text()
                     and (path / "__init__.py").is_file() and not (path / "__init__.py").is_symlink()
                     and not path.is_symlink())
        return {"installed": installed, "mode": "report" if installed else None,
                "files": [str(path)] if installed else [], "note": (
                    "Enable once with hermes plugins enable oo-session-hook, then restart Hermes. "
                    "Local CLI sessions only; approval and finalization hooks require a Hermes version exposing them.")}

    def uninstall(self) -> list[str]:
        path = plugin()
        marker = path / "plugin.yaml"
        if path.is_symlink() or marker.is_symlink() or not marker.is_file() or MARKER not in marker.read_text():
            return []
        changed = []
        for name in ("plugin.yaml", "__init__.py"):
            target = path / name
            if target.is_file() and not target.is_symlink():
                target.unlink()
                changed.append(str(target))
        if path.is_dir() and not any(path.iterdir()):
            path.rmdir()
        return changed

    def parse(self, event: str, payload: dict) -> list[Report]:
        session = payload.get("session_id")
        if not isinstance(session, str) or not session:
            return []
        mapped = {"on_session_start": "start", "pre_llm_call": "turn-start", "on_session_end": "turn-end",
                  "on_human_input_request": "blocked", "on_human_input_resolved": "unblocked",
                  "on_session_finalize": "end", "on_session_delete": "end", "exit": "end",
                  "post_tool_call": "progress"}.get(event)
        extra = {"project_dir": payload.get("cwd") if isinstance(payload.get("cwd"), str) else None}
        if event == "on_session_end":
            extra["status"] = ("stopped" if payload.get("interrupted") else "failed"
                               if payload.get("failed") or payload.get("completed") is False else "done")
        if event == "post_tool_call":
            if payload.get("tool_name") not in {"todo_list", "todo"} or payload.get("status") not in {None, "ok"}:
                return []
            result = payload.get("result")
            if isinstance(result, str):
                import json
                try:
                    result = json.loads(result)
                except ValueError:
                    return []
            if not isinstance(result, dict) or not isinstance(result.get("todos"), list):
                return []
            step = next((t.get("content", "") for t in result["todos"] if isinstance(t, dict)
                         and t.get("status") == "in_progress"), "")
            extra["progress"] = " ".join(step.split())[:200] if isinstance(step, str) else ""
        return [Report(mapped, session, **extra)] if mapped else []


ADAPTER = Hermes()
