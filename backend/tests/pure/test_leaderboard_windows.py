"""The windows a leaderboard span counts over, and when its trend is a fair comparison."""

from datetime import date, datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo

import pytest

from app.services.leaderboard_window import (
    CustomWindowError,
    custom_timeline_bucket,
    leaderboard_windows,
    sealed_history_cuts,
    span_windows,
)
from app.utils.local_hour_buckets import local_hour_start, local_hour_starts

LONDON = ZoneInfo("Europe/London")
BERLIN = ZoneInfo("Europe/Berlin")
LAGOS = ZoneInfo("Africa/Lagos")
NEW_YORK = ZoneInfo("America/New_York")
TOKYO = ZoneInfo("Asia/Tokyo")
KOLKATA = ZoneInfo("Asia/Kolkata")
LORD_HOWE = ZoneInfo("Australia/Lord_Howe")
CHATHAM = ZoneInfo("Pacific/Chatham")


def utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=timezone.utc)


def naive(*parts: int) -> datetime:
    return datetime(*parts)


# Ordinary days, the minute after local midnight, midnight itself, zones ahead of and behind UTC, a
# half-hour zone, and the days around both clock changes.
CLOCKS = [
    (utc(2026, 11, 25, 15, 30), NEW_YORK),
    (utc(2026, 11, 25, 5, 0, 30), NEW_YORK),  # 00:00:30 on the 25th
    (utc(2026, 11, 25, 4, 59, 30), NEW_YORK),  # 23:59:30 on the 24th
    (utc(2026, 11, 25, 15, 30), TOKYO),  # 00:30 on the 26th
    (utc(2026, 11, 25, 0, 0), timezone.utc),
    (utc(2026, 11, 25, 18, 45), KOLKATA),  # 00:15 on the 26th
    (utc(2026, 11, 25, 12, 50), KOLKATA),
    (utc(2026, 3, 29, 9, 0), LONDON),  # the clocks went forward this morning
    (utc(2026, 4, 1, 22, 59), LONDON),  # 23:59, with the short day inside the window
    (utc(2026, 4, 5, 10, 0), LONDON),  # the short day is in the week before
    (utc(2026, 10, 25, 0, 30), LONDON),  # 01:30, the first of two
    (utc(2026, 10, 25, 1, 30), LONDON),  # 01:30, the second
    (utc(2026, 10, 28, 23, 59), LONDON),  # 23:59, with the long day inside the window
    (utc(2026, 10, 3, 16, 0), LORD_HOWE),  # the clocks went forward half an hour at 15:30 UTC
    (utc(2026, 4, 4, 16, 0), LORD_HOWE),  # and back half an hour at 15:00 UTC
    (utc(2026, 4, 4, 16, 10), CHATHAM),  # back a whole hour at 14:00 UTC, part way through a local hour
    (utc(2026, 9, 26, 16, 10), CHATHAM),  # and forward at 14:00 UTC
]


@pytest.mark.parametrize(("now", "zone"), CLOCKS)
@pytest.mark.parametrize(("span", "days"), [("week", 7), ("month", 30)])
def test_a_span_of_days_is_today_so_far_and_the_whole_local_days_before_it(
    span: str, days: int, now: datetime, zone: tzinfo
):
    windows = leaderboard_windows(span, now=now, zone=zone)

    opens = windows.start.replace(tzinfo=timezone.utc).astimezone(zone)
    today = now.astimezone(zone).date()
    assert (opens.hour, opens.minute, opens.second) == (0, 0, 0)
    assert (today - opens.date()).days + 1 == days
    assert windows.end == now.replace(tzinfo=None)
    assert windows.shortened is False


@pytest.mark.parametrize(("now", "zone"), CLOCKS)
def test_the_last_24_hours_are_this_hour_so_far_and_the_23_whole_local_hours_before_it(now: datetime, zone: tzinfo):
    windows = leaderboard_windows("day", now=now, zone=zone)

    hours = {local_hour_start(at, zone) for at in local_hour_starts(windows.start, windows.end, zone)}
    assert len(hours) == 24
    assert windows.start == min(hours)
    assert windows.end == now.replace(tzinfo=None)


@pytest.mark.parametrize(("now", "zone"), CLOCKS)
@pytest.mark.parametrize("span", ["day", "week", "month"])
def test_a_span_compares_with_the_same_elapsed_length_before_it(span: str, now: datetime, zone: tzinfo):
    windows = leaderboard_windows(span, now=now, zone=zone)

    assert windows.prev_end - windows.prev_start == windows.end - windows.start
    assert windows.prev_end <= windows.start
    assert windows.comparable is True


