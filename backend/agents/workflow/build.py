"""Build the Strands agents and the Graph/Swarm that orchestrates them.

The workflow's **input card is its host agent**: it owns the workflow system
prompt, the starting query and its own model, and it is never one of the saved
agents. Both modes use it:

* **Swarm** — the order is decided at run time: a planner turns the request into
  ordered (agent, task) steps, the runtime executes every step, and the host
  synthesizes the answer from their results (see :mod:`workflow.swarm`).
* **Graph** — the host dispatches (its brief becomes the entry agents' input),
  the saved agents run along the wired edges, then a second host pass synthesizes
  their outputs into the final answer.

Every saved agent node becomes a Strands ``Agent`` whose model, tools and prompt
come from the referenced agent (with the node's overrides applied). The
orchestration itself is delegated to Strands for graph and to
:mod:`workflow.swarm` for swarm; this module only assembles the agents.
"""

from __future__ import annotations

from typing import Any

from agentflow.config import RuntimeConfig
from agentflow.context import TruncatingModel
from agentflow.guardrails import load_default_guardrail, resolve_guardrail
from agentflow.models import is_auto_model, build_model, resolve_model_id
from agentflow.prompts import build_system_prompt
from agentflow.provider import resolve_model_provider
from agentflow.skills import build_skills_plugin
from agentflow.store import resolve_knowledge_bases, resolve_skills
from agentflow.tools import build_tools
from agentflow import tuning as tuning_runtime
from prompts import render as render_prompt
from prompts import text as prompt_text

from workflow.store import resolve_agent_nodes

# Reserved graph node ids for the host. They never collide with saved-agent node
# ids because the frontend slugs those from agent names.
HOST_NODE_ID = "host"
HOST_SYNTH_NODE_ID = "host-synth"

DEFAULT_HOST_PROMPT = prompt_text("workflow/host.default")
DEFAULT_MEMBER_PROMPT = prompt_text("workflow/member.default")

_SWARM_SYNTH_INSTRUCTION = prompt_text("workflow/host.swarm-synthesize")

_GRAPH_DISPATCH_INSTRUCTION = prompt_text("workflow/host.graph-dispatch")

_GRAPH_SYNTH_INSTRUCTION = prompt_text("workflow/host.graph-synthesize")


