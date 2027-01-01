# Fine-tuning (LoRA adapters) — architecture & implementation

**Status** proposed · **Owner** platform · **Last updated** 2026-12-12

**What this is.** A multi-tenant *parameter-efficient fine-tuning* service inside
get1agent: a user selects one of three open-weight base models, uploads a
knowledge file (≤ 10 MB), and receives a private **LoRA adapter** trained with
**QLoRA** on **Amazon SageMaker AI Training Jobs**, served by **vLLM
multi-LoRA** on a **SageMaker real-time endpoint** through **adapter inference
components**, and selectable as the model for any agent, workflow node or chat
run. Adapters are **cold by default** and are **warmed on demand**, because
GPU-hour billing is the dominant cost and idle capacity must be zero.

**Design constraints, stated up front**

| Constraint | Consequence in the design |
|---|---|
| Cheapest possible when idle | Zero model copies at rest; instance-hour billing only inside a warm session |
| Fast when actually asked | Warm-on-intent, warm state extended per request, 3B-class bases that decode quickly and start in ~1–2 min |
| Usable inside the agent runtime | Tool calling must survive tuning → vLLM tool parsers + tool-call traces in SFT data |
| Region `ap-south-1` | SageMaker in-region; Bedrock Custom Model Import is not available there at all |
| Existing platform | Reuses `ingestion` (extraction/chunking), `retrieval` (RAG), `prompts` (Markdown library), `usage` (credits), `evals` (metrics), the single-table DynamoDB model and the OpenAI-compatible model path already used for Vault providers |

---

## 0. One-page flow

### Training — once per tune (~15–20 min)

```
upload ─▶ prepare ─▶ train ─▶ package ─▶ register ─▶ evaluate ─▶ ready
```

| # | Stage | What it does | Number |
|---|---|---|---|
| 1 | **Upload** | Presigned S3 PUT; `complete` HEADs the object | ≤ 10 MB |
| 2 | **Prepare** | Extract → chunk → teacher synthesises **K=3** → judge filter → dedupe → stratified subsample → ~50 % runtime-shaped | **1 M tokens / 400 steps** |
| 3 | **Train** | SageMaker job, **QLoRA r=16** on a 3–4 B base, Managed Spot + checkpoint | **15–20 min · $0.25–0.45** |
| 4 | **Package** | `adapter.tar.gz` at archive root + SHA-256 + metrics | 20–80 MB |
| 5 | **Register** | **Adapter inference component** under the family's base component | **$0** (base still at 0 copies) |
| 6 | **Evaluate** | 20 held-out prompts, base vs tuned | format ≥ .95 · tools ≥ .95 |
| 7 | **Ready** | Item `ready`, GSI3 projection, notification | — |

### Serving — per question (fast if warm, ~1–2 min if cold)

```
agent stores tuned:<id> ─▶ read item ─▶ read warm ─▶ [cold: warm + ETA] ─▶ SigV4 call ─▶ vLLM adapter ─▶ SSE
```

| # | Step | What it does |
|---|---|---|
| 1 | **Resolve** | `GetItem TUNE#<id>` — ownership + `ready` |
| 2 | **Warm check** | `GetItem FAMILY#<family>`; warm → go, cold → `DesiredCopyCount = 1` + `tuning.warming` frame |
| 3 | **Call** | `POST /endpoints/<ep>/inference-components/tune-<id>/openai/v1/chat/completions`, **SigV4** |
| 4 | **Serve** | vLLM keeps base resident, applies adapter per request, parses tool calls |
| 5 | **Extend** | `warmUntil = max(warmUntil, now + 10 min)` |
| 6 | **Cool** | Idle 10 min, or 60-min session cap → copies 0 → **$0/h** |

### The five facts that explain the design

| Fact | Value |
|---|---|
| Warm cost | **$0.019/min** (L4) · 30-min session ≈ $0.56 |
| Idle cost | **$0** — all families at 0 copies |
| Training cost | **$0.25–0.45** (Quick: $0.10–0.18) |
| Sharing | One warm GPU serves **every** adapter on that base |
| Quality | Task-shaped data (40 %) + train/serve parity (20 %) ≫ model choice (10 %) |

### Limits at a glance

`3 trainings/month · 5 active adapters · 1 M tokens/400 steps · 100–2 000 pairs ·
300 warm min/month · 30-min warm session (cap 60)` — every one of these is an
admin-editable **platform default** with an optional **per-user override** (§10.1).

### What each section answers

| § | Question it answers |
|---|---|
| 1 | Why LoRA/QLoRA, why SageMaker, why not Bedrock CMI |
| 2 | What fine-tuning does and does not do (behaviour vs facts) |
| 3 | End-to-end walkthrough with the artifact at each hop |
| 4 | Which base models qualify, and the three traps |
| 5 | Data prep, QLoRA config, job spec, orchestration, **fixed time budget** |
| 6 | Multi-LoRA serving, warm lifecycle, picker gating |
| 7 | How it plugs into the existing runtime |
| 8 | DynamoDB items, S3 prefixes |
| 9 | **Quality engineering** — parity, rejection sampling, acceptance criteria, symptom→fix |
| 10 | Limits, credits, tuned pricing |
| 11 | API surface |
| 12 | Terraform, IAM, metrics, local mode |
| 13 | Privacy, DPDP, licensing |
| 14 | Failure modes and what the user sees |
| 15 | Cost model and the assumptions to measure |
| 16 | Phases and exit criteria |
| 17–18 | Glossary and likely review questions |

---

## 1. Decisions at a glance

| Layer | Decision | Rejected alternative and why |
|---|---|---|
| Adaptation method | **LoRA** (r=16, α=32) over **QLoRA** (4-bit NF4 base) | Full fine-tuning: 3–4× memory, per-user 6 GB artifact, no shared serving. DoRA/RSLoRA: no measurable benefit at r=16 for tone/format tasks |
| Training compute | **SageMaker AI Training Job**, `ml.g5.2xlarge`, **Managed Spot** + checkpointing | Self-managed GPU: no spot lifecycle management, no checkpoint resume, no quota governance |
| Training orchestration | **Step Functions Standard**, `sagemaker:createTrainingJob.sync` | Lambda polling: 15-min ceiling; EventBridge→SQS: more moving parts for a linear pipeline |
| Serving | **vLLM** on **SageMaker real-time endpoint**, one endpoint per base family, `ml.g6.xlarge`, **0 desired copies** at rest | One endpoint per user: N GPUs for N users. Serverless Inference: CPU-only, 6 GB ceiling |
| Adapter isolation | **Adapter inference components** (`BaseInferenceComponentName` + `ArtifactUrl`) | Merged full-weight copies: 16 GB each, no sharing, no rollback |
| Model access | **OpenAI-compatible route** `/endpoints/{ep}/inference-components/{ic}/openai/v1`, **SigV4**-signed | Bedrock Converse: modified models answer `InvokeModel` only; CMI cannot share adapters, no tools on our families, wrong region |
| Warm control | Explicit **Warm up**, 30-min session, 10-min idle cool, 60-min hard cap, 1-minute reconcile | Pure autoscaling: 15-min scale-in and no session semantics; always-on: ~$822/mo per family |
| Base size | **3–4B class**, one per family | 8B default: 2× warm cost, 3–5 min cold start, 2× training cost, for quality the platform models already provide |

---

## 2. What fine-tuning does — and does not do

This is the framing the product depends on, and it is the first thing to state
in any review.

- **LoRA changes behaviour, not knowledge.** It injects low-rank updates into
  attention/MLP projections, so the model's *style, format, domain vocabulary,
  output structure and refusal patterns* shift. Factual recall is *not*
  reliably improved by 10 MB of prose — at this data scale it produces
  confident, plausible, sometimes memorised, frequently wrong answers.
- **Knowledge is answered by retrieval.** The same uploaded file is optionally
  indexed into a knowledge base, so the tuned model can call
  `search-user-knowledge-bases` and cite instead of recall. Fine-tune for
  behaviour, RAG for facts. The two are complementary and shipped together.
- **The success criterion is a measurement, not a hope.** Each tune is scored
  base-vs-tuned on held-out prompts (§9). A tune that does not beat the base is
  visible to the user.

If a reviewer asks "why not just RAG?", the honest answer is: RAG answers
*what is true*; the tune answers *how this organisation writes, formats and
refuses*. The product needs both, and the page says so.

---

## 3. End-to-end walkthrough

### 3.1 Training run (once per tune, ~30–50 min wall clock)

```
user                user-api              Step Functions            SageMaker            S3
 │  POST presign      │                        │                       │                 │
 ├───────────────────▶│  presigned PUT ────────┼───────────────────────┼────────────────▶│ dataset/raw
 │  PUT 10 MB         │                        │                       │                 │
 ├────────────────────────────────────────────┼───────────────────────┼────────────────▶│
 │  POST job          │  item queued           │                       │                 │
 ├───────────────────▶│  StartExecution ──────▶│                       │                 │
 │                    │                        │ Prepare (Lambda)      │                 │
 │                    │                        │  extract → chunk →    │                 │
 │                    │                        │  synthesise → validate│                 │
 │                    │                        │  → train.jsonl ───────┼────────────────▶│ dataset/train.jsonl
 │                    │                        │ Train                 │                 │
 │                    │                        │  createTrainingJob.sync                  │
 │                    │                        ├──────────────────────▶│ QLoRA fit       │
 │                    │                        │                       │ checkpoints ───▶│ checkpoints/
 │                    │                        │◀────── job complete ──┤ adapter output ─▶│ output/
 │                    │                        │ Package (Lambda)      │                 │
 │                    │                        │  → adapter.tar.gz ────┼────────────────▶│ adapter.tar.gz
 │                    │                        │ Register (Lambda)     │                 │
 │                    │                        │  CreateInferenceComponent (adapter)      │
 │                    │                        │ Evaluate (Lambda)     │                 │
 │                    │                        │  base vs tuned ───────┼────────────────▶│ artifacts/
 │  poll GET /jobs/{id}│  status: ready         │                       │                 │
 │◀──────────────────▶│                        │                       │                 │
```