@pytest.mark.parametrize(
    ("span", "opened", "prev_opened"),
    [("week", (2026, 11, 19), (2026, 11, 12)), ("month", (2026, 10, 27), (2026, 9, 27))],
)
def test_the_window_before_is_shifted_back_by_the_spans_own_number_of_days(
    span: str, opened: tuple[int, ...], prev_opened: tuple[int, ...]
):
    windows = leaderboard_windows(span, now=utc(2026, 11, 25, 15, 30), zone=timezone.utc)

    assert (windows.start, windows.end) == (naive(*opened), naive(2026, 11, 25, 15, 30))
    assert windows.prev_start == naive(*prev_opened)
    assert windows.prev_end == windows.end - (windows.start - windows.prev_start)


def test_the_last_24_hours_compare_with_the_same_hours_yesterday():
    windows = leaderboard_windows("day", now=utc(2026, 11, 25, 15, 30), zone=timezone.utc)

    assert windows.start == naive(2026, 11, 24, 16, 0)
    assert (windows.prev_start, windows.prev_end) == (naive(2026, 11, 23, 16, 0), naive(2026, 11, 24, 15, 30))


def test_the_window_before_opens_at_a_local_midnight_across_a_clock_change():
    # The week to 1 April holds London's 23-hour 29 March; the week before opens at its own midnight.
    windows = leaderboard_windows("week", now=utc(2026, 4, 1, 11, 0), zone=LONDON)

    assert windows.start == naive(2026, 3, 26)
    assert windows.prev_start == naive(2026, 3, 19)
    assert windows.prev_end == naive(2026, 3, 25, 11, 0)


def test_a_week_lengthened_by_a_clock_change_never_compares_with_part_of_itself():
    # 23:59 on 28 October 2026: the week so far is a minute short of 169 hours, longer than the
    # 168 between the two midnights, so the window before opens earlier instead of running into it.
    windows = leaderboard_windows("week", now=utc(2026, 10, 28, 23, 59), zone=LONDON)

    assert windows.end - windows.start == timedelta(hours=168, minutes=59)
    assert windows.prev_end == windows.start
    assert windows.prev_start == windows.start - timedelta(hours=168, minutes=59)
    assert windows.mismatch is None


def test_today_runs_from_local_midnight_to_now_in_the_given_zone():
    now = utc(2026, 11, 25, 15, 30)  # 10:30 in New York

    windows = leaderboard_windows("today", now=now, zone=NEW_YORK)

    assert windows.start == naive(2026, 11, 25, 5, 0)  # New York midnight in UTC
    assert windows.end == naive(2026, 11, 25, 15, 30)


def test_today_is_a_different_window_in_a_zone_already_on_tomorrow():
    now = utc(2026, 11, 25, 15, 30)  # 00:30 on 26 November in Tokyo

    windows = leaderboard_windows("today", now=now, zone=TOKYO)

    assert windows.start == naive(2026, 11, 25, 15, 0)
    assert windows.end == naive(2026, 11, 25, 15, 30)


def test_today_compares_with_yesterday_up_to_the_same_time_of_day():
    now = utc(2026, 11, 25, 15, 30)  # 10:30 in New York

    windows = leaderboard_windows("today", now=now, zone=NEW_YORK)

    assert windows.prev_start == naive(2026, 11, 24, 5, 0)
    assert windows.prev_end == naive(2026, 11, 24, 15, 30)
    assert windows.comparable is True


def test_today_withholds_the_trend_on_the_morning_the_clocks_go_forward():
    # London went to summer time at 01:00 UTC on 29 March 2026: the day so far is an hour short.
    now = utc(2026, 3, 29, 9, 0)  # 10:00 BST

    windows = leaderboard_windows("today", now=now, zone=LONDON)

    assert windows.start == naive(2026, 3, 29, 0, 0)
    assert windows.end - windows.start == timedelta(hours=9)
    assert windows.prev_end - windows.prev_start == timedelta(hours=10)
    assert windows.comparable is False


def test_today_withholds_the_trend_the_day_after_the_clocks_go_back():
    # London left summer time at 01:00 UTC on 25 October 2026; yesterday so far ran an hour long.
    now = utc(2026, 10, 26, 10, 0)  # 10:00 GMT on 26 October

    windows = leaderboard_windows("today", now=now, zone=LONDON)

    assert windows.end - windows.start == timedelta(hours=10)
    assert windows.prev_end - windows.prev_start == timedelta(hours=11)
    assert windows.comparable is False


