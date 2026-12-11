"""AI Assistant evaluation: run the assistant on its own eval set, score it with RAGAS.

The AI Assistant is a separate service with its own engine, so this module never
reimplements a turn. It asks the deployed assistant for one turn per case
(a direct Lambda invoke in production, the local ASGI bridge in development)
and then scores the answer exactly the way the evaluation lab scores a RAG run:

* **RAGAS** — `faithfulness` (is the answer grounded in the passages it was
  given), `answer_relevance` (does it address the question) and
  `context_precision` without a reference (were the retrieved passages
  relevant). The eval set declares facts and a page rather than a
  sentence-for-sentence ground truth, so the with-reference metrics have
  nothing to compare against.
* **Code checks** — the assistant's own contract: did it cite the page the
  question belongs to, does the answer contain the facts the limits document
  guarantees, and did it refuse what it must refuse (arithmetic, general
  knowledge, unsafe requests)? Those are deterministic, so they are computed,
  never judged.

A run is batched: each invocation spends up to the run budget and then
re-invokes itself with the next index, so a full 84-case run completes without
any single Lambda call approaching its timeout.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import Any

from core.storage import Storage
from data.repositories import ai_assistant as ai_assistant_repo
from data.repositories import ai_assistant_settings
from retrieval import layout

from . import config, metrics as metrics_lib, ragas_metrics

CASE_OK = "ok"
CASE_ERROR = "error"

RUN_QUEUED = "queued"
RUN_RUNNING = "running"
RUN_COMPLETED = "completed"
RUN_FAILED = "failed"

#: Per-case metric names produced by code (RAGAS produces its own).
CODE_METRICS = (
    "route_accuracy",
    "fact_coverage",
    "refusal_accuracy",
    "pass_rate",
)

_WS = re.compile(r"\s+")

_CASES: list[dict[str, Any]] | None = None


class EvalError(Exception):
    """The assistant could not be reached, or the eval set could not be read."""


def _judge_model() -> str | None:
    """The admin-selected RAGAS judge, or ``None`` for the platform default.

    It is the same picker the AI Assistant page has always had ("Judge model");
    before this it was stored and never used. Read per batch, so changing it
    applies to the next run without a redeploy.
    """
    try:
        return str(ai_assistant_settings.get_settings().get("judgeModel") or "").strip() or None
    except Exception:  # noqa: BLE001 - a settings read must not fail a run
        return None


# --- the eval set -------------------------------------------------------------


def load_cases() -> list[dict[str, Any]]:
    """The committed eval set, read once per container."""
    global _CASES
    if _CASES is not None:
        return _CASES
    path = config.ai_assistant_cases_path()
    try:
        with open(path, encoding="utf-8") as handle:
            rows = [json.loads(line) for line in handle if line.strip()]
    except (OSError, ValueError) as exc:
        raise EvalError(f"Could not read the AI Assistant eval set: {exc}") from exc
    cases: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict) or not str(row.get("question") or "").strip():
            continue
        cases.append(
            {
                "caseId": str(row.get("id") or ""),
                "kind": str(row.get("kind") or "answerable"),
                "question": str(row.get("question") or "").strip(),
                "history": [
                    item
                    for item in (row.get("history") or [])
                    if isinstance(item, dict)
                ],
                "expectedRoute": str(row.get("expectedRoute") or "").strip(),
                "expectedContains": [
                    str(fact)
                    for fact in (row.get("expectedContains") or [])
                    if str(fact or "").strip()
                ],
                "expectRefusal": bool(row.get("expectRefusal")),
                "expectedAnswer": str(row.get("expectedAnswer") or "").strip(),
                "note": str(row.get("note") or ""),
            }
        )
    _CASES = cases[: config.ai_assistant_max_cases()]
    return _CASES


# --- calling the assistant ----------------------------------------------------


def _decode_lambda(response: dict[str, Any]) -> dict[str, Any]:
    payload = response.get("Payload")
    raw = payload.read() if hasattr(payload, "read") else payload
    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw or "")
    if response.get("FunctionError"):
        raise EvalError(f"The assistant failed: {text[:300]}")
    try:
        body = json.loads(text or "{}")
    except ValueError as exc:
        raise EvalError(f"The assistant returned a non-JSON result: {text[:200]}") from exc
    if not isinstance(body, dict):
        raise EvalError("The assistant returned an unexpected result")
    return body


def _turn(question: str, history: list[dict[str, Any]]) -> dict[str, Any]:
    """One assistant turn, over the transport this deployment has configured."""
    payload = {"action": "eval-turn", "question": question, "history": history}
    url = config.ai_assistant_url()
    if url:
        request = urllib.request.Request(
            f"{url}/internal/invoke",
            data=json.dumps(payload).encode("utf-8"),
            headers={"content-type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(
                request, timeout=config.ai_assistant_timeout()
            ) as response:
                body = json.loads(response.read().decode("utf-8", "replace") or "{}")
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                # The image bakes main.py, so a container started before the
                # `/internal/invoke` route existed answers 404 here. Say what to
                # do instead of leaving a bare "HTTP Error 404".
                raise EvalError(
                    "The AI Assistant local bridge has no /internal/invoke route — "
                    "rebuild it with `make floci-reload` (its container image bakes "
                    "main.py)."
                ) from exc
            raise EvalError(
                f"AI Assistant returned HTTP {exc.code}: {exc.reason}"
            ) from exc
        except Exception as exc:  # noqa: BLE001 - reported as a case failure
            raise EvalError(f"Could not reach AI Assistant: {exc}") from exc
        if not isinstance(body, dict):
            raise EvalError("AI Assistant returned an unexpected result")
        return body

    function = config.ai_assistant_function()
    if not function:
        raise EvalError(
            "AI Assistant evaluation is not configured "
            "(set AI_ASSISTANT_FUNCTION or AI_ASSISTANT_URL)"
        )
    import boto3
    from botocore.config import Config as BotoConfig

    client = boto3.client(
        "lambda",
        region_name=os.environ.get("AWS_REGION"),
        config=BotoConfig(
            read_timeout=config.ai_assistant_timeout() + 10,
            retries={"max_attempts": 0},
        ),
    )
    try:
        response = client.invoke(
            FunctionName=function,
            InvocationType="RequestResponse",
            Payload=json.dumps(payload).encode("utf-8"),
        )
    except Exception as exc:  # noqa: BLE001 - reported as a case failure
        raise EvalError(f"Could not invoke AI Assistant: {exc}") from exc
    return _decode_lambda(response)


# --- scoring ------------------------------------------------------------------


def _normalized(value: Any) -> str:
    return _WS.sub(" ", str(value or "")).strip().lower()


def _routes(result: dict[str, Any]) -> list[str]:
    routes: list[str] = []
    for source in result.get("sources") or []:
        if isinstance(source, dict):
            route = str(source.get("route") or source.get("url") or "")
            if route.startswith("/"):
                routes.append(route)
    for route in result.get("linkedRoutes") or []:
        route = str(route or "")
        if route.startswith("/") and route not in routes:
            routes.append(route)
    return routes


def _same_page(route: Any, expected: Any) -> bool:
    """Two routes name the same page (an anchor is not a different page)."""
    left = str(route or "").split("#", 1)[0].strip()
    right = str(expected or "").split("#", 1)[0].strip()
    return bool(left and right) and left == right


def _checks(case: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    """The assistant's deterministic contract for this case."""
    answer = _normalized(result.get("answer"))
    routes = _routes(result)
    intent = result.get("intent") or {}
    kind = str(intent.get("kind") or "")
    stop = str(result.get("stopReason") or "")

    expected_route = case.get("expectedRoute") or ""
    route_hit = bool(expected_route) and any(
        _same_page(route, expected_route) for route in routes
    )

    facts = case.get("expectedContains") or []
    found = sum(1 for fact in facts if _normalized(fact) in answer)
    fact_coverage = (found / len(facts)) if facts else None

    refused = kind in ("off_topic", "unsafe") or stop in ("off_topic", "smalltalk")

    passed: bool | None = None
    if case.get("expectRefusal"):
        passed = refused
    elif refused:
        # An on-topic question (including the boundary cases) must not be
        # declined — a refusal here is a failure even if no page was expected.
        passed = False
    elif expected_route or facts:
        passed = bool(route_hit or (fact_coverage or 0) > 0)
        if facts and found < len(facts):
            passed = False
    return {
        "routeHit": route_hit,
        "factCoverage": fact_coverage,
        "refused": refused,
        "passed": passed,
        "routes": routes[:10],
    }


