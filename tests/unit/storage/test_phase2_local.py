"""Phase 2 local-storage merge guarantees (metadata-preserving chunks, stub no-downgrade)."""

from __future__ import annotations

from virtual_ca.models import (
    Applicability,
    Chunk,
    ChunkMetadata,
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
    assert node.properties["learn_run_id"] == "learn-act"
    assert node.properties["source_doc_id"] == "doc-act"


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
