"""Cover visit and event lists from one index on detections.

The list queries filter visible rows and order them by detection time, then
return the camera, event, names, score and audio columns the page shows. None
of the existing indexes holds that set, so each row was read back from the
table. This index holds the filter, the order and those columns together.

``IF NOT EXISTS`` keeps an upgrade idempotent when the index was created
ahead of this revision. Downgrade drops only this index.

Revision ID: d9e1c4a7b2f6
Revises: e4b7c9d2a1f3
"""

from alembic import op

revision = "d9e1c4a7b2f6"
down_revision = "e4b7c9d2a1f3"
branch_labels = None
depends_on = None

INDEX = "idx_detections_visits_cover"
COLUMNS = (
    "is_hidden",
    "detection_time",
    "id",
    "camera_name",
    "frigate_event",
    "display_name",
    "category_name",
    "scientific_name",
    "common_name",
    "species_id",
    "taxa_id",
    "score",
    "manual_tagged",
    "audio_confirmed",
    "audio_species",
    "audio_score",
)


def upgrade() -> None:
    column_list = ", ".join(COLUMNS)
    op.execute(f"CREATE INDEX IF NOT EXISTS {INDEX} ON detections ({column_list})")
    # Give the planner this index's size without replacing the rest of the
    # database's statistics. Without that, a large history can keep using the
    # time index and looking up every row.
    op.execute(f"ANALYZE {INDEX}")


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {INDEX}")
