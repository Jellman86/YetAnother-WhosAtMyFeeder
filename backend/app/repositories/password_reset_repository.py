"""Persistence helpers for single-use hashed owner password reset tokens."""

from __future__ import annotations

from datetime import datetime, timezone

import aiosqlite


def _utc_stamp(value: datetime) -> str:
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value.strftime("%Y-%m-%d %H:%M:%S")


class PasswordResetRepository:
    """Own SQLite reads and writes for hashed password reset tokens."""

    def __init__(self, db: aiosqlite.Connection) -> None:
        self.db = db

    async def create_token(
        self,
        *,
        token_hash: str,
        username: str,
        expires_at: datetime,
        requested_ip: str | None = None,
        now: datetime | None = None,
    ) -> None:
        """Replace any prior unused tokens and store a new hashed reset token."""
        current = _utc_stamp(now or datetime.now(timezone.utc))
        expiry = _utc_stamp(expires_at)
        await self.db.execute(
            "DELETE FROM password_reset_tokens WHERE used_at IS NULL OR expires_at <= ?",
            (current,),
        )
        await self.db.execute(
            """
            INSERT INTO password_reset_tokens (token_hash, username, expires_at, created_at, requested_ip)
            VALUES (?, ?, ?, ?, ?)
            """,
            (token_hash, username, expiry, current, requested_ip),
        )
        await self.db.commit()

    async def has_valid_token(
        self,
        *,
        token_hash: str,
        username: str,
        now: datetime | None = None,
    ) -> bool:
        """Return True if an unexpired, unused token hash exists for this username."""
        current = _utc_stamp(now or datetime.now(timezone.utc))
        cursor = await self.db.execute(
            """
            SELECT 1 FROM password_reset_tokens
            WHERE token_hash = ? AND username = ? AND used_at IS NULL AND expires_at > ?
            LIMIT 1
            """,
            (token_hash, username, current),
        )
        row = await cursor.fetchone()
        return row is not None

    async def consume_token(
        self,
        *,
        token_hash: str,
        username: str,
        now: datetime | None = None,
    ) -> bool:
        """Atomically mark a valid token as used and invalidate any other unused tokens."""
        current = _utc_stamp(now or datetime.now(timezone.utc))
        cursor = await self.db.execute(
            """
            UPDATE password_reset_tokens
            SET used_at = ?
            WHERE token_hash = ? AND username = ? AND used_at IS NULL AND expires_at > ?
            """,
            (current, token_hash, username, current),
        )
        consumed = cursor.rowcount == 1
        if consumed:
            await self.db.execute("DELETE FROM password_reset_tokens WHERE used_at IS NULL")
            await self.db.commit()
        return consumed

    async def invalidate_all_unused(self) -> int:
        """Delete all unconsumed password reset tokens."""
        cursor = await self.db.execute("DELETE FROM password_reset_tokens WHERE used_at IS NULL")
        await self.db.commit()
        return int(cursor.rowcount or 0)

    async def delete_expired(self, now: datetime | None = None) -> int:
        """Remove expired or previously consumed tokens."""
        current = _utc_stamp(now or datetime.now(timezone.utc))
        cursor = await self.db.execute(
            "DELETE FROM password_reset_tokens WHERE expires_at <= ? OR used_at IS NOT NULL",
            (current,),
        )
        await self.db.commit()
        return int(cursor.rowcount or 0)
