"""Local regression against the real reference bundle (skipped when absent).

``data/examples/income-tax-bare-2025-india/proprietary/`` raw data is git-ignored; these assertions
cover canonical blocks (302 tables in the normalized bundle / 303 in the raw
bundle, furniture stripping), baseline segmentation, and deterministic learn
(536 mapping rows, 43 degraded rotated tables excluded, validated zero-reject
commit). The bundle loads from ``bundle.json`` (normalized) with fallback to the
raw ``Income-Tax-Act-2025.json``.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import chromadb
import pytest

from virtual_ca.config import Settings
from virtual_ca.documents.formats import load_metadata_json
from virtual_ca.documents.loader import SourceBundleLoader
from virtual_ca.documents.mapping_tables import parse_mapping_tables
from virtual_ca.documents.segmentation import segment_sections
from virtual_ca.documents.tables import build_manifests
from virtual_ca.learning.agent import LearningAgent
from virtual_ca.models import SourceDocument
from virtual_ca.storage.factory import create_local_storage

_BUNDLE_DIR = Path("data/examples/income-tax-bare-2025-india/proprietary")
BUNDLE = next(
    (
        candidate
        for candidate in (_BUNDLE_DIR / "bundle.json", _BUNDLE_DIR / "Income-Tax-Act-2025.json")
        if candidate.is_file()
    ),
    _BUNDLE_DIR / "bundle.json",
)
GOV_ACT_DIR = Path("data/examples/income-tax-bare-2025-india/act")
GOV_RULES_DIR = Path("data/examples/income-tax-bare-2025-india/rules")


def _gov_bundle(bundle_dir: Path) -> Path:
    candidates = sorted(path for path in bundle_dir.glob("*.json") if path.name != "metadata.json")
    return candidates[0] if candidates else bundle_dir / "bundle.json"


GOV_ACT_BUNDLE = _gov_bundle(GOV_ACT_DIR)
GOV_RULES_BUNDLE = _gov_bundle(GOV_RULES_DIR)
# The normalized bundle drops the front-matter author table (p11): 302 tables;
# the raw bundle has 303. Both carry the same 29 clean mapping tables.
EXPECTED_TABLES = 302 if BUNDLE.name == "bundle.json" else 303


def load_reference() -> SourceDocument:
    """Load the reference bundle file with its directory metadata.json, if present."""
    loader = SourceBundleLoader()
    metadata = load_metadata_json(BUNDLE.parent / "metadata.json")
    return loader.load_file(BUNDLE, metadata=metadata)


pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not BUNDLE.is_file(), reason="reference bundle not present"),
]


def test_reference_bundle_loads_to_canonical_blocks() -> None:
    doc = load_reference()
    assert doc.source_format == "docling_json_raw"
    assert doc.page_count == 910
    assert len(doc.sha256) == 64
    assert doc.metadata.statute_code == "ITA_2025"
    assert sum(1 for block in doc.blocks if block.kind == "table") == EXPECTED_TABLES
    # Raw bundle starts with the cover text (p1); normalized starts at the p12
    # mapping table (front matter removed). Either way blocks are populated.
    assert doc.blocks[0].page_no in (1, 12)

    joined = "\n".join(block.text or "" for block in doc.blocks)
    assert "Direct Taxes Committee" not in joined
    assert "[Sec" not in joined


def test_reference_bundle_table_manifests() -> None:
    doc = load_reference()
    manifests = build_manifests(doc)
    assert len(manifests) == EXPECTED_TABLES
    # The 29 clean section-mapping tables on pp. 12-40 get the deterministic
    # mapping guess; the rotated schedule tables do not.
    mapping = [
        manifest for manifest in manifests if manifest.classification == "comparative_mapping_table"
    ]
    assert len(mapping) >= 29
    assert all(manifest.n_cols >= 1 and manifest.n_rows >= 1 for manifest in manifests)


def test_reference_bundle_baseline_segmentation() -> None:
    doc = load_reference()
    result = segment_sections(doc.blocks, expected=range(1, 537))
    assert len(result.sections) >= 400
    assert result.sections[0].section_number == 1
    assert result.sections[0].page_no == 84
    assert result.sections[-1].section_number == 536
    missing = [w for w in result.warnings if w.startswith("sections not detected")]
    assert len(missing) == 1  # baseline report; deterministic learn reports misses


def test_reference_bundle_span_expanded_mapping_rows() -> None:
    doc = load_reference()
    result = parse_mapping_tables(doc, build_manifests(doc))
    by_number = {m.new_section_number: m for m in result.mappings}
    # Vertical spans in the PDF mapping table repeat the new-section cell in
    # each row; all old refs must accumulate instead of overwriting earlier rows.
    assert [ref.base for ref in by_number[123].old_refs] == ["80C", "80CCC", "80CCE"]
    assert [ref.base for ref in by_number[122].old_refs] == ["80A", "80AB", "80AC", "80B"]
    assert [ref.base for ref in by_number[152].old_refs] == ["80RRB"]
    assert [ref.base for ref in by_number[153].old_refs] == ["80TTA", "80TTB"]
    assert sum(len(m.old_refs) for m in result.mappings) == 659


def test_reference_bundle_deterministic_learn(tmp_path: Path) -> None:
    storage = create_local_storage(
        tmp_path / "kb",
        chroma_client=chromadb.EphemeralClient(),
        collection_name="reference_bundle_learn",
    )
    agent = LearningAgent(storage, settings=Settings(_env_file=None))
    doc = load_reference()
    report = asyncio.run(
        agent.learn_document(doc, run_id="reference-learn", mode="off", dry_run=True)
    )
    assert report.status == "dry_run"
    assert report.rejected == []  # every deterministic proposal validates
    assert report.counts["mappings"] == 536
    assert report.counts["sections"] >= 490  # remaining misses reported in warnings
    assert report.counts["degraded_tables"] == 43  # rotated schedule tables excluded
    assert report.counts["maps_from_edges"] >= 550
    assert report.counts["chunks"] >= 3000
    assert report.counts["nodes"] >= 3800
    assert report.counts["edges"] >= 6000
    assert any("sections not detected" in w for w in report.warnings)
    storage.close()


def test_reference_bundle_auto_dry_run_limited(tmp_path: Path) -> None:
    from tests.unit.learning.helpers import make_llm

    storage = create_local_storage(
        tmp_path / "kb_auto",
        chroma_client=chromadb.EphemeralClient(),
        collection_name="reference_bundle_auto",
        embedding_dim=8,
    )
    settings = Settings(_env_file=None, embedding_dim=8)
    batch_sizes: list[int] = []

    def handler(payload: object, prompt: str, data: dict[str, object]) -> object:
        del payload
        if prompt == "table_classifier_v1":
            tables = data["tables"]
            assert isinstance(tables, list)
            batch_sizes.append(len(tables))
            return {
                "tables": [
                    {
                        "table_id": entry["table_id"],
                        "classification": "other",
                        "confidence": 0.85,
                        "column_roles": {
                            "new_col": None,
                            "old_col": None,
                            "title_col": None,
                            "page_col": None,
                            "remarks_col": None,
                        },
                        "direction": None,
                        "statute_hint": None,
                        "applicability_hint": None,
                        "notes": None,
                    }
                    for entry in tables
                ]
            }
        if prompt == "section_enricher_v1":
            section_number = str(data["section_number"])
            text = str(data["section_text"])
            return {
                "context_header": f"Context header for section {section_number}.",
                "applicability": {
                    "statute_year": None,
                    "assessment_year": None,
                    "tax_year": None,
                    "taxpayer_categories": [],
                    "regime": "unspecified",
                    "conditions": [],
                },
                "concepts": [],
                "implicit_links": [],
                "summary": f"Summary of section {section_number}.",
                "mapping_explanation": None,
                "evidence_quotes": [text[:80].strip()],
                "confidence": 0.9,
            }
        raise AssertionError(f"unexpected prompt {prompt}")

    llm = make_llm(settings, handler, cache=storage.llm_cache)  # type: ignore[arg-type]
    agent = LearningAgent(storage, settings=settings, llm=llm)
    doc = load_reference()
    report = asyncio.run(
        agent.learn_document(
            doc, run_id="ref-auto-limited", mode="auto", dry_run=True, limit_sections=3
        )
    )
    assert report.status == "dry_run"
    assert report.counts["tables_classified"] == 232  # 233 raw; normalized drops the p11 table
    assert all(size <= 10 for size in batch_sizes)
    assert len(batch_sizes) == 24
    assert report.counts["sections_enriched"] == 3
    assert report.counts["memory_notes"] == 3
    assert report.llm_calls == len(batch_sizes) + 3
    assert report.rejected == []
    assert storage.registry.count() == 0
    assert storage.fts.count() == 0
    assert storage.graph.stats() == {"nodes": 0, "edges": 0}
    storage.close()


def _load_gov_doc(bundle_dir: Path, bundle: Path) -> SourceDocument:
    return SourceBundleLoader().load_file(
        bundle, metadata=load_metadata_json(bundle_dir / "metadata.json")
    )


@pytest.mark.skipif(not GOV_ACT_BUNDLE.is_file(), reason="gov bare act bundle not present")
def test_gov_act_segmentation_and_deterministic_learn(tmp_path: Path) -> None:
    doc = _load_gov_doc(GOV_ACT_DIR, GOV_ACT_BUNDLE)
    assert doc.metadata.statute_code == "ITA_2025"
    assert doc.metadata.doc_type == "act_document"
    assert doc.page_count == 686

    storage = create_local_storage(
        tmp_path / "kb_act",
        chroma_client=chromadb.EphemeralClient(),
        collection_name="gov_act_learn",
    )
    agent = LearningAgent(storage, settings=Settings(_env_file=None))
    report = asyncio.run(
        agent.learn_document(doc, run_id="gov-act-learn", mode="off", dry_run=True)
    )
    assert report.status == "dry_run"
    assert report.rejected == []
    assert report.counts["sections"] == 536
    assert report.counts["rules"] == 0
    assert report.counts["forms"] == 0
    assert report.counts["mappings"] == 0
    assert report.counts["degraded_tables"] == 0
    assert report.counts["chapters"] == 22
    assert report.counts["schedules"] == 16
    # Section 536 ends at the schedule boundary, so schedules are separate
    # chunks rather than extra sub-units/descendants absorbed into section 536.
    assert report.counts["sub_units"] >= 6500
    assert report.counts["chunks"] >= 7000
    assert report.counts["nodes"] >= 7100
    assert report.counts["edges"] >= 9400
    assert not any("not detected" in warning for warning in report.warnings)
    storage.close()


@pytest.mark.skipif(not GOV_RULES_BUNDLE.is_file(), reason="gov rules bundle not present")
def test_gov_rules_segmentation_and_deterministic_learn(tmp_path: Path) -> None:
    doc = _load_gov_doc(GOV_RULES_DIR, GOV_RULES_BUNDLE)
    assert doc.metadata.statute_code == "ITR_2026"
    assert doc.metadata.doc_type == "rules"
    assert doc.page_count == 976

    storage = create_local_storage(
        tmp_path / "kb_rules",
        chroma_client=chromadb.EphemeralClient(),
        collection_name="gov_rules_learn",
    )
    agent = LearningAgent(storage, settings=Settings(_env_file=None))
    report = asyncio.run(
        agent.learn_document(doc, run_id="gov-rules-learn", mode="off", dry_run=True)
    )
    assert report.status == "dry_run"
    assert report.rejected == []
    assert report.counts["sections"] == 0
    assert report.counts["rules"] == 333
    assert report.counts["forms"] == 138
    assert report.counts["mappings"] == 0
    assert report.counts["chapters"] == 0
    assert report.counts["sub_units"] >= 3600
    assert report.counts["chunks"] >= 4100
    assert report.counts["nodes"] >= 4400
    assert report.counts["edges"] >= 5200
    assert not any("not detected" in warning for warning in report.warnings)
    storage.close()
