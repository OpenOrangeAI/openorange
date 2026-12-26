"""Submit typed API jobs and observe their actual terminal result."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time
from urllib.parse import quote

from . import auth, credentials, portable, transport
from .credentials import Credential
from .errors import CliError
from .job_actions import JOB_ACTIONS

# Each read asks the API to hold it until the job finishes, for at most this
# long (GET /api/v1/jobs/:id?wait=). A Sunport from before that answers at
# once, and the wait then reads once per --interval.
_WAIT_SECONDS = 30
# Time for the API to answer once a held read ends.
_WAIT_MARGIN_SECONDS = 15
# A job's submission and a VM access request may be held as long as a read, while the API waits for a new agent list
# to find an agent's VM: how long oo waits for their answer.
HELD_SECONDS = _WAIT_SECONDS + _WAIT_MARGIN_SECONDS
# A job the Sunport's update holds this long is worth a word; one that starts within it isn't.
_UPDATE_NOTE_SECONDS = 60


def families() -> str:
    """Each job family with its actions, as the action table names them: what oo jobs run --help lists."""
    listed: dict[str, list[str]] = {}
    for job in JOB_ACTIONS.values():
        for words in job["familyActions"]:
            family, action = words.split(" ", 1)
            if action not in listed.setdefault(family, []):
                listed[family].append(action)
    return "\n".join(f"  {family}: {', '.join(actions)}" for family, actions in listed.items())


def parameters(values: list[str], source: str | None) -> dict:
    result = {}
    if source:
        if not source.startswith("@") or len(source) < 2:
            raise CliError("invalid_parameters", "Use --json @FILE or --json @-.")
        if source == "@-":
            raw = sys.stdin.read(1024 * 1024 + 1)
        else:
            with Path(source[1:]).open() as handle:
                raw = handle.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise CliError("invalid_parameters", "Parameters exceed the size limit.")
        try:
            result = transport.decode_json(raw.encode())
        except (ValueError, UnicodeError):
            raise CliError("invalid_parameters", "Parameters must be a JSON object.") from None
        if not isinstance(result, dict):
            raise CliError("invalid_parameters", "Parameters must be a JSON object.")
    for item in values:
        key, separator, value = item.partition("=")
        if not separator or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) or key in result:
            raise CliError("invalid_parameters", "Use unique key=value parameters or --json @FILE.")
        try:
            result[key] = transport.decode_json(value.encode())
        except (ValueError, UnicodeError):
            result[key] = value
    return result


def run(args, credential: Credential) -> int:
    if args.group == "run" or args.resource_command == "run":
        if args.group == "run":
            if not re.fullmatch(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_.-]*", args.capability):
                raise CliError("invalid_capability", "Use a registered job name such as agents.create.")
            result = submit(credential, args.capability, parameters(args.params, args.json_source))
        else:
            if (not re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_-]*)?", args.family)
                    or not re.fullmatch(r"[a-z][a-z0-9-]*", args.action)):
                raise CliError("invalid_job_family", "Use a job family and one of its actions, such as backups snapshot.")
            params = parameters(args.params, args.json_source)
            if (args.family, args.action) == ("agents.config", "get"):
                # It queues no job: the Sunport answers at once with the agent's config report.
                print(json.dumps(auth.request(credential.origin, "POST", "/api/v1/jobs", token=credential.token,
                                              body={"capability": args.family, "action": args.action, "params": params})))
                return 0
            result = submit(credential, args.family, params, action=args.action)
        job = result["job"]
        if args.wait:
            return wait(credential, job["id"], args.timeout, args.interval, token_file=getattr(args, "token_file", None),
                        conversation_bound=result.get("conversationBound"))
        print(json.dumps(result))
        return 0
    if args.resource_command == "wait":
        return wait(credential, args.id, args.timeout, args.interval, token_file=getattr(args, "token_file", None))
    cancelling = args.resource_command == "cancel"
    path = "/api/v1/jobs/" + quote(args.id, safe="") + ("/cancel" if cancelling else "")
    result = auth.request(credential.origin, "POST" if cancelling else "GET", path, token=credential.token)
    _job(result, args.id)
    print(json.dumps(result))
    return 0


def risky_job(args) -> str | None:
    """What oo run and oo jobs run ask first when the action table marks their job risky: any use of it, as these
    commands don't tell its uses apart."""
    if args.group == "run":
        name, risky = args.capability, JOB_ACTIONS.get(args.capability, {}).get("risky", False)
    else:
        name = f"{args.family} {args.action}"
        risky = any(job["risky"] for job in JOB_ACTIONS.values() if name in job["familyActions"])
    return f"Run {name}?" if risky else None


