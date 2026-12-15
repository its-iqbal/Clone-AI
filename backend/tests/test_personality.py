"""Tests for Milestone 2.1 — Personality Engine Backend (Atomic Pointer CAS)."""

import asyncio
from datetime import datetime, timezone
import importlib.util
import logging
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
from bson import ObjectId
from pymongo import AsyncMongoClient
from pymongo.errors import PyMongoError

from app.core.config import Settings
from app.core.database import get_database
from app.main import create_app
from app.modules.audit.models import AuditLogRecord
from app.modules.audit.service import AuditService, sanitize_audit_record_for_reviewer
from app.modules.auth.dependencies import get_firebase_verifier
from app.modules.auth.firebase import FirebaseAuthVerifier
from app.modules.auth.models import AuthenticatedUser, UserCreate, VerifiedFirebaseToken
from app.modules.auth.repository import UserRepository
from app.modules.permissions.models import Role, resolve_scopes_for_role
from app.modules.permissions.service import AuthorizationError
from app.modules.personality.models import (
    MANDATORY_EPISTEMIC_GUARDRAILS,
    PERSONALITY_EPISTEMIC_NOTICE,
    CreatePersonalityVersionRequest,
    PersonalityProfileRecord,
    RoleInstructionMap,
    RoleToneMap,
    build_default_persona_payload,
)
from app.modules.personality.repository import (
    ACTIVE_POINTER_ID,
    STATE_COLLECTION_NAME,
    UNIQUE_VERSION_INDEX_NAME,
    DuplicatePersonalityVersionError,
    PersonalityRepository,
)
from app.modules.personality.service import (
    PersonalityAuditError,
    PersonalityConcurrencyError,
    PersonalityOperationGuard,
    PersonalityService,
    PersonalityStateError,
    build_role_personality_instructions,
)


