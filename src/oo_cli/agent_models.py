"""An agent's models and each role's thinking level: read them, or change them as the dashboard's editor does.

The Sunport answers with the agent's current selection, the models it serves
and the levels each one offers, its image and video models (media), and which
models its key may call (access: all, or an administrator's allowedModels). A
change starts from that selection, or from a shipped profile, and names only
what changes; every other role keeps its model and level. It queues
agents.config model, the agents.model-update job the editor queues.
"""

from __future__ import annotations

import json
import re
import sys
import time
from urllib.parse import quote

from . import agents as agent_directory, auth, jobs, old_names, transport
from .display import dumps
from .errors import CliError

LEVELS = ("off", "minimal", "low", "medium", "high", "xhigh", "max")
# The names the API uses for each role, and the ones people say.
ROLES = {"primary": "primary", "main": "primary", "heartbeat": "heartbeat", "heartbeats": "heartbeat",
         "subagent": "subagent", "subagents": "subagent", "cron": "cron", "fallbacks": "fallbacks"}
THINKING_ROLES = ("primary", "heartbeat", "subagent")
# The media kinds an agent may have its own models for, and the names people use.
MEDIA = {"image": "image", "images": "image", "video": "video", "videos": "video"}
# A kind set to this follows the Sunport's default models again, and a chat app the primary.
DEFAULT = "default"
# channel.APP=MODEL[@LEVEL]: the model a chat app's conversations run on (selection.channels).
CHANNEL = "channel"
# How an agent the Sunport runs uses a model none of its roles is on: it needs no change for one.
OTHER_MODELS = ("An agent the Sunport runs reaches every model the Sunport serves, unless an administrator limited it "
                "to some (access and allowedModels in oo agents models AGENT; Allowed models in its budget, or oo "
                "agents budget AGENT --models). An OpenClaw agent runs a request on one with sessions_spawn and model "
                "set to the name its runtime gives it, oo-agent-AGENT_ID/ALIAS (on Clem's gateway, openorange/ALIAS), "
                "which always works; the bare alias works too once the Sunport runs the release that resolves it, and "
                "before that reaches OpenClaw's own provider, which has no key. In its chat, "
                "/model oo-agent-AGENT_ID/ALIAS -s moves the conversation to one.")
# A change refused for want of models.write on the agent, as an agent's own key is: what it may change itself, who
# changes the rest, and what it can do now.
CHANGE_REFUSED = ("An agent may move one of its own roles off a model that is failing for it: a role whose model failed "
                  "on its own key in the last hour (rate-limited, timed out, or its provider down) onto a model the "
                  "Sunport serves that isn't failing, its fallbacks only by dropping the one its primary moves onto, never "
                  "the last one, and nothing else. "
                  "Any other change of an agent's models takes models.write on it, which administrators hold, and "
                  "people given Manage or Full access on the agent; they change it under Agents › the agent › Edit models, "
                  "or with oo agents models AGENT. " + OTHER_MODELS)


# An agent changing its own models names itself so, whatever its runtime calls it.
SELF = ("self", "me")
# How long, in seconds, --refresh looks for the read it asked for, and how often.
REFRESH_WAIT = 30
REFRESH_POLL = 2
# oo models list for an agent's own key, which the Sunport-wide list (models.read on *) refuses. An agent reaches
# the models it is served; which model each role uses is a person's to change (models.write and jobs.create).
OWN_MODELS = ("Your own models: oo agents models self. You may call each model it lists in models, or only those in "
              "allowedModels where its access is allowlist: an OpenClaw agent runs a request on one with "
              "sessions_spawn and model set to oo-agent-<your agent ID>/ALIAS, which always works (the bare alias "
              "too, once the Sunport runs the release that resolves it). The Sunport's owner or an admin "
              "changes which model each role uses (Agents › {agent} › Edit models).")
OWN_VIEW = "This agent's view: the models this Sunport serves it. " + OWN_MODELS
OWN_HINT = "The Sunport-wide list needs models.read on *. " + OWN_MODELS
# A key that can't read the agent's own models either, as a connected agent's: no command to point to.
NO_OWN_HINT = ("The Sunport-wide list needs models.read on *, and this key can't read this agent's own models either. "
               "Ask the Sunport's owner or an admin.")


def agent_id(credential, wanted: str) -> str:
    """Resolve a directory name or handle; self is the key's own agent."""
    if wanted not in SELF:
        if re.fullmatch(r"[a-z0-9][a-z0-9-]{1,62}", wanted):
            return wanted
        return agent_directory.one_agent(credential, wanted)["id"]
    own = [agent for agent in agent_directory.directory(credential) if agent.get("you") is True]
    if len(own) != 1 or not isinstance(own[0].get("id"), str):
        raise CliError("agent_not_found", "This key isn't an agent's own, so there is no self here. "
                                          "Give the agent's ID, from oo agents list.")
    return own[0]["id"]


