"""Bounded, process-local storage measurements that survive short HTTP requests."""

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from time import monotonic
from uuid import uuid4

import structlog

log = structlog.get_logger()

CACHE_STATS_MEASUREMENT_TIMEOUT_SECONDS = 120


def _now() -> datetime:
    return datetime.now(timezone.utc)


class _Collection:
    def __init__(self, collect: Callable[[], Awaitable[dict]]) -> None:
        self.completed_at: datetime | None = None
        self.completed_tick: float | None = None
        self.task = asyncio.create_task(self._run(collect))
        self.task.add_done_callback(self._report_failure)

    async def _run(self, collect: Callable[[], Awaitable[dict]]) -> dict:
        try:
            return await collect()
        finally:
            # Polls can observe a finished task before its done callbacks run.
            self.completed_tick = monotonic()
            self.completed_at = _now()

    @staticmethod
    def _report_failure(task: asyncio.Task[dict]) -> None:
        if not task.cancelled():
            error = task.exception()  # Retrieve failures even when the requesting tab has gone away.
            if error is not None:
                log.warning("storage_measurement_failed", error_type=type(error).__name__)


@dataclass
class _Measurement:
    id: str
    collection: _Collection
    started_at: datetime
    deadline: float
    expired_at: datetime | None = None

    def snapshot(self, tick: float) -> dict:
        task = self.collection.task
        completed_tick = self.collection.completed_tick
        if self.expired_at is None and (completed_tick if completed_tick is not None else tick) >= self.deadline:
            self.expired_at = _now()
            log.warning("storage_measurement_timed_out", measurement_id=self.id)
        result = {
            "id": self.id,
            "status": "running",
            "started_at": self.started_at,
            "completed_at": None,
            "stats": None,
            "error": None,
        }
        if self.expired_at is not None:
            result.update(
                status="failed",
                completed_at=self.expired_at,
                error="Storage measurement failed. Retry the measurement.",
            )
        elif task.done():
            result["completed_at"] = self.collection.completed_at or _now()
            if task.cancelled() or task.exception() is not None:
                result.update(status="failed", error="Storage measurement failed. Retry the measurement.")
            else:
                result.update(status="completed", stats=task.result())
        return result


class CacheStatsMeasurements:
    def __init__(self, collect: Callable[[], Awaitable[dict]], *, max_retained: int = 16) -> None:
        if max_retained < 2:
            raise ValueError("At least two measurements must be retained")
        self._collect = collect
        self._max_retained = max_retained
        self._loop: asyncio.AbstractEventLoop | None = None
        self._measurements: OrderedDict[str, _Measurement] = OrderedDict()
        self._active: _Measurement | None = None

    def get(self, measurement_id: str | None = None) -> dict:
        loop = asyncio.get_running_loop()
        if self._loop is not loop:
            self._loop = loop
            self._measurements.clear()
            self._active = None
        tick = monotonic()
        if measurement_id is not None:
            return self._measurements[measurement_id].snapshot(tick)
        if self._active is not None:
            active = self._active.snapshot(tick)
            if active["status"] == "running":
                return active
        while len(self._measurements) >= self._max_retained:
            self._measurements.popitem(last=False)
        # A retry gets a new deadline. The query or filesystem walk already
        # in flight keeps ownership of its resources until it finishes.
        if self._active is not None and not self._active.collection.task.done():
            collection = self._active.collection
        else:
            collection = _Collection(self._collect)
        measurement = _Measurement(str(uuid4()), collection, _now(), tick + CACHE_STATS_MEASUREMENT_TIMEOUT_SECONDS)
        self._measurements[measurement.id] = measurement
        self._active = measurement
        return measurement.snapshot(tick)
