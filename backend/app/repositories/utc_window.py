"""Bound stored capture times by their UTC instant while SQLite still seeks the time index.

Capture times are stored as naive UTC text, `YYYY-MM-DD HH:MM:SS[.ffffff]`, which sorts like the
instants it names. Older installs also stored a `T` separator, a `Z` or a `±HH:MM` offset. As text,
`2034-03-10 01:00:00+05:30` sorts after `2034-03-10 00:00:00` although it is 19:30 the evening
before, so a text range would let a guest see a capture from before the shared history began.
"""

from collections.abc import Sequence
from datetime import date, datetime

from app.utils.api_datetime import serialize_storage_datetime, utc_naive_datetime


def stored_second_sql(column: str) -> str:
    """Drop fractional seconds but preserve the offset before SQLite does calendar arithmetic."""
    return (
        f"(CASE WHEN substr({column}, 20, 1) = '.'"
        f" THEN substr({column}, 1, 19) || ltrim(substr({column}, 20), '.0123456789') ELSE {column} END)"
    )


def stored_utc_sql(column: str) -> str:
    """The stored time as canonical naive-UTC text, comparable with `serialize_storage_datetime`.

    SQLite's date functions can round fractions to milliseconds. Convert the whole second
    with its offset, then restore the original fraction. Omit a zero fraction so it compares
    equal to the whole second written by the current storage serializer.
    """
    length = f"length({column})"
    suffix_length = (
        f"CASE WHEN substr({column}, -1) = 'Z' THEN 1 WHEN substr({column}, -6, 1) IN ('+', '-') THEN 6 ELSE 0 END"
    )
    has_fraction = f"substr({column}, 20, 1) = '.'"
    fraction = f"substr(substr({column}, 21, {length} - 20 - ({suffix_length})) || '000000', 1, 6)"
    return (
        f"(CASE WHEN substr({column}, 11, 1) = ' ' AND ("
        f"{length} = 19 OR ({length} = 26 AND substr({column}, -1) GLOB '[0-9]'))"
        f" THEN CASE WHEN substr({column}, 20) = '.000000' THEN substr({column}, 1, 19) ELSE {column} END"
        f" ELSE strftime('%Y-%m-%d %H:%M:%S', {stored_second_sql(column)})"
        f" || CASE WHEN {has_fraction} AND {fraction} <> '000000' THEN '.' || {fraction} ELSE '' END END)"
    )


def utc_window_conditions(
    column: str, start: datetime | None, end: datetime | None, *, end_inclusive: bool
) -> tuple[list[str], list[str]]:
    """Conditions holding ``column`` between two instants, and their parameters in order.

    Each bound is written twice. A plain range on the raw column, a day wider than the bound,
    lets SQLite seek its time index and holds every stored offset and separator. The comparison of
    UTC instants then decides, so the window is exact to the stored microsecond.
    """
    conditions: list[str] = []
    params: list[str] = []
    instant = stored_utc_sql(column)
    if start is not None:
        start_utc = utc_naive_datetime(start)
        conditions += [f"{column} >= ?", f"{instant} >= ?"]
        first_local_day = date.fromordinal(max(date.min.toordinal(), start_utc.date().toordinal() - 1))
        params += [first_local_day.isoformat(), serialize_storage_datetime(start_utc)]
    if end is not None:
        end_utc = utc_naive_datetime(end)
        # An offset can put the stored date on the following day. The raw range stops
        # at the midnight after that, when the calendar has such a date.
        upper_day = end_utc.date().toordinal() + 2
        if upper_day <= date.max.toordinal():
            conditions.append(f"{column} < ?")
            params.append(date.fromordinal(upper_day).isoformat())
        conditions.append(f"{instant} {'<=' if end_inclusive else '<'} ?")
        params.append(serialize_storage_datetime(end_utc))
    return conditions, params


def utc_outside_ranges_sql(column: str, ranges: Sequence[tuple[datetime, datetime]]) -> tuple[str, list[str]]:
    """Exclude the half-open UTC ranges of sealed days whose totals are counted separately."""
    if not ranges:
        return "1 = 1", []
    instant = stored_utc_sql(column)
    clauses = " OR ".join(f"({instant} >= ? AND {instant} < ?)" for _ in ranges)
    params = [serialize_storage_datetime(bound) for window in ranges for bound in window]
    return f"NOT ({clauses})", params
