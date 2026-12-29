"""`oo models providers|catalog|health|check|offered|usage`: the Models pages' providers, catalog, health check and usage.

A provider credential is a provider's API key, or the fields its provider takes, which the model proxy keeps
encrypted: no route returns it again, only a masked hint. A model added with oo models create names it. These
commands call /api/v1/provider-credentials, /api/v1/model-catalog, /api/v1/managed-models/health and
/api/v1/models/usage, with the caller's credentials.*, models.read and billing.read; oo models usage --mine calls
/api/v1/models/usage/mine with models.read.

A sign-in provider's credential, such as a ChatGPT plan, holds no value: each person connects their own account to it
(oo models providers connect, disconnect and connections, with connections.write and connections.read), and it then
answers only their own calls. Those act only for the person whose credential oo uses.
"""

from __future__ import annotations

import json
import sys
import time
from urllib.parse import quote, urlsplit

from . import transport
from .api_access import Client
from .display import dumps
from .errors import CliError

PROVIDERS = "/provider-credentials"
# A model's health check makes a real call, which the Sunport bounds at 80 s at most; oo waits 10 s past that, so it
# never gives up while the call goes on.
HEALTH_TIMEOUT_SECONDS = 90


def run_with_price_advice(request: transport.Request) -> int:
    if request.output_path is not None:
        return transport.run_request(request)
    raw = transport.run_buffered(request)
    try:
        body = transport.decode_json(raw)
    except (ValueError, UnicodeError):
        body = None
    stream = getattr(sys.stdout, "buffer", None)
    if stream is None:
        sys.stdout.write(raw.decode("utf-8", "replace"))
    else:
        stream.write(raw)
        stream.flush()
    if isinstance(body, dict) and body.get("price_required") is True:
        print("OpenOrange doesn't know this model's price. Enter it, or chats with this model won't start.",
              file=sys.stderr)
    return 0


def in_server_names(credential, method: str, path: str, body):
    """BODY as the model route at PATH takes it. A Sunport not yet updated names a model's route parameters, and the
    credential among them, otherwise: the body schema its route catalog gives has them under its own names, which
    BODY then takes. BODY stays as it is where the route takes these names, or the catalog can't say."""
    params = body.get("route_params") if isinstance(body, dict) else None
    if not isinstance(params, dict):
        return body
    try:
        catalog = transport.decode_json(transport.run_buffered(transport.Request(
            method="GET", path="/api/v1/api-routes", base_url=credential.origin, token=credential.token,
            queries=(f"method={method}", f"path={path}"))))
        schema = catalog["routes"][0]["schemas"]["body"]
    except (transport.RequestFailure, KeyError, IndexError, TypeError, ValueError, UnicodeError):
        return body
    # The body's fields, in each form the route takes (a union lists them under anyOf or oneOf).
    forms = [schema, *(schema.get("anyOf") or []), *(schema.get("oneOf") or [])] if isinstance(schema, dict) else []
    fields = {}
    for form in forms:
        if isinstance(form, dict) and isinstance(form.get("properties"), dict):
            fields.update(form["properties"])
    if not fields or "route_params" in fields:
        return body
    for name, spec in fields.items():
        inner = spec.get("properties") if isinstance(spec, dict) else None
        own = [key for key in inner if key.endswith("credential_name")] if isinstance(inner, dict) else []
        if name.endswith("_params") and own:
            renamed = {own[0] if key == "credential_name" else key: value for key, value in params.items()}
            return {name if key == "route_params" else key: renamed if key == "route_params" else value
                    for key, value in body.items()}
    return body


