"""Serving Agent tool schemas (4 strict tools) and validated execution.

Tools:
- ``resolve_mapping`` — deterministic bidirectional section mapping.
- ``get_section_neighborhood`` — parent-document-expanded parent/children/siblings,
  rules, forms, cross-references, memory notes, mapping info (unloaded sources marked
  ``has_full_text: false``).
- ``hybrid_search`` — vector + FTS5 with RRF and ranking-only applicability boost;
  deterministic hard filters only.
- ``get_chunk`` — small-to-big (parent-document) context expansion of one UID
  (parent + siblings + recursive descendants for container sections/rules).

Every tool result exposes ``has_full_text`` on every block; arguments are
strictly validated (unknown keys rejected) before execution.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from pydantic import Field, ValidationError

from virtual_ca.config import Settings
from virtual_ca.models import ContextBlock, HardFilters, TaxpayerProfile, _Model
from virtual_ca.serving.context import authority_tier_for_block
from virtual_ca.serving.retrieval import RetrievalEngine

_TOOL_DESCRIPTION_RESOLVE = (
    "Resolve a section mapping deterministically in either direction between the current "
    "Act (ITA_2025) and the prior Act (ITA_1961). Returns mapped UIDs, mapping_type "
    "(direct/split/merged/new/omitted), remarks, raw_reference and has_full_text flags."
)
_TOOL_DESCRIPTION_NEIGHBORHOOD = (
    "Return the parent-document-expanded neighborhood of a UID: parent/children/siblings, implementing "
    "rules, prescribed forms, cross-references, memory notes, mapping info and linked "
    "mandatory/developmental information pack units. Incomplete sources carry "
    "has_full_text=false."
)
_TOOL_DESCRIPTION_HYBRID = (
    "Hybrid semantic (vector) + lexical (FTS5) search over the local knowledge base with "
    "RRF fusion and ranking-only applicability boost. Hard filters support only "
    "statute_code, entity_type (section|subsection|proviso|explanation|rule|form|circular|"
    "notification|schedule|table_fact|memory_note|info_unit), doc_id, track and pack_id."
)
_TOOL_DESCRIPTION_CHUNK = (
    "Fetch one chunk by UID with small-to-big (parent-document) context expansion: the "
    "requested unit plus its parent section/sub-section, sibling provisos/explanations/"
    "sub-sections, and for a container section/rule all nested descendants (sub-sections "
    "and clauses). Use this whenever a section/rule block looks like a bare heading so its "
    "full operative text is loaded. Huge containers are capped, prioritising all direct "
    "children first."
)

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "resolve_mapping",
            "description": _TOOL_DESCRIPTION_RESOLVE,
            "parameters": {
                "type": "object",
                "properties": {
                    "section": {
                        "type": "string",
                        "description": "Section number (e.g. 80C, 194J) or UID.",
                    },
                    "from_act": {
                        "type": "string",
                        "description": "Source statute code, e.g. ITA_2025 or ITA_1961.",
                    },
                    "to_act": {
                        "type": "string",
                        "description": "Target statute code, e.g. ITA_1961 or ITA_2025.",
                    },
                },
                "required": ["section", "from_act", "to_act"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_section_neighborhood",
            "description": _TOOL_DESCRIPTION_NEIGHBORHOOD,
            "parameters": {
                "type": "object",
                "properties": {
                    "uid": {"type": "string", "description": "Entity UID to inspect."},
                    "hops": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 2,
                        "description": "Traversal hops (default 1).",
                    },
                    "include": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": [
                                "provisos",
                                "subsections",
                                "rules",
                                "forms",
                                "xrefs",
                                "notes",
                                "mapping",
                                "supplements",
                            ],
                        },
                        "description": "Optional categories to include (default all).",
                    },
                },
                "required": ["uid"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "hybrid_search",
            "description": _TOOL_DESCRIPTION_HYBRID,
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query text."},
                    "filters": {
                        "type": "object",
                        "properties": {
                            "statute_code": {"type": "string"},
                            "entity_type": {"type": "string"},
                            "doc_id": {"type": "string"},
                            "track": {"type": "string"},
                            "pack_id": {"type": "string"},
                        },
                        "additionalProperties": False,
                        "description": "Deterministic hard filters only.",
                    },
                    "top_k": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 50,
                        "description": "Maximum results to return.",
                    },
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_chunk",
            "description": _TOOL_DESCRIPTION_CHUNK,
            "parameters": {
                "type": "object",
                "properties": {
                    "uid": {"type": "string", "description": "Chunk UID to fetch."},
                },
                "required": ["uid"],
                "additionalProperties": False,
            },
        },
    },
]


class ResolveMappingArgs(_Model):
    section: str = Field(min_length=1)
    from_act: str = Field(min_length=1)
    to_act: str = Field(min_length=1)


class NeighborhoodArgs(_Model):
    uid: str = Field(min_length=1)
    hops: int = Field(default=1, ge=1, le=2)
    include: list[str] | None = None


class HybridSearchArgs(_Model):
    query: str = Field(min_length=1)
    filters: dict[str, str] = Field(default_factory=dict)
    top_k: int = Field(default=8, ge=1, le=50)


class GetChunkArgs(_Model):
    uid: str = Field(min_length=1)


@dataclass
class ToolExecutionResult:
    """Outcome of one tool call: JSON payload + retrieved context blocks."""

    name: str
    arguments: dict[str, Any]
    payload: dict[str, Any]
    blocks: list[ContextBlock] = field(default_factory=list)
    error: str | None = None

    def to_message_content(self) -> str:
        return json.dumps(self.payload, ensure_ascii=False, separators=(",", ":"))


def compact_block(block: ContextBlock, *, max_content: int = 1600) -> dict[str, Any]:
    """Compact JSON representation of a context block carrying has_full_text."""
    content = block.markdown_content
    if len(content) > max_content:
        content = content[: max(0, max_content - 3)] + "..."
    payload: dict[str, Any] = {
        "uid": block.uid,
        "statute_code": block.statute_code,
        "entity_type": block.entity_type,
        "title": block.title,
        "section_number": block.section_number,
        "authority_tier": block.authority_tier or authority_tier_for_block(block),
        "has_full_text": block.has_full_text,
        "stub": block.stub,
        "mapping_type": block.mapping_type,
        "mapping_remarks": block.mapping_remarks,
        "context_header": block.context_header,
        "effective_date": (
            block.effective_date.isoformat() if block.effective_date is not None else None
        ),
        "content": content,
    }
    if block.track != "statutory":
        payload.update(
            {
                "track": block.track,
                "pack_id": block.pack_id,
                "revision": block.revision,
                "issuer": block.issuer,
                "unit_kind": block.unit_kind,
                "fact_key": block.fact_key,
                "anchors": list(block.anchors),
            }
        )
    return payload


class ServingTools:
    """Executes the four whitelisted serving tools against a retrieval engine."""

    def __init__(self, engine: RetrievalEngine, settings: Settings) -> None:
        self._engine = engine
        self._settings = settings

    async def execute(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        profile: TaxpayerProfile | None = None,
    ) -> ToolExecutionResult:
        """Validate and execute one tool call; errors are returned as payloads."""
        try:
            if name == "resolve_mapping":
                return self._resolve_mapping(arguments)
            if name == "get_section_neighborhood":
                return self._neighborhood(arguments)
            if name == "hybrid_search":
                return await self._hybrid_search(arguments, profile=profile)
            if name == "get_chunk":
                return self._get_chunk(arguments)
        except (ValidationError, ValueError) as exc:
            return ToolExecutionResult(
                name=name,
                arguments=arguments,
                payload={"error": str(exc), "tool": name},
                error=str(exc),
            )
        error = f"unknown tool {name!r}"
        return ToolExecutionResult(
            name=name,
            arguments=arguments,
            payload={"error": error, "tool": name},
            error=error,
        )

    # ------------------------------------------------------------------ tools

    def _resolve_mapping(self, arguments: dict[str, Any]) -> ToolExecutionResult:
        args = ResolveMappingArgs.model_validate(arguments)
        resolution = self._engine.resolve_mapping(args.section, args.from_act, args.to_act)
        payload = dict(resolution.payload)
        payload["blocks"] = [compact_block(block, max_content=1200) for block in resolution.blocks]
        return ToolExecutionResult(
            name="resolve_mapping",
            arguments=arguments,
            payload=payload,
            blocks=resolution.blocks,
            error=str(payload["error"]) if payload.get("error") else None,
        )

    def _neighborhood(self, arguments: dict[str, Any]) -> ToolExecutionResult:
        args = NeighborhoodArgs.model_validate(arguments)
        blocks, relations = self._engine.section_neighborhood(
            args.uid, hops=args.hops, include=args.include
        )
        payload: dict[str, Any] = {
            "uid": args.uid,
            "hops": args.hops,
            "blocks": [
                {**compact_block(block), "relations": relations.get(block.uid, [])}
                for block in blocks
            ],
        }
        if not blocks:
            payload["error"] = f"no chunk or node found for {args.uid}"
        return ToolExecutionResult(
            name="get_section_neighborhood",
            arguments=arguments,
            payload=payload,
            blocks=blocks,
            error=str(payload["error"]) if payload.get("error") else None,
        )

    async def _hybrid_search(
        self,
        arguments: dict[str, Any],
        *,
        profile: TaxpayerProfile | None,
    ) -> ToolExecutionResult:
        args = HybridSearchArgs.model_validate(arguments)
        filters: HardFilters | None = None
        if args.filters:
            try:
                filters = HardFilters.model_validate(args.filters)
            except ValidationError as exc:
                raise ValueError(
                    "filters support only deterministic keys statute_code, entity_type, "
                    "doc_id, track, pack_id"
                ) from exc
        blocks, trace = await self._engine.hybrid_search(
            args.query,
            top_k=args.top_k,
            filters=filters,
            profile=profile,
        )
        scores: dict[str, float] = trace.get("scores", {})
        payload = {
            "query": args.query,
            "filters": filters.items() if filters is not None else {},
            "results": [
                {**compact_block(block), "score": scores.get(block.uid)} for block in blocks
            ],
            "embedding_degraded": trace.get("embedding_degraded", False),
        }
        return ToolExecutionResult(
            name="hybrid_search",
            arguments=arguments,
            payload=payload,
            blocks=blocks,
        )

    def _get_chunk(self, arguments: dict[str, Any]) -> ToolExecutionResult:
        args = GetChunkArgs.model_validate(arguments)
        blocks = self._engine.get_chunk(args.uid)
        payload: dict[str, Any] = {
            "uid": args.uid,
            "hydrated_uids": [block.uid for block in blocks],
            "blocks": [compact_block(block) for block in blocks],
        }
        if not blocks:
            payload["error"] = f"chunk not found: {args.uid}"
        return ToolExecutionResult(
            name="get_chunk",
            arguments=arguments,
            payload=payload,
            blocks=blocks,
            error=str(payload["error"]) if payload.get("error") else None,
        )
