"""Rank the species picker's "Seen at this feeder" from one index (#1188).

Opening the species picker ranks every species recorded on a visible capture, most captures first.
With only the hidden-flag index, SQLite read each visible capture's row for its name and time: 100
to 180 ms on 200,000 captures. An index on (is_hidden, display_name, detection_time) holds all
three, so the ranking reads the index alone, about 30 ms on the same history.

An index only: no column, constraint or row changes, so both directions are safe to re-run.

Revision ID: f0aea0fcf63e
Revises: b3e6d1f08a47
"""

from alembic import op

revision = "f0aea0fcf63e"
down_revision = "b3e6d1f08a47"
branch_labels = None
depends_on = None

INDEX = "idx_detections_hidden_species_time"


def upgrade() -> None:
    op.execute(f"CREATE INDEX IF NOT EXISTS {INDEX} ON detections (is_hidden, display_name, detection_time)")


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {INDEX}")
