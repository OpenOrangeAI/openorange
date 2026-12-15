"""What oo move-in finds on this computer: repos, dotfiles and runtimes, and what never moves. It only reads.

Nothing here writes or sends anything. git runs with GIT_OPTIONAL_LOCKS=0, so even git status leaves a repo's index
as it was, and starts no program a repo names: no hook, filter, signature check or fetch (run_git, _status).
Credentials never join a file list: a file named like one, anything under the home folder's credential places
(~/.ssh, ~/Library, oo's own folder and the like), an untracked file or dotfile holding what looks like a token, a
user name or password in a URL, or browser cookies, and one too big to read for them, stay behind and are listed.
The home folder itself is never a repo. A secret-looking file that git tracks, or tracked once, is also in the repo's
history, which moves with its .git: that is said, and the history is left as it is. A repo git-crypt or transcrypt
decrypts here stays unless the person asks for it, and one nobody decrypted here moves as its ciphertext; a key never
moves.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import datetime
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Callable
import unicodedata

from . import credentials
from . import ignore as ignores
from .errors import CliError

DEFAULT_ROOTS = ("~/code", "~/src", "~/dev", "~/projects", "~/Developer", "~/work", "~/repos")
# How deep under a root a repo may be: ~/code/team/project/service/repo.
DEPTH = 4
# More repos than this under the roots, and oo says first that reading them may take a while (and asks, at a terminal).
MANY_REPOS = 40
# Files up to this size are read for tokens. A bigger untracked file or dotfile stays unless --include-unscanned.
SCAN_BYTES = 1024 * 1024
# A tracked file moves with its history whatever it holds, so only its start is read, for the warning; never one
# whose extension says it is binary. Untracked files and dotfiles are read whole, up to SCAN_BYTES.
TRACKED_SCAN_BYTES = 64 * 1024
BINARY_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".icns", ".bmp", ".tif", ".tiff", ".psd", ".heic", ".avif",
    ".mp3", ".mp4", ".m4a", ".mov", ".wav", ".ogg", ".webm", ".flac", ".avi", ".mkv", ".woff", ".woff2", ".ttf",
    ".otf", ".eot", ".zip", ".gz", ".tgz", ".bz2", ".xz", ".zst", ".7z", ".rar", ".jar", ".war", ".exe", ".dll", ".so",
    ".dylib", ".a", ".o", ".class", ".pyc", ".wasm", ".pdf",
}
# Paths that look like tests': a repo's history warning names the others first.
TEST_FOLDERS = {"test", "tests", "__tests__", "fixtures", "spec", "testdata"}
TEST_NAMES = (".test.", "_test.", ".spec.")
# How many of a repo's tracked secret-looking files the plan names; --json lists them all.
SHOWN_HISTORY = 3
# Apple's own programs on a Mac, never offered for the machine setup: /usr/bin/python3 is the Xcode Command Line
# Tools' Python 3.9, whichever of them (or Xcode) answers it.
MACOS = sys.platform == "darwin"
APPLE_PROGRAMS = ("/usr/bin/", "/library/developer/commandlinetools/", "/applications/xcode.app/")
# Python's end of life by version (devguide.python.org/versions): after that month it is never offered, nor any
# version before 3.8.
PYTHON_END_OF_LIFE = {"3.8": "2024-10", "3.9": "2025-10", "3.10": "2026-10", "3.11": "2027-10", "3.12": "2028-10",
                      "3.13": "2029-10", "3.14": "2030-10"}
UNSCANNED = "not scanned: too big (--include-unscanned moves it)"
# How long the look through a repo's history for deleted secret files may take before it is passed over.
HISTORY_SECONDS = 10
# How many files git ignores, named as credentials, a repo lists as left behind (and reads a .env of) at most.
IGNORED_FILES = 100
# Folders a search for repos never enters, besides hidden ones: dependencies and the system's own.
NOT_SEARCHED = {"node_modules", "vendor", "Library", "Applications", "Pictures", "Movies", "Music"}
# The home folder's credential places: nothing under them moves, from a repo, a dotfile folder or a submodule.
HOME_CREDENTIALS = (
    (".ssh", "SSH keys"), (".aws", "AWS credentials"), (".config/gcloud", "Google Cloud credentials"),
    (".config/gh", "GitHub CLI sign-in"), (".config/op", "1Password CLI"), (".azure", "Azure credentials"),
    (".kube", "Kubernetes credentials"), (".docker/config.json", "Docker registry sign-ins"), (".npmrc", "npm token"),
    (".pypirc", "PyPI token"), (".netrc", "saved passwords"), (".git-credentials", "git passwords"),
    (".gnupg", "GPG keys"), ("Library", "browser data and keychains"),
)
# oo move-in --credentials all (move_in.run sets it): every credential and secret moves too, as it is, the home folder's
# credential places among the dotfiles; but oo's own sign-ins, the person's own login to the Sunport, macOS's Library,
# which no Linux VM reads, and ~/.ssh/authorized_keys, which says who may sign in to this computer, not to the VM.
MOVE_CREDENTIALS = False
OO_OWN = "oo's own sign-ins"
ALWAYS_PROTECTED = {OO_OWN, dict(HOME_CREDENTIALS)["Library"]}
CREDENTIAL_DOTFILES = tuple(rel for rel, _ in HOME_CREDENTIALS if rel != "Library")
NOT_MOVED = {".ssh/authorized_keys": "who may sign in to this computer, not the VM"}
# Dotfiles copied to the same place on the VM, only where it has none.
DOTFILES = (".editorconfig", ".vimrc", ".config/nvim", ".tmux.conf", ".inputrc", ".config/starship.toml")
# Shell startup files: copied to ~/.laptop/ on the VM for reference, never sourced there.
SHELL_FILES = (".zshrc", ".zprofile", ".zshenv", ".bashrc", ".bash_profile", ".profile", ".config/fish/config.fish")
# The .gitconfig keys that move, as git config --global on the VM: identity, aliases and the default branch.
GIT_KEYS = r"^(user\.name|user\.email|init\.defaultbranch|alias\..+)$"
# Tokens by their published shapes: AWS access keys, GitHub tokens, OpenAI- and Anthropic-style keys, Slack tokens,
# private keys, Groq, xAI, Tavily, Linear, Notion and Perplexity keys, Telegram bot tokens (their secret starts AA),
# JWTs, SendGrid keys, Google OAuth client secrets, Supabase tokens, Stripe webhook secrets (Svix's are base64), Slack
# app-level tokens and Figma tokens. Each is anchored so a word such as "risk-assessment-…" or "xai-grok-4" never reads
# as a key, and so a long run of letters and digits is read once. Each comes with the text every token of its shape
# holds: a file holding none of them is passed over without the expression, which reads about 10 MB a second.
TOKEN_SHAPES = (
    ((b"AKIA",), rb"(?<![A-Z0-9])AKIA[0-9A-Z]{16}(?![0-9A-Z])"),
    ((b"ghp_", b"gho_", b"ghu_", b"ghs_", b"ghr_"), rb"(?<![A-Za-z0-9])gh[pousr]_[A-Za-z0-9]{36}"),
    ((b"github_pat_",), rb"(?<![A-Za-z0-9])github_pat_[A-Za-z0-9_]{22,}"),
    ((b"sk-",), rb"(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_-]{20,}"),
    # Slack and Discord webhook URLs. A Slack one's secret holds a small letter: Slack's own example
    # (…/T00000000/B00000000/XXXXXXXXXXXXXXXXXXXXXXXX) is no token.
    ((b"hooks.slack.com/services/",),
     rb"(?<![A-Za-z0-9-])hooks\.slack\.com/services/[A-Z0-9]{6,}/[A-Z0-9]{6,}/(?=[A-Z0-9]*[a-z])[A-Za-z0-9]{16,}"),
    ((b"discord.com/api/webhooks/", b"discordapp.com/api/webhooks/"),
     rb"(?<![A-Za-z0-9-])discord(?:app)?\.com/api/webhooks/[0-9]{17,20}/[A-Za-z0-9_-]{60,}"),
    ((b"xox",), rb"(?<![A-Za-z0-9])xox[abposr]-[A-Za-z0-9-]{10,}"),
    ((b"-----BEGIN",), rb"-----BEGIN[A-Z ]* PRIVATE KEY(?: BLOCK)?-----"),
    ((b"PuTTY-User-Key-File-",), rb"PuTTY-User-Key-File-[0-9]+:"),
    ((b"AGE-SECRET-KEY-1",), rb"AGE-SECRET-KEY-1[0-9A-Z]{58}"),
    ((b"k_live_", b"k_test_"), rb"(?<![A-Za-z0-9])[sr]k_(?:live|test)_[A-Za-z0-9]{10,}"),
    ((b"glpat-",), rb"(?<![A-Za-z0-9])glpat-[A-Za-z0-9_-]{20,}"),
    ((b"npm_",), rb"(?<![A-Za-z0-9])npm_[A-Za-z0-9]{36}"),
    ((b"hf_",), rb"(?<![A-Za-z0-9])hf_[A-Za-z0-9]{30,}"),
    ((b"AIza",), rb"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{35}"),
    ((b"AWS_SECRET_ACCESS_KEY",), rb"AWS_SECRET_ACCESS_KEY\s*[=:]\s*['\"]?[A-Za-z0-9/+]{40}"),
    ((b"gsk_",), rb"(?<![A-Za-z0-9])gsk_[A-Za-z0-9]{20,}"),
    ((b"xai-",), rb"(?<![A-Za-z0-9_-])xai-[A-Za-z0-9]{20,}"),
    ((b"tvly-",), rb"(?<![A-Za-z0-9_-])tvly-(?:[a-z]+-)?[A-Za-z0-9]{20,}"),
    ((b"lin_api_", b"lin_oauth_"), rb"(?<![A-Za-z0-9])lin_(?:api|oauth)_[A-Za-z0-9]{20,}"),
    ((b"ntn_",), rb"(?<![A-Za-z0-9])ntn_[A-Za-z0-9]{20,}"),
    ((b"pplx-",), rb"(?<![A-Za-z0-9_-])pplx-[A-Za-z0-9]{20,}"),
    ((b":AA",), rb"(?<![0-9])[0-9]{8,10}:AA[A-Za-z0-9_-]{33}"),
    ((b"eyJ",), rb"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    # A PEM private key in base64, as a kubeconfig's client-key-data or a Kubernetes Secret's data holds one: each of
    # the headers encoded from its start (a certificate's, LS0tLS1CRUdJTiBDRVJU…, is none of them).
    ((b"LS0tLS1CRUdJTi",), rb"LS0tLS1CRUdJTi(?:BQUklWQVRFIEtFWS0tLS0t|BSU0EgUFJJVkFURSBLRVktLS0t"
                           rb"|BFQyBQUklWQVRFIEtFWS0tLS0t|BEU0EgUFJJVkFURSBLRVktLS0t|BPUEVOU1NIIFBSSVZBVEUgS0VZLS0t"
                           rb"|BFTkNSWVBURUQgUFJJVkFURSBLRVktLS0t|BQR1AgUFJJVkFURSBLRVkgQkxPQ0stLS0t)"),
    ((b"SG.",), rb"(?<![A-Za-z0-9])SG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}"),
    ((b"GOCSPX-",), rb"(?<![A-Za-z0-9])GOCSPX-[A-Za-z0-9_-]{28}"),
    ((b"sbp_",), rb"(?<![A-Za-z0-9])sbp_[0-9a-f]{40}"),
    ((b"whsec_",), rb"(?<![A-Za-z0-9])whsec_[A-Za-z0-9+/]{32,}"),
    ((b"xapp-",), rb"(?<![A-Za-z0-9])xapp-[0-9]-[A-Z0-9]{8,}-[0-9]{8,}-[A-Za-z0-9]{32,}"),
    ((b"figd_",), rb"(?<![A-Za-z0-9])figd_[A-Za-z0-9_-]{32,}"),
)
TOKEN = re.compile(b"|".join(shape for _, shape in TOKEN_SHAPES))
TOKEN_TEXTS = tuple(text for texts, _ in TOKEN_SHAPES for text in texts)
# A placeholder in a URL where a secret would be, the whole of it up to the @: ${PASSWORD}, $PASSWORD (a variable's
# name in capitals), {{token}}, <password>, a mask of asterisks, %(password)s, %s or %PASSWORD%. Anything else is a
# value, however it starts: *SEED, $ecret1 or a URL-encoded %40bc!…. A ${NAME:-default} whose default has both letters
# and digits may hold a key itself (${PW:-q8Zr2mXv7Lp4Nw9K}), so it is a value too.
PLACEHOLDER = (rb"(?!(?:\$\{[A-Za-z_][A-Za-z0-9_]*(?::-(?:[^}/\s@0-9]{0,16}|[^}/\s@A-Za-z]{0,16}))?\}"
               rb"|\$[A-Z_][A-Z0-9_]*|\{\{[A-Za-z_][A-Za-z0-9_.]*\}\}"
               rb"|<[A-Za-z_][A-Za-z0-9_-]*>|\*+|%\([A-Za-z_][A-Za-z0-9_]*\)s|%s|%[A-Za-z_][A-Za-z0-9_]*%)@)")
# A URL with a password in it, with a user name or none (Redis's redis://:password@host): postgres://user:password@
# host/…, not a placeholder.
URL_PASSWORD = re.compile(rb"://[^/\s:@]*:" + PLACEHOLDER + rb"[^/\s@]+@")
# A URL with any user name in it, with a password or without: an Azure DevOps token is the user name alone
# (https://TOKEN@dev.azure.com/…). An SSH URL's git@ names the account everyone uses, not a secret.
# A scheme starts where no scheme character comes before it and is at most 32 long: unanchored and uncapped, every
# position in a long run of letters and digits (a hex or base64 blob) scanned to the run's end for "://", so one
# 745 KB file took 483 s.
SCHEME = rb"(?<![A-Za-z0-9+.-])([A-Za-z][A-Za-z0-9+.-]{0,31})://"
URL_USERINFO = re.compile(SCHEME + rb"([^/\s@'\"<>]+)@")
# A URL with a user name alone, which may be a token, as files are read for: not a placeholder.
URL_USER = re.compile(SCHEME + PLACEHOLDER + rb"([^/\s:@'\"<>]+)@")
SSH_SCHEMES = {b"ssh", b"git+ssh", b"ssh+git"}
# A shell startup file's assignments: NAME=value anywhere on a line (export, alias bodies, one-off prefixes), fish's
# set -gx NAME value, csh's setenv NAME value and macOS's launchctl setenv NAME value. A value from $… or `…` is a
# reference, not a secret.
ASSIGNMENT = re.compile(rb"(?<![A-Za-z0-9_])([A-Za-z_][A-Za-z0-9_]*)=['\"]?([^\s'\"$`;&|)]*)"
                        rb"|^\s*(?:set(?:\s+-[A-Za-z]+)*|setenv)\s+([A-Za-z_][A-Za-z0-9_]*)\s+['\"]?([^\s'\"$`;&|)]*)"
                        rb"|(?<![A-Za-z0-9_-])launchctl\s+setenv\s+([A-Za-z_][A-Za-z0-9_]*)\s+['\"]?([^\s'\"$`;&|)]*)",
                        re.M)
# Names that say a value is a secret, wherever they are in a name.
SECRET_WORDS = ("TOKEN", "SECRET", "PASSWORD", "PASSWD", "CREDENTIAL", "PRIVATE_KEY", "ACCESS_KEY", "APIKEY", "API_KEY")
# Names of a place, not a secret, whatever else is in them: SSH_AUTH_SOCK, PASSWORD_STORE_DIR, KEYCHAIN_PATH.
PLACE_NAMES = ("_SOCK", "_SOCKET", "_PATH", "_DIR", "_HOME")
# What a name's last word ends in when it says a password, run together with what it is for or not (DB_PASS, DBPASS,
# SMTPPASS, requirepass, MYSQL_PWD), as auth says a credential (masterauth: secret_end); and the common words that only
# end so. In 29,753 repo, package and system files, the run-together names ending so that held no secret were most
# often bypass (954) and oauth (357), the sign-in scheme (noauth ends so too); askpass names a program that asks for
# one (GIT_ASKPASS=/usr/local/bin/…), and compass is the word.
PASSWORD_ENDS = ("pass", "pwd")
WORD_ENDS = ("bypass", "compass", "askpass", "oauth")
# A secrets file by its name: data or settings, never source code such as secrets.py.
SECRETS_FILE = re.compile(r".*secrets.*\.(?:ya?ml|json|env|toml|ini|txt|properties)")
# What a file git-crypt or transcrypt encrypts starts with while nobody decrypted it here: git-crypt's header, and
# transcrypt's base64 of openssl's "Salted__".
CIPHERTEXT = {"git-crypt": b"\0GITCRYPT\0", "transcrypt": b"U2FsdGVkX1"}
# Files that hold sign-ins by their name alone, wherever they are; token.pickle is Google's API quickstarts' sign-in.
CREDENTIAL_NAMES = {".npmrc", ".pypirc", ".netrc", "_netrc", ".git-credentials", "credentials", ".htpasswd", ".pgpass",
                    "token.pickle"}
# A browser profile's sign-ins: Chrome's (and Edge's, Brave's, a Puppeteer or Playwright profile's) cookies, saved
# passwords and form data in a profile folder (Default, Profile 1) or its Network folder, and Local State, which holds
# the key to them; Firefox's cookies, saved passwords and their key, by name alone.
BROWSER_PROFILE = "browser profile sign-ins"
PROFILE_FOLDER = re.compile(r"default|profile [0-9]+|guest profile")
PROFILE_FILES = {"cookies", "login data", "login data for account", "web data"}
BROWSER_FILES = {"local state", "cookies.sqlite", "logins.json", "key4.db"}
# Browser cookies sign in to every site they are for. A Netscape cookies.txt (curl's, wget's, a browser extension's
# export) starts with its header line, or has a cookie's line: seven fields between tabs, the domain (#HttpOnly_
# before it for an HttpOnly cookie), whether subdomains get it, its path, whether only HTTPS does, when it expires,
# its name and its value.
COOKIES = "browser cookies, a sign-in"
COOKIE_HEADER = re.compile(rb"\s*# (?:Netscape )?HTTP Cookie File")
COOKIE_LINE = re.compile(rb"^(?:#HttpOnly_)?[^\s#][^\t\n]*\t(?:TRUE|FALSE)\t[^\t\n]*\t(?:TRUE|FALSE)\t-?[0-9]+"
                         rb"\t[^\t\n]*\t", re.M)
# Folders in a .git that hold an encrypted repo's key: git-crypt's, and transcrypt's (crypt/, transcrypt*).
CRYPT_FOLDERS = {"git-crypt", "crypt"}
# A .gitattributes line that has git-crypt or transcrypt decrypt files in the work tree.
CRYPT_FILTER = re.compile(rb"(?<![A-Za-z0-9_-])filter\s*=\s*(git-crypt|crypt)(?![A-Za-z0-9_-])")
# The git config settings that hold or fetch a secret: an auth header git sends, a credential helper's settings
# (whose helper may keep the password inline) and transcrypt's password.
SECRET_CONFIG = re.compile(r"^(?:credential\..+|transcrypt\..+|http\.(?:.+\.)?extraheader)$")
# A .env line that is only a name and its value: NAME=value, or export NAME=value.
ENV_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")
# A secret's name as the Sunport takes it, without the runtime's own names.
SECRET_NAME = re.compile(r"[A-Z][A-Z0-9_]{0,127}")
RESERVED_PREFIXES = ("OPENORANGE_", "OPENCLAW_", "HERMES_", "LD_", "DYLD_", "BASH_FUNC_")
RESERVED_NAMES = {"PATH", "HOME", "USER", "LOGNAME", "SHELL", "PWD", "TERM", "LANG", "TMPDIR", "IFS", "BASH_ENV", "ENV",
                  "NODE_OPTIONS", "PYTHONPATH", "PYTHONHOME"}
SECRET_BYTES = 32 * 1024
# Homebrew formulae and the Debian packages that are the same tool; anything else is listed, never guessed.
BREW_DEBIAN = {
    "autoconf": "autoconf", "automake": "automake", "bat": "bat", "cmake": "cmake", "curl": "curl", "direnv": "direnv",
    "fd": "fd-find", "ffmpeg": "ffmpeg", "fzf": "fzf", "gh": "gh", "git": "git", "git-lfs": "git-lfs",
    "gnupg": "gnupg", "graphviz": "graphviz", "htop": "htop", "httpie": "httpie", "imagemagick": "imagemagick",
    "jq": "jq", "libtool": "libtool", "make": "make", "mysql-client": "default-mysql-client", "neovim": "neovim",
    "openssl@3": "openssl", "p7zip": "p7zip-full", "pkg-config": "pkg-config", "pkgconf": "pkgconf",
    "postgresql@14": "postgresql-client", "postgresql@15": "postgresql-client", "postgresql@16": "postgresql-client",
    "postgresql@17": "postgresql-client", "protobuf": "protobuf-compiler", "redis": "redis-tools",
    "ripgrep": "ripgrep", "shellcheck": "shellcheck", "sqlite": "sqlite3", "tmux": "tmux", "tree": "tree",
    "unzip": "unzip", "vim": "vim", "watch": "procps", "wget": "wget", "yq": "yq", "zsh": "zsh",
}
NODE_FORMULA = re.compile(r"node(?:@(\d{2}))?")
PYTHON_FORMULA = re.compile(r"python@(3\.\d{1,2})")


@dataclass
class Repo:
    """One git work tree and what of it moves: its files (and the empty folders its .git needs), relative to it."""
    path: Path
    name: str = ""
    files: list[str] = field(default_factory=list)
    size: int = 0
    uncommitted: int = 0
    excluded: list[dict] = field(default_factory=list)
    left_behind: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # Tracked files that look like they hold a secret, each with why: they are in the history that moves with .git.
    in_history: list[dict] = field(default_factory=list)
    # The simple NAME=value lines of its .env files, which stay behind: each name's values, each with the files that
    # hold it. The values are never shown.
    env: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    fingerprint: str = ""
    # "git-crypt" or "transcrypt" when its work tree is decrypted here.
    encryption: str | None = None
    # Git config files that stay behind for a secret, each rewritten without it, to write on the VM instead.
    rewrites: dict[str, bytes] = field(default_factory=dict)
    # OWNER/REPO for a repo cloned from GitHub on the VM (oo move-in --from-github): nothing of it is read here, and
    # its PATH is github.com/OWNER/REPO.
    github: str | None = None
    # For a PATH named that is no repo and holds none, a plain folder: where it goes, relative to the VM's home (its
    # path relative to home here, or laptop/ and its absolute path from outside home), which is its NAME too.
    place: str = ""
    # For a single file named as a PATH: its name in PATH, which is its folder here; PLACE is then the file's own.
    file: str = ""
    # Where --to puts it instead, relative to the VM's home (place_one).
    to: str = ""

    @property
    def destination(self) -> str:
        """Where it goes, relative to the VM's home: --to's place, else code/NAME for a repo, a plain folder's or a
        file's PLACE."""
        return self.to or self.place or f"code/{self.name}"

    def shown(self, rel: str) -> str:
        """A path in it as the plan shows it: NAME/REL, or a single file's NAME."""
        return self.name if self.file else f"{self.name}/{rel}"


