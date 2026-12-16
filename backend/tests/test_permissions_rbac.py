"""Tests for Milestone 1.4.3: RBAC, visibility scopes, ownership/sharing, and audit sanitization."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from bson import ObjectId
from fastapi import Depends

from app.core.config import Settings
from app.main import create_app
from app.modules.audit.service import AuditService
from app.modules.auth.dependencies import get_firebase_verifier, get_user_repository
from app.modules.auth.firebase import AuthenticationError, FirebaseAuthVerifier
from app.modules.auth.models import AuthenticatedUser, VerifiedFirebaseToken
from app.modules.auth.repository import UserRepository
from app.modules.permissions.dependencies import (
    require_audit_read_access,
    require_roles,
    require_scopes,
)
from app.modules.permissions.models import (
    AttachmentAccessResource,
    CitationAccessResource,
    ConversationAccessResource,
    ConversationAction,
    MessageAccessResource,
    Role,
    VisibilityScope,
    resolve_scopes_for_role,
)
from app.modules.permissions.service import (
    AuthorizationError,
    assert_scope_access,
    build_conversation_access_filter,
    build_message_access_filter,
    build_scope_filter,
    can_access_attachment,
    can_access_citation,
    can_access_conversation,
    can_access_message,
    can_access_scope,
    can_modify_conversation_sharing,
    filter_authorized_attachments,
    filter_authorized_citations,
    get_effective_scopes,
    has_role,
    is_scope_no_more_restrictive,
    reject_protected_field_updates,
)


def _make_user(
    *,
    user_id: str,
    role: Role,
    tampered_scopes: tuple[VisibilityScope, ...] | None = None,
) -> AuthenticatedUser:
    scopes = (
        tampered_scopes
        if tampered_scopes is not None
        else tuple(resolve_scopes_for_role(role))
    )
    return AuthenticatedUser(
        id=user_id,
        firebase_uid=f"fb-{user_id}",
        email=f"{user_id}@example.com",
        display_name=user_id,
        role=role,
        allowed_scopes=scopes,
    )


@pytest.mark.parametrize(
    ("role", "expected_allowed", "expected_denied"),
    [
        (
            Role.OWNER,
            [
                VisibilityScope.PUBLIC,
                VisibilityScope.TRUSTED,
                VisibilityScope.PRIVATE,
                VisibilityScope.CONFIDENTIAL,
            ],
            [],
        ),
        (
            Role.TRUSTED,
            [VisibilityScope.PUBLIC, VisibilityScope.TRUSTED],
            [VisibilityScope.PRIVATE, VisibilityScope.CONFIDENTIAL],
        ),
        (
            Role.GUEST,
            [VisibilityScope.PUBLIC],
            [
                VisibilityScope.TRUSTED,
                VisibilityScope.PRIVATE,
                VisibilityScope.CONFIDENTIAL,
            ],
        ),
        (
            Role.REVIEWER,
            [VisibilityScope.PUBLIC],
            [
                VisibilityScope.TRUSTED,
                VisibilityScope.PRIVATE,
                VisibilityScope.CONFIDENTIAL,
            ],
        ),
    ],
)
def test_role_scope_matrix_and_tampered_user_scopes(
    role: Role,
    expected_allowed: list[VisibilityScope],
    expected_denied: list[VisibilityScope],
) -> None:
    """Every role permits only its policy scopes even if user.allowed_scopes is tampered."""
    user = _make_user(
        user_id=f"u-{role.value}",
        role=role,
        tampered_scopes=(
            VisibilityScope.PUBLIC,
            VisibilityScope.TRUSTED,
            VisibilityScope.PRIVATE,
            VisibilityScope.CONFIDENTIAL,
        ),
    )

    assert get_effective_scopes(user) == frozenset(expected_allowed)
    for scope in expected_allowed:
        assert can_access_scope(user, scope) is True
        assert_scope_access(user, scope)

    for scope in expected_denied:
        assert can_access_scope(user, scope) is False
        with pytest.raises(AuthorizationError):
            assert_scope_access(user, scope)

    assert can_access_scope(user, "NOT_A_REAL_SCOPE") is False


def test_missing_auth_context_fails_closed() -> None:
    """None user is denied for all roles, scopes, conversations, and messages."""
    conv = ConversationAccessResource(
        id="c1",
        user_id="u1",
        visibility_scope=VisibilityScope.PUBLIC,
    )
    msg = MessageAccessResource(
        id="m1",
        conversation_id="c1",
        user_id="u1",
        visibility_scope=VisibilityScope.PUBLIC,
    )

    assert get_effective_scopes(None) == frozenset()
    assert has_role(None, [Role.GUEST]) is False
    assert can_access_scope(None, VisibilityScope.PUBLIC) is False
    assert can_access_conversation(None, conv, ConversationAction.READ) is False
    assert can_access_message(None, msg, conv, ConversationAction.READ) is False
    assert can_modify_conversation_sharing(None, conv, "u2") is False


def test_empty_require_guards_fail_at_registration() -> None:
    """require_roles() and require_scopes() refuse empty definitions."""
    with pytest.raises(ValueError, match="at least one role"):
        require_roles()
    with pytest.raises(ValueError, match="at least one visibility scope"):
        require_scopes()


async def test_require_roles_and_scopes_http_enforcement() -> None:
    """HTTP dependencies enforce server-side roles/scopes and ignore forged headers."""
    verifier = MagicMock(spec=FirebaseAuthVerifier)
    mock_collection = MagicMock()

    user_repo = UserRepository({"users": mock_collection})  # type: ignore[arg-type]
    settings = Settings(
        APP_ENV="development",
        FIREBASE_PROJECT_ID="iqbal-ai-test",
        FIREBASE_AUTH_EMULATOR_HOST="",
    )
    app = create_app(settings_override=settings)
    app.dependency_overrides[get_firebase_verifier] = lambda: verifier
    app.dependency_overrides[get_user_repository] = lambda: user_repo

    @app.get("/api/v1/test-owner-only")
    async def owner_only(
        user: AuthenticatedUser = Depends(require_roles(Role.OWNER)),
    ) -> dict[str, str]:
        return {"role": user.role.value}

    @app.get("/api/v1/test-private-scope")
    async def private_scope(
        user: AuthenticatedUser = Depends(require_scopes(VisibilityScope.PRIVATE)),
    ) -> dict[str, str]:
        return {"role": user.role.value}

    @app.get("/api/v1/test-audit-guard")
    async def audit_guard(
        user: AuthenticatedUser = Depends(require_audit_read_access),
    ) -> dict[str, str]:
        return {"role": user.role.value}

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        # 1. Missing token -> 401
        r_missing = await client.get("/api/v1/test-owner-only")
        assert r_missing.status_code == 401

        # 2. Invalid token -> 401
        verifier.verify_id_token = MagicMock(
            side_effect=AuthenticationError("bad token")
        )
        r_bad_tok = await client.get(
            "/api/v1/test-owner-only",
            headers={"Authorization": "Bearer bad.jwt"},
        )
        assert r_bad_tok.status_code == 401

        # 3. Valid token for TRUSTED user, even with forged OWNER headers -> 403
        verifier.verify_id_token = MagicMock(
            return_value=VerifiedFirebaseToken(uid="uid-trusted", email="t@example.com")
        )
        mock_collection.find_one = AsyncMock(
            return_value={
                "_id": ObjectId(),
                "firebase_uid": "uid-trusted",
                "email": "t@example.com",
                "display_name": "Trusted",
                "role": "TRUSTED",
                "allowed_scopes": ["PUBLIC", "TRUSTED", "PRIVATE", "CONFIDENTIAL"],
                "is_active": True,
            }
        )
        forged_headers = {
            "Authorization": "Bearer valid.jwt",
            "X-User-Role": "OWNER",
            "X-Allowed-Scopes": "PUBLIC,TRUSTED,PRIVATE,CONFIDENTIAL",
        }
        assert (
            await client.get("/api/v1/test-owner-only", headers=forged_headers)
        ).status_code == 403
        assert (
            await client.get("/api/v1/test-private-scope", headers=forged_headers)
        ).status_code == 403
        assert (
            await client.get("/api/v1/test-audit-guard", headers=forged_headers)
        ).status_code == 403

        # 4. REVIEWER allowed on audit guard, denied on private scope and owner-only
        mock_collection.find_one = AsyncMock(
            return_value={
                "_id": ObjectId(),
                "firebase_uid": "uid-rev",
                "email": "r@example.com",
                "display_name": "Reviewer",
                "role": "REVIEWER",
                "is_active": True,
            }
        )
        assert (
            await client.get("/api/v1/test-audit-guard", headers=forged_headers)
        ).status_code == 200
        assert (
            await client.get("/api/v1/test-private-scope", headers=forged_headers)
        ).status_code == 403

        # 5. OWNER allowed on all three
        mock_collection.find_one = AsyncMock(
            return_value={
                "_id": ObjectId(),
                "firebase_uid": "uid-owner",
                "email": "o@example.com",
                "display_name": "Iqbal",
                "role": "OWNER",
                "is_active": True,
            }
        )
        assert (
            await client.get("/api/v1/test-owner-only", headers=forged_headers)
        ).status_code == 200
        assert (
            await client.get("/api/v1/test-private-scope", headers=forged_headers)
        ).status_code == 200
        assert (
            await client.get("/api/v1/test-audit-guard", headers=forged_headers)
        ).status_code == 200


def test_conversation_ownership_sharing_and_mutation_protections() -> None:
    """Ownership and sharing are enforced independently from visibility_scope."""
    system_owner = _make_user(user_id="iqbal", role=Role.OWNER)
    alice = _make_user(user_id="alice", role=Role.TRUSTED)
    bob = _make_user(user_id="bob", role=Role.TRUSTED)
    guest_shared = _make_user(user_id="guest-1", role=Role.GUEST)

    alices_public_conv = ConversationAccessResource(
        id="conv-1",
        user_id="alice",
        shared_with_user_ids=("bob",),
        visibility_scope=VisibilityScope.PUBLIC,
    )
    alices_trusted_conv = ConversationAccessResource(
        id="conv-2",
        user_id="alice",
        shared_with_user_ids=("guest-1",),
        visibility_scope=VisibilityScope.TRUSTED,
    )
    charlie = _make_user(user_id="charlie", role=Role.TRUSTED)

    # Conversation owner can READ, WRITE, DELETE, MANAGE_SHARING, but not CHANGE_OWNERSHIP
    assert can_access_conversation(alice, alices_public_conv, ConversationAction.READ) is True
    assert can_access_conversation(alice, alices_public_conv, ConversationAction.WRITE) is True
    assert can_access_conversation(alice, alices_public_conv, ConversationAction.DELETE) is True
    assert (
        can_access_conversation(alice, alices_public_conv, ConversationAction.MANAGE_SHARING)
        is True
    )
    assert (
        can_access_conversation(
            alice, alices_public_conv, ConversationAction.CHANGE_OWNERSHIP
        )
        is False
    )

    # Explicitly shared user (bob) has READ only — cannot WRITE, DELETE, or MANAGE_SHARING
    assert can_access_conversation(bob, alices_public_conv, ConversationAction.READ) is True
    assert can_access_conversation(bob, alices_public_conv, ConversationAction.WRITE) is False
    assert can_access_conversation(bob, alices_public_conv, ConversationAction.DELETE) is False
    assert can_modify_conversation_sharing(bob, alices_public_conv, "bob") is False

    # Unshared user (charlie) with matching PUBLIC/TRUSTED scope is DENIED
    assert can_access_conversation(charlie, alices_public_conv, ConversationAction.READ) is False
    assert can_access_conversation(charlie, alices_trusted_conv, ConversationAction.READ) is False
    assert can_modify_conversation_sharing(charlie, alices_public_conv, "charlie") is False

    # Shared GUEST user lacking TRUSTED scope cannot read TRUSTED conversation
    assert (
        can_access_conversation(guest_shared, alices_trusted_conv, ConversationAction.READ)
        is False
    )

    # System OWNER can read/write/delete/manage sharing across all conversations
    assert (
        can_access_conversation(system_owner, alices_trusted_conv, ConversationAction.READ)
        is True
    )
    assert (
        can_access_conversation(
            system_owner, alices_trusted_conv, ConversationAction.CHANGE_OWNERSHIP
        )
        is False
    )

    # Protected client mutation fields are rejected
    for forbidden_key in [
        "user_id",
        "owner_user_id",
        "shared_with_user_ids",
        "role",
        "allowed_scopes",
    ]:
        with pytest.raises(AuthorizationError):
            reject_protected_field_updates({"title": "New Title", forbidden_key: "tamper"})
    reject_protected_field_updates({"title": "Valid Title"})


def test_cross_user_message_citation_attachment_and_filters() -> None:
    """Messages, citations, attachments, and DB filters enforce scope + ownership/sharing."""
    system_owner = _make_user(user_id="iqbal", role=Role.OWNER)
    alice = _make_user(user_id="alice", role=Role.TRUSTED)
    bob = _make_user(user_id="bob", role=Role.TRUSTED)
    charlie = _make_user(user_id="charlie", role=Role.GUEST)

    conv = ConversationAccessResource(
        id="conv-1",
        user_id="alice",
        shared_with_user_ids=("bob",),
        visibility_scope=VisibilityScope.TRUSTED,
    )
    pub_cit = CitationAccessResource(
        document_id="d1",
        chunk_id="ch1",
        title="Public Bio",
        visibility_scope=VisibilityScope.TRUSTED,
    )
    priv_cit = CitationAccessResource(
        document_id="d2",
        chunk_id="ch2",
        title="Private Notes",
        visibility_scope=VisibilityScope.PRIVATE,
    )
    trusted_att = AttachmentAccessResource(
        attachment_id="a1",
        filename="notes.txt",
        visibility_scope=VisibilityScope.TRUSTED,
    )
    conf_att = AttachmentAccessResource(
        attachment_id="a2",
        filename="secret.pdf",
        visibility_scope=VisibilityScope.CONFIDENTIAL,
    )
    msg = MessageAccessResource(
        id="msg-1",
        conversation_id="conv-1",
        user_id="alice",
        shared_with_user_ids=("bob",),
        visibility_scope=VisibilityScope.TRUSTED,
        citations=(pub_cit, priv_cit),
        attachments=(trusted_att, conf_att),
    )

    # Unshared user (charlie) denied on message, citation, and attachment
    assert can_access_message(charlie, msg, conv) is False
    assert can_access_citation(charlie, pub_cit, msg, conv) is False
    assert can_access_attachment(charlie, trusted_att, msg, conv) is False
    assert filter_authorized_citations(charlie, msg, conv) == []
    assert filter_authorized_attachments(charlie, msg, conv) == []

    # Shared TRUSTED user (bob) sees TRUSTED citation, never PRIVATE citation
    assert can_access_message(bob, msg, conv) is True
    assert filter_authorized_citations(bob, msg, conv) == [pub_cit]
    assert filter_authorized_attachments(bob, msg, conv) == [trusted_att]

    # System OWNER cannot read a PRIVATE citation inside a weaker TRUSTED message
    # (citation must satisfy SCOPE_RANK[citation] <= SCOPE_RANK[message])
    assert filter_authorized_citations(system_owner, msg, conv) == [pub_cit]
    assert filter_authorized_attachments(system_owner, msg, conv) == [
        trusted_att,
        conf_att,
    ]

    # PUBLIC citation inside TRUSTED / PRIVATE / CONFIDENTIAL messages IS allowed for authorized viewers,
    # whereas PRIVATE citation in a PUBLIC message is rejected even for OWNER.
    public_cit = CitationAccessResource(
        document_id="d-pub",
        chunk_id="ch-pub",
        title="Public Bio",
        visibility_scope=VisibilityScope.PUBLIC,
    )
    private_msg = MessageAccessResource(
        id="msg-priv",
        conversation_id="conv-priv",
        user_id="iqbal",
        shared_with_user_ids=("alice",),
        visibility_scope=VisibilityScope.PRIVATE,
        citations=(public_cit, priv_cit),
    )
    private_conv = ConversationAccessResource(
        id="conv-priv",
        user_id="iqbal",
        shared_with_user_ids=("alice",),
        visibility_scope=VisibilityScope.PRIVATE,
    )
    confidential_msg = MessageAccessResource(
        id="msg-conf",
        conversation_id="conv-conf",
        user_id="iqbal",
        visibility_scope=VisibilityScope.CONFIDENTIAL,
        citations=(public_cit, priv_cit),
    )
    confidential_conv = ConversationAccessResource(
        id="conv-conf",
        user_id="iqbal",
        visibility_scope=VisibilityScope.CONFIDENTIAL,
    )
    public_msg = MessageAccessResource(
        id="msg-pub",
        conversation_id="conv-pub",
        user_id="iqbal",
        visibility_scope=VisibilityScope.PUBLIC,
        citations=(public_cit, priv_cit),
    )
    public_conv = ConversationAccessResource(
        id="conv-pub",
        user_id="iqbal",
        visibility_scope=VisibilityScope.PUBLIC,
    )

    assert filter_authorized_citations(system_owner, private_msg, private_conv) == [
        public_cit,
        priv_cit,
    ]
    assert filter_authorized_citations(
        system_owner, confidential_msg, confidential_conv
    ) == [public_cit, priv_cit]
    assert filter_authorized_citations(system_owner, public_msg, public_conv) == [
        public_cit
    ]
    # Alice (TRUSTED) cannot access PRIVATE message even if it holds a PUBLIC citation
    assert can_access_citation(alice, public_cit, private_msg, private_conv) is False
    assert is_scope_no_more_restrictive(VisibilityScope.PUBLIC, VisibilityScope.PRIVATE) is True
    assert is_scope_no_more_restrictive(VisibilityScope.PRIVATE, VisibilityScope.PUBLIC) is False

    # Mismatched conversation_id or weaker child visibility fails closed
    wrong_conv_msg = MessageAccessResource(
        id="msg-2",
        conversation_id="other-conv",
        user_id="alice",
        visibility_scope=VisibilityScope.TRUSTED,
    )
    assert can_access_message(alice, wrong_conv_msg, conv) is False

    weaker_scope_msg = MessageAccessResource(
        id="msg-3",
        conversation_id="conv-1",
        user_id="alice",
        visibility_scope=VisibilityScope.PUBLIC,
    )
    assert can_access_message(alice, weaker_scope_msg, conv) is False

    # Pre-retrieval MongoDB filters
    assert build_scope_filter(bob) == {"visibility_scope": {"$in": ["PUBLIC", "TRUSTED"]}}
    conv_filter = build_conversation_access_filter(bob)
    assert conv_filter["$or"] == [{"user_id": "bob"}, {"shared_with_user_ids": "bob"}]
    msg_filter = build_message_access_filter(bob, conversation_id="conv-1")
    assert msg_filter["conversation_id"] == "conv-1"
    assert msg_filter["$or"] == [{"user_id": "bob"}, {"shared_with_user_ids": "bob"}]
    assert "$or" not in build_conversation_access_filter(system_owner)


async def test_audit_service_rbac_and_reviewer_sanitization() -> None:
    """OWNER sees full audit logs; REVIEWER gets sanitized logs; GUEST/TRUSTED denied."""
    oid = ObjectId()
    raw_doc = {
        "_id": oid,
        "timestamp": datetime.now(timezone.utc),
        "correlation_id": "cid-12345678",
        "actor_user_id": "user-secret-oid",
        "actor_role": "TRUSTED",
        "action": "DOC_UPLOAD",
        "resource_type": "document",
        "resource_id": "doc-private-999",
        "outcome": "SUCCESS",
        "ip_address": "192.168.1.50",
        "metadata": {
            "reason": "owner_upload",
            "visibility_scope": "CONFIDENTIAL",
            "private_note": "My secret bank details",
            "email": "iqbal@example.com",
        },
    }
    mock_collection = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.sort.return_value = mock_cursor
    mock_cursor.limit.return_value = mock_cursor
    mock_cursor.to_list = AsyncMock(return_value=[dict(raw_doc)])
    mock_collection.find.return_value = mock_cursor

    service = AuditService({"audit_logs": mock_collection})  # type: ignore[arg-type]

    owner = _make_user(user_id="iqbal", role=Role.OWNER)
    reviewer = _make_user(user_id="rev-1", role=Role.REVIEWER)
    trusted = _make_user(user_id="t-1", role=Role.TRUSTED)
    guest = _make_user(user_id="g-1", role=Role.GUEST)

    # GUEST, TRUSTED, and None are denied
    for unauthorized in [guest, trusted, None]:
        with pytest.raises(AuthorizationError):
            await service.list_events_for_user(unauthorized)

    # REVIEWER receives sanitized read-only records without PII or private notes
    reviewer_events = await service.list_events_for_user(reviewer)
    assert len(reviewer_events) == 1
    rev_ev = reviewer_events[0]
    assert rev_ev.ip_address is None
    assert rev_ev.actor_user_id == "[REDACTED]"
    assert rev_ev.resource_id == "[REDACTED]"
    assert "private_note" not in rev_ev.metadata
    assert "email" not in rev_ev.metadata
    assert rev_ev.metadata["reason"] == "owner_upload"
    assert rev_ev.metadata["scope_classification"] == "RESTRICTED"

    # OWNER receives unsanitized audit event
    mock_cursor.to_list = AsyncMock(return_value=[dict(raw_doc)])
    owner_events = await service.list_events_for_user(owner)
    assert owner_events[0].ip_address == "192.168.1.50"
    assert owner_events[0].actor_user_id == "user-secret-oid"
    assert owner_events[0].resource_id == "doc-private-999"

    # Append-only invariant preserved
    assert not hasattr(service, "update_event")
    assert not hasattr(service, "delete_event")
