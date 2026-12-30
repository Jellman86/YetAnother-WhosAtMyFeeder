"""Persistence helpers for single-use hashed owner password reset tokens."""

from __future__ import annotations

from datetime import datetime, timezone

import aiosqlite


def _utc_stamp(value: datetime) -> str:
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value.strftime("%Y-%m-%d %H:%M:%S")


def _parse_utc_stamp(raw: str) -> datetime:
    return datetime.strptime(raw, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)


class PasswordResetRepository:
    """Own SQLite reads and writes for hashed password reset tokens."""

    def __init__(self, db: aiosqlite.Connection) -> None:
        self.db = db

    async def latest_unused_created_at(
        self,
        *,
        username: str,
        session_version: int,
        recovery_email_hash: str,
        now: datetime | None = None,
    ) -> datetime | None:
        """Return creation time of the newest unexpired, unused token for this owner and recovery email."""
        current = _utc_stamp(now or datetime.now(timezone.utc))
        cursor = await self.db.execute(
            """
            SELECT created_at FROM password_reset_tokens
            WHERE username = ?
              AND session_version = ?
              AND recovery_email_hash = ?
              AND used_at IS NULL
              AND expires_at > ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (username, session_version, recovery_email_hash, current),
        )
        row = await cursor.fetchone()
        if not row or not row[0]:
            return None
        return _parse_utc_stamp(str(row[0]))

    async def create_token(
        self,
        *,
        token_hash: str,
        username: str,
        session_version: int,
        recovery_email_hash: str,
        expires_at: datetime,
        requested_ip: str | None = None,
        now: datetime | None = None,
    ) -> None:
        """Prune expired rows and store a new hashed reset token without wiping live delivered tokens."""
        current = _utc_stamp(now or datetime.now(timezone.utc))
        expiry = _utc_stamp(expires_at)
        await self.db.execute(
            "DELETE FROM password_reset_tokens WHERE expires_at <= ?",
            (current,),
        )
        await self.db.execute(
            """
            INSERT INTO password_reset_tokens (
                token_hash, username, session_version, recovery_email_hash,
                expires_at, created_at, requested_ip
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (token_hash, username, session_version, recovery_email_hash, expiry, current, requested_ip),
        )
        await self.db.commit()

    async def has_valid_token(
        self,
        *,
        token_hash: str,
        username: str,
        session_version: int,
        recovery_email_hash: str,
        now: datetime | None = None,
    ) -> bool:
        """Return True if an unexpired, unused token hash exists for this owner, version, and recovery email."""
        current = _utc_stamp(now or datetime.now(timezone.utc))
        cursor = await self.db.execute(
            """
            SELECT 1 FROM password_reset_tokens
            WHERE token_hash = ?
              AND username = ?
              AND session_version = ?
              AND recovery_email_hash = ?
              AND used_at IS NULL
              AND expires_at > ?
            LIMIT 1
            """,
            (token_hash, username, session_version, recovery_email_hash, current),
        )
        row = await cursor.fetchone()
        return row is not None

    async def consume_token(
        self,
        *,
        token_hash: str,
        username: str,
        session_version: int,
        recovery_email_hash: str,
        now: datetime | None = None,
    ) -> bool:
        """Atomically mark a valid token as used and invalidate any other unused tokens."""
        current = _utc_stamp(now or datetime.now(timezone.utc))
        cursor = await self.db.execute(
            """
            UPDATE password_reset_tokens
            SET used_at = ?
            WHERE token_hash = ?
              AND username = ?
              AND session_version = ?
              AND recovery_email_hash = ?
              AND used_at IS NULL
              AND expires_at > ?
            """,
            (current, token_hash, username, session_version, recovery_email_hash, current),
        )
        consumed = cursor.rowcount == 1
        if consumed:
            await self.db.execute("DELETE FROM password_reset_tokens WHERE used_at IS NULL")
            await self.db.commit()
        return consumed

    async def delete_by_token_hash(self, token_hash: str) -> int:
        """Delete only a specific unconsumed token hash without touching newer tokens."""
        cursor = await self.db.execute(
            "DELETE FROM password_reset_tokens WHERE token_hash = ? AND used_at IS NULL",
            (token_hash,),
        )
        await self.db.commit()
        return int(cursor.rowcount or 0)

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
