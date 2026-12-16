"""Integration tests for VectorStoreProvider and MongoNumpyVectorStore."""

from datetime import datetime, timedelta, timezone
import importlib.util
import logging
import math
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from bson import ObjectId
from pymongo import AsyncMongoClient
from pymongo.errors import PyMongoError

from app.modules.intelligence.models import EpistemicTier
from app.modules.permissions.models import Role, VisibilityScope, resolve_scopes_for_role
from app.providers import (
    MongoNumpyVectorStore,
    VectorChunkRecord,
    VectorDimensionMismatchError,
    VectorMetadataSyncError,
    VectorSearchQuery,
    VectorStoreError,
    VectorStoreProvider,
    VectorValidationError,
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
    db_name = f"iqbal_ai_test_m22_{ObjectId()}"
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


def _make_chunk(
    *,
    document_id: str,
    chunk_index: int,
    content: str,
    visibility_scope: VisibilityScope,
    embedding: tuple[float, ...],
    epistemic_tier: EpistemicTier = EpistemicTier.AI_INFERENCE,
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED,
    embedding_model: str = "gemini-embedding-001",
    embedding_model_version: str = "1",
    document_title: str = "Doc Title",
    source_origin: str = "owner_upload",
    created_at: datetime | None = None,
) -> VectorChunkRecord:
    return VectorChunkRecord(
        document_id=document_id,
        chunk_index=chunk_index,
        content=content,
        visibility_scope=visibility_scope,
        epistemic_tier=epistemic_tier,
        verification_status=verification_status,
        embedding=embedding,
        embedding_model=embedding_model,
        embedding_model_version=embedding_model_version,
        embedding_dimensions=len(embedding),
        token_count=len(content.split()),
        document_title=document_title,
        source_origin=source_origin,
        created_at=created_at,
    )


async def test_document_chunks_indexes_and_protocol_conformance(
    isolated_db: Any,
) -> None:
    """ensure_indexes creates document_chunks indexes and store conforms to Protocol."""
    info = await isolated_db["document_chunks"].index_information()
    assert "uniq_chunk_doc_index" in info
    assert info["uniq_chunk_doc_index"].get("unique") is True
    assert "idx_chunks_scope_doc" in info
    assert "idx_chunks_model_ver_dim_scope" in info
    assert "idx_chunks_model_ver_dim_created_scope" in info

    store = MongoNumpyVectorStore(isolated_db)
    assert isinstance(store, VectorStoreProvider)


def test_strict_vector_validation_rejects_bad_vectors() -> None:
    """VectorChunkRecord and VectorSearchQuery reject mismatch, bools, NaN, zero-norm, float32 bounds."""
    with pytest.raises(VectorDimensionMismatchError):
        VectorChunkRecord(
            document_id="doc-1",
            chunk_index=0,
            content="sample text",
            visibility_scope=VisibilityScope.PUBLIC,
            embedding=(1.0, 0.0),
            embedding_model="m",
            embedding_model_version="1",
            embedding_dimensions=4,
        )

    for bad_chunk_vec in (
        (True, False, 0.0, 0.0),
        (1.0, math.nan, 0.0, 0.0),
        (1.0, math.inf, 0.0, 0.0),
        (0.0, 0.0, 0.0, 0.0),
        (1e200, 0.0, 0.0, 0.0),
        (1e-30, 0.0, 0.0, 0.0),
    ):
        with pytest.raises(VectorValidationError):
            VectorChunkRecord(
                document_id="doc-1",
                chunk_index=0,
                content="sample text",
                visibility_scope=VisibilityScope.PUBLIC,
                embedding=bad_chunk_vec,  # type: ignore[arg-type]
                embedding_model="m",
                embedding_model_version="1",
                embedding_dimensions=4,
            )

    with pytest.raises(VectorDimensionMismatchError):
        VectorSearchQuery(
            query_vector=(1.0, 0.0),
            allowed_scopes=frozenset({VisibilityScope.PUBLIC}),
            embedding_model="m",
            embedding_model_version="1",
            embedding_dimensions=4,
        )

    for bad_query_vec in (
        (True, False, 0.0, 0.0),
        (1.0, math.nan, 0.0, 0.0),
        (1e200, 0.0, 0.0, 0.0),
    ):
        with pytest.raises(VectorValidationError):
            VectorSearchQuery(
                query_vector=bad_query_vec,  # type: ignore[arg-type]
                allowed_scopes=frozenset({VisibilityScope.PUBLIC}),
                embedding_model="m",
                embedding_model_version="1",
                embedding_dimensions=4,
            )


async def test_upsert_rejects_non_record_inputs_without_writing_db(
    isolated_db: Any,
) -> None:
    """upsert_chunks validates inputs strictly before touching MongoDB."""
    store = MongoNumpyVectorStore(isolated_db)
    with pytest.raises(VectorValidationError):
        await store.upsert_chunks([{"invalid": "dict"}])  # type: ignore[list-item]
    assert await isolated_db["document_chunks"].count_documents({}) == 0


async def test_upsert_idempotency_ranking_and_tie_breaking(isolated_db: Any) -> None:
    """upsert_chunks is idempotent and search ranks by cosine similarity accurately."""
    store = MongoNumpyVectorStore(isolated_db)

    chunks = [
        _make_chunk(
            document_id="doc-b",
            chunk_index=1,
            content="Orthogonal chunk",
            visibility_scope=VisibilityScope.PUBLIC,
            embedding=(0.0, 1.0, 0.0, 0.0),
        ),
        _make_chunk(
            document_id="doc-b",
            chunk_index=0,
            content="Exact match doc-b chunk 0",
            visibility_scope=VisibilityScope.PUBLIC,
            embedding=(1.0, 0.0, 0.0, 0.0),
        ),
        _make_chunk(
            document_id="doc-a",
            chunk_index=0,
            content="Exact match doc-a chunk 0 (tie breaks before doc-b)",
            visibility_scope=VisibilityScope.PUBLIC,
            embedding=(2.0, 0.0, 0.0, 0.0),
        ),
        _make_chunk(
            document_id="doc-c",
            chunk_index=0,
            content="Partial match",
            visibility_scope=VisibilityScope.PUBLIC,
            embedding=(0.6, 0.8, 0.0, 0.0),
        ),
    ]
    assert await store.upsert_chunks(chunks) == 4
    assert await isolated_db["document_chunks"].count_documents({}) == 4

    updated_chunk = _make_chunk(
        document_id="doc-c",
        chunk_index=0,
        content="Partial match updated",
        visibility_scope=VisibilityScope.PUBLIC,
        embedding=(0.6, 0.8, 0.0, 0.0),
    )
    assert await store.upsert_chunks([updated_chunk]) == 1
    assert await isolated_db["document_chunks"].count_documents({}) == 4

    res = await store.search(
        VectorSearchQuery(
            query_vector=(1.0, 0.0, 0.0, 0.0),
            allowed_scopes=frozenset({VisibilityScope.PUBLIC}),
            embedding_model="gemini-embedding-001",
            embedding_model_version="1",
            embedding_dimensions=4,
            top_k=5,
            min_score=0.5,
        )
    )
    assert res.truncated is False
    assert res.candidates_scanned == 4
    assert [(h.document_id, h.chunk_index) for h in res.hits] == [
        ("doc-a", 0),
        ("doc-b", 0),
        ("doc-c", 0),
    ]
    assert res.hits[0].score == pytest.approx(1.0, abs=1e-5)
    assert res.hits[2].score == pytest.approx(0.6, abs=1e-5)
    assert res.hits[2].content == "Partial match updated"

    top1 = await store.search(
        VectorSearchQuery(
            query_vector=(1.0, 0.0, 0.0, 0.0),
            allowed_scopes=frozenset({VisibilityScope.PUBLIC}),
            embedding_model="gemini-embedding-001",
            embedding_model_version="1",
            embedding_dimensions=4,
            top_k=1,
            min_score=0.0,
        )
    )
    assert len(top1.hits) == 1
    assert top1.hits[0].document_id == "doc-a"


async def test_pre_retrieval_visibility_scope_isolation_and_mongo_query_filter(
    isolated_db: Any,
) -> None:
    """GUEST never retrieves TRUSTED/PRIVATE/CONFIDENTIAL; MongoDB filter applied pre-load."""
    store = MongoNumpyVectorStore(isolated_db)
    await store.upsert_chunks(
        [
            _make_chunk(
                document_id="doc-pub",
                chunk_index=0,
                content="Public portfolio note",
                visibility_scope=VisibilityScope.PUBLIC,
                embedding=(0.8, 0.6, 0.0, 0.0),
            ),
            _make_chunk(
                document_id="doc-trust",
                chunk_index=0,
                content="Trusted collaborator note",
                visibility_scope=VisibilityScope.TRUSTED,
                embedding=(1.0, 0.0, 0.0, 0.0),
            ),
            _make_chunk(
                document_id="doc-priv",
                chunk_index=0,
                content="Private owner journal",
                visibility_scope=VisibilityScope.PRIVATE,
                embedding=(1.0, 0.0, 0.0, 0.0),
            ),
            _make_chunk(
                document_id="doc-conf",
                chunk_index=0,
                content="Confidential medical/financial secret",
                visibility_scope=VisibilityScope.CONFIDENTIAL,
                embedding=(1.0, 0.0, 0.0, 0.0),
            ),
        ]
    )

    # Spy on collection.find to verify exact pre-retrieval Mongo filter and short-circuiting
    recorded_filters: list[dict[str, Any]] = []
    orig_find = store._collection.find

    def _spy_find(filter_arg: dict[str, Any], *args: Any, **kwargs: Any):
        recorded_filters.append(dict(filter_arg))
        return orig_find(filter_arg, *args, **kwargs)

    store._collection.find = _spy_find  # type: ignore[method-assign]

    # Empty scopes -> fail closed without calling MongoDB find()
    empty_res = await store.search(
        VectorSearchQuery(
            query_vector=(1.0, 0.0, 0.0, 0.0),
            allowed_scopes=frozenset(),
            embedding_model="gemini-embedding-001",
            embedding_model_version="1",
            embedding_dimensions=4,
            top_k=10,
            min_score=-1.0,
        )
    )
    assert empty_res.hits == []
    assert empty_res.candidates_scanned == 0
    assert recorded_filters == []

    # GUEST -> PUBLIC only sent in MongoDB filter
    guest_res = await store.search(
        VectorSearchQuery(
            query_vector=(1.0, 0.0, 0.0, 0.0),
            allowed_scopes=frozenset(resolve_scopes_for_role(Role.GUEST)),
            embedding_model="gemini-embedding-001",
            embedding_model_version="1",
            embedding_dimensions=4,
            top_k=10,
            min_score=0.0,
        )
    )
    assert recorded_filters[-1]["visibility_scope"] == {"$in": ["PUBLIC"]}
    assert [h.document_id for h in guest_res.hits] == ["doc-pub"]
    assert guest_res.candidates_scanned == 1

    # TRUSTED -> PUBLIC + TRUSTED only
    trusted_res = await store.search(
        VectorSearchQuery(
            query_vector=(1.0, 0.0, 0.0, 0.0),
            allowed_scopes=frozenset(resolve_scopes_for_role(Role.TRUSTED)),
            embedding_model="gemini-embedding-001",
            embedding_model_version="1",
            embedding_dimensions=4,
            top_k=10,
            min_score=0.0,
        )
    )
    assert {h.document_id for h in trusted_res.hits} == {"doc-pub", "doc-trust"}

    # OWNER -> all four scopes
    owner_res = await store.search(
        VectorSearchQuery(
            query_vector=(1.0, 0.0, 0.0, 0.0),
            allowed_scopes=frozenset(resolve_scopes_for_role(Role.OWNER)),
            embedding_model="gemini-embedding-001",
            embedding_model_version="1",
            embedding_dimensions=4,
            top_k=10,
            min_score=0.0,
        )
    )
    assert {h.document_id for h in owner_res.hits} == {
        "doc-pub",
        "doc-trust",
        "doc-priv",
        "doc-conf",
    }


async def test_batched_cursor_streaming_and_deterministic_truncation(
    isolated_db: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Streaming cursor evaluates final batches accurately and reports truncation deterministically."""
    base_time = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    # Insert 5 chunks with distinct created_at timestamps; best match is oldest (chunk 4)
    chunks = [
        _make_chunk(
            document_id="doc-stream",
            chunk_index=i,
            content=f"Chunk {i}",
            visibility_scope=VisibilityScope.PRIVATE,
            embedding=(1.0, 0.0, 0.0, 0.0) if i == 4 else (0.5, 0.866, 0.0, 0.0),
            created_at=base_time + timedelta(seconds=(10 - i)),
        )
        for i in range(5)
    ]

    # Case 1: scan_batch_size=2 with max_candidate_chunks=10 evaluates all 5 across 3 batches
    stream_store = MongoNumpyVectorStore(
        isolated_db, max_candidate_chunks=10, scan_batch_size=2
    )
    await stream_store.upsert_chunks(chunks)

    full_res = await stream_store.search(
        VectorSearchQuery(
            query_vector=(1.0, 0.0, 0.0, 0.0),
            allowed_scopes=frozenset({VisibilityScope.PRIVATE}),
            embedding_model="gemini-embedding-001",
            embedding_model_version="1",
            embedding_dimensions=4,
            top_k=2,
            min_score=0.0,
        )
    )
    assert full_res.truncated is False
    assert full_res.candidates_scanned == 5
    assert full_res.hits[0].chunk_index == 4
    assert full_res.hits[0].score == pytest.approx(1.0, abs=1e-5)

    # Case 2: max_candidate_chunks=2 scans newest 2 chunks deterministically (0, 1) and flags truncated=True
    capped_store = MongoNumpyVectorStore(
        isolated_db, max_candidate_chunks=2, scan_batch_size=1
    )
    with caplog.at_level(logging.WARNING):
        capped_res = await capped_store.search(
            VectorSearchQuery(
                query_vector=(1.0, 0.0, 0.0, 0.0),
                allowed_scopes=frozenset({VisibilityScope.PRIVATE}),
                embedding_model="gemini-embedding-001",
                embedding_model_version="1",
                embedding_dimensions=4,
                top_k=5,
                min_score=0.0,
            )
        )
    assert capped_res.truncated is True
    assert capped_res.candidates_scanned == 2
    assert [h.chunk_index for h in capped_res.hits] == [0, 1]
    assert any("candidate ceiling (2) reached" in rec.message for rec in caplog.records)


async def test_model_version_and_dimension_isolation(isolated_db: Any) -> None:
    """Chunks from other embedding models, versions, or dimensions are excluded."""
    store = MongoNumpyVectorStore(isolated_db)
    await store.upsert_chunks(
        [
            _make_chunk(
                document_id="doc-match",
                chunk_index=0,
                content="Active model v1 dim4",
                visibility_scope=VisibilityScope.PUBLIC,
                embedding=(1.0, 0.0, 0.0, 0.0),
                embedding_model="gemini-embedding-001",
                embedding_model_version="1",
            ),
            _make_chunk(
                document_id="doc-old-ver",
                chunk_index=0,
                content="Different version v2",
                visibility_scope=VisibilityScope.PUBLIC,
                embedding=(1.0, 0.0, 0.0, 0.0),
                embedding_model="gemini-embedding-001",
                embedding_model_version="2",
            ),
            _make_chunk(
                document_id="doc-other-model",
                chunk_index=0,
                content="Different model name",
                visibility_scope=VisibilityScope.PUBLIC,
                embedding=(1.0, 0.0, 0.0, 0.0),
                embedding_model="other-embedding-model",
                embedding_model_version="1",
            ),
            _make_chunk(
                document_id="doc-other-dim",
                chunk_index=0,
                content="Different dimensions dim2",
                visibility_scope=VisibilityScope.PUBLIC,
                embedding=(1.0, 0.0),
                embedding_model="gemini-embedding-001",
                embedding_model_version="1",
            ),
        ]
    )

    res = await store.search(
        VectorSearchQuery(
            query_vector=(1.0, 0.0, 0.0, 0.0),
            allowed_scopes=frozenset({VisibilityScope.PUBLIC}),
            embedding_model="gemini-embedding-001",
            embedding_model_version="1",
            embedding_dimensions=4,
            top_k=10,
            min_score=0.0,
        )
    )
    assert [h.document_id for h in res.hits] == ["doc-match"]


async def test_zero_norm_and_corrupted_chunk_resilience(isolated_db: Any) -> None:
    """Zero-norm/underflow queries short-circuit; corrupted stored chunks are skipped."""
    store = MongoNumpyVectorStore(isolated_db)
    await store.upsert_chunks(
        [
            _make_chunk(
                document_id="doc-good",
                chunk_index=0,
                content="Valid vector chunk",
                visibility_scope=VisibilityScope.PUBLIC,
                embedding=(1.0, 0.0, 0.0, 0.0),
            )
        ]
    )
    await isolated_db["document_chunks"].insert_many(
        [
            {
                "document_id": "doc-zero",
                "chunk_index": 0,
                "content": "Zero vector",
                "visibility_scope": "PUBLIC",
                "epistemic_tier": "AI_INFERENCE",
                "verification_status": "UNVERIFIED",
                "embedding": [0.0, 0.0, 0.0, 0.0],
                "embedding_model": "gemini-embedding-001",
                "embedding_model_version": "1",
                "embedding_dimensions": 4,
            },
            {
                "document_id": "doc-badlen",
                "chunk_index": 0,
                "content": "Wrong length vector",
                "visibility_scope": "PUBLIC",
                "epistemic_tier": "AI_INFERENCE",
                "verification_status": "UNVERIFIED",
                "embedding": [1.0, 0.0],
                "embedding_model": "gemini-embedding-001",
                "embedding_model_version": "1",
                "embedding_dimensions": 4,
            },
        ]
    )

    find_spy = MagicMock(side_effect=AssertionError("find() must not run on zero-norm query"))
    orig_find = store._collection.find
    store._collection.find = find_spy  # type: ignore[method-assign]

    for zero_like in ((0.0, 0.0, 0.0, 0.0), (1e-30, 0.0, 0.0, 0.0)):
        zero_res = await store.search(
            VectorSearchQuery(
                query_vector=zero_like,
                allowed_scopes=frozenset({VisibilityScope.PUBLIC}),
                embedding_model="gemini-embedding-001",
                embedding_model_version="1",
                embedding_dimensions=4,
                top_k=5,
                min_score=0.0,
            )
        )
        assert zero_res.hits == []
        assert zero_res.candidates_scanned == 0

    store._collection.find = orig_find  # type: ignore[method-assign]
    res = await store.search(
        VectorSearchQuery(
            query_vector=(1.0, 0.0, 0.0, 0.0),
            allowed_scopes=frozenset({VisibilityScope.PUBLIC}),
            embedding_model="gemini-embedding-001",
            embedding_model_version="1",
            embedding_dimensions=4,
            top_k=5,
            min_score=0.0,
        )
    )
    assert [h.document_id for h in res.hits] == ["doc-good"]


async def test_metadata_sync_retries_quarantine_and_delete(isolated_db: Any) -> None:
    """Tests normal metadata sync, expected count checks, partial-update retry, and fail-closed quarantine."""
    store = MongoNumpyVectorStore(isolated_db)
    await store.upsert_chunks(
        [
            _make_chunk(
                document_id="doc-1",
                chunk_index=0,
                content="Chunk zero",
                visibility_scope=VisibilityScope.PUBLIC,
                embedding=(1.0, 0.0, 0.0, 0.0),
            ),
            _make_chunk(
                document_id="doc-1",
                chunk_index=1,
                content="Chunk one",
                visibility_scope=VisibilityScope.PUBLIC,
                embedding=(0.9, 0.1, 0.0, 0.0),
            ),
            _make_chunk(
                document_id="doc-2",
                chunk_index=0,
                content="Separate doc",
                visibility_scope=VisibilityScope.PUBLIC,
                embedding=(0.8, 0.2, 0.0, 0.0),
            ),
        ]
    )

    # No-op cases
    noop = await store.update_document_metadata("   ", visibility_scope=VisibilityScope.PRIVATE)
    assert noop.matched_count == 0
    noop_fields = await store.update_document_metadata("doc-1")
    assert noop_fields.matched_count == 0

    # Expected chunk count mismatch raises VectorMetadataSyncError
    with pytest.raises(VectorMetadataSyncError, match="expected 99"):
        await store.update_document_metadata(
            "doc-1",
            verification_status=VerificationStatus.OWNER_CONFIRMED,
            expected_chunk_count=99,
        )

    # Simulate partial update (only 1 of 2 chunks updated on attempt 1 -> healed on retry!)
    orig_update_many = store._collection.update_many
    call_count = 0

    async def _partial_then_heal(filter_arg, update_arg, *args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            # Update only chunk 0 to simulate a partial crash before chunk 1
            await store._collection.update_one(
                {"document_id": "doc-1", "chunk_index": 0}, update_arg
            )
            raise PyMongoError("Simulated mid-batch interruption")
        return await orig_update_many(filter_arg, update_arg, *args, **kwargs)

    store._collection.update_many = _partial_then_heal  # type: ignore[method-assign]
    healed = await store.update_document_metadata(
        "doc-1",
        visibility_scope=VisibilityScope.PRIVATE,
        epistemic_tier=EpistemicTier.VERIFIED_FACT,
        expected_chunk_count=2,
        max_retries=2,
    )
    store._collection.update_many = orig_update_many  # type: ignore[method-assign]
    assert healed.attempts == 2
    assert healed.matched_count == 2
    assert healed.remaining_mismatched == 0

    # Reset doc-1 back to PUBLIC, then simulate UNRECOVERABLE partial failure during tightening PUBLIC -> CONFIDENTIAL:
    await store.update_document_metadata("doc-1", visibility_scope=VisibilityScope.PUBLIC)

    async def _always_partial_fail(filter_arg, update_arg, *args, **kwargs):
        # Leave chunk 1 stuck as PUBLIC while chunk 0 moves to CONFIDENTIAL
        await store._collection.update_one(
            {"document_id": "doc-1", "chunk_index": 0}, update_arg
        )
        raise PyMongoError("Persistent storage error")

    store._collection.update_many = _always_partial_fail  # type: ignore[method-assign]
    with pytest.raises(VectorMetadataSyncError) as exc_info:
        await store.update_document_metadata(
            "doc-1",
            visibility_scope=VisibilityScope.CONFIDENTIAL,
            max_retries=1,
        )
    store._collection.update_many = orig_update_many  # type: ignore[method-assign]

    # Less-restrictive stale PUBLIC chunk was quarantined (deleted) fail-closed!
    assert exc_info.value.quarantine_attempted is True
    assert exc_info.value.quarantine_failed is False
    assert exc_info.value.quarantined_stale_count == 1
    assert exc_info.value.remaining_mismatched == 0
    guest_res = await store.search(
        VectorSearchQuery(
            query_vector=(1.0, 0.0, 0.0, 0.0),
            allowed_scopes=frozenset(resolve_scopes_for_role(Role.GUEST)),
            embedding_model="gemini-embedding-001",
            embedding_model_version="1",
            embedding_dimensions=4,
            top_k=10,
            min_score=0.0,
        )
    )
    # GUEST must NOT see any chunk of doc-1!
    assert [h.document_id for h in guest_res.hits] == ["doc-2"]

    # Clean up remaining doc-1 chunk via delete_by_document_id
    assert await store.delete_by_document_id("doc-1") == 1
    assert await isolated_db["document_chunks"].count_documents({}) == 1


async def test_pymongo_errors_translate_to_vector_store_error(isolated_db: Any) -> None:
    """PyMongoError translates cleanly to VectorStoreError across all operations."""
    store = MongoNumpyVectorStore(isolated_db)
    chunk = _make_chunk(
        document_id="doc-err",
        chunk_index=0,
        content="Content",
        visibility_scope=VisibilityScope.PUBLIC,
        embedding=(1.0, 0.0, 0.0, 0.0),
    )

    store._collection = MagicMock()
    store._collection.bulk_write = AsyncMock(side_effect=PyMongoError("bulk fail"))
    store._collection.find = MagicMock(side_effect=PyMongoError("find fail"))
    store._collection.delete_many = AsyncMock(side_effect=PyMongoError("del fail"))
    store._collection.update_many = AsyncMock(side_effect=PyMongoError("upd fail"))
    store._collection.count_documents = AsyncMock(side_effect=PyMongoError("cnt fail"))

    with pytest.raises(VectorStoreError):
        await store.upsert_chunks([chunk])
    with pytest.raises(VectorStoreError):
        await store.search(
            VectorSearchQuery(
                query_vector=(1.0, 0.0, 0.0, 0.0),
                allowed_scopes=frozenset({VisibilityScope.PUBLIC}),
                embedding_model="gemini-embedding-001",
                embedding_model_version="1",
                embedding_dimensions=4,
            )
        )
    with pytest.raises(VectorStoreError):
        await store.delete_by_document_id("doc-err")
    with pytest.raises(VectorStoreError):
        await store.update_document_metadata(
            "doc-err", epistemic_tier=EpistemicTier.EXPLICIT_OPINION, max_retries=0
        )


async def test_quarantine_preserves_equal_more_restrictive_and_other_docs(
    isolated_db: Any,
) -> None:
    """Scope-tightening quarantine deletes only less-restrictive chunks of target document."""
    store = MongoNumpyVectorStore(isolated_db)
    await store.upsert_chunks(
        [
            _make_chunk(
                document_id="doc-target",
                chunk_index=0,
                content="Stale public chunk",
                visibility_scope=VisibilityScope.PUBLIC,
                embedding=(1.0, 0.0, 0.0, 0.0),
            ),
            _make_chunk(
                document_id="doc-target",
                chunk_index=1,
                content="Equal private chunk",
                visibility_scope=VisibilityScope.PRIVATE,
                embedding=(0.9, 0.1, 0.0, 0.0),
            ),
            _make_chunk(
                document_id="doc-target",
                chunk_index=2,
                content="More restrictive confidential chunk",
                visibility_scope=VisibilityScope.CONFIDENTIAL,
                embedding=(0.8, 0.2, 0.0, 0.0),
            ),
            _make_chunk(
                document_id="doc-other",
                chunk_index=0,
                content="Other document public chunk",
                visibility_scope=VisibilityScope.PUBLIC,
                embedding=(1.0, 0.0, 0.0, 0.0),
            ),
        ]
    )

    # Blank document_id guard inside _quarantine_less_restrictive_chunks returns safely
    assert await store._quarantine_less_restrictive_chunks(
        "   ", VisibilityScope.CONFIDENTIAL
    ) == (False, 0, False)

    # Tighten doc-target -> PRIVATE with update_many failing immediately
    store._collection.update_many = AsyncMock(side_effect=PyMongoError("Write interrupted"))  # type: ignore[method-assign]
    with pytest.raises(VectorMetadataSyncError) as exc_info:
        await store.update_document_metadata(
            "doc-target",
            visibility_scope=VisibilityScope.PRIVATE,
            max_retries=0,
        )

    assert exc_info.value.quarantine_attempted is True
    assert exc_info.value.quarantine_failed is False
    assert exc_info.value.quarantined_stale_count == 1
    # chunk 1 already PRIVATE; chunk 2 remains CONFIDENTIAL (!= PRIVATE) -> 1 mismatched
    assert exc_info.value.remaining_mismatched == 1

    remaining_target = await isolated_db["document_chunks"].find(
        {"document_id": "doc-target"}
    ).sort("chunk_index", 1).to_list(length=10)
    assert [(d["chunk_index"], d["visibility_scope"]) for d in remaining_target] == [
        (1, "PRIVATE"),
        (2, "CONFIDENTIAL"),
    ]

    remaining_other = await isolated_db["document_chunks"].find_one(
        {"document_id": "doc-other"}
    )
    assert remaining_other is not None
    assert remaining_other["visibility_scope"] == "PUBLIC"


async def test_quarantine_db_failure_reports_unknown_mismatch_and_logs_critical(
    isolated_db: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """When count_documents and quarantine delete_many fail, error reports None and quarantine_failed=True."""
    store = MongoNumpyVectorStore(isolated_db)
    store._collection = MagicMock()
    store._collection.update_many = AsyncMock(side_effect=PyMongoError("update fail"))
    store._collection.count_documents = AsyncMock(side_effect=PyMongoError("count fail"))
    store._collection.delete_many = AsyncMock(side_effect=PyMongoError("quarantine fail"))

    with caplog.at_level(logging.CRITICAL):
        with pytest.raises(VectorMetadataSyncError) as exc_info:
            await store.update_document_metadata(
                "doc-outage",
                visibility_scope=VisibilityScope.CONFIDENTIAL,
                max_retries=0,
            )

    err = exc_info.value
    assert err.remaining_mismatched is None
    assert err.quarantine_attempted is True
    assert err.quarantine_failed is True
    assert err.quarantined_stale_count == 0
    assert any("quarantine delete failed" in rec.message for rec in caplog.records)
    assert any("quarantine_failed=True" in rec.message for rec in caplog.records)


async def test_count_by_document_and_title_origin_metadata_sync(
    isolated_db: Any,
) -> None:
    """count_by_document_id and update_document_metadata synchronize title/origin cleanly."""
    store = MongoNumpyVectorStore(isolated_db)
    assert await store.count_by_document_id("   ") == 0
    assert await store.count_by_document_id("doc-meta-sync") == 0

    await store.upsert_chunks(
        [
            _make_chunk(
                document_id="doc-meta-sync",
                chunk_index=0,
                content="First architecture chunk",
                visibility_scope=VisibilityScope.PRIVATE,
                embedding=(1.0, 0.0, 0.0, 0.0),
                document_title="Original Title",
                source_origin="owner_upload",
            ),
            _make_chunk(
                document_id="doc-meta-sync",
                chunk_index=1,
                content="Second architecture chunk",
                visibility_scope=VisibilityScope.PRIVATE,
                embedding=(0.9, 0.1, 0.0, 0.0),
                document_title="Original Title",
                source_origin="owner_upload",
            ),
        ]
    )
    assert await store.count_by_document_id("doc-meta-sync") == 2

    res = await store.update_document_metadata(
        "doc-meta-sync",
        document_title="Renamed Architecture Doc",
        source_origin="project_repo",
        expected_chunk_count=2,
    )
    assert res.matched_count == 2
    assert res.remaining_mismatched == 0

    search_res = await store.search(
        VectorSearchQuery(
            query_vector=(1.0, 0.0, 0.0, 0.0),
            allowed_scopes=frozenset({VisibilityScope.PRIVATE}),
            embedding_model="gemini-embedding-001",
            embedding_model_version="1",
            embedding_dimensions=4,
            top_k=5,
            min_score=0.0,
        )
    )
    assert len(search_res.hits) == 2
    assert all(hit.document_title == "Renamed Architecture Doc" for hit in search_res.hits)
    assert all(hit.source_origin == "project_repo" for hit in search_res.hits)
