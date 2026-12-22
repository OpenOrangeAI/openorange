"""OpenOrange API permissions as the dashboard's plain choices.

"View only", "View and chat with agents" and "Everything", on all agents or
chosen ones, become the API's action/resource grants exactly as the dashboard
makes them: this is a port of the dashboard's own permission choices, and
shared test cases hold both to the same answers. The
API checks every grant again; these only decide what a command asks for and
how it describes what exists.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

Permission = dict
# Every agent ("all"), or the IDs of the chosen ones.
AgentChoice = Union[str, Sequence[str]]

# The plain choices, from least to most.
ACCESS_LEVELS = ("view", "chat", "all")

# The API's action catalog; the shared cases keep it equal to the dashboard's.
API_ACTIONS = (
    "agents.read", "agents.chat", "agents.full_access", "agents.dashboard", "agents.create", "agents.update", "agents.delete",
    "agents.access", "agents.credentials", "agents.directory", "agents.peers", "agents.activity",
    "connections.read", "connections.write",
    "models.read", "models.write", "models.key", "people.read", "people.write", "people.invite", "people.feedback",
    "access.manage",
    "credentials.read", "credentials.create", "credentials.revoke", "credentials.manage",
    "billing.read", "billing.write", "services.read", "services.write", "services.use", "settings.read", "settings.write",
    "hosts.read", "hosts.manage", "hosts.vm.read", "hosts.vm.admin", "hosts.routes.manage", "hosts.routes.public",
    "hosts.machines", "sunport.read", "sunport.observe", "sunport.manage", "sunport.root",
    "audit.read", "jobs.read", "jobs.create", "approvals.read", "approvals.decide",
    "requests.read", "requests.content", "recovery.read", "recovery.manage",
    "environments.read", "environments.create", "environments.use", "environments.delete", "environments.manage",
    "namespace.read", "namespace.manage",
    "browsers.view", "browsers.use", "browsers.manage",
    "megabrain.read", "megabrain.write", "megabrain.manage",
    "mattermost.read",
)

# The most grants one key or one change may carry, as the API accepts.
MAX_PERMISSIONS = 100


def _effect(grant: Permission) -> str:
    effect = grant.get("effect")
    return "allow" if effect is None else effect


def action_matches(pattern: str, action: str) -> bool:
    return pattern == "*" or pattern == action or (pattern.endswith(".*") and action.startswith(pattern[:-1]))


def resource_matches(pattern: str, resource: str) -> bool:
    return pattern == "*" or pattern == resource or (pattern.endswith("/*") and resource.startswith(pattern[:-1]))


def _covers(parent: Permission, child: Permission) -> bool:
    return (parent.get("effect") != "deny" and action_matches(parent["action"], child["action"])
            and resource_matches(parent["resource"], child["resource"]))


def _overlaps(left: Permission, right: Permission) -> bool:
    actions = action_matches(left["action"], right["action"]) or action_matches(right["action"], left["action"])
    resources = (resource_matches(left["resource"], right["resource"])
                 or resource_matches(right["resource"], left["resource"]))
    return actions and resources


def can_grant(held: Sequence[Permission], wanted: Permission) -> bool:
    """Whether someone holding `held` may pass `wanted` on: the API's rule for one layer."""
    if wanted.get("effect") == "deny":
        return True
    return (any(_covers(grant, wanted) for grant in held)
            and not any(grant.get("effect") == "deny" and _overlaps(grant, wanted) for grant in held))


def allows(grants: Sequence[Permission], action: str, resource: str) -> bool:
    """Whether `grants` allow one action on one resource. Deny wins."""
    matching = [grant for grant in grants
                if action_matches(grant["action"], action) and resource_matches(grant["resource"], resource)]
    return (any(grant.get("effect") != "deny" for grant in matching)
            and not any(grant.get("effect") == "deny" for grant in matching))


def visible_agents(grants: Sequence[Permission], agent_ids: Sequence[str]) -> list[str]:
    """The agents, among `agent_ids`, that `grants` let someone see."""
    return [agent for agent in agent_ids if allows(grants, "agents.read", f"agents/{agent}")]


def _namespaces() -> list[str]:
    return list(dict.fromkeys(action.split(".")[0] for action in API_ACTIONS))


# What "Everything" gives on each chosen agent, as the API checks that agent's own operations on
# `agents/<id>`: every agent action; the jobs they run as (`jobs.create` to start one, `jobs.read` to
# follow it); and the agent's model configuration (`agents.model-update` and reading it are `models.*`
# there). Not its VM, whose jobs are on `agents/<id>/vm` and need `hosts.vm.*`, nor its budget, which the
# API checks as `billing.*` on `*` only. It is the Manage level of the API's agent access levels
# (Full access adds the server); the shared cases ("agentAccess") keep the two equal.
WITH_AN_AGENT = ("agents.*", "jobs.create", "jobs.read", "models.read", "models.write")


