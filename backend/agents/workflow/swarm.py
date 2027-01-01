"""The planned swarm: decide the team's order, run it, then answer.

A workflow has two modes. A **graph** runs the edges the user wired. A **swarm**
has no edges, so its order has to be decided when the run starts — and the run
must not depend on a model choosing to hand off.

So the order is decided once, up front, by a planner (one cheap call, the same
idea as the single-agent runtime's plan), and every step it names is then
executed for real. The host then writes the final answer from what the steps
produced.

That is what makes a swarm deterministic where it matters:

* a planned teammate always runs (an unplanned one is reported as skipped, never
  left "queued"),
* the steps run in the planned order, and
* the answer is always the host's synthesis, never whichever agent spoke last.

When the plan cannot be produced the fallback is the safe one: run every
teammate once, in the order they were added.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, AsyncIterator

from agentflow.config import RuntimeConfig
from agentflow.events import accumulated_usage, normalize_many
from agentflow.hitl import question_from_interrupt
from agentflow.models import build_model, resolve_model_id
from agentflow.planner import _extract_json
from prompts import text as prompt_text
from workflow.build import HOST_NODE_ID, HOST_SYNTH_NODE_ID

# Planning wants a cheap, fast model: it only has to split the request into
# steps and name teammates. Overridable with AGENT_PLANNER_MODEL, and disableable
# with AGENT_PLANNER_ENABLED (the run then executes every teammate once).
DEFAULT_PLANNER_MODEL = "zai.glm-4.7-flash"
# A workflow may hold 10 agents; a plan never needs more steps than that.
MAX_STEPS = 10

PLAN_PROMPT = prompt_text("workflow/plan")

# Inner agent frames forwarded to the client (text and tool activity only).
_FORWARDED = {"text", "tool.start", "tool.input", "tool.stream", "tool.result"}


def _warn(message: str, exc: Exception) -> None:
    print(
        json.dumps({"level": "warning", "message": message, "error": str(exc)}),
        flush=True,
    )


def build_planner(
    config: RuntimeConfig,
    conversation_id: str | None,
    model_id: str | None = None,
) -> Any:
    """The tool-free agent that splits the request into teammate steps.

    ``model_id`` is the workflow's own planner choice (or the composer's per-run
    override); without one it falls back to the platform planner model.
    """
    from strands import Agent

    model = build_model(
        config,
        resolve_model_id(model_id or config.planner_model or DEFAULT_PLANNER_MODEL),
        conversation_id,
    )
    return Agent(
        name="workflow-planner",
        model=model,
        system_prompt=PLAN_PROMPT,
        callback_handler=None,
    )


def _merge_usage(into: dict[str, Any], usage: dict[str, Any] | None) -> None:
    for key, value in (usage or {}).items():
        if isinstance(value, int):
            into[key] = int(into.get(key) or 0) + value


def _clean_steps(raw: Any, members: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Keep only steps that name a real teammate and carry a task.

    The planner may echo an id with backticks, use the agent's display name, or
    invent one entirely; anything that does not resolve is dropped so a bad plan
    can never call a nonexistent node.
    """
    if not isinstance(raw, dict):
        return []
    by_id = {str(member["nodeId"]): member for member in members}
    by_name = {
        str(member.get("agentName") or "").strip().lower(): member
        for member in members
    }
    steps: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for entry in raw.get("steps") or []:
        if not isinstance(entry, dict):
            continue
        wanted = str(entry.get("agent") or "").strip().strip("`\"'")
        task = str(entry.get("task") or "").strip()
        member = by_id.get(wanted) or by_name.get(wanted.lower())
        if not member or not task:
            continue
        key = (str(member["nodeId"]), task)
        if key in seen:
            continue
        seen.add(key)
        steps.append({"agent": str(member["nodeId"]), "task": task[:2000]})
        if len(steps) >= MAX_STEPS:
            break
    return steps


def _fallback_steps(
    members: list[dict[str, Any]], question: str
) -> list[dict[str, str]]:
    """No usable plan: run every teammate once, in the order they were added."""
    return [
        {"agent": str(member["nodeId"]), "task": question[:2000]}
        for member in members
    ]


