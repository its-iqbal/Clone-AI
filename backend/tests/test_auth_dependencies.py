"""Tests for Phase 1.4.2 request-level authentication (`get_current_user`)."""

from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from bson import ObjectId
from fastapi import Depends
from pymongo.errors import PyMongoError

from app.core.config import Settings
from app.main import create_app
from app.modules.auth.dependencies import (
    get_current_user,
    get_firebase_verifier,
    get_user_repository,
)
from app.modules.auth.firebase import AuthenticationError, FirebaseAuthVerifier
from app.modules.auth.models import AuthenticatedUser, VerifiedFirebaseToken
from app.modules.auth.repository import UserRepository
from app.modules.permissions.models import Role, VisibilityScope


def _build_test_app(
    *,
    verifier: FirebaseAuthVerifier,
    user_repo: UserRepository,
):
    """Build a test FastAPI app with a route protected by `get_current_user`."""
    settings = Settings(
        APP_ENV="development",
        FIREBASE_PROJECT_ID="iqbal-ai-test",
        FIREBASE_AUTH_EMULATOR_HOST="",
    )
    app = create_app(settings_override=settings)
    app.dependency_overrides[get_firebase_verifier] = lambda: verifier
    app.dependency_overrides[get_user_repository] = lambda: user_repo

    @app.get("/api/v1/test-protected")
    async def protected_route(
        current_user: AuthenticatedUser = Depends(get_current_user),
    ) -> dict[str, object]:
        return {
            "id": current_user.id,
            "role": current_user.role.value,
            "allowed_scopes": [s.value for s in current_user.allowed_scopes],
        }

    return app


async def test_missing_and_malformed_bearer_headers_return_401() -> None:
    """Requests without valid Bearer header fail closed with 401."""
    verifier = MagicMock(spec=FirebaseAuthVerifier)
    user_repo = MagicMock(spec=UserRepository)
    app = _build_test_app(verifier=verifier, user_repo=user_repo)

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        for headers in [
            {},
            {"Authorization": "Basic abc123"},
            {"Authorization": "Bearer"},
            {"Authorization": "Bearer token extra"},
        ]:
            resp = await client.get("/api/v1/test-protected", headers=headers)
            assert resp.status_code == 401
            assert resp.headers.get("WWW-Authenticate") == "Bearer"


async def test_invalid_expired_or_revoked_token_returns_401() -> None:
    """Failed Firebase token verification returns 401 without leaking details."""
    verifier = MagicMock(spec=FirebaseAuthVerifier)
    verifier.verify_id_token = MagicMock(
        side_effect=AuthenticationError("secret-internal-jwt-details")
    )
    user_repo = MagicMock(spec=UserRepository)
    app = _build_test_app(verifier=verifier, user_repo=user_repo)

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.get(
            "/api/v1/test-protected",
            headers={"Authorization": "Bearer forged.jwt.token"},
        )

    assert resp.status_code == 401
    assert "secret-internal-jwt-details" not in resp.text


async def test_unprovisioned_user_returns_403_and_does_not_auto_create() -> None:
    """Valid Firebase token without MongoDB user record receives 403 Forbidden."""
    verifier = MagicMock(spec=FirebaseAuthVerifier)
    verifier.verify_id_token = MagicMock(
        return_value=VerifiedFirebaseToken(
            uid="uninvited-uid",
            email="stranger@example.com",
            email_verified=True,
        )
    )
    mock_collection = MagicMock()
    mock_collection.find_one = AsyncMock(return_value=None)
    mock_collection.insert_one = AsyncMock()
    user_repo = UserRepository({"users": mock_collection})  # type: ignore[arg-type]

    app = _build_test_app(verifier=verifier, user_repo=user_repo)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.get(
            "/api/v1/test-protected",
            headers={"Authorization": "Bearer valid.firebase.token"},
        )

    assert resp.status_code == 403
    mock_collection.insert_one.assert_not_called()


