"""Authenticated OWNER-only HTTP endpoints for IQBAL AI Knowledge Base."""

import hashlib
from pathlib import PureWindowsPath
from typing import Any

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Path,
    Query,
    Request,
    UploadFile,
    status,
)
from pydantic import ValidationError
from pymongo.asynchronous.database import AsyncDatabase

from app.core.config import Settings, get_settings
from app.core.database import get_database
from app.core.logging import correlation_id_ctx
from app.modules.audit.service import AuditService
from app.modules.auth.models import AuthenticatedUser
from app.modules.intelligence.guards import (
    InMemoryUserRateLimiter,
    RateLimitExceededError,
)
from app.modules.knowledge.chunker import (
    ChunkingError,
)
from app.modules.knowledge.extractors import (
    DocumentExtractionError,
    PayloadTooLargeError,
    UnsupportedDocumentTypeError,
    detect_source_type,
    extract_document_from_bytes,
    prepare_manual_note_payload,
    read_upload_bytes_bounded,
    sanitize_filename,
)
from app.modules.knowledge.guards import (
    DocumentConcurrencyError,
    DocumentOperationGuard,
)
from app.modules.knowledge.models import (
    ConfirmDocumentRequest,
    CreateManualNoteRequest,
    DocumentChunkListResponse,
    DocumentDeleteResponse,
    DocumentListResponse,
    DocumentResponse,
    DocumentSourceType,
    IngestionStatus,
    UpdateDocumentRequest,
    normalize_source_origin,
    normalize_tags,
    normalize_title,
)
from app.modules.knowledge.repository import (
    DocumentNotFoundError,
    DocumentStateConflictError,
    DuplicateDocumentError,
    InvalidDocumentRecordError,
    KnowledgeRepository,
)
from app.modules.knowledge.service import (
    KnowledgeAuditError,
    KnowledgeContentMissingError,
    KnowledgeEmbeddingTimeoutError,
    KnowledgeService,
    KnowledgeUnavailableError,
)
from app.modules.permissions.dependencies import require_roles
from app.modules.permissions.models import Role, VisibilityScope
from app.modules.permissions.service import AuthorizationError
from app.providers.embedding import EmbeddingProvider
from app.providers.gemini_embedding import GeminiEmbeddingProvider
from app.providers.mongo_numpy_vector_store import MongoNumpyVectorStore
from app.providers.vector_store import VectorStoreProvider, VerificationStatus

knowledge_router = APIRouter(prefix="/documents", tags=["knowledge"])

_ALLOWED_UPLOAD_FORM_FIELDS: frozenset[str] = frozenset(
    {"file", "title", "visibility_scope", "source_origin", "tags"}
)


