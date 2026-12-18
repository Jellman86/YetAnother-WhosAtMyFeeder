"""Last 7 days of Audio history is seven local days, and its list, figures and grid count the same ones."""

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
import pytest
import pytest_asyncio

from app.auth import AuthContext, get_auth_context_with_legacy
from app.config import settings
from app.database import get_db
from app.main import app
from app.routers import audio as audio_router
from app.utils import public_access

pytestmark = [pytest.mark.usefixtures("history_pool"), pytest.mark.asyncio]

ROBIN = "Erithacus rubecula"
TIT = "Parus major"
HISTORY, SUMMARY, HEATMAP = "/api/audio/history", "/api/audio/summary", "/api/audio/activity-heatmap"

# Several times of day, zones ahead of and behind UTC, a half-hour zone, and the days around both
# clock changes. The instants are UTC.
MOMENTS = [
    pytest.param(datetime(2035, 12, 17, 17, 26), "Europe/Moscow", id="evening-ahead-of-utc"),
    pytest.param(datetime(2035, 12, 17, 5, 0, 20), "America/New_York", id="just-after-midnight-behind-utc"),
    pytest.param(datetime(2035, 12, 17, 4, 59, 40), "America/New_York", id="just-before-midnight-behind-utc"),
    pytest.param(datetime(2035, 12, 17, 11, 30), "Pacific/Auckland", id="already-tomorrow-far-ahead-of-utc"),
    pytest.param(datetime(2035, 12, 17, 12, 0), "Asia/Kolkata", id="half-hour-zone"),
    pytest.param(datetime(2035, 12, 17, 18, 45), "Asia/Kolkata", id="half-hour-zone-after-its-midnight"),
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
        await db.execute("DELETE FROM audio_detections")
        await db.commit()


@pytest_asyncio.fixture
async def client(monkeypatch):
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    monkeypatch.setattr(settings.classification, "unknown_bird_labels", ["Unknown Bird"])
    for module in (audio_router, public_access):
        monkeypatch.setattr(module, "datetime", FixedDatetime)
    monkeypatch.delenv("TZ", raising=False)
    await _clear()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
            yield http
    finally:
        app.dependency_overrides.pop(get_auth_context_with_legacy, None)
        await _clear()


async def _heard(calls: list[tuple[datetime, str]]) -> None:
    async with get_db() as db:
        await db.executemany(
            """INSERT INTO audio_detections (timestamp, species, confidence, sensor_id, raw_data, scientific_name)
               VALUES (?, ?, 0.9, 'BirdCam', '{}', ?)""",
            [(moment.isoformat(sep=" "), species, species) for moment, species in calls],
        )
        await db.commit()


def _utc(day: date, clock: time, zone: ZoneInfo) -> datetime:
    return datetime.combine(day, clock, tzinfo=zone).astimezone(timezone.utc).replace(tzinfo=None)


def _today(zone: str) -> date:
    return Clock.now.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(zone)).date()


async def _hear_every_day(zone: str, days: int) -> None:
    """Four calls a day, one just inside each end of the local day, for ``days`` days up to now."""
    clocks = ((time(0, 0, 5), ROBIN), (time(7, 10), TIT), (time(12, 40), ROBIN), (time(23, 59, 50), TIT))
    calls = [
        (_utc(_today(zone) - timedelta(days=back), clock, ZoneInfo(zone)), species)
        for back in range(days)
        for clock, species in clocks
    ]
    await _heard([call for call in calls if call[0] < Clock.now])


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


def _days(summary: dict) -> list[str]:
    return [point["date"] for point in summary["daily_counts"]]


@pytest.mark.parametrize(("now", "zone"), MOMENTS)
@pytest.mark.parametrize("days", [2, 7, 30])
async def test_a_number_of_days_counts_that_many_local_days(client, monkeypatch, now, zone, days):
    monkeypatch.setattr(Clock, "now", now)
    await _hear_every_day(zone, 35)

    summary = await _get(client, SUMMARY, zone, days=days)

    first = _today(zone) - timedelta(days=days - 1)
    assert _days(summary) == [(first + timedelta(days=ahead)).isoformat() for ahead in range(days)]
    assert _instant(summary["window_start"]) == _utc(first, time(0), ZoneInfo(zone)).replace(tzinfo=timezone.utc)
    assert _instant(summary["window_end"]) == now.replace(tzinfo=timezone.utc)
    # Every day before today holds all four of its calls, from its first seconds to its last.
    assert [point["count"] for point in summary["daily_counts"][:-1]] == [4] * (days - 1)


