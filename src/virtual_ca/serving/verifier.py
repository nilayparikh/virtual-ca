"""Deterministic verifier/critic gate (post-generation verification; pure Python, no LLM).

Checks:
1. **Strict ``[uid]``** — every bracketed UID citation exists in the retrieved /
   expanded / 1-hop-expanded context blocks.
2. **Plain-text statutory mentions** — section/rule/form/schedule mentions in
   the answer must be in the union of (a) context-block UIDs, (b) 1-hop graph
   neighbors of context-block UIDs (including stubs), or (c) identifiers
   appearing verbatim (token-bounded) in retrieved context text.
3. **Mapping flags** — a discussed entity whose ``MAPS_FROM`` edge has
   ``mapping_type`` split/merged/omitted requires the answer to state that
   mapping status.
4. **Stub disclosure** — reliance on a ``has_full_text=false`` stub requires
   explicit disclosure that full text is not loaded.
5. **Groundedness** — legal answers need at least one citation; otherwise the
   answer must be an explicit insufficient-information/refusal response.
6. **No reasoning leakage** — ``reasoning_content`` must not appear in answers.

Soft warnings (no repair): regime/AY mismatch with the taxpayer profile,
question tax year preceding a cited provision's effective date, and
prior-law-only reliance when current-act context exists.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from datetime import date

from virtual_ca.documents.normalize import parse_uid
from virtual_ca.models import (
    Attachment,
    Citation,
    ContextBlock,
    TaxpayerProfile,
    VerificationFailure,
    VerificationFailureCode,
    VerificationReport,
)
from virtual_ca.serving.analyzer import (
    CitationExtraction,
    MentionKind,
    extract_citations,
)
from virtual_ca.serving.context import stub_block_from_node
from virtual_ca.storage.protocols import GraphStore

_UID_TOKEN_RE = re.compile(r"\[([A-Z0-9_]+(?::[A-Za-z0-9_.\-]+){1,3})\]")
_UID_LIKE_RE = re.compile(r"^[A-Z0-9_]+(?::[A-Za-z0-9_.\-]+){1,3}$")

_KIND_FROM_UID = {
    "SEC": "section",
    "SUB": "section",
    "PROV": "section",
    "EXPL": "section",
    "RULE": "rule",
    "FORM": "form",
    "SCH": "schedule",
}
_VERIFIED_MENTION_KINDS: frozenset[str] = frozenset({"section", "rule", "form", "schedule"})

_MAPPING_TYPE_WORDS: dict[str, tuple[str, ...]] = {
    "split": ("split", "divides into multiple", "corresponds to multiple", "multiple old"),
    "merged": ("merged", "combined", "consolidated", "merges"),
    "omitted": ("omitted", "no corresponding", "no equivalent", "not carried forward"),
}

_STUB_DISCLOSURE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\bfull\s+(?:[a-z0-9,()\-]+\s+){0,6}"
        r"(?:statutory\s+|legal\s+)?text\b[^.]{0,60}?\b"
        r"(?:not\s+(?:yet\s+)?loaded|not\s+available|unavailable|is\s+not\s+loaded)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:statutory\s+|legal\s+)?text\s+(?:is\s+|has\s+)?not\s+(?:yet\s+)?loaded\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bnot\s+(?:yet\s+)?loaded\s+(?:in|into)\s+(?:the\s+)?(?:kb|knowledge\s+base)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bfull\s+(?:[a-z0-9,()\-]+\s+){0,6}text\s+(?:is\s+|has\s+)?not\s+(?:yet\s+)?"
        r"(?:loaded|available|in\s+(?:the\s+)?(?:kb|knowledge\s+base))",
        re.IGNORECASE,
    ),
    re.compile(
        r"\btext\s+not\s+(?:yet\s+)?loaded\s+(?:in|into)\s+(?:the\s+)?(?:kb|knowledge\s+base)\b",
        re.IGNORECASE,
    ),
)

_REFUSAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\binsufficient\s+(?:information|context|data)\b", re.IGNORECASE),
    re.compile(r"\bnot\s+enough\s+information\b", re.IGNORECASE),
    re.compile(
        r"\b(?:cannot|can't|unable\s+to|not\s+able\s+to)\s+(?:answer|determine|provide)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bno\s+(?:relevant\s+)?(?:information|context|supporting)\b", re.IGNORECASE),
    re.compile(
        r"\b(?:does|do)\s+not\s+contain\s+(?:enough\s+)?(?:information|context)\b", re.IGNORECASE
    ),
    re.compile(
        r"\bnot\s+(?:available|found)\s+in\s+(?:the\s+)?(?:loaded\s+)?(?:kb|knowledge\s+base)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bi\s+(?:don't|do\s+not)\s+know\b", re.IGNORECASE),
)


def _normalize(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text)
    return re.sub(r"\s+", " ", normalized).strip()


def extract_citations_from_answer(answer: str) -> list[Citation]:
    """Extract unique bracketed UID citations in order of appearance."""
    seen: set[str] = set()
    citations: list[Citation] = []
    for match in _UID_TOKEN_RE.finditer(answer):
        raw = match.group(1)
        if raw in seen:
            continue
        seen.add(raw)
        citations.append(Citation(uid=raw, raw=match.group(0)))
    return citations


def _uid_identifier(uid: str) -> tuple[str, str] | None:
    """Return ``(mention_kind, identifier)`` for UID-based entities."""
    parsed = parse_uid(uid)
    if parsed is None:
        return None
    statute, kind, norm = parsed
    mention_kind = _KIND_FROM_UID.get(kind)
    if mention_kind is None:
        return None
    if kind in ("SUB", "PROV", "EXPL"):
        # Sub-rules / provisos / explanations of a Rule belong to that rule,
        # not to a section of the paired Act.
        if statute.startswith("ITR"):
            mention_kind = "rule"
        return mention_kind, norm.split("-", 1)[0]
    return mention_kind, norm


def _collect_allowed(
    blocks: Sequence[ContextBlock],
    graph: GraphStore,
    *,
    extra_texts: Sequence[str] = (),
) -> tuple[set[str], set[tuple[str, str]], list[str]]:
    """Build the verification union: context UIDs, 1-hop neighbors, context text."""
    context_uids = {block.uid for block in blocks}
    neighbor_uids: set[str] = set()
    for uid in context_uids:
        subgraph = graph.neighbors(uid, hops=1)
        for node in subgraph.nodes:
            neighbor_uids.add(node.uid)
    allowed_uids = context_uids | neighbor_uids
    allowed_identifiers: set[tuple[str, str]] = set()
    for uid in allowed_uids:
        identifier = _uid_identifier(uid)
        if identifier is not None:
            allowed_identifiers.add(identifier)
    for block in blocks:
        identifier = _uid_identifier(block.uid)
        if identifier is not None:
            allowed_identifiers.add(identifier)
        if block.entity_type in ("rule", "form", "schedule") and block.section_number:
            allowed_identifiers.add((block.entity_type, block.section_number.upper()))
    texts = [_context_text(block) for block in blocks]
    texts.extend(text for text in extra_texts if text)
    return allowed_uids, allowed_identifiers, texts


def _context_text(block: ContextBlock) -> str:
    return "\n".join(
        part
        for part in (
            block.uid,
            block.title,
            block.context_header,
            block.markdown_content,
        )
        if part
    )


def _identifier_in_text(identifier: str, texts: Iterable[str]) -> bool:
    if not identifier:
        return False
    pattern = re.compile(
        r"(?<![0-9A-Za-z])" + re.escape(identifier) + r"(?![0-9A-Za-z])",
        re.IGNORECASE,
    )
    return any(pattern.search(text) for text in texts)


def has_stub_disclosure(answer: str) -> bool:
    """Return True when ``answer`` explicitly discloses missing/stub full text."""
    if any(pattern.search(answer) for pattern in _STUB_DISCLOSURE_PATTERNS):
        return True
    lowered = answer.lower()
    return bool(
        ("not loaded" in lowered or "not yet loaded" in lowered)
        and (
            "full" in lowered
            or "statutory text" in lowered
            or "knowledge base" in lowered
            or "kb" in lowered
        )
    )


def _has_stub_disclosure(answer: str) -> bool:
    return has_stub_disclosure(answer)


def _is_refusal(answer: str) -> bool:
    stripped = answer.strip()
    if not stripped:
        return False
    return any(pattern.search(stripped) for pattern in _REFUSAL_PATTERNS)


def _states_mapping_status(answer: str, mapping_type: str) -> bool:
    lowered = answer.lower()
    return any(word in lowered for word in _MAPPING_TYPE_WORDS.get(mapping_type, (mapping_type,)))


def _mentioned_entities(
    extraction: CitationExtraction,
) -> list[tuple[MentionKind, str]]:
    entities: list[tuple[MentionKind, str]] = []
    for mention in extraction.mentions:
        if mention.kind in _VERIFIED_MENTION_KINDS:
            entity = (mention.kind, mention.identifier.upper())
            if entity not in entities:
                entities.append(entity)
    return entities


def _mapping_types_for_uid(
    uid: str,
    block_by_uid: dict[str, ContextBlock],
    graph: GraphStore,
) -> set[str]:
    types: set[str] = set()
    block = block_by_uid.get(uid)
    if block is not None and block.mapping_type in ("split", "merged", "omitted"):
        types.add(block.mapping_type)
    for edge in graph.edges_of(uid, direction="both", edge_types={"MAPS_FROM"}):
        mapping_type = edge.properties.get("mapping_type")
        if mapping_type in ("split", "merged", "omitted"):
            types.add(str(mapping_type))
    return types


def _stub_entities(
    blocks: Sequence[ContextBlock],
    allowed_uids: set[str],
    graph: GraphStore,
) -> dict[str, ContextBlock]:
    """Map stub UID -> stub block (context block or built from a graph node)."""
    stubs: dict[str, ContextBlock] = {}
    loaded_uids = {block.uid for block in blocks if block.has_full_text and not block.stub}
    for block in blocks:
        if block.stub or not block.has_full_text:
            stubs[block.uid] = block
    for uid in allowed_uids:
        if uid in stubs or uid in loaded_uids:
            continue
        node = graph.get_node(uid)
        if node is None:
            continue
        props = node.properties
        if props.get("has_full_text") is False or props.get("stub") is True:
            stubs[uid] = stub_block_from_node(node)
    return stubs


def verify_answer(
    answer: str,
    blocks: Sequence[ContextBlock],
    graph: GraphStore,
    *,
    profile: TaxpayerProfile | None = None,
    reasoning: str | None = None,
    attachments: Sequence[Attachment] | None = None,
    question: str | None = None,
) -> VerificationReport:
    """Run the deterministic verification gate over a draft/final answer.

    User attachments are untrusted turn context, never legal authority:
    text attachments join the verbatim-text mention union; when an image
    attachment is present statutory mentions that cannot be checked against
    the KB are tolerated with a warning; attachment-grounded answers without
    KB citations pass groundedness with a warning (strict [uid], mapping and
    stub rules are unchanged for KB citations).
    """
    failures: list[VerificationFailure] = []
    warnings: list[str] = []
    checks: dict[str, bool] = {}
    body = answer or ""
    attachment_list = list(attachments or [])
    attachment_texts = [
        attachment.content for attachment in attachment_list if attachment.kind == "text"
    ]
    has_attachments = bool(attachment_list)
    has_images = any(attachment.kind == "image" for attachment in attachment_list)
    block_by_uid = {block.uid: block for block in blocks}
    context_uids = set(block_by_uid)
    allowed_uids, allowed_identifiers, context_texts = _collect_allowed(
        blocks, graph, extra_texts=attachment_texts
    )

    # --- 1. Strict [uid] citations -------------------------------------
    citations = extract_citations_from_answer(body)
    cited_uids = [citation.uid for citation in citations]
    unknown_citations = [uid for uid in cited_uids if uid not in context_uids]
    strict_uid_ok = not unknown_citations
    for uid in unknown_citations:
        failures.append(
            VerificationFailure(
                code="unknown_citation",
                message="cited UID is not present in retrieved context blocks",
                detail=uid,
            )
        )
    checks["strict_uid"] = strict_uid_ok

    # --- 1b. Supplement attribution ------------------------------------
    supplement_failures: list[VerificationFailure] = []
    for uid in cited_uids:
        block = block_by_uid.get(uid)
        if block is None:
            continue
        is_supplement = block.track != "statutory" or block.entity_type == "info_unit"
        if not is_supplement:
            continue
        if block.track not in ("mandatory", "developmental") or not block.pack_id:
            supplement_failures.append(
                VerificationFailure(
                    code="unattributed_supplement",
                    message=(
                        "cited supplemental block lacks mandatory/developmental track "
                        "or pack_id metadata"
                    ),
                    detail=uid,
                )
            )
    failures.extend(supplement_failures)
    checks["supplement_attribution"] = not supplement_failures

    # --- 2. Plain-text statutory mentions ------------------------------
    extraction = extract_citations(body)
    mention_entities = _mentioned_entities(extraction)
    unsupported: list[tuple[str, str]] = []
    for kind, identifier in mention_entities:
        if (kind, identifier) in allowed_identifiers:
            continue
        if _identifier_in_text(identifier, context_texts):
            continue
        unsupported.append((kind, identifier))
    if unsupported and has_images:
        # Image content cannot be deterministically checked against the KB;
        # tolerate the mention with a warning so vision Q&A is not repaired
        # into refusal. KB citations still face strict_uid/mapping/stub checks.
        warnings.append(
            "plain-text statutory mentions outside the KB context were tolerated because "
            "an image attachment was supplied; verify them against the attached image"
        )
    unsupported_failures = [] if has_images else unsupported
    checks["plaintext_mentions"] = not unsupported_failures
    for bad_kind, bad_identifier in unsupported_failures:
        failures.append(
            VerificationFailure(
                code="unsupported_plaintext_mention",
                message=(
                    f"plain-text {bad_kind} mention {bad_identifier!r} is not in the context "
                    "UID union, 1-hop graph neighbors, or verbatim context text"
                ),
                detail=f"{bad_kind}:{bad_identifier}",
            )
        )

    # --- 3. Mapping flags ---------------------------------------------
    discussed_uids: set[str] = set(cited_uids)
    for kind, identifier in mention_entities:
        for uid in allowed_uids:
            uid_identifier = _uid_identifier(uid)
            if uid_identifier == (kind, identifier):
                discussed_uids.add(uid)
    mapping_failures: list[VerificationFailure] = []
    for uid in sorted(discussed_uids):
        mapping_types = _mapping_types_for_uid(uid, block_by_uid, graph)
        for mapping_type in sorted(mapping_types):
            if not _states_mapping_status(body, mapping_type):
                mapping_failures.append(
                    VerificationFailure(
                        code="missing_mapping_status",
                        message=(
                            f"answer discusses {uid} with mapping_type {mapping_type!r} "
                            "but does not state that mapping status"
                        ),
                        detail=f"{uid}:{mapping_type}",
                    )
                )
    failures.extend(mapping_failures)
    checks["mapping_flags"] = not mapping_failures

    # --- 4. Stub disclosure -------------------------------------------
    stubs = _stub_entities(blocks, allowed_uids, graph)
    relied_stubs: list[str] = []
    loaded_texts = [
        _context_text(block) for block in blocks if block.has_full_text and not block.stub
    ]
    if stubs:
        for stub_uid in stubs:
            stub_identifier = _uid_identifier(stub_uid)
            if stub_uid in cited_uids:
                if stub_uid not in relied_stubs:
                    relied_stubs.append(stub_uid)
                continue
            if stub_identifier is not None and stub_identifier in mention_entities:
                # Only treat as reliance when no loaded (non-stub) context block
                # covers the same identifier (via its UID or verbatim text, e.g.
                # a loaded rule/form mentioning a referenced section/form number).
                loaded_same = [
                    block
                    for block in blocks
                    if not block.stub
                    and block.has_full_text
                    and _uid_identifier(block.uid) == stub_identifier
                ]
                if (
                    not loaded_same
                    and not _identifier_in_text(stub_identifier[1], loaded_texts)
                    and stub_uid not in relied_stubs
                ):
                    relied_stubs.append(stub_uid)
    stub_failures: list[VerificationFailure] = []
    if relied_stubs and not _has_stub_disclosure(body):
        for uid in relied_stubs:
            stub_failures.append(
                VerificationFailure(
                    code="missing_stub_disclosure",
                    message="answer relies on a stub but does not disclose that full text is not loaded",
                    detail=uid,
                )
            )
    failures.extend(stub_failures)
    checks["stub_disclosure"] = not stub_failures

    # --- 5. Groundedness / refusal ------------------------------------
    refusal = _is_refusal(body)
    if cited_uids or refusal or has_attachments:
        grounded_ok = True
        if has_attachments and not cited_uids and not refusal:
            warnings.append(
                "answer relies on user-supplied attachment(s) and includes no KB [uid] citations"
            )
    else:
        grounded_ok = False
        failures.append(
            VerificationFailure(
                code="no_citation",
                message="legal claims require at least one [uid] citation (or an explicit refusal)",
                detail=None,
            )
        )
    checks["groundedness"] = grounded_ok

    # --- 6. Reasoning leakage -----------------------------------------
    leakage_ok = True
    if reasoning:
        reasoning_norm = _normalize(reasoning)
        answer_norm = _normalize(body)
        if len(reasoning_norm) >= 24 and reasoning_norm.lower() in answer_norm.lower():
            leakage_ok = False
            failures.append(
                VerificationFailure(
                    code="reasoning_leakage",
                    message="internal reasoning content leaked into the answer",
                    detail=None,
                )
            )
    checks["no_reasoning_leakage"] = leakage_ok

    # --- Soft warnings (no repair) ------------------------------------
    warnings.extend(
        _soft_warnings(
            body,
            cited_uids or [],
            block_by_uid,
            blocks,
            profile,
            question=question,
        )
    )

    passed = not failures
    return VerificationReport(
        passed=passed,
        hard_failures=failures,
        warnings=warnings,
        checks=checks,
    )


def _soft_warnings(
    answer: str,
    cited_uids: Sequence[str],
    block_by_uid: dict[str, ContextBlock],
    blocks: Sequence[ContextBlock],
    profile: TaxpayerProfile | None,
    *,
    question: str | None = None,
) -> list[str]:
    warnings: list[str] = []
    cited_blocks = [block_by_uid[uid] for uid in cited_uids if uid in block_by_uid]
    if profile is not None:
        regime_slot = profile.tax_regime
        assessment_slot = profile.assessment_year
        if regime_slot is not None and regime_slot.value in ("New", "Old"):
            mismatch_uids: list[str] = []
            for block in cited_blocks:
                metadata = block.metadata
                if (
                    regime_slot.value == "New"
                    and metadata.applies_old_regime
                    and not metadata.applies_new_regime
                    and not metadata.applies_regime_both
                ) or (
                    regime_slot.value == "Old"
                    and metadata.applies_new_regime
                    and not metadata.applies_old_regime
                    and not metadata.applies_regime_both
                ):
                    mismatch_uids.append(block.uid)
            if mismatch_uids:
                warnings.append(
                    f"profile tax_regime {regime_slot.value!r} may not match cited provision(s): "
                    + ", ".join(mismatch_uids)
                )
        if assessment_slot is not None:
            target = _norm_year(assessment_slot.value)
            mismatch_ay: list[str] = []
            for block in cited_blocks:
                block_ay = block.metadata.applicability.assessment_year
                if block_ay and _norm_year(block_ay) != target:
                    mismatch_ay.append(f"{block.uid} ({block_ay})")
            if mismatch_ay:
                warnings.append(
                    f"profile assessment_year {assessment_slot.value!r} differs from cited "
                    f"provision year(s): " + ", ".join(mismatch_ay)
                )
    periods = _tax_periods(question or "")
    if profile is not None and profile.assessment_year is not None:
        periods.extend(_tax_periods(profile.assessment_year.value))
    if cited_blocks and periods and not _discloses_year_inapplicability(answer):
        effective_mismatches: list[str] = []
        for block in cited_blocks:
            if block.effective_date is None:
                continue
            if any(date(fy_start, 4, 1) < block.effective_date for _label, fy_start in periods):
                effective_mismatches.append(
                    f"{block.uid} (effective {block.effective_date.isoformat()})"
                )
        if effective_mismatches:
            year_labels = ", ".join(dict.fromkeys(label for label, _start in periods))
            warnings.append(
                f"question tax year(s) {year_labels} may precede the effective date of cited "
                f"provision(s): " + ", ".join(effective_mismatches)
            )
    if cited_blocks:
        all_prior = all(
            (not block.has_full_text)
            or block.statute_code in ("ITA_1961", "ITR_1962")
            or block.authority_tier == "prior_act"
            for block in cited_blocks
        )
        has_current = any(
            block.has_full_text
            and block.statute_code not in ("ITA_1961", "ITR_1962")
            and block.authority_tier != "prior_act"
            and block.authority_tier != "memory"
            for block in blocks
        )
        if all_prior and has_current:
            warnings.append(
                "answer relies only on prior-law/stub sources while current-Act context is "
                "available"
            )
    return warnings


def _tax_periods(text: str) -> list[tuple[str, int]]:
    """Return ``(label, financial_year_start)`` pairs mentioned in ``text``.

    ``FY`` labels start in the stated calendar year; ``AY`` labels map back one
    year to the financial year (AY 2026-27 -> FY 2025-26); ``TY`` (tax year)
    labels follow the stated start year.
    """
    if not text.strip():
        return []
    extraction = extract_citations(text)
    periods: list[tuple[str, int]] = []
    for group, offset in (
        (extraction.financial_years, 0),
        (extraction.assessment_years, -1),
        (extraction.tax_years, 0),
    ):
        for label in group:
            match = re.search(r"(\d{4})", label)
            if match is None:
                continue
            fy_start = int(match.group(1)) + offset
            periods.append((label, fy_start))
    return periods


def _discloses_year_inapplicability(answer: str) -> bool:
    return bool(
        re.search(
            r"\b(?:not\s+(?:yet\s+)?in\s+force|not\s+applicable|does\s+not\s+apply|"
            r"do\s+not\s+apply|did\s+not\s+apply|before\s+(?:its\s+|the\s+)?"
            r"(?:commencement|effective\s+date)|precedes?\s+(?:the\s+|its\s+)?"
            r"(?:commencement|effective\s+date))\b",
            answer,
            re.IGNORECASE,
        )
    )


def _norm_year(value: str) -> str:
    return " ".join(value.strip().upper().split())


def failure_codes(report: VerificationReport) -> list[VerificationFailureCode]:
    return [failure.code for failure in report.hard_failures]
