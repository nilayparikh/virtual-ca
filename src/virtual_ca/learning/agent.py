"""Learning Agent: bundle → validated LTM commit (graph + FTS + vectors).

Deterministic pipeline (fingerprint/registry skip, table manifests, mapping
table state machine, expected-sequence segmentation, hierarchy extraction,
deterministic graph, chunk drafts, validation) combined with:

- the three unified LLM prompts (``table_classifier_v1`` batched,
  ``table_facts_v1``, ``section_enricher_v1``) for ``auto``/``full`` modes,
- the proposal validation gate (schema/UID/evidence/numeric/confidence),
- review-queue logging for rejected/low-confidence proposals,
- contextualized embedding batches + Chroma vector commit,
- per-document call budget (``effective = max(cap, sections + tables + 50)``),
- signature-based incremental skip (unchanged hash + same mode/model/prompts
  ⇒ 0 LLM calls) and reconciliation when a re-learn is required.
"""

from __future__ import annotations

import logging
import uuid
from pathlib import Path

from pydantic import Field

from virtual_ca.clients.embeddings import EmbeddingsClient
from virtual_ca.clients.llm import LLMClient
from virtual_ca.config import Settings
from virtual_ca.documents.loader import BundleLoadError, SourceBundleLoader
from virtual_ca.documents.mapping_tables import parse_mapping_tables
from virtual_ca.documents.normalize import make_uid
from virtual_ca.documents.segmentation import (
    ChapterSpan,
    FormSpan,
    SectionSpan,
    SubUnit,
    detect_chapters,
    detect_forms,
    detect_schedules,
    first_rule_region_boundary,
    segment_bare_units,
    segment_rule_units,
    segment_sections,
    span_text,
    split_sub_units,
    stitch_chapter_titles,
)
from virtual_ca.documents.tables import build_manifests
from virtual_ca.learning.chunks import build_chunks, render_table_markdown
from virtual_ca.learning.committer import MemoryCommitter
from virtual_ca.learning.enrichment import (
    EnrichmentBudget,
    LearningEnricher,
    effective_budget_limit,
    estimate_cost_usd,
)
from virtual_ca.learning.extractors import build_deterministic_graph
from virtual_ca.learning.validator import ProposalValidator, validate_deterministic_commit
from virtual_ca.models import (
    Applicability,
    ChunkMetadata,
    DocumentRecord,
    LearningItem,
    LearningRun,
    LearningRunStatus,
    LearnMode,
    ReviewItem,
    SourceDocument,
    TableManifest,
    TokenUsage,
    _Model,
)
from virtual_ca.prompts import learning_prompts_version
from virtual_ca.storage.factory import Storage

logger = logging.getLogger(__name__)


class LearningReport(_Model):
    """Outcome of one learning run (or of an unchanged-bundle skip)."""

    run_id: str = ""
    doc_id: str = ""
    status: str = (
        "completed"  # completed | partial | budget_exhausted | unchanged | failed | dry_run
    )
    counts: dict[str, int] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    rejected: list[str] = Field(default_factory=list)
    error: str | None = None
    model: str | None = None
    prompt_version: str | None = None
    token_usage: TokenUsage = Field(default_factory=TokenUsage)
    estimated_cost_usd: float = 0.0
    llm_calls: int = 0
    llm_cache_hits: int = 0
    budget_limit: int | None = None
    budget_used: int = 0
    review_queued: int = 0


