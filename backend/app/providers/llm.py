"""Provider-agnostic LLM interface, request/response contracts, and errors."""

from collections.abc import AsyncIterator
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, field_validator


class LLMProviderError(Exception):
    """Base error raised for LLM provider configuration or runtime failures."""


class LLMConfigurationError(LLMProviderError):
    """Raised when provider API keys or model settings are missing or invalid."""


class LLMTimeoutError(LLMProviderError):
    """Raised when an LLM request exceeds the configured timeout."""


class LLMUpstreamError(LLMProviderError):
    """Raised when the upstream AI provider fails or returns an unusable response."""


class LLMMessage(BaseModel):
    """Single conversational turn passed to an LLMProvider."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    role: Literal["user", "model"]
    content: str = Field(min_length=1, max_length=32000)

    @field_validator("content")
    @classmethod
    def validate_non_blank_content(cls, value: str) -> str:
        """Reject whitespace-only message turns."""
        if not value.strip():
            raise ValueError("LLMMessage content must not be blank.")
        return value


class LLMRequest(BaseModel):
    """Normalized generation request consumed by any LLMProvider adapter."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    messages: tuple[LLMMessage, ...] = Field(min_length=1)
    system_instruction: str = ""
    model: str | None = None
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_output_tokens: int | None = Field(default=None, ge=1, le=8192)


class LLMResponse(BaseModel):
    """Normalized non-streaming response returned by an LLMProvider adapter."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    content: str = Field(min_length=1)
    model: str = Field(min_length=1)
    finish_reason: str | None = None
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)


@runtime_checkable
class LLMProvider(Protocol):
    """Replaceable port for text generation and streaming LLM backends."""

    @property
    def model_name(self) -> str:
        """Return the default configured model identifier for this provider."""
        ...

    async def generate(self, request: LLMRequest) -> LLMResponse:
        """Generate a complete response for the given normalized request."""
        ...

    def stream(self, request: LLMRequest) -> AsyncIterator[str]:
        """Yield generated response text chunks asynchronously."""
        ...
