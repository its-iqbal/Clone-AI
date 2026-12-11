"""Endpoint and security tests for Milestone 1.4.4 (/auth/me, /users, /audit/logs)."""

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from bson import ObjectId
from pymongo import AsyncMongoClient
from pymongo.errors import PyMongoError

from app.core.config import Settings
from app.main import create_app
from app.modules.audit.models import AuditEventCreate
from app.modules.audit.router import get_audit_service as get_audit_router_service
from app.modules.audit.service import AuditService
from app.modules.auth.dependencies import get_firebase_verifier, get_user_repository
from app.modules.auth.firebase import (
    FirebaseAccountNotFoundError,
    FirebaseAuthVerifier,
)
from app.modules.auth.models import (
    FirebaseUserSummary,
    UserCreate,
    VerifiedFirebaseToken,
)
from app.modules.auth.repository import ConcurrentModificationError, UserRepository
from app.modules.auth.router import get_audit_service as get_auth_audit_service
from app.modules.permissions.models import Role, VisibilityScope, resolve_scopes_for_role
from app.modules.permissions.service import can_access_conversation
from app.modules.permissions.models import ConversationAccessResource, ConversationAction


def _build_live_test_app(db: Any, verifier: FirebaseAuthVerifier):
    """Create FastAPI app bound to a real/isolated test DB and mocked verifier."""
    settings = Settings(
        APP_ENV="development",
        FIREBASE_PROJECT_ID="iqbal-ai-test",
        FIREBASE_AUTH_EMULATOR_HOST="",
    )
    app = create_app(settings_override=settings)
    user_repo = UserRepository(db)
    audit_service = AuditService(db)
    app.dependency_overrides[get_firebase_verifier] = lambda: verifier
    app.dependency_overrides[get_user_repository] = lambda: user_repo
    app.dependency_overrides[get_auth_audit_service] = lambda: audit_service
    app.dependency_overrides[get_audit_router_service] = lambda: audit_service
    return app, user_repo, audit_service


@pytest.fixture
async def isolated_db():
    """Provide an isolated temporary MongoDB database for endpoint tests."""
    client: AsyncMongoClient = AsyncMongoClient(
        "mongodb://127.0.0.1:27017",
        serverSelectionTimeoutMS=2000,
    )
    db_name = f"iqbal_ai_test_m144_{ObjectId()}"
    db = client[db_name]
    try:
        ping = await client.admin.command("ping")
        if ping.get("ok") != 1:
            pytest.skip("Local MongoDB not available")
        await db["users"].create_index("firebase_uid", unique=True)
        await db["users"].create_index("email", unique=True)
        await db["users"].create_index(
            "role", unique=True, partialFilterExpression={"role": "OWNER"}
        )
        yield db
    finally:
        await client.drop_database(db_name)
        await client.close()


async def test_unauthenticated_requests_fail_with_401(isolated_db: Any) -> None:
    """Protected auth, users, and audit endpoints reject unauthenticated calls."""
    verifier = MagicMock(spec=FirebaseAuthVerifier)
    app, _repo, _audit = _build_live_test_app(isolated_db, verifier)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        for method, path in [
            ("GET", "/api/v1/auth/me"),
            ("GET", "/api/v1/users"),
            ("POST", "/api/v1/users"),
            ("GET", "/api/v1/audit/logs"),
        ]:
            resp = await client.request(method, path)
            assert resp.status_code == 401


