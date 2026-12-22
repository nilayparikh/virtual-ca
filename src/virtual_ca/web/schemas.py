"""Request/response models for the local web API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from virtual_ca.models import Attachment
from virtual_ca.serving.attachments import normalize_attachments
from virtual_ca.serving.validation import MAX_MESSAGE_CHARS as MAX_MESSAGE_CHARS
from virtual_ca.serving.validation import MAX_TOP_K as MAX_TOP_K
from virtual_ca.serving.validation import (
    normalize_statute_code,
    validate_max_tool_calls,
    validate_thinking_level,
)
from virtual_ca.serving.validation import validate_session_id as validate_session_id


class ChatRequest(BaseModel):
    """One UI turn: grounded ``ask`` or context-only ``query``."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    session_id: str | None = None
    mode: Literal["ask", "query"] = "ask"
    top_k: int | None = Field(default=None, ge=1, le=MAX_TOP_K)
    max_tool_calls: int | None = Field(default=None, ge=0)
    statute_code: str | None = None
    stream: bool = True
    thinking: bool = False
    thinking_level: Literal["low", "mid", "high"] | None = None
    attachments: list[Attachment] = Field(default_factory=list)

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

    @field_validator("thinking_level", mode="before")
    @classmethod
    def _validate_thinking_level(cls, value: Any) -> Any:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("thinking_level must be one of: low, mid, high")
        return validate_thinking_level(value)

    @field_validator("max_tool_calls", mode="before")
    @classmethod
    def _validate_max_tool_calls(cls, value: Any) -> Any:
        return validate_max_tool_calls(value)

    @field_validator("attachments")
    @classmethod
    def _validate_attachments(cls, value: list[Attachment]) -> list[Attachment]:
        return normalize_attachments(value)

    @model_validator(mode="after")
    def _require_ask_mode_for_attachments(self) -> ChatRequest:
        if self.attachments and self.mode != "ask":
            raise ValueError("attachments are supported in ask mode only")
        return self


class SessionResponse(BaseModel):
    """Serialized STM session state."""

    session: dict[str, Any]


class SessionDeletedResponse(BaseModel):
    """Result of deleting/resetting one session."""

    deleted: bool


class StatsResponse(BaseModel):
    """Knowledge-base statistics (same shape as the CLI ``stats`` command)."""

    stats: dict[str, Any]


class ThinkingLevelOption(BaseModel):
    """One configured thinking level mapped to a gateway reasoning effort."""

    level: str
    label: str
    reasoning_effort: str


class CapabilitiesResponse(BaseModel):
    """Feature gates and defaults advertised to the UI (no secrets)."""

    app: str = "virtual-ca"
    version: str
    llm_enabled: bool
    llm_model: str
    streaming: bool = True
    thinking_allowed: bool
    thinking_levels: list[ThinkingLevelOption]
    defaults: dict[str, Any]
    limits: dict[str, int]
    toggles: list[str]
