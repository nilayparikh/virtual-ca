"""Phase 2 local-storage merge guarantees (metadata-preserving chunks, stub no-downgrade)."""

from __future__ import annotations

import pytest

from virtual_ca.models import (
    Applicability,
    Chunk,
    ChunkMetadata,
    GraphEdge,
    GraphNode,
)
from virtual_ca.storage.local.fts import merge_chunk_metadata
from virtual_ca.storage.local.networkx import NetworkXGraphStore


def _chunk(uid: str, *, metadata: ChunkMetadata, content: str = "Body") -> Chunk:
    return Chunk(
        uid=uid,
        doc_id="doc-1",
        statute_code="ITA_2025",
        entity_type="section",
        section_number="123",
        title="Deductions",
        markdown_content=content,
        page_range=(10, 11),
        metadata=metadata,
    )


def test_merge_chunk_metadata_preserves_llm_enrichment_and_unions_sources() -> None:
    existing = ChunkMetadata(
        context_header="LLM header",
        hierarchy_path=["ITA_2025:STATUTE:ITA_2025", "ITA_2025:SEC:123"],
        has_full_text=True,
        mapping_type="split",
        mapping_remarks="old remarks",
        source_uids=["ITA_2025:SRC:one"],
        applicability=Applicability(
            regime="new",
            taxpayer_categories=["Individual"],
            assessment_year="AY 2026-27",
        ),
        method="llm",
        confidence=0.91,
        model="qwen3.8-flash-next",
        prompt_version="section_enricher_v1",
    )
    incoming = ChunkMetadata(
        context_header="Deterministic header",
        hierarchy_path=["deterministic"],
        has_full_text=False,
        mapping_type="direct",
        source_uids=["ITA_2025:SRC:two"],
        method="deterministic",
    )
    merged = merge_chunk_metadata(incoming, existing)
    assert merged.context_header == "LLM header"
    assert merged.method == "llm"
    assert merged.confidence == 0.91
    assert merged.model == "qwen3.8-flash-next"
    assert merged.prompt_version == "section_enricher_v1"
    assert merged.has_full_text is True
    assert merged.source_uids == ["ITA_2025:SRC:one", "ITA_2025:SRC:two"]
    assert merged.applicability.regime == "new"
    assert merged.applies_individual is True
    assert merged.applies_new_regime is True
    assert merged.mapping_type == "direct"  # deterministic mapping preferred over enriched
    assert merged.mapping_remarks == "old remarks"
    assert merged.hierarchy_path == ["deterministic"]


def test_merge_chunk_metadata_incoming_llm_header_wins() -> None:
    existing = ChunkMetadata(context_header="Old deterministic", method="deterministic")
    incoming = ChunkMetadata(
        context_header="Fresh LLM header",
        method="llm",
        confidence=0.8,
        model="qwen",
        prompt_version="v2",
    )
    merged = merge_chunk_metadata(incoming, existing)
    assert merged.context_header == "Fresh LLM header"
    assert merged.method == "llm"
    assert merged.confidence == 0.8
    assert merged.model == "qwen"
    assert merged.prompt_version == "v2"


def test_index_chunks_merge_keeps_enrichment_across_deterministic_relearn(
    fts_store,
) -> None:
    enriched_meta = ChunkMetadata(
        context_header="Enriched deduction header",
        has_full_text=True,
        applicability=Applicability(regime="new", taxpayer_categories=["Individual"]),
        method="llm",
        confidence=0.88,
        model="qwen3.8-flash-next",
        prompt_version="section_enricher_v1",
    )
    fts_store.index_chunks([_chunk("ITA_2025:SEC:123", metadata=enriched_meta, content="LLM body")])

    deterministic_meta = ChunkMetadata(
        context_header="Deterministic fallback header",
        has_full_text=False,
        mapping_type="direct",
        method="deterministic",
    )
    fts_store.index_chunks(
        [
            Chunk(
                uid="ITA_2025:SEC:123",
                doc_id="doc-2",
                statute_code="ITA_2025",
                entity_type="section",
                section_number="123",
                title="Deductions re-learned",
                markdown_content="Deterministic body",
                page_range=(12, 13),
                metadata=deterministic_meta,
            )
        ]
    )
    stored = fts_store.get("ITA_2025:SEC:123")
    assert stored is not None
    assert stored.doc_id == "doc-2"
    assert stored.title == "Deductions re-learned"
    assert stored.markdown_content == "Deterministic body"
    assert stored.metadata.method == "llm"
    assert stored.metadata.context_header == "Enriched deduction header"
    assert stored.metadata.has_full_text is True
    assert stored.metadata.confidence == 0.88
    assert stored.metadata.mapping_type == "direct"
    assert stored.metadata.applies_individual is True
    assert stored.metadata.applies_new_regime is True


