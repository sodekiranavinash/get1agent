"""The real RAGAS framework, wired to Amazon Bedrock.

The evaluation lab uses **`ragas` itself** — the metrics are RAGAS' own
implementations, not a reimplementation. Two things make that work inside a
zip Lambda:

* **Lazy import.** RAGAS pulls in a few hundred megabytes of optional
  dependencies and a dozen heavy imports, so nothing is imported at module
  scope: a cold start of `user-api` for any other route never pays for it. The
  import is also where the one trimming casualty is patched — `ragas.utils`
  imports `datasets.Dataset` for its (unused here) HF dataset helpers, and we
  drop the whole `datasets`/`pandas`/`pyarrow` stack from the bundle, so a
  minimal `Dataset` class stands in.
* **Throttled Bedrock models.** RAGAS calls its LLM and embeddings through
  LangChain, so the models are `langchain_aws` wrappers that pass every call
  through :func:`core.ratelimit_bedrock.throttle` — the same per-model token
  bucket every other Bedrock call in the platform uses. Without it, one RAGAS
  metric (which fans out into several structured-output calls) would happily
  exceed the account quota and get throttled by Bedrock with a retry storm
  instead of waiting a second.

Each scoring helper returns an :class:`Outcome`: the metrics that produced a
number, plus the metrics that failed (and why). One metric failing never sinks a
case — the run keeps the scores it could compute and the UI shows the gap.
"""

from __future__ import annotations

import asyncio
import sys
import types
from dataclasses import dataclass, field
from typing import Any

from core import bedrock_chat
from core.ratelimit_bedrock import throttle

from . import config

# RAGAS' metrics are LLM calls; the flag must be set before the package is
# imported so no telemetry thread is ever started.
_TELEMETRY_ENV = "RAGAS_DO_NOT_TRACK"

# Our metric name -> the RAGAS metric class that produces it. `answer_relevance`
# is ours; RAGAS calls the same metric `answer_relevancy`.
_SINGLE_TURN_METRICS = {
    "faithfulness": "Faithfulness",
    "answer_relevance": "ResponseRelevancy",
    "context_recall": "LLMContextRecall",
    "context_precision": "LLMContextPrecisionWithReference",
    # Same idea as `context_precision`, but without a reference answer — used by
    # the AI Assistant eval, whose cases declare facts and a page, not a
    # sentence-for-sentence ground truth. Renamed to `context_precision` in the
    # outcome so the report reads the same on both surfaces.
    "context_precision_no_ref": "LLMContextPrecisionWithoutReference",
    "answer_correctness": "AnswerCorrectness",
}

# Metrics that need the embedder in addition to the LLM.
_NEEDS_EMBEDDINGS = {"answer_relevance", "answer_correctness"}

_deps: dict[str, Any] | None = None
_models: dict[str, Any] = {}
_metrics: dict[str, Any] = {}


@dataclass
class Outcome:
    """The numbers a scoring pass produced, and the ones it could not."""

    scores: dict[str, float] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)

    def merge(self, other: "Outcome") -> "Outcome":
        self.scores.update(other.scores)
        self.errors.update(other.errors)
        return self

    def error_text(self) -> str:
        return "; ".join(f"{name}: {reason}" for name, reason in self.errors.items())


def _install_datasets_shim() -> None:
    """Stand in for HuggingFace `datasets`, which is not bundled.

    RAGAS imports ``from datasets import Dataset`` in ``ragas/utils.py`` purely
    for ``to_dataset()`` helpers; every path we use (single-sample scoring)
    never touches it. Installing a module first keeps the import chain working
    without dragging pandas + pyarrow into the Lambda.
    """
    if "datasets" in sys.modules:
        return
    shim = types.ModuleType("datasets")

    class Dataset(dict):  # noqa: D401 - a placeholder for the real class
        """Minimal stand-in for `datasets.Dataset` (never instantiated here)."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            data = args[0] if args else kwargs.pop("data", {})
            super().__init__(data or {})

    shim.Dataset = Dataset
    sys.modules["datasets"] = shim


def _install_pil_shim() -> None:
    """Stand in for Pillow, which RAGAS imports at package load.

    ``ragas.metrics.__init__`` imports the multi-modal faithful­ness metric, whose
    helper does ``from PIL import Image`` at module scope even though the image
    code only runs when a *multi-modal* metric is scored. Pillow is ~7 MB of
    native code and would push the zip past its 50 MB ceiling, so a placeholder
    satisfies the import. Nothing in this lab scores images; if something ever
    does, opening one fails loudly instead of pretending to work.
    """
    if "PIL" in sys.modules:
        return
    try:  # a deployment that bundles Pillow keeps the real one
        import PIL  # noqa: F401

        return
    except Exception:  # noqa: BLE001 - absent is the normal case here
        pass

    pil = types.ModuleType("PIL")

    class Image:  # noqa: D401 - a placeholder for `PIL.Image.Image`
        """Never constructed: image scoring is not part of this deployment."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError("Pillow is not bundled in this deployment")

    image_module = types.ModuleType("PIL.Image")
    image_module.Image = Image
    pil.Image = image_module
    sys.modules["PIL"] = pil
    sys.modules["PIL.Image"] = image_module


