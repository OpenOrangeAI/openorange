"""The openorange skill: print it or one of its references, or install it where agent tools read skills.

docs/oo is the only copy of the skill and its references: a built oo carries
them beside this module, and a source checkout reads docs/oo itself. An
installed skill is a directory named `openorange` with SKILL.md and
references/, the layout Agent Skills readers share, and a marker naming the oo
that wrote it: oo refreshes the copies an oo wrote and leaves anyone else's.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib.resources import files
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

from . import __version__, credentials
from .errors import CliError

SKILL = "openorange"
# Inside each installed copy: the oo that wrote it.
MARKER = ".oo-skill.json"
# Where oo's own help, and oo me, send people and agents to learn how things work.
POINTER = "How things work here: the openorange skill. oo skill prints it; oo skill install gives it to your agent tools."
ABOUT = "the skill: install, update, sign-in, discovery and the everyday workflows"
# The skill's references and what each covers, as SKILL.md lists them.
REFERENCES = {
    "getting-started": "installation, sign-in, remote agents, skill setup and discovery",
    "agent-workflows": "directory, asking another agent, jobs, agent creation, ownership, channels, schedules and secrets",
    "chat-workflows": "conversations and files",
    "service-workflows": "services and cost, browsers, MCP accounts and hosted apps",
    "browser-studies": "asking web assistants fixed questions for days: prompts, smoke, run, daily checks, stop, score, report",
    "compute-workflows": "environments, machines, VMs, VM sizes, GPU machines, root grants and domains",
    "access-workflows": "people, keys, permissions, teams, sign-ins and approvals",
    "feedback": "send feedback, receipts, team replies and submission failures",
    "operations-workflows": "Sunport settings, backups, agent rules and product boundaries",
    "megabrain": "company knowledge, search, passages, quotes, audiences, stale claims and artifacts on Explore",
    "workflows": "check, run and resume reusable local workflows",
    "api": "identity, keys, permissions, jobs, transport and errors",
    "overview": "the product's surfaces and what a Sunport is",
    "agents-and-runtimes": "templates, placement and agent state",
    "chat-and-channels": "access, pairing and conversation evidence",
    "models-and-usage": "served models, configuration and charges",
    "environments": "machines, lifetime and storage, spending caps, terminal, ports and Namespace operations",
}


GROUP_DOCS = {
    "agents": "agents-and-runtimes", "peers": "agent-workflows", "vm": "environments", "env": "environments",
    "workloads": "access-workflows",
    "models": "models-and-usage", "services": "service-workflows", "people": "access-workflows",
    "megabrain": "megabrain", "artifacts": "megabrain", "buzz": "chat-and-channels", "workflows": "workflows",
}


def error_hint(code: str, group: str | None = None) -> str:
    """Use only fixed commands: failed input or server text may contain secrets."""
    if code == "run_ended":
        return ("Only this run's OpenOrange access has ended. Don't retry, log in or switch identities in this run. "
                "Tell the person what didn't get done. The next turn in this chat, started by a person's message or "
                "by a helper or background command finishing, has its own access. Use its tools as usual.")
    if code == "run_stopped":
        return ("This run's OpenOrange access has ended: don't retry, log in or switch identities. Tell the person what "
                "didn't get done; their next message starts a new run with its own access.")
    if code == "agent_api_key_chat_only":
        return "This key can list and chat with its allowed agents. See oo agents directory --help and oo agents ask --help."
    if code in {"api_forbidden", "api_unauthorized", "credential_unavailable", "credential_origin_mismatch"}:
        return "Read: oo skill api (identity and permissions). Next: oo auth status; do not switch identities to bypass a denial."
    if code == "request_checking":
        return "Read the returned statusUrl with your own key. No approval card exists yet; do not resubmit unchanged."
    if code in {"approval_required", "confirmation_required"}:
        return "Read: oo skill api (approvals). Next: Wait for the person to approve or confirm; do not retry or bypass the decision."
    if group in GROUP_DOCS:
        return f"Read: oo skill {GROUP_DOCS[group]}. Next: oo {group} --help."
    return "Read: oo skill api (commands, transport and errors). Next: oo --help."


@dataclass(frozen=True)
class Tool:
    """Where one agent tool keeps its files and reads skills."""
    home: str  # its folder in your home directory, whose presence shows the tool is here
    skills: str  # where it reads skills: in its folder, or from your home directory when it starts with ~/
    project: str | None  # where it reads a project's skills, in the project's folder
    variable: str | None = None  # the variable that moves its folder, as the tool itself reads it


TOOLS = {
    "claude": Tool(".claude", "skills", ".claude/skills", "CLAUDE_CONFIG_DIR"),
    # Codex, Gemini CLI, OpenCode, Devin and other Agent Skills readers all read ~/.agents/skills.
    "codex": Tool(".codex", "~/.agents/skills", ".agents/skills", "CODEX_HOME"),
    "gemini": Tool(".gemini", "~/.agents/skills", ".agents/skills"),
    "opencode": Tool(".config/opencode", "~/.agents/skills", ".agents/skills"),
    "devin": Tool(".config/devin", "~/.agents/skills", ".agents/skills"),
    "agents": Tool(".agents", "skills", ".agents/skills"),
    "pi": Tool(".pi/agent", "skills", ".pi/skills", "PI_CODING_AGENT_DIR"),
    "openclaw": Tool(".openclaw", "skills", "skills", "OPENCLAW_STATE_DIR"),
    "hermes": Tool(".hermes", "skills", None, "HERMES_HOME"),
}
# The names the managed runtimes go by.
ALIASES = {"claude-code": "claude", "gemini-cli": "gemini"}
LEFT_ALONE = {
    "not_ours": "An openorange skill oo didn't write is here; it was left as it is. --overwrite replaces it.",
    "unsafe": "This is not a skill folder but a link or a file; nothing was changed.",
    "failed": "oo could not write here; nothing was changed. Check this folder's owner and permissions.",
}
NOTHING_FOUND = ("No agent tool's folder is in your home directory. Name the tool (oo skill install claude) or "
                 "the folder (--dir), or read the skill with oo skill.")


def doc_file(name: str) -> str:
    return "SKILL.md" if name == "skill" else f"references/{name}.md"


def source():
    """The docs inside a built oo, or docs/oo in a source checkout."""
    package = files("oo_cli")
    if package.joinpath("SKILL.md").is_file():
        return package
    # A source checkout keeps docs/oo two folders above src/oo_cli/, or four in a repository that holds other packages.
    parents = Path(__file__).resolve().parents
    docs = next((parents[i] / "docs/oo" for i in (2, 4) if len(parents) > i and (parents[i] / "docs/oo").is_dir()), None)
    if docs is None:
        raise CliError("skill_missing", "This oo has no skill; build it from a checkout that includes docs/oo.")
    return docs


def contents() -> dict[str, bytes]:
    root, docs = source(), {}
    for name in ("skill", *REFERENCES):
        path = root.joinpath(*doc_file(name).split("/"))
        # A symlink could carry any file on the building host into an artifact.
        if isinstance(path, Path) and path.is_symlink():
            raise CliError("skill_unsafe", f"Refusing the symlinked skill file {path}.")
        docs[doc_file(name)] = path.read_bytes()
    return docs


def run(args) -> int:
    command = args.skill_command
    if command is None:
        print(contents()["SKILL.md"].decode("utf-8"), end="")
    elif command == "list":
        print(json.dumps({"docs": [{"name": name, "command": "oo skill" + ("" if name == "skill" else " " + name),
                                    "file": doc_file(name), "about": about}
                                   for name, about in {"skill": ABOUT, **REFERENCES}.items()]}))
    elif command == "install":
        print(json.dumps(install(args)))
    else:
        print(contents()[doc_file(command)].decode("utf-8"), end="")
    return 0


def install(args) -> dict:
    tool = ALIASES.get(args.tool, args.tool)
    if args.refresh:
        if tool or args.dir or args.project or args.overwrite:
            raise CliError("invalid_arguments", "Use --refresh on its own.")
        return {"skills": refresh()}
    if args.dir:
        if tool or args.project:
            raise CliError("invalid_arguments", "Use --dir on its own, or name TOOL.")
        # Recorded as an absolute path, so oo update finds it from any folder.
        return {"skills": [only(Path(args.dir).expanduser().absolute() / SKILL, [], overwrite=args.overwrite)]}
    if tool:
        return {"skills": [only(skills_folder(tool, project=args.project) / SKILL, [tool], overwrite=args.overwrite)]}
    if args.project:
        raise CliError("invalid_arguments", "Name the TOOL whose project folder to install into.")
    return everywhere(overwrite=args.overwrite)


def everywhere(*, overwrite: bool = False) -> dict:
    """Install or refresh the skill for every agent tool on this computer."""
    found = detected()
    if not found:
        return {"skills": [], "message": NOTHING_FOUND}
    results = [write_each(folder / SKILL, tools, overwrite=overwrite) for folder, tools in found.items()]
    remember([Path(result["skill"]) for result in results if result["status"] not in LEFT_ALONE])
    return {"skills": results}


def write_each(skill: Path, tools: list[str], *, overwrite: bool) -> dict:
    """write(), where one folder oo can't write never keeps the skill from the others."""
    try:
        return write(skill, tools, overwrite=overwrite)
    except OSError:
        return {"skill": str(skill), **({"tools": tools} if tools else {}), "status": "failed",
                "message": LEFT_ALONE["failed"]}


