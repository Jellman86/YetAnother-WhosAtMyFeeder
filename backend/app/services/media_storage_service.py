"""Periodic orphan recovery and optional cache limits; history and favourite archives remain."""

import asyncio
from collections import defaultdict
from contextlib import AsyncExitStack
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import stat
import threading
import time

import structlog

from app.config import settings
from app.database import get_db
from app.repositories.detection_repository import DetectionRepository
from app.services import media_cache as cache_module
from app.services.garden_media_policy import capture_id_from_eviction_key, eviction_key
from app.services.media_storage_policy import (
    DEFAULT_LIMIT_SWEEP_INTERVAL_SECONDS,
    DEFAULT_MAX_ADAPTIVE_SWEEP_INTERVAL_SECONDS,
    DEFAULT_ORPHAN_RECOVERY_INTERVAL_SECONDS,
    DEFAULT_SLOW_SWEEP_THRESHOLD_SECONDS,
    CachedVisit,
    LimitSweepSnapshot,
    compute_adaptive_limit_sweep_interval,
    decide_limit_sweep,
    plan_media_evictions,
    select_media_evictions,
)
from app.utils.tasks import create_background_task, finish_started_operation

log = structlog.get_logger()

MIN_LIMIT_SWEEP_INTERVAL_SECONDS = 30.0
MAX_LIMIT_SWEEP_INTERVAL_SECONDS = 86400.0


def _configured_limit_sweep_interval_seconds() -> float:
    raw = os.getenv("MEDIA_STORAGE_LIMIT_SWEEP_INTERVAL_SECONDS")
    if raw is None or not raw.strip():
        return DEFAULT_LIMIT_SWEEP_INTERVAL_SECONDS
    try:
        parsed = float(raw.strip())
    except ValueError:
        log.warning(
            "Invalid MEDIA_STORAGE_LIMIT_SWEEP_INTERVAL_SECONDS; using default",
            value=raw,
            default_seconds=DEFAULT_LIMIT_SWEEP_INTERVAL_SECONDS,
        )
        return DEFAULT_LIMIT_SWEEP_INTERVAL_SECONDS
    if not math.isfinite(parsed):
        log.warning(
            "Non-finite MEDIA_STORAGE_LIMIT_SWEEP_INTERVAL_SECONDS; using default",
            value=raw,
            default_seconds=DEFAULT_LIMIT_SWEEP_INTERVAL_SECONDS,
        )
        return DEFAULT_LIMIT_SWEEP_INTERVAL_SECONDS
    return min(MAX_LIMIT_SWEEP_INTERVAL_SECONDS, max(MIN_LIMIT_SWEEP_INTERVAL_SECONDS, parsed))


LIMIT_SWEEP_INTERVAL_SECONDS = _configured_limit_sweep_interval_seconds()
ORPHAN_RECOVERY_INTERVAL_SECONDS = DEFAULT_ORPHAN_RECOVERY_INTERVAL_SECONDS
MAX_ADAPTIVE_SWEEP_INTERVAL_SECONDS = DEFAULT_MAX_ADAPTIVE_SWEEP_INTERVAL_SECONDS
SLOW_SWEEP_WARN_SECONDS = DEFAULT_SLOW_SWEEP_THRESHOLD_SECONDS
# A cache with tens of thousands of sidecars must not peg a core for the whole scan.
META_CACHE_YIELD_EVERY = 5000
META_CACHE_YIELD_SECONDS = 0.001
_EMPTY_CANONICAL_NAMES: frozenset[str] = frozenset()
_monotonic = time.monotonic


@dataclass(frozen=True)
class _InventoryScan:
    sizes: dict[str, int]
    files: dict[str, list[Path]]
    photo_sizes: dict[str, int]
    manual_selected: set[str]
    age_staged: list[Path]
    staged_deletions: list[Path]
    kept_copies: list[Path]


