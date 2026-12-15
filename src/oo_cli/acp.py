"""An agent of the Sunport as an ACP agent, for Zed, Buzz and other ACP apps: oo acp --agent AGENT.

The Agent Client Protocol (https://agentclientprotocol.com) is JSON-RPC 2.0, one message to a line over standard input
and output: the app starts the agent as a command and drives it. Here a session is a conversation with the agent, whose
id is its chat thread's (POST /api/v1/chat/threads); a prompt is a turn in it, which the agent's responses API starts
(POST /api/v1/agents/:id/responses with stream); its reply streams back from the run's events (the accepted turn's
events_url, GET /api/v1/chat/threads/:id/events) until the run ends; and session/cancel stops the run
(POST /api/v1/chat/threads/:id/abort).

The run's tool calls, how much of its model's context it fills, its approvals and its task questions reach the app as
ACP has them (Turn.follow); an approval or a question the app's person answers goes back to the Sunport. The app lists,
loads and resumes the agent's earlier conversations (GET /api/v1/chat/threads), and chooses the model and how hard it
thinks among those the Sunport offers the conversation (GET /api/v1/chat/threads/:id/models).

oo acp acts with the credential every oo command picks (credentials.resolve): a run's, the key file a Sunport
provisioned for its agent, or this computer's login. So the one command serves a person on their computer and an
agent on its server. It signs in once a session needs it, so a missing login is the app's JSON-RPC error.

Standard output carries the protocol alone; what oo has to say goes to standard error, and never a key.
"""

from __future__ import annotations

import itertools
import json
import re
import signal
import sys
import threading
from urllib.parse import quote
from uuid import uuid4

from . import __version__, agents, auth, credentials, old_names, transport
from .errors import CliError

# The ACP version oo speaks: one integer, raised only for a breaking change.
PROTOCOL_VERSION = 1
# JSON-RPC 2.0's error codes, and ACP's own for a sign-in it needs and something it didn't find (its ErrorCode).
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603
AUTH_REQUIRED, NOT_FOUND = -32000, -32002
# How a turn ends: its run's last event, as the responses stream ends on it.
# run_failed answers with an error instead.
STOP_REASONS = {"run_done": "end_turn", "run_aborted": "cancelled"}
# A read of the run's events waits through two of their missed heartbeats, 15 seconds apart. One read lasts the
# transport's longest at most, and the Sunport's updates close it: the run is followed on from its last event.
READ_SECONDS = 45
# How a tool call stands after each of its run's events.
TOOL_STATUS = {"tool_call_started": "in_progress", "tool_output_delta": "in_progress",
               "tool_call_done": "completed", "tool_call_failed": "failed"}
# An approval's decisions (POST /api/v1/chat/threads/:id/approvals/:approvalId), as the app offers them.
DECISIONS = {"allow": {"optionId": "allow", "name": "Allow", "kind": "allow_once"},
             "allow_session": {"optionId": "allow_session", "name": "Allow in this conversation", "kind": "allow_always"},
             "deny": {"optionId": "deny", "name": "Deny", "kind": "reject_once"}}
# Apps that answer every permission request themselves, with no person: Buzz's harness allows each one once
# (block/buzz, crates/buzz-acp/src/acp.rs). ACP has no capability that says so, only the app's name.
AUTO_APPROVING = {"buzz-acp"}
# What a conversation the app starts records it came through (POST /api/v1/chat/threads `via`), as the Sunport takes
# it: the app's name as a short slug, its title and where in it the session is, each at most this long.
VIA_CLIENT = re.compile(r"[a-z0-9._-]{1,40}")
VIA_TITLE, VIA_PLACE = 80, 120


def add_parser(groups, connection):
    command = groups.add_parser("acp", parents=[connection], help="talk to an agent here from Zed, Buzz and other ACP apps",
                                description=(
        "Talk to an agent of this Sunport from an app that speaks the Agent Client Protocol (ACP), such as Zed or "
        "Buzz: the app starts oo acp --agent AGENT and drives it over standard input and output. Each session the app "
        "starts is a new conversation with the agent, which the web chat and oo chat list show too, with the app it "
        "came through (via: the name and title the app gives itself and, where the app names one in session/new's "
        "_meta.openorange.place, where in the app it is), and one that never got a prompt is deleted when the app "
        "closes oo acp; the app also lists the agent's conversations and opens one "
        "with its messages. Each prompt is a turn in it, whose answer, tool calls and context use stream into the app "
        "as the agent works; stopping it in the app stops the turn. The app chooses the conversation's model and how "
        "hard it thinks among those the Sunport offers it. An approval or a question the agent asks shows in the app "
        "and its answer goes to the Sunport; in an app that answers approvals by itself (Buzz's harness) or takes no "
        "question forms, it waits in the web chat. For questions, the app shows the chat link and answer command, "
        "not the question text. "
        "A prompt is text: a file the app attaches goes as its link, since the agent works on the Sunport, not on this "
        "computer, and the app's folder and MCP servers stay here.\n\n"
        "oo acp acts as other oo commands do: with your login here, or as the agent this computer connected where it "
        "has one, and on an agent's own server with the key its Sunport gave it. Without a login, the app is told so "
        "(ACP's authentication required): run oo login, then start a new session. Standard output carries the protocol "
        "alone; oo's own messages go to standard error."), epilog=(
        "examples:\n"
        "  oo acp --agent clem\n"
        "  oo acp --agent research --sunport work\n\n"
        "In Zed's settings.json:\n"
        '  "agent_servers": {"OpenOrange": {"type": "custom", "command": "oo", "args": ["acp", "--agent", "clem"]}}'))
    command.add_argument("--agent", required=True, help="the agent to talk to, by its name or ID from oo agents list")


