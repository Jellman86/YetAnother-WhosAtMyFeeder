"""How often limit sweeps really run, and what they keep, driven through the service's own loop (#1388)."""

import asyncio
from pathlib import Path
import threading
from unittest.mock import patch

import pytest
import pytest_asyncio

from app.config import settings
from app.database import get_db
from app.services import media_cache as cache_module
from app.services import media_storage_service as storage_module
from app.services.media_storage_service import LIMIT_SWEEP_INTERVAL_SECONDS, MediaStorageService

pytestmark = pytest.mark.usefixtures("history_pool")

MEBIBYTE = 1024 * 1024
TICKS_IN_THREE_HOURS = 36
REAL_SCAN = MediaStorageService._scan_inventory


class Clock:
    def __init__(self) -> None:
        self.now = 10_000.0

    def __call__(self) -> float:
        return self.now


class AsyncioWithFakeSleep:
    """asyncio as the service module sees it, with only its own sleep replaced."""

    def __init__(self, sleep) -> None:
        self.sleep = sleep

    def __getattr__(self, name: str):
        return getattr(asyncio, name)


@pytest.fixture
def clock(monkeypatch) -> Clock:
    fake = Clock()
    monkeypatch.setattr(storage_module, "_monotonic", fake)
    return fake


@pytest_asyncio.fixture
async def cache(tmp_path, monkeypatch):
    for name in ("SNAPSHOTS_DIR", "CLIPS_DIR", "PREVIEWS_DIR"):
        directory = tmp_path / name.lower()
        directory.mkdir()
        monkeypatch.setattr(cache_module, name, directory)
    # Its own lock, so a test that waits for it cannot bind the shared one to this test's event loop.
    media = cache_module.MediaCacheService()
    monkeypatch.setattr(cache_module, "media_cache", media)
    monkeypatch.setattr(settings.media_cache, "per_species_maximum", 0)
    monkeypatch.setattr(settings.media_cache, "max_size_mb", 0)
    MediaStorageService._meta_event_id_cache.clear()
    MediaStorageService._manual_selection_cache.clear()
    async with get_db() as db:
        await db.execute("DELETE FROM detections")
        await db.commit()
    yield media
    MediaStorageService._meta_event_id_cache.clear()
    MediaStorageService._manual_selection_cache.clear()


async def seed_visits(*visits: tuple[str, str]) -> None:
    async with get_db() as db:
        await db.executemany(
            """
            INSERT INTO detections (
                frigate_event, camera_name, detection_time, detection_index, score,
                display_name, category_name, scientific_name, is_hidden, manual_tagged
            )
            VALUES (?, 'cam1', ?, 1, 0.9, 'European Robin', 'European Robin', 'European Robin', 0, 0)
            """,
            visits,
        )
        await db.commit()


def sparse_file(path: Path, size: int) -> Path:
    """A file that weighs ``size`` bytes without writing them."""
    with path.open("wb") as handle:
        handle.truncate(size)
    return path


def sweeps_take(monkeypatch, clock: Clock, seconds: float, *, fails: bool = False) -> list[float]:
    """Make every cache walk last ``seconds`` on the fake clock; returns the time each one began."""
    began: list[float] = []

    def timed_scan(cls):
        began.append(clock.now)
        clock.now += seconds
        if fails:
            raise OSError(5, "Input/output error")
        return REAL_SCAN()

    monkeypatch.setattr(MediaStorageService, "_scan_inventory", classmethod(timed_scan))
    return began


async def run_loop(service: MediaStorageService, clock: Clock, monkeypatch, *, ticks: int, between_ticks=None) -> None:
    """Run the service's real loop for ``ticks`` ticks. Work before each sweep takes a few milliseconds."""
    real_mtimes = service._cache_dir_mtimes
    done = 0

    def measured_mtimes():
        clock.now += 0.003
        return real_mtimes()

    async def fake_sleep(seconds: float) -> None:
        nonlocal done
        done += 1
        if done >= ticks:
            raise asyncio.CancelledError()
        clock.now += seconds
        if between_ticks is not None:
            await between_ticks(done)

    monkeypatch.setattr(service, "_cache_dir_mtimes", measured_mtimes)
    monkeypatch.setattr(storage_module, "asyncio", AsyncioWithFakeSleep(fake_sleep))
    with pytest.raises(asyncio.CancelledError):
        await service._loop()


