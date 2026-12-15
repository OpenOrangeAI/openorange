"""`oo buzz`: the owner's side of an always-on agent in a community Buzz hosts.

Buzz hosts communities at NAME.communities.buzz.xyz and lets in only agents enrolled with its sign-in service
(Builderlab's NIP-FA adapter). An always-on agent lives on the Sunport, which makes its key, keeps its grant and answers
its owner's mentions with Buzz Desktop closed (/api/v1/buzz/hosted/agents). oo does the part that needs the owner at
their computer: one browser sign-in to Buzz, which becomes the agent's grant.

`oo buzz hosted STEP` are the steps of Buzz Desktop's hosted agent type, which OpenOrange's Buzz plugin spawns: one JSON
object on standard input, one on standard output and nothing else there, and on failure exit 1 with a one-line reason
on standard error that Buzz shows the person. Buzz asks a failed step again, so each one is safe to repeat.
`oo buzz list|renew|remove|revoke` are for people.

Enrollment: the sign-in in the browser with an S256
handoff to a one-shot listener on 127.0.0.1 (NIP-FA login), the code exchanged for a session and the session checked,
the six-field grant body, the agent key's proof over its sha256 (NIP-98), which the Sunport signs since oo never holds
the key, the grant asked for with redirects refused and checked, then handed to the Sunport. The session, the handoff
secret, the grant and the proof are never printed, logged or stored: they live in this process only.
"""

from __future__ import annotations

import base64
from datetime import datetime
import hashlib
import http.client
import http.server
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from urllib.parse import quote
import webbrowser

from . import api_access, confirm, credentials, transport
from .buzz_keys import USER_AGENT
from .display import dumps
from .errors import CliError

AGENTS = "/buzz/hosted/agents"
# The communities Buzz hosts, and the sign-in service their agents enroll with (Builderlab's adapterBase, in Buzz's
# configuration docs). The Sunport signs proofs only for the grant URL of the adapter a relay maps to here.
ADAPTERS = ((re.compile(r"[a-z0-9-]+\.communities\.buzz\.xyz"), "https://app.builderlab.xyz/api/goose"),)
NOT_HOSTED = "This community isn't hosted by Buzz: connect Buzz in your Sunport instead."
WRONG_ACCOUNT = ("Sign in with the Buzz account your Buzz Desktop uses; another account's key doesn't match. "
                 "If you revoked this agent, make a new one in Buzz Desktop.")
# How long the browser sign-in may take.
SIGN_IN_SECONDS = 600
GRANT_TYPE = "urn:nostr:params:oauth:token-type:nip-fi-agent-grant"
SESSION_TYPE = "urn:nostr:params:oauth:token-type:nip-fa-session"
# An error code a sign-in service answers with, shown as it is; anything else it says is not.
CODE = re.compile(r"[A-Za-z0-9_.:-]{1,64}")

HOSTED = {
    "provision": ("make the agent on your Sunport, or find the one made before", (
        'In: {"community": "wss://NAME.communities.buzz.xyz", "name": NAME, "picture": URL, "agent": AGENT}; '
        'picture and agent may be left out. Out: {"id": ID, "pubkey": HEX}. The same community and name give the '
        "same agent again. agent is the Sunport agent that answers, Clem by default. A community Buzz doesn't host "
        "is refused.")),
    "activate": ("sign in to Buzz once in your browser, then start the agent", (
        'In: {"pubkey": HEX, "community": ADDRESS, "name": NAME, "auth": PROOF}, or "id" instead of "pubkey"; auth is '
        'the owner proof Buzz Desktop makes for the agent. Out: {"state": STATE}. Buzz\'s sign-in opens in your '
        "browser, and its address is printed on standard error for you to open yourself. Once you sign in, your "
        "Sunport gets the agent's grant and connects it. An agent already active with the same proof answers at once, "
        "with no sign-in.")),
    "profile": ("give the agent's new name or picture to your Sunport, which shows it in Buzz", (
        'In: {"pubkey": HEX, "name": NAME, "picture": URL}, or "id" instead of "pubkey"; picture may be left out. '
        "Out: {}.")),
    "remove": ("take the agent off your Sunport", (
        'In: {"pubkey": HEX}, or "id". Out: {}. It stops answering, and your Sunport deletes its key and grant. One '
        "already gone counts as removed.")),
    "interrupt": ("stop the agent's answer in one thread", (
        'In: {"pubkey": HEX, "channel": CHANNEL, "root": MESSAGE}, or "id" instead of "pubkey"; root is the thread\'s '
        'first message. Out: {"stopped": true} when an answer there was stopped, else false.')),
}

