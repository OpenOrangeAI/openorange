"""Session hooks: each harness's adapter turns what its hooks, extension or plugin see into session reports.

`oo hooks install` writes an adapter's entries into its harness's own configuration; the harness then runs
`oo session hook EVENT --harness NAME` with the hook's JSON on stdin, which the adapter's `parse` turns into reports
(oo_cli.session.report). The adapters live one per module, named in ADAPTER_MODULES; each module defines `ADAPTER`.
Every entry oo writes carries MARKER, so installing again changes nothing and uninstalling removes only oo's own.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import Any, Protocol

# report: state and progress only. inject and wake also deliver A2A messages into the session (slice 5).
MODES = ("report", "inject", "wake")
MARKER = "oo-session-hook"

# The harness's name as `oo session --harness` takes it, and the module of its adapter.
ADAPTER_MODULES = {
    "claude-code": "claude_code",
    "codex": "codex",
    "pi": "pi",
    "opencode": "opencode",
    "hermes": "hermes",
    "openclaw": "openclaw",
}


def sender_options(senders) -> list[str]:
    """What a delivering command adds for `oo hooks install --from`: one word each, so status reads them back whole."""
    return [f"--from={sender}" for sender in senders]


def senders_of(argv: list[str]) -> list[str]:
    return list(dict.fromkeys(word.removeprefix("--from=") for word in argv if word.startswith("--from=")))


@dataclass(frozen=True)
class Report:
    """One session report, in oo session's terms: None leaves a field as it is, "" removes progress or title."""

    event: str
    session_id: str
    progress: str | None = None
    status: str | None = None
    title: str | None = None
    project_dir: str | None = None
    version: str | None = None
    # Its order, when not its hook's (oo_cli.STARTED, this process's start): an adapter whose report comes from what other
    # hooks changed places it past theirs, so the hook that changed it last, which knows most, wins.
    seq: int | None = None


class Adapter(Protocol):
    name: str    # as ADAPTER_MODULES names it
    label: str   # as people call it: "Claude Code"

    def detect(self) -> bool:
        """Whether the harness is on this computer (its configuration folder or its command)."""

    def install(self, mode: str, connection: list[str] | None = None) -> list[str]:
        """Write oo's entries into the harness's configuration; returns the files changed. Idempotent."""

    def status(self) -> dict[str, Any]:
        """{"installed": bool, "mode": str | None, "files": [...], "note": str | None} (note: e.g. trust it in Codex)."""

    def uninstall(self) -> list[str]:
        """Remove only oo's entries; returns the files changed."""

    def parse(self, event: str, payload: dict[str, Any]) -> list[Report]:
        """The reports one hook call makes, from the event name oo's entry passed and the harness's JSON payload."""


def adapter(name: str) -> Adapter:
    return importlib.import_module(f".{ADAPTER_MODULES[name]}", __name__).ADAPTER
