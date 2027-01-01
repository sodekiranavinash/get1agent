"""Unit tests for the workflow runtime (events, config merge, answer derivation)."""

from __future__ import annotations

import json
import sys
import unittest
from typing import Any
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent / "packages"))

from workflow import events  # noqa: E402
from workflow.build import _graph_block, _host_config, _memory_tools, _team_block  # noqa: E402
from workflow.run import _final_answer, _node_payload, _sink_nodes  # noqa: E402
from workflow.store import merge_config, resolve_agent_nodes  # noqa: E402
from workflow.swarm import _clean_steps, _fallback_steps, run_planned_swarm  # noqa: E402


class MemoryToolTests(unittest.TestCase):
    """Every workflow node shares the user's memory, so each one needs its tools.

    The managed store has no add tool of its own, so a node on that backend must
    be given one — otherwise a member agent cannot act on "remember this" at all,
    and the prompt's save instruction would name a tool that does not exist.
    """

    class _Manager:
        def __init__(self, *tool_names: str) -> None:
            from types import SimpleNamespace

            self.tools = [SimpleNamespace(tool_name=name) for name in tool_names]

    def test_no_memory_means_no_tools(self) -> None:
        self.assertEqual(_memory_tools(None, "u_1"), ([], False))

    def test_a_node_without_a_user_id_gets_nothing(self) -> None:
        self.assertEqual(_memory_tools(self._Manager("add_memory"), ""), ([], False))

    def test_local_manager_supplies_its_own_save_tool(self) -> None:
        tools, can_save = _memory_tools(self._Manager("search_memory", "add_memory"), "u_1")

        self.assertTrue(can_save)
        self.assertEqual([tool.tool_name for tool in tools], ["forget_memory"])

    def test_managed_backend_gets_an_explicit_save_tool(self) -> None:
        with mock.patch(
            "agentflow.memory.core_memory.is_agentcore", return_value=True
        ):
            tools, can_save = _memory_tools(self._Manager("search_memory"), "u_1")

        self.assertTrue(can_save)
        self.assertEqual(
            [tool.tool_name for tool in tools], ["forget_memory", "add_memory"]
        )

    def test_a_managed_manager_without_the_capability_is_not_promised_one(self) -> None:
        # AgentCore store, but the tool could not be built: never claim a save
        # tool the node does not have.
        with mock.patch(
            "agentflow.memory.core_memory.is_agentcore", return_value=False
        ):
            tools, can_save = _memory_tools(self._Manager("search_memory"), "u_1")

        self.assertFalse(can_save)
        self.assertEqual([tool.tool_name for tool in tools], ["forget_memory"])


class WorkflowEventTests(unittest.TestCase):
    META = {"research": {"agentName": "Researcher"}}

    def test_node_start(self) -> None:
        self.assertEqual(
            events.normalize({"type": "multiagent_node_start", "node_id": "research"}, self.META),
            [
                {
                    "type": "node.started",
                    "nodeId": "research",
                    "nodeName": "Researcher",
                    "agentName": "Researcher",
                }
            ],
        )

    def test_handoff(self) -> None:
        self.assertEqual(
            events.normalize(
                {
                    "type": "multiagent_handoff",
                    "from_node_ids": ["a"],
                    "to_node_ids": ["b"],
                    "message": "needs math",
                }
            ),
            [
                {
                    "type": "node.handoff",
                    "from": ["a"],
                    "to": ["b"],
                    "message": "needs math",
                }
            ],
        )

    def test_node_completed(self) -> None:
        class _Status:
            value = "completed"

        class _Usage:
            inputTokens = 10
            outputTokens = 5
            totalTokens = 15

        class _NodeResult:
            status = _Status()
            accumulated_usage = _Usage()

        frame = events.normalize(
            {
                "type": "multiagent_node_stop",
                "node_id": "a",
                "node_result": _NodeResult(),
            }
        )[0]
        self.assertEqual(frame["type"], "node.completed")
        self.assertEqual(frame["status"], "completed")
        self.assertEqual(frame["usage"]["totalTokens"], 15)

    def test_node_stream_nests_inner_frames(self) -> None:
        frames = events.normalize(
            {
                "type": "multiagent_node_stream",
                "node_id": "a",
                "event": {"data": "hello"},
            }
        )
        self.assertEqual(
            frames, [{"type": "node.stream", "nodeId": "a", "event": {"type": "text", "data": "hello"}}]
        )

    def test_node_stream_drops_inner_result(self) -> None:
        class _Result:
            pass

        frames = events.normalize(
            {
                "type": "multiagent_node_stream",
                "node_id": "a",
                "event": {"result": _Result()},
            }
        )
        self.assertEqual(frames, [])

    def test_unknown_event_is_ignored(self) -> None:
        self.assertEqual(events.normalize({"type": "something_else"}), [])
        self.assertEqual(events.normalize("nope"), [])


