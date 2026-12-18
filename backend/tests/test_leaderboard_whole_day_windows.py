"""Last 7 days is seven whole-day bars, and every part of the Leaderboard counts the same ones (#1312)."""

from datetime import date, datetime, time, timedelta, timezone
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import httpx
import pytest
import pytest_asyncio

from app.auth import AuthContext, get_auth_context_with_legacy
from app.config import settings
from app.database import get_db
from app.main import app
from app.routers import audio as audio_router
from app.routers import events as events_router
from app.routers import species as species_router
from app.routers import stats as stats_router
from app.routers.species import clear_portraits_cache
from app.services import media_cache as media_cache_module
from app.utils import public_access

pytestmark = [pytest.mark.usefixtures("history_pool"), pytest.mark.asyncio]

ROBIN = "Erithacus rubecula"
TIT = "Parus major"
SPAN_DAYS = {"week": 7, "month": 30}

# Times of day (one just after local midnight), zones ahead of and behind UTC, a half-hour zone, and
# weeks and months that hold each clock change.
MOMENTS = [
    pytest.param(datetime(2035, 12, 17, 17, 26), "Europe/Moscow", id="evening-ahead-of-utc"),
    pytest.param(datetime(2035, 12, 17, 5, 0, 20), "America/New_York", id="just-after-midnight-behind-utc"),
    pytest.param(datetime(2035, 12, 17, 12, 0), "Asia/Kolkata", id="half-hour-zone"),
    pytest.param(datetime(2035, 3, 27, 9, 30), "Europe/London", id="clocks-went-forward"),
    pytest.param(datetime(2035, 10, 30, 23, 40), "Europe/London", id="clocks-went-back"),
]


class Clock:
    now = datetime(2035, 12, 17, 17, 26)


class FixedDatetime(datetime):
    @classmethod
    def combine(cls, day, clock, tzinfo=None):
        return datetime.combine(day, clock, tzinfo)

    @classmethod
    def now(cls, tz=None):
        instant = Clock.now.replace(tzinfo=timezone.utc)
        return instant.astimezone(tz) if tz else Clock.now


async def _clear() -> None:
    async with get_db() as db:
        for table in ("detections", "audio_detections", "species_daily_totals", "daily_totals_days"):
            await db.execute(f"DELETE FROM {table}")
        await db.commit()


@pytest_asyncio.fixture
async def client(monkeypatch):
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    monkeypatch.setattr(settings.classification, "unknown_bird_labels", ["Unknown Bird"])
    for module in (species_router, audio_router, stats_router, events_router, public_access):
        monkeypatch.setattr(module, "datetime", FixedDatetime)
    monkeypatch.delenv("TZ", raising=False)
    clear_portraits_cache()
    await _clear()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
            yield http
    finally:
        app.dependency_overrides.pop(get_auth_context_with_legacy, None)
        clear_portraits_cache()
        await _clear()


async def _seen_and_heard(captures: list[tuple[datetime, str]]) -> None:
    async with get_db() as db:
        for index, (moment, species) in enumerate(captures):
            at = moment.strftime("%Y-%m-%d %H:%M:%S")
            await db.execute(
                """INSERT INTO detections (detection_time, detection_index, score, display_name, category_name,
                    frigate_event, camera_name, is_hidden, manual_tagged, scientific_name, common_name)
                VALUES (?, 1, 0.9, ?, ?, ?, 'birdcam', 0, 0, ?, ?)""",
                (at, species, species, f"lbw-{index}", species, species),
            )
            await db.execute(
                """INSERT INTO audio_detections (timestamp, species, confidence, sensor_id, raw_data, scientific_name)
                   VALUES (?, ?, 0.9, 'BirdCam', '{}', ?)""",
                (at, species, species),
            )
        await db.commit()


def _utc(day: date, clock: time, zone: ZoneInfo) -> datetime:
    return datetime.combine(day, clock, tzinfo=zone).astimezone(timezone.utc).replace(tzinfo=None)


async def _seed_every_day(zone: ZoneInfo, days: int) -> None:
    """Four captures a day, one just inside each end of the local day, for ``days`` days up to now."""
    today = Clock.now.replace(tzinfo=timezone.utc).astimezone(zone).date()
    clocks = ((time(0, 0, 5), ROBIN), (time(7, 10), TIT), (time(12, 40), ROBIN), (time(23, 59, 50), TIT))
    captures = [
        (_utc(today - timedelta(days=back), clock, zone), species) for back in range(days) for clock, species in clocks
    ]
    await _seen_and_heard([capture for capture in captures if capture[0] < Clock.now])


async def _get(client: httpx.AsyncClient, path: str, zone: str, **params) -> dict:
    response = await client.get(path, params=params, headers={"X-Timezone": zone})
    assert response.status_code == 200, response.text
    return response.json()


def _as_guest(monkeypatch, days: int) -> None:
    monkeypatch.setattr(settings.public_access, "enabled", True)
    monkeypatch.setattr(settings.public_access, "historical_days_mode", "custom")
    monkeypatch.setattr(settings.public_access, "show_historical_days", days)
    monkeypatch.setattr(settings.public_access, "show_audio", True)
    app.dependency_overrides[get_auth_context_with_legacy] = lambda: AuthContext("guest")


