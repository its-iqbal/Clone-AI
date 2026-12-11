"""Read-only HTTP router for authorized audit log inspection."""

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pymongo.asynchronous.database import AsyncDatabase

from app.core.database import get_database
from app.modules.audit.models import AuditLogListResponse
from app.modules.audit.service import AuditService
from app.modules.auth.models import AuthenticatedUser
from app.modules.permissions.dependencies import require_audit_read_access

audit_router = APIRouter(prefix="/audit", tags=["audit"])


def get_audit_service(
    db: AsyncDatabase[dict[str, Any]] = Depends(get_database),
) -> AuditService:
    """FastAPI dependency returning append-only AuditService."""
    return AuditService(db)


@audit_router.get("/logs", response_model=AuditLogListResponse)
async def read_audit_logs(
    limit: int = Query(default=50, ge=1, le=200),
    skip: int = Query(default=0, ge=0, le=10000),
    action: str | None = Query(
        default=None, min_length=1, max_length=64, pattern=r"^[A-Z0-9_]+$"
    ),
    outcome: Literal["SUCCESS", "DENIED", "ERROR"] | None = Query(default=None),
    resource_type: str | None = Query(
        default=None, min_length=1, max_length=64, pattern=r"^[a-z0-9_-]+$"
    ),
    current_user: AuthenticatedUser = Depends(require_audit_read_access),
    audit_service: AuditService = Depends(get_audit_service),
) -> AuditLogListResponse:
    """Return audit logs (OWNER receives full records; REVIEWER receives sanitized)."""
    items, total = await audit_service.query_events_for_user(
        current_user,
        limit=limit,
        skip=skip,
        action=action,
        outcome=outcome,
        resource_type=resource_type,
    )
    return AuditLogListResponse(
        items=items,
        total=total,
        limit=limit,
        skip=skip,
    )
