"""Evaluation runner: retrieve -> generate -> score (RAGAS) -> persist.

Three test surfaces share one worker:

* **RAGAS runs** (`mode=rag|retrieval`) run the *real* retrieval path
  (knowledge-mcp), generate a controlled answer, and score the result with the
  **real `ragas` framework** — retriever metrics against the case's reference
  answer, generator metrics against the retrieved passages.
* **Agent tests** (`task=agent`, `mode=code`) run a saved agent end to end and
  score it with **code only** — no LLM judge: the tool calls it made (name,
  arguments, expected result) are compared against the expectation, and its
  answer against an optional expected answer.
* **A/B runs** (`mode=ab`) retrieve once, generate an answer with each of two
  models, and store both scorecards under the `a.*` / `b.*` namespaces so the
  A/B page (and the report it exports) can read one run.

Every case result is one tiny DynamoDB item (the metrics the UI lists); the
bulky artifact (contexts, answers, per-metric errors) is one S3 object, so the
UI never depends on a slow read.
"""

from __future__ import annotations

import json
import sys
import time
from decimal import Decimal
from typing import Any

from core.mcp_client import McpClientError, call_tool
from core.storage import Storage
from data.client import now_iso
from data.repositories import evals as evals_repo
from retrieval import layout

from . import agent_client, config, generator, store
from . import metrics as metrics_lib
from . import ragas_metrics

SEARCH_TOOL = "search-user-knowledge-bases"

CASE_OK = evals_repo.CASE_OK
CASE_ERROR = evals_repo.CASE_ERROR
CASE_SKIPPED = evals_repo.CASE_SKIPPED

# A/B namespaces: the first model is `a`, the second `b`.
AB_NAMESPACES = ("a", "b")


class EvalError(Exception):
    """A case could not be evaluated."""


def _jsonable(value: Any) -> Any:
    """Convert DynamoDB ``Decimal`` values to plain int/float for JSON/S3."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def _as_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if value in (None, ""):
        return ""
    if isinstance(value, (dict, list)):
        try:
            return json.dumps(value)
        except (TypeError, ValueError):
            return str(value)
    return str(value)


def _tool_payload(response: dict[str, Any]) -> dict[str, Any]:
    """Unwrap the MCP JSON-RPC response to the tool's JSON object."""
    if not isinstance(response, dict):
        raise EvalError("Retrieval returned an invalid response")
    if response.get("error"):
        message = (
            response["error"].get("message")
            if isinstance(response["error"], dict)
            else ""
        )
        raise EvalError(f"Retrieval failed: {message or 'unknown error'}")
    result = response.get("result") or {}
    for part in result.get("content") or []:
        if isinstance(part, dict) and part.get("type") == "text":
            try:
                parsed = json.loads(part.get("text") or "{}")
            except ValueError as exc:
                raise EvalError("Retrieval returned invalid JSON") from exc
            if isinstance(parsed, dict):
                if parsed.get("error"):
                    detail = parsed["error"]
                    message = (
                        detail.get("message") if isinstance(detail, dict) else str(detail)
                    )
                    raise EvalError(f"Retrieval failed: {message}")
                return parsed
    raise EvalError("Retrieval returned no content")


def retrieve(
    user_id: str, query: str, knowledge_base_names: list[str], *, rerank: bool
) -> dict[str, Any]:
    function = config.knowledge_function()
    if not function:
        raise EvalError("Knowledge retrieval is not configured")
    try:
        _, response = call_tool(
            function,
            user_id,
            SEARCH_TOOL,
            {
                "query": query,
                "knowledgeBaseNames": knowledge_base_names,
                "rerank": bool(rerank),
            },
        )
    except McpClientError as exc:
        raise EvalError(f"Retrieval failed: {exc}") from exc
    return _tool_payload(response)


