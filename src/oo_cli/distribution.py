"""Build the same client for customers and managed agents."""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import zipfile

from . import __version__, skill

# The wheel's one dependency, as pyproject.toml pins it: the terminal, forwarded ports and SSH reach the relay over
# WebSocket. Everything else is the standard library. The single-file client carries it from PyPI's pure-Python wheel
# in vendor/, which must have this sha256, so a bare python3 with no pip or network, as on an agent's VM, runs every
# command.
REQUIRES = ("websockets==17.2",)
WEBSOCKETS_SHA256 = "6aa59f0ef92e796b2db6f5f26550c4713c0e4036899fadf02f55e2ed4db0b7ae"


def build_zipapp(destination: Path) -> Path:
    """Write a reproducible executable archive from this installed package.

    Only client source, its skill and the pinned websockets package belong in the artifact; no
    host configuration, caches or credentials can enter the archive.
    """
    buffer = io.BytesIO()
    buffer.write(b"#!/usr/bin/env python3\n")
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        sources = [("__main__.py", b"from oo_cli.main import entrypoint\nentrypoint()\n"), *_sources(), *_websockets()]
        for name, content in sources:
            info = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, content)
    return write_artifact(destination, buffer.getvalue(), 0o755)


def write_artifact(destination: Path, content: bytes, mode: int) -> Path:
    """Replace `destination` atomically with `content` and `mode`."""
    descriptor, temporary = tempfile.mkstemp(prefix=".oo-cli-", dir=destination.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
            os.fchmod(stream.fileno(), mode)
        os.replace(temporary, destination)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
    return destination


def _sources() -> list[tuple[str, bytes]]:
    package = Path(__file__).resolve().parent
    sources = [("oo_cli/" + path.relative_to(package).as_posix(), path.read_bytes())
               for path in sorted(package.rglob("*.py")) if not path.is_symlink()]
    assets = [("oo_cli/" + path.relative_to(package).as_posix(), path.read_bytes())
              for path in sorted((package / "hooks/assets").rglob("*"))
              if path.is_file() and not path.is_symlink() and path.suffix in {".ts", ".js", ".json", ".yaml", ".yml"}]
    return [*sources, *assets, *(("oo_cli/" + name, content) for name, content in skill.contents().items())]


def _websockets() -> list[tuple[str, bytes]]:
    """REQUIRES' websockets package and its license, from the pinned wheel in vendor/: no C speedups, which it does
    without."""
    name, version = REQUIRES[0].split("==")
    wheel = Path(__file__).resolve().parent / "vendor" / f"{name}-{version}-py3-none-any.whl"
    content = wheel.read_bytes()
    if hashlib.sha256(content).hexdigest() != WEBSOCKETS_SHA256:
        raise ValueError(f"{wheel} is not the websockets wheel oo pins")
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        return [(member, archive.read(member)) for member in sorted(archive.namelist())
                if member.startswith(f"{name}/") and member.endswith(".py")
                or member == f"{name}-{version}.dist-info/licenses/LICENSE"]


def wheel_name(version: str) -> str:
    return f"oo_cli-{version}-py3-none-any.whl"


# Machines oo is compiled for; a Sunport
# serves those its build had, as /cli/oo-PLATFORM.
BINARY_PLATFORMS = ("linux-x86_64", "linux-aarch64", "macos-arm64")


def binary_name(platform: str) -> str:
    return f"oo-{platform}"


def build_skill(directory: Path) -> None:
    """Publish only the skill's pages, which the client artifacts also carry."""
    for name, content in skill.contents().items():
        destination = directory / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        write_artifact(destination, content, 0o644)


def build_manifest(directory: Path) -> Path:
    """Publish the version and checksums of the artifacts built in `directory`.

    `oo update` reads this manifest from a Sunport's /cli/ to match that
    Sunport's CLI version, and checks the download against its checksum.
    """
    names = ["oo", wheel_name(__version__),
             *(binary_name(platform) for platform in BINARY_PLATFORMS if (directory / binary_name(platform)).is_file())]
    files = {name: hashlib.sha256((directory / name).read_bytes()).hexdigest() for name in names}
    manifest = json.dumps({"version": __version__, "files": files}, indent=2, sort_keys=True) + "\n"
    return write_artifact(directory / "version.json", manifest.encode(), 0o644)


def build_wheel(directory: Path) -> Path:
    """The client in standard wheel format, installable without a checkout.

    Reuse the zipapp's exact source allowlist. No build tool or downloaded
    dependency runs during the web build; the installer fetches REQUIRES.
    """
    name = f"oo_cli-{__version__}"
    info = name + ".dist-info"
    requires = "".join(f"Requires-Dist: {requirement}\n" for requirement in REQUIRES)
    sources = [*_sources(),
        (f"{info}/METADATA", (f"Metadata-Version: 2.1\nName: oo-cli\nVersion: {__version__}\n"
         f"Summary: OpenOrange API client for people and agents\nRequires-Python: >=3.11\n{requires}").encode()),
        (f"{info}/WHEEL", b"Wheel-Version: 1.0\nGenerator: oo-cli\nRoot-Is-Purelib: true\nTag: py3-none-any\n"),
        (f"{info}/entry_points.txt", b"[console_scripts]\noo = oo_cli.main:entrypoint\noo-cli = oo_cli.main:entrypoint\n"),
    ]
    record = io.StringIO(newline="")
    writer = csv.writer(record, lineterminator="\n")
    for path, data in sources:
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode("ascii")
        writer.writerow([path, "sha256=" + digest, len(data)])
    writer.writerow([f"{info}/RECORD", "", ""])
    sources.append((f"{info}/RECORD", record.getvalue().encode()))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path, data in sources:
            entry = zipfile.ZipInfo(path, date_time=(2020, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = 0o644 << 16
            archive.writestr(entry, data)
    return write_artifact(directory / wheel_name(__version__), buffer.getvalue(), 0o644)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    kind = parser.add_mutually_exclusive_group()
    kind.add_argument("--wheel", action="store_true", help="write an installable wheel in the destination directory")
    kind.add_argument("--skill", action="store_true", help="write the skill's allowlisted pages in the destination directory")
    kind.add_argument("--manifest", action="store_true",
                      help="write version.json for the zipapp and wheel already in the destination directory")
    args = parser.parse_args()
    if args.skill:
        build_skill(args.destination)
    elif args.manifest:
        build_manifest(args.destination)
    else:
        build_wheel(args.destination) if args.wheel else build_zipapp(args.destination)
