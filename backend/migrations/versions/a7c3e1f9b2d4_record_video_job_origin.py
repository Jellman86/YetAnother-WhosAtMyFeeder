"""Record who started each capture's video analysis job (#1213).

The durable video queue is the `video_classification_status` of each capture. After a
restart, or once the bounded memory queue had filled, nothing said whether a waiting job
came from automatic analysis of a new capture, an owner's "Analyse video" request or an
owner's batch run. All of it came back as background work, oldest first, and kept running
after automatic video analysis was turned off.

``video_classification_origin`` keeps that answer beside the status: ``auto``, ``manual``
or ``batch``. Additive and nullable. Existing rows stay NULL, which the application reads
as ``auto``, the conservative reading: automatic work is what the off switch and the
backlog age limit may settle, and an owner can still start any of it again by hand.
Downgrade removes the column alone.

Revision ID: a7c3e1f9b2d4
Revises: f0aea0fcf63e
"""

from alembic import op
import sqlalchemy as sa

revision = "a7c3e1f9b2d4"
down_revision = "f0aea0fcf63e"
branch_labels = None
depends_on = None

COLUMN = "video_classification_origin"


def _has_column() -> bool:
    return COLUMN in {row[1] for row in op.get_bind().execute(sa.text("PRAGMA table_info(detections)"))}


def upgrade() -> None:
    if _has_column():
        return
    # The values match VIDEO_JOB_ORIGINS in app/repositories/detection_repository.py.
    op.execute(
        f"ALTER TABLE detections ADD COLUMN {COLUMN} TEXT "
        f"CHECK ({COLUMN} IS NULL OR {COLUMN} IN ('auto', 'manual', 'batch'))"
    )


def downgrade() -> None:
    # Rebuilding detections would disrupt its evidence triggers and foreign keys.
    if _has_column():
        op.execute(f"ALTER TABLE detections DROP COLUMN {COLUMN}")
