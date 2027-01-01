"""Run one workflow: build the orchestrator and stream normalized frames.

Mirrors ``agentflow.run``: one OTel trace per run, one persisted conversation
turn, and the same best-effort persistence guarantees.

A graph is delegated to Strands (``Graph``); a swarm is planned and executed by
:mod:`workflow.swarm`. This module assembles the agents, forwards their events
and derives the final answer.
"""

from __future__ import annotations

import json
import os
import time
import traceback
import uuid
from typing import Any, AsyncIterator

from agentflow import tuning as tuning_runtime
from agentflow.config import load_config
from agentflow.conversations import persist_turn
from agentflow.events import accumulated_usage
from agentflow.hitl import (
    interrupt_responses,
    pending_interrupt_responses,
    question_from_interrupt,
)
from agentflow.identity import resolve_user_id
from agentflow.models import is_auto_model, resolve_model_id
from agentflow.observability import flush, run_trace, trace_identity
from agentflow.traces import build_workflow_trace, persist_trace
from data.client import now_iso
from data.repositories import quotas
from data.repositories import workflows as workflows_repo

from workflow.build import (
    HOST_SYNTH_NODE_ID,
    build_workflow,
    host_model_id,
    prepared_specs,
    workflow_needs_routing,
)
from workflow.events import normalize
from workflow.store import load_workflow
from workflow.swarm import run_planned_swarm


def _stamp(frame: dict[str, Any]) -> dict[str, Any]:
    """Stamp a recorded frame with epoch ms for the trace waterfall.

    ``_at`` is internal only: it is stripped from the frames the client sees,
    exactly as ``agentflow.run._record`` does for single-agent runs.
    """
    if not isinstance(frame, dict) or "_at" in frame:
        return frame
    return {**frame, "_at": int(time.time() * 1000)}


def _conversation_id(payload: dict[str, Any], context: Any) -> str:
    for key in ("conversationId", "sessionId"):
        value = str(payload.get(key) or "").strip()
        if value:
            return value
    return str(getattr(context, "session_id", "") or "default")


def _input_text(payload: dict[str, Any], workflow_config: dict[str, Any]) -> str:
    text = payload.get("input")
    if text is None:
        text = payload.get("prompt")
    if text is None:
        text = (workflow_config.get("input") or {}).get("query")
    return str(text or "").strip()


