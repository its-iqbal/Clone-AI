"""FastAPI application entry point for IQBAL AI."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import Settings, get_settings
from app.core.database import db_manager
from app.core.exceptions import apply_security_headers, register_exception_handlers
from app.core.health import router as health_router
from app.core.logging import (
    configure_logging,
    correlation_id_ctx,
    validate_correlation_id,
)
from app.modules.audit.router import audit_router
from app.modules.auth.router import auth_router, users_router
from app.modules.intelligence.router import chat_router, conversations_router
from app.modules.knowledge.router import knowledge_router
from app.modules.personality.router import personality_router

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage startup and clean shutdown of backend resources."""
    settings: Settings = getattr(app.state, "settings", None) or get_settings()
    db_manager.connect(settings)
    if not await db_manager.ping():
        logger.warning(
            "MongoDB is not reachable at startup; continuing in degraded DB state."
        )
    try:
        yield
    finally:
        await db_manager.close()


def create_app(settings_override: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI modular monolith application."""
    settings = settings_override or get_settings()
    configure_logging(settings.LOG_LEVEL)

    app = FastAPI(
        title=settings.APP_NAME,
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if settings.APP_ENV != "production" else None,
        redoc_url=None,
    )
    app.state.settings = settings
    if settings_override is not None:
        app.dependency_overrides[get_settings] = lambda: settings

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Correlation-ID"],
        expose_headers=["X-Correlation-ID", "Retry-After"],
    )

    @app.middleware("http")
    async def correlation_id_middleware(request: Request, call_next) -> Response:
        raw_cid = request.headers.get("X-Correlation-ID")
        cid = validate_correlation_id(raw_cid)
        request.state.correlation_id = cid
        token = correlation_id_ctx.set(cid)
        try:
            response = await call_next(request)
            apply_security_headers(
                response,
                request_path=request.url.path,
                settings=settings,
                correlation_id=cid,
            )
            return response
        finally:
            correlation_id_ctx.reset(token)

    register_exception_handlers(app)
    app.include_router(health_router, prefix=settings.API_V1_PREFIX)
    app.include_router(auth_router, prefix=settings.API_V1_PREFIX)
    app.include_router(users_router, prefix=settings.API_V1_PREFIX)
    app.include_router(audit_router, prefix=settings.API_V1_PREFIX)
    app.include_router(chat_router, prefix=settings.API_V1_PREFIX)
    app.include_router(conversations_router, prefix=settings.API_V1_PREFIX)
    app.include_router(knowledge_router, prefix=settings.API_V1_PREFIX)
    app.include_router(personality_router, prefix=settings.API_V1_PREFIX)
    return app


app = create_app()
