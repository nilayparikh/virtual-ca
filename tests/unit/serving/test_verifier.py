"""Deterministic self-verification gate tests."""

from __future__ import annotations

from datetime import date

from virtual_ca.models import (
    Applicability,
    ChunkMetadata,
    ContextBlock,
    GraphEdge,
    GraphNode,
    ProfileSlot,
    TaxpayerProfile,
)
from virtual_ca.serving.context import stub_block_from_node
from virtual_ca.serving.verifier import (
    extract_citations_from_answer,
    failure_codes,
    verify_answer,
)
from virtual_ca.storage.local.networkx import NetworkXGraphStore


def _graph() -> NetworkXGraphStore:
    graph = NetworkXGraphStore()
    graph.upsert_nodes(
        [
            GraphNode(
                uid="ITA_2025:SEC:15",
                label="Section",
                properties={"section_number": "15", "has_full_text": True},
            ),
            GraphNode(
                uid="ITA_2025:SEC:9",
                label="Section",
                properties={"section_number": "9", "has_full_text": True},
            ),
            GraphNode(
                uid="ITA_2025:SEC:45",
                label="Section",
                properties={"section_number": "45", "has_full_text": True},
            ),
            GraphNode(
                uid="ITA_1961:SEC:35",
                label="Section",
                properties={"section_number": "35", "stub": True, "has_full_text": False},
            ),
            GraphNode(
                uid="ITA_1961:SEC:15",
                label="Section",
                properties={"section_number": "15", "stub": True, "has_full_text": False},
            ),
            GraphNode(
                uid="ITR_2026:RULE:163",
                label="Rule",
                properties={"title": "Rule 163", "stub": True, "has_full_text": False},
            ),
        ]
    )
    graph.upsert_edges(
        [
            GraphEdge(
                source_uid="ITA_2025:SEC:15",
                target_uid="ITA_2025:SEC:9",
                edge_type="CROSS_REFERENCES",
                key="xref:9",
                properties={"reference_text": "section 9"},
            ),
            GraphEdge(
                source_uid="ITA_2025:SEC:15",
                target_uid="ITR_2026:RULE:163",
                edge_type="IMPLEMENTED_BY",
                key="rule:163",
                properties={"reference_text": "Rule 163"},
            ),
            GraphEdge(
                source_uid="ITA_2025:SEC:45",
                target_uid="ITA_1961:SEC:35",
                edge_type="MAPS_FROM",
                key="mapping:35",
                properties={"mapping_type": "split"},
            ),
            GraphEdge(
                source_uid="ITA_2025:SEC:15",
                target_uid="ITA_1961:SEC:15",
                edge_type="MAPS_FROM",
                key="mapping:15",
                properties={"mapping_type": "direct"},
            ),
        ]
    )
    return graph


def _blocks() -> list[ContextBlock]:
    graph = _graph()
    section = ContextBlock(
        uid="ITA_2025:SEC:15",
        statute_code="ITA_2025",
        entity_type="section",
        title="Deductions",
        section_number="15",
        markdown_content=(
            "Deductions. 15. An assessee shall be allowed a deduction. "
            "For related provisions see section 9 and section 20."
        ),
        has_full_text=True,
        authority_tier="current_act",
        metadata=ChunkMetadata(applicability=Applicability(regime="new")),
    )
    section45 = ContextBlock(
        uid="ITA_2025:SEC:45",
        statute_code="ITA_2025",
        entity_type="section",
        title="Capital expenditure",
        section_number="45",
        markdown_content="Capital expenditure allowance.",
        has_full_text=True,
        mapping_type="split",
        authority_tier="current_act",
    )
    old15 = stub_block_from_node(
        graph.get_node("ITA_1961:SEC:15"),  # type: ignore[arg-type]
        mapping_type="direct",
    )
    old35 = stub_block_from_node(
        graph.get_node("ITA_1961:SEC:35"),  # type: ignore[arg-type]
        mapping_type="split",
    )
    return [section, section45, old15, old35]


def test_extract_citations_from_answer() -> None:
    citations = extract_citations_from_answer(
        "Allowed [ITA_2025:SEC:15] and again [ITA_2025:SEC:15] plus [ITA_2025:MEM:SEC-15-summary]."
    )
    assert [citation.uid for citation in citations] == [
        "ITA_2025:SEC:15",
        "ITA_2025:MEM:SEC-15-summary",
    ]


