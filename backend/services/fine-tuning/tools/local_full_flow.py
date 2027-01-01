#!/usr/bin/env python3
"""Set up the real SageMaker side of fine-tuning for **local** development.

Floci does not emulate SageMaker, so the local stack calls real SageMaker (the
same way `user-api` already calls real Bedrock). This script creates the one
piece that must exist before any tune can serve: a vLLM endpoint with a **base
inference component** for one model family, at zero or one copies.

It is idempotent and does nothing without `--apply`.

    # 1. see exactly what it would create
    python3 tools/local_full_flow.py plan --role arn:aws:iam::…:role/sagemaker

    # 2. create it (≈ 10–15 min, endpoint bills from here)
    python3 tools/local_full_flow.py apply --role … --bucket get1agent-tuning-dev

    # 3. check
    python3 tools/local_full_flow.py status

    # 4. tear it down when you stop (this is the important one)
    python3 tools/local_full_flow.py teardown --yes

Model choice for a first run: **Qwen3-0.6B**. It is Apache-2.0, not gated (no HF
token), and small enough that the endpoint comes up quickly and costs cents.
"""

from __future__ import annotations

import argparse
import json
import sys
import time

ENDPOINT = "tuned-{family}"
BASE_COMPONENT = "{family}-base"
CONFIG_NAME = "tuned-{family}-config"
MODEL_NAME = "tuned-{family}-model"

# vLLM on SageMaker is configured entirely through SM_VLLM_* env vars.
VLLM_ENV = {
    "SM_VLLM_HOST": "0.0.0.0",
    "SM_VLLM_ENABLE_LORA": "true",
    "SM_VLLM_MAX_LORA_RANK": "16",
    "SM_VLLM_MAX_LORAS": "4",
    "SM_VLLM_MAX_CPU_LORAS": "8",
    "VLLM_ALLOW_RUNTIME_LORA_UPDATING": "true",
    "SM_VLLM_ENABLE_AUTO_TOOL_CHOICE": "true",
    "SM_VLLM_TOOL_CALL_PARSER": "hermes",
    "SM_VLLM_MAX_MODEL_LEN": "4096",
    "SM_VLLM_GPU_MEMORY_UTILIZATION": "0.85",
}


def _clients(region: str):
    import boto3

    session = boto3.Session(region_name=region)
    return session, session.client("sagemaker"), session.client("s3")


def _resolve_image(session, region: str, instance: str, override: str) -> str:
    if override:
        return override
    try:
        from sagemaker import image_uris

        return image_uris.retrieve(
            framework="djl-lmi",
            region=region,
            version="0.31.0",
            image_scope="inference",
            instance_type=instance,
        )
    except Exception as exc:  # noqa: BLE001 - SDK absent or version moved
        print(
            "Could not resolve a vLLM image automatically "
            f"({exc}).\nPass --image with the SageMaker vLLM/LMI container URI for "
            f"{region}.",
            file=sys.stderr,
        )
        raise SystemExit(2)


def plan(args) -> None:
    image = "<vLLM DLC image — resolved on apply>"
    print(
        json.dumps(
            {
                "region": args.region,
                "family": args.family,
                "baseModel": args.model,
                "instanceType": args.instance,
                "endpoint": ENDPOINT.format(family=args.family),
                "baseInferenceComponent": BASE_COMPONENT.format(family=args.family),
                "image": image,
                "env": {**VLLM_ENV, "SM_VLLM_MODEL": args.model},
                "estimatedCost": {
                    "whileWarm": "$1.13/hr (ml.g6.xlarge, L4 24 GB)",
                    "atRest": "$0 when DesiredCopyCount = 0",
                    "firstRun": "about $0.25 for a 15-minute up-and-down",
                },
                "creates": [
                    "S3 bucket + placeholder object (model_data is unused; vLLM "
                    "pulls the base from the Hub)",
                    "SageMaker Model",
                    "EndpointConfig (one variant, InstanceType only — models live "
                    "in inference components)",
                    "Endpoint",
                    "Base inference component",
                ],
            },
            indent=2,
        )
    )
    print("\nRe-run with --apply to create it.")


