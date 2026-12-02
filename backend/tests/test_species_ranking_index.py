"""The species picker ranks what this feeder has seen from one index, not from every capture (#1188).

Opening the picker with no text ranks every species recorded on a visible capture by how often it
was seen. With only the hidden-flag index, SQLite read each visible capture's row for its name and
time: 100 to 180 ms on 200,000 captures, against about 5 ms for the name lookups that follow. An
index holding the flag, the name and the time answers the ranking from the index alone, whatever
the planner's statistics say.
"""

import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest
import pytest_asyncio

from app.database import close_db, get_db, init_db
from app.repositories.species_repository import MOST_DETECTED_LABELS_SQL, SpeciesRepository

REVISION = "f0aea0fcf63e"
PARENT = "b3e6d1f08a47"
INDEX = "idx_detections_hidden_species_time"


@pytest_asyncio.fixture
async def seeded_db():
    await init_db()
    async with get_db() as db:
        async with db.execute("SELECT tbl, idx, stat FROM sqlite_stat1") as cursor:
            statistics = await cursor.fetchall()
    try:
        async with get_db() as db:
            await db.execute("DELETE FROM detections")
            await db.executemany(
                """INSERT INTO detections (frigate_event, camera_name, detection_time, detection_index, score,
                   display_name, category_name, is_hidden) VALUES (?, 'birdcam', ?, 1, 0.9, ?, ?, ?)""",
                [
                    (f"ev-{i}", f"2034-03-{i % 28 + 1:02d} 10:00:{i % 60:02d}", name, name, int(i % 7 == 0))
                    for i, name in enumerate(["Robin", "Blue Tit", "Robin", "Wren", "Robin", "Blue Tit"] * 40)
                ],
            )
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


async def _plan(db) -> list[str]:
    async with db.execute("EXPLAIN QUERY PLAN " + MOST_DETECTED_LABELS_SQL) as cursor:
        return [str(row[3]) for row in await cursor.fetchall()]


@pytest.mark.asyncio
async def test_ranking_reads_only_the_covering_index_whatever_the_planner_statistics(seeded_db):
    async with get_db() as db:
        as_migrated = await _plan(db)
        await db.execute("DELETE FROM sqlite_stat1")
        await db.execute("ANALYZE sqlite_schema")
        without_statistics = await _plan(db)
        await db.execute("ANALYZE")
        analysed = await _plan(db)
        await db.commit()

    for plan in (as_migrated, without_statistics, analysed):
        assert plan[0] == f"SEARCH detections USING COVERING INDEX {INDEX} (is_hidden=?)", plan


@pytest.mark.asyncio
async def test_ranking_still_counts_visible_captures_most_seen_first(seeded_db):
    async with get_db() as db:
        labels = await SpeciesRepository(db).most_detected_labels()

    assert labels == ["Robin", "Blue Tit", "Wren"]


def _schema(db: sqlite3.Connection) -> list[tuple]:
    return db.execute("SELECT type, name, sql FROM sqlite_master ORDER BY type, name").fetchall()


def test_ranking_index_migration_upgrade_downgrade_reupgrade(tmp_path):
    backend = Path(__file__).resolve().parents[1]
    path = tmp_path / "ranking.db"
    env = {**os.environ, "DB_PATH": str(path)}

    def alembic(*args: str) -> None:
        subprocess.run([sys.executable, "-m", "alembic", *args], cwd=backend, env=env, check=True, capture_output=True)

    alembic("upgrade", PARENT)
    with sqlite3.connect(path) as db:
        db.execute(
            """INSERT INTO detections(detection_time,detection_index,score,display_name,category_name,
               frigate_event,camera_name,manual_tagged,is_hidden)
               VALUES ('2026-12-01 08:00:00',0,0.9,'Robin','Robin','kept','feeder',0,0)"""
        )
        before = _schema(db)

    alembic("upgrade", REVISION)
    with sqlite3.connect(path) as db:
        upgraded = _schema(db)
        assert ("index", INDEX) in [(kind, name) for kind, name, _sql in upgraded]

    # Running the upgrade itself again over an upgraded database changes nothing.
    alembic("stamp", PARENT)
    alembic("upgrade", REVISION)
    with sqlite3.connect(path) as db:
        assert _schema(db) == upgraded

    alembic("downgrade", PARENT)
    with sqlite3.connect(path) as db:
        assert _schema(db) == before
        assert db.execute("SELECT frigate_event FROM detections").fetchall() == [("kept",)]
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    alembic("upgrade", REVISION)
    with sqlite3.connect(path) as db:
        assert _schema(db) == upgraded
