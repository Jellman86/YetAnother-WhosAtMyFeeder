"""Index audio_detections by species and scientific name.

A visit or audio summary asks
``SELECT scientific_name FROM audio_detections WHERE species = ? AND scientific_name IS NOT NULL LIMIT 1``.
Without an index on ``species`` that reads the whole audio history. This index
holds the species and the scientific name, so the lookup is answered from the
index alone.

``IF NOT EXISTS`` keeps an upgrade idempotent when the index was created ahead
of this revision. Downgrade drops only this index.

Revision ID: e7a1c3b9d2f4
Revises: d9e1c4a7b2f6
"""

from alembic import op

revision = "e7a1c3b9d2f4"
down_revision = "d9e1c4a7b2f6"
branch_labels = None
depends_on = None

INDEX = "idx_audio_detections_species"


def upgrade() -> None:
    op.execute(f"CREATE INDEX IF NOT EXISTS {INDEX} ON audio_detections (species, scientific_name)")
    # Record this table's size for the planner without replacing every other
    # statistic. A large audio history otherwise keeps scanning the table.
    op.execute("ANALYZE audio_detections")


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {INDEX}")
