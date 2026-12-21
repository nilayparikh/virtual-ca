"""Pack loading, manifest validation, zip safety and fingerprint tests."""

from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path

import pytest

from tests.unit.packs.helpers import (
    ALL_EXAMPLES,
    HRA_V1,
    make_docling_document,
    write_json,
)
from virtual_ca.packs.loader import load_pack
from virtual_ca.packs.models import PackAnnotations, PackLoadError, PackManifest

EXPECTED = {
    "01-hra-exemption": ("HRA_EXEMPTION", "mandatory", "v1"),
    "02-hra-exemption-revision": ("HRA_EXEMPTION", "mandatory", "v2"),
    "03-efiling-return-procedure": ("EFILING_RETURN_PROCEDURE", "mandatory", "v1"),
    "04-tds-salary-compliance": ("TDS_SALARY_COMPLIANCE", "mandatory", "v1"),
    "05-tax-slab-introduction": ("TAX_SLAB_STRUCTURE", "developmental", "v1"),
    "06-rebate-marginal-relief": ("REBATE_MARGINAL_RELIEF", "developmental", "v1"),
    "07-advance-tax-instalments": ("ADVANCE_TAX_INSTALMENTS", "developmental", "v1"),
}


def _copy_pack(tmp_path: Path, source: Path = HRA_V1) -> Path:
    target = tmp_path / source.name
    shutil.copytree(source, target)
    return target


def _zip_pack(source: Path, archive: Path) -> Path:
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(source.rglob("*")):
            if path.is_file():
                zf.write(path, path.relative_to(source).as_posix())
    return archive


def _rewrite_manifest(pack_dir: Path, change: object) -> None:
    manifest_path = pack_dir / "pack.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    if callable(change):
        change(payload)
    write_json(manifest_path, payload)


def test_all_examples_load_with_expected_identity_and_fingerprints() -> None:
    packs = [load_pack(path) for path in ALL_EXAMPLES]
    assert len(packs) == 7
    by_dir = {path.name: load_pack(path) for path in ALL_EXAMPLES}
    for name, (pack_id, track, revision) in EXPECTED.items():
        loaded = by_dir[name]
        assert loaded.manifest.pack_id == pack_id
        assert loaded.manifest.track == track
        assert loaded.manifest.revision == revision
        assert len(loaded.fingerprint) == 64
        assert len(loaded.manifest_sha256) == 64
        assert loaded.documents
        for document in loaded.documents:
            assert document.docling["schema_name"] == "DoclingDocument"
            assert len(document.doc_id) == 16
            assert len(document.docling_sha256) == 64
    # HRA v1/v2 share pack_id but have different fingerprints/revisions.
    hra1, hra2 = by_dir[HRA_V1.name], by_dir["02-hra-exemption-revision"]
    assert hra1.manifest.pack_id == hra2.manifest.pack_id
    assert hra1.fingerprint != hra2.fingerprint
    assert len({pack.manifest.pack_id for pack in packs}) == 6


def test_zip_pack_matches_directory_and_is_revalidated(tmp_path: Path) -> None:
    directory_pack = load_pack(HRA_V1)
    archive = _zip_pack(HRA_V1, tmp_path / "hra.zip")
    zipped_pack = load_pack(archive)
    assert zipped_pack.fingerprint == directory_pack.fingerprint
    assert zipped_pack.manifest == directory_pack.manifest


def test_zip_rejects_traversal_symlink_and_unexpected_entries(tmp_path: Path) -> None:
    traversal = tmp_path / "traversal.zip"
    with zipfile.ZipFile(traversal, "w") as zf:
        zf.writestr("../evil.txt", "nope")
    with pytest.raises(PackLoadError, match="unsafe archive entry"):
        load_pack(traversal)

    unexpected = tmp_path / "unexpected.zip"
    with zipfile.ZipFile(unexpected, "w") as zf:
        zf.writestr("pack.json", "{}")
        zf.writestr("notes.txt", "surprise")
    with pytest.raises(PackLoadError, match="unexpected archive entry"):
        load_pack(unexpected)

    symlink = tmp_path / "symlink.zip"
    with zipfile.ZipFile(symlink, "w") as zf:
        info = zipfile.ZipInfo("pack.json")
        info.external_attr = 0o120777 << 16
        zf.writestr(info, "{}")
    with pytest.raises(PackLoadError, match="symlink"):
        load_pack(symlink)


