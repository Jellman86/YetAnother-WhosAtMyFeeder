"""The video job origin column is additive, constrained and reversible (#1213)."""

import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

REVISION = "a7c3e1f9b2d4"
PARENT = "f0aea0fcf63e"
COLUMN = "video_classification_origin"


def _columns(db: sqlite3.Connection) -> set[str]:
    return {row[1] for row in db.execute("PRAGMA table_info(detections)")}


def test_origin_column_round_trips_without_touching_captures(tmp_path):
    backend = Path(__file__).resolve().parents[1]
    path = tmp_path / "origin.db"
    env = {**os.environ, "DB_PATH": str(path)}

    def alembic(*args: str) -> None:
        result = subprocess.run(
            [sys.executable, "-m", "alembic", *args], cwd=backend, env=env, capture_output=True, text=True
        )
        assert result.returncode == 0, result.stderr

    alembic("upgrade", PARENT)
    with sqlite3.connect(path) as db:
        db.execute(
            """INSERT INTO detections(detection_time,detection_index,score,display_name,category_name,
               frigate_event,camera_name,video_classification_status)
               VALUES ('2026-12-01 08:00:00',0,0.9,'Robin','Robin','waiting','feeder','pending')"""
        )

    alembic("upgrade", REVISION)
    with sqlite3.connect(path) as db:
        assert COLUMN in _columns(db)
        # An existing row has no marker; the application reads that as automatic.
        assert db.execute(f"SELECT {COLUMN}, video_classification_status FROM detections").fetchall() == [
            (None, "pending")
        ]
        for origin in ("auto", "manual", "batch"):
            db.execute(f"UPDATE detections SET {COLUMN} = ?", (origin,))
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(f"UPDATE detections SET {COLUMN} = 'someone'")

    alembic("downgrade", PARENT)
    with sqlite3.connect(path) as db:
        assert COLUMN not in _columns(db)
        assert db.execute("SELECT frigate_event, video_classification_status FROM detections").fetchall() == [
            ("waiting", "pending")
        ]

    alembic("upgrade", REVISION)
    alembic("upgrade", REVISION)
    with sqlite3.connect(path) as db:
        assert COLUMN in _columns(db)
        assert db.execute("SELECT count(*) FROM detections").fetchone() == (1,)
