"""Hybrid retrieval, expansion, Small-to-Big hydration, mapping, neighborhood tests."""

from __future__ import annotations

from pathlib import Path

from tests.unit.serving.helpers import (
    build_serving_kb,
    lexical_vector,
    make_chunk,
    make_lexical_embeddings,
    make_settings,
    make_storage,
)
from virtual_ca.models import (
    ActiveLegalContext,
    Applicability,
    ChunkMetadata,
    HardFilters,
    ProfileSlot,
    SessionState,
    TaxpayerProfile,
)
from virtual_ca.serving.retrieval import RetrievalEngine


async def test_hybrid_search_and_hard_filters(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="hybrid")
    embeddings = make_lexical_embeddings(settings)
    engine = RetrievalEngine(storage, settings, embeddings=embeddings)
    blocks, trace = await engine.hybrid_search(
        "Consolidated provision capital expenditure firm", top_k=5
    )
    uids = [block.uid for block in blocks]
    assert "ITA_2025:SEC:25" in uids
    assert trace["vector_hits"] > 0
    assert trace["fts_hits"] > 0
    assert all(block.statute_code == "ITA_2025" for block in blocks)

    filtered, _ = await engine.hybrid_search(
        "deduction return furnished",
        top_k=10,
        filters=HardFilters(statute_code="ITA_2025", entity_type="proviso"),
    )
    assert filtered
    assert all(block.entity_type == "proviso" for block in filtered)
    assert all(block.statute_code == "ITA_2025" for block in filtered)
    await engine.close()
    storage.close()


async def test_hybrid_search_soft_boost_reranks_without_hard_filter(tmp_path: Path) -> None:
    storage = make_storage(tmp_path, "boost")
    settings = make_settings()
    embeddings = make_lexical_embeddings(settings)
    matching = make_chunk(
        "ITA_2025:SEC:15",
        title="Deduction for individual",
        markdown_content="Special deduction for an individual taxpayer under the new regime.",
        metadata=ChunkMetadata(
            context_header="Individual new regime deduction",
            applicability=Applicability(
                assessment_year="AY 2026-27",
                taxpayer_categories=["Individual"],
                regime="new",
            ),
        ),
    )
    mismatch = make_chunk(
        "ITA_2025:SEC:16",
        title="Deduction for company",
        markdown_content="Special deduction for an individual taxpayer under the new regime.",
        metadata=ChunkMetadata(
            context_header="Individual new regime deduction",
            applicability=Applicability(
                assessment_year="AY 2026-27",
                taxpayer_categories=["Company"],
                regime="old",
            ),
        ),
    )
    chunks = [mismatch, matching]
    vectors = [
        lexical_vector(c.metadata.context_header + c.markdown_content, settings.embedding_dim)
        for c in chunks
    ]
    storage.fts.index_chunks(chunks)
    storage.vector.upsert(chunks, vectors)
    engine = RetrievalEngine(storage, settings, embeddings=embeddings)
    profile = TaxpayerProfile(
        assessee_type=ProfileSlot(value="Individual", confidence=0.9),
        tax_regime=ProfileSlot(value="New", confidence=0.9),
        assessment_year=ProfileSlot(value="AY 2026-27", confidence=0.9),
    )
    blocks, trace = await engine.hybrid_search(
        "special deduction individual new regime", top_k=5, profile=profile
    )
    uids = [block.uid for block in blocks]
    assert uids == ["ITA_2025:SEC:15", "ITA_2025:SEC:16"]  # mismatch preserved (no hard filter)
    assert trace["scores"]["ITA_2025:SEC:15"] > trace["scores"]["ITA_2025:SEC:16"]
    await engine.close()
    storage.close()


async def test_small_to_big_hydration_proviso_returns_parent_and_siblings(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="hydrate")
    engine = RetrievalEngine(storage, settings, embeddings=make_lexical_embeddings(settings))
    blocks = engine.get_chunk("ITA_2025:PROV:15-2")
    uids = [block.uid for block in blocks]
    assert uids[0] == "ITA_2025:SEC:15"  # parent section hydrated
    assert "ITA_2025:PROV:15-2" in uids
    assert "ITA_2025:PROV:15-1" in uids
    assert "ITA_2025:SUB:15-1" in uids
    assert "ITA_2025:EXPL:15-1" in uids
    assert all(block.has_full_text for block in blocks)
    assert blocks[0].markdown_content  # parent full content
    # Section chunk itself has no parent: returned directly.
    section_blocks = engine.get_chunk("ITA_2025:SEC:15")
    assert [block.uid for block in section_blocks] == ["ITA_2025:SEC:15"]
    await engine.close()
    storage.close()


