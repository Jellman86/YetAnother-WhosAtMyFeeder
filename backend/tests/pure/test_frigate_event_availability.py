import asyncio

import pytest

from app.services.frigate_event_availability import (
    DEFAULT_CONCURRENCY,
    DEFAULT_INCOMPLETE_FOUND_TTL_SECONDS,
    DEFAULT_MAX_ENTRIES,
    DEFAULT_NOT_FOUND_TTL_SECONDS,
    DEFAULT_TTL_SECONDS,
    FrigateEventAvailability,
)


FOUND_WITH_CLIP = {
    "has_frigate_event": True,
    "frigate_event_check": "found",
    "has_clip": True,
    "has_snapshot": True,
}

FOUND_WITHOUT_CLIP = {
    "has_frigate_event": True,
    "frigate_event_check": "found",
    "has_clip": False,
    "has_snapshot": True,
}

NOT_FOUND = {
    "has_frigate_event": False,
    "frigate_event_check": "not_found",
    "has_clip": False,
    "has_snapshot": False,
}


def test_default_limits_and_ttls_match_hardened_contract():
    assert DEFAULT_CONCURRENCY == 12
    assert DEFAULT_TTL_SECONDS == 60.0
    assert DEFAULT_INCOMPLETE_FOUND_TTL_SECONDS == 10.0
    assert DEFAULT_NOT_FOUND_TTL_SECONDS == 30.0
    assert DEFAULT_MAX_ENTRIES == 2048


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
        return FOUND_WITH_CLIP

    readers = [asyncio.create_task(coordinator.resolve("evt", check)) for _ in range(20)]
    await started.wait()
    assert calls == 1

    release.set()
    results = await asyncio.gather(*readers)
    assert results == [FOUND_WITH_CLIP] * 20
    assert len({id(item) for item in results}) == 20


@pytest.mark.asyncio
async def test_checks_share_one_process_wide_concurrency_limit():
    coordinator = FrigateEventAvailability()
    active = 0
    peak = 0

    async def check(_event_id):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        return FOUND_WITH_CLIP

    answers = await coordinator.resolve_many((f"evt-{index}" for index in range(30)), check)

    assert len(answers) == 30
    assert peak == DEFAULT_CONCURRENCY


@pytest.mark.asyncio
async def test_custom_concurrency_limit_is_enforced_across_concurrent_batches():
    coordinator = FrigateEventAvailability(concurrency=4)
    active = 0
    peak = 0

    async def check(_event_id):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        return FOUND_WITH_CLIP

    first, second = await asyncio.gather(
        coordinator.resolve_many((f"batch-a-{i}" for i in range(10)), check),
        coordinator.resolve_many((f"batch-b-{i}" for i in range(10)), check),
    )

    assert len(first) == 10
    assert len(second) == 10
    assert peak == 4


@pytest.mark.asyncio
async def test_ttl_distinguishes_complete_found_incomplete_found_and_not_found():
    now = 100.0
    coordinator = FrigateEventAvailability(clock=lambda: now)
    calls: dict[str, int] = {"complete": 0, "incomplete": 0, "missing": 0}

    async def check(event_id: str):
        calls[event_id] += 1
        if event_id == "complete":
            return FOUND_WITH_CLIP
        if event_id == "incomplete":
            return FOUND_WITHOUT_CLIP
        return NOT_FOUND

    await coordinator.resolve_many(["complete", "incomplete", "missing"], check)
    assert calls == {"complete": 1, "incomplete": 1, "missing": 1}

    # Still fresh at +9s for all three.
    now = 109.0
    await coordinator.resolve_many(["complete", "incomplete", "missing"], check)
    assert calls == {"complete": 1, "incomplete": 1, "missing": 1}

    # At +10s, incomplete found (has_clip=False) expires so newly finalized clips converge quickly.
    now = 110.0
    await coordinator.resolve_many(["complete", "incomplete", "missing"], check)
    assert calls == {"complete": 1, "incomplete": 2, "missing": 1}

    # At +30s, not_found expires while complete found remains cached.
    now = 130.0
    await coordinator.resolve_many(["complete", "missing"], check)
    assert calls == {"complete": 1, "incomplete": 2, "missing": 2}

    # At +60s, complete found expires as well.
    now = 160.0
    await coordinator.resolve("complete", check)
    assert calls == {"complete": 2, "incomplete": 2, "missing": 2}


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["failed", "timed_out", "not_checked", "unreachable", "unauthorized"])
async def test_transient_or_unchecked_answers_are_never_cached(status: str):
    now = 50.0
    coordinator = FrigateEventAvailability(clock=lambda: now)
    calls = 0

    async def check(_event_id: str):
        nonlocal calls
        calls += 1
        return {
            "has_frigate_event": False,
            "frigate_event_check": status,
            "has_clip": False,
            "has_snapshot": False,
        }

    first = await coordinator.resolve("evt", check)
    second = await coordinator.resolve("evt", check)

    assert first["frigate_event_check"] == status
    assert second["frigate_event_check"] == status
    assert calls == 2
    assert coordinator.cached("evt") is None


