"""oo-session-hook: no credentials, chat messages, tool arguments or output leave this plugin."""
import atexit
import json
import os
import subprocess
import threading
import time

OO_COMMAND = __OO_COMMAND__


def register(ctx):
    local = set()
    folders = {}
    sequence = 0
    sequence_lock = threading.Lock()

    def send(event, payload):
        nonlocal sequence
        if os.environ.get("OO_HOOKS") == "0":
            return
        with sequence_lock:
            sequence = max(sequence + 10, time.time_ns() // 1000)
            seq = sequence
        payload["pid"] = os.getpid()
        try:
            child = subprocess.Popen([*OO_COMMAND, "session", "hook", event, "--harness", "hermes", "--seq", str(seq)],
                                     stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, start_new_session=True)
            child.stdin.write(json.dumps(payload).encode())
            child.stdin.close()
            threading.Thread(target=child.wait, daemon=True).start()
        except Exception:
            pass

    def observe(event, **kwargs):
        session = kwargs.get("session_id")
        if not isinstance(session, str) or not session:
            return
        if event == "pre_llm_call":
            if kwargs.get("platform", "") not in {"", "cli"}:
                return
            if session not in local:
                local.add(session)
                send("on_session_start", {"session_id": session, "cwd": folders.get(session, os.getcwd())})
        if session not in local:
            return
        payload = {"session_id": session, "cwd": folders.get(session, os.getcwd())}
        if event == "on_session_end":
            payload.update(completed=bool(kwargs.get("completed")), failed=bool(kwargs.get("failed")),
                           interrupted=bool(kwargs.get("interrupted")))
        if event == "post_tool_call":
            if kwargs.get("tool_name") not in {"todo_list", "todo"} or kwargs.get("status") not in {None, "ok"}:
                return
            result = kwargs.get("result")
            try:
                result = json.loads(result) if isinstance(result, str) else result
                todos = result.get("todos")
                if not isinstance(todos, list):
                    return
                step = next((t.get("content", "") for t in todos if t.get("status") == "in_progress"), "")
                payload.update(tool_name=kwargs["tool_name"], result={"todos": [{"status": "in_progress",
                    "content": " ".join(step.split())[:200]}] if step else []})
            except (ValueError, AttributeError, TypeError):
                return
        send(event, payload)
        if event in {"on_session_finalize", "on_session_delete"}:
            local.discard(session)
            folders.pop(session, None)

    def started(session_id=None, **_kwargs):
        if isinstance(session_id, str) and session_id:
            folders[session_id] = os.getcwd()

    # on_session_start has no platform: defer its report until pre_llm_call proves this is a local CLI turn.
    ctx.register_hook("on_session_start", started)
    for event in ("pre_llm_call", "post_tool_call", "on_session_end", "on_human_input_request",
                  "on_human_input_resolved", "on_session_finalize", "on_session_delete"):
        ctx.register_hook(event, lambda _event=event, **kw: observe(_event, **kw))
    atexit.register(lambda: [send("exit", {"session_id": session}) for session in local])
