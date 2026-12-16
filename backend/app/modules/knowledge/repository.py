"""MongoDB repositories for `documents`, `document_contents`, and chunk inspection."""

from collections.abc import Iterable, Sequence
from datetime import datetime, timezone
import logging
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from pydantic import ValidationError
from pymongo import ASCENDING, DESCENDING, ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from app.modules.intelligence.models import EpistemicTier
from app.modules.knowledge.models import (
    DocumentChunkResponse,
    DocumentRecord,
    DocumentSourceType,
    IngestionStatus,
)
from app.modules.permissions.models import VisibilityScope
from app.providers.vector_store import VerificationStatus

_CHUNK_INSPECTION_PROJECTION: dict[str, int] = {
    "_id": 1,
    "document_id": 1,
    "chunk_index": 1,
    "content": 1,
    "visibility_scope": 1,
    "epistemic_tier": 1,
    "verification_status": 1,
    "embedding_model": 1,
    "embedding_model_version": 1,
    "embedding_dimensions": 1,
    "token_count": 1,
    "document_title": 1,
    "source_origin": 1,
    "created_at": 1,
}


def utc_now_ms() -> datetime:
    """Return UTC datetime truncated to millisecond precision (matches BSON)."""
    now = datetime.now(timezone.utc)
    return now.replace(microsecond=(now.microsecond // 1000) * 1000)


def _ensure_utc(value: Any) -> datetime:
    """Normalize naive datetimes returned by MongoDB drivers to UTC."""
    if not isinstance(value, datetime):
        return utc_now_ms()
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _parse_object_id(raw_id: str) -> ObjectId | None:
    """Safely parse a string ObjectId or return None when malformed."""
    try:
        return ObjectId(raw_id)
    except (InvalidId, TypeError):
        return None


class DuplicateDocumentError(Exception):
    """Raised when a document with the same SHA-256 `file_hash` already exists."""


class DocumentNotFoundError(Exception):
    """Raised when a requested document does not exist."""


class DocumentStateConflictError(Exception):
    """Raised when a document is already in an incompatible state (e.g. PENDING)."""


class InvalidDocumentRecordError(Exception):
    """Raised when a stored MongoDB document record fails schema validation."""


class KnowledgeRepository:
    """Async MongoDB repository for `documents`, `document_contents`, and safe chunks."""

    DOCUMENTS_COLLECTION = "documents"
    CONTENTS_COLLECTION = "document_contents"
    CHUNKS_COLLECTION = "document_chunks"

    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._documents = db[self.DOCUMENTS_COLLECTION]
        self._contents = db[self.CONTENTS_COLLECTION]
        self._chunks = db[self.CHUNKS_COLLECTION]

    @staticmethod
    def _to_record(doc: dict[str, Any]) -> DocumentRecord:
        copied = dict(doc)
        doc_id = str(copied.pop("_id"))
        try:
            confirmed_at = copied.get("confirmed_at")
            return DocumentRecord(
                id=doc_id,
                title=str(copied["title"]),
                source_type=DocumentSourceType(copied["source_type"]),
                source_origin=str(copied["source_origin"]),
                original_filename=(
                    str(copied["original_filename"])
                    if copied.get("original_filename") is not None
                    else None
                ),
                file_size_bytes=int(copied["file_size_bytes"]),
                file_hash=str(copied["file_hash"]),
                visibility_scope=VisibilityScope(copied["visibility_scope"]),
                epistemic_tier=EpistemicTier(copied["epistemic_tier"]),
                verification_status=VerificationStatus(copied["verification_status"]),
                tags=[str(tag) for tag in copied.get("tags", [])],
                ingestion_status=IngestionStatus(copied["ingestion_status"]),
                version=int(copied.get("version", 1)),
                chunk_count=int(copied.get("chunk_count", 0)),
                expected_chunk_count=int(copied.get("expected_chunk_count", 0)),
                metadata_sync_verified=bool(copied.get("metadata_sync_verified", False)),
                requires_reindex=bool(copied.get("requires_reindex", False)),
                embedding_model=(
                    str(copied["embedding_model"])
                    if copied.get("embedding_model") is not None
                    else None
                ),
                embedding_model_version=(
                    str(copied["embedding_model_version"])
                    if copied.get("embedding_model_version") is not None
                    else None
                ),
                embedding_dimensions=(
                    int(copied["embedding_dimensions"])
                    if copied.get("embedding_dimensions") is not None
                    else None
                ),
                last_error=(
                    str(copied["last_error"])
                    if copied.get("last_error") is not None
                    else None
                ),
                uploaded_by=str(copied["uploaded_by"]),
                confirmed_by=(
                    str(copied["confirmed_by"])
                    if copied.get("confirmed_by") is not None
                    else None
                ),
                confirmed_at=(
                    _ensure_utc(confirmed_at) if confirmed_at is not None else None
                ),
                created_at=_ensure_utc(copied["created_at"]),
                updated_at=_ensure_utc(copied["updated_at"]),
            )
        except (KeyError, TypeError, ValueError, ValidationError) as exc:
            raise InvalidDocumentRecordError(
                "Stored knowledge document record failed validation."
            ) from exc

    async def create_pending_document(
        self,
        *,
        title: str,
        source_type: DocumentSourceType,
        source_origin: str,
        original_filename: str | None,
        file_size_bytes: int,
        file_hash: str,
        visibility_scope: VisibilityScope,
        tags: list[str],
        expected_chunk_count: int,
        uploaded_by: str,
    ) -> DocumentRecord:
        """Insert a new document record starting PENDING, UNVERIFIED, and AI_INFERENCE."""
        now = utc_now_ms()
        payload: dict[str, Any] = {
            "title": title,
            "source_type": source_type.value,
            "source_origin": source_origin,
            "original_filename": original_filename,
            "file_size_bytes": int(file_size_bytes),
            "file_hash": file_hash,
            "visibility_scope": visibility_scope.value,
            "epistemic_tier": EpistemicTier.AI_INFERENCE.value,
            "verification_status": VerificationStatus.UNVERIFIED.value,
            "tags": list(tags),
            "ingestion_status": IngestionStatus.PENDING.value,
            "version": 1,
            "chunk_count": 0,
            "expected_chunk_count": int(expected_chunk_count),
            "metadata_sync_verified": False,
            "requires_reindex": False,
            "embedding_model": None,
            "embedding_model_version": None,
            "embedding_dimensions": None,
            "last_error": None,
            "uploaded_by": uploaded_by,
            "confirmed_by": None,
            "confirmed_at": None,
            "created_at": now,
            "updated_at": now,
        }
        try:
            res = await self._documents.insert_one(payload)
        except DuplicateKeyError as exc:
            raise DuplicateDocumentError(
                "A document with identical content already exists."
            ) from exc
        payload["_id"] = res.inserted_id
        return self._to_record(payload)

    async def upsert_document_content(
        self,
        document_id: str,
        extracted_text: str,
    ) -> None:
        """Persist normalized extracted text in `document_contents` for re-indexing."""
        now = utc_now_ms()
        await self._contents.update_one(
            {"document_id": document_id},
            {
                "$set": {
                    "extracted_text": extracted_text,
                    "char_count": len(extracted_text),
                    "updated_at": now,
                },
                "$setOnInsert": {"document_id": document_id, "created_at": now},
            },
            upsert=True,
        )

    async def get_document_content(self, document_id: str) -> str | None:
        """Load stored normalized extracted text for `document_id`."""
        doc = await self._contents.find_one(
            {"document_id": document_id}, {"extracted_text": 1}
        )
        if doc is None:
            return None
        text = doc.get("extracted_text")
        return str(text) if isinstance(text, str) else None

    async def delete_document_content(self, document_id: str) -> int:
        """Delete stored extracted text belonging to `document_id`."""
        res = await self._contents.delete_many({"document_id": document_id})
        return int(res.deleted_count)

    async def get_by_id(self, document_id: str) -> DocumentRecord | None:
        """Fetch a single document metadata record by ObjectId string."""
        oid = _parse_object_id(document_id)
        if oid is None:
            return None
        doc = await self._documents.find_one({"_id": oid})
        if doc is None:
            return None
        return self._to_record(doc)

    async def find_by_ids(
        self, document_ids: Sequence[str]
    ) -> dict[str, DocumentRecord]:
        """Batch-fetch document metadata records by ObjectId string."""
        oids = []
        seen_raw: set[str] = set()
        for raw_id in document_ids:
            cleaned = str(raw_id).strip()
            if not cleaned or cleaned in seen_raw:
                continue
            seen_raw.add(cleaned)
            oid = _parse_object_id(cleaned)
            if oid is not None:
                oids.append(oid)
        if not oids:
            return {}

        docs = await self._documents.find({"_id": {"$in": oids}}).to_list(
            length=len(oids)
        )
        results: dict[str, DocumentRecord] = {}
        for doc in docs:
            try:
                record = self._to_record(doc)
            except InvalidDocumentRecordError as exc:
                logging.getLogger(__name__).warning(
                    "Skipping malformed document record during live citation lookup (%s).",
                    type(exc).__name__,
                )
                continue
            results[record.id] = record
        return results

    async def list_documents(
        self,
        *,
        limit: int = 50,
        skip: int = 0,
        visibility_scope: VisibilityScope | None = None,
        ingestion_status: IngestionStatus | None = None,
        verification_status: VerificationStatus | None = None,
        source_type: DocumentSourceType | None = None,
        tag: str | None = None,
    ) -> tuple[list[DocumentRecord], int]:
        """Return paginated document metadata sorted newest-updated first."""
        query: dict[str, Any] = {}
        if visibility_scope is not None:
            query["visibility_scope"] = visibility_scope.value
        if ingestion_status is not None:
            query["ingestion_status"] = ingestion_status.value
        if verification_status is not None:
            query["verification_status"] = verification_status.value
        if source_type is not None:
            query["source_type"] = source_type.value
        if tag is not None and tag.strip():
            query["tags"] = tag.strip().lower()

        bounded_limit = max(1, min(limit, 200))
        bounded_skip = max(0, min(skip, 10000))
        total = int(await self._documents.count_documents(query))
        cursor = (
            self._documents.find(query)
            .sort([("updated_at", DESCENDING), ("_id", DESCENDING)])
            .skip(bounded_skip)
            .limit(bounded_limit)
        )
        docs = await cursor.to_list(length=bounded_limit)
        return [self._to_record(doc) for doc in docs], total

    async def mark_indexed(
        self,
        document_id: str,
        *,
        expected_chunk_count: int,
        chunk_count: int,
        embedding_model: str,
        embedding_model_version: str,
        embedding_dimensions: int,
    ) -> DocumentRecord:
        """Atomically transition a PENDING document to INDEXED once verified."""
        oid = _parse_object_id(document_id)
        if oid is None:
            raise DocumentNotFoundError("Document not found.")

        now = utc_now_ms()
        doc = await self._documents.find_one_and_update(
            {"_id": oid, "ingestion_status": IngestionStatus.PENDING.value},
            {
                "$set": {
                    "ingestion_status": IngestionStatus.INDEXED.value,
                    "chunk_count": int(chunk_count),
                    "expected_chunk_count": int(expected_chunk_count),
                    "metadata_sync_verified": True,
                    "requires_reindex": False,
                    "embedding_model": embedding_model,
                    "embedding_model_version": embedding_model_version,
                    "embedding_dimensions": int(embedding_dimensions),
                    "last_error": None,
                    "updated_at": now,
                },
                "$inc": {"version": 1},
            },
            return_document=ReturnDocument.AFTER,
        )
        if doc is None:
            raise DocumentStateConflictError(
                "Document could not transition to INDEXED from non-PENDING state."
            )
        return self._to_record(doc)

    async def mark_failed(
        self,
        document_id: str,
        *,
        last_error: str,
        chunk_count: int = 0,
        requires_reindex: bool = True,
        expected_version: int | None = None,
    ) -> DocumentRecord | None:
        """Fail closed by marking document FAILED and unverified."""
        oid = _parse_object_id(document_id)
        if oid is None:
            return None
        now = utc_now_ms()
        query: dict[str, Any] = {"_id": oid}
        if expected_version is not None:
            query["version"] = int(expected_version)

        doc = await self._documents.find_one_and_update(
            query,
            {
                "$set": {
                    "ingestion_status": IngestionStatus.FAILED.value,
                    "chunk_count": max(0, int(chunk_count)),
                    "metadata_sync_verified": False,
                    "requires_reindex": bool(requires_reindex),
                    "last_error": last_error[:500],
                    "updated_at": now,
                },
                "$inc": {"version": 1},
            },
            return_document=ReturnDocument.AFTER,
        )
        return self._to_record(doc) if doc is not None else None

    async def restore_and_mark_failed(
        self,
        document_id: str,
        *,
        expected_version: int,
        expected_statuses: tuple[IngestionStatus, ...],
        restored_fields: dict[str, Any],
        last_error: str,
        chunk_count: int,
        requires_reindex: bool = True,
    ) -> tuple[DocumentRecord | None, bool]:
        """Conditionally restore prior metadata and mark FAILED without overwriting newer writes.

        Returns `(updated_record_or_none, cas_matched)`.
        """
        oid = _parse_object_id(document_id)
        if oid is None:
            return None, False
        now = utc_now_ms()
        set_fields = dict(restored_fields)
        set_fields.update(
            {
                "ingestion_status": IngestionStatus.FAILED.value,
                "chunk_count": max(0, int(chunk_count)),
                "metadata_sync_verified": False,
                "requires_reindex": bool(requires_reindex),
                "last_error": last_error[:500],
                "updated_at": now,
            }
        )
        doc = await self._documents.find_one_and_update(
            {
                "_id": oid,
                "version": int(expected_version),
                "ingestion_status": {
                    "$in": [status_item.value for status_item in expected_statuses]
                },
            },
            {
                "$set": set_fields,
                "$inc": {"version": 1},
            },
            return_document=ReturnDocument.AFTER,
        )
        if doc is None:
            return None, False
        return self._to_record(doc), True

    async def set_pending_and_update_fields(
        self,
        document_id: str,
        *,
        updates: dict[str, Any] | None = None,
        reset_chunk_count: bool = False,
        expected_chunk_count: int | None = None,
        expected_version: int | None = None,
    ) -> DocumentRecord:
        """Atomically claim a non-PENDING document into PENDING for mutation/reindex."""
        oid = _parse_object_id(document_id)
        if oid is None:
            raise DocumentNotFoundError("Document not found.")

        now = utc_now_ms()
        set_fields: dict[str, Any] = {
            "ingestion_status": IngestionStatus.PENDING.value,
            "metadata_sync_verified": False,
            "last_error": None,
            "updated_at": now,
        }
        if reset_chunk_count:
            set_fields["chunk_count"] = 0
        if expected_chunk_count is not None:
            set_fields["expected_chunk_count"] = int(expected_chunk_count)
        if updates:
            set_fields.update(updates)

        query: dict[str, Any] = {
            "_id": oid,
            "ingestion_status": {"$ne": IngestionStatus.PENDING.value},
        }
        if expected_version is not None:
            query["version"] = int(expected_version)

        doc = await self._documents.find_one_and_update(
            query,
            {
                "$set": set_fields,
                "$inc": {"version": 1},
            },
            return_document=ReturnDocument.AFTER,
        )
        if doc is None:
            existing = await self.get_by_id(document_id)
            if existing is None:
                raise DocumentNotFoundError("Document not found.")
            raise DocumentStateConflictError(
                "Document has another pending operation or concurrent update in progress."
            )
        return self._to_record(doc)

    async def update_fields_preserving_status(
        self,
        document_id: str,
        *,
        updates: dict[str, Any],
        expected_version: int | None = None,
    ) -> DocumentRecord:
        """Update document metadata while preserving current non-PENDING status."""
        oid = _parse_object_id(document_id)
        if oid is None:
            raise DocumentNotFoundError("Document not found.")
        now = utc_now_ms()
        set_fields = dict(updates)
        set_fields["updated_at"] = now

        query: dict[str, Any] = {
            "_id": oid,
            "ingestion_status": {"$ne": IngestionStatus.PENDING.value},
        }
        if expected_version is not None:
            query["version"] = int(expected_version)

        doc = await self._documents.find_one_and_update(
            query,
            {
                "$set": set_fields,
                "$inc": {"version": 1},
            },
            return_document=ReturnDocument.AFTER,
        )
        if doc is None:
            existing = await self.get_by_id(document_id)
            if existing is None:
                raise DocumentNotFoundError("Document not found.")
            raise DocumentStateConflictError(
                "Document cannot be modified while ingestion is PENDING or concurrently updated."
            )
        return self._to_record(doc)

    async def complete_metadata_sync(
        self,
        document_id: str,
        *,
        verified_chunk_count: int,
        expected_version: int | None = None,
    ) -> DocumentRecord:
        """Transition a PENDING document back to INDEXED after verified chunk sync."""
        oid = _parse_object_id(document_id)
        if oid is None:
            raise DocumentNotFoundError("Document not found.")
        now = utc_now_ms()
        query: dict[str, Any] = {
            "_id": oid,
            "ingestion_status": IngestionStatus.PENDING.value,
        }
        if expected_version is not None:
            query["version"] = int(expected_version)

        doc = await self._documents.find_one_and_update(
            query,
            {
                "$set": {
                    "ingestion_status": IngestionStatus.INDEXED.value,
                    "chunk_count": int(verified_chunk_count),
                    "expected_chunk_count": int(verified_chunk_count),
                    "metadata_sync_verified": True,
                    "requires_reindex": False,
                    "last_error": None,
                    "updated_at": now,
                },
                "$inc": {"version": 1},
            },
            return_document=ReturnDocument.AFTER,
        )
        if doc is None:
            raise DocumentStateConflictError(
                "Document failed to finalize metadata synchronization."
            )
        return self._to_record(doc)

    async def list_chunks_by_document_id(
        self,
        document_id: str,
        *,
        limit: int = 50,
        skip: int = 0,
    ) -> tuple[list[DocumentChunkResponse], int]:
        """List stored document chunks ordered by chunk_index, excluding raw embeddings."""
        bounded_limit = max(1, min(limit, 200))
        bounded_skip = max(0, min(skip, 10000))
        query = {"document_id": document_id}
        total = int(await self._chunks.count_documents(query))
        cursor = (
            self._chunks.find(query, _CHUNK_INSPECTION_PROJECTION)
            .sort([("chunk_index", ASCENDING)])
            .skip(bounded_skip)
            .limit(bounded_limit)
        )
        docs = await cursor.to_list(length=bounded_limit)
        items: list[DocumentChunkResponse] = []
        for doc in docs:
            try:
                created_at = doc.get("created_at")
                items.append(
                    DocumentChunkResponse(
                        id=str(doc["_id"]),
                        document_id=str(doc["document_id"]),
                        chunk_index=int(doc["chunk_index"]),
                        content=str(doc["content"]),
                        visibility_scope=VisibilityScope(doc["visibility_scope"]),
                        epistemic_tier=EpistemicTier(doc["epistemic_tier"]),
                        verification_status=VerificationStatus(
                            doc["verification_status"]
                        ),
                        embedding_model=str(doc["embedding_model"]),
                        embedding_model_version=str(doc["embedding_model_version"]),
                        embedding_dimensions=int(doc["embedding_dimensions"]),
                        token_count=int(doc.get("token_count", 0)),
                        document_title=str(doc.get("document_title", "")),
                        source_origin=str(doc.get("source_origin", "")),
                        created_at=(
                            _ensure_utc(created_at) if created_at is not None else None
                        ),
                    )
                )
            except (KeyError, TypeError, ValueError, ValidationError) as exc:
                raise InvalidDocumentRecordError(
                    "Stored document chunk inspection record failed validation."
                ) from exc
        return items, total

    async def delete_document_record(self, document_id: str) -> bool:
        """Delete a document metadata row by ID after chunk deletion succeeds."""
        oid = _parse_object_id(document_id)
        if oid is None:
            return False
        res = await self._documents.delete_one({"_id": oid})
        return int(res.deleted_count) > 0

    async def find_eligible_documents_for_retrieval(
        self,
        allowed_scopes: Iterable[VisibilityScope],
    ) -> dict[str, DocumentRecord]:
        """Return metadata for INDEXED, verified documents strictly within `allowed_scopes`.

        Never fetches `document_contents`. Fail-closed on empty `allowed_scopes` and
        excludes FAILED, PENDING, unverified-sync, and re-index-required documents.
        """
        scope_values = sorted({scope.value for scope in allowed_scopes})
        if not scope_values:
            return {}

        query: dict[str, Any] = {
            "visibility_scope": {"$in": scope_values},
            "ingestion_status": IngestionStatus.INDEXED.value,
            "metadata_sync_verified": True,
            "requires_reindex": {"$ne": True},
        }
        cursor = self._documents.find(query)
        docs = await cursor.to_list(length=5000)
        eligible: dict[str, DocumentRecord] = {}
        for doc in docs:
            try:
                record = self._to_record(doc)
            except InvalidDocumentRecordError:
                continue
            if (
                record.ingestion_status == IngestionStatus.INDEXED
                and record.metadata_sync_verified
                and not record.requires_reindex
            ):
                eligible[record.id] = record
        return eligible
