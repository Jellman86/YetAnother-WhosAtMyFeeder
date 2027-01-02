from app.services.media_storage_policy import (
    CachedVisit,
    LimitSweepSnapshot,
    decide_limit_sweep,
    select_media_evictions,
)


def visits():
    return [
        CachedVisit("old", "robin", "2026-01-01", 100),
        CachedVisit("new", "robin", "2026-01-03", 100),
        CachedVisit("favorite", "robin", "2026-01-02", 500, True),
        CachedVisit("tit", "tit", "2026-01-01", 100),
    ]


def test_species_cap_keeps_newest_and_exempts_favorites():
    assert select_media_evictions(visits(), per_species_maximum=1, max_bytes=0) == ["old"]


def test_byte_budget_cannot_delete_favorites_even_when_they_exceed_it():
    assert set(select_media_evictions(visits(), per_species_maximum=0, max_bytes=200)) == {"old", "new", "tit"}


def test_active_visit_is_protected_from_eviction():
    assert "old" not in select_media_evictions(
        visits(), per_species_maximum=1, max_bytes=1, protected_event_ids={"old"}
    )


def test_disabled_limits_leave_media_unchanged():
    assert select_media_evictions(visits(), per_species_maximum=0, max_bytes=0) == []


def test_keep_photo_evicts_non_photo_media_and_skips_when_already_photo_only():
    items = [
        CachedVisit("old-confirmed-photo-only", "tit", "2026-01-01", 80, keep_photo=True, photo_bytes=80),
        CachedVisit("mid-confirmed-with-clip", "tit", "2026-01-02", 500, keep_photo=True, photo_bytes=80),
        CachedVisit("new-ordinary", "tit", "2026-01-03", 500),
    ]
    # Photo-only confirmed visit has nothing left to evict and does not eat a species cap slot.
    assert select_media_evictions(items, per_species_maximum=1, max_bytes=0) == ["mid-confirmed-with-clip"]


def test_held_visit_takes_no_place_in_its_species_cap_and_loses_only_extras_to_the_byte_budget():
    items = [
        CachedVisit("published", "tit", "2026-01-01", 300),
        CachedVisit("held", "tit", "2026-01-02", 500, photo_bytes=100, held_for_review=True),
    ]
    assert select_media_evictions(items, per_species_maximum=1, max_bytes=0) == []
    # 800 bytes against 100: the held visit gives up its extras and keeps its 100-byte photo.
    assert select_media_evictions(items, per_species_maximum=0, max_bytes=100) == ["published", "held"]
    assert items[1].evictable_bytes == 400


def test_byte_budget_subtracts_only_evictable_bytes_for_keep_photo_visits():
    items = [
        CachedVisit("confirmed-old", "tit", "2026-01-01", 500, keep_photo=True, photo_bytes=100),
        CachedVisit("ordinary-mid", "tit", "2026-01-02", 300),
        CachedVisit("ordinary-new", "tit", "2026-01-03", 300),
    ]
    # Total is 1100; budget is 650. Trimming confirmed-old frees 400 (leaving 100 photo),
    # bringing remaining to 700 > 650, so ordinary-mid (300) must also be evicted -> 400 <= 650.
    assert select_media_evictions(items, per_species_maximum=0, max_bytes=650) == ["confirmed-old", "ordinary-mid"]


def test_byte_budget_skips_photo_only_keep_photo_visits_without_evicting_them():
    items = [
        CachedVisit("confirmed-photo-only", "tit", "2026-01-01", 300, keep_photo=True, photo_bytes=300),
        CachedVisit("ordinary-new", "tit", "2026-01-02", 200),
    ]
    assert select_media_evictions(items, per_species_maximum=0, max_bytes=250) == ["ordinary-new"]


def _snapshot(
    *,
    started: float = 1000.0,
    duration: float = 0.5,
    max_size_mb: int = 56320,
    per_species_maximum: int = 1500,
    total_bytes_after: int | None = 32 * 1024 * 1024 * 1024,
    write_generation: int = 10,
    bytes_written: int = 1000,
    dir_mtimes: tuple[int | None, ...] = (1, 2, 3, 4),
) -> LimitSweepSnapshot:
    return LimitSweepSnapshot(
        started_monotonic=started,
        duration_seconds=duration,
        max_size_mb=max_size_mb,
        per_species_maximum=per_species_maximum,
        total_bytes_after=total_bytes_after,
        write_generation_at_start=write_generation,
        bytes_written_at_start=bytes_written,
        dir_mtimes_after=dir_mtimes,
    )


