"""Add password_reset_tokens table for single-use hashed password reset tokens.

Stores only the SHA-256 hex digest of each short-lived owner password reset
token so plaintext recovery tokens are never persisted to disk.

Revision ID: f4a9c2e8b1d0
Revises: f2b4c6d8e0a1
"""

from alembic import op

revision = "f4a9c2e8b1d0"
down_revision = "f2b4c6d8e0a1"
branch_labels = None
depends_on = None

TABLE = "password_reset_tokens"
EXPIRES_INDEX = "idx_password_reset_tokens_expires_at"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {TABLE} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            token_hash TEXT NOT NULL UNIQUE,
            username TEXT NOT NULL,
            session_version INTEGER NOT NULL DEFAULT 0,
            recovery_email_hash TEXT NOT NULL DEFAULT '',
            expires_at TIMESTAMP NOT NULL,
            used_at TIMESTAMP NULL,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            requested_ip TEXT NULL
        )
        """
    )
    op.execute(f"CREATE INDEX IF NOT EXISTS {EXPIRES_INDEX} ON {TABLE} (expires_at)")


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {EXPIRES_INDEX}")
    op.execute(f"DROP TABLE IF EXISTS {TABLE}")
