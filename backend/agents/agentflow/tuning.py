"""Run an agent on one of the user's fine-tuned LoRA adapters.

A tune is served by **vLLM multi-LoRA** on a SageMaker endpoint: one base
inference component per model family (cold by default) and one **adapter
inference component** per tune. An adapter borrows its base's compute, so an
adapter cannot answer while its base has zero copies — which is why warmth is a
property of the *family*, and why a run has to make sure the family is awake
before the first token.

Two deliberate choices:

* **No per-token platform charge.** The metered resource is GPU-minutes of warm
  time (billed when the family is warmed and capped by the user's allowance), so
  charging tokens again would double-bill. Tokens are still recorded for the
  Usage page.
* **Transport is SigV4 on the OpenAI-compatible route**, reusing the same
  Strands ``OpenAIModel`` the Vault providers already use — only the auth
  handler changes. That keeps tools, citations, memory and the frame contract
  identical to a platform run.
"""

from __future__ import annotations

import asyncio
import json
import os

from data.repositories import tuning as tuning_repo

TUNED_PREFIX = "tuned:"

# How long a cold run will wait for the base family before failing cleanly.
WARM_BUDGET_SECONDS = int(os.environ.get("TUNING_WARM_BUDGET_SECONDS") or "240")
WARM_POLL_SECONDS = float(os.environ.get("TUNING_WARM_POLL_SECONDS") or "5")


class TuningError(Exception):
    """The tuned model cannot be used for this run."""


def is_tuned_model(model_id: object) -> bool:
    return str(model_id or "").strip().lower().startswith(TUNED_PREFIX)


def parse_tuned_id(model_id: object) -> str:
    raw = str(model_id or "").strip()
    if not raw.lower().startswith(TUNED_PREFIX):
        raise TuningError("Not a tuned model")
    tune_id = raw[len(TUNED_PREFIX) :].strip()
    if not tune_id:
        raise TuningError("Tuned model id is empty")
    return tune_id


def resource_prefix() -> str:
    """Optional namespace for endpoint/component names (e.g. ``get1agent-prod``).

    One env var instead of two per family keeps the AgentCore runtime's
    environment-variable map under its 50-variable limit.
    """
    return os.environ.get("TUNING_RESOURCE_PREFIX", "").strip().strip("-")


def endpoint_for(family: str) -> str:
    override = os.environ.get(f"TUNING_ENDPOINT_{family.upper()}", "").strip()
    if override:
        return override
    prefix = resource_prefix()
    return f"{prefix}-tuned-{family}" if prefix else f"tuned-{family}"


def base_component_for(family: str) -> str:
    override = os.environ.get(f"TUNING_BASE_COMPONENT_{family.upper()}", "").strip()
    if override:
        return override
    prefix = resource_prefix()
    return f"{prefix}-{family}-base" if prefix else f"{family}-base"


def resolve_tuned_model(user_id: str, model_id: object) -> dict[str, object]:
    """Validate ownership + readiness and return everything a run needs.

    Raises :class:`TuningError` rather than falling back to a platform model: a
    silent downgrade would hide the failure and answer with the wrong model.
    """
    tune_id = parse_tuned_id(model_id)
    item = tuning_repo.get_tune(user_id, tune_id)
    if item is None:
        raise TuningError("That tuned model no longer exists")
    status = str(item.get("status") or "")
    if status != "ready":
        raise TuningError(
            f"That tuned model is {status or 'not ready'} — wait for training to finish"
        )
    served = item.get("served") or {}
    family = str(item.get("family") or "").strip()
    if not family:
        raise TuningError("That tuned model has no served family")
    return {
        "tuneId": tune_id,
        "name": str(item.get("name") or tune_id),
        "family": family,
        "baseId": str(item.get("baseId") or ""),
        # Provenance recorded at Register; convention otherwise.
        "endpoint": str(served.get("endpoint") or endpoint_for(family)),
        "inferenceComponent": str(
            served.get("inferenceComponent") or f"tune-{tune_id}"
        ),
        "baseComponent": str(
            served.get("baseInferenceComponent") or base_component_for(family)
        ),
        # `model` on the OpenAI request. vLLM has already resolved the adapter by
        # inference component, so this is only a label.
        "servedModel": str(item.get("baseModel") or item.get("baseId") or family),
    }


def warm_state(family: str) -> dict[str, object]:
    return tuning_repo.get_warm(family)


def serving_region() -> str:
    return (
        os.environ.get("TUNING_SERVING_REGION", "").strip()
        or os.environ.get("BEDROCK_REGION", "").strip()
        or os.environ.get("AWS_REGION", "").strip()
        or "ap-south-1"
    )


