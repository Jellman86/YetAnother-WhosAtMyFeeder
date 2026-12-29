"""The windows a leaderboard span counts over, and when one is fairly compared with the one before."""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from typing import Literal

from app.services.daily_history import local_midnight_utc
from app.utils.calendar_day import CalendarDay, clamp_window, resolve_calendar_day, today_so_far
from app.utils.local_hour_buckets import local_hour_start

BoundedSpan = Literal["today", "day", "week", "month", "custom"]
LeaderboardSpan = Literal["today", "day", "week", "month", "all", "custom"]
# Why a window cannot be fairly compared with the one before it, whatever the history holds.
WindowMismatch = Literal["clock_change", "shared_window", "cleanup"]

LEADERBOARD_SPAN_DESCRIPTION = (
    "`today`: local midnight to now, in the zone `X-Timezone` names, else the instance's `TZ`, else UTC. "
    "`day`: the last 24 hours, this local hour so far and the 23 before it. `week` and `month`: the last 7 and "
    "30 days, today so far and the 6 or 29 whole local days before it. "
    "`custom`: inclusive calendar days from `start_date` through `end_date` in the viewer's zone."
)

_LAST_INSTANT = timedelta(microseconds=1)
# Matches Explorer's MAX_FILTER_DATE_RANGE_DAYS so Leaderboard Capture Wall and check-sheet queries
# never reject a valid custom range, and bounds timeline/heatmap work cleanly.
MAX_CUSTOM_RANGE_DAYS = 365


class CustomWindowError(ValueError):
    """Raised when a custom date range is missing bounds, inverted, out of range, or too long."""


# How many local hours or local days each span holds, the one still running included, so its chart
# draws that many bars and every bar before the last covers the whole of what it is labelled with.
_LOCAL_HOURS_IN_DAY = 24
_LOCAL_DAYS: dict[str, int] = {"week": 7, "month": 30}


def whole_days_start(days: int, *, until: datetime, zone: tzinfo) -> datetime:
    """Naive-UTC local midnight that opens ``days`` local calendar days, the day holding ``until`` included."""
    return local_midnight_utc(until.astimezone(zone).date() - timedelta(days=days - 1), zone)


def last_24_hours_start(*, until: datetime, zone: tzinfo) -> datetime:
    """Naive-UTC start of the 24 local hours that end with the one holding ``until``."""
    start = local_hour_start(until.astimezone(timezone.utc).replace(tzinfo=None), zone)
    for _ in range(_LOCAL_HOURS_IN_DAY - 1):
        start = local_hour_start(start - _LAST_INSTANT, zone)
    return start


@dataclass(frozen=True)
class LeaderboardWindows:
    """Naive-UTC bounds of a span's window and of the window its trend is measured against."""

    start: datetime
    end: datetime
    prev_start: datetime
    prev_end: datetime
    # Why the two windows do not cover the same stretch of the clock: for today, a clock change between
    # yesterday and today; for any span, a guest's allowance cutting either short. None when they do.
    mismatch: WindowMismatch | None
    # Whether a guest's allowance moved this window's start later than the span asks for.
    shortened: bool
    # Inclusive end for API reporting and timeline point generation when `end` is an exclusive
    # next-day midnight (completed custom ranges); None means `end` itself is already on the last day.
    display_end: datetime | None = None
    # True for "today" (including a custom range of today..today) where sealed daily totals are skipped.
    single_day_today: bool = False

    @property
    def comparable(self) -> bool:
        return self.mismatch is None

    @property
    def reported_end(self) -> datetime:
        return self.display_end if self.display_end is not None else self.end


def custom_timeline_bucket(
    start_date: CalendarDay,
    end_date: CalendarDay,
    *,
    now: datetime,
    zone: tzinfo,
) -> Literal["hour", "day", "month"]:
    """Timeline bucket granularity for a custom date range.

    A single day charts hourly, 2 to 90 days chart daily, and longer ranges chart monthly.
    """
    start_d = resolve_calendar_day(start_date, now=now, zone=zone)
    end_d = resolve_calendar_day(end_date, now=now, zone=zone)
    days = (end_d - start_d).days + 1
    if days <= 1:
        return "hour"
    if days <= 90:
        return "day"
    return "month"


