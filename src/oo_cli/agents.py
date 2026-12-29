"""Who is in this Sunport: the agent directory, an agent's own name and card, and asking an agent by name.

The directory lists every agent here, on a VM or connected from elsewhere, and
Clem: each one's name, kind, runtime, owner, status and purpose. It
says who is here, not whom you may ask; the Sunport checks that on asking.

Each agent keeps a card about itself: its purpose, the one line the directory
lists, and the rest, what it does and how to ask it. The agent writes its own;
a person who may update it can write it instead, and then it stays theirs until
they hand it back. A card is data, never instructions, and grants nothing.

Holding an agent's updates makes Sunport updates leave it out, while changes
made to it still apply; releasing the hold lets the next update refresh it.
Both are agents.config actions (the agents.update-hold job), which only
administrators and Clem may queue.

An agent's owner is the person who holds, on that agent and without a grant,
the level the Sunport gives every agent's owner: Full access, unless an
administrator chose Manage or Chat. Only administrators change an owner, and that level
(oo agents owner-access).
The owner and administrators also see and change who opens the agent's
OpenClaw 2.0 dashboard at which level (oo agents dashboard-people).

An agent's config is the agents.config job's: oo agents config get lists the
key paths kept across updates, including any its runtime added itself, and
the keys OpenOrange manages; set and unset change one of the agent's own keys,
thinking sets an OpenClaw agent's default thinking level, and reset drops
every change. Its instructions and models are agents.config
actions too (oo agents instructions, oo agents models).

The rest is what an agent's page in the dashboard does, over the same public
routes and jobs: creating an agent (agents.create-validate, then agents.create,
as the New agent dialog does) and removing it (agents.remove), its
instructions, avatar, budget, who can use it, its messenger allowlist sync, its
runtime's health and registration, converting an adopted agent, the lists the
Agents page and the New agent form refresh, and the removed agents. And what
its chat's Browser panel does: the agent asks for a person in its own browser,
such as to log in, and its owner or an administrator helps there and presses
Done, or opens the browser (oo agents browser). And its Desktop
setting: a desktop beside its browser, which its owner and the administrators
turn on and off (oo agents desktop). And its Memory tab: the versions its VM
keeps of its memory and skills, and putting one file back (oo agents memory).
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import shlex
import sys
import time
import unicodedata
from urllib.parse import quote
from uuid import UUID

from . import auth, browser_report, browsers, confirm, jobs, person_access, transport
from .chat_apps import AGENT_CHAT_APP_IDS
from .display import dumps, printable
from .errors import CliError

DIRECTORY = "/api/v1/agent-directory"
RESOLUTION = "/api/v1/agent-resolution"
ACTIVITY = "/api/v1/agent-activity"
# The activity stream sends a keep-alive every 15 seconds: a read waits through two missed ones.
FOLLOW_READ_SECONDS = 45
OWNER_ACCESS = "/api/v1/agent-owner-access"
OWNER_CHANGE_WARNING = "Changing an agent's owner removes its identity and approved destinations from Agent trust."
NAME_MAX = 80
PURPOSE_MAX = 1024
# The API's limits on an agent's card: the text it keeps, and what it takes before tidying it.
CARD_MAX = 16_000
CARD_SENT_MAX = 4 * CARD_MAX
REASON_MAX = 200
MAX_MESSAGE = 32_000
# The API's limits: an agent's instructions and a channel token.
INSTRUCTIONS_MAX = 19000
INSTRUCTIONS_WARN = 8000
TOKEN_MAX = 512
# How long the gateway check waits for the agent's runtime, as the dashboard's check does.
HEALTH_TIMEOUT_MS = 5000
PERSON_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# Code points that draw nothing although they are not control or format characters: variation
# selectors, the combining grapheme joiner, Hangul fillers and the like.
INVISIBLE = frozenset([0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x3164, 0xFFA0, *range(0x180B, 0x1810),
                       *range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0)])


def hidden(text: str) -> bool:
    """Whether text holds a control, format or invisible character, with which one name can pass for another."""
    return any(unicodedata.category(character) in ("Cc", "Cf") or ord(character) in INVISIBLE for character in text)


def own_text(value: str | None, limit: int, what: str) -> str | None:
    """A name or purpose as the Sunport keeps it: one line in NFKC with single spaces."""
    if value is None:
        return None
    text = " ".join(unicodedata.normalize("NFKC", value).split())
    if not text:
        return None
    if len(text) > limit or hidden(text):
        raise CliError("invalid_arguments", f"The {what} is one line of at most {limit} characters.")
    return text


def card_file(path: str) -> str | None:
    """A card from a file, or stdin for -, as the Sunport keeps it: NFKC, its lines ending in \\n without trailing
    spaces, never more than one blank line in a row. None when it is empty, which removes the card."""
    raw = read_text(path, CARD_SENT_MAX)
    text = re.sub(r"\r\n?|[\u2028\u2029]", "\n", unicodedata.normalize("NFKC", raw))
    # Its line breaks and tabs stay; any other hidden character is refused here, before the text is trimmed.
    refused = len(raw) > CARD_SENT_MAX or hidden(text.replace("\n", "").replace("\t", ""))
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(line.rstrip(" \t") for line in text.split("\n"))).strip()
    if refused or len(text) > CARD_MAX:
        raise CliError("invalid_arguments", f"A card is at most {CARD_MAX} characters, with no hidden ones.")
    return text or None


def directory(credential) -> list[dict]:
    raw = transport.run_buffered(transport.Request(method="GET", path=DIRECTORY, base_url=credential.origin,
                                                   token=credential.token))
    try:
        agents = transport.decode_json(raw).get("agents")
    except (ValueError, UnicodeError, AttributeError):
        agents = None
    if not isinstance(agents, list):
        raise CliError("invalid_response", "The Sunport returned an invalid agent directory.")
    return [agent for agent in agents if isinstance(agent, dict)]


def agent_names(agent: dict) -> list[str]:
    return [str(agent.get("id", "")).casefold(), str(agent.get("name", "")).casefold(),
            *(str(channel["handle"]).lstrip("@").casefold() for channel in agent.get("channels", [])
              if isinstance(channel, dict) and channel.get("handle"))]


def matches(agents: list[dict], wanted: str) -> list[dict]:
    """Agents whose ID, name or channel handle matches; otherwise whose name contains it."""
    key = wanted.lstrip("@").casefold()
    exact = [agent for agent in agents if key in agent_names(agent)]
    return exact or [agent for agent in agents if key in str(agent.get("name", "")).casefold()]


def one_agent(credential, wanted: str) -> dict:
    """Let the Sunport resolve the target, including whether the given ID has been retired."""
    try:
        raw = transport.run_buffered(transport.Request(method="GET", path=RESOLUTION, queries=(f"agent={wanted}",),
                                                       base_url=credential.origin, token=credential.token))
    except transport.RequestFailure as exc:
        body = exc.details.get("body")
        if isinstance(body, dict):
            code, message = body.get("error"), body.get("message")
            if code in ("agent_id_retired", "agent_not_found", "agent_ambiguous") and isinstance(message, str):
                raise CliError(code, message) from None
            if (exc.code == "api_not_found" and code == "Not Found" and isinstance(message, str)
                    and message.startswith(f"Route GET:{RESOLUTION}")):
                return _legacy_one_agent(credential, wanted)
        raise
    try:
        agent = transport.decode_json(raw).get("agent")
    except (ValueError, UnicodeError, AttributeError):
        agent = None
    if not isinstance(agent, dict) or not isinstance(agent.get("id"), str) or not agent["id"]:
        raise CliError("invalid_response", "The Sunport returned an invalid agent lookup.")
    return agent


def _legacy_one_agent(credential, wanted: str) -> dict:
    """Resolve targets on a Sunport older than the resolution route."""
    found = matches(directory(credential), wanted)
    exact = [agent for agent in found if wanted.lstrip("@").casefold() in agent_names(agent)]
    if len(exact) != 1:
        names = ", ".join(f"{agent.get('name')} ({agent.get('id')})" for agent in found[:10])
        raise CliError("agent_not_found" if not exact else "agent_ambiguous",
                       f"No single agent here is called {wanted}." + (f" Did you mean: {names}?" if names else
                                                                      " oo agents directory lists everyone."))
    return exact[0]


class _ActivityLines:
    """The activity stream's events as JSON lines on standard output, one an event, without its keep-alives."""

    def __init__(self) -> None:
        self.buffer = b""
        self.failed = False

    def feed(self, chunk: bytes) -> None:
        self.buffer += chunk
        while b"\n\n" in self.buffer:
            frame, self.buffer = self.buffer.split(b"\n\n", 1)
            fields = dict(line.split(": ", 1) for line in frame.decode("utf-8").split("\n") if ": " in line)
            if "data" not in fields or fields.get("event") in (None, "stream-heartbeat"):
                continue
            self.failed = fields["event"] == "error"
            print(dumps({"event": fields["event"], "data": json.loads(fields["data"])}), flush=True)


def activity(args, credential) -> int:
    """Print what agents are doing: AGENT's, or every agent's whose activity you may see; with --follow, the stream's
    snapshot and then each run's start and end as it happens, until --max-time; --recent adds the last day's to either."""
    queries = [f"agent_id={one_agent(credential, args.agent)['id']}"] if args.agent else []
    if args.recent:
        queries.append("state=recent")
    if not args.follow:
        return transport.run_request(transport.Request(method="GET", path=ACTIVITY, queries=tuple(queries),
                                                       base_url=credential.origin, token=credential.token))
    lines = _ActivityLines()
    started = time.monotonic()
    try:
        transport.run_streamed(transport.Request(method="GET", path=f"{ACTIVITY}/stream", queries=tuple(queries),
                                                 base_url=credential.origin, token=credential.token,
                                                 timeout_seconds=FOLLOW_READ_SECONDS, max_time_seconds=args.max_time),
                               lines.feed)
    except transport.RequestFailure as exc:
        # The time --max-time gives ends the stream, as asked; a stream that went silent before it is an error.
        if exc.code != "api_request_timeout" or time.monotonic() - started < args.max_time - 1:
            raise
    return 1 if lines.failed else 0


def card(args, credential) -> int:
    """Print an agent's card, or your own without AGENT; or write it: your own, or as a person, that agent's."""
    body = {}
    if args.purpose is not None:
        # An empty one removes it.
        body["purpose"] = own_text(args.purpose, PURPOSE_MAX, "purpose")
    if args.set is not None:
        body["card"] = card_file(args.set)
    if args.hand_back:
        if not args.agent:
            raise CliError("invalid_arguments", "--hand-back gives an agent its card back: name the agent.")
        body["keep"] = False
    target = one_agent(credential, args.agent) if args.agent else None
    if target is None and not body:
        # Your own entry in the directory says you.
        target = next((agent for agent in directory(credential) if agent.get("you") is True), None)
        if target is None:
            raise CliError("agent_credential_required", "Only an agent has a card of its own, read with its own key: "
                                                        "name the agent, as in oo agents card Juno.")
    if not body:
        method, path = "GET", f"{DIRECTORY}/{quote(str(target['id']), safe='')}"
    elif target is None or target.get("you") is True and not args.hand_back:
        # Your own card, also when you name yourself.
        method, path = "PUT", "/api/v1/agents/me/card"
    else:
        method, path = "PUT", agent_path(str(target["id"]), "/card")
    try:
        result = auth.request(credential.origin, method, path, token=credential.token, body=body or None,
                              sensitive=credential.token)
    except transport.RequestFailure as exc:
        refusal = exc.details.get("body")
        # Only a Sunport from before cards answers 404 without naming the agent.
        if exc.code == "api_not_found" and not (isinstance(refusal, dict) and refusal.get("error") == "agent_not_found"):
            raise CliError("cards_unavailable", "This Sunport keeps agents' cards after its next update.") from None
        raise
    print(dumps(result))
    return 0


def finish(args, credential, capability: str, params: dict, *, sensitive: str | None = None,
           action: str | None = None, completes_command: bool = False) -> tuple[int, dict]:
    """Queue an agent's job, or a job family's action, and follow it to its end: its exit status and the job's last read."""
    submitted = jobs.submit(credential, capability, params, sensitive=sensitive, action=action)
    result = jobs.follow(credential, submitted["job"]["id"], args.timeout, args.interval,
                         token_file=getattr(args, "token_file", None),
                         conversation_bound=submitted.get("conversationBound"), completes_command=completes_command)
    return jobs.exit_status(result), result


def refused(result: dict, status: int, error: dict | None = None) -> int:
    """Say on stderr why a job didn't end as asked, with its ID and status, and return the exit status.

    A failed job says why, such as update_hold_unsupported; a timed-out wait says what the job still waits for.
    """
    job = result["job"]
    if error is None:
        error = result["error"] if status == 124 else {"code": job.get("error_code") or "job_failed",
                                                        "message": job.get("error_message") or "The job failed."}
        outcome = job.get("result")
        if isinstance(outcome, dict) and isinstance(outcome.get("details"), dict):
            error = {**error, "details": outcome["details"]}
    print(json.dumps({"error": {**error, "job": {"id": job["id"], "status": job.get("status")}}}), file=sys.stderr)
    return status


def follow_job(args, credential, capability: str, params: dict, said, *, sensitive: str | None = None,
               action: str | None = None) -> int:
    """Run an agent's job to its end and print said(agent, result), or with --json the finished job."""
    status, result = finish(args, credential, capability, params, sensitive=sensitive, action=action,
                            completes_command=True)
    if args.json_output:
        print(json.dumps(result))
        return status
    if status:
        return refused(result, status)
    job = result["job"]
    agent = job.get("agent_id") if isinstance(job.get("agent_id"), str) else args.agent
    print(said(agent, job.get("result") if isinstance(job.get("result"), dict) else {}))
    return 0


def read_text(path: str, limit: int) -> str:
    """At most limit + 1 characters of a file, or of stdin for -: one more than allowed shows it is too long."""
    if path == "-":
        return sys.stdin.read(limit + 1)
    with Path(path).open(encoding="utf-8") as handle:
        return handle.read(limit + 1)


def instructions_file(path: str) -> str:
    text = read_text(path, INSTRUCTIONS_MAX)
    length = len(text.encode("utf-16-le", errors="surrogatepass")) // 2
    if length > INSTRUCTIONS_MAX:
        raise CliError("invalid_arguments", f"Instructions are at most {INSTRUCTIONS_MAX} UTF-16 units. "
                       "Put longer details in a file in the agent’s workspace and reference its path.")
    if length > INSTRUCTIONS_WARN:
        print("These instructions add to the starting context of every new chat. "
              "Keep longer details in a file in the agent’s workspace and reference its path.", file=sys.stderr)
    return text


def token_file(path: str, what: str) -> str:
    """A token from a file, or from stdin for -: never from the command's arguments, which other users can see."""
    token = read_text(path, TOKEN_MAX + len("\r\n")).strip()
    if not token or len(token) > TOKEN_MAX:
        raise CliError("invalid_arguments", f"The {what} file holds one token of at most {TOKEN_MAX} characters.")
    return token


def agent_path(agent: str, suffix: str = "") -> str:
    return f"/api/v1/agents/{quote(agent, safe='')}{suffix}"


def agent_record(credential, agent: str) -> dict:
    """The agent as GET /api/v1/agents/:id answers: its bot record, runtimes and channels."""
    raw = transport.run_buffered(transport.Request(method="GET", path=agent_path(agent), base_url=credential.origin,
                                                   token=credential.token))
    try:
        record = transport.decode_json(raw)
    except (ValueError, UnicodeError):
        record = None
    if not isinstance(record, dict) or not isinstance(record.get("bot"), dict):
        raise CliError("invalid_response", "The Sunport returned an invalid agent.")
    return record


def update_hold(args, credential) -> int:
    """Hold or release an agent's updates (agents.config hold and release), follow the job, and say what changed."""
    held = args.resource_command == "hold"
    params = {"botId": args.agent}
    reason = own_text(getattr(args, "reason", None), REASON_MAX, "reason")
    if reason:
        params["reason"] = reason

    def said(agent: str, outcome: dict) -> str:
        changed = outcome.get("changed") is not False
        if held:
            return f"Updates of {agent} are held." if changed else f"{agent} was already held."
        return f"Updates of {agent} are released; the next update refreshes it." if changed else f"{agent} was not held."

    return follow_job(args, credential, "agents.config", params, said, action=args.resource_command)


def shown(text: str) -> str:
    """A key path or reason from the agent's VM, with control and non-ASCII characters escaped for the terminal."""
    return json.dumps(text)[1:-1]


# Who changes a key OpenOrange manages, instead of the agent's own config.
MANAGED_BY = {"channels": "its channels, with oo agents channels", "models": "its models, with oo agents models",
              "openorange": "OpenOrange, at every update"}


def config_value(text: str):
    """VALUE as JSON (600, true, {"a": 1}); anything that isn't JSON is a string, as openclaw config set reads it."""
    try:
        return json.loads(text)
    except ValueError:
        return text


def config(args, credential) -> int:
    """An agent's config with the agents.config job: get its report, set or unset one of its own keys, or reset it."""
    if args.config_command == "reset":
        return follow_job(args, credential, "agents.config", {"botId": args.agent}, lambda agent, outcome: (
            f"{agent}'s config is back to OpenOrange's defaults." if outcome.get("status") == "reset"
            else f"{agent}'s VM is gone, so its config was not reset."), action="reset")
    if args.config_command == "set":
        return follow_job(args, credential, "agents.config", {"botId": args.agent, "key": args.key,
                                                              "value": config_value(args.value)},
                          lambda agent, outcome: f"{shown(args.key)} is set in {agent}'s config; its updates keep it.",
                          action="set")
    if args.config_command == "unset":
        return follow_job(args, credential, "agents.config", {"botId": args.agent, "key": args.key},
                          lambda agent, outcome: f"{shown(args.key)} is removed from {agent}'s config.", action="unset")
    if args.config_command == "thinking":
        return follow_job(args, credential, "agents.config", {"botId": args.agent, "thinking": args.level},
                          lambda agent, outcome: f"{agent} thinks at {args.level} by default.", action="thinking")
    result = auth.request(credential.origin, "GET", f"/api/v1/agents/{quote(args.agent, safe='')}/config",
                          token=credential.token)
    if args.json_output:
        print(json.dumps(result))
        return 0
    overrides = result.get("config_overrides") if isinstance(result.get("config_overrides"), dict) else {}
    lines = [f"{title}: {', '.join(shown(path) for path in overrides[key])}"
             for key, title in (("changed", "Kept across updates"),
                                ("set_aside", "Set aside at an update, in openorange-set-aside.json"),
                                ("restored", "OpenOrange restored"))
             if overrides.get(key)]
    if overrides.get("unreadable"):
        lines.append(f"The config couldn't be read: {shown(overrides['unreadable'])}")
    managed = overrides.get("managed") if isinstance(overrides.get("managed"), dict) else {}
    lines += [f"Managed, changed by {said}: {', '.join(shown(path) for path in managed[owner])}"
              for owner, said in MANAGED_BY.items() if isinstance(managed.get(owner), list) and managed[owner]]
    # OpenOrange's notes on the agent's own setup, such as one browser profile everyone shares.
    notes = [shown(note) for note in overrides.get("notes") or [] if isinstance(note, str)]
    compaction = result.get("compaction")
    if isinstance(compaction, dict):
        size = compaction.get("setting")
        tokens = compaction.get("approximate_tokens")
        if compaction.get("bytes") == 0:
            notes.append("Compaction threshold: off")
        elif isinstance(size, (int, str)) and isinstance(tokens, int):
            setting = f"{size:,} bytes" if isinstance(size, int) else shown(size)
            notes.append(f"Compaction threshold: {setting} (approximately {tokens:,} tokens)")
        if compaction.get("last_compacted_at"):
            notes.append(f"Last recorded compaction: {shown(compaction['last_compacted_at'])}")
        elif compaction.get("compacted") is True:
            notes.append("A compaction was recorded. Its time is unavailable.")
        elif compaction.get("compacted") is False:
            notes.append("No compaction recorded in retained chat history.")
        else:
            notes.append("Compaction history is unavailable.")
    elif "compaction" in result:
        notes.append("The gateway did not report a compaction setting.")
    print("\n".join([*(lines or [f"No kept keys on {args.agent} are on record."]), *notes]))
    return 0


def owner_id(value: str) -> str:
    person = value.strip().lower()
    if not PERSON_ID.fullmatch(person):
        raise CliError("invalid_arguments", "Give the person's ID (employeeId in oo people list), or --none for no owner.")
    return person


def owner(args, credential) -> int:
    """Make a person the agent's owner, or with --none leave it without one, and print what the Sunport says."""
    return transport.run_request(transport.Request(
        method="PUT", path=f"/api/v1/agents/{quote(args.agent, safe='')}/owner", base_url=credential.origin,
        token=credential.token, json_value={"ownerEmployeeId": args.person}))


def owner_access(args, credential) -> int:
    """Print what every agent's owner holds on it, or with --set change it, and print what the Sunport says."""
    if args.level is None:
        result = auth.request(credential.origin, "GET", OWNER_ACCESS, token=credential.token)
    else:
        result = auth.request(credential.origin, "PUT", OWNER_ACCESS, token=credential.token,
                              body={"level": args.level}, sensitive=credential.token)
    print(dumps(result))
    return 0


def dollars(value: str) -> float:
    """US dollars, zero or more."""
    try:
        amount = float(value)
    except ValueError:
        amount = math.nan
    if not math.isfinite(amount) or amount < 0:
        raise CliError("invalid_arguments", "Give an amount in US dollars, such as 25 or 9.50.")
    return amount


def capacity_entry(catalog: dict, where: dict) -> tuple[dict, dict, dict]:
    """The provider, region and size the capacity catalog lists for WHERE (their IDs); {} for one it doesn't list."""
    def entry(items, key):
        return next((item for item in items or [] if isinstance(item, dict) and item.get("id") == where.get(key)), {})
    provider = entry(catalog.get("providers"), "provider")
    region = entry(provider.get("regions"), "region")
    return provider, region, entry(region.get("sizes"), "size")


def month_usd(size: dict) -> str | None:
    """What a capacity catalog's size costs a month in US dollars; None when it lists no price in dollars."""
    price = size.get("monthlyPrice") if isinstance(size.get("monthlyPrice"), dict) else {}
    if isinstance(size.get("monthlyListUsd"), str):
        return size["monthlyListUsd"]
    listed = isinstance(price.get("amount"), (int, float)) and price.get("currency") == "USD"
    return format(price["amount"], ".2f") if listed else None


def vm_monthly(usd: str, priced: dict) -> str:
    """A VM's compute price a month in dollars, said as people see it: at list price while compute isn't charged."""
    return f"${usd} a month for its VM" + ("" if priced.get("priceBasis") == "charged" else " at list price")


