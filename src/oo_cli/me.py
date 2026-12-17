"""An agent's own view of itself: oo me and oo me usage.

oo me shows who the agent is and who owns it, the Sunport it serves (its name,
id and address, and the release it runs), where it runs, its models,
channels and who may message it there, its dashboard, the shared browsers and
hosted apps it may use, and its permissions; Clem's also its administrator mode,
and why an update keeps it off. It runs where the agent does, so
it also reads there what its runtime's version is and what the machine has:
its OS, CPUs, memory and disk. On a VM of its own it also says whether the
agent is root there and what it does there itself, and it ends with where to
read how things work (oo skill).
oo me usage shows what it spent by model this month and last month, the limit
on its model key (which may call every model the Sunport serves unless it
lists some) and its latest failed calls. Both read only the calling agent's
own things, with its own key.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import os
from pathlib import Path
import platform
import shutil
import subprocess
from urllib.parse import urlencode

from . import auth, portable, skill, transport
from .display import dumps, printable
from .errors import CliError

OVERVIEW = "/api/v1/agents/me/overview"
USAGE = "/api/v1/agents/me/usage"
# A managed agent runs on a VM of its own, which the overview names as a server. Where it runs as root there (a VM
# OpenOrange made for it), it installs what it needs itself.
OWN_VM = ("This VM is yours: you have a shell here as your own user. Work in it directly; that needs no grant. "
          "Root needs your owner's or an administrator's yes: ask with oo vm request --agent {agent} --level root "
          "--reason \"<why>\".")
OWN_VM_ROOT = ("This VM is yours and you are root here. Work in your own shell, and install system packages yourself "
               "(apt-get update && apt-get install -y <package>): that needs no grant and no request. oo vm is for "
               "other VMs. Confirm risky system changes with the person you work for first.")
# What a key's limit says of its models when it lists none: it may call every one.
ALL_MODELS = "all models the Sunport serves"
# The command each runtime answers --version with, on the machine it runs on.
RUNTIME_COMMANDS = {"openclaw": "openclaw", "hermes": "hermes", "codex": "codex", "claude-code": "claude",
                    "gemini-cli": "gemini", "opencode": "opencode", "devin": "devin", "pi": "pi"}
GIB = 1024 ** 3


def add_parser(groups, connection):
    me = groups.add_parser("me", parents=[connection], help="this agent's own settings, spend and limits", description=(
        "Read this agent's own things with its own key. Without a view: who it is and who owns it, the Sunport it serves "
        "(its name, id and web address, its installed release and the OpenOrange address that manages it), where it runs (on a "
        "VM of its own, what it does there itself), its chat, image and video models, its channels and who may message "
        "it there, its dashboard, the shared browsers and hosted apps it may use, its permissions (for Clem, also "
        "whether its administrator mode is on, and why an update keeps it off), and where to read "
        "how things work; and, read on the machine it runs on, its runtime's version and the machine's OS, CPUs, "
        "memory and disk. usage: what "
        "it spent by model this month and last month (what OpenOrange charged, or the model proxy's "
        "estimate where OpenOrange does not bill), the limit on its model key (its models: those it may call, or all "
        "models the Sunport serves), and its latest failed model calls by model and error. Only an agent's own key has this view; nothing of another agent or person is shown."), epilog=(
        "examples:\n"
        "  oo me\n"
        "  oo me usage\n"
        "  oo me usage --from 2026-08-01 --to 2026-08-31"))
    me.add_argument("view", nargs="?", choices=["usage"], default=None,
                    help="usage: spend by model, the key's limit and failed calls")
    me.add_argument("--from", dest="period_from", metavar="DATE", default=None,
                    help="with usage, one period of at most 93 days instead: its first day, such as 2026-08-01")
    me.add_argument("--to", dest="period_to", metavar="DATE", default=None, help="with usage: the period's last day")
    me.add_argument("--summary", action="store_true",
                    help="readable identity, permission scopes and VM restrictions; overview only (default: JSON)")


def refusal(exc: transport.RequestFailure) -> str | None:
    body = exc.details.get("body")
    return body.get("error") if isinstance(body, dict) and isinstance(body.get("error"), str) else None


def read(credential, path: str) -> dict:
    try:
        return auth.request(credential.origin, "GET", path, token=credential.token)
    except transport.RequestFailure as exc:
        if refusal(exc) == "agent_credential_required":
            raise CliError("agent_credential_required", "oo me is an agent's own view, read with its own key. "
                                                        "oo auth status shows who you are and your permissions.") from None
        # Only a Sunport without these routes answers 404 for its own agent.
        if exc.code == "api_not_found" and refusal(exc) != "agent_not_found":
            raise CliError("me_unavailable", "This Sunport shows an agent's own view only after its next update. "
                                             "oo auth status shows its permissions meanwhile.") from None
        raise


def listed(credential, path: str, key: str, fields: tuple[str, ...]) -> list[dict] | None:
    """The browsers or hosted apps this agent may use, as their own lists show them; None when unreadable."""
    try:
        items = auth.request(credential.origin, "GET", path, token=credential.token).get(key)
    except transport.RequestFailure:
        return None
    return [{field: item.get(field) for field in fields} for item in items if isinstance(item, dict)] \
        if isinstance(items, list) else None


def runtime_version(runtime) -> str | None:
    """What the agent's runtime says of its version here, its first line; None where it can't be asked."""
    command = shutil.which(RUNTIME_COMMANDS[runtime]) if isinstance(runtime, str) and runtime in RUNTIME_COMMANDS \
        else None
    if not command:
        return None
    try:
        done = subprocess.run([command, "--version"], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    lines = [line.strip() for line in done.stdout.splitlines() if line.strip()]
    return lines[0][:200] if done.returncode == 0 and lines else None


def text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None


def os_name(root: Path) -> str | None:
    for line in (text(root / "etc/os-release") or "").splitlines():
        if line.startswith("PRETTY_NAME="):
            return line.split("=", 1)[1].strip().strip('"') or None
    return platform.platform() or None


def cpus(root: Path) -> float | None:
    """The CPUs this process may use; a container's CPU limit (cgroup cpu.max, "quota period") caps them."""
    count = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count()
    quota = (text(root / "sys/fs/cgroup/cpu.max") or "max").split()
    if len(quota) == 2 and quota[0].isdigit() and quota[1].isdigit() and int(quota[1]):
        limit = round(int(quota[0]) / int(quota[1]), 2)
        limit = int(limit) if limit.is_integer() else limit
        count = min(count, limit) if count else limit
    return count