def configuration(credential, agent: str) -> dict:
    try:
        result = auth.request(credential.origin, "GET", "/api/v1/agents/" + quote(agent, safe="") + "/model-configuration",
                              token=credential.token)
    except transport.RequestFailure as exc:
        if exc.code != "api_not_found":
            raise
        # Not an agent's ID here, such as a runtime's own name for it: say whose it might be.
        agents = agent_directory.directory(credential)
        if any(item.get("id") == agent for item in agents):
            raise
        found = agent_directory.matches(agents, agent)
        names = ", ".join(f"{item.get('name')} ({item.get('id')}{', you' if item.get('you') is True else ''})"
                          for item in found[:5])
        raise CliError("agent_not_found", f"No agent here has the ID {agent}. "
                       + (f"Did you mean: {names}? " if names else "oo agents list gives each agent's ID. ")
                       + "An agent reads its own models with oo agents models self; an administrator changes them "
                         "under Agents › the agent › Edit models.",
                       resolved_agent=found[0]["id"] if len(found) == 1 and found[0].get("member_of") else None) from None
    if not isinstance(result, dict) or not isinstance(result.get("revision"), str):
        raise CliError("invalid_response", "The Sunport returned an invalid model configuration.")
    return result


def own_list(credential, refused: transport.RequestFailure) -> int:
    """oo models list where the Sunport-wide list was refused: an agent's own key gets the models it is served, from
    its own configuration; any other key gets the refusal as before. A self read that fails too adds the way there."""
    try:
        principal = auth.request(credential.origin, "GET", "/api/v1/auth/me", token=credential.token).get("principal")
    except (transport.RequestFailure, CliError):
        raise refused from None
    if not isinstance(principal, dict) or principal.get("kind") != "agent" or not isinstance(principal.get("id"), str):
        raise refused
    # The dashboard names the agent on its Agents page.
    name = principal.get("display_name") if isinstance(principal.get("display_name"), str) else principal["id"]
    try:
        snapshot = configuration(credential, principal["id"])
    except (transport.RequestFailure, CliError) as exc:
        forbidden = isinstance(exc, transport.RequestFailure) and exc.code == "api_forbidden"
        hint = NO_OWN_HINT if forbidden else OWN_HINT.format(agent=name)
        raise transport.RequestFailure(refused.code, details={**refused.details, "hint": hint}) from None
    media = (snapshot.get("media") or {}).get("models")
    access = {key: snapshot[key] for key in ("access", "allowedModels") if key in snapshot}
    print(dumps({"agent": principal["id"], "models": snapshot.get("models") or [],
                 **({"media": media} if isinstance(media, dict) else {}), **access,
                 "note": OWN_VIEW.format(agent=name)}))
    return 0


def read_key(snapshot: dict) -> tuple:
    """What tells one read of the agent's configuration from the next: a failed read changes only when it ended."""
    return (snapshot.get("revision"), snapshot.get("observedAt"), snapshot.get("editable"),
            (snapshot.get("observation") or {}).get("checkedAt"))


# What fixes a read that failed with one of these codes; another code says only that it failed.
READ_FAILED = {
    "config_clem_model_override": "Clem's own agent entry in its OpenClaw config (agents.entries or agents.list) sets "
                                  "a model or thinking level, which outranks the gateway defaults the editor changes. "
                                  "An administrator on the host moves model, heartbeat.model, subagents.model, "
                                  "thinkingDefault, subagents.thinking and any params.thinking in the entry's own "
                                  "models from that entry into the same places in agents.defaults",
}


# Why the API says an agent's models can't be changed now (`reason`), in words; another reason is said by its code.
NOT_EDITABLE = {
    "model_runtime_unsupported": "model editing is unavailable for its runtime or its management mode",
    "model_observation_required": "its configuration hasn't been read yet. Run this again with --refresh to read it first",
    "model_catalog_unavailable": "the model catalog is unavailable. Try again in a moment",
    "devin_models_unavailable": "Devin didn't list its models. Its owner signs in to Devin in their chat with the agent "
                                "first; if they have, try again in a moment",
}


