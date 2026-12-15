"""How oo shows text that a person, an agent, a VM or an outside service wrote, so none of it drives the terminal."""

from __future__ import annotations

import json
import re
import unicodedata

# DEL and the C1 controls, which json.dumps leaves raw without ensure_ascii (it escapes C0 itself): the characters the
# transport keeps off stdout on its raw path (transport._reject_controls).
CONTROLS = re.compile("[\x7f-\x9f]")


def printable(value) -> str:
    """Text from the Sunport, such as an agent's reason, with control and format characters escaped for the terminal."""
    return "".join(json.dumps(character)[1:-1] if unicodedata.category(character) in ("Cc", "Cf") else character
                   for character in str(value))


def dumps(value, **options) -> str:
    """JSON as oo prints it: text in any script as it is, and DEL and C1 controls escaped as C0 controls are. It parses
    to the same value."""
    return CONTROLS.sub(lambda match: f"\\u{ord(match[0]):04x}", json.dumps(value, ensure_ascii=False, **options))