def memory(root: Path) -> dict | None:
    """Total and available memory in GiB; a container's memory limit (cgroup memory.max) caps them."""
    info = {}
    for line in (text(root / "proc/meminfo") or "").splitlines():
        name, _, value = line.partition(":")
        if value.split() and value.split()[0].isdigit():
            info[name] = int(value.split()[0]) * 1024
    if "MemTotal" not in info:
        return None
    total, available = info["MemTotal"], info.get("MemAvailable", info["MemTotal"])
    limit, used = text(root / "sys/fs/cgroup/memory.max"), text(root / "sys/fs/cgroup/memory.current")
    if limit and limit.isdigit() and int(limit) < total:
        total = int(limit)
        available = min(available, max(total - int(used), 0) if used and used.isdigit() else total)
    return {"total": round(total / GIB, 1), "available": round(available / GIB, 1)}


def disk(path: Path | None) -> dict | None:
    try:
        usage = shutil.disk_usage(path) if path else None
    except OSError:
        return None
    return {"total": round(usage.total / GIB, 1), "free": round(usage.free / GIB, 1)} if usage else None


def home() -> Path | None:
    try:
        return Path.home()
    except RuntimeError:
        return None


def machine(root: Path = Path("/")) -> dict:
    """The machine oo me runs on, which is the agent's own: its OS, CPUs, memory and its home's disk."""
    return {"os": os_name(root), "arch": platform.machine() or None, "cpus": cpus(root),
            "memoryGb": memory(root), "diskGb": disk(home())}


