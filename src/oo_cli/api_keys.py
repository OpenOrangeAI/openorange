"""`oo keys model`, `oo keys agent` and `oo keys integration`: the API page's model, agent and integration keys.

A model API key calls this Sunport's models (OpenAI-compatible) and nothing else. The model proxy checks it;
the Sunport keeps its name, owner, models and budget (/api/v1/inference-keys). A local agent is a model key
set up for an OpenClaw agent on someone's own computer. An agent API key (oo_...) calls the Sunport's API to
chat with the agents it names (/api/v1/auth/legacy-credentials,
/api/v1/api-keys). An integration key, of either kind or a hosted app's plugin key, follows no one: `oo keys
integration` lists every one (/api/v1/auth/keys?kind=integration) and works on each through its own routes, which
stay as they are. A new secret is shown once. The API checks credentials.read and credentials.manage.
"""

from __future__ import annotations

import json
import sys
from urllib.parse import quote
from uuid import uuid4

from . import confirm, transport
from .api_access import (Client, _Output, _UUID, _agents, _chosen, _clean, _json_option, _print_json, _print_table,
                         _quoted, _secret_options)
from .billing import dollars
from .errors import CliError

MODEL_KEYS = "/inference-keys"
AGENT_KEYS = "/api-keys"
# The windows the dashboard offers for each kind of key's budget.
MODEL_WINDOWS = ("none", "1d", "7d", "30d", "1mo")
AGENT_WINDOWS = ("1d", "7d", "30d")


