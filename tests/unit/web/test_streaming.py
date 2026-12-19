"""SSE framing tests: envelope shape, sequencing, heartbeats, terminal guard, cleanup."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from virtual_ca.serving.events import AgentEvent
from virtual_ca.web.streaming import (
    HEARTBEAT_FRAME,
    TERMINAL_EVENT_TYPES,
    encode_heartbeat,
    encode_sse,
    iter_sse_frames,
    make_envelope,
    utc_timestamp,
)


def _decode_event(frame: str) -> dict[str, Any]:
    assert not frame.startswith(":"), frame
    lines = frame.rstrip("\n").split("\n")
    assert len(lines) == 3, frame
    assert lines[0].startswith("id: ")
    assert lines[1].startswith("event: ")
    assert lines[2].startswith("data: ")
    envelope = json.loads(lines[2][len("data: ") :])
    assert isinstance(envelope, dict)
    assert lines[0] == f"id: {envelope['seq']}"
    assert lines[1] == f"event: {envelope['type']}"
    assert isinstance(envelope["data"], dict)
    assert envelope["turn_id"] == "turn-test"
    return envelope


async def _collect_frames(source: AsyncIterator[AgentEvent], **kwargs: Any) -> list[str]:
    frames: list[str] = []
    async for frame in iter_sse_frames(source, turn_id="turn-test", **kwargs):
        frames.append(frame)
    return frames


def _terminal_count(events: list[dict[str, Any]]) -> int:
    return sum(1 for event in events if event["type"] in TERMINAL_EVENT_TYPES)


def test_make_envelope_and_sse_encoding() -> None:
    envelope = make_envelope(
        3,
        "answer_delta",
        {"text": "héllo\n[ITA_2025:SEC:15]"},
        turn_id="turn-1",
        ts="2026-01-02T03:04:05.678Z",
    )
    assert envelope == {
        "seq": 3,
        "type": "answer_delta",
        "ts": "2026-01-02T03:04:05.678Z",
        "turn_id": "turn-1",
        "data": {"text": "héllo\n[ITA_2025:SEC:15]"},
    }
    frame = encode_sse(envelope)
    assert frame.startswith("id: 3\nevent: answer_delta\ndata: ")
    assert frame.endswith("\n\n")
    assert "héllo" in frame  # ensure_ascii=False keeps unicode readable
    payload = json.loads(frame.split("data: ", 1)[1].strip())
    assert payload == envelope

    auto = make_envelope(1, "stage", {}, turn_id="t")
    assert auto["seq"] == 1
    assert auto["type"] == "stage"
    assert auto["turn_id"] == "t"
    assert auto["data"] == {}
    assert len(auto["ts"]) == len("2026-01-02T03:04:05.678Z")
    assert auto["ts"].endswith("Z")
    assert "T" in auto["ts"]
    assert utc_timestamp().endswith("Z")

    assert encode_heartbeat() == ": keep-alive\n\n"
    assert HEARTBEAT_FRAME == ": keep-alive\n\n"


async def test_iter_sse_frames_sequences_events_and_stops_at_terminal() -> None:
    closed = False
    finalized: list[bool] = []

    async def source() -> AsyncIterator[AgentEvent]:
        nonlocal closed
        try:
            yield AgentEvent(type="turn_started", data={"mode": "query"})
            yield AgentEvent(type="stage", data={"name": "retrieval", "status": "start"})
            yield AgentEvent(type="done", data={"mode": "query"})
            yield AgentEvent(type="warning", data={"message": "late"})
            yield AgentEvent(type="error", data={"message": "late", "kind": "Late"})
        finally:
            closed = True

    frames = await _collect_frames(
        source(), heartbeat_seconds=0, on_finalize=lambda: finalized.append(True)
    )
    events = [_decode_event(frame) for frame in frames]
    assert [event["type"] for event in events] == ["turn_started", "stage", "done"]
    assert [event["seq"] for event in events] == [1, 2, 3]
    assert len({event["turn_id"] for event in events}) == 1
    assert _terminal_count(events) == 1
    assert events[-1]["type"] == "done"
    assert closed is True
    assert finalized == [True]


async def test_iter_sse_frames_stops_at_first_terminal_event() -> None:
    finalized: list[bool] = []

    async def source() -> AsyncIterator[AgentEvent]:
        yield AgentEvent(type="error", data={"message": "bad", "kind": "Boom"})
        yield AgentEvent(type="done", data={})

    frames = await _collect_frames(
        source(), heartbeat_seconds=0, on_finalize=lambda: finalized.append(True)
    )
    events = [_decode_event(frame) for frame in frames]
    assert [event["type"] for event in events] == ["error"]
    assert events[0]["seq"] == 1
    assert _terminal_count(events) == 1
    assert finalized == [True]


async def test_iter_sse_frames_synthesizes_protocol_error_without_terminal() -> None:
    async def source() -> AsyncIterator[AgentEvent]:
        yield AgentEvent(type="turn_started", data={})
        yield AgentEvent(type="stage", data={"name": "retrieval", "status": "start"})

    frames = await _collect_frames(source(), heartbeat_seconds=0)
    events = [_decode_event(frame) for frame in frames]
    assert [event["type"] for event in events] == ["turn_started", "stage", "error"]
    assert [event["seq"] for event in events] == [1, 2, 3]
    assert events[-1]["data"] == {
        "message": "stream ended without a terminal event",
        "kind": "StreamProtocolError",
    }
    assert _terminal_count(events) == 1


async def test_iter_sse_frames_converts_producer_exception_to_error() -> None:
    async def source() -> AsyncIterator[AgentEvent]:
        yield AgentEvent(type="stage", data={"name": "retrieval", "status": "start"})
        raise RuntimeError("producer exploded")

    frames = await _collect_frames(source(), heartbeat_seconds=0)
    events = [_decode_event(frame) for frame in frames]
    assert [event["type"] for event in events] == ["stage", "error"]
    assert events[-1]["seq"] == 2
    assert events[-1]["data"] == {"message": "producer exploded", "kind": "RuntimeError"}
    assert _terminal_count(events) == 1


async def test_iter_sse_frames_emits_heartbeat_while_waiting() -> None:
    gate = asyncio.Event()

    async def source() -> AsyncIterator[AgentEvent]:
        await gate.wait()
        yield AgentEvent(type="done", data={"mode": "query"})

    stream = iter_sse_frames(source(), turn_id="turn-test", heartbeat_seconds=0.02)
    try:
        first = await asyncio.wait_for(anext(stream), timeout=2)
        second = await asyncio.wait_for(anext(stream), timeout=2)
        assert first == HEARTBEAT_FRAME
        assert second == HEARTBEAT_FRAME
        gate.set()
        remaining = [frame async for frame in stream]
    finally:
        await stream.aclose()

    events = [_decode_event(frame) for frame in remaining if not frame.startswith(":")]
    assert [event["type"] for event in events] == ["done"]
    assert events[0]["seq"] == 1  # heartbeats do not consume sequence numbers
    assert _terminal_count(events) == 1


async def test_iter_sse_frames_early_close_cancels_producer_and_finalizes() -> None:
    gate = asyncio.Event()
    cleaned = asyncio.Event()
    finalized: list[bool] = []

    async def source() -> AsyncIterator[AgentEvent]:
        try:
            yield AgentEvent(type="turn_started", data={})
            await gate.wait()
            yield AgentEvent(type="done", data={})
        finally:
            cleaned.set()

    stream = iter_sse_frames(
        source(),
        turn_id="turn-test",
        heartbeat_seconds=5.0,
        on_finalize=lambda: finalized.append(True),
    )
    try:
        first = await asyncio.wait_for(anext(stream), timeout=2)
        assert _decode_event(first)["type"] == "turn_started"
        await asyncio.wait_for(stream.aclose(), timeout=2)
    finally:
        gate.set()
        await stream.aclose()

    assert cleaned.is_set()
    assert finalized == [True]


async def test_iter_sse_frames_on_finalize_error_is_ignored() -> None:
    def explode() -> None:
        raise RuntimeError("finalizer failed")

    async def source() -> AsyncIterator[AgentEvent]:
        yield AgentEvent(type="done", data={})

    frames = await _collect_frames(source(), heartbeat_seconds=0, on_finalize=explode)
    events = [_decode_event(frame) for frame in frames]
    assert [event["type"] for event in events] == ["done"]
