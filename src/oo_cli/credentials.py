"""Origin-bound user profiles and injected agent credentials.

A profile keeps one identity's credential for a Sunport: the person's, or a connected agent's (its `agent` names it),
so a person and the agents this computer connects can share it. A profile saved before agents had their own keeps
its credential at the Sunport's address alone and is read as the person's.

Where an agent is connected, oo acts as the agent, with the least it may do, unless the person is chosen: by name
with --sunport or OPENORANGE_API_URL, or for the Sunport with oo auth use (`acting` records it). A prompt the agent
reads can't then borrow the person's rights by running oo.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import stat
import sys
import tempfile
from urllib.parse import quote, urlsplit

from . import managed, old_names, portable, transport
from .errors import CliError
from .keychain import Keychain

TOKEN_PATTERN = re.compile(r"[A-Za-z0-9._~+/-]{16,4096}=*")
MAX_FILE_BYTES = 128 * 1024


@dataclass(frozen=True)
class Credential:
    origin: str
    token: str
    source: str
    # The saved profile it came from; None for a file, a run's or a provisioned credential.
    profile: str | None = None


def validate_url(value: str) -> str:
    """Accept an origin only, before urllib can normalize ambiguous input."""
    if any(ord(char) <= 32 or ord(char) >= 127 for char in value):
        raise ValueError
    if any(char in value for char in "\\?#%"):
        raise ValueError
    url = urlsplit(value)
    if (
        url.scheme not in {"http", "https"}
        or not url.hostname
        or url.username is not None
        or url.password is not None
        or url.path not in {"", "/"}
        or url.netloc.endswith(":")
        or (url.port is not None and not 1 <= url.port <= 65535)
    ):
        raise ValueError
    host = f"[{url.hostname}]" if ":" in url.hostname else url.hostname
    authority = host + (f":{url.port}" if url.port is not None else "")
    if url.netloc.lower() != authority:
        raise ValueError
    loopback = url.hostname == "localhost"
    try:
        loopback = loopback or ipaddress.ip_address(url.hostname).is_loopback
    except ValueError:
        if not re.fullmatch(r"[A-Za-z0-9.-]+", url.hostname):
            raise ValueError from None
    if url.scheme != "https" and not loopback:
        raise ValueError
    return value.rstrip("/")


def origin(value: str) -> str:
    try:
        if not isinstance(value, str):
            raise ValueError
        return transport.normalize_origin(validate_url(value)).lower()
    except (ValueError, TypeError):
        raise CliError(old_names.OUTPUT_CODES["invalid_sunport"], "Use an HTTPS Sunport origin; HTTP is permitted only on loopback.") from None


def _address(name: str) -> str | None:
    """The Sunport address `name` spells, if it is one."""
    try:
        return origin(name)
    except CliError:
        return None


def sunport_keys(target: str) -> dict:
    """The Sunport's address in JSON output, also under its old key for scripts written before the rename."""
    return {"sunport": target, old_names.SUNPORT_OUTPUT_KEY: target}


def token(value: object) -> str:
    if not isinstance(value, str) or not TOKEN_PATTERN.fullmatch(value):
        raise CliError("invalid_token", "Credential must contain one valid API token.")
    return value


def config_root() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "oo-cli"


def protected_read(path: Path, *, runtime: bool = False) -> str:
    try:
        descriptor = os.open(path, os.O_RDONLY | portable.NOFOLLOW | portable.NONBLOCK)
        with os.fdopen(descriptor, "rb") as source:
            info = os.fstat(source.fileno())
            private = portable.private(info, mask=0o027 if runtime else 0o077, root=runtime)
            if not stat.S_ISREG(info.st_mode) or not private:
                raise CliError("unsafe_credential_file", "Credential files must be protected regular files owned by their user or the runtime provisioner.")
            raw = source.read(MAX_FILE_BYTES + 1)
        if len(raw) > MAX_FILE_BYTES:
            raise CliError("invalid_credential_file", "Credential file exceeds its size limit.")
        return raw.decode("utf-8")
    except (OSError, UnicodeError):
        raise CliError("credential_unavailable", "Cannot read the protected credential file.") from None