def not_editable(snapshot: dict) -> str:
    """Why the agent's models can't be changed now, and for a failed read what would fix it."""
    reason = str(snapshot.get("reason") or "model_runtime_unsupported")
    if reason != "model_observation_failed":
        return NOT_EDITABLE.get(reason, reason)
    observation = snapshot.get("observation") or {}
    code = str(observation.get("errorCode") or observation.get("status") or "unknown")
    return (f"the latest read of its configuration failed ({code}), so its current models aren't known. "
            + READ_FAILED.get(code, "Fix the cause") + ", then read it again with --refresh")


def refreshed(credential, agent: str, snapshot: dict) -> dict:
    """The configuration after the Sunport reads the agent's again now, or the latest one when no read comes in time.

    It asks for no read within 30 seconds of the agent's last one, and keeps
    one already on its way.
    """
    try:
        asked = auth.request(credential.origin, "POST", "/api/v1/agents/" + quote(agent, safe="")
                             + "/model-configuration/refresh", token=credential.token)
    except transport.RequestFailure as exc:
        if exc.code != "api_not_found":
            raise
        raise CliError("model_refresh_unsupported", "This Sunport's release can't read an agent's models on request "
                                                    "yet. Its next scheduled read updates them.") from None
    if not asked.get("job"):
        return snapshot
    deadline = time.monotonic() + REFRESH_WAIT
    current = snapshot
    while time.monotonic() < deadline:
        time.sleep(REFRESH_POLL)
        current = configuration(credential, agent)
        if read_key(current) != read_key(snapshot):
            break
    return current


def changes(values: list[str]) -> tuple[str | None, dict[str, str], dict[str, str], dict[str, dict[str, str]], str | None,
                                        dict[str, str]]:
    """The preset, role models, role levels, media models, the models the agent can also use and chat apps' own
    models, named as preset=NAME, ROLE=MODEL, ROLE.thinking=LEVEL, fallbacks=MODEL[@LEVEL],...,
    subagent.fallbacks=MODELS (subagent.fallbacks=default for the agent's own, as models["subagent_fallbacks"]),
    image=MODEL, image.fallbacks=MODELS, video=MODEL, also=MODEL[@LEVEL],... (also=none for none) and
    channel.APP=MODEL[@LEVEL] (channel.APP=default for the primary)."""
    preset, models, levels, media, also, channels = None, {}, {}, {}, None, {}
    for item in values:
        key, separator, value = item.partition("=")
        role, _, field = key.partition(".")
        if key == "also" and separator:
            also = value
            continue
        if role == CHANNEL and separator and field and value:
            channels[field] = value
            continue
        if role in MEDIA and separator and field in ("", "fallbacks") and (field == "" or MEDIA[role] == "image"):
            media.setdefault(MEDIA[role], {})[field or "primary"] = value
            continue
        if ROLES.get(role) == "subagent" and separator and field == "fallbacks":
            models["subagent_fallbacks"] = value
            continue
        if not separator or (key != "preset" and (role not in ROLES or field not in ("", "thinking"))):
            raise CliError("invalid_arguments", f"Use ROLE=MODEL, ROLE.thinking=LEVEL, also=MODEL[@LEVEL],..., "
                                                f"channel.APP=MODEL[@LEVEL] or preset=NAME, not {item!r}. Roles: primary "
                                                "(main), heartbeat, subagent (subagents), cron, fallbacks "
                                                "(MODEL[@LEVEL],...), subagent.fallbacks, image, image.fallbacks, video.")
        if key == "preset":
            preset = value
        elif field == "thinking":
            if ROLES[role] not in THINKING_ROLES or value not in LEVELS:
                raise CliError("invalid_arguments", f"{key} takes one of {', '.join(LEVELS)}, for primary, heartbeat or "
                                                    "subagent; a fallback takes its own as fallbacks=MODEL@LEVEL.")
            levels[ROLES[role]] = value
        else:
            models[ROLES[role]] = value
    for kind, change in media.items():
        if change.get("primary") == DEFAULT and "fallbacks" in change:
            raise CliError("invalid_arguments", f"{kind}=default follows the Sunport's models; name no fallbacks with it.")
    return preset, models, levels, media, also, channels


