"""A guest's shared window admits captures by their real UTC instant, on every read that enforces it.

Older installs stored some capture times with a UTC offset (`2034-03-10 01:00:00+05:30`). As text
that sorts after `2034-03-10 00:00:00` although it is 19:30 the evening before, so a text comparison
let a guest see a capture from before the shared history started, and hid one from inside it. The
daily summary's species rows already compared instants (#1196); the visit list, the capture list,
the capture count, the daily summary's latest capture and a record looked up by id must agree.
"""

from datetime import date, datetime, timezone

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.auth import create_access_token
from app.config import settings
from app.database import close_db, get_db, init_db
from app.main import app
from app.routers import stats as stats_router
from app.utils import public_access

TODAY = date(2034, 3, 10)
NOW = datetime(2034, 3, 10, 18, 0, 0)

#: Each capture's own minute apart from the others, so each is its own visit.
BEFORE_SHARING = ("1710010800.100000-before", "2034-03-10 01:00:00+05:30")  # 2034-03-09 19:30 UTC
INSIDE_BY_OFFSET = ("1710039600.200000-inside", "2034-03-09 22:00:00-05:00")  # 2034-03-10 03:00 UTC
INSIDE_PLAIN = ("1710030600.300000-plainrow", "2034-03-10 00:30:00")
AFTER_TODAY = ("1710126000.400000-aftertoday", "2034-03-10 22:00:00-05:00")  # 2034-03-11 03:00 UTC


@pytest_asyncio.fixture(autouse=True)
async def guest_shares_today_only(migrated_history_db, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(migrated_history_db))
    monkeypatch.setattr(public_access, "public_utc_day", lambda now=None: TODAY)
    monkeypatch.setattr(stats_router, "utc_naive_now", lambda: NOW)
    monkeypatch.setattr(settings.auth, "enabled", True)
    monkeypatch.setattr(settings.auth, "initial_setup_complete", True)
    monkeypatch.setattr(settings.auth, "username", "owner")
    monkeypatch.setattr(settings.public_access, "enabled", True)
    monkeypatch.setattr(settings.public_access, "historical_days_mode", "custom")
    monkeypatch.setattr(settings.public_access, "show_historical_days", 0)
    await init_db()
    try:
        yield
    finally:
        await close_db()


async def _seed(*rows: tuple[str, str]) -> None:
    async with get_db() as db:
        await db.executemany(
            """
            INSERT INTO detections (
                frigate_event, camera_name, detection_time, detection_index, score,
                display_name, category_name, scientific_name, is_hidden, manual_tagged
            )
            VALUES (?, 'birdcam', ?, 1, 0.9, 'European Robin', 'European Robin', 'Erithacus rubecula', 0, 0)
            """,
            list(rows),
        )
        await db.commit()


async def _guest_get(path: str, **params) -> dict | list:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(path, params=params, headers={"X-Timezone": "UTC"})
    assert response.status_code == 200, response.text
    return response.json()


def _ids(*rows: tuple[str, str]) -> set[str]:
    return {event for event, _ in rows}


@pytest.mark.asyncio
async def test_guest_capture_list_admits_captures_by_utc_instant():
    await _seed(BEFORE_SHARING, INSIDE_BY_OFFSET, INSIDE_PLAIN, AFTER_TODAY)

    events = await _guest_get("/api/events", limit=50)

    assert {event["frigate_event"] for event in events} == _ids(INSIDE_BY_OFFSET, INSIDE_PLAIN)


@pytest.mark.asyncio
async def test_guest_capture_count_admits_captures_by_utc_instant():
    await _seed(BEFORE_SHARING, INSIDE_PLAIN, AFTER_TODAY)

    count = await _guest_get("/api/events/count")

    assert count["count"] == 1


@pytest.mark.asyncio
async def test_guest_visit_list_admits_captures_by_utc_instant():
    await _seed(BEFORE_SHARING, INSIDE_BY_OFFSET, INSIDE_PLAIN, AFTER_TODAY)

    body = await _guest_get("/api/visits", limit=50)

    assert {visit["latest"]["frigate_event"] for visit in body["visits"]} == _ids(INSIDE_BY_OFFSET, INSIDE_PLAIN)
    assert (body["total"], body["capture_total"]) == (2, 2)


@pytest.mark.asyncio
async def test_daily_summary_latest_capture_is_inside_the_window_by_utc_instant():
    # As text the offset capture sorts after 00:30, so a text window made it today's latest.
    await _seed(BEFORE_SHARING, INSIDE_PLAIN)

    guest = await _guest_get("/api/stats/daily-summary", window="today")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        owner_response = await client.get(
            "/api/stats/daily-summary",
            params={"window": "today"},
            headers={"X-Timezone": "UTC", "Authorization": f"Bearer {create_access_token('owner')}"},
        )
    assert owner_response.status_code == 200, owner_response.text

    for body in (guest, owner_response.json()):
        assert body["latest_detection"]["frigate_event"] == INSIDE_PLAIN[0]


