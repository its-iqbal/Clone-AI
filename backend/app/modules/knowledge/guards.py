"""In-process concurrency guards for document ingestion and mutation operations."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager


class DocumentConcurrencyError(Exception):
    """Raised when concurrent mutations target the same document or content hash."""


class DocumentOperationGuard:
    """Prevents concurrent in-flight writes on the same `document_id` or `file_hash`."""

    def __init__(self) -> None:
        self._active_documents: set[str] = set()
        self._active_hashes: set[str] = set()
        self._lock = asyncio.Lock()

    @asynccontextmanager
    async def acquire_document(self, document_id: str) -> AsyncIterator[None]:
        """Acquire exclusive mutation lock for `document_id` or fail fast."""
        cleaned_id = document_id.strip()
        if not cleaned_id:
            raise ValueError("document_id must not be empty.")

        async with self._lock:
            if cleaned_id in self._active_documents:
                raise DocumentConcurrencyError(
                    "Another operation is currently in progress for this document."
                )
            self._active_documents.add(cleaned_id)

        try:
            yield
        finally:
            async with self._lock:
                self._active_documents.discard(cleaned_id)

    @asynccontextmanager
    async def acquire_hash(self, file_hash: str) -> AsyncIterator[None]:
        """Acquire exclusive ingestion lock for `file_hash` or fail fast."""
        cleaned_hash = file_hash.strip()
        if not cleaned_hash:
            raise ValueError("file_hash must not be empty.")

        async with self._lock:
            if cleaned_hash in self._active_hashes:
                raise DocumentConcurrencyError(
                    "An identical document upload is currently being processed."
                )
            self._active_hashes.add(cleaned_hash)

        try:
            yield
        finally:
            async with self._lock:
                self._active_hashes.discard(cleaned_hash)