def add_parsers(models, connection) -> None:
    """The commands under oo models."""
    providers = models.add_parser("providers", parents=[connection], help="provider credentials the models use",
                                  description=(
        "The provider credentials this Sunport's models use, as Models › Providers shows them: each a provider's "
        "API key, or the fields its provider takes, under a name that models reference (route_params.credential_name "
        "in oo models create). The model proxy keeps them encrypted and never shows them again: lists show a "
        "masked hint, and whether the proxy has each (synced). The values come from a file or standard input, "
        "never from arguments, as a JSON object of the provider's fields: api_key, and api_base for one at an "
        "address of its own; for Amazon Bedrock, aws_access_key_id, aws_secret_access_key and aws_region_name, "
        "and aws_session_token if it has one. Listing needs credentials.read, and the rest credentials.manage. A "
        "sign-in provider, such as chatgpt (a ChatGPT plan), takes no values: each person connects their own "
        "account with connect, which needs only connections.write, and it answers only their own calls."),
                                  epilog=(
        "examples:\n"
        "  oo models providers list\n"
        "  oo models providers add openai-main --provider openai --values @openai.json\n"
        "  oo models providers rotate openai-main --values @-\n"
        "  oo models providers remove openai-main\n"
        "  oo models providers add chatgpt-plans --provider chatgpt\n"
        "  oo models providers connect chatgpt-plans\n"
        "  oo models providers connections\n"
        "  oo models providers disconnect chatgpt-plans"))
    commands = providers.add_subparsers(dest="providers_command")
    commands.add_parser("list", parents=[connection], help="the provider credentials, with masked hints")
    add = commands.add_parser("add", parents=[connection], help="add a provider credential", description=(
        "Add a provider credential under NAME: 2 to 63 lowercase letters, digits, dashes and underscores. A model "
        "then uses it by that name."))
    _name(add)
    add.add_argument("--provider", required=True, help="the provider, such as openai, anthropic or bedrock")
    _values(add, required=False)
    add.add_argument("--description", help="what it is for, up to 500 characters")
    rotate = commands.add_parser("rotate", parents=[connection], help="replace a credential's values, such as a new key",
                                 description="Replace a provider credential's values, such as a rotated API key; "
                                             "the models that use it keep it by name.")
    _name(rotate)
    _values(rotate)
    remove = commands.add_parser("remove", parents=[connection], help="remove a credential no model uses",
                                 description="Remove a provider credential. It is refused while a model uses it "
                                             "(credential_in_use names those models).")
    _name(remove)
    connecting = commands.add_parser("connect", parents=[connection], help="connect your own plan to a sign-in credential",
                                  description=(
        "Connect your own account, such as your ChatGPT plan, to the sign-in credential NAME: oo prints a page and "
        "a code, which you enter there, signed in to the account whose plan you use, then waits until you have, "
        "and prints the plan and the masked account. Your plan then answers only your own calls: your chats and "
        "your personal keys. Needs a person's own credential, never an agent's, and connections.write."))
    _name(connecting)
    disconnect = commands.add_parser("disconnect", parents=[connection], help="disconnect your own plan",
                                     description="Disconnect your own account from the sign-in credential NAME; its "
                                                 "models stop answering your calls until you connect again.")
    _name(disconnect)
    commands.add_parser("connections", parents=[connection], help="your own connections to sign-in credentials",
                        description="List the Sunport's sign-in credentials, such as a ChatGPT plan, each with whether "
                                    "you connected your own account, its plan and the masked account. Needs "
                                    "connections.read.")

    catalog = models.add_parser("catalog", parents=[connection], help="search the model catalog models can come from",
                                description=(
        "Search the model catalog, as Add model does: the provider models a Sunport model can be made from, each "
        "with its mode, token limits and per-token prices, and the catalog's providers. --query takes q (text in "
        "the model's name), provider, mode, limit and offset; oo api route GET /api/v1/model-catalog lists them. "
        "Needs models.read."), epilog=(
        "examples:\n"
        "  oo models catalog --query q=sonnet\n"
        "  oo models catalog --query provider=openai --query mode=embedding"))
    _queries(catalog)
    health = models.add_parser("health", parents=[connection], help="check whether a model answers",
                               description=(
        "Check one model through the model proxy, as Models › Providers does, and print how many of its endpoints "
        "answered (healthy) and how many didn't (unhealthy), with their errors, never their settings. The check "
        "makes a real call to the provider, which can incur usage. Needs models.read."), epilog=(
        "example:\n"
        "  oo models health MODEL"))
    health.add_argument("model", metavar="MODEL", help="the model's alias, from oo models list")
    for name, description in {
        "check": "Check an unsaved model with one provider call, which can incur usage. Give provider_model and "
                 "credential_name, or provider_model, provider and credential_values. Include mode for a non-chat "
                 "model. Prints a result code and warns when the model needs a price. Include pricing if you "
                 "already know it. Needs models.write and, with new values, credentials.manage.",
        "offered": "List models for a saved key or your own server. Give credential_name for a saved key, "
                   "or credential_values with api_base and api_key. For a saved key, lists models you have permission to add. "
                   "For your own server, an empty list means you can enter the model by name. "
                   "Needs models.write and, with new key values, credentials.manage.",
    }.items():
        command = models.add_parser(name, parents=[connection], help=description.split(". ")[0].rstrip("."),
                                    description=description)
        command.add_argument("--json", dest="json_source", required=True, metavar="@FILE|@-",
                             help="read the JSON request from a file or standard input")
    usage = models.add_parser("usage", parents=[connection], help="each model's requests, tokens and spend",
                              description=(
        "Print the Models page's ledger as JSON: each model with its requests, tokens, cache use, cost and when it "
        "was last used, in the period, and what OpenOrange charged for it where it bills this "
        "Sunport. The period is this month unless --query gives range (today, current_week or "
        "current_month), or from and to (its first and last day), and timeZone; provider, filter, search, sort and "
        "dir choose and order the models, as oo api route GET /api/v1/models/usage lists them. Needs "
        "billing.read. With --mine, the same ledger over your own requests only, made by you or for you through "
        "an agent: your allowed models with their prices and your use and spend, as Models shows a member. "
        "Previously used models remain visible with access_allowed=false after access is revoked. "
        "It needs only models.read, and a person's credential."), epilog=(
        "examples:\n"
        "  oo models usage\n"
        "  oo models usage --query range=current_week --query filter=used --query sort=cost\n"
        "  oo models usage --mine --query filter=used"))
    usage.add_argument("--mine", action="store_true", help="only your own requests and spend")
    _queries(usage)


