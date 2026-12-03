"""Rank the species picker's "Seen at this feeder" from one index (#1188).

Opening the species picker ranks every species recorded on a visible capture, most captures first.
With only the hidden-flag index, SQLite read each visible capture's row for its name and time: 100
to 180 ms on 200,000 captures. An index on (is_hidden, display_name, detection_time) holds all
three, so the ranking reads the index alone, about 30 ms on the same history.

The partial predicate mirrors the ranking so SQLite cannot choose this index for
unrelated reads of visible captures. Analysing just the new index supplies the
planner with its size without replacing the rest of the database's statistics.
No columns, constraints or rows change.

Revision ID: f0aea0fcf63e
Revises: f7a3c2e9d184
"""

from alembic import op

revision = "f0aea0fcf63e"
down_revision = "f7a3c2e9d184"
branch_labels = None
depends_on = None

INDEX = "idx_detections_visible_species_time"


def upgrade() -> None:
    op.execute(
        f"CREATE INDEX IF NOT EXISTS {INDEX} "
        "ON detections (is_hidden, display_name, detection_time) "
        "WHERE is_hidden = 0 AND TRIM(COALESCE(display_name, '')) != ''"
    )
    op.execute(f"ANALYZE {INDEX}")


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {INDEX}")
