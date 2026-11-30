"""All time ranks by visits, counted by the rule every other range uses (#1148)."""

from datetime import datetime, timedelta, timezone
import uuid

import httpx
import pytest
import pytest_asyncio

from app.config import settings
from app.database import get_db
from app.main import app
from app.repositories.detection_repository import DetectionRepository
from app.repositories.visit_repository import VisitRepository

pytestmark = pytest.mark.usefixtures("history_pool")


@pytest_asyncio.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture(autouse=True)
def open_access(monkeypatch):
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)


async def _capture(event_id: str, display_name: str, at: datetime, camera: str = "feeder") -> None:
    async with get_db() as db:
        await db.execute(
            """INSERT INTO detections (detection_time, detection_index, score, display_name, category_name,
                   frigate_event, camera_name, is_hidden, manual_tagged, audio_confirmed)
               VALUES (?, 1, 0.8, ?, ?, ?, ?, 0, 0, 0)""",
            (at.replace(tzinfo=None).isoformat(sep=" "), display_name, display_name, event_id, camera),
        )
        await db.commit()


async def _event_lasts(event_id: str, start: datetime, seconds: int) -> None:
    async with get_db() as db:
        await db.execute(
            "INSERT INTO detection_event_bounds (frigate_event, start_time, end_time) VALUES (?, ?, ?)",
            (
                event_id,
                start.replace(tzinfo=None).isoformat(sep=" "),
                (start + timedelta(seconds=seconds)).replace(tzinfo=None).isoformat(sep=" "),
            ),
        )
        await db.commit()


async def _delete_events(prefix: str) -> None:
    async with get_db() as db:
        await db.execute("DELETE FROM detection_event_bounds WHERE frigate_event LIKE ?", (f"{prefix}%",))
        await db.execute("DELETE FROM detections WHERE frigate_event LIKE ?", (f"{prefix}%",))
        await db.commit()


async def _rows(client: httpx.AsyncClient, span: str) -> dict[str, dict]:
    response = await client.get(f"/api/leaderboard/species?span={span}")
    assert response.status_code == 200, response.text
    return {row["species"]: row for row in response.json()["species"]}


@pytest.mark.asyncio
async def test_all_time_counts_the_visits_the_last_24_hours_counts_over_the_same_captures(client: httpx.AsyncClient):
    prefix = f"lb-all-{uuid.uuid4().hex[:8]}"
    finch, tit = f"Folding Finch {prefix}", f"Passing Tit {prefix}"
    start = datetime.now(timezone.utc) - timedelta(hours=5)
    # Three frames of one approach, with another species passing between them, fold into one visit.
    await _capture(f"{prefix}-a1", finch, start)
    await _capture(f"{prefix}-x1", tit, start + timedelta(seconds=15))
    await _capture(f"{prefix}-a2", finch, start + timedelta(seconds=30))
    await _capture(f"{prefix}-a3", finch, start + timedelta(seconds=55))
    # A longer gap opens a second visit, and the same minute on another camera a third.
    await _capture(f"{prefix}-a4", finch, start + timedelta(minutes=40))
    await _capture(f"{prefix}-a5", finch, start + timedelta(minutes=40), camera="hedge")

    try:
        all_time, day = await _rows(client, "all"), await _rows(client, "day")
        assert all_time[finch]["window_count"] == 5
        assert all_time[finch]["window_visit_count"] == day[finch]["window_visit_count"] == 3
        assert all_time[tit]["window_visit_count"] == day[tit]["window_visit_count"] == 1
    finally:
        await _delete_events(prefix)


@pytest.mark.asyncio
async def test_all_time_reaches_back_past_the_thirty_day_range_and_has_no_earlier_window(client: httpx.AsyncClient):
    prefix = f"lb-all-old-{uuid.uuid4().hex[:8]}"
    species = f"Returning Finch {prefix}"
    now = datetime.now(timezone.utc)
    await _capture(f"{prefix}-new", species, now - timedelta(hours=2))
    # Two frames of one visit, two years back.
    await _capture(f"{prefix}-old1", species, now - timedelta(days=700))
    await _capture(f"{prefix}-old2", species, now - timedelta(days=700) + timedelta(seconds=20))

    try:
        response = await client.get("/api/leaderboard/species?span=all")
        assert response.status_code == 200, response.text
        body = response.json()
        row = next(row for row in body["species"] if row["species"] == species)
        assert body["span"] == "all"
        assert row["window_count"] == 3
        assert row["window_visit_count"] == 2
        assert (row["window_prev_count"], row["window_prev_visit_count"]) == (0, 0)
        assert body["previous_window_complete"] is False
        assert (await _rows(client, "month"))[species]["window_visit_count"] == 1
    finally:
        await _delete_events(prefix)


