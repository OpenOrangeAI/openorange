"""The app's bot check: a proof-of-work challenge from /api/pow, solved before a trial request."""

from __future__ import annotations

import base64
import hashlib
import json
import re

from .errors import CliError


def solve_pow(challenge: dict) -> dict:
    salt, expected, signature, maximum = (challenge.get(key) for key in ("salt", "challenge", "signature", "maxNumber"))
    if challenge.get("algorithm") != "SHA-256" or not isinstance(salt, str) or len(salt) > 128 \
            or not isinstance(expected, str) or not re.fullmatch(r"[a-f0-9]{64}", expected) \
            or not isinstance(signature, str) or not re.fullmatch(r"[a-f0-9]{64}", signature) \
            or type(maximum) is not int or not 0 <= maximum <= 150_000:
        raise CliError("invalid_challenge", "The sign-up service returned an invalid challenge.")
    for number in range(maximum + 1):
        if hashlib.sha256((salt + str(number)).encode()).hexdigest() == expected:
            return {"salt": salt, "number": number, "challenge": expected, "signature": signature}
    raise CliError("invalid_challenge", "The sign-up challenge could not be solved.")


def pow_header(challenge: dict) -> str:
    """The solution as the X-OpenOrange-Pow header: unpadded base64url of its JSON."""
    solution = json.dumps(solve_pow(challenge), separators=(",", ":")).encode()
    return "X-OpenOrange-Pow: " + base64.urlsafe_b64encode(solution).decode().rstrip("=")
