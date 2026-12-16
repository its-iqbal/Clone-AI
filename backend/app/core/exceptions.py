"""Safe global exception handlers that never leak secrets or stack traces."""

import logging

from fastapi import FastAPI, Request, Response, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pymongo.errors import PyMongoError

from app.core.config import Settings, get_settings
from app.core.logging import correlation_id_ctx

logger = logging.getLogger(__name__)


def apply_security_headers(
    response: Response,
    *,
    request_path: str,
    settings: Settings,
    correlation_id: str,
    force_no_store: bool = False,
) -> None:
    """Apply consistent security, correlation, cache, and production HSTS headers."""
    response.headers["X-Correlation-ID"] = correlation_id
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")

    health_prefix = f"{settings.API_V1_PREFIX}/health"
    is_health = request_path in {health_prefix, f"{health_prefix}/db"}
    is_api = (
        request_path == settings.API_V1_PREFIX
        or request_path.startswith(f"{settings.API_V1_PREFIX}/")
    )
    if force_no_store or (is_api and not is_health):
        response.headers.setdefault("Cache-Control", "no-store")
    if settings.APP_ENV == "production":
        response.headers.setdefault(
            "Strict-Transport-Security",
            "max-age=31536000; includeSubDomains",
        )


def register_exception_handlers(app: FastAPI) -> None:
    """Register global exception handlers on the FastAPI application."""

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # Strip raw `input`, `ctx`, and `url` fields so rejected secrets never echo back.
        sanitized_errors = [
            {
                "type": err.get("type", "validation_error"),
                "loc": err.get("loc", ()),
                "msg": err.get("msg", "Invalid value."),
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={
                "detail": "Request validation failed.",
                "errors": jsonable_encoder(sanitized_errors),
                "correlation_id": correlation_id_ctx.get("-"),
            },
        )

    @app.exception_handler(PyMongoError)
    async def pymongo_exception_handler(
        request: Request, exc: PyMongoError
    ) -> JSONResponse:
        logger.error("Database operation failed: %s", type(exc).__name__)
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "detail": "Database service is temporarily unavailable.",
                "correlation_id": correlation_id_ctx.get("-"),
            },
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        logger.exception("Unhandled application error: %s", type(exc).__name__)
        cid = getattr(request.state, "correlation_id", None) or correlation_id_ctx.get("-")
        settings = getattr(request.app.state, "settings", None) or get_settings()
        response = JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "detail": "An internal server error occurred.",
                "correlation_id": cid,
            },
        )
        apply_security_headers(
            response,
            request_path=request.url.path,
            settings=settings,
            correlation_id=cid,
            force_no_store=settings.API_V1_PREFIX in request.url.path,
        )
        return response
