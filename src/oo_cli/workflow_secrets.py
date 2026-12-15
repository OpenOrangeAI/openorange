"""Local secrets are distinct from profile credentials and from agent secrets."""

from __future__ import annotations

from base64 import b64decode, b64encode
from hashlib import sha256
import json
import os
import sys

from . import credentials
from .errors import CliError
from .keychain import Keychain
from .workflow_catalog import private_dir, root
from .workflow_model import ENV_NAME, require
from .workflows import print_json


def location(name):
    require(ENV_NAME.fullmatch(name), "Use a secret name such as SERVICE_TOKEN.")
    return root() / "secrets" / (name + ".json")


def account(name):
    # Separate workflow names from sign-in profiles and keep isolated CLI configurations isolated in the keychain too.
    scope = sha256(str(root().resolve()).encode("utf-8")).hexdigest()[:16]
    return f"workflow:{scope}:{name}"


def get(name):
    if value := os.environ.get(name):
        return value
    path = location(name)
    if not path.exists():
        return None
    entry = json.loads(credentials.protected_read(path))
    if not entry.get("keychain"):
        return b64decode(entry["value"]).decode("utf-8")
    try:
        return Keychain().get(account(name))
    except CliError as exc:
        if exc.result["error"]["code"] != "keychain_item_missing":
            raise
        return None


def run(args):
    command = args.secret_command
    if command == "list":
        print_json([path.stem for path in sorted((root() / "secrets").glob("*.json"))])
        return 0
    path = location(args.name)
    if command == "set":
        # Linux secret-tool reads at most 8 KiB from its input pipe.
        limit = 8192
        value = sys.stdin.read(limit + 2).removesuffix("\n")
        require(value and len(value.encode("utf-8")) <= limit, "Read a non-empty secret of at most 8 KiB from stdin.")
        private_dir(credentials.config_root())
        private_dir(root())
        private_dir(path.parent)
        try:
            Keychain().set(account(args.name), value)
            entry = {"keychain": True}
        except CliError as exc:
            if exc.result["error"]["code"] != "keychain_unreachable":
                raise
            # Don't shadow a keychain item when the shell cannot reach it. It may still exist.
            if path.exists() and json.loads(credentials.protected_read(path)).get("keychain"):
                raise
            entry = {"value": b64encode(value.encode("utf-8")).decode("ascii")}
        credentials.atomic_write(path, entry)
        print_json({"secret": args.name, "storage": "keychain" if "keychain" in entry else "file"})
    else:
        if path.exists():
            if json.loads(credentials.protected_read(path)).get("keychain"):
                Keychain().delete(account(args.name))
            path.unlink()
        print_json({"removed": args.name})
    return 0
