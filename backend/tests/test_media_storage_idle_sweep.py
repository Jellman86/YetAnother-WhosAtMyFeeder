"""Idle media storage sweeps must not walk the whole cache every 5 minutes when limits are off (#1293)."""

import asyncio
from datetime import datetime
from unittest.mock import patch

import pytest
import pytest_asyncio

from app.config import settings
from app.database import get_db
from app.services import media_cache as cache_module
from app.services import media_storage_service as storage_module
from app.services.media_storage_service import (
    LIMIT_SWEEP_INTERVAL_SECONDS,
    ORPHAN_RECOVERY_INTERVAL_SECONDS,
    SLOW_SWEEP_WARN_SECONDS,
    MediaStorageService,
)

pytestmark = pytest.mark.usefixtures("history_pool")


@pytest_asyncio.fixture
async def isolated_cache(tmp_path, monkeypatch):
    snapshots = tmp_path / "snapshots"
    clips = tmp_path / "clips"
    previews = tmp_path / "previews"
    for directory in (snapshots, clips, previews):
        directory.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(cache_module, "SNAPSHOTS_DIR", snapshots)
    monkeypatch.setattr(cache_module, "CLIPS_DIR", clips)
    monkeypatch.setattr(cache_module, "PREVIEWS_DIR", previews)
    monkeypatch.setattr(settings.media_cache, "per_species_maximum", 0)
    monkeypatch.setattr(settings.media_cache, "max_size_mb", 0)
    async with get_db() as db:
        await db.execute("DELETE FROM detections")
        await db.commit()
    return snapshots, clips, previews


