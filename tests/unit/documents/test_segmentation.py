"""Tests for baseline run-in section segmentation and hierarchy units."""

from __future__ import annotations

from pathlib import Path

from virtual_ca.documents.loader import SourceBundleLoader
from virtual_ca.documents.segmentation import (
    SubUnit,
    detect_chapters,
    detect_forms,
    detect_schedules,
    first_rule_region_boundary,
    resolve_sub_units,
    segment_bare_units,
    segment_rule_units,
    segment_sections,
    span_text,
    split_sub_units,
    stitch_chapter_titles,
)
from virtual_ca.models import SourceBlock

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def block(text: str, *, page_no: int | None = None, label: str = "text") -> SourceBlock:
    return SourceBlock(
        block_id=f"b-{abs(hash(text)) % 10**9}",
        kind="text",
        label=label,
        text=text,
        page_no=page_no,
    )


def test_detects_run_in_sections_with_titles_and_pages() -> None:
    blocks = [
        block(
            "PRELIMINARY Short title, extent and commencement. 1. (1) This Act may be called "
            "the Income-tax Act, 2025.",
            page_no=2,
            label="code",
        ),
        block("Definitions. 2. (1) In this Act, unless the context otherwise requires—", page_no=2),
        block(
            "...computed. Income from salaries. 3. (1) The income chargeable under the head "
            '"Salaries" shall be computed.',
            page_no=3,
        ),
        block(
            "...any sum received. Income from other sources. 4. (1) Where any sum is received "
            "by the assessee, it shall be deemed to be income.",
            page_no=3,
        ),
    ]
    result = segment_sections(blocks, expected=[1, 2, 3, 4])
    assert [span.section_id for span in result.sections] == ["1", "2", "3", "4"]
    assert [span.section_number for span in result.sections] == [1, 2, 3, 4]
    assert [span.page_no for span in result.sections] == [2, 2, 3, 3]
    assert "Short title, extent and commencement" in result.sections[0].title
    assert result.sections[1].title == "Definitions"
    assert result.sections[2].title == "Income from salaries"
    assert result.sections[3].title == "Income from other sources"
    # Mid-block split: section 3 starts inside block 2.
    assert result.sections[2].start_block == 2
    assert result.sections[2].start_offset > 0
    # Last section runs to the end of the last text block.
    assert result.sections[-1].end_block == 3
    assert result.sections[-1].end_offset == len(blocks[3].text or "")
    assert result.warnings == []


def test_section_start_without_recoverable_title_uses_number_fallback() -> None:
    blocks = [block("...deemed to be income. 5. (1) Where the sum is received by the assessee.")]
    result = segment_sections(blocks, expected=[5])
    assert [span.section_id for span in result.sections] == ["5"]
    assert result.sections[0].title == ""
    assert result.sections[0].start_offset > 0


def test_missing_expected_sections_reported() -> None:
    blocks = [block("Short title. 1. (1) This Act...")]
    result = segment_sections(blocks, expected=[1, 2, 3])
    assert len(result.sections) == 1
    assert "sections not detected: 2, 3" in result.warnings


def test_line_lead_number_first_headings_markdown_and_toc() -> None:
    blocks = [
        block("## 1. Short title, extent and commencement\n(1) This Act may be called..."),
        block("## 2. Definitions\nIn this Act, unless the context otherwise requires—"),
    ]
    result = segment_sections(blocks, expected=[1, 2])
    assert [span.section_id for span in result.sections] == ["1", "2"]
    assert result.sections[0].title == "Short title, extent and commencement"
    assert result.sections[1].title == "Definitions"


def test_toc_page_number_suffix_stripped_from_title() -> None:
    blocks = [block("1. Short title, extent and commencement. 5")]
    result = segment_sections(blocks)
    assert len(result.sections) == 1
    assert result.sections[0].title == "Short title, extent and commencement"


def test_duplicate_number_keeps_first_in_sequence() -> None:
    blocks = [
        block("1. Short title, extent and commencement. 5"),  # TOC row
        block("Short title, extent and commencement. 1. (1) This Act may be called..."),  # body
    ]
    result = segment_sections(blocks, expected=[1])
    assert len(result.sections) == 1
    assert result.sections[0].start_block == 0
    assert result.sections[0].title == "Short title, extent and commencement"
    assert any("duplicate" in warning for warning in result.warnings)


