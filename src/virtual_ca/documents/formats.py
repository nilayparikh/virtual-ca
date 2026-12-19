"""Bundle format detection, wrapper unwrapping, and statute metadata inference."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from virtual_ca.models import BundleMetadata, DocType, SourceFormat, StatuteStatus, _Model

MAX_UNWRAP_DEPTH = 5

# Keys that may wrap a DoclingDocument in docling-serve/job-result payloads.
_WRAPPER_KEYS = ("document", "data", "output", "result", "json_content")


class UnwrappedDocument(_Model):
    """Inner DoclingDocument and Markdown found inside a wrapped payload."""

    document: dict[str, Any] | None = None
    markdown: str | None = None


def is_docling_document(payload: Any) -> bool:
    """Return True when ``payload`` is a raw ``DoclingDocument`` dict."""
    return isinstance(payload, dict) and payload.get("schema_name") == "DoclingDocument"


def detect_format(payload: Any) -> SourceFormat | None:
    """Classify a parsed bundle payload (raw Docling / wrapped / markdown)."""
    if isinstance(payload, str):
        return "markdown"
    if not isinstance(payload, dict):
        return None
    if is_docling_document(payload):
        return "docling_json_raw"
    if unwrap_docling(payload).document is not None:
        return "docling_wrapped"
    return None


def unwrap_docling(payload: Any, *, max_depth: int = MAX_UNWRAP_DEPTH) -> UnwrappedDocument:
    """Recursively unwrap docling-serve/job-result wrappers to the document.

    Recognizes ``{"document": {"json_content": ...}}``, job-result envelopes,
    and ``json_content`` values serialized as JSON strings. Search is bounded
    to ``max_depth`` nesting levels. Returns the first DoclingDocument found
    plus any ``md_content`` string encountered in the wrapper chain.
    """
    document: dict[str, Any] | None = None

    def walk(value: Any, depth: int) -> None:
        nonlocal document
        if document is not None or depth > max_depth or not isinstance(value, dict):
            return
        if is_docling_document(value):
            document = value
            return
        for key in _WRAPPER_KEYS:
            inner = value.get(key)
            if inner is None:
                continue
            if isinstance(inner, str):
                try:
                    inner = json.loads(inner)
                except json.JSONDecodeError:
                    continue
            walk(inner, depth + 1)
            if document is not None:
                return

    def find_markdown(value: Any, depth: int) -> str | None:
        if depth > max_depth or not isinstance(value, dict):
            return None
        markdown = value.get("md_content")
        if isinstance(markdown, str) and markdown.strip():
            return markdown
        for key in _WRAPPER_KEYS:
            inner = value.get(key)
            if isinstance(inner, str):
                try:
                    inner = json.loads(inner)
                except json.JSONDecodeError:
                    continue
            found = find_markdown(inner, depth + 1)
            if found is not None:
                return found
        return None

    walk(payload, 0)
    if document is None:
        return UnwrappedDocument()
    return UnwrappedDocument(document=document, markdown=find_markdown(payload, 0))


# (pattern, statute_code, statute_name, doc_type, status, year)
_STATUTE_PATTERNS: tuple[tuple[re.Pattern[str], str, str, DocType, StatuteStatus, int], ...] = (
    (
        re.compile(r"income[\s_-]*tax[\s_-]*act[,\s_-]*2025", re.IGNORECASE),
        "ITA_2025",
        "Income-tax Act, 2025",
        "act_document",
        "in_force",
        2025,
    ),
    (
        re.compile(r"income[\s_-]*tax[\s_-]*act[,\s_-]*1961", re.IGNORECASE),
        "ITA_1961",
        "Income-tax Act, 1961",
        "bare_act",
        "repealed",
        1961,
    ),
    (
        re.compile(r"(?:income[\s_-]*tax[\s_-]*rules|it[\s_-]*rules)[,\s_-]*2026", re.IGNORECASE),
        "ITR_2026",
        "Income-tax Rules, 2026",
        "rules",
        "in_force",
        2026,
    ),
    (
        re.compile(r"(?:income[\s_-]*tax[\s_-]*rules|it[\s_-]*rules)[,\s_-]*1962", re.IGNORECASE),
        "ITR_1962",
        "Income-tax Rules, 1962",
        "rules",
        "repealed",
        1962,
    ),
)


def _match_statute_pattern(text: str) -> BundleMetadata | None:
    for pattern, code, name, doc_type, status, year in _STATUTE_PATTERNS:
        if pattern.search(text):
            return BundleMetadata(
                statute_code=code,
                statute_name=name,
                year=year,
                status=status,
                doc_type=doc_type,
            )
    return None


def infer_metadata(
    *,
    filename: str = "",
    docling_name: str = "",
    content: str = "",
    statute_override: str | None = None,
) -> BundleMetadata | None:
    """Infer statute metadata from filename/origin/cover content, or override.

    Returns ``None`` when no statute can be determined; callers should then
    require a ``metadata.json`` or a ``--statute`` override.
    """
    if statute_override and statute_override.strip():
        return BundleMetadata(statute_code=statute_override.strip())
    for source in (filename, docling_name):
        metadata = _match_statute_pattern(source)
        if metadata is not None:
            return metadata
    if content:
        return _match_statute_pattern(content[:5000])
    return None


_KNOWN_METADATA_FIELDS = set(BundleMetadata.model_fields) - {"extra"}


def load_metadata_json(path: Path) -> BundleMetadata | None:
    """Load and validate a bundle ``metadata.json`` (unknown keys → ``extra``).

    Returns ``None`` when the file is absent; raises ``ValueError`` (incl.
    pydantic ``ValidationError``) when present but invalid.
    """
    if not path.is_file():
        return None
    try:
        payload: Any = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise ValueError(f"cannot parse {path.name}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    known = {key: value for key, value in payload.items() if key in _KNOWN_METADATA_FIELDS}
    extra = {key: value for key, value in payload.items() if key not in _KNOWN_METADATA_FIELDS}
    return BundleMetadata(**known, extra=extra)
