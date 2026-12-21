"""Commit integrity tests: endpoint prevalidation and cross-document ownership."""

from __future__ import annotations

from pathlib import Path

import chromadb
import pytest

from virtual_ca.learning.committer import MemoryCommitter
from virtual_ca.models import GraphEdge, GraphNode
from virtual_ca.storage.factory import Storage, create_local_storage


def make_storage(tmp_path: Path) -> Storage:
    return create_local_storage(
        tmp_path / "kb",
        chroma_client=chromadb.EphemeralClient(),
        collection_name=f"commit_{abs(hash(str(tmp_path))) % 10**9}",
        embedding_dim=8,
    )


async def test_commit_rejects_missing_edge_endpoint_before_any_mutation(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    committer = MemoryCommitter(storage.graph, storage.fts)
    storage.graph.upsert_node(
        GraphNode(
            uid="ITA_2025:SEC:15",
            label="Section",
            properties={
                "title": "Deductions",
                "has_full_text": True,
                "stub": False,
                "source_doc_id": "doc-act",
            },
        )
    )
    with pytest.raises(KeyError, match="ghost"):
        await committer.commit(
            doc_id="doc-act",
            nodes=[
                GraphNode(
                    uid="ITA_2025:SEC:15",
                    label="Section",
                    properties={
                        "has_full_text": False,
                        "stub": True,
                        "source_doc_id": "doc-act",
                    },
                )
            ],
            edges=[
                GraphEdge(
                    source_uid="ITA_2025:SEC:15",
                    target_uid="ghost",
                    edge_type="CROSS_REFERENCES",
                )
            ],
            chunks=[],
            force=True,
        )
    node = storage.graph.get_node("ITA_2025:SEC:15")
    assert node is not None
    assert node.properties["has_full_text"] is True
    assert node.properties["title"] == "Deductions"
    assert storage.graph.stats() == {"nodes": 1, "edges": 0}
    storage.close()


async def test_force_rules_commit_preserves_act_node_and_survives_rules_delete(
    tmp_path: Path,
) -> None:
    storage = make_storage(tmp_path)
    committer = MemoryCommitter(storage.graph, storage.fts)
    await committer.commit(
        doc_id="doc-act",
        nodes=[
            GraphNode(
                uid="ITA_2025:SEC:45",
                label="Section",
                properties={
                    "title": "Expenditure on scientific research.",
                    "section_number": "45",
                    "has_full_text": True,
                    "stub": False,
                    "source_doc_id": "doc-act",
                    "learn_run_id": "learn-act",
                },
            )
        ],
        edges=[],
        chunks=[],
        force=False,
    )
    await committer.commit(
        doc_id="doc-rules",
        nodes=[
            GraphNode(
                uid="ITR_2026:RULE:31",
                label="Rule",
                properties={
                    "rule_no": "31",
                    "has_full_text": True,
                    "stub": False,
                    "source_doc_id": "doc-rules",
                },
            ),
            GraphNode(
                uid="ITA_2025:SEC:45",
                label="Section",
                properties={
                    "has_full_text": False,
                    "stub": True,
                    "source_doc_id": "doc-rules",
                },
            ),
        ],
        edges=[
            GraphEdge(
                source_uid="ITR_2026:RULE:31",
                target_uid="ITA_2025:SEC:45",
                edge_type="CROSS_REFERENCES",
                properties={"source_doc_id": "doc-rules"},
            )
        ],
        chunks=[],
        force=True,
    )
    preserved = storage.graph.get_node("ITA_2025:SEC:45")
    assert preserved is not None
    assert preserved.properties["has_full_text"] is True
    assert preserved.properties["stub"] is False
    assert preserved.properties["title"] == "Expenditure on scientific research."
    assert preserved.properties["source_doc_id"] == "doc-act"
    assert preserved.properties["learn_run_id"] == "learn-act"

    await committer.commit(
        doc_id="doc-rules",
        nodes=[],
        edges=[],
        chunks=[],
        force=True,
    )
    assert storage.graph.get_node("ITR_2026:RULE:31") is None
    still_full = storage.graph.get_node("ITA_2025:SEC:45")
    assert still_full is not None
    assert still_full.properties["has_full_text"] is True
    assert still_full.properties["source_doc_id"] == "doc-act"
    assert storage.graph.edges_of("ITA_2025:SEC:45") == []
    storage.close()


async def test_force_act_relearn_preserves_other_doc_mapping_edge(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    committer = MemoryCommitter(storage.graph, storage.fts)
    # Proprietary mapping graph points at a full-text section owned by the bare
    # Act document (e.g. mapping-only sections have no proprietary body chunk).
    storage.graph.upsert_nodes(
        [
            GraphNode(
                uid="ITA_2025:SEC:183",
                label="Section",
                properties={
                    "title": "Application of this Chapter.",
                    "has_full_text": True,
                    "stub": False,
                    "source_doc_id": "doc-act",
                    "learn_run_id": "learn-act",
                },
            ),
            GraphNode(
                uid="ITA_1961:SEC:100",
                label="Section",
                properties={
                    "section_number": "100",
                    "statute_code": "ITA_1961",
                    "has_full_text": False,
                    "stub": True,
                    "source_doc_id": "doc-proprietary",
                    "learn_run_id": "learn-prop",
                },
            ),
        ]
    )
    storage.graph.upsert_edge(
        GraphEdge(
            source_uid="ITA_2025:SEC:183",
            target_uid="ITA_1961:SEC:100",
            edge_type="MAPS_FROM",
            key="mapping:100",
            properties={
                "mapping_type": "split",
                "source_doc_id": "doc-proprietary",
                "learn_run_id": "learn-prop",
            },
        )
    )
    await committer.commit(
        doc_id="doc-act",
        nodes=[
            GraphNode(
                uid="ITA_2025:SEC:183",
                label="Section",
                properties={
                    "title": "Application of this Chapter.",
                    "has_full_text": True,
                    "stub": False,
                    "source_doc_id": "doc-act",
                    "learn_run_id": "learn-act-2",
                },
            )
        ],
        edges=[],
        chunks=[],
        force=True,
    )
    node = storage.graph.get_node("ITA_2025:SEC:183")
    assert node is not None
    assert node.properties["has_full_text"] is True
    assert node.properties["source_doc_id"] == "doc-act"
    edges = storage.graph.edges_of("ITA_2025:SEC:183", direction="out")
    assert len(edges) == 1
    assert edges[0].edge_type == "MAPS_FROM"
    assert edges[0].target_uid == "ITA_1961:SEC:100"
    storage.close()


async def test_force_commit_preserves_shared_concept_across_documents(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    committer = MemoryCommitter(storage.graph, storage.fts)
    rules_rule = GraphNode(
        uid="ITR_2026:RULE:31",
        label="Rule",
        properties={
            "rule_no": "31",
            "has_full_text": True,
            "stub": False,
            "source_doc_id": "doc-rules",
            "learn_run_id": "learn-rules",
        },
    )
    rules_concept = GraphNode(
        uid="CONCEPT:tds",
        label="Concept",
        properties={
            "name": "Tax deducted at source",
            "slug": "tds",
            "aliases": ["tax deducted at source"],
            "facet": False,
            "method": "llm",
            "confidence": 0.9,
            "model": "rules-model",
            "prompt_version": "section_enricher_v1",
            "learn_run_id": "learn-rules",
            "source_doc_id": "doc-rules",
        },
    )
    rules_edge = GraphEdge(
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
    )
    act_section = GraphNode(
        uid="ITA_2025:SEC:194",
        label="Section",
        properties={
            "section_number": "194",
            "has_full_text": True,
            "stub": False,
            "source_doc_id": "doc-act",
            "learn_run_id": "learn-act",
        },
    )
    act_concept = GraphNode(
        uid="CONCEPT:tds",
        label="Concept",
        properties={
            "name": "TDS",
            "slug": "tds",
            "aliases": ["withholding tax"],
            "facet": False,
            "method": "llm",
            "confidence": 0.8,
            "model": "act-model",
            "prompt_version": "section_enricher_v1",
            "learn_run_id": "learn-act",
            "source_doc_id": "doc-act",
        },
    )
    act_edge = GraphEdge(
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
    )
    await committer.commit(
        doc_id="doc-rules",
        nodes=[rules_rule, rules_concept],
        edges=[rules_edge],
        chunks=[],
        force=False,
    )
    await committer.commit(
        doc_id="doc-act",
        nodes=[act_section, act_concept],
        edges=[act_edge],
        chunks=[],
        force=False,
    )
    concept = storage.graph.get_node("CONCEPT:tds")
    assert concept is not None
    assert concept.properties["name"] == "Tax deducted at source"
    assert concept.properties["aliases"] == ["tax deducted at source", "withholding tax"]
    assert concept.properties["model"] == "rules-model"
    assert concept.properties["source_doc_id"] == "doc-rules"

    # Forced Rules re-learn removes its old nodes/edges before re-committing,
    # but must keep the shared concept while the Act edge still references it.
    await committer.commit(
        doc_id="doc-rules",
        nodes=[rules_rule, rules_concept],
        edges=[rules_edge],
        chunks=[],
        force=True,
    )
    concept = storage.graph.get_node("CONCEPT:tds")
    assert concept is not None
    assert concept.properties["name"] == "Tax deducted at source"
    assert concept.properties["source_doc_id"] == "doc-act"
    assert concept.properties["model"] == "act-model"
    assert len(storage.graph.edges_of("CONCEPT:tds")) == 2

    await committer.commit(doc_id="doc-rules", nodes=[], edges=[], chunks=[], force=True)
    assert storage.graph.get_node("ITR_2026:RULE:31") is None
    concept = storage.graph.get_node("CONCEPT:tds")
    assert concept is not None
    assert concept.properties["source_doc_id"] == "doc-act"
    assert len(storage.graph.edges_of("CONCEPT:tds")) == 1

    await committer.commit(doc_id="doc-act", nodes=[], edges=[], chunks=[], force=True)
    assert storage.graph.get_node("CONCEPT:tds") is None
    assert storage.graph.stats() == {"nodes": 0, "edges": 0}
    storage.close()
