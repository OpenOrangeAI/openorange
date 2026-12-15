"""A Buzz bot's key, its public key, and whether an address is a Buzz community's relay.

Lives here with line_tokens and discord_tokens. A Buzz bot's key is a Nostr key (secp256k1, BIP-340), which nobody
issues: the Sunport makes one when a connect brings none. Its public key is what a room's owner gives the Bot role, and Buzz writes both in
bech32 (NIP-19: `nsec1…`, `npub1…`). Signing is the runtime's own (OpenClaw's Buzz plugin); here a public key is only
derived, once per bot, on the Sunport's own host, with Python's integers, which aren't constant-time.
"""

from __future__ import annotations

import json
import secrets
import urllib.parse
import urllib.request

# How long a relay has to answer, as for the other chat apps' checks.
TIMEOUT_SECONDS = 10
# Cloudflare in front of Buzz's hosted communities (*.communities.buzz.xyz) answers urllib's own User-Agent with 403.
USER_AGENT = "oo-cli"
# The link that adds OpenOrange's plugin to Buzz Desktop, for a community that lets in only agents made there, as the
# dashboard gives it.
BUZZ_DESKTOP_INSTALL_LINK = ("buzz://plugin-install?repository=https%3A%2F%2Fgithub.com%2F"
                             "2bb-dev%2Fopenorange-integrations.git&path=packages%2Fbuzz%2Fopenorange-buzz")
# What to do there instead, which a refused connect says and oo's help repeats.
BUZZ_DESKTOP_STEPS = ("Use Buzz Desktop instead, on a computer where oo is signed in: open "
                      f"{BUZZ_DESKTOP_INSTALL_LINK} to add OpenOrange's plugin, then make an agent in Buzz (Agents › "
                      "New agent › Custom, Harness: OpenOrange · while Buzz is open) and mention it. It answers your "
                      "own mentions as Clem while Buzz Desktop is open.")

_P = 2**256 - 2**32 - 977
_N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
_G = (0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
      0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8)
_BECH32 = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
_GENERATOR = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)


class BuzzKeyError(Exception):
    """A key that isn't one (invalid_token), an address no Buzz relay answers at (relay_unreachable) or where
    something else does (not_a_buzz_relay), or a Buzz relay that admits only clients signed in with Buzz
    (relay_requires_federated_identity)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def make_key() -> str:
    """A new bot key, as Buzz writes one (`nsec1…`)."""
    while True:
        secret = secrets.token_bytes(32)
        if 0 < int.from_bytes(secret, "big") < _N:
            return _encode("nsec", secret)


def public_key(key: str) -> str:
    """The public key of a bot key (`nsec1…`, or its 32 bytes in hex), in hex, lower case, as each event carries it."""
    text = key.strip()
    secret = _decode("nsec", text) if text.lower().startswith("nsec1") else _hex_bytes(text)
    scalar = int.from_bytes(secret or b"", "big")
    if secret is None or len(secret) != 32 or not 0 < scalar < _N:
        raise BuzzKeyError("invalid_token", "That isn't a Buzz bot's private key")
    return f"{_multiply(scalar)[0]:064x}"


def npub(public: str) -> str:
    """A public key as Buzz shows it (`npub1…`)."""
    return _encode("npub", bytes.fromhex(public))


def check_relay(relay_url: str) -> str:
    """The relay's own public key (`self`), once its NIP-11 document says it is a Buzz relay, as OpenClaw's Buzz plugin
    reads it before it connects, and one the plugin can join. Only a `wss://` relay, which it asks over HTTPS."""
    parts = urllib.parse.urlsplit(relay_url)
    if parts.scheme != "wss" or not parts.hostname:
        raise BuzzKeyError("not_a_buzz_relay", f"{relay_url} isn't a Buzz community's wss:// relay")
    info = urllib.parse.urlunsplit(("https", parts.netloc, "/", "", ""))
    request = urllib.request.Request(info, headers={"Accept": "application/nostr+json", "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            body = response.read(65536)
    except (OSError, ValueError) as error:
        raise BuzzKeyError("relay_unreachable", f"No Buzz relay answered at {relay_url}") from error
    try:
        document = json.loads(body.decode("utf-8"))
    except ValueError as error:
        raise BuzzKeyError("not_a_buzz_relay", f"{relay_url} isn't a Buzz community's relay") from error
    own = document.get("self") if isinstance(document, dict) else None
    if not (isinstance(own, str) and len(own) == 64 and _hex_bytes(own) is not None):
        raise BuzzKeyError("not_a_buzz_relay", f"{relay_url} isn't a Buzz community's relay")
    # Such a relay answers a WebSocket without a Nostr-Federated-Identity assertion with 401, and OpenClaw's Buzz
    # plugin has no way to attach one: the bot would be connected and never come online. Buzz Desktop's agents can.
    if _requires_federated_identity(document):
        raise BuzzKeyError("relay_requires_federated_identity",
                           f"{relay_url} lets in only agents made in Buzz Desktop, as every community Buzz hosts does, "
                           f"so a bot can't join it, and nothing was changed. {BUZZ_DESKTOP_STEPS}")
    return own.lower()


def _requires_federated_identity(document: dict) -> bool:
    """Whether a relay's NIP-11 document requires NIP-FI, by Buzz's own apps' rule: its `requires_nip_fi` when it says,
    else `limitation.federated_identity`, as a relay without that flag requires what it supports."""
    required = document.get("requires_nip_fi")
    if isinstance(required, bool):
        return required
    limitation = document.get("limitation")
    return isinstance(limitation, dict) and limitation.get("federated_identity") is True


def _add(first: tuple[int, int] | None, second: tuple[int, int] | None) -> tuple[int, int] | None:
    """Two points' sum on secp256k1; None is the point at infinity."""
    if first is None:
        return second
    if second is None:
        return first
    if first[0] == second[0] and (first[1] + second[1]) % _P == 0:
        return None
    if first == second:
        slope = 3 * first[0] * first[0] * pow(2 * first[1], _P - 2, _P) % _P
    else:
        slope = (second[1] - first[1]) * pow(second[0] - first[0], _P - 2, _P) % _P
    x = (slope * slope - first[0] - second[0]) % _P
    return x, (slope * (first[0] - x) - first[1]) % _P


