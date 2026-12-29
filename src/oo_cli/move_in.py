"""oo move-in: one command that brings a person's laptop to their own agent's VM, safely.

It signs in when needed, chooses the person's own agent (one they manage and own, whose VM no other agent shares and
nobody else works on; someone else's only with --shared), reads this computer without changing it (move_in_scan), and
shows everything that would move, and what stays behind, before anything runs. One checklist on the terminal confirms
it, read there rather than from stdin so it works through curl | sh; --yes takes the plan as shown, with secrets only
as named. Then each step runs once, and a rerun goes on from where one stopped: the plan and its progress are kept in
oo's own folder, mode 0600; a move that stops says what it did and didn't, and the oo move-in that goes on (stopped). A
later move never copies over what the agent changed in a repo on the VM since the last one. What the Sunport names
(agents, people, machines) is shown without control characters or escape sequences, and an agent ID it sends is used
only when it is one.

Before any step changes the VM, oo opens SSH to it and checks that it has room for what moves (preflight).
The steps: administrators add the packages and runtimes this computer uses to the Sunport's machine setup (Sunport-wide,
never replacing a version) and make the VM a machine; the repos, dotfiles and agent tools' setups (move_in_agents) are
copied over one SSH connection (move_in_copy); the secrets the person picks are set for them on the agent; and it waits
for the machine's setup install. The agent, and anyone who may chat with it, can read what moves into its VM, and oo
says so before it asks.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import datetime
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shlex
import sys
import time
import unicodedata
import uuid
from urllib.parse import quote

from . import access, auth, credentials, github, jobs, machines, managed, old_names, portable, relay, transport
from .agents import INSTRUCTIONS_MAX, capacity_entry, month_usd, network_mode, new_agent_place, no_place, vm_monthly
from . import move_in_agents as agent_tools
from . import move_in_copy as copying
from . import move_in_scan as scanning
from .errors import CliError

STEPS = ("setup", "machine", "repos", "dotfiles", "agents", "secrets")
# The agent runtimes by the names people know them.
RUNTIME_NAMES = {"openclaw": "OpenClaw", "hermes": "Hermes", "codex": "Codex", "claude-code": "Claude Code",
                 "gemini-cli": "Gemini CLI", "opencode": "opencode", "pi": "Pi", "devin": "Devin"}
AGENT_ID = re.compile(r"[a-z0-9][a-z0-9-]{1,62}")
# A service VM's name, as oo vm plan takes it: lowercase letters, digits and single dashes, from a letter.
VM_NAME = re.compile(r"[a-z](?:-?[a-z0-9])*")
# A repo's folder under ~/code on the VM, as --into names it.
FOLDER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
# A GitHub repo as --from-github names it, OWNER/REPO, in the characters GitHub allows.
GITHUB_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}")
# Where a person gives OpenOrange's GitHub App a repo it can't reach yet.
GITHUB_INSTALL = f"{github.GITHUB}/apps/{github.APP_SLUG}/installations/new"
# What git says when the app can't reach a repo, or the repo isn't there.
GITHUB_UNREACHABLE = re.compile(r"not found|denied|could not read username|authentication failed|\b403\b", re.I)
# A terminal escape sequence: CSI (ESC [ … final), OSC (ESC ] … BEL or ESC \), or ESC and the character after it.
ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?|\x1b.?", re.S)
# A new agent runs OpenClaw, the runtime the dashboard's New agent offers first, unless --runtime names another or an
# agent tool that moves is one (move_in_agents.RUNTIMES): then it runs that, as the tool did here.
NEW_AGENT_RUNTIME = "openclaw"
# The runtimes --runtime makes a new agent with (oo agents create --runtime, but for Devin, which needs its own
# subscription), and none: a bare service VM, with no agent, made instead.
NEW_RUNTIMES = ("openclaw", "hermes", "claude-code", "codex", "gemini-cli", "opencode")
NO_AGENT = "none"
# What --plan calls the agent it plans for when there is none yet: one named when oo move-in runs.
NEW_AGENT = "a new agent"
# A new agent's VM takes about 20 minutes; oo waits longer than that before it says to run it again.
CREATE_SECONDS = 45 * 60
# How long a new agent's VM may take to show in the Sunport's lists of VMs once it is created, and the pauses between
# reads of them, longer each time. Then oo stops with the command that goes on from there.
VM_LISTED_SECONDS = 10 * 60
VM_LISTED_PAUSES = (5, 10, 20, 30)
# A VM OpenOrange keeps in its list as history.
RETIRED = {"deprovisioned", "not_provisioned"}
# The VM's files route keeps 1 GiB free, and so does a move (preflight).
DISK_MARGIN = 1024 ** 3
# The left-behind lines a plan shows; --json lists them all.
SHOWN_BEHIND = 15
# What oo says of a repo moved before whose VM copy the agent changed since: a later move never copies over it. And of
# one whose last copy stopped part way, leaving the VM copy in a state oo can't tell from the agent's work.
CHANGED_ON_VM = "changed on the VM since the last move; left as it is"
INTERRUPTED_ON_VM = ("its last copy stopped part way, so oo can't tell what changed on the VM since; left as it is "
                     "unless --continue-interrupted")
ON_VM = {"changed": CHANGED_ON_VM, "interrupted": INTERRUPTED_ON_VM}
NODE_VERSION, PYTHON_VERSION = re.compile(r"[1-9][0-9]"), re.compile(r"3\.[0-9]{1,2}")


def add_parser(groups, connection) -> None:
    parser = groups.add_parser("move-in", parents=[connection], help="bring this computer's repos, setup, dotfiles and "
                               "agent tools' setups to your own agent's VM", description=(
        "Move in: bring this computer's work to your own agent's VM, in one command. oo signs you in if needed, finds "
        "your agent (or makes one with --new-agent, showing its price first; at a terminal it asks where to move: "
        "one of your agents, a service VM of yours, or a new agent of any runtime or a bare VM), and reads this "
        "computer without changing anything or letting git run a hook, a filter, a signature check or a fetch: the "
        "git repos under the PATHs or --root folders (~/code, ~/src, ~/dev, ~/projects, ~/Developer, "
        "~/work and ~/repos by default) and any other folder or file named as a PATH, a short list of dotfiles, the "
        "Node, Python and Homebrew tools you use, and "
        "your agent tools' setups: Codex, Claude Code, Gemini CLI, opencode, Hermes, OpenClaw and Cursor's MCP "
        "servers.\n\n"
        "It then shows everything that would move, and what stays behind, and asks once; nothing runs before that. "
        "Your home folder is never a repo. Credentials never move: ~/.ssh, ~/Library, cloud and registry sign-ins and "
        "oo's own, wherever they turn up; .env files, keys and certificates, kubeconfigs, Terraform state and "
        "variables, .har recordings and secrets files; a shell startup file holding any secret; any untracked file or "
        "dotfile that looks like it holds a token, or a user name or password in a URL, and one over 1 MiB that oo "
        "can't read for them (--include-unscanned moves those); and in a repo's .git, git-crypt and transcrypt keys, "
        "credential settings and remote URLs with a user name or password (its config is written on the VM without "
        "them). A repo git-crypt or transcrypt decrypts here stays unless --include-encrypted. A secret-looking file "
        "that git tracks, or tracked once, is in the repo's history, which moves with its .git: oo says so. The "
        "NAME=value lines of .env files that stay behind are offered as your own secrets on the agent, names only; "
        "none is set unless you pick it or name it with --secret. The agent, and anyone who may chat with it, can read "
        "what moves into its VM.\n\n"
        "Each repo goes to ~/code/NAME on the VM with rsync over one SSH connection through the Sunport (or as oo vm "
        "cp sends a folder, where rsync can't), only into a folder oo move-in made and only while it is as oo left it: "
        "one the VM had already, or one the agent changed since the last move (a commit, a branch, an edit or a new "
        "file), stays as it was, and --to ~/code/NAME-2 moves the repo beside it. So does one whose last copy stopped "
        "part way, unless --continue-interrupted. A PATH that is no repo and holds none moves as plain files, but for "
        "what its own .gitignore files leave out, to the same place under the VM's home (under ~/laptop/ and its full "
        "path from outside home), by the same rules; no .git goes with it. A file named moves as itself, the same way, "
        "only where the VM has nothing or over the copy oo left there, unchanged since. --to DIR puts the one PATH "
        "named at DIR instead, in the VM's home, by the same rules; --into NAME is the same as --to ~/code/NAME. "
        "Dotfiles go only where the VM has none, "
        ".gitconfig's identity, aliases and default branch with git config, and shell startup files to ~/.laptop/ for "
        "reference. An administrator's move also adds missing packages and runtimes to the Sunport's machine setup "
        "(Sunport-wide: new machines get them too; a different version already there stays) and makes the VM a "
        "machine. Someone else's agent, or one whose owner oo can't tell without asking, is refused unless --shared, "
        "and so is a machine others work on: everyone on it works as one Linux account and can read what moves.\n\n"
        "An agent tool's setup moves by a short list of each tool's files (its settings, instructions, commands, "
        "prompts, skills and MCP servers), file by file, only where the VM has nothing. Its sign-ins never move "
        "(auth.json, .credentials.json, ~/.claude.json but its MCP servers, OAuth files, .env files, OpenClaw's "
        "openclaw.json), nor its history, transcripts, sessions, logs or caches. A JSON or TOML config holding a key "
        "moves as a copy without it, each key a reference to a variable in the tool's own syntax, and its keys are "
        "offered as your secrets; an MCP server with a token in its command, arguments or URL stays, and so does a "
        "YAML config with anything secret in it, or any other file with a key written out in it. Nothing is "
        "installed, and a folder the agent's own runtime uses is never written: those files go to "
        "~/.laptop/agents/TOOL/, a skill to ~/workspace/skills where its name is "
        "free, and SOUL.md never over the agent's own. Sign in on the VM yourself (claude auth login, codex login "
        "--device-auth): the agent, and anyone who may chat with it, can use what you sign in to there.\n\n"
        "--from-github OWNER/REPO clones a GitHub repo on the VM instead, through OpenOrange's GitHub App, under the "
        "same rules; this computer isn't read. Where the VM isn't signed in to GitHub, oo github login runs there in "
        "this terminal: you approve on github.com, and the token stays on the VM. A repo the app can't reach stays, "
        "with the link that installs the app for it; a rerun fetches. --from-github alone offers the repos the app "
        "reaches, none ticked, in the checklist (--yes takes none).\n\n"
        "--credentials chooses what of your secrets moves (at a terminal oo asks): none (the default), as above; or "
        "all, a full move: .env "
        "files, keys, ~/.ssh, ~/.aws and the home folder's other credential places, agent tools' sign-ins and their "
        "configs with their keys in them, shell startup files, and repos' git credentials and git-crypt or transcrypt "
        "keys, all as they are, each only where the VM has none. oo's own sign-ins, macOS's Library and "
        "~/.ssh/authorized_keys never move, and the secrets found are ticked to set for you on the agent. Everyone who "
        "can read the VM can use them.\n\n"
        "What --new-agent makes runs what you choose (--runtime): openclaw, hermes, claude-code, codex, gemini-cli, "
        "opencode, or none, a bare VM with no agent. By default it mirrors the agent tool you bring with --agents "
        "(Hermes or OpenClaw first, then Claude Code, Codex, Gemini CLI, opencode), else OpenClaw; at a terminal oo "
        "asks, with that first. Any setup moves into any runtime: one brought into an agent of its own runtime goes "
        "where that runtime reads it; OpenClaw's workspace and Hermes' SOUL.md and memories go to the agent's "
        "workspace, which every runtime works in; each only where the VM has none, with a copy in "
        "~/.laptop/agents/TOOL/. A new agent takes the SOUL.md, CLAUDE.md, AGENTS.md or GEMINI.md brought as its "
        "instructions. Its chat apps you connect yourself (oo agents channels add), once the same bot stops running "
        "here.\n\n"
        "--vm NAME moves into a service VM of yours instead (oo vm list), and --runtime none makes one: no agent runs "
        "there, so every agent tool's setup goes where it reads it, as on this computer. Make an agent of it later, "
        "of any runtime: oo move-in --new-agent NAME --agents all in a terminal on that VM (oo vm shell NAME).\n\n"
        "--plan prints the plan and changes nothing, for a new agent when you have none yet. If a service VM needs "
        "Sunport access set up, the plan shows the blocker and the oo vm access NAME --setup command. With --json, "
        "target.blocker carries the same error as the refused move. Skills are listed when their SKILL.md can move. "
        "--json prints the plan and what was done as JSON. A rerun goes on "
        "from where one stopped, and copies again only what changed."), epilog=(
        "examples:\n"
        "  oo move-in --plan\n"
        "  oo move-in\n"
        "  oo move-in ~/code/api ~/code/web --agent nova\n"
        "  oo move-in --root ~/work --exclude '*.mp4' --skip setup,machine\n"
        "  oo move-in --new-agent \"Build box\"\n"
        "  oo move-in --new-agent Hermes --agents hermes --credentials all\n"
        "  oo move-in --new-agent Nova --agents hermes --runtime openclaw\n"
        "  oo move-in --new-agent devbox --runtime none --agents all\n"
        "  oo move-in --vm devbox --agents all --credentials all\n"
        "  oo move-in --agents codex,claude --skip repos,dotfiles\n"
        "  oo move-in --from-github ada/api --agent nova\n"
        "  oo move-in --agent nova --yes --secret OPENAI_API_KEY"))
    parser.add_argument("paths", nargs="*", metavar="PATH", help="a repo, a folder to find repos in, or any other "
                        "folder or file, moved as plain files; default the --root folders")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--agent", metavar="AGENT_ID", type=agent_id,
                        help="your agent to move into, by its ID from oo agents list")
    target.add_argument("--new-agent", metavar="NAME", help="make a new agent of your own with this name, its price shown "
                        "first, and move into it")
    target.add_argument("--vm", metavar="NAME", type=agent_id, help="a service VM of yours to move into, by its name "
                        "from oo vm list, where no agent runs")
    parser.add_argument("--runtime", choices=(*NEW_RUNTIMES, NO_AGENT), help="what runs what --new-agent makes: "
                        f"{', '.join(NEW_RUNTIMES)}, or {NO_AGENT} (a bare VM, no agent); by default what the agent tool "
                        "you bring ran, else openclaw; at a terminal oo asks, with that first")
    parser.add_argument("--credentials", choices=("none", "all"), help="none: secrets stay here (the default; at a "
                        "terminal oo asks); all: a full move, every secret and credential too, as it is")
    parser.add_argument("--root", dest="roots", action="append", default=[], metavar="DIR",
                        help="a folder to find repos in, four levels deep; repeat for more; replaces the defaults")
    parser.add_argument("--from-github", dest="from_github", action="append", default=[], metavar="OWNER/REPO",
                        type=github_repo, nargs="?", const=None, help="clone this GitHub repo on the VM instead of "
                        "reading this computer; repeat; alone, pick from the repos the app reaches there")
    parser.add_argument("--exclude", dest="excludes", action="append", default=[], metavar="GLOB",
                        help="leave out paths in repos, or whole repos, matching GLOB, such as '*.mp4' or build; repeat")
    parser.add_argument("--skip", dest="skips", action="append", default=[], type=skips, metavar="STEPS",
                        help="leave out steps, comma-separated: setup, machine, repos, dotfiles, agents, secrets")
    parser.add_argument("--agents", dest="agents", action="append", default=[], type=tool_list, metavar="TOOLS",
                        help="bring these agent tools' setups, comma-separated: " + ", ".join(agent_tools.TOOLS)
                             + ", or all; without it none move (at a terminal oo asks which), and the plan lists the "
                             "ones here")
    secrets = parser.add_mutually_exclusive_group()
    secrets.add_argument("--secret", dest="secrets", action="append", default=[], metavar="NAME",
                        help="set this secret for you on the agent, from a .env file or an agent tool's config that "
                             "stays behind; repeat")
    secrets.add_argument("--resume-secrets", metavar="MOVE",
                         help="reuse the secret selection saved by the unfinished move named in its rerun command")
    parser.add_argument("--plan", action="store_true", help="print the plan and change nothing")
    parser.add_argument("--json", dest="json_output", action="store_true", help="print the plan and the outcome as JSON")
    parser.add_argument("--yes", action="store_true", help="start without the checklist, as the plan shows it")
    parser.add_argument("--shared", action="store_true", help="move into someone else's agent, or a machine others work "
                        "on as well, who can read what moves")
    placed = parser.add_mutually_exclusive_group()
    placed.add_argument("--to", metavar="DIR", type=vm_place, help="where on the VM the one PATH goes, in its home "
                        "(~/work/api, or an absolute path in it), such as when one of its name is there already")
    placed.add_argument("--into", metavar="NAME", dest="to", type=lambda name: f"code/{folder_name(name)}",
                        help="the same as --to ~/code/NAME")
    parser.add_argument("--continue-interrupted", action="store_true", help="copy into a repo's folder on the VM whose "
                        "last copy stopped part way, over whatever the agent changed there since")
    parser.add_argument("--include-unscanned", action="store_true", help="also move untracked files and dotfiles over "
                        "1 MiB, which oo doesn't read for tokens, and agent tools' binary files (not images or fonts), "
                        "which it can't read for keys")
    parser.add_argument("--include-encrypted", action="store_true", help="also move repos git-crypt or transcrypt "
                        "decrypts here: their files move readable; their key never does")


def agent_id(value: str) -> str:
    if not AGENT_ID.fullmatch(value):
        raise argparse.ArgumentTypeError("agent ID")
    return value


def folder_name(value: str) -> str:
    if not FOLDER_NAME.fullmatch(value):
        raise argparse.ArgumentTypeError("folder name")
    return value


def vm_place(value: str) -> str:
    """--to's DIR as a place from the VM's home (work/api, for ~/work/api or work/api), or an absolute path, which
    home_place makes one once oo reaches the VM; never with .., nothing, or a character that isn't printable."""
    parts = [part for part in value.removeprefix("~/").split("/") if part not in ("", ".")]
    if not parts or ".." in parts or value.startswith("~") and not value.startswith("~/") or not value.isprintable():
        raise argparse.ArgumentTypeError("a place in the VM's home, such as ~/work/api")
    return ("/" if value.startswith("/") else "") + "/".join(parts)


