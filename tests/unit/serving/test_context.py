"""Authority ordering, context rendering, and provenance tests."""

from __future__ import annotations

from datetime import date

from virtual_ca.models import Applicability, Chunk, ChunkMetadata, GraphNode
from virtual_ca.serving.context import (
    assemble_context,
    authority_tier_for_chunk,
    chunk_to_block,
    render_context,
    stub_block_from_node,
)


def _chunk(uid: str, entity_type: str = "section", statute: str = "ITA_2025") -> Chunk:
    return Chunk(
        uid=uid,
        statute_code=statute,
        entity_type=entity_type,  # type: ignore[arg-type]
        title=f"Title {uid}",
        markdown_content=f"Content of {uid}. " * 20,
        metadata=ChunkMetadata(
            context_header="Header text",
            mapping_type="split",
            mapping_remarks="Maps to two old sections",
            applicability=Applicability(taxpayer_categories=["Individual"]),
        ),
    )


def test_authority_tiers() -> None:
    assert authority_tier_for_chunk(_chunk("ITA_2025:SEC:15")) == "current_act"
    assert authority_tier_for_chunk(_chunk("ITA_1961:SEC:15", statute="ITA_1961")) == "prior_act"
    assert authority_tier_for_chunk(_chunk("ITR_2026:RULE:5", "rule", "ITR_2026")) == "rules"
    assert authority_tier_for_chunk(_chunk("ITR_2026:FORM:3CD", "form", "ITR_2026")) == "forms"
    assert authority_tier_for_chunk(_chunk("ITA_2025:CIRC:5", "circular")) == "circulars"
    assert authority_tier_for_chunk(_chunk("ITA_2025:SCH:XV", "schedule")) == "schedules"
    assert (
        authority_tier_for_chunk(_chunk("ITA_2025:MEM:SEC-15-summary", "memory_note")) == "memory"
    )
    assert (
        authority_tier_for_chunk(_chunk("ITA_2025:MEM:TBL-0001-fact-01", "table_fact")) == "memory"
    )


def test_assemble_context_authority_order_and_relevance_within_tier() -> None:
    blocks = [
        chunk_to_block(_chunk("ITA_2025:MEM:SEC-15-summary", "memory_note")),
        chunk_to_block(_chunk("ITA_2025:SCH:XV", "schedule")),
        chunk_to_block(_chunk("ITR_2026:FORM:3CD", "form", "ITR_2026")),
        chunk_to_block(_chunk("ITR_2026:RULE:163", "rule", "ITR_2026")),
        chunk_to_block(_chunk("ITA_1961:SEC:15", statute="ITA_1961")),
        chunk_to_block(_chunk("ITA_2025:SEC:10")),
        chunk_to_block(_chunk("ITA_2025:SEC:15")),
    ]
    scores = {
        "ITA_2025:SEC:10": 0.1,
        "ITA_2025:SEC:15": 0.5,
        "ITA_1961:SEC:15": 9.0,
        "ITR_2026:RULE:163": 8.0,
        "ITR_2026:FORM:3CD": 7.0,
        "ITA_2025:SCH:XV": 6.0,
        "ITA_2025:MEM:SEC-15-summary": 100.0,
    }
    assembled = assemble_context(blocks, scores, max_chars=100_000)
    assert [block.uid for block in assembled] == [
        "ITA_2025:SEC:15",
        "ITA_2025:SEC:10",
        "ITA_1961:SEC:15",
        "ITR_2026:RULE:163",
        "ITR_2026:FORM:3CD",
        "ITA_2025:SCH:XV",
        "ITA_2025:MEM:SEC-15-summary",
    ]


def test_assemble_context_dedupes_and_respects_budget() -> None:
    blocks = [
        chunk_to_block(_chunk("ITA_2025:SEC:15")),
        chunk_to_block(_chunk("ITA_2025:SEC:15")),
        chunk_to_block(_chunk("ITA_2025:SEC:10")),
    ]
    assembled = assemble_context(
        blocks, {"ITA_2025:SEC:15": 1.0, "ITA_2025:SEC:10": 0.5}, max_chars=10_000
    )
    assert [block.uid for block in assembled] == ["ITA_2025:SEC:15", "ITA_2025:SEC:10"]
    tiny = assemble_context(blocks, {"ITA_2025:SEC:15": 1.0}, max_chars=400)
    assert len(tiny) == 1
    assert tiny[0].uid == "ITA_2025:SEC:15"
    assert len(tiny[0].markdown_content) < len(blocks[0].markdown_content)


def test_assemble_context_preferred_uids_selected_before_higher_scores() -> None:
    blocks = [
        chunk_to_block(_chunk("ITA_2025:SEC:15")),
        chunk_to_block(_chunk("ITA_2025:SEC:16")),
    ]
    assembled = assemble_context(
        blocks,
        {"ITA_2025:SEC:15": 0.1, "ITA_2025:SEC:16": 9.0},
        max_chars=900,
        preferred_uids={"ITA_2025:SEC:15"},
    )
    assert [block.uid for block in assembled] == ["ITA_2025:SEC:15"]


def test_render_context_includes_provenance_and_flags() -> None:
    block = chunk_to_block(_chunk("ITA_2025:SEC:15"))
    text = render_context([block])
    assert '<context_block uid="ITA_2025:SEC:15"' in text
    assert 'has_full_text="true"' in text
    assert "mapping_type: split" in text
    assert "mapping_remarks: Maps to two old sections" in text
    assert "context_header: Header text" in text
    assert "</context_block>" in text


def test_render_context_includes_effective_date_only_when_known() -> None:
    block = chunk_to_block(_chunk("ITA_2025:SEC:15"), effective_date=date(2026, 4, 1))
    assert block.effective_date == date(2026, 4, 1)
    rendered = render_context([block])
    assert 'effective_date="2026-04-01"' in rendered
    unknown = chunk_to_block(_chunk("ITA_2025:SEC:10"))
    assert unknown.effective_date is None
    assert "effective_date=" not in render_context([unknown])


def test_stub_block_marks_has_full_text_false() -> None:
    node = GraphNode(
        uid="ITA_1961:SEC:10",
        label="Section",
        properties={"stub": True, "has_full_text": False, "section_number": "10"},
    )
    block = stub_block_from_node(node, mapping_type="direct", mapping_remarks="Maps directly")
    assert block.has_full_text is False
    assert block.stub is True
    assert block.statute_code == "ITA_1961"
    assert block.entity_type == "section"
    assert block.section_number == "10"
    assert block.authority_tier == "prior_act"
    assert block.mapping_type == "direct"
    rendered = render_context([block])
    assert 'has_full_text="false"' in rendered
    assert 'stub="true"' in rendered
