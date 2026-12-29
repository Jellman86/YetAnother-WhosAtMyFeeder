"""Index audio_detections by lower(scientific_name) and timestamp for override lookups (#1326).

Reading the pre-override name of a bird that was never heard queries
``audio_detections WHERE LOWER(scientific_name) = LOWER(?) ORDER BY timestamp DESC LIMIT 1``.
Without an expression index on ``LOWER(scientific_name)``, SQLite scans the entire
``audio_detections`` table on every rename editor open or save for camera-only or
Notable-nearby birds.

Additive index only. Downgrade drops the index.

Revision ID: f8a1d3e5b7c2
Revises: c4e8a2f1d9b0
"""

from alembic import op

revision = "f8a1d3e5b7c2"
down_revision = "c4e8a2f1d9b0"
branch_labels = None
depends_on = None

INDEX = "idx_audio_detections_lower_scientific"


def upgrade() -> None:
    op.execute(f"CREATE INDEX IF NOT EXISTS {INDEX} ON audio_detections (LOWER(scientific_name), timestamp DESC)")


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {INDEX}")