def leaderboard_windows(
    span: BoundedSpan,
    *,
    now: datetime,
    zone: tzinfo,
    start_date: CalendarDay | None = None,
    end_date: CalendarDay | None = None,
    floor: datetime | None = None,
    ceiling: datetime | None = None,
) -> LeaderboardWindows:
    """The windows for ``span`` at ``now``, intersected with a guest's ``floor`` and ``ceiling``.

    ``today`` runs from local midnight in ``zone`` to now and is compared with yesterday up to the
    same local time; ``week`` and ``month`` are today so far and the 6 or 29 whole local days before
    it, and ``day`` is this local hour so far and the 23 before it, each compared with the same
    elapsed length 7, 30 or 1 days earlier; ``custom`` runs over the inclusive local calendar days
    ``[start_date, end_date]`` and compares with the preceding equal number of local calendar days.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Leaderboard windows are resolved from an aware instant")
    clocks_agree = True
    exclusive_calendar_end: datetime | None = None
    single_day_today = False
    if span == "custom":
        if start_date is None or end_date is None:
            raise CustomWindowError("start_date and end_date are both required when span is custom")
        start_d = resolve_calendar_day(start_date, now=now, zone=zone)
        end_d = resolve_calendar_day(end_date, now=now, zone=zone)
        if start_d > end_d:
            raise CustomWindowError("start_date must be on or before end_date")
        if (end_d - start_d).days > MAX_CUSTOM_RANGE_DAYS:
            raise CustomWindowError(f"The end date must be at most {MAX_CUSTOM_RANGE_DAYS} days after the start date")
        local_today = now.astimezone(zone).date()
        if start_d == local_today and end_d == local_today:
            return leaderboard_windows("today", now=now, zone=zone, floor=floor, ceiling=ceiling)
        effective_end_d = min(end_d, local_today) if start_d <= local_today < end_d else end_d
        n_days = (effective_end_d - start_d).days + 1
        # Keep a 2-day buffer from Python date.min/date.max so cross-zone TZ vs X-Timezone
        # conversions (e.g. first_whole_day in UTC+14 / UTC-12) can never raise OverflowError.
        min_safe_day = date.min + timedelta(days=2)
        max_safe_day = date.max - timedelta(days=2)
        if start_d < min_safe_day or end_d > max_safe_day:
            raise CustomWindowError("Date is out of supported range")
        try:
            prev_start_d = start_d - timedelta(days=n_days)
            if prev_start_d < min_safe_day:
                raise CustomWindowError("Date is out of supported range")
            start = local_midnight_utc(start_d, zone)
            day_after_end = local_midnight_utc(end_d + timedelta(days=1), zone)
            prev_start = local_midnight_utc(prev_start_d, zone)
        except (OverflowError, ValueError) as exc:
            raise CustomWindowError("Date is out of supported range") from exc
        now_utc = now.astimezone(timezone.utc).replace(tzinfo=None)
        if start_d <= local_today <= end_d:
            end = min(day_after_end, now_utc)
        else:
            end = day_after_end
        if end == day_after_end:
            exclusive_calendar_end = day_after_end
        prev_end = start
        if n_days == 1 and end == day_after_end:
            clocks_agree = (end - start) == (prev_end - prev_start)
    elif span == "today":
        single_day_today = True
        start, end = today_so_far(now=now, zone=zone)
        local_now = now.astimezone(zone)
        yesterday = local_now.date() - timedelta(days=1)
        today_midnight = datetime.combine(local_now.date(), time.min)
        yesterday_midnight = datetime.combine(yesterday, time.min)
        # The same time yesterday: at 02:30 the day after the clocks went forward it never existed,
        # and in the hour after they went back it happened twice, so neither is a fair comparison.
        same_time_yesterday = datetime.combine(yesterday, local_now.time().replace(fold=0))
        prev_start = _local_utc(yesterday_midnight, zone)
        prev_end = _local_utc(same_time_yesterday, zone)
        clocks_agree = all(
            _happens_once(wall, zone) for wall in (today_midnight, yesterday_midnight, same_time_yesterday)
        )
        clocks_agree = clocks_agree and (end - start) == (prev_end - prev_start)
    elif span == "day":
        end = now.astimezone(timezone.utc).replace(tzinfo=None)
        start = last_24_hours_start(until=now, zone=zone)
        prev_start, prev_end = start - timedelta(days=1), end - timedelta(days=1)
    else:
        days = _LOCAL_DAYS[span]
        end = now.astimezone(timezone.utc).replace(tzinfo=None)
        start = whole_days_start(days, until=now, zone=zone)
        # The window before opens at a local midnight too, so a sealed first day counts whole.
        prev_start = whole_days_start(2 * days, until=now, zone=zone)
        prev_end = prev_start + (end - start)
        if prev_end > start:
            # A clock change made this window longer than the days before it hold. It is compared with
            # the same length ending where it opens, never with part of itself.
            prev_start, prev_end = start - (end - start), start

    clamped_start, clamped_end = clamp_window(start, end, floor=floor, ceiling=ceiling)
    clamped_prev_start, clamped_prev_end = clamp_window(prev_start, prev_end, floor=floor, ceiling=ceiling)
    assert clamped_start is not None and clamped_end is not None
    assert clamped_prev_start is not None and clamped_prev_end is not None
    if clamped_end < clamped_start:
        clamped_end = clamped_start
    if clamped_prev_end < clamped_prev_start:
        clamped_prev_end = clamped_prev_start
    cut = (clamped_start, clamped_end, clamped_prev_start, clamped_prev_end) != (start, end, prev_start, prev_end)
    mismatch: WindowMismatch | None = None
    if not clocks_agree:
        mismatch = "clock_change"
    elif cut:
        mismatch = "shared_window"
    display_end: datetime | None = None
    if exclusive_calendar_end is not None and clamped_end == exclusive_calendar_end and clamped_end > clamped_start:
        display_end = clamped_end - _LAST_INSTANT
    return LeaderboardWindows(
        start=clamped_start,
        end=clamped_end,
        prev_start=clamped_prev_start,
        prev_end=clamped_prev_end,
        mismatch=mismatch,
        shortened=clamped_start > start,
        display_end=display_end,
        single_day_today=single_day_today,
    )


def span_windows(
    span: LeaderboardSpan,
    *,
    now: datetime,
    zone: tzinfo,
    start_date: CalendarDay | None = None,
    end_date: CalendarDay | None = None,
    floor: datetime | None = None,
    ceiling: datetime | None = None,
) -> LeaderboardWindows:
    """The windows for ``span``, where ``all`` is the whole history a viewer may see.

    ``all`` reaches back to the epoch, so everything stored counts and the window before it holds
    nothing: there is no earlier period to compare all of history with.
    """
    if span != "all":
        return leaderboard_windows(
            span,
            now=now,
            zone=zone,
            start_date=start_date,
            end_date=end_date,
            floor=floor,
            ceiling=ceiling,
        )
    epoch = datetime(1970, 1, 1)
    end = now.astimezone(timezone.utc).replace(tzinfo=None)
    start = max(epoch, floor) if floor is not None else epoch
    end = min(end, ceiling) if ceiling is not None else end
    if end < start:
        end = start
    return LeaderboardWindows(start, end, start, start, mismatch=None, shortened=False)


def _local_utc(local: datetime, zone: tzinfo) -> datetime:
    # fold=0 takes the first of a repeated time and the instant after a skipped one, as midnight does.
    return local.replace(tzinfo=zone).astimezone(timezone.utc).replace(tzinfo=None)


def _happens_once(wall: datetime, zone: tzinfo) -> bool:
    """Whether a naive local wall time names exactly one instant: not skipped, not repeated."""
    first, second = wall.replace(tzinfo=zone, fold=0), wall.replace(tzinfo=zone, fold=1)
    return first.utcoffset() == second.utcoffset()


def sealed_history_cuts(
    start: datetime,
    end: datetime,
    sealed_days: Collection[date],
    zone: tzinfo,
    *,
    totals_count: bool,
) -> bool:
    """Whether a sealed day overlaps ``[start, end)`` without its daily total standing in for it.

    Cleanup keeps a sealed day's total and may delete its captures, so a window that takes part of
    a sealed day, or a whole one when ``totals_count`` is false, counts only what survived.
    """
    for day in sealed_days:
        day_start, day_end = local_midnight_utc(day, zone), local_midnight_utc(day + timedelta(days=1), zone)
        if day_end <= start or day_start >= end:
            continue
        if not (totals_count and start <= day_start and day_end <= end):
            return True
    return False


def previous_window_is_complete(*, history_start: datetime | None, prev_start: datetime) -> bool:
    """Whether the detection history covers the whole of the previous window.

    A window that began before the first detection was recorded is not a quiet
    period; it is one nobody was watching. Comparing against it turns every
    species into a riser (an install three weeks old showed "+475" for its most
    common bird), so a trend is only claimed when this holds.
    """
    if history_start is None:
        return False
    return _as_naive_utc(history_start) <= _as_naive_utc(prev_start)


def _as_naive_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)
