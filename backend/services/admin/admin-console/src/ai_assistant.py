"""Admin → AI Assistant routes (``/v1/admin/ai-assistant/*``).

The admin surface for the in-product assistant: the kill switch and the model
pickers, the rate limits, the feedback table, the AI Assistant traces and conversations,
the evaluation history and the platform corpus status.

Two deliberate design points:

* **AI Assistant data is owner-scoped, like everything else in the table.** AI Assistant feedback,
  traces and conversations key off ``USER#<userId>`` with an AI Assistant prefix, so the
  admin view takes a ``userId`` and issues one Query — it never Scans. The
  operator reaches it from the admin users list or from a conversation.
* **An evaluation is platform work, not a user's.** Its runs live under the
  reserved ``AI_ASSISTANT_SCOPE`` partition (``platform``), so every admin sees
  one history and no user's data is involved. Starting one is delegated to the
  evaluation worker (user-api, which bundles RAGAS) as a background invocation —
  a real run outlives API Gateway's 30 s cap — and this module only creates the
  run, fires the worker and reports what came back.

Routes:
    GET    /v1/admin/ai-assistant                              config + catalogue + defaults
    POST   /v1/admin/ai-assistant                              update config
    GET    /v1/admin/ai-assistant/feedback?userId=&value=      one user's feedback
    DELETE /v1/admin/ai-assistant/feedback/{userId}/{runId}    remove one feedback item
    GET    /v1/admin/ai-assistant/traces?userId=               one user's AI Assistant traces
    GET    /v1/admin/ai-assistant/traces/{userId}/{traceId}    one observation tree
    GET    /v1/admin/ai-assistant/conversations?userId=        one user's conversations
    GET    /v1/admin/ai-assistant/conversations/{userId}/{id}  one transcript
    GET    /v1/admin/ai-assistant/evaluations                  platform evaluation history
    POST   /v1/admin/ai-assistant/evaluations                  start a RAGAS evaluation
    GET    /v1/admin/ai-assistant/evaluations/{runId}          run + per-case results
    GET    /v1/admin/ai-assistant/evaluations/{runId}/cases/{caseId}  one case artifact
    DELETE /v1/admin/ai-assistant/evaluations/{runId}          delete a run and its artifacts
    GET    /v1/admin/ai-assistant/knowledge                    platform corpus status
    POST   /v1/admin/ai-assistant/knowledge/reingest           re-run ingestion for the corpus
                                                               (body: {documentId?} — omit for all)
"""

from __future__ import annotations

import json
import os
import uuid
from typing import Any

from data.client import now_iso
from data.repositories import ai_assistant as ai_assistant_repo
from data.repositories import ai_assistant_settings
from retrieval import layout
from core.json_utils import dumps as json_dumps

#: Fields an operator may change. Anything else is rejected rather than stored, so
#: a typo cannot add junk attributes to the settings item.
EDITABLE = tuple(ai_assistant_settings.FIELDS)


def _json(status_code: int, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {"content-type": "application/json", "cache-control": "no-store"},
        # DynamoDB hands back `Decimal`; the shared encoder turns it into a real
        # number, so a metric does not reach the page as a string.
        "body": json_dumps(body),
    }


def _actor(claims: dict[str, Any]) -> str:
    return str(
        claims.get("name")
        or claims.get("https://get1agent.com/email")
        or claims.get("email")
        or "admin"
    )


def _int(raw: Any, default: int, *, minimum: int, maximum: int) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


def _scoped(
    what: str, user_id: str, render: Any
) -> dict[str, Any]:
    """Run an owner-scoped read, or explain what the operator must supply."""
    user_id = str(user_id or "").strip()
    if not user_id:
        return _json(
            200,
            {
                "items": [],
                "note": f"AI Assistant {what} are owner-scoped. Pass userId=<internal id> — "
                "open it from a user in the Users list.",
            },
        )
    items, cursor = render(user_id)
    return _json(200, {"items": items, "cursor": cursor, "userId": user_id})


