"""Production hardening, failure-mode resilience, and data-integrity tests (Milestone 2.6)."""

import hashlib
from typing import Any
from unittest.mock import AsyncMock, MagicMock
import uuid

import httpx
import pytest
from fastapi import Request
from pymongo import AsyncMongoClient
from pymongo.errors import PyMongoError

from app.core.config import Settings
from app.core.database import get_database
from app.main import create_app
from app.modules.audit.service import AuditService
from app.modules.auth.dependencies import (
    get_firebase_verifier,
    get_user_repository,
)
from app.modules.auth.models import (
    AuthenticatedUser,
    UserCreate,
    VerifiedFirebaseToken,
)
from app.modules.auth.repository import UserRepository
from app.modules.intelligence.guards import InMemoryUserRateLimiter
from app.modules.intelligence.router import get_llm_provider
from app.modules.knowledge.extractors import ExtractedDocumentPayload
from app.modules.knowledge.guards import DocumentOperationGuard
from app.modules.knowledge.models import (
    ConfirmDocumentRequest,
    DocumentSourceType,
    UpdateDocumentRequest,
)
from app.modules.knowledge.repository import KnowledgeRepository
from app.modules.knowledge.router import get_embedding_provider
from app.modules.knowledge.service import KnowledgeService
from app.modules.permissions.models import Role, VisibilityScope, resolve_scopes_for_role
from app.providers.embedding import EmbeddingResult, EmbeddingTaskType
from app.providers.llm import LLMRequest, LLMResponse, LLMTimeoutError
from app.providers.mongo_numpy_vector_store import MongoNumpyVectorStore
from app.providers.vector_store import VerificationStatus
from tests.test_rag_personality_chat import _load_setup_indexes_module


class _DeterministicEmbeddingFake:
    model_name = "gemini-embedding-001"
    model_version = "1"
    dimensions = 4

    async def embed_text(
        self,
        text: str,
        *,
        task_type: EmbeddingTaskType = EmbeddingTaskType.RETRIEVAL_QUERY,
    ) -> EmbeddingResult:
        return EmbeddingResult(
            vector=(1.0, 0.0, 0.0, 0.0),
            model=self.model_name,
            model_version=self.model_version,
            dimensions=self.dimensions,
        )

    async def embed_batch(
        self,
        texts: list[str],
        *,
        task_type: EmbeddingTaskType = EmbeddingTaskType.RETRIEVAL_DOCUMENT,
    ) -> list[EmbeddingResult]:
        return [await self.embed_text(t, task_type=task_type) for t in texts]


class _FakeLLMProvider:
    model_name = "gemini-3.5-flash-lite"

    def __init__(self, *, error: Exception | None = None) -> None:
        self._error = error

    async def generate(self, request: LLMRequest) -> LLMResponse:
        if self._error is not None:
            raise self._error
        return LLMResponse(
            content="Grounded reply citing authorized knowledge.",
            model=self.model_name,
            finish_reason="STOP",
        )


async def test_security_headers_and_hsts_behavior(
    test_settings: Settings,
) -> None:
    """Verify security headers on health vs API routes and HSTS in production."""
    dev_app = create_app(settings_override=test_settings)
    dev_app.dependency_overrides[get_database] = lambda: MagicMock()
    dev_app.dependency_overrides[get_firebase_verifier] = lambda: MagicMock()
    transport = httpx.ASGITransport(app=dev_app, raise_app_exceptions=False)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        health_res = await client.get("/api/v1/health")
        assert health_res.status_code == 200
        assert health_res.headers.get("X-Content-Type-Options") == "nosniff"
        assert health_res.headers.get("X-Frame-Options") == "DENY"
        assert health_res.headers.get("Referrer-Policy") == "no-referrer"
        assert "Cache-Control" not in health_res.headers
        assert "Strict-Transport-Security" not in health_res.headers

        api_res = await client.get("/api/v1/auth/me")
        assert api_res.status_code == 401
        assert api_res.headers.get("Cache-Control") == "no-store"
        assert api_res.headers.get("X-Content-Type-Options") == "nosniff"

    prod_settings = Settings(
        APP_ENV="production",
        FIREBASE_PROJECT_ID="iqbal-ai-prod",
        CORS_ALLOWED_ORIGINS="https://iqbal-ai.example.com",
    )
    prod_app = create_app(settings_override=prod_settings)
    prod_transport = httpx.ASGITransport(app=prod_app, raise_app_exceptions=False)
    async with httpx.AsyncClient(
        transport=prod_transport, base_url="https://iqbal-ai.example.com"
    ) as client:
        prod_res = await client.get("/api/v1/health")
        assert (
            prod_res.headers.get("Strict-Transport-Security")
            == "max-age=31536000; includeSubDomains"
        )