def test_limit_sweep_runs_initially_when_no_prior_sweep_exists():
    decision = decide_limit_sweep(
        now=1000.0,
        last=None,
        max_size_mb=56320,
        per_species_maximum=1500,
        current_write_generation=0,
        current_bytes_written=0,
        current_dir_mtimes=(1, 2, 3, 4),
    )
    assert decision.should_run is True
    assert decision.reason == "initial_sweep"


def test_limit_sweep_keeps_base_five_minute_cadence_after_fast_sweep_with_writes():
    last = _snapshot(started=1000.0, duration=0.4, write_generation=10, bytes_written=1000)
    too_soon = decide_limit_sweep(
        now=1200.0,
        last=last,
        max_size_mb=56320,
        per_species_maximum=1500,
        current_write_generation=11,
        current_bytes_written=5000,
        current_dir_mtimes=(1, 2, 3, 4),
    )
    assert too_soon.should_run is False

    due = decide_limit_sweep(
        now=1300.0,
        last=last,
        max_size_mb=56320,
        per_species_maximum=1500,
        current_write_generation=11,
        current_bytes_written=5000,
        current_dir_mtimes=(1, 2, 3, 4),
    )
    assert due.should_run is True
    assert due.reason == "interval_elapsed"
    assert due.effective_interval_seconds == 300.0


def test_limit_sweep_skips_idle_ticks_until_hourly_cadence():
    last = _snapshot(started=1000.0, duration=0.2, write_generation=10, dir_mtimes=(1, 2, 3, 4))
    idle_skip = decide_limit_sweep(
        now=1000.0 + 3300.0,
        last=last,
        max_size_mb=56320,
        per_species_maximum=1500,
        current_write_generation=10,
        current_bytes_written=1000,
        current_dir_mtimes=(1, 2, 3, 4),
    )
    assert idle_skip.should_run is False
    assert idle_skip.reason == "idle_no_writes"
    assert idle_skip.effective_interval_seconds == 3600.0

    hourly = decide_limit_sweep(
        now=1000.0 + 3600.0,
        last=last,
        max_size_mb=56320,
        per_species_maximum=1500,
        current_write_generation=10,
        current_bytes_written=1000,
        current_dir_mtimes=(1, 2, 3, 4),
    )
    assert hourly.should_run is True
    assert hourly.reason == "idle_interval_elapsed"


def test_limit_sweep_backs_off_proportionally_after_slow_sweep_up_to_one_hour():
    # 5 s -> 600 s (10 min); 24 s -> 2880 s (48 min); 30 s and 92 s -> capped at 3600 s (60 min)
    for duration, expected_interval in ((5.0, 600.0), (15.0, 1800.0), (24.0, 2880.0), (30.0, 3600.0), (92.0, 3600.0)):
        last = _snapshot(started=1000.0, duration=duration, write_generation=10, bytes_written=1000)
        skipped = decide_limit_sweep(
            now=1000.0 + expected_interval - 1.0,
            last=last,
            max_size_mb=56320,
            per_species_maximum=1500,
            current_write_generation=15,
            current_bytes_written=1000 + 5_000_000,
            current_dir_mtimes=(9, 2, 3, 4),
        )
        assert skipped.should_run is False
        assert skipped.reason == "adaptive_backoff"
        assert skipped.effective_interval_seconds == expected_interval

        due = decide_limit_sweep(
            now=1000.0 + expected_interval,
            last=last,
            max_size_mb=56320,
            per_species_maximum=1500,
            current_write_generation=15,
            current_bytes_written=1000 + 5_000_000,
            current_dir_mtimes=(9, 2, 3, 4),
        )
        assert due.should_run is True
        assert due.reason == "interval_elapsed"


