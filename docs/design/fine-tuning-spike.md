# Running fine-tuning end to end on your machine

Floci does not emulate SageMaker — but that does not stop you. The local stack
already reaches **real AWS** for anything it needs (that is how `user-api` calls
Bedrock). Fine-tuning uses the same trick: **DynamoDB stays in Floci, the GPU
work is real SageMaker**. You get the full flow — upload, train, package,
register, warm, run an agent on your own adapter — with the UI, limits and admin
pages all local.

Cost while you try it: **≈ $0.25–0.60**, mostly the endpoint minutes. The two
things that always cost money are a running endpoint (~$1.13/hr) and a training
job (~$0.15–0.40), so the last section is teardown.

---

## What is real and what is local

| Piece | Where it runs | Notes |
|---|---|---|
| UI, API, limits, admin, auth | Floci (Docker) | unchanged |
| Tune items, usage, warm ledger | DynamoDB Local | unchanged |
| Dataset file, checkpoints, adapter | **real S3** (`TUNING_DATA_BUCKET`) | SageMaker cannot read the emulator |
| Teacher/judge model calls | **real Bedrock** | same override `user-api` uses |
| Training job, endpoint, adapter component | **real SageMaker** (`ap-south-1`) | service-specific endpoint overrides |
| Pipeline progression | Floci EventBridge `rate(1 minute)` → worker `reconcile` | no Step Functions needed locally |

One code path in both environments. The only difference is six environment
variables.

---

## Step 0 — prerequisites

- AWS credentials on the host (`aws sts get-caller-identity` works). Floci
  mounts `~/.aws` into every Lambda, so the containers inherit them.
- A SageMaker **execution role** ARN (`sagemaker:CreateTrainingJob`,
  `CreateInferenceComponent`, S3 read/write on your bucket).
- Quotas: `ml.g5.2xlarge` for training and `ml.g6.xlarge` for hosting. A fresh
  account usually has neither — request them first, or the job waits and dies.
- `BEDROCK_REGION=ap-south-1` (or your region) in `.env`, since the teacher/judge
  calls are real.

## Step 1 — create the real GPU side (once, ~10–15 min)

```bash
cd backend/services/fine-tuning

# what it will do, and what it costs
python3 tools/local_full_flow.py plan --family qwen

# create endpoint + base inference component (Qwen3-0.6B: Apache-2.0, not gated)
python3 tools/local_full_flow.py apply \
  --family qwen \
  --model Qwen/Qwen3-0.6B \
  --instance ml.g6.xlarge \
  --region ap-south-1 \
  --role arn:aws:iam::<account>:role/<sagemaker-role> \
  --bucket get1agent-tuning-dev-<account>
```

It prints the exact block to paste into the repo-root `.env`:

```bash
TUNING_DATA_BUCKET=get1agent-tuning-dev-<account>
TUNING_DATA_S3_ENDPOINT=
TUNING_AWS_REGION=ap-south-1
TUNING_TRAIN_ROLE_ARN=arn:aws:iam::<account>:role/<sagemaker-role>
TUNING_TRAIN_IMAGE=<the vLLM image it resolved>
TUNING_ENDPOINT_QWEN=tuned-qwen
TUNING_BASE_COMPONENT_QWEN=qwen-base
# keep the pipeline on real SageMaker (default) — fake is only for no-GPU demos
TUNING_MODE=sagemaker
TUNING_SERVE_MODE=sagemaker
```

Check it any time with:

```bash
python3 tools/local_full_flow.py status --family qwen
```

## Step 2 — start the stack with the worker provisioned

```bash
make floci-build      # builds every app in backend/registry.json, incl. fine-tuning
make floci            # provisions: function, routes, 1-minute reconcile rule
make ui
```

The worker's environment is built from the `.env` values above (see the
`tuning_env` block in `infra/local/floci/init/ready.d/10-provision.py`).

## Step 3 — train a tune from the UI

1. `/fine-tuning` → **New fine-tune** → pick **Qwen3 4B** (the base the ledger
   expects), **Quick**, drop a `.md`/`.txt`/`.pdf` up to 10 MB.
2. The dialog shows `≈ N min · N credits` before you commit.
3. The job appears as `queued` and the **1-minute reconciler** moves it:
   `queued → preparing → training → packaging → registering → ready`.
   Refresh the page; each stage writes an event you can read.
4. Training appears in the SageMaker console as `tune-<tuneId>` — that is the
   proof the local worker really created a real job.

If a stage fails, the tune lands `failed` with the reason on the card, and the
adapter component is deleted so nothing half-built can be selected.

## Step 4 — warm it and run an agent on it

1. On `/fine-tuning`, press **Warm up** for the family (or wait for the run to
   do it). Wait for the countdown: `Warm · 29:58`.
2. Agent builder → **Model** → your tune appears as `<name> · tuned`.
   Pick it, save, then run from chat.
3. In the run timeline you should see `tuning.warming` (if cold) then
   `tuning.warm`, and the answer streaming from **your adapter**.
4. `/usage` records tuned tokens. Platform credits are deliberately **not**
   charged — warm GPU-minutes are the metered resource.

## Step 5 — tear it down

```bash
python3 tools/local_full_flow.py teardown --family qwen --yes
```

The endpoint is the expensive part: $1.13/hour whether or not anyone calls it.
Adapters you trained stay in S3 (a few tens of MB) so you can re-register them
later.

---

## If a step fails

| Symptom | Cause | Fix |
|---|---|---|
| `TUNING_DATA_BUCKET` missing → presign fails | bridge not set | add it to `.env`, `make floci-reload` |
| Training job `Failed` in seconds | DLC could not install `requirements.txt` | check the job's CloudWatch log; it is the container, not your code |
| `ResourceLimitExceeded` | GPU quota | request `ml.g5.2xlarge` training + `ml.g6.xlarge` hosting |
| Worker `AccessDenied` on SageMaker | container got emulator creds | confirm `FLOCI_SERVICES_LAMBDA_AWS_CONFIG_PATH=${HOME}/.aws` is set, and `AWS_ENDPOINT_URL_SAGEMAKER` points at real AWS |
| `EndpointConfig` rejected | variant shape changed | `plan`/`apply` print the exact call; the docs require no `ModelName` on an IC endpoint |
| Tune stuck in `training` | job still running, or no reconcile tick | `local_full_flow.py status`; then invoke the worker manually with `{"action":"advance","userId":…,"tuneId":…}` |
| Adapter never reaches `InService` | adapter tarball root layout | the archive must hold `adapter_model.safetensors` at the **root**, not in a folder |
| Warm takes minutes | first copy pulls the image | expected on the first warm; later warms are faster |

---

## What this run still does not prove

- **Quality.** One tune on one document is an anecdote. §9's held-out scorecard
  (base vs tuned, `format_adherence`, `tool_call_ok`) is the measurement.
- **Economics.** Multi-tenant savings only appear with real adapters sharing a
  base, and a second copy only when concurrency demands it.
- **Bedrock Custom Model Import.** Not available in `ap-south-1`; a separate,
  cross-region decision.
