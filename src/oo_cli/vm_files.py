"""Copies between this computer and a VM through the Sunport (oo vm cp).

A file goes as it is read, with its size and sha256, and the VM keeps it only once all of it arrived and matches.
Each side saves incoming file bytes as NAME.oo-partial next to the target, and --continue goes on from that file.
A folder (-r) travels as a tar packed and unpacked on the fly, and
goes to a new folder only. Nothing is held in memory, and nothing goes through an ambient proxy.
"""

from __future__ import annotations

import hashlib
import http.client
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import ssl
import sys
import tarfile
import tempfile
import time
from urllib.parse import urlencode, urlsplit

from . import auth, portable, transport, upload_progress
from .credentials import Credential
from .errors import CliError

# The VM's side of a copy: NAME:PATH, PATH from the home of the user the copy runs as.
REMOTE = re.compile(r"([a-z0-9][a-z0-9-]{0,62}):(.*)", re.DOTALL)
DRIVE_PATH = re.compile(r"[A-Za-z]:[/\\]")
UPLOAD_LIMIT = 16 * 1024 ** 3
CHUNK = 1024 * 1024
# A read or write on the connection may wait this long: the VM checks a big upload's sha256 before it answers.
TIMEOUT = 600
PARTIAL = ".oo-partial"


def copy_sides(source: str, destination: str, remote: re.Pattern[str]):
    left, right = remote.fullmatch(source), remote.fullmatch(destination)
    if portable.WINDOWS:
        # A drive path may look like a one-letter machine. Only disambiguate it when the other side is clear.
        source_drive, destination_drive = DRIVE_PATH.match(source), DRIVE_PATH.match(destination)
        if source_drive and destination_drive:
            # Keep an unambiguous NAME:/path (e.g. x:/tmp and C:\out). Two local backslash paths never name a VM.
            if bool(left) != bool(right) and (left or right).group(2).startswith("/"):
                return left, right
            return None, None
        if source_drive and right:
            return None, right
        if destination_drive and left:
            return left, None
    return left, right


def run(args, credential: Credential) -> int:
    source, destination = copy_sides(args.source, args.destination, REMOTE)
    if bool(source) == bool(destination):
        raise CliError("invalid_vm_request", "Name the VM's side as NAME:PATH and the other as a path on this computer.")
    name, remote = (source or destination).groups()
    # As scp reads it: ~/ is the home folder, where a relative path starts anyway.
    remote = "" if remote == "~" else remote.removeprefix("~/")
    query = {"as": "root"} if args.agent and args.root else {}
    return copy(credential, _route(name, args.agent), query, remote, args, bool(destination))


def copy(credential: Credential, route: str, query: dict, remote: str, args, upload: bool) -> int:
    """One copy to or from the VM's ROUTE (its files/content), REMOTE its side, as oo machines cp copies too."""
    if upload:
        return _upload(credential, route, query, remote, args)
    return _download(credential, route, query, remote, args.destination, args)


def list_folder(args, credential: Credential) -> int:
    """oo vm ls: a folder's entries, as the route the dashboard's Files panel reads them."""
    name, _, remote = args.folder.partition(":")
    folder = "" if remote == "~" else remote.removeprefix("~/")
    query = {"path": folder or "."}
    if args.agent and args.root:
        query["as"] = "root"
    if args.offset is not None:
        query["offset"] = args.offset
    return list_at(credential, _route(name, args.agent).removesuffix("/content"), query)


def list_at(credential: Credential, route: str, query: dict) -> int:
    """A folder's entries at the VM's ROUTE (its files), as oo machines ls lists them too."""
    print(json.dumps(auth.request(credential.origin, "GET", route + "?" + urlencode(query),
                                  token=credential.token, held_seconds=60, max_response_bytes=4 * 1024 * 1024)))
    return 0


def _route(name: str, agent: bool) -> str:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,62}" if agent else r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", name) or not agent and len(name) > 40:
        raise CliError("invalid_vm_request", "Use an exact service VM name, or an agent ID with --agent.")
    return "/api/v1/vm-access/" + ("agents/" if agent else "vms/") + name + "/files/content"


