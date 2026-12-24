"""Deterministic chunk drafts for the FTS canonical store.

Section chunks carry the heading + lead/operative body; sub-sections,
provisos, explanations and clauses are independently chunked child units
(``parent_uid`` + hierarchy path) for sharp vector/FTS matching — parents and
siblings expand at serving time (small-to-big parent-document retrieval). Schedules become
``entity_type=schedule`` chunks. Non-mapping body tables are rendered to
Markdown and attached to their enclosing section chunk (bounded). Context
headers use the deterministic template, with optional LLM-enriched headers
from the learning enricher.
"""

from __future__ import annotations

from collections.abc import Sequence

from virtual_ca.documents.mapping_tables import SectionMapping
from virtual_ca.documents.normalize import make_uid, statute_uid
from virtual_ca.documents.segmentation import (
    FormSpan,
    ScheduleSpan,
    SectionSpan,
    SubUnit,
    resolve_sub_units,
    span_text,
)
from virtual_ca.models import (
    Chunk,
    ChunkMetadata,
    SourceDocument,
)

_MAX_SECTION_CHUNK_CHARS = 40000
_MAX_TABLE_ATTACH_CHARS = 20000


def build_chunks(
    *,
    doc: SourceDocument,
    statute_name: str,
    sections: Sequence[SectionSpan],
    section_texts: dict[str, str],
    lead_by_section: dict[str, str],
    sub_units_by_section: dict[str, list[SubUnit]],
    chapter_for_section: dict[str, str | None],
    schedules: Sequence[ScheduleSpan],
    mapping_by_id: dict[str, SectionMapping],
    table_attachments: dict[str, str],
    unit_kind: str = "section",
    forms: Sequence[FormSpan] = (),
    form_texts: dict[str, str] | None = None,
    form_attachments: dict[str, str] | None = None,
) -> tuple[list[Chunk], list[str]]:
    """Build statutory retrieval-unit chunks; returns ``(chunks, warnings)``.

    ``unit_kind`` selects section (default) or rule units; ``forms`` adds form
    chunks (entity_type ``form``) for ``FORM NO.`` spans.
    """
    statute_code = doc.metadata.statute_code
    unit_type = "RULE" if unit_kind == "rule" else "SEC"
    unit_label = "Rule" if unit_kind == "rule" else "Section"
    form_texts = form_texts or {}
    form_attachments = form_attachments or {}
    warnings: list[str] = []
    chunks: list[Chunk] = []
    seen_uids: set[str] = set()

    def add_chunk(chunk: Chunk) -> None:
        if chunk.uid in seen_uids:
            warnings.append(f"chunk {chunk.uid}: duplicate uid; keeping first")
            return
        seen_uids.add(chunk.uid)
        chunks.append(chunk)

    for span in sections:
        text = section_texts.get(span.section_id)
        if text is None:
            continue
        section_uid = make_uid(statute_code, unit_type, span.section_id)
        mapping = mapping_by_id.get(span.section_id)
        title = (mapping.title if mapping and mapping.title else None) or span.title
        content = lead_by_section.get(span.section_id) or text
        attachment = table_attachments.get(span.section_id, "")
        if attachment:
            if len(content) + len(attachment) > _MAX_SECTION_CHUNK_CHARS:
                warnings.append(
                    f"{unit_kind} {span.section_id}: table attachment skipped (size cap)"
                )
            else:
                content = f"{content}\n\n{attachment}"
        end_page = _span_end_page(doc, span)
        add_chunk(
            Chunk(
                uid=section_uid,
                doc_id=doc.doc_id,
                statute_code=statute_code,
                entity_type="rule" if unit_kind == "rule" else "section",
                section_number=span.section_id,
                title=title,
                markdown_content=content,
                page_range=(span.page_no, end_page) if span.page_no else None,
                metadata=ChunkMetadata(
                    context_header=_template_header(
                        title, span.section_id, statute_name, unit_label
                    ),
                    hierarchy_path=_hierarchy_path(
                        statute_code, chapter_for_section.get(span.section_id), section_uid
                    ),
                    has_full_text=True,
                    mapping_type=mapping.mapping_type if mapping else None,
                    mapping_remarks=mapping.remarks if mapping else None,
                    method="deterministic",
                ),
            )
        )
        for chunk in _sub_unit_chunks(
            doc=doc,
            statute_code=statute_code,
            statute_name=statute_name,
            section_span=span,
            section_uid=section_uid,
            sub_units=sub_units_by_section.get(span.section_id, []),
            chapter_uid=chapter_for_section.get(span.section_id),
            unit_label=unit_label,
        ):
            add_chunk(chunk)

    for schedule in schedules:
        schedule_uid = make_uid(statute_code, "SCH", schedule.roman)
        schedule_text = span_text(
            doc.blocks,
            start_block=schedule.start_block,
            start_offset=schedule.start_offset,
            end_block=schedule.end_block,
            end_offset=schedule.end_offset,
        )
        if not schedule_text.strip():
            continue
        title = f"Schedule {schedule.roman}"
        end_page = _end_page(doc, schedule.start_block, schedule.end_block, schedule.page_no)
        add_chunk(
            Chunk(
                uid=schedule_uid,
                doc_id=doc.doc_id,
                statute_code=statute_code,
                entity_type="schedule",
                title=title,
                markdown_content=schedule_text,
                page_range=(schedule.page_no, end_page) if schedule.page_no else None,
                metadata=ChunkMetadata(
                    context_header=f"{title} — {statute_name}",
                    hierarchy_path=[statute_uid(statute_code), schedule_uid],
                    has_full_text=True,
                    method="deterministic",
                ),
            )
        )

    for form in forms:
        form_uid = make_uid(statute_code, "FORM", form.form_no)
        text = form_texts.get(form.form_no, "")
        attachment = form_attachments.get(form.form_no, "")
        content = text
        if attachment:
            if len(content) + len(attachment) > _MAX_SECTION_CHUNK_CHARS:
                warnings.append(f"form {form.form_no}: table attachment skipped (size cap)")
            else:
                content = f"{content}\n\n{attachment}"
        if not content.strip():
            continue
        title = f"Form No. {form.form_no}"
        if form.description:
            title = f"{title}: {form.description}"
        end_page = _end_page(doc, form.start_block, form.end_block, form.page_no)
        add_chunk(
            Chunk(
                uid=form_uid,
                doc_id=doc.doc_id,
                statute_code=statute_code,
                entity_type="form",
                section_number=form.form_no,
                title=title,
                markdown_content=content,
                page_range=(form.page_no, end_page) if form.page_no else None,
                metadata=ChunkMetadata(
                    context_header=f"{title} — {statute_name}",
                    hierarchy_path=[statute_uid(statute_code), form_uid],
                    has_full_text=True,
                    method="deterministic",
                ),
            )
        )

    return chunks, warnings