def test_out_of_sequence_candidates_skipped_with_expected() -> None:
    # Late false candidates (schedule list style) must not displace body
    # sections already matched in sequence.
    blocks = [
        block("Short title. 1. (1) This Act..."),
        block("Definitions. 2. (1) In this Act..."),
        block("MINERALS 1. Aluminium ores. 2. Apatite and phosphatic ores."),  # schedule list
    ]
    result = segment_sections(blocks, expected=[1, 2])
    assert [span.section_id for span in result.sections] == ["1", "2"]
    assert result.sections[0].start_block == 0
    assert result.sections[1].start_block == 1


def test_cross_reference_phrases_rejected() -> None:
    blocks = [
        block(
            "...deduction referred to in section 15. The provisions of this section shall apply."
        ),
        block("...as per Rule 15. (2) The provisions shall apply."),
    ]
    result = segment_sections(blocks, expected=[15])
    assert result.sections == []
    assert "sections not detected: 15" in result.warnings


def test_non_monotonic_candidate_dropped() -> None:
    blocks = [
        block("Definitions. 2. (1) In this Act..."),
        block("Short title. 1. (1) This Act..."),
    ]
    result = segment_sections(blocks)
    assert [span.section_id for span in result.sections] == ["2"]
    assert any("non-monotonic" in warning for warning in result.warnings)


def test_segment_sections_on_markdown_fixture() -> None:
    doc = SourceBundleLoader().load_file(FIXTURES / "markdown_only.md")
    result = segment_sections(doc.blocks)
    assert [span.section_id for span in result.sections] == ["1", "2"]
    assert result.sections[0].title == "Short title, extent and commencement"
    assert result.sections[1].title == "Definitions"


def test_alpha_suffixed_section_ids() -> None:
    blocks = [block("Deduction in respect of certain incomes. 80C. (1) Where the assessee...")]
    result = segment_sections(blocks)
    assert [span.section_id for span in result.sections] == ["80C"]
    assert result.sections[0].section_number is None


def test_bracket_annotated_heading_detected() -> None:
    blocks = [
        block(
            "Expenditure on scientific research. 45. (1)(a) A deduction shall be allowed "
            "for any expenditure."
        )
    ]
    result = segment_sections(blocks, expected=[45])
    assert [span.section_id for span in result.sections] == ["45"]
    assert result.sections[0].title == "Expenditure on scientific research"


def test_currency_fragment_not_a_title() -> None:
    blocks = [
        block(
            "An application for stay of demand shall be accompanied by a fee of "
            "\u20b9 500. Orders of Appellate Tribunal."
        )
    ]
    result = segment_sections(blocks, expected=[500])
    assert result.sections == []


def test_split_sub_units_mixed_hierarchy() -> None:
    text = (
        "Heads of income. 14. Save as otherwise provided, all income shall be classified "
        "under the following heads of income. Provided that nothing in this section shall "
        "affect the provisions of section 9. Explanation 1.-For the purposes of this "
        "section, income shall be computed in the manner prescribed."
    )
    lead, units = split_sub_units(text)
    assert "Save as otherwise provided" in lead
    assert [(u.kind, u.anchor) for u in units] == [("proviso", "1"), ("explanation", "1")]
    assert units[0].text.startswith("Provided that nothing")
    assert units[1].text.startswith("Explanation 1.-")


def test_split_sub_units_clauses_under_sub_sections() -> None:
    text = (
        "Salaries. 15. (1) The following income shall be chargeable: (a) any salary due; "
        "(b) any arrears. (2) The year of chargeability shall be the tax year. "
        "Provided that where the employer is a company, clause (a) shall not apply."
    )
    lead, units = split_sub_units(text)
    assert lead.startswith("Salaries. 15.")
    kinds = [(u.kind, u.anchor, u.parent_anchor) for u in units]
    assert kinds == [
        ("sub_section", "1", None),
        ("clause", "a", "s1"),
        ("clause", "b", "s1"),
        ("sub_section", "2", None),
        ("proviso", "1", None),
    ]


