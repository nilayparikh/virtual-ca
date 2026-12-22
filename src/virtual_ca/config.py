"""Application configuration loaded from environment variables / ``.env``.

All settings are defined here with pydantic-settings. No URL or credential is
hardcoded elsewhere in the package; copy ``.env.example`` to ``.env`` and fill in
secrets. ``.env`` is git-ignored.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit, urlunsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
_MULTI_SLASH = re.compile(r"/{2,}")

# Thinking-budget presets offered by the local web UI (tokens, passed to the
# gateway as ``reasoning_budget_tokens``). MAX equals the default model context.
THINKING_BUDGET_PRESETS: tuple[int, ...] = (65536, 98304, 131072, 196608, 262144)
DEFAULT_THINKING_BUDGET_TOKENS: int = 65536


def normalize_url(url: str) -> str:
    """Normalize an HTTP(S) URL: collapse duplicate path slashes, drop trailing slash.

    Raises:
        ValueError: if the URL is empty, lacks an http(s) scheme or a host.
    """
    raw = url.strip()
    if not raw:
        raise ValueError("URL must not be empty")
    parts = urlsplit(raw)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(f"URL must be an absolute http(s) URL, got {url!r}")
    path = _MULTI_SLASH.sub("/", parts.path)
    path = path.rstrip("/")
    return urlunsplit((scheme, parts.netloc, path, parts.query, parts.fragment))


class Settings(BaseSettings):
    """Virtual CA runtime configuration (see ``.env.example`` for documentation).

    Secrets are held as :class:`~pydantic.SecretStr` so they are masked in
    ``repr``/logs. Tests must construct ``Settings(_env_file=None, ...)`` so the
    repository's local ``.env`` is never read implicitly.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Storage (all-local embedded: Chroma + NetworkX + SQLite) ---
    local_kb_dir: Path = Path("./.local_kb")
    documents_dir: Path = Path("./data/examples")

    # --- Embeddings (OpenAI-compatible API, local-embeddings = Qwen3 Embedding 4B) ---
    embedding_api_url: str = "https://your-gateway.example/v1/embeddings"
    embedding_model: str = Field(default="local-embeddings", min_length=1)
    embedding_dim: int = Field(default=2560, gt=0)
    embedding_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    embedding_batch_size: int = Field(default=16, gt=0)
    embedding_timeout_seconds: float = Field(default=120.0, gt=0)
    embedding_max_retries: int = Field(default=3, ge=0)
    embedding_query_instruction: str = (
        "Given a query about Indian income tax law, retrieve relevant statutory "
        "provisions, rules, forms, and comparative section mappings"
    )

    # --- LLM (OpenAI-compatible chat completions; same gateway) ---
    llm_base_url: str = "https://your-gateway.example/v1"
    llm_model: str = Field(default="local-llm", min_length=1)
    llm_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    llm_enabled: bool = True
    llm_timeout_seconds: float = Field(default=180.0, gt=0)
    llm_max_retries: int = Field(default=3, ge=0)
    llm_max_output_tokens: int = Field(default=4096, gt=0)
    llm_context_window_tokens: int = Field(default=262144, gt=0)
    llm_temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    llm_concurrency: int = Field(default=2, gt=0)
    llm_cache_enabled: bool = True
    llm_min_confidence: float = Field(default=0.6, ge=0.0, le=1.0)
    llm_max_calls_per_doc: int = Field(default=1500, gt=0)

    # --- Learning defaults ---
    learn_llm_mode: Literal["auto", "off", "full"] = "auto"

    # --- Short-Term Memory (Serving sessions) ---
    stm_max_turns: int = Field(default=8, gt=0)
    stm_summary_trigger: int = Field(default=12, gt=0)
    stm_db_path: Path = Path("./.local_kb/sessions.db")
    stm_ttl_hours: float = Field(default=72.0, gt=0)

    # --- Hybrid retrieval & serving tuning ---
    vector_collection_name: str = Field(default="statutory_chunks", min_length=1)
    vector_top_n: int = Field(default=30, gt=0)
    fts_top_n: int = Field(default=30, gt=0)
    rrf_k: int = Field(default=60, gt=0)
    graph_max_hops: int = Field(default=2, ge=1, le=2)
    expansion_top_k: int = Field(default=5, gt=0)
    default_query_top_k: int = Field(default=8, gt=0)
    context_max_chars: int = Field(default=24000, gt=0)
    serving_max_tool_calls: int = Field(default=4, ge=0)

    # --- Logging ---
    log_level: str = "INFO"

    # --- Local Web UI (`virtual-ca ui`) ---
    web_host: str = Field(default="127.0.0.1", min_length=1)
    web_port: int = Field(default=8000, ge=1, le=65535)
    web_allow_thinking: bool = False

    # --- Local MCP server (`virtual-ca mcp`) ---
    mcp_host: str = Field(default="127.0.0.1", min_length=1)
    mcp_port: int = Field(default=8001, ge=1, le=65535)
    mcp_allowed_hosts: str = ""
    mcp_allowed_origins: str = ""

    @field_validator("embedding_api_url", "llm_base_url")
    @classmethod
    def _normalize_urls(cls, value: str) -> str:
        return normalize_url(value)

    @field_validator("log_level")
    @classmethod
    def _normalize_log_level(cls, value: str) -> str:
        level = value.strip().upper()
        if level not in _LOG_LEVELS:
            raise ValueError(f"LOG_LEVEL must be one of {', '.join(_LOG_LEVELS)}")
        return level

    @model_validator(mode="after")
    def _validate_cross_field_rules(self) -> Settings:
        if self.stm_summary_trigger < self.stm_max_turns:
            raise ValueError("STM_SUMMARY_TRIGGER must be >= STM_MAX_TURNS")
        return self

    # --- Derived values ---

    @property
    def embedding_api_key_value(self) -> str:
        """Embedding gateway key (never log this value)."""
        return self.embedding_api_key.get_secret_value().strip()

    @property
    def llm_api_key_effective(self) -> str:
        """LLM key: explicit ``LLM_API_KEY`` override, else ``EMBEDDING_API_KEY``."""
        override = self.llm_api_key.get_secret_value().strip()
        return override or self.embedding_api_key_value

    @property
    def chroma_dir(self) -> Path:
        return self.local_kb_dir / "chroma"

    @property
    def graph_path(self) -> Path:
        return self.local_kb_dir / "graph.json"

    @property
    def fts_db_path(self) -> Path:
        return self.local_kb_dir / "fts.db"

    @property
    def session_db_path(self) -> Path:
        return self.stm_db_path


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide cached settings instance."""
    return Settings()