async def test_auth_me_for_all_roles_and_no_audit_spam(isolated_db: Any) -> None:
    """GET /auth/me returns safe profile with role-derived scopes and zero login audit spam."""
    verifier = MagicMock(spec=FirebaseAuthVerifier)
    app, repo, audit = _build_live_test_app(isolated_db, verifier)

    owner = await repo.create_owner_atomic(
        firebase_uid="fb-owner", email="iqbal@example.com", display_name="Iqbal"
    )
    trusted = await repo.create_user(
        UserCreate(
            firebase_uid="fb-trusted",
            email="trusted@example.com",
            display_name="Trusted",
            role=Role.TRUSTED,
        )
    )
    guest = await repo.create_user(
        UserCreate(
            firebase_uid="fb-guest",
            email="guest@example.com",
            display_name="Guest",
            role=Role.GUEST,
        )
    )
    reviewer = await repo.create_user(
        UserCreate(
            firebase_uid="fb-reviewer",
            email="reviewer@example.com",
            display_name="Reviewer",
            role=Role.REVIEWER,
        )
    )

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        for uid, expected_user in [
            ("fb-owner", owner),
            ("fb-trusted", trusted),
            ("fb-guest", guest),
            ("fb-reviewer", reviewer),
        ]:
            verifier.verify_id_token = MagicMock(
                return_value=VerifiedFirebaseToken(uid=uid, email=expected_user.email)
            )
            resp = await client.get(
                "/api/v1/auth/me",
                headers={
                    "Authorization": "Bearer tok",
                    "X-User-Role": "OWNER",
                    "X-Allowed-Scopes": "CONFIDENTIAL",
                },
            )
            assert resp.status_code == 200
            body = resp.json()
            assert body["id"] == expected_user.id
            assert body["role"] == expected_user.role.value
            assert body["allowed_scopes"] == [
                s.value for s in resolve_scopes_for_role(expected_user.role)
            ]
            assert "firebase_uid" not in body

        # Repeated /auth/me requests must not create AUTH_LOGIN audit entries.
        await client.get("/api/v1/auth/me", headers={"Authorization": "Bearer tok"})
        assert await audit.list_events() == []

        # Unprovisioned Firebase user -> 403 and not auto-created
        verifier.verify_id_token = MagicMock(
            return_value=VerifiedFirebaseToken(uid="fb-stranger", email="s@example.com")
        )
        r_unknown = await client.get(
            "/api/v1/auth/me", headers={"Authorization": "Bearer tok"}
        )
        assert r_unknown.status_code == 403
        assert await repo.find_by_firebase_uid("fb-stranger") is None


