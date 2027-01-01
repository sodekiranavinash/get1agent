"""S3 access for the pipeline, with a local-dev bridge.

Normally the dataset, checkpoints and adapter all live in the platform bucket
and this module is a thin wrapper.

Under Floci the upload lands in the **emulated** S3, but SageMaker (which is
real) cannot read from it. Setting ``TUNING_DATA_BUCKET`` (plus
``TUNING_DATA_S3_ENDPOINT`` when the emulator overrides the global endpoint)
points every read and write at a **real** bucket instead, so the same code path
runs locally and in production with one environment difference. The API's
presign uses the same setting, so the browser uploads straight to the real
bucket and nothing is copied twice.
"""

from __future__ import annotations

import os


def bucket() -> str:
    return (os.environ.get("TUNING_DATA_BUCKET") or os.environ.get("S3_BUCKET") or "").strip()


def use_real_bucket() -> bool:
    return bool(os.environ.get("TUNING_DATA_BUCKET", "").strip())


def client():
    """An S3 client for the tuning bucket (real AWS when the bridge is on)."""
    import boto3

    endpoint = os.environ.get("TUNING_DATA_S3_ENDPOINT", "").strip()
    if endpoint:
        return boto3.client(
            "s3",
            endpoint_url=endpoint,
            region_name=(
                os.environ.get("TUNING_AWS_REGION")
                or os.environ.get("AWS_REGION")
                or "ap-south-1"
            ),
        )
    return boto3.client("s3")


def dataset_key(sub: str, tune_id: str, name: str) -> str:
    return f"tuning/{sub}/{tune_id}/dataset/{name}"


def adapter_key(sub: str, tune_id: str, name: str) -> str:
    return f"tuning/{sub}/{tune_id}/{name}"
