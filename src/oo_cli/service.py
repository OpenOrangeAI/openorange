"""oo serve --install: keep a connected agent's oo serve running as a service of this computer's user.

On Linux it is a systemd user unit, on macOS a launchd agent: either starts oo serve at login and again whenever it
stops, after a crash or a key the Sunport no longer takes, so an agent that reconnects (oo connect --agent) answers
again without anyone starting it. It runs this oo with the same arguments, in the folder it was installed from,
naming the agent's profile or key file: the key stays where oo connect kept it, and the unit holds none. --uninstall
removes it, as oo disconnect does, and oo serve --status says whether it is installed and running.
"""

from __future__ import annotations

import getpass
import hashlib
import os
from pathlib import Path
import platform
import plistlib
import re
import subprocess
import sys

from . import portable
from .errors import CliError

# Under systemd's start limit (five starts in ten seconds), which would give up on a unit whose key is refused for good,
# and the same as launchd's own wait between starts.
RESTART_SECONDS = 10
# What the service keeps of this shell's environment: where commands are found, where oo keeps its profiles, and
# whether oo updates itself. Never a key.
KEPT_ENV = ("PATH", "XDG_CONFIG_HOME", "OO_AUTO_UPDATE")
UNSUPPORTED = "oo serve --install makes a systemd user unit on Linux or a launchd agent on macOS; elsewhere, run oo serve " \
              "under the system's own service manager."


def oo_command() -> list[str]:
    """This oo, as another process runs it: its executable, or Python with its archive or module. Windows has no
    execute bit to tell them by: there an .exe (oo's launcher, or the compiled oo) runs itself, and anything else runs
    through this Python, as its archive, or as the oo_cli module where no file of it is there to run."""
    script = os.path.abspath(sys.argv[0])
    if portable.WINDOWS:
        if script.lower().endswith(".exe"):
            return [script]
        whole = os.path.isfile(script) and not script.endswith("__main__.py")
        return [sys.executable, script] if whole else [sys.executable, "-m", "oo_cli"]
    return ([sys.executable, "-m", "oo_cli"] if script.endswith("__main__.py")
            else [script] if os.access(script, os.X_OK) else [sys.executable, script])


def pinned(credential, token_file: str | None) -> list[str]:
    """The options that make the service's oo act as this agent: its key file, or its profile."""
    if token_file:
        return ["--token-file", os.path.abspath(os.path.expanduser(token_file))]
    if credential.profile:
        return ["--sunport", credential.profile]
    raise CliError("service_credential_unsupported", "oo serve --install runs as an agent connected on this computer, "
                                                     "by its profile or --token-file; this credential comes from the "
                                                     "environment, which a service doesn't have.")


def name(credential, token_file: str | None) -> str:
    """One service per agent and Sunport here: oo-serve-<its profile>-<hash of where its key is kept>."""
    where = pinned(credential, token_file)[1]
    slug = re.sub(r"[^a-z0-9]+", "-", Path(where).stem.lower() if token_file else where.lower()).strip("-")[:40]
    return f"oo-serve-{slug or 'agent'}-{hashlib.sha256(f'{credential.origin}#{where}'.encode()).hexdigest()[:8]}"


def _system() -> str:
    system = platform.system()
    if system not in {"Linux", "Darwin"}:
        raise CliError("service_unsupported", UNSUPPORTED)
    return system


def _unit_path(unit: str) -> Path:
    root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return root / "systemd" / "user" / f"{unit}.service"


def _plist_path(unit: str) -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"ai.openorange.{unit}.plist"


def _environment() -> dict[str, str]:
    return {key: os.environ[key] for key in KEPT_ENV if key in os.environ}


def _quoted(value: str, *, command: bool) -> str:
    """One systemd word, quoted: its specifiers (%) and, in a command line, its variables ($) taken literally."""
    if any(ord(character) < 32 for character in value):
        raise CliError("invalid_arguments", "A service's command can't hold control characters such as a newline.")
    value = value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return f'"{value.replace("$", "$$") if command else value}"'


def systemd_unit(argv: list[str], description: str, directory: str) -> str:
    _quoted(directory, command=False)
    lines = ["[Unit]", f"Description={description}", "", "[Service]",
             # A path setting takes no quotes; its specifiers (%) are taken literally.
             f"WorkingDirectory={directory.replace('%', '%%')}",
             "ExecStart=" + " ".join(_quoted(word, command=True) for word in argv),
             *(f"Environment={_quoted(f'{key}={value}', command=False)}" for key, value in _environment().items()),
             "Restart=always", f"RestartSec={RESTART_SECONDS}", "", "[Install]", "WantedBy=default.target", ""]
    return "\n".join(lines)


