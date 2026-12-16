"""Build Strands tools for an agent from its MCP-server + knowledge selection.

Every Lambda-backed server (``code-interpreter``, ``http-fetch``, ``storage``,
``browser``, custom tools, remote servers) and knowledge retrieval are called over
the shared ``core.mcp_client`` **direct-invoke** transport: it carries the caller's
``userId`` in the payload and returns the server's real JSON-RPC result. The
AgentCore Gateway is used for exactly one thing — the built-in Web Search
connector — because that connector has no Lambda behind it and needs no identity.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Callable

from core import mcp_client

from agentflow.config import RuntimeConfig


def _slug(value: str, fallback: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", (value or "").lower()).strip("-")
    return slug or fallback


def registered_tool_names(agent: Any) -> list[str]:
    """Every tool the agent can actually call, read from its own registry.

    The planner may only name tools the run offers, and the MCP ``tools`` list is
    not the whole set: the memory manager registers ``search_memory`` /
    ``add_memory`` on the agent through Strands' plugin registry, and skills add
    their own activation tool. Planning from the registry is what lets the
    planner route "remember this" to ``add_memory`` instead of the only
    persistence tool it can otherwise see (a storage file). Best-effort: an
    unreadable registry returns an empty list so planning still proceeds.
    """
    registry = getattr(agent, "tool_registry", None)
    if registry is None:
        return []
    try:
        specs = registry.get_all_tool_specs()
    except Exception:  # noqa: BLE001 - a registry probe must never break a run
        return []
    names: list[str] = []
    for spec in specs or []:
        name = str((spec or {}).get("name") or "") if isinstance(spec, dict) else ""
        if name:
            names.append(name)
    return names


def _tool_specs(function: str, user_id: str) -> list[dict[str, Any]]:
    _, response = mcp_client.list_tools(function, user_id)
    result = (response or {}).get("result") or {}
    tools = result.get("tools")
    return tools if isinstance(tools, list) else []


def _text_of(response: dict[str, Any]) -> str:
    """Flatten a JSON-RPC response into the text the model reads.

    A JSON-RPC **error** becomes readable text, never an empty string: an empty
    tool result is indistinguishable from "the tool returned nothing", which
    hides a broken server from the model, the run timeline and the operator.
    Every failure mode that used to look like silence (wrong transport, missing
    identity, unknown tool) is surfaced here instead.
    """
    error = (response or {}).get("error")
    if isinstance(error, dict) and (error.get("message") or error.get("code") is not None):
        return f"MCP error {error.get('code')}: {error.get('message') or 'unknown error'}"
    result = (response or {}).get("result") or {}
    content = result.get("content")
    if isinstance(content, list):
        texts = [
            block.get("text", "")
            for block in content
            if isinstance(block, dict) and block.get("text")
        ]
        if texts:
            return "\n".join(texts)
    if "text" in result:
        return str(result["text"])
    return json.dumps(result) if result else ""


def _make_tool(
    name: str,
    description: str,
    fn: Callable[[dict[str, Any]], str],
    input_schema: dict[str, Any] | None = None,
) -> Any:
    """Build a Strands tool from an MCP tool spec.

    The wrapper accepts ``**kwargs`` and forwards them to the MCP call; the real
    JSON schema is passed through ``inputSchema`` so the model sees the correct
    arguments (a ``**kwargs`` signature alone produces a bogus schema).
    """
    from strands import tool as strands_tool

    def implementation(**kwargs: Any) -> str:
        return fn(kwargs)

    # Keep the exact MCP tool name (hyphens are valid OpenAI function-name
    # characters) so the UI shows the same name the server exposes. Names with
    # characters the model API rejects (e.g. the ``/`` in remote ``slug/tool``)
    # fall back to a sanitized form.
    tool_name = name if re.fullmatch(r"[a-zA-Z0-9_-]+", name) else re.sub(r"[^a-zA-Z0-9_-]", "_", name)
    # ``__name__`` drives Strands' internal Pydantic model name, so it must be a
    # valid identifier even when the public tool name contains hyphens.
    implementation.__name__ = re.sub(r"[^a-zA-Z0-9_]", "_", tool_name)
    implementation.__doc__ = description or f"Call the {name} tool."
    tool = strands_tool(
        implementation,
        name=tool_name,
        description=implementation.__doc__,
        inputSchema=input_schema or {"type": "object", "properties": {}},
    )
    # Strands builds its input-validation model from the wrapper's ``**kwargs``
    # signature, which would demand a single ``kwargs`` field and mangle the real
    # arguments. The MCP ``inputSchema`` is the actual contract, so bypass the
    # signature validation and forward the model's arguments verbatim.
    tool._metadata.validate_input = (  # type: ignore[attr-defined]
        lambda tool_input, *_args, **_kwargs: dict(tool_input)
    )
    return tool


def _number_sources(text: str, counter: dict[str, int]) -> str:
    """Tag every source in a tool result with a run-global ``index``.

    Knowledge search returns a ``sources`` list and web search a ``results``
    list; each item gets the next number so the model can cite it inline as
    ``[n]`` and the UI can show the same number.
    """
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        return text
    if not isinstance(payload, dict):
        return text

    changed = False
    index_by_doc: dict[tuple[Any, Any], int] = {}
    for key in ("sources", "results"):
        items = payload.get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("index") is None:
                counter["n"] += 1
                item["index"] = counter["n"]
                changed = True
            document_id = item.get("documentId")
            if document_id is not None:
                index_by_doc[(document_id, item.get("page"))] = item["index"]

    # Mirror the citation number onto the matching content chunks so the model
    # sees the same number next to the text it is citing.
    chunks = payload.get("chunks")
    if isinstance(chunks, list) and index_by_doc:
        for chunk in chunks:
            if not isinstance(chunk, dict) or chunk.get("index") is not None:
                continue
            match = index_by_doc.get((chunk.get("documentId"), chunk.get("page")))
            if match is not None:
                chunk["index"] = match
                changed = True

    return json.dumps(payload, default=str) if changed else text


def _tool_selected(
    selected: list[str] | None,
    tool_name: str,
    prefix: str,
    source: str,
) -> bool:
    """Whether a server's tool is enabled by the agent's ``tools`` selection.

    ``None`` means the whole server. The builder lists a remote connection's
    tools by their original names (``GET /v1/mcp/connections/{id}/tools``),
    while the remote aggregator exposes them namespaced as ``<slug>/<tool>``
    — accept either form so a specific-tool selection actually exposes them.
    """
    if selected is None:
        return True
    if tool_name in selected:
        return True
    if source in ("mcp", "custom") and prefix and tool_name.startswith(f"{prefix}/"):
        return tool_name[len(prefix) + 1 :] in selected
    return False


def _mcp_caller(
    function: str,
    user_id: str,
    tool_name: str,
    counter: dict[str, int],
    guard: Callable[[str, dict[str, Any]], tuple[bool, str]] | None = None,
) -> Callable[[dict[str, Any]], str]:
    def call(arguments: dict[str, Any]) -> str:
        if guard is not None:
            allowed, reason = guard(tool_name, arguments)
            if not allowed:
                return f"Blocked by policy: {reason}"
        try:
            _, response = mcp_client.call_tool(function, user_id, tool_name, arguments)
        except mcp_client.McpClientError as exc:
            # A transport failure must reach the model as text, not as an
            # exception that ends the run or an empty result it cannot explain.
            return f"{tool_name} failed: {exc}"
        return _number_sources(_text_of(response), counter)

    return call


def _knowledge_caller(
    function: str,
    user_id: str,
    tool_name: str,
    knowledge_names: list[str],
    rerank: bool,
    counter: dict[str, int],
    guard: Callable[[str, dict[str, Any]], tuple[bool, str]] | None = None,
    graph: bool | None = None,
) -> Callable[[dict[str, Any]], str]:
    """Call a knowledge MCP tool scoped to the agent's attached KBs.

    The agent cannot query knowledge bases it did not attach: the KB names are
    always injected, overriding whatever the model passes.
    """

    def call(arguments: dict[str, Any]) -> str:
        payload = dict(arguments)
        payload["knowledgeBaseNames"] = knowledge_names
        if tool_name == "search-user-knowledge-bases":
            payload["rerank"] = rerank
            if graph is not None:
                # An explicit request only ever *forces* graph-first; the
                # knowledge base's own retrieval mode decides otherwise, so a
                # graph base is never silently downgraded to hybrid.
                payload["graph"] = bool(graph)
        if guard is not None:
            allowed, reason = guard(tool_name, payload)
            if not allowed:
                return f"Blocked by policy: {reason}"
        try:
            _, response = mcp_client.call_tool(function, user_id, tool_name, payload)
        except mcp_client.McpClientError as exc:
            return f"{tool_name} failed: {exc}"
        return _number_sources(_text_of(response), counter)

    return call


_WEB_SEARCH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {
            "type": "string",
            "description": (
                "Required. Natural-language description of the information you "
                "want (max 200 characters)."
            ),
        },
        "maxResults": {
            "type": "integer",
            "minimum": 1,
            "maximum": 25,
            "description": "How many ranked sources to return (1-25).",
        },
        "excludeDomains": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Domains to exclude from the results.",
        },
        "publishedAfter": {
            "type": "string",
            "description": (
                "Only return pages published on or after this date, ISO-8601 "
                "UTC (e.g. '2026-11-01' or '2026-11-01T00:00:00Z'). Use it for "
                "'latest', 'this week', 'since…' questions — results are ranked "
                "by relevance, so without a bound an older page can win."
            ),
        },
        "publishedBefore": {
            "type": "string",
            "description": (
                "Only return pages published on or before this date, ISO-8601 "
                "UTC. A date without a time includes that whole day."
            ),
        },
    },
    "required": ["query"],
}


class WebSearchArgsError(ValueError):
    """The model asked for a date bound the connector would reject."""


_DATE_ONLY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _published_date(value: Any, field: str) -> tuple[str, datetime] | None:
    """Validate one ISO-8601 bound; return it connector-ready.

    The connector takes inclusive ISO-8601 **UTC** bounds. A date-only value is
    kept as a date (a date-only ``to`` covers that whole day; a date-only
    ``from`` means midnight UTC), while a timestamp is normalized to UTC with a
    ``Z`` suffix so an offset the model happened to use cannot be rejected.
    Failing here lets the agent correct itself in the same turn instead of
    losing the search to a connector ``ValidationException``.
    """
    text = str(value or "").strip()
    if not text:
        return None
    try:
        if _DATE_ONLY.match(text):
            parsed = datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            return text, parsed
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise WebSearchArgsError(
            f"{field} must be an ISO-8601 date or timestamp (e.g. 2026-11-01)"
        ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    normalized = parsed.astimezone(timezone.utc)
    return normalized.strftime("%Y-%m-%dT%H:%M:%SZ"), normalized


def _web_search_args(arguments: dict[str, Any]) -> dict[str, Any]:
    """Map tool arguments onto the AgentCore WebSearch connector input.

    The connector takes request-level filters as ``filters.domainFilter`` and
    ``filters.publishedDateFilter`` (``from``/``to``, both inclusive) — the
    fields behind ``excludeDomains`` / ``publishedAfter`` / ``publishedBefore``.
    """
    args: dict[str, Any] = {"query": str(arguments.get("query") or "").strip()[:200]}
    raw = arguments.get("maxResults", arguments.get("numResults"))
    try:
        if raw is not None:
            args["maxResults"] = max(1, min(int(raw), 25))
    except (TypeError, ValueError):
        pass

    filters: dict[str, Any] = {}
    excludes = arguments.get("excludeDomains")
    if isinstance(excludes, list):
        clean = [str(domain).strip() for domain in excludes if str(domain).strip()]
        if clean:
            filters["domainFilter"] = {"exclude": clean}

    start = _published_date(arguments.get("publishedAfter"), "publishedAfter")
    end = _published_date(arguments.get("publishedBefore"), "publishedBefore")
    if start and end and start[1] > end[1]:
        raise WebSearchArgsError("publishedAfter must not be later than publishedBefore")
    published: dict[str, str] = {}
    if start:
        published["from"] = start[0]
    if end:
        published["to"] = end[0]
    if published:
        filters["publishedDateFilter"] = published

    if filters:
        args["filters"] = filters
    return args


def _web_search_tool(
    gateway_url: str,
    session_id: str,
    gateway_tool: str,
    gateway_region: str,
    counter: dict[str, int],
    guard: Callable[[str, dict[str, Any]], tuple[bool, str]] | None,
) -> Any:
    """The gateway's built-in Web Search connector, as one Strands tool."""

    def call(arguments: dict[str, Any]) -> str:
        try:
            args = _web_search_args(arguments)
        except WebSearchArgsError as exc:
            return json.dumps(
                {"error": {"code": "invalid_request", "message": str(exc)}}
            )
        if not args.get("query"):
            return json.dumps({"error": {"code": "invalid_request", "message": "query is required"}})
        if guard is not None:
            allowed, reason = guard("web-search", args)
            if not allowed:
                return f"Blocked by policy: {reason}"
        response = mcp_client.gateway_call_tool(
            gateway_url, session_id, gateway_tool, args, region=gateway_region or None
        )
        return _number_sources(_text_of(response), counter)

    return _make_tool(
        "web-search",
        (
            "Search the public web for current information via Amazon Bedrock "
            "AgentCore Web Search. Returns ranked sources with titles, URLs, "
            "publication dates and snippets. Describe what you want in natural "
            "language. For anything time-sensitive ('latest', 'this week', "
            "'since 2025') pass publishedAfter (and publishedBefore) — results "
            "are ranked by relevance, not recency."
        ),
        call,
        _WEB_SEARCH_SCHEMA,
    )


