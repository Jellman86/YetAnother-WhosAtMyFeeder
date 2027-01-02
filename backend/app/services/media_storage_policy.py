"""Choose cache evictions and pace sweeps without deleting observations, favourites, or kept owner photos."""

from collections import Counter
from dataclasses import dataclass

DEFAULT_LIMIT_SWEEP_INTERVAL_SECONDS = 300.0
DEFAULT_ORPHAN_RECOVERY_INTERVAL_SECONDS = 3600.0
DEFAULT_MAX_ADAPTIVE_SWEEP_INTERVAL_SECONDS = 3600.0
DEFAULT_SLOW_SWEEP_THRESHOLD_SECONDS = 5.0
# Keep background limit sweeps below ~0.83% wall-time duty cycle once a sweep
# crosses the slow threshold (5 s -> 10 min, 15 s -> 30 min, 30 s+ -> 60 min).
DEFAULT_SWEEP_BACKOFF_MULTIPLIER = 120.0
# Cap duty cycle at <= 10% even when byte-budget pressure wakes a slow host early.
EARLY_WAKE_DURATION_MULTIPLIER = 10.0
# A sweep trims a full cache to just under max_size_mb, so the space left is no guide there: the
# next photo would use it up and wake a slow sweep on every tick. Require this much growth first.
EARLY_WAKE_MIN_GROWTH_FRACTION = 0.02
EARLY_WAKE_MIN_GROWTH_BYTES = 1024 * 1024
# Clock rounding can land a tick a hair before its interval. Counting that as early would skip a
# whole tick and double the gap.
SCHEDULE_ROUNDING_SECONDS = 0.5


@dataclass(frozen=True)
class LimitSweepSnapshot:
    started_monotonic: float
    duration_seconds: float
    max_size_mb: int
    per_species_maximum: int
    # None when the sweep failed: nothing is known about the cache it left behind.
    total_bytes_after: int | None
    write_generation_at_start: int
    bytes_written_at_start: int
    dir_mtimes_after: tuple[int | None, ...]


@dataclass(frozen=True)
class LimitSweepDecision:
    should_run: bool
    reason: str
    effective_interval_seconds: float


def compute_adaptive_limit_sweep_interval(
    *,
    last_duration_seconds: float,
    base_interval_seconds: float = DEFAULT_LIMIT_SWEEP_INTERVAL_SECONDS,
    max_interval_seconds: float = DEFAULT_MAX_ADAPTIVE_SWEEP_INTERVAL_SECONDS,
    slow_threshold_seconds: float = DEFAULT_SLOW_SWEEP_THRESHOLD_SECONDS,
    backoff_multiplier: float = DEFAULT_SWEEP_BACKOFF_MULTIPLIER,
) -> float:
    """Return the pacing interval after a limit sweep of ``last_duration_seconds``."""
    effective_max = max(base_interval_seconds, max_interval_seconds)
    if last_duration_seconds >= slow_threshold_seconds:
        return min(effective_max, max(base_interval_seconds, last_duration_seconds * backoff_multiplier))
    return base_interval_seconds