def test_strict_uid_checks() -> None:
    blocks = _blocks()
    graph = _graph()
    good = verify_answer("Deduction allowed [ITA_2025:SEC:15].", blocks, graph)
    assert good.passed is True
    assert good.checks["strict_uid"] is True
    bad = verify_answer("Deduction allowed [ITA_2025:SEC:999].", blocks, graph)
    assert bad.passed is False
    assert "unknown_citation" in failure_codes(bad)
    assert bad.checks["strict_uid"] is False


def test_plaintext_mentions_union_checks() -> None:
    blocks = _blocks()
    graph = _graph()
    # Mention present in context block UIDs.
    in_context = verify_answer("Section 15 allows a deduction [ITA_2025:SEC:15].", blocks, graph)
    assert in_context.checks["plaintext_mentions"] is True
    # Mention is a 1-hop graph neighbor (section 9 via CROSS_REFERENCES).
    neighbor = verify_answer("Section 9 also applies [ITA_2025:SEC:15].", blocks, graph)
    assert neighbor.checks["plaintext_mentions"] is True
    # Mention appears verbatim in context text (section 20 in the section 15 body).
    verbatim = verify_answer("See Section 20 [ITA_2025:SEC:15].", blocks, graph)
    assert verbatim.checks["plaintext_mentions"] is True
    # 1-hop stub neighbor (Rule 163 via IMPLEMENTED_BY).
    rule = verify_answer(
        "Rule 163 prescribes the form (full statutory text not yet loaded in KB) "
        "[ITA_2025:SEC:15].",
        blocks,
        graph,
    )
    assert rule.checks["plaintext_mentions"] is True
    # Unknown statutory mention outside the union is a hard failure.
    unknown = verify_answer("Section 999 applies [ITA_2025:SEC:15].", blocks, graph)
    assert unknown.passed is False
    assert "unsupported_plaintext_mention" in failure_codes(unknown)
    assert unknown.checks["plaintext_mentions"] is False


def test_mapping_status_flags_required_for_split_merged_omitted() -> None:
    blocks = _blocks()
    graph = _graph()
    missing = verify_answer(
        "Capital expenditure is allowed [ITA_2025:SEC:45].",
        blocks,
        graph,
    )
    assert missing.passed is False
    assert "missing_mapping_status" in failure_codes(missing)
    stated = verify_answer(
        "Capital expenditure is allowed and the section is a split mapping [ITA_2025:SEC:45].",
        blocks,
        graph,
    )
    assert stated.passed is True
    # Direct mappings do not require a status word.
    direct = verify_answer("Section 15 allows a deduction [ITA_2025:SEC:15].", blocks, graph)
    assert direct.passed is True
    # Omitted mapping status on metadata also requires disclosure.
    omitted_block = ContextBlock(
        uid="ITA_2025:SEC:60",
        statute_code="ITA_2025",
        entity_type="section",
        title="Omitted provision",
        markdown_content="This provision corresponds to an omitted prior provision.",
        mapping_type="omitted",
        has_full_text=True,
    )
    omitted_missing = verify_answer("Provision applies [ITA_2025:SEC:60].", [omitted_block], graph)
    assert "missing_mapping_status" in failure_codes(omitted_missing)
    omitted_stated = verify_answer(
        "This provision corresponds to an omitted prior provision [ITA_2025:SEC:60].",
        [omitted_block],
        graph,
    )
    assert omitted_stated.passed is True


def test_stub_disclosure_required_and_accepted() -> None:
    blocks = _blocks()
    graph = _graph()
    # Citing loaded current section does not rely on the prior stub.
    loaded_only = verify_answer("Section 15 allows a deduction [ITA_2025:SEC:15].", blocks, graph)
    assert loaded_only.passed is True
    # Citing the prior stub without disclosure fails.
    stub_missing = verify_answer(
        "Mapped from 1961 Act Section 15 [ITA_1961:SEC:15].", blocks, graph
    )
    assert "missing_stub_disclosure" in failure_codes(stub_missing)
    assert stub_missing.checks["stub_disclosure"] is False
    # Standard disclosure phrase passes.
    disclosed = verify_answer(
        "Mapped from 1961 Act Section 15 (full 1961 statutory text not yet loaded in KB) "
        "[ITA_1961:SEC:15].",
        blocks,
        graph,
    )
    assert disclosed.passed is True
    assert disclosed.checks["stub_disclosure"] is True
    # Alternative wording also accepted.
    alt = verify_answer(
        "The full statutory text is not loaded in the knowledge base [ITA_1961:SEC:15].",
        blocks,
        graph,
    )
    assert alt.passed is True


