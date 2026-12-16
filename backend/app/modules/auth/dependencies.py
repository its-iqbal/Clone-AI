"""Request-level Firebase authentication and server-side user loading.

This module extracts and verifies a Firebase Bearer token, loads the
provisioned MongoDB user record, rejects unknown or inactive accounts, and
returns an immutable `AuthenticatedUser` with role-derived scopes.
"""

import asyncio
import logging
from typing import Any

from fastapi import Depends, Header, HTTPException, Request, status
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import PyMongoError

from app.core.config import Settings, get_settings
from app.core.database import get_database
from app.modules.auth.firebase import AuthenticationError, FirebaseAuthVerifier
from app.modules.auth.models import AuthenticatedUser
from app.modules.auth.repository import InvalidUserRecordError, UserRepository
from app.modules.permissions.models import resolve_scopes_for_role

logger = logging.getLogger(__name__)

_BEARER_HEADERS = {"WWW-Authenticate": "Bearer"}


def extract_bearer_token(authorization: str | None) -> str:
    """Extract a Bearer token from an Authorization header or raise 401."""
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
            headers=_BEARER_HEADERS,
        )

    parts = authorization.strip().split()
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1]:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication header format.",
            headers=_BEARER_HEADERS,
        )
    return parts[1]


def get_firebase_verifier(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> FirebaseAuthVerifier:
    """FastAPI dependency returning an app-scoped FirebaseAuthVerifier for active settings."""
    cache_key = (
        settings.APP_ENV,
        settings.FIREBASE_PROJECT_ID.strip(),
        settings.FIREBASE_AUTH_EMULATOR_HOST.strip(),
    )
    cached_key = getattr(request.app.state, "firebase_verifier_key", None)
    cached_verifier = getattr(request.app.state, "firebase_verifier", None)
    if cached_verifier is not None and cached_key == cache_key:
        return cached_verifier
    verifier = FirebaseAuthVerifier(settings)
    request.app.state.firebase_verifier = verifier
    request.app.state.firebase_verifier_key = cache_key
    return verifier


def get_user_repository(
    db: AsyncDatabase[dict[str, Any]] = Depends(get_database),
) -> UserRepository:
    """FastAPI dependency returning a UserRepository bound to MongoDB."""
    return UserRepository(db)


async def authenticate_request(
    *,
    authorization: str | None,
    verifier: FirebaseAuthVerifier,
    user_repo: UserRepository,
) -> AuthenticatedUser:
    """Verify Firebase Bearer token and load the provisioned MongoDB user.

    Security invariants:
    - Never auto-provisions missing users (invitation-only policy -> 403).
    - Rejects inactive/disabled application users (-> 403).
    - Ignores client-supplied roles/scopes and token custom claims.
    - Always derives `allowed_scopes` from the server-side MongoDB `role`.
    - Fails closed on verification, database, or record-integrity errors.
    """
    token = extract_bearer_token(authorization)

    try:
        verified = await asyncio.to_thread(verifier.verify_id_token, token)
    except AuthenticationError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication credentials.",
            headers=_BEARER_HEADERS,
        ) from None
    except Exception as exc:  # noqa: BLE001 — fail closed on unexpected verifier error
        logger.error("Unexpected token verification failure: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication could not be verified.",
            headers=_BEARER_HEADERS,
        ) from None

    try:
        user = await user_repo.find_by_firebase_uid(verified.uid)
    except InvalidUserRecordError:
        logger.error("Rejected authentication due to malformed user record.")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied.",
        ) from None
    except PyMongoError as exc:
        logger.error("User lookup failed due to database error: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service is temporarily unavailable.",
        ) from None

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is not provisioned for this application.",
        )

    if user.is_active is not True:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is inactive or disabled.",
        )

    effective_scopes = tuple(resolve_scopes_for_role(user.role))
    return AuthenticatedUser(
        id=user.id,
        firebase_uid=user.firebase_uid,
        email=user.email,
        display_name=user.display_name,
        role=user.role,
        allowed_scopes=effective_scopes,
        can_access_cloned_voice=user.can_access_cloned_voice,
        can_access_avatar=user.can_access_avatar,
    )


async def get_current_user(
    authorization: str | None = Header(default=None, alias="Authorization"),
    verifier: FirebaseAuthVerifier = Depends(get_firebase_verifier),
    user_repo: UserRepository = Depends(get_user_repository),
) -> AuthenticatedUser:
    """FastAPI dependency returning the authenticated, provisioned user."""
    return await authenticate_request(
        authorization=authorization,
        verifier=verifier,
        user_repo=user_repo,
    )
