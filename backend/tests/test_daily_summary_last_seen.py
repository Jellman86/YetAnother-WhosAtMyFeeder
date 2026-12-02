"""Each daily-summary species row says when that species was last seen (#1187).

A Home Assistant sensor reads a day's species from `GET /api/stats/daily-summary` without signing
in, because guests get at most 50 visits per list request. `last_seen` is the time of the capture
`latest_event` names, read from the same captures as the rest of the row.
"""

from datetime import datetime

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.auth import create_access_token
from app.config import settings
from app.database import close_db, get_db, init_db
from app.main import app
from app.routers import stats as stats_router
from app.utils.api_datetime import serialize_storage_datetime

NOW = datetime(2034, 3, 10, 18, 0, 0)


@pytest_asyncio.fixture(autouse=True)
async def isolated_db(monkeypatch):
    monkeypatch.setattr(stats_router, "utc_naive_now", lambda: NOW)
    monkeypatch.setattr(settings.auth, "enabled", True)
    monkeypatch.setattr(settings.auth, "initial_setup_complete", True)
    monkeypatch.setattr(settings.auth, "username", "owner")
    monkeypatch.setattr(settings.public_access, "enabled", True)
    monkeypatch.setattr(settings.public_access, "historical_days_mode", "custom")
    monkeypatch.setattr(settings.public_access, "show_historical_days", 7)
    await init_db()
    try:
        async with get_db() as db:
            await db.execute("DELETE FROM detections")
            await db.commit()
        yield
    finally:
        await close_db()


def _owner_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token('owner')}"}


async def _seed(rows: list[tuple[str, datetime, str, str | None, int]]) -> None:
    async with get_db() as db:
        await db.executemany(
            """
            INSERT INTO detections (
                frigate_event, camera_name, detection_time, detection_index, score,
                display_name, category_name, scientific_name, is_hidden, manual_tagged
            )
            VALUES (?, 'birdcam', ?, 1, 0.9, ?, ?, ?, ?, 0)
            """,
            [
                (event, serialize_storage_datetime(at), name, name, scientific, hidden)
                for event, at, name, scientific, hidden in rows
            ],
        )
        await db.commit()


async def _summaries(window: str) -> tuple[dict, dict]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        owner = await client.get(f"/api/stats/daily-summary?window={window}", headers=_owner_headers())
        guest = await client.get(f"/api/stats/daily-summary?window={window}")
    assert owner.status_code == 200, owner.text
    assert guest.status_code == 200, guest.text
    return owner.json(), guest.json()


def _rows_by_species(body: dict) -> dict[str, dict]:
    return {row["species"]: row for row in body["top_species"]}


@pytest.mark.asyncio
async def test_last_seen_is_the_latest_visible_capture_in_todays_window_for_owner_and_guest():
    await _seed(
        [
            # Yesterday's robin is outside today's window.
            ("robin-yesterday", datetime(2034, 3, 9, 23, 0), "European Robin", "Erithacus rubecula", 0),
            ("robin-morning", datetime(2034, 3, 10, 7, 0), "European Robin", "Erithacus rubecula", 0),
            ("robin-late", datetime(2034, 3, 10, 9, 30, 15), "European Robin", "Erithacus rubecula", 0),
            # A hidden capture later in the day is not the robin's last sighting.
            ("robin-hidden", datetime(2034, 3, 10, 11, 0), "European Robin", "Erithacus rubecula", 1),
            ("wren", datetime(2034, 3, 10, 8, 15), "Eurasian Wren", "Troglodytes troglodytes", 0),
            ("unknown", datetime(2034, 3, 10, 12, 45), "Unknown Bird", None, 0),
        ]
    )

    owner, guest = await _summaries("today")

    expected = {
        "European Robin": ("robin-late", "2034-03-10T09:30:15Z"),
        "Eurasian Wren": ("wren", "2034-03-10T08:15:00Z"),
        "Unknown Bird": ("unknown", "2034-03-10T12:45:00Z"),
    }
    for body in (owner, guest):
        rows = _rows_by_species(body)
        assert {name: (row["latest_event"], row["last_seen"]) for name, row in rows.items()} == expected
        # The same UTC format as the window bounds in this response.
        assert body["window_start"] == "2034-03-10T00:00:00Z"


@pytest.mark.asyncio
async def test_a_guest_never_sees_a_last_seen_before_the_shared_history_starts(monkeypatch):
    # Rolling 24 hours from 18:00 opens yesterday at 18:00; with no shared past days a guest's
    # history starts at today's 00:00 UTC, so a wren seen only last night is the owner's alone.
    monkeypatch.setattr(settings.public_access, "show_historical_days", 0)
    await _seed(
        [
            ("wren-night", datetime(2034, 3, 9, 21, 0), "Eurasian Wren", "Troglodytes troglodytes", 0),
            ("robin", datetime(2034, 3, 10, 9, 0), "European Robin", "Erithacus rubecula", 0),
        ]
    )

    owner, guest = await _summaries("rolling")

    assert _rows_by_species(owner)["Eurasian Wren"]["last_seen"] == "2034-03-09T21:00:00Z"
    assert "Eurasian Wren" not in _rows_by_species(guest)
    assert _rows_by_species(guest)["European Robin"]["last_seen"] == "2034-03-10T09:00:00Z"


@pytest.mark.asyncio
async def test_last_seen_follows_latest_event_when_one_bird_arrives_under_two_identity_keys():
    # One robin stored once by scientific name and once by name alone: the rows fold into one,
    # and its photo and last sighting must still name the same capture.
    await _seed(
        [
            ("robin-keyed", datetime(2034, 3, 10, 10, 0), "European Robin", "Erithacus rubecula", 0),
            ("robin-unkeyed", datetime(2034, 3, 10, 14, 5), "European Robin", None, 0),
        ]
    )

    owner, _guest = await _summaries("today")

    async with get_db() as db:
        async with db.execute("SELECT frigate_event, detection_time FROM detections") as cursor:
            stored = {event: at for event, at in await cursor.fetchall()}
    for row in owner["top_species"]:
        captured_at = datetime.fromisoformat(str(stored[row["latest_event"]]))
        assert row["last_seen"] == captured_at.strftime("%Y-%m-%dT%H:%M:%SZ")
    assert any(row["latest_event"] == "robin-unkeyed" for row in owner["top_species"])