def submit(credential: Credential, capability: str, params: dict, *,
           sensitive: str | tuple[str, ...] | None = None, action: str | None = None) -> dict:
    """Queue a job, or with action one of a job family's actions (agents.config set).

    A secret among its params, such as a bot token, is named as sensitive: never shown back.
    """
    body = {"capability": capability, **({"action": action} if action else {}), "params": params}
    # Only the runtime supplies a receipt, to the current turn's commands.
    receipt = os.environ.get("OPENORANGE_JOB_CONVERSATION_RECEIPT")
    if receipt:
        body["conversationReceipt"] = receipt
    result = auth.request(credential.origin, "POST", "/api/v1/jobs", token=credential.token, body=body, sensitive=sensitive,
                          held_seconds=HELD_SECONDS)
    _job(result)
    return result


_EXIT_STATUS = {"succeeded": 0, "failed": 1, "cancelled": 1}
_VM_EXEC = {"hosts.vm-exec", "hosts.vm-agent-exec"}


@dataclass(frozen=True)
class WorkflowWait:
    effect_receipt: Path | None


WORKFLOW_WAIT: WorkflowWait | None = None


def _job(result: dict, expected: str | None = None) -> dict:
    job = result.get("job")
    if (not isinstance(job, dict) or not isinstance(job.get("id"), str)
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}", job["id"])
        or job.get("status") not in {"queued", "running", *_EXIT_STATUS}
        or expected is not None and job["id"] != expected):
        raise CliError("invalid_job_response", "Invalid job response; submitted work may still exist.")
    return job


def finish(args, credential: Credential, submitted: dict) -> int:
    """A command's accepted job: printed as accepted with --no-wait, otherwise followed to its end."""
    if args.no_wait:
        print(json.dumps(submitted))
        return 0
    return wait(credential, submitted["job"]["id"], args.timeout, args.interval, token_file=getattr(args, "token_file", None),
                conversation_bound=submitted.get("conversationBound"))


def wait(credential: Credential, job_id: str, timeout: float, interval: float, *, token_file: str | None = None,
         conversation_bound: bool | None = None) -> int:
    result = follow(credential, job_id, timeout, interval, token_file=token_file, conversation_bound=conversation_bound,
                    completes_command=True)
    job = result["job"]
    output = job.get("result")
    if job.get("capability") in _VM_EXEC and isinstance(output, dict) and output.get("truncated") is True:
        stdout, stderr = output.get("stdoutBytes"), output.get("stderrBytes")
        if type(stdout) is int and type(stderr) is int:
            print(f"VM command output was shortened (stdout: {stdout} bytes, stderr: {stderr} bytes).", file=sys.stderr)
        _vm_log_hint(output)
    print(json.dumps(result))
    return exit_status(result)


def _vm_log_hint(output: dict) -> None:
    log = output.get("log")
    if not isinstance(log, dict):
        print("Use oo vm exec --background to keep the full log on the VM.", file=sys.stderr)
        return
    agent = output.get("agent")
    name = agent or output.get("vm")
    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", name):
        return
    for stream in ("stdout", "stderr"):
        path = log.get(stream + "Path")
        if isinstance(path, str) and re.fullmatch(r"/[A-Za-z0-9/_-]+/" + stream, path):
            root = "--agent --root " if agent else ""
            target = f"--agent {name}" if agent else name
            print(f"oo vm cp {root}--continue {name}:{path} .\noo vm exec {target} -- tail -n 200 {path}", file=sys.stderr)


def exit_status(result: dict) -> int:
    """0 succeeded, 1 failed or cancelled, 124 still queued or running when the wait ended."""
    return _EXIT_STATUS.get(result["job"].get("status"), 124)


def wait_command(sunport: str, job_id: str, *, token_file: str | None = None) -> list[str]:
    command = ["oo", "--sunport", sunport]
    if token_file:
        command.extend(["--token-file", token_file])
    return [*command, "jobs", "wait", job_id]


def _timeout_hint(credential: Credential, job_id: str, token_file: str | None) -> str:
    # An address alone could select another profile on the same Sunport. Never replay the original action.
    sunport = credential.profile or credential.origin
    # Keep terminal controls and option-like values out of pasted commands.
    # Windows list2cmdline quotes spaces but doesn't escape shell metacharacters.
    for value in (sunport, token_file):
        if value and (not value.isprintable() or value.startswith("-") or credential.token in value
                      or portable.WINDOWS and not re.fullmatch(r"[\w .:/\\-]+", value)):
            return f"Use oo jobs wait with the same connection options and job ID {job_id}."
    command = wait_command(sunport, job_id, token_file=token_file)
    line = subprocess.list2cmdline(command) if portable.WINDOWS else shlex.join(command)
    return f"To keep waiting for this job, run\n{line}"


