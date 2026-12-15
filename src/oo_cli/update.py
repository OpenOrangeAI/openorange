"""Keep this CLI current using the version the selected Sunport serves.

Every Sunport publishes its client under /cli/ with a version manifest. The
CLI it serves speaks that Sunport's API. `oo update` installs a newer version
or an older one with --allow-downgrade, checking the manifest's checksum. An
installation the Sunport manages updates with its release. `oo update` refreshes
every copy of the openorange skill an oo wrote.

oo also follows the selected Sunport by itself (follow): before a command, when
that Sunport, one this computer has a login for, serves a newer oo, it installs it
the same way and runs the command again with it. It never goes down a version, never tries one version twice, and
does nothing with OO_AUTO_UPDATE=0 or for a managed agent; OO_AUTO_UPDATE=VERSION follows up to that version only.
"""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipimport

from . import __version__, credentials, transport
from .distribution import BINARY_PLATFORMS, binary_name, wheel_name
from .errors import CliError
from . import managed, portable, skill

MANIFEST_PATH = "/cli/version.json"
# OO_AUTO_UPDATE=0 keeps this oo as it is, and =VERSION follows up to that version only; the version an oo updated
# itself to, so the oo it starts never tries again.
AUTO_ENV, UPDATED_ENV = "OO_AUTO_UPDATE", "OO_UPDATED_TO"
# What doesn't follow the selected Sunport's oo: oo update itself, the skill, what signs in or connects, whose
# Sunport may not be the selected one yet, and oo github, which needs no Sunport and runs as git's credential helper.
NOT_FOLLOWING = {"update", "skill", "hooks", "guide", "auth", "connect", "start", "claim", "github", "workflows"}
# How fresh the served version a command or oo serve compares must be; older, it is read again, so a release
# reaches oo within this.
CHECK_INTERVAL_SECONDS = 15 * 60
# The Sunport installer builds this client for Clem and the other agents.
MANAGED_ROOT = Path("/usr/local/lib/openorange")
_VERSION = re.compile(r"(?:0|[1-9][0-9]{0,3})(?:\.(?:0|[1-9][0-9]{0,3})){2}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
# A skill refresh that didn't happen never fails oo update; it says how to finish it.
SKILL_RETRY = {"error": "skill_refresh_failed", "message": "Run oo skill install --refresh to refresh the "
                                                           "openorange skill for your agent tools."}


def served(origin: str, *, timeout: int = 15) -> dict:
    """The Sunport's validated manifest: its CLI version and artifact checksums."""
    try:
        raw = transport.run_buffered(transport.Request(
            method="GET", path=MANIFEST_PATH, base_url=origin, timeout_seconds=timeout,
            max_time_seconds=timeout, max_response_bytes=64 * 1024))
    except transport.RequestFailure as exc:
        # The manifest is public; a Sunport from before it refuses the unknown path.
        if exc.details.get("status") in {401, 404}:
            raise CliError("update_unavailable", "This Sunport does not publish its CLI version.") from None
        raise
    try:
        manifest = transport.decode_json(raw)
        version = manifest["version"]
        if not isinstance(version, str) or not _VERSION.fullmatch(version):
            raise ValueError
        files = {name: manifest["files"][name] for name in ("oo", wheel_name(version))}
        # Compiled downloads are listed only where the Sunport's build made them.
        files.update({binary_name(name): manifest["files"][binary_name(name)] for name in BINARY_PLATFORMS
                      if binary_name(name) in manifest["files"]})
        if not all(isinstance(value, str) and _SHA256.fullmatch(value) for value in files.values()):
            raise ValueError
    except (ValueError, UnicodeError, KeyError, TypeError):
        raise CliError("invalid_update_manifest", "The Sunport returned an invalid CLI manifest.") from None
    return {"version": version, "files": files}


def machine() -> str | None:
    """This machine's compiled download, as distribution.BINARY_PLATFORMS names it."""
    system, arch = platform.system().lower(), platform.machine().lower()
    arch = {"amd64": "x86_64", "arm64": "arm64" if system == "darwin" else "aarch64"}.get(arch, arch)
    name = f"{'macos' if system == 'darwin' else system}-{arch}"
    return name if name in BINARY_PLATFORMS else None


def installation() -> tuple[str, Path | None]:
    """How this oo was installed: managed, binary or zipapp (with its file), uv or other."""
    if managed.injected():
        return "managed", None
    # Nuitka marks every module it compiled; a onefile binary sees its own path as argv[0].
    if "__compiled__" in globals():
        return "binary", Path(sys.argv[0]).resolve()
    if isinstance(__loader__, zipimport.zipimporter):
        # Managed agents are known by their credential file; a folder that
        # happens to be read-only, such as /usr/local/bin, is still the person's.
        archive = Path(__loader__.archive).resolve()
        return ("managed" if archive.is_relative_to(MANAGED_ROOT) else "zipapp"), archive
    if (Path(sys.prefix) / "uv-receipt.toml").is_file():
        return "uv", None
    return "other", None


def notice(selected: str | None) -> None:
    """Say on stderr when the selected Sunport serves a newer CLI.

    The Sunport is checked at most every 15 minutes, briefly and without a credential.
    """
    if installation()[0] == "managed":
        return
    try:
        origin = credentials.selected_origin(selected)
        version = _cached(origin) or _remember(origin, served(origin, timeout=3)["version"])
    except (CliError, transport.RequestFailure, OSError, ValueError):
        return
    if _newer(version, __version__):
        print(f"{origin} serves oo {version}; this is oo {__version__}. Run oo update to upgrade.",
              file=sys.stderr)


def run(args) -> int:
    if managed.injected():
        raise CliError("update_managed", "Managed agents use the oo their Sunport provides; it updates with the Sunport release.")
    kind, archive = installation()
    origin = credentials.selected_origin(getattr(args, "sunport", None))
    manifest = served(origin)
    version = _remember(origin, manifest["version"])
    result = {**credentials.sunport_keys(origin), "installed": __version__, "served": version, "install": kind}
    matches = version == __version__
    if args.check:
        print(json.dumps({**result, "matches": matches}))
        return 0
    if matches or (_newer(__version__, version) and not args.allow_downgrade):
        try:
            skills = skill.refresh()
        except (CliError, OSError):
            skills = SKILL_RETRY
        from .hooks import cli as hooks_cli
        print(json.dumps({**result, "matches": matches, "updated": False,
                          "skills": skills, "hooks": hooks_cli.refresh()}))
        return 0
    installed = install(origin, manifest, kind, archive)
    print(json.dumps({**result, "updated": True, "skills": _refresh_skills(installed),
                      "hooks": _refresh_hooks(installed)}))
    return 0


def install(origin: str, manifest: dict, kind: str, archive: Path | None) -> list[str]:
    """Install the Sunport's verified oo the way this one was installed; returns the command that runs it now."""
    version = manifest["version"]
    if kind == "managed":
        raise CliError("update_managed", "The Sunport manages this oo; it updates with the Sunport release.")
    if kind == "binary":
        name = binary_name(machine() or "")
        if name not in manifest["files"]:
            raise CliError("update_unavailable", f"{origin} serves no compiled oo {version} for this machine.")
        if not os.access(archive.parent, os.W_OK):
            raise CliError("update_permission", f"Cannot replace {archive}: its folder is not writable. Run oo update "
                                                f"with permission to write there, or download {origin}/cli/{name} yourself.")
        _fetch(origin, name, manifest, archive, archive.stat().st_mode & 0o777)
        return [str(archive)]
    if kind == "zipapp":
        if not os.access(archive.parent, os.W_OK):
            raise CliError("update_permission", f"Cannot replace {archive}: its folder is not writable. Run oo update "
                                                f"with permission to write there, or download {origin}/cli/oo yourself.")
        _fetch(origin, "oo", manifest, archive, archive.stat().st_mode & 0o777)
        return [sys.executable, str(archive)]
    if kind == "uv" and shutil.which("uv"):
        _uv_install(origin, manifest)
        # uv put the new version in the same tool environment.
        return [str(Path(sys.prefix) / "bin" / "oo")]
    url = f"{origin}/cli/{wheel_name(version)}"
    raise CliError("update_manual", f"Install oo {version} yourself: uv tool install --force --python 3.14 {url}")


def follow(selected: str | None, argv: list[str]) -> None:
    """At a command's boundary (before it, or between oo serve's messages): when the selected Sunport serves a newer
    oo, install it as oo update does and run the same command again with it; return when there is nothing to do.

    An oo that can't update itself says once how to.
    """
    found = newer(selected)
    if not found or (_origins().get(found[0]) or {}).get("told") == found[1]:
        return
    origin, version = found
    kind, archive = installation()
    try:
        with _updating():
            manifest = served(origin)
            if manifest["version"] != version:
                _remember(origin, manifest["version"])
                return
            command = install(origin, manifest, kind, archive)
    except CliError as exc:
        if exc.result["error"]["code"] != "update_busy":
            _tell_once(origin, version, exc.result["error"]["message"])
        return
    except (transport.RequestFailure, OSError):
        return
    print(f"oo updated itself from {__version__} to {version}, the oo {origin} serves; OO_AUTO_UPDATE=0 keeps oo "
          "as it is.", file=sys.stderr, flush=True)
    _refresh_skills(command)
    _refresh_hooks(command)
    os.environ[UPDATED_ENV] = version
    try:
        os.execv(command[0], [*command, *argv])
    except OSError:
        # The new oo is installed; this command goes on with the one already running.
        print(f"oo {version} is installed and takes over from the next command.", file=sys.stderr, flush=True)


def newer(selected: str | None) -> tuple[str, str] | None:
    """The selected Sunport and the newer oo it serves, when this oo follows it; else None.

    The served version is the cached one oo --version reads, asked again, briefly, once it is CHECK_INTERVAL_SECONDS
    old. A newer oo stays with an older Sunport, and nothing follows with
    OO_AUTO_UPDATE=0, past an OO_AUTO_UPDATE=VERSION pin, for a managed agent, or twice to one version.
    """
    pin = os.environ.get(AUTO_ENV)
    if pin == "0" or installation()[0] == "managed":
        return None
    try:
        origin = credentials.selected_origin(selected)
        # Only a Sunport this computer signed in or connected to: an address a command merely names (a prompt can
        # make an agent name any) never replaces oo by itself; oo update does that when asked.
        if not credentials.has_login(origin):
            return None
        version = _cached(origin) or _remember(origin, served(origin, timeout=3)["version"])
    except (CliError, transport.RequestFailure, OSError, ValueError):
        return None
    if not _newer(version, __version__) or os.environ.get(UPDATED_ENV) == version \
            or (pin and _VERSION.fullmatch(pin) and _newer(version, pin)):
        return None
    return origin, version


def _newer(version: str, than: str) -> bool:
    return tuple(int(part) for part in version.split(".")) > tuple(int(part) for part in than.split("."))


@contextmanager
def _updating():
    """One oo updates at a time: one that finds another updating leaves it to that one."""
    root = credentials.config_root()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(root / "update.lock", os.O_CREAT | os.O_RDWR | portable.NOFOLLOW, 0o600)
    try:
        try:
            portable.lock(descriptor, wait=False)
        except BlockingIOError:
            raise CliError("update_busy", "Another oo is updating.") from None
        yield
    finally:
        os.close(descriptor)


def _tell_once(origin: str, version: str, how: str) -> None:
    """Say once for each version why this oo didn't follow the Sunport's, and how to."""
    origins = _origins()
    entry = origins.get(origin) if isinstance(origins.get(origin), dict) else {}
    if entry.get("told") == version:
        return
    print(f"{origin} serves oo {version}; this oo {__version__} can't update itself here. {how}", file=sys.stderr,
          flush=True)
    origins[origin] = {**entry, "told": version}
    _write(origins)


def _refresh_skills(command: list[str]) -> list | dict:
    """The oo just installed rewrites the skill copies an oo wrote with its own skill; this one has the old skill."""
    try:
        done = subprocess.run([*command, "skill", "install", "--refresh"], capture_output=True, text=True, timeout=120)
        return json.loads(done.stdout)["skills"] if done.returncode == 0 else SKILL_RETRY
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        return SKILL_RETRY


def _refresh_hooks(command: list[str]) -> list | dict:
    try:
        done = subprocess.run([*command, "hooks", "install", "--refresh"], capture_output=True, text=True, timeout=15)
        return json.loads(done.stdout)["hooks"] if done.returncode == 0 else {"error": "hooks_refresh_failed"}
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        return {"error": "hooks_refresh_failed"}


def _fetch(origin: str, name: str, manifest: dict, destination: Path, mode: int) -> None:
    """Put the Sunport's /cli/NAME at destination, only once its sha256 matches the manifest's.

    The body streams into a file beside destination as it arrives, hashed on the way, so memory holds a chunk however
    large a compiled oo grows, up to the transport's own limit. Until it verifies, destination is the oo it was; then
    one rename puts the new one in place, and a failed download leaves nothing behind.
    """
    digest = hashlib.sha256()
    descriptor, temporary = tempfile.mkstemp(prefix=".oo-cli-", dir=destination.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            def write(chunk: bytes) -> None:
                digest.update(chunk)
                stream.write(chunk)

            transport.run_streamed(transport.Request(method="GET", path="/cli/" + name, base_url=origin,
                                                     max_response_bytes=transport.MAX_RESPONSE_BYTES), write)
            if digest.hexdigest() != manifest["files"][name]:
                raise CliError("update_checksum_mismatch",
                               "The download does not match the Sunport's checksum; nothing was changed.")
            stream.flush()
            os.fsync(stream.fileno())
            os.fchmod(stream.fileno(), mode)
        os.replace(temporary, destination)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _uv_install(origin: str, manifest: dict) -> None:
    name = wheel_name(manifest["version"])
    with tempfile.TemporaryDirectory(prefix="oo-update-") as directory:
        wheel = Path(directory) / name
        _fetch(origin, name, manifest, wheel, 0o600)
        python = f"{sys.version_info.major}.{sys.version_info.minor}"
        installed = subprocess.run([shutil.which("uv"), "tool", "install", "--force", "--python", python, str(wheel)],
                                   capture_output=True, text=True)
    if installed.returncode:
        raise CliError("update_failed", f"uv tool install failed; run it yourself: uv tool install --force "
                                        f"--python {python} {origin}/cli/{name}", exit_status=installed.returncode)


def _cache_path() -> Path:
    return credentials.config_root() / "update-check.json"


def _origins() -> dict:
    try:
        origins = json.loads(credentials.protected_read(_cache_path())).get("origins")
    except (CliError, ValueError, AttributeError):
        return {}
    return origins if isinstance(origins, dict) else {}


def _cached(origin: str) -> str | None:
    entry = _origins().get(origin)
    try:
        if 0 <= time.time() - entry["checked_at"] < CHECK_INTERVAL_SECONDS and _VERSION.fullmatch(entry["version"]):
            return entry["version"]
    except (KeyError, TypeError):
        pass
    return None


def _remember(origin: str, version: str) -> str:
    origins = _origins()
    entry = origins.get(origin) if isinstance(origins.get(origin), dict) else {}
    origins[origin] = {**entry, "version": version, "checked_at": time.time()}
    _write(origins)
    return version


def _write(origins: dict) -> None:
    try:
        credentials.atomic_write(_cache_path(), {"version": 1, "origins": origins})
    except (CliError, OSError):
        pass
