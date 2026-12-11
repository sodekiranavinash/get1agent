"""User memory for the agent runtime.

**One user-scoped store, shared by every agent and workflow.** Long-term memory
lives under ``/users/<userId>/`` (facts + preferences + past decisions), never
under a session or agent id, so what the user tells one agent is recalled in
chat, the agent builder, workflows and scheduled runs.

The deployed backend is the managed **AgentCore Memory** service through
:func:`build_memory_manager`; ``AGENT_MEMORY_BACKEND=dynamo`` selects the in-app
:class:`DynamoMemoryStore` used by local development and tests (the Floci stack
sets it). Text lives in small DynamoDB items (``USER#<userId>`` /
``MEM#<memId>``) and the embeddings (Amazon Titan) live in the per-user vector
index under ``status="memory"`` so they never leak into knowledge-base search
(which filters ``status="ready"``).
"""

from __future__ import annotations

import dataclasses
import functools
import html
import json
import os
import uuid
from typing import Any, Callable

from core import memory as core_memory
from core.storage import Storage
from data.client import now_iso, table
from data.keys import user_pk
from retrieval.embedding.config import load_config as load_embed_config
from retrieval.embedding.embeddings import embed_texts
from retrieval.s3_vectors import VectorRecord, vector_store

from agentflow.config import RuntimeConfig

_MEM_PREFIX = "MEM#"


def _env_float(name: str, default: float, *, low: float, high: float) -> float:
    try:
        value = float(os.environ.get(name) or default)
    except ValueError:
        return default
    if value != value or value < low or value > high:  # NaN or out of range
        return default
    return value


def _env_int(name: str, default: int, *, low: int) -> int:
    try:
        value = int(os.environ.get(name) or default)
    except ValueError:
        return default
    return value if value >= low else default


def memory_min_score() -> float:
    """Relevance floor for memory retrieval (``AGENT_MEMORY_MIN_SCORE``).

    Memory is user-scoped and small, so a plain top-k always returns *some*
    records — a dog's name and a favourite colour were injected into a salary
    question and the model answered with them. A floor keeps unrelated records
    out instead of relying on the model to ignore them. Similarity is cosine, so
    the scale is the same on both backends.
    """
    return _env_float("AGENT_MEMORY_MIN_SCORE", 0.5, low=0.0, high=1.0)


def memory_max_entries() -> int:
    """How many memory records are injected per model call (``AGENT_MEMORY_MAX_ENTRIES``)."""
    return _env_int("AGENT_MEMORY_MAX_ENTRIES", 3, low=1)


def memory_over_fetch_factor() -> float:
    """Over-fetch multiplier used when a score floor is set (``AGENT_MEMORY_OVER_FETCH``)."""
    return _env_float("AGENT_MEMORY_OVER_FETCH", 2.0, low=1.0, high=10.0)


def memory_entry_max_chars() -> int:
    """Per-record cap in the injected block (``AGENT_MEMORY_ENTRY_MAX_CHARS``)."""
    return _env_int("AGENT_MEMORY_ENTRY_MAX_CHARS", 600, low=80)


def _mem_sk(mem_id: str) -> str:
    return f"{_MEM_PREFIX}{mem_id}"


def _entry(content: str, metadata: dict[str, Any], store_name: str) -> Any:
    """Construct a Strands ``MemoryEntry`` defensively across SDK versions."""
    from strands.memory.types import MemoryEntry

    try:
        fields = {field.name for field in dataclasses.fields(MemoryEntry)}
    except TypeError:
        return MemoryEntry(content)  # type: ignore[call-arg]
    kwargs: dict[str, Any] = {}
    if "content" in fields:
        kwargs["content"] = content
    if "metadata" in fields:
        kwargs["metadata"] = metadata
    if "store_name" in fields:
        kwargs["store_name"] = store_name
    return MemoryEntry(**kwargs)  # type: ignore[call-arg]