def test_today_still_compares_on_an_ordinary_day_in_utc():
    windows = leaderboard_windows("today", now=utc(2026, 11, 25, 0, 0, 30), zone=timezone.utc)

    assert windows.start == naive(2026, 11, 25)
    assert windows.prev_start == naive(2026, 11, 24)
    assert windows.prev_end == naive(2026, 11, 24, 0, 0, 30)
    assert windows.comparable is True


def test_a_guest_floor_inside_today_shortens_it_and_withholds_the_trend():
    # Public today-only mode shares the UTC day; a New York evening began before it.
    now = utc(2026, 11, 26, 2, 0)  # 21:00 on 25 November in New York
    floor, ceiling = naive(2026, 11, 26), naive(2026, 11, 27)

    windows = leaderboard_windows("today", now=now, zone=NEW_YORK, floor=floor, ceiling=ceiling)

    assert windows.start == floor
    assert windows.end == naive(2026, 11, 26, 2, 0)
    assert windows.shortened is True
    assert windows.comparable is False
    assert windows.prev_start >= floor


def test_a_guest_floor_before_both_windows_changes_nothing():
    now = utc(2026, 11, 25, 15, 30)

    windows = leaderboard_windows("today", now=now, zone=NEW_YORK, floor=naive(2026, 11, 18))

    assert windows.start == naive(2026, 11, 25, 5, 0)
    assert windows.prev_start == naive(2026, 11, 24, 5, 0)
    assert windows.shortened is False
    assert windows.comparable is True


def test_a_guest_floor_inside_the_previous_window_withholds_a_rolling_trend():
    now = utc(2026, 11, 25, 15, 30)

    windows = leaderboard_windows("week", now=now, zone=timezone.utc, floor=naive(2026, 11, 15))

    assert windows.start == naive(2026, 11, 19)
    assert windows.prev_start == naive(2026, 11, 15)
    assert windows.shortened is False
    assert windows.comparable is False


@pytest.mark.parametrize("zone", [timezone.utc, NEW_YORK, TOKYO, KOLKATA])
def test_a_guest_shared_seven_days_sees_the_whole_last_7_days(zone: tzinfo):
    # The shared window opens at UTC midnight seven days back, before any viewer's first midnight.
    now = utc(2026, 11, 25, 15, 30)

    windows = leaderboard_windows("week", now=now, zone=zone, floor=naive(2026, 11, 18))

    assert windows.start == leaderboard_windows("week", now=now, zone=zone).start
    assert windows.shortened is False
    assert windows.mismatch == "shared_window"


def test_a_guest_floor_inside_the_last_7_days_opens_them_where_sharing_does():
    floor = naive(2026, 11, 22)

    windows = leaderboard_windows("week", now=utc(2026, 11, 25, 15, 30), zone=NEW_YORK, floor=floor)

    assert windows.start == floor
    assert windows.shortened is True
    assert windows.prev_start == windows.prev_end == floor


def test_a_guest_ceiling_never_lets_a_window_end_past_it():
    now = utc(2026, 11, 25, 15, 30)

    windows = leaderboard_windows("day", now=now, zone=timezone.utc, ceiling=naive(2026, 11, 25, 12))

    assert windows.end == naive(2026, 11, 25, 12)
    assert windows.prev_end <= windows.end


def test_all_time_reaches_back_to_the_epoch_and_has_nothing_before_it_to_compare():
    now = utc(2026, 11, 25, 15, 30)

    windows = span_windows("all", now=now, zone=LONDON)

    assert (windows.start, windows.end) == (naive(1970, 1, 1), naive(2026, 11, 25, 15, 30))
    assert windows.prev_start == windows.prev_end == windows.start
    assert windows.comparable and not windows.shortened


def test_a_guest_sees_all_time_only_inside_the_shared_window():
    now = utc(2026, 11, 25, 15, 30)

    windows = span_windows(
        "all", now=now, zone=timezone.utc, floor=naive(2026, 11, 25), ceiling=naive(2026, 11, 25, 12)
    )

    assert (windows.start, windows.end) == (naive(2026, 11, 25), naive(2026, 11, 25, 12))
    assert windows.prev_start == windows.prev_end


def test_every_other_span_keeps_its_own_windows():
    now = utc(2026, 11, 25, 15, 30)

    assert span_windows("week", now=now, zone=LONDON) == leaderboard_windows("week", now=now, zone=LONDON)


def test_windows_need_an_aware_instant():
    with pytest.raises(ValueError):
        leaderboard_windows("today", now=datetime(2026, 11, 25, 12), zone=timezone.utc)


