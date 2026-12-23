"""Unit tests for read-only graph inspection (bounded, sanitized views)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from tests.unit.serving.helpers import make_storage
from virtual_ca.models import (
    ContextBlock,
    DocumentRecord,
    GraphEdge,
    GraphNode,
)
from virtual_ca.serving.inspection import (
    MAX_CHUNK_CONTENT_CHARS,
    MAX_PROPERTY_STRING_CHARS,
    GraphInspector,
    build_graph_chunk,
)


def _build_graph(tmp_path: Path):
    storage = make_storage(tmp_path, "inspection")
    storage.registry.upsert(
        DocumentRecord(
            doc_id="doc-1",
            sha256="a" * 64,
            filename="act.json",
            statute_code="ITA_2025",
            effective_date=date(2026, 4, 1),
            source_path="C:/secret/source/act.json",
            metadata={"secret": "do-not-expose"},
        )
    )
    storage.graph.upsert_nodes(
        [
            GraphNode(
                uid="ITA_2025:STATUTE:ITA_2025",
                label="Statute",
                properties={
                    "title": "Income-tax Act, 2025",
                    "statute_code": "ITA_2025",
                    "has_full_text": True,
                    "stub": False,
                },
            ),
            GraphNode(
                uid="ITA_2025:SEC:15",
                label="Section",
                properties={
                    "title": "Deductions.",
                    "section_number": "15",
                    "statute_code": "ITA_2025",
                    "has_full_text": True,
                    "stub": False,
                    "method": "deterministic",
                    "source_doc_id": "doc-1",
                    "evidence": "x" * (MAX_PROPERTY_STRING_CHARS + 50),
                    "source_path": "C:/secret/path",
                },
            ),
            GraphNode(
                uid="ITA_2025:SEC:16",
                label="Section",
                properties={
                    "title": "Other deduction.",
                    "section_number": "16",
                    "statute_code": "ITA_2025",
                    "has_full_text": True,
                    "stub": False,
                },
            ),
            GraphNode(
                uid="ITA_2025:SUB:15-1",
                label="SubSection",
                properties={
                    "title": "Sub-section (1) of Section 15",
                    "has_full_text": True,
                    "stub": False,
                },
            ),
            GraphNode(
                uid="ITA_1961:SEC:15",
                label="Section",
                properties={
                    "title": "Old section 15",
                    "statute_code": "ITA_1961",
                    "has_full_text": False,
                    "stub": True,
                },
            ),
            GraphNode(
                uid="CONCEPT:deduction",
                label="Concept",
                properties={"name": "Deduction", "aliases": ["deduct"], "facet": False},
            ),
        ]
    )
    storage.graph.upsert_edges(
        [
            GraphEdge(
                source_uid="ITA_2025:STATUTE:ITA_2025",
                target_uid="ITA_2025:SEC:15",
                edge_type="ENACTS",
                properties={"source_doc_id": "doc-1"},
            ),
            GraphEdge(
                source_uid="ITA_2025:SEC:15",
                target_uid="ITA_2025:SUB:15-1",
                edge_type="CONTAINS",
                properties={"source_doc_id": "doc-1"},
            ),
            GraphEdge(
                source_uid="ITA_2025:SEC:15",
                target_uid="ITA_1961:SEC:15",
                edge_type="MAPS_FROM",
                properties={
                    "mapping_type": "direct",
                    "remarks": "parallel section",
                    "source_doc_id": "doc-1",
                },
            ),
            GraphEdge(
                source_uid="ITA_2025:SEC:15",
                target_uid="ITA_2025:SEC:16",
                edge_type="CROSS_REFERENCES",
                key="ref-16",
                properties={"reference_text": "section 16", "source_doc_id": "doc-1"},
            ),
            GraphEdge(
                source_uid="ITA_2025:SEC:15",
                target_uid="CONCEPT:deduction",
                edge_type="TAGGED_WITH",
                properties={"confidence": 0.9, "evidence": "deduction"},
            ),
            GraphEdge(
                source_uid="ITA_2025:SEC:16",
                target_uid="CONCEPT:deduction",
                edge_type="TAGGED_WITH",
                properties={"confidence": 0.8},
            ),
        ]
    )
    return storage


def test_overview_counts_documents_and_limits(tmp_path: Path) -> None:
    storage = _build_graph(tmp_path)
    try:
        overview = GraphInspector(storage).overview()
    finally:
        storage.close()
    assert overview.nodes == 6
    assert overview.edges == 6
    assert overview.node_labels == {"Concept": 1, "Section": 3, "Statute": 1, "SubSection": 1}
    assert overview.edge_types == {
        "CONTAINS": 1,
        "CROSS_REFERENCES": 1,
        "ENACTS": 1,
        "MAPS_FROM": 1,
        "TAGGED_WITH": 2,
    }
    assert [doc.model_dump() for doc in overview.documents] == [
        {
            "doc_id": "doc-1",
            "statute_code": "ITA_2025",
            "filename": "act.json",
            "effective_date": date(2026, 4, 1),
        }
    ]
    dumped = overview.model_dump_json()
    assert "C:/secret" not in dumped
    assert "do-not-expose" not in dumped
    assert "a" * 64 not in dumped
    assert overview.limits["max_neighborhood_nodes"] >= 1
    assert overview.limits["max_search_limit"] >= 1


def test_search_matches_ranks_filters_and_truncates(tmp_path: Path) -> None:
    storage = _build_graph(tmp_path)
    try:
        inspector = GraphInspector(storage)
        exact = inspector.search("ITA_2025:SEC:15")
        assert exact.total == 1
        assert exact.results[0].uid == "ITA_2025:SEC:15"

        found = inspector.search("15")
        assert found.total == 3  # SEC:15, SUB:15-1, ITA_1961:SEC:15
        assert {item.uid for item in found.results} == {
            "ITA_2025:SEC:15",
            "ITA_2025:SUB:15-1",
            "ITA_1961:SEC:15",
        }
        assert found.results[0].uid == "ITA_2025:SEC:15"
        assert found.results[-1].uid == "ITA_2025:SUB:15-1"
        assert found.truncated is False

        sections = inspector.search("15", label="Section")
        assert sections.label == "Section"
        assert sections.total == 2
        assert {item.uid for item in sections.results} == {
            "ITA_2025:SEC:15",
            "ITA_1961:SEC:15",
        }

        limited = inspector.search("15", limit=1)
        assert limited.total == 3
        assert len(limited.results) == 1
        assert limited.truncated is True

        concepts = inspector.search("deduct", label="Concept")
        assert [item.uid for item in concepts.results] == ["CONCEPT:deduction"]
        assert concepts.results[0].statute_code is None
        assert "source_path" not in concepts.results[0].properties
        assert inspector.search("deduct").total == 3

        section_list = inspector.search("", label="Section")
        assert section_list.total == 3
        assert [item.uid for item in section_list.results] == [
            "ITA_2025:SEC:15",
            "ITA_2025:SEC:16",
            "ITA_1961:SEC:15",
        ]

        with pytest.raises(ValueError, match="unknown node label"):
            inspector.search("x", label="Bogus")
        with pytest.raises(ValueError, match="limit"):
            inspector.search("x", limit=0)
        with pytest.raises(ValueError, match="limit"):
            inspector.search("x", limit=51)
        with pytest.raises(ValueError, match="query"):
            inspector.search("x" * 201)
    finally:
        storage.close()


def test_neighborhood_bounded_sanitized_and_stub_flags(tmp_path: Path) -> None:
    storage = _build_graph(tmp_path)
    try:
        inspector = GraphInspector(storage)
        view = inspector.neighborhood("ITA_2025:SEC:15")
        assert view is not None
        assert view.uid == "ITA_2025:SEC:15"
        assert view.hops == 1
        assert view.direction == "both"
        assert view.truncated is False
        assert view.nodes[0].uid == "ITA_2025:SEC:15"
        assert {node.uid for node in view.nodes} == {
            "ITA_1961:SEC:15",
            "CONCEPT:deduction",
            "ITA_2025:SEC:15",
            "ITA_2025:SEC:16",
            "ITA_2025:STATUTE:ITA_2025",
            "ITA_2025:SUB:15-1",
        }
        node_uids = {node.uid for node in view.nodes}
        assert all(
            edge.source_uid in node_uids and edge.target_uid in node_uids for edge in view.edges
        )
        assert {edge.edge_type for edge in view.edges} == {
            "CONTAINS",
            "CROSS_REFERENCES",
            "ENACTS",
            "MAPS_FROM",
            "TAGGED_WITH",
        }
        by_uid = {node.uid: node for node in view.nodes}
        stub = by_uid["ITA_1961:SEC:15"]
        assert stub.stub is True
        assert stub.has_full_text is False
        assert stub.statute_code == "ITA_1961"
        section = by_uid["ITA_2025:SEC:15"]
        assert section.title == "Deductions."
        assert section.has_full_text is True
        assert len(section.properties["evidence"]) == MAX_PROPERTY_STRING_CHARS
        assert section.properties["evidence"].endswith("…")
        assert "source_path" not in section.properties
        assert by_uid["ITA_2025:SUB:15-1"].statute_code == "ITA_2025"
        mapping = next(edge for edge in view.edges if edge.edge_type == "MAPS_FROM")
        assert mapping.mapping_type == "direct"
        assert mapping.properties["remarks"] == "parallel section"
        xref = next(edge for edge in view.edges if edge.edge_type == "CROSS_REFERENCES")
        assert xref.key == "ref-16"

        # Edge-type filter keeps only matching edges.
        mapped = inspector.neighborhood("ITA_2025:SEC:15", edge_types=["MAPS_FROM"])
        assert mapped is not None
        assert {edge.edge_type for edge in mapped.edges} == {"MAPS_FROM"}
        assert {node.uid for node in mapped.nodes} == {
            "ITA_1961:SEC:15",
            "ITA_2025:SEC:15",
        }

        # Node-label filter keeps the start node and only allowed neighbors.
        concepts = inspector.neighborhood("ITA_2025:SEC:15", labels=["Concept"])
        assert concepts is not None
        assert {node.uid for node in concepts.nodes} == {
            "CONCEPT:deduction",
            "ITA_2025:SEC:15",
        }
        assert {edge.edge_type for edge in concepts.edges} == {"TAGGED_WITH"}
        assert {edge.target_uid for edge in concepts.edges} == {"CONCEPT:deduction"}
        assert {edge.source_uid for edge in concepts.edges} == {"ITA_2025:SEC:15"}

        # Direction filter.
        outgoing = inspector.neighborhood("ITA_2025:SEC:15", direction="out")
        assert outgoing is not None
        assert all(edge.source_uid == "ITA_2025:SEC:15" for edge in outgoing.edges)
        incoming = inspector.neighborhood("ITA_2025:SEC:15", direction="in")
        assert incoming is not None
        assert {edge.edge_type for edge in incoming.edges} == {"ENACTS"}
        assert {node.uid for node in incoming.nodes} == {
            "ITA_2025:SEC:15",
            "ITA_2025:STATUTE:ITA_2025",
        }

        # Two hops reaches the concept through section 16's TAGGED_WITH edge.
        two_hops = inspector.neighborhood("ITA_2025:SUB:15-1", hops=2)
        assert two_hops is not None
        assert {node.uid for node in two_hops.nodes} >= {
            "CONCEPT:deduction",
            "ITA_2025:SEC:15",
            "ITA_2025:SUB:15-1",
        }

        # Limit caps nodes/edges coherently and flags truncation.
        limited = inspector.neighborhood("ITA_2025:SEC:15", limit=2)
        assert limited is not None
        assert limited.truncated is True
        assert len(limited.nodes) == 2
        limited_uids = {node.uid for node in limited.nodes}
        assert all(
            edge.source_uid in limited_uids and edge.target_uid in limited_uids
            for edge in limited.edges
        )

        assert inspector.neighborhood("missing") is None
        with pytest.raises(ValueError, match="hops"):
            inspector.neighborhood("ITA_2025:SEC:15", hops=3)
        with pytest.raises(ValueError, match="direction"):
            inspector.neighborhood("ITA_2025:SEC:15", direction="sideways")  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="unknown edge type"):
            inspector.neighborhood("ITA_2025:SEC:15", edge_types=["NOPE"])
        with pytest.raises(ValueError, match="unknown node label"):
            inspector.neighborhood("ITA_2025:SEC:15", labels=["Nope"])
        with pytest.raises(ValueError, match="limit"):
            inspector.neighborhood("ITA_2025:SEC:15", limit=251)
        with pytest.raises(ValueError, match="uid"):
            inspector.neighborhood("   ")
    finally:
        storage.close()


def test_build_graph_chunk_caps_blocks_and_content() -> None:
    blocks = [
        ContextBlock(
            uid=f"ITA_2025:SEC:{index}",
            statute_code="ITA_2025",
            entity_type="section",
            title=f"Section {index}",
            markdown_content="x" * (MAX_CHUNK_CONTENT_CHARS + 100),
        )
        for index in range(1, 16)
    ]
    chunk = build_graph_chunk("ITA_2025:SEC:1", blocks)
    assert chunk.uid == "ITA_2025:SEC:1"
    assert chunk.total_blocks == 15
    assert chunk.blocks_truncated is True
    assert len(chunk.blocks) == 12
    first = chunk.blocks[0]
    assert first.content_truncated is True
    assert len(first.content) <= MAX_CHUNK_CONTENT_CHARS
    assert first.content.endswith("...")
    assert first.title == "Section 1"
    assert first.entity_type == "section"

    small = build_graph_chunk(
        "ITA_2025:SEC:2",
        [
            ContextBlock(
                uid="ITA_2025:SEC:2",
                statute_code="ITA_2025",
                entity_type="section",
                title="Short",
                markdown_content="short content",
                has_full_text=False,
                stub=True,
            )
        ],
    )
    assert small.blocks_truncated is False
    assert small.total_blocks == 1
    assert small.blocks[0].content == "short content"
    assert small.blocks[0].content_truncated is False
    assert small.blocks[0].stub is True
    assert small.blocks[0].has_full_text is False

    with pytest.raises(ValueError, match="uid"):
        build_graph_chunk("  ", [])