class DynamoMemoryStore:
    """Per-user durable memory (local development + tests).

    Mirrors the deployed AgentCore store's user scope: records are not scoped by
    agent, so any agent/workflow of the same user recalls them.
    """

    def __init__(self, user_id: str) -> None:
        self._user_id = user_id
        self.name = "user_memory"
        self.description = "Durable facts, preferences and past decisions about the user."
        self.max_search_results = memory_max_entries()
        self.writable = True
        self.extraction = False

    def _store(self):
        return vector_store(Storage())

    def _embed(self, text: str, input_type: str) -> list[float]:
        vectors = embed_texts([text], load_embed_config(), input_type=input_type)
        return vectors[0] if vectors else []

    async def search(
        self, query: str, options: dict[str, Any] | None = None
    ) -> list[Any]:
        query = (query or "").strip()
        if not query:
            return []
        vector = self._embed(query, "query")
        if not vector:
            return []
        want = self.max_search_results
        options = options or {}
        # Respect a per-call cap (the injection path passes max_entries).
        if isinstance(options, dict) and isinstance(
            options.get("max_search_results"), int
        ):
            want = int(options["max_search_results"])
        floor = memory_min_score()
        # Over-fetch so a floor cannot starve the result set, exactly as the
        # managed store does when `min_score` is configured.
        fetch = max(want, int(want * memory_over_fetch_factor())) if floor > 0 else want
        matches = self._store().query(
            self._user_id,
            vector,
            fetch,
            filters={"status": "memory"},
        )
        entries: list[Any] = []
        for match in matches:
            if floor > 0 and float(match.score or 0.0) < floor:
                continue
            content = str((match.metadata or {}).get("text") or "").strip()
            if not content:
                continue
            entries.append(
                _entry(content, {"score": match.score, "memId": match.key}, self.name)
            )
            if len(entries) >= want:
                break
        return entries

    async def add(self, content: str, metadata: dict[str, Any] | None = None) -> str:
        content = (content or "").strip()
        if not content:
            return ""
        mem_id = uuid.uuid4().hex
        vector = self._embed(content, "document")
        if vector:
            self._store().upsert(
                self._user_id,
                [
                    VectorRecord(
                        key=f"mem#{mem_id}",
                        vector=vector,
                        filterable={"status": "memory", "memId": mem_id},
                        non_filterable={"text": content, "kind": "memory"},
                    )
                ],
            )
        table().put_item(
            Item={
                "pk": user_pk(self._user_id),
                "sk": _mem_sk(mem_id),
                "entity": "agentMemory",
                "memId": mem_id,
                "userId": self._user_id,
                "content": content,
                "metadata": metadata or {},
                "createdAt": now_iso(),
            }
        )
        return mem_id


def _extraction_config() -> Any:
    """Extract after every invocation so a fact is recallable immediately.

    The default Strands cadence is every 5 turns, which makes "remember this"
    feel broken; the extra ``create_event`` calls are the cost of immediacy.
    """
    try:
        from strands.memory import ExtractionConfig
        from strands.memory.extraction.triggers import InvocationTrigger

        return ExtractionConfig(trigger=[InvocationTrigger()])
    except Exception:  # noqa: BLE001 - fall back to the SDK default cadence
        return True


def _memory_injection_query(context: Any) -> str:
    """Search memory for what the *user* asked, on every model call.

    Strands' default derives the query from the most recent *assistant* message on
    a non-user turn (a tool-result turn). In a tool loop that message is a tool-use
    step carrying no text at all, so the derived query was empty and injection was
    skipped — precisely on the call that writes the answer. Anchoring to the latest
    user ask keeps retrieval on-topic for every call in the run.
    """
    for message in reversed(context.messages or []):
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str):
            text = content
        else:
            text = "\n".join(
                str(block.get("text") or "")
                for block in (content or [])
                if isinstance(block, dict)
            )
        text = text.strip()
        if text:
            # A run's input can carry folded plan text and attachments; a query
            # only has to be representative, and the embedder has a token limit.
            return text[:2000]
    return ""


def _search_cache_key(query: str, options: Any) -> str:
    """A stable key for one search request (query + its options)."""
    try:
        opts = json.dumps(options, sort_keys=True, default=str) if options else ""
    except Exception:  # noqa: BLE001 - an unhashable option must not skip caching
        opts = str(options)
    return f"{query}\x00{opts}"