def request_warm(family: str, *, minutes: int) -> dict[str, object]:
    """Mark the family warm and ask SageMaker for one copy.

    The DynamoDB item is the source of truth the pickers read; the AWS call is
    best-effort so a permissions gap cannot wedge a run (the reconcile Lambda
    corrects drift either way).
    """
    state = tuning_repo.warm_up(family, minutes=minutes, session_cap=minutes, user_id="")
    component = base_component_for(family)
    try:
        import boto3

        boto3.client("sagemaker", region_name=serving_region()).update_inference_component_runtime_config(
            InferenceComponentName=component,
            DesiredRuntimeConfig={"CopyCount": 1},
        )
    except Exception as exc:  # noqa: BLE001 - reconcile owns the retry
        print(
            json.dumps(
                {
                    "level": "warning",
                    "message": "Could not set the tuning base copy count",
                    "family": family,
                    "component": component,
                    "error": str(exc),
                }
            ),
            flush=True,
        )
    return state


async def wait_until_warm(
    family: str,
    *,
    budget_seconds: int | None = None,
    poll_seconds: float | None = None,
) -> dict[str, object]:
    """Poll the warm item until the family has a copy, or the budget expires."""
    budget = WARM_BUDGET_SECONDS if budget_seconds is None else budget_seconds
    poll = WARM_POLL_SECONDS if poll_seconds is None else poll_seconds
    if serve_mode() == "fake":
        # No GPU exists locally; the mock answers immediately.
        return tuning_repo.get_warm(family)
    waited = 0.0
    while True:
        state = tuning_repo.get_warm(family)
        if state.get("warm") and int(state.get("copies") or 0) > 0:
            return state
        if waited >= budget:
            raise TuningError(
                "The tuned model did not start in time. Try again in a minute."
            )
        await asyncio.sleep(poll)
        waited += poll


def endpoint_url(tuned: dict[str, object], region: str | None = None) -> str:
    """The OpenAI-compatible route for one adapter's inference component."""
    resolved = region or serving_region()
    return (
        f"https://runtime.sagemaker.{resolved}.amazonaws.com"
        f"/endpoints/{tuned['endpoint']}"
        f"/inference-components/{tuned['inferenceComponent']}"
        f"/openai/v1"
    )


def build_tuned_model(tuned: dict[str, object]):
    """A Strands ``OpenAIModel`` against the adapter's SageMaker route, SigV4-signed.

    ``TUNING_SERVE_MODE=fake`` points the same client at a local
    OpenAI-compatible mock (``tools/mock_vllm.py``) instead of SageMaker, so the
    whole chat → tuned model → streaming path can be exercised on a laptop with
    no GPU and no AWS. Only the transport changes; the runtime code is identical.
    """
    from strands.models.openai import OpenAIModel

    region = serving_region()
    if serve_mode() == "fake":
        return OpenAIModel(
            client_args={
                "api_key": "local",
                "base_url": os.environ.get(
                    "TUNING_FAKE_BASE_URL", "http://host.docker.internal:8099/v1"
                ),
                "default_headers": {"user-agent": "get1agent/1.0"},
            },
            model_id=str(tuned["servedModel"]),
            context_window_limit=int(os.environ.get("TUNING_CONTEXT_WINDOW") or "8192"),
        )

    return OpenAIModel(
        client_args={
            # The SDK requires a value; SigV4 overwrites Authorization on the wire.
            "api_key": "sagemaker",
            "base_url": endpoint_url(tuned, region),
            "http_client": _signed_http_client(region),
            "default_headers": {"user-agent": "get1agent/1.0"},
        },
        model_id=str(tuned["servedModel"]),
        context_window_limit=int(os.environ.get("TUNING_CONTEXT_WINDOW") or "8192"),
    )


def serve_mode() -> str:
    return (os.environ.get("TUNING_SERVE_MODE") or "sagemaker").strip().lower()


def _signed_http_client(region: str):
    """httpx client whose auth handler SigV4-signs every request.

    The OpenAI SDK always sets ``Authorization: Bearer …``; the handler replaces
    it with a SigV4 signature, so the same client path works with IAM instead of
    an API key.
    """
    import httpx
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest
    from botocore.session import Session

    class SigV4HttpxAuth(httpx.Auth):
        requires_request_body = True

        def __init__(self, sregion: str) -> None:
            credentials = Session().get_credentials()
            if credentials is None:
                raise TuningError(
                    "No AWS credentials available to sign the tuned-model call"
                )
            self._signer = SigV4Auth(credentials, "sagemaker", sregion)

        def auth_flow(self, request):
            body = request.content or b""
            signed = AWSRequest(
                method=request.method,
                url=str(request.url),
                data=body,
                headers={
                    key: value
                    for key, value in request.headers.items()
                    if key.lower() not in {"authorization", "content-length", "host"}
                },
            )
            self._signer.add_auth(signed)
            for key, value in signed.headers.items():
                request.headers[key] = value
            yield request

    return httpx.Client(auth=SigV4HttpxAuth(region), timeout=300.0)


def record_tuned_usage(user_id: str, usage: dict[str, object] | None) -> None:
    """Record tuned tokens for visibility (never charged per token)."""
    usage = usage or {}
    total = int(usage.get("totalTokens") or 0)
    if not total:
        total = int(usage.get("inputTokens") or 0) + int(usage.get("outputTokens") or 0)
    if user_id and total > 0:
        tuning_repo.bump_usage(user_id, tuned_tokens=total, requests=1)
