"""`oo keys` and `oo permissions`: keys and API permissions in plain choices.

Thin wrappers over the existing /api/v1/auth routes. `--access` and
`--agents` become the grants the dashboard makes for the same choice (see
access.py); `--permission ACTION:RESOURCE` gives exact grants instead. The API
authorizes every request as usual.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import re
import sys
from urllib.parse import quote

from . import access, confirm, old_names, person_access, transport
from .errors import CliError

EXPIRY_DAYS = {"1d": 1, "7d": 7, "30d": 30, "90d": 90}
# A service is an enrolled machine, named after the agent it runs.
# How a person is named, wherever the Sunport finds them by it (people_named).
PERSON = ("their name, sign-in email, account ID or person ID (oo people list), or their linked chat account's ID or tag "
          "(@sam, mattermost:@sam)")
TARGETS = {
    "user": f"a person with a login: {PERSON}",
    "agent": "an agent's name or ID",
    "service": "an enrolled machine's name or ID",
}
# A team's permissions are its people's; it has no keys.
PERMISSION_TARGETS = {**TARGETS, "team": "a team's name or ID: everyone in it who is not an administrator holds them"}
EVERYTHING = [{"action": "*", "resource": "*"}]

# The dashboard's words for the choices.
ACCESS_LABELS = {"view": "View only", "chat": "View and chat with agents", "all": "Everything"}
DENY_LABELS = {"view": "Seeing agents", "chat": "Seeing and chatting with agents", "all": "Everything"}
KIND_LABELS = {"api_key": "Personal key", "user_session": "CLI sign-in", "agent_key": "Agent key"}
# The dashboard's words for why an allow adds nothing for its holder, the reasons POST /auth/grants
# gives in adds_nothing; the shared cases keep them equal.
ADDS_NOTHING = {
    "fullAccess": "Adding and changing users needs full access.",
    "peopleInvite": "Only people can use delegated invitations.",
    "peerOwner": "Only the owner can use an agent’s connections to other Sunports. Giving someone else this permission changes nothing.",
    "othersContent": "Other people's request content stays with administrators.",
    "keyValues": "Only people set and remove an agent's keys, so a key never passes through a bot.",
    "auditReaders": "Audit diagnostics require a person's own administrator credential; agents cannot read them.",
    "unchecked": "This permission has no effect.",
}

_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def add_parsers(groups, connection):
    """oo keys and oo permissions; returns oo keys' commands, which oo keys model and oo keys agent join."""
    keys = groups.add_parser("keys", parents=[connection], help="personal keys, CLI sign-ins, and model and agent API keys",
                             description=(
        "Create, rotate and revoke personal API keys, and see or stop CLI sign-ins. A new secret is shown "
        "once; --output FILE keeps it in a protected file.\n\n"
        "A personal key acts as you, limited to the --access you give it (view, chat or all) for --agents, "
        "and expires after --expires. With --agents, all is chat plus what you can do with those agents. "
        "Use it from scripts with oo --token-file FILE. An administrator can "
        "list or revoke another person's keys with --user.\n\n"
        "oo keys model manages the API page's model API keys, for this Sunport's models, and oo keys agent "
        "its agent API keys, for chatting with agents."), epilog=(
        "examples:\n"
        "  oo keys list\n"
        "  oo keys create --name ci --access chat --agents research --expires 90d --output ci-key.json\n"
        "  oo keys rotate ci --output ci-key.json\n"
        "  oo keys revoke ci\n"
        "  oo keys model list\n"
        "  oo keys agent create --name support-site --agents support"))
    key_commands = commands = keys.add_subparsers(dest="keys_command")
    listing = commands.add_parser("list", parents=[connection], help="your keys and sign-ins, or another's")
    _target_options(listing)
    _json_option(listing)
    create = commands.add_parser("create", parents=[connection], help="create a personal key; its secret is shown once")
    create.add_argument("--name", required=True)
    create.add_argument("--expires", choices=tuple(EXPIRY_DAYS), default="30d",
                        help="how long it lasts (default 30d); made with a sign-in, never longer than that has left")
    create.add_argument("--renews", action="store_true",
                        help="move its end --expires ahead each time it is used, and keep it when your sign-in ends; "
                             "only for a key that just reads people (--permission 'people.read:*')")
    _choice_options(create, access_help="view, chat or all (default view)")
    _secret_options(create)
    rotate = commands.add_parser("rotate", parents=[connection], help="replace a personal key's secret")
    rotate.add_argument("key", metavar="KEY", help="key ID or name")
    confirm.risky(rotate, "Replace the secret of the key {key}? The old one stops working at once.")
    _secret_options(rotate)
    create.set_defaults(workflow_secret=True)
    rotate.set_defaults(workflow_secret=True)
    revoke = commands.add_parser("revoke", parents=[connection], help="stop a key or sign-in at once")
    revoke.add_argument("key", metavar="KEY", help="key ID or name")
    confirm.risky(revoke, "Revoke {key}? It stops working at once.")
    _target_options(revoke)
    _json_option(revoke)

    permissions = groups.add_parser("permissions", parents=[connection],
                                    help="API permissions of users, agents, services and teams",
                                    description=(
        "See, add and remove the API permissions of a user, an agent, a service or a team, in the dashboard's "
        "choices, by area or as exact permissions. A deny wins over any allow. A team's permissions are held by "
        "each person in it who is not an administrator, while in it (oo teams).\n\n"
        "These permissions add to the built-in role and agent access. --access view, chat or all with "
        "--agents is the dashboard's choice. AREA:view or AREA:manage is an area as the dashboard's editor "
        "shows it: view sees the area, manage also changes it; a deny of view stops both, a deny of manage "
        "only changing. With --agents, an area's actions on agents, an agent's VM access among them, are on "
        "those agents. --permission ACTION:RESOURCE names one exact permission. oo permissions list shows each area so, or as custom with "
        "its exact permissions. "
        "--access all is the whole API, or with --agents chat plus what is done with those agents (their "
        "settings, model and jobs) and nothing else. You can pass on only access you hold yourself. "
        "An allow that a role check makes useless for its holder, such as requests.content for anyone who is "
        "not an administrator, is still added, with a note saying so.\n\n"
        "--permission sunport.observe:* on an agent connected from elsewhere: let this agent read the Sunport's "
        "health: services, servers, updates and error counts. No messages, keys, people or spend (oo sunport "
        "health). It has none until an administrator gives it, and only an administrator may.\n\n"
        "People change permissions. The one agent that may is Clem, for the person who asked it: it "
        "changes them as that person, with their own permissions, and some changes wait for an "
        "administrator's click. Any other agent, told by the person in their own chat with it to give someone "
        "Chat with one agent (--user NAME --access chat --agents ID) or sign-in at one app (--user NAME --permission "
        "services.use:services/HOSTNAME), asks: exit 3, and that person answers a card, or the administrators do "
        "where that person may not give it. Nothing is given before a yes there."), epilog=(
        "examples:\n"
        "  oo permissions list --agent research\n"
        "  oo permissions add --agent research --access chat --agents support\n"
        "  oo permissions add --user alex agents:manage hosts:view --agents research\n"
        "  oo permissions add --user alex --deny --access all\n"
        "  oo permissions add --team Sales --permission billing.read:*\n"
        "  oo permissions add --user ACCOUNT_ID --permission people.invite:*\n"
        "  oo permissions add --agent claude --permission sunport.observe:*\n"
        "  oo permissions remove PERMISSION_ID"))
    commands = permissions.add_subparsers(dest="permissions_command")
    listing = commands.add_parser("list", parents=[connection], help="explicit permissions; yours by default")
    _target_options(listing, kinds=PERMISSION_TARGETS)
    _json_option(listing)
    add = commands.add_parser("add", parents=[connection], help="allow or deny a choice or exact permissions",
                              description="Allow or deny a choice or exact permissions. For an agent connected through "
                                          "Agent trust, use --access chat with --agents naming only IDs with "
                                          "canReceive set to true in oo workloads list. A grant cannot change eligibility. "
                                          "--permission agents.full_access:agents/ID also gives it full access on one of them.")
    _target_options(add, required=True, kinds=PERMISSION_TARGETS)
    add.add_argument("areas", nargs="*", metavar="AREA:LEVEL",
                     help="areas to view or manage, written together, such as agents:manage billing:view")
    effect = add.add_mutually_exclusive_group()
    effect.add_argument("--allow", dest="effect", action="store_const", const="allow",
                        help="allow (default)")
    effect.add_argument("--deny", dest="effect", action="store_const", const="deny",
                        help="deny; a deny wins over any allow")
    add.set_defaults(effect="allow")
    _choice_options(add, access_help="view, chat or all")
    person_access.asked_in_option(add)
    _json_option(add)
    remove = commands.add_parser("remove", parents=[connection], help="remove permissions by ID")
    remove.add_argument("ids", nargs="+", metavar="ID",
                        help="permission IDs from oo permissions list; commas also separate them")
    confirm.risky(remove, lambda args: f"Remove the permissions {', '.join(args.ids)}?")
    _json_option(remove)
    return key_commands


