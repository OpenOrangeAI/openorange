"""Clem's Slack app, or an agent's, filled in: the link that opens Slack's Create dialog with it (slack-app).

The dashboard's Create the Slack app button opens the same link, from the same template (slack_app_template).
"""

from __future__ import annotations

import copy
import json
from urllib.parse import quote

from .display import dumps
from .slack_app_template import SLACK_APP


def manifest(agent_id: str | None = None, display_name: str | None = None) -> dict:
    """Clem's app or, given the agent, an agent's: named after its bot, by its display name or else its id, as
    slackAppManifest makes it."""
    app = copy.deepcopy(SLACK_APP["template"])
    if agent_id is not None:
        name = _name(str(display_name or "").strip() or agent_id)
        app["display_information"].update(SLACK_APP["agentText"], name=name)
        app["features"]["bot_user"]["display_name"] = name
        scopes = app["oauth_config"]["scopes"]
        scopes["bot"] = [scope for scope in scopes["bot"] if scope not in SLACK_APP["clemScopes"]]
    return app


def _name(name: str) -> str:
    """A name cut to Slack's limit in UTF-16 units, as JavaScript counts them, never inside a character."""
    cut, units = "", 0
    for character in name:
        units += len(character.encode("utf-16-le")) // 2
        if units > SLACK_APP["nameMax"]:
            break
        cut += character
    return cut


def link(app: dict) -> str:
    """The link, encoded as the dashboard's encodeURIComponent encodes it."""
    text = json.dumps(app, ensure_ascii=False, separators=(",", ":"))
    return "https://api.slack.com/apps?new_app=1&manifest_json=" + quote(text, safe="!'()*~")


def show(app: dict, json_output: bool) -> int:
    """Print the link, or with --json the link and the manifest; it connects nothing."""
    print(dumps({"link": link(app), "manifest": app}) if json_output else link(app))
    return 0