1. **Presign & upload.** Browser PUTs the file straight to S3 with a presigned
   URL (`tuning/<userId>/<tuneId>/dataset/raw/…`); `complete` HEADs the object
   to verify size and ETag before writing the item. Same pattern as knowledge
   uploads and storage files — the API never proxies bytes.
2. **Create.** `POST /v1/fine-tuning/jobs` validates base family, tier, limits
   and credit balance, writes `USER#<userId>` / `TUNE#<tuneId>` with
   `status=queued`, and starts a **Step Functions Standard** execution
   `tune-<tuneId>` (`Standard` because the run exceeds five minutes).
3. **Prepare** (Lambda, 3 GB / 15 min, bundles `ingestion`): detect format →
   `ingestion.extractors` → `ingestion.chunking` (512 tokens, 64 overlap) →
   synthesise instruction/response pairs with a Bedrock teacher model → filter
   → dedupe → 95/5 split → write `train.jsonl` / `eval.jsonl` → record token
   counts and drop the tune if it is below the minimum example count.
4. **Train** (`sagemaker:createTrainingJob.sync`): the state machine blocks on
   the job. Our own training image on ECR, hyperparameters from the item,
   Managed Spot with `CheckpointConfig` so a reclaimed instance resumes from
   `/opt/ml/checkpoints`.
5. **Package**: normalise `output/model.tar.gz` into `adapter/adapter.tar.gz`
   with the adapter files at the archive root (what an adapter inference
   component mounts), compute SHA-256, write `metrics.json`.
6. **Register**: create the adapter inference component `tune-<tuneId>` under
   the family's base component. This costs nothing and serves nothing until the
   base is warm. Idempotent: `DescribeInferenceComponent` first.
7. **Evaluate**: 20 held-out prompts, base vs tuned, same decoding parameters →
   `baseScore` / `tunedScore` / `toolCallOk` (§9).
8. **Done**: `status=ready`, GSI3 projection updated, notification emitted.

### 3.2 Inference run (per user question, ~1–2 min if cold, <1 s TTFT if warm)

```
chat UI ─ agent runtime (AgentCore) ─ DynamoDB (item + warm state)
                    │
                    ├─ model == "tuned:<tuneId>"
                    │    ├─ GetItem TUNE#<tuneId>          ownership, status=ready
                    │    ├─ GetItem FAMILY#<family>        warm? warmUntil?
                    │    ├─ if cold → SetDesiredCopyCount 1, stream tuning.warming
                    │    └─ OpenAI-compatible chat.completions, SigV4
                    │         POST /endpoints/tuned-qwen25-3b
                    │              /inference-components/tune-<tuneId>
                    │              /openai/v1/chat/completions
                    │         → vLLM: base weights + adapter, tool schemas, SSE
                    └─ frames → SSE → chat timeline (existing runState reducer)
```

1. The run resolves `model: "tuned:<tuneId>"` in `agentflow` and verifies
   ownership (one `GetItem`).
2. Warm state is one `GetItem` on `FAMILY#<family>`. Warm → straight to the
   call. Cold → set desired copy count to 1, emit `tuning.warming`
   (`{family, etaSeconds}`), then poll the item until `warm=true` or the 4-min
   budget expires.
3. The call is a **SigV4-signed** HTTPS request to the family endpoint scoped to
   that tune's **inference component**, using the same OpenAI-compatible client
   path the runtime already uses for Vault providers — only the transport
   changes (httpx auth handler instead of a bearer key).
4. vLLM keeps the base weights resident, loads the adapter by name, applies the
   chat template, and streams tokens. Tool definitions are passed exactly as
   they are for platform models, so `search-user-knowledge-bases`, MCP servers
   and code-interpreter behave identically.
5. `usage` from the response is charged at the tuned rate and added to the
   user's counters; the run's `tool.result` frames, citations, memory and
   tracing are unchanged because it is the same event contract.
6. Every request extends `warmUntil = max(warmUntil, now + 10 min)`.

---

## 4. Base models

Pinned by **git revision SHA** on the tune item, so a re-run months later
trains identical weights. Weights are **mirrored once into S3** at platform
setup ("golden base artifacts") rather than pulled from the Hub at warm time:
no HF token in the serving path, no gated-repo failure, no hub latency, and the
container loads a local path.

| Tier | Family | Model | Params | Licence | vLLM tool parser |
|---|---|---|---|---|---|
| **small (default)** | Alibaba | `Qwen/Qwen3-4B-Instruct-2507` | 4.0 B | Apache-2.0 | `hermes` (tokenizer template already Hermes-style) |
| **small (default)** | Meta | `meta-llama/Llama-3.2-3B-Instruct` | 3.2 B | Llama 3.2 community | `llama3_json` **+ custom chat template** |
| **small (default)** | Microsoft | `microsoft/Phi-4-mini-instruct` | 3.8 B | MIT | `hermes` (see fused-QKV caveat, §4.2) |
| quality (opt-in) | Alibaba | `Qwen/Qwen3-8B` or `Qwen/Qwen3.5-9B` | 8–9 B | Apache-2.0 | `hermes` |
| quality (opt-in) | Mistral | `mistralai/Ministral-3-8B-Instruct-2512` | 8 B | Apache-2.0 | `mistral` |
| quality (opt-in) | Meta | `meta-llama/Llama-3.1-8B-Instruct` | 8 B | Llama 3.1 community | `llama3_json` |

Chosen for three reasons, in this order: **a vLLM tool parser exists** (without
one the model cannot run an agent), **it trains with QLoRA at 24 GB**, and the
licence permits commercial multi-tenant hosting. Popularity is not a criterion.

### 4.1 Candidate matrix — everything we evaluated (checked December 2026)

`LoRA fit` = trainable with QLoRA on one 24 GB GPU at 2 048 tokens.
`Serve fit` = bf16 base + 8 k context + 8 adapter slots on one 24 GB GPU.

| Model | Params | Licence | Context | LoRA fit | Serve fit | Tool parser | Verdict |
|---|---|---|---|---|---|---|---|
| `Qwen/Qwen3-4B-Instruct-2507` | 4.0 B | Apache-2.0 | 256 K | ✅ ~3–4 GB | ✅ comfy | `hermes` | **default pick** — ranked #1 *after* fine-tuning across 8 tasks in a 12-model benchmark, and a non-thinking instruct build (no reasoning tokens to pay for) |
| `meta-llama/Llama-3.2-3B-Instruct` | 3.2 B | Llama 3.2 | 128 K | ✅ ~4 GB | ✅ comfy | `llama3_json` + jinja | **default pick** — largest base→tuned gain of any small model measured; licence familiar to enterprise buyers |
| `microsoft/Phi-4-mini-instruct` | 3.8 B | MIT | 128 K | ⚠️ ~3 GB, needs fused-QKV targets | ✅ | `hermes` | **default pick** — cleanest licence, reasoning-dense; the traps in §4.2 cost a day if ignored |
| `Qwen/Qwen3-8B` | 8.2 B | Apache-2.0 | 128 K | ✅ ~6 GB | ⚠️ tight (16 GB weights) | `hermes` | quality tier; best *pre*-tuning quality in the same benchmark |
| `Qwen/Qwen3.5-9B` | 9.7 B | Apache-2.0 | 256 K | ✅ ~7 GB | ⚠️ tight | `hermes` | quality tier if 8B is not enough; verify the checkpoint exists before pinning |
| `mistralai/Ministral-3-8B-Instruct-2512` | 8 B | Apache-2.0 | 256 K | ✅ | ✅ | `mistral` | quality tier, the Mistral-family representative that actually fits |
| `mistralai/Mistral-7B-Instruct-v0.3` | 7.2 B | Apache-2.0 | 32 K | ✅ | ✅ | `mistral` | safe, boring, well-tested; short context |
| `meta-llama/Llama-3.1-8B-Instruct` | 8 B | Llama 3.1 | 128 K | ✅ | ⚠️ tight | `llama3_json` | quality tier with the widest tooling ecosystem |
| `google/gemma-4-*` (E4B / 12B) | 4–12 B | per model card — **verify**, historically Gemma Terms | 128–256 K | ✅ | ✅ | `functiongemma` / gemma parser | attractive, but licence and parser support must be confirmed before it goes in a dropdown |
| `openai/gpt-oss-20b` | 21 B MoE (3.6 B active) | Apache-2.0 | — | ⚠️ MXFP4 base, unusual for PEFT | ⚠️ needs its native quantisation | harmony-style, not a standard parser | fast to decode (3.6 B active) but the worst fit for a *uniform* LoRA/serving pipeline |
| `Llama-4-Scout` / `Qwen3-30B-A3B` / `Gemma-4-31B` | 30–109 B | mixed | 256 K–1 M | ❌ 24 GB | ❌ 24 GB | varies | out of scope: needs 48–80 GB, so warm cost triples |
| `Qwen3-Next-80B-A3B` | 80 B MoE | Apache-2.0 | 256 K | ❌ | ❌ | `qwen3_xml` | already a *platform* model in this app; not a tuning base |

