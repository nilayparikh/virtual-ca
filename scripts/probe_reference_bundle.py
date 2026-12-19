"""Local probe: load the reference bundle and check loader/segmentation output."""

from __future__ import annotations

import time
from pathlib import Path

from virtual_ca.documents.formats import load_metadata_json
from virtual_ca.documents.loader import SourceBundleLoader
from virtual_ca.documents.segmentation import segment_sections
from virtual_ca.documents.tables import build_manifests

BUNDLE = Path("data/examples/income-tax-bare-2025-india/proprietary/Income-Tax-Act-2025.json")
_bundle_dir = BUNDLE.parent
BUNDLE = next(
    (candidate for candidate in (_bundle_dir / "bundle.json", BUNDLE) if candidate.is_file()),
    _bundle_dir / "bundle.json",
)

start = time.time()
metadata = load_metadata_json(BUNDLE.parent / "metadata.json")
doc = SourceBundleLoader().load_file(BUNDLE, metadata=metadata)
print(f"load: {time.time() - start:.1f}s  blocks={len(doc.blocks)}")
print(f"tables={sum(1 for b in doc.blocks if b.kind == 'table')}  pages={doc.page_count}")
joined = "\n".join(b.text or "" for b in doc.blocks)
print(
    "furniture residual:",
    {
        "Direct Taxes Committee": joined.count("Direct Taxes Committee"),
        "[Sec": joined.count("[Sec"),
        "CH.": joined.count("CH."),
    },
)
print("warnings:", doc.warnings[:6])
manifests = build_manifests(doc)
print(
    f"manifests={len(manifests)}  mapping_guess="
    f"{sum(1 for m in manifests if m.classification == 'comparative_mapping_table')}"
)
start = time.time()
result = segment_sections(doc.blocks, expected=range(1, 537))
print(f"segment: {time.time() - start:.1f}s  sections={len(result.sections)}")
if result.sections:
    print(
        f"first=[{result.sections[0].section_id} {result.sections[0].title[:50]!r}] "
        f"last=[{result.sections[-1].section_id} {result.sections[-1].title[:50]!r}]"
    )
for warning in result.warnings:
    print("warning:", warning[:140])
