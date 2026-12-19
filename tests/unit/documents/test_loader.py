"""Tests for the offline bundle loader."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from virtual_ca.documents.formats import load_metadata_json
from virtual_ca.documents.loader import BundleLoadError, SourceBundleLoader

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def load_fixture(name: str):
    return SourceBundleLoader().load_file(FIXTURES / name)


def test_loads_raw_docling_fixture_with_reading_order_and_furniture() -> None:
    metadata = load_metadata_json(FIXTURES / "metadata.json")
    doc = SourceBundleLoader().load_file(FIXTURES / "docling_sections.json", metadata=metadata)

    assert doc.source_format == "docling_json_raw"
    assert doc.title == "Synthetic Act Fixture"
    assert doc.filename == "Income-Tax-Act-2025.pdf"
    assert doc.metadata.statute_code == "ITA_2025"
    assert len(doc.sha256) == 64
    assert doc.doc_id == doc.sha256[:16]
    assert doc.page_count == 5  # len(pages) preferred over max prov page

    # Reading order follows body.children (shuffled), not array order.
    assert [block.kind for block in doc.blocks] == [
        "text",
        "table",
        "text",
        "text",
        "table",
        "text",
        "text",
    ]
    assert doc.blocks[0].text is not None
    assert doc.blocks[0].text.startswith("Definitions. 2. (1)")
    # The footnote text (#/texts/8) is unreferenced → excluded.
    joined = "\n".join(block.text or "" for block in doc.blocks)
    assert "Rule 163" not in joined

    # Furniture skipped: labels + embedded patterns + standalone page numbers.
    assert "Direct Taxes Committee" not in joined
    assert "Income-tax Act, 2025 [Sec 1-3]" not in joined
    assert "123" not in joined
    assert any("page header/footer" in warning for warning in doc.warnings)
    assert any("running furniture" in warning for warning in doc.warnings)

    # Code-labeled prose is kept as a text block.
    code_block = next(block for block in doc.blocks if block.label == "code")
    assert code_block.text is not None
    assert "Short title, extent and commencement. 1. (1)" in code_block.text
    assert code_block.page_no == 2
    assert code_block.bbox == (40.0, 700.0, 400.0, 660.0)

    table = doc.blocks[1].table
    assert table is not None
    assert table.grid[2] == ["16", "Income from salary", "45", "17"]
    assert doc.blocks[1].page_no == 12


def test_sha256_is_stable_and_dedup_by_directory(tmp_path: Path) -> None:
    source = (FIXTURES / "docling_sections.json").read_bytes()
    (tmp_path / "copy-a.json").write_bytes(source)
    (tmp_path / "copy-b.json").write_bytes(source)
    (tmp_path / "metadata.json").write_bytes((FIXTURES / "metadata.json").read_bytes())

    documents = SourceBundleLoader().load_directory(tmp_path)
    assert len(documents) == 1
    assert hashlib.sha256(source).hexdigest() == documents[0].sha256
    assert "skipped duplicate bundle file" in documents[0].warnings[-1]


def test_loads_wrapped_fixture_with_markdown() -> None:
    doc = load_fixture("docling_wrapped.json")
    assert doc.source_format == "docling_wrapped"
    assert doc.metadata.statute_code == "ITA_2025"  # inferred from origin.filename
    assert doc.markdown is not None
    assert "Short title, extent and commencement" in doc.markdown
    assert len(doc.blocks) == 1
    assert doc.blocks[0].text is not None
    assert "1. (1) This Act" in doc.blocks[0].text
    assert doc.page_count == 1  # no pages dict → max prov page


def test_loads_markdown_fallback_with_table_and_stripped_images() -> None:
    doc = load_fixture("markdown_only.md")
    assert doc.source_format == "markdown"
    assert doc.metadata.statute_code == "ITA_2025"  # inferred from cover content
    assert doc.page_count is None
    assert [block.kind for block in doc.blocks] == ["text", "text", "text", "table"]
    assert doc.blocks[0].text == "# Income-tax Act, 2025"
    first = doc.blocks[1].text or ""
    assert "## 1. Short title, extent and commencement" in first
    assert "![Image]" not in first
    table = doc.blocks[3].table
    assert table is not None
    assert table.grid == [
        ["Term", "Meaning"],
        ["assessee", "a person by whom any tax is payable"],
        ["tax year", "the twelve months beginning on 1st April"],
    ]
    assert all(block.page_no is None for block in doc.blocks)


def test_sibling_markdown_attached_to_docling_document(tmp_path: Path) -> None:
    minimal = {
        "schema_name": "DoclingDocument",
        "origin": {"filename": "Income-Tax-Act-2025.pdf"},
        "body": {"children": [{"$ref": "#/texts/0"}]},
        "texts": [{"self_ref": "#/texts/0", "label": "text", "text": "Body. 1. (1) Text."}],
    }
    (tmp_path / "act.json").write_text(json.dumps(minimal), encoding="utf-8")
    (tmp_path / "act.md").write_text("# Cross-check export", encoding="utf-8")
    doc = SourceBundleLoader().load_file(tmp_path / "act.json")
    assert doc.markdown == "# Cross-check export"


def test_directory_with_only_markdown(tmp_path: Path) -> None:
    (tmp_path / "notes.md").write_text("# Income-tax Act, 2025\n\nBody text", encoding="utf-8")
    documents = SourceBundleLoader().load_directory(tmp_path)
    assert len(documents) == 1
    assert documents[0].source_format == "markdown"


def test_directory_errors_and_unrecognized_payloads(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(BundleLoadError, match="no Docling JSON or Markdown"):
        SourceBundleLoader().load_directory(empty)

    bogus = tmp_path / "bogus.json"
    bogus.write_text('{"totally": "unrelated"}', encoding="utf-8")
    with pytest.raises(BundleLoadError, match="unrecognized bundle payload"):
        SourceBundleLoader().load_file(bogus)

    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    with pytest.raises(BundleLoadError, match="cannot parse"):
        SourceBundleLoader().load_file(broken)

    with pytest.raises(BundleLoadError, match="not a file"):
        SourceBundleLoader().load_file(tmp_path / "missing.json")


def test_metadata_required_when_uninferrable(tmp_path: Path) -> None:
    minimal = {
        "schema_name": "DoclingDocument",
        "origin": {"filename": "mystery.pdf"},
        "body": {"children": []},
    }
    path = tmp_path / "mystery.json"
    path.write_text(json.dumps(minimal), encoding="utf-8")
    with pytest.raises(BundleLoadError, match="cannot infer statute metadata"):
        SourceBundleLoader().load_file(path)

    doc = SourceBundleLoader(statute_override="ITA_2025").load_file(path)
    assert doc.metadata.statute_code == "ITA_2025"


def test_pages_dict_preferred_for_page_count(tmp_path: Path) -> None:
    minimal = {
        "schema_name": "DoclingDocument",
        "origin": {"filename": "Income-Tax-Act-2025.pdf"},
        "body": {"children": [{"$ref": "#/texts/0"}]},
        "texts": [
            {
                "self_ref": "#/texts/0",
                "label": "text",
                "text": "Body. 1. (1) Text.",
                "prov": [{"page_no": 42}],
            }
        ],
        "pages": {"1": {"page_no": 1}, "2": {"page_no": 2}},
    }
    path = tmp_path / "act.json"
    path.write_text(json.dumps(minimal), encoding="utf-8")
    doc = SourceBundleLoader().load_file(path)
    assert doc.page_count == 2


def test_docling_list_markers_are_restored_without_duplication(tmp_path: Path) -> None:
    payload = {
        "schema_name": "DoclingDocument",
        "origin": {"filename": "Income-Tax-Act-2025.pdf"},
        "body": {
            "children": [{"$ref": f"#/texts/{index}"} for index in range(5)],
        },
        "texts": [
            {
                "self_ref": "#/texts/0",
                "label": "list_item",
                "marker": "2.",
                "text": "In this Act, unless the context otherwise requires-",
                "prov": [{"page_no": 1}],
            },
            {
                "self_ref": "#/texts/1",
                "label": "list_item",
                "marker": "(a)",
                "text": "clause body",
                "prov": [{"page_no": 1}],
            },
            {
                "self_ref": "#/texts/2",
                "label": "list_item",
                "marker": "2.",
                "text": "2. Already marked body",
                "prov": [{"page_no": 1}],
            },
            {
                "self_ref": "#/texts/3",
                "label": "text",
                "marker": "",
                "text": "No marker body",
                "prov": [{"page_no": 1}],
            },
            {
                "self_ref": "#/texts/4",
                "label": "list_item",
                "marker": 7,
                "text": "Non-string marker ignored",
                "prov": [{"page_no": 1}],
            },
        ],
    }
    path = tmp_path / "markers.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    doc = SourceBundleLoader().load_file(path)
    texts = [block.text for block in doc.blocks]
    assert texts == [
        "2. In this Act, unless the context otherwise requires-",
        "(a) clause body",
        "2. Already marked body",
        "No marker body",
        "Non-string marker ignored",
    ]