def _target_options(parser, *, required: bool = False, kinds: dict = TARGETS) -> None:
    target = parser.add_mutually_exclusive_group(required=required)
    for kind, text in kinds.items():
        target.add_argument(f"--{kind}", metavar="NAME", help=text)


def _choice_options(parser, *, access_help: str) -> None:
    parser.add_argument("--access", choices=access.ACCESS_LEVELS, help=access_help)
    parser.add_argument("--agents", metavar="A,B", help="agent IDs or names (default all agents)")
    parser.add_argument("--permission", action="append", metavar="ACTION:RESOURCE",
                        help="an exact permission instead of --access and --agents; repeatable")


def _secret_options(parser) -> None:
    parser.add_argument("--output", metavar="FILE", help="write the key to a protected credential file instead")
    parser.add_argument("--overwrite", action="store_true")
    _json_option(parser)


def _json_option(parser) -> None:
    parser.add_argument("--json", action="store_true", dest="json_output", help="print the API's JSON")


class Client:
    """JSON calls to the versioned API with one credential."""

    def __init__(self, credential) -> None:
        self.credential = credential
        self._me: dict | None = None

    def me(self) -> dict:
        """GET /auth/me, read once per command."""
        if self._me is None:
            self._me = self.call("GET", "/auth/me")
        return self._me

    def call(self, method: str, path: str, body: dict | None = None, query: dict | None = None, *,
             long_wait: bool = False) -> dict:
        """One call. LONG_WAIT: the answer comes only when the work is done, so wait as long as any request may."""
        waits = {"timeout_seconds": transport.MAX_TIMEOUT_SECONDS,
                 "max_time_seconds": transport.MAX_MAX_TIME_SECONDS} if long_wait else {}
        raw = transport.run_buffered(transport.Request(
            method=method, path="/api/v1" + path, base_url=self.credential.origin, token=self.credential.token,
            json_value=body, queries=tuple(f"{name}={value}" for name, value in (query or {}).items()), **waits,
        ))
        if not raw:
            return {}
        try:
            value = transport.decode_json(raw)
        except (ValueError, UnicodeError):
            value = None
        if not isinstance(value, dict):
            raise CliError("invalid_response", "The API returned an unexpected response.")
        return value