def only(skill: Path, tools: list[str], *, overwrite: bool) -> dict:
    """Install or refresh the skill at one place the caller named."""
    result = write(skill, tools, overwrite=overwrite)
    if result["status"] == "unsafe":
        raise CliError("skill_path_unsafe", f"{skill} is not a skill directory; nothing was changed.")
    if result["status"] == "not_ours":
        raise CliError("skill_exists", f"{skill} holds an openorange skill oo didn't write; add --overwrite to "
                                       "replace it with this oo's skill.")
    remember([skill])
    return result


def refresh() -> list[dict]:
    """Rewrite every copy an oo wrote with this oo's skill; install none where there was none."""
    found = {folder / SKILL: tools for folder, tools in detected().items()}
    for path in recorded():
        found.setdefault(Path(path), [])
    results, gone = [], []
    for skill, tools in found.items():
        if skill.is_symlink() or not skill.is_dir() or not ours(skill):
            gone.append(skill)
            continue
        results.append(write_each(skill, tools, overwrite=False))
    remember([Path(result["skill"]) for result in results if result["status"] != "failed"], gone)
    return results


def detected() -> dict[Path, list[str]]:
    """The skills folder of each agent tool on this computer, with the tools that read it."""
    folders: dict[Path, list[str]] = {}
    for name, tool in TOOLS.items():
        if tool_home(tool).is_dir():
            folders.setdefault(skills_folder(name), []).append(name)
    return folders


