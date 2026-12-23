"""FastAPI app tests: static assets, guards, sessions, and SSE chat/query streams."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from tests.unit.serving.helpers import (
    build_serving_kb,
    identify_serving_prompt,
    make_lexical_embeddings,
    make_settings,
    make_streaming_serving_llm,
)
from virtual_ca import __version__
from virtual_ca.app import VirtualCA
from virtual_ca.web import server as server_module
from virtual_ca.web.schemas import MAX_MESSAGE_CHARS, ChatRequest, validate_session_id
from virtual_ca.web.server import _origin_matches_host, create_app

GOOD_ANSWER = "Section 15 allows a deduction under the new regime [ITA_2025:SEC:15]."
REASONING = "internal reasoning that must not leak"


def _handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
    if prompt == "serving_agent_system_v1":
        return GOOD_ANSWER
    if prompt == "session_updater_v1":
        return {}
    raise AssertionError(prompt)


@pytest.fixture(scope="module")
def serving_kb(tmp_path_factory: pytest.TempPathFactory) -> Any:
    tmp_path = tmp_path_factory.mktemp("web_kb")
    storage, settings, _doc = asyncio.run(build_serving_kb(tmp_path, name="webkb"))
    yield storage, settings
    storage.close()


def _make_app(
    serving_kb: Any,
    *,
    handler: Any = _handler,
    allow_thinking: bool | None = None,
    heartbeat_seconds: float = 0.0,
    max_body_bytes: int = 64 * 1024,
    settings: Any = None,
) -> tuple[FastAPI, VirtualCA]:
    storage, base_settings = serving_kb
    effective = settings if settings is not None else base_settings
    llm = make_streaming_serving_llm(effective, handler, reasoning=REASONING, chunk_size=10)
    embeddings = make_lexical_embeddings(effective)
    virtual_ca = VirtualCA(effective, storage=storage, llm=llm, embeddings=embeddings)
    app = create_app(
        virtual_ca,
        allow_thinking=allow_thinking,
        heartbeat_seconds=heartbeat_seconds,
        max_body_bytes=max_body_bytes,
    )
    return app, virtual_ca


def _sse_events(text: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for raw_frame in text.split("\n\n"):
        frame = raw_frame.strip("\n")
        if not frame or frame.startswith(":"):
            continue
        lines = frame.split("\n")
        ids = [line[len("id: ") :] for line in lines if line.startswith("id: ")]
        names = [line[len("event: ") :] for line in lines if line.startswith("event: ")]
        datas = [line[len("data: ") :] for line in lines if line.startswith("data: ")]
        assert len(ids) == 1, frame
        assert len(names) == 1, frame
        assert len(datas) == 1, frame
        payload = json.loads(datas[0])
        assert ids == [str(payload["seq"])]
        assert names == [payload["type"]]
        assert set(payload) == {"seq", "type", "ts", "turn_id", "data"}
        events.append(payload)
    return events


def _types(events: list[dict[str, Any]]) -> list[str]:
    return [str(event["type"]) for event in events]


def _draft(events: list[dict[str, Any]]) -> str:
    text = ""
    for event in events:
        if event["type"] == "answer_reset":
            text = ""
        elif event["type"] == "answer_delta":
            text += str(event["data"].get("text", ""))
    return text


def _assert_security_headers(response: Any) -> None:
    csp = response.headers["content-security-policy"]
    assert "default-src 'self'" in csp
    assert "script-src 'self'" in csp
    assert "style-src 'self'" in csp
    assert "unsafe-inline" not in csp
    assert "unsafe-eval" not in csp
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "camera=()" in response.headers["permissions-policy"]


# ------------------------------------------------------------------- schemas


def test_chat_request_defaults_and_normalization() -> None:
    request = ChatRequest(message="hello")
    assert request.mode == "ask"
    assert request.stream is True
    assert request.thinking is False
    assert request.session_id is None
    assert request.top_k is None
    assert request.max_tool_calls is None
    assert request.statute_code is None
    assert request.thinking_level is None

    normalized = ChatRequest(
        message="hi",
        session_id="  sess_1  ",
        statute_code=" ita_2025 ",
        top_k=50,
        max_tool_calls=0,
        mode="query",
        stream=False,
        thinking=True,
        thinking_level=" HIGH ",
    )
    assert normalized.session_id == "sess_1"
    assert normalized.statute_code == "ITA_2025"
    assert normalized.thinking_level == "high"
    assert normalized.max_tool_calls == 0
    assert ChatRequest(message="hi", max_tool_calls=7).max_tool_calls == 7

    assert ChatRequest(message="hi", statute_code="   ").statute_code is None
    assert validate_session_id("abc-123_XYZ") == "abc-123_XYZ"


def test_chat_request_validation_errors() -> None:
    with pytest.raises(ValidationError):
        ChatRequest(message="")
    with pytest.raises(ValidationError):
        ChatRequest(message="   \n\t ")
    with pytest.raises(ValidationError):
        ChatRequest(message="x" * (MAX_MESSAGE_CHARS + 1))
    assert ChatRequest(message="x" * MAX_MESSAGE_CHARS).message

    with pytest.raises(ValidationError):
        ChatRequest(message="hi", mode="chat")
    with pytest.raises(ValidationError):
        ChatRequest(message="hi", top_k=0)
    with pytest.raises(ValidationError):
        ChatRequest(message="hi", top_k=51)
    with pytest.raises(ValidationError):
        ChatRequest(message="hi", unknown="field")  # type: ignore[call-arg]
    for bad_session in ("-bad", "bad id", "a/b", "x" * 65):
        with pytest.raises(ValidationError):
            ChatRequest(message="hi", session_id=bad_session)
    for bad_statute in ("bad code", "a/b", "S" * 33, "ita 2025"):
        with pytest.raises(ValidationError):
            ChatRequest(message="hi", statute_code=bad_statute)
    for bad_level in ("extreme", "max", 3):
        with pytest.raises(ValidationError):
            ChatRequest(message="hi", thinking_level=bad_level)  # type: ignore[arg-type]
    for bad_max_calls in (-1, "five", 1.5, True):
        with pytest.raises(ValidationError):
            ChatRequest(message="hi", max_tool_calls=bad_max_calls)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        ChatRequest(message="hi", thinking_level="high", thinking_budget_tokens=8192)  # type: ignore[call-arg]
    for level in ("low", "mid", "high"):
        assert ChatRequest(message="hi", thinking_level=level).thinking_level == level


# -------------------------------------------------------------------- static


def test_static_index_assets_and_headers(serving_kb: Any) -> None:
    app, _virtual_ca = _make_app(serving_kb)
    with TestClient(app) as client:
        index = client.get("/")
        assert index.status_code == 200
        assert index.headers["content-type"].startswith("text/html")
        assert index.headers["cache-control"] == "no-cache"
        _assert_security_headers(index)
        assert "/static/app.js" in index.text
        assert "/static/styles.css" in index.text
        assert not re.search(r"<script(?![^>]*\bsrc=)", index.text)
        assert not re.search(r"\son[a-z]+\s*=", index.text)
        assert not re.search(r"\sstyle\s*=", index.text)
        # Versioned asset URLs force a fresh fetch even if an older pre-no-cache
        # app.js/styles.css response is still cached by a browser.
        assert re.search(r'<script[^>]*\bsrc="/static/app\.js\?v=[^"]+"', index.text)
        assert re.search(r'<link[^>]*\bhref="/static/styles\.css\?v=[^"]+"', index.text)
        # Bundled local math renderer (KaTeX) — no CDN or external script.
        assert re.search(r'<script[^>]*\bsrc="/static/vendor/katex\.min\.js\?v=[^"]+"', index.text)
        assert "cdn" not in index.text.lower()
        # Text-size selector (5 levels, M default) and thinking-level selector.
        assert index.text.count('class="text-size-btn"') == 5
        assert 'data-text-size="md"' in index.text
        for size in ("xs", "sm", "md", "lg", "xl"):
            assert f'data-text-size="{size}"' in index.text
        assert 'id="budget-select"' in index.text
        assert 'id="max-tool-calls-input"' in index.text
        assert "Max tool calls" in index.text
        for level in ("low", "mid", "high"):
            assert f'value="{level}"' in index.text
        assert "Thinking" in index.text
        # Browser-saved sessions toolbar controls (client-side only).
        assert 'id="save-session"' in index.text
        assert 'id="saved-sessions-select"' in index.text
        assert 'id="delete-saved-session"' in index.text
        assert 'for="saved-sessions-select"' in index.text
        assert "Saved sessions" in index.text
        assert "Save session" in index.text

        script = client.get("/static/app.js")
        assert script.status_code == 200
        assert "javascript" in script.headers["content-type"]
        assert script.headers["cache-control"] == "no-cache"
        _assert_security_headers(script)
        assert "thinking_levels" in script.text
        assert "selectedThinkingLevel" in script.text
        assert "max_tool_calls" in script.text
        assert "max-tool-calls-input" in script.text
        assert "thinking_budget_presets" not in script.text
        for unsafe in (
            "innerHTML",
            "outerHTML",
            "insertAdjacentHTML",
            "document.write",
            "eval(",
            "new Function",
        ):
            assert unsafe not in script.text
        # Browser-saved sessions stay 100% client-side over existing session APIs.
        for marker in (
            "SAVED_SESSIONS_KEY",
            "LEGACY_SAVED_SESSIONS_KEY",
            "virtual-ca.savedSessions.v2",
            "virtual-ca.savedSessions.v1",
            "loadSavedSessions",
            "sanitizeSavedSession",
            "buildSnapshotTurns",
            "saveCurrentSession",
            "autoUpdateSavedSessionAfterTurn",
            "syncLoadedSavedSession",
            "serverMemoryMatchesSaved",
            "handleSavedSessionsStorageChange",
            "makeSnapshotTurn",
            "renderSavedSnapshot",
            "restoredSource",
        ):
            assert marker in script.text, marker
        # Pre-repair vs final verified answer tabs.
        for marker in (
            "answer_snapshot",
            "preRepairAnswer",
            "answerTabsEl",
            "preRepairTab",
            "finalTab",
            "setAnswerView",
            "handleAnswerTabKeydown",
            "Pre-repair draft",
            "hasAnswerTabs",
        ):
            assert marker in script.text, marker

        styles = client.get("/static/styles.css")
        assert styles.status_code == 200
        assert styles.headers["content-type"].startswith("text/css")
        assert styles.headers["cache-control"] == "no-cache"
        for selector in (".answer-tabs", ".answer-tab", ".answer-view-note"):
            assert selector in styles.text, selector
        for size in ("xs", "sm", "lg", "xl"):
            assert f'html[data-text-size="{size}"]' in styles.text
        assert "font-size: 1rem" in styles.text
        assert ".cap-chip-model" in styles.text
        assert ".text-size-btn" in styles.text
        # Safe GFM markdown rendering (pipe tables, blockquotes, nested lists).
        assert "renderMarkdownTable" in script.text
        assert "markdownTableAt" in script.text
        assert "md-table-wrap" in script.text
        assert "parseMarkdownTableDelimiter" in script.text
        assert "consumeMarkdownList" in script.text
        assert ".md-table-wrap" in styles.text
        assert "table.md-table" in styles.text
        assert ".answer-content blockquote" in styles.text
        # Safe LaTeX-to-MathML rendering via bundled KaTeX (no raw HTML/inline styles).
        assert "renderMathToken" in script.text
        assert "parseMathML" in script.text
        assert "sanitizeMathNode" in script.text
        assert "parseDisplayMathBlock" in script.text
        assert "output: 'mathml'" in script.text
        assert ".math-display" in styles.text
        assert ".math-inline" in styles.text
        assert ".math-source" in styles.text
        katex = client.get("/static/vendor/katex.min.js")
        assert katex.status_code == 200
        assert "javascript" in katex.headers["content-type"]
        assert katex.headers["cache-control"] == "no-cache"
        _assert_security_headers(katex)
        assert "katex" in katex.text[:200]
        license_file = client.get("/static/vendor/katex.LICENSE")
        assert license_file.status_code == 200
        assert "MIT License" in license_file.text
        # Client-side response copy/download actions and thinking-block copy icon.
        for marker in (
            "copyTextToClipboard",
            "copyTextWithFeedback",
            "downloadTextFile",
            "responseMarkdownForTurn",
            "responseDownloadFilename",
            "renderResponseActions",
            "createThinkingCopyButton",
            "Response actions",
            "clipboard-proxy",
        ):
            assert marker in script.text
        assert "createElementNS(SVG_NS" in script.text
        for selector in (
            ".memo-actions",
            ".memo-action-btn",
            ".thinking-copy-btn",
            ".thinking-head-tools",
            ".clipboard-proxy",
        ):
            assert selector in styles.text
        for selector in (
            ".saved-sessions-select",
            "#save-session.is-saved",
            "#delete-saved-session",
        ):
            assert selector in styles.text, selector

        favicon = client.get("/favicon.ico")
        assert favicon.status_code == 204

        missing = client.get("/static/nope.js")
        assert missing.status_code == 404
        _assert_security_headers(missing)


def test_missing_index_returns_500(
    serving_kb: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _virtual_ca = _make_app(serving_kb)
    monkeypatch.setattr(server_module, "STATIC_DIR", tmp_path)
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/")
    assert response.status_code == 500
    assert response.json() == {"detail": "web UI assets are missing"}


# --------------------------------------------------------- capabilities/stats


def test_capabilities_and_stats(serving_kb: Any) -> None:
    secret_settings = make_settings(llm_api_key="super-secret-token")
    app, virtual_ca = _make_app(
        serving_kb,
        settings=secret_settings,
        heartbeat_seconds=15.0,
        max_body_bytes=1024,
    )
    expected_stats = virtual_ca.stats()
    with TestClient(app) as client:
        capabilities = client.get("/api/capabilities")
        assert capabilities.status_code == 200
        assert capabilities.headers["cache-control"] == "no-store"
        _assert_security_headers(capabilities)
        data = capabilities.json()
        assert data == {
            "app": "virtual-ca",
            "version": __version__,
            "llm_enabled": True,
            "llm_model": virtual_ca.settings.llm_model,
            "streaming": True,
            "thinking_allowed": False,
            "thinking_levels": [
                {"level": "low", "label": "Low", "reasoning_effort": "low"},
                {"level": "mid", "label": "Mid", "reasoning_effort": "high"},
                {"level": "high", "label": "High", "reasoning_effort": "max"},
            ],
            "defaults": {
                "mode": "ask",
                "stream": True,
                "thinking": False,
                "thinking_level": "low",
                "max_tool_calls": 4,
                "top_k": virtual_ca.settings.default_query_top_k,
                "statute_code": None,
            },
            "limits": {
                "message_chars": MAX_MESSAGE_CHARS,
                "top_k": 50,
                "max_body_bytes": 1024,
                "heartbeat_seconds": 15,
                "context_window_tokens": 262144,
            },
            "toggles": [
                "streaming",
                "thinking",
                "trace",
                "sources",
                "session",
                "raw_events",
            ],
        }
        serialized = capabilities.text
        assert "sk-" not in serialized
        assert "super-secret-token" not in serialized

        stats = client.get("/api/stats")
        assert stats.status_code == 200
        assert stats.headers["cache-control"] == "no-store"
        _assert_security_headers(stats)
        assert stats.json() == {"stats": expected_stats}
        assert stats.json()["stats"]["documents"] == 1
        assert stats.json()["stats"]["chunks"] > 0


def test_capabilities_thinking_gate_override(serving_kb: Any) -> None:
    app, _virtual_ca = _make_app(serving_kb, allow_thinking=True)
    with TestClient(app) as client:
        payload = client.get("/api/capabilities").json()
    assert payload["thinking_allowed"] is True


def test_capabilities_and_ask_use_configured_thinking_levels(serving_kb: Any) -> None:
    storage, _base_settings = serving_kb
    settings = make_settings(
        llm_thinking_level="low",
        llm_thinking_low_effort="medium",
        llm_thinking_mid_effort="high",
    )
    calls: list[dict[str, Any]] = []

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            return GOOD_ANSWER
        if prompt == "session_updater_v1":
            return {}
        raise AssertionError(prompt)

    llm = make_streaming_serving_llm(settings, handler, calls=calls, reasoning=REASONING)
    virtual_ca = VirtualCA(
        settings,
        storage=storage,
        llm=llm,
        embeddings=make_lexical_embeddings(settings),
    )
    app = create_app(virtual_ca, heartbeat_seconds=0.0)
    with TestClient(app) as client:
        caps = client.get("/api/capabilities").json()
        assert caps["defaults"]["thinking_level"] == "low"
        assert caps["thinking_levels"] == [
            {"level": "low", "label": "Low", "reasoning_effort": "medium"},
            {"level": "mid", "label": "Mid", "reasoning_effort": "high"},
            {"level": "high", "label": "High", "reasoning_effort": "max"},
        ]
        assert caps["limits"]["context_window_tokens"] == 262144

        response = client.post(
            "/api/chat/stream",
            json={
                "message": "What deduction does section 15 allow?",
                "session_id": "web-custom-thinking",
            },
        )
        assert response.status_code == 200
        events = _sse_events(response.text)
        answer = events[-1]["data"]["answer"]
        assert answer["trace"]["thinking_level"] == "low"
        assert answer["trace"]["reasoning_effort"] == "medium"
        assert "thinking_budget_tokens" not in answer["trace"]
        assert calls[0]["reasoning_effort"] == "medium"
        assert "reasoning_budget_tokens" not in calls[0]
        assert calls[0]["max_tokens"] == settings.llm_max_output_tokens
    assert app.state.session_locks == {}


def test_capabilities_and_ask_use_configured_max_tool_calls(serving_kb: Any) -> None:
    storage, _base_settings = serving_kb
    settings = make_settings(serving_max_tool_calls=7)
    calls: list[dict[str, Any]] = []

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            return GOOD_ANSWER
        if prompt == "session_updater_v1":
            return {}
        raise AssertionError(prompt)

    llm = make_streaming_serving_llm(settings, handler, calls=calls, reasoning=REASONING)
    virtual_ca = VirtualCA(
        settings,
        storage=storage,
        llm=llm,
        embeddings=make_lexical_embeddings(settings),
    )
    app = create_app(virtual_ca, heartbeat_seconds=0.0)
    with TestClient(app) as client:
        caps = client.get("/api/capabilities").json()
        assert caps["defaults"]["max_tool_calls"] == 7

        default_response = client.post(
            "/api/chat/stream",
            json={
                "message": "What deduction does section 15 allow?",
                "session_id": "web-maxtools-default",
            },
        )
        default_events = _sse_events(default_response.text)
        default_answer = default_events[-1]["data"]["answer"]
        assert default_answer["trace"]["max_tool_calls"] == 7
        default_serving = next(
            c for c in calls if identify_serving_prompt(c) == "serving_agent_system_v1"
        )
        assert "at most 7 tool calls" in default_serving["messages"][0]["content"]

        calls.clear()
        explicit_response = client.post(
            "/api/chat/stream",
            json={
                "message": "What deduction does section 15 allow?",
                "session_id": "web-maxtools-explicit",
                "max_tool_calls": 2,
            },
        )
        explicit_events = _sse_events(explicit_response.text)
        explicit_answer = explicit_events[-1]["data"]["answer"]
        assert explicit_answer["trace"]["max_tool_calls"] == 2
        explicit_serving = next(
            c for c in calls if identify_serving_prompt(c) == "serving_agent_system_v1"
        )
        assert "at most 2 tool calls" in explicit_serving["messages"][0]["content"]

        calls.clear()
        disabled_response = client.post(
            "/api/chat/stream",
            json={
                "message": "What deduction does section 15 allow?",
                "session_id": "web-maxtools-disabled",
                "max_tool_calls": 0,
            },
        )
        disabled_events = _sse_events(disabled_response.text)
        disabled_answer = disabled_events[-1]["data"]["answer"]
        assert disabled_answer["trace"]["max_tool_calls"] == 0
        disabled_serving = next(
            c for c in calls if identify_serving_prompt(c) == "serving_agent_system_v1"
        )
        assert "at most 0 tool calls" in disabled_serving["messages"][0]["content"]
        assert "tools" not in disabled_serving
    assert app.state.session_locks == {}


def test_capabilities_llm_disabled_setting(serving_kb: Any) -> None:
    storage, _settings = serving_kb
    disabled_settings = make_settings(llm_enabled=False)
    virtual_ca = VirtualCA(
        disabled_settings,
        storage=storage,
        embeddings=make_lexical_embeddings(disabled_settings),
    )
    app = create_app(virtual_ca, heartbeat_seconds=0.0)
    with TestClient(app) as client:
        assert client.get("/api/capabilities").json()["llm_enabled"] is False
        response = client.post("/api/chat/stream", json={"message": "What does section 15 allow?"})
        assert response.status_code == 200
        events = _sse_events(response.text)
        assert _types(events) == ["error"]
        assert events[0]["data"]["kind"] == "LLMDisabledError"
        assert "disabled" in events[0]["data"]["message"]
    assert app.state.session_locks == {}


# ------------------------------------------------------------------ sessions


def test_session_create_get_delete(serving_kb: Any) -> None:
    app, _virtual_ca = _make_app(serving_kb)
    with TestClient(app) as client:
        created = client.post("/api/sessions")
        assert created.status_code == 201
        assert created.headers["cache-control"] == "no-store"
        _assert_security_headers(created)
        state = created.json()["session"]
        session_id = state["session_id"]
        assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", session_id)
        assert state["turns"] == []
        assert state["profile"]["assessee_type"] is None
        assert state["active_context"]["active_uids"] == []

        fetched = client.get(f"/api/sessions/{session_id}")
        assert fetched.status_code == 200
        assert fetched.json()["session"]["session_id"] == session_id

        # GET on an arbitrary valid id creates an empty persisted session.
        generated = client.get("/api/sessions/web-explicit-1")
        assert generated.status_code == 200
        assert generated.json()["session"]["session_id"] == "web-explicit-1"

        deleted = client.delete("/api/sessions/web-explicit-1")
        assert deleted.status_code == 200
        assert deleted.json() == {"deleted": True}
        again = client.delete("/api/sessions/web-explicit-1")
        assert again.status_code == 200
        assert again.json() == {"deleted": False}

        for bad in ("bad%20id", "-leading", "x" * 65):
            assert client.get(f"/api/sessions/{bad}").status_code == 400
            assert client.delete(f"/api/sessions/{bad}").status_code == 400


def test_busy_session_lock_returns_409(serving_kb: Any) -> None:
    app, _virtual_ca = _make_app(serving_kb)
    lock = asyncio.Lock()

    async def acquire() -> None:
        await lock.acquire()

    asyncio.run(acquire())
    app.state.session_locks["busy-session"] = lock
    try:
        with TestClient(app) as client:
            chat = client.post(
                "/api/chat/stream",
                json={"message": "What does section 15 allow?", "session_id": "busy-session"},
            )
            assert chat.status_code == 409
            assert chat.json() == {"detail": "session is already processing a turn"}
            assert chat.headers["cache-control"] == "no-store"
            _assert_security_headers(chat)

            delete = client.delete("/api/sessions/busy-session")
            assert delete.status_code == 409
            assert delete.json() == {"detail": "session is currently processing a turn"}

            # Reads stay available while a turn is in flight.
            assert client.get("/api/sessions/busy-session").status_code == 200
    finally:
        app.state.session_locks.pop("busy-session", None)


# ---------------------------------------------------------------------- chat


def test_chat_query_mode_streams_context_only(serving_kb: Any) -> None:
    app, _virtual_ca = _make_app(serving_kb)
    with TestClient(app) as client:
        response = client.post(
            "/api/chat/stream",
            json={
                "message": "What deduction does section 15 allow?",
                "mode": "query",
                "session_id": "web-query-1",
            },
        )
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["cache-control"] == "no-cache, no-transform"
        assert response.headers["x-accel-buffering"] == "no"
        _assert_security_headers(response)
        events = _sse_events(response.text)
        assert _types(events) == ["turn_started", "stage", "stage", "done"]
        assert [event["seq"] for event in events] == [1, 2, 3, 4]
        assert len({event["turn_id"] for event in events}) == 1
        assert events[0]["turn_id"].startswith("turn-")
        assert all(event["ts"].endswith("Z") for event in events)

        started = events[0]["data"]
        assert started["mode"] == "query"
        assert started["session_id"] == "web-query-1"
        assert started["streaming"] is False
        assert started["thinking"] is False
        assert started["question"] == "What deduction does section 15 allow?"

        assert events[1]["data"] == {"name": "retrieval", "status": "start"}
        stage_done = events[2]["data"]
        assert stage_done["name"] == "retrieval"
        assert stage_done["status"] == "done"
        assert stage_done["blocks"] > 0
        assert stage_done["duration_ms"] >= 0

        done = events[3]["data"]
        assert done["mode"] == "query"
        result = done["result"]
        assert result["question"] == "What deduction does section 15 allow?"
        assert "ITA_2025:SEC:15" in {block["uid"] for block in result["blocks"]}
        assert "trace" in result
        assert "answer_delta" not in _types(events)
        assert "thinking" not in _types(events)
    assert app.state.session_locks == {}


def test_chat_query_mode_surfaces_retrieval_error(serving_kb: Any) -> None:
    app, virtual_ca = _make_app(serving_kb)

    async def boom(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("query exploded")

    virtual_ca.query = boom  # type: ignore[method-assign]
    with TestClient(app) as client:
        response = client.post("/api/chat/stream", json={"message": "anything", "mode": "query"})
        events = _sse_events(response.text)
    assert _types(events) == ["turn_started", "stage", "error"]
    assert events[-1]["data"] == {
        "message": "query exploded",
        "kind": "RuntimeError",
    }
    assert app.state.session_locks == {}


def test_chat_ask_stream_hides_thinking_by_default(serving_kb: Any) -> None:
    app, _virtual_ca = _make_app(serving_kb, allow_thinking=False)
    with TestClient(app) as client:
        response = client.post(
            "/api/chat/stream",
            json={
                "message": "What deduction does section 15 allow?",
                "session_id": "web-ask-1",
                "thinking": True,
            },
        )
        assert response.status_code == 200
        events = _sse_events(response.text)
        types = _types(events)
        assert types[0] == "turn_started"
        assert types[-1] == "done"
        assert types.count("done") == 1
        assert "error" not in types
        assert "thinking" not in types
        assert "answer_delta" in types
        assert types.count("answer_delta") > 1
        assert _draft(events) == GOOD_ANSWER
        assert "answer_reset" not in types
        assert events[0]["data"]["thinking"] is False
        assert events[0]["data"]["streaming"] is True

        assert "llm_call" in types
        assert "verification" in types
        assert "stm_update" in types
        assert "llm_call" in types
        ordering = [
            types.index("turn_started"),
            types.index("answer_delta"),
            types.index("llm_call"),
            types.index("verification"),
            types.index("stm_update"),
            types.index("done"),
        ]
        assert ordering == sorted(ordering)

        assert REASONING not in response.text
        done = events[-1]["data"]
        assert done["mode"] == "ask"
        answer = done["answer"]
        assert answer["answer"] == GOOD_ANSWER
        assert answer["session_id"] == "web-ask-1"
        assert answer["verification"]["passed"] is True
        assert [citation["uid"] for citation in answer["citations"]] == ["ITA_2025:SEC:15"]
        assert answer["trace"]["features"] == {"streaming": True, "thinking": False}
        assert REASONING not in json.dumps(done)

        session = client.get("/api/sessions/web-ask-1").json()["session"]
        assert len(session["turns"]) == 2
        assert session["turns"][1]["content"] == GOOD_ANSWER
        assert REASONING not in json.dumps(session)
    assert app.state.session_locks == {}


def test_chat_ask_thinking_enabled_streams_ephemeral_reasoning(serving_kb: Any) -> None:
    app, _virtual_ca = _make_app(serving_kb, allow_thinking=True)
    with TestClient(app) as client:
        with_thinking = client.post(
            "/api/chat/stream",
            json={
                "message": "What deduction does section 15 allow?",
                "session_id": "web-think-1",
                "thinking": True,
            },
        )
        events = _sse_events(with_thinking.text)
        types = _types(events)
        assert "thinking" in types
        assert events[0]["data"]["thinking"] is True
        reasoning_events = [event for event in events if event["type"] == "thinking"]
        assert "".join(str(event["data"]["text"]) for event in reasoning_events) == REASONING
        for event in reasoning_events:
            assert set(event["data"]) == {"call", "prompt_version", "text"}
            assert event["data"]["prompt_version"] == "serving_agent_system_v1"
            assert event["data"]["call"] == 0
        # Only the ephemeral diagnostic events may carry reasoning.
        for event in events:
            if event["type"] != "thinking":
                assert REASONING not in json.dumps(event)
        done = events[-1]["data"]["answer"]
        assert done["answer"] == GOOD_ANSWER
        assert done["trace"]["features"] == {"streaming": True, "thinking": True}
        assert REASONING not in json.dumps(done)

        session = client.get("/api/sessions/web-think-1").json()["session"]
        assert REASONING not in json.dumps(session)

        # Per-request toggle off: server permits but the request asks not to think.
        no_thinking = client.post(
            "/api/chat/stream",
            json={
                "message": "What deduction does section 15 allow?",
                "session_id": "web-think-2",
                "thinking": False,
            },
        )
        assert "thinking" not in _types(_sse_events(no_thinking.text))
        assert REASONING not in no_thinking.text
    assert app.state.session_locks == {}


def test_chat_ask_stream_false_omits_live_deltas(serving_kb: Any) -> None:
    app, _virtual_ca = _make_app(serving_kb, allow_thinking=True)
    with TestClient(app) as client:
        response = client.post(
            "/api/chat/stream",
            json={
                "message": "What deduction does section 15 allow?",
                "session_id": "web-nostream-1",
                "stream": False,
                "thinking": True,
            },
        )
        events = _sse_events(response.text)
    types = _types(events)
    assert "answer_delta" not in types
    assert "answer_reset" not in types
    # Thinking diagnostics are independent of answer token streaming: when
    # enabled they arrive once from the non-streamed response.
    thinking_events = [event for event in events if event["type"] == "thinking"]
    assert len(thinking_events) == 1
    assert thinking_events[0]["data"]["text"] == REASONING
    assert types[-1] == "done"
    assert events[0]["data"]["streaming"] is False
    assert events[0]["data"]["thinking"] is True
    answer = events[-1]["data"]["answer"]
    assert answer["answer"] == GOOD_ANSWER
    assert answer["trace"]["features"] == {"streaming": False, "thinking": True}
    for event in events:
        if event["type"] != "thinking":
            assert REASONING not in json.dumps(event)


def test_chat_ask_repair_exposes_pre_repair_answer_for_ui_tabs(serving_kb: Any) -> None:
    bad_answer = "Section 15 allows a deduction [ITA_2025:SEC:999]."

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            return bad_answer
        if prompt == "answer_repair_v1":
            return {"answer": GOOD_ANSWER}
        if prompt == "session_updater_v1":
            return {}
        raise AssertionError(prompt)

    app, _virtual_ca = _make_app(serving_kb, handler=handler)
    with TestClient(app) as client:
        streamed = client.post(
            "/api/chat/stream",
            json={
                "message": "What deduction does section 15 allow?",
                "session_id": "web-repair-tabs-1",
            },
        )
        nonstreamed = client.post(
            "/api/chat/stream",
            json={
                "message": "What deduction does section 15 allow?",
                "session_id": "web-repair-tabs-2",
                "stream": False,
            },
        )
    assert streamed.status_code == 200
    assert nonstreamed.status_code == 200

    events = _sse_events(streamed.text)
    types = _types(events)
    assert "answer_snapshot" in types
    snapshots = [event for event in events if event["type"] == "answer_snapshot"]
    assert len(snapshots) == 1
    assert snapshots[0]["data"] == {"stage": "pre_repair", "text": bad_answer}
    assert types.index("answer_snapshot") < types.index("answer_reset")
    assert _draft(events) == GOOD_ANSWER
    done = events[-1]["data"]["answer"]
    assert done["answer"] == GOOD_ANSWER
    assert done["pre_repair_answer"] == bad_answer
    assert REASONING not in streamed.text

    events_off = _sse_events(nonstreamed.text)
    types_off = _types(events_off)
    assert "answer_snapshot" in types_off
    assert "answer_delta" not in types_off
    assert "answer_reset" not in types_off
    snapshots_off = [event for event in events_off if event["type"] == "answer_snapshot"]
    assert snapshots_off[0]["data"] == {"stage": "pre_repair", "text": bad_answer}
    done_off = events_off[-1]["data"]["answer"]
    assert done_off["answer"] == GOOD_ANSWER
    assert done_off["pre_repair_answer"] == bad_answer


def test_chat_ask_thinking_level_default_and_override(serving_kb: Any) -> None:
    storage, _base_settings = serving_kb
    settings = make_settings()
    calls: list[dict[str, Any]] = []

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            return GOOD_ANSWER
        if prompt == "session_updater_v1":
            return {}
        raise AssertionError(prompt)

    llm = make_streaming_serving_llm(
        settings, handler, calls=calls, reasoning=REASONING, chunk_size=10
    )
    virtual_ca = VirtualCA(
        settings,
        storage=storage,
        llm=llm,
        embeddings=make_lexical_embeddings(settings),
    )
    app = create_app(virtual_ca, heartbeat_seconds=0.0)
    with TestClient(app) as client:
        default_response = client.post(
            "/api/chat/stream",
            json={
                "message": "What deduction does section 15 allow?",
                "session_id": "web-budget-default",
            },
        )
        assert default_response.status_code == 200
        default_events = _sse_events(default_response.text)
        assert "thinking_budget_tokens" not in default_events[0]["data"]
        assert default_events[0]["data"]["thinking_level"] == "low"
        assert default_events[0]["data"]["reasoning_effort"] == "low"
        default_answer = default_events[-1]["data"]["answer"]
        assert "thinking_budget_tokens" not in default_answer["trace"]
        assert default_answer["trace"]["thinking_level"] == "low"
        assert default_answer["trace"]["reasoning_effort"] == "low"
        assert default_answer["trace"]["model"] == settings.llm_model
        assert default_answer["trace"]["usage"] == {
            "prompt_tokens": 40,
            "completion_tokens": 20,
            "total_tokens": 60,
            "cached_tokens": 0,
            "llm_calls": 2,
            "hot_path_llm_calls": 1,
            "updater_llm_calls": 1,
        }
        assert identify_serving_prompt(calls[0]) == "serving_agent_system_v1"
        assert "reasoning_budget_tokens" not in calls[0]
        assert calls[0]["reasoning_effort"] == "low"
        assert calls[0]["max_tokens"] == settings.llm_max_output_tokens
        assert identify_serving_prompt(calls[1]) == "session_updater_v1"
        assert "reasoning_budget_tokens" not in calls[1]
        assert calls[1]["reasoning_effort"] == "low"

        explicit_response = client.post(
            "/api/chat/stream",
            json={
                "message": "What deduction does section 15 allow?",
                "session_id": "web-budget-explicit",
                "thinking": True,
                "thinking_level": "high",
            },
        )
        assert explicit_response.status_code == 200
        explicit_events = _sse_events(explicit_response.text)
        assert "thinking_budget_tokens" not in explicit_events[0]["data"]
        assert explicit_events[0]["data"]["thinking_level"] == "high"
        assert explicit_events[0]["data"]["reasoning_effort"] == "max"
        explicit_answer = explicit_events[-1]["data"]["answer"]
        assert "thinking_budget_tokens" not in explicit_answer["trace"]
        assert explicit_answer["trace"]["thinking_level"] == "high"
        assert explicit_answer["trace"]["reasoning_effort"] == "max"
        assert explicit_answer["trace"]["usage"]["total_tokens"] == 60
        assert identify_serving_prompt(calls[2]) == "serving_agent_system_v1"
        assert "reasoning_budget_tokens" not in calls[2]
        assert calls[2]["reasoning_effort"] == "max"
        assert calls[2]["max_tokens"] == settings.llm_max_output_tokens
        assert identify_serving_prompt(calls[3]) == "session_updater_v1"
        assert "reasoning_budget_tokens" not in calls[3]
        assert calls[3]["reasoning_effort"] == "low"
    assert app.state.session_locks == {}


def test_chat_validation_rejects_bad_payloads(serving_kb: Any) -> None:
    app, _virtual_ca = _make_app(serving_kb)
    with TestClient(app) as client:
        for payload in (
            {"message": ""},
            {"message": "   "},
            {"message": "hi", "mode": "chat"},
            {"message": "hi", "top_k": 0},
            {"message": "hi", "top_k": 99},
            {"message": "hi", "session_id": "bad id"},
            {"message": "hi", "thinking_level": "extreme"},
            {"message": "hi", "thinking_level": 1},
            {"message": "hi", "max_tool_calls": -1},
            {"message": "hi", "max_tool_calls": "two"},
            {"message": "hi", "thinking_budget_tokens": 8192},
            {"message": "hi", "unexpected": True},
            {"message": "x" * (MAX_MESSAGE_CHARS + 1)},
        ):
            response = client.post("/api/chat/stream", json=payload)
            assert response.status_code == 422, payload

        malformed = client.post(
            "/api/chat/stream",
            content=b"{not json",
            headers={"content-type": "application/json"},
        )
        assert malformed.status_code == 422
    assert app.state.session_locks == {}


def test_chat_rejects_oversized_body(serving_kb: Any) -> None:
    app, _virtual_ca = _make_app(serving_kb, max_body_bytes=256)
    with TestClient(app) as client:
        too_big = client.post(
            "/api/chat/stream",
            content=json.dumps({"message": "x" * 400}),
            headers={"content-type": "application/json"},
        )
        assert too_big.status_code == 413
        assert too_big.json() == {"detail": "request body exceeds 256 bytes"}
        assert too_big.headers["cache-control"] == "no-store"
        _assert_security_headers(too_big)
    assert app.state.session_locks == {}


# -------------------------------------------------------------------- origin


def test_origin_matches_host_helper() -> None:
    assert _origin_matches_host("http://127.0.0.1:8000", "127.0.0.1:8000")
    assert _origin_matches_host("https://Example.COM", "example.com")
    assert _origin_matches_host("http://testserver/", "testserver")
    assert not _origin_matches_host("http://testserver/path", "testserver")
    assert not _origin_matches_host("http://testserver?q=1", "testserver")
    assert not _origin_matches_host("http://testserver#frag", "testserver")
    assert not _origin_matches_host("ftp://testserver", "testserver")
    assert not _origin_matches_host("null", "testserver")
    assert not _origin_matches_host("http://evil.example", "testserver")
    assert not _origin_matches_host("http://testserver", "")


def test_origin_guard_on_mutating_api_requests(serving_kb: Any) -> None:
    app, _virtual_ca = _make_app(serving_kb)
    with TestClient(app) as client:
        blocked = client.post("/api/sessions", headers={"origin": "http://evil.example"})
        assert blocked.status_code == 403
        assert blocked.json() == {"detail": "cross-origin requests are not allowed"}
        assert blocked.headers["cache-control"] == "no-store"
        _assert_security_headers(blocked)

        blocked_chat = client.post(
            "/api/chat/stream",
            json={"message": "hi", "mode": "query"},
            headers={"origin": "null"},
        )
        assert blocked_chat.status_code == 403

        allowed = client.post("/api/sessions", headers={"origin": "http://testserver"})
        assert allowed.status_code == 201
        session_id = allowed.json()["session"]["session_id"]

        blocked_delete = client.delete(
            f"/api/sessions/{session_id}", headers={"origin": "http://evil.example"}
        )
        assert blocked_delete.status_code == 403
        assert client.get(f"/api/sessions/{session_id}").json()["session"]["session_id"] == (
            session_id
        )

        # Non-mutating requests are not blocked by an Origin header.
        assert (
            client.get("/api/stats", headers={"origin": "http://evil.example"}).status_code == 200
        )

        allowed_delete = client.delete(
            f"/api/sessions/{session_id}", headers={"origin": "http://testserver"}
        )
        assert allowed_delete.status_code == 200
        assert allowed_delete.json() == {"deleted": True}


def test_origin_guard_matches_custom_host_header(serving_kb: Any) -> None:
    app, _virtual_ca = _make_app(serving_kb)
    with TestClient(app) as client:
        response = client.post(
            "/api/sessions",
            headers={"host": "127.0.0.1:8765", "origin": "http://127.0.0.1:8765"},
        )
        assert response.status_code == 201
        mismatch = client.post(
            "/api/sessions",
            headers={"host": "127.0.0.1:8765", "origin": "http://127.0.0.1:9999"},
        )
        assert mismatch.status_code == 403


# ------------------------------------------------------------- error handling


def test_unhandled_exception_returns_generic_500(
    serving_kb: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, virtual_ca = _make_app(serving_kb)

    def boom() -> dict[str, Any]:
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(virtual_ca, "stats", boom)
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/stats")
    assert response.status_code == 500
    assert response.json() == {"detail": "internal server error"}
    assert "secret internal detail" not in response.text
    assert response.headers["cache-control"] == "no-store"
    _assert_security_headers(response)