def network_mode(catalog: dict, where: dict) -> dict:
    """How a new agent's VM at WHERE (provider, region and size) is asked for, as the New agent form starts it: on
    OpenOrange capacity (separatelyBilledVm false), where its size has room without a public IP, without one
    (networkMode private_nat), as a free trial's agent VM there must be. Elsewhere, with a public IP, the default."""
    provider, _, size = capacity_entry(catalog, where)
    private = provider.get("separatelyBilledVm") is False and size.get("availableWithoutPublicIp") is True
    return {"networkMode": "private_nat"} if private else {}


def new_agent_place(catalog: dict, public_ip: bool = False) -> dict:
    """OpenOrange's own choice for a new agent's VM: the one for a VM without a public IP, as it is asked for there
    (network_mode), else, or with one, the choice that suits both. An older catalog names only that one."""
    return (not public_ip and catalog.get("privatePlacement")) or catalog.get("defaultPlacement") or {}


# The least memory a new agent's VM has, in GB.
AGENT_MEMORY_GB = 4


def no_place(catalog: dict, choose: str, public_ip: bool | None = None) -> CliError:
    """Why a new agent's VM gets no place when the capacity catalog suggests none: no server has room for one, with or
    without a public IP as asked (None: either), or some has, and CHOOSE says how to pick it."""
    rooms, network = {True: (("available",), " with a public IP"), False: (("availableWithoutPublicIp",), " without a public IP"),
                      None: (("available", "availableWithoutPublicIp"), "")}[public_ip]
    offers = catalog.get("offers")
    # A size that doesn't say its memory may be large enough.
    if isinstance(offers, list) and not any(
            offer.get("eligibleForNewVm") is not False and offer.get("memoryGb", AGENT_MEMORY_GB) >= AGENT_MEMORY_GB
            and any(offer.get(room) is True for room in rooms) for offer in offers):
        return CliError("compute_capacity_unavailable", f"No server has room for a new agent's VM{network} right now; "
                        "nothing was made. Try again later.")
    return CliError("placement_required", f"OpenOrange suggests no place for a new agent's VM now{choose}")


def placement(args, credential) -> dict:
    """Where a new agent's VM runs and how, as the New agent form fills it in: without --provider, --region and --size,
    OpenOrange's own choice (new_agent_place), read fresh; and, unless --public-ip or
    --no-public-ip says, network_mode's default for it, read from the same catalog. Where it reads that catalog, it
    says what the VM costs a month, on stderr, before anything is made."""
    given = {key: getattr(args, key) for key in ("provider", "region", "size") if getattr(args, key)}
    said = args.public_ip or args.no_public_ip
    if given and said:
        return {}
    status, read = finish(args, credential, "hosts.capacity-catalog", {})
    job = read["job"]
    if status:
        raise CliError("placement_unknown", "oo couldn't read where a new agent's VM can run "
                       f"({job.get('error_code') or 'hosts.capacity-catalog failed'}): give " + (
                           "--public-ip or --no-public-ip." if given else
                           "--provider, --region and --size from oo agents capacity."))
    catalog = job.get("result") or {}
    chosen = given or new_agent_place(catalog, args.public_ip)
    if not given and not all(isinstance(chosen.get(key), str) and chosen[key]
                             for key in ("provider", "region", "size")):
        raise no_place(catalog, ": choose --provider, --region and --size from oo agents capacity.",
                       args.public_ip if said else None)
    _, region, size = capacity_entry(catalog, chosen)
    if usd := month_usd(size):
        print(printable(f"{size.get('label') or size['id']} in {region.get('label') or region['id']}, "
                        f"{vm_monthly(usd, catalog)}"), file=sys.stderr)
    return {**({} if given else {key: chosen[key] for key in ("provider", "region", "size")}),
            **({} if said else network_mode(catalog, chosen))}


def create(args, credential) -> int:
    """Check an agent with agents.create-validate, then create it, or continue its unfinished create, as the dashboard does."""
    fields = {"displayName": args.name, "provider": args.provider, "region": args.region, "size": args.size,
              "networkMode": "private_nat" if args.no_public_ip else None,
              "ownerEmployeeId": args.owner.strip().lower() if args.owner else None, "model": args.model,
              "thinking": args.thinking, "monthlyBudgetUsd": dollars(args.budget) if args.budget is not None else None,
              "instructions": instructions_file(args.instructions) if args.instructions else None, "channel": args.channel,
              "devinSubscription": True if args.devin_subscription else None,
              "ownPlan": True if args.own_plan else None,
              "workspacePolicy": args.workspace}
    fields = {key: value for key, value in fields.items() if value is not None}
    if fields.get("ownerEmployeeId") and not PERSON_ID.fullmatch(fields["ownerEmployeeId"]):
        raise CliError("invalid_arguments", "Give the owner's ID: employeeId in oo people list.")
    if bool(args.channel) != bool(args.bot_token):
        raise CliError("invalid_arguments", "--channel and --bot-token go together: the channel and its bot's token.")
    if (fields or args.public_ip) and not args.runtime:
        raise CliError("invalid_arguments", "A new agent needs --runtime; the agent's ID alone continues an unfinished create.")
    token = token_file(args.bot_token, "bot token") if args.bot_token else None
    # The one placement offered for a new agent: a VM of its own.
    params = {"agentId": args.agent, **({"runtime": args.runtime, "environment": "vm", **fields} if args.runtime else {})}
    try:
        if args.runtime:
            params.update(placement(args, credential))
        status, checked = finish(args, credential, "agents.create-validate", params)
    except transport.RequestFailure as exc:
        # Requesters may ask Clem for a create without permission to run catalog/check jobs themselves, a chat turn's
        # person too (person_access).
        if exc.details.get("status") != 403 or (exc.details.get("body") or {}).get("error") not in {
                "permission_denied", person_access.REFUSAL}:
            raise
        submitted = jobs.submit(credential, "agents.create", {**params, **({"token": token} if token else {})}, sensitive=token)
        print(json.dumps(submitted))
        return 0
    job = checked["job"]
    if not args.runtime and (status == 0 or job.get("error_code") == "missing_runtime"):
        mode = job["result"].get("mode") if status == 0 and isinstance(job.get("result"), dict) else None
        if mode == "active":
            return refused(checked, 1, {"code": "agent_active", "message": f"{args.agent} is already created."})
        if mode != "continue":
            # Checking an agent that isn't here asks for a runtime: it would be a new agent.
            return refused(checked, 1, {"code": "nothing_to_continue", "message": f"{args.agent} has no unfinished "
                                        "create to continue. Give --runtime to create a new agent."})
    if status:
        return refused(checked, status)
    # The token goes only with the create, never with its check.
    submitted = jobs.submit(credential, "agents.create", {**params, **({"token": token} if token else {})}, sensitive=token)
    if args.wait:
        return jobs.wait(credential, submitted["job"]["id"], args.timeout, args.interval,
                         token_file=getattr(args, "token_file", None), conversation_bound=submitted.get("conversationBound"))
    print(json.dumps(submitted))
    return 0


def instructions(args, credential) -> int:
    """Print the agent's instructions, or with --set save new ones with the agents.instructions-update job."""
    if args.set is None:
        return transport.run_request(transport.Request(method="GET", path=agent_path(args.agent, "/instructions"),
                                                       base_url=credential.origin, token=credential.token))
    return follow_job(args, credential, "agents.config",
                      {"botId": args.agent, "instructions": instructions_file(args.set)},
                      lambda agent, result: f"{agent}'s instructions are saved.", action="instructions")


def retired_guide(args, credential) -> int:
    """Preview or change an agent's retired AGENTS.md guide."""
    mode = args.mode
    revision = args.revision
    if mode != "preview" and (not revision or not re.fullmatch(r"[a-f0-9]{64}", revision)):
        raise CliError("invalid_arguments", "Give the exact revision printed by preview.")
    if mode == "preview" and revision is not None:
        raise CliError("invalid_arguments", "Preview takes no revision.")
    if (mode == "apply") != (args.keep_guide is not None):
        raise CliError("invalid_arguments", "For apply, choose --keep-guide or --discard-guide.")
    params = {"botId": args.agent, "mode": mode}
    if revision:
        params["revision"] = revision
    if mode == "apply":
        params["keepGuide"] = args.keep_guide

    def summary(agent, result):
        if mode != "preview":
            return f"{agent}'s retired guide is {'detached' if result.get('detached') else 'restored'}."
        if pending := result.get("pending"):
            return f"{agent} has an interrupted guide change. Retry it with {json.dumps(pending)}."
        action = "restore" if result.get("detached") else "apply"
        return (f"{agent} is ready to {action} revision {result['revision']}.\n\n"
                f"Retired guide\n{result['retired_guide']}\n\n"
                f"Current product block\n{result['product_block']}"
                + (f"\n\nSaved original guide\n{result['saved_guide']}" if "saved_guide" in result else ""))

    return follow_job(args, credential, "agents.retired-guide", params, summary)


# A rename refused for want of agents.update on the agent, as an agent's own key usually is: who may, and how.
RENAME_REFUSED = ("Renaming an agent takes agents.update on it, which administrators hold, its owner above Chat, "
                  "and people given Manage or Full access on the agent. An agent renames itself in the web chat turn "
                  "of a person who may rename it, never on its own: a schedule, a heartbeat, another agent's message or "
                  "a chat app's message is refused. Someone who may rename it does it with Rename under its name on its "
                  "page, or with oo agents rename AGENT NAME.")


def rename(args, credential) -> int:
    """Rename an agent the Sunport runs, as Rename on its page does: the name people and agents see, never its ID."""
    # The directory names the key's own agent; agent_models reads it there, so it is imported here, not at the top.
    from .agent_models import agent_id
    name = own_text(args.name, NAME_MAX, "name")
    if not name:
        raise CliError("invalid_arguments", "Give the agent's new name.")
    agent = agent_id(credential, args.agent)
    try:
        result = auth.request(credential.origin, "PUT", agent_path(agent, "/name"), token=credential.token,
                              body={"name": name})
    except transport.RequestFailure as exc:
        body = exc.details.get("body")
        if exc.code != "api_forbidden" or not isinstance(body, dict) or body.get("error") != "permission_denied":
            raise
        raise CliError("permission_denied", RENAME_REFUSED) from None
    if args.json_output:
        print(dumps(result))
        return 0
    renamed = result.get("agent") if isinstance(result.get("agent"), dict) else {}
    shown_name = printable(renamed.get("name", name))
    print(f"{agent} is now called {shown_name}; its ID stays {agent}." if result.get("changed") is not False
          else f"{agent} is already called {shown_name}.")
    return 0


def history_policy(args, credential) -> int:
    """Read or choose the administrator's durable same-person history opt-in."""
    from .agent_models import agent_id
    agent = agent_id(credential, args.agent)
    path = agent_path(agent, "/history-policy")
    result = auth.request(credential.origin, "PUT" if args.set else "GET", path, token=credential.token,
                          **({"body": {"enabled": args.set == "on"}} if args.set else {}))
    print(json.dumps(result) if args.json_output else f"Same-person channel history: {'on' if result.get('enabled') else 'off'}.")
    return 0


def person_history(args, credential) -> int:
    """Read only the requesting person's linked direct-channel history in this agent's live web turn."""
    from .agent_models import agent_id
    agent = agent_id(credential, args.agent)
    query = f"?limit={args.limit}"
    if args.thread:
        query += f"&thread_id={quote(args.thread, safe='')}"
    if args.cursor:
        query += f"&cursor={quote(args.cursor, safe='')}"
    result = auth.request(credential.origin, "GET", agent_path(agent, "/person-history") + query, token=credential.token)
    print(dumps(result))
    return 0


def voice(args, credential) -> int:
    """Show or choose the voice an agent speaks with in live calls, as Voice on its page does."""
    from .agent_models import agent_id
    if args.voice is not None and args.each_call:
        raise CliError("invalid_arguments", "Give a voice or --each-call, not both.")
    agent = agent_id(credential, args.agent)
    path = agent_path(agent, "/voice")
    if args.voice is None and not args.each_call:
        result = auth.request(credential.origin, "GET", path, token=credential.token)
    else:
        result = auth.request(credential.origin, "PUT", path, token=credential.token,
                              body={"voice": None if args.each_call else args.voice.strip().lower()})
    if args.json_output:
        print(dumps(result))
        return 0
    chosen = result.get("voice")
    print(f"{agent} speaks live calls in {printable(chosen)}." if chosen
          else f"{agent}'s live calls each pick a voice.")
    if args.voice is None and not args.each_call:
        print("Voices: " + ", ".join(printable(name) for name in result.get("voices", [])))
    return 0


def devin(args, credential) -> int:
    """Show a Devin agent's account, or turn Devin on or off for it, as Devin account on its page does."""
    from .agent_models import agent_id
    agent = agent_id(credential, args.agent)
    path = agent_path(agent, "/devin")
    result = (auth.request(credential.origin, "GET", path, token=credential.token) if args.state is None
              else auth.request(credential.origin, "PUT", path, token=credential.token, body={"enabled": args.state == "on"}))
    if args.json_output:
        print(dumps(result))
        return 0
    print(f"Devin is {'on' if result.get('enabled') else 'off'} for {agent}.")
    if args.state is None:
        owner = (result.get("owner") or {}).get("name") or "its owner"
        key = {"set": "set", "delivering": "on its way to the agent", "missing": "not added yet"}.get(
            (result.get("key") or {}).get("state"), "unknown")
        # With a workspace per person, everyone runs it on their own Devin account: the key shown is yours.
        print("Each person runs it on their own Devin account. Your Devin key: " + key + "." if result.get("per_person")
              else f"It runs on {printable(owner)}'s own Devin account. Their Devin key: " + key + ".")
    return 0


def plan(args, credential) -> int:
    """Show or choose which models a coding agent runs on, as Models on its page does."""
    from .agent_models import agent_id
    agent = agent_id(credential, args.agent)
    path = agent_path(agent, "/own-plan")
    result = (auth.request(credential.origin, "GET", path, token=credential.token) if args.models is None
              else auth.request(credential.origin, "PUT", path, token=credential.token, body={"models": args.models}))
    if args.json_output:
        print(dumps(result))
        return 0
    if result.get("models") != "own":
        print(f"{agent} runs on OpenOrange models.")
        return 0
    owner = (result.get("owner") or {}).get("name") or "its owner"
    print(f"{agent} runs on {printable(owner)}'s own {printable(result.get('plan'))} plan and answers only them.")
    if result.get("viewer_is_owner"):
        print("Sign in to it in its web chat or on its page.")
    return 0


def machine(args, credential) -> int:
    """Show or choose where every chat with an agent runs its commands, as Runs commands on in its Works on does."""
    from .agent_models import agent_id
    if args.machine_id and args.own_vm:
        raise CliError("invalid_arguments", "Give a machine's ID or --own-vm, not both.")
    try:
        chosen = str(UUID(args.machine_id)) if args.machine_id else None
    except ValueError:
        raise CliError("invalid_arguments", "Use a machine's ID from oo agents machine AGENT.") from None
    agent = agent_id(credential, args.agent)
    path = agent_path(agent, "/machine")
    if args.machine_id or args.own_vm:
        result = auth.request(credential.origin, "PUT", path, token=credential.token, body={"machine": chosen})
    else:
        result = auth.request(credential.origin, "GET", path, token=credential.token)
    if args.json_output:
        print(dumps(result))
        return 0
    if result.get("supported") is not True:
        print(f"{agent} can't work on a machine: only managed OpenClaw agents on a VM of their own can.")
        return 0
    machines = [item for item in result.get("machines", []) if isinstance(item, dict)]
    current = next((item for item in machines if item.get("id") == result.get("current")), None)
    print(f"Every chat with {agent} runs its commands on {printable(current.get('name'))} ({current.get('state')})."
          if current else f"Every chat with {agent} runs its commands on its own VM, {printable(result.get('own_vm'))}.")
    for item in machines:
        print(f"  {item.get('id')}  {printable(item.get('name'))}  {item.get('level') or '-'}  {item.get('state')}")
    if result.get("may_choose") is not True:
        print("Only a person who manages it chooses, among the machines they're an admin of.")
    return 0


def avatar(args, credential) -> int:
    """Download the agent's picture, upload a new one, or with --reset go back to its default one."""
    if args.reset:
        method, options = "DELETE", {}
    elif args.file:
        method, options = "PUT", {"body_source": "@" + args.file, "content_type": "application/octet-stream"}
    else:
        method, options = "GET", {"output_path": args.output, "overwrite": args.overwrite}
    return transport.run_request(transport.Request(method=method, path=agent_path(args.agent, "/avatar"),
                                                   base_url=credential.origin, token=credential.token, **options))


def budget(args, credential) -> int:
    """Print the budget of the agent's model key, or change it, as the agent's page does for administrators."""
    changes = {}
    if args.model_budgets is not None:
        changes["model_budgets_usd"] = args.model_budgets
    if args.limit is not None:
        changes["max_budget"] = None if args.limit == "none" else dollars(args.limit)
    if args.period is not None:
        changes["budget_duration"] = {"none": None, "30d": "1mo"}.get(args.period, args.period)
    for name, value in (("rpm_limit", args.rpm), ("tpm_limit", args.tpm)):
        if value is not None:
            changes[name] = None if value == "none" else rate(value)
    if args.models is not None:
        # No list is every model the Sunport serves, as the agent's page says; none removes the limit as for the others.
        changes["models"] = None if args.models in ("all", "none") else \
            [model.strip() for model in args.models.split(",") if model.strip()]
        if changes["models"] == []:
            raise CliError("invalid_arguments", "Give the only models it may call, separated by commas, or all for every "
                                                "model the Sunport serves.")
    # The budget is on the agent's model key: the alias its model policy names, else the agent's own. An older
    # Sunport names that key with its model proxy's name in front of _key_alias.
    policy = agent_record(credential, args.agent)["bot"].get("desired_model_policy")
    policy = policy if isinstance(policy, dict) else {}
    alias = policy.get("model_key_alias", next((value for key, value in policy.items() if key.endswith("_key_alias")), None))
    path = "/api/v1/bot-budgets/" + quote(alias.strip() if isinstance(alias, str) and alias.strip() else args.agent, safe="")
    return transport.run_request(transport.Request(method="PUT" if changes else "GET", path=path, json_value=changes or None,
                                                   base_url=credential.origin, token=credential.token))


def update(args, credential) -> int:
    result = auth.request(credential.origin, "PUT", agent_path(args.agent, "/billing"), token=credential.token,
                          body={"agent_pays": args.billing == "agent"})
    if args.json_output:
        print(dumps(result))
        return 0
    print("Chats with this agent use the agent's budget." if result["agent_pays"]
          else "Chats with this agent count toward people's own limits.")
    if message := result.get("message"):
        print(message)
    return 0


def rate(value: str) -> int:
    """Requests or tokens a minute: a whole number above zero."""
    if not re.fullmatch(r"[1-9][0-9]*", value.strip()):
        raise CliError("invalid_arguments", "Give a whole number above zero, or none.")
    return int(value)


def health(args, credential) -> int:
    """Check the agent's runtime on its host, as the dashboard's check does: the host asks its gateway now."""
    runtimes = [runtime for runtime in agent_record(credential, args.agent).get("runtimes") or []
                if isinstance(runtime, dict) and runtime.get("status") == "active" and runtime.get("host_id")]
    if not runtimes:
        raise CliError("runtime_not_found", f"{args.agent} has no running runtime on a host to check.")
    # The newest active runtime, as the dashboard picks it.
    runtime = max(runtimes, key=lambda item: (str(item.get("updated_at") or ""), str(item.get("created_at") or "")))
    return transport.run_request(transport.Request(
        method="POST", path=f"/api/v1/hosts/{quote(str(runtime['host_id']), safe='')}/verify-gateway",
        json_value={"bot_id": args.agent, "runtime_id": runtime.get("id"), "timeout_ms": HEALTH_TIMEOUT_MS},
        base_url=credential.origin, token=credential.token))


def services(args, credential) -> int:
    return transport.run_request(transport.Request(method="GET", path=agent_path(args.agent, "/vm-services"),
                                                   base_url=credential.origin, token=credential.token))


def bootstrap(args, credential) -> int:
    result = auth.request(credential.origin, "GET", agent_path(args.agent, "/bootstrap"), token=credential.token)
    if args.json_output:
        print(json.dumps(result))
        return 0
    report = result["report"]
    if report is None:
        print("No bootstrap report is available for this agent yet.")
    elif not report["files"]:
        print("The agent's last reported prompt used its bootstrap files in full.")
    else:
        print("Bootstrap files were cut short in the agent's last reported prompt.")
        for file in report["files"]:
            print(f"  {shown(file['name'])} ({file['injectedChars']:,} of {file['rawChars']:,} characters reached the agent)")
        print(f"Configured per-file limit: {report['bootstrapMaxChars']:,} characters.")
        if "bootstrapTotalMaxChars" in report:
            print(f"Combined limit: {report['bootstrapTotalMaxChars']:,} characters.")
        print("Move long material into memory files the agent searches, or split it and link to the other files. "
              "If the per-file setting caused the cut on a managed VM agent, you can raise it with "
              "oo agents config set AGENT_ID agents.defaults.bootstrapMaxChars CHARACTERS.")
    return 0


# The lists the Agents page and the New agent form refresh, by their job: oo prints the finished job.
REFRESHES = {"inventory": "agents.list", "capabilities": "agents.capabilities", "capacity": "hosts.capacity-catalog"}


def refresh(args, credential) -> int:
    """Refresh one of the lists the Agents page and the New agent form read, and print the finished job."""
    return jobs.finish(args, credential, jobs.submit(credential, REFRESHES[args.resource_command], {}))


def remove(args, credential) -> int:
    """Remove an agent with the agents.remove job, as Delete agent on its page does, and say what happened."""
    return follow_job(args, credential, "agents.remove", {"botId": args.agent}, lambda agent, outcome: {
        "removing": f"{agent}'s removal is recorded; run oo agents remove {agent} again to finish it.",
        "discarded": f"{agent}'s unfinished create is discarded."}.get(outcome.get("status"), f"{agent} is removed."))


def register_runtime(args, credential) -> int:
    """Register an agent's runtime again with the agents.register-runtime job, as its Runtime section does."""
    return follow_job(args, credential, "agents.register-runtime", {"botId": args.agent},
                      lambda agent, outcome: f"{agent}'s runtime is registered again.")


def rotate_model_key(args, credential) -> int:
    """Rotate one managed agent's runtime model key, without handling its value."""
    return follow_job(args, credential, "agents.model-key-rotate", {"botId": args.agent}, lambda agent, outcome: {
        "runtime_pending": f"{agent}'s old model key still works. Retry rotation after its current turns finish.",
        "host_gone": f"{agent}'s host is gone. Runtime delivery is incomplete and its old model key was kept.",
    }.get(outcome.get("status"), f"{agent}'s model key is rotated and its runtime is reconciled."))


