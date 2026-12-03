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

import aiosqlite
import pytest
import pytest_asyncio

from app.repositories.species_repository import MOST_DETECTED_LABELS_SQL, SpeciesRepository

REVISION = "f0aea0fcf63e"
PARENT = "b3e6d1f08a47"
REFILL_REVISION = "f7a3c2e9d184"
INDEX = "idx_detections_visible_species_time"


@pytest_asyncio.fixture
async def seeded_db(migrated_history_db):
    async with aiosqlite.connect(migrated_history_db) as db:
        await db.executemany(
            """INSERT INTO detections (frigate_event, camera_name, detection_time, detection_index, score,
               display_name, category_name, is_hidden) VALUES (?, 'birdcam', ?, 1, 0.9, ?, ?, ?)""",
            [
                (f"ev-{i}", f"2034-03-{i % 28 + 1:02d} 10:00:{i % 60:02d}", name, name, int(i % 7 == 0))
                for i, name in enumerate(["Robin", "Blue Tit", "Robin", "Wren", "Robin", "Blue Tit"] * 40)
            ],
        )
        await db.commit()
        yield db


async def _plan(db) -> list[str]:
    async with db.execute("EXPLAIN QUERY PLAN " + MOST_DETECTED_LABELS_SQL) as cursor:
        return [str(row[3]) for row in await cursor.fetchall()]


@pytest.mark.asyncio
async def test_ranking_reads_only_the_covering_index_whatever_the_planner_statistics(seeded_db):
    as_migrated = await _plan(seeded_db)
    await seeded_db.execute("DELETE FROM sqlite_stat1")
    await seeded_db.execute("ANALYZE sqlite_schema")
    without_statistics = await _plan(seeded_db)
    await seeded_db.execute("ANALYZE")
    analysed = await _plan(seeded_db)
    await seeded_db.commit()

    for plan in (as_migrated, without_statistics, analysed):
        assert plan[0] == f"SEARCH detections USING COVERING INDEX {INDEX} (is_hidden=?)", plan


@pytest.mark.asyncio
async def test_ranking_still_counts_visible_captures_most_seen_first(seeded_db):
    labels = await SpeciesRepository(seeded_db).most_detected_labels()

    assert labels == ["Robin", "Blue Tit", "Wren"]


@pytest.mark.asyncio
async def test_typed_search_keeps_its_index_after_adding_the_picker_ranking_index(seeded_db):
    statements: list[str] = []
    await seeded_db.set_trace_callback(statements.append)
    try:
        await SpeciesRepository(seeded_db).search_labels("Robin", "en")
    finally:
        await seeded_db.set_trace_callback(None)

    typed_search = next(sql for sql in statements if "FROM detections" in sql)
    async with seeded_db.execute("EXPLAIN QUERY PLAN " + typed_search) as cursor:
        plan = [str(row[3]) for row in await cursor.fetchall()]

    assert all(INDEX not in detail for detail in plan), plan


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
        db.execute("ANALYZE idx_detections_hidden")
        before_stats = db.execute("SELECT tbl, idx, stat FROM sqlite_stat1 ORDER BY idx").fetchall()

    alembic("upgrade", REVISION)
    with sqlite3.connect(path) as db:
        upgraded = _schema(db)
        assert ("index", INDEX) in [(kind, name) for kind, name, _sql in upgraded]
        upgraded_stats = db.execute("SELECT tbl, idx, stat FROM sqlite_stat1 ORDER BY idx").fetchall()
        assert upgraded_stats == sorted([*before_stats, ("detections", INDEX, "1 1 1 1")], key=lambda row: row[1])

    # Running the upgrade itself again over an upgraded database changes nothing.
    alembic("stamp", PARENT)
    alembic("upgrade", REVISION)
    with sqlite3.connect(path) as db:
        assert _schema(db) == upgraded
        assert db.execute("SELECT tbl, idx, stat FROM sqlite_stat1 ORDER BY idx").fetchall() == upgraded_stats

    alembic("downgrade", PARENT)
    with sqlite3.connect(path) as db:
        assert _schema(db) == before
        assert db.execute("SELECT tbl, idx, stat FROM sqlite_stat1 ORDER BY idx").fetchall() == before_stats
        assert db.execute("SELECT frigate_event FROM detections").fetchall() == [("kept",)]
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    alembic("upgrade", REVISION)
    with sqlite3.connect(path) as db:
        assert _schema(db) == upgraded


@pytest.mark.parametrize("starting_revision", [REVISION, REFILL_REVISION], ids=["species-ranking", "deleted-refills"])
def test_upgrade_from_either_parallel_revision_preserves_capture_and_refill_history(tmp_path, starting_revision):
    backend = Path(__file__).resolve().parents[1]
    path = tmp_path / "parallel-revisions.db"
    env = {**os.environ, "DB_PATH": str(path)}

    def alembic(*args: str) -> None:
        result = subprocess.run(
            [sys.executable, "-m", "alembic", *args], cwd=backend, env=env, capture_output=True, text=True
        )
        assert result.returncode == 0, result.stderr

    alembic("upgrade", starting_revision)
    with sqlite3.connect(path) as db:
        db.execute(
            """INSERT INTO detections(detection_time,detection_index,score,display_name,category_name,
               frigate_event,camera_name,manual_tagged,is_hidden)
               VALUES ('2026-12-01 08:00:00',0,0.9,'Robin','Robin','kept','feeder',0,0)"""
        )
        if starting_revision == REFILL_REVISION:
            db.execute(
                "INSERT INTO feeder_refill_deleted_events (source_event_id, deleted_at)"
                " VALUES ('door-0', '2026-12-01 08:00:00')"
            )

    alembic("upgrade", "head")
    with sqlite3.connect(path) as db:
        upgraded = _schema(db)
        assert ("index", INDEX) in [(kind, name) for kind, name, _sql in upgraded]

    alembic("downgrade", starting_revision)
    with sqlite3.connect(path) as db:
        assert {revision for (revision,) in db.execute("SELECT version_num FROM alembic_version")} == {
            REVISION,
            REFILL_REVISION,
        }
        assert _schema(db) == upgraded
    alembic("upgrade", "head")
    alembic("upgrade", "head")
    with sqlite3.connect(path) as db:
        assert _schema(db) == upgraded
        assert db.execute("SELECT frigate_event FROM detections").fetchall() == [("kept",)]
        deleted_events = [] if starting_revision == REVISION else [("door-0",)]
        assert db.execute("SELECT source_event_id FROM feeder_refill_deleted_events").fetchall() == deleted_events
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