def add_parsers(keys, connection) -> None:
    """oo keys model and oo keys agent, under oo keys."""
    model = keys.add_parser("model", parents=[connection], help="model API keys: for this Sunport's models",
                            description=(
        "Model API keys call this Sunport's models, OpenAI-compatible, and nothing else, as the API page's "
        "Model API keys do. Each has a name, the models it may call (all of them by default), the person it is "
        "for (its user, --owner), and a budget. A new key's secret is shown once; --output FILE keeps it in a protected "
        "file instead. With --hand-off, create doesn't show it: the key's user copies it once, within 24 hours, with "
        "oo keys model reveal.\n\n"
        "A local agent is a model key for an OpenClaw agent on its owner's own computer: --local-agent with the "
        "models it uses (--primary, and --transcription and --embedding if it uses them). On the dashboard choose "
        "Agents > Connect an agent > OpenClaw > Set up OpenClaw with model access only.\n\n"
        "Reading keys needs credentials.read, and everything else credentials.manage. KEY is a key's ID, its "
        "alias or its name."), epilog=(
        "examples:\n"
        "  oo keys model list\n"
        "  oo keys model create --name reporting --models MODEL\n"
        "  oo keys model create --name mia-laptop --owner PERSON_ID --hand-off\n"
        "  oo keys model create --name mia-openclaw --owner PERSON_ID --local-agent --primary MODEL\n"
        "  oo keys model update reporting --budget 50 --budget-window 30d\n"
        "  oo keys model audit\n"
        "  oo keys model narrow reporting\n"
        "  oo keys model review\n"
        "  oo keys model scope reporting --integration\n"
        "  oo keys model revoke reporting"))
    commands = model.add_subparsers(dest="model_key_command")
    _json_option(commands.add_parser("list", parents=[connection], help="every model API key, with its status and models"))
    _key(commands.add_parser("show", parents=[connection], help="one key, with its budget and spend", description=(
        "Print one model API key as JSON: the key, as oo keys model list has it, and its budget with what it has "
        "spent (budget: spend, max_budget, budget_duration and budget_reset_at; each model's caps and what it spent "
        "in their windows, model_budgets_usd and model_spends; and when each window starts again, resets_at; null "
        "for a revoked key). Its spend "
        "and limit are money: for anyone but an administrator, budget leaves out spend and max_budget.")))
    create = commands.add_parser("create", parents=[connection], help="create a model API key; its secret is shown once",
                                 description=(
        "Create a model API key, as Create key on the API page does, and print its secret once (to stdout; "
        "what was made goes to stderr), or keep it in --output FILE. Its alias comes from its name. --owner makes "
        "it a person's key; with --hand-off, create doesn't show the secret and that person copies it once instead, "
        "within 24 hours. --local-agent makes a local agent's key, for an OpenClaw agent on its owner's computer, which "
        "--owner and --primary must name."))
    create.add_argument("--name", required=True, help="what the key is for, such as reporting")
    create.add_argument("--models", metavar="A,B", help="the models it may call, by alias (default every model)")
    create.add_argument("--owner", metavar="PERSON_ID", help="the person it is for: employeeId in oo people list")
    create.add_argument("--hand-off", action="store_true", help="don't show the key: its user copies it once within 24 hours")
    create.add_argument("--prompt-caching", choices=("on", "off"), default="on",
                        help="whether its calls use prompt caching (default on)")
    create.add_argument("--local-agent", action="store_true", help="a key for an OpenClaw agent on --owner's computer")
    _local_agent_options(create)
    _key_file(create)
    create.set_defaults(workflow_secret=True)
    reveal = commands.add_parser("reveal", parents=[connection], help="copy a handed-off key's secret, once",
                                 description=(
        "Print the secret of a key made with --hand-off, once, as Show key on its page does, or keep it in "
        "--output FILE. It works within 24 hours of its creation and only once (already_claimed, claim_expired)."))
    _key(reveal)
    _key_file(reveal)
    reveal.set_defaults(workflow_secret=True)
    update = commands.add_parser("update", parents=[connection], help="change a key's name, models, owner or budget",
                                 description=(
        "Change a model API key, as its settings do; what you leave out stays. --budget limits what it may spend, "
        "in US dollars, in each --budget-window: 1d starts again at 00:00 UTC, 7d on Monday at 00:00 UTC, 30d and "
        "1mo on the 1st at 00:00 UTC (none: it never resets). A key's budget is money: only "
        "administrators change it, as in the dashboard (admin_required). A local agent's models change with "
        "oo keys model local-agent."))
    _key(update)
    update.add_argument("--name", help="its new name")
    update.add_argument("--models", metavar="A,B", help="the models it may call, by alias: the whole list")
    update.add_argument("--all-models", action="store_true", help="let it call every model, including ones added later")
    _owner_options(update)
    update.add_argument("--prompt-caching", choices=("on", "off"), help="whether its calls use prompt caching")
    _budget_options(update, MODEL_WINDOWS)
    update.add_argument("--model-budgets", type=json.loads, metavar="JSON",
                        help="replace per-model USD caps by alias and window (1d, 7d, 30d); {} clears")
    _json_option(update)
    local = commands.add_parser("local-agent", parents=[connection], help="change the models a local agent uses",
                                description=(
        "Change the models a local agent's key lets it use, as Edit model access on the agent does; what you leave out "
        "stays. none takes the transcription or embedding model away. The key itself stays the same."), epilog=(
        "example:\n"
        "  oo keys model local-agent mia-openclaw --primary MODEL --embedding none"))
    _key(local)
    _local_agent_options(local, keep=True)
    _json_option(local)
    for name, about in (("revoke", "stop a key at once; its models refuse it"),
                        ("delete", "delete a revoked key; request history keeps its name")):
        command = commands.add_parser(name, parents=[connection], help=about)
        _key(command)
        confirm.risky(command, f"{name.title()} the model API key {{key}}?")
        _json_option(command)
    _json_option(commands.add_parser("audit", parents=[connection], help="which keys use only model routes, and narrowing",
                                     description=(
        "Every administrator's model API key against the model key routes, the routes the model proxy books: "
        "what it called in the last 30 days, its routes now, and what "
        "narrowing it would do. model_only: used only for what the model routes keep, so oo keys model narrow keeps "
        "it working. unknown: not used in that time, or used for something narrowing would stop (listed); it keeps "
        "its routes. narrowed: nothing to do. Nothing changes here. Administrators only.")))
    narrow = commands.add_parser("narrow", parents=[connection], help="narrow one model-only key to the model routes, in place",
                                 description=(
        "Narrow a model API key to the model key routes, in place: the same secret, spend and limits. Only a key "
        "oo keys model audit calls model_only, read again now; any other keeps its routes (routes_unknown). "
        "Whatever calls it on another route then stops. Administrators only."))
    _key(narrow)
    confirm.risky(narrow, "Narrow the model API key {key} to model routes? Whatever calls it on another route stops working.")
    _json_option(narrow)
    _json_option(commands.add_parser("review", parents=[connection], help="which keys stop with the person who made them",
                                     description=(
        "An administrator's model key with no user follows the person who made it: it goes when they are removed, and "
        "it pauses while they can't manage keys, until they can again. A key made before this works as it did until "
        "its review date. This lists, for administrators, each key that pauses on its date or is paused now. Keep one "
        "an integration needs with oo keys model scope KEY --integration.")))
    model_scope = commands.add_parser("scope", parents=[connection],
                                      help="keep a key as an integration key, or make it follow its people again",
                                      description=(
        "An integration key follows no one: it keeps its models and budget, has no user, and keeps working when the "
        "people who made or used it leave or change roles; a paused one works again at once. Administrators only; your "
        "own key (you made it or use it) only the Sunport's owner keeps. --personal makes a key follow its user, or "
        "with none the person who made it, again."))
    _key(model_scope)
    model_kind = model_scope.add_mutually_exclusive_group(required=True)
    model_kind.add_argument("--integration", action="store_true", help="follow no one, and outlive its people")
    model_kind.add_argument("--personal", action="store_true", help="follow its user, or the person who made it")
    _json_option(model_scope)

    agent = keys.add_parser("agent", parents=[connection], help="agent API keys: for chatting with agents",
                            description=(
        "Agent API keys call this Sunport's API to chat with the agents they name, for their user (--owner), as "
        "the API page's Agent API keys do. The secret is shown once; --output FILE "
        "keeps it as a credential file for oo --token-file. Only a person creates one, signed in or with their "
        "own key (user_credential_required otherwise), and it gives at most what they hold on those agents; one "
        "for someone else needs unrestricted credentials. oo keys agent list "
        "lists the keys as the API page does: everyone's with credentials.read, otherwise your own."), epilog=(
        "examples:\n"
        "  oo keys agent list\n"
        "  oo keys agent show KEY_ID\n"
        "  oo keys agent create --name support-site --agents support\n"
        "  oo keys agent create --name mia-support --agents support --owner PERSON_ID --output mia-support.json\n"
        "  oo keys agent update KEY_ID --agents support,sales --budget 20 --budget-window 7d\n"
        "  oo keys agent audit\n"
        "  oo keys agent scope KEY_ID --integration\n"
        "  oo keys agent revoke KEY_ID"))
    commands = agent.add_subparsers(dest="agent_key_command")
    listing = commands.add_parser("list", parents=[connection], help="agent API keys, with their agents and user",
                                  description=(
        "List agent API keys as the API page does: everyone's with credentials.read, otherwise your own, with "
        "your login or a key that carries credentials.read itself; an agent's key sees none. Each shows whether it works or is revoked, the agents it chats with, "
        "its user and its ID. Budgets, and the last use of other people's keys, show only to administrators. --owner "
        "lists one person's keys."))
    listing.add_argument("--owner", metavar="PERSON_ID", help="only this person's keys: employeeId in oo people list")
    _json_option(listing)
    _agent_key(commands.add_parser("show", parents=[connection], help="one key, with its agents and user",
                                   description=(
        "Print one agent API key as JSON, as oo keys agent list has it. A key you may not see is not found "
        "(api_key_not_found).")))
    create = commands.add_parser("create", parents=[connection], help="create an agent API key; its secret is shown once")
    create.add_argument("--name", required=True, help="what the key is for")
    create.add_argument("--agents", metavar="A,B", help="the agents it chats with, by ID or name")
    create.add_argument("--owner", metavar="PERSON_ID", help="its user, who acts by it: employeeId in oo people list; you if left out")
    _secret_options(create)
    create.set_defaults(workflow_secret=True)
    update = commands.add_parser("update", parents=[connection], help="change a key's name, agents, user or budget",
                                 description=(
        "Change an agent API key, as its settings do; what you leave out stays. --agents is the whole list. "
        "--budget limits what it may spend, in US dollars, in each --budget-window: 1d starts again at 00:00 UTC, 7d "
        "on Monday at 00:00 UTC, 30d on the 1st at 00:00 UTC. A key's budget is money: only administrators change "
        "it, as in the dashboard (admin_required)."))
    _agent_key(update)
    update.add_argument("--name", help="its new name")
    update.add_argument("--agents", metavar="A,B", help="the agents it chats with, by ID or name: the whole list")
    # It acts as its user, so it always has one.
    _owner_options(update, unowned=False)
    _budget_options(update, AGENT_WINDOWS)
    update.add_argument("--agent-budgets", type=json.loads, metavar="JSON",
                        help="replace per-agent USD caps by ID and window (1d, 7d, 30d); {} clears")
    _json_option(update)
    for name, about in (("revoke", "stop a key at once"), ("delete", "delete a revoked key; its history keeps its name")):
        command = commands.add_parser(name, parents=[connection], help=about)
        _agent_key(command)
        confirm.risky(command, f"{name.title()} the agent API key {{key}}?")
        _json_option(command)
    _json_option(commands.add_parser("audit", parents=[connection], help="which keys following their user stops or shrinks",
                                     description=(
        "A key acts as its user, so it reaches only the agents they may chat with now, and stops when they leave. "
        "A key made before this works as it did until its review date. This lists, for administrators, each key that "
        "following its user stops or shrinks, or that isn't pinned to one of its user's logins: what it reaches now, "
        "after its review date, and kept as an integration key. Keep one an integration needs with oo keys agent "
        "scope KEY_ID --integration.")))
    scope = commands.add_parser("scope", parents=[connection], help="keep a key as an integration key, or make it personal",
                                description=(
        "An integration key acts as itself, not as a person: it keeps exactly the agents it reaches now, working fully "
        "only where it does now, and keeps working when people leave or change roles. Administrators only, within "
        "their own access; your own key only the Sunport's owner keeps. --personal makes one act as the person "
        "--owner names again."))
    _agent_key(scope)
    kind = scope.add_mutually_exclusive_group(required=True)
    kind.add_argument("--integration", action="store_true", help="act as itself, and outlive its user")
    kind.add_argument("--personal", action="store_true", help="act as the person --owner names")
    scope.add_argument("--owner", metavar="PERSON_ID", help="with --personal: who it acts as, employeeId in oo people list")
    _json_option(scope)
    _integration_parsers(keys, connection)