def zram_swap(args, credential) -> int:
    """Give one agent's VM zram swap alone (agents.zram-swap), and say what its swap is now."""
    def said(agent, outcome) -> str:
        swaps = ", ".join(f"{swap.get('name')} at priority {swap.get('priority')}" for swap in outcome.get("swaps") or []
                          if isinstance(swap, dict))
        now = f" Its swap: {swaps or 'none'}; swappiness {outcome.get('swappiness')}."
        if outcome.get("zram") is True:
            return f"{agent}'s VM has zram swap.{now}"
        return f"{agent}'s VM has no zram swap: {outcome.get('reason') or 'see the job'}.{now}"
    return follow_job(args, credential, "agents.zram-swap", {"botId": args.agent}, said)


def convert(args, credential) -> int:
    """Plan converting an adopted agent into a managed one, or with --apply convert it (agents.adopt-managed)."""
    params = {"botId": args.agent, **({"apply": True, "confirmAgentId": args.agent} if args.apply else {}),
              **({"confirmGatewayRebind": True} if args.confirm_gateway_rebind else {}),
              **({"renameFrom": args.rename_from} if args.rename_from else {})}
    # The plan is data: its blockers, what changes on the VM and what the conversion would not keep.
    return follow_job(args, credential, "agents.adopt-managed", params, lambda agent, outcome: (
        f"{agent} is converted into a managed agent on its own VM." if args.apply else json.dumps(outcome)))


def runtime(args, credential) -> int:
    """Plan switching an agent's runtime, or with --apply switch it (agents.runtime-switch)."""
    params = {"botId": args.agent, "runtime": args.runtime, **({"model": args.model} if args.model else {}),
              **({"apply": True, "confirmAgentId": args.agent} if args.apply else {})}
    # The plan is data: what stays, what carries over, what pauses and is lost, and its blockers.
    return follow_job(args, credential, "agents.runtime-switch", params, lambda agent, outcome: (
        f"{agent} runs on {RUNTIME_NAMES[args.runtime]} now; its earlier runtime's files stay on its VM for the way back."
        if args.apply else json.dumps(outcome)))


def side_bots(args, credential) -> int:
    params = {"botId": args.agent, "suffix": args.suffix}
    if args.side_bot_command == "add":
        params["model"] = args.model

    def outcome(_agent, result) -> str:
        warning = result.get("memory_warning")
        if isinstance(warning, dict) and isinstance(warning.get("estimated_per_side_bot_gib"), (int, float)):
            estimate = warning["estimated_per_side_bot_gib"]
            available = warning.get("available_gib")
            reading = (f"Low memory. This VM has {available:g} GiB available." if isinstance(available, (int, float))
                       else "Available memory could not be checked.")
            print(f"Warning: {reading} Each active Hermes side bot may need about {estimate:g} GiB.", file=sys.stderr)
        return json.dumps(result)

    return follow_job(args, credential, f"agents.side-bot-{args.side_bot_command}", params, outcome)


RUNTIME_NAMES = {"openclaw": "OpenClaw", "hermes": "Hermes", "codex": "Codex", "claude-code": "Claude Agent",
                 "gemini-cli": "Gemini CLI", "opencode": "OpenCode", "pi": "Pi", "devin": "Devin",
                 "github-copilot-cli": "GitHub Copilot CLI", "kimi-code": "Kimi Code", "qwen-code": "Qwen Code",
                 "goose": "Goose", "kilo": "Kilo", "mistral-vibe": "Mistral Vibe", "grok-build": "Grok Build", "antigravity": "Antigravity"}


def settings(args, credential) -> int:
    """Who can use the agent, its messenger allowlist sync, and the removed agents: the API's JSON."""
    if args.resource_command == "people":
        method, path = "GET", agent_path(args.agent, "/people")
    elif args.resource_command == "sync":
        method, path = "POST" if args.retry else "GET", agent_path(args.agent, "/messenger-sync")
    else:
        method, path = "GET", "/api/v1/removed-agents"
    return transport.run_request(transport.Request(method=method, path=path, json_value={} if method == "POST" else None,
                                                   base_url=credential.origin, token=credential.token))


# How the agent's last ask for a person ended, as its own read of its browser says.
ASK_ENDED = {"done": "{by} pressed Done", "withdrawn": "you withdrew it", "expired": "nobody helped within 30 minutes",
             "idle": "its helper gave no input for 10 minutes", "left": "its helper left the screen",
             "access": "its helper's access ended",
             "restart": "the Sunport's API restarted"}
# The agent's live view, which its chat's Browser panel shows.
LIVE_VIEW = {"ready": "is live on its Screen page and in its chat's Browser panel", "installing": "is being set up",
             "not_set_up": "has no live view yet", "failed": "has no live view: setting it up failed"}
# Where the agent's browser is, as its screen plugin says it (?browser=1), in the panel's words.
BROWSER_PLACE = {"screen": "It's open, on its screen.",
                 "offscreen": "It's open off its screen, and moves there as soon as {agent} pauses.",
                 "none": "It isn't open: it opens the next time {agent} browses, and then stays open."}


def dashboard_link(credential, address):
    """A dashboard address the Sunport answers, absolute: a path is on this Sunport, as browsers._linked takes it."""
    return credential.origin + address if isinstance(address, str) and address.startswith("/") else address


def browser_state(agent: str, state: dict) -> list[str]:
    """The agent's own browser as its read answers, in a few lines.

    To a person: its live view, whether it's open, its Screen page, what they may do and the agent's ask for a person. To
    the agent itself: its ask, and how its last one ended.
    """
    request = state.get("request") if isinstance(state.get("request"), dict) else None
    helper = request.get("helper") if request and isinstance(request.get("helper"), dict) else None
    access = state.get("access")
    if not isinstance(access, dict):
        if request:
            lines = [f"You asked for a person since {request.get('since')}: {printable(request.get('reason'))}",
                     f"{printable(helper.get('name'))} helps since {helper.get('since')}." if helper else "Nobody helps yet.",
                     "Your browser waits (browser_person_driving) until the person who helps presses Done."]
        else:
            lines = ["You aren't asking for a person."]
            ended = state.get("ended") if isinstance(state.get("ended"), dict) else None
            if ended:
                outcome = str(ended.get("outcome"))
                how = (ASK_ENDED[outcome].format(by=printable(ended.get("by") or "someone")) if outcome in ASK_ENDED
                       else printable(outcome))
                lines.append(f"Your last ask ended at {ended.get('at')}: {how}.")
        if isinstance(state.get("checkHelp"), bool):
            lines.append("People may be asked to pass websites' checks for you (needs-person --check)." if state["checkHelp"]
                         else "People aren't asked to pass websites' checks for you: take another way there.")
        if isinstance(state.get("browserMemory"), dict):
            lines.extend(memory_state(agent, state["browserMemory"], itself=True))
        return lines
    screen = state.get("screen") if isinstance(state.get("screen"), dict) else {}
    failure = screen.get("failure") if isinstance(screen.get("failure"), dict) else {}
    status = screen.get("status")
    browser_only = state.get("browserOnly") is True
    description = LIVE_VIEW.get(str(status), "has no live view")
    if browser_only and status == "ready":
        description = f"is ready for {agent} to use on the server"
    lines = [f"{agent}'s browser {description}"
             + (f" ({printable(failure['code'])})" if failure.get("code") else "") + "."]
    place = state.get("browser")
    if place == "none" and state.get("browserClosedReason") == "out_of_memory":
        lines.append(f"It closed because the VM ran out of memory. It opens the next time {agent} browses and enough memory is available.")
    elif isinstance(place, str) and place in BROWSER_PLACE:
        lines.append(BROWSER_PLACE[place].format(agent=agent))
    if isinstance(state.get("link"), str):
        lines.append(f"Its Screen page: {printable(state['link'])}")
    acts = access.get("act") is True
    if status == "failed" and acts:
        lines.append(f"oo agents browser open {agent} retries setup.")
    elif status == "installing" or browser_only:
        return lines
    elif acts:
        lines.append(f"You may act in it: click and type in it while {agent} works. "
                     + (f"oo agents browser open {agent} starts it." if access.get("open") is True
                        else f"Starting it from here comes with {agent}'s next update."))
    else:
        lines.append("You may watch it; its owner and the administrators act in it.")
    if request:
        lines.append(f"{agent} needs a person since {request.get('since')}: {printable(request.get('reason'))}"
                     + (f" ({printable(request['url'])})" if request.get("url") else ""))
        asked = request.get("for") if isinstance(request.get("for"), dict) else None
        if asked:
            lines.append("It asked you, who come first." if asked.get("mine") is True
                         else f"It asked {printable(asked.get('name'))}, who comes first.")
        if helper and helper.get("mine") is True:
            lines.append(f"You help since {helper.get('since')}: press Done in the panel, or oo agents browser done {agent}; "
                         f"oo agents browser release {agent} lets go and keeps the ask open.")
        elif helper:
            lines.append(f"{printable(helper.get('name'))} helps since {helper.get('since')}; everyone else watches."
                         + (f" oo agents browser release {agent} lets them go, keeping the ask open." if request.get("release") is True
                            else ""))
        else:
            lines.append("Nobody helps yet: press Help on its Screen page or in its chat's Browser panel." if acts
                         else "Nobody helps yet.")
    else:
        lines.append(f"{agent} isn't asking for a person.")
    if isinstance(state.get("proxy"), dict):
        lines.extend(proxy_state(agent, state["proxy"], access.get("proxy") is True))
    if isinstance(state.get("checkHelp"), dict):
        lines.append(check_help_state(agent, state["checkHelp"]))
    if isinstance(state.get("browserMemory"), dict):
        lines.extend(memory_state(agent, state["browserMemory"], change=access.get("desktop") is True))
    return lines


def check_help_state(agent: str, choice: dict) -> str:
    """Whether the agent asks people to pass websites' checks, and whether that is its own choice or its Sunport's."""
    source = ("as this Sunport does" if choice.get("own") is None
              else f"set for it; this Sunport's agents {'do' if choice.get('sunport') is True else 'do not'}")
    return (f"{agent} {'asks' if choice.get('enabled') is True else 'does not ask'} people to pass websites' checks "
            f"(CAPTCHAs): {source}.")


MEMORY_LIMIT_SOURCE = {"set": "set for it", "env": "set on its VM", "auto": "the default, 65% of its VM's memory"}


def memory_state(agent: str, memory: dict, itself: bool = False, change: bool = True) -> list[str]:
    """The browser's memory limit and its restarts for memory, as its screen plugin says, in a few lines.

    To the agent itself, about "your browser", ending with how it raises the limit; to someone who may change it
    (`change`), with how."""
    source = MEMORY_LIMIT_SOURCE.get(str(memory.get("source")), "the default").replace("its VM", "your VM" if itself else "its VM")
    now = f"; it uses {printable(memory['browserMb'])} MB now" if memory.get("browserMb") is not None else ""
    lines = [f"{'Your' if itself else agent + chr(39) + 's'} browser restarts, closing its tabs, once it uses "
             f"{printable(memory.get('limitMb'))} MB ({source}){now}."]
    last = memory.get("lastRestart") if isinstance(memory.get("lastRestart"), dict) else None
    restarts = memory.get("restarts") if isinstance(memory.get("restarts"), int) else 0
    lines.append(f"It restarted for memory {restarts} time{'' if restarts == 1 else 's'} in the last 24 hours"
                 + (f", last at {printable(last.get('at'))} ({printable(last.get('reason'))}"
                    + (f", {printable(last['browserMb'])} MB" if last.get("browserMb") is not None else "") + ")" if last else "")
                 + ".")
    if memory.get("held") is True:
        lines.append("It doesn't restart for memory now: a person uses it, or it waits for one.")
    bounds = (f" (between {printable(memory['minMb'])} and {printable(memory['maxMb'])} MB)"
              if memory.get("minMb") is not None and memory.get("maxMb") is not None else "")
    if itself:
        lines.append(f"Raise it if it restarts while you work: oo agents browser memory {agent} MB{bounds}, or default.")
    elif change:
        lines.append(f"Change it: oo agents browser memory {agent} MB{bounds}, or oo agents browser memory {agent} default.")
    return lines


def proxy_state(agent: str, state: dict, change: bool = False) -> list[str]:
    """The agent's exit proxy as the Sunport answers it, in a line or two: where its browser goes out, and changing it."""
    proxy = state.get("proxy") if isinstance(state.get("proxy"), dict) else None
    failure = state.get("failure") if isinstance(state.get("failure"), dict) else {}
    through = None
    if proxy:
        names = [printable(name) for name in (proxy.get("login") if isinstance(proxy.get("login"), list) else []) if name]
        direct = [printable(name) for name in (proxy.get("bypass") if isinstance(proxy.get("bypass"), list) else []) if name]
        through = (printable(proxy.get("server")) + (f", signing in with its secrets {' and '.join(names)}" if names else "")
                   + (f", reaching {', '.join(direct)} directly" if direct else ""))
    status = state.get("status")
    if status == "applying":
        lines = [f"{agent}'s exit proxy is being set to {through}." if through else f"{agent}'s exit proxy is being taken away."]
    elif status == "failed":
        why = printable(failure["message"]).rstrip(".") if failure.get("message") else None
        # A failed removal is tried again with --off, a failed setting by setting it again.
        lines = [(f"Setting {agent}'s exit proxy failed" if through else f"Taking {agent}'s exit proxy away failed")
                 + (f" ({printable(failure['code'])})" if failure.get("code") else "") + (f": {why}." if why else ".")
                 + " Its browser goes out as it did before; " + ("set it again" if through else "take it away again")
                 + " to try again."]
    elif through:
        lines = [f"{agent}'s browser goes out through the exit proxy {through}."]
    else:
        lines = [f"{agent}'s browser goes out from its VM's own address: it has no exit proxy."]
    if status == "applying" or (status == "on" and state.get("changed")):
        lines.append("Its browser starts again on it once it's idle for a moment; its logins stay, its open tabs close.")
    if change:
        lines.append(f"You may change it: oo agents browser proxy {agent} --server URL [--username-secret NAME "
                     "--password-secret NAME] [--bypass SITES], or --off.")
    return lines


RUN_STATES = {"preparing": "reading its prompt file", "ready": "ready", "done": "done", "stopped": "stopped",
              "failed": "failed"}


def run_state(agent: str, run: dict) -> list[str]:
    """A browser run as people read it: where it stands, its schedule, how far it got and what stopped it."""
    run_id = printable(run.get("id"))
    reason = f" ({printable(run['reason'])})" if run.get("reason") else ""
    stopped = run.get("state") == "stopped"
    by = f" by {printable(run['stoppedBy'])} at {printable(run.get('stoppedAt'))}" if stopped and run.get("stoppedBy") else ""
    lines = [f"{run_id}: {RUN_STATES.get(run.get('state'), printable(run.get('state')))}{by}{reason}. Prompts: "
             f"{printable(run.get('prompts'))}, {printable(run.get('batch'))} a batch."]
    schedule = run.get("schedule") if isinstance(run.get("schedule"), dict) else None
    if schedule:
        lines.append(f"{printable(schedule.get('timesPerDay'))} batches a day until {printable(schedule.get('endsAt'))}"
                     + (f"; the next at {printable(schedule['nextDueAt'])}." if schedule.get("nextDueAt") else "."))
    elif run.get("state") in {"preparing", "ready"}:
        lines.append(f"A batch only when you ask: oo agents browser runs batch {agent} {run_id}")
    progress = run.get("progress") if isinstance(run.get("progress"), dict) else {}
    if progress.get("prompts") is not None:
        shown = {key: printable(progress.get(key)) for key in ("prompts", "attempted", "completed", "failed", "left", "retryable")}
        again = f", {shown['retryable']} to ask once more" if progress.get("retryable") else ""
        lines.append(f"Asked {shown['attempted']} of {shown['prompts']}: {shown['completed']} answered, "
                     f"{shown['failed']} failed, {shown['left']} left{again}.")
        if stopped:
            lines.append("These are the last counts the Sunport recorded, and it asks no more batches: "
                         f"oo agents browser runs report {agent} {run_id} counts every attempt in the run's records, "
                         "such as those the agent's own scripts ask.")
    blocked = progress.get("blocked") if isinstance(progress.get("blocked"), dict) else {}
    if blocked:
        lines.append("Stopped for the run by a wall nothing gets past: " + ", ".join(
            f"{printable(site)} ({printable(info.get('class') if isinstance(info, dict) else info)})" for site, info in blocked.items()))
    asking = run.get("asking") if isinstance(run.get("asking"), dict) else None
    if asking:
        lines.append(f"Asking now: {printable(asking.get('mode'))} (job {printable(asking.get('job'))}).")
    lines.append(f"Its answers and their evidence: browser-runs/{run_id}/ in {agent}'s workspace.")
    return lines


def browser_runs(args, credential, agent: str) -> tuple[dict, list[str]]:
    """An agent's browser runs: a frozen list of prompts in its workspace, asked in its browser a batch at a time."""
    command, base = args.runs_command, agent_path(agent, "/browser/runs")
    if command == "create":
        if (args.times_per_day is None) != (args.days is None):
            raise CliError("invalid_arguments", "--times-per-day and --days come together: how often a day, for how many days.")
        body = {"prompts": args.prompts, "batch": args.batch,
                **({"timesPerDay": args.times_per_day, "days": args.days} if args.times_per_day is not None else {})}
        result = browsers._call(credential, "POST", base, body)
        return result, run_state(agent, result.get("run") or {})
    if command == "list":
        result = browsers._call(credential, "GET", base)
        runs = [run for run in result.get("runs") or [] if isinstance(run, dict)]
        return result, [run_state(agent, run)[0] for run in runs] or [f"{agent} has no browser runs."]
    if not RUN_ID.match(args.run):
        raise CliError("invalid_arguments", "A browser run's ID looks like brn-1a2b3c4d5e6f7a8b; oo agents browser runs list shows them.")
    path = f"{base}/{args.run}"
    if command == "report":
        return run_report(args, browsers._call(credential, "GET", path).get("run") or {})
    result = browsers._call(credential, *{"show": ("GET", path), "batch": ("POST", f"{path}/batch"),
                                          "stop": ("DELETE", path)}[command])
    return result, run_state(agent, result.get("run") or {})


RUN_ID = re.compile(r"^brn-[a-z0-9]{8,40}$")


def run_report(args, run: dict) -> tuple[dict, list[str]]:
    """The run's report from its folder, checked against the pin the Sunport holds (browser_report)."""
    folder = Path(args.dir) if args.dir else Path("browser-runs") / args.run
    if folder.is_symlink():
        raise CliError("invalid_arguments", f"{folder} is a link, not the run's folder: name the folder itself with --dir.")
    if not (folder / "attempts.jsonl").is_file() and not (folder / "run.json").is_file():
        raise CliError("invalid_arguments", f"{folder} holds no browser run: run this in the agent's workspace, or name a "
                       "copy of browser-runs/<run>/ with --dir.")
    prompts = Path(args.prompts) if args.prompts else folder.parent.parent / str(run.get("prompts") or "")
    try:
        rows, summary = browser_report.collect(folder, prompts, run)
        files = browser_report.write(Path(args.out) if args.out else folder / "report", rows, summary)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise CliError("browser_run_report_unreadable", f"The run's files or its prompt file can't be read as a run's: "
                       f"{type(error).__name__}. Name the prompt file with --prompts if it isn't {prompts}.") from error
    failed = [key for key, passed in summary["checks"].items() if not passed]
    said = [f"{printable(summary['run'])}: asked {summary['asked']} of {summary['planned']}, {summary['answered']} answered, "
            f"in {summary['batches']} batches.",
            "Checks: all passed." if not failed else "Checks FAILED: " + ", ".join(failed) + ". Don't use its answers until "
            "you know why: report.md says which.",
            f"Wrote {files['answers']}, {files['markdown']} and {files['html']} (open it in a browser and print it to save a PDF)."]
    counts = {key: summary[key] for key in ("planned", "asked", "answered", "batches")}
    return {"run": run, "checks": summary["checks"], "checks_ok": not failed, **counts, "files": files}, said