def overview(credential) -> dict:
    result = read(credential, OVERVIEW)
    result["browsers"] = listed(credential, "/api/v1/browsers", "browsers", ("id", "name", "status", "access"))
    result["apps"] = listed(credential, "/api/v1/hosted-apps", "apps", ("id", "name", "url", "status"))
    runs_on, agent = result.get("runsOn"), result.get("agent")
    if isinstance(runs_on, dict) and runs_on.get("kind") == "server" and isinstance(agent, dict):
        # oo me runs as the agent, on its VM: whether it is root there is read here, not asked.
        runs_on["root"] = portable.is_root()
        runs_on["shell"] = OWN_VM_ROOT if runs_on["root"] else OWN_VM.format(agent=agent.get("id"))
    if isinstance(agent, dict):
        agent["runtimeVersion"] = runtime_version(agent.get("runtime"))
    result["machine"] = machine()
    result["skill"] = skill.POINTER
    return result


def day(value: str, name: str) -> str:
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise CliError("invalid_period", f"Give {name} as a date such as 2026-08-01.") from None


def last_month(today: date) -> tuple[str, str]:
    """Last month's first and last day, by the calendar the Sunport's reads use (UTC)."""
    end = today.replace(day=1) - timedelta(days=1)
    return end.replace(day=1).isoformat(), end.isoformat()


def usage(args, credential) -> dict:
    if args.period_from is not None or args.period_to is not None:
        if args.period_from is None or args.period_to is None:
            raise CliError("invalid_period", "Give both --from and --to, or neither.")
        query = {"from": day(args.period_from, "--from"), "to": day(args.period_to, "--to")}
        return all_models(read(credential, f"{USAGE}?{urlencode(query)}"))
    start, end = last_month(datetime.now(timezone.utc).date())
    return {
        "thisMonth": all_models(read(credential, f"{USAGE}?{urlencode({'range': 'current_month'})}")),
        "lastMonth": all_models(read(credential, f"{USAGE}?{urlencode({'from': start, 'to': end})}")),
    }


def all_models(result: dict) -> dict:
    """A limit that lists no models says it may call them all: an empty list would read as none."""
    limit = result.get("limit") if isinstance(result, dict) else None
    if isinstance(limit, dict) and limit.get("models") == []:
        limit["models"] = ALL_MODELS
    return result


def summary(result: dict) -> str:
    """Show standing grants without claiming they bypass per-operation checks."""
    agent = result.get("agent") or {}
    lines = [f"Agent: {printable(agent.get('name') or 'unknown')} ({agent.get('id') or 'unknown'})",
             f"Owner: {printable(agent.get('owner') or 'unavailable')}", "", "Standing permissions:"]
    grants = result.get("permissions")
    if not isinstance(grants, list):
        lines.append("  Permission information unavailable.")
    elif not grants:
        lines.append("  No standing permissions granted.")
    else:
        for grant in grants:
            if (not isinstance(grant, dict) or not isinstance(grant.get("action"), str)
                    or not isinstance(grant.get("resource"), str) or grant.get("effect", "allow") not in ("allow", "deny")):
                lines.append("  Permission entry unavailable; use oo me for raw JSON.")
                continue
            lines.append(f"  {grant.get('effect', 'allow').upper()} {grant['action']} on {grant['resource']}")
    lines.extend(["", "Scopes are literal resource patterns. Denies override matching allows; no matching allow means no grant.",
                  "The API still checks each operation, resource access and required approvals; grants alone do not authorize every job."])
    mode = result.get("administratorMode")
    if isinstance(mode, dict):
        # Clem's: every permission while on; while an update keeps it off, why and how to have it on, as its page says.
        kept = mode.get("keptOff") if isinstance(mode.get("keptOff"), dict) else {}
        lines.extend(["", f"Administrator mode: {'on' if mode.get('on') is True else 'off'}"
                      + (f". {kept['note']}" if isinstance(kept.get("note"), str) else "")])
    runs_on = result.get("runsOn") or {}
    if runs_on.get("shell"):
        lines.extend(["", "Own VM: " + runs_on["shell"]])
    lines.extend(["", "Full overview: oo me (JSON). Guidance: oo skill."])
    return "\n".join(lines)


def run(args, credential) -> int:
    if args.summary and args.view == "usage":
        raise CliError("invalid_arguments", "--summary goes with oo me, not oo me usage.")
    if args.view == "usage":
        result = usage(args, credential)
    elif args.period_from is not None or args.period_to is not None:
        raise CliError("invalid_arguments", "--from and --to go with oo me usage.")
    else:
        result = overview(credential)
    if args.summary:
        print(summary(result))
    else:
        print(dumps(result))
    return 0
