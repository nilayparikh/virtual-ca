"""Request/response models for the local web API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from virtual_ca.serving.validation import MAX_MESSAGE_CHARS as MAX_MESSAGE_CHARS
from virtual_ca.serving.validation import MAX_TOP_K as MAX_TOP_K
from virtual_ca.serving.validation import (
    normalize_statute_code,
    validate_thinking_budget,
)
from virtual_ca.serving.validation import validate_session_id as validate_session_id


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
        return normalize_statute_code(value)

    @field_validator("thinking_budget_tokens")
    @classmethod
    def _validate_thinking_budget(cls, value: int | None) -> int | None:
        return validate_thinking_budget(value)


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
