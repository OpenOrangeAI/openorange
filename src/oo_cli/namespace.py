"""`oo namespace`: the Sunport's Namespace connections and its advanced Namespace operations.

Each advanced operation is one typed /api/v1/namespace/AREA/OPERATION route on a BYO connection.
The table below mirrors the API's own. The API validates each
request against its operation's schema and checks namespace.read (reads) or namespace.manage (writes) on
the area; nobody chooses a service or RPC here.
"""

from __future__ import annotations

from functools import partial
import json
from pathlib import Path
import sys
from urllib.parse import quote
from uuid import UUID, uuid4

from . import auth, confirm, jobs
from .environments import call, show
from .errors import CliError

# Area: what it is, its reads and its writes.
AREAS = {
    "images": ("devbox images", ("list-images", "inspect-image", "describe-image"),
               ("wire-image", "optimize-image", "expire-image")),
    "templates": ("devbox templates", ("list-templates", "fetch-template"),
                  ("create-template", "update-template", "expire-template")),
    "features": ("composable devbox features", ("list-composable-features",),
                 ("register-composable-feature", "remove-composable-feature")),
    "defaults": ("the Sunport's devbox defaults", ("fetch-defaults",), ("update-defaults",)),
    "integrations": ("Git repositories for devboxes", (), ("create-repository",)),
    "egress": ("egress policies", ("get-egress-policy", "list-egress-policies"),
               ("create-egress-policy", "update-egress-policy")),
    "registry": ("the container registry: images, tags, sharing and expiry",
                 ("list-repositories", "list-images", "list-tags", "list-tag-versions", "get-image", "list-shared-images",
                  "get-default-policy", "get-repository-policy"),
                 ("share-image", "unshare-image", "update-image-lifetime", "update-default-policy", "update-repository-policy")),
    "storage": ("cache and persistent volumes and their snapshots",
                ("get-cache-volume", "list-cache-volumes", "get-volume-tag-summary", "list-volume-tag-summaries",
                 "list-persistent-volumes", "describe-persistent-volume", "list-persistent-volume-snapshots"),
                ("destroy-cache-volume", "destroy-persistent-volumes", "destroy-persistent-volume-snapshot")),
    "caches": ("Bazel, Gradle and HTTP build caches", ("get-bazel-cache", "gradle-get-access-policy", "http-get-access-policy"),
               ("ensure-bazel-cache", "gradle-ensure-gradle-cache", "http-ensure-http-cache")),
    "builders": ("remote builders and their builds",
                 ("list-builds", "get-build-record", "get-builder-usage", "get-builder-configuration"), ("ensure-build-instance",)),
    "artifacts": ("stored artifacts", ("list-artifacts", "list-namespaces", "resolve-artifact"),
                  ("expire-artifact", "extend-artifact")),
    "audit": ("the Sunport's audit log", ("list-entries",), ()),
    "usage": ("usage and concurrency",
              ("get-usage", "get-volume-usage", "get-artifact-usage", "get-usage-time-series", "get-concurrency"), ()),
    "tests": ("test runs, their results and logs", ("get-test-run", "list-test-runs", "list-test-results", "stream-test-logs"), ()),
    "vault": ("vault secrets, metadata only", ("list-objects", "describe-object"), ("create-object", "update-object", "delete-object")),
    "observability": ("Sunport logs, egress and metrics",
                      ("fetch-instance-logs", "stream-instance-logs", "fetch-instance-egress", "get-instance-metrics"), ()),
}