def _name(parser) -> None:
    parser.add_argument("name", metavar="NAME", help="the credential's name")


def _values(parser, required: bool = True) -> None:
    parser.add_argument("--values", required=required, metavar="@FILE|@-",
                        help="a JSON object of the provider's fields, from a file or standard input"
                        + ("" if required else "; none for a sign-in provider, such as chatgpt"))


def _queries(parser) -> None:
    parser.add_argument("--query", action="append", metavar="NAME=VALUE", help="an input of the read; repeatable")


def credential_values(source: str) -> dict:
    """The provider's fields, from a file or stdin: never from arguments, where they would show in a process list."""
    raw = transport._read_source(source, transport.DEFAULT_MAX_BODY_BYTES)
    try:
        values = transport.decode_json(raw)
    except (ValueError, UnicodeError):
        values = None
    if not isinstance(values, dict) or not values:
        raise CliError("invalid_credential_values", "Give the provider's fields as a JSON object, such as "
                                                    "{\"api_key\": \"...\"}, in a file (@FILE) or on stdin (@-).")
    return values


def run(args, credential) -> int:
    command = args.resource_command
    if command == "providers":
        return providers(args, credential)
    if command in {"check", "offered"}:
        try:
            request = transport.Request(method="POST", path=f"/api/v1/models/{command}",
                base_url=credential.origin, token=credential.token, json_source=args.json_source,
                timeout_seconds=HEALTH_TIMEOUT_SECONDS if command == "check" else transport.DEFAULT_TIMEOUT_SECONDS)
            return run_with_price_advice(request) if command == "check" else transport.run_request(request)
        except transport.RequestFailure as exc:
            if exc.details.get("status") == 404:
                raise CliError("sunport_update_required", "Update the Sunport to use this command.") from exc
            raise
    timeout = transport.DEFAULT_TIMEOUT_SECONDS
    if command == "health":
        path, queries, timeout = "/managed-models/health", (f"model={args.model}",), HEALTH_TIMEOUT_SECONDS
    else:
        path, queries = {"catalog": "/model-catalog", "usage": "/models/usage"}[command], tuple(args.query or ())
        if command == "usage" and args.mine:
            path += "/mine"
    return transport.run_request(transport.Request(method="GET", path="/api/v1" + path, queries=queries,
                                               base_url=credential.origin, token=credential.token,
                                               timeout_seconds=timeout))


