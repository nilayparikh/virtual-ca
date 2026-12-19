"""External service clients (OpenAI-compatible embeddings and LLM chat)."""

from virtual_ca.clients.embeddings import (
    EmbeddingsClient,
    EmbeddingsError,
    EmbeddingsHTTPStatusError,
    EmbeddingsResponseError,
    EmbeddingsTransportError,
)
from virtual_ca.clients.llm import (
    LLMClient,
    LLMDelta,
    LLMDisabledError,
    LLMEmptyContentError,
    LLMError,
    LLMHTTPStatusError,
    LLMInvalidResponseError,
    LLMResponse,
    LLMTransportError,
    ToolCall,
)

__all__ = [
    "EmbeddingsClient",
    "EmbeddingsError",
    "EmbeddingsHTTPStatusError",
    "EmbeddingsResponseError",
    "EmbeddingsTransportError",
    "LLMClient",
    "LLMDelta",
    "LLMDisabledError",
    "LLMEmptyContentError",
    "LLMError",
    "LLMHTTPStatusError",
    "LLMInvalidResponseError",
    "LLMResponse",
    "LLMTransportError",
    "ToolCall",
]
