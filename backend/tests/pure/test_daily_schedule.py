"""The daily unknown analysis runs at the owner's wall-clock time, never because of a restart (#1357)."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.utils.daily_schedule import DailySchedule, next_daily_run

MOSCOW = ZoneInfo("Europe/Moscow")
LONDON = ZoneInfo("Europe/London")
UTC = timezone.utc


def test_next_run_is_later_today_when_the_time_has_not_passed():
    now = datetime(2026, 12, 25, 1, 0, tzinfo=MOSCOW)
    assert next_daily_run("02:30", now=now, zone=MOSCOW) == datetime(2026, 12, 25, 2, 30, tzinfo=MOSCOW)


def test_next_run_is_tomorrow_when_the_container_starts_after_the_time():
    now = datetime(2026, 12, 25, 11, 7, tzinfo=MOSCOW)
    assert next_daily_run("02:30", now=now, zone=MOSCOW) == datetime(2026, 12, 26, 2, 30, tzinfo=MOSCOW)


def test_next_run_is_strictly_after_now():
    now = datetime(2026, 12, 25, 2, 30, tzinfo=MOSCOW)
    assert next_daily_run("02:30", now=now, zone=MOSCOW) == datetime(2026, 12, 26, 2, 30, tzinfo=MOSCOW)


def test_the_day_is_the_zones_day_not_utcs():
    # 22:30 UTC on the 25th is already 01:30 on the 26th in Moscow.
    now = datetime(2026, 12, 25, 22, 30, tzinfo=UTC)
    assert next_daily_run("02:00", now=now, zone=MOSCOW) == datetime(2026, 12, 25, 23, 0, tzinfo=UTC)


def test_a_time_the_clocks_skip_still_runs_once_that_day():
    # 01:30 does not exist in London on 29 March 2026.
    before = datetime(2026, 3, 28, 12, 0, tzinfo=UTC)
    run = next_daily_run("01:30", now=before, zone=LONDON)
    assert run == datetime(2026, 3, 29, 1, 30, tzinfo=UTC)
    assert next_daily_run("01:30", now=run, zone=LONDON) == datetime(2026, 3, 30, 0, 30, tzinfo=UTC)


def test_a_time_the_clocks_repeat_runs_once_that_day():
    # 01:30 happens twice in London on 25 October 2026.
    run = next_daily_run("01:30", now=datetime(2026, 10, 24, 12, 0, tzinfo=UTC), zone=LONDON)
    assert run == datetime(2026, 10, 25, 0, 30, tzinfo=UTC)
    assert next_daily_run("01:30", now=run, zone=LONDON) == datetime(2026, 10, 26, 1, 30, tzinfo=UTC)


def test_schedule_fires_once_at_the_time_and_then_waits_a_day():
    start = datetime(2026, 12, 25, 1, 59, tzinfo=UTC)
    schedule = DailySchedule("02:00", now=start, zone=UTC)

    assert schedule.take_due("02:00", now=start) is False
    assert schedule.take_due("02:00", now=start + timedelta(minutes=1)) is True
    assert schedule.take_due("02:00", now=start + timedelta(minutes=2)) is False
    assert schedule.take_due("02:00", now=start + timedelta(days=1, minutes=1)) is True


def test_a_restart_after_the_time_does_not_run_the_missed_batch():
    schedule = DailySchedule("02:00", now=datetime(2026, 12, 25, 11, 7, tzinfo=UTC), zone=UTC)
    assert schedule.take_due("02:00", now=datetime(2026, 12, 25, 11, 8, tzinfo=UTC)) is False


@pytest.mark.parametrize("saved, runs_at", [("12:30", (25, 12, 30)), ("09:00", (26, 9, 0))])
def test_a_time_changed_while_running_takes_effect_without_a_restart(saved, runs_at):
    now = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
    schedule = DailySchedule("02:00", now=now, zone=UTC)

    assert schedule.take_due(saved, now=now) is False
    assert schedule.due == datetime(2026, 12, *runs_at, tzinfo=UTC)


def test_a_host_that_slept_through_the_time_waits_for_the_next_day():
    schedule = DailySchedule("02:00", now=datetime(2026, 12, 25, 1, 0, tzinfo=UTC), zone=UTC)
    woke = datetime(2026, 12, 25, 9, 0, tzinfo=UTC)

    assert schedule.take_due("02:00", now=woke) is False
    assert schedule.due == datetime(2026, 12, 26, 2, 0, tzinfo=UTC)