def _plan_prompt(
    question: str, members: list[dict[str, Any]], host_prompt: str
) -> str:
    lines: list[str] = []
    host_prompt = (host_prompt or "").strip()
    if host_prompt:
        lines.append(f"Workflow instructions (context):\n{host_prompt[:2000]}")
        lines.append("")
    lines.append(f"User request:\n{question}")
    lines.append("")
    lines.append("Teammates:")
    for member in members:
        # What the teammate does: its description, or the opening of its own
        # instructions when the description is empty. The planner routes on this.
        detail = str(member.get("description") or "").strip()
        if not detail:
            config = member.get("config") or {}
            detail = str(config.get("prompt") or "").strip()
        detail = " ".join(detail.split())[:300]
        suffix = f" — {detail}" if detail else ""
        lines.append(f"- `{member['nodeId']}` — {member['agentName']}{suffix}")
    lines.append("")
    lines.append("Return the plan JSON now.")
    return "\n".join(lines)


async def plan_steps(
    planner: Any,
    question: str,
    members: list[dict[str, Any]],
    host_prompt: str,
    usage: dict[str, Any],
    enabled: bool = True,
) -> list[dict[str, str]]:
    """The run's step list: a real plan when possible, every teammate otherwise."""
    if not enabled:
        return _fallback_steps(members, question)
    try:
        result = await planner.invoke_async(
            _plan_prompt(question, members, host_prompt)
        )
    except Exception as exc:  # noqa: BLE001 - planning must never fail a run
        _warn("Workflow planning failed; running every agent", exc)
        return _fallback_steps(members, question)
    metrics = getattr(result, "metrics", None)
    _merge_usage(
        usage,
        (
            accumulated_usage(getattr(metrics, "accumulated_usage", None))
            if metrics
            else None
        ),
    )
    return _clean_steps(_extract_json(str(result)), members) or _fallback_steps(
        members, question
    )


def _step_prompt(
    question: str,
    step: dict[str, str],
    index: int,
    total: int,
    outputs: dict[str, str],
    name_of: Callable[[str], str],
) -> str:
    parts = [
        "A team run is answering this request:",
        question,
        "",
        f"You are step {index} of {total} in that run, as {name_of(step['agent'])}.",
        f"Your task: {step['task']}",
    ]
    if outputs:
        parts.append("")
        parts.append("Results from earlier steps:")
        for node_id, text in outputs.items():
            body = (text or "").strip()
            if body:
                parts.extend([f"### {name_of(node_id)}", body])
    parts.append("")
    parts.append(
        "Do your task now and reply with the result for the host. "
        "Do not address the end user."
    )
    return "\n".join(parts)


def _synth_prompt(
    question: str, outputs: dict[str, str], name_of: Callable[[str], str]
) -> str:
    parts = [
        "The team has finished its steps. Write the final answer to the user's "
        "request from these results.",
        "",
        f"User request:\n{question}",
        "",
        "Results:",
    ]
    for node_id, text in outputs.items():
        body = (text or "").strip()
        if body:
            parts.extend([f"### {name_of(node_id)}", body])
    parts.append("")
    parts.append("Answer the user's request directly now.")
    return "\n".join(parts)


def _started(node_id: str, name: str) -> dict[str, Any]:
    return {
        "type": "node.started",
        "nodeId": node_id,
        "nodeName": name,
        "agentName": name,
    }


async def _stream_node(
    agent: Any,
    prompt: str,
    node_id: str,
    *,
    outputs: dict[str, str],
    usage: dict[str, Any],
    state: dict[str, Any],
) -> AsyncIterator[dict[str, Any]]:
    """Stream one agent as workflow frames, recording its text and usage."""
    result = None
    async for event in agent.stream_async(prompt):
        if isinstance(event, dict) and event.get("result") is not None:
            result = event["result"]
        for frame in normalize_many(event):
            kind = frame.get("type")
            if kind not in _FORWARDED:
                continue
            if kind == "text":
                outputs[node_id] = outputs.get(node_id, "") + str(
                    frame.get("data") or ""
                )
            yield {"type": "node.stream", "nodeId": node_id, "event": frame}
    metrics = getattr(result, "metrics", None)
    _merge_usage(
        usage,
        (
            accumulated_usage(getattr(metrics, "accumulated_usage", None))
            if metrics
            else None
        ),
    )
    for interrupt in getattr(result, "interrupts", None) or []:
        question = question_from_interrupt(interrupt)
        if not question:
            continue
        state["interrupted"] = True
        yield {"type": "question", "nodeId": node_id, **question}


