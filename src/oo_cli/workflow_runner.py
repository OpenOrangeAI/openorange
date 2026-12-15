"""Plan a workflow and journal each effect before moving to the next one."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import os
import signal
import stat
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

from . import __version__, confirm, credentials, portable
from .errors import CliError
from .workflow_catalog import private_dir, root
from . import workflow_secrets, workflow_sources
from .workflow_model import Workflow, invalid, require
from .workflow_values import UNKNOWN, render, string
from .workflows import child_command, credential_id, effect_receipt_path, parse_oo, print_json


RUN_ID = re.compile(r"r-[0-9]{8}-[0-9]{6}-[0-9a-f]{12}\Z")
DONE = {"succeeded", "continued", "skipped_by_request"}
NOT_STARTED = {"command_not_started", "confirmation_required", "until_timeout"}
MATTERMOST_ACCOUNT = re.compile(r"mattermost:\$\{\{\s*(steps\.[A-Za-z_][\w-]*\.output\.id)\s*\}\}\Z")


def vault():
    private_dir(credentials.config_root())
    return private_dir(private_dir(root()) / "runs")


def load_record(run_id):
    require(RUN_ID.fullmatch(run_id), "Invalid run ID.")
    try:
        filename = vault() / run_id / "run.json"
        with os.fdopen(os.open(filename, os.O_RDONLY | portable.NOFOLLOW | portable.NONBLOCK), encoding="utf-8") as file:
            info = os.fstat(file.fileno())
            require(stat.S_ISREG(info.st_mode) and portable.private(info), "A run record must be a private regular file.")
            return json.load(file)
    except (OSError, ValueError):
        raise invalid("Cannot read the saved run with that ID.") from None


def records(run_id):
    if run_id is not None:
        return {key: value for key, value in load_record(run_id).items() if key not in {"documents", "entry", "binding", "cwd"}}
    runs = []
    for folder in sorted(vault().iterdir(), reverse=True):
        if not (RUN_ID.fullmatch(folder.name) and (folder / "run.json").is_file()):
            continue
        try:
            record = load_record(folder.name)
        except CliError:
            runs.append({"id": folder.name, "status": "unreadable"})
        else:
            runs.append({key: value for key, value in record.items() if key in {"id", "status", "workflow", "stopped"}})
    return runs


def decoded(text):
    try:
        return json.loads(text, parse_constant=lambda value: None)
    except ValueError:
        return text.strip() or None


def result(code, body=None, *, status=None, error=None):
    return {"ok": code == 0, "exit_code": code, "output": body, "status": status, "error": error, "skipped": False}


def account_binding(step, args, argv):
    """The only unfilled slot in a headless chat-access approval is the earlier Mattermost account ID."""
    if argv[:2] != ["people", "chat-access"] or args.admin or args.person:
        return None
    template = step.data.get("options", {}).get("--account")
    source = MATTERMOST_ACCOUNT.fullmatch(template) if isinstance(template, str) else None
    if source is None:
        return None
    account = args.account
    if account == f"mattermost:{UNKNOWN}":
        value = account
    elif isinstance(account, tuple) and account[0] == "mattermost" and re.fullmatch(r"[a-z0-9]{26}", account[1]):
        value = ":".join(account)
    else:
        return None
    flag = f"--account={value}"
    if argv.count(flag) != 1:
        return None
    shape = list(argv)
    shape[shape.index(flag)] = f"--account=mattermost:<{source[1]}>"
    if any(UNKNOWN in word for word in shape):
        return None
    return tuple(shape)


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


class Stop(Exception):
    def __init__(self, path, code, cause=None):
        self.path, self.code, self.cause = path, code, cause


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def http_url(url):
    require(isinstance(url, str), "HTTP URL must be text.")
    target = urlsplit(url)
    host = target.hostname
    loopback = host == "localhost"
    if host and not loopback:
        try:
            loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            pass
    require(host and target.username is None and (target.scheme == "https" or target.scheme == "http" and loopback),
            "Use HTTPS or HTTP on loopback, without credentials in the URL's authority.")
    return host


def http_call(spec):
    http_url(spec["url"])
    headers = spec.get("headers", {}).copy()
    body = spec.get("body")
    if "json" in spec:
        headers.setdefault("Content-Type", "application/json")
        body = json.dumps(spec["json"], allow_nan=False)
    request = Request(spec["url"], data=None if body is None else string(body).encode(),
                      headers=headers, method=spec.get("method", "GET"))
    try:
        handlers = [NoRedirect()]
        if request.type == "http":
            handlers.append(ProxyHandler({}))
        response = build_opener(*handlers).open(request, timeout=60)
    except HTTPError as exc:
        response = exc
    except (URLError, OSError):
        return result(1, error={"code": "http_no_answer"})
    with response:
        try:
            body = decoded(response.read().decode("utf-8", errors="replace"))
        except OSError:
            return result(1, error={"code": "http_no_answer"})
        status = response.status
    return result(0 if 200 <= status < 300 else 1, body, status=status,
                  error=None if 200 <= status < 300 else {"code": "http_status", "status": status})


class Run:
    def __init__(self, args, data, *, resume=False):
        from .main import build_parser

        self.args = args
        self.data = data
        self.cwd = Path(data["cwd"])
        self.entry = data.get("entry") or data["workflow"]["file"]
        self.directory = root() / "runs" / data["id"]
        self.flows = {}
        self.secret_specs = {}
        self.secrets = {}
        self.masked = set()
        self.connection = None
        self.parser = build_parser()
        self.live = {}
        self.retry = getattr(args, "retry", None)
        self.skip = getattr(args, "skip", None)
        self.approved = set()
        self.bound_accounts = set()
        self.runtime_approval = set()
        for path, doc in data["documents"].items():
            text = doc["text"]
            if doc.get("access"):
                if resume:
                    text = workflow_sources.pinned_text(args, doc["access"])
                doc["text"] = None  # The journal needs the pin, not a local copy of the source.
            flow = Workflow.read(Path(path), text)
            self.flows[path] = flow
            for name, spec in flow.secrets.items():
                self.secret_specs[name] = self.secret_specs.get(name, True) and spec.get("optional", False)

    @classmethod
    def new(cls, args, file, documents, inputs):
        now = datetime.now(timezone.utc)
        return cls(args, {"id": now.strftime("r-%Y%m%d-%H%M%S-") + uuid4().hex[:12], "date": now.date().isoformat(),
                          "created": now.isoformat(), "workflow": file.describe(), "cwd": str(Path.cwd()),
                          "entry": str(file.path), "inputs": inputs, "documents": documents,
                          "steps": {}, "loops": {}, "status": "running"})

    @classmethod
    def plan(cls, args, file, documents, inputs, *, preview):
        return cls.new(args, file, documents, inputs).build_plan(preview=preview)

    @classmethod
    def start(cls, args, file, documents, inputs):
        run = cls.new(args, file, documents, inputs)
        if args.dry_run:
            run.read_secrets()
            run.bind_identity()
            run.check_saved_values()
            plan = run.build_plan()
            run.announce(plan)
            print_json({"plan": [{"step": path, "command": command, "confirm": message} for path, command, message in plan],
                        "dry_run": True})
            return 0
        return run.execute()

    @classmethod
    def resume(cls, args):
        data = load_record(args.id)
        require(data["status"] != "succeeded", "This workflow already finished.")
        require(not (args.retry or args.skip) or (args.retry or args.skip) == data.get("stopped"),
                "--retry and --skip need the stopped step as shown by oo workflows runs RUN_ID.")
        prior = data.get("binding") or {}
        args.sunport = getattr(args, "sunport", None) or prior.get("profile") or prior.get("origin")
        args.token_file = getattr(args, "token_file", None) or prior.get("token_file")
        return cls(args, data, resume=True)

    def read_secrets(self):
        for name, optional in self.secret_specs.items():
            secret = workflow_secrets.get(name)
            if not secret and not optional:
                raise CliError("secret_missing", f"Workflow secret {name} is missing. Set it with oo workflows secrets set {name}.")
            self.secrets[name] = secret or None
            if secret:
                self.mask(secret)

    def mask(self, value):
        self.masked.update((value, *(json.dumps(value, ensure_ascii=ascii)[1:-1] for ascii in (True, False))))

    def bind_identity(self):
        if not any(step.kind == "oo" for flow in self.flows.values() for step in flow.steps):
            return None
        prior = self.data.get("binding") or {}
        selected = getattr(self.args, "sunport", None) or prior.get("profile") or prior.get("origin")
        token_file = getattr(self.args, "token_file", None) or prior.get("token_file")
        token_file = str(self.cwd / Path(token_file).expanduser()) if token_file else None
        try:
            acting = credentials.resolve(selected, token_file)
        except CliError as exc:
            # Keep offline previews and confirmation before asking someone to sign in.
            if not prior and not token_file and exc.result["error"]["code"] in {
                    "sunport_required", "instance_required", "login_required"}:
                return exc
            raise
        self.mask(acting.token)
        identity = credential_id(acting)
        binding = {"origin": acting.origin, "profile": acting.profile, "identity": identity, "token_file": token_file}
        require(not prior or binding == prior, "Resume using the same login and Sunport as the original run.")
        self.data["binding"] = binding
        self.connection = {"selected": acting.profile or acting.origin, "token_file": token_file,
                           "identity": identity, "source": acting.source}
        return None

    def check_saved_values(self):
        values = [self.data[key] for key in ("inputs", "documents", "workflow", "cwd")]
        require(values == self.clean(values), "Keep secret values out of workflow inputs, names, and files.")

    def clean(self, value):
        if type(value) in (float, int, bool) and string(value) in self.masked:
            return "***"
        if isinstance(value, str):
            for secret in sorted(self.masked, key=len, reverse=True):
                value = value.replace(secret, "***")
        elif isinstance(value, list):
            value = [self.clean(item) for item in value]
        elif isinstance(value, dict):
            value = {self.clean(key): self.clean(item) for key, item in value.items()}
        return value

    def context(self, flow, inputs, *, preview=False):
        return {"inputs": inputs, "steps": {}, "secrets": {name: UNKNOWN if preview else self.secrets.get(name) for name in flow.secrets},
                "env": {name: UNKNOWN if preview else value for name, value in os.environ.items()},
                "run": {"id": self.data["id"], "date": self.data["date"], "dir": str(self.directory / "files")},
                "workflow": {"dir": str(flow.path.parent)}}

    def build_plan(self, *, preview=False):
        rows = []
        self.approved.clear()
        self.bound_accounts.clear()
        self.runtime_approval.clear()
        root_flow = self.flows[self.entry]
        inputs = root_flow.bind(self.data["inputs"], self.cwd, preview=preview, partial=preview)
        start = getattr(self.args, "from_step", None)
        require(start is None or any(step.id == start for step in root_flow.steps), "--from needs a top-level step ID.")

        def visit(path, inputs, prefix, *, visible=True):
            flow = self.flows[path]
            ctx = self.context(flow, inputs, preview=True)
            for step in flow.steps:
                key = prefix + step.id
                spec = step.data
                loop = render(spec["for_each"], ctx) if "for_each" in spec else None
                if "for_each" in spec:
                    require(loop == UNKNOWN or isinstance(loop, list), f"Step {key} needs a list in for_each.")
                values = (loop or [UNKNOWN]) if isinstance(loop, list) else [UNKNOWN if "for_each" in spec else None]
                for index, item in enumerate(values):
                    local = {**ctx, "item": item, "index": UNKNOWN if item == UNKNOWN else index}
                    enabled = render(spec.get("if", True), local)
                    show = visible and bool(enabled) and loop != []
                    message = spec.get("confirm")
                    if step.kind in {"oo", "run"}:
                        syntax_context = local if enabled else {**local, "inputs": dict.fromkeys(inputs, UNKNOWN), "item": UNKNOWN}
                        argv = step.argv(syntax_context)
                        if step.kind == "oo":
                            try:
                                parsed = parse_oo(self.parser, argv, preview=True)
                            except CliError as exc:
                                raise invalid(f"Step {key}: {exc.result['error']['message']}") from None
                            question = confirm.question(parsed)
                            deferred = ("until" not in spec and bool(getattr(parsed, "risky_change", None))
                                        and any(UNKNOWN in word for word in argv))
                            if show and deferred:
                                binding = account_binding(step, parsed, argv)
                                if binding is not None:
                                    self.bound_accounts.add((key, binding))
                                    argv = binding
                                    question = "Give the Mattermost account named above a sign-in now?"
                                else:
                                    self.runtime_approval.add(key)
                                    question = "Confirm this command in the terminal once its arguments are known."
                            elif show and question:
                                self.approved.add((key, question))
                            message = " ".join(filter(None, (question, message))) or None
                            require("until" not in spec or (not question and (argv[:2] in
                                    (["agents", "sync"], ["jobs", "get"]) or spec.get("retry_safe"))),
                                    f"Step {key}: until requires a read (mark other reads retry_safe).")
                        elif "until" in spec:
                            require(spec.get("retry_safe"), f"Step {key}: until requires a repeatable read (retry_safe).")
                        description = ("oo " if step.kind == "oo" else "") + shlex.join(argv)
                    elif step.kind == "http":
                        info = spec["http"]
                        url = render(info["url"], local)
                        host = "resolved at runtime" if isinstance(url, str) and UNKNOWN in url else http_url(url)
                        description = f"{info.get('method', 'GET')} {host}"
                    else:
                        description = f"uses {spec['uses']}"
                    if spec.get("title"):
                        description = f"{spec['title']} ({description})"
                    row = (key, self.clean(description.replace(UNKNOWN, "<value>")), self.clean(message))
                    if show and row not in rows:
                        rows.append(row)
                    if step.kind == "uses":
                        child = self.data["documents"][path]["children"][step.id]
                        given = render(spec.get("with", {}), local)
                        visit(child, self.flows[child].bind(given, self.cwd, preview=True, partial=preview), key + "/", visible=show)
                ctx["steps"][step.id] = UNKNOWN

        try:
            visit(self.entry, inputs, "")
        except (ValueError, KeyError, TypeError, IndexError, RecursionError) as exc:
            raise invalid("Cannot resolve a workflow expression or render its plan.") from exc
        return rows

    def announce(self, rows):
        print(f"Workflow {self.data['workflow']['name']}", file=sys.stderr)
        if self.connection:
            binding = self.data["binding"]
            print(self.clean(f"  Sunport: {binding['origin']} ({binding['profile'] or self.connection['source']})"),
                  file=sys.stderr)
        for step, description, question in rows:
            print(f"  {step}: {description}", file=sys.stderr)
            if question:
                print(f"    Confirm: {question}", file=sys.stderr)
        if self.secret_specs:
            print("  Secrets: " + ", ".join(sorted(self.secret_specs)), file=sys.stderr)

    def execute(self):
        resuming = self.args.workflow_command == "resume"
        if not resuming:
            self.confirm_plan()
        private_dir(vault() / self.data["id"])
        with (self.directory / "lock").open("a+b") as lock:
            try:
                portable.lock(lock.fileno(), wait=False)
            except OSError:
                raise invalid("This workflow run is already active.") from None
            saved = self.directory / "run.json"
            if saved.exists():
                self.data = load_record(self.data["id"])
                require(self.data["status"] != "succeeded", "This workflow already finished.")
                require(not (self.retry or self.skip) or (self.retry or self.skip) == self.data.get("stopped"),
                        "The workflow has stopped at a different step.")
            if resuming:
                self.confirm_plan()
            return self.execute_locked()

    def confirm_plan(self):
        self.read_secrets()
        login_error = self.bind_identity()
        self.check_saved_values()
        rows = self.build_plan()
        self.announce(rows)
        if self.runtime_approval and not sys.stdin.isatty():
            raise CliError("confirmation_required", "Open a terminal to confirm steps whose arguments are known only during the run.")
        confirm.prompt("Run the workflow with the listed risky steps?" if any(question for _, _, question in rows) else None,
                       self.args.yes)
        if login_error:
            raise login_error

    def execute_locked(self):
        self.data["status"] = "running"
        self.data.pop("stopped", None)
        private_dir(self.directory / "files")
        self.save()
        try:
            outputs = self.workflow(self.entry, self.data["inputs"], "", start=getattr(self.args, "from_step", None))
        except Stop as stop:
            return self.finish_stop(stop)
        except KeyboardInterrupt:
            return self.finish_stop(Stop(self.data.get("active"), 130, {"code": "interrupted"}))
        self.data.pop("active", None)
        self.data.update(status="succeeded", outputs=self.clean(outputs))
        self.save()
        print_json({"run": {key: self.data[key] for key in ("id", "status", "workflow")}, "outputs": self.data["outputs"]})
        return 0

    def finish_stop(self, stop):
        self.data.update(status="stopped", stopped=stop.path)
        self.save()
        error = {"code": "workflow_step_failed", "run": self.data["id"], "step": stop.path, "cause": self.clean(stop.cause)}
        decision = (" Check what happened, then use --retry or --skip for this step."
                    if (stop.cause or {}).get("code") == "step_needs_decision" else "")
        print(f"Stopped at {stop.path or 'output'}.{decision} Resume: oo workflows resume {self.data['id']}", file=sys.stderr)
        print(json.dumps({"error": error, "skill_hint": "Read: oo skill workflows. Check the stopped step before retrying."}), file=sys.stderr)
        return stop.code

    def save(self):
        credentials.atomic_write(self.directory / "run.json", self.data)

    def workflow(self, path, inputs, prefix, *, start=None):
        flow = self.flows[path]
        ctx = self.context(flow, flow.bind(inputs, self.cwd))
        for step in flow.steps:
            key = prefix + step.id
            if start == step.id:
                start = None
            try:
                previous = self.data["steps"].get(key, {}).get("state")
                started = key in self.data["loops"] or previous not in {None, "condition_false"}
                if start or not started and not render(step.data.get("if", True), ctx):
                    skipped = {**result(0), "ok": False, "skipped": True}
                    if key not in self.data["steps"]:
                        self.record(key, "skipped_by_request" if start else "condition_false", skipped)
                    ctx["steps"][step.id] = skipped
                elif "for_each" in step.data:
                    items = render(step.data["for_each"], ctx)
                    require(isinstance(items, list), "for_each needs a list.")
                    digest = fingerprint(items)
                    require(self.data["loops"].setdefault(key, digest) == digest, "The for_each list changed since the run stopped.")
                    outcomes = [self.step(step, f"{key}[{i}]", key, path, {**ctx, "item": item, "index": i}) for i, item in enumerate(items)]
                    ctx["steps"][step.id] = {**result(0 if all(value["ok"] for value in outcomes) else 1),
                                               "outputs": [value["output"] for value in outcomes]}
                else:
                    ctx["steps"][step.id] = self.step(step, key, key, path, ctx)
            except (CliError, ValueError, TypeError, KeyError, IndexError, OSError, RecursionError) as exc:
                cause = exc.result["error"] if isinstance(exc, CliError) else {"code": "step_value_or_io_error"}
                raise Stop(key, 2, cause) from exc
        try:
            return render(flow.outputs, ctx)
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            raise Stop(prefix.rstrip("/") or None, 2, {"code": "output_expression_error"}) from exc

    def record(self, key, state, value, *, started=None, secret_output=False, attempt=None):
        now = datetime.now(timezone.utc).isoformat()
        self.data["steps"][key] = {"state": state, "started": started or now, "updated": now, "result": self.clean(value)}
        if secret_output:
            self.data["steps"][key]["secret_output"] = True
        if attempt:
            self.data["steps"][key]["attempt"] = attempt
        self.save()

    def effect_receipt(self, attempt):
        if attempt is not None:
            try:
                return json.loads(effect_receipt_path(self.directory, attempt).read_text(encoding="utf-8"))
            except FileNotFoundError:
                pass
        return None

    def step(self, step, key, plan_key, path, ctx):
        spec = step.data
        previous = self.data["steps"].get(key, {})
        state = previous.get("state")
        receipt = previous.get("result") or {}
        attempt = previous.get("attempt")
        if state in {"running", "waiting"}:
            if accepted := self.effect_receipt(attempt):
                state, receipt = "waiting", accepted
            elif state == "waiting":
                state = "unknown"
        secret_output = previous.get("secret_output", spec.get("secret_output", False))
        if state in DONE and (not secret_output or state != "succeeded"):
            return receipt
        if key in self.live:
            return self.live[key]
        if self.skip == key and state != "waiting":
            value = {**result(0), "ok": False, "skipped": True}
            self.record(key, "skipped_by_request", value)
            return value
        if self.retry != key:
            if state == "succeeded" and secret_output and not spec.get("retry_safe"):
                raise Stop(key, 2, {"code": "secret_output_not_saved"})
            if state == "approval" or state in {"running", "unknown"} and not spec.get("retry_safe"):
                raise Stop(key, 3 if state == "approval" else 2, {"code": "step_needs_decision"})
        if state == "waiting" and self.skip == key:
            raise Stop(key, 124, {"code": "job_still_pending"})
        self.data["active"] = key
        started = datetime.now(timezone.utc).isoformat()
        # A `uses` step has no side effect of its own. Its children have individual journal entries.
        if step.kind != "uses" and state != "waiting":
            attempt = uuid4().hex if step.kind == "oo" else None
            self.record(key, "running", None, started=started, attempt=attempt, secret_output=secret_output)
        print(f"Running {key}", file=sys.stderr)
        if state == "waiting":
            value = self.process(["jobs", "wait", receipt["job"], "--timeout", str(receipt["budget"]),
                                  "--interval", str(receipt["interval"])], attempt=attempt)
        elif step.kind == "uses":
            child = self.data["documents"][path]["children"][step.id]
            child_outputs = self.workflow(child, render(spec.get("with", {}), ctx), key + "/")
            value = result(0, child_outputs)
        else:
            value = self.call(step, ctx, plan_key, attempt)
            if "until" in spec:
                deadline = time.monotonic() + spec.get("timeout", 60)
                while value["ok"] and not render(spec["until"], {**ctx, "output": value["output"]}):
                    delay = min(deadline - time.monotonic(), spec.get("every", 2))
                    if delay <= 0:
                        value = result(1, error={"code": "until_timeout"})
                        break
                    time.sleep(delay)
                    value = self.call(step, ctx, plan_key, attempt)
        secret_output = value.pop("secret_output", secret_output)
        if secret_output:
            self.remember_secret(value["output"])
        secret_output = secret_output or value["output"] != self.clean(value["output"])
        if secret_output:
            self.live[key] = value
            value_for_record = {**value, "output": "***", "error": {"code": "secret_output_failed"} if value["error"] else None}
        else:
            value_for_record = value
        code = value["exit_code"]
        if step.kind == "run" and code not in {0, 130}:
            code = 1
        error = value["error"] or {}
        if value["ok"]:
            state = "succeeded"
        elif "job" in value:
            state = "waiting"
        elif code == 3 and step.kind == "oo":
            state = "approval"
        elif code == 130:
            state = "unknown"
        elif spec.get("continue_on_error"):
            state = "continued"
        elif error.get("code") in NOT_STARTED:
            state = "refused"
        else:
            state = "unknown"
        self.record(key, state, value_for_record, started=started, secret_output=secret_output,
                    attempt=attempt if state == "waiting" else None)
        if attempt and state != "waiting":
            effect_receipt_path(self.directory, attempt).unlink(missing_ok=True)
        if state not in DONE:
            exit_code = code if step.kind == "oo" or code == 130 else 1
            raise Stop(key, exit_code, value_for_record.get("error") or {"code": "step_exit", "exit_code": code})
        print(f"{key}: {state}", file=sys.stderr)
        return value

    def remember_secret(self, value):
        if isinstance(value, dict):
            value = list(value.values())
        if isinstance(value, list):
            for item in value:
                self.remember_secret(item)
        elif value not in (None, ""):
            self.mask(string(value))

    def call(self, step, context, plan_key, attempt):
        spec = step.data
        if step.kind == "http":
            return http_call(render(spec["http"], context))
        argv = step.argv(context)
        require(argv == self.clean(argv), "A secret cannot be used in a command argument or option.")
        oo = step.kind == "oo"
        if oo:
            args = parse_oo(self.parser, argv, preview=False)
            question = confirm.question(args)
            if question:
                key = re.sub(r"\[\d+\]", "", plan_key)
                if (key, question) not in self.approved and (key, account_binding(step, args, argv)) not in self.bound_accounts:
                    require(key in self.runtime_approval, "This command and target were not confirmed in the plan.")
                    try:
                        confirm.prompt(self.clean("oo " + shlex.join(argv) + "\n" + question), False)
                    except CliError as exc:
                        return result(3, error=exc.result["error"])
                argv.insert(argv.index("--") if "--" in argv else len(argv), "--yes")
        payload = string(render(spec["stdin"], context)) if "stdin" in spec else ""
        env = {name: string(value) for name, value in render(spec.get("env", {}), context).items()}
        sensitive = oo and getattr(args, "workflow_secret", False) and not getattr(args, "output", None)
        if sensitive:
            self.data["steps"][self.data["active"]]["secret_output"] = True
            self.save()
        value = self.process(argv, payload=payload, env=env, attempt=attempt, completes_step="until" not in spec)
        if sensitive:
            value["secret_output"] = True
        return value

    def process(self, argv, *, payload="", env=None, attempt=None, completes_step=True):
        command = argv
        oo = attempt is not None
        if oo:
            payload = json.dumps({**self.connection, "run": self.data["id"], "attempt": attempt,
                                  "completes_step": completes_step, "version": __version__}) + "\n" + payload
            command = [*child_command(), *argv]
        child_env = {name: value for name, value in os.environ.items() if name not in self.secret_specs}
        child_env.update(env or {})
        try:
            child = subprocess.Popen(command, cwd=self.cwd, env=child_env, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        except OSError:
            return result(1, error={"code": "command_not_started"})
        with child:
            try:
                stdout, stderr = child.communicate(payload)
                code = 130 if child.returncode == -signal.SIGINT else child.returncode
            except KeyboardInterrupt:
                child.send_signal(signal.SIGTERM if os.name == "nt" else signal.SIGINT)
                stdout, stderr = child.communicate()
                code = 130
        output = decoded(stdout)
        error = output.get("error") if isinstance(output, dict) else None
        job = output.get("job") if oo and isinstance(output, dict) else None
        status = job.get("status") if isinstance(job, dict) else None
        hint = None
        if oo and code:
            decoder = json.JSONDecoder()
            remaining = stderr.strip()
            while remaining:
                try:
                    entry, end = decoder.raw_decode(remaining)
                except ValueError:
                    remaining = remaining.partition("\n")[2].lstrip()
                    continue
                if isinstance(entry, dict):
                    error = entry.get("error") or error
                    hint = entry.get("skill_hint") or hint
                remaining = remaining[end:].lstrip()
        if not isinstance(error, dict):
            failure = job if status == "failed" else {}
            error = {"code": failure.get("error_code") or "command_failed"} if code else None
            if error is not None and failure.get("error_message"):
                error["message"] = failure["error_message"]
        if hint and error:
            error = {**error, "skill_hint": hint}
        if isinstance(error, dict) and isinstance(error.get("job"), dict):
            status = status or error["job"].get("status")
        accepted = self.effect_receipt(attempt) if code and status not in {"succeeded", "failed", "cancelled"} else None
        return {**result(code, output, status=status, error=error), **(accepted or {})}
