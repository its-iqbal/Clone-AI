"""Health check endpoints distinguishing app liveness from DB readiness."""

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse

from app.core.config import Settings, get_settings
from app.core.database import db_manager

router = APIRouter(tags=["health"])


@router.get("/health", status_code=status.HTTP_200_OK)
async def liveness_check(
    settings: Settings = Depends(get_settings),
) -> dict[str, str]:
    """Application liveness check (does not depend on external services)."""
    return {
        "status": "ok",
        "app": settings.APP_NAME,
        "env": settings.APP_ENV,
    }


@router.get("/health/db")
async def database_readiness_check() -> JSONResponse:
    """Database readiness check returning 200 if MongoDB responds, else 503."""
    is_connected = await db_manager.ping()
    if is_connected:
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={"status": "ok", "database": "connected"},
        )
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"status": "degraded", "database": "disconnected"},
    )
