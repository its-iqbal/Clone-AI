"""Local rate-limiting and per-conversation concurrency guards for chat."""

import asyncio
import math
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager


class RateLimitExceededError(Exception):
    """Raised when a user exceeds the allowed local request rate."""

    def __init__(self, retry_after_seconds: int) -> None:
        self.retry_after_seconds = max(1, int(retry_after_seconds))
        super().__init__(
            f"Rate limit exceeded. Retry in {self.retry_after_seconds} seconds."
        )


class ConversationConcurrencyError(Exception):
    """Raised when concurrent updates target the same conversation."""


class InMemoryUserRateLimiter:
    """Sliding-window per-user rate safeguard for local development.

    Keyed exclusively by server-resolved `user_id` so client headers cannot
    spoof or bypass limits. Distributed multi-worker enforcement arrives in Phase 5.
    """

    def __init__(
        self,
        *,
        max_requests: int = 20,
        window_seconds: int = 60,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if max_requests < 1:
            raise ValueError("max_requests must be >= 1.")
        if window_seconds < 1:
            raise ValueError("window_seconds must be >= 1.")
        self._max_requests = max_requests
        self._window_seconds = window_seconds
        self._clock = clock or time.monotonic
        self._buckets: dict[str, deque[float]] = {}
        self._lock = asyncio.Lock()

    async def check_and_consume(self, user_id: str) -> None:
        """Record one request slot for `user_id` or raise RateLimitExceededError."""
        cleaned_user_id = user_id.strip()
        if not cleaned_user_id:
            raise ValueError("user_id must not be empty.")

        async with self._lock:
            now = self._clock()
            cutoff = now - self._window_seconds

            # Opportunistically prune expired buckets from inactive users.
            stale_users = [
                uid
                for uid, entries in self._buckets.items()
                if uid != cleaned_user_id and (not entries or entries[-1] <= cutoff)
            ]
            for stale_uid in stale_users:
                del self._buckets[stale_uid]

            bucket = self._buckets.get(cleaned_user_id)
            if bucket is None:
                bucket = deque()
                self._buckets[cleaned_user_id] = bucket

            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= self._max_requests:
                remaining = self._window_seconds - (now - bucket[0])
                raise RateLimitExceededError(max(1, math.ceil(remaining)))

            bucket.append(now)


class ConversationTurnGuard:
    """Prevents simultaneous in-flight writes to the same conversation_id."""

    def __init__(self) -> None:
        self._active_conversations: set[str] = set()
        self._lock = asyncio.Lock()

    @asynccontextmanager
    async def acquire(self, conversation_id: str) -> AsyncIterator[None]:
        """Acquire exclusive turn processing for `conversation_id` or fail fast."""
        cleaned_id = conversation_id.strip()
        if not cleaned_id:
            raise ValueError("conversation_id must not be empty.")

        async with self._lock:
            if cleaned_id in self._active_conversations:
                raise ConversationConcurrencyError(
                    "Another message is currently being processed for this conversation."
                )
            self._active_conversations.add(cleaned_id)

        try:
            yield
        finally:
            async with self._lock:
                self._active_conversations.discard(cleaned_id)
