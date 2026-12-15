"""Install workflow files from live folders and immutable git or Megabrain versions."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from difflib import unified_diff
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from . import auth, confirm, credentials, megabrain, portable, transport
from .errors import CliError
from .workflow_catalog import File, private_dir, root
from .workflow_model import Workflow, invalid, named, require
from .workflow_values import EXPRESSION
from .workflows import print_json


@dataclass(frozen=True)
class Source:
    alias: str
    kind: str
    location: str
    ref: str | None = None
    subdir: str = ""
    pin: str | None = None
    origin: str | None = None
    version: int | None = None

    @property
    def stored(self):
        return root() / "store" / self.alias / str(self.pin)

    def files(self, snapshot=None):
        if self.kind == "megabrain":
            base = snapshot or self.stored
            yield File(self.alias, base / (self.alias + ".toml"), base, self.alias, self.pin, asdict(self))
            return
        base = Path(self.location) if self.kind == "folder" else (snapshot or self.stored) / self.subdir
        for path in sorted(base.rglob("*.toml")):
            if not path.is_file() or not path.resolve().is_relative_to(base.resolve()):
                continue
            parts = path.relative_to(base).with_suffix("").parts
            if ".git" in parts:
                continue
            if "workflows" in parts[:-1]:
                i = parts.index("workflows")
                parts = parts[:i] + parts[i + 1:]
            elif base.name != "workflows" and not (len(parts) == 1 and (self.kind == "folder" or self.subdir)):
                continue
            yield File("/".join(parts), path.resolve(), base.resolve(), self.alias, self.pin)

    def snapshot(self, args, scratch):
        if self.kind == "folder":
            return self
        if self.kind == "git":
            repo = scratch / "repo"
            repo.mkdir()
            git(repo, "init", "--quiet", "--bare")
            git(repo, "fetch", "--quiet", "--depth=1", "--no-tags", "--", self.location, self.ref or "HEAD")
            pin = git(repo, "rev-parse", "--verify", "FETCH_HEAD^{commit}").strip()
            with (scratch / "archive.tar").open("w+b") as archive:
                git(repo, "archive", pin, stdout=archive)
                archive.seek(0)
                with tarfile.open(fileobj=archive) as contents:
                    contents.extractall(scratch / "files", filter=regular_files)
            return replace(self, pin=pin)
        credential = sunport(args, self.origin)
        path = self.megabrain_path()
        version = int(self.ref) if self.ref else auth.request(credential.origin, "GET", path, token=credential.token).get("latestVersion")
        require(type(version) is int and version > 0, "Megabrain did not give a source version.")
        pinned = replace(self, origin=credential.origin, version=version)
        return replace(pinned, pin=f"{version}-{pinned.read_pin(credential)}")

    def megabrain_path(self):
        path = f"/api/v1/megabrain/sources/{self.location}"
        return f"{path}/versions/{self.version}" if self.version else path

    def read_pin(self, credential):
        read = auth.request(credential.origin, "GET", self.megabrain_path(), token=credential.token,
                            max_response_bytes=transport.DEFAULT_MAX_RESPONSE_BYTES)
        version = read.get("version")
        digest = version.get("sha256") if isinstance(version, dict) else None
        require(isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest), "Megabrain did not give the version's SHA-256.")
        return digest


def pinned_text(args, entry):
    source = Source(**entry)
    credential = sunport(args, source.origin)
    raw = transport.run_buffered(transport.Request(method="GET", path=source.megabrain_path() + "/content",
                                                   base_url=credential.origin, token=credential.token))
    require(source.pin == f"{source.version}-{sha256(raw).hexdigest()}",
            "Megabrain bytes do not match the version's SHA-256.")
    try:
        return raw.decode("utf-8")
    except UnicodeError:
        raise invalid("A Megabrain workflow must be UTF-8 TOML.") from None


def read(args, file):
    return Workflow.read(file.path, pinned_text(args, file.access) if file.access else None)


def sunport(args, origin=None):
    credential = credentials.resolve(getattr(args, "sunport", None) or origin, getattr(args, "token_file", None))
    require(origin is None or credential.origin == origin, "This workflow source belongs to a different Sunport.")
    return credential


def regular_files(member, path):
    # No symlinks, git hooks, or checkout filters from the fetched repository.
    return tarfile.data_filter(member, path) if member.isfile() or member.isdir() else None


def git(directory, *args, stdout=None):
    try:
        completed = subprocess.run(["git", "-c", "protocol.ext.allow=never", "-C", str(directory), *args],
                                   env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}, stdout=stdout or subprocess.PIPE,
                                   stderr=subprocess.PIPE, check=True)
        return completed.stdout.decode("ascii") if stdout is None and completed.stdout else ""
    except (OSError, subprocess.SubprocessError):
        raise invalid("Git could not read this source or ref. Check the URL, ref, and your Git access.") from None


def parse(target, alias):
    if target.startswith("megabrain:"):
        source, version = megabrain._target(target, "source")
        return Source(alias or "source-" + source[:8], "megabrain", source, str(version) if version else None)
    path = Path(target).expanduser().resolve()
    if path.is_dir():
        return Source(alias or source_name(path.name), "folder", str(path))
    if target.startswith("github.com/"):
        target = "https://" + target
    scp = re.fullmatch(r"((?:[\w.-]+@)?[\w.-]+:)([^\s]+)", target)
    url = urlsplit(target)
    if url.scheme in {"https", "ssh", "file"}:
        require(not url.password and (url.scheme == "ssh" or url.username is None) and not url.query and not url.fragment,
                "Use Git's own credentials, not credentials or queries in the source URL.")
        prefix = target[:len(target) - len(url.path)]
        tail = url.path
    elif scp:
        prefix, tail = scp.groups()
    else:
        raise invalid("Use a folder, a Git HTTPS or SSH URL, or megabrain:source/ID[@VERSION].")
    repo, sep, subdir = tail.partition("//")
    if sep and "@" in subdir:
        subdir, _, ref = subdir.rpartition("@")
    else:
        repo, _, ref = repo.rpartition("@") if "@" in repo else (repo, "", "")
    require(repo and (not ref or not ref.startswith("-")), "Invalid Git repository or ref.")
    require(not subdir or not PurePosixPath(subdir).is_absolute() and ".." not in PurePosixPath(subdir).parts,
            "The Git subfolder must stay in the repository.")
    return Source(alias or source_name(PurePosixPath(repo).name.removesuffix(".git")), "git", prefix + repo, ref or None, subdir)


def source_name(value):
    name = re.sub(r"[^A-Za-z0-9_-]+", "-", value)
    return name if named(name) else "source-" + name


def saved():
    manifest = root() / "sources.json"
    if not manifest.exists():
        return {}
    return {alias: Source(**entry) for alias, entry in json.loads(credentials.protected_read(manifest)).items()}


@contextmanager
def edit_sources():
    private_dir(credentials.config_root())
    private_dir(root())
    with (root() / "sources.lock").open("a+b") as file:
        portable.lock(file.fileno())
        yield saved()


def save_sources(entries):
    credentials.atomic_write(root() / "sources.json", {alias: asdict(source) for alias, source in entries.items()})


def installed_files():
    for entry in saved().values():
        yield from entry.files()


def summarize(files):
    for name, flow in files.items():
        print(f"  {name}: {flow.description}", file=sys.stderr)
        if flow.secrets:
            print("    Secrets: " + ", ".join(flow.secrets), file=sys.stderr)
        for step in flow.steps:
            if step.kind == "http":
                http = step.data["http"]
                target = http["url"]
                if EXPRESSION.search(target):
                    # Origins assembled from inputs or secret URLs are not known at installation.
                    target = "<URL set at runtime>"
                else:
                    target = urlsplit(target).hostname or "<invalid URL>"
                action = f"{http.get('method', 'GET')} {target}"
            elif step.kind == "uses":
                action = "uses " + step.data["uses"]
            else:
                action = ("oo " if step.kind == "oo" else "") + " ".join(step.words[:2 if step.kind == "oo" else 1])
            values = [str(value) for key, value in step.data.items() if key in {"env", "stdin", "http"}]
            names = [name for name in flow.secrets if any(f"secrets.{name}" in value for value in values)]
            if names:
                action += " (uses " + ", ".join(names) + ")"
            print(f"    {step.id}: {action}", file=sys.stderr)


def compare(before, after):
    for name in sorted(before.keys() | after.keys()):
        old = before[name].source.splitlines(keepends=True) if name in before else []
        new = after[name].source.splitlines(keepends=True) if name in after else []
        if old != new:
            print("".join(unified_diff(old, new, f"before/{name}.toml", f"after/{name}.toml")), end="\n", file=sys.stderr)


def install(args, candidate, before=None):
    require(named(candidate.alias), "Use a source alias such as company-playbook.")
    private_dir(credentials.config_root())
    base = private_dir(root())
    with TemporaryDirectory(prefix="source-stage-", dir=base) as temp:
        scratch = Path(temp)
        snapshot = scratch / "files"
        snapshot.mkdir()
        source = candidate.snapshot(args, scratch)
        files = {file.name: read(args, file) for file in source.files(snapshot)}
        require(files, "The source has no workflow files.")
        if before == source:
            print_json({"source": source.alias, "pin": source.pin, "changed": False})
            return
        print(f"{source.alias}: {source.kind} {source.location} ({source.pin or 'live folder'})", file=sys.stderr)
        summarize(files)
        if before is not None:
            compare({file.name: read(args, file) for file in before.files()}, files)
            if source.kind == "git":
                old, new = source_tree(before.stored), source_tree(snapshot)
                workflow_paths = {file.path.relative_to(tree.resolve()).as_posix() for entry, tree in ((before, before.stored), (source, snapshot))
                                  for file in entry.files(tree)}
                for name in sorted((old.keys() | new.keys()) - workflow_paths):
                    if old.get(name) != new.get(name):
                        print(f"  Companion file changed: {name}", file=sys.stderr)
        confirm.prompt("Trust these workflows to run as you?", args.yes)
        with edit_sources() as entries:
            require(entries.get(source.alias) == before, "This source changed while you reviewed it; try again.")
            if source.kind == "git" and not source.stored.exists():
                source.stored.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
                if os.name != "nt":
                    for file in snapshot.rglob("*"):
                        if file.is_file():
                            file.chmod(file.stat().st_mode & ~0o222)
                snapshot.rename(source.stored)
            entries[source.alias] = source
            save_sources(entries)
        print_json({"source": source.alias, "pin": source.pin, "workflows": sorted(files)})


def source_tree(path):
    files = {}
    for file in path.rglob("*"):
        if file.is_file() and not file.is_symlink():
            with file.open("rb") as content:
                files[file.relative_to(path).as_posix()] = file_digest(content, "sha256").digest()
    return files


def run(args):
    command = args.workflow_command
    entries = saved()
    if command == "add":
        source = parse(args.source, args.alias)
        require(source.alias not in entries, "A workflow source already uses that alias. Use update or choose another alias.")
        install(args, source)
    elif command == "update":
        if args.source:
            alias, sep, ref = args.source.partition("@")
            require(alias in entries, "No workflow source has that alias.")
            sources = [entries[alias]]
        else:
            sep, ref, sources = "", "", entries.values()
        failed = 0
        for source in sources:
            if sep:
                require(source.kind != "folder", "A local folder is live and has no ref.")
                if source.kind == "megabrain":
                    require(not ref or ref.isdecimal() and int(ref) > 0, "Use a Megabrain version number or an empty ref for the latest.")
            candidate = replace(source, ref=ref or None, version=None) if sep else replace(source, version=None)
            try:
                install(args, candidate, source)
            except (CliError, transport.RequestFailure) as exc:
                if args.source:
                    raise
                error = exc.result["error"] if isinstance(exc, CliError) else {"code": exc.code}
                code = 3 if error["code"] == "confirmation_required" else 2
                failed = max(failed, code)
                print(json.dumps({"source": source.alias, "error": error}), file=sys.stderr)
        return failed
    else:
        alias = args.alias
        require(named(alias), "Invalid source alias.")
        with edit_sources() as entries:
            source = entries.pop(alias, None)
            require(source is not None, "No workflow source has that alias.")
            save_sources(entries)
            # Never delete a live folder. Keep the lock so a concurrent add cannot lose its new files.
            if source.kind != "folder" and source.stored.parent.is_dir():
                shutil.rmtree(source.stored.parent)
        print_json({"removed": alias})
    return 0