class Failure(Exception):
    """A request's JSON-RPC error: its code, what it says, and data an app may read."""

    def __init__(self, code: int, message: str, data: dict | None = None):
        super().__init__(message)
        self.code, self.message, self.data = code, message, data

    def answer(self, ident) -> dict:
        return {"jsonrpc": "2.0", "id": ident,
                "error": {"code": self.code, "message": self.message, **({"data": self.data} if self.data else {})}}


def failure(exc: CliError | transport.RequestFailure) -> Failure:
    """What the app hears when oo or the Sunport refuses: an agent --agent doesn't name, a sign-in the Sunport no longer
    takes, else the Sunport's own error and code."""
    if isinstance(exc, CliError):
        error = dict(exc.result["error"])
        missing = error["code"] in {"agent_not_found", "agent_ambiguous"}
        return Failure(NOT_FOUND if missing else INTERNAL_ERROR, error.pop("message"), error)
    if exc.code == "api_unauthorized":
        return Failure(AUTH_REQUIRED, "The Sunport doesn't take oo's sign-in here any more: run oo login, or give the "
                                      "agent a new key.", {"code": exc.code})
    body = exc.details.get("body") if isinstance(exc.details.get("body"), dict) else {}
    code = {400: INVALID_PARAMS, 404: NOT_FOUND}.get(exc.details.get("status"), INTERNAL_ERROR)
    said = body.get("message") if isinstance(body.get("message"), str) else \
        f"The Sunport refused it ({body['error'] if isinstance(body.get('error'), str) else exc.code})."
    return Failure(code, said, {"code": exc.code, **exc.details})


def code_of(exc: CliError | transport.RequestFailure) -> str:
    """A refusal's code, for standard error: the Sunport's own where it gave one."""
    if isinstance(exc, CliError):
        return exc.result["error"]["code"]
    body = exc.details.get("body")
    return body["error"] if isinstance(body, dict) and isinstance(body.get("error"), str) else exc.code


def via_text(value: object, longest: int) -> str | None:
    """A text of the app's for `via`, as the Sunport takes one, or None: oo leaves out anything else rather than have the
    Sunport refuse the session. The Sunport counts JavaScript's units, two for a character past the Basic plane."""
    if not isinstance(value, str) or not value:
        return None
    return value if len(value.encode("utf-16-le", "surrogatepass")) // 2 <= longest else None


def session_of(params: dict) -> str:
    session = params.get("sessionId")
    if not isinstance(session, str) or not session:
        raise Failure(INVALID_PARAMS, "Give the session's sessionId.")
    return session


def prompt_text(blocks: object) -> str:
    """A prompt's text, as the turn's input: its text blocks as they are and each link as a Markdown link, in order. The
    agent can't open a file on this computer, so a link is all it gets of one."""
    if not isinstance(blocks, list):
        raise Failure(INVALID_PARAMS, "Give the prompt as a list of content blocks.")
    parts = []
    for block in blocks:
        kind = block.get("type") if isinstance(block, dict) else None
        if kind == "text" and isinstance(block.get("text"), str):
            parts.append(block["text"])
        elif kind == "resource_link" and isinstance(block.get("uri"), str):
            parts.append(f"[{block.get('name') or block['uri']}]({block['uri']})")
        else:
            raise Failure(INVALID_PARAMS, "oo acp takes prompts of text and links.")
    text = "".join(parts)
    if not text.strip():
        raise Failure(INVALID_PARAMS, "The prompt is empty.")
    return text


def form(questions: list[dict]) -> dict:
    """A task's questions as an ACP form (elicitation's requestedSchema): one field each, all required as the Sunport
    takes an answer to every one. A closed question is a choice of its options, several where it takes several; one
    that takes free text is a text field, its options named as examples."""
    fields = {}
    for question in questions:
        labels = [option["label"] for option in question.get("options") or ()
                  if isinstance(option, dict) and isinstance(option.get("label"), str)]
        if labels and question.get("allow_free_text") is False:
            field = {"type": "array", "items": {"type": "string", "enum": labels}} if question.get("multi_select") is True \
                else {"type": "string", "enum": labels}
        else:
            field = {"type": "string", **({"description": "For example: " + ", ".join(labels)} if labels else {})}
        fields[question["id"]] = {"title": question["question"], **field}
    return {"type": "object", "properties": fields, "required": list(fields)}


class _Stop(Exception):
    """Ends a stream from inside it: with the frame it was read for, or with nothing once its turn was answered."""


class Frames:
    """Server-sent events as their chunks arrive: each whole frame's event name and data go to `handle`."""

    def __init__(self, handle):
        self.handle, self.buffer = handle, b""

    def feed(self, chunk: bytes) -> None:
        self.buffer += chunk
        while b"\n\n" in self.buffer:
            frame, self.buffer = self.buffer.split(b"\n\n", 1)
            try:
                # A line that starts with ":" is a comment, such as a keep-alive.
                fields = dict(line.split(": ", 1) for line in frame.decode("utf-8").split("\n") if ": " in line)
                data = json.loads(fields["data"]) if "data" in fields else None
            except ValueError:
                raise CliError("invalid_response", "The Sunport sent an event oo can't read.") from None
            if isinstance(data, dict):
                self.handle(fields.get("event"), data)