def _import() -> dict[str, Any]:
    """Import RAGAS once, per container."""
    global _deps
    if _deps is not None:
        return _deps

    import os

    os.environ.setdefault(_TELEMETRY_ENV, "true")
    _install_datasets_shim()
    _install_pil_shim()

    from ragas.dataset_schema import MultiTurnSample, SingleTurnSample
    from ragas.embeddings import LangchainEmbeddingsWrapper
    from ragas.llms import LangchainLLMWrapper
    from ragas.messages import AIMessage, HumanMessage, ToolCall
    from ragas.metrics import (
        AnswerCorrectness,
        Faithfulness,
        LLMContextPrecisionWithReference,
        LLMContextPrecisionWithoutReference,
        LLMContextRecall,
        ResponseRelevancy,
        ToolCallAccuracy,
        ToolCallF1,
    )
    from ragas.run_config import RunConfig

    _deps = {
        "SingleTurnSample": SingleTurnSample,
        "MultiTurnSample": MultiTurnSample,
        "HumanMessage": HumanMessage,
        "AIMessage": AIMessage,
        "ToolCall": ToolCall,
        "LangchainLLMWrapper": LangchainLLMWrapper,
        "LangchainEmbeddingsWrapper": LangchainEmbeddingsWrapper,
        "RunConfig": RunConfig,
        "metrics": {
            "Faithfulness": Faithfulness,
            "ResponseRelevancy": ResponseRelevancy,
            "LLMContextRecall": LLMContextRecall,
            "LLMContextPrecisionWithReference": (
                LLMContextPrecisionWithReference
            ),
            "LLMContextPrecisionWithoutReference": (
                LLMContextPrecisionWithoutReference
            ),
            "AnswerCorrectness": AnswerCorrectness,
            "ToolCallAccuracy": ToolCallAccuracy,
            "ToolCallF1": ToolCallF1,
        },
    }
    return _deps


def available() -> bool:
    """Whether RAGAS can be imported in this container (a health check)."""
    try:
        _import()
        return True
    except Exception:  # noqa: BLE001 - reported, never raised
        return False


# --- models ------------------------------------------------------------------


def _llm(model: str | None = None) -> Any:
    """The Bedrock chat model every RAGAS metric uses, throttled per call.

    ``model`` overrides ``EVAL_RAGAS_MODEL`` for one surface — the AI Assistant
    admin picks its own judge model, and the two must not share a cached
    instance (the metrics cache key includes the model id).
    """
    key = f"llm:{model or config.ragas_model()}"
    if key in _models:
        return _models[key]

    from langchain_aws import ChatBedrockConverse

    model_id = model or config.ragas_model()

    class ThrottledChat(ChatBedrockConverse):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            throttle(getattr(self, "model_id", None) or getattr(self, "model", None))
            return super()._generate(
                messages, stop=stop, run_manager=run_manager, **kwargs
            )

        async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
            throttle(getattr(self, "model_id", None) or getattr(self, "model", None))
            return await super()._agenerate(
                messages, stop=stop, run_manager=run_manager, **kwargs
            )

    chat = ThrottledChat(
        model=model_id,
        region_name=bedrock_chat.region(),
        temperature=0.0,
        max_tokens=config.ragas_max_tokens(),
        max_retries=2,
    )
    _models[key] = _import()["LangchainLLMWrapper"](chat)
    return _models[key]


