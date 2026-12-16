"""Domain models, strict request DTOs, and response schemas for personal knowledge."""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.modules.intelligence.models import EpistemicTier
from app.modules.permissions.models import VisibilityScope
from app.providers.vector_store import VerificationStatus


class DocumentSourceType(StrEnum):
    """Canonical ingested document source formats."""

    PDF = "pdf"
    TEXT = "text"
    MARKDOWN = "markdown"
    JSON = "json"
    MANUAL_NOTE = "manual_note"


class IngestionStatus(StrEnum):
    """Lifecycle status for a document's ingestion and chunk-sync pipeline."""

    PENDING = "PENDING"
    INDEXED = "INDEXED"
    FAILED = "FAILED"


ALLOWED_DOCUMENT_EPISTEMIC_TIERS: frozenset[EpistemicTier] = frozenset(
    {
        EpistemicTier.AI_INFERENCE,
        EpistemicTier.EXPLICIT_OPINION,
        EpistemicTier.VERIFIED_FACT,
    }
)

PROMOTED_DOCUMENT_EPISTEMIC_TIERS: frozenset[EpistemicTier] = frozenset(
    {
        EpistemicTier.EXPLICIT_OPINION,
        EpistemicTier.VERIFIED_FACT,
    }
)


def _strip_control_chars(value: str) -> str:
    """Remove ASCII control characters while collapsing whitespace runs cleanly."""
    cleaned = "".join(ch if (ord(ch) >= 32 and ord(ch) != 127) else " " for ch in value)
    return " ".join(cleaned.split())


def normalize_tags(raw_tags: list[str] | tuple[str, ...]) -> list[str]:
    """Validate and normalize document tags cleanly without duplicates."""
    if len(raw_tags) > 20:
        raise ValueError("A document may have at most 20 tags.")
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in raw_tags:
        if not isinstance(raw, str):
            raise ValueError("All tags must be strings.")
        cleaned = _strip_control_chars(raw).lower()
        if not cleaned:
            continue
        if len(cleaned) > 48:
            raise ValueError("Each tag must be at most 48 characters.")
        if cleaned not in seen:
            seen.add(cleaned)
            normalized.append(cleaned)
    return normalized


def normalize_title(raw_title: str) -> str:
    """Validate and normalize a document title."""
    cleaned = _strip_control_chars(raw_title)
    if not cleaned:
        raise ValueError("Document title must not be empty.")
    if len(cleaned) > 240:
        raise ValueError("Document title must be at most 240 characters.")
    return cleaned


def normalize_source_origin(raw_origin: str) -> str:
    """Validate and normalize a document provenance origin descriptor."""
    cleaned = _strip_control_chars(raw_origin)
    if not cleaned:
        raise ValueError("source_origin must not be empty.")
    if len(cleaned) > 120:
        raise ValueError("source_origin must be at most 120 characters.")
    return cleaned


class CreateManualNoteRequest(BaseModel):
    """Strict OWNER payload for creating a manual knowledge note."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=240)
    content: str = Field(min_length=1, max_length=1_000_000)
    visibility_scope: VisibilityScope = VisibilityScope.PRIVATE
    source_origin: str = Field(default="owner_manual", min_length=1, max_length=120)
    tags: list[str] = Field(default_factory=list)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        """Normalize and validate non-empty title."""
        return normalize_title(value)

    @field_validator("source_origin")
    @classmethod
    def validate_origin(cls, value: str) -> str:
        """Normalize and validate source_origin."""
        return normalize_source_origin(value)

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, value: list[str]) -> list[str]:
        """Normalize and deduplicate tags."""
        return normalize_tags(value)


class UpdateDocumentRequest(BaseModel):
    """Strict OWNER payload for updating permitted document metadata."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=240)
    source_origin: str | None = Field(default=None, min_length=1, max_length=120)
    visibility_scope: VisibilityScope | None = None
    tags: list[str] | None = None

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str | None) -> str | None:
        """Normalize non-null title updates."""
        if value is None:
            return None
        return normalize_title(value)

    @field_validator("source_origin")
    @classmethod
    def validate_origin(cls, value: str | None) -> str | None:
        """Normalize non-null source_origin updates."""
        if value is None:
            return None
        return normalize_source_origin(value)

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, value: list[str] | None) -> list[str] | None:
        """Normalize non-null tag list updates."""
        if value is None:
            return None
        return normalize_tags(value)

    @model_validator(mode="after")
    def validate_non_empty_patch(self) -> "UpdateDocumentRequest":
        """Reject empty PATCH payloads with no mutable fields."""
        if (
            self.title is None
            and self.source_origin is None
            and self.visibility_scope is None
            and self.tags is None
        ):
            raise ValueError("At least one updatable field must be provided.")
        return self