**Rule of thumb that falls out of the matrix:** the sweet spot for this product
is 3–4 B dense, Apache-2.0 or MIT, with a built-in tool parser. Above ~9 B the
GPU tier — and therefore the warm cost — roughly doubles for quality the
platform models already provide.

### 4.2 Selection criteria and the traps

1. **A tool parser must exist in vLLM.** This is a hard gate, not a
   preference: `-enable-auto-tool-choice` needs a matching `-tool-call-parser`,
   or the model emits tool calls as plain text and the agent loop silently
   breaks. Qwen2.5/Qwen3 carry a Hermes-style template in
   `tokenizer_config.json`, so `hermes` works with no extra file. Llama 3.1/3.2
   need **both** `llama3_json` **and** a shipped chat-template `.jinja` — a
   single flag is not enough, and this is the most common Llama setup failure.
2. **Thinking mode must be off by default.** Qwen3 "thinking" builds spend
   hidden reasoning tokens on every turn, which is the opposite of "fast" and
   inflates the tuned-token bill. Prefer a non-thinking instruct checkpoint
   (`Qwen3-4B-Instruct-2507`) or disable it via the chat template
   (`enable_thinking=false`) and record that in `chatTemplate` on the tune item.
   **Training and serving must use the identical template** or the adapter
   appears to have learned nothing.
3. **Phi-4-mini specifics.** It loads as `Phi3ForCausalLM` with **fused QKV**
   projections, so the usual `q_proj/k_proj/v_proj` target list matches nothing
   and loss falls while the model learns nothing. Target the fused module, and
   note `pad_token_id == eos_token_id` (199999) — getting that wrong produces a
   model that never stops generating.
4. **Vocabulary size drives logit memory.** Phi-4-mini's vocab is ~200 k versus
   Qwen3's ~152 k; both are fine at 8 k context, but it is the reason per-token
   cost differs between otherwise similar 3–4 B bases.
5. **Licence is a product decision, not a footnote.** Apache-2.0 (Qwen,
   Ministral) and MIT (Phi) are the least friction for a commercial multi-tenant
   service. Llama's community licence adds attribution and a 700 M-MAU clause.
   Anything whose licence cannot be stated in one sentence on the page does not
   go in the dropdown — which is why Gemma 4 is marked "verify" rather than
   shipped.
6. **Pin the revision SHA and mirror the weights.** Upstream renames and
   re-uploads happen; a base that moves under a trained adapter invalidates it.
   The golden artifact in S3 (§4) is what makes a tune reproducible a year
   later.
7. **Adding a base is a config change, not a redesign** — one entry in
   `tuning/bases.py` (model id, revision, licence, parser, chat template,
   instance type) plus one Terraform endpoint. Start with three; each extra
   family is another idle-capable endpoint to operate.

**Why 3–4B as the default.** The cost of this feature is GPU-minutes, and model
size sets every term in that equation:

| | 3–4B | 7–8B |
|---|---|---|
| Weights (bf16) | 6–8 GB | 14–16 GB |
| Comfortable instance | `ml.g6.xlarge` (L4, 24 GB) | `ml.g5.2xlarge` (A10G, 24 GB) |
| Warm cost | **$0.019/min** | $0.025/min |
| Cold start (image + weights) | **~1–2 min** | 3–5 min |
| Decode speed (single stream) | ~45–70 tok/s | ~30–45 tok/s |
| QLoRA training (10 MB corpus) | **~20–40 min** | ~40–90 min |
| Training cost | **$0.35–0.70** | $1.30–2.50 |

A 3B tune is strong at exactly what a LoRA on 10 MB of text can deliver —
tone, format, vocabulary, output shape — decodes faster than an 8B, and
becomes warm in roughly a third of the time. Hard reasoning stays with the
platform models. The 8B tier exists so a user who needs it is not blocked; it
is not the default and its higher per-minute cost is shown in the picker.

**Fixed LoRA rank is a serving constraint, not a preference.** SageMaker serves
every adapter on a base at the highest rank present, rounded up to
`1, 8, 16, 32, 64, 128, 256, 320, 512`. If one user trains at r=64, every other
adapter on that base reserves memory for r=64. Therefore `LORA_RANK = 16`,
platform-wide, and it is not a user-facing option.

---

## 5. Training pipeline

### 5.1 Dataset construction

Two lanes, auto-detected. This is where quality is decided.

**A. Knowledge file (default)** — `.txt`, `.md`, `.pdf`, `.docx` ≤ 10 MB:

1. **Extract** — `ingestion.extractors` (PyMuPDF, python-docx, openpyxl).
2. **Chunk** — `ingestion.chunking`, 512 tokens with 64 overlap; child chunks
   only, no parent hydration needed here.
3. **Synthesise SFT pairs** — teacher-model distillation (Self-Instruct style):
   one Bedrock Converse call per chunk with a JSON-Schema output
   (`prompts/fine-tuning/synth_pairs.md`) producing
   `[{instruction, response}]` answered strictly from that chunk. **K = 3
   candidates per chunk, best-of selection** (§9.3), which is the cheapest
   quality upgrade in the pipeline.
4. **Filter** — a second, cheaper call (`prompts/fine-tuning/judge_pairs.md`)
   drops pairs whose response is unsupported by the chunk (hallucination
   filter); normalised-instruction hashing removes duplicates. A chunk with no
   accepted candidate contributes nothing (silence beats a bad example).
5. **Split** — 95/5 train/eval, stratified by source chunk so the eval set is
   not all from the last pages.
6. **Re-shape for the runtime** — ~50 % of accepted pairs are re-rendered with
   the platform system-prompt skeleton and the real tool schemas (§9.4), so the
   adapter is trained on the distribution it will actually see.

Yield ≈ 2–5k pairs from 10 MB; cost ≈ **$0.15–0.60** of platform-model tokens —
the only per-run model cost in training.

**B. Instruction dataset (power users)** — `.jsonl`, either
`{"messages":[{"role","content"}…]}` or `{"prompt","completion"}`; validated
against a JSON Schema, ≤ 20 000 examples, ≤ 2.5 M tokens, deduped, 5 % held out.
It is subsampled to the run's token budget like any other source (§5.5).

**Caps, enforced before the job starts:** 1 M training tokens · 400 optimiser
steps · 2 048 sequence length · ≤ 10 MB upload · ≥ 100 accepted pairs.
See §5.5 — the budget, not the upload size, decides how long the job runs.

**Chat template is fixed per base** and stored on the item. Training and
inference must use the same template or the tune degrades silently — the single
most common source of "my fine-tune did nothing".

### 5.2 QLoRA configuration

`train.py` in `backend/services/fine-tuning/train/` (own image, pinned
`transformers`/`peft`/`trl`/`bitsandbytes`/`accelerate`):

```python
bnb = BitsAndBytesConfig(
    load_in_4bit=True, bnb_4bit_quant_type="nf4",
    bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=torch.bfloat16)

lora = LoraConfig(
    r=16, lora_alpha=32, lora_dropout=0.05, bias="none",
    task_type="CAUSAL_LM",
    # per-architecture; Phi-4-mini needs its fused QKV module instead (§4.2)
    target_modules=["q_proj","k_proj","v_proj","o_proj",
                    "gate_proj","up_proj","down_proj"])

SFTConfig(
    per_device_train_batch_size=2, gradient_accumulation_steps=8,   # eff. 16
    learning_rate=2e-4, lr_scheduler_type="cosine", warmup_ratio=0.03,
    num_train_epochs=2, max_seq_length=2048,
    gradient_checkpointing=True, bf16=True,
    optim="paged_adamw_8bit",
    output_dir="/opt/ml/checkpoints", save_steps=100, save_total_limit=2,
    eval_strategy="steps", eval_steps=100, load_best_model_at_end=True)
```

- **QLoRA**: 4-bit **NF4** quantisation with **double quantisation** of the
  quantisation constants, compute in bf16, base weights frozen. It cuts base
  memory ~4× and lets a 3B train on a 24 GB GPU with room for activations at
  2 048 tokens.
- **Loss masking**: only completion tokens contribute to the loss
  (`train_on_responses_only`), so the model learns to *answer*, not to imitate
  questions.
- **Tool-use preservation**: 10–15 % of training examples carry a tool-call
  trace (or the tool schema in the system prompt with a tool-calling target).
  Without this, SFT on prose Q/A reliably destroys function calling — the most
  common way a fine-tuned agent model regresses.
- **Overfitting control**: 5 % eval split, eval-loss early stop, **1–2 epochs**
  (the default is 1 epoch over the budgeted subsample — more passes rarely help
  a behaviour task and double the wall clock), loss curve persisted and shown in
  the UI.

**Output artifact** (SageMaker `output/model.tar.gz`):
`adapter_model.safetensors` (~20–80 MB at r=16), `adapter_config.json`,
tokenizer files, `run.json` (base revision, dataset hash, hyperparameters,
token counts), `metrics.json` (per-step train/eval loss, billable seconds).

### 5.3 Job specification

