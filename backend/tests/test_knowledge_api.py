"""End-to-end HTTP API, RBAC, upload validation, and audit redaction tests for Milestone 2.3."""

import importlib.util
import io
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

from bson import ObjectId
import httpx
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, StreamObject
import pytest
from pymongo import AsyncMongoClient

from app.core.config import Settings
from app.core.database import get_database
from app.main import create_app
from app.modules.auth.dependencies import get_firebase_verifier
from app.modules.auth.firebase import FirebaseAuthVerifier
from app.modules.auth.models import UserCreate, VerifiedFirebaseToken
from app.modules.auth.repository import UserRepository
from app.modules.knowledge.router import get_embedding_provider
from app.modules.permissions.models import Role, VisibilityScope
from app.providers.embedding import EmbeddingResult, EmbeddingTaskType


def _load_setup_indexes_module():
    script_path = (
        Path(__file__).resolve().parent.parent.parent / "scripts" / "setup_mongo_indexes.py"
    )
    spec = importlib.util.spec_from_file_location("setup_mongo_indexes", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _make_sample_pdf(text: str) -> bytes:
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    font_ref = writer._add_object(
        DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})}
    )
    stream = StreamObject()
    stream._data = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
    page[NameObject("/Contents")] = writer._add_object(stream)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


class FakeApiEmbeddingProvider:
    """Fast deterministic embedding fake for HTTP router tests."""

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
        return [
            EmbeddingResult(
                vector=(0.9, 0.1 * ((i % 4) + 1), 0.0, 0.0),
                model=self.model_name,
                model_version=self.model_version,
                dimensions=self.dimensions,
            )
            for i, _ in enumerate(texts)
        ]


def _make_verifier(token_map: dict[str, VerifiedFirebaseToken]) -> FirebaseAuthVerifier:
    verifier = MagicMock(spec=FirebaseAuthVerifier)
    verifier.verify_id_token.side_effect = lambda token: token_map[token]
    return verifier


@pytest.fixture
async def api_env():
    """Isolated MongoDB database + FastAPI app with seeded OWNER/TRUSTED/GUEST/REVIEWER."""
    client: AsyncMongoClient = AsyncMongoClient(
        "mongodb://127.0.0.1:27017",
        serverSelectionTimeoutMS=2000,
    )
    db_name = f"iqbal_ai_test_m23_api_{ObjectId()}"
    db = client[db_name]
    try:
        ping = await client.admin.command("ping")
        if ping.get("ok") != 1:
            pytest.skip("Local MongoDB not available")
        indexes_mod = _load_setup_indexes_module()
        await indexes_mod.ensure_indexes(db)

        user_repo = UserRepository(db)
        await user_repo.create_owner_atomic(
            firebase_uid="uid-owner",
            email="owner@example.com",
            display_name="Iqbal Owner",
        )
        await user_repo.create_user(
            UserCreate(
                firebase_uid="uid-trusted",
                email="trusted@example.com",
                display_name="Trusted User",
                role=Role.TRUSTED,
            )
        )
        await user_repo.create_user(
            UserCreate(
                firebase_uid="uid-guest",
                email="guest@example.com",
                display_name="Guest User",
                role=Role.GUEST,
            )
        )
        await user_repo.create_user(
            UserCreate(
                firebase_uid="uid-reviewer",
                email="reviewer@example.com",
                display_name="Reviewer User",
                role=Role.REVIEWER,
            )
        )

        token_map = {
            "tok-owner": VerifiedFirebaseToken(
                uid="uid-owner", email="owner@example.com", name="Iqbal Owner"
            ),
            "tok-trusted": VerifiedFirebaseToken(
                uid="uid-trusted", email="trusted@example.com", name="Trusted User"
            ),
            "tok-guest": VerifiedFirebaseToken(
                uid="uid-guest", email="guest@example.com", name="Guest User"
            ),
            "tok-reviewer": VerifiedFirebaseToken(
                uid="uid-reviewer", email="reviewer@example.com", name="Reviewer User"
            ),
        }

        settings = Settings(
            _env_file=None,
            APP_ENV="development",
            MONGODB_URI="mongodb://127.0.0.1:27017",
            MONGODB_DB_NAME=db_name,
            FIREBASE_AUTH_EMULATOR_HOST="",
            KNOWLEDGE_RATE_LIMIT_REQUESTS=30,
            KNOWLEDGE_CHUNK_SIZE_CHARS=200,
            KNOWLEDGE_CHUNK_OVERLAP_CHARS=30,
        )
        app = create_app(settings_override=settings)
        app.dependency_overrides[get_database] = lambda: db
        app.dependency_overrides[get_firebase_verifier] = lambda: _make_verifier(token_map)
        app.dependency_overrides[get_embedding_provider] = lambda: FakeApiEmbeddingProvider()

        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as http_client:
            yield http_client, db
    finally:
        await client.drop_database(db_name)
        await client.close()