def _embeddings() -> Any:
    """RAGAS' embeddings (Titan Text Embeddings V2), throttled per call."""
    if "embeddings" in _models:
        return _models["embeddings"]

    from langchain_aws import BedrockEmbeddings

    model = config.ragas_embedding_model()

    class ThrottledEmbeddings(BedrockEmbeddings):
        def embed_documents(self, texts, **kwargs):
            throttle(getattr(self, "model_id", None) or model)
            return super().embed_documents(texts, **kwargs)

        def embed_query(self, text, **kwargs):
            throttle(getattr(self, "model_id", None) or model)
            return super().embed_query(text, **kwargs)

    embeddings = ThrottledEmbeddings(
        model_id=model,
        region_name=bedrock_chat.region(),
        normalize=True,
    )
    _models["embeddings"] = _import()["LangchainEmbeddingsWrapper"](embeddings)
    return _models["embeddings"]


def _run_config() -> Any:
    return _import()["RunConfig"](
        timeout=config.ragas_timeout(),
        max_retries=2,
        max_workers=config.ragas_max_workers(),
    )


def _metric(name: str, model: str | None = None) -> Any:
    key = f"{name}:{model or ''}"
    if key in _metrics:
        return _metrics[key]
    deps = _import()
    cls = deps["metrics"][_SINGLE_TURN_METRICS[name]]
    kwargs: dict[str, Any] = {"llm": _llm(model)}
    if name in _NEEDS_EMBEDDINGS:
        kwargs["embeddings"] = _embeddings()
    metric = cls(**kwargs)
    metric.init(_run_config())
    _metrics[key] = metric
    return metric


