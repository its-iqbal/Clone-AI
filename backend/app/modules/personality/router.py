"""Authenticated HTTP endpoints for IQBAL AI Personality Engine."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from pymongo.asynchronous.database import AsyncDatabase

from app.core.database import get_database
from app.core.logging import correlation_id_ctx
from app.modules.audit.service import AuditService
from app.modules.auth.dependencies import get_current_user
from app.modules.auth.models import AuthenticatedUser
from app.modules.permissions.dependencies import require_roles
from app.modules.permissions.models import Role
from app.modules.permissions.service import AuthorizationError
from app.modules.personality.models import (
    ActivePersonalityResponse,
    CreatePersonalityVersionRequest,
    PersonalityProfileResponse,
    PersonalityVersionListResponse,
)
from app.modules.personality.repository import (
    InvalidPersonalityRecordError,
    PersonalityRepository,
)
from app.modules.personality.service import (
    PersonalityAuditError,
    PersonalityConcurrencyError,
    PersonalityOperationGuard,
    PersonalityService,
    PersonalityStateError,
    PersonalityVersionNotFoundError,
)

personality_router = APIRouter(prefix="/personality", tags=["personality"])


def get_personality_repository(
    db: AsyncDatabase[dict[str, Any]] = Depends(get_database),
) -> PersonalityRepository:
    """FastAPI dependency returning PersonalityRepository."""
    return PersonalityRepository(db)


def get_audit_service(
    db: AsyncDatabase[dict[str, Any]] = Depends(get_database),
) -> AuditService:
    """FastAPI dependency returning append-only AuditService."""
    return AuditService(db)


def get_personality_operation_guard(request: Request) -> PersonalityOperationGuard:
    """Return app-scoped personality mutation concurrency guard."""
    guard = getattr(request.app.state, "personality_operation_guard", None)
    if guard is None:
        guard = PersonalityOperationGuard()
        request.app.state.personality_operation_guard = guard
    return guard


def get_personality_service(
    repository: PersonalityRepository = Depends(get_personality_repository),
    audit_service: AuditService = Depends(get_audit_service),
    operation_guard: PersonalityOperationGuard = Depends(
        get_personality_operation_guard
    ),
) -> PersonalityService:
    """FastAPI dependency constructing PersonalityService."""
    return PersonalityService(
        repository=repository,
        audit_service=audit_service,
        operation_guard=operation_guard,
    )


@personality_router.get("/active", response_model=ActivePersonalityResponse)
async def get_active_personality(
    current_user: AuthenticatedUser = Depends(get_current_user),
    service: PersonalityService = Depends(get_personality_service),
) -> ActivePersonalityResponse:
    """Return the active personality profile tailored to the caller's role."""
    try:
        profile = await service.get_active_profile()
    except (PersonalityStateError, InvalidPersonalityRecordError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Active personality profile is temporarily unavailable.",
        ) from exc
    return ActivePersonalityResponse.from_record(profile, viewer=current_user)


@personality_router.get("/versions", response_model=PersonalityVersionListResponse)
async def list_personality_versions(
    limit: int = Query(default=50, ge=1, le=200),
    skip: int = Query(default=0, ge=0, le=10000),
    owner: AuthenticatedUser = Depends(require_roles(Role.OWNER)),
    service: PersonalityService = Depends(get_personality_service),
) -> PersonalityVersionListResponse:
    """List immutable personality profile versions (OWNER only)."""
    try:
        records, total, active_version = await service.list_versions(
            owner, skip=skip, limit=limit
        )
    except AuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    except (PersonalityStateError, InvalidPersonalityRecordError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Personality version history is temporarily unavailable.",
        ) from exc

    return PersonalityVersionListResponse(
        items=[PersonalityProfileResponse.from_record(r) for r in records],
        total=total,
        limit=limit,
        skip=skip,
        active_version=active_version,
    )


@personality_router.post(
    "/versions",
    response_model=PersonalityProfileResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_personality_version(
    payload: CreatePersonalityVersionRequest,
    owner: AuthenticatedUser = Depends(require_roles(Role.OWNER)),
    service: PersonalityService = Depends(get_personality_service),
) -> PersonalityProfileResponse:
    """Create a new immutable personality profile version (OWNER only)."""
    correlation_id = correlation_id_ctx.get("-")
    try:
        record = await service.create_version(
            owner,
            payload,
            correlation_id=correlation_id,
        )
    except AuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    except PersonalityConcurrencyError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except (
        PersonalityAuditError,
        PersonalityStateError,
        InvalidPersonalityRecordError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to persist personality version safely.",
        ) from exc

    return PersonalityProfileResponse.from_record(record)


@personality_router.post(
    "/versions/{version}/activate",
    response_model=PersonalityProfileResponse,
)
async def activate_personality_version(
    version: int = Path(..., ge=1, le=1_000_000),
    owner: AuthenticatedUser = Depends(require_roles(Role.OWNER)),
    service: PersonalityService = Depends(get_personality_service),
) -> PersonalityProfileResponse:
    """Activate an existing immutable personality profile version (OWNER only)."""
    correlation_id = correlation_id_ctx.get("-")
    try:
        record = await service.activate_version(
            owner,
            version,
            correlation_id=correlation_id,
        )
    except AuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    except PersonalityVersionNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except PersonalityConcurrencyError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except (
        PersonalityAuditError,
        PersonalityStateError,
        InvalidPersonalityRecordError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to activate personality version safely.",
        ) from exc

    return PersonalityProfileResponse.from_record(record)