def _node_specs(
    config: RuntimeConfig,
    user_id: str,
    workflow_config: dict[str, Any],
    agent_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    return resolve_agent_nodes(user_id, workflow_config, agent_ids)


def _team_block(specs: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for spec in specs:
        description = f" — {spec['description']}" if spec["description"] else ""
        lines.append(f"- `{spec['nodeId']}` — {spec['agentName']}{description}")
    return render_prompt("workflow/team", members="\n".join(lines)).rstrip("\n")


def _graph_block() -> str:
    return prompt_text("workflow/graph.agent")


# Members are intermediate steps, not the final responder. This frames their
# role; the length/depth of each result follows that agent's own answer mode.
_MEMBER_RESULT_INSTRUCTION = prompt_text("workflow/member.result")

# In a swarm a member is one planned step of a team run, not a responder: it
# does its task and returns the result for the host's synthesis.
_SWARM_MEMBER_INSTRUCTION = prompt_text("workflow/member.swarm")


def _build_prompt(
    base_config: dict[str, Any],
    skills: list[dict[str, Any]],
    *,
    extra: str = "",
    output_instructions: str = "",
    output_format: str = "markdown",
    human_in_loop: bool | None = None,
    memory_enabled: bool = False,
    memory_can_save: bool = False,
) -> str:
    prompt = dict(base_config)
    if output_instructions:
        output = dict(prompt.get("output") or {})
        output["format"] = output_format
        output["instructions"] = (
            (output.get("instructions") or "").strip()
            + ("\n" if output.get("instructions") else "")
            + output_instructions
        ).strip()
        prompt["output"] = output
    base = build_system_prompt(
        prompt,
        skills,
        human_in_loop=human_in_loop,
        memory_enabled=memory_enabled,
        memory_can_save=memory_can_save,
    )
    return f"{base}\n\n{extra}".strip() if extra else base


def _build_memory(
    config: RuntimeConfig, user_id: str, conversation_id: str
) -> Any:
    """Build a user-scoped memory manager for one workflow node (best-effort).

    Every node points at the same user namespace, so a fact learned by one agent
    is recalled by the host and the other members.
    """
    try:
        from agentflow.memory import build_memory_manager

        return build_memory_manager(config, user_id, session_id=conversation_id)
    except Exception as exc:  # noqa: BLE001 - memory must never break a run
        import json

        print(
            json.dumps(
                {
                    "level": "warning",
                    "message": "Workflow memory disabled for a node",
                    "error": str(exc),
                }
            ),
            flush=True,
        )
        return None


def _memory_tools(memory: Any, user_id: str) -> tuple[list[Any], bool]:
    """The memory tools a node adds on top of its MCP tools.

    A node that shares the user's memory gets the erase tool and, on the managed
    backend, an explicit save tool: the AgentCore store has no ``add`` of its own,
    so without it a member agent cannot act on "remember this" at all.

    Returns the tools plus whether the node can save (either because the manager
    registers its own add tool or because one was appended here), which is what
    the prompt's save instruction is gated on.
    """
    if memory is None or not user_id:
        return [], False
    from agentflow.memory import build_forget_tool, build_save_memory_tool, memory_can_save

    tools: list[Any] = [build_forget_tool(user_id)]
    can_save = memory_can_save(memory)
    if not can_save:
        save_tool = build_save_memory_tool(user_id)
        if save_tool is not None:
            tools.append(save_tool)
            can_save = True
    return tools, can_save


def _collect(managers: list[Any] | None, manager: Any) -> Any:
    if manager is not None and managers is not None:
        managers.append(manager)
    return manager


def prepared_specs(
    user_id: str,
    workflow_config: dict[str, Any],
    agent_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Resolve the workflow's agent nodes (saved config + per-node overrides).

    Exposed so the run can decide whether an ``auto`` route is needed *before*
    building the agents, then hand the same specs back to :func:`build_workflow`
    so the nodes are only loaded once.
    """
    return resolve_agent_nodes(user_id, workflow_config, agent_ids)


def workflow_needs_routing(
    workflow_config: dict[str, Any], specs: list[dict[str, Any]]
) -> bool:
    """Whether the host or any member is configured to route automatically.

    A member on the user's own Vault provider has its own model, so ``auto``
    never applies there (matching the API validation).
    """
    if is_auto_model((workflow_config.get("input") or {}).get("model")):
        return True
    for spec in specs:
        config = spec.get("config") or {}
        if str(config.get("providerSecretId") or "").strip():
            continue
        if is_auto_model(config.get("model")):
            return True
    return False


def host_model_id(
    workflow_config: dict[str, Any],
    overrides: dict[str, Any] | None = None,
    auto_model: str | None = None,
) -> str:
    """The model the host actually runs on for this request.

    A concrete chat-composer pick wins over both the saved host model and
    automatic routing; ``auto`` uses the routed model; otherwise the saved host
    model. The plan/runtime uses this so the run frame and the stored turn name
    the model the answer really came from.
    """
    input_config = workflow_config.get("input") or {}
    override_model = str((overrides or {}).get("model") or "").strip()
    if override_model and not is_auto_model(override_model):
        return resolve_model_id(override_model)
    if auto_model and is_auto_model(override_model or input_config.get("model")):
        return auto_model
    return resolve_model_id(input_config.get("model"))


def _host_config(
    workflow_config: dict[str, Any],
    output_format: str,
    overrides: dict[str, Any] | None = None,
    auto_model: str | None = None,
) -> tuple[dict[str, Any], str]:
    input_config = workflow_config.get("input") or {}
    prompt = str(input_config.get("prompt") or "").strip() or DEFAULT_HOST_PROMPT
    model_id = host_model_id(workflow_config, overrides, auto_model)
    base: dict[str, Any] = {
        "prompt": prompt,
        "output": {"format": output_format, "instructions": ""},
    }
    # The chat composer's answer-mode / reasoning pickers apply to the workflow
    # HOST (the coordinator and final answerer), never to the member agents.
    if overrides:
        if overrides.get("answerMode"):
            base["answerMode"] = overrides["answerMode"]
        if overrides.get("reasoning"):
            base["reasoning"] = overrides["reasoning"]
    return base, model_id


def _make_host(
    config: RuntimeConfig,
    conversation_id: str,
    model_id: str,
    base_config: dict[str, Any],
    *,
    name: str,
    extra: str,
    output_instructions: str,
    output_format: str,
    human_in_loop: bool | None = None,
    allow_new_questions: bool = True,
    guardrail: Any = None,
    user_id: str = "",
    memory: Any = None,
) -> Any:
    from strands import Agent

    from agentflow.hitl import build_ask_user_tool

    tools = (
        [build_ask_user_tool(allow_new_questions=allow_new_questions)]
        if human_in_loop
        else []
    )
    # The host owns the final answer; it erases and saves memories on request too.
    memory_tools, can_save_memory = _memory_tools(memory, user_id)
    tools.extend(memory_tools)
    return Agent(
        name=name,
        model=TruncatingModel(
            build_model(config, model_id, conversation_id, guardrail=guardrail)
        ),
        tools=tools,
        system_prompt=_build_prompt(
            base_config,
            [],
            extra=extra,
            output_instructions=output_instructions,
            output_format=output_format,
            human_in_loop=human_in_loop,
            memory_enabled=memory is not None,
            memory_can_save=can_save_memory,
        ),
        memory_manager=memory,
        callback_handler=None,
    )


def build_node_agents(
    config: RuntimeConfig,
    user_id: str,
    conversation_id: str,
    workflow_config: dict[str, Any],
    counter: dict[str, int],
    agent_ids: list[str] | None = None,
    guard: Any = None,
    guardrail_default: dict[str, str] | None = None,
    memory: bool = False,
    managers: list[Any] | None = None,
    *,
    specs: list[dict[str, Any]] | None = None,
    auto_model: str | None = None,
    tuned_by_node: dict[str, dict[str, object]] | None = None,
) -> list[dict[str, Any]]:
    """Build one Strands Agent per saved-agent node.

    ``guard`` is the AgentCore Policy admission check shared by every node.
    ``guardrail_default`` is the workflow's resolved default guardrail, read once
    by the caller so members never re-read the settings item. ``auto_model`` is
    the model chosen for this run when a node is set to ``auto``. ``tuned_by_node``
    carries already-resolved tuned adapter targets (the run warms their base
    families before building, and emits the warming frames).
    """
    from strands import Agent

    specs = specs if specs is not None else _node_specs(
        config, user_id, workflow_config, agent_ids
    )
    mode = workflow_config.get("mode") or "graph"
    if mode == "swarm":
        extra = f"{_team_block(specs)}\n\n{_SWARM_MEMBER_INSTRUCTION}"
    else:
        extra = _graph_block()
    extra = f"{extra}\n\n{_MEMBER_RESULT_INSTRUCTION}"

    built: list[dict[str, Any]] = []
    for spec in specs:
        effective = spec["config"]
        # A member agent inherits its provider from the saved agent's config.
        provider = resolve_model_provider(user_id, effective.get("providerSecretId"))
        tuned: dict[str, object] | None = None
        if provider:
            model_id = str(effective.get("model") or "").strip() or str(
                provider.get("defaultModel") or ""
            )
            if not model_id:
                raise ValueError("Select a model for the chosen provider")
        elif tuning_runtime.is_tuned_model(effective.get("model")):
            # A tuned member is one of the caller's ready LoRA adapters. The run
            # resolves (and warms) it up front; resolving here too keeps direct
            # callers correct, and `tuned:<id>` must never reach resolve_model_id
            # (which would silently swap in a platform model).
            tuned = (tuned_by_node or {}).get(str(spec.get("nodeId"))) or tuning_runtime.resolve_tuned_model(
                user_id, effective.get("model")
            )
            model_id = f"tuned:{tuned['tuneId']}"
        elif auto_model and is_auto_model(effective.get("model")):
            # This node deferred to "Auto": use the model chosen for the run.
            model_id = auto_model
        else:
            model_id = resolve_model_id(effective.get("model"))
        knowledge = resolve_knowledge_bases(
            user_id, list(effective.get("knowledgeBaseIds") or [])
        )
        skills = resolve_skills(user_id, list(effective.get("skillIds") or []))
        member_memory = (
            _collect(managers, _build_memory(config, user_id, conversation_id))
            if memory
            else None
        )
        # Every member shares the user's memory, so each one can erase and save.
        member_memory_tools, member_can_save = _memory_tools(member_memory, user_id)
        prompt = _build_prompt(
            effective,
            skills,
            extra=extra,
            memory_enabled=member_memory is not None,
            memory_can_save=member_can_save,
        )
        skills_plugin = build_skills_plugin(skills)
        # A member uses its own agent guardrail, falling back to the workflow's.
        member_guardrail = resolve_guardrail(
            effective.get("guardrail"),
            workflow_config.get("guardrail"),
            default=guardrail_default,
        )
        tools = build_tools(
            config,
            user_id,
            effective,
            [kb["name"] for kb in knowledge],
            counter,
            guard,
            conversation_id,
        )
        tools.extend(member_memory_tools)
        agent = Agent(
            name=spec["nodeId"],
            model=TruncatingModel(
                tuning_runtime.build_tuned_model(tuned)
                if tuned is not None
                else build_model(
                    config,
                    model_id,
                    conversation_id,
                    provider=provider,
                    guardrail=member_guardrail,
                )
            ),
            tools=tools,
            plugins=[skills_plugin] if skills_plugin else None,
            system_prompt=prompt or DEFAULT_MEMBER_PROMPT,
            memory_manager=member_memory,
            callback_handler=None,
        )
        spec = dict(spec)
        spec["agent"] = agent
        spec["model"] = model_id
        built.append(spec)
    return built


def _build_graph(
    dispatch: Any,
    synth: Any,
    members: list[dict[str, Any]],
    workflow_config: dict[str, Any],
) -> Any:
    from strands.multiagent import GraphBuilder

    builder = GraphBuilder()
    builder.add_node(dispatch, node_id=HOST_NODE_ID)
    for member in members:
        builder.add_node(member["agent"], node_id=member["nodeId"])
    builder.add_node(synth, node_id=HOST_SYNTH_NODE_ID)

    agent_ids = {member["nodeId"] for member in members}
    has_in: set[str] = set()
    has_out: set[str] = set()
    for edge in workflow_config.get("edges") or []:
        source = str(edge.get("source"))
        target = str(edge.get("target"))
        if source in agent_ids and target in agent_ids:
            builder.add_edge(source, target)
            has_out.add(source)
            has_in.add(target)

    entries = [node_id for node_id in agent_ids if node_id not in has_in] or list(agent_ids)
    sinks = [node_id for node_id in agent_ids if node_id not in has_out] or list(agent_ids)
    for entry in entries:
        builder.add_edge(HOST_NODE_ID, entry)
    for sink in sinks:
        builder.add_edge(sink, HOST_SYNTH_NODE_ID)

    builder.set_entry_point(HOST_NODE_ID)
    builder.set_max_node_executions(max(8, len(members) * 4 + 2))
    builder.set_execution_timeout(900.0)
    builder.set_node_timeout(300.0)
    return builder.build()


def build_workflow(
    config: RuntimeConfig,
    user_id: str,
    conversation_id: str,
    workflow_config: dict[str, Any],
    counter: dict[str, int],
    host_overrides: dict[str, Any] | None = None,
    agent_ids: list[str] | None = None,
    human_in_loop: bool | None = None,
    guard: Any = None,
    *,
    allow_new_questions: bool = True,
    memory: bool = False,
    managers: list[Any] | None = None,
    auto_model: str | None = None,
    specs: list[dict[str, Any]] | None = None,
    tuned_by_node: dict[str, dict[str, object]] | None = None,
    planner_model: str | None = None,
) -> tuple[Any, str, list[dict[str, Any]]]:
    """Build the orchestrator.

    Returns ``(orchestrator, mode, nodes)`` where ``nodes`` is the ordered node
    metadata (hosts first/last around the members) the client renders. In graph
    mode ``orchestrator`` is the Strands ``Graph``; in swarm mode it is the
    ``{"planner", "members", "synth"}`` bundle :mod:`workflow.swarm` executes.
    ``auto_model`` replaces an ``auto`` host/member model with the model chosen
    for this run; ``specs`` lets the caller pass already-resolved nodes.
    """
    mode = workflow_config.get("mode") or "graph"
    guardrail_default = load_default_guardrail(user_id)
    members = build_node_agents(
        config,
        user_id,
        conversation_id,
        workflow_config,
        counter,
        agent_ids,
        guard,
        guardrail_default,
        memory,
        managers,
        specs=specs,
        auto_model=auto_model,
        tuned_by_node=tuned_by_node,
    )
    if not members:
        raise ValueError("This workflow has no runnable agents")
    output = workflow_config.get("output") or {}
    output_format = str(output.get("format") or "markdown")
    output_instructions = str(output.get("instructions") or "").strip()
    base, host_model = _host_config(
        workflow_config, output_format, host_overrides, auto_model
    )
    # The workflow's guardrail applies to the host (coordinator + final answerer);
    # members resolve their own, falling back to this one.
    workflow_guardrail = resolve_guardrail(
        workflow_config.get("guardrail"), default=guardrail_default
    )

    meta: list[dict[str, Any]] = [
        {
            "nodeId": member["nodeId"],
            "agentName": member["agentName"],
            "model": member["model"],
            "role": "agent",
        }
        for member in members
    ]

    if mode == "swarm":
        # A swarm has no wired edges, so its order is decided at run time — but
        # it is *decided* (one planner call), not improvised by a host that may
        # never hand off. The runtime then executes every planned step and the
        # synthesizer writes the answer from what they produced.
        from workflow.swarm import build_planner

        # The workflow's saved planner model (builder) or the composer's per-run
        # pick; empty means the platform planner model.
        planner = build_planner(
            config,
            conversation_id,
            planner_model
            or str((workflow_config.get("input") or {}).get("plannerModel") or "").strip()
            or None,
        )
        synth_memory = (
            _collect(managers, _build_memory(config, user_id, conversation_id))
            if memory
            else None
        )
        synth = _make_host(
            config,
            conversation_id,
            host_model,
            base,
            name=HOST_SYNTH_NODE_ID,
            extra=_SWARM_SYNTH_INSTRUCTION,
            output_instructions=output_instructions,
            output_format=output_format,
            guardrail=workflow_guardrail,
            user_id=user_id,
            memory=synth_memory,
        )
        meta.insert(
            0,
            {
                "nodeId": HOST_NODE_ID,
                "agentName": "Host",
                "model": host_model,
                "role": "host",
                "stage": "dispatch",
            },
        )
        meta.append(
            {
                "nodeId": HOST_SYNTH_NODE_ID,
                "agentName": "Host",
                "model": host_model,
                "role": "host",
                "stage": "synthesis",
            }
        )
        return {"planner": planner, "members": members, "synth": synth}, mode, meta

    dispatch = _make_host(
        config,
        conversation_id,
        host_model,
        base,
        name=HOST_NODE_ID,
        extra=_GRAPH_DISPATCH_INSTRUCTION,
        output_instructions="",
        output_format=output_format,
        guardrail=workflow_guardrail,
    )
    synth_memory = (
        _collect(managers, _build_memory(config, user_id, conversation_id))
        if memory
        else None
    )
    synth = _make_host(
        config,
        conversation_id,
        host_model,
        base,
        name=HOST_SYNTH_NODE_ID,
        extra=_GRAPH_SYNTH_INSTRUCTION,
        output_instructions=output_instructions,
        output_format=output_format,
        human_in_loop=human_in_loop,
        allow_new_questions=allow_new_questions,
        guardrail=workflow_guardrail,
        user_id=user_id,
        memory=synth_memory,
    )
    graph = _build_graph(dispatch, synth, members, workflow_config)
    meta.insert(
        0,
        {
            "nodeId": HOST_NODE_ID,
            "agentName": "Host",
            "model": host_model,
            "role": "host",
            "stage": "dispatch",
        },
    )
    meta.append(
        {
            "nodeId": HOST_SYNTH_NODE_ID,
            "agentName": "Host",
            "model": host_model,
            "role": "host",
            "stage": "synthesis",
        }
    )
    return graph, mode, meta
