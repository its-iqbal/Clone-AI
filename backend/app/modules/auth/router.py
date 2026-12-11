"""Authentication and OWNER-only user management HTTP routers."""

import asyncio
import logging
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pymongo.asynchronous.database import AsyncDatabase

from app.core.database import get_database
from app.core.logging import correlation_id_ctx
from app.modules.audit.models import AuditEventCreate
from app.modules.audit.service import AuditService
from app.modules.auth.dependencies import (
    get_current_user,
    get_firebase_verifier,
    get_user_repository,
)
from app.modules.auth.firebase import (
    FirebaseAccountNotFoundError,
    FirebaseAuthVerifier,
)
from app.modules.auth.models import (
    AuthenticatedUser,
    ProvisionUserRequest,
    UpdateUserProfileRequest,
    UpdateUserRoleRequest,
    UpdateUserStatusRequest,
    UserCreate,
    UserListResponse,
    UserProfileResponse,
    UserRecord,
)
from app.modules.auth.repository import (
    ConcurrentModificationError,
    UserAlreadyExistsError,
    UserRepository,
)
from app.modules.permissions.dependencies import require_roles
from app.modules.permissions.models import Role, resolve_scopes_for_role

logger = logging.getLogger(__name__)

auth_router = APIRouter(prefix="/auth", tags=["auth"])
users_router = APIRouter(prefix="/users", tags=["users"])


def get_audit_service(
    db: AsyncDatabase[dict[str, Any]] = Depends(get_database),
) -> AuditService:
    """FastAPI dependency returning append-only AuditService."""
    return AuditService(db)


def _record_to_profile(record: UserRecord) -> UserProfileResponse:
    """Convert a MongoDB UserRecord into a safe HTTP profile (omits firebase_uid)."""
    return UserProfileResponse(
        id=record.id,
        email=record.email,
        display_name=record.display_name,
        role=record.role,
        allowed_scopes=list(resolve_scopes_for_role(record.role)),
        can_access_cloned_voice=record.can_access_cloned_voice,
        can_access_avatar=record.can_access_avatar,
        is_active=record.is_active,
        created_at=record.created_at,
        last_login_at=record.last_login_at,
    )


async def _record_refusal_audit(
    *,
    audit_service: AuditService,
    correlation_id: str,
    actor_user_id: str,
    actor_role: str,
    action: str,
    reason: str,
    resource_id: str | None = None,
    outcome: Literal["DENIED", "ERROR"] = "DENIED",
) -> None:
    """Best-effort refusal audit write (never suppresses the refusal response)."""
    try:
        await audit_service.record_event(
            AuditEventCreate(
                correlation_id=correlation_id,
                actor_user_id=actor_user_id,
                actor_role=actor_role,
                action=action,
                resource_type="user",
                resource_id=resource_id,
                outcome=outcome,
                metadata={"reason": reason},
            )
        )
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "Failed to record refusal audit (%s/%s): %s",
            action,
            reason,
            type(exc).__name__,
        )