def _score(factory: Any) -> Any:
    """Run one async RAGAS metric call on a private event loop."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(factory())
    finally:
        loop.close()


def _single_turn(
    name: str,
    sample: Any,
    timeout: float | None = None,
    model: str | None = None,
) -> Outcome:
    outcome = Outcome()
    try:
        value = _score(
            lambda: _metric(name, model).single_turn_ascore(
                sample,
                timeout=float(
                    config.ragas_timeout() if timeout is None else timeout
                ),
            )
        )
        outcome.scores[name] = round(float(value), 4)
    except Exception as exc:  # noqa: BLE001 - one metric failing is not a case failure
        outcome.errors[name] = f"{type(exc).__name__}: {exc}"
    return outcome


def _sample(**fields: Any) -> Any:
    return _import()["SingleTurnSample"](**fields)


# --- public scoring API ------------------------------------------------------


def score_retrieval(
    *,
    question: str,
    contexts: list[str],
    reference: str,
    timeout: float | None = None,
    model: str | None = None,
) -> Outcome:
    """RAGAS retriever metrics: context recall, context precision + F1.

    These compare the retrieved passages against a reference answer, so a case
    without one cannot be scored — the caller decides (and says so) instead.
    """
    outcome = Outcome()
    if not (question or "").strip() or not contexts or not (reference or "").strip():
        return outcome
    sample = _sample(
        user_input=question,
        retrieved_contexts=list(contexts),
        reference=reference,
    )
    for name in ("context_recall", "context_precision"):
        outcome.merge(_single_turn(name, sample, timeout, model))
    if "context_recall" in outcome.scores and "context_precision" in outcome.scores:
        # RAGAS has no context-F1 metric; the harmonic mean of the two legs is
        # the standard retriever summary, so it is computed in code.
        from .metrics import context_f1

        outcome.scores["context_f1"] = context_f1(
            outcome.scores["context_recall"], outcome.scores["context_precision"]
        )
    return outcome


def score_answer_relevance(
    *,
    question: str,
    answer: str,
    timeout: float | None = None,
    model: str | None = None,
) -> Outcome:
    """RAGAS answer relevance (needs no context, so it always applies)."""
    outcome = Outcome()
    if not (question or "").strip() or not (answer or "").strip():
        return outcome
    sample = _sample(user_input=question, response=answer)
    return outcome.merge(_single_turn("answer_relevance", sample, timeout, model))


def score_generation(
    *,
    question: str,
    contexts: list[str],
    answer: str,
    timeout: float | None = None,
    model: str | None = None,
) -> Outcome:
    """RAGAS generator metrics: faithfulness and answer relevance."""
    if not (question or "").strip() or not (answer or "").strip():
        return Outcome()
    outcome = score_answer_relevance(
        question=question, answer=answer, timeout=timeout, model=model
    )
    if contexts:
        sample = _sample(
            user_input=question,
            retrieved_contexts=list(contexts),
            response=answer,
        )
        outcome.merge(_single_turn("faithfulness", sample, timeout, model))
    return outcome


def score_answer_correctness(
    *,
    question: str,
    answer: str,
    reference: str,
    timeout: float | None = None,
    model: str | None = None,
) -> Outcome:
    """RAGAS answer correctness (needs an expected answer)."""
    outcome = Outcome()
    if (
        not (question or "").strip()
        or not (answer or "").strip()
        or not (reference or "").strip()
    ):
        return outcome
    sample = _sample(
        user_input=question,
        response=answer,
        reference=reference,
    )
    return outcome.merge(
        _single_turn("answer_correctness", sample, timeout, model)
    )


def score_context_precision(
    *,
    question: str,
    contexts: list[str],
    answer: str,
    timeout: float | None = None,
    model: str | None = None,
) -> Outcome:
    """RAGAS context precision **without a reference answer**.

    The AI Assistant eval set says what a correct answer must contain and which
    page it must cite, not a sentence-for-sentence ground truth, so the
    with-reference metric has nothing to compare against. This variant asks the
    judge whether each retrieved passage was worth having for the question the
    answer actually responded to, which is the retriever signal that *is*
    available. RAGAS requires the response as well as the passages here.
    """
    outcome = Outcome()
    if not (question or "").strip() or not contexts:
        return outcome
    sample = _sample(
        user_input=question,
        retrieved_contexts=list(contexts),
        response=str(answer or ""),
    )
    outcome = _single_turn("context_precision_no_ref", sample, timeout, model)
    scores = outcome.scores.pop("context_precision_no_ref", None)
    if scores is not None:
        outcome.scores["context_precision"] = scores
    error = outcome.errors.pop("context_precision_no_ref", None)
    if error is not None:
        outcome.errors["context_precision"] = error
    return outcome


def tool_call_messages(
    calls: list[dict[str, Any]],
) -> list[tuple[str, dict[str, Any]]]:
    """Normalize tool calls captured from a run into ``(name, args)`` pairs."""
    normalized: list[tuple[str, dict[str, Any]]] = []
    for call in calls or []:
        if not isinstance(call, dict):
            continue
        name = str(call.get("name") or "").strip()
        if not name:
            continue
        args = call.get("args")
        normalized.append((name, args if isinstance(args, dict) else {}))
    return normalized


def _tool_metric(name: str) -> Any:
    """Build one RAGAS tool metric (deterministic — neither calls a model).

    `ToolCallAccuracy` defaults to **strict order**, which an agent test must
    not require: the same work done in a different order is still correct, and
    the plan hands the model several independent calls. `ToolCallF1` is already
    order-insensitive (it compares the call sets).
    """
    metric = _metrics.get(name)
    if metric is not None:
        return metric
    deps = _import()
    cls = deps["metrics"][name]
    metric = cls(strict_order=False) if name == "ToolCallAccuracy" else cls()
    metric.init(_run_config())
    _metrics[name] = metric
    return metric


def score_tool_calls(
    *,
    question: str,
    actual_calls: list[dict[str, Any]],
    expected_calls: list[dict[str, Any]],
    timeout: float | None = None,
) -> Outcome:
    """RAGAS' deterministic tool metrics: tool-call accuracy and tool-call F1.

    Neither metric calls a model, which is what lets an agent test stay
    judge-free even though it uses the RAGAS framework.
    """
    outcome = Outcome()
    if not expected_calls:
        return outcome
    deps = _import()
    actual = [
        deps["ToolCall"](name=name, args=args)
        for name, args in tool_call_messages(actual_calls)
    ]
    expected = [
        deps["ToolCall"](name=name, args=args)
        for name, args in tool_call_messages(expected_calls)
    ]
    sample = deps["MultiTurnSample"](
        user_input=[
            deps["HumanMessage"](content=question),
            deps["AIMessage"](content="", tool_calls=actual),
        ],
        reference_tool_calls=expected,
    )

    for name, key in (
        ("ToolCallAccuracy", "tool_call_accuracy"),
        ("ToolCallF1", "tool_call_f1"),
    ):
        try:
            metric = _tool_metric(name)
            value = _score(
                lambda metric=metric: metric.multi_turn_ascore(
                    sample,
                timeout=float(
                    config.ragas_timeout() if timeout is None else timeout
                ),
                )
            )
            outcome.scores[key] = round(float(value), 4)
        except Exception as exc:  # noqa: BLE001
            outcome.errors[key] = f"{type(exc).__name__}: {exc}"
    return outcome