def test_groundedness_and_refusal() -> None:
    blocks = _blocks()
    graph = _graph()
    no_citation = verify_answer("Section 15 allows a deduction.", blocks, graph)
    assert no_citation.passed is False
    assert "no_citation" in failure_codes(no_citation)
    refusal = verify_answer(
        "I cannot answer this because the loaded knowledge base does not contain enough "
        "information.",
        blocks,
        graph,
    )
    assert refusal.passed is True
    assert refusal.checks["groundedness"] is True


def test_reasoning_leakage_detected() -> None:
    blocks = _blocks()
    graph = _graph()
    reasoning = "Let me think step by step about why section 15 applies here."
    answer = f"{reasoning} Section 15 applies [ITA_2025:SEC:15]."
    report = verify_answer(answer, blocks, graph, reasoning=reasoning)
    assert report.passed is False
    assert "reasoning_leakage" in failure_codes(report)
    clean = verify_answer(
        "Section 15 applies [ITA_2025:SEC:15].", blocks, graph, reasoning=reasoning
    )
    assert clean.passed is True


def test_soft_warnings_regime_ay_mismatch_and_prior_only_law() -> None:
    blocks = _blocks()
    graph = _graph()
    profile = TaxpayerProfile(
        tax_regime=ProfileSlot(value="New", confidence=0.9),
        assessment_year=ProfileSlot(value="AY 2026-27", confidence=0.9),
    )
    old_only_block = ContextBlock(
        uid="ITA_2025:SEC:70",
        statute_code="ITA_2025",
        entity_type="section",
        title="Old regime provision",
        markdown_content="Available under the old regime only.",
        has_full_text=True,
        metadata=ChunkMetadata(
            applicability=Applicability(
                assessment_year="AY 2025-26",
                taxpayer_categories=["Individual"],
                regime="old",
            )
        ),
    )
    report = verify_answer(
        "The old regime provision applies [ITA_2025:SEC:70].",
        [old_only_block],
        graph,
        profile=profile,
    )
    assert report.passed is True  # warnings are soft, no repair triggered
    assert any("tax_regime" in warning for warning in report.warnings)
    assert any("assessment_year" in warning for warning in report.warnings)

    prior_only = verify_answer(
        "Mapped from 1961 Act Section 15 (full 1961 statutory text not yet loaded in KB) "
        "[ITA_1961:SEC:15].",
        blocks,
        graph,
    )
    assert prior_only.passed is True
    assert any("prior-law" in warning for warning in prior_only.warnings)


def test_soft_warning_when_question_year_precedes_effective_date() -> None:
    graph = _graph()
    blocks = [block.model_copy(update={"effective_date": date(2026, 4, 1)}) for block in _blocks()]
    answer = "Section 15 allows a deduction [ITA_2025:SEC:15]."
    stale = verify_answer(
        answer, blocks, graph, question="Can I claim the deduction for FY 2025-26?"
    )
    assert stale.passed is True  # soft warning only, no repair trigger
    assert any("precede the effective date" in warning for warning in stale.warnings)
    stale_ay = verify_answer(answer, blocks, graph, question="What applies for AY 2026-27?")
    assert any("precede the effective date" in warning for warning in stale_ay.warnings)
    current = verify_answer(answer, blocks, graph, question="What applies for FY 2026-27?")
    assert not any("precede the effective date" in warning for warning in current.warnings)
    profile = TaxpayerProfile(assessment_year=ProfileSlot(value="AY 2026-27", confidence=0.9))
    profile_warn = verify_answer(answer, blocks, graph, profile=profile)
    assert any("precede the effective date" in warning for warning in profile_warn.warnings)
    disclosed = verify_answer(
        "The provision was not in force for FY 2025-26 [ITA_2025:SEC:15].",
        blocks,
        graph,
        question="Can I claim the deduction for FY 2025-26?",
    )
    assert not any("precede the effective date" in warning for warning in disclosed.warnings)