class Session:
    """What oo keeps of a session: its conversation's name as the app was told it, and the models it may switch to and
    how hard each thinks, as the Sunport offers them (GET /api/v1/chat/threads/:id/models), with what the app chose. A
    runtime that picks its own model offers none, and the app shows no choice."""

    def __init__(self, title: str | None = None, offered: dict | None = None):
        offered = offered or {}
        self.title = title
        self.models = {model["alias"]: model for model in offered.get("models") or ()
                       if isinstance(model, dict) and model.get("available") is True and isinstance(model.get("alias"), str)}
        # What the conversation uses until the app changes it: its model, else its agent's.
        self.model = offered.get("current_alias") or offered.get("default_alias")
        self.thinking = offered.get("current_thinking_level")
        self.chosen = False

    def levels(self) -> list[str]:
        levels = self.models.get(self.model, {}).get("thinking_levels")
        return [level for level in levels if isinstance(level, str)] if isinstance(levels, list) else []

    def level(self) -> str | None:
        """How hard the model thinks: as chosen, else as the conversation does, else its model's default."""
        levels = self.levels()
        default = self.models.get(self.model, {}).get("default_thinking_level")
        return self.thinking if self.thinking in levels else default if default in levels else None

    def options(self) -> list[dict]:
        """The app's choices (configOptions): the model, and how hard it thinks where it can choose."""
        if self.model not in self.models:
            return []
        choices = [("model", "Model", "model", self.model,
                    [(alias, model["name"] if isinstance(model.get("name"), str) else alias)
                     for alias, model in self.models.items()])]
        if self.level():
            choices.append(("thinking", "Thinking", "thought_level", self.level(),
                            [(level, level) for level in self.levels()]))
        return [{"id": ident, "name": name, "category": category, "type": "select", "currentValue": current,
                 "options": [{"value": value, "name": label} for value, label in values]}
                for ident, name, category, current, values in choices]

    def choose(self, option: object, value: object) -> None:
        if option == "model" and value in self.models:
            self.model = value
        elif option == "thinking" and value in self.levels():
            self.thinking = value
        else:
            raise Failure(INVALID_PARAMS, f"{value} isn't a choice of {option} this conversation offers.")
        self.chosen = True

    def body(self) -> dict:
        """What a prompt sends of the app's choice, once it chose: the model, with how hard it thinks where it can say.
        The conversation keeps it."""
        if not self.chosen or self.model not in self.models:
            return {}
        return {"model_alias": self.model, **({"thinking_level": self.level()} if self.level() else {})}