def add_parsers(groups, connection) -> None:
    namespace = groups.add_parser("namespace", parents=[connection], help="your Namespace account: connections and advanced operations",
                                  description=(
        "Connect this Sunport to your own Namespace account, and use its advanced operations: images, templates, "
        "registry, caches, vault metadata and the other areas below.\n\n"
        "A connection keeps a Namespace revokable token (nsc token create), encrypted in the Sunport and never "
        "shown again. oo reads it from a file or stdin, never from its arguments. Connecting and disconnecting need "
        "environments.manage, and a connection disconnects only once its environments are all cleaned up.\n\n"
        "An area command runs one operation on a BYO connection: a read needs namespace.read on the area, a write "
        "namespace.manage. Give its request as key=value inputs or --json @FILE; oo api route GET "
        "/api/v1/namespace/AREA/OPERATION shows the request's fields. Answers never carry Vault values or the "
        "Sunport's credentials."), epilog=(
        "examples:\n"
        "  oo namespace connection list\n"
        "  oo namespace connection connect namespace-token.txt\n"
        "  oo namespace console\n"
        "  oo namespace images list-images --connection CONNECTION_ID\n"
        "  oo namespace caches get-bazel-cache --connection CONNECTION_ID key=compile\n"
        "  oo namespace egress create-egress-policy --connection CONNECTION_ID --json @policy.json"))
    commands = namespace.add_subparsers(dest="namespace_command")
    connections = commands.add_parser("connection", parents=[connection], help="list, add or remove connections to Namespace accounts",
                                      epilog="examples:\n  oo namespace connection list\n  oo namespace connection connect namespace-token.txt")
    connection_commands = connections.add_subparsers(dest="connection_command")
    connection_commands.add_parser("list", parents=[connection], help="list this Sunport's Namespace connections")
    _connection_id(connection_commands.add_parser("show", parents=[connection], help="show one connection: its account, status and limits"))
    connect = connection_commands.add_parser("connect", parents=[connection], help="connect a Namespace account with its token")
    connect.add_argument("token_path", metavar="FILE", help="a file holding the Namespace token, or - for stdin")
    replace = connection_commands.add_parser("replace-token", parents=[connection],
                                             help="give a connection a new token for the same Namespace account, e.g. after expiry")
    _connection_id(replace)
    replace.add_argument("token_path", metavar="FILE", help="a file holding the new Namespace token, or - for stdin")
    disconnect = connection_commands.add_parser("disconnect", parents=[connection], help="disconnect one and delete its token")
    _connection_id(disconnect)
    confirm.risky(disconnect, "Disconnect the Namespace connection {connection_id} and delete its token?")
    console = commands.add_parser("console", parents=[connection], help="print the link to your Namespace workspace's console",
                                  description="Print the link to the Namespace console of a BYO connection's workspace. A "
                                              "managed connection has none: OpenOrange runs that account.",
                                  epilog="examples:\n  oo namespace console\n  oo namespace console CONNECTION_ID")
    console.add_argument("connection_id", nargs="?", metavar="CONNECTION_ID",
                         help="connection ID from oo namespace connection list (default the only active BYO connection)")

    # The wider column keeps the longest operation names on one line with their help.
    formatter = partial(namespace.formatter_class, max_help_position=40)
    for area, (about, reads, writes) in AREAS.items():
        group = commands.add_parser(area, parents=[connection], help=about, formatter_class=formatter, description=(
            f"Advanced Namespace operations on {about}. Reads need namespace.read on namespace/{area}, writes "
            f"namespace.manage. oo api route shows each operation's request fields."),
            epilog=f"examples:\n  oo namespace {area} {(reads or writes)[0]} --connection CONNECTION_ID")
        operations = group.add_subparsers(dest="area_operation")
        for name in (*reads, *writes):
            write = name in writes
            operation = operations.add_parser(name, parents=[connection], help=name.replace("-", " ") + (" (write)" if write else ""))
            operation.add_argument("--connection", required=True, metavar="CONNECTION_ID", dest="connection_id",
                                   help="connection ID from oo namespace connection list")
            operation.add_argument("params", nargs="*", metavar="key=value", help="a request field; a value is JSON if it parses, text otherwise")
            operation.add_argument("--json", dest="json_source", metavar="@FILE|@-", help="the request as a JSON object")
            if write:
                operation.add_argument("--operation-id", type=lambda value: str(UUID(value)), metavar="UUID",
                                       help="repeat a write whose outcome is unknown under its operationId")


def _connection_id(parser) -> None:
    parser.add_argument("connection_id", metavar="CONNECTION_ID", help="connection ID from oo namespace connection list")


def run(args, credential) -> int:
    command = args.namespace_command
    if command == "connection":
        return _connections(args, credential)
    if command == "console":
        return _console(args, credential)
    path = f"/namespace/{command}/{args.area_operation}"
    request = jobs.parameters(args.params, args.json_source)
    if args.area_operation in AREAS[command][2]:
        return show(call(credential, "POST", path, body={
            "connectionId": args.connection_id, "operationId": args.operation_id or str(uuid4()), "request": request}))
    return show(call(credential, "GET", path, query=(f"connectionId={args.connection_id}",
                                                      f"request={json.dumps(request, separators=(',', ':'))}")))


def _listed(credential, connection_id: str | None) -> dict:
    """The named connection, or with none named the only active BYO one, from the connections the API lists."""
    connections = call(credential, "GET", "/environment-connections").get("connections") or []
    found = [item for item in connections if item.get("id") == connection_id] if connection_id else \
        [item for item in connections if item.get("mode") == "byo" and item.get("status") == "active"]
    if len(found) != 1:
        raise CliError("connection_not_found", "No such connection here; oo namespace connection list shows them."
                       if connection_id else "Name the connection; oo namespace connection list shows them.")
    return found[0]


def _console(args, credential) -> int:
    connection = _listed(credential, args.connection_id)
    if connection.get("mode") != "byo":
        raise CliError("managed_operation_disabled", "A managed connection has no Namespace console; OpenOrange runs that account.")
    # Namespace's dashboard links are https://cloud.namespace.so/TENANT/..., and a connection's account is its tenant.
    return show({"connectionId": connection["id"],
                 "consoleUrl": "https://cloud.namespace.so/" + quote(str(connection.get("providerAccountId")), safe="")})


def _connections(args, credential) -> int:
    command = args.connection_command
    if command == "list":
        return show(call(credential, "GET", "/environment-connections"))
    if command == "show":
        return show({"connection": _listed(credential, args.connection_id)})
    if command == "disconnect":
        return show(call(credential, "DELETE", "/environment-connections/" + quote(args.connection_id, safe="")))
    if args.token_path == "-":
        token = sys.stdin.read(8193)
    else:
        with Path(args.token_path).open() as handle:
            token = handle.read(8193)
    token = token.strip()
    if not token:
        raise CliError("invalid_arguments", "The token file is empty; make a token with nsc token create.")
    if command == "replace-token":
        return show(auth.request(credential.origin, "PUT", "/api/v1/environment-connections/" + quote(args.connection_id, safe="") + "/token",
                                 token=credential.token, body={"token": token}, sensitive=token))
    return show(auth.request(credential.origin, "POST", "/api/v1/environment-connections", token=credential.token,
                             body={"mode": "byo", "token": token}, sensitive=token))
