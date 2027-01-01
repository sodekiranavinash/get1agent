"""Unit tests for running an agent on one of the user's LoRA adapters."""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest import mock

_AGENTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_AGENTS))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "packages"))

from agentflow import tuning  # noqa: E402


def _ready_tune(**overrides):
    item = {
        "tuneId": "tune_abc",
        "name": "Voice",
        "status": "ready",
        "family": "qwen",
        "baseId": "qwen3-4b",
        "baseModel": "Qwen/Qwen3-4B-Instruct-2507",
        "served": {
            "endpoint": "tuned-qwen",
            "inferenceComponent": "tune-tune_abc",
            "baseInferenceComponent": "qwen-base",
        },
    }
    item.update(overrides)
    return item


class ModelIdTests(unittest.TestCase):
    def test_only_the_tuned_prefix_counts(self) -> None:
        self.assertTrue(tuning.is_tuned_model("tuned:tune_abc"))
        self.assertTrue(tuning.is_tuned_model(" TUNED:tune_abc "))
        self.assertFalse(tuning.is_tuned_model("deepseek.v3.2"))
        self.assertFalse(tuning.is_tuned_model(None))

    def test_parse_strips_the_prefix(self) -> None:
        self.assertEqual(tuning.parse_tuned_id("tuned:tune_abc"), "tune_abc")
        with self.assertRaises(tuning.TuningError):
            tuning.parse_tuned_id("tuned:")
        with self.assertRaises(tuning.TuningError):
            tuning.parse_tuned_id("gpt-4")


class ResolveTests(unittest.TestCase):
    def test_missing_tune_fails_loudly(self) -> None:
        with mock.patch.object(tuning.tuning_repo, "get_tune", return_value=None):
            with self.assertRaises(tuning.TuningError):
                tuning.resolve_tuned_model("u_1", "tuned:tune_abc")

    def test_unfinished_tune_is_refused(self) -> None:
        with mock.patch.object(
            tuning.tuning_repo, "get_tune", return_value=_ready_tune(status="training")
        ):
            with self.assertRaises(tuning.TuningError):
                tuning.resolve_tuned_model("u_1", "tuned:tune_abc")

    def test_ready_tune_returns_the_serving_target(self) -> None:
        with mock.patch.object(
            tuning.tuning_repo, "get_tune", return_value=_ready_tune()
        ):
            resolved = tuning.resolve_tuned_model("u_1", "tuned:tune_abc")
        self.assertEqual(resolved["family"], "qwen")
        self.assertEqual(resolved["endpoint"], "tuned-qwen")
        self.assertEqual(resolved["inferenceComponent"], "tune-tune_abc")
        self.assertEqual(resolved["baseComponent"], "qwen-base")
        self.assertEqual(resolved["servedModel"], "Qwen/Qwen3-4B-Instruct-2507")

    def test_ownership_is_enforced_by_the_repository_lookup(self) -> None:
        """A tune from another tenant is not found, so the run never starts."""
        with mock.patch.object(tuning.tuning_repo, "get_tune", return_value=None):
            with self.assertRaises(tuning.TuningError):
                tuning.resolve_tuned_model("u_other", "tuned:tune_abc")

    def test_serving_names_fall_back_to_the_convention(self) -> None:
        with mock.patch.object(
            tuning.tuning_repo, "get_tune", return_value=_ready_tune(served={})
        ), mock.patch.dict("os.environ", {}, clear=False):
            resolved = tuning.resolve_tuned_model("u_1", "tuned:tune_abc")
        self.assertEqual(resolved["endpoint"], "tuned-qwen")
        self.assertEqual(resolved["inferenceComponent"], "tune-tune_abc")

    def test_env_overrides_win_for_a_custom_endpoint_name(self) -> None:
        with mock.patch.dict(
            "os.environ",
            {"TUNING_ENDPOINT_QWEN": "custom-ep", "TUNING_BASE_COMPONENT_QWEN": "custom-base"},
            clear=False,
        ):
            self.assertEqual(tuning.endpoint_for("qwen"), "custom-ep")
            self.assertEqual(tuning.base_component_for("qwen"), "custom-base")

    def test_resource_prefix_namespaces_endpoints_and_components(self) -> None:
        with mock.patch.dict(
            "os.environ",
            {"TUNING_RESOURCE_PREFIX": "get1agent-prod"},
            clear=False,
        ):
            self.assertEqual(tuning.endpoint_for("qwen"), "get1agent-prod-tuned-qwen")
            self.assertEqual(tuning.base_component_for("qwen"), "get1agent-prod-qwen-base")


