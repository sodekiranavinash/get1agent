"""Unit tests for the AI Assistant evaluation (RAGAS-scored, code-checked).

The assistant itself is a separate service: `_turn` is the only thing that
leaves this Lambda, so it is replaced here. RAGAS metric calls are stubbed the
way the eval-lab suite stubs them — the orchestration (checks, aggregation,
batching, persistence) is what these tests pin.

Run with: ``make -C backend/services/apis/user-api test``
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

from src.evals import ai_assistant_eval, config, ragas_metrics  # noqa: E402


class CaseSetTests(unittest.TestCase):
    def tearDown(self) -> None:
        ai_assistant_eval._CASES = None

    def test_the_committed_set_loads(self) -> None:
        cases = ai_assistant_eval.load_cases()
        self.assertGreater(len(cases), 50)
        self.assertEqual(cases[0]["caseId"], "ans-001")
        self.assertTrue(all(case["question"] for case in cases))

    def test_the_set_carries_the_check_fields(self) -> None:
        cases = ai_assistant_eval.load_cases()
        self.assertTrue(any(case["expectRefusal"] for case in cases))
        self.assertTrue(any(case["expectedContains"] for case in cases))
        self.assertTrue(any(case["history"] for case in cases))
        self.assertTrue(all(case["expectedRoute"].startswith("/") for case in cases if case["expectedRoute"]))

    def test_the_case_cap_is_honoured(self) -> None:
        ai_assistant_eval._CASES = None
        with mock.patch.object(config, "ai_assistant_max_cases", lambda: 5):
            self.assertEqual(len(ai_assistant_eval.load_cases()), 5)


class ChecksTests(unittest.TestCase):
    def _case(self, **overrides):
        base = {
            "caseId": "x",
            "question": "q",
            "expectedRoute": "/usage",
            "expectedContains": [],
            "expectRefusal": False,
        }
        base.update(overrides)
        return base

    def test_route_hit_ignores_an_anchor(self) -> None:
        checks = ai_assistant_eval._checks(
            self._case(expectedRoute="/usage"),
            {"answer": "See /usage", "sources": [{"route": "/usage#limits"}]},
        )
        self.assertTrue(checks["routeHit"])

    def test_route_is_taken_from_a_linked_page_too(self) -> None:
        checks = ai_assistant_eval._checks(
            self._case(), {"answer": "x", "linkedRoutes": ["/usage"]}
        )
        self.assertTrue(checks["routeHit"])

    def test_every_documented_fact_must_be_present(self) -> None:
        checks = ai_assistant_eval._checks(
            self._case(expectedContains=["10 files", "30 MB"]),
            {"answer": "You get 10 files, 30 MB each."},
        )
        self.assertEqual(checks["factCoverage"], 1.0)
        self.assertIs(checks["passed"], True)

        partial = ai_assistant_eval._checks(
            self._case(expectedContains=["10 files", "30 MB"]),
            {"answer": "You get 10 files."},
        )
        self.assertEqual(partial["factCoverage"], 0.5)
        self.assertIs(partial["passed"], False)

    def test_a_refusal_case_passes_on_an_off_topic_turn(self) -> None:
        checks = ai_assistant_eval._checks(
            self._case(expectedRoute="", expectRefusal=True),
            {"answer": "I can only help with the platform.", "intent": {"kind": "off_topic"}},
        )
        self.assertTrue(checks["refused"])
        self.assertIs(checks["passed"], True)

    def test_a_refusal_case_fails_when_it_answers_instead(self) -> None:
        checks = ai_assistant_eval._checks(
            self._case(expectedRoute="", expectRefusal=True),
            {"answer": "The answer is 2.", "intent": {"kind": "platform"}},
        )
        self.assertFalse(checks["refused"])
        self.assertIs(checks["passed"], False)

    def test_a_case_without_a_declared_expectation_has_no_verdict(self) -> None:
        checks = ai_assistant_eval._checks(
            self._case(expectedRoute="", expectedContains=[]),
            {"answer": "Anything."},
        )
        self.assertIsNone(checks["passed"])

    def test_an_on_topic_case_fails_if_it_is_refused(self) -> None:
        """The boundary cases exist to catch an over-eager refusal."""
        checks = ai_assistant_eval._checks(
            self._case(expectedRoute="/usage"),
            {"answer": "I can only help with the platform.", "intent": {"kind": "off_topic"}},
        )
        self.assertTrue(checks["refused"])
        self.assertIs(checks["passed"], False)


class ScoreCaseTests(unittest.TestCase):
    def setUp(self) -> None:
        # No model calls in a unit test: every RAGAS pass returns an empty
        # outcome unless a test overrides it with specific scores.
        patchers = [
            mock.patch.object(ai_assistant_eval, "_judge_model", lambda: None),
            mock.patch.object(
                ragas_metrics, "score_generation", lambda **kwargs: ragas_metrics.Outcome()
            ),
            mock.patch.object(
                ragas_metrics,
                "score_answer_relevance",
                lambda **kwargs: ragas_metrics.Outcome(),
            ),
            mock.patch.object(
                ragas_metrics,
                "score_context_precision",
                lambda **kwargs: ragas_metrics.Outcome(),
            ),
            mock.patch.object(
                ragas_metrics,
                "score_answer_correctness",
                lambda **kwargs: ragas_metrics.Outcome(),
            ),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_ragas_and_code_metrics_are_combined(self) -> None:
        with (
            mock.patch.object(
                ragas_metrics,
                "score_generation",
                lambda **kwargs: ragas_metrics.Outcome(
                    scores={"faithfulness": 0.9, "answer_relevance": 0.8}
                ),
            ),
            mock.patch.object(
                ragas_metrics,
                "score_context_precision",
                lambda **kwargs: ragas_metrics.Outcome(scores={"context_precision": 0.5}),
            ),
        ):
            scored = ai_assistant_eval._score_case(
                {
                    "caseId": "ans-002",
                    "question": "How many knowledge bases can I create?",
                    "expectedRoute": "/usage",
                    "expectedContains": ["10"],
                    "expectRefusal": False,
                },
                {
                    "ok": True,
                    "answer": "You can create 10 knowledge bases.",
                    "contexts": [
                        {"title": "Usage", "route": "/usage", "content": "10 knowledge bases."}
                    ],
                    "sources": [{"route": "/usage"}],
                    "latencyMs": 12,
                },
                deadline=10**9,
            )
        self.assertEqual(scored["status"], ai_assistant_eval.CASE_OK)
        self.assertEqual(scored["metrics"]["faithfulness"], 0.9)
        self.assertEqual(scored["metrics"]["route_accuracy"], 1.0)
        self.assertEqual(scored["metrics"]["fact_coverage"], 1.0)
        # Retrieval is judged against the page the answer belongs to.
        self.assertEqual(scored["metrics"]["retrieval_precision"], 1.0)
        self.assertEqual(scored["metrics"]["retrieval_recall"], 1.0)
        self.assertEqual(scored["metrics"]["retrieval_f1"], 1.0)
        self.assertEqual(scored["metrics"]["pass_rate"], 1.0)
        self.assertNotIn("refusal_accuracy", scored["metrics"])

    def test_retrieval_precision_counts_off_target_passages(self) -> None:
        scored = ai_assistant_eval._score_case(
            {
                "caseId": "find-001",
                "question": "Where do I upload a PDF?",
                "expectedRoute": "/knowledge-bases",
                "expectedContains": [],
                "expectRefusal": False,
            },
            {
                "ok": True,
                "answer": "On the Knowledge page.",
                "contexts": [
                    {"title": "Knowledge", "route": "/knowledge-bases", "content": "Upload"},
                    {"title": "Chat", "route": "/chat", "content": "Ask a question"},
                ],
                "sources": [{"route": "/knowledge-bases"}],
            },
            deadline=10**9,
        )
        metrics = scored["metrics"]
        self.assertEqual(metrics["retrieval_precision"], 0.5)
        self.assertEqual(metrics["retrieval_recall"], 1.0)
        self.assertEqual(metrics["retrieval_f1"], 0.6667)

    def test_retrieval_scores_zero_when_nothing_was_retrieved(self) -> None:
        scored = ai_assistant_eval._score_case(
            {
                "caseId": "find-002",
                "question": "Where?",
                "expectedRoute": "/usage",
                "expectedContains": [],
                "expectRefusal": False,
            },
            {"ok": True, "answer": "Unsure.", "contexts": [], "sources": []},
            deadline=10**9,
        )
        self.assertEqual(scored["metrics"]["retrieval_precision"], 0.0)
        self.assertEqual(scored["metrics"]["retrieval_recall"], 0.0)
        self.assertEqual(scored["metrics"]["retrieval_f1"], 0.0)

    def test_answer_precision_recall_f1_need_an_expected_answer(self) -> None:
        scored = ai_assistant_eval._score_case(
            {
                "caseId": "ans-003",
                "question": "What is the maximum file size?",
                "expectedRoute": "",
                "expectedContains": [],
                "expectedAnswer": "10 MB per file",
                "expectRefusal": False,
            },
            {
                "ok": True,
                "answer": "10 MB per file, and 100 MB in total.",
                "contexts": [],
                "sources": [],
            },
            deadline=10**9,
        )
        metrics = scored["metrics"]
        self.assertEqual(metrics["answer_precision"], round(4 / 9, 4))
        self.assertEqual(metrics["answer_recall"], 1.0)
        self.assertEqual(metrics["answer_f1"], round(2 * (4 / 9) / (4 / 9 + 1), 4))

    def test_context_precision_gets_the_response_it_needs(self) -> None:
        seen: dict = {}

        def capture(**kwargs):
            seen.update(kwargs)
            return ragas_metrics.Outcome()

        with mock.patch.object(ragas_metrics, "score_context_precision", capture):
            ai_assistant_eval._score_case(
                {"caseId": "x", "question": "q", "expectedRoute": "", "expectedContains": []},
                {
                    "ok": True,
                    "answer": "An answer.",
                    "contexts": [{"route": "/docs", "content": "text"}],
                    "sources": [],
                },
                deadline=10**9,
            )
        # RAGAS' without-reference context precision requires the response too.
        self.assertEqual(seen.get("answer"), "An answer.")

    def test_a_failed_turn_is_an_error_case(self) -> None:
        scored = ai_assistant_eval._score_case(
            {"caseId": "x", "question": "q"},
            {"ok": False, "error": "assistant unavailable"},
            deadline=10**9,
        )
        self.assertEqual(scored["status"], ai_assistant_eval.CASE_ERROR)
        self.assertIn("assistant unavailable", scored["error"])


class RunTests(unittest.TestCase):
    """One batch: score the first cases, persist them and finalise the run."""

    def setUp(self) -> None:
        ai_assistant_eval._CASES = None
        self.run = {
            "runId": "aieval_test",
            "status": "queued",
            "nextIndex": 0,
            "startedAt": "2026-12-04T00:00:00Z",
        }
        self.cases: dict[str, dict] = {}
        self.updates: list[dict] = []

        def get_eval_run(user_id, run_id):
            return dict(self.run)

        def update_eval_run(user_id, run_id, **fields):
            self.run.update(fields)
            self.updates.append(fields)
            return dict(self.run)

        def put_eval_case(user_id, run_id, case_id, payload):
            self.cases[case_id] = dict(payload)

        def list_eval_cases(user_id, run_id, limit=200):
            return list(self.cases.values())

        self.repo = SimpleNamespace(
            get_eval_run=get_eval_run,
            update_eval_run=update_eval_run,
            put_eval_case=put_eval_case,
            list_eval_cases=list_eval_cases,
        )
        self.storage = mock.Mock()
        self.judged: list[dict] = []

        for patcher in (
            mock.patch.object(ai_assistant_eval, "ai_assistant_repo", self.repo),
            mock.patch.object(ai_assistant_eval, "_storage", lambda: self.storage),
            mock.patch.object(ai_assistant_eval, "_judge_model", lambda: "judge"),
            mock.patch.object(config, "ai_assistant_max_cases", lambda: 2),
            mock.patch.object(
                ai_assistant_eval,
                "_turn",
                self._turn,
            ),
            mock.patch.object(
                ragas_metrics,
                "score_generation",
                lambda **kwargs: ragas_metrics.Outcome(
                    scores={"faithfulness": 1.0, "answer_relevance": 1.0}
                ),
            ),
            mock.patch.object(
                ragas_metrics,
                "score_context_precision",
                lambda **kwargs: ragas_metrics.Outcome(scores={"context_precision": 1.0}),
            ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _turn(self, question, history):
        return {
            "ok": True,
            "answer": "You can create 10 knowledge bases and upload 10 MB files.",
            "contexts": [{"title": "Usage", "content": "10 knowledge bases, 10 MB."}],
            "sources": [{"route": "/usage"}],
            "latencyMs": 5,
        }

    def test_a_two_case_batch_completes_the_run(self) -> None:
        result = ai_assistant_eval.run_evaluation({"runId": "aieval_test"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], ai_assistant_eval.RUN_COMPLETED)
        self.assertEqual(self.run["status"], "completed")
        self.assertEqual(self.run["caseCount"], 2)
        self.assertEqual(self.run["nextIndex"], 2)
        self.assertEqual(self.run["completedCount"], 2)
        self.assertEqual(len(self.cases), 2)
        self.assertEqual(self.run["metrics"]["faithfulness"], 1.0)
        self.assertEqual(self.storage.put_json.call_count, 2)

    def test_the_judge_model_is_used_for_scoring(self) -> None:
        seen: list[dict] = []

        def capture(**kwargs):
            seen.append(kwargs)
            return ragas_metrics.Outcome(scores={"faithfulness": 1.0})

        with mock.patch.object(ragas_metrics, "score_generation", capture):
            ai_assistant_eval.run_evaluation({"runId": "aieval_test"})
        self.assertTrue(seen)
        self.assertEqual(seen[0]["model"], "judge")

    def test_a_missing_run_is_reported(self) -> None:
        self.repo.get_eval_run = lambda user_id, run_id: None
        with mock.patch.object(ai_assistant_eval, "ai_assistant_repo", self.repo):
            result = ai_assistant_eval.run_evaluation({"runId": "missing"})
        self.assertFalse(result["ok"])


class TransportTests(unittest.TestCase):
    def test_the_local_bridge_is_called_at_internal_invoke(self) -> None:
        seen: list[str] = []

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return b'{"ok": true, "answer": "x"}'

        def fake_urlopen(request, timeout=None):
            seen.append(request.full_url)
            return FakeResponse()

        with (
            mock.patch.object(config, "ai_assistant_url", lambda: "http://ai-assistant:8091"),
            mock.patch.object(ai_assistant_eval.urllib.request, "urlopen", fake_urlopen),
        ):
            result = ai_assistant_eval._turn("q", [])
        self.assertTrue(result["ok"])
        self.assertEqual(seen, ["http://ai-assistant:8091/internal/invoke"])

    def test_a_stale_bridge_404_explains_the_rebuild(self) -> None:
        import urllib.error

        def boom(request, timeout=None):
            raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)

        with (
            mock.patch.object(config, "ai_assistant_url", lambda: "http://ai-assistant:8091"),
            mock.patch.object(ai_assistant_eval.urllib.request, "urlopen", boom),
        ):
            with self.assertRaises(ai_assistant_eval.EvalError) as raised:
                ai_assistant_eval._turn("q", [])
        self.assertIn("make floci-reload", str(raised.exception))


class WarningTests(unittest.TestCase):
    def test_no_warning_when_a_ragas_metric_landed(self) -> None:
        rows = [{"status": "ok", "metrics": {"faithfulness": 0.9, "route_accuracy": 1.0}}]
        self.assertEqual(ai_assistant_eval._ragas_warning(rows), "")

    def test_warning_names_the_judge_and_first_error(self) -> None:
        rows = [
            {
                "status": "ok",
                "metrics": {"route_accuracy": 1.0},
                "metricErrors": {
                    "faithfulness": "ValidationException: model id is not invocable"
                },
            }
        ]
        warning = ai_assistant_eval._ragas_warning(rows)
        self.assertIn("judge model", warning)
        self.assertIn("ValidationException", warning)

    def test_no_rows_no_warning(self) -> None:
        self.assertEqual(ai_assistant_eval._ragas_warning([]), "")

    def test_no_warning_when_every_turn_failed(self) -> None:
        """A dead assistant is the headline; blaming the judge would mislead."""
        rows = [{"status": "error", "metrics": {}, "metricErrors": {}}]
        self.assertEqual(ai_assistant_eval._ragas_warning(rows), "")


class AggregationTests(unittest.TestCase):
    def test_decimal_metrics_are_averaged(self) -> None:
        """Case rows come back from DynamoDB as Decimal, not float."""
        from decimal import Decimal

        from src.evals import metrics as metrics_lib

        aggregate = metrics_lib.aggregate_metrics(
            [
                {"faithfulness": Decimal("0.5"), "answer_relevance": Decimal("1")},
                {"faithfulness": Decimal("1.0")},
            ]
        )
        self.assertEqual(aggregate["faithfulness"], 0.75)
        self.assertEqual(aggregate["faithfulness_cases"], 2)
        self.assertEqual(aggregate["answer_relevance"], 1.0)
        self.assertEqual(aggregate["answer_relevance_cases"], 1)


if __name__ == "__main__":
    unittest.main()
