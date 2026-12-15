"""Google Gemini adapter implementing `LLMProvider` via `google-genai`."""

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any

from google import genai
from google.genai import types

from app.core.config import Settings
from app.providers.llm import (
    LLMConfigurationError,
    LLMRequest,
    LLMResponse,
    LLMTimeoutError,
    LLMUpstreamError,
)

logger = logging.getLogger(__name__)

_PLACEHOLDER_API_KEYS: frozenset[str] = frozenset(
    {
        "",
        "your-gemini-api-key-here",
        "changeme",
        "replace-me",
    }
)


def _extract_finish_reason(response: Any) -> str | None:
    """Safely extract normalized finish_reason from the first candidate."""
    candidates = getattr(response, "candidates", None) or ()
    if not candidates:
        return None
    raw_reason = getattr(candidates[0], "finish_reason", None)
    if raw_reason is None:
        return None
    value = getattr(raw_reason, "value", raw_reason)
    return str(value)


def _extract_token_counts(response: Any) -> tuple[int | None, int | None]:
    """Safely extract prompt and completion token counts from usage metadata."""
    usage = getattr(response, "usage_metadata", None)
    if usage is None:
        return None, None
    prompt_tokens = getattr(usage, "prompt_token_count", None)
    completion_tokens = getattr(usage, "candidates_token_count", None)
    return (
        int(prompt_tokens) if isinstance(prompt_tokens, int) and prompt_tokens >= 0 else None,
        int(completion_tokens)
        if isinstance(completion_tokens, int) and completion_tokens >= 0
        else None,
    )


class GeminiLLMProvider:
    """LLMProvider adapter backed by the official `google-genai` SDK."""

    def __init__(
        self,
        *,
        api_key: str,
        model_name: str = "gemini-3.5-flash-lite",
        timeout_seconds: float = 30.0,
        client: Any | None = None,
    ) -> None:
        cleaned_model = model_name.strip()
        if not cleaned_model:
            raise LLMConfigurationError("LLM model name must not be empty.")
        if timeout_seconds <= 0:
            raise LLMConfigurationError("LLM timeout_seconds must be positive.")

        self._api_key = api_key.strip()
        self._model_name = cleaned_model
        self._timeout_seconds = float(timeout_seconds)
        self._client = client

    def __repr__(self) -> str:
        return (
            f"GeminiLLMProvider(model_name={self._model_name!r}, "
            f"timeout_seconds={self._timeout_seconds!r})"
        )

    @property
    def model_name(self) -> str:
        """Return the configured default Gemini model identifier."""
        return self._model_name

    @classmethod
    def from_settings(cls, settings: Settings) -> "GeminiLLMProvider":
        """Build a GeminiLLMProvider strictly from backend Settings."""
        return cls(
            api_key=settings.GEMINI_API_KEY,
            model_name=settings.LLM_MODEL,
            timeout_seconds=settings.LLM_TIMEOUT_SECONDS,
        )

    def _validate_runtime_config(self, model_override: str | None) -> str:
        """Verify API key and target model before making an upstream request."""
        if self._api_key.lower() in _PLACEHOLDER_API_KEYS:
            raise LLMConfigurationError("Gemini API key is not configured.")

        target_model = (
            model_override.strip() if model_override is not None else self._model_name
        )
        if not target_model:
            raise LLMConfigurationError("LLM model name must not be empty.")
        return target_model

    def _get_client(self) -> Any:
        """Lazily construct the google-genai Client when needed."""
        if self._client is None:
            self._client = genai.Client(api_key=self._api_key)
        return self._client

    @staticmethod
    def _build_contents(request: LLMRequest) -> list[types.Content]:
        """Convert normalized LLMRequest turns to google-genai Content objects."""
        return [
            types.Content(
                role=message.role,
                parts=[types.Part.from_text(text=message.content)],
            )
            for message in request.messages
        ]

    @staticmethod
    def _build_config(request: LLMRequest) -> types.GenerateContentConfig | None:
        """Build GenerateContentConfig only with explicitly populated fields."""
        kwargs: dict[str, Any] = {}
        if request.system_instruction.strip():
            kwargs["system_instruction"] = request.system_instruction.strip()
        if request.temperature is not None:
            kwargs["temperature"] = request.temperature
        if request.max_output_tokens is not None:
            kwargs["max_output_tokens"] = request.max_output_tokens
        if not kwargs:
            return None
        return types.GenerateContentConfig(**kwargs)

    async def generate(self, request: LLMRequest) -> LLMResponse:
        """Generate a complete response from Gemini with timeout and safe errors."""
        target_model = self._validate_runtime_config(request.model)
        client = self._get_client()
        contents = self._build_contents(request)
        config = self._build_config(request)

        try:
            response = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=target_model,
                    contents=contents,
                    config=config,
                ),
                timeout=self._timeout_seconds,
            )
        except TimeoutError as exc:
            logger.warning(
                "Gemini generate_content timed out after %.1fs (model=%s).",
                self._timeout_seconds,
                target_model,
            )
            raise LLMTimeoutError("AI provider request timed out.") from exc
        except Exception as exc:
            # Log only exception class name so SDK messages never leak keys or payloads.
            logger.warning(
                "Gemini generate_content failed with %s (model=%s).",
                type(exc).__name__,
                target_model,
            )
            raise LLMUpstreamError("AI provider request failed.") from exc

        raw_text = getattr(response, "text", None)
        cleaned_text = raw_text.strip() if isinstance(raw_text, str) else ""
        if not cleaned_text:
            raise LLMUpstreamError("AI provider returned an empty response.")

        prompt_tokens, completion_tokens = _extract_token_counts(response)
        return LLMResponse(
            content=cleaned_text,
            model=target_model,
            finish_reason=_extract_finish_reason(response),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )

    async def stream(self, request: LLMRequest) -> AsyncIterator[str]:
        """Stream text chunks from Gemini with timeout and safe error translation."""
        target_model = self._validate_runtime_config(request.model)
        client = self._get_client()
        contents = self._build_contents(request)
        config = self._build_config(request)

        try:
            response_stream = await asyncio.wait_for(
                client.aio.models.generate_content_stream(
                    model=target_model,
                    contents=contents,
                    config=config,
                ),
                timeout=self._timeout_seconds,
            )
            async for chunk in response_stream:
                raw_text = getattr(chunk, "text", None)
                if isinstance(raw_text, str) and raw_text:
                    yield raw_text
        except TimeoutError as exc:
            logger.warning(
                "Gemini stream timed out after %.1fs (model=%s).",
                self._timeout_seconds,
                target_model,
            )
            raise LLMTimeoutError("AI provider stream timed out.") from exc
        except Exception as exc:
            logger.warning(
                "Gemini stream failed with %s (model=%s).",
                type(exc).__name__,
                target_model,
            )
            raise LLMUpstreamError("AI provider stream failed.") from exc