def _wished(access: str, agents: AgentChoice) -> list[Permission]:
    """What a choice asks for, before it is fitted to what someone holds.

    "View only" sees the chosen agents and the models; chat also sends
    the chosen agents messages. "Everything" on all agents is every action;
    on chosen agents it is chat and everything done with those agents,
    nothing else in the Sunport. "All agents" is `*`, so it covers agents
    added later.
    """
    scopes = ["*"] if agents == "all" else [f"agents/{agent}" for agent in agents]

    def on_agents(action: str) -> list[Permission]:
        return [{"action": action, "resource": resource} for resource in scopes]

    if access == "all":
        if agents == "all":
            return [{"action": "*", "resource": "*"}]
        with_agents = [grant for action in WITH_AN_AGENT for grant in on_agents(action)]
        return _simplest([*_wished("chat", agents), *with_agents])
    return [
        *on_agents("agents.read"),
        *(on_agents("agents.chat") if access == "chat" else []),
        {"action": "models.read", "resource": "*"},
    ]


def _narrower(left: str, right: str, matches) -> str | None:
    """The narrower of two patterns, or None when they share nothing."""
    if matches(left, right):
        return right
    if matches(right, left):
        return left
    return None


def _fit(wanted: Permission, held: Sequence[Permission], agent_ids: Sequence[str]) -> list[Permission]:
    """A grant someone can't pass on, split into the parts they may.

    A deny of theirs that overlaps it splits an action wildcard into its
    actions, and all agents into each agent.
    """
    if can_grant(held, wanted):
        return [wanted]
    action, resource = wanted["action"], wanted["resource"]
    parts: list[Permission] = []
    if action == "*":
        parts = [{"action": f"{name}.*", "resource": resource} for name in _namespaces()]
    elif action.endswith(".*"):
        parts = [{"action": item, "resource": resource} for item in API_ACTIONS if action_matches(action, item)]
    elif resource == "*" and action.startswith("agents."):
        parts = [{"action": action, "resource": "agents/*"}]
    elif resource == "agents/*":
        parts = [{"action": action, "resource": f"agents/{agent}"} for agent in agent_ids]
    return [grant for part in parts for grant in _fit(part, held, agent_ids)]


# Actions a choice never writes out: everyone holds the agent directory, and a key that may read agents
# carries it. The API keeps it out of keys, since an older release would refuse a key whose grants name it.
NEVER_WRITTEN = frozenset({"agents.directory"})


def _simplest(grants: Sequence[Permission]) -> list[Permission]:
    """Without repeats, and without a grant that another one covers."""
    unique = list({f"{grant['action']} {grant['resource']}": grant for grant in grants}.values())
    return [grant for index, grant in enumerate(unique)
            if not any(other_index != index and _covers(other, grant) for other_index, other in enumerate(unique))]


def choice_permissions(access: str, agents: AgentChoice, held: Sequence[Permission],
                       agent_ids: Sequence[str] = ()) -> list[Permission]:
    """A choice as the grants someone holding `held` may pass on.

    Each part of the choice is narrowed to what they hold, so it never asks
    for more than they can do. `agent_ids` are the Sunport's agents, for a
    deny that covers only some.
    """
    allowed = [grant for grant in held if grant.get("effect") != "deny"]
    narrowed = []
    for wish in _wished(access, agents):
        for grant in allowed:
            action = _narrower(wish["action"], grant["action"], action_matches)
            resource = _narrower(wish["resource"], grant["resource"], resource_matches)
            if action and resource:
                narrowed.append({"action": action, "resource": resource})
    return [grant for grant in _simplest([grant for wish in narrowed for grant in _fit(wish, held, agent_ids)])
            if grant["action"] not in NEVER_WRITTEN]


def deny_permissions(access: str, agents: AgentChoice) -> list[Permission]:
    """A choice as denies, on agents only. "Everything" on all agents denies the whole API."""
    if access == "all" and agents == "all":
        return [{"action": "*", "resource": "*", "effect": "deny"}]
    return [{**grant, "effect": "deny"} for grant in _wished(access, agents) if grant["action"].startswith("agents.")]


def available_access(held: Sequence[Permission], agent_ids: Sequence[str] = ()) -> list[str]:
    """The choices someone holding `held` can pass on: chat only when they may chat with an agent."""
    choices = []
    for access in ACCESS_LEVELS:
        grants = choice_permissions(access, "all", held, agent_ids)
        if access == "chat":
            offered = any(action_matches(grant["action"], "agents.chat") for grant in grants)
        else:
            offered = len(grants) > 0
        if offered:
            choices.append(access)
    return choices