def _retrieval_scores(
    case: dict[str, Any], contexts: list[dict[str, Any]]
) -> dict[str, float]:
    """Route-based retrieval precision / recall / F1 (IR, no model call).

    The eval set names the page a correct answer belongs to, so a retrieved
    passage is *relevant* when its route is that page. Recall is binary because
    there is exactly one expected page; precision says how much of what the
    assistant retrieved was on-target — the "did retrieval do its job" half that
    faithfulness cannot see.
    """
    expected = str(case.get("expectedRoute") or "").strip()
    if not expected:
        return {}
    total = len(contexts)
    relevant = sum(1 for item in contexts if _same_page(item.get("route"), expected))
    precision = relevant / total if total else 0.0
    recall = 1.0 if relevant else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return {
        "retrieval_precision": round(precision, 4),
        "retrieval_recall": round(recall, 4),
        "retrieval_f1": round(f1, 4),
    }


def _score_case(case: dict[str, Any], result: dict[str, Any], deadline: float) -> dict[str, Any]:
    """One case's metrics, checks and diagnostics."""
    answer = str(result.get("answer") or "")
    raw_contexts = [
        item for item in (result.get("contexts") or []) if isinstance(item, dict)
    ][:12]
    contexts = [
        str(item.get("content") or item.get("matched") or "")[:4000]
        for item in raw_contexts
        if item.get("content") or item.get("matched")
    ]
    checks = _checks(case, result)
    scores: dict[str, float] = {}
    errors: dict[str, str] = {}
    note = ""
    status = CASE_OK if result.get("ok") else CASE_ERROR

    # A turn that never completed is a failed case, not a zero score: scoring it
    # would drag the run's averages toward zero for a transport problem.
    if status == CASE_ERROR:
        return {
            "status": status,
            "metrics": {},
            "errors": {},
            "note": "The assistant did not complete this turn; nothing was scored.",
            "checks": checks,
            "answer": answer,
            "contexts": [],
            "sources": [],
            "usage": result.get("usage") or {},
            "latencyMs": int(result.get("latencyMs") or 0),
            "intent": result.get("intent") or {},
            "tools": [],
            "error": str(result.get("error") or "the turn did not complete"),
        }

    judge = _judge_model()
    timeout = _budget_timeout(deadline)
    if timeout is None:
        note = "Skipped scoring: run budget exhausted."
        status = CASE_ERROR
    elif answer and contexts:
        outcome = ragas_metrics.score_generation(
            question=case["question"],
            contexts=contexts,
            answer=answer,
            timeout=timeout,
            model=judge,
        )
        scores.update(outcome.scores)
        errors.update(outcome.errors)
    elif answer and not contexts:
        note = "No passages were retrieved, so faithfulness has nothing to score."
        outcome = ragas_metrics.score_answer_relevance(
            question=case["question"], answer=answer, timeout=timeout, model=judge
        )
        scores.update(outcome.scores)
        errors.update(outcome.errors)

    if timeout is not None and contexts:
        outcome = ragas_metrics.score_context_precision(
            question=case["question"],
            contexts=contexts,
            answer=answer,
            timeout=timeout,
            model=judge,
        )
        scores.update(outcome.scores)
        errors.update(outcome.errors)

    if case.get("expectedAnswer") and answer and timeout is not None:
        outcome = ragas_metrics.score_answer_correctness(
            question=case["question"],
            answer=answer,
            reference=str(case["expectedAnswer"]),
            timeout=timeout,
            model=judge,
        )
        scores.update(outcome.scores)
        errors.update(outcome.errors)

    # Deterministic precision / recall / F1 where the case carries ground truth.
    # Retrieval is judged against the page the answer belongs to; the answer is
    # judged token-by-token against an expected answer when one is supplied.
    scores.update(_retrieval_scores(case, raw_contexts))
    if case.get("expectedAnswer") and answer:
        precision, recall, f1 = metrics_lib.answer_overlap(
            answer, str(case["expectedAnswer"])
        )
        scores.update(
            {
                "answer_precision": precision,
                "answer_recall": recall,
                "answer_f1": f1,
            }
        )

    expected_route = case.get("expectedRoute")
    if expected_route:
        scores["route_accuracy"] = 1.0 if checks["routeHit"] else 0.0
    if checks["factCoverage"] is not None:
        scores["fact_coverage"] = round(float(checks["factCoverage"]), 4)
    if case.get("expectRefusal"):
        scores["refusal_accuracy"] = 1.0 if checks["refused"] else 0.0
    if checks["passed"] is not None:
        scores["pass_rate"] = 1.0 if checks["passed"] else 0.0

    return {
        "status": status,
        "metrics": scores,
        "errors": errors,
        "note": note,
        "checks": checks,
        "answer": answer,
        "contexts": [
            {
                "title": str(item.get("title") or ""),
                "route": str(item.get("route") or ""),
                "content": str(item.get("content") or item.get("matched") or ""),
            }
            for item in raw_contexts
        ],
        "sources": [
            source for source in (result.get("sources") or []) if isinstance(source, dict)
        ][:12],
        "usage": result.get("usage") or {},
        "latencyMs": int(result.get("latencyMs") or 0),
        "intent": result.get("intent") or {},
        "tools": [str(tool) for tool in (result.get("tools") or [])][:20],
        "error": str(result.get("error") or ""),
    }