def atomic_write(path: Path, value: dict, *, own_directory: bool = True) -> None:
    """Replace a mode-0600 JSON file; `own_directory` is oo's configuration, which must be private too."""
    if own_directory:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        info = path.parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or not portable.private(info):
            raise CliError("unsafe_config_directory", "The CLI configuration directory must be owned by you with mode 0700.")
    descriptor, temporary = tempfile.mkstemp(prefix=".oo-cli-", dir=path.parent)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w") as target:
            json.dump(value, target, allow_nan=False, separators=(",", ":"))
            target.write("\n")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def read_config() -> dict:
    path = config_root() / "config.json"
    if not path.exists():
        return {"version": 1, "profiles": {}}
    try:
        data = json.loads(protected_read(path))
    except (ValueError, TypeError):
        raise CliError("invalid_config", "The CLI configuration is malformed.") from None
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("profiles"), dict):
        raise CliError("invalid_config", "The CLI configuration version is unsupported.")
    return data


def _selection(selected: str | None, config: dict | None = None) -> tuple[str, str | None, dict]:
    """The Sunport chosen; the profile chosen to act there, if any; the config.

    A profile --sunport or OPENORANGE_API_URL names is chosen. The current profile, or an address, chooses only the
    Sunport: who acts there is the one oo auth use chose for it, else resolve's choice.
    """
    named = selected or os.environ.get("OPENORANGE_API_URL")
    if config is None:
        config = read_config()
    selection = named or config.get("current")
    if not isinstance(selection, str) or not selection:
        raise CliError(old_names.OUTPUT_CODES["sunport_required"],
                       "Select a Sunport with --sunport https://your-sunport, or run oo auth login first.")
    profile = config["profiles"].get(selection)
    target = origin(profile["origin"] if isinstance(profile, dict) else selection)
    if named and isinstance(profile, dict) and selection != target:
        return target, selection, config
    # An address names only the Sunport: the profile the shell pins there chooses who acts, as oo serve pins its agent
    # for what it runs, so --sunport with the address never brings back a person chosen with oo auth use.
    pinned = os.environ.get("OPENORANGE_API_URL")
    held = config["profiles"].get(pinned) if pinned else None
    if isinstance(held, dict) and held.get("origin") == target and pinned != target:
        return target, pinned, config
    acting = config.get("acting") if isinstance(config.get("acting"), dict) else {}
    chosen = config["profiles"].get(acting.get(target))
    return target, acting[target] if isinstance(chosen, dict) and chosen.get("origin") == target else None, config


def selected_origin(selected: str | None = None) -> str:
    return _selection(selected)[0]


def _file_credential(path: str, selected: str | None, source: str, *, runtime: bool) -> Credential:
    expanded = Path(path).expanduser()
    if runtime and not expanded.is_absolute():
        raise CliError("invalid_credential_path", "Injected credential paths must be absolute.")
    raw = protected_read(expanded, runtime=runtime)
    try:
        data = json.loads(raw)
    except ValueError:
        raise CliError("invalid_credential_file", "Use an origin-bound JSON credential file; oo auth login --with-token imports a plain token.") from None
    if not isinstance(data, dict) or data.get("version") != 1:
        raise CliError("invalid_credential_file", "Unsupported credential file format.")
    bound_origin = origin(data.get("origin"))
    requested = selected or os.environ.get("OPENORANGE_API_URL")
    if requested and selected_origin(requested) != bound_origin:
        raise CliError("credential_origin_mismatch", "The credential is bound to a different Sunport.")
    return Credential(bound_origin, token(data.get("token")), source)


def _run_credential(raw: str, selected: str | None) -> Credential:
    try:
        data = json.loads(raw)
    except ValueError:
        raise CliError("invalid_credential", "This run's credential is malformed.") from None
    if not isinstance(data, dict) or data.get("version") != 1:
        raise CliError("invalid_credential", "Unsupported run credential format.")
    bound_origin = origin(data.get("origin"))
    requested = selected or os.environ.get("OPENORANGE_API_URL")
    if requested and selected_origin(requested) != bound_origin:
        raise CliError("credential_origin_mismatch", "The credential is bound to a different Sunport.")
    return Credential(bound_origin, token(data.get("token")), "run")