def _same_grants(left: Sequence[Permission], right: Sequence[Permission]) -> bool:
    def key(grant: Permission) -> str:
        return f"{_effect(grant)} {grant['action']} {grant['resource']}"

    keys = {key(grant) for grant in left}
    return len(keys) == len({key(grant) for grant in right}) and all(key(grant) in keys for grant in right)


def describe_permissions(grants: Sequence[Permission], held: Sequence[Permission],
                         agent_ids: Sequence[str] = ()) -> dict | None:
    """Stored grants as the choice that made them, when they are exactly one.

    `held` is what their owner holds, which the choice was fitted to. A grant
    of everything (a CLI sign-in's) always reads as "Everything". None means
    the grants are exact permissions that no choice makes.
    """
    if (len(grants) == 1 and grants[0]["action"] == "*" and grants[0]["resource"] == "*"
            and grants[0].get("effect") != "deny"):
        return {"access": "all", "agents": "all"}
    deny = len(grants) > 0 and all(grant.get("effect") == "deny" for grant in grants)
    if not deny and any(grant.get("effect") == "deny" for grant in grants):
        return None
    named = list(dict.fromkeys(
        grant["resource"][len("agents/"):] for grant in grants
        if grant["resource"].startswith("agents/") and grant["resource"] != "agents/*"))
    # Named agents first: someone who can use only some agents holds them by
    # name, so their "all agents" is those agents today, and reads best by name.
    choices: list[AgentChoice] = [named, "all"] if named else ["all"]
    for access in ACCESS_LEVELS:
        for agents in choices:
            made = deny_permissions(access, agents) if deny else choice_permissions(access, agents, held, agent_ids)
            if made and _same_grants(made, grants):
                return {"access": access, "agents": agents}
    return None


def reaches_agents(grants: Sequence[Permission]) -> bool:
    """Whether `grants` reach any agent; without that, which agents doesn't matter."""
    return any(grant["action"] == "*" or grant["action"].startswith("agents.") for grant in grants)


def group_grants(grants: Sequence[Permission], held: Sequence[Permission],
                 agent_ids: Sequence[str] = ()) -> list[dict]:
    """Explicit grants as rows: one per choice, otherwise one per grant.

    All grants of one effect form one row when they are exactly one choice.
    `held` is what the administrator who makes allow choices holds.
    """
    rows = []
    for effect in ("allow", "deny"):
        same = [grant for grant in grants if _effect(grant) == effect]
        if not same:
            continue
        choice = describe_permissions(same, held, agent_ids)
        if choice:
            rows.append({"effect": effect, "grants": same, "choice": choice})
        else:
            rows.extend({"effect": effect, "grants": [grant], "choice": None} for grant in same)
    return rows


# Areas as view or manage, the dashboard's default over the same exact actions: its areas in its order; the actions
# that have no effect, which no area offers; what no allow level stands for, root on the Sunport's host, the
# full-access connector right, model keys of one's own, Sunport health, peer connections, agent activity,
# inviting new users and everyone's problem reports, which stay an exact --permission and which a deny of the area's level still stops
# (OUTSIDE_LEVELS); the actions a choice of agents limits, VM access on the agent's VM among them; those an allow
# writes with jobs.create, for the jobs they run as; and what every person holds by role. The shared cases ("areas",
# "onAgents", "inJobs") keep them equal to the dashboard's.
PERMISSION_AREAS = ("agents", "environments", "models", "hosts", "jobs", "approvals", "requests", "people",
                    "access", "credentials", "billing", "services", "settings", "sunport", "recovery", "namespace",
                    "browsers", "megabrain", "connections", "audit", "mattermost")
AREA_LEVELS = ("view", "manage")
UNCHECKED = frozenset({"credentials.create", "credentials.revoke"})
OUTSIDE_LEVELS = frozenset({"sunport.root", "agents.full_access", "models.key", "sunport.observe",
                            "agents.peers", "agents.activity", "people.invite", "people.feedback"})
ON_AGENTS = frozenset({"agents.read", "agents.chat", "agents.full_access", "agents.dashboard", "agents.update", "agents.delete",
                       "agents.access", "agents.credentials", "agents.peers", "agents.activity", "hosts.vm.read", "hosts.vm.admin"})
IN_JOBS = frozenset({"agents.read", "agents.create", "agents.update", "agents.delete", "agents.access",
                     "models.write", "services.write", "hosts.read", "hosts.manage", "hosts.routes.manage", "sunport.read",
                     "recovery.read", "recovery.manage"})
