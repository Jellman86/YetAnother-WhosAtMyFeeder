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

    def __init__(self, generation: int, key: tuple[Any, ...]) -> None:
        self.generation = generation
        self.key = key
        self.waiters = 0
        #: Its turn has come: it holds the gate and is computing.
        self.computing = False
        self.task: asyncio.Task[Any] | None = None


class ReviewQueueCache:
    """Bounded short-TTL cache with single-flight coalescing and generation-safe invalidation.

    At most one computation runs at a time: two long history reads side by side
    take about twice as long as the same two in turn, so running them together
    helps neither caller. A computation nobody is waiting for is cancelled when
    an invalidation has superseded it, so a burst of edits cannot leave several
    database reads running after their callers have gone, or when another read
    is waiting for its turn, so a page somebody asked for never queues behind
    one the browser gave up on (#1390). A read under way gives way only once:
    two pages slower than their browsers' patience would otherwise stop each
    other for ever. Otherwise it is finished and kept: a browser that timed out
    finds the answer when it asks again.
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
        #: Every computation not finished yet, superseded ones included.
        self._unfinished: set[_Flight] = set()
        #: Reads stopped to let another have its turn, and not answered since.
        self._gave_way: set[tuple[Any, ...]] = set()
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
        self._gave_way.discard(key)

    def _cancel_if_abandoned(self, flight: _Flight) -> None:
        task = flight.task
        if flight.waiters > 0 or task is None or task.done():
            return
        if flight.generation == self._generation:
            if not self._turn_wanted():
                return
            # One that has not started loses no work, so only a read under way is spared a second time.
            if flight.computing:
                if flight.key in self._gave_way:
                    return
                if len(self._gave_way) >= self._max_entries:
                    self._gave_way.clear()
                self._gave_way.add(flight.key)
        # Out of reach first: a new caller must not join a computation that is stopping.
        for flight_key, joinable in list(self._in_flight.items()):
            if joinable is flight:
                del self._in_flight[flight_key]
        task.cancel()

    def _turn_wanted(self) -> bool:
        """Whether somebody is waiting for a computation that has not had its turn."""
        return any(flight.waiters > 0 and not flight.computing for flight in self._unfinished)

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
            flight = _Flight(generation, key)
            self._in_flight[flight_key] = flight
            self._unfinished.add(flight)

            async def _run_single_flight() -> T:
                try:
                    # One computation per cache holds the gate, and the database
                    # connection is taken only inside ``compute``.
                    async with self._compute_gate:
                        flight.computing = True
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

            def _finished(done_task: asyncio.Task[T], finished: _Flight = flight) -> None:
                self._unfinished.discard(finished)
                if not done_task.cancelled():
                    done_task.exception()

            task.add_done_callback(_finished)

        flight.waiters += 1
        for other in list(self._unfinished):
            self._cancel_if_abandoned(other)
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
        self._gave_way.clear()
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
