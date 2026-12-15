"""Your own model key: get it once, keep it here, and hand it to a command.

A connected agent with model access has one; so does a person signed in as
themselves who may hold model keys of their own (models.key: administrators,
and members given it), under their own limits. It calls this Sunport's models
(OpenAI-compatible) and nothing else. oo prints it only when asked with
`oo models env` or written to a file with `--output`; `oo models exec` passes
it to a command without printing it.
"""

from __future__ import annotations

import json
import os
import platform
import shlex
from urllib.parse import quote

from . import auth, credentials, managed, transport
from .agent_models import OTHER_MODELS
from .errors import CliError

PATH = "/api/v1/agents/me/model-key"
PERSONAL = "/api/v1/auth/model-keys"
# A person signed in as themselves on a Sunport without model keys of one's own: their ways to a key. A key an
# administrator makes for them (oo keys model create --owner) falls outside their own limits, so it isn't one.
PERSON_NEXT = ("oo models key gets a connected agent's own model key, and this sign-in isn't one. Model keys of your "
               "own, under your own limits, come with an update of this Sunport: then oo models key makes one. Or "
               "connect this computer as an agent with model access: oo agents connections invite NAME --models, "
               "then oo connect CODE with the code it prints.")
NOT_ALLOWED = ("Making model keys of your own takes models.key, which an administrator gives: oo permissions add "
               "--user LOGIN --permission models.key:*. Then oo models key makes one, under your own limits.")
# An agent the Sunport runs has no model key to keep here: its runtime calls the models.
MANAGED_NEXT = ("An agent the Sunport runs calls its models through its own runtime, not with a model key here: oo "
                "models key and oo models exec are a connected agent's. " + OTHER_MODELS)


class PersonSignIn(CliError):
    """This sign-in is a person's, not a connected agent's."""

    def __init__(self) -> None:
        super().__init__("connected_agent_required", PERSON_NEXT)


def fetch(credential: credentials.Credential, *, replace: bool = False) -> dict:
    """Ask the Sunport for this agent's model key and keep it beside its API key; returns what may be shown."""
    key, shown = _issue_agent_key(credential, replace=replace)
    credentials.save_model_key(credential, key, shown["base_url"])
    return shown


def _issue_agent_key(credential: credentials.Credential, *, replace: bool) -> tuple[str, dict]:
    try:
        result = auth.request(credential.origin, "POST", PATH, token=credential.token, body={"replace": replace},
                              sensitive=credential.token)
    except transport.RequestFailure as exc:
        body = exc.details.get("body")
        if exc.code != "api_forbidden" or not isinstance(body, dict) or body.get("error") != "connected_agent_required":
            raise
        # A managed agent's runtime holds its model key, even when it acts in a person's turn and the Sunport
        # names that person.
        if managed.injected():
            raise CliError("connected_agent_required", MANAGED_NEXT) from None
        raise PersonSignIn() from None
    key, base_url = result.get("key"), result.get("base_url")
    if not isinstance(key, str) or not key.startswith("sk-"):
        raise CliError("invalid_response", "The Sunport returned no model key.")
    return key, {"key_alias": result.get("key_alias"), "base_url": base_url if isinstance(base_url, str) else None,
                 "models": result.get("models")}


def _personal(credential: credentials.Credential, method: str, path: str = "", body: dict | None = None) -> dict:
    """A call to the person's own model keys, its refusals in words."""
    try:
        return auth.request(credential.origin, method, PERSONAL + path, token=credential.token, body=body,
                            sensitive=credential.token) or {}
    except transport.RequestFailure as exc:
        answer = exc.details.get("body")
        error = answer.get("error") if isinstance(answer, dict) else None
        # A Sunport from before them doesn't know the route.
        if exc.code == "api_not_found" and error != "model_key_not_found":
            raise PersonSignIn() from None
        if error == "model_key_not_allowed":
            raise CliError(error, NOT_ALLOWED) from None
        if error == "person_required":
            raise CliError(error, "A person's own model keys are made with their own sign-in (oo auth login), not an API "
                                  "key; a connected agent has its one key: oo models key [--replace].") from None
        raise


def _named(credential: credentials.Credential, name: str) -> dict:
    keys = _personal(credential, "GET").get("keys") or []
    found = [key for key in keys if isinstance(key, dict) and name in {key.get("name"), key.get("id"), key.get("key_alias")}]
    if not found:
        raise CliError("model_key_not_found", f"You have no model key {name}: oo models key --list lists yours.")
    return found[0]