async def run_planned_swarm(
    runner: dict[str, Any],
    *,
    question: str,
    host_prompt: str = "",
    planner_enabled: bool = True,
    planner_model: str = "",
    usage: dict[str, Any] | None = None,
    usage_by_node: dict[str, dict[str, Any]] | None = None,
    node_meta: dict[str, dict[str, Any]] | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Plan the run, execute every planned step, then write the answer.

    ``runner`` is what :func:`workflow.build.build_workflow` assembled:
    ``{"planner", "members", "synth"}``. ``usage`` is accumulated in place so the
    caller can charge the planner and every step like any other model call.
    ``planner_model`` rides on the plan frame so the run card can say which model
    planned the work.
    """
    usage = usage if usage is not None else {}
    meta = node_meta or {}
    planner = runner.get("planner")
    members = list(runner.get("members") or [])
    synth = runner.get("synth")

    def name_of(node_id: str) -> str:
        return str((meta.get(node_id) or {}).get("agentName") or node_id)

    yield _started(HOST_NODE_ID, name_of(HOST_NODE_ID))
    steps = await plan_steps(
        planner, question, members, host_prompt, usage, enabled=planner_enabled
    )
    planned = {step["agent"] for step in steps}
    yield {
        "type": "plan",
        "model": planner_model or None,
        "steps": [
            {
                "nodeId": step["agent"],
                "agentName": name_of(step["agent"]),
                "task": step["task"],
            }
            for step in steps
        ],
    }
    # A teammate the plan does not need is finished, not forever "Queued".
    for member in members:
        node_id = str(member["nodeId"])
        if node_id not in planned:
            yield {"type": "node.skipped", "nodeId": node_id}
    yield {
        "type": "node.completed",
        "nodeId": HOST_NODE_ID,
        "status": "completed",
        "usage": {},
    }

    outputs: dict[str, str] = {}
    previous = HOST_NODE_ID
    for index, step in enumerate(steps, start=1):
        node_id = step["agent"]
        member = next(
            (item for item in members if str(item["nodeId"]) == node_id), None
        )
        if member is None:
            continue
        yield {
            "type": "node.handoff",
            "from": [previous],
            "to": [node_id],
            "message": step["task"],
        }
        yield _started(node_id, name_of(node_id))
        step_usage: dict[str, Any] = {}
        state: dict[str, Any] = {"interrupted": False}
        prompt = _step_prompt(question, step, index, len(steps), outputs, name_of)
        async for frame in _stream_node(
            member["agent"],
            prompt,
            node_id,
            outputs=outputs,
            usage=step_usage,
            state=state,
        ):
            yield frame
        if usage_by_node is not None:
            _merge_usage(usage_by_node.setdefault(node_id, {}), step_usage)
        _merge_usage(usage, step_usage)
        if state["interrupted"]:
            return
        yield {
            "type": "node.completed",
            "nodeId": node_id,
            "status": "completed",
            "usage": step_usage,
        }
        previous = node_id

    if synth is None:
        return
    yield _started(HOST_SYNTH_NODE_ID, name_of(HOST_SYNTH_NODE_ID))
    synth_usage: dict[str, Any] = {}
    state = {"interrupted": False}
    async for frame in _stream_node(
        synth,
        _synth_prompt(question, outputs, name_of),
        HOST_SYNTH_NODE_ID,
        outputs=outputs,
        usage=synth_usage,
        state=state,
    ):
        yield frame
    _merge_usage(usage, synth_usage)
    yield {
        "type": "node.completed",
        "nodeId": HOST_SYNTH_NODE_ID,
        "status": "completed",
        "usage": synth_usage,
    }
