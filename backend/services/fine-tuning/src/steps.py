"""Fine-tuning pipeline steps.

One Lambda, several actions, driven by the Step Functions state machine
(``prepare → train → package → register → evaluate``) plus a 1-minute
``reconcile`` rule and the ``fail`` sink.

Two rules shape this module:

* **Every step is idempotent and keyed by ``tuneId``.** A retried execution must
  never create a second GPU job: the training job name is deterministic
  (``tune-<tuneId>``) and AWS rejects a duplicate, which is exactly the guard we
  want.
* **``TUNING_MODE=fake`` short-circuits every AWS call** so the API, UI, stage
  timeline, limits and accounting are exercisable locally (SageMaker is not
  emulated in Floci). Production runs ``TUNING_MODE=sagemaker``.

The training job is defined in one function (:func:`build_train_spec`) so the
exact instance type, spot settings and stopping conditions are unit-testable
without touching AWS.
"""

from __future__ import annotations

import json
import os
import time
import hashlib
import io
import tarfile
from typing import Any

from core import tuning as tuning_core
from data.client import now_iso
from data.repositories import tuning as tuning_repo

STAGE = "fine-tuning"


def mode() -> str:
    return (os.environ.get("TUNING_MODE") or "sagemaker").strip().lower()


def is_fake() -> bool:
    return mode() == "fake"


def bucket() -> str:
    from src import storage

    return storage.bucket()


def _log(message: str, **fields: Any) -> None:
    print(
        json.dumps({"level": "info", "stage": STAGE, "message": message, **fields}),
        flush=True,
    )


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def build_train_spec(
    item: dict[str, Any],
    *,
    image_uri: str,
    role_arn: str,
    bucket_name: str,
    spot: bool | None = None,
    submit_dir: str | None = None,
) -> dict[str, Any]:
    """The exact ``create_training_job`` kwargs for one tune.

    The budget comes from the estimate recorded at creation (tokens/steps), so a
    retried step and the UI agree. `MaxRuntimeInSeconds` is the hard ceiling that
    bounds the bill even if the script misbehaves.
    """
    tune_id = str(item["tuneId"])
    sub = str(item["userId"])
    family = str(item["family"])
    model = tuning_core.base(str(item.get("baseId") or "")) or tuning_core.BASES[0]
    estimate = item.get("estimate") or {}
    steps = int(estimate.get("steps") or tuning_core.PRESETS["standard"]["steps"])
    epochs = int(item.get("epochs") or 1)
    max_minutes = int(os.environ.get("TUNING_MAX_RUNTIME_MINUTES") or "60")
    use_spot = bool(estimate.get("spot")) if spot is None else spot

    hyperparameters = {
        "model_id": model["modelId"],
        "base_revision": str(item.get("baseRevision") or "main"),
        "lora_r": "16",
        "lora_alpha": "32",
        "lora_dropout": "0.05",
        "epochs": str(epochs),
        "max_steps": str(steps),
        "seq_len": str(tuning_core.SEQ_LEN),
        "learning_rate": "0.0002",
        "batch_size": str(tuning_core.BATCH_SIZE),
        "grad_accum": str(tuning_core.GRAD_ACCUM),
        "chat_template": str(item.get("chatTemplate") or "default"),
        "train_s3": f"s3://{bucket_name}/tuning/{sub}/{tune_id}/dataset/train.jsonl",
        "eval_s3": f"s3://{bucket_name}/tuning/{sub}/{tune_id}/dataset/eval.jsonl",
        "adapter_s3": f"s3://{bucket_name}/tuning/{sub}/{tune_id}/adapter/",
    }

    submit = (submit_dir if submit_dir is not None else os.environ.get("TUNING_TRAIN_SUBMIT_DIR", "")).strip()
    if submit:
        # Hugging Face DLC contract: the container downloads a source tarball and
        # runs `sagemaker_program`. This is what lets the pipeline train without
        # building and pushing an ECR image first.
        hyperparameters["sagemaker_program"] = "train.py"
        hyperparameters["sagemaker_submit_directory"] = submit

    spec: dict[str, Any] = {
        # Deterministic: a duplicate StartExecution cannot launch a second GPU
        # job (AWS rejects the name while the first is running).
        "TrainingJobName": f"tune-{tune_id}",
        "AlgorithmSpecification": {
            "TrainingImage": image_uri,
            "TrainingInputMode": "File",
        },
        "RoleArn": role_arn,
        "HyperParameters": hyperparameters,
        "InputDataConfig": [
            {
                "ChannelName": "training",
                "DataSource": {
                    "S3DataSource": {
                        "S3DataType": "S3Prefix",
                        "S3Uri": f"s3://{bucket_name}/tuning/{sub}/{tune_id}/dataset/",
                        "S3DataDistributionType": "FullyReplicated",
                    }
                },
            }
        ],
        "OutputDataConfig": {
            "S3OutputPath": f"s3://{bucket_name}/tuning/{sub}/{tune_id}/output/"
        },
        "ResourceConfig": {
            "InstanceType": str(model["instanceType"]),
            "InstanceCount": 1,
            "VolumeSizeInGB": 100,
        },
        "StoppingCondition": {
            "MaxRuntimeInSeconds": max_minutes * 60,
            "MaxWaitTimeInSeconds": max_minutes * 2 * 60,
        },
        "EnableManagedSpotTraining": use_spot,
        "Tags": [
            {"Key": "app", "Value": "get1agent"},
            {"Key": "feature", "Value": "fine-tuning"},
            {"Key": "userId", "Value": sub},
            {"Key": "tuneId", "Value": tune_id},
            {"Key": "family", "Value": family},
        ],
    }
    if use_spot:
        spec["CheckpointConfig"] = {
            "S3Uri": f"s3://{bucket_name}/tuning/{sub}/{tune_id}/checkpoints/",
            "LocalPath": "/opt/ml/checkpoints",
        }
    hf_token = os.environ.get("TUNING_HF_TOKEN", "").strip()
    if hf_token:
        # Gated base models (e.g. Llama) need a token at download time.
        spec["Environment"] = {"HF_TOKEN": hf_token}
    return spec


