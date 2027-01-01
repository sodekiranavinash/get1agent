#!/usr/bin/env python3
"""Seed a `ready` tuned model in the local table, for the no-GPU check.

The real pipeline reaches `ready` after SageMaker finishes. Locally there is no
SageMaker, so this writes the same item a finished tune would have — including
the `served` names the runtime resolves — and prints the model id to paste into
the chat composer or the agent builder.

It talks to whatever DynamoDB the environment points at, so it works against
Floci (`DYNAMODB_ENDPOINT_URL=http://localhost:8000`) and refuses to run against
real AWS unless you pass ``--i-know-this-is-not-prod``.

Run (from `backend/services/fine-tuning`):
    DYNAMODB_ENDPOINT_URL=http://localhost:8000 \
    DYNAMODB_TABLE=get1agent AWS_REGION=ap-south-1 \
    AWS_ACCESS_KEY_ID=local AWS_SECRET_ACCESS_KEY=local \
    uv run python tools/seed_local_tune.py --user-id u_xxxxxxxxxxxxxxxx
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "packages"))

from data.client import now_iso  # noqa: E402
from data.repositories import tuning as tuning_repo  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user-id", required=True, help="the internal userId (u_…)")
    parser.add_argument("--tune-id", default="tune_local01")
    parser.add_argument("--name", default="Local voice test")
    parser.add_argument("--family", default="qwen")
    parser.add_argument("--base-id", default="qwen3-4b")
    parser.add_argument("--status", default="ready")
    parser.add_argument("--i-know-this-is-not-prod", action="store_true")
    args = parser.parse_args()

    if not args.i_know_this_is_not_prod:
        import os

        endpoint = os.environ.get("DYNAMODB_ENDPOINT_URL", "")
        if "localhost" not in endpoint and "127.0.0.1" not in endpoint:
            print(
                "Refusing to seed: DYNAMODB_ENDPOINT_URL is not local.\n"
                "Pass --i-know-this-is-not-prod if you really mean it.",
                file=sys.stderr,
            )
            return 2

    item = {
        "pk": f"USER#{args.user_id}",
        "sk": f"TUNE#{args.tune_id}",
        "entity": "tune",
        "tuneId": args.tune_id,
        "userId": args.user_id,
        "name": args.name,
        "status": args.status,
        "stage": args.status,
        "baseId": args.base_id,
        "baseModel": "Qwen/Qwen3-4B-Instruct-2507",
        "family": args.family,
        "tier": "small",
        "preset": "quick",
        "epochs": 1,
        "rank": 16,
        "chatTemplate": "hermes",
        "dataset": {"bytes": 41_000, "tokens": 9_000},
        "estimate": {"steps": 8, "minutes": 10.5, "credits": 20},
        "adapter": {"s3Uri": f"s3://local/tuning/{args.user_id}/{args.tune_id}/adapter.tar.gz"},
        "served": {
            "endpoint": f"tuned-{args.family}",
            "inferenceComponent": f"tune-{args.tune_id}",
            "baseInferenceComponent": f"{args.family}-base",
        },
        "metrics": {"formatAdherence": 0.95, "toolCallOk": 0.9, "baseScore": 0.55, "tunedScore": 0.86},
        "createdAt": now_iso(),
        "updatedAt": now_iso(),
    }
    tuning_repo.table().put_item(Item=item)

    # Warm the ledger so the pickers offer it and the run skips the wait.
    tuning_repo.warm_up(args.family, minutes=60, session_cap=60, user_id=args.user_id)

    print("seeded.\n")
    print(f"  model id to select:  tuned:{args.tune_id}")
    print(f"  owner userId:        {args.user_id}")
    print(f"  family (warm):       {args.family}")
    print("\nIf this user is not the signed-in account, sign in as them or")
    print("pass their userId — the runtime refuses a tune it does not own.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
