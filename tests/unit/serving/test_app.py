"""Tests for the VirtualCA library facade."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.unit.serving.helpers import (
    DIM,
    make_lexical_embeddings,
    make_serving_llm,
    make_settings,
    make_storage,
)
from tests.unit.transfer_helpers import learn_enrichment_kb, make_kb_settings
from virtual_ca.app import VirtualCA
from virtual_ca.storage.local.transfer import KBTransferError

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def _handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
    if prompt == "serving_agent_system_v1":
        return "Section 15 allows a deduction [ITA_2025:SEC:15]."
    if prompt == "session_updater_v1":
        return {}
    raise AssertionError(prompt)


async def test_virtual_ca_facade_learn_query_ask_session_stats(tmp_path: Path) -> None:
    settings = make_settings()
    storage = make_storage(tmp_path, "facade")
    embeddings = make_lexical_embeddings(settings)
    llm = make_serving_llm(settings, _handler)
    app = VirtualCA(settings, storage=storage, llm=llm, embeddings=embeddings)
    assert app.settings.embedding_dim == DIM

    # learn: dry-run against the hierarchy fixture.
    reports = await app.learn(FIXTURES / "docling_hierarchy.json", mode="off", dry_run=True)
    assert len(reports) == 1
    assert reports[0].status == "dry_run"
    assert storage.registry.count() == 0

    # Real learn (mode off) then query/ask/statistics.
    reports = await app.learn(FIXTURES / "docling_hierarchy.json", mode="off")
    assert reports[0].status == "completed"
    assert storage.registry.count() == 1

    query_result = await app.query("What does section 15 say?")
    assert "ITA_2025:SEC:15" in {block.uid for block in query_result.blocks}

    answer = await app.ask("What does section 15 allow?", session_id="facade-session")
    assert answer.verification.passed is True
    assert [citation.uid for citation in answer.citations] == ["ITA_2025:SEC:15"]

    session = app.session("facade-session")
    assert session.profile is not None
    assert app.session("fresh-session").session_id == "fresh-session"
    assert app.reset_session("fresh-session") is True
    assert app.reset_session("fresh-session") is False

    stats = app.stats()
    assert stats["documents"] == 1
    assert stats["sections"] >= 2
    assert stats["chunks"] >= 7
    await app.close()
    # Injected storage is not closed by the facade; close it explicitly.
    storage.close()


async def test_virtual_ca_facade_export_import_roundtrip(tmp_path: Path) -> None:
    src_settings, _ = await learn_enrichment_kb(tmp_path / "src_kb", session_ids=("facade-sess",))
    src = VirtualCA(src_settings)
    try:
        before = src.stats()
        package = tmp_path / "facade-export.zip"
        exported = await src.export_kb(package)
        assert exported.format == "zip"
        assert exported.includes_sessions is False
        assert exported.meta.counts["chunks"] == before["chunks"]
        assert exported.meta.counts["vectors"] == before["vectors"]
        assert src.stats() == before  # storage reopened after export

        occupied = tmp_path / "occupied"
        occupied.mkdir()
        (occupied / "keep.txt").write_text("x", encoding="utf-8")
        with pytest.raises(KBTransferError, match="not empty"):
            await src.export_kb(occupied)
        assert src.stats() == before  # reopened even when export fails
    finally:
        await src.close()

    dst_settings = make_kb_settings(tmp_path / "dst_kb")
    dst = VirtualCA(dst_settings)
    try:
        imported = await dst.import_kb(package)
        assert imported.imported is True
        assert dst.stats() == before

        with pytest.raises(KBTransferError, match="force"):
            await dst.import_kb(package)
        assert dst.stats() == before  # reopened even when import fails

        preview = await dst.import_kb(package, dry_run=True)
        assert preview.dry_run is True
        assert preview.imported is False
        assert preview.requires_force is True
        assert dst.stats() == before

        replaced = await dst.import_kb(package, force=True)
        assert replaced.imported is True
        assert replaced.replaced_existing is True
        assert dst.stats() == before
    finally:
        await dst.close()


async def test_virtual_ca_transfer_requires_owned_storage(tmp_path: Path) -> None:
    settings = make_settings()
    storage = make_storage(tmp_path, "facade_injected_transfer")
    app = VirtualCA(settings, storage=storage)
    with pytest.raises(KBTransferError, match="requires VirtualCA to own its storage"):
        await app.export_kb(tmp_path / "out")
    with pytest.raises(KBTransferError, match="requires VirtualCA to own its storage"):
        await app.import_kb(tmp_path / "in")
    await app.close()
    assert storage.registry.count() == 0  # injected storage remains open
    storage.close()
