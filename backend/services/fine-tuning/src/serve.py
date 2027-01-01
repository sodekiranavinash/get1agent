"""Serving: register an adapter inference component and drive a family's copies.

An **adapter inference component** borrows its base component's compute: it has
no ``ComputeResourceRequirements`` of its own, just a ``BaseInferenceComponentName``
and an ``ArtifactUrl`` (a ``tar.gz`` of the adapter). Creating one does not
restart the endpoint and does not affect other tenants.

Every call here is **idempotent** — the pipeline can retry a step without
duplicating components, which matters because a duplicate adapter would consume
a slot for the same tune.
"""

from __future__ import annotations

import os
from typing import Any

NOT_FOUND_CODES = {"ValidationException", "ResourceNotFound", "ResourceNotFoundException"}


def _client():
    import boto3

    # Serving can live in a different region from training (capacity/quota).
    region = (os.environ.get("TUNING_SERVING_REGION") or "").strip() or None
    return boto3.client("sagemaker", region_name=region) if region else boto3.client("sagemaker")


def _code(exc: BaseException) -> str:
    return str(getattr(exc, "response", {}).get("Error", {}).get("Code") or "")


def register_adapter(item: dict[str, Any], served: dict[str, str]) -> None:
    """Create the adapter component if it is not already there."""
    client = _client()
    name = served["inferenceComponent"]
    try:
        client.describe_inference_component(InferenceComponentName=name)
        return
    except Exception as exc:  # noqa: BLE001 - only "not found" is expected here
        if _code(exc) not in NOT_FOUND_CODES:
            raise

    adapter = item.get("adapter") or {}
    artifact = str(adapter.get("s3Uri") or "")
    if not artifact:
        raise ValueError("The adapter artifact is missing")
    client.create_inference_component(
        InferenceComponentName=name,
        EndpointName=served["endpoint"],
        VariantName="AllTraffic",
        Specification={
            # No ComputeResourceRequirements: the adapter runs on the base's GPU.
            "BaseInferenceComponentName": served["baseInferenceComponent"],
            "Container": {"ArtifactUrl": artifact},
        },
        RuntimeConfig={"CopyCount": 1},
        Tags=[
            {"Key": "app", "Value": "get1agent"},
            {"Key": "tuneId", "Value": str(item.get("tuneId") or "")},
        ],
    )


def delete_adapter(tune_id: str) -> None:
    """Remove a failed/deleted tune's adapter (safe if it never existed)."""
    try:
        _client().delete_inference_component(InferenceComponentName=f"tune-{tune_id}")
    except Exception as exc:  # noqa: BLE001
        if _code(exc) not in NOT_FOUND_CODES:
            raise


def set_base_copies(family: str, copies: int) -> None:
    """Set the base component's desired copy count (1 = warm, 0 = idle).

    This is the only place that changes a GPU's existence, so the warm ledger and
    the real capacity can never diverge without both being written.
    """
    component = os.environ.get(f"TUNING_BASE_COMPONENT_{family.upper()}") or f"{family}-base"
    _client().update_inference_component_runtime_config(
        InferenceComponentName=component,
        DesiredRuntimeConfig={"CopyCount": max(0, int(copies))},
    )


def wait_ready(
    name: str,
    *,
    min_copies: int = 1,
    timeout_seconds: float = 480.0,
    poll_seconds: float = 10.0,
) -> None:
    """Wait for an inference component to be InService with enough copies.

    Used by Evaluate: the evaluation invokes both the adapter and the base, so
    the base family has to be warm (one copy) first. A failure here raises so the
    pipeline's Catch routes it to the fail sink instead of reporting fake 0%
    metrics.
    """
    import time

    client = _client()
    deadline = time.time() + max(1.0, float(timeout_seconds))
    last_status = ""
    last_copies = 0
    while True:
        try:
            described = client.describe_inference_component(
                InferenceComponentName=name
            )
        except Exception as exc:  # noqa: BLE001 - not found can be transient
            if _code(exc) == "ValidationException":
                described = None
            else:
                raise
        if described:
            last_status = str(described.get("InferenceComponentStatus") or "")
            runtime = described.get("RuntimeConfig") or {}
            last_copies = int(runtime.get("CurrentCopyCount") or 0)
            if last_status in {"Failed", "Stopped"}:
                raise RuntimeError(
                    f"Inference component {name} is {last_status}: "
                    f"{described.get('FailureReason') or 'no reason given'}"
                )
            if last_status == "InService" and last_copies >= int(min_copies):
                return
        if time.time() >= deadline:
            raise RuntimeError(
                f"Timed out waiting for {name} to be ready "
                f"(status={last_status or 'unknown'}, copies={last_copies})"
            )
        time.sleep(poll_seconds)