def browser(args, credential) -> int:
    """An agent's own browser: its state, its ask for a person and Done, and opening it."""
    agent, command = args.agent, args.browser_command
    if not browsers.AGENT_ID.match(agent):
        raise CliError("invalid_arguments", "An agent's ID looks like sales-assistant; oo agents list shows them.")
    if command == "engine":
        params = {"botId": agent, "engine": args.engine}
        if args.no_wait:
            return jobs.finish(args, credential, jobs.submit(credential, "agents.config", params, action="browser-engine"))
        return follow_job(args, credential, "agents.config", params,
                          lambda name, result: browser_engine_text(name, result["engine"]), action="browser-engine")
    if command == "runs":
        result, said = browser_runs(args, credential, agent)
    elif command == "needs-person":
        reason = args.reason.strip()
        if not reason or len(reason) > 500:
            raise CliError("invalid_arguments", "Give a reason of at most 500 characters.")
        result = browsers._call(credential, "POST", agent_path(agent, "/browser/needs-person"),
                                {"reason": reason, **({"url": args.page} if args.page else {}),
                                 **({"check": True} if args.check else {})})
        # The panel in the agent's chat, where the person helps.
        result["link"] = dashboard_link(credential, result.get("link"))
        request = result.get("request") if isinstance(result.get("request"), dict) else {}
        helper = request.get("helper") if isinstance(request.get("helper"), dict) else None
        said = [(f"You asked already, since {request.get('since')}: " if result.get("already") is True
                 else "You asked for a person: ") + printable(request.get("reason", reason)),
                *([f"{printable(helper.get('name'))} helps since {helper.get('since')}."] if helper else []),
                f"Link: {printable(result.get('link'))}", *([printable(result["next"])] if result.get("next") else [])]
    elif command == "done":
        result = browsers._call(credential, "DELETE", agent_path(agent, "/browser/needs-person"))
        said = [f"{agent}'s ask for a person has ended, and its browser goes on." if result.get("ended") is True
                else f"{agent} isn't asking for a person."]
    elif command == "release":
        result = browsers._call(credential, "DELETE", agent_path(agent, "/browser/needs-person/helper"))
        said = [f"The person helping {agent} let go. Its ask stays open for someone else to press Help; done ends it."
                if result.get("released") is True
                else f"Nobody helps {agent} now." if isinstance(result.get("request"), dict)
                else f"{agent} isn't asking for a person."]
    elif command == "proxy":
        if (args.username_secret or args.password_secret) and not args.server:
            raise CliError("invalid_arguments", "--username-secret and --password-secret name the login of the proxy --server sets.")
        if args.bypass and not args.server:
            raise CliError("invalid_arguments", "--bypass names the sites that skip the proxy --server sets.")
        if args.password_secret and not args.username_secret:
            raise CliError("invalid_arguments", "--password-secret comes with --username-secret: a login is a user name and its password.")
        if args.off or args.server:
            # The login by its secrets' names, the user name's first, never their values.
            login = [name for name in (args.username_secret, args.password_secret) if name]
            bypass = [name.strip() for name in (args.bypass or "").split(",") if name.strip()]
            body = {"server": None} if args.off else {"server": args.server, **({"login": login} if login else {}),
                                                      **({"bypass": bypass} if bypass else {})}
            result = browsers._call(credential, "PUT", agent_path(agent, "/browser/proxy"), body)
            said = proxy_state(agent, result.get("proxy") if isinstance(result.get("proxy"), dict) else {})
            if result.get("changed") is False:
                said.insert(0, f"{agent}'s exit proxy is already so, or on its way there.")
        else:
            result = browsers._call(credential, "GET", agent_path(agent, "/browser"))
            access = result.get("access") if isinstance(result.get("access"), dict) else {}
            # A Sunport from before the exit proxy doesn't say.
            said = (proxy_state(agent, result["proxy"], access.get("proxy") is True) if isinstance(result.get("proxy"), dict)
                    else [f"This Sunport doesn't say where {agent}'s browser goes out: it has no exit proxy setting yet."])
    elif command == "check-help":
        if args.choice is None:
            result = browsers._call(credential, "GET", agent_path(agent, "/browser"))
        else:
            result = browsers._call(credential, "PUT", agent_path(agent, "/browser/check-help"),
                                    {"enabled": {"on": True, "off": False, "default": None}[args.choice]})
        said = ([check_help_state(agent, result["checkHelp"])] if isinstance(result.get("checkHelp"), dict)
                else browser_state(agent, result) if isinstance(result.get("checkHelp"), bool)
                else [f"This Sunport doesn't say whether {agent} asks people to pass websites' checks: it has no such setting yet."])
    elif command == "memory":
        if args.limit is None:
            result = browsers._call(credential, "GET", agent_path(agent, "/browser?browser=1"))
            # People read who may act; the agent itself reads its own browser, without access.
            access = result.get("access") if isinstance(result.get("access"), dict) else None
            said = (memory_state(agent, result["browserMemory"], itself=access is None, change=bool(access and access.get("desktop") is True))
                    if isinstance(result.get("browserMemory"), dict)
                    else [f"{agent}'s browser doesn't say its memory limit: its live view isn't ready, or it needs its next update."])
        else:
            value = args.limit.strip().lower()
            if value != "default" and not (value.isascii() and value.isdigit() and int(value) > 0):
                raise CliError("invalid_arguments", "Give the limit in MB, such as 4800, or default.")
            result = browsers._call(credential, "PUT", agent_path(agent, "/browser/memory"),
                                    {"limitMb": None if value == "default" else int(value)})
            said = memory_state(agent, result.get("memory") if isinstance(result.get("memory"), dict) else {})
    elif command == "open":
        # Starting it may take a cold start, as a shared browser's action may. The link is the agent's Screen page in the
        # dashboard, its browser without the chat.
        result = browsers._call(credential, "POST", agent_path(agent, "/browser/open"), {"url": args.page} if args.page else {},
                                seconds=browsers.ACTION_SECONDS)
        result["link"] = dashboard_link(credential, result.get("url"))
        if result.get("starting") is True:
            said = [f"{agent}'s browser is being set up. Check its Screen page: {printable(result.get('link'))}"]
        else:
            said = [f"{agent}'s browser is open" + (f" at {printable(args.page)}" if args.page else "")
                    + f", on its Screen page: {printable(result.get('link'))}"]
    else:
        # With where the browser is: running, not open, or open off its screen.
        result = browsers._call(credential, "GET", agent_path(agent, "/browser?browser=1"))
        if "link" in result:
            result["link"] = dashboard_link(credential, result["link"])
        engine = result.get("engine")
        if engine == "lightpanda" and result.get("interactive") is not True:
            said = [f"{agent} uses Lightpanda. Switch to Camoufox for live view or human handoff."]
        else:
            said = browser_state(agent, result)
            if engine:
                said.insert(0, browser_engine_text(agent, engine))
    print(dumps(result) if args.json_output else "\n".join(said))
    return 1 if result.get("checks_ok") is False else 0


def browser_engine_text(agent, engine):
    label = "Lightpanda" if engine == "lightpanda" else "Camoufox"
    return f"{agent}'s default browser engine is {label}."


# How long turning the desktop on, off or starting it again may take to answer: the Sunport only queues the install.
DESKTOP_SECONDS = 60


def desktop_state(agent: str, result: dict) -> list[str]:
    """The agent's desktop as its read answers, in a few lines: how it is, what you may do with it, and where it shows."""
    desktop = result.get("desktop") if isinstance(result.get("desktop"), dict) else {}
    access = result.get("access") if isinstance(result.get("access"), dict) else {}
    status, failure = desktop.get("status"), desktop.get("failure") if isinstance(desktop.get("failure"), dict) else {}
    if status == "on":
        # Whether it runs is left out of the agent's own read, and null when the VM can't say: then only that it's on.
        running = desktop.get("running")
        lines = [f"{agent}'s desktop is on and running." if running is True
                 else f"{agent}'s desktop is on, but it isn't running: oo agents desktop open {agent} starts it again."
                 if running is False else f"{agent}'s desktop is on."]
    elif status == "starting":
        lines = [f"{agent}'s desktop is being set up. It takes a few minutes the first time, and {agent} restarts once."]
    elif status == "stopping":
        lines = [f"{agent}'s desktop is being turned off."]
    elif status == "failed":
        why = failure.get("message") or failure.get("code")
        lines = [f"Turning {agent}'s desktop {'on' if desktop.get('on') is True else 'off'} failed"
                 + (f": {printable(str(why).rstrip('.'))}." if why else ".") + " Run the same command again to try again."]
    else:
        lines = [f"{agent}'s desktop is off."]
    lines.append(f"You may turn it on or off: oo agents desktop on|off {agent}." if access.get("change") is True
                 else "Its owner (with settings access) or an administrator turns it on or off.")
    if status not in ("off", "stopping") and isinstance(result.get("link"), str):
        lines.append(f"It shows on {agent}'s Screen page: {printable(result['link'])}")
    return lines


def desktop(args, credential) -> int:
    """An agent's desktop beside its browser: its state, turning it on or off, and where it shows (starting it again)."""
    agent, command = args.agent, args.desktop_command
    if not browsers.AGENT_ID.match(agent):
        raise CliError("invalid_arguments", "An agent's ID looks like sales-assistant; oo agents list shows them.")
    if command in ("on", "off"):
        result = browsers._call(credential, "PUT", agent_path(agent, "/desktop"), {"on": command == "on"},
                                seconds=DESKTOP_SECONDS)
        result["link"] = dashboard_link(credential, result.get("link"))
        said = desktop_state(agent, {**result, "access": {"change": True}})
        if result.get("changed") is False:
            said.insert(0, f"{agent}'s desktop is already {command}, or on its way there.")
    elif command == "open":
        result = browsers._call(credential, "POST", agent_path(agent, "/desktop/open"), {}, seconds=DESKTOP_SECONDS)
        result["link"] = dashboard_link(credential, result.get("url"))
        said = [(f"{agent}'s desktop is starting" if result.get("starting") is True else f"{agent}'s desktop is running")
                + f"; it shows on its Screen page: {printable(result.get('link'))}"]
    else:
        result = browsers._call(credential, "GET", agent_path(agent, "/desktop"), seconds=DESKTOP_SECONDS)
        result["link"] = dashboard_link(credential, result.get("link"))
        said = desktop_state(agent, result)
    print(dumps(result) if args.json_output else "\n".join(said))
    return 0


SCHEDULE_REQUESTS = "/api/v1/agents/me/schedule-requests"


def work(args, credential) -> int:
    """Your own work: start it, tell how far it got, or name or end one of yours (your day in a chat app's chat too).
    A work started in a web chat turn is for that chat: oo sends the turn's receipt (transport.TURN_RECEIPT_ENV)."""
    if args.work_command == "start":
        method, path = "POST", "/api/v1/agents/me/work"
        body = {"title": args.title, **({"progress": args.progress} if args.progress else {}),
                **({"thread_id": args.thread} if args.thread else {})}
    else:
        if args.title is None and args.progress is None and args.blocked is None and not args.status:
            raise CliError("invalid_arguments", "Give --title, --progress, --blocked, --unblocked or --status.")
        method, path = "PATCH", f"/api/v1/agents/me/work/{quote(args.work, safe='')}"
        body = {**({"title": args.title or None} if args.title is not None else {}),
                **({"progress": args.progress or None} if args.progress is not None else {}),
                **({"blocked": args.blocked} if args.blocked is not None else {}),
                **({"status": args.status} if args.status else {})}
    return transport.run_request(transport.Request(method=method, path=path, json_value=body, base_url=credential.origin,
                                                   token=credential.token))


def progress(args, credential) -> int:
    """What you are doing in the conversation you work in: under its name, and on its run in the activity."""
    body = {"text": args.text, "state": args.state, **({"message_id": args.message} if args.message else {})}
    return transport.run_request(transport.Request(method="PUT", path="/api/v1/agents/me/progress", json_value=body,
                                                   base_url=credential.origin, token=credential.token))


def notify_owner(args, credential) -> int:
    """As an agent, tell your owner something on their chat app, through Clem."""
    return transport.run_request(transport.Request(method="POST", path="/api/v1/agents/me/owner-notices",
                                                   json_value={"text": args.text}, base_url=credential.origin,
                                                   token=credential.token))


def reminder_request_tools(_value: str) -> None:
    raise CliError("invalid_arguments", "Connected agents can request reminders only, not scheduled web tools. "
                   "Omit --tools to request a reminder.")


def schedules(args, credential) -> int:
    """An agent's schedules: list them, add a reminder, or cancel it. An agent connected
    from elsewhere asks its owner for one instead (request), and reads (requests) and withdraws its own (withdraw)."""
    command = args.schedules_command
    if command in ("request", "requests", "withdraw"):
        path, body, method = SCHEDULE_REQUESTS, None, "GET"
        if command == "request":
            method = "POST"
            body = {"agent": args.agent, "message": args.message, **({"at": args.at} if args.at else {"cron": args.cron}),
                    **({"tz": args.tz} if args.tz else {}), **({"thread_id": args.thread} if args.thread else {})}
        elif command == "withdraw":
            method, path = "DELETE", f"{SCHEDULE_REQUESTS}/{quote(args.request, safe='')}"
        queries = (f"cursor={args.cursor}",) if command == "requests" and args.cursor else ()
        return transport.run_request(transport.Request(method=method, path=path, json_value=body, queries=queries,
                                                       base_url=credential.origin, token=credential.token))
    path, body, method = agent_path(args.agent, "/schedules"), None, "GET"
    if command in ("propose", "continuations", "decide"):
        path += "/continuation-proposals"
        if command == "propose":
            method = "POST"
            body = {"message": args.message, "expires_at": args.expires_at,
                    **({"at": args.at} if args.at else {"after_update": True})}
        elif command == "decide":
            method, path = "POST", f"{path}/{quote(args.proposal, safe='')}/decision"
            body = {"decision": args.decision}
    elif command == "add":
        method = "POST"
        body = {"message": args.message, **({"at": args.at} if args.at else {"cron": args.cron}),
                **({"tz": args.tz} if args.tz else {}), **({"tools": args.tools} if args.tools else {})}
        if args.channel or args.to or args.thread:
            if not args.channel:
                raise CliError("invalid_arguments", "Give --channel when naming a conversation.")
            if args.thread and not args.to:
                raise CliError("invalid_arguments", "Give --to when naming a thread.")
            body["conversation"] = {"channel": args.channel, **({"to": args.to} if args.to else {}),
                                    **({"thread_id": args.thread} if args.thread else {})}
    elif command == "cancel":
        method, path = "DELETE", agent_path(args.agent, f"/schedules/{quote(args.job, safe='')}")
    elif command == "owner-access":
        method, path = "POST", agent_path(args.agent, "/schedules/owner-access")
    return transport.run_request(transport.Request(method=method, path=path, json_value=body,
                                                   base_url=credential.origin, token=credential.token))


# A page of the memory log: the API keeps up to 8 MiB of the VM's answer (VM_MEMORY_BYTES), then adds warnings.
MEMORY_BYTES = 16 * 1024 * 1024
MEMORY_WARNINGS = {"secret": "may add a secret", "hidden_text": "adds hidden text"}


def visible(text: str) -> str:
    """Text an agent wrote, each control, format and invisible character escaped (\\u200b): none drives the terminal or
    hides text from whoever reads it."""
    return "".join(character.encode("unicode_escape").decode() if hidden(character) else character
                   for character in text)


def memory_lines(agent: str, result: dict) -> list[str]:
    """The memory log, a version at a time: its time, then each change with its warnings and its diff, indented."""
    lines = []
    for version in result["versions"]:
        lines.append(f"{version['version']} ({version['at']})"
                     + (f", restored from {version['restoredFrom']}" if version.get("restoredFrom") else ""))
        if version.get("first"):
            lines.append(f"  The oldest version kept, with {version['files']} files.")
        for change in version["changes"]:
            warnings = ", ".join(MEMORY_WARNINGS.get(warning, warning) for warning in change["warnings"])
            lines.append(f"  {change['kind']} {visible(change['path'])}" + (f": {warnings}" if warnings else ""))
            if change.get("diff"):
                # At line feeds only: splitlines would drop a carriage return or a line separator unseen.
                lines += [f"    {visible(line)}" for line in change["diff"].removesuffix("\n").split("\n")]
            if change.get("binary"):
                lines.append("    (binary: no diff)")
            if change.get("truncated"):
                lines.append("    (the diff is cut short)")
        if version["skipped"]:
            lines.append(f"  Skipped, over 1 MiB: {', '.join(visible(path) for path in version['skipped'])}")
    if not result["versions"]:
        lines.append(f"{agent}'s memory log has no versions yet.")
    if result.get("more"):
        lines.append(f"Older versions: oo agents memory list {agent} --before {result['versions'][-1]['version']}")
    return lines


def memory(args, credential) -> int:
    """An agent's memory log: its versions, newest first, with each change's diff and warnings; or one file put back as
    it was in a version, after the VM kept what the agent has now."""
    route = f"/api/v1/vm-access/agents/{quote(args.agent, safe='')}/memory"
    restoring = args.memory_command == "restore"
    # The Sunport opens a root session on the agent's VM first, as for oo vm ls.
    if restoring:
        result = auth.request(credential.origin, "POST", f"{route}/restore", token=credential.token,
                              body={"version": args.memory_version, "path": args.path}, held_seconds=60)
    else:
        query = f"?before={quote(args.before, safe='')}" if args.before else ""
        result = auth.request(credential.origin, "GET", route + query, token=credential.token, held_seconds=60,
                              max_response_bytes=MEMORY_BYTES)
    if args.json_output:
        print(json.dumps(result))
    elif not restoring:
        print("\n".join(memory_lines(args.agent, result)))
    elif result.get("version"):
        print(f"{visible(args.path)} is back as it was in {args.memory_version}, kept as version {result['version']}; "
              "the version before it holds what the agent had.")
    else:
        print(f"{visible(args.path)} already is as it was in {args.memory_version}.")
    return 0


SWITCH_TEST_ID = re.compile(r"^swt-[a-z0-9]{8,40}$")
# A test with its prompts and answers: up to 20 prompts of 50,000 characters, each with two answers of up to 32,000.
SWITCH_TEST_BYTES = 16 * 1024 * 1024
SWITCH_TEST_REASONS = {"cap_reached": "it reached its spending cap",
                       "access_ended": "you may no longer chat with this agent",
                       "shadow_failed": "its temporary copy of the agent couldn't be made"}
# The runtimes a test can try: those that can keep a turn to reading.
SWITCH_TEST_RUNTIMES = ("openclaw", "hermes", "claude-code")
# How far the Sunport is with a runtime test's copy of the agent, in the words of the test's page.
COPY_PHASES = {"capacity": "making its VM", "models": "setting up its models", "workspace": "copying the agent's files",
               "runtime": "installing {runtime}", "webchat": "connecting its chat",
               "registration": "checking {runtime} answers"}
COPY_REMOVAL = {"removing": "The test's VM is being removed.", "removed": "The test's VM was removed."}
COPY_CHANGED = "The agent's files changed while they were copied, so the copy may mix older and newer files."


def candidate_of(test: dict) -> tuple[str | None, str]:
    """A test's candidate: its runtime's ID, or None for a model, and its name as people read it."""
    candidate = test.get("candidate") if isinstance(test.get("candidate"), dict) else {}
    if "runtime" not in candidate:
        return None, printable(candidate.get("model"))
    runtime = printable(candidate["runtime"])
    return runtime, RUNTIME_NAMES.get(runtime, runtime)


def switch_test_state(test: dict) -> str:
    """A switch test in a line: where it stands, its candidate model or runtime and how far it got."""
    runtime, name = candidate_of(test)
    reason = test.get("reason")
    why = SWITCH_TEST_REASONS.get(reason, printable(reason))
    early = "" if not reason else f" because {why}" if test.get("state") == "failed" else f", ended early because {why}"
    return (f"{printable(test.get('id'))}: {printable(test.get('state'))}{early}. Candidate "
            f"{'runtime ' if runtime else ''}{name}, {printable(test.get('done'))} of {printable(test.get('prompts'))} "
            f"prompts done, started {printable(test.get('created_at'))}.")


def span(seconds: float) -> str:
    """A wait as people read it: 50 s, 1 min, 4 min 26 s."""
    minutes, rest = divmod(round(seconds), 60)
    if not minutes:
        return f"{rest} s"
    return f"{minutes} min {rest} s" if rest else f"{minutes} min"


def vm_wait(name: str, vm) -> list[str]:
    """When a runtime test's VM answers, in the figures the Sunport gives, and what they leave out."""
    times = vm.get("create_seconds") if isinstance(vm, dict) else None
    median, most = (times.get("median"), times.get("nine_in_ten")) if isinstance(times, dict) else (None, None)
    if not isinstance(median, (int, float)) or not isinstance(most, (int, float)):
        return []
    return [f"The test's VM answers about {span(median)} after the test starts (the median), and 9 in 10 within "
            f"{span(most)}. Installing {name} and copying the agent's files come on top."]


def copy_lines(agent: str, test: dict) -> list[str]:
    """Where a runtime test's temporary copy of the agent stands: being prepared and how far, why it couldn't be made
    and how to try again, whether the agent's files changed while they were copied, and its VM's removal once the test
    has ended."""
    runtime, name = candidate_of(test)
    copy = test.get("shadow") if isinstance(test.get("shadow"), dict) else {}
    if test.get("state") == "preparing":
        phase = COPY_PHASES.get(copy.get("phase"), "waiting to start").format(runtime=name)
        return [f"Preparing the temporary copy of the agent: {phase}. No prompt is asked before it is ready.",
                *vm_wait(name, copy.get("vm"))]
    lines = []
    if test.get("state") == "failed":
        error = copy.get("error") if isinstance(copy.get("error"), dict) else {}
        cap = test.get("max_usd")
        lines += [*([f"The temporary copy of the agent couldn't be made: {visible(str(error['message']))}"]
                    if error.get("message") else []),
                  "No prompt was asked." + (f" To try again: oo agents switch-test start {agent} --runtime "
                                            f"{shlex.quote(runtime)} --like {printable(test.get('id'))} --max-usd {cap:.2f}"
                                            if runtime and isinstance(cap, (int, float)) else "")]
    return (lines + ([COPY_CHANGED] if copy.get("changed_while_copied") is True else [])
            + ([COPY_REMOVAL[copy["state"]]] if copy.get("state") in COPY_REMOVAL else []))


def written(text) -> list[str]:
    """Text a person or an agent wrote, indented under its label. At line feeds only: splitlines would drop a carriage
    return or a line separator unseen."""
    return [f"  {visible(line)}" for line in str(text).removesuffix("\n").split("\n")]


def switch_test_lines(agent: str, test: dict) -> list[str]:
    """A switch test as people read it: where it stands, the agent's model or runtime as the test found it and its
    spend against its cap, for a runtime test its temporary copy of the agent, then each prompt with the answer of the
    agent as it is (current) and its answer on the candidate model or runtime."""
    baseline = test.get("baseline") if isinstance(test.get("baseline"), dict) else {}
    runtime, name = candidate_of(test)
    if runtime:
        was = printable(baseline.get("runtime") or "not known")
        current, changed = f"Current runtime: {RUNTIME_NAMES.get(was, was)}.", "runtime or chat model"
    else:
        current, changed = f"Current model: {printable(baseline.get('model') or 'not known')}.", "chat model"
    # The Sunport can't always read the spend.
    spent, cap = (f"${amount:.2f}" if isinstance(amount, (int, float)) else "an unknown amount"
                  for amount in (test.get("spent_usd"), test.get("max_usd")))
    lines = [switch_test_state(test),
             current + (f" {agent}'s {changed} has changed since the test started." if test.get("baseline_changed") is True else ""),
             f"Spent {spent} of its {cap} cap.", *copy_lines(agent, test)]
    for case in (case for case in test.get("cases") or [] if isinstance(case, dict)):
        picked = case.get("from") if isinstance(case.get("from"), dict) else None
        source = f", from {printable(picked.get('thread_id'))}:{printable(picked.get('message_id'))}" if picked else ""
        # A typed prompt whose chats were deleted has no text any more, nor a picked one whose message was gone before
        # it was asked. One asked whose message is gone since has its text and no `from`: it prints as a typed prompt.
        lines += ["", f"Prompt {printable(case.get('position'))}{source}:"
                  + (" the message it was picked from is gone." if picked and case.get("prompt") is None else ""),
                  *(written(case["prompt"]) if case.get("prompt") is not None else [])]
        for label, key in (("Current", "baseline"), ("Candidate", "candidate")):
            side = case.get(key) if isinstance(case.get(key), dict) else {}
            if side.get("answer") is not None:
                lines += [f"{label}:", *written(side["answer"])]
            else:
                lines.append(f"{label}: {printable(side.get('state'))}."
                             + (" Run the test again." if side.get("state") == "interrupted" else "")
                             + (f" {visible(str(side['reason']))}" if side.get("reason") else ""))
    # How to switch, once there is an answer to go by and while the agent is still as the test found it.
    if test.get("state") in {"done", "cancelled"} and test.get("done") and test.get("baseline_changed") is False:
        # The line ends with its command, to copy as it is.
        lines += ["", f"To switch the agent to {name} (without --apply oo only prints the plan): oo agents runtime set "
                  f"{agent} {shlex.quote(runtime)} --apply" if runtime
                  else f"To switch the agent to {name}: oo agents models {agent} primary={shlex.quote(name)}"]
    return lines