def run(args, credential) -> int:
    client = Client(credential)
    if args.group == "keys":
        commands = {"list": keys_list, "create": keys_create, "rotate": keys_rotate, "revoke": keys_revoke}
        return commands[args.keys_command](client, args)
    commands = {"list": permissions_list, "add": permissions_add, "remove": permissions_remove}
    return commands[args.permissions_command](client, args)


# Keys

def _following(client: Client, person: str | None) -> list:
    """The agent and model API keys that follow the person too (GET /auth/keys); none from a Sunport that predates it."""
    try:
        listed = client.call("GET", "/auth/keys", query={"kind": "personal", **({"person": person} if person else {})})
    except transport.RequestFailure as exc:
        if exc.code != "api_not_found":
            raise
        return []
    return [key for key in listed.get("keys", []) if key.get("type") not in {"api_key", "sign_in"}]


def keys_list(client: Client, args) -> int:
    principal = _principal(client, args)
    listed = client.call("GET", "/auth/credentials", query=_principal_query(principal))
    person = (principal or {}).get("employee_id")
    others = _following(client, person) if not principal or (principal.get("kind") == "user" and person) else []
    if args.json_output:
        return _print_json({**listed, "other_keys": others})
    keys = listed.get("credentials", [])
    if not keys and not others:
        print("No keys or sign-ins.")
        return 0
    if not keys:
        _print_others(others)
        return 0
    # Another principal's keys read as an administrator's choices would.
    held = EVERYTHING if principal else _held(client)
    key_grants = [grant for key in keys for grant in _current(key.get("permission_grants") or [])]
    agent_ids = (_named_agents(key_grants) if (principal or {}).get("scoped_user")
                 else [agent["id"] for agent in _agents(client)])
    rows = [[key.get("name", ""), KIND_LABELS.get(key.get("credential_kind"), "Personal key"),
             _describe(_current(key.get("permission_grants") or []), held, agent_ids, own=principal is None),
             _status(key), _expires(key), _date(key.get("last_used_at")) or "never",
             key.get("id", "")] for key in keys]
    _print_table(["NAME", "KIND", "ACCESS", "STATUS", "EXPIRES", "LAST USED", "ID"], rows)
    if others:
        print()
        _print_others(others)
    return 0


OTHER_KINDS = {"agent_key": "Agent API key", "model_key": "Model API key", "personal_model_key": "Personal model key"}


def _print_others(keys: list[dict]) -> None:
    """Agent and model API keys that follow the person too, each managed where it always was."""
    print("Agent and model API keys that follow you (oo keys agent, oo keys model, oo models key):")
    _print_table(["NAME", "KIND", "LAST USED", "ID"], [[key.get("name", ""), OTHER_KINDS.get(key.get("type"), ""),
                                                      str(key.get("last_used_at") or "")[:10] or "never", key.get("id", "")]
                                                     for key in keys])


