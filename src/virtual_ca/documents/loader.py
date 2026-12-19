"""Offline post-Docling bundle loader → canonical ``SourceDocument``.

Accepted shapes: raw ``DoclingDocument`` JSON, docling-serve/job-result
wrappers (``json_content``/``md_content``), and Markdown-only bundles. Reading
order comes from ``body.children`` refs (groups recursed, duplicates by
``self_ref`` skipped); running headers/footers, page numbers, and embedded
furniture are stripped; ``text`` and ``code`` labels are both prose.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from virtual_ca.documents.formats import (
    detect_format,
    infer_metadata,
    load_metadata_json,
    unwrap_docling,
)
from virtual_ca.documents.furniture import (
    is_page_number_only,
    strip_furniture,
    strip_markdown_image_refs,
    strip_page_number_edges,
)
from virtual_ca.documents.tables import build_grid
from virtual_ca.models import (
    BBox,
    BundleMetadata,
    SourceBlock,
    SourceDocument,
    SourceFormat,
    TableData,
)


class BundleLoadError(ValueError):
    """Raised when an offline bundle cannot be loaded."""


_REF_RE = re.compile(r"#/(\w+)/(\d+)")
_SKIPPED_LABELS = frozenset({"page_header", "page_footer"})
_IGNORED_REF_KINDS = frozenset({"pictures"})
_IGNORED_LABELS = frozenset({"picture", "formula", "checkbox_unselected", "checkbox_selected"})
_HEADING_RE = re.compile(r"^#{1,6}\s+")
_TABLE_SEPARATOR_RE = re.compile(r"^\s*\|?[\s:\-|]+\|?\s*$")


class SourceBundleLoader:
    """Load offline post-Docling bundles into canonical ``SourceDocument``.

    ``statute_override`` acts like the CLI ``--statute`` override: metadata
    inferred from filenames/cover is replaced by the given statute code.
    """

    def __init__(self, *, statute_override: str | None = None) -> None:
        self._statute_override = statute_override

    def load_directory(self, path: Path) -> list[SourceDocument]:
        """Load every document in a bundle directory (dedup by SHA-256)."""
        if not path.is_dir():
            raise BundleLoadError(f"bundle path is not a directory: {path}")
        metadata = load_metadata_json(path / "metadata.json")
        candidates = sorted(path.glob("*.json"))
        candidates = [candidate for candidate in candidates if candidate.name != "metadata.json"]
        if not candidates:
            candidates = sorted(path.glob("*.md"))
        if not candidates:
            raise BundleLoadError(f"no Docling JSON or Markdown files found in {path}")
        documents: list[SourceDocument] = []
        seen: set[str] = set()
        for candidate in candidates:
            document = self.load_file(candidate, metadata=metadata)
            if document.sha256 in seen:
                documents[0].warnings.append(f"skipped duplicate bundle file: {candidate.name}")
                continue
            seen.add(document.sha256)
            documents.append(document)
        return documents

    def load_file(self, path: Path, *, metadata: BundleMetadata | None = None) -> SourceDocument:
        """Load a single bundle file into a canonical ``SourceDocument``."""
        if not path.is_file():
            raise BundleLoadError(f"bundle path is not a file: {path}")
        raw = path.read_bytes()
        sha256 = hashlib.sha256(raw).hexdigest()
        doc_id = sha256[:16]
        warnings: list[str] = []
        markdown: str | None = None
        if path.suffix.lower() == ".md":
            text = raw.decode("utf-8")
            docling: dict[str, Any] | None = None
            source_format: SourceFormat | None = "markdown"
            blocks = _blocks_from_markdown(text)
            page_count: int | None = None
            filename = path.name
            title = path.stem
            content_hint = text
        else:
            try:
                payload: Any = json.loads(raw.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise BundleLoadError(f"cannot parse {path.name}: {exc}") from exc
            source_format = detect_format(payload)
            if source_format == "docling_json_raw" and isinstance(payload, dict):
                docling = payload
            elif source_format == "docling_wrapped":
                unwrapped = unwrap_docling(payload)
                docling = unwrapped.document
                markdown = unwrapped.markdown
            else:
                raise BundleLoadError(f"unrecognized bundle payload in {path.name}")
            if docling is None:
                raise BundleLoadError(f"no DoclingDocument found in {path.name}")
            blocks = _blocks_from_docling(docling, warnings)
            origin = docling.get("origin")
            origin_filename = origin.get("filename") if isinstance(origin, dict) else None
            filename = str(origin_filename or path.name)
            title = str(docling.get("name") or path.stem)
            pages = docling.get("pages")
            if isinstance(pages, dict) and pages:
                page_count = len(pages)
            else:
                page_count = max(
                    (block.page_no for block in blocks if block.page_no is not None), default=None
                )
            if markdown is None:
                sibling = path.with_suffix(".md")
                if sibling.is_file():
                    markdown = sibling.read_text(encoding="utf-8")
            content_hint = ""
        if metadata is None:
            metadata = infer_metadata(
                filename=filename,
                docling_name=title,
                content=content_hint,
                statute_override=self._statute_override,
            )
        if metadata is None:
            raise BundleLoadError(
                f"cannot infer statute metadata for {path.name}; add metadata.json or pass --statute"
            )
        return SourceDocument(
            doc_id=doc_id,
            sha256=sha256,
            filename=filename,
            source_path=str(path),
            source_format=source_format or "markdown",
            metadata=metadata,
            title=title,
            blocks=blocks,
            page_count=page_count,
            markdown=markdown,
            warnings=warnings,
        )


def _blocks_from_docling(docling: dict[str, Any], warnings: list[str]) -> list[SourceBlock]:
    texts = [item for item in (docling.get("texts") or []) if isinstance(item, dict)]
    tables = [item for item in (docling.get("tables") or []) if isinstance(item, dict)]
    groups = [item for item in (docling.get("groups") or []) if isinstance(item, dict)]
    children = (docling.get("body") or {}).get("children") or []
    blocks: list[SourceBlock] = []
    seen: set[str] = set()
    skipped_headers = 0
    stripped_furniture: Counter[str] = Counter()
    skipped_empty = 0

    def resolve(ref: str) -> dict[str, Any] | None:
        match = _REF_RE.fullmatch(ref)
        if match is None:
            return None
        kind, index = match.group(1), int(match.group(2))
        if kind == "texts" and index < len(texts):
            return texts[index]
        if kind == "tables" and index < len(tables):
            return tables[index]
        if kind == "groups" and index < len(groups):
            return groups[index]
        return None

    def handle(item: dict[str, Any]) -> None:
        nonlocal skipped_headers, skipped_empty
        label = str(item.get("label") or "text")
        self_ref = str(item.get("self_ref") or "")
        if self_ref and self_ref in seen:
            return
        if self_ref:
            seen.add(self_ref)
        if label in _SKIPPED_LABELS:
            skipped_headers += 1
            return
        if label in _IGNORED_LABELS:
            return
        prov = (item.get("prov") or [{}])[0] or {}
        page_no = prov.get("page_no")
        page_no = int(page_no) if isinstance(page_no, int) and page_no >= 1 else None
        bbox = _to_bbox(prov.get("bbox"))
        if _is_table_item(item):
            blocks.append(
                SourceBlock(
                    block_id=self_ref or f"table-{len(blocks)}",
                    kind="table",
                    label=label,
                    table=build_grid(item.get("data") or {}),
                    page_no=page_no,
                    bbox=bbox,
                )
            )
            return
        text = item.get("text")
        if isinstance(text, str):
            text = _with_docling_marker(item, text)
            cleaned, removed = strip_furniture(text)
            cleaned = strip_page_number_edges(cleaned)
            for name in removed:
                stripped_furniture[name] += 1
            if is_page_number_only(cleaned) or not cleaned.strip():
                skipped_empty += 1
                return
            blocks.append(
                SourceBlock(
                    block_id=self_ref or f"text-{len(blocks)}",
                    kind="text",
                    label=label,
                    text=cleaned,
                    page_no=page_no,
                    bbox=bbox,
                )
            )
            return
        # Group-like nodes carry their children: Docling labels them
        # "group", "form_area", "key_value_area", "list", ...
        children = item.get("children")
        if isinstance(children, list) and children:
            walk(children)

    def walk(items: list[Any]) -> None:
        for item in items:
            if not isinstance(item, dict):
                continue
            ref = item.get("$ref")
            if isinstance(ref, str):
                match = _REF_RE.fullmatch(ref)
                if match is not None and match.group(1) in _IGNORED_REF_KINDS:
                    continue
                resolved = resolve(ref)
                if resolved is None:
                    warnings.append(f"unresolved body reference: {ref}")
                    continue
                handle(resolved)
            else:
                handle(item)

    walk(children)
    if skipped_headers:
        warnings.append(f"skipped {skipped_headers} page header/footer block(s)")
    if stripped_furniture:
        detail = ", ".join(f"{name} x{count}" for name, count in sorted(stripped_furniture.items()))
        warnings.append(f"stripped running furniture: {detail}")
    if skipped_empty:
        warnings.append(f"skipped {skipped_empty} furniture-only block(s)")
    return blocks


def _with_docling_marker(item: dict[str, Any], text: str) -> str:
    """Re-attach Docling's ``marker`` when it is absent from ``text``.

    Docling stores list enumerators (``2.``, ``(1)``, ``(a)``) separately on
    ``list_item`` items; its ``text`` omits them while ``orig`` includes them.
    Canonical blocks keep the marker so statutory numbering survives loading.
    """
    marker = item.get("marker")
    if not isinstance(marker, str):
        return text
    marker = marker.strip()
    if not marker:
        return text
    stripped = text.lstrip()
    if stripped.startswith(marker) and (
        len(stripped) == len(marker) or stripped[len(marker)].isspace()
    ):
        return text
    return f"{marker} {stripped}" if stripped else text


def _is_table_item(item: dict[str, Any]) -> bool:
    """Detect table items by label or by their grid payload.

    Docling also labels some tables ``document_index``; both carry a
    ``data`` dict with ``grid``/``table_cells``.
    """
    if item.get("label") == "table":
        return True
    data = item.get("data")
    return isinstance(data, dict) and any(key in data for key in ("grid", "table_cells"))


def _blocks_from_markdown(text: str) -> list[SourceBlock]:
    """Markdown fallback: heading-led text blocks + pipe tables (no pages)."""
    blocks: list[SourceBlock] = []
    lines = text.splitlines()
    index = 0
    counter = 0
    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if _HEADING_RE.match(stripped):
            buffer = [line]
            index += 1
            while (
                index < len(lines)
                and not _HEADING_RE.match(lines[index].strip())
                and "|" not in lines[index]
            ):
                buffer.append(lines[index])
                index += 1
            blocks.append(_text_block(f"md-{counter}", "\n".join(buffer)))
            counter += 1
            continue
        if (
            "|" in stripped
            and index + 1 < len(lines)
            and _TABLE_SEPARATOR_RE.match(lines[index + 1].strip())
        ):
            rows = [line]
            index += 1
            while index < len(lines) and "|" in lines[index]:
                rows.append(lines[index])
                index += 1
            grid = _parse_pipe_table(rows)
            if grid:
                blocks.append(
                    SourceBlock(
                        block_id=f"md-{counter}",
                        kind="table",
                        label="table",
                        table=TableData(grid=grid),
                    )
                )
                counter += 1
            continue
        if stripped:
            buffer = [line]
            index += 1
            while (
                index < len(lines)
                and lines[index].strip()
                and not _HEADING_RE.match(lines[index].strip())
                and "|" not in lines[index]
            ):
                buffer.append(lines[index])
                index += 1
            blocks.append(_text_block(f"md-{counter}", "\n".join(buffer)))
            counter += 1
            continue
        index += 1
    return blocks


def _text_block(block_id: str, text: str) -> SourceBlock:
    cleaned = strip_markdown_image_refs(text).strip()
    return SourceBlock(block_id=block_id, kind="text", label="text", text=cleaned)


def _parse_pipe_table(rows: list[str]) -> list[list[str]]:
    grid: list[list[str]] = []
    for row in rows:
        if _TABLE_SEPARATOR_RE.match(row.strip()):
            continue
        cells = row.split("|")
        if cells and not cells[0].strip():
            cells = cells[1:]
        if cells and not cells[-1].strip():
            cells = cells[:-1]
        grid.append([cell.strip() for cell in cells])
    return grid


def _to_bbox(value: Any) -> BBox | None:
    if not isinstance(value, dict):
        return None
    try:
        return (
            float(value["l"]),
            float(value["t"]),
            float(value["r"]),
            float(value["b"]),
        )
    except (KeyError, TypeError, ValueError):
        return None