def test_loaded_rule_and_form_citations_need_no_stub_disclosure() -> None:
    graph = NetworkXGraphStore()
    graph.upsert_nodes(
        [
            GraphNode(
                uid="ITR_2026:RULE:5",
                label="Rule",
                properties={"rule_no": "5", "has_full_text": True, "stub": False},
            ),
            GraphNode(
                uid="ITR_2026:FORM:3CD",
                label="Form",
                properties={"form_no": "3CD", "has_full_text": True, "stub": False},
            ),
        ]
    )
    blocks = [
        ContextBlock(
            uid="ITR_2026:RULE:5",
            statute_code="ITR_2026",
            entity_type="rule",
            title="Rule 5",
            section_number="5",
            markdown_content="Rule 5 prescribes the computation.",
            has_full_text=True,
            authority_tier="rules",
        ),
        ContextBlock(
            uid="ITR_2026:FORM:3CD",
            statute_code="ITR_2026",
            entity_type="form",
            title="Form No. 3CD",
            section_number="3CD",
            markdown_content="Form 3CD particulars of transactions.",
            has_full_text=True,
            authority_tier="forms",
        ),
    ]
    report = verify_answer(
        "Rule 5 applies and Form 3CD is prescribed [ITR_2026:RULE:5] [ITR_2026:FORM:3CD].",
        blocks,
        graph,
    )
    assert report.passed is True
    assert report.checks["plaintext_mentions"] is True
    assert report.checks["stub_disclosure"] is True
    assert report.checks["strict_uid"] is True


def test_genuinely_missing_prior_rule_stub_requires_disclosure() -> None:
    graph = NetworkXGraphStore()
    graph.upsert_nodes(
        [
            GraphNode(
                uid="ITR_1962:RULE:5",
                label="Rule",
                properties={
                    "rule_no": "5",
                    "title": "Rule 5",
                    "has_full_text": False,
                    "stub": True,
                },
            )
        ]
    )
    stub = stub_block_from_node(graph.get_node("ITR_1962:RULE:5"))  # type: ignore[arg-type]
    blocks = [stub]
    missing = verify_answer("The 1962 Rules Rule 5 applies [ITR_1962:RULE:5].", blocks, graph)
    assert missing.passed is False
    assert "missing_stub_disclosure" in failure_codes(missing)
    disclosed = verify_answer(
        "Mapped from 1962 Rules Rule 5 (full statutory text not yet loaded in KB) "
        "[ITR_1962:RULE:5].",
        blocks,
        graph,
    )
    assert disclosed.passed is True
    assert disclosed.checks["stub_disclosure"] is True


def test_iter_rule_sub_unit_uid_maps_to_rule_mention() -> None:
    graph = NetworkXGraphStore()
    graph.upsert_nodes(
        [
            GraphNode(
                uid="ITR_2026:SUB:5-1",
                label="SubSection",
                properties={"kind": "sub_section", "section_number": "5", "has_full_text": True},
            )
        ]
    )
    blocks = [
        ContextBlock(
            uid="ITR_2026:SUB:5-1",
            statute_code="ITR_2026",
            entity_type="subsection",
            title="Sub-rule (1) of Rule 5",
            section_number="5",
            markdown_content="Sub-rule (1) applies to the computation.",
            has_full_text=True,
            authority_tier="rules",
        )
    ]
    report = verify_answer("Rule 5 applies [ITR_2026:SUB:5-1].", blocks, graph)
    assert report.passed is True
    assert report.checks["plaintext_mentions"] is True
    assert report.checks["stub_disclosure"] is True