async def test_retrieve_citation_seed_expansion_and_stub_blocks(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="retrieve")
    engine = RetrievalEngine(storage, settings, embeddings=make_lexical_embeddings(settings))
    result = await engine.retrieve("What does section 15 say about deductions?")
    assert "ITA_2025:SEC:15" in result.trace["seed_uids"]
    by_uid = {block.uid: block for block in result.blocks}
    assert "ITA_2025:SEC:15" in by_uid
    assert "ITA_2025:PROV:15-1" in by_uid
    assert "ITA_2025:PROV:15-2" in by_uid
    # 1-hop mapping expansion includes the prior-Act stub marked has_full_text=false.
    old_stub = by_uid.get("ITA_1961:SEC:15")
    assert old_stub is not None
    assert old_stub.has_full_text is False
    assert old_stub.stub is True
    assert old_stub.statute_code == "ITA_1961"
    # Footnote rule stub also has has_full_text=false.
    rule = by_uid.get("ITR_2026:RULE:163")
    assert rule is not None
    assert rule.has_full_text is False
    # Authority ordering puts current Act before prior Act / rules.
    ordered_uids = [block.uid for block in result.blocks]
    assert ordered_uids.index("ITA_2025:SEC:15") < ordered_uids.index("ITA_1961:SEC:15")
    await engine.close()
    storage.close()


async def test_retrieve_expands_memory_notes_and_children(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="notes")
    engine = RetrievalEngine(storage, settings, embeddings=make_lexical_embeddings(settings))
    result = await engine.retrieve("section 10 agricultural income exemption")
    by_uid = {block.uid: block for block in result.blocks}
    assert "ITA_2025:MEM:SEC-10-summary" in by_uid
    note = by_uid["ITA_2025:MEM:SEC-10-summary"]
    assert note.authority_tier == "memory"
    assert note.entity_type == "memory_note"
    assert note.metadata.memory_kind == "summary"
    assert "ITA_2025:PROV:10-1" in by_uid
    await engine.close()
    storage.close()


async def test_retrieve_working_memory_second_proviso(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="stmseed")
    engine = RetrievalEngine(storage, settings, embeddings=make_lexical_embeddings(settings))
    state = SessionState(
        session_id="s1",
        active_context=ActiveLegalContext(
            active_section="ITA_2025:SEC:15",
            last_provisos=["ITA_2025:PROV:15-1", "ITA_2025:PROV:15-2"],
        ),
    )
    result = await engine.retrieve("What does the second proviso say?", session=state)
    assert "ITA_2025:PROV:15-2" in result.trace["seed_uids"]
    uids = [block.uid for block in result.blocks]
    assert uids[0] == "ITA_2025:PROV:15-2" or "ITA_2025:PROV:15-2" in uids
    assert "ITA_2025:SEC:15" in uids  # hydrated parent
    await engine.close()
    storage.close()


async def test_embedding_failure_degrades_to_fts(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="degrade")
    embeddings = make_lexical_embeddings(settings, fail=True)
    engine = RetrievalEngine(storage, settings, embeddings=embeddings)
    blocks, trace = await engine.hybrid_search("agricultural income exemption", top_k=5)
    assert trace["embedding_degraded"] is True
    assert trace["fts_hits"] > 0
    assert blocks
    await engine.close()
    storage.close()


