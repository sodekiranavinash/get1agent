"""Side-by-side comparison: untouched base model vs a tuned adapter.

Both sides run on the same vLLM multi-LoRA endpoint: the base inference
component answers as the base model, and the adapter inference component
answers with the user's LoRA loaded. The same question and deterministic
decoding settings are used so the difference is the adapter, not sampling.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

MAX_TOKENS = int(os.environ.get("TUNING_COMPARE_MAX_TOKENS") or "256")
READY_TIMEOUT_SECONDS = float(
    os.environ.get("TUNING_COMPARE_READY_TIMEOUT_SECONDS") or "12.0"
)


def _runtime():
    import boto3

    region = (os.environ.get("TUNING_SERVING_REGION") or "").strip() or None
    return (
        boto3.client("sagemaker-runtime", region_name=region)
        if region
        else boto3.client("sagemaker-runtime")
    )


def ask(
    endpoint: str, component: str, question: str, model: str = ""
) -> dict[str, Any]:
    """Ask one component (base or adapter) and return answer, latency and usage."""
    body: dict[str, Any] = {
        "messages": [{"role": "user", "content": question}],
        "max_tokens": MAX_TOKENS,
        "temperature": 0,
    }
    if model:
        # The vLLM container routes by InferenceComponentName; `model` is the
        # base model label on the OpenAI request for both components.
        body["model"] = model
    started = time.perf_counter()
    response = _runtime().invoke_endpoint(
        EndpointName=endpoint,
        InferenceComponentName=component,
        ContentType="application/json",
        Body=json.dumps(body).encode("utf-8"),
    )
    latency_ms = int(round((time.perf_counter() - started) * 1000))
    payload = json.loads(response["Body"].read())
    choices = payload.get("choices") or []
    answer = ""
    if choices:
        message = choices[0].get("message") or {}
        answer = str(message.get("content") or "")
    if not answer:
        answer = str(payload.get("generated_text") or "")
    usage = payload.get("usage") or {}
    return {
        "answer": answer.strip(),
        "latencyMs": latency_ms,
        "usage": {
            "promptTokens": usage.get("prompt_tokens"),
            "completionTokens": usage.get("completion_tokens"),
            "totalTokens": usage.get("total_tokens"),
        },
    }