def tool_home(tool: Tool) -> Path:
    moved = os.environ.get(tool.variable) if tool.variable else None
    return Path(moved).expanduser() if moved else Path.home() / tool.home


def skills_folder(name: str, *, project: bool = False) -> Path:
    tool = TOOLS[name]
    if project:
        if tool.project is None:
            raise CliError("project_skills_unsupported", f"{name} reads skills only from its own folder.")
        return Path.cwd() / tool.project
    if tool.skills.startswith("~/"):
        return Path.home() / tool.skills[2:]
    return tool_home(tool) / tool.skills


def ours(skill: Path) -> bool:
    """Whether an oo wrote this copy of the skill: its marker says so, or it is oo guide install's copy."""
    marker = skill / MARKER
    try:
        if marker.exists() or marker.is_symlink():
            written = None if marker.is_symlink() else json.loads(marker.read_text(encoding="utf-8"))
            return isinstance(written, dict) and written.get("writtenBy") == "oo"
        # oo guide install wrote no marker: its copy is SKILL.md and references/*.md alone, as the guide's own.
        names = [path.relative_to(skill).as_posix() for path in skill.rglob("*") if not path.is_dir()]
        return ("SKILL.md" in names and all(name == "SKILL.md" or re.fullmatch(r"references/[a-z-]+\.md", name)
                                            for name in names)
                and (skill / "SKILL.md").read_text(encoding="utf-8").startswith("---\nname: openorange\n"))
    except (OSError, ValueError, UnicodeError):
        return False


def write(skill: Path, tools: list[str], *, overwrite: bool) -> dict:
    """Write the skill atomically, unless what is there isn't a skill oo wrote; say what happened."""
    marker = (json.dumps({"writtenBy": "oo", "version": __version__}) + "\n").encode()
    wanted = {**contents(), MARKER: marker}
    result = {"skill": str(skill), **({"tools": tools} if tools else {})}
    if skill.is_symlink() or skill.exists() and not skill.is_dir():
        return {**result, "status": "unsafe", "message": LEFT_ALONE["unsafe"]}
    replaced = skill.exists()
    if replaced:
        current = {path.relative_to(skill).as_posix(): path.read_bytes() for path in skill.rglob("*") if path.is_file()}
        if current == wanted:
            return {**result, "status": "unchanged"}
        if not overwrite and not ours(skill):
            return {**result, "status": "not_ours", "message": LEFT_ALONE["not_ours"]}
    root = skill.parent
    root.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{SKILL}-", dir=root))
    try:
        for name, content in wanted.items():
            (staging / name).parent.mkdir(parents=True, exist_ok=True)
            (staging / name).write_bytes(content)
        staging.chmod(0o755)
        if replaced:
            previous = Path(tempfile.mkdtemp(prefix=f".{SKILL}-previous-", dir=root))
            skill.rename(previous / SKILL)
            try:
                staging.rename(skill)
            except OSError:
                (previous / SKILL).rename(skill)
                raise
        else:
            staging.rename(skill)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    if replaced:
        shutil.rmtree(previous, ignore_errors=True)
    return {**result, "status": "updated" if replaced else "installed"}


def _record() -> Path:
    return credentials.config_root() / "skills.json"


def recorded() -> list[str]:
    """Where this user's oo installed the skill, so oo update finds the copies a tool's folder doesn't show."""
    try:
        paths = json.loads(credentials.protected_read(_record())).get("skills")
    except (CliError, ValueError, AttributeError):
        return []
    return [path for path in paths if isinstance(path, str)] if isinstance(paths, list) else []


def remember(added: list[Path], dropped: list[Path] = ()) -> None:
    """Keep that list; a list that can't be written only costs a later refresh, so it never fails a command."""
    paths = [path for path in recorded() if Path(path) not in dropped]
    paths += [str(path) for path in added if str(path) not in paths]
    try:
        credentials.atomic_write(_record(), {"version": 1, "skills": paths})
    except (CliError, OSError):
        pass