class MediaStorageService:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._last_orphan_recovery_monotonic: float | None = None
        self._last_limit_sweep: LimitSweepSnapshot | None = None
        self.limit_sweep_interval_seconds: float = LIMIT_SWEEP_INTERVAL_SECONDS
        self.orphan_recovery_interval_seconds: float = ORPHAN_RECOVERY_INTERVAL_SECONDS
        self.max_adaptive_sweep_interval_seconds: float = MAX_ADAPTIVE_SWEEP_INTERVAL_SECONDS

    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = create_background_task(self._loop(), name="media_storage_limits")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    @staticmethod
    def _limits_enabled() -> bool:
        options = settings.media_cache
        return bool(options.per_species_maximum or options.max_size_mb)

    @staticmethod
    def _cache_dir_mtimes() -> tuple[int | None, ...]:
        mtimes: list[int | None] = []
        for directory in (
            cache_module.SNAPSHOTS_DIR,
            cache_module.CLIPS_DIR,
            cache_module.PREVIEWS_DIR,
            cache_module.GARDEN_DIR,
        ):
            try:
                mtimes.append(os.stat(directory).st_mtime_ns)
            except OSError:
                mtimes.append(None)
        return tuple(mtimes)

    async def _run_scheduled_tick(self, now: float | None = None) -> dict[str, int] | None:
        current = _monotonic() if now is None else now
        if self._limits_enabled():
            options = settings.media_cache
            media = cache_module.media_cache
            dir_mtimes = await asyncio.to_thread(self._cache_dir_mtimes)
            decision = decide_limit_sweep(
                now=current,
                last=self._last_limit_sweep,
                max_size_mb=options.max_size_mb,
                per_species_maximum=options.per_species_maximum,
                current_write_generation=media.write_generation,
                current_bytes_written=media.bytes_written_total,
                current_dir_mtimes=dir_mtimes,
                base_interval_seconds=self.limit_sweep_interval_seconds,
                max_interval_seconds=self.max_adaptive_sweep_interval_seconds,
                idle_interval_seconds=self.orphan_recovery_interval_seconds,
                slow_threshold_seconds=SLOW_SWEEP_WARN_SECONDS,
            )
            if not decision.should_run:
                log.debug(
                    "Skipping scheduled media storage limit sweep",
                    reason=decision.reason,
                    effective_interval_seconds=round(decision.effective_interval_seconds, 1),
                )
                return None
            return await self.enforce_limits()
        self._last_limit_sweep = None
        if (
            self._last_orphan_recovery_monotonic is None
            or (current - self._last_orphan_recovery_monotonic) >= self.orphan_recovery_interval_seconds
        ):
            return await self.recover_orphaned_media()
        return None

    async def _loop(self) -> None:
        while True:
            tick_started = _monotonic()
            try:
                await self._run_scheduled_tick(now=tick_started)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("Media cache limit sweep failed", error=str(exc))
            elapsed = _monotonic() - tick_started
            # Wake at most every 5 minutes even when limit_sweep_interval_seconds is raised,
            # so limit tightening and byte-budget bursts are noticed promptly.
            tick_interval = min(self.limit_sweep_interval_seconds, DEFAULT_LIMIT_SWEEP_INTERVAL_SECONDS)
            sleep_for = max(0.0, tick_interval - elapsed)
            await asyncio.sleep(sleep_for)

    # Parsed sidecar event ids, kept across sweeps. The key is the sidecar path;
    # the value is (mtime_ns, size, event id). A changed or removed file never matches.
    _meta_event_id_cache: dict[str, tuple[int, int, str]] = {}
    # Parsed canonical photo manual_selection flags, kept across sweeps.
    # Key: sidecar path; value: (mtime_ns, size, ino, manual_selection).
    # Unreadable or corrupt sidecars are never cached so fail-closed stays live.
    _manual_selection_cache: dict[str, tuple[int, int, int, bool]] = {}
    _meta_cache_lock = threading.Lock()
    _inventory_capture = threading.local()

    @staticmethod
    def _meta_cache_key(path: Path) -> str:
        return os.path.normpath(str(path))

    @classmethod
    def _event_id_from_sidecar(
        cls,
        meta_path: Path,
        stat_result: os.stat_result | None,
        cache_snapshot: dict[str, tuple[int, int, str]],
        updated_meta: dict[str, tuple[int, int, str]],
        seen_meta: set[str],
        *,
        cache_key: str | None = None,
    ) -> str:
        """Event id for one sidecar, without re-reading it while mtime and size match."""
        if stat_result is None:
            try:
                stat_result = meta_path.stat()
            except FileNotFoundError:
                return cache_module.cache_file_event_id(meta_path)
        key = cache_key if cache_key is not None else cls._meta_cache_key(meta_path)
        seen_meta.add(key)
        cached = cache_snapshot.get(key)
        if cached is not None and cached[0] == stat_result.st_mtime_ns and cached[1] == stat_result.st_size:
            return cached[2]
        event_id = cache_module.cache_file_event_id(meta_path)
        updated_meta[key] = (stat_result.st_mtime_ns, stat_result.st_size, event_id)
        return event_id

    @classmethod
    def _manual_selection_from_sidecar(
        cls,
        meta_path: Path,
        stat_result: os.stat_result,
        cache_snapshot: dict[str, tuple[int, int, int, bool]],
        updated_cache: dict[str, tuple[int, int, int, bool]],
        seen_keys: set[str],
        *,
        cache_key: str,
    ) -> bool:
        """Read manual_selection for a canonical photo sidecar, failing closed on errors."""
        cached = cache_snapshot.get(cache_key)
        if (
            cached is not None
            and cached[0] == stat_result.st_mtime_ns
            and cached[1] == stat_result.st_size
            and cached[2] == stat_result.st_ino
        ):
            seen_keys.add(cache_key)
            return cached[3]
        try:
            parsed = json.loads(meta_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return False
        except (OSError, ValueError, TypeError):
            return True
        if not isinstance(parsed, dict):
            return True
        selected = bool(parsed.get("manual_selection"))
        seen_keys.add(cache_key)
        updated_cache[cache_key] = (stat_result.st_mtime_ns, stat_result.st_size, stat_result.st_ino, selected)
        return selected

    @classmethod
    def _scan_inventory(cls) -> _InventoryScan:
        """Single-pass cache inventory collecting visit sizes, canonical photo protection, and recovery files."""
        sizes: dict[str, int] = defaultdict(int)
        files: dict[str, list[Path]] = defaultdict(list)
        photo_sizes: dict[str, int] = defaultdict(int)
        manual_selected: set[str] = set()
        age_staged: list[Path] = []
        staged_deletions: list[Path] = []
        kept_copies: list[Path] = []
        seen_meta: set[str] = set()
        seen_manual_meta: set[str] = set()
        processed = 0
        with cls._meta_cache_lock:
            cache_snapshot = dict(cls._meta_event_id_cache)
            manual_cache_snapshot = dict(cls._manual_selection_cache)
        updated_meta: dict[str, tuple[int, int, str]] = {}
        updated_manual_meta: dict[str, tuple[int, int, int, bool]] = {}

        canonical_names: dict[str, frozenset[str]] = {}
        snapshot_entry_names: set[str] = set()
        snapshot_meta_stats: dict[str, os.stat_result] = {}
        snapshot_meta_stat_errors: set[str] = set()
        snapshot_jpg_stats: dict[str, os.stat_result] = {}
        snapshot_jpg_stat_errors: set[str] = set()
        snapshot_norm_dir = os.path.normpath(str(cache_module.SNAPSHOTS_DIR))

        for directory in (cache_module.SNAPSHOTS_DIR, cache_module.CLIPS_DIR, cache_module.PREVIEWS_DIR):
            is_snapshots_dir = directory == cache_module.SNAPSHOTS_DIR
            try:
                with os.scandir(directory) as iterator:
                    entries = list(iterator)
            except FileNotFoundError:
                continue
            norm_dir = os.path.normpath(str(directory))
            # Track sidecar filenames and hidden recovery files up front so each directory is
            # walked once and missing sidecars never incur open() syscalls.
            entry_names: set[str] = set()
            meta_stats: dict[str, os.stat_result] = {}
            meta_stat_errors: set[str] = set()
            for entry in entries:
                name = entry.name
                if name.startswith("."):
                    if cache_module._AGE_STAGED_NAME.fullmatch(name):
                        age_staged.append(Path(entry.path))
                    elif cache_module._STAGED_DELETION_NAME.fullmatch(name):
                        staged_deletions.append(Path(entry.path))
                    elif cache_module._KEPT_BESIDE_NAME.fullmatch(name):
                        kept_copies.append(Path(entry.path))
                    continue
                entry_names.add(name)
                if not name.endswith(".meta.json"):
                    continue
                try:
                    st = entry.stat()
                except FileNotFoundError:
                    continue
                except OSError:
                    meta_stat_errors.add(name)
                    continue
                if stat.S_ISREG(st.st_mode):
                    meta_stats[name] = st
                else:
                    meta_stat_errors.add(name)

            if is_snapshots_dir:
                snapshot_entry_names = entry_names
                snapshot_meta_stats = meta_stats
                snapshot_meta_stat_errors = meta_stat_errors
                snapshot_norm_dir = norm_dir

            meta_event_ids: dict[str, str] = {}
            for entry in entries:
                name = entry.name
                if name.startswith(".") or name.endswith(".tmp") or not name.endswith((".jpg", ".mp4", ".json")):
                    continue
                is_meta = name.endswith(".meta.json")
                if is_meta:
                    stat_result = meta_stats.get(name)
                    if stat_result is None:
                        continue
                else:
                    try:
                        stat_result = entry.stat()
                    except FileNotFoundError:
                        continue
                    except OSError:
                        if is_snapshots_dir and name.endswith(".jpg"):
                            snapshot_jpg_stat_errors.add(name)
                        continue
                    if not stat.S_ISREG(stat_result.st_mode):
                        continue
                    if is_snapshots_dir and name.endswith(".jpg"):
                        snapshot_jpg_stats[name] = stat_result
                processed += 1
                if processed % META_CACHE_YIELD_EVERY == 0:
                    time.sleep(META_CACHE_YIELD_SECONDS)
                path = Path(entry.path)
                meta_name = name if is_meta else (f"{name}.meta.json" if name.endswith((".jpg", ".mp4")) else None)
                if meta_name is not None and meta_name in entry_names:
                    event_id = meta_event_ids.get(meta_name)
                    if event_id is None:
                        meta_path = path if is_meta else directory / meta_name
                        event_id = cls._event_id_from_sidecar(
                            meta_path,
                            meta_stats.get(meta_name),
                            cache_snapshot,
                            updated_meta,
                            seen_meta,
                            cache_key=f"{norm_dir}{os.sep}{meta_name}",
                        )
                        meta_event_ids[meta_name] = event_id
                else:
                    event_id = cache_module.cache_name_event_id(name)
                sizes[event_id] += stat_result.st_size
                files[event_id].append(path)
                if is_snapshots_dir:
                    canonical = canonical_names.get(event_id)
                    if canonical is None:
                        try:
                            safe_id = cache_module.sanitize_event_id(event_id)
                        except ValueError:
                            canonical = _EMPTY_CANONICAL_NAMES
                        else:
                            canonical = frozenset(
                                (
                                    f"{safe_id}.jpg",
                                    f"{safe_id}.jpg.meta.json",
                                    f"{safe_id}_thumb.jpg",
                                    f"{safe_id}_thumb.jpg.meta.json",
                                )
                            )
                        canonical_names[event_id] = canonical
                    if name in canonical:
                        photo_sizes[event_id] += stat_result.st_size

        for event_id in files:
            try:
                safe_id = cache_module.sanitize_event_id(event_id)
            except ValueError:
                continue
            snap_name = f"{safe_id}.jpg"
            if snap_name in snapshot_jpg_stat_errors:
                manual_selected.add(event_id)
                continue
            snap_stat = snapshot_jpg_stats.get(snap_name)
            if snap_stat is None or snap_stat.st_size <= 0:
                continue
            meta_name = f"{safe_id}.jpg.meta.json"
            if meta_name in snapshot_meta_stat_errors:
                manual_selected.add(event_id)
                continue
            if meta_name not in snapshot_entry_names:
                continue
            meta_stat = snapshot_meta_stats.get(meta_name)
            if meta_stat is None:
                continue
            if cls._manual_selection_from_sidecar(
                cache_module.SNAPSHOTS_DIR / meta_name,
                meta_stat,
                manual_cache_snapshot,
                updated_manual_meta,
                seen_manual_meta,
                cache_key=f"{snapshot_norm_dir}{os.sep}{meta_name}",
            ):
                manual_selected.add(event_id)

        with cls._meta_cache_lock:
            cls._meta_event_id_cache.update(updated_meta)
            # Drop sidecars that were not on disk this sweep, including ones removed
            # while the cache still held as many entries as the files that remain.
            for stale in [key for key in cls._meta_event_id_cache if key not in seen_meta]:
                cls._meta_event_id_cache.pop(stale, None)
            cls._manual_selection_cache.update(updated_manual_meta)
            for stale in [key for key in cls._manual_selection_cache if key not in seen_manual_meta]:
                cls._manual_selection_cache.pop(stale, None)
        return _InventoryScan(
            sizes=dict(sizes),
            files=dict(files),
            photo_sizes=dict(photo_sizes),
            manual_selected=manual_selected,
            age_staged=age_staged,
            staged_deletions=staged_deletions,
            kept_copies=kept_copies,
        )

    @classmethod
    def _inventory(cls) -> tuple[dict[str, int], dict[str, list[Path]]]:
        scan = cls._scan_inventory()
        if getattr(cls._inventory_capture, "active", False):
            cls._inventory_capture.scan = scan
        return scan.sizes, scan.files

    def _run_inventory_with_scan(self) -> tuple[dict[str, int], dict[str, list[Path]], _InventoryScan | None]:
        self._inventory_capture.active = True
        self._inventory_capture.scan = None
        try:
            sizes, files = self._inventory()
            scan = self._inventory_capture.scan
        finally:
            self._inventory_capture.active = False
            self._inventory_capture.scan = None
        if scan is not None and scan.sizes is sizes and scan.files is files:
            return sizes, files, scan
        return sizes, files, None

    @classmethod
    def _orphan_inventory(
        cls,
        valid_ids: set[str],
    ) -> tuple[dict[str, list[Path]], int, list[Path], list[Path], list[Path]]:
        """Single-pass directory scan for orphan recovery without statting or opening live sidecars.

        Any file whose filename-derived visit ID is already in ``valid_ids`` is guaranteed not to be
        an orphan because ``possible_cache_owners`` always includes the filename-derived owner. Only
        files whose filename-derived ID is absent from ``valid_ids`` resolve their ``.meta.json``
        sidecars before candidate deletion. Hidden recovery files (age-staged, staged deletions, and
        kept copies) are collected in the same pass.
        """
        orphan_files: dict[str, list[Path]] = defaultdict(list)
        scanned_event_ids: set[str] = set()
        age_staged: list[Path] = []
        staged_deletions: list[Path] = []
        kept_copies: list[Path] = []
        seen_meta: set[str] = set()
        updated_meta: dict[str, tuple[int, int, str]] = {}
        cache_snapshot: dict[str, tuple[int, int, str]] | None = None
        processed = 0

        for directory in (cache_module.SNAPSHOTS_DIR, cache_module.CLIPS_DIR, cache_module.PREVIEWS_DIR):
            try:
                with os.scandir(directory) as iterator:
                    entries = list(iterator)
            except FileNotFoundError:
                continue
            candidate_entries: list[os.DirEntry[str]] = []
            for entry in entries:
                name = entry.name
                if name.startswith("."):
                    if cache_module._AGE_STAGED_NAME.fullmatch(name):
                        age_staged.append(Path(entry.path))
                    elif cache_module._STAGED_DELETION_NAME.fullmatch(name):
                        staged_deletions.append(Path(entry.path))
                    elif cache_module._KEPT_BESIDE_NAME.fullmatch(name):
                        kept_copies.append(Path(entry.path))
                    continue
                if name.endswith(".tmp") or not name.endswith((".jpg", ".mp4", ".json")):
                    continue
                processed += 1
                if processed % (META_CACHE_YIELD_EVERY * 5) == 0:
                    time.sleep(META_CACHE_YIELD_SECONDS)
                name_owner = cache_module.cache_name_event_id(name)
                if name_owner in valid_ids:
                    scanned_event_ids.add(name_owner)
                    continue
                candidate_entries.append(entry)

            if not candidate_entries:
                continue

            if cache_snapshot is None:
                with cls._meta_cache_lock:
                    cache_snapshot = dict(cls._meta_event_id_cache)
            norm_dir = os.path.normpath(str(directory))
            entry_names = {entry.name for entry in entries}
            meta_event_ids: dict[str, str] = {}
            for entry in candidate_entries:
                try:
                    if not entry.is_file():
                        continue
                except FileNotFoundError:
                    continue
                name = entry.name
                path = Path(entry.path)
                is_meta = name.endswith(".meta.json")
                meta_name = name if is_meta else (f"{name}.meta.json" if name.endswith((".jpg", ".mp4")) else None)
                if meta_name is not None and meta_name in entry_names:
                    event_id = meta_event_ids.get(meta_name)
                    if event_id is None:
                        meta_path = path if is_meta else directory / meta_name
                        event_id = cls._event_id_from_sidecar(
                            meta_path,
                            None,
                            cache_snapshot,
                            updated_meta,
                            seen_meta,
                            cache_key=f"{norm_dir}{os.sep}{meta_name}",
                        )
                        meta_event_ids[meta_name] = event_id
                else:
                    event_id = cache_module.cache_name_event_id(name)
                scanned_event_ids.add(event_id)
                if event_id not in valid_ids:
                    orphan_files[event_id].append(path)

        if updated_meta:
            with cls._meta_cache_lock:
                cls._meta_event_id_cache.update(updated_meta)
        return dict(orphan_files), len(scanned_event_ids), age_staged, staged_deletions, kept_copies

    @staticmethod
    def _protected_event_ids() -> set[str]:
        from app.services.high_quality_snapshot_service import high_quality_snapshot_service
        from app.services.full_visit_clip_service import full_visit_clip_service

        protected = (
            high_quality_snapshot_service.get_active_event_ids() | cache_module.media_cache.get_active_write_event_ids()
        )
        protected.update(
            str(job["event_id"])
            for job in full_visit_clip_service.get_jobs_snapshot()
            if job.get("status") == "running"
        )
        return protected

    @staticmethod
    def _possible_owners(event_id: str, paths: list[Path]) -> set[str]:
        """A generated variant name may also be a supported literal visit ID."""
        return cache_module.possible_cache_owners(event_id, paths)

    @staticmethod
    def _photo_protection_inventory(files: dict[str, list[Path]]) -> tuple[dict[str, int], set[str]]:
        photo_sizes: dict[str, int] = {}
        manual_selected: set[str] = set()
        for event_id, paths in files.items():
            photo_bytes = 0
            for path in paths:
                if cache_module.is_canonical_snapshot_file(event_id, path):
                    try:
                        photo_bytes += path.stat().st_size
                    except FileNotFoundError:
                        continue
            if photo_bytes:
                photo_sizes[event_id] = photo_bytes
            if cache_module.has_manual_snapshot_selection(event_id):
                manual_selected.add(event_id)
        return photo_sizes, manual_selected

    @staticmethod
    async def _has_cached_media_parent(possible_owners: set[str]) -> bool:
        # A plain read: it holds no SQLite lock once it returns.
        async with get_db() as db:
            return bool(await DetectionRepository(db).list_cached_media_visits(sorted(possible_owners)))

    async def _delete_orphan_visit(self, event_id: str, paths: list[Path]) -> dict[str, int] | None:
        """Delete an orphan's files without holding SQLite's writer lock across disk I/O.

        The caller holds every possible owner's media locks, so no writer can add files meanwhile.
        A parent created after the first check is caught by the second and gets its files back.
        """
        media = cache_module.media_cache
        possible_owners = self._possible_owners(event_id, paths)
        if possible_owners & self._protected_event_ids() or await self._has_cached_media_parent(possible_owners):
            return None
        staged = await media._complete_file_operation(media._stage_visit_deletion_sync, event_id, paths)
        if await self._has_cached_media_parent(possible_owners):
            await media._complete_file_operation(media._restore_staged_deletion_sync, staged)
            return None
        return await media._complete_file_operation(
            media._remove_staged_deletions_sync, [target for _original, target in staged]
        )

    async def _recover_orphaned_media_stats(
        self,
        files: dict[str, list[Path]],
        *,
        deleted_event_ids: set[str] | None = None,
        valid_ids: set[str] | None = None,
        staged_deletions: list[Path] | None = None,
        kept_copies: list[Path] | None = None,
    ) -> dict[str, int]:
        """Retry post-delete filesystem cleanup independently of optional cache budgets."""
        media = cache_module.media_cache
        # Files staged by an earlier orphan cleanup were already proved orphaned; finish deleting them.
        staged = await asyncio.to_thread(media._staged_deletions_sync) if staged_deletions is None else staged_deletions
        stats = (
            await media._complete_file_operation(media._remove_staged_deletions_sync, staged)
            if staged
            else {"snapshots_deleted": 0, "clips_deleted": 0, "previews_deleted": 0, "bytes_freed": 0}
        )
        if valid_ids is None:
            async with get_db() as db:
                valid_ids = set(await DetectionRepository(db).get_all_frigate_event_ids())
        for event_id in files.keys() - valid_ids - self._protected_event_ids():
            # A legacy variant suffix can also be part of a literal event ID.
            # Keep ambiguous files while any possible parent still exists.
            possible_owners = self._possible_owners(event_id, files[event_id])
            if possible_owners & (valid_ids | self._protected_event_ids()):
                continue
            async with (
                media._snapshot_commit_lock(event_id),
                media._recording_clip_commit_lock(event_id),
                AsyncExitStack() as leases,
            ):
                # Protect raw IDs as well as variant interpretations. Canonicalize
                # and sort once so aliases neither acquire the same lock twice nor
                # allow a new alias writer to enter while deletion is in progress.
                owners = {media._media_write_owner(owner) for owner in possible_owners}
                for owner in sorted(owners):
                    await leases.enter_async_context(media._media_lifecycle_lock(owner))
                if possible_owners & self._protected_event_ids():
                    continue
                try:
                    deleted = await finish_started_operation(
                        self._delete_orphan_visit(event_id, files[event_id]), name="media_orphan_recovery"
                    )
                    if deleted is None:
                        continue
                    if deleted_event_ids is not None:
                        deleted_event_ids.add(event_id)
                    stats["bytes_freed"] += deleted["bytes_freed"]
                    stats["snapshots_deleted"] += deleted["snapshots_deleted"]
                    stats["clips_deleted"] += deleted["clips_deleted"]
                    stats["previews_deleted"] += deleted["previews_deleted"]
                except OSError as exc:
                    log.warning("Orphaned media recovery failed; will retry", event_id=event_id, error=str(exc))
        for key, value in (await self._remove_orphaned_kept_copies(valid_ids, kept_copies=kept_copies)).items():
            stats[key] += value
        return stats

    async def _remove_orphaned_kept_copies(
        self,
        valid_ids: set[str],
        *,
        kept_copies: list[Path] | None = None,
    ) -> dict[str, int]:
        """Spare copies whose capture no longer exists go with its other files; a living one stays.

        The inventory skips hidden names, so a capture deleted from history would otherwise leave
        its spare copy on disk for good. The caller holds the housekeeping lock.
        """
        media = cache_module.media_cache
        removed = {"snapshots_deleted": 0, "clips_deleted": 0, "previews_deleted": 0, "bytes_freed": 0}
        if kept_copies is None:
            if not media.kept_copies_count:
                return removed
            kept_list = await asyncio.to_thread(media._kept_copies_sync)
        else:
            if not kept_copies:
                return removed
            kept_list = kept_copies
        by_owner: dict[str, list[Path]] = defaultdict(list)
        for kept in kept_list:
            by_owner[cache_module.cache_name_event_id(cache_module.kept_copy_original(kept).name)].append(kept)
        for event_id, kept_copies in by_owner.items():
            possible_owners = self._possible_owners(
                event_id, [cache_module.kept_copy_original(kept) for kept in kept_copies]
            )
            if possible_owners & (valid_ids | self._protected_event_ids()):
                continue
            async with (
                media._snapshot_commit_lock(event_id),
                media._recording_clip_commit_lock(event_id),
                AsyncExitStack() as leases,
            ):
                for owner in sorted({media._media_write_owner(owner) for owner in possible_owners}):
                    await leases.enter_async_context(media._media_lifecycle_lock(owner))
                if possible_owners & self._protected_event_ids() or await self._has_cached_media_parent(
                    possible_owners
                ):
                    continue
                for kept in kept_copies:
                    try:
                        size = (await asyncio.to_thread(kept.stat)).st_size
                        await media._complete_file_operation(kept.unlink)
                    except FileNotFoundError:
                        continue
                    except OSError as exc:
                        log.warning(
                            "Could not remove an orphaned spare copy; will retry", path=str(kept), error=str(exc)
                        )
                        continue
                    # Counted like the file it was kept for, so a cleanup never reports freed space and no files.
                    removed["bytes_freed"] += size
                    original = cache_module.kept_copy_original(kept)
                    if kept.parent == cache_module.SNAPSHOTS_DIR and original.name.endswith(".jpg"):
                        removed["snapshots_deleted"] += 1
                    elif kept.parent == cache_module.CLIPS_DIR and original.name.endswith(".mp4"):
                        removed["clips_deleted"] += 1
                    elif kept.parent == cache_module.PREVIEWS_DIR:
                        removed["previews_deleted"] += 1
        await media._recount_kept_copies()
        return removed

    @staticmethod
    async def _return_interrupted_age_cleanup() -> None:
        """A safety net behind the startup step. The caller holds the housekeeping lock, so no age
        cleanup is running and any age-staged file was left by one that was interrupted. Returning
        it before the inventory lets this pass weigh it."""
        await cache_module.media_cache.return_age_staged_files()

    @staticmethod
    def _log_if_slow_sweep(
        operation: str,
        *,
        duration_seconds: float,
        events_scanned: int,
        bytes_freed: int,
        visits_evicted: int = 0,
        next_sweep_after_seconds: float | None = None,
    ) -> None:
        if duration_seconds >= SLOW_SWEEP_WARN_SECONDS:
            extra = (
                {"next_sweep_after_seconds": next_sweep_after_seconds} if next_sweep_after_seconds is not None else {}
            )
            log.warning(
                "Slow media storage sweep",
                operation=operation,
                duration_seconds=duration_seconds,
                events_scanned=events_scanned,
                visits_evicted=visits_evicted,
                bytes_freed=bytes_freed,
                **extra,
            )

    async def _run_orphan_recovery_locked(self) -> tuple[dict[str, int], int]:
        """Run orphan recovery under housekeeping_lock in one fast directory pass."""
        media = cache_module.media_cache
        async with get_db() as db:
            valid_ids = set(await DetectionRepository(db).get_all_frigate_event_ids())
        orphan_files, events_scanned, age_staged, staged_deletions, kept_copies = await asyncio.to_thread(
            self._orphan_inventory, valid_ids
        )
        if age_staged or media.set_aside_pending_count:
            await self._return_interrupted_age_cleanup()
            orphan_files, events_scanned, _age_staged, staged_deletions, kept_copies = await asyncio.to_thread(
                self._orphan_inventory, valid_ids
            )
        elif not kept_copies:
            media._sync_kept_copies_count(0)
        stats = await self._recover_orphaned_media_stats(
            orphan_files,
            valid_ids=valid_ids,
            staged_deletions=staged_deletions,
            kept_copies=kept_copies,
        )
        return stats, events_scanned

    async def recover_orphaned_media(self) -> dict[str, int]:
        """Run locked orphan cleanup with full lifecycle guards for manual cache cleanup."""
        started = _monotonic()
        async with cache_module.media_cache.housekeeping_lock:
            stats, events_scanned = await self._run_orphan_recovery_locked()
        finished = _monotonic()
        self._last_orphan_recovery_monotonic = started
        self._log_if_slow_sweep(
            "recover_orphaned_media",
            duration_seconds=round(finished - started, 3),
            events_scanned=events_scanned,
            bytes_freed=stats["bytes_freed"],
        )
        return stats

    async def _evict_budget_visit(self, event_id: str, paths: list[Path]) -> int | None:
        from app.repositories.processing_job_repository import ProcessingJobRepository
        from app.services.high_quality_snapshot_service import HQ_PROCESSING_PIPELINE
        from app.services.full_visit_clip_service import FULL_VISIT_PROCESSING_PIPELINE

        # This transaction belongs to the admitted operation, not its cancelled caller.
        async with get_db() as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                possible_owners = self._possible_owners(event_id, paths)
                current = await DetectionRepository(db).list_cached_media_visits(sorted(possible_owners))
                # Reserve the final DB decision for every possible parent, including
                # a newly inserted literal suffix owner. Ambiguity cannot destroy it.
                if (
                    not current
                    or any(row["event_id"] != event_id or row["is_favorite"] for row in current)
                    or possible_owners & self._protected_event_ids()
                ):
                    await db.rollback()
                    return None
                keep_photo = any(row.get("owner_confirmed") for row in current) or await asyncio.to_thread(
                    cache_module.has_manual_snapshot_selection, event_id
                )
                target_paths = (
                    [path for path in paths if not cache_module.is_canonical_snapshot_file(event_id, path)]
                    if keep_photo
                    else paths
                )
                if not target_paths:
                    await db.rollback()
                    return None
                await ProcessingJobRepository(db).mark_storage_evicted(HQ_PROCESSING_PIPELINE, event_id)
                await ProcessingJobRepository(db).mark_storage_evicted(FULL_VISIT_PROCESSING_PIPELINE, event_id)
                freed = await cache_module.media_cache._complete_file_operation(
                    cache_module.media_cache._delete_visit_files_sync, event_id, target_paths
                )
                await db.commit()
                return freed
            except BaseException:
                await db.rollback()
                raise

    @classmethod
    async def _garden_visits(cls) -> list[CachedVisit]:
        """Garden's kept media shares the byte budget, oldest first. A per-species maximum counts birds only."""
        from app.services.garden_media_cache import garden_media_cache, kept_bytes_on_disk

        # A kept file that has gone missing frees nothing, so only bytes really on disk are weighed.
        entries = await garden_media_cache.entries()
        on_disk = await asyncio.to_thread(kept_bytes_on_disk, [entry.capture_id for entry in entries])
        return [
            CachedVisit(
                event_id=eviction_key(entry.capture_id),
                species_key=eviction_key(entry.capture_id),
                # Bird detection times read 'YYYY-MM-DD HH:MM:SS'; compare like with like.
                detected_at=entry.observed_at.replace("T", " "),
                bytes_on_disk=on_disk[entry.capture_id],
            )
            for entry in entries
            if on_disk[entry.capture_id] > 0
        ]

    async def _weigh_cached_visits(
        self,
        inventory: tuple[dict[str, int], dict[str, list[Path]]] | None = None,
        photo_protection: tuple[dict[str, int], set[str]] | None = None,
    ) -> tuple[list[CachedVisit], dict[str, list[Path]], dict[str, set[str]], set[str]]:
        """Every cached visit as the limits weigh it now: its files, possible owners and protection."""
        if inventory is None:
            sizes, files, scan = await asyncio.to_thread(self._run_inventory_with_scan)
            if photo_protection is None and scan is not None:
                photo_protection = (scan.photo_sizes, scan.manual_selected)
        else:
            sizes, files = inventory
        if photo_protection is None:
            photo_sizes, manual_selected = await asyncio.to_thread(self._photo_protection_inventory, files)
        else:
            photo_sizes, manual_selected = photo_protection
        owners = {event_id: self._possible_owners(event_id, paths) for event_id, paths in files.items()}
        async with get_db() as db:
            all_rows = await DetectionRepository(db).list_cached_media_visits(
                sorted(set().union(*owners.values())) if owners else []
            )
        visits = [
            CachedVisit(
                event_id=row["event_id"],
                species_key=row["species_key"],
                detected_at=row["detected_at"],
                bytes_on_disk=sizes[row["event_id"]],
                is_favorite=bool(row["is_favorite"]),
                keep_photo=bool(row.get("owner_confirmed")) or (row["event_id"] in manual_selected),
                photo_bytes=photo_sizes.get(row["event_id"], 0),
            )
            for row in all_rows
            if row["event_id"] in sizes
        ]
        visits.extend(await self._garden_visits())
        # In-flight clip/frame commits must finish before their visit can be evicted.
        protected = self._protected_event_ids()
        live_ids = {row["event_id"] for row in all_rows}
        protected.update(
            event_id
            for event_id, possible in owners.items()
            if possible & protected or (possible - {event_id}) & live_ids
        )
        return visits, files, owners, protected

    async def _evict_bird_visit(self, event_id: str, paths: list[Path], possible_owners: set[str]) -> int | None:
        media = cache_module.media_cache
        async with (
            media._snapshot_commit_lock(event_id),
            media._recording_clip_commit_lock(event_id),
            AsyncExitStack() as leases,
        ):
            for owner in sorted({media._media_write_owner(owner) for owner in possible_owners}):
                await leases.enter_async_context(media._media_lifecycle_lock(owner))
            if possible_owners & self._protected_event_ids():
                return None
            return await finish_started_operation(
                self._evict_budget_visit(event_id, paths), name="media_budget_eviction"
            )

    async def enforce_limits(self) -> dict[str, int]:
        from app.services.garden_media_cache import garden_media_cache

        started = _monotonic()
        result = {
            "visits_evicted": 0,
            "bytes_freed": 0,
            "orphan_snapshots_deleted": 0,
            "orphan_clips_deleted": 0,
            "orphan_previews_deleted": 0,
        }
        options = settings.media_cache
        max_size_mb = options.max_size_mb
        per_species_maximum = options.per_species_maximum
        events_scanned = 0
        media = cache_module.media_cache
        async with media.housekeeping_lock:
            if not (per_species_maximum or max_size_mb):
                self._last_limit_sweep = None
                orphan_stats, events_scanned = await self._run_orphan_recovery_locked()
                result["bytes_freed"] += orphan_stats["bytes_freed"]
                result["orphan_snapshots_deleted"] = orphan_stats["snapshots_deleted"]
                result["orphan_clips_deleted"] = orphan_stats["clips_deleted"]
                result["orphan_previews_deleted"] = orphan_stats["previews_deleted"]
                finished = _monotonic()
                self._last_orphan_recovery_monotonic = finished
                self._log_if_slow_sweep(
                    "enforce_limits",
                    duration_seconds=round(finished - started, 3),
                    events_scanned=events_scanned,
                    visits_evicted=result["visits_evicted"],
                    bytes_freed=result["bytes_freed"],
                )
                return result
            write_generation_at_start = media.write_generation
            bytes_written_at_start = media.bytes_written_total
            had_active_writes = bool(self._protected_event_ids())
            sizes, files, scan = await asyncio.to_thread(self._run_inventory_with_scan)
            if scan is None:
                await self._return_interrupted_age_cleanup()
                staged_deletions = None
                kept_copies = None
                photo_protection = None
            else:
                if scan.age_staged or media.set_aside_pending_count:
                    await self._return_interrupted_age_cleanup()
                    sizes, files, scan = await asyncio.to_thread(self._run_inventory_with_scan)
                elif not scan.kept_copies:
                    media._sync_kept_copies_count(0)
                if scan is None:
                    staged_deletions = None
                    kept_copies = None
                    photo_protection = None
                else:
                    staged_deletions = scan.staged_deletions
                    kept_copies = scan.kept_copies
                    photo_protection = (scan.photo_sizes, scan.manual_selected)
            events_scanned = len(files)
            deleted_event_ids: set[str] = set()
            orphan_stats = await self._recover_orphaned_media_stats(
                files,
                deleted_event_ids=deleted_event_ids,
                staged_deletions=staged_deletions,
                kept_copies=kept_copies,
            )
            result["bytes_freed"] += orphan_stats["bytes_freed"]
            result["orphan_snapshots_deleted"] = orphan_stats["snapshots_deleted"]
            result["orphan_clips_deleted"] = orphan_stats["clips_deleted"]
            result["orphan_previews_deleted"] = orphan_stats["previews_deleted"]
            if deleted_event_ids:
                sizes = {event_id: size for event_id, size in sizes.items() if event_id not in deleted_event_ids}
                files = {event_id: paths for event_id, paths in files.items() if event_id not in deleted_event_ids}
                if photo_protection is not None:
                    raw_photo_sizes, raw_manual = photo_protection
                    photo_protection = (
                        {
                            event_id: size
                            for event_id, size in raw_photo_sizes.items()
                            if event_id not in deleted_event_ids
                        },
                        raw_manual - deleted_event_ids,
                    )
            visits, files, owners, protected = await self._weigh_cached_visits(
                inventory=(sizes, files),
                photo_protection=photo_protection,
            )
            had_active_writes = had_active_writes or bool(self._protected_event_ids())
            max_bytes = max_size_mb * 1024 * 1024
            evictions = select_media_evictions(
                visits,
                per_species_maximum=per_species_maximum,
                max_bytes=max_bytes,
                protected_event_ids=protected,
            )
            species_cap_ids = (
                set(
                    plan_media_evictions(
                        visits,
                        per_species_maximum=per_species_maximum,
                        max_bytes=0,
                        protected_event_ids=protected,
                    )[0]
                )
                if max_bytes > 0
                else set()
            )
            # Apply the species cap first. Only then is the optional byte-budget work known.
            evictions.sort(key=lambda event_id: event_id not in species_cap_ids)
            total_bytes_after = sum(visit.bytes_on_disk for visit in visits)
            attempted: set[str] = set()
            while evictions:
                remaining_bytes = sum(visit.bytes_on_disk for visit in visits)
                garden_sizes = {
                    visit.event_id: visit.bytes_on_disk
                    for visit in visits
                    if capture_id_from_eviction_key(visit.event_id)
                }
                garden_batch: list[str] = []
                garden_batch_bytes = 0

                async def release_garden_batch() -> None:
                    # Garden captures are released together; only the bytes really removed count.
                    nonlocal garden_batch, garden_batch_bytes, remaining_bytes
                    if not garden_batch:
                        return
                    freed_by_capture = await garden_media_cache.evict(garden_batch)
                    garden_batch, garden_batch_bytes = [], 0
                    result["visits_evicted"] += sum(1 for freed in freed_by_capture.values() if freed > 0)
                    result["bytes_freed"] += sum(freed_by_capture.values())
                    remaining_bytes -= sum(freed_by_capture.values())

                for event_id in evictions:
                    if max_bytes > 0 and event_id not in species_cap_ids:
                        if remaining_bytes - garden_batch_bytes <= max_bytes:
                            break
                    attempted.add(event_id)
                    capture_id = capture_id_from_eviction_key(event_id)
                    if capture_id:
                        garden_batch.append(capture_id)
                        garden_batch_bytes += garden_sizes[event_id]
                        continue
                    await release_garden_batch()
                    freed = await self._evict_bird_visit(event_id, files[event_id], owners[event_id])
                    if freed is None:
                        continue
                    result["visits_evicted"] += 1
                    result["bytes_freed"] += freed
                    remaining_bytes -= freed
                await release_garden_batch()
                total_bytes_after = max(0, remaining_bytes)
                if max_bytes <= 0 or remaining_bytes <= max_bytes:
                    break
                # A visit protected late, or refused at its final check, freed less than planned.
                # Weigh what is really on disk and plan again from the candidates not yet tried.
                visits, files, owners, protected = await self._weigh_cached_visits()
                total_bytes_after = sum(visit.bytes_on_disk for visit in visits)
                species_cap_ids = set()
                evictions = plan_media_evictions(
                    visits, per_species_maximum=0, max_bytes=max_bytes, protected_event_ids=protected | attempted
                )[1]
            if result["visits_evicted"]:
                log.info("Media cache limits enforced", **result)
            dir_mtimes_after = await asyncio.to_thread(self._cache_dir_mtimes)
        finished = _monotonic()
        duration_seconds = max(0.0, finished - started)
        self._last_orphan_recovery_monotonic = started
        self._last_limit_sweep = LimitSweepSnapshot(
            started_monotonic=started,
            finished_monotonic=finished,
            duration_seconds=duration_seconds,
            max_size_mb=max_size_mb,
            per_species_maximum=per_species_maximum,
            total_bytes_after=total_bytes_after,
            write_generation_at_start=write_generation_at_start,
            bytes_written_at_start=bytes_written_at_start,
            dir_mtimes_after=dir_mtimes_after,
            had_active_writes_at_sweep=had_active_writes,
        )
        next_interval = compute_adaptive_limit_sweep_interval(
            last_duration_seconds=duration_seconds,
            base_interval_seconds=self.limit_sweep_interval_seconds,
            max_interval_seconds=self.max_adaptive_sweep_interval_seconds,
            slow_threshold_seconds=SLOW_SWEEP_WARN_SECONDS,
        )
        self._log_if_slow_sweep(
            "enforce_limits",
            duration_seconds=round(duration_seconds, 3),
            events_scanned=events_scanned,
            visits_evicted=result["visits_evicted"],
            bytes_freed=result["bytes_freed"],
            next_sweep_after_seconds=round(next_interval, 1),
        )
        return result


media_storage_service = MediaStorageService()