class MergeConfigTests(unittest.TestCase):
    def test_inherits_unset_fields(self) -> None:
        base = {"model": "mimo-v2.5", "prompt": "base", "servers": [{"id": "s1"}]}
        self.assertEqual(merge_config(base, {}), base)

    def test_overrides_only_changed_fields(self) -> None:
        base = {"model": "mimo-v2.5", "prompt": "base", "reasoning": "medium"}
        merged = merge_config(base, {"model": "kimi-k2.6", "prompt": None})
        self.assertEqual(merged["model"], "kimi-k2.6")
        self.assertEqual(merged["prompt"], "base")

    def test_overrides_list_fields(self) -> None:
        base = {"servers": [{"id": "s1"}], "skillIds": ["a"]}
        merged = merge_config(base, {"servers": [{"id": "s2"}], "skillIds": []})
        self.assertEqual(merged["servers"], [{"id": "s2"}])
        self.assertEqual(merged["skillIds"], [])


class SinkNodeTests(unittest.TestCase):
    def test_sinks_are_agents_with_no_agent_out_edge(self) -> None:
        config = {
            "nodes": [
                {"id": "in", "type": "input"},
                {"id": "a", "type": "agent"},
                {"id": "b", "type": "agent"},
                {"id": "c", "type": "agent"},
                {"id": "out", "type": "output"},
            ],
            "edges": [
                {"source": "in", "target": "a"},
                {"source": "a", "target": "b"},
                {"source": "b", "target": "c"},
                {"source": "c", "target": "out"},
            ],
        }
        self.assertEqual(_sink_nodes(config), ["c"])


class FinalAnswerTests(unittest.TestCase):
    def test_host_answer_wins(self) -> None:
        text = {"host": "final", "other": "scratch"}
        self.assertEqual(_final_answer("swarm", "host", [], text, ["other", "host"]), "final")

    def test_graph_falls_back_to_sinks(self) -> None:
        text = {"a": "first", "b": "second"}
        self.assertEqual(
            _final_answer("graph", "host-synth", ["a", "b"], text, ["a", "b"]),
            "first\n\nsecond",
        )

    def test_falls_back_to_last_node(self) -> None:
        text = {"a": "only"}
        self.assertEqual(_final_answer("graph", "host-synth", [], text, ["a"]), "only")


class _FakeAgent:
    """A Strands-shaped agent: text chunks, then a result event."""

    class _Metrics:
        def __init__(self, usage: dict[str, int]) -> None:
            self.accumulated_usage = usage

    class _Result:
        def __init__(self, text: str, usage: dict[str, int]) -> None:
            self.text = text
            self.metrics = _FakeAgent._Metrics(usage)
            self.interrupts: list[Any] = []
            self.stop_reason = "end_turn"

        def __str__(self) -> str:
            return self.text

    def __init__(self, replies: list[str], usage: dict[str, int] | None = None) -> None:
        self.replies = replies
        self.usage = usage or {"inputTokens": 1, "outputTokens": 2, "totalTokens": 3}
        self.prompts: list[str] = []

    async def stream_async(self, prompt: str):
        self.prompts.append(prompt)
        for chunk in self.replies:
            yield {"data": chunk}
        yield {"result": self._Result("".join(self.replies), self.usage)}

    async def invoke_async(self, prompt: str) -> "_FakeAgent._Result":
        self.prompts.append(prompt)
        return self._Result("".join(self.replies), self.usage)