@auth_router.get("/me", response_model=UserProfileResponse)
async def read_current_user_profile(
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> UserProfileResponse:
    """Return the authenticated user's safe profile and server-derived scopes.

    Deliberately does NOT emit an AUTH_LOGIN audit event on profile reads.
    """
    return UserProfileResponse(
        id=current_user.id,
        email=current_user.email,
        display_name=current_user.display_name,
        role=current_user.role,
        allowed_scopes=list(resolve_scopes_for_role(current_user.role)),
        can_access_cloned_voice=current_user.can_access_cloned_voice,
        can_access_avatar=current_user.can_access_avatar,
        is_active=True,
    )


@users_router.get("", response_model=UserListResponse)
async def list_users(
    limit: int = Query(default=50, ge=1, le=200),
    skip: int = Query(default=0, ge=0, le=10000),
    _owner: AuthenticatedUser = Depends(require_roles(Role.OWNER)),
    user_repo: UserRepository = Depends(get_user_repository),
) -> UserListResponse:
    """List provisioned users (OWNER only)."""
    records, total = await user_repo.list_users(skip=skip, limit=limit)
    return UserListResponse(
        items=[_record_to_profile(record) for record in records],
        total=total,
        limit=limit,
        skip=skip,
    )


@users_router.get("/{user_id}", response_model=UserProfileResponse)
async def get_user_profile(
    user_id: str,
    _owner: AuthenticatedUser = Depends(require_roles(Role.OWNER)),
    user_repo: UserRepository = Depends(get_user_repository),
) -> UserProfileResponse:
    """Fetch a single provisioned user's safe profile (OWNER only)."""
    record = await user_repo.find_by_id(user_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found.",
        )
    return _record_to_profile(record)


@users_router.post(
    "",
    response_model=UserProfileResponse,
    status_code=status.HTTP_201_CREATED,
)
async def provision_user(
    payload: ProvisionUserRequest,
    owner: AuthenticatedUser = Depends(require_roles(Role.OWNER)),
    user_repo: UserRepository = Depends(get_user_repository),
    audit_service: AuditService = Depends(get_audit_service),
    verifier: FirebaseAuthVerifier = Depends(get_firebase_verifier),
) -> UserProfileResponse:
    """Provision a TRUSTED, GUEST, or REVIEWER user (OWNER only).

    Verifies the target Firebase account exists, is enabled, and matches the
    supplied email. Rolls back the inserted user if required audit fails.
    """
    cid = correlation_id_ctx.get("-")
    if payload.role == Role.OWNER:
        await _record_refusal_audit(
            audit_service=audit_service,
            correlation_id=cid,
            actor_user_id=owner.id,
            actor_role=owner.role.value,
            action="USER_PROVISION",
            reason="owner_creation_prohibited",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Creating an OWNER via API is prohibited.",
        )

    try:
        fb_user = await asyncio.to_thread(verifier.get_user_by_uid, payload.firebase_uid)
    except FirebaseAccountNotFoundError:
        await _record_refusal_audit(
            audit_service=audit_service,
            correlation_id=cid,
            actor_user_id=owner.id,
            actor_role=owner.role.value,
            action="USER_PROVISION",
            reason="firebase_account_not_found",
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Configured Firebase account does not exist.",
        ) from None
    except ValueError:
        await _record_refusal_audit(
            audit_service=audit_service,
            correlation_id=cid,
            actor_user_id=owner.id,
            actor_role=owner.role.value,
            action="USER_PROVISION",
            reason="firebase_account_invalid",
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Firebase account is missing required identity attributes.",
        ) from None
    except RuntimeError:
        await _record_refusal_audit(
            audit_service=audit_service,
            correlation_id=cid,
            actor_user_id=owner.id,
            actor_role=owner.role.value,
            action="USER_PROVISION",
            reason="firebase_verification_unavailable",
            outcome="ERROR",
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to verify Firebase account at this time.",
        ) from None

    if fb_user.disabled:
        await _record_refusal_audit(
            audit_service=audit_service,
            correlation_id=cid,
            actor_user_id=owner.id,
            actor_role=owner.role.value,
            action="USER_PROVISION",
            reason="firebase_account_disabled",
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Disabled Firebase accounts cannot be provisioned.",
        )

    if fb_user.email.lower().strip() != payload.email.lower().strip():
        await _record_refusal_audit(
            audit_service=audit_service,
            correlation_id=cid,
            actor_user_id=owner.id,
            actor_role=owner.role.value,
            action="USER_PROVISION",
            reason="firebase_email_mismatch",
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email does not match the verified Firebase account.",
        )

    try:
        created = await user_repo.create_user(
            UserCreate(
                firebase_uid=fb_user.uid,
                email=fb_user.email,
                display_name=payload.display_name,
                role=payload.role,
                allowed_scopes=resolve_scopes_for_role(payload.role),
                can_access_cloned_voice=payload.can_access_cloned_voice,
                can_access_avatar=payload.can_access_avatar,
                is_active=payload.is_active,
            )
        )
    except UserAlreadyExistsError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this identity already exists.",
        ) from None

    try:
        await audit_service.record_event(
            AuditEventCreate(
                correlation_id=cid,
                actor_user_id=owner.id,
                actor_role=owner.role.value,
                action="USER_PROVISION",
                resource_type="user",
                resource_id=created.id,
                outcome="SUCCESS",
                metadata={"assigned_role": created.role.value},
            )
        )
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "USER_PROVISION audit failed; rolling back user creation: %s",
            type(exc).__name__,
        )
        try:
            await user_repo.delete_non_owner_for_rollback(created.id)
        except Exception as rb_exc:  # noqa: BLE001
            logger.critical(
                "USER_PROVISION rollback failed after audit error: %s",
                type(rb_exc).__name__,
            )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Operation aborted because required audit logging failed.",
        ) from None

    return _record_to_profile(created)


