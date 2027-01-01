"""Fine-tuning: limits resolution, the training estimate, and the tune lifecycle.

Covers the two things that are easy to get wrong and expensive in production:

* **limits precedence** — code default < platform default (admin, all users) <
  per-user override (admin, one account), resolved per request;
* **the training budget** — time is bounded by tokens/steps, so a large upload
  can never turn into an unbounded GPU bill.
"""

from __future__ import annotations

import json

from core import tuning as tuning_core
from data.repositories import tuning as tuning_repo
from data.repositories.users import upsert_user
from support import load_module, patch_lambda_storage

user_api = load_module(
    "backend/services/apis/user-api/handler.py", "user_api_fine_tuning_handler"
)

CLAIMS = {
    "sub": "auth0|tuning-user",
    "https://get1agent.com/email": "tuning@example.com",
    "https://get1agent.com/name": "Tuning",
}


def _event(method: str, path: str, body=None) -> dict:
    event = {
        "rawPath": path,
        "requestContext": {
            "http": {"method": method},
            "authorizer": {"jwt": {"claims": dict(CLAIMS)}},
        },
        "headers": {"x-active-view": "user"},
    }
    if body is not None:
        event["body"] = json.dumps(body)
    return event


def _call(method: str, path: str, body=None, expect: int = 200) -> dict:
    response = user_api.lambda_handler(_event(method, path, body), None)
    assert response["statusCode"] == expect, (path, response["statusCode"], response["body"])
    return json.loads(response["body"])


def _sub() -> str:
    return upsert_user(CLAIMS)["userId"]


# --- limits -----------------------------------------------------------------


def test_limits_precedence_code_then_platform_then_user():
    tuning_repo.set_platform_limits({"maxTrainingsPerMonth": 7}, updated_by="admin")
    sub = "u_precedence"

    effective = tuning_repo.effective_limits(sub)
    assert effective["maxTrainingsPerMonth"] == 7  # platform beats the code default
    assert effective["overrides"] == []

    tuning_repo.set_user_limits(sub, {"maxTrainingsPerMonth": 2}, updated_by="admin")
    effective = tuning_repo.effective_limits(sub)
    assert effective["maxTrainingsPerMonth"] == 2  # the user beats the platform
    assert "maxTrainingsPerMonth" in effective["overrides"]

    # Clearing the override falls back to the platform default, not the code one.
    tuning_repo.set_user_limits(sub, {"maxTrainingsPerMonth": None}, updated_by="admin")
    assert tuning_repo.effective_limits(sub)["maxTrainingsPerMonth"] == 7
    assert tuning_repo.get_user_overrides(sub) == {}


def test_platform_limits_can_be_reset_to_the_code_defaults():
    tuning_repo.set_platform_limits({"maxActiveAdapters": 9}, updated_by="admin")
    assert tuning_repo.get_platform_limits(fresh=True)["maxActiveAdapters"] == 9
    tuning_repo.reset_platform_limits(updated_by="admin")
    assert "maxActiveAdapters" not in tuning_repo.get_platform_limits(fresh=True)
    assert (
        tuning_repo.effective_limits("u_reset")["maxActiveAdapters"]
        == tuning_core.DEFAULT_LIMITS["maxActiveAdapters"]
    )


def test_limit_validation_rejects_out_of_bounds_values():
    assert tuning_core.validate_limit("maxTrainingsPerMonth", 5) == 5
    for bad in (0, 10_000, "not a number", None):
        try:
            tuning_core.validate_limit("maxTrainingsPerMonth", bad)
        except ValueError:
            continue
        raise AssertionError(f"{bad!r} should have been rejected")


# --- the time budget --------------------------------------------------------


def test_estimate_is_bounded_by_the_preset_not_by_the_upload():
    """A 40 MB corpus still estimates a Quick run, not a longer one."""
    estimate = tuning_core.estimate_train(
        tokens=40_000_000, preset="quick", base_id="qwen3-4b"
    )
    # Prepare subsamples to the preset budget, so the accepted tokens are capped.
    assert estimate["tokens"] == tuning_core.PRESETS["quick"]["tokens"]
    assert estimate["droppedTokens"] > 0
    assert estimate["steps"] <= tuning_core.PRESETS["quick"]["steps"]
    assert estimate["minutes"] <= 20
    # The overhead floor is real: provisioning is not free.
    assert estimate["minutes"] >= tuning_core.OVERHEAD_MINUTES


