"""Custom calendar-day ranges on Audio History endpoints: history, summary, activity-heatmap, and species (#1305)."""

from contextlib import asynccontextmanager, closing
from datetime import datetime, timedelta, timezone
import json
import os
import sqlite3
from unittest.mock import AsyncMock

import aiosqlite
import httpx
import pytest

from app.auth import create_access_token
from app.config import settings
from app.main import app
from app.routers import audio
from app.utils import public_access

SURFACES = ("history", "summary", "activity-heatmap")
NOW = datetime(2026, 11, 25, 14, 30, tzinfo=timezone.utc)
OWNER = {"Authorization": f"Bearer {create_access_token('owner')}"}


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW if tz is None else NOW.astimezone(tz)


def _counted(surface: str, payload: dict) -> int:
    return payload["total_count"] if surface == "activity-heatmap" else payload["total"]


@pytest.fixture
def audio_rows(monkeypatch, tmp_path):
    monkeypatch.setattr(audio, "datetime", _FrozenDatetime)
    monkeypatch.setattr(public_access, "datetime", _FrozenDatetime)
    path = tmp_path / "audio_custom.db"
    with closing(sqlite3.connect(os.environ["DB_PATH"])) as source, closing(sqlite3.connect(path)) as db:
        source.backup(db)
        db.execute("DELETE FROM audio_detections")
        db.commit()

    def seed(rows: list[tuple[datetime, str]]) -> None:
        with closing(sqlite3.connect(path)) as db:
            for stamp, species in rows:
                db.execute(
                    "INSERT INTO audio_detections(timestamp,species,confidence,sensor_id,raw_data) VALUES(?,?,.9,?,?)",
                    (
                        stamp.astimezone(timezone.utc).replace(tzinfo=None).isoformat(sep=" "),
                        species,
                        "Garden Mic",
                        json.dumps({"nm": "Garden Mic"}),
                    ),
                )
            db.commit()

    @asynccontextmanager
    async def database():
        async with aiosqlite.connect(path) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("PRAGMA foreign_keys=ON")
            yield db

    monkeypatch.setattr(audio, "get_db", database)
    monkeypatch.setattr(audio, "localize_audio_detections", AsyncMock())
    monkeypatch.setattr(settings.frigate, "camera_audio_mapping", {})
    return seed


def _owner_without_sign_in(monkeypatch) -> None:
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)


def _guests_see_history_days(monkeypatch, days: int) -> None:
    for key, value in {"enabled": True, "initial_setup_complete": True, "username": "owner"}.items():
        monkeypatch.setattr(settings.auth, key, value)
    for key, value in {
        "enabled": True,
        "historical_days_mode": "custom",
        "show_historical_days": days,
        "show_audio": True,
        "show_camera_names": True,
    }.items():
        monkeypatch.setattr(settings.public_access, key, value)


async def _get(surface: str, params: dict, headers: dict | None = None) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        return await client.get(f"/api/audio/{surface}", params=params, headers=headers or {})


@pytest.mark.asyncio
@pytest.mark.parametrize("surface", SURFACES)
async def test_single_calendar_day_includes_full_local_day_and_excludes_neighbors(audio_rows, monkeypatch, surface):
    _owner_without_sign_in(monkeypatch)
    # America/New_York is UTC-5 on 2026-11-20: local Nov 20 is [2026-11-20 05:00Z, 2026-11-21 04:59:59.999999Z].
    audio_rows(
        [
            (datetime(2026, 11, 20, 4, 59, 59, tzinfo=timezone.utc), "PrevDay"),
            (datetime(2026, 11, 20, 5, 0, 0, tzinfo=timezone.utc), "StartOfDay"),
            (datetime(2026, 11, 21, 4, 59, 59, tzinfo=timezone.utc), "EndOfDay"),
            (datetime(2026, 11, 21, 5, 0, 0, tzinfo=timezone.utc), "NextDay"),
        ]
    )

    resp = await _get(
        surface,
        {"start_date": "2026-11-20", "end_date": "2026-11-20"},
        {"X-Timezone": "America/New_York"},
    )
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert _counted(surface, payload) == 2
    if surface == "history":
        assert {item["species"] for item in payload["items"]} == {"StartOfDay", "EndOfDay"}


