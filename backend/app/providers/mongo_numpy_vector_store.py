"""Local Windows-compatible VectorStoreProvider backed by MongoDB + NumPy."""

import asyncio
from collections.abc import Sequence
from datetime import datetime, timezone
import logging
import math
from typing import Any

import numpy as np
from pymongo import DESCENDING, UpdateOne
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import PyMongoError

from app.modules.intelligence.models import EpistemicTier
from app.modules.permissions.models import SCOPE_RANK, VisibilityScope
from app.providers.vector_store import (
    MetadataUpdateResult,
    VectorChunkRecord,
    VectorMetadataSyncError,
    VectorSearchHit,
    VectorSearchQuery,
    VectorSearchResponse,
    VectorStoreError,
    VectorValidationError,
    VerificationStatus,
)

logger = logging.getLogger(__name__)

_SEARCH_PROJECTION: dict[str, int] = {
    "_id": 1,
    "document_id": 1,
    "chunk_index": 1,
    "content": 1,
    "visibility_scope": 1,
    "epistemic_tier": 1,
    "verification_status": 1,
    "embedding": 1,
    "embedding_model": 1,
    "embedding_model_version": 1,
    "document_title": 1,
    "source_origin": 1,
}


def _utc_now_ms() -> datetime:
    """Return UTC datetime truncated to millisecond precision (matches BSON)."""
    now = datetime.now(timezone.utc)
    return now.replace(microsecond=(now.microsecond // 1000) * 1000)


def _merge_top_k(
    existing: list[VectorSearchHit],
    incoming: list[VectorSearchHit],
    top_k: int,
) -> list[VectorSearchHit]:
    """Merge and deterministically rank top-k hits by `(-score, doc_id, chunk_index)`."""
    if not incoming:
        return existing
    combined = existing + incoming
    combined.sort(key=lambda hit: (-hit.score, hit.document_id, hit.chunk_index))
    return combined[:top_k]


def _score_candidate_docs_sync(
    docs: list[dict[str, Any]],
    query_vector: tuple[float, ...],
    expected_dimensions: int,
    allowed_scopes: frozenset[VisibilityScope],
    top_k: int,
    min_score: float,
) -> list[VectorSearchHit]:
    """Compute vectorized float32 cosine similarity for one bounded batch."""
    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        q_arr = np.asarray(query_vector, dtype=np.float32)
        if not bool(np.all(np.isfinite(q_arr))):
            return []
        q_norm = float(np.linalg.norm(q_arr))
        if q_norm <= 0.0 or not math.isfinite(q_norm):
            return []
        q_unit = q_arr / np.float32(q_norm)

    valid_docs: list[dict[str, Any]] = []
    vectors: list[list[float]] = []
    skipped_invalid = 0

    for doc in docs:
        try:
            scope = VisibilityScope(doc["visibility_scope"])
            if scope not in allowed_scopes:
                skipped_invalid += 1
                continue
            tier = EpistemicTier(doc["epistemic_tier"])
            ver_status = VerificationStatus(doc["verification_status"])
            raw_emb = doc.get("embedding")
            if not isinstance(raw_emb, list) or len(raw_emb) != expected_dimensions:
                skipped_invalid += 1
                continue
            if not all(
                isinstance(x, (int, float))
                and not isinstance(x, bool)
                and math.isfinite(float(x))
                for x in raw_emb
            ):
                skipped_invalid += 1
                continue
            valid_docs.append(
                {
                    "doc": doc,
                    "scope": scope,
                    "tier": tier,
                    "ver_status": ver_status,
                }
            )
            vectors.append([float(x) for x in raw_emb])
        except (KeyError, TypeError, ValueError):
            skipped_invalid += 1

    if skipped_invalid:
        logger.warning(
            "Skipped %d malformed or mismatched vector chunks during RAG search.",
            skipped_invalid,
        )

    if not vectors:
        return []

    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        matrix = np.asarray(vectors, dtype=np.float32)
        finite_rows = np.all(np.isfinite(matrix), axis=1)
        norms = np.linalg.norm(matrix, axis=1)
        non_zero_mask = finite_rows & (norms > 0.0) & np.isfinite(norms)
        if not np.any(non_zero_mask):
            return []

        filtered_indices = np.flatnonzero(non_zero_mask)
        valid_matrix = matrix[filtered_indices]
        valid_norms = norms[filtered_indices]
        raw_scores = (valid_matrix @ q_unit) / valid_norms
        clipped_scores = np.clip(raw_scores, -1.0, 1.0)

    ranked_candidates: list[VectorSearchHit] = []
    for pos, score_np in enumerate(clipped_scores):
        score = float(score_np)
        if not math.isfinite(score) or score < min_score:
            continue
        entry = valid_docs[int(filtered_indices[pos])]
        doc = entry["doc"]
        hit = VectorSearchHit(
            chunk_id=str(doc["_id"]),
            document_id=str(doc["document_id"]),
            chunk_index=int(doc["chunk_index"]),
            content=str(doc["content"]),
            score=score,
            visibility_scope=entry["scope"],
            epistemic_tier=entry["tier"],
            verification_status=entry["ver_status"],
            embedding_model=str(doc["embedding_model"]),
            embedding_model_version=str(doc["embedding_model_version"]),
            document_title=str(doc.get("document_title", "")),
            source_origin=str(doc.get("source_origin", "")),
        )
        ranked_candidates.append(hit)

    ranked_candidates.sort(
        key=lambda item: (-item.score, item.document_id, item.chunk_index)
    )
    return ranked_candidates[:top_k]


class MongoNumpyVectorStore:
    """Local `VectorStoreProvider` using MongoDB scope pre-filtering and NumPy.

    Note on standalone MongoDB atomicity:
    - Multi-document transactions require a MongoDB Replica Set or Atlas. On local
      standalone MongoDB 8.2.3, `update_document_metadata()` uses per-document atomic
      `update_many()` with bounded idempotent retries, mismatch verification, and
      fail-closed quarantine deletion of stale less-restrictive chunks if scope
      tightening fails partially.
    """

    COLLECTION_NAME = "document_chunks"

    def __init__(
        self,
        db: AsyncDatabase[dict[str, Any]],
        *,
        max_candidate_chunks: int = 5000,
        scan_batch_size: int = 1000,
    ) -> None:
        if max_candidate_chunks < 1:
            raise ValueError("max_candidate_chunks must be >= 1.")
        if scan_batch_size < 1:
            raise ValueError("scan_batch_size must be >= 1.")
        self._collection = db[self.COLLECTION_NAME]
        self._max_candidate_chunks = int(max_candidate_chunks)
        self._scan_batch_size = int(scan_batch_size)

    async def upsert_chunks(self, chunks: Sequence[VectorChunkRecord]) -> int:
        """Validate and upsert chunk vectors idempotently by `(document_id, chunk_index)`."""
        if not chunks:
            return 0

        now = _utc_now_ms()
        operations: list[UpdateOne] = []
        for chunk in chunks:
            if not isinstance(chunk, VectorChunkRecord):
                raise VectorValidationError(
                    "All upserted chunks must be valid VectorChunkRecord instances."
                )
            # Re-run model validation defensively against mutated/bypassed inputs.
            validated = VectorChunkRecord.model_validate(chunk.model_dump())
            created_at = validated.created_at or now
            doc_fields: dict[str, Any] = {
                "document_id": validated.document_id,
                "chunk_index": int(validated.chunk_index),
                "content": validated.content,
                "visibility_scope": validated.visibility_scope.value,
                "epistemic_tier": validated.epistemic_tier.value,
                "verification_status": validated.verification_status.value,
                "embedding": [float(v) for v in validated.embedding],
                "embedding_model": validated.embedding_model,
                "embedding_model_version": validated.embedding_model_version,
                "embedding_dimensions": int(validated.embedding_dimensions),
                "token_count": int(validated.token_count),
                "document_title": validated.document_title,
                "source_origin": validated.source_origin,
            }
            operations.append(
                UpdateOne(
                    {
                        "document_id": validated.document_id,
                        "chunk_index": int(validated.chunk_index),
                    },
                    {
                        "$set": doc_fields,
                        "$setOnInsert": {"created_at": created_at},
                    },
                    upsert=True,
                )
            )

        try:
            result = await self._collection.bulk_write(operations, ordered=True)
        except PyMongoError as exc:
            logger.error("Failed to upsert vector chunks: %s", type(exc).__name__)
            raise VectorStoreError("Failed to persist vector chunks.") from exc

        return int(result.upserted_count + result.matched_count)

    async def search(self, query: VectorSearchQuery) -> VectorSearchResponse:
        """Stream scope-filtered candidate batches and return bounded ranked hits."""
        if not query.allowed_scopes:
            return VectorSearchResponse()

        with np.errstate(over="ignore", under="ignore", invalid="ignore"):
            q_arr = np.asarray(query.query_vector, dtype=np.float32)
            if not bool(np.all(np.isfinite(q_arr))):
                return VectorSearchResponse()
            q_norm = float(np.linalg.norm(q_arr))
        if q_norm <= 0.0 or not math.isfinite(q_norm):
            return VectorSearchResponse()

        mongo_filter: dict[str, Any] = {
            "visibility_scope": {
                "$in": sorted(scope.value for scope in query.allowed_scopes)
            },
            "embedding_model": query.embedding_model,
            "embedding_model_version": query.embedding_model_version,
            "embedding_dimensions": int(query.embedding_dimensions),
        }

        fetch_limit = self._max_candidate_chunks + 1
        top_hits: list[VectorSearchHit] = []
        batch_docs: list[dict[str, Any]] = []
        candidates_scanned = 0
        truncated = False

        try:
            cursor = (
                self._collection.find(mongo_filter, _SEARCH_PROJECTION)
                .sort([("created_at", DESCENDING), ("_id", DESCENDING)])
                .batch_size(self._scan_batch_size)
                .limit(fetch_limit)
            )
            async for doc in cursor:
                if candidates_scanned >= self._max_candidate_chunks:
                    truncated = True
                    break
                batch_docs.append(doc)
                candidates_scanned += 1
                if len(batch_docs) >= self._scan_batch_size:
                    batch_hits = await asyncio.to_thread(
                        _score_candidate_docs_sync,
                        batch_docs,
                        query.query_vector,
                        query.embedding_dimensions,
                        query.allowed_scopes,
                        query.top_k,
                        query.min_score,
                    )
                    top_hits = _merge_top_k(top_hits, batch_hits, query.top_k)
                    batch_docs = []
        except PyMongoError as exc:
            logger.error("Failed to query vector chunks: %s", type(exc).__name__)
            raise VectorStoreError("Failed to search vector store.") from exc

        if batch_docs:
            batch_hits = await asyncio.to_thread(
                _score_candidate_docs_sync,
                batch_docs,
                query.query_vector,
                query.embedding_dimensions,
                query.allowed_scopes,
                query.top_k,
                query.min_score,
            )
            top_hits = _merge_top_k(top_hits, batch_hits, query.top_k)

        if truncated:
            logger.warning(
                "MongoNumpyVectorStore candidate ceiling (%d) reached; results may be "
                "truncated. Consider migrating to Qdrant or Atlas Vector Search.",
                self._max_candidate_chunks,
            )

        return VectorSearchResponse(
            hits=top_hits,
            candidates_scanned=candidates_scanned,
            truncated=truncated,
        )

    async def delete_by_document_id(self, document_id: str) -> int:
        """Delete all stored chunks belonging to `document_id`."""
        cleaned_id = document_id.strip()
        if not cleaned_id:
            return 0
        try:
            result = await self._collection.delete_many({"document_id": cleaned_id})
        except PyMongoError as exc:
            logger.error("Failed to delete vector chunks: %s", type(exc).__name__)
            raise VectorStoreError("Failed to delete vector chunks.") from exc
        return int(result.deleted_count)

    async def count_by_document_id(self, document_id: str) -> int:
        """Return exact count of stored chunks belonging to `document_id`."""
        cleaned_id = document_id.strip()
        if not cleaned_id:
            return 0
        try:
            return int(
                await self._collection.count_documents({"document_id": cleaned_id})
            )
        except PyMongoError as exc:
            logger.error("Failed to count vector chunks: %s", type(exc).__name__)
            raise VectorStoreError("Failed to count vector chunks.") from exc

    async def _quarantine_less_restrictive_chunks(
        self,
        document_id: str,
        target_scope: VisibilityScope,
    ) -> tuple[bool, int, bool]:
        """Fail closed by deleting chunks left more permissive than `target_scope`.

        Returns `(quarantine_attempted, deleted_count, quarantine_failed)`.
        """
        cleaned_id = document_id.strip()
        if not cleaned_id:
            return False, 0, False

        less_restrictive = [
            scope.value
            for scope in VisibilityScope
            if SCOPE_RANK[scope] < SCOPE_RANK[target_scope]
        ]
        if not less_restrictive:
            return False, 0, False

        try:
            res = await self._collection.delete_many(
                {
                    "document_id": cleaned_id,
                    "visibility_scope": {"$in": less_restrictive},
                }
            )
            return True, int(res.deleted_count), False
        except PyMongoError as exc:
            logger.critical(
                "CRITICAL: Fail-closed quarantine delete failed after partial scope "
                "update (%s); stale less-restrictive chunks may remain.",
                type(exc).__name__,
            )
            return True, 0, True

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
        """Update chunk metadata with idempotent retries and post-update verification.

        Because standalone MongoDB does not support multi-document transactions across
        chunks, `update_many()` can partially update chunks if an error occurs mid-run.
        This method retries mismatched chunks idempotently, verifies zero remaining
        mismatches (and optional `expected_chunk_count`), and if scope tightening still
        leaves stale less-restrictive chunks after retries, quarantines them fail-closed
        before raising `VectorMetadataSyncError`.
        """
        cleaned_id = document_id.strip()
        if not cleaned_id:
            return MetadataUpdateResult(
                matched_count=0, modified_count=0, remaining_mismatched=0, attempts=1
            )
        if expected_chunk_count is not None and expected_chunk_count < 0:
            raise VectorValidationError("expected_chunk_count must be >= 0.")

        updates: dict[str, Any] = {}
        if visibility_scope is not None:
            updates["visibility_scope"] = visibility_scope.value
        if epistemic_tier is not None:
            updates["epistemic_tier"] = epistemic_tier.value
        if verification_status is not None:
            updates["verification_status"] = verification_status.value
        if document_title is not None:
            cleaned_title = document_title.strip()
            if not cleaned_title or len(cleaned_title) > 240:
                raise VectorValidationError(
                    "document_title must be between 1 and 240 characters."
                )
            updates["document_title"] = cleaned_title
        if source_origin is not None:
            cleaned_origin = source_origin.strip()
            if not cleaned_origin or len(cleaned_origin) > 120:
                raise VectorValidationError(
                    "source_origin must be between 1 and 120 characters."
                )
            updates["source_origin"] = cleaned_origin

        if not updates:
            return MetadataUpdateResult(
                matched_count=0, modified_count=0, remaining_mismatched=0, attempts=1
            )

        mismatch_filter: dict[str, Any] = {
            "document_id": cleaned_id,
            "$or": [{field: {"$ne": val}} for field, val in updates.items()],
        }

        max_attempts = 1 + max(0, int(max_retries))
        total_modified = 0
        initial_matched = 0
        remaining_mismatched: int | None = None
        last_error: PyMongoError | None = None

        for attempt in range(1, max_attempts + 1):
            target_filter = (
                {"document_id": cleaned_id} if attempt == 1 else mismatch_filter
            )
            try:
                res = await self._collection.update_many(
                    target_filter, {"$set": updates}
                )
                if attempt == 1:
                    initial_matched = int(res.matched_count)
                total_modified += int(res.modified_count)
                remaining_mismatched = int(
                    await self._collection.count_documents(mismatch_filter)
                )
                last_error = None
                if remaining_mismatched == 0:
                    total_present = (
                        initial_matched
                        if attempt == 1
                        else int(
                            await self._collection.count_documents(
                                {"document_id": cleaned_id}
                            )
                        )
                    )
                    if (
                        expected_chunk_count is not None
                        and total_present != expected_chunk_count
                    ):
                        raise VectorMetadataSyncError(
                            f"Chunk count mismatch after metadata update: expected "
                            f"{expected_chunk_count}, found {total_present}.",
                            matched_count=total_present,
                            expected_count=expected_chunk_count,
                            remaining_mismatched=0,
                        )
                    return MetadataUpdateResult(
                        matched_count=total_present,
                        modified_count=total_modified,
                        remaining_mismatched=0,
                        attempts=attempt,
                    )
            except PyMongoError as exc:
                last_error = exc
                logger.warning(
                    "Metadata update attempt %d/%d failed with %s.",
                    attempt,
                    max_attempts,
                    type(exc).__name__,
                )

        # Retries exhausted with incomplete sync or DB error.
        quarantine_attempted = False
        quarantined_count = 0
        quarantine_failed = False
        if visibility_scope is not None:
            (
                quarantine_attempted,
                quarantined_count,
                quarantine_failed,
            ) = await self._quarantine_less_restrictive_chunks(
                cleaned_id, visibility_scope
            )

        # Measure remaining mismatched count after quarantine (never coerce unknown to 0).
        if quarantine_attempted and not quarantine_failed:
            try:
                remaining_mismatched = int(
                    await self._collection.count_documents(mismatch_filter)
                )
            except PyMongoError:
                remaining_mismatched = None
        elif remaining_mismatched is None:
            try:
                remaining_mismatched = int(
                    await self._collection.count_documents(mismatch_filter)
                )
            except PyMongoError:
                remaining_mismatched = None

        logger.critical(
            "CRITICAL: Document chunk metadata sync incomplete after %d attempts "
            "(remaining_mismatched=%s, quarantine_attempted=%s, quarantined_stale=%d, "
            "quarantine_failed=%s, error=%s).",
            max_attempts,
            remaining_mismatched if remaining_mismatched is not None else "unknown",
            quarantine_attempted,
            quarantined_count,
            quarantine_failed,
            type(last_error).__name__ if last_error is not None else "none",
        )
        raise VectorMetadataSyncError(
            "Failed to synchronize metadata across all document chunks consistently.",
            matched_count=initial_matched,
            expected_count=expected_chunk_count,
            remaining_mismatched=remaining_mismatched,
            quarantine_attempted=quarantine_attempted,
            quarantined_stale_count=quarantined_count,
            quarantine_failed=quarantine_failed,
        ) from last_error
