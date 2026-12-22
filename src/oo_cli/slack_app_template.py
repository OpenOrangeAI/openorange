"""Clem's Slack app, and what an agent's says instead, as oo reads them: a generated copy, never edited by hand.
"""

import json

SLACK_APP = json.loads("""
{
  "template": {
    "display_information": {
      "name": "Clem",
      "description": "Clem, the AI admin of your OpenOrange Sunport",
      "background_color": "#191817",
      "long_description": "Clem is the AI admin of your OpenOrange Sunport, a private cloud for your team's agents. Message Clem directly, or mention @clem in a channel it's in, to check on your agents, Sunport and jobs, get answers, and take care of everyday admin. Clem acts for each person with their own OpenOrange permissions, and asks before anything risky. Learn more at openorange.ai."
    },
    "features": {
      "bot_user": {
        "display_name": "Clem",
        "always_online": true
      },
      "app_home": {
        "home_tab_enabled": false,
        "messages_tab_enabled": true,
        "messages_tab_read_only_enabled": false
      }
    },
    "oauth_config": {
      "scopes": {
        "bot": [
          "app_mentions:read",
          "channels:history",
          "channels:read",
          "chat:write",
          "chat:write.customize",
          "files:read",
          "files:write",
          "groups:history",
          "groups:read",
          "im:history",
          "im:read",
          "im:write",
          "mpim:history",
          "mpim:read",
          "reactions:write",
          "users:read"
        ]
      }
    },
    "settings": {
      "socket_mode_enabled": true,
      "token_rotation_enabled": false,
      "org_deploy_enabled": false,
      "event_subscriptions": {
        "bot_events": [
          "app_mention",
          "message.channels",
          "message.groups",
          "message.im",
          "message.mpim"
        ]
      }
    }
  },
  "agentText": {
    "description": "An AI agent on your OpenOrange Sunport",
    "long_description": "An AI agent on your team's OpenOrange Sunport, a private cloud for your team's agents. Message it directly, or mention it in a channel it's in. It answers only the people your Sunport lets message it. Learn more at openorange.ai."
  },
  "clemScopes": [
    "chat:write.customize"
  ],
  "nameMax": 35
}
""")
