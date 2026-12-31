"""Keep a confirmed Garden animal's full photograph and Frigate clip after Frigate lets them go.

A domestic bird's photograph may be YA-WAMF's own copy of the whole frame its bird model
classified: kept when the bird is routed to Garden, or taken from the bird record it was moved
from when Frigate no longer has a snapshot. The clip is only ever Frigate's.

The database row in garden_kept_media is the authority. A file is only ever served
when its row says it is kept, its capture is confirmed and its bytes still match the
recorded checksum; any other file in the garden folder is swept. Paths come from
validated capture IDs, never from Frigate event IDs.
"""

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta
import hashlib
import math
import os
from pathlib import Path
import re
import sqlite3
import time
from typing import Literal
import uuid

import aiofiles
import aiofiles.os
from fastapi import HTTPException
import httpx
import structlog

from app.config import settings
from app.database import get_db
from app.models.garden_media import ClipState, KeptMediaEntry, KeptMediaRecord, PhotoSource, PhotoState
from app.repositories.garden_repository import GardenCapture, GardenRepository
from app.services import garden_motion_privacy
from app.services import media_cache as cache_module
from app.services.garden_capture_policy import garden_collection_cameras, safe_event_id
from app.services.garden_media_policy import (
    CLIP_SETTLE_GRACE,
    MIN_CLIP_BYTES,
    RETRY_AFTER,
    SHORT_RETRY_AFTER,
    classified_frame_kept,
    classified_frame_reference,
    decision_image_sha256,
    frigate_clip_error_state,
    frigate_photo_error_state,
    keep_plan,
    kept_media_retention_days,
    motion_clip_window,
    own_copy_due,
    photo_outcome,
    settled_missing_source,
    valid_capture_id,
    within_retention,
)
from app.utils.api_datetime import utc_naive_now

log = structlog.get_logger()

MediaKind = Literal["photo", "clip"]
_SUFFIX: dict[MediaKind, str] = {"photo": ".jpg", "clip": ".mp4"}
_KEPT_FILE = re.compile(r"([a-f0-9]{32})\.(jpg|mp4)")
_STALE_TEMPORARY_SECONDS = 3600


def media_dir() -> Path:
    return cache_module.GARDEN_DIR


def kept_path(capture_id: str, kind: MediaKind) -> Path:
    """The only way a Garden media path is built: a validated capture ID, proven inside the folder."""
    if not valid_capture_id(capture_id):
        raise ValueError("Invalid Garden capture ID")
    base = os.path.normpath(str(media_dir()))
    candidate = os.path.normpath(os.path.join(base, capture_id + _SUFFIX[kind]))
    if not candidate.startswith(base + os.sep):
        raise ValueError("Garden media path escapes its folder")
    return Path(candidate)


def kept_bytes_on_disk(capture_ids: list[str]) -> dict[str, int]:
    """Each capture's kept photo and clip bytes really on disk; a file that has gone counts nothing."""
    sizes: dict[str, int] = {}
    for capture_id in capture_ids:
        total = 0
        for kind in _SUFFIX:
            try:
                total += kept_path(capture_id, kind).stat().st_size
            except (OSError, ValueError):
                continue
        sizes[capture_id] = total
    return sizes


def _temporary_path(capture_id: str, kind: MediaKind) -> Path:
    final = kept_path(capture_id, kind)
    return final.with_name(f".{final.stem}.{uuid.uuid4().hex}.tmp")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sweep_sync(directory: Path, keep: set[tuple[str, str]], now: float) -> int:
    if not directory.is_dir():
        return 0
    removed = 0
    for path in directory.iterdir():
        try:
            if not path.is_file():
                continue
            if path.name.startswith(".") and path.name.endswith(".tmp"):
                if now - path.stat().st_mtime > _STALE_TEMPORARY_SECONDS:
                    path.unlink(missing_ok=True)
                continue
            match = _KEPT_FILE.fullmatch(path.name)
            if match and (match.group(1), "photo" if match.group(2) == "jpg" else "clip") not in keep:
                path.unlink(missing_ok=True)
                removed += 1
        except FileNotFoundError:
            continue
    return removed