@pytest.mark.parametrize("days", [90, 365])
async def test_the_longer_windows_are_whole_local_days_too(client, days):
    await _hear_every_day("America/New_York", days + 2)

    summary = await _get(client, SUMMARY, "America/New_York", days=days)

    assert len(_days(summary)) == days
    assert summary["daily_counts"][0]["count"] == 4


@pytest.mark.parametrize(("now", "zone"), MOMENTS)
async def test_one_day_is_this_local_hour_and_the_23_before_it(client, monkeypatch, now, zone):
    monkeypatch.setattr(Clock, "now", now)
    # One call in the middle of each clock quarter hour, for two days.
    quarter = now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0)
    await _heard([(quarter - timedelta(minutes=15 * back - 1), ROBIN) for back in range(1, 193)])

    summary = await _get(client, SUMMARY, zone, days=1)
    grid = await _get(client, HEATMAP, zone, days=1)
    heard = await _get(client, "/api/audio/species", zone, span="day")

    start = _instant(summary["window_start"])
    local = start.astimezone(ZoneInfo(zone))
    assert (local.minute, local.second) == (0, 0)
    assert timedelta(hours=23) <= now.replace(tzinfo=timezone.utc) - start < timedelta(hours=24)
    assert len([cell for cell in grid["cells"] if cell["count"]]) <= 24
    assert start == _instant(heard["window_start"])
    assert summary["total"] == grid["total_count"] == sum(row["heard_count"] for row in heard["species"])


@pytest.mark.parametrize(
    ("now", "first_day", "hours"),
    [
        # London's clocks go forward at 01:00 UTC on 25 March 2035 and back at 01:00 UTC on 28 October.
        pytest.param(datetime(2035, 3, 25, 22, 59, 59), date(2035, 3, 24), 47, id="a-23-hour-day"),
        pytest.param(datetime(2035, 10, 28, 23, 59, 59), date(2035, 10, 27), 49, id="a-25-hour-day"),
    ],
)
async def test_a_clock_change_makes_the_window_an_hour_shorter_or_longer(client, monkeypatch, now, first_day, hours):
    monkeypatch.setattr(Clock, "now", now)
    await _heard([(now - timedelta(hours=back), ROBIN) for back in range(1, 72)])

    summary = await _get(client, SUMMARY, "Europe/London", days=2)

    assert _days(summary) == [first_day.isoformat(), (first_day + timedelta(days=1)).isoformat()]
    span = _instant(summary["window_end"]) - _instant(summary["window_start"])
    assert span == timedelta(hours=hours) - timedelta(seconds=1)
    assert [point["count"] for point in summary["daily_counts"]] == [24, hours - 25]


@pytest.mark.parametrize("zone", ["UTC", "Asia/Kolkata", "America/New_York"])
@pytest.mark.parametrize("days", [1, 7])
async def test_the_first_instant_counts_and_the_one_before_it_does_not(client, zone, days):
    start = _instant((await _get(client, SUMMARY, zone, days=days))["window_start"]).replace(tzinfo=None)
    await _heard([(start - timedelta(microseconds=1), TIT), (start, ROBIN)])

    history = await _get(client, HISTORY, zone, days=days)
    summary = await _get(client, SUMMARY, zone, days=days)
    grid = await _get(client, HEATMAP, zone, days=days)

    assert [item["species"] for item in history["items"]] == [ROBIN]
    assert (history["total"], summary["total"], grid["total_count"]) == (1, 1, 1)


