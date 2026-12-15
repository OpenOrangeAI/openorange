"""oo vm keys: named SSH public keys that log in to a service VM as root.

Each key is a line of root's authorized_keys whose comment is `oo:NAME`, which the Sunport's hosts.vm-ssh-keys job
lists, adds or removes, as the VM's Connection tab does. It is a VM command, as oo vm exec is: an administrator needs no grant,
and an agent needs root on the VM. Lines OpenOrange didn't add, such as the owner's key, stay as they are. A key logs in
only from addresses the VM's firewall lets reach its port 22 (oo vm firewall).
"""

from __future__ import annotations

import re
import sys

from . import confirm, servers
from .errors import CliError

CAPABILITY = "hosts.vm-ssh-keys"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@-]{0,63}")
ABOUT = ("SSH public keys, each with a name, that log in to a service VM as root: for a person or a tool that works on "
         "the VM directly, such as a deploy pipeline. A key logs in only from addresses its firewall lets reach port 22 "
         "(oo vm firewall allow NAME --port 22 --from ADDRESS). They are a VM command, as oo vm exec is, so an "
         "administrator needs no grant and an agent asks for root on the VM. Keys the Sunport didn't add, such as the "
         "owner's, stay as they are and aren't listed. Adding a name that exists replaces its key; a VM keeps at most 50.")
EXAMPLES = ("examples:\n  oo vm keys list web-1\n  oo vm keys add web-1 alice --key-file alice.pub\n"
            "  cat deploy.pub | oo vm keys add web-1 deploy --key-file -\n  oo vm keys remove web-1 alice")


def add_parser(commands, connection, wait_options) -> None:
    keys = commands.add_parser("keys", parents=[connection], help="named SSH public keys that log in to a service VM as root",
                               description=ABOUT, epilog=EXAMPLES)
    actions = keys.add_subparsers(dest="keys_command")

    def action(name: str, about: str):
        command = actions.add_parser(name, parents=[connection], help=about, description=about)
        command.add_argument("name", help="the service VM's name")
        if name != "list":
            command.add_argument("key_name", metavar="KEY_NAME",
                                 help="the key's name: letters, digits and . _ @ -, from a letter or digit, up to 64")
        command.add_argument("--no-wait", action="store_true", help="print the accepted job instead of following it")
        wait_options(command)
        return command

    action("list", "the VM's named keys, each with its fingerprint and type")
    add = action("add", "add a named key, or replace the key of that name")
    add.add_argument("--key-file", metavar="FILE|-",
                     help="the public key file (.pub), or - for standard input; your own key when left out. A private "
                          "key is refused, and never sent")
    confirm.risky(add, lambda args: f"Let the key {args.key_name} log in to {args.name} as root?")
    remove = action("remove", "remove a named key")
    confirm.risky(remove, lambda args: f"Remove the key {args.key_name} from {args.name}? It can't log in there any more.")


def params(args) -> dict:
    """The hosts.vm-ssh-keys job's parameters: its action, and the key's name and public key as it takes them."""
    action = args.keys_command
    if action == "list":
        return {"vm": args.name, "action": "list"}
    if not NAME.fullmatch(args.key_name):
        raise CliError("invalid_arguments", "A key's name is letters, digits and . _ @ -, from a letter or digit, up to 64.")
    named = {"vm": args.name, "action": action, "name": args.key_name}
    return {**named, "publicKey": _public_key(args.key_file)} if action == "add" else named


def listing(name: str, result: dict) -> dict:
    """The VM's named keys, each with its fingerprint and type, from a finished job; the job as it ended when it failed."""
    job = result.get("job") or {}
    if job.get("status") != "succeeded":
        return result
    return {"name": name, "keys": (job.get("result") or {}).get("keys") or [], "job": job.get("id")}


def _public_key(source: str | None) -> str:
    """The key's type and body: its own comment gives way to the name. A private key never leaves this computer."""
    if source == "-":
        text = sys.stdin.read(16 * 1024).strip()
        if "PRIVATE KEY" in text:
            raise CliError("private_key_refused", "That is a private key: give the public one (.pub). Nothing was sent.")
        if not servers.PUBLIC_KEY.fullmatch(text):
            raise CliError("invalid_arguments", "Give one SSH public key, such as the contents of id_ed25519.pub.")
    else:
        text = servers.public_key(source)
    return " ".join(text.split(" ")[:2])