```
TrainingJobName        tune-<tuneId>            # deterministic → cannot double-spend
AlgorithmSpecification TrainingImage=<ECR>      # our image, not the HF DLC
ResourceConfig         ml.g5.2xlarge, 1×, 100 GB volume
EnableManagedSpotTraining True
CheckpointConfig       s3://…/tuning/<userId>/<tuneId>/checkpoints/
StoppingCondition      MaxRuntimeInSeconds=7200, MaxWaitTimeInSeconds=14400
OutputDataConfig       s3://…/tuning/<userId>/<tuneId>/output/
```

Measured public reference points for scale: 7B QLoRA on `ml.g5.2xlarge` ≈ 52 min
≈ $1.31; Gemma-3 12B ≈ 99 min ≈ $2.49; 14B on 4×A10G ≈ 100 min ≈ $11.78. Our
corpus is smaller and the base smaller, hence **20–40 min / $0.35–0.70 on
demand, $0.15–0.35 on Spot**.

### 5.4 Orchestration, idempotency, failure

State machine (`Standard`, ≤ 1 year, so a 2-hour training job is not a
constraint):

```
Prepare ─▶ Train(.sync) ─▶ Package ─▶ Register ─▶ Evaluate ─▶ Done
              └───── Catch(States.ALL) ──▶ MarkFailed ──▶ Fail
```

- Every step is keyed by `tuneId`; `Package` and `Register` check current state
  first, so a retried execution is safe.
- `MarkFailed` deletes the adapter inference component and refunds credits, so a
  failed tune can never be selected or served.
- `TrainingJobName` is deterministic: a duplicate `StartExecution` cannot launch
  a second GPU job.
- **Watchdog** (`tuning-watchdog`, EventBridge `rate(10 minutes)`, folded into
  the existing ingestion watchdog): any tune `training` longer than 3 h is
  reconciled against `DescribeTrainingJob` and failed. A Spot job that never
  obtained capacity must not leave a user staring at "Training…".
- Spot interruption is handled by SageMaker (checkpoint sync to S3 and resume);
  `InsufficientCapacity` gets one on-demand retry, then a clear failure.

### 5.5 A fixed training budget — time is a constant, not a function of upload size

**The rule: the platform decides how long a job runs, not the user.** Training
time is driven by *tokens seen*, not by file size, so the budget is expressed in
tokens and optimiser steps, and the upload is subsampled to fit it. A 3 MB
upload and a 10 MB upload finish in the same window.

| Preset | Tokens seen | Max steps | Wall clock | Cost |
|---|---|---|---|---|
| **Quick** | 250 k | 150 | **~8–12 min** | $0.10–0.18 |
| **Standard** (default) | 1 M | 400 | **~15–20 min** | $0.25–0.45 |
| **Thorough** | 2.5 M | 800 | **~30–45 min** | $0.55–0.90 |

Hard ceiling regardless of preset: **2.5 M tokens, 800 steps,
`MaxRuntimeInSeconds = 3600`**. Nothing a user uploads can exceed it.

**Why a step budget and not "N epochs".** One optimiser step consumes
`seq_len × batch × grad_accum = 2 048 × 2 × 8 ≈ 32.8 k` tokens. So
`steps ≈ tokens × epochs / 32.8 k`, and at ~2 000–4 000 train tok/s on an A10G
that is ~8–16 s per step. Capping **steps** makes the run time predictable to
within a few minutes; capping epochs does not.

**The floor is ~8 minutes and it is not training.** Provisioning, image pull,
base-weight load, adapter save/upload and packaging are 3–5 minutes before the
first step and ~2–3 minutes after the last. Never promise a 3-minute tune — the
honest range is 8–45 minutes and the dialog shows the estimate.

**Subsample, don't truncate.** Truncating a 10 MB file would train on its first
pages only. Prepare instead:

1. **Deduplicate** — near-duplicate chunks (SimHash/MinHash) and repeated
   boilerplate (page headers, footers, TOC, page numbers) are dropped. On real
   documents this removes 20–40 % of tokens for free.
2. **Drop low-information chunks** — below a minimum alphabetic-character
   ratio, or with no sentence structure (tables, indexes).
3. **Stratified subsample** to the preset's token budget, evenly across the
   document and across sections, so coverage is preserved.
4. **Cap accepted pairs** at 2 000, then compute `steps` from the actual token
   count: `steps = min(maxSteps, ceil(tokens × epochs / 32.8k))`.

Therefore: **more upload buys coverage, not duration.** A user who gives 10 MB
instead of 3 MB gets a tune that has seen the whole document (better
representation) in the same 15 minutes — which is exactly the behaviour we want
to encourage, instead of punishing it with a longer job.

**Preset → instance policy.** Quick runs **on-demand** (predictable start, no
Spot wait); Standard and Thorough run **Managed Spot** with checkpointing
(cheaper, may wait for capacity). A capacity wait shows as
`waiting for GPU capacity` with elapsed time, not as a frozen progress bar.

**Shown before the user commits.** The dialog prints
`≈ 16 min · ≈ $0.34 · 1 842 examples` from the measured token count at Prepare,
so the trade-off is visible rather than discovered. Re-run "Improve" reuses the
same budget — a retry is never more expensive than the first attempt.

**Optional later:** SageMaker **training warm pools**
(`KeepAlivePeriodInSeconds`) keep an instance hot for ~15 minutes, cutting the
start overhead of an immediate retry to seconds. Worth enabling only if
"Improve" turns out to be common, since an idle warm pool bills like a running
instance.

---

## 6. Serving architecture

### 6.1 Topology

```
                    ┌────────────── ml.g6.xlarge (L4, 24 GB) ──────────────┐
                    │  vLLM  •  base weights resident  •  KV cache pool    │
  family endpoint   │  ┌─────────────┐  ┌───────────────────────────────┐  │
  tuned-qwen25-3b ──┼──│ base IC     │  │ adapter ICs (borrow base GPU) │  │
                    │  │ qwen25-3b   │◀─│ tune-a  tune-b  tune-c  …     │  │
                    │  └─────────────┘  └───────────────────────────────┘  │
                    └─────────────────────────────────────────────────────┘
                       desired copies 0 at rest → $0/h
                       desired copies 1 when warm → $1.127/h
```

- **One endpoint per base family.** Three 3B models plus per-model KV cache and
  adapter slots do not fit one 24 GB GPU; a `g6.12xlarge` (4 GPUs ≈ $5/h) would
  be paid whether or not a family has users. At rest all three endpoints cost
  **$0**, and warming one family costs exactly one GPU.
- **Base inference component** owns the accelerator and a memory allocation.
- **Adapter inference component** = `Specification.BaseInferenceComponentName` +
  `Container.ArtifactUrl` (`s3://…/adapter.tar.gz`) and **no**
  `ComputeResourceRequirements` — it borrows the base's compute. On creation,
  SageMaker downloads the archive and registers it with the running container
  via `POST /adapters`; deletion is `DELETE /adapters/{name}`. Neither restarts
  the endpoint nor affects other tenants.
- **Consequence used by the warm design:** an adapter cannot serve while its
  base has zero copies. Warmth is therefore a property of the *family*, not of a
  tune — one user's warm-up serves every tenant of that base.

### 6.2 vLLM configuration

All flags are passed uppercase with an `SM_VLLM_` prefix:

| Variable | Value | Why |
|---|---|---|
| `SM_VLLM_MODEL` | `/opt/ml/model` (S3 artifact) | No Hub pull at warm time |
| `SM_VLLM_ENABLE_LORA` | `true` | Multi-LoRA |
| `SM_VLLM_MAX_LORA_RANK` | `16` | Matches the fixed training rank; larger reserves more memory |
| `SM_VLLM_MAX_LORAS` | `8` | Adapters mixable in one batch (swap cost stays sub-millisecond) |
| `SM_VLLM_MAX_CPU_LORAS` | `32` | Adapters cached off-GPU; eviction is LRU, reload from CPU is milliseconds |
| `VLLM_ALLOW_RUNTIME_LORA_UPDATING` | `true` | Exposes the adapter registration routes SageMaker uses |
| `SM_VLLM_MAX_MODEL_LEN` | `8192` | Prompt + context budget; keeps KV cache small |
| `SM_VLLM_GPU_MEMORY_UTILIZATION` | `0.85` | Headroom for the adapter pool |
| `SM_VLLM_ENABLE_AUTO_TOOL_CHOICE` | `true` | The model decides when to call a tool |
| `SM_VLLM_TOOL_CALL_PARSER` | `hermes` / `mistral` / `llama3_json` | Per-family function-call format; Llama also needs `SM_VLLM_CHAT_TEMPLATE` pointing at the shipped `.jinja` (§4.2) |

The engine keeps base weights resident and applies the adapter per request
(`y = xW + xAB`), which is why N tenants cost one GPU: adapter weights are
megabytes, the base is gigabytes.

### 6.3 Invocation contract

```
POST https://runtime.sagemaker.ap-south-1.amazonaws.com
     /endpoints/tuned-qwen25-3b
     /inference-components/tune-<tuneId>
     /openai/v1/chat/completions
Authorization: AWS4-HMAC-SHA256 …            # SigV4, runtime task role
```

- **Streaming**: OpenAI-style SSE from the same route; fallback is
  `InvokeEndpointWithResponseStream` with `InferenceComponentName` plus a JSONL
  translator in the runtime (proven in Phase 0, §12 R1).
- **Identity**: the runtime task role already holds `sagemaker:InvokeEndpoint`
  for the family endpoints; the tune item is the authorisation check, so a user
  cannot address another tenant's adapter even if they guess an id.
- **No Bedrock Guardrail** applies (this is not a Bedrock call). Content
  filtering on tuned runs is prompt-level only, and the UI says so rather than
  implying parity with platform models.