def is_upload(args) -> bool:
    source, destination = copy_sides(args.source, args.destination, REMOTE)
    return bool(destination and not source)


def _upload(credential: Credential, route: str, query: dict, remote: str, args) -> int:
    local = args.source
    path = Path(local)
    if path.is_dir():
        if not args.recursive:
            raise CliError("invalid_vm_request", f"{local} is a folder: copy it with -r.")
        entries = _tar_entries(path)
        size = _tar_size(entries)
        query = {**query, "path": _into(remote, path.name), "archive": "tar"}
        if size > UPLOAD_LIMIT:
            raise CliError("invalid_vm_request", "oo vm cp copies up to 16 GiB at a time. Copy more with rsync over oo vm ssh-config.")
        print(json.dumps(_send(credential, route + "?" + urlencode(query), size, lambda write: _write_tar(entries, write))))
    elif path.is_file():
        with path.open("rb") as handle:
            size = os.fstat(handle.fileno()).st_size
            if sys.stderr.isatty():
                print(f"Sending {size:,} bytes. The VM disk needs those bytes plus 1 GiB free before a new upload.",
                      file=sys.stderr)
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
            query = {**query, "path": _into(remote, path.name), "sha256": digest}
            print(json.dumps(_upload_file(credential, route, query, handle, size, args)))
    else:
        raise CliError("invalid_vm_request", f"Nothing to copy at {local}.")
    return 0


def _upload_file(credential, route, query, handle, size, args):
    upload_id = getattr(args, "upload_id", None)
    command = ["oo", "machines" if query.get("as") == "member" else "vm", "cp"]
    if getattr(args, "agent", False):
        command.append("--agent")
    if getattr(args, "root", False):
        command.append("--root")

    def part(offset: int, length: int, multipart: bool = True, discover: bool = False) -> dict:
        handle.seek(offset)

        def produce(write):
            remaining = length
            while remaining and (data := handle.read(min(CHUNK, remaining))):
                write(data)
                remaining -= len(data)

        fields = dict(query)
        if multipart:
            fields.update(offset=offset, size=size)
            if upload_id:
                fields["uploadId"] = upload_id
            elif discover:
                fields["resume"] = "1"
        return _send(credential, route + "?" + urlencode(fields), length, produce)

    offset = 0
    try:
        if not size:
            return part(0, 0, multipart=False)
        if args.resume or upload_id:
            try:
                return part(size, 0, discover=not upload_id)
            except transport.RequestFailure as exc:
                body = exc.details.get("body") or {}
                if body.get("error") != "vm_upload_offset_mismatch" or type(body.get("offset")) is not int \
                        or not 0 <= body["offset"] < size:
                    raise
                offset = body["offset"]
                if not upload_id:
                    upload_id = body.get("uploadId")
                    if not isinstance(upload_id, str) or not upload_id:
                        raise CliError("invalid_response", "The Sunport did not identify the active upload.") from None
        else:
            try:
                started = part(0, 0)
            except transport.RequestFailure as exc:
                body = exc.details.get("body") or {}
                # Legacy servers check the whole digest against the empty request or reject its part parameters.
                if body.get("error") not in {"vm_upload_sha256_mismatch", "invalid_vm_request"}:
                    raise
                if size <= UPLOAD_LIMIT:
                    return part(0, size, multipart=False)
                raise transport.RequestFailure(exc.code, details={**exc.details, "message":
                    "This Sunport accepts a file up to 16 GiB in one request. Copy more with rsync over oo vm ssh-config."}) from None
            upload_id = started.get("uploadId")
            if not isinstance(upload_id, str) or not upload_id or started.get("offset") != 0:
                raise transport.RequestFailure("api_response_invalid")
        resume = upload_progress.resume_command(command, upload_id, args)
        upload_progress.announce("upload_started", upload_id, resume)
        while offset < size:
            length = min(size - offset, UPLOAD_LIMIT)
            result = part(offset, length)
            offset += length
            if (result.get("uploadId") != upload_id or result.get("offset") != offset
                    or result.get("complete") is not (offset == size)):
                raise transport.RequestFailure("api_response_invalid")
        return result
    except KeyboardInterrupt:
        if upload_id:
            upload_progress.announce("upload_interrupted", upload_id, upload_progress.resume_command(command, upload_id, args))
        raise
    except transport.RequestFailure as exc:
        if exc.code != "api_connection_failed" or not upload_id:
            raise
        raise transport.RequestFailure(exc.code, details={"message":
            f"The VM confirmed {offset:,} bytes. Continue with {upload_progress.resume_command(command, upload_id, args)}.", "uploadId": upload_id}) from None


