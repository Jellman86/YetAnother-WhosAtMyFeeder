"""The review deferral arrives and leaves without touching detection history (#1183)."""

import os
from pathlib import Path
import sqlite3
import subprocess
import sys

REVISION = "b3e6d1f08a47"
PARENT = "8c4c2e710ac3"


def _schema(db: sqlite3.Connection) -> list[tuple]:
    return db.execute("SELECT type, name, sql FROM sqlite_master ORDER BY type, name").fetchall()


def _rows(db: sqlite3.Connection) -> list[tuple]:
    return db.execute(
        "SELECT frigate_event, display_name, manual_tagged, is_hidden FROM detections ORDER BY frigate_event"
    ).fetchall()


def test_review_deferral_migration_upgrade_downgrade_reupgrade(tmp_path):
    backend = Path(__file__).resolve().parents[1]
    path = tmp_path / "deferral.db"
    env = {**os.environ, "DB_PATH": str(path)}

    def alembic(*args: str) -> None:
        subprocess.run([sys.executable, "-m", "alembic", *args], cwd=backend, env=env, check=True, capture_output=True)

    alembic("upgrade", PARENT)
    with sqlite3.connect(path) as db:
        for event in ("waiting", "decided", "hidden"):
            db.execute(
                """INSERT INTO detections(detection_time,detection_index,score,display_name,category_name,
                   frigate_event,camera_name,manual_tagged,is_hidden)
                   VALUES ('2026-12-01 08:00:00',0,0.2,'Unknown Bird','Unknown Bird',?,'feeder',0,0)""",
                (event,),
            )
        before_schema, before_rows = _schema(db), _rows(db)

    alembic("upgrade", REVISION)
    with sqlite3.connect(path) as db:
        upgraded = _schema(db)
        # Nothing was skipped before this column existed.
        assert db.execute("SELECT review_deferred_at FROM detections").fetchall() == [(None,)] * 3
        assert db.execute("SELECT last_deferred_at FROM review_deferral_clock").fetchall() == []
        db.execute("INSERT INTO review_deferral_clock VALUES (1, '2026-12-01 09:00:00.000000')")
        db.execute("UPDATE detections SET review_deferred_at = '2026-12-01 09:00:00.000000'")
        db.execute("UPDATE detections SET manual_tagged = 1 WHERE frigate_event = 'decided'")
        db.execute("UPDATE detections SET is_hidden = 1 WHERE frigate_event = 'hidden'")
        # Any decision or hide clears the mark in the same statement, whichever path wrote it.
        assert db.execute(
            "SELECT frigate_event, review_deferred_at FROM detections ORDER BY frigate_event"
        ).fetchall() == [("decided", None), ("hidden", None), ("waiting", "2026-12-01 09:00:00.000000")]
        # Putting a decision back with its earlier mark (Undo) keeps the mark.
        db.execute(
            "UPDATE detections SET manual_tagged = 0, review_deferred_at = '2026-12-01 09:00:00.000000' "
            "WHERE frigate_event = 'decided'"
        )
        assert db.execute("SELECT review_deferred_at FROM detections WHERE frigate_event = 'decided'").fetchone() == (
            "2026-12-01 09:00:00.000000",
        )

    # Running the upgrade itself again over an upgraded database changes nothing.
    alembic("stamp", PARENT)
    alembic("upgrade", REVISION)
    with sqlite3.connect(path) as db:
        assert _schema(db) == upgraded
        assert db.execute("SELECT last_deferred_at FROM review_deferral_clock").fetchone() == (
            "2026-12-01 09:00:00.000000",
        )

    alembic("downgrade", PARENT)
    with sqlite3.connect(path) as db:
        assert _schema(db) == before_schema
        assert [row[0] for row in _rows(db)] == [row[0] for row in before_rows]
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    alembic("upgrade", REVISION)
    with sqlite3.connect(path) as db:
        assert _schema(db) == upgraded
        assert db.execute("SELECT review_deferred_at FROM detections").fetchall() == [(None,)] * 3
        assert db.execute("SELECT last_deferred_at FROM review_deferral_clock").fetchall() == []
        db.execute("PRAGMA foreign_keys=ON")
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
