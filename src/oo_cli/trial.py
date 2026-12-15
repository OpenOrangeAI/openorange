"""Start a prepared guest trial, with a saved secret for retry recovery."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import secrets
import stat

from . import auth, credentials, old_names, portable
from .errors import CliError
from .keychain import Keychain
from .pow import pow_header
from . import managed


@contextmanager
def start_lock():
    root = credentials.config_root()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or not portable.private(info):
        raise CliError("unsafe_config_directory", "The CLI configuration directory must be owned by you with mode 0700.")
    descriptor = os.open(root / "trial.lock", os.O_CREAT | os.O_RDWR | portable.NOFOLLOW | portable.NONBLOCK, 0o600)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or not portable.private(info):
            raise CliError("unsafe_config_directory", "The trial lock must be a private regular file.")
        try:
            portable.lock(descriptor, wait=False)
        except BlockingIOError:
            raise CliError("trial_start_in_progress", "Another oo start is connecting. Wait for it, then retry.") from None
        yield
    finally:
        os.close(descriptor)


def guest_secret(app: str, insecure_storage: bool, *, existing: bool = False) -> str:
    config = credentials.read_config()
    trials = config.setdefault("trials", {})
    if not isinstance(trials, dict):
        raise CliError("invalid_config", "The saved trial configuration is invalid.")
    account = app + "#trial"
    path = credentials.config_root() / "credentials" / (hashlib.sha256(account.encode()).hexdigest() + ".trial.json")
    saved = trials.get(app)
    if existing and not saved:
        raise CliError("trial_connection_required", "Start a trial with oo start before claiming it.")
    if saved:
        if saved == "keychain":
            value = Keychain().get(account)
        elif saved == "file":
            try:
                value = json.loads(credentials.protected_read(path))["token"]
            except (ValueError, KeyError, TypeError):
                raise CliError("invalid_config", "The saved trial credential is invalid.") from None
        else:
            raise CliError("invalid_config", "Unknown trial credential storage.")
    else:
        value = "oo_trial_" + secrets.token_hex(32)
        trials[app] = credentials.keep(account, value, path, {"token": value}, insecure=insecure_storage)
        # A real write/read preflight happens before allocating any Sunport.
        if trials[app] == "keychain" and Keychain().get(account) != value:
            raise CliError("keychain_unavailable", "The credential store could not retain the trial login.")
        credentials.atomic_write(credentials.config_root() / "config.json", config)
    if not isinstance(value, str) or not re.fullmatch(r"oo_trial_[a-f0-9]{64}", value):
        raise CliError("invalid_config", "The saved trial credential is invalid.")
    return value


def run(args) -> int:
    if getattr(args, "sunport", None) or getattr(args, "token_file", None) or managed.injected():
        raise CliError("trial_existing_identity", "Use the connection already supplied to this agent; oo start is for a personal trial.")
    app = credentials.origin(args.app or "https://app.openorange.ai")
    with start_lock():
        config = credentials.read_config()
        # Starting twice never silently replaces a person's active Sunport.
        if config.get("current") or os.environ.get("OPENORANGE_API_URL"):
            current = credentials.resolve()
            auth.request(current.origin, "GET", "/api/v1/auth/me", token=current.token)
            print(json.dumps({**credentials.sunport_keys(current.origin), "connected": True, "reused": True}))
            return 0
        if args.name and args.name in config["profiles"]:
            raise CliError("profile_exists", "This profile already exists. Use it or choose another name.")
        secret = guest_secret(app, args.insecure_storage)
        # The app's bot check, as for a claim's email code: a solved challenge with each start.
        bot_check = pow_header(auth.request(app, "GET", "/api/pow"))
        response = auth.request(app, "POST", "/api/trial/start", token=secret, sensitive=secret, headers=(bot_check,))
        try:
            target = credentials.origin(old_names.read(response, "sunport"))
            value = credentials.token(response.get("access_token"))
            agent = response.get("agent_id")
            expires = response.get("expires_at")
            expiry = datetime.fromisoformat(expires.replace("Z", "+00:00"))
            lifetime = (expiry - datetime.now(timezone.utc)).total_seconds()
            if response.get("trial") is not True or not isinstance(agent, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", agent) \
                    or not 0 < lifetime <= 4 * 86400 or value == secret:
                raise ValueError
        except (CliError, ValueError, TypeError, AttributeError):
            raise CliError("invalid_trial_response", "The trial service returned an invalid connection.") from None
        if credentials.has_login(target):
            raise CliError("profile_exists", "A connection to this Sunport already exists.")
        auth.request(target, "GET", "/api/v1/auth/me", token=value)
        config = credentials.read_config()
        config.setdefault("trial_connections", {})[target] = {"app": app, "agent_id": agent, "expires_at": expires}
        credentials.atomic_write(credentials.config_root() / "config.json", config)
        credentials.save(target, value, insecure_storage=args.insecure_storage, name=args.name)
        print(json.dumps({**credentials.sunport_keys(target), "agent_id": agent, "trial": True, "expires_at": expires, "connected": True}))
        return 0