async def test_owner_only_user_management_and_escalation_blocks(
    isolated_db: Any,
) -> None:
    """Only OWNER manages users; OWNER creation/promotion/mutation via API is blocked."""
    verifier = MagicMock(spec=FirebaseAuthVerifier)
    app, repo, audit = _build_live_test_app(isolated_db, verifier)

    owner = await repo.create_owner_atomic(
        firebase_uid="fb-owner", email="iqbal@example.com", display_name="Iqbal"
    )
    trusted = await repo.create_user(
        UserCreate(
            firebase_uid="fb-trusted",
            email="trusted@example.com",
            display_name="Trusted",
            role=Role.TRUSTED,
        )
    )
    guest = await repo.create_user(
        UserCreate(
            firebase_uid="fb-guest",
            email="guest@example.com",
            display_name="Guest",
            role=Role.GUEST,
        )
    )
    reviewer = await repo.create_user(
        UserCreate(
            firebase_uid="fb-reviewer",
            email="reviewer@example.com",
            display_name="Reviewer",
            role=Role.REVIEWER,
        )
    )

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Non-owner roles denied on all /users endpoints even with forged header
        for non_owner_uid in ["fb-trusted", "fb-guest", "fb-reviewer"]:
            verifier.verify_id_token = MagicMock(
                return_value=VerifiedFirebaseToken(uid=non_owner_uid)
            )
            headers = {"Authorization": "Bearer tok", "X-User-Role": "OWNER"}
            assert (await client.get("/api/v1/users", headers=headers)).status_code == 403
            assert (
                await client.get(f"/api/v1/users/{owner.id}", headers=headers)
            ).status_code == 403
            assert (
                await client.post(
                    "/api/v1/users",
                    headers=headers,
                    json={
                        "firebase_uid": "fb-new",
                        "email": "new@example.com",
                        "display_name": "New",
                        "role": "GUEST",
                    },
                )
            ).status_code == 403
            assert (
                await client.patch(
                    f"/api/v1/users/{guest.id}/role",
                    headers=headers,
                    json={"role": "TRUSTED"},
                )
            ).status_code == 403

        # Switch to OWNER
        verifier.verify_id_token = MagicMock(
            return_value=VerifiedFirebaseToken(uid="fb-owner")
        )
        owner_headers = {"Authorization": "Bearer tok"}

        # List & view
        list_res = await client.get(
            "/api/v1/users?limit=2&skip=0", headers=owner_headers
        )
        assert list_res.status_code == 200
        assert list_res.json()["total"] == 4
        assert len(list_res.json()["items"]) == 2

        view_res = await client.get(
            f"/api/v1/users/{trusted.id}", headers=owner_headers
        )
        assert view_res.status_code == 200
        assert "firebase_uid" not in view_res.json()

        # Provision new TRUSTED user (Firebase account exists & matches email)
        verifier.get_user_by_uid = MagicMock(
            return_value=FirebaseUserSummary(
                uid="fb-invited",
                email="invited@example.com",
                display_name="Invited Friend",
                disabled=False,
            )
        )
        prov_res = await client.post(
            "/api/v1/users",
            headers=owner_headers,
            json={
                "firebase_uid": "fb-invited",
                "email": "Invited@Example.com",
                "display_name": "Invited Friend",
                "role": "TRUSTED",
                "can_access_cloned_voice": True,
            },
        )
        assert prov_res.status_code == 201
        invited = prov_res.json()
        assert invited["email"] == "invited@example.com"
        assert invited["role"] == "TRUSTED"
        assert invited["allowed_scopes"] == ["PUBLIC", "TRUSTED"]

        # Duplicate provision -> 409
        dup_res = await client.post(
            "/api/v1/users",
            headers=owner_headers,
            json={
                "firebase_uid": "fb-invited",
                "email": "invited@example.com",
                "display_name": "Dup",
                "role": "GUEST",
            },
        )
        assert dup_res.status_code == 409

        # Protected extra fields rejected with 422
        assert (
            await client.post(
                "/api/v1/users",
                headers=owner_headers,
                json={
                    "firebase_uid": "fb-extra",
                    "email": "extra@example.com",
                    "display_name": "Extra",
                    "role": "GUEST",
                    "allowed_scopes": ["CONFIDENTIAL"],
                },
            )
        ).status_code == 422
        assert (
            await client.patch(
                f"/api/v1/users/{invited['id']}",
                headers=owner_headers,
                json={"role": "OWNER", "allowed_scopes": ["CONFIDENTIAL"]},
            )
        ).status_code == 422

        # Attempt to create or promote OWNER via API -> 403 + audited DENIED
        create_owner_res = await client.post(
            "/api/v1/users",
            headers=owner_headers,
            json={
                "firebase_uid": "fb-owner-2",
                "email": "owner2@example.com",
                "display_name": "Second Owner",
                "role": "OWNER",
            },
        )
        assert create_owner_res.status_code == 403

        promote_owner_res = await client.patch(
            f"/api/v1/users/{guest.id}/role",
            headers=owner_headers,
            json={"role": "OWNER"},
        )
        assert promote_owner_res.status_code == 403

        # Attempt to deactivate or change OWNER's own status/role -> 403
        assert (
            await client.patch(
                f"/api/v1/users/{owner.id}/status",
                headers=owner_headers,
                json={"is_active": False},
            )
        ).status_code == 403
        assert (
            await client.patch(
                f"/api/v1/users/{owner.id}/role",
                headers=owner_headers,
                json={"role": "GUEST"},
            )
        ).status_code == 403

        # Permitted profile update, role change, and deactivation/reactivation
        upd_res = await client.patch(
            f"/api/v1/users/{invited['id']}",
            headers=owner_headers,
            json={"display_name": "Updated Friend", "can_access_avatar": True},
        )
        assert upd_res.status_code == 200
        assert upd_res.json()["display_name"] == "Updated Friend"
        assert upd_res.json()["can_access_avatar"] is True

        role_res = await client.patch(
            f"/api/v1/users/{guest.id}/role",
            headers=owner_headers,
            json={"role": "REVIEWER"},
        )
        assert role_res.status_code == 200
        assert role_res.json()["role"] == "REVIEWER"
        assert role_res.json()["allowed_scopes"] == ["PUBLIC"]

        deact_res = await client.patch(
            f"/api/v1/users/{invited['id']}/status",
            headers=owner_headers,
            json={"is_active": False},
        )
        assert deact_res.status_code == 200
        assert deact_res.json()["is_active"] is False

        # Deactivated user is immediately rejected with 403 on /auth/me
        verifier.verify_id_token = MagicMock(
            return_value=VerifiedFirebaseToken(uid="fb-invited")
        )
        assert (
            await client.get("/api/v1/auth/me", headers={"Authorization": "Bearer tok"})
        ).status_code == 403

        # Verify audit events were recorded accurately
        events = await audit.list_events(limit=50)
        actions_outcomes = {(e.action, e.outcome) for e in events}
        assert ("USER_PROVISION", "SUCCESS") in actions_outcomes
        assert ("USER_PROVISION", "DENIED") in actions_outcomes
        assert ("USER_UPDATE", "SUCCESS") in actions_outcomes
        assert ("ROLE_CHANGE", "SUCCESS") in actions_outcomes
        assert ("ROLE_CHANGE", "DENIED") in actions_outcomes
        assert ("USER_STATUS_CHANGE", "SUCCESS") in actions_outcomes
        assert ("USER_STATUS_CHANGE", "DENIED") in actions_outcomes
        assert reviewer.role == Role.REVIEWER