# What oo keeps secret this command: every message it shows goes through masked().
_SECRETS: set[str] = set()


def add_parser(groups, connection) -> None:
    buzz = groups.add_parser("buzz", parents=[connection], help="your always-on agents in communities Buzz hosts",
                             description=(
        "Your always-on agents in communities Buzz hosts (NAME.communities.buzz.xyz). Such an agent runs on your "
        "Sunport: it answers your own mentions in Buzz while Buzz Desktop is closed and this computer is off. You make "
        "one in Buzz Desktop (Agents › New agent › OpenOrange · always on), which runs oo buzz hosted for you, and you "
        "sign in to Buzz once in your browser.\n\n"
        "Buzz's grant for the agent lasts about 8 days. When it ends, the agent stops answering and oo buzz list "
        "shows needs_renewal: run oo buzz renew and sign in again. oo keeps nothing of your Buzz sign-in. Your own login "
        "here does all of this, not an agent's key."), epilog=(
        "examples:\n"
        "  oo buzz list\n"
        "  oo buzz renew\n"
        "  oo buzz remove Nova\n"
        "  oo buzz revoke --pubkey HEX --community wss://NAME.communities.buzz.xyz"))
    commands = buzz.add_subparsers(dest="buzz_command")
    hosted = commands.add_parser("hosted", parents=[connection], help="the steps Buzz Desktop runs for you",
                                 description=(
        "The steps Buzz Desktop runs for its OpenOrange · always on agents, through OpenOrange's Buzz plugin. You don't run "
        "them yourself. Each one reads one JSON object on standard input and writes one on standard output, and "
        "nothing else there. A failure exits 1 with a one-line reason on standard error, which Buzz shows you. Buzz "
        "asks a failed step again, and each one is safe to repeat."), epilog=(
        "examples, each with its JSON object on standard input (its --help says which):\n"
        "  oo buzz hosted provision\n"
        "  oo buzz hosted activate\n"
        "  oo buzz hosted remove"))
    steps = hosted.add_subparsers(dest="hosted_step")
    for name, (about, detail) in HOSTED.items():
        steps.add_parser(name, parents=[connection], help=about, description=f"{about[:1].upper()}{about[1:]}. {detail}")
    commands.add_parser("list", parents=[connection], help="your always-on Buzz agents, and how each one stands",
                        description=(
        "Your always-on Buzz agents, as JSON: each one's ID, name, community, public key, state (provisioned, active, "
        "needs_renewal or stopped), whether it is connected now (connected, connected_since), the channels it is in "
        "(channels: null while it is still finding them), when it was last mentioned (last_mention_at), when its "
        "grant ends and its last error."))
    renew = commands.add_parser("renew", parents=[connection], help="sign in to Buzz again to renew an agent's grant",
                                description=(
        "Sign in to Buzz again in your browser to renew an agent's grant, when it has ended or before it does. "
        "Without AGENT, oo renews the one agent that needs it. It reuses the owner proof your Sunport keeps for the "
        "agent, so sign in with the Buzz account your Buzz Desktop uses."))
    renew.add_argument("agent", nargs="?", metavar="AGENT", help="the agent's name, ID or public key, from oo buzz list")
    renew.add_argument("--no-browser", action="store_true", help="print the sign-in address without opening a browser")
    remove = commands.add_parser("remove", parents=[connection], help="take an always-on agent off your Sunport, for good",
                                 description=(
        "Take an always-on agent off your Sunport for good: it stops answering in Buzz, and your Sunport deletes its "
        "key and grant. Buzz's permission for the agent can't be used without that key, so nothing else is needed. "
        "Delete it in Buzz Desktop too."))
    remove.add_argument("agent", metavar="AGENT", help="the agent's name, ID or public key, from oo buzz list")
    confirm.risky(remove, "Take the always-on Buzz agent {agent} off your Sunport? It stops answering in Buzz.")
    revoke = commands.add_parser("revoke", parents=[connection],
                                 help="end an agent's grant at Buzz, if you think its key was copied",
                                 description=(
        "Only if you think an agent's key was copied: sign in to Buzz in your browser and end the agent's grant there "
        "for good, so Buzz never lets that agent in again, even with its key. oo buzz remove already stops an agent "
        "for good. Name the agent, or, when your Sunport no longer has it, give its --pubkey and --community; then oo "
        "doesn't ask your Sunport at all."))
    revoke.add_argument("agent", nargs="?", metavar="AGENT", help="the agent's name, ID or public key, from oo buzz list")
    revoke.add_argument("--pubkey", metavar="HEX", help="the agent's public key, for one your Sunport no longer has")
    revoke.add_argument("--community", metavar="ADDRESS", help="with --pubkey: its community, wss://NAME.communities.buzz.xyz")
    revoke.add_argument("--no-browser", action="store_true", help="print the sign-in address without opening a browser")
    confirm.risky(revoke, lambda args: (args.agent or args.pubkey) and (
        f"Revoke the always-on Buzz agent {args.agent or args.pubkey} at Buzz? Buzz never lets it in again; a new one "
        "is made in Buzz Desktop."))


