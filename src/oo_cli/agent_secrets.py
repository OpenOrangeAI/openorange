"""`oo secrets`: an agent's secrets.

A secret is an API key, token, password or credential file a person gives an agent. The Sunport keeps it encrypted
and puts it on the agent's own VM, where the agent's commands get it as an environment variable from their next run;
a file's variable holds its path there. Nothing ever shows a value again. A value comes from standard input or --file,
never from the command's arguments, which other users of the machine can see. A secret is for the whole agent, or
just for you (--for-me): your own, which the agent uses only in your own conversations with it. `link` makes you a
one-time link to type a secret in on your phone instead, which Clem sends you privately when you ask it to. `request`
asks a person for a secret you never see: they type it into their own signed-in Settings > Approvals. A key can come
from your own 1Password instead (`1password connect`, then `set --from-1password op://...`): the Sunport keeps its
secret reference and reads the value at every delivery and once a day, so a change there reaches the agent. An agent
connected from elsewhere asks its owner to let it use theirs (`1password connect --link`): it then browses it and sets
keys from it for the whole agent, as its owner, by reference alone.
"""

from __future__ import annotations

import base64
import getpass
import sys
from pathlib import Path
from urllib.parse import quote, urlencode

from . import agent_models, agents, auth, confirm, sunport, transport
from .errors import CliError

KEY_MAX_BYTES = 32 * 1024
FILE_MAX_BYTES = 64 * 1024
TOKEN_MAX_BYTES = 4096