def home_place(link: Link, credential: credentials.Credential, target: Target, path: str) -> str:
    """An absolute --to DIR as a place from the VM's home, which the VM says: refused outside it, or for a new agent,
    whose VM isn't there yet to say."""
    if target.new:
        raise CliError("invalid_arguments", f"--to {path}: the new agent's VM isn't made yet to say where its home is; "
                                            "give the place in it, such as ~/work/api.")
    home = link.open(credential, target).check('printf "%s" "$HOME"').decode("utf-8", "surrogateescape").rstrip("/")
    if not path.startswith(f"{home}/"):
        raise CliError("invalid_arguments", f"--to {path} isn't in the VM's home, {home}: give a place in it.")
    return path.removeprefix(f"{home}/")


def github_repo(value: str) -> str:
    repo = value.removesuffix(".git")
    if not GITHUB_REPO.fullmatch(repo):
        raise argparse.ArgumentTypeError("OWNER/REPO")
    return repo


def skips(value: str) -> frozenset[str]:
    chosen = {part.strip() for part in value.split(",") if part.strip()}
    if not chosen or chosen - set(STEPS):
        raise argparse.ArgumentTypeError("steps")
    return frozenset(chosen)


def tool_list(value: str) -> frozenset[str]:
    try:
        return agent_tools.tool_names(value)
    except ValueError:
        raise argparse.ArgumentTypeError("agent tools") from None


# ---------------------------------------------------------------------------------------------------------- terminal


def terminal() -> bool:
    """Whether a person sees this command's stderr, so oo may ask them and show progress."""
    try:
        return os.isatty(sys.stderr.fileno())
    except (OSError, ValueError):
        return False


class Prompt:
    """Questions to whoever runs oo, answered at the terminal itself (/dev/tty, the console on Windows), as oo
    connect asks: through curl | sh too, where stdin is the script. None means nobody can answer here."""

    def __init__(self) -> None:
        self.handle = None
        self.failed = False

    def available(self) -> bool:
        if self.handle is None and not self.failed and terminal():
            try:
                self.handle = portable.open_terminal()
            except OSError:
                self.failed = True
        return self.handle is not None

    def ask(self, question: str) -> str | None:
        if not self.available():
            return None
        sys.stderr.write(question)
        sys.stderr.flush()
        line = self.handle.readline()
        return line.rstrip("\r\n") if line else None

    def close(self) -> None:
        if self.handle is not None:
            self.handle.close()


class Say:
    """Progress, on stderr while a person watches: never on stdout, which carries the plan and the outcome."""

    def __init__(self) -> None:
        self.on = terminal()

    def __call__(self, text: str) -> None:
        if self.on:
            print(f"› {text}", file=sys.stderr, flush=True)


class Link:
    """The SSH connection to the agent's VM (move_in_copy.connect): opened the first time a step needs it, at the
    latest by the preflight before anything changes the VM, then kept for the rest of the run, as each new one costs
    the Sunport a key job."""

    def __init__(self, args, say: Say) -> None:
        self.args, self.say, self.remote = args, say, None

    def open(self, credential: credentials.Credential, target: Target) -> copying.Remote:
        if self.remote is None:
            self.say(f"Opening SSH to {target.name}'s VM through the Sunport…")
            self.remote = copying.connect(self.args, credential, target.agent, vm=target.vm)
        return self.remote

    def close(self) -> None:
        if self.remote is not None:
            self.remote.close()
            self.remote = None


class Style:
    def __init__(self, stream) -> None:
        try:
            self.on = stream.isatty() and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"
        except (AttributeError, ValueError):
            self.on = False

    def _wrap(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.on else text

    def bold(self, text: str) -> str:
        return self._wrap("1", text)

    def dim(self, text: str) -> str:
        return self._wrap("2", text)

    def warn(self, text: str) -> str:
        return self._wrap("33", text)

    def good(self, text: str) -> str:
        return self._wrap("32", text)


def plain(value: str | None) -> str | None:
    """Text the Sunport sent, such as an agent's or a person's name, as a terminal may show it: without escape
    sequences or any control or format character, which could rewrite the screen or reorder what it shows."""
    if value is None:
        return None
    return "".join(character for character in ESCAPE.sub("", str(value))
                   if unicodedata.category(character) not in ("Cc", "Cf"))


def counted(number: int, thing: str) -> str:
    return f"{number:,} {thing}" + ("" if number == 1 else "s")


def size_text(count: float) -> str:
    """A size as people read it: 812.4 MB."""
    for unit in ("B", "KB", "MB", "GB"):
        if count < 1000 or unit == "GB":
            return f"{count:.0f} {unit}" if unit == "B" else f"{count:.1f} {unit}"
        count /= 1000
    return f"{count:.1f} GB"


# --------------------------------------------------------------------------------------------------------------- API


class Api:
    def __init__(self, credential: credentials.Credential) -> None:
        self.credential = credential

    def __call__(self, method: str, path: str, body: dict | None = None, *, sensitive: str | None = None) -> dict:
        return auth.request(self.credential.origin, method, path, token=self.credential.token, body=body,
                            sensitive=sensitive, held_seconds=60 if path.endswith("/stats") else 0)


def refusal(failure: transport.RequestFailure) -> str | None:
    body = failure.details.get("body")
    return body.get("error") if isinstance(body, dict) else None


def said(failure: transport.RequestFailure) -> str | None:
    body = failure.details.get("body")
    message = body.get("message") if isinstance(body, dict) else None
    return message if isinstance(message, str) and message else None


def layers_of(me: dict) -> list[list[dict]]:
    """The caller's permissions as the API checks them: their grants, and every restriction a key adds."""
    permissions = me.get("permissions") or {}
    grants = [grant for grant in permissions.get("grants") or [] if isinstance(grant, dict)]
    restrictions = [layer for layer in permissions.get("restrictions") or [] if isinstance(layer, list)]
    return [grants, *restrictions]


def allows(layers: list[list[dict]], action: str, resource: str) -> bool:
    """Whether every layer allows ACTION on RESOURCE, as the API decides. The API checks again."""
    return all(access.allows([grant for grant in layer if "action" in grant and "resource" in grant], action, resource)
               for layer in layers)


def sign_in(args) -> tuple[credentials.Credential, dict]:
    """The person's credential and who it is: their saved login; where oo would act as an agent this computer connected,
    their own login instead; otherwise a sign-in with the Sunport's device flow, saved as oo login saves it, but under a
    name beside such an agent."""
    selected, token_file = getattr(args, "sunport", None), getattr(args, "token_file", None)
    if managed.injected():
        raise CliError("person_required", "oo move-in moves a person's own computer; an agent's runtime can't run it.")
    try:
        credential = credentials.resolve(selected, token_file)
    except CliError as exc:
        if token_file or exc.result["error"]["code"] not in {"login_required", old_names.OUTPUT_CODES["sunport_required"]}:
            raise
        return _device_sign_in(selected)
    me = auth.request(credential.origin, "GET", "/api/v1/auth/me", token=credential.token)
    if (me.get("principal") or {}).get("kind") == "user":
        return credential, me
    person = None if token_file else credentials.profile_for(credential.origin)
    # One named by the address alone can't be asked for beside an agent, nor by the oo that the SSH connection runs.
    # One its Sunport no longer takes is replaced by a new sign-in: nothing else here would say that it ended.
    if person and person != credential.origin and not auth.refused(person):
        credential = credentials.resolve(person)
        me = auth.request(credential.origin, "GET", "/api/v1/auth/me", token=credential.token)
        if (me.get("principal") or {}).get("kind") == "user":
            return credential, me
    if token_file:
        raise CliError("person_required", "oo move-in moves a person's own computer: use your own login, not an agent's key.")
    return _device_sign_in(credential.origin)


def _device_sign_in(selected: str | None) -> tuple[credentials.Credential, dict]:
    asked = None
    if selected or os.environ.get("OPENORANGE_API_URL"):
        asked = credentials.selected_origin(selected)
        target, value, new = auth.device_login(asked, no_browser=False)
    else:
        target, value, new = auth.app_login("https://app.openorange.ai", no_browser=False)
    identity, failure = auth.check(target, value)
    if failure is not None:
        raise auth.network_error(target, failure, "Your sign-in wasn't saved; run oo move-in again.")
    saved = credentials.save(target, value, insecure_storage=False, verified=True, moved_from=asked, beside_agent="me")
    print(auth.signed_in(target, identity, new, saved), file=sys.stderr)
    credential = credentials.resolve(saved["profile"])
    return credential, identity


# ------------------------------------------------------------------------------------------------------------ target


@dataclass
class Target:
    """The agent whose VM everything moves into, and what the person should know about it first."""
    agent: str
    name: str
    owner: str | None = None
    # "yours", "theirs" (someone else's, moved into only with --shared) or "unknown" (with --shared, or a plan).
    ownership: str = "yours"
    new: bool = False
    # The VM machine on it that the person works on, as oo machines list shows it; None when it isn't one of theirs.
    machine: dict | None = None
    # Who else would read what moves: the machine's other people and teams, or other agents on the same VM.
    shared_with: list[str] = field(default_factory=list)
    free_gb: float | None = None
    total_gb: float | None = None
    disk_note: str | None = None
    blocker: CliError | None = None
    # Where a new VM runs and what it costs; a bare VM uses its reviewed service plan.
    placement: dict | None = None
    price: str | None = None
    compute_plan_id: str | None = None
    # The runtime the Sunport says it runs (openclaw, hermes, codex, claude-code…), which its VM confirms before an agent
    # tool's setup moves; None when it doesn't say.
    runtime: str | None = None
    # A service VM (--vm), named by AGENT, where no agent runs.
    vm: bool = False
    # A new agent's instructions: those of the agent tool whose runtime it runs (agent_instructions).
    instructions: str | None = None

    @property
    def key(self) -> str:
        """What oo keeps this move's state and marks under: the agent's ID, or vm:NAME."""
        return f"vm:{self.agent}" if self.vm else self.agent

    @property
    def access(self) -> str:
        """The VM in the Sunport's VM access routes: vms/NAME or agents/ID."""
        return f"{'vms' if self.vm else 'agents'}/{quote(self.agent, safe='')}"


def vm_agents(api: Api) -> list[dict]:
    """The agents on VMs the caller may see, from the agent directory (with their owner's name, whether the caller is
    that owner, and their runtime), or else the agents list (owner unknown). One whose ID isn't an agent ID is never
    used: it would reach SSH's settings."""
    try:
        listed = api("GET", "/api/v1/agent-directory").get("agents") or []
        rows = [(agent, agent.get("name"), agent.get("owner"), agent.get("owner_is_caller")) for agent in listed
                if isinstance(agent, dict) and agent.get("kind") == "vm"]
    except transport.RequestFailure as exc:
        if exc.code != "api_forbidden":
            raise
        listed = api("GET", "/api/v1/agents").get("agents") or []
        rows = [(agent, agent.get("display_name"), None, None) for agent in listed
                if isinstance(agent, dict) and not agent.get("connected") and not agent.get("member_of")]
    return [{"id": agent["id"], "name": plain(name if isinstance(name, str) and name else agent["id"]),
             "owner": plain(owner) if isinstance(owner, str) else None, "owner_is_caller": owner_is_caller,
             "status": agent.get("status"),
             "runtime": agent["runtime"] if agent.get("runtime") in RUNTIME_NAMES else None}
            for agent, name, owner, owner_is_caller in rows
            if isinstance(agent.get("id"), str) and AGENT_ID.fullmatch(agent["id"])]


def ownership(agent: dict) -> str:
    """Whose agent this is, as the Sunport says by its owner's ID (owner_is_caller): "yours", "theirs", or "unknown"
    when it doesn't say, for an owner who is no person there, the agents list, or an older Sunport. Never by a name,
    which two people may share."""
    owner_is_caller = agent.get("owner_is_caller")
    return "yours" if owner_is_caller is True else "theirs" if owner_is_caller is False else "unknown"


def new_agent_id(name: str) -> str:
    agent = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:63].strip("-")
    if not AGENT_ID.fullmatch(agent):
        raise CliError("invalid_arguments", "Give the new agent a name with at least two letters or digits.")
    return agent


def choose_target(api: Api, me: dict, args, prompt: Prompt, origin: str) -> Target:
    """The agent to move into: --agent, --new-agent, the only agent on a VM the caller manages and owns, or the one they
    pick; with none, a new one, named at the terminal. Someone else's agent only with --agent and --shared. One whose
    owner oo can't tell is never picked for them: they pick it at the terminal, or name it with --agent, which --yes
    takes only with --shared."""
    layers = layers_of(me)
    if args.vm:
        return vm_target(api, me, args.vm)
    listed = vm_agents(api)
    if args.new_agent:
        return new_target(args.new_agent, listed, origin, args.runtime)
    managed_agents = [agent for agent in listed if allows(layers, "agents.credentials", f"agents/{agent['id']}")]
    for agent in managed_agents:
        agent["ownership"] = ownership(agent)
    asks = not (args.plan or args.yes) and prompt.available()
    if args.agent:
        chosen = next((agent for agent in managed_agents if agent["id"] == args.agent), None)
        if chosen is None:
            raise CliError("agent_not_found", f"{args.agent} isn't an agent on a VM that you manage: oo agents list shows "
                                              "the agents you may work with, and oo move-in --new-agent NAME makes one.")
        if chosen["ownership"] == "theirs" and not args.shared:
            raise CliError("not_your_agent", f"{chosen['name']} is {chosen['owner']}'s agent, not yours: they, and anyone "
                           "who may chat with it, would read what moves. oo move-in moves into your own agent; run it "
                           "again with --shared if that's what you want.", owner=chosen["owner"])
        if chosen["ownership"] == "unknown" and not args.shared:
            if args.yes:
                raise CliError("owner_unknown", f"oo can't tell whose agent {chosen['name']} is, and --yes asks nothing: "
                               "run it without --yes to be asked, or with --shared if it may be someone else's.")
            if asks:
                answer = prompt.ask(f"oo can't tell whose agent {chosen['name']} ({chosen['id']}) is. Is it your own? "
                                    "[y/N] ")
                if (answer or "").strip().lower() not in {"y", "yes"}:
                    raise CliError("not_confirmed", "Not your own agent, so nothing changed: oo move-in --shared moves "
                                                    "into someone else's, who can read what moves.")
                chosen["ownership"] = "yours"
    else:
        yours = [agent for agent in managed_agents if agent["ownership"] == "yours"]
        unknown = [agent for agent in managed_agents if agent["ownership"] == "unknown"]
        # At a terminal every place is offered: the person's agents (or, when oo can't tell whose they are, those to
        # pick their own from), their service VMs, and a new agent or bare VM.
        agents = (yours or unknown) if asks else []
        try:
            vms = sorted(vm_names(api)) if asks else []
        except transport.RequestFailure:
            vms = []
        if agents or vms:
            heading = ("oo can't tell whose these agents are. Pick your own, or another place:" if agents and not yours
                       else "Where does it move?")
            kind, picked = pick_place(agents, vms, prompt, heading)
            if kind == "vm":
                return vm_target(api, me, picked)
            if kind == "new":
                return new_target(picked, listed, origin, args.runtime)
            chosen = picked
            chosen["ownership"] = "yours"
        elif len(yours) == 1:
            chosen = yours[0]
        elif yours:
            chosen = pick_agent(yours, prompt)
        elif unknown:
            raise CliError("owner_unknown", "oo can't tell which agent you manage is your own, so it picks none: "
                           "choose yours with --agent (with --yes, also --shared): "
                           + ", ".join(agent["id"] for agent in unknown) + ".")
        elif args.plan:
            # A first look, before there is an agent: the plan for a new one, named when oo move-in runs. Nothing is
            # priced or made, and nothing on a VM is read.
            return Target("", NEW_AGENT, new=True, runtime=args.runtime or NEW_AGENT_RUNTIME)
        else:
            name = None if args.yes else prompt.ask(
                "You have no agent on a VM yet. Name a new one to make (its price shows before anything is made), or "
                "press Enter to stop: ")
            if not name or not name.strip():
                others = " Someone else's takes --agent AGENT_ID --shared." if managed_agents else ""
                raise CliError("no_agent", "You have no agent on a VM of your own yet: oo move-in --new-agent NAME makes "
                                           "one, showing its price before anything is made." + others)
            return new_target(name.strip(), listed, origin, args.runtime)
    return existing_target(api, me, layers, chosen)


def service_vms(api: Api) -> dict[str, dict]:
    """The service VMs the caller may use, by name (oo vm list), each with its VM access grants."""
    try:
        listed = api("GET", "/api/v1/vm-access").get("vms") or []
    except transport.RequestFailure as exc:
        if exc.code != "api_forbidden":
            raise
        listed = []
    return {vm["name"]: vm for vm in listed if isinstance(vm, dict) and isinstance(vm.get("name"), str)}


def vm_names(api: Api) -> set[str]:
    """The service VMs the caller may use, by name (oo vm list)."""
    return set(service_vms(api))


def vm_target(api: Api, me: dict, name: str) -> Target:
    """A service VM the caller may use (oo vm list), by its exact name: no agent runs there, and its free disk is read
    as an agent's VM's is. Who else would read what moves is counted as on an agent's VM: the machine's other members,
    and the agents an unexpired VM access grant lets in."""
    vm = service_vms(api).get(name)
    if vm is None:
        raise CliError("vm_not_found", f"{name} isn't a service VM you may use here: oo vm list shows yours, and oo "
                                       f"move-in --new-agent {name} --runtime none makes one.")
    target = Target(name, name, vm=True)
    machine = vm_machine(api, name, "vm")
    if machine:
        target.shared_with += machine_others(api, machine, (me.get("principal") or {}).get("display_name"))
    target.shared_with += granted_agents(vm, (me.get("principal") or {}).get("id"))
    # Stats and SSH use the same server-side admission. A missing service VM access epoch can appear as a stale
    # grant there; the VM listing distinguishes a VM awaiting setup from an existing grant that became stale.
    refused = read_disk(api, target)
    if refused == "vm_access_not_enabled" or (refused == "vm_access_grant_stale" and vm.get("access") == "not_set_up"):
        sunport = api.credential.profile or api.credential.origin
        setup = shlex.join(["oo", "--sunport", sunport, "vm", "access", name, "--setup"])
        target.blocker = CliError("vm_access_not_enabled", f"Sunport access is disabled for service VM {name}. "
                                  f"Run {setup} for the setup instructions.", next=setup)
    return target


