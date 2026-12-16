"""Knowledge ingestion, verification, synchronization, re-indexing, and audit service."""

import logging
from typing import Any

from pymongo.errors import PyMongoError

from app.modules.audit.models import AuditEventCreate
from app.modules.audit.service import AuditService
from app.modules.auth.models import AuthenticatedUser
from app.modules.intelligence.guards import InMemoryUserRateLimiter
from app.modules.intelligence.models import EpistemicTier
from app.modules.knowledge.chunker import TextChunk, chunk_text_deterministically
from app.modules.knowledge.extractors import ExtractedDocumentPayload
from app.modules.knowledge.guards import DocumentOperationGuard
from app.modules.knowledge.models import (
    ConfirmDocumentRequest,
    CreateManualNoteRequest,
    DocumentChunkResponse,
    DocumentDeleteResponse,
    DocumentRecord,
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
    KnowledgeRepository,
    utc_now_ms,
)
from app.modules.permissions.models import Role, VisibilityScope
from app.modules.permissions.service import AuthorizationError
from app.providers.embedding import (
    EmbeddingConfigurationError,
    EmbeddingProvider,
    EmbeddingProviderError,
    EmbeddingTaskType,
    EmbeddingTimeoutError,
)
from app.providers.vector_store import (
    VectorChunkRecord,
    VectorMetadataSyncError,
    VectorStoreError,
    VectorStoreProvider,
    VerificationStatus,
)

logger = logging.getLogger(__name__)


class KnowledgeAuditError(Exception):
    """Raised when required knowledge audit logging fails."""


class KnowledgeEmbeddingTimeoutError(Exception):
    """Raised when Gemini embedding generation exceeds configured timeout."""


class KnowledgeUnavailableError(Exception):
    """Raised when embedding, vector storage, or persistence cannot complete safely."""


class KnowledgeContentMissingError(Exception):
    """Raised when a document lacks stored extracted text required for re-indexing."""


def _require_owner(actor: AuthenticatedUser) -> None:
    """Enforce OWNER-only knowledge management defense in depth."""
    if actor.role != Role.OWNER:
        raise AuthorizationError("Only the OWNER may manage knowledge documents.")


