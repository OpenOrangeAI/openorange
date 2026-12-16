"""CLI for running TOML workflows on the computer that invokes oo."""

from __future__ import annotations

import hashlib
import json
from functools import partial
from pathlib import Path
import re
import sys
import zipimport

from . import __version__, credentials, jobs, transport
from .display import dumps
from .errors import CliError
from .workflow_catalog import Catalog, root
from .workflow_model import input_data, invalid, named, require

CHILD = "__oo_workflow_step"
# These commands manage the local client, pick a different identity, or run a long-lived service.
LOCAL_ONLY = {"auth", "login", "start", "claim", "connect", "disconnect", "update", "hooks", "serve", "acp",
              "move-in", "workflows", "feedback", "buzz", "session", "github", "guide", "skill"}


def add_parser(groups, connection):
    group = groups.add_parser("workflows", parents=[connection], help="check and run local workflows of oo commands",
                              description="Check and run TOML workflows on this computer under your current permissions. "
                              "Each step can run oo, a local program, an HTTP request, or another workflow. "
                              "Only run workflows you trust.", epilog=(
                                  "examples:\n"
                                  "  oo workflows new daily-check\n"
                                  "  oo workflows check .oo/workflows\n"
                                  "  oo workflows run daily-check --dry-run\n"
                                  "  oo workflows runs"))
    commands = group.add_subparsers(dest="workflow_command")

    def command(name, help):
        return commands.add_parser(name, parents=[connection], help=help)

    def yes(parser):
        parser.add_argument("--yes", action="store_true", help="accept the plan after the person confirms its risky steps")

    running = command("run", "show the plan, run its steps, print the outputs as JSON")
    running.add_argument("target", metavar="NAME|FILE", help="workflow name or TOML file")
    running.add_argument("inputs", nargs="*", metavar="key=value", help="workflow inputs; each value is JSON or text")
    running.add_argument("--json", dest="json_source", metavar="@FILE|@-")
    running.add_argument("--dry-run", action="store_true", help="check and show the plan without running a step")
    running.add_argument("--from", dest="from_step", metavar="STEP", help="skip earlier top-level steps without restoring outputs")
    yes(running)
    checking = command("check", "check files and their oo commands without doing any work")
    checking.add_argument("targets", nargs="*", metavar="FILE|DIR|NAME", help="what to check (default: project workflows)")
    new = command("new", "start a workflow from a template")
    new.add_argument("name", help="name of the new workflow")
    new.add_argument("--dir", default=".oo/workflows", help="folder to write to (default: .oo/workflows)")
    command("list", "list the workflows you can run and where they come from")
    showing = command("show", "show a workflow's inputs, secrets, steps and source")
    showing.add_argument("target", metavar="NAME|FILE", help="workflow name or TOML file")
    showing.add_argument("--file", action="store_true", help="print the workflow file")
    runs = command("runs", "list recent runs, or show one run and its steps")
    runs.add_argument("id", nargs="?", metavar="RUN_ID", help="show this run's step records")
    resume = command("resume", "continue a saved run without replaying completed steps")
    resume.add_argument("id", metavar="RUN_ID", help="run ID from oo workflows runs")
    choice = resume.add_mutually_exclusive_group()
    choice.add_argument("--retry", metavar="STEP", help="re-run the stopped step after checking its state")
    choice.add_argument("--skip", metavar="STEP", help="treat the stopped step as skipped")
    yes(resume)
    adding = command("add", "add workflows from a Git repository, folder or Megabrain version")
    adding.add_argument("source", metavar="SOURCE[@REF]", help="Git URL, local folder or megabrain:source/ID[@VERSION]")
    adding.add_argument("--as", dest="alias", metavar="ALIAS", help="name the source in this client")
    yes(adding)
    updating = command("update", "review and update pinned workflow sources")
    updating.add_argument("source", nargs="?", metavar="ALIAS[@REF]", help="without an alias, update every source")
    yes(updating)
    command("remove", "remove a workflow source from this client").add_argument("alias", metavar="ALIAS", help="source name to remove")
    secret_group = command("secrets", "manage the local secrets workflows read")
    secret_group.epilog = "examples:\n  oo workflows secrets list\n  oo workflows secrets set SERVICE_TOKEN"
    secrets = secret_group.add_subparsers(dest="secret_command")
    secrets.add_parser("set", help="read a secret from stdin and save it locally").add_argument("name", metavar="NAME", help="secret name")
    secrets.add_parser("list", help="list stored secret names, never values")
    secrets.add_parser("remove", help="remove a stored secret").add_argument("name", metavar="NAME", help="secret name")


