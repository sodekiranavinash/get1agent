"""Unit tests for the evaluation lab: code metrics, config and the RAGAS adapter.

The lab runs the **real RAGAS framework**, so the adapter is exercised for real
where it can be without a model call (`ToolCallAccuracy` / `ToolCallF1` are
deterministic), and the window-free helpers are tested directly. Nothing here
touches Bedrock, DynamoDB or S3.

Run with: ``make -C backend/services/apis/user-api test``
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

from src.evals import agent_client, config, metrics, ragas_metrics  # noqa: E402


class ContextF1Tests(unittest.TestCase):
    def test_harmonic_mean(self) -> None:
        self.assertEqual(metrics.context_f1(1.0, 1.0), 1.0)
        self.assertEqual(metrics.context_f1(1.0, 0.5), 0.6667)
        self.assertEqual(metrics.context_f1(0.0, 1.0), 0.0)

    def test_non_numeric_is_zero(self) -> None:
        self.assertEqual(metrics.context_f1(None, 1.0), 0.0)


class AnswerCorrectnessTests(unittest.TestCase):
    def test_identical_answers_score_one(self) -> None:
        self.assertEqual(
            metrics.answer_correctness("The fee is 500 rupees.", "the fee is 500 rupees"),
            1.0,
        )

    def test_partial_overlap(self) -> None:
        score = metrics.answer_correctness(
            "Acme charges 500 rupees", "Acme charges 500 rupees per year"
        )
        self.assertGreater(score, 0.0)
        self.assertLess(score, 1.0)

    def test_unrelated_and_empty_answers_score_zero(self) -> None:
        self.assertEqual(metrics.answer_correctness("completely different", "abc"), 0.0)
        self.assertEqual(metrics.answer_correctness("", "abc"), 0.0)
        self.assertEqual(metrics.answer_correctness("abc", ""), 0.0)


class ToolMetricsTests(unittest.TestCase):
    def test_perfect_match_ignores_order(self) -> None:
        actual = [
            {"name": "search-user-knowledge-bases", "args": {"query": "fees"}},
            {"name": "http-fetch", "args": {"url": "https://x.test"}},
        ]
        expected = [
            {"name": "http-fetch", "args": {"url": "https://x.test"}},
            {"name": "search-user-knowledge-bases", "args": {"query": "fees"}},
        ]
        result = metrics.tool_metrics(actual, expected)
        self.assertEqual(result["tool_calls"], 2.0)
        self.assertEqual(result["tool_recall"], 1.0)
        self.assertEqual(result["tool_precision"], 1.0)
        self.assertEqual(result["tool_f1"], 1.0)

    def test_arguments_must_match(self) -> None:
        actual = [{"name": "search", "args": {"query": "fees"}}]
        expected = [{"name": "search", "args": {"query": "refunds"}}]
        result = metrics.tool_metrics(actual, expected)
        self.assertEqual(result["tool_recall"], 0.0)
        self.assertEqual(result["tool_precision"], 0.0)

    def test_expected_arguments_are_a_subset(self) -> None:
        actual = [{"name": "search", "args": {"query": "fees", "topK": 10}}]
        expected = [{"name": "search", "args": {"query": "Fees"}}]
        self.assertEqual(metrics.tool_metrics(actual, expected)["tool_recall"], 1.0)

    def test_expected_result_is_a_substring(self) -> None:
        actual = [{"name": "code-interpreter", "result": "total: 42 rupees"}]
        self.assertEqual(
            metrics.tool_metrics(
                actual, [{"name": "code-interpreter", "result": "42 rupees"}]
            )["tool_recall"],
            1.0,
        )
        self.assertEqual(
            metrics.tool_metrics(
                actual, [{"name": "code-interpreter", "result": "99 rupees"}]
            )["tool_recall"],
            0.0,
        )

    def test_remote_namespace_is_stripped(self) -> None:
        actual = [{"name": "github/search", "args": {}}]
        expected = [{"name": "search", "args": {}}]
        self.assertEqual(metrics.tool_metrics(actual, expected)["tool_recall"], 1.0)

    def test_no_expected_calls_reports_only_the_count(self) -> None:
        self.assertEqual(metrics.tool_metrics([{"name": "a"}], []), {"tool_calls": 1.0})
        self.assertEqual(metrics.tool_metrics([], None), {"tool_calls": 0.0})

    def test_extra_calls_lower_precision(self) -> None:
        result = metrics.tool_metrics(
            [{"name": "a"}, {"name": "b"}], [{"name": "a"}]
        )
        self.assertEqual(result["tool_precision"], 0.5)
        self.assertEqual(result["tool_recall"], 1.0)
        self.assertAlmostEqual(result["tool_f1"], round(2 * 0.5 * 1.0 / 1.5, 4))

    def test_one_expected_call_consumes_one_actual_call(self) -> None:
        # The same tool invoked twice must not satisfy two identical
        # expectations with a single call.
        actual = [{"name": "search", "args": {}}]
        expected = [{"name": "search", "args": {}}, {"name": "search", "args": {}}]
        result = metrics.tool_metrics(actual, expected)
        self.assertEqual(result["tool_recall"], 0.5)


class AggregateMetricsTests(unittest.TestCase):
    def test_averages_present_metrics_only(self) -> None:
        rows = [
            {"faithfulness": 1.0, "context_recall": 1.0},
            {"faithfulness": 0.5, "context_recall": 0.0},
            {"faithfulness": 1.0},  # context_recall omitted for this case
        ]
        result = metrics.aggregate_metrics(rows)
        self.assertAlmostEqual(result["faithfulness"], 0.8333)
        self.assertEqual(result["faithfulness_cases"], 3)
        self.assertEqual(result["context_recall"], 0.5)
        self.assertEqual(result["context_recall_cases"], 2)
        self.assertNotIn("answer_relevance", result)

    def test_booleans_and_non_numeric_ignored(self) -> None:
        self.assertEqual(
            metrics.aggregate_metrics([{"faithfulness": True, "note": "x"}]), {}
        )

    def test_ab_namespaces_stay_separate(self) -> None:
        rows = [
            {"a.faithfulness": 1.0, "b.faithfulness": 0.0, "a.answer_relevance": 0.5},
        ]
        result = metrics.aggregate_metrics(rows)
        self.assertEqual(result["a.faithfulness"], 1.0)
        self.assertEqual(result["b.faithfulness"], 0.0)
        self.assertEqual(result["a.answer_relevance"], 0.5)
        self.assertNotIn("b.answer_relevance", result)

    def test_metric_order_groups_namespaces(self) -> None:
        order = metrics._metric_order(
            ["b.context_f1", "a.context_f1", "a.faithfulness", "faithfulness"]
        )
        self.assertEqual(order[0], "faithfulness")
        self.assertIn("a.faithfulness", order)
        self.assertLess(order.index("a.context_f1"), order.index("b.context_f1"))


class ConfigTests(unittest.TestCase):
    def test_modes_and_tasks(self) -> None:
        self.assertEqual(
            set(config.MODES), {"rag", "retrieval", "code", "ab"}
        )
        self.assertEqual(set(config.TASKS), {"rag", "agent"})
        self.assertEqual(config.DEFAULT_MODE, "rag")

    def test_ab_models_override(self) -> None:
        with mock.patch.dict(
            os.environ, {"EVAL_AB_MODELS": "deepseek.v3.2, zai.glm-4.7-flash"}
        ):
            self.assertEqual(
                config.ab_models(), ("deepseek.v3.2", "zai.glm-4.7-flash")
            )

    def test_ab_models_default_to_the_curated_set(self) -> None:
        with mock.patch.dict(os.environ, {"EVAL_AB_MODELS": ""}):
            self.assertEqual(config.ab_models(), config.EVAL_MODELS)

    def test_metric_names_are_the_ragas_ones(self) -> None:
        self.assertIn("context_recall", config.RAGAS_RETRIEVER_METRICS)
        self.assertIn("context_precision", config.RAGAS_RETRIEVER_METRICS)
        self.assertEqual(config.RAGAS_CORRECTNESS_METRIC, "answer_correctness")
        self.assertIn("tool_call_f1", config.RAGAS_TOOL_METRICS)

    def test_the_bare_nova_id_maps_to_the_invocable_profile(self) -> None:
        """`amazon.nova-2-lite-v1:0` is not invocable on-demand; only `global.` is."""
        with mock.patch.dict(
            os.environ,
            {"EVAL_JUDGE_MODEL": "amazon.nova-2-lite-v1:0", "EVAL_RAGAS_MODEL": ""},
        ):
            self.assertEqual(
                config.ragas_model(), "global.amazon.nova-2-lite-v1:0"
            )
        with mock.patch.dict(
            os.environ,
            {"EVAL_ANSWER_MODEL": "amazon.nova-2-lite-v1:0"},
        ):
            self.assertEqual(
                config.answer_model(), "global.amazon.nova-2-lite-v1:0"
            )

    def test_ai_assistant_judge_default_is_invocable(self) -> None:
        from data.repositories import ai_assistant_settings

        self.assertEqual(
            ai_assistant_settings.DEFAULT_JUDGE_MODEL,
            "global.amazon.nova-2-lite-v1:0",
        )
        normalized = ai_assistant_settings.normalize(
            {"judgeModel": "amazon.nova-2-lite-v1:0"}
        )
        self.assertEqual(normalized["judgeModel"], "global.amazon.nova-2-lite-v1:0")


class AgentFrameTests(unittest.TestCase):
    def test_parses_data_line(self) -> None:
        self.assertEqual(
            agent_client._frames('data: {"type":"text","text":"hi"}'),
            {"type": "text", "text": "hi"},
        )

    def test_ignores_non_data_and_bad_json(self) -> None:
        self.assertIsNone(agent_client._frames("event: ping"))
        self.assertIsNone(agent_client._frames("data: not-json"))
        self.assertIsNone(agent_client._frames("data: "))

    def test_tool_calls_join_start_input_and_result(self) -> None:
        frames = [
            {"type": "tool.start", "toolUseId": "t1", "name": "search"},
            {"type": "tool.input", "toolUseId": "t1", "input": {"query": "fees"}},
            {"type": "tool.result", "toolUseId": "t1", "status": "ok", "data": "hit"},
            {"type": "tool.start", "toolUseId": "t2", "name": "http-fetch"},
            {"type": "tool.input", "toolUseId": "t2", "input": {"url": "u"}},
            {"type": "tool.result", "toolUseId": "t2", "status": "ok", "data": None},
        ]
        calls = agent_client._tool_calls(frames)
        self.assertEqual([call["name"] for call in calls], ["search", "http-fetch"])
        self.assertEqual(calls[0]["args"], {"query": "fees"})
        self.assertEqual(calls[0]["result"], "hit")
        self.assertIsNone(calls[1]["result"])

    def test_tool_calls_skip_unnamed_frames(self) -> None:
        self.assertEqual(
            agent_client._tool_calls([{"type": "tool.start", "toolUseId": "x"}]), []
        )


class RagasAdapterTests(unittest.TestCase):
    """The adapter against the real framework — no model call, no network."""

    def test_outcome_merge_and_error_text(self) -> None:
        outcome = ragas_metrics.Outcome()
        outcome.merge(ragas_metrics.Outcome(scores={"faithfulness": 0.5}))
        outcome.merge(
            ragas_metrics.Outcome(errors={"context_recall": "boom"})
        )
        self.assertEqual(outcome.scores, {"faithfulness": 0.5})
        self.assertEqual(outcome.error_text(), "context_recall: boom")

    def test_datasets_shim_installs_a_module(self) -> None:
        ragas_metrics._install_datasets_shim()
        self.assertIn("datasets", sys.modules)
        self.assertTrue(hasattr(sys.modules["datasets"], "Dataset"))

    def test_tool_call_messages_normalizes(self) -> None:
        self.assertEqual(
            ragas_metrics.tool_call_messages(
                [
                    {"name": "search", "args": {"q": "x"}},
                    {"name": "  "},
                    {"name": "noargs", "args": "not-a-dict"},
                    "nope",
                ]
            ),
            [("search", {"q": "x"}), ("noargs", {})],
        )

    def test_tool_calls_score_with_the_real_framework(self) -> None:
        outcome = ragas_metrics.score_tool_calls(
            question="what are the fees?",
            actual_calls=[
                {"name": "http-fetch", "args": {"url": "https://x.test"}},
                {"name": "search", "args": {"query": "fees"}},
            ],
            expected_calls=[
                {"name": "search", "args": {"query": "fees"}},
                {"name": "http-fetch", "args": {"url": "https://x.test"}},
            ],
            timeout=30.0,
        )
        # Order-insensitive: the same work in a different order is correct.
        self.assertEqual(outcome.errors, {})
        self.assertAlmostEqual(outcome.scores["tool_call_accuracy"], 1.0)
        self.assertAlmostEqual(outcome.scores["tool_call_f1"], 1.0)

    def test_missing_tool_call_lowers_the_score(self) -> None:
        outcome = ragas_metrics.score_tool_calls(
            question="what are the fees?",
            actual_calls=[{"name": "search", "args": {"query": "fees"}}],
            expected_calls=[
                {"name": "search", "args": {"query": "fees"}},
                {"name": "http-fetch", "args": {"url": "https://x.test"}},
            ],
            timeout=30.0,
        )
        self.assertLess(outcome.scores["tool_call_f1"], 1.0)
        self.assertLess(outcome.scores["tool_call_accuracy"], 1.0)

    def test_no_expected_calls_scores_nothing(self) -> None:
        outcome = ragas_metrics.score_tool_calls(
            question="q", actual_calls=[{"name": "search"}], expected_calls=[]
        )
        self.assertEqual(outcome.scores, {})
        self.assertEqual(outcome.errors, {})

    def test_retrieval_and_generation_skip_missing_inputs(self) -> None:
        # No reference answer / no answer ⇒ nothing to score, and no model call.
        self.assertEqual(
            ragas_metrics.score_retrieval(
                question="q", contexts=["c"], reference=""
            ).scores,
            {},
        )
        self.assertEqual(
            ragas_metrics.score_generation(
                question="q", contexts=[], answer=""
            ).scores,
            {},
        )


if __name__ == "__main__":
    unittest.main()
