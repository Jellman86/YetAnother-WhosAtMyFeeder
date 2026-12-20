"""Add capture_diagnostic_traces table for per-capture diagnostic logs.

Stores bounded, sanitized pipeline trace steps for bird and Garden captures.
Additive table and indexes only; downgrade drops both indexes and the table.

Revision ID: e4b7c9d2a1f3
Revises: f8a1d3e5b7c2
"""

from alembic import op

revision = "e4b7c9d2a1f3"
down_revision = "f8a1d3e5b7c2"
branch_labels = None
depends_on = None

TABLE = "capture_diagnostic_traces"
LOOKUP_INDEX = "idx_capture_diagnostic_traces_lookup"
RECORDED_AT_INDEX = "idx_capture_diagnostic_traces_recorded_at"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {TABLE} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            capture_kind TEXT NOT NULL CHECK(capture_kind IN ('bird', 'garden')),
            capture_id TEXT NOT NULL,
            recorded_at TEXT NOT NULL,
            stage TEXT NOT NULL,
            status TEXT NOT NULL,
            title TEXT NOT NULL,
            summary TEXT,
            duration_ms REAL,
            data_json TEXT NOT NULL DEFAULT '{{}}'
        )
        """
    )
    op.execute(f"CREATE INDEX IF NOT EXISTS {LOOKUP_INDEX} ON {TABLE} (capture_kind, capture_id, recorded_at, id)")
    op.execute(f"CREATE INDEX IF NOT EXISTS {RECORDED_AT_INDEX} ON {TABLE} (recorded_at)")


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {RECORDED_AT_INDEX}")
    op.execute(f"DROP INDEX IF EXISTS {LOOKUP_INDEX}")
    op.execute(f"DROP TABLE IF EXISTS {TABLE}")
