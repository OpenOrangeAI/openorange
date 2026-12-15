"""What oo move-in brings of a person's agent tools, and what of them never moves. Reading it changes nothing.

Seven tools, each by an allowlist of its own folder (skill.TOOLS's, or where its variable moves it): Codex, Claude Code,
Gemini CLI, opencode, Hermes, OpenClaw and Cursor's MCP servers. Their sign-ins never move: each tool's credential files
join the home folder's credential places and are listed as left behind. Everything else that would move goes through
move_in_scan's credential rules and token checks too, and a link out of the tool's folder stays; it moves as the bytes
that were checked. A JSON, JSONC or TOML config moves as a copy written here from what was parsed, each key turned into a
reference in the tool's own syntax (${NAME}, {env:NAME}, Codex's env_vars and env_http_headers), and that copy is read
again: one that still looks secret stays, and so does an MCP server with a secret in its command, arguments or URL, or
at an address only this computer reaches (localhost, the home network); a setting holding such an address (a provider's
base URL) is left out with that provider's keys. The original is never touched. The keys are offered as the person's
own secrets; a chat channel's bot token never is. A YAML config never moves (oo can't read it for keys), and OpenClaw's
JSON5 one always stays. Any
other file (instructions, prompts, a skill's scripts and data) stays when it writes a key out by its name (NAME=value,
NAME: value, --token VALUE, or any other way later on the name's line) or, as JSON or TOML, holds one read as settings.
History, transcripts, sessions, logs and caches stay.

On the VM a file goes only where nothing is (move_in_copy.copy_new), and never into a folder the agent's own runtime
uses: those files go to ~/.laptop/agents/TOOL/, and a skill to ~/workspace/skills where its name is free. Hermes and
OpenClaw are agent runtimes oo never installs: their files go to ~/.laptop/agents/ for reference, never SOUL.md over
the agent's own.
"""

from __future__ import annotations

import base64
import copy
from dataclasses import dataclass, field
import datetime
import ipaddress
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import socket
import stat
import tomllib
from urllib.parse import urlsplit

from . import move_in_copy as copying
from . import move_in_scan as scanning
from . import skill


@dataclass(frozen=True)
class Tool:
    """One agent tool: what of its folder moves (files, and folders ending in /), where its skills are (in its folder,
    or from the home folder with ~/), its sign-ins (in its folder, a * for any one folder's name, or from the home
    folder with ~/), its program on a VM, and how it stands there: "installed" on every agent's VM, "not installed",
    "runtime" (an agent runtime oo never installs) or "desktop" (an app no VM runs), whose files go to
    ~/.laptop/agents/ only (REFERENCE_ONLY)."""
    name: str
    moves: tuple[str, ...]
    skills: str | None = None
    credentials: tuple[tuple[str, str], ...] = ()
    command: str | None = None
    stands: str = "installed"


# How a tool stands whose files go to ~/.laptop/agents/TOOL only, for reference, where nothing on the VM reads them.
REFERENCE_ONLY = {"runtime", "desktop"}

TOOLS = {
    "codex": Tool("Codex", ("config.toml", "AGENTS.md", "prompts/", "rules/"), "~/.agents/skills",
                  (("auth.json", "Codex sign-in"), (".credentials.json", "Codex sign-in")), "codex"),
    "claude": Tool("Claude Code", ("settings.json", "CLAUDE.md", "commands/", "agents/", "output-styles/"), "skills",
                   ((".credentials.json", "Claude Code sign-in"),), "claude"),
    "gemini": Tool("Gemini CLI", ("settings.json", "GEMINI.md", "commands/"), None,
                   (("oauth_creds.json", "Gemini CLI sign-in"), ("google_accounts.json", "Gemini CLI sign-in"),
                    (".env", "Gemini CLI keys"), ("mcp-oauth-tokens.json", "Gemini CLI's MCP sign-ins")),
                   "gemini", "not installed"),
    "opencode": Tool("opencode", ("opencode.json", "opencode.jsonc", "AGENTS.md", "agent/", "command/"), None,
                     (("~/.local/share/opencode/auth.json", "opencode sign-ins"),), "opencode", "not installed"),
    "hermes": Tool("Hermes", ("SOUL.md", "config.yaml", "memories/"), "skills",
                   ((".env", "Hermes keys"), ("auth.json", "Hermes sign-ins"), ("whatsapp", "Hermes' WhatsApp session")),
                   None, "runtime"),
    "openclaw": Tool("OpenClaw", ("workspace/SOUL.md", "workspace/AGENTS.md", "workspace/IDENTITY.md",
                                  "workspace/TOOLS.md", "workspace/USER.md", "workspace/MEMORY.md",
                                  "workspace/memory/"), "workspace/skills",
                     (("openclaw.json", "OpenClaw's settings, with its keys: JSON5, which oo never rewrites"),
                      ("credentials", "OpenClaw sign-ins"), ("agents/*/agent/auth-profiles.json", "OpenClaw model sign-ins"),
                      ("identity", "OpenClaw's device identity"), (".env", "OpenClaw keys")), None, "runtime"),
    "cursor": Tool("Cursor", ("mcp.json",), stands="desktop"),
}
ALIASES = {"claude-code": "claude", "gemini-cli": "gemini"}
# The runtime each tool is as an OpenOrange agent (oo agents create --runtime), in the order oo move-in --new-agent picks
# one from the tools that move: an agent runtime first, then a coding harness. Moved into an agent of its runtime, or
# onto a VM with no agent (oo move-in --vm), a tool's files go where it reads them (native).
RUNTIMES = {"hermes": "hermes", "openclaw": "openclaw", "claude": "claude-code", "codex": "codex",
            "gemini": "gemini-cli", "opencode": "opencode"}
# A tool's instructions, which a new agent oo move-in makes for that tool takes as its own.
INSTRUCTIONS = ("SOUL.md", "workspace/SOUL.md", "CLAUDE.md", "AGENTS.md", "GEMINI.md")
# Claude Code's own state: sign-ins, history and settings in one file, of which only the MCP servers move.
CLAUDE_JSON = copying.CLAUDE_JSON
# Settings in Claude Code's settings.json and Codex's config.toml that run commands set up for this computer, on every
# event or turn: on the VM their scripts and programs aren't there, and a broken one is worse than none.
LAPTOP_COMMANDS = {"claude": ("hooks", "statusLine"), "codex": ("notify",)}
# Settings that skip a tool's own prompts before it runs or writes anything, with the value that does it. On the VM
# anyone who may chat with the agent can start a run, so a mode this computer's owner chose for themselves stays here.
# Claude Code's enableAllProjectMcpServers approves every project's MCP servers without asking.
BYPASS = {"defaultMode": "bypassPermissions", "approval_policy": "never", "sandbox_mode": "danger-full-access",
          "enableAllProjectMcpServers": True}
BYPASS_WHY = "a mode that skips the tool's prompts: on the VM anyone who may chat with the agent starts runs, so it stays"
# Gemini CLI's settings with the same effect, by their place in its settings.json (autoAccept is its older releases'
# flat name): accepting tool calls without asking, YOLO, and folder trust turned off, which trusts every folder.
GEMINI_BYPASS = {"autoAccept": True, "tools.autoAccept": True, "general.defaultApprovalMode": "yolo",
                 "security.folderTrust.enabled": False}
# An allow-list entry that runs every shell command without asking: Claude Code's Bash, Bash(*) or Bash(:*), and Gemini
# CLI's run_shell_command; and Bash as front matter lists it, with what it allows (allowed-tools: Bash(git add:*)).
ANY_COMMAND = re.compile(r"(?:Bash|run_shell_command)(?:\(\s*:?\*+\s*\))?")
FRONT_MATTER_BASH = re.compile(r"(?<![\w-])Bash(?:\([^)]*\))?(?![\w(-])")
# A Starlark string, kept, or comment, taken out, to read a Codex rules file's rules without its comments.
STARLARK_COMMENT = re.compile(r"""("(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')|#[^\n]*""")
# Settings in Claude Code's settings.json that run a command fetching a sign-in on this computer.
CLAUDE_HELPERS = ("apiKeyHelper", "awsAuthRefresh", "awsCredentialExport", "otelHeadersHelper")
# The folders an agent runtime uses as its own on its VM, besides the workspace every runtime there works in
# (/root/workspace): a coding harness's tool home and the user skills it reads.
OWN = {
    "openclaw": (".openclaw",), "hermes": (".hermes",), "codex": (".codex", ".agents"),
    "claude-code": (".claude", CLAUDE_JSON), "gemini-cli": (".gemini", ".agents"),
    "opencode": (".config/opencode", ".local/share/opencode", ".agents"), "pi": (".pi",),
    "devin": (".config/devin", ".agents"),
}
WORKSPACE = "workspace"
# Where the managed harness records which runtime runs on the VM, read on the VM.
HARNESS_CONFIG = "/etc/openorange/harness/config.json"
HARNESS_IDENTITY = "/etc/openorange/harness/identity.json"
LAPTOP = ".laptop/agents"
# Folders a walk through a tool's folder never enters: a skill's git history and its dependencies.
NOT_WALKED = {".git", "node_modules", "__pycache__", ".venv", "venv"}
STAYS = "history, transcripts, sessions, logs, caches"
SIGN_INS = "run claude auth login / codex login --device-auth there"
# A value that is only a reference to a variable, as the tools write one: ${NAME}, ${NAME:-short-default}, $NAME,
# {env:NAME}, ${env:NAME}, or one after Bearer, Basic or Token. A default with both letters and digits may be a key
# itself (${TOKEN:-q8Zr2mXv7Lp4Nw9K}), so it makes no reference; a word, a port or a path does. KEY_DEFAULT reads the
# key such a value gives, which is what is taken out (Found.key), and what a plain file's value is read as
# (_written_value: DB_PASSWORD=${DB_PASSWORD:-correcthorse} gives a passphrase).
REFERENCE = re.compile(r"(?:(?:Bearer|Basic|Token)\s+)?(?:\$\{(?:env:)?[A-Za-z_][A-Za-z0-9_]*"
                       r"(?::-(?:[A-Za-z_./-]{0,16}|[0-9_./-]{0,16}))?\}"
                       r"|\{env:[A-Za-z_][A-Za-z0-9_]*\}|\$[A-Za-z_][A-Za-z0-9_]*)")
KEY_DEFAULT = re.compile(r"((?:(?:Bearer|Basic|Token)\s+)?)\$\{(?:env:)?[A-Za-z_][A-Za-z0-9_]*:-([^}]+)\}")
# A name a shell variable takes, and an environment variable's name in a value (Codex's env_key = "OPENAI_API_KEY").
VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
ENV_NAME = re.compile(r"[A-Z_][A-Z0-9_]*")
# A secret in a URL's query (?api_key=…, or a run of 16 or more under k, t or p that reads as a key: ?k=…), a
# command-line flag named for one (--token VALUE, --api-key=VALUE, and ending in auth, pass, passwd, passphrase, pat,
# creds, pw or cookie: --basic-auth, --db-pass, --gitlab-pat, --pw, --cookie), and a user's password given with -u or
# --user (curl -u bot:PASSWORD).
# A query parameter's name is at most 64 on either side of its secret word: uncapped, each ?, & or ; read a long run of
# letters and digits after it to the run's end, so 300 KB took over 20 s. So is a flag's: uncapped, each secret word in
# a long one read on to its end, so -- and key 30,000 times took over 60 s.
QUERY_SECRET = re.compile(r"(?i)[?&;][a-z0-9_.-]{0,64}(?:key|token|secret|password|auth|sig)[a-z0-9_.-]{0,64}"
                          r"=([^&\s#]{8,})")
QUERY_LETTER = re.compile(r"(?i)[?&;][ktp]=([A-Za-z0-9_-]{16,})")
FLAG = re.compile(r"(?i)^--?(?:[a-z0-9_-]{0,64}(?:key|token|secret|password)"
                  r"(?![a-z0-9_-]{0,64}(?:file|path|dir|env|var|name))[a-z0-9_-]{0,64}"
                  r"|(?:[a-z0-9_-]{0,64}[_-])?(?:auth|pass|passwd|passphrase|pat|creds|pw|cookies?))(?:=(.*))?$")