def _integration_parsers(keys, connection) -> None:
    integration = keys.add_parser("integration", parents=[connection],
                                  help="integration keys: agent and model API keys that follow no one", description=(
        "Integration keys follow no one: they keep working when the people who made or used them leave or change "
        "roles. They are agent API keys and model API keys an administrator kept or made as integration keys, and "
        "the keys hosted apps hold, such as the Mattermost plugin's. Every other key is someone's own and follows "
        "them: oo keys list shows yours. Only an administrator, by their own unrestricted access, makes or changes "
        "one, and gives it only what they hold themselves (full_identity_admin_required, permission_escalation); "
        "it never reaches Clem. oo keys agent and oo keys model still work on these keys too."), epilog=(
        "examples:\n"
        "  oo keys integration list\n"
        "  oo keys integration create --name crm-sync --agents support --output crm-sync.json\n"
        "  oo keys integration create --name reports --models openai/gpt-5.5\n"
        "  oo keys integration show crm-sync\n"
        "  oo keys integration update crm-sync --agents support,sales\n"
        "  oo keys integration revoke crm-sync"))
    commands = integration.add_subparsers(dest="integration_key_command")
    _json_option(commands.add_parser("list", parents=[connection], help="every integration key, of each kind",
                                     description="List every integration key: its name, kind, when it became one, its "
                                                 "last use and its ID. Administrators who manage keys only."))
    show = commands.add_parser("show", parents=[connection], help="one integration key, as JSON")
    show.add_argument("key", metavar="KEY", help="key ID or name")
    create = commands.add_parser("create", parents=[connection], help="make an integration key; its secret is shown once",
                                 description=(
        "Make a key that is an integration key from the start: with --agents, an agent API key that reads and chats "
        "with those agents (never Clem); with --models or --all-models, a model API key for those models. It has no "
        "user. Administrators only, within their own access."))
    create.add_argument("--name", required=True, help="what the key is for")
    reach = create.add_mutually_exclusive_group(required=True)
    reach.add_argument("--agents", metavar="A,B", help="an agent API key for these agents, by ID or name")
    reach.add_argument("--models", metavar="M,N", help="a model API key for these models, by alias")
    reach.add_argument("--all-models", action="store_true", help="a model API key for every model")
    _secret_options(create)
    create.set_defaults(workflow_secret=True)
    update = commands.add_parser("update", parents=[connection], help="change an integration key's name, agents or models",
                                 description="Change an integration key's name, its agents (an agent API key) or its "
                                             "models (a model API key); what you leave out stays. A plugin key changes "
                                             "only with its plugin.")
    update.add_argument("key", metavar="KEY", help="key ID or name")
    update.add_argument("--name", help="its new name")
    update.add_argument("--agents", metavar="A,B", help="an agent API key's agents: the whole list")
    update.add_argument("--models", metavar="M,N", help="a model API key's models: the whole list")
    update.add_argument("--all-models", action="store_true", help="a model API key for every model")
    _json_option(update)
    revoke = commands.add_parser("revoke", parents=[connection], help="stop an integration key at once")
    revoke.add_argument("key", metavar="KEY", help="key ID or name")
    confirm.risky(revoke, "Revoke the integration key {key}? Whatever uses it stops at once.")
    _json_option(revoke)


