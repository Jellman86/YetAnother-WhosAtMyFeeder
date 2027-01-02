"""Media cache service for storing snapshots and clips locally."""

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
from functools import wraps
import errno
import json
import hashlib
import math
import os
import stat
import time
import uuid
import weakref
import re
import aiofiles
import aiofiles.os
import structlog
from pathlib import Path
from datetime import datetime, timezone, timedelta
from typing import Any, AsyncIterator, Awaitable, Callable, Optional

from app.utils.tasks import create_background_task, finish_started_operation
from app.utils.system_stats import get_process_uid_gid

log = structlog.get_logger()

# Cache directory structure
# Allow override via environment variable for testing
CACHE_BASE_DIR = Path(os.getenv("MEDIA_CACHE_DIR", "/config/media_cache"))
SNAPSHOTS_DIR = CACHE_BASE_DIR / "snapshots"
CLIPS_DIR = CACHE_BASE_DIR / "clips"
PREVIEWS_DIR = CACHE_BASE_DIR / "previews"
# Visit films are part of the same kept media (visit_film_service imports
# this), so Space used and any other accounting share one definition.
FILMS_DIR = Path(os.getenv("VISIT_FILMS_DIR", str(CACHE_BASE_DIR / "films")))
# Confirmed Garden animals' kept photographs and clips, named by capture ID. Bird
# sweeps never walk it; garden_media_cache owns its lifecycle.
GARDEN_DIR = CACHE_BASE_DIR / "garden"

# A cache walk that takes longer than this is worth a log line, because on a
# slow filesystem it is the difference between a stat per file and a stall.
SLOW_CACHE_WALK_WARN_MS = 1000.0

# Frigate returns a ~78-byte stub body for clips whose recordings were not
# retained (expired or never saved).  Any cached file smaller than this
# threshold is treated as a corrupt placeholder and is rejected at every
# cache boundary so callers always receive None rather than an unusable path.
_MIN_VALID_CLIP_BYTES = 512
RecordingClipListener = Callable[[str], Awaitable[None]]


def image_sha256_hex(image_bytes: bytes) -> str:
    return hashlib.sha256(image_bytes).hexdigest()


def validate_film_alignment(alignment: Any, image_bytes: bytes) -> dict | None:
    """Accept only absolute snapshot coordinates sealed to these exact photograph bytes."""
    if not image_bytes:
        return None
    return film_alignment_for_digest(alignment, image_sha256_hex(image_bytes))


def film_alignment_for_digest(alignment: Any, digest: str) -> dict | None:
    """``validate_film_alignment`` for a caller that already hashed the photograph."""
    if not isinstance(alignment, dict):
        return None
    try:
        moment = alignment["frame_time"]
        if isinstance(moment, bool) or not math.isfinite(float(moment)) or float(moment) <= 0:
            return None
        raw_box = alignment["box"]
        if not isinstance(raw_box, (list, tuple)) or len(raw_box) != 4:
            return None
        if any(isinstance(value, bool) for value in raw_box):
            return None
        x, y, width, height = [float(value) for value in raw_box]
        if not all(math.isfinite(value) and 0 <= value <= 1 for value in (x, y, width, height)):
            return None
        if width <= 0 or height <= 0 or x + width > 1.000001 or y + height > 1.000001:
            return None
        if alignment.get("image_sha256") != digest:
            return None
        return {"frame_time": float(moment), "box": [x, y, width, height], "image_sha256": digest}
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def cached_thumbnail_allowed_for_current_snapshot(metadata: dict | None, *, has_snapshot: bool) -> bool:
    """Return whether a cached thumbnail still matches the current snapshot provenance."""
    source = str((metadata or {}).get("source") or "").strip()
    if has_snapshot:
        # Legacy thumbnails had no source metadata. Once a canonical snapshot is
        # available, regenerate from it so cards follow the current snapshot config.
        return source == "snapshot_derived"
    # Without a canonical snapshot, keep old cached thumbnails for compatibility
    # unless metadata proves they were derived from a now-missing snapshot.
    if not source:
        return True
    return source == "frigate_thumbnail"


def sanitize_event_id(event_id: str) -> str:
    """An event id as a safe file name: alphanumerics, dash, underscore and dot only.

    Shared by the media cache and the favourite archive so both use one rule.
    """
    safe_id = "".join(c for c in event_id if c.isalnum() or c in "-_.")
    if not safe_id or safe_id in (".", ".."):
        raise ValueError(f"Invalid event_id: {event_id}")
    if safe_id.startswith("."):
        raise ValueError(f"Event ID cannot start with dot: {event_id}")
    return safe_id


_CANDIDATE_CACHE_KEY = re.compile(
    r"^(.+)__(?:(?:full_frame|model_crop|frigate_hint_crop|frigate_region_crop)"
    r"__(?:f-?\d+|final)(?:__c\d+)?__[a-f0-9]{10}|retained_snapshot__[a-f0-9]{12})"
    r"__(?:image|thumb)(?:_thumb)?$"
)


def cache_file_event_id(path: Path) -> str:
    """Resolve generated cache variants to the visit that owns them."""
    try:
        return read_cache_file_event_id(path)
    except OSError:
        return cache_name_event_id(path.name)


def read_cache_file_event_id(path: Path) -> str:
    """``cache_file_event_id`` for a caller that may delete the file.

    Raises ``OSError`` when the sidecar is there but cannot be read, because the file name is then
    only a guess at the owner.
    """
    name = path.name
    metadata_path = path if name.endswith(".meta.json") else path.with_suffix(path.suffix + ".meta.json")
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        if isinstance(metadata, dict) and metadata.get("event_id"):
            owner = sanitize_event_id(str(metadata["event_id"]))
            candidate = _CANDIDATE_CACHE_KEY.fullmatch(owner)
            return candidate.group(1) if candidate else owner
    except (FileNotFoundError, ValueError, TypeError):
        pass
    return cache_name_event_id(name)


