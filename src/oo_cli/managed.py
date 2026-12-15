"""Whether this oo runs with an identity its runtime gave it, never a person's saved login."""

from __future__ import annotations

import os

# A provisioned agent's protected credential file (credentials.py).
AGENT_CREDENTIAL_ENV = "OPENORANGE_API_TOKEN_FILE"
# The credential Clem's runtime gives one run's commands, in place of Clem's own key (credentials.py).
RUN_CREDENTIAL_ENV = "OPENORANGE_RUN_CREDENTIAL"
# Where a runtime keeps that credential for commands that outlive their environment: an agent tool's runner names
# each run's in this file in turn, and nothing between runs; an OpenClaw gateway's plugin names the credential of the
# run that holds a background command's work, and removes the file once that run's access ends.
RUN_CREDENTIAL_FILE_ENV = "OPENORANGE_RUN_CREDENTIAL_FILE"


def run_credential() -> str | None:
    """The run's credential as its runtime gave it: empty when it gave none for this turn, None when no runtime did."""
    if RUN_CREDENTIAL_FILE_ENV in os.environ:
        try:
            with open(os.environ[RUN_CREDENTIAL_FILE_ENV], encoding="utf-8") as file:
                return file.read(64 * 1024).strip()
        except (OSError, ValueError):
            return ""
    return os.environ.get(RUN_CREDENTIAL_ENV)


def run_ended() -> bool:
    """Whether the runtime removed the run's credential file, as it does once the run's access ends."""
    path = os.environ.get(RUN_CREDENTIAL_FILE_ENV)
    return bool(path) and not os.path.lexists(path)


def injected() -> bool:
    """Whether a runtime supplies this process's identity, even an empty one."""
    return AGENT_CREDENTIAL_ENV in os.environ or run_credential() is not None


def supplied() -> bool:
    """Whether a runtime supplied an identity that names something."""
    return bool(os.environ.get(AGENT_CREDENTIAL_ENV) or run_credential())
