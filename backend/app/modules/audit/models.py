"""Pydantic models for append-only security and operational audit logs."""

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


class AuditEventCreate(BaseModel):
    """Input payload for recording an immutable audit event."""

    correlation_id: str
    actor_user_id: str | None = None
    actor_role: str = "SYSTEM"
    action: str
    resource_type: str
    resource_id: str | None = None
    outcome: Literal["SUCCESS", "DENIED", "ERROR"] = "SUCCESS"
    ip_address: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AuditLogRecord(AuditEventCreate):
    """Serialized audit log document returned to authorized viewers."""

    id: str


class AuditLogListResponse(BaseModel):
    """Paginated audit log query response."""

    items: list[AuditLogRecord]
    total: int
    limit: int
    skip: int
