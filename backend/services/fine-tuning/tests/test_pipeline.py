"""Fine-tuning pipeline: the training job spec and the budgeted plan.

These are the two places where a mistake costs real money — a wrong instance or
an unbounded ``MaxRuntimeInSeconds``, and a budget that lets an upload decide how
long a GPU runs.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

_SERVICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_SERVICE))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "packages"))

import handler as lambda_handler_module  # noqa: E402
from core import tuning as tuning_core  # noqa: E402
from src import steps  # noqa: E402


def _item(**overrides):
    item = {
        "tuneId": "tune_abc",
        "userId": "u_1",
        "family": "qwen",
        "baseId": "qwen3-4b",
        "baseRevision": "abc123",
        "preset": "standard",
        "epochs": 1,
        "dataset": {"tokens": 900_000, "bytes": 3_600_000},
        "estimate": {"steps": 28, "minutes": 15.0, "spot": True},
    }
    item.update(overrides)
    return item


class TrainSpecTests(unittest.TestCase):
    def setUp(self) -> None:
        self.spec = steps.build_train_spec(
            _item(),
            image_uri="123.dkr.ecr.ap-south-1.amazonaws.com/train:latest",
            role_arn="arn:aws:iam::123:role/sagemaker",
            bucket_name="get1agent-test",
        )

    def test_job_name_is_deterministic_so_a_retry_cannot_double_spend(self):
        self.assertEqual(self.spec["TrainingJobName"], "tune-tune_abc")

    def test_runtime_is_capped(self):
        stopping = self.spec["StoppingCondition"]
        self.assertEqual(stopping["MaxRuntimeInSeconds"], 60 * 60)
        self.assertGreater(stopping["MaxWaitTimeInSeconds"], stopping["MaxRuntimeInSeconds"])

    def test_spot_runs_checkpoint_to_s3(self):
        self.assertTrue(self.spec["EnableManagedSpotTraining"])
        self.assertIn("checkpoints", self.spec["CheckpointConfig"]["S3Uri"])

    def test_on_demand_run_has_no_checkpoint_config(self):
        spec = steps.build_train_spec(
            _item(),
            image_uri="img",
            role_arn="role",
            bucket_name="b",
            spot=False,
        )
        self.assertFalse(spec["EnableManagedSpotTraining"])
        self.assertNotIn("CheckpointConfig", spec)

    def test_hyperparameters_carry_the_fixed_lora_config(self):
        params = self.spec["HyperParameters"]
        self.assertEqual(params["lora_r"], "16")
        self.assertEqual(params["max_steps"], "28")
        self.assertEqual(params["seq_len"], str(tuning_core.SEQ_LEN))
        self.assertEqual(params["model_id"], "Qwen/Qwen3-4B-Instruct-2507")

    def test_everything_is_scoped_to_the_users_prefix(self):
        self.assertIn("/tuning/u_1/tune_abc/", self.spec["OutputDataConfig"]["S3OutputPath"])
        self.assertIn(
            "tuning/u_1/tune_abc/dataset/train.jsonl",
            self.spec["HyperParameters"]["train_s3"],
        )

    def test_quality_tier_uses_the_bigger_instance(self):
        spec = steps.build_train_spec(
            _item(baseId="qwen3-8b"),
            image_uri="img",
            role_arn="role",
            bucket_name="b",
        )
        self.assertEqual(spec["ResourceConfig"]["InstanceType"], "ml.g5.2xlarge")


class PlanTests(unittest.TestCase):
    def test_upload_size_cannot_extend_the_run(self):
        limits = tuning_core.merge_limits()
        quick = tuning_core.PRESETS["quick"]["tokens"]
        small = steps.plan_dataset(200_000, "quick", limits)
        huge = steps.plan_dataset(40_000_000, "quick", limits)
        # A bigger upload never buys a longer run — it is capped at the budget.
        self.assertEqual(small["acceptedTokens"], 200_000)
        self.assertEqual(huge["acceptedTokens"], quick)
        self.assertGreater(huge["droppedTokens"], 0)
        # And a bigger preset is what buys time.
        self.assertGreater(
            steps.plan_dataset(40_000_000, "thorough", limits)["acceptedTokens"],
            huge["acceptedTokens"],
        )

    def test_a_tiny_document_is_refused_before_any_gpu_is_used(self):
        plan = steps.plan_dataset(500, "quick", tuning_core.merge_limits())
        self.assertTrue(plan["tooSmall"])

    def test_pair_cap_comes_from_the_admin_limits(self):
        limits = tuning_core.merge_limits(platform={"maxPairs": 150})
        self.assertEqual(limits["maxPairs"], 150)


class CoolDownTests(unittest.TestCase):
    def test_expired_window_cools(self):
        self.assertTrue(
            steps.should_cool({"warm": True, "warmUntil": "2020-01-01T00:00:00+00:00"},
                              "2026-12-12T00:00:00+00:00")
        )

    def test_live_window_stays_warm(self):
        self.assertFalse(
            steps.should_cool({"warm": True, "warmUntil": "2030-01-01T00:00:00+00:00"},
                              "2026-12-12T00:00:00+00:00")
        )

    def test_cold_family_is_not_cooled_again(self):
        self.assertFalse(steps.should_cool({"warm": False, "warmUntil": None}, "2026-12-12"))


class ServeTests(unittest.TestCase):
    def test_set_base_copies_uses_desired_runtime_config(self):
        from src import serve

        calls = []

        class _Client:
            def update_inference_component_runtime_config(self, **kwargs):
                calls.append(kwargs)

        with mock.patch.object(serve, "_client", return_value=_Client()):
            serve.set_base_copies("qwen", 1)
        self.assertEqual(
            calls,
            [
                {
                    "InferenceComponentName": "qwen-base",
                    "DesiredRuntimeConfig": {"CopyCount": 1},
                }
            ],
        )

    def test_wait_ready_requires_in_service_and_copies(self):
        from src import serve

        states = [
            {"InferenceComponentStatus": "InService", "RuntimeConfig": {"CurrentCopyCount": 0}},
            {"InferenceComponentStatus": "InService", "RuntimeConfig": {"CurrentCopyCount": 1}},
        ]

        class _Client:
            def describe_inference_component(self, **_kwargs):
                return states.pop(0)

        with mock.patch.object(serve, "_client", return_value=_Client()):
            serve.wait_ready("qwen-base", min_copies=1, timeout_seconds=5, poll_seconds=0)

    def test_huggingface_token_is_passed_to_training_environment(self):
        with mock.patch.dict("os.environ", {"TUNING_HF_TOKEN": "hf_test"}, clear=False):
            spec = steps.build_train_spec(
                _item(),
                image_uri="img",
                role_arn="role",
                bucket_name="b",
            )
        self.assertEqual(spec["Environment"], {"HF_TOKEN": "hf_test"})


class CompareTests(unittest.TestCase):
    def test_compare_in_fake_mode_returns_both_sides(self):
        with mock.patch.dict("os.environ", {"TUNING_MODE": "fake"}):
            with mock.patch.object(
                steps, "_require", return_value={
                    "tuneId": "tune_abc",
                    "userId": "u_1",
                    "name": "Voice",
                    "status": "ready",
                    "family": "qwen",
                    "baseId": "qwen3-4b",
                }
            ):
                result = steps.compare(
                    {"userId": "u_1", "tuneId": "tune_abc", "question": "Hello?"}
                )
        self.assertTrue(result["ok"])
        self.assertIn("base", result)
        self.assertIn("tuned", result)
        self.assertEqual(result["baseLabel"], "Qwen3 4B Instruct")

    def test_compare_refuses_unfinished_tune(self):
        with mock.patch.object(
            steps, "_require", return_value={
                "tuneId": "tune_abc",
                "userId": "u_1",
                "status": "training",
            }
        ):
            result = steps.compare(
                {"userId": "u_1", "tuneId": "tune_abc", "question": "Hello?"}
            )
        self.assertFalse(result["ok"])

    def test_set_copies_fake_returns_ok(self):
        with mock.patch.dict("os.environ", {"TUNING_MODE": "fake"}):
            result = steps.set_copies({"family": "qwen", "copies": 0})
        self.assertEqual(result, {"ok": True, "family": "qwen", "copies": 0, "fake": True})


class HandlerTests(unittest.TestCase):
    def test_unknown_action_lists_the_known_ones(self):
        response = lambda_handler_module.lambda_handler({"action": "nope"}, None)
        self.assertFalse(response["ok"])
        self.assertIn("prepare", response["actions"])
        self.assertIn("reconcile", response["actions"])

    def test_missing_ids_raise_before_touching_aws(self):
        with self.assertRaises(ValueError):
            steps.prepare({"action": "prepare"})


class DatasetSelectionTests(unittest.TestCase):
    """Prepare's dedupe + subsample is what keeps a run time-bounded."""

    def test_repeated_boilerplate_collapses_to_one_example(self):
        from src import prepare

        header = "Acme Corp — Internal Handbook — Confidential. " * 6
        body = " ".join(f"Sentence number {index} explains the policy in detail." for index in range(40))
        text = "\n\n".join(f"{header}\n{body}" for _ in range(8))
        chunks = prepare.select_chunks(text, tokens_budget=50_000)
        self.assertLess(len(chunks), 8)

    def test_budget_caps_the_selection(self):
        from src import prepare

        text = "\n\n".join(
            " ".join(f"Word{index}_{line} is ordinary prose about the topic." for index in range(60))
            for line in range(200)
        )
        small = prepare.select_chunks(text, tokens_budget=1_000)
        large = prepare.select_chunks(text, tokens_budget=20_000)
        self.assertLessEqual(len(small), len(large))
        self.assertLess(len("".join(small)), len("".join(large)) + 1)

    def test_low_information_chunks_are_dropped(self):
        from src import prepare

        noise = "| 1 | 2 | 3 |\n" * 40
        prose = "This policy explains how expenses are approved and reimbursed. " * 10
        chunks = prepare.select_chunks(f"{noise}\n\n{prose}", tokens_budget=10_000)
        self.assertTrue(all(len(chunk) >= 200 for chunk in chunks))


class MetricTests(unittest.TestCase):
    def test_token_f1_bounds(self):
        from src import evaluate

        self.assertEqual(evaluate.token_f1("a b c", "a b c"), 1.0)
        self.assertEqual(evaluate.token_f1("x y", "a b"), 0.0)
        self.assertGreater(evaluate.token_f1("a b", "a b c"), 0.7)

    def test_format_adherence_tracks_the_reference_shape(self):
        from src import evaluate

        self.assertEqual(evaluate.format_adherence('{"a": 1}', '{"a": 2}'), 1.0)
        self.assertEqual(evaluate.format_adherence("not json", '{"a": 2}'), 0.0)
        self.assertEqual(evaluate.format_adherence("- one", "- two"), 1.0)

    def test_tool_call_metric_flags_a_lost_tool_call(self):
        from src import evaluate

        self.assertEqual(evaluate.tool_call_ok('{"tool": "search"}', True), 1.0)
        self.assertEqual(evaluate.tool_call_ok("just prose", True), 0.0)
        self.assertEqual(evaluate.tool_call_ok("just prose", False), 1.0)


if __name__ == "__main__":
    unittest.main()