def test_split_sub_units_ignores_reference_parens() -> None:
    text = (
        "Computation. 10. (1) The income referred to in sub-section (2) and in "
        "sub-sections (5), (6) and (7) shall be included. (2) The amount shall be "
        "computed for the tax year (2025)."
    )
    _, units = split_sub_units(text)
    assert [(u.kind, u.anchor) for u in units] == [("sub_section", "1"), ("sub_section", "2")]
    # The "(2025)" year parenthetical never splits.
    assert all("2025" not in u.anchor for u in units)


def test_split_sub_units_without_markers() -> None:
    lead, units = split_sub_units("Plain text with no markers at all.")
    assert lead == "Plain text with no markers at all."
    assert units == []


def test_detect_chapters_and_schedules() -> None:
    blocks = [
        block("CHAPTER I PRELIMINARY", page_no=2),
        block("Short title. 1. (1) This Act may be called...", page_no=2),
        block("CHAPTER II BASIS OF CHARGE", page_no=3),
        block("Charge of income-tax. 4. (1) Where an assessee...", page_no=3),
        block("SCHEDULE I [See section 9(12)]", page_no=800),
        block("SCHEDULE II Rates", page_no=810),
    ]
    chapters = detect_chapters(blocks)
    assert [(c.roman, c.title) for c in chapters] == [
        ("I", "PRELIMINARY"),
        ("II", "BASIS OF CHARGE"),
    ]
    assert chapters[0].start_block == 0
    assert chapters[0].end_block == 2
    schedules = detect_schedules(blocks)
    assert [(s.roman, s.title) for s in schedules] == [
        ("I", "[See section 9(12)]"),
        ("II", "Rates"),
    ]
    assert schedules[0].end_block == 5


def test_span_text_extraction() -> None:
    blocks = [
        block("Start of section one. 1. (1) Body text.", page_no=2),
        block("Continued body text.", page_no=3),
        block("Next section. 2. (1) More.", page_no=3),
    ]
    text = span_text(
        blocks, start_block=0, start_offset=0, end_block=1, end_offset=len(blocks[1].text or "")
    )
    assert text == "Start of section one. 1. (1) Body text.\nContinued body text."
    mid = span_text(
        blocks, start_block=2, start_offset=0, end_block=2, end_offset=len(blocks[2].text or "")
    )
    assert mid == "Next section. 2. (1) More."


def test_segment_bare_units_uses_heading_blocks_and_gap_fill() -> None:
    blocks = [
        block("Short title, extent and commencement.", label="section_header"),
        block("1. (1) This Act may be called the Income-tax Act, 2025."),
        block("Definitions.", label="section_header"),
        block("(1) In this Act, unless the context otherwise requires-", label="list_item"),
        block("Charge of income-tax.", label="section_header"),
        block("3. (1) Where an assessee is chargeable to tax..."),
    ]
    result = segment_bare_units(blocks, expected=[1, 2, 3])
    assert [span.section_id for span in result.sections] == ["1", "2", "3"]
    assert [span.title.rstrip(".") for span in result.sections] == [
        "Short title, extent and commencement",
        "Definitions",
        "Charge of income-tax",
    ]
    assert [(span.start_block, span.end_block) for span in result.sections] == [
        (0, 2),
        (2, 4),
        (4, 5),
    ]
    assert result.warnings == []


def test_segment_bare_units_recovers_title_for_number_first_body_header() -> None:
    blocks = [
        block("Salaries.", label="section_header"),
        block('16. For the purposes of this Part, "salary" includes-', label="section_header"),
        block("(1) any salary due from an employer."),
    ]
    result = segment_bare_units(blocks, expected=[16])
    assert [span.section_id for span in result.sections] == ["16"]
    assert result.sections[0].title.rstrip(".") == "Salaries"
    assert result.sections[0].start_block == 0


def test_segment_bare_units_reports_missing_and_ignores_footnotes() -> None:
    blocks = [
        block("Short title.", label="section_header"),
        block("1. (1) This Act may be called..."),
        block("2. Omitted by the Finance Act, 2026.", label="footnote"),
    ]
    result = segment_bare_units(blocks, expected=[1, 2])
    assert [span.section_id for span in result.sections] == ["1"]
    assert any("sections not detected: 2" in warning for warning in result.warnings)