def test_today_withholds_the_trend_when_the_same_time_yesterday_was_skipped():
    # Berlin skipped 02:00 to 03:00 on 29 March 2026. At 02:30 on the 30th both windows happen to
    # be two and a half hours long, but "02:30 yesterday" never existed.
    windows = leaderboard_windows("today", now=utc(2026, 3, 30, 0, 30), zone=BERLIN)

    assert windows.end - windows.start == windows.prev_end - windows.prev_start
    assert windows.comparable is False
    assert windows.mismatch == "clock_change"


def test_today_withholds_the_trend_when_the_same_time_yesterday_happened_twice():
    # Berlin repeated 02:00 to 03:00 on 25 October 2026; 02:30 on the 26th has two yesterdays.
    windows = leaderboard_windows("today", now=utc(2026, 10, 26, 1, 30), zone=BERLIN)

    assert windows.end - windows.start == windows.prev_end - windows.prev_start
    assert windows.mismatch == "clock_change"


def test_today_compares_again_once_yesterdays_time_was_ordinary():
    windows = leaderboard_windows("today", now=utc(2026, 3, 31, 10, 0), zone=BERLIN)

    assert windows.mismatch is None


def test_a_guest_cut_names_the_shared_window_and_a_clock_change_names_the_clock():
    floor = naive(2026, 11, 26)
    cut = leaderboard_windows("today", now=utc(2026, 11, 26, 2, 0), zone=NEW_YORK, floor=floor)
    both = leaderboard_windows("today", now=utc(2026, 3, 29, 9, 0), zone=LONDON, floor=naive(2026, 3, 29))

    assert cut.mismatch == "shared_window"
    assert both.mismatch == "clock_change"


def test_part_of_a_sealed_day_in_a_window_cuts_it():
    # Yesterday so far, 00:00 to 12:00 UTC, takes in half of a sealed day.
    sealed = {date(2026, 11, 24)}

    assert sealed_history_cuts(naive(2026, 11, 24), naive(2026, 11, 24, 12), sealed, timezone.utc, totals_count=True)


def test_a_whole_sealed_day_inside_a_window_is_counted_from_its_total():
    sealed = {date(2026, 11, 20)}

    assert not sealed_history_cuts(
        naive(2026, 11, 18, 9), naive(2026, 11, 25, 9), sealed, timezone.utc, totals_count=True
    )


def test_a_whole_sealed_day_cuts_a_window_that_takes_no_totals():
    # London's 25-hour 25 October holds all of Lagos's 25 October (UTC+1, from 23:00 on the 24th).
    windows = leaderboard_windows("today", now=utc(2026, 10, 25, 23, 30), zone=LONDON)
    sealed = {date(2026, 10, 25)}

    assert not sealed_history_cuts(windows.start, windows.end, sealed, LAGOS, totals_count=True)
    assert sealed_history_cuts(windows.start, windows.end, sealed, LAGOS, totals_count=False)


def test_a_sealed_day_outside_a_window_does_not_cut_it():
    sealed = {date(2026, 11, 20)}

    assert not sealed_history_cuts(naive(2026, 11, 24), naive(2026, 11, 25), sealed, timezone.utc, totals_count=False)


def test_custom_past_range_uses_local_day_bounds_and_preceding_calendar_days():
    now = utc(2026, 11, 25, 15, 30)

    windows = span_windows(
        "custom",
        now=now,
        zone=NEW_YORK,
        start_date=date(2026, 11, 10),
        end_date=date(2026, 11, 14),
    )

    # 5 calendar days in New York (EST = UTC-5): Nov 10 05:00 UTC through Nov 15 05:00 UTC.
    assert windows.start == naive(2026, 11, 10, 5, 0)
    assert windows.end == naive(2026, 11, 15, 5, 0)
    assert windows.reported_end == naive(2026, 11, 15, 4, 59, 59, 999999)
    # Previous 5 calendar days: Nov 5 through Nov 9.
    assert windows.prev_start == naive(2026, 11, 5, 5, 0)
    assert windows.prev_end == naive(2026, 11, 10, 5, 0)
    assert windows.comparable is True
    assert windows.shortened is False


def test_custom_single_past_day_compares_with_the_day_before():
    now = utc(2026, 11, 25, 15, 30)

    windows = span_windows(
        "custom",
        now=now,
        zone=timezone.utc,
        start_date=date(2026, 11, 20),
        end_date=date(2026, 11, 20),
    )

    assert windows.start == naive(2026, 11, 20, 0, 0)
    assert windows.end == naive(2026, 11, 21, 0, 0)
    assert windows.reported_end == naive(2026, 11, 20, 23, 59, 59, 999999)
    assert windows.prev_start == naive(2026, 11, 19, 0, 0)
    assert windows.prev_end == naive(2026, 11, 20, 0, 0)
    assert windows.comparable is True


