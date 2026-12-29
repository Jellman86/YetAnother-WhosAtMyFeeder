"""Keep a live event's stage and handler deadlines aligned during worker recovery."""

import asyncio
import math
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any


@dataclass
class _Deadline:
    owner: asyncio.Task[Any] | None
    timer: asyncio.Timeout
    original: float
    active: bool = True


_deadlines: ContextVar[tuple[_Deadline, ...]] = ContextVar("live_classification_deadlines", default=())


@asynccontextmanager
async def live_classification_timeout(seconds: float) -> AsyncIterator[asyncio.Timeout]:
    original = asyncio.get_running_loop().time() + seconds
    async with asyncio.timeout_at(original) as timer:
        deadline = _Deadline(asyncio.current_task(), timer, original)
        token = _deadlines.set((*_deadlines.get(), deadline))
        try:
            yield timer
        finally:
            deadline.active = False
            _deadlines.reset(token)


def capture_live_recovery_allowance() -> Callable[[float], None]:
    # A recording replay or another background task may inherit the context.
    # Only this request can hand its active timers to the coordinator runner.
    owner = asyncio.current_task()
    deadlines = tuple(deadline for deadline in _deadlines.get() if deadline.owner is owner)

    def allow(seconds: float) -> None:
        if seconds <= 0 or not math.isfinite(seconds):
            return
        if any(not deadline.active or deadline.timer.expired() for deadline in deadlines):
            return
        inner_deadline = 0.0
        for deadline in reversed(deadlines):
            current = deadline.timer.when()
            if current is None:
                continue
            # An earlier outer timeout must leave time for the recovering stage.
            extended = max(deadline.original + seconds, inner_deadline)
            # Multiple observations of one recovery must not stack extensions.
            if extended > current:
                deadline.timer.reschedule(extended)
            inner_deadline = max(current, extended)

    return allow
