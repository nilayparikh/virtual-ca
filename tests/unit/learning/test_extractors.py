"""Tests for deterministic graph extraction (mappings, xrefs, footnotes, stubs)."""

from __future__ import annotations

from virtual_ca.documents.mapping_tables import SectionMapping
from virtual_ca.documents.normalize import OldSectionRef
from virtual_ca.documents.segmentation import (
    ChapterSpan,
    FormSpan,
    ScheduleSpan,
    SectionSpan,
    SubUnit,
)
from virtual_ca.learning.extractors import build_deterministic_graph
from virtual_ca.models import GraphNode, SourceBlock


def make_section(uid: str, *, title: str = "Title", block: int = 0, page: int = 1) -> SectionSpan:
    return SectionSpan(
        section_id=uid,
        section_number=int(uid),
        title=title,
        page_no=page,
        start_block=block,
        start_offset=0,
        end_block=block,
        end_offset=10,
    )


def test_hierarchy_nodes_and_edges() -> None:
    sections = [make_section("1", block=1), make_section("2", block=3)]
    chapters = [
        ChapterSpan(
            roman="I",
            title="PRELIMINARY",
            start_block=0,
            start_offset=0,
            end_block=2,
            end_offset=0,
            page_no=1,
        )
    ]
    graph = build_deterministic_graph(
        doc_id="doc-1",
        statute_code="ITA_2025",
        statute_name="Income-tax Act, 2025",
        statute_year=2025,
        status="in_force",
        mapping_direction=None,
        mappings=[],
        chapter_titles={},
        sections=sections,
        section_texts={"1": "Body. 1. (1) Text.", "2": "Body. 2. (1) Text."},
        sub_units_by_section={},
        chapters=chapters,
        schedules=[],
        blocks=[],
        run_id="run-1",
    )
    by_uid = {node.uid: node for node in graph.nodes}
    assert "ITA_2025:STATUTE:ITA_2025" in by_uid
    assert by_uid["ITA_2025:SEC:1"].label == "Section"
    assert by_uid["ITA_2025:SEC:1"].properties["has_full_text"] is True
    edge_types = {(e.edge_type, e.source_uid, e.target_uid) for e in graph.edges}
    assert ("ENACTS", "ITA_2025:STATUTE:ITA_2025", "ITA_2025:CH:I") in edge_types
    assert ("CONTAINS", "ITA_2025:CH:I", "ITA_2025:SEC:1") in edge_types
    assert ("CONTAINS", "ITA_2025:CH:I", "ITA_2025:SEC:2") in edge_types


def test_sub_units_get_contains_edges_and_uids() -> None:
    sections = [make_section("2", block=0)]
    units = {
        "2": [
            SubUnit(kind="sub_section", anchor="1", text="(1) Body."),
            SubUnit(kind="clause", anchor="a", text="(a) item.", parent_anchor="s1"),
            SubUnit(kind="proviso", anchor="1", text="Provided that..."),
        ]
    }
    graph = build_deterministic_graph(
        doc_id="doc-1",
        statute_code="ITA_2025",
        statute_name="Income-tax Act, 2025",
        statute_year=None,
        status="in_force",
        mapping_direction=None,
        mappings=[],
        chapter_titles={},
        sections=sections,
        section_texts={"2": "Body. 2. (1) Text."},
        sub_units_by_section=units,
        chapters=[],
        schedules=[],
        blocks=[],
        run_id="run-1",
    )
    uids = {node.uid for node in graph.nodes}
    assert "ITA_2025:SUB:2-1" in uids
    assert "ITA_2025:SUB:2-1-a" in uids
    assert "ITA_2025:PROV:2-1" in uids
    contains = {(e.source_uid, e.target_uid) for e in graph.edges if e.edge_type == "CONTAINS"}
    assert ("ITA_2025:SEC:2", "ITA_2025:SUB:2-1") in contains
    assert ("ITA_2025:SUB:2-1", "ITA_2025:SUB:2-1-a") in contains
    assert ("ITA_2025:SEC:2", "ITA_2025:PROV:2-1") in contains


