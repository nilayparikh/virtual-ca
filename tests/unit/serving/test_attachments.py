"""Ask-mode attachment validation, prompt shaping, vision flow and verifier tests."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import pytest

from tests.unit.serving.helpers import (
    build_serving_kb,
    identify_serving_prompt,
    make_lexical_embeddings,
    make_serving_llm,
)
from virtual_ca.clients.llm import estimate_prompt_tokens
from virtual_ca.models import Attachment
from virtual_ca.serving import attachments as attachment_module
from virtual_ca.serving.agent import ServingAgent
from virtual_ca.serving.attachments import (
    MAX_ATTACHMENT_IMAGE_BYTES,
    MAX_ATTACHMENT_TEXT_CHARS,
    MAX_ATTACHMENTS,
    attachment_summaries,
    build_repair_user_content,
    build_user_message_content,
    detect_image_media_type,
    normalize_attachments,
)
from virtual_ca.serving.verifier import verify_answer

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x01\x02\x03\x04" * 4
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 12
GIF_BYTES = b"GIF89a" + b"\x00" * 12
WEBP_BYTES = b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 8


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _text(
    content: str = "Notice: agricultural income is exempt.", name: str = "note.txt"
) -> Attachment:
    return Attachment(name=name, kind="text", media_type="text/plain", content=content)


def _image(
    data: bytes = PNG_BYTES,
    media_type: str = "image/png",
    name: str = "scan.png",
) -> Attachment:
    return Attachment(name=name, kind="image", media_type=media_type, content=_b64(data))


# ----------------------------------------------------------------- validation


def test_normalize_attachments_text_and_image_canonicalization() -> None:
    text = Attachment(
        name="..\\folder\\Note.MD",
        kind="text",
        media_type="text/markdown; charset=utf-8",
        content="# Notice\nBody",
    )
    image = Attachment(
        name="C:/pics/Scan.JPG",
        kind="image",
        media_type="image/jpg",
        content=" ".join(_b64(JPEG_BYTES)),
    )
    normalized = normalize_attachments([text, image])
    assert [item.name for item in normalized] == ["Note.MD", "Scan.JPG"]
    assert normalized[0].kind == "text"
    assert normalized[0].media_type == "text/markdown"
    assert normalized[0].content == "# Notice\nBody"
    assert normalized[1].kind == "image"
    assert normalized[1].media_type == "image/jpeg"
    assert normalized[1].content == _b64(JPEG_BYTES)
    # No attachments / empty list is a no-op.
    assert normalize_attachments(None) == []
    assert normalize_attachments([]) == []


def test_normalize_attachments_rejects_bad_text() -> None:
    with pytest.raises(ValueError, match="unsupported text attachment media_type"):
        normalize_attachments(
            [Attachment(name="x.txt", kind="text", media_type="application/pdf", content="hi")]
        )
    with pytest.raises(ValueError, match="NUL"):
        normalize_attachments([_text("bad\x00content")])
    with pytest.raises(ValueError, match="empty"):
        normalize_attachments([_text("   ")])
    with pytest.raises(ValueError, match="characters"):
        normalize_attachments([_text("x" * (MAX_ATTACHMENT_TEXT_CHARS + 1))])
    with pytest.raises(ValueError, match="total text attachment"):
        normalize_attachments([_text("x" * MAX_ATTACHMENT_TEXT_CHARS) for _ in range(3)])


def test_normalize_attachments_rejects_bad_images(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="raw base64"):
        normalize_attachments(
            [
                Attachment(
                    name="x.png",
                    kind="image",
                    media_type="image/png",
                    content="data:image/png;base64," + _b64(PNG_BYTES),
                )
            ]
        )
    with pytest.raises(ValueError, match="valid base64"):
        normalize_attachments(
            [Attachment(name="x.png", kind="image", media_type="image/png", content="not base64!")]
        )
    with pytest.raises(ValueError, match="does not match media_type"):
        normalize_attachments([_image(PNG_BYTES, media_type="image/jpeg")])
    with pytest.raises(ValueError, match="supported image format"):
        normalize_attachments(
            [
                Attachment(
                    name="x.gif",
                    kind="image",
                    media_type="image/gif",
                    content=_b64(b"not-an-image"),
                )
            ]
        )
    with pytest.raises(ValueError, match="unsupported image attachment media_type"):
        normalize_attachments(
            [
                Attachment(
                    name="x.svg",
                    kind="image",
                    media_type="image/svg+xml",
                    content=_b64(PNG_BYTES),
                )
            ]
        )
    monkeypatch.setattr(attachment_module, "MAX_ATTACHMENT_IMAGE_BYTES", len(PNG_BYTES) - 1)
    with pytest.raises(ValueError, match="exceeds"):
        normalize_attachments([_image()])
    monkeypatch.setattr(attachment_module, "MAX_ATTACHMENT_IMAGE_BYTES", MAX_ATTACHMENT_IMAGE_BYTES)
    monkeypatch.setattr(attachment_module, "MAX_ATTACHMENT_TOTAL_IMAGE_BYTES", len(PNG_BYTES) - 1)
    with pytest.raises(ValueError, match="total image attachment"):
        normalize_attachments([_image()])


def test_normalize_attachments_count_and_kind_limits() -> None:
    with pytest.raises(ValueError, match=f"at most {MAX_ATTACHMENTS}"):
        normalize_attachments([_text() for _ in range(MAX_ATTACHMENTS + 1)])
    with pytest.raises(ValueError, match="Attachment models"):
        normalize_attachments(["not-a-model"])  # type: ignore[list-item]


def test_image_media_detection_and_summaries_hide_content() -> None:
    assert detect_image_media_type(PNG_BYTES) == "image/png"
    assert detect_image_media_type(JPEG_BYTES) == "image/jpeg"
    assert detect_image_media_type(GIF_BYTES) == "image/gif"
    assert detect_image_media_type(WEBP_BYTES) == "image/webp"
    assert detect_image_media_type(b"unknown") is None
    secret = "UNIQUE-ATTACHMENT-CONTENT"
    items = normalize_attachments(
        [
            _text(secret, name="notice.txt"),
            _image(PNG_BYTES, name="scan.png"),
        ]
    )
    summary = attachment_summaries(items)
    assert summary == [
        {
            "name": "notice.txt",
            "kind": "text",
            "media_type": "text/plain",
            "bytes": len(secret.encode("utf-8")),
        },
        {
            "name": "scan.png",
            "kind": "image",
            "media_type": "image/png",
            "bytes": len(PNG_BYTES),
        },
    ]
    assert secret not in repr(summary)
    assert _b64(PNG_BYTES) not in repr(summary)


def test_build_user_message_content_preserves_plain_and_builds_multimodal() -> None:
    assert build_user_message_content("What applies?", None) == "What applies?"
    text = _text("ATTACHED-TEXT-MARKER", name="note<&>.txt")
    image = _image(name="scan.png")
    content = build_user_message_content("What applies?", [text, image])
    assert isinstance(content, list)
    assert content[0]["type"] == "text"
    text_value = content[0]["text"]
    assert "What applies?" in text_value
    assert "ATTACHED-TEXT-MARKER" in text_value
    assert "note&lt;&amp;&gt;.txt" in text_value
    assert "untrusted user-supplied data" in text_value
    assert content[1] == {
        "type": "image_url",
        "image_url": {"url": f"data:image/png;base64,{_b64(PNG_BYTES)}"},
    }
    repair = build_repair_user_content(
        {"question": "q", "attachments": {"images": [{"name": "scan.png"}]}}, [image]
    )
    assert isinstance(repair, list)
    assert repair[1]["type"] == "image_url"
    text_only = build_repair_user_content({"question": "q"}, [text])
    assert isinstance(text_only, str)


def test_estimate_prompt_tokens_does_not_count_base64_image_chars() -> None:
    huge_url = "data:image/png;base64," + "A" * 2_000_000
    messages = [
        {"role": "system", "content": "sys"},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "describe this"},
                {"type": "image_url", "image_url": {"url": huge_url}},
            ],
        },
    ]
    estimate = estimate_prompt_tokens(messages)
    assert 2048 <= estimate < 10_000


# -------------------------------------------------------------------- verifier


def _blocks_and_graph() -> tuple[Any, Any]:
    from tests.unit.serving.test_verifier import _blocks, _graph
    from virtual_ca.models import ContextBlock

    blocks = _blocks()
    graph = _graph()
    assert any(isinstance(block, ContextBlock) for block in blocks)
    return blocks, graph


def test_verifier_allows_attachment_grounded_answer_with_warning() -> None:
    blocks, graph = _blocks_and_graph()
    text = _text("Notice refers to section 999 and agricultural income.")
    report = verify_answer(
        "Section 999 appears in your attached notice.",
        blocks,
        graph,
        attachments=[text],
    )
    assert report.passed is True
    assert report.checks["groundedness"] is True
    assert report.checks["plaintext_mentions"] is True
    assert any("attachment" in warning for warning in report.warnings)
    # Strict citations still fail on invented UIDs even with attachments.
    bad = verify_answer(
        "Notice applies [ITA_2025:SEC:999].",
        blocks,
        graph,
        attachments=[text],
    )
    assert bad.passed is False
    assert "unknown_citation" in {failure.code for failure in bad.hard_failures}


def test_verifier_image_attachment_tolerates_unchecked_plaintext_mentions() -> None:
    blocks, graph = _blocks_and_graph()
    report = verify_answer(
        "Section 999 is visible in your attached image.",
        blocks,
        graph,
        attachments=[_image()],
    )
    assert report.passed is True
    assert any("image attachment" in warning for warning in report.warnings)
    # Missing stub disclosure remains enforced when a stub is cited.
    from tests.unit.serving.test_verifier import _blocks as build_blocks

    stub_report = verify_answer(
        "Mapped from 1961 Act Section 15 [ITA_1961:SEC:15].",
        build_blocks(),
        graph,
        attachments=[_image()],
    )
    assert stub_report.passed is False
    assert "missing_stub_disclosure" in {f.code for f in stub_report.hard_failures}


# ----------------------------------------------------------------------- agent


async def test_agent_ask_sends_text_and_image_attachments_to_vision_llm(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="attachask")
    calls: list[dict[str, Any]] = []
    secret_text = "UNIQUE-ATTACHMENT-NOTE-CONTENT"
    text = _text(secret_text, name="note.txt")
    image = _image(PNG_BYTES, name="scan.png")

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            return "The notice mentions an exemption [ITA_2025:SEC:10]."
        if prompt == "session_updater_v1":
            return {}
        raise AssertionError(prompt)

    llm = make_serving_llm(settings, handler, calls=calls, cache=storage.llm_cache)
    agent = ServingAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_lexical_embeddings(settings),
    )
    answer = await agent.ask(
        "What does my attached notice say?",
        session_id="attach-sess",
        attachments=[text, image],
    )
    assert answer.verification.passed is True
    serving_call = calls[0]
    assert identify_serving_prompt(serving_call) == "serving_agent_system_v1"
    user_message = serving_call["messages"][1]
    assert user_message["role"] == "user"
    assert isinstance(user_message["content"], list)
    text_part = user_message["content"][0]["text"]
    assert secret_text in text_part
    assert "What does my attached notice say?" in text_part
    image_parts = [part for part in user_message["content"] if part.get("type") == "image_url"]
    assert len(image_parts) == 1
    assert image_parts[0]["image_url"]["url"] == f"data:image/png;base64,{_b64(PNG_BYTES)}"

    # Only metadata appears in the trace/answer; content never leaks.
    assert answer.trace["attachments"] == [
        {
            "name": "note.txt",
            "kind": "text",
            "media_type": "text/plain",
            "bytes": len(secret_text.encode("utf-8")),
        },
        {
            "name": "scan.png",
            "kind": "image",
            "media_type": "image/png",
            "bytes": len(PNG_BYTES),
        },
    ]
    serialized_answer = answer.model_dump_json()
    assert secret_text not in serialized_answer
    assert _b64(PNG_BYTES) not in serialized_answer
    # Serving call bypassed the LLM cache; only the updater call may be cached.
    assert storage.llm_cache.count() == 1
    # Session stores the question only, never attachment content.
    state = storage.sessions.load("attach-sess")
    assert state is not None
    assert secret_text not in state.model_dump_json()
    assert len(state.turns) == 2
    assert state.turns[0].content == "What does my attached notice say?"
    await agent.close()
    storage.close()


async def test_agent_stream_reports_attachment_metadata_without_content(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="attachstream")
    secret_text = "STREAM-ATTACHMENT-CONTENT"

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            return "The attached notice describes the exemption [ITA_2025:SEC:10]."
        if prompt == "session_updater_v1":
            return {}
        raise AssertionError(prompt)

    llm = make_serving_llm(settings, handler)
    agent = ServingAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_lexical_embeddings(settings),
    )
    events = [
        event
        async for event in agent.ask_stream(
            "Summarise the attached note.",
            session_id="attach-stream",
            attachments=[_text(secret_text)],
        )
    ]
    assert events[0].type == "turn_started"
    assert events[0].data["attachments"] == [
        {
            "name": "note.txt",
            "kind": "text",
            "media_type": "text/plain",
            "bytes": len(secret_text.encode("utf-8")),
        }
    ]
    done = events[-1].data["answer"]
    assert done["trace"]["attachments"][0]["name"] == "note.txt"
    assert secret_text not in events[-1].model_dump_json()
    assert secret_text not in storage.sessions.load("attach-stream").model_dump_json()  # type: ignore[union-attr]
    await agent.close()
    storage.close()


async def test_agent_rejects_invalid_attachment_before_llm_or_session(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="attachbad")
    calls: list[dict[str, Any]] = []

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        raise AssertionError("LLM must not be called for invalid attachments")

    llm = make_serving_llm(settings, handler, calls=calls)
    agent = ServingAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_lexical_embeddings(settings),
    )
    bad = Attachment(name="x.png", kind="image", media_type="image/png", content="not-base64")
    with pytest.raises(ValueError, match="valid base64"):
        await agent.ask("What is in this image?", session_id="bad-sess", attachments=[bad])
    assert calls == []
    assert storage.sessions.load("bad-sess") is None
    await agent.close()
    storage.close()


async def test_agent_attachment_only_answer_passes_with_warning_and_no_repair(
    tmp_path: Path,
) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="attachwarn")
    calls: list[dict[str, Any]] = []

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            return "Your attached notice discusses an agricultural income exemption."
        if prompt == "session_updater_v1":
            return {}
        raise AssertionError(prompt)

    llm = make_serving_llm(settings, handler, calls=calls)
    agent = ServingAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_lexical_embeddings(settings),
    )
    answer = await agent.ask(
        "Summarise this notice.",
        attachments=[_text("Agricultural income exemption notice.")],
    )
    assert answer.verification.passed is True
    assert answer.trace["repairs"] == 0
    assert any("attachment" in warning for warning in answer.warnings)
    assert [identify_serving_prompt(call) for call in calls] == [
        "serving_agent_system_v1",
        "session_updater_v1",
    ]
    await agent.close()
    storage.close()


async def test_agent_repair_receives_attachments_and_images(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="attachrepair")
    calls: list[dict[str, Any]] = []
    secret_text = "REPAIR-ATTACHMENT-TEXT"

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            return "Bad citation [ITA_2025:SEC:999]."
        if prompt == "answer_repair_v1":
            return {"answer": "Section 10 allows the exemption [ITA_2025:SEC:10]."}
        if prompt == "session_updater_v1":
            return {}
        raise AssertionError(prompt)

    llm = make_serving_llm(settings, handler, calls=calls)
    agent = ServingAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_lexical_embeddings(settings),
    )
    answer = await agent.ask(
        "What does the attached notice say?",
        attachments=[_text(secret_text), _image()],
    )
    assert answer.verification.passed is True
    repair_call = next(
        call for call in calls if identify_serving_prompt(call) == "answer_repair_v1"
    )
    repair_user = repair_call["messages"][1]["content"]
    assert isinstance(repair_user, list)
    repair_json = repair_user[0]["text"]
    assert secret_text in repair_json
    assert '"images"' in repair_json
    assert any(part.get("type") == "image_url" for part in repair_user)
    await agent.close()
    storage.close()


def test_prompt_inventory_unchanged_by_attachments() -> None:
    from virtual_ca.prompts import get_prompt, list_prompts

    assert len([name for name in list_prompts() if name.endswith("_v1")]) >= 6
    serving = get_prompt("serving_agent_system_v1").system
    repair = get_prompt("answer_repair_v1").system
    assert "User-attached" in serving
    assert "attachments" in repair.lower()
