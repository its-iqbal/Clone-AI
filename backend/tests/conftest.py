"""Shared pytest fixtures for IQBAL AI backend tests."""

from collections.abc import AsyncIterator

import httpx
import pytest

from app.core.config import Settings
from app.main import create_app


@pytest.fixture
def test_settings() -> Settings:
    """Return isolated test settings."""
    return Settings(
        APP_ENV="development",
        APP_NAME="IQBAL AI",
        API_V1_PREFIX="/api/v1",
        MONGODB_URI="mongodb://127.0.0.1:27017",
        MONGODB_DB_NAME="iqbal_ai_test",
        FIREBASE_AUTH_EMULATOR_HOST="",
    )


@pytest.fixture
async def async_client(
    test_settings: Settings,
) -> AsyncIterator[httpx.AsyncClient]:
    """Yield an AsyncClient bound to a fresh FastAPI test app."""
    app = create_app(settings_override=test_settings)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        yield client
