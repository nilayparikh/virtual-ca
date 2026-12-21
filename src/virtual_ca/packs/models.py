"""Strict contracts for Information Pack manifests, annotations and reports."""

from __future__ import annotations

import json
import re
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from virtual_ca.models import (
    InfoUnitKind,
    PackRelation,
    PackTrack,
    _Model,
)
from virtual_ca.packs.paths import validate_relative_path

PACK_ID_PATTERN = r"^[A-Z][A-Z0-9_]{2,63}$"
DOCUMENT_ID_PATTERN = r"^[a-z][a-z0-9_-]{1,63}$"
FACT_KEY_PATTERN = r"^[a-z][a-z0-9_.-]{1,95}$"
TARGET_UID_PATTERN = r"^[A-Z0-9_]+(?::[A-Za-z0-9_.\-]+){1,5}$"

_PACK_ID_RE = re.compile(PACK_ID_PATTERN)
_FACT_KEY_RE = re.compile(FACT_KEY_PATTERN)


class PackLoadError(ValueError):
    """Raised when a pack directory/archive cannot be read or parsed safely."""


class PackValidationError(ValueError):
    """Raised when a pack fails schema, annotation, anchor or grounding validation."""

    def __init__(self, errors: list[str] | str) -> None:
        if isinstance(errors, str):
            self.errors = [errors]
        else:
            self.errors = list(errors)
        super().__init__("; ".join(self.errors) if self.errors else "invalid information pack")


class PackNotFoundError(LookupError):
    """Raised when a pack_id is not present in the registry."""


class PackDocumentRef(_Model):
    """One Docling document referenced by ``pack.json``."""

    document_id: str = Field(pattern=DOCUMENT_ID_PATTERN)
    title: str = Field(min_length=1)
    docling: str = Field(min_length=1)
    annotations: str | None = None

    @field_validator("docling", "annotations")
    @classmethod
    def _safe_path(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return validate_relative_path(value)


class PackManifest(_Model):
    """Strict ``pack.json`` contract (no effective-date or supersession fields)."""

    format_version: Literal[1]
    pack_id: str = Field(pattern=PACK_ID_PATTERN)
    revision: str | None = Field(default=None, max_length=64)
    track: PackTrack
    title: str = Field(min_length=1)
    issuer: str | None = None
    summary: str | None = None
    statute_codes: list[str] = Field(default_factory=list)
    documents: list[PackDocumentRef] = Field(min_length=1)

    @field_validator("revision", "issuer", "summary")
    @classmethod
    def _strip_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @model_validator(mode="after")
    def _unique_documents(self) -> PackManifest:
        seen: set[str] = set()
        for doc in self.documents:
            if doc.document_id in seen:
                raise ValueError(f"duplicate document_id {doc.document_id!r}")
            seen.add(doc.document_id)
        return self


class PackLink(_Model):
    """A statutory anchor link attached to the unit containing ``quote``."""

    target_uid: str = Field(pattern=TARGET_UID_PATTERN)
    relation: PackRelation = "supplements"
    quote: str = Field(min_length=3)
    unit_heading: str | None = None

    @field_validator("unit_heading")
    @classmethod
    def _clean_heading(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class PackFact(_Model):
    """A structured, evidence-grounded fact scoped to one pack."""

    key: str = Field(pattern=FACT_KEY_PATTERN)
    value: Any
    unit: str | None = None
    quote: str = Field(min_length=3)
    anchors: list[str] = Field(default_factory=list)
    unit_heading: str | None = None

    @field_validator("value")
    @classmethod
    def _json_scalar_or_structure(cls, value: Any) -> Any:
        if value is None:
            raise ValueError("fact value must not be null")
        try:
            json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"fact value must be JSON-serializable: {exc}") from exc
        return value

    @field_validator("anchors")
    @classmethod
    def _valid_anchor_uids(cls, values: list[str]) -> list[str]:
        for uid in values:
            if not re.fullmatch(TARGET_UID_PATTERN, uid):
                raise ValueError(f"invalid anchor UID {uid!r}")
        return list(dict.fromkeys(values))

    @field_validator("unit", "unit_heading")
    @classmethod
    def _clean_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class PackAnnotations(_Model):
    """Optional per-document ``annotations.json`` sidecar."""

    links: list[PackLink] = Field(default_factory=list)
    facts: list[PackFact] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_fact_keys(self) -> PackAnnotations:
        seen: set[str] = set()
        for fact in self.facts:
            if fact.key in seen:
                raise ValueError(f"duplicate fact key {fact.key!r} in annotations")
            seen.add(fact.key)
        return self


class PackDocumentSummary(_Model):
    """Per-document validation/learning summary."""

    document_id: str
    title: str
    doc_id: str
    docling_sha256: str
    annotations_sha256: str | None = None
    unit_count: int = 0
    fact_count: int = 0
    table_count: int = 0


class PackReport(_Model):
    """Outcome of validate/learn/list-show/remove operations."""

    pack_id: str
    track: PackTrack | None = None
    revision: str | None = None
    title: str | None = None
    fingerprint: str | None = None
    status: Literal["valid", "learned", "dry_run", "skipped", "removed"]
    replaced: bool = False
    dry_run: bool = False
    counts: dict[str, int] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    documents: list[PackDocumentSummary] = Field(default_factory=list)


class PackResetReport(_Model):
    """Outcome of a hard reset/removal sweep for mandatory/developmental packs."""

    track: PackTrack | None = None
    dry_run: bool = False
    removed_pack_ids: list[str] = Field(default_factory=list)
    packs_removed: int = 0
    chunks_removed: int = 0
    vectors_removed: int = 0
    nodes_removed: int = 0
    edges_removed: int = 0
    warnings: list[str] = Field(default_factory=list)


__all__ = [
    "DOCUMENT_ID_PATTERN",
    "FACT_KEY_PATTERN",
    "PACK_ID_PATTERN",
    "TARGET_UID_PATTERN",
    "InfoUnitKind",
    "PackAnnotations",
    "PackDocumentRef",
    "PackDocumentSummary",
    "PackFact",
    "PackLink",
    "PackLoadError",
    "PackManifest",
    "PackNotFoundError",
    "PackRelation",
    "PackReport",
    "PackResetReport",
    "PackValidationError",
]