def keys_create(client: Client, args) -> int:
    permissions = _exact_list(args)
    if permissions is None:
        permissions, _ = _choice(args, "allow", _held(client), _agents(client))
    _check_size(permissions)
    output = _Output(args)
    created = output.guard(lambda: client.call("POST", "/auth/credentials", {
        "name": args.name, "expires_in": EXPIRY_DAYS[args.expires] * 86400, "permissions": _sent(permissions),
        **({"renews": True} if args.renews else {}),
    }))
    note = (f"That is sooner than --expires {args.expires}: this key can't outlast the sign-in or key that made it, "
            "and stops when that one ends.") if created.get("shortened") else ""
    return output.secret(client, created, f"Created personal key {_quoted(args.name)}", note=note)


def keys_rotate(client: Client, args) -> int:
    key = _find_key(client, args.key, None)
    output = _Output(args)
    path = f"/auth/credentials/{quote(key['id'], safe='')}/rotate"
    created = output.guard(lambda: client.call("POST", path, {}))
    name = _quoted(key.get("name") or key["id"])
    return output.secret(client, created, f"Rotated {name}; the old secret stopped working")


def keys_revoke(client: Client, args) -> int:
    principal = _principal(client, args)
    key = _find_key(client, args.key, principal)
    current = client.call("GET", "/auth/me").get("credential") or {}
    if current.get("id") == key["id"]:
        raise CliError("current_credential",
                       "This command is signed in with that credential; use oo auth logout to revoke it.")
    client.call("DELETE", f"/auth/credentials/{quote(key['id'], safe='')}")
    if args.json_output:
        return _print_json({"revoked": key["id"]})
    print(f"Revoked {_quoted(key.get('name') or key['id'])}.")
    return 0


def _find_key(client: Client, value: str, principal: dict | None) -> dict:
    listed = client.call("GET", "/auth/credentials", query=_principal_query(principal)).get("credentials", [])
    by_id = [key for key in listed if key.get("id") == value]
    if by_id:
        return by_id[0]
    if _UUID.fullmatch(value):
        # Not in the list: the API decides whether this caller may use it.
        return {"id": value}
    named = [key for key in listed if key.get("name") == value and not key.get("revoked_at")]
    if len(named) > 1:
        raise CliError("ambiguous_key", "Several keys have that name; use the ID from oo keys list.",
                       ids=[key["id"] for key in named])
    if not named:
        raise CliError("key_not_found", "No active key has that ID or name; see oo keys list.")
    return named[0]


class _Output:
    """Where a new secret goes: stdout once, or a protected credential file."""

    def __init__(self, args) -> None:
        self.args = args
        # Check the file before the key exists, so a bad path never loses a secret.
        self.target = transport._OutputTarget(args.output, args.overwrite) if args.output else None

    def guard(self, create):
        try:
            return create()
        except BaseException:
            if self.target:
                self.target.abort()
            raise

    def secret(self, client: Client, created: dict, headline: str, *, field: str = "access_token",
               key_id: str | None = None, credential: bool = True, note: str = "") -> int:
        """Show created[field] once, or keep it in the file: as a credential for oo --token-file, or by itself."""
        token = created.get(field)
        key_id = key_id or created.get("credential_id")
        if not isinstance(token, str):
            if self.target:
                self.target.abort()
            raise CliError("invalid_response", "The API returned no key.")
        expires = _date(created.get("expires_at"))
        headline = f"{headline} ({key_id}), expires {expires or 'never'}.{note and ' ' + note}"
        if self.target:
            saved = {"version": 1, "origin": client.credential.origin, "token": token} if credential else None
            try:
                self.target.write(((json.dumps(saved) if saved else token) + "\n").encode())
                self.target.commit()
            except transport.RequestFailure as exc:
                # The key exists but its secret is lost: say which one to revoke.
                self.target.abort()
                exc.details["credential_id"] = key_id
                raise
            shown = {key: value for key, value in created.items() if key != field}
            if self.args.json_output:
                return _print_json({**shown, "output": self.args.output})
            print(f"{headline} Saved to {self.args.output}" + ("; use it with oo --token-file." if saved else "."))
            return 0
        if self.args.json_output:
            return _print_json(created)
        print(f"{headline} Copy the key now: it is not shown again.", file=sys.stderr)
        print(token)
        return 0


# Permissions

def permissions_list(client: Client, args) -> int:
    principal = _principal(client, args)
    listed = client.call("GET", "/auth/grants", query=_principal_query(principal))
    if args.json_output:
        return _print_json(listed)
    grants = _current(listed.get("grants", []))
    if not grants:
        print("No extra permissions. The built-in role and agent access still apply.")
        return 0
    me = client.me()
    held = _current(me.get("permissions", {}).get("grants", []))
    # A person's and a team's people hold some permissions by role, which an area's allow may leave out.
    person = (principal or me.get("principal") or {}).get("kind") in ("user", "team")
    agent_ids = (_named_agents(grants) if (principal or {}).get("scoped_user")
                 else [agent["id"] for agent in _agents(client)])
    rows = [[row["effect"], _row_access(row) if row["choice"] else _area_access(row["grants"], person),
             ",".join(grant["id"] for grant in row["grants"])]
            for row in access.rows_by_area(access.group_grants(grants, held, agent_ids))]
    _print_table(["EFFECT", "ACCESS", "IDS"], rows)
    return 0


