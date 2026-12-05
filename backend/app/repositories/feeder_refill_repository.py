"""Storage for feeder refills (#946). Times are naive UTC strings, so they sort and compare as text."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime

import aiosqlite

from app.models.feeder_refill import NewRefill, RefillSource, StoredRefill
from app.utils.api_datetime import parse_storage_datetime, serialize_storage_datetime, utc_naive_now

_COLUMNS = "id, refilled_at, camera_name, source, note, source_event_id, created_at"
# Deleted refills' event ids kept so a retained MQTT message cannot record one again. A topic retains
# one message, so a few hundred covers any realistic history while bounding the table.
DELETED_EVENT_IDS_KEPT = 500


def _from_row(row: aiosqlite.Row | tuple) -> StoredRefill:
    source: RefillSource = row[3]
    return StoredRefill(
        id=int(row[0]),
        refilled_at=parse_storage_datetime(row[1]),
        camera_name=row[2],
        source=source,
        note=row[4],
        source_event_id=row[5],
        created_at=parse_storage_datetime(row[6]),
    )


class FeederRefillRepository:
    def __init__(self, db: aiosqlite.Connection) -> None:
        self.db = db

    @asynccontextmanager
    async def write_transaction(self) -> AsyncIterator[None]:
        """Hold the database's write lock from the first read, so what was read still holds at commit."""
        if self.db.in_transaction:
            raise RuntimeError("A refill write requires an idle connection")
        try:
            async with self.db.execute("BEGIN IMMEDIATE"):
                pass
            yield
            await self.db.commit()
        except BaseException:
            await self.db.rollback()
            raise

    async def get(self, refill_id: int) -> StoredRefill | None:
        async with self.db.execute(f"SELECT {_COLUMNS} FROM feeder_refills WHERE id = ?", (refill_id,)) as cursor:
            row = await cursor.fetchone()
        return _from_row(row) if row else None

    async def by_source_event_id(self, source_event_id: str) -> StoredRefill | None:
        async with self.db.execute(
            f"SELECT {_COLUMNS} FROM feeder_refills WHERE id = COALESCE("
            "(SELECT id FROM feeder_refills WHERE source_event_id = ?), "
            "(SELECT refill_id FROM feeder_refill_event_aliases WHERE source_event_id = ?))",
            (source_event_id, source_event_id),
        ) as cursor:
            row = await cursor.fetchone()
        return _from_row(row) if row else None

    async def remember_source_event(self, source_event_id: str, refill_id: int) -> None:
        """Tie a cooldown-suppressed event to the refill it repeated for future retries."""
        async with self.db.execute(
            "INSERT INTO feeder_refill_event_aliases (source_event_id, refill_id) VALUES (?, ?)",
            (source_event_id, refill_id),
        ):
            pass

    async def count_source_events(self, refill_id: int) -> int:
        """How many folded automation event ids one refill keeps."""
        async with self.db.execute(
            "SELECT COUNT(*) FROM feeder_refill_event_aliases WHERE refill_id = ?", (refill_id,)
        ) as cursor:
            row = await cursor.fetchone()
        return int(row[0]) if row else 0

    async def count_created_since(self, source: RefillSource, since: datetime) -> int:
        """How many refills from one source were stored at or after a time."""
        async with self.db.execute(
            "SELECT COUNT(*) FROM feeder_refills WHERE source = ? AND created_at >= ?",
            (source, serialize_storage_datetime(since)),
        ) as cursor:
            row = await cursor.fetchone()
        return int(row[0]) if row else 0

    async def near(self, camera_name: str | None, start: datetime, end: datetime) -> list[StoredRefill]:
        """Refills of one camera, or of no camera, between two times inclusive."""
        async with self.db.execute(
            f"SELECT {_COLUMNS} FROM feeder_refills WHERE camera_name IS ? AND refilled_at BETWEEN ? AND ?"
            " ORDER BY refilled_at, id LIMIT 50",
            (camera_name, serialize_storage_datetime(start), serialize_storage_datetime(end)),
        ) as cursor:
            rows = await cursor.fetchall()
        return [_from_row(row) for row in rows]

    async def insert(self, refill: NewRefill, *, created_at: datetime | None = None) -> StoredRefill:
        """Store a refill inside the caller's transaction; a stored automation event id is refused by the schema."""
        stored_at = utc_naive_now() if created_at is None else created_at
        cursor = await self.db.execute(
            "INSERT INTO feeder_refills (refilled_at, camera_name, source, note, source_event_id, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                serialize_storage_datetime(refill.refilled_at),
                refill.camera_name,
                refill.source,
                refill.note,
                refill.source_event_id,
                serialize_storage_datetime(stored_at.replace(microsecond=0)),
            ),
        )
        refill_id = cursor.lastrowid
        await cursor.close()
        stored = await self.get(refill_id) if refill_id is not None else None
        if stored is None:
            raise RuntimeError("A stored refill could not be read back")
        return stored

    async def in_window(
        self, start: datetime, end: datetime, *, limit: int, offset: int
    ) -> tuple[list[StoredRefill], int]:
        """One page of the refills between two times inclusive, newest first, and how many there are."""
        bounds = (serialize_storage_datetime(start), serialize_storage_datetime(end))
        async with self.db.execute(
            "SELECT COUNT(*) FROM feeder_refills WHERE refilled_at BETWEEN ? AND ?", bounds
        ) as cursor:
            row = await cursor.fetchone()
        total = int(row[0]) if row else 0
        async with self.db.execute(
            f"SELECT {_COLUMNS} FROM feeder_refills WHERE refilled_at BETWEEN ? AND ?"
            " ORDER BY refilled_at DESC, id DESC LIMIT ? OFFSET ?",
            (*bounds, limit, offset),
        ) as cursor:
            rows = await cursor.fetchall()
        return [_from_row(row) for row in rows], total

    async def for_chart(self, start: datetime, end: datetime, *, limit: int) -> list[StoredRefill]:
        """The newest refills between two times inclusive, returned in chart order."""
        async with self.db.execute(
            f"SELECT {_COLUMNS} FROM feeder_refills WHERE refilled_at BETWEEN ? AND ?"
            " ORDER BY refilled_at DESC, id DESC LIMIT ?",
            (serialize_storage_datetime(start), serialize_storage_datetime(end), limit),
        ) as cursor:
            rows = await cursor.fetchall()
        return [_from_row(row) for row in reversed(rows)]

    async def latest(self, at_or_before: datetime) -> StoredRefill | None:
        """The newest refill at or before a time, however long ago it was."""
        async with self.db.execute(
            f"SELECT {_COLUMNS} FROM feeder_refills WHERE refilled_at <= ? ORDER BY refilled_at DESC, id DESC LIMIT 1",
            (serialize_storage_datetime(at_or_before),),
        ) as cursor:
            row = await cursor.fetchone()
        return _from_row(row) if row else None

    async def was_deleted(self, source_event_id: str) -> bool:
        """Whether this automation event id belonged to a refill the owner deleted."""
        async with self.db.execute(
            "SELECT 1 FROM feeder_refill_deleted_events WHERE source_event_id = ?", (source_event_id,)
        ) as cursor:
            return await cursor.fetchone() is not None

    async def delete(self, refill_id: int) -> bool:
        """Delete a refill and remember its automation event ids, so a retained message cannot store it again."""
        async with self.write_transaction():
            # The HTTP API can attach more aliases than the MQTT cap. Keep the original id and the
            # first aliases with priority, because MQTT can only attach one before that cap.
            async with self.db.execute(
                "SELECT source_event_id, 0 AS alias_order FROM feeder_refills"
                " WHERE id = ? AND source_event_id IS NOT NULL"
                " UNION ALL SELECT source_event_id, rowid FROM feeder_refill_event_aliases WHERE refill_id = ?"
                " ORDER BY alias_order LIMIT ?",
                (refill_id, refill_id, DELETED_EVENT_IDS_KEPT),
            ) as cursor:
                event_ids = [row[0] for row in await cursor.fetchall()]
            cursor = await self.db.execute("DELETE FROM feeder_refills WHERE id = ?", (refill_id,))
            deleted = cursor.rowcount == 1
            await cursor.close()
            if deleted and event_ids:
                deleted_at = serialize_storage_datetime(utc_naive_now().replace(microsecond=0))
                # Replacing moves an id to the newest end. Insert the highest-priority ones last.
                await self.db.executemany(
                    "INSERT OR REPLACE INTO feeder_refill_deleted_events (source_event_id, deleted_at) VALUES (?, ?)",
                    [(event_id, deleted_at) for event_id in reversed(event_ids)],
                )
                await self.db.execute(
                    "DELETE FROM feeder_refill_deleted_events WHERE id NOT IN"
                    " (SELECT id FROM feeder_refill_deleted_events ORDER BY id DESC LIMIT ?)",
                    (DELETED_EVENT_IDS_KEPT,),
                )
        return deleted