def chat_app_models(snapshot: dict, selection: dict, channels: dict[str, str]) -> dict[str, dict[str, str]]:
    """Each chat app's own model after channel.APP=MODEL[@LEVEL] (channel.APP=default puts the app back on the primary).

    A chat app's model runs at the level named, else the one a role on that model runs at, else its model's default.
    OpenClaw keeps one model per app for its whole gateway, so only the apps in chatApps, the ones the agent is on and
    no other agent on its gateway can be, take one.
    """
    apps = snapshot.get("chatApps")
    if not isinstance(apps, list):
        raise CliError("model_chat_app_unavailable", "This Sunport's release can't run a chat app on a model of its own "
                                                     "yet; every chat app runs on the agent's primary until it is updated.")
    served = set(snapshot.get("models") or [])
    retired = snapshot.get("retired") or {}
    choices = snapshot.get("thinkingChoices") or {}
    thinking = selection.get("thinking") or {}
    # Each model's level as the roles set it, as the API reads them: the subagents' only on a
    # model no other role, a fallback included, is on.
    roles = {selection.get(role) or selection.get("primary"): thinking[role] for role in ("primary", "heartbeat")
             if role in thinking}
    roles.update(thinking.get("fallbacks") or {})
    subagent = selection.get("subagent") or selection.get("primary")
    if "subagent" in thinking and subagent not in roles and subagent not in (selection.get("fallbacks") or []):
        roles[subagent] = thinking["subagent"]
    current = json.loads(json.dumps(selection.get("channels") or {}))
    for app, value in channels.items():
        if value == DEFAULT:
            current.pop(app, None)
            continue
        if app not in apps:
            raise CliError("model_chat_app_unavailable",
                           f"{app} can't have a model of its own on this agent: "
                           + (f"it takes one for {', '.join(apps)} only. " if apps else "it takes none. ")
                           + "An agent has one for each chat app it is on, unless another agent on its gateway can be "
                             "on it too: agents on Clem's gateway have none, and Clem has one for iMessage only.")
        alias, _, level = value.partition("@")
        if alias not in served:
            raise CliError("model_alias_not_served", f"{alias} isn't served by this Sunport. oo agents models AGENT lists the models it serves.")
        if alias in retired:
            raise CliError("model_retired", f"{alias} is retired. Choose {retired[alias].get('replacement')} instead.")
        offered = (choices.get(alias) or {}).get("levels") or list(LEVELS)
        if level and level not in offered:
            raise CliError("model_thinking_unsupported", f"{alias} offers {', '.join(offered)} thinking, not {level}.")
        if level and alias in roles and level != roles[alias]:
            raise CliError("model_thinking_conflict", f"{alias} runs at {roles[alias]} thinking as a role's model, and a "
                                                      "model has one level: name that level, or another model.")
        chosen = level or roles.get(alias) or (choices.get(alias) or {}).get("default")
        current[app] = {"alias": alias, **({"thinking": chosen} if chosen else {})}
    return current


def also_models(snapshot: dict, selection: dict, value: str) -> list[dict[str, str]]:
    """The models an OpenClaw agent can also use besides its roles, from also=MODEL[@LEVEL],... (also=none for none).

    Each runs at the level named, else its model's default. A model a role uses isn't one: the agent uses it already.
    """
    if snapshot.get("runtime") != "openclaw" or snapshot.get("localClem") or snapshot.get("memberOf"):
        raise CliError("invalid_arguments", "Only an OpenClaw agent can also use models besides its roles; Clem and "
                                            "an agent's members use their role models only.")
    served = set(snapshot.get("models") or [])
    retired = snapshot.get("retired") or {}
    choices = snapshot.get("thinkingChoices") or {}
    taken = ({selection.get(role) for role in ("primary", "heartbeat", "cron", "subagent")}
             | set(selection.get("fallbacks") or []) | set(selection.get("subagent_fallbacks") or []))
    models = []
    for item in [] if value == "none" else [part for part in value.split(",") if part]:
        alias, _, level = item.partition("@")
        if alias not in served:
            raise CliError("model_alias_not_served", f"{alias} isn't served by this Sunport. oo agents models AGENT lists the models it serves.")
        if alias in retired:
            raise CliError("model_retired", f"{alias} is retired. Choose {retired[alias].get('replacement')} instead.")
        if alias in taken:
            raise CliError("invalid_arguments", f"{alias} is on one of the agent's roles: it uses it already.")
        offered = (choices.get(alias) or {}).get("levels") or list(LEVELS)
        if level and level not in offered:
            raise CliError("model_thinking_unsupported", f"{alias} offers {', '.join(offered)} thinking, not {level}.")
        thinking = level or (choices.get(alias) or {}).get("default")
        models.append({"alias": alias, **({"thinking": thinking} if thinking else {})})
    if len({model["alias"] for model in models}) != len(models):
        raise CliError("invalid_arguments", "Name each model once in also=.")
    return models


