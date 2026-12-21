"""Serving integration tests for mandatory/developmental information packs."""

from __future__ import annotations

from pathlib import Path

from tests.unit.packs.helpers import (
    HRA_V1,
    HRA_V2,
    REBATE,
    add_anchor_nodes,
    make_pack_agent,
    pack_anchor_uids,
)
from tests.unit.serving.helpers import (
    lexical_vector,
    make_lexical_embeddings,
    make_settings,
    make_storage,
)
from virtual_ca.models import (
    Applicability,
    Chunk,
    ChunkMetadata,
    ContextBlock,
    HardFilters,
)
from virtual_ca.packs.agent import PackAgent
from virtual_ca.serving.context import (
    assemble_context,
    authority_tier_for_chunk,
    chunk_to_block,
    render_context,
)
from virtual_ca.serving.retrieval import RetrievalEngine
from virtual_ca.serving.tools import TOOL_SCHEMAS, ServingTools, compact_block
from virtual_ca.serving.verifier import verify_answer
from virtual_ca.storage.factory import Storage


async def _setup(
    tmp_path: Path,
    name: str,
    packs: list[Path] | None = None,
    *,
    with_embeddings: bool = True,
) -> tuple[Storage, object, PackAgent, object]:
    settings = make_settings(expansion_top_k=5, default_query_top_k=8)
    storage = make_storage(tmp_path, name)
    anchors: set[str] = set()
    for pack in packs or [HRA_V1]:
        anchors.update(pack_anchor_uids(pack))
    anchors.add("ITA_2025:SEC:19")
    add_anchor_nodes(storage, anchors)
    static = Chunk(
        uid="ITA_2025:SEC:19",
        doc_id="statutory-doc",
        statute_code="ITA_2025",
        entity_type="section",
        title="Deductions from salaries.",
        markdown_content=(
            "Deductions from salaries. Standard deduction and salary deductions apply to "
            "income from salary."
        ),
        metadata=ChunkMetadata(
            context_header="Income-tax Act, 2025 - Deductions from salaries",
            applicability=Applicability(assessment_year="AY 2026-27"),
        ),
    )
    storage.fts.index_chunks([static])
    if with_embeddings:
        storage.vector.upsert(
            [static],
            [lexical_vector(static.markdown_content, settings.embedding_dim)],
        )
    agent = make_pack_agent(storage, settings)
    for pack in packs or [HRA_V1]:
        await agent.learn(pack)
    return storage, settings, agent, static


async def test_authority_order_pack_tier_and_rendering() -> None:
    statutory = chunk_to_block(
        Chunk(
            uid="ITA_2025:SEC:19",
            statute_code="ITA_2025",
            entity_type="section",
            title="Statutory",
            markdown_content="Statutory text",
            metadata=ChunkMetadata(context_header="Act header"),
        )
    )
    mandatory_chunk = Chunk(
        uid="PACK:HRA_EXEMPTION:UNIT:purpose-and-scope",
        statute_code=None,
        entity_type="info_unit",
        title="Purpose and scope",
        markdown_content="Supplemental mandatory guidance.",
        metadata=ChunkMetadata(
            context_header="HRA pack | mandatory pack HRA_EXEMPTION rev v1 | Purpose and scope",
            track="mandatory",
            pack_id="HRA_EXEMPTION",
            revision="v1",
            issuer="Virtual CA illustrative examples",
            pack_title="HRA pack",
            unit_kind="text",
            anchors=["ITA_2025:SEC:19"],
        ),
    )
    developmental_chunk = Chunk(
        uid="PACK:REBATE_MARGINAL_RELIEF:UNIT:scope",
        statute_code=None,
        entity_type="info_unit",
        title="Scope",
        markdown_content="Supplemental developmental guidance.",
        metadata=ChunkMetadata(
            context_header="Rebate pack | developmental pack REBATE_MARGINAL_RELIEF | Scope",
            track="developmental",
            pack_id="REBATE_MARGINAL_RELIEF",
            revision="v1",
            unit_kind="text",
            anchors=["ITA_2025:SEC:156"],
        ),
    )
    memory_chunk = Chunk(
        uid="ITA_2025:MEM:SEC-19-summary",
        statute_code="ITA_2025",
        entity_type="memory_note",
        title="Memory note",
        markdown_content="Derived memory note.",
        metadata=ChunkMetadata(context_header="Memory", memory_kind="summary"),
    )
    assert authority_tier_for_chunk(mandatory_chunk) == "mandatory"
    assert authority_tier_for_chunk(developmental_chunk) == "developmental"
    mandatory = chunk_to_block(mandatory_chunk)
    developmental = chunk_to_block(developmental_chunk)
    assert mandatory.track == "mandatory"
    assert mandatory.pack_id == "HRA_EXEMPTION"
    assert mandatory.anchors == ["ITA_2025:SEC:19"]
    assert mandatory.authority_tier == "mandatory"

    blocks = [
        chunk_to_block(memory_chunk),
        developmental,
        mandatory,
        statutory,
    ]
    scores = {
        "ITA_2025:SEC:19": 0.2,
        "PACK:HRA_EXEMPTION:UNIT:purpose-and-scope": 0.9,
        "PACK:REBATE_MARGINAL_RELIEF:UNIT:scope": 0.8,
        "ITA_2025:MEM:SEC-19-summary": 100.0,
    }
    assembled = assemble_context(blocks, scores, max_chars=100_000)
    assert [block.authority_tier for block in assembled] == [
        "current_act",
        "mandatory",
        "developmental",
        "memory",
    ]

    text = render_context([mandatory])
    assert 'track="mandatory"' in text
    assert 'pack_id="HRA_EXEMPTION"' in text
    assert 'revision="v1"' in text
    assert 'unit_kind="text"' in text
    assert "pack_track: mandatory" in text
    assert "pack_id: HRA_EXEMPTION" in text
    assert "anchors: ITA_2025:SEC:19" in text
    assert 'statute=""' in text
    # Existing statutory block rendering shape is unchanged.
    assert '<context_block uid="ITA_2025:SEC:19" statute="ITA_2025"' in render_context([statutory])