class PlannedSwarmTests(unittest.IsolatedAsyncioTestCase):
    MEMBERS = [
        {
            "nodeId": "match-agent",
            "agentName": "match-agent",
            "description": "computes things",
            "agent": _FakeAgent(["F(10) is 55"]),
        },
        {
            "nodeId": "career-agent",
            "agentName": "career-agent",
            "description": "reads resumes",
            "agent": _FakeAgent(["No resume attached"]),
        },
        {
            "nodeId": "unused-agent",
            "agentName": "unused-agent",
            "description": "not needed",
            "agent": _FakeAgent(["should not run"]),
        },
    ]
    META = {
        "host": {"agentName": "Host"},
        "match-agent": {"agentName": "match-agent"},
        "career-agent": {"agentName": "career-agent"},
        "unused-agent": {"agentName": "unused-agent"},
        "host-synth": {"agentName": "Host"},
    }

    async def _frames(self, steps: list[dict[str, str]], *, plan_ok: bool = True,
                      planner_model: str = ""):
        if plan_ok:
            planner = _FakeAgent([json.dumps({"steps": steps})])
        else:
            planner = _FakeAgent(["not json at all"])
        synth = _FakeAgent(["Your resume: … and F(10) = 55."])
        usage: dict[str, Any] = {}
        frames = [
            frame
            async for frame in run_planned_swarm(
                {"planner": planner, "members": self.MEMBERS, "synth": synth},
                question="check my resume and find F(10)",
                planner_model=planner_model,
                usage=usage,
                node_meta=self.META,
            )
        ]
        return frames, usage, planner, synth

    async def test_the_plan_frame_names_the_planner_model(self) -> None:
        # The run card says which model planned the work, so a slow or poor plan
        # is attributable without reading a trace.
        frames, _, _, _ = await self._frames(
            [{"agent": "match-agent", "task": "Compute F(10)."}],
            planner_model="deepseek.v3.2",
        )
        plan = next(frame for frame in frames if frame["type"] == "plan")
        self.assertEqual(plan["model"], "deepseek.v3.2")

    async def test_every_planned_step_runs_and_the_host_answers(self) -> None:
        frames, usage, planner, synth = await self._frames(
            [
                {"agent": "match-agent", "task": "Compute F(10)."},
                {"agent": "career-agent", "task": "Review the resume."},
            ]
        )
        plan = next(frame for frame in frames if frame["type"] == "plan")
        self.assertEqual(
            [step["nodeId"] for step in plan["steps"]], ["match-agent", "career-agent"]
        )
        # The unplanned agent is reported as skipped, never left "queued".
        self.assertIn(
            {"type": "node.skipped", "nodeId": "unused-agent"}, frames
        )
        started = [f["nodeId"] for f in frames if f["type"] == "node.started"]
        self.assertEqual(
            started, ["host", "match-agent", "career-agent", "host-synth"]
        )
        handoffs = [f for f in frames if f["type"] == "node.handoff"]
        self.assertEqual(
            [(f["from"], f["to"], f["message"]) for f in handoffs],
            [
                (["host"], ["match-agent"], "Compute F(10)."),
                (["match-agent"], ["career-agent"], "Review the resume."),
            ],
        )
        # Each step saw the earlier step's output; the synthesizer saw both.
        self.assertIn("Compute F(10).", self.MEMBERS[0]["agent"].prompts[-1])
        self.assertIn("F(10) is 55", self.MEMBERS[1]["agent"].prompts[-1])
        self.assertIn("Review the resume.", self.MEMBERS[1]["agent"].prompts[-1])
        self.assertNotIn("should not run", synth.prompts[-1])
        self.assertIn("F(10) is 55", synth.prompts[-1])
        self.assertIn("No resume attached", synth.prompts[-1])
        # The answer is the synthesizer's text, streamed on the answer node.
        answer_text = "".join(
            frame["event"]["data"]
            for frame in frames
            if frame["type"] == "node.stream"
            and frame["nodeId"] == "host-synth"
            and frame["event"]["type"] == "text"
        )
        self.assertEqual(answer_text, "Your resume: … and F(10) = 55.")
        # Planner + two steps + synthesis are all charged.
        self.assertEqual(usage["totalTokens"], 12)

    async def test_a_bad_plan_runs_every_agent_exactly_once(self) -> None:
        frames, _usage, _planner, _synth = await self._frames([], plan_ok=False)
        plan = next(frame for frame in frames if frame["type"] == "plan")
        self.assertEqual(
            [step["nodeId"] for step in plan["steps"]],
            ["match-agent", "career-agent", "unused-agent"],
        )
        self.assertFalse([frame for frame in frames if frame["type"] == "node.skipped"])


class CleanStepsTests(unittest.TestCase):
    MEMBERS = [
        {"nodeId": "researcher", "agentName": "Researcher"},
        {"nodeId": "writer", "agentName": "Writer"},
    ]

    def test_keeps_real_agents_and_drops_the_rest(self) -> None:
        steps = _clean_steps(
            {
                "steps": [
                    {"agent": "`researcher`", "task": "find the facts"},
                    {"agent": "Writer", "task": "write it up"},
                    {"agent": "host", "task": "answer"},
                    {"agent": "invented", "task": "x"},
                    {"agent": "writer", "task": "   "},
                    {"agent": "researcher", "task": "find the facts"},
                ]
            },
            self.MEMBERS,
        )
        self.assertEqual(
            steps,
            [
                {"agent": "researcher", "task": "find the facts"},
                {"agent": "writer", "task": "write it up"},
            ],
        )

    def test_no_plan_means_every_agent_once(self) -> None:
        self.assertEqual(
            _fallback_steps(self.MEMBERS, "do it"),
            [
                {"agent": "researcher", "task": "do it"},
                {"agent": "writer", "task": "do it"},
            ],
        )


