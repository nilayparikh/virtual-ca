"""Generic pack unitizer and builder validation tests."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from tests.unit.packs.helpers import (
    HRA_V1,
    REBATE,
    SLAB,
    make_simple_pack,
    pack_anchor_uids,
    write_json,
)
from virtual_ca.packs.builder import build_pack, build_validated_pack, fact_grounded
from virtual_ca.packs.loader import load_pack
from virtual_ca.packs.models import PackFact, PackValidationError


def _anchors(path: Path) -> set[str]:
    return pack_anchor_uids(path)


def _copy_and_edit_annotations(tmp_path: Path, source: Path, mutate: object) -> Path:
    target = tmp_path / (source.name + "-edited")
    shutil.copytree(source, target)
    annotation_path = next(target.glob("documents/*/annotations.json"))
    payload = json.loads(annotation_path.read_text(encoding="utf-8"))
    if callable(mutate):
        mutate(payload)
    write_json(annotation_path, payload)
    return target


def test_build_hra_v1_structure_and_metadata() -> None:
    loaded = load_pack(HRA_V1)
    anchors = _anchors(HRA_V1)
    build = build_validated_pack(loaded, run_id="run-hra", anchor_exists=lambda uid: uid in anchors)
    assert build.errors == []
    assert build.unit_count == 5
    assert build.fact_count == 3
    assert build.table_count == 0
    assert build.counts["links"] == 4
    assert build.counts["anchors"] == 4
    assert build.counts["chunks"] == 8

    unit_uids = [chunk.uid for chunk in build.chunks if chunk.metadata.unit_kind != "fact"]
    assert unit_uids == [
        "PACK:HRA_EXEMPTION:UNIT:purpose-and-scope",
        "PACK:HRA_EXEMPTION:UNIT:eligibility-checklist",
        "PACK:HRA_EXEMPTION:UNIT:evidence-requirements",
        "PACK:HRA_EXEMPTION:UNIT:illustrative-payroll-treatment",
        "PACK:HRA_EXEMPTION:UNIT:review-and-update",
    ]
    for chunk in build.chunks:
        assert chunk.entity_type == "info_unit"
        assert chunk.statute_code is None
        assert chunk.metadata.track == "mandatory"
        assert chunk.metadata.pack_id == "HRA_EXEMPTION"
        assert chunk.metadata.revision == "v1"
        assert chunk.metadata.method == "deterministic"
        assert chunk.metadata.has_full_text is True

    fact = next(
        chunk
        for chunk in build.chunks
        if chunk.uid == "PACK:HRA_EXEMPTION:FACT:hra.rent_receipt_threshold"
    )
    assert fact.metadata.unit_kind == "fact"
    assert fact.metadata.fact_value == 100000
    assert fact.metadata.fact_unit == "INR"
    assert "hra.rent_receipt_threshold = 100000 INR" in fact.markdown_content
    assert "₹100,000" in fact.markdown_content
    assert fact.metadata.anchors == ["ITR_2026:RULE:205", "ITR_2026:FORM:124"]

    labels = [node.label for node in build.nodes]
    assert labels.count("InfoPack") == 1
    assert labels.count("InfoUnit") == 8
    pack_node = next(node for node in build.nodes if node.uid == "PACK:HRA_EXEMPTION")
    assert pack_node.properties["track"] == "mandatory"
    assert pack_node.properties["unit_count"] == 5
    assert pack_node.properties["fact_count"] == 3

    supplement_edges = [edge for edge in build.edges if edge.edge_type == "SUPPLEMENTS"]
    assert len(supplement_edges) == 10  # 4 unit links + 6 fact-anchor edges
    targets = {edge.target_uid for edge in supplement_edges}
    assert targets == anchors
    by_source: dict[str, set[str]] = {}
    for edge in supplement_edges:
        by_source.setdefault(edge.source_uid, set()).add(edge.target_uid)
    assert by_source["PACK:HRA_EXEMPTION:UNIT:purpose-and-scope"] == {"ITA_2025:SEC:19"}
    assert by_source["PACK:HRA_EXEMPTION:UNIT:illustrative-payroll-treatment"] == {
        "ITA_2025:SEC:392"
    }


def test_build_slab_table_unit_and_duplicate_quote_resolution(tmp_path: Path) -> None:
    loaded = load_pack(SLAB)
    anchors = _anchors(SLAB)
    build = build_validated_pack(
        loaded, run_id="run-slab", anchor_exists=lambda uid: uid in anchors
    )
    assert build.unit_count == 4  # background, illustrative slabs, table, application notes
    assert build.table_count == 1
    table = next(chunk for chunk in build.chunks if chunk.metadata.unit_kind == "table")
    assert table.title == "Illustrative slabs — Table 1"
    assert "| Total income slab | Rate |" in table.markdown_content
    assert "| Up to ₹400,000 | Nil |" in table.markdown_content
    facts = [chunk for chunk in build.chunks if chunk.metadata.unit_kind == "fact"]
    assert {chunk.metadata.fact_key for chunk in facts} == {
        "slab.first_threshold",
        "slab.nil_rate_band_ceiling",
        "slab.top_rate",
    }

    # Ambiguous quote without unit_heading is rejected with a helpful error.
    edited = _copy_and_edit_annotations(
        tmp_path,
        REBATE,
        lambda payload: payload["links"].append(
            {
                "target_uid": "ITA_2025:SEC:156",
                "relation": "references",
                "quote": "the rebate",
            }
        ),
    )
    loaded_edit = load_pack(edited)
    build_edit = build_pack(
        loaded_edit,
        run_id="run-edit",
        anchor_exists=lambda uid: uid in _anchors(edited),
    )
    assert any("matches" in error and "unit_heading" in error for error in build_edit.errors)


def test_build_validation_errors_anchor_quote_grounding(tmp_path: Path) -> None:
    # Missing anchor.
    edited = _copy_and_edit_annotations(
        tmp_path / "anchor",
        HRA_V1,
        lambda payload: payload["links"][0].update({"target_uid": "ITA_2025:SEC:999"}),
    )
    build = build_pack(
        load_pack(edited), run_id="r", anchor_exists=lambda uid: uid in _anchors(HRA_V1)
    )
    assert any("statutory anchor not found: ITA_2025:SEC:999" in e for e in build.errors)

    # Missing quote.
    edited = _copy_and_edit_annotations(
        tmp_path / "quote",
        HRA_V1,
        lambda payload: payload["links"][0].update({"quote": "this sentence is absent"}),
    )
    build = build_pack(
        load_pack(edited), run_id="r", anchor_exists=lambda uid: uid in _anchors(HRA_V1)
    )
    assert any("quote not found in any unit" in e for e in build.errors)

    # Fact value not grounded in its quote.
    edited = _copy_and_edit_annotations(
        tmp_path / "grounding",
        HRA_V1,
        lambda payload: payload["facts"][0].update({"value": 999999}),
    )
    build = build_pack(
        load_pack(edited), run_id="r", anchor_exists=lambda uid: uid in _anchors(HRA_V1)
    )
    assert any("is not grounded in quote" in e for e in build.errors)

    # Missing fact anchor.
    edited = _copy_and_edit_annotations(
        tmp_path / "fact-anchor",
        HRA_V1,
        lambda payload: payload["facts"][0].update({"anchors": ["ITR_2026:RULE:999"]}),
    )
    build = build_pack(
        load_pack(edited), run_id="r", anchor_exists=lambda uid: uid in _anchors(HRA_V1)
    )
    assert any("statutory anchor not found: ITR_2026:RULE:999" in e for e in build.errors)


def test_mandatory_requires_anchor_developmental_warns(tmp_path: Path) -> None:
    no_annotations = {"links": [], "facts": []}
    mandatory_dir = make_simple_pack(
        tmp_path / "mandatory",
        pack_id="MANDATORY_NO_ANCHOR",
        track="mandatory",
        annotations=no_annotations,
    )
    mandatory_loaded = load_pack(mandatory_dir)
    build = build_pack(mandatory_loaded, run_id="r", anchor_exists=lambda uid: True)
    assert any("mandatory pack must anchor" in e for e in build.errors)
    with pytest.raises(PackValidationError) as exc_info:
        build_validated_pack(mandatory_loaded, run_id="r", anchor_exists=lambda uid: True)
    assert any("mandatory pack must anchor" in e for e in exc_info.value.errors)

    developmental_dir = make_simple_pack(
        tmp_path / "developmental",
        pack_id="DEVELOPMENTAL_NO_ANCHOR",
        track="developmental",
        annotations=no_annotations,
    )
    dev_loaded = load_pack(developmental_dir)
    dev_build = build_validated_pack(dev_loaded, run_id="r", anchor_exists=lambda uid: True)
    assert dev_build.errors == []
    assert any("no statutory anchors" in warning for warning in dev_build.warnings)
    assert dev_build.anchor_count == 0


def test_domain_neutral_pack_uses_same_generic_pipeline(tmp_path: Path) -> None:
    pack_dir = make_simple_pack(tmp_path / "widget", pack_id="WIDGET_OPS", track="mandatory")
    loaded = load_pack(pack_dir)
    assert "tax" not in loaded.manifest.title.casefold()
    build = build_validated_pack(
        loaded,
        run_id="run-widget",
        anchor_exists=lambda uid: uid == "WIDGET_2026:SEC:1",
    )
    assert build.unit_count == 1
    assert build.fact_count == 1
    assert build.chunks[0].metadata.pack_id == "WIDGET_OPS"
    fact_edges = [
        edge for edge in build.edges if edge.source_uid.endswith("FACT:widget.register_name")
    ]
    assert fact_edges
    assert fact_edges[0].target_uid == "WIDGET_2026:SEC:1"


def test_duplicate_fact_key_across_documents_rejected(tmp_path: Path) -> None:
    pack_dir = make_simple_pack(tmp_path / "dupdoc", pack_id="DUP_FACTS", track="developmental")
    manifest_path = pack_dir / "pack.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    # Add a second document in the same folder with a different quote and the same fact key.
    second_dir = pack_dir / "documents" / "widget-guide-2"
    write_json(
        second_dir / "document.json",
        {
            "schema_name": "DoclingDocument",
            "version": "1.12.0",
            "name": "Second widget guide",
            "body": {"children": [{"$ref": "#/texts/0"}, {"$ref": "#/texts/1"}]},
            "texts": [
                {
                    "self_ref": "#/texts/0",
                    "label": "section_header",
                    "text": "Register",
                    "prov": [{"page_no": 1}],
                },
                {
                    "self_ref": "#/texts/1",
                    "label": "text",
                    "text": "Every widget request must be entered in the register daily.",
                    "prov": [{"page_no": 1}],
                },
            ],
        },
    )
    write_json(
        second_dir / "annotations.json",
        {
            "facts": [
                {
                    "key": "widget.register_name",
                    "value": True,
                    "quote": "must be entered in the register daily",
                }
            ]
        },
    )
    manifest["documents"].append(
        {
            "document_id": "widget-guide-2",
            "title": "Second widget guide",
            "docling": "documents/widget-guide-2/document.json",
            "annotations": "documents/widget-guide-2/annotations.json",
        }
    )
    write_json(manifest_path, manifest)
    loaded = load_pack(pack_dir)
    build = build_pack(loaded, run_id="r", anchor_exists=lambda uid: uid == "WIDGET_2026:SEC:1")
    assert any("duplicate fact key across pack documents" in e for e in build.errors)


def test_fact_grounded_helpers() -> None:
    assert fact_grounded(PackFact(key="a.b", value=400000, quote="ends at ₹400,000."))
    assert not fact_grounded(PackFact(key="a.b", value=400000, quote="ends at ₹400,000.50"))
    assert fact_grounded(PackFact(key="a.b", value="Form 138", quote="file in Form 138 quarterly"))
    assert not fact_grounded(PackFact(key="a.b", value="Form 138", quote="file in Form 130"))
    assert fact_grounded(PackFact(key="a.b", value=True, quote="this is true for all cases"))
    assert not fact_grounded(PackFact(key="a.b", value=True, quote="this is false"))
