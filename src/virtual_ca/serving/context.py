"""Source-precedence ordering (``authority_tier``), context-block rendering and provenance.

Source precedence (highest first; domain-specific): Current Act (2025/2026) → Mapped Prior Act
(1961/1962) → Rules → Forms → Circulars/Notifications → Schedules/Remarks →
Memory notes. Relevance orders blocks within each tier. Every rendered block
carries provenance, contextual header, mapping remarks and ``has_full_text``;
statutory text is wrapped in untrusted-data delimiters.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from datetime import date
from typing import Any, cast

from virtual_ca.documents.normalize import parse_uid
from virtual_ca.models import (
    AUTHORITY_ORDER,
    AuthorityTier,
    Chunk,
    ChunkMetadata,
    ContextBlock,
    EntityType,
    GraphNode,
    HardFilters,
    MappingType,
)

_PRIOR_STATUTES = frozenset({"ITA_1961", "ITR_1962"})
_CURRENT_STATUTES = frozenset({"ITA_2025", "ITR_2026"})

_UID_KIND_TO_ENTITY = {
    "SEC": "section",
    "SUB": "subsection",
    "PROV": "proviso",
    "EXPL": "explanation",
    "RULE": "rule",
    "FORM": "form",
    "CIRC": "circular",
    "NOTIF": "notification",
    "SCH": "schedule",
    "TABLE": "table_fact",
    "MEM": "memory_note",
}

_ENTITY_LABEL_TO_TYPE = {
    "Section": "section",
    "SubSection": "subsection",
    "Rule": "rule",
    "Form": "form",
    "CircularOrNotification": "circular",
    "Schedule": "schedule",
    "MemoryNote": "memory_note",
    "Statute": "section",
    "Chapter": "section",
    "Concept": "memory_note",
}


def authority_tier_for_chunk(chunk: Chunk) -> AuthorityTier:
    """Classify one retrieval unit into the authority tiers."""
    if chunk.entity_type == "info_unit":
        return "mandatory" if chunk.metadata.track == "mandatory" else "developmental"
    if chunk.entity_type in ("memory_note", "table_fact"):
        return "memory"
    if chunk.entity_type == "schedule":
        return "schedules"
    if chunk.entity_type in ("circular", "notification"):
        return "circulars"
    if chunk.entity_type == "form":
        return "forms"
    if chunk.entity_type == "rule":
        return "rules"
    # Sections / subsections / provisos / explanations: current vs prior Act.
    if chunk.statute_code in _PRIOR_STATUTES:
        return "prior_act"
    if chunk.statute_code in _CURRENT_STATUTES:
        return "current_act"
    if chunk.statute_code and chunk.statute_code.startswith("FA_"):
        return "circulars"
    return "current_act"


def authority_tier_for_block(block: ContextBlock) -> AuthorityTier:
    if block.authority_tier is not None:
        return block.authority_tier
    if block.entity_type == "info_unit":
        return "mandatory" if block.track == "mandatory" else "developmental"
    if block.entity_type in ("memory_note", "table_fact"):
        return "memory"
    if block.entity_type == "schedule":
        return "schedules"
    if block.entity_type in ("circular", "notification"):
        return "circulars"
    if block.entity_type == "form":
        return "forms"
    if block.entity_type == "rule":
        return "rules"
    if block.statute_code in _PRIOR_STATUTES:
        return "prior_act"
    if block.statute_code in _CURRENT_STATUTES:
        return "current_act"
    if block.statute_code and block.statute_code.startswith("FA_"):
        return "circulars"
    return "current_act"


def authority_rank(tier: AuthorityTier) -> int:
    return AUTHORITY_ORDER.index(tier)


def chunk_to_block(
    chunk: Chunk,
    *,
    stub: bool | None = None,
    effective_date: date | None = None,
) -> ContextBlock:
    """Convert a canonical chunk to a provenance-rich context block."""
    metadata = chunk.metadata
    is_stub = (not metadata.has_full_text) if stub is None else stub
    return ContextBlock(
        uid=chunk.uid,
        statute_code=chunk.statute_code,
        entity_type=chunk.entity_type,
        title=chunk.title,
        markdown_content=chunk.markdown_content,
        context_header=metadata.context_header,
        section_number=chunk.section_number,
        page_range=chunk.page_range,
        has_full_text=metadata.has_full_text and not is_stub,
        stub=is_stub,
        mapping_type=metadata.mapping_type,
        mapping_remarks=metadata.mapping_remarks,
        authority_tier=authority_tier_for_chunk(chunk),
        effective_date=effective_date,
        track=metadata.track,
        pack_id=metadata.pack_id,
        revision=metadata.revision,
        issuer=metadata.issuer,
        unit_kind=metadata.unit_kind,
        fact_key=metadata.fact_key,
        anchors=list(metadata.anchors),
        metadata=metadata,
    )


def _title_from_uid(uid: str, label: str, section_number: str | None) -> str:
    if label == "Section" and section_number:
        return f"Section {section_number}"
    if label == "Rule" and section_number:
        return f"Rule {section_number}"
    if label == "Form" and section_number:
        return f"Form {section_number}"
    if label == "Schedule" and section_number:
        return f"Schedule {section_number}"
    return f"{label} {section_number}".strip() or uid


def stub_block_from_node(
    node: GraphNode,
    *,
    mapping_type: str | None = None,
    mapping_remarks: str | None = None,
) -> ContextBlock:
    """Build a stub context block (``has_full_text=false``) from a graph node."""
    parsed = parse_uid(node.uid)
    statute_code = parsed[0] if parsed is not None else "UNKNOWN"
    kind = parsed[1] if parsed is not None else ""
    norm = parsed[2] if parsed is not None else ""
    entity_type = _UID_KIND_TO_ENTITY.get(kind, _ENTITY_LABEL_TO_TYPE.get(node.label, "section"))
    section_number: str | None = None
    if entity_type in ("section", "rule", "form", "schedule"):
        section_number = norm
    elif entity_type in ("subsection", "proviso", "explanation") and "-" in norm:
        section_number = norm.split("-", 1)[0]
    props = node.properties
    title = str(props.get("title") or props.get("reference_text") or "")
    if not title:
        title = _title_from_uid(node.uid, node.label, section_number)
    raw_mapping_type: Any = mapping_type if mapping_type is not None else props.get("mapping_type")
    resolved_mapping_type: MappingType | None = (
        raw_mapping_type
        if raw_mapping_type in ("direct", "split", "merged", "new", "omitted")
        else None
    )
    if mapping_remarks is None:
        remarks_value = props.get("remarks")
        mapping_remarks = str(remarks_value) if remarks_value is not None else None
    text = (
        "Full statutory text is not loaded in the knowledge base "
        "(stub node created from a mapping, cross-reference, or footnote)."
    )
    tier = _tier_for_stub(entity_type, statute_code)
    metadata = ChunkMetadata(
        context_header=title,
        has_full_text=False,
        mapping_type=resolved_mapping_type,
        mapping_remarks=mapping_remarks,
        source_uids=[node.uid],
        method="deterministic",
    )
    return ContextBlock(
        uid=node.uid,
        statute_code=statute_code,
        entity_type=cast(EntityType, entity_type),
        title=title,
        markdown_content=text,
        context_header=title,
        section_number=section_number,
        has_full_text=False,
        stub=True,
        mapping_type=resolved_mapping_type,
        mapping_remarks=mapping_remarks,
        authority_tier=tier,
        metadata=metadata,
    )


def _tier_for_stub(entity_type: str, statute_code: str) -> AuthorityTier:
    if entity_type in ("memory_note", "table_fact"):
        return "memory"
    if entity_type == "rule":
        return "rules"
    if entity_type == "form":
        return "forms"
    if entity_type == "schedule":
        return "schedules"
    if entity_type in ("circular", "notification"):
        return "circulars"
    if statute_code in _PRIOR_STATUTES:
        return "prior_act"
    return "current_act"


def parse_blocks_filter(statute_code: str | None) -> HardFilters | None:
    if statute_code is None:
        return None
    return HardFilters(statute_code=statute_code)


def render_context_block(block: ContextBlock, *, max_chars: int | None = None) -> str:
    """Render one provenance-rich context block for prompts (untrusted-delimited)."""
    content = block.markdown_content
    if max_chars is not None and len(content) > max_chars:
        content = content[: max(0, max_chars - 3)] + "..."
    header = block.context_header or ""
    tier = block.authority_tier or authority_tier_for_block(block)
    attrs = [
        f'uid="{block.uid}"',
        f'statute="{block.statute_code or ""}"',
        f'entity_type="{block.entity_type}"',
        f'authority_tier="{tier}"',
        f'has_full_text="{str(block.has_full_text).lower()}"',
        f'stub="{str(block.stub).lower()}"',
    ]
    if block.effective_date is not None:
        attrs.append(f'effective_date="{block.effective_date.isoformat()}"')
    if block.track != "statutory":
        attrs.append(f'track="{block.track}"')
        if block.pack_id:
            attrs.append(f'pack_id="{block.pack_id}"')
        if block.revision:
            attrs.append(f'revision="{block.revision}"')
        if block.unit_kind:
            attrs.append(f'unit_kind="{block.unit_kind}"')
    lines = [f"<context_block {' '.join(attrs)}>"]
    if block.title:
        lines.append(f"title: {block.title}")
    if block.section_number:
        lines.append(f"section_number: {block.section_number}")
    if header:
        lines.append(f"context_header: {header}")
    if block.track != "statutory":
        lines.append(f"pack_track: {block.track}")
        if block.pack_id:
            lines.append(f"pack_id: {block.pack_id}")
        if block.revision:
            lines.append(f"pack_revision: {block.revision}")
        if block.issuer:
            lines.append(f"pack_issuer: {block.issuer}")
        if block.anchors:
            lines.append("anchors: " + ", ".join(block.anchors))
        if block.fact_key:
            lines.append(f"fact_key: {block.fact_key}")
    if block.mapping_type:
        lines.append(f"mapping_type: {block.mapping_type}")
    if block.mapping_remarks:
        lines.append(f"mapping_remarks: {block.mapping_remarks}")
    if block.page_range:
        lines.append(f"pages: {block.page_range[0]}-{block.page_range[1]}")
    lines.append("content:")
    lines.append(content)
    lines.append("</context_block>")
    return "\n".join(lines)


def render_context(
    blocks: Sequence[ContextBlock],
    *,
    max_chars: int | None = None,
) -> str:
    """Render several context blocks joined by blank lines."""
    rendered = [render_context_block(block) for block in blocks]
    text = "\n\n".join(rendered)
    if max_chars is not None and len(text) > max_chars:
        text = text[: max(0, max_chars - 3)] + "..."
    return text


def block_estimated_size(block: ContextBlock) -> int:
    """Approximate rendered character cost of a block (for context budget)."""
    return (
        len(block.markdown_content)
        + len(block.context_header)
        + len(block.title)
        + len(block.uid)
        + 160
    )


def assemble_context(
    blocks: Sequence[ContextBlock],
    scores: Mapping[str, float] | None = None,
    *,
    max_chars: int = 24000,
    max_blocks: int | None = None,
    max_block_chars: int | None = 6000,
    preferred_uids: Collection[str] | None = None,
) -> list[ContextBlock]:
    """Select blocks within a char budget and order them by source-precedence tier.

    Deduplicates by UID (first occurrence wins). Blocks are **selected** in
    descending retrieval-score order (so highly relevant prior-Act stubs,
    rules, forms and memory notes are not crowded out by long current-Act
    blocks), with per-block content capped at ``max_block_chars`` before the
    budget check. ``preferred_uids`` optionally prioritizes primary hits ahead
    of supporting parent-document expansion blocks during selection. The selected
    blocks are then **ordered** by source-precedence tier (domain-specific
    ``authority_tier`` primary, relevance within tier) for the prompt context.
    When even the first block exceeds the budget it is truncated so callers
    always receive at least one block when candidates exist.
    """
    deduped: dict[str, ContextBlock] = {}
    for block in blocks:
        if block.uid not in deduped:
            deduped[block.uid] = block
    if not deduped:
        return []
    score_map = scores or {}

    def capped(block: ContextBlock) -> ContextBlock:
        if max_block_chars is not None and len(block.markdown_content) > max_block_chars:
            return block.model_copy(
                update={"markdown_content": block.markdown_content[: max_block_chars - 3] + "..."}
            )
        return block

    candidates = [capped(block) for block in deduped.values()]
    preferred = set(preferred_uids) if preferred_uids is not None else set()

    def select_key(block: ContextBlock) -> tuple[int, float, int, str]:
        tier = block.authority_tier or authority_tier_for_block(block)
        return (
            0 if block.uid in preferred else 1,
            -float(score_map.get(block.uid, 0.0)),
            authority_rank(tier),
            block.uid,
        )

    ordered_for_selection = sorted(candidates, key=select_key)
    selected: list[ContextBlock] = []
    used = 0
    for block in ordered_for_selection:
        if max_blocks is not None and len(selected) >= max_blocks:
            break
        size = block_estimated_size(block)
        if used + size > max_chars:
            if not selected:
                overflow = max(0, size - max_chars)
                new_len = max(0, len(block.markdown_content) - overflow - 4)
                truncated = block.model_copy(
                    update={"markdown_content": block.markdown_content[:new_len] + "..."}
                )
                selected.append(truncated)
                used = block_estimated_size(truncated)
            continue
        selected.append(block)
        used += size

    def output_key(block: ContextBlock) -> tuple[int, float, str]:
        tier = block.authority_tier or authority_tier_for_block(block)
        return (
            authority_rank(tier),
            -float(score_map.get(block.uid, 0.0)),
            block.uid,
        )

    return sorted(selected, key=output_key)
