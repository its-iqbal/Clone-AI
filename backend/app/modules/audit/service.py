"""Append-only audit log service (insert and find only) with RBAC sanitization."""

from typing import Any

from pymongo.asynchronous.database import AsyncDatabase

from app.modules.audit.models import AuditEventCreate, AuditLogRecord
from app.modules.auth.models import AuthenticatedUser
from app.modules.permissions.models import Role
from app.modules.permissions.service import AuthorizationError, has_role

REVIEWER_SAFE_METADATA_KEYS: frozenset[str] = frozenset(
    {
        "bootstrap_method",
        "reason",
        "channel",
        "outcome_code",
        "event_category",
        "assigned_role",
        "previous_role",
        "new_role",
        "is_active",
        "updated_fields",
    }
)

SENSITIVE_RESOURCE_TYPES: frozenset[str] = frozenset(
    {
        "conversation",
        "message",
        "document",
        "memory",
        "user",
        "attachment",
    }
)


def sanitize_audit_record_for_reviewer(record: AuditLogRecord) -> AuditLogRecord:
    """Strip personal identifiers and private/confidential metadata for REVIEWER."""
    raw_scope = str(record.metadata.get("visibility_scope", "")).upper()
    is_sensitive_resource = (
        record.resource_type.lower() in SENSITIVE_RESOURCE_TYPES
        or raw_scope in {"PRIVATE", "CONFIDENTIAL"}
    )

    safe_metadata: dict[str, Any] = {}
    for key in REVIEWER_SAFE_METADATA_KEYS:
        if key in record.metadata:
            val = record.metadata[key]
            if isinstance(val, (str, int, float, bool)):
                safe_metadata[key] = val
            elif isinstance(val, list) and all(isinstance(item, str) for item in val):
                safe_metadata[key] = list(val)

    if raw_scope in {"PRIVATE", "CONFIDENTIAL"}:
        safe_metadata["scope_classification"] = "RESTRICTED"

    return AuditLogRecord(
        id=record.id,
        correlation_id=record.correlation_id,
        actor_user_id="[REDACTED]" if record.actor_user_id else None,
        actor_role=record.actor_role,
        action=record.action,
        resource_type=record.resource_type,
        resource_id=(
            "[REDACTED]"
            if (record.resource_id and is_sensitive_resource)
            else record.resource_id
        ),
        outcome=record.outcome,
        ip_address=None,
        metadata=safe_metadata,
        timestamp=record.timestamp,
    )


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

    async def list_events_for_user(
        self,
        current_user: AuthenticatedUser | None,
        limit: int = 50,
    ) -> list[AuditLogRecord]:
        """Return audit events gated by server-side role (OWNER full, REVIEWER sanitized)."""
        if not has_role(current_user, (Role.OWNER, Role.REVIEWER)):
            raise AuthorizationError("Insufficient permissions to view audit logs.")
        assert current_user is not None

        events = await self.list_events(limit=limit)
        if current_user.role == Role.OWNER:
            return events
        return [sanitize_audit_record_for_reviewer(event) for event in events]

    async def query_events_for_user(
        self,
        current_user: AuthenticatedUser | None,
        *,
        limit: int = 50,
        skip: int = 0,
        action: str | None = None,
        outcome: str | None = None,
        resource_type: str | None = None,
    ) -> tuple[list[AuditLogRecord], int]:
        """Return paginated, filtered audit events gated by server-side role."""
        if not has_role(current_user, (Role.OWNER, Role.REVIEWER)):
            raise AuthorizationError("Insufficient permissions to view audit logs.")
        assert current_user is not None

        query: dict[str, Any] = {}
        if action is not None:
            query["action"] = action
        if outcome is not None:
            query["outcome"] = outcome
        if resource_type is not None:
            query["resource_type"] = resource_type

        bounded_limit = max(1, min(limit, 200))
        bounded_skip = max(0, min(skip, 10000))

        total = await self._collection.count_documents(query)
        cursor = (
            self._collection.find(query)
            .sort("timestamp", -1)
            .skip(bounded_skip)
            .limit(bounded_limit)
        )
        docs = await cursor.to_list(length=bounded_limit)
        records: list[AuditLogRecord] = []
        for doc in docs:
            doc_id = str(doc.pop("_id"))
            record = AuditLogRecord(id=doc_id, **doc)
            if current_user.role == Role.REVIEWER:
                record = sanitize_audit_record_for_reviewer(record)
            records.append(record)
        return (records, total)
