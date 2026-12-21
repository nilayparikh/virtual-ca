r"""Deterministic row state machine for comparative mapping tables.

Consumes :class:`~virtual_ca.models.TableManifest`\ s classified
``comparative_mapping_table`` and produces per-section
:class:`SectionMapping` rows with normalized old-statute references, applying
the reference-bundle repairs: banner/header row skipping (without breaking
cross-table forward-fill), row typing (chapter/group bands vs section rows),
blank-cell forward-fill across tables/pages (e.g. the orphan ``532``
continuation at the top of the last mapping table), bracket-annotation wraps
(``45 [Read with Schedule`` + ``XIII] 46``; ``55`` + ``XIV]``), merged
``13 14`` cells, trailing-dot band numbers, and multi-section old cells
(``9 9A``, ``166 167``, ``2(15), 11, 12 12A and 139``, ``115TD to 115TF``).
Rotated/garbled tables are flagged ``degraded_unreadable`` and yield **no**
mappings (never invent).
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from pydantic import Field

from virtual_ca.documents.normalize import OldSectionRef, parse_old_section_cell, section_key
from virtual_ca.documents.tables import looks_rotated
from virtual_ca.models import MappingType, SourceDocument, TableManifest, _Model

_CHAPTER_BAND_RE = re.compile(r"^\[\d{1,3}-\d{1,3}\]$")
_CHAPTER_CELL_RE = re.compile(r"^CHAPTER\s+(?P<roman>[IVXLCDM]+)\s*-?\s*(?P<title>.*)$")
_SECTION_CELL_RE = re.compile(r"^(?P<num>\d{1,3}[A-Z]{0,3})\s*\[(?P<remark>[^\]]*)\]$")
_WRAP_START_RE = re.compile(r"^(?P<num>\d{1,3})\s+\[Read with Schedule\s*$")
_WRAP_END_RE = re.compile(r"^(?P<roman>[IVXLCDM]+)\]\s*(?P<next>\d{1,3})?\s*$")
_MERGED_CELL_RE = re.compile(r"^(?P<a>\d{1,3})\s+(?P<b>\d{1,3})$")
_PLAIN_SECTION_RE = re.compile(r"^\d{1,3}[A-Z]{0,3}$")
_GROUP_TITLE_RE = re.compile(r"^[A-Z]{1,2}(?:\.|-)\s*\S")


class SectionMapping(_Model):
    """One new→old section mapping row (merged across continuation rows)."""

    new_section_id: str
    new_section_number: int
    title: str | None = None
    page_no: int | None = None
    old_refs: list[OldSectionRef] = Field(default_factory=list)
    mapping_type: MappingType = "direct"
    remarks: str | None = None
    evidence: str = ""
    table_id: str = ""
    source_page: int | None = None


class MappingParseResult(_Model):
    """Mappings, chapter-band titles, per-table manifest corrections, warnings."""

    mappings: list[SectionMapping] = Field(default_factory=list)
    chapter_titles: dict[str, str] = Field(default_factory=dict)
    manifests: list[TableManifest] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class _RowState:
    """Cross-row/cross-table forward-fill state for one mapping pass."""

    def __init__(self) -> None:
        self.pending_remark: str | None = None
        self.current: dict[str, Any] | None = None


def parse_mapping_tables(doc: SourceDocument, manifests: list[TableManifest]) -> MappingParseResult:
    """Parse every mapping-classified table into ``SectionMapping`` rows.

    Tables that look like rotated schedule mappings (or yield no valid section
    rows despite a mapping classification) are re-flagged
    ``degraded_unreadable`` / ``quality=degraded`` and contribute nothing.
    """
    table_blocks = {
        block.block_id: block for block in doc.blocks if block.kind == "table" and block.table
    }
    state = _RowState()
    rows_by_number: dict[int, dict[str, Any]] = {}
    chapter_titles: dict[str, str] = {}
    warnings: list[str] = []
    updated: list[TableManifest] = []

    for manifest in manifests:
        if manifest.classification != "comparative_mapping_table":
            updated.append(manifest)
            continue
        block = table_blocks.get(manifest.table_id)
        if block is None or block.table is None:
            updated.append(manifest)
            continue
        grid = block.table.grid
        if looks_rotated(grid[:3]):
            manifest.classification = "degraded_unreadable"
            manifest.quality = "degraded"
            manifest.notes = "rotated schedule-mapping header detected; excluded"
            updated.append(manifest)
            warnings.append(f"{manifest.table_id}: rotated/degraded mapping table excluded")
            continue
        grid = _apply_column_roles(grid, manifest.column_roles)
        rows_contributed = _parse_table_rows(
            grid, manifest, state, rows_by_number, chapter_titles, warnings
        )
        if rows_contributed == 0:
            manifest.classification = "degraded_unreadable"
            manifest.quality = "degraded"
            manifest.notes = "no valid section rows found; excluded from mapping"
            updated.append(manifest)
            warnings.append(f"{manifest.table_id}: no valid section rows; flagged degraded")
        else:
            updated.append(manifest)

    mappings: list[SectionMapping] = []
    for number in sorted(rows_by_number):
        row = rows_by_number[number]
        refs = _dedupe_refs(row["old_refs"])
        mappings.append(
            SectionMapping(
                new_section_id=row["new_section_id"],
                new_section_number=number,
                title=row["title"],
                page_no=row["page_no"],
                old_refs=refs,
                remarks=row["remarks"],
                evidence=row["evidence"],
                table_id=row["table_id"],
                source_page=row["source_page"],
            )
        )
    _apply_mapping_types(mappings)
    return MappingParseResult(
        mappings=mappings,
        chapter_titles=chapter_titles,
        manifests=updated,
        warnings=warnings,
    )


def _dedupe_refs(refs: list[OldSectionRef]) -> list[OldSectionRef]:
    seen: set[str] = set()
    result: list[OldSectionRef] = []
    for ref in refs:
        if ref.base in seen:
            continue
        seen.add(ref.base)
        result.append(ref)
    return result


def _apply_column_roles(grid: list[list[str]], roles: dict[str, int]) -> list[list[str]]:
    """Reorder columns into the canonical ``[new, title, page, old]`` layout.

    LLM-proposed column roles (``new_col``, ``old_col``, optional
    ``title_col``/``page_col``/``remarks_col``) are validated before this is
    called; when the roles match the default mapping layout the grid is
    returned unchanged.
    """
    if not roles:
        return grid
    new_col = roles.get("new_col")
    old_col = roles.get("old_col")
    if new_col is None or old_col is None:
        return grid
    width = max((len(row) for row in grid), default=0)
    if not (0 <= new_col < width and 0 <= old_col < width) or new_col == old_col:
        return grid
    title_col = roles.get("title_col")
    page_col = roles.get("page_col")
    remarks_col = roles.get("remarks_col")
    if new_col == 0 and old_col == 3 and title_col in (None, 1) and page_col in (None, 2):
        return grid
    canonical: list[list[str]] = []
    for row in grid:
        new_cell = _cell_at(row, new_col)
        remark_cell = _cell_at(row, remarks_col)
        if remark_cell and "[" not in new_cell:
            new_cell = f"{new_cell} [{remark_cell.strip('[]')}]"
        canonical.append(
            [
                new_cell,
                _cell_at(row, title_col),
                _cell_at(row, page_col),
                _cell_at(row, old_col),
            ]
        )
    return canonical


def _cell_at(row: list[str], index: int | None) -> str:
    if index is None or not 0 <= index < len(row):
        return ""
    return row[index].strip()


def _is_header_row(cells: list[str]) -> bool:
    first = cells[0].strip() if cells else ""
    joined = " ".join(cells).casefold()
    return first == "Section No." or "chapters & sections" in joined


def _parse_table_rows(
    grid: list[list[str]],
    manifest: TableManifest,
    state: _RowState,
    rows_by_number: dict[int, dict[str, Any]],
    chapter_titles: dict[str, str],
    warnings: list[str],
) -> int:
    rows_contributed = 0
    for row_index, cells in enumerate(grid):
        first = cells[0].strip() if cells else ""
        if not first:
            # Continuation row: forward-fill the current section and append
            # any old refs found in the trailing cell (e.g. orphan 532 rows).
            if state.current is None:
                continue
            old_cell = cells[-1].strip() if len(cells) >= 4 else ""
            if old_cell:
                state.current["old_refs"].extend(parse_old_section_cell(old_cell))
                rows_contributed += 1
            continue
        if _is_header_row(cells):
            continue  # banner/header rows repeat on every page; keep state
        band = _CHAPTER_BAND_RE.match(first)
        if band:
            chapter_cell = cells[1].strip() if len(cells) > 1 else ""
            chapter_band = _CHAPTER_CELL_RE.match(chapter_cell)
            if chapter_band:
                roman = chapter_band.group("roman")
                title = chapter_band.group("title").strip(" -")
                if roman not in chapter_titles and title:
                    chapter_titles[roman] = title
            state.current = None
            continue
        if _is_group_band_row(cells, first):
            state.current = None
            continue
        wrap = _WRAP_START_RE.match(first)
        if wrap:
            state.pending_remark = "[Read with Schedule"
            rows_contributed += 1
            state.current = _new_row(wrap.group("num"), cells, manifest, row_index)
            rows_by_number[int(wrap.group("num"))] = state.current
            continue
        wrap_end = _WRAP_END_RE.match(first)
        if wrap_end and state.pending_remark is not None:
            state.pending_remark += f" {wrap_end.group('roman')}]"
            if state.current is not None:
                state.current["remarks"] = state.pending_remark
            state.pending_remark = None
            next_num = wrap_end.group("next")
            if next_num:
                rows_contributed += 1
                state.current = _new_row(next_num, cells, manifest, row_index)
                rows_by_number[int(next_num)] = state.current
            else:
                state.current = None
            continue
        merged = _MERGED_CELL_RE.match(first)
        if merged:
            a, b = merged.group("a"), merged.group("b")
            warnings.append(
                f"{manifest.table_id} row {row_index}: merged cell {first!r} "
                f"split into sections {a}, {b}"
            )
            for number in (int(a), int(b)):
                rows_contributed += 1
                state.current = _new_row(str(number), cells, manifest, row_index)
                rows_by_number[number] = state.current
            continue
        section_num = _section_number_in_cell(first)
        if section_num is not None:
            rows_contributed += 1
            row = _new_row(section_num, cells, manifest, row_index)
            key = section_key(section_num)[0]
            existing = rows_by_number.get(key)
            if existing is not None and existing["new_section_id"] == section_num:
                # Vertically spanned new-section cells are expanded by
                # ``build_grid`` into repeated rows (one old section per row).
                # Accumulate the old refs instead of overwriting the earlier
                # row; this also handles duplicated wrapped rows.
                _merge_section_row(existing, row, manifest, row_index)
                state.current = existing
            else:
                rows_by_number[key] = row
                state.current = row
            continue
        # Unrecognized leading cell: safest to drop the forward-fill state.
        state.current = None
    return rows_contributed


def _new_row(
    section_num: str,
    cells: list[str],
    manifest: TableManifest,
    row_index: int,
) -> dict[str, Any]:
    title = cells[1].strip() if len(cells) > 1 else ""
    page_cell = cells[2].strip() if len(cells) > 2 else ""
    page_no: int | None = None
    try:
        page_no = int(page_cell) if page_cell else None
    except ValueError:
        page_no = None
    old_cell = cells[3].strip() if len(cells) > 3 else ""
    remark_match = _SECTION_CELL_RE.match(cells[0].strip() if cells else "")
    remarks = f"[{remark_match.group('remark')}]" if remark_match else None
    evidence = f"row {row_index}: {' | '.join(cells)}"
    old_refs = parse_old_section_cell(old_cell)
    return {
        "new_section_id": section_num,
        "title": title or None,
        "page_no": page_no,
        "old_refs": old_refs,
        "remarks": remarks,
        "evidence": evidence,
        "table_id": manifest.table_id,
        "source_page": manifest.page_no,
        "_evidence_table": manifest.table_id if old_refs else None,
        "_evidence_row": row_index if old_refs else None,
    }


def _merge_section_row(
    existing: dict[str, Any],
    incoming: dict[str, Any],
    manifest: TableManifest,
    row_index: int,
) -> None:
    """Merge a repeated section row (rowspan-expanded) into the existing row."""
    incoming_refs = incoming["old_refs"]
    existing["old_refs"].extend(incoming_refs)
    existing_title = existing.get("title") or ""
    incoming_title = incoming.get("title") or ""
    if (
        incoming_title
        and not _title_is_group_band(incoming_title)
        and (not existing_title or _title_is_group_band(existing_title))
    ):
        existing["title"] = incoming_title
    if incoming.get("remarks"):
        existing["remarks"] = incoming["remarks"]
    if existing.get("page_no") is None and incoming.get("page_no") is not None:
        existing["page_no"] = incoming["page_no"]
    if incoming_refs:
        incoming_evidence = incoming.get("evidence") or ""
        existing_evidence = existing.get("evidence") or ""
        if (
            existing_evidence
            and existing.get("_evidence_table") == manifest.table_id
            and existing.get("_evidence_row") == row_index - 1
        ):
            existing["evidence"] = f"{existing_evidence}\n{incoming_evidence}"
        else:
            existing["evidence"] = incoming_evidence
        existing["_evidence_table"] = manifest.table_id
        existing["_evidence_row"] = row_index


def _title_is_group_band(title: str) -> bool:
    return bool(_GROUP_TITLE_RE.match(title.strip()))


def _is_group_band_row(cells: list[str], first: str) -> bool:
    if _is_group_band(first):
        return True
    if len(cells) < 2:
        return False
    old_cell = cells[3].strip() if len(cells) > 3 else ""
    return not old_cell and _title_is_group_band(cells[1])


def _is_group_band(first: str) -> bool:
    """Sub-heading bands: ``[123-137]``, ``A. ...``, ``1. Registration``."""
    # Trailing-dot numbers ("5. Violations") are band markers, not sections.
    return bool(
        re.fullmatch(r"\[\d{1,3}-\d{1,3}\]\s*.*", first)
        or re.fullmatch(r"[A-Z]{1,2}\.\s*.*", first)
        or re.fullmatch(r"\d{1,3}\.\s*\D.*", first)
    )


def _section_number_in_cell(first: str) -> str | None:
    """Extract a plain section number from a first cell (with remarks)."""
    remark = _SECTION_CELL_RE.match(first)
    if remark:
        return remark.group("num")
    if _PLAIN_SECTION_RE.match(first):
        return first
    return None


def _apply_mapping_types(mappings: list[SectionMapping]) -> None:
    old_to_new: dict[str, set[int]] = defaultdict(set)
    for mapping in mappings:
        for ref in mapping.old_refs:
            old_to_new[ref.base].add(mapping.new_section_number)
    for mapping in mappings:
        if len(mapping.old_refs) == 0:
            mapping.mapping_type = "new"
        elif len(mapping.old_refs) > 1:
            mapping.mapping_type = "split"
        elif len(old_to_new[mapping.old_refs[0].base]) > 1:
            mapping.mapping_type = "merged"
        else:
            mapping.mapping_type = "direct"
