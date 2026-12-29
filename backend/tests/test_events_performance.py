import asyncio
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiosqlite
import httpx
import pytest

from app.auth import AuthContext
from app.config import settings
from app.database import get_db
from app.main import app
from app.repositories.detection_repository import Detection, DetectionRepository
from app.routers import events as events_router
from app.routers.events import CLIP_CHECK_CONCURRENCY, CLIP_CHECK_TIMEOUT_SECONDS, batch_check_clips
from app.services.frigate_event_availability import FrigateEventAvailability

from test_detection_repository import _create_detections_table, _create_taxonomy_tables


@pytest.mark.asyncio
async def test_unfiltered_events_do_not_join_or_duplicate_taxonomy_aliases():
    async with aiosqlite.connect(":memory:") as db:
        await _create_detections_table(db)
        await _create_taxonomy_tables(db)
        await db.executemany(
            "INSERT INTO taxonomy_cache (scientific_name, common_name, taxa_id) VALUES (?, ?, ?)",
            [
                ("Cyanistes caeruleus", "Blue Tit", 1),
                ("Alias caeruleus", "Blue Tit", 2),
            ],
        )
        repo = DetectionRepository(db)
        await repo.create(
            Detection(
                detection_time=datetime(2026, 8, 8, 9, 0, 0),
                detection_index=1,
                score=0.9,
                display_name="Blue Tit",
                category_name="Blue Tit",
                frigate_event="evt-unfiltered-taxonomy",
                camera_name="birdcam",
            )
        )

        rows = await repo.get_all()
        count = await repo.get_count()

        assert [row.frigate_event for row in rows] == ["evt-unfiltered-taxonomy"]
        assert count == 1


@pytest.mark.asyncio
async def test_filtered_events_deduplicate_multiple_legacy_alias_rows():
    async with aiosqlite.connect(":memory:") as db:
        await _create_detections_table(db)
        await _create_taxonomy_tables(db)
        await db.executemany(
            "INSERT INTO taxonomy_cache (scientific_name, common_name, taxa_id) VALUES (?, ?, ?)",
            [
                ("Cyanistes caeruleus", "Blue Tit", 1),
                ("Alias caeruleus", "Blue Tit", 2),
            ],
        )
        repo = DetectionRepository(db)
        await repo.create(
            Detection(
                detection_time=datetime(2026, 8, 8, 9, 0, 0),
                detection_index=1,
                score=0.9,
                display_name="Blue Tit",
                category_name="Blue Tit",
                frigate_event="evt-filtered-taxonomy",
                camera_name="birdcam",
            )
        )

        rows = await repo.get_all(species="Blue Tit")
        count = await repo.get_count(species="Blue Tit")

        assert [row.frigate_event for row in rows] == ["evt-filtered-taxonomy"]
        assert count == 1


@pytest.mark.asyncio
async def test_clip_checks_use_a_short_explicit_frigate_timeout():
    event = {"has_clip": True, "has_snapshot": True}
    with (
        patch(
            "app.routers.events.frigate_client.get_event_with_error", new=AsyncMock(return_value=(event, None))
        ) as get_event,
        patch("app.routers.events.media_cache.has_clip", return_value=False),
        patch("app.routers.events.media_cache.has_recording_clip", return_value=False),
        patch("app.routers.events.media_cache.has_snapshot", return_value=False),
    ):
        result = await batch_check_clips(["evt-a", "evt-b"])

    assert result["evt-a"] == {
        "has_frigate_event": True,
        "frigate_event_check": "found",
        "has_clip": True,
        "has_snapshot": True,
    }
    assert get_event.await_count == 2
    assert all(call.kwargs["timeout"] == CLIP_CHECK_TIMEOUT_SECONDS for call in get_event.await_args_list)


