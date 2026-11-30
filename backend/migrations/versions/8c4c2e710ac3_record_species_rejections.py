"""Preserve the primary identification an owner rejected.

Revision ID: 8c4c2e710ac3
Revises: e8c3a51f9d24
"""

from alembic import op

revision = "8c4c2e710ac3"
down_revision = "e8c3a51f9d24"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS detection_species_rejections (
            id INTEGER PRIMARY KEY,
            detection_id INTEGER NOT NULL REFERENCES detections(id) ON DELETE CASCADE,
            rejected_at TEXT NOT NULL,
            classification_json TEXT NOT NULL CHECK (json_valid(classification_json))
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_detection_species_rejections_detection
        ON detection_species_rejections (detection_id, id)
    """)
    op.execute("""
        CREATE TRIGGER IF NOT EXISTS delete_detection_species_rejections
        AFTER DELETE ON detections BEGIN
            DELETE FROM detection_species_rejections WHERE detection_id = OLD.id;
        END
    """)


def downgrade() -> None:
    # Earlier versions cannot represent rejection history. Preserve the captures
    # and their current identities, including corrections made after rejection.
    op.execute("DROP TRIGGER IF EXISTS delete_detection_species_rejections")
    op.execute("DROP TABLE IF EXISTS detection_species_rejections")