def follow(credential: Credential, job_id: str, timeout: float, interval: float, *, token_file: str | None = None,
           conversation_bound: bool | None = None, completes_command: bool = False) -> dict:
    """Follow a job; record it for workflow resume only if its success is the command's success."""
    if completes_command and WORKFLOW_WAIT is not None and WORKFLOW_WAIT.effect_receipt is not None:
        credentials.atomic_write(WORKFLOW_WAIT.effect_receipt, {"job": job_id, "budget": timeout, "interval": interval})
    try:
        deadline = time.monotonic() + timeout
        result = poll(credential, job_id, timeout, interval, conversation_bound)
        if completes_command:
            result = _follow_vm_exec(credential, result, deadline, interval)
    except (CliError, transport.RequestFailure, OSError, UnicodeError, KeyboardInterrupt):
        # Preserve the accepted ID even when the transport or the user stops
        # polling. Keep stdout's single terminal result contract unchanged.
        resume = wait_command(credential.origin, job_id, token_file=token_file)
        print(json.dumps({"job": {"id": job_id}, "resume": resume, "message": "Polling stopped; remote work was not cancelled."}), file=sys.stderr)
        raise
    # Only the command's own job. A workflow has its own resume, and a runtime's identity can't be pasted.
    job = result["job"]
    progress = job.get("result")
    background = job.get("capability") in _VM_EXEC and isinstance(progress, dict) and progress.get("status") in {
        "started", "start_unconfirmed", "exec_pending", "exec_running",
    }
    if (completes_command and WORKFLOW_WAIT is None and job.get("status") in {"queued", "running"}
            and (background or sys.stderr.isatty()) and credential.source not in {"run", "agent"}):
        print(_timeout_hint(credential, job_id, token_file), file=sys.stderr)
    return result


def _follow_vm_exec(credential: Credential, launch: dict, deadline: float, interval: float) -> dict:
    job = launch["job"]
    receipt = job.get("result")
    if job.get("capability") not in _VM_EXEC or not isinstance(receipt, dict):
        return launch
    if receipt.get("status") not in {"started", "start_unconfirmed"}:
        return launch
    handle = receipt.get("handle")
    target = "agent" if job["capability"] == "hosts.vm-agent-exec" else "vm"
    if (not isinstance(handle, dict) or handle.get("id") != job["id"]
            or not isinstance(handle.get(target), str)):
        raise CliError("invalid_job_response", "Invalid background VM command handle.")
    capability = job["capability"] + "-status"
    params = {target: handle[target], "execId": handle["id"]}
    progress = receipt
    while time.monotonic() < deadline:
        asked = time.monotonic()
        try:
            submitted = submit(credential, capability, params)
        except transport.RequestFailure as error:
            body = error.details.get("body")
            if not isinstance(body, dict) or body.get("error") != "job_in_flight":
                raise
        else:
            report = poll(credential, submitted["job"]["id"], deadline - time.monotonic(), interval)["job"]
            if report.get("status") in _EXIT_STATUS and report.get("error_code") not in {
                "runner_abandoned", "interrupted_by_urgent_update", "executor_lease_unavailable",
            }:
                progress = {**(report.get("result") or {}), "handle": handle}
                status = progress.get("status")
                if status not in {"exec_pending", "exec_running"}:
                    finished = {**job, **report, "id": job["id"], "capability": job["capability"], "result": progress}
                    if status == "cancelled":
                        finished["status"] = "cancelled"
                    return {**launch, "job": finished}
        time.sleep(max(0, min(asked + interval, deadline) - time.monotonic()))
    return {**launch, "job": {**job, "status": "running", "result": progress},
            "error": {"code": "timeout", "message": "Timed out waiting for the VM command."}}