def _key(parser) -> None:
    parser.add_argument("key", metavar="KEY", help="the key's ID, alias or name, from oo keys model list")


def _key_file(parser) -> None:
    parser.add_argument("--output", metavar="FILE", help="keep the key, by itself, in a protected file instead")
    parser.add_argument("--overwrite", action="store_true")
    _json_option(parser)


def _agent_key(parser) -> None:
    parser.add_argument("key", metavar="KEY_ID", help="the key's ID, from oo keys agent list")


def _owner_options(parser, unowned: bool = True) -> None:
    owner = parser.add_mutually_exclusive_group()
    owner.add_argument("--owner", metavar="PERSON_ID", help="the person it is for: employeeId in oo people list")
    if unowned:
        owner.add_argument("--no-owner", action="store_true", help="not assigned to anyone")


def _budget_options(parser, windows: tuple[str, ...]) -> None:
    budget = parser.add_mutually_exclusive_group()
    budget.add_argument("--budget", metavar="USD", help="what it may spend in each window, in US dollars")
    budget.add_argument("--no-budget", action="store_true", help="no budget: it may spend without a limit")
    parser.add_argument("--budget-window", choices=windows, help="how often its spend starts again: " + ", ".join(windows))


def _local_agent_options(parser, *, keep: bool = False) -> None:
    taken = ", or none" if keep else ""
    parser.add_argument("--primary", metavar="MODEL", help="the chat model the agent uses")
    parser.add_argument("--transcription", metavar="MODEL", help=f"the model it transcribes audio with{taken}")
    parser.add_argument("--embedding", metavar="MODEL", help=f"the model it makes embeddings with{taken}")


def run(args, credential) -> int:
    client = Client(credential)
    if args.keys_command == "integration":
        return {"list": integration_list, "show": integration_show, "create": integration_create,
                "update": integration_update, "revoke": integration_revoke}[args.integration_key_command](client, args)
    if args.keys_command == "agent":
        return {"list": agent_list, "show": agent_show, "create": agent_create, "update": agent_update,
                "revoke": agent_remove, "delete": agent_remove, "audit": agent_audit,
                "scope": agent_scope}[args.agent_key_command](client, args)
    return {"list": model_list, "show": model_show, "create": model_create, "reveal": model_reveal,
            "update": model_update, "local-agent": model_local_agent, "revoke": model_remove,
            "delete": model_remove, "audit": model_audit, "narrow": model_narrow, "review": model_review,
            "scope": model_scope}[args.model_key_command](client, args)


# Model API keys