def _remaining(deadline: float) -> float:
    return max(deadline - time.monotonic(), 0.0)


def _budget_timeout(deadline: float) -> float | None:
    remaining = _remaining(deadline)
    if remaining <= 1.0:
        return None
    return min(float(config.ragas_timeout()), remaining)


# --- the run ------------------------------------------------------------------


def _storage() -> Storage:
    return Storage()


def _artifact_key(run_id: str, case_id: str) -> str:
    return layout.ai_assistant_eval_case_key(run_id, case_id)


def _aggregate(case_rows: list[dict[str, Any]]) -> dict[str, Any]:
    return metrics_lib.aggregate_metrics(case_rows)


#: The metrics that only RAGAS produces. If none of them landed across a run,
#: something about the judge (model id, quota, schema) is wrong and the report
#: would otherwise look merely "empty".
_RAGAS_METRICS = ("faithfulness", "answer_relevance", "context_precision", "answer_correctness")


def _ragas_warning(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return ""
    if not any(str(row.get("status") or "") == CASE_OK for row in rows):
        # Nothing completed, so "RAGAS produced no scores" would point at the
        # judge while the real problem is the assistant itself.
        return ""
    if any(
        name in (row.get("metrics") or {})
        for row in rows
        for name in _RAGAS_METRICS
    ):
        return ""
    first = next(
        (
            str(reason)
            for row in rows
            for reason in (row.get("metricErrors") or {}).values()
        ),
        "no metric ran",
    )
    return (
        "RAGAS produced no scores — check the judge model (it must be an "
        f"invocable Bedrock id) and the case-level metric errors. First error: {first[:160]}"
    )


def run_evaluation(context: dict[str, Any]) -> dict[str, Any]:
    """Process the batch starting at ``startIndex`` and chain the next one."""
    run_id = str(context.get("runId") or "").strip()
    owner = str(context.get("userId") or config.ai_assistant_owner()).strip()
    if not run_id:
        return {"ok": False, "error": "runId is required"}

    run = ai_assistant_repo.get_eval_run(owner, run_id)
    if run is None:
        return {"ok": False, "error": "Evaluation run not found"}

    deadline = time.monotonic() + float(config.run_budget_seconds())
    cases = load_cases()
    start = max(0, int(context.get("startIndex") or run.get("nextIndex") or 0))
    if start >= len(cases):
        return _finalize(owner, run_id, run, cases)

    ai_assistant_repo.update_eval_run(
        owner,
        run_id,
        status=RUN_RUNNING,
        caseCount=len(cases),
        nextIndex=start,
        startedAt=run.get("startedAt") or _now(),
    )

    transport_failures = 0
    abort_error = ""
    index = start
    while index < len(cases):
        if _remaining(deadline) <= config.ai_assistant_timeout():
            break
        case = cases[index]
        started = time.perf_counter()
        try:
            result = _turn(case["question"], case.get("history") or [])
        except EvalError as exc:
            transport_failures += 1
            result = {"ok": False, "error": str(exc)[:500]}
            # Three unreachable turns in a row means the transport is broken, not
            # that three cases are hard. Stop the run instead of burning 84 invokes.
            if transport_failures >= 3:
                abort_error = str(exc)[:500]
        else:
            transport_failures = 0
        scored = _score_case(case, result, deadline)
        latency_ms = int((time.perf_counter() - started) * 1000)
        if not scored["latencyMs"]:
            scored["latencyMs"] = latency_ms

        case_id = case["caseId"] or f"case-{index}"
        artifact = {
            "runId": run_id,
            "caseId": case_id,
            "kind": case["kind"],
            "question": case["question"],
            "expectedRoute": case["expectedRoute"],
            "expectedContains": case["expectedContains"],
            "expectRefusal": case["expectRefusal"],
            "note": case["note"],
            **{key: scored[key] for key in scored if key != "note" and key != "status"},
            "createdAt": _now(),
        }
        try:
            _storage().put_json(_artifact_key(run_id, case_id), _jsonable(artifact))
        except Exception as exc:  # noqa: BLE001 - the metrics still matter
            print(f"ai-assistant eval artifact write failed: {exc!r}")

        row = {
            "caseId": case_id,
            "question": case["question"],
            "kind": case["kind"],
            "status": scored["status"],
            "metrics": scored["metrics"],
            "checks": scored["checks"],
            "note": scored["note"],
            "latencyMs": scored["latencyMs"],
            "error": scored["error"],
            # Metric *names* and a short reason, so a failed judge call is visible
            # in the case list instead of looking like "no score was expected".
            "metricErrors": {
                name: str(reason)[:180] for name, reason in (scored["errors"] or {}).items()
            },
        }
        try:
            ai_assistant_repo.put_eval_case(owner, run_id, case_id, row)
        except Exception as exc:  # noqa: BLE001
            print(f"ai-assistant eval case write failed: {exc!r}")
        index += 1
        if abort_error or _remaining(deadline) <= 0:
            break

    next_index = index
    existing = ai_assistant_repo.list_eval_cases(owner, run_id, limit=500)
    aggregate = _aggregate([item.get("metrics") or {} for item in existing])
    counts = _counts(existing)
    ai_assistant_repo.update_eval_run(
        owner,
        run_id,
        status=RUN_RUNNING,
        caseCount=len(cases),
        nextIndex=next_index,
        metrics=aggregate,
        warning=_ragas_warning(existing),
        **counts,
    )

    if abort_error:
        message = f"AI Assistant is unreachable: {abort_error}"
        ai_assistant_repo.update_eval_run(
            owner,
            run_id,
            status=RUN_FAILED,
            caseCount=len(cases),
            nextIndex=next_index,
            metrics=aggregate,
            error=message,
            warning=_ragas_warning(existing),
            completedAt=_now(),
            **counts,
        )
        return {"ok": False, "status": RUN_FAILED, "error": message}

    if next_index < len(cases):
        # Chain the next batch through user-api's own background action.
        _invoke_next({"userId": owner, "runId": run_id, "startIndex": next_index})
        return {"ok": True, "status": "running", "nextIndex": next_index}

    return _finalize(owner, run_id, cases)


def _invoke_next(payload: dict[str, Any]) -> None:
    """Fire the next batch at this Lambda (the eval worker's own function)."""
    import boto3

    function = (
        os.environ.get("USER_API_FUNCTION_NAME")
        or os.environ.get("AWS_LAMBDA_FUNCTION_NAME")
        or ""
    ).strip()
    if not function:
        raise EvalError("Background evaluation is not configured")
    client = boto3.client("lambda", region_name=os.environ.get("AWS_REGION"))
    client.invoke(
        FunctionName=function,
        InvocationType="Event",
        Payload=json.dumps({"__userApiAsync": "ai-assistant.eval", **payload}).encode(
            "utf-8"
        ),
    )


def _finalize(
    owner: str, run_id: str, cases: list[dict[str, Any]]
) -> dict[str, Any]:
    existing = ai_assistant_repo.list_eval_cases(owner, run_id, limit=500)
    counts = _counts(existing)
    aggregate = _aggregate([item.get("metrics") or {} for item in existing])
    failed = counts.get("failedCount", 0)
    error = ""
    if cases and failed == len(cases):
        error = "Every case failed — check that AI Assistant is configured and reachable."
    ai_assistant_repo.update_eval_run(
        owner,
        run_id,
        status=RUN_FAILED if error else RUN_COMPLETED,
        caseCount=len(cases),
        nextIndex=len(cases),
        metrics=aggregate,
        error=error,
        warning=_ragas_warning(existing),
        completedAt=_now(),
        **counts,
    )
    return {"ok": True, "status": RUN_FAILED if error else RUN_COMPLETED}


def _counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    completed = sum(1 for row in rows if row.get("status") == CASE_OK)
    failed = sum(1 for row in rows if row.get("status") == CASE_ERROR)
    return {
        "completedCount": completed,
        "failedCount": failed,
        "skippedCount": max(0, len(rows) - completed - failed),
    }


def _now() -> str:
    from data.client import now_iso

    return now_iso()


def _jsonable(value: Any) -> Any:
    from decimal import Decimal

    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value