@pytest.mark.asyncio
async def test_concurrent_list_requests_share_single_flight_and_cap_process_wide_concurrency(monkeypatch):
    coordinator = FrigateEventAvailability(concurrency=4)
    monkeypatch.setattr(events_router, "frigate_event_availability", coordinator)

    active = 0
    peak = 0
    calls: dict[str, int] = {}

    async def get_event(event_id: str, timeout: float = CLIP_CHECK_TIMEOUT_SECONDS):
        nonlocal active, peak
        assert timeout == CLIP_CHECK_TIMEOUT_SECONDS
        active += 1
        peak = max(peak, active)
        calls[event_id] = calls.get(event_id, 0) + 1
        await asyncio.sleep(0.01)
        active -= 1
        return {"has_clip": True, "has_snapshot": True}, None

    async def no_local(_event_id: str):
        return {"has_clip": False, "has_snapshot": False}

    monkeypatch.setattr(events_router.frigate_client, "get_event_with_error", get_event)
    monkeypatch.setattr(events_router, "cached_media_flags", no_local)

    page_ids = [f"evt-shared-{index}" for index in range(12)]

    async def run_cached_list_check():
        token = events_router._USE_AVAILABILITY_CACHE.set(True)
        try:
            return await batch_check_clips(page_ids)
        finally:
            events_router._USE_AVAILABILITY_CACHE.reset(token)

    batches = await asyncio.gather(*(run_cached_list_check() for _ in range(5)))

    assert CLIP_CHECK_CONCURRENCY == 12
    assert peak == 4
    assert calls == {event_id: 1 for event_id in page_ids}
    assert all(len(batch) == 12 for batch in batches)


@pytest.mark.asyncio
async def test_cached_upstream_answer_always_merges_live_local_media_when_added_or_removed(monkeypatch):
    local_state = {"has_clip": False, "has_snapshot": False}
    get_event = AsyncMock(return_value=({"has_clip": False, "has_snapshot": False}, None))

    async def read_local(_event_id: str):
        return dict(local_state)

    monkeypatch.setattr(events_router.frigate_client, "get_event_with_error", get_event)
    monkeypatch.setattr(events_router, "cached_media_flags", read_local)

    token = events_router._USE_AVAILABILITY_CACHE.set(True)
    try:
        initial = await batch_check_clips(["evt-local-merge"])
        assert initial["evt-local-merge"] == {
            "has_frigate_event": True,
            "frigate_event_check": "found",
            "has_clip": False,
            "has_snapshot": False,
        }
        assert get_event.await_count == 1

        # Local media appears after the upstream answer was cached.
        local_state = {"has_clip": True, "has_snapshot": True}
        with_local = await batch_check_clips(["evt-local-merge"])
        assert with_local["evt-local-merge"] == {
            "has_frigate_event": True,
            "frigate_event_check": "found",
            "has_clip": True,
            "has_snapshot": True,
        }
        assert get_event.await_count == 1

        # Local media is evicted/deleted while the upstream answer is still cached.
        local_state = {"has_clip": False, "has_snapshot": False}
        after_eviction = await batch_check_clips(["evt-local-merge"])
        assert after_eviction["evt-local-merge"] == {
            "has_frigate_event": True,
            "frigate_event_check": "found",
            "has_clip": False,
            "has_snapshot": False,
        }
        assert get_event.await_count == 1
    finally:
        events_router._USE_AVAILABILITY_CACHE.reset(token)


@pytest.mark.asyncio
async def test_manual_observations_bypass_frigate_event_availability_completely(monkeypatch):
    from app.services import manual_observation_service as manual_module

    async def path_for_event(_event_id: str, *, preview: bool):
        return Path("/tmp/manual.jpg") if preview else Path("/tmp/manual.mp4")

    monkeypatch.setattr(manual_module.manual_observation_service, "path_for_event", path_for_event)
    resolve_many = AsyncMock(side_effect=AssertionError("manual events must not touch FrigateEventAvailability"))
    get_event = AsyncMock(side_effect=AssertionError("manual events must not call Frigate"))
    monkeypatch.setattr(events_router.frigate_event_availability, "resolve_many", resolve_many)
    monkeypatch.setattr(events_router.frigate_client, "get_event_with_error", get_event)

    result = await batch_check_clips(["manual_123"])

    assert result["manual_123"] == {
        "has_frigate_event": False,
        "frigate_event_check": "not_checked",
        "has_clip": True,
        "has_snapshot": True,
    }
    resolve_many.assert_not_awaited()
    get_event.assert_not_awaited()


