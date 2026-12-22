"""Lookups of a heard species' scientific name read one index, not the audio history."""

import os
from pathlib import Path
import sqlite3
import subprocess
import sys

REVISION = "e7a1c3b9d2f4"
PARENT = "d9e1c4a7b2f6"
INDEX = "idx_audio_detections_species"
COLUMNS = ("species", "scientific_name")
LOOKUP = "SELECT scientific_name FROM audio_detections WHERE species = ? AND scientific_name IS NOT NULL LIMIT 1"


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


def _plan(db: sqlite3.Connection) -> list[str]:
    return [str(row[3]) for row in db.execute("EXPLAIN QUERY PLAN " + LOOKUP, ("European Robin",))]


def test_species_index_upgrade_downgrade_and_a_preexisting_index(tmp_path):
    path = tmp_path / "audio-species.db"
    _alembic(path, "upgrade", PARENT)
    with sqlite3.connect(path) as db:
        db.execute(
            """INSERT INTO audio_detections (timestamp, species, confidence, scientific_name)
               VALUES ('2026-06-01 10:00:00', 'European Robin', 0.8, 'Erithacus rubecula')"""
        )
        db.commit()
        assert _index_columns(db) == []

    _alembic(path, "upgrade", REVISION)
    with sqlite3.connect(path) as db:
        assert _index_columns(db) == list(COLUMNS)
        assert db.execute(LOOKUP, ("European Robin",)).fetchone() == ("Erithacus rubecula",)
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    _alembic(path, "downgrade", PARENT)
    with sqlite3.connect(path) as db:
        assert _index_columns(db) == []
        assert db.execute(LOOKUP, ("European Robin",)).fetchone() == ("Erithacus rubecula",)
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    with sqlite3.connect(path) as db:
        db.execute(f"CREATE INDEX {INDEX} ON audio_detections ({', '.join(COLUMNS)})")
        db.commit()
    _alembic(path, "upgrade", REVISION)
    _alembic(path, "upgrade", REVISION)
    with sqlite3.connect(path) as db:
        names = db.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND name = ?", (INDEX,)).fetchall()
        assert names == [(INDEX,)]
        assert _index_columns(db) == list(COLUMNS)


def test_species_scientific_name_lookup_uses_the_covering_index(tmp_path):
    path = tmp_path / "audio-plan.db"
    _alembic(path, "upgrade", REVISION)
    with sqlite3.connect(path) as db:
        db.executemany(
            """INSERT INTO audio_detections (timestamp, species, confidence, scientific_name)
               VALUES ('2026-06-01 10:00:00', ?, 0.8, ?)""",
            [("European Robin", "Erithacus rubecula"), ("European Robin", None), ("Wren", "Troglodytes troglodytes")]
            * 40,
        )
        db.commit()
        as_migrated = _plan(db)
        db.execute("DELETE FROM sqlite_stat1")
        db.execute("ANALYZE sqlite_schema")
        without_statistics = _plan(db)
        db.execute("ANALYZE")
        analysed = _plan(db)

    # IS NOT NULL on the second indexed column is planned as scientific_name>?.
    expected = f"SEARCH audio_detections USING COVERING INDEX {INDEX} (species=? AND scientific_name>?)"
    for plan in (as_migrated, without_statistics, analysed):
        assert plan[0] == expected, plan


def test_the_schema_metadata_declares_the_same_species_index():
    from app.db_schema import audio_detections

    index = next(item for item in audio_detections.indexes if item.name == INDEX)
    assert [column.name for column in index.columns] == list(COLUMNS)
