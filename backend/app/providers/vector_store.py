"""Provider-agnostic vector store interface, contracts, and errors."""

from collections.abc import Sequence
from datetime import datetime
from enum import StrEnum
import math
from typing import Any, Protocol, runtime_checkable

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.modules.intelligence.models import EpistemicTier
from app.modules.permissions.models import VisibilityScope


class VectorStoreError(Exception):
    """Base error raised for vector storage or retrieval failures."""


class VectorValidationError(VectorStoreError):
    """Raised when vectors or metadata fail strict storage/query validation."""


class VectorDimensionMismatchError(VectorValidationError):
    """Raised when vector lengths do not match declared dimensions."""


class VectorMetadataSyncError(VectorStoreError):
    """Raised when metadata synchronization across chunks fails verification."""

    def __init__(
        self,
        message: str,
        *,
        matched_count: int = 0,
        expected_count: int | None = None,
        remaining_mismatched: int | None = None,
        quarantine_attempted: bool = False,
        quarantined_stale_count: int = 0,
        quarantine_failed: bool = False,
    ) -> None:
        super().__init__(message)
        self.matched_count = matched_count
        self.expected_count = expected_count
        self.remaining_mismatched = remaining_mismatched
        self.quarantine_attempted = quarantine_attempted
        self.quarantined_stale_count = quarantined_stale_count
        self.quarantine_failed = quarantine_failed


class VerificationStatus(StrEnum):
    """Document/chunk verification status (defaults to UNVERIFIED on upload)."""

    UNVERIFIED = "UNVERIFIED"
    OWNER_CONFIRMED = "OWNER_CONFIRMED"
    INDEPENDENTLY_VERIFIED = "INDEPENDENTLY_VERIFIED"


def _coerce_numeric_vector(raw: Any, *, label: str) -> tuple[float, ...]:
    """Convert numeric sequences while rejecting booleans and strings cleanly."""
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        raise VectorValidationError(f"{label} must be a sequence of numbers.")
    values: list[float] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise VectorValidationError(
                f"{label} elements must be numeric (booleans are not allowed)."
            )
        values.append(float(item))
    if not values:
        raise VectorValidationError(f"{label} must not be empty.")
    return tuple(values)


def _validate_vector_properties(
    vector: tuple[float, ...],
    *,
    expected_dimensions: int,
    require_non_zero: bool,
    label: str,
) -> None:
    """Validate vector length, float64 finiteness, float32 representability, and norm."""
    if len(vector) != expected_dimensions:
        raise VectorDimensionMismatchError(
            f"{label} length {len(vector)} does not match "
            f"declared dimensions {expected_dimensions}."
        )
    if any(not math.isfinite(val) for val in vector):
        raise VectorValidationError(f"{label} must contain only finite numbers.")

    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        arr = np.asarray(vector, dtype=np.float32)
        if not bool(np.all(np.isfinite(arr))):
            raise VectorValidationError(
                f"{label} contains values exceeding float32 range."
            )
        if require_non_zero:
            norm = float(np.linalg.norm(arr))
            if not math.isfinite(norm) or norm <= 0.0:
                raise VectorValidationError(
                    f"{label} must have a non-zero finite float32 L2 norm."
                )