async def test_retrieval_anchor_expansion_labels_and_filters(tmp_path: Path) -> None:
    storage, settings, _agent, _static = await _setup(tmp_path, "anchor-expand")
    engine = RetrievalEngine(storage, settings, embeddings=make_lexical_embeddings(settings))
    result = await engine.retrieve("deductions from salaries standard deduction", top_k=6)
    uids = [block.uid for block in result.blocks]
    assert "ITA_2025:SEC:19" in uids
    pack_blocks = [block for block in result.blocks if block.entity_type == "info_unit"]
    assert pack_blocks, "anchor expansion should pull linked mandatory pack units"
    assert all(
        block.track == "mandatory" and block.pack_id == "HRA_EXEMPTION" for block in pack_blocks
    )
    assert any(block.anchors for block in pack_blocks)
    assert any(block.uid == "PACK:HRA_EXEMPTION:UNIT:purpose-and-scope" for block in pack_blocks)
    # Statutory primary content is ordered before supplemental pack blocks.
    statutory_positions = [i for i, block in enumerate(result.blocks) if block.track == "statutory"]
    pack_positions = [i for i, block in enumerate(result.blocks) if block.track != "statutory"]
    assert max(statutory_positions) < min(pack_positions)
    assert result.trace["active_packs"][0]["pack_id"] == "HRA_EXEMPTION"
    assert result.trace["active_packs"][0]["track"] == "mandatory"

    # Direct hybrid search can restrict to a track/pack using deterministic filters.
    blocks, _trace = await engine.hybrid_search(
        "house rent allowance", top_k=10, filters=HardFilters(track="mandatory")
    )
    assert blocks
    assert all(block.entity_type == "info_unit" for block in blocks)
    assert all(block.pack_id == "HRA_EXEMPTION" for block in blocks)
    empty, _ = await engine.hybrid_search(
        "house rent allowance", top_k=5, filters=HardFilters(track="developmental")
    )
    assert empty == []

    # Neighborhood with supplements category exposes linked pack units.
    neighborhood, relations = engine.section_neighborhood(
        "ITA_2025:SEC:19", include=["supplements"]
    )
    neighborhood_packs = [block for block in neighborhood if block.entity_type == "info_unit"]
    assert neighborhood_packs
    assert any(
        relation.get("edge_type") == "SUPPLEMENTS"
        for block in neighborhood_packs
        for relation in relations.get(block.uid, [])
    )

    # Serving tools expose the new fields/filters and compact pack metadata.
    compact = compact_block(pack_blocks[0])
    assert compact["track"] == "mandatory"
    assert compact["pack_id"] == "HRA_EXEMPTION"
    assert compact["anchors"]
    tools = ServingTools(engine, settings)
    execution = await tools.execute(
        "hybrid_search",
        {"query": "house rent allowance", "filters": {"pack_id": "HRA_EXEMPTION"}, "top_k": 5},
    )
    assert execution.error is None
    assert execution.blocks
    assert all(block.pack_id == "HRA_EXEMPTION" for block in execution.blocks)
    schema = next(
        schema for schema in TOOL_SCHEMAS if schema["function"]["name"] == "hybrid_search"
    )
    filter_props = schema["function"]["parameters"]["properties"]["filters"]["properties"]
    assert "track" in filter_props
    assert "pack_id" in filter_props
    neighborhood_schema = next(
        schema
        for schema in TOOL_SCHEMAS
        if schema["function"]["name"] == "get_section_neighborhood"
    )
    include_enum = neighborhood_schema["function"]["parameters"]["properties"]["include"]["items"][
        "enum"
    ]
    assert "supplements" in include_enum
    await engine.close()
    storage.close()


