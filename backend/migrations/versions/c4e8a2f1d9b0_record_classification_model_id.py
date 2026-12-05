"""Record which model produced a capture's primary species name (#1216).

`detections.model_artifact_id` and `detections.model_output_index` already record
the catalogue artifact and output index for registered models, but custom or
unregistered models (or runs while the catalogue is unavailable) leave
`model_artifact_id` empty. Storing `classification_model_id` beside them preserves
model provenance in both cases while existing rows keep NULL and resolve their
model id from `model_artifact_id` through the species catalogue.

Additive and nullable. Downgrade removes the column alone.

Revision ID: c4e8a2f1d9b0
Revises: a7c3e1f9b2d4
"""

from alembic import op
import sqlalchemy as sa

revision = "c4e8a2f1d9b0"
down_revision = "a7c3e1f9b2d4"
branch_labels = None
depends_on = None

COLUMN = "classification_model_id"


def _has_column() -> bool:
    return COLUMN in {row[1] for row in op.get_bind().execute(sa.text("PRAGMA table_info(detections)"))}


def upgrade() -> None:
    if _has_column():
        return
    op.execute(f"ALTER TABLE detections ADD COLUMN {COLUMN} TEXT")


def downgrade() -> None:
    # Rebuilding detections would disrupt its evidence triggers and foreign keys.
    if _has_column():
        op.execute(f"ALTER TABLE detections DROP COLUMN {COLUMN}")