def should_cool(state: dict[str, Any], now: str) -> bool:
    """Whether a family's warm window has expired (the reconcile decision)."""
    if not state.get("warm"):
        return False
    until = str(state.get("warmUntil") or "")
    return bool(until) and until <= now


def plan_dataset(tokens: int, preset: str, limits: dict[str, Any]) -> dict[str, Any]:
    """What Prepare will train on — the budget, not the upload, decides."""
    chosen = tuning_core.clamp_preset(preset, limits)
    spec = tuning_core.PRESETS[chosen]
    accepted = min(int(tokens or 0), int(spec["tokens"]))
    return {
        "preset": chosen,
        "acceptedTokens": accepted,
        "droppedTokens": max(0, int(tokens or 0) - accepted),
        "maxSteps": int(spec["steps"]),
        "estimatedPairs": max(0, accepted // 350),
        "tooSmall": accepted < int(os.environ.get("TUNING_MIN_TOKENS") or "2000"),
    }


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------


def prepare(event: dict[str, Any]) -> dict[str, Any]:
    """Plan the dataset (and, for real runs, synthesise + write train/eval)."""
    sub, tune_id = _ids(event)
    item = _require(sub, tune_id)
    limits = tuning_repo.effective_limits(sub)
    dataset = item.get("dataset") or {}
    plan = plan_dataset(int(dataset.get("tokens") or 0), str(item.get("preset") or ""), limits)

    if plan["tooSmall"]:
        return _fail(sub, tune_id, "Not enough usable text to train on — add more content.")
    pair_cap = int(limits["maxPairs"])
    plan["acceptedPairs"] = min(plan["estimatedPairs"], pair_cap)

    if is_fake():
        _log("prepare (fake)", tuneId=tune_id, **plan)
        tuning_repo.set_status(
            sub, tune_id, "preparing", stage="preparing",
            dataset={**dataset, **plan},
        )
        tuning_repo.append_event(
            sub, tune_id,
            message=f"Prepared {plan['acceptedPairs']} pairs from "
                    f"{plan['acceptedTokens']:,} tokens ({plan['preset']}).",
        )
        return {"ok": True, "status": "preparing", **plan}

    from src.prepare import prepare_dataset  # heavy imports stay off the cold path

    result = prepare_dataset(item, plan)
    tuning_repo.set_status(
        sub, tune_id, "preparing", stage="preparing", dataset={**dataset, **plan, **result}
    )
    tuning_repo.append_event(
        sub, tune_id,
        message=f"Prepared {result.get('acceptedPairs', 0)} pairs "
                f"from {plan['acceptedTokens']:,} tokens.",
    )
    return {"ok": True, "status": "preparing", **plan, **result}


def train(event: dict[str, Any]) -> dict[str, Any]:
    """Start the SageMaker training job (idempotently)."""
    sub, tune_id = _ids(event)
    item = _require(sub, tune_id)

    if is_fake():
        _log("train (fake)", tuneId=tune_id)
        tuning_repo.set_status(sub, tune_id, "training", stage="training")
        tuning_repo.append_event(sub, tune_id, message="Training started (fake mode).")
        return {"ok": True, "status": "training", "fake": True}

    spec = build_train_spec(
        item,
        image_uri=os.environ.get("TUNING_TRAIN_IMAGE", ""),
        role_arn=os.environ.get("TUNING_TRAIN_ROLE_ARN", ""),
        bucket_name=bucket(),
        submit_dir=_ensure_submit_dir(),
    )
    created = _create_training_job(spec)
    tuning_repo.set_status(sub, tune_id, "training", stage="training")
    tuning_repo.append_event(
        sub, tune_id,
        message=(
            f"{'Started' if created else 'Already running'}: "
            f"{spec['ResourceConfig']['InstanceType']}, "
            f"{spec['HyperParameters']['max_steps']} steps"
            f"{', spot' if spec['EnableManagedSpotTraining'] else ''}."
        ),
    )
    return {"ok": True, "status": "training", "trainingJob": spec["TrainingJobName"]}


def _ensure_submit_dir() -> str:
    """Upload ``train/`` once and return its ``s3://`` source tarball.

    The Hugging Face DLC installs ``requirements.txt`` from this tarball, which is
    why the pipeline needs no ECR image to get started: the container brings the
    GPU stack, the tarball brings our script and its three extra packages.
    """
    explicit = os.environ.get("TUNING_TRAIN_SUBMIT_DIR", "").strip()
    if explicit:
        return explicit

    from pathlib import Path

    source = Path(__file__).resolve().parents[1] / "train"
    if not source.is_dir():
        return ""
    files = sorted(path for path in source.rglob("*") if path.is_file())
    if not files:
        return ""

    bucket_name = bucket()
    if not bucket_name:
        return ""
    fingerprint = hashlib.sha256(
        "|".join(f"{path.name}:{path.stat().st_size}" for path in files).encode("utf-8")
    ).hexdigest()[:12]
    key = f"tuning/_shared/train-src-{fingerprint}.tar.gz"

    from src import storage

    s3 = storage.client()
    try:
        s3.head_object(Bucket=bucket_name, Key=key)
        return f"s3://{bucket_name}/{key}"
    except Exception:  # noqa: BLE001 - not there yet; upload it
        pass

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for path in files:
            archive.add(path, arcname=str(path.relative_to(source)))
    s3.put_object(
        Bucket=bucket_name,
        Key=key,
        Body=buffer.getvalue(),
        ContentType="application/gzip",
    )
    _log("uploaded training source", key=key, files=len(files))
    return f"s3://{bucket_name}/{key}"


def _create_training_job(spec: dict[str, Any]) -> bool:
    """Create the job, tolerating a retry that hits the same deterministic name."""
    import boto3
    from botocore.exceptions import ClientError

    try:
        boto3.client("sagemaker").create_training_job(**spec)
        return True
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code") or "")
        message = str(exc.response.get("Error", {}).get("Message") or "")
        if code == "ResourceInUse" or "already exist" in message.lower():
            _log("training job already exists", job=spec["TrainingJobName"])
            return False
        raise


def _job_status(tune_id: str) -> str:
    import boto3
    from botocore.exceptions import ClientError

    try:
        described = boto3.client("sagemaker").describe_training_job(
            TrainingJobName=f"tune-{tune_id}"
        )
    except ClientError as exc:
        if "Could not find" in str(exc) or "ValidationException" in str(exc):
            return "Missing"
        raise
    return str(described.get("TrainingJobStatus") or "")


def advance(event: dict[str, Any]) -> dict[str, Any]:
    """Move one tune to its next stage. Idempotent, so a poller can call it.

    This is the local-dev state machine: Floci has no SageMaker event stream to
    react to, so the 1-minute reconciler calls this instead. The same function
    works in production, which means the two environments run the same code.
    """
    sub, tune_id = _ids(event)
    item = _require(sub, tune_id)
    status = str(item.get("status") or "")

    if status == "queued":
        return prepare(event)
    if status == "preparing":
        return train(event)
    if status == "training":
        if is_fake():
            return package(event)
        state = _job_status(tune_id)
        if state == "Completed":
            return package(event)
        if state in {"Failed", "Stopped"}:
            return _fail(sub, tune_id, f"SageMaker job {state.lower()}")
        return {"ok": True, "status": "training", "waiting": True, "job": state}
    if status == "packaging":
        return register(event)
    if status == "registering":
        return evaluate(event)
    return {"ok": True, "status": status, "noop": True}


def package(event: dict[str, Any]) -> dict[str, Any]:
    sub, tune_id = _ids(event)
    item = _require(sub, tune_id)
    adapter_uri = f"s3://{bucket()}/tuning/{sub}/{tune_id}/adapter.tar.gz"
    tuning_repo.set_status(
        sub, tune_id, "packaging", stage="packaging", adapter={"s3Uri": adapter_uri}
    )
    if is_fake():
        tuning_repo.append_event(sub, tune_id, message="Adapter packed (fake mode).")
        return {"ok": True, "status": "packaging", "adapter": adapter_uri}
    from src.package import pack_adapter

    result = pack_adapter(item)
    tuning_repo.update_tune(sub, tune_id, adapter=result)
    tuning_repo.append_event(
        sub, tune_id, message=f"Adapter packed ({int(result.get('bytes') or 0) // 1024} KB)."
    )
    return {"ok": True, "status": "packaging", **result}


def register(event: dict[str, Any]) -> dict[str, Any]:
    """Create the adapter inference component under the family's base."""
    sub, tune_id = _ids(event)
    item = _require(sub, tune_id)
    family = str(item["family"])
    served = {
        "endpoint": os.environ.get(f"TUNING_ENDPOINT_{family.upper()}")
        or f"tuned-{family}",
        "inferenceComponent": f"tune-{tune_id}",
        "baseInferenceComponent": os.environ.get(
            f"TUNING_BASE_COMPONENT_{family.upper()}"
        )
        or f"{family}-base",
    }
    tuning_repo.set_status(sub, tune_id, "registering", stage="registering", served=served)
    if is_fake():
        tuning_repo.append_event(
            sub, tune_id, message=f"Registered on {served['endpoint']} (fake mode)."
        )
        return {"ok": True, "status": "registering", "served": served}

    from src.serve import register_adapter

    register_adapter(item, served)
    tuning_repo.append_event(
        sub, tune_id, message=f"Registered on {served['endpoint']}."
    )
    return {"ok": True, "status": "registering", "served": served}


def evaluate(event: dict[str, Any]) -> dict[str, Any]:
    """Score base vs tuned on the held-out prompts and mark the tune ready."""
    sub, tune_id = _ids(event)
    item = _require(sub, tune_id)
    metrics = {"formatAdherence": 0.0, "toolCallOk": 0.0, "baseScore": 0.0, "tunedScore": 0.0}
    if not is_fake():
        from src import serve
        from src.evaluate import score_tune

        family = str(item.get("family") or "")
        served = item.get("served") or {}
        base_component = str(
            served.get("baseInferenceComponent")
            or os.environ.get(f"TUNING_BASE_COMPONENT_{family.upper()}")
            or f"{family}-base"
        )
        adapter_component = str(served.get("inferenceComponent") or f"tune-{tune_id}")
        was_warm = bool(tuning_repo.get_warm(family).get("warm"))
        timeout = float(os.environ.get("TUNING_EVAL_WARM_TIMEOUT_SECONDS") or "480")
        # Evaluation invokes both the adapter and the base, so the base family
        # must have one copy. Warm it for the evaluation (and cool it back when
        # the user did not ask for a warm session).
        try:
            serve.set_base_copies(family, 1)
            serve.wait_ready(base_component, min_copies=1, timeout_seconds=timeout)
            serve.wait_ready(adapter_component, min_copies=1, timeout_seconds=timeout)
            metrics = score_tune(item)
        finally:
            if not was_warm:
                try:
                    serve.set_base_copies(family, 0)
                except Exception as exc:  # noqa: BLE001 - cooling is best-effort
                    _log("cool after evaluate failed", family=family, error=str(exc))
    tuning_repo.set_status(
        sub, tune_id, "ready", stage="ready", metrics=metrics, readyAt=now_iso()
    )
    tuning_repo.append_event(
        sub, tune_id,
        message=f"Ready — base {metrics.get('baseScore', 0):.0%} vs tuned "
                f"{metrics.get('tunedScore', 0):.0%}.",
    )
    return {"ok": True, "status": "ready", "metrics": metrics}


def fail(event: dict[str, Any]) -> dict[str, Any]:
    """Terminal sink: mark failed, drop the adapter, refund the run."""
    sub, tune_id = _ids(event, required=False)
    if not sub or not tune_id:
        return {"ok": True, "skipped": "no tune"}
    reason = str(event.get("error") or event.get("reason") or "Training failed")
    return _fail(sub, tune_id, reason)


def reconcile(event: dict[str, Any] | None = None) -> dict[str, Any]:
    """One minute: cool expired families, then (optionally) advance active tunes.

    Both halves are idempotent, so a missed tick only delays a step. The stage
    guard (`TUNING_STAGE_MIN_SECONDS`) stops a long-running ``prepare`` from
    being started twice by two overlapping ticks. Production passes
    ``advance=false`` on the 1-minute rule (Step Functions drives the pipeline;
    reconcile only cools/drifts), while local dev and the 10-minute watchdog let
    reconcile advance tunes that lost their execution.
    """
    now = now_iso()
    cooled: list[str] = []
    for state in tuning_repo.list_warm():
        if not should_cool(state, now):
            continue
        family = str(state.get("family") or "")
        if not family:
            continue
        tuning_repo.cool(family)
        if not is_fake():
            try:
                from src.serve import set_base_copies

                set_base_copies(family, 0)
            except Exception as exc:  # noqa: BLE001 - state is already cold
                _log("cool failed", family=family, error=str(exc))
        cooled.append(family)

    advanced: list[dict[str, Any]] = []
    if event and event.get("advance") is False:
        return {"ok": True, "cooled": cooled, "advanced": advanced}
    min_gap = int(os.environ.get("TUNING_STAGE_MIN_SECONDS") or "45")
    for item in tuning_repo.list_active_tunes(limit=10):
        sub = str(item.get("userId") or "")
        tune_id = str(item.get("tuneId") or "")
        if not sub or not tune_id:
            continue
        if _seconds_since(item.get("updatedAt")) < min_gap:
            continue  # another tick is already working on it
        try:
            result = advance({"action": "advance", "userId": sub, "tuneId": tune_id})
            advanced.append({"tuneId": tune_id, **result})
        except Exception as exc:  # noqa: BLE001 - one tune must not block the rest
            _log("advance failed", tuneId=tune_id, error=str(exc))
            _fail(sub, tune_id, f"Pipeline step failed: {exc}")
    return {"ok": True, "cooled": cooled, "advanced": advanced}


def _seconds_since(stamp: Any) -> float:
    from datetime import datetime, timezone

    if not stamp:
        return 1e9
    try:
        parsed = datetime.fromisoformat(str(stamp))
    except ValueError:
        return 1e9
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return max(0.0, (datetime.now(timezone.utc) - parsed).total_seconds())


# ---------------------------------------------------------------------------
# Plumbing
# ---------------------------------------------------------------------------


def _ids(event: dict[str, Any], *, required: bool = True) -> tuple[str, str]:
    sub = str(event.get("userId") or "").strip()
    tune_id = str(event.get("tuneId") or "").strip()
    if required and (not sub or not tune_id):
        raise ValueError("userId and tuneId are required")
    return sub, tune_id


def _require(sub: str, tune_id: str) -> dict[str, Any]:
    item = tuning_repo.get_tune(sub, tune_id)
    if item is None:
        raise ValueError(f"Unknown tune: {tune_id}")
    return item


def _fail(sub: str, tune_id: str, reason: str) -> dict[str, Any]:
    tuning_repo.set_status(sub, tune_id, "failed", stage="failed", error=reason)
    tuning_repo.append_event(sub, tune_id, message=reason, kind="error")
    if not is_fake():
        try:
            from src.serve import delete_adapter

            delete_adapter(tune_id)
        except Exception as exc:  # noqa: BLE001 - cleanup is best-effort
            _log("adapter cleanup failed", tuneId=tune_id, error=str(exc))
    return {"ok": False, "status": "failed", "error": reason}


def set_copies(event: dict[str, Any]) -> dict[str, Any]:
    """Set a family base component's desired copy count (0 idle / 1 warm)."""
    family = str(event.get("family") or "").strip().lower()
    if not family:
        return {"ok": False, "error": "family is required"}
    try:
        copies = max(0, int(event.get("copies") or 0))
    except (TypeError, ValueError):
        return {"ok": False, "error": "copies must be an integer"}
    if is_fake():
        return {"ok": True, "family": family, "copies": copies, "fake": True}
    from src import serve

    try:
        serve.set_base_copies(family, copies)
    except Exception as exc:  # noqa: BLE001
        _log("set copies failed", family=family, copies=copies, error=str(exc))
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "family": family, "copies": copies}


