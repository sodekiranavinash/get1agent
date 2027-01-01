"""Package the SageMaker training output into a mountable adapter archive.

``createTrainingJob`` writes ``output/model.tar.gz``. An adapter inference
component wants a ``tar.gz`` whose **root** holds ``adapter_model.safetensors``,
``adapter_config.json`` and the tokenizer files. This step normalises one into
the other and records a checksum so a later run can prove which weights served.

Kept deliberately small: no merge, ever. The adapter stays an adapter, because
merging would turn a 40–150 MB artifact into a 6–16 GB full model copy per user
and destroy the shared-GPU economics.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import tarfile
from typing import Any

ADAPTER_FILES = (
    "adapter_model.safetensors",
    "adapter_model.bin",
    "adapter_config.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "tokenizer.model",
    "special_tokens_map.json",
    "chat_template.jinja",
    "run.json",
)


def _bucket() -> str:
    from src import storage

    return storage.bucket()


def _client():
    from src import storage

    return storage.client()


def pack_adapter(item: dict[str, Any]) -> dict[str, Any]:
    """Read the job output, write ``adapter.tar.gz`` next to it, return the ref."""
    sub = str(item["userId"])
    tune_id = str(item["tuneId"])
    bucket = _bucket()
    source_key = f"tuning/{sub}/{tune_id}/output/model.tar.gz"
    target_key = f"tuning/{sub}/{tune_id}/adapter.tar.gz"

    body = _client().get_object(Bucket=bucket, Key=source_key)["Body"].read()
    collected: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(body), mode="r:gz") as archive:
        for member in archive.getmembers():
            if not member.isfile():
                continue
            name = os.path.basename(member.name)
            if name not in ADAPTER_FILES:
                continue
            handle = archive.extractfile(member)
            if handle is not None:
                collected[name] = handle.read()

    if "adapter_model.safetensors" not in collected and "adapter_model.bin" not in collected:
        raise ValueError("Training output has no adapter weights")
    if "adapter_config.json" not in collected:
        raise ValueError("Training output has no adapter_config.json")

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, data in sorted(collected.items()):
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            info.mtime = 0
            archive.addfile(info, io.BytesIO(data))
    packed = buffer.getvalue()

    _client().put_object(
        Bucket=bucket,
        Key=target_key,
        Body=packed,
        ContentType="application/gzip",
    )
    digest = hashlib.sha256(packed).hexdigest()

    # The adapter is user data: record what it is, so an export or an erasure
    # knows exactly which object to include.
    manifest = {
        "tuneId": tune_id,
        "baseId": item.get("baseId"),
        "baseRevision": item.get("baseRevision"),
        "rank": 16,
        "files": sorted(collected),
        "sha256": digest,
        "bytes": len(packed),
    }
    _client().put_object(
        Bucket=bucket,
        Key=f"tuning/{sub}/{tune_id}/adapter/manifest.json",
        Body=json.dumps(manifest).encode("utf-8"),
        ContentType="application/json",
    )
    return {
        "s3Uri": f"s3://{bucket}/{target_key}",
        "bytes": len(packed),
        "sha256": digest,
        "files": sorted(collected),
    }