@pytest.mark.asyncio
async def test_fast_sweeps_with_steady_writes_run_on_every_five_minute_tick(cache, clock, monkeypatch):
    monkeypatch.setattr(settings.media_cache, "per_species_maximum", 1500)
    began = sweeps_take(monkeypatch, clock, 0.4)

    async def a_bird_visits(tick: int) -> None:
        cache.record_cache_write(2048)

    await run_loop(MediaStorageService(), clock, monkeypatch, ticks=21, between_ticks=a_bird_visits)

    assert len(began) == 21
    assert all(290 < later - earlier < 310 for earlier, later in zip(began, began[1:]))


@pytest.mark.asyncio
@pytest.mark.parametrize(("sweep_seconds", "expected_sweeps"), [(24.0, 4), (92.0, 3)])
async def test_a_full_cache_with_steady_writes_keeps_the_backoff_and_stays_near_its_limit(
    cache, clock, monkeypatch, sweep_seconds, expected_sweeps
):
    limit = 100 * MEBIBYTE
    photo = 20 * 1024
    old = [f"old-{index:02d}" for index in range(60)]
    await seed_visits(
        *((event_id, f"2026-06-01 09:{index:02d}:00") for index, event_id in enumerate(old)),
        ("large", "2026-06-01 10:00:00"),
    )
    for event_id in old:
        sparse_file(cache_module.SNAPSHOTS_DIR / f"{event_id}.jpg", photo)
    sparse_file(cache_module.SNAPSHOTS_DIR / "large.jpg", limit - 60 * photo)
    monkeypatch.setattr(settings.media_cache, "max_size_mb", 100)
    began = sweeps_take(monkeypatch, clock, sweep_seconds)
    sizes: list[int] = []

    async def a_bird_visits(tick: int) -> None:
        event_id = f"new-{tick:02d}"
        await seed_visits((event_id, f"2026-06-02 09:{tick:02d}:00"))
        await cache.cache_snapshot(event_id, b"p" * photo)
        sizes.append(sum(path.stat().st_size for path in cache_module.SNAPSHOTS_DIR.iterdir()))

    await run_loop(MediaStorageService(), clock, monkeypatch, ticks=TICKS_IN_THREE_HOURS, between_ticks=a_bird_visits)

    assert len(began) == expected_sweeps
    assert max(sizes) > limit, "the cache must have been full for this to prove anything"
    assert max(sizes) <= limit + limit // 50
    assert not (cache_module.SNAPSHOTS_DIR / "old-00.jpg").exists()
    assert (cache_module.SNAPSHOTS_DIR / "large.jpg").exists()


@pytest.mark.asyncio
async def test_a_full_cache_is_checked_early_once_writes_pass_the_growth_floor(cache, clock, monkeypatch):
    await seed_visits(("old", "2026-06-01 09:00:00"), ("large", "2026-06-01 10:00:00"))
    sparse_file(cache_module.SNAPSHOTS_DIR / "old.jpg", 3 * MEBIBYTE)
    sparse_file(cache_module.SNAPSHOTS_DIR / "large.jpg", 97 * MEBIBYTE)
    monkeypatch.setattr(settings.media_cache, "max_size_mb", 100)
    began = sweeps_take(monkeypatch, clock, 24.0)

    async def a_busy_feeder(tick: int) -> None:
        event_id = f"new-{tick}"
        await seed_visits((event_id, f"2026-06-02 09:{tick:02d}:00"))
        await cache.cache_snapshot(event_id, b"p" * MEBIBYTE)

    await run_loop(MediaStorageService(), clock, monkeypatch, ticks=3, between_ticks=a_busy_feeder)

    # Two mebibytes is 2% of this limit, reached on the second tick rather than after 48 minutes.
    assert len(began) == 2
    assert not (cache_module.SNAPSHOTS_DIR / "old.jpg").exists()


@pytest.mark.asyncio
async def test_a_sweep_that_keeps_failing_backs_off_like_a_slow_one(cache, clock, monkeypatch):
    monkeypatch.setattr(settings.media_cache, "max_size_mb", 100)
    began = sweeps_take(monkeypatch, clock, 24.0, fails=True)

    await run_loop(MediaStorageService(), clock, monkeypatch, ticks=TICKS_IN_THREE_HOURS)

    assert len(began) == 4


@pytest.mark.asyncio
async def test_a_sweep_that_fails_at_once_is_tried_again_on_the_next_tick(cache, clock, monkeypatch):
    await seed_visits(("old", "2026-06-01 09:00:00"), ("new", "2026-06-01 10:00:00"))
    for event_id in ("old", "new"):
        sparse_file(cache_module.SNAPSHOTS_DIR / f"{event_id}.jpg", 1024)
    monkeypatch.setattr(settings.media_cache, "per_species_maximum", 1)
    service = MediaStorageService()
    with monkeypatch.context() as broken:
        sweeps_take(broken, clock, 0.1, fails=True)
        with pytest.raises(OSError):
            await service._run_scheduled_tick(now=clock.now)

    clock.now = 10_000.0 + LIMIT_SWEEP_INTERVAL_SECONDS
    recovered = await service._run_scheduled_tick(now=clock.now)

    assert recovered is not None and recovered["visits_evicted"] == 1
    assert (cache_module.SNAPSHOTS_DIR / "new.jpg").exists()


