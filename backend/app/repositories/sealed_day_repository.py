"""Keep a sealed day's totals right for a capture that waited for the owner (#1389).

An age cleanup seals a day's totals (see ``daily_totals_repository``), and an ordinary correction
leaves them alone from then on. A capture held for review was in no total when its day was sealed,
so the decision that publishes it has to add it, and the undo that holds it again has to take it out.

From its first such change on, ``sealed_day_captures`` records how the day counts the capture: under
which species, or not at all. Every later change compares that record with the capture itself, so the
total follows the capture through renames, hiding and undo, and repeating a decision changes nothing.
The totals and the record change inside the write that changed the capture, so neither can be saved
without the other.

Visits are worked out from the captures still stored. When cleanup has already removed the rest of a
visit, a capture decided later counts as a visit of its own.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime

from app.repositories.daily_totals_repository import IDENTITY_SQL, DailyTotalsRepository, day_bounds
from app.utils.calendar_day import instance_timezone, local_date


@dataclass(frozen=True)
class _Capture:
    """One capture on a sealed day, and how that day's totals count it."""

    detection_id: int
    day: date
    species_key: str
    identity: tuple[int | None, int | None, str | None, str | None, str]
    published: bool
    held: bool
    recorded: bool
    recorded_key: str | None

    @property
    def counted_as(self) -> str | None:
        """The key it is counted under; without a record, what a published capture was sealed as."""
        if self.recorded:
            return self.recorded_key
        return self.species_key if self.published else None


@dataclass(frozen=True)
class SealedDayCapture:
    """A capture on a sealed day as it stood before a write, with the visits its day then had."""

    capture: _Capture
    visits: Mapping[str, int]


class SealedDayRepository(DailyTotalsRepository):
    async def before_write(self, capture: int | str) -> SealedDayCapture | None:
        """Read a capture, by id or event, before a write that may publish, hold back or delete it.

        Takes the write lock first, so no cleanup can seal the day in between. None on a live day,
        which is counted from its rows. Pass the answer to ``after_write`` before committing.
        """
        if not await self._table_exists("sealed_day_captures"):
            return None
        if not self.db.in_transaction:
            await self.db.execute("BEGIN IMMEDIATE")
        before = await self._read(capture)
        return SealedDayCapture(before, await self._visits_on(before.day)) if before else None

    async def after_write(self, earlier: SealedDayCapture | None) -> None:
        """Bring the sealed day's totals in line with what the write made of the capture."""
        if earlier is None:
            return
        before = earlier.capture
        after = await self._read(before.detection_id)
        if not before.recorded and (after is None or after.held == before.held):
            return
        old = before.counted_as
        new = after.species_key if after is not None and after.published else None
        if old != new:
            now = await self._visits_on(before.day)
            if old is not None:
                await self._uncount(before.day, old, visits=earlier.visits.get(old, 0) - now.get(old, 0))
            if new is not None and after is not None:
                await self._count(before.day, after, visits=now.get(new, 0) - earlier.visits.get(new, 0))
        if after is not None:
            await self.db.execute(
                """INSERT INTO sealed_day_captures (detection_id, day, species_key) VALUES (?, ?, ?)
                   ON CONFLICT(detection_id) DO UPDATE SET species_key = excluded.species_key""",
                (after.detection_id, before.day.isoformat(), new),
            )

    async def _count(self, day: date, capture: _Capture, *, visits: int) -> None:
        await self.db.execute(
            """INSERT INTO species_daily_totals
                (day, species_key, species_id, taxa_id, scientific_name, common_name, display_name,
                 capture_count, visit_count)
               VALUES (?, ?, ?, ?, ?, ?, ?, 1, MAX(0, MIN(1, ?)))
               ON CONFLICT(day, species_key) DO UPDATE SET
                 capture_count = capture_count + 1,
                 visit_count = MAX(0, MIN(capture_count + 1, visit_count + ?))""",
            (day.isoformat(), capture.species_key, *capture.identity, visits, visits),
        )

    async def _uncount(self, day: date, species_key: str, *, visits: int) -> None:
        where = (day.isoformat(), species_key)
        await self.db.execute(
            "DELETE FROM species_daily_totals WHERE day = ? AND species_key = ? AND capture_count = 1", where
        )
        await self.db.execute(
            """UPDATE species_daily_totals SET
                 capture_count = capture_count - 1,
                 visit_count = MAX(0, MIN(capture_count - 1, visit_count - ?))
               WHERE day = ? AND species_key = ?""",
            (visits, *where),
        )

    async def _visits_on(self, day: date) -> dict[str, int]:
        return await self._visits_opened_by_key(*day_bounds(day, instance_timezone()))

    async def _read(self, capture: int | str) -> _Capture | None:
        """The capture, or None when it is gone or its day is still live."""
        column = "id" if isinstance(capture, int) else "frigate_event"
        async with self.db.execute(
            f"""SELECT d.id, d.detection_time, s.day FROM detections d
                LEFT JOIN sealed_day_captures s ON s.detection_id = d.id WHERE d.{column} = ?""",
            (capture,),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return None
        detection_id, taken_at, recorded_day = row
        day = (
            date.fromisoformat(str(recorded_day))
            if recorded_day
            else local_date(datetime.fromisoformat(str(taken_at)), zone=instance_timezone())
        )
        if day is None or not await self.sealed_days(day, day):
            return None
        async with self.db.execute(
            f"""SELECT MAX({self._canonical_key_sql()}), {IDENTITY_SQL},
                    MAX(COALESCE(d.is_hidden, 0)), MAX(COALESCE(d.held_for_review, 0)),
                    MAX(s.detection_id), MAX(s.species_key)
                FROM detections d {self._taxonomy_join_sql()}
                LEFT JOIN sealed_day_captures s ON s.detection_id = d.id
                WHERE d.id = ?""",
            (detection_id,),
        ) as cursor:
            (
                key,
                species_id,
                taxa_id,
                scientific,
                common,
                display,
                hidden,
                held,
                recorded,
                recorded_key,
            ) = await cursor.fetchone()
        return _Capture(
            detection_id=int(detection_id),
            day=day,
            species_key=str(key),
            identity=(species_id, taxa_id, scientific, common, str(display or key)),
            published=not hidden and not held,
            held=bool(held),
            recorded=recorded is not None,
            recorded_key=recorded_key,
        )
