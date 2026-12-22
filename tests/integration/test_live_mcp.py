"""Live MCP Streamable HTTP smoke test against the configured gateway.

Requires ``VIRTUAL_CA_LIVE=1`` and the repository ``.env`` (or equivalent env
vars). Never run in CI by default; callers are responsible for gateway usage.
The synthetic serving KB is built offline with lexical embeddings, so only the
``ask`` call reaches the live LLM gateway.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from contextlib import suppress
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.live,
]

_requires_live = pytest.mark.skipif(
    os.environ.get("VIRTUAL_CA_LIVE") != "1",
    reason="live gateway smoke tests require VIRTUAL_CA_LIVE=1",
)

try:
    import httpx2
    import uvicorn
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client
except ImportError:  # pragma: no cover - optional extra
    pytest.skip("MCP dependencies are not installed (install .[mcp])", allow_module_level=True)

from tests.unit.serving.helpers import build_serving_kb, make_lexical_embeddings  # noqa: E402
from virtual_ca.app import VirtualCA  # noqa: E402
from virtual_ca.clients.llm import LLMClient  # noqa: E402
from virtual_ca.config import Settings  # noqa: E402
from virtual_ca.mcp.server import create_mcp_app  # noqa: E402
from virtual_ca.mcp.tools import TOOL_NAMES  # noqa: E402


@_requires_live
async def test_live_mcp_streamable_http_smoke(tmp_path: Path) -> None:
    settings = Settings(embedding_dim=8)
    if not settings.llm_enabled:
        pytest.skip("LLM_ENABLED=false in the live environment")
    storage, effective_settings, _doc = await build_serving_kb(
        tmp_path, settings=settings, name="live_mcp"
    )
    llm = LLMClient(effective_settings, cache=storage.llm_cache)
    virtual_ca = VirtualCA(
        effective_settings,
        storage=storage,
        llm=llm,
        embeddings=make_lexical_embeddings(effective_settings),
    )
    app = create_mcp_app(virtual_ca, settings=effective_settings, host="127.0.0.1")
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=0,
        log_level="warning",
        access_log=False,
        timeout_graceful_shutdown=1,
    )
    server = uvicorn.Server(config)
    server_task = asyncio.create_task(server.serve())
    try:
        deadline = time.monotonic() + 10.0
        while not server.started:
            if server_task.done():
                server_task.result()
                raise RuntimeError("MCP server exited before startup")
            if time.monotonic() > deadline:
                raise TimeoutError("MCP server did not start within 10 seconds")
            await asyncio.sleep(0.05)
        port = int(server.servers[0].sockets[0].getsockname()[1])
        base_url = f"http://127.0.0.1:{port}"

        async with (
            httpx2.AsyncClient(base_url=base_url, timeout=180.0) as http_client,
            streamable_http_client(f"{base_url}/mcp", http_client=http_client) as streams,
        ):
            assert len(streams) == 2
            async with ClientSession(streams[0], streams[1]) as session:
                init = await session.initialize()
                assert init.server_info.name == "virtual-ca"

                tools = await session.list_tools()
                assert [tool.name for tool in tools.tools] == list(TOOL_NAMES)

                created = await session.call_tool("create_session", {})
                assert created.is_error is False
                session_id = str(created.structured_content["session_id"])

                query_result = await session.call_tool(
                    "query_context",
                    {"question": "What does section 15 say about salaries?", "top_k": 8},
                )
                assert query_result.is_error is False
                query_payload = query_result.structured_content
                assert isinstance(query_payload, dict)
                query_uids = [block["uid"] for block in query_payload["blocks"]]
                assert "ITA_2025:SEC:15" in query_uids

                ask_result = await session.call_tool(
                    "ask",
                    {
                        "question": (
                            "I am an individual under the new regime for AY 2026-27. "
                            "What does section 15 say about deductions? Cite the UID."
                        ),
                        "session_id": session_id,
                    },
                )
                assert ask_result.is_error is False, ask_result.content
                answer_payload = ask_result.structured_content
                assert isinstance(answer_payload, dict)
                assert answer_payload["verification"]["passed"] is True
                assert answer_payload["citations"]
                assert str(answer_payload["answer"]).strip()
                assert answer_payload["session_updated"] is True
                encoded = json.dumps(answer_payload).lower()
                assert "reasoning_content" not in encoded
                assert "internal reasoning" not in encoded

                fetched = await session.call_tool("get_session", {"session_id": session_id})
                assert fetched.is_error is False
                fetched_payload = fetched.structured_content
                assert isinstance(fetched_payload, dict)
                assert fetched_payload["found"] is True
                turns = fetched_payload["session"]["turns"]
                assert len(turns) >= 2

                reset = await session.call_tool("reset_session", {"session_id": session_id})
                assert reset.is_error is False
                assert reset.structured_content["deleted"] is True

                stats = await session.call_tool("get_stats", {})
                assert stats.is_error is False
                assert stats.structured_content["llm_enabled"] is True
    finally:
        server.should_exit = True
        try:
            await asyncio.wait_for(server_task, timeout=5.0)
        except (Exception, asyncio.CancelledError):
            server_task.cancel()
            with suppress(Exception, asyncio.CancelledError):
                await server_task
        await virtual_ca.close()
        await llm.close()
        storage.close()
