"""Bound stored capture times by their UTC instant while SQLite still seeks the time index.

Capture times are stored as naive UTC text, `YYYY-MM-DD HH:MM:SS[.ffffff]`, which sorts like the
instants it names. Older installs also stored a `T` separator, a `Z` or a `±HH:MM` offset. As text,
`2034-03-10 01:00:00+05:30` sorts after `2034-03-10 00:00:00` although it is 19:30 the evening
before, so a text range would let a guest see a capture from before the shared history began.
"""

from datetime import datetime, timedelta

from app.utils.api_datetime import serialize_storage_datetime, utc_naive_datetime

#: UTC offsets reach 14 hours, so a stored local date is at most a day either side of the UTC date.
_LOCAL_DATE_SLACK = timedelta(days=1)


def stored_utc_sql(column: str) -> str:
    """The stored time as canonical naive-UTC text, comparable with `serialize_storage_datetime`.

    A canonical value is returned as it is, so rows written today cost one length check. Any other
    form is moved to UTC by SQLite and keeps its fraction as six digits. A value SQLite cannot read
    becomes NULL and so falls inside no window.
    """
    suffix_length = (
        f"CASE WHEN substr({column}, -1) = 'Z' THEN 1 WHEN substr({column}, -6, 1) IN ('+', '-') THEN 6 ELSE 0 END"
    )
    fraction = f"substr({column}, 20, length({column}) - 19 - ({suffix_length}))"
    return (
        f"(CASE WHEN length({column}) IN (19, 26) AND substr({column}, 11, 1) = ' ' THEN {column}"
        f" ELSE strftime('%Y-%m-%d %H:%M:%S', {column})"
        f" || CASE WHEN substr({column}, 20, 1) = '.' THEN substr({fraction} || '000000', 1, 7) ELSE '' END END)"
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
        params += [(start_utc.date() - _LOCAL_DATE_SLACK).isoformat(), serialize_storage_datetime(start_utc)]
    if end is not None:
        end_utc = utc_naive_datetime(end)
        # A stored local date is at most the day after the end's UTC date; the raw range stops at the
        # midnight that follows it.
        conditions += [f"{column} < ?", f"{instant} {'<=' if end_inclusive else '<'} ?"]
        params += [(end_utc.date() + _LOCAL_DATE_SLACK * 2).isoformat(), serialize_storage_datetime(end_utc)]
    return conditions, params