class KnowledgeService:
    """Orchestrates fail-closed document ingestion, sync, verification, and deletion."""

    def __init__(
        self,
        *,
        repository: KnowledgeRepository,
        embedding_provider: EmbeddingProvider,
        vector_store: VectorStoreProvider,
        audit_service: AuditService,
        operation_guard: DocumentOperationGuard,
        rate_limiter: InMemoryUserRateLimiter,
        chunk_size_chars: int = 1000,
        chunk_overlap_chars: int = 150,
        max_chunks_per_document: int = 500,
    ) -> None:
        self._repository = repository
        self._embedding_provider = embedding_provider
        self._vector_store = vector_store
        self._audit_service = audit_service
        self._operation_guard = operation_guard
        self._rate_limiter = rate_limiter
        self._chunk_size_chars = chunk_size_chars
        self._chunk_overlap_chars = chunk_overlap_chars
        self._max_chunks_per_document = max_chunks_per_document

    async def _best_effort_audit_failure(
        self,
        *,
        actor: AuthenticatedUser,
        correlation_id: str,
        action: str,
        resource_id: str | None,
        metadata: dict[str, Any],
    ) -> None:
        """Record sanitized failure audit events without masking primary errors."""
        try:
            await self._audit_service.record_event(
                AuditEventCreate(
                    correlation_id=correlation_id,
                    actor_user_id=actor.id,
                    actor_role=actor.role.value,
                    action=action,
                    resource_type="document",
                    resource_id=resource_id,
                    outcome="ERROR",
                    metadata=metadata,
                )
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Best-effort failure audit write failed (%s): %s",
                action,
                type(exc).__name__,
            )

    async def _cleanup_chunks_fail_closed(
        self,
        document_id: str,
        *,
        reason: str,
    ) -> tuple[int | None, bool]:
        """Delete document chunks after failure and verify 0 remain via count_by_document_id.

        Returns `(remaining_chunks_count_or_none, cleanup_confirmed)`.
        Never reports `(0, True)` unless deletion succeeded AND count_by_document_id() == 0.
        """
        delete_ok = False
        try:
            await self._vector_store.delete_by_document_id(document_id)
            delete_ok = True
        except Exception as exc:  # noqa: BLE001
            logger.critical(
                "CRITICAL: Chunk cleanup delete failed for document %s after %s (%s).",
                document_id,
                reason,
                type(exc).__name__,
            )

        try:
            remaining = int(await self._vector_store.count_by_document_id(document_id))
        except Exception as exc:  # noqa: BLE001
            logger.critical(
                "CRITICAL: Chunk count verification failed for document %s after %s (%s).",
                document_id,
                reason,
                type(exc).__name__,
            )
            return None, False

        if not delete_ok or remaining != 0:
            logger.critical(
                "CRITICAL: Chunk cleanup incomplete for document %s after %s "
                "(delete_ok=%s, remaining_chunks=%d).",
                document_id,
                reason,
                delete_ok,
                remaining,
            )
            return remaining, False
        return 0, True

    @staticmethod
    def _snapshot_mutable_metadata(doc: DocumentRecord) -> dict[str, Any]:
        """Capture full pre-mutation metadata fields for conditional failure recovery."""
        return {
            "title": doc.title,
            "source_origin": doc.source_origin,
            "visibility_scope": doc.visibility_scope.value,
            "tags": list(doc.tags),
            "verification_status": doc.verification_status.value,
            "epistemic_tier": doc.epistemic_tier.value,
            "confirmed_by": doc.confirmed_by,
            "confirmed_at": doc.confirmed_at,
        }

    async def _restore_cleanup_and_mark_failed(
        self,
        *,
        document_id: str,
        expected_version: int,
        expected_statuses: tuple[IngestionStatus, ...],
        restored_fields: dict[str, Any],
        reason: str,
        error_on_cleaned: str,
        error_on_unconfirmed: str,
        fallback_chunk_count: int,
    ) -> tuple[int, bool, str]:
        """Purge chunks fail-closed, restore previous metadata, and mark FAILED conditionally."""
        remaining, cleanup_confirmed = await self._cleanup_chunks_fail_closed(
            document_id, reason=reason
        )
        safe_chunk_count = (
            remaining
            if remaining is not None
            else (fallback_chunk_count if fallback_chunk_count > 0 else 1)
        )
        final_error = error_on_cleaned if cleanup_confirmed else error_on_unconfirmed
        try:
            _restored, cas_matched = await self._repository.restore_and_mark_failed(
                document_id,
                expected_version=expected_version,
                expected_statuses=expected_statuses,
                restored_fields=restored_fields,
                last_error=final_error,
                chunk_count=safe_chunk_count,
                requires_reindex=True,
            )
            if not cas_matched:
                logger.critical(
                    "CRITICAL: Conditional failure recovery skipped for document %s (%s) "
                    "because a newer concurrent version superseded state.",
                    document_id,
                    reason,
                )
        except PyMongoError as exc:
            logger.critical(
                "CRITICAL: Failed to restore previous metadata / FAILED status for document %s (%s: %s).",
                document_id,
                reason,
                type(exc).__name__,
            )
        return safe_chunk_count, cleanup_confirmed, final_error

    async def _embed_store_and_verify(
        self,
        *,
        doc: DocumentRecord,
        chunks: list[TextChunk],
        actor: AuthenticatedUser,
        correlation_id: str,
        audit_action: str,
    ) -> DocumentRecord:
        """Embed chunks, persist vectors, verify counts, mark INDEXED, and audit.

        Never allows `doc` to remain or transition to INDEXED if any stage fails.
        """
        texts = [chunk.content for chunk in chunks]
        try:
            embeddings = await self._embedding_provider.embed_batch(
                texts, task_type=EmbeddingTaskType.RETRIEVAL_DOCUMENT
            )
        except EmbeddingTimeoutError as exc:
            await self._cleanup_chunks_fail_closed(doc.id, reason="embedding_timeout")
            await self._repository.mark_failed(
                doc.id,
                last_error="Embedding generation timed out; document requires re-index.",
                chunk_count=0,
                requires_reindex=True,
            )
            await self._best_effort_audit_failure(
                actor=actor,
                correlation_id=correlation_id,
                action=audit_action,
                resource_id=doc.id,
                metadata={
                    "event_category": "knowledge",
                    "visibility_scope": doc.visibility_scope.value,
                    "reason": "embedding_timeout",
                },
            )
            raise KnowledgeEmbeddingTimeoutError(
                "Embedding generation timed out while processing document."
            ) from exc
        except (EmbeddingConfigurationError, EmbeddingProviderError) as exc:
            await self._cleanup_chunks_fail_closed(doc.id, reason="embedding_error")
            await self._repository.mark_failed(
                doc.id,
                last_error="Embedding provider failed; document requires re-index.",
                chunk_count=0,
                requires_reindex=True,
            )
            await self._best_effort_audit_failure(
                actor=actor,
                correlation_id=correlation_id,
                action=audit_action,
                resource_id=doc.id,
                metadata={
                    "event_category": "knowledge",
                    "visibility_scope": doc.visibility_scope.value,
                    "reason": "embedding_error",
                },
            )
            raise KnowledgeUnavailableError(
                "Embedding service is temporarily unavailable."
            ) from exc

        if len(embeddings) != len(chunks):
            await self._cleanup_chunks_fail_closed(
                doc.id, reason="embedding_count_mismatch"
            )
            await self._repository.mark_failed(
                doc.id,
                last_error="Embedding vector count mismatch; document requires re-index.",
                chunk_count=0,
                requires_reindex=True,
            )
            raise KnowledgeUnavailableError(
                "Embedding provider returned an inconsistent vector count."
            )

        expected_model = self._embedding_provider.model_name
        expected_version = self._embedding_provider.model_version
        expected_dims = self._embedding_provider.dimensions

        now = utc_now_ms()
        vector_records: list[VectorChunkRecord] = []
        for chunk, emb in zip(chunks, embeddings, strict=True):
            if (
                emb.model != expected_model
                or emb.model_version != expected_version
                or emb.dimensions != expected_dims
            ):
                await self._cleanup_chunks_fail_closed(
                    doc.id, reason="embedding_metadata_mismatch"
                )
                await self._repository.mark_failed(
                    doc.id,
                    last_error="Embedding metadata mismatch; document requires re-index.",
                    chunk_count=0,
                    requires_reindex=True,
                )
                raise KnowledgeUnavailableError(
                    "Embedding provider output did not match configured model metadata."
                )

            vector_records.append(
                VectorChunkRecord(
                    document_id=doc.id,
                    chunk_index=chunk.chunk_index,
                    content=chunk.content,
                    visibility_scope=doc.visibility_scope,
                    epistemic_tier=doc.epistemic_tier,
                    verification_status=doc.verification_status,
                    embedding=emb.vector,
                    embedding_model=emb.model,
                    embedding_model_version=emb.model_version,
                    embedding_dimensions=emb.dimensions,
                    token_count=chunk.token_count,
                    document_title=doc.title,
                    source_origin=doc.source_origin,
                    created_at=now,
                )
            )

        try:
            affected = await self._vector_store.upsert_chunks(vector_records)
            persisted_count = await self._vector_store.count_by_document_id(doc.id)
        except VectorStoreError as exc:
            remaining, confirmed = await self._cleanup_chunks_fail_closed(
                doc.id, reason="vector_upsert_error"
            )
            safe_count = remaining if remaining is not None else max(1, len(chunks))
            err_msg = (
                "Chunk storage failed and partial chunks were cleaned up; re-index required."
                if confirmed
                else "Chunk storage failed and cleanup could not be confirmed; re-index or delete required."
            )
            await self._repository.mark_failed(
                doc.id,
                last_error=err_msg,
                chunk_count=safe_count,
                requires_reindex=True,
                expected_version=doc.version,
            )
            await self._best_effort_audit_failure(
                actor=actor,
                correlation_id=correlation_id,
                action=audit_action,
                resource_id=doc.id,
                metadata={
                    "event_category": "knowledge",
                    "visibility_scope": doc.visibility_scope.value,
                    "reason": "vector_upsert_error",
                },
            )
            raise KnowledgeUnavailableError(
                "Failed to persist document chunks safely."
            ) from exc

        if affected != len(chunks) or persisted_count != len(chunks):
            remaining, confirmed = await self._cleanup_chunks_fail_closed(
                doc.id, reason="chunk_count_verification_failed"
            )
            safe_count = (
                remaining
                if remaining is not None
                else max(1, persisted_count if persisted_count >= 0 else len(chunks))
            )
            err_msg = (
                "Stored chunk count verification failed; document was not marked INDEXED."
                if confirmed
                else "Stored chunk count mismatch and cleanup could not be confirmed; re-index required."
            )
            await self._repository.mark_failed(
                doc.id,
                last_error=err_msg,
                chunk_count=safe_count,
                requires_reindex=True,
                expected_version=doc.version,
            )
            raise KnowledgeUnavailableError(
                "Persisted chunk count verification failed."
            )

        try:
            indexed_doc = await self._repository.mark_indexed(
                doc.id,
                expected_chunk_count=len(chunks),
                chunk_count=persisted_count,
                embedding_model=expected_model,
                embedding_model_version=expected_version,
                embedding_dimensions=expected_dims,
            )
        except (PyMongoError, DocumentStateConflictError, DocumentNotFoundError) as exc:
            remaining, _confirmed = await self._cleanup_chunks_fail_closed(
                doc.id, reason="mark_indexed_failed"
            )
            safe_count = remaining if remaining is not None else len(chunks)
            try:
                await self._repository.mark_failed(
                    doc.id,
                    last_error="Failed to finalize INDEXED document state.",
                    chunk_count=safe_count,
                    requires_reindex=True,
                    expected_version=doc.version,
                )
            except PyMongoError:
                pass
            raise KnowledgeUnavailableError(
                "Failed to finalize document indexing state."
            ) from exc

        try:
            await self._audit_service.record_event(
                AuditEventCreate(
                    correlation_id=correlation_id,
                    actor_user_id=actor.id,
                    actor_role=actor.role.value,
                    action=audit_action,
                    resource_type="document",
                    resource_id=indexed_doc.id,
                    outcome="SUCCESS",
                    metadata={
                        "event_category": "knowledge",
                        "source_type": indexed_doc.source_type.value,
                        "visibility_scope": indexed_doc.visibility_scope.value,
                        "epistemic_tier": indexed_doc.epistemic_tier.value,
                        "verification_status": indexed_doc.verification_status.value,
                        "chunk_count": indexed_doc.chunk_count,
                        "file_size_bytes": indexed_doc.file_size_bytes,
                        "embedding_model": expected_model,
                        "embedding_model_version": expected_version,
                        "embedding_dimensions": expected_dims,
                    },
                )
            )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "Required %s audit write failed (%s); rolling back INDEXED status.",
                audit_action,
                type(exc).__name__,
            )
            remaining, confirmed = await self._cleanup_chunks_fail_closed(
                indexed_doc.id, reason=f"{audit_action}_audit_failed"
            )
            safe_count = remaining if remaining is not None else indexed_doc.chunk_count
            try:
                await self._repository.mark_failed(
                    indexed_doc.id,
                    last_error=(
                        "Audit logging failed; indexing was rolled back fail-closed."
                        if confirmed
                        else "Audit logging failed and chunk cleanup could not be confirmed; re-index required."
                    ),
                    chunk_count=safe_count,
                    requires_reindex=True,
                    expected_version=indexed_doc.version,
                )
            except PyMongoError:
                logger.critical(
                    "CRITICAL: Failed to revert document %s to FAILED after audit error.",
                    indexed_doc.id,
                )
            raise KnowledgeAuditError(
                f"Failed to record required {audit_action} audit event; document was not left INDEXED."
            ) from exc

        return indexed_doc

    async def ingest_payload(
        self,
        actor: AuthenticatedUser,
        *,
        payload: ExtractedDocumentPayload,
        title: str,
        visibility_scope: VisibilityScope,
        source_origin: str,
        tags: list[str],
        correlation_id: str,
    ) -> DocumentRecord:
        """Ingest validated document text through chunking, embedding, sync, and audit."""
        _require_owner(actor)
        await self._rate_limiter.check_and_consume(actor.id)

        cleaned_title = normalize_title(title)
        cleaned_origin = normalize_source_origin(source_origin)
        cleaned_tags = normalize_tags(tags)

        chunks = chunk_text_deterministically(
            payload.extracted_text,
            chunk_size_chars=self._chunk_size_chars,
            chunk_overlap_chars=self._chunk_overlap_chars,
            max_chunks=self._max_chunks_per_document,
        )

        async with self._operation_guard.acquire_hash(payload.file_hash):
            doc = await self._repository.create_pending_document(
                title=cleaned_title,
                source_type=payload.source_type,
                source_origin=cleaned_origin,
                original_filename=payload.original_filename,
                file_size_bytes=payload.file_size_bytes,
                file_hash=payload.file_hash,
                visibility_scope=visibility_scope,
                tags=cleaned_tags,
                expected_chunk_count=len(chunks),
                uploaded_by=actor.id,
            )

            try:
                await self._repository.upsert_document_content(
                    doc.id, payload.extracted_text
                )
            except PyMongoError as exc:
                await self._repository.delete_document_record(doc.id)
                raise KnowledgeUnavailableError(
                    "Failed to store extracted document content safely."
                ) from exc

            return await self._embed_store_and_verify(
                doc=doc,
                chunks=chunks,
                actor=actor,
                correlation_id=correlation_id,
                audit_action="DOC_UPLOAD",
            )

    async def create_manual_note(
        self,
        actor: AuthenticatedUser,
        *,
        request_data: CreateManualNoteRequest,
        payload: ExtractedDocumentPayload,
        correlation_id: str,
    ) -> DocumentRecord:
        """Create and index a manual knowledge note starting UNVERIFIED / AI_INFERENCE."""
        return await self.ingest_payload(
            actor,
            payload=payload,
            title=request_data.title,
            visibility_scope=request_data.visibility_scope,
            source_origin=request_data.source_origin,
            tags=request_data.tags,
            correlation_id=correlation_id,
        )

    async def list_documents(
        self,
        actor: AuthenticatedUser,
        *,
        limit: int = 50,
        skip: int = 0,
        visibility_scope: VisibilityScope | None = None,
        ingestion_status: IngestionStatus | None = None,
        verification_status: VerificationStatus | None = None,
        source_type: DocumentSourceType | None = None,
        tag: str | None = None,
    ) -> tuple[list[DocumentRecord], int]:
        """List document metadata for OWNER (never returns raw text or vectors)."""
        _require_owner(actor)
        return await self._repository.list_documents(
            limit=limit,
            skip=skip,
            visibility_scope=visibility_scope,
            ingestion_status=ingestion_status,
            verification_status=verification_status,
            source_type=source_type,
            tag=tag,
        )

    async def get_document(
        self,
        actor: AuthenticatedUser,
        document_id: str,
    ) -> DocumentRecord:
        """Retrieve a single document's metadata (OWNER only)."""
        _require_owner(actor)
        record = await self._repository.get_by_id(document_id)
        if record is None:
            raise DocumentNotFoundError("Document not found.")
        return record

    async def list_document_chunks(
        self,
        actor: AuthenticatedUser,
        document_id: str,
        *,
        limit: int = 50,
        skip: int = 0,
    ) -> tuple[list[DocumentChunkResponse], int]:
        """Inspect chunks for `document_id` strictly without raw embedding vectors."""
        _require_owner(actor)
        record = await self._repository.get_by_id(document_id)
        if record is None:
            raise DocumentNotFoundError("Document not found.")
        return await self._repository.list_chunks_by_document_id(
            record.id, limit=limit, skip=skip
        )

    async def _sync_metadata_mutation(
        self,
        *,
        actor: AuthenticatedUser,
        previous: DocumentRecord,
        updates: dict[str, Any],
        updated_field_names: list[str],
        correlation_id: str,
        audit_action: str,
        visibility_scope_arg: VisibilityScope | None = None,
        epistemic_tier_arg: EpistemicTier | None = None,
        verification_status_arg: VerificationStatus | None = None,
        title_arg: str | None = None,
        source_origin_arg: str | None = None,
        extra_audit_metadata: dict[str, Any] | None = None,
    ) -> DocumentRecord:
        """Apply metadata updates fail-closed and synchronize document chunks when needed."""
        snapshot_fields = self._snapshot_mutable_metadata(previous)
        chunk_sync_needed = any(
            arg is not None
            for arg in (
                visibility_scope_arg,
                epistemic_tier_arg,
                verification_status_arg,
                title_arg,
                source_origin_arg,
            )
        )

        # Case 1: Only document-level fields (e.g., tags) changed without chunk sync.
        if not chunk_sync_needed:
            updated = await self._repository.update_fields_preserving_status(
                previous.id,
                updates=updates,
                expected_version=previous.version,
            )
            audit_meta: dict[str, Any] = {
                "event_category": "knowledge",
                "visibility_scope": updated.visibility_scope.value,
                "updated_fields": updated_field_names,
            }
            if extra_audit_metadata:
                audit_meta.update(extra_audit_metadata)

            try:
                await self._audit_service.record_event(
                    AuditEventCreate(
                        correlation_id=correlation_id,
                        actor_user_id=actor.id,
                        actor_role=actor.role.value,
                        action=audit_action,
                        resource_type="document",
                        resource_id=updated.id,
                        outcome="SUCCESS",
                        metadata=audit_meta,
                    )
                )
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "Audit write failed during %s (%s); reverting metadata and attempting chunk cleanup.",
                    audit_action,
                    type(exc).__name__,
                )
                _safe_count, _confirmed, final_error = (
                    await self._restore_cleanup_and_mark_failed(
                        document_id=updated.id,
                        expected_version=updated.version,
                        expected_statuses=(updated.ingestion_status,),
                        restored_fields=snapshot_fields,
                        reason=f"{audit_action}_case1_audit_failed",
                        error_on_cleaned="Required audit event failed during metadata update; previous metadata restored and chunks cleared pending re-index.",
                        error_on_unconfirmed="Required audit event failed during metadata update; previous metadata restored, but chunk cleanup could not confirm zero remaining chunks (re-index or delete required).",
                        fallback_chunk_count=previous.chunk_count,
                    )
                )
                raise KnowledgeAuditError(final_error) from exc
            return updated

        # Case 2: Document is already FAILED — update target metadata while purging any residual chunks
        # so failed documents never leave searchable orphan chunks, and revert if audit fails.
        if previous.ingestion_status == IngestionStatus.FAILED:
            updated = await self._repository.update_fields_preserving_status(
                previous.id,
                updates={
                    **updates,
                    "metadata_sync_verified": False,
                    "requires_reindex": True,
                },
                expected_version=previous.version,
            )
            remaining, cleanup_confirmed = await self._cleanup_chunks_fail_closed(
                previous.id, reason="failed_document_orphan_cleanup"
            )
            if not cleanup_confirmed:
                safe_count = (
                    remaining
                    if remaining is not None
                    else max(1, previous.chunk_count)
                )
                _safe_count, _confirmed, final_error = (
                    await self._restore_cleanup_and_mark_failed(
                        document_id=previous.id,
                        expected_version=updated.version,
                        expected_statuses=(IngestionStatus.FAILED,),
                        restored_fields=snapshot_fields,
                        reason="case2_residual_chunk_cleanup_failed",
                        error_on_cleaned="Residual chunk cleanup verified zero chunks on FAILED document; previous metadata restored.",
                        error_on_unconfirmed="Residual chunk cleanup could not confirm zero remaining chunks on FAILED document; previous metadata restored and re-index or delete required.",
                        fallback_chunk_count=safe_count,
                    )
                )
                await self._best_effort_audit_failure(
                    actor=actor,
                    correlation_id=correlation_id,
                    action=audit_action,
                    resource_id=previous.id,
                    metadata={
                        "event_category": "knowledge",
                        "visibility_scope": previous.visibility_scope.value,
                        "reason": "residual_chunk_cleanup_failed",
                    },
                )
                raise KnowledgeUnavailableError(final_error)

            if updated.chunk_count != 0:
                updated = (
                    await self._repository.mark_failed(
                        previous.id,
                        last_error=updated.last_error or "Residual chunks cleared; re-index required.",
                        chunk_count=0,
                        requires_reindex=True,
                        expected_version=updated.version,
                    )
                    or updated
                )

            try:
                audit_meta = {
                    "event_category": "knowledge",
                    "visibility_scope": updated.visibility_scope.value,
                    "updated_fields": updated_field_names,
                }
                if extra_audit_metadata:
                    audit_meta.update(extra_audit_metadata)
                await self._audit_service.record_event(
                    AuditEventCreate(
                        correlation_id=correlation_id,
                        actor_user_id=actor.id,
                        actor_role=actor.role.value,
                        action=audit_action,
                        resource_type="document",
                        resource_id=updated.id,
                        outcome="SUCCESS",
                        metadata=audit_meta,
                    )
                )
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "Audit write failed during Case 2 %s (%s); restoring previous metadata.",
                    audit_action,
                    type(exc).__name__,
                )
                _safe_count, _confirmed, final_error = (
                    await self._restore_cleanup_and_mark_failed(
                        document_id=updated.id,
                        expected_version=updated.version,
                        expected_statuses=(IngestionStatus.FAILED,),
                        restored_fields=snapshot_fields,
                        reason=f"{audit_action}_case2_audit_failed",
                        error_on_cleaned="Required audit event failed on FAILED document update; previous metadata restored and zero remaining chunks verified.",
                        error_on_unconfirmed="Required audit event failed on FAILED document update; previous metadata restored, but chunk cleanup could not confirm zero remaining chunks (re-index or delete required).",
                        fallback_chunk_count=0,
                    )
                )
                raise KnowledgeAuditError(final_error) from exc
            return updated

        # Case 3: Document is INDEXED — two-phase fail-closed update (PENDING -> sync -> verify -> INDEXED).
        pending_doc = await self._repository.set_pending_and_update_fields(
            previous.id,
            updates=updates,
            expected_version=previous.version,
        )
        expected_chunks = previous.chunk_count

        try:
            sync_result = await self._vector_store.update_document_metadata(
                previous.id,
                visibility_scope=visibility_scope_arg,
                epistemic_tier=epistemic_tier_arg,
                verification_status=verification_status_arg,
                document_title=title_arg,
                source_origin=source_origin_arg,
                expected_chunk_count=expected_chunks,
            )
        except VectorMetadataSyncError as exc:
            if (
                exc.quarantine_failed
                or exc.remaining_mismatched is None
                or exc.remaining_mismatched > 0
            ):
                error_on_cleaned = (
                    "Chunk metadata sync failed and stale chunk cleanup could not be "
                    "confirmed initially; remaining chunks were cleared and previous "
                    "metadata was restored pending re-index."
                )
                error_on_unconfirmed = (
                    "Chunk metadata sync failed and chunk cleanup could not confirm zero "
                    "remaining chunks; previous metadata was restored, and re-index or "
                    "deletion is required."
                )
            elif exc.quarantine_attempted and exc.quarantined_stale_count > 0:
                error_on_cleaned = (
                    f"Chunk metadata sync failed partially; quarantined {exc.quarantined_stale_count} "
                    "stale chunk(s), purged remaining chunks, and restored previous metadata pending re-index."
                )
                error_on_unconfirmed = (
                    f"Chunk metadata sync failed partially after quarantining {exc.quarantined_stale_count} "
                    "stale chunk(s); chunk cleanup could not confirm zero remaining chunks, "
                    "previous metadata was restored, and re-index or deletion is required."
                )
            else:
                error_on_cleaned = (
                    "Chunk metadata verification detected incomplete chunks; purged chunks "
                    "and restored previous metadata pending re-index."
                )
                error_on_unconfirmed = (
                    "Chunk metadata verification detected incomplete chunks and chunk cleanup "
                    "could not confirm zero remaining chunks; previous metadata was restored, "
                    "and re-index or deletion is required."
                )
            _safe_count, cleanup_confirmed, final_error = (
                await self._restore_cleanup_and_mark_failed(
                    document_id=previous.id,
                    expected_version=pending_doc.version,
                    expected_statuses=(IngestionStatus.PENDING,),
                    restored_fields=snapshot_fields,
                    reason="vector_metadata_sync_error",
                    error_on_cleaned=error_on_cleaned,
                    error_on_unconfirmed=error_on_unconfirmed,
                    fallback_chunk_count=max(
                        expected_chunks - exc.quarantined_stale_count, 1
                    ),
                )
            )
            await self._best_effort_audit_failure(
                actor=actor,
                correlation_id=correlation_id,
                action=audit_action,
                resource_id=previous.id,
                metadata={
                    "event_category": "knowledge",
                    "visibility_scope": previous.visibility_scope.value,
                    "reason": "vector_metadata_sync_error",
                    "quarantine_attempted": exc.quarantine_attempted,
                    "quarantined_stale_count": exc.quarantined_stale_count,
                    "quarantine_failed": exc.quarantine_failed,
                    "remaining_mismatched_known": exc.remaining_mismatched is not None,
                    "cleanup_confirmed": cleanup_confirmed,
                },
            )
            raise KnowledgeUnavailableError(final_error) from exc
        except VectorStoreError as exc:
            error_on_cleaned = (
                "Vector store error during metadata sync; purged chunks and restored "
                "previous metadata pending re-index."
            )
            error_on_unconfirmed = (
                "Vector store error during metadata sync and chunk cleanup could not "
                "confirm zero remaining chunks; previous metadata was restored, and "
                "re-index or deletion is required."
            )
            _safe_count, cleanup_confirmed, final_error = (
                await self._restore_cleanup_and_mark_failed(
                    document_id=previous.id,
                    expected_version=pending_doc.version,
                    expected_statuses=(IngestionStatus.PENDING,),
                    restored_fields=snapshot_fields,
                    reason="vector_store_error",
                    error_on_cleaned=error_on_cleaned,
                    error_on_unconfirmed=error_on_unconfirmed,
                    fallback_chunk_count=expected_chunks,
                )
            )
            await self._best_effort_audit_failure(
                actor=actor,
                correlation_id=correlation_id,
                action=audit_action,
                resource_id=previous.id,
                metadata={
                    "event_category": "knowledge",
                    "visibility_scope": previous.visibility_scope.value,
                    "reason": "vector_store_error",
                    "cleanup_confirmed": cleanup_confirmed,
                },
            )
            raise KnowledgeUnavailableError(final_error) from exc

        if (
            sync_result.remaining_mismatched != 0
            or sync_result.matched_count != expected_chunks
        ):
            error_on_cleaned = (
                "Chunk metadata sync could not verify all expected chunks; purged chunks "
                "and restored previous metadata pending re-index."
            )
            error_on_unconfirmed = (
                "Chunk metadata sync could not verify all expected chunks, and chunk cleanup "
                "could not confirm zero remaining chunks; previous metadata was restored, "
                "and re-index or deletion is required."
            )
            _safe_count, _confirmed, final_error = (
                await self._restore_cleanup_and_mark_failed(
                    document_id=previous.id,
                    expected_version=pending_doc.version,
                    expected_statuses=(IngestionStatus.PENDING,),
                    restored_fields=snapshot_fields,
                    reason="metadata_count_verification_failed",
                    error_on_cleaned=error_on_cleaned,
                    error_on_unconfirmed=error_on_unconfirmed,
                    fallback_chunk_count=max(
                        expected_chunks, sync_result.matched_count, 1
                    ),
                )
            )
            raise KnowledgeUnavailableError(final_error)

        finalized = await self._repository.complete_metadata_sync(
            previous.id,
            verified_chunk_count=sync_result.matched_count,
            expected_version=pending_doc.version,
        )

        try:
            audit_meta = {
                "event_category": "knowledge",
                "visibility_scope": finalized.visibility_scope.value,
                "updated_fields": updated_field_names,
            }
            if extra_audit_metadata:
                audit_meta.update(extra_audit_metadata)
            await self._audit_service.record_event(
                AuditEventCreate(
                    correlation_id=correlation_id,
                    actor_user_id=actor.id,
                    actor_role=actor.role.value,
                    action=audit_action,
                    resource_type="document",
                    resource_id=finalized.id,
                    outcome="SUCCESS",
                    metadata=audit_meta,
                )
            )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "Audit write failed after %s (%s); reverting metadata, attempting chunk cleanup, and marking FAILED.",
                audit_action,
                type(exc).__name__,
            )
            _safe_count, _confirmed, final_error = (
                await self._restore_cleanup_and_mark_failed(
                    document_id=finalized.id,
                    expected_version=finalized.version,
                    expected_statuses=(IngestionStatus.INDEXED,),
                    restored_fields=snapshot_fields,
                    reason=f"{audit_action}_case3_audit_failed",
                    error_on_cleaned="Audit logging failed after metadata update; previous metadata restored and chunks cleared pending re-index.",
                    error_on_unconfirmed="Audit logging failed after metadata update; previous metadata restored, but chunk cleanup could not confirm zero remaining chunks (re-index or delete required).",
                    fallback_chunk_count=finalized.chunk_count,
                )
            )
            raise KnowledgeAuditError(final_error) from exc

        return finalized

    async def update_document(
        self,
        actor: AuthenticatedUser,
        document_id: str,
        payload: UpdateDocumentRequest,
        *,
        correlation_id: str,
    ) -> DocumentRecord:
        """Update permitted document metadata and synchronize chunks fail-closed."""
        _require_owner(actor)
        async with self._operation_guard.acquire_document(document_id):
            existing = await self._repository.get_by_id(document_id)
            if existing is None:
                raise DocumentNotFoundError("Document not found.")
            if existing.ingestion_status == IngestionStatus.PENDING:
                raise DocumentStateConflictError(
                    "Document cannot be updated while an ingestion operation is PENDING."
                )

            updates: dict[str, Any] = {}
            changed_fields: list[str] = []
            title_arg: str | None = None
            origin_arg: str | None = None
            scope_arg: VisibilityScope | None = None

            if payload.title is not None and payload.title != existing.title:
                updates["title"] = payload.title
                changed_fields.append("title")
                title_arg = payload.title
            elif payload.title is not None:
                updates["title"] = payload.title

            if (
                payload.source_origin is not None
                and payload.source_origin != existing.source_origin
            ):
                updates["source_origin"] = payload.source_origin
                changed_fields.append("source_origin")
                origin_arg = payload.source_origin
            elif payload.source_origin is not None:
                updates["source_origin"] = payload.source_origin

            if (
                payload.visibility_scope is not None
                and payload.visibility_scope != existing.visibility_scope
            ):
                updates["visibility_scope"] = payload.visibility_scope.value
                changed_fields.append("visibility_scope")
                scope_arg = payload.visibility_scope
            elif payload.visibility_scope is not None:
                updates["visibility_scope"] = payload.visibility_scope.value

            if payload.tags is not None and payload.tags != existing.tags:
                updates["tags"] = list(payload.tags)
                changed_fields.append("tags")
            elif payload.tags is not None:
                updates["tags"] = list(payload.tags)

            return await self._sync_metadata_mutation(
                actor=actor,
                previous=existing,
                updates=updates,
                updated_field_names=changed_fields,
                correlation_id=correlation_id,
                audit_action="DOC_UPDATE",
                visibility_scope_arg=scope_arg,
                title_arg=title_arg,
                source_origin_arg=origin_arg,
                extra_audit_metadata={
                    "previous_visibility_scope": existing.visibility_scope.value,
                    "new_visibility_scope": (
                        scope_arg.value
                        if scope_arg is not None
                        else existing.visibility_scope.value
                    ),
                },
            )

    async def confirm_document(
        self,
        actor: AuthenticatedUser,
        document_id: str,
        payload: ConfirmDocumentRequest,
        *,
        correlation_id: str,
    ) -> DocumentRecord:
        """Explicitly confirm or revoke a document's epistemic tier and verification."""
        _require_owner(actor)
        async with self._operation_guard.acquire_document(document_id):
            existing = await self._repository.get_by_id(document_id)
            if existing is None:
                raise DocumentNotFoundError("Document not found.")
            if existing.ingestion_status == IngestionStatus.PENDING:
                raise DocumentStateConflictError(
                    "Document cannot be confirmed while an ingestion operation is PENDING."
                )

            if payload.verification_status == VerificationStatus.UNVERIFIED:
                confirmed_by = None
                confirmed_at = None
            else:
                confirmed_by = actor.id
                confirmed_at = utc_now_ms()

            updates: dict[str, Any] = {
                "verification_status": payload.verification_status.value,
                "epistemic_tier": payload.epistemic_tier.value,
                "confirmed_by": confirmed_by,
                "confirmed_at": confirmed_at,
            }

            return await self._sync_metadata_mutation(
                actor=actor,
                previous=existing,
                updates=updates,
                updated_field_names=["verification_status", "epistemic_tier"],
                correlation_id=correlation_id,
                audit_action="DOC_CONFIRM_VERIFICATION",
                epistemic_tier_arg=payload.epistemic_tier,
                verification_status_arg=payload.verification_status,
                extra_audit_metadata={
                    "previous_verification_status": existing.verification_status.value,
                    "new_verification_status": payload.verification_status.value,
                    "previous_epistemic_tier": existing.epistemic_tier.value,
                    "new_epistemic_tier": payload.epistemic_tier.value,
                },
            )

    async def reindex_document(
        self,
        actor: AuthenticatedUser,
        document_id: str,
        *,
        correlation_id: str,
    ) -> DocumentRecord:
        """Re-chunk stored extracted text, clear old chunks, re-embed, and re-verify."""
        _require_owner(actor)
        await self._rate_limiter.check_and_consume(actor.id)

        async with self._operation_guard.acquire_document(document_id):
            existing = await self._repository.get_by_id(document_id)
            if existing is None:
                raise DocumentNotFoundError("Document not found.")
            if existing.ingestion_status == IngestionStatus.PENDING:
                raise DocumentStateConflictError(
                    "Document already has a pending ingestion operation."
                )

            extracted_text = await self._repository.get_document_content(existing.id)
            if extracted_text is None or not extracted_text.strip():
                raise KnowledgeContentMissingError(
                    "Stored extracted text is unavailable for re-indexing; delete and re-upload the document."
                )

            chunks = chunk_text_deterministically(
                extracted_text,
                chunk_size_chars=self._chunk_size_chars,
                chunk_overlap_chars=self._chunk_overlap_chars,
                max_chunks=self._max_chunks_per_document,
            )

            pending_doc = await self._repository.set_pending_and_update_fields(
                existing.id,
                reset_chunk_count=True,
                expected_chunk_count=len(chunks),
                expected_version=existing.version,
            )

            # Clear all prior chunks before embedding/upserting so shrinking chunk counts
            # or prior quarantined chunks never leave orphaned stale chunks behind.
            try:
                await self._vector_store.delete_by_document_id(pending_doc.id)
                remaining = await self._vector_store.count_by_document_id(pending_doc.id)
                if remaining != 0:
                    raise VectorStoreError("Existing chunks were not cleared completely.")
            except VectorStoreError as exc:
                await self._repository.mark_failed(
                    pending_doc.id,
                    last_error="Failed to clear prior chunks before re-indexing.",
                    chunk_count=existing.chunk_count,
                    requires_reindex=True,
                    expected_version=pending_doc.version,
                )
                await self._best_effort_audit_failure(
                    actor=actor,
                    correlation_id=correlation_id,
                    action="DOC_REINDEX",
                    resource_id=pending_doc.id,
                    metadata={
                        "event_category": "knowledge",
                        "visibility_scope": pending_doc.visibility_scope.value,
                        "reason": "prior_chunk_cleanup_failed",
                    },
                )
                raise KnowledgeUnavailableError(
                    "Failed to clear prior document chunks before re-indexing."
                ) from exc

            return await self._embed_store_and_verify(
                doc=pending_doc,
                chunks=chunks,
                actor=actor,
                correlation_id=correlation_id,
                audit_action="DOC_REINDEX",
            )

    async def delete_document(
        self,
        actor: AuthenticatedUser,
        document_id: str,
        *,
        correlation_id: str,
    ) -> DocumentDeleteResponse:
        """Delete chunks first (verified 0 remaining), then contents, document, and audit."""
        _require_owner(actor)
        async with self._operation_guard.acquire_document(document_id):
            existing = await self._repository.get_by_id(document_id)
            if existing is None:
                raise DocumentNotFoundError("Document not found.")
            if existing.ingestion_status == IngestionStatus.PENDING:
                raise DocumentStateConflictError(
                    "Document cannot be deleted while an ingestion operation is PENDING."
                )

            try:
                deleted_chunks = await self._vector_store.delete_by_document_id(
                    existing.id
                )
                remaining = await self._vector_store.count_by_document_id(existing.id)
            except VectorStoreError as exc:
                await self._repository.mark_failed(
                    existing.id,
                    last_error="Chunk deletion failed during document delete; retry delete.",
                    chunk_count=existing.chunk_count,
                    requires_reindex=True,
                    expected_version=existing.version,
                )
                await self._best_effort_audit_failure(
                    actor=actor,
                    correlation_id=correlation_id,
                    action="DOC_DELETE",
                    resource_id=existing.id,
                    metadata={
                        "event_category": "knowledge",
                        "visibility_scope": existing.visibility_scope.value,
                        "reason": "chunk_deletion_failed",
                    },
                )
                raise KnowledgeUnavailableError(
                    "Failed to delete document chunks; document record preserved for safe retry."
                ) from exc

            if remaining != 0:
                await self._repository.mark_failed(
                    existing.id,
                    last_error="Chunk deletion left residual chunks; retry document delete.",
                    chunk_count=remaining,
                    requires_reindex=True,
                    expected_version=existing.version,
                )
                raise KnowledgeUnavailableError(
                    "Incomplete chunk deletion detected; document record preserved."
                )

            try:
                await self._repository.delete_document_content(existing.id)
                deleted = await self._repository.delete_document_record(existing.id)
            except PyMongoError as exc:
                await self._repository.mark_failed(
                    existing.id,
                    last_error="Chunks deleted cleanly, but document record removal failed; retry delete.",
                    chunk_count=0,
                    requires_reindex=True,
                    expected_version=existing.version,
                )
                raise KnowledgeUnavailableError(
                    "Failed to finalize document deletion."
                ) from exc

            if not deleted:
                raise DocumentNotFoundError("Document not found.")

            try:
                await self._audit_service.record_event(
                    AuditEventCreate(
                        correlation_id=correlation_id,
                        actor_user_id=actor.id,
                        actor_role=actor.role.value,
                        action="DOC_DELETE",
                        resource_type="document",
                        resource_id=existing.id,
                        outcome="SUCCESS",
                        metadata={
                            "event_category": "knowledge",
                            "source_type": existing.source_type.value,
                            "visibility_scope": existing.visibility_scope.value,
                            "deleted_chunks_count": deleted_chunks,
                        },
                    )
                )
            except Exception as exc:  # noqa: BLE001
                logger.critical(
                    "CRITICAL: DOC_DELETE audit event failed after removing document %s (%s).",
                    existing.id,
                    type(exc).__name__,
                )
                raise KnowledgeAuditError(
                    "Document deleted cleanly, but required audit logging failed."
                ) from exc

            return DocumentDeleteResponse(
                deleted=True,
                document_id=existing.id,
                deleted_chunks=deleted_chunks,
            )