def resolve(selected: str | None = None, token_file: str | None = None, *, agent: bool = False) -> Credential:
    """The credential a command acts with: the connected agent's where this computer has one for the Sunport, unless
    the person is chosen (_selection). `agent` is for the commands only an agent has (oo inbox, oo me), which act as
    the agent even then."""
    # Clem's commands, a chat app turn's and a person's web chat run's on Hermes hold a credential for their run only,
    # never the agent's own key; nothing falls through.
    run = managed.run_credential()
    if run is not None:
        if not run:
            if managed.run_ended():
                raise CliError("run_ended", "This run has ended, and its OpenOrange access ended with it.")
            raise CliError("credential_unavailable", "OpenOrange couldn't confirm who asked in this turn, so this command didn't run: send your message again.")
        return _run_credential(run, selected)
    # Provisioned agent identity cannot fall through to a saved human login.
    if "OPENORANGE_API_TOKEN_FILE" in os.environ:
        if not os.environ["OPENORANGE_API_TOKEN_FILE"]:
            raise CliError("credential_unavailable", "The injected credential path is empty.")
        return _file_credential(os.environ["OPENORANGE_API_TOKEN_FILE"], selected, "agent", runtime=True)
    if token_file:
        return _file_credential(token_file, selected, "file", runtime=False)
    target, named, config = _selection(selected)
    name, profile = _acting(config, target, named, agent)
    found = _read(target, name, profile)
    if profile.get("unverified"):
        _unverified[found.token] = name
        transport.answered = _settle
    return found


def _read(target: str, name: str, profile: dict) -> Credential:
    account = _account(target, profile)
    if profile.get("storage") == "keychain":
        try:
            value = Keychain().get(account)
        except CliError as exc:
            if exc.result["error"]["code"] != "keychain_item_missing":
                raise
            again = ("connect it again with a new invite code (oo connect --help)" if _agent_key(profile)
                     else "sign in again: " + shlex.join(["oo", "auth", "login", "--sunport", target, "--name", name]))
            raise CliError("login_required", f"The keychain no longer keeps the token of the saved login {name}; "
                                             f"{again}.") from None
        return Credential(target, token(value), "keychain", name)
    if profile.get("storage") == "file":
        # The filename is derived, never trusted from config content.
        found = _file_credential(str(_token_path(account)), target, "file", runtime=False)
        return Credential(found.origin, found.token, found.source, name)
    raise CliError("invalid_config", "Unknown credential storage backend.")


def profile_credential(name: str) -> Credential:
    """The credential the saved profile `name` keeps, whoever resolve would choose to act on its Sunport."""
    profile = read_config()["profiles"].get(name)
    if not isinstance(profile, dict):
        raise CliError("profile_not_found", "No saved login has that name; oo auth use lists them.")
    return _read(origin(profile["origin"]), name, profile)


# Logins saved unverified that this command uses, by their token, and the Sunport whose login it removed (_settle).
_unverified: dict[str, str] = {}
rejected: str | None = None


def _settle(value: str, status: int) -> None:
    """The first answer to a login saved unverified (save's `verified`): an accepted call keeps it as checked; a 401
    removes it, so the next command asks for a new login instead of failing on it again."""
    global rejected
    name = _unverified.get(value)
    if name is None or not (200 <= status < 300 or status == 401):
        return
    del _unverified[value]
    config = read_config()
    profile = config["profiles"].get(name)
    if not isinstance(profile, dict):
        return
    if status == 401:
        rejected = profile.get("origin")
        forget(name)
    elif profile.pop("unverified", None):
        atomic_write(config_root() / "config.json", config)