def poll(credential: Credential, job_id: str, timeout: float, interval: float, conversation_bound: bool | None = None) -> dict:
    """The job's last read, once it ends or timeout passes. It prints nothing but the note a wait of over a minute for
    an update gives; follow also prints how to resume when polling stops."""
    started = time.monotonic()
    deadline = started + timeout
    path = "/api/v1/jobs/" + quote(job_id, safe="")
    result = {"job": {"id": job_id}}
    noted = False
    first_running = True
    while time.monotonic() < deadline:
        asked = time.monotonic()
        held = max(1, min(_WAIT_SECONDS, int(deadline - asked)))
        raw = transport.run_buffered(transport.Request(
            method="GET", path=path, queries=(f"wait={held}",), base_url=credential.origin, token=credential.token,
            timeout_seconds=held + _WAIT_MARGIN_SECONDS, max_time_seconds=held + _WAIT_MARGIN_SECONDS,
        ))
        try:
            result = transport.decode_json(raw)
            if not isinstance(result, dict):
                raise ValueError
        except (ValueError, UnicodeError):
            raise CliError("invalid_job_response", "Invalid job response.") from None
        job = _job(result, job_id)
        if isinstance(conversation_bound, bool):
            result["conversationBound"] = conversation_bound
        if job["status"] in _EXIT_STATUS:
            return result
        if WORKFLOW_WAIT is not None and job["status"] == "queued":
            deadline = time.monotonic() + timeout + interval
        elif WORKFLOW_WAIT is not None and first_running:
            deadline = time.monotonic() + timeout
            first_running = False
        update = _update(result)
        if update is not None and not noted and (
            "estimatedStartAt" in update or time.monotonic() - started >= _UPDATE_NOTE_SECONDS
        ):
            # Said once, while the wait goes on, so whoever runs it can tell the person when the job runs.
            noted = True
            finish = "Still waiting." if "estimatedStartAt" in update else "It runs right after; still waiting."
            print(json.dumps({"job": {"id": job_id, "status": job["status"]}, "waitingFor": result["waitingFor"],
                              "message": f"The job is queued: {update_wait(update)}. {finish}"}),
                  file=sys.stderr)
        time.sleep(max(0, min(asked + interval, deadline) - time.monotonic()))
    return {**result, "error": {"code": "timeout", "message": _timeout_message(result)}}


def _update(result: dict) -> dict | None:
    """The Sunport update holding a queued job."""
    ahead = result.get("waitingFor")
    if result["job"].get("status") == "queued" and isinstance(ahead, dict) and isinstance(ahead.get("update"), dict):
        return ahead["update"]
    return None


# What an update does in each of its steps (waitingFor.update.step).
_UPDATE_STEPS = {
    "reconciling": "checking the current installation",
    "host_prerequisites": "preparing the server",
    "bundle_install": "copying the new release",
    "waiting_executor": "waiting for active jobs",
    "configuration": "applying the settings",
    "database": "updating the database",
    "services": "restarting services",
    "finalization": "finishing up",
    "agent_refresh": "refreshing agents",
}


def update_wait(update: dict) -> str:
    """What a job queued during the Sunport's update waits for, from its read's waitingFor.update: the release, when
    the update started, what it does now and about when it ends, as far as the Sunport can tell."""
    version = update.get("version")
    release = f" to {version}" if isinstance(version, str) and version else ""
    percent = update.get("percent")
    step = update.get("step")
    if type(percent) is int and 0 <= percent < 100:
        text = f"the Sunport is updating{release} ({percent}% complete)"
        label = _UPDATE_STEPS.get(step) if isinstance(step, str) else None
        return f"{text}, {label}" if label else text
    if "estimatedStartAt" in update:
        start = _utc_clock(update["estimatedStartAt"])
        return (f"the Sunport is updating{release} and expects to resume starting jobs about {start}" if start
                else f"the Sunport is updating{release} and has paused new jobs")
    text = "waiting for the update" + release + " to finish"
    started = _utc_clock(update.get("startedAt"))
    if started is None:
        return text  # A Sunport from before it said more.
    step = update.get("step")
    step = _UPDATE_STEPS.get(step) if isinstance(step, str) else None
    agents = update.get("agents")
    if step and isinstance(agents, dict) and type(agents.get("done")) is int and type(agents.get("total")) is int:
        step += f", {agents['done']} of {agents['total']} done"
    text += f" (started {started}" + (f"; now {step}" if step else "") + ")"
    end = _utc_clock(update.get("estimatedEndAt"))
    return text + (f", about {end}" if end else ", no estimate yet")


def _utc_clock(value) -> str | None:
    """An API time as a clock in UTC, such as 21:40 UTC."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment.astimezone(timezone.utc).strftime("%H:%M UTC") if moment.tzinfo else None


def _timeout_message(result: dict) -> str:
    """Say what the job is still doing, from the API's last read of it."""
    status = result["job"].get("status")
    ahead = result.get("waitingFor")
    update = _update(result)
    if status == "running":
        state = "the job is still running"
    elif update is not None:
        state = "the job is still queued: " + update_wait(update)
    elif status == "queued" and isinstance(ahead, dict) and ahead.get("capability"):
        state = (f"the job is still queued: it starts after {ahead['capability']} {ahead.get('agent_id')} "
                 f"(job {ahead.get('id')}), which is still running")
    elif status == "queued" and isinstance(ahead, dict):
        state = "the job is still queued: it starts after another job that is still running"
    elif status == "queued":
        state = "the job is still queued: the Sunport has not started it yet"
    else:
        return "Timed out waiting; remote work was not cancelled."
    return f"Timed out waiting; {state}. Remote work was not cancelled."