USER = re.compile(r"^(?:-u|--user=?)([^\s:]*:.*)?$")
# A header given in a command (--header "Authorization: Bearer …", "x-goog-api-key: …"), each name with its value to
# the next quote, read where each name starts (never inside ${NAME:-default}) and at most 256 long, so a long text
# with many colons is read once;
# a bearer or basic credential in any text; a NAME=value in one, quoted or not (docker -e TOKEN=…, API_TOKEN='…' cmd),
# never from $… or `…`; a setting in JSON given in one, escaped too (--config '{"apiKey": "…"}'); a word that is a
# key on its own, a run of 16 or more after prefixes or none (napi_…), long and random or mixing letters and digits as
# a key does (_key_like), or the whole word random with - and _ in it, as a base64url key is (_random_word); and a URL,
# whose path may hold a secret (…/mcp/s/SECRET/mcp).
HEADER = re.compile(r"(?<![A-Za-z0-9_${-])([A-Za-z][A-Za-z0-9_-]*)\s*:\s*(?=([^'\"\s][^'\"]{0,255}))")
BEARER = re.compile(r"(?i)(?<![a-z0-9])(?:bearer|basic)\s+([A-Za-z0-9._~+/=-]{8,})")
INLINE = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z_][A-Za-z0-9_]*)=(?:['\"](?![$`]))?([^\s'\";&|)]+)")
PAIR = re.compile(r"[\"']([A-Za-z_][A-Za-z0-9_.-]*)\\?[\"']\s*:\s*\\?[\"']([^\"'\\]*)")
KEY_WORD = re.compile(r"(?:[A-Za-z0-9]+[_-])*([A-Za-z0-9+/=]{16,})")
# Its scheme starts where no scheme character comes before it and is at most 32 long, as move_in_scan.SCHEME's: an
# unanchored, uncapped one read every position of a long run of letters and digits to the run's end for "://".
URL = re.compile(r"(?<![A-Za-z0-9+.-])[A-Za-z][A-Za-z0-9+.-]{0,31}://[^\s'\"<>]+")
# The words of a setting's name, whatever its case: apiKey, API_KEY, X-Api-Key.
WORDS = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|[0-9]+")
# What says a name is a secret's anywhere in it, run together or not (PGPASSWORD, NGROK_AUTHTOKEN, clientSecret), and
# the short words that do only on their own.
SECRET_PARTS = ("token", "secret", "password", "passwd", "passphrase", "credential", "apikey", "privatekey",
                "accesskey", "authorization", "bearer", "cookie")
SECRET_WORDS = {"pass", "pw", "pwd", "pat", "jwt"}
KEY_WORDS = {"api", "private", "access", "secret", "client", "auth", "signing", "encryption", "master", "license",
             "session"}
# A name ending in one of these is a place or a setting about a secret, not one: TOKEN_URL, CLIENT_ID, KEY_FILE.
PLACE_WORDS = {"path", "dir", "directory", "file", "home", "sock", "socket", "url", "uri", "endpoint", "host", "id",
               "name", "type", "method", "mode", "region", "env", "var", "vars", "helper", "command", "count", "limit",
               "max", "min", "size", "length", "expiry", "expires", "timeout", "ttl"}
# A chat channel's bot token: the agent's channels hold their own, and oo never offers one as a person's secret.
CHANNEL = re.compile(r"(?:^|_)(?:BOT|APP)_TOKEN$|SIGNING_SECRET|^(?:TELEGRAM|DISCORD|SLACK|WHATSAPP|SIGNAL|MATRIX|"
                     r"MATTERMOST|FEISHU|LARK|LINE|IMESSAGE|TWILIO|MSTEAMS|TEAMS|GOOGLECHAT|ZALO|WECOM|"
                     r"DINGTALK)_")
# A setting written out in a plain file (instructions, a prompt, a skill's script or data): NAME=value, NAME: value or
# NAME = value, the name quoted or not, as a shell, a note (NAS password: …), a header (X-Api-Key: …), JSON, YAML, TOML
# and code write one; and a flag with its value (--token VALUE, --api-key=VALUE). A value may be quoted, or follow
# Bearer, Basic or Token; unquoted, it ends at a space, a quote or a backtick, so p@ss;w0rd and ab:cd(ef are read
# whole (VALUE). A name starts where no name character comes before it, so a long run of them is read once, and only
# the name is taken: a setting in another's value is found too (url: https://…?api_key=…). A value is read only after
# a name for a secret, and at most 256 long, so a long run of NAME: pairs is read once too.
# A setting's name never follows $ or ${: in ${PW:-dev} PW is a reference's variable, not a setting. After any other
# { it is one (setup({api_key="…"}), Config{APIKey: "…"}, {token:"…"}).
# Markdown's *, _ and backticks around a name or a value are passed over (**API_KEY**: …, `DB_PASSWORD` = …,
# **Staging DB password:** …, _Token:_ …, Token: **…**), at most 3 beside a name so a long run of them is read once;
# and a value in backticks is read as quoted, after NAME is too (The Vercel token is `…`). One with a space in it is a
# command (TOKEN=`op read …`), never read.
SETTING = re.compile(r"(?<![A-Za-z0-9_.$-])(?<!\$\{)(?:--([A-Za-z][A-Za-z0-9_-]*)(?:[ \t]*=[ \t]*|[ \t]+)"
                     r"|[\"']?([A-Za-z_][A-Za-z0-9_.-]*)[\"'`*]{0,3}[ \t]*([:=]|(?<=[ \t])is(?=[ \t]+`))"
                     r"(?:[*_]{1,3}(?=[ \t]))?[ \t]*)")
VALUE = re.compile(r"\"([^\"\n]*)\"|'([^'\n]*)'|[*_]{0,3}`([^\s\"'`]{1,256})`"
                   r"|((?:(?i:bearer|basic|token)[ \t]+)?[^\s\"'`]{0,256})")
# Text that every name _secret_key reads as a secret's holds: a name with none is passed over before its words are read.
SECRET_TEXT = re.compile(r"(?i)key|token|secret|pass|pw|pat|jwt|auth|credential|bearer|cookie")
# More words after an unquoted value following NAME:, which make it a sentence (Token: see the vault), not a setting,
# when the next starts with a letter and the value reads as a word too (letters, digits, -, _ and . alone): NAS
# password: X (admin user), or Tr0ub4dor!3 for admin, is a setting.
SENTENCE = re.compile(r"[ \t]+[A-Za-z]")
# The scheme a credential may follow (Authorization: Bearer …); and the headers whose value is a key whatever its shape
# (a run of 0000 or aaaa in it): Authorization, Proxy-Authorization, Cookie and an API key's (X-Api-Key, Api-Key).
SCHEME = re.compile(r"(?i)^(?:bearer|basic|token)(?:\s+|$)")
HEADER_NAME = re.compile(r"(?i)(?:proxy-)?authorization|cookie|(?:[a-z0-9]+-)*api-key")
# A Basic credential's value: base64, which _basic_pair reads as user:password.
BASIC = re.compile(r"(?i)basic[ \t]+([A-Za-z0-9+/]{4,256}={0,2})")
# A placeholder, as a whole value: <…>, {{…}}, ${{ … }}, {name}, %NAME%, %(name)s, ${NAME:?message}, [REDACTED],
# (none), and a key's prefix with dots or one character repeated for the rest (sk-..., sk-...abcd, xxxx, ****,
# ghp_XXXX). A part of a value never is one: a key with aaaa or 0000 in it is a key.
PLACEHOLDER = re.compile(r"<[^<>]*>|\$?\{\{[^{}]*\}\}|\{[A-Za-z_][A-Za-z_.]*\}|%[A-Za-z_][A-Za-z0-9_]*%"
                         r"|%\([A-Za-z_][A-Za-z0-9_]*\)[a-z]|\$\{[A-Za-z0-9_]+:?\?.*|[\[(][A-Za-z _-]*[\])]"
                         r"|[A-Za-z0-9_-]{0,24}(?:\.{3,}|…+)[A-Za-z0-9]{0,4}"
                         r"|(?:[A-Za-z0-9]{1,8}[_-]){0,4}(.)\1{3,}[A-Za-z0-9]{0,4}")
# The words a placeholder saying what goes there is made of, with the setting's own (YOUR_API_KEY, api_key_here,
# changeme), and those that start one whatever words follow (your-github-token, insert_token).
FILLER = ("your", "my", "the", "here", "insert", "enter", "replace", "put", "paste", "change", "me", "goes", "real",
          "own", "example", "dummy", "fake", "sample", "placeholder", "redacted", "secret", "token", "key", "password",
          "pass", "api")
LEADS = ("your", "insert", "enter", "replace", "put", "paste")
# A URL or a path a setting gives ($HOME/.token too), which is no key itself: a password or a token in a URL is read as
# in any file.
LOCATION = re.compile(r"[A-Za-z][A-Za-z0-9+.-]{0,31}://.*|(?:~|\$\{?[A-Za-z_][A-Za-z0-9_]*\}?)?/.*|\.\.?/.*")
# A word or a name in code (letters, _ and . alone, after any digits: string, 1Password, os.environ, user_id); and,
# unquoted, code: what ( opens (a tuple, a call's arguments, a shell's array: auth=(user, …)), or a name after any [
# or { opening a list or dict, alone, as a chain ($this->key, process.env.KEY!) or with a call or an index on it
# (os.getenv(…), os.environ[…], getpass(), argv[1]).
WORD = re.compile(r"[0-9]*[A-Za-z_.]+")
CODE = re.compile(r"\(.*|[\[{]*\$?[A-Za-z_][A-Za-z_.]*(?:->[A-Za-z_][A-Za-z_.]*)*"
                  r"(?:!|[(\[](?:[A-Za-z_.,()\[\]]*|[0-9]+[)\]]*))?")
# Keys a plain file gives another way, each read with a bounded or anchored expression so a long text is read once: a
# setting named for a secret in XML (<password>…</password>); Python's auth=(user, "password"), or a call such as
# auth=HTTPBasicAuth(…); a YAML key whose value is a block scalar or on the next line (password: |, or password: alone),
# read line by line; and a run of 24 or more letters and digits in a URL's path or query, as a key on its own is
# (…/mcp/s/SECRET/mcp), never a slug of words (…/gpt-4o-mini-realtime-2025).
XML_SETTING = re.compile(r"<([A-Za-z_][A-Za-z0-9_.:-]{0,63})>([^<\n]{1,256})</\1>")
AUTH_PAIR = re.compile(r"(?<![A-Za-z0-9_])auth[ \t]*=[ \t]*[A-Za-z_.]{0,64}\([^,()\n]{0,256},[ \t]*([\"'])"
                       r"([^\"'\n]{1,256})\1")
YAML_KEY = re.compile(r"([ \t]*)(?:-[ \t]+)?[\"']?([A-Za-z_][A-Za-z0-9_.-]*)[\"']?[ \t]*:[ \t]*"
                      r"(?:[|>][-+0-9]{0,2}[ \t]*)?(?:#.*)?")
URL_RUN = re.compile(r"[A-Za-z0-9]{24,}")
# A name holding SECRET_TEXT in its first 64 characters, then the 64 characters after it, past its line's end too,
# where a key may follow whatever separates them (_named_key), read only when a letter and a digit meet in them, as
# they do in such a key. A name starts where no name character, / or + comes before it (never in a URL's path or in
# base64), nor $ or ${ (a reference's), so a long text is read once; its closing quote, Markdown marks and a colon are
# passed over, and one that looks like a key itself (a run of base64 with Pw in it) or that } closes (a template's
# {api_key} or {{token}}) is none. A value there is a quoted run without spaces, or a
# word of 8 or more up to a space, a quote, =, |, a comma, a semicolon, a bracket, <, > or \ (an escape), so a
# reference, a path and a URL are read whole (PIECE). A name with : or = after it, in its word (up to 64 on) or after
# spaces, is given its own (ASSIGNED: API_KEY: …, "api_key": …, api_key = …, jsonwebtoken@9.0.2:); one with only
# quotes, Markdown's *, a comma, { or | after it ends its line, a label (LABEL); and a quoted piece before : or = is
# a field's name ("value": …, 'value' => …, "default" = …: FIELD).
NAMED = re.compile(r"(?<![A-Za-z0-9_./+$-])(?<!\$\{)(?=[A-Za-z0-9_.-]{0,64}?(?i:%s))([A-Za-z_][A-Za-z0-9_.-]*+)(?!\})"
                   r"[\"'`*:]{0,3}"
                   r"(?=(?s:.{0,63}?)[A-Za-z][0-9])(?=((?s:.{0,64})))" % SECRET_TEXT.pattern.removeprefix("(?i)"))
PIECE = re.compile(r"\"([^\"\s]*)\"|'([^'\s]*)'|`([^`\s]*)`|([^\s\"'`=,;|()\[\]<>\\]{8,})")
ASSIGNED = re.compile(r"[^\s:=]{0,64}[ \t]*[:=]")
LABEL = re.compile(r"[ \t\"'`*,{|]*\r?\n")
FIELD = re.compile(r"[ \t]*[:=]")
# A password a command takes after a short flag: mysql's attached -pPASSWORD (mysql -p alone asks for one, and the
# word after it names a database), and redis-cli's -a, mongosh's and the mongo shell's -p, sqlcmd's -P, sshpass's -p
# and docker or podman login's -p, attached or the next word. psql's -p and redis-cli's are a port, as mysql's -P is.
# A line's words are read only where one may be such a flag, or -u or --user (PASSWORD_WORD).
PASSWORD_FLAGS = {"mysql": "-p", "mysqldump": "-p", "mysqladmin": "-p", "mariadb": "-p", "redis-cli": "-a",
                  "mongosh": "-p", "mongo": "-p", "sqlcmd": "-P", "sshpass": "-p", "docker login": "-p",
                  "podman login": "-p"}
ATTACHED_ONLY = {"mysql", "mysqldump", "mysqladmin", "mariadb"}
PASSWORD_WORD = re.compile(r"(?<![^\s'\"])-(?:[upaP]|-user)")
# Package manifests and lock files, whose package names (js-tokens, jsonwebtoken) are no settings.
PACKAGES = {"package.json", "package-lock.json", "npm-shrinkwrap.json", "composer.json", "pyproject.toml", "cargo.toml"}
# A binary file oo can read for tokens only, never for keys written in it (a SQLite database's, a pickle's, a browser
# profile's), stays unless --include-unscanned; images and fonts, which hold no sign-in, move.
BINARY_WHY = "a binary file oo can't read for keys (--include-unscanned moves it)"
MEDIA = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".tif", ".tiff", ".woff", ".woff2", ".ttf", ".otf",
         ".eot")