def permissions_add(client: Client, args) -> int:
    try:
        return _permissions_add(client, args)
    except transport.RequestFailure as exc:
        if not given_by_people(client, exc):
            raise
        return person_access.ask_for_another(args, exc, args.user, _askable(client, args), _in_words(args))


def given_by_people(client: Client, exc: transport.RequestFailure) -> bool:
    """Whether an agent was refused what a person gives; a person's own refusal stays as it is."""
    body = exc.details.get("body")
    return exc.code == "api_forbidden" and isinstance(body, dict) and body.get("error") in person_access.GIVEN_BY_PEOPLE \
        and by_agent(client)


def by_agent(client: Client) -> bool:
    """Whether an agent's credential runs this."""
    try:
        return (client.me().get("principal") or {}).get("kind") == "agent"
    except transport.RequestFailure:
        return False


def _askable(client: Client, args) -> list | None:
    """What an agent asks for instead of giving it: Chat with the agents named, or the exact permissions. The Sunport says
    which of those may be asked for."""
    if not args.user or args.effect != "allow" or args.areas:
        return None
    if args.permission:
        return _exact_list(args)
    if args.access != "chat" or not args.agents:
        return None
    return chat_on(client, args.agents.split(","))


def chat_on(client: Client, names: list[str]) -> list:
    """Chat with the agents NAMES say, by ID or name, as exact permissions."""
    try:
        agents = _agents(client)
    except transport.RequestFailure:
        agents = []
    asked = []
    for name in filter(None, (item.strip() for item in names)):
        found = [agent["id"] for agent in agents if name == agent["id"]] or \
            [agent["id"] for agent in agents if name.casefold() == str(agent["name"]).casefold()]
        # One it can't see goes as written: the card says when there is no such agent.
        asked += [{"action": action, "resource": f"agents/{found[0] if len(found) == 1 else name}"}
                  for action in ("agents.read", "agents.chat")]
    return asked


def _in_words(args) -> str:
    """The change as a person would ask Clem for it."""
    kind = next(kind for kind in PERMISSION_TARGETS if getattr(args, kind, None))
    whom = getattr(args, kind) if kind == "user" else f"the {kind} {getattr(args, kind)}"
    what = ", ".join([*args.areas, *(args.permission or []), *([f"{args.access} access"] if args.access else [])])
    return f"{'Give' if args.effect == 'allow' else 'Deny'} {whom} {what}{f' on {args.agents}' if args.agents else ''}"


def _permissions_add(client: Client, args) -> int:
    levels = _area_levels(args)
    permissions = _exact_list(args, args.effect, areas=bool(levels))
    if permissions is None and not levels and not args.access:
        # Unlike a new key, a permission has no safe default: say what it is.
        raise CliError("access_required", "Say what to allow or deny: --access view|chat|all, AREA:view|manage, "
                       "or --permission ACTION:RESOURCE.")
    principal = _principal(client, args)
    choice = None
    if levels:
        agents = _named(args, args.effect, _held(client) if args.effect == "allow" else [], _agents(client)) \
            if args.agents else "all"
        exact = permissions or []
        permissions = access.custom_permissions(
            [action for area, level in levels for action in access.area_actions(area, level, args.effect)],
            agents, args.effect, exact)
        what = _with_agents(", ".join([*(f"{area}:{level}" for area, level in levels),
                                       *([_exact_text(exact, effect=False)] if exact else [])]),
                            {"agents": agents}, permissions)
    elif permissions is None and (principal or {}).get("scoped_user") and args.effect == "allow" \
            and args.access == "chat" and args.agents:
        agents = [item.strip() for item in args.agents.split(",") if item.strip()]
        permissions = [{"action": action, "resource": f"agents/{agent}"} for agent in agents
                       for action in ("agents.read", "agents.chat")]
        choice = {"access": "chat", "agents": agents}
    elif permissions is None:
        if principal and principal.get("connected") and args.effect == "allow" and args.access == "all":
            raise CliError("connected_agent_access", "An agent connected from elsewhere can't be given everything: "
                           "use --access chat or view, with --agents. Seeing what an agent is doing is "
                           "--permission agents.activity:agents/ID. Only an administrator lets it read the Sunport's "
                           "health, with --permission sunport.observe:*.")
        permissions, choice = _choice(args, args.effect, _held(client), _agents(client))
        if principal and (principal.get("connected") or principal.get("as_owner")):
            # As the dashboard does: a plain choice gives it its agents only, not the models a person's view
            # brings, which the API refuses for it (connected_agent_permission); the Sunport's health is its own grant.
            # An agent's owner gives another agent Chat on theirs alone, so the same.
            permissions = [grant for grant in permissions if grant["action"].startswith("agents.")]
    _check_size(permissions)
    added = client.call("POST", "/auth/grants", {
        "principal": {"kind": principal["kind"], "id": principal["id"]}, "permissions": _sent(permissions),
    })
    if args.json_output:
        return _print_json(added)
    if not levels:
        what = _row_access({"effect": args.effect, "grants": permissions, "choice": choice})
    count = f"{len(permissions)} permission{'s' if len(permissions) != 1 else ''}"
    name = _quoted(principal.get("display_name") or principal["id"])
    # A person's email tells two people with one name apart; an older API sends none.
    if principal.get("email"):
        name += f" <{_clean(principal['email'])}>"
    print(f"Added {count} for {name} ({principal['kind']}): {args.effect} {what}.")
    # As the dashboard's Change access says: an agent connected from elsewhere sends what it reads to its vendor.
    if principal.get("connected") and args.effect == "allow" and any(
            grant["action"] in ("megabrain.read", "megabrain.write") for grant in permissions):
        print(f"What {name} reads in Megabrain goes to its vendor, the service it runs on.")
    # An older API sends no adds_nothing.
    for note in added.get("adds_nothing") or []:
        print(f"{_clean(note['permission'])} adds nothing for {name}: {_clean(ADDS_NOTHING.get(note['reason'], note['reason']))}")
    return 0