def test_limit_sweep_wakes_immediately_when_limits_tighten_but_not_when_loosened():
    last = _snapshot(started=1000.0, duration=45.0, max_size_mb=56320, per_species_maximum=1500)
    tightened_size = decide_limit_sweep(
        now=1010.0,
        last=last,
        max_size_mb=20000,
        per_species_maximum=1500,
        current_write_generation=10,
        current_bytes_written=1000,
        current_dir_mtimes=(1, 2, 3, 4),
    )
    assert tightened_size.should_run is True
    assert tightened_size.reason == "limits_tightened"

    tightened_species = decide_limit_sweep(
        now=1010.0,
        last=last,
        max_size_mb=56320,
        per_species_maximum=500,
        current_write_generation=10,
        current_bytes_written=1000,
        current_dir_mtimes=(1, 2, 3, 4),
    )
    assert tightened_species.should_run is True
    assert tightened_species.reason == "limits_tightened"

    loosened = decide_limit_sweep(
        now=1010.0,
        last=last,
        max_size_mb=100000,
        per_species_maximum=3000,
        current_write_generation=10,
        current_bytes_written=1000,
        current_dir_mtimes=(1, 2, 3, 4),
    )
    assert loosened.should_run is False


def test_limit_sweep_wakes_early_when_writes_reach_remaining_byte_headroom():
    max_mb = 2048
    max_bytes = max_mb * 1024 * 1024
    headroom = 100 * 1024 * 1024
    last = _snapshot(
        started=1000.0,
        duration=20.0,
        max_size_mb=max_mb,
        per_species_maximum=0,
        total_bytes_after=max_bytes - headroom,
        write_generation=1,
        bytes_written=500,
    )
    below_headroom = decide_limit_sweep(
        now=1000.0 + 600.0,
        last=last,
        max_size_mb=max_mb,
        per_species_maximum=0,
        current_write_generation=5,
        current_bytes_written=500 + headroom - 1,
        current_dir_mtimes=(9, 2, 3, 4),
    )
    assert below_headroom.should_run is False

    at_headroom = decide_limit_sweep(
        now=1000.0 + 600.0,
        last=last,
        max_size_mb=max_mb,
        per_species_maximum=0,
        current_write_generation=6,
        current_bytes_written=500 + headroom,
        current_dir_mtimes=(9, 2, 3, 4),
    )
    assert at_headroom.should_run is True
    assert at_headroom.reason == "byte_budget_pressure"


def test_limit_sweep_does_not_thrash_when_protected_media_already_exceeds_byte_budget():
    max_mb = 2048
    max_bytes = max_mb * 1024 * 1024
    last = _snapshot(
        started=1000.0,
        duration=20.0,
        max_size_mb=max_mb,
        per_species_maximum=0,
        total_bytes_after=max_bytes + 500 * 1024 * 1024,
        write_generation=1,
        bytes_written=0,
    )
    small_write = decide_limit_sweep(
        now=1000.0 + 600.0,
        last=last,
        max_size_mb=max_mb,
        per_species_maximum=0,
        current_write_generation=2,
        current_bytes_written=5 * 1024 * 1024,
        current_dir_mtimes=(9, 2, 3, 4),
    )
    assert small_write.should_run is False
    assert small_write.reason == "adaptive_backoff"

    large_write = decide_limit_sweep(
        now=1000.0 + 600.0,
        last=last,
        max_size_mb=max_mb,
        per_species_maximum=0,
        current_write_generation=3,
        current_bytes_written=int(max_bytes * 0.10),
        current_dir_mtimes=(9, 2, 3, 4),
    )
    assert large_write.should_run is True
    assert large_write.reason == "byte_budget_pressure"


def test_limit_sweep_respects_base_interval_override_above_one_hour():
    last = _snapshot(started=1000.0, duration=40.0, max_size_mb=0, per_species_maximum=500, write_generation=1)
    before_override = decide_limit_sweep(
        now=1000.0 + 3600.0,
        last=last,
        max_size_mb=0,
        per_species_maximum=500,
        current_write_generation=2,
        current_bytes_written=5000,
        current_dir_mtimes=(9, 2, 3, 4),
        base_interval_seconds=7200.0,
    )
    assert before_override.should_run is False
    assert before_override.effective_interval_seconds == 7200.0

    at_override = decide_limit_sweep(
        now=1000.0 + 7200.0,
        last=last,
        max_size_mb=0,
        per_species_maximum=500,
        current_write_generation=2,
        current_bytes_written=5000,
        current_dir_mtimes=(9, 2, 3, 4),
        base_interval_seconds=7200.0,
    )
    assert at_override.should_run is True


GIB = 1024 * 1024 * 1024