def _contexts_from_chunks(chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    contexts: list[dict[str, Any]] = []
    total = 0
    for chunk in chunks:
        text = str(chunk.get("content") or chunk.get("matchedContent") or "").strip()
        if not text:
            continue
        text = text[: config.MAX_CONTEXT_PASSAGE_CHARS]
        if total + len(text) > config.MAX_CONTEXT_CHARS:
            break
        total += len(text)
        contexts.append(
            {
                "documentId": chunk.get("documentId"),
                "page": chunk.get("page"),
                "fileName": chunk.get("fileName"),
                "text": text,
            }
        )
    return contexts


def case_from_item(item: dict[str, Any]) -> dict[str, Any]:
    """Map a Lab-store dataset item to the runner's case shape."""
    source_input = item.get("input")
    query = ""
    if isinstance(source_input, dict):
        query = str(
            source_input.get("question")
            or source_input.get("query")
            or source_input.get("input")
            or ""
        )
    elif isinstance(source_input, str):
        query = source_input
    metadata = item.get("metadata")
    if not isinstance(metadata, dict):
        metadata = {}
    expected_sources = metadata.get("expectedSources")
    if not isinstance(expected_sources, list):
        expected_sources = []
    expected_calls = metadata.get("expectedToolCalls")
    if not isinstance(expected_calls, list):
        expected_calls = []
    if not expected_calls:
        # Legacy shape: a bare list of tool names.
        names = metadata.get("expectedTools")
        if isinstance(names, list):
            expected_calls = [
                {"name": str(name)} for name in names if str(name or "").strip()
            ]
    return {
        "caseId": str(item.get("id") or ""),
        "query": query,
        "expectedOutput": _as_text(item.get("expectedOutput")),
        "expectedSources": [
            source for source in expected_sources if isinstance(source, dict)
        ],
        "expectedToolCalls": [
            call
            for call in expected_calls[: config.MAX_EVAL_EXPECTED_TOOL_CALLS]
            if isinstance(call, dict)
        ],
        "metadata": metadata,
    }


def _remaining(deadline: float) -> float:
    return max(deadline - time.monotonic(), 0.0)


def _budget_timeout(deadline: float) -> float | None:
    """The per-call RAGAS timeout, bounded by what is left of the run."""
    remaining = _remaining(deadline)
    if remaining <= 1.0:
        return 0.0
    return min(float(config.ragas_timeout()), remaining)


def _score_errors(outcome: ragas_metrics.Outcome) -> dict[str, str]:
    return dict(outcome.errors)


def _evaluate_agent_case(
    *,
    user_id: str,
    case: dict[str, Any],
    run_config: dict[str, Any],
    deadline: float,
) -> dict[str, Any]:
    """Run a saved agent and score it with code (no LLM judge)."""
    query = str(case.get("query") or "")
    expected = case.get("expectedToolCalls") or []
    metrics: dict[str, Any] = {}
    errors: dict[str, str] = {}

    agent_result = agent_client.run_agent(
        user_id=user_id,
        agent_name=str(run_config.get("agentId") or ""),
        question=query,
    )
    answer = str(agent_result.get("answer") or "")
    calls = list(agent_result.get("calls") or [])

    # Order-insensitive, argument- and result-aware comparison (in code).
    metrics.update(metrics_lib.tool_metrics(calls, expected))

    # RAGAS' deterministic tool metrics need no model either, so an agent test
    # still stays judge-free.
    if expected:
        outcome = ragas_metrics.score_tool_calls(
            question=query,
            actual_calls=calls,
            expected_calls=expected,
            timeout=_budget_timeout(deadline),
        )
        metrics.update(outcome.scores)
        errors.update(_score_errors(outcome))

    expected_output = str(case.get("expectedOutput") or "").strip()
    if expected_output and _remaining(deadline) > 1.0:
        metrics["answer_correctness"] = metrics_lib.answer_correctness(
            answer, expected_output
        )

    return {
        "answer": answer,
        "toolCalls": calls,
        "retrieval": {
            "tools": [str(call.get("name") or "") for call in calls],
            "sources": agent_result.get("sources") or [],
        },
        "metrics": metrics,
        "errors": errors,
    }


def _evaluate_rag_case(
    *,
    user_id: str,
    case: dict[str, Any],
    run_config: dict[str, Any],
    knowledge_base_names: list[str],
    deadline: float,
) -> dict[str, Any]:
    """Retrieve, generate (unless retrieval-only) and score with RAGAS."""
    query = str(case.get("query") or "")
    expected_output = str(case.get("expectedOutput") or "").strip()
    mode = str(run_config.get("mode") or config.DEFAULT_MODE)
    rerank = bool(run_config.get("rerank"))

    payload = retrieve(user_id, query, knowledge_base_names, rerank=rerank)
    chunks = payload.get("chunks") or []
    retrieval = {
        "chunks": chunks,
        "sources": payload.get("sources") or [],
        "meta": payload.get("meta") or {},
    }
    contexts = _contexts_from_chunks(chunks)
    texts = [str(context.get("text") or "") for context in contexts]

    metrics: dict[str, Any] = {}
    errors: dict[str, str] = {}
    note = ""

    if mode == config.MODE_RETRIEVAL:
        if not expected_output:
            note = (
                "Context recall and precision need an expected answer "
                "on the case."
            )
        else:
            outcome = ragas_metrics.score_retrieval(
                question=query,
                contexts=texts,
                reference=expected_output,
                timeout=_budget_timeout(deadline),
            )
            metrics.update(outcome.scores)
            errors.update(_score_errors(outcome))
        return {
            "answer": "",
            "answers": {},
            "retrieval": retrieval,
            "contexts": contexts,
            "metrics": metrics,
            "errors": errors,
            "note": note,
        }

    if mode == config.MODE_AB:
        # The two models are chosen per run (validated against EVAL_AB_MODELS by
        # the handler) and compared on the *same* retrieved passages.
        models = [
            str(model)
            for model in (run_config.get("models") or [])
            if str(model or "").strip()
        ][: config.MAX_AB_MODELS]
        if len(models) != config.MAX_AB_MODELS:
            models = list(config.ab_models())[: config.MAX_AB_MODELS]
    else:
        models = [config.answer_model()]
    temperature = (
        config.ab_answer_temperature() if mode == config.MODE_AB else 0.0
    )

    # Retriever metrics are a property of the retrieval, not of the generator,
    # so they are scored once and reported under every namespace an A/B run
    # writes (both models saw exactly the same passages).
    retrieval_metrics: dict[str, float] = {}
    if expected_output:
        outcome = ragas_metrics.score_retrieval(
            question=query,
            contexts=texts,
            reference=expected_output,
            timeout=_budget_timeout(deadline),
        )
        retrieval_metrics = outcome.scores
        errors.update(_score_errors(outcome))
    else:
        note = "Context recall and precision need an expected answer on the case."

    answers: dict[str, Any] = {}
    for index, model in enumerate(models):
        namespace = AB_NAMESPACES[index] if mode == config.MODE_AB else ""
        label = f"{namespace}." if namespace else ""
        entry: dict[str, Any] = {
            "model": model,
            "answer": "",
            "metrics": dict(retrieval_metrics),
        }
        answers[namespace or "answer"] = entry
        for name, value in retrieval_metrics.items():
            metrics[f"{label}{name}"] = value

        if _remaining(deadline) <= 1.0:
            errors[f"{label}generation"] = "Skipped: run budget exhausted"
            entry["error"] = "Skipped: run budget exhausted"
            continue
        try:
            entry["answer"] = generator.generate_answer(
                query, contexts, model=model, temperature=temperature
            )
        except generator.GeneratorError as exc:
            entry["error"] = str(exc)[:1000]
            errors[f"{label}generation"] = entry["error"]
            continue

        answer = entry["answer"]
        if _remaining(deadline) > 1.0:
            outcome = ragas_metrics.score_generation(
                question=query,
                contexts=texts,
                answer=answer,
                timeout=_budget_timeout(deadline),
            )
            entry["metrics"].update(outcome.scores)
            metrics.update({f"{label}{k}": v for k, v in outcome.scores.items()})
            errors.update(
                {f"{label}{k}": v for k, v in _score_errors(outcome).items()}
            )

        if expected_output and _remaining(deadline) > 1.0:
            outcome = ragas_metrics.score_answer_correctness(
                question=query,
                answer=answer,
                reference=expected_output,
                timeout=_budget_timeout(deadline),
            )
            entry["metrics"].update(outcome.scores)
            metrics.update({f"{label}{k}": v for k, v in outcome.scores.items()})
            errors.update(
                {f"{label}{k}": v for k, v in _score_errors(outcome).items()}
            )

    primary = answers.get("a") or answers.get("answer") or {}
    return {
        "answer": primary.get("answer") or "",
        "answers": answers,
        "retrieval": retrieval,
        "contexts": contexts,
        "metrics": metrics,
        "errors": errors,
        "note": note,
    }


def evaluate_case(
    *,
    user_id: str,
    case: dict[str, Any],
    run_config: dict[str, Any],
    knowledge_base_names: list[str],
    storage: Storage,
    artifact_key: str,
    deadline: float,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run one case and return ``(artifact, result)``."""
    case_id = str(case.get("caseId") or "")
    query = str(case.get("query") or "")
    expected_output = str(case.get("expectedOutput") or "").strip()
    expected_sources = case.get("expectedSources") or []
    mode = str(run_config.get("mode") or config.DEFAULT_MODE)
    task = str(run_config.get("task") or config.DEFAULT_TASK)
    rerank = bool(run_config.get("rerank"))

    metrics: dict[str, Any] = {}
    errors: dict[str, str] = {}
    retrieval: dict[str, Any] = {}
    contexts: list[dict[str, Any]] = []
    answer = ""
    answers: dict[str, Any] = {}
    tool_calls: list[dict[str, Any]] = []
    note = ""
    status = CASE_OK
    error = ""

    started = time.perf_counter()
    try:
        if task == config.TASK_AGENT:
            outcome = _evaluate_agent_case(
                user_id=user_id,
                case=case,
                run_config=run_config,
                deadline=deadline,
            )
        else:
            outcome = _evaluate_rag_case(
                user_id=user_id,
                case=case,
                run_config=run_config,
                knowledge_base_names=knowledge_base_names,
                deadline=deadline,
            )
        metrics = outcome["metrics"]
        errors = outcome["errors"]
        retrieval = outcome["retrieval"]
        contexts = outcome.get("contexts") or []
        answer = outcome.get("answer") or ""
        answers = outcome.get("answers") or {}
        tool_calls = outcome.get("toolCalls") or []
        note = outcome.get("note") or ""
        if not metrics and errors:
            status = CASE_ERROR
            error = "; ".join(f"{k}: {v}" for k, v in errors.items())[:1000]
    except Exception as exc:  # noqa: BLE001 - a bad case must not stop the run
        status = CASE_ERROR
        error = str(exc)[:1000]

    latency_ms = int((time.perf_counter() - started) * 1000)
    timestamp = now_iso()
    artifact = {
        "caseId": case_id,
        "query": query,
        "expectedOutput": expected_output,
        "expectedSources": expected_sources,
        "expectedToolCalls": case.get("expectedToolCalls") or [],
        "metadata": case.get("metadata") or {},
        "status": status,
        "error": error,
        "note": note,
        "mode": mode,
        "task": task,
        "rerank": rerank,
        "knowledgeBaseNames": knowledge_base_names,
        "contexts": contexts,
        "retrieval": retrieval,
        "answer": answer,
        "answers": answers,
        "toolCalls": tool_calls,
        "metrics": metrics,
        "metricsErrors": errors,
        "latencyMs": latency_ms,
        "createdAt": timestamp,
    }
    try:
        storage.put_json(artifact_key, _jsonable(artifact))
    except Exception as exc:  # noqa: BLE001 - the metrics still matter
        print(f"eval artifact write failed: {exc!r}", file=sys.stderr)

    result = {
        "caseId": case_id,
        "query": query,
        "status": status,
        "metrics": metrics,
        "artifactKey": artifact_key,
        "error": error,
        "latencyMs": latency_ms,
        "retrievedCount": (
            len(tool_calls)
            if task == config.TASK_AGENT
            else len(retrieval.get("chunks") or [])
        ),
    }
    return artifact, result


def run_evaluation(*, user_id: str, run_id: str) -> dict[str, Any]:
    """Evaluate a Lab-store dataset and persist each case result."""
    run = evals_repo.get_run(user_id, run_id)
    if run is None:
        return {"ok": False, "error": "Evaluation run not found"}

    dataset_name = str(run.get("datasetId") or "")
    full_name = store.full_name(user_id, dataset_name)
    knowledge_base_names = list(run.get("knowledgeBaseNames") or [])
    run_config = run.get("config") or {}

    evals_repo.update_run(
        user_id, run_id, status=evals_repo.RUN_RUNNING, startedAt=now_iso()
    )

    try:
        dataset = store.get_dataset(full_name)
    except store.StoreError as exc:
        evals_repo.update_run(
            user_id,
            run_id,
            status=evals_repo.RUN_FAILED,
            error=f"Dataset unavailable: {exc}",
            completedAt=now_iso(),
        )
        return {"ok": False, "error": str(exc)}

    try:
        items = store.list_dataset_items(full_name)
    except store.StoreError as exc:
        evals_repo.update_run(
            user_id,
            run_id,
            status=evals_repo.RUN_FAILED,
            error=f"Could not load dataset items: {exc}",
            completedAt=now_iso(),
        )
        return {"ok": False, "error": str(exc)}

    cases = [case_from_item(item) for item in items]
    dataset_id = str((dataset or {}).get("id") or full_name)
    experiment_name = f"{dataset_name} · {run_id[:8]}"
    evals_repo.update_run(user_id, run_id, caseCount=len(cases))

    storage = Storage()
    limit = config.max_cases_per_run()
    deadline = time.monotonic() + config.run_budget_seconds()

    metric_rows: list[dict[str, Any]] = []
    completed = 0
    failed = 0
    skipped = 0

    for index, case in enumerate(cases):
        case_id = str(case.get("caseId") or "")
        if index >= limit or _remaining(deadline) <= 2.0:
            evals_repo.put_case_result(
                user_id,
                run_id,
                case_id,
                query=str(case.get("query") or ""),
                status=CASE_SKIPPED,
                metrics={},
                error="Not evaluated (run limit reached)",
            )
            skipped += 1
            continue

        artifact_key = layout.eval_case_key(user_id, run_id, case_id)
        artifact, result = evaluate_case(
            user_id=user_id,
            case=case,
            run_config=run_config,
            knowledge_base_names=knowledge_base_names,
            storage=storage,
            artifact_key=artifact_key,
            deadline=deadline,
        )
        evals_repo.put_case_result(
            user_id,
            run_id,
            case_id,
            query=result["query"],
            status=result["status"],
            metrics=result["metrics"],
            artifact_key=result["artifactKey"],
            error=result["error"],
            latency_ms=result["latencyMs"],
            retrieved_count=result["retrievedCount"],
        )
        if result["status"] == CASE_OK:
            completed += 1
            metric_rows.append(result["metrics"])
            store.emit_experiment_item(
                user_id=user_id,
                experiment_id=run_id,
                experiment_name=experiment_name,
                experiment_description=str(run_config.get("mode") or "rag"),
                dataset_id=dataset_id,
                item_id=case_id,
                item_input=case.get("query"),
                item_output=artifact.get("answer") or "",
                expected_output=case.get("expectedOutput") or None,
                metrics=result["metrics"],
                reasoning="",
                metadata={
                    "agent": (
                        "saved-agent"
                        if run_config.get("task") == config.TASK_AGENT
                        else "knowledge-rag"
                    ),
                    "mode": run_config.get("mode"),
                },
            )
        else:
            failed += 1

    aggregate = metrics_lib.aggregate_metrics(metric_rows)
    evals_repo.update_run(
        user_id,
        run_id,
        status=evals_repo.RUN_COMPLETED,
        completedCount=completed,
        failedCount=failed,
        skippedCount=skipped,
        metrics=aggregate,
        completedAt=now_iso(),
    )
    return {"ok": True, "metrics": aggregate, "completed": completed, "failed": failed}