@functools.lru_cache(maxsize=1)
def _run_cached_manager_class() -> Any:
    """The ``MemoryManager`` subclass that memoizes searches for one run.

    Built once, lazily, so importing the runtime stays free of the agent SDK
    until a run actually builds a manager.
    """
    from strands.memory import MemoryManager

    class _RunCachedMemoryManager(MemoryManager):
        """A ``MemoryManager`` that answers a repeated search once.

        Injection renders memory on **every** model call, always with the same
        query (the user's latest ask), so an un-memoized run embeds and searches
        the user's memory once per LLM call in the tool loop — six searches for a
        six-step run, all identical. A query's results cannot change within a
        run, so the first result is reused. The cache dies with the manager, so
        the next run reads fresh.

        The *manager* is wrapped, not the store, because the injection path and
        the ``search_memory`` tool both reach the stores through
        ``MemoryManager.search``. A write clears the cache, so a fact added
        mid-run is visible to a later search in that run.
        """

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self._run_search_cache: dict[str, list[Any]] = {}

        async def search(self, query: str, options: Any = None) -> list[Any]:
            key = _search_cache_key(query, options)
            cached = self._run_search_cache.get(key)
            if cached is None:
                cached = await super().search(query, options)
                self._run_search_cache[key] = cached
            return cached

        async def add(self, content: str, options: Any = None, **kwargs: Any) -> Any:
            self._run_search_cache.clear()
            return await super().add(content, options, **kwargs)

    return _RunCachedMemoryManager


def _run_cached_manager(*, stores: list[Any], **kwargs: Any) -> Any:
    """Build a run-scoped manager over ``stores`` (see the class docstring)."""
    return _run_cached_manager_class()(stores=stores, **kwargs)


def _injection_format(context: Any) -> str:
    """Render a capped, escaped ``<memory>`` block.

    The SDK default renders every entry at full length. A stored extraction can
    be a paragraph, and the block is re-sent on every model call, so the cap
    keeps one verbose record from crowding out the tool evidence the answer is
    supposed to be built from.
    """
    entries = getattr(context, "entries", None) or []
    limit = memory_entry_max_chars()
    items: list[str] = []
    for entry in entries:
        content = str(getattr(entry, "content", "") or "").strip()
        if not content:
            continue
        if len(content) > limit:
            content = content[:limit].rstrip() + "…"
        store = str(getattr(entry, "store_name", "") or "")
        source = f' source="{html.escape(store, quote=True)}"' if store else ""
        items.append(f"<entry{source}>{html.escape(content)}</entry>")
    if not items:
        return ""
    return "<memory>\n" + "\n".join(items) + "\n</memory>"


def memory_previews(entries: list[Any], *, limit: int | None = None) -> list[dict[str, Any]]:
    """Small renderable previews of the records injected into a run.

    The run card shows these, because injected memory was previously invisible:
    an answer that read like hallucination was actually a memory block being
    recited, and there was no frame, log or trace that said so.
    """
    cap = memory_entry_max_chars() if limit is None else limit
    previews: list[dict[str, Any]] = []
    for entry in entries or []:
        text = str(getattr(entry, "content", "") or "").strip()
        if not text:
            continue
        metadata = getattr(entry, "metadata", None) or {}
        raw_score = metadata.get("score", metadata.get("_score"))
        try:
            score = round(float(raw_score), 3) if raw_score is not None else None
        except (TypeError, ValueError):
            score = None
        previews.append(
            {
                "text": text[:cap],
                "score": score,
                "store": str(getattr(entry, "store_name", "") or ""),
            }
        )
    return previews