def test_maps_from_edges_and_old_statute_stubs() -> None:
    mappings = [
        SectionMapping(
            new_section_id="9",
            new_section_number=9,
            title="Income deemed to accrue",
            old_refs=[OldSectionRef(base="9", raw="9"), OldSectionRef(base="9A", raw="9A")],
            mapping_type="split",
            evidence="row 3: 9 | title | 33 | 9 9A",
            table_id="#/tables/1",
            source_page=12,
        )
    ]
    sections = [make_section("9", block=0)]
    graph = build_deterministic_graph(
        doc_id="doc-1",
        statute_code="ITA_2025",
        statute_name="Income-tax Act, 2025",
        statute_year=2025,
        status="in_force",
        mapping_direction=None,
        mappings=mappings,
        chapter_titles={},
        sections=sections,
        section_texts={"9": "Body. 9. (1) Text."},
        sub_units_by_section={},
        chapters=[],
        schedules=[],
        blocks=[],
        run_id="run-1",
    )
    by_uid = {node.uid: node for node in graph.nodes}
    assert by_uid["ITA_1961:SEC:9"].properties["stub"] is True
    assert by_uid["ITA_1961:SEC:9"].properties["has_full_text"] is False
    assert by_uid["ITA_1961:STATUTE:ITA_1961"].label == "Statute"
    edges = [
        e for e in graph.edges if e.edge_type == "MAPS_FROM" and e.source_uid == "ITA_2025:SEC:9"
    ]
    assert {(e.target_uid, e.properties["raw_reference"]) for e in edges} == {
        ("ITA_1961:SEC:9", "9"),
        ("ITA_1961:SEC:9A", "9A"),
    }
    assert all(e.properties["mapping_type"] == "split" for e in edges)
    assert all(e.properties["evidence_source"] == "#/tables/1" for e in edges)


def test_cross_references_with_stubs_and_cross_statute() -> None:
    text = (
        "Income shall be computed as per section 15 and sub-section (2) of section 16, "
        "rule 5 of the Income-tax Rules, 2026, Form No. 3CD, Schedule IV, and "
        "section 80-IA(4)(i) of the Income-tax Act, 1961."
    )
    graph = build_deterministic_graph(
        doc_id="doc-1",
        statute_code="ITA_2025",
        statute_name="Income-tax Act, 2025",
        statute_year=None,
        status="in_force",
        mapping_direction=None,
        mappings=[],
        chapter_titles={},
        sections=[make_section("10", block=0)],
        section_texts={"10": text},
        sub_units_by_section={},
        chapters=[],
        schedules=[],
        blocks=[],
        run_id="run-1",
    )
    uids = {node.uid for node in graph.nodes}
    assert "ITA_2025:SEC:15" in uids
    assert "ITA_2025:SUB:16-2" in uids
    assert "ITR_2026:RULE:5" in uids
    assert "ITR_2026:FORM:3CD" in uids
    assert "ITA_2025:SCH:IV" in uids
    assert "ITA_1961:SEC:80IA" in uids
    xrefs = {e.target_uid for e in graph.edges if e.edge_type == "CROSS_REFERENCES"}
    assert {
        "ITA_2025:SEC:15",
        "ITA_2025:SUB:16-2",
        "ITR_2026:RULE:5",
        "ITR_2026:FORM:3CD",
        "ITA_2025:SCH:IV",
        "ITA_1961:SEC:80IA",
    } <= xrefs
    # Self reference skipped.
    assert "ITA_2025:SEC:10" not in xrefs