def route(
    claims: dict[str, Any],
    method: str,
    segments: list[str],
    body: dict[str, Any],
    query: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Dispatch an ``/v1/admin/ai-assistant/*`` request; ``None`` when unmatched."""
    query = query or {}
    rest = segments[3:]
    if not rest:
        return _settings(claims, method, body)

    head, tail = rest[0], rest[1:]
    user_id = str(query.get("userId") or body.get("userId") or "")

    if head == "feedback":
        return _feedback(method, tail, body, user_id, query)
    if head == "traces":
        if tail:
            return _trace(tail[0], tail[1] if len(tail) > 1 else "")
        return _scoped(
            "traces", user_id, lambda uid: ai_assistant_repo.list_traces(uid, limit=50)
        )
    if head == "conversations":
        if tail:
            user_id = tail[0]
            conversation_id = tail[1] if len(tail) > 1 else ""
            return _conversation(user_id, conversation_id)
        return _scoped(
            "conversations", user_id, lambda uid: ai_assistant_repo.list_conversations(uid, limit=50)
        )
    if head == "evaluations":
        return _evaluations(claims, method, tail, body, query)
    if head == "knowledge":
        return _knowledge(method, tail, body)
    return _json(404, {"error": "Not found"})


# --- config -------------------------------------------------------------------


def _settings(
    claims: dict[str, Any], method: str, body: dict[str, Any]
) -> dict[str, Any]:
    if method == "GET":
        return _json(200, {**ai_assistant_settings.snapshot(), "editable": list(EDITABLE)})
    if method != "POST":
        return _json(405, {"error": f"Method not allowed: {method}"})

    patch = {field: body[field] for field in EDITABLE if field in body}
    if not patch:
        return _json(400, {"error": f"provide at least one of: {', '.join(EDITABLE)}"})
    try:
        updated = ai_assistant_settings.update_settings(patch, updated_by=_actor(claims))
    except ValueError as exc:
        return _json(400, {"error": str(exc)})
    return _json(200, {"settings": updated, "updatedBy": _actor(claims)})


# --- feedback -----------------------------------------------------------------


def _feedback(
    method: str,
    tail: list[str],
    body: dict[str, Any],
    user_id: str,
    query: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if method == "GET":
        # Filters ride in the query string (`?value=up&limit=20`); the body is
        # accepted too so a POST-style client keeps working.
        params = {**(body or {}), **(query or {})}
        return _scoped(
            "feedback",
            user_id,
            lambda uid: ai_assistant_repo.list_feedback(
                uid,
                limit=_int(params.get("limit"), 50, minimum=1, maximum=100),
                value=(str(params.get("value") or "") or None),
            ),
        )
    if method == "DELETE":
        # /v1/admin/ai-assistant/feedback/{userId}/{runId}
        if len(tail) >= 2:
            user_id, run_id = tail[0], tail[1]
        else:
            run_id = str(body.get("runId") or "")
        if not user_id or not run_id:
            return _json(400, {"error": "userId and runId are required"})
        ai_assistant_repo.delete_feedback(user_id, run_id)
        return _json(200, {"deleted": True})
    return _json(405, {"error": f"Method not allowed: {method}"})


# --- traces and conversations -------------------------------------------------


def _trace(user_id: str, trace_id: str) -> dict[str, Any]:
    if not user_id or not trace_id:
        return _json(400, {"error": "userId and traceId are required"})
    item = ai_assistant_repo.get_trace(user_id, trace_id)
    if not item:
        return _json(404, {"error": "Trace not found"})
    return _json(200, item)


def _conversation(user_id: str, conversation_id: str) -> dict[str, Any]:
    if not user_id or not conversation_id:
        return _json(400, {"error": "userId and conversationId are required"})
    item = ai_assistant_repo.get_conversation(user_id, conversation_id)
    if not item:
        return _json(404, {"error": "Conversation not found"})
    transcript = ai_assistant_repo.get_transcript(user_id, conversation_id)
    return _json(200, {"conversation": item, "turns": transcript.get("turns") or []})


# --- evaluations --------------------------------------------------------------


def _eval_owner() -> str:
    """The reserved scope an AI Assistant eval run belongs to."""
    return str(os.environ.get("AI_ASSISTANT_SCOPE") or "platform").strip() or "platform"


def _public(item: dict[str, Any] | None) -> dict[str, Any] | None:
    """Drop the table's key bookkeeping before it crosses the wire."""
    if item is None:
        return None
    hidden = {"pk", "sk", "gsi1pk", "gsi1sk", "gsi2pk", "gsi2sk", "entity"}
    return {key: value for key, value in item.items() if key not in hidden}


def _evaluations(
    claims: dict[str, Any],
    method: str,
    tail: list[str],
    body: dict[str, Any],
    query: dict[str, Any],
) -> dict[str, Any]:
    del query  # the run list is platform-scoped, so there is nothing to filter by
    owner = _eval_owner()
    if not tail:
        if method == "GET":
            runs, cursor = ai_assistant_repo.list_eval_runs(owner, limit=20)
            return _json(
                200,
                {
                    "items": [_public(run) for run in runs],
                    "cursor": cursor,
                    "owner": owner,
                },
            )
        if method == "POST":
            return _start_evaluation(claims, body, owner)
        return _json(405, {"error": f"Method not allowed: {method}"})

    run_id = str(tail[0] or "").strip()
    if not run_id:
        return _json(400, {"error": "runId is required"})
    if method == "GET" and len(tail) >= 3 and tail[1] == "cases":
        return _case_artifact(run_id, tail[2])
    if method == "GET":
        run = ai_assistant_repo.get_eval_run(owner, run_id)
        if not run:
            return _json(404, {"error": "Evaluation run not found"})
        cases = ai_assistant_repo.list_eval_cases(owner, run_id, limit=200)
        return _json(
            200, {"run": _public(run), "cases": [_public(case) for case in cases]}
        )
    if method == "DELETE":
        return _delete_evaluation(run_id, owner)
    return _json(405, {"error": f"Method not allowed: {method}"})


def _start_evaluation(
    claims: dict[str, Any], body: dict[str, Any], owner: str
) -> dict[str, Any]:
    """Create the run, then hand the work to the evaluation worker.

    The run item exists before the worker is fired so the admin page can show it
    immediately (status ``queued``) and the page's poll has something to read.
    Only one run may be in flight: the set is the platform's own corpus, so a
    second concurrent run measures the same thing twice and doubles the spend.
    """
    active, _ = ai_assistant_repo.list_eval_runs(owner, limit=5)
    for run in active:
        if str(run.get("status") or "") in {"queued", "running"}:
            return _json(
                409,
                {
                    "error": "An AI Assistant evaluation is already running.",
                    "runId": run.get("runId"),
                },
            )

    run_id = f"aieval_{uuid.uuid4().hex[:16]}"
    cases = 0
    if body.get("caseCount"):
        try:
            cases = max(0, int(body["caseCount"]))
        except (TypeError, ValueError):
            cases = 0
    run = ai_assistant_repo.put_eval_run(
        owner,
        run_id,
        {
            "status": "queued",
            "caseCount": cases,
            "completedCount": 0,
            "failedCount": 0,
            "skippedCount": 0,
            "metrics": {},
            "error": "",
            "startedBy": _actor(claims),
            "startedAt": now_iso(),
        },
    )
    try:
        _invoke_eval_worker(owner, run_id)
    except Exception as exc:  # noqa: BLE001 - report, never 500 the admin page
        ai_assistant_repo.update_eval_run(
            owner,
            run_id,
            status="failed",
            error=f"Could not start the evaluation worker: {str(exc)[:300]}",
            completedAt=now_iso(),
        )
        return _json(503, {"error": str(exc)[:300], "runId": run_id})
    return _json(202, {"run": _public(run)})


def _invoke_eval_worker(owner: str, run_id: str) -> None:
    """Start the background batch in user-api (no token — IAM is the boundary)."""
    function = str(
        os.environ.get("USER_API_FUNCTION") or os.environ.get("EVAL_FUNCTION") or ""
    ).strip()
    if not function:
        raise RuntimeError(
            "AI Assistant evaluation is not configured on this deployment "
            "(USER_API_FUNCTION is unset)."
        )
    import boto3  # noqa: PLC0415 - only on the start path

    client = boto3.client("lambda", region_name=os.environ.get("AWS_REGION"))
    client.invoke(
        FunctionName=function,
        InvocationType="Event",
        Payload=json.dumps(
            {
                "__userApiAsync": "ai-assistant.eval",
                "userId": owner,
                "runId": run_id,
                "startIndex": 0,
            }
        ).encode("utf-8"),
    )


def _case_artifact(run_id: str, case_id: str) -> dict[str, Any]:
    """One case's full artifact (the answer, passages and per-metric errors)."""
    from core.storage import Storage  # noqa: PLC0415 - only on the detail path

    if not case_id:
        return _json(400, {"error": "caseId is required"})
    try:
        artifact = Storage().get_json(layout.ai_assistant_eval_case_key(run_id, case_id))
    except Exception as exc:  # noqa: BLE001 - report, never 500 the admin page
        return _json(502, {"error": f"Could not read the case artifact: {str(exc)[:200]}"})
    if artifact is None:
        return _json(404, {"error": "Case artifact not found"})
    return _json(200, {"artifact": artifact})


def _delete_evaluation(run_id: str, owner: str) -> dict[str, Any]:
    from core.storage import Storage  # noqa: PLC0415

    run = ai_assistant_repo.get_eval_run(owner, run_id)
    if not run:
        return _json(404, {"error": "Evaluation run not found"})
    if str(run.get("status") or "") in {"queued", "running"}:
        return _json(
            409,
            {
                "error": (
                    "This run is still working; deleting it mid-flight would orphan "
                    "the batch. Wait for it to finish, or leave it and start another."
                )
            },
        )
    try:
        ai_assistant_repo.delete_eval_run(owner, run_id)
    except Exception as exc:  # noqa: BLE001
        return _json(502, {"error": f"Could not delete the run: {str(exc)[:200]}"})
    try:
        Storage().delete_prefix(layout.ai_assistant_eval_prefix(run_id))
    except Exception as exc:  # noqa: BLE001 - the run is gone; artifacts are best-effort
        print(f"ai-assistant eval artifact cleanup failed: {exc!r}")
    return _json(200, {"deleted": True, "runId": run_id})


# --- knowledge ----------------------------------------------------------------


def _knowledge(method: str, tail: list[str], body: dict[str, Any]) -> dict[str, Any]:
    """The platform corpus: status on GET, re-ingest on POST.

    Re-ingest is deliberately *not* a reimplementation of ingestion. It starts the
    same Step Functions state machine the S3 → EventBridge → SQS dispatcher starts,
    with the same input shape, so the admin button and a real re-upload run
    identical code. Everything downstream (extract → embed → index, the
    delete-then-write idempotency, the document status transitions and the
    ingestion events the UI reads) is therefore unchanged.
    """
    if tail and tail[0] == "reingest":
        if method != "POST":
            return _json(405, {"error": f"Method not allowed: {method}"})
        return _reingest(body)
    if method != "GET":
        return _json(405, {"error": f"Method not allowed: {method}"})
    return _json(200, _knowledge_payload())


def _reingest(body: dict[str, Any]) -> dict[str, Any]:
    """Start an ingestion execution for one document, or for the whole corpus."""
    import os  # noqa: PLC0415 - only needed on this admin path
    import time  # noqa: PLC0415
    import uuid  # noqa: PLC0415

    import boto3  # noqa: PLC0415

    from data.repositories import documents as docs_repo

    state_machine_arn = str(os.environ.get("INGESTION_STATE_MACHINE_ARN") or "").strip()
    if not state_machine_arn:
        return _json(
            503,
            {
                "error": (
                    "Re-ingest is not configured on this deployment "
                    "(INGESTION_STATE_MACHINE_ARN is unset)."
                )
            },
        )

    kb_id = str(os.environ.get("AI_ASSISTANT_KB_ID") or "kb_platform_docs_0001").strip()
    scope = str(os.environ.get("AI_ASSISTANT_SCOPE") or "platform").strip()
    bucket = str(os.environ.get("S3_BUCKET") or "").strip()

    wanted = str(body.get("documentId") or "").strip()
    try:
        items = docs_repo.list_documents(kb_id)
    except Exception as exc:  # noqa: BLE001 - report, never 500 the admin page
        return _json(502, {"error": f"Could not read the corpus: {str(exc)[:300]}"})

    targets = [
        item
        for item in items
        if not wanted or str(item.get("documentId") or item.get("id") or "") == wanted
    ]
    if wanted and not targets:
        return _json(404, {"error": "No such document in the platform corpus"})
    if not targets:
        return _json(409, {"error": "The platform corpus is empty — nothing to re-ingest"})

    client = boto3.client("stepfunctions", region_name=os.environ.get("AWS_REGION"))
    started: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for item in targets:
        document_id = str(item.get("documentId") or item.get("id") or "")
        file_name = str(item.get("fileName") or "")
        s3_key = str(item.get("s3Key") or item.get("s3_key") or "")
        if not s3_key and bucket and document_id and file_name:
            s3_key = f"raw/{scope}/{kb_id}/{document_id}/{file_name}"
        if not (document_id and s3_key):
            failed.append({"documentId": document_id, "error": "missing s3 key"})
            continue

        # The execution name has to be unique: a STANDARD state machine ignores a
        # repeat name for 90 days, so re-ingesting unchanged content would be
        # silently dropped. The dispatcher uses the object's ETag for this; here a
        # fresh token per click is the equivalent, and the click itself is the
        # idempotency boundary (an operator pressing the button twice gets two
        # runs, which is what a retry means).
        execution_name = f"reingest-{document_id}-{uuid.uuid4().hex[:12]}"
        payload = {
            "userId": scope,
            "knowledgeBaseId": kb_id,
            "documentId": document_id,
            "fileName": file_name,
            "s3Key": s3_key,
            "contentHash": str(item.get("contentHash") or item.get("etag") or ""),
            "trigger": "admin",
            "requestedAt": int(time.time()),
        }
        try:
            client.start_execution(
                stateMachineArn=state_machine_arn,
                name=execution_name,
                input=json.dumps(payload, default=str),
            )
            started.append(
                {
                    "documentId": document_id,
                    "fileName": file_name,
                    "executionName": execution_name,
                }
            )
        except Exception as exc:  # noqa: BLE001 - one bad document must not stop the rest
            failed.append({"documentId": document_id, "error": str(exc)[:200]})

    status = 200 if started else 502
    return _json(
        status,
        {
            "started": started,
            "failed": failed,
            "count": len(started),
            "scope": scope,
            "kbId": kb_id,
        },
    )



def _knowledge_payload() -> dict[str, Any]:
    """Read the reserved scope's documents so an operator can see the corpus."""
    import os  # noqa: PLC0415 - only needed on this admin path

    from data.repositories import documents as docs_repo

    scope = str(os.environ.get("AI_ASSISTANT_SCOPE") or "platform").strip()
    kb_id = str(os.environ.get("AI_ASSISTANT_KB_ID") or "kb_platform_docs_0001").strip()
    rebuild = "make ai-assistant-knowledge && make ai-assistant-upload"
    try:
        items = docs_repo.list_documents(kb_id)
    except Exception as exc:  # noqa: BLE001 - report status, never fail the page
        return {
            "scope": scope,
            "kbId": kb_id,
            "count": 0,
            "statuses": {},
            "documents": [],
            "error": str(exc)[:300],
            "rebuildCommand": rebuild,
        }

    statuses: dict[str, int] = {}
    for item in items:
        status = str(item.get("status") or "unknown")
        statuses[status] = statuses.get(status, 0) + 1

    return {
        "scope": scope,
        "kbId": kb_id,
        "count": len(items),
        "statuses": statuses,
        "documents": [
            {
                "fileName": item.get("fileName"),
                "status": item.get("status"),
                "chunkCount": item.get("chunkCount"),
                "updatedAt": item.get("updatedAt"),
            }
            for item in items[:200]
        ],
        "rebuildCommand": rebuild,
    }
