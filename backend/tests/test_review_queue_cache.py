"""Short-TTL caching, single-flight coalescing, and mutation invalidation for review-queue (#1291)."""

import asyncio
from datetime import timedelta
from unittest.mock import patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.config import settings
from app.database import get_db
from app.main import app
from app.repositories.detection_repository import DetectionRepository
from app.services import review_queue_cache as cache_module
from app.services.review_queue_cache import (
    REVIEW_QUEUE_CACHE_TTL_SECONDS,
    ReviewQueueCache,
    invalidate_review_queue_cache,
)
from app.utils.api_datetime import serialize_storage_datetime, utc_naive_now

pytestmark = pytest.mark.usefixtures("history_pool")

THRESHOLD = 0.6


@pytest_asyncio.fixture(autouse=True)
async def clean_state(monkeypatch):
    monkeypatch.setattr(settings.classification, "threshold", THRESHOLD)
    invalidate_review_queue_cache()
    async with get_db() as db:
        await db.execute("DELETE FROM detections")
        await db.execute("DELETE FROM species_daily_totals")
        await db.execute("DELETE FROM daily_totals_days")
        await db.execute("DELETE FROM lost_captures")
        await db.commit()
    yield
    invalidate_review_queue_cache()


async def _seed(
    event_id: str,
    *,
    name: str = "Unknown Bird",
    scientific: str | None = None,
    score: float = 0.2,
    age_hours: float = 1.0,
) -> None:
    at = serialize_storage_datetime(utc_naive_now() - timedelta(hours=age_hours))
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO detections (
                frigate_event, camera_name, detection_time, detection_index, score,
                display_name, category_name, scientific_name, is_hidden, manual_tagged
            )
            VALUES (?, 'cam1', ?, 1, ?, ?, ?, ?, 0, 0)
            """,
            (event_id, at, score, name, name, scientific),
        )
        await db.commit()


@pytest.mark.asyncio
async def test_review_queue_hits_cache_within_ttl_and_refreshes_after_expiry(monkeypatch):
    await _seed("evt-1")
    clock = [100.0]
    monkeypatch.setattr(cache_module, "_monotonic", lambda: clock[0])

    db_calls = 0
    real_get_review_queue = DetectionRepository.get_review_queue

    async def counting_get_review_queue(self, *args, **kwargs):
        nonlocal db_calls
        db_calls += 1
        return await real_get_review_queue(self, *args, **kwargs)

    monkeypatch.setattr(DetectionRepository, "get_review_queue", counting_get_review_queue)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        first = await client.get("/api/events/review-queue")
        second = await client.get("/api/events/review-queue")
        assert first.status_code == 200
        assert second.status_code == 200
        assert first.json() == second.json()
        assert db_calls == 1

        # Advance past TTL -> fresh DB read runs.
        clock[0] += REVIEW_QUEUE_CACHE_TTL_SECONDS + 1.0
        third = await client.get("/api/events/review-queue")
        assert third.status_code == 200
        assert db_calls == 2


@pytest.mark.asyncio
async def test_review_queue_coalesces_concurrent_requests_single_flight(monkeypatch):
    await _seed("evt-1")
    started = asyncio.Event()
    release = asyncio.Event()
    db_calls = 0
    real_get_review_queue = DetectionRepository.get_review_queue

    async def slow_get_review_queue(self, *args, **kwargs):
        nonlocal db_calls
        db_calls += 1
        started.set()
        await release.wait()
        return await real_get_review_queue(self, *args, **kwargs)

    monkeypatch.setattr(DetectionRepository, "get_review_queue", slow_get_review_queue)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        req1 = asyncio.create_task(client.get("/api/events/review-queue"))
        await started.wait()
        req2 = asyncio.create_task(client.get("/api/events/review-queue"))
        req3 = asyncio.create_task(client.get("/api/events/review-queue"))
        await asyncio.sleep(0.02)
        release.set()
        r1, r2, r3 = await asyncio.gather(req1, req2, req3)

    assert r1.status_code == r2.status_code == r3.status_code == 200
    assert r1.json() == r2.json() == r3.json()
    assert db_calls == 1, "Concurrent callers for the same review-queue key must coalesce into one DB query"


@pytest.mark.asyncio
async def test_invalidation_during_in_flight_compute_never_stores_stale_result():
    cache = ReviewQueueCache(ttl_seconds=30.0)
    started = asyncio.Event()
    release = asyncio.Event()
    runs = 0

    async def compute_first():
        nonlocal runs
        runs += 1
        started.set()
        await release.wait()
        return {"version": "stale"}

    async def compute_second():
        nonlocal runs
        runs += 1
        return {"version": "fresh"}

    first_task = asyncio.create_task(cache.get_or_compute(("k",), compute_first))
    await started.wait()
    # Mutation arrives while first compute is in flight.
    cache.invalidate()
    release.set()

    first_result = await first_task
    assert first_result == {"version": "stale"}

    # The stale result must NOT have been stored in the cache.
    second_result = await cache.get_or_compute(("k",), compute_second)
    assert second_result == {"version": "fresh"}
    assert runs == 2


@pytest.mark.asyncio
async def test_review_queue_cache_keys_isolate_params_headers_and_settings(monkeypatch):
    await _seed("evt-1", name="European Robin", scientific="Erithacus rubecula", score=0.55)
    db_calls = 0
    real_get_review_queue = DetectionRepository.get_review_queue

    async def counting_get_review_queue(self, *args, **kwargs):
        nonlocal db_calls
        db_calls += 1
        return await real_get_review_queue(self, *args, **kwargs)

    monkeypatch.setattr(DetectionRepository, "get_review_queue", counting_get_review_queue)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_en = await client.get("/api/events/review-queue", headers={"Accept-Language": "en"})
        r_de = await client.get("/api/events/review-queue", headers={"Accept-Language": "de"})
        r_limit = await client.get("/api/events/review-queue?limit=5", headers={"Accept-Language": "en"})
        r_today = await client.get(
            "/api/events/review-queue?window=today", headers={"Accept-Language": "en", "X-Timezone": "UTC"}
        )
        r_ny = await client.get(
            "/api/events/review-queue?window=today",
            headers={"Accept-Language": "en", "X-Timezone": "America/New_York"},
        )
        assert (
            r_en.status_code
            == r_de.status_code
            == r_limit.status_code
            == r_today.status_code
            == r_ny.status_code
            == 200
        )
        assert db_calls == 5

        # Threshold change must miss previous key immediately.
        monkeypatch.setattr(settings.classification, "threshold", 0.9)
        r_thresh = await client.get("/api/events/review-queue", headers={"Accept-Language": "en"})
        assert r_thresh.status_code == 200
        assert db_calls == 6


@pytest.mark.asyncio
async def test_review_queue_cache_invalidates_on_hide_defer_tag_delete_and_settings():
    await _seed("evt-hide", age_hours=3.0)
    await _seed("evt-defer", age_hours=2.0)
    await _seed("evt-del", age_hours=1.0)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        initial = (await client.get("/api/events/review-queue")).json()
        assert [item["event"]["frigate_event"] for item in initial["items"]] == ["evt-hide", "evt-defer", "evt-del"]

        # Hide invalidates cache immediately.
        hide_res = await client.post("/api/events/evt-hide/hide")
        assert hide_res.status_code == 200
        after_hide = (await client.get("/api/events/review-queue")).json()
        assert [item["event"]["frigate_event"] for item in after_hide["items"]] == ["evt-defer", "evt-del"]

        # Defer invalidates cache immediately.
        defer_res = await client.post("/api/events/evt-defer/defer-review")
        assert defer_res.status_code == 200
        after_defer = (await client.get("/api/events/review-queue")).json()
        assert [item["event"]["frigate_event"] for item in after_defer["items"]] == ["evt-del", "evt-defer"]

        # Delete invalidates cache immediately.
        del_res = await client.delete("/api/events/evt-del")
        assert del_res.status_code == 200
        after_del = (await client.get("/api/events/review-queue")).json()
        assert [item["event"]["frigate_event"] for item in after_del["items"]] == ["evt-defer"]

        # Manual tag invalidates cache immediately.
        with patch("app.routers.events.taxonomy_service.get_names", return_value={}):
            tag_res = await client.patch("/api/events/evt-defer", json={"display_name": "European Robin"})
        assert tag_res.status_code == 200
        after_tag = (await client.get("/api/events/review-queue")).json()
        assert after_tag["total"] == 0
        assert after_tag["items"] == []


@pytest.mark.asyncio
async def test_review_queue_refresh_does_not_hold_db_connection_or_degrade_health(monkeypatch):
    from app.database import get_db_pool_status
    from app.main import db_pool_is_degraded
    from app.routers import events as events_router

    await _seed("evt-slow-frigate", age_hours=1.0)

    async def slow_frigate(_event_id, timeout=None):
        await asyncio.sleep(0.15)
        return None, "event_not_found"

    monkeypatch.setattr(events_router.frigate_client, "get_event_with_error", slow_frigate)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        first = await client.get("/api/events/review-queue")
        second = await client.get("/api/events/review-queue")
        assert first.status_code == 200
        assert second.status_code == 200

    pool_status = get_db_pool_status()
    assert pool_status["hold_ms_max"] < 100.0
    assert db_pool_is_degraded(pool_status) is False


@pytest.mark.asyncio
async def test_review_queue_cache_leader_cancellation_does_not_abort_waiter():
    cache = ReviewQueueCache(ttl_seconds=30.0)
    started = asyncio.Event()
    release = asyncio.Event()
    runs = 0

    async def compute():
        nonlocal runs
        runs += 1
        started.set()
        await release.wait()
        return {"items": ["ok"]}

    leader = asyncio.create_task(cache.get_or_compute(("k",), compute))
    await started.wait()
    waiter = asyncio.create_task(cache.get_or_compute(("k",), compute))
    await asyncio.sleep(0)

    # Disconnecting the leading caller must not cancel the shared compute for the waiter.
    leader.cancel()
    with pytest.raises(asyncio.CancelledError):
        await leader

    release.set()
    assert await waiter == {"items": ["ok"]}
    assert runs == 1


@pytest.mark.asyncio
async def test_rapid_invalidation_runs_one_compute_and_cancels_abandoned_work():
    cache = ReviewQueueCache(ttl_seconds=30.0)
    current = 0
    peak = 0
    started = asyncio.Event()
    cancelled_computes = 0

    async def compute():
        nonlocal current, peak, cancelled_computes
        current += 1
        peak = max(peak, current)
        started.set()
        try:
            await asyncio.sleep(30)
            return {"items": ["late"]}
        except asyncio.CancelledError:
            cancelled_computes += 1
            raise
        finally:
            current -= 1

    for _ in range(5):
        started.clear()
        caller = asyncio.create_task(cache.get_or_compute(("k",), compute))
        await started.wait()
        # The browser gave up, then the edit invalidated the queue.
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller
        cache.invalidate()
        await asyncio.sleep(0)

    await asyncio.sleep(0.02)
    assert peak == 1
    assert cache.max_active_computes == 1
    assert current == 0
    assert cancelled_computes == 5
    leftover = [
        task
        for task in asyncio.all_tasks()
        if task is not asyncio.current_task() and not task.done() and task.get_name().startswith("review-queue")
    ]
    assert leftover == []
    pending = [flight for flight in cache._in_flight.values() if flight.task is not None and not flight.task.done()]
    assert pending == []


@pytest.mark.asyncio
async def test_invalidation_lets_a_waiting_caller_finish_then_reads_again():
    cache = ReviewQueueCache(ttl_seconds=30.0)
    started = asyncio.Event()
    release = asyncio.Event()
    runs = 0

    async def compute():
        nonlocal runs
        runs += 1
        started.set()
        await release.wait()
        return {"version": runs}

    waiting = asyncio.create_task(cache.get_or_compute(("k",), compute))
    await started.wait()
    cache.invalidate()
    release.set()
    assert await waiting == {"version": 1}

    started.clear()
    release.set()
    fresh = await cache.get_or_compute(("k",), compute)
    assert fresh == {"version": 2}
    assert runs == 2
    assert cache.max_active_computes == 1