# Host names only this computer, or the network it is on, gives a meaning to, each after a dot (localhost too):
# .internal is Docker's host.docker.internal and the names ICANN keeps for private networks.
LAPTOP_NAMES = (".localhost", ".local", ".internal")
# Where an MCP server is, when it isn't a command run on the VM.
URL_FIELDS = ("url", "httpUrl", "serverUrl")
# What the plan shows for a config's key that may be a value itself (_valued), in a path or as a name.
A_KEY = "[a key]"
# A program run on the VM only to reach an MCP server elsewhere (npx -y mcp-remote http://127.0.0.1:3845/sse,
# mcp-remote@0.1.29, uvx mcp-proxy, supergateway --sse), whose URL arguments say where that server is, and the flags
# that give any program that address.
MCP_PROXY = re.compile(r"(?:[^:]*/)?(?:mcp-remote|mcp-proxy|supergateway)(?:@[^/\s]*)?")
ADDRESS_FLAGS = ("--url", "--server", "--endpoint")
# Words in an environment setting's name that say its value is an address, which may then come without a scheme
# (OLLAMA_HOST=127.0.0.1:11434, REDIS_URL=localhost, OPENAI_API_BASE).
ADDRESS_WORDS = frozenset({"host", "url", "addr", "address", "endpoint", "base"})


@dataclass
class Moving:
    """One file of a tool that moves: REL as shown under its folder, VM where it goes on a VM whose agent doesn't use
    that folder (relative to the VM's home), and its contents: DATA, the bytes oo read and checked (or a copy it wrote
    without the keys), with MODE; only a file too big to read, which --include-unscanned moves, is SOURCE, its path
    here. A skill's file also has its SKILL name and its path INNER in the skill's folder."""
    rel: str
    vm: str
    source: str | None = None
    data: bytes | None = None
    skill: str | None = None
    inner: str | None = None
    size: int = 0
    mode: int = 0o600


@dataclass
class Setup:
    """What of one tool moves: its files, its skills (each name with its folder on the VM where the tool's own isn't
    the agent's), its MCP servers that move, the keys turned into references, the configs that move as a copy without
    their keys, Claude Code's MCP servers to add to the VM's ~/.claude.json, and its SOUL.md as shown here."""
    tool: str
    name: str
    folder: str
    files: list[Moving] = field(default_factory=list)
    skills: dict[str, str] = field(default_factory=dict)
    servers: list[str] = field(default_factory=list)
    references: list[str] = field(default_factory=list)
    rewritten: list[str] = field(default_factory=list)
    mcp_json: dict | None = None
    soul: str | None = None


@dataclass
class Agents:
    """What scan_agents found: the setups that move, what stays here and why, and the keys the moved configs referred
    to, each name with its values, each with where it was (never shown), and the names not offered, with why."""
    setups: list[Setup] = field(default_factory=list)
    left_behind: list[dict] = field(default_factory=list)
    secrets: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    not_offered: list[dict] = field(default_factory=list)


@dataclass
class Found:
    """What taking the keys out of one config found: the keys referred to now, the MCP servers that move, the fields and
    servers that stay here, and each key's value with where it was."""
    where: str
    references: list[str] = field(default_factory=list)
    servers: list[str] = field(default_factory=list)
    behind: list[dict] = field(default_factory=list)
    keys: list[tuple[str, str, str]] = field(default_factory=list)

    def key(self, name: str, value: str, place: str, *, referred: bool = True) -> None:
        """Keep a key taken out at PLACE as NAME's value. ${OTHER:-KEY} (Bearer ${OTHER:-KEY} too), no reference as its
        default is a key, keeps that KEY: the value the tool used where OTHER wasn't set."""
        default = KEY_DEFAULT.fullmatch(value.strip())
        self.keys.append((name, default.group(1) + default.group(2) if default else value, f"{self.where} {place}"))
        if referred:
            self.references.append(_shown_key(name))
        else:
            self.behind.append({"path": f"{self.where} {place}", "why": "a key: it stays here, offered as your secret"})

    def drop(self, place: str, why: str) -> None:
        self.behind.append({"path": f"{self.where} {place}", "why": why})


def tool_names(value: str) -> frozenset[str]:
    """--agents' value: tool names, comma-separated, as TOOLS or ALIASES name them; or all of them."""
    if value.strip() == "all":
        return frozenset(TOOLS)
    chosen = {ALIASES.get(part.strip(), part.strip()) for part in value.split(",") if part.strip()}
    if not chosen or chosen - set(TOOLS):
        raise ValueError(value)
    return frozenset(chosen)


def here(tool: str) -> Path:
    """The tool's folder on this computer: where its variable moves it, or its usual place in the home folder."""
    return skill.tool_home(skill.TOOLS[tool]) if tool in skill.TOOLS else Path.home() / f".{tool}"


def vm_folder(tool: str) -> str:
    """The tool's usual folder, relative to the VM's home: the VM sets none of the variables that move it."""
    return skill.TOOLS[tool].home if tool in skill.TOOLS else f".{tool}"


def claude_json() -> Path:
    """Claude Code's state file here: in CLAUDE_CONFIG_DIR when it is set, as Claude Code reads it, else ~/.claude.json."""
    moved = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(moved).expanduser() / CLAUDE_JSON if moved else Path.home() / CLAUDE_JSON


def credential_places(home: Path) -> list[tuple[Path, str]]:
    """Every tool's sign-in files and folders, wherever its variable moves its folder, and Claude Code's state file:
    places nothing ever moves from (move_in_scan.protected_places)."""
    places: list[tuple[Path, str]] = [(claude_json(), "Claude Code's sign-in and history; only its MCP servers move, "
                                                      "with --agents")]
    for key, tool in TOOLS.items():
        for rel, why in tool.credentials:
            base, rel = (home, rel[2:]) if rel.startswith("~/") else (here(key), rel)
            places += [(path, why) for path in base.glob(rel)] if "*" in rel else [(base / rel, why)]
    return places


def credentials_left_behind(home: Path) -> list[dict]:
    """The tools' sign-ins that are here, each named with what it holds; Claude Code's state file with the sign-in
    settings in it, by name, a name that may be a value as A_KEY."""
    found = []
    for path, why in credential_places(home):
        if not os.path.lexists(path):
            continue
        if path.name == CLAUDE_JSON:
            names = [_shown_key(name) for name in _json_keys(path) if name != "mcpServers" and _secret_key(name)
                     or name in {"oauthAccount", "primaryApiKey", "customApiKeyResponses"}]
            why = f"Claude Code's sign-in and history{' (' + ', '.join(names) + ')' if names else ''}; only its MCP " \
                  "servers move, with --agents"
        found.append({"path": scanning._shown(path, home), "why": why})
    return found


def _surrogate(value: object) -> bool:
    """Whether a parsed value holds a lone UTF-16 surrogate in any string (JSON's "\\ud800"): text no UTF-8 file or
    command can carry, which the checks after it can't encode."""
    if isinstance(value, str):
        return re.search("[\ud800-\udfff]", value) is not None
    if isinstance(value, dict):
        return any(_surrogate(key) or _surrogate(item) for key, item in value.items())
    return isinstance(value, list) and any(_surrogate(item) for item in value)


def _json(text: str | bytes) -> object:
    """json.loads, refusing a value with a lone surrogate (_surrogate), or one nested too deep for Python to read
    (RecursionError, from about 500 levels), as malformed JSON is refused (ValueError): oo can't read it, so it can't
    tell it holds no key."""
    try:
        data = json.loads(text)
        surrogate = _surrogate(data)
    except RecursionError:
        raise ValueError("nested too deep to read") from None
    if surrogate:
        raise ValueError("a lone UTF-16 surrogate")
    return data


def _json_keys(path: Path) -> list[str]:
    try:
        data = _json(path.read_bytes())
    except (OSError, ValueError):
        return []
    return [key for key in data if isinstance(key, str)] if isinstance(data, dict) else []


# ------------------------------------------------------------------------------------------------- telling secrets


def _words(name: str) -> list[str]:
    return [word.lower() for word in WORDS.findall(name)]


def _secret_key(name: str, *, env: bool = False) -> bool:
    """Whether a setting's name, whatever its case, says its value is a secret: a token, secret, password, credential,
    authorization, cookie or bearer anywhere in it, run together or not (PGPASSWORD, NGROK_AUTHTOKEN); a last word
    ending in pass or pwd, run together or not (DBPASS, requirepass, MYSQL_PWD; not bypass, compass or askpass:
    move_in_scan.secret_end); an API, private, access or client key, or any name ending in key; and for an environment
    variable or header (ENV), AUTH on its own (NGROK_AUTH) or at a last word's end (masterauth; not oauth), as
    move_in_scan.secret_name reads a shell's. Never a place or a setting about one (TOKEN_URL, CLIENT_ID, KEY_FILE,
    bearer_token_env_var)."""
    words = _words(name)
    if not words or words[-1] in PLACE_WORDS:
        return False
    joined = "".join(words)
    if any(part in joined for part in SECRET_PARTS) or any(word in SECRET_WORDS for word in words) \
            or scanning.secret_end(words[-1], auth=env):
        return True
    if env and any(word == "auth" or word.startswith("authoriz") for word in words):
        return True
    return words[-1] == "key" or any(word == "key" and words[index - 1] in KEY_WORDS
                                     for index, word in enumerate(words) if index)


def reference(value: str) -> bool:
    """Whether a value is only a reference to a variable: ${NAME}, {env:NAME}, $NAME, or one after Bearer, Basic or
    Token. Anything else in it may be a secret (P$ssw0rd is no reference)."""
    return REFERENCE.fullmatch(value.strip()) is not None


def _secret_reason(data: bytes) -> str | None:
    """Why bytes look like they hold a secret, as move_in_scan.secret_content says it of a file: a token, a password
    in a URL, or a user name in one, which may be a token."""
    if scanning.holds_token(data):
        return "looks like it holds a token"
    if b"://" not in data:
        return None
    if scanning.URL_PASSWORD.search(data):
        return "holds a password in a URL"
    return "holds a user name or token in a URL" if scanning.url_userinfo(data, scanning.URL_USER) else None


def _bytes_secret(data: bytes) -> bool:
    return _secret_reason(data) is not None


def secret_in(value: object) -> bool:
    """Whether a command, its arguments, a URL or any text in a config hold a secret: a token, a URL with a user name or
    password, a key in a URL's query (?k=… too) or a random run in its path, a header named for a key given in it
    (Authorization: …, x-goog-api-key: …) with a value of 6 or more, a bearer or basic credential, a NAME=value setting
    a secret, quoted or not (docker -e TOKEN=…, API_TOKEN='…' cmd), a setting named for a secret in JSON given in it
    (--config '{"apiKey": "…"}'), a flag named for a key with a value (--token VALUE, --api-key=VALUE, --auth, --creds,
    --pat, --pw, --cookie), a password after -p that reads as a key (never a port, a package or a path), any after
    the flag a database's or other program's client takes one with (mysql -p, redis-cli -a: _flag_passwords), a user's
    password (curl -u bot:PASSWORD), or a word that is a key on its own: a long random run, with - and _ in it too, or
    16 or more letters and digits that read as a key. A reference never counts."""
    texts = [value] if isinstance(value, str) else [item for item in value if isinstance(item, str)] \
        if isinstance(value, list) else []
    for text in texts:
        if _bytes_secret(text.encode("utf-8", "surrogateescape")):
            return True
        query = QUERY_SECRET.search(text)
        if query and not reference(query.group(1)) or any(map(_key_like, QUERY_LETTER.findall(text))):
            return True
        if any(_secret_key(name, env=True) and len(given.strip()) >= 6 and not reference(given)
               for name, given in HEADER.findall(text)):
            return True
        if any(re.search(r"[0-9]", match.group(1)) or len(match.group(1)) >= 20 for match in BEARER.finditer(text)):
            return True
        if any(_secret_key(name, env=True) and len(given) >= 6 and not reference(given)
               for name, given in INLINE.findall(text)):
            return True
        if any(_named_secret(name, given) for name, given in PAIR.findall(text)):
            return True
        for url in URL.findall(text):
            parts = re.split(r"[/?&=#;]", url.split("://", 1)[1])[1:]
            if any(len(part) >= 20 and re.fullmatch(r"[A-Za-z0-9_-]+", part) and re.search(r"[0-9]", part)
                   and re.search(r"[A-Za-z]", part) for part in parts):
                return True
    # Each word, of a list of arguments or of one command: a flag named for a key and its value, which is never the
    # next flag; a password after -p, which is a port (-p 8080:8080), npx's package (-p mcp-remote@0.1.29), a path or
    # a profile unless it reads as a key; a user's password after -u, never a user:group (1000:1000, app:app), a URL
    # or a path; and a key on its own.
    words = [word.strip("'\"") for text in texts for word in text.split()]
    # A password after the flag its program takes one with, whatever its shape, read as a plain file's is and letters
    # alone from 6 long too; here mysql -p's next word is one, as nothing answers the prompt mysql -p asks with.
    if any(_written_value("password", given, True, 6) for given in _flag_passwords(words, prompts=False)):
        return True
    for index, word in enumerate(words):
        following = words[index + 1] if index + 1 < len(words) else ""
        flag, user, key = FLAG.match(word), USER.match(word), KEY_WORD.fullmatch(word)
        given = (flag.group(1).strip("'\"") if flag.group(1) is not None else following) if flag else ""
        if len(given) >= 8 and not given.startswith("--") and not reference(given):
            return True
        if word == "-p" and len(following) >= 8 and "/" not in following and _key_like(following) \
                and not reference(following):
            return True
        name, colon, password = ((user.group(1) or following) if user else "").partition(":")
        if colon and len(password) >= 6 and password != name and not password.isdigit() \
                and not password.startswith("/") and not reference(password):
            return True
        run = key.group(1) if key else ""
        if _random(run) or len(run) >= 16 and run.isalnum() and _key_like(run) or _random_word(word):
            return True
    return False


