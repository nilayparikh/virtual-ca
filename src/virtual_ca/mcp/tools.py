"""MCP tool surface: 10 strict, Serving-only tools over one :class:`VirtualCA`.

The tools reuse the existing facade/retrieval/verification/STM behavior; this
module only validates arguments, applies the MCP block content cap, and maps
anticipated failures to sanitized ``ToolError`` messages. No tool mutates the
knowledge base, and no tool exposes model reasoning.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import AfterValidator, Field, ValidationError, WithJsonSchema

from virtual_ca import __version__
from virtual_ca.app import VirtualCA
from virtual_ca.clients.llm import LLMDisabledError, LLMError
from virtual_ca.config import THINKING_LEVELS, Settings
from virtual_ca.mcp import (
    BLOCK_CONTENT_CHARS,
    MAX_REQUEST_BODY_BYTES,
    MAX_UID_CHARS,
    MCP_PATH,
)
from virtual_ca.models import ContextBlock, HardFilters, InfoPackRecord, VerificationReport
from virtual_ca.serving.context import authority_tier_for_block
from virtual_ca.serving.tools import compact_block
from virtual_ca.serving.validation import (
    MAX_MESSAGE_CHARS,
    MAX_TOP_K,
    normalize_statute_code,
    validate_non_blank,
    validate_session_id,
    validate_thinking_level,
)

logger = logging.getLogger(__name__)

TOOL_NAMES: tuple[str, ...] = (
    "ask",
    "query_context",
    "hybrid_search",
    "get_chunk",
    "get_section_neighborhood",
    "resolve_mapping",
    "create_session",
    "get_session",
    "reset_session",
    "get_stats",
)

LLM_DISABLED_MESSAGE = (
    "LLM is disabled (LLM_ENABLED=false); use query_context, hybrid_search, "
    "get_chunk or resolve_mapping (no server LLM required)."
)
SESSION_BUSY_MESSAGE = "session is already processing a turn"
FILTERS_ERROR_MESSAGE = (
    "filters support only deterministic keys statute_code, entity_type, doc_id, track, pack_id"
)

_READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)
_ASK = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
    open_world_hint=False,
)
_CREATE_SESSION = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
    open_world_hint=False,
)
_RESET_SESSION = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=True,
    idempotent_hint=True,
    open_world_hint=False,
)

# ----------------------------------------------------------------- argument types


def _question_arg(value: str) -> str:
    return validate_non_blank(value, field="question")


def _query_arg(value: str) -> str:
    return validate_non_blank(value, field="query")


def _optional_session_id(value: str | None) -> str | None:
    return None if value is None else validate_session_id(value)


def _session_id_arg(value: str) -> str:
    return validate_session_id(value)


def _optional_statute(value: str | None) -> str | None:
    return normalize_statute_code(value)


def _from_act_arg(value: str) -> str:
    normalized = normalize_statute_code(value)
    if normalized is None:
        raise ValueError("from_act must not be blank")
    return normalized


def _to_act_arg(value: str) -> str:
    normalized = normalize_statute_code(value)
    if normalized is None:
        raise ValueError("to_act must not be blank")
    return normalized


def _thinking_level_arg(value: str | None) -> str | None:
    return validate_thinking_level(value)


def validate_uid(value: str) -> str:
    """Validate a chunk/stub UID string, raising ``ValueError`` when invalid."""
    normalized = validate_non_blank(value, field="uid").strip()
    if len(normalized) > MAX_UID_CHARS:
        raise ValueError(f"uid must be at most {MAX_UID_CHARS} characters")
    return normalized


def _uid_arg(value: str) -> str:
    return validate_uid(value)


def _section_arg(value: str) -> str:
    normalized = validate_non_blank(value, field="section").strip()
    if len(normalized) > MAX_UID_CHARS:
        raise ValueError(f"section must be at most {MAX_UID_CHARS} characters")
    return normalized


Question = Annotated[
    str,
    Field(
        min_length=1,
        max_length=MAX_MESSAGE_CHARS,
        description="The income-tax question to answer.",
    ),
    AfterValidator(_question_arg),
]
QueryText = Annotated[
    str,
    Field(
        min_length=1,
        max_length=MAX_MESSAGE_CHARS,
        description="Search query text.",
    ),
    AfterValidator(_query_arg),
]
OptionalSessionId = Annotated[
    str | None,
    Field(description="Optional STM session id; omit for a one-off turn with no session memory."),
    AfterValidator(_optional_session_id),
]
SessionId = Annotated[
    str,
    Field(
        min_length=1,
        max_length=64,
        description="STM session id (letters, digits, underscore, hyphen).",
    ),
    AfterValidator(_session_id_arg),
]
OptionalStatute = Annotated[
    str | None,
    Field(description="Optional statute filter such as ITA_2025 or ITR_2026."),
    AfterValidator(_optional_statute),
]
MaxToolCalls = Annotated[
    int | None,
    Field(
        ge=0,
        description="Optional maximum tool calls in the answer reasoning loop (0 disables tools).",
    ),
]
TopK = Annotated[
    int,
    Field(ge=1, le=MAX_TOP_K, description="Maximum number of blocks/results to return."),
]
ThinkingLevel = Annotated[
    str | None,
    Field(description="Optional thinking level for the answer hot path."),
    WithJsonSchema(
        {
            "type": ["string", "null"],
            "enum": [*THINKING_LEVELS, None],
            "description": (
                "Optional thinking level (low/mid/high) selecting the configured "
                "gateway reasoning effort. Never returns reasoning."
            ),
        }
    ),
    AfterValidator(_thinking_level_arg),
]
IncludeTrace = Annotated[
    bool,
    Field(description="Include the existing execution trace (no reasoning text)."),
]
Uid = Annotated[
    str,
    Field(
        min_length=1,
        max_length=MAX_UID_CHARS,
        description="Exact chunk/stub UID such as ITA_2025:SEC:123.",
    ),
    AfterValidator(_uid_arg),
]
SectionRef = Annotated[
    str,
    Field(
        min_length=1,
        max_length=MAX_UID_CHARS,
        description="Section number such as 80C or 194J, or a UID.",
    ),
    AfterValidator(_section_arg),
]
FromAct = Annotated[
    str,
    Field(
        min_length=1,
        max_length=32,
        description="Source statute code, e.g. ITA_2025 or ITA_1961.",
    ),
    AfterValidator(_from_act_arg),
]
ToAct = Annotated[
    str,
    Field(
        min_length=1,
        max_length=32,
        description="Target statute code, e.g. ITA_1961 or ITA_2025.",
    ),
    AfterValidator(_to_act_arg),
]
Hops = Annotated[
    int,
    Field(ge=1, le=2, description="Traversal hops (default 1)."),
]
NeighborhoodInclude = Literal[
    "provisos",
    "subsections",
    "rules",
    "forms",
    "xrefs",
    "notes",
    "mapping",
    "supplements",
]
IncludeCategories = Annotated[
    list[NeighborhoodInclude] | None,
    Field(description="Optional neighborhood categories to include (default all)."),
]
Filters = Annotated[
    dict[str, str] | None,
    Field(description="Deterministic hard filters only."),
    WithJsonSchema(
        {
            "type": ["object", "null"],
            "properties": {
                "statute_code": {"type": "string"},
                "entity_type": {
                    "type": "string",
                    "enum": [
                        "section",
                        "subsection",
                        "proviso",
                        "explanation",
                        "rule",
                        "form",
                        "circular",
                        "notification",
                        "schedule",
                        "table_fact",
                        "memory_note",
                        "info_unit",
                    ],
                },
                "doc_id": {"type": "string"},
                "track": {
                    "type": "string",
                    "enum": ["statutory", "mandatory", "developmental"],
                },
                "pack_id": {"type": "string"},
            },
            "additionalProperties": False,
            "description": "Deterministic hard filters only.",
        }
    ),
]

# --------------------------------------------------------------------- payloads


def mcp_block(
    block: ContextBlock, *, max_content: int | None = BLOCK_CONTENT_CHARS
) -> dict[str, Any]:
    """Compact MCP block payload with provenance, pack fields and truncation flag."""
    content_length = len(block.markdown_content)
    effective_cap = content_length if max_content is None else max_content
    payload = compact_block(block, max_content=effective_cap)
    payload["content_truncated"] = max_content is not None and content_length > max_content
    payload.setdefault("track", block.track)
    payload.setdefault("pack_id", block.pack_id)
    payload.setdefault("revision", block.revision)
    payload.setdefault("issuer", block.issuer)
    payload.setdefault("unit_kind", block.unit_kind)
    payload.setdefault("fact_key", block.fact_key)
    payload.setdefault("anchors", list(block.anchors))
    return payload


def source_summary(block: ContextBlock) -> dict[str, Any]:
    """Provenance summary for one cited source (no content body)."""
    return {
        "uid": block.uid,
        "title": block.title,
        "statute_code": block.statute_code,
        "entity_type": block.entity_type,
        "authority_tier": block.authority_tier or authority_tier_for_block(block),
        "has_full_text": block.has_full_text,
        "stub": block.stub,
        "mapping_type": block.mapping_type,
        "effective_date": (
            block.effective_date.isoformat() if block.effective_date is not None else None
        ),
        "track": block.track,
        "pack_id": block.pack_id,
        "revision": block.revision,
    }


def verification_payload(report: VerificationReport) -> dict[str, Any]:
    """Verification report without internal check details."""
    return {
        "passed": report.passed,
        "hard_failures": [failure.model_dump(mode="json") for failure in report.hard_failures],
        "warnings": list(report.warnings),
    }


_USAGE_KEYS = (
    "prompt_tokens",
    "completion_tokens",
    "cached_tokens",
    "total_tokens",
    "llm_calls",
    "hot_path_llm_calls",
    "updater_llm_calls",
)


def usage_payload(trace: dict[str, Any]) -> dict[str, int]:
    """Normalized token/call totals from ``Answer.trace['usage']`` (zeros when absent)."""
    usage = trace.get("usage")
    payload = dict.fromkeys(_USAGE_KEYS, 0)
    if isinstance(usage, dict):
        for key in _USAGE_KEYS:
            value = usage.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                payload[key] = value
    return payload


def pack_summary(record: InfoPackRecord) -> dict[str, Any]:
    """Small read-only Information Pack summary (no large UID lists or hashes)."""
    return {
        "pack_id": record.pack_id,
        "track": record.track,
        "title": record.title,
        "revision": record.revision,
        "issuer": record.issuer,
        "unit_count": record.unit_count,
        "fact_count": record.fact_count,
        "anchor_count": record.anchor_count,
        "learned_at": record.model_dump(mode="json")["learned_at"],
    }


def limits_payload(settings: Settings) -> dict[str, Any]:
    """Advertised MCP limits (shared by ``get_stats`` and ``capabilities``)."""
    return {
        "message_chars": MAX_MESSAGE_CHARS,
        "top_k_max": MAX_TOP_K,
        "block_content_chars": BLOCK_CONTENT_CHARS,
        "max_body_bytes": MAX_REQUEST_BODY_BYTES,
        "thinking_levels": settings.thinking_level_options(),
        "default_thinking_level": settings.llm_thinking_level,
        "default_max_tool_calls": settings.serving_max_tool_calls,
    }


def _hard_filters(filters: dict[str, str] | None) -> HardFilters | None:
    if not filters:
        return None
    try:
        return HardFilters.model_validate(filters)
    except ValidationError as exc:
        raise ToolError(FILTERS_ERROR_MESSAGE) from exc


async def _acquire_turn_lock(locks: dict[str, asyncio.Lock], session_id: str) -> asyncio.Lock:
    existing = locks.get(session_id)
    if existing is not None and existing.locked():
        raise ToolError(SESSION_BUSY_MESSAGE)
    lock = existing if existing is not None else asyncio.Lock()
    locks[session_id] = lock
    await lock.acquire()
    return lock


def _release_turn_lock(locks: dict[str, asyncio.Lock], session_id: str, lock: asyncio.Lock) -> None:
    if lock.locked():
        lock.release()
    if locks.get(session_id) is lock:
        locks.pop(session_id, None)


def _strict_tool(server: MCPServer, name: str) -> None:
    """Reject unknown argument keys by making the generated arg model strict."""
    tool = server._tool_manager.get_tool(name)  # SDK has no public strict-schema hook
    if tool is None:  # pragma: no cover - registration bug
        raise RuntimeError(f"tool not registered: {name}")
    arg_model = tool.fn_metadata.arg_model
    arg_model.model_config["extra"] = "forbid"
    arg_model.model_config["arbitrary_types_allowed"] = True
    arg_model.model_rebuild(force=True)
    tool.parameters = arg_model.model_json_schema(by_alias=True)


# ------------------------------------------------------------------ registration


def register_tools(
    server: MCPServer,
    virtual_ca: VirtualCA,
    *,
    settings: Settings | None = None,
) -> dict[str, asyncio.Lock]:
    """Register the 10 MCP tools and return the shared per-session lock registry."""
    effective_settings = settings if settings is not None else virtual_ca.settings
    session_locks: dict[str, asyncio.Lock] = {}
    default_top_k = max(1, min(effective_settings.default_query_top_k, MAX_TOP_K))

    @server.tool(
        name="ask",
        title="Ask Virtual CA",
        description=(
            "Answer an Indian income-tax question with the server-side online serving agent: "
            "hybrid retrieval, bounded agentic tool loop, deterministic verification, one "
            "self-correction/repair on hard failure, and STM update when session_id is supplied. "
            "Returns the citation-grounded answer with exact [uid] citations, compact source "
            "provenance, verification status and token usage. Never returns model reasoning."
        ),
        annotations=_ASK,
        structured_output=True,
    )
    async def ask(
        question: Question,
        session_id: OptionalSessionId = None,
        top_k: TopK = default_top_k,
        statute_code: OptionalStatute = None,
        thinking_level: ThinkingLevel = None,
        max_tool_calls: MaxToolCalls = None,
        include_trace: IncludeTrace = False,
    ) -> dict[str, Any]:
        """Answer a question with a verified, cited grounded answer."""
        if not effective_settings.llm_enabled:
            raise ToolError(LLM_DISABLED_MESSAGE)
        selected_level, _effort = effective_settings.resolve_thinking_level(
            validate_thinking_level(thinking_level)
        )
        lock: asyncio.Lock | None = None
        if session_id is not None:
            lock = await _acquire_turn_lock(session_locks, session_id)
        try:
            try:
                answer = await virtual_ca.ask(
                    question,
                    top_k=top_k,
                    statute_code=statute_code,
                    session_id=session_id,
                    thinking_level=selected_level,
                    max_tool_calls=max_tool_calls,
                )
            except LLMDisabledError as exc:
                raise ToolError(LLM_DISABLED_MESSAGE) from exc
            except LLMError as exc:
                logger.warning("MCP ask failed: %s", exc)
                raise ToolError("LLM request failed") from exc
            except ValueError as exc:
                raise ToolError(str(exc)) from exc
        finally:
            if lock is not None and session_id is not None:
                _release_turn_lock(session_locks, session_id, lock)

        trace = answer.trace if isinstance(answer.trace, dict) else {}
        usage = usage_payload(trace)
        seen: set[str] = set()
        cited_uids: list[str] = []
        for citation in answer.citations:
            if citation.uid not in seen:
                seen.add(citation.uid)
                cited_uids.append(citation.uid)
        blocks_by_uid = {block.uid: block for block in answer.blocks}
        sources = [source_summary(blocks_by_uid[uid]) for uid in cited_uids if uid in blocks_by_uid]
        payload: dict[str, Any] = {
            "answer": answer.answer,
            "session_id": answer.session_id,
            "citations": cited_uids,
            "sources": sources,
            "verification": verification_payload(answer.verification),
            "warnings": list(answer.warnings),
            "llm_calls": usage["llm_calls"] or answer.llm_calls,
            "model": trace.get("model") or effective_settings.llm_model,
            "usage": usage,
            "session_updated": answer.session_id is not None,
            "stm_delta": answer.stm_delta,
        }
        if include_trace:
            payload["trace"] = trace
        return payload

    @server.tool(
        name="query_context",
        title="Query retrieval context",
        description=(
            "Deterministic context-only retrieval (no answer LLM): source-precedence-ordered "
            "blocks expanded with small-to-big (parent-document) retrieval, with provenance, "
            "has_full_text/mapping/pack flags and an optional trace. Reads a session's "
            "profile/working memory for ranking-only applicability boost when session_id is "
            "supplied but never writes STM."
        ),
        annotations=_READ_ONLY,
        structured_output=True,
    )
    async def query_context(
        question: Question,
        session_id: OptionalSessionId = None,
        top_k: TopK = default_top_k,
        statute_code: OptionalStatute = None,
        include_trace: IncludeTrace = False,
    ) -> dict[str, Any]:
        """Return context blocks for a question without calling the answer LLM."""
        try:
            result = await virtual_ca.query(
                question,
                top_k=top_k,
                statute_code=statute_code,
                session_id=session_id,
            )
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        payload: dict[str, Any] = {
            "question": result.question,
            "blocks": [mcp_block(block) for block in result.blocks],
        }
        if include_trace:
            payload["trace"] = result.trace
        return payload

    @server.tool(
        name="hybrid_search",
        title="Hybrid search",
        description=(
            "Vector + FTS5 hybrid lookup with RRF fusion and ranking-only applicability boost. "
            "Hard filters accept only statute_code, entity_type, doc_id, track and pack_id. "
            "No graph expansion or parent-document context expansion; use query_context or "
            "get_chunk for that."
        ),
        annotations=_READ_ONLY,
        structured_output=True,
    )
    async def hybrid_search(
        query: QueryText,
        top_k: TopK = default_top_k,
        filters: Filters = None,
    ) -> dict[str, Any]:
        """Search the knowledge base with deterministic hard filters only."""
        hard_filters = _hard_filters(filters)
        try:
            blocks, trace = await virtual_ca.hybrid_search(query, top_k=top_k, filters=hard_filters)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        scores = trace.get("scores") if isinstance(trace, dict) else None
        if not isinstance(scores, dict):
            scores = {}
        return {
            "query": query,
            "filters": hard_filters.items() if hard_filters is not None else {},
            "results": [{**mcp_block(block), "score": scores.get(block.uid)} for block in blocks],
            "embedding_degraded": bool(
                trace.get("embedding_degraded", False) if isinstance(trace, dict) else False
            ),
        }

    @server.tool(
        name="get_chunk",
        title="Get expanded chunk",
        description=(
            "Fetch one chunk by UID with small-to-big (parent-document) context expansion: the "
            "requested unit plus its parent and sibling sub-sections/provisos/explanations. "
            "Missing UIDs are a tool error; content is capped at 1600 characters per block."
        ),
        annotations=_READ_ONLY,
        structured_output=True,
    )
    async def get_chunk(uid: Uid) -> dict[str, Any]:
        """Fetch one UID with parent/sibling context expansion."""
        try:
            blocks = virtual_ca.get_chunk(uid)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        if not blocks:
            raise ToolError(f"chunk not found: {uid}")
        return {
            "uid": uid,
            "hydrated_uids": [block.uid for block in blocks],
            "blocks": [mcp_block(block) for block in blocks],
        }

    @server.tool(
        name="get_section_neighborhood",
        title="Get section neighborhood",
        description=(
            "Return the expanded neighborhood of a UID: parent/children/siblings, "
            "implementing rules, prescribed forms, cross-references, memory notes, mapping "
            "info and linked information pack units, with per-block relations."
        ),
        annotations=_READ_ONLY,
        structured_output=True,
    )
    async def get_section_neighborhood(
        uid: Uid,
        hops: Hops = 1,
        include: IncludeCategories = None,
    ) -> dict[str, Any]:
        """Return related material around one UID."""
        include_categories = [str(item) for item in include] if include is not None else None
        try:
            blocks, relations = virtual_ca.section_neighborhood(
                uid, hops=hops, include=include_categories
            )
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        if not blocks:
            raise ToolError(f"no chunk or node found for {uid}")
        return {
            "uid": uid,
            "hops": hops,
            "blocks": [
                {**mcp_block(block), "relations": relations.get(block.uid, [])} for block in blocks
            ],
        }

    @server.tool(
        name="resolve_mapping",
        title="Resolve section mapping",
        description=(
            "Resolve a section mapping deterministically in either direction between the "
            "current Act (ITA_2025/ITR_2026) and the prior Act (ITA_1961/ITR_1962). Returns "
            "mapped UIDs, mapping_type (direct/split/merged/new/omitted), remarks, "
            "raw_reference and has_full_text flags."
        ),
        annotations=_READ_ONLY,
        structured_output=True,
    )
    async def resolve_mapping(
        section: SectionRef,
        from_act: FromAct,
        to_act: ToAct,
    ) -> dict[str, Any]:
        """Resolve a current-vs-prior section mapping."""
        try:
            resolution = virtual_ca.resolve_mapping(section, from_act, to_act)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        payload = dict(resolution.payload)
        if payload.get("error"):
            raise ToolError(str(payload["error"]))
        payload["blocks"] = [mcp_block(block) for block in resolution.blocks]
        return payload

    @server.tool(
        name="create_session",
        title="Create session",
        description=(
            "Create a fresh STM session and return its session_id plus the serialized "
            "session state. Reuse the session_id in ask/query_context for multi-turn memory."
        ),
        annotations=_CREATE_SESSION,
        structured_output=True,
    )
    async def create_session() -> dict[str, Any]:
        """Create a new persisted STM session."""
        state = virtual_ca.session(virtual_ca.new_session_id())
        return {
            "session_id": state.session_id,
            "session": state.model_dump(mode="json"),
        }

    @server.tool(
        name="get_session",
        title="Get session",
        description=(
            "Read-only STM session lookup. Missing or expired sessions return found=false "
            "without creating or renewing a session."
        ),
        annotations=_READ_ONLY,
        structured_output=True,
    )
    async def get_session(session_id: SessionId) -> dict[str, Any]:
        """Return one persisted session state or ``found=false``."""
        state = virtual_ca.get_session(session_id)
        return {
            "session_id": session_id,
            "found": state is not None,
            "session": state.model_dump(mode="json") if state is not None else None,
        }

    @server.tool(
        name="reset_session",
        title="Reset session",
        description=(
            "Clear one STM session. Refused while that session is processing an ask turn; "
            "missing sessions return deleted=false (idempotent)."
        ),
        annotations=_RESET_SESSION,
        structured_output=True,
    )
    async def reset_session(session_id: SessionId) -> dict[str, Any]:
        """Delete one session unless it is busy."""
        existing = session_locks.get(session_id)
        if existing is not None and existing.locked():
            raise ToolError(SESSION_BUSY_MESSAGE)
        return {
            "session_id": session_id,
            "deleted": virtual_ca.reset_session(session_id),
        }

    @server.tool(
        name="get_stats",
        title="Get statistics",
        description=(
            "Read-only KB statistics, learned information pack summaries, LLM gate/model, "
            "transport mode and MCP limits. Contains no secrets."
        ),
        annotations=_READ_ONLY,
        structured_output=True,
    )
    async def get_stats() -> dict[str, Any]:
        """Return KB statistics and server capabilities."""
        return {
            "version": __version__,
            "llm_enabled": effective_settings.llm_enabled,
            "llm_model": effective_settings.llm_model,
            "transport": {
                "type": "streamable-http",
                "path": MCP_PATH,
                "stateless": True,
                "json_response": True,
            },
            "stats": virtual_ca.stats(),
            "packs": [pack_summary(record) for record in virtual_ca.list_packs()],
            "limits": limits_payload(effective_settings),
        }

    for name in TOOL_NAMES:
        _strict_tool(server, name)
    return session_locks