def permissions_remove(client: Client, args) -> int:
    ids = [item for value in args.ids for item in value.split(",") if item]
    if not ids or any(not _UUID.fullmatch(item) for item in ids):
        raise CliError("invalid_permission_id", "Use the permission IDs from oo permissions list.")
    removed = []
    for grant in dict.fromkeys(ids):
        try:
            client.call("DELETE", f"/auth/grants/{grant}")
        except transport.RequestFailure as exc:
            # Earlier removals stay done; say which ones.
            exc.details["removed"] = removed
            raise
        removed.append(grant)
    if args.json_output:
        return _print_json({"removed": removed})
    print(f"Removed {len(removed)} permission{'s' if len(removed) != 1 else ''}.")
    return 0


# Shared

def _held(client: Client) -> list:
    return _current(client.me().get("permissions", {}).get("grants", []))


def _current(grants: list) -> list:
    """Grants under their actions' current names: a key or grant made before the rename may say instance.read."""  # old-names
    return [{**grant, "action": _current_action(grant["action"])} for grant in grants]


def _current_action(action: str) -> str:
    return old_names.PERMISSION_ACTIONS.get(action, action)


def _sent(grants: list) -> list:
    """Grants under the names every Sunport accepts: the old ones where they had one (old_names)."""  # old-names
    actions = {new: old for old, new in old_names.PERMISSION_ACTIONS.items()}
    kinds = {new: old for old, new in old_names.PERMISSION_RESOURCES.items()}

    def sent(grant: dict) -> dict:
        kind, slash, path = grant["resource"].partition("/")
        return {**grant, "action": actions.get(grant["action"], grant["action"]),
                "resource": (kinds.get(kind, kind) if slash else kind) + slash + path}
    return [sent(grant) for grant in grants]


def _named_agents(grants: list) -> list:
    """The agents these grants name: a bot's administrator may not list the Sunport's agents."""
    return sorted({grant["resource"].split("/", 1)[1] for grant in grants if grant["resource"].startswith("agents/")})


def people_named(client: Client, value: str) -> list:
    """The people with a login whom `value` names, as the Sunport decides it: by an ID or email, else by full name or by
    the tag of a linked chat account. `scoped_user` marks them for a caller who may not list everyone."""
    answer = client.call("GET", "/auth/principals", query={"person": value})
    named = [item for item in answer.get("principals", []) if item.get("kind") == "user"]
    if "manages" in answer:
        return [dict(person, scoped_user=not answer["manages"]) for person in named]
    # A Sunport that doesn't say so yet, nor finds anyone by a chat account: whoever may list everyone compares here.
    try:
        everyone = client.call("GET", "/auth/principals").get("principals", [])
    except transport.RequestFailure as exc:
        if not _refused(exc):
            raise
        return [dict(person, scoped_user=True) for person in named]
    folded = value.casefold()

    def matching(*fields: str) -> list:
        return [item for item in everyone if item.get("kind") == "user"
                and folded in (str(item.get(field) or "").casefold() for field in fields)]
    return matching("id", "employee_id") or matching("display_name", "email")


def several_people(found: list) -> CliError:
    """What a name of several people answers: each with what tells them apart. Only who may list everyone sees emails."""
    return CliError("ambiguous_user", "Several people have that name; use an ID.",
                    ids=[item["id"] for item in found],
                    matches=[{"id": item["id"], "person": item.get("employee_id"), "name": item.get("display_name"),
                              "email": item.get("email")} for item in found])