@pytest.mark.asyncio
async def test_a_guest_cannot_open_a_record_from_before_the_shared_history_by_its_id():
    await _seed(BEFORE_SHARING, INSIDE_BY_OFFSET)

    before = await _guest_get("/api/explorer/search", q=BEFORE_SHARING[0])
    inside = await _guest_get("/api/explorer/search", q=INSIDE_BY_OFFSET[0])

    assert before["record"] is None
    assert inside["record"]["id"] == INSIDE_BY_OFFSET[0]


@pytest.mark.asyncio
async def test_window_counts_admit_captures_by_utc_instant():
    # The chart and summary counts take the same window a guest's lists do.
    from app.repositories.detection_repository import DetectionRepository

    await _seed(BEFORE_SHARING, INSIDE_BY_OFFSET, INSIDE_PLAIN, AFTER_TODAY)
    async with get_db() as db:
        await db.execute("UPDATE detections SET audio_confirmed = 1")
        await db.commit()
        repo = DetectionRepository(db)
        start, end = datetime(2034, 3, 10), datetime(2034, 3, 11)
        last = datetime(2034, 3, 10, 23, 59, 59, 999999)

        daily = await repo.get_timebucket_counts_daily(start, end)
        hourly = await repo.get_global_hourly_distribution(start, last)
        confirmations = await repo.get_audio_confirmations_count(start, last)

    assert sum(daily.values()) == 2
    assert sum(hourly) == 2
    assert confirmations == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/stats/detections/timeline", "/api/stats/detections/activity-heatmap"])
async def test_guest_all_history_charts_start_on_the_first_visible_instant(path, monkeypatch):
    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.replace(tzinfo=tz)

    monkeypatch.setattr(stats_router, "datetime", FixedDateTime)
    await _seed(("1710118800.500000-before", "2034-03-09 12:00:00-05:00"), INSIDE_BY_OFFSET, INSIDE_PLAIN, AFTER_TODAY)

    body = await _guest_get(path, span="all")

    assert datetime.fromisoformat(body["window_start"]).replace(tzinfo=None) == datetime(2034, 3, 10, 0, 30)
    assert body["total_count"] == 2


@pytest.mark.asyncio
async def test_daily_summary_latest_orders_visible_captures_by_utc_instant():
    await _seed(INSIDE_BY_OFFSET, INSIDE_PLAIN)

    body = await _guest_get("/api/stats/daily-summary", window="today")

    assert body["latest_detection"]["frigate_event"] == INSIDE_BY_OFFSET[0]


@pytest.mark.asyncio
async def test_leaderboard_splits_current_and_previous_capture_windows_by_utc_instant():
    from app.repositories.detection_repository import DetectionRepository

    previous = ("1710041400.600000-previous", "2034-03-10T00:30:00+01:00")
    await _seed(previous, INSIDE_BY_OFFSET, INSIDE_PLAIN, AFTER_TODAY)
    start, end, prior = datetime(2034, 3, 10), datetime(2034, 3, 11), datetime(2034, 3, 9)

    async with get_db() as db:
        repo = DetectionRepository(db)
        (all_species,) = await repo.get_species_leaderboard_window(start, end, prior, start)
        species = await repo.get_species_leaderboard_window_for_name("European Robin", start, end, prior, start)
        labels = await repo.get_species_leaderboard_window_for_labels(["European Robin"], start, end, prior, start)

    for row in (all_species, species, labels):
        assert (row["window_count"], row["prev_count"]) == (2, 1)
        assert row["window_first_seen"] == datetime(2034, 3, 10, 0, 30)
        assert row["window_last_seen"] == datetime(2034, 3, 10, 3)


@pytest.mark.asyncio
async def test_guest_timeline_excludes_lost_captures_outside_the_shared_window(monkeypatch):
    from app.repositories.daily_totals_repository import DailyTotalsRepository

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.replace(tzinfo=tz)

    monkeypatch.setattr(stats_router, "datetime", FixedDateTime)
    await _seed(BEFORE_SHARING, INSIDE_BY_OFFSET, INSIDE_PLAIN, AFTER_TODAY)
    async with get_db() as db:
        repo = DailyTotalsRepository(db)
        for event in _ids(BEFORE_SHARING, INSIDE_BY_OFFSET, AFTER_TODAY):
            assert await repo.delete_lost_capture(event, zone=timezone.utc, now=NOW)

    body = await _guest_get("/api/stats/detections/timeline", span="all")

    assert datetime.fromisoformat(body["window_start"]).replace(tzinfo=None) == datetime(2034, 3, 10, 0, 30)
    assert body["total_count"] == 2


@pytest.mark.asyncio
async def test_chart_buckets_keep_the_last_microsecond_in_its_utc_hour():
    from app.repositories.detection_repository import DetectionRepository

    await _seed(("1710039600.200000-edge", "2034-03-11 00:59:59.999999+01:00"))
    start, end = datetime(2034, 3, 10), datetime(2034, 3, 11)

    async with get_db() as db:
        repo = DetectionRepository(db)
        assert await repo.get_timebucket_counts_hourly(start, end) == {"2034-03-10T23:00:00Z": 1}
        assert await repo.get_timebucket_counts_daily(start, end) == {"2034-03-10": 1}
        assert await repo.get_activity_heatmap_utc_hourly_counts(start, end, align_minutes=15) == [
            (datetime(2034, 3, 10, 23, 15), 1)
        ]
