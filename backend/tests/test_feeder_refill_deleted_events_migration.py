"""The deleted refill event ids table is added beside the refills without touching them, and reverses cleanly."""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

BEFORE = "b3e6d1f08a47"
REVISION = "f7a3c2e9d184"
TABLE = "feeder_refill_deleted_events"


def test_deleted_refill_event_ids_table_is_additive_and_reversible(tmp_path):
    backend = Path(__file__).resolve().parents[1]
    database = tmp_path / "refills.db"
    environment = {**os.environ, "DB_PATH": str(database)}

    def migrate(target: str, direction: str = "upgrade") -> None:
        subprocess.run(
            [sys.executable, "-m", "alembic", direction, target],
            cwd=backend,
            env=environment,
            check=True,
            capture_output=True,
        )

    def tables(db: sqlite3.Connection) -> set[str]:
        return {
            row[0]
            for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*'")
        }

    migrate(BEFORE)
    with sqlite3.connect(database) as db:
        before_tables = tables(db)
        db.execute(
            "INSERT INTO feeder_refills (refilled_at, camera_name, source, source_event_id, created_at)"
            " VALUES ('2026-11-28 09:00:00', 'birdcam', 'mqtt', 'door-1', '2026-11-28 09:00:01')"
        )

    migrate(REVISION)
    with sqlite3.connect(database) as db:
        assert tables(db) == before_tables | {TABLE}
        db.execute(f"INSERT INTO {TABLE} (source_event_id, deleted_at) VALUES ('door-0', '2026-11-28 09:00:00')")
        try:
            db.execute(f"INSERT INTO {TABLE} (source_event_id, deleted_at) VALUES ('door-0', '2026-11-28 09:00:00')")
        except sqlite3.IntegrityError:
            pass
        else:
            raise AssertionError("an event id must be remembered once")

    migrate(BEFORE, "downgrade")
    with sqlite3.connect(database) as db:
        assert tables(db) == before_tables
        assert db.execute("SELECT source_event_id FROM feeder_refills").fetchall() == [("door-1",)]

    migrate(REVISION)
    migrate(REVISION)
    with sqlite3.connect(database) as db:
        assert tables(db) == before_tables | {TABLE}