@users_router.patch("/{user_id}", response_model=UserProfileResponse)
async def update_user_profile(
    user_id: str,
    payload: UpdateUserProfileRequest,
    owner: AuthenticatedUser = Depends(require_roles(Role.OWNER)),
    user_repo: UserRepository = Depends(get_user_repository),
    audit_service: AuditService = Depends(get_audit_service),
) -> UserProfileResponse:
    """Update permitted non-role user profile attributes (OWNER only)."""
    cid = correlation_id_ctx.get("-")
    updated_fields = sorted(payload.model_fields_set)
    if not updated_fields:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one updatable field must be provided.",
        )

    target = await user_repo.find_by_id(user_id)
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found.",
        )

    try:
        updated = await user_repo.update_profile(
            user_id,
            display_name=payload.display_name,
            can_access_cloned_voice=payload.can_access_cloned_voice,
            can_access_avatar=payload.can_access_avatar,
            expected_updated_at=target.updated_at,
        )
    except ConcurrentModificationError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User record was modified concurrently; please retry.",
        ) from None

    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found.",
        )

    try:
        await audit_service.record_event(
            AuditEventCreate(
                correlation_id=cid,
                actor_user_id=owner.id,
                actor_role=owner.role.value,
                action="USER_UPDATE",
                resource_type="user",
                resource_id=updated.id,
                outcome="SUCCESS",
                metadata={"updated_fields": updated_fields},
            )
        )
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "USER_UPDATE audit failed; rolling back profile change: %s",
            type(exc).__name__,
        )
        try:
            await user_repo.restore_for_audit_rollback(
                updated.id, previous=target, current_updated_at=updated.updated_at
            )
        except Exception as rb_exc:  # noqa: BLE001
            logger.critical(
                "USER_UPDATE rollback failed after audit error: %s",
                type(rb_exc).__name__,
            )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Operation aborted because required audit logging failed.",
        ) from None

    return _record_to_profile(updated)