def _acting(config: dict, target: str, named: str | None, agent: bool) -> tuple[str, dict]:
    """The profile that acts on the Sunport: the one chosen, except a person's for an agent's own command (`agent`);
    else the connected agent, and the person's login only where no agent is connected."""
    profiles = {key: profile for key, profile in config["profiles"].items()
                if isinstance(profile, dict) and profile.get("origin") == target}
    agents = [key for key, profile in profiles.items() if _agent_key(profile)]
    if named in profiles and (named in agents or not (agent and agents)):
        return named, profiles[named]
    if len(agents) > 1:
        raise CliError("agent_choice_required", "This computer connects several agents to the Sunport: choose one "
                                                "with --sunport and its profile name: " + ", ".join(sorted(agents)) + ".")
    keys = agents or list(profiles)
    if keys:
        return keys[0], profiles[keys[0]]
    raise CliError("login_required", "No saved credential for this Sunport; run oo auth login.")


def _agent_key(profile: dict) -> str | None:
    """Which connected agent a profile keeps, compared without case; None for a person's (or an older oo's) login."""
    agent = profile.get("agent")
    return agent.casefold() if isinstance(agent, str) and agent else None


def _account(target: str, profile: dict) -> str:
    """Where the profile's secrets are kept: the Sunport's address for a person, as before agents had their own. The
    agent's name is escaped, so no name (Juno#models) reads as another account (Juno's model key)."""
    agent = _agent_key(profile)
    return target if agent is None else f"{target}#agent:{quote(agent, safe='')}"


def _token_path(account: str) -> Path:
    return config_root() / "credentials" / (hashlib.sha256(account.encode()).hexdigest() + ".json")


def _model_key_path(account: str) -> Path:
    return config_root() / "credentials" / (hashlib.sha256(account.encode()).hexdigest() + ".models.json")


def _model_account(account: str) -> str:
    # A connected agent's model key sits in the keychain beside its API key.
    return account + "#models"


def _delete_keychain_item(account: str, *, kept: bool, strict: bool = True) -> None:
    """Delete a keychain item this config keeps there (`kept`); with `strict`, a failure stands. The keychain is one for
    every oo config on the computer and names a person's item by the Sunport alone, so a login kept in a file never
    touches it."""
    if not kept:
        return
    try:
        Keychain().delete(account)
    except CliError:
        if strict:
            raise


def _forget_model_key(target: str, profile: dict) -> None:
    account = _account(target, profile)
    _delete_keychain_item(_model_account(account), kept="models" in profile and profile.get("storage") == "keychain")
    _model_key_path(account).unlink(missing_ok=True)


def keep(account: str, secret: str, path: Path, document: dict, *, insecure: bool) -> str:
    """Keep a secret in the OS keychain, else in its protected file, and return which ("keychain" or "file").

    The file is used with --insecure-storage, or when this shell reaches no keychain, as agent tools such as Claude
    Code and Codex run oo where nobody can answer it; oo says so in one line. A person's Cancel or Deny stays an error.
    """
    if not insecure:
        try:
            Keychain().set(account, secret)
            return "keychain"
        except CliError as exc:
            if exc.result["error"]["code"] != "keychain_unreachable":
                raise
        print("No OS keychain can be reached from this shell, as in agent tools such as Claude Code and Codex, so oo "
              "keeps the credential in a private mode-0600 file; --insecure-storage does that from the start.",
              file=sys.stderr)
    atomic_write(path, document)
    return "file"


def _same(config: dict, target: str, agent: str | None) -> list[str]:
    """The profiles keeping this identity's login at target: the connected `agent`'s, or else the person's."""
    wanted = _agent_key({"agent": agent})
    return [key for key, saved in config["profiles"].items() if isinstance(saved, dict)
            and saved.get("origin") == target and _agent_key(saved) == wanted]


def _moved_login(target: str, moved_from: str | None, agent: str | None) -> str | None:
    """The person's login at the address oo followed their Sunport from to target (auth.followed), which a login at
    target replaces."""
    if not moved_from or agent or origin(moved_from) == target:
        return None
    return profile_for(moved_from)


def _refuse_taken(config: dict, name: str, same: list[str], moved: str | None) -> None:
    """A name may be this identity's own login here, or the person's at the Sunport's old address, which this login
    replaces; another login's name is refused."""
    if name in config["profiles"] and name not in same and name != moved:
        raise CliError("profile_exists", f"The profile {name} keeps another login; choose another --name.")