def memory_injection_config() -> Any:
    """The injection policy for every run: every model call, user-anchored query.

    Not Strands' defaults. ``userTurn`` injects only into the latest user ask, and
    the default query comes from the previous *assistant* step on any other turn —
    which in a tool loop is a tool-use with no text, so a run that searched a
    knowledge base wrote its final answer having never seen the memory and
    reported "I couldn't find it" while the block held the fact.

    Two additions on top of the cadence: ``max_entries`` bounds how many records
    ride on each call, and the formatter caps each record. Relevance is bounded
    in the store (``min_score``), because top-k on a small store always returns
    something — which is how a favourite colour reached a salary answer.

    One owner, so the runtime and its tests cannot drift apart.
    """
    from strands.memory import MemoryInjectionConfig

    return MemoryInjectionConfig(
        trigger="everyTurn",
        query=_memory_injection_query,
        max_entries=memory_max_entries(),
        format=_injection_format,
    )


def build_memory_manager(config: RuntimeConfig, user_id: str, *, session_id: str) -> Any:
    """Build the Strands ``MemoryManager`` for this run.

    **AgentCore Memory is the only production backend.** ``AGENT_MEMORY_BACKEND=dynamo``
    selects the in-app :class:`DynamoMemoryStore`, but that path exists solely for
    local development and tests — a deployed runtime always uses the managed
    service, and a missing ``AGENTCORE_MEMORY_ID`` is a hard error here (the run
    loop degrades gracefully around it).
    """
    injection = memory_injection_config()

    if config.memory_backend == core_memory.MEMORY_DYNAMO:
        return _run_cached_manager(
            stores=[DynamoMemoryStore(user_id)],
            add_tool_config=True,
            injection=injection,
        )

    if not config.memory_id:
        raise RuntimeError(
            "AGENTCORE_MEMORY_ID is not configured; AgentCore Memory is required"
        )

    from bedrock_agentcore.memory.integrations.strands.memorystore import (
        AgentCoreMemoryStore,
    )

    # The user is the actor and the namespace is user-scoped (no session/agent
    # component), so every agent and workflow of this user shares one memory and
    # recall works across sessions. The read target must match the strategy
    # namespace templates provisioned in Terraform (`/users/{actorId}/...`).
    store = AgentCoreMemoryStore(
        memory_id=config.memory_id,
        actor_id=user_id,
        session_id=session_id,
        namespace_path="/users/{actorId}/",
        name="user_memory",
        description="Durable facts, preferences and past decisions about the user.",
        region_name=core_memory.region(),
        writable=True,
        extraction=_extraction_config(),
        max_search_results=memory_max_entries(),
        # Client-side relevance floor: AgentCore returns the top-k whatever their
        # score, so without this an unrelated preference is injected into every
        # call whenever the store has few records.
        min_score=memory_min_score(),
        over_fetch_factor=memory_over_fetch_factor(),
    )
    # ``add_tool_config`` stays off: ``AgentCoreMemoryStore`` has ``add_messages``
    # (server-side extraction) but no ``add``, so enabling the add tool raises.
    # The search tool and passive memory injection are on by default.
    return _run_cached_manager(stores=[store], injection=injection)


def memory_enabled(user_id: str) -> bool:
    """Whether memory is on for this user (workspace default: on)."""
    return core_memory.memory_enabled(user_id)


#: The tool name a manager registers for on-demand saves (Dynamo backend).
MEMORY_ADD_TOOL = "add_memory"


def memory_can_save(manager: Any) -> bool:
    """Whether this manager exposes an on-demand save tool.

    The Dynamo backend registers ``add_memory``; the AgentCore store only has
    ``add_messages`` (server-side extraction), so a run on it has no save tool
    the model could call — and the system prompt must not promise one.
    """
    if manager is None:
        return False
    for tool in getattr(manager, "tools", None) or []:
        if str(getattr(tool, "tool_name", "") or "") == MEMORY_ADD_TOOL:
            return True
    return False