def media_selection(snapshot: dict, selection: dict, media: dict[str, dict[str, str]]) -> None:
    """Put each named media kind on its models, or back on the Sunport's default ones (KIND=default).

    A new image model keeps the agent's other image models after it as
    fallbacks, unless image.fallbacks names them; a video model has none.
    """
    if media and not isinstance(snapshot.get("media"), dict):
        raise CliError("model_media_unsupported", "This Sunport's release can't choose an agent's image and video models "
                                                  "yet. They follow the Sunport's defaults until it is updated.")
    info = snapshot.get("media") or {}
    roles = info.get("roles") or []
    served = info.get("models") or {}
    retired = snapshot.get("retired") or {}
    for kind, change in media.items():
        if kind not in roles:
            raise CliError("model_media_unsupported",
                           f"This agent has no {kind} model of its own: "
                           + ("Hermes agents make images, not videos." if snapshot.get("runtime") == "hermes" else
                              "it runs on Clem's gateway and uses Clem's image and video models. "
                              "Change Clem's with oo agents models self."))
        if change.get("primary") == DEFAULT:
            selection.pop(kind, None)
            continue
        current = selection.get(kind) or {}
        used = ([current["primary"], *current.get("fallbacks", [])] if current.get("primary")
                else list((info.get("current") or {}).get(kind) or (info.get("defaults") or {}).get(kind) or []))
        primary = change.get("primary") or (used[0] if used else "")
        if not primary:
            raise CliError("invalid_arguments", f"Name the {kind} model first: {kind}=MODEL.")
        if "fallbacks" in change:
            fallbacks = [alias for alias in change["fallbacks"].split(",") if alias]
        else:
            # The agent's other image models it can still call stay after it.
            fallbacks = [alias for alias in used if alias != primary and alias in (served.get(kind) or [])
                         and alias not in retired] if kind == "image" else []
        for alias in [primary, *fallbacks]:
            if alias not in (served.get(kind) or []):
                raise CliError("model_alias_not_served", f"{alias} isn't a{'n' if kind == 'image' else ''} {kind} model this "
                               f"Sunport serves. Its {kind} models are in media.models of oo agents models AGENT.")
            if alias in retired:
                raise CliError("model_retired", f"{alias} is retired. Choose {retired[alias].get('replacement')} instead.")
        if len(set([primary, *fallbacks])) != len([primary, *fallbacks]):
            raise CliError("invalid_arguments", f"Name each {kind} model once.")
        selection[kind] = {"primary": primary, "fallbacks": fallbacks} if kind == "image" else {"primary": primary}


def as_served(value: str, served) -> str:
    """MODEL[@LEVEL],... with each model named as SERVED has it: a name copied from a model's route has the route
    before the model, which goes when only the model after it is served."""
    def one(item: str) -> str:
        alias, at, level = item.partition("@")
        _, slash, model = alias.partition("/")
        if alias in served or not slash or model not in served:
            return item
        print(f"oo: {alias} is served here as {model}; using {model}.", file=sys.stderr)
        return model + at + level
    return ",".join(one(item) for item in value.split(","))


def served_changes(snapshot: dict, models: dict[str, str], media: dict[str, dict[str, str]], also: str | None,
                   channels: dict[str, str]):
    """The changes with each model named as the agent's Sunport serves it (as_served)."""
    served = set(snapshot.get("models") or [])
    info = snapshot.get("media") if isinstance(snapshot.get("media"), dict) else {}
    kinds = info.get("models") if isinstance(info.get("models"), dict) else {}
    return ({role: as_served(value, served) for role, value in models.items()},
            {kind: {field: as_served(value, set(kinds.get(kind) or [])) for field, value in change.items()}
             for kind, change in media.items()},
            None if also is None else as_served(also, served),
            {app: as_served(value, served) for app, value in channels.items()})