def granted_agents(vm: dict, me: str | None) -> list[str]:
    """The agents other than ME that the VM's grants let in now: not revoked, and not expired (one whose end oo can't
    read counts)."""
    now = datetime.datetime.now(datetime.timezone.utc)

    def active(grant: dict) -> bool:
        if grant.get("revoked_at"):
            return False
        try:
            return not grant.get("expires_at") or datetime.datetime.fromisoformat(
                str(grant["expires_at"]).replace("Z", "+00:00")) > now
        except ValueError:
            return True
    return sorted({f"the agent {plain(str(grant['principal_id']))}" for grant in vm.get("grants") or []
                   if isinstance(grant, dict) and grant.get("principal_id") and grant["principal_id"] != me
                   and active(grant)})


def new_vm_state(api: Api, origin: str, target: Target, state: dict) -> dict:
    """The state of a move into a new service VM (--runtime none): refused when a VM of its name is there and this
    move didn't make it; forgotten when the VM it made is gone (not listed well after it was made)."""
    created = (state.get("done") or {}).get("create") or {}
    listed = target.agent in vm_names(api)
    if listed and created.get("status") != "done":
        raise CliError("vm_exists", f"A VM called {target.agent} is already here: oo move-in --vm {target.agent} moves "
                                    "into it if it's yours, or give --new-agent another name.")
    if not listed and created.get("status") == "done" and time.time() - created.get("doneAt", 0) > VM_LISTED_SECONDS:
        forget_state(origin, target.key)
        return {}
    return state


def owner_warning(target: Target) -> str | None:
    """What the plan says when the agent may not be the person's own."""
    if target.ownership == "theirs":
        return (f"{target.name} is {target.owner}'s agent, not yours: they, and anyone who may chat with it, can read "
                "what moves")
    if target.ownership == "unknown":
        return f"oo can't tell whose agent {target.name} is: its owner, and anyone who may chat with it, can read what moves"
    return None


def pick_agent(candidates: list[dict], prompt: Prompt, heading: str = "You manage these agents on VMs:") -> dict:
    lines = [heading]
    for index, agent in enumerate(candidates, 1):
        owner = f", {agent['owner']}'s" if agent.get("owner") else ""
        lines.append(f"  {index:>2}  {agent['id']}  {agent['name']}{owner}")
    if terminal():
        print("\n".join(lines), file=sys.stderr)
    answer = prompt.ask("Which one do you move into? Its number, or Enter to stop: ")
    if answer is None:
        raise CliError("agent_choice_required", "You manage several agents on VMs: choose one with --agent: "
                       + ", ".join(agent["id"] for agent in candidates) + ".")
    if answer.strip().isdigit() and 1 <= int(answer) <= len(candidates):
        return candidates[int(answer) - 1]
    raise CliError("not_confirmed", "No agent chosen; nothing changed.")


def pick_place(agents: list[dict], vms: list[str], prompt: Prompt, heading: str) -> tuple[str, object]:
    """At a terminal, where the move goes: ("agent", one of AGENTS), ("vm", one of the service VMS), or ("new", the
    name of a new agent or bare VM, typed next; what runs it is asked once this computer is read). Enter stops."""
    places = [("agent", agent) for agent in agents] + [("vm", name) for name in vms] + [("new", None)]
    lines = [heading]
    for index, (kind, place) in enumerate(places, 1):
        if kind == "agent":
            owner = f", {place['owner']}'s" if place.get("owner") else ""
            runs = f", runs {RUNTIME_NAMES[place['runtime']]}" if place.get("runtime") else ""
            lines.append(f"  {index:>2}  {place['id']}  {place['name']}{owner}{runs}")
        elif kind == "vm":
            lines.append(f"  {index:>2}  {place}  a service VM, no agent on it")
        else:
            lines.append(f"  {index:>2}  new: an agent of any runtime, or a bare VM (its price shows before it's made)")
    print("\n".join(lines), file=sys.stderr)
    answer = (prompt.ask("Its number, or Enter to stop: ") or "").strip()
    if not (answer.isdigit() and 1 <= int(answer) <= len(places)):
        raise CliError("not_confirmed", "Nothing chosen; nothing changed.")
    kind, place = places[int(answer) - 1]
    if kind != "new":
        return kind, place
    name = (prompt.ask("Name the new one, or press Enter to stop: ") or "").strip()
    if not name:
        raise CliError("not_confirmed", "No name given; nothing changed.")
    return kind, name


def choose_credentials(args, target: Target, prompt: Prompt) -> None:
    """At a terminal, when --credentials doesn't say: whether this computer's secrets stay (Enter) or all move as they
    are, a full move. The pick is kept in args, so a rerun moves the same."""
    stay = "stay here" + ("" if target.vm else "; on a new agent, the keys oo finds are offered to set for you"
                          if target.new else "; the keys oo finds are offered to set for you on the agent")
    print("\n".join(["Your secrets here (.env files, keys, ~/.ssh, ~/.aws, agent tools' sign-ins):", f"   1  {stay}",
                     "   2  move too, as they are (a full move): everyone who can read the VM can use them"]),
          file=sys.stderr)
    answer = (prompt.ask("Its number, Enter for 1: ") or "").strip()
    if answer not in {"", "1", "2"}:
        raise CliError("not_confirmed", f"{answer} isn't one of the numbers; nothing changed.")
    args.credentials = "all" if answer == "2" else "none"
    full_move(args)


def full_move(args) -> None:
    """A full move (--credentials all): every secret and credential moves as it is, big and encrypted files too, as
    nothing is read for them."""
    scanning.MOVE_CREDENTIALS = args.credentials == "all"
    if scanning.MOVE_CREDENTIALS:
        args.include_unscanned = args.include_encrypted = True


def choose_setups(args, target: Target, scan: scanning.Scan, prompt: Prompt) -> None:
    """At a terminal, when --agents doesn't say and no runtime picked brought one: which agent tools' setups found here
    move too, into whatever runs on the VM; Enter brings none. The pick is kept in args, so a rerun brings the same."""
    tools = [tool for tool in agent_tools.TOOLS if any(setup.tool == tool for setup in scan.agents)]
    print("\n".join([f"Agent setups found here, to bring to {target.name} too (settings, instructions, skills, MCP "
                     "servers):"] + [f"  {index:>2}  {agent_tools.TOOLS[tool].name}" for index, tool in
                                     enumerate(tools, 1)]), file=sys.stderr)
    words = (prompt.ask("Numbers (such as 1 2), a for all, Enter for none: ") or "").replace(",", " ").lower().split()
    if not words:
        return
    if words in (["a"], ["all"]):
        chosen = tools
    elif all(word.isdigit() and 1 <= int(word) <= len(tools) for word in words):
        chosen = [tools[int(word) - 1] for word in words]
    else:
        raise CliError("not_confirmed", f"{' '.join(words)} isn't one of the numbers; nothing changed.")
    args.agents = [frozenset(chosen)]
    scan.agents = [setup for setup in scan.agents if setup.tool in chosen]


def new_target(name: str, listed: list[dict], origin: str, runtime: str | None = None) -> Target:
    """A new agent to make; or the one an earlier oo move-in started making, whose create a rerun follows. What an
    earlier move-in did for an agent of that name that was made and is gone since (removed) is forgotten: there is no
    VM left to go on with."""
    agent = new_agent_id(name)
    started = (load_state(origin, agent).get("done") or {}).get("create") or {}
    here = any(row["id"] == agent and row.get("status") not in RETIRED for row in listed)
    if started.get("status") == "done" and not here:
        forget_state(origin, agent)
        started = {}
    if here and (not started or started.get("status") == "done"):
        made = " oo move-in made it already:" if started else ""
        raise CliError("agent_exists", f"An agent called {agent} is already here.{made} oo move-in --agent {agent} moves "
                                       "into it if it's yours, or give --new-agent another name.")
    return Target(agent, name, new=True, runtime=runtime or NEW_AGENT_RUNTIME)


def existing_target(api: Api, me: dict, layers: list[list[dict]], chosen: dict) -> Target:
    target = Target(chosen["id"], chosen["name"], chosen.get("owner"), chosen.get("ownership", "unknown"),
                    runtime=chosen.get("runtime"))
    login = (me.get("principal") or {}).get("display_name")
    target.machine = vm_machine(api, target.agent)
    if target.machine:
        target.shared_with += machine_others(api, target.machine, login)
    if allows(layers, "hosts.manage", "*"):
        target.shared_with += co_agents(api, target.agent)
    read_disk(api, target)
    return target


def vm_machine(api: Api, agent: str, kind: str = "agent") -> dict | None:
    """The agent's VM (or, KIND vm, the service VM by that name) as a machine the caller works on, if it is one; a
    person sees only those (oo machines list)."""
    try:
        listed = api("GET", machines.PATH).get("machines") or []
    except transport.RequestFailure as exc:
        if exc.code in {"api_forbidden", "api_not_found"}:
            return None
        raise
    found = next((machine for machine in listed if isinstance(machine, dict) and machine.get("kind") == "vm"
                  and machine.get("state") == "active" and (machine.get("vm") or {}).get("kind") == kind
                  and machine["vm"].get("target") == agent), None)
    return {**found, "id": plain(found.get("id")), "name": plain(found.get("name"))} if found else None


def machine_others(api: Api, machine: dict, login: str | None) -> list[str]:
    """The people and teams on the machine besides the caller, who work there as the same Linux account. Its maker is
    its first member, an admin: the caller, when they made it. Anyone oo can't tell apart from the caller counts."""
    try:
        members = api("GET", f"{machines.PATH}/{quote(machine['id'], safe='')}/members").get("members") or []
    except transport.RequestFailure:
        return ["its other members (oo couldn't read who they are)"]
    people = sorted((member for member in members if member.get("kind") == "person"),
                    key=lambda member: str(member.get("addedAt") or ""))
    me = next((member for member in people if login and machine.get("createdBy") == login
               and member.get("addedBy") == login and member.get("role") == "admin"), None)
    return ([f"the team {plain(member.get('name') or member.get('id'))}" for member in members
             if member.get("kind") == "team"]
            + [plain(str(member.get("name") or member.get("id"))) for member in people if member is not me])


def co_agents(api: Api, agent: str) -> list[str]:
    """Other agents on the same VM, as an administrator sees them (GET /api/v1/vm-access, hostOwner)."""
    unknown = ["other agents on it, which oo couldn't check now"]
    try:
        rows = api("GET", "/api/v1/vm-access").get("agentVms") or []
    except transport.RequestFailure:
        return unknown
    row = next((row for row in rows if isinstance(row, dict) and row.get("agent") == agent), None)
    if row is None:
        return unknown
    vm = row.get("hostOwner") or agent
    return [f"the agent {plain(other.get('agentName') or other.get('agent'))}" for other in rows if isinstance(other, dict)
            and other.get("agent") != agent and (other.get("hostOwner") or other.get("agent")) == vm]


# What a stats read answers while the Sunport can't reach the VM yet: worth saying, not refusing.
WAITING = {"agent_inventory_stale", "vm_inventory_loading", "vm_inventory_unavailable", "agent_vm_not_ready",
           "vm_stats_unavailable", "vm_terminal_busy"}


def read_disk(api: Api, target: Target) -> str | None:
    """The VM's free disk, from one live sample; the reason when it can't be read now. A VM the Sunport keeps for
    administrators (another agent on it isn't the caller's) is refused here, as it is for every copy."""
    try:
        sample = api("GET", f"/api/v1/vm-access/{target.access}/stats")
    except transport.RequestFailure as exc:
        error = refusal(exc)
        if error == "agent_vm_shared":
            raise CliError("vm_shared", f"{target.name}'s VM also runs an agent you don't manage, so only an "
                                        "administrator may use it. oo move-in moves into a VM of your own.") from None
        if error in {"admin_required", "vm_access_admin_required", "machine_member_required", "permission_denied"}:
            raise CliError("not_your_vm", f"You may not copy into {target.name}'s VM: oo move-in moves into the VM of an "
                                          "agent you own.") from None
        if error == "agent_vm_not_found":
            raise CliError("agent_vm_not_found", f"{target.name} doesn't run on a VM of this Sunport, so there is "
                                                 "nothing to move into.") from None
        target.disk_note = plain(said(exc)) or "its free disk couldn't be read now"
        return error or exc.code
    disk = sample.get("disk") if isinstance(sample, dict) else None
    if isinstance(disk, dict) and isinstance(disk.get("totalGb"), (int, float)) and isinstance(disk.get("usedGb"), (int, float)):
        target.total_gb, target.free_gb = float(disk["totalGb"]), max(0.0, float(disk["totalGb"]) - float(disk["usedGb"]))
        target.disk_note = None
    return None


# ------------------------------------------------------------------------------------------------------------- plan


@dataclass
class Plan:
    origin: str
    sunport_name: str | None
    target: Target
    scan: scanning.Scan
    setup: dict
    machine: dict
    offered: dict[str, dict]
    not_offered: list[dict]
    skip: frozenset[str]
    # Repos moved before whose VM copy changed since, or whose last copy stopped part way (changed_on_vm): each with
    # "changed" or "interrupted" and the free name beside it. They stay.
    vm_changed: dict[str, tuple[str, str]] = field(default_factory=dict)
    # What the VM said of the agent tools there and its agent's runtime (move_in_agents.probe); None before oo asked.
    vm_agents: dict | None = None
    # Whether --agents, or a pick at the terminal, asked for agent tools' setups: they move only then. Without it the
    # plan only names those here.
    bring_agents: bool = False
    # The repo rsync is copying now (copy_all): one a stop leaves part way.
    copying: str | None = None
    # Whether this move found the VM signed in to GitHub (github_sign_in), so the next steps needn't say to sign in.
    github_signed_in: bool = False
    # Whether the repos are the ones the app reaches, offered to pick (--from-github alone): none starts ticked.
    github_pick: bool = False
    # oo as the person types it to act with this move's login (oo_as), for the commands it prints.
    oo: str = "oo"


def merge_setup(current: dict, packages: list[str], runtimes: dict[str, str | None]) -> tuple[dict, dict, list[str], list[str]]:
    """The Sunport's setup with what this computer uses added: missing packages, up to the setup's 100, and a runtime
    it has none of. A runtime it has at another version stays: that is a conflict to report, never a replacement.
    Returns the merged setup, what was added, the conflicts, and the packages there was no room for."""
    have = [name for name in current.get("packages") or [] if isinstance(name, str)]
    room = max(0, 100 - len(have))
    fresh = [name for name in dict.fromkeys(packages) if name not in have]
    present = {runtime.get("name"): runtime.get("version") for runtime in current.get("runtimes") or []
               if isinstance(runtime, dict)}
    added_runtimes, conflicts = [], []
    for name, version in runtimes.items():
        if not version:
            continue
        if name not in present:
            added_runtimes.append({"name": name, "version": version})
        elif present[name] != version:
            conflicts.append(f"{name} {plain(str(present[name]))} stays as the Sunport has it; this computer uses {version}")
    merged = {"packages": have + fresh[:room], "runtimes": [*(current.get("runtimes") or []), *added_runtimes],
              "script": current.get("script") or ""}
    return merged, {"packages": fresh[:room], "runtimes": added_runtimes}, conflicts, fresh[room:]


def wanted_runtimes(scan: scanning.Scan) -> dict[str, str | None]:
    node, python = scan.runtimes.get("node"), scan.runtimes.get("python")
    return {"node": node if isinstance(node, str) and NODE_VERSION.fullmatch(node) else None,
            "python": python if isinstance(python, str) and PYTHON_VERSION.fullmatch(python) else None}


def plan_setup(api: Api, layers: list[list[dict]], scan: scanning.Scan, skip: frozenset[str]) -> dict:
    found = {"unmapped": scan.runtimes.get("unmapped") or []}
    if "setup" in skip:
        return {**found, "status": "skipped", "note": "left out with --skip setup"}
    if not (allows(layers, "settings.write", "*") and allows(layers, "hosts.vm.admin", "*")):
        return {**found, "status": "skipped", "note": "only administrators change the Sunport's machine setup; install "
                                                      "what you need in the VM's terminal, or ask one"}
    try:
        current = api("GET", f"{machines.PATH}/setup").get("setup") or {}
    except transport.RequestFailure as exc:
        if exc.code not in {"api_forbidden", "api_not_found"}:
            raise
        return {**found, "status": "unavailable", "note": "this Sunport has no machine setup yet"
                if exc.code == "api_not_found" else "the machine setup can't be read with this login"}
    _, added, conflicts, overflow = merge_setup(current, scan.runtimes.get("packages") or [], wanted_runtimes(scan))
    return {**found, "status": "add" if added["packages"] or added["runtimes"] else "nothing", **added,
            "conflicts": conflicts, "overflow": overflow}


def plan_machine(layers: list[list[dict]], target: Target, skip: frozenset[str], oo: str) -> dict:
    if "machine" in skip:
        return {"status": "skipped", "note": "left out with --skip machine"}
    if target.vm:
        return {"status": "skipped", "note": f"a service VM; {oo} machines use-vm --vm {target.agent} --account machine "
                                             "makes it one"}
    if target.machine:
        return {"status": "already", "id": target.machine.get("id"), "name": target.machine.get("name")}
    if allows(layers, "hosts.manage", f"agents/{target.agent or '*'}"):
        return {"status": "make"}
    return {"status": "skipped", "note": "only an administrator makes an agent's VM a machine; you don't need one to "
                                         "work there, as its owner"}


def offered_secrets(scan: scanning.Scan) -> tuple[dict[str, dict], list[dict]]:
    """The secrets the .env files that stay behind, and the keys taken out of agent tools' configs, could set: each
    name with one value across all of them. A name with different values in different places is listed, not offered:
    oo won't guess which is meant; nor is a chat channel's bot token (move_in_agents.offer)."""
    values: dict[str, dict[str, list[str]]] = {}
    for repo in [*scan.repos, *scan.stayed]:
        for name, found in repo.env.items():
            for value, files in found.items():
                values.setdefault(name, {}).setdefault(value, []).extend(repo.shown(rel) for rel in files)
    for name, found in scan.agent_secrets.items():
        for value, places in found.items():
            values.setdefault(name, {}).setdefault(value, []).extend(places)
    offered, not_offered = {}, []
    for name, found in sorted(values.items()):
        if len(found) == 1:
            value, files = next(iter(found.items()))
            offered[name] = {"value": value, "from": files}
        else:
            not_offered.append({"name": name, "why": "its value differs between " + ", ".join(
                sorted(file for files in found.values() for file in files))})
    not_offered += [item for item in scan.agent_not_offered if item["name"] not in offered]
    return offered, not_offered


