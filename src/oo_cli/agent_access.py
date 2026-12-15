"""oo agents access: an agent's request for Chat with another agent, and deciding it.

An agent asks with ``oo agents access request AGENT`` when a message it sent was refused for lack of Chat, as that
refusal says. The other agent's owner decides it first; administrators decide when it has no owner, or the owner
hasn't answered in 4 hours. An agent connected from elsewhere asks the same way: administrators alone decide its
request, and one for Chat with a connected agent, and it hears the decision in its inbox. A person may ask for an agent
they may chat with (``--for``). An approval gives the agent
that asked Chat on the other agent: messages and files, nothing else. The API's routes are
/api/v1/agent-access-requests.
"""
from __future__ import annotations

import os
import re
from urllib.parse import quote

from . import agents as agent_directory, auth, transport
from .display import dumps

REQUESTS = "/api/v1/agent-access-requests"
COMMANDS = ("request", "list", "approve", "decline")
_AGENT_ID = re.compile(r"[a-z0-9][a-z0-9._:-]{0,199}")


def _agent(credential, wanted: str) -> str:
    """An agent's ID as given, or the one the directory names that way."""
    if _AGENT_ID.fullmatch(wanted):
        return wanted
    return agent_directory.one_agent(credential, wanted)["id"]


def _refusal(exc: transport.RequestFailure) -> dict:
    body = exc.details.get("body")
    return body if isinstance(body, dict) else {}


def request(args, credential) -> int:
    body: dict = {"agent": _agent(credential, args.agent)}
    if args.for_agent:
        body["for"] = _agent(credential, args.for_agent)
    # A web chat turn's commands carry it: the agent hears the decision there, and goes on.
    receipt = os.environ.get(transport.TURN_RECEIPT_ENV)
    if receipt:
        body["conversationReceipt"] = receipt
    try:
        result = auth.request(credential.origin, "POST", REQUESTS, token=credential.token, body=body)
    except transport.RequestFailure as exc:
        refused = _refusal(exc)
        if refused.get("error") != "agent_access_request_waiting" or not isinstance(refused.get("request"), dict):
            raise
        result = {"request": refused["request"], "already_waiting": True}
    print(dumps(result))
    return 0


def listing(args, credential) -> int:
    path = REQUESTS if args.all else REQUESTS + "?only=waiting"
    print(dumps(auth.request(credential.origin, "GET", path, token=credential.token)))
    return 0


def decide(args, credential) -> int:
    decision = "allow" if args.access_command == "approve" else "deny"
    result = auth.request(credential.origin, "POST", f"{REQUESTS}/{quote(args.id, safe='')}/decision",
                          token=credential.token, body={"decision": decision})
    print(dumps(result))
    return 0


def run(args, credential) -> int:
    command = getattr(args, "access_command", None)
    if command == "request":
        return request(args, credential)
    if command in ("approve", "decline"):
        return decide(args, credential)
    return listing(args, credential)