class EndpointUrlTests(unittest.TestCase):
    def test_route_targets_the_adapter_component(self) -> None:
        url = tuning.endpoint_url(
            {"endpoint": "tuned-qwen", "inferenceComponent": "tune-tune_abc"},
            "ap-south-1",
        )
        self.assertEqual(
            url,
            "https://runtime.sagemaker.ap-south-1.amazonaws.com"
            "/endpoints/tuned-qwen/inference-components/tune-tune_abc/openai/v1",
        )


class WarmTests(unittest.TestCase):
    def test_wait_returns_immediately_when_already_warm(self) -> None:
        state = {"warm": True, "copies": 1, "warmUntil": "2999-01-01T00:00:00+00:00"}
        with mock.patch.object(tuning.tuning_repo, "get_warm", return_value=state):
            resolved = asyncio.run(
                tuning.wait_until_warm("qwen", budget_seconds=1, poll_seconds=0.01)
            )
        self.assertEqual(resolved["copies"], 1)

    def test_wait_gives_up_on_the_budget(self) -> None:
        cold = {"warm": False, "copies": 0}
        with mock.patch.object(tuning.tuning_repo, "get_warm", return_value=cold):
            with self.assertRaises(tuning.TuningError):
                asyncio.run(
                    tuning.wait_until_warm("qwen", budget_seconds=0, poll_seconds=0.01)
                )

    def test_fake_serve_mode_skips_the_five_minute_wait(self) -> None:
        cold = {"warm": False, "copies": 0}
        with mock.patch.dict("os.environ", {"TUNING_SERVE_MODE": "fake"}, clear=False), \
             mock.patch.object(tuning.tuning_repo, "get_warm", return_value=cold):
            # No GPU exists locally, so the mock answers immediately.
            state = asyncio.run(
                tuning.wait_until_warm("qwen", budget_seconds=0, poll_seconds=0.01)
            )
        self.assertEqual(state["copies"], 0)

    def test_request_warm_marks_state_and_tolerates_aws_failure(self) -> None:
        state = {"warm": True, "copies": 1}
        with mock.patch.object(
            tuning.tuning_repo, "warm_up", return_value=state
        ) as warm_up, mock.patch.dict("sys.modules", {"boto3": None}):
            # `import boto3` inside the function raises (None in sys.modules),
            # which must be swallowed: reconcile owns the retry.
            resolved = tuning.request_warm("qwen", minutes=30)
        warm_up.assert_called_once()
        self.assertEqual(resolved, state)

    def test_request_warm_updates_component_copy_count_with_desired_runtime_config(self) -> None:
        calls: list[dict] = []

        class _Client:
            def update_inference_component_runtime_config(self, **kwargs):
                calls.append(kwargs)

        fake_boto3 = mock.Mock()
        fake_boto3.client.return_value = _Client()
        state = {"warm": True, "copies": 1}
        with mock.patch.object(
            tuning.tuning_repo, "warm_up", return_value=state
        ), mock.patch.dict(
            "sys.modules", {"boto3": fake_boto3}
        ), mock.patch.dict("os.environ", {"TUNING_SERVING_REGION": "us-east-1"}):
            tuning.request_warm("qwen", minutes=30)
        fake_boto3.client.assert_called_once_with("sagemaker", region_name="us-east-1")
        self.assertEqual(
            calls,
            [
                {
                    "InferenceComponentName": "qwen-base",
                    "DesiredRuntimeConfig": {"CopyCount": 1},
                }
            ],
        )


class UsageTests(unittest.TestCase):
    def test_tokens_are_recorded_for_visibility(self) -> None:
        with mock.patch.object(tuning.tuning_repo, "bump_usage") as bump:
            tuning.record_tuned_usage("u_1", {"inputTokens": 10, "outputTokens": 5})
        bump.assert_called_once_with("u_1", tuned_tokens=15, requests=1)

    def test_no_tokens_is_a_no_op(self) -> None:
        with mock.patch.object(tuning.tuning_repo, "bump_usage") as bump:
            tuning.record_tuned_usage("u_1", {})
            tuning.record_tuned_usage("", {"totalTokens": 99})
        bump.assert_not_called()


if __name__ == "__main__":
    unittest.main()