def readable_line(target: Target) -> str:
    if target.vm:
        return f"Anyone who may use the VM {target.name} can read what moves into it."
    who = target.name if target.agent else "The new agent"
    return f"{who}, and anyone who may chat with it, can read what moves into its VM."


def usable_line(target: Target) -> str:
    if target.vm:
        return f"Anyone who may use the VM {target.name} can use what you sign in to there."
    who = target.name if target.agent else "The new agent"
    return (f"{who}, and anyone who may chat with it, can use what you sign in to there, and its claude and codex "
            "runs use these settings.")


def vm_runtimes(runtime: str | None, probed: dict | None) -> set[str]:
    """The runtimes the target's agent runs: the Sunport's word for it, and what its VM showed."""
    runtimes = set((probed or {}).get("runtimes") or [])
    if runtime:
        runtimes.add(runtime)
    return runtimes


def placing(target: Target, probed: dict | None) -> tuple[set[str], frozenset[str], bool]:
    """Where agent tools' files go on the target's VM (move_in_agents.copy_setups): the folders its agent's runtime
    uses (every agent tool's while oo can't tell which runtime: move_in_agents.own_folders), the tools that are native
    there, and whether no agent runs there (a service VM: every tool is native)."""
    if target.vm:
        return set(), agent_tools.native_tools(None, bare=True), True
    runtimes = vm_runtimes(target.runtime, probed)
    natives = agent_tools.native_tools(runtimes) if runtimes <= set(agent_tools.OWN) else frozenset()
    return agent_tools.own_folders(runtimes), natives, False


def choose_runtime(args, target: Target, scan: scanning.Scan, prompt: Prompt) -> None:
    """What runs what --new-agent makes: --runtime's choice; at a terminal, the person's pick of every runtime and a bare
    VM (none), the one that mirrors the agent tool here first (Enter takes it); else that mirror, else OpenClaw. The
    mirror is the runtime of the agent tools brought (--agents), or of those found here; picking one of those found
    brings its setup. A bare VM is a new service VM by the same name, with no agent. The pick is kept in args, so a
    rerun makes the same."""
    found = [tool for tool in agent_tools.RUNTIMES if any(setup.tool == tool for setup in scan.agents)]
    brought = [tool for tool in found if tool in frozenset().union(*args.agents)] if args.agents else []
    mirrors = list(dict.fromkeys(agent_tools.RUNTIMES[tool] for tool in brought or found))
    choice, picked = args.runtime, False
    if choice is None and not (args.plan or args.yes) and prompt.available():
        options = list(dict.fromkeys([*mirrors, *NEW_RUNTIMES, NO_AGENT]))
        here = {agent_tools.RUNTIMES[tool]: agent_tools.TOOLS[tool].name for tool in found}
        lines = [f"What runs {target.name}?"] + [
            f"  {index:>2}  {RUNTIME_NAMES.get(option, 'a bare VM, no agent (make one of it later)')}"
            + (f"  (as {here[option]} here)" if option in here else "") for index, option in enumerate(options, 1)]
        print("\n".join(lines), file=sys.stderr)
        answer = (prompt.ask("Its number, Enter for 1: ") or "").strip()
        if answer and not (answer.isdigit() and 1 <= int(answer) <= len(options)):
            raise CliError("not_confirmed", f"{answer} isn't one of the numbers; nothing changed.")
        choice = args.runtime = options[int(answer) - 1] if answer else options[0]
        picked = True
    choice = choice or (mirrors[0] if brought else NEW_AGENT_RUNTIME)
    if choice == NO_AGENT:
        if target.agent and not VM_NAME.fullmatch(target.agent):
            raise CliError("invalid_arguments", f"{target.agent} can't name a VM: give --new-agent a name from a letter, "
                                                "of letters, digits and single dashes.")
        target.vm, target.runtime = True, None
        return
    target.runtime = choice
    tool = next((tool for tool in found if agent_tools.RUNTIMES[tool] == choice), None)
    if picked and tool and not args.agents:
        # Picked at the terminal as the mirror of a tool found here: its setup comes too, and only its, ticked in the
        # checklist that follows. Without a pick, setups move only with --agents or as asked next (choose_setups).
        args.agents = [frozenset({tool})]
        scan.agents = [setup for setup in scan.agents if setup.tool == tool]


def agent_instructions(target: Target, scan: scanning.Scan) -> str | None:
    """A new agent's instructions: the instructions file (SOUL.md, CLAUDE.md, AGENTS.md, GEMINI.md) brought, of the
    agent tool whose runtime it runs first, else of the first in move_in_agents.RUNTIMES' order, as oo read it here,
    when it fits an agent's instructions."""
    ranks = list(agent_tools.RUNTIMES)
    order = sorted(scan.agents, key=lambda setup: (agent_tools.RUNTIMES.get(setup.tool) != target.runtime,
                                                   ranks.index(setup.tool) if setup.tool in ranks else len(ranks)))
    for setup in order:
        for name in agent_tools.INSTRUCTIONS:
            moving = next((item for item in setup.files if item.rel == name and item.data is not None), None)
            if moving is None:
                continue
            text = moving.data.decode("utf-8", "replace").strip()
            return text if text and len(text) <= INSTRUCTIONS_MAX else None
    return None


def shell_path(path: str) -> str:
    """A path as shown here (~/…), for a command to paste: as it is when the shell takes it so, else quoted whole."""
    return path if re.fullmatch(r"~?[A-Za-z0-9_./@+-]+", path) else shlex.quote(os.path.expanduser(path))


def files_summary(setup) -> str:
    """A tool's files that move, as a person reads them: config.toml (without its keys), AGENTS.md, prompts/ (2 files)."""
    shown: dict[str, int] = {}
    for moving in setup.files:
        if moving.skill:
            continue
        head, _, rest = moving.rel.partition("/")
        if rest and not moving.rel.startswith("workspace/"):
            shown[f"{head}/"] = shown.get(f"{head}/", 0) + 1
        else:
            shown[moving.rel.removeprefix("workspace/")] = 0
    return ", ".join(name + (f" ({counted(count, 'file')})" if count else "")
                     + (" (without its keys)" if name in setup.rewritten else "") for name, count in shown.items())


def agents_section(plan: Plan) -> dict:
    """The Agents part of the plan: by tool, what moves and where, its MCP servers and the keys turned into
    references; what is on the VM; and that sign-ins and history stay here. Names only, never a value."""
    target, probed = plan.target, plan.vm_agents
    own, natives, bare = placing(target, probed)
    versions = (probed or {}).get("versions")
    listed = []
    for setup in plan.scan.agents:
        tool = agent_tools.TOOLS[setup.tool]
        base, laptop = agent_tools.destinations(setup, own, natives, bare)
        skills = [{"name": name, "destination": f"~/{agent_tools.skill_place(setup, name, own, natives, bare)}"}
                  for name in setup.skills]
        if setup.tool in natives and bare:
            stands = "where it reads them on the VM, ready for when it runs there (nothing is installed)"
        elif setup.tool in natives:
            stands = (f"where {target.name}'s {RUNTIME_NAMES.get(target.runtime, target.runtime)} reads them, only "
                      f"where the VM has none; a copy of each in ~/{agent_tools.LAPTOP}/{setup.tool}/")
        elif tool.stands == "runtime":
            stands = ("an agent runtime oo move-in never installs: its files are there for reference, and its SOUL.md, "
                      "memories and workspace files in ~/workspace too, only where the VM has none")
        elif tool.stands == "desktop":
            stands = "a desktop app no VM runs: its files are there for reference"
        elif versions is not None:
            version = versions.get(tool.command)
            stands = (f"on the VM: {version}" if version else f"isn't installed on the VM; oo move-in doesn't install "
                      "it: its setup waits there for when it is")
        else:
            stands = ("on every agent's VM" if tool.stands == "installed" else
                      "isn't installed on agent VMs; oo move-in doesn't install it: its setup waits there for when it is")
        listed.append({"tool": setup.tool, "name": setup.name, "from": setup.folder, "destination": f"~/{base}",
                       "agentsOwn": laptop and tool.stands not in agent_tools.REFERENCE_ONLY, "files": files_summary(setup),
                       "moves": [moving.rel for moving in setup.files if not moving.skill],
                       "rewritten": setup.rewritten, "skills": skills, "mcpServers": setup.servers,
                       **({"claudeJson": f"~/{agent_tools.LAPTOP}/claude/claude.json"
                           if agent_tools.owned(agent_tools.CLAUDE_JSON, own) else "~/.claude.json"}
                          if setup.mcp_json else {}),
                       "references": setup.references, "stands": stands, "native": setup.tool in natives,
                       **({"instructions": f"{plan.oo} agents instructions {target.agent or 'AGENT_ID'} --set "
                                           f"{shell_path(setup.soul)}"} if setup.soul and not target.vm else {})})
    runtimes = sorted(set((probed or {}).get("runtimes") or []) | ({target.runtime} if target.runtime else set()))
    return {"tools": listed, "moving": plan.bring_agents,
            **({} if plan.bring_agents else {"bring": f"--agents {bring_value(plan)}"}),
            "runtime": target.runtime, "runtimesOnVm": (probed or {}).get("runtimes"),
            "agentsOwnFolders": sorted(own), "vmTools": versions,
            "runtimeKnown": bare or bool(runtimes) and set(runtimes) <= set(agent_tools.OWN),
            "signIns": f"sign-ins stay here: {agent_tools.SIGN_INS}", "staysHere": f"stays here: {agent_tools.STAYS}",
            "usable": usable_line(target)}


def bring_value(plan: Plan) -> str:
    """--agents' value that brings every agent tool setup found here."""
    return ",".join(setup.tool for setup in plan.scan.agents)


def manifest(plan: Plan, chosen: dict | None = None) -> dict:
    """The plan as JSON: the same sections the human table shows. Secrets by name only, never their values."""
    target, scan = plan.target, plan.scan
    repos = [{"name": repo.name, "path": str(repo.path / repo.file),
              "destination": str(PurePosixPath("~", repo.destination)),
              "size": repo.size, "files": len(repo.files), "uncommitted": repo.uncommitted,
              **({"file": True} if repo.file else {"folder": True} if repo.place else {}),
              **({"github": repo.github} if repo.github else {}),
              **({"changedOnVm": True} if repo.name in plan.vm_changed else {}),
              **({"interruptedOnVm": True} if plan.vm_changed.get(repo.name, ("",))[0] == "interrupted" else {})}
             for repo in scan.repos]
    secrets = [{"name": name, "from": found["from"], "selected": bool(chosen and name in chosen.get("secrets", []))}
               for name, found in plan.offered.items()]
    return {
        **credentials.sunport_keys(plan.origin), "sunport_name": plan.sunport_name,
        "target": {"agent": target.agent or None, "name": target.name if target.agent else None, "owner": target.owner,
                   "ownership": target.ownership,
                   "ownerWarning": owner_warning(target), "new": target.new,
                   "machine": {"id": target.machine.get("id"), "name": target.machine.get("name")} if target.machine
                   else None, "sharedWith": target.shared_with, "freeDiskGb": target.free_gb,
                   "diskGb": target.total_gb, "diskNote": target.disk_note, "placement": target.placement,
                   "price": target.price, "vm": target.vm, "runtime": target.runtime,
                   **({"blocker": target.blocker.result["error"]} if target.blocker else {}),
                   "instructions": bool(target.instructions)},
        "credentials": "all" if scanning.MOVE_CREDENTIALS else "none",
        "setup": {**plan.setup, "sunportWide": True},
        "machine": plan.machine,
        "repos": repos,
        "dotfiles": [{"path": dotfile.path, "destination": f"~/{dotfile.destination}", "how": dotfile.how,
                      **({"keys": [key for key, _ in dotfile.values]} if dotfile.values else {})}
                     for dotfile in scan.dotfiles],
        "agents": agents_section(plan) if scan.agents and "agents" not in plan.skip else None,
        "secrets": secrets, "secretsNotOffered": plan.not_offered,
        "leftBehind": scan.left_behind, "excluded": scan.excluded, "warnings": scan.warnings,
        "inHistory": scan.in_history, "notes": scan.notes,
        "runtimes": {key: scan.runtimes.get(key) for key in ("node", "python", "go", "rust", "global", "wanted",
                                                              "endOfLife")},
        "totals": {"repos": len(scan.repos), "size": sum(repo.size for repo in scan.repos),
                   "files": sum(len(repo.files) for repo in scan.repos)},
        "skipped": sorted(plan.skip),
        "readable": readable_line(target),
    }


def render(plan: Plan, style: Style) -> str:
    """The plan as a person reads it: a table, section by section."""
    target, scan = plan.target, plan.scan
    lines: list[str] = []
    width = 12

    def row(label: str, text: str = "") -> None:
        lines.append(f"{style.bold(label.ljust(width)) if label else ' ' * width}{text}")

    where = f"{plan.sunport_name} ({plan.origin})" if plan.sunport_name else plan.origin
    source = "GitHub" if from_github(scan) else "this computer"
    lines += [style.bold(f"oo move-in: {source} to {target.name}'s VM on {where}"), ""]
    disk = (f"{target.free_gb:.1f} GB free of {target.total_gb:.0f} GB" if target.free_gb is not None
            else f"free disk unknown: {target.disk_note}" if target.disk_note and not target.blocker else "")
    if target.vm and target.new:
        price = target.price or "its price shows when you run oo move-in without --plan"
        who = f"a new service VM, {target.agent}," if target.agent else "a new service VM (named when you run it)"
        row("Target", f"{who} with no agent: {price}")
    elif target.vm:
        row("Target", f"the service VM {target.name}, where no agent runs" + (f" · {disk}" if disk else ""))
    elif target.new:
        price = target.price or "its price shows when you run oo move-in without --plan"
        who = f"a new agent, {target.name} ({target.agent})," if target.agent else "a new agent (named when you run it)"
        row("Target", f"{who} running {RUNTIME_NAMES.get(target.runtime, target.runtime)}, on a VM of its own: {price}")
    else:
        owner = {"yours": ", yours", "theirs": f", {target.owner}'s"}.get(target.ownership, ", owner unknown")
        row("Target", f"{target.name} ({target.agent}{owner})" + (f" · {disk}" if disk else ""))
    if target.blocker:
        row("Blocked", style.warn(str(target.blocker)))
    row("Credentials", style.warn("all move too, as they are (--credentials all): everyone who can read the VM can use "
                                  "them") if scanning.MOVE_CREDENTIALS else
        style.dim("stay here (--credentials all moves them too)"))
    if owner_warning(target):
        row("", style.warn(owner_warning(target)))
    if target.shared_with:
        row("", style.warn(f"shared with {', '.join(target.shared_with)}: everyone on {target.name}'s VM works as one "
                           "Linux account and can read what moves"))
    machine = plan.machine
    row("Machine", {"make": f"{target.name}'s VM becomes a machine; you're its first admin",
                    "already": f"already the machine {machine.get('name')}"}.get(machine["status"], style.dim(
                        f"not made: {machine.get('note')}")))
    setup = plan.setup
    if setup["status"] == "add":
        added = [*setup.get("packages", []), *(f"{runtime['name']} {runtime['version']}" for runtime in setup["runtimes"])]
        row("Setup", f"+ {', '.join(added)}  " + style.dim("(Sunport-wide: new machines get it too)"))
    elif setup["status"] == "nothing":
        row("Setup", style.dim("the Sunport's machine setup already has what this computer uses"))
    else:
        row("Setup", style.dim(f"not changed: {setup.get('note')}"))
    for conflict in setup.get("conflicts") or []:
        row("", style.warn(conflict))
    if setup.get("overflow"):
        row("", style.warn(f"no room in the setup's 100 packages for: {', '.join(setup['overflow'])}"))
    if setup.get("unmapped"):
        row("", style.dim(f"Homebrew tools with no Debian package oo knows: {', '.join(setup['unmapped'])}"))
    runtimes = scan.runtimes
    reported = [f"{name} {runtimes[name]}" for name in ("node", "python", "go", "rust") if runtimes.get(name)]
    if reported:
        row("Runtimes", ", ".join(reported) + style.dim("  (Go and Rust are only reported)"
                                                        if runtimes.get("go") or runtimes.get("rust") else ""))
    old = [f"{name} {version}" for name, versions in (runtimes.get("endOfLife") or {}).items() for version in versions]
    if old:
        row("" if reported else "Runtimes", style.dim(f"{', '.join(old)} not offered: end of life"))
    for name, wanted in (runtimes.get("wanted") or {}).items():
        for version, repos in wanted.items():
            row("", style.dim(f"{', '.join(repos)} pin {name} {version}"))
    for tool, names in (runtimes.get("global") or {}).items():
        row("", style.dim(f"global {tool} tools to reinstall there yourself: {', '.join(names)}"))
    gits, folders = [repo for repo in scan.repos if not repo.place], [repo for repo in scan.repos if repo.place]
    if "repos" in plan.skip:
        row("Repos", style.dim("left out with --skip repos"))
    elif scan.repos:
        total = sum(repo.size for repo in scan.repos)
        files = sum(len(repo.files) for repo in gits)
        if gits:
            # --to puts the one repo elsewhere.
            row("Repos", f"{len(gits)} the app reaches, none ticked: pick the ones to clone" if plan.github_pick else
                f"{len(gits)} to {PurePosixPath('~', gits[0].to or 'code')}" + (
                    f": {size_text(sum(repo.size for repo in gits))}, {counted(files, 'file')}" if files else ""))
        name_width = max([len(repo.name) for repo in gits] or [0])
        for repo in gits:
            if repo.github:
                row("", f"  {repo.name.ljust(name_width)}  from github.com/{repo.github}, cloned on the VM")
                continue
            changes = f"   {counted(repo.uncommitted, 'uncommitted change')}" if repo.uncommitted else ""
            if repo.name in plan.vm_changed:
                changes += "   " + style.warn(ON_VM[plan.vm_changed[repo.name][0]])
            row("", f"  {repo.name.ljust(name_width)}  {size_text(repo.size):>9}  {counted(len(repo.files), 'file'):>11}"
                f"{changes}")
        # A PATH that is no repo and holds none moves as a plain folder, and a file as itself, to its own place.
        for label, group in (("Folders", [one for one in folders if not one.file]),
                             ("Files", [one for one in folders if one.file])):
            for index, folder in enumerate(group):
                row("" if index else label, f"{folder.name} → {PurePosixPath('~', folder.destination)}  {size_text(folder.size)}"
                    + ("" if folder.file else f", {counted(len(folder.files), 'file')}")
                    + ("   " + style.warn(ON_VM[plan.vm_changed[folder.name][0]]) if folder.name in plan.vm_changed
                       else ""))
        if target.free_gb is not None and total + DISK_MARGIN > target.free_gb * 1e9:
            row("", style.warn(f"that is more than the VM's free disk keeps room for ({target.free_gb:.1f} GB free)"))
    else:
        row("Repos", style.dim("none" if from_github(scan) else "none found in " + ", ".join(scan.searched)))
    for note in scan.notes:
        row("", style.dim(note))
    copies = [dotfile for dotfile in scan.dotfiles if dotfile.how == "copy"]
    references = [dotfile for dotfile in scan.dotfiles if dotfile.how == "reference"]
    git = next((dotfile for dotfile in scan.dotfiles if dotfile.how == "git"), None)
    if "dotfiles" in plan.skip:
        row("Dotfiles", style.dim("left out with --skip dotfiles"))
    elif scan.dotfiles:
        first = True
        if git:
            row("Dotfiles", f"~/.gitconfig: {', '.join(key for key, _ in git.values)} " + style.dim("(git config, kept "
                                                                                                   "where the VM has one)"))
            first = False
        if copies:
            row("Dotfiles" if first else "", ", ".join(dotfile.path for dotfile in copies) + style.dim(
                "  (only where the VM has none)"))
            first = False
        if references:
            row("Dotfiles" if first else "", ", ".join(dotfile.path for dotfile in references) + style.dim(
                "  → ~/.laptop/, for reference, never sourced"))
    else:
        row("Dotfiles", style.dim("not read: --from-github moves only the repos it names"
                                  if from_github(scan) else "none of the usual ones here"))
    if "agents" in plan.skip:
        row("Agents", style.dim("left out with --skip agents"))
    elif scan.agents and not plan.bring_agents:
        row("Agents", ", ".join(setup.name for setup in scan.agents) + style.dim(
            f"  (found here, not moved: --agents {bring_value(plan)} brings them, and --plan with it shows what goes)"))
    elif scan.agents:
        render_agents(plan, row, style)
    if "secrets" in plan.skip:
        row("Secrets", style.dim("left out with --skip secrets"))
    elif plan.offered:
        row("Secrets", ", ".join(plan.offered) + style.dim(f"  (yours on {target.name}, from .env files and agent "
                                                           "configs that stay behind; set only if picked)"))
    for item in plan.not_offered:
        row("" if plan.offered else "Secrets", style.dim(f"{item['name']} not offered: {item['why']}"))
    if scan.left_behind:
        row("Left behind", style.dim("never moves"))
        shown = scan.left_behind[:SHOWN_BEHIND]
        path_width = min(40, max(len(item["path"]) for item in shown))
        for item in shown:
            row("", f"  {item['path'].ljust(path_width)}  {style.dim(item['why'])}")
        if len(scan.left_behind) > len(shown):
            row("", style.dim(f"  and {len(scan.left_behind) - len(shown)} more: oo move-in --plan --json lists them all"))
    if scan.excluded:
        rules: dict[str, list[int]] = {}
        for item in scan.excluded:
            rules.setdefault(item["rule"], []).append(item["size"])
        for index, (rule, sizes) in enumerate(rules.items()):
            row("" if index else "Excluded", f"{rule}: {counted(len(sizes), 'file')}, {size_text(sum(sizes))}")
    for warning in scan.warnings:
        row("Warning", style.warn(warning))
    lines += ["", style.bold(readable_line(target))]
    return "\n".join(lines)