def cache_name_event_id(name: str) -> str:
    """The visit a cache file name belongs to, read from the name alone."""
    for suffix in (".jpg.meta.json", ".mp4.meta.json", ".jpg", ".mp4", ".json"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
            break
    candidate = _CANDIDATE_CACHE_KEY.fullmatch(name)
    if candidate:
        return candidate.group(1)
    for suffix in ("_thumb", "_recording", "_preview"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def possible_cache_owners(event_id: str, paths: list[Path]) -> set[str]:
    """A generated variant name may also be a supported literal visit ID."""
    owners = {event_id}
    for path in paths:
        for suffix in (".jpg.meta.json", ".mp4.meta.json", ".jpg", ".mp4", ".json"):
            if path.name.endswith(suffix):
                stem = path.name[: -len(suffix)]
                owners.add(stem)
                for variant in ("_thumb", "_recording", "_preview"):
                    if stem.endswith(variant):
                        owners.add(stem[: -len(variant)])
                        break
                break
    owners.update(MediaCacheService._media_write_owner(owner) for owner in tuple(owners))
    return owners


def is_canonical_snapshot_file(event_id: str, path: Path) -> bool:
    """Return whether ``path`` is the visit's own display photograph, thumbnail, or sidecar."""
    if path.parent != SNAPSHOTS_DIR:
        return False
    try:
        safe_id = sanitize_event_id(event_id)
    except ValueError:
        return False
    return path.name in {
        f"{safe_id}.jpg",
        f"{safe_id}.jpg.meta.json",
        f"{safe_id}_thumb.jpg",
        f"{safe_id}_thumb.jpg.meta.json",
    }


def has_manual_snapshot_selection(event_id: str) -> bool:
    """Return whether ``event_id`` holds a nonempty owner-selected canonical photograph.

    Fails closed on unexpected filesystem or unreadable sidecar errors while a photo exists so
    transient I/O failures cannot expose an owner-chosen photograph to eviction.
    """
    try:
        safe_id = sanitize_event_id(event_id)
    except ValueError:
        return False
    snapshot_path = SNAPSHOTS_DIR / f"{safe_id}.jpg"
    metadata_path = SNAPSHOTS_DIR / f"{safe_id}.jpg.meta.json"
    try:
        info = snapshot_path.stat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    if not stat.S_ISREG(info.st_mode) or info.st_size <= 0:
        return False
    try:
        parsed = json.loads(metadata_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    except (OSError, ValueError, TypeError):
        return True
    return not isinstance(parsed, dict) or bool(parsed.get("manual_selection"))


# A staged name is hidden and ends in ".tmp", so every cache reader and inventory already skips it.
# Orphan cleanup stages files it has proved have no parent; the storage sweep may finish them.
_STAGED_DELETION_SUFFIX = ".evicting.tmp"
_STAGED_DELETION_NAME = re.compile(r"\.(.+)\.[0-9a-f]{32}" + re.escape(_STAGED_DELETION_SUFFIX))
# Age cleanup stages files of captures that still exist, and only it may delete them. One left behind
# by a crash goes back to its name, so the next age cleanup decides again with every check.
_AGE_STAGED_SUFFIX = ".ageing.tmp"
_AGE_STAGED_NAME = re.compile(r"\.(.+)\.[0-9a-f]{32}" + re.escape(_AGE_STAGED_SUFFIX))
# A set-aside copy whose name a newer file took is kept under this name rather than deleted.
_KEPT_BESIDE_SUFFIX = ".kept.tmp"
_KEPT_BESIDE_NAME = re.compile(r"\.(.+)\.[0-9a-f]{32}" + re.escape(_KEPT_BESIDE_SUFFIX))


def kept_copy_original(kept: Path) -> Path:
    """The cache file a spare copy was kept for."""
    match = _KEPT_BESIDE_NAME.fullmatch(kept.name)
    if match is None:
        raise ValueError(f"Not a spare copy: {kept.name}")
    return kept.with_name(match.group(1))


# A volume without hard links (some network and FUSE mounts) reports one of these.
_NO_HARD_LINK_ERRNOS = frozenset(
    code
    for code in (
        errno.EPERM,
        errno.EOPNOTSUPP,
        getattr(errno, "ENOTSUP", None),
        errno.EXDEV,
        errno.EMLINK,
        errno.ENOSYS,
    )
    if code is not None
)


_HIDDEN_CLIP_WRITE_NAME = re.compile(r"\.(.+)\.[0-9a-f]{32}\.tmp\.mp4")


def _clip_named_by_its_writer(path: Path) -> Path:
    """A streaming clip writer's hidden temporary file, named as the clip it becomes."""
    match = _HIDDEN_CLIP_WRITE_NAME.fullmatch(path.name)
    return path.with_name(f"{match.group(1)}.mp4") if match else path


def _unlink_if_present(path: Path) -> None:
    path.unlink(missing_ok=True)


def _read_bytes_if_present(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _clip_duration_seconds(path: Path) -> Optional[float]:
    """Return clip duration in seconds when it can be measured cheaply."""
    try:
        import cv2  # Lazy import; only needed for recording-clip validation.

        cap = cv2.VideoCapture(str(path))
        try:
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
            frames = float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0)
        finally:
            cap.release()

        if fps <= 0.0 or frames <= 0.0:
            return None
        return frames / fps
    except Exception:
        return None


def _valid_clip_duration_seconds(path: Path) -> Optional[float]:
    """Measure an on-disk clip only when it clears the minimum size boundary."""
    try:
        if path.stat().st_size < _MIN_VALID_CLIP_BYTES:
            return None
    except OSError:
        return None
    return _clip_duration_seconds(path)


def _tracks_media_write(method: Callable) -> Callable:
    """Register actual file producers, including owner requests outside background queues."""

    @wraps(method)
    async def tracked(self: "MediaCacheService", event_id: str, *args, **kwargs):
        async with self._media_write_lease(event_id):
            return await method(self, event_id, *args, **kwargs)

    return tracked


class MediaCacheService:
    """Manages local caching of snapshots and clips from Frigate.

    Cache files are named by event_id for easy lookup.
    File modification time is used for retention-based cleanup.
    """

    def __init__(self):
        self._available = True
        self._init_error: Optional[str] = None
        self._recording_clip_duration_cache: dict[str, tuple[int, int, Optional[float]]] = {}
        self._recording_clip_listeners: list[RecordingClipListener] = []
        self._cache_stats_walk: Optional[tuple[asyncio.AbstractEventLoop, asyncio.Task[dict]]] = None
        self._recording_clip_commit_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = (
            weakref.WeakValueDictionary()
        )
        self._snapshot_commit_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()
        self._media_lifecycle_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()
        self._active_media_writes: dict[str, int] = {}
        # Age cleanup, orphan cleanup and the storage sweep never interleave, so each can tell its own
        # staged files from ones an interrupted run left behind.
        self.housekeeping_lock = asyncio.Lock()
        # Names whose set-aside copy could not go back yet. Every return rebuilds it from disk.
        self._set_aside_pending: set[Path] = set()
        # Recovery copies kept beside a newer file at their name, as last counted on disk.
        self._kept_copies = 0
        # Monotonic write counters used by MediaStorageService to avoid redundant full scans.
        self._write_generation = 0
        self._bytes_written_total = 0
        try:
            self._ensure_dirs()
        except Exception as e:
            # Do not crash app startup if cache dirs are not writable.
            # Caching will be a no-op with explicit warnings until permissions are fixed.
            self._available = False
            self._init_error = str(e)
            log.error(
                "Media cache disabled: failed to initialize cache directories",
                cache_base=str(CACHE_BASE_DIR),
                snapshots=str(SNAPSHOTS_DIR),
                clips=str(CLIPS_DIR),
                process_uid_gid=get_process_uid_gid(),
                error=str(e),
            )

    @property
    def available(self) -> bool:
        """Whether the media folder could be prepared. A state of the host, never a setting."""
        return self._available

    @property
    def unavailable_reason(self) -> Optional[str]:
        return self._init_error

    def _ensure_dirs(self):
        """Ensure cache directories exist."""
        SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
        CLIPS_DIR.mkdir(parents=True, exist_ok=True)
        PREVIEWS_DIR.mkdir(parents=True, exist_ok=True)

    def register_recording_clip_listener(self, listener: RecordingClipListener) -> None:
        """Register a coroutine callback for successful recording-clip writes."""
        if listener in self._recording_clip_listeners:
            return
        self._recording_clip_listeners.append(listener)

    def unregister_recording_clip_listener(self, listener: RecordingClipListener) -> None:
        """Remove a previously registered recording-clip callback."""
        try:
            self._recording_clip_listeners.remove(listener)
        except ValueError:
            pass

    def _recording_clip_commit_lock(self, event_id: str) -> asyncio.Lock:
        lock = self._recording_clip_commit_locks.get(event_id)
        if lock is None:
            lock = asyncio.Lock()
            self._recording_clip_commit_locks[event_id] = lock
        return lock

    def _snapshot_commit_lock(self, event_id: str) -> asyncio.Lock:
        lock = self._snapshot_commit_locks.get(event_id)
        if lock is None:
            lock = asyncio.Lock()
            self._snapshot_commit_locks[event_id] = lock
        return lock

    @staticmethod
    def _media_write_owner(event_id: str) -> str:
        try:
            owner = sanitize_event_id(event_id)
        except ValueError:
            # Preserve the underlying cache method's invalid-ID behavior.
            return event_id
        candidate = _CANDIDATE_CACHE_KEY.fullmatch(owner)
        return candidate.group(1) if candidate else owner

    def _media_lifecycle_lock(self, event_id: str) -> asyncio.Lock:
        owner = self._media_write_owner(event_id)
        lock = self._media_lifecycle_locks.get(owner)
        if lock is None:
            lock = asyncio.Lock()
            self._media_lifecycle_locks[owner] = lock
        return lock

    @asynccontextmanager
    async def _media_write_lease(self, event_id: str) -> AsyncIterator[None]:
        owner = self._media_write_owner(event_id)
        async with self._media_lifecycle_lock(owner):
            self._active_media_writes[owner] = self._active_media_writes.get(owner, 0) + 1
        try:
            yield
        finally:
            # No await here: cancellation must always release the lease.
            remaining = self._active_media_writes[owner] - 1
            if remaining:
                self._active_media_writes[owner] = remaining
            else:
                self._active_media_writes.pop(owner, None)

    def get_active_write_event_ids(self) -> set[str]:
        return set(self._active_media_writes)

    def record_cache_write(self, bytes_written: int = 0) -> None:
        """Record a completed cache write for storage sweep pacing."""
        self._write_generation += 1
        if bytes_written > 0:
            self._bytes_written_total += int(bytes_written)

    @property
    def write_generation(self) -> int:
        return self._write_generation

    @property
    def bytes_written_total(self) -> int:
        return self._bytes_written_total

    async def _complete_file_operation(self, operation: Callable, *args) -> Any:
        """Keep lifecycle locks until executor I/O really finishes, even after cancellation."""
        return await finish_started_operation(asyncio.to_thread(operation, *args))

    async def _emit_recording_clip_cached(self, event_id: str) -> None:
        """Notify listeners after a validated recording clip is available."""
        if not self._recording_clip_listeners:
            return
        for listener in list(self._recording_clip_listeners):
            coro = None
            try:
                coro = listener(event_id)
                create_background_task(coro, name=f"recording_clip_listener:{event_id}")
            except Exception:
                if coro is not None:
                    coro.close()
                log.exception("Recording-clip listener dispatch failed", event_id=event_id)

    def _sanitize_event_id(self, event_id: str) -> str:
        """Sanitize event_id to prevent path traversal attacks.

        Args:
            event_id: Raw event ID from user input

        Returns:
            Sanitized event ID safe for filesystem use

        Raises:
            ValueError: If event_id is empty or invalid after sanitization
        """
        return sanitize_event_id(event_id)

    def _contained_path(self, base: Path, filename: str, event_id: str) -> Path:
        """Join base/filename and prove containment before any filesystem access.

        os.path.normpath plus a prefix check are pure string operations, so the
        guard itself cannot be abused through the filesystem, and static
        analysis recognises the normalise-then-compare barrier (#305). The
        character allow-list in _sanitize_event_id already makes traversal
        impossible; this check is the explicit, machine-checkable proof.
        """
        base_str = str(base)
        candidate = os.path.normpath(os.path.join(base_str, filename))
        if not candidate.startswith(base_str + os.sep):
            raise ValueError(f"Path traversal detected: {event_id}")
        return Path(candidate)

    def _snapshot_path(self, event_id: str) -> Path:
        """Get the path for a cached snapshot.

        Raises:
            ValueError: If event_id is invalid
        """
        safe_id = self._sanitize_event_id(event_id)
        return self._contained_path(SNAPSHOTS_DIR, f"{safe_id}.jpg", event_id)

    def _snapshot_metadata_path(self, event_id: str) -> Path:
        return self._snapshot_path(event_id).with_suffix(".jpg.meta.json")

    def _thumbnail_path(self, event_id: str) -> Path:
        """Get the path for a cached thumbnail image.

        Raises:
            ValueError: If event_id is invalid
        """
        safe_id = self._sanitize_event_id(event_id)
        return self._contained_path(SNAPSHOTS_DIR, f"{safe_id}_thumb.jpg", event_id)

    def _thumbnail_metadata_path(self, event_id: str) -> Path:
        return self._thumbnail_path(event_id).with_suffix(".jpg.meta.json")

    async def get_cached_image_version(self, event_id: str, *, thumbnail: bool = False) -> str | None:
        """Return a stable revision only for a retained, nonempty image file.

        Listing candidate metadata must not read whole images or touch their LRU
        access times. Filesystem work stays off the event loop, and replacing a
        file invalidates its URL even when the replacement has the same size.
        """
        if not event_id:
            return None
        try:
            path = self._thumbnail_path(event_id) if thumbnail else self._snapshot_path(event_id)
            info = await aiofiles.os.stat(path)
            if thumbnail and await self._thumbnail_slot_has_snapshot(event_id, path.stem):
                return None
        except (OSError, ValueError):
            return None
        if not stat.S_ISREG(info.st_mode) or info.st_size <= 0:
            return None
        # Reading media updates atime (and therefore ctime on Linux). Only the
        # atomically replaced file's identity and content-write time version it.
        revision = f"{info.st_mtime_ns}:{info.st_size}:{info.st_ino}"
        return hashlib.sha256(revision.encode()).hexdigest()[:16]

    def _clip_path(self, event_id: str) -> Path:
        """Get the path for a cached clip.

        Raises:
            ValueError: If event_id is invalid
        """
        safe_id = self._sanitize_event_id(event_id)
        return self._contained_path(CLIPS_DIR, f"{safe_id}.mp4", event_id)

    def _recording_clip_path(self, event_id: str) -> Path:
        """Get the path for a cached recording clip variant."""
        safe_id = self._sanitize_event_id(event_id)
        return self._contained_path(CLIPS_DIR, f"{safe_id}_recording.mp4", event_id)

    def _preview_sprite_path(self, event_id: str) -> Path:
        """Get the path for a cached preview sprite image."""
        safe_id = self._sanitize_event_id(event_id)
        return self._contained_path(PREVIEWS_DIR, f"{safe_id}.jpg", event_id)

    def _preview_manifest_path(self, event_id: str) -> Path:
        """Get the path for a cached preview cue manifest."""
        safe_id = self._sanitize_event_id(event_id)
        return self._contained_path(PREVIEWS_DIR, f"{safe_id}.json", event_id)

    def _invalidate_recording_clip_duration_cache(self, path: Path) -> None:
        self._recording_clip_duration_cache.pop(str(path), None)

    def _get_cached_recording_clip_duration_seconds(
        self,
        path: Path,
        *,
        stat_result: os.stat_result,
    ) -> Optional[float]:
        cache_key = str(path)
        cache_signature = (int(stat_result.st_size), int(stat_result.st_mtime_ns))
        cached = self._recording_clip_duration_cache.get(cache_key)
        if cached is not None and cached[:2] == cache_signature:
            return cached[2]

        duration = _clip_duration_seconds(path)
        self._recording_clip_duration_cache[cache_key] = (
            cache_signature[0],
            cache_signature[1],
            duration,
        )
        return duration

    def _touch_access_time(self, path: Path, *, stat_result: os.stat_result | None = None) -> None:
        if stat_result is None:
            stat_result = path.stat()
        now_ns = time.time_ns()
        os.utime(
            path,
            ns=(now_ns, int(stat_result.st_mtime_ns)),
        )

    async def _write_bytes_atomic(self, path: Path, data: bytes) -> Path:
        """Write bytes to a temp file in the same directory, then atomically replace."""
        tmp_path = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            async with aiofiles.open(tmp_path, "wb") as f:
                await f.write(data)
            await self._complete_file_operation(tmp_path.replace, path)
            self.record_cache_write(len(data))
            return path
        except Exception:
            try:
                await asyncio.to_thread(_unlink_if_present, tmp_path)
            except Exception:
                pass
            raise

    async def _has_nonempty_snapshot(self, event_id: str) -> bool:
        try:
            path = self._snapshot_path(event_id)
        except ValueError:
            return False
        try:
            info = await aiofiles.os.stat(path)
        except FileNotFoundError:
            return False
        except OSError:
            return True
        return stat.S_ISREG(info.st_mode) and info.st_size > 0

    async def has_live_manual_selection(self, event_id: str, metadata: dict | None = None) -> bool:
        """Return whether ``event_id`` has an active owner photo choice backed by a live file."""
        meta = metadata if metadata is not None else await self.get_snapshot_metadata(event_id)
        if not meta:
            # Display reads treat missing and unreadable metadata alike. A writer must distinguish them.
            return await asyncio.to_thread(has_manual_snapshot_selection, event_id)
        return bool(meta.get("manual_selection")) and await self._has_nonempty_snapshot(event_id)

    @_tracks_media_write
    async def cache_snapshot(
        self,
        event_id: str,
        image_bytes: bytes,
        source: str = "frigate_snapshot",
        event_hints: Optional[dict] = None,
        recording_alignment: Optional[dict] = None,
        film_alignment: Optional[dict] = None,
    ) -> Optional[Path]:
        """Cache a snapshot image.

        Args:
            event_id: Frigate event ID
            image_bytes: JPEG image data

        Returns:
            Path to cached file, or None if caching failed
        """
        if not self._available:
            log.warning("Media cache unavailable; skipping snapshot cache write", error=self._init_error)
            return None
        try:
            async with self._snapshot_commit_lock(event_id):
                if self._snapshot_set_aside(event_id):
                    log.debug("Left a set-aside photo's name alone", event_id=event_id)
                    return None
                stored_metadata = await self.get_snapshot_metadata(event_id)
                metadata = stored_metadata or {}
                has_live_photo = await self._has_nonempty_snapshot(event_id)
                if has_live_photo and (
                    metadata.get("manual_selection")
                    or (stored_metadata is None and await asyncio.to_thread(has_manual_snapshot_selection, event_id))
                ):
                    return self._snapshot_path(event_id)
                path = self._snapshot_path(event_id)
                previous_source = str(metadata.get("source") or "")
                refined = previous_source.startswith(("high_quality_", "hq_candidate_", "video_evidence_"))
                if source.startswith("frigate_") and refined and has_live_photo:
                    if isinstance(event_hints, dict):
                        await self._write_snapshot_metadata(
                            event_id,
                            source=previous_source,
                            event_hints=event_hints,
                            recording_alignment=metadata.get("recording_alignment"),
                        )
                    return path
                await self._write_bytes_atomic(path, image_bytes)
                await self._write_snapshot_metadata(
                    event_id,
                    source=source,
                    event_hints=event_hints,
                    manual_selection=False if metadata.get("manual_selection") else None,
                    recording_alignment=recording_alignment,
                    image_bytes=image_bytes,
                    film_alignment=film_alignment,
                )
                await self.delete_thumbnail(event_id)
            log.debug("Cached snapshot", event_id=event_id, size=len(image_bytes))
            return path
        except Exception as e:
            log.error("Failed to cache snapshot", event_id=event_id, error=str(e))
            return None

    @_tracks_media_write
    async def replace_snapshot(
        self,
        event_id: str,
        image_bytes: bytes,
        source: str = "high_quality_snapshot",
        *,
        automatic: bool = False,
        manual_selection: bool = False,
        manual_candidate_id: str | None = None,
        clear_manual_selection: bool = False,
        expected_manual_selection_updated_at: str | None = None,
        film_alignment: Optional[dict] = None,
    ) -> Optional[Path]:
        """Atomically replace a cached snapshot without exposing partial reads."""
        if not self._available:
            log.warning("Media cache unavailable; skipping snapshot replacement", error=self._init_error)
            return None
        try:
            async with self._snapshot_commit_lock(event_id):
                if not (manual_selection or clear_manual_selection) and self._snapshot_set_aside(event_id):
                    # Only an owner's choice may take the name of a photo that has not gone back yet.
                    log.debug("Left a set-aside photo's name alone", event_id=event_id)
                    return None
                stored_metadata = await self.get_snapshot_metadata(event_id)
                metadata = stored_metadata or {}
                live_manual = (
                    bool(metadata.get("manual_selection")) and await self._has_nonempty_snapshot(event_id)
                    if stored_metadata is not None
                    else await asyncio.to_thread(has_manual_snapshot_selection, event_id)
                )
                manual_choice_changed = (
                    clear_manual_selection
                    and live_manual
                    and (stored_metadata is None or metadata.get("updated_at") != expected_manual_selection_updated_at)
                )
                if (automatic and live_manual) or manual_choice_changed:
                    return self._snapshot_path(event_id)
                stale_manual = bool(metadata.get("manual_selection")) and not live_manual
                path = self._snapshot_path(event_id)

                async def write_sidecar() -> None:
                    await self._write_snapshot_metadata(
                        event_id,
                        source=source,
                        manual_selection=(
                            True if manual_selection else False if (clear_manual_selection or stale_manual) else None
                        ),
                        manual_candidate_id=manual_candidate_id,
                        image_bytes=image_bytes,
                        film_alignment=film_alignment,
                    )

                async def publish() -> None:
                    if manual_selection:
                        # Protection is written before the pixels it protects, so no failure or crash
                        # can leave the owner's photo on disk without the flag that keeps it.
                        sidecar_path = self._snapshot_metadata_path(event_id)
                        previous_sidecar = await asyncio.to_thread(_read_bytes_if_present, sidecar_path)
                        await write_sidecar()
                        try:
                            await self._write_bytes_atomic(path, image_bytes)
                        except Exception:
                            await self._restore_sidecar(event_id, sidecar_path, previous_sidecar)
                            raise
                    else:
                        # Removing protection waits for the replacement pixels, for the same reason.
                        await self._write_bytes_atomic(path, image_bytes)
                        await write_sidecar()
                    await self.delete_thumbnail(event_id)

                # A later writer must see the new pixels and the selection that protects them.
                await finish_started_operation(publish(), name="snapshot_publication")
            log.debug("Replaced cached snapshot", event_id=event_id, size=len(image_bytes))
            return path
        except Exception as e:
            log.error("Failed to replace cached snapshot", event_id=event_id, error=str(e))
            return None

    async def _restore_sidecar(self, event_id: str, sidecar_path: Path, previous: bytes | None) -> None:
        """Undo a protecting sidecar whose photo never landed. Failing to undo it keeps the old photo protected."""
        try:
            if previous is None:
                await asyncio.to_thread(_unlink_if_present, sidecar_path)
            else:
                await self._write_bytes_atomic(sidecar_path, previous)
        except Exception as exc:
            log.warning("Could not restore the photo sidecar after a failed choice", event_id=event_id, error=str(exc))

    async def _write_snapshot_metadata(
        self,
        event_id: str,
        *,
        source: str,
        event_hints: Optional[dict] = None,
        manual_selection: bool | None = None,
        manual_candidate_id: str | None = None,
        recording_alignment: Optional[dict] = None,
        image_bytes: bytes | None = None,
        film_alignment: Optional[dict] = None,
    ) -> None:
        # Snapshot provenance changes as media is upgraded, but event-time
        # localization does not. Preserve those bounded hints so a later clip
        # pass can still crop accurately after Frigate has discarded the event.
        metadata = dict(await self.get_snapshot_metadata(event_id) or {})
        metadata.update(
            {
                "event_id": (
                    _CANDIDATE_CACHE_KEY.fullmatch(event_id).group(1)
                    if _CANDIDATE_CACHE_KEY.fullmatch(event_id)
                    else event_id
                ),
                "source": str(source or "unknown"),
                "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            }
        )
        if manual_selection is not None:
            metadata["manual_selection"] = manual_selection
            metadata["manual_candidate_id"] = manual_candidate_id if manual_selection else None
        if isinstance(event_hints, dict):
            metadata["event_hints"] = event_hints
        if image_bytes is not None:
            # One digest, hashed off the event loop, serves every field below.
            digest = await asyncio.to_thread(image_sha256_hex, image_bytes)
            # Binds this sidecar's provenance to the exact photograph it describes.
            # The image and its sidecar are separate files, so a reader that checks
            # this against the bytes it decoded can never pair new pixels with
            # old provenance, whichever is written first. Hint-only updates keep
            # the existing identity.
            metadata["image_sha256"] = digest
            # Localization refreshed without writing the image cannot redefine its origin.
            metadata["snapshot_photo_hints"] = (
                {"image_sha256": digest, "event_hints": event_hints} if isinstance(event_hints, dict) else None
            )
            metadata["film_alignment"] = film_alignment_for_digest(film_alignment, digest) if image_bytes else None
        metadata.pop("recording_alignment", None)
        if source == "frigate_recording_snapshot" and isinstance(recording_alignment, dict):
            metadata["recording_alignment"] = recording_alignment
        path = self._snapshot_metadata_path(event_id)
        encoded = json.dumps(metadata, sort_keys=True).encode("utf-8")
        await self._write_bytes_atomic(path, encoded)

    @_tracks_media_write
    async def update_snapshot_event_hints(self, event_id: str, event_hints: Optional[dict]) -> bool:
        """Merge fresher event-time hints without rewriting the photograph."""
        if not self._available or not isinstance(event_hints, dict):
            return False
        async with self._snapshot_commit_lock(event_id):
            snapshot_path = await self.get_snapshot_path(event_id)
            if snapshot_path is None or self._snapshot_set_aside(event_id):
                return False
            stored_metadata = await self.get_snapshot_metadata(event_id)
            if stored_metadata is None and await asyncio.to_thread(has_manual_snapshot_selection, event_id):
                # Keep the owner-choice safeguard when the existing sidecar cannot be read.
                return False
            metadata = stored_metadata or {}
            await self._write_snapshot_metadata(
                event_id,
                source=str(metadata.get("source") or "unknown"),
                event_hints=event_hints,
                recording_alignment=metadata.get("recording_alignment"),
            )
        return True

    async def get_snapshot_path(self, event_id: str) -> Optional[Path]:
        """Where the stored photograph lives, or None when there is none."""
        try:
            path = self._snapshot_path(event_id)
        except ValueError:
            return None
        return path if await aiofiles.os.path.exists(path) else None

    async def get_thumbnail_path(self, event_id: str) -> Optional[Path]:
        """Where a cached thumbnail lives, or None when there is none."""
        try:
            path = self._thumbnail_path(event_id)
        except ValueError:
            return None
        if await aiofiles.os.path.exists(path) and not await self._thumbnail_slot_has_snapshot(event_id, path.stem):
            return path
        return None

    async def get_snapshot_metadata(self, event_id: str) -> Optional[dict]:
        """Read cached snapshot metadata, if present and valid."""
        try:
            path = self._snapshot_metadata_path(event_id)
            if not await aiofiles.os.path.exists(path):
                return None
            async with aiofiles.open(path, "r", encoding="utf-8") as f:
                raw = await f.read()
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else None
        except Exception as e:
            log.debug("Failed to read cached snapshot metadata", event_id=event_id, error=str(e))
            return None

    @_tracks_media_write
    async def cache_thumbnail(
        self, event_id: str, image_bytes: bytes, source: str = "frigate_thumbnail"
    ) -> Optional[Path]:
        """Cache a thumbnail image using a key distinct from the canonical snapshot."""
        if not self._available:
            log.warning("Media cache unavailable; skipping thumbnail cache write", error=self._init_error)
            return None
        try:
            path = self._thumbnail_path(event_id)
            async with self._snapshot_commit_lock(path.stem):
                if await self._thumbnail_slot_has_snapshot(event_id, path.stem):
                    return None
                if self._snapshot_set_aside(event_id):
                    return None
                await self._write_bytes_atomic(path, image_bytes)
                await self._write_thumbnail_metadata(event_id, source=source)
            log.debug("Cached thumbnail", event_id=event_id, size=len(image_bytes))
            return path
        except Exception as e:
            log.error("Failed to cache thumbnail", event_id=event_id, error=str(e))
            return None

    async def _write_thumbnail_metadata(self, event_id: str, *, source: str) -> None:
        metadata = {
            "event_id": (
                _CANDIDATE_CACHE_KEY.fullmatch(event_id).group(1)
                if _CANDIDATE_CACHE_KEY.fullmatch(event_id)
                else event_id
            ),
            "source": str(source or "unknown"),
            "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        }
        path = self._thumbnail_metadata_path(event_id)
        encoded = json.dumps(metadata, sort_keys=True).encode("utf-8")
        await self._write_bytes_atomic(path, encoded)

    async def get_thumbnail_metadata(self, event_id: str) -> Optional[dict]:
        """Read cached thumbnail metadata, if present and valid."""
        try:
            path = self._thumbnail_metadata_path(event_id)
            if not await aiofiles.os.path.exists(path):
                return None
            async with aiofiles.open(path, "r", encoding="utf-8") as f:
                raw = await f.read()
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else None
        except Exception as e:
            log.debug("Failed to read cached thumbnail metadata", event_id=event_id, error=str(e))
            return None

    async def _thumbnail_slot_has_snapshot(self, event_id: str, slot_event_id: str) -> bool:
        """A thumbnail path may be the canonical path of a different literal capture ID."""
        metadata = await self.get_thumbnail_metadata(event_id)
        if metadata is None:
            return await asyncio.to_thread(has_manual_snapshot_selection, slot_event_id)
        return metadata.get("event_id") == slot_event_id or "image_sha256" in metadata or "manual_selection" in metadata

    async def get_snapshot(self, event_id: str, *, touch_access: bool = True) -> Optional[bytes]:
        """Get a cached snapshot.

        Args:
            event_id: Frigate event ID
            touch_access: Refresh the cache access time after reading

        Returns:
            Image bytes if cached, None otherwise
        """
        try:
            path = self._snapshot_path(event_id)
            if await aiofiles.os.path.exists(path):
                async with aiofiles.open(path, "rb") as f:
                    data = await f.read()
                if touch_access:
                    self._touch_access_time(path)
                return data
            return None
        except Exception as e:
            log.error("Failed to read cached snapshot", event_id=event_id, error=str(e))
            return None

    async def get_thumbnail(self, event_id: str) -> Optional[bytes]:
        """Get a cached thumbnail.

        Args:
            event_id: Frigate event ID

        Returns:
            Image bytes if cached, None otherwise
        """
        try:
            path = self._thumbnail_path(event_id)
            async with self._snapshot_commit_lock(path.stem):
                if not await aiofiles.os.path.exists(path) or await self._thumbnail_slot_has_snapshot(
                    event_id, path.stem
                ):
                    return None
                async with aiofiles.open(path, "rb") as f:
                    data = await f.read()
                self._touch_access_time(path)
                return data
        except Exception as e:
            log.error("Failed to read cached thumbnail", event_id=event_id, error=str(e))
            return None

    def get_snapshot_sync(self, event_id: str) -> Optional[bytes]:
        """Get a cached snapshot synchronously for in-process classifier helpers."""
        try:
            path = self._snapshot_path(event_id)
            if path.exists():
                data = path.read_bytes()
                self._touch_access_time(path)
                return data
            return None
        except Exception as e:
            log.error("Failed to read cached snapshot synchronously", event_id=event_id, error=str(e))
            return None

    def has_snapshot(self, event_id: str) -> bool:
        """Check if a snapshot is cached (sync version for quick checks)."""
        try:
            return self._snapshot_path(event_id).exists()
        except ValueError:
            # Invalid event_id
            return False

    async def delete_snapshot(self, event_id: str) -> bool:
        """Delete the canonical cached snapshot for an event."""
        try:
            async with self._snapshot_commit_lock(event_id):
                snapshot_path = self._snapshot_path(event_id)
                metadata_path = self._snapshot_metadata_path(event_id)
                if await aiofiles.os.path.exists(snapshot_path):
                    await aiofiles.os.remove(snapshot_path)
                    removed = True
                else:
                    removed = False
                if await aiofiles.os.path.exists(metadata_path):
                    await aiofiles.os.remove(metadata_path)
                    removed = True
                thumbnail_removed = await self.delete_thumbnail(event_id)
                removed = removed or thumbnail_removed
                return removed
        except Exception as e:
            log.error("Failed to delete cached snapshot", event_id=event_id, error=str(e))
            return False

    async def delete_thumbnail(self, event_id: str) -> bool:
        """Delete the cached thumbnail for an event."""
        try:
            thumbnail_path = self._thumbnail_path(event_id)
            metadata_path = self._thumbnail_metadata_path(event_id)
            async with self._snapshot_commit_lock(thumbnail_path.stem):
                if await self._thumbnail_slot_has_snapshot(event_id, thumbnail_path.stem):
                    return False
                removed = False
                if await aiofiles.os.path.exists(thumbnail_path):
                    await aiofiles.os.remove(thumbnail_path)
                    removed = True
                if await aiofiles.os.path.exists(metadata_path):
                    await aiofiles.os.remove(metadata_path)
                    removed = True
                return removed
        except Exception as e:
            log.error("Failed to delete cached thumbnail", event_id=event_id, error=str(e))
            return False

    @_tracks_media_write
    async def cache_clip(self, event_id: str, clip_bytes: bytes) -> Optional[Path]:
        """Cache a video clip.

        Args:
            event_id: Frigate event ID
            clip_bytes: MP4 video data

        Returns:
            Path to cached file, or None if caching failed
        """
        if not self._available:
            log.warning("Media cache unavailable; skipping clip cache write", error=self._init_error)
            return None
        if len(clip_bytes) < _MIN_VALID_CLIP_BYTES:
            log.warning(
                "Refusing to cache stub clip (Frigate clip not retained)",
                event_id=event_id,
                size=len(clip_bytes),
                min_valid_bytes=_MIN_VALID_CLIP_BYTES,
            )
            return None
        try:
            path = self._clip_path(event_id)
            if self._names_set_aside(path):
                return None
            async with aiofiles.open(path, "wb") as f:
                await f.write(clip_bytes)
            self.record_cache_write(len(clip_bytes))
            log.debug("Cached clip", event_id=event_id, size=len(clip_bytes))
            return path
        except Exception as e:
            log.error("Failed to cache clip", event_id=event_id, error=str(e))
            # Clean up partial file
            try:
                path = self._clip_path(event_id)
                await asyncio.to_thread(_unlink_if_present, path)
            except Exception:
                pass
            return None

    @_tracks_media_write
    async def cache_clip_streaming(self, event_id: str, chunks) -> Optional[Path]:
        """Cache a video clip from a stream of chunks.

        Args:
            event_id: Frigate event ID
            chunks: Async iterator of bytes chunks

        Returns:
            Path to cached file, or None if caching failed or file is empty
        """
        if not self._available:
            log.warning("Media cache unavailable; skipping clip cache write", error=self._init_error)
            return None
        try:
            path = self._clip_path(event_id)
            if self._names_set_aside(path):
                return None
            total_size = 0
            async with aiofiles.open(path, "wb") as f:
                async for chunk in chunks:
                    if chunk:
                        await f.write(chunk)
                        total_size += len(chunk)

            if total_size < _MIN_VALID_CLIP_BYTES:
                log.warning(
                    "Downloaded clip is too small to be valid (Frigate clip not retained)",
                    event_id=event_id,
                    size=total_size,
                    min_valid_bytes=_MIN_VALID_CLIP_BYTES,
                )
                # Clean up the stub file so it is not treated as a real clip later
                try:
                    await asyncio.to_thread(_unlink_if_present, path)
                except Exception:
                    pass
                return None

            self.record_cache_write(total_size)
            log.debug("Cached clip (streaming)", event_id=event_id, size=total_size)
            return path
        except Exception as e:
            log.error("Failed to cache clip", event_id=event_id, error=str(e))
            # Clean up partial file
            try:
                path = self._clip_path(event_id)
                await asyncio.to_thread(_unlink_if_present, path)
            except Exception:
                pass
            return None

    @_tracks_media_write
    async def cache_recording_clip(self, event_id: str, clip_bytes: bytes) -> Optional[Path]:
        """Cache a full-visit recording clip."""
        if not self._available:
            log.warning("Media cache unavailable; skipping recording clip cache write", error=self._init_error)
            return None
        if len(clip_bytes) < _MIN_VALID_CLIP_BYTES:
            log.warning(
                "Refusing to cache stub recording clip (Frigate recordings not retained)",
                event_id=event_id,
                size=len(clip_bytes),
                min_valid_bytes=_MIN_VALID_CLIP_BYTES,
            )
            return None
        tmp_path: Path | None = None
        try:
            path = self._recording_clip_path(event_id)
            tmp_path = path.with_name(f".{path.stem}.{uuid.uuid4().hex}.tmp.mp4")
            async with aiofiles.open(tmp_path, "wb") as f:
                await f.write(clip_bytes)
            return await self._commit_recording_clip_candidate(
                event_id,
                path=path,
                tmp_path=tmp_path,
                total_size=len(clip_bytes),
            )
        except Exception as e:
            log.error("Failed to cache recording clip", event_id=event_id, error=str(e))
            return None
        finally:
            if tmp_path is not None:
                try:
                    await asyncio.to_thread(_unlink_if_present, tmp_path)
                except Exception:
                    pass

    async def _commit_recording_clip_candidate(
        self,
        event_id: str,
        *,
        path: Path,
        tmp_path: Path,
        total_size: int,
    ) -> Optional[Path]:
        """Validate and atomically promote a recording candidate without shortening the cache."""
        if total_size < _MIN_VALID_CLIP_BYTES:
            log.warning(
                "Downloaded recording clip is too small to be valid",
                event_id=event_id,
                size=total_size,
                min_valid_bytes=_MIN_VALID_CLIP_BYTES,
            )
            return None

        candidate_duration = await asyncio.to_thread(_clip_duration_seconds, tmp_path)
        if candidate_duration is None or candidate_duration <= 0:
            log.warning(
                "Downloaded recording clip duration could not be measured",
                event_id=event_id,
                size=total_size,
            )
            return None

        async with self._recording_clip_commit_lock(event_id):
            if self._names_set_aside(path):
                await asyncio.to_thread(_unlink_if_present, tmp_path)
                return None
            existing_duration = await asyncio.to_thread(_valid_clip_duration_seconds, path)
            if existing_duration is not None and candidate_duration <= existing_duration:
                log.info(
                    "Retained longer cached recording clip",
                    event_id=event_id,
                    existing_duration_seconds=round(existing_duration, 2),
                    candidate_duration_seconds=round(candidate_duration, 2),
                )
                return path

            await self._complete_file_operation(tmp_path.replace, path)
            self._invalidate_recording_clip_duration_cache(path)
            self.record_cache_write(total_size)
        log.debug(
            "Cached recording clip atomically",
            event_id=event_id,
            size=total_size,
            duration_seconds=round(candidate_duration, 2),
            replaced_duration_seconds=round(existing_duration, 2) if existing_duration is not None else None,
        )
        await self._emit_recording_clip_cached(event_id)
        return path

    @_tracks_media_write
    async def cache_recording_clip_streaming(self, event_id: str, chunks) -> Optional[Path]:
        """Cache a recording clip from a stream of chunks."""
        if not self._available:
            log.warning("Media cache unavailable; skipping recording clip cache write", error=self._init_error)
            return None
        tmp_path: Path | None = None
        try:
            path = self._recording_clip_path(event_id)
            tmp_path = path.with_name(f".{path.stem}.{uuid.uuid4().hex}.tmp.mp4")
            total_size = 0
            async with aiofiles.open(tmp_path, "wb") as f:
                async for chunk in chunks:
                    if chunk:
                        await f.write(chunk)
                        total_size += len(chunk)

            return await self._commit_recording_clip_candidate(
                event_id,
                path=path,
                tmp_path=tmp_path,
                total_size=total_size,
            )
        except Exception as e:
            log.error("Failed to cache recording clip", event_id=event_id, error=str(e))
            return None
        finally:
            if tmp_path is not None:
                try:
                    await asyncio.to_thread(_unlink_if_present, tmp_path)
                except Exception:
                    pass

    def get_clip_path(self, event_id: str) -> Optional[Path]:
        """Get path to a cached clip if it exists and has content.

        Args:
            event_id: Frigate event ID

        Returns:
            Path to cached clip, or None if not cached or empty
        """
        try:
            path = self._clip_path(event_id)
        except ValueError as exc:
            log.warning("Rejected invalid cached clip path", event_id=event_id, error=str(exc))
            return None
        if path.exists():
            stat_result = path.stat()
            size = stat_result.st_size
            if size >= _MIN_VALID_CLIP_BYTES:
                # Update access time for LRU-like behaviour
                self._touch_access_time(path, stat_result=stat_result)
                return path
            else:
                # Remove stub / empty files so they are refetched rather than
                # silently served to callers (e.g. thumbnail generator → OpenCV).
                try:
                    path.unlink()
                    log.warning(
                        "Removed invalid cached clip (stub or empty)",
                        event_id=event_id,
                        size=size,
                        min_valid_bytes=_MIN_VALID_CLIP_BYTES,
                    )
                except Exception:
                    pass
        return None

    def get_recording_clip_path(
        self,
        event_id: str,
        *,
        min_duration_seconds: float | None = None,
    ) -> Optional[Path]:
        """Get path to a cached recording clip if it exists and has content."""
        try:
            path = self._recording_clip_path(event_id)
        except ValueError as exc:
            log.warning("Rejected invalid cached recording clip path", event_id=event_id, error=str(exc))
            return None
        if path.exists():
            stat_result = path.stat()
            size = stat_result.st_size
            if size >= _MIN_VALID_CLIP_BYTES:
                if min_duration_seconds is not None and min_duration_seconds > 0:
                    actual_duration = self._get_cached_recording_clip_duration_seconds(
                        path,
                        stat_result=stat_result,
                    )
                    if actual_duration is None:
                        log.warning(
                            "Cached recording clip duration could not be measured",
                            event_id=event_id,
                            min_duration_seconds=round(float(min_duration_seconds), 2),
                            size=size,
                        )
                        return None
                    if actual_duration < float(min_duration_seconds):
                        log.info(
                            "Retained usable partial recording clip",
                            event_id=event_id,
                            actual_duration_seconds=round(actual_duration, 2),
                            min_duration_seconds=round(float(min_duration_seconds), 2),
                            size=size,
                        )
                        return None
                self._touch_access_time(path, stat_result=stat_result)
                return path
            try:
                path.unlink()
                self._invalidate_recording_clip_duration_cache(path)
                log.warning(
                    "Removed invalid cached recording clip (stub or empty)",
                    event_id=event_id,
                    size=size,
                    min_valid_bytes=_MIN_VALID_CLIP_BYTES,
                )
            except Exception:
                pass
        return None

    def get_recording_clip_duration_seconds(self, event_id: str) -> Optional[float]:
        """Return the measured duration of a valid cached recording clip.

        A ``None`` result means the clip is absent, too small, or cannot be
        decoded sufficiently to measure. Callers must not treat file size alone
        as proof that a retained partial clip is usable.
        """
        path = self.get_recording_clip_path(event_id)
        if path is None:
            return None
        try:
            stat_result = path.stat()
        except OSError:
            return None
        duration = self._get_cached_recording_clip_duration_seconds(
            path,
            stat_result=stat_result,
        )
        if duration is None or duration <= 0:
            return None
        return duration

    def has_clip(self, event_id: str) -> bool:
        """Check if a clip is cached and has valid content (not a stub)."""
        try:
            path = self._clip_path(event_id)
            return path.exists() and path.stat().st_size >= _MIN_VALID_CLIP_BYTES
        except ValueError:
            # Invalid event_id
            return False

    def has_recording_clip(self, event_id: str) -> bool:
        """Check if a recording clip is cached and has valid content."""
        try:
            path = self._recording_clip_path(event_id)
            return path.exists() and path.stat().st_size >= _MIN_VALID_CLIP_BYTES
        except ValueError:
            return False

    @_tracks_media_write
    async def cache_preview_assets(self, event_id: str, sprite_bytes: bytes, manifest_json: str) -> bool:
        """Cache generated timeline preview assets for an event."""
        if not self._available:
            log.warning("Media cache unavailable; skipping preview cache write", error=self._init_error)
            return False
        try:
            sprite_path = self._preview_sprite_path(event_id)
            manifest_path = self._preview_manifest_path(event_id)
            if self._names_set_aside(sprite_path, manifest_path):
                return False
            async with aiofiles.open(sprite_path, "wb") as f:
                await f.write(sprite_bytes)
            async with aiofiles.open(manifest_path, "w", encoding="utf-8") as f:
                await f.write(manifest_json)
            self.record_cache_write(len(sprite_bytes) + len(manifest_json.encode("utf-8")))
            log.debug("Cached preview assets", event_id=event_id, sprite_bytes=len(sprite_bytes))
            return True
        except Exception as e:
            log.error("Failed to cache preview assets", event_id=event_id, error=str(e))
            try:
                sprite_path = self._preview_sprite_path(event_id)
                await asyncio.to_thread(_unlink_if_present, sprite_path)
                manifest_path = self._preview_manifest_path(event_id)
                await asyncio.to_thread(_unlink_if_present, manifest_path)
            except Exception:
                pass
            return False

    async def get_preview_manifest(self, event_id: str) -> Optional[str]:
        """Read cached preview manifest JSON text."""
        try:
            path = self._preview_manifest_path(event_id)
            if await aiofiles.os.path.exists(path):
                async with aiofiles.open(path, "r", encoding="utf-8") as f:
                    data = await f.read()
                self._touch_access_time(path)
                return data
            return None
        except Exception as e:
            log.error("Failed to read cached preview manifest", event_id=event_id, error=str(e))
            return None

    def get_preview_sprite_path(self, event_id: str) -> Optional[Path]:
        """Get path to a cached preview sprite if it exists and has content."""
        try:
            path = self._preview_sprite_path(event_id)
            if path.exists() and path.stat().st_size > 0:
                self._touch_access_time(path)
                return path
            if path.exists() and path.stat().st_size == 0:
                try:
                    path.unlink()
                except Exception:
                    pass
            return None
        except Exception:
            return None
        except Exception:
            # File access error
            return False

    async def delete_cached_media(self, event_id: str):
        """Delete all files owned by this visit, including candidate sidecars."""
        async with (
            self._snapshot_commit_lock(event_id),
            self._recording_clip_commit_lock(event_id),
            self._media_lifecycle_lock(event_id),
        ):
            if self._media_write_owner(event_id) in self.get_active_write_event_ids():
                # A missing-parent visit will be retried by mandatory orphan recovery.
                return
            await self._complete_file_operation(self._delete_visit_files_sync, event_id)
            if not self._kept_copies:
                # Every return pass counts spare copies on disk, and only a return creates one.
                return
            # A capture deleted from history takes its recovery copies with it.
            try:
                safe_id = sanitize_event_id(event_id)
            except ValueError:
                return
            for kept in await asyncio.to_thread(self._kept_copies_sync, safe_id):
                await self._complete_file_operation(_unlink_if_present, kept)
        if self._kept_copies:
            await self._recount_kept_copies()

    @_tracks_media_write
    async def set_manual_snapshot_selection(self, event_id: str, selected: bool) -> None:
        async with self._snapshot_commit_lock(event_id):
            metadata = await self.get_snapshot_metadata(event_id) or {}
            metadata.update(
                event_id=event_id, manual_selection=selected, updated_at=datetime.now(timezone.utc).isoformat()
            )
            await self._write_bytes_atomic(self._snapshot_metadata_path(event_id), json.dumps(metadata).encode())

    @staticmethod
    def _owned_visit_files_sync(event_id: str, paths: list[Path] | None = None) -> list[Path]:
        safe_id = sanitize_event_id(event_id)
        candidates = (
            paths
            if paths is not None
            else [
                path for directory in (SNAPSHOTS_DIR, CLIPS_DIR, PREVIEWS_DIR) for path in directory.glob(f"{safe_id}*")
            ]
        )
        # Resolve every owner before removing sidecars used to disambiguate filenames.
        return [
            path
            for path in candidates
            if path.is_file() and not path.name.endswith(".tmp") and cache_file_event_id(path) == safe_id
        ]

    def _stage_visit_deletion_sync(self, event_id: str, paths: list[Path]) -> list[tuple[Path, Path]]:
        """Move a visit's files to hidden deletion names: gone to every reader, still restorable.

        A rename is quick and touches no file contents, so the slow unlink can happen later
        without holding anything a writer needs. A failure part-way puts every file back.
        """
        return self._stage_paths_sync(self._owned_visit_files_sync(event_id, paths))

    def _stage_paths_sync(self, paths: list[Path], suffix: str = _STAGED_DELETION_SUFFIX) -> list[tuple[Path, Path]]:
        staged: list[tuple[Path, Path]] = []
        try:
            for path in paths:
                target = path.with_name(f".{path.name}.{uuid.uuid4().hex}{suffix}")
                try:
                    path.rename(target)
                except FileNotFoundError:
                    continue
                staged.append((path, target))
        except BaseException:
            try:
                self._restore_staged_deletion_sync(staged)
            except OSError:
                if suffix == _AGE_STAGED_SUFFIX:
                    self._hold_set_aside_names(staged)
                raise
            raise
        return staged

    @staticmethod
    def _restore_staged_deletion_sync(staged: list[tuple[Path, Path]]) -> None:
        for original, target in staged:
            try:
                target.rename(original)
            except FileNotFoundError:
                continue

    @staticmethod
    def _remove_staged_deletions_sync(staged_paths: list[Path]) -> dict[str, int]:
        """Unlink staged files. One that cannot be removed now stays staged for the next sweep."""
        stats = {"snapshots_deleted": 0, "clips_deleted": 0, "previews_deleted": 0, "bytes_freed": 0}
        for path in staged_paths:
            match = _STAGED_DELETION_NAME.fullmatch(path.name) or _AGE_STAGED_NAME.fullmatch(path.name)
            original_name = match.group(1) if match else path.name
            try:
                size = path.stat().st_size
                path.unlink()
            except FileNotFoundError:
                continue
            except OSError as exc:
                log.warning("Could not remove a staged cache file; will retry", path=str(path), error=str(exc))
                continue
            stats["bytes_freed"] += size
            if path.parent == SNAPSHOTS_DIR and original_name.endswith(".jpg"):
                stats["snapshots_deleted"] += 1
            elif path.parent == CLIPS_DIR and original_name.endswith(".mp4"):
                stats["clips_deleted"] += 1
            elif path.parent == PREVIEWS_DIR:
                stats["previews_deleted"] += 1
        return stats

    @staticmethod
    def _staged_deletions_sync() -> list[Path]:
        """Files an earlier sweep decided to delete but could not unlink, including before a restart."""
        staged: list[Path] = []
        for directory in (SNAPSHOTS_DIR, CLIPS_DIR, PREVIEWS_DIR):
            try:
                with os.scandir(directory) as iterator:
                    for entry in iterator:
                        if entry.name.startswith(".") and _STAGED_DELETION_NAME.fullmatch(entry.name):
                            staged.append(Path(entry.path))
            except FileNotFoundError:
                continue
        return staged

    @staticmethod
    def _age_staged_leftovers_sync() -> list[Path]:
        leftovers: list[Path] = []
        for directory in (SNAPSHOTS_DIR, CLIPS_DIR, PREVIEWS_DIR):
            try:
                with os.scandir(directory) as iterator:
                    for entry in iterator:
                        if entry.name.startswith(".") and _AGE_STAGED_NAME.fullmatch(entry.name):
                            leftovers.append(Path(entry.path))
            except FileNotFoundError:
                continue
        return leftovers

    @staticmethod
    def _age_staged_original(staged: Path) -> Path:
        match = _AGE_STAGED_NAME.fullmatch(staged.name)
        if match is None:
            raise ValueError(f"Not an age-staged file: {staged.name}")
        return staged.with_name(match.group(1))

    @staticmethod
    def _name_holds_owner_choice_sync(original: Path) -> bool:
        """Whether the photo now at a canonical photo's name is provably an owner's choice.

        Unlike the eviction check, this fails open: a set-aside copy is deleted only when the sidecar
        reads cleanly, marks a manual selection and names, by hash, the very photo at the name. Any read
        error, missing hash or mismatch keeps both copies.
        """
        name = original.name
        if original.parent != SNAPSHOTS_DIR:
            return False
        stem = name[: -len(".jpg.meta.json")] if name.endswith(".jpg.meta.json") else name.removesuffix(".jpg")
        if stem == name:
            return False
        try:
            sidecar = json.loads((SNAPSHOTS_DIR / f"{stem}.jpg.meta.json").read_text(encoding="utf-8"))
            photo = (SNAPSHOTS_DIR / f"{stem}.jpg").read_bytes()
        except (OSError, ValueError):
            return False
        if not isinstance(sidecar, dict) or sidecar.get("manual_selection") is not True:
            return False
        recorded = sidecar.get("image_sha256")
        return isinstance(recorded, str) and bool(photo) and recorded == image_sha256_hex(photo)

    @classmethod
    def _settle_taken_name_sync(cls, staged: Path, original: Path) -> str:
        """The name came back taken. Only an owner's choice may replace the set-aside copy; anything
        else might be an automatic write, so both are kept and neither is deleted."""
        try:
            if os.path.samefile(staged, original):
                # A crash or a failed unlink left one file under both names; it is already back.
                staged.unlink(missing_ok=True)
                return "finished"
        except FileNotFoundError:
            return "finished"
        if cls._name_holds_owner_choice_sync(original):
            staged.unlink(missing_ok=True)
            return "owner_choice_kept"
        kept = staged.with_name(f".{original.name}.{uuid.uuid4().hex}{_KEPT_BESIDE_SUFFIX}")
        staged.rename(kept)
        log.warning(
            "A set-aside file's name was taken by a newer file; kept both",
            path=str(original),
            kept_as=str(kept),
        )
        return "kept_beside"

    @classmethod
    def _link_age_staged_file_back_sync(cls, staged: Path) -> str | None:
        """Move a left-over file back without ever replacing a file at its name.

        A hard link fails when the name is taken, so nothing published meanwhile is overwritten.
        Returns the outcome, or None when the volume has no hard links.
        """
        original = cls._age_staged_original(staged)
        try:
            os.link(staged, original)
        except FileExistsError:
            return cls._settle_taken_name_sync(staged, original)
        except FileNotFoundError:
            return "finished"
        except OSError as exc:
            if exc.errno in _NO_HARD_LINK_ERRNOS:
                return None
            raise
        try:
            staged.unlink(missing_ok=True)
        except OSError as exc:
            # The file is back; the stray second name is removed by the next pass.
            log.debug("Could not remove a returned file's set-aside name", path=str(staged), error=str(exc))
        return "returned"

    @classmethod
    def _rename_age_staged_file_back_sync(cls, staged: Path) -> str:
        """The fallback without hard links. Callers hold the visit's commit locks, so no writer publishes meanwhile."""
        original = cls._age_staged_original(staged)
        try:
            if original.exists():
                return cls._settle_taken_name_sync(staged, original)
            staged.rename(original)
        except FileNotFoundError:
            return "finished"
        return "returned"

    async def _return_age_staged_file(self, staged: Path) -> str:
        outcome = await self._complete_file_operation(self._link_age_staged_file_back_sync, staged)
        if outcome is not None:
            return outcome
        # Without hard links the move is a check and a rename, so every visit the name could
        # belong to is locked, in sorted order: a literal ID can end in _thumb, _recording or _preview.
        original = self._age_staged_original(staged)
        owners = sorted(possible_cache_owners(cache_name_event_id(original.name), [original]))
        async with AsyncExitStack() as locks:
            for owner in owners:
                await locks.enter_async_context(self._snapshot_commit_lock(owner))
                await locks.enter_async_context(self._recording_clip_commit_lock(owner))
            return await self._complete_file_operation(self._rename_age_staged_file_back_sync, staged)

    @staticmethod
    def _kept_copies_sync(event_id: str | None = None) -> list[Path]:
        """Recovery copies on disk, all of them or one capture's."""
        kept: list[Path] = []
        for directory in (SNAPSHOTS_DIR, CLIPS_DIR, PREVIEWS_DIR):
            try:
                with os.scandir(directory) as iterator:
                    for entry in iterator:
                        if not entry.name.startswith("."):
                            continue
                        match = _KEPT_BESIDE_NAME.fullmatch(entry.name)
                        if match and (event_id is None or cache_name_event_id(match.group(1)) == event_id):
                            kept.append(Path(entry.path))
            except FileNotFoundError:
                continue
        return kept

    @property
    def kept_copies_count(self) -> int:
        """Recovery copies kept beside a newer file at their name; Health shows them while any exist."""
        return self._kept_copies

    def _sync_kept_copies_count(self, count: int) -> None:
        self._kept_copies = count
        if self._kept_copies:
            from app.services.error_diagnostics import error_diagnostics_history

            error_diagnostics_history.record(
                source="media_cache",
                component="media_cache",
                reason_code="media_kept_copies",
                message="Cached media kept as recovery copies beside newer files at their names.",
                severity="warning",
                context={"files": self._kept_copies},
            )

    async def _recount_kept_copies(self) -> None:
        self._sync_kept_copies_count(len(await asyncio.to_thread(self._kept_copies_sync)))

    @property
    def set_aside_pending_count(self) -> int:
        """Files set aside by an interrupted cleanup that have not gone back yet, as last read from disk."""
        return len(self._set_aside_pending)

    def _names_set_aside(self, *paths: Path) -> bool:
        """An automatic writer leaves alone a name whose set-aside copy has not gone back yet."""
        return any(path in self._set_aside_pending for path in paths)

    def _snapshot_set_aside(self, event_id: str) -> bool:
        """Whether this capture's photo, its sidecar or its thumbnail is still set aside."""
        if not self._set_aside_pending:
            return False
        try:
            photo = self._snapshot_path(event_id)
            thumbnail = self._thumbnail_path(event_id)
        except ValueError:
            return False
        return self._names_set_aside(
            photo, self._snapshot_metadata_path(event_id), thumbnail, thumbnail.with_suffix(".jpg.meta.json")
        )

    def _visit_has_set_aside(self, event_ids: set[str]) -> bool:
        return any(cache_name_event_id(path.name) in event_ids for path in self._set_aside_pending)

    def _hold_set_aside_names(self, staged: list[tuple[Path, Path]]) -> None:
        """Hold every name whose restore was not proved. It reads nothing from disk: right after an I/O
        error the disk is the least trustworthy witness, and the next return rebuilds the set anyway."""
        self._set_aside_pending.update(original for original, _target in staged)

    async def return_age_staged_files(self) -> int:
        """Put back files an interrupted age cleanup staged, so the next age cleanup decides again.

        Run at startup before any media service, and by the storage sweep under the housekeeping lock,
        when no age cleanup can be running. Nothing is overwritten and nothing is deleted except a
        set-aside copy an owner's choice has replaced. A file that cannot be moved now stays set aside,
        unharmed, and automatic writers leave its name alone until it goes back.
        """
        returned = 0
        pending: set[Path] = set()
        for staged in await asyncio.to_thread(self._age_staged_leftovers_sync):
            try:
                returned += int(await self._return_age_staged_file(staged) == "returned")
            except OSError as exc:
                pending.add(self._age_staged_original(staged))
                log.warning(
                    "Could not return a file an interrupted age cleanup set aside; will retry",
                    path=str(staged),
                    error=str(exc),
                )
        # Rebuilt from what is on disk now, so it is the same after a restart.
        self._set_aside_pending = pending
        await self._recount_kept_copies()
        if returned:
            log.info("Returned files an interrupted age cleanup had set aside", files=returned)
        if pending:
            from app.services.error_diagnostics import error_diagnostics_history

            error_diagnostics_history.record(
                source="media_cache",
                component="media_cache",
                reason_code="media_set_aside_unreturned",
                message="Cached media set aside by an interrupted cleanup could not be returned yet.",
                severity="warning",
                context={"files": len(pending)},
            )
        return returned

    def _delete_visit_files_sync(self, event_id: str, paths: list[Path] | None = None) -> int:
        owned = self._owned_visit_files_sync(event_id, paths)
        bytes_freed = 0
        for path in owned:
            try:
                size = path.stat().st_size
                path.unlink()
            except FileNotFoundError:
                continue
            bytes_freed += size
        return bytes_freed

    @staticmethod
    def _discover_empty_files_sync() -> tuple[list[Path], list[Path], list[Path]]:
        empty_snapshots: list[Path] = []
        empty_clips: list[Path] = []
        empty_previews: list[Path] = []
        for path in SNAPSHOTS_DIR.glob("*.jpg"):
            try:
                if path.stat().st_size == 0:
                    empty_snapshots.append(path)
            except OSError:
                continue
        for path in CLIPS_DIR.glob("*.mp4"):
            try:
                if path.stat().st_size == 0:
                    empty_clips.append(path)
            except OSError:
                continue
        for path in PREVIEWS_DIR.glob("*"):
            try:
                if path.is_file() and path.stat().st_size == 0:
                    empty_previews.append(path)
            except OSError:
                continue
        return empty_snapshots, empty_clips, empty_previews

    @staticmethod
    def _remove_empty_snapshot_locked_sync(path: Path) -> bool:
        try:
            if path.stat().st_size != 0:
                return False
            path.unlink()
        except FileNotFoundError:
            return False
        meta_path = path.with_suffix(".jpg.meta.json")
        if meta_path.is_file():
            try:
                parsed = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, ValueError, TypeError):
                parsed = None
            if isinstance(parsed, dict) and isinstance(parsed.get("event_hints"), dict) and parsed["event_hints"]:
                # Preserve event-time localization hints while clearing stale photo identity/selection.
                cleaned = {
                    key: value
                    for key, value in parsed.items()
                    if key
                    not in {
                        "manual_selection",
                        "manual_candidate_id",
                        "image_sha256",
                        "film_alignment",
                        "snapshot_photo_hints",
                        "recording_alignment",
                    }
                }
                tmp_path = meta_path.with_name(f"{meta_path.name}.{uuid.uuid4().hex}.tmp")
                try:
                    tmp_path.write_bytes(json.dumps(cleaned, sort_keys=True).encode("utf-8"))
                    tmp_path.replace(meta_path)
                except OSError:
                    _unlink_if_present(tmp_path)
            else:
                _unlink_if_present(meta_path)
        if not path.name.endswith("_thumb.jpg"):
            stem = path.stem
            thumb_path = path.with_name(f"{stem}_thumb.jpg")
            thumb_meta_path = path.with_name(f"{stem}_thumb.jpg.meta.json")
            try:
                thumb_meta = (
                    json.loads(thumb_meta_path.read_text(encoding="utf-8")) if thumb_meta_path.is_file() else None
                )
            except (OSError, ValueError, TypeError):
                thumb_meta = None
            if isinstance(thumb_meta, dict) and thumb_meta.get("source") == "snapshot_derived":
                _unlink_if_present(thumb_path)
                _unlink_if_present(thumb_meta_path)
        log.debug("Removed empty snapshot", path=str(path))
        return True

    @staticmethod
    def _remove_empty_file_if_zero_sync(path: Path) -> bool:
        try:
            if not path.is_file() or path.stat().st_size != 0:
                return False
            path.unlink()
            return True
        except FileNotFoundError:
            return False

    async def cleanup_empty_files(self) -> dict:
        """Delete empty/corrupt cached files (0-byte files) under per-event locks."""
        stats = {"snapshots_deleted": 0, "clips_deleted": 0, "previews_deleted": 0}
        empty_snapshots, empty_clips, empty_previews = await asyncio.to_thread(self._discover_empty_files_sync)

        for path in empty_snapshots:
            # A thumbnail name can also be the literal ID of a camera capture.
            owners = {path.stem}
            if path.stem.endswith("_thumb"):
                owners.add(path.stem[:-6])
            else:
                owners.add(f"{path.stem}_thumb")
            write_owners = {self._media_write_owner(owner) for owner in owners}
            async with AsyncExitStack() as locks:
                for owner in sorted(owners):
                    await locks.enter_async_context(self._snapshot_commit_lock(owner))
                for owner in sorted(write_owners):
                    await locks.enter_async_context(self._media_lifecycle_lock(owner))
                if write_owners & self.get_active_write_event_ids():
                    continue
                try:
                    if await self._complete_file_operation(self._remove_empty_snapshot_locked_sync, path):
                        stats["snapshots_deleted"] += 1
                except Exception as e:
                    log.warning("Failed to delete empty snapshot", path=str(path), error=str(e))

        for path in empty_clips:
            # A streaming writer's hidden file is empty until its first chunk; its lease is the clip's.
            named = _clip_named_by_its_writer(path)
            event_id = cache_name_event_id(named.name)
            owners = {self._media_write_owner(owner) for owner in possible_cache_owners(event_id, [named])}
            async with self._recording_clip_commit_lock(event_id), AsyncExitStack() as leases:
                for owner in sorted(owners):
                    await leases.enter_async_context(self._media_lifecycle_lock(owner))
                if owners & self.get_active_write_event_ids():
                    continue
                try:
                    if await self._complete_file_operation(self._remove_empty_file_if_zero_sync, path):
                        stats["clips_deleted"] += 1
                        log.debug("Removed empty clip", path=str(path))
                except Exception as e:
                    log.warning("Failed to delete empty clip", path=str(path), error=str(e))

        for path in empty_previews:
            stem = path.stem
            owner = self._media_write_owner(stem)
            async with self._media_lifecycle_lock(owner):
                if owner in self.get_active_write_event_ids():
                    continue
                try:
                    if await self._complete_file_operation(self._remove_empty_file_if_zero_sync, path):
                        stats["previews_deleted"] += 1
                        log.debug("Removed empty preview artifact", path=str(path))
                except Exception as e:
                    log.warning("Failed to delete empty preview artifact", path=str(path), error=str(e))

        if stats["snapshots_deleted"] > 0 or stats["clips_deleted"] > 0 or stats["previews_deleted"] > 0:
            log.info("Empty file cleanup complete", **stats)
        return stats

    @staticmethod
    def _collect_media_groups_sync(cutoff: float) -> list[tuple[str, str, str, list[Path]]]:
        groups: list[tuple[str, str, str, list[Path]]] = []
        for directory, kind, media_suffix in (
            (SNAPSHOTS_DIR, "snapshots", ".jpg"),
            (CLIPS_DIR, "clips", ".mp4"),
            (PREVIEWS_DIR, "previews", ".jpg"),
        ):
            if not directory.exists():
                continue
            visits: dict[str, list[Path]] = {}
            aged_visits = set()
            for path in directory.iterdir():
                if path.name.endswith(".tmp"):
                    continue
                try:
                    info = path.stat()
                except OSError:
                    continue
                if not stat.S_ISREG(info.st_mode):
                    continue
                event_id = cache_file_event_id(path)
                visits.setdefault(event_id, []).append(path)
                if info.st_mtime < cutoff:
                    aged_visits.add(event_id)
            # Keep newer siblings in the group for the final age and ownership check.
            groups.extend(
                (kind, media_suffix, event_id, paths) for event_id, paths in visits.items() if event_id in aged_visits
            )
        return groups

    def _stage_aged_paths_sync(
        self, target_paths: list[Path], cutoff: float, media_suffix: str
    ) -> list[tuple[Path, Path]]:
        """Stage a group for deletion only if its newest media file is still older than the cutoff."""
        live_paths: list[tuple[Path, os.stat_result]] = []
        for path in target_paths:
            try:
                info = path.stat()
            except FileNotFoundError:
                continue
            if stat.S_ISREG(info.st_mode):
                live_paths.append((path, info))
        if not live_paths:
            return []
        media_stats = [info for path, info in live_paths if path.name.endswith(media_suffix)]
        newest_write = max(info.st_mtime for info in (media_stats or [info for _, info in live_paths]))
        if newest_write >= cutoff:
            return []
        return self._stage_paths_sync([path for path, _info in live_paths], _AGE_STAGED_SUFFIX)

    @staticmethod
    async def _cached_media_visit_rows(possible_owners: set[str]) -> list[dict]:
        from app.database import get_db
        from app.repositories.detection_repository import DetectionRepository

        # A plain read: it holds no SQLite lock once it returns.
        async with get_db() as db:
            return await DetectionRepository(db).list_cached_media_visits(sorted(possible_owners))

    @staticmethod
    async def _settle_staged_age_group(
        kind: str, event_id: str, possible_owners: set[str], staged: list[tuple[Path, Path]]
    ) -> list[tuple[Path, Path]]:
        """Recheck the parents and record the eviction in one short, file-free write.

        Returns the staged files to put back: all of them for a visit favourited meanwhile, every photograph
        of one held for review meanwhile, and the main photograph of one confirmed meanwhile.
        """
        from app.database import get_db
        from app.repositories.detection_repository import DetectionRepository
        from app.repositories.processing_job_repository import ProcessingJobRepository
        from app.services.high_quality_snapshot_service import HQ_PROCESSING_PIPELINE

        async with get_db() as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                rows = await DetectionRepository(db).list_cached_media_visits(sorted(possible_owners))
                if any(row["is_favorite"] or (kind == "snapshots" and row["held_for_review"]) for row in rows):
                    await db.rollback()
                    return staged
                returned: list[tuple[Path, Path]] = []
                if kind == "snapshots":
                    confirmed = {row["event_id"] for row in rows if row.get("owner_confirmed")}
                    returned = [
                        pair
                        for pair in staged
                        if any(is_canonical_snapshot_file(owner, pair[0]) for owner in confirmed)
                    ]
                    if len(returned) < len(staged):
                        await ProcessingJobRepository(db).mark_storage_evicted(HQ_PROCESSING_PIPELINE, event_id)
                await db.commit()
                return returned
            except BaseException:
                await db.rollback()
                raise

    async def _age_media_group(
        self,
        *,
        kind: str,
        media_suffix: str,
        event_id: str,
        paths: list[Path],
        cutoff: float,
        protected_event_ids: set[str],
        protected_snapshot_event_ids: set[str],
        canonical_protected: set[str],
    ) -> tuple[int, int, int]:
        """Age one visit's group without holding SQLite's writer lock across disk I/O.

        The caller holds the group's media locks, so no writer touches its files meanwhile. The files
        are staged by rename, the final check and eviction marker share one short transaction, and the
        unlink runs after it with no connection open. Returns (deleted_count, bytes_freed, protected_skipped).
        """
        from app.services.high_quality_snapshot_service import high_quality_snapshot_service

        possible_owners = possible_cache_owners(event_id, paths)
        active = high_quality_snapshot_service.get_active_event_ids() | self.get_active_write_event_ids()
        if possible_owners & (protected_event_ids | active):
            return 0, 0, len(paths)
        if kind == "snapshots" and (possible_owners & protected_snapshot_event_ids):
            return 0, 0, len(paths)
        if self._visit_has_set_aside(possible_owners):
            # Part of this visit has not gone back yet; it is judged once it has.
            return 0, 0, len(paths)

        rows = await self._cached_media_visit_rows(possible_owners)
        if any(row["is_favorite"] or (kind == "snapshots" and row["held_for_review"]) for row in rows):
            return 0, 0, len(paths)
        kept_paths: list[Path] = []
        if kind == "snapshots":
            db_confirmed = {row["event_id"] for row in rows if row.get("owner_confirmed")}
            protected_owners = {
                owner
                for owner in possible_owners
                if owner in canonical_protected
                or owner in db_confirmed
                or await asyncio.to_thread(has_manual_snapshot_selection, owner)
            }
            kept_paths = [
                path for path in paths if any(is_canonical_snapshot_file(owner, path) for owner in protected_owners)
            ]
        target_paths = [path for path in paths if path not in kept_paths]
        if not target_paths:
            return 0, 0, len(kept_paths)
        staged = await self._complete_file_operation(self._stage_aged_paths_sync, target_paths, cutoff, media_suffix)
        if not staged:
            return 0, 0, len(kept_paths)
        try:
            returned = await self._settle_staged_age_group(kind, event_id, possible_owners, staged)
        except BaseException:
            await self._put_back_or_hold(staged)
            raise
        if returned:
            await self._put_back_or_hold(returned)
        removed = await self._complete_file_operation(
            self._remove_staged_deletions_sync,
            [target for original, target in staged if (original, target) not in returned],
        )
        return removed[f"{kind}_deleted"], removed["bytes_freed"], len(kept_paths) + len(returned)

    async def _put_back_or_hold(self, staged: list[tuple[Path, Path]]) -> None:
        """Restore staged files. Any that cannot go back now are held: automatic writers leave their
        names alone until the storage sweep returns them."""
        try:
            await self._complete_file_operation(self._restore_staged_deletion_sync, staged)
        except OSError:
            self._hold_set_aside_names(staged)
            raise

    async def cleanup_old_media(
        self,
        retention_days: int,
        protected_event_ids: Optional[set[str]] = None,
        protected_snapshot_event_ids: Optional[set[str]] = None,
        protected_canonical_photo_event_ids: Optional[set[str]] = None,
    ) -> dict:
        from app.services.high_quality_snapshot_service import high_quality_snapshot_service

        empty_stats = await self.cleanup_empty_files()
        stats = {**empty_stats, "bytes_freed": 0, "protected_skipped": 0}
        if retention_days <= 0:
            return stats

        protected = set(protected_event_ids or ())
        snapshot_protected = set(protected_snapshot_event_ids or ())
        canonical_protected = set(protected_canonical_photo_event_ids or ())
        cutoff = (datetime.now() - timedelta(days=retention_days)).timestamp()
        groups = await asyncio.to_thread(self._collect_media_groups_sync, cutoff)

        for kind, media_suffix, event_id, paths in groups:
            possible_owners = possible_cache_owners(event_id, paths)
            active = high_quality_snapshot_service.get_active_event_ids() | self.get_active_write_event_ids()
            exemptions = protected | active | (snapshot_protected if kind == "snapshots" else set())
            if possible_owners & exemptions:
                stats["protected_skipped"] += len(paths)
                continue
            # The housekeeping lock is held while this group's files are staged, so the storage sweep
            # never mistakes them for ones an interrupted run left behind. It is released between
            # groups, so a long cleanup never holds the sweep or a manual cleanup off for its length.
            async with (
                self.housekeeping_lock,
                self._snapshot_commit_lock(event_id),
                self._recording_clip_commit_lock(event_id),
                AsyncExitStack() as leases,
            ):
                owners = {self._media_write_owner(owner) for owner in possible_owners}
                for owner in sorted(owners):
                    await leases.enter_async_context(self._media_lifecycle_lock(owner))
                try:
                    deleted_count, bytes_freed, protected_skipped = await finish_started_operation(
                        self._age_media_group(
                            kind=kind,
                            media_suffix=media_suffix,
                            event_id=event_id,
                            paths=paths,
                            cutoff=cutoff,
                            protected_event_ids=protected,
                            protected_snapshot_event_ids=snapshot_protected,
                            canonical_protected=canonical_protected,
                        ),
                        name="media_age_cleanup",
                    )
                except OSError as exc:
                    log.warning("Failed to age cached visit media", event_id=event_id, kind=kind, error=str(exc))
                    continue
                stats[f"{kind}_deleted"] += deleted_count
                stats["bytes_freed"] += bytes_freed
                stats["protected_skipped"] += protected_skipped

        log.info("Media cache cleanup complete", **stats)
        return stats

    async def clear_all(self) -> dict:
        stats = await asyncio.to_thread(self._clear_all_sync)
        await self._recount_kept_copies()
        return stats

    def _clear_all_sync(self) -> dict:
        """Delete ALL cached media files."""
        stats = {"snapshots_deleted": 0, "clips_deleted": 0, "previews_deleted": 0, "bytes_freed": 0}

        # Recovery copies go with everything else.
        for path in self._kept_copies_sync():
            try:
                size = path.stat().st_size
                path.unlink()
                stats["bytes_freed"] += size
            except Exception as e:
                log.warning("Failed to delete a recovery copy", path=str(path), error=str(e))

        # Clean all snapshots and metadata sidecars
        for path in SNAPSHOTS_DIR.glob("*.jpg"):
            try:
                size = path.stat().st_size
                path.unlink()
                stats["snapshots_deleted"] += 1
                stats["bytes_freed"] += size
            except Exception as e:
                log.warning("Failed to delete snapshot", path=str(path), error=str(e))
        for path in SNAPSHOTS_DIR.glob("*.meta.json"):
            try:
                size = path.stat().st_size
                path.unlink()
                stats["bytes_freed"] += size
            except Exception as e:
                log.warning("Failed to delete snapshot metadata", path=str(path), error=str(e))

        # Clean all clips and metadata sidecars
        for path in CLIPS_DIR.glob("*.mp4"):
            try:
                size = path.stat().st_size
                path.unlink()
                stats["clips_deleted"] += 1
                stats["bytes_freed"] += size
            except Exception as e:
                log.warning("Failed to delete clip", path=str(path), error=str(e))
        for path in CLIPS_DIR.glob("*.meta.json"):
            try:
                size = path.stat().st_size
                path.unlink()
                stats["bytes_freed"] += size
            except Exception as e:
                log.warning("Failed to delete clip metadata", path=str(path), error=str(e))

        # Clean all previews
        for path in PREVIEWS_DIR.glob("*"):
            try:
                if path.is_file():
                    size = path.stat().st_size
                    path.unlink()
                    stats["previews_deleted"] += 1
                    stats["bytes_freed"] += size
            except Exception as e:
                log.warning("Failed to delete preview asset", path=str(path), error=str(e))

        log.info("Cleared all media cache", **stats)
        return stats

    def _get_cache_stats_sync(self) -> dict:
        """Get cache statistics using a single os.scandir() pass per directory.

        Returns:
            Dict with cache stats
        """
        snapshot_count = 0
        snapshot_size = 0
        clip_count = 0
        clip_size = 0
        preview_count = 0
        preview_size = 0
        film_count = 0
        film_size = 0
        garden_count = 0
        garden_size = 0
        oldest_mtime: float | None = None
        newest_mtime: float | None = None

        def _note_mtime(mtime: float) -> None:
            nonlocal oldest_mtime, newest_mtime
            if oldest_mtime is None or mtime < oldest_mtime:
                oldest_mtime = mtime
            if newest_mtime is None or mtime > newest_mtime:
                newest_mtime = mtime

        # Single pass over snapshots: photographs, `.meta.json` sidecars, and recovery copies.
        try:
            with os.scandir(SNAPSHOTS_DIR) as iterator:
                for entry in iterator:
                    name = entry.name
                    if name.startswith("."):
                        if _KEPT_BESIDE_NAME.fullmatch(name):
                            try:
                                snapshot_size += entry.stat().st_size
                            except Exception:
                                pass
                        continue
                    if name.endswith(".jpg"):
                        try:
                            st = entry.stat()
                            snapshot_count += 1
                            snapshot_size += st.st_size
                            _note_mtime(st.st_mtime)
                        except Exception:
                            pass
                    elif name.endswith(".meta.json"):
                        try:
                            snapshot_size += entry.stat().st_size
                        except Exception:
                            pass
        except FileNotFoundError:
            pass

        # Single pass over clips: recordings, `.meta.json` sidecars, and recovery copies.
        try:
            with os.scandir(CLIPS_DIR) as iterator:
                for entry in iterator:
                    name = entry.name
                    if name.startswith("."):
                        if _KEPT_BESIDE_NAME.fullmatch(name):
                            try:
                                clip_size += entry.stat().st_size
                            except Exception:
                                pass
                        continue
                    if name.endswith(".mp4"):
                        try:
                            st = entry.stat()
                            clip_count += 1
                            clip_size += st.st_size
                            _note_mtime(st.st_mtime)
                        except Exception:
                            pass
                    elif name.endswith(".meta.json"):
                        try:
                            clip_size += entry.stat().st_size
                        except Exception:
                            pass
        except FileNotFoundError:
            pass

        # Single pass over previews: preview assets and recovery copies.
        try:
            with os.scandir(PREVIEWS_DIR) as iterator:
                for entry in iterator:
                    name = entry.name
                    if name.startswith("."):
                        if _KEPT_BESIDE_NAME.fullmatch(name):
                            try:
                                preview_size += entry.stat().st_size
                            except Exception:
                                pass
                        continue
                    if name.endswith(".tmp"):
                        continue
                    try:
                        if not entry.is_file():
                            continue
                        st = entry.stat()
                        preview_count += 1
                        preview_size += st.st_size
                        _note_mtime(st.st_mtime)
                    except Exception:
                        pass
        except FileNotFoundError:
            pass

        # Visit films are kept media under the same base directory; leaving
        # them out understates the very figure Settings calls Space used.
        try:
            with os.scandir(FILMS_DIR) as iterator:
                for entry in iterator:
                    name = entry.name
                    if name.startswith(".") or not name.endswith(".webm"):
                        continue
                    try:
                        st = entry.stat()
                        film_count += 1
                        film_size += st.st_size
                        _note_mtime(st.st_mtime)
                    except Exception:
                        pass
        except FileNotFoundError:
            pass

        # Confirmed Garden animals' kept photographs and clips live under the same base folder.
        try:
            with os.scandir(GARDEN_DIR) as iterator:
                for entry in iterator:
                    name = entry.name
                    if name.startswith(".") or not name.endswith((".jpg", ".mp4")):
                        continue
                    try:
                        st = entry.stat()
                        garden_count += 1
                        garden_size += st.st_size
                        _note_mtime(st.st_mtime)
                    except Exception:
                        pass
        except FileNotFoundError:
            pass

        oldest_file = datetime.fromtimestamp(oldest_mtime) if oldest_mtime is not None else None
        newest_file = datetime.fromtimestamp(newest_mtime) if newest_mtime is not None else None

        total_size = snapshot_size + clip_size + preview_size + film_size + garden_size
        return {
            "snapshot_count": snapshot_count,
            "snapshot_size_bytes": snapshot_size,
            "snapshot_size_mb": round(snapshot_size / (1024 * 1024), 2),
            "clip_count": clip_count,
            "clip_size_bytes": clip_size,
            "clip_size_mb": round(clip_size / (1024 * 1024), 2),
            "preview_count": preview_count,
            "preview_size_bytes": preview_size,
            "preview_size_mb": round(preview_size / (1024 * 1024), 2),
            "film_count": film_count,
            "film_size_bytes": film_size,
            "film_size_mb": round(film_size / (1024 * 1024), 2),
            "garden_count": garden_count,
            "garden_size_bytes": garden_size,
            "garden_size_mb": round(garden_size / (1024 * 1024), 2),
            "total_size_bytes": total_size,
            "total_size_mb": round(total_size / (1024 * 1024), 2),
            "oldest_file": oldest_file.isoformat() if oldest_file else None,
            "newest_file": newest_file.isoformat() if newest_file else None,
        }

    async def get_cache_stats(self) -> dict:
        """Walk the cache on a worker thread, one walk at a time.

        The walk stats every cached file. On a local disk that is milliseconds;
        on a FUSE or network mount with tens of thousands of files it can be
        tens of seconds, and the owner system checks ask for it once a minute
        from every open owner page. Run inline it stalled every other request
        for the duration. Run per request it would start one walk per tab and
        per client retry against the same slow disk, so concurrent callers
        share the walk already in flight, and a caller that gives up does not
        cancel it for the others.
        """
        loop = asyncio.get_running_loop()
        in_flight = self._cache_stats_walk
        if in_flight is None or in_flight[0] is not loop or in_flight[1].done():
            walk = loop.create_task(self._walk_cache_stats_off_loop())
            self._cache_stats_walk = (loop, walk)
        else:
            walk = in_flight[1]
        return await asyncio.shield(walk)

    async def _walk_cache_stats_off_loop(self) -> dict:
        started = time.perf_counter()
        stats = await asyncio.to_thread(self._get_cache_stats_sync)
        duration_ms = (time.perf_counter() - started) * 1000.0
        if duration_ms >= SLOW_CACHE_WALK_WARN_MS:
            log.warning(
                "Slow media cache walk",
                duration_ms=round(duration_ms, 1),
                files=stats["snapshot_count"]
                + stats["clip_count"]
                + stats["preview_count"]
                + stats.get("film_count", 0)
                + stats.get("garden_count", 0),
                cache_dir=str(CACHE_BASE_DIR),
            )
        return stats

    def get_status(self) -> dict:
        """Return cache availability and path diagnostics for startup logging."""
        base_exists = CACHE_BASE_DIR.exists()
        snapshots_exists = SNAPSHOTS_DIR.exists()
        clips_exists = CLIPS_DIR.exists()
        previews_exists = PREVIEWS_DIR.exists()
        return {
            "available": self._available,
            "init_error": self._init_error,
            "base_dir": str(CACHE_BASE_DIR),
            "base_exists": base_exists,
            "base_writable": os.access(CACHE_BASE_DIR, os.W_OK | os.X_OK) if base_exists else False,
            "snapshots_dir": str(SNAPSHOTS_DIR),
            "snapshots_exists": snapshots_exists,
            "snapshots_writable": os.access(SNAPSHOTS_DIR, os.W_OK | os.X_OK) if snapshots_exists else False,
            "clips_dir": str(CLIPS_DIR),
            "clips_exists": clips_exists,
            "clips_writable": os.access(CLIPS_DIR, os.W_OK | os.X_OK) if clips_exists else False,
            "previews_dir": str(PREVIEWS_DIR),
            "previews_exists": previews_exists,
            "previews_writable": os.access(PREVIEWS_DIR, os.W_OK | os.X_OK) if previews_exists else False,
            "process_uid_gid": get_process_uid_gid(),
        }


# Global singleton
media_cache = MediaCacheService()
