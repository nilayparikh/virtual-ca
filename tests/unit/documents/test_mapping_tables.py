"""Tests for the comparative-mapping row state machine."""

from __future__ import annotations

from pathlib import Path

from virtual_ca.documents.formats import load_metadata_json
from virtual_ca.documents.loader import SourceBundleLoader
from virtual_ca.documents.mapping_tables import parse_mapping_tables
from virtual_ca.documents.tables import build_manifests

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def load_doc() -> tuple:
    metadata = load_metadata_json(FIXTURES / "metadata.json")
    doc = SourceBundleLoader().load_file(
        FIXTURES / "docling_mapping_glitches.json", metadata=metadata
    )
    manifests = build_manifests(doc)
    return doc, manifests


def test_mapping_parse_handles_glitch_patterns() -> None:
    doc, manifests = load_doc()
    result = parse_mapping_tables(doc, manifests)
    by_number = {m.new_section_number: m for m in result.mappings}

    # Sections from the first table (banner/header/bands skipped).
    assert by_number[1].old_refs[0].base == "1"
    assert by_number[1].mapping_type == "direct"
    assert by_number[9].remarks == "[Read with Schedule I]"
    assert [r.base for r in by_number[9].old_refs] == ["9", "9A"]
    assert by_number[9].mapping_type == "split"

    # Merged cell "13 14" → two sections sharing title + old ref.
    assert by_number[13].title == "Heads of Income."
    assert by_number[14].title == "Heads of Income."
    assert [r.base for r in by_number[13].old_refs] == ["14A"]
    assert any("merged cell" in w for w in result.warnings)

    # Bracket wrap "45 [Read with Schedule" + "XIII] 46".
    assert by_number[45].remarks == "[Read with Schedule XIII]"
    assert [r.base for r in by_number[45].old_refs] == ["35"]
    assert by_number[46].title == "Capital expenditure of specified business."
    assert [r.base for r in by_number[46].old_refs] == ["35AD"]

    # Bare wrap continuation "XIV]" closes section 55; no fake section.
    assert by_number[55].remarks == "[Read with Schedule XIV]"
    assert [r.base for r in by_number[55].old_refs] == ["44"]

    # Sub-heading band "A." skipped entirely (no section "A").
    assert all(m.new_section_number != 166 for m in result.mappings)

    # Cross-table forward-fill: orphan continuation rows for 532 accumulate
    # old refs from table 1 (245R, 245W) plus its own rows (142B, 151A, 157A).
    refs_532 = [r.base for r in by_number[532].old_refs]
    assert "245R" in refs_532
    assert "245W" in refs_532
    assert "142B" in refs_532
    assert "151A" in refs_532
    assert "157A" in refs_532
    assert by_number[532].mapping_type == "split"

    # Chapter band title captured for chapter naming.
    assert result.chapter_titles.get("I") == "PRELIMINARY"


def test_mapping_types_direct_split_merged_new() -> None:
    doc, manifests = load_doc()
    result = parse_mapping_tables(doc, manifests)
    by_number = {m.new_section_number: m for m in result.mappings}
    assert by_number[1].mapping_type == "direct"
    assert by_number[9].mapping_type == "split"
    assert by_number[532].mapping_type == "split"
    # 14 and 13 both map to 14A → merged (shared old target).
    assert by_number[13].mapping_type == "merged"
    assert by_number[14].mapping_type == "merged"
    # 46 maps to 35AD alone → direct.
    assert by_number[46].mapping_type == "direct"


def test_rotated_table_excluded_and_flagged() -> None:
    doc, manifests = load_doc()
    result = parse_mapping_tables(doc, manifests)
    rotated = next(m for m in result.manifests if m.table_id == "#/tables/2")
    assert rotated.classification == "degraded_unreadable"
    assert rotated.quality == "degraded"
    # No mappings from the rotated table.
    assert all(m.table_id != "#/tables/2" for m in result.mappings)


def test_empty_guess_tables_never_parse() -> None:
    doc, manifests = load_doc()
    # Tables without the mapping classification are skipped untouched.
    for manifest in manifests:
        manifest.classification = None
    result = parse_mapping_tables(doc, manifests)
    assert result.mappings == []
    assert all(m.classification is None for m in result.manifests)