def run(args) -> int:
    sunport = Sunport(args)
    try:
        if args.buzz_command != "hosted":
            return PEOPLE[args.buzz_command](args, sunport)
        try:
            answer = STEPS[args.hosted_step](args, sunport, stdin_object(args.hosted_step))
        except CliError as exc:
            reason = exc.result["error"]["message"]
        except transport.RequestFailure as exc:
            reason = sunport_reason(exc)
        else:
            print(dumps(answer))
            return 0
        print(" ".join(masked(reason).split()), file=sys.stderr)
        return 1
    finally:
        _SECRETS.clear()


def stdin_object(step: str) -> dict:
    try:
        given = json.loads(sys.stdin.read())
    except ValueError:
        given = None
    if not isinstance(given, dict):
        raise CliError("invalid_input", f"oo buzz hosted {step} reads one JSON object on standard input.")
    return given


class Sunport:
    """The person's Sunport, signed in to only once a command calls it: oo buzz revoke --pubkey never does."""

    def __init__(self, args) -> None:
        self.args, self.client = args, None

    def call(self, method: str, path: str = "", body: dict | None = None) -> dict:
        if self.client is None:
            self.client = api_access.Client(credentials.resolve(getattr(self.args, "sunport", None),
                                                                getattr(self.args, "token_file", None)))
        return self.client.call(method, AGENTS + path, body)

    def agents(self) -> list[dict]:
        listed = self.call("GET").get("agents")
        if not isinstance(listed, list):
            raise CliError("invalid_response", "Your Sunport answered with no list of always-on Buzz agents.")
        return [agent for agent in listed if isinstance(agent, dict) and isinstance(agent.get("id"), str)]


# ---- the steps Buzz Desktop runs ----

def provision(args, sunport: Sunport, given: dict) -> dict:
    relay, _ = community(given.get("community"))
    body = {"relay": relay, "name": given.get("name"), **{key: given[key] for key in ("picture",) if key in given},
            **({"agent_id": given["agent"]} if given.get("agent") else {})}
    made = sunport.call("POST", "", body)
    return {"id": made.get("id"), "pubkey": made.get("pubkey")}


def activate(args, sunport: Sunport, given: dict) -> dict:
    agent = hosted_agent(sunport, given)
    tag = given.get("auth")
    if not owner_proof(tag):
        raise CliError("invalid_input", "Buzz Desktop passed no owner proof for this agent: create it in Buzz Desktop again.")
    # Buzz asks again after a failure it saw, even one that happened after the Sunport took the grant.
    if agent.get("state") == "active" and agent.get("auth_tag") == tag:
        return {"state": "active"}
    return {"state": enroll(sunport, agent, tag, no_browser=False).get("state")}