def decide_limit_sweep(
    *,
    now: float,
    last: LimitSweepSnapshot | None,
    max_size_mb: int,
    per_species_maximum: int,
    current_write_generation: int,
    current_bytes_written: int,
    current_dir_mtimes: tuple[int | None, ...],
    base_interval_seconds: float = DEFAULT_LIMIT_SWEEP_INTERVAL_SECONDS,
    max_interval_seconds: float = DEFAULT_MAX_ADAPTIVE_SWEEP_INTERVAL_SECONDS,
    idle_interval_seconds: float = DEFAULT_ORPHAN_RECOVERY_INTERVAL_SECONDS,
    slow_threshold_seconds: float = DEFAULT_SLOW_SWEEP_THRESHOLD_SECONDS,
    backoff_multiplier: float = DEFAULT_SWEEP_BACKOFF_MULTIPLIER,
) -> LimitSweepDecision:
    """Decide whether a scheduled tick should run a full media limit sweep."""
    if last is None:
        return LimitSweepDecision(True, "initial_sweep", base_interval_seconds)

    byte_limit_tightened = max_size_mb > 0 and (last.max_size_mb == 0 or max_size_mb < last.max_size_mb)
    species_limit_tightened = per_species_maximum > 0 and (
        last.per_species_maximum == 0 or per_species_maximum < last.per_species_maximum
    )
    if byte_limit_tightened or species_limit_tightened:
        return LimitSweepDecision(True, "limits_tightened", base_interval_seconds)

    adaptive_interval = compute_adaptive_limit_sweep_interval(
        last_duration_seconds=last.duration_seconds,
        base_interval_seconds=base_interval_seconds,
        max_interval_seconds=max_interval_seconds,
        slow_threshold_seconds=slow_threshold_seconds,
        backoff_multiplier=backoff_multiplier,
    )
    elapsed = max(0.0, now - last.started_monotonic) + SCHEDULE_ROUNDING_SECONDS
    failed = last.total_bytes_after is None

    cache_modified = (current_write_generation != last.write_generation_at_start) or (
        current_dir_mtimes != last.dir_mtimes_after
    )
    if not cache_modified and not failed:
        idle_interval = max(adaptive_interval, idle_interval_seconds)
        if elapsed >= idle_interval:
            return LimitSweepDecision(True, "idle_interval_elapsed", idle_interval)
        return LimitSweepDecision(False, "idle_no_writes", idle_interval)

    if elapsed >= adaptive_interval:
        return LimitSweepDecision(True, "interval_elapsed", adaptive_interval)

    if max_size_mb > 0:
        max_bytes = max_size_mb * 1024 * 1024
        bytes_written_delta = max(0, current_bytes_written - last.bytes_written_at_start)
        headroom = 0 if last.total_bytes_after is None else max_bytes - last.total_bytes_after
        early_wake_bytes = max(
            headroom,
            int(max_bytes * EARLY_WAKE_MIN_GROWTH_FRACTION),
            EARLY_WAKE_MIN_GROWTH_BYTES,
        )
        early_wake_cooldown = min(
            adaptive_interval,
            max(DEFAULT_LIMIT_SWEEP_INTERVAL_SECONDS, last.duration_seconds * EARLY_WAKE_DURATION_MULTIPLIER),
        )
        if bytes_written_delta >= early_wake_bytes and elapsed >= early_wake_cooldown:
            return LimitSweepDecision(True, "byte_budget_pressure", early_wake_cooldown)

    return LimitSweepDecision(False, "adaptive_backoff", adaptive_interval)


@dataclass(frozen=True)
class CachedVisit:
    event_id: str
    species_key: str
    detected_at: str
    bytes_on_disk: int
    is_favorite: bool = False
    keep_photo: bool = False
    photo_bytes: int = 0
    held_for_review: bool = False

    @property
    def evictable_bytes(self) -> int:
        if self.is_favorite:
            return 0
        if self.keep_photo or self.held_for_review:
            return max(0, self.bytes_on_disk - max(0, self.photo_bytes))
        return max(0, self.bytes_on_disk)


def plan_media_evictions(
    visits: list[CachedVisit],
    *,
    per_species_maximum: int,
    max_bytes: int,
    protected_event_ids: set[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Split evictions into per-species cap evictions and extra byte-budget evictions."""
    protected = protected_event_ids or set()
    newest = sorted(visits, key=lambda visit: (visit.detected_at, visit.event_id), reverse=True)
    counts: Counter[str] = Counter()
    species_evictions: set[str] = set()
    for visit in newest:
        # A held capture is not in the history yet, so it may not push a published one out of its species' limit.
        if visit.is_favorite or visit.held_for_review or visit.event_id in protected:
            continue
        if visit.keep_photo and visit.evictable_bytes <= 0:
            continue
        counts[visit.species_key] += 1
        if per_species_maximum > 0 and counts[visit.species_key] > per_species_maximum:
            species_evictions.add(visit.event_id)
    evictions = set(species_evictions)
    remaining = sum(
        visit.bytes_on_disk - (visit.evictable_bytes if visit.event_id in evictions else 0) for visit in visits
    )
    budget_evictions: set[str] = set()
    if max_bytes > 0:
        for visit in reversed(newest):
            if remaining <= max_bytes:
                break
            if (
                visit.is_favorite
                or visit.event_id in protected
                or visit.event_id in evictions
                or visit.evictable_bytes <= 0
            ):
                continue
            evictions.add(visit.event_id)
            budget_evictions.add(visit.event_id)
            remaining -= visit.evictable_bytes
    oldest_first = [visit.event_id for visit in reversed(newest)]
    return (
        [event_id for event_id in oldest_first if event_id in species_evictions],
        [event_id for event_id in oldest_first if event_id in budget_evictions],
    )


def select_media_evictions(
    visits: list[CachedVisit],
    *,
    per_species_maximum: int,
    max_bytes: int,
    protected_event_ids: set[str] | None = None,
) -> list[str]:
    species_evictions, budget_evictions = plan_media_evictions(
        visits,
        per_species_maximum=per_species_maximum,
        max_bytes=max_bytes,
        protected_event_ids=protected_event_ids,
    )
    evictions = set(species_evictions) | set(budget_evictions)
    newest = sorted(visits, key=lambda visit: (visit.detected_at, visit.event_id), reverse=True)
    return [visit.event_id for visit in reversed(newest) if visit.event_id in evictions]
