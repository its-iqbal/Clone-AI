"""Unit tests for EmbeddingProvider Protocol, Settings, and GeminiEmbeddingProvider."""

import asyncio
import math
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.config import Settings
from app.providers import (
    EmbeddingConfigurationError,
    EmbeddingProvider,
    EmbeddingResult,
    EmbeddingTaskType,
    EmbeddingTimeoutError,
    EmbeddingUpstreamError,
    GeminiEmbeddingProvider,
)


def _make_mock_embed_client(
    *,
    embed_side_effect=None,
    embed_return=None,
) -> MagicMock:
    models = MagicMock()
    if embed_side_effect is not None:
        models.embed_content = AsyncMock(side_effect=embed_side_effect)
    else:
        models.embed_content = AsyncMock(return_value=embed_return)
    return MagicMock(aio=MagicMock(models=models))


def test_settings_embedding_rag_defaults_validation_and_secret_hiding() -> None:
    """Embedding and RAG settings validate bounds and never expose GEMINI_API_KEY."""
    settings = Settings(_env_file=None, GEMINI_API_KEY="AIza-embedding-secret")
    assert settings.EMBEDDING_MODEL == "gemini-embedding-001"
    assert settings.EMBEDDING_MODEL_VERSION == "1"
    assert settings.EMBEDDING_DIMENSIONS == 768
    assert settings.EMBEDDING_TIMEOUT_SECONDS == 30.0
    assert settings.EMBEDDING_BATCH_SIZE == 32
    assert settings.RAG_TOP_K == 5
    assert settings.RAG_MIN_SIMILARITY_SCORE == 0.25
    assert settings.RAG_MAX_CANDIDATE_CHUNKS == 5000
    assert "AIza-embedding-secret" not in repr(settings)

    with pytest.raises(ValueError, match="EMBEDDING_MODEL must not be empty"):
        Settings(_env_file=None, EMBEDDING_MODEL="   ")
    with pytest.raises(ValueError, match="EMBEDDING_MODEL_VERSION must not be empty"):
        Settings(_env_file=None, EMBEDDING_MODEL_VERSION="  ")
    with pytest.raises(ValueError):
        Settings(_env_file=None, EMBEDDING_DIMENSIONS=8)
    with pytest.raises(ValueError):
        Settings(_env_file=None, EMBEDDING_BATCH_SIZE=0)
    with pytest.raises(ValueError):
        Settings(_env_file=None, RAG_MIN_SIMILARITY_SCORE=1.5)


def test_gemini_embedding_provider_protocol_from_settings_and_constructor_bounds() -> None:
    """GeminiEmbeddingProvider implements EmbeddingProvider, hides secrets, and checks config."""
    settings = Settings(
        _env_file=None,
        GEMINI_API_KEY="test-embed-secret-xyz",
        EMBEDDING_MODEL="gemini-embedding-001",
        EMBEDDING_MODEL_VERSION="2",
        EMBEDDING_DIMENSIONS=256,
        EMBEDDING_BATCH_SIZE=16,
        EMBEDDING_TIMEOUT_SECONDS=12.0,
    )
    provider = GeminiEmbeddingProvider.from_settings(settings)
    assert isinstance(provider, EmbeddingProvider)
    assert provider.model_name == "gemini-embedding-001"
    assert provider.model_version == "2"
    assert provider.dimensions == 256
    assert "test-embed-secret-xyz" not in repr(provider)

    with pytest.raises(EmbeddingConfigurationError, match="model name"):
        GeminiEmbeddingProvider(api_key="k", model_name="   ")
    with pytest.raises(EmbeddingConfigurationError, match="model version"):
        GeminiEmbeddingProvider(api_key="k", model_name="m", model_version=" ")
    with pytest.raises(EmbeddingConfigurationError, match="dimensions"):
        GeminiEmbeddingProvider(api_key="k", model_name="m", dimensions=0)
    with pytest.raises(EmbeddingConfigurationError, match="batch_size"):
        GeminiEmbeddingProvider(api_key="k", model_name="m", batch_size=0)
    with pytest.raises(EmbeddingConfigurationError, match="timeout_seconds"):
        GeminiEmbeddingProvider(api_key="k", model_name="m", timeout_seconds=0)