def add_parsers(groups, connection) -> None:
    secrets = groups.add_parser("secrets", parents=[connection], help="an agent's secrets: set, list and remove them, never shown",
                                description=(
        "Give an agent the secrets its tools need: API keys, tokens, passwords and credential files. The Sunport keeps "
        "each one encrypted and puts it on the agent's own VM: its commands get it as an environment variable of its "
        "name from their next "
        "run, with no restart, and a file's variable holds the file's path. Nothing shows a value again; list shows "
        "names, who set them and when, and whether the agent has them yet.\n\n"
        "A value comes from standard input or --file, never from the command line. Setting, replacing and removing a "
        "secret for the whole agent takes agents.credentials on the agent (its administrators, and owners where owners "
        "manage their agents), and your own sign-in or key: an agent or Clem never passes a value on. Anyone who may "
        "talk to an agent sets their own secrets for it (--for-me), which it uses only in their own direct messages and "
        "web chats with it. Anyone who may read an agent lists its secrets' names. `link` gives you a one-time link to "
        "add the secret from your phone: for the whole agent when you manage its secrets, else your own (--for-me) or an "
        "offer of "
        "yours for the whole agent, saved directly. `request` asks a person for a secret without "
        "it ever passing through you: for an agent here, or for this Sunport's models (--provider).\n\n"
        "A key can come from your own 1Password instead: connect it once with a service account's token (1password "
        "connect), then set the key by its secret reference (--from-1password op://vault/item/field). The Sunport reads "
        "the value at every delivery and once a day, so a change in 1Password reaches the agent. An agent connected "
        "from elsewhere asks its owner for theirs with 1password connect --link, then browses it and sets keys from it "
        "the same way, as its owner."), epilog=(
        "examples:\n"
        "  oo secrets list\n"
        "  oo secrets list --agent research-bot\n"
        "  oo secrets set WEATHER_API_KEY --agent research-bot      # paste the value; it isn't shown\n"
        "  pass show weather-api | oo secrets set WEATHER_API_KEY --agent research-bot\n"
        "  oo secrets set GOOGLE_CLIENT_FILE --agent research-bot --kind file --file client.json\n"
        "  oo secrets set MAPS_API_KEY --agent research-bot --for-me   # yours, in your own conversations only\n"
        "  oo secrets 1password connect                               # paste a service account token; it isn't shown\n"
        "  oo secrets set WEATHER_API_KEY --agent research-bot --from-1password op://Agents/Weather/credential\n"
        "  oo secrets link WEATHER_API_KEY --agent research-bot\n"
        "  oo secrets request GITHUB_TOKEN --agent research-bot --why \"Nightly GitHub sync\"\n"
        "  oo secrets request openai-main --provider openai --why \"Our own OpenAI account\"\n"
        "  oo secrets remove WEATHER_API_KEY --agent research-bot"))
    commands = secrets.add_subparsers(dest="secrets_command")
    listing = commands.add_parser("list", parents=[connection], help="the secrets of every agent you may read, or of one",
                                  description=(
        "Names only: never a value. A key from 1Password shows source 1password and its reference, where in "
        "1Password it is read from."))
    listing.add_argument("--agent", metavar="AGENT_ID", help="one agent's secrets (self for your own, as an agent)")
    setting = commands.add_parser("set", parents=[connection], help="give an agent a secret, or replace one",
                                  description=(
        "Set or replace one of an agent's secrets for the whole agent. The value comes from --file, or from standard "
        "input: pasted at a prompt that doesn't show it, or piped. A secret's value is text, up to 32 KiB, its last line "
        "break left out; a file (--kind file) is any bytes, up to 64 KiB, and the agent's variable holds its path. Or a "
        "key comes from your own 1Password (--from-1password, once you ran oo secrets 1password connect): its secret "
        "reference, as 1Password's Copy Secret Reference gives it, read now, at every delivery and once a day."))
    setting.add_argument("name", metavar="NAME", help="the environment variable the agent's tools read, such as WEATHER_API_KEY")
    setting.add_argument("--agent", metavar="AGENT_ID", required=True, help="the agent's ID, from oo agents list")
    source = setting.add_mutually_exclusive_group()
    source.add_argument("--file", metavar="PATH", help="read the value from PATH (- for standard input)")
    source.add_argument("--from-1password", metavar="REFERENCE",
                        help="a key from your own 1Password, by its secret reference: op://vault/item/field")
    setting.add_argument("--kind", choices=("key", "file"), default="key",
                         help="key: text the environment variable holds (the default); file: a file the variable names")
    setting.add_argument("--for-me", action="store_true",
                         help="your own secret, which the agent uses only in your own conversations with it")
    link = commands.add_parser("link", parents=[connection], help="a one-time link to add a secret from your phone",
                               description=(
        "Makes you a one-time link to add one of an agent's secrets: for the whole agent when you manage its secrets, else an "
        "offer of yours for the whole agent, saved directly, or your own (--for-me). It opens a "
        "page with Save and works once, for 24 hours. An open request's expired link can send you a fresh one. "
        "A login and password asked for together share one form. Through Clem it goes to you "
        "privately, or into the web chat you asked in, never back to Clem."))
    link.add_argument("name", metavar="NAME", help="the secret's name, the environment variable the agent's tools read")
    link.add_argument("--agent", metavar="AGENT_ID", required=True, help="the agent's ID, from oo agents list")
    link.add_argument("--kind", choices=("key", "file"), default="key", help="file for a credentials file")
    link.add_argument("--for-me", action="store_true", help="your own secret, used only in your own conversations with the agent")
    link.add_argument("--why", metavar="TEXT", help="one line on what it is for, shown on the link's page")
    ask = commands.add_parser("request", parents=[connection], help="ask a person for a secret you never see",
                              description=(
        "Ask your owner, or the person --person names, for a secret that an agent here (--agent) or this Sunport's "
        "models (--provider) need. The named person opens the secure form from Settings > Approvals and saves the secret "
        "there in one step. You get its link to pass on and, as a connected "
        "agent, a notice in oo inbox once they give or decline it; never its value. oo approvals check ID says whether it "
        "was given, and oo approvals cancel ID takes the request back. On a person's own key it asks them by default."))
    ask.add_argument("name", metavar="NAME",
                     help="the secret's name for the agent, or with --provider the provider key's name here")
    target = ask.add_mutually_exclusive_group(required=True)
    target.add_argument("--agent", metavar="AGENT_ID", help="the agent that gets it, from oo agents list")
    target.add_argument("--provider", metavar="PROVIDER", help="a model provider, as oo models providers names it")
    ask.add_argument("--kind", choices=("key", "file"), help="for an agent: file for a credentials file")
    ask.add_argument("--why", metavar="TEXT", required=True, help="what it is for, in a few words")
    ask.add_argument("--person", help="their sign-in email or person ID; your owner, or yourself, when left out")
    ask.add_argument("--expires-in", type=int, metavar="MINUTES", help="how long it may be given: a day at most, and by default")
    one_password = commands.add_parser("1password", parents=[connection], help="your own 1Password, which keys can come from",
                                       description=(
        "Your own 1Password, which your keys from 1Password (set --from-1password) are read with: a 1Password service "
        "account's token, which the Sunport keeps sealed and never shows. Give the service account only the vaults "
        "your agents' keys are in. Only you connect, replace and disconnect yours, with your own sign-in or key: an "
        "agent or Clem never does (person_required). An agent connected from elsewhere asks its owner instead "
        "(connect --link): once they connect theirs, or allow the one they connected, on their signed-in Settings > "
        "Approvals, it sees theirs (status), browses it and sets agents' keys from it by reference, for the whole agent, "
        "within its owner's own access; never a value or the token. unlink takes one agent's use of yours away."), epilog=(
        "examples:\n"
        "  oo secrets 1password connect      # paste the service account token; it isn't shown\n"
        "  oo secrets 1password connect --link --why \"Weather keys\"   # as a connected agent: a link for your owner\n"
        "  oo secrets 1password status\n"
        "  oo secrets 1password browse --vault VAULT_ID --item ITEM_ID   # its fields' references\n"
        "  oo secrets set WEATHER_API_KEY --agent research-bot --from-1password op://Agents/Weather/credential\n"
        "  oo secrets 1password unlink ext-codex-1a2b3c\n"
        "  oo secrets 1password disconnect"))
    accounts = one_password.add_subparsers(dest="onepassword_command")
    connect = accounts.add_parser("connect", parents=[connection], help="connect it, or replace its token",
                                  description=(
        "Connect your 1Password with a service account's token, or replace the token. The token comes from standard "
        "input, pasted at a prompt that doesn't show it or piped, never from the command line. Your keys from 1Password "
        "are read again with it at once. With --link it asks instead, and prints the link: as an agent connected from "
        "elsewhere, your owner connects theirs there, signed in, or allows the one they connected, which lets you use it; "
        "on your own key, you connect yours there rather than here. Never ask for the token in chat."))
    connect.add_argument("--link", action="store_true", help="ask for it with a link to Settings > Approvals instead of a token")
    connect.add_argument("--why", metavar="TEXT", help="with --link: what it is for, in a few words, shown to the person")
    accounts.add_parser("status", parents=[connection],
                        help="whether it is connected, the vaults its token reads, and how many of your keys come from it")
    browse = accounts.add_parser("browse", parents=[connection], help="find a key's secret reference in it, a step at a time",
                                 description=(
        "Find a key's secret reference in your own 1Password, one step per run, read with its token: names and "
        "references only, never a value. Run it bare for the vaults the token reads, with --vault for that vault's "
        "items, and with --vault and --item for the item's fields, each with its reference, ready for oo secrets set "
        "NAME --agent A --from-1password REFERENCE. 1Password limits how often it is read, so each run asks it once."),
                                 epilog=(
        "examples:\n"
        "  oo secrets 1password browse                                 # the vaults\n"
        "  oo secrets 1password browse --vault VAULT_ID                # its items\n"
        "  oo secrets 1password browse --vault VAULT_ID --item ITEM_ID # the item's fields, with their references"))
    browse.add_argument("--vault", metavar="VAULT_ID", help="a vault's id, from browse: its items")
    browse.add_argument("--item", metavar="ITEM_ID", help="an item's id, from browse --vault: its fields (needs --vault)")
    unlink = accounts.add_parser("unlink", parents=[connection], help="take one connected agent's use of it away",
                                 description=(
        "An agent connected from elsewhere that you let use your 1Password no longer sees it or sets keys from it. The "
        "keys it set stay as they are; it asks you again with an approval to use it again."))
    unlink.add_argument("agent", metavar="AGENT_ID", help="the agent's ID, as oo secrets 1password status lists it")
    disconnect = accounts.add_parser("disconnect", parents=[connection], help="disconnect it and forget its token",
                                     description=(
        "Agents keep the keys from 1Password they have now, but their next delivery fails until you connect it again "
        "or the keys are set again. No connected agent uses it any more."))
    confirm.risky(disconnect, "Disconnect your 1Password? Agents keep its keys for now, but their next delivery fails "
                              "until you connect it again or the keys are set again.")
    remove = commands.add_parser("remove", parents=[connection], help="take a secret from an agent",
                                 description="The agent loses it from its next run; only someone setting it again brings it back.")
    remove.add_argument("name", metavar="NAME", help="the secret's name")
    remove.add_argument("--agent", metavar="AGENT_ID", required=True, help="the agent's ID, from oo agents list")
    remove.add_argument("--for-me", action="store_true", help="your own secret, not the whole agent's")
    confirm.risky(remove, "Remove the secret {name} from {agent}? The agent loses it from its next run.")


