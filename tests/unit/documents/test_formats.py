"""Tests for bundle format detection, unwrapping, and metadata inference."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from virtual_ca.documents.formats import (
    detect_format,
    infer_metadata,
    load_metadata_json,
    unwrap_docling,
)
from virtual_ca.models import BundleMetadata

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def test_detect_format_classifies_shapes() -> None:
    assert detect_format({"schema_name": "DoclingDocument", "body": {}}) == "docling_json_raw"
    assert detect_format({"document": {"json_content": {"schema_name": "DoclingDocument"}}}) == (
        "docling_wrapped"
    )
    assert detect_format("# Heading") == "markdown"
    assert detect_format([1, 2]) is None
    assert detect_format({"unrelated": True}) is None


def test_unwrap_finds_document_and_markdown() -> None:
    inner = {"schema_name": "DoclingDocument", "body": {"children": []}}
    payload = {
        "data": {
            "result": {
                "document": {"json_content": json.dumps(inner), "md_content": "# Markdown export"}
            }
        }
    }
    unwrapped = unwrap_docling(payload)
    assert unwrapped.document == inner
    assert unwrapped.markdown == "# Markdown export"


def test_unwrap_json_content_as_object() -> None:
    inner = {"schema_name": "DoclingDocument"}
    unwrapped = unwrap_docling({"document": {"json_content": inner}})
    assert unwrapped.document == inner


def test_unwrap_bounded_depth_and_missing() -> None:
    payload: object = {"json_content": {"schema_name": "DoclingDocument"}}
    for _ in range(10):
        payload = {"wrapper": payload}
    assert unwrap_docling(payload).document is None
    assert unwrap_docling({"json_content": "not json"}).document is None
    assert unwrap_docling(42).document is None


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("Income-Tax-Act-2025.pdf", ("ITA_2025", "act_document", "in_force", 2025)),
        ("income-tax-act-1961.pdf", ("ITA_1961", "bare_act", "repealed", 1961)),
        ("Income Tax Rules, 2026.pdf", ("ITR_2026", "rules", "in_force", 2026)),
        ("Income-tax Rules 1962.pdf", ("ITR_1962", "rules", "repealed", 1962)),
        (
            "Income_Tax_Act_2025_as_amended_by_FA_Act_2026.pdf",
            ("ITA_2025", "act_document", "in_force", 2025),
        ),
        (
            "En-Notified-IT-Rules-2026-20-03-2026.pdf",
            ("ITR_2026", "rules", "in_force", 2026),
        ),
    ],
)
def test_infer_metadata_from_filename(filename: str, expected: tuple[str, str, str, int]) -> None:
    metadata = infer_metadata(filename=filename)
    assert metadata is not None
    code, doc_type, status, year = expected
    assert metadata.statute_code == code
    assert metadata.doc_type == doc_type
    assert metadata.status == status
    assert metadata.year == year


def test_infer_metadata_from_content_and_override() -> None:
    metadata = infer_metadata(content="# Income-tax Act, 2025\n")
    assert metadata is not None
    assert metadata.statute_code == "ITA_2025"

    override = infer_metadata(filename="unknown.pdf", statute_override="ITR_2026")
    assert override is not None
    assert override.statute_code == "ITR_2026"

    assert infer_metadata(filename="unidentified.pdf", content="nothing here") is None


def test_load_metadata_json_parses_known_and_extra_fields() -> None:
    metadata = load_metadata_json(FIXTURES / "metadata.json")
    assert metadata is not None
    assert metadata.statute_code == "ITA_2025"
    assert metadata.statute_name == "Income-tax Act, 2025"
    assert metadata.effective_from is not None
    assert metadata.statute_aliases == ["ITA 2025"]
    assert metadata.extra == {"custom_field": "stored in extra"}


def test_load_metadata_json_absent_returns_none(tmp_path: Path) -> None:
    assert load_metadata_json(tmp_path / "metadata.json") is None


def test_load_metadata_json_invalid_raises(tmp_path: Path) -> None:
    bad = tmp_path / "metadata.json"
    bad.write_text("not json", encoding="utf-8")
    with pytest.raises(ValueError, match="cannot parse"):
        load_metadata_json(bad)

    listy = tmp_path / "listy.json"
    listy.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON object"):
        load_metadata_json(listy)


def test_bundle_metadata_extra_roundtrip() -> None:
    metadata = BundleMetadata(statute_code="ITA_2025", extra={"a": 1})
    assert metadata.model_dump()["extra"] == {"a": 1}
