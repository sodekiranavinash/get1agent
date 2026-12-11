"""Configuration and limits for the evaluation lab.

Three test surfaces share one config:

* **RAGAS runs** (`rag` / `retrieval`) score a knowledge base with the real
  `ragas` framework — generator metrics (faithfulness, answer relevance),
  retriever metrics (context recall, precision, F1) and, when a case carries
  expected tool calls, RAGAS' tool metrics.
* **Agent tests** (`task=agent`, `mode=code`) score a saved agent's run with
  **code only** — no LLM judge — against expected tool calls (name, arguments
  and expected result) and an optional expected answer.
* **A/B tests** (`mode=ab`) run the same retrieval once and generate an answer
  with two models, storing every metric namespaced `a.*` / `b.*`.
"""

from __future__ import annotations

import os

# --- limits ------------------------------------------------------------------

MAX_EVAL_DATASETS_PER_USER = 50
MAX_EVAL_CASES_PER_DATASET = 200
MAX_EVAL_CASES_PER_RUN = 50
MAX_EVAL_NAME_CHARS = 120
MAX_EVAL_DESCRIPTION_CHARS = 1000
MAX_EVAL_QUERY_CHARS = 4000
MAX_EVAL_EXPECTED_OUTPUT_CHARS = 8000
MAX_EVAL_EXPECTED_SOURCES = 20
MAX_EVAL_KB_NAMES = 20
MAX_EVAL_EXPECTED_TOOL_CALLS = 50

# Context budget handed to RAGAS (the full retrieval payload is still kept in
# the S3 artifact).
MAX_CONTEXT_PASSAGE_CHARS = 4000
MAX_CONTEXT_CHARS = 16000

# --- run modes ---------------------------------------------------------------

MODE_RAG = "rag"
MODE_RETRIEVAL = "retrieval"
# Agent test: run a saved agent and score it with code, never an LLM judge.
MODE_CODE = "code"
# A/B: one retrieval, two generator models.
MODE_AB = "ab"
MODES = (MODE_RAG, MODE_RETRIEVAL, MODE_CODE, MODE_AB)
DEFAULT_MODE = MODE_RAG

# --- tasks -------------------------------------------------------------------
# The runner's task: answer from the knowledge base (`rag`) or run a saved
# agent end-to-end (`agent`).

TASK_RAG = "rag"
TASK_AGENT = "agent"
TASKS = (TASK_RAG, TASK_AGENT)
DEFAULT_TASK = TASK_RAG

# --- models ------------------------------------------------------------------

DEFAULT_ANSWER_MODEL = "global.amazon.nova-2-lite-v1:0"
# The model RAGAS uses for its LLM metrics (faithfulness, context recall, ...).
# The `global.` inference profile is required: the bare foundation-model id is
# not invocable on-demand in this account.
DEFAULT_RAGAS_MODEL = "global.amazon.nova-2-lite-v1:0"
# RAGAS embeddings (Titan Text Embeddings V2 — the platform embedder).
DEFAULT_RAGAS_EMBEDDING_MODEL = "amazon.titan-embed-text-v2:0"

# Generator models offered for RAG runs and A/B tests.
EVAL_MODELS = (
    "zai.glm-4.7-flash",
    "nvidia.nemotron-nano-3-30b",
    "deepseek.v3.2",
    "qwen.qwen3-next-80b-a3b",
    "global.amazon.nova-2-lite-v1:0",
)
MAX_AB_MODELS = 2

# --- metric names ------------------------------------------------------------
# Produced by the real `ragas` framework.

RAGAS_RETRIEVER_METRICS = ("context_recall", "context_precision", "context_f1")
RAGAS_GENERATOR_METRICS = ("faithfulness", "answer_relevance")
RAGAS_CORRECTNESS_METRIC = "answer_correctness"
RAGAS_TOOL_METRICS = ("tool_call_accuracy", "tool_call_f1")
# Computed in code for agent tests (order-insensitive, argument-aware).
CODE_TOOL_METRICS = ("tool_recall", "tool_precision", "tool_f1", "tool_calls")

# Display / aggregation order.
ALL_METRICS = (
    "faithfulness",
    "answer_relevance",
    RAGAS_CORRECTNESS_METRIC,
    *RAGAS_RETRIEVER_METRICS,
    *RAGAS_TOOL_METRICS,
    *CODE_TOOL_METRICS,
)


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    try:
        return max(int(_env(name, str(default))), minimum)
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float, minimum: float = 0.0) -> float:
    try:
        return max(float(_env(name, str(default))), minimum)
    except (TypeError, ValueError):
        return default


#: Foundation-model ids that are not invocable on-demand in this account; the
#: global inference profile is. Kept here too so a stale deployment env cannot
#: silently break a scoring run.
_MODEL_ALIASES = {
    "amazon.nova-2-lite-v1:0": "global.amazon.nova-2-lite-v1:0",
}


def _model_id(value: str) -> str:
    name = (value or "").strip()
    return _MODEL_ALIASES.get(name, name)


def answer_model() -> str:
    return _model_id(_env("EVAL_ANSWER_MODEL", DEFAULT_ANSWER_MODEL))