def test_segment_bare_units_region_boundary_excludes_trailing_schedule_and_finance_act() -> None:
    blocks = [
        block("Repeal and savings.", label="section_header"),
        block("536. (1) The Income-tax Act, 1961 is hereby repealed."),
        block("THE FIRST SCHEDULE", label="section_header"),
        block("Rates of income-tax."),
        block("THE FINANCE ACT, 2026", label="section_header"),
        block("1. (1) This Act may be called the Finance Act, 2026."),
    ]
    schedules = detect_schedules(blocks)
    assert [(span.roman, span.start_block) for span in schedules] == [("I", 2)]

    result = segment_bare_units(blocks, expected=[536], region_end_block=schedules[0].start_block)
    assert [span.section_id for span in result.sections] == ["536"]
    span = result.sections[0]
    assert span.end_block < schedules[0].start_block
    text = span_text(
        blocks,
        start_block=span.start_block,
        start_offset=span.start_offset,
        end_block=span.end_block,
        end_offset=span.end_offset,
    )
    assert "Income-tax Act, 1961 is hereby repealed" in text
    assert "Rates of income-tax" not in text
    assert "Finance Act, 2026" not in text


def test_segment_sections_region_boundary_excludes_trailing_schedule() -> None:
    blocks = [
        block("Repeal and savings. 536. (1) The Income-tax Act, 1961 is hereby repealed."),
        block("THE FIRST SCHEDULE", label="section_header"),
        block("Rates of income-tax."),
        block("1. (1) This Act may be called the Finance Act, 2026."),
    ]
    schedules = detect_schedules(blocks)
    assert schedules[0].start_block == 1
    result = segment_sections(blocks, expected=[536], region_end_block=schedules[0].start_block)
    assert [span.section_id for span in result.sections] == ["536"]
    span = result.sections[0]
    assert span.end_block < schedules[0].start_block
    text = span_text(
        blocks,
        start_block=span.start_block,
        start_offset=span.start_offset,
        end_block=span.end_block,
        end_offset=span.end_offset,
    )
    assert "Income-tax Act, 1961 is hereby repealed" in text
    assert "Finance Act, 2026" not in text


def test_segment_rule_units_detects_rules_forms_and_region_boundary() -> None:
    blocks = [
        block(
            "1. Short title and commencement.-(1) These rules may be called the Income-tax "
            "Rules, 2026."
        ),
        block("(2) They shall come into force on the 1st April, 2026.", label="list_item"),
        block("2. Definitions.- (1) In these rules, unless the context otherwise requires,-"),
        block('(a) "Act" means the Income-tax Act, 2025;', label="list_item"),
        block("3. Computation of income.- (1) The income shall be computed as follows."),
        block("FORM NO. 3CD", label="section_header"),
        block("Form body text."),
    ]
    boundary = first_rule_region_boundary(blocks)
    assert boundary == 5
    result = segment_rule_units(blocks, region_end_block=boundary)
    assert [span.section_id for span in result.sections] == ["1", "2", "3"]
    assert [span.section_number for span in result.sections] == [1, 2, 3]
    assert [span.title for span in result.sections] == [
        "Short title and commencement",
        "Definitions",
        "Computation of income",
    ]
    assert result.warnings == []

    forms = detect_forms(blocks)
    assert [(form.form_no, form.start_block, form.end_block) for form in forms] == [("3CD", 5, 6)]
    assert forms[0].title == "FORM NO. 3CD"


def test_segment_rule_units_gap_fills_title_only_candidates() -> None:
    blocks = [
        block("1. Short title.- (1) These rules may be called the Income-tax Rules, 2026."),
        block("Definitions.- In these rules, unless the context otherwise requires,-"),
        block("3. Computation of income.- (1) Income shall be computed as follows."),
    ]
    result = segment_rule_units(blocks)
    assert [span.section_id for span in result.sections] == ["1", "2", "3"]
    assert [span.title for span in result.sections] == [
        "Short title",
        "Definitions",
        "Computation of income",
    ]


