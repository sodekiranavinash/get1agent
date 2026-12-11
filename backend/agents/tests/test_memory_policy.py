"""Unit tests for the memory backend switch + the policy guard."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent / "packages"))

from agentflow import memory  # noqa: E402


def _config(**overrides):
    from agentflow.config import RuntimeConfig

    base = dict(
        bedrock_region="ap-south-1",
        dynamodb_table="get1agent",
        s3_bucket="b",
        s3_region="ap-south-1",
        vector_store="s3vectors",
        s3_vector_bucket="vb",
        knowledge_function="",
        code_interpreter_function="",
        http_fetch_function="",
        storage_function="",
        browser_function="",
        remote_function="",
        custom_tools_function="",
        session_prefix="agent-sessions/",
        max_turns=40,
        planner_model="zai.glm-4.7-flash",
        planner_enabled=True,
        memory_backend="dynamo",
        memory_id="",
        policy_engine="",
        mcp_transport="aggregator",
        gateway_url="",
        web_search_gateway_tool="web-search___WebSearch",
        web_search_gateway_url="",
        web_search_gateway_region="",
    )
    base.update(overrides)
    return RuntimeConfig(**base)


class MemoryBackendTests(unittest.TestCase):
    def test_dynamo_is_default(self) -> None:
        manager = memory.build_memory_manager(_config(), "u_1", session_id="7")
        self.assertIsInstance(manager._stores[0], memory.DynamoMemoryStore)

    def test_agentcore_without_id_is_a_hard_error(self) -> None:
        with self.assertRaises(RuntimeError):
            memory.build_memory_manager(
                _config(memory_backend="agentcore", memory_id=""), "u_1", session_id="7"
            )

    def test_agentcore_uses_managed_store(self) -> None:
        class _StoreStub:
            writable = True
            name = "user_memory"
            description = ""
            max_search_results = 5
            extraction = True

            async def add(self, *_args, **_kwargs):
                return ""

            async def search(self, *_args, **_kwargs):
                return []

        sentinel = _StoreStub()
        with mock.patch(
            "bedrock_agentcore.memory.integrations.strands.memorystore.AgentCoreMemoryStore",
            return_value=sentinel,
        ) as ctor:
            manager = memory.build_memory_manager(
                _config(memory_backend="agentcore", memory_id="mem-123"),
                "u_1",
                session_id="7",
            )
        self.assertIs(manager._stores[0], sentinel)
        kwargs = ctor.call_args.kwargs
        self.assertEqual(kwargs["memory_id"], "mem-123")
        self.assertEqual(kwargs["actor_id"], "u_1")
        self.assertEqual(kwargs["session_id"], "7")
        # User-scoped namespace (no session/agent component) -> cross-session recall.
        self.assertEqual(kwargs["namespace_path"], "/users/{actorId}/")
        self.assertTrue(kwargs["writable"])

    def test_dynamo_backend_is_opt_in(self) -> None:
        manager = memory.build_memory_manager(
            _config(memory_backend="dynamo"), "u_1", session_id="7"
        )
        self.assertIsInstance(manager._stores[0], memory.DynamoMemoryStore)

    def test_memory_is_injected_on_every_model_call(self) -> None:
        # Strands' default trigger, "userTurn", folds the memory block into the
        # latest user *ask* only. A run's final answer follows a tool result, so
        # with the default the model wrote that answer having never seen the
        # memory — and reported "I couldn't find it" while the block held the
        # fact. Every question about the user that also consulted a tool was
        # affected, which is why this is pinned for both backends.
        dynamo = memory.build_memory_manager(_config(), "u_1", session_id="7")
        self.assertEqual(dynamo._injection_config["trigger"], "everyTurn")
        self.assertIs(dynamo._injection_config["query"], memory._memory_injection_query)

        class _StoreStub:
            writable = True
            name = "user_memory"
            description = ""
            max_search_results = 5
            extraction = True

            async def add(self, *_args, **_kwargs):
                return ""

            async def search(self, *_args, **_kwargs):
                return []

        with mock.patch(
            "bedrock_agentcore.memory.integrations.strands.memorystore.AgentCoreMemoryStore",
            return_value=_StoreStub(),
        ):
            managed = memory.build_memory_manager(
                _config(memory_backend="agentcore", memory_id="mem-123"),
                "u_1",
                session_id="7",
            )
        self.assertEqual(managed._injection_config["trigger"], "everyTurn")


class MemoryCanSaveTests(unittest.TestCase):
    """Only a manager with a real add tool may be advertised as saving memory.

    The save instruction tells the model to call ``add_memory``, so it is added to
    the prompt only when that tool exists. The Dynamo backend has it; the
    AgentCore store does not (``add_messages`` + server-side extraction instead),
    so a prod run must never be told to call it.
    """

    @staticmethod
    def _manager(*tool_names: str):
        from types import SimpleNamespace

        return SimpleNamespace(tools=[SimpleNamespace(tool_name=n) for n in tool_names])

    def test_true_when_an_add_tool_is_registered(self) -> None:
        self.assertTrue(
            memory.memory_can_save(self._manager("search_memory", "add_memory"))
        )

    def test_false_without_an_add_tool(self) -> None:
        self.assertFalse(memory.memory_can_save(self._manager("search_memory")))

    def test_false_for_none_and_a_manager_without_tools(self) -> None:
        self.assertFalse(memory.memory_can_save(None))
        self.assertFalse(memory.memory_can_save(object()))

    def test_dynamo_backend_exposes_the_add_tool(self) -> None:
        # The local/dev backend has extraction off, so `add_memory` is the only
        # write path — nothing is remembered without it.
        manager = memory.build_memory_manager(
            _config(memory_backend="dynamo"), "u_1", session_id="7"
        )
        self.assertTrue(memory.memory_can_save(manager))

    def test_agentcore_store_does_not_advertise_saving(self) -> None:
        class _StoreStub:
            writable = True
            name = "user_memory"
            description = ""
            max_search_results = 5
            extraction = True

            async def add_messages(self, *_args, **_kwargs):
                return ""

            async def search(self, *_args, **_kwargs):
                return []

        with mock.patch(
            "bedrock_agentcore.memory.integrations.strands.memorystore.AgentCoreMemoryStore",
            return_value=_StoreStub(),
        ):
            manager = memory.build_memory_manager(
                _config(memory_backend="agentcore", memory_id="mem-123"),
                "u_1",
                session_id="7",
            )
        self.assertFalse(memory.memory_can_save(manager))


class SaveMemoriesTests(unittest.TestCase):
    """The explicit save path for the managed backend.

    ``AgentCoreMemoryStore`` has no ``add`` — it ingests invocations and waits for
    asynchronous extraction — so on that backend the runtime supplies its own
    ``add_memory`` tool that writes a consolidated record directly.
    """

    def test_writes_each_entry_with_the_kind(self) -> None:
        recorded: list[tuple[str, str, str]] = []

        def fake_save(user_id, text, kind="preference"):
            recorded.append((user_id, text, kind))
            return {"id": "mem-1", "failed": []}

        with mock.patch.object(memory.core_memory, "save_record", side_effect=fake_save):
            out = memory.save_memories(
                "u_1", ["  The user likes red.  ", "The user is in Mumbai."], kind="fact"
            )

        self.assertEqual(out, {"saved": 2})
        self.assertEqual(
            recorded,
            [
                ("u_1", "The user likes red.", "fact"),
                ("u_1", "The user is in Mumbai.", "fact"),
            ],
        )

    def test_one_failure_does_not_lose_the_rest(self) -> None:
        def flaky(_user_id, text, kind="preference"):
            if "bad" in text:
                raise RuntimeError("boom")
            return {"id": "mem-1", "failed": []}

        with mock.patch.object(memory.core_memory, "save_record", side_effect=flaky):
            out = memory.save_memories("u_1", ["good one", "bad one"])

        self.assertEqual(out["saved"], 1)
        self.assertIn("boom", out["error"])

    def test_a_rejected_record_is_reported(self) -> None:
        with mock.patch.object(
            memory.core_memory,
            "save_record",
            return_value={"id": "", "failed": [{"requestIdentifier": "x"}]},
        ):
            out = memory.save_memories("u_1", ["The user likes red."])

        self.assertEqual(out["saved"], 0)
        self.assertIn("memory write failed", out["error"])

    def test_an_already_saved_memory_counts_as_saved(self) -> None:
        # The service deduplicates a replayed write via the token; the memory is
        # there, so the model must not be told the save failed.
        with mock.patch.object(
            memory.core_memory,
            "save_record",
            return_value={"id": "", "text": "x", "failed": [], "duplicate": True},
        ):
            out = memory.save_memories("u_1", ["The user likes red."])

        self.assertEqual(out, {"saved": 1})

    def test_no_entries_is_an_error_not_a_write(self) -> None:
        with mock.patch.object(memory.core_memory, "save_record") as save:
            out = memory.save_memories("u_1", ["   ", ""])

        save.assert_not_called()
        self.assertEqual(out, {"saved": 0, "error": "entries is required"})

    def test_no_save_tool_on_the_local_backend(self) -> None:
        # The Dynamo backend's manager already registers its own `add_memory`;
        # a second tool with that name would collide.
        with mock.patch.object(memory.core_memory, "is_agentcore", return_value=False):
            self.assertIsNone(memory.build_save_memory_tool("u_1"))

    def test_save_tool_is_add_memory_on_the_managed_backend(self) -> None:
        with mock.patch.object(memory.core_memory, "is_agentcore", return_value=True):
            tool_obj = memory.build_save_memory_tool("u_1")

        self.assertEqual(tool_obj.tool_name, "add_memory")
        # `entries` is the same primary argument the manager's own add tool takes,
        # so the model's call shape is identical on both backends.
        schema = tool_obj.tool_spec["inputSchema"]
        inner = schema.get("json") or schema
        self.assertEqual(inner["required"], ["entries"])
        self.assertIn("kind", inner["properties"])

    def test_tool_writes_through_with_the_bound_user(self) -> None:
        import asyncio

        recorded: list[tuple[str, str, str]] = []

        def fake_save(user_id, text, kind="preference"):
            recorded.append((user_id, text, kind))
            return {"id": "mem-1", "failed": []}

        with mock.patch.object(
            memory.core_memory, "is_agentcore", return_value=True
        ), mock.patch.object(memory.core_memory, "save_record", side_effect=fake_save):
            tool_obj = memory.build_save_memory_tool("u_1")

            async def run() -> None:
                tool_use = {
                    "toolUseId": "1",
                    "name": "add_memory",
                    "input": {"entries": ["The user likes red."]},
                }
                async for _ in tool_obj.stream(tool_use, {}):
                    pass

            asyncio.run(run())

        self.assertEqual(recorded, [("u_1", "The user likes red.", "preference")])


class GuardTests(unittest.TestCase):
    def test_no_checker_admits_everything(self) -> None:
        guard = memory.build_guard(None)
        self.assertEqual(guard("anything", {"a": 1}), (True, ""))

    def test_guard_fails_closed_on_error(self) -> None:
        def boom(_name, _args):
            raise RuntimeError("policy engine down")

        allowed, reason = memory.build_guard(boom)("web-search", {})
        self.assertFalse(allowed)
        self.assertIn("fail", reason.lower())

    def test_guard_forwards_decision(self) -> None:
        guard = memory.build_guard(lambda name, _args: (name != "bad", "nope"))
        allowed, _reason = guard("good", {})
        self.assertTrue(allowed)
        allowed, reason = guard("bad", {})
        self.assertFalse(allowed)
        self.assertEqual(reason, "nope")


class PolicyConfigTests(unittest.TestCase):
    def test_disabled_without_engine(self) -> None:
        from core import policy

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGENT_POLICY_ENGINE", None)
            self.assertFalse(policy.enabled())
            self.assertIsNone(policy.build_evaluator())

    def test_deny_list_blocks(self) -> None:
        from core import policy

        env = {"AGENT_POLICY_ENGINE": "pe-1", "AGENT_POLICY_DENY_TOOLS": "http-fetch, browser"}
        with mock.patch.dict(os.environ, env, clear=False):
            evaluate = policy.build_evaluator()
            self.assertTrue(evaluate("web-search", {})[0])
            self.assertFalse(evaluate("http-fetch", {})[0])
            self.assertFalse(evaluate("browser", {})[0])

    def test_allow_list_restricts(self) -> None:
        from core import policy

        env = {"AGENT_POLICY_ENGINE": "pe-1", "AGENT_POLICY_ALLOW_TOOLS": "web-search"}
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("AGENT_POLICY_DENY_TOOLS", None)
            evaluate = policy.build_evaluator()
            self.assertTrue(evaluate("web-search", {})[0])
            self.assertFalse(evaluate("code-interpreter", {})[0])

    def test_report_mode_never_blocks(self) -> None:
        from core import policy

        env = {
            "AGENT_POLICY_ENGINE": "pe-1",
            "AGENT_POLICY_DENY_TOOLS": "http-fetch",
            "AGENT_POLICY_MODE": "report",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            # The guard itself is mode-aware, so the runtimes that call
            # build_evaluator() honor `report` without extra wiring.
            evaluate = policy.build_evaluator()
            allowed, _ = evaluate("http-fetch", {})
            # Wrapping again stays idempotent.
            allowed_again, _ = policy.evaluate_or_report("http-fetch", {}, evaluate)
        self.assertTrue(allowed)
        self.assertTrue(allowed_again)

    def test_enforce_mode_still_blocks(self) -> None:
        from core import policy

        env = {
            "AGENT_POLICY_ENGINE": "pe-1",
            "AGENT_POLICY_DENY_TOOLS": "http-fetch",
            "AGENT_POLICY_MODE": "enforce",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            allowed, reason = policy.build_evaluator()("http-fetch", {})
        self.assertFalse(allowed)
        self.assertIn("denied", reason)


class RunSearchCacheTests(unittest.TestCase):
    """One run asks the stores for memory on every model call, with one query.

    Injection is an ``InvokeModelStage.Input`` middleware, so it renders before
    *each* LLM call in the tool loop. Without memoizing, a six-step run embeds
    and searches the user's memory six times to answer one question, and injects
    the same block six times. The cache lives on the manager, which is built per
    run, so the next run still reads fresh.
    """

    class _CountingStore:
        writable = True
        name = "user_memory"
        description = ""
        max_search_results = 5
        extraction = False

        def __init__(self) -> None:
            self.queries: list[str] = []

        async def search(self, query, options=None):
            self.queries.append(query)
            return [memory._entry(f"entry:{query}", {"score": 1.0}, self.name)]

        async def add(self, *_args, **_kwargs):
            return "mem-1"

    def _manager(self):
        store = self._CountingStore()
        return store, memory._run_cached_manager(
            stores=[store], injection=memory.memory_injection_config()
        )

    def test_a_repeated_search_hits_the_store_once(self) -> None:
        import asyncio

        store, manager = self._manager()

        async def run():
            return [
                await manager.search("my favourite colour"),
                await manager.search("my favourite colour"),
            ]

        first, second = asyncio.run(run())

        self.assertEqual(store.queries, ["my favourite colour"])
        self.assertEqual([entry.content for entry in first], ["entry:my favourite colour"])
        self.assertEqual(first, second)

    def test_a_different_query_is_not_a_cache_hit(self) -> None:
        import asyncio

        store, manager = self._manager()

        async def run():
            await manager.search("first")
            await manager.search("second")

        asyncio.run(run())
        self.assertEqual(store.queries, ["first", "second"])

    def test_the_options_are_part_of_the_key(self) -> None:
        import asyncio

        store, manager = self._manager()

        async def run():
            await manager.search("q", {"max_search_results": 5})
            await manager.search("q", {"max_search_results": 20})

        asyncio.run(run())
        self.assertEqual(store.queries, ["q", "q"])

    def test_a_write_clears_the_cache(self) -> None:
        import asyncio

        store, manager = self._manager()

        async def run():
            await manager.search("q")
            await manager.add("a new fact")
            await manager.search("q")

        asyncio.run(run())
        self.assertEqual(store.queries, ["q", "q"])

    def test_the_injection_path_uses_the_cache(self) -> None:
        # The end the model actually feels: two rendered injections on one run
        # cost one search.
        import asyncio

        store, manager = self._manager()
        messages = [
            {"role": "user", "content": [{"text": "what is my favourite colour?"}]},
            {"role": "assistant", "content": [{"toolUse": {"name": "search"}}]},
            {"role": "user", "content": [{"toolResult": {"content": []}}]},
        ]

        async def run():
            return [
                await manager._provide_memory_context(messages, manager._injection_config),
                await manager._provide_memory_context(messages, manager._injection_config),
            ]

        first, second = asyncio.run(run())

        self.assertEqual(store.queries, ["what is my favourite colour?"])
        # The block renders both times, from one search.
        self.assertEqual(first, second)
        self.assertIn("entry:what is my favourite colour?", first)

    def test_both_backends_get_the_run_scoped_cache(self) -> None:
        dynamo = memory.build_memory_manager(_config(), "u_1", session_id="7")
        self.assertIsInstance(dynamo, memory._run_cached_manager_class())
        self.assertEqual(dynamo._run_search_cache, {})

        class _StoreStub:
            writable = True
            name = "user_memory"
            description = ""
            max_search_results = 5
            extraction = True

            async def add_messages(self, *_args, **_kwargs):
                return ""

            async def search(self, *_args, **_kwargs):
                return []

        with mock.patch(
            "bedrock_agentcore.memory.integrations.strands.memorystore.AgentCoreMemoryStore",
            return_value=_StoreStub(),
        ):
            managed = memory.build_memory_manager(
                _config(memory_backend="agentcore", memory_id="mem-123"),
                "u_1",
                session_id="7",
            )
        self.assertIsInstance(managed, memory._run_cached_manager_class())


class MemoryInjectionQueryTests(unittest.TestCase):
    """The injection query must come from the user's ask, not the last tool step.

    Strands' default derives it from the most recent *assistant* message on a
    tool-result turn — a tool-use step carrying no text — so the query was empty
    and injection was skipped on the very call that writes the answer.
    """

    @staticmethod
    def _context(*messages):
        from types import SimpleNamespace

        return SimpleNamespace(messages=list(messages))

    def test_uses_the_users_ask_not_the_last_tool_step(self) -> None:
        context = self._context(
            {"role": "user", "content": [{"text": "what is my dog's name?"}]},
            {"role": "assistant", "content": [{"toolUse": {"name": "search"}}]},
            {"role": "user", "content": [{"toolResult": {"content": []}}]},
        )
        self.assertEqual(
            memory._memory_injection_query(context), "what is my dog's name?"
        )

    def test_takes_the_latest_ask(self) -> None:
        context = self._context(
            {"role": "user", "content": [{"text": "first"}]},
            {"role": "assistant", "content": [{"text": "ok"}]},
            {"role": "user", "content": [{"text": "second"}]},
        )
        self.assertEqual(memory._memory_injection_query(context), "second")

    def test_no_user_message_yields_no_query(self) -> None:
        context = self._context({"role": "assistant", "content": [{"text": "hi"}]})
        self.assertEqual(memory._memory_injection_query(context), "")

    def test_caps_a_large_run_input(self) -> None:
        # A run's input carries folded plan text and attachments.
        context = self._context({"role": "user", "content": [{"text": "x" * 5000}]})
        self.assertEqual(len(memory._memory_injection_query(context)), 2000)


class MemoryRelevanceTests(unittest.TestCase):
    """Memory is retrieved by similarity, not "whatever is stored".

    A small user-scoped store made plain top-k useless: a dog's name, favourite
    colours and a Fibonacci sequence were the five nearest records for a salary
    question, so every run injected them and a weak model answered with them.
    """

    class _Vectors:
        def __init__(self, matches):
            self.matches = matches

        def query(self, *_args, **_kwargs):
            return self.matches

    def _store(self, matches):
        store = memory.DynamoMemoryStore("u_1")
        store._embed = lambda *_args, **_kwargs: [0.1, 0.2]

        class _Match:
            def __init__(self, key, score):
                self.key = key
                self.score = score
                self.metadata = {"text": key}

        store._store = lambda: self._Vectors([_Match(key, score) for key, score in matches])
        return store

    def test_unrelated_records_are_dropped(self):
        import asyncio

        store = self._store([("my dog Biscuit", 0.31), ("favourite colours red", 0.42), ("employer S&P", 0.88)])
        entries = asyncio.run(store.search("what salary can I ask for?"))

        self.assertEqual([entry.content for entry in entries], ["employer S&P"])

    def test_a_floor_can_be_tuned_by_env(self):
        import asyncio

        store = self._store([("my dog Biscuit", 0.31), ("employer S&P", 0.88)])
        with mock.patch.dict(os.environ, {"AGENT_MEMORY_MIN_SCORE": "0.2"}, clear=False):
            entries = asyncio.run(store.search("salary"))
        self.assertEqual(len(entries), 2)

    def test_the_call_cap_is_honoured(self):
        import asyncio

        store = self._store([("a", 0.9), ("b", 0.8), ("c", 0.7)])
        entries = asyncio.run(store.search("salary", {"max_search_results": 1}))
        self.assertEqual([entry.content for entry in entries], ["a"])

    def test_the_managed_store_gets_a_floor_and_a_cap(self):
        class _StoreStub:
            writable = True
            name = "user_memory"
            description = ""
            max_search_results = 3
            extraction = True

            async def add(self, *_args, **_kwargs):
                return ""

            async def search(self, *_args, **_kwargs):
                return []

        with mock.patch(
            "bedrock_agentcore.memory.integrations.strands.memorystore.AgentCoreMemoryStore",
            return_value=_StoreStub(),
        ) as ctor:
            manager = memory.build_memory_manager(
                _config(memory_backend="agentcore", memory_id="mem-123"),
                "u_1",
                session_id="7",
            )

        kwargs = ctor.call_args.kwargs
        self.assertEqual(kwargs["max_search_results"], memory.memory_max_entries())
        self.assertEqual(kwargs["min_score"], memory.memory_min_score())
        self.assertEqual(kwargs["over_fetch_factor"], memory.memory_over_fetch_factor())
        self.assertEqual(manager._injection_config["max_entries"], memory.memory_max_entries())

    def test_the_injected_block_caps_and_escapes_a_record(self):
        entry = memory._entry("<b>" + "a" * 2000, {"score": 0.9}, "user_memory")

        class _Context:
            entries = [entry]

        rendered = memory._injection_format(_Context())
        self.assertLess(len(rendered), 900)
        self.assertIn("&lt;b&gt;", rendered)
        self.assertIn('source="user_memory"', rendered)

    def test_previews_are_small_and_carry_the_score(self):
        entry = memory._entry("x" * 500, {"score": 0.87}, "user_memory")
        previews = memory.memory_previews([entry], limit=50)
        self.assertEqual(len(previews), 1)
        self.assertEqual(previews[0]["score"], 0.87)
        self.assertEqual(len(previews[0]["text"]), 50)


class MemoryFrameTests(unittest.IsolatedAsyncioTestCase):
    """The run says which memory it injected.

    Injected memory was invisible, so an answer that recited a stored dog name
    looked like an unexplained hallucination; the transcript had no frame, log or
    trace naming it.
    """

    async def test_lists_what_was_retrieved(self) -> None:
        from agentflow import run as run_module

        class _Manager:
            async def search(self, query, options=None):
                self.query = query
                return [memory._entry("prefers remote roles", {"score": 0.91}, "user_memory")]

        manager = _Manager()
        frame = await run_module._memory_frame(manager, "which roles?")

        self.assertEqual(manager.query, "which roles?")
        self.assertEqual(frame["type"], "memory")
        self.assertEqual(frame["count"], 1)
        self.assertEqual(frame["entries"][0]["text"], "prefers remote roles")
        self.assertEqual(frame["entries"][0]["score"], 0.91)

    async def test_a_search_failure_is_not_a_run_failure(self) -> None:
        from agentflow import run as run_module

        class _Broken:
            async def search(self, *_args, **_kwargs):
                raise RuntimeError("memory down")

        self.assertIsNone(await run_module._memory_frame(_Broken(), "q"))

    async def test_no_entries_means_no_frame(self) -> None:
        from agentflow import run as run_module

        class _Empty:
            async def search(self, *_args, **_kwargs):
                return []

        self.assertIsNone(await run_module._memory_frame(_Empty(), "q"))


if __name__ == "__main__":
    unittest.main()
