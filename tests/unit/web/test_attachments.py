"""Web Ask-mode attachment API, validation and static UI tests."""

from __future__ import annotations

import asyncio
import base64
import json
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from tests.unit.serving.helpers import (
    build_serving_kb,
    identify_serving_prompt,
    make_lexical_embeddings,
    make_streaming_serving_llm,
)
from virtual_ca.app import VirtualCA
from virtual_ca.web.schemas import ChatRequest
from virtual_ca.web.server import create_app

GOOD_ANSWER = "The notice mentions the exemption [ITA_2025:SEC:10]."
SECRET_TEXT = "UNIQUE-WEB-ATTACHMENT-TEXT-MARKER"
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x11\x22\x33\x44" * 4
PNG_B64 = base64.b64encode(PNG_BYTES).decode("ascii")


@pytest.fixture(scope="module")
def web_kb(tmp_path_factory: pytest.TempPathFactory) -> Any:
    tmp_path = tmp_path_factory.mktemp("web_attach_kb")
    storage, settings, _doc = asyncio.run(build_serving_kb(tmp_path, name="webattachkb"))
    yield storage, settings
    storage.close()


def _make_app(
    web_kb: Any,
    *,
    calls: list[dict[str, Any]] | None = None,
    handler: Any = None,
    max_body_bytes: int = 64 * 1024,
) -> tuple[FastAPI, VirtualCA]:
    storage, base_settings = web_kb
    settings = base_settings

    def default_handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            return GOOD_ANSWER
        if prompt == "session_updater_v1":
            return {}
        raise AssertionError(prompt)

    llm = make_streaming_serving_llm(
        settings,
        handler or default_handler,
        calls=calls,
        reasoning="internal reasoning that must not leak",
        chunk_size=12,
    )
    virtual_ca = VirtualCA(
        settings,
        storage=storage,
        llm=llm,
        embeddings=make_lexical_embeddings(settings),
    )
    app = create_app(
        virtual_ca,
        heartbeat_seconds=0.0,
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
        names = [line[len("event: ") :] for line in lines if line.startswith("event: ")]
        datas = [line[len("data: ") :] for line in lines if line.startswith("data: ")]
        assert len(names) == 1, frame
        assert len(datas) == 1, frame
        events.append(json.loads(datas[0]))
    return events


def _assert_security_headers(response: Any) -> None:
    csp = response.headers["content-security-policy"]
    assert "default-src 'self'" in csp
    assert "script-src 'self'" in csp
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"


# -------------------------------------------------------------------- schema


def test_chat_request_attachment_validation_and_normalization() -> None:
    request = ChatRequest(
        message="Summarise this.",
        attachments=[
            {
                "name": " ..\\notes\\Notice.MD ",
                "kind": "text",
                "media_type": "text/markdown; charset=utf-8",
                "content": "Notice body",
            },
            {
                "name": "scan.png",
                "kind": "image",
                "media_type": "image/png",
                "content": PNG_B64,
            },
        ],
    )
    assert request.mode == "ask"
    assert len(request.attachments) == 2
    assert request.attachments[0].name == "Notice.MD"
    assert request.attachments[0].media_type == "text/markdown"
    assert request.attachments[1].kind == "image"
    assert request.attachments[1].media_type == "image/png"

    # Query mode is context-only and rejects attachments.
    with pytest.raises(ValidationError, match="attachments are supported in ask mode only"):
        ChatRequest(
            message="Retrieve context.",
            mode="query",
            attachments=[
                {"name": "a.txt", "kind": "text", "media_type": "text/plain", "content": "x"}
            ],
        )
    # Validation error messages exclude the attachment body in API responses.
    with pytest.raises(ValidationError) as exc_info:
        ChatRequest(
            message="hi",
            attachments=[
                {
                    "name": "bad.txt",
                    "kind": "text",
                    "media_type": "application/pdf",
                    "content": SECRET_TEXT,
                }
            ],
        )
    assert "unsupported text attachment media_type" in str(exc_info.value)
    with pytest.raises(ValidationError):
        ChatRequest(
            message="hi",
            attachments=[
                {
                    "name": "x.png",
                    "kind": "image",
                    "media_type": "image/png",
                    "content": "not base64!",
                }
            ],
        )
    with pytest.raises(ValidationError):
        ChatRequest(
            message="hi",
            attachments=[
                {"name": f"{i}.txt", "kind": "text", "media_type": "text/plain", "content": "x"}
                for i in range(5)
            ],
        )


# ---------------------------------------------------------------------- static


def test_static_ui_has_ask_attachment_controls(web_kb: Any) -> None:
    app, _virtual_ca = _make_app(web_kb)
    with TestClient(app) as client:
        index = client.get("/")
        assert index.status_code == 200
        _assert_security_headers(index)
        for marker in (
            'id="attachment-bar"',
            'id="attach-btn"',
            'id="attachment-input"',
            'id="attachment-list"',
            'type="file"',
            "multiple",
            "text/markdown",
            "image/png",
        ):
            assert marker in index.text, marker
        assert "Attach files" in index.text
        script = client.get("/static/app.js")
        assert script.status_code == 200
        for marker in (
            "ATTACHMENT_LIMITS",
            "classifyAttachmentFile",
            "addPendingFiles",
            "prepareAttachmentPayloads",
            "readFileAsDataURL",
            "createUserMessage",
            "renderPendingAttachments",
            "updateAttachmentVisibility",
            "attachments",
        ):
            assert marker in script.text, marker
        for unsafe in ("innerHTML", "outerHTML", "eval(", "new Function"):
            assert unsafe not in script.text
        styles = client.get("/static/styles.css")
        assert styles.status_code == 200
        for selector in (
            ".composer-attachments",
            ".attachment-chip",
            ".attachment-chip-remove",
            ".user-attachment-pill",
            ".composer.is-dragging",
        ):
            assert selector in styles.text, selector


# ------------------------------------------------------------------------ HTTP


def test_chat_ask_stream_forwards_text_and_image_attachments(web_kb: Any) -> None:
    calls: list[dict[str, Any]] = []
    app, _virtual_ca = _make_app(web_kb, calls=calls)
    payload = {
        "message": "What does the attached notice say?",
        "session_id": "web-attach-1",
        "attachments": [
            {
                "name": "notice.txt",
                "kind": "text",
                "media_type": "text/plain",
                "content": SECRET_TEXT,
            },
            {
                "name": "scan.png",
                "kind": "image",
                "media_type": "image/png",
                "content": PNG_B64,
            },
        ],
    }
    with TestClient(app) as client:
        response = client.post("/api/chat/stream", json=payload)
        assert response.status_code == 200
        _assert_security_headers(response)
        events = _sse_events(response.text)
        assert events[0]["type"] == "turn_started"
        assert events[0]["data"]["attachments"] == [
            {
                "name": "notice.txt",
                "kind": "text",
                "media_type": "text/plain",
                "bytes": len(SECRET_TEXT.encode("utf-8")),
            },
            {
                "name": "scan.png",
                "kind": "image",
                "media_type": "image/png",
                "bytes": len(PNG_BYTES),
            },
        ]
        assert events[-1]["type"] == "done"
        answer = events[-1]["data"]["answer"]
        assert answer["answer"] == GOOD_ANSWER
        assert answer["trace"]["attachments"][0]["name"] == "notice.txt"
        assert SECRET_TEXT not in response.text
        assert PNG_B64 not in response.text
        assert "data:image/png;base64" not in response.text

        # The vision LLM received the text attachment in the user message and
        # the image as an OpenAI-compatible data-URL content part.
        serving_call = next(
            call for call in calls if identify_serving_prompt(call) == "serving_agent_system_v1"
        )
        user_content = serving_call["messages"][1]["content"]
        assert isinstance(user_content, list)
        assert SECRET_TEXT in user_content[0]["text"]
        image_parts = [part for part in user_content if part.get("type") == "image_url"]
        assert image_parts == [
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{PNG_B64}"},
            }
        ]
        # Session stores the question only, never attachment content.
        session = client.get("/api/sessions/web-attach-1").json()["session"]
        assert session["turns"][0]["content"] == "What does the attached notice say?"
        serialized_session = json.dumps(session)
        assert SECRET_TEXT not in serialized_session
        assert PNG_B64 not in serialized_session
    assert app.state.session_locks == {}


