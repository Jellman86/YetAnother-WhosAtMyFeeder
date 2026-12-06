import asyncio

import pytest

from app.services.frigate_event_availability import FrigateEventAvailability


ANSWER = {
    "has_frigate_event": True,
    "frigate_event_check": "found",
    "has_clip": True,
    "has_snapshot": True,
}


@pytest.mark.asyncio
async def test_concurrent_readers_share_one_check_per_event():
    coordinator = FrigateEventAvailability()
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def check(_event_id):
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return ANSWER

    readers = [asyncio.create_task(coordinator.resolve("evt", check)) for _ in range(20)]
    await started.wait()
    assert calls == 1

    release.set()
    assert await asyncio.gather(*readers) == [ANSWER] * 20


@pytest.mark.asyncio
async def test_checks_share_one_process_wide_concurrency_limit():
    coordinator = FrigateEventAvailability(concurrency=6)
    active = 0
    peak = 0

    async def check(_event_id):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        return ANSWER

    answers = await coordinator.resolve_many((f"evt-{index}" for index in range(18)), check)

    assert len(answers) == 18
    assert peak == 6


@pytest.mark.asyncio
async def test_stale_answer_is_served_while_one_refresh_runs():
    now = 10.0
    coordinator = FrigateEventAvailability(ttl_seconds=60, clock=lambda: now)

    async def initial(_event_id):
        return ANSWER

    assert await coordinator.resolve("evt", initial) == ANSWER
    now = 71.0

    started = asyncio.Event()
    release = asyncio.Event()
    refreshed = {**ANSWER, "has_clip": False}

    async def refresh(_event_id):
        started.set()
        await release.wait()
        return refreshed

    coordinator.refresh(["evt", "evt"], refresh)
    await started.wait()
    assert coordinator.cached("evt", allow_stale=True) == ANSWER
    release.set()
    await coordinator.wait_for_refreshes()
    assert coordinator.cached("evt") == refreshed


@pytest.mark.asyncio
async def test_refreshing_one_event_keeps_another_stale_answer_until_replaced():
    now = 10.0
    coordinator = FrigateEventAvailability(ttl_seconds=60, clock=lambda: now)

    async def initial(_event_id):
        return ANSWER

    await coordinator.resolve_many(["evt-a", "evt-b"], initial)
    now = 71.0

    b_started = asyncio.Event()
    b_release = asyncio.Event()

    async def refresh_b(_event_id):
        b_started.set()
        await b_release.wait()
        return {**ANSWER, "has_snapshot": False}

    coordinator.refresh(["evt-b"], refresh_b)
    await b_started.wait()

    async def refresh_a(_event_id):
        return {**ANSWER, "has_clip": False}

    await coordinator.resolve("evt-a", refresh_a)
    assert coordinator.cached("evt-b", allow_stale=True) == ANSWER

    b_release.set()
    await coordinator.wait_for_refreshes()
    assert coordinator.cached("evt-b") == {**ANSWER, "has_snapshot": False}