def render_agents(plan: Plan, row, style: Style) -> None:
    """The plan's Agents lines: each tool's files and where they go, its skills, MCP servers and keys turned into
    references, how it stands on the VM; the agent's runtime; and that sign-ins and history stay here."""
    target, section = plan.target, agents_section(plan)
    for index, tool in enumerate(section["tools"]):
        parts = [f"{tool['name']} → {tool['destination']}/" + (f": {tool['files']}" if tool["files"] else "")]
        if tool["skills"]:
            places = {skill["destination"].rsplit("/", 1)[0] for skill in tool["skills"]}
            parts.append(f"skills {', '.join(skill['name'] for skill in tool['skills'])} → {', '.join(sorted(places))} "
                         "where the name is free")
        row("" if index else "Agents", "; ".join(parts))
        if tool["agentsOwn"]:
            row("", style.dim(f"  {target.name}'s own runtime uses ~/{agent_tools.vm_folder(tool['tool'])}, so its "
                              "files go beside it"))
        if tool["mcpServers"]:
            row("", f"  MCP servers {', '.join(tool['mcpServers'])}" + (f" → {tool['claudeJson']}"
                                                                         if "claudeJson" in tool else ""))
        if tool["references"]:
            row("", f"  keys turned into references: {', '.join(tool['references'])}")
        row("", style.dim(f"  {tool['stands']}"))
        if "instructions" in tool and target.new and tool["native"] and target.instructions:
            row("", style.dim("  its instructions file becomes the new agent's instructions"))
        elif "instructions" in tool:
            row("", style.dim(f"  its instructions never go over {target.name}'s own; {tool['instructions']} makes "
                              "them its instructions"))
    names = [RUNTIME_NAMES.get(runtime, runtime) for runtime in section["runtimesOnVm"] or []]
    if target.vm:
        row("", style.dim(f"no agent runs on {target.name}: oo move-in --new-agent NAME --agents all, in a terminal "
                          "there, makes one of it later"))
    elif not section["runtimeKnown"]:
        row("", style.warn(f"oo can't tell which runtime {target.name} runs, so no agent tool's folder there is "
                           "written: their files go to ~/.laptop/agents/"))
    elif names:
        row("", style.dim(f"{target.name} runs {', '.join(names)}, as its VM shows"))
    elif section["runtimesOnVm"] is not None:
        row("", style.dim(f"{target.name} runs {RUNTIME_NAMES.get(target.runtime, target.runtime)}, as the Sunport "
                          "says; its VM shows no other"))
    elif target.new:
        row("", style.dim(f"{'The new agent' if not target.agent else target.name} runs "
                          f"{RUNTIME_NAMES.get(target.runtime, target.runtime)}"))
    else:
        row("", style.dim(f"{target.name} runs {RUNTIME_NAMES.get(target.runtime, target.runtime)}, as the Sunport says; "
                          "oo reads its VM, and the tools there, when it runs without --plan"))
    row("", section["signIns"])
    row("", style.dim(section["staysHere"]))
    row("", style.bold(section["usable"]))


# -------------------------------------------------------------------------------------------------------- confirming


@dataclass
class Item:
    key: str
    label: str
    on: bool
    fixed: bool = False


def checklist_items(plan: Plan, defaults: dict | None, named: list[str]) -> list[Item]:
    """What may run, each line switched on as the plan suggests: everything but secrets; or as a run that stopped
    chose it, which a rerun offers again."""
    target, scan = plan.target, plan.scan
    items: list[Item] = []
    if target.new:
        what = (f"the service VM {target.agent}, with no agent" if target.vm else
                f"the {RUNTIME_NAMES.get(target.runtime, target.runtime)} agent {target.name} ({target.agent})")
        items.append(Item("create", f"make {what}: {target.price or 'price unknown'}", True, fixed=True))
    if plan.setup["status"] == "add":
        added = [*plan.setup.get("packages", []), *(f"{runtime['name']} {runtime['version']}"
                                                     for runtime in plan.setup["runtimes"])]
        items.append(Item("setup", f"add to the Sunport's machine setup, Sunport-wide: {', '.join(added)}",
                          not defaults or defaults.get("setup", True)))
    if plan.machine["status"] == "make":
        items.append(Item("machine", f"make {target.name}'s VM a machine", not defaults or defaults.get("machine", True)))
    for repo in scan.repos:
        # One the agent changed on the VM since the last move, or whose last copy stopped part way, starts unticked,
        # and stays as it is even if ticked.
        changed = repo.name in plan.vm_changed
        source = f"from github.com/{repo.github}" if repo.github else size_text(repo.size)
        items.append(Item(f"repo:{repo.name}", f"{repo.name} → ~/{repo.destination}  {source}"
                          + (f"  ({ON_VM[plan.vm_changed[repo.name][0]]})" if changed else ""),
                          not changed and (repo.name in (defaults or {}).get("repos", []) if plan.github_pick
                                           else not defaults or repo.name in defaults.get("repos", [repo.name]))))
    if scan.dotfiles and "dotfiles" not in plan.skip:
        items.append(Item("dotfiles", "dotfiles: " + ", ".join(dotfile.path for dotfile in scan.dotfiles),
                          not defaults or defaults.get("dotfiles", True)))
    if "agents" not in plan.skip and plan.bring_agents:
        own, natives, bare = placing(target, plan.vm_agents)
        for setup in scan.agents:
            base, _ = agent_tools.destinations(setup, own, natives, bare)
            moving = files_summary(setup) + (f"; skills {', '.join(setup.skills)}" if setup.skills else "") \
                + (f"; MCP servers {', '.join(setup.servers)}" if setup.servers else "")
            items.append(Item(f"agent:{setup.tool}", f"{setup.name} setup → ~/{base}/: {moving.strip('; ')}",
                              not defaults or setup.tool in defaults.get("agents", [setup.tool])))
    if "secrets" not in plan.skip:
        # A full move (--credentials all) ticks every secret found.
        for name in plan.offered:
            items.append(Item(f"secret:{name}", f"secret {name}, for you on {target.name}",
                              name in named or scanning.MOVE_CREDENTIALS
                              or bool(defaults) and name in defaults.get("secrets", [])))
    return items


def choices_of(items: list[Item]) -> dict:
    on = {item.key for item in items if item.on}
    return {"create": "create" in on, "setup": "setup" in on, "machine": "machine" in on,
            "repos": sorted(key[5:] for key in on if key.startswith("repo:")), "dotfiles": "dotfiles" in on,
            "agents": [key[6:] for key in (item.key for item in items) if key.startswith("agent:") and key in on],
            "secrets": sorted(key[7:] for key in on if key.startswith("secret:"))}


def confirm(plan: Plan, items: list[Item], prompt: Prompt, style: Style, resuming: str | None) -> list[Item]:
    """One checklist: numbers switch lines, Enter starts, q stops. Nobody to answer means nothing runs."""
    while True:
        lines = [""] + ([style.dim(resuming)] if resuming else []) + [style.bold("Each ticked line runs:")]
        lines += [f"  {index:>2} [{'x' if item.on else ' '}] {item.label}" for index, item in enumerate(items, 1)]
        lines += [style.bold(readable_line(plan.target))]
        if terminal():
            print("\n".join(lines), file=sys.stderr)
        answer = prompt.ask("Numbers switch lines (such as 2 5), Enter starts, q stops: ")
        if answer is None:
            raise CliError("confirmation_required", "oo move-in asks before it moves anything, and nobody can answer "
                           "here. Run it in a terminal, or with --plan to see the plan and --yes to start it.")
        words = answer.replace(",", " ").split()
        if not words:
            return items
        if words[0].lower() in {"q", "quit", "n", "no"}:
            raise CliError("not_confirmed", "Stopped; nothing changed.")
        for word in words:
            if not word.isdigit() or not 1 <= int(word) <= len(items):
                print(f"  {word} isn't one of the numbers.", file=sys.stderr)
            elif items[int(word) - 1].fixed:
                print(f"  {word} is needed for everything else; q stops instead.", file=sys.stderr)
            else:
                items[int(word) - 1].on = not items[int(word) - 1].on


# ------------------------------------------------------------------------------------------------------------ state


def state_path(origin: str, agent: str) -> Path:
    return credentials.config_root() / "move-in" / (hashlib.sha256(f"{origin}#{agent}".encode()).hexdigest()[:32] + ".json")


def load_state(origin: str, agent: str) -> dict:
    path = state_path(origin, agent)
    if not path.exists():
        return {}
    try:
        data = json.loads(credentials.protected_read(path))
    except (CliError, ValueError):
        return {}
    return data if isinstance(data, dict) and data.get("version") == 1 and data.get("agent") == agent else {}


def forget_state(origin: str, agent: str) -> None:
    state_path(origin, agent).unlink(missing_ok=True)


def save_state(state: dict) -> None:
    """The plan and how far it got, mode 0600 in oo's own folder, after every step: a rerun goes on from there."""
    credentials.config_root().mkdir(parents=True, exist_ok=True, mode=0o700)
    credentials.atomic_write(state_path(state["origin"], state["agent"]), state)


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:32]


def secret_selection_ref(state: dict, names: list[str]) -> str:
    """Bind the rerun to this move, target, login and choice of names, without putting names or values in it."""
    return digest([state["moveId"], state["origin"], state["agent"], state["principal"], names])


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# -------------------------------------------------------------------------------------------------------------- run


def run(args) -> int:
    skip = frozenset().union(*args.skips) if args.skips else frozenset()
    if (args.secrets or args.resume_secrets is not None) and "secrets" in skip:
        option = "--resume-secrets" if args.resume_secrets is not None else "--secret"
        raise CliError("invalid_arguments", f"{option} selects secrets, and --skip secrets leaves them out: choose one.")
    if args.agents and "agents" in skip:
        raise CliError("invalid_arguments", "--agents chooses agent tools, and --skip agents leaves them out: choose one.")
    if args.from_github and (args.paths or args.roots or args.agents):
        raise CliError("invalid_arguments", "--from-github clones repos from GitHub, and PATHs, --root and --agents "
                                            "read this computer: choose one.")
    if args.runtime and (args.agent or args.vm):
        raise CliError("invalid_arguments", "--runtime chooses what runs a new agent; --agent and --vm move into one "
                                            "that is there already.")
    full_move(args)
    prompt, say, style = Prompt(), Say(), Style(sys.stdout)
    link = Link(args, say)
    try:
        return _run(args, skip, prompt, say, style, link)
    finally:
        prompt.close()
        link.close()


def _run(args, skip: frozenset[str], prompt: Prompt, say: Say, style: Style, link: Link) -> int:
    credential, me = sign_in(args)
    api = Api(credential)
    target = choose_target(api, me, args, prompt, credential.origin)
    if target.shared_with and not args.shared:
        raise CliError("shared_vm", f"Others would read what moves: {', '.join(target.shared_with)}. Everyone on "
                       f"{target.name}'s VM works as one Linux account and can read what moves. Run it again with "
                       "--shared if that's what you want.", sharedWith=target.shared_with)
    if target.blocker and not args.plan:
        raise target.blocker
    if args.to and args.to.startswith("/") and not target.blocker:
        args.to = home_place(link, credential, target, args.to)
    if target.new and not args.plan and not args.yes and not prompt.available():
        raise CliError("confirmation_required", "oo move-in asks before it makes an agent, and nobody can answer "
                       "here. Run it in a terminal, or with --plan to see the plan and --yes to start it.")
    asks = not (args.plan or args.yes) and prompt.available()
    if asks and args.credentials is None and not args.from_github and "secrets" not in skip:
        choose_credentials(args, target, prompt)
    if args.from_github:
        scan = github_scan([name for name in args.from_github if name], args.to, skip)
    else:
        say("Reading this computer (nothing here changes)…")
        tools = (None if "agents" in skip else frozenset().union(*args.agents) if args.agents
                 else frozenset(agent_tools.TOOLS))
        scan = scanning.scan(args.paths, args.roots, args.excludes, repos="repos" not in skip,
                             dotfiles="dotfiles" not in skip, agents=tools, unscanned=args.include_unscanned,
                             encrypted=args.include_encrypted, to=args.to, progress=say,
                             many=lambda count: many_repos(count, args, prompt))
    if target.new:
        choose_runtime(args, target, scan, prompt)
    if asks and not args.agents and scan.agents and "agents" not in skip:
        choose_setups(args, target, scan, prompt)
    state = load_state(credential.origin, target.key)
    if target.vm and target.new and target.agent:
        state = new_vm_state(api, credential.origin, target, state)
    unfinished = state if state and not state.get("finishedAt") else None
    saved_choices = (unfinished or {}).get("choices")
    defaults = dict(saved_choices) if isinstance(saved_choices, dict) else None
    principal = (me.get("principal") or {}).get("id")
    named = args.secrets
    if args.resume_secrets is not None:
        named = (defaults or {}).get("secrets")
        if (not isinstance(named, list) or not named or not all(isinstance(name, str) for name in named)
                or not principal or state.get("principal") != principal
                or not state.get("moveId") or state.get("origin") != credential.origin
                or args.resume_secrets != secret_selection_ref(state, named)):
            raise CliError("no_saved_secret_selection", "This command does not match an unfinished move's saved "
                           "secret selection for this login and target. Pick secrets in the checklist or name them "
                           "with --secret NAME.")
    if target.new and not args.plan:
        if not (state.get("done") or {}).get("create"):
            if target.vm:
                plan_new_vm(credential, args, target)
            else:
                price_new_agent(credential, args, target)
        else:
            target.placement, target.price = state["done"]["create"].get("placement"), state["done"]["create"].get("price")
    layers = layers_of(me)
    offered, not_offered = offered_secrets(scan)
    if target.vm:
        # A service VM has no agent to hold a person's secrets: they stay, or move as files with --credentials all.
        offered, not_offered = {}, [{"name": name, "why": f"{target.name} is a service VM, with no agent to hold it"}
                                    for name in offered] + not_offered
    for name in named:
        if name not in offered:
            raise CliError("secret_not_offered", f"{name} isn't a NAME=value line, with one value, of a .env file that "
                           "stays behind, nor a key taken out of an agent tool's config. Set any other with: oo secrets "
                           f"set NAME --agent {target.agent or 'AGENT_ID'} --for-me")
    if target.new and not target.vm and args.agents:
        target.instructions = agent_instructions(target, scan)
    oo = oo_as(credential)
    plan = Plan(credential.origin, plain(me.get("sunport_name")), target, scan, plan_setup(api, layers, scan, skip),
                plan_machine(layers, target, skip, oo), {} if "secrets" in skip else offered, not_offered, skip,
                bring_agents=bool(args.agents), oo=oo)
    if from_github(scan) and not scan.repos and "repos" not in skip:
        offer_github(args, link, credential, plan, say)
    if args.plan:
        print(json.dumps(manifest(plan)) if args.json_output else render(plan, style))
        return 0
    plan.vm_changed = changed_on_vm(link, credential, plan, state, args.continue_interrupted)
    if scan.agents and plan.bring_agents and not target.new:
        # What the VM has of the agent tools, and which runtime its agent runs, before the checklist shows where each
        # tool's files go. A new agent's VM is read once it is made, before anything is copied.
        plan.vm_agents = agent_tools.probe(link.open(credential, target), plain)
    shown = render(plan, Style(sys.stderr) if args.json_output else style)
    if args.json_output:
        if terminal() and not args.yes:
            print(shown, file=sys.stderr)
    else:
        print(shown)
    if defaults and args.paths:
        # Explicit PATHs name this move's work, not the previous move's repository selection.
        defaults.pop("repos", None)
    items = checklist_items(plan, defaults, named)
    if args.yes or args.resume_secrets is not None:
        for item in items:
            if item.key.startswith("secret:"):
                item.on = item.key[7:] in named or (scanning.MOVE_CREDENTIALS and args.resume_secrets is None)
    if not args.yes:
        resuming = f"Going on with the move-in started {unfinished['startedAt']}: done steps are skipped." \
            if unfinished else None
        items = confirm(plan, items, prompt, style, resuming)
    chosen = choices_of(items)
    if not any((chosen["create"], chosen["setup"], chosen["machine"], chosen["repos"], chosen["dotfiles"],
                chosen["agents"], chosen["secrets"])):
        print(json.dumps({"plan": manifest(plan, chosen), "done": {}}) if args.json_output else "Nothing ticked; "
              "nothing changed.")
        return 0
    if not state or state.get("finishedAt"):
        # A new move: what it copied before is still there, and a create it made is still made.
        earlier = (state or {}).get("done") or {}
        state = {"version": 1, "origin": credential.origin, "agent": target.key, "startedAt": now(), "finishedAt": None,
                 "done": {key: earlier[key] for key in ("repos", "create") if key in earlier}}
    state["choices"] = chosen
    if not state.get("moveId") or state.get("principal") != principal:
        state["moveId"] = uuid.uuid4().hex
        state["principal"] = principal
    save_state(state)
    args.resume_secrets = (secret_selection_ref(state, chosen["secrets"])
                           if principal and chosen["secrets"] else None)
    try:
        done = execute(args, credential, api, plan, chosen, state, say, link)
    except BaseException as exc:
        # Any stop, Ctrl-C too, says what was done and what wasn't, and how to go on; the error itself stays.
        try:
            stopped(args, plan, chosen, state["done"], exc)
        except Exception:
            # The stop's own summary never hides the error that stopped the move.
            pass
        raise
    state["finishedAt"] = now()
    save_state(state)
    outcome = finish(args, credential, plan, done, prompt)
    print(json.dumps({"plan": manifest(plan, chosen), "done": done, "next": outcome}) if args.json_output
          else render_done(plan, done, outcome, style))
    return 0


