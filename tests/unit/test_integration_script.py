"""Offline tests for scripts/integration_check.py using MockTransport clients."""

from __future__ import annotations

import importlib.util
import json
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest

from tests.unit.serving.helpers import make_lexical_embeddings, make_settings
from virtual_ca.clients.llm import LLMClient
from virtual_ca.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "integration_check.py"
FIXTURE = REPO_ROOT / "tests" / "fixtures" / "docling_hierarchy.json"


class _MockSSEStream(httpx.AsyncByteStream):
    """Minimal async byte stream for mocked ``text/event-stream`` responses."""

    def __init__(self, frames: list[bytes]) -> None:
        self._frames = frames

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for frame in self._frames:
            yield frame


def _frame(payload: dict[str, Any] | str) -> bytes:
    data = payload if isinstance(payload, str) else json.dumps(payload)
    return f"data: {data}\n\n".encode()


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("integration_check_script", SCRIPT_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["integration_check_script"] = module
    spec.loader.exec_module(module)
    return module


SCRIPT = _load_script()


def _fake_llm(settings: Settings) -> LLMClient:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        messages = payload["messages"]
        system = str(messages[0]["content"])
        tools = payload.get("tools") or []
        tool_names = [
            entry.get("function", {}).get("name") for entry in tools if isinstance(entry, dict)
        ]
        if "Reply with JSON" in system:
            message: dict[str, Any] = {
                "role": "assistant",
                "content": '{"ok": true, "text": "short answer"}',
                "reasoning_content": "internal reasoning",
            }
            finish = "stop"
        elif "echo_value" in tool_names:
            message = {
                "role": "assistant",
                "content": None,
                "reasoning_content": "internal reasoning",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "echo_value",
                            "arguments": json.dumps({"value": "ok"}),
                        },
                    }
                ],
            }
            finish = "tool_calls"
        elif "enrich one Indian income-tax statutory unit" in system:
            data = json.loads(messages[1]["content"])
            text = str(data["section_text"])
            content = json.dumps(
                {
                    "context_header": f"Context header for section {data['section_number']}.",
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
                    "summary": f"Summary of section {data['section_number']}.",
                    "mapping_explanation": None,
                    "evidence_quotes": [text[:80].strip()],
                    "confidence": 0.9,
                }
            )
            message = {
                "role": "assistant",
                "content": content,
                "reasoning_content": "internal reasoning",
            }
            finish = "stop"
        elif "update the session memory" in system:
            message = {
                "role": "assistant",
                "content": json.dumps({}),
                "reasoning_content": "internal reasoning",
            }
            finish = "stop"
        elif "repair a draft legal answer" in system:
            message = {
                "role": "assistant",
                "content": json.dumps(
                    {
                        "answer": "Section 15 allows a deduction under the new regime [ITA_2025:SEC:15]."
                    }
                ),
                "reasoning_content": "internal reasoning",
            }
            finish = "stop"
        elif "Serving Agent" in system:
            message = {
                "role": "assistant",
                "content": "Section 15 allows a deduction under the new regime [ITA_2025:SEC:15].",
                "reasoning_content": "internal reasoning",
            }
            finish = "stop"
        elif "Answer in one short sentence." in system:
            message = {
                "role": "assistant",
                "content": "Section 15 allows a deduction under the new regime.",
                "reasoning_content": "internal reasoning",
            }
            finish = "stop"
        else:
            raise AssertionError(f"unexpected prompt: {system[:120]}")
        usage = {
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "prompt_tokens_details": {"cached_tokens": 0},
        }
        if payload.get("stream"):
            content = str(message.get("content") or "")
            reasoning = str(message.get("reasoning_content") or "")
            frames: list[bytes] = []
            for chunk in (reasoning[:10], reasoning[10:]):
                if chunk:
                    frames.append(
                        _frame(
                            {
                                "choices": [
                                    {
                                        "index": 0,
                                        "delta": {"reasoning_content": chunk},
                                        "finish_reason": None,
                                    }
                                ]
                            }
                        )
                    )
            split_at = max(1, len(content) // 2)
            for chunk in (content[:split_at], content[split_at:]):
                if chunk:
                    frames.append(
                        _frame(
                            {
                                "choices": [
                                    {
                                        "index": 0,
                                        "delta": {"content": chunk},
                                        "finish_reason": None,
                                    }
                                ]
                            }
                        )
                    )
            frames.append(
                _frame(
                    {
                        "model": payload["model"],
                        "choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
                        "usage": usage,
                    }
                )
            )
            frames.append(_frame("[DONE]"))
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=_MockSSEStream(frames),
            )
        return httpx.Response(
            200,
            json={
                "model": payload["model"],
                "choices": [{"message": message, "finish_reason": finish}],
                "usage": usage,
            },
        )

    return LLMClient(
        settings,
        cache=None,
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        backoff_base=0.0,
    )


