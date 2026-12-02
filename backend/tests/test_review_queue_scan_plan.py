"""Needs your call reads its window by time, not by walking every visible capture.

The queue is read again after every decision, Undo and refused skip (#1183). Written as
`is_hidden = 0 OR is_hidden IS NULL`, the scan let SQLite choose a two-part search of the
hidden-flag index, which visits every visible capture in the history: 37 ms on 200,000 captures
instead of under 1 ms through the time index. The planner's statistics are whatever one migration's
ANALYZE recorded, often an empty table, so the plan must hold with those, with none, and with
current ones. A capture whose hidden flag was never set still counts as visible.
"""

from datetime import datetime, timedelta

import pytest
import pytest_asyncio

from app.database import close_db, get_db, init_db
from app.repositories.detection_repository import WAITING_IN_WINDOW_SQL, DetectionRepository
from app.utils.api_datetime import serialize_storage_datetime

NOW = datetime(2034, 3, 10, 18, 0, 0)


@pytest_asyncio.fixture(autouse=True)
async def isolated_db():
    await init_db()
    async with get_db() as db:
        async with db.execute("SELECT tbl, idx, stat FROM sqlite_stat1") as cursor:
            statistics = await cursor.fetchall()
    try:
        async with get_db() as db:
            await db.execute("DELETE FROM detections")
            await db.commit()
        yield
    finally:
        # The database is shared with later tests: leave neither these rows nor new statistics behind.
        async with get_db() as db:
            await db.execute("DELETE FROM detections")
            await db.execute("DELETE FROM sqlite_stat1")
            await db.executemany("INSERT INTO sqlite_stat1 (tbl, idx, stat) VALUES (?, ?, ?)", statistics)
            await db.commit()
        await close_db()


async def _seed(rows: list[tuple[str, datetime, int | None, int]]) -> None:
    async with get_db() as db:
        await db.executemany(
            """
            INSERT INTO detections (
                frigate_event, camera_name, detection_time, detection_index, score,
                display_name, category_name, is_hidden, manual_tagged
            )
            VALUES (?, 'birdcam', ?, 1, 0.2, 'Unknown Bird', 'Unknown Bird', ?, ?)
            """,
            [(event, serialize_storage_datetime(at), hidden, manual) for event, at, hidden, manual in rows],
        )
        await db.commit()


async def _plan(db) -> list[str]:
    async with db.execute("EXPLAIN QUERY PLAN " + WAITING_IN_WINDOW_SQL, ("2034-03-09", "2034-03-12")) as cursor:
        return [str(row[3]) for row in await cursor.fetchall()]


TIME_INDEX_PLAN = ["SEARCH d USING INDEX idx_detections_time (detection_time>? AND detection_time<?)"]


@pytest.mark.asyncio
async def test_waiting_scan_searches_the_time_index_whatever_the_planner_statistics():
    await _seed([(f"ev-{i}", NOW - timedelta(hours=i), int(i % 5 == 0), 0) for i in range(200)])
    async with get_db() as db:
        as_migrated = await _plan(db)
        await db.execute("DELETE FROM sqlite_stat1")
        # Reloads the (now empty) statistics into this connection's planner.
        await db.execute("ANALYZE sqlite_schema")
        without_statistics = await _plan(db)
        await db.execute("ANALYZE")
        analysed = await _plan(db)
        await db.commit()

    assert as_migrated == TIME_INDEX_PLAN
    assert without_statistics == TIME_INDEX_PLAN
    assert analysed == TIME_INDEX_PLAN


@pytest.mark.asyncio
async def test_waiting_scan_counts_a_capture_whose_hidden_flag_was_never_set():
    await _seed(
        [
            ("visible", NOW - timedelta(hours=1), 0, 0),
            ("never-set", NOW - timedelta(hours=2), None, 0),
            ("hidden", NOW - timedelta(hours=3), 1, 0),
            ("decided", NOW - timedelta(hours=4), 0, 1),
            ("before-window", NOW - timedelta(days=2), 0, 0),
        ]
    )
    async with get_db() as db:
        repo = DetectionRepository(db)
        entries, total, unresolved = await repo.get_review_queue(
            window_start=NOW - timedelta(days=1),
            window_end=NOW,
            threshold=0.6,
            max_sightings=0,
            first_seen_cutoff=NOW,
            new_species_limit=0,
            blocked_labels=[],
            blocked_species=[],
            limit=10,
        )

    assert sorted(entry.detection.frigate_event for entry in entries) == ["never-set", "visible"]
    assert total == 2
    assert unresolved == 2