def ragas_model() -> str:
    """The LLM behind every RAGAS metric."""
    return _model_id(
        _env("EVAL_RAGAS_MODEL") or _env("EVAL_JUDGE_MODEL", DEFAULT_RAGAS_MODEL)
    )


def ragas_embedding_model() -> str:
    return _env("EVAL_RAGAS_EMBEDDING_MODEL", DEFAULT_RAGAS_EMBEDDING_MODEL)


def ragas_timeout() -> int:
    """Per-call timeout (RAGAS retries a failed structured-output call)."""
    return _env_int("EVAL_RAGAS_TIMEOUT_SECONDS", 120, 10)


def ragas_max_workers() -> int:
    """Concurrency inside a RAGAS metric; kept low to respect Bedrock quotas."""
    return _env_int("EVAL_RAGAS_MAX_WORKERS", 4, 1)


def ragas_max_tokens() -> int:
    """Output budget for one RAGAS metric call (claim/statement lists are long)."""
    return _env_int("EVAL_RAGAS_MAX_TOKENS", 4096, 512)


def llm_timeout() -> int:
    return _env_int("EVAL_LLM_TIMEOUT_SECONDS", 60, 5)


def answer_max_tokens() -> int:
    return _env_int("EVAL_ANSWER_MAX_TOKENS", 2000, 256)


def run_budget_seconds() -> int:
    # The background worker runs under user-api's 300s Lambda timeout; stop and
    # persist before the platform kills the invocation.
    return _env_int("EVAL_RUN_BUDGET_SECONDS", 260, 30)


def max_cases_per_run() -> int:
    return _env_int("EVAL_MAX_CASES_PER_RUN", MAX_EVAL_CASES_PER_RUN, 1)


def knowledge_function() -> str:
    """The knowledge-mcp Lambda name (direct-invoke transport)."""
    return _env("KNOWLEDGE_MCP_FUNCTION")


# --- AI Assistant evaluation --------------------------------------------------
# The AI Assistant is a separate service (its own zip, its own engine), so its
# evaluation calls it rather than reimplementing a turn. Production is a direct
# Lambda invoke; local dev is the ASGI bridge, so a URL takes precedence when set.


def ai_assistant_function() -> str:
    return _env("AI_ASSISTANT_FUNCTION")


def ai_assistant_url() -> str:
    """The local bridge (`http://ai-assistant:8091`); empty in production."""
    return _env("AI_ASSISTANT_URL").rstrip("/")


def ai_assistant_owner() -> str:
    """The reserved scope an AI Assistant eval run belongs to (never a real user)."""
    return _env("AI_ASSISTANT_SCOPE") or "platform"


def ai_assistant_timeout() -> int:
    """One assistant turn's ceiling; its Lambda's own timeout is 30s."""
    return _env_int("EVAL_AI_ASSISTANT_TIMEOUT_SECONDS", 30, 5)


def ai_assistant_max_cases() -> int:
    return _env_int("EVAL_AI_ASSISTANT_MAX_CASES", 84, 1)


def ai_assistant_cases_path() -> str:
    """The committed eval set, bundled at the zip root by the Makefile."""
    explicit = _env("EVAL_AI_ASSISTANT_CASES")
    if explicit:
        return explicit
    root = os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    )
    bundled = os.path.join(root, "ai_assistant_eval.jsonl")
    if os.path.exists(bundled):
        return bundled
    # A checkout (unit tests): the corpus lives with the service that owns it.
    return os.path.join(
        root, "..", "..", "..", "ai-assistant", "tools", "eval", "ai-assistant-eval.jsonl"
    )


def ab_models() -> tuple[str, ...]:
    """The curated models an A/B test may compare."""
    raw = _env("EVAL_AB_MODELS")
    if raw:
        names = tuple(part.strip() for part in raw.split(",") if part.strip())
        if names:
            return names
    return EVAL_MODELS


def ab_answer_temperature() -> float:
    return _env_float("EVAL_AB_TEMPERATURE", 0.0)


# Bedrock models offered in the prompt playground.
PLAYGROUND_MODELS = EVAL_MODELS


# --- service auth (agent runs) ----------------------------------------------


def agent_run_function() -> str:
    """The agent-run control-plane Lambda name (returns a MicroVM session)."""
    return _env("AGENT_RUN_FUNCTION")


def service_client_id() -> str:
    return _env("AGENT_SERVICE_CLIENT_ID")


def service_client_secret() -> str:
    return _env("AGENT_SERVICE_CLIENT_SECRET")


def auth_token_url() -> str:
    url = _env("AUTH_TOKEN_URL")
    if url:
        return url
    issuer = _env("AUTH_ISSUER").rstrip("/")
    return f"{issuer}/oauth/token" if issuer else ""


def service_audience() -> str:
    return _env("AUTH_AUDIENCE")


def agent_timeout() -> int:
    return _env_int("EVAL_AGENT_TIMEOUT_SECONDS", 300, 30)


def enabled() -> bool:
    """The model gateway is Amazon Bedrock (IAM-authenticated), always available."""
    return True