def test_networkx_upsert_node_stub_never_downgrades_full_text_node() -> None:
    graph = NetworkXGraphStore()
    full = GraphNode(
        uid="ITR_2026:RULE:163",
        label="Rule",
        properties={
            "title": "Conditions for TDS",
            "rule_no": "163",
            "source_page": 40,
            "has_full_text": True,
            "stub": False,
            "method": "deterministic",
            "learn_run_id": "learn-rules",
            "source_doc_id": "doc-rules",
        },
    )
    graph.upsert_node(full)
    stub = GraphNode(
        uid="ITR_2026:RULE:163",
        label="Section",
        properties={
            "section_number": "163",
            "has_full_text": False,
            "stub": True,
            "method": "deterministic",
            "learn_run_id": "learn-act",
            "source_doc_id": "doc-act",
        },
    )
    graph.upsert_node(stub)
    node = graph.get_node("ITR_2026:RULE:163")
    assert node is not None
    assert node.label == "Rule"
    assert node.properties["has_full_text"] is True
    assert node.properties["stub"] is False
    assert node.properties["title"] == "Conditions for TDS"
    assert node.properties["rule_no"] == "163"
    assert node.properties["source_page"] == 40
    assert node.properties["learn_run_id"] == "learn-rules"
    assert node.properties["source_doc_id"] == "doc-rules"


def test_networkx_stub_merge_does_not_transfer_ownership_and_survives_delete() -> None:
    graph = NetworkXGraphStore()
    graph.upsert_node(
        GraphNode(
            uid="ITA_2025:SEC:45",
            label="Section",
            properties={
                "title": "Expenditure on scientific research.",
                "section_number": "45",
                "has_full_text": True,
                "stub": False,
                "learn_run_id": "learn-act",
                "source_doc_id": "doc-act",
            },
        )
    )
    graph.upsert_node(
        GraphNode(
            uid="ITA_2025:SEC:45",
            label="Section",
            properties={
                "has_full_text": False,
                "stub": True,
                "learn_run_id": "learn-rules",
                "source_doc_id": "doc-rules",
            },
        )
    )
    assert graph.delete_by_doc("doc-rules") == 0
    node = graph.get_node("ITA_2025:SEC:45")
    assert node is not None
    assert node.label == "Section"
    assert node.properties["has_full_text"] is True
    assert node.properties["stub"] is False
    assert node.properties["title"] == "Expenditure on scientific research."
    assert node.properties["source_doc_id"] == "doc-act"
    assert node.properties["learn_run_id"] == "learn-act"


def test_networkx_upsert_edges_batch_is_atomic_on_missing_endpoint() -> None:
    graph = NetworkXGraphStore()
    graph.upsert_nodes(
        [
            GraphNode(uid="a", label="Section", properties={}),
            GraphNode(uid="b", label="Section", properties={}),
        ]
    )
    with pytest.raises(KeyError, match="ghost"):
        graph.upsert_edges(
            [
                GraphEdge(source_uid="a", target_uid="b", edge_type="CONTAINS"),
                GraphEdge(source_uid="a", target_uid="ghost", edge_type="CONTAINS"),
            ]
        )
    assert graph.stats() == {"nodes": 2, "edges": 0}


def test_networkx_concept_merge_preserves_existing_properties_and_unions_aliases() -> None:
    graph = NetworkXGraphStore()
    graph.upsert_node(
        GraphNode(
            uid="CONCEPT:exempt-income",
            label="Concept",
            properties={
                "name": "Exempt income",
                "slug": "exempt-income",
                "aliases": ["excluded income"],
                "facet": False,
                "method": "llm",
                "confidence": 0.91,
                "model": "rules-model",
                "prompt_version": "section_enricher_v1",
                "learn_run_id": "learn-rules",
                "source_doc_id": "doc-rules",
            },
        )
    )
    graph.upsert_node(
        GraphNode(
            uid="CONCEPT:exempt-income",
            label="Concept",
            properties={
                "name": "Exempt incomes",
                "slug": "exempt-income",
                "aliases": ["excluded income", "agricultural income exemption"],
                "facet": True,
                "method": "llm",
                "confidence": 0.77,
                "model": "act-model",
                "prompt_version": "table_facts_v1",
                "learn_run_id": "learn-act",
                "source_doc_id": "doc-act",
            },
        )
    )
    node = graph.get_node("CONCEPT:exempt-income")
    assert node is not None
    assert node.label == "Concept"
    assert node.properties["name"] == "Exempt income"
    assert node.properties["slug"] == "exempt-income"
    assert node.properties["aliases"] == ["excluded income", "agricultural income exemption"]
    assert node.properties["facet"] is False
    assert node.properties["method"] == "llm"
    assert node.properties["confidence"] == 0.91
    assert node.properties["model"] == "rules-model"
    assert node.properties["prompt_version"] == "section_enricher_v1"
    assert node.properties["learn_run_id"] == "learn-rules"
    assert node.properties["source_doc_id"] == "doc-rules"


