"""The old names oo still reads, sends or prints, beside their new ones.

The customer's environment is a Sunport, no longer an "instance" or "workspace", and its AI admin is Clem.
oo ships on its own, to people's computers and inside agent runtimes, so it keeps its few old names here
rather than in the server's table. Nothing is renamed by
pattern: a name that isn't listed here isn't mapped.
"""

from __future__ import annotations

from .errors import CliError

# JSON output: scripts written before the rename read the Sunport's address under this key, so oo prints it
# beside `sunport` until every Sunport runs the rename.
SUNPORT_OUTPUT_KEY = "instance"

# Codes in oo's JSON output: scripts written before the rename compare them, so oo prints the old one until every
# Sunport runs the rename (new → printed). Its messages use the new words.
OUTPUT_CODES = {"sunport_required": "instance_required", "invalid_sunport": "invalid_instance",
                "sunport_too_old": "workspace_too_old"}

# Response keys: the new one, and the old one that Sunports and Apps from before the rename answer with.
RESPONSE_KEYS = {
    "sunport": "instance",
    "sunport_registration_id": "workspace_id",
    "localClem": "localOperator",
    "sunportAccess": "workspaceAccess",  # old-names
}

# Permission actions and resource kinds that had a name before the rename: an API key or grant made before it may
# name the old one, and a Sunport from before it lists it. oo sends grants under these old names for good: a
# Sunport from before the rename accepts only them, and one since reads them as the new. Only the names listed
# here are mapped, the ones the rename changed: an action added since, like sunport.observe, never had an old name
# and goes out under its own.
PERMISSION_ACTIONS = {"instance.manage": "sunport.manage", "instance.read": "sunport.read",
                      "instance.root": "sunport.root", "instance.*": "sunport.*"}
PERMISSION_RESOURCES = {"instances": "sunports"}

# The Linux keychain attribute an older oo saved a login under. oo still finds it there, for good.
KEYCHAIN_ATTRIBUTE = "instance"

# Where a Sunport from before the rename lists Clem's changes that wait for a click.
CLEM_ACTIONS_PATH = "/api/v1/operator-actions"

# The chat run's SSE frame name the API still sends to regular API clients.
LEGACY_CHAT_EVENT = "operator-chat"  # old-names

# The low-balance alert's amount, in cents. A Sunport before v1.4.240 takes it only under this key; one since takes
# belowUsd, in dollars, as well. oo sends it until every Sunport runs v1.4.240 or later, then belowUsd.
BALANCE_ALERT_KEY = "belowJu"


def read(response: dict, key: str):
    """The value under its new key, or under its old one from a Sunport or App from before the rename."""
    old = response.get(RESPONSE_KEYS[key])
    value = response.get(key, old)
    if old is not None and value != old:
        raise CliError("conflicting_names", f"The response gives {key} twice, with different values.")
    return value