def _bytes(path: str | None, limit: int, kind: str) -> bytes:
    """The value: the file's bytes, standard input's, or a line typed at a prompt that doesn't show it."""
    if path and path != "-":
        with Path(path).open("rb") as handle:
            data = handle.read(limit + 1)
    elif path is None and sys.stdin.isatty():
        if kind == "file":
            raise CliError("invalid_arguments", "Give a file's content with --file PATH.")
        data = getpass.getpass("Paste the value (it isn't shown), then press Enter: ").encode("utf-8")
    else:
        stream = getattr(sys.stdin, "buffer", None)
        data = stream.read(limit + 3) if stream is not None else sys.stdin.read(limit + 3).encode("utf-8")
    if kind == "key":
        # A value echoed or saved with a line break ends with one the secret doesn't have.
        data = data[:-2] if data.endswith(b"\r\n") else data[:-1] if data.endswith(b"\n") else data
    if not data:
        raise CliError("invalid_arguments", "The value is empty.")
    if len(data) > limit:
        raise CliError("invalid_arguments", f"A {kind}'s value is at most {limit // 1024} KiB.")
    return data


def give(credential, approval_id: str, path: str | None) -> int:
    """Gives the secret a request asks the person for, bound to the request as read; the value is never shown.

    Before the value is read, it names who asks and what the request sets, in the Sunport's own words: an asker may
    say in chat that a request is for someone else, and the scope names where the value really goes."""
    approval = auth.request(credential.origin, "GET", "/api/v1/approvals/" + quote(approval_id, safe=""),
                            token=credential.token).get("approval")
    secret = approval.get("secret") if isinstance(approval, dict) else None
    if not isinstance(secret, dict) or secret.get("for") not in {"agent", "provider"}:
        raise CliError("not_a_secret_request", "This request takes no value here: answer it in Settings > Approvals.")
    if approval.get("status") != "waiting":
        raise CliError("approval_settled", f"This request is {approval.get('status')}: there is nothing to give.")
    print(f'{agents.printable(approval["agent"]["name"])} asks you to {agents.printable(approval["scope"])}: '
          f'"{agents.printable(approval["summary"])}"', file=sys.stderr)
    if secret.get("kind") == "file":
        body = {"value_base64": base64.b64encode(_bytes(path, FILE_MAX_BYTES, "file")).decode("ascii")}
    else:
        try:
            body = {"value": _bytes(path, KEY_MAX_BYTES, "key").decode("utf-8")}
        except UnicodeDecodeError:
            raise CliError("invalid_arguments", "A secret's value is text.") from None
    return transport.run_request(transport.Request(
        method="POST", path="/api/v1/approvals/" + quote(approval_id, safe="") + "/secret",
        json_value={**body, "scope_hash": approval.get("scope_hash")}, base_url=credential.origin, token=credential.token))


