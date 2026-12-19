"""Running-header/footer and page-number furniture stripping.

Patterns are calibrated to proprietary publication bundles (committee/imprint lines,
``[Sec a-b]``, ``CH. ...``, ``Income-tax Act, 2025 [Sec ...]`` running titles,
standalone page numbers). ``page_header``/``page_footer`` Docling labels are
skipped by the loader itself.
"""

from __future__ import annotations

import re

_HEADER_FOOTER_LABELS = frozenset({"page_header", "page_footer"})

# Order matters: the running-title pattern must consume the whole line before
# the bare "[Sec ...]" pattern strips only its bracket.
_FURNITURE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("running-title", re.compile(r"Income-tax\s+Act,\s*2025\s*\[\s*Sec\s+[^\]]*\]")),
    ("running-committee", re.compile(r"Direct\s+Taxes\s+Committee")),
    ("running-sec-bracket", re.compile(r"\[\s*Sec\s+[^\]]*\]")),
    ("running-chapter", re.compile(r"(?m)^\s*CH\.\s*[IVXLCDM0-9]+\s*$")),
)
_PAGE_NUMBER_LINE = re.compile(r"^\s*\d{1,4}\s*$")
_IMAGE_REF = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MULTI_BLANK = re.compile(r"\n{3,}")


def strip_furniture(text: str) -> tuple[str, list[str]]:
    """Remove known running-header/footer artifacts from a text block.

    Returns ``(cleaned_text, removed_labels)``. A block that consisted only of
    furniture yields ``""``.
    """
    cleaned = text
    removed: list[str] = []
    for label, pattern in _FURNITURE_PATTERNS:
        if pattern.search(cleaned):
            cleaned = pattern.sub("", cleaned)
            removed.append(label)
    cleaned = _MULTI_BLANK.sub("\n\n", cleaned).strip()
    return cleaned, removed


def strip_page_number_edges(text: str) -> str:
    """Drop leading/trailing lines that are standalone 1-4 digit page numbers."""
    lines = text.splitlines()
    while lines and _PAGE_NUMBER_LINE.match(lines[0]):
        lines.pop(0)
    while lines and _PAGE_NUMBER_LINE.match(lines[-1]):
        lines.pop()
    return "\n".join(lines).strip()


def is_page_number_only(text: str) -> bool:
    """Return True when the whole text is a standalone page number."""
    return bool(_PAGE_NUMBER_LINE.match(text.strip()))


def strip_markdown_image_refs(text: str) -> str:
    """Remove ``![...](...)`` image references from Markdown text."""
    return _IMAGE_REF.sub("", text)