def _multiply(scalar: int) -> tuple[int, int]:
    """``scalar``·G, by a Montgomery ladder: an addition and a doubling for each of the 256 bits."""
    low: tuple[int, int] | None = None
    high: tuple[int, int] | None = _G
    for bit in range(255, -1, -1):
        if (scalar >> bit) & 1:
            low, high = _add(low, high), _add(high, high)
        else:
            low, high = _add(low, low), _add(low, high)
    assert low is not None
    return low


def _hex_bytes(text: str) -> bytes | None:
    try:
        return bytes.fromhex(text) if len(text) == 64 else None
    except ValueError:
        return None


def _polymod(values: list[int]) -> int:
    check = 1
    for value in values:
        top = check >> 25
        check = (check & 0x1FFFFFF) << 5 ^ value
        for bit, generator in enumerate(_GENERATOR):
            check ^= generator if (top >> bit) & 1 else 0
    return check


def _prefix_values(prefix: str) -> list[int]:
    return [ord(char) >> 5 for char in prefix] + [0] + [ord(char) & 31 for char in prefix]


def _convert(data: list[int], source: int, target: int, pad: bool) -> list[int] | None:
    carry, bits, out = 0, 0, []
    for value in data:
        carry = (carry << source | value) & ((1 << (source + target)) - 1)
        bits += source
        while bits >= target:
            bits -= target
            out.append(carry >> bits & ((1 << target) - 1))
    if pad and bits:
        out.append(carry << (target - bits) & ((1 << target) - 1))
    elif not pad and (bits >= source or carry & ((1 << bits) - 1)):
        return None
    return out


def _encode(prefix: str, data: bytes) -> str:
    words = _convert(list(data), 8, 5, True) or []
    check = _polymod(_prefix_values(prefix) + words + [0] * 6) ^ 1
    return f"{prefix}1" + "".join(_BECH32[value] for value in words + [check >> 5 * (5 - i) & 31 for i in range(6)])


def _decode(prefix: str, text: str) -> bytes | None:
    """The bytes a bech32 string with this prefix carries (BIP-173); None when its checksum or padding fails."""
    if text != text.lower() and text != text.upper():
        return None
    text = text.lower()
    if not text.startswith(f"{prefix}1"):
        return None
    words = [_BECH32.find(char) for char in text[len(prefix) + 1:]]
    if len(words) < 6 or -1 in words or _polymod(_prefix_values(prefix) + words) != 1:
        return None
    data = _convert(words[:-6], 5, 8, False)
    return bytes(data) if data is not None else None