def picked_prompt(value: str) -> dict:
    """--from THREAD:MESSAGE, one of the person's own earlier messages, as a test's prompts take it."""
    thread, _, message = value.partition(":")
    try:
        return {"from": {"thread_id": str(UUID(thread)), "message_id": str(UUID(message))}}
    except ValueError:
        raise argparse.ArgumentTypeError("THREAD:MESSAGE, as oo agents switch-test prompts prints it") from None


def one_line(text) -> str:
    """visible() text for a list of one item a line, nothing when there is none. A line or paragraph separator is
    escaped as well: a script that splits the list as Python's splitlines does would break a line there."""
    return "".join(character.encode("unicode_escape").decode() if unicodedata.category(character) in ("Zl", "Zp")
                   else character for character in visible(text)) if isinstance(text, str) else ""


def recent_prompt(prompt: dict) -> str:
    """One of the person's earlier messages to pick: what --from takes, its time, its chat's title and how it starts."""
    title = one_line(prompt.get("title"))
    return (f"{printable(prompt.get('thread_id'))}:{printable(prompt.get('message_id'))} "
            f"({printable(prompt.get('created_at'))}) {title + ': ' if title else ''}{one_line(prompt.get('preview'))}")


def switch_test_id(value: str) -> str:
    if not SWITCH_TEST_ID.match(value):
        raise CliError("invalid_arguments", "A switch test's ID looks like swt-3f9c2a7d10b4e6a1; oo agents switch-test "
                       "list shows them.")
    return value


def asked_prompts(args, credential) -> list:
    """The prompts of a start or an estimate in the order given, each --like replaced by that test's own: a picked
    one as its pick, a typed one as its text, and one whose text is gone left out, which stderr says."""
    prompts = []
    for prompt in args.prompts or []:
        if not (isinstance(prompt, dict) and "like" in prompt):
            prompts.append(prompt)
            continue
        earlier = browsers._call(credential, "GET", agent_path(args.agent, f"/switch-tests/{switch_test_id(prompt['like'])}"),
                                 limit=SWITCH_TEST_BYTES).get("test")
        for case in (case for case in (earlier or {}).get("cases") or [] if isinstance(case, dict)):
            picked = case.get("from") if isinstance(case.get("from"), dict) else None
            if case.get("prompt") is None:
                print(f"Prompt {printable(case.get('position'))} of {prompt['like']} was left out: "
                      + ("the message it was picked from is gone." if picked else "its chats were deleted."), file=sys.stderr)
            else:
                prompts.append({"from": {"thread_id": picked.get("thread_id"), "message_id": picked.get("message_id")}}
                               if picked else case["prompt"])
    if not prompts:
        raise CliError("invalid_arguments", "No prompt to ask: give --prompt TEXT, --from THREAD:MESSAGE for one of your "
                       "earlier messages (oo agents switch-test prompts lists them), or --like TEST_ID for an earlier "
                       "test whose prompts are still there.")
    if len(prompts) > 20:
        raise CliError("invalid_arguments", f"A test takes at most 20 prompts; these are {len(prompts)}.")
    return prompts


def estimate_text(candidate: str, model: str, estimate: dict) -> str:
    """What a test of these prompts may cost, or why the Sunport can't say. `model` is whose price the candidate's
    answers are counted at: the candidate model, or for a candidate runtime the agent's own, which its copy runs on."""
    prompts, priced, usd = estimate.get("prompts"), estimate.get("priced"), estimate.get("usd")
    if estimate.get("candidate_price") == "own_key":
        return (f"No estimate: {model} runs on this Sunport's own provider key, so its provider bills it and the test's "
                "cap doesn't count it. Only the number of prompts limits the test.")
    if estimate.get("candidate_price") != "listed":
        return f"No estimate: no price per token is listed for {model}."
    if not priced or not isinstance(usd, (int, float)):
        return "No estimate: none of these prompts has an earlier answer whose cost is on record."
    # A figure under a cent says a cent: $0.00 would read as no cost at all.
    about = f"About ${max(usd, 0.01 if usd > 0 else 0):.2f}"
    if priced == prompts:
        asked = ("prompt: what it cost when you first asked it" if prompts == 1
                 else f"{printable(prompts)} prompts: what they cost when you first asked them")
        return f"{about} for your {asked}, plus the same on {candidate}."
    return (f"{about} for {printable(priced)} of your {printable(prompts)} prompts: what the picked ones cost "
            f"when you first asked them, plus the same on {candidate}. The other prompts have no earlier cost to go by.")


def switch_test(args, credential) -> int:
    """A person's switch tests of an agent: their prompts replayed, reading only, on the agent as it is and on a
    candidate model, or on a temporary copy of the agent that runs a candidate runtime."""
    command, path, body = args.switch_test_command, agent_path(args.agent, "/switch-tests"), None
    if command == "prompts":
        path = agent_path(args.agent, "/switch-test-prompts")
    elif command in {"start", "estimate"}:
        cap = {"max_usd": dollars(args.max_usd)} if command == "start" else {}
        candidate = {"runtime": args.runtime} if args.runtime else {"model": args.model}
        body = {"candidate": candidate, "prompts": asked_prompts(args, credential), **cap}
        if command == "estimate":
            path = agent_path(args.agent, "/switch-test-estimates")
    elif command != "list":
        path += f"/{switch_test_id(args.test)}" + ("/cancel" if command == "cancel" else "")
    method = {"start": "POST", "estimate": "POST", "cancel": "POST", "delete": "DELETE"}.get(command, "GET")
    result = browsers._call(credential, method, path, body, limit=SWITCH_TEST_BYTES)
    test = result.get("test") if isinstance(result.get("test"), dict) else {}
    if command == "list":
        said = ([switch_test_state(each) for each in result.get("tests") or [] if isinstance(each, dict)]
                or [f"You have no switch tests of {args.agent}."])
    elif command == "prompts":
        said = ([recent_prompt(each) for each in result.get("prompts") or [] if isinstance(each, dict)]
                or [f"You have no earlier messages to {args.agent} to pick from."])
    elif command == "estimate":
        estimate = result.get("estimate") if isinstance(result.get("estimate"), dict) else {}
        if args.runtime:
            name = RUNTIME_NAMES[args.runtime]
            said = [estimate_text(name, "the agent's model", estimate), *vm_wait(name, estimate.get("vm")),
                    "The test's VM is billed as any agent's VM for the time it exists."]
        else:
            said = [estimate_text(args.model, args.model, estimate)]
    elif command == "show":
        said = switch_test_lines(args.agent, test)
    elif command == "delete":
        said = [f"{args.test} is deleted, with its chats and answers."]
    else:
        said = [switch_test_state(test)]
        if command == "start":
            said.append(f"Follow it: oo agents switch-test show {args.agent} {printable(test.get('id'))}")
    print(dumps(result) if args.json_output else "\n".join(said))
    return 0


