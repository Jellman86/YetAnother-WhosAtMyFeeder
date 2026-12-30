"""Classification feedback indexes support event withdrawal and per-source status/reset."""

import os
from pathlib import Path
import sqlite3
import subprocess
import sys

REVISION = "f2b4c6d8e0a1"
PARENT = "e7a1c3b9d2f4"
EVENT_SOURCE_INDEX = "idx_classification_feedback_event_source"
SOURCE_INDEX = "idx_classification_feedback_source"
EVENT_SOURCE_COLUMNS = ("frigate_event", "source")
SOURCE_COLUMNS = ("source", "camera_name", "model_id")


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


def _index_columns(db: sqlite3.Connection, index_name: str) -> list[str]:
    return [row[2] for row in db.execute(f"PRAGMA index_info('{index_name}')")]


def test_classification_feedback_indexes_upgrade_downgrade_and_idempotency(tmp_path):
    path = tmp_path / "feedback-indexes.db"
    _alembic(path, "upgrade", PARENT)

    with sqlite3.connect(path) as db:
        db.execute(
            """
            INSERT INTO classification_feedback (
                frigate_event, camera_name, model_id, predicted_label, corrected_label, predicted_score, source
            ) VALUES ('evt-1', 'feeder', 'model-a', 'Hairy Woodpecker', 'Downy Woodpecker', 0.72, 'video_consensus')
            """
        )
        db.commit()
        assert _index_columns(db, EVENT_SOURCE_INDEX) == []
        assert _index_columns(db, SOURCE_INDEX) == []

    _alembic(path, "upgrade", REVISION)
    with sqlite3.connect(path) as db:
        assert _index_columns(db, EVENT_SOURCE_INDEX) == list(EVENT_SOURCE_COLUMNS)
        assert _index_columns(db, SOURCE_INDEX) == list(SOURCE_COLUMNS)
        row = db.execute(
            "SELECT frigate_event, source FROM classification_feedback WHERE frigate_event = 'evt-1'"
        ).fetchone()
        assert row == ("evt-1", "video_consensus")
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    _alembic(path, "downgrade", PARENT)
    with sqlite3.connect(path) as db:
        assert _index_columns(db, EVENT_SOURCE_INDEX) == []
        assert _index_columns(db, SOURCE_INDEX) == []
        row = db.execute(
            "SELECT frigate_event, source FROM classification_feedback WHERE frigate_event = 'evt-1'"
        ).fetchone()
        assert row == ("evt-1", "video_consensus")
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    # Idempotent upgrade even if indexes already exist ahead of the revision.
    with sqlite3.connect(path) as db:
        db.execute(f"CREATE INDEX {EVENT_SOURCE_INDEX} ON classification_feedback ({', '.join(EVENT_SOURCE_COLUMNS)})")
        db.execute(f"CREATE INDEX {SOURCE_INDEX} ON classification_feedback ({', '.join(SOURCE_COLUMNS)})")
        db.commit()
    _alembic(path, "upgrade", REVISION)
    _alembic(path, "upgrade", REVISION)
    with sqlite3.connect(path) as db:
        assert _index_columns(db, EVENT_SOURCE_INDEX) == list(EVENT_SOURCE_COLUMNS)
        assert _index_columns(db, SOURCE_INDEX) == list(SOURCE_COLUMNS)


def test_classification_feedback_schema_metadata_declares_indexes():
    from app.db_schema import classification_feedback

    event_idx = next(item for item in classification_feedback.indexes if item.name == EVENT_SOURCE_INDEX)
    source_idx = next(item for item in classification_feedback.indexes if item.name == SOURCE_INDEX)
    assert [col.name for col in event_idx.columns] == list(EVENT_SOURCE_COLUMNS)
    assert [col.name for col in source_idx.columns] == list(SOURCE_COLUMNS)