@pytest.mark.parametrize(("now", "zone"), MOMENTS)
@pytest.mark.parametrize(("days", "span"), [(7, "week"), (30, "month")])
async def test_the_whole_page_counts_what_the_heard_board_counts(client, monkeypatch, now, zone, days, span):
    monkeypatch.setattr(Clock, "now", now)
    await _hear_every_day(zone, 35)

    history = await _get(client, HISTORY, zone, days=days)
    summary = await _get(client, SUMMARY, zone, days=days)
    grid = await _get(client, HEATMAP, zone, days=days)
    heard = await _get(client, "/api/audio/species", zone, span=span)

    total = history["total"]
    assert total > 0
    assert summary["total"] == total
    for part in ("top_species", "sources", "daily_counts", "hourly_counts"):
        assert sum(row["count"] for row in summary[part]) == total, part
    assert grid["total_count"] == sum(cell["count"] for cell in grid["cells"]) == total
    assert {row["scientific_name"]: row["count"] for row in summary["top_species"]} == {
        row["scientific_name"]: row["heard_count"] for row in heard["species"]
    }
    windows = {(_instant(body["window_start"]), _instant(body["window_end"])) for body in (summary, grid, heard)}
    assert len(windows) == 1


@pytest.mark.parametrize("end", ["2035-12-10", "2035-12-10T17:26:00Z"])
async def test_days_count_back_from_an_end_that_is_named(client, end):
    await _hear_every_day("Europe/Moscow", 20)

    summary = await _get(client, SUMMARY, "Europe/Moscow", days=7, end_date=end)

    assert _days(summary) == [f"2035-12-{day:02}" for day in range(4, 11)]
    # A day named by its date is counted whole; an instant stops the last day there.
    assert summary["daily_counts"][-1]["count"] == (4 if len(end) == 10 else 3)


async def test_an_end_of_now_asks_for_the_same_window_as_no_end(client):
    await _hear_every_day("Asia/Kolkata", 35)
    for days in (1, 7, 30):
        plain = await _get(client, SUMMARY, "Asia/Kolkata", days=days)
        settled = await _get(client, SUMMARY, "Asia/Kolkata", days=days, end_date=f"{Clock.now.isoformat()}Z")
        assert settled == plain


async def test_one_day_ending_on_a_named_day_is_that_whole_day(client, monkeypatch):
    # The clocks went back in London that day, so it lasted 25 hours.
    monkeypatch.setattr(Clock, "now", datetime(2035, 11, 5, 12))
    summary = await _get(client, SUMMARY, "Europe/London", days=1, end_date="2035-10-28")

    assert _instant(summary["window_start"]) == datetime(2035, 10, 27, 23, tzinfo=timezone.utc)
    assert _instant(summary["window_end"]) == datetime(2035, 10, 28, 23, 59, 59, 999999, tzinfo=timezone.utc)


@pytest.mark.parametrize(("end", "days"), [("0001-01-02", 7), ("0001-01-01T00:00:00Z", 7), ("0001-01-01T00:00:00Z", 1)])
async def test_days_from_before_the_calendar_begins_are_refused(client, end, days):
    params = {"days": days, "end_date": end}
    response = await client.get(SUMMARY, params=params, headers={"X-Timezone": "Pacific/Auckland"})

    assert response.status_code == 422, response.text


@pytest.mark.parametrize(
    ("asked", "window"),
    [
        pytest.param(datetime(2035, 12, 17, 17, 59, 59), {"days": 1}, id="the-hour-turns"),
        pytest.param(datetime(2035, 12, 17, 23, 59, 59), {"start_date": "2035-12-11"}, id="the-day-turns"),
        pytest.param(datetime(2035, 12, 17, 23, 59, 59), {"days": 7}, id="the-day-turns-for-a-number-of-days"),
    ],
)
async def test_one_load_answered_either_side_of_a_turn_describes_one_window(client, monkeypatch, asked, window):
    """The page names the instant it asked at, so a slow list and a quick summary still agree."""
    monkeypatch.setattr(Clock, "now", asked + timedelta(hours=1))
    await _hear_every_day("UTC", 10)
    await _heard([(asked - timedelta(hours=back), ROBIN) for back in range(1, 30)])
    await _heard([(asked + timedelta(seconds=1), TIT)])
    params = {**window, "end_date": f"{asked.isoformat()}Z"}

    monkeypatch.setattr(Clock, "now", asked)
    summary = await _get(client, SUMMARY, "UTC", **params)
    monkeypatch.setattr(Clock, "now", asked + timedelta(seconds=2))
    history = await _get(client, HISTORY, "UTC", **params)
    grid = await _get(client, HEATMAP, "UTC", **params)

    assert history["total"] == summary["total"] == grid["total_count"] > 0
    assert (grid["window_start"], grid["window_end"]) == (summary["window_start"], summary["window_end"])