class LearningAgent:
    """Learning agent orchestrating deterministic extraction + LLM enrichment."""

    def __init__(
        self,
        storage: Storage,
        *,
        settings: Settings | None = None,
        llm: LLMClient | None = None,
        embeddings: EmbeddingsClient | None = None,
    ) -> None:
        self._storage = storage
        self._settings = settings if settings is not None else Settings()
        self._llm = llm
        self._embeddings = embeddings
        self._committer = MemoryCommitter(storage.graph, storage.fts, storage.vector)

    async def learn_document(
        self,
        doc: SourceDocument,
        *,
        run_id: str | None = None,
        mode: LearnMode = "off",
        force: bool = False,
        dry_run: bool = False,
        limit_sections: int | None = None,
    ) -> LearningReport:
        """Learn one loaded document (deterministic + optional validated LLM enrichment)."""
        warnings: list[str] = []
        effective_mode: LearnMode = mode
        if mode in ("auto", "full") and not self._settings.llm_enabled:
            warnings.append("LLM is disabled (LLM_ENABLED=false); running deterministic-only")
            effective_mode = "off"

        target_model = self._settings.llm_model if effective_mode != "off" else None
        target_prompt_version = learning_prompts_version() if effective_mode != "off" else None

        registry = self._storage.registry
        existing = registry.get(doc.doc_id) or registry.get_by_sha256(doc.sha256)
        if existing is not None and not force:
            prev_run = (
                self._storage.ledger.get_run(existing.learn_run_id)
                if existing.learn_run_id
                else None
            )
            if prev_run is None:
                prev_signature: tuple[str, str | None, str | None] = ("off", None, None)
                prev_completed = True
            else:
                prev_signature = (prev_run.mode, prev_run.model, prev_run.prompt_version)
                prev_completed = prev_run.status == "completed"
            target_signature = (effective_mode, target_model, target_prompt_version)
            if prev_completed and prev_signature == target_signature:
                return LearningReport(
                    run_id=existing.learn_run_id or "",
                    doc_id=doc.doc_id,
                    status="unchanged",
                    counts={},
                    warnings=[
                        f"document {doc.filename} already learned (SHA-256 {doc.sha256[:12]}...); "
                        "use --force to re-learn"
                    ],
                )
            warnings.append(
                f"re-learning {doc.filename}: previous mode/model/prompt signature differs; "
                "reconciling existing memory"
            )
        reconcile = force or existing is not None

        run = LearningRun(
            run_id=run_id or uuid.uuid4().hex,
            doc_id=doc.doc_id,
            mode=effective_mode,
            model=target_model,
            prompt_version=target_prompt_version,
            status="running",
        )
        if not dry_run:
            self._storage.ledger.create_run(run)

        try:
            report = await self._learn_committed(
                doc,
                run,
                warnings=warnings,
                dry_run=dry_run,
                reconcile=reconcile,
                effective_mode=effective_mode,
                limit_sections=limit_sections,
            )
            if not dry_run:
                ledger_status: LearningRunStatus = "completed"
                if report.status == "partial":
                    ledger_status = "partial"
                elif report.status == "budget_exhausted":
                    ledger_status = "budget_exhausted"
                self._storage.ledger.finish_run(
                    run.run_id,
                    status=ledger_status,
                    counts=report.counts,
                    token_usage=report.token_usage,
                    estimated_cost_usd=report.estimated_cost_usd,
                )
                self._storage.registry.upsert(
                    DocumentRecord(
                        doc_id=doc.doc_id,
                        sha256=doc.sha256,
                        filename=doc.filename,
                        statute_code=doc.metadata.statute_code,
                        effective_date=doc.metadata.effective_from,
                        source_path=doc.source_path,
                        source_format=doc.source_format,
                        metadata=doc.metadata.model_dump(mode="json"),
                        learn_run_id=run.run_id,
                    )
                )
            return report
        except Exception as exc:  # pragma: no cover - safety net for ledger closure
            logger.exception("learning run %s failed", run.run_id)
            if not dry_run:
                self._storage.ledger.finish_run(run.run_id, status="failed", error=str(exc))
            return LearningReport(
                run_id=run.run_id,
                doc_id=doc.doc_id,
                status="failed",
                error=str(exc),
                warnings=warnings,
            )

    async def learn_bundle(
        self,
        path: Path | str,
        *,
        statute_override: str | None = None,
        run_id: str | None = None,
        mode: LearnMode = "off",
        force: bool = False,
        dry_run: bool = False,
        limit_sections: int | None = None,
    ) -> list[LearningReport]:
        """Load a bundle (file or directory) and learn every document in it."""
        bundle_path = Path(path)
        try:
            documents = _load_bundle_documents(bundle_path, statute_override)
        except BundleLoadError as exc:
            raise BundleLoadError(f"cannot load bundle {bundle_path}: {exc}") from exc
        reports: list[LearningReport] = []
        for document in documents:
            reports.append(
                await self.learn_document(
                    document,
                    run_id=run_id,
                    mode=mode,
                    force=force,
                    dry_run=dry_run,
                    limit_sections=limit_sections,
                )
            )
        return reports

    async def _learn_committed(
        self,
        doc: SourceDocument,
        run: LearningRun,
        *,
        warnings: list[str],
        dry_run: bool,
        reconcile: bool,
        effective_mode: LearnMode,
        limit_sections: int | None,
    ) -> LearningReport:
        statute_code = doc.metadata.statute_code
        statute_name = doc.metadata.statute_name or f"{statute_code} statute"
        unit_kind = "rule" if doc.metadata.doc_type == "rules" else "section"

        llm_client: LLMClient | None = None
        embeddings_client: EmbeddingsClient | None = None
        owned_llm = False
        owned_embeddings = False
        try:
            if effective_mode != "off":
                if self._llm is not None:
                    llm_client = self._llm
                else:
                    llm_client = LLMClient(self._settings, cache=self._storage.llm_cache)
                    owned_llm = True
            if not dry_run:
                if self._embeddings is not None:
                    embeddings_client = self._embeddings
                else:
                    embeddings_client = EmbeddingsClient(self._settings)
                    owned_embeddings = True

            manifests = build_manifests(doc)
            validator = ProposalValidator(min_confidence=self._settings.llm_min_confidence)
            enricher: LearningEnricher | None = None
            budget: EnrichmentBudget | None = None
            if effective_mode != "off" and llm_client is not None:
                # Allow the classification batches before the exact effective
                # budget is known; it is set after segmentation.
                budget = EnrichmentBudget(
                    limit=max(self._settings.llm_max_calls_per_doc, len(manifests) + 50)
                )
                enricher = LearningEnricher(
                    settings=self._settings,
                    llm=llm_client,
                    validator=validator,
                    doc=doc,
                    run_id=run.run_id,
                    mode=effective_mode,
                    budget=budget,
                    cache_preference=effective_mode != "full",
                    unit_kind=unit_kind,
                )
                await enricher.classify_tables(manifests)

            parsed = parse_mapping_tables(doc, manifests)
            warnings.extend(parsed.warnings)
            mappings = parsed.mappings
            forms: list[FormSpan] = []
            schedules = detect_schedules(doc.blocks)
            schedule_boundary = schedules[0].start_block if schedules else None
            if unit_kind == "rule":
                forms = detect_forms(doc.blocks)
                region_end = first_rule_region_boundary(doc.blocks)
                segmentation = segment_rule_units(doc.blocks, region_end_block=region_end)
            elif mappings:
                expected: list[int] | None = sorted({m.new_section_number for m in mappings})
                segmentation = segment_sections(
                    doc.blocks, expected=expected, region_end_block=schedule_boundary
                )
            else:
                # Bare Act without mapping tables: domain profile expectation.
                expected = list(range(1, 537)) if statute_code == "ITA_2025" else None
                segmentation = segment_bare_units(
                    doc.blocks, expected=expected, region_end_block=schedule_boundary
                )
            warnings.extend(segmentation.warnings)

            chapters = stitch_chapter_titles(doc.blocks, detect_chapters(doc.blocks))

            section_texts: dict[str, str] = {}
            lead_by_section: dict[str, str] = {}
            sub_units_by_section: dict[str, list[SubUnit]] = {}
            for span in segmentation.sections:
                text = span_text(
                    doc.blocks,
                    start_block=span.start_block,
                    start_offset=span.start_offset,
                    end_block=span.end_block,
                    end_offset=span.end_offset,
                )
                if not text.strip():
                    warnings.append(f"section {span.section_id}: empty span text")
                    continue
                section_texts[span.section_id] = text
                lead, units = split_sub_units(text)
                lead_by_section[span.section_id] = lead
                sub_units_by_section[span.section_id] = units

            chapter_for_section = {
                span.section_id: _chapter_uid_for(chapters, span.start_block, statute_code)
                for span in segmentation.sections
            }

            graph = build_deterministic_graph(
                doc_id=doc.doc_id,
                statute_code=statute_code,
                statute_name=statute_name,
                statute_year=doc.metadata.year,
                status=doc.metadata.status,
                mapping_direction=doc.metadata.mapping_direction,
                mappings=mappings,
                chapter_titles=parsed.chapter_titles,
                sections=segmentation.sections,
                section_texts=section_texts,
                sub_units_by_section=sub_units_by_section,
                chapters=chapters,
                schedules=schedules,
                blocks=doc.blocks,
                run_id=run.run_id,
                unit_kind=unit_kind,
                forms=forms,
            )
            warnings.extend(graph.warnings)

            table_attachments = self._table_attachments(
                doc, parsed.manifests, segmentation.sections, warnings
            )
            form_texts: dict[str, str] = {}
            form_attachments: dict[str, str] = {}
            if forms:
                for form in forms:
                    form_texts[form.form_no] = span_text(
                        doc.blocks,
                        start_block=form.start_block,
                        start_offset=form.start_offset,
                        end_block=form.end_block,
                        end_offset=form.end_offset,
                    )
                form_attachments = self._form_table_attachments(doc, forms, warnings)
            chunks, chunk_warnings = build_chunks(
                doc=doc,
                statute_name=statute_name,
                sections=segmentation.sections,
                section_texts=section_texts,
                lead_by_section=lead_by_section,
                sub_units_by_section=sub_units_by_section,
                chapter_for_section=chapter_for_section,
                schedules=schedules,
                mapping_by_id={m.new_section_id: m for m in mappings},
                table_attachments=table_attachments,
                unit_kind=unit_kind,
                forms=forms,
                form_texts=form_texts,
                form_attachments=form_attachments,
            )
            warnings.extend(chunk_warnings)

            enricher_items: list[LearningItem] = []
            enricher_reviews: list[ReviewItem] = []
            enricher_rejected: list[str] = []
            enrich_counts: dict[str, int] = {}
            extra_nodes = []
            extra_edges = []
            note_chunks = []

            if enricher is not None and budget is not None:
                budget.set_limit(
                    effective_budget_limit(
                        self._settings,
                        sections=len(segmentation.sections),
                        tables=len(parsed.manifests),
                    )
                )
                enricher.seed_graph(nodes=graph.nodes, edges=graph.edges)
                await enricher.extract_table_facts(
                    manifests=parsed.manifests,
                    sections=segmentation.sections,
                )
                await enricher.enrich_sections(
                    sections=segmentation.sections,
                    section_texts=section_texts,
                    mappings=mappings,
                    chapter_titles=parsed.chapter_titles,
                    chapter_for_section=chapter_for_section,
                    limit_sections=limit_sections,
                )
                extra_nodes = enricher.extra_nodes
                extra_edges = enricher.extra_edges
                warnings.extend(enricher.warnings)
                enrich_counts = dict(enricher.counts)
                enricher_items = list(enricher.items)
                enricher_reviews = list(enricher.reviews)
                enricher_rejected = list(enricher.rejected)

                for chunk in chunks:
                    update = enricher.section_metadata.get(chunk.section_number or "")
                    if update is None:
                        continue
                    _apply_applicability(chunk.metadata, update.applicability)
                    if chunk.entity_type == "section":
                        chunk.metadata.context_header = update.context_header
                        chunk.metadata.method = "llm"
                        chunk.metadata.confidence = update.confidence
                        chunk.metadata.model = update.model
                        chunk.metadata.prompt_version = update.prompt_version
                note_chunks = [note.to_chunk() for note in enricher.notes]

            all_nodes = [*graph.nodes, *extra_nodes]
            all_edges = [*graph.edges, *extra_edges]
            all_chunks = [*chunks, *note_chunks]

            evidence_texts = dict(section_texts)
            unit_type = "RULE" if unit_kind == "rule" else "SEC"
            for span in segmentation.sections:
                if span.section_id in section_texts:
                    evidence_texts[make_uid(statute_code, unit_type, span.section_id)] = (
                        section_texts[span.section_id]
                    )
            for block in doc.blocks:
                if block.kind == "table" and block.table is not None:
                    grid = block.table.grid
                    evidence_texts[block.block_id] = "\n".join(
                        f"row {index}: {' | '.join(row)}" for index, row in enumerate(grid)
                    )
                    evidence_texts[f"table:{block.block_id}"] = "\n".join(
                        [
                            "\n".join(" ".join(row) for row in grid),
                            "\n".join(" | ".join(row) for row in grid),
                        ]
                    )
                elif block.text:
                    evidence_texts[block.block_id] = block.text

            validation = validate_deterministic_commit(
                nodes=all_nodes,
                edges=all_edges,
                chunks=all_chunks,
                evidence_texts=evidence_texts,
            )
            rejected = [*validation.rejected, *enricher_rejected]

            token_usage = enricher.token_usage if enricher is not None else TokenUsage()
            llm_calls = enricher.llm_calls if enricher is not None else 0
            cache_hits = enricher.cache_hits if enricher is not None else 0
            budget_limit = budget.limit if budget is not None else None
            budget_used = budget.used if budget is not None else 0
            review_queued = len(enricher_reviews)
            cost_usd = estimate_cost_usd(token_usage)

            counts = {
                "sections": len(segmentation.sections) if unit_kind == "section" else 0,
                "rules": len(segmentation.sections) if unit_kind == "rule" else 0,
                "forms": len(forms),
                "mappings": len(mappings),
                "chapters": len(chapters),
                "schedules": len(schedules),
                "sub_units": sum(len(units) for units in sub_units_by_section.values()),
                "nodes": len(all_nodes),
                "edges": len(all_edges),
                "chunks": len(all_chunks),
                "cross_references": sum(
                    1 for edge in all_edges if edge.edge_type == "CROSS_REFERENCES"
                ),
                "maps_from_edges": sum(1 for edge in all_edges if edge.edge_type == "MAPS_FROM"),
                "degraded_tables": sum(
                    1 for manifest in parsed.manifests if manifest.quality == "degraded"
                ),
                "memory_notes": len(enricher.notes) if enricher is not None else 0,
                "table_facts": enrich_counts.get("table_facts", 0),
                "table_links": enrich_counts.get("table_links", 0),
                "concepts": enrich_counts.get("concepts", 0),
                "implicit_links": enrich_counts.get("implicit_links", 0),
                "applies_to_edges": enrich_counts.get("applies_to_edges", 0),
                "tables_classified": enrich_counts.get("tables_classified", 0),
                "sections_enriched": enrich_counts.get("sections_enriched", 0),
                "sections_skipped": enrich_counts.get("sections_skipped", 0),
                "llm_calls": llm_calls,
                "llm_cache_hits": cache_hits,
                "embeddings": 0,
                "review_items": review_queued,
            }

            status = "completed"
            if enricher is not None:
                if enricher.budget_exhausted:
                    status = "budget_exhausted"
                elif enricher.llm_error is not None:
                    status = "partial"

            if not dry_run:
                commit_result = await self._committer.commit(
                    doc_id=doc.doc_id,
                    nodes=all_nodes,
                    edges=all_edges,
                    chunks=all_chunks,
                    force=reconcile,
                    embeddings=embeddings_client,
                )
                counts["embeddings"] = commit_result.embedded
                warnings.extend(commit_result.warnings)
                self._record_ledger_items(
                    run.run_id,
                    counts,
                    validation.rejected,
                    enricher_items,
                    enricher_reviews,
                )

            return LearningReport(
                run_id=run.run_id,
                doc_id=doc.doc_id,
                status="dry_run" if dry_run else status,
                counts=counts,
                warnings=warnings,
                rejected=rejected,
                model=run.model,
                prompt_version=run.prompt_version,
                token_usage=token_usage,
                estimated_cost_usd=cost_usd,
                llm_calls=llm_calls,
                llm_cache_hits=cache_hits,
                budget_limit=budget_limit,
                budget_used=budget_used,
                review_queued=review_queued,
            )
        finally:
            if owned_llm and llm_client is not None:
                await llm_client.close()
            if owned_embeddings and embeddings_client is not None:
                await embeddings_client.close()

    def _table_attachments(
        self,
        doc: SourceDocument,
        manifests: list[TableManifest],
        sections: list[SectionSpan],
        warnings: list[str],
    ) -> dict[str, str]:
        """Render non-mapping body tables and attach them to enclosing sections."""
        excluded = {
            manifest.table_id
            for manifest in manifests
            if manifest.classification
            in ("comparative_mapping_table", "degraded_unreadable", "toc", "index")
        }
        attachments: dict[str, str] = {}
        skipped: dict[str, int] = {}
        blocks = doc.blocks
        section_starts = sorted((span.start_block, span.section_id) for span in sections)
        section_ends = {span.section_id: span.end_block for span in sections}
        for index, block in enumerate(blocks):
            if block.kind != "table" or block.table is None or block.block_id in excluded:
                continue
            markdown = render_table_markdown(block.table.grid)
            if not markdown:
                continue
            section = _section_for_block(section_starts, index)
            if section is None:
                warnings.append(f"table {block.block_id}: no enclosing section for attachment")
                continue
            if index > section_ends.get(section, index):
                # Trailing tables past the last statutory unit (e.g. forms in a
                # rules document handled by _form_table_attachments).
                continue
            current = attachments.get(section, "")
            if len(current) + len(markdown) > 20000:
                skipped[section] = skipped.get(section, 0) + 1
                continue
            attachments[section] = f"{current}\n\n{markdown}".strip() if current else markdown
        for section, count in skipped.items():
            warnings.append(f"section {section}: {count} table attachment(s) skipped (size cap)")
        return attachments

    def _form_table_attachments(
        self,
        doc: SourceDocument,
        forms: list[FormSpan],
        warnings: list[str],
    ) -> dict[str, str]:
        """Render tables inside each ``FORM NO.`` span and attach them (bounded)."""
        attachments: dict[str, str] = {}
        skipped: dict[str, int] = {}
        starts = sorted((form.start_block, form.form_no) for form in forms)
        ends = {form.form_no: form.end_block for form in forms}
        for index, block in enumerate(doc.blocks):
            if block.kind != "table" or block.table is None:
                continue
            form_no = _section_for_block(starts, index)
            if form_no is None or index > ends[form_no]:
                continue
            markdown = render_table_markdown(block.table.grid)
            if not markdown:
                continue
            current = attachments.get(form_no, "")
            if len(current) + len(markdown) > 20000:
                skipped[form_no] = skipped.get(form_no, 0) + 1
                continue
            attachments[form_no] = f"{current}\n\n{markdown}".strip() if current else markdown
        for form_no, count in skipped.items():
            warnings.append(f"form {form_no}: {count} table attachment(s) skipped (size cap)")
        return attachments

    def _record_ledger_items(
        self,
        run_id: str,
        counts: dict[str, int],
        rejected: list[str],
        items: list[LearningItem] | None = None,
        reviews: list[ReviewItem] | None = None,
    ) -> None:
        ledger = self._storage.ledger
        for stage, count in sorted(counts.items()):
            ledger.record_item(
                LearningItem(
                    run_id=run_id,
                    stage="deterministic",
                    item_id=f"summary-{stage}",
                    status="accepted",
                    payload={"count": count},
                )
            )
        for index, message in enumerate(rejected):
            ledger.record_item(
                LearningItem(
                    run_id=run_id,
                    stage="validation",
                    item_id=f"reject-{index}",
                    status="rejected",
                    reason=message,
                )
            )
        for item in items or []:
            ledger.record_item(item)
        for review in reviews or []:
            ledger.add_review_item(review)


