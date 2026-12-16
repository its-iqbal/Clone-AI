"""Tests for KnowledgeService lifecycle, partial failures, quarantine sync, and audits."""

import importlib.util
import logging
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from bson import ObjectId
import pytest
from pymongo import AsyncMongoClient
from pymongo.errors import PyMongoError

from app.modules.audit.service import AuditService
from app.modules.auth.models import AuthenticatedUser
from app.modules.intelligence.guards import InMemoryUserRateLimiter
from app.modules.intelligence.models import EpistemicTier
from app.modules.knowledge.extractors import (
    ExtractedDocumentPayload,
    prepare_manual_note_payload,
)
from app.modules.knowledge.guards import DocumentOperationGuard
from app.modules.knowledge.models import (
    ConfirmDocumentRequest,
    CreateManualNoteRequest,
    DocumentSourceType,
    IngestionStatus,
    UpdateDocumentRequest,
)
from app.modules.knowledge.repository import DuplicateDocumentError, KnowledgeRepository
from app.modules.knowledge.service import (
    KnowledgeAuditError,
    KnowledgeEmbeddingTimeoutError,
    KnowledgeService,
    KnowledgeUnavailableError,
)
from app.modules.permissions.models import Role, VisibilityScope, resolve_scopes_for_role
from app.modules.permissions.service import AuthorizationError
from app.providers.embedding import (
    EmbeddingResult,
    EmbeddingTaskType,
    EmbeddingTimeoutError,
    EmbeddingUpstreamError,
)
from app.providers.mongo_numpy_vector_store import MongoNumpyVectorStore
from app.providers.vector_store import (
    MetadataUpdateResult,
    VectorMetadataSyncError,
    VectorSearchQuery,
    VectorStoreError,
    VerificationStatus,
)