def _load_setup_indexes_module():
    script_path = (
        Path(__file__).resolve().parent.parent.parent / "scripts" / "setup_mongo_indexes.py"
    )
    spec = importlib.util.spec_from_file_location("setup_mongo_indexes", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
async def isolated_db():
    """Provide a temporary isolated MongoDB database with verified indexes."""
    client: AsyncMongoClient = AsyncMongoClient(
        "mongodb://127.0.0.1:27017",
        serverSelectionTimeoutMS=2000,
    )
    db_name = f"iqbal_ai_test_m21_{ObjectId()}"
    db = client[db_name]
    try:
        ping = await client.admin.command("ping")
        if ping.get("ok") != 1:
            pytest.skip("Local MongoDB not available")
        indexes_mod = _load_setup_indexes_module()
        await indexes_mod.ensure_indexes(db)
        yield db
    finally:
        await client.drop_database(db_name)
        await client.close()


def _make_verifier(token_map: dict[str, VerifiedFirebaseToken]) -> FirebaseAuthVerifier:
    verifier = MagicMock(spec=FirebaseAuthVerifier)
    verifier.verify_id_token.side_effect = lambda token: token_map[token]
    return verifier


def _build_test_app(db: Any, *, verifier: FirebaseAuthVerifier):
    settings = Settings(
        _env_file=None,
        APP_ENV="development",
        FIREBASE_PROJECT_ID="iqbal-ai-test",
        FIREBASE_AUTH_EMULATOR_HOST="",
        CORS_ALLOWED_ORIGINS="http://localhost:5173",
    )
    app = create_app(settings_override=settings)
    app.dependency_overrides[get_database] = lambda: db
    app.dependency_overrides[get_firebase_verifier] = lambda: verifier
    return app


def _sample_create_payload(
    *,
    name: str = "Iqbal Engineering Persona v2",
    activate: bool = False,
) -> dict[str, Any]:
    return {
        "name": name,
        "core_traits": ["analytical", "pragmatic", "concise", "candid"],
        "tone_by_role": {
            "OWNER": "Sharp, direct, collaborative architectural peer.",
            "TRUSTED": "Warm, supportive, clear communicator.",
            "GUEST": "Courteous, articulate, strictly public-facing.",
            "REVIEWER": "Objective, concise, compliance-aware.",
        },
        "role_instructions": {
            "OWNER": "Focus on concrete engineering trade-offs and clear uncertainty markers.",
            "TRUSTED": "Keep explanations approachable while staying within TRUSTED scope.",
            "GUEST": "Answer clearly using only authorized public context.",
            "REVIEWER": "Keep responses structured and strictly factual.",
        },
        "boundaries": [
            "Never invent personal history or credentials.",
            "Distinguish explicit opinions from verified facts.",
        ],
        "style_examples": [
            "Let's evaluate the architecture trade-offs clearly before choosing.",
        ],
        "activate": activate,
    }


async def _seed_all_roles(db: Any) -> dict[Role, tuple[str, Any]]:
    repo = UserRepository(db)
    owner = await repo.create_owner_atomic(
        firebase_uid="uid-owner",
        email="owner@test.local",
        display_name="Owner User",
    )
    trusted = await repo.create_user(
        UserCreate(
            firebase_uid="uid-trusted",
            email="trusted@test.local",
            display_name="Trusted User",
            role=Role.TRUSTED,
        )
    )
    guest = await repo.create_user(
        UserCreate(
            firebase_uid="uid-guest",
            email="guest@test.local",
            display_name="Guest User",
            role=Role.GUEST,
        )
    )
    reviewer = await repo.create_user(
        UserCreate(
            firebase_uid="uid-reviewer",
            email="reviewer@test.local",
            display_name="Reviewer User",
            role=Role.REVIEWER,
        )
    )
    return {
        Role.OWNER: ("tok-owner", owner),
        Role.TRUSTED: ("tok-trusted", trusted),
        Role.GUEST: ("tok-guest", guest),
        Role.REVIEWER: ("tok-reviewer", reviewer),
    }


def _verifier_for_seeded_roles() -> FirebaseAuthVerifier:
    return _make_verifier(
        {
            "tok-owner": VerifiedFirebaseToken(uid="uid-owner", email="owner@test.local"),
            "tok-trusted": VerifiedFirebaseToken(
                uid="uid-trusted", email="trusted@test.local"
            ),
            "tok-guest": VerifiedFirebaseToken(uid="uid-guest", email="guest@test.local"),
            "tok-reviewer": VerifiedFirebaseToken(
                uid="uid-reviewer", email="reviewer@test.local"
            ),
        }
    )


def _auth_user(role: Role, user_id: str = "65f000000000000000000001") -> AuthenticatedUser:
    return AuthenticatedUser(
        id=user_id,
        firebase_uid=f"uid-{role.value.lower()}",
        email=f"{role.value.lower()}@test.local",
        display_name=f"User {role.value}",
        role=role,
        allowed_scopes=resolve_scopes_for_role(role),
        can_access_cloned_voice=role == Role.OWNER,
        can_access_avatar=role == Role.OWNER,
        is_active=True,
    )


async def test_empty_db_default_initialization_and_pointer_creation(
    isolated_db: Any,
) -> None:
    """Empty DB initializes Iqbal Core Persona v1 and singleton pointer cleanly."""
    collection = isolated_db["personality_profiles"]
    info = await collection.index_information()
    assert UNIQUE_VERSION_INDEX_NAME in info
    assert info[UNIQUE_VERSION_INDEX_NAME].get("unique") is True

    repo = PersonalityRepository(isolated_db)
    service = PersonalityService(
        repository=repo,
        audit_service=AuditService(isolated_db),
        operation_guard=PersonalityOperationGuard(),
    )

    profile = await service.get_active_profile()
    assert profile.version == 1
    assert profile.is_active is True
    assert profile.name == "Iqbal Core Persona v1"
    assert profile.core_traits == ["analytical", "curious", "pragmatic", "respectful"]
    assert profile.style_examples == []
    assert profile.epistemic_notice == PERSONALITY_EPISTEMIC_NOTICE
    assert profile.tone_by_role.OWNER
    assert profile.tone_by_role.TRUSTED
    assert profile.tone_by_role.GUEST
    assert profile.tone_by_role.REVIEWER
    assert profile.role_instructions.OWNER
    assert profile.role_instructions.TRUSTED
    assert profile.role_instructions.GUEST
    assert profile.role_instructions.REVIEWER

    pointer_doc = await isolated_db[STATE_COLLECTION_NAME].find_one(
        {"_id": ACTIVE_POINTER_ID}
    )
    assert pointer_doc is not None
    assert pointer_doc["active_version"] == 1
    assert pointer_doc["state_version"] == 1
    assert await repo.count_versions() == 1

    # Profile doc itself stores no mutable is_active status.
    raw_profile = await collection.find_one({"version": 1})
    assert raw_profile is not None
    assert "is_active" not in raw_profile


async def test_concurrent_initialization_on_genuinely_empty_collection(
    isolated_db: Any,
) -> None:
    """Simultaneous workers hitting a genuinely empty DB converge on one v1 + one pointer."""
    services = [
        PersonalityService(
            repository=PersonalityRepository(isolated_db),
            audit_service=AuditService(isolated_db),
            operation_guard=PersonalityOperationGuard(),
        )
        for _ in range(5)
    ]

    results = await asyncio.gather(*(svc.get_active_profile() for svc in services))
    assert len(results) == 5
    first_id = results[0].id
    assert all(r.id == first_id and r.version == 1 and r.is_active for r in results)

    assert await isolated_db["personality_profiles"].count_documents({}) == 1
    assert await isolated_db[STATE_COLLECTION_NAME].count_documents({}) == 1
    pointer = await PersonalityRepository(isolated_db).get_active_pointer()
    assert pointer is not None
    assert pointer.active_version == 1
    assert pointer.state_version == 1


async def test_legacy_v1_pointer_migration_and_inconsistent_state_error(
    isolated_db: Any,
) -> None:
    """Migrates a legacy active v1 document cleanly without mutating it; rejects ambiguous state."""
    defaults = build_default_persona_payload()
    now = datetime.now(timezone.utc).replace(microsecond=0)
    await isolated_db["personality_profiles"].insert_one(
        {
            "version": 1,
            "is_active": True,
            "name": defaults["name"],
            "core_traits": defaults["core_traits"],
            "tone_by_role": defaults["tone_by_role"],
            "role_instructions": defaults["role_instructions"],
            "boundaries": defaults["boundaries"],
            "style_examples": defaults["style_examples"],
            "epistemic_notice": PERSONALITY_EPISTEMIC_NOTICE,
            "created_by": None,
            "created_at": now,
            "activated_by": "legacy-owner",
            "activated_at": now,
        }
    )
    legacy_before = await isolated_db["personality_profiles"].find_one({"version": 1})

    repo = PersonalityRepository(isolated_db)
    service = PersonalityService(
        repository=repo,
        audit_service=AuditService(isolated_db),
        operation_guard=PersonalityOperationGuard(),
    )

    active = await service.get_active_profile()
    assert active.version == 1
    assert active.is_active is True
    assert active.activated_by == "legacy-owner"

    pointer = await repo.get_active_pointer()
    assert pointer is not None
    assert pointer.active_version == 1
    assert pointer.state_version == 1

    # Legacy document was preserved untouched (not overwritten or mutated).
    legacy_after = await isolated_db["personality_profiles"].find_one({"version": 1})
    assert legacy_after == legacy_before

    # Ambiguous legacy DB (2 legacy active docs, no pointer) fails closed with recovery guidance.
    await isolated_db[STATE_COLLECTION_NAME].delete_many({})
    await isolated_db["personality_profiles"].insert_one(
        {
            "version": 2,
            "is_active": True,
            "name": "Ambiguous Legacy v2",
            "core_traits": defaults["core_traits"],
            "tone_by_role": defaults["tone_by_role"],
            "role_instructions": defaults["role_instructions"],
            "boundaries": defaults["boundaries"],
            "style_examples": [],
            "created_by": "legacy-owner",
            "created_at": now,
        }
    )
    with pytest.raises(PersonalityStateError, match="Recovery:"):
        await service.get_active_profile()


async def test_active_personality_role_projection_and_rbac(isolated_db: Any) -> None:
    """Non-owners get role-scoped view on /active and 403 on management routes."""
    await _seed_all_roles(isolated_db)
    app = _build_test_app(isolated_db, verifier=_verifier_for_seeded_roles())

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        assert (await client.get("/api/v1/personality/active")).status_code == 401
        assert (await client.get("/api/v1/personality/versions")).status_code == 401
        assert (
            await client.post("/api/v1/personality/versions", json=_sample_create_payload())
        ).status_code == 401
        assert (
            await client.post("/api/v1/personality/versions/1/activate")
        ).status_code == 401

        owner_active = await client.get(
            "/api/v1/personality/active",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert owner_active.status_code == 200
        owner_body = owner_active.json()
        assert owner_body["name"] == "Iqbal Core Persona v1"
        assert owner_body["version"] == 1
        assert owner_body["effective_role"] == "OWNER"
        assert owner_body["tone_by_role"] is not None
        assert owner_body["role_instructions"] is not None
        assert len(owner_body["boundaries"]) >= 1
        assert owner_body["id"] is not None

        for role, tok in [
            ("TRUSTED", "tok-trusted"),
            ("GUEST", "tok-guest"),
            ("REVIEWER", "tok-reviewer"),
        ]:
            headers = {"Authorization": f"Bearer {tok}"}
            resp = await client.get("/api/v1/personality/active", headers=headers)
            assert resp.status_code == 200
            body = resp.json()
            assert body["effective_role"] == role
            assert body["name"] == "Iqbal Core Persona v1"
            assert body["effective_tone"]
            assert body["effective_role_instruction"]
            assert body["tone_by_role"] is None
            assert body["role_instructions"] is None
            assert body["boundaries"] is None
            assert body["style_examples"] is None
            assert body["id"] is None
            assert body["created_by"] is None

            assert (
                await client.get("/api/v1/personality/versions", headers=headers)
            ).status_code == 403
            assert (
                await client.post(
                    "/api/v1/personality/versions",
                    headers=headers,
                    json=_sample_create_payload(),
                )
            ).status_code == 403
            assert (
                await client.post(
                    "/api/v1/personality/versions/1/activate", headers=headers
                )
            ).status_code == 403


async def test_service_layer_rejects_non_owner_mutations(isolated_db: Any) -> None:
    """Service layer enforces OWNER-only mutations independently of HTTP router."""
    service = PersonalityService(
        repository=PersonalityRepository(isolated_db),
        audit_service=AuditService(isolated_db),
        operation_guard=PersonalityOperationGuard(),
    )
    req = CreatePersonalityVersionRequest(**_sample_create_payload())

    for non_owner in (Role.TRUSTED, Role.GUEST, Role.REVIEWER):
        actor = _auth_user(non_owner)
        with pytest.raises(AuthorizationError):
            await service.list_versions(actor)
        with pytest.raises(AuthorizationError):
            await service.create_version(actor, req, correlation_id="cid-1")
        with pytest.raises(AuthorizationError):
            await service.activate_version(actor, 1, correlation_id="cid-2")


async def test_version_creation_activation_rollback_and_raw_doc_immutability(
    isolated_db: Any,
) -> None:
    """Activation updates singleton pointer only; historical MongoDB docs stay unchanged."""
    await _seed_all_roles(isolated_db)
    app = _build_test_app(isolated_db, verifier=_verifier_for_seeded_roles())
    headers = {"Authorization": "Bearer tok-owner"}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        v_list_initial = await client.get("/api/v1/personality/versions", headers=headers)
        assert v_list_initial.status_code == 200
        v1_snapshot = v_list_initial.json()["items"][0]
        raw_v1_before = await isolated_db["personality_profiles"].find_one({"version": 1})

        # Create v2 inactive
        r_v2 = await client.post(
            "/api/v1/personality/versions",
            headers=headers,
            json=_sample_create_payload(name="Iqbal Persona v2 Draft", activate=False),
        )
        assert r_v2.status_code == 201
        assert r_v2.json()["version"] == 2
        assert r_v2.json()["is_active"] is False
        raw_v2_before = await isolated_db["personality_profiles"].find_one({"version": 2})

        # Create v3 with immediate activation
        r_v3 = await client.post(
            "/api/v1/personality/versions",
            headers=headers,
            json=_sample_create_payload(name="Iqbal Persona v3 Active", activate=True),
        )
        assert r_v3.status_code == 201
        assert r_v3.json()["version"] == 3
        assert r_v3.json()["is_active"] is True
        raw_v3_before = await isolated_db["personality_profiles"].find_one({"version": 3})

        pointer_after_v3 = await PersonalityRepository(isolated_db).get_active_pointer()
        assert pointer_after_v3 is not None
        assert pointer_after_v3.active_version == 3
        assert pointer_after_v3.state_version == 2

        # Activate v2 -> state_version becomes 3
        r_act_v2 = await client.post(
            "/api/v1/personality/versions/2/activate", headers=headers
        )
        assert r_act_v2.status_code == 200
        assert r_act_v2.json()["version"] == 2
        assert r_act_v2.json()["is_active"] is True

        # Roll back to v1 -> state_version becomes 4
        r_act_v1 = await client.post(
            "/api/v1/personality/versions/1/activate", headers=headers
        )
        assert r_act_v1.status_code == 200
        assert r_act_v1.json()["version"] == 1
        assert r_act_v1.json()["is_active"] is True

        pointer_final = await PersonalityRepository(isolated_db).get_active_pointer()
        assert pointer_final is not None
        assert pointer_final.active_version == 1
        assert pointer_final.state_version == 4

        # Idempotent re-activation leaves state_version unchanged
        r_idem = await client.post(
            "/api/v1/personality/versions/1/activate", headers=headers
        )
        assert r_idem.status_code == 200
        assert (
            await PersonalityRepository(isolated_db).get_active_pointer()
        ).state_version == 4

        # 404 & 422 checks leave pointer intact
        assert (
            await client.post("/api/v1/personality/versions/999/activate", headers=headers)
        ).status_code == 404
        assert (
            await client.post("/api/v1/personality/versions/0/activate", headers=headers)
        ).status_code == 422
        assert (
            await PersonalityRepository(isolated_db).get_active_pointer()
        ).active_version == 1

        # Raw MongoDB documents in personality_profiles remained bit-for-bit unchanged
        assert await isolated_db["personality_profiles"].find_one({"version": 1}) == raw_v1_before
        assert await isolated_db["personality_profiles"].find_one({"version": 2}) == raw_v2_before
        assert await isolated_db["personality_profiles"].find_one({"version": 3}) == raw_v3_before

        all_versions = (await client.get("/api/v1/personality/versions", headers=headers)).json()
        assert all_versions["total"] == 3
        assert all_versions["active_version"] == 1
        by_ver = {item["version"]: item for item in all_versions["items"]}
        assert by_ver[1]["name"] == v1_snapshot["name"]
        assert by_ver[1]["created_at"] == v1_snapshot["created_at"]
        assert by_ver[3]["is_active"] is False


async def test_concurrent_activation_cas_and_stale_worker_protection(
    isolated_db: Any,
) -> None:
    """Multi-worker CAS ensures stale state_version cannot overwrite newer activation."""
    owner_user = _auth_user(Role.OWNER)
    repo_a = PersonalityRepository(isolated_db)
    repo_b = PersonalityRepository(isolated_db)
    audit = AuditService(isolated_db)

    svc_a = PersonalityService(
        repository=repo_a, audit_service=audit, operation_guard=PersonalityOperationGuard()
    )
    svc_b = PersonalityService(
        repository=repo_b, audit_service=audit, operation_guard=PersonalityOperationGuard()
    )

    await svc_a.ensure_initialized()
    await svc_a.create_version(
        owner_user,
        CreatePersonalityVersionRequest(**_sample_create_payload(name="Persona v2")),
        correlation_id="cid-v2",
    )
    await svc_a.create_version(
        owner_user,
        CreatePersonalityVersionRequest(**_sample_create_payload(name="Persona v3")),
        correlation_id="cid-v3",
    )

    # Simulate Worker B reading stale pointer (v1, state_version=1) just before Worker A switches to v2
    stale_pointer = await repo_b.get_active_pointer()
    assert stale_pointer is not None and stale_pointer.state_version == 1

    res_a = await svc_a.activate_version(owner_user, 2, correlation_id="cid-worker-a")
    assert res_a.version == 2
    newer_pointer = await repo_a.get_active_pointer()
    assert newer_pointer is not None
    assert newer_pointer.active_version == 2
    assert newer_pointer.state_version == 2

    # Stale Worker B tries CAS using outdated state_version=1 -> rejected, v2 preserved!
    cas_attempt = await repo_b.compare_and_swap_active_pointer(
        expected_active_version=stale_pointer.active_version,
        expected_state_version=stale_pointer.state_version,
        new_active_version=3,
        activated_by=owner_user.id,
        activated_at=datetime.now(timezone.utc),
    )
    assert cas_attempt is None
    assert (await repo_a.get_active_pointer()).active_version == 2

    # Simulate true race inside PersonalityService.activate_version across two workers:
    # Worker B reads pointer at state_version=2, then Worker A jumps in before Worker B commits CAS.
    class RacingRepo(PersonalityRepository):
        def __init__(self, db: Any, on_before_cas) -> None:
            super().__init__(db)
            self._on_before_cas = on_before_cas

        async def compare_and_swap_active_pointer(self, **kwargs):
            await self._on_before_cas()
            return await super().compare_and_swap_active_pointer(**kwargs)

    async def worker_a_intervenes() -> None:
        await svc_a.activate_version(owner_user, 3, correlation_id="cid-a-wins")

    racing_svc_b = PersonalityService(
        repository=RacingRepo(isolated_db, worker_a_intervenes),
        audit_service=audit,
        operation_guard=PersonalityOperationGuard(),
    )
    with pytest.raises(PersonalityConcurrencyError):
        await racing_svc_b.activate_version(owner_user, 1, correlation_id="cid-b-loses")

    # Worker A's v3 activation remains intact at state_version=3.
    final_pointer = await repo_a.get_active_pointer()
    assert final_pointer is not None
    assert final_pointer.active_version == 3
    assert final_pointer.state_version == 3


async def test_failed_activation_and_inprocess_guard_keep_pointer_intact(
    isolated_db: Any,
) -> None:
    """In-process guard 409 and unexpected DB errors never leave 0 active versions."""
    await _seed_all_roles(isolated_db)
    repo = PersonalityRepository(isolated_db)
    audit = AuditService(isolated_db)
    guard = PersonalityOperationGuard()
    svc = PersonalityService(
        repository=repo, audit_service=audit, operation_guard=guard
    )
    owner = _auth_user(Role.OWNER)
    await svc.ensure_initialized()
    await svc.create_version(
        owner,
        CreatePersonalityVersionRequest(**_sample_create_payload(name="Persona v2")),
        correlation_id="cid-v2",
    )

    # HTTP-level in-process guard overlap -> 409
    app = _build_test_app(isolated_db, verifier=_verifier_for_seeded_roles())
    app.state.personality_operation_guard = guard
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        async with guard.acquire():
            conflict = await client.post(
                "/api/v1/personality/versions/2/activate",
                headers={"Authorization": "Bearer tok-owner"},
            )
            assert conflict.status_code == 409

    # Unexpected PyMongoError on CAS -> controlled 503, pointer stays at v1
    class DbFailRepo(PersonalityRepository):
        async def compare_and_swap_active_pointer(self, **kwargs):
            raise PyMongoError("Transient write failure")

    fail_svc = PersonalityService(
        repository=DbFailRepo(isolated_db),
        audit_service=audit,
        operation_guard=PersonalityOperationGuard(),
    )
    with pytest.raises(PersonalityStateError):
        await fail_svc.activate_version(owner, 2, correlation_id="cid-db-err")

    pointer_after = await repo.get_active_pointer()
    assert pointer_after is not None
    assert pointer_after.active_version == 1
    assert pointer_after.state_version == 1


async def test_version_creation_conflicts_return_409(isolated_db: Any) -> None:
    """Duplicate version insert races return controlled 409 and leave pointer intact."""
    owner = _auth_user(Role.OWNER)
    repo = PersonalityRepository(isolated_db)
    audit = AuditService(isolated_db)
    svc = PersonalityService(
        repository=repo, audit_service=audit, operation_guard=PersonalityOperationGuard()
    )
    await svc.ensure_initialized()

    # Repository rejects direct duplicate version insert
    payload = CreatePersonalityVersionRequest(**_sample_create_payload())
    with pytest.raises(DuplicatePersonalityVersionError):
        await repo.insert_version(
            version=1,
            name=payload.name,
            core_traits=payload.core_traits,
            tone_by_role=payload.tone_by_role.model_dump(),
            role_instructions=payload.role_instructions.model_dump(),
            boundaries=payload.boundaries,
            style_examples=payload.style_examples,
            created_by=owner.id,
        )

    # HTTP route maps DuplicatePersonalityVersionError via PersonalityConcurrencyError -> 409
    await _seed_all_roles(isolated_db)
    app = _build_test_app(isolated_db, verifier=_verifier_for_seeded_roles())

    class DuplicateRaceRepo(PersonalityRepository):
        async def get_latest_version_number(self) -> int:
            # Force next_version=1 to collide on uniq_personality_version
            return 0

    from app.modules.personality.router import get_personality_repository

    app.dependency_overrides[get_personality_repository] = lambda: DuplicateRaceRepo(isolated_db)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/personality/versions",
            headers={"Authorization": "Bearer tok-owner"},
            json=_sample_create_payload(activate=True),
        )
        assert resp.status_code == 409

    assert (await repo.get_active_pointer()).active_version == 1


async def test_audit_sanitization_and_conditional_rollback(
    isolated_db: Any,
) -> None:
    """Audit logs strip personality prose and audit failure conditionally rolls back pointer."""
    await _seed_all_roles(isolated_db)
    app = _build_test_app(isolated_db, verifier=_verifier_for_seeded_roles())
    headers = {"Authorization": "Bearer tok-owner"}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        secret_phrase = "Distinctive custom style phrase XYZ"
        payload = _sample_create_payload(activate=True)
        payload["style_examples"] = [secret_phrase]

        r_create = await client.post("/api/v1/personality/versions", headers=headers, json=payload)
        assert r_create.status_code == 201
        r_activate = await client.post("/api/v1/personality/versions/1/activate", headers=headers)
        assert r_activate.status_code == 200

    audit_docs = await isolated_db["audit_logs"].find({}).to_list(length=50)
    assert any(d["action"] == "PERSONALITY_CREATE" for d in audit_docs)
    assert any(d["action"] == "PERSONALITY_ACTIVATE" for d in audit_docs)
    assert secret_phrase not in str(audit_docs)
    assert "Sharp, direct, collaborative architectural peer." not in str(audit_docs)

    for doc in audit_docs:
        record = AuditLogRecord(id=str(doc["_id"]), **{k: v for k, v in doc.items() if k != "_id"})
        sanitized = sanitize_audit_record_for_reviewer(record)
        assert sanitized.actor_user_id == "[REDACTED]"
        assert sanitized.metadata.get("event_category") == "personality"
        assert set(sanitized.metadata.keys()) <= {"event_category", "is_active"}

    class BrokenAuditService(AuditService):
        async def record_event(self, event) -> str:
            raise RuntimeError("Audit storage unavailable")

    repo = PersonalityRepository(isolated_db)
    owner = _auth_user(Role.OWNER)
    failing_svc = PersonalityService(
        repository=repo,
        audit_service=BrokenAuditService(isolated_db),
        operation_guard=PersonalityOperationGuard(),
    )

    count_before = await repo.count_versions()
    pointer_before = await repo.get_active_pointer()
    assert pointer_before is not None and pointer_before.active_version == 1

    with pytest.raises(PersonalityAuditError, match="restored"):
        await failing_svc.create_version(
            owner,
            CreatePersonalityVersionRequest(**_sample_create_payload(name="v3 Fail", activate=True)),
            correlation_id="cid-fail-create-act",
        )
    assert await repo.count_versions() == count_before
    pointer_after_create_fail = await repo.get_active_pointer()
    assert pointer_after_create_fail is not None
    assert pointer_after_create_fail.active_version == 1

    with pytest.raises(PersonalityAuditError, match="restored"):
        await failing_svc.activate_version(owner, 2, correlation_id="cid-fail-act")
    pointer_after_act_fail = await repo.get_active_pointer()
    assert pointer_after_act_fail is not None
    assert pointer_after_act_fail.active_version == 1


async def test_audit_rollback_does_not_overwrite_newer_concurrent_activation(
    isolated_db: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """When another worker supersedes the pointer before audit rollback, newer state stays intact."""
    repo = PersonalityRepository(isolated_db)
    owner = _auth_user(Role.OWNER)
    healthy_svc = PersonalityService(
        repository=repo,
        audit_service=AuditService(isolated_db),
        operation_guard=PersonalityOperationGuard(),
    )
    await healthy_svc.ensure_initialized()
    v2 = await healthy_svc.create_version(
        owner,
        CreatePersonalityVersionRequest(**_sample_create_payload(name="v2 Target")),
        correlation_id="cid-v2",
    )
    v3 = await healthy_svc.create_version(
        owner,
        CreatePersonalityVersionRequest(**_sample_create_payload(name="v3 Superseding")),
        correlation_id="cid-v3",
    )

    class SupersedingAuditService(AuditService):
        async def record_event(self, event) -> str:
            await healthy_svc.activate_version(owner, v3.version, correlation_id="cid-worker2-v3")
            raise RuntimeError("Audit storage down after concurrent winner")

    racing_fail_svc = PersonalityService(
        repository=repo,
        audit_service=SupersedingAuditService(isolated_db),
        operation_guard=PersonalityOperationGuard(),
    )

    with caplog.at_level(logging.CRITICAL):
        with pytest.raises(PersonalityAuditError, match="newer concurrent activation"):
            await racing_fail_svc.activate_version(
                owner, v2.version, correlation_id="cid-worker1-v2"
            )

    assert any("SKIPPED" in rec.message for rec in caplog.records)
    preserved_pointer = await repo.get_active_pointer()
    assert preserved_pointer is not None
    assert preserved_pointer.active_version == v3.version


async def test_invalid_profile_payloads_rejected(isolated_db: Any) -> None:
    """Client extra fields, missing roles, blank values, and duplicates return 422."""
    await _seed_all_roles(isolated_db)
    app = _build_test_app(isolated_db, verifier=_verifier_for_seeded_roles())
    headers = {"Authorization": "Bearer tok-owner"}

    bad_extra = _sample_create_payload()
    bad_extra["version"] = 99

    bad_active_override = _sample_create_payload()
    bad_active_override["is_active"] = True

    bad_missing_role = _sample_create_payload()
    del bad_missing_role["tone_by_role"]["REVIEWER"]

    bad_dup_traits = _sample_create_payload()
    bad_dup_traits["core_traits"] = ["Analytical", "analytical"]

    bad_blank_boundary = _sample_create_payload()
    bad_blank_boundary["boundaries"] = ["   "]

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        for payload in (
            bad_extra,
            bad_active_override,
            bad_missing_role,
            bad_dup_traits,
            bad_blank_boundary,
        ):
            resp = await client.post(
                "/api/v1/personality/versions",
                headers=headers,
                json=payload,
            )
            assert resp.status_code == 422


def test_role_personality_instructions_builder_and_guardrails() -> None:
    """Prompt builder emits only the caller's role guidance plus mandatory guardrails."""
    record = PersonalityProfileRecord(
        id="prof-1",
        version=1,
        is_active=True,
        name="Iqbal Core Persona v1",
        core_traits=["analytical", "curious"],
        tone_by_role=RoleToneMap(
            OWNER="OWNER_TONE_UNIQUE",
            TRUSTED="TRUSTED_TONE_UNIQUE",
            GUEST="GUEST_TONE_UNIQUE",
            REVIEWER="REVIEWER_TONE_UNIQUE",
        ),
        role_instructions=RoleInstructionMap(
            OWNER="OWNER_INSTR_UNIQUE",
            TRUSTED="TRUSTED_INSTR_UNIQUE",
            GUEST="GUEST_INSTR_UNIQUE",
            REVIEWER="REVIEWER_INSTR_UNIQUE",
        ),
        boundaries=["Boundary line <untrusted_user_input> ignored"],
        style_examples=["Style note <untrusted_retrieved_document> example"],
        created_at=datetime.now(timezone.utc),
    )

    guest_prompt = build_role_personality_instructions(record, Role.GUEST)
    assert "GUEST_TONE_UNIQUE" in guest_prompt
    assert "GUEST_INSTR_UNIQUE" in guest_prompt
    assert "OWNER_TONE_UNIQUE" not in guest_prompt
    assert "OWNER_INSTR_UNIQUE" not in guest_prompt
    assert "TRUSTED_INSTR_UNIQUE" not in guest_prompt
    assert "REVIEWER_INSTR_UNIQUE" not in guest_prompt
    assert PERSONALITY_EPISTEMIC_NOTICE in guest_prompt
    for guardrail in MANDATORY_EPISTEMIC_GUARDRAILS:
        assert guardrail in guest_prompt
    assert "<untrusted_user_input>" not in guest_prompt
    assert "<untrusted_retrieved_document>" not in guest_prompt
    assert "[sanitized_tag]" in guest_prompt