@pytest.mark.parametrize("zone", ["Europe/Moscow", "America/New_York", "Asia/Kolkata", "UTC"])
async def test_a_guest_shared_seven_days_sees_seven_whole_days(client, monkeypatch, zone):
    await _hear_every_day(zone, 35)
    _as_guest(monkeypatch, 7)

    summary = await _get(client, SUMMARY, zone, days=7)

    assert [point["count"] for point in summary["daily_counts"][:-1]] == [4] * 6


@pytest.mark.parametrize("zone", ["Europe/Moscow", "America/New_York", "Asia/Kolkata", "UTC"])
@pytest.mark.parametrize("shared_days", [0, 2])
@pytest.mark.parametrize("days", [1, 7, 30])
async def test_a_guest_is_never_shown_calls_from_before_the_shared_history(
    client, monkeypatch, zone, shared_days, days
):
    shared_from = datetime(2035, 12, 17) - timedelta(days=shared_days)
    await _hear_every_day(zone, 35)
    await _heard([(shared_from - timedelta(microseconds=1), "Corvus corax"), (shared_from, "Corvus corone")])
    _as_guest(monkeypatch, shared_days)

    history = await _get(client, HISTORY, zone, days=days)
    summary = await _get(client, SUMMARY, zone, days=days)
    grid = await _get(client, HEATMAP, zone, days=days)

    assert history["total"] == summary["total"] == grid["total_count"] > 0
    assert min(_instant(item["timestamp"]) for item in history["items"]) >= shared_from.replace(tzinfo=timezone.utc)
    assert "Corvus corax" not in {row["scientific_name"] for row in summary["top_species"]}
    if days > 1:
        assert _instant(summary["window_start"]) == shared_from.replace(tzinfo=timezone.utc)
        assert "Corvus corone" in {row["scientific_name"] for row in summary["top_species"]}


@pytest.mark.parametrize(
    "now, zone, shared_days, params, shortened",
    [
        # 24 hours open at 23:30 UTC the day before, half an hour before what is shared begins.
        pytest.param(datetime(2035, 11, 25, 23, 15), "Asia/Kolkata", 0, {"days": 1}, True, id="cut-by-half-an-hour"),
        # The clocks went forward by half an hour, so a whole 24 hours open less than 23 hours ago.
        pytest.param(
            datetime(2035, 10, 7, 4, 0), "Australia/Lord_Howe", 7, {"days": 1}, False, id="whole-over-a-clock-change"
        ),
        pytest.param(datetime(2035, 12, 17, 10, 15), "UTC", 0, {"days": 1}, True, id="24-hours-of-today-only"),
        pytest.param(datetime(2035, 12, 17, 10, 15), "UTC", 0, {"start_date": "today"}, False, id="today-whole"),
        pytest.param(datetime(2035, 12, 17, 10, 15), "UTC", 3, {"days": 7}, True, id="seven-days-of-three"),
        pytest.param(datetime(2035, 12, 17, 10, 15), "UTC", 7, {"days": 7}, False, id="seven-days-whole"),
    ],
)
async def test_a_guest_is_told_when_the_shared_history_cuts_the_window_short(
    client, monkeypatch, now, zone, shared_days, params, shortened
):
    monkeypatch.setattr(Clock, "now", now)
    assert (await _get(client, SUMMARY, zone, **params))["window_shortened"] is False
    _as_guest(monkeypatch, shared_days)
    assert (await _get(client, SUMMARY, zone, **params))["window_shortened"] is shortened