def _key_like(value: str) -> bool:
    """Whether a word mixes letters and digits as a key does: a letter, digits, letters and a digit again (q8Zr2m…),
    which no word, version, model or package name has (python3.12, gpt-4o-mini, mcp-remote@0.1.29, k8s, x86_64)."""
    return re.search(r"[A-Za-z][0-9]+[A-Za-z]+[0-9]", value) is not None


def _random(value: str) -> bool:
    """A long run of letters and digits with nothing to read in it, as keys are; never a path or a URL."""
    return (len(value) >= 24 and re.fullmatch(r"[A-Za-z0-9_+/=.-]+", value) is not None
            and re.search(r"[0-9]", value) is not None and re.search(r"[A-Za-z]", value) is not None
            and not value.startswith(("/", "~", ".")))


def _random_word(word: str) -> bool:
    """Whether a whole word is a long random run with - and _ in it, as a base64url key is, where KEY_WORD reads only
    the run after its last - or _. It is 24 or more letters, digits, - and _, with capitals and small letters both: a
    UUID or a slug in one case (gpt-4o-mini-realtime-2025, MY_API_KEY_NAME) never counts. Random text splits into short
    runs of capitals, small letters (with the capital a word starts with) and digits (WORDS), about 2 long on average,
    and names into long ones: the word counts when its pieces of 5 or more between - and _, 12 or more in all, average
    under 3.5, where a model's average 4 or more (HuggingFaceTB-SmolLM2-1_7B-Instruct); or when those pieces hold five
    consonants in a row, as names seldom do, in a word of more than letters (in letters alone, an acronym in a name
    does: XMLHttpRequestEventTarget)."""
    if re.fullmatch(r"[A-Za-z0-9_-]{24,}", word) is None or re.search(r"[A-Z]", word) is None \
            or re.search(r"[a-z]", word) is None:
        return False
    pieces = [piece for piece in re.split(r"[-_]", word) if len(piece) >= 5]
    runs = [run for piece in pieces for run in WORDS.findall(piece)]
    size = sum(map(len, runs))
    return size >= 12 and size < 3.5 * len(runs) or not word.isalpha() \
        and any(re.search(r"(?i)[b-df-hj-np-tv-xz]{5}", piece) for piece in pieces)


def _valued(key: object) -> bool:
    """Whether a config's key may be a value itself, as a token used as a server's or setting's name
    ({"ghp_…": {…}}) is: one holding a secret (secret_in), or longer than 64, as no setting's name is. A path (a Codex
    project's) is a name."""
    text = str(key)
    return not text.startswith(("/", "~")) and (len(text) > 64 or secret_in(text))


def _shown_key(key: object) -> str:
    """A config's key as a path or list in the plan shows it: A_KEY when it may be a value (_valued), else as it is."""
    return A_KEY if _valued(key) else str(key)


def env_secret(name: str, value: object) -> bool:
    """Whether an environment variable or a header an MCP server is given holds a secret: by its value (a token, a
    URL with a password, a long random run, or a key where leftovers finds one in a value written as JSON: ["…"],
    [{"apiKey": …}]), or by its name with a value of 6 or more. A reference never does."""
    if not isinstance(value, str) or not value or reference(value):
        return False
    return secret_in(value) or _secret_key(name, env=True) and len(value) >= 6 or _random(value) \
        or _json_secret(name, value)


def _json_secret(name: str, value: str) -> bool:
    """Whether a value written as a JSON list or object holds a key, as leftovers reads one in a config whose setting
    NAME holds it. JSON oo can't read is read as text alone."""
    if not value.lstrip().startswith(("[", "{")):
        return False
    try:
        return bool(leftovers(_json(value), within=name))
    except (ValueError, RecursionError):
        return False


def _holds_name(name: str, value: str, within: str = "") -> bool:
    """A setting that names the variable holding a key, such as Codex's env_key = "OPENAI_API_KEY", or a header's in
    its env_http_headers (WITHIN), by a value that reads as a variable's name: in capitals, each word between
    underscores at most 20 long and changing between letters and digits at most twice (K8S_TOKEN, M365_KEY_2). A key
    in capitals and digits there (SK9F3KQ7ZP2M8X4T6Y1W) is no name."""
    return ENV_NAME.fullmatch(value) is not None and all(
        len(word) <= 20 and len(re.findall(r"[A-Z]+|[0-9]+", word)) <= 3 for word in value.split("_")) \
        and any(word in {"env", "var", "vars"} for word in _words(name) + _words(within))


def _named_secret(name: str, value: str, within: str = "") -> bool:
    return _secret_key(name) and len(value) >= 6 and not reference(value) and not _holds_name(name, value, within)


def leftovers(data: object, path: str = "", within: str = "") -> list[str]:
    """Where in a parsed config a secret still is: a key that may be one (_valued, shown as A_KEY), a text holding one
    (secret_in), or a setting named for a secret, or an item of a list so named, with a value of 6 or more that isn't a
    reference or a variable's name; or a list of words, as a command's arguments are, holding one in two of them
    (notify = ["curl", "-u", "bot:…"]). WITHIN is the setting DATA is the value of."""
    found = []
    if isinstance(data, dict):
        for key, value in data.items():
            valued = _valued(key)
            inner = (f"{path}." if path else "") + (A_KEY if valued else str(key))
            if valued:
                found.append(inner)
            elif isinstance(value, str):
                if secret_in(value) or _named_secret(str(key), value, within):
                    found.append(inner)
            else:
                found += leftovers(value, inner, str(key))
    elif isinstance(data, list):
        for index, value in enumerate(data):
            inner = f"{path}[{index}]"
            if isinstance(value, str):
                if secret_in(value) or _named_secret(within, value):
                    found.append(inner)
            else:
                found += leftovers(value, inner, within)
        if not found and secret_in(data):
            found.append(path)
    return found


def _written_secret(text: str) -> str | None:
    """Why plain text writes a key out, if it does: a setting or flag named for one (as an environment variable's
    name) with a value of 6 or more, 16 or more for a name that says key but not which (sort_key, OPENAI_KEY), as
    move_in_scan.secret_name reads a shell's KEY names; or an Authorization, Cookie or API key header (HEADER_NAME)
    with one, whatever its shape (holds a header with a key), and after Basic any base64 of user:password however
    short (_basic_pair).
    Only a whole value is a reference, a command or a placeholder (_placeholder): MAILGUN_API_KEY=key-…, $up3r… and
    <Tz5… are keys. A number, version or date (no letters), a URL or a path, a word or a name in code, and, unquoted,
    code (WORD, CODE) are none. Letters alone count only given with = to a password or secret (DB_PASSWORD=
    correcthorsebatterystaple, password = "…"), never after NAME: (Password: required) or to another name (token =
    response), and from 16 long after Bearer, Basic or Token in a header. An unquoted value in a URL's query
    (?api_key=…) ends at & or #. Words after an unquoted value following NAME: make it prose (SENTENCE): Token: see the
    vault. A value in backticks counts as quoted, and Markdown's * and _ around an unquoted one are passed over
    (Password: **required** is prose). A word starting with - after a flag is the next flag, not its value
    (--bypass-auth --port 3000). A name right after { is code's (a dict, an object, a struct or a format field), whose
    literal value is quoted (setup({api_key="…"})): unquoted, it is an expression ({key: row.get(key)}, {pass_rate:.1f})."""
    for match in SETTING.finditer(text):
        flag, name, separator = match.groups()
        name = flag or name
        if not SECRET_TEXT.search(name) or not _secret_key(name, env=True):
            continue
        given = VALUE.match(text, match.end())
        double, single, ticked, bare = given.groups()
        quoted = next((part for part in (double, single, ticked) if part is not None), None)
        value = _trimmed(bare).strip("*_") if quoted is None else quoted
        if quoted is None and text[match.start() - 1:match.start()] == "{":
            continue
        if quoted is None and text[match.start() - 1:match.start()] in ("?", "&"):
            value = re.split(r"[&#]", value, maxsplit=1)[0]
        if flag and quoted is None and value.startswith("-") and "=" not in match.group(0):
            continue
        if quoted is None and separator == ":" and SENTENCE.match(text, given.end()) \
                and re.fullmatch(r"[A-Za-z0-9_.-]*", _trimmed(SCHEME.sub("", value))):
            continue
        header = not flag and separator == ":" and HEADER_NAME.fullmatch(name) is not None
        assigned = "=" in match.group(0) and (quoted is not None or not re.search(r"\s", match.group(0)))
        password = any(word.endswith(("pass", "passwd", "password", "passphrase")) or word in ("pw", "pwd", "secret")
                       for word in _words(name))
        letters = 16 if header and SCHEME.match(value) else 6 if assigned and password else 0
        if _written_value(name, value, quoted is not None, letters) or header and _basic_pair(_trimmed(value)):
            return "holds a header with a key" if header else "sets a secret by its name"
    return None


def _basic_pair(value: str) -> bool:
    """Whether VALUE is a Basic credential however short: Basic and base64 of printable user:password text (Basic
    dXNlcjpwYXNz is user:pass). A placeholder (Basic xxxx…, Basic <base64>) or a reference never reads as one."""
    match = BASIC.fullmatch(value.strip())
    try:
        text = base64.b64decode(match.group(1) + "=" * (-len(match.group(1)) % 4), validate=True).decode("ascii") \
            if match else ""
    except ValueError:
        return False
    user, colon, password = text.partition(":")
    return bool(user and colon and password) and text.isprintable()


def _written_value(name: str, value: str, quoted: bool, letters: int = 0) -> bool:
    """Whether VALUE, given to a setting named for a secret (NAME) and QUOTED or not, is a key written out, by the
    rules _written_secret gives. A value of letters alone is one from LETTERS long, and never with LETTERS 0. A
    reference's default is read as the value (KEY_DEFAULT), as a config's is: ${DB_PASSWORD:-Pg5v…} gives a key, and
    ${DB_PASSWORD:-changeme} or ${PORT:-3000} none."""
    value = _trimmed(SCHEME.sub("", value).strip())
    default = KEY_DEFAULT.fullmatch(value)
    value = default.group(2) if default else value
    words = _words(name)
    least = 16 if words[-1] == "key" and (len(words) < 2 or words[-2] not in KEY_WORDS) else 6
    if len(value) < least or not re.search(r"[A-Za-z]", value) or LOCATION.fullmatch(value) \
            or _placeholder(name, value):
        return False
    if letters and len(value) >= letters and value.isascii() and value.isalpha():
        return True
    return not (WORD.fullmatch(value) or not quoted and CODE.fullmatch(value))


def _placeholder(name: str, value: str) -> bool:
    """Whether a whole value only stands for a key: references alone ($NAME, ${NAME}, {env:NAME}, $USER:$TOKEN), a
    command ($(…), `…`), a placeholder (PLACEHOLDER), or words saying what goes there in any case, run together or not:
    the setting's own and FILLER's (YOUR_API_KEY, api_key_here, YourPassword, changeme), or any after a first word
    of LEADS' (your-github-token, Insert_Key). A digit or another symbol makes it a value (key-3f9a…,
    Password2024!x)."""
    if value.startswith(("$(", "`")) or PLACEHOLDER.fullmatch(value) or reference(value) \
            or all(reference(part) for part in re.split(r"[:@/]", value) if part):
        return True
    text = re.sub(r"[_. -]", "", value.lower())
    if not text.isalpha():
        return False
    if _words(value)[0] in LEADS:
        return True
    words, reached = {*FILLER, *_words(name)}, {0}
    for start in range(len(text)):
        if start in reached:
            reached.update(start + len(word) for word in words if text.startswith(word, start))
    return len(text) in reached


def _trimmed(value: str) -> str:
    """A value without what ends a sentence or an expression after it: a last , ; or :, a lone ., or a closing bracket
    it doesn't open (f(password=None) gives None, and ${TOKEN} keeps its brace)."""
    while value and (value[-1] in ",;:" or value[-1] == "." and value[-2:-1] != "."
                     or value[-1] in ")]}" and value.count(value[-1]) > value.count("([{"[")]}".index(value[-1])])):
        value = value[:-1]
    return value


def _flag_passwords(words: list[str], *, prompts: bool = True) -> list[str]:
    """What a command line's WORDS give after the flag PASSWORD_FLAGS names for the program run before it on the line,
    until |, ||, && or ; (redis-cli -a PASSWORD, /usr/bin/mysql -pPASSWORD, docker login -p PASSWORD): attached, or
    the next word unless it is a flag. Where mysql -p alone PROMPTS for one, as in a terminal, the word after it names
    a database instead."""
    given, program = [], ""
    for index, word in enumerate(words):
        # A program by its path's last part, a Windows one's too (C:\Program Files\...\SQLCMD.EXE), whose case
        # Windows ignores.
        name = re.split(r"[\\/]", word)[-1]
        command = name[:-4].lower() if name.lower().endswith(".exe") else name
        pair = f"{words[index - 1]} {command}" if index else command
        if command in PASSWORD_FLAGS or pair in PASSWORD_FLAGS:
            program = command if command in PASSWORD_FLAGS else pair
        elif word in ("|", "||", "&&", ";"):
            program = ""
        flag = PASSWORD_FLAGS.get(program, "")
        if flag and word.startswith(flag) and not word.startswith("--"):
            following = words[index + 1] if index + 1 < len(words) else ""
            given.append(word[2:] or ("" if prompts and program in ATTACHED_ONLY or following.startswith("-")
                                      else following))
    return given


