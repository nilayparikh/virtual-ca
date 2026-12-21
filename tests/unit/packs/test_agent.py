"""Pack learning, replacement, removal, hard reset and KB transfer tests."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from tests.unit.packs.helpers import (
    ADVANCE,
    ALL_EXAMPLES,
    EFILING,
    HRA_V1,
    HRA_V2,
    REBATE,
    SLAB,
    TDS,
    add_all_example_anchors,
    add_anchor_nodes,
    make_pack_agent,
    make_pack_settings,
    make_pack_storage,
    pack_anchor_uids,
    write_json,
)
from virtual_ca.app import collect_stats
from virtual_ca.models import ActiveLegalContext, GraphEdge, SessionState
from virtual_ca.packs.agent import PackAgent
from virtual_ca.packs.models import PackNotFoundError, PackValidationError
from virtual_ca.storage.factory import create_storage
from virtual_ca.storage.local.transfer import export_kb, import_kb


def _baseline(storage: object) -> dict[str, object]:
    from virtual_ca.storage.factory import Storage

    assert isinstance(storage, Storage)
    return {
        "chunks": storage.fts.count(),
        "vectors": storage.vector.count(),
        "nodes": storage.graph.stats()["nodes"],
        "edges": storage.graph.stats()["edges"],
        "info_packs": storage.packs.count(),
        "labels": dict(sorted(storage.graph.label_counts().items())),
    }


def _edit_pack(tmp_path: Path, source: Path = HRA_V1) -> Path:
    target = tmp_path / (source.name + "-edit")
    shutil.copytree(source, target)
    manifest_path = target / "pack.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["revision"] = "v2-edited"
    write_json(manifest_path, payload)
    return target


async def test_validate_and_learn_all_examples_with_replacement(tmp_path: Path) -> None:
    storage = make_pack_storage(tmp_path, "all")
    settings = make_pack_settings()
    anchors = add_all_example_anchors(storage)
    agent = make_pack_agent(storage, settings)

    # Validate is read-only and passes for all seven examples.
    for path in ALL_EXAMPLES:
        report = agent.validate(path)
        assert report.pack_id
        assert report.errors == []
    assert storage.fts.count() == 0
    assert storage.packs.count() == 0

    order = [HRA_V1, HRA_V2, EFILING, TDS, SLAB, REBATE, ADVANCE]
    reports = [await agent.learn(path) for path in order]
    assert all(report.status == "learned" for report in reports)
    assert reports[0].replaced is False
    assert reports[1].replaced is True
    assert reports[1].revision == "v2"

    records = agent.list_packs()
    assert [record.pack_id for record in records] == [
        "ADVANCE_TAX_INSTALMENTS",
        "EFILING_RETURN_PROCEDURE",
        "HRA_EXEMPTION",
        "REBATE_MARGINAL_RELIEF",
        "TAX_SLAB_STRUCTURE",
        "TDS_SALARY_COMPLIANCE",
    ]
    assert len(records) == 6
    hra = agent.get_pack("HRA_EXEMPTION")
    assert hra is not None
    assert hra.revision == "v2"
    assert hra.unit_count == 5
    assert hra.fact_count == 3
    assert hra.anchor_count == 4

    # Everything has vectors and chunks; statistical counts are consistent.
    stats = collect_stats(storage)
    assert stats["chunks"] == stats["vectors"] == 40
    assert stats["info_packs"] == 6
    assert stats["mandatory_packs"] == 3
    assert stats["developmental_packs"] == 3
    assert stats["info_pack_units"] == 25
    assert stats["info_pack_facts"] == 15
    assert stats["info_units"] == 40
    assert storage.graph.stats()["nodes"] == len(anchors) + 6 + 40

    # HRA v2 replaced v1 facts/content; v1 threshold is gone.
    fact = storage.fts.get("PACK:HRA_EXEMPTION:FACT:hra.rent_receipt_threshold")
    assert fact is not None
    assert fact.metadata.fact_value == 150000
    assert fact.metadata.revision == "v2"
    assert fact.statute_code is None
    non_metro = storage.fts.get("PACK:HRA_EXEMPTION:FACT:hra.non_metro_exemption_rate")
    assert non_metro is not None
    assert non_metro.metadata.fact_value == 45
    assert all(
        "₹100,000" not in chunk.markdown_content for chunk in storage.fts.get_many(hra.chunk_uids)
    )
    table = storage.fts.get("PACK:TAX_SLAB_STRUCTURE:UNIT:illustrative-slabs-table-1")
    assert table is not None
    assert table.metadata.unit_kind == "table"
    assert "| Total income slab | Rate |" in table.markdown_content

    # Deterministic filters work on FTS and vectors.
    from virtual_ca.models import HardFilters

    fts_units = storage.fts.search("rebate", top_k=20, filters=HardFilters(track="developmental"))
    assert fts_units
    development_chunks = storage.fts.get_many([hit.uid for hit in fts_units])
    assert all(chunk.metadata.track == "developmental" for chunk in development_chunks)
    pack_chunks = storage.fts.search(
        "threshold", top_k=20, filters=HardFilters(pack_id="HRA_EXEMPTION")
    )
    assert pack_chunks
    assert all(hit.uid.startswith("PACK:HRA_EXEMPTION:") for hit in pack_chunks)
    vector_hits = storage.vector.search(
        [1.0, *([0.0] * 7)], top_k=20, filters=HardFilters(track="mandatory")
    )
    assert vector_hits
    storage.close()


async def test_same_fingerprint_skips_and_track_change_is_rejected(tmp_path: Path) -> None:
    storage = make_pack_storage(tmp_path, "idempotent")
    settings = make_pack_settings()
    add_anchor_nodes(storage, pack_anchor_uids(HRA_V1))
    agent = make_pack_agent(storage, settings)

    first = await agent.learn(HRA_V1)
    assert first.status == "learned"
    before = _baseline(storage)
    second = await agent.learn(HRA_V1)
    assert second.status == "skipped"
    assert second.replaced is False
    assert second.fingerprint == first.fingerprint
    assert _baseline(storage) == before

    # Same pack_id with a different track is rejected before any write.
    changed = tmp_path / "changed-track"
    shutil.copytree(HRA_V1, changed)
    manifest_path = changed / "pack.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["track"] = "developmental"
    write_json(manifest_path, payload)
    with pytest.raises(PackValidationError, match="already learned as 'mandatory'"):
        agent.validate(changed)
    with pytest.raises(PackValidationError, match="already learned as 'mandatory'"):
        await agent.learn(changed)
    assert _baseline(storage) == before
    assert agent.get_pack("HRA_EXEMPTION") is not None
    assert agent.get_pack("HRA_EXEMPTION").revision == "v1"  # type: ignore[union-attr]
    storage.close()


async def test_replacement_is_atomic_and_rolls_back_on_commit_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage = make_pack_storage(tmp_path, "rollback")
    settings = make_pack_settings()
    add_anchor_nodes(storage, pack_anchor_uids(HRA_V1))
    agent = make_pack_agent(storage, settings)
    await agent.learn(HRA_V1)
    before = _baseline(storage)
    v1_chunks = {
        chunk.uid: chunk.markdown_content
        for chunk in storage.fts.get_many(agent.get_pack("HRA_EXEMPTION").chunk_uids)
    }  # type: ignore[union-attr]
    v1_edges = sorted(
        (edge.source_uid, edge.target_uid, edge.edge_type, edge.properties.get("quote"))
        for uid in agent.get_pack("HRA_EXEMPTION").node_uids  # type: ignore[union-attr]
        for edge in storage.graph.edges_of(uid, direction="both")
    )

    registry = storage.packs
    original_upsert = registry.upsert

    def failing_upsert(record: object) -> None:
        from virtual_ca.models import InfoPackRecord

        assert isinstance(record, InfoPackRecord)
        if record.revision == "v2":
            raise RuntimeError("simulated registry failure")
        original_upsert(record)

    monkeypatch.setattr(registry, "upsert", failing_upsert)
    with pytest.raises(RuntimeError, match="simulated registry failure"):
        await agent.learn(HRA_V2)
    monkeypatch.setattr(registry, "upsert", original_upsert)

    assert _baseline(storage) == before
    record = agent.get_pack("HRA_EXEMPTION")
    assert record is not None
    assert record.revision == "v1"
    restored = {
        chunk.uid: chunk.markdown_content for chunk in storage.fts.get_many(record.chunk_uids)
    }
    assert restored == v1_chunks
    restored_edges = sorted(
        (edge.source_uid, edge.target_uid, edge.edge_type, edge.properties.get("quote"))
        for uid in record.node_uids
        for edge in storage.graph.edges_of(uid, direction="both")
    )
    assert restored_edges == v1_edges
    assert (
        storage.fts.get("PACK:HRA_EXEMPTION:FACT:hra.non_metro_exemption_rate").metadata.fact_value
        == 40
    )  # type: ignore[union-attr]
    storage.close()


async def test_embedding_failure_degrades_to_fts_and_pack_can_still_be_queryable(
    tmp_path: Path,
) -> None:
    storage = make_pack_storage(tmp_path, "embed-fail")
    settings = make_pack_settings()
    add_anchor_nodes(storage, pack_anchor_uids(REBATE))
    agent = make_pack_agent(storage, settings, fail_embeddings=True)
    report = await agent.learn(REBATE)
    assert report.status == "learned"
    assert any("embedding failed" in warning for warning in report.warnings)
    assert report.counts["embeddings"] == 0
    assert storage.fts.count() == 6
    assert storage.vector.count() == 0
    record = agent.get_pack("REBATE_MARGINAL_RELIEF")
    assert record is not None
    assert record.unit_count == 4
    assert record.fact_count == 2
    storage.close()


async def test_remove_reset_by_track_full_and_orphan_sweep(tmp_path: Path) -> None:
    storage = make_pack_storage(tmp_path, "reset")
    settings = make_pack_settings()
    anchors = add_all_example_anchors(storage)
    baseline = _baseline(storage)
    agent = make_pack_agent(storage, settings)

    await agent.learn(HRA_V1)
    await agent.learn(SLAB)
    await agent.learn(REBATE)
    hra_uid = "PACK:HRA_EXEMPTION:UNIT:purpose-and-scope"
    session = SessionState(
        session_id="sess-pack",
        active_context=ActiveLegalContext(
            active_uids=[hra_uid, "ITA_2025:SEC:19"],
            active_section=hra_uid,
            last_provisos=[hra_uid],
        ),
    )
    storage.sessions.save(session)

    # remove single pack (dry-run then actual), pruning stale session working memory
    preview = agent.remove("REBATE_MARGINAL_RELIEF", dry_run=True)
    assert preview.dry_run is True
    assert preview.counts["chunks"] == 6
    assert agent.get_pack("REBATE_MARGINAL_RELIEF") is not None
    removed = agent.remove("REBATE_MARGINAL_RELIEF")
    assert removed.status == "removed"
    assert removed.dry_run is False
    assert agent.get_pack("REBATE_MARGINAL_RELIEF") is None
    assert {record.pack_id for record in agent.list_packs()} == {
        "HRA_EXEMPTION",
        "TAX_SLAB_STRUCTURE",
    }
    with pytest.raises(PackNotFoundError):
        agent.remove("REBATE_MARGINAL_RELIEF")

    # mandatory-only reset leaves developmental packs intact and prunes stale STM UIDs
    dry = agent.reset(track="mandatory", dry_run=True)
    assert dry.dry_run is True
    assert dry.packs_removed == 1
    assert dry.chunks_removed == 8
    assert agent.get_pack("HRA_EXEMPTION") is not None
    mandatory_reset = agent.reset(track="mandatory")
    assert mandatory_reset.removed_pack_ids == ["HRA_EXEMPTION"]
    assert {record.pack_id for record in agent.list_packs()} == {"TAX_SLAB_STRUCTURE"}
    pruned = storage.sessions.load("sess-pack")
    assert pruned is not None
    assert pruned.active_context.active_uids == ["ITA_2025:SEC:19"]
    assert pruned.active_context.active_section is None
    assert pruned.active_context.last_provisos == []

    # full reset removes everything left and restores exact baseline counts
    full = agent.reset()
    assert full.removed_pack_ids == ["TAX_SLAB_STRUCTURE"]
    assert _baseline(storage) == baseline
    assert storage.fts.count() == 0
    assert storage.vector.count() == 0
    assert storage.packs.count() == 0
    assert storage.graph.label_counts() == baseline["labels"]
    assert storage.graph.stats()["edges"] == 0
    again = agent.reset()
    assert again.packs_removed == 0
    assert again.chunks_removed == 0
    assert _baseline(storage) == baseline

    # Orphan pack artifacts (registry row lost) are swept by a full reset.
    await agent.learn(SLAB)
    storage.packs.delete("TAX_SLAB_STRUCTURE")
    assert storage.fts.count() > 0
    storage.graph.delete_nodes(["PACK:TAX_SLAB_STRUCTURE"])  # leave InfoUnits orphaned
    assert storage.graph.stats()["nodes"] > len(anchors)
    orphan_reset = agent.reset()
    assert orphan_reset.chunks_removed == 7
    assert orphan_reset.nodes_removed > 0
    assert _baseline(storage) == baseline
    assert storage.graph.label_counts() == baseline["labels"]
    storage.close()


async def test_pack_links_protect_statutory_anchor_nodes_during_stat_force_relearn(
    tmp_path: Path,
) -> None:
    storage = make_pack_storage(tmp_path, "protect")
    settings = make_pack_settings()
    add_all_example_anchors(storage)
    hra_anchors = pack_anchor_uids(HRA_V1)
    agent = make_pack_agent(storage, settings)
    await agent.learn(HRA_V1)

    # A statutory doc-scoped reconciliation must not delete anchors still referenced by a pack.
    storage.graph.delete_by_doc("statutory-base")
    for uid in hra_anchors:
        assert storage.graph.get_node(uid) is not None
    pack_edge = storage.graph.edges_of(
        "ITA_2025:SEC:19", direction="in", edge_types={"SUPPLEMENTS"}
    )
    assert pack_edge
    assert all(edge.source_uid.startswith("PACK:HRA_EXEMPTION:") for edge in pack_edge)
    # Re-adding a statutory edge for one anchor still works alongside pack edges.
    storage.graph.upsert_edge(
        GraphEdge(
            source_uid="ITA_2025:SEC:19",
            target_uid="ITA_2025:SEC:392",
            edge_type="CROSS_REFERENCES",
        )
    )
    assert (
        len(storage.graph.edges_of("ITA_2025:SEC:19", direction="in", edge_types={"SUPPLEMENTS"}))
        >= 1
    )
    storage.close()


async def test_kb_export_import_roundtrip_preserves_packs_and_reset(tmp_path: Path) -> None:
    from virtual_ca.config import Settings

    src_settings = Settings(
        _env_file=None,
        local_kb_dir=tmp_path / "src-kb",
        stm_db_path=tmp_path / "src-kb" / "sessions.db",
        embedding_dim=8,
        vector_collection_name="pack_transfer",
    )
    src_storage = create_storage(src_settings)
    add_anchor_nodes(src_storage, pack_anchor_uids(HRA_V1))
    baseline_src = _baseline(src_storage)
    src_agent = PackAgent(
        src_storage,
        settings=src_settings,
        embeddings=make_pack_agent(src_storage, src_settings)._embeddings,  # reuse fake transport
    )
    await src_agent.learn(HRA_V2)
    source_stats = collect_stats(src_storage)
    src_storage.close()

    package = tmp_path / "exported-pack-kb"
    exported = export_kb(src_settings, package)
    assert exported.meta.schema_version == 2
    assert exported.meta.counts["info_packs"] == 1

    dst_settings = Settings(
        _env_file=None,
        local_kb_dir=tmp_path / "dst-kb",
        stm_db_path=tmp_path / "dst-kb" / "sessions.db",
        embedding_dim=8,
        vector_collection_name="pack_transfer",
    )
    _ = import_kb(dst_settings, package)
    dst_storage = create_storage(dst_settings)
    assert collect_stats(dst_storage) == source_stats
    dst_agent = PackAgent(dst_storage, settings=dst_settings)
    record = dst_agent.get_pack("HRA_EXEMPTION")
    assert record is not None
    assert record.revision == "v2"
    fact = dst_storage.fts.get("PACK:HRA_EXEMPTION:FACT:hra.rent_receipt_threshold")
    assert fact is not None
    assert fact.metadata.fact_value == 150000
    reset = dst_agent.reset()
    assert reset.packs_removed == 1
    # Anchors remain; all pack artifacts are gone.
    assert _baseline(dst_storage)["chunks"] == 0
    assert _baseline(dst_storage)["vectors"] == 0
    assert _baseline(dst_storage)["nodes"] == baseline_src["nodes"]
    dst_storage.close()