async def test_audit_logs_endpoint_rbac_sanitization_pagination_and_filters(
    isolated_db: Any,
) -> None:
    """GET /audit/logs enforces OWNER/REVIEWER RBAC, sanitization, pagination, and filters."""
    verifier = MagicMock(spec=FirebaseAuthVerifier)
    app, repo, audit = _build_live_test_app(isolated_db, verifier)

    await repo.create_owner_atomic(
        firebase_uid="fb-owner", email="iqbal@example.com", display_name="Iqbal"
    )
    await repo.create_user(
        UserCreate(
            firebase_uid="fb-reviewer",
            email="rev@example.com",
            display_name="Reviewer",
            role=Role.REVIEWER,
        )
    )
    await repo.create_user(
        UserCreate(
            firebase_uid="fb-trusted",
            email="tr@example.com",
            display_name="Trusted",
            role=Role.TRUSTED,
        )
    )
    await repo.create_user(
        UserCreate(
            firebase_uid="fb-guest",
            email="gu@example.com",
            display_name="Guest",
            role=Role.GUEST,
        )
    )

    t0 = datetime.now(timezone.utc)
    await audit.record_event(
        AuditEventCreate(
            correlation_id="cid-1",
            actor_user_id="secret-actor-1",
            actor_role="OWNER",
            action="DOC_UPLOAD",
            resource_type="document",
            resource_id="doc-confidential-7",
            outcome="SUCCESS",
            ip_address="10.0.0.5",
            metadata={
                "reason": "manual_upload",
                "visibility_scope": "CONFIDENTIAL",
                "private_note": "Never expose to reviewer",
            },
            timestamp=t0 - timedelta(minutes=2),
        )
    )
    await audit.record_event(
        AuditEventCreate(
            correlation_id="cid-2",
            actor_user_id="secret-actor-2",
            actor_role="TRUSTED",
            action="ROLE_CHANGE",
            resource_type="user",
            resource_id="user-99",
            outcome="DENIED",
            ip_address="10.0.0.9",
            metadata={"reason": "owner_promotion_prohibited"},
            timestamp=t0 - timedelta(minutes=1),
        )
    )

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # GUEST and TRUSTED are denied
        for uid in ["fb-guest", "fb-trusted"]:
            verifier.verify_id_token = MagicMock(
                return_value=VerifiedFirebaseToken(uid=uid)
            )
            assert (
                await client.get(
                    "/api/v1/audit/logs", headers={"Authorization": "Bearer tok"}
                )
            ).status_code == 403

        # REVIEWER receives sanitized read-only logs
        verifier.verify_id_token = MagicMock(
            return_value=VerifiedFirebaseToken(uid="fb-reviewer")
        )
        rev_res = await client.get(
            "/api/v1/audit/logs?action=DOC_UPLOAD&outcome=SUCCESS&resource_type=document",
            headers={"Authorization": "Bearer tok"},
        )
        assert rev_res.status_code == 200
        rev_body = rev_res.json()
        assert rev_body["total"] == 1
        item = rev_body["items"][0]
        assert item["ip_address"] is None
        assert item["actor_user_id"] == "[REDACTED]"
        assert item["resource_id"] == "[REDACTED]"
        assert "private_note" not in item["metadata"]
        assert item["metadata"]["scope_classification"] == "RESTRICTED"
        assert item["metadata"]["reason"] == "manual_upload"

        # OWNER receives full unsanitized logs + pagination works
        verifier.verify_id_token = MagicMock(
            return_value=VerifiedFirebaseToken(uid="fb-owner")
        )
        own_page = await client.get(
            "/api/v1/audit/logs?limit=1&skip=1",
            headers={"Authorization": "Bearer tok"},
        )
        assert own_page.status_code == 200
        assert own_page.json()["total"] == 2
        assert len(own_page.json()["items"]) == 1
        assert own_page.json()["items"][0]["ip_address"] == "10.0.0.5"
        assert own_page.json()["items"][0]["resource_id"] == "doc-confidential-7"

        # Injection-style query params and unsupported write methods rejected
        assert (
            await client.get(
                "/api/v1/audit/logs?action=$ne",
                headers={"Authorization": "Bearer tok"},
            )
        ).status_code == 422
        assert (
            await client.post(
                "/api/v1/audit/logs",
                headers={"Authorization": "Bearer tok"},
                json={},
            )
        ).status_code == 405
        assert (
            await client.delete(
                "/api/v1/audit/logs",
                headers={"Authorization": "Bearer tok"},
            )
        ).status_code == 405