MEMBER_PERMISSIONS = (
    {"action": "connections.read", "resource": "connections/self"},
    {"action": "connections.write", "resource": "connections/self"},
) + tuple({"action": action, "resource": "*"} for action in (
    "agents.directory", "models.read", "megabrain.read", "megabrain.write"))


def action_area(action: str) -> str:
    return action.split(".")[0]


def _reads(action: str) -> bool:
    """Whether an action only reads: its last word is read, view, observe (the Sunport's health) or activity (an agent's)."""
    return action.rsplit(".", 1)[-1] in ("read", "view", "observe", "activity")


def area_actions(area: str, level: str, effect: str = "allow") -> list[str]:
    """The actions a level of an area stands for, among those the dashboard offers.

    View is the area's actions that only read, manage the ones that change:
    an allow of manage also views, and a deny of view also stops managing.
    Empty when the area has none of the level's own.
    """
    actions = [action for action in API_ACTIONS if action_area(action) == area
               and action not in UNCHECKED | NEVER_WRITTEN and (effect == "deny" or action not in OUTSIDE_LEVELS)]
    own = [action for action in actions if _reads(action) == (level == "view")]
    return actions if own and (level == "manage") == (effect == "allow") else own


def custom_permissions(actions: Sequence[str], agents: AgentChoice, effect: str,
                       exact: Sequence[Permission] = ()) -> list[Permission]:
    """Exact actions, and exact grants, as the grants an allow or a deny writes.

    An action is on the chosen agents when it acts on agents, on `*`
    otherwise, and an allow also writes jobs.create for the jobs it runs as.
    """
    def written(action: str, resource: str) -> Permission:
        return {"action": action, "resource": resource, **({"effect": "deny"} if effect == "deny" else {})}

    grants = []
    for action in actions:
        resources = [f"agents/{agent}" for agent in agents] if action in ON_AGENTS and agents != "all" else ["*"]
        names = [action, "jobs.create"] if effect == "allow" and action in IN_JOBS else [action]
        grants.extend(written(name, resource) for name in names for resource in resources)
    return _simplest([*grants, *(written(grant["action"], grant["resource"]) for grant in exact)])


def area_level(grants: Sequence[Permission], person: bool = False) -> dict | None:
    """One area's exact grants of one effect as the level that writes them, on one choice of agents.

    None when no level does: a custom row. The jobs its actions run as are
    Jobs' row. A person's or a team's allow may leave out what every person
    holds by role, as the dashboard does for a user.
    """
    if not grants:
        return None
    area, effect = action_area(grants[0]["action"]), _effect(grants[0])
    named = list(dict.fromkeys(grant["resource"][len("agents/"):] for grant in grants
                               if grant["resource"].startswith("agents/") and grant["resource"] != "agents/*"))
    agents: AgentChoice = named or "all"

    def key(grant: Permission) -> tuple[str, str]:
        return grant["action"], grant["resource"]

    def by_role(grant: Permission) -> bool:
        return person and effect == "allow" and allows(MEMBER_PERMISSIONS, grant["action"], grant["resource"])

    stored = {key(grant) for grant in grants}
    for level in AREA_LEVELS:
        made = [grant for grant in custom_permissions(area_actions(area, level, effect), agents, effect)
                if action_area(grant["action"]) == area]
        written = {key(grant) for grant in made}
        if made and all(key(grant) in written and _effect(grant) == effect for grant in grants) \
                and all(key(grant) in stored or by_role(grant) for grant in made):
            return {"level": level, "agents": agents}
    return None


def rows_by_area(rows: Sequence[dict]) -> list[dict]:
    """Rows to show: each choice as it is, and exact grants together by effect and area, in the dashboard's order."""
    shown: list[dict] = []
    by_area: dict[tuple[str, str], dict] = {}
    for row in rows:
        if row["choice"]:
            shown.append(row)
            continue
        key = (row["effect"], action_area(row["grants"][0]["action"]))
        if key in by_area:
            by_area[key]["grants"].extend(row["grants"])
        else:
            by_area[key] = {**row, "grants": list(row["grants"])}
            shown.append(by_area[key])

    # `*` and areas newer than this list go last.
    def rank(row: dict) -> tuple[int, int]:
        area = action_area(row["grants"][0]["action"])
        place = (-1 if row["choice"] else PERMISSION_AREAS.index(area) if area in PERMISSION_AREAS
                 else len(PERMISSION_AREAS))
        return (1 if row["effect"] == "deny" else 0, place)
    return sorted(shown, key=rank)