def profile(args, sunport: Sunport, given: dict) -> dict:
    agent = hosted_agent(sunport, given)
    sunport.call("PATCH", "/" + quote(agent["id"], safe=""), {key: given[key] for key in ("name", "picture") if key in given})
    return {}


def remove_step(args, sunport: Sunport, given: dict) -> dict:
    try:
        agent = hosted_agent(sunport, given)
    except CliError as exc:
        if exc.result["error"]["code"] != "buzz_agent_not_found":
            raise
        return {}
    delete(sunport, agent)
    return {}


def interrupt(args, sunport: Sunport, given: dict) -> dict:
    agent = hosted_agent(sunport, given)
    answer = sunport.call("POST", "/" + quote(agent["id"], safe="") + "/interrupt",
                          {"channel": given.get("channel"), "root": given.get("root")})
    return {"stopped": answer.get("stopped") is True}


STEPS = {"provision": provision, "activate": activate, "profile": profile, "remove": remove_step, "interrupt": interrupt}


def hosted_agent(sunport: Sunport, given: dict) -> dict:
    wanted = given.get("id") or given.get("pubkey")
    if not isinstance(wanted, str):
        raise CliError("invalid_input", 'Name the agent in the JSON input: its "pubkey", or the "id" provision gave.')
    for agent in sunport.agents():
        if wanted in (agent["id"], agent.get("pubkey")):
            return agent
    raise CliError("buzz_agent_not_found", "Your Sunport has no such always-on agent: delete it in Buzz Desktop and "
                                           "make it again.")


def delete(sunport: Sunport, agent: dict) -> None:
    try:
        sunport.call("DELETE", "/" + quote(agent["id"], safe=""))
    except transport.RequestFailure as exc:
        if exc.code != "api_not_found":
            raise


# ---- the commands for people ----

def listing(args, sunport: Sunport) -> int:
    print(dumps(sunport.call("GET")))
    return 0


def renew(args, sunport: Sunport) -> int:
    agents = sunport.agents()
    if args.agent:
        agent = one(agents, args.agent)
    else:
        due = [agent for agent in agents if agent.get("state") == "needs_renewal"]
        if not due:
            raise CliError("buzz_nothing_to_renew", "None of your always-on Buzz agents needs renewing; to renew one "
                                                    "early, name it: oo buzz renew AGENT.")
        if len(due) > 1:
            raise CliError("buzz_agent_ambiguous", "Several of your always-on Buzz agents need renewing: name one, "
                                                   "oo buzz renew AGENT (oo buzz list shows them).")
        agent = due[0]
    if not owner_proof(agent.get("auth_tag")):
        raise CliError("buzz_not_set_up", "That agent was never set up: choose Finish setup on it in Buzz Desktop.")
    state = enroll(sunport, agent, agent["auth_tag"], args.no_browser).get("state")
    print(dumps({"id": agent["id"], "name": agent.get("name"), "state": state}))
    return 0


def remove(args, sunport: Sunport) -> int:
    agent = one(sunport.agents(), args.agent)
    delete(sunport, agent)
    print(dumps({"removed": True, "id": agent["id"], "pubkey": agent.get("pubkey"), "relay": agent.get("relay")}))
    return 0


def revoke(args, sunport: Sunport) -> int:
    if args.agent:
        agent = one(sunport.agents(), args.agent)
        pubkey, relay = agent.get("pubkey"), agent.get("relay")
    elif args.pubkey and args.community:
        pubkey, relay = args.pubkey.lower(), args.community
    else:
        raise CliError("invalid_arguments", "Name the agent, or give its --pubkey and --community when your Sunport no "
                                            "longer has it.")
    if not isinstance(pubkey, str) or not re.fullmatch(r"[0-9a-f]{64}", pubkey):
        raise CliError("invalid_arguments", "An agent's public key is 64 hex characters, as oo buzz list shows it.")
    _, adapter = community(relay)
    session = sign_in(adapter, args.no_browser)
    # Builderlab takes the session in this header here, not as Authorization: Bearer.
    answer = signin_call("POST", adapter + "/v1/nip-fi/agent-revoke", "the revoke",
                         {"X-BB-Session-Credential": session, "Content-Type": "application/x-www-form-urlencoded"},
                         urllib.parse.urlencode([("agent_pubkey", pubkey)]).encode())
    if answer.get("revoked") is not True:
        raise CliError("buzz_refused", "Buzz's sign-in service didn't say it revoked the agent: run oo buzz revoke again.")
    print(json.dumps({"revoked": True, "pubkey": pubkey}))
    return 0