def compare(event: dict[str, Any]) -> dict[str, Any]:
    """Ask the same question to the base model and the tuned adapter."""
    sub, tune_id = _ids(event)
    question = str(event.get("question") or "").strip()
    if not question:
        return {"ok": False, "error": "Ask a question to compare."}
    if len(question) > 4000:
        return {"ok": False, "error": "Question must be at most 4000 characters."}
    item = _require(sub, tune_id)
    status = str(item.get("status") or "")
    if status != "ready":
        return {
            "ok": False,
            "error": f"That tuned model is {status or 'not ready'} — wait for training to finish.",
        }
    family = str(item.get("family") or "")
    served = item.get("served") or {}
    endpoint = str(served.get("endpoint") or os.environ.get(f"TUNING_ENDPOINT_{family.upper()}") or f"tuned-{family}")
    adapter = str(served.get("inferenceComponent") or f"tune-{tune_id}")
    base_component = str(
        served.get("baseInferenceComponent")
        or os.environ.get(f"TUNING_BASE_COMPONENT_{family.upper()}")
        or f"{family}-base"
    )
    base_spec = tuning_core.base(str(item.get("baseId") or "")) or {}
    base_label = str(base_spec.get("label") or item.get("baseId") or family)
    base_model_id = str(base_spec.get("modelId") or item.get("baseId") or family)
    result: dict[str, Any] = {
        "ok": True,
        "tuneId": tune_id,
        "name": str(item.get("name") or tune_id),
        "baseId": str(item.get("baseId") or ""),
        "baseLabel": base_label,
        "baseModelId": base_model_id,
        "family": family,
        "question": question,
    }
    if is_fake():
        result["base"] = {
            "answer": "Fake mode: the untouched base model would answer here.",
            "latencyMs": 0,
            "usage": {},
        }
        result["tuned"] = {
            "answer": "Fake mode: your tuned adapter would answer here in your document's voice.",
            "latencyMs": 0,
            "usage": {},
        }
        return result

    from src import compare as compare_mod
    from src import serve

    warm = tuning_repo.get_warm(family)
    if not warm.get("warm"):
        return {
            "ok": False,
            "warming": False,
            "error": f"The {family} base model is asleep. Warm it up first, then try again.",
        }
    # API Gateway caps this request at 30s, so the whole readiness wait is
    # shared between the two components and kept short; a cold GPU returns a
    # clear retryable message instead of a gateway timeout.
    deadline = time.time() + float(compare_mod.READY_TIMEOUT_SECONDS)
    try:
        serve.wait_ready(
            base_component,
            min_copies=1,
            timeout_seconds=max(1.0, deadline - time.time()),
            poll_seconds=3.0,
        )
        serve.wait_ready(
            adapter,
            min_copies=1,
            timeout_seconds=max(1.0, deadline - time.time()),
            poll_seconds=3.0,
        )
    except Exception:  # noqa: BLE001 - report a retryable warm-up message
        return {
            "ok": False,
            "warming": True,
            "error": "The model is still waking up — wait a moment and try again.",
        }
    try:
        result["base"] = compare_mod.ask(
            endpoint, base_component, question, base_model_id
        )
        result["tuned"] = compare_mod.ask(endpoint, adapter, question, base_model_id)
    except Exception as exc:  # noqa: BLE001
        _log("compare inference failed", tuneId=tune_id, error=str(exc))
        return {"ok": False, "error": f"Comparison request failed: {exc}"}
    return result


ACTIONS = {
    "prepare": prepare,
    "train": train,
    "package": package,
    "register": register,
    "evaluate": evaluate,
    "advance": advance,
    "fail": fail,
    "reconcile": reconcile,
    "set_copies": set_copies,
    "compare": compare,
}