def model_list(client: Client, args) -> int:
    listed = client.call("GET", MODEL_KEYS)
    if args.json_output:
        return _print_json(listed)
    keys = listed.get("keys", [])
    if not keys:
        print("No model API keys.")
        return 0
    rows = [[key.get("name", ""), "Local agent" if key.get("local_agent_runtime") else "Model key", _status(key),
             ", ".join(key.get("allowed_models") or []) or "all",
             "integration key" if key.get("key_scope") == "integration" else key.get("owner_name") or "nobody",
             key.get("key_alias", ""), key.get("id", "")] for key in keys]
    _print_table(["NAME", "KIND", "STATUS", "MODELS", "OWNER", "ALIAS", "ID"], rows)
    return 0


def _status(key: dict) -> str:
    """The key's status in the dashboard's words: active, ready to copy, not working or revoked."""
    if key.get("status") == "revoked":
        return "revoked"
    if key.get("status") == "pending" or key.get("synced") is False:
        return "not working"
    return "ready to copy" if key.get("claim_pending") else "active"


def model_show(client: Client, args) -> int:
    return _print_json(client.call("GET", _model_path(_model_key(client, args.key))))


def model_create(client: Client, args) -> int:
    if args.hand_off and (not args.owner or args.output):
        raise CliError("invalid_hand_off", "--hand-off gives the key to the person --owner names, and you never "
                                           "see it, so it takes no --output.")
    body = {"name": args.name, "prompt_caching_enabled": args.prompt_caching == "on",
            **({"owner_employee_id": args.owner} if args.owner else {}),
            "delivery": "dashboard_claim" if args.hand_off else "dashboard_response"}
    if args.local_agent:
        if args.models is not None or not args.owner or not args.primary:
            raise CliError("invalid_local_agent", "A local agent's key needs --owner and --primary, and takes its "
                                                  "models from --primary, --transcription and --embedding.")
        config = _local_agent_config({}, args)
        # A fresh alias for each, as the dashboard's local agent setup makes them.
        body.update(key_alias=f"local-{uuid4()}", models=_config_models(config), local_agent_runtime="openclaw",
                    local_agent_config=config)
    elif args.primary or args.transcription or args.embedding:
        raise CliError("invalid_local_agent", "--primary, --transcription and --embedding go with --local-agent.")
    else:
        body["models"] = _names(args.models) if args.models is not None else []
    output = _Output(args)
    created = output.guard(lambda: client.call("POST", MODEL_KEYS, body))
    key = created.get("key") if isinstance(created.get("key"), dict) else {}
    if args.hand_off:
        if args.json_output:
            return _print_json(created)
        print(f"Created model API key {_quoted(args.name)} ({_clean(key.get('id'))}). Its owner copies it once within "
              "24 hours, with oo keys model reveal or on the API page.")
        return 0
    return output.secret(client, created, f"Created model API key {_quoted(args.name)}", field="secret",
                         key_id=key.get("id"), credential=False)


def model_reveal(client: Client, args) -> int:
    key = _model_key(client, args.key)
    output = _Output(args)
    revealed = output.guard(lambda: client.call("POST", _model_path(key) + "/claim", {}))
    return output.secret(client, revealed, f"Model API key {_quoted(key.get('name') or key['id'])}", field="secret",
                         key_id=key["id"], credential=False)


def model_update(client: Client, args) -> int:
    if args.models is not None and args.all_models:
        raise CliError("conflicting_options", "Use --models or --all-models, not both.")
    body = {**({"name": args.name} if args.name else {}),
            **({"models": _names(args.models)} if args.models is not None else {"models": []} if args.all_models else {}),
            **_owner(args),
            **({"prompt_caching_enabled": args.prompt_caching == "on"} if args.prompt_caching else {}),
            **_budget(args, "budget_duration", "none")}
    if args.model_budgets is not None:
        body["model_budgets_usd"] = args.model_budgets
    key = _model_key(client, args.key)
    return _changed(args, key, client.call("PATCH", _model_path(key), _something(body)))


def model_local_agent(client: Client, args) -> int:
    if args.primary is None and args.transcription is None and args.embedding is None:
        raise CliError("nothing_to_change", "Say what to change: --primary, --transcription or --embedding.")
    key = _model_key(client, args.key, listed=True)
    if not key.get("local_agent_runtime"):
        raise CliError("not_a_local_agent", "That key is not a local agent's; change its models with oo keys model update.")
    config = _local_agent_config(key.get("local_agent_config") or {}, args)
    return _changed(args, key, client.call("PATCH", _model_path(key) + "/local-agent", config))


def model_remove(client: Client, args) -> int:
    deleting = args.model_key_command == "delete"
    key = _model_key(client, args.key, revoked=deleting)
    client.call("DELETE", _model_path(key), query={"permanent": "true"} if deleting else None)
    return _removed(args, key, deleting)


