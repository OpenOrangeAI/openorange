"""Read and validate a workflow before an executor can perform any step."""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import re
import shlex
import tomllib

from . import __version__
from .errors import CliError
from .workflow_values import EXPRESSION, NAME, UNKNOWN, expressions, render, string

KINDS = {"oo", "run", "http", "uses"}
STEP_FIELDS = KINDS | {"id", "title", "options", "if", "for_each", "until", "every", "timeout", "stdin", "env",
                       "continue_on_error", "retry_safe", "confirm", "secret_output", "with"}
INPUT_TYPES = {"string", "number", "boolean", "list", "file"}
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z_0-9]*\Z")
FLAG = re.compile(r"--[A-Za-z][A-Za-z0-9-]*\Z")


def invalid(message):
    return CliError("invalid_workflow", message)


def require(condition, message):
    if not condition:
        raise invalid(message)


def named(value):
    return isinstance(value, str) and NAME.fullmatch(value) is not None


def table(value, allowed=None):
    require(isinstance(value, dict), "Expected a table.")
    require(allowed is None or value.keys() <= allowed, "Unexpected key in workflow table.")
    return value


def text(value):
    require(isinstance(value, str), "Expected text.")
    return value


def number(value):
    return type(value) in (float, int) and math.isfinite(value)


def words(command):
    # Protect the expressions from shell lexing, including their quotes and whitespace.
    parts = EXPRESSION.split(text(command))
    prefix = "__oo_expression_"
    while prefix in command:
        prefix += "_"
    substitute = "".join(part if i % 2 == 0 else f"{prefix}{i}_" for i, part in enumerate(parts))
    return tuple(re.sub(f"{prefix}(\\d+)_", lambda m: "${{" + parts[int(m[1])] + "}}", word)
                 for word in shlex.split(substitute))


@dataclass(frozen=True)
class Step:
    id: str
    kind: str
    data: dict
    words: tuple[str, ...]

    def argv(self, context):
        arguments = []
        for word in self.words:
            rendered = render(word, context)
            require(rendered is not None, "A command argument needs a value.")
            value = string(rendered)
            require(not (EXPRESSION.search(word) and value.startswith("-") and not word.startswith("-")),
                    "A value cannot introduce an option; bind it with options or use an attached value.")
            arguments.append(value)
        for flag, value in render(self.data.get("options", {}), context).items():
            for item in value if isinstance(value, list) else [value]:
                if item is None or item is False or item == "":
                    continue
                if item is True:
                    arguments.append(flag)
                elif self.kind == "oo":
                    arguments.append(f"{flag}={string(item)}")
                else:
                    arguments.extend((flag, string(item)))
        require(all("\x00" not in arg for arg in arguments), "Command arguments cannot contain NUL.")
        return arguments


@dataclass(frozen=True)
class Workflow:
    path: Path
    source: str
    inputs: dict
    secrets: dict
    steps: tuple[Step, ...]
    outputs: dict
    description: str

    def bind(self, provided, cwd: Path, *, preview=False, partial=False):
        require(provided.keys() <= self.inputs.keys(), "Unknown workflow input.")
        bound = {}
        for name, spec in self.inputs.items():
            if name in provided:
                value = provided[name]
            elif "default" in spec:
                value = spec["default"]
            elif partial:
                bound[name] = UNKNOWN
                continue
            else:
                raise invalid(f"Missing input: {name}.")
            kind = spec.get("type", "string")
            if preview and value == UNKNOWN:
                bound[name] = value
                continue
            if kind == "list" and isinstance(value, str):
                value = value.split(",") if value else []
            valid = {"string": lambda: isinstance(value, str), "file": lambda: isinstance(value, str),
                     "list": lambda: isinstance(value, list) and all(isinstance(item, str) for item in value),
                     "number": lambda: number(value), "boolean": lambda: type(value) is bool}[kind]
            require(valid(), f"Input {name} must be {kind}.")
            require("choices" not in spec or value in spec["choices"], f"Input {name} isn't one of its choices.")
            require("pattern" not in spec or re.fullmatch(spec["pattern"], value) is not None,
                    f"Input {name} doesn't match its pattern.")
            if kind == "file":
                path = (cwd / Path(value).expanduser()).resolve()
                require(path.is_file() or partial, f"Input {name} needs an existing file.")
                value = str(path)
            bound[name] = value
        return bound

    @classmethod
    def read(cls, path, source=None):
        try:
            if source is None:
                source = path.read_text(encoding="utf-8")
            raw = table(tomllib.loads(source), {"description", "oo", "inputs", "secrets", "outputs", "steps"})
            if "oo" in raw:
                minimum = re.fullmatch(r">=(\d+)\.(\d+)(?:\.(\d+))?", text(raw["oo"]))
                require(minimum, 'Version must look like ">=1.126".')
                current = tuple(map(int, __version__.split(".")))
                if current < tuple(int(part or 0) for part in minimum.groups()):
                    raise CliError("oo_too_old", f"{path.name} requires oo {raw['oo']}. Run oo update.")
            inputs = table(raw.get("inputs", {}))
            for name, spec in inputs.items():
                require(named(name), "Invalid input name.")
                table(spec, {"description", "type", "choices", "pattern", "default"})
                kind = spec.get("type", "string")
                require(isinstance(kind, str) and kind in INPUT_TYPES, f"Unknown type for input {name}.")
                if "choices" in spec:
                    require(isinstance(spec["choices"], list), f"Choices for {name} must be a list.")
                if "pattern" in spec:
                    require(kind in {"string", "file"}, f"Pattern for {name} requires text.")
                    re.compile(text(spec["pattern"]))
                text(spec.get("description", ""))
            secrets = table(raw.get("secrets", {}))
            for name, spec in secrets.items():
                require(ENV_NAME.fullmatch(name), "Invalid secret name.")
                table(spec, {"description", "optional"})
                text(spec.get("description", ""))
                require(type(spec.get("optional", False)) is bool, "Secret optional must be true or false.")
            steps = []
            raw_steps = raw.get("steps")
            require(isinstance(raw_steps, list) and raw_steps, "A workflow needs at least one [[steps]] table.")
            declared = {}
            for row in raw_steps:
                step = read_step(row, inputs, secrets, declared)
                steps.append(step)
                declared[step.id] = step.data.get("secret_output", False)
            outputs = table(raw.get("outputs", {}))
            validate_refs(outputs, inputs, secrets, declared)
            return cls(path, source, inputs, secrets, tuple(steps), outputs, text(raw.get("description", "")))
        except (OSError, UnicodeError, ValueError, re.error, RecursionError) as exc:
            message = "Invalid TOML or workflow expression." if isinstance(exc, (tomllib.TOMLDecodeError, RecursionError)) else str(exc)
            raise invalid(f"{path.name}: {message}") from None
        except CliError as exc:
            error = exc.result["error"]
            if error["code"] != "invalid_workflow":
                raise
            raise invalid(f"{path.name}: {error['message']}") from None