def save_memories(user_id: str, entries: list[str], *, kind: str = "preference") -> dict[str, Any]:
    """Write each entry as its own durable record.

    Every entry is attempted independently, so one bad sentence does not lose the
    rest, and every failure is reported rather than raised — the tool's caller is
    a model, and a raised exception would surface as a broken run.
    """
    items = [str(entry).strip() for entry in (entries or []) if str(entry).strip()]
    if not items:
        return {"saved": 0, "error": "entries is required"}
    stored: list[str] = []
    errors: list[str] = []
    for item in items:
        try:
            result = core_memory.save_record(user_id, item, kind=kind)
        except Exception as exc:  # noqa: BLE001 - report, never raise at the model
            errors.append(f"{item[:60]}: {exc}")
            continue
        if result.get("failed"):
            errors.append(f"{item[:60]}: memory write failed")
            continue
        stored.append(str(result.get("id") or ""))
    payload: dict[str, Any] = {"saved": len(stored)}
    if errors:
        payload["error"] = "; ".join(errors)
    return payload


def build_save_memory_tool(user_id: str) -> Any:
    """A Strands tool that writes one durable memory record, or ``None``.

    The managed store has no ``add``: it only ingests whole invocations
    (``add_messages``) and then waits for **asynchronous** extraction, so a
    "remember this" cannot be confirmed inside the conversation. This tool writes
    the consolidated record directly, which is recallable within seconds.

    Returns ``None`` for the local Dynamo backend, where the manager already
    registers its own ``add_memory`` — two tools with one name would collide, and
    the local store's write path is already synchronous.
    """
    if not core_memory.is_agentcore():
        return None
    from strands import tool

    def add_memory(entries: list[str], kind: str = "preference") -> str:
        """Remember something about the user, permanently.

        Use whenever the user asks you to remember, note, keep or note down
        something about themselves — a preference, a fact, a decision ("my
        favourite colour is red and white", "I work at Acme", "we settled on the
        Mumbai launch date"). Save it here and not as a file or a knowledge-base
        document.

        Args:
            entries: One or more self-contained sentences about the user, written
                in the third person so they still make sense on their own. Keep
                each one short.
            kind: "preference" for what the user likes, wants or prefers;
                "fact" for anything else true about them.

        Returns:
            A JSON summary of what was stored.
        """
        return json.dumps(save_memories(user_id, entries, kind=kind))

    return tool(add_memory)


def build_forget_tool(user_id: str) -> Any:
    """A Strands tool that lets the user erase a memory by asking the agent."""
    from strands import tool

    def forget_memory(query: str) -> str:
        """Forget a stored memory about the user.

        Use when the user asks you to forget or delete something you remember
        about them. Searches the user's memory for the best match and permanently
        removes it.

        Args:
            query: What to forget, described in natural language.

        Returns:
            A JSON summary with the number of memories removed.
        """
        text = (query or "").strip()
        if not text:
            return json.dumps({"deleted": 0, "message": "query is required"})
        try:
            found = core_memory.list_records(user_id, limit=5, query=text)
            records = found.get("records") or []
            if not records:
                return json.dumps({"deleted": 0, "message": "no matching memory"})
            target = records[0]
            namespace = (target.get("namespaces") or [core_memory.user_namespace(user_id)])[0]
            core_memory.delete_record(user_id, str(target.get("id") or ""), namespace)
            return json.dumps(
                {"deleted": 1, "memory": str(target.get("text") or "")[:200]}
            )
        except Exception as exc:  # noqa: BLE001 - surface the failure to the model
            return json.dumps({"deleted": 0, "error": str(exc)})

    return tool(forget_memory)


def build_guard(checker: Any) -> Callable[[str, dict[str, Any]], tuple[bool, str]]:
    """Build the tool-call admission callable used by ``build_tools``.

    ``checker`` is a ``(tool_name, arguments) -> (allowed, reason)`` callable (the
    AgentCore Policy evaluator). With no checker every call is admitted (policy is
    opt-in per deployment); a checker that raises fails **closed**, so a broken
    policy can never silently open up.
    """
    if checker is None:
        return lambda _name, _args: (True, "")
    evaluator = checker

    def guard(tool_name: str, arguments: dict[str, Any]) -> tuple[bool, str]:
        try:
            return evaluator(tool_name, arguments)
        except Exception as exc:  # noqa: BLE001 - fail closed
            return False, f"policy evaluation failed: {exc}"

    return guard
