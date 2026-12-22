"""Short-TTL cache with single-flight coalescing for GET /api/events/review-queue (#1291)."""

import asyncio
from collections.abc import Awaitable, Callable
import time
from typing import Any, TypeVar

T = TypeVar("T")

REVIEW_QUEUE_CACHE_TTL_SECONDS = 30.0
REVIEW_QUEUE_CACHE_MAX_ENTRIES = 64
_monotonic = time.monotonic


class _Flight:
    """One in-flight computation and the callers still waiting for it."""

    def __init__(self, generation: int) -> None:
        self.generation = generation
        self.waiters = 0
        self.task: asyncio.Task[Any] | None = None


class ReviewQueueCache:
    """Bounded short-TTL cache with single-flight coalescing and generation-safe invalidation.

    At most one computation runs at a time. A computation superseded by an
    invalidation is cancelled once nobody is waiting for it, so a burst of
    edits cannot leave several database reads running after their callers
    have gone.
    """

    def __init__(
        self,
        *,
        ttl_seconds: float = REVIEW_QUEUE_CACHE_TTL_SECONDS,
        max_entries: int = REVIEW_QUEUE_CACHE_MAX_ENTRIES,
    ) -> None:
        self._ttl_seconds = ttl_seconds
        self._max_entries = max(1, int(max_entries))
        self._entries: dict[tuple[Any, ...], tuple[float, Any]] = {}
        self._in_flight: dict[tuple[int, tuple[Any, ...]], _Flight] = {}
        self._generation = 0
        self._compute_gate = asyncio.Semaphore(1)
        self._active_computes = 0
        self.max_active_computes = 0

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

    def _cancel_if_abandoned(self, flight: _Flight) -> None:
        task = flight.task
        if flight.waiters > 0 or task is None or task.done():
            return
        if flight.generation == self._generation:
            return
        task.cancel()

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
        flight = self._in_flight.get(flight_key)
        if flight is None or flight.task is None or flight.task.done():
            flight = _Flight(generation)
            self._in_flight[flight_key] = flight

            async def _run_single_flight() -> T:
                try:
                    # One computation per cache holds the gate, and the database
                    # connection is taken only inside ``compute``.
                    async with self._compute_gate:
                        self._active_computes += 1
                        self.max_active_computes = max(self.max_active_computes, self._active_computes)
                        try:
                            result = await compute()
                        finally:
                            self._active_computes -= 1
                    if self._generation == generation:
                        self._store(key, result, _monotonic())
                    return result
                finally:
                    if self._in_flight.get(flight_key) is flight:
                        self._in_flight.pop(flight_key, None)

            task: asyncio.Task[T] = asyncio.create_task(_run_single_flight())
            flight.task = task

            def _consume_exception(done_task: asyncio.Task[T]) -> None:
                if not done_task.cancelled():
                    done_task.exception()

            task.add_done_callback(_consume_exception)

        flight.waiters += 1
        try:
            # Shield so a disconnected leader does not cancel the shared compute for coalesced waiters.
            return await asyncio.shield(flight.task)
        finally:
            flight.waiters -= 1
            self._cancel_if_abandoned(flight)

    def invalidate(self) -> None:
        """Drop cached entries and stop computations nobody is waiting for."""
        self._generation += 1
        self._entries.clear()
        abandoned = list(self._in_flight.values())
        self._in_flight.clear()
        for flight in abandoned:
            self._cancel_if_abandoned(flight)


review_queue_cache = ReviewQueueCache()


def invalidate_review_queue_cache() -> None:
    review_queue_cache.invalidate()
    # The day summary and list caches read the same captures the queue just changed.
    from app.services.daily_summary_cache import invalidate_daily_summary_cache
    from app.services.list_read_cache import invalidate_list_read_caches

    invalidate_daily_summary_cache()
    invalidate_list_read_caches()
