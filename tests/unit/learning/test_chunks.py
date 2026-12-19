"""Deterministic chunk building tests for rule units and forms."""

from __future__ import annotations

from tests.unit.learning.helpers import make_document, text_block
from virtual_ca.documents.mapping_tables import SectionMapping
from virtual_ca.documents.segmentation import FormSpan, SectionSpan, SubUnit
from virtual_ca.learning.chunks import build_chunks


def _span(section_id: str, block: int, end_block: int, length: int, *, title: str) -> SectionSpan:
    return SectionSpan(
        section_id=section_id,
        section_number=int(section_id),
        title=title,
        page_no=1,
        start_block=block,
        start_offset=0,
        end_block=end_block,
        end_offset=length,
    )


def test_build_rule_chunks_sub_units_and_form_chunk() -> None:
    blocks = [
        text_block("b0", "1. Short title.- (1) These rules may be called the Income-tax Rules."),
        text_block("b1", "(2) They shall come into force on 1st April. Provided that nothing..."),
        text_block(
            "b2", "2. Definitions.- (1) In these rules, unless the context otherwise requires-"
        ),
        text_block("b3", "Form No. 3CD - particulars of transactions."),
    ]
    doc = make_document(
        blocks,
        doc_id="doc-rules",
        statute_code="ITR_2026",
        statute_name="Income-tax Rules, 2026",
        year=2026,
    )
    sections = [
        _span("1", 0, 1, len(blocks[1].text or ""), title="Short title"),
        _span("2", 2, 2, len(blocks[2].text or ""), title="Definitions"),
    ]
    form = FormSpan(
        form_no="3CD",
        title="FORM NO. 3CD",
        description="Particulars of transactions",
        start_block=3,
        start_offset=0,
        end_block=3,
        end_offset=len(blocks[3].text or ""),
        page_no=1,
    )
    chunks, warnings = build_chunks(
        doc=doc,
        statute_name="Income-tax Rules, 2026",
        sections=sections,
        section_texts={
            "1": "1. Short title.- (1) These rules may be called the Income-tax Rules.",
            "2": blocks[2].text or "",
        },
        lead_by_section={"1": "(1) These rules may be called the Income-tax Rules."},
        sub_units_by_section={
            "1": [
                SubUnit(kind="sub_section", anchor="1", text="(1) These rules may be called..."),
                SubUnit(kind="proviso", anchor="1", text="Provided that nothing..."),
            ]
        },
        chapter_for_section={"1": None, "2": None},
        schedules=[],
        mapping_by_id={},
        table_attachments={"2": "| A | B |\n| --- | --- |\n| 1 | 2 |"},
        unit_kind="rule",
        forms=[form],
        form_texts={"3CD": blocks[3].text or ""},
        form_attachments={"3CD": "| Field | Value |\n| --- | --- |\n| PAN | 123 |"},
    )
    by_uid = {chunk.uid: chunk for chunk in chunks}
    assert warnings == []
    assert by_uid["ITR_2026:RULE:1"].entity_type == "rule"
    assert by_uid["ITR_2026:RULE:1"].metadata.context_header == (
        "Short title — Rule 1, Income-tax Rules, 2026"
    )
    assert by_uid["ITR_2026:SUB:1-1"].entity_type == "subsection"
    assert by_uid["ITR_2026:SUB:1-1"].metadata.parent_uid == "ITR_2026:RULE:1"
    assert by_uid["ITR_2026:PROV:1-1"].entity_type == "proviso"
    assert "| 1 | 2 |" in by_uid["ITR_2026:RULE:2"].markdown_content
    form_chunk = by_uid["ITR_2026:FORM:3CD"]
    assert form_chunk.entity_type == "form"
    assert form_chunk.section_number == "3CD"
    assert form_chunk.title == "Form No. 3CD: Particulars of transactions"
    assert form_chunk.metadata.context_header == (
        "Form No. 3CD: Particulars of transactions — Income-tax Rules, 2026"
    )
    assert form_chunk.metadata.hierarchy_path == [
        "ITR_2026:STATUTE:ITR_2026",
        "ITR_2026:FORM:3CD",
    ]
    assert "| Field | Value |" in form_chunk.markdown_content


def test_build_section_chunks_keep_mapping_metadata_and_attach_tables() -> None:
    blocks = [text_block("b0", "Deductions. 123. (1) The assessee shall be allowed a deduction.")]
    doc = make_document(blocks, doc_id="doc-act")
    mapping = SectionMapping(
        new_section_id="123",
        new_section_number=123,
        title="Deductions",
        old_refs=[],
        mapping_type="direct",
        evidence="row 1",
        table_id="#/tables/0",
        source_page=12,
    )
    chunks, warnings = build_chunks(
        doc=doc,
        statute_name="Income-tax Act, 2025",
        sections=[_span("123", 0, 0, len(blocks[0].text or ""), title="Deductions")],
        section_texts={"123": blocks[0].text or ""},
        lead_by_section={},
        sub_units_by_section={},
        chapter_for_section={"123": "ITA_2025:CH:XI"},
        schedules=[],
        mapping_by_id={"123": mapping},
        table_attachments={"123": "| A | B |\n| --- | --- |\n| 1 | 2 |"},
    )
    assert warnings == []
    chunk = chunks[0]
    assert chunk.uid == "ITA_2025:SEC:123"
    assert chunk.metadata.mapping_type == "direct"
    assert chunk.metadata.hierarchy_path == [
        "ITA_2025:STATUTE:ITA_2025",
        "ITA_2025:CH:XI",
        "ITA_2025:SEC:123",
    ]
    assert "| 1 | 2 |" in chunk.markdown_content
