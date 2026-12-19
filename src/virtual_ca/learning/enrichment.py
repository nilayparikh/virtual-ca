"""LLM-guided learning enrichment — 3 unified prompts only.

Stages (all outputs pass the deterministic validation gate before commit):

1. ``table_classifier_v1`` — batched (<= 10 uncertain tables/call) table
   classification + comparative-mapping column roles.
2. ``table_facts_v1`` — self-contained ``table_fact`` memory notes for
   rate/slab and compliance/form tables (+ Rule/Form stubs & PRESCRIBES).
3. ``section_enricher_v1`` — one unified call per section (oversized sections
   split at sub-unit boundaries and merged): contextual header, applicability,
   concepts, implicit links, summary / mapping explanation, evidence quotes.

Budget guard: per-run non-cached LLM calls are capped by
``effective_budget_limit`` (``max(LLM_MAX_CALLS_PER_DOC, sections + tables + 50)``);
the pipeline hard-stops and reports ``budget_exhausted`` so a re-run resumes
from the LLM cache. Cached responses never consume budget. LLM/gateway
failures degrade gracefully: enrichment stops with a warning while the
deterministic pipeline still commits.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any, TypeVar

from pydantic import BaseModel, Field, ValidationError

from virtual_ca.clients.llm import LLMClient, LLMError, LLMResponse
from virtual_ca.config import Settings
from virtual_ca.documents.mapping_tables import SectionMapping
from virtual_ca.documents.normalize import concept_uid, make_uid, parse_uid, statute_uid
from virtual_ca.documents.segmentation import SectionSpan, split_sub_units
from virtual_ca.learning.proposals import (
    ApplicabilityProposal,
    ConceptProposal,
    ImplicitLinkProposal,
    SectionEnrichmentResponse,
    TableClassifierResponse,
    TableFactProposal,
    TableFactsResponse,
    applicability_from_proposal,
    concept_slug,
    slugify,
)
from virtual_ca.learning.validator import (
    LINK_KINDS,
    ProposalValidator,
    normalize_reference_identifier,
)
from virtual_ca.models import (
    Applicability,
    GraphEdge,
    GraphNode,
    LearningItem,
    LearningItemStatus,
    LearnMode,
    MemoryNote,
    NodeLabel,
    Regime,
    ReviewItem,
    SourceDocument,
    TableManifest,
    TaxpayerCategory,
    TokenUsage,
    _Model,
)
from virtual_ca.prompts import get_prompt

logger = logging.getLogger(__name__)

TABLE_CLASSIFIER_BATCH_SIZE = 10
UNCERTAIN_TABLE_CONFIDENCE = 0.8
MAX_SECTION_ENRICH_CHARS = 48000
AUTO_MIN_SECTION_CHARS = 120
MAX_CONCEPTS_PER_SECTION = 10
MAX_IMPLICIT_LINKS_PER_SECTION = 20
MAX_TABLE_FACT_ROWS = 40

_KNOWN_STATUTE_CODES = ("ITA_2025", "ITA_1961", "ITR_2026", "ITR_1962")
_BOILERPLATE_TITLE_RE = re.compile(r"\b(short title|commencement|repeal|savings)\b", re.IGNORECASE)
_TABLE_ID_DIGITS_RE = re.compile(r"(\d+)$")

# Observed gateway pricing metadata (USD per 1M tokens) for run cost estimates.
PRICE_INPUT_PER_M = 0.15
PRICE_OUTPUT_PER_M = 0.50
PRICE_CACHED_INPUT_PER_M = 0.03

_STUB_LABELS: dict[str, NodeLabel] = {
    "SEC": "Section",
    "SUB": "SubSection",
    "PROV": "SubSection",
    "EXPL": "SubSection",
    "RULE": "Rule",
    "FORM": "Form",
    "SCH": "Schedule",
}

ModelT = TypeVar("ModelT", bound=BaseModel)


def effective_budget_limit(settings: Settings, *, sections: int, tables: int) -> int:
    """Effective per-document LLM call budget: ``max(cap, sections + tables + 50)``."""
    return max(settings.llm_max_calls_per_doc, sections + tables + 50)


def estimate_cost_usd(usage: TokenUsage) -> float:
    """Estimate USD cost from token usage using observed gateway pricing."""
    cached = min(usage.cached_tokens, usage.prompt_tokens)
    billable = max(usage.prompt_tokens - cached, 0)
    cost = (
        billable / 1_000_000 * PRICE_INPUT_PER_M
        + cached / 1_000_000 * PRICE_CACHED_INPUT_PER_M
        + usage.completion_tokens / 1_000_000 * PRICE_OUTPUT_PER_M
    )
    return round(cost, 6)


@dataclass
class EnrichmentBudget:
    """Per-document LLM call budget guard (counts non-cached calls only)."""

    limit: int
    used: int = 0
    cache_hits: int = 0

    @property
    def remaining(self) -> int:
        return max(self.limit - self.used, 0)

    @property
    def exhausted(self) -> bool:
        return self.used >= self.limit

    def raise_limit(self, new_limit: int) -> None:
        """Raise the limit (effective budget may exceed the configured cap)."""
        if new_limit > self.limit:
            self.limit = new_limit

    def set_limit(self, new_limit: int) -> None:
        """Set the exact limit once the effective budget is known."""
        self.limit = max(0, new_limit)


class SectionMetadataUpdate(_Model):
    """Accepted enrichment metadata applied to a section's chunks."""

    context_header: str
    applicability: Applicability = Field(default_factory=Applicability)
    confidence: float = Field(ge=0.0, le=1.0)
    model: str
    prompt_version: str = "section_enricher_v1"


def select_uncertain_tables(manifests: Sequence[TableManifest]) -> list[TableManifest]:
    """Tables sent to ``table_classifier_v1``: no confident heuristic guess."""
    uncertain: list[TableManifest] = []
    for manifest in manifests:
        if manifest.quality == "degraded" or manifest.classification == "degraded_unreadable":
            continue
        if (
            manifest.classification is None
            or manifest.confidence is None
            or manifest.confidence < UNCERTAIN_TABLE_CONFIDENCE
        ):
            uncertain.append(manifest)
    return uncertain


def should_skip_section_auto(text: str, title: str | None) -> bool:
    """Auto mode skips short/boilerplate sections (full mode enriches them)."""
    if len(text.strip()) < AUTO_MIN_SECTION_CHARS:
        return True
    return bool(title and _BOILERPLATE_TITLE_RE.search(title))