def apply(args) -> None:
    session, sm, s3 = _clients(args.region)
    endpoint = ENDPOINT.format(family=args.family)
    image = _resolve_image(session, args.region, args.instance, args.image)
    env = {**VLLM_ENV, "SM_VLLM_MODEL": args.model, "HF_HUB_ENABLE_HF_TRANSFER": "1"}
    print(f"image: {image}")

    # The bucket holds the dataset, checkpoints and adapters; the base weights
    # come from the Hub, so model_data is only a placeholder.
    try:
        s3.head_bucket(Bucket=args.bucket)
    except Exception:  # noqa: BLE001
        kwargs = {"Bucket": args.bucket}
        if args.region != "us-east-1":
            kwargs["CreateBucketConfiguration"] = {"LocationConstraint": args.region}
        s3.create_bucket(**kwargs)
        print(f"created bucket {args.bucket}")
    s3.put_object(Bucket=args.bucket, Key="tuning/_shared/placeholder.txt", Body=b"ok")

    account = session.client("sts").get_caller_identity()["Account"]
    model_data = f"s3://{args.bucket}/tuning/_shared/placeholder.txt"

    def exists(fn, **kwargs) -> bool:
        try:
            fn(**kwargs)
            return True
        except Exception:  # noqa: BLE001
            return False

    if not exists(sm.describe_model, ModelName=MODEL_NAME.format(family=args.family)):
        sm.create_model(
            ModelName=MODEL_NAME.format(family=args.family),
            ExecutionRoleArn=args.role,
            PrimaryContainer={
                "Image": image,
                "Environment": env,
                "ModelDataUrl": model_data,
            },
        )
        print("created model")

    if not exists(
        sm.describe_endpoint_config,
        EndpointConfigName=CONFIG_NAME.format(family=args.family),
    ):
        sm.create_endpoint_config(
            EndpointConfigName=CONFIG_NAME.format(family=args.family),
            ExecutionRoleArn=args.role,
            # Models live in inference components, so the variant declares only
            # the instance type and the initial count.
            ProductionVariants=[
                {
                    "VariantName": "AllTraffic",
                    "InstanceType": args.instance,
                    "InitialInstanceCount": 1,
                    "InitialVariantWeight": 1.0,
                }
            ],
        )
        print("created endpoint config")

    if not exists(sm.describe_endpoint, EndpointName=endpoint):
        sm.create_endpoint(
            EndpointName=endpoint,
            EndpointConfigName=CONFIG_NAME.format(family=args.family),
        )
        print(f"creating endpoint {endpoint} (this takes a few minutes)…")
        waiter = sm.get_waiter("endpoint_in_service")
        waiter.wait(
            EndpointName=endpoint,
            WaiterConfig={"Delay": 20, "MaxAttempts": 40},
        )
        print("endpoint InService")

    component = BASE_COMPONENT.format(family=args.family)
    if not exists(sm.describe_inference_component, InferenceComponentName=component):
        sm.create_inference_component(
            InferenceComponentName=component,
            EndpointName=endpoint,
            Specification={
                "Container": {"Image": image, "Environment": env},
                "ComputeResourceRequirements": {
                    "NumberOfAcceleratorDevicesRequired": 1,
                    "MinMemoryRequiredInMb": 8192,
                },
            },
            Tags=[{"Key": "app", "Value": "get1agent"}, {"Key": "purpose", "Value": "fine-tuning"}],
        )
        print(f"creating base inference component {component}…")
        _wait_component(sm, component)
        print("base component InService")

    print("\n--- put these in the repo-root .env, then `make floci-reload` ---\n")
    print(f"TUNING_DATA_BUCKET={args.bucket}")
    print(f"TUNING_DATA_S3_ENDPOINT=")
    print(f"TUNING_AWS_REGION={args.region}")
    print(f"TUNING_TRAIN_ROLE_ARN={args.role}")
    print(f"TUNING_TRAIN_IMAGE={image}")
    print(f"TUNING_ENDPOINT_{args.family.upper()}={endpoint}")
    print(f"TUNING_BASE_COMPONENT_{args.family.upper()}={component}")
    print("\nThen: /fine-tuning → New fine-tune → watch the stages advance once a minute.")
    print("Account: " + account)


