"""Fine-tuning: base model registry, presets, limits and the time/cost estimate.

Everything here is pure logic and pure data — no AWS, no boto3 — so it is
importable by the API, the admin console, the worker and the tests, and it is
the single source of truth for:

* the three (optionally six) base models a user can train,
* the training presets and the **fixed training budget** (tokens / steps),
* the *default* limits, which an admin can raise for everyone or for one user,
* the estimate shown before a user commits to a run.

Limits resolution order (highest wins):

    code defaults  <  platform defaults (admin, all users)  <  per-user override
"""

from __future__ import annotations

from typing import Any

from core import usage as usage_mod

CREDITS_PER_USD = float(getattr(usage_mod, "AI_CREDITS_PER_USD", 100.0))

# One optimiser step consumes seq_len x batch x grad_accum.
SEQ_LEN = 2048
BATCH_SIZE = 2
GRAD_ACCUM = 8
TOKENS_PER_STEP = SEQ_LEN * BATCH_SIZE * GRAD_ACCUM  # 32_768

# Wall-clock that is *not* training: instance start, image pull, base weights,
# adapter save/upload, packaging, registration, evaluation. This is the floor
# the UI must not promise below.
OVERHEAD_MINUTES = 9.0

# ---------------------------------------------------------------------------
# Base models
# ---------------------------------------------------------------------------
# `verified` means we have actually run a QLoRA + serve check for it. Anything
# not verified is offered behind the "quality tier" or not at all, because a
# base that cannot hold a tool call is worse than no feature. Adding a base is
# a one-line change here plus one Terraform endpoint.

BASES: tuple[dict[str, Any], ...] = (
    {
        "id": "qwen3-4b",
        "family": "qwen",
        "label": "Qwen3 4B Instruct",
        "modelId": "Qwen/Qwen3-4B-Instruct-2507",
        "params": 4.0,
        "tier": "small",
        "licence": "Apache-2.0",
        "toolParser": "hermes",
        "thinkingDefault": False,
        "contextLimit": 262144,
        "instanceType": "ml.g6.xlarge",
        "secondsPerStep": 11.0,
        "hourlyUsd": 1.127,
        "verified": True,
    },
    {
        "id": "llama-32-3b",
        "family": "llama",
        "label": "Llama 3.2 3B Instruct",
        "modelId": "meta-llama/Llama-3.2-3B-Instruct",
        "params": 3.2,
        "tier": "small",
        "licence": "Llama 3.2 Community",
        "toolParser": "llama3_json",
        "thinkingDefault": False,
        "contextLimit": 131072,
        "instanceType": "ml.g6.xlarge",
        "secondsPerStep": 10.0,
        "hourlyUsd": 1.127,
        "verified": True,
    },
    {
        "id": "phi-4-mini",
        "family": "phi",
        "label": "Phi-4 mini Instruct",
        "modelId": "microsoft/Phi-4-mini-instruct",
        "params": 3.8,
        "tier": "small",
        "licence": "MIT",
        "toolParser": "hermes",
        # Phi-4 loads as Phi3ForCausalLM with fused QKV: the target-module list
        # differs, and pad_token_id == eos_token_id. Both are handled in train.py.
        "thinkingDefault": False,
        "contextLimit": 131072,
        "instanceType": "ml.g6.xlarge",
        "secondsPerStep": 12.0,
        "hourlyUsd": 1.127,
        "verified": False,
    },
    {
        "id": "qwen3-8b",
        "family": "qwen",
        "label": "Qwen3 8B",
        "modelId": "Qwen/Qwen3-8B",
        "params": 8.2,
        "tier": "quality",
        "licence": "Apache-2.0",
        "toolParser": "hermes",
        "thinkingDefault": True,
        "contextLimit": 131072,
        "instanceType": "ml.g5.2xlarge",
        "secondsPerStep": 16.0,
        "hourlyUsd": 1.515,
        "verified": False,
    },
    {
        "id": "ministral-3-8b",
        "family": "mistral",
        "label": "Ministral 3 8B Instruct",
        "modelId": "mistralai/Ministral-3-8B-Instruct-2512",
        "params": 8.0,
        "tier": "quality",
        "licence": "Apache-2.0",
        "toolParser": "mistral",
        "thinkingDefault": False,
        "contextLimit": 262144,
        "instanceType": "ml.g5.2xlarge",
        "secondsPerStep": 16.0,
        "hourlyUsd": 1.515,
        "verified": False,
    },
    {
        "id": "llama-31-8b",
        "family": "llama",
        "label": "Llama 3.1 8B Instruct",
        "modelId": "meta-llama/Llama-3.1-8B-Instruct",
        "params": 8.0,
        "tier": "quality",
        "licence": "Llama 3.1 Community",
        "toolParser": "llama3_json",
        "thinkingDefault": False,
        "contextLimit": 131072,
        "instanceType": "ml.g5.2xlarge",
        "secondsPerStep": 16.0,
        "hourlyUsd": 1.515,
        "verified": True,
    },
)

