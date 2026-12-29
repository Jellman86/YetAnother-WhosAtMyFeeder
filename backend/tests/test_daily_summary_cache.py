"""Daily summary reads share one computation and drop when a capture changes."""

import asyncio
from datetime import timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.database import get_db
from app.main import app
from app.repositories.detection_repository import DetectionRepository
from app.services import daily_summary_cache as cache_module
from app.services.daily_summary_cache import (
    DAILY_SUMMARY_CACHE_TTL_SECONDS,
    invalidate_daily_summary_cache,
    set_daily_summary_cache_enabled,
)
from app.services.review_queue_cache import invalidate_review_queue_cache
from app.utils.api_datetime import serialize_storage_datetime, utc_naive_now

pytestmark = pytest.mark.usefixtures("history_pool")


@pytest_asyncio.fixture(autouse=True)
async def summary_cache_on():
    set_daily_summary_cache_enabled(True)
    invalidate_daily_summary_cache()
    async with get_db() as db:
        await db.execute("DELETE FROM detections")
        await db.commit()
    yield
    async with get_db() as db:
        await db.execute("DELETE FROM detections")
        await db.commit()
    invalidate_daily_summary_cache()
    set_daily_summary_cache_enabled(False)


async def _seed(event_id: str, *, name: str = "European Robin") -> None:
    at = serialize_storage_datetime(utc_naive_now() - timedelta(hours=1))
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO detections (
                frigate_event, camera_name, detection_time, detection_index, score,
                display_name, category_name, scientific_name, is_hidden, manual_tagged
            )
            VALUES (?, 'cam1', ?, 1, 0.95, ?, ?, 'Erithacus rubecula', 0, 1)
            """,
            (event_id, at, name, name),
        )
        await db.commit()


@pytest.mark.asyncio
async def test_daily_summary_hits_cache_within_ttl_and_refreshes_after_expiry(monkeypatch):
    await _seed("sum-1")
    clock = [100.0]
    monkeypatch.setattr(cache_module.daily_summary_cache, "_ttl_seconds", DAILY_SUMMARY_CACHE_TTL_SECONDS)
    monkeypatch.setattr("app.services.review_queue_cache._monotonic", lambda: clock[0])

    db_calls = 0
    real_get_window_visits = DetectionRepository.get_window_visits

    async def counting_get_window_visits(self, *args, **kwargs):
        nonlocal db_calls
        db_calls += 1
        return await real_get_window_visits(self, *args, **kwargs)

    monkeypatch.setattr(DetectionRepository, "get_window_visits", counting_get_window_visits)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        first = await client.get("/api/stats/daily-summary")
        second = await client.get("/api/stats/daily-summary")
        assert first.status_code == 200
        assert second.status_code == 200
        assert first.json() == second.json()
        assert db_calls == 1

        clock[0] += DAILY_SUMMARY_CACHE_TTL_SECONDS + 1.0
        third = await client.get("/api/stats/daily-summary")
        assert third.status_code == 200
        assert db_calls == 2


@pytest.mark.asyncio
async def test_daily_summary_coalesces_concurrent_requests_into_one_compute(monkeypatch):
    await _seed("sum-1")
    started = asyncio.Event()
    release = asyncio.Event()
    db_calls = 0
    real_get_window_visits = DetectionRepository.get_window_visits

    async def slow_get_window_visits(self, *args, **kwargs):
        nonlocal db_calls
        db_calls += 1
        started.set()
        await release.wait()
        return await real_get_window_visits(self, *args, **kwargs)

    monkeypatch.setattr(DetectionRepository, "get_window_visits", slow_get_window_visits)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        first = asyncio.create_task(client.get("/api/stats/daily-summary"))
        await started.wait()
        second = asyncio.create_task(client.get("/api/stats/daily-summary"))
        third = asyncio.create_task(client.get("/api/stats/daily-summary"))
        await asyncio.sleep(0.02)
        release.set()
        responses = await asyncio.gather(first, second, third)

    assert all(response.status_code == 200 for response in responses)
    assert responses[0].json() == responses[1].json() == responses[2].json()
    assert db_calls == 1


@pytest.mark.asyncio
async def test_daily_summary_cache_misses_when_the_window_or_language_changes(monkeypatch):
    await _seed("sum-1")
    db_calls = 0
    real_get_window_visits = DetectionRepository.get_window_visits

    async def counting_get_window_visits(self, *args, **kwargs):
        nonlocal db_calls
        db_calls += 1
        return await real_get_window_visits(self, *args, **kwargs)

    monkeypatch.setattr(DetectionRepository, "get_window_visits", counting_get_window_visits)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        rolling = await client.get("/api/stats/daily-summary", headers={"Accept-Language": "en"})
        today = await client.get(
            "/api/stats/daily-summary?window=today",
            headers={"Accept-Language": "en", "X-Timezone": "UTC"},
        )
        german = await client.get("/api/stats/daily-summary", headers={"Accept-Language": "de"})
        assert rolling.status_code == today.status_code == german.status_code == 200
        assert db_calls == 3

        again = await client.get("/api/stats/daily-summary", headers={"Accept-Language": "en"})
        assert again.status_code == 200
        assert db_calls == 3


@pytest.mark.asyncio
async def test_daily_summary_cache_drops_when_a_capture_is_hidden():
    await _seed("sum-hide")
    await _seed("sum-keep")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        before = await client.get("/api/stats/daily-summary")
        assert before.status_code == 200
        assert before.json()["total_count"] == 2

        hidden = await client.post("/api/events/sum-hide/hide")
        assert hidden.status_code == 200

        after = await client.get("/api/stats/daily-summary")
        assert after.status_code == 200
        assert after.json()["total_count"] == 1

    # A review-queue invalidation is the same mutation path the summary listens on.
    invalidate_review_queue_cache()