@dataclass
class Dotfile:
    """A dotfile or folder that moves: PATH as shown here (~/…), DESTINATION relative to the VM's home, and each of its
    files as (its path here, its path on the VM)."""
    path: str
    destination: str
    how: str  # "copy": only where the VM has none; "reference": into ~/.laptop/; "git": git config --global
    files: list[tuple[str, str]] = field(default_factory=list)
    size: int = 0
    values: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class Scan:
    repos: list[Repo] = field(default_factory=list)
    dotfiles: list[Dotfile] = field(default_factory=list)
    left_behind: list[dict] = field(default_factory=list)
    excluded: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    in_history: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    runtimes: dict = field(default_factory=dict)
    searched: list[str] = field(default_factory=list)
    # The single files named that stay behind whole: they don't move, and their .env lines are offered as the repos'.
    stayed: list[Repo] = field(default_factory=list)
    # The agent tools' setups that move (move_in_agents.Setup), the keys their configs referred to (each name with its
    # values, each with where it was) and the names not offered.
    agents: list = field(default_factory=list)
    agent_secrets: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    agent_not_offered: list[dict] = field(default_factory=list)


def run_quiet(argv: list[str], *, cwd: Path | None = None, timeout: int = 120, data: bytes | None = None,
              environment: dict[str, str] | None = None) -> bytes | None:
    """A local program's output, given DATA on its input and ENVIRONMENT's variables besides this one's, or None when
    it isn't there or fails."""
    try:
        done = subprocess.run(argv, cwd=cwd, capture_output=True, timeout=timeout, check=False,
                              env={**os.environ, "LC_ALL": "C", **(environment or {})},
                              stdin=subprocess.DEVNULL if data is None else None, input=data)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def run_git(args: list[str], *, cwd: Path | None = None, timeout: int = 120, data: bytes | None = None) -> bytes | None:
    """git's output, as run_quiet gives it, from a git that starts no program a repo's settings name: no fsmonitor
    hook (an empty core.fsmonitor is off on every git), no signature check, and no fetch, so a partial clone never
    fetches what it lacks. GIT_NO_LAZY_FETCH refuses that fetch on git 2.44 and later. An older git ignores it, but
    starts no transport or remote helper either: GIT_ALLOW_PROTOCOL allows only one named "/", a name no helper or
    alias of that git can have (git-remote-/ could only be a folder), and help.autocorrect=0 runs no command git
    guesses at instead. Its PATH holds only this one's absolute folders (else the default ones): git looks for a
    program it starts in each, and a relative one, an empty one too, is a folder of the repo it reads. -c outranks
    every config file and reaches the git it starts. It never asks for anything or takes a lock. A filter its files
    select is the caller's to avoid (_status)."""
    folders = [folder for folder in os.environ.get("PATH", os.defpath).split(os.pathsep) if os.path.isabs(folder)]
    return run_quiet(["git", "-c", "core.fsmonitor=", "-c", "log.showSignature=false", "-c", "help.autocorrect=0",
                      *args], cwd=cwd, timeout=timeout, data=data,
                     environment={"GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1",
                                  "GIT_ALLOW_PROTOCOL": "/", "PATH": os.pathsep.join(folders) or os.defpath})