@pytest.mark.parametrize(
    "bad_key",
    ["", "   ", "your-gemini-api-key-here", "CHANGEME", "replace-me"],
)
async def test_embed_rejects_missing_or_placeholder_api_key(bad_key: str) -> None:
    """Missing/placeholder API keys fail closed without calling google-genai."""
    mock_client = _make_mock_embed_client()
    provider = GeminiEmbeddingProvider(
        api_key=bad_key,
        model_name="gemini-embedding-001",
        dimensions=4,
        client=mock_client,
    )

    with pytest.raises(EmbeddingConfigurationError, match="not configured"):
        await provider.embed_text("hello world")

    mock_client.aio.models.embed_content.assert_not_called()


def test_embedding_result_validates_dimensions_finiteness_bool_and_norm() -> None:
    """EmbeddingResult rejects length mismatches, bools, NaN/Inf, zero norm, and float32 edge cases."""
    valid = EmbeddingResult(
        vector=(0.1, 0.2, 0.3),
        model="m",
        model_version="1",
        dimensions=3,
    )
    assert valid.dimensions == 3

    with pytest.raises(ValueError, match="Expected vector of length 3"):
        EmbeddingResult(vector=(0.1, 0.2), model="m", model_version="1", dimensions=3)
    with pytest.raises(ValueError, match="numeric"):
        EmbeddingResult(
            vector=(True, False, 0.3), model="m", model_version="1", dimensions=3  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError, match="finite"):
        EmbeddingResult(
            vector=(0.1, math.nan, 0.3), model="m", model_version="1", dimensions=3
        )
    with pytest.raises(ValueError, match="finite"):
        EmbeddingResult(
            vector=(0.1, math.inf, 0.3), model="m", model_version="1", dimensions=3
        )
    with pytest.raises(ValueError, match="non-zero"):
        EmbeddingResult(vector=(0.0, 0.0, 0.0), model="m", model_version="1", dimensions=3)
    with pytest.raises(ValueError, match="float32"):
        EmbeddingResult(vector=(1e200, 0.0, 0.0), model="m", model_version="1", dimensions=3)
    with pytest.raises(ValueError, match="non-zero"):
        EmbeddingResult(vector=(1e-30, 0.0, 0.0), model="m", model_version="1", dimensions=3)


async def test_embed_text_and_bounded_batch_splitting() -> None:
    """embed_batch splits inputs by batch_size, preserves order, and passes config."""
    calls: list[tuple[list[str], str, int]] = []

    async def _fake_embed_content(*, model: str, contents: list[str], config: Any):
        calls.append((list(contents), config.task_type, config.output_dimensionality))
        return SimpleNamespace(
            embeddings=[
                SimpleNamespace(values=[float(idx + 1), 0.5, 0.25, 0.0])
                for idx, _text in enumerate(contents)
            ]
        )

    mock_client = _make_mock_embed_client(embed_side_effect=_fake_embed_content)
    provider = GeminiEmbeddingProvider(
        api_key="real-looking-test-key",
        model_name="gemini-embedding-001",
        model_version="1",
        dimensions=4,
        batch_size=2,
        client=mock_client,
    )

    # Empty batch short-circuits without calling SDK
    assert await provider.embed_batch([]) == []
    assert calls == []

    # 5 items with batch_size=2 -> 3 bounded SDK calls (2, 2, 1)
    batch_res = await provider.embed_batch(
        [" chunk 1 ", "chunk 2", "chunk 3", "chunk 4", "chunk 5"],
        task_type=EmbeddingTaskType.RETRIEVAL_DOCUMENT,
    )
    assert len(batch_res) == 5
    assert [len(c[0]) for c in calls] == [2, 2, 1]
    assert calls[0][0] == ["chunk 1", "chunk 2"]
    assert all(c[1] == "RETRIEVAL_DOCUMENT" and c[2] == 4 for c in calls)
    assert all(r.model == "gemini-embedding-001" and r.model_version == "1" for r in batch_res)

    single = await provider.embed_text(
        "  query text  ", task_type=EmbeddingTaskType.RETRIEVAL_QUERY
    )
    assert single.dimensions == 4
    assert calls[-1] == (["query text"], "RETRIEVAL_QUERY", 4)