def _printable(value, limit: int, *, space: bool = False) -> bool:
    low = 32 if space else 33
    return isinstance(value, str) and 1 <= len(value) <= limit and all(low <= ord(char) <= 126 for char in value)


def _count(value, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def connect(client: Client, path: str) -> dict:
    """Sign in with a device code: print the page and the code, then ask how it went every interval, slower when told
    to, until the person entered it, declined, or it expired. Only an https page is shown, and only a printable code."""
    started = client.call("POST", path)
    code, page, handle = started.get("user_code"), started.get("verification_uri"), started.get("flow_handle")
    expiry, interval = started.get("expires_in"), started.get("interval", 5)
    if not (_printable(code, 100, space=True) and _printable(page, 4096) and urlsplit(page).scheme == "https"
            and isinstance(handle, str) and handle and _count(expiry, 1, 3600) and _count(interval, 1, 60)):
        raise CliError("invalid_device_response", "The API returned invalid sign-in details.")
    print(f"Open {page}\nSign in with the account whose plan you use, and enter code: {code}\n"
          f"The code lasts {expiry // 60 or 1} minutes. Device codes are a common phishing target: never share this "
          "code.\nFor ChatGPT, enable device code login in your ChatGPT security settings; in a ChatGPT workspace, its "
          "admin enables it in the workspace permissions.", file=sys.stderr, flush=True)
    deadline = time.monotonic() + expiry
    while time.monotonic() < deadline:
        time.sleep(min(interval, max(0, deadline - time.monotonic())))
        answer = client.call("POST", f"{path}/poll", {"flow_handle": handle})
        status = answer.get("status")
        if status == "connected":
            return answer
        if status == "slow_down":
            asked = answer.get("interval")
            interval = asked if _count(asked, 1, 60) else min(60, interval + 5)
        elif status != "pending":
            message = {"denied": "The sign-in was declined.", "expired": "The code expired."}.get(
                status, f"The sign-in ended ({status}).")
            raise CliError(f"sign_in_{status}" if status in {"denied", "expired"} else "sign_in_failed",
                           f"{message} Run oo models providers connect again.")
    raise CliError("sign_in_expired", "The code expired. Run oo models providers connect again.")


def providers(args, credential) -> int:
    command = args.providers_command
    if command in {"list", "connections"}:
        return transport.run_request(transport.Request(
            method="GET", path="/api/v1" + PROVIDERS + ("/connections" if command == "connections" else ""),
            base_url=credential.origin, token=credential.token))
    path = f"{PROVIDERS}/{quote(args.name, safe='')}"
    client = Client(credential)
    if command == "remove":
        result = client.call("DELETE", path)
    elif command == "connect":
        result = connect(client, f"{path}/connection")
    elif command == "disconnect":
        result = client.call("DELETE", f"{path}/connection")
    else:
        # A sign-in provider, such as chatgpt, takes none.
        values = credential_values(args.values) if args.values else {}
        try:
            if command == "rotate":
                result = client.call("PATCH", path, {"credential_values": values})
            else:
                result = client.call("POST", PROVIDERS, {"credential_name": args.name, "provider": args.provider,
                                                         "credential_values": values,
                                                         **({"description": args.description} if args.description else {})})
        except transport.RequestFailure as exc:
            # An answer that repeats a value sent is never printed, as the transport treats the API token.
            shown = json.dumps(exc.details).encode()
            if any(isinstance(value, str) and transport.contains_secret(shown, value) for value in values.values()):
                raise CliError("api_secret_output_rejected", "The API's answer repeated a credential value.") from None
            raise
    print(dumps(result))
    return 0
