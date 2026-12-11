"""Evaluation lab: RAGAS runs, code-scored agent tests and A/B tests.

Keep this package initializer light (config only) so unit tests can import the
pure ``metrics`` module without pulling in the AWS/DynamoDB clients that
``runner`` needs, and without importing RAGAS at all. The user-api handler
imports ``.runner`` explicitly.
"""

from .config import (
    ALL_METRICS,
    CODE_TOOL_METRICS,
    DEFAULT_MODE,
    MAX_EVAL_CASES_PER_DATASET,
    MAX_EVAL_CASES_PER_RUN,
    MAX_EVAL_DATASETS_PER_USER,
    MAX_EVAL_DESCRIPTION_CHARS,
    MAX_EVAL_EXPECTED_OUTPUT_CHARS,
    MAX_EVAL_EXPECTED_SOURCES,
    MAX_EVAL_EXPECTED_TOOL_CALLS,
    MAX_EVAL_KB_NAMES,
    MAX_EVAL_NAME_CHARS,
    MAX_EVAL_QUERY_CHARS,
    MODE_AB,
    MODE_CODE,
    MODE_RAG,
    MODE_RETRIEVAL,
    MODES,
    RAGAS_CORRECTNESS_METRIC,
    RAGAS_GENERATOR_METRICS,
    RAGAS_RETRIEVER_METRICS,
    RAGAS_TOOL_METRICS,
    TASK_AGENT,
    TASK_RAG,
    TASKS,
)

__all__ = [
    "ALL_METRICS",
    "CODE_TOOL_METRICS",
    "DEFAULT_MODE",
    "MAX_EVAL_CASES_PER_DATASET",
    "MAX_EVAL_CASES_PER_RUN",
    "MAX_EVAL_DATASETS_PER_USER",
    "MAX_EVAL_DESCRIPTION_CHARS",
    "MAX_EVAL_EXPECTED_OUTPUT_CHARS",
    "MAX_EVAL_EXPECTED_SOURCES",
    "MAX_EVAL_EXPECTED_TOOL_CALLS",
    "MAX_EVAL_KB_NAMES",
    "MAX_EVAL_NAME_CHARS",
    "MAX_EVAL_QUERY_CHARS",
    "MODE_AB",
    "MODE_CODE",
    "MODE_RAG",
    "MODE_RETRIEVAL",
    "MODES",
    "RAGAS_CORRECTNESS_METRIC",
    "RAGAS_GENERATOR_METRICS",
    "RAGAS_RETRIEVER_METRICS",
    "RAGAS_TOOL_METRICS",
    "TASK_AGENT",
    "TASK_RAG",
    "TASKS",
]
