"""Live versioned API route discovery. Metadata does not grant authority."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
import argparse
import json
import math
import re
import sys

SCHEMA_VERSION = 1

_METHOD_PATTERN = re.compile(r"[A-Za-z]+")
_REQUIRED_ROUTE_FIELDS = ("method", "path", "auth", "transport", "path_parameters")
_DETAIL_FIELDS = frozenset({"method", "path", "auth", "transport", "path_parameters", "schemas"})


class BackendCatalogError(Exception):
    """A deliberately non-sensitive catalog or transport error code."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def add_parser(api_commands: argparse._SubParsersAction) -> None:
    listing = api_commands.add_parser("routes", help="discover the running OpenOrange API", description=(
        "List the routes of the running OpenOrange API with their method, path, auth and transport. Narrow "
        "the list with --method, a --path prefix or --auth; --json prints the catalog entries."))
    listing.add_argument("--method")
    listing.add_argument("--path")
    listing.add_argument("--auth", help="filter recorded auth metadata, not permission grants")
    listing.add_argument("--json", action="store_true", dest="json_output")
    detail = api_commands.add_parser("route", help="show an API route and recorded schemas", description=(
        "Show one route with its path parameters and recorded schemas: the inputs to use with oo api "
        "request, or with oo run for POST /api/v1/jobs. That route's body covers every job; --capability "
        "shows only the requests for one job name."))
    detail.add_argument("method", help="HTTP method, such as POST")
    detail.add_argument("path", help="concrete or registered route path, such as /api/v1/jobs")
    detail.add_argument("--capability", metavar="JOB", help="with POST /api/v1/jobs, a job name as oo run takes it, such as "
                                             "agents.config")
    detail.add_argument("--json", action="store_true", dest="json_output")


def run(args: argparse.Namespace, *, fetch: Callable[[], bytes], prog: str = "oo") -> int:
    """Fetch, validate and report the live catalog; return a nonzero code on failure."""
    try:
        catalog = decode_catalog(fetch())
        command = getattr(args, "api_command", None)
        if command == "routes":
            return _run_routes(catalog, args)
        if command == "route":
            return _run_route(catalog, args)
        raise BackendCatalogError("api_catalog_command_invalid")
    except BackendCatalogError as error:
        emit_error(error, compact=bool(getattr(args, "json_output", False)), prog=prog)
        return 2


def emit_error(error: BackendCatalogError, *, compact: bool, prog: str = "oo") -> None:
    if compact:
        print(json.dumps({"error": {"code": error.code}}, allow_nan=False, separators=(",", ":"), sort_keys=True), file=sys.stderr)
    else:
        print(f"{prog}: {error.code}", file=sys.stderr)


def decode_catalog(raw: bytes) -> dict[str, Any]:
    """Decode and validate live catalog bytes without printing anything."""
    if not isinstance(raw, (bytes, bytearray)):
        raise BackendCatalogError("api_catalog_invalid")
    try:
        catalog = _decode_catalog_json(bytes(raw))
    except (UnicodeError, json.JSONDecodeError, ValueError):
        raise BackendCatalogError("api_catalog_invalid") from None
    _validate_catalog(catalog)
    return catalog


def _decode_catalog_json(raw: bytes) -> Any:
    def reject_constant(_value: str) -> None:
        raise ValueError("non-finite JSON number")

    def finite_float(value: str) -> float:
        parsed = float(value)
        if not math.isfinite(parsed):
            raise ValueError("non-finite JSON number")
        return parsed

    return json.loads(raw.decode("utf-8"), parse_constant=reject_constant, parse_float=finite_float)


def _validate_catalog(catalog: Any) -> None:
    if not isinstance(catalog, dict):
        raise BackendCatalogError("api_catalog_invalid")
    version = catalog.get("schema_version")
    if not isinstance(version, int) or isinstance(version, bool):
        raise BackendCatalogError("api_catalog_invalid")
    if version != SCHEMA_VERSION:
        raise BackendCatalogError("api_catalog_unsupported")
    routes = catalog.get("routes")
    if not isinstance(routes, list):
        raise BackendCatalogError("api_catalog_invalid")
    for route in routes:
        _validate_route(route)


def _validate_route(route: Any) -> None:
    if not isinstance(route, dict):
        raise BackendCatalogError("api_catalog_invalid")
    for field in _REQUIRED_ROUTE_FIELDS:
        if field not in route:
            raise BackendCatalogError("api_catalog_invalid")
    method = route["method"]
    if not isinstance(method, str) or not _METHOD_PATTERN.fullmatch(method):
        raise BackendCatalogError("api_catalog_invalid")
    path = route["path"]
    if not isinstance(path, str) or not path.startswith("/"):
        raise BackendCatalogError("api_catalog_invalid")
    for field in ("auth", "transport"):
        value = route[field]
        if not isinstance(value, str) or not value:
            raise BackendCatalogError("api_catalog_invalid")
    parameters = route["path_parameters"]
    if not isinstance(parameters, list):
        raise BackendCatalogError("api_catalog_invalid")
    for parameter in parameters:
        if not isinstance(parameter, str) or not parameter:
            raise BackendCatalogError("api_catalog_invalid")
    schemas = route.get("schemas")
    if schemas is not None:
        if not isinstance(schemas, dict):
            raise BackendCatalogError("api_catalog_invalid")
        for schema in schemas.values():
            if not isinstance(schema, (dict, bool)):
                raise BackendCatalogError("api_catalog_invalid")


