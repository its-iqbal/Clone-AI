"""Google Gemini adapter implementing `EmbeddingProvider` via `google-genai`."""

import asyncio
from collections.abc import Sequence
import logging
import math
from typing import Any

from google import genai
from google.genai import types
import numpy as np

from app.core.config import Settings
from app.providers.embedding import (
    EmbeddingConfigurationError,
    EmbeddingResult,
    EmbeddingTaskType,
    EmbeddingTimeoutError,
    EmbeddingUpstreamError,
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


class GeminiEmbeddingProvider:
    """EmbeddingProvider adapter backed by the official `google-genai` SDK."""

    def __init__(
        self,
        *,
        api_key: str,
        model_name: str,
        model_version: str = "1",
        dimensions: int = 768,
        batch_size: int = 32,
        timeout_seconds: float = 30.0,
        client: Any | None = None,
    ) -> None:
        cleaned_model = model_name.strip()
        cleaned_version = model_version.strip()
        if not cleaned_model:
            raise EmbeddingConfigurationError(
                "Embedding model name must not be empty."
            )
        if not cleaned_version:
            raise EmbeddingConfigurationError(
                "Embedding model version must not be empty."
            )
        if dimensions < 1:
            raise EmbeddingConfigurationError(
                "Embedding dimensions must be positive."
            )
        if batch_size < 1:
            raise EmbeddingConfigurationError(
                "Embedding batch_size must be >= 1."
            )
        if timeout_seconds <= 0:
            raise EmbeddingConfigurationError(
                "Embedding timeout_seconds must be positive."
            )

        self._api_key = api_key.strip()
        self._model_name = cleaned_model
        self._model_version = cleaned_version
        self._dimensions = int(dimensions)
        self._batch_size = int(batch_size)
        self._timeout_seconds = float(timeout_seconds)
        self._client = client

    def __repr__(self) -> str:
        return (
            f"GeminiEmbeddingProvider(model_name={self._model_name!r}, "
            f"model_version={self._model_version!r}, "
            f"dimensions={self._dimensions!r}, batch_size={self._batch_size!r}, "
            f"timeout_seconds={self._timeout_seconds!r})"
        )

    @property
    def model_name(self) -> str:
        """Return the configured embedding model identifier."""
        return self._model_name

    @property
    def model_version(self) -> str:
        """Return the configured embedding model version."""
        return self._model_version

    @property
    def dimensions(self) -> int:
        """Return the configured embedding vector dimensionality."""
        return self._dimensions

    @classmethod
    def from_settings(cls, settings: Settings) -> "GeminiEmbeddingProvider":
        """Build a GeminiEmbeddingProvider strictly from backend Settings."""
        return cls(
            api_key=settings.GEMINI_API_KEY,
            model_name=settings.EMBEDDING_MODEL,
            model_version=settings.EMBEDDING_MODEL_VERSION,
            dimensions=settings.EMBEDDING_DIMENSIONS,
            batch_size=settings.EMBEDDING_BATCH_SIZE,
            timeout_seconds=settings.EMBEDDING_TIMEOUT_SECONDS,
        )

    def _validate_runtime_config(self) -> None:
        """Verify API key before making an upstream request."""
        if self._api_key.lower() in _PLACEHOLDER_API_KEYS:
            raise EmbeddingConfigurationError("Gemini API key is not configured.")

    def _get_client(self) -> Any:
        """Lazily construct the google-genai Client when needed."""
        if self._client is None:
            self._client = genai.Client(api_key=self._api_key)
        return self._client

    def _parse_embedding_values(self, raw_embedding: Any) -> EmbeddingResult:
        """Validate returned embedding vector length, finiteness, and float32 norm."""
        raw_values = getattr(raw_embedding, "values", None)
        if not isinstance(raw_values, Sequence) or isinstance(raw_values, (str, bytes)):
            raise EmbeddingUpstreamError("AI embedding response had invalid vector data.")

        parsed: list[float] = []
        for item in raw_values:
            if isinstance(item, bool) or not isinstance(item, (int, float)):
                raise EmbeddingUpstreamError(
                    "AI embedding response contained non-numeric values."
                )
            parsed.append(float(item))
        vector = tuple(parsed)

        if len(vector) != self._dimensions:
            raise EmbeddingUpstreamError(
                f"Expected {self._dimensions} embedding dimensions, got {len(vector)}."
            )
        if any(not math.isfinite(val) for val in vector):
            raise EmbeddingUpstreamError(
                "AI embedding response contained non-finite values."
            )

        with np.errstate(over="ignore", under="ignore", invalid="ignore"):
            arr = np.asarray(vector, dtype=np.float32)
            if not bool(np.all(np.isfinite(arr))):
                raise EmbeddingUpstreamError(
                    "AI embedding response overflowed float32 precision."
                )
            norm = float(np.linalg.norm(arr))
        if not math.isfinite(norm) or norm <= 0.0:
            raise EmbeddingUpstreamError(
                "AI embedding response had zero or non-finite float32 L2 norm."
            )

        return EmbeddingResult(
            vector=vector,
            model=self._model_name,
            model_version=self._model_version,
            dimensions=self._dimensions,
        )

    async def _embed_single_batch(
        self,
        batch: list[str],
        *,
        task_type: EmbeddingTaskType,
    ) -> list[EmbeddingResult]:
        """Call google-genai embed_content on one bounded batch."""
        client = self._get_client()
        config = types.EmbedContentConfig(
            task_type=task_type.value,
            output_dimensionality=self._dimensions,
        )

        try:
            response = await asyncio.wait_for(
                client.aio.models.embed_content(
                    model=self._model_name,
                    contents=batch,
                    config=config,
                ),
                timeout=self._timeout_seconds,
            )
        except TimeoutError as exc:
            logger.warning(
                "Gemini embed_content timed out after %.1fs (model=%s, batch=%d).",
                self._timeout_seconds,
                self._model_name,
                len(batch),
            )
            raise EmbeddingTimeoutError("AI embedding request timed out.") from exc
        except Exception as exc:
            # Log exception type only so SDK errors never leak credentials or payloads.
            logger.warning(
                "Gemini embed_content failed with %s (model=%s, batch=%d).",
                type(exc).__name__,
                self._model_name,
                len(batch),
            )
            raise EmbeddingUpstreamError("AI embedding request failed.") from exc

        raw_embeddings = getattr(response, "embeddings", None)
        if not isinstance(raw_embeddings, Sequence) or len(raw_embeddings) != len(batch):
            raise EmbeddingUpstreamError(
                "AI embedding response count did not match input batch size."
            )

        return [self._parse_embedding_values(item) for item in raw_embeddings]

    async def embed_text(
        self,
        text: str,
        *,
        task_type: EmbeddingTaskType = EmbeddingTaskType.RETRIEVAL_QUERY,
    ) -> EmbeddingResult:
        """Generate a single embedding vector for non-empty `text`."""
        cleaned = text.strip()
        if not cleaned:
            raise ValueError("Text to embed must not be empty.")
        results = await self.embed_batch([cleaned], task_type=task_type)
        return results[0]

    async def embed_batch(
        self,
        texts: Sequence[str],
        *,
        task_type: EmbeddingTaskType = EmbeddingTaskType.RETRIEVAL_DOCUMENT,
    ) -> list[EmbeddingResult]:
        """Generate embeddings for `texts` in bounded sequential batches."""
        if not texts:
            return []

        cleaned_texts: list[str] = []
        for idx, raw_text in enumerate(texts):
            cleaned = raw_text.strip()
            if not cleaned:
                raise ValueError(f"Text at batch index {idx} must not be empty.")
            cleaned_texts.append(cleaned)

        self._validate_runtime_config()

        results: list[EmbeddingResult] = []
        for start in range(0, len(cleaned_texts), self._batch_size):
            batch = cleaned_texts[start : start + self._batch_size]
            batch_results = await self._embed_single_batch(
                batch, task_type=task_type
            )
            results.extend(batch_results)
        return results
