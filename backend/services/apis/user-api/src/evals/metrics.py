"""Deterministic metrics + aggregation for the evaluation lab.

The RAGAS metrics themselves live in :mod:`src.evals.ragas_metrics`; this module
only holds the pieces that are deliberately computed in **code** (no model
call):

* ``context_f1`` — the harmonic mean of RAGAS' context recall and precision
  (RAGAS has no F1 metric of its own).
* tool expectations for agent tests — order-insensitive, argument-aware
  precision / recall / F1 over the tool calls an agent actually made.
* ``answer_correctness`` — token-level F1 of the agent's answer against the
  expected answer (an agent test is scored without an LLM judge).
* ``aggregate_metrics`` — averages every numeric metric present, in a stable
  order, including the ``a.*`` / ``b.*`` namespaces an A/B run produces.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from decimal import Decimal
from typing import Any

from . import config

_WS = re.compile(r"\s+")
_TOKEN = re.compile(r"[a-z0-9]+")


def _round(value: Any) -> float:
    try:
        return round(float(value), 4)
    except (TypeError, ValueError):
        return 0.0


def _normalize(value: Any) -> str:
    return _WS.sub(" ", str(value or "")).strip().lower()


def _tokens(value: Any) -> list[str]:
    return _TOKEN.findall(_normalize(value))


# --- RAGAS-adjacent helpers --------------------------------------------------


def context_f1(recall: Any, precision: Any) -> float:
    """Harmonic mean of context recall and context precision."""
    try:
        r = float(recall)
        p = float(precision)
    except (TypeError, ValueError):
        return 0.0
    if r <= 0.0 or p <= 0.0:
        return 0.0
    return _round(2 * r * p / (r + p))


def answer_overlap(actual: Any, expected: Any) -> tuple[float, float, float]:
    """Token-level precision, recall and F1 (SQuAD style) against a reference.

    ``answer_correctness`` is the F1 of these two, kept as one number for the
    surfaces that want a single score; a report that shows precision and recall
    as well can tell "said too little" from "said too much".
    """
    expected_tokens = _tokens(expected)
    if not expected_tokens:
        return 0.0, 0.0, 0.0
    actual_tokens = _tokens(actual)
    if not actual_tokens:
        return 0.0, 0.0, 0.0
    overlap = sum((Counter(actual_tokens) & Counter(expected_tokens)).values())
    if not overlap:
        return 0.0, 0.0, 0.0
    precision = overlap / len(actual_tokens)
    recall = overlap / len(expected_tokens)
    f1 = 2 * precision * recall / (precision + recall)
    return _round(precision), _round(recall), _round(f1)


def answer_correctness(actual: Any, expected: Any) -> float:
    """Token-level F1 between the actual and expected answer (SQuAD style)."""
    return answer_overlap(actual, expected)[2]


# --- tool expectations (agent tests) ----------------------------------------


def _tool_name(value: Any) -> str:
    name = str(value or "").strip()
    # The runtime namespaces remote tools `<server>/<tool>`.
    return name.rsplit("/", 1)[-1].lower()


def _arg_value(value: Any) -> str:
    if isinstance(value, (dict, list, tuple)):
        try:
            return json.dumps(value, sort_keys=True, default=str)
        except (TypeError, ValueError):
            return str(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    return _normalize(value)


def _args_match(expected: Any, actual: Any) -> bool:
    """Every expected key must be present with an equal (normalized) value."""
    if not isinstance(expected, dict) or not expected:
        return True
    if not isinstance(actual, dict):
        return False
    for key, value in expected.items():
        if key not in actual:
            return False
        if _arg_value(value) != _arg_value(actual.get(key)):
            return False
    return True


def _result_matches(expected: Any, actual: Any) -> bool:
    """An expected result is a substring of the serialized actual result."""
    if expected in (None, ""):
        return True
    if actual in (None, ""):
        return False
    if isinstance(expected, (dict, list, tuple)):
        return _arg_value(expected) in _arg_value(actual)
    return _normalize(expected) in _normalize(actual)


def _matches(expected: dict[str, Any], actual: dict[str, Any]) -> bool:
    if _tool_name(expected.get("name")) != _tool_name(actual.get("name")):
        return False
    if not _args_match(expected.get("args"), actual.get("args")):
        return False
    return _result_matches(expected.get("result"), actual.get("result"))


def tool_metrics(
    actual_calls: list[dict[str, Any]] | None,
    expected_calls: list[dict[str, Any]] | None,
) -> dict[str, float]:
    """Order-insensitive precision/recall/F1 over the tool calls an agent made.

    Every expected call matches at most one actual call (arguments must be a
    subset and, when given, the expected result a substring of the actual one),
    so a repeat of the same tool never inflates the score.
    """
    actual = [call for call in (actual_calls or []) if isinstance(call, dict)]
    result: dict[str, float] = {"tool_calls": float(len(actual))}
    expected = [call for call in (expected_calls or []) if isinstance(call, dict)]
    if not expected:
        return result

    used: set[int] = set()
    matched = 0
    for want in expected:
        for index, got in enumerate(actual):
            if index in used:
                continue
            if _matches(want, got):
                used.add(index)
                matched += 1
                break

    precision = matched / len(actual) if actual else 0.0
    recall = matched / len(expected)
    f1 = (
        2 * precision * recall / (precision + recall)
        if (precision + recall)
        else 0.0
    )
    result.update(
        {
            "tool_recall": _round(recall),
            "tool_precision": _round(precision),
            "tool_f1": _round(f1),
        }
    )
    return result


# --- aggregation -------------------------------------------------------------


def _metric_order(names: list[str]) -> list[str]:
    """Base metrics first, then each A/B namespace in its own stable order."""
    present = set(names)
    ordered: list[str] = []

    def push(name: str) -> None:
        if name in present and name not in ordered:
            ordered.append(name)

    for name in config.ALL_METRICS:
        push(name)

    prefixes = sorted({name.split(".", 1)[0] for name in names if "." in name})
    for prefix in prefixes:
        for name in config.ALL_METRICS:
            push(f"{prefix}.{name}")

    for name in sorted(names):
        push(name)
    return ordered


def aggregate_metrics(metric_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Average every numeric metric present, plus per-metric case counts.

    Rows can come from DynamoDB (``Decimal``) as well as from a fresh scoring
    pass (``float``), so both count as numbers.
    """
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for row in metric_rows:
        for name, value in (row or {}).items():
            if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
                continue
            totals[name] = totals.get(name, 0.0) + float(value)
            counts[name] = counts.get(name, 0) + 1

    aggregate: dict[str, Any] = {}
    for name in _metric_order(list(counts)):
        aggregate[name] = _round(totals[name] / counts[name])
        aggregate[f"{name}_cases"] = counts[name]
    return aggregate
