"""CLI tests for query, ask, chat, and stats commands."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from tests.unit.serving.helpers import (
    build_serving_kb,
    make_lexical_embeddings,
    make_serving_llm,
)
from virtual_ca.cli import (
    build_parser,
    run_ask_command,
    run_chat_command,
    run_query_command,
    run_stats_command,
)


def test_query_ask_chat_stats_parser_flags() -> None:
    parser = build_parser()
    query = parser.parse_args(["query", "what is section 15", "--top-k", "4", "--json"])
    assert query.command == "query"
    assert query.question == "what is section 15"
    assert query.top_k == 4
    assert query.json is True
    assert query.statute is None
    assert query.session_id is None

    ask = parser.parse_args(
        [
            "ask",
            "what is section 15",
            "--session-id",
            "s1",
            "--show-trace",
            "--statute",
            "ITA_2025",
            "--max-tool-calls",
            "2",
        ]
    )
    assert ask.command == "ask"
    assert ask.session_id == "s1"
    assert ask.show_trace is True
    assert ask.statute == "ITA_2025"
    assert ask.max_tool_calls == 2

    chat = parser.parse_args(["chat", "--new-session", "--reset-session", "--max-tool-calls", "0"])
    assert chat.command == "chat"
    assert chat.new_session is True
    assert chat.reset_session is True
    assert chat.max_tool_calls == 0

    stats = parser.parse_args(["stats", "--json"])
    assert stats.command == "stats"
    assert stats.json is True


def _answer_handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
    if prompt == "serving_agent_system_v1":
        messages = payload["messages"]
        question = ""
        for message in messages:
            if message.get("role") == "user" and not str(message.get("content", "")).startswith(
                "Tool call budget"
            ):
                question = str(message.get("content", ""))
                break
        if "second proviso" in question:
            return (
                "The second proviso limits the deduction to the specified limit "
                "[ITA_2025:PROV:15-2]."
            )
        return "Section 15 allows a deduction [ITA_2025:SEC:15]."
    if prompt == "session_updater_v1":
        recent = " ".join(turn["content"] for turn in data["recent_turns"])
        if "I am an individual" in recent:
            return {
                "assessee_type": {
                    "value": "Individual",
                    "evidence_quote": "I am an individual",
                    "confidence": 0.9,
                }
            }
        return {}
    if prompt == "answer_repair_v1":
        return {"answer": "Section 15 allows a deduction [ITA_2025:SEC:15]."}
    raise AssertionError(prompt)


async def test_query_command_json_and_text_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="cliquery")
    embeddings = make_lexical_embeddings(settings)
    args = build_parser().parse_args(["query", "What does section 15 say?", "--json"])
    code = await run_query_command(args, settings, storage, embeddings=embeddings)
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["question"] == "What does section 15 say?"
    uids = [block["uid"] for block in payload["blocks"]]
    assert "ITA_2025:SEC:15" in uids
    trace = payload["trace"]
    assert trace["seed_uids"] == ["ITA_2025:SEC:15"] or "ITA_2025:SEC:15" in trace["seed_uids"]

    text_args = build_parser().parse_args(["query", "What does section 15 say?"])
    code = await run_query_command(text_args, settings, storage, embeddings=embeddings)
    assert code == 0
    out = capsys.readouterr().out
    assert "[ITA_2025:SEC:15]" in out
    assert "has_full_text=true" in out
    assert "context:" in out

    # Statute hard filter works through CLI.
    filtered_args = build_parser().parse_args(
        ["query", "deduction", "--statute", "ITA_1961", "--json"]
    )
    code = await run_query_command(filtered_args, settings, storage, embeddings=embeddings)
    assert code == 0
    filtered = json.loads(capsys.readouterr().out)
    assert all(block["statute_code"] == "ITA_1961" for block in filtered["blocks"])
    storage.close()


async def test_ask_command_json_trace_and_session(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="cliask")
    llm = make_serving_llm(settings, _answer_handler)
    embeddings = make_lexical_embeddings(settings)
    args = build_parser().parse_args(
        ["ask", "What does section 15 allow?", "--json", "--session-id", "cli-s1"]
    )
    code = await run_ask_command(args, settings, storage, llm=llm, embeddings=embeddings)
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["verification"]["passed"] is True
    assert payload["citations"][0]["uid"] == "ITA_2025:SEC:15"
    assert payload["llm_calls"] == 1
    assert payload["session_id"] == "cli-s1"
    assert payload["trace"]["hot_path_llm_calls"] == 1
    assert storage.sessions.load("cli-s1") is not None

    text_args = build_parser().parse_args(
        ["ask", "What does section 15 allow?", "--show-trace", "--session-id", "cli-s1"]
    )
    code = await run_ask_command(text_args, settings, storage, llm=llm, embeddings=embeddings)
    assert code == 0
    out = capsys.readouterr().out
    assert "verification: passed" in out
    assert "citations: ITA_2025:SEC:15" in out
    assert "trace:" in out
    assert "hot_path_llm_calls" in out
    storage.close()


async def test_chat_command_persistent_session_new_and_reset(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="clichat")
    llm = make_serving_llm(settings, _answer_handler)
    embeddings = make_lexical_embeddings(settings)
    inputs = iter(
        [
            "I am an individual. What does section 15 say?",
            "What does the second proviso say?",
            "exit",
        ]
    )
    outputs: list[str] = []
    args = build_parser().parse_args(["chat", "--session-id", "chat-1"])
    code = await run_chat_command(
        args,
        settings,
        storage,
        llm=llm,
        embeddings=embeddings,
        input_fn=lambda _prompt: next(inputs),
        output_fn=outputs.append,
    )
    assert code == 0
    joined = "\n".join(outputs)
    assert "chatting in session chat-1" in joined
    assert "ITA_2025:SEC:15" in joined
    assert "ITA_2025:PROV:15-2" in joined
    state = storage.sessions.load("chat-1")
    assert state is not None
    assert len(state.turns) == 4
    assert state.profile.assessee_type is not None
    assert state.profile.assessee_type.value == "Individual"

    # --reset-session deletes the selected session before chatting.
    outputs.clear()
    reset_inputs = iter(["exit"])
    reset_args = build_parser().parse_args(["chat", "--session-id", "chat-1", "--reset-session"])
    code = await run_chat_command(
        reset_args,
        settings,
        storage,
        llm=llm,
        embeddings=embeddings,
        input_fn=lambda _prompt: next(reset_inputs),
        output_fn=outputs.append,
    )
    assert code == 0
    assert "session chat-1 reset" in "\n".join(outputs)
    assert storage.sessions.load("chat-1") is None

    # --new-session prints a fresh session id.
    outputs.clear()
    new_inputs = iter(["exit"])
    new_args = build_parser().parse_args(["chat", "--new-session"])
    code = await run_chat_command(
        new_args,
        settings,
        storage,
        llm=llm,
        embeddings=embeddings,
        input_fn=lambda _prompt: next(new_inputs),
        output_fn=outputs.append,
    )
    assert code == 0
    assert any(line.startswith("session: sess-") for line in outputs)


async def test_chat_command_eof_and_error_handling(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    storage, settings, _doc = await build_serving_kb(tmp_path, name="clieof")
    llm = make_serving_llm(settings, _answer_handler)
    embeddings = make_lexical_embeddings(settings)

    def eof_input(_prompt: str) -> str:
        raise EOFError

    args = build_parser().parse_args(["chat"])
    code = await run_chat_command(
        args,
        settings,
        storage,
        llm=llm,
        embeddings=embeddings,
        input_fn=eof_input,
        output_fn=lambda _line: None,
    )
    assert code == 0
    storage.close()


def test_stats_command_json_and_text(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    storage, _settings, _doc = asyncio.run(build_serving_kb(tmp_path, name="clistats"))
    args = build_parser().parse_args(["stats", "--json"])
    code = run_stats_command(args, storage)
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["documents"] == 1
    assert payload["chunks"] == storage.fts.count()
    assert payload["vectors"] == storage.vector.count()
    assert payload["sections"] >= 6
    assert payload["rules"] >= 1
    assert payload["forms"] >= 1
    assert payload["table_facts"] >= 1
    assert payload["memory_notes"] >= 2
    assert payload["concepts"] >= 1
    assert payload["nodes"] > 0
    assert payload["edges"] > 0

    text_code = run_stats_command(build_parser().parse_args(["stats"]), storage)
    assert text_code == 0
    out = capsys.readouterr().out
    assert "documents: 1" in out
    assert "sections:" in out
    assert "memory_notes:" in out
    storage.close()