@users_router.patch("/{user_id}/status", response_model=UserProfileResponse)
async def update_user_status(
    user_id: str,
    payload: UpdateUserStatusRequest,
    owner: AuthenticatedUser = Depends(require_roles(Role.OWNER)),
    user_repo: UserRepository = Depends(get_user_repository),
    audit_service: AuditService = Depends(get_audit_service),
) -> UserProfileResponse:
    """Activate or deactivate a non-owner user (OWNER only)."""
    cid = correlation_id_ctx.get("-")
    target = await user_repo.find_by_id(user_id)
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found.",
        )

    if target.role == Role.OWNER or target.id == owner.id:
        await _record_refusal_audit(
            audit_service=audit_service,
            correlation_id=cid,
            actor_user_id=owner.id,
            actor_role=owner.role.value,
            action="USER_STATUS_CHANGE",
            resource_id=target.id,
            reason="owner_status_immutable",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="OWNER account status cannot be modified via API.",
        )

    try:
        updated = await user_repo.update_active_status(
            user_id,
            is_active=payload.is_active,
            expected_updated_at=target.updated_at,
        )
    except ConcurrentModificationError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User record was modified concurrently; please retry.",
        ) from None

    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found.",
        )

    try:
        await audit_service.record_event(
            AuditEventCreate(
                correlation_id=cid,
                actor_user_id=owner.id,
                actor_role=owner.role.value,
                action="USER_STATUS_CHANGE",
                resource_type="user",
                resource_id=updated.id,
                outcome="SUCCESS",
                metadata={"is_active": updated.is_active},
            )
        )
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "USER_STATUS_CHANGE audit failed; rolling back status change: %s",
            type(exc).__name__,
        )
        try:
            await user_repo.restore_for_audit_rollback(
                updated.id, previous=target, current_updated_at=updated.updated_at
            )
        except Exception as rb_exc:  # noqa: BLE001
            logger.critical(
                "USER_STATUS_CHANGE rollback failed after audit error: %s",
                type(rb_exc).__name__,
            )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Operation aborted because required audit logging failed.",
        ) from None

    return _record_to_profile(updated)


@users_router.patch("/{user_id}/role", response_model=UserProfileResponse)
async def update_user_role(
    user_id: str,
    payload: UpdateUserRoleRequest,
    owner: AuthenticatedUser = Depends(require_roles(Role.OWNER)),
    user_repo: UserRepository = Depends(get_user_repository),
    audit_service: AuditService = Depends(get_audit_service),
) -> UserProfileResponse:
    """Change a non-owner user's role among TRUSTED, GUEST, and REVIEWER (OWNER only)."""
    cid = correlation_id_ctx.get("-")
    if payload.role == Role.OWNER:
        await _record_refusal_audit(
            audit_service=audit_service,
            correlation_id=cid,
            actor_user_id=owner.id,
            actor_role=owner.role.value,
            action="ROLE_CHANGE",
            resource_id=user_id,
            reason="owner_promotion_prohibited",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Promoting a user to OWNER via API is prohibited.",
        )

    target = await user_repo.find_by_id(user_id)
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found.",
        )

    if target.role == Role.OWNER or target.id == owner.id:
        await _record_refusal_audit(
            audit_service=audit_service,
            correlation_id=cid,
            actor_user_id=owner.id,
            actor_role=owner.role.value,
            action="ROLE_CHANGE",
            resource_id=target.id,
            reason="owner_role_immutable",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="OWNER role cannot be modified via API.",
        )

    try:
        updated = await user_repo.update_role(
            user_id,
            new_role=payload.role,
            expected_updated_at=target.updated_at,
        )
    except ConcurrentModificationError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User record was modified concurrently; please retry.",
        ) from None

    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found.",
        )

    try:
        await audit_service.record_event(
            AuditEventCreate(
                correlation_id=cid,
                actor_user_id=owner.id,
                actor_role=owner.role.value,
                action="ROLE_CHANGE",
                resource_type="user",
                resource_id=updated.id,
                outcome="SUCCESS",
                metadata={
                    "previous_role": target.role.value,
                    "new_role": updated.role.value,
                },
            )
        )
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "ROLE_CHANGE audit failed; rolling back role change: %s",
            type(exc).__name__,
        )
        try:
            await user_repo.restore_for_audit_rollback(
                updated.id, previous=target, current_updated_at=updated.updated_at
            )
        except Exception as rb_exc:  # noqa: BLE001
            logger.critical(
                "ROLE_CHANGE rollback failed after audit error: %s",
                type(rb_exc).__name__,
            )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Operation aborted because required audit logging failed.",
        ) from None

    return _record_to_profile(updated)
