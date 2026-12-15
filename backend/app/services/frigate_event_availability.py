"""Short-lived upstream Frigate event answers shared across concurrent requests.

Concurrent list loads otherwise ask Frigate about the same events independently.
This coordinator deduplicates in-flight checks per event, caps process-wide
upstream concurrency, and briefly caches authoritative Frigate answers
(``found`` and ``not_found``) without caching transient errors or local media
flags.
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
DEFAULT_INCOMPLETE_FOUND_TTL_SECONDS = 10.0
DEFAULT_NOT_FOUND_TTL_SECONDS = 30.0
DEFAULT_MAX_ENTRIES = 2048
DEFAULT_CONCURRENCY = 12

AvailabilityCheck = Callable[[str], Awaitable[EventAvailability]]


@dataclass(frozen=True)
class _CachedAvailability:
    value: EventAvailability
    expires_at: float


class FrigateEventAvailability:
    """Deduplicate, bound, and briefly cache upstream Frigate availability checks."""

    def __init__(
        self,
        *,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        incomplete_found_ttl_seconds: float = DEFAULT_INCOMPLETE_FOUND_TTL_SECONDS,
        not_found_ttl_seconds: float = DEFAULT_NOT_FOUND_TTL_SECONDS,
        max_entries: int = DEFAULT_MAX_ENTRIES,
        concurrency: int = DEFAULT_CONCURRENCY,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._ttl = max(0.0, float(ttl_seconds))
        self._incomplete_found_ttl = max(0.0, float(incomplete_found_ttl_seconds))
        self._not_found_ttl = max(0.0, float(not_found_ttl_seconds))
        self._max_entries = max(1, int(max_entries))
        self._clock = clock or time.monotonic
        self._cache: dict[str, _CachedAvailability] = {}
        self._inflight: dict[str, asyncio.Task[EventAvailability]] = {}
        self._concurrency = max(1, int(concurrency))
        self._semaphore = asyncio.Semaphore(self._concurrency)

    def cached(self, event_id: str) -> EventAvailability | None:
        """Return a fresh cached upstream answer, or ``None`` if absent or expired."""
        entry = self._cache.get(event_id)
        if entry is None:
            return None
        if entry.expires_at <= self._clock():
            self._cache.pop(event_id, None)
            return None
        # Refresh insertion position for LRU eviction.
        self._cache.pop(event_id, None)
        self._cache[event_id] = entry
        return entry.value.copy()

    def invalidate(self, event_id: str) -> None:
        """Remove any cached answer for ``event_id``."""
        self._cache.pop(event_id, None)

    async def resolve(
        self,
        event_id: str,
        check: AvailabilityCheck,
        *,
        use_cache: bool = True,
    ) -> EventAvailability:
        """Return an upstream answer, joining an active check for ``event_id`` when present.

        When ``use_cache`` is ``True``, a fresh cached ``found`` or ``not_found`` answer
        is returned immediately. When ``use_cache`` is ``False``, cached entries are
        skipped, while any already-running check is still joined and its authoritative
        answer refreshes the cache.
        """
        if use_cache:
            cached = self.cached(event_id)
            if cached is not None:
                return cached
        task = self._inflight.get(event_id)
        if task is None:
            task = self._start(event_id, check)
        return (await asyncio.shield(task)).copy()

    async def resolve_many(
        self,
        event_ids: Iterable[str],
        check: AvailabilityCheck,
        *,
        use_cache: bool = True,
    ) -> dict[str, EventAvailability]:
        """Resolve unique event ids while preserving their first-seen order."""
        unique_ids = list(dict.fromkeys(event_ids))
        if not unique_ids:
            return {}
        answers = await asyncio.gather(*(self.resolve(event_id, check, use_cache=use_cache) for event_id in unique_ids))
        return dict(zip(unique_ids, answers, strict=True))

    def _ttl_for(self, answer: EventAvailability) -> float:
        status = answer["frigate_event_check"]
        if status == "found":
            return self._ttl if answer.get("has_clip") else self._incomplete_found_ttl
        if status == "not_found":
            return self._not_found_ttl
        return 0.0

    def _start(self, event_id: str, check: AvailabilityCheck) -> asyncio.Task[EventAvailability]:
        async def run() -> EventAvailability:
            try:
                async with self._semaphore:
                    answer = (await check(event_id)).copy()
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
                log.warning("Frigate event availability check failed", event_id=event_id, error=str(error))

        task.add_done_callback(report_failure)
        return task

    def _store(self, event_id: str, answer: EventAvailability) -> None:
        ttl = self._ttl_for(answer)
        if ttl <= 0.0:
            self._cache.pop(event_id, None)
            return
        now = self._clock()
        self._cache.pop(event_id, None)
        self._cache[event_id] = _CachedAvailability(answer.copy(), now + ttl)
        if len(self._cache) > self._max_entries:
            expired = [key for key, entry in self._cache.items() if entry.expires_at <= now]
            for key in expired:
                self._cache.pop(key, None)
            while len(self._cache) > self._max_entries:
                self._cache.pop(next(iter(self._cache)))

    def reset(self) -> None:
        """Synchronously cancel pending checks and clear cached answers."""
        for task in list(self._inflight.values()):
            task.cancel()
        self._inflight.clear()
        self._cache.clear()
        self._semaphore = asyncio.Semaphore(self._concurrency)

    async def clear(self) -> None:
        """Cancel pending checks and clear cached answers; used by tests and shutdown."""
        tasks = list(self._inflight.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._inflight.clear()
        self._cache.clear()
        self._semaphore = asyncio.Semaphore(self._concurrency)


frigate_event_availability = FrigateEventAvailability()
