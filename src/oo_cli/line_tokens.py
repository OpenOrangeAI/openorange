"""Whether a LINE bot's channel access token works, who the bot is, and where LINE sends its messages.

Lives here with slack_tokens and discord_tokens. The token goes to LINE alone, and no error carries it.
"""

from __future__ import annotations

import http.client
import json
import time
from typing import Any
import urllib.error
import urllib.request

# How long LINE has to answer, as for the other chat apps' checks.
TIMEOUT_SECONDS = 10
API = "https://api.line.me/v2/bot"
# How often LINE's test of a new webhook is asked again while the listener isn't there yet, and how long between:
# LINE takes 60 tests an hour for a bot. A new container takes a moment to open its port (LINE can't connect), and an
# OpenClaw gateway that just restarted answers for a moment that the path isn't there or that it is still starting.
WEBHOOK_TRIES = 4
WEBHOOK_WAIT_SECONDS = 5
_WEBHOOK_STARTING = frozenset({404, 502, 503})
_CONSOLE = "the LINE Developers Console (the bot's channel, Messaging API tab)"


class LineTokenError(Exception):
    """LINE refused the token (token_rejected), wasn't reached (provider_unreachable), or refused the webhook address
    (webhook_refused)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def check(token: str) -> dict[str, str]:
    """The bot's user ID and the ID people add it by (its basic ID, without the @), once LINE takes the token."""
    bot = _get("/info", token)
    user = bot.get("userId")
    if not isinstance(user, str) or not user:
        raise LineTokenError("provider_unreachable", "LINE could not be reached to check the token")
    basic = bot.get("basicId")
    return {"id": user, "username": basic.removeprefix("@") if isinstance(basic, str) else ""}


def set_webhook(token: str, url: str) -> None:
    """Has LINE send the bot's messages to ``url`` (HTTPS, 500 characters at most). LINE may take a minute to use it."""
    _call("/channel/webhook/endpoint", token, method="PUT", body={"endpoint": url})


def webhook(token: str) -> dict[str, Any]:
    """Where LINE sends the bot's messages, and whether it sends them at all: `endpoint` (None when none is set) and
    `active`, the channel's "Use webhook" switch, which only the LINE Developers Console changes."""
    try:
        state = _call("/channel/webhook/endpoint", token)
    except LineTokenError as error:
        if error.code == "webhook_missing":
            return {"endpoint": None, "active": False}
        raise
    endpoint = state.get("endpoint")
    return {"endpoint": endpoint if isinstance(endpoint, str) else None, "active": state.get("active") is True}


def try_webhook(token: str, url: str | None = None) -> dict[str, Any]:
    """Has LINE send a test to ``url``, or to the address it has for the bot: `success`, the HTTP `status` the
    address answered (0 when it gave none), and LINE's own `reason` and `detail` (OK, COULD_NOT_CONNECT,
    REQUEST_TIMEOUT, ERROR_STATUS_CODE with the status, UNCLASSIFIED). LINE takes 60 of these an hour for a bot."""
    result = _call("/channel/webhook/test", token, method="POST", body={"endpoint": url} if url else {})
    detail = str(result.get("detail") or "")
    # LINE gives the status as a number, and again as the detail's text: either says it.
    status = result.get("statusCode")
    if type(status) is not int or status <= 0:
        status = int(detail) if detail.isdigit() else 0
    return {"success": result.get("success") is True, "status": status, "reason": str(result.get("reason") or ""),
            "detail": detail}


def point_webhook(token: str, url: str) -> tuple[str, str | None]:
    """Has LINE send the bot's messages to ``url``, then has LINE try it. Returns what came of it (`ok`, `off`,
    `secret_mismatch`, `unreachable`, `refused`, `unchecked`), and what the bot's owner does next where LINE doesn't
    reach the bot yet. The bot stays connected either way: every case here is mended at LINE or by connecting again,
    and the answer says which.

    LINE signs its test with the channel secret, and the listener answers 401 to a signature that isn't its own: the
    only check there is of the secret, which LINE has no call for."""
    by_hand = f"Set the Webhook URL to {url} in {_CONSOLE}"
    try:
        set_webhook(token, url)
        active = webhook(token)["active"]
        for attempt in range(WEBHOOK_TRIES):
            tried = try_webhook(token, url)
            starting = tried["reason"] == "COULD_NOT_CONNECT" or tried["status"] in _WEBHOOK_STARTING
            if tried["success"] or not starting or attempt == WEBHOOK_TRIES - 1:
                break
            time.sleep(WEBHOOK_WAIT_SECONDS)
    except LineTokenError as error:
        if error.code == "webhook_refused":
            return "refused", f"LINE didn't take the webhook address. {by_hand}"
        return "unchecked", f"LINE couldn't be asked to use the webhook address ({error}). {by_hand}"
    if not tried["success"]:
        if tried["status"] == 401:
            return "secret_mismatch", ("The channel secret isn't this bot's: its test message failed the signature check."
                                       " Connect the bot again with the channel secret from its Basic settings in the"
                                       " LINE Developers Console")
        said = " ".join(part for part in (tried["reason"], tried["detail"]) if part) or "no reason given"
        return "unreachable", (f"LINE couldn't reach the bot at {url} ({said}). Check that this Sunport's web address"
                               " opens from the internet, then connect the bot again")
    if not active:
        return "off", f"Turn on Use webhook in {_CONSOLE}: LINE sends the bot no messages until then"
    return "ok", None


def _get(path: str, token: str) -> dict[str, Any]:
    return _call(path, token)


def _call(path: str, token: str, *, method: str = "GET", body: dict[str, Any] | None = None) -> dict[str, Any]:
    request = urllib.request.Request(
        f"{API}{path}", method=method, data=None if body is None else json.dumps(body).encode(),
        headers={"Accept": "application/json", "Authorization": f"Bearer {token}",
                 **({} if body is None else {"Content-Type": "application/json"})},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            body = json.loads(response.read(65536) or b"{}")
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise LineTokenError("token_rejected", "LINE did not accept this channel access token") from None
        if path.startswith("/channel/webhook/") and exc.code == 400:
            raise LineTokenError("webhook_refused", "LINE did not accept the webhook address") from None
        if path.startswith("/channel/webhook/") and exc.code == 404:
            raise LineTokenError("webhook_missing", "the LINE bot has no webhook address") from None
        raise LineTokenError("provider_unreachable",
                             f"LINE could not be reached to check the token (HTTP {exc.code})") from None
    except (OSError, http.client.HTTPException, ValueError):
        # No answer, a connection LINE dropped part way, or an answer that isn't JSON.
        raise LineTokenError("provider_unreachable", "LINE could not be reached to check the token") from None
    if not isinstance(body, dict):
        raise LineTokenError("provider_unreachable", "LINE could not be reached to check the token")
    return body