def parse_oo(parser, words, *, preview, child=False):
    from .main import _workflow_preview

    require(not any(word in {"-h", "--help"} for word in words), "An oo step must run a command, not help.")
    state = _workflow_preview.set(preview)
    try:
        args = parser.parse_args(words)
    finally:
        _workflow_preview.reset(state)
    require(args.group not in LOCAL_ONLY and not any(hasattr(args, key) for key in ("sunport", "token_file", "hook_bound")),
            "An oo step cannot switch credentials or manage the local client. Use the run's connection.")
    # Only the top-level --version prints the CLI version. A command can select a source or artifact version.
    require(not args.version and getattr(args, args.command_dest) is not None, "An oo step needs a complete command.")
    require(not (args.group == "models" and args.resource_command in {"env", "exec"}),
            "Use oo models env or exec outside a workflow; they expose a model key to another program.")
    require(args.group != "api", "Use a named oo command, not the raw API, in a workflow step.")
    require(child or not getattr(args, "yes", False), "Put --yes on the workflow run, not on an oo step.")
    require(not (getattr(args, "workflow_live_confirmation", False) or
                 hasattr(args, "risky_change") and args.risky_change is None or
                 args.group == "sunport" and getattr(args, "install", False) and getattr(args, "now", False)),
            "This command needs a live confirmation. Run it separately with oo.")
    return args


def credential_id(credential):
    bound = json.dumps([credential.origin, credential.source, credential.token])
    return hashlib.sha256(bound.encode()).hexdigest()


def effect_receipt_path(directory, attempt):
    # Older job receipts did not distinguish preliminary jobs from the command's effect.
    return directory / f"effect-{attempt}.json"


def child(words):
    # Resolve by the normal CLI rules every time. The pipe conveys selectors and an expected binding, not a token.
    from .main import agents_only, build_parser, main
    from .workflow_runner import RUN_ID

    try:
        raw = json.loads(sys.stdin.buffer.readline())
        if not isinstance(raw, dict) or raw.get("version") != __version__:
            raise CliError("command_not_started", "oo changed during this run; resume it to plan again with this version.")
        args = parse_oo(build_parser(), words, preview=False, child=True)
        credential = credentials.resolve(raw["selected"], raw["token_file"], agent=agents_only(args))
        require(credential_id(credential) == raw["identity"], "This command would not use the workflow's acting credential.")
        run, attempt, completes_step = raw["run"], raw["attempt"], raw["completes_step"]
        require(RUN_ID.fullmatch(run) and re.fullmatch(r"[0-9a-f]{32}", attempt), "Invalid workflow receipt path.")
    except (ValueError, KeyError, TypeError):
        return 2
    except CliError as exc:
        print(json.dumps(exc.result), file=sys.stderr)
        return 2
    jobs.WORKFLOW_WAIT = jobs.WorkflowWait(effect_receipt_path(root() / "runs" / run, attempt) if completes_step else None)
    return main(words, workflow_credential=credential)


def child_command():
    if "__compiled__" in globals():
        return [str(Path(sys.argv[0]).resolve()), CHILD]
    if isinstance(__loader__, zipimport.zipimporter):
        return [sys.executable, str(Path(__loader__.archive).resolve()), CHILD]
    return [sys.executable, "-m", "oo_cli", CHILD]


def print_json(value):
    print(dumps(value))


def run(args):
    from . import workflow_secrets, workflow_sources
    from .workflow_runner import Run, records

    command = args.workflow_command
    if command in {"add", "update", "remove"}:
        return workflow_sources.run(args)
    if command == "secrets":
        return workflow_secrets.run(args)
    if command == "runs":
        print_json(records(args.id))
        return 0
    if command == "resume":
        return Run.resume(args).execute()
    if command == "new":
        require(named(args.name), "Use a workflow name such as weekly-report.")
        directory = Path(args.dir).expanduser().resolve()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / (args.name + ".toml")
        try:
            with path.open("x", encoding="utf-8") as file:
                file.write('description = "List the agents you can see"\n\n[[steps]]\nid = "agents"\noo = "agents list"\n\n[outputs]\nagents = "${{ steps.agents.output.agents }}"\n')
        except FileExistsError:
            raise invalid("A workflow with that name already exists.") from None
        print_json({"file": str(path)})
        return 0
    catalog = Catalog(Path.cwd(), workflow_sources.installed_files())
    read = partial(workflow_sources.read, args)
    if command == "list":
        items = []
        for file in catalog.files:
            try:
                items.append({**file.describe(), "description": read(file).description})
            except CliError as exc:
                items.append({"name": file.name, "source": file.source, **exc.result})
            except transport.RequestFailure as exc:
                items.append({"name": file.name, "source": file.source, "error": {"code": exc.code}})
        print_json(items)
    elif command == "show":
        file = catalog.find(args.target)
        flow = read(file)
        if args.file:
            print(flow.source, end="")
        else:
            print_json({**file.describe(), "description": flow.description, "inputs": flow.inputs, "secrets": flow.secrets,
                        "steps": [{"id": step.id, "kind": step.kind, "title": step.data.get("title")} for step in flow.steps]})
    elif command == "check":
        ok = True
        for file in catalog.checks(args.targets):
            try:
                plan = Run.plan(args, file, catalog.graph(file, read), {}, preview=True)
                print_json({**file.describe(), "ok": True, "steps": len(plan), "risky": sum(bool(row[2]) for row in plan)})
            except CliError as exc:
                ok = False
                print_json({**file.describe(), **exc.result})
            except transport.RequestFailure as exc:
                ok = False
                print_json({**file.describe(), "error": {"code": exc.code}})
        return 0 if ok else 2
    else:
        file = catalog.find(args.target)
        return Run.start(args, file, catalog.graph(file, read), input_data(args.inputs, args.json_source))
    return 0