PEOPLE = {"list": listing, "renew": renew, "remove": remove, "revoke": revoke}


def one(agents: list[dict], wanted: str) -> dict:
    """The agent a person named by its ID, public key (hex or npub) or name, ignoring case."""
    value = wanted.strip()
    found = [agent for agent in agents if value.lower() in (agent["id"], agent.get("pubkey"), agent.get("npub"))] or \
        [agent for agent in agents if str(agent.get("name", "")).casefold() == value.casefold()]
    if not found:
        raise CliError("buzz_agent_not_found", "You have no always-on Buzz agent with that name, ID or key; see oo buzz "
                                               "list.")
    if len(found) > 1:
        raise CliError("buzz_agent_ambiguous", "Several of your always-on Buzz agents have that name: name one by its ID "
                                               "(oo buzz list).")
    return found[0]


# ---- enrollment ----

def community(address) -> tuple[str, str]:
    """A Buzz-hosted community's relay as the Sunport keeps it (`wss://host`) and the sign-in service its agents
    enroll with, or the refusal for any other address."""
    parts = urllib.parse.urlsplit(address if isinstance(address, str) else "")
    host = parts.netloc.lower() if parts.scheme == "wss" and parts.path in ("", "/") and not parts.query else ""
    for pattern, adapter in ADAPTERS:
        if pattern.fullmatch(host):
            return f"wss://{host}", adapter
    raise CliError("buzz_not_hosted", NOT_HOSTED)


def owner_proof(tag) -> bool:
    """Whether TAG has the owner proof's shape, ["auth", owner, conditions, signature]; the Sunport checks the rest."""
    return (isinstance(tag, list) and len(tag) == 4 and all(isinstance(part, str) for part in tag) and tag[0] == "auth"
            and re.fullmatch(r"[0-9a-f]{64}", tag[1]) is not None)


def enroll(sunport: Sunport, agent: dict, tag: list, no_browser: bool) -> dict:
    """Sign the owner in to Buzz, turn the session into the agent's grant, and give it to the Sunport: its answer."""
    _, adapter = community(agent.get("relay"))
    session = sign_in(adapter, no_browser)
    url = adapter + "/v1/nip-fi/agent-grant"
    # Exactly these six fields, in this order, each once (NIP-FA.md:179-191); the owner proof as compact JSON.
    body = urllib.parse.urlencode([
        ("grant_type", "urn:ietf:params:oauth:grant-type:token-exchange"), ("subject_token", session),
        ("subject_token_type", SESSION_TYPE), ("requested_token_type", GRANT_TYPE), ("agent_pubkey", agent.get("pubkey")),
        ("owner_attestation", json.dumps(tag, separators=(",", ":")))]).encode()
    path = "/" + quote(agent["id"], safe="")
    try:
        event = sunport.call("POST", path + "/proof", {"url": url, "body_sha256": hashlib.sha256(body).hexdigest()}).get("event")
    except transport.RequestFailure as exc:
        raise CliError("buzz_proof_refused", "Your Sunport didn't vouch for this sign-in, so Buzz was asked nothing. "
                                             + sunport_reason(exc)) from None
    if not isinstance(event, dict):
        raise CliError("invalid_response", "Your Sunport answered the sign-in's proof with no event.")
    secret(event.get("sig"))
    proof = secret("Nostr " + base64.b64encode(json.dumps(event, separators=(",", ":")).encode()).decode())
    # No Authorization header and no cookie: the session goes only as subject_token (NIP-FA.md:188).
    answer = signin_call("POST", url, "the agent's grant",
                         {"Content-Type": "application/x-www-form-urlencoded", "Nostr-Authorization": proof}, body)
    grant = secret(answer.get("access_token"))
    problems = [what for what, bad in (  # the client's checks, NIP-FA.md:206
        ("its token type", answer.get("issued_token_type") != GRANT_TYPE or answer.get("token_type") != "N_A"),
        ("another owner", answer.get("nostr_owner_pubkey") != tag[1]),
        ("no grant", not isinstance(grant, str) or not grant),
        ("no issuer", not isinstance(answer.get("nip_fi_issuer"), str) or not answer["nip_fi_issuer"])) if bad]
    if problems:
        raise CliError("buzz_refused", "Buzz's sign-in service answered with a grant oo can't use (" + ", ".join(problems)
                       + "); nothing changed on your Sunport.")
    try:
        return sunport.call("POST", path + "/activate", {"auth_tag": tag, "grant": grant,
                                                          "expires_in": answer.get("expires_in"),
                                                          "issuer": answer["nip_fi_issuer"]})
    except transport.RequestFailure as exc:
        # Its answer may repeat what it was given, the grant: only its masked message is shown.
        raise CliError("buzz_activate_refused", masked("Buzz gave the grant, but your Sunport didn't take it. "
                                                       + sunport_reason(exc))) from None