def github_scan(names: list[str], to: str | None, skip: frozenset[str]) -> scanning.Scan:
    """The plan's repos for --from-github: each OWNER/REPO, cloned on the VM into ~/code/REPO (with its owner's name
    when two share one, or at TO for the one, as scanning.place_one puts it), and nothing of this computer. Each run
    fetches what an earlier one cloned: its fingerprint is this run's alone, to the nanosecond, so even a rerun in the
    same second fetches."""
    if "repos" in skip:
        return scanning.Scan(searched=["github.com"])
    run = time.time_ns()
    repos = [scanning.Repo(Path("github.com", *name.split("/")), github=name, fingerprint=f"github {run}")
             for name in dict.fromkeys(names)]
    scanning.name_repos(repos)
    scanning.place_one(repos, to)
    return scanning.Scan(repos=repos, searched=["github.com"])


def offer_github(args, link: Link, credential: credentials.Credential, plan: Plan, say: Say) -> None:
    """--from-github with no names: the repos the app reaches, from oo github status on the VM once it is signed in
    (github_sign_in), offered in the checklist with none ticked; the person ticks what to clone. That is the first 100
    of each installation, which the plan says. With --plan, --yes or a new agent's VM still to make, oo reads nothing
    there, and the plan says to name them instead."""
    target, scan = plan.target, plan.scan
    why = ("--plan reads nothing on the VM" if args.plan else "--yes takes none without names" if args.yes
           else "a new agent's VM isn't made yet" if target.new else None)
    if why:
        scan.notes.append(f"No repos from GitHub: {why}. Name each with --from-github OWNER/REPO, or run --from-github "
                          "alone at a terminal to pick from the ones the app reaches")
        return
    status = github_sign_in(link.open(credential, target), plan, say)
    plan.github_signed_in = plan.github_pick = True
    installations = [item for item in status.get("installations") or [] if isinstance(item, dict)]
    names = [name for item in installations for name in item.get("repositories") or []
             if isinstance(name, str) and GITHUB_REPO.fullmatch(name)]
    scan.repos = github_scan(names, None, plan.skip).repos
    for item in installations:
        shown, total = len(item.get("repositories") or []), item.get("total")
        if isinstance(total, int) and total > shown:
            scan.notes.append(f"The app reaches {total} repos of {plain(str(item.get('account')))} and lists the first "
                              f"{shown}: name any other with --from-github OWNER/REPO")
    if not names:
        scan.notes.append(f"The app reaches no repo yet: install it for the ones to clone at {GITHUB_INSTALL}")


def from_github(scan: scanning.Scan) -> bool:
    """Whether the plan's repos come from GitHub (--from-github), not from this computer."""
    return scan.searched == ["github.com"]


def many_repos(count: int, args, prompt: Prompt) -> None:
    """Before a long read of many repos: how many, and how to narrow it, on stderr; at a terminal, whether to go on.
    --yes and --json go on."""
    notice = f"{count:,} repos found; this may take a while. Pass PATHs or --root to narrow it."
    if args.yes or args.json_output or not prompt.available():
        print(notice, file=sys.stderr, flush=True)
        return
    if (prompt.ask(f"{notice} Go on? [Y/n] ") or "").strip().lower() in {"n", "no", "q", "quit"}:
        raise CliError("not_confirmed", "Stopped before reading the repos; nothing changed. Pass PATHs or --root to "
                                        "narrow it.")


def price_new_agent(credential: credentials.Credential, args, target: Target) -> None:
    """Where a new agent's VM would run and what it costs, from the capacity catalog, as the New agent form reads it."""
    result = _follow(credential, args, jobs.submit(credential, "hosts.capacity-catalog", {}), 300)
    job = result["job"]
    if job.get("status") != "succeeded":
        raise CliError("placement_unknown", "oo couldn't read where a new agent's VM can run "
                       f"({plain(job.get('error_code')) or 'hosts.capacity-catalog failed'}); nothing was made. Make "
                       "one with oo agents create, then run oo move-in --agent AGENT_ID.")
    catalog = job.get("result") if isinstance(job.get("result"), dict) else {}
    placement = new_agent_place(catalog)
    if not all(isinstance(placement.get(key), str) and placement[key] for key in ("provider", "region", "size")):
        raise no_place(catalog, "; nothing was made. Choose one with oo agents capacity and oo agents create, then run "
                                "oo move-in --agent AGENT_ID.")
    # Without a public IP on OpenOrange capacity, as oo agents create and the New agent form ask for it.
    target.placement = {**{key: placement[key] for key in ("provider", "region", "size")},
                        **network_mode(catalog, placement)}
    provider, region, size = capacity_entry(catalog, placement)
    where = plain(f"{size.get('label') or placement['size']} in {region.get('label') or placement['region']}")
    if isinstance(size.get("diskGb"), (int, float)):
        target.total_gb = target.free_gb = float(size["diskGb"])
    if usd := month_usd(size):
        target.price = f"{where}, {vm_monthly(plain(usd), catalog)}"
    elif provider.get("separatelyBilledVm") is False:
        target.price = f"{where}, on OpenOrange capacity: no separate bill for its VM"
    elif size.get("monthlyPrice"):
        # Priced, but not as people see prices: never made as if it had none.
        raise CliError("vm_price_unknown", "OpenOrange has no list price for this VM right now; no VM was made. Try again "
                                            "later, or choose one with oo agents capacity and oo agents create, then run oo "
                                            "move-in --agent AGENT_ID.")
    else:
        target.price = f"{where}; no list price yet"


def plan_new_vm(credential: credentials.Credential, args, target: Target) -> None:
    """Get a service VM quote before the checklist; creation uses that exact plan."""
    inventory = _follow(credential, args, jobs.submit(credential, "hosts.compute", {}), 300)["job"]
    snapshot = inventory.get("result") or {}
    catalog = snapshot.get("catalog") if inventory.get("status") == "succeeded" else None
    if not catalog:
        detail = plain(inventory.get("error_message") or snapshot.get("catalogError") or "catalog unavailable")
        raise CliError("placement_unknown", f"oo couldn't read the service VM catalog ({detail}); no VM was made.")
    providers = [item for item in catalog.get("providers", []) if old_names.read(item, "sunportAccess") is True]
    for provider in providers:
        for region in provider["regions"]:
            for size in region["sizes"]:
                if size.get("available") is True:
                    quote_new_vm(credential, args, target, region, size)
                    return
    if providers:
        raise CliError("compute_capacity_unavailable", "No server has room for a service VM with a public IP right now; no VM "
                       "was made. Try again later, or move into an existing VM with oo move-in --vm NAME.")
    raise CliError("placement_required", "No service VM placement with Sunport access and a public IP is available; "
                   "no VM was made. Check oo vm inventory, or move into an existing VM with oo move-in --vm NAME.")


def quote_new_vm(credential: credentials.Credential, args, target: Target, region: dict, size: dict) -> None:
    params = {"name": target.agent, "purpose": "oo move-in: this computer's work, no agent", "compute": size["compute"]}
    planned = _follow(credential, args, jobs.submit(credential, "hosts.compute-plan", params), 300)["job"]
    if planned.get("status") != "succeeded":
        raise CliError(plain(planned.get("error_code")) or "vm_plan_refused", (plain(
            planned.get("error_message")) or "The Sunport did not finish planning the new VM.") + " No VM was made.")
    result = planned.get("result") or {}
    where = plain(f"{size['label']} in {region['label']}")
    placement = (result.get("specification") or {}).get("compute")
    if not isinstance(placement, dict) or not placement:
        raise CliError("placement_unknown", "The service VM plan did not return its placement; no VM was made.")
    if isinstance(result.get("monthlyListUsd"), str):
        target.price = f"{where}, {vm_monthly(plain(result['monthlyListUsd']), result)}"
    elif result.get("createsPaidCapacity") is False:
        target.price = f"{where}: no separate bill for its VM"
    else:
        # A paid service VM is never made without its price shown first.
        raise CliError("vm_price_unknown", "OpenOrange has no list price for this VM right now; no VM was made. Try again "
                                            "later, or move into an existing VM with oo move-in --vm NAME.")
    target.placement, target.compute_plan_id = placement, planned["id"]
    if isinstance(size.get("diskGb"), (int, float)):
        target.total_gb = target.free_gb = float(size["diskGb"])


def _follow(credential: credentials.Credential, args, submitted: dict, seconds: int) -> dict:
    return jobs.follow(credential, submitted["job"]["id"], seconds, 2.0, token_file=getattr(args, "token_file", None),
                       conversation_bound=submitted.get("conversationBound"))


def execute(args, credential: credentials.Credential, api: Api, plan: Plan, chosen: dict, state: dict, say: Say,
            link: Link) -> dict:
    """Run what was ticked, in order, each step once: after each, the state says so, and a rerun skips it. When
    anything is to be copied, the preflight comes first, after a new agent is made."""
    target, scan, progress = plan.target, plan.scan, state["done"]
    done: dict = {"warnings": []}

    def keep() -> None:
        save_state(state)

    machine_id = target.machine.get("id") if target.machine else None
    making = chosen["machine"] and not machine_id
    repos = [repo for repo in scan.repos if repo.name in chosen["repos"]]
    dotfiles = scan.dotfiles if chosen["dotfiles"] else []
    agents = [setup for setup in scan.agents if setup.tool in chosen.get("agents", [])]

    def listed_again() -> None:
        link.close()
        await_vm(credential, args, api, target, say)

    if chosen["create"]:
        done["created"] = (create_vm if target.vm else create_agent)(credential, args, api, target, state, say)
        # Its VM takes files, or becomes a machine, once the Sunport's lists of its VMs show it.
        await_vm(credential, args, api, target, say, machine_list=making)
    pending = still_to_copy(repos, dotfiles, agents, progress)[:3]
    if any(pending):
        # Before anything changes the VM, a new agent's right after it is made: it answers, and has room for what moves.
        again_once_listed(lambda: preflight(link, credential, target, *pending), listed_again, args, target)
    if any(repo.github for repo in pending[0]):
        github_sign_in(link.open(credential, target), plan, say)
        plan.github_signed_in = True
    if chosen["setup"]:
        done["setup"] = apply_setup(api, scan, progress, keep, say)
    # A machine made now installs the setup; one that already was gets it again when the setup just changed.
    installing = None
    if making:
        machine_id, done["machine"] = again_once_listed(
            lambda: make_machine(api, target, progress, keep, say),
            lambda: await_vm(credential, args, api, target, say, machine_list=True), args, target)
        installing = machine_id
    elif machine_id and chosen["setup"] and (done.get("setup") or {}).get("changed"):
        done["machine"] = reapply_setup(api, machine_id, say)
        installing = machine_id if done["machine"].get("setup") == "applied" else None
    if repos or dotfiles or agents:
        # What one copy finished stays done (progress): the second goes on from there.
        done.update(again_once_listed(lambda: copy_all(link, credential, target, repos, dotfiles, progress, keep, say,
                                                       args.continue_interrupted, agents, plan),
                                      listed_again, args, target))
        done["warnings"] += done.pop("copy_warnings", [])
        done["skippedCount"] = len(done["skipped"])
    for repo in scan.repos:
        if repo.name in plan.vm_changed and repo.name not in chosen["repos"]:
            status, suggested = plan.vm_changed[repo.name]
            done.setdefault("repos", []).append({"name": repo.name, "status": status, "suggested": suggested})
            done["warnings"].append(left_as_it_is(repo, status, suggested))
    if chosen["secrets"]:
        done["secrets"] = set_secrets(api, target, plan.offered, chosen["secrets"], progress, keep, say)
    if installing:
        say("Waiting for the machine setup to install (oo waits up to two minutes)…")
        try:
            done["environment"] = machines.environment(
                lambda method, path, body=None: api(method, path, body), installing)
        except transport.RequestFailure as exc:
            done["environment"] = {"error": refusal(exc) or exc.code}
    return done


def create_agent(credential: credentials.Credential, args, api: Api, target: Target, state: dict, say: Say) -> dict:
    """Make the new agent with the dashboard's checks (agents.create-validate, then agents.create), and wait until it
    is made. A rerun follows the same create job instead of starting another."""
    progress = state["done"]
    created = progress.get("create") or {}
    if created.get("status") != "done":
        if not created.get("job"):
            params = {"agentId": target.agent, "runtime": target.runtime or NEW_AGENT_RUNTIME, "environment": "vm",
                      "displayName": target.name, **(target.placement or {}),
                      **({"instructions": target.instructions} if target.instructions else {})}
            checked = _follow(credential, args, jobs.submit(credential, "agents.create-validate", params), 300)["job"]
            if checked.get("error_code") == "agent_id_retired":
                raise CliError("agent_id_retired", f"An agent called {target.agent} was here once and was removed, and "
                               "a removed agent's ID isn't used again. Give --new-agent another name. Nothing was made.")
            if checked.get("status") != "succeeded":
                raise CliError(plain(checked.get("error_code")) or "agent_create_refused", (plain(
                    checked.get("error_message")) or "The Sunport refused the new agent.") + " Nothing was made.")
            submitted = jobs.submit(credential, "agents.create", params)
            created = {"job": submitted["job"]["id"], "placement": target.placement, "price": target.price}
            progress["create"] = created
            save_state(state)
        say(f"Making {target.name}: a new VM takes about 20 minutes. Ctrl-C stops waiting; oo move-in goes on from here.")
        job = jobs.follow(credential, created["job"], CREATE_SECONDS, 5.0, token_file=getattr(args, "token_file", None))["job"]
        if job.get("status") == "failed":
            progress.pop("create", None)
            save_state(state)
            raise CliError(plain(job.get("error_code")) or "agent_create_failed", (plain(job.get("error_message")) or
                           "Making the agent failed.") + f" oo agents create {target.agent} continues it; then run oo "
                           f"move-in --agent {target.agent}.")
        if job.get("status") != "succeeded":
            raise CliError("agent_create_waiting", f"{target.name} is still being made; run oo move-in again to keep "
                                                   "waiting.")
        created["status"] = "done"
        save_state(state)
    return {"agent": target.agent, "job": created["job"]}


def create_vm(credential: credentials.Credential, args, api: Api, target: Target, state: dict, say: Say) -> dict:
    """Create the bare service VM from the approved plan, or follow its already submitted create job."""
    progress = state["done"]
    created = progress.get("create") or {}
    if created.get("status") != "done":
        if not created.get("job"):
            submitted = jobs.submit(credential, "hosts.compute-create", {"planJobId": target.compute_plan_id})
            created = {"job": submitted["job"]["id"], "placement": target.placement, "price": target.price}
            progress["create"] = created
            save_state(state)
        say(f"Making the VM {target.agent}: a new VM takes about 20 minutes. Ctrl-C stops waiting; oo move-in goes on "
            "from here.")
        job = jobs.follow(credential, created["job"], CREATE_SECONDS, 5.0, token_file=getattr(args, "token_file", None))["job"]
        if job.get("status") == "failed":
            progress.pop("create", None)
            save_state(state)
            raise CliError(plain(job.get("error_code")) or "vm_create_failed", (plain(job.get("error_message")) or
                           "Making the VM failed.") + " Run oo move-in again to try once more.")
        if job.get("status") != "succeeded":
            raise CliError("vm_create_waiting", f"The VM {target.agent} is still being made; run oo move-in again to keep "
                                                "waiting.")
        created.update(status="done", doneAt=time.time())
        save_state(state)
    return {"vm": target.agent, "job": created["job"]}