def place_chat_file(credential: Credential, agent: str, local: Path) -> dict:
    """A file sent in chat into the agent's chat files, as the agent's user (the route's for=chat): never over one there,
    under a name of its own, which the answer's path gives (oo chat send --file)."""
    size = local.stat().st_size
    if size > UPLOAD_LIMIT:
        raise CliError("invalid_vm_request", "A file goes into an agent's files up to 16 GiB at a time.")
    with local.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    query = {"path": local.name, "for": "chat", "sha256": digest}
    return _send(credential, _route(agent, True) + "?" + urlencode(query), size, lambda write: _write_file(local, write))


def _into(remote: str, name: str) -> str:
    """A path that names a folder (empty, or ending in /) takes the local file's or folder's name."""
    return remote + name if remote == "" or remote.endswith("/") else remote


def _send(credential: Credential, target: str, size: int, produce, method: str = "PUT") -> dict:
    """PUT (or METHOD) the bytes PRODUCE writes, exactly SIZE of them: more are never sent. A Sunport that refuses before
    taking them all answers anyway, and that answer is the one reported. Fewer, from a file that shrank here, leave the
    Sunport waiting for the rest: the connection closes instead, and nothing is written there. oo browser act … upload
    sends a file for a page this way too."""
    connection = _connect(credential)
    progress = _Progress(size)
    sent = 0

    class Refused(Exception):
        pass

    def write(data: bytes) -> None:
        nonlocal sent
        data = data[:size - sent]
        if not data:
            return
        try:
            connection.send(data)
        except OSError:
            raise Refused() from None
        sent += len(data)
        progress.update(sent)

    try:
        connection.putrequest(method, target, skip_accept_encoding=True)
        for key, value in _headers(credential, {"Content-Type": "application/octet-stream", "Content-Length": str(size)}).items():
            connection.putheader(key, value)
        connection.endheaders()
        refused = False
        try:
            produce(write)
        except Refused:
            refused = True
        except OSError as exc:
            raise CliError("local_file_unreadable", f"Reading it here failed ({exc.strerror or exc}); nothing was written there.") from None
        progress.done(sent)
        if sent < size and not refused:
            raise transport.RequestFailure("local_file_changed", details={
                "message": "It changed here while it was copied; nothing was written there. Copy it again."})
        try:
            response = connection.getresponse()
        except (OSError, http.client.HTTPException):
            raise transport.RequestFailure("api_connection_failed") from None
        return _answer(response, credential)
    finally:
        connection.close()


def _write_file(path: Path, write) -> None:
    with path.open("rb") as handle:
        while data := handle.read(CHUNK):
            write(data)


def _tar_entries(folder: Path) -> list[tuple[tarfile.TarInfo, Path | None]]:
    """The folder's contents as tar members, relative to it: folders, files and links, each file with the file to read."""
    def unreadable(exc: OSError) -> None:
        raise CliError("local_file_unreadable", f"Cannot read {exc.filename}: {exc.strerror}. Nothing was copied.") from exc

    entries: list[tuple[tarfile.TarInfo, Path | None]] = []
    with tarfile.open(fileobj=io.BytesIO(), mode="w", format=tarfile.PAX_FORMAT) as probe:
        for root, folders, files in os.walk(folder, onerror=unreadable):
            folders.sort()
            for name in [*folders, *sorted(files)]:
                local = Path(root) / name
                info = probe.gettarinfo(str(local), arcname=local.relative_to(folder).as_posix())
                if info is not None and (info.isdir() or info.isreg() or info.issym() or info.islnk()):
                    entries.append((info, local if info.isreg() else None))
    return entries