async def test_validation_error_handler_strips_raw_input(
    test_settings: Settings,
) -> None:
    """422 validation errors omit `input`, `ctx`, and `url` so invalid secrets never echo."""
    app = create_app(settings_override=test_settings)

    @app.post("/api/v1/test-val-sanitize")
    async def check_payload(payload: dict[str, int]) -> dict[str, int]:
        return payload

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        response = await client.post(
            "/api/v1/test-val-sanitize",
            json={"count": "SECRET_TOKEN_VALUE_12345"},
        )

    assert response.status_code == 422
    assert "SECRET_TOKEN_VALUE_12345" not in response.text
    body = response.json()
    assert body["detail"] == "Request validation failed."
    for err in body["errors"]:
        assert "input" not in err
        assert "ctx" not in err
        assert "url" not in err


def test_app_scoped_provider_and_verifier_caching(
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Provider cache keys hash secrets via SHA-256 and invalidate when settings change."""
    secret_cfg = test_settings.model_copy(
        update={"GEMINI_API_KEY": "super-secret-key-one"}
    )
    app = create_app(settings_override=secret_cfg)
    fake_request = MagicMock(spec=Request)
    fake_request.app = app

    llm_1 = get_llm_provider(fake_request, settings=secret_cfg)
    llm_2 = get_llm_provider(fake_request, settings=secret_cfg)
    assert llm_1 is llm_2
    assert "super-secret-key-one" not in repr(app.state.llm_provider_key)
    assert (
        hashlib.sha256(b"super-secret-key-one").hexdigest()
        in app.state.llm_provider_key
    )

    emb_1 = get_embedding_provider(fake_request, settings=secret_cfg)
    emb_2 = get_embedding_provider(fake_request, settings=secret_cfg)
    assert emb_1 is emb_2
    assert "super-secret-key-one" not in repr(app.state.embedding_provider_key)
    assert (
        hashlib.sha256(b"super-secret-key-one").hexdigest()
        in app.state.embedding_provider_key
    )

    # Changing model or API key invalidates cached providers and builds fresh ones.
    updated_cfg = secret_cfg.model_copy(
        update={
            "LLM_MODEL": "gemini-3.5-pro",
            "EMBEDDING_DIMENSIONS": 512,
            "GEMINI_API_KEY": "super-secret-key-two",
        }
    )
    llm_3 = get_llm_provider(fake_request, settings=updated_cfg)
    emb_3 = get_embedding_provider(fake_request, settings=updated_cfg)
    assert llm_3 is not llm_1
    assert emb_3 is not emb_1
    assert "super-secret-key-two" not in repr(app.state.llm_provider_key)
    assert "super-secret-key-two" not in repr(app.state.embedding_provider_key)

    fake_verifier_cls = MagicMock(side_effect=lambda cfg: MagicMock(settings=cfg))
    monkeypatch.setattr(
        "app.modules.auth.dependencies.FirebaseAuthVerifier", fake_verifier_cls
    )
    ver_1 = get_firebase_verifier(fake_request, settings=secret_cfg)
    ver_2 = get_firebase_verifier(fake_request, settings=secret_cfg)
    assert ver_1 is ver_2
    assert fake_verifier_cls.call_count == 1


async def test_unhandled_500_includes_security_headers_and_correlation_id(
    test_settings: Settings,
) -> None:
    """Unhandled HTTP 500 responses preserve X-Correlation-ID, security headers, and prod HSTS."""
    for env_name, base_url, expect_hsts in [
        ("development", "http://testserver", False),
        ("production", "https://iqbal-ai.example.com", True),
    ]:
        cfg = (
            test_settings
            if env_name == "development"
            else Settings(
                APP_ENV="production",
                FIREBASE_PROJECT_ID="iqbal-ai-prod",
                CORS_ALLOWED_ORIGINS="https://iqbal-ai.example.com",
            )
        )
        app = create_app(settings_override=cfg)

        @app.get("/api/v1/test-unhandled-boom")
        async def boom() -> None:
            raise RuntimeError("sensitive internal detail")

        client_cid = "req-cid-500-check"
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport, base_url=base_url
        ) as client:
            res = await client.get(
                "/api/v1/test-unhandled-boom",
                headers={"X-Correlation-ID": client_cid},
            )

        assert res.status_code == 500
        assert res.headers.get("X-Correlation-ID") == client_cid
        assert res.json()["correlation_id"] == client_cid
        assert res.headers.get("X-Content-Type-Options") == "nosniff"
        assert res.headers.get("X-Frame-Options") == "DENY"
        assert res.headers.get("Referrer-Policy") == "no-referrer"
        assert res.headers.get("Cache-Control") == "no-store"
        if expect_hsts:
            assert (
                res.headers.get("Strict-Transport-Security")
                == "max-age=31536000; includeSubDomains"
            )
        else:
            assert "Strict-Transport-Security" not in res.headers


async def test_live_citation_revoked_when_document_tightened_or_deleted(
    test_settings: Settings,
) -> None:
    """Non-owners lose historical citations once parent document becomes PRIVATE or deleted."""
    db_name = f"iqbal_hardening_test_{uuid.uuid4().hex[:10]}"
    client: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(
        test_settings.MONGODB_URI,
        serverSelectionTimeoutMS=3000,
    )
    db = client[db_name]
    try:
        setup_mod = _load_setup_indexes_module()
        await setup_mod.ensure_indexes(db)

        user_repo = UserRepository(db)
        owner_rec = await user_repo.create_owner_atomic(
            firebase_uid="fb-owner-h1",
            email="owner-h1@example.com",
            display_name="Owner",
        )
        trusted_rec = await user_repo.create_user(
            UserCreate(
                firebase_uid="fb-trusted-h1",
                email="trusted-h1@example.com",
                display_name="Trusted",
                role=Role.TRUSTED,
                allowed_scopes=list(resolve_scopes_for_role(Role.TRUSTED)),
                is_active=True,
            )
        )
        owner_auth = AuthenticatedUser(
            id=owner_rec.id,
            firebase_uid=owner_rec.firebase_uid,
            email=owner_rec.email,
            display_name=owner_rec.display_name,
            role=Role.OWNER,
            allowed_scopes=resolve_scopes_for_role(Role.OWNER),
            is_active=True,
        )

        knowledge_repo = KnowledgeRepository(db)
        vector_store = MongoNumpyVectorStore(db, max_candidate_chunks=500)
        audit_service = AuditService(db)
        emb_provider = _DeterministicEmbeddingFake()
        knowledge_svc = KnowledgeService(
            repository=knowledge_repo,
            embedding_provider=emb_provider,
            vector_store=vector_store,
            audit_service=audit_service,
            operation_guard=DocumentOperationGuard(),
            rate_limiter=InMemoryUserRateLimiter(max_requests=50, window_seconds=60),
        )

        text = "Shared architecture handbook for trusted collaborators."
        doc = await knowledge_svc.ingest_payload(
            owner_auth,
            payload=ExtractedDocumentPayload(
                source_type=DocumentSourceType.MARKDOWN,
                original_filename="handbook.md",
                file_size_bytes=len(text),
                file_hash=hashlib.sha256(text.encode()).hexdigest(),
                extracted_text=text,
            ),
            title="Trusted Handbook",
            visibility_scope=VisibilityScope.TRUSTED,
            source_origin="owner_upload",
            tags=["handbook"],
            correlation_id="cid-ingest",
        )
        await knowledge_svc.confirm_document(
            owner_auth,
            doc.id,
            ConfirmDocumentRequest(
                verification_status=VerificationStatus.OWNER_CONFIRMED,
                epistemic_tier="VERIFIED_FACT",
            ),
            correlation_id="cid-confirm",
        )

        verifier = MagicMock()
        verifier.verify_id_token.side_effect = lambda tok: VerifiedFirebaseToken(
            uid="fb-owner-h1" if tok == "tok-owner" else "fb-trusted-h1",
            email="owner-h1@example.com" if tok == "tok-owner" else "trusted-h1@example.com",
            email_verified=True,
        )

        app = create_app(settings_override=test_settings)
        app.dependency_overrides[get_database] = lambda: db
        app.dependency_overrides[get_firebase_verifier] = lambda: verifier
        app.dependency_overrides[get_llm_provider] = lambda: _FakeLLMProvider()
        app.dependency_overrides[get_embedding_provider] = lambda: emb_provider

        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as http_client:
            # Trusted user chats and gets a genuine citation to Trusted Handbook.
            chat_res = await http_client.post(
                "/api/v1/chat",
                headers={"Authorization": "Bearer tok-trusted"},
                json={
                    "message": "What does the handbook say?",
                    "visibility_scope": "TRUSTED",
                },
            )
            assert chat_res.status_code == 200
            conv_id = chat_res.json()["conversation"]["id"]
            assert len(chat_res.json()["assistant_message"]["citations"]) == 1

            # Owner tightens document from TRUSTED to PRIVATE.
            await knowledge_svc.update_document(
                owner_auth,
                doc.id,
                UpdateDocumentRequest(visibility_scope=VisibilityScope.PRIVATE),
                correlation_id="cid-tighten",
            )

            # Historical message listing MUST immediately strip the newly PRIVATE citation for TRUSTED.
            hist_trusted = await http_client.get(
                f"/api/v1/conversations/{conv_id}/messages",
                headers={"Authorization": "Bearer tok-trusted"},
            )
            assert hist_trusted.status_code == 200
            twin_msgs = [
                m for m in hist_trusted.json()["items"] if m["sender"] == "TWIN"
            ]
            assert len(twin_msgs) == 1
            assert twin_msgs[0]["citations"] == []

            # OWNER still sees the historical citation.
            hist_owner = await http_client.get(
                f"/api/v1/conversations/{conv_id}/messages",
                headers={"Authorization": "Bearer tok-owner"},
            )
            assert hist_owner.status_code == 200
            owner_twin = [
                m for m in hist_owner.json()["items"] if m["sender"] == "TWIN"
            ]
            assert len(owner_twin[0]["citations"]) == 1

            # Corrupt stored document record directly in MongoDB -> find_by_ids omits it safely
            # and non-owner conversation read succeeds with 200 and citation stripped (fail closed).
            from bson import ObjectId

            await knowledge_svc.update_document(
                owner_auth,
                doc.id,
                UpdateDocumentRequest(visibility_scope=VisibilityScope.TRUSTED),
                correlation_id="cid-reopen-corrupt",
            )
            await db["documents"].update_one(
                {"_id": ObjectId(doc.id)},
                {"$set": {"visibility_scope": "CORRUPTED_SCOPE"}},
            )
            assert await knowledge_repo.find_by_ids([f" {doc.id} "]) == {}
            hist_corrupt = await http_client.get(
                f"/api/v1/conversations/{conv_id}/messages",
                headers={"Authorization": "Bearer tok-trusted"},
            )
            assert hist_corrupt.status_code == 200
            corrupt_twin = [
                m for m in hist_corrupt.json()["items"] if m["sender"] == "TWIN"
            ]
            assert corrupt_twin[0]["citations"] == []

            # Restore valid scope then DELETE document; TRUSTED still sees 0 citations.
            await db["documents"].update_one(
                {"_id": ObjectId(doc.id)},
                {"$set": {"visibility_scope": VisibilityScope.TRUSTED.value}},
            )
            await knowledge_svc.delete_document(
                owner_auth, doc.id, correlation_id="cid-del"
            )
            hist_after_delete = await http_client.get(
                f"/api/v1/conversations/{conv_id}/messages",
                headers={"Authorization": "Bearer tok-trusted"},
            )
            assert hist_after_delete.status_code == 200
            deleted_twin = [
                m
                for m in hist_after_delete.json()["items"]
                if m["sender"] == "TWIN"
            ]
            assert deleted_twin[0]["citations"] == []
            assert trusted_rec.id  # ensure created cleanly
    finally:
        await client.drop_database(db_name)
        await client.close()


async def test_failure_modes_llm_timeout_and_mongodb_outage(
    test_settings: Settings,
) -> None:
    """LLM timeout returns 504 without saving messages; PyMongoError returns safe 503."""
    app = create_app(settings_override=test_settings)
    verifier = MagicMock()
    verifier.verify_id_token.return_value = VerifiedFirebaseToken(
        uid="fb-owner-fail",
        email="owner-fail@example.com",
        email_verified=True,
    )

    failing_user_repo = MagicMock()
    failing_user_repo.find_by_firebase_uid = AsyncMock(
        side_effect=PyMongoError("mongodb://secret-user:pw@localhost:27017")
    )

    app.dependency_overrides[get_firebase_verifier] = lambda: verifier
    app.dependency_overrides[get_user_repository] = lambda: failing_user_repo

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        db_down_res = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": "Bearer tok-owner"},
        )
    assert db_down_res.status_code == 503
    assert "secret-user" not in db_down_res.text
    assert "temporarily unavailable" in db_down_res.json()["detail"].lower()

    # Now test real DB with LLM timeout -> 504 + 0 persisted messages.
    db_name = f"iqbal_timeout_test_{uuid.uuid4().hex[:10]}"
    mongo_client: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(
        test_settings.MONGODB_URI, serverSelectionTimeoutMS=3000
    )
    db = mongo_client[db_name]
    try:
        setup_mod = _load_setup_indexes_module()
        await setup_mod.ensure_indexes(db)
        real_user_repo = UserRepository(db)
        await real_user_repo.create_owner_atomic(
            firebase_uid="fb-owner-fail",
            email="owner-fail@example.com",
            display_name="Owner Fail",
        )

        app.dependency_overrides[get_database] = lambda: db
        app.dependency_overrides[get_user_repository] = lambda: real_user_repo
        app.dependency_overrides[get_llm_provider] = lambda: _FakeLLMProvider(
            error=LLMTimeoutError("Upstream deadline exceeded")
        )
        app.dependency_overrides[get_embedding_provider] = (
            lambda: _DeterministicEmbeddingFake()
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://testserver",
        ) as client:
            timeout_res = await client.post(
                "/api/v1/chat",
                headers={"Authorization": "Bearer tok-owner"},
                json={"message": "Trigger timeout"},
            )
        assert timeout_res.status_code == 504
        assert "No messages were saved" in timeout_res.json()["detail"]
        assert await db["conversations"].count_documents({}) == 0
        assert await db["messages"].count_documents({}) == 0
        err_audits = await db["audit_logs"].count_documents(
            {"action": "CHAT_PROVIDER_ERROR", "outcome": "ERROR"}
        )
        assert err_audits == 1
    finally:
        await mongo_client.drop_database(db_name)
        await mongo_client.close()
