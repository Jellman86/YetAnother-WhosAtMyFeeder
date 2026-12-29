"""Custom date ranges on the Leaderboard: species, timeline, heatmap, portraits, and audio species (#1305)."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio

from app.auth import AuthContext, get_auth_context_with_legacy
from app.config import settings
from app.database import get_db
from app.main import app
from app.routers import audio as audio_router
from app.routers import species as species_router
from app.routers import stats as stats_router
from app.routers.species import clear_portraits_cache
from app.services import media_cache as media_cache_module
from app.utils import public_access

pytestmark = pytest.mark.usefixtures("history_pool")

NOW = datetime(2034, 4, 15, 14, 30)
ROBIN = "Erithacus rubecula"
TIT = "Parus major"
DUNNOCK = "Prunella modularis"

ROWS = {
    "lbc-march-early": ("2034-03-01 09:00:00", TIT),
    "lbc-prev-1": ("2034-03-20 10:00:00", ROBIN),
    "lbc-prev-2": ("2034-03-28 11:00:00", ROBIN),
    "lbc-apr-1": ("2034-04-01 08:00:00", ROBIN),
    "lbc-apr-5": ("2034-04-05 09:30:00", ROBIN),
    "lbc-apr-5-b": ("2034-04-05 16:00:00", TIT),
    "lbc-apr-15": ("2034-04-15 11:00:00", ROBIN),
}


class Clock:
    now = NOW


class FixedDatetime(datetime):
    @classmethod
    def combine(cls, day, clock, tzinfo=None):
        return datetime.combine(day, clock, tzinfo)

    @classmethod
    def now(cls, tz=None):
        instant = Clock.now.replace(tzinfo=timezone.utc)
        return instant.astimezone(tz) if tz else Clock.now


async def _insert(rows: dict[str, tuple[str, str]]) -> None:
    async with get_db() as db:
        for event, (moment, species) in rows.items():
            await db.execute(
                """INSERT INTO detections (detection_time, detection_index, score, display_name, category_name,
                    frigate_event, camera_name, is_hidden, manual_tagged, scientific_name, common_name)
                VALUES (?, 1, 0.9, ?, ?, ?, 'birdcam', 0, 0, ?, ?)""",
                (moment, species, species, event, species, species),
            )
            await db.execute(
                """INSERT INTO audio_detections (timestamp, species, confidence, sensor_id, raw_data, scientific_name)
                   VALUES (?, ?, 0.9, 'BirdCam', '{}', ?)""",
                (moment, species, species),
            )
        await db.commit()


@pytest_asyncio.fixture
async def client(monkeypatch):
    monkeypatch.setattr(Clock, "now", NOW)
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    monkeypatch.setattr(settings.classification, "unknown_bird_labels", ["Unknown Bird"])
    for module in (species_router, audio_router, stats_router, public_access):
        monkeypatch.setattr(module, "datetime", FixedDatetime)
    monkeypatch.delenv("TZ", raising=False)
    clear_portraits_cache()
    async with get_db() as db:
        await db.execute("DELETE FROM detections")
        await db.execute("DELETE FROM audio_detections")
        await db.execute("DELETE FROM species_daily_totals")
        await db.execute("DELETE FROM daily_totals_days")
        await db.commit()
    await _insert(ROWS)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
            yield http
    finally:
        app.dependency_overrides.pop(get_auth_context_with_legacy, None)
        clear_portraits_cache()
        async with get_db() as db:
            await db.execute("DELETE FROM detections")
            await db.execute("DELETE FROM audio_detections")
            await db.execute("DELETE FROM species_daily_totals")
            await db.execute("DELETE FROM daily_totals_days")
            await db.commit()


def _as_guest(monkeypatch, *, historical_days: int = 7) -> None:
    monkeypatch.setattr(settings.auth, "enabled", True)
    monkeypatch.setattr(settings.public_access, "enabled", True)
    monkeypatch.setattr(settings.public_access, "historical_days_mode", "custom")
    monkeypatch.setattr(settings.public_access, "show_historical_days", historical_days)
    monkeypatch.setattr(settings.public_access, "media_days_mode", "custom")
    monkeypatch.setattr(settings.public_access, "media_historical_days", historical_days)
    monkeypatch.setattr(settings.public_access, "show_audio", True)
    monkeypatch.setattr(settings.public_access, "show_snapshots", True)
    app.dependency_overrides[get_auth_context_with_legacy] = lambda: AuthContext("guest")


@pytest.mark.asyncio
async def test_custom_start_of_month_to_today_counts_all_surfaces_and_previous_window(client: httpx.AsyncClient):
    params = {"span": "custom", "start_date": "2034-04-01", "end_date": "2034-04-15"}

    board = (await client.get("/api/leaderboard/species", params=params)).json()
    audio_board = (await client.get("/api/audio/species", params=params)).json()
    timeline = (await client.get("/api/stats/detections/timeline", params=params)).json()
    heatmap = (await client.get("/api/stats/detections/activity-heatmap", params=params)).json()

    assert board["span"] == "custom"
    assert board["window_start"].startswith("2034-04-01T00:00:00")
    assert board["window_end"].startswith("2034-04-15T14:30:00")
    assert board["previous_window_complete"] is True
    by_species = {row["scientific_name"]: row for row in board["species"]}
    assert by_species[ROBIN]["window_count"] == 3
    # Preceding 15 days (March 17..31) held 2 Robin detections.
    assert by_species[ROBIN]["window_prev_count"] == 2
    assert by_species[TIT]["window_count"] == 1
    assert by_species[TIT]["window_prev_count"] == 0

    assert audio_board["span"] == "custom"
    audio_by_species = {row["scientific_name"]: row for row in audio_board["species"]}
    assert audio_by_species[ROBIN]["heard_count"] == 3
    assert audio_by_species[ROBIN]["heard_prev_count"] == 2

    assert timeline["span"] == "custom"
    assert timeline["bucket"] == "day"
    assert len(timeline["points"]) == 15
    assert timeline["total_count"] == 4

    assert heatmap["span"] == "custom"
    assert heatmap["total_count"] == 4


@pytest.mark.asyncio
async def test_custom_single_day_uses_hourly_timeline_and_excludes_adjacent_days(client: httpx.AsyncClient):
    params = {"span": "custom", "start_date": "2034-04-05", "end_date": "2034-04-05"}

    board = (await client.get("/api/leaderboard/species", params=params)).json()
    timeline = (await client.get("/api/stats/detections/timeline", params=params)).json()
    heatmap = (await client.get("/api/stats/detections/activity-heatmap", params=params)).json()

    assert board["window_start"].startswith("2034-04-05T00:00:00")
    assert board["window_end"].startswith("2034-04-05T23:59:59")
    assert {(r["scientific_name"], r["window_count"]) for r in board["species"]} == {(ROBIN, 1), (TIT, 1)}

    assert timeline["bucket"] == "hour"
    assert len(timeline["points"]) == 24
    assert timeline["total_count"] == 2
    assert heatmap["total_count"] == 2


@pytest.mark.asyncio
async def test_custom_range_over_90_days_uses_monthly_timeline_buckets(client: httpx.AsyncClient):
    params = {"span": "custom", "start_date": "2034-01-01", "end_date": "2034-04-15"}

    timeline = (await client.get("/api/stats/detections/timeline", params=params)).json()

    assert timeline["span"] == "custom"
    assert timeline["bucket"] == "month"
    assert len(timeline["points"]) == 4
    assert timeline["total_count"] == len(ROWS)


@pytest.mark.asyncio
async def test_custom_portraits_only_picks_crops_inside_custom_range(client: httpx.AsyncClient, monkeypatch):
    monkeypatch.setattr(
        media_cache_module.media_cache,
        "get_snapshot_metadata",
        AsyncMock(return_value={"source": "high_quality_bird_crop"}),
    )

    resp = await client.get(
        "/api/leaderboard/portraits",
        params={"span": "custom", "start_date": "2034-04-05", "end_date": "2034-04-05"},
    )
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["span"] == "custom"
    events = {p["scientific_name"]: p["frigate_event"] for p in payload["portraits"]}
    assert events == {ROBIN: "lbc-apr-5", TIT: "lbc-apr-5-b"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "endpoint",
    [
        "/api/leaderboard/species",
        "/api/leaderboard/portraits",
        "/api/stats/detections/timeline",
        "/api/stats/detections/activity-heatmap",
        "/api/audio/species",
    ],
)
@pytest.mark.parametrize(
    "params",
    [
        {"span": "custom"},
        {"span": "custom", "start_date": "2034-04-01"},
        {"span": "custom", "end_date": "2034-04-15"},
        {"span": "custom", "start_date": "2034-04-15", "end_date": "2034-04-01"},
    ],
)
async def test_custom_span_rejects_missing_or_inverted_dates_with_422(
    client: httpx.AsyncClient, endpoint: str, params: dict
):
    response = await client.get(endpoint, params=params)
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_custom_span_includes_sealed_daily_totals(client: httpx.AsyncClient):
    async with get_db() as db:
        await db.execute(
            "INSERT INTO daily_totals_days (day, sealed_at, complete) VALUES ('2034-04-03', '2034-04-04 01:00:00', 1)"
        )
        await db.execute(
            """INSERT INTO species_daily_totals (day, species_key, scientific_name, common_name, display_name,
                capture_count, visit_count) VALUES ('2034-04-03', 'name:prunella modularis', ?, ?, ?, 5, 3)""",
            (DUNNOCK, DUNNOCK, DUNNOCK),
        )
        await db.commit()

    params = {"span": "custom", "start_date": "2034-04-01", "end_date": "2034-04-05"}
    board = (await client.get("/api/leaderboard/species", params=params)).json()
    timeline = (await client.get("/api/stats/detections/timeline", params=params)).json()

    by_species = {row["scientific_name"]: row for row in board["species"]}
    assert by_species[DUNNOCK]["window_count"] == 5
    assert by_species[DUNNOCK]["window_visit_count"] == 3
    # Live captures on Apr 1 (1) + Apr 5 (2) + sealed on Apr 3 (5) = 8.
    assert timeline["total_count"] == 8
    assert timeline["daily_totals"]["totals_through"] == "2034-04-03"


@pytest.mark.asyncio
async def test_custom_span_clamps_guest_window_and_blocks_older_history(client: httpx.AsyncClient, monkeypatch):
    # Public window is 7 days before 2034-04-15 UTC midnight -> starts 2034-04-08T00:00:00Z.
    _as_guest(monkeypatch, historical_days=7)

    # Partially outside guest window: Apr 1..Apr 15 should clamp to Apr 8..Apr 15 (only lbc-apr-15).
    partial = {"span": "custom", "start_date": "2034-04-01", "end_date": "2034-04-15"}
    board = (await client.get("/api/leaderboard/species", params=partial)).json()
    audio_board = (await client.get("/api/audio/species", params=partial)).json()
    timeline = (await client.get("/api/stats/detections/timeline", params=partial)).json()
    heatmap = (await client.get("/api/stats/detections/activity-heatmap", params=partial)).json()

    assert board["window_shortened"] is True
    assert board["previous_window_mismatch"] == "shared_window"
    assert board["previous_window_complete"] is False
    assert board["window_start"].startswith("2034-04-08T00:00:00")
    assert [(r["scientific_name"], r["window_count"]) for r in board["species"]] == [(ROBIN, 1)]
    assert [(r["scientific_name"], r["heard_count"]) for r in audio_board["species"]] == [(ROBIN, 1)]
    assert timeline["total_count"] == 1
    assert heatmap["total_count"] == 1

    # Entirely before guest floor: Apr 1..Apr 5 should return empty 200 on every endpoint, leaking nothing.
    too_old = {"span": "custom", "start_date": "2034-04-01", "end_date": "2034-04-05"}
    for endpoint, count_key in (
        ("/api/leaderboard/species", "species"),
        ("/api/audio/species", "species"),
        ("/api/leaderboard/portraits", "portraits"),
    ):
        res = await client.get(endpoint, params=too_old)
        assert res.status_code == 200, res.text
        assert res.json()[count_key] == []
    for endpoint in ("/api/stats/detections/timeline", "/api/stats/detections/activity-heatmap"):
        res = await client.get(endpoint, params=too_old)
        assert res.status_code == 200, res.text
        assert res.json()["total_count"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "endpoint",
    [
        "/api/leaderboard/species",
        "/api/leaderboard/portraits",
        "/api/stats/detections/timeline",
        "/api/stats/detections/activity-heatmap",
        "/api/audio/species",
    ],
)
@pytest.mark.parametrize(
    "params",
    [
        {"span": "custom", "start_date": "2033-01-01", "end_date": "2034-01-02"},
        {"span": "custom", "start_date": "0001-01-01", "end_date": "0001-01-01"},
        {"span": "custom", "start_date": "0001-01-02", "end_date": "0001-01-02"},
        {"span": "custom", "start_date": "0001-01-02", "end_date": "0001-01-05"},
        {"span": "custom", "start_date": "9999-12-30", "end_date": "9999-12-30"},
        {"span": "custom", "start_date": "9999-12-31", "end_date": "9999-12-31"},
    ],
)
async def test_custom_span_rejects_over_limit_and_boundary_dates_with_422(
    client: httpx.AsyncClient, monkeypatch, endpoint: str, params: dict
):
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    _as_guest(monkeypatch, historical_days=7)
    response = await client.get(endpoint, params=params, headers={"X-Timezone": "UTC"})
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_custom_timeline_sealed_days_match_species_across_viewer_timezones(client: httpx.AsyncClient):
    # Instance TZ is UTC (unset). Seal Jan 11, Jan 12, and Jan 13; insert live captures on
    # Jan 13 02:00Z (= Jan 12 21:00 EST) and Jan 12 18:00Z (= Jan 13 03:00 JST).
    async with get_db() as db:
        for day in ("2034-01-11", "2034-01-12", "2034-01-13"):
            await db.execute(
                "INSERT INTO daily_totals_days (day, sealed_at, complete) VALUES (?, '2034-01-15 01:00:00', 1)",
                (day,),
            )
        await db.execute(
            """INSERT INTO species_daily_totals (day, species_key, scientific_name, common_name, display_name,
                capture_count, visit_count) VALUES
                ('2034-01-11', 'name:prunella modularis', ?, ?, ?, 4, 2),
                ('2034-01-12', 'name:prunella modularis', ?, ?, ?, 6, 3),
                ('2034-01-13', 'name:prunella modularis', ?, ?, ?, 9, 4)""",
            (DUNNOCK, DUNNOCK, DUNNOCK, DUNNOCK, DUNNOCK, DUNNOCK, DUNNOCK, DUNNOCK, DUNNOCK),
        )
        await db.commit()

    await _insert(
        {
            "tz-est-late-jan12": ("2034-01-13 02:00:00", ROBIN),
            "tz-jst-early-jan13": ("2034-01-12 18:00:00", TIT),
        }
    )

    params = {"span": "custom", "start_date": "2034-01-10", "end_date": "2034-01-12"}

    # America/New_York (UTC-5): window is [Jan 10 05:00Z, Jan 13 05:00Z).
    # Whole sealed UTC days inside window: Jan 11 (4) + Jan 12 (6) = 10.
    # Jan 13 is only partially inside, so its sealed total (9) is NOT used and the live capture at
    # Jan 13 02:00Z (Jan 12 21:00 EST) must survive on Jan 12 EST -> total = 11.
    ny_board = (
        await client.get("/api/leaderboard/species", params=params, headers={"X-Timezone": "America/New_York"})
    ).json()
    ny_timeline = (
        await client.get("/api/stats/detections/timeline", params=params, headers={"X-Timezone": "America/New_York"})
    ).json()
    assert sum(row["window_count"] for row in ny_board["species"]) == 11
    assert ny_timeline["total_count"] == 11

    # Asia/Tokyo (UTC+9): window is [Jan 9 15:00Z, Jan 12 15:00Z).
    # Whole sealed UTC days inside window: Jan 10 (not sealed) + Jan 11 (4).
    # Jan 12 UTC extends 9h past window_end into Jan 13 JST, so it must NOT be counted from sealed totals.
    tokyo_board = (
        await client.get("/api/leaderboard/species", params=params, headers={"X-Timezone": "Asia/Tokyo"})
    ).json()
    tokyo_timeline = (
        await client.get("/api/stats/detections/timeline", params=params, headers={"X-Timezone": "Asia/Tokyo"})
    ).json()
    assert sum(row["window_count"] for row in tokyo_board["species"]) == 4
    assert tokyo_timeline["total_count"] == 4


@pytest.mark.asyncio
async def test_custom_portraits_cache_hits_for_range_touching_today_and_is_bounded(
    client: httpx.AsyncClient, monkeypatch
):
    monkeypatch.setattr(
        media_cache_module.media_cache,
        "get_snapshot_metadata",
        AsyncMock(return_value={"source": "bird_crop"}),
    )
    params = {"span": "custom", "start_date": "2034-04-01", "end_date": "2034-04-15"}

    first = await client.get("/api/leaderboard/portraits", params=params)
    assert first.status_code == 200
    assert len(species_router._portraits_cache) == 1

    # Advance the clock within the same day: cache key must remain stable so it hits cache.
    monkeypatch.setattr(Clock, "now", NOW.replace(second=42, microsecond=123456))
    second = await client.get("/api/leaderboard/portraits", params=params)
    assert second.status_code == 200
    assert len(species_router._portraits_cache) == 1

    # Fill past PORTRAITS_CACHE_MAX_ENTRIES with live (unexpired) timestamps to prove cap eviction.
    import asyncio

    live_base = asyncio.get_running_loop().time() - 10.0
    for day in range(1, species_router.PORTRAITS_CACHE_MAX_ENTRIES + 10):
        species_router._portraits_cache[("custom", 9, False, f"synthetic-{day}")] = (live_base + day * 0.01, [])
    third = await client.get(
        "/api/leaderboard/portraits",
        params={"span": "custom", "start_date": "2034-04-02", "end_date": "2034-04-14"},
    )
    assert third.status_code == 200
    assert len(species_router._portraits_cache) == species_router.PORTRAITS_CACHE_MAX_ENTRIES
    assert ("custom", 9, False, "synthetic-1") not in species_router._portraits_cache


@pytest.mark.asyncio
async def test_custom_span_guest_today_only_clamps_non_utc_viewer(client: httpx.AsyncClient, monkeypatch):
    # Today-only sharing: public_events_window has non-null ceiling [2034-04-15 00:00Z, 2034-04-16 00:00Z).
    _as_guest(monkeypatch, historical_days=0)
    await _insert({"lbc-apr-14-late": ("2034-04-14 23:30:00", TIT)})

    params = {"span": "custom", "start_date": "2034-04-14", "end_date": "2034-04-15"}
    for tz in ("America/New_York", "Asia/Tokyo"):
        board = (await client.get("/api/leaderboard/species", params=params, headers={"X-Timezone": tz})).json()
        timeline = (
            await client.get("/api/stats/detections/timeline", params=params, headers={"X-Timezone": tz})
        ).json()
        # Only lbc-apr-15 (2034-04-15 11:00Z) is inside the UTC shared day; Apr 14 23:30Z must never leak.
        assert [(r["scientific_name"], r["window_count"]) for r in board["species"]] == [(ROBIN, 1)]
        assert timeline["total_count"] == 1