class NodePayloadTests(unittest.TestCase):
    def test_node_ids_and_host_stage_are_emitted(self) -> None:
        payload = _node_payload(
            [
                {
                    "nodeId": "host",
                    "agentName": "Host",
                    "model": "mimo-v2.5",
                    "role": "host",
                    "stage": "dispatch",
                },
                {
                    "nodeId": "testing-agent-3",
                    "agentName": "testing-agent",
                    "model": "mimo-v2.5",
                    "role": "agent",
                },
            ]
        )
        # The client keys nodes by `id`; `nodeId` is the internal frame name.
        self.assertEqual([node["id"] for node in payload], ["host", "testing-agent-3"])
        self.assertNotIn("nodeId", payload[0])
        self.assertEqual(payload[0]["stage"], "dispatch")
        self.assertEqual(payload[1]["role"], "agent")
        self.assertIsNone(payload[1]["stage"])


class HostConfigTests(unittest.TestCase):
    def test_host_overrides_apply_to_the_host(self) -> None:
        base, _ = _host_config(
            {"input": {"prompt": "x"}},
            "markdown",
            {"answerMode": "detailed", "reasoning": "high"},
        )
        self.assertEqual(base["answerMode"], "detailed")
        self.assertEqual(base["reasoning"], "high")

    def test_host_without_overrides_is_left_default(self) -> None:
        base, _ = _host_config({"input": {"prompt": "x"}}, "markdown", None)
        self.assertNotIn("answerMode", base)
        self.assertNotIn("reasoning", base)

    def test_a_concrete_host_model_override_wins(self) -> None:
        # The chat composer's model picker applies to the host for that run —
        # over the saved host model *and* over automatic routing.
        _, model_id = _host_config(
            {"input": {"model": "zai.glm-4.7-flash"}},
            "markdown",
            {"model": "deepseek.v3.2"},
            auto_model="global.amazon.nova-2-lite-v1:0",
        )
        self.assertEqual(model_id, "deepseek.v3.2")

    def test_an_auto_override_uses_the_routed_model(self) -> None:
        # "Auto" means "choose one for this run", not "use the saved model".
        _, model_id = _host_config(
            {"input": {"model": "zai.glm-4.7-flash"}},
            "markdown",
            {"model": "auto"},
            auto_model="deepseek.v3.2",
        )
        self.assertEqual(model_id, "deepseek.v3.2")

    def test_no_override_keeps_the_saved_host_model(self) -> None:
        _, model_id = _host_config(
            {"input": {"model": "zai.glm-4.7-flash"}}, "markdown", {"model": ""}
        )
        self.assertEqual(model_id, "zai.glm-4.7-flash")

    def test_the_run_frame_model_matches_the_built_host(self) -> None:
        # `run.started` names host_model_id(...) *before* any agent is built, so
        # that value must be exactly what the built host runs on — otherwise the
        # chat would label the answer with a model it did not use.
        from workflow.build import host_model_id

        cases: list[tuple[dict[str, Any], dict[str, Any], str | None]] = [
            ({"input": {"model": "zai.glm-4.7-flash"}}, {}, None),
            ({"input": {"model": "auto"}}, {}, "deepseek.v3.2"),
            ({"input": {"model": "auto"}}, {"model": "auto"}, "deepseek.v3.2"),
            (
                {"input": {"model": "auto"}},
                {"model": "qwen.qwen3-next-80b-a3b"},
                "deepseek.v3.2",
            ),
        ]
        for workflow_config, overrides, auto_model in cases:
            _, built = _host_config(
                workflow_config, "markdown", overrides, auto_model=auto_model
            )
            self.assertEqual(
                host_model_id(workflow_config, overrides, auto_model), built
            )