class Turn:
    """One prompt in a session, from session/prompt until it is answered: what of the agent's answer the app has, and
    whether the app cancelled it."""

    def __init__(self, server: Server, ident, session: str, credential, agent: dict, state: Session):
        self.server, self.ident, self.session, self.credential, self.agent = server, ident, session, credential, agent
        # What oo keeps of the session: the app's choices the turn sends, and the name the app was told.
        self.state = state
        self.lock = threading.Lock()
        # The run, once the Sunport accepted the turn.
        self.run: str | None = None
        self.cancelled = self.answered = self.said = False
        # The text of the message the app is being sent, as far as it was sent; None when the next text starts another.
        self.shown: str | None = None
        # The tool calls the app was told of, and each tool's latest call still running where the runtime names none.
        self.tools: set[str] = set()
        self.running: dict[str, str] = {}
        # oo's requests to the app still waiting, by the approval or question each one asks.
        self.asked: dict[str, str] = {}

    def go(self, text: str) -> None:
        """Run the turn and answer it: how it stopped, or the error that ended it."""
        try:
            stopped = self.follow(self.start(text))
        except _Stop:
            # session/cancel answered it meanwhile.
            return
        except (CliError, transport.RequestFailure) as exc:
            self.answer(error=failure(exc))
            return
        if stopped == "end_turn":
            self.retitle()
        self.answer(stopped)

    def start(self, text: str) -> dict:
        """Send the turn to the agent, and return what the Sunport says once it accepted it: its run_id, and the
        after_sequence its events follow. The rest of that stream is left: the run's events carry its answer as it
        streams. Each send has an idempotency key, so the Sunport answers a resend after its restart with the first."""
        accepted: list[dict] = []

        def frame(name: str | None, data: dict) -> None:
            if name == "accepted":
                accepted.append(data)
                raise _Stop

        try:
            transport.run_streamed(transport.Request(
                method="POST", path=f"/api/v1/agents/{quote(str(self.agent['id']), safe='')}/responses",
                base_url=self.credential.origin, token=self.credential.token, idempotent=True,
                json_value={"input": text, "thread_id": self.session, "stream": True, "idempotency_key": str(uuid4()),
                            **self.state.body()}),
                Frames(frame).feed)
        except _Stop:
            pass
        run = accepted[0].get("run_id") if accepted else None
        after = accepted[0].get("after_sequence") if accepted else None
        if not isinstance(run, str) or not isinstance(after, int):
            raise CliError("invalid_response", "The Sunport didn't say it accepted the turn.")
        return {"run_id": run, "after_sequence": after}

    def follow(self, accepted: dict) -> str:
        """Send the app the agent's answer and work as the run's events bring them, until the run ends; return how it
        stopped."""
        run, after = accepted["run_id"], accepted["after_sequence"]
        with self.lock:
            self.run, cancelled = run, self.cancelled
        if cancelled:
            # session/cancel came while the turn was on its way.
            self.stop()
            return "cancelled"
        ended: list[dict] = []

        def event(name: str | None, data: dict) -> None:
            nonlocal after
            # Under the turn's lock, as its answer is: nothing reaches the app after the answer, which may come from
            # session/cancel meanwhile.
            with self.lock:
                if self.answered:
                    raise _Stop
                if name == "error":
                    raise CliError(str(data.get("error") or "chat_event_stream_unavailable"),
                                   "The Sunport stopped sending the turn's events.")
                if name not in ("chat", old_names.LEGACY_CHAT_EVENT):
                    return
                if isinstance(data.get("sequence"), int):
                    after = max(after, data["sequence"])
                kind, text = data.get("type"), data.get("summary") if isinstance(data.get("summary"), str) else ""
                payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}
                if kind == "assistant_delta":
                    # A piece of the message, or the whole of it so far where the runtime says replace.
                    self.show(text if payload.get("replace") is True else (self.shown or "") + text)
                elif kind == "assistant_done":
                    self.show(text)
                    self.shown = None
                elif kind in TOOL_STATUS:
                    if kind == "tool_call_started":
                        # What the agent writes after a tool is another message.
                        self.shown = None
                    self.tool(kind, data, payload, text)
                elif kind == "approval_required":
                    self.approval(payload, text)
                elif kind == "input_requested":
                    self.question(payload)
                elif kind in ("approval_resolved", "input_answered", "input_resolved"):
                    # Settled, in the web chat or here: the app's request for it goes.
                    self.withdraw(payload.get("approvalId") or payload.get("inputRequestId"))
                elif kind == "context_usage":
                    self.usage(payload.get("contextUsage"))
                elif kind in (*STOP_REASONS, "run_failed"):
                    ended.append(data)
                    raise _Stop

        while not ended:
            try:
                transport.run_streamed(transport.Request(
                    method="GET", path=f"/api/v1/chat/threads/{quote(self.session, safe='')}/events",
                    queries=(f"run_id={run}", f"after_sequence={after}"), base_url=self.credential.origin,
                    token=self.credential.token, timeout_seconds=READ_SECONDS,
                    max_time_seconds=transport.MAX_MAX_TIME_SECONDS, max_response_bytes=transport.MAX_RESPONSE_BYTES),
                    Frames(event).feed)
            except _Stop:
                if not ended:
                    raise
            except transport.RequestFailure as exc:
                if exc.code != "api_request_timeout":
                    raise
        end = ended[0]
        if end.get("type") == "run_failed":
            payload = end.get("payload") if isinstance(end.get("payload"), dict) else {}
            raise CliError(str(payload.get("error") or "run_failed"),
                           str(end.get("summary") or "The agent's turn failed."), run_id=run)
        return STOP_REASONS[end["type"]]

    def show(self, text: str) -> None:
        """Send the app what it hasn't got of the message `text`: the rest, where it goes on from what was sent; else
        all of it, as another message, a blank line after what came before. A snapshot behind what was sent adds
        nothing."""
        if not text or self.shown is not None and self.shown.startswith(text):
            return
        rest = text[len(self.shown):] if self.shown is not None and text.startswith(self.shown) \
            else ("\n\n" if self.said else "") + text
        self.shown = text
        if rest:
            self.say(rest)

    def say(self, text: str) -> None:
        """A piece of the answer, to the app; under the turn's lock (follow)."""
        self.said = True
        self.server.update(self.session, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}})

    def note(self, text: str) -> None:
        """What the app's person must know now, as a message of its own; under the turn's lock."""
        self.say(("\n\n" if self.said else "") + text)
        self.shown = None

    def tool(self, kind: str, data: dict, payload: dict, text: str) -> None:
        """A tool call as the app shows one: told once (tool_call), then how it stands and its latest output, which the
        event's summary is (tool_call_update), as the web chat shows it. A runtime that names no call (Hermes) goes on
        in that tool's latest call still running, as the web chat matches them."""
        name = payload["toolName"] if isinstance(payload.get("toolName"), str) else "tool"
        call = payload["toolCallId"] if isinstance(payload.get("toolCallId"), str) else \
            (self.running.get(name) if kind != "tool_call_started" else None) or f"{self.run}-{data.get('sequence')}"
        if kind == "tool_call_started":
            self.running[name] = call
        elif kind != "tool_output_delta" and self.running.get(name) == call:
            del self.running[name]
        update = {"toolCallId": call, "status": TOOL_STATUS[kind],
                  **({"content": [{"type": "content", "content": {"type": "text", "text": text}}]} if text else {})}
        if call in self.tools:
            self.server.update(self.session, {"sessionUpdate": "tool_call_update", **update})
        else:
            self.tools.add(call)
            self.server.update(self.session, {"sessionUpdate": "tool_call", "title": name, **update})

    def usage(self, usage: object) -> None:
        """How much of its model's context the conversation fills (context_usage)."""
        if isinstance(usage, dict) and all(isinstance(usage.get(key), (int, float))
                                           for key in ("totalTokens", "modelContextWindow")):
            self.server.update(self.session, {"sessionUpdate": "usage_update", "used": int(usage["totalTokens"]),
                                              "size": int(usage["modelContextWindow"])})

    def waiting(self, what: str, line: str | None) -> str:
        """Where the app's person answers what the agent waits for, when the app can't: the conversation in web chat, or oo."""
        link = f"{self.credential.origin}/agents/chat?mode=agents&agent={quote(str(self.agent['id']), safe='')}"
        if self.session:
            link += f"&thread={quote(self.session, safe='')}"
        return (what if what.endswith((".", "?", "!")) else what + ".") + f" It waits for you in the web chat, {link}" + \
            (f", or run {line}." if line else ".")

    def approval(self, payload: dict, summary: str) -> None:
        """The agent asks for approval: the app's person decides it (session/request_permission), and oo sends their
        decision to the Sunport. An app that answers for itself (AUTO_APPROVING) is never asked, so nothing is allowed
        without a person: the approval waits in the web chat, and the app's person is told where."""
        approval = payload["approvalId"] if isinstance(payload.get("approvalId"), str) else None
        decisions = payload.get("decisions") if isinstance(payload.get("decisions"), list) else []
        offered = [decision for decision in dict.fromkeys(decisions) if decision in DECISIONS] or ["allow", "deny"]
        if approval and self.server.client not in AUTO_APPROVING:
            call = payload["toolCallId"] if isinstance(payload.get("toolCallId"), str) else f"approval-{approval}"
            self.ask(approval, "session/request_permission", {
                "sessionId": self.session, "toolCall": {"toolCallId": call, "title": summary or "Approval", "status": "pending"},
                "options": [DECISIONS[decision] for decision in offered]},
                lambda answer: self.decide(approval, offered, answer))
            return
        self.note(self.approval_waits(approval))

    def approval_waits(self, approval: str | None) -> str:
        """Where an approval waits. What it is for shows there, to whoever may decide it, and not here, which may be a
        room of several people (Buzz)."""
        name = self.agent.get("name") or self.agent["id"]
        return self.waiting(f"{name} asks for your approval.", approval and
                            f"oo chat approve {self.session} {approval} --decision allow (or --decision deny)")

    def decide(self, approval: str, offered: list[str], answer: dict) -> None:
        """The app's answer to an approval: the decision its person chose goes to the Sunport. One they dismissed, or
        that the Sunport didn't take, waits in the web chat. A cancelled turn's needs nothing."""
        result = answer.get("result") if isinstance(answer.get("result"), dict) else {}
        outcome = result.get("outcome") if isinstance(result.get("outcome"), dict) else {}
        if outcome.get("outcome") == "cancelled":
            return
        if outcome.get("outcome") == "selected" and outcome.get("optionId") in offered:
            try:
                self.server.call("POST", f"/chat/threads/{quote(self.session, safe='')}/approvals/"
                                         f"{quote(approval, safe='')}", body={"decision": outcome["optionId"]})
                return
            except (CliError, transport.RequestFailure) as exc:
                print(f"oo acp: the approval {approval} was not decided ({code_of(exc)}).", file=sys.stderr, flush=True)
        with self.lock:
            if not self.answered:
                self.note(self.approval_waits(approval))

    def question(self, payload: dict) -> None:
        """The agent's task question: the app's person answers it in a form (elicitation/create) where the app takes one,
        and oo sends the answer to the Sunport. In an app without forms it waits in the web chat."""
        request = payload.get("inputRequestId")
        questions = payload.get("questions") if isinstance(payload.get("questions"), list) else []
        asked = [question for question in questions if isinstance(question, dict)
                 and isinstance(question.get("id"), str) and isinstance(question.get("question"), str)]
        if not isinstance(request, str) or not asked:
            return
        forms = self.server.capabilities.get("elicitation")
        if isinstance(forms, dict) and isinstance(forms.get("form"), dict):
            name = self.agent.get("name") or self.agent["id"]
            self.ask(request, "elicitation/create", {
                "sessionId": self.session, "mode": "form", "requestedSchema": form(asked),
                "message": asked[0]["question"] if len(asked) == 1 else f"{name} has {len(asked)} questions."},
                lambda answer: self.reply(request, asked, answer))
            return
        self.note(self.question_waits(request, len(asked)))

    def question_waits(self, request: str, count: int) -> str:
        return self.waiting("A task question is pending.",
                            f"oo chat answer {self.session} {request} " + ("--text ANSWER" if count == 1 else "--answers JSON"))

    def reply(self, request: str, asked: list[dict], answer: dict) -> None:
        """The app's answer to a question: a whole one goes to the Sunport (POST /api/v1/chat/threads/:id/questions/:id/
        answer). One declined, dismissed, left part done or not taken waits in the web chat."""
        result = answer.get("result") if isinstance(answer.get("result"), dict) else {}
        content = result.get("content") if result.get("action") == "accept" and isinstance(result.get("content"), dict) else {}
        answers = {}
        for question in asked:
            given = content.get(question["id"])
            values = [value for value in (given if isinstance(given, list) else [given])
                      if isinstance(value, str) and value.strip()]
            if values:
                answers[question["id"]] = values
        if len(answers) == len(asked):
            try:
                self.server.call("POST", f"/chat/threads/{quote(self.session, safe='')}/questions/"
                                         f"{quote(request, safe='')}/answer", body={"answers": answers})
                return
            except (CliError, transport.RequestFailure) as exc:
                print(f"oo acp: the question {request} was not answered ({code_of(exc)}).", file=sys.stderr, flush=True)
        with self.lock:
            if not self.answered:
                self.note(self.question_waits(request, len(asked)))

    def ask(self, key: str, method: str, params: dict, then) -> None:
        """A request of oo's to the app for the approval or question `key`, which `then` hears the answer to."""
        self.asked[key] = self.server.ask(method, params, then)

    def withdraw(self, key: object) -> None:
        ident = self.asked.pop(key, None) if isinstance(key, str) else None
        if ident:
            self.server.withdraw(ident)

    def retitle(self) -> None:
        """Tell the app the conversation's name once it has a new one: its agent names it after first answering, or a
        person renames it, and neither is an event of the run (thread_renamed is the conversation's)."""
        try:
            thread = self.server.call("GET", f"/chat/threads/{quote(self.session, safe='')}", "fields=thread").get("thread")
        except (CliError, transport.RequestFailure) as exc:
            print(f"oo acp: the name of {self.session} was not read ({code_of(exc)}).", file=sys.stderr, flush=True)
            return
        title = thread.get("title") if isinstance(thread, dict) else None
        if not isinstance(title, str) or not title or title == self.state.title:
            return
        self.state.title = title
        with self.lock:
            if not self.answered:
                self.server.update(self.session, {"sessionUpdate": "session_info_update", "title": title})

    def cancel(self) -> None:
        """session/cancel: stop the run, then answer cancelled. A turn not yet accepted stops itself once it is
        (follow); the run's events that were not read by then are left, as the app stopped it."""
        with self.lock:
            self.cancelled, run = True, self.run
        if run:
            self.stop()
            self.answer("cancelled")

    def stop(self) -> None:
        """Ask the Sunport to stop the turn's run: it answers once the runtime confirmed it stopped."""
        try:
            auth.request(self.credential.origin, "POST", f"/api/v1/chat/threads/{quote(self.session, safe='')}/abort",
                         token=self.credential.token, body={"runtime_run_id": self.run})
        except (CliError, transport.RequestFailure) as exc:
            print(f"oo acp: the turn in {self.session} was not stopped ({code_of(exc)}).", file=sys.stderr, flush=True)

    def answer(self, stopped: str | None = None, error: Failure | None = None) -> None:
        """Answer session/prompt once: after a cancel, always cancelled. oo's requests for the turn that still wait are
        withdrawn first, as a turn's requests come before its answer. The session takes a new prompt from then."""
        with self.lock:
            if self.answered:
                return
            self.answered = True
            self.server.turns.pop(self.session, None)
            for ident in self.asked.values():
                self.server.withdraw(ident)
            if self.cancelled:
                stopped, error = "cancelled", None
            self.server.write(error.answer(self.ident) if error else
                              {"jsonrpc": "2.0", "id": self.ident, "result": {"stopReason": stopped}})