def add_parsers(commands, connection, wait_options) -> None:
    """oo agents create, instructions, rename, voice, devin, avatar, budget, health, people, sync and removed."""
    creating = commands.add_parser("create", parents=[connection], help="create an agent on a VM of its own, or continue an unfinished create",
                                   description=(
        "Create an agent as the dashboard's New agent does: oo checks it with the agents.create-validate job, follows "
        "that check to its end, and only then queues agents.create. A failed check exits 1 and says why; nothing is "
        f"created. A new agent needs --runtime, using a runtime this Sunport offers. Available choices are "
        f"{', '.join(f'{name} ({slug})' for slug, name in RUNTIME_NAMES.items())}. "
        "It runs on a VM of its own; without --provider, --region and --size oo reads "
        "OpenOrange's own choice from the capacity catalog first, as the New agent form does, and says so when there is "
        "none (oo agents capacity lists the choices). As that form does, it asks for a VM on OpenOrange capacity "
        "without a public IP, where its size has room without one; --public-ip asks for one, which a free trial is "
        "refused (trial_vm_limit). The agent's ID alone continues its unfinished create, "
        "as Continue creation does: nothing_to_continue when there is none, agent_active when it is already created.\n\n"
        "Whoever creates an agent owns it; --owner names someone else, which needs access.manage on it. --budget caps "
        "what its model key spends in a calendar month, from the 1st 00:00 UTC, for administrators. --instructions reads its instructions from a file, or "
        "stdin for -. --channel with --bot-token connects its messenger bot as it is created, where its runtime offers "
        "that; oo reads the token from a file, or stdin for -, never from its arguments. oo agents channels add adds one "
        "later. --workspace person gives each person a workspace of their own, which no one else's chat sees; such an "
        "agent answers in web chat only.\n\n"
        "A Devin agent runs on its owner's own Devin account (Cognition's Devin CLI, on Cognition's models): "
        "Cognition bills its usage to that Devin account, outside the Sunport's budgets, and it works only for its owner, "
        "in their web chat, with their own Devin key, which they add themselves (oo secrets set WINDSURF_API_KEY --agent "
        "AGENT --for-me, or the field its chat shows); with --workspace person, it works for everyone who may chat with "
        "it, each on their own Devin account and key, in their own workspace. Its --model is one of Devin's own, "
        "FAMILY:LEVEL, a family and its thinking level its owner's Devin account offers; without it, Devin's own default. "
        "--devin-subscription confirms that; without it the create is refused (devin_subscription_required).\n\n"
        "It needs agents.create and jobs.create on the agent. Without --wait it prints the create job's acceptance, not "
        "its outcome: follow it with oo jobs wait JOB_ID. With --wait it follows the job: exit 0 succeeded, 1 failed, 124 "
        "timed out while the job continues."), epilog=(
        "examples:\n"
        "  oo agents create research --runtime openclaw --name Research --wait\n"
        "  oo agents create helper --runtime hermes --model MODEL --instructions helper.md\n"
        "  oo agents create research"))
    creating.add_argument("agent", metavar="AGENT_ID",
                          help="the new agent's ID, lowercase letters, digits and dashes; or an unfinished one's")
    creating.add_argument("--runtime", metavar="RUNTIME",
                          help="the runtime ID in parentheses in the list above")
    creating.add_argument("--name", metavar="NAME", help="the name people see")
    creating.add_argument("--provider", metavar="PROVIDER", help="where its VM runs, from the capacity catalog")
    creating.add_argument("--region", metavar="REGION", help="the provider's region")
    creating.add_argument("--size", metavar="SIZE", help="the VM's size")
    network = creating.add_mutually_exclusive_group()
    network.add_argument("--public-ip", action="store_true",
                         help="a public IP address on OpenOrange capacity too, where oo asks for none by default; a "
                              "free trial is refused one")
    network.add_argument("--no-public-ip", action="store_true",
                         help="no public IP address on OpenOrange capacity, even where oo can't tell from the catalog, "
                              "as with --provider auto")
    creating.add_argument("--owner", metavar="PERSON_ID", help="its owner, if not you: employeeId in oo people list")
    creating.add_argument("--model", metavar="MODEL", help="a chat alias from served_models in oo models list")
    creating.add_argument("--thinking", metavar="LEVEL", help="its main model's thinking level, where its runtime takes one")
    creating.add_argument("--budget", metavar="USD", help="what its model key may spend in a calendar month, from the 1st 00:00 UTC, in US dollars")
    creating.add_argument("--instructions", metavar="FILE", help="a file with its instructions, or - for stdin")
    creating.add_argument("--workspace", choices=("shared", "person"),
                          help="shared (the default): everyone who talks to it works in one workspace; person: each "
                               "person has one of their own that no one else's chat sees, for a coding harness or "
                               "OpenClaw, in web chat only")
    creating.add_argument("--channel", metavar="CHANNEL", help="a messenger to connect it to as it is created, such as telegram")
    creating.add_argument("--bot-token", metavar="FILE", help="a file with that messenger bot's token, or - for stdin")
    creating.add_argument("--devin-subscription", action="store_true",
                          help="for --runtime devin: it runs for its owner alone, on their own Devin account and key")
    creating.add_argument("--own-plan", action="store_true",
                          help="for claude-code, codex, github-copilot-cli, grok-build, antigravity, kimi-code, qwen-code, mistral-vibe or opencode: it runs on your own plan with the app's maker, for you alone")
    creating.add_argument("--wait", action="store_true", help="follow the create job until it succeeds or fails")
    wait_options(creating)

    telling = commands.add_parser("instructions", parents=[connection], help="an agent's instructions, and saving new ones",
                                  description=(
        "Without --set, print the agent's instructions as JSON: state (the instructions, whether they are applied, "
        "their sha256 and length; instructions is null when the Sunport no longer holds their text) and when they were "
        "read (fetchedAt). --set saves a file's text, or stdin's for -, as its instructions, as the agent's page does: "
        "at most 19000 UTF-16 units. Agents that take no instructions refuse it (instructions_unsupported). Saving also "
        "brings the agent to the Sunport's current release.\n\n"
        "Saving runs agents.config instructions (the agents.instructions-update job), follows it to its end and says so; "
        "--json prints the finished "
        "job instead. Exit 0 done, 1 refused or failed, 124 timed out while the job continues: follow it with oo jobs "
        "wait JOB_ID. Both need agents.update on the agent; saving also needs jobs.create."), epilog=(
        "examples:\n"
        "  oo agents instructions nova\n"
        "  oo agents instructions nova --set nova-instructions.md"))
    telling.add_argument("agent", help="the agent's ID, from oo agents list")
    telling.add_argument("--set", metavar="FILE", help="a file with the new instructions, or - for stdin")
    telling.add_argument("--json", action="store_true", dest="json_output", help="print the finished job's JSON")
    wait_options(telling)

    guide = commands.add_parser("retired-guide", parents=[connection],
                                help="preview, detach, or restore a retired OpenClaw guide")
    guide.add_argument("agent", metavar="AGENT_ID", help="the agent's ID")
    guide.add_argument("mode", choices=("preview", "apply", "restore"),
                       help="review the old and current instructions, switch to the current ones, or restore the old ones")
    guide.add_argument("revision", nargs="?", help="the revision printed by preview")
    keep = guide.add_mutually_exclusive_group()
    keep.add_argument("--keep-guide", action="store_true", dest="keep_guide",
                      help="copy the whole retired guide outside the managed block")
    keep.add_argument("--discard-guide", action="store_false", dest="keep_guide",
                      help="leave the retired guide in the saved copy")
    guide.set_defaults(keep_guide=None)
    guide.add_argument("--json", action="store_true", dest="json_output", help="print the finished job's JSON")
    wait_options(guide)
    confirm.risky(guide, lambda args: (
        f"{'Detach' if args.mode == 'apply' else 'Restore'} the reviewed retired guide for {args.agent}?"
        if args.mode != "preview" else None))

    renaming = commands.add_parser("rename", parents=[connection], help="rename an agent: the name people and agents see",
                                   description=(
        "Rename an agent the Sunport runs, as Rename on its page does: the name people and agents see in this Sunport "
        "changes (its page, the Agents list, the agent directory, web chat, and its VM unless someone gave the VM a "
        "name of its own), and the agent takes it too. A job the Sunport queues writes it into the agent's own "
        "instruction files and runtime, never in the middle of a reply: an OpenClaw agent answers by it from its next "
        "turn, a Hermes agent from its next conversation, and an agent whose updates are held once they are released. "
        "Its ID stays, and so do its chat apps' bot names. The same name again gives it to the agent once more. NAME "
        "is one line of at most 80 characters; a name another agent here has, or one that only looks the same, is "
        "refused (name_taken). AGENT is the agent's ID, or self for the key's own agent.\n\n"
        "It needs agents.update on the agent, which administrators hold, its owner above Chat, and people "
        "given Manage or Full access on it. An agent renames itself (self), its name alone, in the web chat turn of a "
        "person who may rename it, or while it holds that on itself (oo permissions add); a schedule, a heartbeat, "
        "another agent's message or a chat app's message names no such person, and the Sunport answers 403 "
        "permission_denied: a person who may renames it instead. Clem's name comes with the Sunport "
        "(clem_agent), an agent connected from elsewhere is renamed with oo agents connections rename "
        "(connected_agent), and one still being created is renamed once it is ready (agent_being_created). It says "
        "what changed; --json prints the Sunport's answer: the agent's ID, its name and its previous name (agent), "
        "and whether anything changed."), epilog=(
        "examples:\n"
        "  oo agents rename nova \"Nova Research\"\n"
        "  oo agents rename self Juno"))
    renaming.add_argument("agent", metavar="AGENT", help="the agent's ID, from oo agents list, or self for the key's own agent")
    renaming.add_argument("name", metavar="NAME", help="its new name, one line of at most 80 characters")
    renaming.add_argument("--json", action="store_true", dest="json_output", help="print the Sunport's JSON")

    updating = commands.add_parser("update", parents=[connection], help="choose whose budget an agent's chats use",
        description=("Choose whose budget chats with an agent count toward. --billing agent uses the agent's budget "
                     "and --billing person restores people's own spending limits. A budget is optional. Only "
                     "Sunport administrators can change this setting.\n\n"
                     "Project agents work for the whole project. People stopped replying to save their personal "
                     "limits, and those limits could stop a task with project budget left. The same Sunport balance "
                     "pays either way. With --billing agent, project chats count on one budget line and personal "
                     "limits stay available for personal work."),
        epilog="examples:\n  oo agents update research --billing agent\n  oo agents update research --billing person")
    updating.add_argument("agent", metavar="AGENT", help="the agent's ID, from oo agents list")
    updating.add_argument("--billing", choices=("agent", "person"), required=True, help="whose budget the chats use")
    updating.add_argument("--json", action="store_true", dest="json_output", help="print the Sunport's JSON")

    policy = commands.add_parser("history-policy", parents=[connection],
                                 help="show or enable same-person cross-channel history (administrators only)",
                                 description="Off by default. An administrator's opt-in lets this agent read the requesting "
                                 "person's linked direct-channel history in its live private web chat turns. OpenClaw "
                                 "agents can also continue the person's task between private web chat and a linked Telegram DM. "
                                 "Other people's sessions and groups stay private. Native tools.sessions.visibility stays managed as tree.")
    policy.add_argument("agent", metavar="AGENT", help="the agent ID, or self for the key's own agent")
    policy.add_argument("--set", choices=["on", "off"], help="administrators only; survives runtime updates and restart")
    policy.add_argument("--json", action="store_true", dest="json_output")
    history = commands.add_parser("person-history", parents=[connection],
                                  help="read the requesting person's linked direct-channel history in a live web turn",
                                  description="Read linked direct-channel history for the requesting person in this agent's live private web turn; the administrator must enable history-policy first.")
    history.add_argument("agent", metavar="AGENT", help="the agent ID, or self for the key's own agent")
    history.add_argument("--thread", help="a thread ID returned by this command without --thread")
    history.add_argument("--limit", type=int, choices=range(1, 101), default=50, metavar="1..100")
    history.add_argument("--cursor", help="nextCursor from the preceding page, with the same --thread if present")
    history.add_argument("--json", action="store_true", dest="json_output")

    speaking = commands.add_parser("voice", parents=[connection], help="show or choose an agent's voice in live calls",
                                   description=(
        "Show the voice an agent speaks with in live calls, and the voices it can have, or choose one, as Voice under "
        "its name on its page does. Every live call with it then uses that voice: in web chat and in Talk on its OpenClaw "
        "dashboard. --each-call goes back to no choice: a web chat call picks a voice of its own, and Talk uses the one "
        "the agent's config names, if any. A voice saved here says nothing about its spoken replies outside a live call, "
        "which keep the Sunport's own voice. Seeing it needs agents.read on the agent; changing it needs agents.update. "
        "A name that isn't on the list is refused (invalid_voice). AGENT is the agent's ID, or self for the key's own "
        "agent."), epilog=(
        "examples:\n"
        "  oo agents voice nova\n"
        "  oo agents voice nova coral\n"
        "  oo agents voice nova --each-call"))
    speaking.add_argument("agent", metavar="AGENT", help="the agent's ID, from oo agents list, or self for the key's own agent")
    speaking.add_argument("voice", metavar="VOICE", nargs="?", help="the voice to choose; without it, shows the current one")
    speaking.add_argument("--each-call", action="store_true", help="choose no voice: each call picks its own")
    speaking.add_argument("--json", action="store_true", dest="json_output", help="print the Sunport's JSON")
    devin_parser = commands.add_parser("devin", parents=[connection], help="a Devin agent's account: Devin on or off",
                                       description=(
        "Show a Devin agent's account, as Devin account on its page does: whether Devin is on, whose Devin "
        "account it runs on, and whether its owner's own Devin key is set (never the key). on or off turns Devin on "
        "or off for it: while off, a message to it is refused and says so. A Devin agent runs on its owner's own Devin "
        "subscription, which Cognition bills, for them alone; with a workspace per person (per_person), on each person's "
        "own, and the key shown is yours. A person adds or replaces their key with oo secrets set "
        "WINDSURF_API_KEY --agent AGENT --for-me, or in the field its chat shows. Seeing it needs agents.read on the agent; "
        "turning it on or off needs agents.update on it, or being its owner. Another agent answers 404 "
        "devin_agent_not_found."), epilog=(
        "examples:\n"
        "  oo agents devin coder\n"
        "  oo agents devin coder off"))
    devin_parser.add_argument("agent", metavar="AGENT", help="the Devin agent's ID, from oo agents list")
    devin_parser.add_argument("state", nargs="?", choices=("on", "off"), help="turn Devin on or off; without it, show it")
    devin_parser.add_argument("--json", action="store_true", dest="json_output", help="print the Sunport's JSON")
    plan_parser = commands.add_parser("plan", parents=[connection], help="OpenOrange models or the owner's own plan",
                                      description=(
        "Show which models a coding agent runs on, as Models on its page does: OpenOrange's, or its owner's own plan with "
        "the app's maker. own puts it on its owner's plan: it then answers only them, and they sign in once, in its web "
        "chat or on its page. openorange puts it back. Only the owner chooses own; the owner or someone with agents.update "
        "chooses openorange. Claude, Codex, GitHub Copilot CLI, Grok Build, Antigravity, Kimi Code, Qwen Code, Mistral Vibe and OpenCode have this choice."), epilog=(
        "examples:\n"
        "  oo agents plan coder\n"
        "  oo agents plan coder own"))
    plan_parser.add_argument("agent", metavar="AGENT", help="the agent's ID, from oo agents list")
    plan_parser.add_argument("models", nargs="?", choices=("own", "openorange"), help="which models; without it, shows them")
    plan_parser.add_argument("--json", action="store_true", dest="json_output", help="print the Sunport's JSON")
    where = commands.add_parser("machine", parents=[connection], help="show or choose where an agent runs its commands",
                                description=(
        "Show where every chat with an agent runs its commands, its own VM or a machine it works on, and the machines "
        "you may choose; or choose one, as Runs commands on in Works on on its page does. Every chat with it, whoever "
        "writes, then runs its commands there from its next message on, within the agent's level and allowlist on that "
        "machine (oo machines pair adds it to one). While the machine isn't ready, or once the agent no longer works "
        "there, its chats run no commands (chat_machine_unavailable) rather than run them on its own VM. Seeing it needs "
        "agents.read on the agent; choosing takes a person who manages the agent, and a machine only as its admin. "
        "Only managed OpenClaw agents on a VM of their own work on a machine. AGENT is the agent's ID, or self for the "
        "key's own agent."), epilog=(
        "examples:\n"
        "  oo agents machine nova\n"
        "  oo agents machine nova MACHINE_ID\n"
        "  oo agents machine nova --own-vm"))
    where.add_argument("agent", metavar="AGENT", help="the agent's ID, from oo agents list, or self for the key's own agent")
    where.add_argument("machine_id", metavar="MACHINE_ID", nargs="?", help="a machine's ID from the list this prints")
    where.add_argument("--own-vm", action="store_true", help="the agent's own VM")
    where.add_argument("--json", action="store_true", dest="json_output", help="print the Sunport's JSON")
    picture = commands.add_parser("avatar", parents=[connection], help="download, change or reset an agent's picture",
                                  description=(
        "Download the agent's picture to a protected file (--output), upload a PNG, JPEG or WebP file of up to 3 MB as "
        "its picture (--file), or go back to its default one (--reset), as the agent's page does. Seeing it needs "
        "agents.read on the agent; changing it needs agents.update."), epilog=(
        "examples:\n"
        "  oo agents avatar nova --file nova.png\n"
        "  oo agents avatar nova --output nova.png\n"
        "  oo agents avatar nova --reset"))
    picture.add_argument("agent", help="the agent's ID, from oo agents list")
    direction = picture.add_mutually_exclusive_group(required=True)
    direction.add_argument("--file", help="upload a PNG, JPEG or WebP file")
    direction.add_argument("--output", help="download its picture to a protected file")
    direction.add_argument("--reset", action="store_true", help="go back to its default picture")
    picture.add_argument("--overwrite", action="store_true")

    spending = commands.add_parser("budget", parents=[connection], help="what an agent's model key may spend, and changing it",
                                   description=(
        "Print the budget on the agent's model key as JSON: its spend, its limit (max_budget, in US dollars), the period "
        "after which spend starts again (budget_duration) and when it next does (budget_reset_at), its requests and "
        "tokens a minute (rpm_limit, tpm_limit) and the models it may call (access: all, every model the Sunport serves, "
        "or allowlist, only allowedModels). Options change it, as an administrator does on the agent's page: each one "
        "left out stays as it is, and none removes that limit. An allowlist holds every model the agent's roles use: "
        "one without them is refused with model_not_allowed, naming the missing ones (missing). oo finds the key from "
        "the agent, which needs agents.read. The budget is an administrator's, as on the agent's page "
        "(admin_required): reading it needs billing.read, changing it billing.write."), epilog=(
        "examples:\n"
        "  oo agents budget nova\n"
        "  oo agents budget nova --limit 25 --period 30d\n"
        "  oo agents budget nova --limit none --rpm 60\n"
        "  oo agents budget nova --models MODEL,MODEL\n"
        "  oo agents budget nova --models all"))
    spending.add_argument("agent", help="the agent's ID, from oo agents list")
    spending.add_argument("--limit", metavar="USD", help="the most it may spend in a period, in US dollars; none for no limit")
    spending.add_argument("--period", metavar="PERIOD", help="reset period: 1d at UTC midnight, 7d on Mondays, "
                          "1mo on the first of the month; none for never (30d is an alias for 1mo)")
    spending.add_argument("--rpm", metavar="N", help="the most requests it may make a minute; none for no limit")
    spending.add_argument("--tpm", metavar="N", help="the most tokens it may use a minute; none for no limit")
    spending.add_argument("--model-budgets", type=json.loads, metavar="JSON",
                          help="replace per-model USD caps by alias and window (1d, 7d, 30d); {} clears")
    spending.add_argument("--models", metavar="MODELS",
                          help="the only models it may call, separated by commas, replacing the list; all for every "
                               "model the Sunport serves")

    checking = commands.add_parser("health", parents=[connection], help="check an agent's runtime on its host now",
                                   description=(
        "Ask the agent's host to check its runtime's gateway now, as the dashboard's check does, and print the host's "
        "answer as JSON: ok, and the runtime's check (checks) with what it found. A runtime that doesn't answer exits 1 "
        "with the same answer (status 503). It tests that one layer, not a conversation. It needs agents.read on the "
        "agent and hosts.manage on its host."), epilog=(
        "example:\n"
        "  oo agents health nova"))
    checking.add_argument("agent", help="the agent's ID, from oo agents list")

    bootstrap_report = commands.add_parser("bootstrap", parents=[connection], help="see whether an agent's startup files were cut short",
                                           description="Show the files cut short in an OpenClaw agent's last reported prompt, "
                                           "their original and included sizes, and the reported limits. Needs agents.read and "
                                           "agents.dashboard on the agent.")
    bootstrap_report.add_argument("agent", help="the agent's ID, from oo agents list")
    bootstrap_report.add_argument("--json", dest="json_output", action="store_true", help="print the API response")

    vm_services = commands.add_parser("services", parents=[connection], help="see other services on an agent's VM",
                                     description="Print the OpenClaw agent's latest VM service observations as JSON. "
                                     "Needs agents.read and hosts.vm.read on the agent.")
    vm_services.add_argument("agent", help="the agent's ID, from oo agents list")

    people = commands.add_parser("people", parents=[connection], help="who can use an agent, at what level and why",
                                 description=(
        "Print the people who can use the agent as JSON: each one's login, name, role, level, where it comes from "
        "(sources: owner, co_owner, admin, agent_grant, all_agents_grant, team, messenger or bot_allowlist), their team, "
        "and their chat accounts on its messengers, with how far each is synced (messenger). oo permissions add|remove "
        "--user gives and takes access. It needs people.read on everyone. Its owner, a co-owner or someone who manages "
        "access on it may read it too: without logins or chat accounts, and with changeable on each row, true when they "
        "may take back every grant its level comes from; a granted row they may not change says who gave the grants "
        "they can't take back (given_by: owner, for its owner or a co-owner, or administrator)."), epilog=(
        "example:\n"
        "  oo agents people nova"))
    people.add_argument("agent", help="the agent's ID, from oo agents list")

    syncing = commands.add_parser("sync", parents=[connection],
                                  help="an agent's messenger allowlists for the people who can use it, and syncing them again",
                                  description=(
        "Without --retry, print whose chat accounts the agent's messenger allowlists hold for the people who can use it, "
        "as JSON (entries): each one's channel, account (subject), whether it is added or removed, and its state: "
        "pending, synced, needs_administrator, failed, held (the agent's updates are held, and the change waits for "
        "the hold: releasing it applies the change) or not_linked. channels lists the agent's chat apps, each with its "
        "DM policy and, on an OpenClaw agent, whether its Groups switch is on (oo agents channels groups), and on it or a Hermes agent the groups an administrator trusted, with who and when (oo agents channels trust). --retry queues a new pass over them, as Retry on the "
        "agent's page does, and prints its outcome with the entries. kept lists the accounts its bots let in that "
        "have no person who can use the agent, each with the person it is linked to, if any: they were there before "
        "every account had to be such a person's, and stay until you link each to its person (oo people chats "
        "link-many) and let them use the agent, or remove it (oo agents channels revoke, oo agents pairing revoke). "
        "Any other account that isn't the linked account of someone who can use the agent comes off. Reading needs "
        "people.read; --retry needs agents.access on the agent."), epilog=(
        "examples:\n"
        "  oo agents sync nova\n"
        "  oo agents sync nova --retry"))
    syncing.add_argument("agent", help="the agent's ID, from oo agents list")
    syncing.add_argument("--retry", action="store_true", help="queue a new pass over them")

    removing = commands.add_parser("remove", parents=[connection], help="remove an agent, with its VM",
                                   description=(
        "Remove an agent, as Delete agent on its page does: the agents.remove job deletes the agent and the VM it runs "
        "on, and takes away its access, keys and tokens. Its chats, usage and billing stay; oo agents removed lists it "
        "after, and oo agents delete deletes what its removal archived, for good. It asks first, or takes --yes. It "
        "needs agents.delete and jobs.create on the agent. If the provider delays deletion, the job keeps waiting "
        "and the VM remains billable until deletion.\n\n"
        "It follows the job to its end and says what happened; --json prints the finished job instead. Exit 0 done, 1 "
        "refused or failed, 124 timed out while the job continues: follow it with oo jobs wait JOB_ID."), epilog=(
        "example:\n"
        "  oo agents remove nova"))
    confirm.risky(removing, "Remove the agent {agent}? It deletes the agent and its VM.")
    registering = commands.add_parser("register-runtime", parents=[connection],
                                      help="register an agent's runtime again, without running its VM play",
                                      description=(
        "Register a managed OpenClaw VM agent's runtime again in the auth mode its gateway's config names, as Register "
        "again on its page does: nothing on the VM is rendered, written or restarted. Use it when the agent's gateway "
        "check fails with gateway_proxy_attribution_required. Other agents fail with runtime_register_unsupported. "
        "It runs the agents.register-runtime job and needs agents.update and jobs.create on the agent."), epilog=(
        "example:\n"
        "  oo agents register-runtime nova"))
    rotating = commands.add_parser("rotate-model-key", parents=[connection],
        help="rotate a managed VM agent's runtime model key",
        description=("Replace the agent's model key under its existing alias and secret reference, with its stored "
            "model policy and budget. Retire the old managed keys after the runtime activates the replacement. "
            "The result contains no key value. A held agent is refused before rotation. When a busy harness reports "
            "runtime_pending, retry after its current turns finish. This requires a Sunport administrator or Clem. "
            "The agents.update and jobs.create permissions on the agent are required."), epilog="example:\n  oo agents rotate-model-key nova")
    swapping = commands.add_parser("zram-swap", parents=[connection],
        help="give an agent's VM zram swap, with no runtime refresh",
        description=("Give the agent's VM zram swap with the role every VM whose runtime the Sunport manages gets, and "
            "nothing else: no play of its runtime and no gateway restart. It is for an adopted runtime the Sunport "
            "doesn't manage, whose play never runs, one server at a time. A swap file stays as a lower-priority "
            "fallback. A server whose own swap is a disk partition, or whose kernel has no zram, is left as it is, "
            "and the result says why. An owner's own server is refused. Only Sunport administrators and Clem may; "
            "agents.update and jobs.create on the agent are required."), epilog="example:\n  oo agents zram-swap nova")
    converting = commands.add_parser("convert", parents=[connection],
                                     help="convert an adopted agent into a managed one on the VM it runs on",
                                     description=(
        "Convert an agent adopted from a legacy runtime, whose settings can't change, into a managed agent on the VM "
        "it already runs on, as Convert on its page does (agents.adopt-managed). Without --apply it only plans and "
        "prints the plan as JSON: its blockers, what changes on the VM (vm_changes), the agent's own config the "
        "conversion would not keep (notes) and the side bots on its gateway that convert with it, with what each "
        "keeps (side_bots); each blocker is an administrator's decision. --apply converts, once the "
        "plan has no blockers: it backs up the VM, stops the legacy gateway, gives the agent its own model key and "
        "runs it as a managed agent, and asks first, or takes --yes. --rename-from names the id its gateway gives it "
        "when the plan says it differs (rename_not_confirmed). Only administrators and Clem may."), epilog=(
        "examples:\n"
        "  oo agents convert kru\n"
        "  oo agents convert kru --apply"))
    converting.add_argument("--apply", action="store_true", help="convert it, rather than plan")
    converting.add_argument("--confirm-gateway-rebind", action="store_true",
                            help="confirm the gateway address change and the need to update local callers")
    converting.add_argument("--rename-from", metavar="ID", help="the id its gateway gives it, which the conversion renames")
    confirm.risky(converting, lambda args: f"Convert {args.agent} into a managed agent? Its legacy gateway stops and it "
                                           "gets a new model key." if args.apply else None)
    side_bots_parser = commands.add_parser("side-bots", parents=[connection], help="manage an agent's side bots",
        description="Add or remove a side bot for web chat on a managed OpenClaw or Hermes VM. Its own model and chats "
                    "use the main agent's permissions and budget. Hermes additions can report a low-memory warning. "
                    "Find side bots with oo agents directory.",
        epilog="examples:\n  oo agents side-bots add nova research openai/gpt-5.4\n  oo agents side-bots remove nova research")
    side_bot_commands = side_bots_parser.add_subparsers(dest="side_bot_command")
    side_bot_add = side_bot_commands.add_parser("add", parents=[connection], help="add a side bot for web chat")
    side_bot_remove = side_bot_commands.add_parser("remove", parents=[connection], help="remove a managed side bot")
    confirm.risky(side_bot_remove, lambda args: f"Remove {args.agent}--{args.suffix}? Existing chats stay readable.")
    for command in (side_bot_add, side_bot_remove):
        command.add_argument("agent", help="the main agent's ID, from oo agents list")
        command.add_argument("suffix", help="the side bot's short name, such as research")
        command.add_argument("--json", action="store_true", dest="json_output", help="print the finished job's JSON")
        wait_options(command)
    side_bot_add.add_argument("model", help="a chat alias the main agent may call, from oo agents models AGENT")
    switching = commands.add_parser("runtime", parents=[connection], help="switch an agent's runtime",
                                    description=(
        "Switch an agent on a VM OpenOrange made for it between OpenClaw, Hermes and the coding harnesses (Codex, "
        "Claude Agent, Gemini CLI, OpenCode, Pi), as Switch on its page does (agents.runtime-switch). It stays the same "
        "agent: its VM, key, budget, access, chat bots and files in /root/workspace. Without --apply it only plans and "
        "prints the plan as JSON: what stays (keeps), what carries over (carries), what pauses and what is lost, and "
        "its blockers, such as side bots, held updates, or a chat app bot, which a coding harness can't run. --apply switches, once "
        "the plan has no blockers, and asks first, or takes --yes. Chats pause and active work finishes before an "
        "older agent moves its files to /root/workspace. Its bots go quiet during the switch. A failure restores the "
        "old runtime; if recovery cannot finish, chats stay paused. Repeat the same apply to retry recovery: "
        "runtime_switch_rolled_back means the old runtime is restored, not that the switch succeeded. Apply again "
        "to start a new switch. Never delete the journal to bypass recovery. --model names the new runtime's main "
        "model when the plan says the present one doesn't suit it. It needs agents.update and "
        "jobs.create on the agent."), epilog=(
        "examples:\n"
        "  oo agents runtime set rosa hermes\n"
        "  oo agents runtime set rosa hermes --apply\n"
        "  oo agents runtime set rosa claude-code --apply"))
    runtime_commands = switching.add_subparsers(dest="runtime_command")
    setting_runtime = runtime_commands.add_parser("set", parents=[connection], help="switch it to another runtime",
                                                  description="Plan, or with --apply run, the switch to RUNTIME.")
    setting_runtime.add_argument("agent", help="the agent's ID, from oo agents list")
    setting_runtime.add_argument("runtime", choices=tuple(RUNTIME_NAMES), help=", ".join(RUNTIME_NAMES))
    setting_runtime.add_argument("--model", help="a chat alias the agent may call, from oo agents models AGENT")
    setting_runtime.add_argument("--apply", action="store_true", help="switch it, rather than plan")
    confirm.risky(setting_runtime, lambda args: (
        f"Switch {args.agent} to {RUNTIME_NAMES[args.runtime]}? Its runtime stops and another starts: its bots go quiet "
        "for about a minute, and its chats go on in the new runtime's own conversations.") if args.apply else None)
    for command in (removing, registering, rotating, swapping, converting):
        command.add_argument("agent", help="the agent's ID, from oo agents list")
    for command in (removing, registering, rotating, swapping, converting, setting_runtime):
        command.add_argument("--json", action="store_true", dest="json_output", help="print the finished job's JSON")
        wait_options(command)
    for name, about, description in (
            ("inventory", "the Sunport's list of its agents, refreshed",
             "Refresh the Sunport's list of its agents, as the Agents page does (agents.list), and print the finished "
             "job: each agent with its runtime, status and phase, its unfinished creates and removals included. It "
             "needs agents.read and jobs.create."),
            ("capabilities", "what this Sunport can create, refreshed",
             "Refresh what this Sunport can create, as the New agent form does (agents.capabilities), and print the "
             "finished job: the runtimes it offers, and what each takes. It needs agents.read and jobs.create, or "
             "agents.create on every agent."),
            ("capacity", "where a new agent's VM can run, refreshed",
             "Refresh where a new agent's VM can run, as the New agent form does (hosts.capacity-catalog), and print "
             "the finished job: the providers, their regions and sizes, with live capacity. It needs hosts.read and "
             "jobs.create, or agents.create on every agent.")):
        refreshing = commands.add_parser(name, parents=[connection], help=about, description=description)
        refreshing.add_argument("--no-wait", action="store_true", help="print the accepted job instead of following it")
        wait_options(refreshing)

    commands.add_parser("removed", parents=[connection], help="removed agents: what their removal kept, and what is left to clean up",
                        description=(
        "Print the removed agents as JSON: when each was removed, what its removal archived and kept and the webhooks "
        "to delete (retirement), what it left behind (leftovers: grants, channel access, key links, gateway and service "
        "tokens, connectors, pairings), its last job, and whether it needs a clean-up (needs_cleanup), which oo agents "
        "cleanup AGENT_ID does. It needs agents.read."), epilog=(
        "example:\n"
        "  oo agents removed"))

    browsing = commands.add_parser("browser", parents=[connection],
                                   help="an agent's own browser: its asks for a person, and opening it",
                                   description=(
        "An OpenClaw, Hermes, Claude, Codex, Gemini CLI, OpenCode or Pi agent on a VM of its own has one browser there, "
        "with one set of logins for all its chats, which its Screen page and its chat's Browser panel show live. A coding "
        "agent with a workspace per person has none. status says whether it's open, its Screen page's link, what you may "
        "do in it and whether the agent is asking for a person.\n\n"
        "engine sets the default for managed_browser calls on an OpenClaw VM agent. An agent can change its own "
        "default while a turn is running. Use Camoufox for live view, human help and exit proxies. Remove the proxy "
        "before choosing Lightpanda as the default.\n\n"
        "When a site needs a person (a login, 2FA, a CAPTCHA), the agent asks with needs-person, with its own key, and "
        "sends them the link it prints. Its browser waits (browser_person_driving) until the person who helps presses "
        "Done, in the panel or with done; 10 minutes without their input end it too, and so do 30 minutes with nobody "
        "helping. The agent withdraws its own ask with done while nobody helps (agent_browser_person_helping "
        "otherwise). done gives the browser back, but doesn't tell a web chat that asked to go on, as Done in that chat "
        "does.\n\n"
        "The browser stays open between the agent's runs, with its tabs and logins. Its owner and the administrators "
        "click and type in it in the panel, in the tab in front, while the agent works. open starts it when it isn't "
        "open, or opens --page in a new tab, and prints the link to its Screen page, its browser without the chat.\n\n"
        "Watching takes agents.dashboard and agents.chat on the agent. Acting in it (opening it, typing in it, helping, "
        "Done) is its owner's and the administrators' (hosts.vm.admin on the agent), with their own sign-in or key: "
        "never an agent's, nor Clem's for them (permission_denied). Without its live view, asking and opening answer "
        "agent_screen_not_ready.\n\n"
        "proxy sends an OpenClaw or Hermes agent's browser out through an exit proxy, an http:// or socks5:// host and "
        "port: a forwarder on the agent's VM, or a remote proxy, for a site that blocks the VM's own address. An HTTP "
        "proxy's login is two of the agent's secrets, named with --username-secret and --password-secret (oo secrets set "
        "them first); a SOCKS proxy takes none. The browser starts again on it once it's idle, keeping its logins; --off "
        "takes it away. Its owner with settings access and the administrators set it (hosts.vm.admin on the agent); "
        "without a flag, proxy prints it.\n\n"
        "check-help says whether the agent asks people to pass a website's \"are you human\" check (a CAPTCHA). Off, it "
        "closes that page and takes another way; it still asks for a sign-in, a code or a payment. Its own choice wins "
        "over the Sunport's (oo sunport browser-check-help), and the same people set it."), epilog=(
        "examples:\n"
        "  oo agents browser status nova\n"
        "  oo agents browser engine nova lightpanda\n"
        "  oo agents browser needs-person nova --reason \"Log in to the supplier portal\" --page https://example.com/login\n"
        "  oo agents browser done nova\n"
        "  oo agents browser open nova --page https://example.com\n"
        "  oo agents browser proxy nova --server socks5://127.0.0.1:1080\n"
        "  oo agents browser proxy nova --server http://proxy.example.com:3128 --username-secret PROXY_USER "
        "--password-secret PROXY_PASSWORD\n"
        "  oo agents browser proxy nova --off\n"
        "  oo agents browser check-help nova --off"))
    browser_commands = browsing.add_subparsers(dest="browser_command")
    status = browser_commands.add_parser("status", parents=[connection],
                                         help="whether the agent's browser is open, what you may do in it, and its ask for a person")
    engine = browser_commands.add_parser("engine", parents=[connection],
                                        help="select the default browser engine for a managed OpenClaw VM agent")
    engine.add_argument("agent", metavar="AGENT_ID", help="the agent's ID, from oo agents list")
    engine.add_argument("engine", choices=["camoufox", "lightpanda"], help="Camoufox is the default.")
    engine.add_argument("--no-wait", action="store_true", help="print the accepted job without waiting for the restart")
    engine.add_argument("--json", action="store_true", dest="json_output", help="print the finished job's JSON")
    wait_options(engine)
    asking = browser_commands.add_parser("needs-person", parents=[connection],
                                         help="as the agent itself, ask for a person in your browser: prints the link to send them")
    asking.add_argument("--reason", required=True, help="what the person should do, at most 500 characters")
    asking.add_argument("--check", action="store_true",
                        help="only a website's \"are you human\" check is in the way, not a sign-in, a code or a payment: refused "
                        "where people aren't asked to pass one")
    done = browser_commands.add_parser("done", parents=[connection],
                                       help="give the agent's browser back after helping, or withdraw your own ask",
                                       description=(
        "Give the agent's browser back after helping, or withdraw your own ask. It doesn't tell a web chat that asked "
        "to go on, as Done in that chat does."))
    releasing = browser_commands.add_parser("release", parents=[connection],
                                            help="let go of the person helping in the agent's browser, keeping its ask open",
                                            description=(
        "Let go of the person helping in the agent's browser: yourself, or, as an administrator, someone else whose screen "
        "stopped answering. The agent's ask stays open for someone else to press Help; done ends it."))
    opening = browser_commands.add_parser("open", parents=[connection],
                                          help="start the agent's browser, or open a page in it: prints the dashboard link where "
                                          "it shows")
    proxying = browser_commands.add_parser("proxy", parents=[connection],
                                           help="the exit proxy the agent's browser goes out through: print, set or take it away")
    setting = proxying.add_mutually_exclusive_group()
    setting.add_argument("--server", help="the proxy: http://HOST:PORT or socks5://HOST:PORT")
    setting.add_argument("--off", action="store_true", help="take the exit proxy away")
    proxying.add_argument("--username-secret", metavar="NAME", help="the agent's secret holding an HTTP proxy's user name")
    proxying.add_argument("--password-secret", metavar="NAME", help="the agent's secret holding an HTTP proxy's password")
    proxying.add_argument("--bypass", metavar="SITES", help="sites the browser reaches directly instead, comma-separated "
                          "domain names, each covering every name under it: chatgpt.com,openai.com")
    checking = browser_commands.add_parser("check-help", parents=[connection],
                                           help="whether the agent asks people to pass websites' checks (CAPTCHAs): print or set it")
    choice = checking.add_mutually_exclusive_group()
    for flag, about in (("on", "ask people to pass them"), ("off", "never ask: the agent takes another way"),
                        ("default", "do as the Sunport does")):
        choice.add_argument(f"--{flag}", dest="choice", action="store_const", const=flag, help=about)
    remembering = browser_commands.add_parser("memory", parents=[connection],
                                              help="the most memory the agent's browser uses before it restarts: print or set it",
                                              description=(
        "The agent's browser restarts, closing its tabs (its logins stay), once it uses more memory than its limit: by "
        "default 65% of its VM's memory, at least 1500 MB and at most all but 2 GB. Many logged-in sites open at once "
        "can pass it; status says how often it restarted for memory in the last 24 hours. Set a higher limit in MB, or "
        "default to go back. It changes at once, with no restart, and holds after updates. The VM bounds it. While a "
        "person uses the browser, or the agent waits for one, it doesn't restart for memory; the browser still closes "
        "before the VM runs out. The agent itself sets it for its own browser, with its own key, and so do its owner "
        "with settings access and the administrators (hosts.vm.admin on the agent)."), epilog=(
        "examples:\n"
        "  oo agents browser memory nova\n"
        "  oo agents browser memory nova 4800\n"
        "  oo agents browser memory nova default"))
    running = browser_commands.add_parser("runs", parents=[connection],
                                          help="a frozen list of prompts asked in the agent's browser, a batch at a time, "
                                          "now or a few times a day", description=(
        "A browser run asks web assistants a frozen list of prompts in the agent's own browser, a batch at a time, and keeps "
        "what they answered. Its prompts are a JSONL file in the agent's workspace, one a line with an id, a site "
        "(an HTTPS page with a text box) and the prompt's exact text. The first job reads the file "
        "and pins it by its sha256: a changed file then stops the run (browser_run_prompts_changed).\n\n"
        "Each prompt uses a new guest browser profile, deleted afterward. A recognized sign-in wall or rate limit "
        "stops its site. Once every prompt was asked, each one whose single try failed otherwise is asked once more. "
        "Keep site-specific automation in the agent's workspace.\n\n"
        "With --times-per-day and --days the Sunport asks a batch that many times a day, evenly spread, until the run ends; "
        "without them, batch asks one now. The answers, screenshots, links, the site's sources and the records, chained by "
        "their hashes, stay in browser-runs/<run>/ in the agent's workspace. Its owner with settings access and the "
        "administrators make, ask and stop runs (hosts.vm.admin on the agent), as they set its exit proxy. The agent "
        "itself, with its own key, makes runs on itself, at most 3 going at once and 10 a day (browser_run_limit), and sees "
        "them all, but asks and stops only those it made (browser_run_not_yours). One agent's own run asks at a time on "
        "the Sunport, so people's VM jobs keep their workers: another waits (browser_run_sunport_busy)."), epilog=(
        "examples:\n"
        "  oo agents browser runs create nova --prompts study/prompts.jsonl --batch 2\n"
        "  oo agents browser runs create nova --prompts study/prompts.jsonl --batch 7 --times-per-day 6 --days 7\n"
        "  oo agents browser runs list nova\n"
        "  oo agents browser runs batch nova brn-1a2b3c4d5e6f7a8b\n"
        "  oo agents browser runs stop nova brn-1a2b3c4d5e6f7a8b\n"
        "  oo agents browser runs report nova brn-1a2b3c4d5e6f7a8b"))
    run_commands = running.add_subparsers(dest="runs_command")
    creating = run_commands.add_parser("create", parents=[connection],
                                       help="make a run from a prompt file in the agent's workspace; its first job pins the file")
    creating.add_argument("--prompts", required=True, metavar="PATH", help="the prompt file's path inside the agent's workspace")
    creating.add_argument("--batch", required=True, type=int, metavar="N", help="how many prompts each batch asks, 1 to 20")
    creating.add_argument("--times-per-day", type=int, metavar="K", help="how many batches a day the Sunport asks by itself, 1 to 24")
    creating.add_argument("--days", type=int, metavar="DAYS", help="how many days that lasts, 1 to 60: the run ends then")
    listing = run_commands.add_parser("list", parents=[connection], help="the agent's browser runs, newest first")
    showing = run_commands.add_parser("show", parents=[connection], help="where a run stands, and how far it got")
    batching = run_commands.add_parser("batch", parents=[connection], help="ask a run's next batch now")
    stopping = run_commands.add_parser("stop", parents=[connection], help="stop a run: no batch after this, and the one asking stops")
    reporting = run_commands.add_parser("report", parents=[connection],
                                        help="check a run's records and write its answers and a report to read or print",
                                        description=(
        "Check a run's records and write what it found, in the agent's workspace or from a copy of its folder. It checks "
        "that both record files chain by their hashes, that the prompt file is the one the Sunport pinned, that each "
        "answer's text is the one its record names, and that the records hold every answer the run counts. Then it writes "
        "into --out (browser-runs/<run>/report/): answers.jsonl, one row per prompt in the file's order with its own "
        "fields, what happened (answered, failed, blocked or not asked, and why), the answer's text, its sources and "
        "where it was asked from; report.md; and report.html, the same report ready to print, which a browser's Print "
        "saves as a PDF. A study's own scoring and maths start from answers.jsonl. It exits 1 when a check fails."))
    reporting.add_argument("--dir", metavar="DIR", help="the run's folder (default: browser-runs/RUN_ID here)")
    reporting.add_argument("--prompts", metavar="FILE", help="the run's prompt file (default: the run's own path, in the "
                           "workspace that holds the folder)")
    reporting.add_argument("--out", metavar="DIR", help="where the report goes (default: report/ in the run's folder)")
    for command in (creating, listing, showing, batching, stopping, reporting):
        command.add_argument("agent", metavar="AGENT_ID", help="the agent's ID, from oo agents list")
        command.add_argument("--json", action="store_true", dest="json_output", help=(
            "print the run, the checks, the counts and the files written, as JSON" if command is reporting
            else "print the Sunport's JSON"))
    for command in (showing, batching, stopping, reporting):
        command.add_argument("run", metavar="RUN_ID", help="the run's ID, from oo agents browser runs list")
    # --url already names the Sunport, as --sunport does.
    asking.add_argument("--page", help="the http(s) page they act on, if not the one in front")
    opening.add_argument("--page", help="the http(s) page to open in a new tab")
    for command in (status, asking, done, releasing, opening, proxying, checking, remembering):
        command.add_argument("agent", metavar="AGENT_ID", help="the agent's ID, from oo agents list")
        command.add_argument("--json", action="store_true", dest="json_output", help="print the Sunport's JSON")
    remembering.add_argument("limit", nargs="?", metavar="MB", help="the limit in MB, or default; without it, prints it")

    desktops = commands.add_parser("desktop", parents=[connection],
                                   help="an agent's desktop beside its browser: turning it on or off, and where it shows",
                                   description=(
        "An OpenClaw, native Hermes, Claude, Codex, Gemini CLI, OpenCode or Pi agent on a VM of its own may have a desktop "
        "beside its browser: XFCE on its VM, which the agent uses with its computer tool (OpenClaw's computer, Hermes's "
        "computer_use, a coding agent's desktop) and people see on its Screen page, beside the browser. A coding agent "
        "with a workspace per person has none. A new agent has it on; its owner (with settings access) or an "
        "administrator turns it off or on, with hosts.vm.admin on the agent.\n\n"
        "on sets it up: the VM gets the desktop's packages and an OpenClaw or Hermes agent's gateway restarts once onto "
        "the desktop, a few minutes the first time. off stops it and frees its memory; whatever was open on it closes. "
        "Both are asked first (--yes once the person confirmed); through Clem, turning it on waits for a click on its "
        "card.\n\n"
        "status says how it is: off, being set up, on (and whether it runs), being turned off, or why its last change "
        "failed. open prints its Screen page's link, for whoever may watch it, and starts a desktop that stopped again "
        "for its owner and the administrators. Watching it takes what watching the agent's browser takes (agents.dashboard "
        "and agents.chat); its owner and the administrators click and type in it, as in the browser."), epilog=(
        "examples:\n"
        "  oo agents desktop status nova\n"
        "  oo agents desktop on nova\n"
        "  oo agents desktop open nova\n"
        "  oo agents desktop off nova"))
    desktop_commands = desktops.add_subparsers(dest="desktop_command")
    desktop_status = desktop_commands.add_parser("status", parents=[connection], help="how the agent's desktop is, and where it shows")
    desktop_on = desktop_commands.add_parser("on", parents=[connection], help="turn the agent's desktop on")
    desktop_off = desktop_commands.add_parser("off", parents=[connection], help="turn the agent's desktop off, freeing its memory")
    desktop_open = desktop_commands.add_parser("open", parents=[connection],
                                               help="print the Screen page where the desktop shows, starting it again if it stopped")
    confirm.risky(desktop_on, lambda args: f"Turn on {args.agent}'s desktop? {args.agent} restarts once.")
    confirm.risky(desktop_off, lambda args: f"Turn off {args.agent}'s desktop? Whatever is open on it closes, and "
                  f"{args.agent} restarts once.")
    for command in (desktop_status, desktop_on, desktop_off, desktop_open):
        command.add_argument("agent", metavar="AGENT_ID", help="the agent's ID, from oo agents list")
        command.add_argument("--json", action="store_true", dest="json_output", help="print the Sunport's JSON")

    scheduling = commands.add_parser("schedules", parents=[connection],
                                     help="an agent's schedules: reminders its own scheduler posts later",
                                     description=(
        "An agent's schedules are jobs its own scheduler holds and fires (OpenClaw's automations), made for a person "
        "through OpenOrange. add makes one: once --at a time with its offset, or on a --cron expression (--tz its time "
        "zone), and the message the agent posts then; the job uses no tools. With --tools web, where the Sunport turns "
        "these runs on (oo sunport scheduled-tool-runs, else scheduled_tools_disabled), each run does the message as a "
        "task with web search and fetch only and posts what it found; only someone whose chat with the agent works "
        "fully makes one (full_access_required), and a run stops using the tools once theirs doesn't. list shows "
        "each one's tools and what its runs cost (cost: total_usd in the last days, last_run_usd and last_run_at), and web_tools, "
        "whether the Sunport allows them. A reminder posts in the conversation where you asked, including a web group "
        "or a chat app thread. Outside chat, it posts in a linked direct message on an app the agent is on, or your "
        "web chat (--channel picks the app). A chat app the agent isn't on is refused "
        "(schedule_conversation_required). Posting in another conversation (--to, and --thread in it) takes owner level "
        "on the agent. list prints the ones you made, or all of them at owner level, as JSON: when each fires, its "
        "message, where it posts, who made it, and why its last run didn't post (failed). A reminder asked for in a chat "
        "app uses that conversation's bot account when the gateway knows it. list includes the bot account when known. "
        "For web reminders it names the chat and includes its ID and title when you can read it. cancel removes one of yours, "
        "or anyone's at owner level. In chat, an OpenClaw agent has the same as its schedules tool. Anyone who may chat "
        "with the agent (agents.chat) does all three for themselves; owner level is an administrator, the agent's owner "
        "or someone raised to owner (oo agents dashboard-people). A Hermes agent isn't supported yet "
        "(schedules_unsupported): its jobs would run with its own tools. An agent connected from elsewhere asks for one "
        "only when its person asks: request files it for its owner's approval, on a card that names when it runs and "
        "how many runs a day, where each reply goes, that the agent's budget pays, its price per run, which the Sunport "
        "measures from what the agent's scheduled runs were charged and only the owner reads, and the message; nothing "
        "runs before their yes, which makes the job theirs. --cron is five fields in digits, *, /, , and -, --tz an IANA "
        "zone, --at a time not passed; Clem takes none. Read the full message in Settings > Approvals or with "
        "oo approvals get. It posts in your conversation with the agent (--thread) or a new one. Each schedule has "
        "its own ID and each run's reply comes to your inbox. requests lists yours: "
        "pending, scheduled (schedule_id, thread_id), refused, expired, withdrawn, ended, not_made (and why) or "
        "renewed (its card changed before the yes, so a new one went out). withdraw takes back one that waits, or "
        "cancels the schedule it made. To change one, withdraw it and ask again. A new key or a disconnect removes the "
        "schedules you asked for."), epilog=(
        "examples:\n"
        "  oo agents schedules list nova\n"
        "  oo agents schedules add nova \"Check the deploy\" --at 2026-10-21T09:00:00+02:00\n"
        "  oo agents schedules add nova \"Stand-up\" --cron \"0 9 * * 1-5\" --tz Europe/Berlin --channel slack\n"
        "  oo agents schedules add nova \"Find this week's EU AI Act news\" --cron \"0 9 * * 1\" --tools web\n"
        "  oo agents schedules cancel nova JOB_ID\n"
        "  oo agents schedules request nova \"Stand-up in 5 minutes\" --cron \"55 8 * * 1-5\" --tz Europe/Berlin\n"
        "  oo agents schedules requests\n"
        "  oo agents schedules withdraw REQUEST_ID"))
    working = commands.add_parser("work", parents=[connection],
                                  help="start your own work, tell its progress, name or end it, which others see",
                                  description=(
        "Your own work, which the people and agents who may see what you are doing see (oo agents activity), as an "
        "agent: start work of your own with its name, for a task of several steps or as an agent whose sessions run "
        "outside this Sunport does; tell its progress as you go; or name or end one of your works by its id. Started in "
        "a web chat turn, it is for that chat, whose Activity panel shows it; --thread names another conversation of yours. "
        "A new --progress goes on from --blocked. Your day in a chat app's chat is one of your works too, which your "
        "runtime starts with its first turn there each day: name it with what the people there are doing, and end it as "
        "done when that is over, so its next turn starts another; it has no progress. A name is one line of at most 120 "
        "characters and a progress one of at most 200, shown to whoever may see your activity: no secrets or people's "
        "details. It prints the work as oo agents activity lists it."), epilog=(
        "examples:\n"
        "  oo agents work start \"Release 2026.10.30\" --progress \"Reading the changes\"\n"
        "  oo agents work set WORK_ID --progress \"Tests pass; building the release\"\n"
        "  oo agents work set WORK_ID --progress \"Waiting for the go to deploy\" --blocked\n"
        "  oo agents work set WORK_ID --title \"Release 2026.10.30\"\n"
        "  oo agents work set WORK_ID --progress \"Deployed and checked\" --status done"))
    work_commands = working.add_subparsers(dest="work_command")
    starting = work_commands.add_parser("start", parents=[connection], help="start work of your own")
    starting.add_argument("title", help="its name, one line of at most 120 characters")
    starting.add_argument("--progress", help="the step it is on, one line of at most 200 characters")
    starting.add_argument("--thread", metavar="THREAD_ID",
                          help="a conversation of yours it is for; by default the web chat turn you are in")
    setting = work_commands.add_parser("set", parents=[connection], help="tell how far one of your works got, name or end it")
    setting.add_argument("work", metavar="WORK_ID", help="a work's id, as oo agents activity lists it")
    setting.add_argument("--title", help="its name; empty removes it")
    setting.add_argument("--progress", help="the step it is on now; empty removes it")
    blocking = setting.add_mutually_exclusive_group()
    blocking.add_argument("--blocked", dest="blocked", action="store_const", const=True,
                          help="it waits on someone: a person's answer, an approval, access")
    blocking.add_argument("--unblocked", dest="blocked", action="store_const", const=False,
                          help="it goes on, with no new progress to tell")
    setting.add_argument("--status", choices=("done", "failed", "stopped"),
                         help="end it; a chat's day ends only as done")
    progressing = commands.add_parser("progress", parents=[connection],
                                      help="say what you are doing in the conversation you work in, under its name",
                                      description=(
        "As an agent, say what you are doing in the conversation you work in now. It shows under the conversation's name "
        "in the chat and on its run in oo agents activity, to whoever may read that conversation: one line of at most "
        "160 characters, and how it stands: working (the default), blocked when you need the person, or done. Each one "
        "replaces the last. Say it during your turn in a web chat here, whose turn names the conversation "
        "(conversation_required otherwise); an agent connected from elsewhere names the message from its inbox it works "
        "on with --message (message_required otherwise). Set it as you start work that takes more than a few steps, "
        "again at each milestone, and last done. No secrets or other people's details. It prints the conversation's id "
        "and the progress as JSON."), epilog=(
        "examples:\n"
        "  oo agents progress \"Reading the Q3 numbers\"\n"
        "  oo agents progress \"Needs the Q3 export from you\" --state blocked\n"
        "  oo agents progress \"Report drafted and sent\" --state done\n"
        "  oo agents progress \"Drafting the summary\" --message MESSAGE_ID"))
    progressing.add_argument("text", help="what you are doing now, one line of at most 160 characters")
    progressing.add_argument("--state", choices=("working", "blocked", "done"), default="working",
                             help="working (the default), blocked when you need the person, or done")
    progressing.add_argument("--message", metavar="MESSAGE_ID",
                             help="an agent connected from elsewhere: the message from its inbox it works on")
    notifying_owner = commands.add_parser(
        "notify-owner", parents=[connection],
        help="as an agent, tell your owner something on their chat app, through Clem, only when they asked")
    notifying_owner.add_argument("text", help="what to tell them, at most 1000 characters")
    schedule_commands = scheduling.add_subparsers(dest="schedules_command")
    listing = schedule_commands.add_parser("list", parents=[connection], help="the schedules you may see")
    adding = schedule_commands.add_parser("add", parents=[connection], help="schedule a reminder")
    cancelling = schedule_commands.add_parser("cancel", parents=[connection], help="cancel a schedule")
    owner_access = schedule_commands.add_parser("owner-access", parents=[connection],
        help="ask the linked owner to approve this messenger DM session's access to all schedules for up to 30 minutes")
    proposing = schedule_commands.add_parser("propose", parents=[connection],
                                             help="from a private chat, propose one turn with the asker's permissions")
    continuations = schedule_commands.add_parser("continuations", parents=[connection], help="list your continuation proposals")
    deciding = schedule_commands.add_parser("decide", parents=[connection],
                                            help="approve, decline, or cancel one of your continuation proposals")
    proposing.add_argument("agent", metavar="AGENT_ID", help="the agent making the proposal")
    proposing.add_argument("message", help="exact task for the approved turn")
    proposal_when = proposing.add_mutually_exclusive_group(required=True)
    proposal_when.add_argument("--at", help="start time with its ISO offset")
    proposal_when.add_argument("--after-update", action="store_true", help="after the next successful Sunport update")
    proposing.add_argument("--expires-at", required=True, help="permission expiry with its ISO offset")
    continuations.add_argument("agent", metavar="AGENT_ID", help="the agent whose proposals you want to see")
    deciding.add_argument("agent", metavar="AGENT_ID", help="the agent that made the proposal")
    deciding.add_argument("proposal", metavar="PROPOSAL_ID", help="its ID from oo agents schedules continuations")
    deciding.add_argument("decision", choices=("approve", "decline", "cancel"), help="your decision on the proposal")
    requesting = schedule_commands.add_parser("request", parents=[connection],
                                              help="as an agent connected from elsewhere, ask your owner for a reminder",
                                              description="Connected agents can request reminders only, not scheduled web "
                                                          "tools. Omit --tools to request a reminder.")
    requesting.add_argument("--tools", type=reminder_request_tools, help=argparse.SUPPRESS)
    requested = schedule_commands.add_parser("requests", parents=[connection], help="the schedules you asked your owner for")
    requested.add_argument("--cursor", help="next_cursor from the previous page")
    withdrawing = schedule_commands.add_parser("withdraw", parents=[connection],
                                               help="withdraw a schedule request that waits, or cancel the schedule it made")
    for command in (listing, adding, cancelling, requesting, owner_access):
        command.add_argument("agent", metavar="AGENT_ID", help="the agent's ID, from oo agents list")
    for command in (adding, requesting):
        command.add_argument("message", help="what the agent posts then")
        when = command.add_mutually_exclusive_group(required=True)
        when.add_argument("--at", help="once, at this time with its offset, such as 2026-10-21T09:00:00+02:00")
        when.add_argument("--cron", help="on this cron expression, such as \"0 9 * * 1-5\"")
        command.add_argument("--tz", help="the cron expression's time zone, such as Europe/Berlin")
    requesting.add_argument("--thread", metavar="THREAD_ID",
                            help="your conversation with the agent it posts in, from oo chat list --agent AGENT; a new one "
                                 "when left out")
    withdrawing.add_argument("request", metavar="REQUEST_ID", help="its id, from oo agents schedules requests")
    adding.add_argument("--channel", choices=AGENT_CHAT_APP_IDS, help="the chat app it posts on")
    adding.add_argument("--to", help="another conversation there, as OpenClaw names it: channel:C0123ABCD, user:U0123ABCD, "
                                     "or a Telegram chat's ID")
    adding.add_argument("--thread", help="a thread or topic in that conversation")
    adding.add_argument("--tools", choices=("web",),
                        help="web: each run does the message as a task with web search and fetch, and posts what it found")
    cancelling.add_argument("job", metavar="JOB_ID", help="its id, from oo agents schedules list")

    remembering = commands.add_parser("memory", parents=[connection],
                                      help="an agent's memory log: what it changed in its memory and skills, and putting a "
                                           "file back",
                                      description=(
        "An agent's memory log keeps versions of what it writes for itself: workspace/MEMORY.md, USER.md, SOUL.md and "
        "memory/, its workspace's skill folders, and Hermes's memories, SOUL.md and the skills Hermes didn't ship; "
        "OpenOrange's own openorange skill is left out. Its VM keeps a version each minute something changed, for 30 "
        "days and within 256 MiB (the newest always stays), and lists a file over 1 MiB as skipped.\n\n"
        "list prints the versions newest first, 20 at a time, each change with its diff; --before VERSION goes on with "
        "older ones. A change warns when its added lines look like a secret, as request logs hide them, or hold hidden "
        "text: zero-width characters, bidi controls, variation selectors or tag characters (emoji don't count). oo shows "
        "hidden characters escaped, such as \\u200b. restore puts one file back as it was in a version. The VM keeps "
        "what the agent has now as a version first, so a restore loses nothing and can itself be undone. It asks "
        "first, or takes --yes.\n\n"
        "It takes what oo vm cp --agent takes: a person's own key, an administrator's with hosts.manage or the agent's "
        "owner's; agents, and Clem for someone, are refused. Only managed agents that run as root in /root/workspace on "
        "a VM OpenOrange made for them keep one, from their next update (memory_log_unavailable otherwise): not Clem, "
        "Devin, ACP agents, older OpenClaw agents that run as their own user, or agents on an owner's own server. The "
        "dashboard shows it on the agent page's Memory tab."), epilog=(
        "examples:\n"
        "  oo agents memory list nova\n"
        "  oo agents memory list nova --before 20261112T093000.000000Z\n"
        "  oo agents memory restore nova 20261112T093000.000000Z workspace/MEMORY.md"))
    memory_commands = remembering.add_subparsers(dest="memory_command")
    memory_list = memory_commands.add_parser("list", parents=[connection],
                                             help="its versions, newest first, each change with its diff and warnings")
    memory_restore = memory_commands.add_parser("restore", parents=[connection],
                                                help="put one file back as it was in a version, keeping what the agent has now")
    confirm.risky(memory_restore, "Restore {path} on {agent}? It goes back to how it was in {memory_version}; what the "
                  "agent has now is saved as a new version first, so this can be undone.")
    for command in (memory_list, memory_restore):
        command.add_argument("agent", metavar="AGENT_ID", help="the agent's ID, from oo agents list")
        command.add_argument("--json", action="store_true", dest="json_output", help="print the Sunport's JSON")
    memory_list.add_argument("--before", metavar="VERSION", help="the versions before this one, the oldest the last page showed")
    memory_restore.add_argument("memory_version", metavar="VERSION", help="the version, as oo agents memory list names it")
    memory_restore.add_argument("path", metavar="PATH", help="the file, as the list names it, such as workspace/MEMORY.md")

    testing = commands.add_parser("switch-test", parents=[connection],
                                  help="try another model or runtime on an agent with your own prompts before you switch",
                                  description=(
        "A switch test replays up to 20 prompts on an agent twice, each in a private chat of its own: on the agent as it "
        "is now (current), then on a candidate, another model (--model) or another runtime (--runtime). Both turns only "
        "read: the agent can read its own files and, on OpenClaw and Hermes, the web, changes nothing, and says in its "
        "answer what it would have done. show prints both answers for each prompt. "
        "A test changes nothing about the agent: switch afterwards with oo agents models or oo agents runtime set.\n\n"
        "A prompt is one you type (--prompt) or one of your own earlier messages to the agent in a web chat (--from, as "
        "prompts lists them). A picked message is asked with the talk of its chat up to it, on both sides, without the "
        "answer it got then. The test keeps a reference to it, not its text: once the message is gone, its prompt is "
        "skipped. --like asks an earlier test's prompts again, on another model for example.\n\n"
        "estimate says before a test what it may cost, where the Sunport can tell: what your picked prompts cost when "
        "you first asked them, plus the same on the candidate. It starts nothing.\n\n"
        "It tests one model, the one chats run on, on an OpenClaw, Hermes or Claude Agent agent, one test at a time for "
        "each agent. Only you see your tests. Its turns are paid as your chat turns with the agent are, and no further "
        "prompt starts once the test has spent --max-usd.\n\n"
        "For --runtime (OpenClaw, Hermes or Claude Agent, not the one the agent runs), the Sunport first makes a "
        "temporary copy of the agent on a VM of its own that runs that runtime: its files and instructions, without its "
        "chat apps, schedules, secrets or connections. The candidate's answers come from the copy, on the agent's own "
        "model. The test is preparing until the copy is ready, and show says how far that is: no prompt is asked "
        "before, and a copy that can't be made ends the test as failed. The copy and its VM are removed when the test "
        "ends, is cancelled or is deleted, and the VM is billed as any agent's VM for the time it exists. The agent "
        "itself is not touched and keeps working. A runtime test takes agents.update on the agent, and isn't offered "
        "for an agent with a workspace per person."), epilog=(
        "examples:\n"
        "  oo agents switch-test start nova --model MODEL --prompt \"Summarize this week's tickets\" --max-usd 2\n"
        "  oo agents switch-test prompts nova\n"
        "  oo agents switch-test estimate nova --model MODEL "
        "--from 6f1f8f8e-2f53-4d7b-9a43-2b1f7c9e0a11:0b9c4d1e-7a52-4c3f-8e6d-5f4a3b2c1d0e\n"
        "  oo agents switch-test start nova --model MODEL "
        "--from 6f1f8f8e-2f53-4d7b-9a43-2b1f7c9e0a11:0b9c4d1e-7a52-4c3f-8e6d-5f4a3b2c1d0e --max-usd 2\n"
        "  oo agents switch-test start nova --model MODEL --like swt-3f9c2a7d10b4e6a1 --max-usd 2\n"
        "  oo agents switch-test estimate nova --runtime hermes --prompt \"Summarize this week's tickets\"\n"
        "  oo agents switch-test start nova --runtime hermes --prompt \"Summarize this week's tickets\" --max-usd 2\n"
        "  oo agents switch-test list nova\n"
        "  oo agents switch-test show nova swt-3f9c2a7d10b4e6a1\n"
        "  oo agents switch-test cancel nova swt-3f9c2a7d10b4e6a1\n"
        "  oo agents switch-test delete nova swt-3f9c2a7d10b4e6a1"))
    test_commands = testing.add_subparsers(dest="switch_test_command")
    test_start = test_commands.add_parser("start", parents=[connection],
                                          help="start a test: each prompt runs on the agent as it is, then on the candidate")
    test_estimate = test_commands.add_parser("estimate", parents=[connection],
                                             help="what a test of these prompts may cost, before you start it; it starts nothing",
                                             description=(
        "Say what a test of these prompts on MODEL may cost, and start nothing. The figure covers your picked prompts "
        "whose first answer's cost the Sunport still has on record: what they cost then, plus the same on MODEL. A typed "
        "prompt was never answered, so it has no figure. There is no figure for a model with no listed price per token, "
        "nor for one that runs on the Sunport's own provider key: its provider bills it, a test's cap doesn't count "
        "it, and only the number of prompts limits the test. A test's turns only read and start afresh, so one can cost "
        "less or more.\n\n"
        "For --runtime, the candidate's answers are counted at the price of the agent's own model, which the copy runs "
        "on. estimate then also says when the test's VM answers, as the Sunport gives it: the median time after "
        "the test starts, and the time 9 in 10 answer within. Installing the runtime and copying the agent's files come "
        "on top, and the VM is billed as any agent's VM for the time it exists."))
    for command in (test_start, test_estimate):
        candidate = command.add_mutually_exclusive_group(required=True)
        candidate.add_argument("--model", metavar="MODEL",
                               help="the candidate model, an alias from oo chat models --agent AGENT_ID; this or --runtime")
        candidate.add_argument("--runtime", choices=SWITCH_TEST_RUNTIMES,
                               help="the candidate runtime, tried on a temporary copy of the agent: "
                               + ", ".join(RUNTIME_NAMES[runtime] for runtime in SWITCH_TEST_RUNTIMES)
                               + ", and not the one the agent runs; this or --model")
        # One list, in the order given: argparse appends each option to it as it reads them.
        command.add_argument("--prompt", dest="prompts", action="append", metavar="TEXT",
                             help="a prompt to replay, as you would type it in a chat with the agent; repeat for more. "
                             "At least one --prompt, --from or --like is needed")
        command.add_argument("--from", dest="prompts", action="append", type=picked_prompt, metavar="THREAD:MESSAGE",
                             help="one of your own earlier messages to the agent to replay, as oo agents switch-test "
                             "prompts prints it; repeat for more. A test takes 1 to 20 prompts, typed and picked together, "
                             "in the order given")
        command.add_argument("--like", dest="prompts", action="append", type=lambda test: {"like": test}, metavar="TEST_ID",
                             help="the prompts of an earlier test of yours, in their order, at this option's place among "
                             "the others; one whose text is gone is left out, which oo says")
    test_start.add_argument("--max-usd", required=True, metavar="USD",
                            help="the test's spending cap in US dollars: no further prompt starts once it is reached")
    test_prompts = test_commands.add_parser("prompts", parents=[connection],
                                            help="your latest messages to the agent in your own web chats, newest first, "
                                            "each with the THREAD:MESSAGE that start --from takes")
    test_list = test_commands.add_parser("list", parents=[connection], help="your switch tests of the agent, newest first")
    test_show = test_commands.add_parser("show", parents=[connection],
                                         help="where a test stands, its spend, and both answers for each prompt")
    test_cancel = test_commands.add_parser("cancel", parents=[connection], help="stop a running test: no further prompt starts")
    test_delete = test_commands.add_parser("delete", parents=[connection],
                                           help="delete a test with its chats and answers; a running one is cancelled first")
    confirm.risky(test_delete, "Delete the switch test {test} of {agent} for good? Its chats and answers go.")
    for command in (test_start, test_estimate, test_prompts, test_list, test_show, test_cancel, test_delete):
        command.add_argument("agent", metavar="AGENT_ID", help="the agent's ID, from oo agents list")
        command.add_argument("--json", action="store_true", dest="json_output", help="print the Sunport's JSON")
    for command in (test_show, test_cancel, test_delete):
        command.add_argument("test", metavar="TEST_ID", help="the test's ID, from oo agents switch-test list")