def _tar_size(entries: list[tuple[tarfile.TarInfo, Path | None]]) -> int:
    """The exact size of the tar _write_tar makes of ENTRIES, as tarfile lays it out: each member's header and its data
    in whole blocks, two empty blocks, all in whole records. The upload states it before the first byte."""
    size = 2 * tarfile.BLOCKSIZE
    for info, _ in entries:
        size += len(info.tobuf(tarfile.PAX_FORMAT, tarfile.ENCODING, "surrogateescape"))
        if info.isreg():
            size += -(-info.size // tarfile.BLOCKSIZE) * tarfile.BLOCKSIZE
    return -(-size // tarfile.RECORDSIZE) * tarfile.RECORDSIZE


def _write_tar(entries: list[tuple[tarfile.TarInfo, Path | None]], write) -> None:
    class Sink:
        def write(self, data) -> int:
            write(bytes(data))
            return len(data)

    with tarfile.open(fileobj=Sink(), mode="w|", format=tarfile.PAX_FORMAT) as archive:
        for info, local in entries:
            if local is None:
                archive.addfile(info)
                continue
            with local.open("rb") as handle:
                archive.addfile(info, handle)


def _download(credential: Credential, route: str, query: dict, remote: str, local: str, args) -> int:
    name = PurePosixPath(remote).name
    if not name or remote.endswith("/"):
        raise CliError("invalid_vm_request", "Name the file or folder to copy from the VM.")
    target = Path(local) / name if Path(local).is_dir() else Path(local)
    if args.recursive:
        return _download_folder(credential, route + "?" + urlencode({**query, "path": remote, "archive": "tar"}), remote, target)
    # As any download of oo's: never through a link, never another's file, an existing one only with --overwrite.
    transport._OutputTarget._preflight(str(target), args.overwrite)
    partial = target.with_name(target.name + PARTIAL)
    # The version of the VM's file the partial one holds, its ETag: a download goes on only from the same version.
    version = target.with_name(target.name + PARTIAL + "-etag")
    offset = partial.stat().st_size if args.resume and partial.is_file() and version.is_file() else 0
    headers = {"Range": f"bytes={offset}-", "If-Range": version.read_text().strip()} if offset else {}
    connection = _connect(credential)
    received, total = offset, None
    try:
        connection.request("GET", route + "?" + urlencode({**query, "path": remote}), headers=_headers(credential, headers))
        response = connection.getresponse()
        if response.status not in (200, 206):
            _answer(response, credential)
        if response.status == 200:
            received = 0
            _keep(version, response.getheader("ETag"))
        total = received + int(response.getheader("Content-Length") or "0")
        progress = _Progress(total)
        flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | (os.O_APPEND if received else os.O_TRUNC)
        with os.fdopen(os.open(partial, flags, 0o600), "wb") as out:
            while data := response.read(CHUNK):
                out.write(data)
                received += len(data)
                progress.update(received)
        progress.done(received)
        if received != total:
            raise http.client.IncompleteRead(b"", total - received)
    except BaseException as exc:
        if isinstance(exc, (OSError, http.client.HTTPException)) and total is not None:
            raise transport.RequestFailure("vm_download_incomplete", details={"message": f"Copied {received} of {total} bytes "
                                           f"into {partial}; run the same command with --continue to go on from there."}) from None
        if isinstance(exc, (OSError, http.client.HTTPException)):
            raise transport.RequestFailure("api_connection_failed") from None
        raise
    finally:
        connection.close()
    os.replace(partial, target)
    version.unlink(missing_ok=True)
    with target.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    print(json.dumps({"path": remote, "bytes": received, "sha256": digest, "output": str(target)}))
    return 0


def _keep(version: Path, etag: str | None) -> None:
    """Keeps the version a new download starts from, for --continue; one with none can't be continued."""
    version.unlink(missing_ok=True)
    if etag and len(etag) <= 256:
        with os.fdopen(os.open(version, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600), "w") as out:
            out.write(etag)


def _download_folder(credential: Credential, target_query: str, remote: str, target: Path) -> int:
    if not hasattr(tarfile, "data_filter"):
        raise CliError("python_too_old", "Copying a folder from a VM needs Python 3.11.4 or newer, or the compiled oo.")
    if target.exists() or target.is_symlink():
        raise transport.RequestFailure("api_output_exists", details={"message": f"{target} exists: a folder goes to a new one."})
    staging = Path(tempfile.mkdtemp(prefix=".oo-cp-", dir=target.parent))
    connection = _connect(credential)
    try:
        connection.request("GET", target_query, headers=_headers(credential, {}))
        response = connection.getresponse()
        if response.status != 200:
            _answer(response, credential)
        with tarfile.open(fileobj=response, mode="r|") as archive:
            archive.extractall(staging, filter="data")
        # The tar's end can come before the Sunport says the folder was whole: it cuts the answer off when the VM's tar
        # failed, as on a file it couldn't read, so what follows is read to the end first.
        while response.read(CHUNK):
            pass
        # The VM's tar holds the one folder asked for.
        os.rename(staging / PurePosixPath(remote).name, target)
    except (OSError, http.client.HTTPException, tarfile.TarError):
        raise transport.RequestFailure("vm_download_incomplete", details={
            "message": "The folder did not arrive whole; nothing was kept. Copy it again."}) from None
    finally:
        connection.close()
        shutil.rmtree(staging, ignore_errors=True)
    print(json.dumps({"path": remote, "output": str(target)}))
    return 0


def _connect(credential: Credential) -> http.client.HTTPConnection:
    origin = urlsplit(credential.origin)
    if origin.scheme == "https":
        return http.client.HTTPSConnection(origin.hostname, origin.port, timeout=TIMEOUT, context=ssl.create_default_context())
    return http.client.HTTPConnection(origin.hostname, origin.port, timeout=TIMEOUT)


def _headers(credential: Credential, extra: dict) -> dict:
    return {"Accept": "*/*", "User-Agent": "oo-cli", "Authorization": f"Bearer {credential.token}", **extra}


def _answer(response: http.client.HTTPResponse, credential: Credential) -> dict:
    """A JSON answer, or the API's refusal as any other command reports it."""
    raw = response.read(64 * 1024)
    if transport.contains_secret(raw, credential.token):
        raise transport.RequestFailure("api_secret_output_rejected")
    try:
        body = transport.decode_json(raw)
    except (ValueError, UnicodeError):
        body = None
    if 200 <= response.status < 300 and isinstance(body, dict):
        return body
    details: dict = {"status": response.status}
    if body is not None:
        details["body"] = body
    raise transport.RequestFailure(transport.http_error_code(response.status), details=details)


class _Progress:
    """How far a copy got, on a terminal's stderr; nothing anywhere else."""

    def __init__(self, total: int) -> None:
        self.total, self.shown, self.on = total, 0.0, sys.stderr.isatty()

    def update(self, done: int) -> None:
        if self.on and time.monotonic() - self.shown >= 0.5:
            self.shown = time.monotonic()
            print(f"\r{_size(done)} of {_size(self.total)} ({done * 100 // max(self.total, 1)}%)", end="", file=sys.stderr, flush=True)

    def done(self, done: int) -> None:
        if self.on and self.shown:
            print(f"\r{_size(done)} of {_size(self.total)}", file=sys.stderr, flush=True)


def _size(count: int) -> str:
    if count < 1024:
        return f"{count} bytes"
    amount = count / 1024
    for unit in ("KiB", "MiB"):
        if amount < 1024:
            return f"{amount:.1f} {unit}"
        amount /= 1024
    return f"{amount:.1f} GiB"