async def test_resolve_mapping_both_directions_and_statuses(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="mapping")
    engine = RetrievalEngine(storage, settings, embeddings=make_lexical_embeddings(settings))
    split = engine.resolve_mapping("20", "ITA_2025", "ITA_1961")
    assert split.payload["found"] is True
    assert split.payload["status"] == "split"
    assert {entry["old_uid"] for entry in split.payload["mappings"]} == {
        "ITA_1961:SEC:20",
        "ITA_1961:SEC:21",
    }
    assert all(entry["has_full_text"] is False for entry in split.payload["mappings"])
    assert split.payload["source_has_full_text"] is True
    assert any(block.uid == "ITA_1961:SEC:20" and not block.has_full_text for block in split.blocks)

    merged = engine.resolve_mapping("44", "ITA_1961", "ITA_2025")
    assert merged.payload["status"] == "merged"
    assert {entry["new_uid"] for entry in merged.payload["mappings"]} == {
        "ITA_2025:SEC:25",
        "ITA_2025:SEC:26",
    }
    assert all(entry["has_full_text"] is True for entry in merged.payload["mappings"])
    assert merged.payload["source_has_full_text"] is False

    new_only = engine.resolve_mapping("30", "ITA_2025", "ITA_1961")
    assert new_only.payload["found"] is True
    assert new_only.payload["status"] == "new"
    assert new_only.payload["mappings"] == []

    direct_reverse = engine.resolve_mapping("10", "1961", "2025")
    assert direct_reverse.payload["from_act"] == "ITA_1961"
    assert direct_reverse.payload["to_act"] == "ITA_2025"
    assert direct_reverse.payload["status"] == "direct"
    assert direct_reverse.payload["mappings"][0]["new_uid"] == "ITA_2025:SEC:10"

    # UID input and unsupported pairs / unknown sections.
    by_uid = engine.resolve_mapping("ITA_2025:SEC:20", "ITA_2025", "ITA_1961")
    assert by_uid.payload["status"] == "split"

    # Subsection/clause citations and child UIDs resolve to their base section.
    subsection = engine.resolve_mapping("20(1)", "ITA_2025", "ITA_1961")
    assert subsection.payload["found"] is True
    assert subsection.payload["section"] == "20"
    assert subsection.payload["status"] == "split"
    assert subsection.payload["source_uid"] == "ITA_2025:SEC:20"
    child_uid = engine.resolve_mapping("ITA_2025:SUB:20-1", "ITA_2025", "ITA_1961")
    assert child_uid.payload["status"] == "split"
    assert child_uid.payload["source_uid"] == "ITA_2025:SEC:20"
    old_subsection = engine.resolve_mapping("44(1)", "ITA_1961", "ITA_2025")
    assert old_subsection.payload["status"] == "merged"
    assert old_subsection.payload["source_uid"] == "ITA_1961:SEC:44"
    old_subsection_uid = engine.resolve_mapping("ITA_1961:SEC:44(1)", "ITA_1961", "ITA_2025")
    assert old_subsection_uid.payload["status"] == "merged"
    assert old_subsection_uid.payload["source_uid"] == "ITA_1961:SEC:44"

    bad_pair = engine.resolve_mapping("15", "ITA_2025", "ITR_2026")
    assert bad_pair.payload["found"] is False
    assert "error" in bad_pair.payload
    unknown = engine.resolve_mapping("999", "ITA_2025", "ITA_1961")
    assert unknown.payload["found"] is False
    assert "error" not in unknown.payload
    # A valid prior-Act section absent from the KB is found=false, not a tool error.
    absent_old = engine.resolve_mapping("202", "ITA_1961", "ITA_2025")
    assert absent_old.payload["found"] is False
    assert absent_old.payload["source_uid"] == "ITA_1961:SEC:202"
    assert "error" not in absent_old.payload
    await engine.close()
    storage.close()


async def test_section_neighborhood_categories_and_relations(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="neighborhood")
    engine = RetrievalEngine(storage, settings, embeddings=make_lexical_embeddings(settings))
    blocks, relations = engine.section_neighborhood("ITA_2025:SEC:10")
    by_uid = {block.uid: block for block in blocks}
    assert "ITA_2025:SEC:10" in by_uid
    assert "ITA_2025:PROV:10-1" in by_uid
    assert "ITA_2025:SUB:10-1" in by_uid
    assert "ITA_1961:SEC:10" in by_uid
    assert by_uid["ITA_1961:SEC:10"].has_full_text is False
    assert any(rel.get("mapping_type") == "direct" for rel in relations.get("ITA_1961:SEC:10", []))
    assert "ITA_2025:MEM:SEC-10-summary" in by_uid
    assert any(
        rel.get("edge_type") == "SUMMARIZES"
        for rel in relations.get("ITA_2025:MEM:SEC-10-summary", [])
    )

    # Include filter restricts categories.
    limited, _ = engine.section_neighborhood("ITA_2025:SEC:10", include=["mapping"])
    limited_uids = {block.uid for block in limited}
    assert "ITA_2025:SEC:10" in limited_uids
    assert "ITA_1961:SEC:10" in limited_uids
    assert "ITA_2025:MEM:SEC-10-summary" not in limited_uids

    # Rule neighborhood surfaces prescribed form stub with has_full_text=false.
    rule_blocks, rule_relations = engine.section_neighborhood(
        "ITR_2026:RULE:163", include=["forms"]
    )
    rule_by_uid = {block.uid: block for block in rule_blocks}
    assert "ITR_2026:FORM:3CD" in rule_by_uid
    assert rule_by_uid["ITR_2026:FORM:3CD"].has_full_text is False
    assert any(
        rel.get("edge_type") == "PRESCRIBES" for rel in rule_relations.get("ITR_2026:FORM:3CD", [])
    )
    await engine.close()
    storage.close()
