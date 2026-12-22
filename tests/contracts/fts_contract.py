"""Backend-agnostic FTSStore contract tests (every adapter must pass this suite)."""

from __future__ import annotations

from tests.contracts.helpers import make_chunk
from virtual_ca.models import Applicability, ChunkMetadata, HardFilters
from virtual_ca.storage.local.fts import sanitize_fts_query
from virtual_ca.storage.protocols import FTSStore


class FTSStoreContract:
    """Subclasses must provide :meth:`make_store` returning a fresh store."""

    def make_store(self) -> FTSStore:
        raise NotImplementedError

    def test_identifier_queries(self) -> None:
        store = self.make_store()
        chunks = [
            make_chunk("sec80", content="Deduction under section 80C applies to investments"),
            make_chunk("sec194", content="Interest deduction under section 194J for professionals"),
            make_chunk("form3cd", content="Tax audit report in Form 3CD of the rules"),
            make_chunk("clause2", content="Clause 2(1) of section 10 exempts agricultural income"),
        ]
        store.index_chunks(chunks)
        assert store.search("80C")[0].uid == "sec80"
        assert store.search("194J")[0].uid == "sec194"
        assert store.search("3CD")[0].uid == "form3cd"
        assert store.search("2(1)")[0].uid == "clause2"
        assert store.search("does not exist anywhere") == []

    def test_bm25_orders_by_term_frequency(self) -> None:
        store = self.make_store()
        store.index_chunks(
            [
                make_chunk("once", content="mentions 80C exactly once"),
                make_chunk("thrice", content="80C deduction, 80C provision, 80C relief rules"),
            ]
        )
        hits = store.search("80C")
        assert [hit.uid for hit in hits] == ["thrice", "once"]
        assert hits[0].score > hits[1].score

    def test_hard_filters(self) -> None:
        store = self.make_store()
        store.index_chunks(
            [
                make_chunk("a", statute_code="ITA_2025", entity_type="section", doc_id="d1"),
                make_chunk("b", statute_code="ITA_2025", entity_type="proviso", doc_id="d2"),
                make_chunk("c", statute_code="ITA_1961", entity_type="section", doc_id="d1"),
            ]
        )
        assert [
            h.uid for h in store.search("Statutory", filters=HardFilters(statute_code="ITA_2025"))
        ] == ["a", "b"]
        assert [
            h.uid for h in store.search("Statutory", filters=HardFilters(entity_type="proviso"))
        ] == ["b"]
        assert [h.uid for h in store.search("Statutory", filters=HardFilters(doc_id="d1"))] == [
            "a",
            "c",
        ]
        assert store.search("Statutory", filters=HardFilters(doc_id="missing")) == []

    def test_query_sanitization_never_raises(self) -> None:
        store = self.make_store()
        store.index_chunks([make_chunk("a", content="safe content")])
        for query in ['"quoted" AND OR', "80C * : ^ - NEAR (x)", "!!!", "", "   "]:
            store.search(query)  # must not raise
        assert sanitize_fts_query('"80C" OR (x)') == '"80C" OR "x"'
        assert sanitize_fts_query("!!!") == ""

    def test_upsert_idempotent_and_updates(self) -> None:
        store = self.make_store()
        store.index_chunks([make_chunk("a", content="first version of text")])
        store.index_chunks([make_chunk("a", content="second version of text")])
        assert store.count() == 1
        loaded = store.get("a")
        assert loaded is not None
        assert loaded.markdown_content == "second version of text"
        assert store.search("first") == []
        assert store.search("second version")[0].uid == "a"

    def test_get_and_get_many_roundtrip_metadata(self) -> None:
        store = self.make_store()
        metadata = ChunkMetadata(
            context_header="Section 80C — deductions for individuals",
            parent_uid="ITA_2025:SEC:80C",
            hierarchy_path=["ITA_2025", "ITA_2025:SEC:80C", "ITA_2025:SUB:80C-1"],
            has_full_text=True,
            mapping_type="direct",
            mapping_remarks="maps to 1961 s.80C",
            source_uids=["ITA_2025:SEC:80C"],
            applicability=Applicability(
                taxpayer_categories=["Individual"], regime="old", assessment_year="2026-27"
            ),
            method="llm",
            confidence=0.85,
            model="local-llm",
            prompt_version="section_enricher_v1",
        )
        chunk = make_chunk("a", metadata=metadata)
        chunk.page_range = (3, 4)
        store.index_chunks([chunk])
        loaded = store.get("a")
        assert loaded is not None
        assert loaded.model_dump() == chunk.model_dump()
        many = store.get_many(["missing", "a"])
        assert [item.uid for item in many] == ["a"]
        assert many[0].metadata.applies_individual is True
        assert many[0].metadata.applies_old_regime is True

    def test_delete_and_delete_by_doc(self) -> None:
        store = self.make_store()
        store.index_chunks(
            [
                make_chunk("a", doc_id="d1"),
                make_chunk("b", doc_id="d1"),
                make_chunk("c", doc_id="d2"),
            ]
        )
        store.delete(["a", "missing"])
        assert store.get("a") is None
        assert store.count() == 2
        store.delete_by_doc("d1")
        assert store.count() == 1
        assert store.get("b") is None
        assert store.get("c") is not None

    def test_clear_and_count(self) -> None:
        store = self.make_store()
        assert store.count() == 0
        store.index_chunks([make_chunk("a"), make_chunk("b")])
        assert store.count() == 2
        store.clear()
        assert store.count() == 0
        assert store.search("Statutory") == []
