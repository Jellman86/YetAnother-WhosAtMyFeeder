"""Index classification_feedback by event and source for withdrawal and per-source resets.

Automatic withdrawal when an owner edits a detection deletes rows by
``(frigate_event, source)``, and personalization status / scoped reset queries
aggregate or delete by ``(source, camera_name, model_id)``.

``IF NOT EXISTS`` and ``IF EXISTS`` keep upgrade and downgrade idempotent.

Revision ID: f2b4c6d8e0a1
Revises: e7a1c3b9d2f4
"""

from alembic import op

revision = "f2b4c6d8e0a1"
down_revision = "e7a1c3b9d2f4"
branch_labels = None
depends_on = None

EVENT_SOURCE_INDEX = "idx_classification_feedback_event_source"
SOURCE_INDEX = "idx_classification_feedback_source"


def upgrade() -> None:
    op.execute(f"CREATE INDEX IF NOT EXISTS {EVENT_SOURCE_INDEX} ON classification_feedback (frigate_event, source)")
    op.execute(f"CREATE INDEX IF NOT EXISTS {SOURCE_INDEX} ON classification_feedback (source, camera_name, model_id)")


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {SOURCE_INDEX}")
    op.execute(f"DROP INDEX IF EXISTS {EVENT_SOURCE_INDEX}")