def test_estimate_scales_steps_with_data_under_the_cap():
    small = tuning_core.estimate_train(tokens=100_000, preset="standard")
    large = tuning_core.estimate_train(tokens=900_000, preset="standard")
    assert small["steps"] < large["steps"] <= tuning_core.PRESETS["standard"]["steps"]


def test_spot_presets_are_cheaper_but_quick_is_on_demand():
    quick = tuning_core.estimate_train(tokens=400_000, preset="quick")
    standard = tuning_core.estimate_train(tokens=400_000, preset="standard")
    assert quick["spot"] is False  # predictable start for the short preset
    assert standard["spot"] is True


def test_preset_downgrades_when_the_allowance_is_smaller():
    limits = {"maxTrainTokens": 300_000, "maxTrainSteps": 200}
    assert tuning_core.clamp_preset("thorough", limits) == "quick"
    assert tuning_core.clamp_preset("standard", limits) == "quick"


# --- repository lifecycle ---------------------------------------------------


def _make_tune(sub: str, tune_id: str = "tune_abc") -> dict:
    return tuning_repo.create_tune(
        sub,
        tune_id=tune_id,
        name="Voice",
        base_id="qwen3-4b",
        family="qwen",
        tier="small",
        preset="quick",
        epochs=1,
        dataset={"s3Key": f"tuning/{sub}/{tune_id}/dataset/raw/a.pdf", "bytes": 2048},
        estimate={"steps": 10, "minutes": 10.0, "credits": 20},
    )


def test_tune_lifecycle_and_event_timeline():
    sub = _sub()
    item = _make_tune(sub, "tune_life")
    assert item["status"] == "queued" and item["stage"] == "queued"

    tuning_repo.set_status(sub, "tune_life", "training", stage="training")
    tuning_repo.append_event(sub, "tune_life", message="Training started")

    fetched = tuning_repo.get_tune(sub, "tune_life")
    assert fetched is not None and fetched["status"] == "training"
    assert [event["message"] for event in tuning_repo.list_events(sub, "tune_life")] == [
        "Training started"
    ]

    # A soft delete removes it from the list without destroying the row.
    tuning_repo.delete_tune(sub, "tune_life")
    assert tuning_repo.get_tune(sub, "tune_life") is None
    assert tuning_repo.list_tunes(sub) == []


def test_usage_counters_are_month_and_day_scoped():
    sub = "u_usage"
    assert tuning_repo.get_usage(sub)["trainingsThisMonth"] == 0
    tuning_repo.bump_usage(sub, trainings=1, warm_minutes=30, tuned_tokens=500, requests=3)
    tuning_repo.bump_usage(sub, trainings=1)
    usage = tuning_repo.get_usage(sub)
    assert usage["trainingsThisMonth"] == 2
    assert usage["warmMinutesThisMonth"] == 30
    assert usage["tunedTokensThisMonth"] == 500
    assert usage["requestsToday"] == 3


def test_warm_state_is_per_family_and_has_a_session_cap():
    state = tuning_repo.warm_up("qwen", minutes=30, session_cap=60, user_id="u_warm")
    assert state["warm"] is True and state["copies"] == 1
    assert state["warmMinutesMonth"] == 30

    # A second warm-up inside the session bills only what it extends by.
    tuned = tuning_repo.warm_up("qwen", minutes=30, session_cap=60, user_id="u_warm")
    assert tuned["warm"] is True
    assert tuned["warmMinutesMonth"] == 60

    cooled = tuning_repo.cool("qwen")
    assert cooled["warm"] is False and cooled["copies"] == 0


# --- user API routes --------------------------------------------------------


def test_overview_reports_limits_usage_and_warmth_in_one_read():
    sub = _sub()
    payload = _call("GET", "/v1/fine-tuning")
    assert payload["usage"]["trainingsThisMonth"] == 0
    assert payload["limits"]["maxTrainingsPerMonth"] >= 1
    assert len(payload["bases"]) >= 3
    assert {preset["id"] for preset in payload["presets"]} == {"quick", "standard", "thorough"}
    assert "qwen" in payload["warm"]
    assert sub  # the caller was resolved


