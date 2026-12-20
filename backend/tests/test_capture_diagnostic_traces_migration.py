"""Migration test for capture_diagnostic_traces table and indexes."""

import importlib
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
import sqlalchemy as sa


def test_capture_diagnostic_traces_migration_upgrade_idempotency_and_downgrade(tmp_path: Path):
    backend = Path(__file__).resolve().parents[1]
    db_path = tmp_path / "traces.db"
    env = {**os.environ, "DB_PATH": str(db_path)}

    def migrate(target: str, direction: str = "upgrade") -> None:
        subprocess.run(
            [sys.executable, "-m", "alembic", direction, target],
            cwd=backend,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )

    migrate("f8a1d3e5b7c2")
    with sqlite3.connect(db_path) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "capture_diagnostic_traces" not in tables

    migrate("e4b7c9d2a1f3")
    with sqlite3.connect(db_path) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(capture_diagnostic_traces)")}
        assert columns == {
            "id",
            "capture_kind",
            "capture_id",
            "recorded_at",
            "stage",
            "status",
            "title",
            "summary",
            "duration_ms",
            "data_json",
        }
        indexes = {
            row[0]
            for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='capture_diagnostic_traces'"
            )
        }
        assert "idx_capture_diagnostic_traces_lookup" in indexes
        assert "idx_capture_diagnostic_traces_recorded_at" in indexes

        # CHECK constraint rejects unknown capture_kind values.
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                """
                INSERT INTO capture_diagnostic_traces
                    (capture_kind, capture_id, recorded_at, stage, status, title)
                VALUES ('invalid', 'evt-1', '2026-12-20T00:00:00Z', 'trigger', 'ok', 'Test')
                """
            )

        db.execute(
            """
            INSERT INTO capture_diagnostic_traces
                (capture_kind, capture_id, recorded_at, stage, status, title, summary, duration_ms, data_json)
            VALUES ('bird', 'evt-1', '2026-12-20T00:00:00Z', 'classification', 'ok', 'Classified', 'Robin', 12.5, '{}')
            """
        )
        db.commit()

    migration = importlib.import_module("migrations.versions.e4b7c9d2a1f3_add_capture_diagnostic_traces")
    engine = sa.create_engine(f"sqlite:///{db_path}")
    try:
        # Re-running upgrade is an idempotent no-op and preserves existing rows.
        with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            migration.upgrade()
        with sqlite3.connect(db_path) as db:
            assert db.execute("SELECT COUNT(*) FROM capture_diagnostic_traces").fetchone() == (1,)

        # Downgrade drops both indexes and table cleanly and is idempotent.
        migrate("f8a1d3e5b7c2", "downgrade")
        with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
            migration.downgrade()
        with sqlite3.connect(db_path) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            indexes = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='index'")}
            assert "capture_diagnostic_traces" not in tables
            assert "idx_capture_diagnostic_traces_lookup" not in indexes
            assert "idx_capture_diagnostic_traces_recorded_at" not in indexes
            assert db.execute("PRAGMA quick_check").fetchone() == ("ok",)

        # Re-upgrade succeeds cleanly.
        migrate("e4b7c9d2a1f3")
        with sqlite3.connect(db_path) as db:
            assert db.execute("SELECT COUNT(*) FROM capture_diagnostic_traces").fetchone() == (0,)
            assert db.execute("PRAGMA quick_check").fetchone() == ("ok",)
    finally:
        engine.dispose()
