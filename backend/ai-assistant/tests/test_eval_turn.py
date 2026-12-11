"""The internal eval-turn action — IAM-only, and the real turn engine.

The evaluation worker (user-api) asks the assistant for one turn per case. That
path must never be reachable from a public route: an API Gateway event always
carries ``requestContext``, and the gate keys off exactly that. These tests pin
the gate and the summary the worker receives, with the engine replaced.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

SERVICE_ROOT = Path(__file__).resolve().parents[1]
PACKAGES = SERVICE_ROOT.parent / "packages"
for extra in (str(SERVICE_ROOT), str(PACKAGES)):
    if extra not in sys.path:
        sys.path.insert(0, extra)

import handler  # noqa: E402
from src import agent as agent_module  # noqa: E402


class InternalActionGateTests(unittest.TestCase):
    def test_gateway_events_never_reach_the_internal_path(self) -> None:
        """A public request always has requestContext — even with an action in the body."""
        event = {
            "rawPath": "/v1/ai-assistant/guest",
            "requestContext": {"http": {"method": "POST"}},
            "body": '{"action": "eval-turn", "question": "q"}',
        }
        self.assertEqual(handler._internal_action(event), "")

    def test_direct_invoke_is_recognized(self) -> None:
        self.assertEqual(handler._internal_action({"action": "eval-turn"}), "eval-turn")

    def test_unknown_action_is_reported_not_served(self) -> None:
        result = handler.lambda_handler({"action": "nope"}, None)
        self.assertFalse(result["ok"])
        self.assertIn("unknown", result["error"])

    def test_missing_question_is_rejected(self) -> None:
        result = handler.lambda_handler({"action": "eval-turn"}, None)
        self.assertFalse(result["ok"])
        self.assertIn("question", result["error"])


class EvalTurnTests(unittest.TestCase):
    def _run(self, request: dict, capture_result: dict | None = None) -> dict:
        calls: dict = {}

        async def fake_run_turn(turn_request, *, verdict=None, classifier=None, capture=None):
            calls["request"] = turn_request
            if capture is not None:
                capture["contexts"] = (capture_result or {}).get("contexts") or []
                capture["linkedRoutes"] = (capture_result or {}).get("routes") or []
            yield {
                "type": "ai-assistant.intent",
                "kind": "platform",
                "intent": "limits_billing",
                "confidence": 0.9,
            }
            yield {
                "type": "tool.result",
                "toolUseId": "t1",
                "name": "search_platform_docs",
                "status": "success",
                "data": "ok",
            }
            yield {
                "type": "run.completed",
                "text": "You can upload 10 files.",
                "usage": {"totalTokens": 12},
                "sources": [{"route": "/usage"}],
                "latencyMs": 42,
                "model": "judge-model",
                "stopReason": "end_turn",
            }

        with mock.patch.object(agent_module, "run_turn", fake_run_turn):
            result = handler.lambda_handler({"action": "eval-turn", **request}, None)
        self.calls = calls
        return result

    def test_summary_carries_what_ragas_scores(self) -> None:
        result = self._run(
            {"question": "How many files can I upload?"},
            {
                "contexts": [
                    {"title": "Usage", "route": "/usage", "content": "10 files"}
                ],
                "routes": ["/usage"],
            },
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["answer"], "You can upload 10 files.")
        self.assertEqual(result["sources"], [{"route": "/usage"}])
        self.assertEqual(result["contexts"][0]["content"], "10 files")
        self.assertEqual(result["linkedRoutes"], ["/usage"])
        self.assertEqual(result["intent"]["kind"], "platform")
        self.assertEqual(result["tools"], ["search_platform_docs"])
        self.assertEqual(result["latencyMs"], 42)

    def test_turn_runs_as_an_eval_surface_non_guest(self) -> None:
        self._run({"question": "q"})
        turn_request = self.calls["request"]
        self.assertEqual(turn_request.surface, "eval")
        self.assertFalse(turn_request.is_guest)
        self.assertFalse(turn_request.allow_admin)
        self.assertTrue(turn_request.use_agent)

    def test_history_is_forwarded_for_multiturn_cases(self) -> None:
        self._run(
            {
                "question": "And the file size limit?",
                "history": [{"role": "user", "content": "How do I add documents?"}],
                "allowAdmin": True,
            }
        )
        turn_request = self.calls["request"]
        self.assertEqual(len(turn_request.history), 1)
        self.assertTrue(turn_request.allow_admin)

    def test_the_real_failure_reason_reaches_the_worker(self) -> None:
        async def fake_run_turn(turn_request, *, verdict=None, classifier=None, capture=None):
            if capture is not None:
                capture["contexts"] = []
                capture["linkedRoutes"] = []
                capture["error"] = "ClientError: Signature expired"
            yield {
                "type": "run.error",
                "message": "I hit a problem answering that. Please try again in a moment.",
            }

        with mock.patch.object(agent_module, "run_turn", fake_run_turn):
            result = handler.lambda_handler(
                {"action": "eval-turn", "question": "q"}, None
            )
        self.assertFalse(result["ok"])
        self.assertIn("Signature expired", result["error"])

    def test_a_failed_turn_is_reported_as_failed(self) -> None:
        async def fake_run_turn(turn_request, *, verdict=None, classifier=None, capture=None):
            if capture is not None:
                capture["contexts"] = []
                capture["linkedRoutes"] = []
            yield {"type": "run.error", "message": "bedrock unavailable", "retryable": True}

        with mock.patch.object(agent_module, "run_turn", fake_run_turn):
            result = handler.lambda_handler(
                {"action": "eval-turn", "question": "q"}, None
            )
        self.assertFalse(result["ok"])
        self.assertIn("bedrock unavailable", result["error"])


if __name__ == "__main__":
    unittest.main()
