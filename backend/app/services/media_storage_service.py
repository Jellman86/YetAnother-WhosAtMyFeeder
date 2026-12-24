"""Periodic orphan recovery and optional cache limits; history and favourite archives remain."""

import asyncio
from contextlib import AsyncExitStack
from collections import defaultdict
import os
from pathlib import Path
import threading
import time

import structlog

from app.config import settings
from app.database import get_db
from app.repositories.detection_repository import DetectionRepository
from app.services import media_cache as cache_module
from app.utils.tasks import create_background_task, finish_started_operation
from app.services.media_storage_policy import CachedVisit, plan_media_evictions, select_media_evictions
from app.services.garden_media_policy import capture_id_from_eviction_key, eviction_key

log = structlog.get_logger()

LIMIT_SWEEP_INTERVAL_SECONDS = 300.0
ORPHAN_RECOVERY_INTERVAL_SECONDS = 3600.0
SLOW_SWEEP_WARN_SECONDS = 5.0
# A cache with tens of thousands of sidecars must not peg a core for the whole scan.
META_CACHE_YIELD_EVERY = 5000
META_CACHE_YIELD_SECONDS = 0.001
_monotonic = time.monotonic


class MediaStorageService:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._last_orphan_recovery_monotonic: float | None = None
        self.limit_sweep_interval_seconds: float = LIMIT_SWEEP_INTERVAL_SECONDS
        self.orphan_recovery_interval_seconds: float = ORPHAN_RECOVERY_INTERVAL_SECONDS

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

    async def _run_scheduled_tick(self, now: float | None = None) -> dict[str, int] | None:
        current = _monotonic() if now is None else now
        if self._limits_enabled():
            return await self.enforce_limits()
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
            sleep_for = max(0.0, self.limit_sweep_interval_seconds - elapsed)
            await asyncio.sleep(sleep_for)

    # Parsed sidecar event ids, kept across sweeps. The key is the sidecar path;
    # the value is (mtime_ns, size, event id). A changed or removed file never matches.
    _meta_event_id_cache: dict[str, tuple[int, int, str]] = {}
    _meta_cache_lock = threading.Lock()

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
    def _inventory(cls) -> tuple[dict[str, int], dict[str, list[Path]]]:
        sizes: dict[str, int] = defaultdict(int)
        files: dict[str, list[Path]] = defaultdict(list)
        seen_meta: set[str] = set()
        processed = 0
        with cls._meta_cache_lock:
            cache_snapshot = dict(cls._meta_event_id_cache)
        updated_meta: dict[str, tuple[int, int, str]] = {}

        for directory in (cache_module.SNAPSHOTS_DIR, cache_module.CLIPS_DIR, cache_module.PREVIEWS_DIR):
            try:
                with os.scandir(directory) as iterator:
                    entries = list(iterator)
            except FileNotFoundError:
                continue
            norm_dir = os.path.normpath(str(directory))
            # Track sidecar filenames up front so each existing .meta.json is read
            # at most once per directory and missing sidecars never incur open() syscalls.
            entry_names = {entry.name for entry in entries}
            meta_stats: dict[str, os.stat_result] = {}
            for entry in entries:
                if not entry.name.endswith(".meta.json"):
                    continue
                try:
                    if entry.is_file():
                        meta_stats[entry.name] = entry.stat()
                except FileNotFoundError:
                    continue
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
                        if not entry.is_file():
                            continue
                        stat_result = entry.stat()
                    except FileNotFoundError:
                        continue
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

        with cls._meta_cache_lock:
            cls._meta_event_id_cache.update(updated_meta)
            # Drop sidecars that were not on disk this sweep, including ones removed
            # while the cache still held as many entries as the files that remain.
            for stale in [key for key in cls._meta_event_id_cache if key not in seen_meta]:
                cls._meta_event_id_cache.pop(stale, None)
        return dict(sizes), dict(files)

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
    ) -> None:
        if duration_seconds >= SLOW_SWEEP_WARN_SECONDS:
            log.warning(
                "Slow media storage sweep",
                operation=operation,
                duration_seconds=duration_seconds,
                events_scanned=events_scanned,
                visits_evicted=visits_evicted,
                bytes_freed=bytes_freed,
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
    ) -> tuple[list[CachedVisit], dict[str, list[Path]], dict[str, set[str]], set[str]]:
        """Every cached visit as the limits weigh it now: its files, possible owners and protection."""
        if inventory is None:
            sizes, files = await asyncio.to_thread(self._inventory)
        else:
            sizes, files = inventory
        photo_sizes, manual_selected = await asyncio.to_thread(self._photo_protection_inventory, files)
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
        events_scanned = 0
        async with cache_module.media_cache.housekeeping_lock:
            if not (options.per_species_maximum or options.max_size_mb):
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
            await self._return_interrupted_age_cleanup()
            sizes, files = await asyncio.to_thread(self._inventory)
            events_scanned = len(files)
            deleted_event_ids: set[str] = set()
            orphan_stats = await self._recover_orphaned_media_stats(files, deleted_event_ids=deleted_event_ids)
            result["bytes_freed"] += orphan_stats["bytes_freed"]
            result["orphan_snapshots_deleted"] = orphan_stats["snapshots_deleted"]
            result["orphan_clips_deleted"] = orphan_stats["clips_deleted"]
            result["orphan_previews_deleted"] = orphan_stats["previews_deleted"]
            if deleted_event_ids:
                sizes = {event_id: size for event_id, size in sizes.items() if event_id not in deleted_event_ids}
                files = {event_id: paths for event_id, paths in files.items() if event_id not in deleted_event_ids}
            visits, files, owners, protected = await self._weigh_cached_visits(inventory=(sizes, files))
            max_bytes = options.max_size_mb * 1024 * 1024
            evictions = select_media_evictions(
                visits,
                per_species_maximum=options.per_species_maximum,
                max_bytes=max_bytes,
                protected_event_ids=protected,
            )
            species_cap_ids = (
                set(
                    plan_media_evictions(
                        visits,
                        per_species_maximum=options.per_species_maximum,
                        max_bytes=0,
                        protected_event_ids=protected,
                    )[0]
                )
                if max_bytes > 0
                else set()
            )
            # Apply the species cap first. Only then is the optional byte-budget work known.
            evictions.sort(key=lambda event_id: event_id not in species_cap_ids)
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
                if max_bytes <= 0 or remaining_bytes <= max_bytes:
                    break
                # A visit protected late, or refused at its final check, freed less than planned.
                # Weigh what is really on disk and plan again from the candidates not yet tried.
                visits, files, owners, protected = await self._weigh_cached_visits()
                species_cap_ids = set()
                evictions = plan_media_evictions(
                    visits, per_species_maximum=0, max_bytes=max_bytes, protected_event_ids=protected | attempted
                )[1]
            if result["visits_evicted"]:
                log.info("Media cache limits enforced", **result)
        finished = _monotonic()
        self._last_orphan_recovery_monotonic = started
        self._log_if_slow_sweep(
            "enforce_limits",
            duration_seconds=round(finished - started, 3),
            events_scanned=events_scanned,
            visits_evicted=result["visits_evicted"],
            bytes_freed=result["bytes_freed"],
        )
        return result


media_storage_service = MediaStorageService()