def launchd_plist(unit: str, argv: list[str], directory: str) -> bytes:
    log = str(Path.home() / "Library" / "Logs" / "oo-serve" / f"{unit}.log")
    return plistlib.dumps({"Label": f"ai.openorange.{unit}", "ProgramArguments": argv, "WorkingDirectory": directory,
                           "EnvironmentVariables": _environment(), "RunAtLoad": True, "KeepAlive": True,
                           "StandardOutPath": log, "StandardErrorPath": log})


def _run(*argv: str, check: bool = True) -> subprocess.CompletedProcess:
    try:
        done = subprocess.run(list(argv), capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CliError("service_failed", f"{argv[0]} could not run: {exc}") from None
    if check and done.returncode != 0:
        raise CliError("service_failed", f"{' '.join(argv[:3])} failed: {(done.stderr or done.stdout).strip()[:300]}")
    return done


def _gui() -> str:
    return f"gui/{os.getuid()}"


def install(credential, token_file: str | None, serve_args: list[str]) -> dict:
    """Write the service for `oo serve SERVE_ARGS` as this agent, and start it (again, with a changed command)."""
    system = _system()
    unit = name(credential, token_file)
    argv = [*oo_command(), *pinned(credential, token_file), "serve", *serve_args]
    # Where it was installed from, as a command run here would be: codex exec wants its repository, and ./answer.sh
    # is found there.
    directory = os.getcwd()
    result = {"installed": True, "service": unit, "command": argv, "directory": directory}
    if system == "Linux":
        path = _unit_path(unit)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(systemd_unit(argv, f"oo serve for {credential.profile or token_file} on {credential.origin}",
                                     directory))
        _run("systemctl", "--user", "daemon-reload")
        _run("systemctl", "--user", "enable", f"{unit}.service")
        _run("systemctl", "--user", "restart", f"{unit}.service")
        result.update(manager="systemd", path=str(path), logs=f"journalctl --user -u {unit}")
        # A user's units stop when their last session ends, unless systemd keeps their manager running (lingering).
        if not (Path("/var/lib/systemd/linger") / getpass.getuser()).exists():
            result["next"] = ("To keep it running after you log out and start it at boot, run once: "
                              "loginctl enable-linger (with sudo where your system asks for it).")
        return result
    path = _plist_path(unit)
    path.parent.mkdir(parents=True, exist_ok=True)
    (Path.home() / "Library" / "Logs" / "oo-serve").mkdir(parents=True, exist_ok=True)
    path.write_bytes(launchd_plist(unit, argv, directory))
    # A loaded agent keeps its old command until it is unloaded.
    _run("launchctl", "bootout", f"{_gui()}/ai.openorange.{unit}", check=False)
    _run("launchctl", "bootstrap", _gui(), str(path))
    return {**result, "manager": "launchd", "path": str(path), "logs": str(Path.home() / "Library" / "Logs" / "oo-serve"
                                                                         / f"{unit}.log")}


def uninstall(credential, token_file: str | None) -> dict:
    """Stop and remove this agent's service; nothing to do where none is installed."""
    system = _system()
    unit = name(credential, token_file)
    path = _unit_path(unit) if system == "Linux" else _plist_path(unit)
    removed = path.exists()
    if removed and system == "Linux":
        _run("systemctl", "--user", "disable", "--now", f"{unit}.service", check=False)
        path.unlink()
        _run("systemctl", "--user", "daemon-reload", check=False)
    elif removed:
        _run("launchctl", "bootout", f"{_gui()}/ai.openorange.{unit}", check=False)
        path.unlink()
    return {"installed": False, "service": unit, "removed": removed}


def state(credential, token_file: str | None) -> dict | None:
    """What --status says of this agent's service: installed or not, and whether it runs; None where none can be."""
    if platform.system() not in {"Linux", "Darwin"} or (not token_file and not credential.profile):
        return None
    unit = name(credential, token_file)
    linux = platform.system() == "Linux"
    path = _unit_path(unit) if linux else _plist_path(unit)
    found = {"installed": path.exists(), "service": unit, "manager": "systemd" if linux else "launchd"}
    if not path.exists():
        return found
    if linux:
        return {**found, "active": _run("systemctl", "--user", "is-active", f"{unit}.service", check=False).stdout.strip()
                == "active"}
    loaded = _run("launchctl", "print", f"{_gui()}/ai.openorange.{unit}", check=False)
    return {**found, "active": loaded.returncode == 0 and "state = running" in loaded.stdout}