def test_custom_range_ending_today_caps_end_at_now_and_compares_preceding_days():
    now = utc(2026, 11, 15, 14, 30)

    windows = span_windows(
        "custom",
        now=now,
        zone=timezone.utc,
        start_date=date(2026, 11, 1),
        end_date="today",
    )

    assert windows.start == naive(2026, 11, 1, 0, 0)
    assert windows.end == naive(2026, 11, 15, 14, 30)
    assert windows.reported_end == naive(2026, 11, 15, 14, 30)
    # Preceding 15 calendar days: Oct 17 .. Oct 31.
    assert windows.prev_start == naive(2026, 10, 17, 0, 0)
    assert windows.prev_end == naive(2026, 11, 1, 0, 0)
    assert windows.comparable is True
    assert windows.shortened is False


def test_custom_single_day_today_matches_today_span():
    now = utc(2026, 11, 25, 15, 30)

    custom = span_windows("custom", now=now, zone=NEW_YORK, start_date="today", end_date="today")
    today = span_windows("today", now=now, zone=NEW_YORK)

    assert custom == today


@pytest.mark.parametrize(
    ("start_date", "end_date"),
    [
        (None, None),
        (date(2026, 11, 1), None),
        (None, date(2026, 11, 10)),
        (date(2026, 11, 15), date(2026, 11, 10)),
    ],
)
def test_custom_span_rejects_missing_or_inverted_dates(start_date: date | None, end_date: date | None):
    now = utc(2026, 11, 25, 15, 30)

    with pytest.raises(CustomWindowError):
        span_windows("custom", now=now, zone=timezone.utc, start_date=start_date, end_date=end_date)


def test_custom_span_clamps_to_guest_floor_and_marks_shortened():
    now = utc(2026, 11, 25, 15, 30)
    floor = naive(2026, 11, 18, 0, 0)

    windows = span_windows(
        "custom",
        now=now,
        zone=timezone.utc,
        start_date=date(2026, 11, 1),
        end_date=date(2026, 11, 25),
        floor=floor,
    )

    assert windows.start == floor
    assert windows.end == naive(2026, 11, 25, 15, 30)
    assert windows.prev_start >= floor
    assert windows.shortened is True
    assert windows.mismatch == "shared_window"


def test_custom_span_entirely_before_guest_floor_collapses_to_empty():
    now = utc(2026, 11, 25, 15, 30)
    floor = naive(2026, 11, 18, 0, 0)

    windows = span_windows(
        "custom",
        now=now,
        zone=timezone.utc,
        start_date=date(2026, 11, 1),
        end_date=date(2026, 11, 5),
        floor=floor,
    )

    assert windows.start == floor
    assert windows.end == floor
    assert windows.reported_end == floor
    assert windows.prev_start == windows.prev_end == floor
    assert windows.shortened is True
    assert windows.mismatch == "shared_window"


@pytest.mark.parametrize(
    ("start_date", "end_date", "expected"),
    [
        (date(2026, 11, 10), date(2026, 11, 10), "hour"),
        (date(2026, 11, 1), date(2026, 11, 2), "day"),
        (date(2026, 9, 1), date(2026, 11, 29), "day"),  # 90 days
        (date(2026, 8, 31), date(2026, 11, 29), "month"),  # 91 days
    ],
)
def test_custom_timeline_bucket_granularity(start_date: date, end_date: date, expected: str):
    now = utc(2026, 11, 29, 12, 0)
    assert custom_timeline_bucket(start_date, end_date, now=now, zone=timezone.utc) == expected


@pytest.mark.parametrize(("now", "zone"), CLOCKS)
def test_a_rolling_day_is_the_exact_24_hours_to_now_and_the_24_before_them(now: datetime, zone: tzinfo):
    windows = leaderboard_windows("day", now=now, zone=zone, rolling=True)

    end = now.replace(tzinfo=None)
    assert (windows.start, windows.end) == (end - timedelta(days=1), end)
    assert (windows.prev_start, windows.prev_end) == (end - timedelta(days=2), end - timedelta(days=1))


@pytest.mark.parametrize("span", ["today", "week", "month"])
def test_rolling_changes_no_other_span(span: str):
    now = utc(2026, 11, 25, 15, 30)

    assert leaderboard_windows(span, now=now, zone=LONDON, rolling=True) == leaderboard_windows(
        span, now=now, zone=LONDON
    )