def validate_refs(value, inputs, secrets, declared, *, extra=(), argv=False):
    roots = {"inputs": inputs, "steps": declared, "secrets": secrets, "env": None,
             "run": {"id", "dir", "date"}, "workflow": {"dir"}}
    for expression in expressions(value):
        for root, *path in expression.refs():
            if root in extra:
                continue
            require(root in roots and path and (roots[root] is None or path[0] in roots[root]),
                    "An expression refers to an unknown input, secret, field or preceding step.")
            if argv:
                require(not (root == "secrets" or root == "env" and path[0] in secrets or
                             root == "steps" and declared[path[0]] and path[1:2] not in (["ok"], ["skipped"], ["exit_code"])),
                        "A secret cannot be used in a command argument or option.")
    return value


def read_step(row, inputs, secrets, declared):
    table(row, STEP_FIELDS)
    step_id = row.get("id")
    require(named(step_id) and step_id not in declared, "Steps need unique IDs.")
    kinds = KINDS & row.keys()
    require(len(kinds) == 1, f"Step {step_id} needs exactly one of oo, run, http, uses.")
    kind = kinds.pop()
    extra = ("item", "index") if "for_each" in row else ()
    for key in {"continue_on_error", "retry_safe", "secret_output"} & row.keys():
        require(type(row[key]) is bool, f"Step {step_id}: {key} must be true or false.")
    for key in {"title", "confirm", "stdin"} & row.keys():
        text(row[key])
    for key in {"every", "timeout"} & row.keys():
        require("until" in row and number(row[key]) and row[key] > 0, f"Step {step_id}: {key} needs a positive number and until.")
    if "until" in row:
        require(kind != "uses" and not row.get("secret_output"), f"Step {step_id}: until needs a repeatable read.")
        if kind == "http":
            require(isinstance(row[kind], dict) and row[kind].get("method", "GET") in ("GET", "HEAD"),
                    f"Step {step_id}: until cannot repeat HTTP writes.")
        validate_refs(row["until"], inputs, secrets, declared, extra=(*extra, "output"))
    if "for_each" in row:
        validate_refs(row["for_each"], inputs, secrets, declared)
    arguments = ()
    if kind in {"oo", "run"}:
        arguments = words(row[kind])
        require(arguments and not EXPRESSION.search(arguments[0]), f"Step {step_id}: the command name must be literal.")
        require(not any(word.startswith("-") and EXPRESSION.search(word.partition("=")[0]) for word in arguments),
                f"Step {step_id}: option names must be literal.")
        options = table(row.get("options", {}))
        require(all(FLAG.fullmatch(key) for key in options), f"Step {step_id}: invalid option name.")
        validate_refs([row[kind], options], inputs, secrets, declared, extra=extra, argv=True)
    else:
        require(not ({"stdin", "options", "env"} & row.keys()), f"Step {step_id}: command fields need oo or run.")
    if "env" in row:
        require(kind == "run" and all(ENV_NAME.fullmatch(key) for key in table(row["env"])),
                f"Step {step_id}: env needs a run command and valid variable names.")
    if kind == "uses":
        require(text(row[kind]) and not EXPRESSION.search(row[kind]), f"Step {step_id}: uses must be literal.")
        validate_refs(table(row.get("with", {})), inputs, secrets, declared, extra=extra, argv=True)
    else:
        require("with" not in row, f"Step {step_id}: with needs uses.")
    if kind == "http":
        http = table(row[kind], {"method", "url", "headers", "body", "json"})
        require(text(http.get("url")) and not {"body", "json"} <= http.keys(), f"Step {step_id}: invalid HTTP request.")
        require(re.fullmatch(r"[A-Z]+", text(http.get("method", "GET"))), f"Step {step_id}: HTTP method must be literal.")
        for value in table(http.get("headers", {})).values():
            text(value)
    validate_refs({key: value for key, value in row.items() if key not in {"id", "for_each", "until", "uses"}},
                  inputs, secrets, declared, extra=extra)
    return Step(step_id, kind, row, arguments)


def input_data(pairs, source):
    # Positionals are strings unless they parse as JSON. JSON file values keep their type.
    from .jobs import parameters
    return parameters(pairs, source)
