"""A refusal only the chat turn's person's access makes: oo asks the administrators for it by itself.

An agent's chat app turn works within the access of the person it works for. When the agent holds what a command
needs and that person doesn't, the Sunport refuses it as person_permission_required, naming them and what they lack.
oo then asks for exactly that (POST /api/v1/permission-requests): every administrator gets a card, and the one who
approves it gives it. Asking gives nothing. It prints one line the agent can pass on, and exits 3: the command waits
for a person, and runs once they ask for it again after it is given. One already decided today and not given exits 1.
"""

from __future__ import annotations

import json
import sys

from . import auth, transport

REFUSAL = "person_permission_required"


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