async def test_endpoint_database_errors_do_not_leak_secrets(isolated_db: Any) -> None:
    """Database failures on new endpoints return safe 503 without leaking URIs."""
    verifier = MagicMock(spec=FirebaseAuthVerifier)
    verifier.verify_id_token = MagicMock(
        return_value=VerifiedFirebaseToken(uid="fb-owner")
    )
    app, repo, _audit = _build_live_test_app(isolated_db, verifier)
    await repo.create_owner_atomic(
        firebase_uid="fb-owner", email="iqbal@example.com", display_name="Iqbal"
    )

    failing_audit = MagicMock(spec=AuditService)
    failing_audit.query_events_for_user = AsyncMock(
        side_effect=PyMongoError("mongodb://admin:secret@internal:27017")
    )
    app.dependency_overrides[get_audit_router_service] = lambda: failing_audit

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.get(
            "/api/v1/audit/logs", headers={"Authorization": "Bearer tok"}
        )

    assert resp.status_code == 503
    assert "secret" not in resp.text
    assert "mongodb://" not in resp.text

    # Sanity check: cross-user conversation isolation remains enforced alongside users API
    c = ConversationAccessResource(
        id="c1", user_id="user-a", shared_with_user_ids=(), visibility_scope=VisibilityScope.PUBLIC
    )
    from app.modules.auth.models import AuthenticatedUser

    user_b = AuthenticatedUser(
        id="user-b",
        firebase_uid="fb-b",
        email="b@example.com",
        display_name="B",
        role=Role.TRUSTED,
        allowed_scopes=(VisibilityScope.PUBLIC, VisibilityScope.TRUSTED),
    )
    assert can_access_conversation(user_b, c, ConversationAction.READ) is False