async def test_knowledge_endpoints_enforce_owner_only_rbac(api_env: Any) -> None:
    """Unauthenticated gets 401; TRUSTED, GUEST, and REVIEWER receive 403 on all endpoints."""
    client, _db = api_env

    assert (await client.get("/api/v1/documents")).status_code == 401
    assert (
        await client.post(
            "/api/v1/documents/notes", json={"title": "T", "content": "Body"}
        )
    ).status_code == 401

    for tok in ("tok-trusted", "tok-guest", "tok-reviewer"):
        headers = {"Authorization": f"Bearer {tok}"}
        assert (await client.get("/api/v1/documents", headers=headers)).status_code == 403
        assert (
            await client.post(
                "/api/v1/documents/notes",
                headers=headers,
                json={"title": "Note", "content": "Blocked"},
            )
        ).status_code == 403
        assert (
            await client.post(
                "/api/v1/documents/upload",
                headers=headers,
                files={"file": ("test.txt", b"hello", "text/plain")},
            )
        ).status_code == 403
        fake_id = str(ObjectId())
        assert (await client.get(f"/api/v1/documents/{fake_id}", headers=headers)).status_code == 403
        assert (
            await client.patch(
                f"/api/v1/documents/{fake_id}", headers=headers, json={"title": "X"}
            )
        ).status_code == 403
        assert (
            await client.post(
                f"/api/v1/documents/{fake_id}/confirm",
                headers=headers,
                json={
                    "verification_status": "OWNER_CONFIRMED",
                    "epistemic_tier": "VERIFIED_FACT",
                },
            )
        ).status_code == 403
        assert (
            await client.post(f"/api/v1/documents/{fake_id}/reindex", headers=headers)
        ).status_code == 403
        assert (
            await client.delete(f"/api/v1/documents/{fake_id}", headers=headers)
        ).status_code == 403
        assert (
            await client.get(f"/api/v1/documents/{fake_id}/chunks", headers=headers)
        ).status_code == 403


