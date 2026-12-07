"""MongoDB connection management using PyMongo's native AsyncMongoClient."""

import logging
from typing import Any

from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import PyMongoError

from app.core.config import Settings

logger = logging.getLogger(__name__)


class DatabaseManager:
    """Manages the AsyncMongoClient lifecycle without using deprecated Motor."""

    def __init__(self) -> None:
        self._client: AsyncMongoClient[dict[str, Any]] | None = None
        self._db: AsyncDatabase[dict[str, Any]] | None = None

    @property
    def client(self) -> AsyncMongoClient[dict[str, Any]] | None:
        """Return the active AsyncMongoClient if initialized."""
        return self._client

    @property
    def database(self) -> AsyncDatabase[dict[str, Any]]:
        """Return the configured AsyncDatabase or raise if uninitialized."""
        if self._db is None:
            raise RuntimeError("Database connection is not initialized.")
        return self._db

    def connect(self, settings: Settings) -> None:
        """Initialize the AsyncMongoClient pool (non-blocking)."""
        if self._client is not None:
            return
        self._client = AsyncMongoClient(
            settings.MONGODB_URI,
            serverSelectionTimeoutMS=settings.MONGODB_SERVER_SELECTION_TIMEOUT_MS,
            connectTimeoutMS=settings.MONGODB_CONNECT_TIMEOUT_MS,
        )
        self._db = self._client[settings.MONGODB_DB_NAME]
        logger.info("MongoDB AsyncMongoClient initialized for db=%s", settings.MONGODB_DB_NAME)

    async def ping(self) -> bool:
        """Check MongoDB reachability without leaking connection details."""
        if self._client is None:
            return False
        try:
            result = await self._client.admin.command("ping")
            return bool(result.get("ok") == 1)
        except (PyMongoError, TimeoutError, OSError) as exc:
            logger.warning("MongoDB ping failed: %s", type(exc).__name__)
            return False

    async def close(self) -> None:
        """Close the AsyncMongoClient cleanly on application shutdown."""
        if self._client is not None:
            await self._client.close()
            self._client = None
            self._db = None
            logger.info("MongoDB AsyncMongoClient closed cleanly.")


db_manager = DatabaseManager()


def get_database() -> AsyncDatabase[dict[str, Any]]:
    """FastAPI dependency returning the active AsyncDatabase."""
    return db_manager.database
