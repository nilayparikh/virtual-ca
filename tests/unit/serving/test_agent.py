"""ServingAgent end-to-end tests: hot path, tools, repair, STM, multi-turn."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.unit.serving.helpers import (
    build_nested_section_kb,
    build_serving_kb,
    identify_serving_prompt,
    make_lexical_embeddings,
    make_serving_llm,
    make_settings,
)
from virtual_ca.clients.llm import LLMDisabledError
from virtual_ca.models import QueryRequest, utcnow
from virtual_ca.serving.agent import ServingAgent


def _first_question(payload: dict[str, Any]) -> str:
    for message in payload.get("messages", []):
        if message.get("role") == "user":
            content = str(message.get("content", ""))
            if not content.startswith("Tool call budget"):
                return content
    return ""


def _prompts(calls: list[dict[str, Any]]) -> list[str]:
    return [identify_serving_prompt(call) for call in calls]


async def test_query_mode_context_only_no_llm(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="query")
    embeddings = make_lexical_embeddings(settings)
    agent = ServingAgent(storage, settings=settings, embeddings=embeddings)
    result = await agent.query("What does section 15 say?")
    uids = [block.uid for block in result.blocks]
    assert "ITA_2025:SEC:15" in uids
    assert "ITA_2025:PROV:15-1" in uids
    assert (
        result.trace["seed_uids"] == ["ITA_2025:SEC:15"]
        or "ITA_2025:SEC:15" in result.trace["seed_uids"]
    )
    assert "extraction" in result.trace
    # QueryRequest model remains valid for callers.
    request = QueryRequest(question="What does section 15 say?", top_k=4)
    assert request.question
    await agent.close()
    storage.close()


async def test_ask_direct_answer_hot_path_and_post_turn_updater(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="direct")
    calls: list[dict[str, Any]] = []

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            system_content = str(payload["messages"][0]["content"])
            assert '<context_block uid="ITA_2025:SEC:15"' in system_content
            assert 'effective_date="2026-04-01"' in system_content
            return (
                "Section 15 allows a deduction for payments under the new regime [ITA_2025:SEC:15]."
            )
        if prompt == "session_updater_v1":
            assert data["summary_required"] is False
            assert any("I am an individual" in turn["content"] for turn in data["recent_turns"])
            return {
                "assessee_type": {
                    "value": "Individual",
                    "evidence_quote": "I am an individual",
                    "confidence": 0.9,
                }
            }
        raise AssertionError(f"unexpected prompt {prompt}")

    llm = make_serving_llm(settings, handler, calls=calls)
    agent = ServingAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_lexical_embeddings(settings),
    )
    answer = await agent.ask(
        "I am an individual. What deduction does section 15 allow?",
        session_id="sess-direct",
    )
    assert answer.verification.passed is True
    assert answer.pre_repair_answer is None
    assert [c.uid for c in answer.citations] == ["ITA_2025:SEC:15"]
    assert answer.llm_calls == 1  # hot path only (updater after answer excluded)
    assert answer.trace["hot_path_llm_calls"] == 1
    assert answer.trace["updater_llm_calls"] == 1
    assert answer.trace["repairs"] == 0
    assert answer.trace["tools"] == []
    assert answer.session_id == "sess-direct"
    assert _prompts(calls) == ["serving_agent_system_v1", "session_updater_v1"]
    assert "assessee_type" in answer.stm_delta["applied_slots"]
    assert answer.stm_delta["profile"]["assessee_type"]["value"] == "Individual"
    assert answer.stm_delta["working_memory"]["active_section"] == "ITA_2025:SEC:15"
    assert "internal reasoning" not in answer.answer

    # Session persisted with profile, turns, and working memory.
    state = storage.sessions.load("sess-direct")
    assert state is not None
    assert state.profile.assessee_type is not None
    assert state.profile.assessee_type.value == "Individual"
    assert len(state.turns) == 2
    assert state.turns[0].role == "user"
    assert state.turns[1].cited_uids == ["ITA_2025:SEC:15"]
    assert state.active_context.active_section == "ITA_2025:SEC:15"
    assert state.active_context.active_mapping is not None
    assert state.active_context.active_mapping.mapping_type == "direct"
    await agent.close()
    storage.close()


async def test_ask_tool_call_continuation_hot_path_two_calls(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="toolcall")
    calls: list[dict[str, Any]] = []

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            tool_messages = [
                message for message in payload["messages"] if message.get("role") == "tool"
            ]
            if not tool_messages:
                return {
                    "tool_calls": [
                        {
                            "id": "c1",
                            "name": "get_chunk",
                            "arguments": {"uid": "ITA_2025:PROV:15-2"},
                        }
                    ]
                }
            # Validate the tool message carries has_full_text and blocks.
            assert "has_full_text" in tool_messages[0]["content"]
            return (
                "The second proviso limits the deduction to the specified limit "
                "[ITA_2025:PROV:15-2]. Section 15 allows the deduction [ITA_2025:SEC:15]."
            )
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
    answer = await agent.ask("What does the second proviso to section 15 say?")
    assert answer.verification.passed is True
    assert answer.llm_calls == 2  # tool-calling call + final answer call
    assert [entry["name"] for entry in answer.trace["tools"]] == ["get_chunk"]
    assert "ITA_2025:PROV:15-2" in answer.trace["tools"][0]["block_uids"]
    assert "ITA_2025:SEC:15" in answer.trace["tools"][0]["block_uids"]
    block_uids = {block.uid for block in answer.blocks}
    assert "ITA_2025:PROV:15-2" in block_uids
    assert "ITA_2025:SEC:15" in block_uids
    assert _prompts(calls) == [
        "serving_agent_system_v1",
        "serving_agent_system_v1",
        "session_updater_v1",
    ]
    # Assistant tool_calls message precedes the tool result message.
    second_payload = calls[1]
    roles = [message["role"] for message in second_payload["messages"]]
    assert roles[-2:] == ["assistant", "tool"]
    await agent.close()
    storage.close()


async def test_ask_repair_on_hard_failure_once(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="repair")
    calls: list[dict[str, Any]] = []
    repair_payloads: list[dict[str, Any]] = []

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            return "Section 15 allows a deduction [ITA_2025:SEC:999]."
        if prompt == "answer_repair_v1":
            repair_payloads.append(data)
            return {"answer": "Section 15 allows a deduction [ITA_2025:SEC:15]."}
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
    answer = await agent.ask("What does section 15 allow?")
    assert answer.verification.passed is True
    assert answer.answer == "Section 15 allows a deduction [ITA_2025:SEC:15]."
    assert answer.pre_repair_answer == "Section 15 allows a deduction [ITA_2025:SEC:999]."
    assert [c.uid for c in answer.citations] == ["ITA_2025:SEC:15"]
    assert answer.llm_calls == 2  # agent call + one repair call
    assert answer.trace["repairs"] == 1
    assert _prompts(calls) == [
        "serving_agent_system_v1",
        "answer_repair_v1",
        "session_updater_v1",
    ]
    assert repair_payloads
    repair_failure_codes = [entry["code"] for entry in repair_payloads[0]["failures"]]
    assert "unknown_citation" in repair_failure_codes
    repair_blocks = {entry["uid"]: entry for entry in repair_payloads[0]["verified_context_blocks"]}
    assert repair_blocks["ITA_2025:SEC:15"]["effective_date"] == "2026-04-01"
    await agent.close()
    storage.close()


async def test_ask_repair_still_failing_returns_best_effort(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="repairfail")
    calls: list[dict[str, Any]] = []

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            return "Section 15 allows a deduction [ITA_2025:SEC:999]."
        if prompt == "answer_repair_v1":
            return {"answer": "Still unsupported [ITA_2025:SEC:999]."}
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
    failed = await agent.ask("What does section 15 allow?")
    assert failed.verification.passed is False
    assert failed.answer == "Still unsupported [ITA_2025:SEC:999]."
    assert failed.pre_repair_answer == "Section 15 allows a deduction [ITA_2025:SEC:999]."
    assert failure_codes(failed) == ["unknown_citation"]
    assert failed.llm_calls == 2
    assert failed.trace["repairs"] == 1
    assert _prompts(calls) == [
        "serving_agent_system_v1",
        "answer_repair_v1",
        "session_updater_v1",
    ]
    assert any("verification failed after repair" in warning for warning in failed.warnings)
    await agent.close()
    storage.close()


async def test_ask_repair_invalid_json_is_not_returned_or_raw(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="repairinvalid")
    calls: list[dict[str, Any]] = []
    draft = "Section 15 allows a deduction [ITA_2025:SEC:999]."

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            return draft
        if prompt == "answer_repair_v1":
            return '{"answer": "Section 15 allows a deduction [ITA_2025:SEC:15]"'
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
    failed = await agent.ask("What does section 15 allow?")
    assert failed.answer == draft
    assert failed.pre_repair_answer == draft
    assert '{"answer"' not in failed.answer
    assert any("invalid JSON" in warning for warning in failed.warnings)
    assert failed.trace["repairs"] == 1
    repair_call = next(
        call for call in calls if identify_serving_prompt(call) == "answer_repair_v1"
    )
    assert repair_call["max_tokens"] == settings.llm_max_output_tokens >= 4096
    await agent.close()
    storage.close()


async def test_ask_repair_truncated_response_is_not_adopted(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="repairlength")
    calls: list[dict[str, Any]] = []
    draft = "Section 15 allows a deduction [ITA_2025:SEC:999]."

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            return draft
        if prompt == "answer_repair_v1":
            return httpx.Response(
                200,
                json={
                    "model": payload["model"],
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": '{"answer": "Section 15 allows a deduction',
                                "reasoning_content": "internal reasoning",
                            },
                            "finish_reason": "length",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 20,
                        "completion_tokens": 4096,
                        "prompt_tokens_details": {"cached_tokens": 0},
                    },
                },
            )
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
    failed = await agent.ask("What does section 15 allow?")
    assert failed.answer == draft
    assert failed.pre_repair_answer == draft
    assert any("truncated" in warning for warning in failed.warnings)
    assert failed.trace["repairs"] == 1
    await agent.close()
    storage.close()


def failure_codes(answer: Any) -> list[str]:
    return [failure.code for failure in answer.verification.hard_failures]


async def test_ask_mapping_and_stub_disclosure_flow(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="mappingflow")
    calls: list[dict[str, Any]] = []
    stage = {"serving": 0}

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            stage["serving"] += 1
            if stage["serving"] == 1:
                # Missing both mapping status ("split") and stub disclosure.
                return "Section 20 corresponds to old sections [ITA_2025:SEC:20] [ITA_1961:SEC:20]."
            return (
                "Section 20 is a split mapping corresponding to old sections 20 and 21; "
                "the full 1961 statutory text is not yet loaded in KB "
                "[ITA_2025:SEC:20] [ITA_1961:SEC:20] [ITA_1961:SEC:21]."
            )
        if prompt == "answer_repair_v1":
            return {
                "answer": (
                    "Section 20 is a split mapping corresponding to old sections 20 and 21; "
                    "the full 1961 statutory text is not yet loaded in KB "
                    "[ITA_2025:SEC:20] [ITA_1961:SEC:20] [ITA_1961:SEC:21]."
                )
            }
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
    answer = await agent.ask("How does section 20 map to the 1961 Act?")
    assert answer.verification.passed is True
    assert "split" in answer.answer
    assert "not yet loaded" in answer.answer
    assert answer.trace["repairs"] == 1
    assert "ITA_2025:SEC:20" in {block.uid for block in answer.blocks}
    # Old-law stubs are hydrated via expansion and marked has_full_text=false.
    old_blocks = [block for block in answer.blocks if block.uid.startswith("ITA_1961:")]
    assert old_blocks
    assert all(not block.has_full_text for block in old_blocks)
    await agent.close()
    storage.close()


async def test_ask_multi_turn_stm_profile_and_second_proviso(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="multiturn")
    calls: list[dict[str, Any]] = []

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            question = _first_question(payload)
            system = str(payload["messages"][0]["content"])
            if "second proviso" in question:
                assert "assessee_type: Individual" in system
                assert "active_section: ITA_2025:SEC:15" in system
                assert "last_provisos: ITA_2025:PROV:15-1, ITA_2025:PROV:15-2" in system
                return (
                    "The second proviso limits the deduction to the specified limit "
                    "[ITA_2025:PROV:15-2]."
                )
            return "Section 15 allows a deduction [ITA_2025:SEC:15]."
        if prompt == "session_updater_v1":
            recent = " ".join(turn["content"] for turn in data["recent_turns"])
            if "I am an individual" in recent and "new regime" in recent:
                return {
                    "assessee_type": {
                        "value": "Individual",
                        "evidence_quote": "I am an individual",
                        "confidence": 0.95,
                    },
                    "tax_regime": {
                        "value": "New",
                        "evidence_quote": "new regime",
                        "confidence": 0.9,
                    },
                    "assessment_year": {
                        "value": "AY 2026-27",
                        "evidence_quote": "AY 2026-27",
                        "confidence": 0.9,
                    },
                }
            return {}
        raise AssertionError(prompt)

    llm = make_serving_llm(settings, handler, calls=calls)
    agent = ServingAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_lexical_embeddings(settings),
    )
    turn1 = await agent.ask(
        "I am an individual under the new regime for AY 2026-27. What deduction does section 15 allow?",
        session_id="multi",
    )
    assert turn1.verification.passed is True
    assert turn1.llm_calls == 1
    state = storage.sessions.load("multi")
    assert state is not None
    assert state.profile.tax_regime is not None
    assert state.profile.tax_regime.value == "New"
    assert state.profile.assessment_year is not None
    assert state.profile.assessment_year.value == "AY 2026-27"
    assert state.active_context.last_provisos == [
        "ITA_2025:PROV:15-1",
        "ITA_2025:PROV:15-2",
    ]

    calls.clear()
    turn2 = await agent.ask("What does the second proviso say?", session_id="multi")
    assert turn2.verification.passed is True
    assert [c.uid for c in turn2.citations] == ["ITA_2025:PROV:15-2"]
    assert "ITA_2025:PROV:15-2" in turn2.trace["retrieval"]["seed_uids"]
    assert "ITA_2025:SEC:15" in {block.uid for block in turn2.blocks}
    assert turn2.llm_calls == 1
    assert _prompts(calls) == ["serving_agent_system_v1", "session_updater_v1"]
    state2 = storage.sessions.load("multi")
    assert state2 is not None
    assert len(state2.turns) == 4
    assert state2.profile.assessee_type is not None
    assert state2.profile.assessee_type.value == "Individual"
    await agent.close()
    storage.close()


async def test_ask_rolling_summary_via_session_updater(tmp_path: Path) -> None:
    settings = make_settings(stm_max_turns=2, stm_summary_trigger=4)
    storage, settings, _doc = await build_serving_kb(tmp_path, settings=settings, name="summary")
    calls: list[dict[str, Any]] = []
    updater_payloads: list[dict[str, Any]] = []

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            return "Section 15 allows a deduction [ITA_2025:SEC:15]."
        if prompt == "session_updater_v1":
            updater_payloads.append(data)
            if data["summary_required"]:
                assert data["older_turns_to_summarize"]
                assert len(data["recent_turns"]) == 2
                return {"rolling_summary": "Earlier turns asked about the section 15 deduction."}
            return {}
        raise AssertionError(prompt)

    llm = make_serving_llm(settings, handler, calls=calls)
    agent = ServingAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_lexical_embeddings(settings),
    )
    for index in range(3):
        answer = await agent.ask(
            f"Question {index} about section 15 deduction", session_id="sumsess"
        )
        assert answer.verification.passed is True
        if index < 2:
            assert answer.stm_delta["summary_updated"] is False
        else:
            assert answer.stm_delta["summary_updated"] is True
            assert answer.trace["stm"]["summary_required"] is True
    state = storage.sessions.load("sumsess")
    assert state is not None
    assert state.rolling_summary == "Earlier turns asked about the section 15 deduction."
    assert state.summary_through_turn == 3
    assert [turn.turn_index for turn in state.turns] == [4, 5]
    assert len(updater_payloads) == 3
    assert updater_payloads[-1]["summary_required"] is True
    await agent.close()
    storage.close()


async def test_session_updater_failure_falls_back_to_regex_and_deterministic_summary(
    tmp_path: Path,
) -> None:
    settings = make_settings(stm_max_turns=2, stm_summary_trigger=4)
    storage, settings, _doc = await build_serving_kb(
        tmp_path, settings=settings, name="updaterfail"
    )

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            return "Section 15 allows a deduction [ITA_2025:SEC:15]."
        if prompt == "session_updater_v1":
            return "not json at all"
        raise AssertionError(prompt)

    llm = make_serving_llm(settings, handler)
    agent = ServingAgent(
        storage,
        settings=settings,
        llm=llm,
        embeddings=make_lexical_embeddings(settings),
    )
    for _index in range(3):
        answer = await agent.ask(
            "I am a company under the old regime for AY 2025-26. Question about section 15.",
            session_id="fallback",
        )
        assert answer.verification.passed is True
    state = storage.sessions.load("fallback")
    assert state is not None
    # Deterministic regex fallback still captured the explicit profile facts.
    assert state.profile.assessee_type is not None
    assert state.profile.assessee_type.value == "Company"
    assert state.profile.tax_regime is not None
    assert state.profile.tax_regime.value == "Old"
    # Deterministic rolling summary produced when the updater call fails.
    assert state.rolling_summary is not None
    assert "Question about section 15" in state.rolling_summary
    assert [turn.turn_index for turn in state.turns] == [4, 5]
    assert any("session updater fallback used" in warning for warning in answer.warnings)
    await agent.close()
    storage.close()


async def test_ask_thinking_effort_applies_to_answer_calls_not_updater(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="thinking")
    calls: list[dict[str, Any]] = []

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            return "Section 15 allows a deduction [ITA_2025:SEC:15]."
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
    with pytest.raises(ValueError, match="thinking_level"):
        await agent.ask("What does section 15 allow?", thinking_level="bogus")
    with pytest.raises(ValueError, match="reasoning_effort"):
        await agent.ask("What does section 15 allow?", reasoning_effort="bogus")
    assert calls == []

    answer = await agent.ask(
        "What does section 15 allow?",
        session_id="sess-thinking",
        thinking_level="high",
        reasoning_effort="max",
    )
    assert answer.trace["thinking_level"] == "high"
    assert answer.trace["reasoning_effort"] == "max"
    assert "thinking_budget_tokens" not in answer.trace
    assert answer.trace["features"] == {"streaming": False, "thinking": False}
    assert answer.trace["model"] == settings.llm_model
    assert answer.trace["usage"] == {
        "prompt_tokens": 40,
        "completion_tokens": 20,
        "total_tokens": 60,
        "cached_tokens": 0,
        "llm_calls": 2,
        "hot_path_llm_calls": 1,
        "updater_llm_calls": 1,
    }
    serving_call = next(
        call for call in calls if identify_serving_prompt(call) == "serving_agent_system_v1"
    )
    assert "reasoning_budget_tokens" not in serving_call
    assert serving_call["reasoning_effort"] == "max"
    assert serving_call["max_tokens"] == settings.llm_max_output_tokens
    updater_call = next(
        call for call in calls if identify_serving_prompt(call) == "session_updater_v1"
    )
    assert "reasoning_budget_tokens" not in updater_call
    assert updater_call["reasoning_effort"] == settings.llm_reasoning_effort
    assert updater_call["max_tokens"] == 1024
    await agent.close()
    storage.close()


async def test_ask_max_tool_calls_config_override_and_prompt(tmp_path: Path) -> None:
    configured = make_settings(serving_max_tool_calls=6)
    storage, settings, _doc = await build_serving_kb(
        tmp_path, settings=configured, name="maxtoolcalls"
    )
    calls: list[dict[str, Any]] = []

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            return "Section 15 allows a deduction [ITA_2025:SEC:15]."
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
    configured_answer = await agent.ask("What does section 15 allow?")
    assert configured_answer.trace["max_tool_calls"] == 6
    assert "at most 6 tool calls" in calls[0]["messages"][0]["content"]

    calls.clear()
    overridden = await agent.ask("What does section 15 allow?", max_tool_calls=0)
    assert overridden.trace["max_tool_calls"] == 0
    assert "at most 0 tool calls" in calls[0]["messages"][0]["content"]
    assert "tools" not in calls[0]

    calls.clear()
    raised_budget = await agent.ask("What does section 15 allow?", max_tool_calls=9)
    assert raised_budget.trace["max_tool_calls"] == 9
    assert "at most 9 tool calls" in calls[0]["messages"][0]["content"]
    assert "tools" in calls[0]

    with pytest.raises(ValueError, match="max_tool_calls"):
        await agent.ask("What does section 15 allow?", max_tool_calls=-1)
    with pytest.raises(ValueError, match="max_tool_calls"):
        await agent.ask("What does section 15 allow?", max_tool_calls=True)
    await agent.close()
    storage.close()


async def test_ask_title_only_section_context_includes_nested_clause_without_tools(
    tmp_path: Path,
) -> None:
    storage, settings = build_nested_section_kb(tmp_path, name="nested_ask")
    calls: list[dict[str, Any]] = []

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            system = str(payload["messages"][0]["content"])
            assert 'uid="ITA_2025:SEC:156"' in system
            assert 'uid="ITA_2025:SUB:156-2-b"' in system
            assert "marginal relief" in system
            return (
                "Under section 156, marginal relief limits tax payable to the excess over "
                "twelve lakh rupees [ITA_2025:SUB:156-2-b]."
            )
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
        "What rebate applies under section 156 when total income exceeds twelve lakh?",
        max_tool_calls=0,
    )
    assert answer.verification.passed is True
    assert answer.trace["tools"] == []
    assert answer.trace["max_tool_calls"] == 0
    assert [citation.uid for citation in answer.citations] == ["ITA_2025:SUB:156-2-b"]
    assert _prompts(calls) == ["serving_agent_system_v1", "session_updater_v1"]
    await agent.close()
    storage.close()


async def test_ask_session_isolation_expiry_and_llm_disabled(tmp_path: Path) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="isolation")

    def handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        if prompt == "serving_agent_system_v1":
            return "Section 15 allows a deduction [ITA_2025:SEC:15]."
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
    await agent.ask("I am an individual. Tell me about section 15.", session_id="iso-1")
    await agent.ask("Tell me about section 15.", session_id="iso-2")
    s1 = storage.sessions.load("iso-1")
    s2 = storage.sessions.load("iso-2")
    assert s1 is not None
    assert s2 is not None
    assert s1.profile.assessee_type is not None
    assert s1.profile.assessee_type.value == "Individual"
    assert s2.profile.assessee_type is None  # session isolation, no leakage

    # Expired session is treated as absent (fresh session created).
    s2.expires_at = utcnow() - timedelta(hours=1)
    storage.sessions.save(s2)
    result = await agent.ask("Tell me about section 15.", session_id="iso-2")
    assert result.verification.passed is True
    refreshed = storage.sessions.load("iso-2")
    assert refreshed is not None
    assert refreshed.profile.assessee_type is None
    assert len(refreshed.turns) == 2
    await agent.close()

    disabled_settings = make_settings(llm_enabled=False)
    disabled = ServingAgent(
        storage,
        settings=disabled_settings,
        embeddings=make_lexical_embeddings(disabled_settings),
    )
    with pytest.raises(LLMDisabledError):
        await disabled.ask("What does section 15 say?")
    await disabled.close()
    storage.close()
