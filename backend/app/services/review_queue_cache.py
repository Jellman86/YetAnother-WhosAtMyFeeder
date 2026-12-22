"""Short-TTL cache with single-flight coalescing for GET /api/events/review-queue (#1291)."""

import asyncio
from collections.abc import Awaitable, Callable
import time
from typing import Any, TypeVar

T = TypeVar("T")

REVIEW_QUEUE_CACHE_TTL_SECONDS = 30.0
REVIEW_QUEUE_CACHE_MAX_ENTRIES = 64
_monotonic = time.monotonic


class ReviewQueueCache:
    """Bounded short-TTL cache with single-flight coalescing and generation-safe invalidation."""

    def __init__(
        self,
        *,
        ttl_seconds: float = REVIEW_QUEUE_CACHE_TTL_SECONDS,
        max_entries: int = REVIEW_QUEUE_CACHE_MAX_ENTRIES,
    ) -> None:
        self._ttl_seconds = ttl_seconds
        self._max_entries = max(1, int(max_entries))
        self._entries: dict[tuple[Any, ...], tuple[float, Any]] = {}
        self._in_flight: dict[tuple[int, tuple[Any, ...]], asyncio.Future[Any]] = {}
        self._generation = 0

    def _get_fresh(self, key: tuple[Any, ...], now: float) -> tuple[bool, Any]:
        entry = self._entries.get(key)
        if entry is None:
            return False, None
        stored_at, value = entry
        if (now - stored_at) < self._ttl_seconds:
            return True, value
        self._entries.pop(key, None)
        return False, None

    def _store(self, key: tuple[Any, ...], value: Any, now: float) -> None:
        if key in self._entries:
            self._entries.pop(key, None)
        elif len(self._entries) >= self._max_entries:
            oldest_key = next(iter(self._entries))
            self._entries.pop(oldest_key, None)
        self._entries[key] = (now, value)

    async def get_or_compute(
        self,
        key: tuple[Any, ...],
        compute: Callable[[], Awaitable[T]],
    ) -> T:
        now = _monotonic()
        found, cached = self._get_fresh(key, now)
        if found:
            return cached

        generation = self._generation
        flight_key = (generation, key)
        existing = self._in_flight.get(flight_key)
        if existing is not None:
            return await asyncio.shield(existing)

        async def _run_single_flight() -> T:
            try:
                result = await compute()
                if self._generation == generation:
                    self._store(key, result, _monotonic())
                return result
            finally:
                if self._in_flight.get(flight_key) is task:
                    self._in_flight.pop(flight_key, None)

        task: asyncio.Task[T] = asyncio.create_task(_run_single_flight())
        self._in_flight[flight_key] = task

        def _consume_exception(done_task: asyncio.Task[T]) -> None:
            if not done_task.cancelled():
                done_task.exception()

        task.add_done_callback(_consume_exception)
        # Shield so a disconnected leader does not cancel the shared compute for coalesced waiters.
        return await asyncio.shield(task)

    def invalidate(self) -> None:
        """Drop cached entries and advance generation so in-flight reads never store stale results."""
        self._generation += 1
        self._entries.clear()
        self._in_flight.clear()


review_queue_cache = ReviewQueueCache()


def invalidate_review_queue_cache() -> None:
    review_queue_cache.invalidate()
    # The day summary counts the same captures the queue just changed.
    from app.services.daily_summary_cache import invalidate_daily_summary_cache

    invalidate_daily_summary_cache()