async def test_inactive_and_malformed_user_records_return_403() -> None:
    """Inactive accounts and malformed stored roles fail closed with 403."""
    verifier = MagicMock(spec=FirebaseAuthVerifier)
    verifier.verify_id_token = MagicMock(
        return_value=VerifiedFirebaseToken(uid="uid-inactive", email="u@example.com")
    )
    mock_collection = MagicMock()
    mock_collection.find_one = AsyncMock(
        return_value={
            "_id": ObjectId(),
            "firebase_uid": "uid-inactive",
            "email": "u@example.com",
            "display_name": "Inactive User",
            "role": "TRUSTED",
            "allowed_scopes": ["PUBLIC", "TRUSTED"],
            "is_active": False,
        }
    )
    user_repo = UserRepository({"users": mock_collection})  # type: ignore[arg-type]
    app = _build_test_app(verifier=verifier, user_repo=user_repo)

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.get(
            "/api/v1/test-protected",
            headers={"Authorization": "Bearer valid.token"},
        )
        assert resp.status_code == 403

        # Malformed role also fails closed with 403
        mock_collection.find_one = AsyncMock(
            return_value={
                "_id": ObjectId(),
                "firebase_uid": "uid-inactive",
                "email": "u@example.com",
                "display_name": "Bad Role",
                "role": "UNKNOWN_ROLE",
                "is_active": True,
            }
        )
        resp_bad = await client.get(
            "/api/v1/test-protected",
            headers={"Authorization": "Bearer valid.token"},
        )
        assert resp_bad.status_code == 403


async def test_database_error_during_user_lookup_returns_safe_503() -> None:
    """PyMongoError during user lookup fails closed with safe 503."""
    verifier = MagicMock(spec=FirebaseAuthVerifier)
    verifier.verify_id_token = MagicMock(
        return_value=VerifiedFirebaseToken(uid="uid-1", email="u@example.com")
    )
    mock_collection = MagicMock()
    mock_collection.find_one = AsyncMock(
        side_effect=PyMongoError("mongodb://secret:pass@host:27017")
    )
    user_repo = UserRepository({"users": mock_collection})  # type: ignore[arg-type]
    app = _build_test_app(verifier=verifier, user_repo=user_repo)

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.get(
            "/api/v1/test-protected",
            headers={"Authorization": "Bearer valid.token"},
        )

    assert resp.status_code == 503
    assert "secret" not in resp.text


@pytest.mark.parametrize(
    ("role", "tampered_stored_scopes", "expected_scopes"),
    [
        (Role.GUEST, ["PUBLIC", "TRUSTED", "PRIVATE", "CONFIDENTIAL"], ["PUBLIC"]),
        (Role.TRUSTED, ["CONFIDENTIAL"], ["PUBLIC", "TRUSTED"]),
        (Role.REVIEWER, ["PRIVATE", "CONFIDENTIAL"], ["PUBLIC"]),
        (
            Role.OWNER,
            [],
            ["PUBLIC", "TRUSTED", "PRIVATE", "CONFIDENTIAL"],
        ),
    ],
)
async def test_successful_auth_resolves_role_scopes_and_ignores_client_headers(
    role: Role,
    tampered_stored_scopes: list[str],
    expected_scopes: list[str],
) -> None:
    """Authenticated request ignores client headers and tampered DB scopes."""
    verifier = MagicMock(spec=FirebaseAuthVerifier)
    verifier.verify_id_token = MagicMock(
        return_value=VerifiedFirebaseToken(
            uid=f"uid-{role.value}",
            email=f"{role.value.lower()}@example.com",
        )
    )
    mock_collection = MagicMock()
    mock_collection.find_one = AsyncMock(
        return_value={
            "_id": ObjectId(),
            "firebase_uid": f"uid-{role.value}",
            "email": f"{role.value.lower()}@example.com",
            "display_name": role.value,
            "role": role.value,
            "allowed_scopes": tampered_stored_scopes,
            "can_access_cloned_voice": False,
            "can_access_avatar": False,
            "is_active": True,
        }
    )
    user_repo = UserRepository({"users": mock_collection})  # type: ignore[arg-type]
    app = _build_test_app(verifier=verifier, user_repo=user_repo)

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.get(
            "/api/v1/test-protected",
            headers={
                "Authorization": "Bearer valid.token",
                "X-User-Role": "OWNER",
                "X-Allowed-Scopes": "PUBLIC,TRUSTED,PRIVATE,CONFIDENTIAL",
                "X-User-Id": "forged-id",
            },
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["role"] == role.value
    assert body["allowed_scopes"] == expected_scopes
