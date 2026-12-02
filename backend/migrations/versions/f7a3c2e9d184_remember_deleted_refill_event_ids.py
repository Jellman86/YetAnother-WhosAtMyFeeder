"""Remember the automation event ids of deleted feeder refills, so a retained MQTT message cannot bring one back.

A broker keeps the last retained message on the refill topic and delivers it again on every
reconnect and restart. Deleting a refill removed its row and the event ids folded into it, so the
next delivery recorded it again. The ids of a deleted refill are kept here instead, and a message
carrying one is refused. Only the newest few hundred are kept: the topic retains one message, so
the bound is generous and the table cannot grow without limit.

Additive; nothing in ``detections`` or ``feeder_refills`` changes. Downgrade drops the table, after
which a retained message for a deleted refill would record it again, as before.

Revision ID: f7a3c2e9d184
Revises: b3e6d1f08a47
"""

import sqlalchemy as sa
from alembic import op

revision = "f7a3c2e9d184"
down_revision = "b3e6d1f08a47"
branch_labels = None
depends_on = None

TABLE = "feeder_refill_deleted_events"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("source_event_id", sa.String(), nullable=False),
        sa.Column("deleted_at", sa.TIMESTAMP(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_event_id", name="uq_feeder_refill_deleted_events_source_event_id"),
        sqlite_autoincrement=True,
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_table(TABLE, if_exists=True)
