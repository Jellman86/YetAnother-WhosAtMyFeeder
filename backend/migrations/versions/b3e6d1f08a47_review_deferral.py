"""Remember when the owner skipped a capture in Needs your call (#1183).

``review_deferred_at`` is set by Skip for now and read by the review queue, which lists the
captures nobody has put off first and the skipped ones after them, in the order they were
skipped. A capture that is decided or hidden no longer waits, so the trigger clears its mark
in the same statement whichever path wrote the decision; deleting the row removes it with it.

Additive and nullable. Existing rows stay NULL: nothing was skipped before this column existed.
The clock keeps skip times in write order even when the wall clock repeats or runs backward.
Downgrade removes the trigger, clock and column.

Revision ID: b3e6d1f08a47
Revises: 8c4c2e710ac3
"""

from alembic import op
import sqlalchemy as sa

revision = "b3e6d1f08a47"
down_revision = "8c4c2e710ac3"
branch_labels = None
depends_on = None

COLUMN = "review_deferred_at"
TRIGGER = "clear_review_deferral_when_decided"


def _has_column() -> bool:
    return COLUMN in {row[1] for row in op.get_bind().execute(sa.text("PRAGMA table_info(detections)"))}


def upgrade() -> None:
    if not _has_column():
        op.execute(f"ALTER TABLE detections ADD COLUMN {COLUMN} TEXT")
    op.execute("""
        CREATE TABLE IF NOT EXISTS review_deferral_clock (
            singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
            last_deferred_at TEXT NOT NULL
        )
    """)
    op.execute(f"""
        CREATE TRIGGER IF NOT EXISTS {TRIGGER}
        AFTER UPDATE OF manual_tagged, is_hidden ON detections
        WHEN NEW.{COLUMN} IS NOT NULL
         AND (COALESCE(NEW.manual_tagged, 0) = 1 OR COALESCE(NEW.is_hidden, 0) = 1)
        BEGIN
            UPDATE detections SET {COLUMN} = NULL WHERE id = NEW.id;
        END
    """)


def downgrade() -> None:
    op.execute(f"DROP TRIGGER IF EXISTS {TRIGGER}")
    op.execute("DROP TABLE IF EXISTS review_deferral_clock")
    # Rebuilding detections would disrupt its evidence triggers and foreign keys.
    if _has_column():
        op.execute(f"ALTER TABLE detections DROP COLUMN {COLUMN}")
