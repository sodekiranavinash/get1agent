"""The controlled RAG generator used by the evaluation lab.

Retrieval and generation are scored separately, so the generator must be as
boring as possible: one Bedrock call, the retrieved passages as the only
evidence, no tools, no agent loop. That is what makes a RAGAS score attributable
to the knowledge base rather than to whatever the model decided to do.

`format_context` is shared with the A/B runner and (through the caller) the
per-case S3 artifact, so the exact text the model saw is reproducible.
"""

from __future__ import annotations

import os
from typing import Any

from prompts import text as prompt_text

from . import config


class GeneratorError(Exception):
    """The model could not produce an answer."""


_SYSTEM = prompt_text("evals/answer")


def format_context(contexts: list[dict[str, Any]]) -> str:
    """Render hydrated passages as numbered evidence blocks."""
    if not contexts:
        return "(no context retrieved)"
    lines: list[str] = []
    for index, context in enumerate(contexts, start=1):
        label = context.get("fileName") or context.get("documentId") or "passage"
        page = context.get("page")
        suffix = f", page {page}" if page not in (None, "") else ""
        lines.append(f"[{index}] {label}{suffix}\n{context.get('text') or ''}")
    return "\n\n".join(lines)


def generate_answer(
    query: str,
    contexts: list[dict[str, Any]],
    *,
    model: str | None = None,
    temperature: float = 0.0,
) -> str:
    """Answer ``query`` from ``contexts`` with one Bedrock Converse call."""
    os.environ.setdefault("BEDROCK_WORKLOAD", "eval")
    from core import bedrock_chat

    user = (
        f"Context passages:\n{format_context(contexts)}\n\n"
        f"Question: {query}\n\nAnswer:"
    )
    try:
        result = bedrock_chat.chat_result(
            _SYSTEM,
            user,
            model=model or config.answer_model(),
            max_tokens=config.answer_max_tokens(),
            temperature=temperature,
        )
    except Exception as exc:  # noqa: BLE001 - surfaced as a case error
        raise GeneratorError(f"Model call failed: {exc}") from exc

    if result.get("stopReason") == "max_tokens":
        raise GeneratorError("Model ran out of output space before it finished")
    content = str(result.get("text") or "").strip()
    if not content:
        raise GeneratorError("Model returned no content")
    return content
