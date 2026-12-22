"""Configuration tests: defaults, env loading, normalization, secrets, validation."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from pydantic import ValidationError

from virtual_ca.config import Settings, get_settings, normalize_url

ENV_EXAMPLE = Path(__file__).resolve().parents[2] / ".env.example"

_FIELD_ENV_NAMES = {name.upper() for name in Settings.model_fields}


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[arg-type]


class TestUrlNormalization:
    def test_collapses_duplicate_slashes_and_trailing_slash(self) -> None:
        raw = "https://gateway.example//api//v1//"
        assert normalize_url(raw) == "https://gateway.example/api/v1"
        assert normalize_url("https://gateway.example/api/v1") == "https://gateway.example/api/v1"

    def test_preserves_scheme_and_port(self) -> None:
        assert normalize_url("https://localhost:8443/api/") == "https://localhost:8443/api"

    def test_rejects_invalid_urls(self) -> None:
        for bad in ("", "   ", "gateway.example/api", "ftp://x/y"):
            with pytest.raises(ValueError, match="URL"):
                normalize_url(bad)

    def test_settings_apply_normalization(self) -> None:
        settings = _settings(
            embedding_api_url="https://gateway.example//api//v1//embeddings/",
            llm_base_url="https://gateway.example//api//v1//",
        )
        assert settings.embedding_api_url == "https://gateway.example/api/v1/embeddings"
        assert settings.llm_base_url == "https://gateway.example/api/v1"


class TestEnvExampleParity:
    def test_example_file_matches_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Clear ambient env vars so only the example file drives values.
        for name in list(os.environ):
            if name in _FIELD_ENV_NAMES:
                monkeypatch.delenv(name, raising=False)
        from_example = Settings(_env_file=ENV_EXAMPLE, _env_file_encoding="utf-8")
        defaults = Settings(_env_file=None)
        for field_name in Settings.model_fields:
            assert getattr(from_example, field_name) == getattr(defaults, field_name), field_name

    def test_model_defaults(self) -> None:
        settings = Settings(_env_file=None)
        assert settings.embedding_model == "local-embeddings"
        assert settings.embedding_dim == 2560
        assert settings.llm_model == "local-llm"

    def test_example_has_no_docling_vars(self) -> None:
        text = ENV_EXAMPLE.read_text(encoding="utf-8")
        assert "DOCLING" not in text

    def test_unknown_env_vars_ignored(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("TOTALLY_UNKNOWN_VAR", "x")
        settings = Settings(_env_file=None)
        assert not hasattr(settings, "totally_unknown_var")


class TestKeyFallback:
    def test_llm_key_falls_back_to_embedding_key(self) -> None:
        settings = _settings(embedding_api_key="gateway-key", llm_api_key="")
        assert settings.llm_api_key_effective == "gateway-key"
        assert settings.embedding_api_key_value == "gateway-key"

    def test_llm_key_override_wins(self) -> None:
        settings = _settings(embedding_api_key="gateway-key", llm_api_key="llm-key")
        assert settings.llm_api_key_effective == "llm-key"

    def test_secrets_are_masked(self) -> None:
        settings = _settings(embedding_api_key="super-secret", llm_api_key="llm-secret")
        rendered = repr(settings) + str(settings)
        assert "super-secret" not in rendered
        assert "llm-secret" not in rendered


class TestValidation:
    def test_removed_backend_env_vars_are_ignored(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Postgres/AGE was removed in architecture v3.2; stale env vars must not break startup.
        monkeypatch.setenv("STORAGE_BACKEND", "postgres")
        monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@localhost:5432/db")
        settings = Settings(_env_file=None)
        assert not hasattr(settings, "storage_backend")
        assert not hasattr(settings, "database_url")

    def test_stm_trigger_must_be_at_least_max_turns(self) -> None:
        with pytest.raises(ValidationError):
            _settings(stm_max_turns=8, stm_summary_trigger=7)

    def test_log_level_normalization_and_validation(self) -> None:
        assert _settings(log_level="info").log_level == "INFO"
        with pytest.raises(ValidationError):
            _settings(log_level="VERBOSE")

    def test_numeric_bounds(self) -> None:
        with pytest.raises(ValidationError):
            _settings(embedding_dim=0)
        with pytest.raises(ValidationError):
            _settings(llm_min_confidence=1.5)
        with pytest.raises(ValidationError):
            _settings(llm_temperature=3.0)
        with pytest.raises(ValidationError):
            _settings(embedding_batch_size=-1)
        with pytest.raises(ValidationError):
            _settings(stm_ttl_hours=0)

    def test_thinking_level_defaults_and_resolution(self) -> None:
        settings = _settings()
        assert settings.llm_thinking_level == "low"
        assert settings.resolve_thinking_level() == ("low", "low")
        assert settings.resolve_thinking_level("mid") == ("mid", "high")
        assert settings.resolve_thinking_level("high") == ("high", "max")
        assert settings.llm_reasoning_effort == "low"
        assert settings.thinking_level_options() == [
            {"level": "low", "label": "Low", "reasoning_effort": "low"},
            {"level": "mid", "label": "Mid", "reasoning_effort": "high"},
            {"level": "high", "label": "High", "reasoning_effort": "max"},
        ]

    def test_thinking_level_env_overrides_are_independent_of_context(self) -> None:
        settings = _settings(
            llm_context_window_tokens=65536,
            llm_thinking_level="high",
            llm_thinking_low_effort="medium",
            llm_reasoning_effort="none",
        )
        assert settings.llm_context_window_tokens == 65536
        assert settings.resolve_thinking_level() == ("high", "max")
        assert settings.resolve_thinking_level("low") == ("low", "medium")
        assert settings.llm_reasoning_effort == "none"

    def test_thinking_level_validation(self) -> None:
        for bad in (
            {"llm_thinking_level": "max"},
            {"llm_thinking_low_effort": "bogus"},
            {"llm_reasoning_effort": "bogus"},
        ):
            with pytest.raises(ValidationError):
                _settings(**bad)
        settings = _settings()
        with pytest.raises(ValueError, match="thinking_level"):
            settings.resolve_thinking_level("bogus")  # type: ignore[arg-type]

    def test_serving_max_tool_calls_defaults_and_bounds(self) -> None:
        assert _settings().serving_max_tool_calls == 4
        assert _settings(serving_max_tool_calls=0).serving_max_tool_calls == 0
        assert _settings(serving_max_tool_calls=9).serving_max_tool_calls == 9
        with pytest.raises(ValidationError):
            _settings(serving_max_tool_calls=-1)

    def test_learn_mode_enum(self) -> None:
        assert _settings(learn_llm_mode="off").learn_llm_mode == "off"
        with pytest.raises(ValidationError):
            _settings(learn_llm_mode="sometimes")

    def test_web_ui_settings_defaults_and_bounds(self) -> None:
        settings = _settings()
        assert settings.web_host == "127.0.0.1"
        assert settings.web_port == 8000
        assert settings.web_allow_thinking is False
        custom = _settings(web_host="0.0.0.0", web_port=8765, web_allow_thinking=True)
        assert custom.web_host == "0.0.0.0"
        assert custom.web_port == 8765
        assert custom.web_allow_thinking is True
        for bad in ({"web_port": 0}, {"web_port": 65536}, {"web_host": ""}):
            with pytest.raises(ValidationError):
                _settings(**bad)

    def test_mcp_settings_defaults_and_bounds(self) -> None:
        settings = _settings()
        assert settings.mcp_host == "127.0.0.1"
        assert settings.mcp_port == 8001
        assert settings.mcp_allowed_hosts == ""
        assert settings.mcp_allowed_origins == ""
        custom = _settings(
            mcp_host="0.0.0.0",
            mcp_port=8765,
            mcp_allowed_hosts="kb.internal",
            mcp_allowed_origins="https://kb.internal",
        )
        assert custom.mcp_host == "0.0.0.0"
        assert custom.mcp_port == 8765
        assert custom.mcp_allowed_hosts == "kb.internal"
        assert custom.mcp_allowed_origins == "https://kb.internal"
        for bad in ({"mcp_port": 0}, {"mcp_port": 65536}, {"mcp_host": ""}):
            with pytest.raises(ValidationError):
                _settings(**bad)


class TestPathHelpers:
    def test_derived_paths(self) -> None:
        settings = _settings(local_kb_dir="data/kb", stm_db_path="data/sessions.db")
        assert settings.chroma_dir == Path("data/kb/chroma")
        assert settings.graph_path == Path("data/kb/graph.json")
        assert settings.fts_db_path == Path("data/kb/fts.db")
        assert settings.session_db_path == Path("data/sessions.db")


class TestGetSettings:
    def test_cached_instance(self) -> None:
        first = get_settings()
        second = get_settings()
        assert first is second
        get_settings.cache_clear()
        try:
            third = get_settings()
            assert third is not first
        finally:
            get_settings.cache_clear()