def test_manifest_schema_and_path_validation(tmp_path: Path) -> None:
    pack_dir = _copy_pack(tmp_path)
    _rewrite_manifest(pack_dir, lambda p: p.update({"track": "statutory"}))
    with pytest.raises(PackLoadError, match="track"):
        load_pack(pack_dir)

    pack_dir = _copy_pack(tmp_path / "extra", HRA_V1)
    _rewrite_manifest(pack_dir, lambda p: p.update({"effective_from": "2026-04-01"}))
    with pytest.raises(PackLoadError, match="Extra inputs are not permitted"):
        load_pack(pack_dir)

    pack_dir = _copy_pack(tmp_path / "duplicate", HRA_V1)
    _rewrite_manifest(
        pack_dir,
        lambda p: p["documents"].append(dict(p["documents"][0])),
    )
    with pytest.raises(PackLoadError, match="duplicate document_id"):
        load_pack(pack_dir)

    pack_dir = _copy_pack(tmp_path / "traversal", HRA_V1)
    _rewrite_manifest(pack_dir, lambda p: p["documents"][0].update({"docling": "../x.json"}))
    with pytest.raises(PackLoadError, match=r"\.\."):
        load_pack(pack_dir)

    pack_dir = _copy_pack(tmp_path / "missing", HRA_V1)
    _rewrite_manifest(
        pack_dir, lambda p: p["documents"][0].update({"docling": "documents/missing.json"})
    )
    with pytest.raises(PackLoadError, match="missing pack file"):
        load_pack(pack_dir)


def test_wrapped_docling_accepted_and_invalid_docling_rejected(tmp_path: Path) -> None:
    pack_dir = _copy_pack(tmp_path)
    doc_path = pack_dir / "documents" / "hra-operational-guidance" / "document.json"
    raw = json.loads(doc_path.read_text(encoding="utf-8"))
    doc_path.write_text(
        json.dumps({"document": {"json_content": json.dumps(raw)}}),
        encoding="utf-8",
    )
    loaded = load_pack(pack_dir)
    assert loaded.documents[0].docling["schema_name"] == "DoclingDocument"

    bad_dir = tmp_path / "bad-docling"
    shutil.copytree(HRA_V1, bad_dir)
    (bad_dir / "documents" / "hra-operational-guidance" / "document.json").write_text(
        json.dumps({"hello": "world"}), encoding="utf-8"
    )
    with pytest.raises(PackLoadError, match="DoclingDocument"):
        load_pack(bad_dir)


def test_fingerprint_changes_with_document_content(tmp_path: Path) -> None:
    before = load_pack(HRA_V1)
    pack_dir = _copy_pack(tmp_path)
    doc_path = pack_dir / "documents" / "hra-operational-guidance" / "document.json"
    payload = json.loads(doc_path.read_text(encoding="utf-8"))
    payload["texts"][0]["text"] = "Changed title"
    write_json(doc_path, payload)
    after = load_pack(pack_dir)
    assert before.manifest_sha256 == after.manifest_sha256
    assert before.fingerprint != after.fingerprint


def test_annotations_models_reject_duplicate_keys_and_bad_relation() -> None:
    with pytest.raises(ValueError, match="duplicate fact key"):
        PackAnnotations.model_validate(
            {
                "facts": [
                    {"key": "a.b", "value": 1, "quote": "value one"},
                    {"key": "a.b", "value": 2, "quote": "value two"},
                ]
            }
        )
    with pytest.raises(ValueError, match="relation"):
        PackAnnotations.model_validate(
            {
                "links": [
                    {
                        "target_uid": "ITA_2025:SEC:1",
                        "relation": "unsupported-relation",
                        "quote": "some quote",
                    }
                ]
            }
        )


def test_manifest_rejects_bad_ids_and_accepts_minimal_manifest() -> None:
    manifest = PackManifest.model_validate(
        {
            "format_version": 1,
            "pack_id": "WIDGET_OPS",
            "track": "developmental",
            "title": "Widgets",
            "documents": [{"document_id": "guide", "title": "Guide", "docling": "guide.json"}],
        }
    )
    assert manifest.documents[0].docling == "guide.json"
    with pytest.raises(ValueError, match="pack_id"):
        PackManifest.model_validate(
            {
                "format_version": 1,
                "pack_id": "bad id",
                "track": "mandatory",
                "title": "Bad",
                "documents": [{"document_id": "guide", "title": "Guide", "docling": "g.json"}],
            }
        )


def test_build_docling_helper_roundtrip(tmp_path: Path) -> None:
    doc = make_docling_document("Test", [("Heading", ["Body text"])])
    assert doc["body"]["children"][0]["$ref"] == "#/texts/0"
    assert doc["texts"][1]["text"] == "Body text"
