"""Append-only audit log service (insert and find only)."""

from typing import Any

from pymongo.asynchronous.database import AsyncDatabase

from app.modules.audit.models import AuditEventCreate, AuditLogRecord


class AuditService:
    """Provides append-only write and read access to `audit_logs`.

    By design, this service never exposes update or delete operations,
    matching the collection-scoped MongoDB role (`insert` and `find` only).
    """

    COLLECTION_NAME = "audit_logs"

    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._collection = db[self.COLLECTION_NAME]

    async def record_event(self, event: AuditEventCreate) -> str:
        """Insert a single immutable audit event and return its string ID."""
        payload = event.model_dump()
        result = await self._collection.insert_one(payload)
        return str(result.inserted_id)

    async def list_events(self, limit: int = 50) -> list[AuditLogRecord]:
        """Return recent audit events ordered newest-first."""
        bounded_limit = max(1, min(limit, 200))
        cursor = self._collection.find().sort("timestamp", -1).limit(bounded_limit)
        docs = await cursor.to_list(length=bounded_limit)
        records: list[AuditLogRecord] = []
        for doc in docs:
            doc_id = str(doc.pop("_id"))
            records.append(AuditLogRecord(id=doc_id, **doc))
        return records
