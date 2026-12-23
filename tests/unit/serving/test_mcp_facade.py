"""Tests for the read-only VirtualCA facade helpers added for the MCP server."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from tests.unit.mcp.helpers import build_mcp_kb, make_vca
from virtual_ca.models import HardFilters


async def _vca_with_kb() -> tuple[Any, Any]:
    tmp_path = Path(tempfile.mkdtemp())
    storage, settings = await build_mcp_kb(tmp_path, name="facade_helpers", with_pack=True)
    return make_vca(settings, storage), storage


async def test_list_documents_and_get_session_read_only() -> None:
    virtual_ca, storage = await _vca_with_kb()
    try:
        documents = virtual_ca.list_documents()
        assert len(documents) == 1
        assert documents[0].doc_id == "doc-serving"
        assert documents[0].statute_code == "ITA_2025"
        assert documents == list(storage.registry.list())

        assert virtual_ca.get_session("missing-session") is None
        assert virtual_ca.get_session("missing-session") is None

        created = virtual_ca.session("helper-session")
        assert created.session_id == "helper-session"
        stored = virtual_ca.get_session("helper-session")
        assert stored is not None
        assert stored.model_dump(mode="json") == created.model_dump(mode="json")
        assert virtual_ca.get_session("helper-session").turns == []  # type: ignore[union-attr]
        assert virtual_ca.reset_session("helper-session") is True
        assert virtual_ca.get_session("helper-session") is None
        assert virtual_ca.reset_session("helper-session") is False
    finally:
        await virtual_ca.close()


async def test_hybrid_search_and_get_chunk_helpers() -> None:
    virtual_ca, _storage = await _vca_with_kb()
    try:
        blocks, trace = await virtual_ca.hybrid_search("deduction", top_k=3)
        assert 0 < len(blocks) <= 3
        assert isinstance(trace, dict)
        assert trace.get("embedding_degraded") is False
        assert trace.get("returned") == len(blocks)
        assert isinstance(trace.get("scores"), dict)

        filtered_blocks, _trace = await virtual_ca.hybrid_search(
            "deduction",
            top_k=5,
            filters=HardFilters(entity_type="section", statute_code="ITA_2025"),
        )
        assert filtered_blocks
        assert all(
            block.entity_type == "section" and block.statute_code == "ITA_2025"
            for block in filtered_blocks
        )

        hydrated = virtual_ca.get_chunk("ITA_2025:PROV:15-1")
        uids = [block.uid for block in hydrated]
        assert "ITA_2025:PROV:15-1" in uids
        assert "ITA_2025:SEC:15" in uids
        assert "ITA_2025:PROV:15-2" in uids
        assert virtual_ca.get_chunk("NOPE") == []
    finally:
        await virtual_ca.close()


async def test_section_neighborhood_and_resolve_mapping_helpers() -> None:
    virtual_ca, _storage = await _vca_with_kb()
    try:
        blocks, relations = virtual_ca.section_neighborhood(
            "ITA_2025:SEC:10", hops=1, include=["provisos", "notes"]
        )
        uids = [block.uid for block in blocks]
        assert "ITA_2025:SEC:10" in uids
        assert any(uid.startswith("ITA_2025:PROV:10-") for uid in uids)
        assert "ITA_2025:MEM:SEC-10-summary" in uids
        assert set(relations) == set(uids) - {"ITA_2025:SEC:10"}
        note_relations = relations["ITA_2025:MEM:SEC-10-summary"]
        assert any(relation.get("relation") == "summarizes" for relation in note_relations)
        assert virtual_ca.section_neighborhood("NOPE") == ([], {})

        split = virtual_ca.resolve_mapping("20", "ITA_2025", "ITA_1961")
        assert split.payload["found"] is True
        assert split.payload["status"] == "split"
        assert split.payload["mapping_statuses"] == ["split"]
        assert [block.uid for block in split.blocks] == [
            "ITA_2025:SEC:20",
            "ITA_2025:SUB:20-1",
            "ITA_2025:SUB:20-2",
            "ITA_2025:SUB:20-3",
            "ITA_1961:SEC:20",
            "ITA_1961:SEC:21",
        ]

        merged = virtual_ca.resolve_mapping("44", "ITA_1961", "ITA_2025")
        assert merged.payload["found"] is True
        assert merged.payload["status"] == "merged"
        assert [block.uid for block in merged.blocks] == [
            "ITA_1961:SEC:44",
            "ITA_2025:SEC:25",
            "ITA_2025:SUB:25-1",
            "ITA_2025:SUB:25-2",
            "ITA_2025:SEC:26",
            "ITA_2025:SUB:26-1",
            "ITA_2025:SUB:26-2",
        ]

        new_mapping = virtual_ca.resolve_mapping("30", "ITA_2025", "ITA_1961")
        assert new_mapping.payload["status"] == "new"
        assert [block.uid for block in new_mapping.blocks] == [
            "ITA_2025:SEC:30",
            "ITA_2025:SUB:30-1",
            "ITA_2025:SUB:30-2",
        ]

        unsupported = virtual_ca.resolve_mapping("10", "ITA_2025", "ITA_2025")
        assert unsupported.payload["found"] is False
        assert "mapping direction" in str(unsupported.payload.get("error", ""))
    finally:
        await virtual_ca.close()
