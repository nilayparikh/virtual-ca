"""ServingAgent streaming tests: event order, thinking gate, repair, cancellation."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.unit.serving.helpers import (
    build_serving_kb,
    identify_serving_prompt,
    make_lexical_embeddings,
    make_settings,
    make_streaming_serving_llm,
)
from virtual_ca.clients.llm import LLMDisabledError
from virtual_ca.serving.agent import ServingAgent
from virtual_ca.serving.events import AgentEvent

REASONING = "internal reasoning that must not leak"
GOOD_ANSWER = "Section 15 allows a deduction under the new regime [ITA_2025:SEC:15]."
BAD_CITATION_ANSWER = "Section 15 allows a deduction [ITA_2025:SEC:999]."


def _draft(events: list[AgentEvent]) -> str:
    draft = ""
    for event in events:
        if event.type == "answer_reset":
            draft = ""
        elif event.type == "answer_delta":
            draft += str(event.data.get("text", ""))
    return draft


def _types(events: list[AgentEvent]) -> list[str]:
    return [event.type for event in events]


async def test_ask_stream_direct_answer_event_order_and_done(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="streamdirect")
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
    agent = ServingAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_lexical_embeddings(settings),
    )
    events = [
        event
        async for event in agent.ask_stream(
            "What deduction does section 15 allow?", session_id="sess-stream"
        )
    ]

    types = _types(events)
    assert types[0] == "turn_started"
    assert types[-1] == "done"
    assert types.count("done") == 1
    assert "error" not in types
    assert "thinking" not in types
    assert types.count("answer_delta") > 1
    assert (
        types.index("turn_started")
        < types.index("answer_delta")
        < types.index("llm_call")
        < types.index("verification")
        < types.index("stm_update")
        < types.index("done")
    )
    # The final answer is emitted as live deltas and matches the authoritative text.
    assert _draft(events) == GOOD_ANSWER
    starts = [
        event.data["name"]
        for event in events
        if event.type == "stage" and event.data.get("status") == "start"
    ]
    assert starts == ["retrieval", "answering", "verification", "memory"]

    llm_events = [event for event in events if event.type == "llm_call"]
    assert len(llm_events) == 1
    assert llm_events[0].data["prompt_version"] == "serving_agent_system_v1"
    assert llm_events[0].data["cached"] is False
    assert llm_events[0].data["usage"]["prompt_tokens"] == 20
    assert llm_events[0].data["tool_calls"] == []

    assert calls[0]["stream"] is True
    assert "stream" not in calls[1]  # post-turn session updater stays non-streaming

    done = events[-1].data
    assert done["mode"] == "ask"
    answer_payload = done["answer"]
    assert answer_payload["answer"] == GOOD_ANSWER
    assert answer_payload["pre_repair_answer"] is None
    assert answer_payload["session_id"] == "sess-stream"
    assert answer_payload["verification"]["passed"] is True
    assert [citation["uid"] for citation in answer_payload["citations"]] == ["ITA_2025:SEC:15"]
    trace = answer_payload["trace"]
    assert trace["features"] == {"streaming": True, "thinking": False}
    assert trace["llm_calls"][0]["prompt_version"] == "serving_agent_system_v1"
    timings = trace["timings_ms"]
    assert {
        "retrieval_ms",
        "answering_ms",
        "verification_ms",
        "memory_ms",
        "total_ms",
    } <= set(timings)
    assert all(value >= 0 for value in timings.values())
    assert timings["total_ms"] >= timings["answering_ms"]

    # Reasoning never reaches the authoritative payload or persisted session.
    serialized_done = json.dumps(done)
    assert REASONING not in serialized_done
    state = storage.sessions.load("sess-stream")
    assert state is not None
    assert len(state.turns) == 2
    assert state.turns[1].content == GOOD_ANSWER
    assert REASONING not in state.model_dump_json()
    await agent.close()
    storage.close()


async def test_ask_stream_thinking_emits_ephemeral_diagnostics_only(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="streamthinking")

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            return GOOD_ANSWER
        if prompt == "session_updater_v1":
            return {}
        raise AssertionError(prompt)

    llm = make_streaming_serving_llm(settings, handler, reasoning=REASONING, chunk_size=10)
    agent = ServingAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_lexical_embeddings(settings),
    )
    events = [
        event
        async for event in agent.ask_stream(
            "What deduction does section 15 allow?",
            session_id="sess-thinking",
            thinking=True,
        )
    ]
    thinking_events = [event for event in events if event.type == "thinking"]
    assert thinking_events
    assert "".join(str(event.data["text"]) for event in thinking_events) == REASONING
    assert all(event.data["call"] == 0 for event in thinking_events)
    assert all(
        event.data["prompt_version"] == "serving_agent_system_v1" for event in thinking_events
    )
    assert _draft(events) == GOOD_ANSWER

    done = events[-1]
    assert done.type == "done"
    assert done.data["answer"]["answer"] == GOOD_ANSWER
    assert done.data["answer"]["trace"]["features"] == {
        "streaming": True,
        "thinking": True,
    }
    # Ephemeral: thinking events are excluded from done/Answer/trace/session.
    assert REASONING not in json.dumps(done.data)
    state = storage.sessions.load("sess-thinking")
    assert state is not None
    assert REASONING not in state.model_dump_json()
    await agent.close()
    storage.close()


async def test_ask_stream_tool_call_emits_tool_events_and_resets_preamble(
    tmp_path: Path,
) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="streamtool")
    final = "The second proviso limits the deduction [ITA_2025:PROV:15-2]."
    preamble = "Let me check the proviso."
    calls: list[dict[str, Any]] = []

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            tool_messages = [
                message for message in payload["messages"] if message.get("role") == "tool"
            ]
            if not tool_messages:
                return {
                    "content": preamble,
                    "tool_calls": [
                        {
                            "id": "c1",
                            "name": "get_chunk",
                            "arguments": {"uid": "ITA_2025:PROV:15-2"},
                        }
                    ],
                }
            return final
        if prompt == "session_updater_v1":
            return {}
        raise AssertionError(prompt)

    llm = make_streaming_serving_llm(settings, handler, calls=calls, chunk_size=9)
    agent = ServingAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_lexical_embeddings(settings),
    )
    events = [
        event
        async for event in agent.ask_stream(
            "What does the second proviso to section 15 say?",
            session_id="sess-tool",
        )
    ]
    assert _draft(events) == final
    resets = [event for event in events if event.type == "answer_reset"]
    assert any(event.data["reason"] == "tool_call" for event in resets)
    tool_calls = [event for event in events if event.type == "tool_call"]
    assert len(tool_calls) == 1
    assert tool_calls[0].data["name"] == "get_chunk"
    assert tool_calls[0].data["arguments"] == {"uid": "ITA_2025:PROV:15-2"}
    tool_results = [event for event in events if event.type == "tool_result"]
    assert len(tool_results) == 1
    assert tool_results[0].data["error"] is None
    assert tool_results[0].data["block_count"] >= 1
    assert "ITA_2025:PROV:15-2" in tool_results[0].data["block_uids"]

    llm_events = [event for event in events if event.type == "llm_call"]
    assert len(llm_events) == 2
    assert llm_events[0].data["tool_calls"] == ["get_chunk"]
    assert llm_events[1].data["tool_calls"] == []
    assert events[-1].type == "done"
    answer_payload = events[-1].data["answer"]
    assert answer_payload["answer"] == final
    assert answer_payload["llm_calls"] == 2
    assert answer_payload["verification"]["passed"] is True
    assert answer_payload["trace"]["tools"][0]["name"] == "get_chunk"
    assert len(answer_payload["trace"]["llm_calls"]) == 2
    await agent.close()
    storage.close()


async def test_ask_stream_repair_resets_draft_and_streams_repaired_answer(
    tmp_path: Path,
) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="streamrepair")
    calls: list[dict[str, Any]] = []

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            return BAD_CITATION_ANSWER
        if prompt == "answer_repair_v1":
            return {"answer": GOOD_ANSWER}
        if prompt == "session_updater_v1":
            return {}
        raise AssertionError(prompt)

    llm = make_streaming_serving_llm(settings, handler, calls=calls, chunk_size=11)
    agent = ServingAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_lexical_embeddings(settings),
    )
    events = [
        event
        async for event in agent.ask_stream(
            "What deduction does section 15 allow?", session_id="sess-repair"
        )
    ]
    verification_events = [event for event in events if event.type == "verification"]
    assert [(event.data["stage"], event.data["passed"]) for event in verification_events] == [
        ("initial", False),
        ("final", True),
    ]
    repair_requested = [
        event
        for event in events
        if event.type == "answer_reset" and event.data["reason"] == "repair"
    ]
    assert len(repair_requested) == 1
    snapshots = [event for event in events if event.type == "answer_snapshot"]
    assert len(snapshots) == 1
    assert snapshots[0].data == {"stage": "pre_repair", "text": BAD_CITATION_ANSWER}
    snapshot_index = events.index(snapshots[0])
    # Draft before the repair equals the rejected answer; the final draft is repaired.
    repair_index = next(
        index
        for index, event in enumerate(events)
        if event.type == "answer_reset" and event.data["reason"] == "repair"
    )
    repair_start_index = next(
        index
        for index, event in enumerate(events)
        if event.type == "stage"
        and event.data.get("name") == "repair"
        and event.data.get("status") == "start"
    )
    assert repair_start_index < snapshot_index < repair_index
    assert _draft(events[:repair_index]) == BAD_CITATION_ANSWER
    assert _draft(events) == GOOD_ANSWER
    llm_events = [event for event in events if event.type == "llm_call"]
    assert [event.data["prompt_version"] for event in llm_events] == [
        "serving_agent_system_v1",
        "answer_repair_v1",
    ]
    # Repair calls stay non-streaming unless thinking diagnostics are requested.
    assert "stream" not in calls[1]
    assert identify_serving_prompt(calls[1]) == "answer_repair_v1"

    done = events[-1].data["answer"]
    assert done["answer"] == GOOD_ANSWER
    assert done["pre_repair_answer"] == BAD_CITATION_ANSWER
    assert [citation["uid"] for citation in done["citations"]] == ["ITA_2025:SEC:15"]
    assert done["llm_calls"] == 2
    assert done["trace"]["repairs"] == 1
    assert len(done["trace"]["llm_calls"]) == 2
    assert done["trace"]["llm_calls"][1]["prompt_version"] == "answer_repair_v1"
    await agent.close()
    storage.close()


async def test_ask_stream_repair_nonstreaming_still_emits_snapshot_and_done_field(
    tmp_path: Path,
) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="streamrepairnostream")
    calls: list[dict[str, Any]] = []

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            return BAD_CITATION_ANSWER
        if prompt == "answer_repair_v1":
            return {"answer": GOOD_ANSWER}
        if prompt == "session_updater_v1":
            return {}
        raise AssertionError(prompt)

    llm = make_streaming_serving_llm(settings, handler, calls=calls, chunk_size=10)
    agent = ServingAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_lexical_embeddings(settings),
    )
    events = [
        event
        async for event in agent.ask_stream(
            "What deduction does section 15 allow?",
            session_id="sess-repair-nostream",
            stream=False,
        )
    ]
    types = _types(events)
    assert "answer_delta" not in types
    assert "answer_reset" not in types
    snapshots = [event for event in events if event.type == "answer_snapshot"]
    assert len(snapshots) == 1
    assert snapshots[0].data == {"stage": "pre_repair", "text": BAD_CITATION_ANSWER}
    done = events[-1].data["answer"]
    assert done["answer"] == GOOD_ANSWER
    assert done["pre_repair_answer"] == BAD_CITATION_ANSWER
    assert events[-1].type == "done"
    await agent.close()
    storage.close()


async def test_ask_stream_repair_reasoning_excludes_pre_repair_snapshot(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="streamrepairthink")
    calls: list[dict[str, Any]] = []

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            return BAD_CITATION_ANSWER
        if prompt == "answer_repair_v1":
            return {"answer": GOOD_ANSWER}
        if prompt == "session_updater_v1":
            return {}
        raise AssertionError(prompt)

    llm = make_streaming_serving_llm(
        settings, handler, calls=calls, reasoning=REASONING, chunk_size=10
    )
    agent = ServingAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_lexical_embeddings(settings),
    )
    events = [
        event
        async for event in agent.ask_stream(
            "What deduction does section 15 allow?",
            session_id="sess-repair-think",
            thinking=True,
        )
    ]
    thinking_events = [event for event in events if event.type == "thinking"]
    assert {event.data["prompt_version"] for event in thinking_events} == {
        "serving_agent_system_v1",
        "answer_repair_v1",
    }
    assert _draft(events) == GOOD_ANSWER
    snapshots = [event for event in events if event.type == "answer_snapshot"]
    assert snapshots
    assert snapshots[0].data["text"] == BAD_CITATION_ANSWER
    assert REASONING not in json.dumps(snapshots[0].data)
    # The repair call itself streams reasoning only; its JSON is never answer text.
    repair_call = next(
        call for call in calls if identify_serving_prompt(call) == "answer_repair_v1"
    )
    assert repair_call["stream"] is True
    done = events[-1].data
    assert done["answer"]["answer"] == GOOD_ANSWER
    assert done["answer"]["pre_repair_answer"] == BAD_CITATION_ANSWER
    assert REASONING not in json.dumps(done)
    await agent.close()
    storage.close()


async def test_ask_stream_thinking_effort_is_reported_and_forwarded(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="streambudget")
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
    agent = ServingAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_lexical_embeddings(settings),
    )
    events = [
        event
        async for event in agent.ask_stream(
            "What deduction does section 15 allow?",
            session_id="sess-budget-stream",
            thinking=True,
            thinking_level="high",
            reasoning_effort="max",
        )
    ]
    started = next(event for event in events if event.type == "turn_started")
    assert started.data["thinking_level"] == "high"
    assert started.data["reasoning_effort"] == "max"
    assert "thinking_budget_tokens" not in started.data
    answer_payload = events[-1].data["answer"]
    trace = answer_payload["trace"]
    assert trace["thinking_level"] == "high"
    assert trace["reasoning_effort"] == "max"
    assert "thinking_budget_tokens" not in trace
    assert trace["features"] == {"streaming": True, "thinking": True}
    assert trace["model"] == settings.llm_model
    assert trace["usage"]["total_tokens"] == 60
    assert trace["usage"]["hot_path_llm_calls"] == 1
    assert trace["usage"]["updater_llm_calls"] == 1
    assert "reasoning_budget_tokens" not in calls[0]
    assert calls[0]["reasoning_effort"] == "max"
    assert calls[0]["max_tokens"] == settings.llm_max_output_tokens
    assert "reasoning_budget_tokens" not in calls[1]
    await agent.close()
    storage.close()


async def test_ask_stream_llm_disabled_yields_single_error_event(tmp_path: Path) -> None:
    settings = make_settings(llm_enabled=False)
    storage, _settings, _doc = await build_serving_kb(tmp_path, settings=settings, name="off")
    agent = ServingAgent(
        storage,
        settings=settings,
        embeddings=make_lexical_embeddings(settings),
    )
    events = [
        event
        async for event in agent.ask_stream("What does section 15 allow?", session_id="sess-off")
    ]
    assert len(events) == 1
    assert events[0].type == "error"
    assert events[0].data["kind"] == "LLMDisabledError"
    assert "disabled" in events[0].data["message"]
    assert storage.sessions.load("sess-off") is None
    with pytest.raises(LLMDisabledError):
        await agent.ask("What does section 15 allow?", session_id="sess-off")
    await agent.close()
    storage.close()


async def test_ask_stream_gateway_streaming_rejection_falls_back(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="streamfallback")
    calls: list[dict[str, Any]] = []

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            if payload.get("stream"):
                return httpx.Response(400, json={"error": {"message": "stream unsupported"}})
            return GOOD_ANSWER
        if prompt == "session_updater_v1":
            return {}
        raise AssertionError(prompt)

    llm = make_streaming_serving_llm(settings, handler, calls=calls)
    agent = ServingAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_lexical_embeddings(settings),
    )
    events = [
        event
        async for event in agent.ask_stream(
            "What deduction does section 15 allow?", session_id="sess-fallback"
        )
    ]
    assert _draft(events) == GOOD_ANSWER
    assert not [event for event in events if event.type == "answer_reset"]
    assert events[-1].type == "done"
    assert events[-1].data["answer"]["answer"] == GOOD_ANSWER
    assert events[-1].data["answer"]["verification"]["passed"] is True
    serving_calls = [
        call for call in calls if identify_serving_prompt(call) == "serving_agent_system_v1"
    ]
    assert serving_calls[0]["stream"] is True
    assert "stream" not in serving_calls[1]
    await agent.close()
    storage.close()


async def test_ask_stream_cancellation_persists_no_session(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="streamcancel")
    gate = asyncio.Event()

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            return GOOD_ANSWER
        if prompt == "session_updater_v1":
            return {}
        raise AssertionError(prompt)

    llm = make_streaming_serving_llm(
        settings,
        handler,
        reasoning="",
        pause_after=2,
        gate=gate,
    )
    agent = ServingAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_lexical_embeddings(settings),
    )
    stream = agent.ask_stream("What deduction does section 15 allow?", session_id="sess-cancel")
    saw_delta = False
    async for event in stream:
        if event.type == "answer_delta":
            saw_delta = True
            break
    assert saw_delta
    await stream.aclose()
    assert storage.sessions.load("sess-cancel") is None
    await agent.close()
    storage.close()