def await_vm(credential: credentials.Credential, args, api: Api, target: Target, say: Say, *,
             machine_list: bool = False) -> None:
    """Wait until the Sunport's lists of its VMs show TARGET's VM: the one VM access names it by, which the Sunport
    reads again itself while it doesn't (agents.list), and with MACHINE_LIST the one a VM becomes a machine from, which
    oo reads again as oo vm inventory does (hosts.compute). Up to VM_LISTED_SECONDS, pausing longer each time; then it
    stops with the command that goes on from here."""
    deadline = time.monotonic() + VM_LISTED_SECONDS
    pauses = iter(VM_LISTED_PAUSES)
    waited = False
    while not (vm_reachable(credential, api, target)
               and (not machine_list or machine_listed(credential, target, deadline))):
        if not waited:
            say(f"Waiting for {target.name}'s VM to be listed (oo waits up to {VM_LISTED_SECONDS // 60} minutes)…")
            waited = True
        pause = next(pauses, VM_LISTED_PAUSES[-1])
        if time.monotonic() + pause >= deadline:
            raise not_listed(args, target)
        time.sleep(pause)


def vm_reachable(credential: credentials.Credential, api: Api, target: Target) -> bool:
    """Whether VM access names TARGET's VM now: its free disk reads, or says why not other than that it isn't listed.
    Where the VM is absent, or a new VM's owner access is not yet visible, oo asks for another list, as oo agents
    inventory does (agents.list); one already on its way, or a refusal, leaves it to the Sunport."""
    try:
        # A new service VM is listed once its create's inventory says so: until then its stats aren't found.
        return read_disk(api, target) not in WAITING | ({"vm_not_found"} if target.vm else set())
    except CliError as exc:
        code = exc.result["error"]["code"]
        # A new VM's owner permissions come from agents.list, which can still predate its successful create.
        # Wait for the normal stats admission to allow it; never copy on the strength of the create alone.
        if code != "agent_vm_not_found" and not (target.new and code == "not_your_vm"):
            raise
    try:
        jobs.submit(credential, "agents.list", {})
    except transport.RequestFailure:
        pass
    return False


def machine_listed(credential: credentials.Credential, target: Target, deadline: float) -> bool:
    """Whether the Sunport's machine list, read again now as oo vm inventory reads it (hosts.compute), shows TARGET's
    VM. False while another read is on its way, or this one fails or doesn't end before DEADLINE."""
    try:
        submitted = jobs.submit(credential, "hosts.compute", {})
    except transport.RequestFailure as exc:
        if refusal(exc) == "job_in_flight":
            return False
        raise
    job = jobs.poll(credential, submitted["job"]["id"], max(1.0, min(deadline - time.monotonic(), 120.0)), 2.0)["job"]
    inventory = (job.get("result") or {}).get("inventory") if job.get("status") == "succeeded" else None
    return any(isinstance(row, dict) and row.get("kind") == "agent" and row.get("botId") == target.agent
               and row.get("status") not in RETIRED for row in (inventory or {}).get("resources") or [])


def not_listed(args, target: Target) -> CliError:
    return CliError("agent_vm_not_listed", f"{target.name} is made, but its VM isn't in this Sunport's list of VMs "
                    f"after {VM_LISTED_SECONDS // 60} minutes, so nothing more was done with it. Run this in a few "
                    f"minutes; it goes on from where it stopped: {rerun_command(args, target)}",
                    agent=target.agent, rerun=rerun_command(args, target))


def vm_not_listed(error: Exception) -> bool:
    """Whether ERROR is the Sunport saying it doesn't list the agent's VM (yet): an API answer, or what SSH said."""
    if isinstance(error, transport.RequestFailure):
        return refusal(error) == "agent_vm_not_found"
    return isinstance(error, CliError) and (error.result["error"]["code"] == "agent_vm_not_found" or "agent_vm_not_found"
                                            in str(error.result["error"].get("message")))


def again_once_listed(step, listed, args, target: Target):
    """STEP's result; where the Sunport doesn't list the agent's VM yet, once more after LISTED waits until it does.
    Still not listed: the command that goes on from here."""
    try:
        return step()
    except (transport.RequestFailure, CliError) as exc:
        if not vm_not_listed(exc):
            raise
    listed()
    try:
        return step()
    except (transport.RequestFailure, CliError) as exc:
        if not vm_not_listed(exc):
            raise
        raise not_listed(args, target) from None


def rerun_command(args, target: Target, *, made: bool = True, interrupted: bool = False) -> str:
    """The oo move-in that goes on from where this one stopped: the same choices, into the agent by its ID, or into a
    new one by its name while it isn't MADE yet; with --continue-interrupted when a repo's copy stopped part way
    (INTERRUPTED)."""
    # A new service VM goes on as it began, its state saying how far: --vm would refuse it while it isn't listed yet.
    agent = (["--vm", target.agent] if target.vm and not target.new else ["--agent", target.agent] if made and not target.vm
             else ["--new-agent", target.name, *(["--runtime", args.runtime] if getattr(args, "runtime", None) else [])])
    words = ["oo", "move-in", *(["--sunport", args.sunport] if getattr(args, "sunport", None) else []),
             *(["--token-file", args.token_file] if getattr(args, "token_file", None) else []), *agent,
             *(["--credentials", "all"] if getattr(args, "credentials", "none") == "all" else [])]
    for flag, values in (("--root", args.roots), ("--from-github", args.from_github), ("--exclude", args.excludes)):
        for value in values:
            # --from-github alone picks again.
            words += [flag, value] if value else [flag]
    if args.resume_secrets is not None:
        words += ["--resume-secrets", args.resume_secrets]
    if args.skips:
        words += ["--skip", ",".join(sorted(frozenset().union(*args.skips)))]
    if args.agents:
        words += ["--agents", ",".join(tool for tool in agent_tools.TOOLS if tool in frozenset().union(*args.agents))]
    if args.to:
        words += ["--to", f"~/{args.to}"]
    full = getattr(args, "credentials", "none") == "all"
    words += [flag for flag, on in (("--shared", args.shared),
                                    ("--continue-interrupted", args.continue_interrupted or interrupted),
                                    ("--include-unscanned", args.include_unscanned and not full),
                                    ("--include-encrypted", args.include_encrypted and not full),
                                    ("--json", args.json_output),
                                    ("--yes", args.yes)) if on]
    return shlex.join([*words, *(["--"] if any(path.startswith("-") for path in args.paths) else []), *args.paths])


# How a stop names the checklist's steps that aren't a repo, an agent tool or a secret.
STEP_NAMES = {"create": "the agent", "setup": "the machine setup", "machine": "the machine", "dotfiles": "dotfiles"}


def stopped(args, plan: Plan, chosen: dict, progress: dict, error: BaseException) -> None:
    """What a move that stopped did and didn't do of what was ticked (CHOSEN), from its PROGRESS, and the oo move-in
    that goes on from there, which the state resumes: in ERROR's JSON as done, notDone (the checklist's keys) and
    rerun, and for a person at a terminal as two lines before it. ERROR itself goes on as it was."""
    target, scan = plan.target, plan.scan
    repos = [repo for repo in scan.repos if repo.name in chosen["repos"]]
    dotfiles = scan.dotfiles if chosen["dotfiles"] else []
    agents = [setup for setup in scan.agents if setup.tool in chosen.get("agents", [])]
    repos_left, dotfiles_left, agents_left = still_to_copy(repos, dotfiles, agents, progress)[:3]
    made = (progress.get("create") or {}).get("status") == "done"
    steps = [("create", chosen["create"], made), ("setup", chosen["setup"], "setup" in progress),
             ("machine", chosen["machine"], "machine" in progress),
             *((f"repo:{repo.name}", True, repo not in repos_left) for repo in repos),
             ("dotfiles", bool(dotfiles), not dotfiles_left),
             *((f"agent:{setup.tool}", True, not agents_left) for setup in agents),
             *((f"secret:{name}", True, name in progress.get("secrets", [])) for name in chosen.get("secrets", []))]
    done = [key for key, ticked, finished in steps if ticked and finished]
    not_done = [key for key, ticked, finished in steps if ticked and not finished]
    rerun = rerun_command(args, target, made=made or not target.new, interrupted=plan.copying is not None)
    if isinstance(error, CliError):
        error.result["error"].update(done=done, notDone=not_done, rerun=rerun)
    elif isinstance(error, transport.RequestFailure):
        error.details.update(done=done, notDone=not_done, rerun=rerun)
    if terminal() and not args.json_output:
        print(f"oo move-in stopped. Done: {spoken(done, plan)}. Not done: {spoken(not_done, plan)}.\n"
              f"Go on from there: {rerun}", file=sys.stderr, flush=True)


def spoken(keys: list[str], plan: Plan) -> str:
    """The checklist's KEYS as a person reads them (the agent, repos api and web, Codex's setup, secret OPENAI_API_KEY);
    the repo a stop left part way says so."""
    named: dict[str, list[str]] = {}
    for key in keys:
        kind, _, name = key.partition(":")
        if kind == "agent":
            name = agent_tools.TOOLS[name].name
        elif kind == "repo" and name == plan.copying:
            name += " (its copy stopped part way)"
        named.setdefault(kind, []).append(name)
    said = []
    for kind, names in named.items():
        if kind in STEP_NAMES:
            said.append(STEP_NAMES[kind])
        elif kind == "agent":
            said += [f"{name}'s setup" for name in names]
        else:
            said.append(f"{kind}{'s' if len(names) > 1 else ''} " + (
                f"{', '.join(names[:-1])} and {names[-1]}" if len(names) > 1 else names[0]))
    return ", ".join(said) or "nothing"


def apply_setup(api: Api, scan: scanning.Scan, progress: dict, keep, say: Say) -> dict:
    """Add what this computer uses to the Sunport's setup as it is now: read again, merged, written back only if it
    changed. A version already there is never replaced."""
    current = api("GET", f"{machines.PATH}/setup").get("setup") or {}
    merged, added, conflicts, overflow = merge_setup(current, scan.runtimes.get("packages") or [], wanted_runtimes(scan))
    result = {**added, "conflicts": conflicts, "overflow": overflow, "changed": False}
    if added["packages"] or added["runtimes"]:
        say("Adding to the Sunport's machine setup: " + ", ".join(
            [*added["packages"], *(f"{runtime['name']} {runtime['version']}" for runtime in added["runtimes"])]))
        api("PUT", f"{machines.PATH}/setup", merged)
        result["changed"] = True
    progress["setup"] = digest(added)
    keep()
    return result


def make_machine(api: Api, target: Target, progress: dict, keep, say: Say) -> tuple[str | None, dict]:
    """Make the VM a machine (oo machines use-vm --agent); one that already is goes on as it is."""
    say(f"Making {target.name}'s VM a machine…")
    try:
        made = api("POST", f"{machines.PATH}/vms", {"agent": target.agent}).get("machine") or {}
        made = {**made, "id": plain(made.get("id")), "name": plain(made.get("name"))} if made else made
    except transport.RequestFailure as exc:
        if refusal(exc) != "vm_already_machine":
            raise
        made = vm_machine(api, target.agent) or {}
        result = {"status": "already", "id": made.get("id")}
    else:
        result = {"status": "made", "id": made.get("id"), "name": made.get("name")}
    progress["machine"] = made.get("id")
    keep()
    target.machine = made or None
    return made.get("id"), result


def reapply_setup(api: Api, machine_id: str, say: Say) -> dict:
    """A machine that already was one keeps its install until one of its admins applies the setup again."""
    say("Installing the new setup on the machine…")
    try:
        api("POST", f"{machines.PATH}/{quote(machine_id, safe='')}/setup")
    except transport.RequestFailure as exc:
        return {"status": "already", "id": machine_id,
                "setup": "not applied: " + plain(said(exc) or refusal(exc) or exc.code)}
    return {"status": "already", "id": machine_id, "setup": "applied"}


def repo_mark(origin: str, agent: str, repo: scanning.Repo) -> str:
    """What oo move-in writes in a repo's folder on the VM when it makes it: which laptop repo moves there, for whom.
    A single file's names the file, never its folder, which other files share."""
    source = repo.path / repo.file
    return hashlib.sha256(f"{origin}\0{agent}\0{source}".encode("utf-8", "surrogateescape")).hexdigest()[:32]


def suggested_place(repo: scanning.Repo, beside: str) -> str:
    """The free place BESIDE where REPO was left as it is (claim's), as --json's suggested gives it: a repo's folder
    name under ~/code, else the place from the VM's home."""
    return beside if repo.place or repo.to else beside.removeprefix("code/")


def beside_hint(repo: scanning.Repo, suggested: str) -> str:
    """The --to that moves REPO in at SUGGESTED (suggested_place), beside where it was left as it is."""
    return f"--to ~/{suggested}" if repo.place or repo.to else f"--to ~/code/{suggested}"


def left_as_it_is(repo: scanning.Repo, status: str, suggested: str) -> str:
    """What oo says of a repo, folder or file it didn't copy to its place: one the VM had already ("taken"), one the
    agent changed since the last move ("changed"), or one whose last copy stopped part way ("interrupted"); and the
    lines that move it in beside it (beside_hint), or go on into it."""
    path = f"--from-github {repo.github}" if repo.github else shlex.quote(str(repo.path / repo.file))
    beside = f"oo move-in {path} {beside_hint(repo, suggested)}"
    if status == "interrupted":
        return (f"{repo.name}: {INTERRUPTED_ON_VM}. Go on into it, over what the agent changed there: oo move-in {path} "
                f"--to ~/{repo.destination} --continue-interrupted; or move it in beside it: {beside}")
    why = (f"{repo.name}: {CHANGED_ON_VM}" if status == "changed" else f"~/{repo.destination} was on the VM already, "
           f"not made by oo move-in: it stays as it was, and {repo.name} wasn't copied")
    return f"{why}. Move it in beside it: {beside}"


def changed_on_vm(link: Link, credential: credentials.Credential, plan: Plan, state: dict,
                  resume: bool) -> dict[str, tuple[str, str]]:
    """The repos moved before, and changed here since, whose VM copy changed too (a commit, a moved branch or tag, an
    edit or a new file), or whose last copy stopped part way, unless RESUME (--continue-interrupted) goes on with
    those. Each with "changed" or "interrupted" and the free name beside it. The checklist leaves them unticked and
    --yes skips them; the copy looks again before each repo either way."""
    moved = (state.get("done") or {}).get("repos") or {}
    again = [repo for repo in plan.scan.repos
             if repo.name in moved and moved[repo.name] != repo.fingerprint and not repo.github]
    if not again or "repos" in plan.skip or plan.target.new:
        return {}
    remote = link.open(credential, plan.target)
    found = {}
    for repo in again:
        folder = copying.claim(remote, repo.destination, repo_mark(credential.origin, plan.target.key, repo),
                               make=False, resume=resume, kept_apart=bool(repo.place), single=bool(repo.file))
        if folder.status in ON_VM:
            found[repo.name] = (folder.status, suggested_place(repo, folder.beside))
    return found


def still_to_copy(repos: list[scanning.Repo], dotfiles: list[scanning.Dotfile], agents: list,
                  progress: dict) -> tuple[list[scanning.Repo], list[scanning.Dotfile], list, str, str]:
    """What of REPOS, DOTFILES and AGENTS (agent tools' setups) no earlier run copied as they are now, and the keys the
    progress keeps for the dotfiles and agents once they are."""
    moved = progress.get("repos") or {}
    dotfile_key = digest([(dotfile.destination, dotfile.files, dotfile.values) for dotfile in dotfiles])
    agents_key = digest([(setup.tool, [(moving.vm, moving.rel, moving.source, moving.size, moving.mode,
                                        hashlib.sha256(moving.data).hexdigest() if moving.data is not None else None)
                                       for moving in setup.files], setup.mcp_json) for setup in agents])
    return ([repo for repo in repos if moved.get(repo.name) != repo.fingerprint],
            dotfiles if progress.get("dotfiles") != dotfile_key else [],
            agents if agents and progress.get("agents") != agents_key else [], dotfile_key, agents_key)


def preflight(link: Link, credential: credentials.Credential, target: Target, repos: list[scanning.Repo],
              dotfiles: list[scanning.Dotfile], agents: list) -> None:
    """Before anything changes the VM: open the move's SSH connection, which the copy then shares, and read the VM's
    free disk over it once (move_in_copy.free_disk). A VM that doesn't answer, or has less free than what moves
    (REPOS, DOTFILES and AGENTS) and DISK_MARGIN, stops the move here, with nothing changed. A df oo can't read goes
    on."""
    free = copying.free_disk(link.open(credential, target))
    needed = (sum(repo.size for repo in repos) + sum(dotfile.size for dotfile in dotfiles)
              + sum(moving.size for setup in agents for moving in setup.files))
    if free is not None and needed + DISK_MARGIN > free:
        raise CliError("vm_disk_full", f"{target.name}'s VM has {size_text(free)} free, and this move copies "
                       f"{size_text(needed)} and keeps 1 GB free there, so nothing changed. Free "
                       f"{size_text(needed + DISK_MARGIN - free)} on the VM, or move less (untick some, or --skip "
                       "repos); then run oo move-in again.")


def github_sign_in(remote: copying.Remote, plan: Plan, say: Say) -> dict:
    """Before anything changes the VM, that it is signed in to GitHub, which its git uses for github.com: what oo
    github status there says (copying.github_status). Where it isn't, oo github login runs there in this terminal
    (ssh -t): the person approves on github.com, and the token stays on the VM. With nobody here to approve it, one
    line says to sign in there."""
    target, status = plan.target, copying.github_status(remote)
    if status:
        return status
    refused = CliError("github_login_required", f"{target.name}'s VM isn't signed in to GitHub, and nobody here can "
                       "approve that, so nothing changed: run oo github login on the VM first (ssh "
                       f"{target.agent}, after {plan.oo} vm ssh-config {'' if target.vm else '--agent '}{target.agent} >> "
                       "~/.ssh/config), or run this "
                       "in a terminal.")
    if not terminal():
        raise refused
    say(f"{target.name}'s VM isn't signed in to GitHub: oo github login runs there now. Approve it on github.com with "
        "the code it shows; the token stays on the VM.")
    try:
        with portable.open_terminal(binary=True) as handle:
            remote.attached("oo github login", handle)
    except OSError:
        raise refused from None
    status = copying.github_status(remote)
    if not status:
        raise CliError("github_login_required", f"{target.name}'s VM still isn't signed in to GitHub, so nothing "
                                                "changed: run oo move-in again to sign it in.")
    return status


