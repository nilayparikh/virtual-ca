"""End-to-end tests for the LearningAgent deterministic path (offline, local backend)."""

from __future__ import annotations

from pathlib import Path

import chromadb

from tests.unit.learning.helpers import FIXTURES, load_fixture_doc, make_embeddings
from virtual_ca.config import Settings
from virtual_ca.documents.loader import SourceBundleLoader
from virtual_ca.learning.agent import LearningAgent
from virtual_ca.models import BundleMetadata
from virtual_ca.storage.factory import Storage, create_local_storage

DIM = 8


def make_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {"_env_file": None, "embedding_dim": DIM}
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def make_storage(tmp_path: Path) -> Storage:
    return create_local_storage(
        tmp_path / "kb",
        chroma_client=chromadb.EphemeralClient(),
        collection_name=f"agent_{abs(hash(str(tmp_path))) % 10**9}",
        embedding_dim=DIM,
    )


def make_agent(storage: Storage, settings: Settings) -> LearningAgent:
    return LearningAgent(
        storage,
        settings=settings,
        embeddings=make_embeddings(settings),
    )


async def test_learn_hierarchy_fixture_end_to_end(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    settings = make_settings()
    agent = make_agent(storage, settings)
    doc = load_fixture_doc("docling_hierarchy.json")

    report = await agent.learn_document(doc, run_id="run-1", mode="off")
    assert report.status == "completed"
    assert report.rejected == []
    assert report.counts["sections"] == 2
    assert report.counts["sub_units"] >= 5
    assert report.counts["chunks"] >= 7
    assert report.counts["nodes"] >= 10
    assert report.counts["embeddings"] == report.counts["chunks"]
    assert report.counts["memory_notes"] == 0
    assert report.llm_calls == 0

    stats = storage.graph.stats()
    assert stats["nodes"] == report.counts["nodes"]
    assert stats["edges"] == report.counts["edges"]
    assert storage.fts.count() == report.counts["chunks"]
    assert storage.vector.count() == report.counts["chunks"]
    assert storage.registry.count() == 1
    assert storage.registry.get(doc.doc_id) is not None

    # Graph spot checks.
    node = storage.graph.get_node("ITA_2025:SEC:15")
    assert node is not None
    assert node.properties["has_full_text"] is True
    proviso = storage.graph.get_node("ITA_2025:PROV:15-1")
    assert proviso is not None
    assert proviso.properties["kind"] == "proviso"
    rule = storage.graph.get_node("ITR_2026:RULE:163")
    assert rule is not None
    assert rule.properties["stub"] is True
    finance = storage.graph.get_node("FA_2026:STATUTE:FA_2026")
    assert finance is not None

    # FTS can find the indexed proviso chunk.
    hits = storage.fts.search("wages", top_k=5)
    assert any("ITA_2025:EXPL:15-1" in hit.uid for hit in hits)

    # Ledger: run + accepted items.
    run = storage.ledger.get_run("run-1")
    assert run is not None
    assert run.status == "completed"
    assert run.mode == "off"
    assert run.model is None
    assert run.prompt_version is None
    items = storage.ledger.list_items(run_id="run-1")
    assert any(item.item_id == "summary-sections" for item in items)
    storage.close()


async def test_learn_idempotency_and_force(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    settings = make_settings()
    agent = make_agent(storage, settings)
    doc = load_fixture_doc("docling_hierarchy.json")

    first = await agent.learn_document(doc, run_id="run-1", mode="off")
    stats_before = storage.graph.stats()
    vectors_before = storage.vector.count()

    second = await agent.learn_document(doc, run_id="run-2", mode="off")
    assert second.status == "unchanged"
    assert storage.graph.stats() == stats_before
    assert storage.vector.count() == vectors_before
    assert storage.ledger.get_run("run-2") is None  # skip creates no run

    forced = await agent.learn_document(doc, run_id="run-3", mode="off", force=True)
    assert forced.status == "completed"
    assert storage.graph.stats() == stats_before  # zero net change
    assert storage.vector.count() == vectors_before
    assert first.counts["nodes"] == forced.counts["nodes"]
    storage.close()


async def test_learn_dry_run_commits_nothing(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    settings = make_settings()
    agent = LearningAgent(storage, settings=settings)
    doc = load_fixture_doc("docling_hierarchy.json")

    report = await agent.learn_document(doc, run_id="run-dry", mode="off", dry_run=True)
    assert report.status == "dry_run"
    assert report.counts["sections"] == 2
    assert storage.graph.stats() == {"nodes": 0, "edges": 0}
    assert storage.fts.count() == 0
    assert storage.vector.count() == 0
    assert storage.registry.count() == 0
    assert storage.ledger.get_run("run-dry") is None
    storage.close()


async def test_learn_modes_degrade_when_llm_disabled(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    settings = make_settings(llm_enabled=False)
    agent = make_agent(storage, settings)
    doc = load_fixture_doc("docling_hierarchy.json")

    full = await agent.learn_document(doc, run_id="run-full", mode="full")
    assert full.status == "completed"
    assert any("LLM is disabled" in w for w in full.warnings)
    assert full.counts["sections_enriched"] == 0
    run = storage.ledger.get_run("run-full")
    assert run is not None
    assert run.mode == "off"
    storage.close()


async def test_learn_mapping_glitches_fixture(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    settings = make_settings()
    agent = make_agent(storage, settings)
    doc = load_fixture_doc("docling_mapping_glitches.json")

    report = await agent.learn_document(doc, run_id="run-map", mode="off")
    assert report.status == "completed"
    assert report.rejected == []
    assert report.counts["mappings"] >= 9
    assert report.counts["maps_from_edges"] >= 10
    assert report.counts["degraded_tables"] == 1
    assert storage.vector.count() == report.counts["chunks"]

    edge_targets = {
        edge.target_uid
        for edge in storage.graph.edges_of("ITA_2025:SEC:45", direction="out")
        if edge.edge_type == "MAPS_FROM"
    }
    assert "ITA_1961:SEC:35" in edge_targets
    remarks = [
        edge.properties.get("remarks")
        for edge in storage.graph.edges_of("ITA_2025:SEC:45", direction="out")
        if edge.edge_type == "MAPS_FROM"
    ]
    assert "[Read with Schedule XIII]" in remarks
    storage.close()


async def test_learn_bare_act_fixture_segments_sections_and_footnotes(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    settings = make_settings()
    agent = make_agent(storage, settings)
    doc = load_fixture_doc("docling_bare_act.json")

    report = await agent.learn_document(doc, run_id="run-bare-act", mode="off")
    assert report.status == "completed"
    assert report.rejected == []
    assert report.counts["sections"] == 3
    assert report.counts["chapters"] == 1
    assert report.counts["schedules"] == 1
    assert report.counts["embeddings"] == report.counts["chunks"]
    assert any("sections not detected" in warning for warning in report.warnings)

    graph = storage.graph
    assert graph.get_node("ITA_2025:SEC:1") is not None
    assert graph.get_node("ITA_2025:SEC:2") is not None
    assert graph.get_node("ITA_2025:SEC:3") is not None
    chapter = graph.get_node("ITA_2025:CH:I")
    assert chapter is not None
    assert chapter.properties["title"] == "PRELIMINARY"
    schedule = graph.get_node("ITA_2025:SCH:I")
    assert schedule is not None
    assert schedule.properties["has_full_text"] is True
    # Footnote variants emit rule + amendment edges from the bare-act fixture.
    assert graph.get_node("ITR_2026:RULE:163") is not None
    assert graph.get_node("FA_2026:STATUTE:FA_2026") is not None
    assert graph.get_node("ITR_2026:RULE:5") is None
    storage.close()


async def test_learn_rules_fixture_creates_rule_form_and_cross_reference(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    settings = make_settings()
    agent = make_agent(storage, settings)
    doc = SourceBundleLoader().load_file(
        FIXTURES / "docling_rules.json",
        metadata=BundleMetadata(
            statute_code="ITR_2026",
            statute_name="Income-tax Rules, 2026",
            year=2026,
            doc_type="rules",
        ),
    )

    report = await agent.learn_document(doc, run_id="run-rules", mode="off")
    assert report.status == "completed"
    assert report.rejected == []
    assert report.counts["rules"] == 3
    assert report.counts["sections"] == 0
    assert report.counts["forms"] == 1
    assert report.counts["embeddings"] == report.counts["chunks"]

    graph = storage.graph
    rule1 = graph.get_node("ITR_2026:RULE:1")
    assert rule1 is not None
    assert rule1.label == "Rule"
    assert rule1.properties["rule_no"] == "1"
    assert rule1.properties["has_full_text"] is True
    form = graph.get_node("ITR_2026:FORM:3CD")
    assert form is not None
    assert form.label == "Form"
    assert form.properties["form_no"] == "3CD"
    assert form.properties["has_full_text"] is True

    rule3_out = graph.edges_of("ITR_2026:RULE:3", direction="out")
    assert any(
        edge.edge_type == "CROSS_REFERENCES" and edge.target_uid == "ITA_2025:SEC:15"
        for edge in rule3_out
    )
    rule2_out = graph.edges_of("ITR_2026:RULE:2", direction="out")
    assert any(
        edge.edge_type == "CROSS_REFERENCES" and edge.target_uid == "ITA_2025:SEC:15"
        for edge in graph.edges_of("ITR_2026:RULE:3", direction="out")
    )
    assert all(edge.target_uid != "ITR_2026:SEC:15" for edge in rule2_out)

    form_chunk = storage.fts.get("ITR_2026:FORM:3CD")
    assert form_chunk is not None
    assert form_chunk.entity_type == "form"
    assert "ABCDE1234F" in form_chunk.markdown_content
    rule_chunk = storage.fts.get("ITR_2026:RULE:1")
    assert rule_chunk is not None
    assert rule_chunk.entity_type == "rule"
    storage.close()