- **Usage**: `usage` from the response flows into `core.usage.charge_usage` at
  the tuned rate; counters land on the quota item.

### 6.4 Warm lifecycle — the cost control

Single source of truth per family, one DynamoDB item
(`PLATFORM#TUNING` / `FAMILY#<family>`):

```json
{"family":"qwen25-3b","warm":true,"copies":1,"warmUntil":"2026-12-12T14:32:00Z",
 "sessionStartedAt":"…","lastRequestAt":"…","warmOwnerUserId":"u_…",
 "warmMinutesMonth":37}
```

| Event | Behaviour |
|---|---|
| **Warm up** | `DesiredCopyCount = 1`; `warmUntil = now + 30 min`; stream "Starting — about 1–2 min" |
| **Any request** | `warmUntil = max(warmUntil, now + 10 min)` — a conversation never dies mid-thread |
| **Idle 10 min** | cooled on the next reconcile tick |
| **Extend** | +30 min, no re-warm |
| **Cool now** | `DesiredCopyCount = 0` immediately |
| **Hard cap** | one session ≤ 60 min unless pressed again — a forgotten tab costs ≤ $1.13 |
| **Reconcile** | `rate(1 minute)` Lambda compares `warmUntil` with now, sets copies to 0, flips `warm`, corrects drift via `DescribeInferenceComponent` |

Scale-*up* under load (1→2 copies) still uses Application Auto Scaling target
tracking on `SageMakerInferenceComponentConcurrentRequestsPerCopyHighResolution`;
scale-*in* is ours, because a 15-minute autoscale cooldown is unacceptable when
the user is watching a countdown.

**Cost visibility is a feature.** The picker and the run card show
`Warm · 24:31 · ≈$0.02/min · cools at 14:32`. A running GPU the user cannot see
is exactly how this feature loses money.

**Warm is not required for correctness.** A run that reaches a cold family
warms it and streams `tuning.warming{family, etaSeconds}`; past a 4-minute
budget it returns a `run.error` naming the model. It never silently downgrades
to a platform model — that would hide the failure and bill the wrong model.

### 6.5 Picker gating

Agent builder, workflow node override, workflow host and chat composer group
tuned models under **"Your tuned models"**:

- **Warm family** → listed normally, selectable.
- **Cold family** → collapsed row *"2 cold models · Warm ≈ 2 min"*. Pressing it
  warms, shows progress, and inserts the models inline. A model never appears
  selectable-but-broken.
- **Saved references are never invalidated.** An agent/workflow already storing
  `model: "tuned:<id>"` keeps it; `/verify` does not fail on cold, the builder
  labels it "asleep", and a run auto-warms. Cold is a state, not an error — which
  is what stops warmth from becoming a data integrity problem.

---

## 7. Integration with the existing runtime

| Concern | Current behaviour | Change |
|---|---|---|
| Model resolution | `config.model` ∈ `SUPPORTED_MODELS` or a Vault provider | Add `tuned:<tuneId>`; validated in `user-api` (ownership + `ready`) |
| Model construction | `agentflow/models.py` builds a Strands `BedrockModel`; Vault path builds `OpenAIModel` | `tuned:` builds `OpenAIModel` against the family endpoint + adapter IC with a SigV4 httpx auth |
| Tools | built from KB / MCP / custom servers, unchanged | Identical — the tuned model gets the same tool list, so RAG and MCP still work |
| Guardrails | Bedrock Guardrail config | Not applicable; documented explicitly |
| Auto-routing | `ClassifierStrategy` over platform models | **Never** selects a tuned model |
| Accounting | `usage.charge_usage`, `MODEL_PRICES` | `tuned:<base>` entries priced from measured GPU throughput |
| Events | `agentflow/events.py` frame contract | One new frame `tuning.warming`; everything else unchanged, so `runState` and `RunTimeline` need no new renderer |
| Workflows | host + member models | A member may be `tuned:`; the host stays a platform model |

---

## 8. Data model

**DynamoDB — one item per tune, metadata only** (no vectors, no artifacts):

```
USER#<userId> / TUNE#<tuneId>
  tuneId, name, status, stage
  tier(small|quality), baseFamily, baseModel, baseRevision, chatTemplate
  rank, epochs, lr, loraAlpha
  dataset {s3Key, format, bytes, tokens, examples, droppedPairs}
  job     {name, instanceType, spot, startedAt, endedAt, billableSeconds}
  adapter {s3Uri, bytes, sha256, inferenceComponent}
  served  {endpoint, family}
  metrics {trainLoss, evalLoss, baseScore, tunedScore, toolCallOk, samples[20]}
  creditsCharged, error, createdAt, updatedAt
```

- `TUNE#<tuneId>` / `EVENT#<ts>#<seq>` — append-only stage timeline the UI reads
  (same pattern as ingestion events).
- GSI3 `TUNESTATUS#<status>` → watchdog and admin list, one Query, no Scan.
- `PLATFORM#TUNING` / `FAMILY#<family>` — warm truth (§6.4).
- GSI2 `byUser` (`TUNE#<createdAt>#<tuneId>`) → the page's list, one Query.

**S3** (single prefix, added to the DPDP erasure set):

```
tuning/<userId>/<tuneId>/dataset/raw/<file>
tuning/<userId>/<tuneId>/dataset/{train,eval}.jsonl
tuning/<userId>/<tuneId>/dataset/plan.json          # chunk/pair stats, hashes
tuning/<userId>/<tuneId>/checkpoints/…
tuning/<userId>/<tuneId>/output/model.tar.gz        # SageMaker output
tuning/<userId>/<tuneId>/adapter/{adapter_model.safetensors,adapter_config.json,…}
tuning/<userId>/<tuneId>/adapter.tar.gz             # mounted by the adapter IC
tuning/<userId>/<tuneId>/artifacts/{metrics,eval,samples}.json
bases/<family>/<revision>/…                         # golden base weights (platform)
```

The dataset is user content: never used for another tenant's tune, never for a
shared model, deleted on erasure, included in export.

---

## 9. Evaluation & quality engineering

### 9.1 "Works really well" is three different claims

Be precise about this, because the product promise depends on it:

| Claim | Achievable on 10 MB? | Why | Proved by |
|---|---|---|---|
| *"Answers in our format, tone and voice"* | **Yes — high confidence** | LoRA is literally an adapter on the output distribution; this is the canonical win | `format_adherence` ≥ 0.95 |
| *"Uses our terminology and structure correctly"* | **Yes** | Vocabulary/style shift is the second canonical win | gold-term coverage |
| *"Still calls tools like it did before"* | **Yes — if engineered** | Regression risk is real and measurable | `tool_call_ok` ≥ 0.95 |
| *"Knows what is in the 10 MB file"* | **No — not reliably** | 3–5 k pairs cannot instil reliable factual recall; it will answer confidently and wrongly | requires retrieval |

So the page promises **"speaks and formats like you"**, and the knowledge half is
the knowledge base attached in the same flow. A feature that promises the
fourth column is a feature that fails review in production, no matter how good
the infrastructure is.

### 9.2 The quality stack, ranked by actual impact

| Layer | Share of outcome | What "doing it right" means |
|---|---|---|
| 1. Task definition & data shape | ~40 % | One sentence target + one gold input/output pair; every training example is in that exact shape |
| 2. Train/serve parity | ~20 % | The SFT prompt looks like the inference prompt (§9.4) |
| 3. Teacher quality / rejection sampling | ~15 % | The strongest platform model writes the answers, and only accepted answers are kept |
| 4. Hyperparameters | ~10 % | Loss masking, 2 epochs, lr 1e-4–2e-4, eval-based early stop |
| 5. Base model | ~10 % | 3–4 B is enough *if* layers 1–4 are right |
| 6. Serving config | ~5 % | Same template, same revision, pinned decoding, capped context |

The uncomfortable implication: **a perfect base model with generic Q/A data
produces a tune that "did nothing"**, which is exactly what most users conclude
after their first fine-tune. The pipeline therefore spends its effort on layers
1–3, not on model selection.

### 9.3 Data volume and shape

| Behaviour change | Minimum pairs | Typical from 10 MB |
|---|---|---|
| Strict output format / JSON schema | 200–500 | easily met |
| Tone / voice / brand language | 300–1 000 | met, needs topic diversity |
| Reliable instruction following for a task | 1 000–3 000 | met (2–5 k synthesised) |
| A new reasoning capability | 10 000+ | **out of scope** — use a platform model |

Below ~100 accepted pairs the job is **not started**: the UI says "not enough
usable examples — upload more or use a larger source", and no GPU is spent.
That single guard prevents most "fine-tuning doesn't work" tickets.

**Rejection sampling (the biggest cheap win).** For each chunk, generate K = 3
candidate answers with the platform's strongest model, score each with the
judge prompt, keep the best — or drop the chunk if none pass. Cost rises from
~$0.20 to ~$0.60 per 10 MB and data quality rises materially. This is
**distillation from an 80B-class teacher into a 4B student** for one narrow
behaviour, and it is the reason a small base can look impressive afterwards.

### 9.4 Train/serve parity — the rule that is most often broken

At inference this model does **not** receive a bare question. The runtime sends:

- the platform system prompt (persona, answer mode, grounding rules, citation rules),
- ~8 tool schemas (knowledge, MCP, code interpreter, storage…),
- a memory block with relevance-bounded entries,
- the conversation history,
- a plan folded into the user turn.