class ConfirmDocumentRequest(BaseModel):
    """Strict OWNER payload for explicit epistemic verification or revocation."""

    model_config = ConfigDict(extra="forbid")

    verification_status: VerificationStatus
    epistemic_tier: EpistemicTier

    @model_validator(mode="after")
    def validate_epistemic_combination(self) -> "ConfirmDocumentRequest":
        """Enforce epistemic honesty between verification_status and epistemic_tier."""
        if self.epistemic_tier not in ALLOWED_DOCUMENT_EPISTEMIC_TIERS:
            raise ValueError(
                "Documents cannot use MIXED epistemic_tier; choose VERIFIED_FACT, "
                "EXPLICIT_OPINION, or AI_INFERENCE."
            )
        if self.verification_status == VerificationStatus.UNVERIFIED:
            if self.epistemic_tier != EpistemicTier.AI_INFERENCE:
                raise ValueError(
                    "Unverified documents must have epistemic_tier='AI_INFERENCE'."
                )
        else:
            if self.epistemic_tier not in PROMOTED_DOCUMENT_EPISTEMIC_TIERS:
                raise ValueError(
                    "Confirmed documents must specify epistemic_tier as "
                    "'VERIFIED_FACT' or 'EXPLICIT_OPINION'."
                )
        return self


class DocumentRecord(BaseModel):
    """Server-side representation of a MongoDB `documents` record."""

    id: str
    title: str
    source_type: DocumentSourceType
    source_origin: str
    original_filename: str | None = None
    file_size_bytes: int = Field(ge=0)
    file_hash: str
    visibility_scope: VisibilityScope
    epistemic_tier: EpistemicTier
    verification_status: VerificationStatus
    tags: list[str] = Field(default_factory=list)
    ingestion_status: IngestionStatus
    version: int = Field(default=1, ge=1)
    chunk_count: int = Field(ge=0)
    expected_chunk_count: int = Field(ge=0)
    metadata_sync_verified: bool = False
    requires_reindex: bool = False
    embedding_model: str | None = None
    embedding_model_version: str | None = None
    embedding_dimensions: int | None = None
    last_error: str | None = None
    uploaded_by: str
    confirmed_by: str | None = None
    confirmed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class DocumentResponse(BaseModel):
    """API response DTO for document metadata (never includes raw text or vectors)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    source_type: DocumentSourceType
    source_origin: str
    original_filename: str | None = None
    file_size_bytes: int
    file_hash: str
    visibility_scope: VisibilityScope
    epistemic_tier: EpistemicTier
    verification_status: VerificationStatus
    tags: list[str]
    ingestion_status: IngestionStatus
    version: int = 1
    chunk_count: int
    expected_chunk_count: int
    metadata_sync_verified: bool
    requires_reindex: bool
    embedding_model: str | None = None
    embedding_model_version: str | None = None
    embedding_dimensions: int | None = None
    last_error: str | None = None
    uploaded_by: str
    confirmed_by: str | None = None
    confirmed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_record(cls, record: DocumentRecord) -> "DocumentResponse":
        """Map an internal DocumentRecord to its safe HTTP response DTO."""
        return cls(
            id=record.id,
            title=record.title,
            source_type=record.source_type,
            source_origin=record.source_origin,
            original_filename=record.original_filename,
            file_size_bytes=record.file_size_bytes,
            file_hash=record.file_hash,
            visibility_scope=record.visibility_scope,
            epistemic_tier=record.epistemic_tier,
            verification_status=record.verification_status,
            tags=list(record.tags),
            ingestion_status=record.ingestion_status,
            version=record.version,
            chunk_count=record.chunk_count,
            expected_chunk_count=record.expected_chunk_count,
            metadata_sync_verified=record.metadata_sync_verified,
            requires_reindex=record.requires_reindex,
            embedding_model=record.embedding_model,
            embedding_model_version=record.embedding_model_version,
            embedding_dimensions=record.embedding_dimensions,
            last_error=record.last_error,
            uploaded_by=record.uploaded_by,
            confirmed_by=record.confirmed_by,
            confirmed_at=record.confirmed_at,
            created_at=record.created_at,
            updated_at=record.updated_at,
        )


class DocumentListResponse(BaseModel):
    """Paginated response wrapper for document metadata listings."""

    items: list[DocumentResponse]
    total: int
    limit: int
    skip: int


class DocumentChunkResponse(BaseModel):
    """Safe chunk inspection DTO strictly omitting raw float embedding vectors."""

    model_config = ConfigDict(extra="forbid")

    id: str
    document_id: str
    chunk_index: int = Field(ge=0)
    content: str
    visibility_scope: VisibilityScope
    epistemic_tier: EpistemicTier
    verification_status: VerificationStatus
    embedding_model: str
    embedding_model_version: str
    embedding_dimensions: int = Field(ge=1)
    token_count: int = Field(ge=0)
    document_title: str = ""
    source_origin: str = ""
    created_at: datetime | None = None


class DocumentChunkListResponse(BaseModel):
    """Paginated chunk inspection response for a specific document."""

    document_id: str
    items: list[DocumentChunkResponse]
    total: int
    limit: int
    skip: int


class DocumentDeleteResponse(BaseModel):
    """Confirmation payload returned after safe document + chunk deletion."""

    deleted: bool
    document_id: str
    deleted_chunks: int = Field(ge=0)