def _load_setup_indexes_module():
    script_path = (
        Path(__file__).resolve().parent.parent.parent / "scripts" / "setup_mongo_indexes.py"
    )
    spec = importlib.util.spec_from_file_location("setup_mongo_indexes", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
async def isolated_db():
    """Provide a temporary isolated MongoDB database with verified indexes."""
    client: AsyncMongoClient = AsyncMongoClient(
        "mongodb://127.0.0.1:27017",
        serverSelectionTimeoutMS=2000,
    )
    db_name = f"iqbal_ai_test_m23_svc_{ObjectId()}"
    db = client[db_name]
    try:
        ping = await client.admin.command("ping")
        if ping.get("ok") != 1:
            pytest.skip("Local MongoDB not available")
        indexes_mod = _load_setup_indexes_module()
        await indexes_mod.ensure_indexes(db)
        yield db
    finally:
        await client.drop_database(db_name)
        await client.close()


def _make_user(role: Role = Role.OWNER, user_id: str | None = None) -> AuthenticatedUser:
    return AuthenticatedUser(
        id=user_id or str(ObjectId()),
        firebase_uid=f"uid-{role.value.lower()}",
        email=f"{role.value.lower()}@example.com",
        display_name=f"User {role.value}",
        role=role,
        allowed_scopes=resolve_scopes_for_role(role),
        is_active=True,
    )


class FakeEmbeddingProvider:
    """Deterministic fake EmbeddingProvider producing normalized 4-D vectors."""

    model_name = "gemini-embedding-001"
    model_version = "1"
    dimensions = 4

    async def embed_text(
        self,
        text: str,
        *,
        task_type: EmbeddingTaskType = EmbeddingTaskType.RETRIEVAL_QUERY,
    ) -> EmbeddingResult:
        return EmbeddingResult(
            vector=(1.0, 0.0, 0.0, 0.0),
            model=self.model_name,
            model_version=self.model_version,
            dimensions=self.dimensions,
        )

    async def embed_batch(
        self,
        texts: list[str],
        *,
        task_type: EmbeddingTaskType = EmbeddingTaskType.RETRIEVAL_DOCUMENT,
    ) -> list[EmbeddingResult]:
        return [
            EmbeddingResult(
                vector=(0.8, 0.2 * ((idx % 3) + 1), 0.1, 0.0),
                model=self.model_name,
                model_version=self.model_version,
                dimensions=self.dimensions,
            )
            for idx, _ in enumerate(texts)
        ]


def _make_service(
    db: Any,
    *,
    embedding_provider: Any | None = None,
    vector_store: Any | None = None,
    audit_service: Any | None = None,
    chunk_size_chars: int = 200,
    chunk_overlap_chars: int = 30,
) -> KnowledgeService:
    return KnowledgeService(
        repository=KnowledgeRepository(db),
        embedding_provider=embedding_provider or FakeEmbeddingProvider(),
        vector_store=vector_store or MongoNumpyVectorStore(db),
        audit_service=audit_service or AuditService(db),
        operation_guard=DocumentOperationGuard(),
        rate_limiter=InMemoryUserRateLimiter(max_requests=50, window_seconds=60),
        chunk_size_chars=chunk_size_chars,
        chunk_overlap_chars=chunk_overlap_chars,
        max_chunks_per_document=500,
    )


async def test_successful_ingestion_defaults_duplicate_detection_and_confirm(
    isolated_db: Any,
) -> None:
    """Ingestion defaults to PRIVATE/UNVERIFIED/AI_INFERENCE, blocks duplicates, and supports confirm."""
    owner = _make_user(Role.OWNER)
    guest = _make_user(Role.GUEST)
    service = _make_service(isolated_db, chunk_size_chars=100, chunk_overlap_chars=20)
    vector_store = MongoNumpyVectorStore(isolated_db)

    payload = ExtractedDocumentPayload(
        source_type=DocumentSourceType.MARKDOWN,
        original_filename="bio.md",
        file_size_bytes=260,
        file_hash="a" * 64,
        extracted_text=("Iqbal builds secure modular Python systems. " * 6).strip(),
    )

    with pytest.raises(AuthorizationError):
        await service.ingest_payload(
            guest,
            payload=payload,
            title="Blocked",
            visibility_scope=VisibilityScope.PUBLIC,
            source_origin="guest_attempt",
            tags=["blocked"],
            correlation_id="cid-authz",
        )

    doc = await service.ingest_payload(
        owner,
        payload=payload,
        title="Engineering Bio",
        visibility_scope=VisibilityScope.PRIVATE,
        source_origin="owner_upload",
        tags=["Architecture", "python", "architecture"],
        correlation_id="cid-ingest-1",
    )
    assert doc.ingestion_status == IngestionStatus.INDEXED
    assert doc.visibility_scope == VisibilityScope.PRIVATE
    assert doc.verification_status == VerificationStatus.UNVERIFIED
    assert doc.epistemic_tier == EpistemicTier.AI_INFERENCE
    assert doc.metadata_sync_verified is True
    assert doc.requires_reindex is False
    assert doc.chunk_count >= 2
    assert doc.expected_chunk_count == doc.chunk_count
    assert doc.tags == ["architecture", "python"]
    assert doc.confirmed_by is None
    assert await vector_store.count_by_document_id(doc.id) == doc.chunk_count

    # Duplicate SHA-256 rejected by unique index
    with pytest.raises(DuplicateDocumentError):
        await service.ingest_payload(
            owner,
            payload=payload,
            title="Duplicate Bio",
            visibility_scope=VisibilityScope.PUBLIC,
            source_origin="owner_upload",
            tags=[],
            correlation_id="cid-dup",
        )

    # Explicit confirmation syncs document + chunks
    confirmed = await service.confirm_document(
        owner,
        doc.id,
        ConfirmDocumentRequest(
            verification_status=VerificationStatus.OWNER_CONFIRMED,
            epistemic_tier=EpistemicTier.VERIFIED_FACT,
        ),
        correlation_id="cid-confirm",
    )
    assert confirmed.ingestion_status == IngestionStatus.INDEXED
    assert confirmed.verification_status == VerificationStatus.OWNER_CONFIRMED
    assert confirmed.epistemic_tier == EpistemicTier.VERIFIED_FACT
    assert confirmed.confirmed_by == owner.id
    assert confirmed.confirmed_at is not None

    chunks, total = await service.list_document_chunks(owner, doc.id)
    assert total == doc.chunk_count
    assert all(c.verification_status == VerificationStatus.OWNER_CONFIRMED for c in chunks)
    assert all(c.epistemic_tier == EpistemicTier.VERIFIED_FACT for c in chunks)
    assert all("embedding" not in c.model_dump() for c in chunks)

    # Revoking verification forces AI_INFERENCE + clears confirmed metadata
    revoked = await service.confirm_document(
        owner,
        doc.id,
        ConfirmDocumentRequest(
            verification_status=VerificationStatus.UNVERIFIED,
            epistemic_tier=EpistemicTier.AI_INFERENCE,
        ),
        correlation_id="cid-revoke",
    )
    assert revoked.verification_status == VerificationStatus.UNVERIFIED
    assert revoked.epistemic_tier == EpistemicTier.AI_INFERENCE
    assert revoked.confirmed_by is None
    assert revoked.confirmed_at is None


async def test_embedding_and_partial_vector_failure_never_mark_indexed(
    isolated_db: Any,
) -> None:
    """Embedding timeout/upstream error and upsert failure clean up chunks and mark FAILED."""
    owner = _make_user(Role.OWNER)
    repo = KnowledgeRepository(isolated_db)
    store = MongoNumpyVectorStore(isolated_db)

    failing_embedder = FakeEmbeddingProvider()
    failing_embedder.embed_batch = AsyncMock(side_effect=EmbeddingTimeoutError("Timeout"))  # type: ignore[method-assign]
    svc_timeout = _make_service(isolated_db, embedding_provider=failing_embedder)

    note1 = prepare_manual_note_payload(
        content="Timeout recovery note content " * 4, max_bytes=10240, max_chars=10000
    )
    with pytest.raises(KnowledgeEmbeddingTimeoutError):
        await svc_timeout.create_manual_note(
            owner,
            request_data=CreateManualNoteRequest(title="Timeout Note", content="placeholder"),
            payload=note1,
            correlation_id="cid-emb-to",
        )

    docs, total = await repo.list_documents()
    assert total == 1
    assert docs[0].ingestion_status == IngestionStatus.FAILED
    assert docs[0].metadata_sync_verified is False
    assert docs[0].requires_reindex is True
    assert docs[0].chunk_count == 0
    assert await store.count_by_document_id(docs[0].id) == 0

    # Re-index now with healthy embedder recovers the FAILED document cleanly!
    healthy_svc = _make_service(isolated_db, chunk_size_chars=100, chunk_overlap_chars=15)
    recovered = await healthy_svc.reindex_document(
        owner, docs[0].id, correlation_id="cid-recover"
    )
    assert recovered.ingestion_status == IngestionStatus.INDEXED
    assert recovered.metadata_sync_verified is True
    assert recovered.requires_reindex is False
    assert recovered.chunk_count >= 1
    assert await store.count_by_document_id(docs[0].id) == recovered.chunk_count

    # Partial vector upsert write failure cleans up partial chunks and leaves doc FAILED
    partial_store = MongoNumpyVectorStore(isolated_db)

    async def partial_fail_upsert(chunks: Any) -> int:
        # Persist only chunk 0 then raise VectorStoreError
        await MongoNumpyVectorStore(isolated_db).upsert_chunks([chunks[0]])
        from app.providers.vector_store import VectorStoreError

        raise VectorStoreError("Simulated partial write failure")

    partial_store.upsert_chunks = partial_fail_upsert  # type: ignore[method-assign]
    failing_svc = _make_service(isolated_db, vector_store=partial_store)

    note2 = prepare_manual_note_payload(
        content=("Partial upsert failure verification content. " * 10).strip(),
        max_bytes=10240,
        max_chars=10000,
    )
    with pytest.raises(KnowledgeUnavailableError):
        await failing_svc.create_manual_note(
            owner,
            request_data=CreateManualNoteRequest(title="Partial Fail", content="placeholder"),
            payload=note2,
            correlation_id="cid-partial-upsert",
        )

    docs2, _ = await repo.list_documents()
    partial_doc = next(d for d in docs2 if d.title == "Partial Fail")
    assert partial_doc.ingestion_status == IngestionStatus.FAILED
    assert partial_doc.chunk_count == 0
    assert await store.count_by_document_id(partial_doc.id) == 0


async def test_audit_failure_rolls_back_indexed_status_and_chunks(
    isolated_db: Any,
) -> None:
    """Failed required DOC_UPLOAD audit event deletes chunks and leaves document FAILED."""
    owner = _make_user(Role.OWNER)
    bad_audit = MagicMock(spec=AuditService)
    bad_audit.record_event = AsyncMock(side_effect=PyMongoError("Audit DB down"))

    svc = _make_service(
        isolated_db,
        audit_service=bad_audit,
        chunk_size_chars=100,
        chunk_overlap_chars=10,
    )
    store = MongoNumpyVectorStore(isolated_db)
    repo = KnowledgeRepository(isolated_db)

    note = prepare_manual_note_payload(
        content="Audit failure rollback invariant test content.",
        max_bytes=10240,
        max_chars=10000,
    )
    with pytest.raises(KnowledgeAuditError):
        await svc.create_manual_note(
            owner,
            request_data=CreateManualNoteRequest(title="Audit Rollback", content="placeholder"),
            payload=note,
            correlation_id="cid-audit-fail",
        )

    docs, total = await repo.list_documents()
    assert total == 1
    assert docs[0].ingestion_status == IngestionStatus.FAILED
    assert docs[0].metadata_sync_verified is False
    assert docs[0].requires_reindex is True
    assert docs[0].chunk_count == 0
    assert await store.count_by_document_id(docs[0].id) == 0


async def test_metadata_sync_error_and_quarantine_leave_document_failed_until_reindex(
    isolated_db: Any,
) -> None:
    """VectorMetadataSyncError transitions doc to FAILED and /reindex recovers cleanly."""
    owner = _make_user(Role.OWNER)
    store = MongoNumpyVectorStore(isolated_db)
    svc = _make_service(
        isolated_db, vector_store=store, chunk_size_chars=80, chunk_overlap_chars=10
    )

    note = prepare_manual_note_payload(
        content=("Chunk sync and quarantine test paragraph. " * 6).strip(),
        max_bytes=10240,
        max_chars=10000,
    )
    doc = await svc.create_manual_note(
        owner,
        request_data=CreateManualNoteRequest(
            title="Quarantine Doc",
            content="placeholder",
            visibility_scope=VisibilityScope.PUBLIC,
        ),
        payload=note,
        correlation_id="cid-q-init",
    )
    assert doc.chunk_count >= 2

    # Inject VectorMetadataSyncError simulating quarantine of 1 stale PUBLIC chunk
    store.update_document_metadata = AsyncMock(  # type: ignore[method-assign]
        side_effect=VectorMetadataSyncError(
            "Partial scope tightening quarantined stale chunk",
            matched_count=doc.chunk_count,
            expected_count=doc.chunk_count,
            remaining_mismatched=0,
            quarantine_attempted=True,
            quarantined_stale_count=1,
            quarantine_failed=False,
        )
    )

    with pytest.raises(KnowledgeUnavailableError, match="quarantined 1 stale chunk"):
        await svc.update_document(
            owner,
            doc.id,
            UpdateDocumentRequest(visibility_scope=VisibilityScope.PRIVATE),
            correlation_id="cid-q-patch",
        )

    after_fail = await svc.get_document(owner, doc.id)
    assert after_fail.ingestion_status == IngestionStatus.FAILED
    assert after_fail.metadata_sync_verified is False
    assert after_fail.requires_reindex is True
    assert after_fail.chunk_count == 0
    # Unaudited metadata mutation is reverted so /reindex cannot silently publish it.
    assert after_fail.visibility_scope == VisibilityScope.PUBLIC
    assert await MongoNumpyVectorStore(isolated_db).count_by_document_id(doc.id) == 0

    # Subsequent healthy /reindex restores INDEXED with restored PUBLIC scope
    healthy_svc = _make_service(isolated_db, chunk_size_chars=80, chunk_overlap_chars=10)
    reindexed = await healthy_svc.reindex_document(
        owner, doc.id, correlation_id="cid-q-reindex"
    )
    assert reindexed.ingestion_status == IngestionStatus.INDEXED
    assert reindexed.metadata_sync_verified is True
    assert reindexed.requires_reindex is False
    chunks, _ = await healthy_svc.list_document_chunks(owner, doc.id)
    assert all(c.visibility_scope == VisibilityScope.PUBLIC for c in chunks)


async def test_reindex_shrinking_chunk_count_and_chunk_first_delete(
    isolated_db: Any,
) -> None:
    """Re-indexing with larger chunk size removes excess old chunks; delete fails safe if chunks remain."""
    owner = _make_user(Role.OWNER)
    small_svc = _make_service(isolated_db, chunk_size_chars=70, chunk_overlap_chars=10)
    store = MongoNumpyVectorStore(isolated_db)

    note = prepare_manual_note_payload(
        content=("Word token sequence for shrinking chunk test. " * 7).strip(),
        max_bytes=10240,
        max_chars=10000,
    )
    doc = await small_svc.create_manual_note(
        owner,
        request_data=CreateManualNoteRequest(title="Shrink Test", content="placeholder"),
        payload=note,
        correlation_id="cid-shrink-1",
    )
    assert doc.chunk_count >= 4

    # Reindex with bigger chunk size -> fewer chunks, zero orphaned trailing chunks
    large_svc = _make_service(isolated_db, chunk_size_chars=500, chunk_overlap_chars=50)
    shrunk = await large_svc.reindex_document(
        owner, doc.id, correlation_id="cid-shrink-2"
    )
    assert shrunk.ingestion_status == IngestionStatus.INDEXED
    assert shrunk.chunk_count < doc.chunk_count
    assert await store.count_by_document_id(doc.id) == shrunk.chunk_count

    # Delete preserves document if chunk deletion raises VectorStoreError
    failing_store = MongoNumpyVectorStore(isolated_db)
    from app.providers.vector_store import VectorStoreError

    failing_store.delete_by_document_id = AsyncMock(side_effect=VectorStoreError("Del failed"))  # type: ignore[method-assign]
    failing_del_svc = _make_service(isolated_db, vector_store=failing_store)

    with pytest.raises(KnowledgeUnavailableError):
        await failing_del_svc.delete_document(owner, doc.id, correlation_id="cid-del-fail")

    preserved = await large_svc.get_document(owner, doc.id)
    assert preserved.ingestion_status == IngestionStatus.FAILED
    assert preserved.requires_reindex is True

    # Retry delete with working vector store removes chunks, contents, and document cleanly
    del_res = await large_svc.delete_document(owner, doc.id, correlation_id="cid-del-ok")
    assert del_res.deleted is True
    assert del_res.deleted_chunks == shrunk.chunk_count
    assert await store.count_by_document_id(doc.id) == 0
    assert await isolated_db["document_contents"].count_documents({"document_id": doc.id}) == 0
    assert await isolated_db["documents"].count_documents({}) == 0


async def _assert_zero_searchable_chunks(store: MongoNumpyVectorStore) -> None:
    """Confirm zero chunks are returned for any visibility scope via vector search."""
    res = await store.search(
        VectorSearchQuery(
            query_vector=(1.0, 0.0, 0.0, 0.0),
            allowed_scopes=frozenset(VisibilityScope),
            embedding_model="gemini-embedding-001",
            embedding_model_version="1",
            embedding_dimensions=4,
            top_k=50,
            min_score=-1.0,
        )
    )
    assert res.hits == []


async def test_patch_metadata_sync_failure_purges_chunks_and_restores_previous(
    isolated_db: Any,
) -> None:
    """PATCH metadata sync failure (VectorMetadataSyncError & count mismatch) purges all chunks and reverts metadata."""
    owner = _make_user(Role.OWNER)
    store = MongoNumpyVectorStore(isolated_db)
    svc = _make_service(
        isolated_db, vector_store=store, chunk_size_chars=90, chunk_overlap_chars=15
    )

    note = prepare_manual_note_payload(
        content=("Secret architecture facts kept PRIVATE initially. " * 6).strip(),
        max_bytes=10240,
        max_chars=10000,
    )
    doc = await svc.create_manual_note(
        owner,
        request_data=CreateManualNoteRequest(
            title="Original Secret Title",
            content="placeholder",
            visibility_scope=VisibilityScope.PRIVATE,
            source_origin="owner_manual",
            tags=["initial"],
        ),
        payload=note,
        correlation_id="cid-m23-fix-1",
    )
    assert doc.chunk_count >= 2

    # Simulate partial scope widening failure (quarantine_failed=True)
    store.update_document_metadata = AsyncMock(  # type: ignore[method-assign]
        side_effect=VectorMetadataSyncError(
            "Sync aborted mid-way",
            matched_count=1,
            expected_count=doc.chunk_count,
            remaining_mismatched=None,
            quarantine_attempted=True,
            quarantined_stale_count=0,
            quarantine_failed=True,
        )
    )

    with pytest.raises(KnowledgeUnavailableError):
        await svc.update_document(
            owner,
            doc.id,
            UpdateDocumentRequest(
                title="Public Override",
                source_origin="untrusted_override",
                visibility_scope=VisibilityScope.PUBLIC,
                tags=["spoiled"],
            ),
            correlation_id="cid-m23-fix-1b",
        )

    after = await svc.get_document(owner, doc.id)
    assert after.ingestion_status == IngestionStatus.FAILED
    assert after.metadata_sync_verified is False
    assert after.requires_reindex is True
    assert after.chunk_count == 0
    assert after.title == "Original Secret Title"
    assert after.source_origin == "owner_manual"
    assert after.visibility_scope == VisibilityScope.PRIVATE
    assert after.tags == ["initial"]
    assert await MongoNumpyVectorStore(isolated_db).count_by_document_id(doc.id) == 0
    await _assert_zero_searchable_chunks(MongoNumpyVectorStore(isolated_db))

    # Re-indexing restores INDEXED strictly with restored PRIVATE metadata, never unaudited PUBLIC
    healthy_svc = _make_service(isolated_db, chunk_size_chars=90, chunk_overlap_chars=15)
    reindexed = await healthy_svc.reindex_document(
        owner, doc.id, correlation_id="cid-m23-fix-1c"
    )
    assert reindexed.ingestion_status == IngestionStatus.INDEXED
    assert reindexed.visibility_scope == VisibilityScope.PRIVATE
    assert reindexed.title == "Original Secret Title"
    chunks, _ = await healthy_svc.list_document_chunks(owner, doc.id)
    assert all(c.visibility_scope == VisibilityScope.PRIVATE for c in chunks)


async def test_confirm_metadata_sync_failure_purges_chunks_and_restores_previous(
    isolated_db: Any,
) -> None:
    """Confirm sync failure removes all chunks, restores UNVERIFIED/AI_INFERENCE, and prevents silent publish on reindex."""
    owner = _make_user(Role.OWNER)
    store = MongoNumpyVectorStore(isolated_db)
    svc = _make_service(
        isolated_db, vector_store=store, chunk_size_chars=90, chunk_overlap_chars=15
    )

    note = prepare_manual_note_payload(
        content=("Unverified draft statement requiring owner confirmation. " * 6).strip(),
        max_bytes=10240,
        max_chars=10000,
    )
    doc = await svc.create_manual_note(
        owner,
        request_data=CreateManualNoteRequest(
            title="Draft Note",
            content="placeholder",
            visibility_scope=VisibilityScope.PRIVATE,
        ),
        payload=note,
        correlation_id="cid-m23-fix-2",
    )

    # Simulate mismatched count returned by vector store during confirm
    store.update_document_metadata = AsyncMock(  # type: ignore[method-assign]
        return_value=MetadataUpdateResult(
            matched_count=1,
            modified_count=1,
            remaining_mismatched=1,
            attempts=2,
        )
    )

    with pytest.raises(KnowledgeUnavailableError):
        await svc.confirm_document(
            owner,
            doc.id,
            ConfirmDocumentRequest(
                verification_status=VerificationStatus.OWNER_CONFIRMED,
                epistemic_tier=EpistemicTier.VERIFIED_FACT,
            ),
            correlation_id="cid-m23-fix-2b",
        )

    after = await svc.get_document(owner, doc.id)
    assert after.ingestion_status == IngestionStatus.FAILED
    assert after.metadata_sync_verified is False
    assert after.requires_reindex is True
    assert after.chunk_count == 0
    assert after.verification_status == VerificationStatus.UNVERIFIED
    assert after.epistemic_tier == EpistemicTier.AI_INFERENCE
    assert after.confirmed_by is None
    assert after.confirmed_at is None
    assert await MongoNumpyVectorStore(isolated_db).count_by_document_id(doc.id) == 0
    await _assert_zero_searchable_chunks(MongoNumpyVectorStore(isolated_db))

    # Re-index does NOT publish unaudited VERIFIED_FACT
    healthy_svc = _make_service(isolated_db, chunk_size_chars=90, chunk_overlap_chars=15)
    reindexed = await healthy_svc.reindex_document(
        owner, doc.id, correlation_id="cid-m23-fix-2c"
    )
    assert reindexed.ingestion_status == IngestionStatus.INDEXED
    assert reindexed.verification_status == VerificationStatus.UNVERIFIED
    assert reindexed.epistemic_tier == EpistemicTier.AI_INFERENCE


async def test_doc_update_audit_failure_restores_metadata_and_removes_chunks_all_cases(
    isolated_db: Any,
) -> None:
    """DOC_UPDATE audit failure restores metadata and removes chunks across Case 3, Case 1, and Case 2."""
    owner = _make_user(Role.OWNER)
    real_audit = AuditService(isolated_db)
    store = MongoNumpyVectorStore(isolated_db)
    healthy_svc = _make_service(
        isolated_db,
        vector_store=store,
        audit_service=real_audit,
        chunk_size_chars=90,
        chunk_overlap_chars=15,
    )

    note = prepare_manual_note_payload(
        content=("Private strategic document protected from unaudited PUBLIC leak. " * 5).strip(),
        max_bytes=10240,
        max_chars=10000,
    )
    doc = await healthy_svc.create_manual_note(
        owner,
        request_data=CreateManualNoteRequest(
            title="Private Doc",
            content="placeholder",
            visibility_scope=VisibilityScope.PRIVATE,
            source_origin="owner_manual",
            tags=["keep"],
        ),
        payload=note,
        correlation_id="cid-aud-u1",
    )

    # Mock audit failing for DOC_UPDATE (Case 3: scope widening PRIVATE -> PUBLIC)
    failing_audit = MagicMock(spec=AuditService)
    failing_audit.record_event = AsyncMock(side_effect=PyMongoError("Audit unavailable"))
    failing_svc = _make_service(
        isolated_db,
        vector_store=store,
        audit_service=failing_audit,
        chunk_size_chars=90,
        chunk_overlap_chars=15,
    )

    with pytest.raises(KnowledgeAuditError):
        await failing_svc.update_document(
            owner,
            doc.id,
            UpdateDocumentRequest(
                title="Exposed Public Title",
                visibility_scope=VisibilityScope.PUBLIC,
                source_origin="leaked_origin",
                tags=["leaked"],
            ),
            correlation_id="cid-aud-u2",
        )

    after_case3 = await healthy_svc.get_document(owner, doc.id)
    assert after_case3.ingestion_status == IngestionStatus.FAILED
    assert after_case3.metadata_sync_verified is False
    assert after_case3.requires_reindex is True
    assert after_case3.chunk_count == 0
    assert after_case3.visibility_scope == VisibilityScope.PRIVATE
    assert after_case3.title == "Private Doc"
    assert after_case3.source_origin == "owner_manual"
    assert after_case3.tags == ["keep"]
    assert await store.count_by_document_id(doc.id) == 0
    await _assert_zero_searchable_chunks(store)

    # Case 2: Updating the FAILED document with audit failing restores metadata and keeps 0 chunks
    with pytest.raises(KnowledgeAuditError):
        await failing_svc.update_document(
            owner,
            doc.id,
            UpdateDocumentRequest(visibility_scope=VisibilityScope.PUBLIC, title="Case 2 Bypass"),
            correlation_id="cid-aud-u3",
        )
    after_case2 = await healthy_svc.get_document(owner, doc.id)
    assert after_case2.ingestion_status == IngestionStatus.FAILED
    assert after_case2.visibility_scope == VisibilityScope.PRIVATE
    assert after_case2.title == "Private Doc"
    assert await store.count_by_document_id(doc.id) == 0

    # Re-index recovers safely with PRIVATE scope, then test Case 1 (tags-only) audit failure
    reindexed = await healthy_svc.reindex_document(
        owner, doc.id, correlation_id="cid-aud-u4"
    )
    assert reindexed.ingestion_status == IngestionStatus.INDEXED
    assert reindexed.visibility_scope == VisibilityScope.PRIVATE

    with pytest.raises(KnowledgeAuditError):
        await failing_svc.update_document(
            owner,
            doc.id,
            UpdateDocumentRequest(tags=["unaudited-tag"]),
            correlation_id="cid-aud-u5",
        )

    after_case1 = await healthy_svc.get_document(owner, doc.id)
    assert after_case1.ingestion_status == IngestionStatus.FAILED
    assert after_case1.metadata_sync_verified is False
    assert after_case1.requires_reindex is True
    assert after_case1.tags == ["keep"]
    assert after_case1.chunk_count == 0
    assert await store.count_by_document_id(doc.id) == 0
    await _assert_zero_searchable_chunks(store)


async def test_doc_confirm_audit_failure_restores_verification_scope_and_purges_chunks(
    isolated_db: Any,
) -> None:
    """DOC_CONFIRM_VERIFICATION audit failure restores verification/epistemic state and clears chunks."""
    owner = _make_user(Role.OWNER)
    store = MongoNumpyVectorStore(isolated_db)
    healthy_svc = _make_service(
        isolated_db, vector_store=store, chunk_size_chars=90, chunk_overlap_chars=15
    )

    note = prepare_manual_note_payload(
        content=("Candidate personal statement awaiting audited owner confirmation. " * 5).strip(),
        max_bytes=10240,
        max_chars=10000,
    )
    doc = await healthy_svc.create_manual_note(
        owner,
        request_data=CreateManualNoteRequest(
            title="Confirm Audit Test",
            content="placeholder",
            visibility_scope=VisibilityScope.TRUSTED,
        ),
        payload=note,
        correlation_id="cid-conf-1",
    )

    failing_audit = MagicMock(spec=AuditService)
    failing_audit.record_event = AsyncMock(side_effect=PyMongoError("Audit down"))
    failing_svc = _make_service(
        isolated_db,
        vector_store=store,
        audit_service=failing_audit,
        chunk_size_chars=90,
        chunk_overlap_chars=15,
    )

    with pytest.raises(KnowledgeAuditError):
        await failing_svc.confirm_document(
            owner,
            doc.id,
            ConfirmDocumentRequest(
                verification_status=VerificationStatus.OWNER_CONFIRMED,
                epistemic_tier=EpistemicTier.VERIFIED_FACT,
            ),
            correlation_id="cid-conf-2",
        )

    after = await healthy_svc.get_document(owner, doc.id)
    assert after.ingestion_status == IngestionStatus.FAILED
    assert after.metadata_sync_verified is False
    assert after.requires_reindex is True
    assert after.chunk_count == 0
    assert after.visibility_scope == VisibilityScope.TRUSTED
    assert after.verification_status == VerificationStatus.UNVERIFIED
    assert after.epistemic_tier == EpistemicTier.AI_INFERENCE
    assert after.confirmed_by is None
    assert after.confirmed_at is None
    assert await store.count_by_document_id(doc.id) == 0
    await _assert_zero_searchable_chunks(store)

    # Re-index does NOT publish unaudited OWNER_CONFIRMED / VERIFIED_FACT
    reindexed = await healthy_svc.reindex_document(
        owner, doc.id, correlation_id="cid-conf-3"
    )
    assert reindexed.ingestion_status == IngestionStatus.INDEXED
    assert reindexed.verification_status == VerificationStatus.UNVERIFIED
    assert reindexed.epistemic_tier == EpistemicTier.AI_INFERENCE
    assert reindexed.confirmed_by is None
    chunks, _ = await healthy_svc.list_document_chunks(owner, doc.id)
    assert all(c.verification_status == VerificationStatus.UNVERIFIED for c in chunks)


async def test_cleanup_failure_never_reports_zero_chunks_or_success(
    isolated_db: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Cleanup/count failure preserves non-zero chunk count, FAILED status, requires_reindex=True, and logs CRITICAL cleanly."""
    owner = _make_user(Role.OWNER)
    real_store = MongoNumpyVectorStore(isolated_db)
    healthy_svc = _make_service(
        isolated_db, vector_store=real_store, chunk_size_chars=80, chunk_overlap_chars=10
    )

    secret_body = "ULTRA_SECRET_BODY_DO_NOT_LOG " * 6
    note = prepare_manual_note_payload(
        content=secret_body.strip(),
        max_bytes=10240,
        max_chars=10000,
    )
    doc = await healthy_svc.create_manual_note(
        owner,
        request_data=CreateManualNoteRequest(title="Cleanup Fail Doc", content="placeholder"),
        payload=note,
        correlation_id="cid-cln-1",
    )
    assert doc.chunk_count >= 2

    # Inject sync error AND cleanup delete+count failure so zero remaining chunks CANNOT be confirmed.
    failing_store = MongoNumpyVectorStore(isolated_db)
    failing_store.update_document_metadata = AsyncMock(  # type: ignore[method-assign]
        side_effect=VectorStoreError("Sync DB write interrupted")
    )
    failing_store.delete_by_document_id = AsyncMock(  # type: ignore[method-assign]
        side_effect=VectorStoreError("Cleanup delete failed")
    )
    failing_store.count_by_document_id = AsyncMock(  # type: ignore[method-assign]
        side_effect=VectorStoreError("Count check failed")
    )
    failing_svc = _make_service(
        isolated_db, vector_store=failing_store, chunk_size_chars=80, chunk_overlap_chars=10
    )

    with caplog.at_level(logging.CRITICAL):
        with pytest.raises(KnowledgeUnavailableError) as exc_info:
            await failing_svc.update_document(
                owner,
                doc.id,
                UpdateDocumentRequest(visibility_scope=VisibilityScope.PUBLIC),
                correlation_id="cid-cln-2",
            )

    err_msg = str(exc_info.value)
    assert "could not confirm zero remaining chunks" in err_msg
    assert "purged" not in err_msg.lower()
    assert "chunks cleared" not in err_msg.lower()

    after = await healthy_svc.get_document(owner, doc.id)
    assert after.ingestion_status == IngestionStatus.FAILED
    assert after.metadata_sync_verified is False
    assert after.requires_reindex is True
    assert after.visibility_scope == VisibilityScope.PRIVATE
    # Must NOT falsely report 0 chunks when count_by_document_id failed
    assert after.chunk_count == doc.chunk_count
    assert after.last_error is not None
    assert "could not confirm zero remaining chunks" in after.last_error
    assert "purged" not in after.last_error.lower()
    assert "chunks cleared" not in after.last_error.lower()
    assert any("CRITICAL:" in rec.message for rec in caplog.records)
    assert not any("ULTRA_SECRET_BODY_DO_NOT_LOG" in rec.message for rec in caplog.records)


async def test_concurrent_version_update_prevents_stale_recovery_overwrite(
    isolated_db: Any,
) -> None:
    """Conditional restore_and_mark_failed never overwrites a newer concurrent document version."""
    owner = _make_user(Role.OWNER)
    repo = KnowledgeRepository(isolated_db)
    svc = _make_service(isolated_db, chunk_size_chars=90, chunk_overlap_chars=15)

    note = prepare_manual_note_payload(
        content=("Concurrent CAS guard protection test payload. " * 4).strip(),
        max_bytes=10240,
        max_chars=10000,
    )
    doc = await svc.create_manual_note(
        owner,
        request_data=CreateManualNoteRequest(
            title="CAS Original", content="placeholder", visibility_scope=VisibilityScope.PRIVATE
        ),
        payload=note,
        correlation_id="cid-cas-1",
    )

    # Simulate another worker concurrently advancing document version
    newer = await repo.update_fields_preserving_status(
        doc.id,
        updates={"title": "Concurrent Newer Title", "visibility_scope": VisibilityScope.CONFIDENTIAL.value},
        expected_version=doc.version,
    )
    assert newer.version == doc.version + 1

    # Stale recovery targeting doc.version is rejected by CAS
    restored, cas_matched = await repo.restore_and_mark_failed(
        doc.id,
        expected_version=doc.version,
        expected_statuses=(IngestionStatus.INDEXED,),
        restored_fields={"title": "Stale Reverted Title", "visibility_scope": VisibilityScope.PUBLIC.value},
        last_error="stale error",
        chunk_count=0,
    )
    assert cas_matched is False
    assert restored is None

    current = await repo.get_by_id(doc.id)
    assert current is not None
    assert current.title == "Concurrent Newer Title"
    assert current.visibility_scope == VisibilityScope.CONFIDENTIAL
    assert current.ingestion_status == IngestionStatus.INDEXED
