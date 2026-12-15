"""Locate workflow files and compose them without re-resolving references on resume."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import credentials, portable
from .workflow_model import require


def root():
    return credentials.config_root() / "workflows"


def private_dir(path):
    path.mkdir(parents=True, mode=0o700, exist_ok=True)
    require(path.is_dir() and not path.is_symlink() and portable.private(path.stat()),
            "Workflow storage must be a private directory owned by you.")
    return path


@dataclass(frozen=True)
class File:
    name: str
    path: Path
    base: Path
    source: str = "local"
    pin: str | None = None
    access: dict | None = None

    def describe(self):
        return {"name": self.name, "file": str(self.path) if self.access is None else None, "source": self.source, "pin": self.pin}


def project_files(cwd):
    for directory in (cwd, *cwd.parents):
        workflows = directory / ".oo" / "workflows"
        if workflows.is_dir():
            yield from (File(path.stem, path.resolve(), directory) for path in sorted(workflows.glob("*.toml")))
        if (directory / ".git").exists():
            break


class Catalog:
    def __init__(self, cwd, files=()):
        self.cwd = cwd
        self.files = [*project_files(cwd), *files]

    def find(self, target, parent=None):
        base = parent.path.parent if parent else self.cwd
        candidate = (base / Path(target).expanduser()).resolve()
        if target.endswith(".toml") and (":" not in target or Path(target).is_absolute()):
            require(candidate.is_file(), "Workflow file does not exist.")
            require(parent is None or candidate.is_relative_to(parent.base), "A relative uses must stay in its source.")
            return File(candidate.stem, candidate, parent.base if parent else candidate.parent,
                        parent.source if parent else "local", parent.pin if parent else None,
                        parent.access if parent else None)
        candidates = [*self.files]
        if parent and ":" not in target:
            # Files beside a directly-run file don't need to be registered first.
            if candidate.with_suffix(".toml").is_file() and candidate.with_suffix(".toml").resolve().is_relative_to(parent.base):
                path = candidate.with_suffix(".toml").resolve()
                return File(path.stem, path, parent.base, parent.source, parent.pin, parent.access)
            candidates = [file for file in candidates if file.source == parent.source and file.base == parent.base]
        matches = [file for file in candidates if target in {file.name, f"{file.source}:{file.name}"}]
        require(matches, f"Workflow {target} was not found.")
        require(len(matches) == 1, f"Workflow {target} is ambiguous: " + ", ".join(f"{f.source}:{f.name}" for f in matches))
        return matches[0]

    def graph(self, entry, read):
        documents = {}

        def visit(file, stack):
            path = str(file.path)
            require(path not in stack, "Workflow uses forms a cycle.")
            require(len(stack) < 10, "Workflow uses goes deeper than ten workflows.")
            flow = read(file)
            children = {step.id: self.find(step.data["uses"], file) for step in flow.steps if step.kind == "uses"}
            documents[path] = {"text": flow.source, "children": {step: str(child.path) for step, child in children.items()},
                               "access": file.access}
            for child in children.values():
                visit(child, (*stack, path))

        visit(entry, ())
        return documents

    def checks(self, targets):
        if not targets:
            yield from self.files
        for target in targets:
            directory = (self.cwd / Path(target).expanduser()).resolve()
            if directory.is_dir():
                yield from (File(path.stem, path.resolve(), directory) for path in sorted(directory.rglob("*.toml")))
            else:
                yield self.find(target)
