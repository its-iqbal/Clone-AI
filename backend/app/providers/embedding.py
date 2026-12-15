"""Provider-agnostic embedding interface, contracts, and errors."""

from collections.abc import Sequence
from enum import StrEnum
import math
from typing import Any, Protocol, runtime_checkable

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class EmbeddingProviderError(Exception):
    """Base error raised for embedding provider configuration or runtime failures."""


class EmbeddingConfigurationError(EmbeddingProviderError):
    """Raised when embedding API keys or model settings are missing or invalid."""


class EmbeddingTimeoutError(EmbeddingProviderError):
    """Raised when an embedding request exceeds the configured timeout."""


class EmbeddingUpstreamError(EmbeddingProviderError):
    """Raised when the upstream embedding provider fails or returns invalid data."""


class EmbeddingTaskType(StrEnum):
    """Normalized embedding intent passed to providers."""

    RETRIEVAL_DOCUMENT = "RETRIEVAL_DOCUMENT"
    RETRIEVAL_QUERY = "RETRIEVAL_QUERY"


class EmbeddingResult(BaseModel):
    """Normalized vector output returned by an EmbeddingProvider adapter."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    vector: tuple[float, ...] = Field(min_length=1)
    model: str = Field(min_length=1)
    model_version: str = Field(min_length=1)
    dimensions: int = Field(ge=1)

    @field_validator("vector", mode="before")
    @classmethod
    def reject_booleans_and_non_numeric(cls, raw: Any) -> tuple[float, ...]:
        """Reject boolean elements and strings before float coercion."""
        if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
            raise ValueError("Embedding vector must be a sequence of numbers.")
        values: list[float] = []
        for item in raw:
            if isinstance(item, bool) or not isinstance(item, (int, float)):
                raise ValueError(
                    "Embedding vector elements must be numeric (booleans are not allowed)."
                )
            values.append(float(item))
        return tuple(values)

    @model_validator(mode="after")
    def validate_vector_shape_and_values(self) -> "EmbeddingResult":
        """Ensure vector matches `dimensions`, fits float32 cleanly, and has non-zero norm."""
        if len(self.vector) != self.dimensions:
            raise ValueError(
                f"Expected vector of length {self.dimensions}, got {len(self.vector)}."
            )
        if any(not math.isfinite(val) for val in self.vector):
            raise ValueError("Embedding vector must contain only finite numbers.")

        with np.errstate(over="ignore", under="ignore", invalid="ignore"):
            arr = np.asarray(self.vector, dtype=np.float32)
            if not bool(np.all(np.isfinite(arr))):
                raise ValueError("Embedding vector overflows float32 precision.")
            norm = float(np.linalg.norm(arr))
        if not math.isfinite(norm) or norm <= 0.0:
            raise ValueError(
                "Embedding vector must have a non-zero finite float32 L2 norm."
            )
        return self


@runtime_checkable
class EmbeddingProvider(Protocol):
    """Replaceable port for generating dense text embeddings."""

    @property
    def model_name(self) -> str:
        """Return the configured embedding model identifier."""
        ...

    @property
    def model_version(self) -> str:
        """Return the configured embedding model version."""
        ...

    @property
    def dimensions(self) -> int:
        """Return the configured embedding vector dimensionality."""
        ...

    async def embed_text(
        self,
        text: str,
        *,
        task_type: EmbeddingTaskType = EmbeddingTaskType.RETRIEVAL_QUERY,
    ) -> EmbeddingResult:
        """Generate a single embedding vector for `text`."""
        ...

    async def embed_batch(
        self,
        texts: Sequence[str],
        *,
        task_type: EmbeddingTaskType = EmbeddingTaskType.RETRIEVAL_DOCUMENT,
    ) -> list[EmbeddingResult]:
        """Generate embedding vectors for `texts` preserving input order."""
        ...
