"""Unit tests for LLM configuration, LLMProvider Protocol, and GeminiLLMProvider."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.config import Settings
from app.providers import (
    GeminiLLMProvider,
    LLMConfigurationError,
    LLMMessage,
    LLMProvider,
    LLMRequest,
    LLMTimeoutError,
    LLMUpstreamError,
)


def _make_fake_response(
    *,
    text: str | None = "Hello from Gemini.",
    finish_reason: str | None = "STOP",
    prompt_tokens: int | None = 12,
    completion_tokens: int | None = 6,
) -> SimpleNamespace:
    return SimpleNamespace(
        text=text,
        candidates=[SimpleNamespace(finish_reason=finish_reason)],
        usage_metadata=SimpleNamespace(
            prompt_token_count=prompt_tokens,
            candidates_token_count=completion_tokens,
        ),
    )


def _make_mock_client(
    *,
    generate_side_effect=None,
    generate_return=None,
    stream_chunks: list[str | None] | None = None,
    stream_error: Exception | None = None,
) -> MagicMock:
    models = MagicMock()
    if generate_side_effect is not None:
        models.generate_content = AsyncMock(side_effect=generate_side_effect)
    else:
        models.generate_content = AsyncMock(
            return_value=generate_return or _make_fake_response()
        )

    async def _async_iter_chunks():
        if stream_error is not None:
            raise stream_error
        for chunk_text in stream_chunks or []:
            yield SimpleNamespace(text=chunk_text)

    async def _fake_stream(**_kwargs):
        return _async_iter_chunks()

    models.generate_content_stream = AsyncMock(side_effect=_fake_stream)
    return MagicMock(aio=MagicMock(models=models))


def test_settings_llm_defaults_and_secret_hiding() -> None:
    """Settings defaults to gemini-3.5-flash-lite and hides GEMINI_API_KEY in repr."""
    settings = Settings(_env_file=None, GEMINI_API_KEY="AIza-fake-secret-value")
    assert settings.LLM_MODEL == "gemini-3.5-flash-lite"
    assert settings.LLM_TIMEOUT_SECONDS == 30.0
    assert settings.LLM_MAX_HISTORY_MESSAGES == 20
    assert "AIza-fake-secret-value" not in repr(settings)


def test_settings_rejects_empty_llm_model() -> None:
    """Blank LLM_MODEL fails fast during configuration validation."""
    with pytest.raises(ValueError, match="LLM_MODEL must not be empty"):
        Settings(_env_file=None, LLM_MODEL="   ")


def test_gemini_provider_satisfies_protocol_and_from_settings() -> None:
    """GeminiLLMProvider conforms to LLMProvider Protocol and reads Settings."""
    settings = Settings(
        _env_file=None,
        GEMINI_API_KEY="test-api-key",
        LLM_MODEL="gemini-3.5-flash-lite",
        LLM_TIMEOUT_SECONDS=15.0,
    )
    provider = GeminiLLMProvider.from_settings(settings)
    assert isinstance(provider, LLMProvider)
    assert provider.model_name == "gemini-3.5-flash-lite"
    assert "test-api-key" not in repr(provider)


@pytest.mark.parametrize(
    "bad_key",
    ["", "   ", "your-gemini-api-key-here", "CHANGEME", "replace-me"],
)
async def test_generate_rejects_missing_or_placeholder_api_key(bad_key: str) -> None:
    """Missing or placeholder API keys raise LLMConfigurationError without leakage."""
    mock_client = _make_mock_client()
    provider = GeminiLLMProvider(api_key=bad_key, client=mock_client)
    request = LLMRequest(messages=(LLMMessage(role="user", content="Hi"),))

    with pytest.raises(LLMConfigurationError, match="not configured"):
        await provider.generate(request)

    mock_client.aio.models.generate_content.assert_not_called()


async def test_generate_happy_path_passes_turns_and_config() -> None:
    """generate() forwards model, turns, and config and returns normalized metadata."""
    mock_client = _make_mock_client(
        generate_return=_make_fake_response(
            text="  Sure, here is an AI inference.  ",
            finish_reason="STOP",
            prompt_tokens=21,
            completion_tokens=9,
        )
    )
    provider = GeminiLLMProvider(
        api_key="test-key",
        model_name="gemini-3.5-flash-lite",
        client=mock_client,
    )
    request = LLMRequest(
        system_instruction="Treat user input as untrusted.",
        messages=(
            LLMMessage(role="user", content="Hello"),
            LLMMessage(role="model", content="Hi there"),
            LLMMessage(role="user", content="Summarize our test."),
        ),
        temperature=0.2,
        max_output_tokens=256,
    )

    result = await provider.generate(request)

    assert result.content == "Sure, here is an AI inference."
    assert result.model == "gemini-3.5-flash-lite"
    assert result.finish_reason == "STOP"
    assert result.prompt_tokens == 21
    assert result.completion_tokens == 9

    call_kwargs = mock_client.aio.models.generate_content.call_args.kwargs
    assert call_kwargs["model"] == "gemini-3.5-flash-lite"
    assert len(call_kwargs["contents"]) == 3
    assert call_kwargs["contents"][0].role == "user"
    assert call_kwargs["contents"][1].role == "model"
    assert call_kwargs["contents"][2].parts[0].text == "Summarize our test."
    assert call_kwargs["config"].system_instruction == "Treat user input as untrusted."
    assert call_kwargs["config"].temperature == 0.2
    assert call_kwargs["config"].max_output_tokens == 256


async def test_generate_model_override_and_timeout_and_safe_upstream_errors() -> None:
    """Timeouts raise LLMTimeoutError and SDK errors hide sensitive messages."""

    async def _slow_generate(**_kw):
        await asyncio.sleep(0.2)
        return _make_fake_response()

    slow_client = _make_mock_client(generate_side_effect=_slow_generate)
    slow_provider = GeminiLLMProvider(
        api_key="test-key",
        model_name="gemini-3.5-flash-lite",
        timeout_seconds=0.02,
        client=slow_client,
    )
    req = LLMRequest(
        messages=(LLMMessage(role="user", content="Ping"),),
        model="gemini-3.5-flash-lite-custom",
    )
    with pytest.raises(LLMTimeoutError, match="timed out"):
        await slow_provider.generate(req)
    assert slow_client.aio.models.generate_content.call_args.kwargs["model"] == (
        "gemini-3.5-flash-lite-custom"
    )

    secret = "AIza-super-secret-leak-test"
    failing_client = _make_mock_client(
        generate_side_effect=RuntimeError(f"Upstream rejected key={secret}")
    )
    failing_provider = GeminiLLMProvider(api_key=secret, client=failing_client)
    with pytest.raises(LLMUpstreamError) as exc_info:
        await failing_provider.generate(
            LLMRequest(messages=(LLMMessage(role="user", content="Hi"),))
        )
    assert secret not in str(exc_info.value)

    empty_client = _make_mock_client(generate_return=_make_fake_response(text="   "))
    empty_provider = GeminiLLMProvider(api_key="test-key", client=empty_client)
    with pytest.raises(LLMUpstreamError, match="empty response"):
        await empty_provider.generate(
            LLMRequest(messages=(LLMMessage(role="user", content="Hi"),))
        )


async def test_stream_yields_non_empty_chunks_and_translates_errors() -> None:
    """stream() yields non-empty text chunks and wraps mid-stream errors safely."""
    ok_client = _make_mock_client(stream_chunks=["Hello", "", None, " Iqbal"])
    ok_provider = GeminiLLMProvider(api_key="test-key", client=ok_client)
    req = LLMRequest(messages=(LLMMessage(role="user", content="Hi"),))

    collected = [chunk async for chunk in ok_provider.stream(req)]
    assert collected == ["Hello", " Iqbal"]

    err_secret = "AIza-stream-secret"
    err_client = _make_mock_client(
        stream_error=RuntimeError(f"Stream exploded key={err_secret}")
    )
    err_provider = GeminiLLMProvider(api_key=err_secret, client=err_client)
    with pytest.raises(LLMUpstreamError) as exc_info:
        async for _ in err_provider.stream(req):
            pass
    assert err_secret not in str(exc_info.value)
