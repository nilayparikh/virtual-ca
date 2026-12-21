"""Generic DoclingDocument unitizer for Information Packs.

No statutory parsing rules are used: headings/titles define generic units,
tables become their own Markdown units, and plain text blocks are grouped under
the current heading. The pack supplies all domain meaning via annotations.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Literal

from virtual_ca.documents.tables import build_grid
from virtual_ca.learning.chunks import render_table_markdown

_HEADING_LABELS = frozenset({"title", "section_header", "subtitle", "heading"})
_SKIPPED_LABELS = frozenset({"page_header", "page_footer", "picture", "image"})


def normalize_pack_text(text: str) -> str:
    """Normalize text for quote matching (NFKC, whitespace collapse, casefold)."""
    normalized = unicodedata.normalize("NFKC", text)
    collapsed = re.sub(r"\s+", " ", normalized)
    return collapsed.strip().casefold()


def slugify_heading(text: str, *, fallback: str = "unit") -> str:
    """Return a lowercase ASCII-ish slug suitable for a pack unit UID."""
    normalized = unicodedata.normalize("NFKD", text)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii").casefold()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    return slug[:64].strip("-") or fallback


@dataclass(frozen=True)
class GenericUnit:
    """One generically parsed document unit (text section or table)."""

    uid: str
    unit_id: str
    heading: str
    unit_kind: Literal["text", "table"]
    markdown: str
    page_range: tuple[int, int] | None
    search_text: str


def _resolve_ref(docling: dict[str, Any], ref: str) -> tuple[str, dict[str, Any]] | None:
    if not isinstance(ref, str) or not ref.startswith("#/"):
        return None
    segments = [segment for segment in ref[2:].split("/") if segment != ""]
    current: Any = docling
    try:
        for segment in segments:
            if isinstance(current, list):
                current = current[int(segment)]
            elif isinstance(current, dict):
                current = current[segment]
            else:
                return None
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    if not isinstance(current, dict):
        return None
    kind = segments[0] if len(segments) >= 2 else ""
    if kind == "tables":
        return ("table", current)
    if kind == "texts":
        return ("text", current)
    if kind == "groups":
        return ("group", current)
    if kind == "pictures":
        return ("picture", current)
    # Fallback by payload shape for unusual references.
    if isinstance(current.get("data"), dict):
        return ("table", current)
    if isinstance(current.get("text"), str):
        return ("text", current)
    if isinstance(current.get("children"), list):
        return ("group", current)
    return None


def _iter_docling_items(
    docling: dict[str, Any],
) -> list[tuple[Literal["text", "table"], dict[str, Any]]]:
    """Flatten ``body.children`` (with group recursion) into text/table items."""

    result: list[tuple[Literal["text", "table"], dict[str, Any]]] = []
    visited_groups: set[str] = set()

    def walk(ref_or_item: Any, seen_depth: int = 0) -> None:
        if seen_depth > 32:
            return
        container: dict[str, Any] | None = None
        kind: str = ""
        if isinstance(ref_or_item, dict):
            ref = ref_or_item.get("$ref")
            if isinstance(ref, str):
                resolved = _resolve_ref(docling, ref)
                if resolved is None:
                    return
                kind, container = resolved
            else:
                container = ref_or_item
                kind = "group" if isinstance(ref_or_item.get("children"), list) else ""
        elif isinstance(ref_or_item, str):
            resolved = _resolve_ref(docling, ref_or_item)
            if resolved is None:
                return
            kind, container = resolved
        if container is None:
            return
        if kind == "group":
            group_ref = str(container.get("self_ref") or id(container))
            if group_ref in visited_groups:
                return
            visited_groups.add(group_ref)
            for child in container.get("children") or []:
                walk(child, seen_depth + 1)
            return
        if kind == "text":
            result.append(("text", container))
            return
        if kind == "table":
            result.append(("table", container))
            return
        # Unknown explicit kind (e.g. picture): ignored.

    body = docling.get("body")
    if not isinstance(body, dict):
        return result
    for child in body.get("children") or []:
        walk(child)
    return result


def _page_of(item: dict[str, Any]) -> int | None:
    prov = item.get("prov")
    if not isinstance(prov, list) or not prov:
        return None
    first = prov[0]
    if not isinstance(first, dict):
        return None
    page = first.get("page_no")
    if isinstance(page, bool):
        return None
    if isinstance(page, int) and page >= 1:
        return page
    return None


def _table_markdown(item: dict[str, Any]) -> str:
    data = item.get("data")
    if not isinstance(data, dict):
        return ""
    table = build_grid(data)
    return render_table_markdown(table.grid)


def _page_range(pages: list[int]) -> tuple[int, int] | None:
    clean = [page for page in pages if page >= 1]
    if not clean:
        return None
    return (min(clean), max(clean))


def build_document_units(
    docling: dict[str, Any],
    *,
    pack_id: str,
    document_title: str,
    used_ids: dict[str, int] | None = None,
) -> list[GenericUnit]:
    """Build generic text/table units from one DoclingDocument.

    ``used_ids`` may be shared across multiple documents in one pack so slugs
    stay unique across the whole pack.
    """
    items = _iter_docling_items(docling)
    units: list[GenericUnit] = []
    seen_ids: dict[str, int] = used_ids if used_ids is not None else {}

    active_heading: str | None = None
    active_parts: list[str] = []
    active_pages: list[int] = []
    pending_headings: list[str] = []
    pending_pages: list[int] = []
    last_heading: str = ""
    table_index = 0

    def add_unit(
        heading: str,
        unit_kind: Literal["text", "table"],
        markdown: str,
        pages: list[int],
    ) -> None:
        body = markdown.strip()
        if not body:
            return
        clean_heading = " ".join(heading.split()) or document_title
        base_slug = slugify_heading(clean_heading)
        count = seen_ids.get(base_slug, 0) + 1
        seen_ids[base_slug] = count
        unit_id = base_slug if count == 1 else f"{base_slug}-{count}"
        uid = f"PACK:{pack_id}:UNIT:{unit_id}"
        unit = GenericUnit(
            uid=uid,
            unit_id=unit_id,
            heading=clean_heading,
            unit_kind=unit_kind,
            markdown=body,
            page_range=_page_range(pages),
            search_text=normalize_pack_text(f"{clean_heading}\n{body}"),
        )
        units.append(unit)

    def flush_active() -> None:
        nonlocal active_heading, active_parts, active_pages
        if active_heading is not None and active_parts:
            add_unit(active_heading, "text", "\n\n".join(active_parts), active_pages)
        active_heading = None
        active_parts = []
        active_pages = []

    for kind, item in items:
        if kind == "text":
            label = str(item.get("label") or "")
            text = item.get("text")
            if not isinstance(text, str) or not text.strip():
                continue
            if label in _SKIPPED_LABELS:
                continue
            page = _page_of(item)
            if label in _HEADING_LABELS:
                flush_active()
                clean = " ".join(text.split())
                if not clean:
                    continue
                if pending_headings:
                    pending_headings.append(clean)
                else:
                    pending_headings = [clean]
                if page is not None:
                    pending_pages.append(page)
                last_heading = clean
                continue
            if active_heading is None:
                if pending_headings:
                    active_heading = " — ".join(pending_headings)
                elif last_heading:
                    active_heading = last_heading
                else:
                    active_heading = document_title
                pending_headings = []
                pending_pages = []
            if page is not None:
                active_pages.append(page)
            active_parts.append(text.strip())
        else:
            markdown = _table_markdown(item)
            if not markdown.strip():
                continue
            flush_active()
            page = _page_of(item)
            base_heading = (
                " — ".join(pending_headings)
                if pending_headings
                else (last_heading or document_title)
            )
            table_index += 1
            pages = [*pending_pages]
            if page is not None:
                pages.append(page)
            add_unit(f"{base_heading} — Table {table_index}", "table", markdown, pages)
            pending_headings = []
            pending_pages = []
            last_heading = base_heading

    flush_active()
    return units


__all__ = [
    "GenericUnit",
    "build_document_units",
    "normalize_pack_text",
    "slugify_heading",
]