def test_plaintext_mention_covered_by_loaded_context_text_needs_no_stub_disclosure() -> None:
    graph = NetworkXGraphStore()
    graph.upsert_nodes(
        [
            GraphNode(
                uid="ITR_2026:RULE:31",
                label="Rule",
                properties={"rule_no": "31", "has_full_text": True, "stub": False},
            ),
            # Stale/corrupted graph state: the section full text is loaded
            # elsewhere but the graph node still looks like a stub.
            GraphNode(
                uid="ITA_2025:SEC:45",
                label="Section",
                properties={
                    "section_number": "45",
                    "title": "Expenditure on scientific research.",
                    "has_full_text": False,
                    "stub": True,
                },
            ),
        ]
    )
    graph.upsert_edges(
        [
            GraphEdge(
                source_uid="ITR_2026:RULE:31",
                target_uid="ITA_2025:SEC:45",
                edge_type="CROSS_REFERENCES",
                key="xref:45",
                properties={"reference_text": "section 45"},
            )
        ]
    )
    blocks = [
        ContextBlock(
            uid="ITR_2026:RULE:31",
            statute_code="ITR_2026",
            entity_type="rule",
            title="Rule 31",
            section_number="31",
            markdown_content="Rule 31 applies read with section 45(4)(a) of the Act.",
            has_full_text=True,
            stub=False,
            authority_tier="rules",
        )
    ]
    report = verify_answer(
        "Rule 31 applies read with section 45(4)(a) [ITR_2026:RULE:31].",
        blocks,
        graph,
    )
    assert report.passed is True
    assert report.checks["stub_disclosure"] is True
    assert report.checks["plaintext_mentions"] is True


def test_plaintext_mention_of_unloaded_stub_still_requires_disclosure() -> None:
    graph = NetworkXGraphStore()
    graph.upsert_nodes(
        [
            GraphNode(
                uid="ITA_2025:SEC:45",
                label="Section",
                properties={"section_number": "45", "has_full_text": True, "stub": False},
            ),
            GraphNode(
                uid="ITA_1961:SEC:35",
                label="Section",
                properties={
                    "section_number": "35",
                    "has_full_text": False,
                    "stub": True,
                },
            ),
        ]
    )
    graph.upsert_edges(
        [
            GraphEdge(
                source_uid="ITA_2025:SEC:45",
                target_uid="ITA_1961:SEC:35",
                edge_type="MAPS_FROM",
                key="mapping:35",
                properties={"mapping_type": "split"},
            )
        ]
    )
    blocks = [
        ContextBlock(
            uid="ITA_2025:SEC:45",
            statute_code="ITA_2025",
            entity_type="section",
            title="Capital expenditure",
            section_number="45",
            markdown_content="Capital expenditure allowance.",
            has_full_text=True,
            mapping_type="split",
            authority_tier="current_act",
        )
    ]
    missing = verify_answer(
        "The split mapping from 1961 Act section 35 applies [ITA_2025:SEC:45].",
        blocks,
        graph,
    )
    assert missing.passed is False
    assert "missing_stub_disclosure" in failure_codes(missing)
    disclosed = verify_answer(
        "The split mapping from 1961 Act section 35 applies (full 1961 statutory text "
        "not loaded in the KB) [ITA_2025:SEC:45].",
        blocks,
        graph,
    )
    assert disclosed.passed is True
    assert disclosed.checks["stub_disclosure"] is True


def test_loaded_rule_overrides_stale_stub_graph_node_for_disclosure() -> None:
    graph = NetworkXGraphStore()
    graph.upsert_nodes(
        [
            GraphNode(
                uid="ITR_2026:RULE:163",
                label="Rule",
                properties={
                    "rule_no": "163",
                    "title": "Conditions",
                    "has_full_text": False,
                    "stub": True,
                },
            ),
            GraphNode(
                uid="ITR_2026:RULE:5",
                label="Rule",
                properties={"rule_no": "5", "has_full_text": True, "stub": False},
            ),
        ]
    )
    blocks = [
        ContextBlock(
            uid="ITR_2026:RULE:163",
            statute_code="ITR_2026",
            entity_type="rule",
            title="Rule 163",
            section_number="163",
            markdown_content="Rule 163 full text loaded.",
            has_full_text=True,
            stub=False,
            authority_tier="rules",
        ),
        ContextBlock(
            uid="ITR_2026:RULE:5",
            statute_code="ITR_2026",
            entity_type="rule",
            title="Rule 5",
            section_number="5",
            markdown_content="Rule 5 text.",
            has_full_text=True,
            stub=False,
            authority_tier="rules",
        ),
    ]
    report = verify_answer("Rule 163 applies [ITR_2026:RULE:163].", blocks, graph)
    assert report.passed is True
    assert report.checks["stub_disclosure"] is True
    assert not any("not loaded" in warning.lower() for warning in report.warnings)