def nobody() -> CliError:
    # Permissions are a login's, as an agent's owner holds theirs: someone invited holds none until they sign up.
    return CliError("user_not_found", "No one with an active login here has that name, email, ID or chat tag. A tag counts "
                    "only for a linked chat account, while its app confirms it: try their full name. Someone invited gets "
                    "permissions once they have signed up: oo people list shows who has a login.")


def _refused(exc: transport.RequestFailure) -> bool:
    body = exc.details.get("body")
    return exc.code == "api_forbidden" and isinstance(body, dict) and body.get("error") in {
        "permission_denied", person_access.REFUSAL}


def _principals(client: Client, kind: str) -> list:
    try:
        return client.call("GET", "/auth/principals").get("principals", [])
    except transport.RequestFailure as exc:
        if not _refused(exc) or kind != "agent":
            raise
    # An agent's owner, who lists no principals, names another agent from the directory: they may give it Chat on
    # an agent they own, and the API says if not.
    return [{"kind": "agent", "id": agent["id"], "display_name": agent.get("name") or agent["id"], "as_owner": True,
             **({"connected": True} if agent.get("kind") == "connected" else {})}
            for agent in client.call("GET", "/agent-directory").get("agents", [])]


def _agents(client: Client) -> list:
    """The agents the caller can see, as the dashboard lists them, and an agent caller itself.

    GET /agents leaves out the agent asking, which works with the others, but it sees itself: Clem
    may give another agent chat with Clem.
    """
    agents = [{"id": agent["id"], "name": agent.get("display_name") or agent["id"]}
              for agent in client.call("GET", "/agents").get("agents", [])]
    caller = client.me().get("principal") or {}
    if caller.get("kind") == "agent" and caller.get("id") and all(agent["id"] != caller["id"] for agent in agents):
        agents.append({"id": caller["id"], "name": caller.get("display_name") or caller["id"]})
    return agents


def _principal(client: Client, args) -> dict | None:
    """The user (people_named), agent, service or team a command names, the last three by ID or unique name."""
    kind = next((kind for kind in PERMISSION_TARGETS if getattr(args, kind, None)), None)
    if not kind:
        return None
    value = getattr(args, kind)
    if kind == "user":
        found = people_named(client, value)
        if len(found) != 1:
            raise several_people(found) if found else nobody()
        return found[0]
    candidates = [item for item in _principals(client, kind) if item.get("kind") == kind]
    found = [item for item in candidates if value == item.get("id")] or \
        [item for item in candidates if value.casefold() == str(item.get("display_name", "")).casefold()]
    if len(found) > 1:
        raise CliError(f"ambiguous_{kind}", f"Several {kind}s have that name; use an ID.",
                       ids=[item["id"] for item in found])
    if not found:
        raise CliError(f"{kind}_not_found", f"No {kind} has that name or ID.")
    return found[0]


def _principal_query(principal: dict | None) -> dict | None:
    return {"principal_kind": principal["kind"], "principal_id": principal["id"]} if principal else None


def _exact_list(args, effect: str | None = None, *, areas: bool = False) -> list | None:
    """--permission rows, checked before anything is sent; None without them. --agents goes with areas beside them."""
    if not args.permission:
        return None
    if args.access or (args.agents and not areas):
        raise CliError("conflicting_options", "Use --permission on its own, or --access and --agents.")
    return [{**exact_permission(value), **({"effect": effect} if effect else {})} for value in args.permission]


def exact_permission(value: str) -> dict:
    action, _, resource = value.partition(":")
    action = _current_action(action)
    known = action == "*" or action in access.API_ACTIONS or (
        action.endswith(".*") and any(item.startswith(action[:-1]) for item in access.API_ACTIONS))
    if not known or not resource:
        raise CliError("invalid_permission", "Write each --permission as ACTION:RESOURCE, "
                       "for example agents.read:agents/sales or models.read:*.")
    return {"action": action, "resource": resource}


def _area_levels(args) -> list[tuple[str, str]]:
    """AREA:LEVEL arguments, checked before anything is sent."""
    levels = []
    for value in args.areas:
        area, _, level = value.partition(":")
        if level not in access.AREA_LEVELS or not access.area_actions(area, level, args.effect):
            raise CliError("invalid_area", "Write each area as AREA:view or AREA:manage, such as agents:manage or "
                           "billing:view; API permissions (access) has only manage.",
                           areas=[area for area in access.PERMISSION_AREAS
                                  if any(access.area_actions(area, level) for level in access.AREA_LEVELS)])
        levels.append((area, level))
    if levels and args.access:
        raise CliError("conflicting_options", "Use AREA:LEVEL or --access, not both.")
    return levels


