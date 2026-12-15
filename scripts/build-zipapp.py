#!/usr/bin/env python3
"""Build a reproducible, single-file `oo` zipapp with pinned websockets."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import tempfile
import urllib.request
import zipfile

WEBSOCKETS_VERSION = "17.2"
WEBSOCKETS_WHEEL = f"websockets-{WEBSOCKETS_VERSION}-py3-none-any.whl"
WEBSOCKETS_SHA256 = "6aa59f0ef92e796b2db6f5f26550c4713c0e4036899fadf02f55e2ed4db0b7ae"


def download_websockets_wheel(dest: Path) -> Path:
    meta_url = f"https://pypi.org/pypi/websockets/{WEBSOCKETS_VERSION}/json"
    with urllib.request.urlopen(meta_url, timeout=30) as response:
        payload = json.loads(response.read().decode("utf-8"))
    url = next(
        (item["url"] for item in payload.get("urls", []) if item.get("filename") == WEBSOCKETS_WHEEL),
        None,
    )
    if not url:
        raise RuntimeError(f"Could not find {WEBSOCKETS_WHEEL} in PyPI metadata")
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != WEBSOCKETS_SHA256:
        raise RuntimeError(f"Checksum mismatch for {WEBSOCKETS_WHEEL}: {digest} != {WEBSOCKETS_SHA256}")
    dest.write_bytes(data)
    return dest


def build(repo_root: Path, output: Path, websockets_wheel: Path | None = None) -> Path:
    src_pkg = repo_root / "src/oo_cli"
    docs_root = repo_root / "docs/oo"
    entries: list[tuple[str, bytes]] = [
        ("__main__.py", b"from oo_cli.main import entrypoint\nentrypoint()\n"),
    ]
    for path in sorted(src_pkg.rglob("*")):
        if not path.is_file() or path.is_symlink() or "__pycache__" in path.parts:
            continue
        if path.suffix in {".py", ".ts", ".js", ".json", ".yaml", ".yml"}:
            entries.append(("oo_cli/" + path.relative_to(src_pkg).as_posix(), path.read_bytes()))
    for path in sorted(docs_root.rglob("*.md")):
        if path.is_file() and not path.is_symlink():
            rel = path.relative_to(docs_root).as_posix()
            if rel == "SKILL.md" or rel.startswith("references/"):
                entries.append((f"oo_cli/{rel}", path.read_bytes()))

    with tempfile.TemporaryDirectory(prefix="oo-zipapp-") as tmp:
        wheel_path = websockets_wheel if websockets_wheel is not None else download_websockets_wheel(Path(tmp) / WEBSOCKETS_WHEEL)
        wheel_bytes = wheel_path.read_bytes()
        digest = hashlib.sha256(wheel_bytes).hexdigest()
        if digest != WEBSOCKETS_SHA256:
            raise RuntimeError(f"Checksum mismatch for {wheel_path}: {digest} != {WEBSOCKETS_SHA256}")
        with zipfile.ZipFile(io.BytesIO(wheel_bytes)) as archive:
            for member in sorted(archive.namelist()):
                if (member.startswith("websockets/") and member.endswith(".py")) or member.endswith(".dist-info/licenses/LICENSE"):
                    entries.append((member, archive.read(member)))

    buffer = io.BytesIO()
    buffer.write(b"#!/usr/bin/env python3\n")
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries:
            info = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, content)

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(buffer.getvalue())
    output.chmod(0o755)
    sha = hashlib.sha256(buffer.getvalue()).hexdigest()
    output.with_suffix(output.suffix + ".sha256").write_text(f"{sha}  {output.name}\n", "utf-8")
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Destination path for the zipapp (e.g. dist/oo or npm/dist/oo.pyz)")
    parser.add_argument("--websockets-wheel", type=Path, default=None, help="Optional local pinned websockets wheel")
    args = parser.parse_args()
    repo_root = Path(__file__).resolve().parents[1]
    out = build(repo_root, args.output, args.websockets_wheel)
    print(f"Built {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
