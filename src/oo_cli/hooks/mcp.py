"""Native MCP hooks use the harness's configured connection, never a copied oo credential.

Native argument templates can project fields, but cannot filter a plan to its active step. Keep this
transport lifecycle-only rather than forwarding a whole plan/tool payload or inventing progress.
"""
from __future__ import annotations

from . import MARKER

EVENTS = {
    "UserPromptSubmit": "turn_start",
    "PermissionRequest": "blocked",
    "PostToolUse": "unblocked",
    "Stop": "turn_end",
}


def events(harness: str) -> dict[str, str]:
    return {**EVENTS, **({"StopFailure": "turn_end", "Notification": "blocked"}
                         if harness == "claude-code" else {"SessionStart": "start", "Interrupt": "turn_end"})}


def ours(handler: dict) -> bool:
    return (isinstance(handler, dict) and handler.get("type") == "mcp_tool"
            and handler.get("tool") == "report_session" and handler.get("statusMessage") == MARKER)


def handler(harness: str, event: str, server: str) -> dict:
    data = {"harness": harness, "session_id": "${session_id}", "event": events(harness)[event], "hook_output": True}
    if event in {"Stop", "StopFailure", "Interrupt"}:
        data["status"] = {"Stop": "done", "StopFailure": "failed", "Interrupt": "stopped"}[event]
    return {"type": "mcp_tool", "server": server, "tool": "report_session", "input": data,
            "timeout": 2, "statusMessage": MARKER}


def server(handlers: list[dict]) -> str | None:
    return next((entry["server"] for entry in handlers if ours(entry)), None)


NOTE = ("Native MCP reporting uses the selected server's existing authentication and native hook consent/trust. "
        "Claude starts at the first prompt; Codex also reports native startup. Both report turns/approval waits, "
        "not inferred end or active plan-step projection. It does not inject or wake. Disable it in the harness's "
        "hook settings (OO_HOOKS=0 applies only to command adapters).")