def _instant(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


@pytest.mark.parametrize(("now", "zone"), MOMENTS)
@pytest.mark.parametrize("span", ["week", "month"])
async def test_a_span_draws_one_whole_bar_for_each_of_its_days(client, monkeypatch, now, zone, span):
    monkeypatch.setattr(Clock, "now", now)
    await _seed_every_day(ZoneInfo(zone), 65)

    chart = await _get(client, "/api/stats/detections/timeline", zone, span=span)

    local_days = [_instant(point["bucket_start"]).astimezone(ZoneInfo(zone)) for point in chart["points"]]
    today = now.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(zone)).date()
    assert [day.date() for day in local_days] == [
        today - timedelta(days=back) for back in reversed(range(SPAN_DAYS[span]))
    ]
    assert _instant(chart["window_start"]) == local_days[0]
    # Every day before today holds all four captures, from its first seconds to its last.
    assert [point["count"] for point in chart["points"][:-1]] == [4] * (SPAN_DAYS[span] - 1)


@pytest.mark.parametrize(("now", "zone"), MOMENTS)
async def test_the_last_24_hours_draw_24_hourly_bars(client, monkeypatch, now, zone):
    monkeypatch.setattr(Clock, "now", now)
    await _seed_every_day(ZoneInfo(zone), 3)

    chart = await _get(client, "/api/stats/detections/timeline", zone, span="day")

    starts = [_instant(point["bucket_start"]) for point in chart["points"]]
    assert len(starts) == 24
    assert _instant(chart["window_start"]) == starts[0]
    assert all(later - earlier == timedelta(hours=1) for earlier, later in zip(starts, starts[1:]))


@pytest.mark.parametrize(("now", "zone"), MOMENTS)
@pytest.mark.parametrize("span", ["today", "day", "week", "month"])
async def test_every_part_of_the_leaderboard_counts_the_same_captures(client, monkeypatch, now, zone, span):
    monkeypatch.setattr(Clock, "now", now)
    await _seed_every_day(ZoneInfo(zone), 65)

    board = await _get(client, "/api/leaderboard/species", zone, span=span)
    heard = await _get(client, "/api/audio/species", zone, span=span)
    heatmap = await _get(client, "/api/stats/detections/activity-heatmap", zone, span=span)
    chart = await _get(client, "/api/stats/detections/timeline", zone, span=span, compare_species=[ROBIN, TIT])

    total = sum(point["count"] for point in chart["points"])
    ranked = {row["scientific_name"]: row["window_count"] for row in board["species"]}
    compared = {line["species"]: sum(point["count"] for point in line["points"]) for line in chart["compare_series"]}
    assert total > 0
    assert chart["total_count"] == total
    assert sum(ranked.values()) == total
    assert heatmap["total_count"] == total
    assert {name: count for name, count in compared.items() if count} == ranked
    assert {row["scientific_name"]: row["heard_count"] for row in heard["species"]} == ranked
    starts = {_instant(body["window_start"]) for body in (board, heard, heatmap, chart)}
    assert len(starts) == 1


@pytest.mark.parametrize(("now", "zone"), MOMENTS)
@pytest.mark.parametrize("span", ["week", "month"])
async def test_explorer_opens_the_same_period(client, monkeypatch, now, zone, span):
    monkeypatch.setattr(Clock, "now", now)
    await _seed_every_day(ZoneInfo(zone), 65)
    today = now.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(zone)).date()

    board = await _get(client, "/api/leaderboard/species", zone, span=span)
    # Explorer's "Last 7 days" and "Last 30 days" ask for these calendar days.
    explorer = await _get(
        client,
        "/api/events/count",
        zone,
        start_date=(today - timedelta(days=SPAN_DAYS[span] - 1)).isoformat(),
        end_date=today.isoformat(),
    )

    assert explorer["count"] == sum(row["window_count"] for row in board["species"])


async def test_the_trend_compares_the_same_days_so_far_a_week_earlier(client, monkeypatch):
    monkeypatch.setattr(Clock, "now", datetime(2035, 12, 17, 9, 0))
    await _seen_and_heard(
        [
            (datetime(2035, 12, 1, 12), TIT),  # history reaching past both weeks
            (datetime(2035, 12, 4, 0, 5), ROBIN),  # the first minutes of the week before
            (datetime(2035, 12, 10, 8, 55), ROBIN),  # this time a week ago
            (datetime(2035, 12, 10, 12, 0), ROBIN),  # later that day: today has not got there yet
            (datetime(2035, 12, 11, 0, 5), ROBIN),
            (datetime(2035, 12, 17, 8, 0), ROBIN),
        ]
    )

    board = await _get(client, "/api/leaderboard/species", "UTC", span="week")

    (robin,) = board["species"]
    assert (robin["window_count"], robin["window_prev_count"]) == (2, 2)
    assert board["previous_window_mismatch"] is None
    assert board["previous_window_complete"] is True