@pytest.mark.asyncio
async def test_events_list_uses_availability_cache_while_single_event_lookup_checks_frigate_live(
    history_pool, monkeypatch
):
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)

    upstream = {"value": (None, "event_not_found")}
    calls = 0

    async def get_event(_event_id: str, timeout: float = CLIP_CHECK_TIMEOUT_SECONDS):
        nonlocal calls
        assert timeout == CLIP_CHECK_TIMEOUT_SECONDS
        calls += 1
        return upstream["value"]

    async def no_local(_event_id: str):
        return {"has_clip": False, "has_snapshot": False}

    monkeypatch.setattr(events_router.frigate_client, "get_event_with_error", get_event)
    monkeypatch.setattr(events_router, "cached_media_flags", no_local)

    event_id = "evt-perf-cache-vs-live"
    camera_name = "birdcam-perf-cache-vs-live"
    async with get_db() as db:
        await db.execute(
            """INSERT INTO detections (detection_time, detection_index, score, display_name, category_name,
                frigate_event, camera_name, is_hidden, manual_tagged, scientific_name, common_name)
            VALUES ('2026-08-08 09:00:00', 1, 0.9, 'Blue Tit', 'Blue Tit', ?, ?, 0, 0,
                    'Cyanistes caeruleus', 'Blue Tit')""",
            (event_id, camera_name),
        )
        await db.commit()

    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            # First list page asks Frigate and caches the not_found answer.
            first_list = await client.get(f"/api/events?limit=10&camera={camera_name}")
            assert first_list.status_code == 200
            first_row = next(row for row in first_list.json() if row["frigate_event"] == event_id)
            assert first_row["has_frigate_event"] is False
            assert first_row["frigate_event_check"] == "not_found"
            assert calls == 1

            # Frigate recovers and now has the event; a second list page serves the short-lived cached answer.
            upstream["value"] = ({"has_clip": True, "has_snapshot": True}, None)
            second_list = await client.get(f"/api/events?limit=10&camera={camera_name}")
            assert second_list.status_code == 200
            second_row = next(row for row in second_list.json() if row["frigate_event"] == event_id)
            assert second_row["has_frigate_event"] is False
            assert calls == 1

            # Single-event lookup via ?event_id=... bypasses the cache, asks Frigate live, and refreshes the cache.
            single = await client.get(f"/api/events?event_id={event_id}")
            assert single.status_code == 200
            single_row = single.json()[0]
            assert single_row["has_frigate_event"] is True
            assert single_row["frigate_event_check"] == "found"
            assert single_row["has_clip"] is True
            assert calls == 2

            # Follow-up list page sees the refreshed cached answer without hitting Frigate again.
            third_list = await client.get(f"/api/events?limit=10&camera={camera_name}")
            assert third_list.status_code == 200
            third_row = next(row for row in third_list.json() if row["frigate_event"] == event_id)
            assert third_row["has_frigate_event"] is True
            assert third_row["has_clip"] is True
            assert calls == 2
    finally:
        async with get_db() as db:
            await db.execute("DELETE FROM detections WHERE frigate_event = ?", (event_id,))
            await db.commit()


@pytest.mark.asyncio
async def test_present_events_respects_use_availability_cache_flag(history_pool, monkeypatch):
    upstream = {"value": (None, "event_not_found")}
    calls = 0

    async def get_event(_event_id: str, timeout: float = CLIP_CHECK_TIMEOUT_SECONDS):
        nonlocal calls
        calls += 1
        return upstream["value"]

    async def no_local(_event_id: str):
        return {"has_clip": False, "has_snapshot": False}

    monkeypatch.setattr(events_router.frigate_client, "get_event_with_error", get_event)
    monkeypatch.setattr(events_router, "cached_media_flags", no_local)

    detection = Detection(
        id=1,
        detection_time=datetime(2026, 8, 8, 9, 0, 0),
        detection_index=1,
        score=0.9,
        display_name="Blue Tit",
        category_name="Blue Tit",
        frigate_event="evt-present-flag",
        camera_name="birdcam",
    )
    request = SimpleNamespace(headers={}, query_params={}, state=SimpleNamespace())
    auth = AuthContext(auth_level="owner")

    first = await events_router.present_events([detection], request, auth, use_availability_cache=True)
    assert first[0].has_frigate_event is False
    assert calls == 1

    upstream["value"] = ({"has_clip": True, "has_snapshot": True}, None)
    cached_again = await events_router.present_events([detection], request, auth, use_availability_cache=True)
    assert cached_again[0].has_frigate_event is False
    assert calls == 1

    live = await events_router.present_events([detection], request, auth, use_availability_cache=False)
    assert live[0].has_frigate_event is True
    assert live[0].has_clip is True
    assert calls == 2