def model_audit(client: Client, args) -> int:
    audit = client.call("GET", MODEL_KEYS + "/route-audit")
    if args.json_output:
        return _print_json(audit)
    keys = audit.get("keys", [])
    if not keys:
        print("No administrator's model API keys to audit.")
        return 0
    rows = [[key.get("name", ""), _verdict(key), _routes(key.get("routes")), str(key.get("calls", 0)),
             ", ".join(f"{kind} {count}" for kind, count in sorted((key.get("call_types") or {}).items())) or "-",
             (key.get("last_used_at") or "never")[:10], key.get("created_by_name") or key.get("created_by") or "",
             key.get("id", "")] for key in keys]
    _print_table(["NAME", "VERDICT", "ROUTES", "CALLS", "CALL TYPES", "LAST USED", "CREATED BY", "ID"], rows)
    covered = audit.get("covered_since")
    print(f"Calls of the last {audit.get('window_days', 30)} days"
          + (f"; the model proxy's log starts {covered[:10]}" if covered else "; the model proxy has logged no calls")
          + ". Narrow a model_only key with oo keys model narrow KEY.", file=sys.stderr)
    return 0


def _verdict(key: dict) -> str:
    if key.get("verdict") != "unknown":
        return key.get("verdict") or ""
    return "unknown: unused" if key.get("reason") == "no_calls" else "unknown: " + ", ".join(key.get("other_call_types") or [])


def _routes(routes) -> str:
    return routes if isinstance(routes, str) else ", ".join(routes or [])


def model_review(client: Client, args) -> int:
    report = client.call("GET", AGENT_KEYS + "/impact")
    keys = report.get("model_keys", [])
    if args.json_output:
        return _print_json({"keys": keys})
    if not keys:
        print("No administrator's model key stops with the person who made it.")
        return 0
    rows = [[key.get("name", ""), (key.get("maker") or {}).get("name") or "maker unknown",
             "paused" if key.get("change") == "stopped" else "pauses on " + (key.get("review_until") or "")[:10],
             key.get("id", "")] for key in keys]
    _print_table(["NAME", "MADE BY", "CHANGE", "ID"], rows)
    print("Keep one an integration needs with oo keys model scope KEY --integration.", file=sys.stderr)
    return 0


def model_scope(client: Client, args) -> int:
    key = _model_key(client, args.key)
    body = {"scope": "integration" if args.integration else "personal"}
    return _changed(args, key, client.call("PUT", f"{MODEL_KEYS}/{key['id']}/scope", body))


def model_narrow(client: Client, args) -> int:
    key = _model_key(client, args.key)
    try:
        narrowed = client.call("POST", _model_path(key) + "/narrow-routes", {})
    except transport.RequestFailure as exc:
        body = exc.details.get("body")
        error = body.get("error") if isinstance(body, dict) else None
        if error == "routes_unknown":
            others = body.get("other_call_types") or []
            why = "it made no calls in the last 30 days" if body.get("reason") == "no_calls" else "it also calls " + ", ".join(others)
            raise CliError("routes_unknown", f"Not narrowed: {why}, so narrowing could stop what uses it. It keeps its routes.",
                           reason=body.get("reason"), other_call_types=others) from None
        if error == "not_an_admin_key":
            raise CliError("not_an_admin_key", "That key isn't an administrator's model API key; OpenOrange keeps its "
                                               "routes itself.") from None
        raise
    if args.json_output:
        return _print_json(narrowed)
    name = _quoted(key.get("name") or key["id"])
    print(f"Narrowed model API key {name} to model routes; its secret stays the same." if narrowed.get("changed")
          else f"Model API key {name} already calls only model routes.")
    return 0


def _model_key(client: Client, value: str, *, revoked: bool = False, listed: bool = False) -> dict:
    """A model API key by its ID, as given (or from the list when listed), or by its alias or name from the list.

    A name means its revoked key with revoked, as deleting needs, and otherwise the key that still works."""
    if _UUID.fullmatch(value) and not listed:
        return {"id": value}
    keys = client.call("GET", MODEL_KEYS).get("keys", [])
    named = [key for key in keys if key.get("name") == value]
    found = [key for key in keys if value in (key.get("id"), key.get("key_alias"))] or \
        [key for key in named if (key.get("status") == "revoked") == revoked] or named
    if len(found) > 1:
        raise CliError("ambiguous_key", "Several keys have that name; use the ID from oo keys model list.",
                       ids=[key.get("id") for key in found])
    if not found:
        raise CliError("key_not_found", "No model API key has that ID, alias or name; see oo keys model list.")
    return found[0]


def _model_path(key: dict) -> str:
    return f"{MODEL_KEYS}/{quote(key['id'], safe='')}"


def _local_agent_config(current: dict, args) -> dict:
    """The local agent's models as the API takes them: what args change, the rest as they are."""
    def model(field: str, option: str):
        value = getattr(args, option)
        if value is None:
            return current.get(field)
        if value == "none" and option == "primary":
            raise CliError("invalid_local_agent", "A local agent always has a --primary model.")
        return None if value == "none" else value
    return {"primary_model": model("primary_model", "primary"),
            "transcription_model": model("transcription_model", "transcription"),
            "embedding_model": model("embedding_model", "embedding")}


def _config_models(config: dict) -> list[str]:
    """A local agent's key calls exactly its models, sorted, as the API checks them."""
    return sorted({model for model in config.values() if model})


# Agent API keys