def selection_for(snapshot: dict, preset: str | None, models: dict[str, str], levels: dict[str, str],
                  media: dict[str, dict[str, str]] | None = None, also: str | None = None,
                  channels: dict[str, str] | None = None) -> dict:
    """The current selection, or the preset's, with the named roles changed.

    A role on a new model keeps its level when the model offers it, else the
    nearest level the model offers. A heartbeat on the main model or a fallback
    shares that model's level. A fallback runs at the level fallbacks=MODEL@LEVEL
    names, else the one it has.
    Subagents fall back to subagent.fallbacks, else as the agent does; a
    heartbeat always does. A profile names no image or video models, nor ones
    the agent can also use or chat apps' own, so the agent's own stay; one a
    role now uses leaves the ones it can also use.
    """
    side_bot = snapshot.get("sideBot") is True
    if side_bot and (preset or set(models) - {"primary", "subagent"} or set(levels) - {"primary", "subagent"}
                     or media or also is not None or channels):
        raise CliError("model_member_roles_only", "A side bot can set primary, subagent, primary.thinking and subagent.thinking.")
    current = json.loads(json.dumps(snapshot.get("selection") or {}))
    if preset:
        found = [item for item in snapshot.get("presets") or [] if item.get("name") == preset]
        if not found:
            names = ", ".join(item.get("name", "") for item in snapshot.get("presets") or []) or "none"
            raise CliError("unknown_preset", f"No profile {preset!r} this Sunport can run. Profiles: {names}.")
        selection = json.loads(json.dumps(found[0]["selection"]))
        selection.update({kind: current[kind] for kind in ("image", "video", "also", "channels") if kind in current})
    else:
        selection = current
    media_selection(snapshot, selection, media or {})
    if not selection.get("primary") and "primary" not in models:
        raise CliError("model_observation_required", "The agent's current models aren't known yet; name every role.")
    served = set(snapshot.get("models") or [])
    retired = snapshot.get("retired") or {}
    choices = snapshot.get("thinkingChoices") or {}
    named = {}
    for role, value in models.items():
        items = [item for item in value.split(",") if item] if role in ("fallbacks", "subagent_fallbacks") else [value]
        if role == "subagent_fallbacks":
            if (snapshot.get("runtime") != "openclaw" or snapshot.get("localClem") or snapshot.get("memberOf")
                    or snapshot.get("managementMode") == "legacy_adopted"):
                raise CliError("invalid_arguments", "Only an OpenClaw agent the Sunport renders has subagents with "
                                                    "fallbacks of their own: Clem's fall back as Clem does, a member's as the "
                                                    "agent it shares a gateway with, an adopted runtime's its own config.")
            if value == DEFAULT:
                selection.pop(role, None)
                continue
        aliases = []
        for item in items:
            alias, _, level = item.partition("@") if role == "fallbacks" else (item, "", "")
            if alias not in served:
                raise CliError("model_alias_not_served", f"{alias} isn't served by this Sunport. oo agents models AGENT lists the models it serves.")
            if alias in retired:
                raise CliError("model_retired", f"{alias} is retired. Choose {retired[alias].get('replacement')} instead.")
            if level:
                if level not in LEVELS or snapshot.get("runtime") != "openclaw":
                    raise CliError("model_thinking_unsupported", f"{item}: only an OpenClaw agent's fallbacks take a "
                                                                 f"level, one of {', '.join(LEVELS)}.")
                named[alias] = level
            aliases.append(alias)
        if len(set(aliases)) != len(aliases):
            raise CliError("invalid_arguments", f"Name each model once in {role.replace('_', '.')}=.")
        selection[role] = aliases if role in ("fallbacks", "subagent_fallbacks") else value
    if side_bot:
        selection["heartbeat"] = selection["primary"]
    # A subagent on one of its own fallbacks' models leaves it; none left, its subagents fall back as the agent does.
    own = [alias for alias in selection.get("subagent_fallbacks") or []
           if alias != selection.get("subagent", selection["primary"])]
    if own:
        selection["subagent_fallbacks"] = own
    else:
        selection.pop("subagent_fallbacks", None)
    if "thinking" in selection or levels or named:
        thinking = dict(selection.get("thinking") or {})
        previous = thinking.pop("fallbacks", None) or {}
        heartbeat = selection.get("heartbeat", selection["primary"])
        shared = (named.get(heartbeat) or previous.get(heartbeat)) if heartbeat in (selection.get("fallbacks") or []) else None
        for role in THINKING_ROLES:
            alias = selection.get(role) or selection["primary"]
            offered = (choices.get(alias) or {}).get("levels") or list(LEVELS)
            wanted = (levels.get(role) or (shared if role == "heartbeat" else None) or thinking.get(role)
                      or (choices.get(alias) or {}).get("default") or "medium")
            if role in levels and wanted not in offered:
                raise CliError("model_thinking_unsupported", f"{alias} offers {', '.join(offered)} thinking, not {wanted}.")
            thinking[role] = wanted if wanted in offered else nearest(wanted, offered)
        if selection.get("heartbeat", selection["primary"]) == selection["primary"]:
            if "heartbeat" in levels and levels["heartbeat"] != thinking["primary"]:
                raise CliError("model_thinking_conflict", "Primary and heartbeat use one model, so they take one thinking level.")
            thinking["heartbeat"] = thinking["primary"]
        if heartbeat in named and "heartbeat" in levels and named[heartbeat] != levels["heartbeat"]:
            raise CliError("model_thinking_conflict", "A fallback and heartbeat use one model, so they take one thinking level.")
        # Only the levels named, and the ones the Sunport's own selection gave, travel: a release before per-fallback
        # levels refuses the field, and a fallback left out keeps the level it has.
        fallbacks = {}
        for alias in [alias for alias in selection.get("fallbacks") or [] if alias in named or alias in previous]:
            offered = (choices.get(alias) or {}).get("levels") or list(LEVELS)
            if alias in named and named[alias] not in offered:
                raise CliError("model_thinking_unsupported", f"{alias} offers {', '.join(offered)} thinking, not {named[alias]}.")
            wanted = named.get(alias) or (thinking["heartbeat"] if alias == heartbeat else previous[alias])
            fallbacks[alias] = wanted if wanted in offered else nearest(wanted, offered)
        if fallbacks:
            thinking["fallbacks"] = fallbacks
        selection["thinking"] = thinking
    if also is not None:
        selection["also"] = also_models(snapshot, selection, also)
    elif "also" in selection:
        taken = ({selection.get(role) for role in ("primary", "heartbeat", "cron", "subagent")}
                 | set(selection.get("fallbacks") or []) | set(selection.get("subagent_fallbacks") or []))
        selection["also"] = [model for model in selection["also"] if model.get("alias") not in taken]
    if channels:
        selection["channels"] = chat_app_models(snapshot, selection, channels)
    return selection