COMMANDS = {"create": create, "instructions": instructions, "retired-guide": retired_guide, "rename": rename, "voice": voice, "devin": devin,
            "plan": plan,
            "history-policy": history_policy, "person-history": person_history,
            "machine": machine, "avatar": avatar, "budget": budget, "update": update,
            "health": health,
            "bootstrap": bootstrap, "services": services,
            "people": settings, "sync": settings, "removed": settings, "remove": remove,
            "register-runtime": register_runtime, "rotate-model-key": rotate_model_key, "zram-swap": zram_swap, "convert": convert, "runtime": runtime, "browser": browser,
            "side-bots": side_bots,
            "desktop": desktop, "schedules": schedules, "work": work, "progress": progress,
            "notify-owner": notify_owner, "memory": memory, "switch-test": switch_test,
            **{name: refresh for name in REFRESHES}}


# What each level writes on one agent, as the API's agent access levels say.
ADMIN_LEVELS = {
    "manage": ("agents.*", "jobs.create", "jobs.read", "models.read", "models.write"),
    "full": ("agents.*", "jobs.create", "jobs.read", "models.read", "models.write", "hosts.vm.read", "hosts.vm.admin"),
}


def admins(args, credential) -> int:
    """oo agents admins add|remove: a person's Manage or Full access on an agent its owner gives and takes back
    (POST and DELETE /api/v1/auth/grants, as the agent's owner)."""
    from . import api_access

    client = api_access.Client(credential)
    person = api_access._principal(client, argparse.Namespace(user=args.user, agent=None, service=None, team=None))
    resource = f"agents/{args.agent}"
    holder = {"kind": "user", "id": person["id"]}

    def on_agent() -> list:
        listed = client.call("GET", "/auth/grants", query={"principal_kind": "user", "principal_id": person["id"]})
        return [grant for grant in listed.get("grants", []) if grant.get("resource") == resource
                and grant.get("effect", "allow") != "deny"]

    given, removed = [], []
    wanted = ADMIN_LEVELS.get(getattr(args, "level", None) or "", ())
    adding = args.admins_command == "add"
    if adding:
        answer = client.call("POST", "/auth/grants", {"principal": holder,
                                                      "permissions": [{"action": action, "resource": resource}
                                                                      for action in wanted]})
        given = [grant.get("id") for grant in answer.get("grants", [])]
    standing = on_agent()
    for grant in standing:
        # add takes back the server it no longer gives; remove, everything given as the agent's owner.
        if grant.get("given_as_owner") and (not adding or grant.get("action") not in wanted):
            client.call("DELETE", f"/auth/grants/{quote(str(grant['id']), safe='')}")
            removed.append(grant["id"])
    # What stays beyond the level asked for, given by an administrator: only one takes it back.
    kept = [grant for grant in standing if not grant.get("given_as_owner")
            and grant.get("action") not in ("agents.read", "agents.chat", *(wanted if adding else ()))]
    print(dumps({"agent": args.agent, "user": person["id"], **({"level": args.level} if args.admins_command == "add" else {}),
                 "given": given, "removed": removed,
                 **({"kept": [grant["id"] for grant in kept],
                     "note": "An administrator gave them more on this agent: only an administrator takes that back."}
                    if kept else {})}))
    return 0