def test_create_job_enforces_the_monthly_limit_and_returns_a_tune(
    fake_storage, monkeypatch
):
    patch_lambda_storage(monkeypatch, user_api, fake_storage)
    _sub()
    tuning_repo.set_platform_limits({"maxTrainingsPerMonth": 1}, updated_by="admin")

    presign = _call(
        "POST",
        "/v1/fine-tuning/datasets/presign",
        {"fileName": "voice.pdf", "contentType": "application/pdf", "sizeBytes": 4096},
        expect=201,
    )
    created = _call(
        "POST",
        "/v1/fine-tuning/jobs",
        {
            "name": "Voice",
            "baseId": "qwen3-4b",
            "preset": "quick",
            "epochs": 1,
            "key": presign["key"],
            "fileName": "voice.pdf",
            "sizeBytes": 4096,
        },
        expect=201,
    )
    assert created["status"] in {"preparing", "queued"}
    assert created["estimate"]["steps"] > 0

    listed = _call("GET", "/v1/fine-tuning/jobs")["jobs"]
    assert len(listed) == 1

    # The second run is refused before any GPU is touched.
    presign2 = _call(
        "POST",
        "/v1/fine-tuning/datasets/presign",
        {"fileName": "b.pdf", "contentType": "application/pdf", "sizeBytes": 1024},
        expect=201,
    )
    _call(
        "POST",
        "/v1/fine-tuning/jobs",
        {
            "name": "Second",
            "baseId": "qwen3-4b",
            "preset": "quick",
            "key": presign2["key"],
            "fileName": "b.pdf",
            "sizeBytes": 1024,
        },
        expect=429,
    )


def test_warm_route_respects_the_monthly_allowance():
    _sub()
    tuning_repo.set_platform_limits({"maxWarmMinutesPerMonth": 10}, updated_by="admin")

    first = _call("POST", "/v1/fine-tuning/warm", {"family": "qwen", "minutes": 10})
    assert first["warm"]["warm"] is True
    assert first["billedMinutes"] == 10

    # The allowance is spent, so the next warm-up is refused rather than billed.
    _call("POST", "/v1/fine-tuning/warm", {"family": "llama", "minutes": 10}, expect=429)

    cooled = _call("POST", "/v1/fine-tuning/warm", {"family": "qwen", "action": "cool"})
    assert cooled["warm"]["copies"] == 0


def test_estimate_route_clamps_to_the_users_allowance():
    _sub()
    tuning_repo.set_platform_limits({"maxTrainTokens": 300_000, "maxTrainSteps": 200}, updated_by="admin")
    payload = _call(
        "POST",
        "/v1/fine-tuning/estimate",
        {"baseId": "qwen3-4b", "preset": "thorough", "sizeBytes": 8 * 1024 * 1024},
    )
    assert payload["preset"] == "quick"
    assert payload["steps"] <= 200
    assert payload["minutes"] <= 20


# --- tuned models in agents + workflows -------------------------------------


def _ready_tune(sub: str, tune_id: str) -> str:
    if tuning_repo.get_tune(sub, tune_id) is None:
        _make_tune(sub, tune_id)
    tuning_repo.set_status(sub, tune_id, "ready")
    return f"tuned:{tune_id}"


def _agent_payload(name: str, model: str) -> dict:
    return {
        "name": name,
        "description": "A tuned agent.",
        "config": {
            "version": 2,
            "prompt": "You answer in the voice you were trained on.",
            "model": model,
            "reasoning": "medium",
            "outputFormat": "markdown",
            "input": {"query": "", "fileIds": []},
            "output": {"format": "markdown", "instructions": ""},
            "knowledgeBaseIds": [],
            "skillIds": [],
            "servers": [],
            "graph": {
                "nodes": [
                    {"id": "agent-1", "type": "agent", "position": {"x": 0, "y": 0}, "data": {}},
                ],
                "edges": [],
            },
        },
    }


