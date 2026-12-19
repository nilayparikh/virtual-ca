"""Deterministic graph extraction: hierarchy, mappings, cross-references, footnotes.

All output is derived mechanically from the loaded document (no LLM). Stub
nodes are created for referenced-but-unloaded targets (prior-act sections,
rules, forms, schedules, Finance Acts) with ``stub=true`` and
``has_full_text=false``; the Serving layer must disclose stubs instead of
filling prior-law text from pretraining.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from pydantic import Field

from virtual_ca.documents.mapping_tables import SectionMapping
from virtual_ca.documents.normalize import (
    is_roman,
    make_uid,
    normalize_section_id,
    parse_uid,
    statute_uid,
)
from virtual_ca.documents.segmentation import (
    ChapterSpan,
    FormSpan,
    ScheduleSpan,
    SectionSpan,
    SubUnit,
    resolve_sub_units,
)
from virtual_ca.models import GraphEdge, GraphNode, NodeLabel, SourceBlock, _Model

_OLD_STATUTE_BY_NEW = {"ITA_2025": "ITA_1961", "ITR_2026": "ITR_1962"}
_OLD_STATUTE_NAMES = {
    "ITA_1961": "Income-tax Act, 1961",
    "ITR_1962": "Income-tax Rules, 1962",
}
_NEW_STATUTE_NAMES = {
    "ITA_2025": "Income-tax Act, 2025",
    "ITR_2026": "Income-tax Rules, 2026",
}
# Unqualified "section X" references in these statutes target the paired Act.
_DEFAULT_SECTION_STATUTE = {"ITR_2026": "ITA_2025"}

_SECTION_REF_RE = re.compile(
    r"(?<!-)\bsections?\s+(?P<num>\d{1,3}[A-Z]{0,2}(?:-[A-Z]{1,4})?)"
    r"(?:\([^)]*\))*"
    r"(?P<statute>\s+of\s+(?:the\s+)?Income-tax\s+(?:Act|Rules),?\s*(?P<year>19\d{2}|20\d{2}))?",
    re.IGNORECASE,
)
_SUBSECTION_REF_RE = re.compile(
    r"\bsub-sections?\s*\((?P<num>\d{1,2})\)"
    r"(?:\s+of\s+sections?\s+(?P<sec>\d{1,3}[A-Z]{0,2}))?",
    re.IGNORECASE,
)
_RULE_REF_RE = re.compile(
    r"\brule[s]?\s+(?P<num>\d{1,3}[A-Z]{0,2})"
    r"(?:\s+of\s+(?:the\s+)?Income-tax\s+Rules,?\s*(?P<year>19\d{2}|20\d{2}))?",
    re.IGNORECASE,
)
_FORM_REF_RE = re.compile(r"\bForm\s+No\.?\s+(?P<num>[0-9]{1,3}[A-Z]{0,3})\b", re.IGNORECASE)
_SCHEDULE_REF_RE = re.compile(r"\bSchedules?\s+(?P<roman>[IVXLCDM]{1,8})\b", re.IGNORECASE)
_REMARK_SCHEDULE_RE = re.compile(r"Schedule\s+([IVXLCDM]{1,8})", re.IGNORECASE)

_FOOTNOTE_RULE_RE = re.compile(
    r"^\d+\.?\s+Rule\s+(?P<num>\d{1,3}[A-Z]{0,2})\s*,\s*(?P<title>[^.\n]+)\.?",
    re.IGNORECASE,
)
# Bare-act amendment footnotes use "1." numbering and optional
# "Substituted for "…"" qualifiers; the finance-act/date parts are shared.
_FOOTNOTE_AMEND_RE = re.compile(
    r"^\d+\.?\s+"
    r"(?P<verb>Substituted|Inserted|Omitted|Amended|Renumbered)"
    r"(?:\s+for\s+[^,]+)?"
    r"\s+by\s+the\s+(?P<act>Finance\s+Act,?\s*(?P<year>\d{4}))"
    r"(?P<wef>,?\s*w\.?e\.?f\.?\s*(?P<date>\d{1,2}-\d{1,2}-\d{4}))?",
    re.IGNORECASE,
)
_FOOTNOTE_RENUMBER_RE = re.compile(
    r"^\d+\.?\s*(?:Shall\s+be\s+)?renumbered\s+as\s+(?P<what>[^b]+)"
    r"\s+by\s+the\s+(?P<act>Finance\s+Act,?\s*(?P<year>\d{4}))"
    r"(?P<wef>,?\s*w\.?e\.?f\.?\s*(?P<date>\d{1,2}-\d{1,2}-\d{4}))?",
    re.IGNORECASE,
)

_YEAR_TO_STATUTE = {2025: "ITA_2025", 1961: "ITA_1961", 2026: "ITR_2026", 1962: "ITR_1962"}
_MAX_XREF_TARGETS_PER_SOURCE = 50


class DeterministicGraph(_Model):
    """Deterministic nodes/edges plus audit warnings."""

    nodes: list[GraphNode] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def build_deterministic_graph(
    *,
    doc_id: str,
    statute_code: str,
    statute_name: str,
    statute_year: int | None,
    status: str,
    mapping_direction: str | None,
    mappings: Sequence[SectionMapping],
    chapter_titles: dict[str, str],
    sections: Sequence[SectionSpan],
    section_texts: dict[str, str],
    sub_units_by_section: dict[str, list[SubUnit]],
    chapters: Sequence[ChapterSpan],
    schedules: Sequence[ScheduleSpan],
    blocks: Sequence[SourceBlock],
    run_id: str,
    unit_kind: str = "section",
    forms: Sequence[FormSpan] = (),
) -> DeterministicGraph:
    """Assemble the deterministic knowledge graph for one document.

    ``unit_kind`` selects the statutory unit type (``section`` for Acts,
    ``rule`` for Rules documents); ``forms`` adds ``Form`` vertices for
    ``FORM NO.`` spans (rules documents).
    """
    warnings: list[str] = []
    nodes: list[GraphNode] = []
    edges: list[GraphEdge] = []
    node_uids: set[str] = set()
    edge_ids: set[tuple[str, str, str, str]] = set()

    unit_type = "RULE" if unit_kind == "rule" else "SEC"
    unit_label: NodeLabel = "Rule" if unit_kind == "rule" else "Section"

    old_statute = _old_statute_for(statute_code, mapping_direction)

    def add_node(node: GraphNode) -> None:
        if node.uid not in node_uids:
            node_uids.add(node.uid)
            nodes.append(node)

    def add_edge(edge: GraphEdge) -> None:
        identity = (edge.source_uid, edge.target_uid, edge.edge_type, edge.resolved_key())
        if identity in edge_ids:
            return
        edge_ids.add(identity)
        edges.append(edge)

    def props(**extra: object) -> dict[str, object]:
        base: dict[str, object] = {
            "method": "deterministic",
            "learn_run_id": run_id,
            "source_doc_id": doc_id,
        }
        base.update(extra)
        return base

    # --- Statute vertex -------------------------------------------------
    add_node(
        GraphNode(
            uid=statute_uid(statute_code),
            label="Statute",
            properties=props(
                statute_code=statute_code,
                title=statute_name or _NEW_STATUTE_NAMES.get(statute_code, statute_code),
                year=statute_year,
                status=status,
                stub=False,
                has_full_text=True,
            ),
        )
    )

    # --- Chapters and schedules ----------------------------------------
    chapter_by_roman = {chapter.roman: chapter for chapter in chapters}
    for roman, chapter in chapter_by_roman.items():
        title = chapter_titles.get(roman) or chapter.title
        add_node(
            GraphNode(
                uid=make_uid(statute_code, "CH", roman),
                label="Chapter",
                properties=props(
                    roman=roman,
                    title=title,
                    source_page=chapter.page_no,
                    stub=False,
                    has_full_text=True,
                ),
            )
        )
        add_edge(
            GraphEdge(
                source_uid=statute_uid(statute_code),
                target_uid=make_uid(statute_code, "CH", roman),
                edge_type="ENACTS",
                properties=props(),
            )
        )

    schedule_by_roman = {schedule.roman: schedule for schedule in schedules}
    for roman, schedule in schedule_by_roman.items():
        add_node(
            GraphNode(
                uid=make_uid(statute_code, "SCH", roman),
                label="Schedule",
                properties=props(
                    roman=roman,
                    title=schedule.title,
                    source_page=schedule.page_no,
                    stub=False,
                    has_full_text=True,
                ),
            )
        )
        add_edge(
            GraphEdge(
                source_uid=statute_uid(statute_code),
                target_uid=make_uid(statute_code, "SCH", roman),
                edge_type="ENACTS",
                properties=props(),
            )
        )

    # --- Sections (union of mapping rows and segmented anchors) --------
    mapping_by_id = {mapping.new_section_id: mapping for mapping in mappings}
    section_ids: set[str] = set(mapping_by_id) | {span.section_id for span in sections}
    section_by_id: dict[str, GraphNode] = {}
    for section_id in sorted(section_ids, key=_section_sort_key):
        mapping = mapping_by_id.get(section_id)
        span = next((s for s in sections if s.section_id == section_id), None)
        anchored = section_id in section_texts
        title = (
            (mapping.title if mapping and mapping.title else None)
            or (span.title if span else None)
            or ""
        )
        number_key = "rule_no" if unit_kind == "rule" else "section_number"
        node = GraphNode(
            uid=make_uid(statute_code, unit_type, section_id),
            label=unit_label,
            properties=props(
                **{number_key: section_id},
                title=title,
                statute_code=statute_code,
                source_page=(span.page_no if span else (mapping.page_no if mapping else None)),
                stub=False,
                has_full_text=anchored,
            ),
        )
        add_node(node)
        section_by_id[section_id] = node
        if not anchored:
            warnings.append(
                f"{unit_kind} {section_id}: no body-text anchor found (mapping-table only)"
            )

    # Container → unit CONTAINS edges (positional chapter assignment for
    # sections; rules are contained by the statute itself).
    for span in sections:
        containing_chapter = _chapter_containing(chapters, span.start_block)
        if containing_chapter is not None:
            add_edge(
                GraphEdge(
                    source_uid=make_uid(statute_code, "CH", containing_chapter.roman),
                    target_uid=make_uid(statute_code, unit_type, span.section_id),
                    edge_type="CONTAINS",
                    properties=props(),
                )
            )
        elif unit_kind == "rule":
            add_edge(
                GraphEdge(
                    source_uid=statute_uid(statute_code),
                    target_uid=make_uid(statute_code, unit_type, span.section_id),
                    edge_type="CONTAINS",
                    properties=props(),
                )
            )

    # --- Form vertices (rules documents) --------------------------------
    for form in forms:
        add_node(
            GraphNode(
                uid=make_uid(statute_code, "FORM", form.form_no),
                label="Form",
                properties=props(
                    form_no=form.form_no,
                    title=form.title,
                    description=form.description,
                    statute_code=statute_code,
                    source_page=form.page_no,
                    stub=False,
                    has_full_text=True,
                ),
            )
        )
        add_edge(
            GraphEdge(
                source_uid=statute_uid(statute_code),
                target_uid=make_uid(statute_code, "FORM", form.form_no),
                edge_type="CONTAINS",
                properties=props(),
            )
        )

    # --- Sub-units (sub-sections/sub-rules, provisos, explanations) ------
    for section_id in sorted(section_texts):
        section_uid = make_uid(statute_code, unit_type, section_id)
        span = next((s for s in sections if s.section_id == section_id), None)
        for resolved in resolve_sub_units(
            statute_code, section_id, section_uid, sub_units_by_section.get(section_id, [])
        ):
            unit_node = _sub_unit_node(
                section_id,
                resolved.unit,
                resolved.uid,
                span,
                doc_id,
                run_id,
            )
            add_node(unit_node)
            add_edge(
                GraphEdge(
                    source_uid=resolved.parent_uid,
                    target_uid=resolved.uid,
                    edge_type="CONTAINS",
                    properties=props(),
                )
            )

    # --- MAPS_FROM (new → old) + old-statute stubs ---------------------
    if old_statute is not None:
        add_node(
            GraphNode(
                uid=statute_uid(old_statute),
                label="Statute",
                properties={
                    "method": "deterministic",
                    "learn_run_id": run_id,
                    "source_doc_id": doc_id,
                    "statute_code": old_statute,
                    "title": _OLD_STATUTE_NAMES.get(old_statute, old_statute),
                    "stub": True,
                    "has_full_text": False,
                },
            )
        )
        for mapping in mappings:
            new_uid = make_uid(statute_code, "SEC", mapping.new_section_id)
            for ref in mapping.old_refs:
                old_uid = make_uid(old_statute, "SEC", ref.base)
                add_node(
                    GraphNode(
                        uid=old_uid,
                        label="Section",
                        properties={
                            "method": "deterministic",
                            "learn_run_id": run_id,
                            "source_doc_id": doc_id,
                            "section_number": ref.base,
                            "statute_code": old_statute,
                            "stub": True,
                            "has_full_text": False,
                        },
                    )
                )
                add_edge(
                    GraphEdge(
                        source_uid=new_uid,
                        target_uid=old_uid,
                        edge_type="MAPS_FROM",
                        key=f"mapping:{ref.base}",
                        properties=props(
                            mapping_type=mapping.mapping_type,
                            raw_reference=ref.raw,
                            remarks=mapping.remarks,
                            source_page=mapping.source_page,
                            evidence=mapping.evidence,
                            evidence_source=mapping.table_id,
                        ),
                    )
                )

    # --- CROSS_REFERENCES ----------------------------------------------
    for section_id in sorted(section_texts):
        section_uid = make_uid(statute_code, unit_type, section_id)
        text = section_texts[section_id]
        source_page = next((s.page_no for s in sections if s.section_id == section_id), None)
        emitted = 0
        for target_uid, target_kind, reference_text, evidence in _extract_references(
            text, statute_code, section_id
        ):
            if target_uid == section_uid:
                continue
            if emitted >= _MAX_XREF_TARGETS_PER_SOURCE:
                warnings.append(
                    f"{unit_kind} {section_id}: cross-reference cap "
                    f"({_MAX_XREF_TARGETS_PER_SOURCE}) reached; rest skipped"
                )
                break
            add_node(_stub_for(target_uid, target_kind, doc_id, run_id))
            add_edge(
                GraphEdge(
                    source_uid=section_uid,
                    target_uid=target_uid,
                    edge_type="CROSS_REFERENCES",
                    key=f"xref:{reference_text[:80]}",
                    properties=props(
                        reference_text=reference_text,
                        target_kind=target_kind,
                        implicit=False,
                        source_page=source_page,
                        evidence=evidence,
                    ),
                )
            )
            emitted += 1

    # --- Footnotes: IMPLEMENTED_BY + AMENDED_BY ------------------------
    footnote_edges, footnote_warnings = _footnote_edges(
        blocks, sections, statute_code, doc_id, run_id, unit_type=unit_type
    )
    warnings.extend(footnote_warnings)
    for node, edge in footnote_edges:
        add_node(node)
        add_edge(edge)

    return DeterministicGraph(nodes=nodes, edges=edges, warnings=warnings)


def _old_statute_for(statute_code: str, mapping_direction: str | None) -> str | None:
    if mapping_direction and "->" in mapping_direction:
        target = mapping_direction.split("->")[-1].strip()
        if re.fullmatch(r"[A-Z]{2,6}_\d{4}", target):
            return target
    return _OLD_STATUTE_BY_NEW.get(statute_code)


def _section_sort_key(section_id: str) -> tuple[int, str]:
    digits = re.match(r"\d+", section_id)
    number = int(digits.group()) if digits else 0
    suffix = section_id[digits.end() :] if digits else section_id
    return number, suffix.upper()


def _chapter_containing(chapters: Sequence[ChapterSpan], block_index: int) -> ChapterSpan | None:
    containing: ChapterSpan | None = None
    for chapter in chapters:
        if chapter.start_block <= block_index:
            containing = chapter
        else:
            break
    return containing


def _sub_unit_node(
    section_id: str,
    unit: SubUnit,
    uid: str,
    span: SectionSpan | None,
    doc_id: str,
    run_id: str,
) -> GraphNode:
    return GraphNode(
        uid=uid,
        label="SubSection",
        properties={
            "method": "deterministic",
            "learn_run_id": run_id,
            "source_doc_id": doc_id,
            "kind": unit.kind,
            "anchor": unit.anchor,
            "section_number": section_id,
            "source_page": span.page_no if span else None,
            "stub": False,
            "has_full_text": True,
        },
    )


def _extract_references(
    text: str,
    statute_code: str,
    section_id: str,
) -> list[tuple[str, str, str, str]]:
    """Yield ``(target_uid, target_kind, reference_text, evidence)`` tuples."""
    results: list[tuple[str, str, str, str]] = []

    def evidence(match: re.Match[str]) -> str:
        start = max(0, match.start() - 20)
        end = min(len(text), match.end() + 20)
        return text[start:end]

    for match in _SECTION_REF_RE.finditer(text):
        num = normalize_section_id(match.group("num"))
        if not num:
            continue
        target_statute = _DEFAULT_SECTION_STATUTE.get(statute_code, statute_code)
        year_group = match.group("year")
        if year_group:
            target_statute = _YEAR_TO_STATUTE.get(int(year_group), target_statute)
        target_uid = make_uid(target_statute, "SEC", num)
        results.append((target_uid, "section", match.group(0), evidence(match)))

    for match in _SUBSECTION_REF_RE.finditer(text):
        target_statute = statute_code
        sec = match.group("sec")
        if sec is not None:
            base_sec = normalize_section_id(sec)
            target_uid = make_uid(target_statute, "SUB", f"{base_sec}-{match.group('num')}")
        else:
            target_uid = make_uid(target_statute, "SUB", f"{section_id}-{match.group('num')}")
        results.append((target_uid, "sub_section", match.group(0), evidence(match)))

    for match in _RULE_REF_RE.finditer(text):
        num = normalize_section_id(match.group("num"))
        if not num:
            continue
        target_statute = "ITR_2026"
        year_group = match.group("year")
        if year_group:
            target_statute = _YEAR_TO_STATUTE.get(int(year_group), target_statute)
        target_uid = make_uid(target_statute, "RULE", num)
        results.append((target_uid, "rule", match.group(0), evidence(match)))

    for match in _FORM_REF_RE.finditer(text):
        num = normalize_section_id(match.group("num"))
        target_uid = make_uid("ITR_2026", "FORM", num)
        results.append((target_uid, "form", match.group(0), evidence(match)))

    for match in _SCHEDULE_REF_RE.finditer(text):
        roman = match.group("roman").upper()
        if not is_roman(roman):
            continue
        target_uid = make_uid(statute_code, "SCH", roman)
        results.append((target_uid, "schedule", match.group(0), evidence(match)))

    return results


def _stub_for(target_uid: str, target_kind: str, doc_id: str, run_id: str) -> GraphNode:
    parsed = parse_uid(target_uid)
    labels: dict[str, NodeLabel] = {
        "section": "Section",
        "sub_section": "SubSection",
        "rule": "Rule",
        "form": "Form",
        "schedule": "Schedule",
    }
    properties: dict[str, object] = {
        "method": "deterministic",
        "learn_run_id": run_id,
        "source_doc_id": doc_id,
        "stub": True,
        "has_full_text": False,
    }
    if parsed is not None:
        properties["statute_code"] = parsed[0]
        if parsed[1] in ("SEC", "RULE", "FORM"):
            properties["section_number"] = parsed[2]
        if parsed[1] == "SUB":
            properties["kind"] = "sub_section"
    return GraphNode(
        uid=target_uid, label=labels.get(target_kind, "Section"), properties=properties
    )


def _footnote_edges(
    blocks: Sequence[SourceBlock],
    sections: Sequence[SectionSpan],
    statute_code: str,
    doc_id: str,
    run_id: str,
    *,
    unit_type: str = "SEC",
) -> tuple[list[tuple[GraphNode, GraphEdge]], list[str]]:
    """IMPLEMENTED_BY (Rule footnotes) and AMENDED_BY (Finance-Act footnotes)."""
    out: list[tuple[GraphNode, GraphEdge]] = []
    warnings: list[str] = []
    for index, block in enumerate(blocks):
        if block.kind != "text" or not block.text:
            continue
        section = _last_section_before(sections, index)
        rule_match = _FOOTNOTE_RULE_RE.match(block.text.strip())
        if rule_match and section is not None:
            rule_num = normalize_section_id(rule_match.group("num"))
            rule_uid = make_uid("ITR_2026", "RULE", rule_num)
            node = GraphNode(
                uid=rule_uid,
                label="Rule",
                properties={
                    "method": "deterministic",
                    "learn_run_id": run_id,
                    "source_doc_id": doc_id,
                    "rule_no": rule_num,
                    "title": rule_match.group("title").strip(),
                    "statute_code": "ITR_2026",
                    "stub": True,
                    "has_full_text": False,
                },
            )
            edge = GraphEdge(
                source_uid=make_uid(statute_code, unit_type, section.section_id),
                target_uid=rule_uid,
                edge_type="IMPLEMENTED_BY",
                key=f"rule:{rule_num}",
                properties={
                    "method": "deterministic",
                    "learn_run_id": run_id,
                    "source_doc_id": doc_id,
                    "source": block.block_id,
                    "reference_text": block.text.strip(),
                    "evidence": block.text.strip(),
                    "evidence_source": block.block_id,
                },
            )
            out.append((node, edge))
            continue
        amend_match = _FOOTNOTE_AMEND_RE.match(block.text.strip())
        renumber_match = _FOOTNOTE_RENUMBER_RE.match(block.text.strip())
        if (amend_match or renumber_match) and section is not None:
            selected = amend_match or renumber_match
            assert selected is not None
            year = selected.group("year")
            act_uid = make_uid(f"FA_{year}", "STATUTE", f"FA_{year}")
            node = GraphNode(
                uid=act_uid,
                label="Statute",
                properties={
                    "method": "deterministic",
                    "learn_run_id": run_id,
                    "source_doc_id": doc_id,
                    "statute_code": f"FA_{year}",
                    "title": selected.group("act").strip(),
                    "stub": True,
                    "has_full_text": False,
                },
            )
            edge = GraphEdge(
                source_uid=make_uid(statute_code, unit_type, section.section_id),
                target_uid=act_uid,
                edge_type="AMENDED_BY",
                key=f"amended:{year}",
                properties={
                    "method": "deterministic",
                    "learn_run_id": run_id,
                    "source_doc_id": doc_id,
                    "finance_act": selected.group("act").strip(),
                    "effective_date": _normalize_date(selected.group("date")),
                    "reference_text": block.text.strip(),
                    "evidence": block.text.strip(),
                    "evidence_source": block.block_id,
                },
            )
            out.append((node, edge))
            continue
        if _looks_like_footnote(block) and section is None:
            warnings.append(f"footnote block {block.block_id}: no enclosing section")
    return out, warnings


def _looks_like_footnote(block: SourceBlock) -> bool:
    text = (block.text or "").strip()
    return bool(
        _FOOTNOTE_RULE_RE.match(text)
        or _FOOTNOTE_AMEND_RE.match(text)
        or _FOOTNOTE_RENUMBER_RE.match(text)
    )


def _last_section_before(sections: Sequence[SectionSpan], block_index: int) -> SectionSpan | None:
    found: SectionSpan | None = None
    for span in sections:
        if span.start_block <= block_index:
            found = span
        else:
            break
    return found


def _normalize_date(value: str | None) -> str | None:
    if not value:
        return None
    match = re.fullmatch(r"(\d{1,2})-(\d{1,2})-(\d{4})", value.strip())
    if match is None:
        return None
    day, month, year = (int(match.group(i)) for i in (1, 2, 3))
    if not (1 <= day <= 31 and 1 <= month <= 12):
        return None
    return f"{year:04d}-{month:02d}-{day:02d}"
