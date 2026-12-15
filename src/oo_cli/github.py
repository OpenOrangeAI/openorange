"""GitHub through OpenOrange's GitHub App: one device-flow approval, then git and gh work with the repos the person chose.

The person approves on github.com from their own device; no client secret, no OpenOrange server and no browser login
on this computer. The token stays here (0600) and reaches only repositories where the person installed the app, with
the app's permissions and never more than the person's own access. It lasts 8 hours; oo renews it with its refresh
token (a device-flow token needs no client secret for that) whenever git, gh or oo asks for it. git uses it through
`oo github git-credential`; gh, when installed, is signed in with it too.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from . import credentials, portable, transport
from .errors import CliError

# The app's public client ID and slug (not secrets): OO_GITHUB_CLIENT_ID / OO_GITHUB_APP_SLUG point at another app.
CLIENT_ID = os.environ.get("OO_GITHUB_CLIENT_ID") or "Iv23lirWKycppFKKYPde"
APP_SLUG = os.environ.get("OO_GITHUB_APP_SLUG") or "openorange-agents"
GITHUB, API = "https://github.com", "https://api.github.com"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
MAX_RESPONSE_BYTES = 256 * 1024
RENEW_BEFORE_SECONDS = 300
HELPER_KEY, HELPER = "credential.https://github.com.helper", "!oo github git-credential"


def add_parsers(groups):
    group = groups.add_parser(
        "github", help="use GitHub with OpenOrange's GitHub App: approve once, then git and gh work",
        description=("Sign this computer in to GitHub with OpenOrange's GitHub App. The person approves on github.com; "
                     "the token stays on this computer and reaches only the repositories where they installed the app."),
        epilog=("examples:\n  oo github login\n  oo github login --no-wait   # print the code, finish later\n"
                "  oo github login --finish\n  oo github status\n  oo github logout"))
    commands = group.add_subparsers(dest="github_command")
    login = commands.add_parser("login", help="show a github.com code for the person to approve, then set up git and gh")
    when = login.add_mutually_exclusive_group()
    when.add_argument("--no-wait", action="store_true", help="print the code and return; finish with --finish")
    when.add_argument("--finish", action="store_true", help="wait for the approval of the code printed earlier")
    commands.add_parser("status", help="the GitHub account and the repositories this computer can reach")
    commands.add_parser("token", help="print the token for command substitution, e.g. GH_TOKEN=$(oo github token)")
    commands.add_parser("logout", help="remove the token from this computer, git and gh")
    commands.add_parser("git-credential", help="git credential helper (git calls it; not for people)") \
        .add_argument("operation", nargs="?", default="get", help="git's credential operation: get, store or erase")


def run(args) -> int:
    command = args.github_command
    if command == "login":
        return _login(args)
    if command == "status":
        return _print(_status(_saved_token()))
    if command == "token":
        print(_saved_token())
        return 0
    if command == "logout":
        return _print(_logout())
    return _git_credential(args.operation)


def _print(value) -> int:
    print(json.dumps(value))
    return 0


def _paths() -> tuple[Path, Path]:
    root = credentials.config_root()
    return root / "github.json", root / "github-device.json"


def _write_private(path: Path, value: dict) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | portable.NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "w") as target:
        json.dump(value, target)
    os.chmod(path, 0o600)


def _read_private(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        value = json.loads(credentials.protected_read(path))
    except (ValueError, OSError):
        return None
    return value if isinstance(value, dict) else None


def _http(method: str, url: str, *, form: dict | None = None, token: str | None = None):
    transport.trust_system_certificates()
    headers = {"Accept": "application/json", "User-Agent": "oo-cli"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
        headers["X-GitHub-Api-Version"] = "2022-11-28"
    data = urllib.parse.urlencode(form).encode() if form is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with transport.build_opener().open(request, timeout=30) as response:
            return json.loads(response.read(MAX_RESPONSE_BYTES) or b"{}")
    except urllib.error.HTTPError as error:
        if error.code == 401:
            raise CliError("github_login_required", "The GitHub token is no longer valid. Run oo github login.") from None
        raise CliError("github_unavailable", f"GitHub answered {error.code}.") from None
    except (urllib.error.URLError, OSError, ValueError):
        raise CliError("github_unavailable", "GitHub could not be reached.") from None


def _login(args) -> int:
    saved, pending_path = _paths()
    if args.finish:
        pending = _read_private(pending_path)
        if not pending or pending.get("expires_at", 0) <= time.time():
            raise CliError("github_code_expired", "No GitHub code is waiting. Run oo github login again.")
    else:
        started = _http("POST", f"{GITHUB}/login/device/code", form={"client_id": CLIENT_ID})
        if "device_code" not in started:
            raise CliError("github_unavailable", f"GitHub did not start the sign-in ({started.get('error', 'unknown')}).")
        pending = {"device_code": started["device_code"], "interval": int(started.get("interval", 5)),
                   "expires_at": time.time() + int(started.get("expires_in", 900))}
        _write_private(pending_path, pending)
        prompt = {"verification_uri": started["verification_uri"], "user_code": started["user_code"],
                  "install_url": f"{GITHUB}/apps/{APP_SLUG}/installations/new",
                  "next": ("Ask the person to open verification_uri on their own device and enter user_code. "
                           "To choose which repositories agents may use, they install the app at install_url.")}
        if args.no_wait:
            return _print({**prompt, "waiting": False, "then": "oo github login --finish"})
        print(json.dumps({**prompt, "waiting": True}), flush=True)
    answer = _poll(pending)
    pending_path.unlink(missing_ok=True)
    token = answer["access_token"]
    account = _http("GET", f"{API}/user", token=token)
    earlier = _read_private(saved) or {}
    record = _record(account.get("login"), answer, CLIENT_ID)
    # What this computer had before oo, so logout can put it back: git's github.com helpers, and whether gh was
    # already signed in (a person's own gh login is kept; GH_TOKEN=$(oo github token) gh ... uses the app).
    record["git_helpers_before"] = earlier.get("git_helpers_before", _setup_git())
    record["gh_signed_in"] = earlier.get("gh_signed_in") or _first_gh_sign_in(token)
    if earlier.get("gh_signed_in"):
        _sign_in_gh(token)
    _write_private(saved, record)
    return _print(_status(token))


def _record(login, answer: dict, client_id: str) -> dict:
    """What oo keeps: the token, and with an expiring one (the app's 8 hours) its refresh token and both deadlines."""
    now = time.time()
    record = {"login": login, "token": answer["access_token"], "client_id": client_id}
    if answer.get("expires_in"):
        record["expires_at"] = now + int(answer["expires_in"])
    if answer.get("refresh_token"):
        record["refresh_token"] = answer["refresh_token"]
        record["refresh_expires_at"] = now + int(answer.get("refresh_token_expires_in") or 0)
    return record


def _poll(pending: dict) -> dict:
    interval = max(int(pending.get("interval", 5)), 1)
    while time.time() < pending["expires_at"]:
        time.sleep(interval)
        answer = _http("POST", f"{GITHUB}/login/oauth/access_token",
                       form={"client_id": CLIENT_ID, "device_code": pending["device_code"], "grant_type": DEVICE_GRANT})
        if answer.get("access_token"):
            return answer
        error = answer.get("error")
        if error == "authorization_pending":
            continue
        if error == "slow_down":
            interval = int(answer.get("interval", interval + 5))
            continue
        _paths()[1].unlink(missing_ok=True)
        if error == "access_denied":
            raise CliError("github_denied", "The person declined on GitHub.")
        if error == "expired_token":
            break
        raise CliError("github_unavailable", f"GitHub refused the sign-in ({error or 'unknown'}).")
    _paths()[1].unlink(missing_ok=True)
    raise CliError("github_code_expired", "The GitHub code expired before it was approved. Run oo github login again.")


def _git_config(*args: str) -> list[str]:
    done = subprocess.run(["git", "config", "--global", *args], capture_output=True, text=True, check=False)
    return (done.stdout or "").splitlines()


def _setup_git() -> list[str] | None:
    """Make git ask oo for github.com only; return the helpers it replaced (None when git is missing or already set)."""
    if not shutil.which("git"):
        return None
    before = _git_config("--get-all", HELPER_KEY)
    if HELPER in before:
        return None
    _git_config("--unset-all", HELPER_KEY)
    _git_config("--add", HELPER_KEY, "")  # an empty helper drops inherited ones for github.com
    _git_config("--add", HELPER_KEY, HELPER)
    return before


def _first_gh_sign_in(token: str) -> bool:
    """Sign gh in with the app's token unless it already has a github.com login of its own."""
    if not shutil.which("gh"):
        return False
    status = subprocess.run(["gh", "auth", "status", "--hostname", "github.com"], capture_output=True, check=False)
    if status.returncode == 0:
        return False
    _sign_in_gh(token)
    return True


def _sign_in_gh(token: str) -> None:
    if shutil.which("gh"):
        subprocess.run(["gh", "auth", "login", "--hostname", "github.com", "--with-token"], input=token.encode(),
                       capture_output=True, check=False)


def _fresh(record: dict) -> bool:
    return bool(record.get("token")) and record.get("expires_at", float("inf")) - RENEW_BEFORE_SECONDS > time.time()


def _saved_token() -> str:
    path = _paths()[0]
    saved = _read_private(path)
    if not saved or not saved.get("token"):
        raise CliError("github_login_required", "This computer is not signed in to GitHub. Run oo github login.")
    if _fresh(saved):
        return saved["token"]
    # One renewal at a time: GitHub rotates the refresh token, so a second use of the old one would fail.
    lock = path.with_name("github.lock")
    descriptor = os.open(lock, os.O_WRONLY | os.O_CREAT | portable.NOFOLLOW, 0o600)
    try:
        portable.lock(descriptor)
        saved = _read_private(path) or {}
        if _fresh(saved):
            return saved["token"]
        if not saved.get("refresh_token") or saved.get("refresh_expires_at", 0) <= time.time():
            raise CliError("github_login_required", "The GitHub sign-in expired. Run oo github login.")
        answer = _http("POST", f"{GITHUB}/login/oauth/access_token",
                       form={"client_id": saved.get("client_id") or CLIENT_ID, "grant_type": "refresh_token",
                             "refresh_token": saved["refresh_token"]})
        if not answer.get("access_token"):
            raise CliError("github_login_required", "GitHub did not renew the sign-in. Run oo github login.")
        record = _record(saved.get("login"), answer, saved.get("client_id") or CLIENT_ID)
        record.update({key: saved[key] for key in ("git_helpers_before", "gh_signed_in") if key in saved})
        _write_private(path, record)
        if saved.get("gh_signed_in"):
            _sign_in_gh(answer["access_token"])
        return answer["access_token"]
    finally:
        os.close(descriptor)


def _status(token: str) -> dict:
    account = _http("GET", f"{API}/user", token=token)
    found = _http("GET", f"{API}/user/installations?per_page=100", token=token).get("installations", [])
    installations = []
    for item in found:
        repos = _http("GET", f"{API}/user/installations/{item['id']}/repositories?per_page=100", token=token)
        installations.append({"account": (item.get("account") or {}).get("login"),
                              "repository_selection": item.get("repository_selection"),
                              "repositories": [repo["full_name"] for repo in repos.get("repositories", [])],
                              "total": repos.get("total_count")})
    result = {"login": account.get("login"), "app": APP_SLUG, "installations": installations,
              "install_url": f"{GITHUB}/apps/{APP_SLUG}/installations/new", "gh": bool(shutil.which("gh"))}
    if not installations:
        result["next"] = "No repositories yet: the person installs the app at install_url and chooses them."
    return result


def _logout() -> dict:
    saved, pending = _paths()
    record = _read_private(saved) or {}
    # Put back exactly what login replaced; leave a gh login oo didn't make.
    if shutil.which("git") and HELPER in _git_config("--get-all", HELPER_KEY):
        _git_config("--unset-all", HELPER_KEY)
        for helper in record.get("git_helpers_before") or []:
            _git_config("--add", HELPER_KEY, helper)
    if record.get("gh_signed_in") and shutil.which("gh"):
        subprocess.run(["gh", "auth", "logout", "--hostname", "github.com", "--user", str(record.get("login") or "")],
                       capture_output=True, check=False)
    saved.unlink(missing_ok=True)
    pending.unlink(missing_ok=True)
    return {"signed_out": True,
            "revoke": f"{GITHUB}/settings/apps/authorizations",
            "next": "To revoke the token everywhere, the person removes OpenOrange at revoke."}


def _git_credential(operation: str) -> int:
    # git's credential protocol: answer `get` for github.com over HTTPS; ignore `store` and `erase`.
    if operation != "get":
        return 0
    asked = dict(line.split("=", 1) for line in sys.stdin.read().splitlines() if "=" in line)
    if asked.get("protocol") != "https" or asked.get("host") != "github.com":
        return 0
    try:
        token = _saved_token()
    except CliError:
        return 0  # git then tries its next helper or asks
    print(f"username=x-access-token\npassword={token}")
    return 0