def _fake_models_http(settings: Settings) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/models"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": settings.llm_model},
                        {"id": settings.embedding_model},
                    ]
                },
            )
        return httpx.Response(404, json={"error": "not found"})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_integration_check_passes_with_mocked_gateway(tmp_path: Path) -> None:
    settings = make_settings(embedding_dim=8, embedding_api_key="super-secret-key")
    llm = _fake_llm(settings)
    embeddings = make_lexical_embeddings(settings)
    http = _fake_models_http(settings)
    try:
        report = await SCRIPT.run_integration_check(
            settings,
            llm=llm,
            embeddings=embeddings,
            http_client=http,
            fixture=FIXTURE,
            work_dir=tmp_path,
        )
    finally:
        await llm.close()
        await embeddings.close()
        await http.aclose()
    assert report.passed is True
    by_name = {step.name: step for step in report.steps}
    assert by_name["models_endpoint"].status == "passed"
    assert by_name["llm_smoke"].status == "passed"
    assert by_name["llm_smoke"].metrics["json_mode_ok"] is True
    assert "echo_value" in by_name["llm_smoke"].metrics["tool_calls"]
    assert by_name["llm_stream"].status == "passed"
    assert by_name["llm_stream"].metrics["streaming_used"] is True
    assert by_name["llm_stream"].metrics["content_delta_count"] >= 1
    assert by_name["embeddings_dim"].status == "passed"
    assert by_name["embeddings_dim"].metrics["dim"] == 8
    mini = by_name["mini_learn_ask"]
    assert mini.status == "passed"
    assert mini.metrics["answer_verification_passed"] is True
    assert mini.metrics["citations"] == ["ITA_2025:SEC:15"]
    assert mini.metrics["unresolved_citations"] == []
    assert mini.metrics["stream_terminal_events"] == 1
    assert mini.metrics["stream_answer_deltas"] >= 1
    assert "done" in mini.metrics["stream_event_types"]
    assert "answer_delta" in mini.metrics["stream_event_types"]
    assert mini.metrics["stats"]["documents"] >= 1
    assert mini.metrics["stats"]["chunks"] >= 1
    assert mini.metrics["session_turns"] >= 2
    mcp_step = by_name["mcp_smoke"]
    assert mcp_step.status == "passed", mcp_step.detail
    assert len(mcp_step.metrics["tools"]) == 10
    assert mcp_step.metrics["query_block_count"] >= 1
    assert mcp_step.metrics["answer_verification_passed"] is True
    assert mcp_step.metrics["citations"] == ["ITA_2025:SEC:15"]
    assert mcp_step.metrics["session_turns"] >= 2
    assert mcp_step.metrics["session_deleted"] is True
    assert mcp_step.metrics["resource_tools"] == 10
    assert by_name["real_bundle"].status == "skipped"

    text = SCRIPT.format_report(report)
    assert "integration: PASS" in text
    assert "super-secret-key" not in text
    encoded = json.dumps(report.to_dict())
    assert "super-secret-key" not in encoded


async def test_integration_check_optional_real_bundle_path(tmp_path: Path) -> None:
    settings = make_settings(embedding_dim=8)
    llm = _fake_llm(settings)
    embeddings = make_lexical_embeddings(settings)
    http = _fake_models_http(settings)
    try:
        report = await SCRIPT.run_integration_check(
            settings,
            llm=llm,
            embeddings=embeddings,
            http_client=http,
            fixture=FIXTURE,
            real_bundle=FIXTURE,
            real_bundle_mode="off",
            mini_learn_mode="off",
            work_dir=tmp_path / "real",
        )
    finally:
        await llm.close()
        await embeddings.close()
        await http.aclose()
    assert report.passed is True
    real = next(step for step in report.steps if step.name == "real_bundle")
    assert real.status == "passed"
    assert real.metrics["stats"]["documents"] >= 1
    assert real.metrics["reports"][0]["status"] == "completed"


async def test_integration_redaction_and_models_failure() -> None:
    settings = Settings(
        _env_file=None,
        embedding_dim=8,
        embedding_api_key="super-secret-gateway-key",
        llm_api_key="override-secret",
    )
    redacted = SCRIPT._redact("failed with super-secret-gateway-key and override-secret", settings)
    assert "super-secret-gateway-key" not in redacted
    assert "override-secret" not in redacted
    assert redacted.count("[REDACTED]") == 2

    def fail_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="unauthorized")

    http = httpx.AsyncClient(transport=httpx.MockTransport(fail_handler))
    try:
        step = await SCRIPT.check_models_endpoint(settings, http)
    finally:
        await http.aclose()
    assert step.status == "failed"
    assert "HTTP 401" in step.detail
    assert "super-secret-gateway-key" not in step.detail


async def test_integration_check_skip_mcp_flag_and_missing_extra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = make_settings(embedding_dim=8)
    llm = _fake_llm(settings)
    embeddings = make_lexical_embeddings(settings)
    http = _fake_models_http(settings)
    try:
        report = await SCRIPT.run_integration_check(
            settings,
            llm=llm,
            embeddings=embeddings,
            http_client=http,
            fixture=FIXTURE,
            mini_learn_mode="off",
            skip_mcp=True,
            work_dir=tmp_path / "skip",
        )
        assert report.passed is True
        mcp_step = next(step for step in report.steps if step.name == "mcp_smoke")
        assert mcp_step.status == "skipped"
        assert "--skip-mcp" in mcp_step.detail

        monkeypatch.setattr(SCRIPT, "_mcp_available", lambda: False)
        missing = await SCRIPT.check_mcp_smoke(
            settings,
            llm,
            embeddings,
            fixture=FIXTURE,
            work_dir=tmp_path / "missing-extra",
        )
        assert missing.status == "skipped"
        assert "MCP dependencies are not installed" in missing.detail
    finally:
        await llm.close()
        await embeddings.close()
        await http.aclose()


async def test_integration_mini_pipeline_fails_when_fixture_missing(tmp_path: Path) -> None:
    settings = make_settings(embedding_dim=8)
    llm = _fake_llm(settings)
    embeddings = make_lexical_embeddings(settings)
    try:
        step = await SCRIPT.check_mini_pipeline(
            settings,
            llm,
            embeddings,
            fixture=tmp_path / "missing.json",
            work_dir=tmp_path,
        )
    finally:
        await llm.close()
        await embeddings.close()
    assert step.status == "failed"
    assert "fixture not found" in step.detail
