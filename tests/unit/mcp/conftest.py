"""Fixtures shared by MCP unit tests."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from typing import Any

import pytest

from tests.unit.mcp.helpers import build_mcp_kb


@pytest.fixture(scope="module")
def serving_kb(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Any, Any]]:
    """Module-scoped synthetic KB with the HRA mandatory information pack learned."""
    tmp_path = tmp_path_factory.mktemp("mcp_kb")
    storage, settings = asyncio.run(build_mcp_kb(tmp_path, name="mcpkb"))
    yield storage, settings
    storage.close()