BASES_BY_ID: dict[str, dict[str, Any]] = {base["id"]: base for base in BASES}

TIERS = ("small", "quality")


def base(base_id: str) -> dict[str, Any] | None:
    return BASES_BY_ID.get(str(base_id or "").strip().lower())


def bases_for_tier(tier: str | None) -> list[dict[str, Any]]:
    if not tier:
        return list(BASES)
    return [b for b in BASES if b["tier"] == tier]


# ---------------------------------------------------------------------------
# Training presets — the fixed budget
# ---------------------------------------------------------------------------
# Time is driven by tokens/step, so the budget is tokens + steps, and the
# upload is subsampled to fit. A bigger upload buys coverage, not duration.

PRESETS: dict[str, dict[str, Any]] = {
    "quick": {"tokens": 250_000, "steps": 150, "label": "Quick", "spot": False},
    "standard": {"tokens": 1_000_000, "steps": 400, "label": "Standard", "spot": True},
    "thorough": {"tokens": 2_500_000, "steps": 800, "label": "Thorough", "spot": True},
}
DEFAULT_PRESET = "standard"


# ---------------------------------------------------------------------------
# Limits
# ---------------------------------------------------------------------------
# Deliberately generous: three runs a month, five live adapters, five hours of
# warm GPU. An admin can raise any of these platform-wide or per user.

DEFAULT_LIMITS: dict[str, int] = {
    "maxTrainingsPerMonth": 3,
    "maxConcurrentTrainings": 1,
    "maxActiveAdapters": 5,
    "maxUploadBytes": 10 * 1024 * 1024,
    "maxTrainTokens": 2_500_000,
    "maxTrainSteps": 800,
    "maxPairs": 4_000,
    "maxEpochs": 2,
    "maxWarmMinutesPerMonth": 300,
    "maxWarmSessionMinutes": 60,
    "maxWarmIdleMinutes": 10,
    "maxTunedTokensPerMonth": 2_000_000,
    "maxTunedRequestsPerDay": 5_000,
}

# Bounds used by both the admin console and the user API. `None` means "no
# upper bound" — an admin may grant a genuinely large allowance.
LIMIT_BOUNDS: dict[str, tuple[int, int | None]] = {
    "maxTrainingsPerMonth": (1, 1_000),
    "maxConcurrentTrainings": (1, 10),
    "maxActiveAdapters": (1, 100),
    "maxUploadBytes": (1024 * 1024, 100 * 1024 * 1024),
    "maxTrainTokens": (10_000, 50_000_000),
    "maxTrainSteps": (10, 10_000),
    "maxPairs": (100, 200_000),
    "maxEpochs": (1, 10),
    "maxWarmMinutesPerMonth": (0, 100_000),
    "maxWarmSessionMinutes": (5, 1_440),
    "maxWarmIdleMinutes": (1, 240),
    "maxTunedTokensPerMonth": (0, 1_000_000_000),
    "maxTunedRequestsPerDay": (0, 10_000_000),
}

PLATFORM_CONCURRENCY_KEY = "maxPlatformConcurrentTrainings"
DEFAULT_PLATFORM_CONCURRENCY = 5


