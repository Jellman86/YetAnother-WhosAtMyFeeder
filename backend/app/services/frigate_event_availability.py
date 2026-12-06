"""Short-lived Frigate event answers shared by every events-list request.

Concurrent page loads otherwise ask Frigate about the same events independently.
This coordinator provides stale-while-revalidate reads, one in-flight request per
event and a process-wide concurrency limit.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass

import structlog

from app.services.frigate_event_check import EventAvailability

log = structlog.get_logger()

DEFAULT_TTL_SECONDS = 60.0
DEFAULT_MAX_ENTRIES = 2048
DEFAULT_CONCURRENCY = 6

AvailabilityCheck = Callable[[str], Awaitable[EventAvailability]]


@dataclass(frozen=True)
class _CachedAvailability:
    value: EventAvailability
    expires_at: float


class FrigateEventAvailability:
    """Deduplicate, bound and briefly cache event availability checks."""

    def __init__(
        self,
        *,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        max_entries: int = DEFAULT_MAX_ENTRIES,
        concurrency: int = DEFAULT_CONCURRENCY,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._ttl = max(0.0, float(ttl_seconds))
        self._max_entries = max(1, int(max_entries))
        self._clock = clock or time.monotonic
        self._cache: dict[str, _CachedAvailability] = {}
        self._inflight: dict[str, asyncio.Task[EventAvailability]] = {}
        self._concurrency = max(1, int(concurrency))
        self._semaphore = asyncio.Semaphore(self._concurrency)

    def cached(self, event_id: str, *, allow_stale: bool = False) -> EventAvailability | None:
        """Return a cached answer, optionally while it is being refreshed."""
        entry = self._cache.get(event_id)
        if entry is None:
            return None
        if not allow_stale and entry.expires_at <= self._clock():
            return None
        return entry.value.copy()

    async def resolve(self, event_id: str, check: AvailabilityCheck) -> EventAvailability:
        """Return a fresh answer, joining an identical check already in flight."""
        cached = self.cached(event_id)
        if cached is not None:
            return cached
        task = self._inflight.get(event_id)
        if task is None:
            task = self._start(event_id, check)
        return (await asyncio.shield(task)).copy()

    async def resolve_many(self, event_ids: Iterable[str], check: AvailabilityCheck) -> dict[str, EventAvailability]:
        """Resolve unique event ids while preserving their first-seen order."""
        unique_ids = list(dict.fromkeys(event_ids))
        answers = await asyncio.gather(*(self.resolve(event_id, check) for event_id in unique_ids))
        return dict(zip(unique_ids, answers, strict=True))

    def refresh(self, event_ids: Iterable[str], check: AvailabilityCheck) -> None:
        """Start missing or stale checks without making the current response wait."""
        for event_id in dict.fromkeys(event_ids):
            if self.cached(event_id) is None and event_id not in self._inflight:
                self._start(event_id, check)

    def _start(self, event_id: str, check: AvailabilityCheck) -> asyncio.Task[EventAvailability]:
        async def run() -> EventAvailability:
            try:
                async with self._semaphore:
                    answer = await check(event_id)
                if answer["frigate_event_check"] in {"found", "not_found"}:
                    self._store(event_id, answer)
                return answer
            finally:
                if self._inflight.get(event_id) is asyncio.current_task():
                    self._inflight.pop(event_id, None)

        task = asyncio.create_task(run(), name=f"frigate_event_availability:{event_id}")
        self._inflight[event_id] = task

        def report_failure(completed: asyncio.Task[EventAvailability]) -> None:
            try:
                completed.result()
            except asyncio.CancelledError:
                pass
            except Exception as error:  # pragma: no cover - checks normally return a failed answer
                log.warning("Background Frigate event check failed", event_id=event_id, error=str(error))

        task.add_done_callback(report_failure)
        return task

    def _store(self, event_id: str, answer: EventAvailability) -> None:
        now = self._clock()
        self._cache.pop(event_id, None)
        self._cache[event_id] = _CachedAvailability(answer.copy(), now + self._ttl)
        # Expired answers remain useful as stale-while-revalidate fallbacks. In
        # particular, refreshing one event must not discard another event's last
        # successful answer while that event is still in flight (or if its refresh
        # fails). The entry bound below is the cache's eviction policy.
        while len(self._cache) > self._max_entries:
            self._cache.pop(next(iter(self._cache)))

    async def clear(self) -> None:
        """Cancel pending checks and clear answers; used by tests and shutdown."""
        tasks = list(self._inflight.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._inflight.clear()
        self._cache.clear()
        self._semaphore = asyncio.Semaphore(self._concurrency)

    async def wait_for_refreshes(self) -> None:
        """Wait for the currently scheduled refreshes; useful for deterministic tests."""
        tasks = list(self._inflight.values())
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


frigate_event_availability = FrigateEventAvailability()