def split_oversized_text(text: str, max_chars: int = MAX_SECTION_ENRICH_CHARS) -> list[str]:
    """Split oversized section text at sub-unit boundaries (hard split fallback)."""
    stripped = text.strip()
    if len(stripped) <= max_chars:
        return [stripped]
    lead, units = split_sub_units(stripped)
    segments = [segment for segment in [lead, *(unit.text for unit in units)] if segment.strip()]
    if len(segments) <= 1:
        return _hard_split(stripped, max_chars)
    parts: list[str] = []
    current = ""
    for segment in segments:
        segment = segment.strip()
        if len(segment) > max_chars:
            if current:
                parts.append(current)
                current = ""
            parts.extend(_hard_split(segment, max_chars))
            continue
        candidate = f"{current}\n{segment}" if current else segment
        if len(candidate) > max_chars and current:
            parts.append(current)
            current = segment
        else:
            current = candidate
    if current:
        parts.append(current)
    return parts or [stripped]


def _hard_split(text: str, max_chars: int) -> list[str]:
    parts: list[str] = []
    remaining = text.strip()
    while len(remaining) > max_chars:
        window = remaining[:max_chars]
        cut = window.rfind("\n")
        if cut < max_chars // 2:
            cut = window.rfind(". ")
        if cut < max_chars // 2:
            cut = max_chars
        else:
            cut += 1
        piece = remaining[:cut].strip()
        if piece:
            parts.append(piece)
        remaining = remaining[cut:].strip()
    if remaining:
        parts.append(remaining)
    return parts


def merge_section_responses(
    responses: Sequence[SectionEnrichmentResponse],
) -> SectionEnrichmentResponse:
    """Merge per-part section enrichments into one unified response."""
    if len(responses) == 1:
        return responses[0]
    context_header = next(
        (response.context_header.strip() for response in responses if response.context_header),
        "",
    )
    applicability = _merge_applicability([response.applicability for response in responses])
    concepts: dict[str, ConceptProposal] = {}
    for response in responses:
        for concept in response.concepts:
            slug = concept_slug(concept.name) or concept.name.strip().casefold()
            aliases = [alias.strip() for alias in concept.aliases if alias.strip()]
            existing = concepts.get(slug)
            if existing is None:
                concepts[slug] = ConceptProposal(
                    name=concept.name.strip(), aliases=list(dict.fromkeys(aliases))
                )
            else:
                existing.aliases = list(dict.fromkeys([*existing.aliases, *aliases]))
    links: list[ImplicitLinkProposal] = []
    seen_links: set[tuple[str, str]] = set()
    for response in responses:
        for link in response.implicit_links:
            key = (link.target_uid, link.evidence_quote.strip().casefold())
            if key in seen_links:
                continue
            seen_links.add(key)
            links.append(link)
    return SectionEnrichmentResponse(
        context_header=context_header,
        applicability=applicability,
        concepts=list(concepts.values()),
        implicit_links=links,
        summary=_join_unique(response.summary for response in responses) or "",
        mapping_explanation=_join_unique(
            response.mapping_explanation or "" for response in responses
        ),
        evidence_quotes=_unique_quotes(
            quote for response in responses for quote in response.evidence_quotes
        ),
        confidence=min(response.confidence for response in responses),
    )


def _merge_applicability(proposals: Sequence[ApplicabilityProposal]) -> ApplicabilityProposal:
    categories: list[TaxpayerCategory] = []
    seen_categories: set[str] = set()
    conditions: list[str] = []
    seen_conditions: set[str] = set()
    regimes: set[Regime] = set()
    for proposal in proposals:
        for category in proposal.taxpayer_categories:
            if category not in seen_categories:
                seen_categories.add(category)
                categories.append(category)
        if proposal.regime != "unspecified":
            regimes.add(proposal.regime)
        for condition in proposal.conditions:
            stripped = condition.strip()
            if stripped and stripped not in seen_conditions:
                seen_conditions.add(stripped)
                conditions.append(stripped)
    if not regimes:
        regime: Regime = "unspecified"
    elif len(regimes) > 1 or "both" in regimes:
        regime = "both"
    else:
        regime = next(iter(regimes))
    statute_year = next((p.statute_year for p in proposals if p.statute_year is not None), None)
    assessment_year = next((p.assessment_year for p in proposals if p.assessment_year), None)
    tax_year = next((p.tax_year for p in proposals if p.tax_year), None)
    return ApplicabilityProposal(
        statute_year=statute_year,
        assessment_year=assessment_year,
        tax_year=tax_year,
        taxpayer_categories=categories,
        regime=regime,
        conditions=conditions,
    )


def _join_unique(texts: Iterable[str]) -> str | None:
    seen: set[str] = set()
    parts: list[str] = []
    for text in texts:
        stripped = text.strip()
        if not stripped:
            continue
        key = stripped.casefold()
        if key in seen:
            continue
        seen.add(key)
        parts.append(stripped)
    return " ".join(parts) if parts else None


