"""Index the identities of heard birds by time.

The species filter asks every hour which species BirdNET-Go reported in the last year. The index on
``timestamp`` finds the calls, but the species, scientific name and hidden mark were then read from
each row, and a row also holds BirdNET-Go's whole message. On a feeder with 60,000 calls that read
126 MB to find 79 species. This index holds all four values, so the same answer comes from 3 MB.

The index on ``timestamp`` alone stays: it also gives calls of the same moment in the order they
arrived. ``IF NOT EXISTS`` keeps an upgrade idempotent. Downgrade drops only this index.

Revision ID: b2e6f9a4c8d1
Revises: a9b4c7d2e5f1
"""

from alembic import op

revision = "b2e6f9a4c8d1"
down_revision = "a9b4c7d2e5f1"
branch_labels = None
depends_on = None

INDEX = "idx_audio_detections_heard_species"


def upgrade() -> None:
    op.execute(
        f"CREATE INDEX IF NOT EXISTS {INDEX} ON audio_detections (timestamp, species_id, scientific_name, is_hidden)"
    )


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {INDEX}")
