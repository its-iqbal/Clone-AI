"""Structured logging and correlation ID validation."""

import logging
import re
import sys
import uuid
from contextvars import ContextVar

# Strict pattern prevents log injection (newlines, control chars, ANSI escapes).
_CORRELATION_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{8,64}$")

correlation_id_ctx: ContextVar[str] = ContextVar("correlation_id", default="-")


def validate_correlation_id(raw_value: str | None) -> str:
    """Validate an incoming correlation ID or generate a fresh UUID4."""
    if raw_value is not None:
        candidate = raw_value.strip()
        if _CORRELATION_ID_PATTERN.fullmatch(candidate):
            return candidate
    return str(uuid.uuid4())


class CorrelationIdFilter(logging.Filter):
    """Attach the active request correlation_id to every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.correlation_id = correlation_id_ctx.get("-")
        return True


def configure_logging(level: str = "INFO") -> None:
    """Configure root logging with correlation ID context."""
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(CorrelationIdFilter())
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s | %(levelname)s | %(name)s | cid=%(correlation_id)s | %(message)s"
        )
    )

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(numeric_level)