# Where an older release's API names each field it doesn't know (an unrecognized_keys issue of invalid_job_params).
NEWER_FIELDS = {("selection", "thinking", "fallbacks"): "a fallback's own thinking level",
                ("selection", "subagent_fallbacks"): "subagents' own fallbacks"}


def newer_fields(body) -> str | None:
    """What a refused model change named that the Sunport's release is too old for, in words, or None."""
    issues = body.get("issues") if isinstance(body, dict) and body.get("error") == "invalid_job_params" else None
    named = [NEWER_FIELDS[(*issue.get("path", []), key)] for issue in issues or [] if isinstance(issue, dict)
             and issue.get("code") == "unrecognized_keys" for key in issue.get("keys") or []
             if (*issue.get("path", []), key) in NEWER_FIELDS]
    return " and ".join(dict.fromkeys(named)) or None


def nearest(level: str, offered: list[str]) -> str:
    """The highest offered level at or below `level`, else the lowest one above it."""
    ordered = sorted(offered, key=LEVELS.index)
    below = [item for item in ordered if LEVELS.index(item) <= LEVELS.index(level)]
    if below:
        return below[-1]
    return ordered[0]


def confirm_route_move(args) -> str | None:
    if args.move_to_own_key is not None:
        return f"Move the reviewed model routes and schedules for {args.agent} to its own model key?"
    if args.rollback_move is not None:
        return f"Restore the model routes and schedules for {args.agent} from the named checkpoint?"
    return None