@pytest.mark.asyncio
@pytest.mark.parametrize("surface", SURFACES)
async def test_multi_day_custom_range_from_start_of_month_to_today(audio_rows, monkeypatch, surface):
    _owner_without_sign_in(monkeypatch)
    audio_rows(
        [
            (datetime(2026, 10, 31, 23, 59, tzinfo=timezone.utc), "October"),
            (datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc), "NovFirst"),
            (datetime(2026, 11, 12, 12, 0, tzinfo=timezone.utc), "MidMonth"),
            (datetime(2026, 11, 25, 14, 0, tzinfo=timezone.utc), "TodayCall"),
        ]
    )

    resp = await _get(surface, {"start_date": "2026-11-01", "end_date": "today"}, {"X-Timezone": "UTC"})
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert _counted(surface, payload) == 3
    if surface == "history":
        assert {item["species"] for item in payload["items"]} == {"NovFirst", "MidMonth", "TodayCall"}


@pytest.mark.asyncio
@pytest.mark.parametrize("surface", SURFACES)
async def test_inverted_custom_dates_return_422(audio_rows, monkeypatch, surface):
    _owner_without_sign_in(monkeypatch)

    resp = await _get(surface, {"start_date": "2026-11-20", "end_date": "2026-11-10"}, {"X-Timezone": "UTC"})

    assert resp.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize("surface", SURFACES)
async def test_guest_custom_range_is_clamped_and_never_leaks_before_shared_window(audio_rows, monkeypatch, surface):
    # Shared history: 7 days before 2026-11-25 00:00Z -> starts 2026-11-18 00:00Z.
    _guests_see_history_days(monkeypatch, 7)
    shared_start = datetime(2026, 11, 18, 0, 0, tzinfo=timezone.utc)
    audio_rows(
        [
            (datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc), "TooOld"),
            (shared_start - timedelta(seconds=1), "JustBeforeShared"),
            (shared_start, "AtSharedMidnight"),
            (datetime(2026, 11, 20, 10, 0, tzinfo=timezone.utc), "InsideShared"),
        ]
    )

    # Partially outside guest window: Nov 1..Nov 25 -> only AtSharedMidnight + InsideShared.
    guest_partial = await _get(surface, {"start_date": "2026-11-01", "end_date": "2026-11-25"}, {"X-Timezone": "UTC"})
    owner_partial = await _get(
        surface, {"start_date": "2026-11-01", "end_date": "2026-11-25"}, {"X-Timezone": "UTC", **OWNER}
    )
    assert guest_partial.status_code == 200
    assert _counted(surface, guest_partial.json()) == 2
    assert _counted(surface, owner_partial.json()) == 4
    if surface != "history":
        assert guest_partial.json()["window_start"] == "2026-11-18T00:00:00Z"

    # Entirely before guest window: Nov 1..Nov 10 -> 0 rows, must NOT leak AtSharedMidnight!
    guest_old = await _get(surface, {"start_date": "2026-11-01", "end_date": "2026-11-10"}, {"X-Timezone": "UTC"})
    assert guest_old.status_code == 200, guest_old.text
    assert _counted(surface, guest_old.json()) == 0
    if surface != "history":
        body = guest_old.json()
        assert body["window_start"] <= body["window_end"]


@pytest.mark.asyncio
@pytest.mark.parametrize("surface", SURFACES)
@pytest.mark.parametrize(
    "params",
    [
        {"start_date": "2025-01-01", "end_date": "2026-01-02"},
        {"start_date": "0001-01-01", "end_date": "0001-01-01"},
        {"start_date": "9999-12-31", "end_date": "9999-12-31"},
        {"start_date": "2026-11-01", "end_date": "9999-12-31T23:00:00-05:00"},
    ],
)
async def test_over_limit_and_boundary_audio_dates_return_422(audio_rows, monkeypatch, surface, params):
    _owner_without_sign_in(monkeypatch)

    resp = await _get(surface, params, {"X-Timezone": "Asia/Tokyo"})

    assert resp.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize("surface", SURFACES)
async def test_guest_today_only_custom_range_clamps_non_utc_viewer(audio_rows, monkeypatch, surface):
    # Today-only sharing on 2026-11-25: [2026-11-25 00:00Z, 2026-11-26 00:00Z).
    _guests_see_history_days(monkeypatch, 0)
    audio_rows(
        [
            (datetime(2026, 11, 24, 23, 30, tzinfo=timezone.utc), "BeforeUtcToday"),
            (datetime(2026, 11, 25, 10, 0, tzinfo=timezone.utc), "InsideUtcToday"),
            (datetime(2026, 11, 26, 0, 0, tzinfo=timezone.utc), "NextUtcMidnight"),
        ]
    )

    for tz in ("America/New_York", "Asia/Tokyo"):
        resp = await _get(surface, {"start_date": "2026-11-24", "end_date": "2026-11-26"}, {"X-Timezone": tz})
        assert resp.status_code == 200, resp.text
        assert _counted(surface, resp.json()) == 1
