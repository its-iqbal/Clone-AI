"""Automated tests for Milestone 1.2 (FastAPI, Config, MongoDB, Audit, Error Handling)."""

import uuid
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from bson import ObjectId
from pymongo.errors import PyMongoError

from app.core.config import DEFAULT_ENV_FILE, Settings
from app.core.database import DatabaseManager, db_manager
from app.core.logging import validate_correlation_id
from app.main import create_app, lifespan
from app.modules.audit.models import AuditEventCreate
from app.modules.audit.service import AuditService


async def test_liveness_health_returns_200(async_client: httpx.AsyncClient) -> None:
    """GET /api/v1/health returns 200 OK with app metadata and correlation ID."""
    response = await async_client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "app": "IQBAL AI",
        "env": "development",
    }
    cid = response.headers.get("X-Correlation-ID")
    assert cid is not None
    uuid.UUID(cid)


async def test_database_health_returns_200_when_connected(
    async_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GET /api/v1/health/db returns 200 when MongoDB ping succeeds."""
    monkeypatch.setattr(db_manager, "ping", AsyncMock(return_value=True))
    response = await async_client.get("/api/v1/health/db")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "connected"}


async def test_database_health_returns_503_when_disconnected(
    async_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GET /api/v1/health/db returns 503 when MongoDB ping fails."""
    monkeypatch.setattr(db_manager, "ping", AsyncMock(return_value=False))
    response = await async_client.get("/api/v1/health/db")
    assert response.status_code == 503
    assert response.json() == {"status": "degraded", "database": "disconnected"}


async def test_startup_does_not_crash_when_mongodb_unreachable(
    test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Lifespan startup completes cleanly even if MongoDB is offline."""
    monkeypatch.setattr(db_manager, "connect", MagicMock())
    monkeypatch.setattr(db_manager, "ping", AsyncMock(return_value=False))
    close_mock = AsyncMock()
    monkeypatch.setattr(db_manager, "close", close_mock)

    app = create_app(settings_override=test_settings)
    async with lifespan(app):
        pass

    close_mock.assert_awaited_once()


def test_correlation_id_validation_prevents_log_injection() -> None:
    """Unsafe correlation IDs are replaced with a fresh UUID4."""
    valid = "req-12345678_ab"
    assert validate_correlation_id(valid) == valid

    injected = "bad-id\nINFO injected-log-line"
    sanitized = validate_correlation_id(injected)
    assert sanitized != injected
    uuid.UUID(sanitized)


def test_settings_env_path_resolves_to_backend_dir() -> None:
    """DEFAULT_ENV_FILE always points to backend/.env regardless of cwd."""
    assert DEFAULT_ENV_FILE.name == ".env"
    assert DEFAULT_ENV_FILE.parent.name == "backend"


def test_production_blocks_firebase_emulator_host() -> None:
    """Settings rejects FIREBASE_AUTH_EMULATOR_HOST when APP_ENV is production."""
    with pytest.raises(ValueError, match="FIREBASE_AUTH_EMULATOR_HOST"):
        Settings(
            APP_ENV="production",
            FIREBASE_AUTH_EMULATOR_HOST="127.0.0.1:9099",
        )


async def test_unhandled_exception_hides_internal_details(
    test_settings: Settings,
) -> None:
    """Global exception handler returns safe 500 JSON without tracebacks or URIs."""
    app = create_app(settings_override=test_settings)

    @app.get("/api/v1/test-boom")
    async def boom() -> None:
        raise RuntimeError("secret-db-uri=mongodb://user:pass@host/db")

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        response = await client.get("/api/v1/test-boom")

    assert response.status_code == 500
    body = response.json()
    assert body["detail"] == "An internal server error occurred."
    assert "correlation_id" in body
    assert "secret-db-uri" not in response.text


async def test_audit_service_insert_and_find_only() -> None:
    """AuditService records and lists events without exposing update/delete."""
    inserted_oid = ObjectId()
    mock_collection = MagicMock()
    mock_collection.insert_one = AsyncMock(
        return_value=MagicMock(inserted_id=inserted_oid)
    )
    mock_cursor = MagicMock()
    mock_cursor.sort.return_value = mock_cursor
    mock_cursor.limit.return_value = mock_cursor
    mock_cursor.to_list = AsyncMock(
        return_value=[
            {
                "_id": inserted_oid,
                "correlation_id": "test-cid-1234",
                "actor_user_id": None,
                "actor_role": "SYSTEM",
                "action": "SYSTEM_STARTUP",
                "resource_type": "system",
                "resource_id": None,
                "outcome": "SUCCESS",
                "ip_address": None,
                "metadata": {},
            }
        ]
    )
    mock_collection.find.return_value = mock_cursor

    mock_db = {"audit_logs": mock_collection}
    service = AuditService(mock_db)  # type: ignore[arg-type]

    event_id = await service.record_event(
        AuditEventCreate(
            correlation_id="test-cid-1234",
            action="SYSTEM_STARTUP",
            resource_type="system",
        )
    )
    assert event_id == str(inserted_oid)

    events = await service.list_events(limit=10)
    assert len(events) == 1
    assert events[0].action == "SYSTEM_STARTUP"
    assert not hasattr(service, "update_event")
    assert not hasattr(service, "delete_event")


async def test_middleware_sanitizes_malicious_correlation_id_header(
    async_client: httpx.AsyncClient,
) -> None:
    """HTTP middleware replaces malicious X-Correlation-ID with a fresh UUID4."""
    malicious = "bad-id\r\nInjected: true"
    response = await async_client.get(
        "/api/v1/health", headers={"X-Correlation-ID": malicious}
    )
    assert response.status_code == 200
    returned_cid = response.headers.get("X-Correlation-ID")
    assert returned_cid is not None
    assert returned_cid != malicious
    uuid.UUID(returned_cid)


async def test_pymongo_error_handler_returns_safe_503(
    test_settings: Settings,
) -> None:
    """PyMongoError handler returns 503 without leaking database details."""
    app = create_app(settings_override=test_settings)

    @app.get("/api/v1/test-db-err")
    async def db_err() -> None:
        raise PyMongoError("mongodb://secret-user:secret-pass@internal-host:27017")

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        response = await client.get("/api/v1/test-db-err")

    assert response.status_code == 503
    body = response.json()
    assert body["detail"] == "Database service is temporarily unavailable."
    assert "correlation_id" in body
    assert "secret-pass" not in response.text


async def test_validation_error_handler_returns_422(
    test_settings: Settings,
) -> None:
    """RequestValidationError handler returns 422 with correlation_id."""
    app = create_app(settings_override=test_settings)

    @app.get("/api/v1/test-validate/{item_id}")
    async def validate_route(item_id: int) -> dict[str, int]:
        return {"item_id": item_id}

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        response = await client.get("/api/v1/test-validate/not-an-int")

    assert response.status_code == 422
    body = response.json()
    assert body["detail"] == "Request validation failed."
    assert "correlation_id" in body


async def test_database_manager_ping_handles_missing_client_and_errors() -> None:
    """DatabaseManager.ping() returns False when uninitialized or on PyMongoError."""
    mgr = DatabaseManager()
    assert await mgr.ping() is False

    mock_client = MagicMock()
    mock_client.admin.command = AsyncMock(side_effect=PyMongoError("connection lost"))
    mgr._client = mock_client
    assert await mgr.ping() is False


def test_production_rejects_wildcard_and_empty_cors_origins() -> None:
    """Production settings reject '*' or empty CORS origins but allow explicit ones."""
    with pytest.raises(ValueError, match="wildcard"):
        Settings(
            APP_ENV="production",
            FIREBASE_PROJECT_ID="iqbal-ai-prod",
            CORS_ALLOWED_ORIGINS="*",
        )

    with pytest.raises(ValueError, match="empty"):
        Settings(
            APP_ENV="production",
            FIREBASE_PROJECT_ID="iqbal-ai-prod",
            CORS_ALLOWED_ORIGINS="   ",
        )

    prod_ok = Settings(
        APP_ENV="production",
        FIREBASE_PROJECT_ID="iqbal-ai-prod",
        CORS_ALLOWED_ORIGINS="https://iqbal-ai.example.com,https://admin.example.com",
    )
    assert prod_ok.cors_origins_list == [
        "https://iqbal-ai.example.com",
        "https://admin.example.com",
    ]


def test_production_rejects_local_and_missing_firebase_project_id() -> None:
    """Production rejects default/empty FIREBASE_PROJECT_ID; dev accepts default."""
    with pytest.raises(ValueError, match="FIREBASE_PROJECT_ID"):
        Settings(
            APP_ENV="production",
            CORS_ALLOWED_ORIGINS="https://iqbal-ai.example.com",
        )

    with pytest.raises(ValueError, match="FIREBASE_PROJECT_ID"):
        Settings(
            APP_ENV="production",
            FIREBASE_PROJECT_ID="   ",
            CORS_ALLOWED_ORIGINS="https://iqbal-ai.example.com",
        )

    dev_ok = Settings(APP_ENV="development")
    assert dev_ok.FIREBASE_PROJECT_ID == "iqbal-ai-local"


async def test_settings_override_honored_by_lifespan_and_health(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """create_app(settings_override=...) is honored by lifespan and /health."""
    custom_settings = Settings(
        APP_ENV="staging",
        APP_NAME="IQBAL AI Custom",
        API_V1_PREFIX="/api/v1",
        MONGODB_URI="mongodb://127.0.0.1:27017",
        MONGODB_DB_NAME="iqbal_ai_custom",
    )
    connect_mock = MagicMock()
    monkeypatch.setattr(db_manager, "connect", connect_mock)
    monkeypatch.setattr(db_manager, "ping", AsyncMock(return_value=True))
    monkeypatch.setattr(db_manager, "close", AsyncMock())

    app = create_app(settings_override=custom_settings)
    async with lifespan(app):
        connect_mock.assert_called_once_with(custom_settings)
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            response = await client.get("/api/v1/health")
            assert response.status_code == 200
            assert response.json() == {
                "status": "ok",
                "app": "IQBAL AI Custom",
                "env": "staging",
            }


async def test_cors_exposes_correlation_id_and_retry_after_headers(
    test_settings: Settings,
) -> None:
    """Trusted cross-origin requests expose X-Correlation-ID and Retry-After."""
    app = create_app(settings_override=test_settings)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        response = await client.get(
            "/api/v1/health",
            headers={"Origin": "http://localhost:5173"},
        )

    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == "http://localhost:5173"
    exposed = {
        h.strip().lower()
        for h in response.headers.get("access-control-expose-headers", "").split(",")
        if h.strip()
    }
    assert "x-correlation-id" in exposed
    assert "retry-after" in exposed