def _run_routes(catalog: dict[str, Any], args: argparse.Namespace) -> int:
    method = getattr(args, "method", None)
    prefix = getattr(args, "path", None)
    if prefix and not prefix.startswith("/"):
        raise BackendCatalogError("api_catalog_request_invalid")
    routes = _select_routes(
        catalog,
        method=method,
        path_prefix=prefix,
        auth=_recorded_auth_class(catalog, getattr(args, "auth", None)),
    )
    if bool(getattr(args, "json_output", False)):
        _emit_json({"schema_version": SCHEMA_VERSION, "routes": [_normalized_route(route) for route in routes]})
        return 0
    if not routes:
        print("no routes match", file=sys.stderr)
        return 0
    _print_route_table(routes)
    return 0


def _run_route(catalog: dict[str, Any], args: argparse.Namespace) -> int:
    # A narrowed server response retains the registered path, not the caller's concrete URL.
    routes = catalog["routes"]
    route = routes[0] if len(routes) == 1 else None
    if route is None:
        raise BackendCatalogError("api_catalog_route_unknown")
    normalized = _normalized_route(route)
    if bool(getattr(args, "json_output", False)):
        _emit_json({"schema_version": SCHEMA_VERSION, "route": normalized})
        return 0
    _print_route_detail(normalized)
    return 0


def _recorded_auth_class(catalog: dict[str, Any], value: Any) -> str | None:
    """Resolve a requested auth class against the recorded ones.

    A class the catalog never records is an error, not an empty result: a typo
    must not read as "this credential reaches nothing". The comparison is
    discovery only and says nothing about who may call the endpoint.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise BackendCatalogError("api_catalog_request_invalid")
    wanted = _normalized_auth_class(value)
    if not wanted:
        raise BackendCatalogError("api_catalog_request_invalid")
    recorded = {_normalized_auth_class(route["auth"]) for route in catalog["routes"]}
    if wanted not in recorded:
        raise BackendCatalogError("api_catalog_auth_unknown")
    return wanted


def _normalized_auth_class(value: str) -> str:
    return value.strip().casefold().replace("-", "_")


def _select_routes(
    catalog: dict[str, Any], *, method: str | None, path_prefix: str | None, auth: str | None = None
) -> list[dict[str, Any]]:
    selected = []
    for route in catalog["routes"]:
        if method is not None and route["method"].upper() != method.upper():
            continue
        if path_prefix is not None and not route["path"].startswith(path_prefix):
            continue
        if auth is not None and _normalized_auth_class(route["auth"]) != auth:
            continue
        selected.append(route)
    return sorted(selected, key=lambda route: (route["path"], route["method"].upper()))


def _normalized_route(route: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(route)
    normalized["method"] = route["method"].upper()
    normalized["schemas"] = route.get("schemas")
    return normalized


def _print_route_table(routes: list[dict[str, Any]]) -> None:
    headers = ("METHOD", "PATH", "AUTH", "TRANSPORT")
    rows = [(route["method"].upper(), route["path"], route["auth"], route["transport"]) for route in routes]
    widths = [max(len(headers[index]), *(len(row[index]) for row in rows)) for index in range(len(headers))]
    print("  ".join(headers[index].ljust(widths[index]) for index in range(len(headers) - 1)) + "  " + headers[-1])
    for row in rows:
        print("  ".join(row[index].ljust(widths[index]) for index in range(len(row) - 1)) + "  " + row[-1])


def _print_route_detail(route: dict[str, Any]) -> None:
    print(f"{route['method']} {route['path']}")
    print(f"auth: {route['auth']}")
    print(f"transport: {route['transport']}")
    print("path parameters:")
    for line in _path_parameter_lines(route["path_parameters"]):
        print(line)
    print(_schemas_block(route.get("schemas")))
    for key in sorted(key for key in route if key not in _DETAIL_FIELDS):
        print(f"{key}: {_format_field(route[key])}")


def _path_parameter_lines(parameters: list[str]) -> list[str]:
    if not parameters:
        return ["  (none)"]
    return [f"  {parameter} (required)" for parameter in parameters]


def _schemas_block(schemas: dict[str, Any] | None) -> str:
    if schemas is None:
        return "schemas: unknown"
    if not schemas:
        return "schemas:\n{}"
    lines = ["schemas:"]
    for name in sorted(schemas):
        lines.append(f"  {name}:")
        lines.append(_indent(_pretty_json(schemas[name]), "  "))
    return "\n".join(lines)


def _format_field(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, (int, float)):
        return json.dumps(value, allow_nan=False)
    return "\n" + _pretty_json(value)


def _indent(text: str, prefix: str) -> str:
    return "\n".join(prefix + line if line else line for line in text.splitlines())


def _emit_json(value: Any) -> None:
    print(json.dumps(value, allow_nan=False, ensure_ascii=True, separators=(",", ":"), sort_keys=True))


def _pretty_json(value: Any) -> str:
    return json.dumps(value, allow_nan=False, ensure_ascii=True, indent=2, sort_keys=True)