If the SFT data is bare `question → answer`, the adapter was trained on a
distribution it never sees at run time. Symptoms: the tune "doesn't fire", or it
fires and breaks tool calling. Therefore:

1. **~50 % of training examples are runtime-shaped**: rendered with the platform
   system-prompt skeleton (`prompts/agent/*`, trimmed to a representative
   agent's settings) and the real tool schemas, so the model sees tool
   definitions during training.
2. **One template function, used by both sides** — training and inference call
   the same renderer; `chatTemplate` is stored on the tune item.
3. **A parity test in CI**: render one training example and one synthesised
   runtime request, and diff the tokenised strings. A template drift fails the
   build rather than quietly degrading every tune.
4. **Cap context to the training length.** A 2 048-token tune served with an
   8 192-token prompt is a distribution shift. Tuned runs are budgeted to the
   training sequence length; the runtime already measures and reports context
   fill, so this is a cap, not a guess.

### 9.5 Acceptance criteria — what "ready and good" means

Evaluated on 20 held-out prompts (5 with synthesised references, 15
instructions), base vs tuned, `temperature 0`, identical `max_tokens`:

| Criterion | Threshold | Meaning |
|---|---|---|
| `format_adherence` | ≥ 0.95 | It follows the requested shape |
| `answer_correctness` delta | ≥ +10 pts vs base | It learned what it was given |
| `tool_call_ok` | ≥ 0.95 and ≥ base − 1 pt | Tool use survived |
| Repetition / truncation | none on 20/20 | Tokenizer and stop-token sanity |
| p95 latency | ≤ 1.5 × base | No accidental 2× verbosity |

A tune that misses a criterion is still `ready` (the user owns the decision) but
carries `ready_with_warning` plus a specific, actionable suggestion — "add more
diverse examples", "try the 8B tier", "tool use dropped: retrain with tool
examples". Silent success on a bad tune is the failure mode to avoid.

### 9.6 It didn't work — symptom, cause, fix

| Symptom | Most likely cause | Fix |
|---|---|---|
| No visible change vs base | Data too generic, or template/parity mismatch, or loss masked over the whole sequence | Run the parity test; sharpen the data; verify only completion tokens carry loss |
| Recites chunks of the source | Overfitting: small dataset, 3 epochs | 1–2 epochs, more topic diversity, keep dropout, early stop on eval loss |
| Tool calling stops | No tool examples in SFT | 10–15 % tool-call traces (20 % if it already regressed) |
| Confident wrong facts | Expected at this data scale | Attach the KB; add exact Q/A pairs only for critical facts |
| Repetition, never stops | lr too high, broken template, `pad_token_id == eos_token_id` | lr 1e-4, fix template, fix padding |
| Off-format, plausible prose | Inconsistent target formats in the data | One canonical format, ≥ 500 pairs |
| Ignores the system prompt | Trained without it | Runtime-shaped examples (§9.4) |
| Works in the test dialog, not in the agent | Different decoding, context length or tool set | Pin temperature/max_tokens; cap context; same tool list |
| Better on topics, worse overall | Catastrophic-ish drift from too many epochs | Revert to the checkpoint at the eval minimum |

### 9.7 Retry and improvement

- **One automatic retry**, only when the cause is cheap and mechanical: tool
  regression (retry with the tool mix forced to 20 %) or a failed packaging/job
  (infrastructure). Not for "the data is thin" — that burns GPU to learn nothing.
- **Reject before spending** when `accepted_pairs < 100` or the eval split has
  fewer than 10 examples.
- **"Improve" is a product action**, not a support ticket: it re-runs with a
  named change (more data / 8B tier / more tool examples) and shows the diff in
  the scorecard.
- **Production flywheel.** After launch, sample real tuned runs (the platform
  already stores traces and per-run thumbs feedback), keep the accepted ones,
  and offer them as additional training data on the next tune. That is how the
  third, fourth and tenth tune get genuinely good — and it is the one advantage
  a platform with its own traces has over an off-the-shelf fine-tuning API.

RAGAS is deliberately **not** used for these criteria: it targets
retrieval-augmented answer quality, while this is a behaviour delta over a fixed
prompt set. RAGAS stays where it belongs, in the evaluation lab.

---

## 10. Limits, quotas, credits

Limits are **data, not code**: one item holds the defaults every user receives,
and a per-user override lives next to their knowledge-base caps. The API
resolves them on every request, so an admin's change applies immediately.

| Limit | Default | Key | Enforced at |
|---|---|---|---|
| Trainings / month | 3 | `maxTrainingsPerMonth` | `POST /v1/fine-tuning/jobs` |
| Concurrent trainings / user | 1 | `maxConcurrentTrainings` | same |
| Concurrent trainings / platform | 5 | `maxPlatformConcurrentTrainings` | queue (`waiting`) |
| Active adapters | 5 | `maxActiveAdapters` | create + Register |
| Dataset upload | 10 MB | `maxUploadBytes` | presign + `complete` |
| **Training budget** | **1 M tokens / 400 steps** | `maxTrainTokens` / `maxTrainSteps` | Prepare (subsamples to fit) |
| Accepted pairs | 100 – 4 000 | `maxPairs` | Prepare |
| Epochs | 2 | `maxEpochs` | request validation |
| Warm minutes / month | 300 | `maxWarmMinutesPerMonth` | warm call |
| Warm session | cap 60 min, idle 10 | `maxWarmSessionMinutes` / `maxWarmIdleMinutes` | warm + reconcile |
| Tuned tokens / month | 2 M | `maxTunedTokensPerMonth` | runtime |
| Tuned requests / day | 5 000 | `maxTunedRequestsPerDay` | runtime |
| Adapters per endpoint | 32 warm, 8 in-batch | vLLM env | registration rejects 33rd |

### 10.1 Admin controls (platform default + per-user override)

One resolution chain, two levers:

```
code default  <  platform default (all users)  <  per-user override (one account)
```

| Route | Lever |
|---|---|
| `GET/POST /v1/admin/tuning/limits` | The defaults **every** user receives; `DELETE` resets to the built-in values |
| `GET/POST /v1/admin/users/{userId}/tuning` | One account's override; `null` clears a field back to the platform default |

- **Storage.** Platform defaults on `PLATFORM#TUNING / #LIMITS`; overrides on the
  user's `#QUOTA` item (`tuneLimitsUpdatedAt` / `tuneLimitsUpdatedBy` for audit).
- **Validation** is shared (`core.tuning.LIMIT_BOUNDS`), so the admin console and
  the user API cannot disagree about what a legal value is.
- **UI.** `/admin/tuning` — a defaults grid for the whole deployment plus a
  per-user panel showing effective values, which fields are overridden, current
  usage and that user's tunes. The admin sidebar links to it beside *AI Credits*.
- **Cache.** The platform defaults are cached for 15 s in-process and invalidated
  on write, so a change is visible on the next request without a redeploy.

Counters live on **month- and day-scoped items with a TTL**
(`USER#<id> / TUNEUSAGE#M#<YYYY-MM>` and `TUNEUSAGE#D#<YYYY-MM-DD>`), not on the
quota item: the window resets by ceasing to exist, so there is no rollover branch
to get wrong, and each counter is one atomic `ADD`.

Counters exposed to the UI: `trainingsThisMonth`, `warmMinutesThisMonth`,
`tunedTokensThisMonth`, `requestsToday` (each with a `…Remaining` computed
against the limits in force).

**Credits.** A 3B training run costs $0.35–0.70, so pricing is finally sane:
`TUNE_FIRST_RUN_FUNDED=true` gives one free tune per user (the demo moment);
later runs cost **80 credits** (~1.5× cost); the 8B tier costs **250**. Warm
minutes are included in the monthly allowance; past it the warm call is refused
with a clear message rather than billed silently, and the 60-minute cap bounds
any single session at ~$1.13.

**Tuned inference pricing.** `price ≈ (instance $/h ÷ measured output tok/h) ×
1.4`, floored, published in `MODEL_PRICES["tuned:<base>"]`. It is more expensive
per token than a platform model at low utilization and that is stated on the
page rather than hidden.

---

## 11. API

```
GET    /v1/fine-tuning/bases               # bases, tiers, limits, warm state, $/min
GET    /v1/fine-tuning/jobs                # the caller's tunes (GSI2)
POST   /v1/fine-tuning/datasets/presign    # 10 MB presigned PUT
POST   /v1/fine-tuning/estimate            # {tokens, examples, minutes, credits} before commit
POST   /v1/fine-tuning/jobs                # {base, tier, preset: quick|standard|thorough} + StartExecution
GET    /v1/fine-tuning/jobs/{id}           # item + event timeline
POST   /v1/fine-tuning/jobs/{id}/cancel    # StopTrainingJob + cancel
DELETE /v1/fine-tuning/jobs/{id}           # IC, S3 prefix, item
POST   /v1/fine-tuning/warm                # {family} → warmUntil (idempotent)
POST   /v1/fine-tuning/warm/extend
POST   /v1/fine-tuning/warm/cool
```

- `user-api` owns CRUD, limits, presign and credit checks (it already has
  `_require_budget` and the quota repositories).
- A new `backend/services/fine-tuning/` Lambda owns the worker actions
  (`prepare`, `package`, `register`, `evaluate`, `fail`, `reconcile`), bundling
  `core data ingestion prompts` (prompts must be listed in `PACKAGES`).
- Prompts are Markdown in `prompts/fine-tuning/{synth_pairs,judge_pairs}.md`,
  rendered with `prompts.render` — never f-strings.
- All routes are `_route_user` + JWT; no admin-only surface beyond the existing
  per-user overrides.

---

## 12. Infrastructure & operations

**Terraform** — one `module "fine_tuning"`:

- ECR repository + the training image; the serving image is a slim in-region
  vLLM build (~5 GB) to shorten instance start.
- Three `aws_sagemaker_endpoint` + `aws_sagemaker_endpoint_configuration` with
  `ManagedInstanceScaling.MinInstanceCount = 0`, plus one base inference
  component each.
- State machine `tune-<tuneId>`, worker Lambda, the 1-minute reconcile rule,
  the 10-minute watchdog rule.
- IAM: `sagemaker:CreateTrainingJob/DescribeTrainingJob/StopTrainingJob`,
  `CreateInferenceComponent/DescribeInferenceComponent/DeleteInferenceComponent`,
  `UpdateInferenceComponentRuntimeConfig`, `sagemaker:InvokeEndpoint*`,
  scoped `s3:tuning/*` + `s3:bases/*`.
- Routes registered in `api_gateway.tf` and mirrored in the Floci init hook.

**Observability** (CloudWatch EMF, namespace `get1agent/tuning`):

`TuneStarted · TuneSucceeded · TuneFailed · TuneDurationSeconds ·
BillableGpuSeconds · WarmUps · WarmMinutes · ColdRunWaits · WarmBudgetExceeded ·
TunedTokensIn/Out · AdapterCount{family}`

Alarms: family instance-hours/day above budget, `TuneFailed` rate > 20 %/hour,
warm time p95 > 3 min (which means the image pull strategy needs work), and
`ColdRunWaits` sustained — the signal that a family deserves a warm window.

Traces: the Step Functions execution and the training job are X-Ray traced;
tuned runs inherit the existing run trace, with the endpoint and inference
component recorded as span attributes so a slow answer is attributable.

**Local development.** SageMaker is not emulated in Floci.
`TUNING_MODE=fake` runs the identical state machine with a stub training step
(tiny adapter + `metrics.json`), and `TUNING_SERVE_MODE=fake` answers warm
calls with a canned completion — so API, UI, stages, limits, warm state,
accounting and the picker gating are all exercisable offline. Production uses
`TUNING_MODE=sagemaker`.

---

## 13. Security, privacy, licensing

- **Data residency.** Training and serving both happen in `ap-south-1`; no
  cross-region copy, no third-party fine-tuning vendor. Bedrock CMI is excluded
  partly for this reason (its regions do not include ours).
- **Tenant isolation.** The tune item is the authorisation check on every run;
  an adapter name is not a capability. Cross-namespace lookups return not-found.
- **Erasure.** `tuning/` is added to `_handle_user_account_delete`, along with
  S3 Vectors/session state; the adapter is user data and is included in
  `/v1/user/export`.
- **Third-party data.** Users will paste PII. The page warns that training data
  is processed to produce their adapter and that small datasets can memorise;
  the dataset is never used for another tenant or a shared model.
- **Licensing shown in the UI.** Llama 3.2 community (attribution, 700 M-MAU
  clause), Apache-2.0 (Qwen, Mistral), MIT (Phi). The base list carries the
  licence text.
- **Model abuse.** `tuningEnabled` kill switch on `PLATFORM#SETTINGS`; per-user
  limits enforced server-side; the free first run is rate-limited per identity
  and per payment-less account, so it cannot be farmed.

---

## 14. Failure modes and degradation

| Failure | Detection | User-visible behaviour | Recovery |
|---|---|---|---|
| Spot capacity unavailable | `InsufficientCapacity` | "Waiting for GPU capacity" | one on-demand retry, then fail + refund |
| Spot reclaimed mid-run | SageMaker checkpoint restore | status stays `training` | automatic resume from `/opt/ml/checkpoints` |
| Training OOM | job failure | "Dataset too large for this base — reduce epochs/examples" | caps enforced earlier; explicit message |
| Dataset too small / low yield | Prepare validation | "Not enough usable examples" | no GPU spend at all |
| Adapter fails to load in vLLM | Register health check | tune `failed`, excluded from pickers | delete IC, keep artifacts for debugging |
| Cold family, user asks anyway | warm state read | `tuning.warming` + ETA, then the answer | auto-warm; 4-min budget then `run.error` |
| Warm budget exhausted | runtime timer | explicit `run.error` naming the model | never a silent downgrade |
| Endpoint `OutOfService` | reconcile | pickers show cold | recreate endpoint/IC idempotently |
| Adapter count > vLLM limits | registration | "Adapter slots full" | LRU off-GPU cache; raise `MAX_CPU_LORAS` or add a copy |
| Model quality regression (tools) | `toolCallOk` | shown on the result card | user retrains; tool-use mix tuned |

---

## 15. Cost model

Every number below is a planning estimate except where marked measured.

| Component | Unit cost | Notes |
|---|---|---|
| `ml.g6.xlarge` (L4, 24 GB) | $1.127/h = **$0.0188/min** | warm cost for the 3–4B tier |
| `ml.g5.2xlarge` (A10G, 24 GB) | $1.515/h = $0.0253/min | 8B tier / training |
| `ml.g4dn.xlarge` (T4, 16 GB) | $0.736/h | fallback training for 3B; slower |
| Training, 3B, 10 MB | **$0.35–0.70** on demand, **$0.15–0.35** Spot | 20–40 min |
| Training, 3B, **Quick preset** | **$0.10–0.18** | ~8–12 min, on-demand |
| Training, 8B, 10 MB | $1.30–2.50 / $0.60–1.10 | 40–90 min |
| SFT synthesis (Bedrock) | $0.15–0.60 | 2–5k pairs |
| Warm session, 30 min | **$0.56** | the number the user sees |
| Idle | **$0** | all families at 0 copies |
| 24/7 naive (one family, 3B) | ~$822/mo | what warm-on-demand avoids |
| Bedrock CMI, 8B | $6.86/h active + $3.90/mo storage | rejected |

**Unit economics of the chosen shape.** One warm GPU serves every adapter on
that base, so cost per answer falls as tenants pile onto a family: at ~1 200
output tok/s aggregate and $0.0188/min, a fully-utilised 3B costs ≈
**$0.26 per 1M output tokens**; at 300 tok/s it is ≈ $1.04. The published price
(target ≈ $1.00/1M output, floor applied) therefore loses money on idle-heavy
usage and makes a margin on busy families — which is why the session cap and the
10-minute idle cool are load-bearing, not cosmetic.

**Assumptions to measure in Phase 0** (they move the price, not the
architecture): tokens/second at concurrency 1 and 4; TTFT warm; **warm time from
0 copies to first token**; actual billable minutes per 30-minute session; image
pull time on a fresh instance; and whether `ml.g6.xlarge` is available in
`ap-south-1` (fallbacks: `ml.g5.xlarge`, `ml.g4dn.xlarge`).

---

## 16. Roadmap

| Phase | Duration | Deliverable | Exit criterion |
|---|---|---|---|
| **0 — spike** | 3 days | Notebook: QLoRA a 3B on 10 MB; endpoint + base IC + 2 adapter ICs | Adapter answers the OpenAI route with **streaming and a valid tool call**; warm time measured; GPU quotas requested |
| **1 — training** | 1.5 weeks | Presign, Prepare (incl. rejection sampling + runtime-shaped data), state machine, worker Lambda, item + events, watchdog, delete, limits, credits | A tune goes upload → `ready` with no manual step; a killed job refunds; <100 accepted pairs is rejected before any GPU is spent |
| **2 — serving** | 1.5 weeks | Endpoints at 0, adapter registration, warm/extend/cool + reconcile, SigV4 client, `tuned:` resolution, picker gating, accounting | Cold run self-warms in budget; a second tenant's adapter rides the same GPU |
| **3 — trust** | 1 week | Acceptance criteria + scorecard (§9.5), parity test in CI, the symptom→cause surface (§9.6), "Improve" action, "index this file as knowledge too", admin limits + kill switch | A user can see whether their tune helped, and why it didn't |
| **4 — optimise** | as needed | Slim vLLM image + S3-baked weights, 8B tier, warm windows, quantization (AWQ/FP8), CMI chat-only tier | Warm time and $/1M down, measured |

---

## 17. Appendix — glossary

| Term | Precise meaning here |
|---|---|
| **LoRA** | Low-Rank Adaptation: frozen base `W`, trainable `A∈R^{r×d}`, `B∈R^{d×r}`, output `xW + (α/r)·xAB` |
| **QLoRA** | LoRA on a 4-bit **NF4**-quantised base with **double quantisation** and **paged optimisers** |
| **SFT** | Supervised fine-tuning on `(instruction, response)` pairs, loss masked to the response |
| **CPT** | Continued pre-training on raw text (the "style only" lane), not instruction tuning |
| **Adapter** | The `safetensors` delta (`adapter_model`), tens of MB, not merged into the base |
| **Merging** | `W' = W + (α/r)BA`; produces a full-weight copy. Required only for Bedrock CMI, not for our serving path |
| **Inference component (IC)** | A deployable unit inside a SageMaker endpoint holding a model, container and compute allocation |
| **Adapter IC** | An IC with `BaseInferenceComponentName` and an S3 `ArtifactUrl`, no compute of its own |
| **Multi-LoRA serving** | One resident base, many adapters applied per request (vLLM/S-LoRA/Punica-style), adapter swap in microseconds |
| **Scale to zero** | `DesiredCopyCount = 0` on a component; supported only on endpoints hosting inference components |
| **Warm / cold** | Whether the family's base IC has ≥ 1 copy; a property of the family, not the tune |
| **TTFT** | Time to first token; the metric a user perceives as "fast" |
| **KV cache** | Per-request key/value memory; sets concurrency and `max_model_len` |
| **Managed Spot Training** | SageMaker training on EC2 Spot with S3 checkpoint sync and automatic resume |
| **`.sync` integration** | Step Functions waits on the AWS API (here `createTrainingJob`) and resumes on completion |
| **SigV4** | AWS request signing; replaces a bearer API key on the SageMaker OpenAI route |
| **Teacher distillation** | Using a stronger model to synthesise the SFT dataset (Self-Instruct pattern) |
| **Golden base artifact** | The pinned base weights mirrored into S3 once, loaded by the container at warm time |

---

## 18. Appendix — likely review questions

**"Why LoRA and not full fine-tuning?"**
Full fine-tuning updates every parameter: 3–4× the GPU memory for the same
result on a behaviour task, a 6–16 GB artifact per user instead of tens of MB,
no shared serving (each user needs a full model copy), no cheap rollback, and
no way to compose several tunes on one GPU. LoRA gives 1–5 % trainable
parameters, a portable artifact, per-request composition, and a base that is
loaded once per family.

**"Why QLoRA specifically?"**
The 4-bit NF4 base with double quantisation cuts base memory ~4× and lets a 3B
train on a 24 GB GPU with an 8 GB headroom budget for activations at 2 048
tokens — i.e. it lets us use the cheapest GPU that fits instead of the next tier
up. Compute stays bf16 and only the adapter is trained in higher precision, so
the quality delta versus LoRA on a bf16 base is small at r=16 for this task.

**"Why SageMaker rather than your own GPU box?"**
Three things we would otherwise build: managed Spot with checkpoint resume,
per-tenant isolation of an ephemeral GPU for a training job, and adapter
inference components with scale-to-zero. The SageMaker premium is ~25 % on
`g5.2xlarge` and ~15–40 % in general, which is cheap against the on-call cost —
and it becomes the wrong trade only when a fleet runs >80 % of the month, at
which point self-hosted vLLM on EC2 is the next step, not the first.

**"Why not Bedrock custom models?"**
Import takes merged full weights, so N tunes = N model copies at $0.05718 per
CMU-minute billed in 5-minute windows (≈ $6.86/h for an 8B, six times a warm
L4), it cannot share a base across adapters, tool calling is GPT-OSS-only, and
its four regions exclude `ap-south-1`. It is the right tool for one dedicated
model with steady traffic and no tools; it is the wrong tool for multi-tenant
agent models.

**"How is it cheap?"**
Zero copies at rest; one GPU per *family* shared by every tenant on it; 3–4B
bases instead of 8B; Spot training with checkpointing; a hard 60-minute cap and
10-minute idle cool on warm sessions; and token/epoch caps that bound the worst
case before any GPU is allocated.

**"How is it fast?"**
Warm-on-intent (the warm starts while the user is typing), per-request
extension of the warm window, base weights from S3 with a slim in-region image
so warm-up is ~1–2 min, a 3B that decodes faster than an 8B, and SSE streaming
so first token arrives immediately rather than after the whole answer.

**"How do you know a tune is good?"**
Twenty held-out prompts, base versus tuned, identical decoding, three
deterministic metrics including `tool_call_ok`; shown to the user, never gated.
The failure mode we designed against explicitly is memorisation: a small
dataset can make the model recite its training text, which looks like success
in a demo and is worthless in production.

**"What breaks first at scale?"**
GPU quota and family saturation: one GPU per family means concurrent warmth
caps throughput at `max_loras` in-batch and a second copy beyond that. Then
adapter-slot pressure (solved by the LRU CPU cache or a second copy), then warm
contention between tenants (solved by warm windows). None of these change the
architecture; all of them are visible as EMF metrics before they are visible as
complaints.

**"What would you do differently?"**
Ship one family first and prove demand before standing up three endpoints;
measure warm time before promising "2 minutes"; and consider `EFS`-mounted base
weights plus a custom slim image from day one rather than after the first cold
start.

---

## 19. Implementation status

What is built in this repository today, and what a deploy still needs.

### Built

| Layer | Where | Notes |
|---|---|---|
| Base registry, presets, limits, estimate | `backend/packages/core/tuning.py` | Pure logic; bounds shared by the API, the console and the worker |
| Tune / usage / limits / warm repositories | `backend/packages/data/repositories/tuning.py` | One item per tune; month/day usage with TTL; platform + per-user limits |
| User API | `user-api/handler.py` → `_route_fine_tuning` | `GET /v1/fine-tuning`, `POST /estimate`, `POST /datasets/presign`, jobs CRUD, `POST /warm` (drives the worker's copy count), `POST /compare` (base vs adapter on one prompt) |
| Admin controls | `admin-console/handler.py` → `_route_admin_tuning` | `GET/POST/DELETE /v1/admin/tuning/limits`, `GET/POST /v1/admin/users/{id}/tuning` |
| Pipeline steps | `backend/services/fine-tuning/` | `prepare` (extract/dedupe/subsample/synthesise/judge), `train` (exact job spec), `package` (adapter.tar.gz), `register` (adapter IC), `evaluate` (base vs tuned), `fail`, `reconcile`, `set_copies`, `compare` (same question to base and adapter at temperature 0); `TUNING_MODE=fake` runs the whole chain without AWS |
| Runtime execution | `backend/agents/agentflow/tuning.py` + `run.py`, `backend/agents/workflow/{build,run,swarm}.py` | `tuned:<id>` resolution, warmth wait with `tuning.warming`, SigV4 OpenAI client, tuned-token recording; workflow members may be tuned (the host stays a platform model) with tuned tokens split out of platform credit charging |
| Validation | `user-api` agent/workflow save paths | `tuned:<id>` accepted only for the caller's own `ready` tunes (ownership + status checked server-side); workflow host/planner remain platform models |
| UI | `frontend/src/pages/FineTuningPage.tsx`, `FineTuningComparePage.tsx`, `admin/pages/AdminTuningPage.tsx`, `frontend/src/lib/demo/fineTuning.ts` | Page + base-vs-tuned compare (warm banner, side-by-side answers/latency/tokens) + admin defaults/override editor; pickers (agent builder, workflow member override, chat composer) offer warm tunes only; `tuning.warming` shown in the run timelines; read-only demo fixtures included; the New fine-tune dialog links a sample training document (`docs/fine-tuning-test-document.md`) |
| Routes | `api_gateway.tf`, `10-provision.py` | User + admin routes registered, with throttles on the expensive ones |
| Terraform | `infra/terraform/modules/fine_tuning/` | Worker Lambda (bundled PDF/DOCX/XLSX parsers), Step Functions `prepare → train → poll/package → register → evaluate` with `Catch → fail`, 1-minute reconcile + 10-minute watchdog EventBridge rules, per-family SageMaker EndpointConfig/Endpoint/base InferenceComponent stacks (`ManagedInstanceScaling.MinInstanceCount = 0`, `CopyCount = 0` at rest), scoped SageMaker/S3/ECR IAM roles, worker `iam:PassRole`, user-api `states:StartExecution`, agent-runtime `InvokeEndpoint` + `UpdateInferenceComponentRuntimeConfig` |
| Training + serving images | Hugging Face PyTorch DLC + DJL LMI/vLLM image | `train/` is uploaded automatically as a SageMaker submit-dir tarball (no ECR build required); images are Terraform variables with `ap-south-1` defaults |
| Tests | 27 worker unit tests · 19 integration · 16 runtime unit | `make test-unit`, `make test` |

### Still required for a real deploy

The Terraform module (`infra/terraform/modules/fine_tuning/`) now provisions the
worker Lambda, Step Functions pipeline, reconcile/watchdog rules, per-family
SageMaker endpoints + base inference components, and the worker/agent-runtime
IAM grants. The remaining operational prerequisites are:

1. **GPU service quotas** — the AWS account must have quota for the training and
   serving instance types (`ml.g6.xlarge` for training job usage, spot training
   job usage and endpoint usage; `ml.g5.2xlarge` for quality-tier training)
   before the endpoints can scale from zero or a training job can run. Without
   them the stack still deploys (endpoints rest at zero copies) but warming /
   training fails with a quota error.
2. **Gated base models** — Llama needs a Hugging Face token; set the Terraform
   `huggingface_token` variable (passed as `HF_TOKEN` to training and serving).
   Qwen, Phi and Ministral are ungated and work with no token.
3. **Real-AWS smoke test** — after the first apply, run one Quick tune on Qwen
   to confirm endpoint warm-up, adapter registration, evaluation and tuned chat.
4. **Optional follow-ups** — base weights mirrored into S3 (avoiding Hub pull at
   warm time), slim in-region vLLM image, quality-tier endpoints, alarms/EMF
   dashboard.

**Done since the first draft:** workflow member model overrides now offer warm
tuned adapters (and the workflow runtime resolves, warms and runs them via their
adapter inference components), the user API validates `tuned:<id>` on agent and
workflow saves, `tuning.warming`/`tuning.warm` are rendered in both run
timelines, the Floci build includes the fine-tuning Lambda, the read-only demo
has fine-tuning fixtures, and the Terraform module + GitHub Actions packaging
are wired.
