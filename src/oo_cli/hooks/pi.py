"""Install Pi's reporting extension without editing settings or another extension."""
from __future__ import annotations

import json
import re
from importlib.resources import files
from pathlib import Path
import shutil

from . import MARKER, Report, connection as binding
from .. import service, skill
from ..errors import CliError


def extension() -> Path:
    return skill.tool_home(skill.TOOLS["pi"]) / "extensions" / f"{MARKER}.ts"


class Pi:
    name, label = "pi", "Pi"

    def detect(self) -> bool:
        return extension().parent.parent.is_dir() or shutil.which("pi") is not None

    def status(self) -> dict:
        path = extension()
        own = path.is_file() and not path.is_symlink() and path.read_text().startswith(f"// {MARKER}\n")
        mode = re.search(r'^const mode = "(report|inject|wake)";', path.read_text(), re.M) if own else None
        command = re.search(r'^const command: string\[\] = (.+);$', path.read_text(), re.M) if own else None
        senders = re.search(r'^const senders: string\[\] = (.+);$', path.read_text(), re.M) if own else None
        return {"installed": own, "mode": (mode[1] if mode else "report") if own else None, "files": [str(path)] if own else [],
                "connection": binding.from_command(json.loads(command[1])) if command else None,
                "senders": json.loads(senders[1]) if senders else []}

    def install(self, mode: str, connection: list[str] | None = None, *, senders=()) -> list[str]:
        path = extension()
        if path.is_symlink() or path.exists() and not self.status()["installed"]:
            raise CliError("hooks_not_ours", "An extension oo did not write is here; nothing was changed.")
        source = files("oo_cli.hooks").joinpath("assets/pi/session.ts").read_text()
        source = source.replace("__OO_COMMAND__", json.dumps([*service.oo_command(), *(connection or [])])).replace(
            "__OO_MODE__", json.dumps(mode)).replace("__OO_SENDERS__", json.dumps(list(senders)))
        if path.exists() and path.read_text() == source:
            return []
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
        return [str(path)]

    def uninstall(self) -> list[str]:
        if not self.status()["installed"]:
            return []
        path = extension()
        path.unlink()
        return [str(path)]

    def parse(self, event: str, payload: dict) -> list[Report]:
        sid = payload.get("session_id")
        if not isinstance(sid, str) or not sid:
            return []
        mapped = {"session_start": "start", "agent_start": "turn-start", "agent_settled": "turn-end",
                  "ui_prompt_start": "blocked", "ui_prompt_end": "unblocked", "session_shutdown": "end"}.get(event)
        if mapped:
            return [Report(mapped, sid, status=payload.get("status", "done") if mapped == "turn-end" else None,
                           project_dir=payload.get("cwd") if mapped == "start" else None,
                           version=payload.get("version") if mapped == "start" else None)]
        if event == "progress" and isinstance(payload.get("text"), str):
            reports = [Report("progress", sid, progress=" ".join(payload["text"].split())[:200])]
            if payload.get("state") == "blocked":
                reports.append(Report("blocked", sid))
            elif payload.get("was_blocked"):
                reports.append(Report("unblocked", sid))
            return reports
        return []


ADAPTER = Pi()