def run(args, credential) -> int:
    preview = getattr(args, "preview_move", False)
    apply_revision = getattr(args, "move_to_own_key", None)
    rollback_revision = getattr(args, "rollback_move", None)
    if preview or apply_revision is not None or rollback_revision is not None:
        if args.changes or args.retry or args.refresh:
            raise CliError("invalid_arguments", "Give a model route operation on its own.")
        mode = "preview" if preview else "apply" if apply_revision is not None else "rollback"
        revision = apply_revision if mode == "apply" else rollback_revision
        if not preview and (not revision or not re.fullmatch(r"[a-f0-9]{64}", revision)):
            raise CliError("invalid_arguments", "Give the exact revision printed by the preview or move.")
        agent = agent_id(credential, args.agent)
        params = {"botId": agent, "mode": mode, **({"revision": revision} if revision else {})}
        submitted = jobs.submit(credential, "agents.config", params, action="model-routes")
        result = jobs.follow(credential, submitted["job"]["id"], args.timeout, 2,
                             token_file=getattr(args, "token_file", None))
        print(json.dumps(result, indent=2 if sys.stdout.isatty() else None))
        outcome = result["job"].get("result") or {}
        return 1 if outcome.get("status") in {"conflict", "failed"} else jobs.exit_status(result)

    if getattr(args, "outside_key", False):
        if args.changes or args.retry or args.refresh:
            raise CliError("invalid_arguments", "--outside-key reads the gateway now. Give it on its own.")
        agent = agent_id(credential, args.agent)
        report = auth.request(credential.origin, "GET", "/api/v1/agents/" + quote(agent, safe="") + "/model-routes",
                              token=credential.token)
        if not sys.stdout.isatty():
            print(dumps(report))
            return 0
        if report["status"] == "unsupported":
            print("This agent has no managed OpenClaw gateway with its own model key.")
            return 0
        references = report["references"]
        print(f"Model calls outside this bot's key: {len(references)} references")
        for ref in references:
            location = ".".join(map(str, ref["path"]))
            if ref["kind"] == "schedule":
                enabled = "" if ref["enabled"] else " (disabled)"
                location = f'{ref["agentId"]} schedule {ref["jobId"]}{enabled} · {location}'
            print(f'  {location}  {ref["model"]}')
        return 0

    if getattr(args, "automatic_model_switch", None):
        if args.changes or args.retry or args.refresh:
            raise CliError("invalid_arguments", "--automatic-model-switch doesn't go with other changes. Give it on its own.")
        agent = agent_id(credential, args.agent)
        state = auth.request(credential.origin, "PUT", "/api/v1/agents/" + quote(agent, safe="") + "/automatic-model-switch",
                             token=credential.token, body={"enabled": args.automatic_model_switch == "on"})
        print(dumps(state))
        return 0

    preset, models, levels, media, also, channels = changes(args.changes)
    retry = getattr(args, "retry", False)
    if retry and (preset or models or levels or media or also is not None or channels):
        raise CliError("invalid_arguments", "--retry finishes the last change as it was asked; name no changes with it.")
    agent = agent_id(credential, args.agent)
    try:
        snapshot = configuration(credential, agent)
    except CliError as exc:
        if exc.result["error"]["code"] != "agent_not_found" or not exc.result["error"].get("resolved_agent"):
            raise
        agent = exc.result["error"]["resolved_agent"]
        snapshot = configuration(credential, agent)
    if getattr(args, "refresh", False):
        snapshot = refreshed(credential, agent, snapshot)
    if not retry and not preset and not models and not levels and not media and also is None and not channels:
        print(dumps(snapshot))
        return 0
    models, media, also, channels = served_changes(snapshot, models, media, also, channels)
    # A change that didn't finish may be half applied: it is finished before another is asked for.
    unfinished = snapshot.get("lastJob") if (snapshot.get("lastJob") or {}).get("status") == "failed" else None
    if retry and not unfinished:
        raise CliError("invalid_arguments", "This agent has no unfinished model change to retry.")
    if unfinished and not retry:
        raise CliError("model_update_pending", f"The last model change ({unfinished.get('id')}) didn't finish. "
                                               f"Run oo agents models {args.agent} --retry to finish it before choosing another.")
    if not snapshot.get("editable"):
        raise CliError(snapshot.get("reason") or "model_runtime_unsupported",
                       "This agent's models can't be changed now: " + not_editable(snapshot) + ".")
    if levels and snapshot.get("runtime") != "openclaw":
        raise CliError("model_thinking_unsupported", "Only an OpenClaw agent takes a thinking level per role.")
    params = {"botId": agent, "revision": snapshot["revision"]}
    if unfinished:
        selection = unfinished.get("selection")
        params.update(selection=selection, retryJobId=unfinished.get("id"))
    else:
        selection = selection_for(snapshot, preset, models, levels, media, also, channels)
        params["selection"] = selection
    try:
        result = jobs.submit(credential, "agents.config", params, action="model")
    except transport.RequestFailure as exc:
        body = exc.details.get("body")
        newer = newer_fields(body)
        if newer:
            raise CliError("sunport_release_too_old", f"This Sunport's release is older than the one that takes {newer}: it "
                                                      "refused them. They arrive with a later Sunport release (oo sunport "
                                                      "health shows this one's). Until then name fallbacks without @LEVEL and "
                                                      "leave subagent.fallbacks out.") from None
        if exc.code != "api_forbidden" or not isinstance(body, dict) or body.get("error") != "permission_denied":
            raise
        raise CliError("permission_denied", CHANGE_REFUSED) from None
    job = result["job"]
    # An agent moved its own roles off models failing for it: what it did, for it to tell whoever asked.
    moves = [move for move in result.get("moved") or [] if isinstance(move, dict)]
    if moves:
        result["note"] = " ".join(
            f"Moved {move.get('role')} from {move.get('from')} to {move.get('to')}: {move.get('failed')} failed for this "
            f"agent {move.get('failures')} time{'' if move.get('failures') == 1 else 's'} since "
            f"{str(move.get('since') or '')[11:16]} UTC." for move in moves)
    if old_names.read(snapshot, "localClem"):
        # Clem's gateway restarts to apply it, ending the turn that asked.
        result["note"] = ("Saving restarts Clem's gateway. From Clem's own chat, don't wait for the job: "
                          "the chat gets a notice when it ends. Otherwise follow it with oo jobs wait " + job["id"] + ".")
    if args.wait:
        return jobs.wait(credential, job["id"], args.timeout, 2, token_file=getattr(args, "token_file", None),
                         conversation_bound=result.get("conversationBound"))
    print(dumps({**result, "selection": selection}))
    return 0