def agent_list(client: Client, args) -> int:
    listed = client.call("GET", AGENT_KEYS, query={"owner_employee_id": args.owner} if args.owner else None)
    if args.json_output:
        return _print_json(listed)
    keys = listed.get("keys", [])
    if not keys:
        print("No agent API keys.")
        return 0
    rows = [[key.get("name", ""), "revoked" if key.get("revoked_at") else "active",
             ", ".join(agent.get("display_name") or agent.get("bot_id", "") for agent in key.get("agents") or []) or "none",
             "integration key" if key.get("key_scope") == "integration" else key.get("owner_name") or "nobody",
             key.get("id", "")] for key in keys]
    _print_table(["NAME", "STATUS", "AGENTS", "USER", "ID"], rows)
    return 0


def agent_audit(client: Client, args) -> int:
    report = client.call("GET", AGENT_KEYS + "/impact")
    if args.json_output:
        return _print_json(report)
    keys = report.get("keys", [])
    if not keys:
        print("No agent API key stops or shrinks by following its user.")
        return 0
    names = report.get("agents") or {}

    def reach(value: dict) -> str:
        if not value.get("works", True) or not value.get("agents"):
            return "stopped"
        full = set(value.get("full_access") or [])
        return ", ".join(names.get(agent, agent) + (" (full)" if agent in full else "") for agent in value["agents"])

    def user(key: dict) -> str:
        person = key.get("person")
        if not person:
            return "nobody"
        return person.get("name", "") + (" (removed)" if person.get("removed") else "" if person.get("login") else " (no login)")

    def kept(value: dict) -> str:
        # Clem is for people: an integration key never keeps it.
        shown = reach(value) if value.get("agents") else "nothing"
        return shown + ("; Clem: not kept" if value.get("not_kept") else "")

    rows = [[key.get("name", ""), user(key), key.get("change", "") + ("" if key.get("pinned") else ", not pinned"),
             reach(key.get("now") or {}), reach(key.get("personal") or {}), kept(key.get("integration") or {}),
             (key.get("review_until") or "")[:10] or "-", key.get("id", "")] for key in keys]
    _print_table(["NAME", "USER", "CHANGE", "NOW", "AS PERSONAL", "AS INTEGRATION", "REVIEW UNTIL", "ID"], rows)
    print("Keep one an integration needs with oo keys agent scope KEY_ID --integration.", file=sys.stderr)
    return 0


def agent_scope(client: Client, args) -> int:
    key = _agent_key_id(args.key)
    if args.personal and not args.owner:
        raise CliError("owner_required", "A personal key acts as a person: name them with --owner PERSON_ID.")
    if args.integration and args.owner:
        raise CliError("invalid_owner", "An integration key acts as itself: leave out --owner.")
    body = {"scope": "integration"} if args.integration else {"scope": "personal", "owner_employee_id": args.owner}
    return _changed(args, key, client.call("PUT", f"{AGENT_KEYS}/{key['id']}/scope", body))


def agent_show(client: Client, args) -> int:
    return _print_json(client.call("GET", f"{AGENT_KEYS}/{_agent_key_id(args.key)['id']}"))


def agent_create(client: Client, args) -> int:
    agents = _chosen(args.agents, _agents(client)) if args.agents else []
    if not agents:
        raise CliError("nothing_to_reach", "Give the key --agents to chat with.")
    body = {"name": args.name, "botIds": agents, "ownerEmployeeId": args.owner}
    output = _Output(args)
    created = output.guard(lambda: client.call("POST", "/auth/legacy-credentials", body))
    return output.secret(client, created, f"Created agent API key {_quoted(args.name)}", field="secret",
                         key_id=created.get("keyId"))


def agent_update(client: Client, args) -> int:
    key = _agent_key_id(args.key)
    body = {**({"name": args.name} if args.name else {}),
            **({"bot_ids": _chosen(args.agents, _agents(client))} if args.agents else {}),
            **_owner(args),
            **_budget(args, "budget_window", None)}
    if args.agent_budgets is not None:
        body["agent_budgets_usd"] = args.agent_budgets
    return _changed(args, key, client.call("PATCH", f"{AGENT_KEYS}/{key['id']}", _something(body)))


def agent_remove(client: Client, args) -> int:
    key = _agent_key_id(args.key)
    deleting = args.agent_key_command == "delete"
    client.call("DELETE", f"{AGENT_KEYS}/{key['id']}", query={"permanent": "true"} if deleting else None)
    return _removed(args, key, deleting)


def _agent_key_id(value: str) -> dict:
    if not _UUID.fullmatch(value):
        raise CliError("invalid_key_id", "Use the key's ID, from oo keys agent list.")
    return {"id": value.lower()}


# Integration keys

INTEGRATION = {"kind": "integration"}
KEY_TYPES = {"agent_key": "Agent API key", "model_key": "Model API key", "plugin_key": "Plugin key",
             "personal_model_key": "Personal model key", "api_key": "Personal key", "sign_in": "CLI sign-in"}