def personal_key(credential: credentials.Credential, args, target) -> dict:
    """Make (or, with --replace, rotate) the person's own key named --name, keep it here and in --output once."""
    name = args.name or f"oo on {platform.node().split('.')[0] or 'this computer'}"
    # Shown once: somewhere must keep it before it is made.
    if not credential.profile and not target:
        raise CliError("model_key_unkept", "Without a saved sign-in here (oo auth login), give --output FILE to keep your key.")
    made: dict = {}
    try:
        if args.replace:
            current = _named(credential, name)
            made = _personal(credential, "POST", f"/{quote(str(current['id']), safe='')}/rotate", {})
        else:
            body = {"name": name, **({"models": [model.strip() for model in args.models.split(",") if model.strip()]}
                                     if args.models else {})}
            try:
                made = _personal(credential, "POST", "", body)
            except transport.RequestFailure as exc:
                answer = exc.details.get("body")
                if isinstance(answer, dict) and answer.get("error") == "model_key_name_taken":
                    raise CliError("model_key_name_taken", f"You have a model key named {name}: oo models key --replace "
                                                           "gives it a new secret, or choose another --name.") from None
                raise
        secret, base_url = made.get("secret"), made.get("base_url")
        if not isinstance(secret, str) or not secret.startswith("sk-"):
            raise CliError("invalid_response", "The Sunport returned no model key.")
        if target:
            target.write((secret + "\n").encode())
            target.commit()
    except BaseException:
        if target:
            target.abort()
        # A key made but not kept would work with nobody holding it: it goes again at once.
        made_id = made.get("key", {}).get("id") if isinstance(made.get("key"), dict) else None
        if made_id and made.get("secret"):
            try:
                _personal(credential, "DELETE", f"/{quote(str(made_id), safe='')}")
            except (CliError, transport.RequestFailure):
                pass
        raise
    if credential.profile:
        credentials.save_model_key(credential, secret, base_url if isinstance(base_url, str) else None)
    key = made.get("key") if isinstance(made.get("key"), dict) else {}
    return {"key_alias": key.get("key_alias"), "name": key.get("name"), "base_url": base_url, "personal": True,
            "models": key.get("allowed_models") or "yours", **({"output": args.output} if args.output else {})}


def environment(credential: credentials.Credential) -> dict[str, str]:
    try:
        key, base_url = credentials.model_key(credential)
    except CliError as exc:
        if exc.result["error"]["code"] != "model_key_missing" or not managed.injected():
            raise
        raise CliError("model_key_missing", MANAGED_NEXT) from None
    if not base_url:
        raise CliError("model_address_unknown", "This Sunport does not publish the address its models answer at.")
    return {"OPENAI_BASE_URL": base_url, "OPENAI_API_KEY": key}


def run(args, credential) -> int:
    if args.resource_command == "key":
        if args.list or args.revoke:
            # Only a person has a list; an agent's one key is replaced with --replace.
            if args.revoke:
                key = _named(credential, args.revoke)
                _personal(credential, "DELETE", f"/{quote(str(key['id']), safe='')}")
                print(json.dumps({"revoked": key.get("id"), "name": key.get("name")}))
            else:
                print(json.dumps(_personal(credential, "GET")))
            return 0
        if not credential.profile and not args.output:
            if managed.injected():
                raise CliError("connected_agent_required", MANAGED_NEXT)
            raise CliError("model_key_unkept", "Give --output FILE to keep the model key when using a token file.")
        # Checked before any key exists, so a bad path never loses one.
        target = transport._OutputTarget(args.output, args.overwrite) if args.output else None
        try:
            profile = credentials.read_config()["profiles"].get(credential.profile) if credential.profile else None
            key = None
            if target and not args.replace and profile and profile.get("agent"):
                try:
                    key, base_url = credentials.model_key(credential)
                    shown = {"base_url": base_url}
                except CliError as exc:
                    if exc.result["error"]["code"] != "model_key_missing":
                        raise
            if key is None:
                try:
                    key, shown = _issue_agent_key(credential, replace=args.replace)
                except PersonSignIn:
                    print(json.dumps({**credentials.sunport_keys(credential.origin), **personal_key(credential, args, target)}))
                    return 0
                if credential.profile:
                    credentials.save_model_key(credential, key, shown["base_url"])
            if target:
                target.write((key + "\n").encode())
                try:
                    target.commit()
                except transport.RequestFailure:
                    if credential.profile:
                        raise
                    recovered = target.keep_temporary_file()
                    raise CliError("model_key_output_not_committed", "The requested file could not be written. "
                                   "Your model key is in the protected recovery file.", output=recovered) from None
                shown["output"] = args.output
        except BaseException:
            if target:
                target.abort()
            raise
        print(json.dumps({**credentials.sunport_keys(credential.origin), **shown}))
        return 0
    env = environment(credential)
    if args.resource_command == "env":
        for name, value in env.items():
            print(f"export {name}={shlex.quote(value)}")
        return 0
    command = list(args.command)
    if command[:1] == ["--"]:
        command = command[1:]
    if not command:
        raise CliError("invalid_arguments", "Give the command to run: oo models exec -- COMMAND [ARGS...].")
    try:
        os.execvpe(command[0], command, {**os.environ, **env})
    except OSError as exc:
        raise CliError("exec_failed", f"Could not run {command[0]}: {exc.strerror or 'not found'}.") from None
    return 0