@pytest.mark.asyncio
async def test_a_sidecar_that_cannot_be_opened_keeps_its_visit_and_does_not_stop_the_sweep(cache, monkeypatch):
    snapshots, clips = cache_module.SNAPSHOTS_DIR, cache_module.CLIPS_DIR
    await seed_visits(("stuck", "2026-06-01 08:00:00"), ("old", "2026-06-01 09:00:00"), ("new", "2026-06-01 10:00:00"))
    for event_id in ("stuck", "old", "new", "unknown-owner"):
        sparse_file(snapshots / f"{event_id}.jpg", 1024)
    sparse_file(clips / "stuck.mp4", 1024)
    sparse_file(snapshots / "gone.jpg", 1024)
    for event_id in ("stuck", "unknown-owner"):
        # A link to itself fails to open for every user, including root in a container.
        sidecar = snapshots / f"{event_id}.jpg.meta.json"
        sidecar.symlink_to(sidecar.name)
    monkeypatch.setattr(settings.media_cache, "per_species_maximum", 1)

    result = await MediaStorageService().enforce_limits()

    assert result["visits_evicted"] == 1
    assert result["orphan_snapshots_deleted"] == 1
    assert not (snapshots / "old.jpg").exists()
    assert not (snapshots / "gone.jpg").exists()
    for kept in (snapshots / "stuck.jpg", clips / "stuck.mp4", snapshots / "unknown-owner.jpg", snapshots / "new.jpg"):
        assert kept.exists(), kept.name


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["enforce_limits", "recover_orphaned_media"])
async def test_a_sidecar_that_cannot_be_read_never_makes_its_photo_an_orphan(cache, monkeypatch, operation):
    snapshots = cache_module.SNAPSHOTS_DIR
    await seed_visits(("live-visit", "2026-06-01 09:00:00"))
    photo = sparse_file(snapshots / "another-name.jpg", 1024)
    sidecar = snapshots / "another-name.jpg.meta.json"
    sidecar.write_text('{"event_id": "live-visit"}', encoding="utf-8")
    monkeypatch.setattr(settings.media_cache, "per_species_maximum", 10)
    real_read_text = Path.read_text

    def read_text(path, *args, **kwargs):
        if path.name == sidecar.name:
            raise PermissionError(13, "Permission denied")
        return real_read_text(path, *args, **kwargs)

    service = MediaStorageService()
    with monkeypatch.context() as unreadable:
        unreadable.setattr(Path, "read_text", read_text)
        await getattr(service, operation)()
    assert photo.exists() and sidecar.exists()

    # The guess made from the file name must not outlive the read error.
    await getattr(service, operation)()
    assert photo.exists() and sidecar.exists()
    assert set(MediaStorageService._scan_inventory().files) == {"live-visit"}


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [0, 10])
async def test_a_set_aside_photo_goes_back_on_the_next_tick_even_when_the_sweep_is_skipped(
    cache, clock, monkeypatch, limit
):
    await seed_visits(("robin", "2026-06-01 09:00:00"))
    monkeypatch.setattr(settings.media_cache, "per_species_maximum", limit)
    service = MediaStorageService()
    assert await service._run_scheduled_tick(now=clock.now) is not None

    photo = cache_module.SNAPSHOTS_DIR / "robin.jpg"
    photo.with_name(f".{photo.name}.{'a' * 32}.ageing.tmp").write_bytes(b"photo")
    monkeypatch.setattr(cache, "_set_aside_pending", {photo})
    returned_under_lock: list[bool] = []
    real_return = cache.return_age_staged_files

    async def returning():
        returned_under_lock.append(cache.housekeeping_lock.locked())
        return await real_return()

    monkeypatch.setattr(cache, "return_age_staged_files", returning)

    # Reported slow, so the sweep itself stays in its backoff.
    if service._last_limit_sweep is not None:
        object.__setattr__(service._last_limit_sweep, "duration_seconds", 30.0)
    clock.now += LIMIT_SWEEP_INTERVAL_SECONDS
    assert await service._run_scheduled_tick(now=clock.now) is None

    assert photo.read_bytes() == b"photo"
    assert cache.set_aside_pending_count == 0
    assert returned_under_lock == [True]

    clock.now += LIMIT_SWEEP_INTERVAL_SECONDS
    await service._run_scheduled_tick(now=clock.now)
    assert returned_under_lock == [True], "nothing is walked once every photo is back"