def test_first_rule_region_boundary_recognizes_appendix() -> None:
    blocks = [
        block("1. Short title.- (1) Rule body."),
        block("APPENDIX I", label="section_header"),
        block("Appendix body."),
    ]
    assert first_rule_region_boundary(blocks) == 1
    assert first_rule_region_boundary([block("1. Short title.- (1) Rule body.")]) is None


def test_stitch_chapter_titles_from_following_all_caps_block() -> None:
    blocks = [
        block("CHAPTER I", label="section_header"),
        block("PRELIMINARY", label="section_header"),
        block("Short title. 1. (1) This Act..."),
    ]
    chapters = detect_chapters(blocks)
    assert chapters[0].title == ""
    stitched = stitch_chapter_titles(blocks, chapters)
    assert stitched[0].title == "PRELIMINARY"


def test_split_sub_units_nested_roman_clauses() -> None:
    text = (
        "Computation. 10. (1) The amount: (a) first item; (i) sub item; (ii) next sub item; "
        "(b) second item. (2) Other."
    )
    lead, units = split_sub_units(text)
    assert lead == "Computation. 10."
    assert [(u.kind, u.anchor, u.parent_anchor) for u in units] == [
        ("sub_section", "1", None),
        ("clause", "a", "s1"),
        ("clause", "i", "s1-a"),
        ("clause", "ii", "s1-a"),
        ("clause", "b", "s1"),
        ("sub_section", "2", None),
    ]


def test_resolve_sub_units_unique_uids_and_latest_parent_identity() -> None:
    units = [
        SubUnit(kind="sub_section", anchor="1", text="(1) One"),
        SubUnit(kind="sub_section", anchor="1", text="(1) Duplicate"),
        SubUnit(kind="clause", anchor="a", parent_anchor="s1", text="(a) item"),
        SubUnit(kind="clause", anchor="i", parent_anchor="s1-a", text="(i) sub"),
        SubUnit(kind="clause", anchor="a", parent_anchor="s1", text="(a) duplicate"),
        SubUnit(kind="proviso", anchor="1", text="Provided that..."),
        SubUnit(kind="proviso", anchor="1", text="Provided further that..."),
    ]
    resolved = resolve_sub_units("ITA_2025", "10", "ITA_2025:SEC:10", units)
    assert [(item.entity_type, item.uid, item.parent_uid) for item in resolved] == [
        ("subsection", "ITA_2025:SUB:10-1", "ITA_2025:SEC:10"),
        ("subsection", "ITA_2025:SUB:10-1-2", "ITA_2025:SEC:10"),
        ("subsection", "ITA_2025:SUB:10-1-2-a", "ITA_2025:SUB:10-1-2"),
        ("subsection", "ITA_2025:SUB:10-1-2-a-i", "ITA_2025:SUB:10-1-2-a"),
        ("subsection", "ITA_2025:SUB:10-1-2-a-2", "ITA_2025:SUB:10-1-2"),
        ("proviso", "ITA_2025:PROV:10-1", "ITA_2025:SEC:10"),
        ("proviso", "ITA_2025:PROV:10-1-2", "ITA_2025:SEC:10"),
    ]


def test_detect_schedules_recognizes_ordinal_and_roman_headings() -> None:
    blocks = [
        block("THE FIRST SCHEDULE", label="section_header"),
        block("Rates of income-tax."),
        block("SCHEDULE XVI", label="section_header"),
        block("Rules for computation."),
    ]
    spans = detect_schedules(blocks)
    assert [(span.roman, span.start_block, span.end_block) for span in spans] == [
        ("I", 0, 2),
        ("XVI", 2, 3),
    ]


def test_detect_schedules_dedupes_repeated_roman_and_ignores_prose_ordinals() -> None:
    blocks = [
        block("SCHEDULE I", label="section_header"),
        block("First schedule body."),
        block("THE FIRST SCHEDULE", label="section_header"),
        block("The Second Schedule to Sixth Schedule relating to Customs."),
        block("SCHEDULE II", label="section_header"),
        block("Second schedule body."),
    ]
    spans = detect_schedules(blocks)
    assert [(span.roman, span.start_block) for span in spans] == [("I", 0), ("II", 4)]