class TunedMemberTests(unittest.TestCase):
    def test_a_tuned_member_uses_its_adapter_endpoint(self) -> None:
        from agentflow.config import load_config
        from workflow.build import build_node_agents

        target = {
            "tuneId": "tune_abc",
            "name": "Voice",
            "family": "qwen",
            "baseId": "qwen3-4b",
            "endpoint": "tuned-qwen",
            "inferenceComponent": "tune-tune_abc",
            "baseComponent": "qwen-base",
            "servedModel": "Qwen/Qwen3-4B-Instruct-2507",
        }
        spec = {
            "nodeId": "tuned-agent",
            "agentId": "a1",
            "agentName": "Tuned",
            "description": "",
            "config": {
                "prompt": "Answer in the trained voice.",
                "model": "tuned:tune_abc",
                "knowledgeBaseIds": [],
                "skillIds": [],
                "servers": [],
            },
        }
        with (
            mock.patch("workflow.build.resolve_model_provider", return_value=None),
            mock.patch(
                "workflow.build.tuning_runtime.resolve_tuned_model", return_value=target
            ) as resolve,
            mock.patch(
                "workflow.build.tuning_runtime.build_tuned_model", return_value="tuned-model"
            ) as build_tuned,
            mock.patch("workflow.build.build_model") as build_model,
            mock.patch("workflow.build.resolve_knowledge_bases", return_value=[]),
            mock.patch("workflow.build.resolve_skills", return_value=[]),
            mock.patch("workflow.build.resolve_guardrail", return_value=None),
            mock.patch("workflow.build.build_tools", return_value=[]),
            mock.patch("workflow.build.build_skills_plugin", return_value=None),
            mock.patch("strands.Agent"),
        ):
            built = build_node_agents(
                load_config(),
                "u_1",
                "c1",
                {"mode": "graph"},
                {"n": 0},
                specs=[spec],
                tuned_by_node={"tuned-agent": target},
            )
        self.assertEqual(built[0]["model"], "tuned:tune_abc")
        build_tuned.assert_called_once_with(target)
        build_model.assert_not_called()
        # The run resolves the warm target before building the nodes.
        self.assertEqual(resolve.call_count, 0)


class PlannerModelTests(unittest.TestCase):
    def test_the_planner_uses_the_chosen_model(self) -> None:
        from agentflow.config import load_config
        from workflow.swarm import build_planner

        config = load_config()
        with mock.patch(
            "workflow.swarm.build_model", return_value="model"
        ) as build, mock.patch("strands.Agent"):
            build_planner(config, "c1", "deepseek.v3.2")
        self.assertEqual(build.call_args.args[1], "deepseek.v3.2")

    def test_without_a_choice_the_platform_planner_is_used(self) -> None:
        from agentflow.config import load_config
        from agentflow.models import resolve_model_id
        from workflow.swarm import build_planner

        config = load_config()
        with mock.patch(
            "workflow.swarm.build_model", return_value="model"
        ) as build, mock.patch("strands.Agent"):
            build_planner(config, "c1", "")
        self.assertEqual(
            build.call_args.args[1], resolve_model_id(config.planner_model)
        )


class AgentSelectionTests(unittest.TestCase):
    WORKFLOW = {
        "nodes": [
            {"id": "research", "type": "agent", "data": {"agentId": "a1"}},
            {"id": "writer", "type": "agent", "data": {"agentId": "a2"}},
        ],
        "edges": [],
    }

    AGENTS = {
        "a1": {"agentId": "a1", "name": "Research", "config": {"prompt": "p"}},
        "a2": {"agentId": "a2", "name": "Writer", "config": {"prompt": "p"}},
        "a3": {"agentId": "a3", "name": "New Agent", "config": {"prompt": "p"}},
    }

    def _resolve(self, agent_ids):
        with mock.patch(
            "workflow.store.agents_repo.get_agent",
            side_effect=lambda _user, agent_id: self.AGENTS.get(agent_id),
        ):
            return resolve_agent_nodes("u_1", self.WORKFLOW, agent_ids)

    def test_without_override_uses_saved_nodes(self) -> None:
        specs = self._resolve(None)
        self.assertEqual([spec["nodeId"] for spec in specs], ["research", "writer"])

    def test_override_removes_and_adds_agents(self) -> None:
        specs = self._resolve(["a2", "a3"])
        # Existing agent keeps its node id; a new one gets a slug id.
        self.assertEqual([spec["nodeId"] for spec in specs], ["writer", "new-agent"])
        self.assertEqual([spec["agentId"] for spec in specs], ["a2", "a3"])

    def test_override_empty_runs_nobody(self) -> None:
        self.assertEqual(self._resolve([]), [])


class PromptBlockTests(unittest.TestCase):
    def test_team_block_lists_teammates(self) -> None:
        specs = [
            {"nodeId": "researcher", "agentName": "Researcher", "description": "researches"},
            {"nodeId": "writer", "agentName": "Writer", "description": "writes"},
        ]
        block = _team_block(specs)
        self.assertIn("`researcher` — Researcher — researches", block)
        self.assertIn("`writer` — Writer — writes", block)

    def test_graph_block_mentions_handoff_of_output(self) -> None:
        self.assertIn("passed to the next step", _graph_block())


if __name__ == "__main__":
    unittest.main()