async def test_embed_rejects_blank_inputs() -> None:
    """Blank single text or blank batch entry fails validation before SDK call."""
    mock_client = _make_mock_embed_client()
    provider = GeminiEmbeddingProvider(
        api_key="test-key",
        model_name="gemini-embedding-001",
        dimensions=4,
        client=mock_client,
    )

    with pytest.raises(ValueError, match="must not be empty"):
        await provider.embed_text("   ")
    with pytest.raises(ValueError, match="batch index 1"):
        await provider.embed_batch(["valid", "   "])

    mock_client.aio.models.embed_content.assert_not_called()


async def test_embed_timeout_and_sanitized_upstream_errors(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Timeouts and upstream errors are safely mapped without exposing SDK secrets."""

    async def _slow_embed(**_kwargs):
        await asyncio.sleep(0.2)

    slow_client = _make_mock_embed_client(embed_side_effect=_slow_embed)
    slow_provider = GeminiEmbeddingProvider(
        api_key="AIza-secret-should-never-appear",
        model_name="gemini-embedding-001",
        dimensions=4,
        timeout_seconds=0.02,
        client=slow_client,
    )
    with pytest.raises(EmbeddingTimeoutError, match="timed out"):
        await slow_provider.embed_text("hello")

    secret = "AIza-super-secret-embed-key"
    boom_client = _make_mock_embed_client(
        embed_side_effect=RuntimeError(f"HTTP 500 with key={secret}")
    )
    boom_provider = GeminiEmbeddingProvider(
        api_key=secret,
        model_name="gemini-embedding-001",
        dimensions=4,
        client=boom_client,
    )

    with caplog.at_level("WARNING"):
        with pytest.raises(EmbeddingUpstreamError) as exc_info:
            await boom_provider.embed_text("hello")

    assert secret not in str(exc_info.value)
    assert "AIza" not in str(exc_info.value)
    assert all(secret not in rec.message for rec in caplog.records)


async def test_embed_rejects_bad_response_count_dimensions_and_nan() -> None:
    """Mismatched embedding counts, dimensions, or non-finite values raise UpstreamError."""
    # 1. Count mismatch
    bad_count_client = _make_mock_embed_client(
        embed_return=SimpleNamespace(embeddings=[SimpleNamespace(values=[0.1, 0.2, 0.3, 0.4])])
    )
    provider = GeminiEmbeddingProvider(
        api_key="test-key",
        model_name="gemini-embedding-001",
        dimensions=4,
        client=bad_count_client,
    )
    with pytest.raises(EmbeddingUpstreamError, match="count"):
        await provider.embed_batch(["one", "two"])

    # 2. Dimension mismatch
    bad_dim_client = _make_mock_embed_client(
        embed_return=SimpleNamespace(embeddings=[SimpleNamespace(values=[0.1, 0.2])])
    )
    provider_dim = GeminiEmbeddingProvider(
        api_key="test-key",
        model_name="gemini-embedding-001",
        dimensions=4,
        client=bad_dim_client,
    )
    with pytest.raises(EmbeddingUpstreamError, match="Expected 4"):
        await provider_dim.embed_text("one")

    # 4. Zero-norm, bool, float32 overflow, and float32 underflow responses
    for bad_values in (
        [0.0, 0.0, 0.0, 0.0],
        [True, False, 0.1, 0.2],
        [1e200, 0.0, 0.0, 0.0],
        [1e-30, 0.0, 0.0, 0.0],
    ):
        bad_vec_client = _make_mock_embed_client(
            embed_return=SimpleNamespace(embeddings=[SimpleNamespace(values=bad_values)])
        )
        bad_vec_provider = GeminiEmbeddingProvider(
            api_key="test-key",
            model_name="gemini-embedding-001",
            dimensions=4,
            client=bad_vec_client,
        )
        with pytest.raises(EmbeddingUpstreamError):
            await bad_vec_provider.embed_text("one")
