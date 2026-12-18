"""Resume instructions for multipart copies, before sending data and on interruption."""

import json
import shlex
import sys


def resume_command(command: list[str], upload_id: str, args) -> str:
    return shlex.join([*command, "--continue", "--upload-id", upload_id, "--", args.source, args.destination])


def announce(event: str, upload_id: str, command: str) -> None:
    if sys.stderr.isatty():
        message = "Upload interrupted" if event == "upload_interrupted" else "Upload ready"
        print(f"{message} ({upload_id}). Continue with {command}.", file=sys.stderr, flush=True)
    else:
        print(json.dumps({"event": event, "uploadId": upload_id, "command": command}), file=sys.stderr, flush=True)