@pytest.mark.asyncio
async def test_all_time_counts_unknown_bird_visits_as_the_other_ranges_do(client: httpx.AsyncClient):
    prefix = f"lb-all-unknown-{uuid.uuid4().hex[:8]}"
    now = datetime.now(timezone.utc)

    async def unknown_visits(span: str) -> int:
        return (await _rows(client, span)).get("Unknown Bird", {}).get("window_visit_count", 0)

    before = {span: await unknown_visits(span) for span in ("all", "day")}
    # An Unknown bird is never folded with another: two frames are two visits in every range.
    await _capture(f"{prefix}-u1", "Unknown Bird", now - timedelta(hours=3))
    await _capture(f"{prefix}-u2", "Unknown Bird", now - timedelta(hours=3) + timedelta(seconds=10))

    try:
        assert await unknown_visits("all") - before["all"] == 2
        assert await unknown_visits("day") - before["day"] == 2
    finally:
        await _delete_events(prefix)


@pytest.mark.asyncio
@pytest.mark.parametrize(("span", "folds"), [("all", 1), ("week", 2)])
async def test_each_counted_window_is_folded_once_for_named_species_and_unknown_bird(
    client: httpx.AsyncClient, monkeypatch, span: str, folds: int
):
    prefix = f"lb-all-once-{uuid.uuid4().hex[:8]}"
    now = datetime.now(timezone.utc)
    await _capture(f"{prefix}-a", f"Counted Finch {prefix}", now - timedelta(hours=1))
    await _capture(f"{prefix}-u", "Unknown Bird", now - timedelta(hours=2))
    calls = 0
    original = VisitRepository.openings_cte

    async def counting(self, **kwargs):
        nonlocal calls
        calls += 1
        return await original(self, **kwargs)

    monkeypatch.setattr(VisitRepository, "openings_cte", counting)
    try:
        rows = await _rows(client, span)
        assert rows[f"Counted Finch {prefix}"]["window_visit_count"] == 1
        assert rows["Unknown Bird"]["window_visit_count"] >= 1
        # The whole history is the costly fold; All time has no earlier window to fold at all.
        assert calls == folds
    finally:
        await _delete_events(prefix)


@pytest.mark.asyncio
async def test_counting_openings_agrees_with_numbering_every_visit():
    """The count-only form of the visit rule and the full one cannot drift apart."""
    prefix = f"lb-all-parity-{uuid.uuid4().hex[:8]}"
    start = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=3)
    finch, tit = f"Parity Finch {prefix}", f"Parity Tit {prefix}"
    offsets = (0, 20, 50, 130, 135, 400, 401, 1000, 1055, 1125, 5000)
    for index, offset in enumerate(offsets):
        at = start + timedelta(seconds=offset)
        await _capture(f"{prefix}-f{index}", finch, at, camera="feeder" if index % 3 else "hedge")
        await _capture(f"{prefix}-t{index}", tit, at + timedelta(seconds=7))
        await _capture(f"{prefix}-u{index}", "Unknown Bird", at + timedelta(seconds=9))
    # An event still running holds its visit open past the gap after its capture.
    await _event_lasts(f"{prefix}-t0", start + timedelta(seconds=7), seconds=90)
    await _event_lasts(f"{prefix}-f7", start + timedelta(seconds=1000), seconds=200)
    window_start, window_end = start - timedelta(hours=1), start + timedelta(hours=3)

    try:
        async with get_db() as db:
            repo = DetectionRepository(db)
            counted = await repo.leaderboard_visit_counts(
                window_start=window_start,
                window_end=window_end,
                prev_start=window_start,
                prev_end=window_start,
                selected_species="Unknown Bird",
            )
            cte, params = await VisitRepository(db).grouping_cte(
                start=window_start, end=window_end - timedelta(microseconds=1)
            )
            key, join = repo._canonical_key_sql(), repo._taxonomy_join_sql()
            async with db.execute(
                f"""WITH {cte}, openings AS (
                        SELECT DISTINCT d.visit_id, {key} AS key FROM visit_members d {join}
                        WHERE d.visit_position = 1
                    ) SELECT key, COUNT(*) FROM openings GROUP BY key""",
                params,
            ) as cursor:
                numbered = {key: int(count) for key, count in await cursor.fetchall()}
        ours = {key: value for key, value in numbered.items() if prefix in key}
        assert ours == {key: window for key, (window, _) in counted.by_key.items() if prefix in key}
        assert len(ours) == 2 and all(1 < visits < len(offsets) for visits in ours.values())
        assert counted.selected[0] >= len(offsets)
        assert counted.selected[0] == numbered["label:unknown bird"]
    finally:
        await _delete_events(prefix)