async def test_revision_replacement_and_reset_reflected_in_serving(tmp_path: Path) -> None:
    storage, settings, agent, _static = await _setup(tmp_path, "revision", [HRA_V1])
    agent = PackAgent(
        storage,
        settings=settings,
        embeddings=make_lexical_embeddings(settings),
    )
    engine = RetrievalEngine(storage, settings, embeddings=make_lexical_embeddings(settings))

    v1_blocks, _ = await engine.hybrid_search(
        "non metro exemption rate", top_k=10, filters=HardFilters(pack_id="HRA_EXEMPTION")
    )
    assert v1_blocks
    v1_facts = {
        block.uid: block.markdown_content
        for block in v1_blocks
        if block.uid == "PACK:HRA_EXEMPTION:FACT:hra.non_metro_exemption_rate"
    }
    assert v1_facts
    assert "40 percent" in next(iter(v1_facts.values()))

    await agent.learn(HRA_V2)
    v2_blocks, _ = await engine.hybrid_search(
        "non metro exemption rate", top_k=10, filters=HardFilters(pack_id="HRA_EXEMPTION")
    )
    fact = next(
        block
        for block in v2_blocks
        if block.uid == "PACK:HRA_EXEMPTION:FACT:hra.non_metro_exemption_rate"
    )
    assert "45 percent" in fact.markdown_content
    assert fact.revision == "v2"
    assert all("40 percent" not in block.markdown_content for block in v2_blocks)

    reset = agent.reset()
    assert reset.packs_removed == 1
    after_blocks, _ = await engine.hybrid_search(
        "non metro exemption rate", top_k=10, filters=HardFilters(track="mandatory")
    )
    assert after_blocks == []
    result = await engine.retrieve("house rent allowance claims", top_k=5)
    assert all(block.track == "statutory" for block in result.blocks)
    assert all(not block.uid.startswith("PACK:") for block in result.blocks)
    await engine.close()
    storage.close()


async def test_pack_verifier_attribution_and_grounded_answer(tmp_path: Path) -> None:
    storage, settings, _agent, _static = await _setup(tmp_path, "verify", [HRA_V1, REBATE])
    engine = RetrievalEngine(storage, settings, embeddings=make_lexical_embeddings(settings))
    result = await engine.retrieve(
        "house rent allowance claims before deducting tax on salary", top_k=8
    )
    pack_unit = next(
        block for block in result.blocks if block.uid == "PACK:HRA_EXEMPTION:UNIT:purpose-and-scope"
    )
    answer = (
        "As supplemental mandatory guidance, the employer should verify house rent allowance "
        f"claims before deducting tax on salary [{pack_unit.uid}], read with the statutory "
        "salary deduction anchor [ITA_2025:SEC:19]."
    )
    report = verify_answer(answer, result.blocks, storage.graph)
    assert report.passed, [failure.model_dump() for failure in report.hard_failures]
    assert report.checks["supplement_attribution"] is True

    # Supplemental blocks without pack_id metadata fail deterministic verification.
    fake = ContextBlock(
        uid="PACK:UNATTRIBUTED:UNIT:missing-meta",
        statute_code=None,
        entity_type="info_unit",
        title="Bad supplemental block",
        markdown_content="Supplemental text without pack metadata.",
        authority_tier="mandatory",
        track="mandatory",
        pack_id=None,
    )
    bad_report = verify_answer(f"Supplemental claim [{fake.uid}].", [fake], storage.graph)
    assert bad_report.passed is False
    assert any(failure.code == "unattributed_supplement" for failure in bad_report.hard_failures)
    # Statutory-only answers are unaffected by the supplement check.
    stat_block = chunk_to_block(_static)
    stat_answer = (
        "Deductions from salaries are covered by the statutory provision [ITA_2025:SEC:19]."
    )
    stat_report = verify_answer(stat_answer, [stat_block], storage.graph)
    assert stat_report.passed is True
    assert stat_report.checks["supplement_attribution"] is True
    await engine.close()
    storage.close()


async def test_developmental_pack_authority_when_learning_both_tracks(tmp_path: Path) -> None:
    storage, settings, _agent, _static = await _setup(tmp_path, "tracks", [HRA_V1, REBATE])
    engine = RetrievalEngine(storage, settings, embeddings=make_lexical_embeddings(settings))
    result = await engine.retrieve("maximum rebate resident individual marginal relief", top_k=10)
    developmental = [block for block in result.blocks if block.track == "developmental"]
    assert developmental
    assert all(block.pack_id == "REBATE_MARGINAL_RELIEF" for block in developmental)
    assert all(block.authority_tier == "developmental" for block in developmental)
    # All statutory primary blocks still precede supplemental blocks.
    tracks = [block.track for block in result.blocks]
    if "mandatory" in tracks:
        assert tracks.index("statutory") < tracks.index("mandatory")
        first_mand = tracks.index("mandatory")
        first_dev = tracks.index("developmental")
        assert first_mand < first_dev
    await engine.close()
    storage.close()