def _unique_quotes(quotes: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for quote in quotes:
        stripped = quote.strip()
        if not stripped or stripped in seen:
            continue
        seen.add(stripped)
        result.append(stripped)
    return result


def table_uid_key(table_id: str) -> str:
    """Stable UID fragment for a table id (``#/tables/42`` → ``TBL-0042``)."""
    match = _TABLE_ID_DIGITS_RE.search(table_id)
    if match is not None:
        return f"TBL-{int(match.group(1)):04d}"
    slug = slugify(table_id).replace("-", "_")
    return f"TBL-{slug.upper() if slug else 'TABLE'}"


def render_fact_markdown(fact: TableFactProposal) -> str:
    """Render a self-contained table-fact note from structured fields + statement."""
    lines = [fact.statement.strip()]
    bullets: list[str] = []
    if fact.head.strip():
        bullets.append(f"Head: {fact.head.strip()}")
    if fact.applicable_to.strip():
        bullets.append(f"Applicable to: {fact.applicable_to.strip()}")
    if fact.rate and fact.rate.strip():
        bullets.append(f"Rate: {fact.rate.strip()}")
    if fact.threshold and fact.threshold.strip():
        bullets.append(f"Threshold: {fact.threshold.strip()}")
    if fact.due_date and fact.due_date.strip():
        bullets.append(f"Due date: {fact.due_date.strip()}")
    conditions = [condition.strip() for condition in fact.conditions if condition.strip()]
    if conditions:
        bullets.append("Conditions: " + "; ".join(conditions))
    if bullets:
        lines.append("\n".join(f"- {bullet}" for bullet in bullets))
    return "\n\n".join(lines)


def applicability_facets(
    applicability: Applicability,
) -> list[tuple[str, str, dict[str, str]]]:
    """Expand applicability into ``(slug, facet_name, edge_props)`` facets."""
    facets: list[tuple[str, str, dict[str, str]]] = []
    for category in applicability.taxpayer_categories:
        facets.append(
            (
                f"taxpayer-{slugify(category)}",
                f"Taxpayer: {category}",
                {"taxpayer_category": category},
            )
        )
    if applicability.regime in ("old", "new", "both"):
        facets.append(
            (
                f"regime-{applicability.regime}",
                f"Regime: {applicability.regime}",
                {"regime": applicability.regime},
            )
        )
    if applicability.assessment_year:
        facets.append(
            (
                f"assessment-year-{slugify(applicability.assessment_year)}",
                f"Assessment year: {applicability.assessment_year}",
                {"assessment_year": applicability.assessment_year},
            )
        )
    if applicability.tax_year:
        facets.append(
            (
                f"tax-year-{slugify(applicability.tax_year)}",
                f"Tax year: {applicability.tax_year}",
                {"tax_year": applicability.tax_year},
            )
        )
    if applicability.statute_year:
        facets.append(
            (
                f"statute-year-{slugify(applicability.statute_year)}",
                f"Statute year: {applicability.statute_year}",
                {"statute_year": applicability.statute_year},
            )
        )
    return facets


class LearningEnricher:
    """Runs the three learning LLM prompts with validation + audit trails."""

    def __init__(
        self,
        *,
        settings: Settings,
        llm: LLMClient,
        validator: ProposalValidator,
        doc: SourceDocument,
        run_id: str,
        mode: LearnMode,
        budget: EnrichmentBudget,
        cache_preference: bool = True,
        unit_kind: str = "section",
    ) -> None:
        self._settings = settings
        self._llm = llm
        self._validator = validator
        self._doc = doc
        self._unit_kind = unit_kind
        self._statute_code = doc.metadata.statute_code
        self._statute_name = doc.metadata.statute_name or f"{doc.metadata.statute_code} statute"
        self._run_id = run_id
        self._mode = mode
        self._budget = budget
        self._cache_preference = cache_preference
        self._model = settings.llm_model
        self._allowed_statutes = set(_KNOWN_STATUTE_CODES) | {self._statute_code}
        self._block_index = {block.block_id: index for index, block in enumerate(doc.blocks)}
        self._blocks_by_id = {block.block_id: block for block in doc.blocks}

        self.notes: list[MemoryNote] = []
        self.section_metadata: dict[str, SectionMetadataUpdate] = {}
        self.items: list[LearningItem] = []
        self.reviews: list[ReviewItem] = []
        self.rejected: list[str] = []
        self.warnings: list[str] = []
        self.token_usage = TokenUsage()
        self.llm_calls = 0
        self.budget_exhausted = False
        self.llm_error: str | None = None
        self.counts: dict[str, int] = {
            "tables_classified": 0,
            "table_facts": 0,
            "table_links": 0,
            "sections_enriched": 0,
            "sections_skipped": 0,
            "concepts": 0,
            "implicit_links": 0,
            "applies_to_edges": 0,
        }

        self._existing_node_uids: set[str] = set()
        self._existing_edge_ids: set[tuple[str, str, str, str]] = set()
        self._existing_xrefs: set[tuple[str, str]] = set()
        self._extra_nodes: dict[str, GraphNode] = {}
        self._extra_edges: dict[tuple[str, str, str, str], GraphEdge] = {}

    # ------------------------------------------------------------- helpers

    @property
    def stopped(self) -> bool:
        return self.budget_exhausted or self.llm_error is not None

    @property
    def cache_hits(self) -> int:
        return self._budget.cache_hits

    @property
    def extra_nodes(self) -> list[GraphNode]:
        return list(self._extra_nodes.values())

    @property
    def extra_edges(self) -> list[GraphEdge]:
        return list(self._extra_edges.values())

    def seed_graph(self, *, nodes: Sequence[GraphNode], edges: Sequence[GraphEdge]) -> None:
        """Record deterministic nodes/edges so LLM additions never conflict with them."""
        self._existing_node_uids = {node.uid for node in nodes}
        self._existing_edge_ids = {
            (edge.source_uid, edge.target_uid, edge.edge_type, edge.resolved_key())
            for edge in edges
        }
        self._existing_xrefs = {
            (edge.source_uid, edge.target_uid)
            for edge in edges
            if edge.edge_type == "CROSS_REFERENCES"
        }

    def add_node(self, node: GraphNode) -> bool:
        """Add an LLM node unless deterministic content or a prior LLM node owns the UID."""
        if node.uid in self._existing_node_uids:
            return False
        existing = self._extra_nodes.get(node.uid)
        if existing is not None:
            if existing.label == "Concept" and node.label == "Concept":
                aliases = list(existing.properties.get("aliases") or [])
                for alias in node.properties.get("aliases") or []:
                    if alias not in aliases:
                        aliases.append(alias)
                existing.properties["aliases"] = aliases
            return False
        self._extra_nodes[node.uid] = node
        return True

    def add_edge(self, edge: GraphEdge) -> bool:
        """Add an LLM edge; deterministic edges win conflicts."""
        if (
            edge.edge_type == "CROSS_REFERENCES"
            and (
                edge.source_uid,
                edge.target_uid,
            )
            in self._existing_xrefs
        ):
            return False
        identity = (edge.source_uid, edge.target_uid, edge.edge_type, edge.resolved_key())
        if identity in self._existing_edge_ids or identity in self._extra_edges:
            return False
        self._extra_edges[identity] = edge
        if edge.edge_type == "CROSS_REFERENCES":
            self._existing_xrefs.add((edge.source_uid, edge.target_uid))
        return True

    def _record(
        self,
        *,
        status: LearningItemStatus,
        stage: str,
        item_id: str,
        reason: str | None = None,
        evidence: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        body = payload or {}
        self.items.append(
            LearningItem(
                run_id=self._run_id,
                stage=stage,
                item_id=item_id,
                status=status,
                reason=reason,
                evidence=evidence,
                payload=body,
            )
        )
        if status in ("rejected", "review"):
            if status == "rejected":
                self.rejected.append(f"{stage}/{item_id}: {reason or 'rejected'}")
            self.reviews.append(
                ReviewItem(
                    run_id=self._run_id,
                    doc_id=self._doc.doc_id,
                    stage=stage,
                    item_id=item_id,
                    payload=body,
                    reason=reason or status,
                )
            )

    async def _call_llm(self, prompt_name: str, payload: dict[str, Any]) -> LLMResponse | None:
        if self.stopped:
            return None
        if self._budget.exhausted:
            self.budget_exhausted = True
            self.warnings.append(
                f"LLM call budget exhausted ({self._budget.used}/{self._budget.limit} calls); "
                "remaining enrichment skipped — re-run to resume from cache"
            )
            return None
        prompt = get_prompt(prompt_name)
        messages = [
            {"role": "system", "content": prompt.system},
            {
                "role": "user",
                "content": json.dumps(payload, ensure_ascii=False, sort_keys=True),
            },
        ]
        try:
            response = await self._llm.chat(
                messages,
                prompt_version=prompt.version,
                json_mode=True,
                cache=self._cache_preference,
            )
        except LLMError as exc:
            self.llm_error = f"{prompt.name}: {exc}"
            self.warnings.append(f"LLM enrichment stopped ({prompt.name} failed): {exc}")
            return None
        if response.cached:
            self._budget.cache_hits += 1
        else:
            self._budget.used += 1
            self.llm_calls += 1
            usage = response.usage
            self.token_usage = TokenUsage(
                prompt_tokens=self.token_usage.prompt_tokens + usage.prompt_tokens,
                completion_tokens=self.token_usage.completion_tokens + usage.completion_tokens,
                cached_tokens=self.token_usage.cached_tokens + usage.cached_tokens,
                llm_calls=self.token_usage.llm_calls + 1,
            )
        return response

    def _parse_response(
        self,
        response: LLMResponse,
        model_cls: type[ModelT],
        *,
        stage: str,
        item_id: str,
    ) -> ModelT | None:
        content = (response.content or "").strip()
        try:
            raw: Any = json.loads(content)
        except (json.JSONDecodeError, ValueError):
            self._record(
                status="rejected",
                stage=stage,
                item_id=item_id,
                reason="LLM response is not valid JSON",
                payload={"raw_excerpt": content[:500]},
            )
            return None
        if not isinstance(raw, dict):
            self._record(
                status="rejected",
                stage=stage,
                item_id=item_id,
                reason="LLM response is not a JSON object",
                payload={"raw_excerpt": content[:500]},
            )
            return None
        try:
            return model_cls.model_validate(raw)
        except (ValidationError, ValueError, TypeError) as exc:
            message = str(exc).splitlines()[0][:300]
            self._record(
                status="rejected",
                stage=stage,
                item_id=item_id,
                reason=f"schema validation failed: {message}",
                payload={"raw_excerpt": content[:500]},
            )
            return None

    # ------------------------------------------------------ 1. table classifier

    async def classify_tables(self, manifests: Sequence[TableManifest]) -> None:
        """Batch-classify uncertain tables (<= 10 per call), updating manifests."""
        uncertain = select_uncertain_tables(manifests)
        for start in range(0, len(uncertain), TABLE_CLASSIFIER_BATCH_SIZE):
            if self.stopped:
                break
            batch = uncertain[start : start + TABLE_CLASSIFIER_BATCH_SIZE]
            batch_no = start // TABLE_CLASSIFIER_BATCH_SIZE + 1
            payload = {"tables": [self._table_summary(manifest) for manifest in batch]}
            response = await self._call_llm("table_classifier_v1", payload)
            if response is None:
                break
            parsed = self._parse_response(
                response,
                TableClassifierResponse,
                stage="table_classifier",
                item_id=f"batch-{batch_no}",
            )
            if parsed is None:
                continue
            batch_by_id = {manifest.table_id: manifest for manifest in batch}
            seen: set[str] = set()
            for proposal in parsed.tables:
                manifest = batch_by_id.get(proposal.table_id)
                if manifest is None:
                    self._record(
                        status="rejected",
                        stage="table_classifier",
                        item_id=f"batch-{batch_no}-unknown",
                        reason=f"unknown table_id {proposal.table_id!r} in batch",
                        payload=proposal.model_dump(mode="json"),
                    )
                    continue
                if proposal.table_id in seen:
                    self._record(
                        status="rejected",
                        stage="table_classifier",
                        item_id=proposal.table_id,
                        reason="duplicate table_id in classifier response",
                        payload=proposal.model_dump(mode="json"),
                    )
                    continue
                seen.add(proposal.table_id)
                decision = self._validator.validate_table_classification(
                    proposal, table_width=manifest.n_cols
                )
                if not decision.ok:
                    self._record(
                        status="rejected",
                        stage="table_classifier",
                        item_id=proposal.table_id,
                        reason=decision.reason,
                        payload=proposal.model_dump(mode="json"),
                    )
                    continue
                if not self._validator.confidence_ok(proposal.confidence):
                    self._record(
                        status="review",
                        stage="table_classifier",
                        item_id=proposal.table_id,
                        reason=(
                            f"low confidence {proposal.confidence:.2f} < "
                            f"{self._validator.min_confidence:.2f}; heuristic kept"
                        ),
                        payload=proposal.model_dump(mode="json"),
                    )
                    continue
                manifest.classification = proposal.classification
                manifest.confidence = proposal.confidence
                roles = proposal.column_roles.assigned()
                if roles:
                    manifest.column_roles = roles
                manifest.direction = proposal.direction
                if proposal.notes:
                    manifest.notes = proposal.notes
                manifest.quality = (
                    "degraded" if proposal.classification == "degraded_unreadable" else "ok"
                )
                self.counts["tables_classified"] += 1
                self._record(
                    status="accepted",
                    stage="table_classifier",
                    item_id=proposal.table_id,
                    payload={
                        "classification": proposal.classification,
                        "confidence": proposal.confidence,
                    },
                )
            for manifest in batch:
                if manifest.table_id not in seen:
                    self._record(
                        status="review",
                        stage="table_classifier",
                        item_id=manifest.table_id,
                        reason="table missing from classifier response; heuristic kept",
                    )

    @staticmethod
    def _table_summary(manifest: TableManifest) -> dict[str, Any]:
        return {
            "table_id": manifest.table_id,
            "page_no": manifest.page_no,
            "heading": (manifest.heading or "")[:300],
            "caption": (manifest.caption or "")[:300],
            "n_rows": manifest.n_rows,
            "n_cols": manifest.n_cols,
            "first_rows": [[cell[:120] for cell in row[:12]] for row in manifest.first_rows[:3]],
            "heuristic_guess": manifest.classification,
            "heuristic_confidence": manifest.confidence,
        }

    # ---------------------------------------------------------- 2. table facts

    async def extract_table_facts(
        self,
        *,
        manifests: Sequence[TableManifest],
        sections: Sequence[SectionSpan],
    ) -> None:
        """Extract table facts for rate/slab and compliance/form tables."""
        section_starts = sorted((span.start_block, span.section_id) for span in sections)
        for manifest in manifests:
            if self.stopped:
                break
            if manifest.quality == "degraded" or manifest.classification not in (
                "rate_or_slab_table",
                "compliance_or_form_table",
            ):
                continue
            block = self._blocks_by_id.get(manifest.table_id)
            if block is None or block.table is None or not block.table.grid:
                continue
            grid = block.table.grid
            table_text = "\n".join(
                [
                    "\n".join(" ".join(row) for row in grid),
                    "\n".join(" | ".join(row) for row in grid),
                ]
            )
            numeric_parts = [cell for row in grid for cell in row]
            if manifest.heading:
                numeric_parts.append(manifest.heading)
            if manifest.caption:
                numeric_parts.append(manifest.caption)
            numeric_text = " ".join(numeric_parts)
            section_id = self._section_for_block(
                section_starts, self._block_index[manifest.table_id]
            )
            row_chunks = _table_row_chunks(manifest, grid)
            proposal_index = 0
            accepted_index = 0
            for part_index, rows in enumerate(row_chunks):
                if self.stopped:
                    break
                payload = {
                    "table_id": manifest.table_id,
                    "page_no": manifest.page_no,
                    "heading": (manifest.heading or "")[:300],
                    "caption": (manifest.caption or "")[:300],
                    "classification": manifest.classification,
                    "column_roles": manifest.column_roles,
                    "part": f"{part_index + 1}/{len(row_chunks)}",
                    "rows": [
                        {
                            "row": row_index,
                            "cells": [cell[:300] for cell in row],
                        }
                        for row_index, row in enumerate(rows)
                    ],
                }
                response = await self._call_llm("table_facts_v1", payload)
                if response is None:
                    break
                parsed = self._parse_response(
                    response,
                    TableFactsResponse,
                    stage="table_facts",
                    item_id=f"{manifest.table_id}-part-{part_index + 1}",
                )
                if parsed is None:
                    continue
                for fact in parsed.facts:
                    proposal_index += 1
                    item_id = f"{manifest.table_id}-fact-{proposal_index}"
                    decision = self._validator.validate_table_fact(
                        fact, table_text=table_text, numeric_text=numeric_text
                    )
                    if not decision.ok:
                        self._record(
                            status="rejected",
                            stage="table_facts",
                            item_id=item_id,
                            reason=decision.reason,
                            evidence=fact.evidence_quote[:200],
                            payload=fact.model_dump(mode="json"),
                        )
                        continue
                    if not self._validator.confidence_ok(fact.confidence):
                        self._record(
                            status="review",
                            stage="table_facts",
                            item_id=item_id,
                            reason=(
                                f"low confidence {fact.confidence:.2f} < "
                                f"{self._validator.min_confidence:.2f}"
                            ),
                            evidence=fact.evidence_quote[:200],
                            payload=fact.model_dump(mode="json"),
                        )
                        continue
                    accepted_index += 1
                    self._accept_table_fact(
                        manifest=manifest,
                        fact=fact,
                        fact_number=accepted_index,
                        item_id=item_id,
                        table_text=table_text,
                        section_id=section_id,
                    )

    def _accept_table_fact(
        self,
        *,
        manifest: TableManifest,
        fact: TableFactProposal,
        fact_number: int,
        item_id: str,
        table_text: str,
        section_id: str | None,
    ) -> None:
        evidence_source = f"table:{manifest.table_id}"
        applicability = applicability_from_proposal(fact.applicability)
        fact_uid = make_uid(
            self._statute_code,
            "MEM",
            f"{table_uid_key(manifest.table_id)}-fact-{fact_number:02d}",
        )
        unit_type = "RULE" if self._unit_kind == "rule" else "SEC"
        section_uid = make_uid(self._statute_code, unit_type, section_id) if section_id else None
        note = MemoryNote(
            uid=fact_uid,
            kind="table_fact",
            statute_code=self._statute_code,
            title=fact.title.strip(),
            markdown_content=render_fact_markdown(fact),
            source_uids=[section_uid] if section_uid else [],
            doc_id=self._doc.doc_id,
            page_no=manifest.page_no,
            section_number=section_id,
            applicability=applicability,
            method="llm",
            confidence=fact.confidence,
            model=self._model,
            prompt_version="table_facts_v1",
            learn_run_id=self._run_id,
            evidence_quotes=[fact.evidence_quote],
        )
        self.notes.append(note)
        target_uid = section_uid or statute_uid(self._statute_code)
        self._add_note_graph(
            note,
            target_uid=target_uid,
            prompt_version="table_facts_v1",
            evidence_quote=fact.evidence_quote,
            evidence_source=evidence_source,
        )
        self._add_applicability(
            fact_uid,
            applicability,
            evidence=fact.evidence_quote,
            evidence_source=evidence_source,
            prompt_version="table_facts_v1",
            confidence=fact.confidence,
        )
        self.counts["table_facts"] += 1
        for link_index, link in enumerate(fact.links, start=1):
            link_item_id = f"{item_id}-link-{link_index}"
            decision = self._validator.validate_table_link(link, table_text=table_text)
            if not decision.ok:
                self._record(
                    status="rejected",
                    stage="table_facts",
                    item_id=link_item_id,
                    reason=decision.reason,
                    evidence=link.evidence_quote[:200],
                    payload=link.model_dump(mode="json"),
                )
                continue
            self._accept_table_link(
                fact=fact,
                link_identifier=link.identifier,
                link_kind=link.kind,
                link_title=link.title,
                rule_identifier=link.rule_identifier,
                evidence_quote=link.evidence_quote,
                evidence_source=evidence_source,
                note_uid=fact_uid,
            )
        self._record(
            status="accepted",
            stage="table_facts",
            item_id=item_id,
            evidence=fact.evidence_quote[:200],
            payload={
                "uid": fact_uid,
                "title": fact.title,
                "confidence": fact.confidence,
                "links": len(fact.links),
            },
        )

    def _accept_table_link(
        self,
        *,
        fact: TableFactProposal,
        link_identifier: str,
        link_kind: str,
        link_title: str | None,
        rule_identifier: str | None,
        evidence_quote: str,
        evidence_source: str,
        note_uid: str,
    ) -> None:
        identifier = normalize_reference_identifier(link_identifier)
        if identifier is None:  # pragma: no cover - already validated
            return
        common_props: dict[str, Any] = {
            "method": "llm",
            "model": self._model,
            "prompt_version": "table_facts_v1",
            "learn_run_id": self._run_id,
            "source_doc_id": self._doc.doc_id,
            "confidence": fact.confidence,
        }
        if link_kind == "rule":
            rule_uid = make_uid("ITR_2026", "RULE", identifier)
            self.add_node(
                self._stub_node(
                    rule_uid,
                    prompt_version="table_facts_v1",
                    confidence=fact.confidence,
                    title=link_title,
                )
            )
            self.add_edge(
                GraphEdge(
                    source_uid=note_uid,
                    target_uid=rule_uid,
                    edge_type="SUMMARIZES",
                    key=f"summarizes:{rule_uid}",
                    properties={
                        **common_props,
                        "kind": "table_fact",
                        "evidence": evidence_quote,
                        "evidence_source": evidence_source,
                    },
                )
            )
        else:
            form_uid = make_uid("ITR_2026", "FORM", identifier)
            self.add_node(
                self._stub_node(
                    form_uid,
                    prompt_version="table_facts_v1",
                    confidence=fact.confidence,
                    title=link_title,
                )
            )
            self.add_edge(
                GraphEdge(
                    source_uid=note_uid,
                    target_uid=form_uid,
                    edge_type="SUMMARIZES",
                    key=f"summarizes:{form_uid}",
                    properties={
                        **common_props,
                        "kind": "table_fact",
                        "evidence": evidence_quote,
                        "evidence_source": evidence_source,
                    },
                )
            )
            if rule_identifier and rule_identifier.strip():
                rule_id = normalize_reference_identifier(rule_identifier)
                if rule_id is not None:
                    rule_uid = make_uid("ITR_2026", "RULE", rule_id)
                    self.add_node(
                        self._stub_node(
                            rule_uid,
                            prompt_version="table_facts_v1",
                            confidence=fact.confidence,
                        )
                    )
                    self.add_edge(
                        GraphEdge(
                            source_uid=rule_uid,
                            target_uid=form_uid,
                            edge_type="PRESCRIBES",
                            properties={
                                **common_props,
                                "reference_text": link_title or f"Form {identifier}",
                                "due_date": fact.due_date,
                                "threshold": fact.threshold,
                                "evidence": evidence_quote,
                                "evidence_source": evidence_source,
                            },
                        )
                    )
        self.counts["table_links"] += 1

    # ----------------------------------------------------- 3. section enricher

    async def enrich_sections(
        self,
        *,
        sections: Sequence[SectionSpan],
        section_texts: dict[str, str],
        mappings: Sequence[SectionMapping],
        chapter_titles: dict[str, str],
        chapter_for_section: dict[str, str | None],
        limit_sections: int | None = None,
    ) -> None:
        """Run unified ``section_enricher_v1`` calls (cached; split/merged if huge)."""
        mapping_by_id = {mapping.new_section_id: mapping for mapping in mappings}
        item_prefix = "RULE" if self._unit_kind == "rule" else "SEC"
        processed = 0
        for span in sections:
            if self.stopped:
                break
            text = section_texts.get(span.section_id)
            if not text or not text.strip():
                continue
            unit_type = "RULE" if self._unit_kind == "rule" else "SEC"
            section_uid = make_uid(self._statute_code, unit_type, span.section_id)
            mapping = mapping_by_id.get(span.section_id)
            title = (mapping.title if mapping and mapping.title else None) or span.title
            if self._mode == "auto" and should_skip_section_auto(text, title):
                self.counts["sections_skipped"] += 1
                continue
            if limit_sections is not None and processed >= limit_sections:
                self.warnings.append(f"section enrichment limited to {limit_sections} section(s)")
                break
            processed += 1
            parts = split_oversized_text(text, MAX_SECTION_ENRICH_CHARS)
            valid_parts: list[SectionEnrichmentResponse] = []
            chapter_title = ""
            chapter_uid = chapter_for_section.get(span.section_id)
            if chapter_uid:
                chapter_title = chapter_titles.get(chapter_uid.rsplit(":", 1)[-1], "")
            for part_index, part_text in enumerate(parts):
                if self.stopped:
                    break
                payload = self._section_payload(
                    span=span,
                    title=title,
                    mapping=mapping,
                    chapter_title=chapter_title,
                    part_index=part_index,
                    part_count=len(parts),
                    part_text=part_text,
                )
                response = await self._call_llm("section_enricher_v1", payload)
                if response is None:
                    break
                parsed = self._parse_response(
                    response,
                    SectionEnrichmentResponse,
                    stage="section_enricher",
                    item_id=f"{item_prefix}-{span.section_id}-part-{part_index + 1}",
                )
                if parsed is None:
                    continue
                decision = self._validator.validate_section_enrichment(
                    parsed, section_text=part_text
                )
                if not decision.ok:
                    self._record(
                        status="rejected",
                        stage="section_enricher",
                        item_id=f"{item_prefix}-{span.section_id}-part-{part_index + 1}",
                        reason=decision.reason,
                        payload=parsed.model_dump(mode="json"),
                    )
                    continue
                valid_parts.append(parsed)
            if not valid_parts:
                continue
            if self.stopped and len(valid_parts) < len(parts):
                # Partial section responses are kept in the LLM cache for resume.
                continue
            proposal = merge_section_responses(valid_parts)
            decision = self._validator.validate_section_enrichment(proposal, section_text=text)
            if not decision.ok:
                self._record(
                    status="rejected",
                    stage="section_enricher",
                    item_id=f"{item_prefix}-{span.section_id}",
                    reason=decision.reason,
                    payload=proposal.model_dump(mode="json"),
                )
                continue
            if not self._validator.confidence_ok(proposal.confidence):
                self._record(
                    status="review",
                    stage="section_enricher",
                    item_id=f"{item_prefix}-{span.section_id}",
                    reason=(
                        f"low confidence {proposal.confidence:.2f} < "
                        f"{self._validator.min_confidence:.2f}"
                    ),
                    evidence=proposal.evidence_quotes[0][:200]
                    if proposal.evidence_quotes
                    else None,
                    payload=proposal.model_dump(mode="json"),
                )
                continue
            self._accept_section_enrichment(
                span=span,
                section_uid=section_uid,
                title=title,
                proposal=proposal,
                mapping=mapping,
                text=text,
            )

    def _section_payload(
        self,
        *,
        span: SectionSpan,
        title: str,
        mapping: SectionMapping | None,
        chapter_title: str,
        part_index: int,
        part_count: int,
        part_text: str,
    ) -> dict[str, Any]:
        mapping_info: dict[str, Any] | None = None
        if mapping is not None:
            mapping_info = {
                "mapping_type": mapping.mapping_type,
                "old_sections": [{"section": ref.base, "raw": ref.raw} for ref in mapping.old_refs],
                "remarks": mapping.remarks,
            }
        return {
            "statute_code": self._statute_code,
            "statute_name": self._statute_name,
            "unit_kind": self._unit_kind,
            "section_number": span.section_id,
            "title": title,
            "chapter": chapter_title,
            "page_no": span.page_no,
            "mapping": mapping_info,
            "part": f"{part_index + 1}/{part_count}",
            "available_statute_codes": sorted(self._allowed_statutes),
            "section_text": part_text,
        }

    def _accept_section_enrichment(
        self,
        *,
        span: SectionSpan,
        section_uid: str,
        title: str,
        proposal: SectionEnrichmentResponse,
        mapping: SectionMapping | None,
        text: str,
    ) -> None:
        section_id = span.section_id
        unit_label = "Rule" if self._unit_kind == "rule" else "Section"
        unit_prefix = "RULE" if self._unit_kind == "rule" else "SEC"
        applicability = applicability_from_proposal(proposal.applicability)
        evidence = proposal.evidence_quotes[0]
        self.section_metadata[section_id] = SectionMetadataUpdate(
            context_header=proposal.context_header.strip(),
            applicability=applicability,
            confidence=proposal.confidence,
            model=self._model,
        )
        summary = proposal.summary.strip()
        if summary:
            summary_title = f"Summary of {unit_label} {section_id}"
            if title:
                summary_title = f"{summary_title} — {title}"
            note = MemoryNote(
                uid=make_uid(self._statute_code, "MEM", f"{unit_prefix}-{section_id}-summary"),
                kind="summary",
                statute_code=self._statute_code,
                title=summary_title,
                markdown_content=summary,
                source_uids=[section_uid],
                doc_id=self._doc.doc_id,
                page_no=span.page_no,
                section_number=section_id,
                applicability=applicability,
                method="llm",
                confidence=proposal.confidence,
                model=self._model,
                prompt_version="section_enricher_v1",
                learn_run_id=self._run_id,
                evidence_quotes=list(proposal.evidence_quotes),
            )
            self.notes.append(note)
            self._add_note_graph(
                note,
                target_uid=section_uid,
                prompt_version="section_enricher_v1",
                evidence_quote=evidence,
                evidence_source=section_uid,
            )
            self._add_applicability(
                note.uid,
                applicability,
                evidence=evidence,
                evidence_source=section_uid,
                prompt_version="section_enricher_v1",
                confidence=proposal.confidence,
            )
        mapping_explanation = (proposal.mapping_explanation or "").strip()
        if mapping_explanation:
            if mapping is not None:
                mapping_note = MemoryNote(
                    uid=make_uid(self._statute_code, "MEM", f"SEC-{section_id}-mapping"),
                    kind="mapping_explanation",
                    statute_code=self._statute_code,
                    title=f"Mapping of Section {section_id} to prior law",
                    markdown_content=mapping_explanation,
                    source_uids=[section_uid],
                    doc_id=self._doc.doc_id,
                    page_no=span.page_no,
                    section_number=section_id,
                    applicability=applicability,
                    method="llm",
                    confidence=proposal.confidence,
                    model=self._model,
                    prompt_version="section_enricher_v1",
                    learn_run_id=self._run_id,
                    evidence_quotes=list(proposal.evidence_quotes),
                )
                self.notes.append(mapping_note)
                self._add_note_graph(
                    mapping_note,
                    target_uid=section_uid,
                    prompt_version="section_enricher_v1",
                    evidence_quote=evidence,
                    evidence_source=section_uid,
                )
                self._add_applicability(
                    mapping_note.uid,
                    applicability,
                    evidence=evidence,
                    evidence_source=section_uid,
                    prompt_version="section_enricher_v1",
                    confidence=proposal.confidence,
                )
            else:
                self.warnings.append(
                    f"section {section_id}: mapping_explanation ignored (section has no mapping)"
                )
        self._add_applicability(
            section_uid,
            applicability,
            evidence=evidence,
            evidence_source=section_uid,
            prompt_version="section_enricher_v1",
            confidence=proposal.confidence,
        )

        concepts = proposal.concepts[:MAX_CONCEPTS_PER_SECTION]
        if len(proposal.concepts) > MAX_CONCEPTS_PER_SECTION:
            self._record(
                status="rejected",
                stage="section_enricher",
                item_id=f"SEC-{section_id}-concept-overflow",
                reason=(
                    f"{len(proposal.concepts)} concepts proposed; "
                    f"capped at {MAX_CONCEPTS_PER_SECTION}"
                ),
            )
        for concept in concepts:
            slug = concept_slug(concept.name)
            if slug is None:
                self._record(
                    status="rejected",
                    stage="section_enricher",
                    item_id=f"SEC-{section_id}-concept",
                    reason=f"unusable concept name {concept.name!r}",
                )
                continue
            concept_node_uid = concept_uid(slug)
            aliases = list(
                dict.fromkeys(alias.strip() for alias in concept.aliases if alias.strip())
            )
            self.add_node(
                GraphNode(
                    uid=concept_node_uid,
                    label="Concept",
                    properties={
                        "name": concept.name.strip(),
                        "slug": slug,
                        "aliases": aliases,
                        "facet": False,
                        "method": "llm",
                        "confidence": proposal.confidence,
                        "model": self._model,
                        "prompt_version": "section_enricher_v1",
                        "learn_run_id": self._run_id,
                        "source_doc_id": self._doc.doc_id,
                    },
                )
            )
            added = self.add_edge(
                GraphEdge(
                    source_uid=section_uid,
                    target_uid=concept_node_uid,
                    edge_type="TAGGED_WITH",
                    key=f"concept:{slug}",
                    properties={
                        "confidence": proposal.confidence,
                        "evidence": evidence,
                        "evidence_source": section_uid,
                        "method": "llm",
                        "model": self._model,
                        "prompt_version": "section_enricher_v1",
                        "learn_run_id": self._run_id,
                        "source_doc_id": self._doc.doc_id,
                    },
                )
            )
            if added:
                self.counts["concepts"] += 1

        links = proposal.implicit_links[:MAX_IMPLICIT_LINKS_PER_SECTION]
        if len(proposal.implicit_links) > MAX_IMPLICIT_LINKS_PER_SECTION:
            self._record(
                status="rejected",
                stage="section_enricher",
                item_id=f"SEC-{section_id}-link-overflow",
                reason=(
                    f"{len(proposal.implicit_links)} implicit links proposed; "
                    f"capped at {MAX_IMPLICIT_LINKS_PER_SECTION}"
                ),
            )
        for index, link in enumerate(links, start=1):
            link_item_id = f"SEC-{section_id}-link-{index}"
            decision = self._validator.validate_implicit_link(
                link,
                section_text=text,
                source_uid=section_uid,
                allowed_statutes=self._allowed_statutes,
            )
            if not decision.ok:
                self._record(
                    status="rejected",
                    stage="section_enricher",
                    item_id=link_item_id,
                    reason=decision.reason,
                    evidence=link.evidence_quote[:200],
                    payload=link.model_dump(mode="json"),
                )
                continue
            if not self._validator.confidence_ok(link.confidence):
                self._record(
                    status="review",
                    stage="section_enricher",
                    item_id=link_item_id,
                    reason=(
                        f"low confidence {link.confidence:.2f} < "
                        f"{self._validator.min_confidence:.2f}"
                    ),
                    evidence=link.evidence_quote[:200],
                    payload=link.model_dump(mode="json"),
                )
                continue
            if (section_uid, link.target_uid) in self._existing_xrefs:
                continue
            parsed = parse_uid(link.target_uid)
            if parsed is None:  # pragma: no cover - validator guarantees parseable
                continue
            target_kind = LINK_KINDS[parsed[1]]
            self.add_node(
                self._stub_node(
                    link.target_uid,
                    prompt_version="section_enricher_v1",
                    confidence=link.confidence,
                )
            )
            added = self.add_edge(
                GraphEdge(
                    source_uid=section_uid,
                    target_uid=link.target_uid,
                    edge_type="CROSS_REFERENCES",
                    key=f"implicit:{link.target_uid}",
                    properties={
                        "reference_text": link.reference_text.strip(),
                        "target_kind": target_kind,
                        "implicit": True,
                        "source_page": span.page_no,
                        "evidence": link.evidence_quote,
                        "evidence_source": section_uid,
                        "confidence": link.confidence,
                        "method": "llm",
                        "model": self._model,
                        "prompt_version": "section_enricher_v1",
                        "learn_run_id": self._run_id,
                        "source_doc_id": self._doc.doc_id,
                    },
                )
            )
            if added:
                self.counts["implicit_links"] += 1
        self.counts["sections_enriched"] += 1
        self._record(
            status="accepted",
            stage="section_enricher",
            item_id=f"SEC-{section_id}",
            evidence=evidence[:200],
            payload={
                "confidence": proposal.confidence,
                "concepts": len(concepts),
                "implicit_links": len(proposal.implicit_links),
                "mapped": mapping is not None,
            },
        )

    # ------------------------------------------------------------ graph helpers

    def _add_note_graph(
        self,
        note: MemoryNote,
        *,
        target_uid: str,
        prompt_version: str,
        evidence_quote: str,
        evidence_source: str,
    ) -> None:
        self.add_node(
            GraphNode(
                uid=note.uid,
                label="MemoryNote",
                properties={
                    "kind": note.kind,
                    "title": note.title,
                    "statute_code": note.statute_code,
                    "section_number": note.section_number,
                    "source_uids": list(note.source_uids),
                    "method": note.method,
                    "confidence": note.confidence,
                    "model": note.model,
                    "prompt_version": note.prompt_version,
                    "learn_run_id": self._run_id,
                    "source_doc_id": self._doc.doc_id,
                    "source_page": note.page_no,
                    "evidence": evidence_quote,
                },
            )
        )
        self.add_edge(
            GraphEdge(
                source_uid=note.uid,
                target_uid=target_uid,
                edge_type="SUMMARIZES",
                key=f"summarizes:{target_uid}",
                properties={
                    "kind": note.kind,
                    "method": "llm",
                    "model": self._model,
                    "prompt_version": prompt_version,
                    "confidence": note.confidence,
                    "learn_run_id": self._run_id,
                    "source_doc_id": self._doc.doc_id,
                    "evidence": evidence_quote,
                    "evidence_source": evidence_source,
                },
            )
        )

    def _add_applicability(
        self,
        source_uid: str,
        applicability: Applicability,
        *,
        evidence: str,
        evidence_source: str,
        prompt_version: str,
        confidence: float,
    ) -> None:
        for slug, facet_name, facet_props in applicability_facets(applicability):
            facet_uid = concept_uid(slug)
            self.add_node(
                GraphNode(
                    uid=facet_uid,
                    label="Concept",
                    properties={
                        "name": facet_name,
                        "slug": slug,
                        "aliases": [],
                        "facet": True,
                        "method": "llm",
                        "confidence": confidence,
                        "model": self._model,
                        "prompt_version": prompt_version,
                        "learn_run_id": self._run_id,
                        "source_doc_id": self._doc.doc_id,
                    },
                )
            )
            added = self.add_edge(
                GraphEdge(
                    source_uid=source_uid,
                    target_uid=facet_uid,
                    edge_type="APPLIES_TO",
                    key=f"applies:{slug}",
                    properties={
                        "method": "llm",
                        "model": self._model,
                        "prompt_version": prompt_version,
                        "confidence": confidence,
                        "learn_run_id": self._run_id,
                        "source_doc_id": self._doc.doc_id,
                        "evidence": evidence,
                        "evidence_source": evidence_source,
                        **facet_props,
                    },
                )
            )
            if added:
                self.counts["applies_to_edges"] += 1

    def _stub_node(
        self,
        uid: str,
        *,
        prompt_version: str,
        confidence: float | None,
        title: str | None = None,
    ) -> GraphNode:
        parsed = parse_uid(uid)
        if parsed is None:  # pragma: no cover - callers validate UIDs first
            raise ValueError(f"cannot create stub for malformed UID {uid!r}")
        statute, kind, normalized = parsed
        properties: dict[str, Any] = {
            "method": "llm",
            "learn_run_id": self._run_id,
            "source_doc_id": self._doc.doc_id,
            "stub": True,
            "has_full_text": False,
            "statute_code": statute,
            "model": self._model,
            "prompt_version": prompt_version,
        }
        if confidence is not None:
            properties["confidence"] = confidence
        if title:
            properties["title"] = title
        if kind == "SEC":
            properties["section_number"] = normalized
        elif kind == "RULE":
            properties["rule_no"] = normalized
        elif kind == "FORM":
            properties["form_no"] = normalized
        elif kind == "SCH":
            properties["roman"] = normalized
        elif kind == "PROV":
            properties["kind"] = "proviso"
        elif kind == "EXPL":
            properties["kind"] = "explanation"
        elif kind == "SUB":
            properties["kind"] = "sub_section"
        return GraphNode(uid=uid, label=_STUB_LABELS.get(kind, "Section"), properties=properties)

    @staticmethod
    def _section_for_block(
        section_starts: Sequence[tuple[int, str]], block_index: int
    ) -> str | None:
        found: str | None = None
        for start, section_id in section_starts:
            if start <= block_index:
                found = section_id
            else:
                break
        return found


def _table_row_chunks(manifest: TableManifest, grid: list[list[str]]) -> list[list[list[str]]]:
    if len(grid) <= MAX_TABLE_FACT_ROWS:
        return [grid]
    header_count = min(len(manifest.header_rows), len(grid))
    headers = grid[:header_count]
    body = grid[header_count:]
    capacity = max(1, MAX_TABLE_FACT_ROWS - header_count)
    chunks = [
        [*headers, *body[start : start + capacity]] for start in range(0, len(body), capacity)
    ]
    return chunks or [grid]