def sign_in(adapter: str, no_browser: bool) -> str:
    """A session of the person's Buzz account: the browser sign-in with an S256 handoff, the code exchanged and the
    session checked (NIP-FA.md:28-99)."""
    handoff = secret(base64.urlsafe_b64encode(os.urandom(32)).rstrip(b"=").decode())
    challenge = base64.urlsafe_b64encode(hashlib.sha256(handoff.encode()).digest()).rstrip(b"=").decode()
    code = browser_code(adapter, challenge, no_browser)
    exchanged = signin_call("POST", adapter + "/v1/login/exchange", "the sign-in", {"Content-Type": "application/json"},
                            json.dumps({"code": code, "handoff_secret": handoff}).encode())
    session = secret(exchanged.get("session_token"))
    if not isinstance(session, str) or not session:
        raise CliError("buzz_refused", "Buzz's sign-in service gave no session for this sign-in: sign in again.")
    checked = signin_call("GET", adapter + "/v1/session", "the sign-in", {"Authorization": "Bearer " + session})
    ends = instant(exchanged.get("expires_at"))
    if ends is None or instant(checked.get("expires_at")) != ends:
        raise CliError("buzz_refused", "Buzz's sign-in service described another session than the one it gave: sign in "
                                       "again.")
    return session


def instant(value) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def browser_code(adapter: str, challenge: str, no_browser: bool) -> str:
    """The code Buzz's sign-in sends back to a one-shot listener on 127.0.0.1, at a random path, within
    SIGN_IN_SECONDS."""
    path, query = "/" + secrets.token_hex(16), {}

    class Callback(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parts = urllib.parse.urlsplit(self.path)
            if parts.path != path:
                return self.send_error(404)
            query.update(urllib.parse.parse_qsl(parts.query))
            secret(query.get("code"))
            page = b"Done. You can close this tab.\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)

        def log_message(self, *args):  # its request line carries the code
            pass

    try:
        server = http.server.HTTPServer(("127.0.0.1", 0), Callback)
    except OSError:
        raise CliError("buzz_no_local_port", "This computer couldn't open a local port for the Buzz sign-in: let oo "
                                             "listen on 127.0.0.1, then try again.") from None
    server.timeout = 1
    try:
        address = adapter + "/v1/login/start?" + urllib.parse.urlencode({
            "return_to": f"http://127.0.0.1:{server.server_port}{path}", "handoff_challenge": challenge,
            "handoff_challenge_method": "S256"})
        print(f"Sign in to Buzz in your browser. If it doesn't open, open this address:\n{address}", file=sys.stderr,
              flush=True)
        if not no_browser:
            open_browser(address)
        deadline = time.monotonic() + SIGN_IN_SECONDS
        while not query and time.monotonic() < deadline:
            server.handle_request()
    finally:
        server.server_close()
    if query.get("code"):
        return query["code"]
    if query:
        error = query.get("error", "")
        raise CliError("buzz_sign_in_refused", "The Buzz sign-in ended without signing you in"
                       + (f" ({error})" if CODE.fullmatch(error) else "") + ": run it again.")
    raise CliError("buzz_sign_in_timeout", "Nobody finished the Buzz sign-in in time: run it again and finish it in the "
                                           "browser.")


def open_browser(address: str) -> None:
    """Open ADDRESS with standard output pointed at standard error: a browser started here inherits it, and some write
    there ("Opening in existing browser session."), which would break the JSON answer the Buzz plugin reads."""
    sys.stdout.flush()
    kept = os.dup(1)
    try:
        os.dup2(2, 1)
        webbrowser.open(address)
    finally:
        os.dup2(kept, 1)
        os.close(kept)


def signin_call(method: str, url: str, what: str, headers: dict, body: bytes | None = None) -> dict:
    """One call to Buzz's sign-in service, redirects refused (NIP-FA.md:52, :84, :172), as its JSON object."""
    request = urllib.request.Request(url, data=body, method=method,
                                     headers={"Accept": "application/json", "User-Agent": USER_AGENT, **headers})
    try:
        with transport.build_opener().open(request, timeout=30) as response:
            raw = response.read(65536)
    except urllib.error.HTTPError as exc:
        try:
            code = error_code(exc.read(65536))
        except (http.client.HTTPException, OSError):
            code = ""
        if what == "the agent's grant" and exc.code == 400 and code == "invalid_grant":
            raise CliError("buzz_wrong_account", WRONG_ACCOUNT) from None
        raise CliError("buzz_refused", f"Buzz's sign-in service refused {what} (HTTP {exc.code}"
                       + (f": {code}" if code else "") + ").") from None
    except (urllib.error.URLError, OSError):
        raise CliError("buzz_unreachable", f"Buzz's sign-in service ({urllib.parse.urlsplit(url).hostname}) can't be "
                                           "reached: check this computer's connection, then try again.") from None
    except http.client.HTTPException:
        # A chunked answer that breaks off (IncompleteRead), or one that isn't HTTP.
        raise CliError("buzz_cut_short", "Buzz's sign-in service cut its answer short: try again.") from None
    except transport.RequestFailure as exc:
        # The HTTPS_PROXY tunnel failed (transport._connect_through); its message names the proxy, never its login.
        raise CliError("buzz_proxy_failed", "The proxy on the way to Buzz's sign-in service failed. "
                       + str(exc.details.get("message", ""))) from None
    try:
        answer = json.loads(raw)
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        raise CliError("buzz_refused", f"Buzz's sign-in service answered {what} with something other than JSON.")
    return answer


def error_code(raw: bytes) -> str:
    """The code in a sign-in service's error body: {"error": CODE} (NIP-FA.md:144) or {"error": {"code": CODE}}."""
    try:
        error = json.loads(raw).get("error")
    except (ValueError, AttributeError):
        return ""
    error = error.get("code") if isinstance(error, dict) else error
    return error if isinstance(error, str) and CODE.fullmatch(error) else ""


# What a Sunport's refusal means, when its answer has no message of its own.
SUNPORT_REASONS = {
    "api_unauthorized": "your Sunport refused oo's login: run oo login, then try again.",
    "api_forbidden": "your Sunport refused it: always-on Buzz agents take your own login, not an agent's key "
                     "(oo auth status shows who oo acts as).",
    "api_not_found": "your Sunport doesn't know it: it may need a newer release for always-on Buzz agents.",
    "api_rate_limited": "your Sunport signs only a few of these an hour: try again later.",
    "api_connection_failed": "your Sunport can't be reached: check this computer's connection, then try again.",
    "api_request_timeout": "your Sunport didn't answer in time: try again.",
}


def sunport_reason(exc: transport.RequestFailure) -> str:
    body = exc.details.get("body")
    said = body.get("message") if isinstance(body, dict) else None
    if isinstance(said, str) and said.strip():
        return said.strip()
    reason = SUNPORT_REASONS.get(exc.code, f"your Sunport refused it ({exc.code}).")
    return reason[:1].upper() + reason[1:]


def secret(value):
    if isinstance(value, str) and value:
        _SECRETS.add(value)
    return value


def masked(text: str) -> str:
    """TEXT with this command's secrets hidden: the session, the handoff secret, the code, the grant, the proof."""
    for value in sorted(_SECRETS, key=len, reverse=True):
        text = text.replace(value, "<hidden>")
    return text