async def _seed_detection(event_id: str, species: str = "European Robin", detected_at: str | None = None) -> None:
    at = detected_at or datetime(2026, 6, 1, 10, 0, 0).strftime("%Y-%m-%d %H:%M:%S")
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO detections (
                frigate_event, camera_name, detection_time, detection_index, score,
                display_name, category_name, scientific_name, is_hidden, manual_tagged
            )
            VALUES (?, 'cam1', ?, 1, 0.9, ?, ?, ?, 0, 0)
            """,
            (event_id, at, species, species, species),
        )
        await db.commit()


@pytest.mark.asyncio
async def test_limits_disabled_loop_skips_redundant_scans_until_hourly_orphan_cadence(isolated_cache, monkeypatch):
    snapshots, _, _ = isolated_cache
    await _seed_detection("keep-1")
    (snapshots / "keep-1.jpg").write_bytes(b"live-image")
    (snapshots / "orphan-1.jpg").write_bytes(b"stale-orphan")

    clock = [1_000.0]
    monkeypatch.setattr(storage_module, "_monotonic", lambda: clock[0])

    service = MediaStorageService()
    scan_calls = 0
    real_orphan_inventory = service._orphan_inventory

    def counting_orphan_inventory(valid_ids):
        nonlocal scan_calls
        scan_calls += 1
        return real_orphan_inventory(valid_ids)

    monkeypatch.setattr(service, "_orphan_inventory", counting_orphan_inventory)

    # First scheduled tick after startup runs orphan recovery once.
    first = await service._run_scheduled_tick(now=clock[0])
    assert first is not None
    assert first["snapshots_deleted"] == 1
    assert not (snapshots / "orphan-1.jpg").exists()
    assert (snapshots / "keep-1.jpg").exists()
    assert scan_calls == 1

    # Intermediate 5-minute ticks skip scanning completely while limits stay disabled.
    (snapshots / "orphan-2.jpg").write_bytes(b"later-orphan")
    for _ in range(11):
        clock[0] += LIMIT_SWEEP_INTERVAL_SECONDS
        skipped = await service._run_scheduled_tick(now=clock[0])
        assert skipped is None
    assert scan_calls == 1
    assert (snapshots / "orphan-2.jpg").exists()

    # Once the hourly orphan recovery interval elapses, recovery runs again.
    clock[0] = 1_000.0 + ORPHAN_RECOVERY_INTERVAL_SECONDS
    hourly = await service._run_scheduled_tick(now=clock[0])
    assert hourly is not None
    assert hourly["snapshots_deleted"] == 1
    assert not (snapshots / "orphan-2.jpg").exists()
    assert scan_calls == 2


@pytest.mark.asyncio
async def test_toggling_limits_on_enforces_on_the_next_scheduled_tick(isolated_cache, monkeypatch):
    snapshots, _, _ = isolated_cache
    await _seed_detection("old-1", detected_at="2026-06-01 09:00:00")
    await _seed_detection("new-1", detected_at="2026-06-01 10:00:00")
    (snapshots / "old-1.jpg").write_bytes(b"x" * 1024)
    (snapshots / "new-1.jpg").write_bytes(b"y" * 1024)

    clock = [2_000.0]
    monkeypatch.setattr(storage_module, "_monotonic", lambda: clock[0])

    service = MediaStorageService()
    # Startup tick runs orphan recovery only; limits are disabled.
    await service._run_scheduled_tick(now=clock[0])
    assert (snapshots / "old-1.jpg").exists()

    # Owner turns on per-species limit; the very next 5-minute tick enforces it.
    monkeypatch.setattr(settings.media_cache, "per_species_maximum", 1)
    clock[0] += LIMIT_SWEEP_INTERVAL_SECONDS
    enforced = await service._run_scheduled_tick(now=clock[0])
    assert enforced is not None
    assert enforced["visits_evicted"] == 1
    assert not (snapshots / "old-1.jpg").exists()
    assert (snapshots / "new-1.jpg").exists()


@pytest.mark.asyncio
async def test_enforce_limits_reuses_single_inventory_pass_when_limits_enabled(isolated_cache, monkeypatch):
    snapshots, clips, _ = isolated_cache
    await _seed_detection("old-1", detected_at="2026-06-01 09:00:00")
    await _seed_detection("new-1", detected_at="2026-06-01 10:00:00")
    (snapshots / "old-1.jpg").write_bytes(b"a" * 2048)
    (clips / "old-1.mp4").write_bytes(b"b" * 2048)
    (snapshots / "new-1.jpg").write_bytes(b"c" * 2048)
    (snapshots / "orphan-gone.jpg").write_bytes(b"d" * 1024)
    monkeypatch.setattr(settings.media_cache, "per_species_maximum", 1)

    service = MediaStorageService()
    inventory_calls = 0
    real_inventory = service._scan_inventory

    def counting_inventory():
        nonlocal inventory_calls
        inventory_calls += 1
        return real_inventory()

    monkeypatch.setattr(service, "_scan_inventory", counting_inventory)

    result = await service.enforce_limits()

    assert result["orphan_snapshots_deleted"] == 1
    assert result["visits_evicted"] == 1
    assert inventory_calls == 1, "enforce_limits must reuse its inventory pass instead of re-walking the cache"
    assert not (snapshots / "orphan-gone.jpg").exists()
    assert not (snapshots / "old-1.jpg").exists()
    assert not (clips / "old-1.mp4").exists()
    assert (snapshots / "new-1.jpg").exists()


@pytest.mark.asyncio
async def test_explicit_enforce_limits_still_runs_orphan_recovery_when_limits_disabled(isolated_cache):
    snapshots, _, _ = isolated_cache
    await _seed_detection("keep-1")
    (snapshots / "keep-1.jpg").write_bytes(b"live")
    (snapshots / "orphan-explicit.jpg").write_bytes(b"orphan")

    service = MediaStorageService()
    result = await service.enforce_limits()

    assert result["orphan_snapshots_deleted"] == 1
    assert result["visits_evicted"] == 0
    assert not (snapshots / "orphan-explicit.jpg").exists()
    assert (snapshots / "keep-1.jpg").exists()


@pytest.mark.asyncio
async def test_loop_uses_monotonic_cadence_without_drifting_past_interval(isolated_cache, monkeypatch):
    clock = [5_000.0]
    slept: list[float] = []
    monkeypatch.setattr(storage_module, "_monotonic", lambda: clock[0])

    service = MediaStorageService()

    async def slow_tick(now=None):
        # Simulate a tick that took 12 seconds to execute.
        clock[0] += 12.0
        return None

    async def fake_sleep(seconds: float):
        slept.append(seconds)
        if len(slept) >= 2:
            raise asyncio.CancelledError()
        clock[0] += seconds

    monkeypatch.setattr(service, "_run_scheduled_tick", slow_tick)
    monkeypatch.setattr(storage_module.asyncio, "sleep", fake_sleep)

    with pytest.raises(asyncio.CancelledError):
        await service._loop()

    assert slept == [LIMIT_SWEEP_INTERVAL_SECONDS - 12.0, LIMIT_SWEEP_INTERVAL_SECONDS - 12.0]


@pytest.mark.asyncio
async def test_slow_sweep_logs_structured_warning(isolated_cache, monkeypatch):
    snapshots, _, _ = isolated_cache
    await _seed_detection("keep-1")
    (snapshots / "keep-1.jpg").write_bytes(b"live")

    times = iter([100.0, 100.0 + SLOW_SWEEP_WARN_SECONDS + 1.5, 100.0 + SLOW_SWEEP_WARN_SECONDS + 1.5])
    monkeypatch.setattr(storage_module, "_monotonic", lambda: next(times))

    service = MediaStorageService()
    with patch.object(storage_module.log, "warning") as warn_mock:
        await service.enforce_limits()

    warn_calls = [call for call in warn_mock.call_args_list if call.args and "Slow media storage sweep" in call.args[0]]
    assert len(warn_calls) == 1
    kwargs = warn_calls[0].kwargs
    assert kwargs["operation"] == "enforce_limits"
    assert kwargs["duration_seconds"] >= SLOW_SWEEP_WARN_SECONDS


@pytest.mark.asyncio
async def test_inventory_scandir_resolves_sidecar_metadata_and_skips_hidden_and_temp_files(isolated_cache):
    snapshots, clips, previews = isolated_cache
    (snapshots / "evt-1.jpg").write_bytes(b"1234")
    (snapshots / "evt-1_thumb.jpg").write_bytes(b"12")
    (snapshots / ".hidden.jpg").write_bytes(b"should-ignore")
    (snapshots / "evt-1.jpg.tmp").write_bytes(b"should-ignore")
    (snapshots / "variant_file.jpg").write_bytes(b"12345")
    (snapshots / "variant_file.jpg.meta.json").write_text('{"event_id": "evt-meta"}', encoding="utf-8")
    (clips / "evt-1.mp4").write_bytes(b"123456")
    (previews / "evt-1_preview.jpg").write_bytes(b"123")

    scan = MediaStorageService._scan_inventory()
    sizes, files = scan.sizes, scan.files

    assert set(sizes) == {"evt-1", "evt-meta"}
    assert sizes["evt-1"] == 4 + 2 + 6 + 3
    meta_len = (snapshots / "variant_file.jpg.meta.json").stat().st_size
    assert sizes["evt-meta"] == 5 + meta_len
    assert len(files["evt-1"]) == 4
    assert len(files["evt-meta"]) == 2


@pytest.mark.asyncio
async def test_orphan_recovery_skips_live_sidecars_and_protects_sidecar_remapped_visits(isolated_cache):
    snapshots, _, _ = isolated_cache
    await _seed_detection("keep-1")
    await _seed_detection("evt-meta")

    # Live visit files: filename owner is already in valid_ids, so sidecar must never be read.
    (snapshots / "keep-1.jpg").write_bytes(b"live-image")
    (snapshots / "keep-1.jpg.meta.json").write_text('{"event_id": "keep-1"}', encoding="utf-8")

    # Variant filename whose sidecar points to a live visit: sidecar IS read and protects both files.
    (snapshots / "variant_live.jpg").write_bytes(b"remapped-live")
    (snapshots / "variant_live.jpg.meta.json").write_text('{"event_id": "evt-meta"}', encoding="utf-8")

    # True orphan with sidecar: sidecar IS read and both files are removed.
    (snapshots / "variant_orphan.jpg").write_bytes(b"dead-image")
    (snapshots / "variant_orphan.jpg.meta.json").write_text('{"event_id": "evt-gone"}', encoding="utf-8")

    # Hidden leftovers collected in the same single directory pass.
    staged = snapshots / f".old-gone.jpg.{'a' * 32}.evicting.tmp"
    staged.write_bytes(b"staged-bytes")
    kept_orphan = snapshots / f".dead-kept.jpg.{'b' * 32}.kept.tmp"
    kept_orphan.write_bytes(b"kept-bytes")

    MediaStorageService._meta_event_id_cache.clear()
    sidecar_reads: list[str] = []
    real_event_id = cache_module.read_cache_file_event_id

    def counting_event_id(path):
        sidecar_reads.append(path.name)
        return real_event_id(path)

    service = MediaStorageService()
    with patch.object(cache_module, "read_cache_file_event_id", counting_event_id):
        stats = await service.recover_orphaned_media()

    assert not any(name.startswith("keep-1") for name in sidecar_reads)
    assert {"variant_live.jpg.meta.json", "variant_orphan.jpg.meta.json"} <= set(sidecar_reads)
    assert (snapshots / "keep-1.jpg").exists()
    assert (snapshots / "keep-1.jpg.meta.json").exists()
    assert (snapshots / "variant_live.jpg").exists()
    assert (snapshots / "variant_live.jpg.meta.json").exists()
    assert not (snapshots / "variant_orphan.jpg").exists()
    assert not (snapshots / "variant_orphan.jpg.meta.json").exists()
    assert not staged.exists()
    assert not kept_orphan.exists()
    assert stats["snapshots_deleted"] == 3
    assert stats["bytes_freed"] > 0


@pytest.mark.asyncio
async def test_slow_limit_sweep_backs_off_instead_of_rescanning_every_five_minutes(isolated_cache, monkeypatch):
    snapshots, _, _ = isolated_cache
    await _seed_detection("visit-1", detected_at="2026-06-01 09:00:00")
    await cache_module.media_cache.cache_snapshot("visit-1", b"x" * 4096)
    monkeypatch.setattr(settings.media_cache, "max_size_mb", 56320)
    monkeypatch.setattr(settings.media_cache, "per_species_maximum", 1500)

    clock = [10_000.0]
    sweep_durations = iter([25.0, 0.5, 0.5])
    monkeypatch.setattr(storage_module, "_monotonic", lambda: clock[0])

    service = MediaStorageService()
    scan_calls = 0
    real_inventory = service._scan_inventory

    def timed_inventory():
        nonlocal scan_calls
        scan_calls += 1
        clock[0] += next(sweep_durations)
        return real_inventory()

    monkeypatch.setattr(service, "_scan_inventory", timed_inventory)

    # Startup sweep runs and takes 25 s -> 25 * 120 = 3000 s (50 min) backoff.
    with patch.object(storage_module.log, "warning") as warn_mock:
        first = await service._run_scheduled_tick(now=clock[0])
    assert first is not None
    assert scan_calls == 1
    slow_warns = [call for call in warn_mock.call_args_list if call.args and "Slow media storage sweep" in call.args[0]]
    assert len(slow_warns) == 1
    assert slow_warns[0].kwargs["next_sweep_after_seconds"] == 3000.0

    # Routine daytime writes well below the 55 GiB limit must NOT force 5-minute rescans.
    for tick in range(1, 10):
        await _seed_detection(f"day-{tick}", detected_at=f"2026-06-01 10:{tick:02d}:00")
        await cache_module.media_cache.cache_snapshot(f"day-{tick}", b"y" * 2048)
        tick_now = 10_000.0 + tick * LIMIT_SWEEP_INTERVAL_SECONDS
        clock[0] = tick_now
        assert await service._run_scheduled_tick(now=tick_now) is None
    assert scan_calls == 1

    # At 50 minutes (3000 s), the adaptive interval elapses and the sweep runs.
    clock[0] = 10_000.0 + 3000.0
    second = await service._run_scheduled_tick(now=clock[0])
    assert second is not None
    assert scan_calls == 2

    # Because the second sweep was fast (0.5 s), a new write returns to 5-minute pacing.
    await _seed_detection("fast-next", detected_at="2026-06-01 11:00:00")
    await cache_module.media_cache.cache_snapshot("fast-next", b"z" * 2048)
    clock[0] = 10_000.0 + 3000.0 + LIMIT_SWEEP_INTERVAL_SECONDS
    third = await service._run_scheduled_tick(now=clock[0])
    assert third is not None
    assert scan_calls == 3


@pytest.mark.asyncio
async def test_idle_limit_sweep_skips_redundant_five_minute_scans_until_hourly_cadence(isolated_cache, monkeypatch):
    snapshots, _, _ = isolated_cache
    await _seed_detection("keep-1", detected_at="2026-06-01 09:00:00")
    await cache_module.media_cache.cache_snapshot("keep-1", b"a" * 2048)
    monkeypatch.setattr(settings.media_cache, "per_species_maximum", 10)

    clock = [20_000.0]
    monkeypatch.setattr(storage_module, "_monotonic", lambda: clock[0])

    service = MediaStorageService()
    scan_calls = 0
    real_inventory = service._scan_inventory

    def counting_inventory():
        nonlocal scan_calls
        scan_calls += 1
        return real_inventory()

    monkeypatch.setattr(service, "_scan_inventory", counting_inventory)

    first = await service._run_scheduled_tick(now=clock[0])
    assert first is not None
    assert scan_calls == 1

    # Delete the DB row without touching cache files to verify the hourly pass still catches orphans.
    async with get_db() as db:
        await db.execute("DELETE FROM detections WHERE frigate_event = 'keep-1'")
        await db.commit()

    # With no new cache writes, intermediate 5-minute ticks skip scanning.
    for tick in range(1, 12):
        clock[0] = 20_000.0 + tick * LIMIT_SWEEP_INTERVAL_SECONDS
        assert await service._run_scheduled_tick(now=clock[0]) is None
    assert scan_calls == 1
    assert (snapshots / "keep-1.jpg").exists()

    # At the hourly cadence, the sweep runs and removes the orphan.
    clock[0] = 20_000.0 + ORPHAN_RECOVERY_INTERVAL_SECONDS
    hourly = await service._run_scheduled_tick(now=clock[0])
    assert hourly is not None
    assert hourly["orphan_snapshots_deleted"] == 1
    assert not (snapshots / "keep-1.jpg").exists()
    assert scan_calls == 2


@pytest.mark.asyncio
async def test_slow_limit_sweep_wakes_immediately_on_limit_tightening(isolated_cache, monkeypatch):
    snapshots, _, _ = isolated_cache
    await _seed_detection("old-1", detected_at="2026-06-01 09:00:00")
    await _seed_detection("new-1", detected_at="2026-06-01 10:00:00")
    await cache_module.media_cache.cache_snapshot("old-1", b"a" * 2048)
    await cache_module.media_cache.cache_snapshot("new-1", b"b" * 2048)
    monkeypatch.setattr(settings.media_cache, "max_size_mb", 56320)
    monkeypatch.setattr(settings.media_cache, "per_species_maximum", 1500)

    clock = [30_000.0]
    monkeypatch.setattr(storage_module, "_monotonic", lambda: clock[0])

    service = MediaStorageService()
    real_inventory = service._scan_inventory

    def slow_first_inventory():
        clock[0] += 40.0
        return real_inventory()

    monkeypatch.setattr(service, "_scan_inventory", slow_first_inventory)

    # First sweep takes 40 s (capped at 60 min backoff).
    await service._run_scheduled_tick(now=clock[0])
    assert (snapshots / "old-1.jpg").exists()

    # Owner tightens per-species cap -> very next 5-minute tick enforces immediately.
    monkeypatch.setattr(settings.media_cache, "per_species_maximum", 1)
    clock[0] = 30_000.0 + LIMIT_SWEEP_INTERVAL_SECONDS
    enforced = await service._run_scheduled_tick(now=clock[0])
    assert enforced is not None
    assert enforced["visits_evicted"] == 1
    assert not (snapshots / "old-1.jpg").exists()
    assert (snapshots / "new-1.jpg").exists()


@pytest.mark.asyncio
async def test_slow_limit_sweep_wakes_early_when_writes_reach_byte_budget(isolated_cache, monkeypatch):
    snapshots, _, _ = isolated_cache
    await _seed_detection("old-1", detected_at="2026-06-01 09:00:00")
    with (snapshots / "old-1.jpg").open("wb") as old_photo:
        old_photo.truncate(97 * 1024 * 1024)
    monkeypatch.setattr(settings.media_cache, "max_size_mb", 100)
    monkeypatch.setattr(settings.media_cache, "per_species_maximum", 0)

    clock = [40_000.0]
    monkeypatch.setattr(storage_module, "_monotonic", lambda: clock[0])

    service = MediaStorageService()
    real_inventory = service._scan_inventory

    def slow_inventory():
        clock[0] += 20.0
        return real_inventory()

    monkeypatch.setattr(service, "_scan_inventory", slow_inventory)

    # First sweep takes 20 s -> 40-minute adaptive backoff. The 3 MiB left is more than the 2 MiB growth floor.
    first = await service._run_scheduled_tick(now=clock[0])
    assert first is not None
    assert first["visits_evicted"] == 0

    # A write past the growth floor but within the space left stays inside backoff.
    await _seed_detection("small-1", detected_at="2026-06-01 09:30:00")
    await cache_module.media_cache.cache_snapshot("small-1", b"b" * 2_500_000)
    clock[0] = 40_000.0 + LIMIT_SWEEP_INTERVAL_SECONDS
    assert await service._run_scheduled_tick(now=clock[0]) is None

    # The next write fills the space left -> the next 5-minute tick wakes early and evicts old-1.
    await _seed_detection("big-1", detected_at="2026-06-01 10:00:00")
    await cache_module.media_cache.cache_snapshot("big-1", b"c" * 1_000_000)
    clock[0] = 40_000.0 + 2 * LIMIT_SWEEP_INTERVAL_SECONDS
    woke = await service._run_scheduled_tick(now=clock[0])
    assert woke is not None
    assert woke["visits_evicted"] == 1
    assert not (snapshots / "old-1.jpg").exists()
    assert (snapshots / "big-1.jpg").exists()


@pytest.mark.asyncio
async def test_disabling_then_reenabling_same_limit_enforces_on_next_tick(isolated_cache, monkeypatch):
    snapshots, _, _ = isolated_cache
    await _seed_detection("v-1", detected_at="2026-06-01 09:00:00")
    await cache_module.media_cache.cache_snapshot("v-1", b"a" * 2048)
    monkeypatch.setattr(settings.media_cache, "per_species_maximum", 1)

    clock = [50_000.0]
    monkeypatch.setattr(storage_module, "_monotonic", lambda: clock[0])
    service = MediaStorageService()
    await service._run_scheduled_tick(now=clock[0])

    # Disable limits, tick once, add a second visit, then re-enable the exact same cap.
    monkeypatch.setattr(settings.media_cache, "per_species_maximum", 0)
    clock[0] += LIMIT_SWEEP_INTERVAL_SECONDS
    await service._run_scheduled_tick(now=clock[0])

    await _seed_detection("v-2", detected_at="2026-06-01 10:00:00")
    await cache_module.media_cache.cache_snapshot("v-2", b"b" * 2048)
    monkeypatch.setattr(settings.media_cache, "per_species_maximum", 1)
    clock[0] += LIMIT_SWEEP_INTERVAL_SECONDS
    enforced = await service._run_scheduled_tick(now=clock[0])
    assert enforced is not None
    assert enforced["visits_evicted"] == 1
    assert not (snapshots / "v-1.jpg").exists()
    assert (snapshots / "v-2.jpg").exists()


@pytest.mark.asyncio
async def test_enforce_limits_uses_single_scandir_per_directory_and_avoids_rereading_unchanged_sidecars(
    isolated_cache, monkeypatch
):
    snapshots, clips, previews = isolated_cache
    for idx in range(3):
        event_id = f"visit-{idx}"
        await _seed_detection(event_id, detected_at=f"2026-06-01 09:0{idx}:00")
        await cache_module.media_cache.cache_snapshot(event_id, b"p" * 2048)
        await cache_module.media_cache.cache_thumbnail(event_id, b"t" * 512)
    await cache_module.media_cache.replace_snapshot("visit-1", b"chosen" * 500, manual_selection=True)
    monkeypatch.setattr(settings.media_cache, "per_species_maximum", 10)
    monkeypatch.setattr(settings.media_cache, "max_size_mb", 100)

    MediaStorageService._meta_event_id_cache.clear()
    service = MediaStorageService()
    # First sweep warms the sidecar caches.
    await service.enforce_limits()

    scandir_dirs: list[str] = []
    real_scandir = storage_module.os.scandir

    def counting_scandir(path):
        scandir_dirs.append(str(path))
        return real_scandir(path)

    manual_checks = 0
    real_has_manual = cache_module.has_manual_snapshot_selection

    def counting_has_manual(event_id):
        nonlocal manual_checks
        manual_checks += 1
        return real_has_manual(event_id)

    monkeypatch.setattr(storage_module.os, "scandir", counting_scandir)
    monkeypatch.setattr(cache_module.os, "scandir", counting_scandir)
    monkeypatch.setattr(cache_module, "has_manual_snapshot_selection", counting_has_manual)

    await service.enforce_limits()

    assert scandir_dirs == [str(snapshots), str(clips), str(previews)]
    assert manual_checks == 0


@pytest.mark.asyncio
async def test_enforce_limits_recovers_age_staged_leftovers_found_in_single_pass(isolated_cache, monkeypatch):
    snapshots, _, _ = isolated_cache
    await _seed_detection("staged-old", detected_at="2026-06-01 09:00:00")
    await _seed_detection("staged-new", detected_at="2026-06-01 10:00:00")
    (snapshots / f".staged-old.jpg.{'a' * 32}.ageing.tmp").write_bytes(b"old-photo")
    (snapshots / "staged-new.jpg").write_bytes(b"new-photo")
    monkeypatch.setattr(settings.media_cache, "per_species_maximum", 1)

    result = await MediaStorageService().enforce_limits()

    # The interrupted age-staged file is restored first, then weighed and evicted by the species cap.
    assert result["visits_evicted"] == 1
    assert not (snapshots / "staged-old.jpg").exists()
    assert not list(snapshots.glob("*.ageing.tmp"))
    assert (snapshots / "staged-new.jpg").exists()


@pytest.mark.asyncio
async def test_loop_caps_tick_sleep_when_base_limit_interval_is_raised(isolated_cache, monkeypatch):
    clock = [6_000.0]
    slept: list[float] = []
    monkeypatch.setattr(storage_module, "_monotonic", lambda: clock[0])

    service = MediaStorageService()
    service.limit_sweep_interval_seconds = 1800.0

    async def fast_tick(now=None):
        clock[0] += 1.0
        return None

    async def fake_sleep(seconds: float):
        slept.append(seconds)
        if len(slept) >= 2:
            raise asyncio.CancelledError()
        clock[0] += seconds

    monkeypatch.setattr(service, "_run_scheduled_tick", fast_tick)
    monkeypatch.setattr(storage_module.asyncio, "sleep", fake_sleep)

    with pytest.raises(asyncio.CancelledError):
        await service._loop()

    assert slept == [299.0, 299.0]