def test_chat_query_mode_rejects_attachments_without_lock(web_kb: Any) -> None:
    app, _virtual_ca = _make_app(web_kb)
    with TestClient(app) as client:
        response = client.post(
            "/api/chat/stream",
            json={
                "message": "Retrieve context",
                "mode": "query",
                "session_id": "web-attach-query",
                "attachments": [
                    {
                        "name": "a.txt",
                        "kind": "text",
                        "media_type": "text/plain",
                        "content": "x",
                    }
                ],
            },
        )
        assert response.status_code == 422
        _assert_security_headers(response)
        assert "attachments are supported in ask mode only" in response.text
        assert client.get("/api/sessions/web-attach-query").status_code == 200
    assert app.state.session_locks == {}


def test_chat_invalid_attachment_422_does_not_echo_content(web_kb: Any) -> None:
    app, _virtual_ca = _make_app(web_kb)
    secret_bad_b64 = "SECRET-INVALID-BASE64-VALUE"
    with TestClient(app) as client:
        response = client.post(
            "/api/chat/stream",
            json={
                "message": "What is this?",
                "session_id": "web-attach-bad",
                "attachments": [
                    {
                        "name": "bad.png",
                        "kind": "image",
                        "media_type": "image/png",
                        "content": secret_bad_b64,
                    }
                ],
            },
        )
        assert response.status_code == 422
        assert response.headers["cache-control"] == "no-store"
        _assert_security_headers(response)
        detail = response.json()["detail"]
        assert isinstance(detail, list)
        assert detail
        assert all(set(item) == {"loc", "msg", "type"} for item in detail)
        assert secret_bad_b64 not in response.text
        assert "valid base64" in response.text
    assert app.state.session_locks == {}


def test_chat_ask_attachment_oversized_body_is_413(web_kb: Any) -> None:
    app, _virtual_ca = _make_app(web_kb, max_body_bytes=512)
    body = {
        "message": "Summarise this.",
        "attachments": [
            {
                "name": "note.txt",
                "kind": "text",
                "media_type": "text/plain",
                "content": "x" * 2000,
            }
        ],
    }
    with TestClient(app) as client:
        response = client.post(
            "/api/chat/stream",
            content=json.dumps(body),
            headers={"content-type": "application/json"},
        )
        assert response.status_code == 413
        _assert_security_headers(response)
    assert app.state.session_locks == {}