def check_name(target: str, name: str | None, *, moved_from: str | None = None) -> None:
    """Refuse a person's `--name` that save would refuse, before they approve a sign-in that couldn't be kept."""
    if name:
        target = origin(target)
        config = read_config()
        _refuse_taken(config, name, _same(config, target, None), _moved_login(target, moved_from, None))


def save(target: str, value: str, *, insecure_storage: bool, name: str | None = None, agent: str | None = None,
         verified: bool = True, moved_from: str | None = None, beside_agent: str | None = None) -> dict:
    """Keep one identity's credential for the Sunport, the person's or the connected `agent`'s, replacing only that
    identity's earlier one, and return its profile name, the current profile and its storage.

    The first login on this computer becomes current; a later one leaves the current Sunport as it was. One the network
    kept oo from checking (not `verified`) is used as any other, and the first answer to it settles it (_settle).
    `moved_from`: the address the login was asked for. Where oo followed the Sunport from there to target
    (auth.followed), the person's login at that old address is replaced: this one takes its name, unless `name`
    names another, and its secrets go. A `name` that is the old login's own is that login's, not another's.
    `beside_agent`: the person's name where the address would name their login beside a connected agent, which acts for
    an address (_acting), so that --sunport can ask for the person; ADDRESS#NAME where another login has it.
    """
    target, value = origin(target), token(value)
    # Create the private parent before a nested credentials directory: Path's
    # parents=True applies mode only to its last component.
    config_root().mkdir(parents=True, exist_ok=True, mode=0o700)
    info = config_root().lstat()
    if not stat.S_ISDIR(info.st_mode) or not portable.private(info):
        raise CliError("unsafe_config_directory", "The CLI configuration directory must be owned by you with mode 0700.")
    config = read_config()
    profile = {"origin": target, **({"agent": agent} if agent else {}), **({} if verified else {"unverified": True})}
    same = _same(config, target, agent)
    in_keychain = any(config["profiles"][key].get("storage") == "keychain" for key in same)
    moved = _moved_login(target, moved_from, agent)
    if name is not None and name == moved:
        # The old login's own name: it moves under that name, as when no --name is given.
        name = None
    if beside_agent and not name and not moved and same in ([], [target]) and any(
            _agent_key(saved) for saved in config["profiles"].values()
            if isinstance(saved, dict) and saved.get("origin") == target):
        name = beside_agent if beside_agent not in config["profiles"] else f"{target}#{beside_agent}"
    # An agent's name may come from the Sunport or the folder's IDENTITY.md. One spelled as an address would take
    # commands meant for that address here (_selection reads a profile name first), so, as a taken name, it is kept
    # as ADDRESS#NAME.
    profile_name = name or (same[0] if same else target if not agent
                            else agent if agent not in config["profiles"] and _address(agent) is None
                            else f"{target}#{agent}")
    _refuse_taken(config, profile_name, same, moved)
    # A new login for the identity replaces its model key too.
    for key in same:
        _forget_model_key(target, config["profiles"][key])
    account = _account(target, profile)
    profile["storage"] = keep(account, value, _token_path(account), {"version": 1, "origin": target, "token": value},
                              insecure=insecure_storage)
    for key in same:
        del config["profiles"][key]
    config["profiles"][profile_name] = profile
    if config.get("current") in same or config.get("current") not in config["profiles"]:
        config["current"] = profile_name
    acting = config.get("acting") if isinstance(config.get("acting"), dict) else {}
    if agent or acting.get(target) in same:
        # A newly connected agent acts here until the person is chosen again; a renamed choice keeps its new name.
        acting.pop(target, None)
        if not agent:
            acting[target] = profile_name
        config["acting"] = acting
    atomic_write(config_root() / "config.json", config)
    if profile["storage"] == "keychain":
        _token_path(account).unlink(missing_ok=True)
    else:
        # A login this config kept in the keychain before stays there no longer, wherever this shell reaches it.
        _delete_keychain_item(account, kept=in_keychain, strict=False)
    if moved is not None and not name:
        return _replace(moved, profile_name, current=False)
    return {"profile": profile_name, "current": config["current"], "storage": profile["storage"]}