def test_networkx_concept_merge_fills_missing_fields_from_later_documents() -> None:
    graph = NetworkXGraphStore()
    graph.upsert_node(
        GraphNode(
            uid="CONCEPT:tds-refund",
            label="Concept",
            properties={"name": "TDS refund", "aliases": []},
        )
    )
    graph.upsert_node(
        GraphNode(
            uid="CONCEPT:tds-refund",
            label="Concept",
            properties={
                "name": "TDS refunds",
                "slug": "tds-refund",
                "aliases": ["refund of tds"],
                "facet": False,
                "learn_run_id": "learn-act",
                "source_doc_id": "doc-act",
            },
        )
    )
    node = graph.get_node("CONCEPT:tds-refund")
    assert node is not None
    assert node.properties["name"] == "TDS refund"
    assert node.properties["slug"] == "tds-refund"
    assert node.properties["aliases"] == ["refund of tds"]
    assert node.properties["source_doc_id"] == "doc-act"
    assert node.properties["learn_run_id"] == "learn-act"


def test_networkx_delete_by_doc_keeps_shared_concept_until_last_reference_removed() -> None:
    graph = NetworkXGraphStore()
    graph.upsert_nodes(
        [
            GraphNode(
                uid="ITR_2026:RULE:31",
                label="Rule",
                properties={"source_doc_id": "doc-rules", "has_full_text": True, "stub": False},
            ),
            GraphNode(
                uid="ITA_2025:SEC:194",
                label="Section",
                properties={"source_doc_id": "doc-act", "has_full_text": True, "stub": False},
            ),
            GraphNode(
                uid="CONCEPT:tds",
                label="Concept",
                properties={
                    "name": "TDS",
                    "aliases": [],
                    "source_doc_id": "doc-rules",
                    "learn_run_id": "learn-rules",
                    "model": "rules-model",
                    "prompt_version": "section_enricher_v1",
                    "confidence": 0.9,
                    "method": "llm",
                },
            ),
        ]
    )
    graph.upsert_edges(
        [
            GraphEdge(
                source_uid="ITR_2026:RULE:31",
                target_uid="CONCEPT:tds",
                edge_type="TAGGED_WITH",
                properties={
                    "source_doc_id": "doc-rules",
                    "learn_run_id": "learn-rules",
                    "model": "rules-model",
                    "prompt_version": "section_enricher_v1",
                    "confidence": 0.9,
                    "method": "llm",
                },
            ),
            GraphEdge(
                source_uid="ITA_2025:SEC:194",
                target_uid="CONCEPT:tds",
                edge_type="TAGGED_WITH",
                properties={
                    "source_doc_id": "doc-act",
                    "learn_run_id": "learn-act",
                    "model": "act-model",
                    "prompt_version": "section_enricher_v1",
                    "confidence": 0.8,
                    "method": "llm",
                },
            ),
        ]
    )
    assert graph.delete_by_doc("doc-rules") == 1
    assert graph.get_node("ITR_2026:RULE:31") is None
    concept = graph.get_node("CONCEPT:tds")
    assert concept is not None
    assert concept.properties["name"] == "TDS"
    assert concept.properties["source_doc_id"] == "doc-act"
    assert concept.properties["learn_run_id"] == "learn-act"
    assert concept.properties["model"] == "act-model"
    assert concept.properties["confidence"] == 0.8
    remaining = graph.edges_of("CONCEPT:tds")
    assert len(remaining) == 1
    assert remaining[0].source_uid == "ITA_2025:SEC:194"

    assert graph.delete_by_doc("doc-act") == 2
    assert graph.get_node("ITA_2025:SEC:194") is None
    assert graph.get_node("CONCEPT:tds") is None
    assert graph.stats() == {"nodes": 0, "edges": 0}


def test_networkx_upsert_node_keeps_title_on_titled_full_update_and_stub_on_missing() -> None:
    graph = NetworkXGraphStore()
    graph.upsert_node(
        GraphNode(
            uid="ITA_2025:SEC:123",
            label="Section",
            properties={"title": "Original title", "has_full_text": True, "stub": False},
        )
    )
    graph.upsert_node(
        GraphNode(
            uid="ITA_2025:SEC:123",
            label="Section",
            properties={"has_full_text": True, "stub": False, "mapping": "direct"},
        )
    )
    updated = graph.get_node("ITA_2025:SEC:123")
    assert updated is not None
    assert updated.properties["title"] == "Original title"
    assert updated.properties["mapping"] == "direct"

    graph.upsert_node(
        GraphNode(
            uid="ITA_1961:SEC:123",
            label="Section",
            properties={"has_full_text": False, "stub": True},
        )
    )
    stub = graph.get_node("ITA_1961:SEC:123")
    assert stub is not None
    assert stub.properties["has_full_text"] is False
    assert stub.properties["stub"] is True
