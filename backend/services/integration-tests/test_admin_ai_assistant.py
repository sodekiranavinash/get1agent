"""Admin → AI Assistant routes: config round-trip, owner-scoped reads, guards."""
from __future__ import annotations

import json

from support import load_module

handler = load_module(
    "backend/services/admin/admin-console/handler.py", "admin_ai_assistant_handler"
)

ADMIN_SUB = "auth0|avitestadmin"


def _event(method: str, path: str, body=None, query=None) -> dict:
    event = {
        "rawPath": path,
        "requestContext": {
            "http": {"method": method},
            "authorizer": {
                "jwt": {
                    "claims": {
                        "sub": ADMIN_SUB,
                        "https://get1agent.com/email": "ai-assistant-admin@example.com",
                        "https://get1agent.com/roles": ["admin"],
                    }
                }
            },
        },
        "headers": {"x-active-view": "admin"},
    }
    if body is not None:
        event["body"] = json.dumps(body)
    if query:
        event["rawQueryString"] = "&".join(f"{k}={v}" for k, v in query.items())
    return event


def _call(method, path, body=None, query=None, expect=200):
    response = handler.lambda_handler(_event(method, path, body, query), None)
    assert response["statusCode"] == expect, (method, path, response["statusCode"], response["body"])
    return json.loads(response["body"])


def test_get_config_returns_settings_and_models():
    data = _call("GET", "/v1/admin/ai-assistant")
    assert data["settings"]["enabled"] is True
    assert data["settings"]["model"]
    assert any(choice["id"] == "zai.glm-4.7-flash" for choice in data["modelChoices"])
    assert "enabled" in data["editable"]
    assert "guestPerHour" in data["editable"]


def test_post_updates_config_and_stamps_the_actor():
    data = _call("POST", "/v1/admin/ai-assistant", {"enabled": False, "guestPerHour": 3})
    assert data["settings"]["enabled"] is False
    assert data["settings"]["guestPerHour"] == 3
    assert data["updatedBy"] == "ai-assistant-admin@example.com"

    config = _call("GET", "/v1/admin/ai-assistant")
    assert config["settings"]["enabled"] is False

    # Restore, so the other tests are not affected by the kill switch.
    _call("POST", "/v1/admin/ai-assistant", {"enabled": True, "guestPerHour": 6})


def test_post_rejects_unknown_fields():
    _call("POST", "/v1/admin/ai-assistant", {"nope": 1}, expect=400)
    _call("POST", "/v1/admin/ai-assistant", {}, expect=400)


def test_owner_scoped_reads_explain_themselves_without_a_user():
    for path in ("/v1/admin/ai-assistant/feedback", "/v1/admin/ai-assistant/traces", "/v1/admin/ai-assistant/conversations"):
        data = _call("GET", path)
        assert data["items"] == []
        assert "userId" in data["note"]

    with_user = _call("GET", "/v1/admin/ai-assistant/feedback", query={"userId": "u_7k3f9qz2mpx8n4rq"})
    assert with_user["userId"] == "u_7k3f9qz2mpx8n4rq"
    assert with_user["items"] == []


def test_trace_and_conversation_lookups_are_validated():
    _call("GET", "/v1/admin/ai-assistant/traces/u_x/t_missing", expect=404)
    _call("GET", "/v1/admin/ai-assistant/conversations/u_x/c_missing", expect=404)


def test_knowledge_reports_the_corpus_scope():
    data = _call("GET", "/v1/admin/ai-assistant/knowledge")
    assert data["scope"] == "platform"
    assert data["kbId"]
    assert "rebuildCommand" in data
    assert isinstance(data["statuses"], dict)


def test_unknown_subroute_is_404_and_bad_method_is_405():
    _call("GET", "/v1/admin/ai-assistant/nonsense", expect=404)
    _call("DELETE", "/v1/admin/ai-assistant", expect=405)


def test_feedback_filters_ride_in_the_query_string():
    """`?value=up` must reach the repository — it is a query param, not a body."""
    from data.repositories import ai_assistant as ai_assistant_repo

    user_id = "u_avifeedback00000001"
    ai_assistant_repo.upsert_feedback(user_id, "avirun_up", value="up", question="how do I add a KB?")
    ai_assistant_repo.upsert_feedback(user_id, "avirun_down", value="down", question="that was wrong")

    only_up = _call("GET", "/v1/admin/ai-assistant/feedback", query={"userId": user_id, "value": "up"})
    assert [item["runId"] for item in only_up["items"]] == ["avirun_up"]

    everything = _call("GET", "/v1/admin/ai-assistant/feedback", query={"userId": user_id})
    assert {item["runId"] for item in everything["items"]} == {"avirun_up", "avirun_down"}


