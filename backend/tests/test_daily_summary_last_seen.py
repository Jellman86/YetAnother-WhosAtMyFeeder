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
from app.ratelimit import limiter
from app.routers import stats as stats_router
from app.utils.api_datetime import serialize_storage_datetime

NOW = datetime(2034, 3, 10, 18, 0, 0)


@pytest_asyncio.fixture(autouse=True)
async def isolated_db(migrated_history_db, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(migrated_history_db))
    monkeypatch.setattr(stats_router, "utc_naive_now", lambda: NOW)
    monkeypatch.setattr(settings.auth, "enabled", True)
    monkeypatch.setattr(settings.auth, "initial_setup_complete", True)
    monkeypatch.setattr(settings.auth, "username", "owner")
    monkeypatch.setattr(settings.public_access, "enabled", True)
    monkeypatch.setattr(settings.public_access, "historical_days_mode", "custom")
    monkeypatch.setattr(settings.public_access, "show_historical_days", 7)
    await init_db()
    try:
        yield
    finally:
        await close_db()


def _owner_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token('owner')}"}


async def _seed(rows: list[tuple[str, datetime | str, str, str | None, int]]) -> None:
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
                (
                    event,
                    serialize_storage_datetime(at) if isinstance(at, datetime) else at,
                    name,
                    name,
                    scientific,
                    hidden,
                )
                for event, at, name, scientific, hidden in rows
            ],
        )
        await db.commit()


async def _summaries(window: str, zone: str = "UTC") -> tuple[dict, dict]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-Timezone": zone}
        owner = await client.get(f"/api/stats/daily-summary?window={window}", headers={**headers, **_owner_headers()})
        guest = await client.get(f"/api/stats/daily-summary?window={window}", headers=headers)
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
            # A legacy offset timestamp still gives the same UTC instant in the response.
            ("robin-late", "2034-03-10 15:30:15.123456+06:00", "European Robin", "Erithacus rubecula", 0),
            # A hidden capture later in the day is not the robin's last sighting.
            ("robin-hidden", datetime(2034, 3, 10, 11, 0), "European Robin", "Erithacus rubecula", 1),
            ("wren", datetime(2034, 3, 10, 8, 15), "Eurasian Wren", "Troglodytes troglodytes", 0),
            ("unknown", datetime(2034, 3, 10, 12, 45), "Unknown Bird", None, 0),
        ]
    )

    owner, guest = await _summaries("today", zone="America/New_York")

    expected = {
        "European Robin": ("robin-late", "2034-03-10T09:30:15.123456Z"),
        "Eurasian Wren": ("wren", "2034-03-10T08:15:00Z"),
        "Unknown Bird": ("unknown", "2034-03-10T12:45:00Z"),
    }
    for body in (owner, guest):
        rows = _rows_by_species(body)
        assert {name: (row["latest_event"], row["last_seen"]) for name, row in rows.items()} == expected
        # The same UTC format as the window bounds in this response.
        assert body["window_start"] == "2034-03-10T05:00:00Z"
        assert body["window_end"] == "2034-03-10T18:00:00Z"


@pytest.mark.asyncio
async def test_a_guest_never_sees_a_last_seen_before_the_shared_history_starts(monkeypatch):
    # Rolling 24 hours from 18:00 opens yesterday at 18:00; with no shared past days a guest's
    # history starts at today's 00:00 UTC, so a wren seen only last night is the owner's alone.
    monkeypatch.setattr(settings.public_access, "show_historical_days", 0)
    await _seed(
        [
            ("wren-night", datetime(2034, 3, 9, 21, 0), "Eurasian Wren", "Troglodytes troglodytes", 0),
            ("wren-offset", "2034-03-10 01:10:00+02:00", "Eurasian Wren", "Troglodytes troglodytes", 0),
            ("robin", "2034-03-10T09:00:00Z", "European Robin", "Erithacus rubecula", 0),
        ]
    )

    owner, guest = await _summaries("rolling")

    owner_wren = _rows_by_species(owner)["Eurasian Wren"]
    assert (owner_wren["latest_event"], owner_wren["last_seen"]) == ("wren-offset", "2034-03-09T23:10:00Z")
    guest_rows = _rows_by_species(guest)
    assert list(guest_rows) == ["European Robin"]
    assert (guest_rows["European Robin"]["latest_event"], guest_rows["European Robin"]["last_seen"]) == (
        "robin",
        "2034-03-10T09:00:00Z",
    )


@pytest.mark.asyncio
async def test_last_seen_follows_latest_event_when_one_bird_arrives_under_two_identity_keys():
    # The catalogue-keyed bucket keeps its name after it absorbs the taxon-keyed bucket.
    # The second bucket's newer capture supplies both the photo and the time.
    await _seed(
        [
            ("robin-catalogue", datetime(2034, 3, 10, 10, 0), "European Robin", "Erithacus rubecula", 0),
            ("robin-taxon", datetime(2034, 3, 10, 14, 5), "Redbreast", "Erithacus rubecula", 0),
        ]
    )
    async with get_db() as db:
        await db.execute(
            "UPDATE detections SET taxa_id = 12716 WHERE frigate_event IN ('robin-catalogue', 'robin-taxon')"
        )
        await db.execute("UPDATE detections SET species_id = 1 WHERE frigate_event = 'robin-catalogue'")
        await db.commit()

    owner, guest = await _summaries("today")

    for body in (owner, guest):
        (robin,) = body["top_species"]
        assert robin["species"] == "European Robin"
        assert robin["count"] == 2
        assert robin["latest_event"] == "robin-taxon"
        assert robin["last_seen"] == "2034-03-10T14:05:00Z"


@pytest.mark.asyncio
async def test_today_summary_preserves_rolling_guest_rate_limit_budget(monkeypatch):
    """A guest polling rolling and today at 2/min keeps both windows available while enforcing 2/min each."""
    limiter._storage.reset()
    monkeypatch.setattr(limiter, "enabled", True)
    monkeypatch.setattr(settings.public_access, "rate_limit_per_minute", 2)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            statuses = [
                (await client.get("/api/stats/daily-summary")).status_code,
                (await client.get("/api/stats/daily-summary?window=today")).status_code,
                (await client.get("/api/stats/daily-summary")).status_code,
                (await client.get("/api/stats/daily-summary?window=today")).status_code,
            ]
            assert statuses == [200, 200, 200, 200]

            # Both windows still enforce the 2/min guest limit independently, omitted and explicit
            # `rolling` share one bucket, and invalid windows are rejected before running.
            assert (await client.get("/api/stats/daily-summary")).status_code == 429
            assert (await client.get("/api/stats/daily-summary?window=rolling")).status_code == 429
            assert (await client.get("/api/stats/daily-summary?window=today")).status_code == 429
            assert (await client.get("/api/stats/daily-summary?window=bogus")).status_code == 422

            # Owner requests stay on their own higher quota.
            assert (await client.get("/api/stats/daily-summary", headers=_owner_headers())).status_code == 200
            assert (
                await client.get("/api/stats/daily-summary?window=today", headers=_owner_headers())
            ).status_code == 200
    finally:
        limiter._storage.reset()