def _command_password(line: str) -> bool:
    """Whether a line of plain text gives a password in a command: a user's after -u or --user (curl -u bot:PASSWORD,
    never a user:group, a URL or a path), as secret_in reads one, or one after the flag PASSWORD_FLAGS names for the
    command before it on the line (_flag_passwords). Each must pass _written_value as a password's, so -u
    user:password is a placeholder."""
    words = [word.strip("'\"") for word in line.split()]
    if any(_written_value("password", given, True) for given in _flag_passwords(words)):
        return True
    for index, word in enumerate(words):
        following = words[index + 1] if index + 1 < len(words) else ""
        user = USER.match(word)
        name, colon, password = ((user.group(1) or following) if user else "").partition(":")
        if colon and password != name and not password.startswith("/") and _written_value("password", password, True):
            return True
    return False


def _given_secret(text: str) -> str | None:
    """Why plain text that writes no NAME=value setting (_written_secret) stays, by a key given another way: a setting
    named for one in JSON with its quotes escaped (PAIR, as curl -d writes one) or in XML, or a YAML key's on the next
    line; a password in a command (_command_password) or in Python's auth=(user, "…"); a key on its own in a URL's
    path or query (URL_RUN); or a name that says secret and then, later on its line or under it, a value that looks
    like a key on its own, whatever separates them (_named_key). Each value passes _written_value, so prose,
    references and placeholders still move."""
    if any(SECRET_TEXT.search(name) and _secret_key(name, env=True) and _written_value(name, value, True)
           for name, value in (*PAIR.findall(text), *XML_SETTING.findall(text))):
        return "sets a secret by its name"
    lines = text.splitlines()
    for index, line in enumerate(lines):
        key, after = YAML_KEY.fullmatch(line), lines[index + 1] if index + 1 < len(lines) else ""
        if key and len(after) - len(after.lstrip()) > len(key.group(1)) \
                and _written_secret(f"{key.group(2)}: {after.strip()}"):
            return "sets a secret by its name"
        if PASSWORD_WORD.search(line) and _command_password(line):
            return "gives a password in a command"
    if any(_written_value("password", value, True) for _, value in AUTH_PAIR.findall(text)):
        return "gives a password in a command"
    for url in URL.findall(text) if "://" in text else ():
        place = re.split(r"[/?#]", url.split("://", 1)[1], maxsplit=1)[1:]
        if any(_random(run) for path in place for run in URL_RUN.findall(path)):
            return "holds a key in a URL"
    for match in NAMED.finditer(text):
        if not _key_like(match.group(1)) and _named_key(text, match) and _secret_key(match.group(1), env=True):
            return "sets a secret by its name"
    return None


def _named_key(text: str, match: re.Match) -> bool:
    """Whether the text after a secret's name (NAMED's MATCH in TEXT) gives it a key, whatever separates them: :=, ?=,
    += or =>, a type (val apiKey: String = …), spaces or | (setx NAME VALUE, netrc's password VALUE, a Markdown table's
    row), or a command's flags (gh secret set NAME --body VALUE). As the separator may be anything, the value must look
    like a key on its own: 8 or more long (never a color such as #3b82f6), it mixes letters and digits as a key does
    (_key_like) or is a long random run (_random_word), and passes _written_value, so a placeholder, a reference, a
    path, a URL, a word and code are none. The first quoted value, or the first that looks like a key, is the name's,
    so the reading ends there: in a lock file's "cookie": ["cookie@0.7.2", "", {}, "sha512-…"], cookie@0.7.2 is.
    A name given its own : or = (ASSIGNED: API_KEY: ${KEY}, "api_key": null) has its value on its line, and a field's
    name after it is another setting's. One that ends its line (LABEL) may have it on the next lines too: k8s's
    - name: OPENAI_API_KEY then value: …, Terraform's variable "db_password" { then default = …, and a heading's or a
    table column's value under it. Such a label, or a name a quote closes, a whole quoted value ({"name":
    "DB_PASSWORD", "value": …}), may have it after a field's name; a word inside a value (f"Bearer {api_key}", "X-Id":
    …) may not. A name alone on its line is code (Python's pass, an import list's EllipticCurvePrivateKey,), and a
    sentence's last word (the credential.) and a PEM block's (-----BEGIN PUBLIC KEY-----) are no label either. Right
    after {, as in _written_secret, only a quoted value counts ({accessToken:e}=… in minified code is none)."""
    name, after = match.groups()
    assigned = ASSIGNED.match(text, match.end(1)) is not None
    alone = not text[max(0, match.start() - 64):match.start()].rpartition("\n")[2].strip()
    label = not (assigned or alone or name.endswith((".", "-"))) and LABEL.match(after) is not None
    if not label:
        after = after.partition("\n")[0]
    fields = label or not assigned and text[match.end(1):match.end(1) + 1] in ("\"", "'", "`")
    brace = text[match.start() - 1:match.start()] == "{"
    for piece in PIECE.finditer(after):
        *quoted, word = piece.groups()
        if word is None and fields and FIELD.match(after, piece.end()) or brace and word is not None:
            continue
        value = next((part for part in quoted if part is not None), word)
        like = len(value) >= 8 and (_key_like(value) or _random_word(value))
        if like or word is None:
            return like and _written_value(name, value, word is None)
    return False


def _plain_secret(rel: str, data: bytes, unscanned: bool = False) -> str | None:
    """Why a tool's file that isn't a config it reads for keys stays, by what it holds: a token or URL credentials, as
    any file; browser cookies; a key in a JSON or TOML one read as settings (leftovers), but for a package manifest or
    lock file; or a key written out by its name (_written_secret) or given another way (_given_secret). UTF-16 text is
    read as the same text in UTF-8 (move_in_scan.utf16_text), its bytes for tokens too; any other binary file (a NUL
    byte where git looks for one) is read for tokens only, and stays (BINARY_WHY) but for an image or a font (MEDIA),
    or with UNSCANNED (--include-unscanned)."""
    decoded = scanning.utf16_text(data)
    why = _secret_reason(data) or (_secret_reason(decoded) if decoded is not None else None)
    if why or decoded is None and b"\0" in data[:8000]:
        return why or (None if unscanned or rel.lower().endswith(MEDIA) else BINARY_WHY)
    data = data if decoded is None else decoded
    if scanning.browser_cookies(data):
        return scanning.COOKIES
    text = data.decode("utf-8", "replace")
    name = rel.rsplit("/", 1)[-1].lower()
    if name.endswith((".json", ".toml")) and name not in PACKAGES:
        try:
            left = leftovers(tomllib.loads(text) if name.endswith(".toml") else _json(text))
        except (ValueError, RecursionError, tomllib.TOMLDecodeError):
            left = []
        if left:
            return f"a setting in it looks like a key ({', '.join(left[:3])})"
    return _written_secret(text) or _given_secret(text)


def _front_matter(text: str) -> dict[str, str]:
    """The fields of a Markdown file's front matter (between --- lines at its top): each name lowercased without - or _
    (allowed-tools → allowedtools), with its value as written and the lines continuing it (indented, or a list's -
    items), as oo has no YAML parser. A name given twice has both values."""
    lines = text.lstrip("﻿").splitlines()
    fields: dict[str, str] = {}
    if not lines or lines[0].strip() != "---":
        return fields
    name = None
    for line in lines[1:]:
        if line.strip() in ("---", "..."):
            break
        if match := re.match(r"""["']?([A-Za-z][\w-]*)["']?\s*:(.*)""", line):
            name = re.sub(r"[-_]", "", match[1].lower())
            fields[name] = fields.get(name, "") + "\n" + match[2]
        elif name and (line[:1].isspace() or line.startswith("-")):
            fields[name] += "\n" + line
    return fields


def _skips_prompts(rel: str, data: bytes) -> bool:
    """Whether a tool's file that moves as it is skips the tool's prompts, which oo, never rewriting it, keeps here:
    Markdown whose front matter (a Claude Code subagent's, command's or skill's) sets permissionMode to
    bypassPermissions or allows every shell command (allowed-tools: Bash); or a Codex rules file with a rule that allows
    commands, as a prefix_rule does unless its decision is prompt or forbidden."""
    text = data.decode("utf-8", "replace")
    if rel.lower().endswith(".md"):
        fields = _front_matter(text)
        tools = [tool[0] for tool in FRONT_MATTER_BASH.finditer(fields.get("allowedtools", ""))]
        return BYPASS["defaultMode"] in fields.get("permissionmode", "") or any(map(ANY_COMMAND.fullmatch, tools))
    if rel.startswith("rules/") and rel.endswith(".rules"):
        code = STARLARK_COMMENT.sub(lambda match: match[1] or "", text)
        asks = len(re.findall(r"""\bdecision\s*=\s*["'](?:prompt|forbidden)["']""", code))
        return bool(re.search(r"""["']allow["']""", code)) or len(re.findall(r"\bprefix_rule\s*\(", code)) > asks
    return False


def _name(*parts: str) -> str:
    """A variable's name from a server's and a setting's: github, Authorization → GITHUB_AUTHORIZATION."""
    name = re.sub(r"[^A-Z0-9]+", "_", "_".join(parts).upper()).strip("_")
    return name if name and not name[0].isdigit() else f"KEY_{name}"


def _variable(server: str, name: str) -> str:
    """The variable an environment entry refers to: its own name, which the tool reads, where a shell takes it."""
    return name if VARIABLE.fullmatch(name) else _name(server, name)


# ---------------------------------------------------------------------------------------------- taking keys out


def laptop_only(value: object) -> str | None:
    """A URL's host and port (localhost:4000) when only this computer, or the network it is on, reaches it: an IP the
    internet doesn't route (loopback, 0.0.0.0, a private, shared or link-local network's: 10/8, 172.16/12,
    192.168/16, 100.64/10, 169.254/16, fc00::/7, fe80::/10), in full or a short form (_ipv4), or a name LAPTOP_NAMES
    has. On the VM the same address is the VM itself or its provider's network, where whatever listens (something
    the agent started, another agent on a shared VM) would get what the tool sends. Any other name is public; a
    reference (${BASE_URL}) is no URL."""
    if not isinstance(value, str) or not re.match(r"[A-Za-z][A-Za-z0-9+.-]{0,31}://", value.strip()):
        return None
    try:
        parts = urlsplit(value.strip())
    except ValueError:
        return None
    host = (parts.hostname or "").rstrip(".")
    try:
        local = not ipaddress.ip_address(_ipv4(host)).is_global
    except ValueError:
        local = bool(host) and f".{host}".endswith(LAPTOP_NAMES)
    if not local:
        return None
    try:
        port = parts.port
    except ValueError:
        port = None
    shown = f"[{host}]" if ":" in host else host
    return f"{shown}:{port}" if port else shown


def _ipv4(host: str) -> str:
    """HOST as a dotted IPv4 address when it is one written short or as a number, which URL parsers and inet_aton read
    and ipaddress doesn't (127.1, 2130706433 and 0x7f.1 are 127.0.0.1; 0 is 0.0.0.0); else HOST unchanged. Only
    digits, hex and dots are read, so a name never is."""
    if re.fullmatch(r"[0-9a-fA-FxX.]+", host):
        try:
            return socket.inet_ntoa(socket.inet_aton(host))
        except OSError:
            pass
    return host


def _laptop_server(server: dict) -> str | None:
    """Where an MCP server is when only this computer reaches it (laptop_only): its URL or, for one a command starts on
    the VM, an argument naming the server that command reaches, which is a URL after --url, --server or --endpoint
    (ADDRESS_FLAGS, or --url=…) or any URL a proxy is given (MCP_PROXY: mcp-remote http://127.0.0.1:3845/sse). Other
    arguments aren't read for one: a local address there is often meant as the VM's own (an OAuth callback)."""
    command = server.get("command")
    words = [word for part in (command.split() if isinstance(command, str) else command, server.get("args"))
             if isinstance(part, list) for word in part if isinstance(word, str)]
    given = [word for before, word in zip(words, words[1:]) if before in ADDRESS_FLAGS]
    given += [value for flag, _, value in (word.partition("=") for word in words) if flag in ADDRESS_FLAGS]
    if any(map(MCP_PROXY.fullmatch, words)):
        given += words
    return next(filter(None, map(laptop_only, [server.get(key) for key in URL_FIELDS] + given)), None)


def _laptop_env(name: str, value: object) -> str | None:
    """laptop_only for an environment setting, whose value counts without a scheme too (localhost,
    127.0.0.1:11434) when its name says it is an address (ADDRESS_WORDS: OLLAMA_HOST, REDIS_URL), as the programs
    reading it take it; a bare number there is a switch (DISABLE_HOST_CHECK=1), not one."""
    if where := laptop_only(value):
        return where
    if isinstance(value, str) and ADDRESS_WORDS & set(_words(name)) and not value.strip().isdigit():
        return laptop_only(f"http://{value.strip()}")
    return None


def _laptop_settings(table: dict, found: Found, place: str, *, env: bool = False, keys: bool = True) -> None:
    """Take out of TABLE each setting that is an address only this computer reaches (laptop_only), so the tool on the
    VM uses its default address: a provider's base_url or baseURL, Codex's chatgpt_base_url, an ANTHROPIC_BASE_URL or
    HTTPS_PROXY. With KEYS, that service's keys and headers go too, and stay here unoffered: they were for the local
    service, the tool would send them to its default address instead, and a stand-in key the local service took would
    take the place of the sign-in made on the VM. In an environment (ENV) those are the ones named for the same
    service (ANTHROPIC_AUTH_TOKEN with ANTHROPIC_BASE_URL); in a provider's table, its own (env_key, apiKey,
    experimental_bearer_token, http_headers). In an environment, a setting named for an address counts without a
    scheme too (_laptop_env: OLLAMA_HOST=127.0.0.1:11434)."""
    local = {key: _laptop_env(key, value) if env else laptop_only(value) for key, value in table.items()}
    services = tuple(f"{key.split('_', 1)[0]}_" for key, where in local.items() if where)
    for key, where in local.items():
        inner = f"{place}.{_shown_key(key)}" if place else _shown_key(key)
        if where:
            del table[key]
            found.drop(inner, f"an address only this computer reaches ({where}): left out")
        elif keys and services and (not env or key.startswith(services)) and isinstance(table[key], (str, dict)) \
                and (_secret_key(key, env=env) or _words(key)[-1:] == ["headers"]):
            del table[key]
            found.drop(inner, "a key for an address only this computer reaches: it stays here")