def build_tools(
    config: RuntimeConfig,
    user_id: str,
    agent_config: dict[str, Any],
    knowledge_names: list[str],
    counter: dict[str, int] | None = None,
    guard: Callable[[str, dict[str, Any]], tuple[bool, str]] | None = None,
    session_id: str = "",
) -> list[Any]:
    """Build the Strands tools for an agent.

    ``guard`` (built by :func:`agentflow.memory.build_guard`) is the AgentCore
    Policy admission check; when present every tool call is evaluated before the
    MCP server is invoked, and a denial is returned to the model as a policy error.
    """
    tools: list[Any] = []
    # Lambda-backed MCP servers are always invoked directly. The AgentCore
    # Gateway cannot serve them: a Lambda target is reached with the tool's
    # *arguments* as the event (the tool name rides in the Lambda client context),
    # the gateway exposes only the tools written in the target's inline schema
    # rather than the server's own `tools/list`, and it carries no user identity.
    # Our MCP servers read a JSON-RPC envelope plus `userId`, so routing them
    # through the gateway returned "Invalid Request"/"tool not found" for every
    # call. The gateway is used for the built-in Web Search connector below, where
    # it is the only transport and no identity is needed.
    gateway_url = config.gateway_url if config.mcp_transport == "gateway" else ""
    # Run-global citation counter: every source across every tool call gets the
    # next number, so the model's inline ``[n]`` matches the UI's source list.
    # A workflow passes one shared counter so citations stay globally numbered
    # across every agent node.
    if counter is None:
        counter = {"n": 0}

    if knowledge_names and config.knowledge_function:
        rerank = bool(agent_config.get("knowledgeRerank"))
        # A Graph-mode knowledge base answers graph-first on its own: the mode
        # decides. The agent/run toggle only *forces* it on, so an unset toggle is
        # ``None`` ("let the knowledge base decide") rather than an explicit
        # hybrid opt-out — otherwise every agent would silently downgrade a graph
        # knowledge base to plain hybrid search.
        graph = True if agent_config.get("knowledgeGraphRag") else None
        # Expose the knowledge server's real tools under their exact names
        # (``get-user-knowledge-bases`` + ``search-user-knowledge-bases``),
        # scoped to the agent's attached knowledge bases.
        for spec in _tool_specs(config.knowledge_function, user_id):
            tool_name = str(spec.get("name") or "")
            if tool_name not in ("get-user-knowledge-bases", "search-user-knowledge-bases"):
                continue
            schema = spec.get("inputSchema")
            if not isinstance(schema, dict):
                schema = {"type": "object", "properties": {}}
            tools.append(
                _make_tool(
                    tool_name,
                    str(spec.get("description") or ""),
                    _knowledge_caller(
                        config.knowledge_function,
                        user_id,
                        tool_name,
                        knowledge_names,
                        rerank,
                        counter,
                        guard,
                        graph,
                    ),
                    schema,
                )
            )

    for server in agent_config.get("servers") or []:
        source = str(server.get("source") or "")
        server_id = str(server.get("id") or "")
        if source == "builtin" and server_id == "web-search":
            # Web Search is the AgentCore Gateway built-in connector — no MCP
            # Lambda and no model access. Prefer its dedicated gateway (which may
            # be in another Region); fall back to the main gateway. There is
            # deliberately no direct-invoke fallback.
            web_search_url = config.web_search_gateway_url or gateway_url
            if web_search_url:
                tools.append(
                    _web_search_tool(
                        web_search_url,
                        session_id,
                        config.web_search_gateway_tool,
                        config.web_search_gateway_region,
                        counter,
                        guard,
                    )
                )
            continue
        if source == "builtin" and server_id == "code-interpreter":
            function = config.code_interpreter_function
        elif source == "builtin" and server_id == "http-fetch":
            function = config.http_fetch_function
        elif source == "builtin" and server_id == "storage":
            function = config.storage_function
        elif source == "builtin" and server_id == "browser":
            function = config.browser_function
        elif source == "custom":
            # User-defined Playground tools; the server id is the tool namespace.
            function = config.custom_tools_function
        elif source == "mcp":
            function = config.remote_function
        else:
            continue
        if not function:
            continue

        selected = server.get("tools")
        # Custom tools are namespaced by the server slug (== its id); remote
        # tools by the slug of the connection's display name.
        prefix = server_id if source == "custom" else _slug(str(server.get("name") or ""), "")
        for spec in _tool_specs(function, user_id):
            tool_name = str(spec.get("name") or "")
            if not tool_name:
                continue
            if selected is not None:
                if not _tool_selected(selected, tool_name, prefix, source):
                    continue
            elif source in ("mcp", "custom") and prefix and not tool_name.startswith(
                f"{prefix}/"
            ):
                continue
            schema = spec.get("inputSchema")
            if not isinstance(schema, dict):
                schema = {"type": "object", "properties": {}}
            tools.append(
                _make_tool(
                    tool_name,
                    str(spec.get("description") or ""),
                    _mcp_caller(
                        function,
                        user_id,
                        tool_name,
                        counter,
                        guard,
                    ),
                    schema,
                )
            )

    return tools
