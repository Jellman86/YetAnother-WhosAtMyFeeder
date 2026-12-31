"""The visit-list covering index is additive, idempotent and reversible."""

import os
from pathlib import Path
import sqlite3
import subprocess
import sys

REVISION = "d9e1c4a7b2f6"
#: The revision that made the lists leave out captures held for review, and the one before it.
HELD_REVISION = "a9b4c7d2e5f1"
BEFORE_HELD = "f4a9c2e8b1d0"
PARENT = "e4b7c9d2a1f3"
INDEX = "idx_detections_visits_cover"
COLUMNS = (
    "is_hidden",
    "detection_time",
    "id",
    "camera_name",
    "frigate_event",
    "display_name",
    "category_name",
    "scientific_name",
    "common_name",
    "species_id",
    "taxa_id",
    "score",
    "manual_tagged",
    "audio_confirmed",
    "audio_species",
    "audio_score",
)
LIST_COLUMNS = ", ".join(COLUMNS)
VISIBLE_LIST = f"SELECT {LIST_COLUMNS} FROM detections WHERE is_hidden = ? ORDER BY detection_time DESC"
WINDOWED_LIST = (
    f"SELECT {LIST_COLUMNS} FROM detections WHERE is_hidden = ? AND detection_time > ? ORDER BY detection_time"
)


def _alembic(path: Path, *args: str) -> None:
    backend = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=backend,
        env={**os.environ, "DB_PATH": str(path)},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def _index_columns(db: sqlite3.Connection) -> list[str]:
    return [row[2] for row in db.execute(f"PRAGMA index_info('{INDEX}')")]


def _plan(db: sqlite3.Connection, sql: str, params: tuple) -> list[str]:
    return [str(row[3]) for row in db.execute("EXPLAIN QUERY PLAN " + sql, params)]


def _seed(db: sqlite3.Connection) -> None:
    db.executemany(
        """INSERT INTO detections (
               frigate_event, camera_name, detection_time, detection_index, score,
               display_name, category_name, scientific_name, common_name,
               species_id, taxa_id, manual_tagged, audio_confirmed, audio_species, audio_score, is_hidden
           ) VALUES (?, 'birdcam', ?, 1, 0.9, ?, ?, ?, ?, ?, ?, 0, 1, ?, 0.8, ?)""",
        [
            (
                f"ev-{i}",
                f"2026-06-{(i % 27) + 1:02d} 10:{i % 60:02d}:00",
                name,
                name,
                f"{name} scientific",
                name,
                i + 1,
                i + 1,
                name,
                int(i % 9 == 0),
            )
            for i, name in enumerate(["Robin", "Blue Tit", "Wren"] * 80)
        ],
    )
    db.commit()


def test_upgrade_downgrade_and_a_preexisting_index(tmp_path):
    path = tmp_path / "visits-cover.db"
    _alembic(path, "upgrade", PARENT)
    with sqlite3.connect(path) as db:
        db.execute(
            """INSERT INTO detections(detection_time,detection_index,score,display_name,category_name,
               frigate_event,camera_name,manual_tagged,is_hidden)
               VALUES ('2026-12-01 08:00:00',0,0.9,'Robin','Robin','kept','feeder',0,0)"""
        )
        db.commit()
        assert _index_columns(db) == []

    _alembic(path, "upgrade", REVISION)
    with sqlite3.connect(path) as db:
        assert _index_columns(db) == list(COLUMNS)
        assert db.execute("SELECT frigate_event FROM detections").fetchall() == [("kept",)]
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    _alembic(path, "downgrade", PARENT)
    with sqlite3.connect(path) as db:
        assert _index_columns(db) == []
        assert db.execute("SELECT frigate_event FROM detections").fetchall() == [("kept",)]
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    # A database that already has the index must upgrade without failing or duplicating it.
    with sqlite3.connect(path) as db:
        db.execute(f"CREATE INDEX {INDEX} ON detections ({LIST_COLUMNS})")
        db.commit()
    _alembic(path, "upgrade", REVISION)
    _alembic(path, "upgrade", REVISION)
    with sqlite3.connect(path) as db:
        names = db.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND name = ?", (INDEX,)).fetchall()
        assert names == [(INDEX,)]
        assert _index_columns(db) == list(COLUMNS)
        assert db.execute("SELECT frigate_event FROM detections").fetchall() == [("kept",)]


def test_visible_detection_lists_use_the_covering_index(tmp_path):
    path = tmp_path / "visits-plan.db"
    _alembic(path, "upgrade", REVISION)
    with sqlite3.connect(path) as db:
        _seed(db)
        as_migrated = _plan(db, VISIBLE_LIST, (0,))
        windowed = _plan(db, WINDOWED_LIST, (0, "2026-06-10 00:00:00"))
        db.execute("DELETE FROM sqlite_stat1")
        db.execute("ANALYZE sqlite_schema")
        without_statistics = _plan(db, VISIBLE_LIST, (0,))
        db.execute("ANALYZE")
        analysed = _plan(db, VISIBLE_LIST, (0,))

    expected = f"SEARCH detections USING COVERING INDEX {INDEX} (is_hidden=?)"
    for plan in (as_migrated, without_statistics, analysed):
        assert plan[0] == expected, plan
    assert windowed[0] == f"SEARCH detections USING COVERING INDEX {INDEX} (is_hidden=? AND detection_time>?)", windowed


def test_lists_that_leave_out_held_captures_still_read_only_the_index(tmp_path):
    path = tmp_path / "held-plan.db"
    _alembic(path, "upgrade", HELD_REVISION)
    lists = [
        sql.replace("is_hidden = ?", "is_hidden = ? AND held_for_review = 0") for sql in (VISIBLE_LIST, WINDOWED_LIST)
    ]
    with sqlite3.connect(path) as db:
        assert _index_columns(db) == [*COLUMNS, "held_for_review"]
        _seed(db)
        db.execute("ANALYZE")
        plans = _plan(db, lists[0], (0,)), _plan(db, lists[1], (0, "2026-06-10 00:00:00"))
    assert plans[0][0] == f"SEARCH detections USING COVERING INDEX {INDEX} (is_hidden=?)"
    assert plans[1][0] == f"SEARCH detections USING COVERING INDEX {INDEX} (is_hidden=? AND detection_time>?)"

    _alembic(path, "downgrade", BEFORE_HELD)
    with sqlite3.connect(path) as db:
        assert _index_columns(db) == list(COLUMNS)


def test_a_rerun_after_an_interruption_still_gathers_each_new_indexs_statistics(tmp_path):
    """Stopped between CREATE INDEX and ANALYZE, the rerun finds the index already there."""
    path = tmp_path / "interrupted.db"
    _alembic(path, "upgrade", HELD_REVISION)
    indexes = {INDEX, "idx_detections_visible_species_time", "idx_detections_held_for_review"}
    with sqlite3.connect(path) as db:
        _seed(db)
        db.execute("UPDATE detections SET held_for_review = 1 WHERE frigate_event = 'ev-1'")
        db.execute("UPDATE alembic_version SET version_num = ?", (BEFORE_HELD,))
        db.execute("DELETE FROM sqlite_stat1")
        db.commit()

    _alembic(path, "upgrade", HELD_REVISION)
    with sqlite3.connect(path) as db:
        assert {row[0] for row in db.execute("SELECT idx FROM sqlite_stat1 WHERE idx IS NOT NULL")} >= indexes


def test_the_schema_metadata_declares_the_same_covering_index():
    from app.db_schema import detections

    index = next(item for item in detections.indexes if item.name == INDEX)
    assert [column.name for column in index.columns] == [*COLUMNS, "held_for_review"]
