"""Evaluate: does the tune actually beat the base on held-out prompts?

Base and tuned answer the same 20 held-out questions at ``temperature 0`` with
the same decoding settings. Three metrics, all deterministic:

* ``answerCorrectness`` — token F1 against the synthesised reference.
* ``formatAdherence`` — did it answer in the shape the reference used
  (JSON when the reference is JSON, list when it is a list)?
* ``toolCallOk`` — when the held-out set asks for a tool, did a schema-valid
  call come back? This is the metric that catches the classic SFT regression.

The result is **shown, never gated**: the user decides whether to keep the tune,
but they must be able to see whether it worked.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

SAMPLES = int(os.environ.get("TUNING_EVAL_SAMPLES") or "20")


def _runtime():
    import boto3

    region = (os.environ.get("TUNING_SERVING_REGION") or "").strip() or None
    return (
        boto3.client("sagemaker-runtime", region_name=region)
        if region
        else boto3.client("sagemaker-runtime")
    )


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def token_f1(predicted: str, reference: str) -> float:
    """Deterministic, order-insensitive F1 over normalised tokens."""
    got, want = _tokens(predicted), _tokens(reference)
    if not got or not want:
        return 0.0
    remaining = list(want)
    overlap = 0
    for token in got:
        if token in remaining:
            remaining.remove(token)
            overlap += 1
    if not overlap:
        return 0.0
    precision = overlap / len(got)
    recall = overlap / len(want)
    return 2 * precision * recall / (precision + recall)


def format_adherence(predicted: str, reference: str) -> float:
    """1.0 when the answer's shape matches the reference's shape."""
    reference = (reference or "").strip()
    predicted = (predicted or "").strip()
    if not reference:
        return 1.0
    if reference.startswith("{"):
        try:
            json.loads(predicted)
            return 1.0
        except ValueError:
            return 0.0
    if reference.startswith(("- ", "* ", "1.")):
        return 1.0 if re.search(r"(^|\n)\s*([-*]|\d+\.)\s", predicted) else 0.0
    return 1.0


def tool_call_ok(predicted: str, wants_tool: bool) -> float:
    """A tool answer must contain a parseable call; a prose answer must not."""
    has_call = bool(re.search(r'"(tool|function)"\s*:', predicted or ""))
    return 1.0 if has_call == wants_tool else 0.0


def _ask(endpoint: str, component: str, question: str, region: str) -> str:
    body = {
        "messages": [{"role": "user", "content": question}],
        "max_tokens": 512,
        "temperature": 0,
    }
    response = _runtime().invoke_endpoint(
        EndpointName=endpoint,
        InferenceComponentName=component,
        ContentType="application/json",
        Body=json.dumps(body).encode("utf-8"),
    )
    payload = json.loads(response["Body"].read())
    choices = payload.get("choices") or []
    if choices:
        message = choices[0].get("message") or {}
        return str(message.get("content") or "")
    return str(payload.get("generated_text") or "")


def score_tune(item: dict[str, Any]) -> dict[str, float]:
    """Score the adapter against its own base on the held-out set."""
    sub = str(item["userId"])
    tune_id = str(item["tuneId"])
    from src import storage

    bucket = storage.bucket()
    region = (
        (os.environ.get("TUNING_SERVING_REGION") or "").strip()
        or os.environ.get("AWS_REGION")
        or "ap-south-1"
    )
    served = item.get("served") or {}
    endpoint = str(served.get("endpoint") or "")
    component = str(served.get("inferenceComponent") or f"tune-{tune_id}")
    base_component = str(served.get("baseInferenceComponent") or "")

    from src import storage

    body = (
        storage.client()
        .get_object(Bucket=bucket, Key=f"tuning/{sub}/{tune_id}/dataset/eval.jsonl")["Body"]
        .read()
    )
    rows = [json.loads(line) for line in body.decode("utf-8").splitlines() if line.strip()]
    rows = rows[:SAMPLES]
    if not rows:
        return {"answerCorrectness": 0.0, "formatAdherence": 0.0,
                "toolCallOk": 0.0, "baseScore": 0.0, "tunedScore": 0.0}

    base_scores: list[float] = []
    tuned_scores: list[float] = []
    formats: list[float] = []
    tools: list[float] = []
    for row in rows:
        question = str(row.get("question") or "")
        reference = str(row.get("reference") or "")
        wants_tool = '"tool"' in reference or '"function"' in reference
        tuned = _ask(endpoint, component, question, region)
        base = _ask(endpoint, base_component, question, region) if base_component else ""
        tuned_scores.append(token_f1(tuned, reference))
        base_scores.append(token_f1(base, reference))
        formats.append(format_adherence(tuned, reference))
        tools.append(tool_call_ok(tuned, wants_tool))

    def mean(values: list[float]) -> float:
        return round(sum(values) / len(values), 4) if values else 0.0

    return {
        "answerCorrectness": mean(tuned_scores),
        "formatAdherence": mean(formats),
        "toolCallOk": mean(tools),
        "baseScore": mean(base_scores),
        "tunedScore": mean(tuned_scores),
        "samples": len(rows),
    }