def has_login(target: str, agent: str | None = None) -> bool:
    """Whether a saved profile holds a credential for this Sunport: any, or the connected `agent`'s."""
    target, wanted = origin(target), _agent_key({"agent": agent})
    return any(isinstance(profile, dict) and profile.get("origin") == target
               and (wanted is None or _agent_key(profile) == wanted)
               for profile in read_config()["profiles"].values())


def profile_for(target: str, agent: str | None = None) -> str | None:
    """The profile keeping one identity's credential for the Sunport, the connected `agent`'s or else the person's,
    if this computer has one."""
    target, wanted = origin(target), _agent_key({"agent": agent})
    return next((key for key, profile in read_config()["profiles"].items() if isinstance(profile, dict)
                 and profile.get("origin") == target and _agent_key(profile) == wanted), None)


def current_agent() -> str | None:
    """The profile of the one agent this computer connects to the current Sunport, read from the config alone (no
    OPENORANGE_API_URL, injected or run credential); None where it connects none there, or several."""
    config = read_config()
    current = config.get("current")
    if not isinstance(current, str) or not current:
        return None
    profile = config["profiles"].get(current)
    target = origin(profile["origin"] if isinstance(profile, dict) else current)
    agents = [key for key, saved in config["profiles"].items()
              if isinstance(saved, dict) and saved.get("origin") == target and _agent_key(saved)]
    return agents[0] if len(agents) == 1 else None


def agent_profile(name: str | None) -> bool:
    """Whether the saved profile `name` keeps a connected agent's login, not a person's."""
    profile = read_config()["profiles"].get(name) if name else None
    return isinstance(profile, dict) and _agent_key(profile) is not None


def process_agent() -> bool:
    """Whether the runtime that started this process chose the agent it acts as: by its key file (OpenOrange for Mac,
    oo serve --token-file), or by a connected agent's profile in OPENORANGE_API_URL (oo serve). A pin to a person's
    login or to an address chooses no agent."""
    return bool(os.environ.get("OPENORANGE_API_TOKEN_FILE")) or agent_profile(os.environ.get("OPENORANGE_API_URL"))


def write_token_file(path: Path, target: str, value: str) -> None:
    """Keep a credential in the file a person named with --token-file, as later commands read it with that option."""
    try:
        atomic_write(path, {"version": 1, "origin": origin(target), "token": token(value)}, own_directory=False)
    except OSError:
        raise CliError("credential_unavailable", "Cannot write the credential file; check its folder exists.") from None


def save_model_key(credential: Credential, key: str, base_url: str | None) -> None:
    """Keep a model key of one's own (a connected agent's or a person's) where its sign-in is kept; the profile records
    only the address."""
    key = token(key)
    config = read_config()
    profile = config["profiles"].get(credential.profile) if credential.profile else None
    if not isinstance(profile, dict):
        raise CliError("login_required", "Connect this computer to the Sunport first.")
    account = _account(credential.origin, profile)
    if profile.get("storage") == "file":
        atomic_write(_model_key_path(account), {"version": 1, "origin": credential.origin, "key": key})
    else:
        Keychain().set(_model_account(account), key)
    profile["models"] = {"base_url": base_url}
    atomic_write(config_root() / "config.json", config)


def model_key(credential: Credential) -> tuple[str, str | None]:
    """This sign-in's own model key for this Sunport and the address it works at."""
    profile = read_config()["profiles"].get(credential.profile) if credential.profile else None
    if not isinstance(profile, dict) or not isinstance(profile.get("models"), dict):
        raise CliError("model_key_missing", "This computer has no model key for the Sunport; run oo models key.")
    account = _account(credential.origin, profile)
    if profile.get("storage") == "file":
        try:
            key = json.loads(protected_read(_model_key_path(account))).get("key")
        except (ValueError, AttributeError):
            raise CliError("invalid_credential_file", "The model key file is not valid.") from None
    else:
        key = Keychain().get(_model_account(account))
    base_url = profile["models"].get("base_url")
    return token(key), base_url if isinstance(base_url, str) else None