class Server:
    """oo acp: the app's requests, read one at a time from standard input; each prompt's turn runs on a thread of its
    own, so a cancel can reach it."""

    def __init__(self, wanted: str, out, sunport: str | None = None, token_file: str | None = None):
        self.wanted, self.out, self.sunport, self.token_file = wanted, out, sunport, token_file
        self.lock = threading.Lock()
        # The running turn of each session that has one.
        self.turns: dict[str, Turn] = {}
        # The sessions session/new made that have had no prompt yet (close).
        self.unprompted: set[str] = set()
        self.sessions: dict[str, Session] = {}
        # What the app said of itself (initialize): its capabilities, its name, and the `via` each conversation it starts
        # records; none for a name the Sunport takes no slug of.
        self.capabilities: dict = {}
        self.client: str | None = None
        self.via: dict | None = None
        # oo's requests to the app that wait for its answer, each with what hears it.
        self.pending: dict[str, object] = {}
        self.ids = itertools.count(1)
        self.credential = self.agent = None

    def write(self, message: dict) -> None:
        with self.lock:
            self.out.write(json.dumps(message, ensure_ascii=False) + "\n")
            self.out.flush()

    def update(self, session: str, update: dict) -> None:
        self.write({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": session, "update": update}})

    def ask(self, method: str, params: dict, then) -> str:
        """Send the app a request of oo's; its answer goes to `then` on a thread of its own, so oo reads on meanwhile."""
        ident = f"oo-{next(self.ids)}"
        self.pending[ident] = then
        self.write({"jsonrpc": "2.0", "id": ident, "method": method, "params": params})
        return ident

    def withdraw(self, ident: str) -> None:
        """A request of oo's that waits no more ($/cancel_request), so the app stops asking its person."""
        if self.pending.pop(ident, None):
            self.write({"jsonrpc": "2.0", "method": "$/cancel_request", "params": {"requestId": ident}})

    def target(self):
        """Who acts, as every oo command picks it, and the agent --agent names: found once, when a session needs them."""
        if self.agent is None:
            try:
                self.credential = credentials.resolve(self.sunport, self.token_file)
            except CliError as exc:
                error = exc.result["error"]
                raise Failure(AUTH_REQUIRED, error["message"], {"code": error["code"]}) from None
            self.agent = agents.one_agent(self.credential, self.wanted)
        return self.credential, self.agent

    def call(self, method: str, path: str, *queries: str, body: dict | None = None) -> dict:
        """One request to the Sunport's API (/api/v1) as who acts here, and its answer."""
        credential, _ = self.target()
        raw = transport.run_buffered(transport.Request(
            method=method, path="/api/v1" + path, queries=queries, base_url=credential.origin, token=credential.token,
            json_value=body, max_response_bytes=transport.MAX_RESPONSE_BYTES))
        try:
            value = transport.decode_json(raw) if raw else {}
        except (ValueError, UnicodeError):
            value = None
        if not isinstance(value, dict):
            raise CliError("invalid_response", "The Sunport returned an invalid answer.")
        return value

    def read(self, source) -> None:
        """Answer the app's messages until it closes standard input, then close. A turn still running then goes on in the
        Sunport, as in the web chat."""
        try:
            for raw in source:
                try:
                    line = raw.decode("utf-8") if isinstance(raw, bytes) else raw
                    message = json.loads(line) if line.strip() else None
                except ValueError:
                    self.write(Failure(PARSE_ERROR, "Parse error").answer(None))
                    continue
                if message is not None:
                    self.handle(message)
        finally:
            self.close()

    def close(self) -> None:
        """Delete the conversations of the sessions that never got a prompt, which an app opens before anyone types:
        none is left empty in the chat list. session/new makes its conversation at once, as the Sunport takes no id oo
        would choose for one, and the session's id is the conversation's."""
        for session in sorted(self.unprompted):
            try:
                auth.request(self.credential.origin, "DELETE", f"/api/v1/chat/threads/{quote(session, safe='')}",
                             token=self.credential.token)
            except (CliError, transport.RequestFailure) as exc:
                print(f"oo acp: the unused conversation {session} was not deleted ({code_of(exc)}).", file=sys.stderr,
                      flush=True)

    def handle(self, message: object) -> None:
        """One message from the app: a request is answered, here or by its turn; a notification never is; an answer to a
        request of oo's goes to what waits for it."""
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            self.write(Failure(INVALID_REQUEST, "Invalid request").answer(None))
            return
        method, ident = message.get("method"), message.get("id")
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        if method is None:
            then = self.pending.pop(ident, None) if isinstance(ident, str) else None
            if then:
                threading.Thread(target=then, args=(message,), daemon=True).start()
            return
        if not isinstance(method, str):
            return
        if "id" not in message:
            session = params.get("sessionId")
            turn = self.turns.get(session) if method == "session/cancel" and isinstance(session, str) else None
            if turn:
                turn.cancel()
            return
        try:
            if method == "session/prompt":
                # Its turn answers it.
                self.prompt(ident, params)
                return
            handler = {"initialize": self.initialize, "session/new": self.new_session, "session/load": self.load_session,
                       "session/resume": self.resume_session, "session/list": self.list_sessions,
                       "session/close": self.close_session, "session/set_config_option": self.set_option}.get(method)
            if handler is None:
                raise Failure(METHOD_NOT_FOUND, f"Method not found: {method}")
            result = handler(params)
        except Failure as exc:
            self.write(exc.answer(ident))
            return
        except (CliError, transport.RequestFailure) as exc:
            self.write(failure(exc).answer(ident))
            return
        self.write({"jsonrpc": "2.0", "id": ident, "result": result})

    def initialize(self, params: dict) -> dict:
        """oo's side of the handshake: ACP 1, which an app that asks for a later one may refuse. Prompts are text and
        links; sessions load, list, resume and close; no sign-in is offered: oo uses its own."""
        info = params["clientInfo"] if isinstance(params.get("clientInfo"), dict) else {}
        self.capabilities = params["clientCapabilities"] if isinstance(params.get("clientCapabilities"), dict) else {}
        self.client = info["name"] if isinstance(info.get("name"), str) else None
        title = via_text(info.get("title"), VIA_TITLE)
        self.via = {"client": self.client, **({"title": title} if title else {})} \
            if self.client and VIA_CLIENT.fullmatch(self.client) else None
        return {"protocolVersion": PROTOCOL_VERSION,
                "agentCapabilities": {"loadSession": True,
                                      "promptCapabilities": {"image": False, "audio": False, "embeddedContext": False},
                                      "sessionCapabilities": {"list": {}, "resume": {}, "close": {}}},
                "authMethods": [], "agentInfo": {"name": "openorange", "title": "OpenOrange", "version": __version__}}

    def new_session(self, params: dict) -> dict:
        """A new conversation with the agent; the session's id is its thread's. It records the app it came through and,
        where the app says (_meta.openorange.place), where in it the session is, as the web chat shows them. The app's
        folder and MCP servers stay on this computer: the agent works on the Sunport with its own."""
        credential, agent = self.target()
        meta = params["_meta"] if isinstance(params.get("_meta"), dict) else {}
        ours = meta["openorange"] if isinstance(meta.get("openorange"), dict) else {}
        place = via_text(ours.get("place"), VIA_PLACE)
        via = {**self.via, **({"place": place} if place else {})} if self.via else None
        thread = auth.request(credential.origin, "POST", "/api/v1/chat/threads", token=credential.token,
                              body={"agent_id": agent["id"], **({"via": via} if via else {})}).get("thread")
        if not isinstance(thread, dict) or not isinstance(thread.get("id"), str):
            raise CliError("invalid_response", "The Sunport returned an invalid conversation.")
        self.unprompted.add(thread["id"])
        return {"sessionId": thread["id"], **self.configured(thread["id"], None)}

    def configured(self, session: str, title: str | None) -> dict:
        """Keep the session with the models its conversation may switch to, and answer the app's choices of them."""
        try:
            offered = self.call("GET", f"/chat/threads/{quote(session, safe='')}/models", "available=true")
        except (CliError, transport.RequestFailure) as exc:
            # A runtime that picks its own model offers no choice; anything else the Sunport refused is told here.
            offered = {}
            if code_of(exc) != "model_selection_unsupported":
                print(f"oo acp: the models of {session} were not read ({code_of(exc)}).", file=sys.stderr, flush=True)
        self.sessions[session] = Session(title, offered)
        options = self.sessions[session].options()
        return {"configOptions": options} if options else {}

    def conversation(self, params: dict, *queries: str) -> tuple[str, dict]:
        """The session's conversation, as GET /api/v1/chat/threads/:id has it: one with this agent."""
        session = session_of(params)
        _, agent = self.target()
        found = self.call("GET", f"/chat/threads/{quote(session, safe='')}", *queries)
        if not isinstance(found.get("thread"), dict) or found["thread"].get("agent_id") != agent["id"]:
            raise Failure(NOT_FOUND, f"{agent.get('name') or agent['id']} has no conversation {session} here.")
        return session, found

    def load_session(self, params: dict) -> dict:
        """session/load: an earlier conversation with the agent, its messages sent as the app's history (the person's
        and the agent's), then its choices. Opening it marks it read, as in the web chat."""
        session, found = self.conversation(params)
        for message in found.get("messages") or ():
            if not isinstance(message, dict):
                continue
            content = message.get("content_json") if isinstance(message.get("content_json"), dict) else {}
            text = content["text"] if isinstance(content.get("text"), str) else message.get("content_preview")
            kind = {"user": "user_message_chunk", "assistant": "agent_message_chunk"}.get(message.get("role"))
            if kind and isinstance(text, str) and text:
                self.update(session, {"sessionUpdate": kind, "messageId": message.get("id"),
                                      "content": {"type": "text", "text": text}})
        return self.configured(session, found["thread"].get("title"))

    def resume_session(self, params: dict) -> dict:
        """session/resume: an earlier conversation with the agent, without its history; then its choices."""
        session, found = self.conversation(params, "fields=thread")
        return self.configured(session, found["thread"].get("title"))

    def list_sessions(self, params: dict) -> dict:
        """session/list: the agent's conversations with whoever acts here, newest first, a page of the Sunport's at a
        time. None is in a folder of the app's, as the agent works on the Sunport: each is listed under the folder the
        app asks for."""
        _, agent = self.target()
        cursor = params.get("cursor")
        page = self.call("GET", "/chat/threads", f"agent_id={agent['id']}", "kind=direct", "order=created", "fields=list",
                         "include=first_message", *((f"cursor={cursor}",) if isinstance(cursor, str) else ()))
        cwd = params["cwd"] if isinstance(params.get("cwd"), str) else "/"
        sessions = []
        for thread in page.get("threads") or ():
            if isinstance(thread, dict) and isinstance(thread.get("id"), str):
                first = thread.get("first_message") if isinstance(thread.get("first_message"), dict) else {}
                sessions.append({"sessionId": thread["id"], "cwd": cwd,
                                 "title": thread.get("title") or first.get("content_preview"),
                                 "updatedAt": thread.get("last_message_at") or thread.get("created_at")})
        more = page.get("next_cursor")
        return {"sessions": sessions, **({"nextCursor": more} if isinstance(more, str) else {})}

    def close_session(self, params: dict) -> dict:
        """session/close: its turn stops, as session/cancel stops one, and oo forgets the session. The conversation
        stays, as the web chat has it."""
        session = session_of(params)
        turn = self.turns.get(session)
        if turn:
            turn.cancel()
        self.sessions.pop(session, None)
        return {}

    def set_option(self, params: dict) -> dict:
        """session/set_config_option: the model, or how hard it thinks, for the session's next turns."""
        session = session_of(params)
        if session not in self.sessions:
            self.configured(session, None)
        self.sessions[session].choose(params.get("configId"), params.get("value"))
        return {"configOptions": self.sessions[session].options()}

    def prompt(self, ident, params: dict) -> None:
        """Start the session's turn on a thread of its own; one at a time in a session."""
        session = session_of(params)
        text = prompt_text(params.get("prompt"))
        if session in self.turns:
            raise Failure(INVALID_REQUEST, "A turn is still running in this session: wait for it, or cancel it.")
        credential, agent = self.target()
        self.unprompted.discard(session)
        turn = self.turns[session] = Turn(self, ident, session, credential, agent, self.sessions.setdefault(session, Session()))
        threading.Thread(target=turn.go, args=(text,), daemon=True).start()


def run(args) -> int:
    # An app that stops oo acp with a signal instead of closing its input still has the unused conversations deleted:
    # the signal ends the read as an exit, and read's close runs.
    for name in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: sys.exit(0))
    Server(args.agent, sys.stdout, getattr(args, "sunport", None), getattr(args, "token_file", None)) \
        .read(getattr(sys.stdin, "buffer", sys.stdin))
    return 0