def _apply_applicability(metadata: ChunkMetadata, applicability: Applicability) -> None:
    metadata.applicability = applicability
    for name, value in applicability.flags.items():
        setattr(metadata, name, value)


def _chapter_uid_for(
    chapters: list[ChapterSpan], block_index: int, statute_code: str
) -> str | None:
    containing: ChapterSpan | None = None
    for chapter in chapters:
        if chapter.start_block <= block_index:
            containing = chapter
        else:
            break
    return make_uid(statute_code, "CH", containing.roman) if containing else None


def _load_bundle_documents(bundle_path: Path, statute_override: str | None) -> list[SourceDocument]:
    if bundle_path.is_dir() and (bundle_path / "pack.json").is_file():
        raise BundleLoadError(
            f"{bundle_path} is an Information Pack (pack.json); learn it with "
            "'virtual-ca pack learn' instead of 'virtual-ca learn'"
        )
    loader = SourceBundleLoader(statute_override=statute_override)
    if bundle_path.is_dir():
        return loader.load_directory(bundle_path)
    return [loader.load_file(bundle_path)]


def _section_for_block(section_starts: list[tuple[int, str]], block_index: int) -> str | None:
    found: str | None = None
    for start, section_id in section_starts:
        if start <= block_index:
            found = section_id
        else:
            break
    return found