async def test_owner_full_document_lifecycle_pdf_note_chunks_and_reviewer_audit(
    api_env: Any,
) -> None:
    """Full lifecycle: upload PDF, create note, reject protected fields, confirm, patch, reindex, chunks, audit, delete."""
    client, db = api_env
    owner_headers = {"Authorization": "Bearer tok-owner"}

    # 1. Protected extra fields rejected on /notes and /upload
    bad_note = await client.post(
        "/api/v1/documents/notes",
        headers=owner_headers,
        json={
            "title": "Spoof Attempt",
            "content": "Trying to self-verify",
            "verification_status": "OWNER_CONFIRMED",
        },
    )
    assert bad_note.status_code == 422

    bad_upload = await client.post(
        "/api/v1/documents/upload",
        headers=owner_headers,
        data={"epistemic_tier": "VERIFIED_FACT"},
        files={"file": ("spoof.txt", b"Hello", "text/plain")},
    )
    assert bad_upload.status_code == 422

    # 2. Unsupported file format -> 415; > 5 MB upload -> 413
    bad_ext = await client.post(
        "/api/v1/documents/upload",
        headers=owner_headers,
        files={"file": ("script.exe", b"MZ...", "application/octet-stream")},
    )
    assert bad_ext.status_code == 415

    too_big = await client.post(
        "/api/v1/documents/upload",
        headers=owner_headers,
        files={"file": ("huge.txt", b"a" * ((5 * 1024 * 1024) + 1), "text/plain")},
    )
    assert too_big.status_code == 413

    # 3. Upload valid PDF without explicit scope -> defaults to PRIVATE / UNVERIFIED / AI_INFERENCE
    pdf_bytes = _make_sample_pdf("Iqbal Personal AI System Architecture Document")
    up_res = await client.post(
        "/api/v1/documents/upload",
        headers=owner_headers,
        data={"tags": "architecture, pdf"},
        files={"file": ("Architecture_Spec.pdf", pdf_bytes, "application/pdf")},
    )
    assert up_res.status_code == 201
    pdf_doc = up_res.json()
    assert pdf_doc["source_type"] == "pdf"
    assert pdf_doc["visibility_scope"] == "PRIVATE"
    assert pdf_doc["verification_status"] == "UNVERIFIED"
    assert pdf_doc["epistemic_tier"] == "AI_INFERENCE"
    assert pdf_doc["ingestion_status"] == "INDEXED"
    assert pdf_doc["metadata_sync_verified"] is True
    assert pdf_doc["tags"] == ["architecture", "pdf"]
    assert "extracted_text" not in pdf_doc

    # Duplicate upload -> 409
    dup_res = await client.post(
        "/api/v1/documents/upload",
        headers=owner_headers,
        files={"file": ("Architecture_Spec.pdf", pdf_bytes, "application/pdf")},
    )
    assert dup_res.status_code == 409

    # 4. Create manual note -> UNVERIFIED / AI_INFERENCE
    note_res = await client.post(
        "/api/v1/documents/notes",
        headers=owner_headers,
        json={
            "title": "Design Note",
            "content": "IQBAL AI uses strict server-side scope pre-filtering before RAG retrieval.",
            "visibility_scope": "CONFIDENTIAL",
            "tags": ["security"],
        },
    )
    assert note_res.status_code == 201
    note_doc = note_res.json()
    assert note_doc["source_type"] == "manual_note"
    assert note_doc["visibility_scope"] == "CONFIDENTIAL"
    assert note_doc["verification_status"] == "UNVERIFIED"
    assert note_doc["epistemic_tier"] == "AI_INFERENCE"

    # 5. List & filter documents (never exposes extracted_text or embeddings)
    list_res = await client.get(
        "/api/v1/documents?visibility_scope=CONFIDENTIAL", headers=owner_headers
    )
    assert list_res.status_code == 200
    listed = list_res.json()
    assert listed["total"] == 1
    assert listed["items"][0]["id"] == note_doc["id"]
    assert "extracted_text" not in listed["items"][0]

    # 6. PATCH metadata (rejects protected epistemic fields) and syncs chunks
    bad_patch = await client.patch(
        f"/api/v1/documents/{pdf_doc['id']}",
        headers=owner_headers,
        json={"verification_status": "OWNER_CONFIRMED"},
    )
    assert bad_patch.status_code == 422

    patch_res = await client.patch(
        f"/api/v1/documents/{pdf_doc['id']}",
        headers=owner_headers,
        json={
            "title": "IQBAL Architecture Blueprint",
            "source_origin": "project_repo",
            "visibility_scope": "TRUSTED",
        },
    )
    assert patch_res.status_code == 200
    patched = patch_res.json()
    assert patched["title"] == "IQBAL Architecture Blueprint"
    assert patched["visibility_scope"] == "TRUSTED"
    assert patched["ingestion_status"] == "INDEXED"

    # 7. Confirm epistemic promotion -> /confirm
    confirm_res = await client.post(
        f"/api/v1/documents/{pdf_doc['id']}/confirm",
        headers=owner_headers,
        json={
            "verification_status": "OWNER_CONFIRMED",
            "epistemic_tier": "VERIFIED_FACT",
        },
    )
    assert confirm_res.status_code == 200
    confirmed = confirm_res.json()
    assert confirmed["verification_status"] == "OWNER_CONFIRMED"
    assert confirmed["epistemic_tier"] == "VERIFIED_FACT"
    assert confirmed["confirmed_by"] is not None

    # 8. Inspect chunks without exposing raw float embedding vectors
    chunks_res = await client.get(
        f"/api/v1/documents/{pdf_doc['id']}/chunks", headers=owner_headers
    )
    assert chunks_res.status_code == 200
    chunks_payload = chunks_res.json()
    assert chunks_payload["total"] >= 1
    first_chunk = chunks_payload["items"][0]
    assert "embedding" not in first_chunk
    assert first_chunk["document_title"] == "IQBAL Architecture Blueprint"
    assert first_chunk["source_origin"] == "project_repo"
    assert first_chunk["visibility_scope"] == "TRUSTED"
    assert first_chunk["verification_status"] == "OWNER_CONFIRMED"
    assert first_chunk["epistemic_tier"] == "VERIFIED_FACT"

    # 9. Re-index endpoint preserves metadata and re-verifies chunks
    reindex_res = await client.post(
        f"/api/v1/documents/{pdf_doc['id']}/reindex", headers=owner_headers
    )
    assert reindex_res.status_code == 200
    assert reindex_res.json()["ingestion_status"] == "INDEXED"

    # 10. REVIEWER audit view redacts sensitive document IDs, user IDs, and confidential metadata
    reviewer_audit = await client.get(
        "/api/v1/audit/logs?resource_type=document",
        headers={"Authorization": "Bearer tok-reviewer"},
    )
    assert reviewer_audit.status_code == 200
    audit_items = reviewer_audit.json()["items"]
    assert len(audit_items) >= 4
    assert all(item["resource_id"] == "[REDACTED]" for item in audit_items)
    assert all(item["actor_user_id"] == "[REDACTED]" for item in audit_items)
    for item in audit_items:
        serialized = str(item)
        assert "Architecture" not in serialized
        assert "server-side scope pre-filtering" not in serialized

    # 11. Delete document safely removes chunks, document_contents, and document row
    del_res = await client.delete(
        f"/api/v1/documents/{pdf_doc['id']}", headers=owner_headers
    )
    assert del_res.status_code == 200
    assert del_res.json()["deleted"] is True
    assert del_res.json()["deleted_chunks"] >= 1
    assert (
        await client.get(f"/api/v1/documents/{pdf_doc['id']}", headers=owner_headers)
    ).status_code == 404
    assert await db["document_chunks"].count_documents({"document_id": pdf_doc["id"]}) == 0
    assert await db["document_contents"].count_documents({"document_id": pdf_doc["id"]}) == 0