class VectorChunkRecord(BaseModel):
    """Normalized chunk + vector record stored in a VectorStoreProvider."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str | None = None
    document_id: str = Field(min_length=1)
    chunk_index: int = Field(ge=0)
    content: str = Field(min_length=1)
    visibility_scope: VisibilityScope
    epistemic_tier: EpistemicTier = EpistemicTier.AI_INFERENCE
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED
    embedding: tuple[float, ...] = Field(min_length=1)
    embedding_model: str = Field(min_length=1)
    embedding_model_version: str = Field(min_length=1)
    embedding_dimensions: int = Field(ge=1)
    token_count: int = Field(default=0, ge=0)
    document_title: str = Field(default="", max_length=240)
    source_origin: str = Field(default="", max_length=120)
    created_at: datetime | None = None

    @field_validator("embedding", mode="before")
    @classmethod
    def validate_embedding_elements(cls, raw: Any) -> tuple[float, ...]:
        """Reject boolean elements and non-numeric items before coercion."""
        return _coerce_numeric_vector(raw, label="Chunk embedding")

    @model_validator(mode="after")
    def validate_embedding_vector(self) -> "VectorChunkRecord":
        """Ensure chunk embedding is valid, float32-safe, and non-zero."""
        _validate_vector_properties(
            self.embedding,
            expected_dimensions=self.embedding_dimensions,
            require_non_zero=True,
            label="Chunk embedding",
        )
        return self


class VectorSearchQuery(BaseModel):
    """Normalized scope-filtered semantic search query."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    query_vector: tuple[float, ...] = Field(min_length=1)
    allowed_scopes: frozenset[VisibilityScope]
    embedding_model: str = Field(min_length=1)
    embedding_model_version: str = Field(min_length=1)
    embedding_dimensions: int = Field(ge=1)
    top_k: int = Field(default=5, ge=1, le=50)
    min_score: float = Field(default=0.25, ge=-1.0, le=1.0)

    @field_validator("query_vector", mode="before")
    @classmethod
    def validate_query_elements(cls, raw: Any) -> tuple[float, ...]:
        """Reject boolean elements and non-numeric items before coercion."""
        return _coerce_numeric_vector(raw, label="Query vector")

    @model_validator(mode="after")
    def validate_query_vector(self) -> "VectorSearchQuery":
        """Ensure query vector matches declared dimensions and float32 finiteness."""
        _validate_vector_properties(
            self.query_vector,
            expected_dimensions=self.embedding_dimensions,
            require_non_zero=False,
            label="Query vector",
        )
        if not math.isfinite(self.min_score):
            raise VectorValidationError("min_score must be finite.")
        return self


class VectorSearchHit(BaseModel):
    """Ranked semantic search hit returned by VectorStoreProvider.search()."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    chunk_id: str
    document_id: str
    chunk_index: int
    content: str
    score: float
    visibility_scope: VisibilityScope
    epistemic_tier: EpistemicTier
    verification_status: VerificationStatus
    embedding_model: str
    embedding_model_version: str
    document_title: str = ""
    source_origin: str = ""


class VectorSearchResponse(BaseModel):
    """Search result wrapper explicitly reporting hits, scanned count, and truncation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    hits: list[VectorSearchHit] = Field(default_factory=list)
    candidates_scanned: int = Field(default=0, ge=0)
    truncated: bool = False


class MetadataUpdateResult(BaseModel):
    """Verification metadata returned by update_document_metadata()."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    matched_count: int = Field(ge=0)
    modified_count: int = Field(ge=0)
    remaining_mismatched: int = Field(default=0, ge=0)
    attempts: int = Field(default=1, ge=1)


@runtime_checkable
class VectorStoreProvider(Protocol):
    """Replaceable port for storing and scope-filtered searching of chunk vectors."""

    async def upsert_chunks(self, chunks: Sequence[VectorChunkRecord]) -> int:
        """Insert or update vector chunks idempotently; return affected count."""
        ...

    async def search(self, query: VectorSearchQuery) -> VectorSearchResponse:
        """Run pre-filtered similarity search strictly within `query.allowed_scopes`."""
        ...

    async def delete_by_document_id(self, document_id: str) -> int:
        """Delete all stored chunks for `document_id`; return deleted count."""
        ...

    async def count_by_document_id(self, document_id: str) -> int:
        """Return exact count of stored chunks currently belonging to `document_id`."""
        ...

    async def update_document_metadata(
        self,
        document_id: str,
        *,
        visibility_scope: VisibilityScope | None = None,
        epistemic_tier: EpistemicTier | None = None,
        verification_status: VerificationStatus | None = None,
        document_title: str | None = None,
        source_origin: str | None = None,
        expected_chunk_count: int | None = None,
        max_retries: int = 2,
    ) -> MetadataUpdateResult:
        """Synchronize metadata across a document's chunks and verify consistency."""
        ...
