"""Whether a Slack app's bot token and app-level token work and are one app's.

Clem's bots and every agent's are checked by this one module before a token is used. Each token goes to Slack alone,
and no error carries it.
"""

from __future__ import annotations

import json
import re
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

# How long Slack has to answer, as for the other chat apps' checks.
TIMEOUT_SECONDS = 10


class SlackTokenError(Exception):
    """Slack refused a token (token_rejected, app_token_rejected) or wasn't reached (provider_unreachable)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def check(bot_token: str, app_token: str | None = None) -> dict[str, str]:
    """The bot's user id, name, Slack workspace and bot id, once Slack takes the bot token and, when given, the
    app-level token of the same app (Socket Mode's, with connections:write)."""
    bot = _call("auth.test", bot_token)
    if not bot.get("bot_id"):
        raise SlackTokenError("token_rejected", "this Slack token is not a bot token")
    if app_token is not None:
        # Two tokens of different apps both work, but OpenClaw drops every event of such a pair; it reads the app
        # from an app-level token as this does (parseApiAppIdFromAppToken).
        app = re.match(r"xapp-\d-([A-Za-z0-9]+)-", app_token)
        bot_app = str(bot.get("app_id") or "").upper()
        if app and bot_app and app.group(1).upper() != bot_app:
            raise SlackTokenError("app_token_rejected", "the app-level token is another Slack app's than the bot "
                                  "token's; take both from the same app")
        try:
            _call("apps.connections.open", app_token)
        except SlackTokenError as error:
            if error.code != "token_rejected":
                raise
            raise SlackTokenError("app_token_rejected",
                                  "Slack did not accept the app-level token; it needs the connections:write scope") from None
    return {"id": str(bot.get("user_id") or ""), "username": str(bot.get("user") or ""),
            "team": str(bot.get("team_id") or ""), "bot_id": str(bot.get("bot_id") or "")}


def app_of(bot_token: str, bot_id: str) -> str:
    """The Slack app a bot belongs to, which a link that opens a direct message with the bot names
    (slack.com/app_redirect). Slack's auth.test doesn't say it; bots.info does, with users:read. Empty when Slack
    doesn't say: a link then can't be made, and nothing else depends on it."""
    if not re.fullmatch(r"B[A-Z0-9]{2,31}", bot_id):
        return ""
    try:
        bot = _call("bots.info", bot_token, {"bot": bot_id}).get("bot")
    except Exception:  # noqa: BLE001 - also a connection Slack drops mid-answer, which _call doesn't wrap.
        return ""
    app = str(bot.get("app_id") or "") if isinstance(bot, dict) else ""
    return app if re.fullmatch(r"A[A-Z0-9]{2,31}", app) else ""


def _call(method: str, token: str, params: dict[str, str] | None = None) -> dict[str, Any]:
    request = urllib.request.Request(
        f"https://slack.com/api/{method}",
        data=urllib.parse.urlencode(params or {}).encode("ascii"),
        method="POST",
        headers={"Accept": "application/json", "Authorization": f"Bearer {token}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            body = json.loads(response.read(65536) or b"{}")
    except urllib.error.HTTPError as exc:
        raise SlackTokenError("token_rejected", f"Slack did not accept this token (HTTP {exc.code})") from None
    except (urllib.error.URLError, TimeoutError, ValueError):
        raise SlackTokenError("provider_unreachable", "Slack could not be reached to check the token") from None
    if not isinstance(body, dict) or body.get("ok") is not True:
        reason = str(body.get("error") or "") if isinstance(body, dict) else ""
        detail = f" ({reason})" if re.fullmatch(r"[a-z_]{1,64}", reason) else ""
        raise SlackTokenError("token_rejected", f"Slack did not accept this token{detail}")
    return body