def _span_end_page(doc: SourceDocument, span: SectionSpan) -> int:
    return _end_page(doc, span.start_block, span.end_block, span.page_no)


def _end_page(doc: SourceDocument, start_block: int, end_block: int, start_page: int | None) -> int:
    pages = [start_page] if start_page else []
    for index in range(start_block, end_block + 1):
        page = doc.blocks[index].page_no
        if page is not None:
            pages.append(page)
    return max(pages, default=0)


def _hierarchy_path(statute_code: str, chapter_uid: str | None, unit_uid: str) -> list[str]:
    path = [statute_uid(statute_code)]
    if chapter_uid:
        path.append(chapter_uid)
    path.append(unit_uid)
    return path


def _template_header(title: str, section_id: str, statute_name: str, kind: str) -> str:
    if title:
        return f"{title} — {kind} {section_id}, {statute_name}"
    return f"{kind} {section_id} of {statute_name}"


def _sub_unit_chunks(
    *,
    doc: SourceDocument,
    statute_code: str,
    statute_name: str,
    section_span: SectionSpan,
    section_uid: str,
    sub_units: list[SubUnit],
    chapter_uid: str | None,
    unit_label: str = "Section",
) -> list[Chunk]:
    chunks: list[Chunk] = []
    section_id = section_span.section_id
    page_range = (section_span.page_no, section_span.page_no) if section_span.page_no else None
    for resolved in resolve_sub_units(statute_code, section_id, section_uid, sub_units):
        unit = resolved.unit
        if unit.kind == "proviso":
            unit_title = f"Proviso {unit.anchor} to {unit_label} {section_id}, {statute_name}"
        elif unit.kind == "explanation":
            unit_title = f"Explanation {unit.anchor} to {unit_label} {section_id}, {statute_name}"
        elif unit.kind == "clause":
            unit_title = f"Clause ({unit.anchor}) under {unit_label} {section_id}"
        else:
            unit_title = f"Sub-section ({unit.anchor}) of {unit_label} {section_id}, {statute_name}"
        chunks.append(
            Chunk(
                uid=resolved.uid,
                doc_id=doc.doc_id,
                statute_code=statute_code,
                entity_type=resolved.entity_type,
                section_number=section_id,
                title=unit_title,
                markdown_content=unit.text,
                page_range=page_range,
                metadata=ChunkMetadata(
                    context_header=unit_title,
                    parent_uid=resolved.parent_uid,
                    hierarchy_path=_hierarchy_path(statute_code, chapter_uid, resolved.uid),
                    has_full_text=True,
                    method="deterministic",
                ),
            )
        )
    return chunks


def render_table_markdown(grid: list[list[str]]) -> str:
    """Render a text grid as a GitHub-flavored Markdown table."""
    if not grid:
        return ""
    width = max((len(row) for row in grid), default=0)
    if width == 0:
        return ""
    rows = [(row + [""] * (width - len(row)))[:width] for row in grid]
    escaped = [[_escape(cell) for cell in row] for row in rows]
    lines = [
        "| " + " | ".join(escaped[0]) + " |",
        "| " + " | ".join("---" for _ in range(width)) + " |",
    ]
    lines.extend("| " + " | ".join(row) + " |" for row in escaped[1:])
    return "\n".join(lines)


def _escape(cell: str) -> str:
    return cell.replace("|", "\\|").replace("\n", " ")