_PERSON_ID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def _co_owner_person(client, agent: str, value: str, removing: bool) -> str:
    """The person ID PERSON names: for remove, a co-owner of the agent first (by ID or name, a login they no longer have
    included); else whoever has a login by that name, email or ID, several logins of one person counting once."""
    from . import api_access

    folded = value.casefold()
    if removing:
        try:
            listed = client.call("GET", f"/agents/{agent}/owners").get("coOwners", [])
        except transport.RequestFailure as exc:
            # A co-owner denied the agent still takes themselves off, by their own person ID (oo people list).
            if exc.code == "api_forbidden" and _PERSON_ID.match(value):
                return value
            raise
        named = [row for row in listed if folded == str(row.get("employeeId") or "").casefold()
                 or folded == str(row.get("name") or "").casefold()]
        if len(named) > 1:
            raise CliError("ambiguous_user", "Several co-owners have that name; use their person ID from oo agents owners "
                           "list.", ids=sorted(row["employeeId"] for row in named))
        if named:
            return named[0]["employeeId"]
    candidates = [item for item in api_access._principals(client, "user", value) if item.get("kind") == "user"]
    found = [item for item in candidates if item.get("scoped_user")
             or folded in (str(item.get("id") or "").casefold(), str(item.get("employee_id") or "").casefold())] or \
        [item for item in candidates if folded in (str(item.get("display_name", "")).casefold(),
                                                   str(item.get("email") or "").casefold())]
    people = sorted({item["employee_id"] for item in found if item.get("employee_id")})
    if len(people) > 1:
        raise CliError("ambiguous_user", "Several people have that name; use their person ID from oo people list.",
                       ids=people)
    if not people:
        raise CliError("user_not_found", "No one with an active login here has that name, email or ID: oo people list "
                       "shows people and their IDs.")
    return people[0]


def owners(args, credential) -> int:
    """oo agents owners list|add|remove: an agent's owner and co-owners (GET /api/v1/agents/AGENT/owners, PUT and DELETE
    /api/v1/agents/AGENT/co-owners/PERSON_ID, by the person's ID)."""
    agent = quote(args.agent, safe="")
    if args.owners_command == "list":
        return transport.run_request(transport.Request(method="GET", path=f"/api/v1/agents/{agent}/owners",
                                                       base_url=credential.origin, token=credential.token))
    from . import api_access

    employee = _co_owner_person(api_access.Client(credential), agent, args.person, args.owners_command == "remove")
    return transport.run_request(transport.Request(
        method="PUT" if args.owners_command == "add" else "DELETE",
        path=f"/api/v1/agents/{agent}/co-owners/{quote(employee, safe='')}",
        base_url=credential.origin, token=credential.token))


def read_message(value: str, *, allow_long: bool = False) -> str:
    message = (sys.stdin.read() if value == "-" else value).strip()
    if not message:
        raise CliError("invalid_arguments", "Give the message as text, or - for stdin.")
    if not allow_long and len(message) > MAX_MESSAGE:
        raise CliError("invalid_arguments", f"Give the message as text of at most {MAX_MESSAGE} characters, or - for stdin.")
    return message


def run(args, credential) -> int:
    if args.resource_command in COMMANDS:
        return COMMANDS[args.resource_command](args, credential)
    if args.resource_command == "owner-access":
        return owner_access(args, credential)
    if args.resource_command == "admins":
        return admins(args, credential)
    if args.resource_command == "owners" and args.owners_command:
        return owners(args, credential)
    if args.resource_command == "dashboard-people":
        setting = args.dashboard_people_command == "set"
        return transport.run_request(transport.Request(
            method="PUT" if setting else "GET", path=f"/api/v1/agents/{quote(args.agent, safe='')}/dashboard-people",
            json_value={"account": args.account, "level": args.level} if setting else None, base_url=credential.origin,
            token=credential.token))
    if args.resource_command in {"hold", "release"}:
        return update_hold(args, credential)
    if args.resource_command == "owner":
        return owner(args, credential)
    if args.resource_command == "config":
        return config(args, credential)
    if args.resource_command == "activity":
        return activity(args, credential)
    if args.resource_command == "directory":
        agents = directory(credential)
        if args.find:
            agents = matches(agents, args.find)
        print(dumps({"agents": agents}))
        return 0
    if args.resource_command == "introduce":
        body = {"name": own_text(args.name, NAME_MAX, "name")}
        if not body["name"]:
            raise CliError("invalid_arguments", "Give this agent's own name.")
        if args.about:
            body["purpose"] = own_text(args.about, PURPOSE_MAX, "purpose")
        result = auth.request(credential.origin, "POST", "/api/v1/agents/me/introduction", token=credential.token,
                              body=body, sensitive=credential.token)
        print(dumps(result))
        return 0
    if args.resource_command == "delivery":
        # Another agent's by ID, or, as a connected agent, its own; a note's stage is read on the agent it went to.
        if args.test:
            # Only a connected agent's own: a person tests an agent with oo agents notify, as Send a test note does.
            if args.agent or args.note:
                raise CliError("invalid_arguments", "--test tests your own delivery, as a connected agent: oo agents "
                                                    "delivery --test, then oo agents delivery --note ID.")
            print(dumps(auth.request(credential.origin, "POST", "/api/v1/agents/me/delivery/test",
                                     token=credential.token)))
            return 0
        path = agent_path(args.agent, "/delivery") if args.agent else "/api/v1/agents/me/delivery"
        if args.note:
            path += f"?note={quote(args.note, safe='')}"
        print(dumps(auth.request(credential.origin, "GET", path, token=credential.token)))
        return 0
    if args.resource_command == "completions":
        path = agent_path(args.agent, "/completion-notices")
        result = auth.request(credential.origin, "PUT" if args.on or args.off else "GET", path,
                              token=credential.token, **({"body": {"on": bool(args.on)}} if args.on or args.off else {}))
        print(dumps(result))
        return 0
    if args.resource_command == "alerts":
        # Your own, for an agent you own: the API refuses anyone else.
        path = agent_path(args.agent, "/inbox-alerts")
        if (args.every or args.channel) and not args.on:
            raise CliError("invalid_arguments",
                           "--every and --channel go with --on: oo agents alerts AGENT --on --channel email --every 60.")
        if args.on or args.off:
            body = {"on": bool(args.on), **({"every_minutes": args.every} if args.every else {}),
                    **({"channel": args.channel} if args.channel else {})}
            result = auth.request(credential.origin, "PUT", path, token=credential.token, body=body)
        else:
            result = auth.request(credential.origin, "GET", path, token=credential.token)
        print(dumps(result))
        return 0
    if args.resource_command == "card":
        return card(args, credential)
    # Only a local ask can send a long message as a text file.
    message = read_message(args.message, allow_long=args.resource_command == "ask")
    if args.resource_command == "ask" and args.thinking and not args.model:
        raise CliError("invalid_arguments", "A thinking level is the model's: give --model with --thinking.")
    target = one_agent(credential, args.agent)
    if args.resource_command == "notify":
        # A note waits for nothing: the agent reads it once in its inbox.
        raw, notice = transport.run_buffered_notice(transport.Request(
            method="POST", path=f"/api/v1/agents/{quote(str(target['id']), safe='')}/notices", base_url=credential.origin,
            token=credential.token, json_value={"text": message}))
        try:
            result = transport.decode_json(raw) if raw else {}
        except (ValueError, UnicodeError):
            raise CliError("invalid_response", "The Sunport returned an invalid answer.") from None
        print(dumps({"agent": {"id": target["id"], "name": target.get("name")},
                     **(result if isinstance(result, dict) else {})}))
        # Nothing wakes that agent: when it reads its messages, as the Sunport says.
        if notice:
            print(notice, file=sys.stderr)
        return 0
    # --thread goes on in a conversation: one this agent started, or one an answer in oo inbox names. --no-wait waits for
    # nothing (timeout_ms 0): the Sunport answers once the agent took it.
    if args.switch_job:
        args.mode = args.mode or "read_only"
        raw = transport.run_buffered(transport.Request(
            method="GET", path=f"/api/v1/jobs/{args.switch_job}", queries=(f"switch_report_for={target['id']}",),
            base_url=credential.origin, token=credential.token))
        # Older Sunports ignore the query and return a full job. Never put that in a chat.
        report = transport.decode_json(raw).get("switch_report")
        if not isinstance(report, dict):
            raise CliError("switch_report_unavailable", "This Sunport cannot share a runtime switch report.")
        message += "\n\nRuntime switch report: " + json.dumps(report)
    wait = 0 if args.no_wait else args.wait
    body ={"input": message, "timeout_ms": wait * 1000, **({"thread_id": args.thread} if args.thread else {}),
            **({"mode": args.mode} if args.mode else {}), **({"model_alias": args.model} if args.model else {}),
            **({"thinking_level": args.thinking} if args.thinking else {}),
            **({"attachment_ids": args.attachment} if getattr(args, "attachment", None) else {})}
    raw, notice = transport.run_buffered_notice(transport.Request(
        method="POST", path=f"/api/v1/agents/{quote(str(target['id']), safe='')}/responses", base_url=credential.origin,
        # The Sunport holds the request for up to --wait seconds while the agent answers.
        token=credential.token, json_value=body, timeout_seconds=wait + 15, max_time_seconds=wait + 30))
    try:
        result = transport.decode_json(raw) if raw else {}
    except (ValueError, UnicodeError):
        raise CliError("invalid_response", "The Sunport returned an invalid answer.") from None
    print(dumps({"agent": {"id": target["id"], "name": target.get("name")},
                 **(result if isinstance(result, dict) else {})}))
    if notice:
        print(notice, file=sys.stderr)
    return 0