def copy_all(link: Link, credential: credentials.Credential, target: Target, repos: list[scanning.Repo],
             dotfiles: list[scanning.Dotfile], progress: dict, keep, say: Say, resume: bool = False,
             agents: list | None = None, plan: Plan | None = None) -> dict:
    """The repos, dotfiles and agent tools' setups (AGENTS), over one SSH connection: repos with rsync where both sides
    have it, else each as a tar streamed over one SSH session. RESUME (--continue-interrupted) copies into a repo's
    folder whose last copy stopped part way. A file that can't be read here, or written or named on the VM, is skipped
    and the move goes on:
    SKIPPED lists each with why (permission denied), and its repo or dotfiles still count as copied."""
    repo_progress = progress.setdefault("repos", {})
    pending, dotfiles, agents, dotfile_key, agents_key = still_to_copy(repos, dotfiles, agents or [], progress)
    result: dict = {"repos": [{"name": repo.name, "status": "unchanged"} for repo in repos if repo not in pending],
                    "copy_warnings": [], "skipped": []}

    def skip(files: list[tuple[str, str]]) -> None:
        # Why, in the VM's tar's or rsync's words too: plain, as the report shows the VM's other notes.
        result["skipped"] += [{"path": scanning._shown(Path(path), Path.home()), "reason": plain(reason)}
                              for path, reason in files]

    if not pending and not dotfiles and not agents:
        return result
    remote = link.open(credential, target)
    # A repo from GitHub is cloned on the VM, or fetched where a move cloned it before; one the app can't reach stays.
    for repo in [repo for repo in pending if repo.github]:
        say(f"Cloning or fetching github.com/{repo.github} → ~/{repo.destination}…")
        folder = copying.clone_repo(remote, repo.destination, repo_mark(credential.origin, target.key, repo),
                                    f"{github.GITHUB}/{repo.github}")
        entry = {"name": repo.name, "status": folder.status, "github": repo.github}
        if folder.status == "taken":
            entry["suggested"] = suggested_place(repo, folder.beside)
            result["copy_warnings"].append(left_as_it_is(repo, "taken", entry["suggested"]))
        elif folder.status == "failed":
            said = plain(folder.note) or ""
            entry["status"] = "unreachable" if GITHUB_UNREACHABLE.search(said) else "not copied"
            result["copy_warnings"].append(
                f"github.com/{repo.github} stays: OpenOrange's GitHub app can't reach it ({said}). Install the app "
                f"for it at {GITHUB_INSTALL}, then run oo move-in again" if entry["status"] == "unreachable" else
                f"github.com/{repo.github}: git couldn't clone or fetch it ({said}); run oo move-in again")
        else:
            repo_progress[repo.name] = repo.fingerprint
            keep()
        result["repos"].append(entry)
    pending = [repo for repo in pending if not repo.github]
    # Only repos go by rsync; a move of agent tools' setups alone needs none.
    rsync = copying.local_rsync() if pending or dotfiles else None
    on_vm = rsync is not None and copying.remote_rsync(remote)
    if pending or dotfiles:
        result["method"] = "rsync" if on_vm else "tar"
    if not on_vm and pending:
        result["copy_warnings"].append("rsync " + ("isn't usable on this computer" if rsync is None else
                                                   "isn't on the VM") + ", so each repo went whole as a tar over SSH")

    def left_alone(repo: scanning.Repo, folder: copying.Folder) -> bool:
        """Whether the claim left REPO's folder on the VM as it is (FOLDER says why), as the result then says."""
        if folder.status in {"taken", *ON_VM}:
            suggested = suggested_place(repo, folder.beside)
            result["repos"].append({"name": repo.name, "status": folder.status, "suggested": suggested})
            result["copy_warnings"].append(left_as_it_is(repo, folder.status, suggested))
            return True
        if folder.status == "unpacked":
            result["repos"].append({"name": repo.name, "status": "not copied"})
            result["copy_warnings"].append(f"{repo.name}: oo couldn't pack its refs on the VM ({plain(folder.note)}), "
                                           "so it was left as it is; run oo move-in again")
            return True
        return False

    for repo in pending:
        destination, mark = repo.destination, repo_mark(credential.origin, target.key, repo)
        options = {"kept_apart": bool(repo.place), "single": bool(repo.file)}
        # A repo goes only into a folder oo move-in made, and only while the VM copy is as oo left it: a folder the VM
        # had already is its own, one the agent changed since keeps what it did, and one whose last copy stopped part
        # way can't tell the two apart. They stay as they are. claim() is the last command on the VM before the copy.
        # A plain folder's the same, its mark kept apart from it, and a single file's. On the tar path the claim, the
        # tar and the record are one SSH session (stream_repo's claimed), unless a file rewritten here goes between.
        staged = not on_vm and not repo.file and not repo.place
        together = staged or not (on_vm and not repo.file) and not repo.rewrites
        claimed = (copying.Claimed(copying.claim_command(destination, mark, resume=resume, **options),
                                   copying.record_command(destination, mark, **options), destination)
                   if together else None)
        if staged:
            claimed = copying.staged_claim(destination, mark, resume=resume)
        if not together and left_alone(repo, copying.claim(remote, destination, mark, resume=resume, **options)):
            continue
        say(f"Copying {repo.name}: {size_text(repo.size)}, {counted(len(repo.files), 'file')} → ~/{destination}")
        # From here until the copy is recorded, a stop leaves it part way (claim's "interrupted").
        if plan:
            plan.copying = repo.name
        if on_vm and not repo.file:
            missed, unfinished = copying.rsync_repo(remote, rsync, repo.path, repo.files, destination, progress=say.on)
            result["copy_warnings"] += unfinished
            status = "partly copied" if unfinished else "copied"
        else:
            # A single file goes by tar into its folder there, which holds only that file, so nothing else changes.
            # Its folder and name are the VM's, read as POSIX, whatever this computer's paths are.
            there = PurePosixPath(destination)
            into = str(there.parent) if repo.file else destination
            missed = copying.stream_repo(remote, repo.path, repo.files, into, progress=say.on,
                                         as_name=there.name if repo.file else "", claimed=claimed,
                                         rewrites=repo.rewrites if staged else None)
            status = "copied"
            if claimed and left_alone(repo, claimed.folder):
                if plan:
                    plan.copying = None
                continue
            if claimed and claimed.conflicted:
                status = "partly copied"
        skip(missed)
        if claimed and claimed.recovery:
            result["copy_warnings"].append(f"{repo.name}: the previous live folder is retained at ~/{claimed.recovery}; "
                                           "writers already using it may still write there")
        if not staged:
            copying.write_new(remote, destination, repo.rewrites)
        # What this copy left there, partly copied too, which the next move compares the VM copy with; the same
        # command makes the VM's user its owner, so git works there. The tar's session recorded it already, unless
        # the tar named files it couldn't write, or went again.
        if not (claimed and (claimed.recorded or claimed.conflicted)):
            copying.record(remote, destination, mark, **options)
        if plan:
            plan.copying = None
        result["repos"].append({"name": repo.name, "status": status, "size": repo.size, "files": len(repo.files)})
        # A repo rsync couldn't finish isn't done: the next run copies it again.
        if status != "partly copied":
            repo_progress[repo.name] = repo.fingerprint
            keep()
    if dotfiles:
        say("Copying dotfiles, only where the VM has none…")
        moving = [(dotfile.destination, dotfile.files) for dotfile in dotfiles if dotfile.how in {"copy", "reference"}]
        copied, kept, missed = copying.copy_dotfiles(remote, moving)
        skip(missed)
        values = [value for dotfile in dotfiles if dotfile.how == "git" for value in dotfile.values]
        git_set, git_kept = copying.apply_git_config(remote, values)
        result["dotfiles"] = {"copied": copied, "kept": kept, "gitSet": git_set, "gitKept": git_kept}
        progress["dotfiles"] = dotfile_key
        keep()
    if agents:
        say("Copying agent tools' setups, file by file, only where the VM has nothing…")
        # The VM, read again where the plan didn't (a new agent's), says which runtime's folders are its agent's own.
        probed = (plan.vm_agents if plan else None) or agent_tools.probe(remote, plain)
        if plan:
            plan.vm_agents = probed
        own, natives, bare = placing(target, probed)
        result["agents"], missed = agent_tools.copy_setups(remote, agents, own, natives, bare)
        skip(missed)
        progress["agents"] = agents_key
        keep()
    return result


def set_secrets(api: Api, target: Target, offered: dict[str, dict], names: list[str], progress: dict, keep,
                say: Say) -> list[str]:
    """Each chosen secret, for the person on the agent (scope person): it reaches the agent's commands in their own
    conversations with it, not their SSH shell. Values go only in the request body, never on the screen."""
    already = progress.setdefault("secrets", [])
    for name in names:
        if name in already:
            continue
        say(f"Setting {name} for you on {target.name}…")
        value = offered[name]["value"]
        api("PUT", f"/api/v1/agents/{quote(target.agent, safe='')}/secrets/{quote(name, safe='')}",
            {"kind": "key", "value": value, "scope": "person"}, sensitive=value)
        already.append(name)
        keep()
    return names


# ----------------------------------------------------------------------------------------------------------- finish


def ssh_block(args, credential: credentials.Credential, agent: str, vm: bool = False) -> str:
    return relay.host_block(args, credential, agent, ["vm", "ssh-proxy", *([] if vm else ["--agent"]), agent],
                            sunport=credential.profile or credential.origin)


def append_ssh_config(block: str, host: str) -> str:
    """Add the Host block to ~/.ssh/config, once: "added". Where a block already names HOST: "there" when ssh runs this
    block's command for it, or "other". ssh takes each setting from the first block that has it."""
    folder = Path.home() / ".ssh"
    config = folder / "config"
    try:
        text = config.read_text(encoding="utf-8") if config.exists() else ""
    except (OSError, UnicodeError):
        raise CliError("ssh_config_unreadable", f"oo couldn't read {config}; nothing was added.") from None
    named = [part for part in re.split(r"^(?=\s*(?:Host|Match)\s)", text, flags=re.M | re.I)
             if re.match(rf"\s*Host\s+(?:.*\s)?{re.escape(host)}(?:\s|$)", part, re.I)]
    if named:
        ways = re.findall(r"^\s*(Proxy(?:Command|Jump)\b.*?)\s*$", "\n".join(named), re.M | re.I)
        return "there" if ways[:1] == re.findall("ProxyCommand .*", block) else "other"
    folder.mkdir(mode=0o700, exist_ok=True)
    with os.fdopen(os.open(config, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600), "a", encoding="utf-8") as out:
        out.write(("\n" if text and not text.endswith("\n") else "") + ("\n" if text else "")
                  + f"# Added by oo move-in: the agent {host}'s VM, through the Sunport\n{block}\n")
    return "added"


def oo_as(credential: credentials.Credential) -> str:
    """oo as the person types it to act with CREDENTIAL: beside a connected agent plain oo acts as the agent, so a login
    with a name of its own is asked for by it."""
    return "oo" if credential.profile in (None, credential.origin) else f"oo --sunport {shlex.quote(credential.profile)}"


def finish(args, credential: credentials.Credential, plan: Plan, done: dict, prompt: Prompt) -> list[str]:
    """What to do next, and the offer to add the VM to ~/.ssh/config, asked first."""
    target = plan.target
    agent = target.agent
    system = {"Darwin": "macos", "Windows": "windows"}.get(platform.system(), "linux")
    oo, steps = plan.oo, []
    if target.machine and target.machine.get("name"):
        steps.append(f"{oo} machines ssh {shlex.quote(target.machine['name'])}: a terminal on {target.name}'s VM")
    answer = None if args.yes else prompt.ask(
        f"Add {agent} to ~/.ssh/config, so ssh, VS Code and rsync reach {target.name}'s VM? [y/N] ")
    if answer is not None and answer.strip().lower() in {"y", "yes"}:
        done["sshConfig"] = append_ssh_config(ssh_block(args, credential, agent, target.vm), agent)
    add = f"{oo} vm ssh-config {'' if target.vm else '--agent '}{agent} >> ~/.ssh/config: then ssh {agent} reaches it"
    if done.get("sshConfig") == "other":
        steps.append(f"~/.ssh/config has another Host {agent} block, which ssh would use: take it out, then {add}")
    elif done.get("sshConfig"):
        steps.append(f"ssh {agent}: a terminal there, as " + ("root" if target.vm else f"{target.name}'s user"))
    else:
        steps.append(f"{add} (take any older Host {agent} block out of that file first)")
    steps += [f"code --remote ssh-remote+{agent} ~/code: VS Code on the repos there",
              *([] if plan.github_signed_in else
                ["oo github login, in a terminal on the VM: pushes from there go through your GitHub"]),
              *([f"claude auth login / codex login --device-auth, in a terminal on the VM: your own sign-ins there, "
                 f"which {target.name}, and anyone who may chat with it, can use"]
                if done.get("agents") and not scanning.MOVE_CREDENTIALS else [])]
    if target.vm:
        sunport = shlex.quote(credential.origin)
        steps.append(f"an agent of it later: in a terminal there ({oo} vm shell {agent}), curl -fsSL {sunport}/oo | sh -s "
                     "-- move-in --new-agent NAME --agents all" + (" --credentials all" if scanning.MOVE_CREDENTIALS
                                                                    else ""))
        return steps
    if done.get("agents") and target.runtime in {agent_tools.RUNTIMES.get(tool) for tool in done["agents"]}:
        steps.append(f"{oo} agents channels add {agent} …: connect its chat apps, once the same bot stops running here, "
                     "or both read the same messages")
    steps.append(f"{oo} machines add laptop --agent {agent} --os {system}: lets {target.name} run commands on this "
                 "computer too (not run for you)")
    return steps


def render_done(plan: Plan, done: dict, steps: list[str], style: Style) -> str:
    target = plan.target
    lines = ["", style.good(style.bold(f"You're in. {target.name}'s VM has your work."))]
    places = {repo.name: repo for repo in plan.scan.repos}
    for repo in done.get("repos") or []:
        found = places.get(repo["name"]) or scanning.Repo(Path(), name=repo["name"])
        at, beside = f"~/{found.destination}", f"; {beside_hint(found, repo.get('suggested', ''))} moves it beside it"
        if repo["status"] == "unchanged":
            lines.append(f"  {at}  " + style.dim("unchanged since the last move"))
        elif repo["status"] == "taken":
            lines.append(f"  {at}  " + style.warn(f"already on the VM and not oo move-in's: left as it was{beside}"))
        elif repo["status"] == "changed":
            lines.append(f"  {at}  " + style.warn(f"{CHANGED_ON_VM}{beside}"))
        elif repo["status"] == "interrupted":
            lines.append(f"  {at}  " + style.warn(f"{INTERRUPTED_ON_VM}{beside}"))
        elif repo["status"] == "not copied":
            lines.append(f"  {at}  " + style.warn("left as it is this time: run oo move-in again"))
        elif repo["status"] in ("cloned", "fetched"):
            lines.append(f"  {at}  {repo['status']} from github.com/{repo['github']}")
        elif repo["status"] == "unreachable":
            lines.append(f"  {at}  " + style.warn(f"not cloned: OpenOrange's GitHub app can't reach "
                                                  f"github.com/{repo['github']}"))
        else:
            lines.append(f"  {at}  {size_text(repo['size'])}, {counted(repo['files'], 'file')}")
    dotfiles = done.get("dotfiles")
    if dotfiles:
        if dotfiles["copied"] or dotfiles["gitSet"]:
            lines.append("  dotfiles: " + ", ".join([*(f"~/{path}" for path in dotfiles["copied"]),
                                                     *(f"git {key}" for key in dotfiles["gitSet"])]))
        if dotfiles["kept"] or dotfiles["gitKept"]:
            lines.append("  " + style.dim("kept as the VM had them: " + ", ".join(
                [*(f"~/{path}" for path in dotfiles["kept"]), *(f"git {key}" for key in dotfiles["gitKept"])])))
    setup = done.get("setup")
    if setup and setup.get("changed"):
        lines.append("  Sunport machine setup: + " + ", ".join(
            [*setup["packages"], *(f"{runtime['name']} {runtime['version']}" for runtime in setup["runtimes"])]))
    machine = done.get("machine")
    if machine:
        made = "made now, you're its first admin" if machine.get("status") == "made" else machine.get("setup")
        lines.append(f"  machine: {machine.get('name') or machine.get('id')}" + (f" ({made})" if made else ""))
    environment = done.get("environment") or {}
    install = (environment.get("setup") or {}).get("status")
    if install == "running":
        lines.append("  " + style.dim(f"the machine setup is still installing: {plan.oo} machines get "
                                      f"{(target.machine or {}).get('id', 'MACHINE_ID')} shows its steps"))
    elif install == "failed":
        lines.append("  " + style.warn(f"the machine setup failed a step: {plan.oo} machines get "
                                       f"{(target.machine or {}).get('id', 'MACHINE_ID')} says which"))
    for tool, outcome in (done.get("agents") or {}).items():
        name = agent_tools.TOOLS[tool].name
        if outcome["copied"]:
            folders = sorted({path.rsplit("/", 1)[0] + "/" for path in outcome["copied"]})
            lines.append(f"  {name}: {counted(len(outcome['copied']), 'file')} → " + ", ".join(folders[:4])
                         + (" …" if len(folders) > 4 else ""))
        if outcome["kept"]:
            lines.append("  " + style.dim(f"{name}: kept as the VM had them: {', '.join(outcome['kept'][:6])}"
                                          + (f" and {len(outcome['kept']) - 6} more" if len(outcome["kept"]) > 6
                                             else "")))
        mcp = outcome.get("mcp") or {}
        if mcp.get("added"):
            lines.append(f"  {name}: MCP servers added to ~/.claude.json: {', '.join(mcp['added'])}")
        if mcp.get("kept"):
            lines.append("  " + style.dim(f"{name}: MCP servers the VM's ~/.claude.json had already: "
                                          f"{', '.join(mcp['kept'])}"))
        if mcp.get("note"):
            lines.append("  " + style.warn(f"{name}: {mcp['note']}"))
    if done.get("secrets"):
        lines.append(f"  secrets for you on {target.name}: {', '.join(done['secrets'])}")
        lines.append("  " + style.dim(f"they reach {target.name}'s commands in your own conversations with it, not your "
                                      "SSH shell"))
    for warning in done.get("warnings") or []:
        lines.append("  " + style.warn(warning))
    skipped = done.get("skipped") or []
    lines += ["  " + style.warn(f"{item['path']}: skipped, {item['reason']}") for item in skipped]
    if skipped:
        lines.append("  " + style.warn(f"skipped {counted(len(skipped), 'file')}, left on this computer"))
    if plan.scan.left_behind:
        lines.append("  " + style.dim(f"left behind on this computer: {len(plan.scan.left_behind)} credential places "
                                      "and files (oo move-in --plan lists them)"))
    lines += ["", style.bold("Next:")] + [f"  {step}" for step in steps]
    return "\n".join(lines)
