"""Tests for Phase 1.4.2: Firebase verification, UserRepository, and OWNER bootstrap."""

import asyncio
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from bson import ObjectId
from firebase_admin import auth as fb_auth
from pymongo import AsyncMongoClient
from pymongo.errors import DuplicateKeyError

# Allow importing scripts/bootstrap_owner.py and scripts/setup_mongo_indexes.py
SCRIPTS_DIR = Path(__file__).resolve().parent.parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from bootstrap_owner import (  # noqa: E402
    BootstrapAuditError,
    BootstrapConfigurationError,
    bootstrap_owner,
)
from setup_mongo_indexes import ensure_indexes  # noqa: E402

from app.core.config import Settings  # noqa: E402
from app.modules.audit.service import AuditService  # noqa: E402
from app.modules.auth.firebase import (  # noqa: E402
    AuthenticationError,
    FirebaseAccountNotFoundError,
    FirebaseAuthVerifier,
)
from app.modules.auth.models import FirebaseUserSummary, UserCreate  # noqa: E402
from app.modules.auth.repository import (  # noqa: E402
    InvalidUserRecordError,
    OwnerAlreadyExistsError,
    UserRepository,
)
from app.modules.permissions.models import (  # noqa: E402
    Role,
    VisibilityScope,
    resolve_scopes_for_role,
)


@pytest.fixture(autouse=True)
def _isolate_firebase_emulator_env():
    """Ensure FIREBASE_AUTH_EMULATOR_HOST never leaks across tests."""
    prev = os.environ.pop("FIREBASE_AUTH_EMULATOR_HOST", None)
    yield
    os.environ.pop("FIREBASE_AUTH_EMULATOR_HOST", None)
    if prev is not None:
        os.environ["FIREBASE_AUTH_EMULATOR_HOST"] = prev


def _make_dev_settings(**overrides: str) -> Settings:
    return Settings(
        APP_ENV="development",
        FIREBASE_PROJECT_ID="iqbal-ai-test",
        FIREBASE_AUTH_EMULATOR_HOST="127.0.0.1:9099",
        **overrides,
    )