def _node_payload(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Shape the workflow's node metadata for the `workflow` event.

    Same shape the client's ``WorkflowRunNodeMeta`` expects: the node id is
    ``id`` (every other frame uses ``nodeId``), and role/stage tell the client
    which host is which so the two graph hosts don't read as duplicates.
    """
    return [
        {
            "id": node["nodeId"],
            "name": node.get("agentName") or node["nodeId"],
            "agentName": node.get("agentName") or node["nodeId"],
            "model": node.get("model"),
            "role": node.get("role"),
            "stage": node.get("stage"),
        }
        for node in nodes
    ]


def _sink_nodes(workflow_config: dict[str, Any]) -> list[str]:
    nodes = workflow_config.get("nodes") or []
    agent_ids = {
        str(node.get("id"))
        for node in nodes
        if isinstance(node, dict) and node.get("type") == "agent"
    }
    has_out: set[str] = set()
    for edge in workflow_config.get("edges") or []:
        source = str(edge.get("source"))
        target = str(edge.get("target"))
        if source in agent_ids and target in agent_ids:
            has_out.add(source)
    return [node_id for node_id in agent_ids if node_id not in has_out]


def _final_answer(
    mode: str,
    answer_node_id: str,
    sinks: list[str],
    text_by_node: dict[str, str],
    order: list[str],
) -> str:
    # The synthesizer owns the final answer in both modes: the graph's synth
    # node, or the swarm's synthesis pass over the planned steps.
    if text_by_node.get(answer_node_id):
        return text_by_node[answer_node_id].strip()
    if mode == "graph":
        parts = [text_by_node[node_id].strip() for node_id in sinks if text_by_node.get(node_id)]
        if parts:
            return "\n\n".join(parts)
    for node_id in reversed(order):
        if text_by_node.get(node_id):
            return text_by_node[node_id].strip()
    return ""


async def run_workflow_stream(payload: Any, context: Any) -> AsyncIterator[dict[str, Any]]:
    payload = payload if isinstance(payload, dict) else {}
    run_id = uuid.uuid4().hex

    config = None
    user_id: str | None = None
    workflow_id = ""
    workflow_name = ""
    conversation_id: str | None = None
    mode = "graph"
    answer_node_id = HOST_SYNTH_NODE_ID
    original_input = ""
    started_at = now_iso()
    recorded: list[dict[str, Any]] = []
    status = "completed"
    raw_hitl = payload.get("humanInLoop")
    human_in_loop: bool | None = raw_hitl if isinstance(raw_hitl, bool) else None
    resume_responses = interrupt_responses(payload)
    resume_run_id = str(payload.get("resumeRunId") or "").strip() or None
    pending_question = payload.get("pendingQuestion")
    pending_question = pending_question if isinstance(pending_question, dict) else None
    awaiting_input = False
    trace = None
    observation: Any = None
    trace_id: str | None = None
    trace_url: str | None = None
    text_by_node: dict[str, str] = {}
    order: list[str] = []
    node_meta: dict[str, dict[str, Any]] = {}
    resolved_nodes: list[dict[str, Any]] = []
    result_usage: dict[str, Any] = {}
    usage_by_node: dict[str, dict[str, Any]] = {}
    tuned_by_node: dict[str, dict[str, object]] = {}
    spend_model = ""
    sinks: list[str] = []
    managers: list[Any] = []
    memory_on = False
    answer = ""

    try:
        config = load_config()
        user_id = resolve_user_id(payload, context)
        workflow_id = str(payload.get("workflowId") or "").strip()
        if not workflow_id:
            raise ValueError("workflowId is required")

        # Deterministic tool-call policy (AgentCore Policy), shared by every node.
        from agentflow.memory import build_guard, memory_enabled as memory_is_enabled
        from core import policy

        guard = build_guard(policy.build_evaluator())
        memory_on = memory_is_enabled(user_id)

        workflow = load_workflow(user_id, workflow_id)
        workflow_config = workflow.get("config") or {}
        workflow_name = str(workflow.get("name") or "")
        mode = str(workflow_config.get("mode") or "graph")
        # The host synthesizer owns the final answer in both modes: the graph's
        # synth node, or the swarm's synthesizer after the planned steps.
        answer_node_id = HOST_SYNTH_NODE_ID
        conversation_id = _conversation_id(payload, context)
        user_input = _input_text(payload, workflow_config)
        original_input = user_input
        if not user_input and not resume_responses:
            raise ValueError("input is required")
        if resume_responses and pending_question:
            recorded.append({"type": "question", **pending_question})

        # Budget gate: a workflow's host runs on the platform gateway, so the
        # same application budget applies.
        quotas.check_budget(user_id)

        counter: dict[str, int] = {"n": 0}
        # Per-run style overrides from the chat composer apply to the host only.
        host_model_override = str(payload.get("model") or "").strip()
        host_overrides = {
            "answerMode": str(payload.get("answerMode") or "").strip(),
            "reasoning": str(payload.get("reasoning") or "").strip(),
            "model": host_model_override,
        }
        # The swarm planner is a model of its own: the composer's per-run pick,
        # then the workflow's saved choice, then the platform default.
        planner_model = (
            str(payload.get("plannerModel") or "").strip()
            or str((workflow_config.get("input") or {}).get("plannerModel") or "").strip()
            or config.planner_model
        )
        # Per-run agent selection from the chat run settings: None means "use the
        # workflow's saved agents".
        requested_agents = payload.get("agentIds")
        agent_ids = (
            [str(value) for value in requested_agents if str(value or "").strip()]
            if isinstance(requested_agents, list)
            else None
        )

        # "Auto": the host or a member deferred the model, so choose one model for
        # the whole run *before* building the agents, so every node and the
        # context meter see the real model. Falls back to the default on failure.
        specs = prepared_specs(user_id, workflow_config, agent_ids)
        auto_model: str | None = None
        if workflow_needs_routing(workflow_config, specs) or is_auto_model(
            host_model_override
        ):
            try:
                from agentflow.routing import choose_model

                auto_model = await choose_model(
                    config,
                    user_input,
                    str((workflow_config.get("input") or {}).get("prompt") or ""),
                )
            except Exception as exc:  # noqa: BLE001 - routing must not fail a run
                print(
                    json.dumps(
                        {
                            "level": "warning",
                            "message": "Workflow model routing failed; using the default",
                            "error": str(exc),
                        }
                    ),
                    flush=True,
                )

        # The host model for this run — the same value build_workflow will use,
        # resolved up front so the run frame can name it before any agent exists.
        host_model = host_model_id(workflow_config, host_overrides, auto_model)

        started: dict[str, Any] = {
            "type": "run.started",
            "runId": run_id,
            "workflowId": workflow_id,
            "sessionId": conversation_id,
            "mode": mode,
            # The host model this run actually uses (a concrete composer pick, the
            # routed model, or the saved host model), so the chat can name it.
            "model": host_model,
        }
        if auto_model:
            # The user picked Auto: the chat says so and names the chosen model.
            started["auto"] = {"selected": host_model}
        yield started

        # Tuned members: one of the caller's LoRA adapters on a shared multi-LoRA
        # endpoint. Resolve ownership/readiness up front, and make sure each
        # family's base has a copy before any agent is built (an adapter cannot
        # answer while its base has zero copies). The host stays a platform model.
        tuned_families: dict[str, str] = {}
        for spec in specs:
            effective = spec.get("config") or {}
            if str(effective.get("providerSecretId") or "").strip():
                continue
            model = effective.get("model")
            if not tuning_runtime.is_tuned_model(model):
                continue
            target = tuning_runtime.resolve_tuned_model(user_id, model)
            tuned_by_node[str(spec["nodeId"])] = target
            tuned_families.setdefault(str(target["family"]), str(target["name"]))
        for family, name in tuned_families.items():
            if not tuning_runtime.warm_state(family).get("warm"):
                warming = {
                    "type": "tuning.warming",
                    "family": family,
                    "name": name,
                    "etaSeconds": tuning_runtime.WARM_BUDGET_SECONDS,
                }
                recorded.append(_stamp(warming))
                yield warming
                tuning_runtime.request_warm(
                    family,
                    minutes=int(os.environ.get("TUNING_WARM_MINUTES") or "30"),
                )
            state = await tuning_runtime.wait_until_warm(family)
            ready = {
                "type": "tuning.warm",
                "family": family,
                "copies": state.get("copies"),
                "warmUntil": state.get("warmUntil"),
            }
            recorded.append(_stamp(ready))
            yield ready

        orchestrator, mode, nodes = build_workflow(
            config,
            user_id,
            conversation_id,
            workflow_config,
            counter,
            host_overrides,
            agent_ids,
            # On a resume the host must keep the `ask_user` tool so the paused
            # call can replay, even if auto-approve was turned on afterwards —
            # but a *new* question is refused so the run can't loop.
            human_in_loop or bool(resume_responses),
            guard,
            allow_new_questions=not bool(resume_responses),
            memory=memory_on,
            managers=managers,
            auto_model=auto_model,
            specs=specs,
            tuned_by_node=tuned_by_node,
            planner_model=planner_model,
        )
        if not any(node["role"] == "agent" for node in nodes):
            raise ValueError("This workflow has no runnable agents")
        for node in nodes:
            node_meta[node["nodeId"]] = {
                "agentName": node["agentName"],
                "model": node["model"],
            }
        resolved_nodes = [node for node in nodes if isinstance(node, dict)]
        sinks = _sink_nodes(workflow_config)
        spend_model = next(
            (str(node["model"]) for node in nodes if node.get("role") == "host"), ""
        )

        yield {
            "type": "workflow",
            "mode": mode,
            "nodes": _node_payload(nodes),
        }

        trace = run_trace(
            f"workflow:{workflow_name or workflow_id}",
            input=user_input,
            user_id=user_id,
            session_id=conversation_id,
            tags=["workflow", mode, *(workflow_name and [workflow_name] or [])],
            metadata={
                "workflowId": workflow_id,
                "workflowName": workflow_name,
                "mode": mode,
                "runId": run_id,
                "conversationId": conversation_id,
            },
        )
        observation = trace.__enter__()
        # Resolve the trace id now so the persisted tree, the conversation turn
        # and the chat's trace link all reference the same id even if the run
        # errors before reaching the end.
        try:
            trace_id, trace_url = trace_identity(observation)
        except Exception:  # noqa: BLE001 - tracing must never break a run
            pass

        # Recover a workflow left paused at a host question when a new message
        # arrives instead of an answer. A swarm run is planned and executed in
        # one pass (no paused host), so only a graph can be recovered.
        if mode != "swarm" and not resume_responses:
            recovered = pending_interrupt_responses(orchestrator, user_input)
            if recovered:
                resume_responses = recovered

        async def frames() -> AsyncIterator[dict[str, Any]]:
            """The run's frames: the planned swarm, or Strands' graph events."""
            nonlocal result_usage
            if mode == "swarm":
                async for frame in run_planned_swarm(
                    orchestrator,
                    question=original_input,
                    host_prompt=str(
                        (workflow_config.get("input") or {}).get("prompt") or ""
                    ),
                    planner_enabled=config.planner_enabled,
                    planner_model=resolve_model_id(planner_model),
                    usage=result_usage,
                    usage_by_node=usage_by_node,
                    node_meta=node_meta,
                ):
                    yield frame
                return
            async for raw in orchestrator.stream_async(resume_responses or user_input):
                if isinstance(raw, dict) and raw.get("type") == "multiagent_result":
                    result = raw.get("result")
                    result_usage = (
                        accumulated_usage(getattr(result, "accumulated_usage", None))
                        or result_usage
                    )
                    # Per-node usage: tuned member tokens are recorded as tuned
                    # usage, not charged to the platform-credit budget.
                    for node_id, node_result in (
                        getattr(result, "results", None) or {}
                    ).items():
                        node_usage = accumulated_usage(
                            getattr(node_result, "accumulated_usage", None)
                        )
                        if node_usage:
                            usage_by_node[str(node_id)] = node_usage
                    # A node (the host) paused for the user's answer: surface the
                    # question(s) so the client can resume the same workflow.
                    for interrupt in getattr(result, "interrupts", None) or []:
                        question = question_from_interrupt(interrupt)
                        if question:
                            yield {"type": "question", **question}
                    continue
                for frame in normalize(raw, node_meta):
                    yield frame

        seen_questions: set[str] = set()
        async for frame in frames():
            ftype = frame.get("type")
            if ftype == "question":
                question_id = str(frame.get("questionId") or "")
                if question_id and question_id in seen_questions:
                    continue
                if question_id:
                    seen_questions.add(question_id)
                awaiting_input = True
                status = "awaiting_input"
                recorded.append(_stamp(frame))
                yield frame
                continue
            if ftype in (
                "node.started",
                "node.completed",
                "node.handoff",
                "node.skipped",
                "plan",
            ):
                # Stamp the frame at emit time so a replayed transcript keeps
                # accurate per-node durations and handoff order instead of
                # collapsing to all-zero / all-now.
                frame["at"] = int(time.time() * 1000)
            if ftype == "node.stream":
                inner = frame.get("event") or {}
                node_id = str(frame.get("nodeId") or "")
                if inner.get("type") == "text":
                    text_by_node[node_id] = text_by_node.get(node_id, "") + str(
                        inner.get("data") or ""
                    )
                    # An intermediate agent's text is input for the host, not
                    # output for the user: never stream it. Only the final
                    # answer host streams, so the answer types out live.
                    if node_id != answer_node_id:
                        continue
                elif inner.get("type") == "tool.start" and node_id == answer_node_id:
                    # Text written before a tool call is narration ("I'll
                    # check your resume…"), not the answer. The answer is what
                    # the host writes after its last tool call.
                    text_by_node[node_id] = ""
            elif ftype == "node.completed":
                node_id = str(frame.get("nodeId") or "")
                if node_id not in order:
                    order.append(node_id)
            elif ftype == "node.handoff":
                # What the answer node wrote around its handoff tool call
                # ("handing off to…") is a transition, not the answer.
                if answer_node_id in (frame.get("from") or []):
                    text_by_node[answer_node_id] = ""
            recorded.append(_stamp(frame))
            yield frame

        answer = _final_answer(mode, answer_node_id, sinks, text_by_node, order)
        if observation is not None:
            try:
                trace_id, trace_url = trace_identity(observation)
            except Exception:  # noqa: BLE001 - tracing must never break a run
                pass
        if trace_id or trace_url:
            trace_event = {"type": "trace", "traceId": trace_id, "traceUrl": trace_url}
            recorded.append(_stamp(trace_event))
            yield trace_event

        # A paused run has no final answer yet; the resumed run completes it.
        if not awaiting_input:
            completed = {
                "type": "run.completed",
                "answer": answer,
                "usage": result_usage,
            }
            recorded.append(_stamp(completed))
            yield completed

        if observation is not None:
            observation.update(output=answer)

    except Exception as exc:  # noqa: BLE001 - surface any failure to the client
        status = "error"
        failure = {
            "type": "run.error",
            "message": str(exc),
            "errorKind": type(exc).__name__,
            "detail": repr(exc),
            "stack": "".join(
                traceback.format_exception(type(exc), exc, exc.__traceback__)
            )[:8000],
        }
        recorded.append(_stamp(failure))
        if observation is not None:
            try:
                observation.update(level="ERROR", status_message=str(exc))
            except Exception:  # noqa: BLE001
                pass
        yield failure
    finally:
        if trace is not None:
            if trace_id is None and trace_url is None:
                try:
                    trace_id, trace_url = trace_identity(observation)
                except Exception:  # noqa: BLE001
                    pass
            try:
                trace.__exit__(None, None, None)
            except Exception:  # noqa: BLE001
                pass
        # Multi-agent runs used to reach no trace store at all, so workflows
        # never appeared on the Traces page. Persist the same tree shape the
        # single-agent runtime writes.
        try:
            if config is not None and user_id and workflow_id:
                persist_trace(
                    config,
                    user_id,
                    build_workflow_trace(
                        trace_id=trace_id or run_id,
                        run_id=run_id,
                        user_id=user_id,
                        workflow_id=workflow_id,
                        workflow_name=workflow_name,
                        model=spend_model,
                        provider=None,
                        conversation_id=conversation_id,
                        mode=mode,
                        question=original_input,
                        answer=_final_answer(
                            mode, answer_node_id, sinks, text_by_node, order
                        )
                        if not answer
                        else answer,
                        status=status,
                        started_at=started_at,
                        ended_at=now_iso(),
                        events=recorded,
                        usage=result_usage,
                        nodes=resolved_nodes,
                        tags=["workflow", mode],
                    ),
                )
        except Exception:  # noqa: BLE001 - tracing never changes the outcome
            pass
        try:
            if (
                config is not None
                and user_id
                and workflow_id
                and conversation_id is not None
            ):
                answer = answer or _final_answer(
                    mode, answer_node_id, sinks, text_by_node, order
                )
                persist_turn(
                    config,
                    user_id,
                    conversation_id,
                    {
                        "runId": run_id,
                        "question": original_input,
                        "model": host_model,
                        "auto": bool(auto_model),
                        "agentId": workflow_id,
                        "agentName": workflow_name,
                        "targetType": "workflow",
                        "mode": mode,
                        "startedAt": started_at,
                        "completedAt": now_iso(),
                        "status": status,
                        "traceId": trace_id,
                        "traceUrl": trace_url,
                        "events": recorded,
                    },
                    run_id=run_id,
                    preview=answer[:280],
                    trace_id=trace_id,
                    trace_url=trace_url,
                    replace_run_id=resume_run_id,
                )
        except Exception:  # noqa: BLE001 - persistence never changes the outcome
            pass
        # Stamp the workflow's recency for the store list (best-effort).
        try:
            if user_id and workflow_id:
                workflows_repo.mark_run(user_id, workflow_id, run_at=now_iso())
        except Exception:  # noqa: BLE001
            pass
        # Tuned member tokens are metered as GPU-minutes, never charged again
        # per token; split them out before charging the platform-gateway budget.
        tuned_input = 0
        tuned_output = 0
        tuned_total = 0
        if tuned_by_node and user_id:
            for node_id in tuned_by_node:
                node_usage = usage_by_node.get(node_id) or {}
                tuned_input += int(node_usage.get("inputTokens") or 0)
                tuned_output += int(node_usage.get("outputTokens") or 0)
                tuned_total += int(node_usage.get("totalTokens") or 0)
            try:
                tuning_runtime.record_tuned_usage(
                    user_id,
                    {
                        "inputTokens": tuned_input,
                        "outputTokens": tuned_output,
                        "totalTokens": tuned_total,
                    },
                )
            except Exception:  # noqa: BLE001 - accounting never breaks a run
                pass
        # Charge the run to the user's application budget (best-effort).
        try:
            if user_id and result_usage:
                quotas.charge_usage(
                    user_id,
                    model=spend_model,
                    input_tokens=max(
                        0, int(result_usage.get("inputTokens") or 0) - tuned_input
                    ),
                    output_tokens=max(
                        0, int(result_usage.get("outputTokens") or 0) - tuned_output
                    ),
                )
        except Exception:  # noqa: BLE001 - accounting never breaks a run
            pass
        # Persist any buffered memory writes from every node's manager.
        for manager in managers:
            try:
                await manager.flush()
            except Exception:  # noqa: BLE001 - memory never changes the outcome
                pass
        flush()
