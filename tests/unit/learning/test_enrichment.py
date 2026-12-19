"""End-to-end enrichment tests: LLM enrichment, validation gates, LTM commit, budget/cache."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import chromadb
import httpx
import pytest

from tests.unit.learning.helpers import (
    load_fixture_doc,
    make_document,
    make_embeddings,
    make_llm,
    raw_vector,
    table_block,
    text_block,
)
from virtual_ca.config import Settings
from virtual_ca.learning.agent import LearningAgent
from virtual_ca.learning.enrichment import EnrichmentBudget, LearningEnricher
from virtual_ca.learning.proposals import TableFactProposal
from virtual_ca.learning.validator import ProposalValidator
from virtual_ca.models import TableManifest
from virtual_ca.prompts import learning_prompts_version
from virtual_ca.storage.factory import Storage, create_local_storage

DIM = 8

MAPPING_GRID = [
    [
        "Chapters & Sections of the Income-tax Act, 2025",
        "Chapters & Sections of the Income-tax Act, 2025",
        "Page",
        "Parallel",
    ],
    [
        "Section No.",
        "Chapter No., Chapter heading and Section heading",
        "No.",
        "Section(s) of Income-tax Act, 1961",
    ],
    ["[10-16]", "CHAPTER XI-TEST CHAPTER", "84", ""],
    ["10", "Incomes not included in total income.", "84", "10"],
    ["15", "Deductions.", "86", "15"],
    ["16", "Short title.", "88", "16"],
]
RATE_GRID = [
    ["Slab (Rs.)", "Rate"],
    ["Up to 2,50,000", "Nil"],
    ["2,50,000 to 5,00,000", "5%"],
    ["Above 5,00,000", "10%"],
]
COMPLIANCE_GRID = [
    ["Form No.", "Particulars", "Rule"],
    ["3CD", "Audit report under section 44AB", "10"],
    ["3CE", "Audit report for trust", "17"],
]
SECTION_10_TEXT = (
    "Incomes not included in total income. 10. (1) This section applies to an Individual or HUF. "
    "(2) The following income shall not be included in total income. "
    "Provided that nothing in this sub-section shall apply to a Non-resident. "
    "Explanation.-For the purposes of this section, agricultural income shall be exempt."
)
SECTION_15_TEXT = (
    "Deductions. 15. (1) An assessee shall be allowed a deduction under the new regime. "
    "(2) The deduction shall be claimed in the prescribed form. "
    "Provided that no deduction shall be allowed unless the return is furnished. "
    'Explanation.-The term "assessee" means a person liable to pay tax.'
)
SECTION_16_TEXT = "Short title. 16. (1) This Act may be called the Income-tax Act, 2025."

RATE_FACTS: dict[str, Any] = {
    "facts": [
        {
            "title": "5% slab up to 5,00,000",
            "head": "Salaries",
            "applicable_to": "Individual",
            "rate": "5%",
            "threshold": "2,50,000 to 5,00,000",
            "due_date": None,
            "conditions": ["Resident individual"],
            "statement": "For an Individual, income from 2,50,000 to 5,00,000 is taxed at 5%.",
            "evidence_quote": "2,50,000 to 5,00,000 | 5%",
            "confidence": 0.9,
            "applicability": {
                "statute_year": 2025,
                "assessment_year": "AY 2026-27",
                "tax_year": None,
                "taxpayer_categories": ["Individual"],
                "regime": "new",
                "conditions": [],
            },
            "links": [],
        }
    ]
}
COMPLIANCE_FACTS: dict[str, Any] = {
    "facts": [
        {
            "title": "Form 3CD audit report",
            "head": "Audit",
            "applicable_to": "Businesses",
            "rate": None,
            "threshold": None,
            "due_date": None,
            "conditions": ["Audit report under section 44AB"],
            "statement": (
                "Form 3CD is the audit report under section 44AB and is prescribed by Rule 10."
            ),
            "evidence_quote": "3CD | Audit report under section 44AB | 10",
            "confidence": 0.88,
            "applicability": {
                "statute_year": None,
                "assessment_year": None,
                "tax_year": None,
                "taxpayer_categories": [],
                "regime": "unspecified",
                "conditions": [],
            },
            "links": [
                {
                    "kind": "form",
                    "identifier": "3CD",
                    "title": "Audit report under section 44AB",
                    "rule_identifier": "10",
                    "evidence_quote": "3CD | Audit report under section 44AB | 10",
                },
                {
                    "kind": "rule",
                    "identifier": "10",
                    "title": "Tax audit",
                    "rule_identifier": None,
                    "evidence_quote": "3CD | Audit report under section 44AB | 10",
                },
            ],
        }
    ]
}
SECTION_10_RESPONSE: dict[str, Any] = {
    "context_header": (
        "Section 10 of the Income-tax Act, 2025 lists incomes excluded from total income. "
        "It applies to Individuals and HUFs and includes an exception for Non-residents."
    ),
    "applicability": {
        "statute_year": 2025,
        "assessment_year": None,
        "tax_year": None,
        "taxpayer_categories": ["Individual", "HUF"],
        "regime": "new",
        "conditions": ["Agricultural income exempt"],
    },
    "concepts": [
        {"name": "Exempt income", "aliases": ["excluded income"]},
        {"name": "Agricultural income", "aliases": []},
    ],
    "implicit_links": [
        {
            "target_uid": "ITA_2025:SEC:15",
            "reference_text": "Related deduction section",
            "evidence_quote": "following income shall not be included in total income",
            "confidence": 0.8,
        },
        {
            "target_uid": "not a uid",
            "reference_text": "bad",
            "evidence_quote": "following income shall not be included in total income",
            "confidence": 0.8,
        },
    ],
    "summary": (
        "Section 10 excludes specified incomes, including agricultural income, from total "
        "income for Individuals and HUFs under the new regime."
    ),
    "mapping_explanation": (
        "Section 10 corresponds directly to section 10 of the Income-tax Act, 1961."
    ),
    "evidence_quotes": [
        "This section applies to an Individual or HUF",
        "following income shall not be included in total income",
    ],
    "confidence": 0.9,
}
SECTION_15_RESPONSE: dict[str, Any] = {
    "context_header": (
        "Section 15 of the Income-tax Act, 2025 allows deductions claimed in the prescribed "
        "form. It applies to Companies and requires furnishing a return."
    ),
    "applicability": {
        "statute_year": None,
        "assessment_year": None,
        "tax_year": None,
        "taxpayer_categories": ["Company"],
        "regime": "unspecified",
        "conditions": [],
    },
    "concepts": [{"name": "Deductions", "aliases": []}],
    "implicit_links": [
        {
            "target_uid": "ITR_2026:RULE:10",
            "reference_text": "Prescribed form rule",
            "evidence_quote": "claimed in the prescribed form",
            "confidence": 0.7,
        }
    ],
    "summary": (
        "Section 15 allows a deduction under the new regime subject to the prescribed form "
        "and return filing conditions."
    ),
    "mapping_explanation": (
        "Section 15 corresponds directly to section 15 of the Income-tax Act, 1961."
    ),
    "evidence_quotes": [
        "An assessee shall be allowed a deduction under the new regime",
        "claimed in the prescribed form",
    ],
    "confidence": 0.85,
}
SECTION_16_RESPONSE: dict[str, Any] = {
    "context_header": (
        "Section 16 of the Income-tax Act, 2025 states the short title of the Act. "
        "It names the legislation as the Income-tax Act, 2025."
    ),
    "applicability": {
        "statute_year": None,
        "assessment_year": None,
        "tax_year": None,
        "taxpayer_categories": [],
        "regime": "unspecified",
        "conditions": [],
    },
    "concepts": [],
    "implicit_links": [],
    "summary": "Section 16 states that the Act may be called the Income-tax Act, 2025.",
    "mapping_explanation": (
        "Section 16 corresponds directly to section 16 of the Income-tax Act, 1961."
    ),
    "evidence_quotes": ["This Act may be called the Income-tax Act, 2025"],
    "confidence": 0.8,
}
SECTION_RESPONSES = {
    "10": SECTION_10_RESPONSE,
    "15": SECTION_15_RESPONSE,
    "16": SECTION_16_RESPONSE,
}


def build_enrichment_doc() -> Any:
    blocks = [
        text_block("#/texts/0", "CHAPTER XI TEST CHAPTER", page=12),
        text_block("#/texts/1", "Comparative mapping table", page=12, label="caption"),
        table_block("#/tables/0", MAPPING_GRID, page=12),
        text_block("#/texts/2", SECTION_10_TEXT, page=84),
        table_block("#/tables/1", RATE_GRID, page=85),
        text_block("#/texts/3", SECTION_15_TEXT, page=86),
        table_block("#/tables/2", COMPLIANCE_GRID, page=87),
        text_block("#/texts/4", SECTION_16_TEXT, page=88),
    ]
    return make_document(blocks, doc_id="doc-enrich")


def default_handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
    del payload
    if prompt == "table_classifier_v1":
        tables = []
        for entry in data["tables"]:
            table_id = entry["table_id"]
            if table_id == "#/tables/1":
                classification = "rate_or_slab_table"
                confidence = 0.92
            elif table_id == "#/tables/2":
                classification = "compliance_or_form_table"
                confidence = 0.9
            else:
                classification = "other"
                confidence = 0.85
            tables.append(
                {
                    "table_id": table_id,
                    "classification": classification,
                    "confidence": confidence,
                    "column_roles": {
                        "new_col": None,
                        "old_col": None,
                        "title_col": None,
                        "page_col": None,
                        "remarks_col": None,
                    },
                    "direction": None,
                    "statute_hint": None,
                    "applicability_hint": None,
                    "notes": None,
                }
            )
        return {"tables": tables}
    if prompt == "table_facts_v1":
        if data["table_id"] == "#/tables/1":
            return RATE_FACTS
        if data["table_id"] == "#/tables/2":
            return COMPLIANCE_FACTS
        return {"facts": []}
    if prompt == "section_enricher_v1":
        response = SECTION_RESPONSES.get(str(data["section_number"]))
        if response is None:
            raise AssertionError(f"unexpected section {data['section_number']}")
        return response
    raise AssertionError(f"unexpected prompt {prompt}")


def make_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {"_env_file": None, "embedding_dim": DIM}
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def make_storage(tmp_path: Path, name: str = "enrich") -> Storage:
    return create_local_storage(
        tmp_path / f"kb_{name}",
        chroma_client=chromadb.EphemeralClient(),
        collection_name=f"{name}_{abs(hash(str(tmp_path))) % 10**9}",
        embedding_dim=DIM,
    )


async def test_auto_enrichment_end_to_end(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    settings = make_settings()
    chat_calls: list[dict[str, Any]] = []
    embed_calls: list[list[str]] = []
    llm = make_llm(settings, default_handler, cache=storage.llm_cache, calls=chat_calls)
    embeddings = make_embeddings(settings, calls=embed_calls)
    agent = LearningAgent(storage, settings=settings, llm=llm, embeddings=embeddings)
    doc = build_enrichment_doc()

    report = await agent.learn_document(doc, run_id="run-auto", mode="auto")

    assert report.status == "completed"
    assert report.model == settings.llm_model
    assert report.prompt_version == learning_prompts_version()
    assert report.counts["sections"] == 3
    assert report.counts["tables_classified"] == 2
    assert report.counts["table_facts"] == 2
    assert report.counts["table_links"] == 2
    assert report.counts["sections_enriched"] == 2
    assert report.counts["sections_skipped"] == 1
    assert report.counts["memory_notes"] == 6
    assert report.counts["concepts"] == 3
    assert report.counts["implicit_links"] == 2
    assert report.counts["applies_to_edges"] == 19
    assert report.llm_calls == 5  # 1 classifier batch + 2 table facts + 2 sections
    assert report.llm_cache_hits == 0
    assert len(chat_calls) == 5
    assert report.token_usage.prompt_tokens == 60
    assert report.token_usage.completion_tokens == 30
    assert report.token_usage.llm_calls == 5
    assert report.estimated_cost_usd > 0.0
    assert report.review_queued == 1
    assert len(report.rejected) == 1
    assert "not a uid" in report.rejected[0]
    assert report.counts["chunks"] == storage.fts.count() == storage.vector.count()
    assert report.counts["embeddings"] == report.counts["chunks"]
    assert embed_calls  # embeddings were requested
    assert "reasoning_content" not in " ".join(w for w in report.warnings)

    # --- Graph: memory notes, concepts, applicability facets, implicit links, links.
    summary_node = storage.graph.get_node("ITA_2025:MEM:SEC-10-summary")
    assert summary_node is not None
    assert summary_node.label == "MemoryNote"
    assert summary_node.properties["kind"] == "summary"
    mapping_node = storage.graph.get_node("ITA_2025:MEM:SEC-10-mapping")
    assert mapping_node is not None
    assert mapping_node.properties["kind"] == "mapping_explanation"
    assert storage.graph.get_node("ITA_2025:MEM:SEC-15-summary") is not None
    assert storage.graph.get_node("ITA_2025:MEM:SEC-16-summary") is None  # skipped in auto
    fact_node = storage.graph.get_node("ITA_2025:MEM:TBL-0001-fact-01")
    assert fact_node is not None
    assert fact_node.properties["kind"] == "table_fact"

    concept = storage.graph.get_node("CONCEPT:exempt-income")
    assert concept is not None
    assert concept.label == "Concept"
    assert concept.properties["facet"] is False
    assert concept.properties["aliases"] == ["excluded income"]
    facet = storage.graph.get_node("CONCEPT:taxpayer-individual")
    assert facet is not None
    assert facet.properties["facet"] is True

    sec10_out = storage.graph.edges_of("ITA_2025:SEC:10", direction="out")
    tagged = [e for e in sec10_out if e.edge_type == "TAGGED_WITH"]
    assert {e.target_uid for e in tagged} == {
        "CONCEPT:exempt-income",
        "CONCEPT:agricultural-income",
    }
    applies = {e.target_uid for e in sec10_out if e.edge_type == "APPLIES_TO"}
    assert applies == {
        "CONCEPT:taxpayer-individual",
        "CONCEPT:taxpayer-huf",
        "CONCEPT:regime-new",
        "CONCEPT:statute-year-2025",
    }
    implicit = [
        e
        for e in sec10_out
        if e.edge_type == "CROSS_REFERENCES" and e.target_uid == "ITA_2025:SEC:15"
    ]
    assert len(implicit) == 1
    assert implicit[0].properties["implicit"] is True
    assert implicit[0].properties["method"] == "llm"
    summary_out = storage.graph.edges_of("ITA_2025:MEM:SEC-10-summary", direction="out")
    assert any(
        e.edge_type == "SUMMARIZES"
        and e.target_uid == "ITA_2025:SEC:10"
        and e.properties["kind"] == "summary"
        for e in summary_out
    )
    assert any(
        e.edge_type == "APPLIES_TO" and e.target_uid == "CONCEPT:taxpayer-individual"
        for e in summary_out
    )
    mapping_out = storage.graph.edges_of("ITA_2025:MEM:SEC-10-mapping", direction="out")
    assert any(e.target_uid == "ITA_2025:SEC:10" for e in mapping_out)

    # Implicit rule stub + cross-reference from section 15.
    rule10 = storage.graph.get_node("ITR_2026:RULE:10")
    assert rule10 is not None
    assert rule10.label == "Rule"
    assert rule10.properties["stub"] is True
    assert rule10.properties["has_full_text"] is False
    sec15_out = storage.graph.edges_of("ITA_2025:SEC:15", direction="out")
    assert any(
        e.edge_type == "CROSS_REFERENCES" and e.target_uid == "ITR_2026:RULE:10" for e in sec15_out
    )

    # Compliance/form link stubs + PRESCRIBES edge.
    form = storage.graph.get_node("ITR_2026:FORM:3CD")
    assert form is not None
    assert form.label == "Form"
    assert form.properties["stub"] is True
    prescribes = storage.graph.edges_of(
        "ITR_2026:RULE:10", direction="out", edge_types=["PRESCRIBES"]
    )
    assert len(prescribes) == 1
    assert prescribes[0].target_uid == "ITR_2026:FORM:3CD"
    assert prescribes[0].properties["reference_text"] == "Audit report under section 44AB"
    fact2 = "ITA_2025:MEM:TBL-0002-fact-01"
    fact2_targets = {
        e.target_uid
        for e in storage.graph.edges_of(fact2, direction="out")
        if e.edge_type == "SUMMARIZES"
    }
    assert {"ITA_2025:SEC:15", "ITR_2026:FORM:3CD", "ITR_2026:RULE:10"} <= fact2_targets

    # --- Canonical chunks + metadata (contextual header, applicability flags, notes).
    sec10_chunk = storage.fts.get("ITA_2025:SEC:10")
    assert sec10_chunk is not None
    assert sec10_chunk.metadata.context_header == SECTION_10_RESPONSE["context_header"]
    assert sec10_chunk.metadata.method == "llm"
    assert sec10_chunk.metadata.model == settings.llm_model
    assert sec10_chunk.metadata.prompt_version == "section_enricher_v1"
    assert sec10_chunk.metadata.confidence == 0.9
    assert sec10_chunk.metadata.applicability.taxpayer_categories == ["Individual", "HUF"]
    assert sec10_chunk.metadata.applicability.regime == "new"
    assert sec10_chunk.metadata.applies_individual is True
    assert sec10_chunk.metadata.applies_huf is True
    assert sec10_chunk.metadata.applies_new_regime is True
    assert sec10_chunk.metadata.applies_unspecified is False

    proviso_chunk = storage.fts.get("ITA_2025:PROV:10-1")
    assert proviso_chunk is not None
    assert proviso_chunk.metadata.applies_individual is True
    assert proviso_chunk.metadata.applies_new_regime is True

    sec15_chunk = storage.fts.get("ITA_2025:SEC:15")
    assert sec15_chunk is not None
    assert sec15_chunk.metadata.applies_company is True
    assert sec15_chunk.metadata.applies_unspecified is False

    fact_chunk = storage.fts.get("ITA_2025:MEM:TBL-0001-fact-01")
    assert fact_chunk is not None
    assert fact_chunk.entity_type == "table_fact"
    assert fact_chunk.section_number == "10"
    assert fact_chunk.page_range == (85, 85)
    assert fact_chunk.metadata.memory_kind == "table_fact"
    assert fact_chunk.metadata.context_header == "5% slab up to 5,00,000"
    assert "- Rate: 5%" in fact_chunk.markdown_content
    assert "- Threshold: 2,50,000 to 5,00,000" in fact_chunk.markdown_content
    assert "- Head: Salaries" in fact_chunk.markdown_content
    assert fact_chunk.metadata.applies_individual is True
    assert fact_chunk.metadata.applies_new_regime is True
    assert fact_chunk.metadata.prompt_version == "table_facts_v1"

    summary_chunk = storage.fts.get("ITA_2025:MEM:SEC-10-summary")
    assert summary_chunk is not None
    assert summary_chunk.entity_type == "memory_note"
    assert summary_chunk.metadata.memory_kind == "summary"
    assert summary_chunk.markdown_content == SECTION_10_RESPONSE["summary"]
    assert summary_chunk.metadata.context_header.startswith("Summary of Section 10")
    mapping_chunk = storage.fts.get("ITA_2025:MEM:SEC-10-mapping")
    assert mapping_chunk is not None
    assert mapping_chunk.metadata.memory_kind == "mapping_explanation"

    # Retrieval: notes and facts are retrievable via FTS and vectors.
    fts_hits = storage.fts.search("agricultural income exempt", top_k=20)
    assert any(hit.uid == "ITA_2025:MEM:SEC-10-summary" for hit in fts_hits)
    vector_hits = storage.vector.search(
        raw_vector("excluded income", DIM), top_k=storage.vector.count()
    )
    hit_uids = {hit.uid for hit in vector_hits}
    assert "ITA_2025:MEM:SEC-10-summary" in hit_uids
    assert "ITA_2025:MEM:TBL-0001-fact-01" in hit_uids
    assert all(-1.0001 <= hit.score <= 1.0001 for hit in vector_hits)

    # Ledger: run signature, audit items, review queue.
    run = storage.ledger.get_run("run-auto")
    assert run is not None
    assert run.status == "completed"
    assert run.mode == "auto"
    assert run.model == settings.llm_model
    assert run.prompt_version == learning_prompts_version()
    assert run.token_usage.llm_calls == 5
    items = storage.ledger.list_items(run_id="run-auto")
    stages = {item.stage for item in items}
    assert {"table_classifier", "table_facts", "section_enricher", "deterministic"} <= stages
    assert any(
        item.status == "rejected"
        and item.stage == "section_enricher"
        and item.item_id == "SEC-10-link-2"
        for item in items
    )
    reviews = storage.ledger.list_review_items(status="pending")
    assert len(reviews) == 1
    assert "free-form or malformed target_uid" in (reviews[0].reason or "")
    record = storage.registry.get(doc.doc_id)
    assert record is not None
    assert record.learn_run_id == "run-auto"
    storage.close()


async def test_full_mode_enriches_boilerplate_and_bypasses_cache(tmp_path: Path) -> None:
    storage = make_storage(tmp_path, "full")
    settings = make_settings()
    chat_calls: list[dict[str, Any]] = []
    llm = make_llm(settings, default_handler, cache=storage.llm_cache, calls=chat_calls)
    agent = LearningAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_embeddings(settings),
    )
    doc = build_enrichment_doc()

    auto = await agent.learn_document(doc, run_id="run-auto", mode="auto")
    assert auto.status == "completed"
    assert auto.counts["sections_enriched"] == 2
    assert len(chat_calls) == 5
    first_section_numbers = [call["messages"][1]["content"] for call in chat_calls]
    assert not any('"section_number": "16"' in content for content in first_section_numbers)

    full = await agent.learn_document(doc, run_id="run-full", mode="full")
    assert full.status == "completed"  # re-learned because the mode signature changed
    assert any("re-learning" in warning for warning in full.warnings)
    assert full.counts["sections_enriched"] == 3
    assert full.counts["sections_skipped"] == 0
    assert full.counts["memory_notes"] == 8
    # full bypasses the LLM cache: classifier + 2 facts + 3 sections are fresh calls.
    assert full.llm_calls == 6
    assert full.llm_cache_hits == 0
    assert len(chat_calls) == 11
    assert storage.graph.get_node("ITA_2025:MEM:SEC-16-summary") is not None
    assert storage.fts.get("ITA_2025:MEM:SEC-16-mapping") is not None
    sec16_chunk = storage.fts.get("ITA_2025:SEC:16")
    assert sec16_chunk is not None
    assert sec16_chunk.metadata.method == "llm"
    assert sec16_chunk.metadata.context_header == SECTION_16_RESPONSE["context_header"]
    run = storage.ledger.get_run("run-full")
    assert run is not None
    assert run.mode == "full"
    assert storage.fts.count() == storage.vector.count() == full.counts["chunks"]
    storage.close()


async def test_unchanged_skip_and_forced_relearn_uses_cache(tmp_path: Path) -> None:
    storage = make_storage(tmp_path, "cache")
    settings = make_settings()
    chat_calls: list[dict[str, Any]] = []
    embed_calls: list[list[str]] = []
    llm = make_llm(settings, default_handler, cache=storage.llm_cache, calls=chat_calls)
    agent = LearningAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_embeddings(settings, calls=embed_calls),
    )
    doc = build_enrichment_doc()

    first = await agent.learn_document(doc, run_id="run-1", mode="auto")
    assert first.status == "completed"
    assert len(chat_calls) == 5
    embeddings_before = len(embed_calls)
    stats_before = storage.graph.stats()
    vectors_before = storage.vector.count()
    fts_before = storage.fts.count()

    unchanged = await agent.learn_document(doc, run_id="run-2", mode="auto")
    assert unchanged.status == "unchanged"
    assert len(chat_calls) == 5  # 0 new LLM calls
    assert len(embed_calls) == embeddings_before
    assert storage.ledger.get_run("run-2") is None

    forced = await agent.learn_document(doc, run_id="run-3", mode="auto", force=True)
    assert forced.status == "completed"
    assert len(chat_calls) == 5  # every LLM response came from llm_cache
    assert forced.llm_calls == 0
    assert forced.llm_cache_hits == 5
    assert forced.budget_used == 0
    assert forced.token_usage.prompt_tokens == 0
    assert forced.estimated_cost_usd == 0.0
    assert storage.graph.stats() == stats_before
    assert storage.vector.count() == vectors_before
    assert storage.fts.count() == fts_before
    assert len(embed_calls) > embeddings_before  # embeddings re-issued
    storage.close()


async def test_dry_run_auto_validates_but_commits_nothing(tmp_path: Path) -> None:
    storage = make_storage(tmp_path, "dry")
    settings = make_settings()
    chat_calls: list[dict[str, Any]] = []
    embed_calls: list[list[str]] = []
    llm = make_llm(settings, default_handler, cache=storage.llm_cache, calls=chat_calls)
    agent = LearningAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_embeddings(settings, calls=embed_calls),
    )
    doc = build_enrichment_doc()

    report = await agent.learn_document(doc, run_id="run-dry", mode="auto", dry_run=True)
    assert report.status == "dry_run"
    assert report.counts["memory_notes"] == 6
    assert report.counts["sections_enriched"] == 2
    assert report.counts["embeddings"] == 0
    assert report.llm_calls == 5
    assert report.review_queued == 1
    assert report.rejected
    assert embed_calls == []
    assert storage.graph.stats() == {"nodes": 0, "edges": 0}
    assert storage.fts.count() == 0
    assert storage.vector.count() == 0
    assert storage.registry.count() == 0
    assert storage.ledger.get_run("run-dry") is None
    assert storage.ledger.list_items() == []
    assert storage.ledger.list_review_items() == []
    storage.close()


async def test_table_classifier_batches_at_most_ten_tables(tmp_path: Path) -> None:
    storage = make_storage(tmp_path, "batch")
    settings = make_settings()
    batch_sizes: list[int] = []

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        del payload
        assert prompt == "table_classifier_v1"
        batch_sizes.append(len(data["tables"]))
        return {
            "tables": [
                {
                    "table_id": entry["table_id"],
                    "classification": "other",
                    "confidence": 0.9,
                    "column_roles": {
                        "new_col": None,
                        "old_col": None,
                        "title_col": None,
                        "page_col": None,
                        "remarks_col": None,
                    },
                    "direction": None,
                    "statute_hint": None,
                    "applicability_hint": None,
                    "notes": None,
                }
                for entry in data["tables"]
            ]
        }

    llm = make_llm(settings, handler, cache=storage.llm_cache)
    agent = LearningAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_embeddings(settings),
    )
    blocks = [
        table_block(f"#/tables/{index}", [["Column A", "Column B"], [str(index), "value"]])
        for index in range(12)
    ]
    doc = make_document(blocks, doc_id="doc-tables")

    report = await agent.learn_document(doc, run_id="run-batch", mode="auto")
    assert report.status == "completed"
    assert batch_sizes == [10, 2]
    assert report.llm_calls == 2
    assert report.counts["tables_classified"] == 12
    assert report.counts["sections"] == 0
    assert report.counts["chunks"] == 0
    assert report.review_queued == 0
    storage.close()


async def test_validation_gates_reject_bad_evidence_and_bad_schema(tmp_path: Path) -> None:
    storage = make_storage(tmp_path, "gates")
    settings = make_settings()
    doc = make_document(
        [
            text_block(
                "#/texts/0",
                (
                    "Special cases. 20. (1) Notwithstanding anything contained in this Act, "
                    "certain special cases shall be governed by this section as provided herein. "
                    "(2) The provisions of this section apply to specified persons who furnish "
                    "the prescribed particulars in the manner laid down in this section."
                ),
                page=50,
            )
        ],
        doc_id="doc-gates",
    )
    responses = {
        "bad_evidence": {
            "context_header": "Section 20 deals with special cases.",
            "applicability": {
                "statute_year": None,
                "assessment_year": None,
                "tax_year": None,
                "taxpayer_categories": [],
                "regime": "unspecified",
                "conditions": [],
            },
            "concepts": [],
            "implicit_links": [],
            "summary": "Section 20 governs special cases.",
            "mapping_explanation": None,
            "evidence_quotes": ["this quote is not present anywhere in the section"],
            "confidence": 0.9,
        }
    }
    mode = {"kind": "bad_evidence"}

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        del payload, data
        assert prompt == "section_enricher_v1"
        if mode["kind"] == "bad_evidence":
            return responses["bad_evidence"]
        if mode["kind"] == "bad_json":
            return "this is not json"
        if mode["kind"] == "bad_schema":
            return {"context_header": "x", "summary": "y", "unexpected": True}
        if mode["kind"] == "low_confidence":
            return {
                **responses["bad_evidence"],
                "evidence_quotes": ["certain special cases"],
                "confidence": 0.3,
            }
        raise AssertionError(mode["kind"])

    llm = make_llm(settings, handler, cache=None)
    agent = LearningAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_embeddings(settings),
    )

    bad_evidence = await agent.learn_document(doc, run_id="run-bad-evidence", mode="auto")
    assert bad_evidence.status == "completed"
    assert bad_evidence.counts["sections_enriched"] == 0
    assert bad_evidence.counts["memory_notes"] == 0
    assert bad_evidence.review_queued == 1
    assert any("evidence_quotes[0] not found in section text" in r for r in bad_evidence.rejected)
    assert storage.fts.get("ITA_2025:MEM:SEC-20-summary") is None
    sec20 = storage.fts.get("ITA_2025:SEC:20")
    assert sec20 is not None
    assert sec20.metadata.method == "deterministic"
    assert storage.ledger.list_review_items(status="pending")[0].stage == "section_enricher"

    # Fresh storage calls for the other gate failures.
    storage.close()
    storage = make_storage(tmp_path, "gates2")
    llm = make_llm(settings, handler, cache=None)
    agent = LearningAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_embeddings(settings),
    )
    mode["kind"] = "bad_json"
    bad_json = await agent.learn_document(doc, run_id="run-bad-json", mode="auto")
    assert bad_json.status == "completed"
    assert any("not valid JSON" in r for r in bad_json.rejected)
    assert bad_json.review_queued == 1

    storage.close()
    storage = make_storage(tmp_path, "gates3")
    llm = make_llm(settings, handler, cache=None)
    agent = LearningAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_embeddings(settings),
    )
    mode["kind"] = "bad_schema"
    bad_schema = await agent.learn_document(doc, run_id="run-bad-schema", mode="auto")
    assert bad_schema.status == "completed"
    assert any("schema validation failed" in r for r in bad_schema.rejected)

    storage.close()
    storage = make_storage(tmp_path, "gates4")
    llm = make_llm(settings, handler, cache=None)
    agent = LearningAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_embeddings(settings),
    )
    mode["kind"] = "low_confidence"
    low = await agent.learn_document(doc, run_id="run-low", mode="auto")
    assert low.status == "completed"
    assert low.rejected == []
    assert low.review_queued == 1
    assert low.counts["sections_enriched"] == 0
    assert low.counts["memory_notes"] == 0
    reviews = storage.ledger.list_review_items(status="pending")
    assert len(reviews) == 1
    assert "low confidence" in (reviews[0].reason or "")
    run = storage.ledger.get_run("run-low")
    assert run is not None
    assert any(item.status == "review" for item in storage.ledger.list_items(run_id="run-low"))
    storage.close()


async def test_low_confidence_table_classification_keeps_heuristic(tmp_path: Path) -> None:
    storage = make_storage(tmp_path, "lowclass")
    settings = make_settings()
    doc = make_document(
        [
            text_block("#/texts/0", "CHAPTER I TEST", page=1),
            text_block("#/texts/1", "A table follows without clues.", page=2),
            table_block("#/tables/0", [["Alpha", "Beta"], ["1", "2"]], page=2),
        ],
        doc_id="doc-lowclass",
    )

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        del payload
        if prompt == "table_classifier_v1":
            return {
                "tables": [
                    {
                        "table_id": entry["table_id"],
                        "classification": "rate_or_slab_table",
                        "confidence": 0.2,
                        "column_roles": {},
                        "direction": None,
                        "statute_hint": None,
                        "applicability_hint": None,
                        "notes": None,
                    }
                    for entry in data["tables"]
                ]
            }
        raise AssertionError(prompt)

    agent = LearningAgent(
        storage,
        settings=settings,
        llm=make_llm(settings, handler, cache=None),
        embeddings=make_embeddings(settings),
    )
    report = await agent.learn_document(doc, run_id="run-lowclass", mode="auto")
    assert report.status == "completed"
    assert report.counts["tables_classified"] == 0
    assert report.counts["table_facts"] == 0
    assert report.review_queued == 1
    reviews = storage.ledger.list_review_items(status="pending")
    assert "low confidence" in (reviews[0].reason or "")
    storage.close()


async def test_budget_exhausted_stops_and_resume_uses_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import virtual_ca.learning.agent as agent_module

    storage = make_storage(tmp_path, "budget")
    settings = make_settings(llm_max_calls_per_doc=2)
    chat_calls: list[dict[str, Any]] = []
    llm = make_llm(settings, default_handler, cache=storage.llm_cache, calls=chat_calls)
    agent = LearningAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_embeddings(settings),
    )
    doc = build_enrichment_doc()

    with monkeypatch.context() as patch:
        patch.setattr(
            agent_module,
            "effective_budget_limit",
            lambda settings, *, sections, tables: 2,
        )
        first = await agent.learn_document(doc, run_id="run-budget-1", mode="auto")

    assert first.status == "budget_exhausted"
    assert first.budget_limit == 2
    assert first.budget_used == 2
    assert first.llm_calls == 2
    assert len(chat_calls) == 2
    assert any("budget exhausted" in warning for warning in first.warnings)
    # Classifier batch + first table fact were accepted & committed; sections skipped.
    assert first.counts["tables_classified"] == 2
    assert first.counts["table_facts"] == 1
    assert first.counts["memory_notes"] == 1
    assert first.counts["sections_enriched"] == 0
    assert storage.fts.count() == storage.vector.count() == first.counts["chunks"]
    run = storage.ledger.get_run("run-budget-1")
    assert run is not None
    assert run.status == "budget_exhausted"
    assert storage.registry.get(doc.doc_id) is not None

    resumed = await agent.learn_document(doc, run_id="run-budget-2", mode="auto")
    assert resumed.status == "completed"
    assert any("re-learning" in warning for warning in resumed.warnings)
    assert resumed.llm_cache_hits == 2  # classifier + rate fact served from cache
    assert resumed.llm_calls == 3  # compliance fact + sections 10 and 15
    assert len(chat_calls) == 5
    assert resumed.counts["memory_notes"] == 6
    assert resumed.counts["sections_enriched"] == 2
    assert storage.fts.count() == storage.vector.count() == resumed.counts["chunks"]
    assert storage.ledger.get_run("run-budget-2").status == "completed"  # type: ignore[union-attr]
    storage.close()


async def test_llm_failure_degrades_to_partial_run(tmp_path: Path) -> None:
    storage = make_storage(tmp_path, "llmfail")
    settings = make_settings(llm_max_retries=0)
    calls: list[dict[str, Any]] = []

    def failing(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        del payload, prompt, data
        return httpx.Response(500, json={"error": {"message": "gateway down"}})

    llm = make_llm(settings, failing, cache=storage.llm_cache, calls=calls)
    agent = LearningAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_embeddings(settings),
    )
    doc = build_enrichment_doc()
    report = await agent.learn_document(doc, run_id="run-fail", mode="auto")
    assert report.status == "partial"
    assert report.llm_calls == 0
    assert len(calls) == 1
    assert any("LLM enrichment stopped" in warning for warning in report.warnings)
    # Deterministic memory still committed.
    assert storage.graph.stats()["nodes"] > 0
    assert storage.fts.count() == storage.vector.count() == report.counts["chunks"]
    assert report.counts["memory_notes"] == 0
    run = storage.ledger.get_run("run-fail")
    assert run is not None
    assert run.status == "partial"
    storage.close()


async def test_embedding_failure_still_commits_graph_and_fts(tmp_path: Path) -> None:
    storage = make_storage(tmp_path, "embedfail")
    settings = make_settings(embedding_max_retries=0)
    agent = LearningAgent(
        storage,
        settings=settings,
        embeddings=make_embeddings(settings, fail=True),
    )
    doc = load_fixture_doc("docling_hierarchy.json")
    report = await agent.learn_document(doc, run_id="run-embedfail", mode="off")
    assert report.status == "completed"
    assert report.counts["embeddings"] == 0
    assert any("embedding failed" in warning for warning in report.warnings)
    assert storage.graph.stats()["nodes"] == report.counts["nodes"]
    assert storage.fts.count() == report.counts["chunks"]
    assert storage.vector.count() == 0
    storage.close()


async def test_large_rate_table_is_chunked_for_table_facts(tmp_path: Path) -> None:
    storage = make_storage(tmp_path, "bigtable")
    settings = make_settings()
    grid = [["ColA", "ColB"]] + [
        [f"row {index} up to {index + 1}00", f"{index}%"] for index in range(44)
    ]
    doc = make_document(
        [table_block("#/tables/0", grid, page=9)],
        doc_id="doc-bigtable",
    )
    fact_calls: list[tuple[str, int]] = []

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        del payload
        if prompt == "table_classifier_v1":
            return {
                "tables": [
                    {
                        "table_id": entry["table_id"],
                        "classification": "rate_or_slab_table",
                        "confidence": 0.9,
                        "column_roles": {},
                        "direction": None,
                        "statute_hint": None,
                        "applicability_hint": None,
                        "notes": None,
                    }
                    for entry in data["tables"]
                ]
            }
        if prompt == "table_facts_v1":
            fact_calls.append((str(data["part"]), len(data["rows"])))
            return {"facts": []}
        raise AssertionError(prompt)

    agent = LearningAgent(
        storage,
        settings=settings,
        llm=make_llm(settings, handler, cache=None),
        embeddings=make_embeddings(settings),
    )
    report = await agent.learn_document(doc, run_id="run-bigtable", mode="auto")
    assert report.status == "completed"
    assert fact_calls == [("1/2", 40), ("2/2", 5)]
    assert report.llm_calls == 3
    assert report.counts["table_facts"] == 0
    storage.close()


async def test_table_fact_and_link_gate_failures_are_queued(tmp_path: Path) -> None:
    storage = make_storage(tmp_path, "factgates")
    settings = make_settings()

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "table_facts_v1" and data["table_id"] == "#/tables/2":
            return {
                "facts": [
                    {
                        "title": "Fabricated rate",
                        "statement": "The rate is 99%.",
                        "rate": "99%",
                        "evidence_quote": "3CD | Audit report under section 44AB | 10",
                        "confidence": 0.9,
                        "applicability": {},
                        "links": [],
                    },
                    {
                        "title": "Low confidence fact",
                        "statement": "Form 3CD is the audit report under section 44AB.",
                        "evidence_quote": "3CD | Audit report under section 44AB | 10",
                        "confidence": 0.3,
                        "applicability": {},
                        "links": [],
                    },
                    {
                        "title": "Accepted with bad link",
                        "statement": "Form 3CD is the audit report under section 44AB.",
                        "evidence_quote": "3CD | Audit report under section 44AB | 10",
                        "confidence": 0.9,
                        "applicability": {},
                        "links": [
                            {
                                "kind": "form",
                                "identifier": "3CD",
                                "evidence_quote": "quote that is not in the table",
                            }
                        ],
                    },
                ]
            }
        return default_handler(payload, prompt, data)

    agent = LearningAgent(
        storage,
        settings=settings,
        llm=make_llm(settings, handler, cache=None),
        embeddings=make_embeddings(settings),
    )
    doc = build_enrichment_doc()
    report = await agent.learn_document(doc, run_id="run-factgates", mode="auto")
    assert report.status == "completed"
    assert report.counts["table_facts"] == 2  # rate fact + accepted compliance fact
    assert report.counts["table_links"] == 0
    assert len(report.rejected) == 3  # bad fact, bad link, + section 10's bad link
    assert any("numeric value(s) not found" in r for r in report.rejected)
    assert any("link evidence quote not found" in r for r in report.rejected)
    assert report.review_queued == 4  # rejected fact, review fact, two rejected links
    assert storage.graph.get_node("ITR_2026:FORM:3CD") is None
    assert all(
        edge.edge_type != "PRESCRIBES"
        for edge in storage.graph.edges_of("ITA_2025:SEC:15", direction="both")
    )
    reviews = storage.ledger.list_review_items(status="pending")
    assert len(reviews) == 4
    storage.close()


def test_rule_table_fact_targets_rule_uid_not_section_uid() -> None:
    doc = make_document(
        [text_block("#/texts/0", "Form 3CD audit report. 15. (1) A person shall furnish it.")],
        doc_id="doc-rules-table",
        statute_code="ITR_2026",
        statute_name="Income-tax Rules, 2026",
        year=2026,
    )
    settings = make_settings()
    enricher = LearningEnricher(
        settings=settings,
        llm=None,  # type: ignore[arg-type]
        validator=ProposalValidator(min_confidence=0.0),
        doc=doc,
        run_id="run-rules-table",
        mode="auto",
        budget=EnrichmentBudget(limit=10),
        unit_kind="rule",
    )
    manifest = TableManifest(table_id="#/tables/0", page_no=10, heading="Form 3CD audit report")
    fact = TableFactProposal.model_validate(
        {
            "title": "Form 3CD audit report",
            "statement": "Form 3CD is the audit report.",
            "evidence_quote": "Form 3CD audit report",
            "confidence": 0.9,
        }
    )
    enricher._accept_table_fact(
        manifest=manifest,
        fact=fact,
        fact_number=1,
        item_id="#/tables/0-fact-1",
        table_text="Form 3CD | Audit report",
        section_id="15",
    )

    note = enricher.notes[0]
    assert note.source_uids == ["ITR_2026:RULE:15"]
    nodes = {node.uid: node for node in enricher.extra_nodes}
    note_node = nodes[note.uid]
    assert note_node.label == "MemoryNote"
    assert all("ITR_2026:SEC:15" not in uid for uid in nodes)
    summarizes = [edge for edge in enricher.extra_edges if edge.edge_type == "SUMMARIZES"]
    assert [(edge.source_uid, edge.target_uid) for edge in summarizes] == [
        (note.uid, "ITR_2026:RULE:15")
    ]