def _unlink(paths: list[Path]) -> None:
    for path in paths:
        path.unlink(missing_ok=True)


def _from_bird_record(capture: GardenCapture) -> bool:
    """A domestic bird moved from bird history, whose hidden record still holds YA-WAMF's photos."""
    route = capture.domestic_route
    return bool(route and route.origin == "moved_from_birds" and route.detection_id is not None)


class GardenMediaCache:
    def __init__(self) -> None:
        # One capture at a time; sweeps and commits share a short lock so a sweep
        # never removes a file between its rename and its database row.
        self._collect_lock = asyncio.Lock()
        self._commit_lock = asyncio.Lock()

    @staticmethod
    def clips_wanted() -> bool:
        return bool(settings.frigate.clips_enabled and settings.media_cache.cache_clips)

    @staticmethod
    def retention_days() -> int:
        return kept_media_retention_days(settings.media_cache.retention_days, settings.maintenance.retention_days)

    async def collect_one(self) -> None:
        """Backfill: keep one confirmed capture whose media is still due, newest first."""
        from app.services.classifier_service import garden_inference_pressure
        from app.services.garden_identification import bird_work_pending

        cameras = garden_collection_cameras()
        if (
            not cameras
            or not cache_module.media_cache.available
            or self._collect_lock.locked()
            or bird_work_pending(garden_inference_pressure())
        ):
            return
        now = utc_naive_now()
        days = self.retention_days()
        since = (now - timedelta(days=days)).isoformat() if days > 0 else None
        async with get_db() as db:
            capture = await GardenRepository(db).next_media_to_keep(
                cameras, since=since, clips=self.clips_wanted(), now=now.isoformat()
            )
        if capture is not None:
            await self.collect(capture.id)

    async def collect(self, capture_id: str) -> None:
        """Keep what a confirmed capture still has upstream. Failures never touch the review."""
        if not valid_capture_id(capture_id) or not cache_module.media_cache.available:
            return
        async with self._collect_lock:
            try:
                await self._collect(capture_id)
            except (
                OSError,
                ValueError,
                TypeError,
                KeyError,
                TimeoutError,
                HTTPException,
                httpx.HTTPError,
                sqlite3.Error,
            ) as error:
                log.info("garden_media_keep_unavailable", capture_id=capture_id, reason=type(error).__name__)
                await self._defer(capture_id)

    async def _defer(self, capture_id: str) -> None:
        """A failed attempt waits an hour, so one stubborn capture cannot hold up the backfill.

        The row is read and rewritten under the commit lock, as every other read-and-write of it is:
        keep_classified_frame may keep a photo at any moment, and a deferral written from an older
        read would put the row back to retry and let the sweep delete that photo.
        """
        try:
            async with self._commit_lock:
                async with get_db() as db:
                    repo = GardenRepository(db)
                    original = await repo.get(capture_id)
                    if original is None or original.status != "confirmed":
                        return
                    previous = await repo.kept_media_record(capture_id) or KeptMediaRecord(photo_state="retry")
                    await repo.save_kept_media(
                        original, replace(previous, retry_after=(utc_naive_now() + RETRY_AFTER).isoformat())
                    )
        except sqlite3.Error as error:
            log.warning("garden_media_defer_failed", capture_id=capture_id, reason=type(error).__name__)

    async def _collect(self, capture_id: str) -> None:
        generation = garden_motion_privacy.generation
        async with get_db() as db:
            repo = GardenRepository(db)
            original = await repo.get(capture_id)
            previous = await repo.kept_media_record(capture_id) if original else None
        if original is None:
            return
        now = utc_naive_now()
        observed_dt = datetime.fromisoformat(original.observed_at)
        settling = (now - observed_dt) < CLIP_SETTLE_GRACE
        plan = keep_plan(
            status=original.status,
            motion=bool(original.motion_source),
            camera_enabled=original.camera in garden_collection_cameras(),
            within_window=within_retention(observed_dt, now, self.retention_days()),
            clips_wanted=self.clips_wanted(),
            state=previous,
            now_iso=now.isoformat(),
            from_bird_record=_from_bird_record(original),
        )
        if not plan.anything:
            return
        await aiofiles.os.makedirs(media_dir(), exist_ok=True)
        staged: dict[MediaKind, Path] = {}
        try:
            window = None
            if original.motion_source:
                window = (original.motion_source.clip_start, original.motion_source.clip_end)
            else:
                revoked, window = await self._frigate_event(original)
                if revoked:
                    return
            record = previous or KeptMediaRecord(photo_state="retry")
            if plan.photo:
                state, source, image = await self._fetch_photo(original, previous)
                record = replace(record, photo_state=state, photo_source=source, photo_sha256=None, photo_bytes=None)
                if state == "kept" and image is not None:
                    staged["photo"] = _temporary_path(capture_id, "photo")
                    async with aiofiles.open(staged["photo"], "wb") as output:
                        await output.write(image)
                    record = replace(record, photo_sha256=hashlib.sha256(image).hexdigest(), photo_bytes=len(image))
            if plan.clip:
                if original.motion_source:
                    clip_state, clip_path, kept_window = await self._fetch_motion_clip(original, settling=settling)
                    if kept_window is not None:
                        window = kept_window
                else:
                    clip_state, clip_path = await self._fetch_clip(original, window is not None, settling=settling)
                record = replace(record, clip_state=clip_state, clip_sha256=None, clip_bytes=None)
                if clip_path is not None:
                    staged["clip"] = clip_path
                    size = (await aiofiles.os.stat(clip_path)).st_size
                    record = replace(
                        record,
                        clip_sha256=await asyncio.to_thread(_sha256_file, clip_path),
                        clip_bytes=size,
                    )
            if window is None:
                observed = datetime.fromisoformat(original.observed_at + "+00:00").timestamp()
                window = (observed, observed)
            retry = "retry" in (record.photo_state, record.clip_state)
            retry_delay = SHORT_RETRY_AFTER if (settling and record.clip_state == "retry") else RETRY_AFTER
            record = replace(
                record,
                source_start=window[0],
                source_end=window[1],
                retry_after=(now + retry_delay).isoformat() if retry else None,
            )
            await self._commit(original, previous, record, staged, generation)
        finally:
            await asyncio.to_thread(_unlink, list(staged.values()))

    async def _frigate_event(self, original: GardenCapture) -> tuple[bool, tuple[float, float] | None]:
        """Whether Frigate has since revoked the event, and its recording window when Frigate has one."""
        from app.services.broadcaster import broadcaster
        from app.services.frigate_client import frigate_client

        if not safe_event_id(original.frigate_event):
            return False, None
        event = await frigate_client.get_event(original.frigate_event)
        if not isinstance(event, dict):
            return False, None
        label = str(event.get("label", "")).lower()
        if event.get("false_positive") or label in {"person", "human"}:
            # The same veto the crop collector applies: a revoked event keeps nothing.
            async with garden_motion_privacy.lock:
                garden_motion_privacy.invalidate()
                async with get_db() as db:
                    await GardenRepository(db).block_capture(original.id)
            await broadcaster.broadcast({"type": "garden_history_changed"})
            await self.sweep()
            return True, None
        if event.get("camera") != original.camera:
            raise ValueError("Garden event camera differs from its capture")
        start, end = event.get("start_time"), event.get("end_time")
        if all(type(value) in (int, float) and math.isfinite(value) for value in (start, end)) and start <= end:
            return False, (float(start), float(end))
        return False, None

    async def _fetch_photo(
        self, original: GardenCapture, previous: KeptMediaRecord | None
    ) -> tuple[PhotoState, PhotoSource, bytes | None]:
        if original.motion_source:
            async with get_db() as db:
                image = await GardenRepository(db).motion_photo(original.id)
            sha = hashlib.sha256(image).hexdigest() if image else None
            return (
                photo_outcome(image, expected_sha256=original.motion_source.image_sha256, sha256=sha),
                "motion_photo",
                image,
            )
        from app.services.frigate_client import frigate_client

        if not safe_event_id(original.frigate_event):
            # Nothing can be asked for or looked up by this ID, so the outcome is final.
            return "missing", settled_missing_source(from_bird_record=_from_bird_record(original)), None
        # Frigate said it no longer had the snapshot before; it never takes an event back.
        if own_copy_due(previous, from_bird_record=_from_bird_record(original)):
            return await self._classified_frame(original)
        if not original.has_snapshot:
            state: PhotoState = "missing"
        else:
            # The same request the record and the automatic check read, so the checksum compares.
            image, error = await frigate_client.get_snapshot_with_error(original.frigate_event, crop=False)
            if image:
                return self._decision_outcome(original, image), "frigate_snapshot", image
            state = frigate_photo_error_state(error)
        if state == "missing" and _from_bird_record(original):
            return await self._classified_frame(original)
        return state, "frigate_snapshot", None

    @staticmethod
    def _decision_outcome(original: GardenCapture, image: bytes) -> PhotoState:
        expected = decision_image_sha256(
            original.automatic_check.image_sha256 if original.automatic_check else None,
            original.identification.image_sha256 if original.identification else None,
        )
        outcome = photo_outcome(image, expected_sha256=expected, sha256=hashlib.sha256(image).hexdigest())
        if outcome == "changed":
            log.warning("garden_media_photo_differs_from_decision", capture_id=original.id)
        return outcome

    async def _classified_frame(self, original: GardenCapture) -> tuple[PhotoState, PhotoSource, bytes | None]:
        """The whole frame the bird record this capture was moved from was classified on, from YA-WAMF's copy."""
        from app.repositories.detection_repository import DetectionRepository

        event_id = str(original.frigate_event)
        media = cache_module.media_cache
        # The media cache replaces a record photo and its provenance under this lock; reading all
        # three outside it could pair a crop written in between with the frame's provenance.
        async with media._snapshot_commit_lock(event_id):
            metadata = await media.get_snapshot_metadata(event_id) or {}
            async with get_db() as db:
                choices = await DetectionRepository(db).list_snapshot_candidates(event_id)
            frame = classified_frame_reference(event_id, metadata, choices)
            image = await media.get_snapshot(frame.reference) if frame else None
        if frame is None or not image:
            log.info("garden_media_classified_frame_unavailable", capture_id=original.id)
            return "missing", "classified_frame", None
        digest = hashlib.sha256(image).hexdigest()
        if frame.sha256 is not None and digest != frame.sha256:
            log.warning("garden_media_classified_frame_differs", capture_id=original.id)
            return "changed", "classified_frame", None
        return self._decision_outcome(original, image), "classified_frame", image

    async def keep_classified_frame(self, capture_id: str, image: bytes | None, source: str | None) -> bool:
        """Keep the whole frame a domestic bird was classified on as its Garden photograph.

        Called as the bird is routed to Garden, while YA-WAMF still holds the bytes it read:
        Frigate may keep nothing for a bird that never moved. A crop is not kept here; the
        collector then asks Frigate for the whole snapshot as it does for any capture. This runs
        on the event path, so it never waits for a collection in progress; the record is read and
        written under the short commit lock, and a photo already kept is left as it is.
        """
        if not valid_capture_id(capture_id) or not cache_module.media_cache.available:
            return False
        if not image or not classified_frame_kept(source):
            return False
        if photo_outcome(image, expected_sha256=None, sha256=None) != "kept":
            return False
        generation = garden_motion_privacy.generation
        staged = _temporary_path(capture_id, "photo")
        try:
            await aiofiles.os.makedirs(media_dir(), exist_ok=True)
            async with aiofiles.open(staged, "wb") as output:
                await output.write(image)
            async with garden_motion_privacy.lock:
                if generation != garden_motion_privacy.generation:
                    return False
                async with self._commit_lock:
                    async with get_db() as db:
                        repo = GardenRepository(db)
                        capture = await repo.get(capture_id)
                        previous = await repo.kept_media_record(capture_id) if capture else None
                        if capture is None or capture.status != "confirmed" or capture.motion_source:
                            return False
                        if previous is not None and previous.photo_state == "kept":
                            return False
                        observed = datetime.fromisoformat(capture.observed_at + "+00:00").timestamp()
                        record = replace(
                            previous or KeptMediaRecord(photo_state="kept", source_start=observed, source_end=observed),
                            photo_state="kept",
                            photo_source="classified_frame",
                            photo_sha256=hashlib.sha256(image).hexdigest(),
                            photo_bytes=len(image),
                        )
                        final = kept_path(capture_id, "photo")
                        await aiofiles.os.replace(staged, final)
                        try:
                            saved = await repo.save_kept_media(capture, record)
                        except BaseException:
                            await asyncio.to_thread(_unlink, [final])
                            raise
                        if not saved:
                            await asyncio.to_thread(_unlink, [final])
                            return False
                        cache_module.media_cache.record_cache_write(len(image))
        except (OSError, ValueError, sqlite3.Error) as error:
            log.info("garden_media_classified_frame_not_kept", capture_id=capture_id, reason=type(error).__name__)
            return False
        finally:
            await asyncio.to_thread(_unlink, [staged])
        log.info("garden_media_kept", capture_id=capture_id, photo="kept", photo_source="classified_frame")
        return True

    async def _fetch_clip(
        self, original: GardenCapture, has_event: bool, *, settling: bool = False
    ) -> tuple[ClipState, Path | None]:
        from app.services.frigate_client import frigate_client

        event_id = original.frigate_event
        # The clip proxy serves event IDs of at most 64 characters; a longer one could never play.
        if not safe_event_id(event_id) or len(event_id) > 64:
            return "missing", None
        destination = _temporary_path(original.id, "clip")
        downloaded, error = await frigate_client.download_clip_to_file(event_id, str(destination))
        if not downloaded:
            await asyncio.to_thread(_unlink, [destination])
            # Without event metadata a failed clip is most likely gone with it.
            return ("missing" if not has_event else frigate_clip_error_state(error, settling=settling)), None
        if (await aiofiles.os.stat(destination)).st_size < MIN_CLIP_BYTES:
            await asyncio.to_thread(_unlink, [destination])
            return "missing", None
        return "kept", destination

    @staticmethod
    async def _person_overlap(camera: str, start: float, end: float) -> bool:
        from app.models.garden_motion import MOTION_PADDING_SECONDS
        from app.services.frigate_client import frigate_client

        padded_start = start - MOTION_PADDING_SECONDS
        padded_end = end + MOTION_PADDING_SECONDS
        for label in ("person", "human"):
            events = await frigate_client.list_events(
                camera=camera, label=label, before=padded_end, has_snapshot=False, limit=100
            )
            if len(events) >= 100:
                return True
            for event in events:
                event_start, event_end = event.get("start_time"), event.get("end_time")
                if type(event_start) not in (float, int) or not math.isfinite(event_start):
                    return True
                if event_end is None:
                    return True
                if type(event_end) not in (float, int) or not math.isfinite(event_end):
                    return True
                if event_start <= padded_end and event_end >= padded_start:
                    return True
        return False

    async def resolve_motion_clip_window(self, original: GardenCapture) -> tuple[int, int] | None:
        """Person-checked recording window for a motion capture.

        Prefers the owner's configured full-visit recording padding when enabled; if Frigate reports
        a person in that wider margin, falls back to the scanned core window; if a person overlaps
        the core window too, refuses the clip.
        """
        source = original.motion_source
        if source is None:
            return None
        desired = motion_clip_window(
            source.clip_start,
            source.clip_end,
            recording_clip_enabled=settings.frigate.recording_clip_enabled,
            before_seconds=settings.frigate.recording_clip_before_seconds,
            after_seconds=settings.frigate.recording_clip_after_seconds,
        )
        if not await self._person_overlap(source.camera, float(desired[0]), float(desired[1])):
            return desired
        core = motion_clip_window(
            source.clip_start,
            source.clip_end,
            recording_clip_enabled=False,
            before_seconds=0,
            after_seconds=0,
        )
        if core != desired and not await self._person_overlap(source.camera, float(core[0]), float(core[1])):
            return core
        return None

    async def _fetch_motion_clip(
        self, original: GardenCapture, *, settling: bool = False
    ) -> tuple[ClipState, Path | None, tuple[float, float] | None]:
        from app.services.frigate_client import FrigateEventsFetchError, frigate_client

        source = original.motion_source
        if source is None:
            return "missing", None, None
        try:
            window = await self.resolve_motion_clip_window(original)
        except (FrigateEventsFetchError, httpx.HTTPError, TimeoutError):
            return "retry", None, None
        if window is None:
            return "missing", None, None
        start, end = window
        clip_bytes, error = await frigate_client.get_recording_clip_with_error(source.camera, start, end)
        if not clip_bytes:
            return frigate_clip_error_state(error, settling=settling), None, None
        if len(clip_bytes) < MIN_CLIP_BYTES:
            return "missing", None, None
        destination = _temporary_path(original.id, "clip")
        async with aiofiles.open(destination, "wb") as output:
            await output.write(clip_bytes)
        return "kept", destination, (float(start), float(end))

    async def _commit(
        self,
        original: GardenCapture,
        previous: KeptMediaRecord | None,
        record: KeptMediaRecord,
        staged: dict[MediaKind, Path],
        generation: int,
    ) -> None:
        """Save what one collection found, only if nothing else wrote the capture's media meanwhile.

        A collection waits on Frigate for seconds, and keep_classified_frame writes without waiting
        for it. Saving a record planned from the older state would overwrite a photo kept in
        between, and the sweep would then delete its file; the next pass plans from the new state.
        """
        async with garden_motion_privacy.lock:
            if generation != garden_motion_privacy.generation:
                return
            async with self._commit_lock:
                async with get_db() as db:
                    repo = GardenRepository(db)
                    current = await repo.get(original.id)
                    if current is None or current.status != "confirmed" or current != original:
                        return
                    if await repo.kept_media_record(original.id) != previous:
                        log.info("garden_media_changed_during_collection", capture_id=original.id)
                        return
                    promoted = []
                    promoted_bytes = 0
                    for kind, path in list(staged.items()):
                        final = kept_path(original.id, kind)
                        await aiofiles.os.replace(path, final)
                        staged.pop(kind)
                        promoted.append(final)
                        promoted_bytes += (record.photo_bytes or 0) if kind == "photo" else (record.clip_bytes or 0)
                    try:
                        saved = await repo.save_kept_media(original, record)
                    except BaseException:
                        await asyncio.to_thread(_unlink, promoted)
                        raise
                    if not saved:
                        await asyncio.to_thread(_unlink, promoted)
                        return
                    if promoted:
                        cache_module.media_cache.record_cache_write(promoted_bytes)
                    from app.services.capture_diagnostics_service import capture_diagnostics_service

                    media_status = (
                        "error"
                        if record.photo_state == "changed"
                        else (
                            "ok"
                            if record.photo_state == "kept" and record.clip_state in (None, "kept")
                            else ("info" if "retry" in (record.photo_state, record.clip_state) else "skipped")
                        )
                    )
                    await capture_diagnostics_service.record_step(
                        "garden",
                        original.id,
                        stage="media",
                        status=media_status,
                        title="Garden media retention updated",
                        summary=f"Photo {record.photo_state}; clip {record.clip_state or 'not_requested'}",
                        data={
                            "photo_state": record.photo_state,
                            "photo_source": record.photo_source,
                            "photo_bytes": record.photo_bytes,
                            "clip_state": record.clip_state,
                            "clip_bytes": record.clip_bytes,
                            "source_start": record.source_start,
                            "source_end": record.source_end,
                        },
                        db=db,
                    )
        log.info(
            "garden_media_kept",
            capture_id=original.id,
            photo=record.photo_state,
            clip=record.clip_state,
        )

    async def photo(self, capture: GardenCapture) -> bytes | None:
        """The kept photograph, only while it is confirmed and still the recorded evidence."""
        if capture.status != "confirmed" or not capture.kept_photo_sha256:
            return None
        try:
            async with aiofiles.open(kept_path(capture.id, "photo"), "rb") as source:
                image = await source.read()
        except (OSError, ValueError) as error:
            log.warning("garden_kept_photo_unreadable", capture_id=capture.id, reason=type(error).__name__)
            return None
        if hashlib.sha256(image).hexdigest() != capture.kept_photo_sha256:
            log.warning("garden_kept_photo_differs", capture_id=capture.id)
            return None
        return image

    async def event_clip(self, event_id: str) -> tuple[bool, Path | None]:
        """Whether a Frigate event is a Garden capture's, and its kept clip when one may be served."""
        try:
            async with get_db() as db:
                garden, capture_id, size = await GardenRepository(db).garden_clip(event_id)
        except sqlite3.Error as error:
            log.warning("garden_kept_clip_lookup_failed", reason=type(error).__name__)
            return False, None
        if capture_id is None:
            return garden, None
        path = kept_path(capture_id, "clip")
        try:
            info = await aiofiles.os.stat(path)
        except OSError:
            return True, None
        return True, (path if info.st_size == size else None)

    async def capture_clip(self, capture_id: str) -> Path | None:
        """The kept clip for a confirmed Garden capture by ID, verified on disk."""
        if not valid_capture_id(capture_id):
            return None
        try:
            async with get_db() as db:
                kept, size = await GardenRepository(db).garden_capture_clip(capture_id)
        except sqlite3.Error as error:
            log.warning("garden_kept_clip_lookup_failed", reason=type(error).__name__)
            return None
        if not kept or size is None:
            return None
        path = kept_path(capture_id, "clip")
        try:
            info = await aiofiles.os.stat(path)
        except OSError:
            return None
        return path if info.st_size == size else None

    async def sweep(self) -> int:
        """Delete every file the database no longer keeps: dismissed, revoked, expired or evicted."""
        async with self._commit_lock:
            async with get_db() as db:
                keep = await GardenRepository(db).kept_media_files()
            removed = await asyncio.to_thread(_sweep_sync, media_dir(), keep, time.time())
        if removed:
            log.info("garden_media_swept", removed=removed)
        return removed

    async def apply_retention(self, now: datetime | None = None) -> int:
        """Age kept media out with the bird media setting; the capture's history follows its own rule."""
        days = self.retention_days()
        if days > 0:
            cutoff = (now or utc_naive_now()) - timedelta(days=days)
            async with get_db() as db:
                repo = GardenRepository(db)
                await repo.evict_kept_media(await repo.kept_media_observed_before(cutoff))
        return await self.sweep()

    async def entries(self) -> list[KeptMediaEntry]:
        async with get_db() as db:
            return await GardenRepository(db).kept_media_entries()

    async def evict(self, capture_ids: list[str]) -> dict[str, int]:
        """Release kept media. Returns the bytes each capture really freed on disk, which may be none."""
        valid = [value for value in capture_ids if valid_capture_id(value)]
        before = await asyncio.to_thread(kept_bytes_on_disk, valid)
        async with get_db() as db:
            await GardenRepository(db).evict_kept_media(valid)
        await self.sweep()
        after = await asyncio.to_thread(kept_bytes_on_disk, valid)
        return {capture_id: max(0, before[capture_id] - after[capture_id]) for capture_id in valid}


garden_media_cache = GardenMediaCache()
