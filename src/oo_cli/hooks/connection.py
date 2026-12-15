"""Non-secret connection references reporters act with: in their commands (Claude Code, Pi), and kept in oo's config
for every harness (hook_connections), so a harness whose files name none still reports as its person approved."""
from __future__ import annotations

import os

from .. import credentials, managed, service
from ..errors import CliError


def from_command(command: list[str]) -> list[str] | None:
    result = []
    for key in ("--sunport", "--token-file"):
        if key in command:
            result.extend([key, command[command.index(key) + 1]])
    if "--hook-bound" in command:
        result.append("--hook-bound")
    return result or None


def pinned(credential, token_file: str | None) -> list[str]:
    reference = service.pinned(credential, token_file)
    return [*(["--sunport", credential.origin] if token_file else []), *reference, "--hook-bound"]


def selected(args) -> list[str]:
    credential = credentials.resolve(getattr(args, "sunport", None), getattr(args, "token_file", None), agent=True)
    token_file = getattr(args, "token_file", None) or os.environ.get("OPENORANGE_API_TOKEN_FILE")
    return pinned(credential, token_file)


def _kept(config: dict) -> dict:
    kept = config.get("hook_connections")
    return kept if isinstance(kept, dict) else {}


def stored(harness: str | None) -> list[str] | None:
    """The connection its person approved for the harness's reporters when installing them."""
    return _kept(credentials.read_config()).get(harness)


def of_agent(options: list[str]) -> bool:
    """Whether the connection is an agent's: a key file, or a saved profile that keeps a connected agent's login. A
    person's login reports no sessions. Kept for a harness whose files name none, it would also skip the reports of the
    agent connected at its Sunport later, which credentials.resolve chooses there as that harness's reporter."""
    return "--token-file" in options or credentials.agent_profile(options[options.index("--sunport") + 1])


def store(harness: str, options: list[str]) -> None:
    config = credentials.read_config()
    if _kept(config).get(harness) != options:
        config["hook_connections"] = {**_kept(config), harness: options}
        credentials.atomic_write(credentials.config_root() / "config.json", config)


def forget(harness: str) -> None:
    config = credentials.read_config()
    if harness in _kept(config):
        config["hook_connections"] = {key: value for key, value in _kept(config).items() if key != harness}
        credentials.atomic_write(credentials.config_root() / "config.json", config)


def resolve(args):
    """The agent its runtime started the harness as (OpenOrange for Mac's key file, oo serve's pin), as every oo command
    there acts; else the connection approved at install, in the command or kept for its harness, never the current
    profile. An installed explicit reference must never fall through to a different saved or injected identity."""
    if managed.run_credential() is None:
        if credentials.process_agent():
            args.sunport, args.token_file, args.hook_bound = None, None, False
        elif not (getattr(args, "sunport", None) or getattr(args, "token_file", None) or getattr(args, "hook_bound", False)):
            approved = stored(getattr(args, "harness", None)) or []
            args.sunport, args.token_file = (approved[approved.index(key) + 1] if key in approved else None
                                             for key in ("--sunport", "--token-file"))
            args.hook_bound = "--hook-bound" in approved
    selected = getattr(args, "sunport", None)
    token_file = getattr(args, "token_file", None)
    credential = credentials.resolve(selected, token_file, agent=True)
    if not getattr(args, "hook_bound", False):
        return credential
    if token_file:
        if credential.source == "run":
            raise CliError("hooks_connection_unavailable", "The approved hook credential is unavailable in this environment.")
    elif selected and credential.profile != selected:
        raise CliError("hooks_connection_unavailable", "The approved hook profile is unavailable in this environment.")
    return credential