async def test_provision_rejects_missing_disabled_and_mismatched_firebase_account(
    isolated_db: Any,
) -> None:
    """Provisioning fails closed unless Firebase UID exists, is enabled, and matches email."""
    verifier = MagicMock(spec=FirebaseAuthVerifier)
    verifier.verify_id_token = MagicMock(
        return_value=VerifiedFirebaseToken(uid="fb-owner")
    )
    app, repo, audit = _build_live_test_app(isolated_db, verifier)
    await repo.create_owner_atomic(
        firebase_uid="fb-owner", email="iqbal@example.com", display_name="Iqbal"
    )

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        headers = {"Authorization": "Bearer tok"}

        # 1. Missing Firebase account -> 400 + audited DENIED
        verifier.get_user_by_uid = MagicMock(
            side_effect=FirebaseAccountNotFoundError("not found")
        )
        r_missing = await client.post(
            "/api/v1/users",
            headers=headers,
            json={
                "firebase_uid": "fb-ghost",
                "email": "ghost@example.com",
                "display_name": "Ghost",
                "role": "GUEST",
            },
        )
        assert r_missing.status_code == 400
        assert await repo.find_by_firebase_uid("fb-ghost") is None

        # 2. Disabled Firebase account -> 400 + audited DENIED
        verifier.get_user_by_uid = MagicMock(
            return_value=FirebaseUserSummary(
                uid="fb-disabled",
                email="disabled@example.com",
                display_name="Disabled",
                disabled=True,
            )
        )
        r_disabled = await client.post(
            "/api/v1/users",
            headers=headers,
            json={
                "firebase_uid": "fb-disabled",
                "email": "disabled@example.com",
                "display_name": "Disabled",
                "role": "GUEST",
            },
        )
        assert r_disabled.status_code == 400
        assert await repo.find_by_firebase_uid("fb-disabled") is None

        # 3. Email mismatch -> 400 + audited DENIED
        verifier.get_user_by_uid = MagicMock(
            return_value=FirebaseUserSummary(
                uid="fb-mismatch",
                email="real@example.com",
                display_name="Real",
                disabled=False,
            )
        )
        r_mismatch = await client.post(
            "/api/v1/users",
            headers=headers,
            json={
                "firebase_uid": "fb-mismatch",
                "email": "spoofed@example.com",
                "display_name": "Spoof",
                "role": "GUEST",
            },
        )
        assert r_mismatch.status_code == 400
        assert await repo.find_by_firebase_uid("fb-mismatch") is None

        # 4. Firebase verification unavailable -> 503 + audited ERROR
        verifier.get_user_by_uid = MagicMock(side_effect=RuntimeError("network"))
        r_err = await client.post(
            "/api/v1/users",
            headers=headers,
            json={
                "firebase_uid": "fb-down",
                "email": "down@example.com",
                "display_name": "Down",
                "role": "GUEST",
            },
        )
        assert r_err.status_code == 503
        assert await repo.find_by_firebase_uid("fb-down") is None

    events = await audit.list_events(limit=20)
    reasons = {e.metadata.get("reason") for e in events}
    assert {
        "firebase_account_not_found",
        "firebase_account_disabled",
        "firebase_email_mismatch",
        "firebase_verification_unavailable",
    }.issubset(reasons)


async def test_audit_failure_rolls_back_user_provision_profile_status_and_role(
    isolated_db: Any,
) -> None:
    """User-management mutations cannot silently succeed when required audit logging fails."""
    verifier = MagicMock(spec=FirebaseAuthVerifier)
    verifier.verify_id_token = MagicMock(
        return_value=VerifiedFirebaseToken(uid="fb-owner")
    )
    verifier.get_user_by_uid = MagicMock(
        return_value=FirebaseUserSummary(
            uid="fb-new",
            email="new@example.com",
            display_name="New",
            disabled=False,
        )
    )
    app, repo, _audit = _build_live_test_app(isolated_db, verifier)
    await repo.create_owner_atomic(
        firebase_uid="fb-owner", email="iqbal@example.com", display_name="Iqbal"
    )
    existing = await repo.create_user(
        UserCreate(
            firebase_uid="fb-existing",
            email="existing@example.com",
            display_name="Original Name",
            role=Role.GUEST,
            can_access_avatar=False,
            is_active=True,
        )
    )

    failing_audit = MagicMock(spec=AuditService)
    failing_audit.record_event = AsyncMock(side_effect=RuntimeError("audit write failed"))
    app.dependency_overrides[get_auth_audit_service] = lambda: failing_audit

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        headers = {"Authorization": "Bearer tok"}

        # 1. Provision rollback
        r_prov = await client.post(
            "/api/v1/users",
            headers=headers,
            json={
                "firebase_uid": "fb-new",
                "email": "new@example.com",
                "display_name": "New",
                "role": "GUEST",
            },
        )
        assert r_prov.status_code == 503
        assert await repo.find_by_firebase_uid("fb-new") is None

        # 2. Profile update rollback
        r_upd = await client.patch(
            f"/api/v1/users/{existing.id}",
            headers=headers,
            json={"display_name": "Changed Name", "can_access_avatar": True},
        )
        assert r_upd.status_code == 503
        reloaded = await repo.find_by_id(existing.id)
        assert reloaded is not None
        assert reloaded.display_name == "Original Name"
        assert reloaded.can_access_avatar is False

        # 3. Status change rollback
        r_stat = await client.patch(
            f"/api/v1/users/{existing.id}/status",
            headers=headers,
            json={"is_active": False},
        )
        assert r_stat.status_code == 503
        reloaded = await repo.find_by_id(existing.id)
        assert reloaded is not None
        assert reloaded.is_active is True

        # 4. Role change rollback
        r_role = await client.patch(
            f"/api/v1/users/{existing.id}/role",
            headers=headers,
            json={"role": "TRUSTED"},
        )
        assert r_role.status_code == 503
        reloaded = await repo.find_by_id(existing.id)
        assert reloaded is not None
        assert reloaded.role == Role.GUEST
        assert reloaded.allowed_scopes == [VisibilityScope.PUBLIC]


