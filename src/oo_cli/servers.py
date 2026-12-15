"""Servers a connected agent asks for: a clean Debian VM of its own in the Sunport.

An administrator approves or declines each request in the Sunport's Compute page. The VM gets the
agent's own public SSH key, which has root on it, and takes SSH only from the addresses the agent
gives and from the Sunport. How a request ended reaches the agent's inbox (oo inbox).
"""

from __future__ import annotations

import ipaddress
from pathlib import Path
import re

from . import auth, transport
from .display import dumps
from .errors import CliError

PATH = "/api/v1/agents/me/server-requests"
# What the Sunport answers, with a sentence of its own, while it can't name the sizes it offers, or for one it doesn't
# offer: printed as that, not as an HTTP error.
SIZE_ANSWERS = {"vm_inventory_loading", "vm_inventory_unavailable", "server_size_unavailable"}
# The public keys oo looks for when --ssh-key is left out, in this order.
DEFAULT_KEYS = ("id_ed25519.pub", "id_ecdsa.pub", "id_rsa.pub")
PUBLIC_KEY = re.compile(r"(?:ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(?:256|384|521)) [A-Za-z0-9+/]+={0,3}(?: [^\r\n]+)?")


def public_key(path: str | None) -> str:
    """The agent's own public key, from --ssh-key or the usual file. A private key never leaves this computer."""
    candidates = [Path(path).expanduser()] if path else [Path.home() / ".ssh" / name for name in DEFAULT_KEYS]
    for candidate in candidates:
        try:
            if not candidate.is_file() or candidate.stat().st_size > 16 * 1024:
                continue
            text = candidate.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            continue
        if "PRIVATE KEY" in text:
            raise CliError("private_key_refused", f"{candidate} holds a private key: give the public one (.pub). "
                                                  "Nothing was sent.")
        if PUBLIC_KEY.fullmatch(text):
            return text
        if path:
            raise CliError("invalid_ssh_key", f"{candidate} is not one OpenSSH public key.")
    raise CliError("ssh_key_required", "Give your public SSH key with --ssh-key, such as ~/.ssh/id_ed25519.pub: "
                                       "it gets root on the server.")


def addresses(values: list[str]) -> list[str]:
    try:
        return [str(ipaddress.IPv4Address(value)) for value in values]
    except ValueError:
        raise CliError("invalid_arguments", "--ssh-from takes public IPv4 addresses, such as 203.0.113.7.") from None


def run(args, credential) -> int:
    try:
        if args.servers_command == "list":
            result = auth.request(credential.origin, "GET", PATH, token=credential.token)
        else:
            if not 1 <= len(args.ssh_from) <= 8:
                raise CliError("invalid_arguments", "Give one to eight --ssh-from addresses.")
            body = {"purpose": args.purpose, "ssh_public_key": public_key(args.ssh_key), "ssh_from": addresses(args.ssh_from),
                    **({"size": args.size} if args.size else {}), **({"name": args.name} if args.name else {})}
            result = auth.request(credential.origin, "POST", PATH, token=credential.token, body=body,
                                  sensitive=credential.token)
    except transport.RequestFailure as exc:
        # These routes answer 404 for nothing else: the Sunport doesn't have them yet.
        if exc.code == "api_not_found":
            raise CliError("server_requests_unavailable", "This Sunport takes server requests from agents only after "
                                                          "its next update; until then its administrator makes one.") from None
        # A Sunport without VM agents can't make VMs: the Sunport says so, and who can change it.
        body = exc.details.get("body")
        if isinstance(body, dict) and body.get("error") == "vm_permission_missing":
            raise CliError("vm_permission_missing", str(body.get("message") or "This Sunport has no permission to "
                                                    "make VMs. An administrator must turn on VM agents for it.")) from None
        if isinstance(body, dict) and body.get("error") in SIZE_ANSWERS and isinstance(body.get("message"), str):
            raise transport.RequestFailure(body["error"], details={"status": exc.details.get("status"),
                                                                   "message": body["message"]}) from None
        raise
    print(dumps(result))
    return 0
