"""Shared helpers for KB export/import unit tests."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from tests.unit.learning.helpers import make_embeddings, make_llm
from tests.unit.learning.test_enrichment import build_enrichment_doc, default_handler
from virtual_ca.config import Settings
from virtual_ca.learning.agent import LearningAgent, LearningReport
from virtual_ca.models import SessionState
from virtual_ca.serving.agent import ServingAgent
from virtual_ca.storage.factory import create_storage

DIM = 8
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def make_kb_settings(
    kb_dir: Path,
    *,
    sessions_path: Path | None = None,
    **overrides: object,
) -> Settings:
    values: dict[str, object] = {
        "_env_file": None,
        "local_kb_dir": kb_dir,
        "stm_db_path": sessions_path if sessions_path is not None else kb_dir / "sessions.db",
        "embedding_dim": DIM,
        "vector_collection_name": "stat_chunks",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


async def learn_enrichment_kb(
    kb_dir: Path,
    *,
    session_ids: Sequence[str] = (),
    sessions_path: Path | None = None,
    run_id: str = "run-transfer",
    extra_overrides: dict[str, object] | None = None,
) -> tuple[Settings, LearningReport]:
    """Build a self-contained enriched KB with vectors and LLM cache entries."""
    overrides = dict(extra_overrides or {})
    settings = make_kb_settings(kb_dir, sessions_path=sessions_path, **overrides)
    storage = create_storage(settings)
    try:
        llm = make_llm(settings, default_handler, cache=storage.llm_cache)
        agent = LearningAgent(
            storage,
            settings=settings,
            llm=llm,
            embeddings=make_embeddings(settings),
        )
        report = await agent.learn_document(build_enrichment_doc(), run_id=run_id, mode="auto")
        assert report.status == "completed", report
        assert report.counts["embeddings"] == report.counts["chunks"]
        for session_id in session_ids:
            storage.sessions.save(
                SessionState(
                    session_id=session_id,
                    rolling_summary=f"summary-{session_id}",
                    metadata={"source": "transfer-test"},
                )
            )
    finally:
        storage.close()
    return settings, report


def update_meta(package_dir: Path, **changes: object) -> dict[str, Any]:
    meta_path = package_dir / "kb_meta.json"
    data: dict[str, Any] = json.loads(meta_path.read_text(encoding="utf-8"))
    data.update(changes)
    meta_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


async def query_snapshot(settings: Settings) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Open *settings*, return query blocks + stats, then close."""
    from virtual_ca.app import collect_stats

    storage = create_storage(settings)
    embeddings = make_embeddings(settings)
    try:
        agent = ServingAgent(storage, settings=settings, embeddings=embeddings)
        try:
            result = await agent.query(
                "What deductions are allowed for section 15 and its prescribed form?",
                top_k=6,
            )
        finally:
            await agent.close()
        blocks = [block.model_dump(mode="json") for block in result.blocks]
        return blocks, collect_stats(storage)
    finally:
        await embeddings.close()
        storage.close()