def _wait_component(sm, name: str, attempts: int = 60) -> None:
    for _ in range(attempts):
        described = sm.describe_inference_component(InferenceComponentName=name)
        status = described.get("InferenceComponentStatus")
        if status == "InService":
            return
        if status in {"Failed", "Stopped"}:
            raise SystemExit(f"component {name} is {status}: {described.get('FailureReason')}")
        time.sleep(15)
    raise SystemExit(f"component {name} did not reach InService in time")


def status(args) -> None:
    _session, sm, _s3 = _clients(args.region)
    endpoint = ENDPOINT.format(family=args.family)
    out: dict = {"endpoint": endpoint}
    try:
        described = sm.describe_endpoint(EndpointName=endpoint)
        out["endpointStatus"] = described.get("EndpointStatus")
        out["instanceType"] = described.get("ProductionVariants", [{}])[0].get("InstanceType")
    except Exception as exc:  # noqa: BLE001
        out["endpointStatus"] = f"missing ({type(exc).__name__})"

    components = []
    try:
        listed = sm.list_inference_components(EndpointNameEquals=endpoint)
        for entry in listed.get("InferenceComponents", []):
            described = sm.describe_inference_component(
                InferenceComponentName=entry["InferenceComponentName"]
            )
            components.append(
                {
                    "name": entry["InferenceComponentName"],
                    "status": described.get("InferenceComponentStatus"),
                    "copies": (described.get("RuntimeConfig") or {}).get("DesiredCopyCount"),
                    "base": (described.get("Specification") or {}).get(
                        "BaseInferenceComponentName"
                    ),
                }
            )
    except Exception as exc:  # noqa: BLE001
        components.append({"error": str(exc)})
    out["components"] = components
    print(json.dumps(out, indent=2))


def teardown(args) -> None:
    if not args.yes:
        raise SystemExit("Refusing to delete without --yes. This stops billing for the endpoint.")
    _session, sm, _s3 = _clients(args.region)
    endpoint = ENDPOINT.format(family=args.family)

    try:
        for entry in sm.list_inference_components(EndpointNameEquals=endpoint).get(
            "InferenceComponents", []
        ):
            sm.delete_inference_component(InferenceComponentName=entry["InferenceComponentName"])
            print(f"deleted component {entry['InferenceComponentName']}")
        time.sleep(20)  # components must go before the endpoint can be deleted
    except Exception as exc:  # noqa: BLE001
        print(f"component cleanup: {exc}")

    for label, fn, kwargs in (
        ("endpoint", sm.delete_endpoint, {"EndpointName": endpoint}),
        (
            "endpoint config",
            sm.delete_endpoint_config,
            {"EndpointConfigName": CONFIG_NAME.format(family=args.family)},
        ),
        (
            "model",
            sm.delete_model,
            {"ModelName": MODEL_NAME.format(family=args.family)},
        ),
    ):
        try:
            fn(**kwargs)
            print(f"deleted {label}")
        except Exception as exc:  # noqa: BLE001
            print(f"{label}: {exc}")
    print("\nS3 objects remain (a few MB). Delete the bucket to remove them entirely.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["plan", "apply", "status", "teardown"])
    parser.add_argument("--family", default="qwen")
    parser.add_argument("--model", default="Qwen/Qwen3-0.6B")
    parser.add_argument("--instance", default="ml.g6.xlarge")
    parser.add_argument("--region", default="ap-south-1")
    parser.add_argument("--role", default="")
    parser.add_argument("--bucket", default="")
    parser.add_argument("--image", default="")
    parser.add_argument("--yes", action="store_true")
    args = parser.parse_args()

    if args.command in {"apply"} and (not args.role or not args.bucket):
        raise SystemExit("--role and --bucket are required for apply (see plan)")

    {"plan": plan, "apply": apply, "status": status, "teardown": teardown}[args.command](args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