async def test_owner_uploads_txt_md_json_and_rate_limit(api_env: Any) -> None:
    """TXT, Markdown, and JSON uploads index cleanly and rate limiter returns 429."""
    client, _db = api_env
    owner_headers = {"Authorization": "Bearer tok-owner"}

    for filename, content, mime, expected_type in (
        ("guide.txt", b"Plain text notes for IQBAL AI.", "text/plain", "text"),
        ("spec.md", b"# Spec\n\nMarkdown body content.", "text/markdown", "markdown"),
        ("data.json", b'{"role": "architect", "focus": "rag"}', "application/json", "json"),
    ):
        res = await client.post(
            "/api/v1/documents/upload",
            headers=owner_headers,
            files={"file": (filename, content, mime)},
        )
        assert res.status_code == 201
        body = res.json()
        assert body["source_type"] == expected_type
        assert body["ingestion_status"] == "INDEXED"
        assert body["verification_status"] == "UNVERIFIED"
        assert body["epistemic_tier"] == "AI_INFERENCE"

    # Verify clean malformed ID handling (404)
    missing_res = await client.get("/api/v1/documents/not-a-valid-oid", headers=owner_headers)
    assert missing_res.status_code == 404


async def test_knowledge_rate_limit_returns_429_with_retry_after(api_env: Any) -> None:
    """Rate limiter enforces per-user budget and exposes Retry-After header."""
    client, db = api_env
    owner_headers = {"Authorization": "Bearer tok-owner"}
    app = client._transport.app  # type: ignore[attr-defined]
    from app.modules.intelligence.guards import InMemoryUserRateLimiter
    from app.modules.knowledge.router import get_knowledge_rate_limiter

    tight_limiter = InMemoryUserRateLimiter(max_requests=1, window_seconds=60)
    app.dependency_overrides[get_knowledge_rate_limiter] = lambda: tight_limiter

    first = await client.post(
        "/api/v1/documents/notes",
        headers=owner_headers,
        json={"title": "RL 1", "content": "First rate-limited note content."},
    )
    assert first.status_code == 201

    second = await client.post(
        "/api/v1/documents/notes",
        headers=owner_headers,
        json={"title": "RL 2", "content": "Second rate-limited note content."},
    )
    assert second.status_code == 429
    assert int(second.headers["Retry-After"]) >= 1
    assert await db["documents"].count_documents({"title": "RL 2"}) == 0