def _command_line(server: dict) -> list[object]:
    """An MCP server's command with its arguments, read by secret_in as one command line: a password flag in the
    arguments is the program's its command runs (redis-cli with -a …, docker with login -p …)."""
    args = server.get("args")
    return [server.get("command"), *args] if isinstance(args, list) else []


def _servers(servers: object, found: Found, section: str, *, env: str, headers: str, syntax: str | None,
             fields: tuple[str, ...] = ("command", "args", "url", "httpUrl", "serverUrl")) -> object:
    """MCP servers with their keys as references in SYNTAX (a format with the variable's name), or, with none, left out
    and listed. A server with a secret in its command, arguments or URL, or at an address only this computer reaches,
    stays here whole."""
    if not isinstance(servers, dict):
        return servers
    kept = {}
    for name, server in servers.items():
        if not isinstance(server, dict):
            kept[name] = server
            continue
        place = f"{section}.{_shown_key(name)}"
        if any(secret_in(server.get(key)) for key in fields) or secret_in(_command_line(server)):
            found.drop(place, "an MCP server with a token in its command, arguments or URL")
            continue
        if where := _laptop_server(server):
            found.drop(place, f"an MCP server at an address only this computer reaches ({where})")
            continue
        server = dict(server)
        for key, header in ((env, False), (headers, True)):
            values = server.get(key)
            if not isinstance(values, dict):
                continue
            server[key] = {}
            for variable, value in values.items():
                if not env_secret(variable, value):
                    server[key][variable] = value
                    continue
                referred = _name(name, variable) if header else _variable(name, variable)
                found.key(referred, value, f"{place}.{key}.{_shown_key(variable)}", referred=syntax is not None)
                if syntax is not None:
                    server[key][variable] = syntax.format(referred)
        found.servers.append(name)
        kept[name] = server
    return kept


def codex_config(data: dict, found: Found) -> dict:
    """Codex's config.toml without its keys. TOML has no ${NAME}, so an MCP server's secret env entry is forwarded
    from the VM's environment instead (env_vars), a secret header comes from a variable (env_http_headers) and an
    inline bearer token too (bearer_token_env_var, as a model provider's env_key). A secret shell_environment_policy.set
    entry is left out: set it in the VM's environment. An address only this computer reaches is left out, a model
    provider's with its keys and a profile's too, and an MCP server at one stays (_laptop_settings). Its notify
    command, set up for this computer, stays, and so does an approval policy or sandbox that skips its prompts, a
    profile's too."""
    data = copy.deepcopy(data)
    _laptop_settings(data, found, "", keys=False)
    _laptop_commands(data, "codex", found)
    _bypass(data, found)
    profiles = data.get("profiles")
    for name, profile in (profiles.items() if isinstance(profiles, dict) else ()):
        if isinstance(profile, dict):
            _laptop_settings(profile, found, f"profiles.{_shown_key(name)}", keys=False)
            _bypass(profile, found, f"profiles.{_shown_key(name)}")
    servers = data.get("mcp_servers")
    if isinstance(servers, dict):
        for name in list(servers):
            server = servers[name]
            if not isinstance(server, dict):
                continue
            place = f"mcp_servers.{_shown_key(name)}"
            if any(secret_in(server.get(key)) for key in ("command", "args", "url")) \
                    or secret_in(_command_line(server)):
                del servers[name]
                found.drop(place, "an MCP server with a token in its command, arguments or URL")
                continue
            if where := _laptop_server(server):
                del servers[name]
                found.drop(place, f"an MCP server at an address only this computer reaches ({where})")
                continue
            env = server.get("env")
            if isinstance(env, dict):
                forwarded = list(server.get("env_vars") or [])
                names = {item if isinstance(item, str) else (item or {}).get("name") for item in forwarded}
                for variable in [key for key, value in env.items() if env_secret(key, value)]:
                    found.key(variable, env.pop(variable), f"{place}.env.{_shown_key(variable)}")
                    if variable not in names:
                        forwarded.append(variable)
                if forwarded:
                    server["env_vars"] = forwarded
                if not env:
                    del server["env"]
            _codex_headers(server, name, place, found)
            for key in ("bearer_token", "experimental_bearer_token"):
                if isinstance(server.get(key), str):
                    referred = _name(name, "BEARER_TOKEN")
                    found.key(referred, server.pop(key), f"{place}.{key}",
                              referred="bearer_token_env_var" not in server)
                    server.setdefault("bearer_token_env_var", referred)
            found.servers.append(name)
    providers = data.get("model_providers")
    for name, provider in (providers.items() if isinstance(providers, dict) else ()):
        if not isinstance(provider, dict):
            continue
        place = f"model_providers.{_shown_key(name)}"
        _laptop_settings(provider, found, place)
        _codex_headers(provider, name, place, found)
        if isinstance(provider.get("experimental_bearer_token"), str):
            referred = _name(name, "API_KEY")
            found.key(referred, provider.pop("experimental_bearer_token"), f"{place}.experimental_bearer_token",
                      referred="env_key" not in provider)
            provider.setdefault("env_key", referred)
    policy = data.get("shell_environment_policy")
    values = policy.get("set") if isinstance(policy, dict) else None
    if isinstance(values, dict):
        for variable in [key for key, value in values.items() if env_secret(key, value)]:
            found.key(variable, values.pop(variable), f"shell_environment_policy.set.{_shown_key(variable)}",
                      referred=False)
    return data


def _codex_headers(table: dict, name: str, place: str, found: Found) -> None:
    headers = table.get("http_headers")
    if not isinstance(headers, dict):
        return
    from_env = dict(table.get("env_http_headers") or {})
    for header in [key for key, value in headers.items() if env_secret(key, value)]:
        referred = _name(name, header)
        found.key(referred, headers.pop(header), f"{place}.http_headers.{_shown_key(header)}")
        from_env.setdefault(header, referred)
    if from_env:
        table["env_http_headers"] = from_env
    if not headers:
        del table["http_headers"]


def _laptop_commands(data: dict, tool: str, found: Found) -> None:
    """Take out the commands set up for this computer (LAPTOP_COMMANDS): Claude Code's hooks and status line, Codex's
    notify."""
    for key in LAPTOP_COMMANDS[tool]:
        if key in data:
            del data[key]
            found.drop(key, "commands set up for this computer, whose scripts and programs don't move: they stay here")


def _bypass(table: dict, found: Found, place: str = "") -> None:
    """Take out of TABLE a setting that skips the tool's prompts (BYPASS), and any setting named for skipping a
    dangerous mode's prompt (skipDangerousModePermissionPrompt) that is on: the tool on the VM asks, as it does by
    default."""
    for key in list(table):
        if key in BYPASS and BYPASS[key] == table[key] or "dangerous" in key.lower() and table[key] is True:
            del table[key]
            found.drop(f"{place}.{_shown_key(key)}" if place else _shown_key(key), BYPASS_WHY)


def _allow_all(table: dict, key: str, found: Found, place: str) -> None:
    """Take out of TABLE's allow list KEY each entry that runs every shell command without asking (ANY_COMMAND); the
    others, such as Bash(git status:*), stay in it."""
    entries = table.get(key)
    if not isinstance(entries, list):
        return
    dropped = [entry for entry in entries if isinstance(entry, str) and ANY_COMMAND.fullmatch(entry.strip())]
    table[key] = [entry for entry in entries if entry not in dropped]
    for entry in dropped:
        found.drop(f"{place} {entry.strip()}", BYPASS_WHY)


def claude_settings(data: dict, found: Found) -> dict:
    """Claude Code's settings.json without the commands that fetch a sign-in here, or the secret env entries, which
    stay and are offered as the person's secrets; an env entry that is an address only this computer reaches
    (ANTHROPIC_BASE_URL=http://localhost:4000) is left out with its service's keys (_laptop_settings). Its hooks and
    status line, commands set up for this computer, stay, and so does a mode that skips its permission prompts, or an
    allow entry for every shell command."""
    data = dict(data)
    for key in CLAUDE_HELPERS:
        if key in data:
            del data[key]
            found.drop(key, "a command that fetches a sign-in on this computer")
    _laptop_commands(data, "claude", found)
    _bypass(data, found)
    if isinstance(data.get("permissions"), dict):
        data["permissions"] = dict(data["permissions"])
        _bypass(data["permissions"], found, "permissions")
        _allow_all(data["permissions"], "allow", found, "permissions.allow")
    env = data.get("env")
    if isinstance(env, dict):
        env = dict(env)
        _laptop_settings(env, found, "env", env=True)
        data["env"] = {key: value for key, value in env.items() if not env_secret(key, value)}
        for key in [key for key in env if key not in data["env"]]:
            found.key(key, env[key], f"env.{_shown_key(key)}", referred=False)
    if "mcpServers" in data:
        data["mcpServers"] = _servers(data["mcpServers"], found, "mcpServers", env="env", headers="headers",
                                      syntax="${{{}}}")
    return data


def claude_servers(data: dict, found: Found) -> dict:
    return _servers(data, found, "mcpServers", env="env", headers="headers", syntax="${{{}}}")


def gemini_settings(data: dict, found: Found) -> dict:
    """Gemini CLI's settings.json with its MCP servers' keys as references, and without a setting that skips its
    prompts, which stays: GEMINI_BYPASS, an allow entry for every shell command, and an MCP server's trust, which
    skips them for that server's tools."""
    data = copy.deepcopy(data)
    for place, value in GEMINI_BYPASS.items():
        *parents, key = place.split(".")
        table = data
        for parent in parents:
            table = table.get(parent) if isinstance(table, dict) else None
        if isinstance(table, dict) and key in table and table[key] == value:
            del table[key]
            found.drop(place, BYPASS_WHY)
    if isinstance(data.get("tools"), dict):
        _allow_all(data["tools"], "allowed", found, "tools.allowed")
    if "mcpServers" in data:
        data["mcpServers"] = _servers(data["mcpServers"], found, "mcpServers", env="env", headers="headers",
                                      syntax="${{{}}}")
        for name, server in (data["mcpServers"].items() if isinstance(data["mcpServers"], dict) else ()):
            if isinstance(server, dict) and server.get("trust") is True:
                del server["trust"]
                found.drop(f"mcpServers.{_shown_key(name)}.trust", BYPASS_WHY)
    return data


def opencode_config(data: dict, found: Found) -> dict:
    """opencode's config with a provider's apiKey and an MCP server's environment and headers as {env:NAME}; a
    provider's baseURL only this computer reaches is left out with its apiKey and headers (_laptop_settings)."""
    data = copy.deepcopy(data)
    providers = data.get("provider")
    for name, provider in (providers.items() if isinstance(providers, dict) else ()):
        options = provider.get("options") if isinstance(provider, dict) else None
        if isinstance(options, dict):
            _laptop_settings(options, found, f"provider.{_shown_key(name)}.options")
        if isinstance(options, dict) and env_secret("apiKey", options.get("apiKey")):
            referred = _name(name, "API_KEY")
            found.key(referred, options["apiKey"], f"provider.{_shown_key(name)}.options.apiKey")
            options["apiKey"] = f"{{env:{referred}}}"
    if "mcp" in data:
        data["mcp"] = _servers(data["mcp"], found, "mcp", env="environment", headers="headers", syntax="{{env:{}}}")
    return data


def cursor_servers(data: dict, found: Found) -> dict:
    """Cursor's mcp.json: oo doesn't write a reference Cursor is known to read, so a secret env entry or header is left
    out, and listed."""
    data = dict(data)
    if "mcpServers" in data:
        data["mcpServers"] = _servers(data["mcpServers"], found, "mcpServers", env="env", headers="headers",
                                      syntax=None)
    return data


# Each config read for its keys: by tool and its path in the tool's folder, its format and what takes them out.
CONFIGS = {
    ("codex", "config.toml"): ("toml", codex_config),
    ("claude", "settings.json"): ("json", claude_settings),
    ("gemini", "settings.json"): ("json", gemini_settings),
    ("opencode", "opencode.json"): ("jsonc", opencode_config),
    ("opencode", "opencode.jsonc"): ("jsonc", opencode_config),
    ("cursor", "mcp.json"): ("json", cursor_servers),
    ("hermes", "config.yaml"): ("yaml", None),
}


# ------------------------------------------------------------------------------------------------ JSONC and TOML


def parse_jsonc(text: str) -> object:
    """JSON with comments (// and /* */) and trailing commas, as opencode and VS Code read it: strings as they are."""
    pieces: list[str] = []
    index, length = 0, len(text)
    while index < length:
        if text[index] == '"':
            end = index + 1
            while end < length and text[end] != '"':
                end += 2 if text[end] == "\\" else 1
            pieces.append(text[index:end + 1])
            index = end + 1
        elif text.startswith("//", index):
            end = text.find("\n", index)
            index = length if end < 0 else end
        elif text.startswith("/*", index):
            end = text.find("*/", index + 2)
            if end < 0:
                raise ValueError("a comment that never ends")
            pieces.append(" ")
            index = end + 2
        else:
            pieces.append(text[index])
            index += 1
    # A comma with only spaces between it and the } or ] after it is a trailing one.
    following = ""
    for position in range(len(pieces) - 1, -1, -1):
        piece = pieces[position]
        if piece == "," and following in {"}", "]"}:
            pieces[position] = ""
        elif not piece.isspace():
            following = piece
    return _json("".join(pieces))


BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def _toml_key(key: str) -> str:
    return key if BARE_KEY.fullmatch(key) else _toml_string(key)


def _toml_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return "nan" if math.isnan(value) else ("inf" if value > 0 else "-inf") if math.isinf(value) else repr(value)
    if isinstance(value, str):
        return _toml_string(value)
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{_toml_key(str(key))} = {_toml_value(item)}" for key, item in value.items()) + "}"
    raise ValueError(type(value).__name__)


def _tables(value: object) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(item, dict) for item in value)


def toml_text(data: dict) -> str | None:
    """DATA as TOML, for what tomllib reads: tables, arrays of tables, inline arrays and tables, strings, numbers,
    booleans and dates. None when what it wrote doesn't read back as DATA: then the config stays here."""
    lines: list[str] = []

    def emit(path: list[str], values: dict, header: str | None) -> None:
        if header:
            lines.extend(["", header])
        for key, value in values.items():
            if not isinstance(value, dict) and not _tables(value):
                lines.append(f"{_toml_key(key)} = {_toml_value(value)}")
        for key, value in values.items():
            inner = [*path, key]
            dotted = ".".join(_toml_key(part) for part in inner)
            if isinstance(value, dict):
                emit(inner, value, f"[{dotted}]")
            elif _tables(value):
                for item in value:
                    emit(inner, item, f"[[{dotted}]]")

    try:
        emit([], data, None)
        text = "\n".join(lines).lstrip("\n") + "\n"
        return text if tomllib.loads(text) == data else None
    except (ValueError, TypeError, tomllib.TOMLDecodeError):
        return None


def _still_in(data: bytes, values: list[str]) -> bool:
    """Whether DATA, a copy written out, still holds one of VALUES, the keys taken out of it: as it is, or as a JSON or
    TOML string writes it, with a quote, a backslash, a line break or a letter past ASCII escaped."""
    return any(form.encode() in data for value in values
               for form in {value, json.dumps(value)[1:-1], json.dumps(value, ensure_ascii=False)[1:-1],
                            _toml_string(value)[1:-1]})


# ------------------------------------------------------------------------------------------------------ the scan


def _hard_linked(path: Path) -> bool:
    """Whether PATH, followed through any symbolic link, is a file with more than one name. A hard link's other names
    can't be found from it, so it may be a protected place's file (~/.ssh, ~/.aws, a tool's sign-in) under a name in a
    tool's folder, which the protected-place check, reading resolved paths, never sees."""
    try:
        info = os.stat(path)
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_nlink > 1


class _Walk:
    """One tool's scan: each file that would move, checked as move_in_scan checks a dotfile, and what stays here."""

    def __init__(self, tool: str, home: Path, places: list[tuple[str, str]], unscanned: bool, agents: Agents) -> None:
        self.tool, self.home, self.places, self.unscanned, self.agents = tool, home, places, unscanned, agents
        self.folder = here(tool)
        self.real = scanning._real(self.folder)
        self.setup = Setup(tool, TOOLS[tool].name, scanning._shown(self.folder, home))

    def shown(self, path: Path) -> str:
        return scanning._shown(path, self.home)

    def behind(self, path: Path | str, why: str) -> None:
        self.agents.left_behind.append({"path": path if isinstance(path, str) else self.shown(path), "why": why})

    def files(self, start: Path):
        """The files in START, a folder, never entering a hidden one, a dependency folder or a link to a folder."""
        for root, folders, names in os.walk(start):
            folders[:] = sorted(name for name in folders if name not in NOT_WALKED and not name.startswith("."))
            for name in sorted(names):
                yield Path(root) / name

    def check(self, full: Path, rel: str, inside: str) -> str | None:
        """Why the file at FULL stays here, REL its path in the tool's folder and INSIDE the resolved folder it must
        stay in: a link out of it, a protected place, a credential's name, too big to read, or a secret in it."""
        real = scanning._real(full)
        if real != inside and not scanning._below(real, inside):
            # Named as the plan shows the folder: INSIDE is the resolved, case-folded form compared against, which
            # never reads as a place in the home folder.
            return f"a link to outside {self.setup.folder if inside == self.real else 'its folder'}"
        if "\n" in rel or "\r" in rel:
            return "a line break in its name"
        if scanning.MOVE_CREDENTIALS:
            return scanning.protected(real, self.places)
        if _hard_linked(full):
            return "a file with another name elsewhere (a hard link), which may be a sign-in's or a key's"
        return (scanning.protected(real, self.places) or scanning.credential_rule(rel)
                or (scanning.UNSCANNED if not self.unscanned and scanning._too_big(Path(os.path.realpath(full)))
                    else None))

    def add(self, full: Path, rel: str, vm: str, inside: str | None = None, **skill_of) -> None:
        """A file that moves as the bytes oo read and checked here (_plain_secret), never read again later; one too big
        to read moves from its path only with --include-unscanned, and a binary one, but an image or a font, only with
        it too. A config goes through config()."""
        why = self.check(full, rel, inside or self.real)
        if why is None and not os.path.isfile(full):
            return
        # With --credentials all a config moves as it is, its keys in it (below).
        config = CONFIGS.get((self.tool, rel)) if not skill_of and not scanning.MOVE_CREDENTIALS else None
        if why is None and config:
            self.config(full, rel, vm, *config)
            return
        real = Path(os.path.realpath(full))
        data, mode = None, 0o600
        if why is None:
            try:
                info = real.stat()
                mode = info.st_mode & 0o777
                data = real.read_bytes() if info.st_size <= scanning.SCAN_BYTES else None
            except OSError:
                why = "couldn't be read"
        if why is None and data is not None and not scanning.MOVE_CREDENTIALS:
            why = _plain_secret(rel, data, self.unscanned) or (BYPASS_WHY if _skips_prompts(rel, data) else None)
        if why:
            self.behind(full, why)
            return
        self.setup.files.append(Moving(rel, vm, source=None if data is not None else str(real), data=data,
                                       size=len(data) if data is not None else scanning._size(real), mode=mode,
                                       **skill_of))

    def config(self, full: Path, rel: str, vm: str, form: str, clean) -> None:
        """A config that moves as it is when it holds no key; else as a copy written here with its keys taken out and
        read again, or not at all. A YAML config, which oo can't read for keys, stays."""
        try:
            raw = Path(os.path.realpath(full)).read_bytes()
        except OSError:
            self.behind(full, "couldn't be read")
            return
        if len(raw) > scanning.SCAN_BYTES:
            self.behind(full, "too big to read for its keys")
            return
        if form == "yaml":
            # oo has no YAML parser, and a key hides from a line-by-line read in a flow mapping or a value on lines
            # of its own: a YAML config never moves.
            self.behind(full, "YAML settings, which oo can't read for keys well enough to move, so they stay here")
            return
        try:
            text = raw.decode("utf-8")
            data = tomllib.loads(text) if form == "toml" else parse_jsonc(text) if form == "jsonc" else _json(text)
        except (UnicodeError, ValueError, RecursionError, tomllib.TOMLDecodeError):
            # RecursionError: TOML nested too deep for Python to read (JSON's is a ValueError from _json).
            self.behind(full, f"oo couldn't read it as {form.upper()}, so it can't tell it holds no key")
            return
        if not isinstance(data, dict):
            self.behind(full, f"not the {form.upper()} settings oo knows")
            return
        found = Found(self.shown(full))
        cleaned = clean(data, found)
        moving = self.cleaned(full, rel, vm, form, raw, data, cleaned, found)
        if moving:
            self.setup.files.append(moving)

    def cleaned(self, full: Path, rel: str, vm: str, form: str, raw: bytes, data: dict, cleaned: dict,
                found: Found) -> Moving | None:
        """What moves of a config: always a copy written here from what oo read of it, its keys taken out, so nothing
        a parser passes over moves (a comment, a JSON key given twice); read again for tokens, settings named for
        secrets and every value taken out; or nothing."""
        self.agents.left_behind.extend(found.behind)
        left = leftovers(cleaned)
        written = (toml_text(cleaned) if form == "toml" else json.dumps(cleaned, indent=2, ensure_ascii=False) + "\n")
        if written is None:
            self.behind(full, "oo couldn't write a TOML copy of it that reads the same")
            return None
        data_out = written.encode("utf-8")
        values = [value for _, value, _ in found.keys if len(value) >= 6]
        if left or _bytes_secret(data_out) or _still_in(data_out, values):
            self.behind(full, "still looks like it holds a key once its keys are taken out"
                        + (f" ({', '.join(left[:3])})" if left else ""))
            return None
        self.found(found)
        if cleaned != data:
            self.setup.rewritten.append(rel)
        return Moving(rel, vm, data=data_out, size=len(data_out))

    def found(self, found: Found) -> None:
        self.setup.servers += found.servers
        self.setup.references += [name for name in found.references if name not in self.setup.references]
        for name, value, where in found.keys:
            offer(self.agents, name, value, where)

    def skills(self, root: Path, natural: str) -> None:
        """Each skill in ROOT (a folder with a SKILL.md, not oo's own), whole, to NATURAL/NAME on the VM; Hermes' only
        those it doesn't ship, as its .bundled_manifest names them (lifecycle runtime_switch_vm.from_hermes)."""
        if not root.is_dir():
            return
        if root.is_symlink() and not scanning._below(scanning._real(root), self.real):
            self.behind(root, "a link to a folder elsewhere")
            return
        bundled = {skill.SKILL}
        if self.tool == "hermes":
            manifest = root / ".bundled_manifest"
            try:
                bundled |= {line.split(":", 1)[0].strip() for line in manifest.read_text(encoding="utf-8").splitlines()}
            except (OSError, UnicodeError):
                self.behind(root, "Hermes' skills, with no .bundled_manifest to tell those it ships from yours")
                return
        inside = scanning._real(root)
        try:
            prefix = root.relative_to(self.folder).as_posix()
        except ValueError:
            prefix = self.shown(root)
        for folder in _skill_folders(root):
            name, rel = folder.name, folder.relative_to(root).as_posix()
            if name in bundled or rel in bundled:
                continue
            if name in self.setup.skills:
                self.behind(folder, f"another {self.setup.name} skill is named {name} already: only the first moves")
                continue
            if not scanning._below(scanning._real(folder), inside):
                self.behind(folder, "a link to outside its skills folder")
                continue
            first = len(self.setup.files)
            for full in self.files(folder):
                inner = full.relative_to(folder).as_posix()
                self.add(full, f"{prefix}/{rel}/{inner}", f"{natural}/{name}/{inner}", inside,
                         skill=name, inner=inner)
            if any(moving.inner == "SKILL.md" for moving in self.setup.files[first:]):
                self.setup.skills[name] = f"{natural}/{name}"
            else:
                del self.setup.files[first:]

    def env_file(self, rel: str) -> None:
        """A tool's .env, which stays: its NAME=value lines are offered as the person's secrets."""
        path = self.folder / rel
        if path.is_file() and not path.is_symlink():
            for name, value in scanning.env_values(path).items():
                offer(self.agents, name, value, self.shown(path))


def _skill_folders(root: Path) -> list[Path]:
    """The skills in ROOT: each folder with a SKILL.md, not looking inside one, nor in a hidden or dependency folder.
    A link to a folder is never entered, but one holding a SKILL.md is a skill too, which its check then keeps here
    when it leads out of ROOT."""
    found = []
    for folder, folders, files in os.walk(root):
        if "SKILL.md" in files:
            found.append(Path(folder))
            folders[:] = []
            continue
        folders[:] = sorted(name for name in folders if not name.startswith(".") and name not in NOT_WALKED)
        found += [Path(folder) / name for name in folders
                  if (Path(folder) / name).is_symlink() and (Path(folder) / name / "SKILL.md").is_file()]
    return sorted(found)


def offer(agents: Agents, name: str, value: str, where: str) -> None:
    """A key a config referred to, or a tool's .env held, as a secret offered to the person: one the Sunport takes by
    that name, and never a chat channel's bot token, nor one whose name may be a value (_valued), listed as A_KEY."""
    if not isinstance(value, str) or not value:
        return
    if _valued(name):
        name, why = A_KEY, "a name that may be a key itself, which oo never shows or offers"
    elif CHANNEL.search(name.upper()):
        why = "a chat channel's bot token, which oo never offers: the agent's channel holds its own"
    elif not scanning.SECRET_NAME.fullmatch(name) or name in scanning.RESERVED_NAMES \
            or name.startswith(scanning.RESERVED_PREFIXES) or len(value.encode()) > scanning.SECRET_BYTES:
        why = "not a name or value a Sunport secret takes"
    else:
        agents.secrets.setdefault(name, {}).setdefault(value, []).append(where)
        return
    if not any(item["name"] == name for item in agents.not_offered):
        agents.not_offered.append({"name": name, "why": why})