def _workflow_payload(agent_id: str, member_model: str, host_model: str = "nvidia.nemotron-nano-3-30b") -> dict:
    return {
        "name": "tuned-workflow",
        "description": "A workflow with a tuned member.",
        "config": {
            "version": 1,
            "mode": "graph",
            "input": {"query": "Hello", "prompt": "Coordinate the team.", "model": host_model},
            "output": {"format": "markdown", "instructions": ""},
            "nodes": [
                {
                    "id": "input",
                    "type": "input",
                    "position": {"x": 0, "y": 0},
                    "data": {"query": "Hello", "prompt": "Coordinate the team.", "model": host_model},
                },
                {
                    "id": "member",
                    "type": "agent",
                    "position": {"x": 1, "y": 0},
                    "data": {
                        "agentId": agent_id,
                        "agentName": "member",
                        "overrides": {"model": member_model},
                    },
                },
                {
                    "id": "output",
                    "type": "output",
                    "position": {"x": 2, "y": 0},
                    "data": {"format": "markdown", "instructions": ""},
                },
            ],
            "edges": [
                {"id": "e1", "source": "input", "target": "member"},
                {"id": "e2", "source": "member", "target": "output"},
            ],
        },
    }


def test_ready_tuned_model_can_be_saved_on_an_agent_and_a_workflow_member():
    sub = _sub()
    model = _ready_tune(sub, "tune_agent_ready")

    agent = _call(
        "POST", "/v1/agents", _agent_payload("tuned-agent", model), expect=201
    )
    assert agent["model"] == model

    workflow = _call(
        "POST", "/v1/workflows", _workflow_payload(agent["id"], model), expect=201
    )
    detail = _call("GET", f"/v1/workflows/{workflow['id']}")
    member = next(
        node for node in detail["config"]["nodes"] if node["id"] == "member"
    )
    assert member["data"]["overrides"]["model"] == model


def test_unready_or_foreign_tuned_models_are_refused_on_save():
    sub = _sub()
    not_ready = "tuned:tune_agent_queued"
    if tuning_repo.get_tune(sub, "tune_agent_queued") is None:
        _make_tune(sub, "tune_agent_queued")
    _call(
        "POST", "/v1/agents", _agent_payload("unready-agent", not_ready), expect=400
    )

    foreign = _ready_tune("u_someone_else", "tune_agent_foreign")
    _call(
        "POST", "/v1/agents", _agent_payload("foreign-agent", foreign), expect=400
    )


def test_compare_route_returns_base_and_tuned_answers(monkeypatch):
    sub = _sub()
    _ready_tune(sub, "tune_compare")
    monkeypatch.setenv("FINE_TUNING_FUNCTION", "get1agent-prod-fine-tuning")

    def fake_invoke(payload):
        assert payload["action"] == "compare"
        assert payload["userId"]
        return {
            "ok": True,
            "tuneId": payload["tuneId"],
            "name": "Voice",
            "family": "qwen",
            "baseId": "qwen3-4b",
            "question": payload["question"],
            "base": {"answer": "base answer", "latencyMs": 10, "usage": {}},
            "tuned": {"answer": "tuned answer", "latencyMs": 11, "usage": {}},
        }

    monkeypatch.setattr(user_api, "_invoke_fine_tuning", fake_invoke)
    payload = _call(
        "POST",
        "/v1/fine-tuning/compare",
        {"tuneId": "tune_compare", "question": "What is the policy?"},
    )
    assert payload["base"]["answer"] == "base answer"
    assert payload["tuned"]["answer"] == "tuned answer"
    assert payload["baseLabel"] == "Qwen3 4B Instruct"


def test_compare_route_refuses_unready_tune():
    sub = _sub()
    if tuning_repo.get_tune(sub, "tune_compare_queued") is None:
        _make_tune(sub, "tune_compare_queued")
    _call(
        "POST",
        "/v1/fine-tuning/compare",
        {"tuneId": "tune_compare_queued", "question": "Hi?"},
        expect=409,
    )


def test_workflow_host_stays_a_platform_model():
    sub = _sub()
    model = _ready_tune(sub, "tune_host_ready")
    agent = _call(
        "POST", "/v1/agents", _agent_payload("host-test-agent", model), expect=201
    )
    # A tuned override is fine for the member, but the workflow host must remain
    # a platform model (the host coordinates/synthesizes and has no adapter).
    _call(
        "POST",
        "/v1/workflows",
        _workflow_payload(agent["id"], model, host_model=model),
        expect=400,
    )