def get_embedding_provider(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> EmbeddingProvider:
    """FastAPI dependency providing an app-scoped EmbeddingProvider adapter."""
    api_key_digest = hashlib.sha256(settings.GEMINI_API_KEY.encode("utf-8")).hexdigest()
    cache_key = (
        settings.EMBEDDING_MODEL,
        settings.EMBEDDING_MODEL_VERSION,
        settings.EMBEDDING_DIMENSIONS,
        settings.EMBEDDING_BATCH_SIZE,
        settings.EMBEDDING_TIMEOUT_SECONDS,
        api_key_digest,
    )
    cached_key = getattr(request.app.state, "embedding_provider_key", None)
    cached_provider = getattr(request.app.state, "embedding_provider", None)
    if cached_provider is not None and cached_key == cache_key:
        return cached_provider
    provider = GeminiEmbeddingProvider.from_settings(settings)
    request.app.state.embedding_provider = provider
    request.app.state.embedding_provider_key = cache_key
    return provider


def get_vector_store(
    db: AsyncDatabase[dict[str, Any]] = Depends(get_database),
    settings: Settings = Depends(get_settings),
) -> VectorStoreProvider:
    """FastAPI dependency providing the configured VectorStoreProvider."""
    return MongoNumpyVectorStore(
        db,
        max_candidate_chunks=settings.RAG_MAX_CANDIDATE_CHUNKS,
    )


def get_knowledge_repository(
    db: AsyncDatabase[dict[str, Any]] = Depends(get_database),
) -> KnowledgeRepository:
    """FastAPI dependency returning KnowledgeRepository."""
    return KnowledgeRepository(db)


def get_audit_service(
    db: AsyncDatabase[dict[str, Any]] = Depends(get_database),
) -> AuditService:
    """FastAPI dependency returning append-only AuditService."""
    return AuditService(db)


def get_knowledge_rate_limiter(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> InMemoryUserRateLimiter:
    """Return app-scoped local per-user rate limiter for ingestion/re-index."""
    limiter = getattr(request.app.state, "knowledge_rate_limiter", None)
    if limiter is None:
        limiter = InMemoryUserRateLimiter(
            max_requests=settings.KNOWLEDGE_RATE_LIMIT_REQUESTS,
            window_seconds=settings.KNOWLEDGE_RATE_LIMIT_WINDOW_SECONDS,
        )
        request.app.state.knowledge_rate_limiter = limiter
    return limiter


def get_document_operation_guard(request: Request) -> DocumentOperationGuard:
    """Return app-scoped concurrency guard for document mutations."""
    guard = getattr(request.app.state, "document_operation_guard", None)
    if guard is None:
        guard = DocumentOperationGuard()
        request.app.state.document_operation_guard = guard
    return guard


def get_knowledge_service(
    repository: KnowledgeRepository = Depends(get_knowledge_repository),
    embedding_provider: EmbeddingProvider = Depends(get_embedding_provider),
    vector_store: VectorStoreProvider = Depends(get_vector_store),
    audit_service: AuditService = Depends(get_audit_service),
    operation_guard: DocumentOperationGuard = Depends(get_document_operation_guard),
    rate_limiter: InMemoryUserRateLimiter = Depends(get_knowledge_rate_limiter),
    settings: Settings = Depends(get_settings),
) -> KnowledgeService:
    """FastAPI dependency constructing KnowledgeService."""
    return KnowledgeService(
        repository=repository,
        embedding_provider=embedding_provider,
        vector_store=vector_store,
        audit_service=audit_service,
        operation_guard=operation_guard,
        rate_limiter=rate_limiter,
        chunk_size_chars=settings.KNOWLEDGE_CHUNK_SIZE_CHARS,
        chunk_overlap_chars=settings.KNOWLEDGE_CHUNK_OVERLAP_CHARS,
        max_chunks_per_document=settings.KNOWLEDGE_MAX_CHUNKS_PER_DOCUMENT,
    )


def _derive_default_title(sanitized_filename: str) -> str:
    """Derive a clean human-readable default title from a sanitized filename."""
    stem = PureWindowsPath(sanitized_filename).stem.replace("_", " ").replace("-", " ")
    candidate = " ".join(stem.split()) or sanitized_filename
    return normalize_title(candidate)


def _parse_upload_tags(raw_tags: list[str]) -> list[str]:
    """Expand comma-separated or repeated form tags into validated normalized tags."""
    expanded: list[str] = []
    for item in raw_tags:
        for part in item.split(","):
            if part.strip():
                expanded.append(part.strip())
    return normalize_tags(expanded)


@knowledge_router.post(
    "/upload",
    response_model=DocumentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    visibility_scope: VisibilityScope = Form(default=VisibilityScope.PRIVATE),
    source_origin: str = Form(default="owner_upload"),
    tags: list[str] = Form(default=[]),
    owner: AuthenticatedUser = Depends(require_roles(Role.OWNER)),
    service: KnowledgeService = Depends(get_knowledge_service),
    settings: Settings = Depends(get_settings),
) -> DocumentResponse:
    """Upload, extract, chunk, embed, and index a file (OWNER only)."""
    correlation_id = correlation_id_ctx.get("-")
    try:
        form_data = await request.form()
        unexpected_fields = sorted(
            set(form_data.keys()) - _ALLOWED_UPLOAD_FORM_FIELDS
        )
        if unexpected_fields:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Unexpected or protected form metadata fields were supplied.",
            )

        sanitized_name = sanitize_filename(file.filename)
        detect_source_type(sanitized_name, content_type=file.content_type)
        resolved_title = (
            normalize_title(title)
            if title is not None
            else _derive_default_title(sanitized_name)
        )
        resolved_origin = normalize_source_origin(source_origin)
        resolved_tags = _parse_upload_tags(tags)

        raw_bytes = await read_upload_bytes_bounded(
            file, max_bytes=settings.KNOWLEDGE_MAX_UPLOAD_BYTES
        )
        payload = await extract_document_from_bytes(
            raw_bytes=raw_bytes,
            filename=sanitized_name,
            content_type=file.content_type,
            max_pdf_pages=settings.KNOWLEDGE_MAX_PDF_PAGES,
            max_extracted_chars=settings.KNOWLEDGE_MAX_EXTRACTED_CHARS,
            extraction_timeout_seconds=settings.KNOWLEDGE_EXTRACTION_TIMEOUT_SECONDS,
        )

        record = await service.ingest_payload(
            owner,
            payload=payload,
            title=resolved_title,
            visibility_scope=visibility_scope,
            source_origin=resolved_origin,
            tags=resolved_tags,
            correlation_id=correlation_id,
        )
        return DocumentResponse.from_record(record)
    except HTTPException:
        raise
    except AuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    except RateLimitExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    except PayloadTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=str(exc)
        ) from exc
    except UnsupportedDocumentTypeError as exc:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=str(exc)
        ) from exc
    except (DocumentExtractionError, ChunkingError, ValueError, ValidationError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    except (DuplicateDocumentError, DocumentConcurrencyError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except KnowledgeEmbeddingTimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc)
        ) from exc
    except (
        KnowledgeAuditError,
        KnowledgeUnavailableError,
        InvalidDocumentRecordError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    finally:
        await file.close()


@knowledge_router.post(
    "/notes",
    response_model=DocumentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_manual_note(
    payload: CreateManualNoteRequest,
    owner: AuthenticatedUser = Depends(require_roles(Role.OWNER)),
    service: KnowledgeService = Depends(get_knowledge_service),
    settings: Settings = Depends(get_settings),
) -> DocumentResponse:
    """Create, chunk, embed, and index a manual note (OWNER only)."""
    correlation_id = correlation_id_ctx.get("-")
    try:
        extracted = prepare_manual_note_payload(
            content=payload.content,
            max_bytes=settings.KNOWLEDGE_MAX_UPLOAD_BYTES,
            max_chars=settings.KNOWLEDGE_MAX_EXTRACTED_CHARS,
        )
        record = await service.create_manual_note(
            owner,
            request_data=payload,
            payload=extracted,
            correlation_id=correlation_id,
        )
        return DocumentResponse.from_record(record)
    except AuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    except RateLimitExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    except PayloadTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=str(exc)
        ) from exc
    except (DocumentExtractionError, ChunkingError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    except (DuplicateDocumentError, DocumentConcurrencyError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except KnowledgeEmbeddingTimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc)
        ) from exc
    except (
        KnowledgeAuditError,
        KnowledgeUnavailableError,
        InvalidDocumentRecordError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc


@knowledge_router.get("", response_model=DocumentListResponse)
async def list_documents(
    limit: int = Query(default=50, ge=1, le=200),
    skip: int = Query(default=0, ge=0, le=10000),
    visibility_scope: VisibilityScope | None = Query(default=None),
    ingestion_status: IngestionStatus | None = Query(default=None),
    verification_status: VerificationStatus | None = Query(default=None),
    source_type: DocumentSourceType | None = Query(default=None),
    tag: str | None = Query(default=None, max_length=48),
    owner: AuthenticatedUser = Depends(require_roles(Role.OWNER)),
    service: KnowledgeService = Depends(get_knowledge_service),
) -> DocumentListResponse:
    """List knowledge document metadata cleanly without extracted text (OWNER only)."""
    try:
        records, total = await service.list_documents(
            owner,
            limit=limit,
            skip=skip,
            visibility_scope=visibility_scope,
            ingestion_status=ingestion_status,
            verification_status=verification_status,
            source_type=source_type,
            tag=tag,
        )
    except AuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    except InvalidDocumentRecordError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc

    return DocumentListResponse(
        items=[DocumentResponse.from_record(rec) for rec in records],
        total=total,
        limit=limit,
        skip=skip,
    )


@knowledge_router.get("/{document_id}", response_model=DocumentResponse)
async def get_document(
    document_id: str = Path(..., min_length=1, max_length=64),
    owner: AuthenticatedUser = Depends(require_roles(Role.OWNER)),
    service: KnowledgeService = Depends(get_knowledge_service),
) -> DocumentResponse:
    """Retrieve metadata for a single document (OWNER only)."""
    try:
        record = await service.get_document(owner, document_id)
    except AuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    except DocumentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except InvalidDocumentRecordError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    return DocumentResponse.from_record(record)


@knowledge_router.patch("/{document_id}", response_model=DocumentResponse)
async def update_document(
    payload: UpdateDocumentRequest,
    document_id: str = Path(..., min_length=1, max_length=64),
    owner: AuthenticatedUser = Depends(require_roles(Role.OWNER)),
    service: KnowledgeService = Depends(get_knowledge_service),
) -> DocumentResponse:
    """Update allowed document metadata and synchronize chunks fail-closed (OWNER only)."""
    correlation_id = correlation_id_ctx.get("-")
    try:
        record = await service.update_document(
            owner,
            document_id,
            payload,
            correlation_id=correlation_id,
        )
    except AuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    except DocumentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except (DocumentConcurrencyError, DocumentStateConflictError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except (
        KnowledgeAuditError,
        KnowledgeUnavailableError,
        InvalidDocumentRecordError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    return DocumentResponse.from_record(record)


@knowledge_router.post("/{document_id}/confirm", response_model=DocumentResponse)
async def confirm_document(
    payload: ConfirmDocumentRequest,
    document_id: str = Path(..., min_length=1, max_length=64),
    owner: AuthenticatedUser = Depends(require_roles(Role.OWNER)),
    service: KnowledgeService = Depends(get_knowledge_service),
) -> DocumentResponse:
    """Explicitly promote or revoke document verification & epistemic tier (OWNER only)."""
    correlation_id = correlation_id_ctx.get("-")
    try:
        record = await service.confirm_document(
            owner,
            document_id,
            payload,
            correlation_id=correlation_id,
        )
    except AuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    except DocumentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except (DocumentConcurrencyError, DocumentStateConflictError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except (
        KnowledgeAuditError,
        KnowledgeUnavailableError,
        InvalidDocumentRecordError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    return DocumentResponse.from_record(record)


@knowledge_router.post("/{document_id}/reindex", response_model=DocumentResponse)
async def reindex_document(
    document_id: str = Path(..., min_length=1, max_length=64),
    owner: AuthenticatedUser = Depends(require_roles(Role.OWNER)),
    service: KnowledgeService = Depends(get_knowledge_service),
) -> DocumentResponse:
    """Re-chunk, re-embed, and re-verify a document safely (OWNER only)."""
    correlation_id = correlation_id_ctx.get("-")
    try:
        record = await service.reindex_document(
            owner,
            document_id,
            correlation_id=correlation_id,
        )
    except AuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    except RateLimitExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    except DocumentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except (DocumentConcurrencyError, DocumentStateConflictError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except (KnowledgeContentMissingError, ChunkingError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    except KnowledgeEmbeddingTimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc)
        ) from exc
    except (
        KnowledgeAuditError,
        KnowledgeUnavailableError,
        InvalidDocumentRecordError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    return DocumentResponse.from_record(record)


@knowledge_router.delete("/{document_id}", response_model=DocumentDeleteResponse)
async def delete_document(
    document_id: str = Path(..., min_length=1, max_length=64),
    owner: AuthenticatedUser = Depends(require_roles(Role.OWNER)),
    service: KnowledgeService = Depends(get_knowledge_service),
) -> DocumentDeleteResponse:
    """Safely delete document chunks first, then document content and metadata (OWNER only)."""
    correlation_id = correlation_id_ctx.get("-")
    try:
        return await service.delete_document(
            owner,
            document_id,
            correlation_id=correlation_id,
        )
    except AuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    except DocumentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except (DocumentConcurrencyError, DocumentStateConflictError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except (
        KnowledgeAuditError,
        KnowledgeUnavailableError,
        InvalidDocumentRecordError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc


@knowledge_router.get("/{document_id}/chunks", response_model=DocumentChunkListResponse)
async def list_document_chunks(
    document_id: str = Path(..., min_length=1, max_length=64),
    limit: int = Query(default=50, ge=1, le=200),
    skip: int = Query(default=0, ge=0, le=10000),
    owner: AuthenticatedUser = Depends(require_roles(Role.OWNER)),
    service: KnowledgeService = Depends(get_knowledge_service),
) -> DocumentChunkListResponse:
    """Inspect paginated chunks for a document strictly without embedding vectors (OWNER only)."""
    try:
        items, total = await service.list_document_chunks(
            owner,
            document_id,
            limit=limit,
            skip=skip,
        )
    except AuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    except DocumentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except InvalidDocumentRecordError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc

    return DocumentChunkListResponse(
        document_id=document_id,
        items=items,
        total=total,
        limit=limit,
        skip=skip,
    )