def _token() -> str:
    """A 1Password service account's token: pasted at a prompt that doesn't show it, or piped; never an argument."""
    if sys.stdin.isatty():
        token = getpass.getpass("Paste the 1Password service account token (it isn't shown), then press Enter: ")
    else:
        token = sys.stdin.read(TOKEN_MAX_BYTES + 1)
    token = token.strip()
    if not token or len(token) > TOKEN_MAX_BYTES:
        raise CliError("invalid_arguments", "Give a 1Password service account token on standard input, or paste it at the prompt.")
    return token


def _older_sunport(exc: transport.RequestFailure) -> bool:
    """A Sunport whose approvals don't take a 1Password request yet: it refuses the secret's kind, or any secret."""
    body = exc.details.get("body")
    issues = body.get("issues") if isinstance(body, dict) and body.get("error") == "invalid_approval" else None
    refused_kind = exc.code == "api_bad_request" and isinstance(issues, list) and any(
        isinstance(issue, dict) and issue.get("path") == ["secret", "for"] for issue in issues)
    return refused_kind or sunport.older_sunport(exc, "secret")


def run(args, credential) -> int:
    def request(method: str, path: str, body: dict | None = None) -> int:
        return transport.run_request(transport.Request(method=method, path="/api/v1" + path, json_value=body,
                                                       base_url=credential.origin, token=credential.token))

    command = args.secrets_command
    if command == "request":
        if args.provider and args.kind:
            raise CliError("invalid_arguments", "--kind is for an agent's secret; a provider key is text.")
        secret = ({"for": "provider", "provider": args.provider, "credential": args.name} if args.provider
                  else {"for": "agent", "agent": args.agent, "name": args.name, **({"kind": args.kind} if args.kind else {})})
        try:
            return request("POST", "/approvals", {"summary": args.why, "secret": secret,
                                                  **({"person": args.person} if args.person else {}),
                                                  **({"expires_in_minutes": args.expires_in} if args.expires_in else {})})
        except transport.RequestFailure as exc:
            if not sunport.older_sunport(exc, "secret"):
                raise
            raise CliError("secret_requests_unavailable", "This Sunport takes secret requests from OpenOrange v1.3.72 on: ask "
                           "its administrator to update it. Until then, the person adds the secret themselves: on the "
                           "agent's Secrets page (or oo secrets set), or Models > Providers for a provider key.") from None
    if command == "1password":
        path = "/connections/1password"
        if args.onepassword_command == "connect":
            if not args.link:
                if args.why is not None:
                    raise CliError("invalid_arguments", "--why goes with --link.")
                return request("PUT", path, {"token": _token()})
            try:
                return request("POST", "/approvals", {"summary": args.why or "Use your 1Password for agents' keys",
                                                      "secret": {"for": "1password"}})
            except transport.RequestFailure as exc:
                if not _older_sunport(exc):
                    raise
                raise CliError("onepassword_requests_unavailable", "This Sunport doesn't take 1Password requests yet: ask "
                               "its administrator to update OpenOrange. Until then, the person connects their own "
                               "1Password on Settings > Connections.") from None
        if args.onepassword_command == "unlink":
            return request("DELETE", f"{path}/agents/{quote(args.agent, safe='')}")
        if args.onepassword_command == "browse":
            if args.item is not None and args.vault is None:
                raise CliError("invalid_arguments", "An item is in a vault: give --vault too.")
            query = urlencode({key: value for key, value in (("vault", args.vault), ("item", args.item)) if value is not None})
            return request("GET", f"{path}/browse" + (f"?{query}" if query else ""))
        return request("DELETE" if args.onepassword_command == "disconnect" else "GET", path)
    if command == "list" and not args.agent:
        return request("GET", "/secrets")
    agent = quote(agent_models.agent_id(credential, args.agent) if command == "list" else args.agent, safe="")
    if command == "list":
        return request("GET", f"/agents/{agent}/secrets")
    name = quote(args.name, safe="")
    if command == "remove":
        return request("DELETE", f"/agents/{agent}/secrets/{name}" + ("?person=me" if args.for_me else ""))
    if command == "link":
        return request("POST", f"/agents/{agent}/secret-links", {"name": args.name, "kind": args.kind,
                                                                  "for": "me" if args.for_me else "bot",
                                                                  **({"reason": args.why} if args.why else {})})
    if args.from_1password is not None:
        if args.kind == "file":
            raise CliError("invalid_arguments", "A key comes from 1Password; give a file with --file.")
        body = {"kind": "key", "reference": args.from_1password}
    elif args.kind == "file":
        data = _bytes(args.file, FILE_MAX_BYTES, "file")
        body = {"kind": "file", "value_base64": base64.b64encode(data).decode("ascii")}
    else:
        try:
            body = {"kind": "key", "value": _bytes(args.file, KEY_MAX_BYTES, "key").decode("utf-8")}
        except UnicodeDecodeError:
            raise CliError("invalid_arguments", "A secret's value is text; give binary content with --kind file.") from None
    if args.for_me:
        body["scope"] = "person"
    return request("PUT", f"/agents/{agent}/secrets/{name}", body)