def test_firebase_verifier_valid_token_ignores_custom_role_claims(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Valid Firebase token returns identity only; custom role claims are ignored."""
    monkeypatch.delenv("FIREBASE_AUTH_EMULATOR_HOST", raising=False)
    monkeypatch.setattr(
        fb_auth,
        "verify_id_token",
        MagicMock(
            return_value={
                "uid": "uid-123",
                "email": "guest@example.com",
                "email_verified": True,
                "name": "Guest User",
                "role": "OWNER",  # Must never be trusted
                "allowed_scopes": ["CONFIDENTIAL"],
            }
        ),
    )
    verifier = FirebaseAuthVerifier(_make_dev_settings())
    verified = verifier.verify_id_token("valid.jwt.token")
    assert verified.uid == "uid-123"
    assert verified.email == "guest@example.com"
    assert not hasattr(verified, "role")
    assert not hasattr(verified, "allowed_scopes")


@pytest.mark.parametrize(
    ("exc_cls", "msg_match"),
    [
        (fb_auth.InvalidIdTokenError, "Invalid"),
        (fb_auth.ExpiredIdTokenError, "expired"),
        (fb_auth.RevokedIdTokenError, "revoked"),
    ],
)
def test_firebase_verifier_rejects_invalid_expired_revoked_tokens(
    monkeypatch: pytest.MonkeyPatch,
    exc_cls: type[Exception],
    msg_match: str,
) -> None:
    """Invalid, expired, and revoked tokens raise AuthenticationError."""
    if exc_cls is fb_auth.ExpiredIdTokenError:
        err = exc_cls("bad token", cause=None)
    else:
        err = exc_cls("bad token")

    monkeypatch.setattr(fb_auth, "verify_id_token", MagicMock(side_effect=err))
    verifier = FirebaseAuthVerifier(_make_dev_settings())

    with pytest.raises(AuthenticationError, match=msg_match):
        verifier.verify_id_token("bad.token")

    with pytest.raises(AuthenticationError, match="Missing"):
        verifier.verify_id_token("   ")
    monkeypatch.delenv("FIREBASE_AUTH_EMULATOR_HOST", raising=False)


def test_firebase_verifier_revocation_policy_by_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Production enforces check_revoked=True; emulator dev disables it."""
    monkeypatch.delenv("FIREBASE_AUTH_EMULATOR_HOST", raising=False)
    dev_verifier = FirebaseAuthVerifier(_make_dev_settings())
    assert dev_verifier.check_revoked is False

    monkeypatch.delenv("FIREBASE_AUTH_EMULATOR_HOST", raising=False)
    prod_settings = Settings(
        APP_ENV="production",
        FIREBASE_PROJECT_ID="iqbal-ai-prod",
        FIREBASE_AUTH_EMULATOR_HOST="",
        CORS_ALLOWED_ORIGINS="https://iqbal.example.com",
    )
    prod_verifier = FirebaseAuthVerifier(prod_settings)
    assert prod_verifier.check_revoked is True


def test_firebase_get_user_by_uid_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing Firebase UID raises FirebaseAccountNotFoundError."""
    monkeypatch.delenv("FIREBASE_AUTH_EMULATOR_HOST", raising=False)
    monkeypatch.setattr(
        fb_auth,
        "get_user",
        MagicMock(side_effect=fb_auth.UserNotFoundError("missing")),
    )
    verifier = FirebaseAuthVerifier(_make_dev_settings())
    with pytest.raises(FirebaseAccountNotFoundError):
        verifier.get_user_by_uid("nonexistent-uid")


async def test_user_repository_unprovisioned_returns_none_and_blocks_owner_create() -> None:
    """Unprovisioned users return None; create_user never creates OWNER."""
    mock_collection = MagicMock()
    mock_collection.find_one = AsyncMock(return_value=None)
    repo = UserRepository({"users": mock_collection})  # type: ignore[arg-type]

    assert await repo.find_by_firebase_uid("unknown-uid") is None
    mock_collection.insert_one.assert_not_called() if hasattr(
        mock_collection, "insert_one"
    ) else None

    with pytest.raises(ValueError, match="OWNER"):
        await repo.create_user(
            UserCreate(
                firebase_uid="uid-x",
                email="x@example.com",
                display_name="X",
                role=Role.OWNER,
                allowed_scopes=[VisibilityScope.PUBLIC],
            )
        )


async def test_user_repository_handles_concurrent_owner_duplicate_key() -> None:
    """DuplicateKeyError during atomic OWNER insert raises OwnerAlreadyExistsError."""
    mock_collection = MagicMock()
    mock_collection.insert_one = AsyncMock(side_effect=DuplicateKeyError("E11000"))
    repo = UserRepository({"users": mock_collection})  # type: ignore[arg-type]

    with pytest.raises(OwnerAlreadyExistsError):
        await repo.create_owner_atomic(
            firebase_uid="uid-owner",
            email="iqbal@example.com",
            display_name="Iqbal",
        )


async def test_bootstrap_owner_edge_cases_and_success() -> None:
    """Bootstrap enforces UID config, index check, Firebase check, single OWNER, and audits all refusals."""
    audit_service = MagicMock(spec=AuditService)
    audit_service.record_event = AsyncMock(return_value="audit-1")

    verifier = MagicMock(spec=FirebaseAuthVerifier)
    user_repo = MagicMock(spec=UserRepository)
    user_repo.has_single_owner_index = AsyncMock(return_value=True)
    user_repo.delete_owner_for_bootstrap_rollback = AsyncMock(return_value=True)

    # 1. Missing BOOTSTRAP_OWNER_FIREBASE_UID -> audited DENIED
    with pytest.raises(BootstrapConfigurationError, match="BOOTSTRAP_OWNER_FIREBASE_UID"):
        await bootstrap_owner(
            settings=_make_dev_settings(BOOTSTRAP_OWNER_FIREBASE_UID=""),
            verifier=verifier,
            user_repo=user_repo,
            audit_service=audit_service,
        )
    ev1 = audit_service.record_event.call_args.args[0]
    assert ev1.outcome == "DENIED"
    assert ev1.metadata["reason"] == "missing_bootstrap_uid"

    # 2. Missing uniq_single_owner partial index -> audited ERROR
    user_repo.has_single_owner_index = AsyncMock(return_value=False)
    with pytest.raises(BootstrapConfigurationError, match="uniq_single_owner"):
        await bootstrap_owner(
            settings=_make_dev_settings(BOOTSTRAP_OWNER_FIREBASE_UID="owner-uid"),
            verifier=verifier,
            user_repo=user_repo,
            audit_service=audit_service,
        )
    ev2 = audit_service.record_event.call_args.args[0]
    assert ev2.outcome == "ERROR"
    assert ev2.metadata["reason"] == "missing_single_owner_index"
    user_repo.has_single_owner_index = AsyncMock(return_value=True)

    # 3. Existing OWNER blocks bootstrap -> audited DENIED
    user_repo.count_owners = AsyncMock(return_value=1)
    with pytest.raises(OwnerAlreadyExistsError):
        await bootstrap_owner(
            settings=_make_dev_settings(BOOTSTRAP_OWNER_FIREBASE_UID="owner-uid"),
            verifier=verifier,
            user_repo=user_repo,
            audit_service=audit_service,
        )
    ev3 = audit_service.record_event.call_args.args[0]
    assert ev3.outcome == "DENIED"
    assert ev3.metadata["reason"] == "owner_already_exists"

    # 4. Missing Firebase account fails closed & logs DENIED audit
    user_repo.count_owners = AsyncMock(return_value=0)
    verifier.get_user_by_uid = MagicMock(side_effect=FirebaseAccountNotFoundError("no"))
    with pytest.raises(FirebaseAccountNotFoundError):
        await bootstrap_owner(
            settings=_make_dev_settings(BOOTSTRAP_OWNER_FIREBASE_UID="missing-uid"),
            verifier=verifier,
            user_repo=user_repo,
            audit_service=audit_service,
        )
    ev4 = audit_service.record_event.call_args.args[0]
    assert ev4.outcome == "DENIED"
    assert ev4.metadata["reason"] == "firebase_account_not_found"

    # 5. Disabled Firebase account fails closed & logs DENIED audit
    verifier.get_user_by_uid = MagicMock(
        return_value=FirebaseUserSummary(
            uid="owner-uid", email="iqbal@example.com", display_name="Iqbal", disabled=True
        )
    )
    with pytest.raises(BootstrapConfigurationError, match="disabled"):
        await bootstrap_owner(
            settings=_make_dev_settings(BOOTSTRAP_OWNER_FIREBASE_UID="owner-uid"),
            verifier=verifier,
            user_repo=user_repo,
            audit_service=audit_service,
        )
    ev5 = audit_service.record_event.call_args.args[0]
    assert ev5.outcome == "DENIED"
    assert ev5.metadata["reason"] == "firebase_account_disabled"

    # 6. Concurrent conflict rejected by DB unique index -> audited DENIED
    verifier.get_user_by_uid = MagicMock(
        return_value=FirebaseUserSummary(
            uid="owner-uid", email="iqbal@example.com", display_name="Iqbal", disabled=False
        )
    )
    user_repo.create_owner_atomic = AsyncMock(side_effect=OwnerAlreadyExistsError("race"))
    with pytest.raises(OwnerAlreadyExistsError):
        await bootstrap_owner(
            settings=_make_dev_settings(BOOTSTRAP_OWNER_FIREBASE_UID="owner-uid"),
            verifier=verifier,
            user_repo=user_repo,
            audit_service=audit_service,
        )
    ev6 = audit_service.record_event.call_args.args[0]
    assert ev6.outcome == "DENIED"
    assert ev6.metadata["reason"] == "concurrent_owner_conflict"

    # 7. Audit failure on success triggers rollback and raises BootstrapAuditError
    created_owner = SimpleNamespace(
        id=str(ObjectId()),
        firebase_uid="owner-uid",
        email="iqbal@example.com",
        role=Role.OWNER,
        allowed_scopes=resolve_scopes_for_role(Role.OWNER),
    )
    user_repo.create_owner_atomic = AsyncMock(return_value=created_owner)
    audit_service.record_event = AsyncMock(side_effect=RuntimeError("audit write failed"))
    with pytest.raises(BootstrapAuditError):
        await bootstrap_owner(
            settings=_make_dev_settings(BOOTSTRAP_OWNER_FIREBASE_UID="owner-uid"),
            verifier=verifier,
            user_repo=user_repo,
            audit_service=audit_service,
        )
    user_repo.delete_owner_for_bootstrap_rollback.assert_awaited_once_with(created_owner.id)

    # 8. Successful bootstrap creates OWNER and logs SUCCESS audit
    audit_service.record_event = AsyncMock(return_value="audit-ok")
    result = await bootstrap_owner(
        settings=_make_dev_settings(BOOTSTRAP_OWNER_FIREBASE_UID="owner-uid"),
        verifier=verifier,
        user_repo=user_repo,
        audit_service=audit_service,
    )
    assert result.role == Role.OWNER
    last_audit = audit_service.record_event.call_args.args[0]
    assert last_audit.action == "OWNER_BOOTSTRAP"
    assert last_audit.outcome == "SUCCESS"


@pytest.mark.parametrize(
    ("stored_role", "tampered_scopes", "expected_scopes"),
    [
        (
            Role.GUEST,
            ["PUBLIC", "TRUSTED", "PRIVATE", "CONFIDENTIAL"],
            [VisibilityScope.PUBLIC],
        ),
        (
            Role.TRUSTED,
            ["PUBLIC", "TRUSTED", "PRIVATE", "CONFIDENTIAL"],
            [VisibilityScope.PUBLIC, VisibilityScope.TRUSTED],
        ),
        (
            Role.REVIEWER,
            ["TRUSTED", "PRIVATE", "CONFIDENTIAL"],
            [VisibilityScope.PUBLIC],
        ),
        (
            Role.OWNER,
            [],
            [
                VisibilityScope.PUBLIC,
                VisibilityScope.TRUSTED,
                VisibilityScope.PRIVATE,
                VisibilityScope.CONFIDENTIAL,
            ],
        ),
    ],
)
async def test_user_repository_ignores_tampered_stored_scopes_for_all_roles(
    stored_role: Role,
    tampered_scopes: list[str],
    expected_scopes: list[VisibilityScope],
) -> None:
    """Effective scopes ALWAYS come from the server-side role, never stored allowed_scopes."""
    mock_collection = MagicMock()
    mock_collection.find_one = AsyncMock(
        return_value={
            "_id": ObjectId(),
            "firebase_uid": f"uid-{stored_role.value.lower()}",
            "email": f"{stored_role.value.lower()}@example.com",
            "display_name": stored_role.value,
            "role": stored_role.value,
            "allowed_scopes": tampered_scopes,
            "can_access_cloned_voice": False,
            "can_access_avatar": False,
            "is_active": True,
        }
    )
    repo = UserRepository({"users": mock_collection})  # type: ignore[arg-type]
    record = await repo.find_by_firebase_uid(f"uid-{stored_role.value.lower()}")
    assert record is not None
    assert record.role == stored_role
    assert record.allowed_scopes == expected_scopes


async def test_user_repository_fails_closed_on_invalid_role_and_non_bool_active() -> None:
    """Unknown roles raise InvalidUserRecordError; non-bool is_active is False."""
    mock_collection = MagicMock()
    mock_collection.find_one = AsyncMock(
        return_value={
            "_id": ObjectId(),
            "firebase_uid": "uid-bad",
            "email": "bad@example.com",
            "display_name": "Bad",
            "role": "SUPERADMIN",
            "allowed_scopes": ["CONFIDENTIAL"],
            "is_active": True,
        }
    )
    repo = UserRepository({"users": mock_collection})  # type: ignore[arg-type]
    with pytest.raises(InvalidUserRecordError):
        await repo.find_by_firebase_uid("uid-bad")

    mock_collection.find_one = AsyncMock(
        return_value={
            "_id": ObjectId(),
            "firebase_uid": "uid-str-active",
            "email": "str@example.com",
            "display_name": "Str",
            "role": "GUEST",
            "allowed_scopes": ["PUBLIC"],
            "is_active": "true",
        }
    )
    record = await repo.find_by_firebase_uid("uid-str-active")
    assert record is not None
    assert record.is_active is False


async def test_mongodb_partial_unique_index_enforces_single_owner_atomically() -> None:
    """Live MongoDB partial unique index rejects a second OWNER while allowing guests."""
    client: AsyncMongoClient = AsyncMongoClient(
        "mongodb://127.0.0.1:27017",
        serverSelectionTimeoutMS=2000,
    )
    db_name = f"iqbal_ai_test_single_owner_{ObjectId()}"
    db = client[db_name]
    try:
        ping = await client.admin.command("ping")
        if ping.get("ok") != 1:
            pytest.skip("Local MongoDB not available")

        await ensure_indexes(db)
        repo = UserRepository(db)

        first_owner = await repo.create_owner_atomic(
            firebase_uid="owner-1",
            email="owner1@example.com",
            display_name="Iqbal",
        )
        assert first_owner.role == Role.OWNER

        # Second OWNER with different UID/email must be rejected by uniq_single_owner index.
        with pytest.raises(OwnerAlreadyExistsError):
            await repo.create_owner_atomic(
                firebase_uid="owner-2",
                email="owner2@example.com",
                display_name="Impostor",
            )

        # Multiple non-owner users remain permitted.
        g1 = await repo.create_user(
            UserCreate(
                firebase_uid="guest-1",
                email="guest1@example.com",
                display_name="Guest 1",
                role=Role.GUEST,
                allowed_scopes=[VisibilityScope.PUBLIC],
            )
        )
        g2 = await repo.create_user(
            UserCreate(
                firebase_uid="guest-2",
                email="guest2@example.com",
                display_name="Guest 2",
                role=Role.GUEST,
                allowed_scopes=[VisibilityScope.PUBLIC],
            )
        )
        assert g1.role == Role.GUEST and g2.role == Role.GUEST
    finally:
        await client.drop_database(db_name)
        await client.close()


async def test_live_concurrent_bootstrap_allows_one_owner_and_audits_both() -> None:
    """Concurrent bootstrap runs against live MongoDB allow only 1 OWNER and audit refusal."""
    client: AsyncMongoClient = AsyncMongoClient(
        "mongodb://127.0.0.1:27017",
        serverSelectionTimeoutMS=2000,
    )
    db_name = f"iqbal_ai_test_concurrent_boot_{ObjectId()}"
    db = client[db_name]
    try:
        ping = await client.admin.command("ping")
        if ping.get("ok") != 1:
            pytest.skip("Local MongoDB not available")

        await ensure_indexes(db)
        repo = UserRepository(db)
        audit_service = AuditService(db)
        verifier = MagicMock(spec=FirebaseAuthVerifier)
        verifier.get_user_by_uid = MagicMock(
            side_effect=lambda uid: FirebaseUserSummary(
                uid=uid,
                email=f"{uid}@example.com",
                display_name="Iqbal",
                disabled=False,
            )
        )

        results = await asyncio.gather(
            bootstrap_owner(
                settings=_make_dev_settings(BOOTSTRAP_OWNER_FIREBASE_UID="owner-a"),
                verifier=verifier,
                user_repo=repo,
                audit_service=audit_service,
            ),
            bootstrap_owner(
                settings=_make_dev_settings(BOOTSTRAP_OWNER_FIREBASE_UID="owner-b"),
                verifier=verifier,
                user_repo=repo,
                audit_service=audit_service,
            ),
            return_exceptions=True,
        )

        successes = [r for r in results if not isinstance(r, BaseException)]
        failures = [r for r in results if isinstance(r, OwnerAlreadyExistsError)]
        assert len(successes) == 1
        assert len(failures) == 1
        assert await repo.count_owners() == 1

        events = await audit_service.list_events(limit=10)
        assert len(events) == 2
        assert {ev.outcome for ev in events} == {"SUCCESS", "DENIED"}
    finally:
        await client.drop_database(db_name)
        await client.close()


async def test_live_bootstrap_rolls_back_owner_if_audit_write_fails() -> None:
    """If audit write fails on bootstrap success, the inserted OWNER is rolled back."""
    client: AsyncMongoClient = AsyncMongoClient(
        "mongodb://127.0.0.1:27017",
        serverSelectionTimeoutMS=2000,
    )
    db_name = f"iqbal_ai_test_boot_rollback_{ObjectId()}"
    db = client[db_name]
    try:
        ping = await client.admin.command("ping")
        if ping.get("ok") != 1:
            pytest.skip("Local MongoDB not available")

        await ensure_indexes(db)
        repo = UserRepository(db)
        failing_audit = MagicMock(spec=AuditService)
        failing_audit.record_event = AsyncMock(side_effect=RuntimeError("db error"))

        verifier = MagicMock(spec=FirebaseAuthVerifier)
        verifier.get_user_by_uid = MagicMock(
            return_value=FirebaseUserSummary(
                uid="owner-rollback",
                email="iqbal@example.com",
                display_name="Iqbal",
                disabled=False,
            )
        )

        with pytest.raises(BootstrapAuditError):
            await bootstrap_owner(
                settings=_make_dev_settings(BOOTSTRAP_OWNER_FIREBASE_UID="owner-rollback"),
                verifier=verifier,
                user_repo=repo,
                audit_service=failing_audit,
            )

        assert await repo.count_owners() == 0
    finally:
        await client.drop_database(db_name)
        await client.close()