@pytest.mark.asyncio
async def test_waiting_for_another_cleanup_is_not_counted_as_sweep_time(cache, clock, monkeypatch):
    monkeypatch.setattr(settings.media_cache, "per_species_maximum", 10)
    began = sweeps_take(monkeypatch, clock, 0.4)
    service = MediaStorageService()
    tick = clock.now

    with patch.object(storage_module.log, "warning") as warning:
        async with cache.housekeeping_lock:
            sweep = asyncio.create_task(service._run_scheduled_tick(now=tick))
            while not cache.housekeeping_lock._waiters:
                await asyncio.sleep(0)
            clock.now += 40.0
        await sweep

    assert not [call for call in warning.call_args_list if "Slow media storage sweep" in call.args[0]]
    cache.record_cache_write(2048)
    clock.now = tick + LIMIT_SWEEP_INTERVAL_SECONDS
    await service._run_scheduled_tick(now=clock.now)
    assert len(began) == 2, "a fast sweep that had to wait keeps the five-minute pace"


@pytest.mark.asyncio
async def test_waiting_for_another_cleanup_does_not_make_orphan_recovery_look_slow(cache, clock):
    service = MediaStorageService()
    with patch.object(storage_module.log, "warning") as warning:
        async with cache.housekeeping_lock:
            recovery = asyncio.create_task(service.recover_orphaned_media())
            while not cache.housekeeping_lock._waiters:
                await asyncio.sleep(0)
            clock.now += 40.0
        await recovery
    assert not [call for call in warning.call_args_list if "Slow media storage sweep" in call.args[0]]


@pytest.mark.asyncio
async def test_a_limit_raised_during_the_scan_is_the_one_enforced(cache, monkeypatch):
    await seed_visits(("old", "2026-06-01 09:00:00"), ("new", "2026-06-01 10:00:00"))
    for event_id in ("old", "new"):
        sparse_file(cache_module.SNAPSHOTS_DIR / f"{event_id}.jpg", 1024)
    monkeypatch.setattr(settings.media_cache, "per_species_maximum", 1)

    def owner_raises_the_limit(cls):
        settings.media_cache.per_species_maximum = 5
        return REAL_SCAN()

    monkeypatch.setattr(MediaStorageService, "_scan_inventory", classmethod(owner_raises_the_limit))

    result = await MediaStorageService().enforce_limits()

    assert result["visits_evicted"] == 0
    assert (cache_module.SNAPSHOTS_DIR / "old.jpg").exists()


@pytest.mark.asyncio
async def test_visit_owners_are_worked_out_off_the_event_loop(cache, monkeypatch):
    await seed_visits(("robin", "2026-06-01 09:00:00"))
    await cache.cache_snapshot("robin", b"photo")
    threads: set[int] = set()
    real_owners = cache_module.possible_cache_owners

    def recording(event_id, paths):
        threads.add(threading.get_ident())
        return real_owners(event_id, paths)

    monkeypatch.setattr(cache_module, "possible_cache_owners", recording)

    visits, _files, owners, _protected = await MediaStorageService()._weigh_cached_visits()

    assert [visit.event_id for visit in visits] == ["robin"]
    assert owners == {"robin": {"robin"}}
    assert threads and threading.get_ident() not in threads


async def _in_two_chunks(data: bytes):
    yield data[:700]
    yield data[700:]


CLIP = b"v" * 2000


@pytest.mark.parametrize(
    ("write", "expected"),
    [
        (lambda media: media.cache_clip("one", CLIP), 2000),
        (lambda media: media.cache_clip_streaming("one", _in_two_chunks(CLIP)), 2000),
        (lambda media: media.cache_recording_clip("one", CLIP), 2000),
        (lambda media: media.cache_recording_clip_streaming("one", _in_two_chunks(CLIP)), 2000),
        (lambda media: media.cache_preview_assets("one", b"s" * 900, '{"n": 1}'), 908),
    ],
    ids=["clip", "streamed clip", "full clip", "streamed full clip", "preview"],
)
@pytest.mark.asyncio
async def test_every_bird_cache_write_counts_towards_waking_a_check(cache, monkeypatch, write, expected):
    # The test bytes are not a video, so only their measured length is made up.
    monkeypatch.setattr(cache_module, "_clip_duration_seconds", lambda _path: 12.0)
    before = cache.write_generation, cache.bytes_written_total
    assert await write(cache)
    assert (cache.write_generation, cache.bytes_written_total) == (before[0] + 1, before[1] + expected)