def _decide_under_pressure(last: LimitSweepSnapshot, *, written: int, elapsed: float = 600.0):
    return decide_limit_sweep(
        now=last.started_monotonic + elapsed,
        last=last,
        max_size_mb=last.max_size_mb,
        per_species_maximum=last.per_species_maximum,
        current_write_generation=last.write_generation_at_start + 1,
        current_bytes_written=last.bytes_written_at_start + written,
        current_dir_mtimes=(9, 2, 3, 4),
    )


def test_a_cache_trimmed_to_its_limit_keeps_the_backoff_until_it_grows_by_two_percent():
    # Trimming stops just under the limit, so the space left is a few bytes and any photo would use it up.
    cap = 55 * GIB
    last = _snapshot(duration=24.0, max_size_mb=55 * 1024, per_species_maximum=0, total_bytes_after=cap - 4096)

    ordinary = _decide_under_pressure(last, written=200 * 1024 * 1024)
    assert ordinary.should_run is False
    assert ordinary.reason == "adaptive_backoff"

    assert _decide_under_pressure(last, written=cap // 50 - 1).should_run is False
    grown = _decide_under_pressure(last, written=cap // 50)
    assert grown.should_run is True
    assert grown.reason == "byte_budget_pressure"


def test_protected_media_over_the_limit_uses_the_same_growth_floor_as_a_full_cache():
    cap = 55 * GIB
    over = _snapshot(duration=24.0, max_size_mb=55 * 1024, per_species_maximum=0, total_bytes_after=cap + 3 * GIB)
    assert _decide_under_pressure(over, written=cap // 50 - 1).should_run is False
    assert _decide_under_pressure(over, written=cap // 50).should_run is True


def test_a_busy_full_cache_waits_ten_times_the_last_sweep_before_waking_early():
    cap = 55 * GIB
    last = _snapshot(duration=92.0, max_size_mb=55 * 1024, per_species_maximum=0, total_bytes_after=cap - 4096)
    # 92 s of work earns 920 s of rest, so of the five-minute ticks the fourth is the first allowed.
    assert [
        _decide_under_pressure(last, written=cap // 50, elapsed=tick).should_run for tick in (300, 600, 900, 1200)
    ] == [
        False,
        False,
        False,
        True,
    ]


def test_the_growth_floor_is_never_below_one_mebibyte():
    mebibyte = 1024 * 1024
    last = _snapshot(duration=24.0, max_size_mb=10, per_species_maximum=0, total_bytes_after=10 * mebibyte - 100)
    assert _decide_under_pressure(last, written=mebibyte - 1).should_run is False
    assert _decide_under_pressure(last, written=mebibyte).should_run is True


def test_a_tick_a_hair_before_the_interval_still_counts_as_due():
    last = _snapshot(started=1000.0, duration=0.4)
    due = decide_limit_sweep(
        now=1299.9999,
        last=last,
        max_size_mb=56320,
        per_species_maximum=1500,
        current_write_generation=11,
        current_bytes_written=5000,
        current_dir_mtimes=(1, 2, 3, 4),
    )
    assert due.should_run is True


def test_a_failed_sweep_is_retried_after_its_backoff_and_never_treated_as_idle():
    fast_failure = _snapshot(duration=0.2, total_bytes_after=None)
    slow_failure = _snapshot(duration=24.0, total_bytes_after=None)

    def decide(last: LimitSweepSnapshot, elapsed: float):
        # Nothing was written since: an ordinary sweep would now wait for the hourly pass.
        return decide_limit_sweep(
            now=last.started_monotonic + elapsed,
            last=last,
            max_size_mb=last.max_size_mb,
            per_species_maximum=last.per_species_maximum,
            current_write_generation=last.write_generation_at_start,
            current_bytes_written=last.bytes_written_at_start,
            current_dir_mtimes=last.dir_mtimes_after,
        )

    assert decide(fast_failure, 300.0).should_run is True
    assert decide(slow_failure, 300.0).should_run is False
    assert decide(slow_failure, 2700.0).should_run is False
    assert decide(slow_failure, 2880.0).should_run is True


def test_a_failed_sweep_wakes_early_after_the_growth_floor_because_the_space_left_is_unknown():
    cap = 55 * GIB
    last = _snapshot(duration=24.0, max_size_mb=55 * 1024, per_species_maximum=0, total_bytes_after=None)
    assert _decide_under_pressure(last, written=cap // 50 - 1).should_run is False
    assert _decide_under_pressure(last, written=cap // 50).should_run is True
