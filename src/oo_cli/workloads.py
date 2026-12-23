"""Agent trust between Sunports and other services, using Workload Authorization Grants."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from urllib.parse import quote

from . import confirm, transport
from .api_access import Client
from .display import dumps
from .errors import CliError


def add_parsers(groups, connection) -> None:
    group = groups.add_parser("workloads", parents=[connection], help="agent trust between Sunports and other services",
                              description="Administrators with agents.create choose where agents may connect and which "
                                          "outside agents to accept. Verify each public identity with its administrator "
                                          "through a separate channel. Only the agent itself can request a grant.",
                              epilog="examples:\n  oo workloads list\n  oo workloads provider --output receiver.json")
    commands = group.add_subparsers(dest="workloads_command")
    commands.add_parser("list", parents=[connection], help="show public identities and connections visible with agents.read",
                        description="Show public identities, connections and agents visible with agents.read. "
                                    "Use canReceive to choose recipients for an outside agent, and levels for how far "
                                    "each can work for it: read or full_access. Both apply only to incoming "
                                    "questions. Each binding's recipients show the level it has on each agent now, "
                                    "and chat: false where it holds full access but may not ask that agent.")
    provider = commands.add_parser("provider", parents=[connection], help="show this Sunport's public identity")
    provider.add_argument("--output", metavar="FILE", help="save its public JSON in a new file for the sending Sunport")
    fingerprints = commands.add_parser("fingerprints", help="check public key fingerprints locally before importing",
                                       description="Show SHA-256 fingerprints of RS256 and ES256 verification keys in file order. "
                                                   "This works offline without signing in. Compare every fingerprint with the "
                                                   "issuer's administrator through a separate channel.")
    fingerprints.add_argument("file", metavar="FILE", help="public Sunport identity, agent identity or JSON Web Key Set")

    allow = commands.add_parser("allow", parents=[connection], help="allow one agent to connect to a destination",
                                description="You need agents.read and agents.update for this agent. "
                                            "Choose --peer for another Sunport or --audience for an external service. "
                                            "Give the agent identity to the destination's administrator for approval.")
    allow.add_argument("agent_id", metavar="AGENT_ID", help="local agent ID from oo workloads list")
    destination = allow.add_mutually_exclusive_group(required=True)
    destination.add_argument("--peer", metavar="FILE", help="the receiving Sunport's public JSON from oo workloads provider")
    destination.add_argument("--audience", metavar="URL", help="an external authorization server's HTTPS issuer URL")
    allow.add_argument("--output", metavar="FILE", help="save just the agent's public identity in a new JSON file")

    bind = commands.add_parser("bind", parents=[connection], help="connect an outside agent by its verified public identity",
                               description="Connect an outside agent by its verified public identity. You must be able "
                                           "to delegate agents.read and agents.chat for each agent it can ask. "
                                           "Choose active agents on this Sunport with Files set to Shared. "
                                           "At read, the default, an agent reads its own files and notes to answer, "
                                           "never a dot file or folder, and searches the web and OpenOrange docs (a "
                                           "Claude Code agent reads only its files). It runs no other commands, "
                                           "changes nothing and uses none of its keys or accounts. "
                                           "Keep secrets out of its files. With --full-access an agent can do "
                                           "everything for the outside agent that it does for you: run commands, "
                                           "change its files and notes, and use its accounts.")
    bind.add_argument("name", metavar="NAME", help="name for this agent on your Sunport")
    bind.add_argument("--identity", metavar="FILE", required=True, help="public identity JSON from the sending administrator")
    bind.add_argument("--agent", metavar="AGENT_ID", action="append", default=[],
                      help="choose an ID with read among its levels in oo workloads list. "
                           "Repeat to allow more. Omit to allow none.")
    bind.add_argument("--full-access", metavar="AGENT_ID", action="append", default=[],
                      help="let it work with full access on this agent, which has full_access among its levels. Needs "
                           "permission to delegate agents.full_access on it. Repeat to allow more.")
    rotate = commands.add_parser("rotate", parents=[connection], help="replace an issuer's public keys across all tenants",
                                 description="Replace public keys for all incoming agents across all tenants of one issuer. "
                                             "This immediately invalidates all their existing access tokens. You need "
                                             "agents.update and permission to delegate access for every affected agent.")
    rotate.add_argument("id", metavar="BINDING_ID", help="ID of any binding for this issuer from oo workloads list")
    rotate.add_argument("--jwks", metavar="FILE", required=True,
                        help="verified public JSON Web Key Set or matching Sunport identity from oo workloads provider")
    confirm.risky(rotate, "Replace keys for all incoming agents across all tenants of binding {id}'s issuer? "
                          "This immediately invalidates all their existing access tokens.")
    revoke = commands.add_parser("revoke", parents=[connection], help="stop new grants for a destination with agents.update")
    revoke.add_argument("id", metavar="AUDIENCE_ID", help="audience ID from oo workloads list")
    confirm.risky(revoke, "Revoke destination {id}? Existing credentials may work until they expire.")
    disconnect = commands.add_parser("disconnect", parents=[connection], help="disconnect an incoming agent with agents.delete")
    disconnect.add_argument("id", metavar="BINDING_ID", help="binding ID from oo workloads list")
    confirm.risky(disconnect, "Disconnect binding {id} and end its access to shared items?")

    grant = commands.add_parser("grant", parents=[connection], help="save a grant using the approved agent's own API key",
                                description="Save a grant for an approved external service using the agent's own API key. "
                                            "Personal keys and temporary keys for managed chats or tasks cannot request grants.")
    grant.add_argument("audience", metavar="URL", help="authorization server URL approved with oo workloads allow --audience")
    grant.add_argument("--output", required=True, metavar="FILE", help="save the short-lived JWT in a new private file")


def _verification_key(key: dict) -> dict | None:
    # Even an unsupported entry must be public before the file leaves this computer.
    if key.get("kty") == "oct" or {"d", "p", "q", "dp", "dq", "qi", "oth", "k", "priv"} & key.keys():
        raise CliError("private_key_refused", "Use only public keys. Nothing was sent.")
    if key.get("use", "sig") != "sig" or key.get("key_ops", ["verify"]) != ["verify"]:
        return None
    if "kid" in key and (not isinstance(key["kid"], str) or not key["kid"] or "\0" in key["kid"]):
        return None
    if key.get("kty") == "RSA" and key.get("alg", "RS256") == "RS256":
        parts = ("n", "e")
    elif key.get("kty") == "EC" and key.get("crv") == "P-256" and key.get("alg", "ES256") == "ES256":
        parts = ("crv", "x", "y")
    else:
        return None
    if not all(isinstance(key.get(name), str) and re.fullmatch(r"[A-Za-z0-9_-]+", key[name]) for name in parts):
        return None
    fields = ("kty", *parts, "kid", "alg", "use", "key_ops")
    return {name: key[name] for name in fields if name in key}


def _public(path: str, command: str) -> dict:
    value = transport.read_json("@" + path)
    if not isinstance(value, dict):
        raise CliError("invalid_workload", "Expected public JSON with a key set.")
    if command in ("rotate", "fingerprints") and set(value) == {"keys"}:
        value = {"jwks": value}
    elif command in ("bind", "fingerprints") and "subject" in value:
        if set(value) - {"issuer", "subject", "nickname", "tenant", "jwks"} or "issuer" not in value:
            raise CliError("invalid_workload", "Use the public agent identity from the sending administrator.")
    elif command == "bind" or set(value) != {"issuer", "jwks"}:
        raise CliError("invalid_workload", "Expected a public identity or key set for this command.")
    jwks = value.get("jwks")
    keys = jwks.get("keys") if isinstance(jwks, dict) else None
    if not isinstance(keys, list) or set(jwks) != {"keys"} or not all(isinstance(key, dict) for key in keys):
        raise CliError("invalid_workload", "Expected public JSON with a key set.")
    selected = [public for key in keys if (public := _verification_key(key))]
    if not selected:
        raise CliError("invalid_workload", "Include a public verification key for RS256 or ES256.")
    if len(selected) > 1 and len({key["kid"] for key in selected if "kid" in key}) != len(selected):
        raise CliError("invalid_workload", "Give each verification key a distinct kid.")
    jwks["keys"] = selected
    return value


def fingerprints(path: str) -> int:
    prints = []
    for key in _public(path, "fingerprints")["jwks"]["keys"]:
        # RFC 7638 thumbprints exclude optional fields such as the key ID and algorithm.
        material = {name: key[name] for name in ("kty", "n", "e", "crv", "x", "y") if name in key}
        canonical = json.dumps(material, sort_keys=True, separators=(",", ":")).encode()
        prints.append(base64.urlsafe_b64encode(hashlib.sha256(canonical).digest()).decode().rstrip("="))
    print(dumps({"sha256": prints}))
    return 0


def _request(client: Client, args) -> dict:
    command = args.workloads_command
    if command == "list":
        return client.call("GET", "/workloads")
    if command == "provider":
        provider = client.call("GET", "/workloads").get("provider")
        if not provider:
            raise CliError("workload_unavailable", "This Sunport needs a public HTTPS address.")
        return provider
    if command == "allow":
        body = {"agentId": args.agent_id, "sunport": args.peer is not None, "audience": args.audience}
        if args.peer is not None:
            peer = _public(args.peer, command)
            issuer = peer.get("issuer")
            if not isinstance(issuer, str) or not issuer.endswith("/api/v1/oidc"):
                raise CliError("invalid_workload", "Use the receiving Sunport's identity from oo workloads provider.")
            body.update(peer=peer, audience=issuer.removesuffix("/api/v1/oidc"))
        return client.call("POST", "/workloads/audiences", body)
    if command == "bind":
        full = {"fullAccess": args.full_access} if args.full_access else {}
        return client.call("POST", "/workloads/bindings",
                           {"name": args.name, "identity": _public(args.identity, command),
                            "agents": list(dict.fromkeys(args.agent + args.full_access)), **full})
    if command == "grant":
        return client.call("POST", "/workloads/grants", {"audience": args.audience})
    row = quote(args.id, safe="")
    if command == "rotate":
        document = _public(args.jwks, command)
        if "issuer" in document:
            bindings = client.call("GET", "/workloads")["bindings"]
            binding = next((entry for entry in bindings if entry["id"] == args.id), None)
            if not binding:
                raise CliError("workload_not_found", "Check the binding ID with oo workloads list.")
            if binding["identity"]["issuer"] != document["issuer"]:
                raise CliError("invalid_workload", "The Sunport identity must match this binding's issuer.")
        return client.call("PUT", f"/workloads/bindings/{row}", {"jwks": document["jwks"]})
    return client.call("DELETE", f"/workloads/audiences/{row}" if command == "revoke" else f"/workloads/bindings/{row}")


def run(args, credential) -> int:
    # Check the destination before creating a connection or issuing a grant.
    output = getattr(args, "output", None)
    target = transport._OutputTarget(output, False) if output is not None else None
    try:
        result = _request(Client(credential), args)
        if args.workloads_command == "grant":
            assertion = result.get("assertion")
            if not isinstance(assertion, str) or not assertion:
                raise CliError("invalid_response", "The Sunport returned no grant.")
            target.write(assertion.encode())
            result = {"output": output, "expires_in": result.get("expires_in")}
        elif target:
            identity = result if args.workloads_command == "provider" else result.get("identity")
            if not isinstance(identity, dict):
                raise CliError("invalid_response", "The Sunport returned no public identity.")
            target.write((dumps(identity) + "\n").encode())
            result = {"output": output, **({"id": result["id"]} if "id" in result else {})}
        if target:
            target.commit()
    except BaseException:
        if target:
            target.abort()
        raise
    print(dumps(result))
    return 0