def integration_list(client: Client, args) -> int:
    listed = client.call("GET", "/auth/keys", query=INTEGRATION)
    if args.json_output:
        return _print_json(listed)
    keys = listed.get("keys", [])
    if not keys:
        print("No integration keys.")
        return 0
    rows = [[key.get("name", ""), KEY_TYPES.get(key.get("type"), key.get("type") or ""),
             str(key.get("integration_at") or "")[:10], str(key.get("last_used_at") or "")[:10] or "never",
             key.get("id", "")] for key in keys]
    _print_table(["NAME", "KIND", "SINCE", "LAST USED", "ID"], rows)
    return 0


def _integration_key(client: Client, value: str) -> dict:
    keys = client.call("GET", "/auth/keys", query=INTEGRATION).get("keys", [])
    found = [key for key in keys if key.get("id") == value.lower()] or [key for key in keys if key.get("name") == value]
    if len(found) > 1:
        raise CliError("ambiguous_key", "Several integration keys have that name; use the ID from oo keys integration "
                                        "list.", ids=[key["id"] for key in found])
    if not found:
        raise CliError("key_not_found", "No integration key has that ID or name; see oo keys integration list.")
    return found[0]


def _route(key: dict) -> str:
    """The key's own route, under /api/v1, which oo's client adds."""
    return str(key["route"]).removeprefix("/api/v1")


def integration_show(client: Client, args) -> int:
    key = _integration_key(client, args.key)
    return _print_json(key if key.get("type") == "plugin_key" else client.call("GET", _route(key)))


def integration_create(client: Client, args) -> int:
    output = _Output(args)
    # An empty --agents is a mistake to name, not a model key (_chosen refuses it).
    if args.agents is not None:
        body = {"name": args.name, "botIds": _chosen(args.agents, _agents(client)), "ownerEmployeeId": None,
                "keyScope": "integration"}
        created = output.guard(lambda: client.call("POST", "/auth/legacy-credentials", body))
        return output.secret(client, created, f"Created integration key {_quoted(args.name)}", field="secret",
                             key_id=created.get("keyId"))
    body = {"name": args.name, "models": [] if args.all_models else _names(args.models), "prompt_caching_enabled": True,
            "delivery": "dashboard_response", "key_scope": "integration"}
    created = output.guard(lambda: client.call("POST", MODEL_KEYS, body))
    key = created.get("key") if isinstance(created.get("key"), dict) else {}
    return output.secret(client, created, f"Created integration key {_quoted(args.name)}", field="secret",
                         key_id=key.get("id"), credential=False)


def integration_update(client: Client, args) -> int:
    key = _integration_key(client, args.key)
    if key.get("type") == "plugin_key":
        raise CliError("plugin_key_unchanged", "A plugin key changes only with its plugin: turn the plugin off and on.")
    if key.get("type") == "agent_key":
        if args.models is not None or args.all_models:
            raise CliError("not_a_model_key", "This is an agent API key: give it --agents.")
        body = {**({"name": args.name} if args.name else {}),
                **({"bot_ids": _chosen(args.agents, _agents(client))} if args.agents is not None else {})}
    else:
        if args.agents is not None:
            raise CliError("not_an_agent_key", "This is a model API key: give it --models or --all-models.")
        if args.models is not None and args.all_models:
            raise CliError("conflicting_options", "Use --models or --all-models, not both.")
        body = {**({"name": args.name} if args.name else {}),
                **({"models": []} if args.all_models else {"models": _names(args.models)} if args.models is not None else {})}
    return _changed(args, key, client.call("PATCH", _route(key), _something(body)))


def integration_revoke(client: Client, args) -> int:
    key = _integration_key(client, args.key)
    client.call("DELETE", _route(key))
    return _removed(args, key, False)


# Shared

def _names(value: str) -> list[str]:
    names = [name.strip() for name in value.split(",") if name.strip()]
    if not names:
        raise CliError("invalid_models", "List models by alias, separated by commas.")
    return names


def _owner(args) -> dict:
    if getattr(args, "no_owner", False):
        return {"owner_employee_id": None}
    return {"owner_employee_id": args.owner} if args.owner else {}


def _budget(args, window_field: str, no_window: str | None) -> dict:
    """--budget (or --no-budget) and --budget-window as the key's budget fields."""
    budget = {}
    if args.no_budget:
        budget["max_budget"] = None
    elif args.budget is not None:
        amount = dollars(args.budget)
        if amount is None or amount < 0:
            raise CliError("invalid_budget", "Give the budget in US dollars, 0 or more, such as 50.")
        budget["max_budget"] = float(amount)
    if args.budget_window:
        budget[window_field] = None if args.budget_window == no_window else args.budget_window
    return budget


def _something(body: dict) -> dict:
    if not body:
        raise CliError("nothing_to_change", "Say what to change; --help lists what can.")
    return body


def _changed(args, key: dict, result: dict) -> int:
    if args.json_output:
        return _print_json(result)
    changed = result.get("key") if isinstance(result.get("key"), dict) else key
    print(f"Updated {_quoted(changed.get('name') or key.get('name') or key['id'])}.")
    return 0


def _removed(args, key: dict, deleting: bool) -> int:
    if args.json_output:
        return _print_json({"deleted" if deleting else "revoked": key["id"]})
    print(f"{'Deleted' if deleting else 'Revoked'} {_quoted(key.get('name') or key['id'])}.")
    return 0