def test_footnote_edges_rules_and_amendments() -> None:
    blocks = [
        SourceBlock(
            block_id="b0", kind="text", label="text", text="Body. 15. (1) Text.", page_no=1
        ),
        SourceBlock(
            block_id="b1",
            kind="text",
            label="list_item",
            text="15 Rule 163, Income Tax Rules, 2026.",
            page_no=1,
        ),
        SourceBlock(
            block_id="b2",
            kind="text",
            label="footnote",
            text="16 Substituted by the Finance Act, 2026, w.e.f. 1-4-2026.",
            page_no=1,
        ),
    ]
    sections = [make_section("15", block=0)]
    graph = build_deterministic_graph(
        doc_id="doc-1",
        statute_code="ITA_2025",
        statute_name="Income-tax Act, 2025",
        statute_year=None,
        status="in_force",
        mapping_direction=None,
        mappings=[],
        chapter_titles={},
        sections=sections,
        section_texts={"15": "Body. 15. (1) Text."},
        sub_units_by_section={},
        chapters=[],
        schedules=[],
        blocks=blocks,
        run_id="run-1",
    )
    by_uid = {node.uid: node for node in graph.nodes}
    assert by_uid["ITR_2026:RULE:163"].label == "Rule"
    assert by_uid["ITR_2026:RULE:163"].properties["stub"] is True
    assert by_uid["FA_2026:STATUTE:FA_2026"].label == "Statute"
    implemented = [e for e in graph.edges if e.edge_type == "IMPLEMENTED_BY"]
    amended = [e for e in graph.edges if e.edge_type == "AMENDED_BY"]
    assert implemented[0].target_uid == "ITR_2026:RULE:163"
    assert implemented[0].source_uid == "ITA_2025:SEC:15"
    assert amended[0].target_uid == "FA_2026:STATUTE:FA_2026"
    assert amended[0].properties["finance_act"] == "Finance Act, 2026"
    assert amended[0].properties["effective_date"] == "2026-04-01"


def test_schedule_nodes_from_detected_spans() -> None:
    schedules = [
        ScheduleSpan(
            roman="I",
            title="[See section 9(12)]",
            start_block=0,
            start_offset=0,
            end_block=0,
            end_offset=10,
            page_no=800,
        )
    ]
    graph = build_deterministic_graph(
        doc_id="doc-1",
        statute_code="ITA_2025",
        statute_name="Income-tax Act, 2025",
        statute_year=None,
        status="in_force",
        mapping_direction=None,
        mappings=[],
        chapter_titles={},
        sections=[],
        section_texts={},
        sub_units_by_section={},
        chapters=[],
        schedules=schedules,
        blocks=[],
        run_id="run-1",
    )
    by_uid = {node.uid: node for node in graph.nodes}
    assert by_uid["ITA_2025:SCH:I"].label == "Schedule"
    assert by_uid["ITA_2025:SCH:I"].properties["has_full_text"] is True
    enacts = {(e.source_uid, e.target_uid) for e in graph.edges if e.edge_type == "ENACTS"}
    assert ("ITA_2025:STATUTE:ITA_2025", "ITA_2025:SCH:I") in enacts


def test_unanchored_section_flagged_and_kept() -> None:
    mappings = [
        SectionMapping(
            new_section_id="99",
            new_section_number=99,
            title="Missing in body",
            old_refs=[],
            mapping_type="new",
            evidence="row 1: 99 | Missing in body | 200 | ",
            table_id="#/tables/1",
            source_page=12,
        )
    ]
    graph = build_deterministic_graph(
        doc_id="doc-1",
        statute_code="ITA_2025",
        statute_name="Income-tax Act, 2025",
        statute_year=None,
        status="in_force",
        mapping_direction=None,
        mappings=mappings,
        chapter_titles={},
        sections=[],
        section_texts={},
        sub_units_by_section={},
        chapters=[],
        schedules=[],
        blocks=[],
        run_id="run-1",
    )
    by_uid = {node.uid: node for node in graph.nodes}
    assert by_uid["ITA_2025:SEC:99"].properties["has_full_text"] is False
    assert by_uid["ITA_2025:SEC:99"].properties["stub"] is False
    assert any("no body-text anchor" in w for w in graph.warnings)


def test_node_model_roundtrip() -> None:
    node = GraphNode(uid="ITA_2025:SEC:1", label="Section", properties={"stub": True})
    assert node.uid == "ITA_2025:SEC:1"
    assert node.properties["stub"] is True


