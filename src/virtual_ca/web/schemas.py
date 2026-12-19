"""Request/response models for the local web API."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from virtual_ca.config import THINKING_BUDGET_PRESETS

MAX_MESSAGE_CHARS = 8000
MAX_TOP_K = 50

_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_STATUTE_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{0,31}$")


def validate_session_id(value: str) -> str:
    """Validate and return a session id, raising ``ValueError`` when invalid."""
    normalized = value.strip()
    if not _SESSION_ID_RE.fullmatch(normalized):
        raise ValueError("session_id must match [A-Za-z0-9][A-Za-z0-9_-]{0,63}")
    return normalized


class ChatRequest(BaseModel):
    """One UI turn: grounded ``ask`` or context-only ``query``."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    session_id: str | None = None
    mode: Literal["ask", "query"] = "ask"
    top_k: int | None = Field(default=None, ge=1, le=MAX_TOP_K)
    statute_code: str | None = None
    stream: bool = True
    thinking: bool = False
    thinking_budget_tokens: int | None = None

    @field_validator("message")
    @classmethod
    def _message_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message must not be blank")
        return value

    @field_validator("session_id")
    @classmethod
    def _validate_session_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return validate_session_id(value)

    @field_validator("statute_code")
    @classmethod
    def _validate_statute_code(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().upper()
        if not normalized:
            return None
        if not _STATUTE_CODE_RE.fullmatch(normalized):
            raise ValueError("statute_code must be a short code such as ITA_2025")
        return normalized

    @field_validator("thinking_budget_tokens")
    @classmethod
    def _validate_thinking_budget(cls, value: int | None) -> int | None:
        if value is None:
            return None
        if value not in THINKING_BUDGET_PRESETS:
            allowed = ", ".join(str(preset) for preset in THINKING_BUDGET_PRESETS)
            raise ValueError(f"thinking_budget_tokens must be one of: {allowed}")
        return value


class SessionResponse(BaseModel):
    """Serialized STM session state."""

    session: dict[str, Any]


class SessionDeletedResponse(BaseModel):
    """Result of deleting/resetting one session."""

    deleted: bool


class StatsResponse(BaseModel):
    """Knowledge-base statistics (same shape as the CLI ``stats`` command)."""

    stats: dict[str, Any]


class CapabilitiesResponse(BaseModel):
    """Feature gates and defaults advertised to the UI (no secrets)."""

    app: str = "virtual-ca"
    version: str
    llm_enabled: bool
    llm_model: str
    streaming: bool = True
    thinking_allowed: bool
    thinking_budget_presets: list[int]
    defaults: dict[str, Any]
    limits: dict[str, int]
    toggles: list[str]
