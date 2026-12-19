"""Learning probe over the reference bundle (local regression script).

Loads the git-ignored reference bundle and runs the deterministic pipeline
(``--llm off``) in a throwaway knowledge base with an offline synthetic
embedder, printing the report plus idempotency checks (unchanged skip,
force = zero net change). Real CLI runs use the gateway embedding client.
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import shutil
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from virtual_ca.config import Settings
from virtual_ca.documents.formats import load_metadata_json
from virtual_ca.documents.loader import SourceBundleLoader
from virtual_ca.learning.agent import LearningAgent
from virtual_ca.storage.factory import create_storage

BUNDLE = Path("data/examples/income-tax-bare-2025-india/proprietary/Income-Tax-Act-2025.json")
_bundle_dir = BUNDLE.parent
BUNDLE = next(
    (candidate for candidate in (_bundle_dir / "bundle.json", BUNDLE) if candidate.is_file()),
    _bundle_dir / "bundle.json",
)
KB = Path(".local_kb_learn_probe")


class OfflineDeterministicEmbeddings:
    """Synthetic deterministic embedder (no network) for offline probe runs."""

    def __init__(self, dim: int) -> None:
        self._dim = dim

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            digest = hashlib.sha256(text.encode("utf-8")).digest()
            raw = [((digest[i % len(digest)] + i * 7) % 251 + 1) / 251.0 for i in range(self._dim)]
            norm = math.sqrt(sum(value * value for value in raw))
            vectors.append([value / norm for value in raw])
        return vectors


async def run() -> None:
    settings = Settings(_env_file=None, local_kb_dir=KB)
    storage = create_storage(settings)
    loader = SourceBundleLoader()

    start = time.time()
    metadata = load_metadata_json(BUNDLE.parent / "metadata.json")
    doc = loader.load_file(BUNDLE, metadata=metadata)
    print(f"load: {time.time() - start:.1f}s")

    agent = LearningAgent(
        storage,
        settings=settings,
        embeddings=OfflineDeterministicEmbeddings(settings.embedding_dim),  # type: ignore[arg-type]
    )
    start = time.time()
    report = await agent.learn_document(doc, run_id="probe-run-1", mode="off")
    print(f"learn: {time.time() - start:.1f}s  status={report.status}")
    for key, value in sorted(report.counts.items()):
        print(f"  {key}: {value}")
    print("warnings:", len(report.warnings), "| rejected:", len(report.rejected))
    print("vector store chunks:", storage.vector.count())

    again = await agent.learn_document(doc, run_id="probe-run-2", mode="off")
    print("second learn (unchanged?):", again.status)
    forced = await agent.learn_document(doc, run_id="probe-run-3", mode="off", force=True)
    print(
        "forced learn:",
        forced.status,
        "| graph:",
        storage.graph.stats(),
        "| vectors:",
        storage.vector.count(),
    )
    storage.close()


if __name__ == "__main__":
    if not BUNDLE.is_file():
        print(f"reference bundle not present: {BUNDLE}")
        sys.exit(1)
    if KB.exists():
        shutil.rmtree(KB)
    asyncio.run(run())
