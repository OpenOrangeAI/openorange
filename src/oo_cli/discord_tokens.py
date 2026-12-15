"""Whether a Discord bot's token works and its bot may read what people write.

Lives here with slack_tokens. The token goes to Discord alone, and no error carries it.
"""

from __future__ import annotations

import json
from typing import Any
import urllib.error
import urllib.request

# How long Discord has to answer, as for the other chat apps' checks.
TIMEOUT_SECONDS = 10
# Discord's edge refuses urllib's own User-Agent, and its API asks for this form of one.
USER_AGENT = "DiscordBot (https://openorange.ai, 1.0)"
# An application's flags: Message Content Intent, on, or on until the bot is in 100 servers (Limited). Discord refuses
# a gateway connection that asks for the intent without it, and both runtimes ask.
MESSAGE_CONTENT = (1 << 18) | (1 << 19)


class DiscordTokenError(Exception):
    """Discord refused the token (token_rejected), wasn't reached (provider_unreachable), or the bot's application
    has Message Content Intent off (message_content_off)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def check(token: str) -> dict[str, str]:
    """The bot's name and its application's id, once Discord takes the token as a bot's and the application has
    Message Content Intent on. An invite link names the application, whose id is the bot's own but on the oldest bots."""
    bot = _get("/users/@me", token)
    if bot.get("bot") is not True:
        raise DiscordTokenError("token_rejected", "this Discord token is not a bot's")
    application = _get("/oauth2/applications/@me", token)
    flags = application.get("flags")
    if not isinstance(flags, int) or not flags & MESSAGE_CONTENT:
        raise DiscordTokenError("message_content_off", "turn on Message Content Intent under the bot's Privileged "
                                "Gateway Intents in Discord's Developer Portal, then connect it again")
    return {"id": str(application.get("id") or ""), "username": str(bot.get("username") or "")}


def _get(path: str, token: str) -> dict[str, Any]:
    request = urllib.request.Request(
        f"https://discord.com/api/v10{path}",
        headers={"Accept": "application/json", "Authorization": f"Bot {token}", "User-Agent": USER_AGENT},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            body = json.loads(response.read(65536) or b"{}")
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise DiscordTokenError("token_rejected", "Discord did not accept this token") from None
        raise DiscordTokenError("provider_unreachable",
                                f"Discord could not be reached to check the token (HTTP {exc.code})") from None
    except (urllib.error.URLError, TimeoutError, ValueError):
        raise DiscordTokenError("provider_unreachable", "Discord could not be reached to check the token") from None
    if not isinstance(body, dict):
        raise DiscordTokenError("provider_unreachable", "Discord could not be reached to check the token")
    return body