def test_evaluations_are_platform_scoped(monkeypatch):
    """Runs belong to the platform scope, not to whoever started them."""
    monkeypatch.delenv("AI_ASSISTANT_SCOPE", raising=False)
    data = _call("GET", "/v1/admin/ai-assistant/evaluations")
    assert data["owner"] == "platform"
    assert isinstance(data["items"], list)


def test_starting_an_evaluation_without_a_worker_fails_visibly(monkeypatch):
    monkeypatch.delenv("USER_API_FUNCTION", raising=False)
    monkeypatch.delenv("EVAL_FUNCTION", raising=False)

    data = _call("POST", "/v1/admin/ai-assistant/evaluations", {}, expect=503)
    run_id = data["runId"]
    detail = _call("GET", f"/v1/admin/ai-assistant/evaluations/{run_id}")
    assert detail["run"]["status"] == "failed"
    assert "USER_API_FUNCTION" in detail["run"]["error"]
    assert detail["cases"] == []

    _call("DELETE", f"/v1/admin/ai-assistant/evaluations/{run_id}")
    _call("GET", f"/v1/admin/ai-assistant/evaluations/{run_id}", expect=404)


def test_starting_an_evaluation_invokes_the_worker_once(monkeypatch):
    import boto3

    invokes: list[dict] = []

    class FakeLambda:
        def invoke(self, **kwargs):
            invokes.append(kwargs)
            return {"StatusCode": 202}

    monkeypatch.setenv("USER_API_FUNCTION", "get1agent-prod-user-api")
    monkeypatch.setattr(boto3, "client", lambda *args, **kwargs: FakeLambda())

    run = _call("POST", "/v1/admin/ai-assistant/evaluations", {}, expect=202)["run"]
    assert run["status"] == "queued"
    assert run["startedBy"] == "ai-assistant-admin@example.com"
    assert len(invokes) == 1
    payload = json.loads(invokes[0]["Payload"])
    assert payload["__userApiAsync"] == "ai-assistant.eval"
    assert payload["runId"] == run["runId"]
    assert payload["userId"] == "platform"
    assert invokes[0]["InvocationType"] == "Event"

    # One run in flight: a second start is refused rather than measuring twice.
    _call("POST", "/v1/admin/ai-assistant/evaluations", {}, expect=409)

    listed = _call("GET", "/v1/admin/ai-assistant/evaluations")
    assert any(item["runId"] == run["runId"] for item in listed["items"])

    # A run that is still working must not be deleted out from under its batch.
    _call("DELETE", f"/v1/admin/ai-assistant/evaluations/{run['runId']}", expect=409)

    from data.repositories import ai_assistant as ai_assistant_repo

    ai_assistant_repo.update_eval_run("platform", run["runId"], status="completed")
    _call("DELETE", f"/v1/admin/ai-assistant/evaluations/{run['runId']}")
    _call("GET", f"/v1/admin/ai-assistant/evaluations/{run['runId']}", expect=404)


def test_evaluation_case_artifact_missing_is_404():
    _call(
        "GET",
        "/v1/admin/ai-assistant/evaluations/aieval_missing/cases/ans-001",
        expect=404,
    )


def test_eval_run_repository_round_trip():
    """The real keys/expressions the worker uses: update, list, cascade delete."""
    from data.repositories import ai_assistant as ai_assistant_repo

    owner = "platform"
    created = ai_assistant_repo.put_eval_run(
        owner, "aieval_repo", {"status": "queued", "caseCount": 2, "metrics": {}}
    )
    assert created["runId"] == "aieval_repo"

    updated = ai_assistant_repo.update_eval_run(
        owner,
        "aieval_repo",
        status="completed",
        completedCount=2,
        metrics={"faithfulness": 0.75},
    )
    assert updated["status"] == "completed"
    assert float(updated["metrics"]["faithfulness"]) == 0.75

    ai_assistant_repo.put_eval_case(
        owner, "aieval_repo", "ans-001", {"status": "ok", "metrics": {"faithfulness": 1.0}}
    )
    ai_assistant_repo.put_eval_case(
        owner, "aieval_repo", "ans-002", {"status": "ok", "metrics": {"faithfulness": 0.5}}
    )
    cases = ai_assistant_repo.list_eval_cases(owner, "aieval_repo")
    assert [case["caseId"] for case in cases] == ["ans-001", "ans-002"]

    runs, _ = ai_assistant_repo.list_eval_runs(owner)
    assert "aieval_repo" in [run["runId"] for run in runs]

    ai_assistant_repo.delete_eval_run(owner, "aieval_repo")
    assert ai_assistant_repo.get_eval_run(owner, "aieval_repo") is None
    assert ai_assistant_repo.list_eval_cases(owner, "aieval_repo") == []
