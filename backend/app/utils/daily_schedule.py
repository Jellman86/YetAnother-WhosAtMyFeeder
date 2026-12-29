"""A job that runs once a day at a wall-clock time the owner chose."""

from datetime import datetime, time, timedelta, timezone, tzinfo

# Later than this, the host slept or the process stalled through the time. A heavy job then waits
# for the next day instead of landing in the middle of the feeder's busy hours.
MAX_LATENESS = timedelta(minutes=15)


def next_daily_run(run_at: str, *, now: datetime, zone: tzinfo) -> datetime:
    """The first ``HH:MM`` in ``zone`` strictly after ``now``, in UTC.

    A time the clocks skip runs an hour later by the clock, and one they repeat runs at its first
    occurrence, so each calendar day has exactly one run.
    """
    clock = time.fromisoformat(run_at)
    today = now.astimezone(zone).date()
    run = datetime.combine(today, clock, tzinfo=zone).astimezone(timezone.utc)
    if run > now:
        return run
    return datetime.combine(today + timedelta(days=1), clock, tzinfo=zone).astimezone(timezone.utc)


class DailySchedule:
    """Decides, each time it is asked, whether the day's run is due."""

    def __init__(self, run_at: str, *, now: datetime, zone: tzinfo) -> None:
        self._run_at = run_at
        self._zone = zone
        self.due = next_daily_run(run_at, now=now, zone=zone)

    def take_due(self, run_at: str, *, now: datetime) -> bool:
        """Whether to run now, given the time currently saved. A due run is handed out once."""
        if run_at != self._run_at:
            self._run_at = run_at
            self.due = next_daily_run(run_at, now=now, zone=self._zone)
            return False
        if now < self.due:
            return False
        lateness = now - self.due
        self.due = next_daily_run(run_at, now=now, zone=self._zone)
        return lateness <= MAX_LATENESS