def test_rule_units_and_forms_create_vertices_and_default_section_targets() -> None:
    sections = [make_section("1", block=0), make_section("2", block=1)]
    forms = [
        FormSpan(
            form_no="3CD",
            title="FORM NO. 3CD",
            start_block=2,
            start_offset=0,
            end_block=2,
            end_offset=10,
            page_no=2,
        )
    ]
    graph = build_deterministic_graph(
        doc_id="doc-rules",
        statute_code="ITR_2026",
        statute_name="Income-tax Rules, 2026",
        statute_year=2026,
        status="in_force",
        mapping_direction=None,
        mappings=[],
        chapter_titles={},
        sections=sections,
        section_texts={
            "1": "1. Short title.- (1) These rules may be called the rules under section 15.",
            "2": "2. Forms.- (1) Form No. 3CD shall be filed.",
        },
        sub_units_by_section={},
        chapters=[],
        schedules=[],
        blocks=[],
        run_id="run-rules",
        unit_kind="rule",
        forms=forms,
    )
    by_uid = {node.uid: node for node in graph.nodes}
    assert by_uid["ITR_2026:RULE:1"].label == "Rule"
    assert by_uid["ITR_2026:RULE:1"].properties["rule_no"] == "1"
    assert by_uid["ITR_2026:RULE:1"].properties["has_full_text"] is True
    assert by_uid["ITR_2026:FORM:3CD"].label == "Form"
    assert by_uid["ITR_2026:FORM:3CD"].properties["form_no"] == "3CD"
    assert by_uid["ITR_2026:FORM:3CD"].properties["has_full_text"] is True
    assert by_uid["ITA_2025:SEC:15"].properties["stub"] is True
    assert by_uid["ITA_2025:SEC:15"].properties["has_full_text"] is False
    contains = {(e.source_uid, e.target_uid) for e in graph.edges if e.edge_type == "CONTAINS"}
    assert ("ITR_2026:STATUTE:ITR_2026", "ITR_2026:RULE:1") in contains
    assert ("ITR_2026:STATUTE:ITR_2026", "ITR_2026:RULE:2") in contains
    assert ("ITR_2026:STATUTE:ITR_2026", "ITR_2026:FORM:3CD") in contains
    xrefs = {(e.source_uid, e.target_uid) for e in graph.edges if e.edge_type == "CROSS_REFERENCES"}
    assert ("ITR_2026:RULE:1", "ITA_2025:SEC:15") in xrefs
    assert ("ITR_2026:RULE:2", "ITR_2026:FORM:3CD") in xrefs


def test_bare_act_footnote_variants_emit_edges() -> None:
    blocks = [
        SourceBlock(
            block_id="b0", kind="text", label="text", text="Body. 15. (1) Text.", page_no=1
        ),
        SourceBlock(
            block_id="b1",
            kind="text",
            label="list_item",
            text="1. Rule 163, Income Tax Rules, 2026.",
            page_no=1,
        ),
        SourceBlock(
            block_id="b2",
            kind="text",
            label="footnote",
            text='2. Substituted for "." by the Finance Act, 2026, w.e.f. 1-4-2026.',
            page_no=1,
        ),
        SourceBlock(
            block_id="b3",
            kind="text",
            label="footnote",
            text="3. Renumbered as section 16 by the Finance Act, 2025.",
            page_no=1,
        ),
    ]
    graph = build_deterministic_graph(
        doc_id="doc-1",
        statute_code="ITA_2025",
        statute_name="Income-tax Act, 2025",
        statute_year=None,
        status="in_force",
        mapping_direction=None,
        mappings=[],
        chapter_titles={},
        sections=[make_section("15", block=0)],
        section_texts={"15": "Body. 15. (1) Text."},
        sub_units_by_section={},
        chapters=[],
        schedules=[],
        blocks=blocks,
        run_id="run-1",
    )
    by_uid = {node.uid: node for node in graph.nodes}
    assert by_uid["ITR_2026:RULE:163"].label == "Rule"
    implemented = [e for e in graph.edges if e.edge_type == "IMPLEMENTED_BY"]
    assert {e.target_uid for e in implemented} == {"ITR_2026:RULE:163"}
    amended = {e.target_uid for e in graph.edges if e.edge_type == "AMENDED_BY"}
    assert amended == {"FA_2026:STATUTE:FA_2026", "FA_2025:STATUTE:FA_2025"}
