"""Model contract tests: vocabularies, flag expansion, JSON round-trips, validation."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from pydantic import ValidationError

from virtual_ca.models import (
    Answer,
    Applicability,
    BundleMetadata,
    Chunk,
    ChunkMetadata,
    ContextBlock,
    ConversationTurn,
    DocumentRecord,
    GraphEdge,
    GraphNode,
    GraphSubgraph,
    HardFilters,
    LearningItem,
    LearningRun,
    LLMCacheEntry,
    MemoryNote,
    ProfileSlot,
    QueryRequest,
    QueryResult,
    ReviewItem,
    SessionState,
    SourceBlock,
    SourceDocument,
    TableData,
    TableManifest,
    TaxpayerProfile,
    TokenUsage,
    VerificationFailure,
    VerificationReport,
    utcnow,
)

SHA = "a" * 64


def _roundtrip(model: object) -> object:
    import json

    klass = type(model)
    raw = json.loads(model.model_dump_json())  # type: ignore[attr-defined]
    return klass.model_validate(raw)  # type: ignore[attr-defined]


class TestApplicabilityFlags:
    def test_categories_and_regime_flags(self) -> None:
        app = Applicability(
            taxpayer_categories=["Individual", "Company", "HUF"],
            regime="new",
        )
        flags = app.flags
        assert flags["applies_individual"] is True
        assert flags["applies_company"] is True
        assert flags["applies_huf"] is True
        assert flags["applies_firm"] is False
        assert flags["applies_unspecified"] is False
        assert flags["applies_new_regime"] is True
        assert flags["applies_old_regime"] is False
        assert flags["applies_regime_both"] is False

    def test_unspecified_defaults(self) -> None:
        flags = Applicability().flags
        assert flags["applies_unspecified"] is True
        assert flags["applies_old_regime"] is False
        assert flags["applies_new_regime"] is False

    def test_regime_both(self) -> None:
        assert Applicability(regime="both").flags["applies_regime_both"] is True

    def test_non_resident_is_separate_flag(self) -> None:
        flags = Applicability(taxpayer_categories=["Non-resident"]).flags
        assert flags["applies_non_resident"] is True
        assert flags["applies_individual"] is False


class TestChunkMetadata:
    def test_applicability_flags_are_synced(self) -> None:
        metadata = ChunkMetadata(
            applicability=Applicability(taxpayer_categories=["Firm"], regime="old")
        )
        assert metadata.applies_firm is True
        assert metadata.applies_old_regime is True
        assert metadata.applies_individual is False

    def test_explicit_flags_overridden_by_applicability(self) -> None:
        metadata = ChunkMetadata(
            applicability=Applicability(taxpayer_categories=["Individual"]),
            applies_individual=False,
        )
        assert metadata.applies_individual is True

    def test_confidence_bounds(self) -> None:
        with pytest.raises(ValidationError):
            ChunkMetadata(confidence=1.5)


class TestChunk:
    def test_json_roundtrip(self) -> None:
        chunk = Chunk(
            uid="ITA_2025:SEC:80C",
            doc_id="doc-1",
            statute_code="ITA_2025",
            entity_type="section",
            section_number="80C",
            title="Deduction in respect of certain payments",
            markdown_content="# 80C. ...",
            page_range=(12, 13),
            metadata=ChunkMetadata(
                context_header="header",
                mapping_type="direct",
                applicability=Applicability(taxpayer_categories=["Individual"]),
            ),
        )
        loaded = _roundtrip(chunk)
        assert loaded.model_dump() == chunk.model_dump()

    def test_page_range_validation(self) -> None:
        with pytest.raises(ValidationError):
            Chunk(
                uid="x",
                statute_code="ITA_2025",
                entity_type="section",
                markdown_content="t",
                page_range=(4, 3),
            )
        with pytest.raises(ValidationError):
            Chunk(
                uid="x",
                statute_code="ITA_2025",
                entity_type="section",
                markdown_content="t",
                page_range=(0, 3),
            )

    def test_invalid_entity_type_rejected(self) -> None:
        with pytest.raises(ValidationError):
            Chunk(uid="x", statute_code="ITA_2025", entity_type="faq", markdown_content="t")

    def test_extra_fields_rejected(self) -> None:
        with pytest.raises(ValidationError):
            Chunk.model_validate(
                {
                    "uid": "x",
                    "statute_code": "ITA_2025",
                    "entity_type": "section",
                    "markdown_content": "t",
                    "bogus": 1,
                }
            )


class TestSourceDocument:
    def test_roundtrip_with_blocks(self) -> None:
        document = SourceDocument(
            doc_id="doc-1",
            sha256=SHA,
            filename="Income-Tax-Act-2025.json",
            source_path="data/examples/income-tax-bare-2025-india/proprietary",
            source_format="docling_json_raw",
            metadata=BundleMetadata(
                statute_code="ITA_2025",
                statute_name="Income-tax Act, 2025",
                year=2025,
                effective_from=date(2026, 4, 1),
                statute_aliases=["new act"],
            ),
            blocks=[
                SourceBlock(
                    block_id="#/texts/1",
                    kind="text",
                    label="code",
                    text="Short title, extent and commencement. 1.",
                    page_no=84,
                ),
                SourceBlock(
                    block_id="#/tables/1",
                    kind="table",
                    label="table",
                    page_no=12,
                    table=TableData(grid=[["1", "CHAPTER I"], ["2", "CHAPTER I"]]),
                ),
            ],
            page_count=910,
            warnings=["rotated table detected"],
        )
        loaded = _roundtrip(document)
        assert loaded.model_dump() == document.model_dump()
        assert loaded.blocks[1].table is not None
        assert loaded.blocks[1].table.n_rows == 2
        assert loaded.blocks[1].table.n_cols == 2

    def test_block_payload_validation(self) -> None:
        with pytest.raises(ValidationError):
            SourceBlock(block_id="b", kind="text", text=None)
        with pytest.raises(ValidationError):
            SourceBlock(block_id="b", kind="table", table=None)

    def test_sha256_pattern(self) -> None:
        with pytest.raises(ValidationError):
            DocumentRecord(doc_id="d", sha256="not-hex", statute_code="ITA_2025")

    def test_table_manifest(self) -> None:
        manifest = TableManifest(
            table_id="#/tables/29",
            page_no=40,
            n_rows=20,
            n_cols=4,
            column_signature="sec|chapter|page|old",
            classification="comparative_mapping_table",
            confidence=0.97,
            column_roles={"new_col": 0, "old_col": 3},
            direction="new_to_old",
        )
        assert _roundtrip(manifest).model_dump() == manifest.model_dump()


class TestGraphModels:
    def test_edge_resolved_key_stability(self) -> None:
        edge_a = GraphEdge(
            source_uid="new",
            target_uid="old",
            edge_type="CROSS_REFERENCES",
            properties={"reference_text": "section 1"},
        )
        edge_b = GraphEdge(
            source_uid="new",
            target_uid="old",
            edge_type="CROSS_REFERENCES",
            properties={"reference_text": "section 2"},
        )
        keyed = GraphEdge(
            source_uid="new",
            target_uid="old",
            edge_type="CROSS_REFERENCES",
            key="r9",
        )
        assert edge_a.resolved_key() == "CROSS_REFERENCES"
        assert edge_b.resolved_key() == "CROSS_REFERENCES"
        assert keyed.resolved_key() == "r9"

    def test_explicit_key_wins(self) -> None:
        edge = GraphEdge(
            source_uid="a",
            target_uid="b",
            edge_type="MAPS_FROM",
            key="k1",
        )
        assert edge.resolved_key() == "k1"

    def test_subgraph_roundtrip(self) -> None:
        subgraph = GraphSubgraph(
            nodes=[GraphNode(uid="a", label="Section", properties={"stub": True})],
            edges=[
                GraphEdge(
                    source_uid="a",
                    target_uid="b",
                    edge_type="MAPS_FROM",
                    properties={"mapping_type": "direct"},
                )
            ],
        )
        assert _roundtrip(subgraph).model_dump() == subgraph.model_dump()

    def test_invalid_labels_rejected(self) -> None:
        with pytest.raises(ValidationError):
            GraphNode(uid="a", label="Paragraph")
        with pytest.raises(ValidationError):
            GraphEdge(source_uid="a", target_uid="b", edge_type="MENTIONS")


class TestHardFilters:
    def test_only_deterministic_keys_accepted(self) -> None:
        filters = HardFilters(statute_code="ITA_2025", entity_type="section", doc_id="d1")
        assert not filters.is_empty
        assert filters.items() == {
            "statute_code": "ITA_2025",
            "entity_type": "section",
            "doc_id": "d1",
        }
        assert HardFilters().is_empty

    def test_llm_derived_keys_rejected(self) -> None:
        with pytest.raises(ValidationError):
            HardFilters(regime="new")  # type: ignore[call-arg]
        with pytest.raises(ValidationError):
            HardFilters.model_validate({"taxpayer_category": "Individual"})


class TestMemoryNote:
    def test_to_chunk_mapping(self) -> None:
        note = MemoryNote(
            uid="ITA_2025:MEM:SEC-80C-summary",
            kind="summary",
            statute_code="ITA_2025",
            title="Summary",
            markdown_content="80C allows deductions.",
            source_uids=["ITA_2025:SEC:80C"],
            page_no=120,
            section_number="80C",
            applicability=Applicability(taxpayer_categories=["Individual"]),
            confidence=0.9,
            model="m",
            prompt_version="section_enricher_v1",
            learn_run_id="run-1",
        )
        chunk = note.to_chunk()
        assert chunk.entity_type == "memory_note"
        assert chunk.page_range == (120, 120)
        assert chunk.metadata.memory_kind == "summary"
        assert chunk.metadata.applies_individual is True
        assert chunk.metadata.source_uids == ["ITA_2025:SEC:80C"]

    def test_table_fact_maps_to_table_fact_entity(self) -> None:
        note = MemoryNote(
            uid="ITA_2025:MEM:TBL-0042-fact-03",
            kind="table_fact",
            statute_code="ITA_2025",
            markdown_content="Rate is 30%.",
        )
        assert note.to_chunk().entity_type == "table_fact"


class TestQueryAnswerModels:
    def test_query_result_roundtrip(self) -> None:
        result = QueryResult(
            question="What is section 80C?",
            blocks=[
                ContextBlock(
                    uid="ITA_2025:SEC:80C",
                    statute_code="ITA_2025",
                    entity_type="section",
                    markdown_content="text",
                    context_header="header",
                    has_full_text=True,
                    authority_tier="current_act",
                )
            ],
            trace={"hops": 1},
        )
        assert _roundtrip(result).model_dump() == result.model_dump()

    def test_answer_and_verification(self) -> None:
        answer = Answer(
            question="q",
            answer="Deduction allowed [ITA_2025:SEC:80C]",
            citations=[{"uid": "ITA_2025:SEC:80C"}],
            verification=VerificationReport(
                passed=False,
                hard_failures=[
                    VerificationFailure(
                        code="unknown_citation",
                        message="uid not in context",
                        detail="ITA_2025:SEC:999",
                    )
                ],
                warnings=["prior law only"],
                checks={"strict_uid": False},
            ),
            llm_calls=1,
        )
        loaded = _roundtrip(answer)
        assert loaded.verification.passed is False
        assert loaded.verification.hard_failures[0].code == "unknown_citation"

    def test_query_request_validation(self) -> None:
        assert QueryRequest(question="q").top_k is None
        with pytest.raises(ValidationError):
            QueryRequest(question="")
        with pytest.raises(ValidationError):
            QueryRequest(question="q", top_k=0)


class TestSessionModels:
    def test_full_roundtrip(self) -> None:
        state = SessionState(
            session_id="s1",
            expires_at=utcnow() + timedelta(hours=2),
            profile=TaxpayerProfile(
                tax_regime=ProfileSlot(value="New", confidence=0.7, source_turn=1),
            ),
            turns=[ConversationTurn(turn_index=0, role="user", content="hi")],
            rolling_summary="asked hi",
            token_estimate=5,
        )
        loaded = _roundtrip(state)
        assert loaded.model_dump() == state.model_dump()

    def test_expiry_boundary(self) -> None:
        now = utcnow()
        state = SessionState(session_id="s1", expires_at=now)
        assert state.is_expired(now) is True
        assert state.is_expired(now - timedelta(seconds=1)) is False
        assert SessionState(session_id="s2").is_expired() is False

    def test_profile_slot_confidence_bounds(self) -> None:
        with pytest.raises(ValidationError):
            ProfileSlot(value="Individual", confidence=1.2)


class TestLedgerModels:
    def test_learning_run_roundtrip(self) -> None:
        run = LearningRun(
            run_id="run-1",
            doc_id="doc-1",
            mode="auto",
            counts={"sections": 10},
            token_usage=TokenUsage(prompt_tokens=1, completion_tokens=2, llm_calls=1),
        )
        loaded = _roundtrip(run)
        assert loaded.model_dump() == run.model_dump()

    def test_learning_item_roundtrip(self) -> None:
        item = LearningItem(
            run_id="r", stage="s", item_id="i", status="accepted", payload={"uid": "x"}
        )
        assert _roundtrip(item).model_dump() == item.model_dump()

    def test_review_item_roundtrip(self) -> None:
        item = ReviewItem(run_id="r", stage="s", item_id="i", status="pending", reason="low")
        loaded = _roundtrip(item)
        assert loaded.id is None
        assert loaded.reason == "low"

    def test_llm_cache_entry_roundtrip(self) -> None:
        entry = LLMCacheEntry(
            cache_key="k",
            model="m",
            prompt_version="v1",
            response={"content": "hi", "nested": [1, 2]},
        )
        loaded = _roundtrip(entry)
        assert loaded.response == {"content": "hi", "nested": [1, 2]}