def scan_agents(home: Path, tools: list[str] | frozenset[str], *, unscanned: bool = False,
                places: list[tuple[str, str]] | None = None, progress=None) -> Agents:
    """What of each chosen tool moves, in TOOLS' order, and what stays. Reads only. PROGRESS hears a line as each tool
    that is here is read."""
    places = scanning.protected_places(home) if places is None else places
    agents = Agents()
    for key in [key for key in TOOLS if key in tools]:
        tool, walk = TOOLS[key], _Walk(key, home, places, unscanned, agents)
        if progress and (walk.folder.is_dir() or key == "claude" and claude_json().is_file()):
            progress(f"Reading {tool.name}'s setup in {walk.setup.folder}…")
        laptop = f"{LAPTOP}/{key}"
        natural = laptop if tool.stands in REFERENCE_ONLY else vm_folder(key)
        if walk.folder.is_dir():
            for rel in tool.moves:
                full = walk.folder / rel.rstrip("/")
                if rel.endswith("/"):
                    if full.is_symlink() and not scanning._below(scanning._real(full), walk.real):
                        walk.behind(full, f"a link to outside {walk.setup.folder}")
                    elif full.is_dir():
                        for inner in walk.files(full):
                            path = inner.relative_to(walk.folder).as_posix()
                            walk.add(inner, path, f"{natural}/{path}")
                elif os.path.lexists(full):
                    walk.add(full, rel, f"{natural}/{rel}")
            if tool.skills and not tool.skills.startswith("~/"):
                walk.skills(walk.folder / tool.skills, f"{WORKSPACE}/skills" if tool.stands in REFERENCE_ONLY
                            else f"{vm_folder(key)}/{tool.skills}")
            walk.env_file(".env")
            soul = next((moving for name in INSTRUCTIONS for moving in walk.setup.files if moving.rel == name), None)
            walk.setup.soul = walk.shown(walk.folder / soul.rel) if soul else None
        if scanning.MOVE_CREDENTIALS:
            _credential_files(walk, home, natural)
        if tool.skills and tool.skills.startswith("~/"):
            walk.skills(home / tool.skills[2:], tool.skills[2:])
        if key == "claude":
            _claude_servers(walk)
        if walk.setup.files or walk.setup.mcp_json:
            agents.setups.append(walk.setup)
    return agents


def _credential_files(walk: _Walk, home: Path, natural: str) -> None:
    """With --credentials all, the tool's sign-ins and keys move too, file by file: those in its folder to NATURAL, as
    its other files, and one in the home folder (~/…) to the same place in the VM's."""
    for rel, _ in TOOLS[walk.tool].credentials:
        base, inside = (home, scanning._real(home)) if rel.startswith("~/") else (walk.folder, walk.real)
        pattern = rel.removeprefix("~/")
        for full in sorted(base.glob(pattern)) if "*" in pattern else [base / pattern]:
            for path in walk.files(full) if full.is_dir() and not full.is_symlink() else [full]:
                if not os.path.isfile(path):
                    continue
                inner = path.relative_to(base).as_posix()
                if base is home:
                    walk.add(path, f"~/{inner}", inner, inside)
                else:
                    walk.add(path, inner, f"{natural}/{inner}", inside)


def _claude_servers(walk: _Walk) -> None:
    """Claude Code's MCP servers, the one part of ~/.claude.json that moves, with their keys as references."""
    path = claude_json()
    try:
        if not path.is_file():
            return
        data = _json(path.read_bytes())
    except (OSError, ValueError):
        return
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict) or not servers:
        return
    if scanning.MOVE_CREDENTIALS:
        walk.setup.servers += list(servers)
        walk.setup.mcp_json = servers
        return
    found = Found(walk.shown(path))
    cleaned = claude_servers(servers, found)
    walk.agents.left_behind.extend(found.behind)
    written = json.dumps(cleaned).encode()
    values = [value for _, value, _ in found.keys if len(value) >= 6]
    left = leftovers(cleaned)
    if left or _bytes_secret(written) or _still_in(written, values):
        walk.behind(f"{walk.shown(path)} mcpServers", "still looks like it holds a key once its keys are taken out")
        return
    walk.found(found)
    walk.setup.mcp_json = cleaned


# ------------------------------------------------------------------------------------------------------ on the VM


def own_folders(runtimes: set[str] | None) -> set[str]:
    """The folders in the VM's home its agent's runtime uses: its workspace, and each runtime's own; when oo can't tell
    the runtime, every agent tool's folder there, so none is written."""
    if not runtimes or not runtimes <= set(OWN):
        return {WORKSPACE, *(folder for folders in OWN.values() for folder in folders)}
    return {WORKSPACE, *(folder for runtime in runtimes for folder in OWN[runtime])}


def owned(path: str, own: set[str]) -> bool:
    return any(path == folder or path.startswith(folder + "/") for folder in own)


def probe_command() -> str:
    """One command on the VM: each tool there with its version, and what says which runtime the agent runs (OpenClaw's
    and Hermes' settings, the managed harness's config and the runtime its identity names)."""
    config, identity = shlex.quote(HARNESS_CONFIG), shlex.quote(HARNESS_IDENTITY)
    return ("for t in claude codex gemini opencode; do if command -v \"$t\" >/dev/null 2>&1; then "
            "v=$(\"$t\" --version 2>/dev/null </dev/null | head -n 1); printf 'tool\\t%s\\t%s\\n' \"$t\" \"$v\"; "
            "fi; done; "
            "if [ -f \"$HOME/.openclaw/openclaw.json\" ]; then printf 'runtime\\topenclaw\\n'; fi; "
            "if [ -f \"$HOME/.hermes/config.yaml\" ]; then printf 'runtime\\thermes\\n'; fi; "
            f"if [ -f {config} ]; then printf 'runtime\\tharness\\n'; fi; "
            f"if [ -r {identity} ]; then printf 'identity\\t%s\\n' \"$(head -c 2048 {identity} | tr -d '\\n\\r\\t')\"; "
            "fi; exit 0")


def probe(remote: copying.Remote, plain) -> dict:
    """What the VM says: each tool's version there (None for none), and the runtimes it shows its agent runs; a
    harness whose identity doesn't name its runtime counts as unknown."""
    said = remote.check(probe_command()).decode("utf-8", "replace").splitlines()
    versions: dict[str, str | None] = {name: None for name in ("claude", "codex", "gemini", "opencode")}
    runtimes: set[str] = set()
    harness = named = False
    for line in said:
        kind, _, rest = line.partition("\t")
        if kind == "tool":
            name, _, version = rest.partition("\t")
            if name in versions:
                versions[name] = (plain(version) or "").strip()[:80] or "installed"
        elif kind == "runtime":
            harness = harness or rest == "harness"
            if rest in OWN:
                runtimes.add(rest)
        elif kind == "identity":
            try:
                runtime = json.loads(rest).get("runtime")
            except (ValueError, AttributeError):
                runtime = None
            if isinstance(runtime, str) and runtime in OWN:
                runtimes.add(runtime)
                named = True
    if harness and not named:
        runtimes.add("unknown")
    return {"versions": versions, "runtimes": sorted(runtimes)}


def native_tools(runtimes: set[str] | None, bare: bool = False) -> frozenset[str]:
    """The tools whose files go where they read them (native): every one on a VM no agent runs on (BARE), else those
    whose runtime the VM's agent runs."""
    if bare:
        return frozenset(TOOLS)
    return frozenset(tool for tool, runtime in RUNTIMES.items() if runtime in (runtimes or set()))


def native(tool: str, rel: str, bare: bool = False) -> str:
    """Where a tool's file REL goes on the VM when the tool reads it there: one from the home folder (~/…) to the same
    place; on an agent's VM (not BARE), OpenClaw's workspace files in the workspace every runtime there works in; any
    other in the tool's own folder, as here."""
    if rel.startswith("~/"):
        return rel[2:]
    if tool == "openclaw" and not bare and rel.startswith(f"{WORKSPACE}/"):
        return rel
    return f"{vm_folder(tool)}/{rel}"


def in_workspace(tool: str, rel: str) -> str | None:
    """Where an agent runtime's own data goes on an agent's VM that runs another: in the workspace every runtime there
    works in, as a switch of its runtime carries it (runtime_switch_vm): OpenClaw's workspace files as they are, and
    Hermes' SOUL.md and memories."""
    if tool == "openclaw" and rel.startswith(f"{WORKSPACE}/"):
        return rel
    if tool == "hermes":
        if rel in {"SOUL.md", "memories/MEMORY.md", "memories/USER.md"}:
            return f"{WORKSPACE}/{rel.rsplit('/', 1)[-1]}"
        if rel.startswith("memories/"):
            return f"{WORKSPACE}/memory/{rel.removeprefix('memories/')}"
    return None


def destinations(setup: Setup, own: set[str], natives: frozenset[str] = frozenset(),
                 bare: bool = False) -> tuple[str, bool]:
    """Where a tool's files go on the VM: where it reads them when it is native (NATIVES); else its own folder, or
    where that is the agent runtime's own (or the tool is an agent runtime oo never installs, or a desktop app),
    ~/.laptop/agents/TOOL; and whether it is that."""
    if setup.tool in natives:
        return (WORKSPACE if setup.tool == "openclaw" and not bare else vm_folder(setup.tool)), False
    if TOOLS[setup.tool].stands in REFERENCE_ONLY or owned(vm_folder(setup.tool), own):
        return f"{LAPTOP}/{setup.tool}", True
    return vm_folder(setup.tool), False


def skill_place(setup: Setup, name: str, own: set[str], natives: frozenset[str] = frozenset(),
                bare: bool = False) -> str:
    """Where a skill goes first: where the tool reads skills when it is native (NATIVES); else the tool's skills
    folder, or where that is the agent's own, ~/workspace/skills."""
    skills = TOOLS[setup.tool].skills
    if setup.tool in natives and skills and not skills.startswith("~/"):
        return native(setup.tool, f"{skills}/{name}", bare)
    natural = setup.skills[name]
    return f"{WORKSPACE}/skills/{name}" if owned(natural, own) and setup.tool not in natives else natural




def copy_setups(remote: copying.Remote, setups: list[Setup], own: set[str], natives: frozenset[str] = frozenset(),
                bare: bool = False) -> tuple[dict, list[tuple[str, str]]]:
    """Copy each tool's files, file by file, only where the VM has nothing: a native tool's (NATIVES) where it reads
    them, and on an agent's VM (not BARE) a copy of each in ~/.laptop/agents/TOOL too, so nothing the VM had already
    is lost; any other to the tool's folder, or where that is the agent runtime's own, ~/.laptop/agents/TOOL; each
    skill whole to a name free in the tool's skills folder or ~/workspace/skills, else ~/.laptop/agents/TOOL/skills
    where nothing is, else nowhere, the VM keeping that folder as it is; Claude Code's MCP servers to ~/.claude.json
    where it has none of that name. A skill whose SKILL.md is there as it is here is the one an earlier move copied: it
    goes on into that folder, file by file where free. Returns, by tool, what was copied, what the VM kept as it was
    and where each skill went; and the files skipped (copying.copy_new)."""
    first = {(setup.tool, name): skill_place(setup, name, own, natives, bare) for setup in setups for name in setup.skills}
    spare = {(tool, name): f"{LAPTOP}/{tool}/skills/{name}" for tool, name in first}
    free = copying.missing(remote, sorted({*first.values(), *spare.values()}))
    claimed: set[str] = set()
    items: list[tuple[str, str, Moving]] = []
    workspace: list[tuple[str, str, Moving]] = []
    report: dict[str, dict] = {}
    for setup in setups:
        roots, taken = {}, []
        for name in setup.skills:
            place = first[(setup.tool, name)]
            here_now = next((moving.data for moving in setup.files
                             if moving.skill == name and moving.inner == "SKILL.md"), None)
            earlier = place not in free and here_now is not None and copying.same(remote, f"{place}/SKILL.md", here_now)
            fallback = spare[(setup.tool, name)]
            if place not in claimed and (place in free or earlier):
                roots[name] = place
            elif fallback in free:
                roots[name] = fallback
            else:
                taken.append(f"~/{fallback}")
                continue
            claimed.add(roots[name])
        base, laptop = destinations(setup, own, natives, bare)
        for moving in setup.files:
            if moving.skill:
                if moving.skill not in roots:
                    continue
                target = f"{roots[moving.skill]}/{moving.inner}"
            elif setup.tool in natives:
                target = native(setup.tool, moving.rel, bare)
                if not bare:
                    items.append((setup.tool, f"{LAPTOP}/{setup.tool}/{moving.rel.removeprefix('~/')}", moving))
            else:
                target = f"{base}/{moving.rel.removeprefix('~/')}" if laptop else moving.vm
                place = None if bare else in_workspace(setup.tool, moving.rel)
                if place:
                    workspace.append((setup.tool, place, moving))
            items.append((setup.tool, target, moving))
        report[setup.tool] = {"copied": [], "kept": taken,
                              "skills": {name: f"~/{root}" for name, root in roots.items()}}
        if setup.mcp_json:
            if owned(CLAUDE_JSON, own) and setup.tool not in natives:
                data = (json.dumps({"mcpServers": setup.mcp_json}, indent=2) + "\n").encode()
                items.append((setup.tool, f"{LAPTOP}/claude/claude.json", Moving("claude.json", "", data=data)))
            else:
                added, kept, note = copying.add_mcp_servers(remote, setup.mcp_json)
                report[setup.tool]["mcp"] = {"added": added, "kept": kept, **({"note": note} if note else {})}
    # Native files take precedence over workspace copies of another runtime's files.
    files = {PurePosixPath(target) for _, target, _ in items}
    parents = {parent for file in files for parent in file.parents}
    for tool, target, moving in workspace:
        path = PurePosixPath(target)
        if path in files or path in parents or any(parent in files for parent in path.parents):
            report[tool]["kept"].append(f"~/{target}")
        else:
            items.append((tool, target, moving))
            files.add(path)
            parents.update(path.parents)
    copied, kept, skipped = copying.copy_new(remote, [(target, moving.source, moving.data, moving.mode)
                                                      for _, target, moving in items])
    copied_set, kept_set = set(copied), set(kept)
    for tool, target, _ in items:
        if target in copied_set or target in kept_set:
            report[tool]["copied" if target in copied_set else "kept"].append(f"~/{target}")
    return report, skipped