def _choice(args, effect: str, held: list, agents: list) -> tuple[list, dict]:
    """The grants for --access and --agents, made the way the dashboard makes them."""
    agent_ids = [agent["id"] for agent in agents]
    level = args.access or "view"
    if effect == "deny":
        chosen = _named(args, effect, held, agents)
        return access.deny_permissions(level, chosen), {"access": level, "agents": chosen}
    if level not in access.available_access(held, agent_ids):
        raise CliError("access_unavailable", "You can't pass that access on: you don't hold it.")
    chosen = _named(args, effect, held, agents)
    return access.choice_permissions(level, chosen, held, agent_ids), {"access": level, "agents": chosen}


def _named(args, effect: str, held: list, agents: list):
    """--agents among those one may name: any agent for a deny, those they can see for an allow."""
    if effect == "allow":
        visible = set(access.visible_agents(held, [agent["id"] for agent in agents]))
        agents = [agent for agent in agents if agent["id"] in visible]
    return _chosen(args.agents, agents)


def _chosen(value: str | None, agents: list):
    """--agents as agent IDs in list order, or "all" without it."""
    if value is None:
        return "all"
    names = [name.strip() for name in value.split(",") if name.strip()]
    if not names:
        raise CliError("invalid_agents", "List agents by ID or name, separated by commas.")
    chosen = set()
    for name in names:
        found = [agent for agent in agents if agent["id"] == name] or \
            [agent for agent in agents if str(agent["name"]).casefold() == name.casefold()]
        if len(found) != 1:
            raise CliError("unknown_agent", "Each --agents entry must name one agent you can see, by ID or name.")
        chosen.add(found[0]["id"])
    return [agent["id"] for agent in agents if agent["id"] in chosen]


def _check_size(permissions: list) -> None:
    if not permissions:
        raise CliError("nothing_to_grant", "You hold none of that access, so there is nothing to pass on.")
    if len(permissions) > access.MAX_PERMISSIONS:
        raise CliError("too_many_permissions", "That would need more than 100 permissions; choose fewer agents.")


def _describe(grants: list, held: list, agent_ids: list, *, own: bool) -> str:
    choice = access.describe_permissions(grants, held, agent_ids)
    if not choice:
        return _exact_text(grants)
    label = "Everything you can do" if choice["access"] == "all" and own else ACCESS_LABELS[choice["access"]]
    if choice["access"] == "all" and choice["agents"] == "all":
        return label
    return _with_agents(label, choice, grants)


def _row_access(row: dict) -> str:
    choice = row["choice"]
    if not choice:
        return _exact_text(row["grants"], effect=False)
    label = (DENY_LABELS if row["effect"] == "deny" else ACCESS_LABELS)[choice["access"]]
    if choice["access"] == "all" and choice["agents"] == "all":
        return label
    return _with_agents(label, choice, row["grants"])


def _area_access(grants: list, person: bool) -> str:
    """One area's exact grants as the dashboard's editor shows them: AREA:LEVEL, or AREA:custom and the grants."""
    area = access.action_area(grants[0]["action"])
    if area not in access.PERMISSION_AREAS:
        return _exact_text(grants, effect=False)
    level = access.area_level(grants, person)
    if not level:
        return f"{area}:custom {_exact_text(grants, effect=False)}"
    return _with_agents(f"{area}:{level['level']}", level, grants)


def _with_agents(label: str, choice: dict, grants: list) -> str:
    if not access.reaches_agents(grants):
        return label
    agents = choice["agents"]
    return f"{label} · {'All agents' if agents == 'all' else ', '.join(agents)}"


def _exact_text(grants: list, *, effect: bool = True) -> str:
    """Exact grants in the --permission syntax."""
    return ", ".join(("deny " if effect and grant.get("effect") == "deny" else "")
                     + f"{grant['action']}:{grant['resource']}" for grant in grants) or "nothing"


def _expires(key: dict) -> str:
    """When a key ends: "while used" for one each use moves ahead (a sign-in, a Mattermost plugin's key)."""
    if key.get("renews") and _status(key) == "active":
        return "renews while used"
    return _date(key.get("expires_at")) or "never"


def _status(key: dict) -> str:
    if key.get("revoked_at"):
        return "revoked"
    expires = _parse_time(key.get("expires_at"))
    return "expired" if expires and expires <= datetime.now(timezone.utc) else "active"


def _parse_time(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _date(value) -> str | None:
    parsed = _parse_time(value)
    return parsed.astimezone(timezone.utc).date().isoformat() if parsed else None


def _clean(value) -> str:
    """Text from the API, with control characters shown as escapes, not sent to the terminal."""
    return "".join(character if character.isprintable() else repr(character)[1:-1] for character in str(value))


def _quoted(value) -> str:
    return f'"{_clean(value)}"'


def _print_table(headers: list, rows: list) -> None:
    rows = [[_clean(cell) for cell in row] for row in [headers, *rows]]
    widths = [max(len(row[index]) for row in rows) for index in range(len(headers))]
    for row in rows:
        print("  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip())


def _print_json(value) -> int:
    print(json.dumps(value, ensure_ascii=True))
    return 0