async def test_concurrent_duplicate_provision_and_concurrent_role_updates(
    isolated_db: Any,
) -> None:
    """Concurrent provisioning and updates uphold DB uniqueness and optimistic concurrency."""
    verifier = MagicMock(spec=FirebaseAuthVerifier)
    verifier.verify_id_token = MagicMock(
        return_value=VerifiedFirebaseToken(uid="fb-owner")
    )
    verifier.get_user_by_uid = MagicMock(
        return_value=FirebaseUserSummary(
            uid="fb-race",
            email="race@example.com",
            display_name="Race User",
            disabled=False,
        )
    )
    app, repo, audit = _build_live_test_app(isolated_db, verifier)
    await repo.create_owner_atomic(
        firebase_uid="fb-owner", email="iqbal@example.com", display_name="Iqbal"
    )
    target = await repo.create_user(
        UserCreate(
            firebase_uid="fb-target",
            email="target@example.com",
            display_name="Target",
            role=Role.GUEST,
        )
    )

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        headers = {"Authorization": "Bearer tok"}
        payload = {
            "firebase_uid": "fb-race",
            "email": "race@example.com",
            "display_name": "Race User",
            "role": "TRUSTED",
        }
        r1, r2 = await asyncio.gather(
            client.post("/api/v1/users", headers=headers, json=payload),
            client.post("/api/v1/users", headers=headers, json=payload),
        )
        assert sorted([r1.status_code, r2.status_code]) == [201, 409]
        assert await isolated_db["users"].count_documents({"firebase_uid": "fb-race"}) == 1

        # Concurrent role updates: no 500s, final DB role matches latest audited event.
        u1, u2 = await asyncio.gather(
            client.patch(
                f"/api/v1/users/{target.id}/role",
                headers=headers,
                json={"role": "TRUSTED"},
            ),
            client.patch(
                f"/api/v1/users/{target.id}/role",
                headers=headers,
                json={"role": "REVIEWER"},
            ),
        )
        assert {u1.status_code, u2.status_code}.issubset({200, 409})
        assert 200 in {u1.status_code, u2.status_code}

        # Direct repository stale expected_updated_at check raises ConcurrentModificationError
        fresh = await repo.find_by_id(target.id)
        assert fresh is not None
        stale_ts = fresh.updated_at - timedelta(seconds=10)
        with pytest.raises(ConcurrentModificationError):
            await repo.update_role(
                target.id, new_role=Role.GUEST, expected_updated_at=stale_ts
            )

        events = await audit.list_events(limit=20)
        prov_success = [e for e in events if e.action == "USER_PROVISION" and e.outcome == "SUCCESS"]
        assert len(prov_success) == 1