def use(name: str) -> dict:
    """Save the default profile. A shell may still have its own choice. A Sunport's address is the person's login there,
    also once that has a name."""
    config = read_config()
    if name not in config["profiles"] and _address(name):
        name = profile_for(name) or name
    profile = config["profiles"].get(name)
    if not isinstance(profile, dict):
        raise CliError("profile_not_found", "No saved login has that name; oo auth use lists them.")
    target = origin(profile["origin"])
    config["current"] = name
    # A choice of who acts on the Sunport, as --sunport NAME is for one command: the person, where an agent is too.
    config.setdefault("acting", {})[target] = name
    atomic_write(config_root() / "config.json", config)
    if os.environ.get("OPENORANGE_API_URL") and sys.stderr.isatty() and not managed.injected():
        # Compare the next command's selection without opening a keychain or printing the shell's value.
        try:
            selected, pinned, _ = _selection(None, config)
        except (CliError, KeyError):
            pass  # An invalid shell setting selects no profile. The saved change still succeeded.
        else:
            if selected != target or pinned != name:
                print("Saved the default profile. OPENORANGE_API_URL still selects a different Sunport or profile "
                      "in this shell. Run oo auth status to check.", file=sys.stderr)
    return {**sunport_keys(target), "current": name, **({"agent": profile["agent"]} if _agent_key(profile) else {})}


def supersede(refused: str, name: str, *, moved: bool) -> dict:
    """Make the login just saved as `name` current in place of the current profile `refused`, which its Sunport no
    longer takes; and with `moved` (refused is the person's login to this Sunport at its old address), give it
    refused's name and forget refused, as save replaces an identity's earlier login. Returns save's answer for it."""
    config = read_config()
    if moved and isinstance(config["profiles"].get(refused), dict):
        return _replace(refused, name, current=True)
    config["current"] = name
    atomic_write(config_root() / "config.json", config)
    return {"profile": name, "current": name, "storage": config["profiles"][name]["storage"]}


def _replace(old: str, name: str, *, current: bool) -> dict:
    """Give the login just saved as `name` the name of the person's login `old` at their Sunport's old address, and
    forget old, as save replaces an identity's earlier login; with `current`, or where it was current, it is current.
    Returns save's answer for it."""
    config = read_config()
    profiles = config["profiles"]
    replaced = profiles[old]
    profiles[old] = profiles.pop(name)
    # A choice of who acts at the new address keeps its new name; at the old one no login of the person's is left.
    acting = config.get("acting") if isinstance(config.get("acting"), dict) else {}
    config["acting"] = {key: old if value == name else value for key, value in acting.items() if value != old}
    if current or config.get("current") == name:
        config["current"] = old
    atomic_write(config_root() / "config.json", config)
    # The old address may no longer take it, so a keychain this shell doesn't reach may keep it.
    account = _account(origin(replaced["origin"]), replaced)
    for item in (account, _model_account(account)):
        _delete_keychain_item(item, kept=replaced.get("storage") == "keychain", strict=False)
    _token_path(account).unlink(missing_ok=True)
    _model_key_path(account).unlink(missing_ok=True)
    return {"profile": old, "current": config["current"], "storage": profiles[old]["storage"]}


def profiles() -> dict:
    """The saved logins, by profile name, and the current one."""
    config = read_config()
    return {"current": config.get("current"), "profiles": [
        {"name": key, **sunport_keys(profile.get("origin")), "agent": profile.get("agent"), "storage": profile.get("storage")}
        for key, profile in config["profiles"].items() if isinstance(profile, dict)]}


def forget(name: str | None) -> str | None:
    """Remove a saved profile and its secrets; returns the profile current afterwards, if any."""
    config = read_config()
    profiles = config["profiles"]
    profile = profiles.get(name) if name else None
    if isinstance(profile, dict):
        target = origin(profile["origin"])
        account = _account(target, profile)
        _forget_model_key(target, profile)
        _delete_keychain_item(account, kept=profile.get("storage") == "keychain")
        del profiles[name]
        _token_path(account).unlink(missing_ok=True)
    if config.get("current") not in profiles:
        config["current"] = next(iter(profiles), None)
    if isinstance(config.get("acting"), dict):
        config["acting"] = {key: value for key, value in config["acting"].items() if value in profiles}
    atomic_write(config_root() / "config.json", config)
    return config["current"]