def local_version(argv: list[str]) -> str | None:
    """The first line a program prints about its version, from stdout or stderr; None when it isn't installed."""
    try:
        done = subprocess.run(argv, capture_output=True, timeout=10, check=False, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    text = (done.stdout or done.stderr or b"").decode("utf-8", "replace").strip()
    return text.splitlines()[0] if done.returncode == 0 and text else None


def credential_rule(rel: str) -> str | None:
    """Why a file at this path (its name, and the folder it is in) stays behind, or None: .env files (.env*, and *.env
    such as prod.env; not examples), keys, certificates and keystores, SSH keys, credential and service-account JSON,
    kubeconfigs, Docker's registry sign-ins, Terraform state and variables, browser network recordings (.har, with every
    header sent), browser cookies (cookies.txt, Playwright's storageState.json, *.storageState.json, and its auth.json
    or playwright/.auth/*.json), a browser profile's sign-ins (BROWSER_PROFILE), VPN profiles, password databases and
    secrets files of data or settings (never source code such as secrets.py)."""
    parts = rel.lower().split("/")
    lower = parts[-1]
    if lower.startswith(".env") and not re.search(r"example|sample|template", lower[4:]):
        return ".env file"
    if lower in CREDENTIAL_NAMES:
        return "credentials file"
    if lower.endswith((".pem", ".key", ".p12", ".pfx", ".keystore", ".jks", ".ppk")):
        return "key or certificate"
    # id_rsa, id_ed25519 and other SSH keys; a public key (id_rsa.pub) or a source file (id_map.py) has a dot.
    if lower.startswith("id_") and "." not in lower:
        return "SSH key"
    if fnmatch.fnmatchcase(lower, "*credentials*.json") or fnmatch.fnmatchcase(lower, "*service-account*.json"):
        return "credentials file"
    if lower in {"kubeconfig", "kubeconfig.yaml", "kubeconfig.yml"} or lower.endswith(".kubeconfig") \
            or lower == "config" and parts[-2:-1] == [".kube"]:
        return "Kubernetes credentials"
    if lower == "config.json" and parts[-2:-1] == [".docker"]:
        return "Docker registry sign-ins"
    if ".tfstate" in lower:
        return "Terraform state"
    if lower.endswith((".tfvars", ".tfvars.json")):
        return "Terraform variables"
    if lower.endswith(".har"):
        return "browser network recording"
    if lower in {"cookies.txt", "storagestate.json"} or lower.endswith(".storagestate.json") or "playwright" in parts \
            and lower.endswith(".json") and (lower == "auth.json" or parts[-2] == ".auth"):
        return COOKIES
    profile = parts[-3:-2] if parts[-2:-1] == ["network"] else parts[-2:-1]
    if lower in BROWSER_FILES or lower in PROFILE_FILES and profile and PROFILE_FOLDER.fullmatch(profile[0]):
        return BROWSER_PROFILE
    if lower.endswith(".ovpn"):
        return "VPN profile"
    if lower.endswith(".kdbx"):
        return "password database"
    if SECRETS_FILE.fullmatch(lower):
        return "secrets file"
    if lower.endswith(".env") and not re.search(r"example|sample|template", lower):
        return ".env file"
    return None


def secret_content(path: Path, *, tracked: bool = False) -> str | None:
    """Why a regular file up to SCAN_BYTES stays behind for what it holds: what looks like a token or a private key, a
    password in a URL, or a user name in one, which may be a token (_content_reason), in its bytes or, for UTF-16
    text, in the same text in UTF-8 (utf16_text); or browser cookies (browser_cookies); and, of an untracked file, a
    key written out or given any way an agent tool's plain file is read for one. None for anything else, a
    bigger file included: its caller decides about those. Of a TRACKED file, which moves with its history whatever it
    holds, only the first TRACKED_SCAN_BYTES are read, and nothing of a binary one (by its extension, or a NUL byte
    where git looks for one, but for UTF-16 text); any other file is read whole."""
    if tracked and path.suffix.lower() in BINARY_EXTENSIONS:
        return None
    try:
        if not path.is_file() or path.is_symlink() or path.stat().st_size > SCAN_BYTES:
            return None
        if tracked:
            with path.open("rb") as handle:
                data = handle.read(TRACKED_SCAN_BYTES)
        else:
            data = path.read_bytes()
    except OSError:
        return None
    text = utf16_text(data)
    if tracked and text is None and b"\0" in data[:8000]:
        return None
    if not tracked:
        # An untracked file or a dotfile gets every check an agent tool's plain file does: settings read from JSON
        # or TOML, a key written out by its name or given in a command, and browser cookies, besides tokens and URL
        # credentials (move_in_agents._plain_secret, which reads UTF-16 text too).
        from . import move_in_agents
        # A repo's or a dotfile folder's binary file is read for tokens and moves, as before: only an agent tool's
        # folder keeps its binary files here (the agent walk passes the person's --include-unscanned).
        return move_in_agents._plain_secret(path.name, data, unscanned=True)
    why = _content_reason(data) or (_content_reason(text) if text is not None else None)
    return why or (COOKIES if browser_cookies(text or data) else None)


def _content_reason(data: bytes) -> str | None:
    """Why bytes look like they hold a secret: a token or a private key, a password in a URL, or a user name in one."""
    if holds_token(data):
        return "looks like it holds a token"
    # Both URL checks need a URL: most files have none, and are passed over without them.
    if b"://" not in data:
        return None
    if URL_PASSWORD.search(data):
        return "holds a password in a URL"
    return "holds a user name or token in a URL" if url_userinfo(data, URL_USER) else None


def holds_token(data: bytes) -> bool:
    """Whether DATA holds what looks like a token: TOKEN finds one, read only where a text its shapes hold is."""
    return any(text in data for text in TOKEN_TEXTS) and TOKEN.search(data) is not None


def url_userinfo(data: bytes, pattern: re.Pattern = URL_USERINFO) -> bool:
    """Whether DATA has a URL with a user name or password in it (as PATTERN finds them), but for SSH's git@."""
    return any(not (match.group(1).lower() in SSH_SCHEMES and match.group(2) == b"git")
               for match in pattern.finditer(data))


def utf16_text(data: bytes) -> bytes | None:
    """UTF-16 text, as Windows editors and PowerShell write it, in UTF-8, to read as any text is: a file that starts
    with UTF-16's byte-order mark, or one with a NUL byte where git looks for one that decodes as UTF-16 without it,
    into text with at most one character in a hundred unprintable. None for any other file: UTF-8 text, or binary,
    whose bytes are all there is to read."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace").encode("utf-8")
    if b"\0" not in data[:8000]:
        return None
    for encoding in ("utf-16-le", "utf-16-be"):
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        start = text[:4000]
        if sum(not (char.isprintable() or char in "\t\n\r") for char in start) * 100 <= len(start):
            return text.encode("utf-8")
    return None


def browser_cookies(data: bytes) -> bool:
    """Whether DATA is browser cookies: a Netscape cookies.txt (COOKIE_HEADER, or a COOKIE_LINE), Playwright's
    storageState JSON (a list of cookies, and one of origins, whose localStorage it keeps too), or a JSON list of
    cookies, each with its name, value, domain and path, as an extension exports them."""
    if COOKIE_HEADER.match(data) or b"\t" in data and COOKIE_LINE.search(data):
        return True
    if b'"cookies"' not in data and b'"domain"' not in data:
        return False
    try:
        parsed = json.loads(data)
    except (ValueError, RecursionError):
        return False
    cookies = parsed.get("cookies") if isinstance(parsed, dict) else parsed
    return isinstance(cookies, list) and (
        isinstance(parsed, dict) and isinstance(parsed.get("origins"), list)
        or any(isinstance(cookie, dict) and {"name", "value", "domain", "path"} <= cookie.keys() for cookie in cookies))


def _too_big(path: Path) -> bool:
    try:
        return path.is_file() and not path.is_symlink() and path.stat().st_size > SCAN_BYTES
    except OSError:
        return False


def _real(path: Path | str) -> str:
    """A path as compared with a protected place: resolved, in one Unicode form and case, as macOS's disks match."""
    return unicodedata.normalize("NFC", os.path.realpath(path)).casefold()


def _below(real: str, place: str) -> bool:
    """Whether the resolved path REAL is in the folder PLACE, at any depth: PLACE, then a separator as this system's
    paths have it. That is a slash, and on Windows a backslash, which a slash also stands for there."""
    separators = (os.path.sep, os.path.altsep or os.path.sep)
    head = place.rstrip("".join(separators))
    return real.startswith(head) and real[len(head):len(head) + 1] in separators


def _laptop_place(path: Path) -> str:
    """Where PATH, outside the home folder, goes in the VM's home: under laptop/ by its full path (/srv/data to
    laptop/srv/data), with a Windows drive or share named as folders (D:\\data to laptop/D/data)."""
    top = [part for part in re.split(r"[\\/:]+", path.anchor) if part]
    return "/".join(["laptop", *top, *path.parts[1 if path.anchor else 0:]])


def _identity(path: Path) -> tuple[int, int] | str:
    """Which folder PATH is, however it is spelled: ~/code and ~/Code are one folder on a Mac's disk, and a link names
    another. Its device and inode; while it isn't there, its resolved path in one case."""
    try:
        info = os.stat(path)
    except OSError:
        return _real(path)
    return info.st_dev, info.st_ino


def protected_places(home: Path) -> list[tuple[str, str]]:
    """The home folder's credential places, oo's own folder and the agent tools' sign-ins (move_in_agents), resolved,
    each with what it holds."""
    from . import move_in_agents
    places = [(home / rel, why) for rel, why in HOME_CREDENTIALS]
    places += [(credentials.config_root(), OO_OWN), (home / ".config" / "oo-cli", OO_OWN)]
    places += move_in_agents.credential_places(home)
    return [(_real(place), why) for place, why in places]


def protected(real: str, places: list[tuple[str, str]]) -> str | None:
    """What a protected place holds, when the resolved path REAL is it or in it; None otherwise. With
    MOVE_CREDENTIALS, only oo's own sign-ins and macOS's Library are."""
    return next((why for place, why in places if (real == place or _below(real, place))
                 and (not MOVE_CREDENTIALS or why in ALWAYS_PROTECTED)), None)


def refuse_home(starts: list[Path], home: Path) -> None:
    """The home folder, or a folder it is in, is never a repo or a place to look: everything in it, keychains and
    cloud sign-ins with it, would be one repo's files."""
    home_real = _real(home)
    for start in starts:
        real = _real(start)
        if home_real == real or _below(home_real, real):
            shown = "your home folder" if home_real == real else f"{start}, a folder your home folder is in,"
            raise CliError("home_folder", f"oo move-in doesn't take {shown} as a repo or a place to look: everything "
                           "in it would move, keychains and sign-ins with it. Name the folders your code is in, such "
                           "as oo move-in ~/code, or --root ~/code.")


def excluded_by(rel: str, globs: list[str]) -> str | None:
    """The --exclude that matches a path in a repo: the path, its name, or a folder on the way to it."""
    parts = rel.split("/")
    candidates = [rel, parts[-1], *("/".join(parts[:index]) for index in range(1, len(parts)))]
    candidates += parts[:-1]
    return next((glob for glob in globs for candidate in candidates if fnmatch.fnmatchcase(candidate, glob)), None)


def find_repos(starts: list[Path], globs: list[str],
               places: list[tuple[str, str]] | None = None) -> tuple[list[Path], list[str], list[dict]]:
    """The git work trees at or under each folder, DEPTH deep, without entering hidden folders or a repo's own; notes
    on what was passed over, a repo in a credential place among them; and what stays here, each with why. A .git file
    is a linked worktree or a submodule: a folder given as one is noted, its own repo moves it; one found under it is
    a linked worktree beside its repo (a submodule is inside its repo, which is never entered), whose files and work
    nobody committed stay here, listed. Each repo is found once, however its path is spelled."""
    places = protected_places(Path.home()) if places is None else places
    found: list[Path] = []
    notes: list[str] = []
    behind: list[dict] = []
    seen: set[tuple[int, int] | str] = set()
    for start in starts:
        if not start.is_dir():
            continue
        stack = [(start, 0)]
        while stack:
            folder, depth = stack.pop()
            dot = folder / ".git"
            if dot.is_dir() and not dot.is_symlink():
                same = _identity(folder)
                if same in seen:
                    continue
                seen.add(same)
                place = protected(_real(folder), places)
                if place:
                    notes.append(f"{folder}: left out: it is in a place that never moves ({place})")
                elif any(fnmatch.fnmatchcase(candidate, glob) for glob in globs
                         # The whole path as it is spelled here, and with slashes: on Windows a glob may use
                         # either.
                         for candidate in (folder.name, str(folder), folder.as_posix())):
                    notes.append(f"{folder}: left out by --exclude")
                else:
                    found.append(folder)
                continue
            if dot.exists():
                if depth == 0:
                    notes.append(f"{folder}: a linked worktree or submodule; the repo it belongs to moves it")
                else:
                    repo = _worktree_repo(dot)
                    behind.append({"path": _shown(folder, Path.home()), "why": "a linked worktree"
                                   + (f" of {_shown(repo, Path.home())}" if repo else "")
                                   + ": its uncommitted work stays here (commit or push it)"})
                continue
            if depth >= DEPTH:
                continue
            try:
                children = sorted(entry.name for entry in os.scandir(folder) if entry.is_dir(follow_symlinks=False)
                                  and not entry.name.startswith(".") and entry.name not in NOT_SEARCHED)
            except OSError:
                continue
            stack.extend((folder / name, depth + 1) for name in reversed(children))
    return found, notes, behind


def _worktree_repo(dot: Path) -> Path | None:
    """The repo a .git file's gitdir line names: the folder holding the .git it is in (~/code/api for
    ~/code/api/.git/worktrees/feature), else that git folder itself; None when the file names none."""
    try:
        line = dot.read_text(encoding="utf-8", errors="replace").partition("\n")[0]
    except OSError:
        return None
    if not line.startswith("gitdir:"):
        return None
    gitdir = Path(os.path.normpath(dot.parent / line[len("gitdir:"):].strip()))
    return Path(*gitdir.parts[:gitdir.parts.index(".git")]) if ".git" in gitdir.parts else gitdir


def _listed(output: bytes | None) -> list[str]:
    return [item.decode("utf-8", "surrogateescape") for item in (output or b"").split(b"\0") if item]


# A work tree git lists (the repo's own or a submodule's), with the filter attribute of each of its tracked files that
# has one, by its path relative to the outermost repo; None when git couldn't say.
Tree = tuple[Path, dict[str, str] | None]


def _git_files(repo: Path, prefix: str = "") -> tuple[set[str], set[str], set[str], list[str], list[Tree]]:
    """What git lists in a work tree, as paths relative to the outermost repo: its tracked files, its untracked files
    that aren't ignored, the ignored files named as credentials (at most IGNORED_FILES, none inside a folder ignored
    whole, such as node_modules, which --directory lists as one entry and never enters), the submodules found
    among them (each listed inside, with its own .git file), and each work tree read, this one first. Without git
    here, its files as plain files (_plain_files)."""
    listed = run_git(["-C", str(repo), "ls-files", "-z", "--cached"])
    if listed is None and not prefix and run_git(["--version"]) is None:
        return _plain_files(repo)
    files = _listed(listed)
    tracked = {prefix + rel for rel in files}
    untracked = {prefix + rel for rel in _listed(run_git(["-C", str(repo), "ls-files", "-z", "--others",
                                                          "--exclude-standard"]))}
    ignored = set(sorted(prefix + rel for rel in _listed(run_git(
        ["-C", str(repo), "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory"]))
        if not rel.endswith("/") and credential_rule(rel))[:IGNORED_FILES])
    submodules, trees = [], [(repo, _filters(repo, files, prefix))]
    for rel in sorted(tracked):
        inner = repo / rel[len(prefix):]
        if inner.is_dir() and not inner.is_symlink() and (inner / ".git").is_file():
            submodules.append(rel)
            tracked.discard(rel)
            more_tracked, more_untracked, more_ignored, _, more_trees = _git_files(inner, rel + "/")
            tracked |= more_tracked | {rel + "/.git"}
            untracked |= more_untracked
            ignored |= more_ignored
            trees += more_trees
    return tracked, untracked, ignored, submodules, trees


def _filters(tree: Path, tracked: list[str], prefix: str) -> dict[str, str] | None:
    """The filter attribute of each of a work tree's TRACKED files that has one (git-crypt's, Git LFS's or any other),
    as git applies it there, by its path with PREFIX; None when git can't say. Reading it runs no filter."""
    listed = run_git(["-C", str(tree), "check-attr", "-z", "--stdin", "filter"],
                     data=b"".join(rel.encode("utf-8", "surrogateescape") + b"\0" for rel in tracked))
    if listed is None:
        return None
    fields = listed.decode("utf-8", "surrogateescape").split("\0")
    return {prefix + fields[index]: fields[index + 2] for index in range(0, len(fields) - 2, 3)
            if fields[index + 2] not in {"unspecified", "unset"}}


def _status(tree: Path, filters: dict[str, str] | None) -> list[str]:
    """git status's records (`XY path`) for a work tree, never a submodule's inside, which is a work tree of its own;
    none where any of its tracked files has a filter attribute (FILTERS), or git couldn't say. There status would run
    the filter of each such file whose stat changed: a program the repo names, or one that reads its settings (Git
    LFS's extensions) or files."""
    if filters != {}:
        return []
    return _listed(run_git(["-C", str(tree), "--no-optional-locks", "status", "--porcelain", "-z", "--no-renames",
                            "--ignore-submodules=dirty"]))


def _plain_files(folder: Path) -> tuple[set[str], set[str], set[str], list[str], list[Tree]]:
    """A folder's files as plain files, as _git_files gives a work tree's: all untracked, but for those its own
    .gitignore files and .git/info/exclude leave out, read as git reads them (ignores.walk); the ignored ones named as
    credentials too, at most IGNORED_FILES. No work tree git reads."""
    try:
        exclude = (folder / ".git" / "info" / "exclude").read_text("utf-8", "surrogateescape")
    except OSError:
        exclude = ""
    kept, left = ignores.walk(folder, exclude)
    return set(), set(kept), set(sorted(rel for rel in left if credential_rule(rel))[:IGNORED_FILES]), [], []


def _git_folder(repo: Path) -> list[str]:
    """Everything in a repo's .git: its files and links, and the folders git needs even when they are empty. Never
    git-lfs's scratch, .git/lfs/tmp, which each git command in a repo with LFS files may write anew: the VM needs none
    of it, and a scan that read it would find the repo changed at every rerun."""
    entries = []
    for root, folders, files in os.walk(repo / ".git"):
        rel = Path(root).relative_to(repo).as_posix()
        folders[:] = [name for name in folders if f"{rel}/{name}" != ".git/lfs/tmp"]
        links = [name for name in folders if (Path(root) / name).is_symlink()]
        if not files and not folders:
            entries.append(rel)
        entries += [f"{rel}/{name}" for name in [*sorted(files), *links]]
    return entries


def env_values(path: Path) -> dict[str, str]:
    """The simple NAME=value lines of a .env file that a Sunport secret can hold: a valid name not the runtime's own,
    one line, no shell expansion, at most SECRET_BYTES. Anything else in the file is passed over."""
    try:
        if path.stat().st_size > 64 * 1024:
            return {}
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return {}
    values = {}
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        match = ENV_LINE.match(line)
        if not match:
            continue
        name, value = match.groups()
        if value[:1] in {"'", '"'}:
            quote = value[0]
            if len(value) < 2 or not value.endswith(quote) or quote in value[1:-1] \
                    or quote == '"' and re.search(r"[$`\\]", value[1:-1]):
                continue
            value = value[1:-1]
        else:
            value = re.sub(r"\s+#.*$", "", value)
            if re.search(r"[\s$`'\"\\]", value):
                continue
        if (value and SECRET_NAME.fullmatch(name) and name not in RESERVED_NAMES
                and not name.startswith(RESERVED_PREFIXES) and len(value.encode()) <= SECRET_BYTES):
            values[name] = value
    return values


def scan_repo(path: Path, globs: list[str], *, unscanned: bool = False,
              places: list[tuple[str, str]] | None = None, listed: Callable[[int], None] | None = None,
              place: str = "", file: str = "") -> Repo:
    """One repo: the files that move, with their size; what --exclude, or being too big to read (unless UNSCANNED),
    left out; what stays behind and why; and whether git-crypt or transcrypt decrypts it here. LISTED hears how many
    files git lists, before they are read. With PLACE, a plain folder that goes there (Repo.place), read as plain files
    (_plain_files), with no git; with FILE too, only that file in PATH, a single file (Repo.file)."""
    places = protected_places(Path.home()) if places is None else places
    repo = Repo(path=path, name=place, place=place, file=file)
    tracked, untracked, ignored, submodules, trees = ((set(), {file}, set(), [], []) if file else _plain_files(path)
                                                      if place else _git_files(path))
    if listed:
        listed(len(tracked | untracked))
    repo.uncommitted = sum(len(_status(tree, filters)) for tree, filters in trees)
    digest = hashlib.sha256()
    real = _real(path)
    # The encryption a .gitattributes names: it counts only when its key is here, or its files are readable here.
    attributes = None

    def place_of(rel: str) -> str | None:
        # git lists no file beyond a link in a repo, so only a link itself resolves elsewhere.
        full = path / rel
        return protected(_real(full) if os.path.islink(full) else os.path.join(real, *_real_part(rel).split("/")),
                         places)

    def keep(rel: str) -> None:
        try:
            info = os.lstat(path / rel)
        except OSError:
            return
        repo.files.append(rel)
        if not os.path.isdir(path / rel) or os.path.islink(path / rel):
            repo.size += info.st_size
        digest.update(f"{rel}\0{info.st_size}\0{info.st_mtime_ns}\n".encode("utf-8", "surrogateescape"))

    def size_of(rel: str) -> int:
        try:
            return os.lstat(path / rel).st_size
        except OSError:
            return 0

    # Files git ignores never move. Those named as credentials are listed all the same: they stay behind, said, and a
    # .env's NAME=value lines are offered as secrets, as the most common .env is one .gitignore ignores.
    for rel in sorted(tracked | untracked | ignored):
        full = path / rel
        if not os.path.lexists(full) or full.is_dir() and not full.is_symlink():
            continue
        if "\n" in rel or "\r" in rel:
            repo.excluded.append({"path": rel, "rule": "a line break in its name", "size": size_of(rel)})
            continue
        glob = excluded_by(rel, globs)
        if glob:
            repo.excluded.append({"path": rel, "rule": f"--exclude {glob}", "size": size_of(rel)})
            continue
        why = place_of(rel) or (None if MOVE_CREDENTIALS else credential_rule(rel))
        if why:
            repo.left_behind.append({"path": rel, "why": why})
            if rel in tracked:
                repo.in_history.append({"path": rel, "why": why})
            if why == ".env file":
                for name, value in env_values(full).items():
                    repo.env.setdefault(name, {}).setdefault(value, []).append(rel)
            continue
        # With MOVE_CREDENTIALS, the ignored files named as credentials (.env and the like) move too.
        if rel in ignored and not MOVE_CREDENTIALS:
            continue
        if full.name == ".gitattributes":
            attributes = attributes or _crypt_filter(full)
        if rel in untracked and not unscanned and _too_big(full):
            repo.excluded.append({"path": rel, "rule": UNSCANNED, "size": size_of(rel)})
            continue
        why = None if MOVE_CREDENTIALS else secret_content(full, tracked=rel not in untracked)
        if why:
            if rel in untracked:
                repo.left_behind.append({"path": rel, "why": why})
                continue
            repo.in_history.append({"path": rel, "why": why})
        keep(rel)
    for rel in submodules:
        if not any(name.startswith(rel + "/") for name in repo.files):
            keep(rel)
    for rel in _git_folder(path):
        if rel.endswith(".lock"):
            repo.excluded.append({"path": rel, "rule": "a git lock file", "size": size_of(rel)})
            continue
        crypt = _crypt_folder(path, rel)
        if crypt:
            repo.encryption = repo.encryption or crypt
        entries = _config_entries(path / rel) if _is_config(path / rel) else None
        if entries:
            repo.encryption = repo.encryption or _crypt_config(entries)
        why = place_of(rel) or (None if MOVE_CREDENTIALS else f"{crypt}'s key" if crypt
                                else _git_secret(path / rel, rel, entries))
        if why:
            rewritten = _rewritten_config(entries) if entries else None
            if rewritten is not None:
                repo.rewrites[rel] = rewritten
            repo.left_behind.append({"path": rel, "why": why})
            repo.warnings.append(f"{rel} stays behind: {why}." + (
                " oo writes it on the VM without that" if rewritten is not None
                else " On the VM, add the remote again without it: git remote add origin URL" if entries is not None
                else ""))
            continue
        keep(rel)
    if attributes and not repo.encryption and _decrypted(path, trees, attributes):
        repo.encryption = attributes
    # A secret-looking file committed once and deleted since is still in the history: its name says so, quickly.
    deleted = None if place else run_git(["-C", str(path), "log", "--all", "--no-renames", "--diff-filter=D",
                                          "--name-only", "--format=", "-z"], timeout=HISTORY_SECONDS)
    for rel in sorted(set(_listed(deleted)) - tracked):
        why = credential_rule(rel)
        if why:
            repo.warnings.append(f"{rel} ({why}) was committed and deleted since: it is still in the history that "
                                 "moves with the repo's .git")
    repo.fingerprint = digest.hexdigest()
    return repo


def _real_part(rel: str) -> str:
    return unicodedata.normalize("NFC", rel).casefold()


def _crypt_filter(path: Path) -> str | None:
    """git-crypt or transcrypt, when a .gitattributes has either decrypt files in the work tree."""
    try:
        found = CRYPT_FILTER.search(path.read_bytes()[:SCAN_BYTES])
    except OSError:
        return None
    return None if found is None else "git-crypt" if found.group(1) == b"git-crypt" else "transcrypt"


def _decrypted(repo: Path, trees: list[Tree], tool: str) -> bool:
    """Whether a tracked file its work tree's attributes (TREES, _git_files) have TOOL (git-crypt or transcrypt)
    encrypt is readable here rather than its ciphertext; also when git couldn't say for a work tree, or read none. A
    repo nobody decrypted here moves, its encrypted files as they are."""
    readings = [filters for _, filters in trees]
    if not readings or None in readings:
        return True
    name, header = "git-crypt" if tool == "git-crypt" else "crypt", CIPHERTEXT[tool]
    for rel in (rel for filters in readings for rel, value in filters.items() if value == name):
        full = repo / rel
        try:
            if not full.is_file() or full.is_symlink() or full.stat().st_size == 0:
                continue
            with full.open("rb") as handle:
                if handle.read(len(header)) != header:
                    return True
        except OSError:
            continue
    return False


def _crypt_folder(repo: Path, rel: str) -> str | None:
    """git-crypt or transcrypt, when REL in a repo's .git is one of their key folders, or in one: git-crypt/, crypt/ or
    transcrypt* in a git folder (the repo's own, or a submodule's in .git/modules, each with its HEAD)."""
    parts = rel.split("/")
    for index in range(1, len(parts)):
        part = parts[index]
        if (part in CRYPT_FOLDERS or part.startswith("transcrypt")) and repo.joinpath(*parts[:index], "HEAD").is_file():
            return "git-crypt" if part == "git-crypt" else "transcrypt"
    return None


def _crypt_config(entries: list[tuple[str, str | None]]) -> str | None:
    keys = [key for key, _ in entries]
    if any(key.startswith(("transcrypt.", "filter.crypt.")) for key in keys):
        return "transcrypt"
    return "git-crypt" if any(key.startswith("filter.git-crypt.") for key in keys) else None


def _is_config(full: Path) -> bool:
    """Whether a file in .git is a git folder's config: the repo's, a submodule's or a linked worktree's."""
    return full.name in {"config", "config.worktree"} and (full.parent / "HEAD").is_file()


def _config_entries(full: Path) -> list[tuple[str, str | None]] | None:
    """A git config file's settings as git reads them, each key with its value (None for a bare boolean); None when git
    can't read it."""
    listed = run_git(["config", "--file", str(full), "--list", "-z"], timeout=30)
    if listed is None:
        return None
    entries = []
    for item in _listed(listed):
        key, newline, value = item.partition("\n")
        entries.append((key, value if newline else None))
    return entries


def _git_secret(full: Path, rel: str, entries: list[tuple[str, str | None]] | None) -> str | None:
    """Why a file in .git stays behind for what it holds, or None: any but its objects and index, up to SCAN_BYTES. A
    token, a URL with a user name or password, or in a config a setting that holds or fetches a secret (ENTRIES, as
    git reads them; a config git can't read stays too)."""
    parts = rel.split("/")
    if "objects" in parts[:-1] or rel == ".git/index" or rel.endswith((".pack", ".idx", ".rev")):
        return None
    try:
        if not full.is_file() or full.is_symlink() or full.stat().st_size > SCAN_BYTES:
            return None
        data = full.read_bytes()
    except OSError:
        return None
    config = _is_config(full)
    if holds_token(data) or url_userinfo(data) or config and (
            entries is None or any(SECRET_CONFIG.match(key) for key, _ in entries)):
        return "a URL or setting in it holds a password or token" if config else "holds what looks like a password or token"
    return None


# URL_USERINFO's pattern, for the text of a git config's values.
_URL_USERINFO_TEXT = re.compile(URL_USERINFO.pattern.decode())


def _rewritten_config(entries: list[tuple[str, str | None]]) -> bytes | None:
    """A git config of ENTRIES without what makes it secret: credential.*, transcrypt.* and auth header settings left
    out, and each URL's user name and password taken out of it, written by git itself. None when git can't write it,
    or what it wrote still looks secret."""
    def plain(match: re.Match) -> str:
        ssh_git = match.group(1).lower() in {"ssh", "git+ssh", "ssh+git"} and match.group(2) == "git"
        return match.group(0) if ssh_git else f"{match.group(1)}://"

    with tempfile.TemporaryDirectory(prefix="oo-move-in-") as work:
        copy = Path(work, "config")
        copy.touch()
        for key, value in entries:
            if SECRET_CONFIG.match(key) or url_userinfo(key.encode("utf-8", "surrogateescape")):
                continue
            value = "true" if value is None else _URL_USERINFO_TEXT.sub(plain, value)
            if run_git(["config", "--file", str(copy), "--add", key, value], timeout=30) is None:
                return None
        data = copy.read_bytes()
    return None if TOKEN.search(data) or url_userinfo(data) else data


def looks_like_test(rel: str) -> bool:
    """Whether a path in a repo looks like a test's: in a test or fixtures folder, or named like a test file."""
    parts = rel.lower().split("/")
    return bool(TEST_FOLDERS.intersection(parts[:-1])) or any(mark in parts[-1] for mark in TEST_NAMES)


def history_warning(repo: Repo) -> str:
    """One line for a repo's tracked files that look like they hold a secret, which are in the history that moves with
    its .git: how many, and up to SHOWN_HISTORY by name, those outside tests first. --json lists them all."""
    if len(repo.in_history) == 1:
        item = repo.in_history[0]
        return f"{repo.name}/{item['path']} ({item['why']}) is in git history; it moves with the repo's .git"
    paths = sorted((item["path"] for item in repo.in_history), key=lambda rel: (looks_like_test(rel), rel))
    more = len(paths) - SHOWN_HISTORY
    mostly = ", mostly tests," if sum(map(looks_like_test, paths)) * 2 > len(paths) else ""
    return (f"{repo.name}: {len(paths):,} tracked files{mostly} look like they hold a key, a token or a URL password: "
            + ", ".join(paths[:SHOWN_HISTORY]) + (f" and {more:,} more" if more > 0 else "")
            + "; they're already in git history, so they move with its .git" + (". --json lists them all" if more > 0
                                                                                  else ""))


def place_one(repos: list[Repo], to: str | None) -> None:
    """--to DIR, relative to the VM's home: the one repo, folder or file that moves goes there. A repo's folder right
    under ~/code is its name, as --into NAME gives it; any other place is its own, which its fingerprint holds, so a
    move without --to later copies it to its usual place."""
    if not to:
        return
    moving = [repo for repo in repos if repo.files or not repo.file]
    if len(moving) != 1:
        raise CliError("invalid_arguments",
                       f"--to puts one PATH somewhere else, and {len(moving)} would move: give one.")
    if not moving[0].place and to.startswith("code/") and "/" not in to.removeprefix("code/"):
        moving[0].name = to.removeprefix("code/")
    else:
        moving[0].to, moving[0].fingerprint = to, f"{moving[0].fingerprint} to {to}"


def name_repos(repos: list[Repo]) -> None:
    """Each repo's folder under ~/code on the VM: its own name, or with its parent's when two share one."""
    taken: set[str] = set()
    for repo in sorted(repos, key=lambda repo: str(repo.path)):
        base = re.sub(r"[^A-Za-z0-9._-]+", "-", repo.path.name).strip("-.") or "repo"
        for candidate in (base, f"{re.sub(r'[^A-Za-z0-9._-]+', '-', repo.path.parent.name).strip('-.')}-{base}",
                          *(f"{base}-{number}" for number in range(2, 1000))):
            if candidate and candidate not in taken:
                repo.name = candidate
                taken.add(candidate)
                break


def scan_dotfiles(home: Path, *, unscanned: bool = False,
                  places: list[tuple[str, str]] | None = None) -> tuple[list[Dotfile], list[dict]]:
    """The allowlisted dotfiles there are, and what of them stays behind, even in a folder that moves: a file in a
    credential place, named like a credential, holding what looks like a token or a password in a URL, or too big to
    read (unless UNSCANNED); a shell startup file holding any secret; and a dotfile that is a link, as stow and other
    dotfile managers make one, which oo doesn't follow (it names what the link is to)."""
    places = protected_places(home) if places is None else places
    moving: list[Dotfile] = []
    behind: list[dict] = []

    def why_behind(full: Path, rel: str) -> str | None:
        if MOVE_CREDENTIALS:
            return protected(_real(full), places) or NOT_MOVED.get(rel)
        return (protected(_real(full), places) or credential_rule(rel)
                or (UNSCANNED if not unscanned and _too_big(full) else secret_content(full)))

    def checked(rel: str) -> bool:
        why = why_behind(home / rel, rel)
        if why:
            behind.append({"path": f"~/{rel}", "why": why})
        return why is None

    def linked(rel: str) -> bool:
        # A link, listed as staying, never passed over without a word: oo doesn't follow it.
        full = home / rel
        if not full.is_symlink():
            return False
        target = Path(os.path.normpath(full.parent / os.readlink(full)))
        behind.append({"path": f"~/{rel}", "why": f"a link oo doesn't follow, to {_shown(target, home)}"})
        return True

    for rel in DOTFILES:
        full = home / rel
        if linked(rel):
            continue
        if full.is_dir():
            files = []
            for root, folders, names in os.walk(full):
                folders[:] = sorted(name for name in folders if name != ".git")
                for name in sorted(names):
                    inner = (Path(root) / name).relative_to(home).as_posix()
                    if checked(inner):
                        files.append((str(home / inner), inner))
            if files:
                moving.append(Dotfile(f"~/{rel}", rel, "copy", files, sum(_size(Path(source)) for source, _ in files)))
        elif full.is_file() and checked(rel):
            moving.append(Dotfile(f"~/{rel}", rel, "copy", [(str(full), rel)], _size(full)))
    # With MOVE_CREDENTIALS, the credential places' files, each where the VM has none: its ~/.ssh and the like are there
    # already, with files of their own. A socket or other special file (~/.gnupg's agent) is no file to copy.
    for rel in CREDENTIAL_DOTFILES if MOVE_CREDENTIALS else ():
        full = home / rel
        if linked(rel):
            continue
        found = [full] if full.is_file() else sorted(Path(root) / name for root, _, names in os.walk(full)
                                                    for name in names) if full.is_dir() else []
        for path in found:
            inner = path.relative_to(home).as_posix()
            if path.is_file() and not path.is_symlink() and checked(inner):
                moving.append(Dotfile(f"~/{inner}", inner, "copy", [(str(path), inner)], _size(path)))
    ignore = _global_ignore(home)
    if ignore is not None:
        shown = _shown(ignore, home)
        why = why_behind(ignore, ignore.name)
        if why is None:
            moving.append(Dotfile(shown, ".config/git/ignore", "copy", [(str(ignore), ".config/git/ignore")],
                                  _size(ignore)))
        else:
            behind.append({"path": shown, "why": why})
    for rel in SHELL_FILES:
        full = home / rel
        if linked(rel) or not full.is_file():
            continue
        why = None if MOVE_CREDENTIALS else _shell_secret(full)
        if why:
            behind.append({"path": f"~/{rel}", "why": why})
        elif checked(rel):
            destination = ".laptop/" + full.name
            moving.append(Dotfile(f"~/{rel}", destination, "reference", [(str(full), destination)], _size(full)))
    values = []
    raw = run_git(["config", "--global", "-z", "--get-regexp", GIT_KEYS], cwd=home)
    for item in _listed(raw):
        key, _, value = item.partition("\n")
        if not MOVE_CREDENTIALS and (TOKEN.search(value.encode()) or url_userinfo(value.encode())):
            behind.append({"path": f"~/.gitconfig {key}", "why": "looks like it holds a token or a password"})
        elif value:
            values.append((key, value))
    if values:
        moving.insert(0, Dotfile("~/.gitconfig", ".gitconfig", "git", [], 0, values))
    return moving, behind


def secret_end(word: str, *, auth: bool = True) -> bool:
    """Whether a name's last WORD, whatever its case, ends in pass or pwd, or with AUTH in auth, run together or not
    (DBPASS, requirepass, MYSQL_PWD, masterauth), as a password's or a credential's name does, but for a common word
    that only ends so (WORD_ENDS: bypass, compass, askpass, oauth). move_in_agents._secret_key reads a setting's name
    by it too."""
    word = word.lower()
    return word.endswith((*PASSWORD_ENDS, "auth") if auth else PASSWORD_ENDS) and not word.endswith(WORD_ENDS)


def secret_name(name: str, value: bytes) -> bool:
    """Whether NAME=VALUE in a shell startup file sets a secret by its name, whatever the name's case: a TOKEN, SECRET,
    PASSWORD or CREDENTIAL name; PASS, PW or AUTH as a word, AUTHORIZ… or a last word ending in PASS, PWD or AUTH
    (secret_end: DBPASS, MYSQL_PWD, masterauth); or one ending in PAT (a personal access token: GITHUB_PAT, PAT), with a
    value of 8 or more, or any KEY name with one of 16 or more; never a place's name (SSH_AUTH_SOCK, *_PATH, *_DIR,
    *_HOME), whose value is still read for tokens, nor an AUTHOR or OAUTH one (OAUTH_REDIRECT_URL)."""
    upper = name.upper()
    if upper.endswith(PLACE_NAMES):
        return False
    words = upper.split("_")
    if len(value) >= 8 and (any(word in upper for word in SECRET_WORDS) or upper.endswith("PAT")
                            or any(word in {"PASS", "PW", "AUTH"} or word.startswith("AUTHORIZ") for word in words)
                            or secret_end(words[-1])):
        return True
    return "KEY" in upper and len(value) >= 16


def _shell_secret(path: Path) -> str | None:
    """Why a shell startup file stays behind, or None: it sets a secret by its name, has a URL with a user name or a
    password, or what looks like a token; or oo can't read all of it to tell. It would only be for reference there."""
    try:
        if path.stat().st_size > SCAN_BYTES:
            return "not scanned: too big"
        data = path.read_bytes()
    except OSError:
        return "couldn't be read"
    for match in ASSIGNMENT.finditer(data):
        name, value = next((match.group(index), match.group(index + 1)) for index in (1, 3, 5) if match.group(index))
        if secret_name(name.decode("ascii"), value):
            return "sets a secret by its name"
    if url_userinfo(data):
        return "holds a user name or password in a URL"
    return "looks like it holds a token" if TOKEN.search(data) else None


def _global_ignore(home: Path) -> Path | None:
    """The global gitignore: core.excludesFile, else git's own default, ~/.config/git/ignore."""
    configured = (run_git(["config", "--global", "--get", "core.excludesFile"], cwd=home) or b"").strip()
    path = Path(os.path.expanduser(configured.decode("utf-8", "replace"))) if configured else home / ".config/git/ignore"
    if configured and not path.is_absolute():
        path = home / path
    return path if path.is_file() else None


def _size(path: Path) -> int:
    try:
        return path.lstat().st_size
    except OSError:
        return 0


def _shown(path: Path, home: Path) -> str:
    """PATH as the plan shows it: under HOME as ~/…, as it is spelled or, when either is reached through a link, as
    both resolve (macOS's /var is /private/var, and git names a repo by its resolved path; some Linux homes are
    /home → /data/home); else whole."""
    for inside, top in ((path, home), (Path(os.path.realpath(path)), Path(os.path.realpath(home)))):
        try:
            return "~/" + inside.relative_to(top).as_posix()
        except ValueError:
            continue
    return str(path)


def home_left_behind(home: Path) -> list[dict]:
    """The credential places in the home folder that are there, oo's own sign-ins and the agent tools' sign-ins: none
    of them moves."""
    from . import move_in_agents
    found = [{"path": f"~/{rel}", "why": why} for rel, why in HOME_CREDENTIALS
             if (home / rel).exists() and not (MOVE_CREDENTIALS and rel in CREDENTIAL_DOTFILES)]
    config = credentials.config_root()
    if config.exists():
        found.append({"path": _shown(config, home), "why": OO_OWN})
    return found + ([] if MOVE_CREDENTIALS else move_in_agents.credentials_left_behind(home))


def _pinned(repo: Path) -> dict[str, str]:
    """The Node major and Python minor a repo pins: .nvmrc, .node-version, .python-version, .tool-versions."""
    pins: dict[str, str] = {}

    def read(name: str) -> str:
        try:
            return (repo / name).read_text(encoding="utf-8")[:4096]
        except (OSError, UnicodeError):
            return ""

    for name in (".nvmrc", ".node-version"):
        match = re.match(r"\s*v?(\d{2})(?:\.|\s|$)", read(name))
        if match:
            pins["node"] = match.group(1)
    match = re.match(r"\s*(3\.\d{1,2})(?:\.|\s|$)", read(".python-version"))
    if match:
        pins["python"] = match.group(1)
    for line in read(".tool-versions").splitlines():
        tool, _, version = line.strip().partition(" ")
        if tool in {"nodejs", "node"} and (match := re.match(r"\s*v?(\d{2})(?:\.|$)", version.strip())):
            pins.setdefault("node", match.group(1))
        if tool == "python" and (match := re.match(r"\s*(3\.\d{1,2})(?:\.|$)", version.strip())):
            pins.setdefault("python", match.group(1))
    return pins


def local_program(name: str) -> str | None:
    """The first NAME on PATH that is the person's own: on a Mac never Apple's (APPLE_PROGRAMS), however a link names
    it, such as /usr/bin/python3, the Command Line Tools' Python 3.9. None when there is none."""
    for folder in os.environ.get("PATH", os.defpath).split(os.pathsep):
        candidate = os.path.join(folder, name)
        if not os.path.isabs(folder) or not os.path.isfile(candidate) or not os.access(candidate, os.X_OK):
            continue
        if not (MACOS and _real(candidate).startswith(APPLE_PROGRAMS)):
            return candidate
    return None


def end_of_life(version: str, today: datetime.date | None = None) -> bool:
    """Whether Python VERSION (3.N) is past its end of life on TODAY (PYTHON_END_OF_LIFE); one newer than the list
    isn't."""
    if int(version.split(".")[1]) < 8:
        return True
    return (today or datetime.date.today()).strftime("%Y-%m") > PYTHON_END_OF_LIFE.get(version, "9999-12")


def _version(name: str, pattern: str) -> str | None:
    program = local_program(name)
    found = re.match(pattern, (local_version([program, "--version"]) if program else None) or "")
    return found.group(1) if found else None


def scan_runtimes(repos: list[Repo]) -> dict:
    """Node's major and Python's minor version for the machine setup. Node: this computer's own, else the one most
    repos pin, else Homebrew's. Python: the one most repos pin, else this computer's own (Homebrew's, pyenv's, uv's or
    asdf's on PATH, never Apple's), else Homebrew's; never one past its end of life, which is listed instead. Go and
    Rust as reported; Homebrew's top-level formulae as Debian packages where the map knows them; and the global npm
    and uv tools, listed to reinstall by hand."""
    found: dict = {"node": None, "python": None, "wanted": {}, "endOfLife": {}, "go": None, "rust": None,
                   "packages": [], "unmapped": [], "global": {}}
    pins: dict[str, dict[str, list[str]]] = {"node": {}, "python": {}}
    for repo in repos:
        for name, version in _pinned(repo.path).items():
            pins[name].setdefault(version, []).append(repo.name)
    node = _version("node", r"v?(\d{2})\.")
    python = _version("python3", r"Python (3\.\d{1,2})\.")
    brewed = _brew_leaves()
    hinted = {}
    for formula in brewed:
        if (match := NODE_FORMULA.fullmatch(formula)) and match.group(1):
            hinted.setdefault("node", match.group(1))
        elif match := PYTHON_FORMULA.fullmatch(formula):
            hinted.setdefault("python", match.group(1))
        elif formula in BREW_DEBIAN:
            if BREW_DEBIAN[formula] not in found["packages"]:
                found["packages"].append(BREW_DEBIAN[formula])
        elif not NODE_FORMULA.fullmatch(formula):
            found["unmapped"].append(formula)
    def most(pinned: dict[str, list[str]]) -> str | None:
        return max(pinned.items(), key=lambda item: (len(item[1]), item[0]))[0] if pinned else None

    found["node"] = node or most(pins["node"]) or hinted.get("node")
    supported = {version: names for version, names in pins["python"].items() if not end_of_life(version)}
    candidates = [most(supported), python, hinted.get("python")]
    found["python"] = next((version for version in candidates if version and not end_of_life(version)), None)
    old = {version for version in [*pins["python"], *candidates] if version and end_of_life(version)}
    if old:
        found["endOfLife"]["python"] = sorted(old, key=lambda version: int(version.split(".")[1]))
    for name in ("node", "python"):
        found["wanted"][name] = {version: names for version, names in pins[name].items() if version != found[name]}
    go = re.search(r"go(\d+\.\d+(?:\.\d+)?)", local_version(["go", "version"]) or "")
    rust = re.search(r"rustc (\d+\.\d+\.\d+)", local_version(["rustc", "--version"]) or "")
    found["go"], found["rust"] = go.group(1) if go else None, rust.group(1) if rust else None
    npm = run_quiet(["npm", "ls", "-g", "--depth=0", "--json"], timeout=30)
    try:
        listed = sorted(set((json.loads(npm or b"{}").get("dependencies") or {})) - {"npm", "corepack"})
    except (ValueError, AttributeError):
        listed = []
    uv = [line.split()[0] for line in (run_quiet(["uv", "tool", "list"], timeout=30) or b"").decode("utf-8", "replace")
          .splitlines() if line.strip() and not line.startswith(("-", " "))]
    found["global"] = {key: value for key, value in (("npm", listed), ("uv", uv)) if value}
    return found


def _brew_leaves() -> list[str]:
    return [line.strip() for line in (run_quiet(["brew", "leaves"], timeout=60) or b"").decode("utf-8", "replace")
            .splitlines() if line.strip()]


def starts(paths: list[str], roots: list[str]) -> list[Path]:
    """Where to look: the PATHs given, else the --root folders, else the usual places people keep code; each folder
    once, however it is spelled (~/code and ~/Code are one folder on a Mac's disk)."""
    chosen, seen = [], set()
    for path in paths or roots or list(DEFAULT_ROOTS):
        start = Path(os.path.expanduser(path)).absolute()
        same = _identity(start)
        if same not in seen:
            seen.add(same)
            chosen.append(start)
    return chosen


def scan(paths: list[str], roots: list[str], globs: list[str], *, repos: bool = True, dotfiles: bool = True,
         agents: frozenset[str] | None = None, unscanned: bool = False, encrypted: bool = False,
         to: str | None = None, progress: Callable[[str], None] | None = None,
         many: Callable[[int], None] | None = None) -> Scan:
    """Everything oo move-in offers from this computer, read without changing anything. AGENTS names the agent tools
    whose setups move (move_in_agents), None none; UNSCANNED moves untracked files too big to read for tokens;
    ENCRYPTED moves repos git-crypt or transcrypt decrypts here, never their key; TO is where the one repo, folder or
    file found goes (place_one). PROGRESS hears a line as each repo, and each agent tool here, is read, and MANY how
    many repos there are first, when more than MANY_REPOS: it may stop the scan."""
    from . import move_in_agents
    home = Path.home()
    places = protected_places(home)
    result = Scan(left_behind=home_left_behind(home))
    worktrees: list[dict] = []
    if repos:
        chosen = starts(paths, roots)
        refuse_home(chosen, home)
        result.searched = [_shown(place, home) for place in chosen]
        found, result.notes, worktrees = find_repos(chosen, globs, places)
        if many and len(found) > MANY_REPOS:
            many(len(found))
        for index, path in enumerate(found, 1):
            heading = f"Scanning {index}/{len(found)} {path.name}"
            repo = scan_repo(path, globs, unscanned=unscanned, places=places, listed=None if progress is None else (
                lambda count, heading=heading: progress(f"{heading} ({count:,} files)…")))
            if repo.encryption and not encrypted:
                result.notes.append(f"{path}: left out: {repo.encryption} decrypts its files here, so they would move "
                                    "readable; --include-encrypted moves it, never its key")
            else:
                result.repos.append(repo)
        name_repos(result.repos)
        # A PATH named that is no repo and holds none moves as a plain folder: a repo --exclude or a credential place
        # passes over counts as one; a linked worktree, which stays here listed and which the walk never enters,
        # doesn't. But not one in a credential place, or in a repo (its ignore rules and its VM folder are the repo's).
        # A file named, never a link, moves as itself, by the same rules.
        for start in chosen if paths else []:
            single = start.is_file() and not start.is_symlink()
            if single or start.is_dir() and not os.path.lexists(start / ".git") and not find_repos([start], [], [])[0]:
                shown, why = _shown(start, home), protected(_real(start), places)
                inside = next((parent for parent in start.parents if parent != home and parent not in home.parents
                               and os.path.lexists(parent / ".git")), None)
                if why or inside:
                    result.notes.append(f"{start}: left out: " + (f"it is in a place that never moves ({why})" if why
                                        else f"it is in the repo {inside}; name that repo to move it"))
                    continue
                folder = scan_repo(start.parent if single else start, globs, unscanned=unscanned, places=places,
                                   place=shown[2:] if shown.startswith("~/") else _laptop_place(start),
                                   file=start.name if single else "")
                folder.name = shown
                result.repos.append(folder)
        place_one(result.repos, to)
        for repo in result.repos:
            result.left_behind += [{**item, "path": repo.shown(item["path"])} for item in repo.left_behind]
            result.excluded += [{**item, "path": repo.shown(item["path"])} for item in repo.excluded]
            result.in_history += [{**item, "path": repo.shown(item["path"])} for item in repo.in_history]
            result.warnings += [history_warning(repo)] if repo.in_history else []
            result.warnings += [f"{repo.name}/{warning}" for warning in repo.warnings]
            if repo.encryption:
                result.warnings.append(f"{repo.name} moves decrypted, as --include-encrypted asks: {repo.encryption}'s "
                                       + ("key moves too (--credentials all)" if MOVE_CREDENTIALS else "key stays here"))
        result.stayed = [repo for repo in result.repos if repo.file and not repo.files]
        result.repos = [repo for repo in result.repos if not (repo.file and not repo.files)]
        if run_git(["--version"]) is None:
            result.notes.append("git isn't installed here, so each repo moves as plain files, without what its "
                                ".gitignore files leave out")
    if dotfiles:
        result.dotfiles, behind = scan_dotfiles(home, unscanned=unscanned, places=places)
        result.left_behind += behind
    if agents is not None:
        found = move_in_agents.scan_agents(home, agents, unscanned=unscanned, places=places, progress=progress)
        result.agents, result.agent_secrets, result.agent_not_offered = found.setups, found.secrets, found.not_offered
        result.left_behind += found.left_behind
    # Linked worktrees last: the plan shows first what stays for holding a credential, and a person may have dozens.
    result.left_behind += worktrees
    result.runtimes = scan_runtimes(result.repos)
    return result