@pytest.mark.parametrize("zone", ["Europe/Moscow", "Asia/Kolkata", "Asia/Kathmandu"])
async def test_the_weather_overlay_has_one_whole_day_for_each_bar(client, monkeypatch, zone):
    monkeypatch.setattr(Clock, "now", datetime(2035, 12, 17, 17, 26))
    await _seed_every_day(ZoneInfo(zone), 10)
    first_hour = datetime(2035, 12, 1)
    rain = {
        (first_hour + timedelta(hours=hour)).strftime("%Y-%m-%dT%H:00"): {"rain": 1.0, "condition_code": 61}
        for hour in range(24 * 20)
    }
    monkeypatch.setattr(stats_router.weather_service, "get_hourly_weather", AsyncMock(return_value=rain))
    monkeypatch.setattr(stats_router.weather_service, "get_daily_sun_times", AsyncMock(return_value={}))

    chart = await _get(client, "/api/stats/detections/timeline", zone, span="week", include_weather=True)

    assert len(chart["weather"]) == 7
    assert [point["bucket_start"] for point in chart["weather"]] == [point["bucket_start"] for point in chart["points"]]
    assert [point["rain_total"] for point in chart["weather"][:-1]] == [24.0] * 6


@pytest.mark.parametrize("zone", ["Europe/Moscow", "America/New_York", "Asia/Kolkata", "UTC"])
async def test_a_guest_shared_seven_days_sees_seven_whole_bars(client, monkeypatch, zone):
    monkeypatch.setattr(Clock, "now", datetime(2035, 12, 17, 17, 26))
    await _seed_every_day(ZoneInfo(zone), 65)
    _as_guest(monkeypatch, 7)

    chart = await _get(client, "/api/stats/detections/timeline", zone, span="week")
    board = await _get(client, "/api/leaderboard/species", zone, span="week")

    assert [point["count"] for point in chart["points"][:-1]] == [4] * 6
    assert sum(row["window_count"] for row in board["species"]) == chart["total_count"]
    assert board["window_shortened"] is False
    # The week before reaches past what is shared, so no trend is claimed.
    assert board["previous_window_mismatch"] == "shared_window"


@pytest.mark.parametrize("zone", ["Europe/Moscow", "America/New_York", "UTC"])
async def test_a_guest_never_counts_past_a_shorter_shared_window(client, monkeypatch, zone):
    monkeypatch.setattr(Clock, "now", datetime(2035, 12, 17, 17, 26))
    await _seed_every_day(ZoneInfo(zone), 65)
    _as_guest(monkeypatch, 2)

    for span in ("week", "month"):
        chart = await _get(client, "/api/stats/detections/timeline", zone, span=span)
        board = await _get(client, "/api/leaderboard/species", zone, span=span)

        assert _instant(chart["window_start"]) == datetime(2035, 12, 15, tzinfo=timezone.utc)
        assert sum(row["window_count"] for row in board["species"]) == chart["total_count"]
        assert board["window_shortened"] is True


async def test_photographs_are_chosen_again_when_the_week_opens_on_another_day(client, monkeypatch):
    monkeypatch.setattr(
        media_cache_module.media_cache,
        "get_snapshot_metadata",
        AsyncMock(return_value={"source": "high_quality_bird_crop"}),
    )
    # 11:00 UTC on 11 December is inside Auckland's week, which opened there at 11:00 UTC on the 10th,
    # and the week of a viewer in New York, whose week opened at 05:00 UTC on the 11th. The Great Tit
    # at 20:00 UTC on the 10th is in the first alone.
    monkeypatch.setattr(Clock, "now", datetime(2035, 12, 17, 9, 0))
    await _seen_and_heard([(datetime(2035, 12, 10, 20), TIT), (datetime(2035, 12, 11, 11), ROBIN)])

    auckland = await _get(client, "/api/leaderboard/portraits", "Pacific/Auckland", span="week")
    new_york = await _get(client, "/api/leaderboard/portraits", "America/New_York", span="week")

    assert {portrait["scientific_name"] for portrait in auckland["portraits"]} == {ROBIN, TIT}
    assert {portrait["scientific_name"] for portrait in new_york["portraits"]} == {ROBIN}


async def test_the_dashboards_rolling_day_keeps_the_part_hour_the_leaderboards_day_leaves_out(client, monkeypatch):
    monkeypatch.setattr(Clock, "now", datetime(2035, 12, 17, 15, 10))
    # Seen at 15:20 yesterday: inside the last 24 hours, and before the 23 whole hours and this one.
    await _seen_and_heard([(datetime(2035, 12, 16, 15, 20), ROBIN)])

    board = await _get(client, "/api/leaderboard/species", "UTC", span="day")
    rolling = await _get(client, "/api/leaderboard/species", "UTC", span="day", rolling="true")
    heard = await _get(client, "/api/audio/species", "UTC", span="day", rolling="true")

    assert board["species"] == []
    assert [row["window_count"] for row in rolling["species"]] == [1]
    assert rolling["window_start"] == heard["window_start"] == "2035-12-16T15:10:00+00:00"