@pytest.mark.asyncio
async def test_use_cache_false_bypasses_cache_and_refreshes_it_for_later_readers():
    now = 10.0
    coordinator = FrigateEventAvailability(clock=lambda: now)
    current = dict(NOT_FOUND)
    calls = 0

    async def check(_event_id: str):
        nonlocal calls
        calls += 1
        return current

    assert await coordinator.resolve("evt", check, use_cache=True) == NOT_FOUND
    assert calls == 1

    # Flip upstream to found; cached reader still sees cached answer, while live check sees found and refreshes cache.
    current = dict(FOUND_WITH_CLIP)
    assert await coordinator.resolve("evt", check, use_cache=True) == NOT_FOUND
    assert calls == 1

    live = await coordinator.resolve("evt", check, use_cache=False)
    assert live == FOUND_WITH_CLIP
    assert calls == 2

    # Subsequent cached list read immediately benefits from the refreshed upstream answer.
    after = await coordinator.resolve("evt", check, use_cache=True)
    assert after == FOUND_WITH_CLIP
    assert calls == 2


@pytest.mark.asyncio
async def test_use_cache_false_still_joins_an_active_inflight_check():
    coordinator = FrigateEventAvailability()
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def check(_event_id: str):
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return FOUND_WITH_CLIP

    first = asyncio.create_task(coordinator.resolve("evt", check, use_cache=True))
    await started.wait()
    second = asyncio.create_task(coordinator.resolve("evt", check, use_cache=False))
    await asyncio.sleep(0)
    assert calls == 1

    release.set()
    assert await first == FOUND_WITH_CLIP
    assert await second == FOUND_WITH_CLIP
    assert calls == 1


@pytest.mark.asyncio
async def test_bounded_max_entries_eviction_and_defensive_copy_isolation():
    now = 1.0
    coordinator = FrigateEventAvailability(max_entries=2, clock=lambda: now)

    async def check(_event_id: str):
        return FOUND_WITH_CLIP

    first = await coordinator.resolve("evt-1", check)
    first["has_clip"] = False
    first["frigate_event_check"] = "failed"
    assert coordinator.cached("evt-1") == FOUND_WITH_CLIP

    await coordinator.resolve("evt-2", check)
    # Touch evt-1 so evt-2 becomes least recently used.
    assert coordinator.cached("evt-1") == FOUND_WITH_CLIP

    await coordinator.resolve("evt-3", check)
    assert coordinator.cached("evt-1") == FOUND_WITH_CLIP
    assert coordinator.cached("evt-2") is None
    assert coordinator.cached("evt-3") == FOUND_WITH_CLIP

    coordinator.invalidate("evt-1")
    assert coordinator.cached("evt-1") is None


@pytest.mark.asyncio
async def test_clear_cancels_inflight_checks_and_empties_cache():
    coordinator = FrigateEventAvailability()
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def slow_check(_event_id: str):
        started.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    async def fast_check(_event_id: str):
        return FOUND_WITH_CLIP

    await coordinator.resolve("cached-evt", fast_check)
    assert coordinator.cached("cached-evt") == FOUND_WITH_CLIP

    pending = asyncio.create_task(coordinator.resolve("slow-evt", slow_check))
    await started.wait()

    await coordinator.clear()
    await asyncio.wait_for(cancelled.wait(), timeout=1.0)
    with pytest.raises(asyncio.CancelledError):
        await pending
    assert coordinator.cached("cached-evt") is None


@pytest.mark.asyncio
async def test_cancelling_one_caller_does_not_cancel_shared_inflight_check():
    coordinator = FrigateEventAvailability()
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def check(_event_id: str):
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return FOUND_WITH_CLIP

    caller_a = asyncio.create_task(coordinator.resolve("evt-shared", check))
    await started.wait()
    caller_b = asyncio.create_task(coordinator.resolve("evt-shared", check))
    await asyncio.sleep(0)

    caller_a.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller_a

    release.set()
    assert await caller_b == FOUND_WITH_CLIP
    assert calls == 1
    assert coordinator.cached("evt-shared") == FOUND_WITH_CLIP


@pytest.mark.asyncio
async def test_resolve_concurrent_with_clear_starts_cleanly_on_new_generation():
    coordinator = FrigateEventAvailability()
    old_started = asyncio.Event()
    old_cancel_gate = asyncio.Event()
    new_calls = 0

    async def slow_cleanup_check(_event_id: str):
        old_started.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            # Delay cancellation cleanup so clear() yields while awaiting gather.
            await old_cancel_gate.wait()
            raise

    async def fresh_check(_event_id: str):
        nonlocal new_calls
        new_calls += 1
        return FOUND_WITH_CLIP

    old_caller = asyncio.create_task(coordinator.resolve("evt-race", slow_cleanup_check))
    await old_started.wait()

    clear_task = asyncio.create_task(coordinator.clear())
    await asyncio.sleep(0)

    # While clear() is suspended waiting for the old task's cancellation cleanup,
    # a new resolve() for the same event starts cleanly on the new generation.
    new_answer = await coordinator.resolve("evt-race", fresh_check)
    assert new_answer == FOUND_WITH_CLIP
    assert new_calls == 1
    assert coordinator.cached("evt-race") == FOUND_WITH_CLIP

    old_cancel_gate.set()
    await clear_task
    with pytest.raises(asyncio.CancelledError):
        await old_caller
    # clear() finishing must not wipe the new generation's cached answer.
    assert coordinator.cached("evt-race") == FOUND_WITH_CLIP


@pytest.mark.asyncio
async def test_invalidate_prevents_inflight_check_from_repopulating_cache():
    coordinator = FrigateEventAvailability()
    started = asyncio.Event()
    release = asyncio.Event()

    async def stale_check(_event_id: str):
        started.set()
        await release.wait()
        return NOT_FOUND

    pending = asyncio.create_task(coordinator.resolve("evt-inv", stale_check))
    await started.wait()

    coordinator.invalidate("evt-inv")
    release.set()
    assert await pending == NOT_FOUND
    assert coordinator.cached("evt-inv") is None
