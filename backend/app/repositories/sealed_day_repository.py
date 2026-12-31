"""Keep a sealed day's totals right for a capture that was waiting for the owner when it was sealed (#1389).

An age cleanup seals a day's totals (see ``daily_totals_repository``), and a correction leaves them
alone from then on. A capture held for review was in no total when its day was sealed, so the decision
that publishes it has to add it, and the undo that holds it again has to take it out.

Sealing a day records each capture then held in ``sealed_day_captures``, as counted under no species.
Only a capture with such a record can ever change the day's totals. Each later write compares the
record with the capture, so the total follows it through renames, hiding and undo, and repeating a
decision changes nothing. Every other capture still stored on a sealed day is left as it was counted,
a capture added to the day later or held only since then included: what the totals made of it is not
known, and guessing would count a bird twice or take away another's.

The totals and the record change inside the write that changed the capture, so neither can be saved
without the other. Visits are worked out from the captures still stored. When cleanup has already
removed the rest of a visit, a capture decided later counts as a visit of its own.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime

from app.repositories.daily_totals_repository import IDENTITY_SQL, DailyTotalsRepository, day_bounds
from app.utils.api_datetime import utc_naive_datetime
from app.utils.calendar_day import instance_timezone


@dataclass(frozen=True)
class _Capture:
    """One capture that was waiting when its day was sealed, and how that day's totals count it."""

    detection_id: int
    day: date
    species_key: str
    identity: tuple[int | None, int | None, str | None, str | None, str]
    detected_at: datetime
    published: bool
    counted_as: str | None


@dataclass(frozen=True)
class SealedDayCapture:
    """Such a capture as it stood before a write, with the visits its day then had."""

    capture: _Capture
    visits: Mapping[str, int]


class SealedDayRepository(DailyTotalsRepository):
    async def before_write(self, capture: int | str) -> SealedDayCapture | None:
        """Read a capture, by id or event, before a write that may publish, hold back or delete it.

        Takes the write lock first, so no cleanup can seal the day in between. None for a capture no
        sealed day is waiting for. Pass the answer to ``after_write`` before committing.
        """
        if not await self._table_exists("sealed_day_captures"):
            return None
        await self.lock_for_write()
        before = await self._read(capture)
        return SealedDayCapture(before, await self._visits_on(before.day)) if before else None

    async def after_write(self, earlier: SealedDayCapture | None) -> None:
        """Bring the sealed day's totals in line with what the write made of the capture."""
        if earlier is None:
            return
        before = earlier.capture
        after = await self._read(before.detection_id)
        old = before.counted_as
        new = after.species_key if after is not None and after.published else None
        if old == new:
            return
        now = await self._visits_on(before.day)
        start, end = (utc_naive_datetime(bound) for bound in day_bounds(before.day, instance_timezone()))
        # Since a time zone change, the day may no longer reach the capture; then it is a visit of its own.
        in_day = start <= before.detected_at < end
        if old is not None:
            visits = earlier.visits.get(old, 0) - now.get(old, 0) if in_day else 1
            await self._uncount(before.day, old, visits=visits)
        if new is not None and after is not None:
            visits = now.get(new, 0) - earlier.visits.get(new, 0) if in_day else 1
            await self._count(before.day, after, visits=visits)
        await self.db.execute(
            "UPDATE sealed_day_captures SET species_key = ? WHERE detection_id = ?", (new, before.detection_id)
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
        # The captures still counted were in a visit, though cleanup may have removed the rest of it.
        await self.db.execute(
            """UPDATE species_daily_totals SET
                 capture_count = capture_count - 1,
                 visit_count = MAX(MIN(visit_count, 1), MIN(capture_count - 1, visit_count - ?))
               WHERE day = ? AND species_key = ?""",
            (visits, *where),
        )

    async def _visits_on(self, day: date) -> dict[str, int]:
        return await self._visits_opened_by_key(*day_bounds(day, instance_timezone()))

    async def _read(self, capture: int | str) -> _Capture | None:
        """The capture, or None when it is gone or was not waiting when its day was sealed."""
        column = "id" if isinstance(capture, int) else "frigate_event"
        async with self.db.execute(
            f"""SELECT MAX(s.detection_id), MAX(s.day), MAX(s.species_key), MAX({self._canonical_key_sql()}),
                    MAX(COALESCE(d.is_hidden, 0) OR COALESCE(d.held_for_review, 0)), MAX(d.detection_time),
                    {IDENTITY_SQL}
                FROM detections d {self._taxonomy_join_sql()}
                JOIN sealed_day_captures s ON s.detection_id = d.id
                WHERE d.{column} = ?""",
            (capture,),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None or row[0] is None:
            return None
        detection_id, day, counted_as, key, unpublished, detected_at, *identity, display = row
        return _Capture(
            detection_id=int(detection_id),
            day=date.fromisoformat(str(day)),
            species_key=str(key),
            identity=(*identity, str(display or key)),
            detected_at=utc_naive_datetime(datetime.fromisoformat(str(detected_at))),
            published=not unpublished,
            counted_as=counted_as,
        )
