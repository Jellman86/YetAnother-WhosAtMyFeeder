"""The calendar day the API means by a date or by ``today``.

Detections are stored as naive UTC, but an owner asking for "today" or for a date
means a day on their own clock: the viewer's zone when the request names one, else the
instance's (``TZ``). Every bound is handed back as naive UTC so the repositories compare
like with like.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from typing import Annotated, Final, Literal
from zoneinfo import ZoneInfo

from pydantic import BeforeValidator
import structlog

log = structlog.get_logger()

TODAY: Final = "today"
CalendarDay = date | Literal["today"]
CALENDAR_DAY_HELP: Final = (
    "an ISO date or `today`, read as a calendar day in the zone `X-Timezone` names, else the instance's `TZ`, else UTC"
)

_LAST_INSTANT = timedelta(microseconds=1)
_ISO_DATE_ONLY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_calendar_day_or_datetime(value: object) -> CalendarDay | datetime:
    """Parse ``'today'``, an ISO calendar date (``YYYY-MM-DD``), or an ISO 8601 datetime.

    Calendar dates stay ``date`` instances (never coerced to midnight ``datetime``) so endpoints
    can expand them to local day bounds in the viewer's zone while preserving exact instants.
    """
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            try:
                value.astimezone(timezone.utc)
            except OverflowError as exc:
                raise ValueError("Datetime is out of supported UTC range") from exc
        return value
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if text == TODAY:
            return TODAY
        if _ISO_DATE_ONLY.fullmatch(text):
            return date.fromisoformat(text)
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("Expected YYYY-MM-DD, 'today', or an ISO 8601 datetime") from exc
        if parsed.tzinfo is not None:
            try:
                parsed.astimezone(timezone.utc)
            except OverflowError as exc:
                raise ValueError("Datetime is out of supported UTC range") from exc
        return parsed
    raise ValueError("Expected YYYY-MM-DD, 'today', or an ISO 8601 datetime")


CalendarDayOrDatetime = Annotated[CalendarDay | datetime, BeforeValidator(parse_calendar_day_or_datetime)]


# An IANA name: letters first, then letters, digits, `_`, `+`, `-`, in `/`-separated parts.
# Anything else, a path above all, never reaches ZoneInfo.
_ZONE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+)*")
_MAX_ZONE_NAME = 64
_warned: set[str] = set()


def zone_named(name: str | None) -> tzinfo | None:
    """The IANA zone ``name`` names, or None when it is not one."""
    name = (name or "").strip()
    if not name or len(name) > _MAX_ZONE_NAME or not _ZONE_NAME.fullmatch(name):
        return None
    try:
        return ZoneInfo(name)
    except (ValueError, OSError, KeyError):
        return None


def _warn_once(source: str, **context: object) -> None:
    # A request header is client-controlled: one warning per source, never one per request.
    if source in _warned:
        return
    _warned.add(source)
    log.warning("timezone_unresolved", source=source, **context)


def instance_timezone(environ: Mapping[str, str] | None = None) -> tzinfo:
    """The instance's zone: ``TZ``, or UTC when unset or unknown (the container's own default)."""
    name = (os.environ if environ is None else environ).get("TZ", "").strip().lstrip(":")
    if not name:
        return timezone.utc
    zone = zone_named(name)
    if zone is None:
        _warn_once("TZ", zone=name[:_MAX_ZONE_NAME], fallback="UTC")
        return timezone.utc
    return zone


def resolve_zone(header: str | None, environ: Mapping[str, str] | None = None) -> tzinfo:
    """The zone a calendar day is read in: the viewer's ``X-Timezone``, else ``TZ``, else UTC.

    The SPA sends the browser's zone, so its dates are the viewer's days; a client that sends
    none (curl, Home Assistant) gets the instance's day.
    """
    if header and header.strip():
        zone = zone_named(header)
        if zone is not None:
            return zone
        _warn_once("X-Timezone", fallback="TZ")
    return instance_timezone(environ)


def _require_aware(now: datetime) -> None:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Calendar days are resolved from an aware instant")


def resolve_calendar_day(day: CalendarDay, *, now: datetime, zone: tzinfo) -> date:
    _require_aware(now)
    if day == TODAY:
        return now.astimezone(zone).date()
    return day


def _local_midnight_utc(day: date, zone: tzinfo) -> datetime:
    # fold=0 takes the first midnight on a repeated hour, and the first real instant after a skipped one.
    try:
        return datetime.combine(day, time.min, tzinfo=zone).astimezone(timezone.utc).replace(tzinfo=None)
    except OverflowError as exc:
        raise ValueError("Date is out of supported range") from exc


def calendar_window(
    start_day: CalendarDay | None,
    end_day: CalendarDay | None,
    *,
    now: datetime,
    zone: tzinfo,
) -> tuple[datetime | None, datetime | None]:
    """Inclusive naive-UTC bounds from local midnight of ``start_day`` to the last instant of ``end_day``."""
    start = (
        _local_midnight_utc(resolve_calendar_day(start_day, now=now, zone=zone), zone)
        if start_day is not None
        else None
    )
    end: datetime | None = None
    if end_day is not None:
        resolved_end = resolve_calendar_day(end_day, now=now, zone=zone)
        try:
            next_day = resolved_end + timedelta(days=1)
        except OverflowError as exc:
            raise ValueError("Date is out of supported range") from exc
        end = _local_midnight_utc(next_day, zone) - _LAST_INSTANT
    return start, end


def today_so_far(*, now: datetime, zone: tzinfo) -> tuple[datetime, datetime]:
    """Naive-UTC bounds from local midnight to ``now``."""
    start, _ = calendar_window(TODAY, None, now=now, zone=zone)
    assert start is not None
    return start, now.astimezone(timezone.utc).replace(tzinfo=None)


def clamp_window(
    start: datetime | None,
    end: datetime | None,
    *,
    floor: datetime | None,
    ceiling: datetime | None,
) -> tuple[datetime | None, datetime | None]:
    """Intersect a requested window with an allowance, so a request can only narrow what is visible."""
    if floor is not None:
        start = floor if start is None else max(start, floor)
    if ceiling is not None:
        end = ceiling if end is None else min(end, ceiling)
    return start, end


def local_date(value: datetime | None, *, zone: tzinfo) -> date | None:
    """The local calendar date of a naive-UTC instant."""
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc).astimezone(zone).date()