def merge_limits(
    platform: dict[str, Any] | None = None,
    override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve the limits in force: code default < platform < per-user override.

    Returns flat values plus ``overrides`` (which keys came from the per-user
    item) so the admin console can show "default" vs "custom" without guessing.
    """
    platform = platform or {}
    override = override or {}
    out: dict[str, Any] = {}
    overridden: list[str] = []
    for key, default in DEFAULT_LIMITS.items():
        value = _as_int(platform.get(key), default)
        if key in override and override[key] is not None:
            value = _as_int(override[key], value)
            overridden.append(key)
        out[key] = value
    out["overrides"] = overridden
    out["platformConcurrentTrainings"] = _as_int(
        platform.get(PLATFORM_CONCURRENCY_KEY), DEFAULT_PLATFORM_CONCURRENCY
    )
    return out


def validate_limit(key: str, value: Any) -> int:
    """Coerce and bounds-check one limit. Raises ``ValueError`` with a message."""
    if key not in LIMIT_BOUNDS:
        raise ValueError(f"Unknown limit: {key}")
    low, high = LIMIT_BOUNDS[key]
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{key} must be a number") from None
    if number < low:
        raise ValueError(f"{key} must be at least {low}")
    if high is not None and number > high:
        raise ValueError(f"{key} must be at most {high}")
    return number


# ---------------------------------------------------------------------------
# Estimate
# ---------------------------------------------------------------------------


def estimate_train(
    *,
    tokens: int,
    preset: str = DEFAULT_PRESET,
    base_id: str = "qwen3-4b",
    epochs: int | None = None,
) -> dict[str, Any]:
    """The time/cost estimate shown *before* the user commits.

    Prepare subsamples the upload to the preset's token budget, so the estimate
    applies that cap first: a 40 MB upload and a 3 MB upload estimate the same
    Quick run. ``steps = min(preset cap, ceil(accepted * epochs / TOKENS_PER_STEP))``.
    """
    spec = PRESETS.get(str(preset or DEFAULT_PRESET).lower(), PRESETS[DEFAULT_PRESET])
    model = base(base_id) or BASES[0]
    epochs = max(1, int(epochs or 1))
    raw_tokens = max(0, int(tokens or 0))
    accepted = min(raw_tokens, int(spec["tokens"]))

    needed = -(-(accepted * epochs) // TOKENS_PER_STEP)  # ceil division
    steps = max(1, min(int(spec["steps"]), needed))
    train_minutes = steps * float(model["secondsPerStep"]) / 60.0
    minutes = round(train_minutes + OVERHEAD_MINUTES, 1)
    cost_usd = round(minutes / 60.0 * float(model["hourlyUsd"]), 4)
    if spec.get("spot"):
        # Managed Spot bills a discounted productive interval; plan at ~55 %.
        cost_usd = round(cost_usd * 0.55, 4)
    credits = max(1, int(round(cost_usd * CREDITS_PER_USD * 1.5)))
    return {
        "preset": preset,
        "tokens": accepted,
        "rawTokens": raw_tokens,
        "droppedTokens": max(0, raw_tokens - accepted),
        "epochs": epochs,
        "steps": steps,
        "minutes": minutes,
        "costUsd": cost_usd,
        "credits": credits,
        "instanceType": model["instanceType"],
        "spot": bool(spec.get("spot")),
    }


def clamp_preset(preset: str | None, limits: dict[str, Any]) -> str:
    """Downgrade a preset that exceeds the user's token/step allowance."""
    name = str(preset or DEFAULT_PRESET).lower()
    order = sorted(PRESETS, key=lambda key: PRESETS[key]["tokens"])
    max_tokens = _as_int(limits.get("maxTrainTokens"), DEFAULT_LIMITS["maxTrainTokens"])
    max_steps = _as_int(limits.get("maxTrainSteps"), DEFAULT_LIMITS["maxTrainSteps"])

    def fits(candidate: str) -> bool:
        spec = PRESETS[candidate]
        return spec["tokens"] <= max_tokens and spec["steps"] <= max_steps

    if name in PRESETS and fits(name):
        return name
    allowed = [candidate for candidate in order if fits(candidate)]
    # The allowance is below every preset: fall back to the smallest and let the
    # caller refuse if even that does not fit.
    return allowed[-1] if allowed else order[0]


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
