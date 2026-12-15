"""`oo requests failed` and `oo requests content`: the Requests page's failed calls, and a request's content.

Content opens as the request's page opens it: content kept as it was, or encrypted with the Sunport's own key,
which the Sunport opens. Either view is recorded, with a receipt, before the content is released. Content
encrypted with a key the customer holds opens only with that key, in the dashboard.
"""

from __future__ import annotations

from urllib.parse import quote

from . import transport


def add_parsers(requests, connection) -> None:
    """The commands under oo requests."""
    failed = requests.add_parser("failed", parents=[connection], help="the model calls that failed, newest first",
                                 description=(
        "Print the failed model calls as JSON, as the Requests page lists them: each with its time, model, key and "
        "who it was for, and its error: its kind, the model proxy's error class and status code, and the first line "
        "of its message with secrets hidden when retained. error.refusal names a recorded OpenOrange refusal, "
        "such as balance_empty or model_capacity_reached. Other diagnostics include the recorded origin, "
        "limiter dimension and measurements, budget, retry-after and retry counters. Missing facts are null; "
        "attempted_retries is per model group, not total attempts across fallbacks. The period is this month unless --query "
        "gives range (today, current_week or current_month), or from and to (its first and last day), and "
        "timeZone; userId, model and keyAlias narrow it, and page and pageSize (25, 50 or 100) page it, as oo api "
        "route GET /api/v1/requests/failed lists them. Needs requests.read."), epilog=(
        "examples:\n"
        "  oo requests failed\n"
        "  oo requests failed --query range=today --query model=MODEL"))
    failed.add_argument("--query", action="append", metavar="NAME=VALUE", help="a period, filter or page input; repeatable")
    content = requests.add_parser("content", parents=[connection], help="a request's prompt and answer, as its page shows them",
                                  description=(
        "Print a request's content as JSON, as Show on its page does: the prompt, messages and answer (view), "
        "with the receipt of the view (receipt). Content kept as it was opens as it is; content encrypted with the "
        "Sunport's own key, the Sunport opens. Every view is recorded before the content is released. You see your "
        "own requests' content; an administrator sees others' where the Sunport's privacy settings let "
        "administrators view content (oo sunport privacy). Content encrypted with a key the customer holds opens "
        "only with that key, on the request's page: the Sunport answers request_log_sunport_key_unavailable when it "
        "holds no key of its own, and invalid_disclosure when its key doesn't open the content. Content that wasn't "
        "captured or that retention removed answers encrypted_content_unavailable or request_content_not_kept; content "
        "the Sunport moved to its request archive (oo sunport archive) opens as it did before, read back from the "
        "bucket, or answers request_content_archive_unavailable while the bucket can't give it back. "
        "--output keeps it in a protected file instead. Needs requests.content, "
        "as a person: their sign-in or personal key, never an agent's (user_identity_required)."), epilog=(
        "examples:\n"
        "  oo requests content REQUEST_ID\n"
        "  oo requests content REQUEST_ID --output request.json"))
    content.add_argument("id", metavar="REQUEST_ID", help="the request's ID (trace_id in oo requests list)")
    content.add_argument("--output", metavar="FILE", help="keep the content in this protected file instead of printing it")
    content.add_argument("--overwrite", action="store_true")


def run(args, credential) -> int:
    if args.resource_command == "failed":
        return transport.run_request(transport.Request(method="GET", path="/api/v1/requests/failed",
                                                   queries=tuple(args.query or ()), base_url=credential.origin,
                                                   token=credential.token))

    def show(action: str) -> int:
        return transport.run_request(transport.Request(
            method="POST", path=f"/api/v1/requests/{quote(args.id, safe='')}/content", json_value={"action": action},
            base_url=credential.origin, token=credential.token, output_path=args.output, overwrite=args.overwrite))

    try:
        return show("plaintext_view")
    except transport.RequestFailure as exc:
        # Encrypted content is refused as plaintext before anything is recorded; the Sunport opens its own.
        if (exc.details.get("body") or {}).get("error") != "request_content_encrypted":
            raise
    return show("instance_reveal")
