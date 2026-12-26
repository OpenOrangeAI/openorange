"""A refusal only the chat turn's person's access makes: oo asks the administrators for it by itself.

An agent's chat app turn works within the access of the person it works for. When the agent holds what a command
needs and that person doesn't, the Sunport refuses it as person_permission_required, naming them and what they lack.
oo then asks for exactly that (POST /api/v1/permission-requests): every administrator gets a card, and the one who
approves it gives it. Asking gives nothing. It prints one line the agent can pass on, and exits 3: the command waits
for a person, and runs once they ask for it again after it is given. One already decided today and not given exits 1.

An agent that gives someone else access (oo permissions add) is always refused: a person gives it. For Chat with one
agent, or sign-in at one app, oo asks for that instead, for the person whose own chat it is (ask_for_another): they get a
card, or the administrators do where they may not give it. For anything more, it says what that person can send Clem.
Inviting someone (oo people invite) is the same ask by email: a yes invites whoever isn't here yet.
"""

from __future__ import annotations

import json
import sys

from . import auth, transport

REFUSAL = "person_permission_required"
LANGUAGES = ("en", "ru", "es", "de", "ja")


def asked_in_option(parser) -> None:
    """--asked-in, for a command an agent asks with (ask_for_another): the card and the email follow it."""
    parser.add_argument("--asked-in", choices=LANGUAGES,
                        help="an agent asking for the person it talks with: the language they asked in, which their card "
                             "and an invitation's email then have")


# Refusals of an agent that changes someone's permissions: its own lack, its person's, or that only people do it.
GIVEN_BY_PEOPLE = {"permission_denied", "user_credential_required", REFUSAL}


def _body(exc: transport.RequestFailure) -> dict | None:
    body = exc.details.get("body")
    return body if isinstance(body, dict) and body.get("error") == REFUSAL else None


def ask(args, exc: transport.RequestFailure) -> int | None:
    """Files the request a person-capped refusal names, with the command's own credential, and says so: exit 3. None for
    any other refusal, or when the command had no credential, which leaves the refusal as it is."""
    body = _body(exc)
    credential = getattr(args, "resolved_credential", None)
    missing = body.get("missing") if body else None
    if not body or credential is None or not isinstance(missing, list) or not missing:
        return None
    permissions = [{"action": item.get("action"), "resource": item.get("resource")} for item in missing
                   if isinstance(item, dict)]
    try:
        asked = auth.request(credential.origin, "POST", "/api/v1/permission-requests", token=credential.token,
                             body={"permissions": permissions})
    except transport.RequestFailure as failed:
        reason = failed.details.get("body")
        print(json.dumps({"error": {**body, "code": REFUSAL, "request_failed": reason if isinstance(reason, dict)
                                    else {"error": failed.code}}}, ensure_ascii=True), file=sys.stderr)
        return 1
    request = asked.get("request") or {}
    waiting = request.get("status") == "pending"
    print(json.dumps({"error": {"code": "person_access_requested" if waiting else "person_access_not_given",
                                "message": asked.get("message"),
                                "request": request.get("id"), "status": request.get("status"),
                                "person": asked.get("person"), "permissions": asked.get("permissions"),
                                "administrators": asked.get("administrators")}}, ensure_ascii=True), file=sys.stderr)
    return 3 if waiting else 1


def ask_for_another(args, exc: transport.RequestFailure, person: str, permissions: list | None, change: str,
                    invite: dict | None = None) -> int:
    """Asks for what an agent may not give PERSON itself, and says so: exit 3. INVITE: what their invitation says, if they
    aren't here. Where it can't be asked so (PERMISSIONS None, or the Sunport says so), the refusal with the CHANGE the
    person can send Clem in their own chat, or why: exit 1."""
    credential = args.resolved_credential
    refused = None
    body = {"person": person, "permissions": permissions, **({} if invite is None else {"invite": invite})}
    # A Sunport from before `asked_in` refuses it: then it is asked without, in the language that Sunport takes.
    for language in ([{"asked_in": args.asked_in}] if args.asked_in else []) + [{}] if permissions else []:
        try:
            asked = auth.request(credential.origin, "POST", "/api/v1/permission-requests", token=credential.token,
                                 body={**body, **language})
        except transport.RequestFailure as failed:
            answer = failed.details.get("body")
            refused = answer if isinstance(answer, dict) else {"error": failed.code}
            if refused.get("error") != "invalid_request":
                break
        else:
            print(json.dumps({"error": {"code": "access_requested", "message": asked.get("message"),
                                        "person": asked.get("person"), "permissions": asked.get("permissions")}},
                             ensure_ascii=True), file=sys.stderr)
            return 3
    # An older Sunport takes no `person`, or no `invite` (invalid_request), or has no such route.
    if refused is None or refused.get("error") in {"access_not_askable", "invite_not_askable", "invalid_request", "Not Found"}:
        gives = "invites someone" if invite is not None else "changes someone's permissions"
        message = (f"Only a person {gives}. Ask the person you are talking with to send Clem this, in "
                   f"their own chat with it: {json.dumps(change, ensure_ascii=False)}")
    else:
        message = refused.get("message")
    print(json.dumps({"error": {**exc.details.get("body", {}), "code": exc.code, "message": message,
                                **({"request_failed": refused} if refused else {})}}, ensure_ascii=True), file=sys.stderr)
    return 1
