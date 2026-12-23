"""Baseline run-in section segmentation (deterministic, LLM-free).

Detects Act-style section headings in canonical text blocks:

- **Run-in (title before number):** ``Title. N. (1)`` / ``Title. N.`` where the
  title is the sentence immediately preceding the section number. Titles that
  are cross-reference phrases (``...in section 15. The...``) are rejected via a
  banned-word check, and ``N.`` must be followed by ``(1)`` or a capitalized
  word (which excludes ``...in section 162. (11) In...`` style citations).
- **Line-lead (number before title):** ``N. Title`` at the start of a line
  (table-of-contents rows, Markdown ``## N. Title`` headings).

An optional ``expected`` sequence of section numbers (e.g. ``1..536`` for the
2025 Act) acts as a hard acceptance filter and drives the missing-coverage
report. Candidate selection is a greedy sequence alignment over position
order: for each expected number, the **first** candidate at or after the
previous selection is kept, so table-of-contents rows, schedule mineral
lists, and cross-references with out-of-sequence numbers are skipped instead
of displacing the real body headings. Without ``expected``, candidates are
kept in strictly increasing first-occurrence order. Proviso/explanation
sub-splitting is provided separately via ``split_sub_units``.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import Field

from virtual_ca.models import EntityType, SourceBlock, SubSectionKind, _Model

_TITLE_BEFORE_NUM_RE = re.compile(
    r"(?<![\w.])(?P<num>\d{1,3}[A-Z]{0,2})\.[ \t\xad]*"
    r"(?=\([ \t]*1[ \t]*\)[ \t]*(?:[A-Z(])|[ \t]*[A-Z]|\[[ \t]*Read with)"
)
_LINE_LEAD_NUM_RE = re.compile(
    r"(?m)(?:^|\n)\s*[#]*\s*(?P<num>\d{1,3}[A-Z]{0,2})\.\s*(?P<title>[A-Z][^\n(]{1,150})"
)
_TITLE_BEFORE_RE = re.compile(r"(?:^|\n|[.;]\s)(?P<title>[^\n.;]{1,150})$")
_TRAILING_PAGE_REF = re.compile(r"\s*\d{1,4}\s*$")
_TOC_PAGE_SUFFIX_RE = re.compile(r"(?:\.{2,}|\t|\s{2,})\s*\d{1,4}\s*$")


def _strip_toc_page_suffix(title: str) -> str:
    return _TOC_PAGE_SUFFIX_RE.sub("", title)


_BANNED_TITLE_WORDS = frozenset(
    {
        "section",
        "sections",
        "sub-section",
        "subsection",
        "rule",
        "rules",
        "schedule",
        "chapter",
        "clause",
        "article",
        "form",
        "annexure",
        "appendix",
        "page",
        "pages",
    }
)


class SectionSpan(_Model):
    """One detected section with position anchors over the block sequence.

    ``start_block``/``start_offset`` and ``end_block``/``end_offset`` bound the
    section's text (offset = character index within that block's text). The
    final section ends at the end of the last text block.
    """

    section_id: str
    section_number: int | None = None
    title: str = ""
    page_no: int | None = None
    start_block: int
    start_offset: int
    end_block: int
    end_offset: int


class SegmentationResult(_Model):
    """Ordered section spans plus deterministic warnings (coverage/monotonicity)."""

    sections: list[SectionSpan] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


@dataclass
class _Candidate:
    block: int
    start: int
    end: int
    num: str
    num_base: int
    title: str


def segment_sections(
    blocks: Sequence[SourceBlock],
    *,
    expected: Sequence[int] | None = None,
    region_end_block: int | None = None,
) -> SegmentationResult:
    """Detect run-in/line-lead section headings across text blocks.

    ``region_end_block`` (exclusive) bounds the section region so trailing
    Schedules/Appendices are not absorbed into the last section span.
    """
    expected_list: list[int] | None = None
    expected_set: set[int] | None = None
    if expected:
        expected_list = [int(value) for value in expected]
        expected_set = set(expected_list)

    warnings: list[str] = []
    collected: list[_Candidate] = []
    end = region_end_block if region_end_block is not None else len(blocks)
    text_positions = [
        (index, block)
        for index, block in enumerate(blocks[:end])
        if block.kind == "text" and block.text
    ]
    for index, block in text_positions:
        text = block.text or ""
        for match in _TITLE_BEFORE_NUM_RE.finditer(text):
            num_str = match.group("num")
            num_base = _num_base(num_str)
            if expected_set is not None and num_base not in expected_set:
                continue
            before = _title_before(text, match.start())
            if before is not None:
                collected.append(
                    _Candidate(index, before[0], match.end(), num_str, num_base, before[1])
                )
                continue
            # ". N. (1)" structure with no recoverable title sentence.
            if re.match(r"\s*\(\s*1\s*\)\s*[A-Z]", text[match.end() :]):
                collected.append(
                    _Candidate(index, match.start(), match.end(), num_str, num_base, "")
                )
        for match in _LINE_LEAD_NUM_RE.finditer(text):
            num_str = match.group("num")
            num_base = _num_base(num_str)
            if expected_set is not None and num_base not in expected_set:
                continue
            title = match.group("title").strip()
            title = _TRAILING_PAGE_REF.sub("", title).rstrip(" .")
            if not _valid_title(title):
                continue
            collected.append(
                _Candidate(index, match.start("num"), match.end("num"), num_str, num_base, title)
            )

    collected.sort(key=lambda candidate: (candidate.block, candidate.start))
    duplicate_count = len(collected) - len({candidate.num_base for candidate in collected})

    spans: list[SectionSpan] = []
    chosen: list[_Candidate] = []
    previous: _Candidate | None = None
    if expected_list is not None:
        pointer = 0
        for candidate in collected:
            while pointer < len(expected_list) and expected_list[pointer] < candidate.num_base:
                pointer += 1
            if pointer < len(expected_list) and expected_list[pointer] == candidate.num_base:
                chosen.append(candidate)
                pointer += 1
    else:
        for candidate in collected:
            if previous is not None and candidate.num_base <= previous.num_base:
                warnings.append(
                    f"dropped non-monotonic section candidate {candidate.num!r} "
                    f"(block {candidate.block}) after section {previous.num!r}"
                )
                continue
            chosen.append(candidate)
            previous = candidate
    for candidate in chosen:
        if spans:
            spans[-1].end_block = candidate.block
            spans[-1].end_offset = candidate.start
        spans.append(
            SectionSpan(
                section_id=candidate.num,
                section_number=(
                    candidate.num_base if re.fullmatch(r"\d+", candidate.num) else None
                ),
                title=candidate.title,
                page_no=blocks[candidate.block].page_no,
                start_block=candidate.block,
                start_offset=candidate.start,
                end_block=candidate.block,
                end_offset=candidate.end,
            )
        )
    if spans and text_positions:
        last_block_index, last_block = text_positions[-1]
        spans[-1].end_block = last_block_index
        spans[-1].end_offset = len(last_block.text or "")
    if duplicate_count:
        warnings.append(f"ignored {duplicate_count} duplicate/out-of-sequence section candidate(s)")
    if expected_list is not None:
        chosen_numbers = {candidate.num_base for candidate in chosen}
        missing = [number for number in expected_list if number not in chosen_numbers]
        if missing:
            shown = ", ".join(str(number) for number in missing[:20])
            suffix = "" if len(missing) <= 20 else f" (+{len(missing) - 20} more)"
            warnings.append(f"sections not detected: {shown}{suffix}")
    return SegmentationResult(sections=spans, warnings=warnings)


def _num_base(num_str: str) -> int:
    digits = re.match(r"\d+", num_str)
    return int(digits.group()) if digits else 0


def _title_before(text: str, pos: int) -> tuple[int, str] | None:
    """Extract the title sentence immediately preceding ``pos``, if valid."""
    prefix = text[:pos].rstrip()
    if prefix.endswith("."):
        prefix = prefix[:-1]
    match = _TITLE_BEFORE_RE.search(prefix)
    if match is not None:
        title = match.group("title").strip()
        if _valid_title(title):
            return match.start("title"), title
    # Fallback: last valid uppercase-starting suffix fragment. Handles blocks
    # that begin mid-sentence of the previous unit (e.g. "…ads of income
    # Heads of income 13. Save as...").
    for candidate in re.finditer(r"(?<![A-Za-z0-9])[A-Z][^.;\n]{1,149}$", prefix):
        title = candidate.group(0).strip()
        if _valid_title(title):
            return candidate.start(), title
    return None


def _valid_title(title: str) -> bool:
    if len(title) < 2 or len(title) > 150:
        return False
    if not title[0].isupper():
        return False
    # Statutory titles end with a letter or a closing bracket; trailing
    # currency signs/punctuation betray prose fragments ("...fee of ₹").
    if not (title[-1].isalpha() or title[-1] in ")"):
        return False
    words = re.findall(r"[A-Za-z]+", title)
    if not words:
        return False
    if {word.lower() for word in words} & _BANNED_TITLE_WORDS:
        return False
    # Reject 1-word titles under 6 chars ("Rs.", "See", ...) which are almost
    # always cross-reference/money fragments, not statutory titles.
    return " " in title or len(title) >= 6


# ---------------------------------------------------------------------------
# Sub-unit splitting (sub-sections, provisos, explanations, clauses)
# ---------------------------------------------------------------------------

_SUB_SECTION_MARKER_RE = re.compile(
    r"(?:^|[\n.;:\-\u2013\u2014\u2026]\s*)(?P<marker>\(\d{1,3}\))(?=\s*(?:[A-Z\"\u2018(]))"
)
_PROVISO_MARKER_RE = re.compile(
    r"(?:^|[\n.;\-\u2013\u2014]\s*)(?P<marker>Provided(?:\s+(?:also|further))?\s+that)\b",
    re.IGNORECASE,
)
_EXPLANATION_MARKER_RE = re.compile(
    r"(?:^|[\n.;\-\u2013\u2014]\s*)(?P<marker>Explanations?\s*\d*\s*[\u2014.-])",
    re.IGNORECASE,
)
_CLAUSE_MARKER_RE = re.compile(
    r"(?:^|[\n.;:,\-\u2013\u2014\u2026]\s*)(?P<marker>\([a-z]+\))(?=\s*[A-Za-z\"\u2018])"
)


_MARKER_PATTERNS: tuple[tuple[re.Pattern[str], SubSectionKind], ...] = (
    (_SUB_SECTION_MARKER_RE, "sub_section"),
    (_PROVISO_MARKER_RE, "proviso"),
    (_EXPLANATION_MARKER_RE, "explanation"),
    (_CLAUSE_MARKER_RE, "clause"),
)


class SubUnit(_Model):
    """One child unit of a section (sub-section/proviso/explanation/clause)."""

    kind: SubSectionKind
    anchor: str
    text: str
    parent_anchor: str | None = None


@dataclass(frozen=True)
class ResolvedSubUnit:
    """A sub-unit with its unique deterministic UID and parent UID."""

    unit: SubUnit
    entity_type: EntityType
    uid: str
    parent_uid: str


def resolve_sub_units(
    statute_code: str,
    section_id: str,
    section_uid: str,
    units: Sequence[SubUnit],
) -> list[ResolvedSubUnit]:
    """Assign unique, deterministic UIDs to a section's ordered sub-units.

    Bare-act/rules extraction can repeat the same marker within one section
    (repeated nested lists, amended/prior text, or a container marker missed
    by the splitter). Repeated identities get a deterministic ``-2``, ``-3``
    suffix; children resolve their parent against the latest matching unit so
    ``parent_uid`` always references an existing node.
    """
    from virtual_ca.documents.normalize import make_uid

    resolved: list[ResolvedSubUnit] = []
    used_uids: set[str] = set()
    last_uid_by_chain: dict[str, str] = {}
    last_prefix_by_chain: dict[str, str] = {}
    for unit in units:
        uid_type: str
        entity_type: EntityType
        if unit.kind == "proviso":
            uid_type, entity_type = "PROV", "proviso"
            chain_base = f"p{unit.anchor}"
        elif unit.kind == "explanation":
            uid_type, entity_type = "EXPL", "explanation"
            chain_base = f"e{unit.anchor}"
        elif unit.kind == "sub_section":
            uid_type, entity_type = "SUB", "subsection"
            chain_base = f"s{unit.anchor}"
        else:
            uid_type, entity_type = "SUB", "subsection"
            chain_base = (
                unit.anchor if unit.parent_anchor is None else f"{unit.parent_anchor}-{unit.anchor}"
            )
        parent_prefix: str | None
        if unit.parent_anchor is None:
            parent_uid = section_uid
            parent_prefix = None
        else:
            known_uid = last_uid_by_chain.get(unit.parent_anchor)
            parent_prefix = last_prefix_by_chain.get(unit.parent_anchor)
            if known_uid is None or parent_prefix is None:
                fallback_uid, fallback_prefix = _fallback_parent_identity(
                    statute_code, section_id, unit.parent_anchor
                )
                if known_uid is None:
                    known_uid = fallback_uid
                if parent_prefix is None:
                    parent_prefix = fallback_prefix
            parent_uid = known_uid
        if unit.kind == "clause":
            base_norm = unit.anchor if parent_prefix is None else f"{parent_prefix}-{unit.anchor}"
        else:
            base_norm = unit.anchor
        norm = base_norm
        suffix = 2
        while True:
            uid = make_uid(statute_code, uid_type, f"{section_id}-{norm}")
            if uid not in used_uids:
                break
            norm = f"{base_norm}-{suffix}"
            suffix += 1
        used_uids.add(uid)
        if unit.kind == "proviso":
            prefix = f"p{norm}"
        elif unit.kind == "explanation":
            prefix = f"e{norm}"
        else:
            prefix = norm
        last_uid_by_chain[chain_base] = uid
        last_prefix_by_chain[chain_base] = prefix
        resolved.append(
            ResolvedSubUnit(
                unit=unit,
                entity_type=entity_type,
                uid=uid,
                parent_uid=parent_uid,
            )
        )
    return resolved


def _fallback_parent_identity(
    statute_code: str, section_id: str, parent_anchor: str
) -> tuple[str, str]:
    """Resolve a parent anchor when the parent unit itself is absent."""
    from virtual_ca.documents.normalize import make_uid

    match = re.fullmatch(r"([pse])(\d+)", parent_anchor)
    if match is not None:
        prefix, number = match.groups()
        if prefix == "p":
            return make_uid(statute_code, "PROV", f"{section_id}-{number}"), parent_anchor
        if prefix == "e":
            return make_uid(statute_code, "EXPL", f"{section_id}-{number}"), parent_anchor
        return make_uid(statute_code, "SUB", f"{section_id}-{number}"), number
    prefix_key = (
        parent_anchor[1:]
        if parent_anchor.startswith("s") and "-" in parent_anchor
        else parent_anchor
    )
    return make_uid(statute_code, "SUB", f"{section_id}-{prefix_key}"), prefix_key


def split_sub_units(text: str) -> tuple[str, list[SubUnit]]:
    """Split section text into a lead part plus ordered child units.

    Markers must sit at sentence starts (``. (1)``, ``; (a)``, ``Provided
    that``, ``Explanation 1.—``) so cross-references like ``sub-section (2)``
    or ``section 162. (11) In...`` only split where a unit genuinely begins.
    Nested clause lists (letter clauses with roman sub-clauses, e.g. ``(a)``
    then ``(i)``/``(ii)``) carry the enclosing clause chain in
    ``parent_anchor`` (``s1-a``) so units stay uniquely addressable.
    """
    markers: list[tuple[int, int, SubSectionKind, str]] = []
    for pattern, kind in _MARKER_PATTERNS:
        for match in pattern.finditer(text):
            if kind == "clause" and not _clause_marker_is_valid(text, match):
                continue
            markers.append(
                (match.start("marker"), match.end("marker"), kind, match.group("marker"))
            )
    markers.sort(key=lambda entry: (entry[0], entry[1], entry[2]))
    if not markers:
        return text.strip(), []
    lead = text[: markers[0][0]].strip()
    units: list[SubUnit] = []
    current_container: str | None = None
    proviso_count = 0
    explanation_count = 0
    # Active clause state for the current sub-section/proviso/explanation.
    top_clause_anchor: str | None = None
    top_clause_chain: str | None = None
    top_clause_is_roman = False
    last_letter: str | None = None
    for index, (start, _marker_end, kind, marker) in enumerate(markers):
        end = markers[index + 1][0] if index + 1 < len(markers) else len(text)
        body = text[start:end].strip()
        if kind == "proviso":
            proviso_count += 1
            anchor = str(proviso_count)
            current_container = f"p{anchor}"
            top_clause_anchor = top_clause_chain = None
            top_clause_is_roman = False
            last_letter = None
            units.append(SubUnit(kind="proviso", anchor=anchor, text=body))
            continue
        if kind == "explanation":
            explanation_count += 1
            anchor = str(explanation_count)
            current_container = f"e{anchor}"
            top_clause_anchor = top_clause_chain = None
            top_clause_is_roman = False
            last_letter = None
            units.append(SubUnit(kind="explanation", anchor=anchor, text=body))
            continue
        if kind == "sub_section":
            anchor = marker.strip("()")
            current_container = f"s{anchor}"
            top_clause_anchor = top_clause_chain = None
            top_clause_is_roman = False
            last_letter = None
            units.append(SubUnit(kind=kind, anchor=anchor, text=body))
            continue
        # Clause or sub-clause marker.
        anchor = marker.strip("()")
        roman = _is_roman_clause(anchor)
        if top_clause_anchor is None:
            parent_anchor = current_container
            top_clause_anchor = anchor
            top_clause_chain = _clause_chain(current_container, anchor)
            top_clause_is_roman = roman
            if len(anchor) == 1:
                last_letter = anchor
        elif roman and top_clause_is_roman:
            # Roman list at container level: (i), (ii), (iii) are siblings.
            parent_anchor = current_container
            top_clause_anchor = anchor
            top_clause_chain = _clause_chain(current_container, anchor)
        elif roman and (
            last_letter is not None and len(anchor) == 1 and _is_next_letter(last_letter, anchor)
        ):
            # After letter clauses a..h, "(i)" is the 9th letter clause, not i.
            parent_anchor = current_container
            top_clause_anchor = anchor
            top_clause_chain = _clause_chain(current_container, anchor)
            top_clause_is_roman = False
            last_letter = anchor
        elif roman:
            # Nested roman sub-clause under the active clause, e.g. (a)(i)/(ii).
            parent_anchor = top_clause_chain or current_container
        else:
            parent_anchor = current_container
            top_clause_anchor = anchor
            top_clause_chain = _clause_chain(current_container, anchor)
            top_clause_is_roman = False
            if len(anchor) == 1:
                last_letter = anchor
        units.append(SubUnit(kind="clause", anchor=anchor, text=body, parent_anchor=parent_anchor))
    return lead, units


def _clause_chain(container: str | None, anchor: str) -> str:
    return f"{container}-{anchor}" if container else anchor


def _is_next_letter(last: str, candidate: str) -> bool:
    return len(last) == 1 and len(candidate) == 1 and ord(candidate) == ord(last) + 1


_ROMAN_CLAUSES = frozenset(
    {
        "i",
        "ii",
        "iii",
        "iv",
        "v",
        "vi",
        "vii",
        "viii",
        "ix",
        "x",
        "xi",
        "xii",
        "xiii",
        "xiv",
        "xv",
        "xvi",
        "xvii",
        "xviii",
        "xix",
        "xx",
        "xxi",
        "xxii",
        "xxiii",
        "xxiv",
        "xxv",
        "xxvi",
        "xxvii",
        "xxviii",
        "xxix",
        "xxx",
    }
)


def _is_roman_clause(anchor: str) -> bool:
    return anchor in _ROMAN_CLAUSES


def _clause_marker_is_valid(text: str, match: re.Match[str]) -> bool:
    """Reject clause markers that are references in a list, not unit starts."""
    remainder = text[match.end("marker") :]
    if re.match(r"\s*(?:[,;.)]|(?:and|or)\s*\()", remainder):
        return False
    prefix = text[: match.start("marker")]
    return not re.search(
        r"\b(?:sub-?clauses?|clauses?|items?|sub-?sections?|sections?|rules?)\s*"
        r"(?:\([a-z0-9]+\)\s*[,;]?\s*)*$",
        prefix,
        re.IGNORECASE,
    )


# ---------------------------------------------------------------------------
# Chapters and schedules (line-anchored spans)
# ---------------------------------------------------------------------------


class ChapterSpan(_Model):
    """One ``CHAPTER <roman>`` heading span over the block sequence."""

    roman: str
    title: str = ""
    start_block: int
    start_offset: int
    end_block: int
    end_offset: int
    page_no: int | None = None


class ScheduleSpan(_Model):
    """One ``SCHEDULE <roman>`` heading span over the block sequence."""

    roman: str
    title: str = ""
    start_block: int
    start_offset: int
    end_block: int
    end_offset: int
    page_no: int | None = None


_CHAPTER_HEADING_RE = re.compile(r"(?m)^\s*CHAPTER\s+([IVXLCDM]{1,8})\b(.*)$")
_SCHEDULE_HEADING_RE = re.compile(r"(?m)^\s*SCHEDULE\s+([IVXLCDM]{1,8})\b(.*)$")
_ORDINAL_SCHEDULES: dict[str, str] = {
    "FIRST": "I",
    "SECOND": "II",
    "THIRD": "III",
    "FOURTH": "IV",
    "FIFTH": "V",
    "SIXTH": "VI",
    "SEVENTH": "VII",
    "EIGHTH": "VIII",
    "NINTH": "IX",
    "TENTH": "X",
    "ELEVENTH": "XI",
    "TWELFTH": "XII",
    "THIRTEENTH": "XIII",
    "FOURTEENTH": "XIV",
    "FIFTEENTH": "XV",
    "SIXTEENTH": "XVI",
}
_ORDINAL_SCHEDULE_RE = re.compile(
    r"(?m)^\s*(?:THE\s+)?(?P<ordinal>" + "|".join(_ORDINAL_SCHEDULES) + r")\s+SCHEDULE\b(.*)$"
)


def span_text(
    blocks: Sequence[SourceBlock],
    *,
    start_block: int,
    start_offset: int,
    end_block: int,
    end_offset: int,
) -> str:
    """Extract the text covered by positional span anchors."""
    parts: list[str] = []
    for index in range(start_block, end_block + 1):
        block = blocks[index]
        if block.kind != "text" or not block.text:
            continue
        text = block.text
        begin = start_offset if index == start_block else 0
        stop = end_offset if index == end_block else len(text)
        parts.append(text[begin:stop])
    return "\n".join(part for part in parts if part.strip())


def _close_heading_spans(
    blocks: Sequence[SourceBlock],
    text_positions: Sequence[tuple[int, SourceBlock]],
    starts: list[tuple[int, int, str, str]],
) -> list[tuple[int, int, int, int, str, str, int | None]]:
    if not starts:
        return []
    spans: list[tuple[int, int, int, int, str, str, int | None]] = []
    for position, (index, offset, roman, title) in enumerate(starts):
        if position + 1 < len(starts):
            end_index, end_offset = starts[position + 1][0], starts[position + 1][1]
        elif text_positions:
            end_index, last_block = text_positions[-1]
            end_offset = len(last_block.text or "")
        else:
            end_index, end_offset = index, offset
        spans.append((index, offset, end_index, end_offset, roman, title, blocks[index].page_no))
    return spans


def _heading_spans(
    blocks: Sequence[SourceBlock],
    pattern: re.Pattern[str],
    *,
    max_title: int = 200,
) -> list[tuple[int, int, int, int, str, str, int | None]]:
    """Raw heading spans: ``(start_block, start_offset, end_block, end_offset,
    roman, title, page_no)`` for line-anchored ``CHAPTER``/``SCHEDULE`` lines."""
    text_positions = [
        (index, block) for index, block in enumerate(blocks) if block.kind == "text" and block.text
    ]
    starts: list[tuple[int, int, str, str]] = []
    for index, block in text_positions:
        for match in pattern.finditer(block.text or ""):
            roman = match.group(1).upper()
            title = match.group(2).strip().strip(".-").strip()[:max_title]
            starts.append((index, match.start(1), roman, title))
    return _close_heading_spans(blocks, text_positions, starts)


def detect_chapters(blocks: Sequence[SourceBlock]) -> list[ChapterSpan]:
    """Detect ``CHAPTER <roman>`` heading spans in reading order."""
    return [
        ChapterSpan(
            roman=roman,
            title=title,
            start_block=start_block,
            start_offset=start_offset,
            end_block=end_block,
            end_offset=end_offset,
            page_no=page_no,
        )
        for start_block, start_offset, end_block, end_offset, roman, title, page_no in _heading_spans(
            blocks, _CHAPTER_HEADING_RE
        )
    ]


def detect_schedules(blocks: Sequence[SourceBlock]) -> list[ScheduleSpan]:
    """Detect ``SCHEDULE <roman>`` / ordinal (``THE FIRST SCHEDULE``) heading spans."""
    text_positions = [
        (index, block) for index, block in enumerate(blocks) if block.kind == "text" and block.text
    ]
    starts: list[tuple[int, int, str, str]] = []
    for index, block in text_positions:
        text = block.text or ""
        for match in _SCHEDULE_HEADING_RE.finditer(text):
            title = match.group(2).strip().strip(".-").strip()[:200]
            starts.append((index, match.start(1), match.group(1).upper(), title))
        for match in _ORDINAL_SCHEDULE_RE.finditer(text):
            roman = _ORDINAL_SCHEDULES[match.group("ordinal").upper()]
            title = match.group(2).strip().strip(".-").strip()[:200]
            starts.append((index, match.start("ordinal"), roman, title))
    starts.sort(key=lambda start: (start[0], start[1]))
    unique_starts: list[tuple[int, int, str, str]] = []
    seen_romans: set[str] = set()
    for start in starts:
        if start[2] in seen_romans:
            continue
        seen_romans.add(start[2])
        unique_starts.append(start)
    return [
        ScheduleSpan(
            roman=roman,
            title=title,
            start_block=start_block,
            start_offset=start_offset,
            end_block=end_block,
            end_offset=end_offset,
            page_no=page_no,
        )
        for start_block, start_offset, end_block, end_offset, roman, title, page_no in _close_heading_spans(
            blocks, text_positions, unique_starts
        )
    ]


# ---------------------------------------------------------------------------
# Bare-act / rules unit segmentation (number may be absent from the heading)
# ---------------------------------------------------------------------------

_NUM_FIRST_HEADER_RE = re.compile(r"^\s*(?P<num>\d{1,3}[A-Z]{0,2})\.\s+(?P<title>.{1,150})$")
_ALL_CAPS_RE = re.compile(r"^[A-Z0-9][A-Z0-9 .&,()/'\u2018-\u2019-]{1,150}$")
_LINE_LEAD_RULE_RE = re.compile(
    r"(?m)^\s*[#]*\s*(?P<num>\d{1,3}[A-Z]{0,2})\.\s+"
    r"(?P<title>[A-Z][^\n]{2,400}?)[.:]?\s*-+\s*(?=(?:\(\s*\d)|[A-Z]|$)"
)
_RULE_TITLE_RE = re.compile(r"^(?P<title>[A-Z][^\n]{2,400}?)[.:]?\s*-+\s*(?=(?:\(\s*\d)|[A-Z]|$)")
_RULE_PLAIN_HEADING_RE = re.compile(
    r"^\s*(?P<num>\d{1,3}[A-Z]{0,2})\.\s+(?P<title>[A-Z][^\n:;]{2,200})\.\s*$"
)
_RULE_BODY_TITLE_PREFIXES = (
    "for the purposes",
    "any funds",
    "every applicant",
    "the board",
    "the principal",
    "a project shall",
    "a unit shall",
)
_FORM_HEADING_RE = re.compile(r"^\s*FORM\s+NO\.?\s*(?P<no>\d{1,3}[A-Z]{0,3})", re.IGNORECASE)
_APPENDIX_HEADING_RE = re.compile(r"^\s*APPENDIX\b", re.IGNORECASE)
_BODY_AFTER_SECTION_NUMBER_RE = re.compile(
    r"^(?:For the purposes|Where|Any|Every|No|If|In|Subject to|Save as|Notwithstanding)\b"
)


def _looks_like_body_after_section_number(title: str) -> bool:
    """True when a number-first ``section_header`` carries body prose, not a title.

    Bare-act extraction sometimes labels the first body block ("16. For the
    purposes of this Part, \"salary\" includes-") as a ``section_header``; the
    real title lives in the block immediately before it.
    """
    stripped = title.strip()
    if stripped.endswith(("-", ":", ",", ";")):
        return True
    return bool(_BODY_AFTER_SECTION_NUMBER_RE.match(stripped) and not stripped.endswith("."))


def _valid_unit_title(title: str) -> bool:
    """Relaxed validation for genuine heading blocks (rule/section titles).

    Unlike :func:`_valid_title` this does NOT reject banned cross-reference
    words ("section", "rule", ...): statutory headings routinely contain them.
    """
    if len(title) < 2 or len(title) > 150:
        return False
    if not title[0].isupper():
        return False
    if not re.search(r"[A-Za-z]{2,}", title):
        return False
    return not title.endswith("-")


class FormSpan(_Model):
    """One ``FORM NO. N`` heading span over the block sequence."""

    form_no: str
    title: str = ""
    description: str = ""
    start_block: int
    start_offset: int
    end_block: int
    end_offset: int
    page_no: int | None = None


def _is_band_header(text: str) -> bool:
    """Return True when a bare-act header line is a structural band, not a section title."""
    stripped = text.strip()
    if not stripped or len(stripped) > 150:
        return True
    if re.match(r"^\d", stripped):
        return True
    if re.match(r"^[A-Z]\.\s*-", stripped):  # A.-Heads of income
        return True
    if re.match(r"^(CHAPTER|PART|TABLE|SCHEDULE|APPENDIX)\b", stripped, re.IGNORECASE):
        return True
    if _FORM_HEADING_RE.match(stripped):
        return True
    if stripped.endswith(",") or stripped.endswith("-"):
        return True
    if not re.search(r"[A-Za-z]{2,}", stripped):
        return True
    return bool(_ALL_CAPS_RE.fullmatch(stripped))  # PRELIMINARY / BASIS OF CHARGE


def _bare_title_candidates(blocks: Sequence[SourceBlock]) -> list[tuple[int, int, str]]:
    """Title-only section candidates: ``section_header`` blocks that are not bands.

    Returns ``(block_index, offset, title)`` for each candidate in reading order.
    """
    candidates: list[tuple[int, int, str]] = []
    for index, block in enumerate(blocks):
        if block.kind != "text" or not block.text or block.label != "section_header":
            continue
        title = block.text.strip()
        if _is_band_header(title):
            continue
        candidates.append((index, 0, title))
    return candidates


def segment_bare_units(
    blocks: Sequence[SourceBlock],
    *,
    expected: Sequence[int] | None = None,
    region_end_block: int | None = None,
) -> SegmentationResult:
    """Segment bare-act-style documents where section titles are their own blocks.

    Section numbers come from three sources, in reading order:
    1. run-in ``N. (1)`` / ``N.`` markers at block starts (title adopted from the
       immediately preceding title-only candidate),
    2. number-first ``section_header`` blocks (``16. For the purposes of ...``),
    3. gap-fill: title-only headers between two consecutively chosen numbered
       anchors receive the missing numbers in order (e.g. section 2
       "Definitions." between numbered anchors 1 and 3).

    ``expected`` (e.g. ``1..536`` for ITA_2025) drives acceptance and the
    missing-coverage report, exactly like :func:`segment_sections`.
    ``region_end_block`` (exclusive) bounds the section region so trailing
    Schedules/Appendices are not absorbed into the last section span.
    """
    expected_list: list[int] | None = None
    expected_set: set[int] | None = None
    if expected:
        expected_list = [int(value) for value in expected]
        expected_set = set(expected_list)

    warnings: list[str] = []
    end = region_end_block if region_end_block is not None else len(blocks)
    region = blocks[:end]
    text_positions = [
        (index, block) for index, block in enumerate(region) if block.kind == "text" and block.text
    ]

    # Ordered candidate stream: ("num", num, block, start, end, title) |
    # ("title", None, block, start, end, title).
    candidates: list[tuple[str, int | None, int, int, int, str]] = []
    numbered: list[tuple[int, int, int, int, str]] = []

    for index, block in text_positions:
        text = block.text or ""
        if block.label == "section_header":
            match = _NUM_FIRST_HEADER_RE.match(text.strip())
            if match is not None:
                num_base = _num_base(match.group("num"))
                if expected_set is not None and num_base not in expected_set:
                    continue
                raw_title = match.group("title").strip()
                if raw_title.startswith("-"):
                    # Part/sub-item headings such as "5. -Executors", not sections.
                    continue
                title = "" if _looks_like_body_after_section_number(raw_title) else raw_title
                candidates.append(("num", num_base, index, 0, len(text), title))
                numbered.append((num_base, index, 0, len(text), title))
                continue
        if block.label == "footnote":
            # Bare-act amendment footnotes ("2. Omitted by the Finance Act ...")
            # look like section markers; they are never section headings.
            continue
        for match in _TITLE_BEFORE_NUM_RE.finditer(text):
            num_str = match.group("num")
            num_base = _num_base(num_str)
            if expected_set is not None and num_base not in expected_set:
                continue
            before = _title_before(text, match.start())
            if before is not None:
                title = before[1]
            elif re.match(r"\s*\(\s*1\s*\)\s*[A-Z]", text[match.end() :]):
                title = ""
            elif match.start() == 0:
                # Bare-act run-in headings such as "348. Where the total income ..."
                # carry the title on the preceding heading block.
                title = ""
            else:
                continue
            candidates.append(("num", num_base, index, match.start(), match.end(), title))
            numbered.append((num_base, index, match.start(), match.end(), title))

    for index, offset, title in _bare_title_candidates(region):
        candidates.append(("title", None, index, offset, offset + len(title), title))

    candidates.sort(key=lambda candidate: (candidate[2], candidate[3]))

    # Adopt titles: a numbered candidate with no title takes the immediately
    # preceding unassigned title-only candidate (same or previous text block).
    title_pool = [candidate for candidate in candidates if candidate[0] == "title"]
    adopted_titles: set[tuple[int, int]] = set()
    previous_text_index: dict[int, int] = {}
    last_text_index: int | None = None
    for index, _block in text_positions:
        if last_text_index is not None:
            previous_text_index[index] = last_text_index
        last_text_index = index

    def adopt_title(index: int, offset: int) -> tuple[str, tuple[int, int]]:
        nearby = {index}
        previous = previous_text_index.get(index)
        if previous is not None:
            nearby.add(previous)
        best, best_pos = "", (-1, -1)
        for _kind, _num, t_index, t_offset, _end, t_title in title_pool:
            if (t_index, t_offset) in adopted_titles:
                continue
            if t_index not in nearby:
                continue
            if (t_index, t_offset) >= (index, offset):
                continue
            if (t_index, t_offset) > best_pos:
                best, best_pos = t_title, (t_index, t_offset)
        if best_pos != (-1, -1):
            adopted_titles.add(best_pos)
        return best, best_pos

    spans: list[SectionSpan] = []
    chosen: list[tuple[int | None, int, int, int, str]] = []
    previous: int | None = None
    if expected_list is not None:
        pointer = 0
        for kind, num, index, start, end, title in candidates:
            if kind == "title":
                continue  # handled via gap-fill below
            while pointer < len(expected_list) and expected_list[pointer] < (num or 0):
                pointer += 1
            if pointer < len(expected_list) and expected_list[pointer] == num:
                chosen.append((num, index, start, end, title))
                pointer += 1
    else:
        for kind, num, index, start, end, title in candidates:
            if kind == "title":
                continue
            if previous is not None and (num or 0) <= previous:
                warnings.append(
                    f"dropped non-monotonic section candidate {num!r} "
                    f"(block {index}) after section {previous!r}"
                )
                continue
            chosen.append((num, index, start, end, title))
            previous = num

    # Gap-fill: title-only candidates between consecutive chosen numbered
    # anchors receive the missing numbers in order. This runs *before* title
    # adoption so a following numbered heading cannot steal the title that
    # belongs to a unit whose number is missing from the text.
    chosen_nums = {entry[0] for entry in chosen if entry[0] is not None}
    if chosen and expected_list is None:
        expected_list = list(range(1, max(chosen_nums, default=0) + len(title_pool) + 10))
    if expected_list is not None:
        chosen_sorted = sorted(chosen, key=lambda entry: (entry[1], entry[2]))
        title_pool_sorted = sorted(title_pool, key=lambda entry: (entry[2], entry[3]))
        pool_index = 0
        for pos, (num, index, _start, _end, _title) in enumerate(chosen_sorted):
            fill_from = expected_list.index(num) + 1 if num in expected_list else 0
            next_num = chosen_sorted[pos + 1][0] if pos + 1 < len(chosen_sorted) else None
            fill_to = (
                expected_list.index(next_num)
                if next_num is not None and next_num in expected_list
                else len(expected_list)
            )
            gap_numbers = [
                value for value in expected_list[fill_from:fill_to] if value not in chosen_nums
            ]
            for value in gap_numbers:
                while pool_index < len(title_pool_sorted) and (
                    title_pool_sorted[pool_index][2] <= index
                    or (title_pool_sorted[pool_index][2], title_pool_sorted[pool_index][3])
                    in adopted_titles
                ):
                    pool_index += 1
                if pool_index >= len(title_pool_sorted):
                    break
                _t_kind, _t_num, t_index, t_offset, _t_end, t_title = title_pool_sorted[pool_index]
                if pos + 1 < len(chosen_sorted) and (t_index, t_offset) >= (
                    chosen_sorted[pos + 1][1],
                    chosen_sorted[pos + 1][2],
                ):
                    break
                chosen.append((value, t_index, t_offset, t_offset + len(t_title), t_title))
                adopted_titles.add((t_index, t_offset))
                chosen_nums.add(value)
                pool_index += 1

    # Adopt titles for numbered headings that carry none of their own.
    for position, (num, index, start, end, title) in enumerate(chosen):
        if not title:
            adopted, title_pos = adopt_title(index, start)
            if adopted:
                if title_pos[0] != index:
                    end = len(blocks[title_pos[0]].text or "")
                chosen[position] = (num, title_pos[0], title_pos[1], end, adopted)

    chosen.sort(key=lambda entry: (entry[1], entry[2]))
    seen_ids: set[int] = set()
    for num, index, start, end, title in chosen:
        if num is None or num in seen_ids:
            if num is not None:
                warnings.append(f"duplicate section {num!r} at block {index}; keeping first")
            continue
        seen_ids.add(num)
        if spans:
            spans[-1].end_block = index
            spans[-1].end_offset = start
        spans.append(
            SectionSpan(
                section_id=str(num),
                section_number=num,
                title=title,
                page_no=blocks[index].page_no,
                start_block=index,
                start_offset=start,
                end_block=index,
                end_offset=end,
            )
        )
    if spans and text_positions:
        last_block_index, last_block = text_positions[-1]
        spans[-1].end_block = last_block_index
        spans[-1].end_offset = len(last_block.text or "")
    if expected_list is not None:
        chosen_numbers = {span.section_number for span in spans}
        missing = [number for number in expected_list if number not in chosen_numbers]
        if missing:
            shown = ", ".join(str(number) for number in missing[:20])
            suffix = "" if len(missing) <= 20 else f" (+{len(missing) - 20} more)"
            warnings.append(f"sections not detected: {shown}{suffix}")
    return SegmentationResult(sections=spans, warnings=warnings)


def first_rule_region_boundary(
    blocks: Sequence[SourceBlock], *, region_end_block: int | None = None
) -> int | None:
    """Index of the first block ending the rules region (FORM NO. / APPENDIX).

    Rule units live before the appendices; ``FORM NO.`` headings (Appendix III)
    and ``APPENDIX`` headings both end the rules region.
    """
    end = region_end_block if region_end_block is not None else len(blocks)
    for index, block in enumerate(blocks[:end]):
        if block.kind != "text" or not block.text:
            continue
        if block.label != "section_header":
            continue
        stripped = block.text.strip()
        if _FORM_HEADING_RE.match(stripped) or _APPENDIX_HEADING_RE.match(stripped):
            return index
    return None


def segment_rule_units(
    blocks: Sequence[SourceBlock], *, region_end_block: int | None = None
) -> SegmentationResult:
    """Segment rule units (``N. Title.-`` run-in headings) from a rules document.

    Restricts candidates to the rules region (before the first ``FORM NO.``
    heading when ``region_end_block`` is given). Numbered candidates are
    line-lead ``N. Title`` / ``N. Title.- (1)`` markers; unnumbered title-only
    candidates (``Title.-`` blocks) fill the gaps between consecutive numbered
    anchors (e.g. rules 2-5 between numbered rules 1 and 6).
    """
    warnings: list[str] = []
    end = region_end_block if region_end_block is not None else len(blocks)
    region = [
        (index, block)
        for index, block in enumerate(blocks[:end])
        if block.kind == "text" and block.text
    ]

    numbered: list[tuple[int, int, int, int, str]] = []
    for position, (index, block) in enumerate(region):
        if block.label in ("footnote", "caption", "page_header", "page_footer"):
            continue
        text = (block.text or "").strip()
        next_text = region[position + 1][1].text if position + 1 < len(region) else ""
        matches = list(_LINE_LEAD_RULE_RE.finditer(text))
        if (
            not matches
            and re.match(r"^\s*\d{1,3}[A-Z]{0,2}\.", text)
            and next_text
            and not text.endswith((".", "?", "!", ";"))
        ):
            # Headings occasionally break across two blocks mid-title, e.g.
            # "163. Conditions ... under section" + "263(1)(a)(x).- (1) ...".
            combined = f"{text} {next_text.strip()}"
            matches = list(_LINE_LEAD_RULE_RE.finditer(combined))
        if matches:
            for match in matches:
                num_base = _num_base(match.group("num"))
                raw_title = match.group("title").strip().rstrip(" .-")
                if raw_title.endswith((",", ":", ";")):
                    # Body sentences such as "... as possible, -" are not headings.
                    continue
                if re.search(r"[:;]\s", re.sub(r"\[[^\]]*\]", "", raw_title)):
                    # Colon/semicolon-separated body prose ("... on deposit: (a) ..."),
                    # ignoring bracketed table annotations such as "[Table: Sl.No. 1]".
                    continue
                title = raw_title[:150]
                if not _valid_unit_title(title):
                    continue
                numbered.append((num_base, index, match.start("num"), match.end("num"), title))
            continue
        # Number-first heading block without a dash-delimited body start
        # ("201. Certification of copies ... section 384(8).").
        plain = _RULE_PLAIN_HEADING_RE.match(text)
        if plain is None:
            continue
        num_base = _num_base(plain.group("num"))
        title = _strip_toc_page_suffix(plain.group("title").strip()).rstrip(" .-")
        title = title[:150]
        if not _valid_unit_title(title):
            continue
        numbered.append((num_base, index, plain.start("num"), plain.end("num"), title))

    titles: list[tuple[int, int, int, str]] = []
    for index, block in region:
        text = block.text or ""
        title_match = _RULE_TITLE_RE.match(text.strip())
        if title_match is None:
            continue
        title = title_match.group("title").strip().rstrip(" .-")
        title = title[:150]
        if not _valid_unit_title(title):
            continue
        if title.casefold().startswith(_RULE_BODY_TITLE_PREFIXES):
            # Body sentences that happen to contain ".-" are not rule titles.
            continue
        if title.casefold().startswith(("gsr", "g.s.r")):
            continue
        titles.append((index, 0, len(title), title))

    chosen: list[tuple[int | None, int, int, int, str]] = []
    previous: int | None = None
    for num, index, start, end, title in numbered:
        if previous is not None and num <= previous:
            warnings.append(
                f"dropped non-monotonic rule candidate {num!r} (block {index}) after rule {previous!r}"
            )
            continue
        chosen.append((num, index, start, end, title))
        previous = num

    chosen_nums = {entry[0] for entry in chosen if entry[0] is not None}
    if chosen:
        max_num = max(chosen_nums, default=0)
        chosen_sorted = sorted(chosen, key=lambda entry: (entry[1], entry[2]))
        title_index = 0
        for pos, (chosen_num, index, _start, _end, _title) in enumerate(chosen_sorted):
            fill_from = (chosen_num or 0) + 1
            if pos + 1 < len(chosen_sorted):
                fill_to = chosen_sorted[pos + 1][0] or 0
            else:
                remaining_titles = sum(1 for t in titles if t[0] > index)
                fill_to = max_num + remaining_titles + 5
            gap = [value for value in range(fill_from, fill_to + 1) if value not in chosen_nums]
            for value in gap:
                while title_index < len(titles) and titles[title_index][0] <= index:
                    title_index += 1
                if title_index >= len(titles):
                    break
                t_index, t_offset, t_len, t_title = titles[title_index]
                if pos + 1 < len(chosen_sorted) and t_index >= chosen_sorted[pos + 1][1]:
                    break
                chosen.append((value, t_index, t_offset, t_offset + t_len, t_title))
                chosen_nums.add(value)
                title_index += 1

    chosen.sort(key=lambda entry: (entry[1], entry[2]))
    spans: list[SectionSpan] = []
    seen_ids: set[int] = set()
    for unit_num, index, start, end, title in chosen:
        if unit_num is None or unit_num in seen_ids:
            if unit_num is not None:
                warnings.append(f"duplicate rule {unit_num!r} at block {index}; keeping first")
            continue
        seen_ids.add(unit_num)
        if spans:
            spans[-1].end_block = index
            spans[-1].end_offset = start
        spans.append(
            SectionSpan(
                section_id=str(unit_num),
                section_number=unit_num,
                title=title,
                page_no=blocks[index].page_no,
                start_block=index,
                start_offset=start,
                end_block=index,
                end_offset=end,
            )
        )
    if spans and region:
        last_block_index, last_block = region[-1]
        spans[-1].end_block = last_block_index
        spans[-1].end_offset = len(last_block.text or "")
    if chosen_nums:
        max_num = max(chosen_nums)
        missing = [value for value in range(1, max_num + 1) if value not in chosen_nums]
        if missing:
            shown = ", ".join(str(value) for value in missing[:20])
            suffix = "" if len(missing) <= 20 else f" (+{len(missing) - 20} more)"
            warnings.append(f"rules not detected: {shown}{suffix}")
    return SegmentationResult(sections=spans, warnings=warnings)


def _form_description(blocks: Sequence[SourceBlock], start_index: int, end_index: int) -> str:
    """First descriptive line after a ``FORM NO. N`` heading (before its table/body)."""
    scanned = 0
    for block in blocks[start_index + 1 : end_index + 1]:
        if block.kind != "text" or not block.text:
            if block.kind == "table":
                break
            continue
        candidate = " ".join(block.text.split())
        if not candidate or candidate.startswith("["):
            scanned += 1
            if scanned >= 5:
                break
            continue
        if re.match(r"^(?:see|form\s+no)\b", candidate, re.IGNORECASE):
            scanned += 1
            if scanned >= 5:
                break
            continue
        if 8 <= len(candidate) <= 300:
            return candidate.rstrip(" .")
        scanned += 1
        if scanned >= 5:
            break
    return ""


def detect_forms(blocks: Sequence[SourceBlock]) -> list[FormSpan]:
    """Detect ``FORM NO. N`` heading spans in reading order."""
    starts: list[tuple[int, int, str, str]] = []
    for index, block in enumerate(blocks):
        if block.kind != "text" or not block.text or block.label != "section_header":
            continue
        match = _FORM_HEADING_RE.match(block.text.strip())
        if match is not None:
            starts.append((index, 0, match.group("no").upper(), block.text.strip()))
    spans: list[FormSpan] = []
    for position, (index, offset, form_no, title) in enumerate(starts):
        if position + 1 < len(starts):
            end_index, end_offset = starts[position + 1][0], starts[position + 1][1]
        else:
            end_index = len(blocks) - 1
            end_offset = len(blocks[end_index].text or "") if blocks else 0
        spans.append(
            FormSpan(
                form_no=form_no,
                title=title,
                description=_form_description(blocks, index, end_index),
                start_block=index,
                start_offset=offset,
                end_block=end_index,
                end_offset=end_offset,
                page_no=blocks[index].page_no,
            )
        )
    return spans


def stitch_chapter_titles(
    blocks: Sequence[SourceBlock], chapters: Sequence[ChapterSpan]
) -> list[ChapterSpan]:
    """Fill empty chapter titles from the next all-caps ``section_header`` block.

    Bare-act documents split ``CHAPTER I`` and its title (``PRELIMINARY``) into
    separate blocks; bundles with inline titles (``CHAPTER I-PRELIMINARY``) are
    unaffected.
    """
    updated: list[ChapterSpan] = []
    for chapter in chapters:
        title = chapter.title.strip(" .-")
        if not title:
            for block in blocks[chapter.start_block + 1 :]:
                if block.kind != "text" or not block.text:
                    continue
                candidate = block.text.strip()
                if block.label == "section_header" and _ALL_CAPS_RE.fullmatch(candidate):
                    title = candidate
                    break
                if block.label == "section_header":
                    break
        updated.append(
            ChapterSpan(
                roman=chapter.roman,
                title=title,
                start_block=chapter.start_block,
                start_offset=chapter.start_offset,
                end_block=chapter.end_block,
                end_offset=chapter.end_offset,
                page_no=chapter.page_no,
            )
        )
    return updated