def test_rowspan_repeated_section_rows_accumulate_old_refs() -> None:
    from datetime import date

    from virtual_ca.models import BundleMetadata, SourceBlock, SourceDocument, TableData

    grid = [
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
        [
            "[122-154]",
            "CHAPTER VIII-DEDUCTIONS TO BE MADE IN COMPUTING TOTAL INCOME",
            "198-233",
            "",
        ],
        ["122", "A. General", "198", ""],
        ["122", "Deductions to be made in computing total income.", "198", "80A"],
        ["122", "Deductions to be made in computing total income.", "198", "80AB"],
        ["122", "Deductions to be made in computing total income.", "198", "80AC"],
        ["122", "Deductions to be made in computing total income.", "198", "80B"],
        ["[123-137]", "B. Deductions in respect of Certain Payments", "199", ""],
        [
            "123 [Read with Schedule XV]",
            "Deduction for life insurance premia, deferred annuity, contributions to provident fund, etc",
            "199",
            "80C",
        ],
        [
            "123 [Read with Schedule XV]",
            "Deduction for life insurance premia, deferred annuity, contributions to provident fund, etc",
            "199",
            "80CCC",
        ],
        [
            "123 [Read with Schedule XV]",
            "Deduction for life insurance premia, deferred annuity, contributions to provident fund, etc",
            "199",
            "80CCE",
        ],
        ["152", "Deduction in respect of royalty on patents.", "230", "80RRB"],
        ["152", "D. Deductions in respect of Other Incomes", "232", ""],
        ["153", "Deduction for interest on deposits.", "232", "80TTA 80TTB"],
        ["153", "E. Other Deductions", "233", ""],
    ]
    doc = SourceDocument(
        doc_id="doc-rowspan",
        sha256="b" * 64,
        filename="rowspan.json",
        metadata=BundleMetadata(
            statute_code="ITA_2025",
            statute_name="Income-tax Act, 2025",
            year=2025,
            effective_from=date(2026, 4, 1),
        ),
        blocks=[
            SourceBlock(
                block_id="#/tables/0",
                kind="table",
                label="table",
                table=TableData(grid=grid),
                page_no=12,
            )
        ],
    )
    manifests = build_manifests(doc)
    assert len(manifests) == 1
    manifest = manifests[0]
    manifest.classification = "comparative_mapping_table"
    manifest.confidence = 0.9
    result = parse_mapping_tables(doc, manifests)
    by_number = {m.new_section_number: m for m in result.mappings}

    # Section 122's merged cell spans four old-section rows; the leading
    # "A. General" sub-heading band row must not replace the real title.
    assert [ref.base for ref in by_number[122].old_refs] == ["80A", "80AB", "80AC", "80B"]
    assert by_number[122].title == "Deductions to be made in computing total income."
    assert by_number[122].mapping_type == "split"

    # Section 123 spans 80C, 80CCC and 80CCE (the reported 80C case).
    assert [ref.base for ref in by_number[123].old_refs] == ["80C", "80CCC", "80CCE"]
    assert by_number[123].remarks == "[Read with Schedule XV]"
    assert by_number[123].mapping_type == "split"
    evidence_lines = by_number[123].evidence.splitlines()
    assert len(evidence_lines) == 3
    assert [line.split(":", 1)[0] for line in evidence_lines] == ["row 9", "row 10", "row 11"]

    # Trailing sub-heading bands reuse the preceding section number with an
    # empty old cell; they must not wipe out the real mapping.
    assert [ref.base for ref in by_number[152].old_refs] == ["80RRB"]
    assert by_number[152].title == "Deduction in respect of royalty on patents."
    assert by_number[152].mapping_type == "direct"
    assert [ref.base for ref in by_number[153].old_refs] == ["80TTA", "80TTB"]
    assert by_number[153].title == "Deduction for interest on deposits."
    assert by_number[153].mapping_type == "split"


def test_mapping_uses_llm_column_roles_to_reorder_columns() -> None:
    from datetime import date

    from virtual_ca.models import (
        BundleMetadata,
        SourceBlock,
        SourceDocument,
        TableData,
    )

    grid = [
        ["OldSec", "Title", "Page", "NewSec"],
        ["35", "Expenditure on scientific research.", "160", "45"],
    ]
    doc = SourceDocument(
        doc_id="doc-roles",
        sha256="a" * 64,
        filename="roles.json",
        metadata=BundleMetadata(
            statute_code="ITA_2025",
            statute_name="Income-tax Act, 2025",
            year=2025,
            effective_from=date(2026, 4, 1),
        ),
        blocks=[
            SourceBlock(
                block_id="#/tables/0",
                kind="table",
                label="table",
                table=TableData(grid=grid),
                page_no=12,
            )
        ],
    )
    manifests = build_manifests(doc)
    assert len(manifests) == 1
    manifest = manifests[0]
    manifest.classification = "comparative_mapping_table"
    manifest.confidence = 0.9
    manifest.column_roles = {
        "new_col": 3,
        "old_col": 0,
        "title_col": 1,
        "page_col": 2,
    }
    result = parse_mapping_tables(doc, manifests)
    assert len(result.mappings) == 1
    mapping = result.mappings[0]
    assert mapping.new_section_id == "45"
    assert mapping.title == "Expenditure on scientific research."
    assert mapping.page_no == 160
    assert [ref.base for ref in mapping.old_refs] == ["35"]
    assert mapping.mapping_type == "direct"
