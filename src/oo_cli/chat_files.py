"""Files sent with oo chat send --file, as the dashboard's chat sends them.

One the chat takes with the message goes with it, uploaded as oo files upload does (_with_message): no video, and in a
chat that sends links up to the upload limit, in any other within the inline limits every chat takes. Any other goes
into the agent's own files on its VM, into its workspace's chat-files folder under a name nothing there has (the API's
files route with for=chat, as oo vm cp copies), and the message names it there for the agent in a line of its text,
which every runtime reads, and keeps it in its metadata, from which the chat shows it as the agent's file. In a group it
goes to each of its agents with files of their own the sender reaches.
"""

from __future__ import annotations

import mimetypes
import os
import sys
from pathlib import Path
from urllib.parse import quote

from . import transport, vm_files
from .credentials import Credential
from .errors import CliError

MIB = 1024 * 1024
# The largest chat upload, as the API takes it and oo files upload sends it: what goes with a message in a chat that
# sends links.
UPLOAD_BYTES = 8 * MIB
# What every chat takes with a message inline, as the API limits it (how many files, each one's size and their
# total): past them only a chat that sends links takes its files.
INLINE_FILES, INLINE_BYTES, INLINE_TOTAL_BYTES = 5, 5 * MIB, 10 * MIB
METADATA = "workspace_files"


def _check_path(local: Path) -> None:
    if not local.is_file() or not os.access(local, os.R_OK):
        raise CliError("invalid_arguments", f"No readable file at {local}.")


def prepare(credential: Credential, thread_id: str, paths: list[str], attached: int = 0) -> tuple[list[str], list[dict]]:
    """The files' attachment IDs, for those that go with the message beside `attached` uploads, and where the others
    went in agents' files. The conversation is read once a file doesn't fit inline: it names the agents, and whether
    the chat sends links."""
    files = [Path(path) for path in paths]
    for local in files:
        _check_path(local)

    attachments: list[str] = []
    placed: list[dict] = []
    thread: dict | None = None
    count, total = attached, 0
    for local in files:
        # A later path may have changed while an earlier file was uploading.
        _check_path(local)
        mime = mimetypes.guess_type(local.name)[0] or "application/octet-stream"
        size = local.stat().st_size
        if thread is None and not _with_message(mime, size, count, total, links=False):
            thread = _thread(credential, thread_id)
        if _with_message(mime, size, count, total, links=thread is not None and _takes_links(thread)):
            attachments.append(_upload(credential, local, mime))
            count, total = count + 1, total + size
            continue
        agents = _agents(thread)
        took = []
        for agent in agents:
            try:
                took.append(vm_files.place_chat_file(credential, agent, local))
            except transport.RequestFailure as failure:
                # In a group, an agent with no files the sender reaches goes without; the others take it.
                if len(agents) == 1 or failure.details.get("status") not in (403, 404, 409):
                    raise
                print(f"{local.name} didn't go to {agent}: {_reason(failure)}", file=sys.stderr)
                continue
            placed.append({"agent_id": agent, "path": took[-1]["path"], "name": local.name, "mime_type": mime,
                           "size_bytes": size})
        if not took:
            raise CliError("chat_files_unreachable", f"None of the group's agents has files you reach for {local.name}.")
    return attachments, placed


def message(content: str, placed: list[dict], metadata: dict | None = None) -> tuple[str, dict | None]:
    """The message's text with the lines that name its files in agents' files, and those files in its metadata."""
    if not placed:
        return content, metadata
    several = len({file["agent_id"] for file in placed}) > 1
    lines = "\n".join(f"[File in {file['agent_id'] + chr(39) + 's' if several else 'your'} workspace: {file['path']} "
                      f"({file['name']}, {file['mime_type']}, {file['size_bytes']} bytes)]" for file in placed)
    return "\n\n".join(part for part in (content, lines) if part), {**(metadata or {}), METADATA: placed}


def _upload(credential: Credential, local: Path, mime: str) -> str:
    """One file that goes with the message, as oo files upload sends it: its attachment ID."""
    body = transport.decode_json(transport.run_buffered(transport.Request(
        method="POST", path="/api/v1/chat/attachments", base_url=credential.origin, token=credential.token,
        body_source="@" + str(local), content_type="application/octet-stream",
        headers=("x-openorange-file-name=" + quote(local.name, safe=""), "x-openorange-mime-type=" + mime),
        max_body_bytes=UPLOAD_BYTES)))
    attachment = body.get("attachment") if isinstance(body, dict) else None
    if not isinstance(attachment, dict) or not isinstance(attachment.get("id"), str):
        raise CliError("chat_attachment_unreadable", "The Sunport's answer named no attachment.")
    return attachment["id"]


def _with_message(mime: str, size: int, count: int, total: int, links: bool) -> bool:
    """Whether a file goes with a message that already has `count` files of `total` bytes: never a video; in a chat that
    sends links, one up to UPLOAD_BYTES; in any other, only while the message stays within the inline limits."""
    if mime.startswith("video/"):
        return False
    if links:
        return size <= UPLOAD_BYTES
    return size <= INLINE_BYTES and count < INLINE_FILES and total + size <= INLINE_TOTAL_BYTES


def _takes_links(thread: dict) -> bool:
    """Whether the chat sends files past the inline limits as links, as the API's messages route does: a full-access chat
    with an OpenClaw agent. A group's message asks an agent oo doesn't know, so a group keeps the inline limits."""
    return thread.get("kind") != "group" and thread.get("runtime_kind") == "openclaw" and thread.get("mode") == "full_access"


def _thread(credential: Credential, thread_id: str) -> dict:
    """The conversation, as its own read gives it."""
    body = transport.decode_json(transport.run_buffered(transport.Request(
        method="GET", path=f"/api/v1/chat/threads/{quote(thread_id, safe='')}?fields=thread", base_url=credential.origin,
        token=credential.token)))
    thread = body.get("thread") if isinstance(body, dict) else None
    if not isinstance(thread, dict):
        raise CliError("chat_thread_unreadable", "The Sunport's answer held no conversation.")
    return thread


def _agents(thread: dict) -> list[str]:
    """The conversation's agent, or a group's agents."""
    if thread.get("kind") == "group":
        agents = [agent["id"] for agent in thread.get("agents") or [] if isinstance(agent, dict) and isinstance(agent.get("id"), str)]
    else:
        agents = [thread["agent_id"]] if isinstance(thread.get("agent_id"), str) else []
    if not agents:
        raise CliError("chat_files_unreachable", "This conversation has no agent to put a file in the files of.")
    return agents


def _reason(failure: transport.RequestFailure) -> str:
    body = failure.details.get("body")
    said = body.get("message") or body.get("error") if isinstance(body, dict) else None
    return said if isinstance(said, str) else failure.code
