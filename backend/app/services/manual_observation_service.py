from __future__ import annotations

import asyncio
import hashlib
import os
import re
import shutil
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiofiles
import aiosqlite
import cv2
import structlog
from fastapi import HTTPException, UploadFile
from PIL import Image, ImageOps

from app.config import settings
from app.database import get_db
from app.repositories.detection_repository import Detection, DetectionRepository
from app.repositories.manual_observation_repository import ManualObservationDraft, ManualObservationRepository
from app.services.capture_time import captured_at_from_image, captured_at_from_mp4
from app.services.classifier_service import get_classifier
from app.services.taxonomy.taxonomy_service import taxonomy_service
from app.utils.calendar_day import instance_timezone
from app.utils.api_datetime import utc_naive_datetime, utc_naive_now
from app.utils.image_io import MAX_IMAGE_BYTES, MAX_IMAGE_PIXELS, load_rgb_image
from app.utils.tasks import create_background_task


log = structlog.get_logger()
MAX_VIDEO_BYTES = 250 * 1024 * 1024
DRAFT_RETENTION_DAYS = 7
ALLOWED_MEDIA = {
    "image/jpeg": ("image", ".jpg"),
    "image/png": ("image", ".png"),
    "image/webp": ("image", ".webp"),
    "video/mp4": ("video", ".mp4"),
    "video/quicktime": ("video", ".mov"),
    "video/webm": ("video", ".webm"),
}
GPS_INFO_TAG = 34853
SCENE_MAX_EDGE = 1920
CHOSEN_PHOTO_FILENAME = "photo.jpg"
# Only ISO base media files carry a movie header; WebM has no creation time worth trusting.
VIDEO_METADATA_CONTENT_TYPES = {"video/mp4", "video/quicktime"}


@dataclass(frozen=True, slots=True)
class UploadMetadata:
    """What an upload's own metadata says about the sighting. Every field is optional."""

    coordinates: tuple[float, float] | None = None
    captured_at: datetime | None = None
    captured_at_source: str | None = None


def species_photo_filename(position: int, *, scene: bool = False) -> str:
    return f"species-{position}-scene.jpg" if scene else f"species-{position}.jpg"


def _name_key(value: object) -> str:
    return " ".join(str(value or "").replace("_", " ").split()).casefold()


def _replace_chosen_photo(draft_dir: Path, content: bytes) -> bool:
    """Atomically make ``content`` a saved upload's photo. Returns whether it changed."""
    chosen = draft_dir / CHOSEN_PHOTO_FILENAME
    if chosen.is_file() and chosen.read_bytes() == content:
        return False
    staging = draft_dir / f".{CHOSEN_PHOTO_FILENAME}.{uuid.uuid4().hex}.tmp"
    try:
        staging.write_bytes(content)
        os.replace(staging, chosen)
    finally:
        staging.unlink(missing_ok=True)
    return True


def _result_for_species(results: list[dict], names: list[str | None]) -> tuple[int, dict] | None:
    """Find the suggestion a confirmed name refers to, whichever of its names the person used."""
    wanted = {_name_key(name) for name in names if _name_key(name)}
    for position, item in enumerate(results):
        known = {_name_key(item.get(key)) for key in ("label", "scientific_name", "common_name")}
        if wanted & known:
            return position, item
    return None


def _write_species_photos(draft_dir: Path, source_path: Path, results: list[dict]) -> list[dict]:
    """Save each suggested species' own best frame so the photo can follow the species a person confirms.

    A video can hold several species. The analysis already knows, per species, the frame and bird box
    that scored it best; without this the record's photo would be whichever bird the first frame shows.
    """
    from app.services.video_snapshot_service import extract_video_snapshots

    for stale in draft_dir.glob("species-*.jpg"):
        stale.unlink(missing_ok=True)
    evidences = [item.pop("_video_snapshot_evidence", None) for item in results]
    for position, (item, images) in enumerate(zip(results, extract_video_snapshots(source_path, evidences))):
        if images is not None:
            _save_species_photo(draft_dir, position, images)
            item["photo"] = {"frame_offset_seconds": evidences[position].get("frame_offset_seconds")}
    return results


def _save_species_photo(draft_dir: Path, position: int, images: tuple[Image.Image, Image.Image]) -> None:
    portrait, scene = images
    scene = scene.copy()
    scene.thumbnail((SCENE_MAX_EDGE, SCENE_MAX_EDGE), Image.Resampling.LANCZOS)
    portrait.save(draft_dir / species_photo_filename(position), "JPEG", quality=92, optimize=True)
    scene.save(draft_dir / species_photo_filename(position, scene=True), "JPEG", quality=88, optimize=True)


def _species_photo_from_stored_evidence(draft_dir: Path, source_path: Path, position: int, item: dict) -> Path | None:
    """Build one species' photo for a video analysed before photos were saved per species.

    Those analyses stored the classifier's evidence with each suggestion, so the frame can still be found.
    """
    from app.services.video_snapshot_service import extract_video_snapshots

    images = extract_video_snapshots(source_path, [item.get("_video_snapshot_evidence")])[0]
    if images is None:
        return None
    _save_species_photo(draft_dir, position, images)
    return draft_dir / species_photo_filename(position)


def _rational_as_float(value: object) -> float:
    if isinstance(value, (tuple, list)) and len(value) == 2:
        numerator, denominator = value
        denominator_value = float(denominator)
        if denominator_value == 0:
            raise ValueError("Invalid zero EXIF rational denominator")
        return float(numerator) / denominator_value
    return float(value)


def _gps_coordinates_from_ifd(gps: object) -> tuple[float, float] | None:
    """Return validated decimal coordinates from a Pillow GPS IFD."""
    if not hasattr(gps, "get"):
        return None
    try:
        latitude_values = gps.get(2)
        longitude_values = gps.get(4)
        if not latitude_values or not longitude_values or len(latitude_values) != 3 or len(longitude_values) != 3:
            return None

        def decimal(values: object, maximum_degrees: float) -> float:
            degrees, minutes, seconds = (_rational_as_float(item) for item in values)
            if not (0 <= degrees <= maximum_degrees and 0 <= minutes < 60 and 0 <= seconds < 60):
                raise ValueError("Invalid EXIF GPS degrees, minutes, or seconds")
            if degrees == maximum_degrees and (minutes or seconds):
                raise ValueError("EXIF GPS coordinate exceeds its axis limit")
            return degrees + minutes / 60 + seconds / 3600

        latitude = decimal(latitude_values, 90)
        longitude = decimal(longitude_values, 180)
        latitude_ref = gps.get(1)
        longitude_ref = gps.get(3)
        if isinstance(latitude_ref, bytes):
            latitude_ref = latitude_ref.decode("ascii", errors="ignore")
        if isinstance(longitude_ref, bytes):
            longitude_ref = longitude_ref.decode("ascii", errors="ignore")
        latitude_ref = str(latitude_ref or "").strip().upper()
        longitude_ref = str(longitude_ref or "").strip().upper()
        if latitude_ref not in {"N", "S"} or longitude_ref not in {"E", "W"}:
            return None
        if latitude_ref == "S":
            latitude *= -1
        if longitude_ref == "W":
            longitude *= -1
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            return None
        return round(latitude, 7), round(longitude, 7)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


async def _prepare_classification_results(results: list[dict], classifier: object) -> list[dict]:
    """Attach the runtime and user-facing taxonomy evidence used for manual review."""
    try:
        status = classifier.get_status()
    except Exception:
        status = {}
    model_id = str(status.get("effective_model_id") or status.get("active_model_id") or "").strip() or None
    provider = str(status.get("active_provider") or "").strip() or None
    backend = str(status.get("inference_backend") or "").strip() or None
    try:
        from app.services.model_manager import REMOTE_REGISTRY

        model = next((item for item in REMOTE_REGISTRY if item.get("id") == model_id), None)
    except Exception:
        model = None
    model_name = str((model or {}).get("name") or "").strip() or None

    prepared = [dict(item) for item in results]
    for item in prepared:
        if not item.get("model_id"):
            item["model_id"] = model_id
        if not item.get("model_name"):
            item["model_name"] = model_name
        if not item.get("inference_provider"):
            item["inference_provider"] = provider
        if not item.get("inference_backend"):
            item["inference_backend"] = backend
        if not item.get("input_source"):
            item["input_source"] = "full_frame"
        if item.get("input_is_cropped") is None:
            item["input_is_cropped"] = "crop" in str(item.get("input_source") or "")

    async def add_taxonomy(item: dict) -> None:
        label = str(item.get("label") or "").strip()
        if not label:
            return
        try:
            names = await asyncio.wait_for(taxonomy_service.get_names(label), timeout=5)
        except Exception as exc:
            log.warning("Manual observation taxonomy lookup failed", label=label, error=str(exc))
            return
        # A miss hands back the label as its scientific name; it names nothing (#1166).
        if names.get("is_not_found"):
            return
        for key in ("scientific_name", "common_name", "taxa_id"):
            if names.get(key) is not None:
                item[key] = names[key]

    await asyncio.gather(*(add_taxonomy(item) for item in prepared[:4]))
    return prepared


def _already_uploaded(existing: ManualObservationDraft) -> HTTPException:
    """A duplicate upload names the draft or saved observation it duplicates, so the person can go to it."""
    return HTTPException(
        status_code=409,
        detail={
            "message": "This media has already been uploaded.",
            "draft_id": existing.id,
            "event_id": existing.saved_event_id,
        },
    )


class ManualObservationService:
    def __init__(self) -> None:
        self.base_dir = Path(os.getenv("DATA_DIR", "/data")) / "manual_observations"
        self._tasks: dict[str, asyncio.Task] = {}

    def directory(self, draft_id: str) -> Path:
        if not re.fullmatch(r"[a-f0-9]{32}", draft_id):
            raise HTTPException(status_code=400, detail="Invalid observation ID")
        return self.base_dir / draft_id

    async def create(self, media: UploadFile) -> ManualObservationDraft:
        try:
            await self._purge_expired_drafts()
        except Exception as exc:
            log.warning("Expired manual-observation cleanup failed", error=str(exc))
        content_type = str(media.content_type or "").lower().split(";", 1)[0]
        media_spec = ALLOWED_MEDIA.get(content_type)
        if not media_spec:
            raise HTTPException(status_code=415, detail="Upload a JPEG, PNG, WebP, MP4, MOV, or WebM file.")
        media_type, suffix = media_spec
        draft_id = uuid.uuid4().hex
        draft_dir = self.directory(draft_id)
        await asyncio.to_thread(draft_dir.mkdir, parents=True, exist_ok=False)
        source_filename = f"source{suffix}"
        source_path = draft_dir / source_filename
        size_limit = MAX_IMAGE_BYTES if media_type == "image" else MAX_VIDEO_BYTES
        digest = hashlib.sha256()
        size = 0
        try:
            async with aiofiles.open(source_path, "wb") as output:
                while chunk := await media.read(1024 * 1024):
                    size += len(chunk)
                    if size > size_limit:
                        raise HTTPException(
                            status_code=413,
                            detail=f"{media_type.title()} exceeds the {size_limit // 1024 // 1024} MB limit.",
                        )
                    digest.update(chunk)
                    await output.write(chunk)
            if size == 0:
                raise HTTPException(status_code=400, detail="The uploaded file is empty.")
            metadata = await self._validate_and_create_preview(
                source_path, draft_dir / "preview.jpg", media_type, content_type
            )
            extracted_location = metadata.coordinates
            content_sha256 = digest.hexdigest()
            async with get_db() as db:
                repo = ManualObservationRepository(db)
                existing = await repo.get_by_hash(content_sha256)
                if existing:
                    raise _already_uploaded(existing)
                draft = ManualObservationDraft(
                    id=draft_id,
                    status="queued",
                    media_type=media_type,
                    original_filename=Path(media.filename or f"observation{suffix}").name[:255],
                    content_type=content_type,
                    content_sha256=content_sha256,
                    size_bytes=size,
                    source_filename=source_filename,
                    latitude=extracted_location[0] if extracted_location else None,
                    longitude=extracted_location[1] if extracted_location else None,
                    location_source="image_metadata" if extracted_location else None,
                    captured_at=metadata.captured_at,
                    captured_at_source=metadata.captured_at_source,
                )
                try:
                    await repo.create(draft)
                except aiosqlite.IntegrityError as exc:
                    # The same file finished uploading in parallel; point at that one, as above.
                    concurrent = await repo.get_by_hash(content_sha256)
                    if concurrent is not None:
                        raise _already_uploaded(concurrent) from exc
                    raise HTTPException(status_code=409, detail="This media has already been uploaded.") from exc
            self._start_analysis(draft_id)
            return draft
        except Exception:
            await asyncio.to_thread(shutil.rmtree, draft_dir, True)
            raise
        finally:
            await media.close()

    async def _validate_and_create_preview(
        self, source: Path, preview: Path, media_type: str, content_type: str
    ) -> UploadMetadata:
        now = datetime.now(timezone.utc)
        local_zone = instance_timezone()
        if media_type == "image":

            def validate_image() -> UploadMetadata:
                with Image.open(source) as image:
                    try:
                        coordinates = _gps_coordinates_from_ifd(image.getexif().get_ifd(GPS_INFO_TAG))
                    except (AttributeError, KeyError, TypeError, ValueError):
                        coordinates = None
                    captured_at = captured_at_from_image(image, local_zone=local_zone, now=now)
                    image.load()
                    if image.width * image.height > MAX_IMAGE_PIXELS:
                        raise HTTPException(status_code=413, detail="Image dimensions are too large.")
                    normalized = ImageOps.exif_transpose(image).convert("RGB")
                    normalized.thumbnail((1920, 1920), Image.Resampling.LANCZOS)
                    normalized.save(preview, "JPEG", quality=92, optimize=True)
                    return UploadMetadata(
                        coordinates=coordinates,
                        captured_at=captured_at,
                        captured_at_source="exif" if captured_at else None,
                    )

            try:
                return await asyncio.to_thread(validate_image)
            except HTTPException:
                raise
            except Exception as exc:
                raise HTTPException(status_code=422, detail="The image could not be decoded safely.") from exc

        def validate_video() -> None:
            capture = cv2.VideoCapture(str(source))
            try:
                if not capture.isOpened():
                    raise HTTPException(status_code=422, detail="The video could not be decoded safely.")
                frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
                fps = float(capture.get(cv2.CAP_PROP_FPS) or 0)
                if fps <= 0:
                    raise HTTPException(status_code=422, detail="The video duration could not be validated safely.")
                duration = frame_count / fps if frame_count > 0 else 0
                if duration > 180:
                    raise HTTPException(status_code=413, detail="Video exceeds the 3 minute limit.")
                ok, frame = capture.read()
                if not ok or frame is None:
                    raise HTTPException(status_code=422, detail="The video could not be decoded safely.")
                height, width = frame.shape[:2]
                if width * height > MAX_IMAGE_PIXELS:
                    raise HTTPException(status_code=413, detail="Video dimensions are too large.")
                if frame_count <= 0:
                    decoded_frames = 1
                    maximum_frames = max(1, int(fps * 180))
                    while decoded_frames <= maximum_frames:
                        ok, _frame = capture.read()
                        if not ok:
                            break
                        decoded_frames += 1
                    if decoded_frames > maximum_frames:
                        raise HTTPException(status_code=413, detail="Video exceeds the 3 minute limit.")
                if not cv2.imwrite(str(preview), frame, [cv2.IMWRITE_JPEG_QUALITY, 92]):
                    raise HTTPException(status_code=422, detail="A video preview could not be generated.")
            finally:
                capture.release()

        def read_video_creation_time() -> datetime | None:
            if content_type not in VIDEO_METADATA_CONTENT_TYPES:
                return None
            with source.open("rb") as stream:
                return captured_at_from_mp4(stream, now=now)

        await asyncio.to_thread(validate_video)
        captured_at = await asyncio.to_thread(read_video_creation_time)
        return UploadMetadata(captured_at=captured_at, captured_at_source="video_metadata" if captured_at else None)

    async def _purge_expired_drafts(self) -> None:
        cutoff = utc_naive_now() - timedelta(days=DRAFT_RETENTION_DAYS)
        async with get_db() as db:
            repo = ManualObservationRepository(db)
            expired_ids = await repo.list_expired_unsaved_ids(cutoff)
            for draft_id in expired_ids:
                task = self._tasks.get(draft_id)
                if task and not task.done():
                    task.cancel()
                await repo.delete(draft_id)
        for draft_id in expired_ids:
            await asyncio.to_thread(shutil.rmtree, self.directory(draft_id), True)

    def _start_analysis(self, draft_id: str) -> None:
        existing = self._tasks.get(draft_id)
        if existing and not existing.done():
            return
        task = create_background_task(self._run_analysis(draft_id), name=f"manual_observation:{draft_id}")
        self._tasks[draft_id] = task
        task.add_done_callback(lambda _task: self._tasks.pop(draft_id, None))

    async def retry(self, draft_id: str) -> ManualObservationDraft:
        draft = await self.get(draft_id)
        if draft.status not in {"failed", "queued"}:
            raise HTTPException(status_code=409, detail="Only failed analyses can be retried.")
        async with get_db() as db:
            repo = ManualObservationRepository(db)
            await repo.mark_analyzing(draft_id)
            refreshed = await repo.get(draft_id)
        if refreshed is None:
            raise HTTPException(status_code=404, detail="Manual observation not found.")
        self._start_analysis(draft_id)
        return refreshed

    async def _run_analysis(self, draft_id: str) -> None:
        try:
            async with get_db() as db:
                repo = ManualObservationRepository(db)
                draft = await repo.get(draft_id)
                if not draft or draft.status == "saved":
                    return
                await repo.mark_analyzing(draft_id)
            classifier = get_classifier()
            source_path = self.directory(draft_id) / draft.source_filename
            if draft.media_type == "image":
                image = await asyncio.to_thread(load_rgb_image, source_path)
                results = await asyncio.wait_for(
                    classifier.classify_async_background(
                        image, camera_name="Manual upload", input_context={"is_cropped": False}
                    ),
                    timeout=float(settings.classification.video_classification_timeout_seconds),
                )
            else:

                async def progress_callback(current: int, total: int, *_args, **_kwargs) -> None:
                    async with get_db() as progress_db:
                        await ManualObservationRepository(progress_db).update_progress(
                            draft_id, int(current), int(total), "Choosing the strongest frames"
                        )

                results = await asyncio.wait_for(
                    classifier.classify_video_async(
                        str(source_path),
                        camera_name="Manual upload",
                        progress_callback=progress_callback,
                        input_context={"is_cropped": False},
                        propagate_worker_failure=True,
                    ),
                    timeout=float(settings.classification.video_classification_timeout_seconds),
                )
            if not results:
                raise RuntimeError("The classifier did not return a usable result.")
            results = await _prepare_classification_results(results[:10], classifier)
            if draft.media_type == "video":
                try:
                    results = await asyncio.to_thread(
                        _write_species_photos, self.directory(draft_id), source_path, results
                    )
                except Exception as exc:
                    # The identification stands without per-species photos; the record keeps the first frame.
                    log.warning("Manual observation species photos failed", draft_id=draft_id, error=str(exc))
                    for item in results:
                        item.pop("_video_snapshot_evidence", None)
                        item.pop("photo", None)
            async with get_db() as db:
                await ManualObservationRepository(db).mark_ready(draft_id, results)
        except asyncio.CancelledError:
            async with get_db() as db:
                await ManualObservationRepository(db).mark_failed(
                    draft_id, "interrupted", "Analysis was interrupted. You can retry it safely."
                )
            raise
        except Exception as exc:
            log.exception("Manual observation analysis failed", draft_id=draft_id)
            async with get_db() as db:
                await ManualObservationRepository(db).mark_failed(
                    draft_id, "classification_failed", str(exc) or "Classification failed"
                )

    async def get(self, draft_id: str) -> ManualObservationDraft:
        self.directory(draft_id)
        async with get_db() as db:
            repo = ManualObservationRepository(db)
            draft = await repo.get(draft_id)
            task = self._tasks.get(draft_id)
            if draft and draft.status == "analyzing" and (task is None or task.done()):
                await repo.mark_failed(
                    draft_id,
                    "interrupted",
                    "Analysis was interrupted by a restart. The original is safe and can be retried.",
                )
                draft = await repo.get(draft_id)
        if not draft:
            raise HTTPException(status_code=404, detail="Manual observation not found.")
        return draft

    async def confirm(
        self,
        draft_id: str,
        *,
        label: str,
        camera_name: str,
        notes: str | None,
        observed_at: datetime | None,
        latitude: float | None,
        longitude: float | None,
        location_source: str | None,
    ) -> str:
        draft = await self.get(draft_id)
        if draft.status == "saved" and draft.saved_event_id:
            return draft.saved_event_id
        if draft.status != "ready":
            raise HTTPException(status_code=409, detail="Finish analysis before saving this observation.")
        normalized_label = " ".join(label.split())[:255]
        if not normalized_label:
            raise HTTPException(status_code=422, detail="Choose or enter a species before saving.")
        taxonomy = dict(await taxonomy_service.get_names(normalized_label) or {})
        if taxonomy.get("is_not_found"):
            # The typed text came back as the scientific name; the capture keeps it as its label only (#1166).
            taxonomy = {}
        if not taxonomy.get("common_name") and taxonomy.get("taxa_id"):
            # The events list fills a missing common name from the taxon, but a live
            # update carries the stored one, so an upload saved without it fell back
            # to its scientific name a while after being saved.
            taxonomy["common_name"] = await taxonomy_service.get_canonical_english_name(int(taxonomy["taxa_id"]))
        common_name = taxonomy.get("common_name")
        scientific_name = taxonomy.get("scientific_name")
        if settings.classification.display_common_names and common_name:
            display_name = str(common_name)
        elif not settings.classification.display_common_names and scientific_name:
            display_name = str(scientific_name)
        else:
            display_name = normalized_label
        top_result = (draft.results or [{}])[0]
        matching = next(
            (
                item
                for item in (draft.results or [])
                if str(item.get("label", "")).casefold() == normalized_label.casefold()
            ),
            None,
        )
        score = float((matching or {}).get("score") or 1.0)
        classifier_score = float(top_result.get("score") or 0.0)
        if location_source == "none":
            saved_latitude = None
            saved_longitude = None
            saved_location_source = None
        elif latitude is not None and longitude is not None:
            saved_latitude = latitude
            saved_longitude = longitude
            saved_location_source = location_source or "manual_pin"
        else:
            saved_latitude = draft.latitude
            saved_longitude = draft.longitude
            saved_location_source = draft.location_source
        event_id = f"manual_{draft_id}"
        # A manual identity is human-asserted, so it carries no model artifact
        # provenance; canonical identity attaches only when the chosen name
        # resolves to exactly one catalogue species, the same conservative rule
        # the historical backfill uses.
        species_id = None
        chosen_scientific = str(taxonomy.get("scientific_name") or "").strip()
        if chosen_scientific:
            try:
                from app.services.species_catalog_resolver import species_catalog_resolver

                species_id, _reason = await asyncio.to_thread(
                    species_catalog_resolver.resolve_scientific_name, chosen_scientific
                )
            except Exception as error:
                log.debug("Manual observation catalogue resolution unavailable", error=str(error))
        # The person's own time wins; otherwise the file's capture time; the save time only without either.
        if observed_at is not None:
            detection_time = utc_naive_datetime(observed_at)
        else:
            detection_time = draft.captured_at or utc_naive_now()
        detection = Detection(
            detection_time=detection_time,
            detection_index=0,
            species_id=species_id,
            score=max(0.0, min(1.0, score)),
            display_name=display_name,
            category_name=normalized_label,
            frigate_event=event_id,
            camera_name=(" ".join(camera_name.split()) or "Manual upload")[:100],
            manual_tagged=True,
            scientific_name=taxonomy.get("scientific_name"),
            common_name=taxonomy.get("common_name"),
            taxa_id=taxonomy.get("taxa_id"),
            video_classification_score=classifier_score,
            video_classification_label=str(top_result.get("label") or normalized_label),
            video_classification_status="completed",
            video_classification_provider=top_result.get("inference_provider"),
            video_classification_backend=top_result.get("inference_backend"),
            video_classification_model_id=top_result.get("model_id"),
            video_classification_input_source=top_result.get("input_source"),
        )
        async with get_db() as db:
            detection_repo = DetectionRepository(db)
            if await detection_repo.get_by_frigate_event(event_id) is None:
                await detection_repo.create(detection)
                await detection_repo.update_video_classification(
                    event_id,
                    label=detection.video_classification_label,
                    score=classifier_score,
                    index=0,
                    status="completed",
                    provider=detection.video_classification_provider,
                    backend=detection.video_classification_backend,
                    model_id=detection.video_classification_model_id,
                    input_source=detection.video_classification_input_source,
                )
            await ManualObservationRepository(db).mark_saved(
                draft_id,
                event_id,
                notes,
                latitude=saved_latitude,
                longitude=saved_longitude,
                location_source=saved_location_source,
            )
        await self._use_photo_of(
            draft, [normalized_label, taxonomy.get("scientific_name"), taxonomy.get("common_name")]
        )
        return event_id

    async def _use_photo_of(self, draft: ManualObservationDraft, names: list[str | None]) -> bool:
        """Make the record's photo the named species' best frame, or the upload's own preview without one.

        Returns whether the photo the record shows changed.
        """
        draft_dir = self.directory(draft.id)
        chosen = draft_dir / CHOSEN_PHOTO_FILENAME
        match = _result_for_species(draft.results or [], names)

        def apply() -> bool:
            source = None
            if match is not None:
                position, item = match
                candidate = draft_dir / species_photo_filename(position)
                if item.get("photo") and candidate.is_file():
                    source = candidate
                elif isinstance(item.get("_video_snapshot_evidence"), dict):
                    source = _species_photo_from_stored_evidence(
                        draft_dir, draft_dir / draft.source_filename, position, item
                    )
            if source is None:
                if not chosen.is_file():
                    return False
                chosen.unlink()
                return True
            return _replace_chosen_photo(draft_dir, source.read_bytes())

        try:
            return await asyncio.to_thread(apply)
        except Exception as exc:
            # The species change itself has already been saved; a photo that cannot follow keeps the old one.
            log.warning("Manual observation photo could not follow the species", draft_id=draft.id, error=str(exc))
            return False

    async def follow_species(self, event_id: str, names: list[str | None]) -> bool:
        """Keep a saved upload's photo on the bird its species now names. Returns whether the photo changed."""
        if not event_id.startswith("manual_"):
            return False
        async with get_db() as db:
            draft = await ManualObservationRepository(db).get_by_event_id(event_id)
        if draft is None or draft.media_type != "video":
            return False
        from app.services.media_cache import media_cache
        from app.services.photo_choice_actions import photo_choice_lock

        # Under the lock every other photo choice takes, so a frame applied meanwhile cannot be left
        # half-cleared. A chosen or generated photo held in the cache is what the record shows and would
        # mask the corrected bird, even when the upload's own photo already shows it.
        async with photo_choice_lock(event_id):
            changed = await self._use_photo_of(draft, names)
            if await media_cache.get_snapshot_path(event_id) is not None:
                await media_cache.delete_snapshot(event_id)
                async with get_db() as db:
                    await DetectionRepository(db).mark_selected_snapshot_candidate(event_id, None)
                changed = True
        if changed:
            from app.services.archive_service import archive_service

            await archive_service.refresh_photograph(event_id)
        return changed

    async def delete(self, draft_id: str) -> None:
        draft = await self.get(draft_id)
        if draft.status == "saved":
            raise HTTPException(status_code=409, detail="Delete the saved detection from the detections page.")
        task = self._tasks.get(draft_id)
        if task and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        async with get_db() as db:
            await ManualObservationRepository(db).delete(draft_id)
        await asyncio.to_thread(shutil.rmtree, self.directory(draft_id), True)

    async def path_for_event(self, event_id: str, *, preview: bool) -> Path | None:
        if not event_id.startswith("manual_"):
            return None
        async with get_db() as db:
            draft = await ManualObservationRepository(db).get_by_event_id(event_id)
        if not draft:
            return None
        draft_dir = self.directory(draft.id)
        if preview:
            chosen = draft_dir / CHOSEN_PHOTO_FILENAME
            path = chosen if chosen.is_file() else draft_dir / "preview.jpg"
        else:
            path = draft_dir / draft.source_filename
        return path if path.is_file() else None

    async def video_path_for_event(self, event_id: str) -> Path | None:
        """The uploaded video of a saved observation; None for a photo upload."""
        if not event_id.startswith("manual_"):
            return None
        async with get_db() as db:
            draft = await ManualObservationRepository(db).get_by_event_id(event_id)
        if draft is None or draft.media_type != "video":
            return None
        path = self.directory(draft.id) / draft.source_filename
        return path if path.is_file() else None

    async def species_photo_path(self, draft_id: str, position: int, *, scene: bool) -> Path | None:
        draft = await self.get(draft_id)
        # The file name comes from the draft's own suggestion list, never from the requested number.
        for index, item in enumerate(draft.results or []):
            if index == position and item.get("photo"):
                path = self.directory(draft.id) / species_photo_filename(index, scene=scene)
                return path if path.is_file() else None
        return None

    async def delete_saved_event_media(self, event_id: str) -> None:
        if not event_id.startswith("manual_"):
            return
        async with get_db() as db:
            repo = ManualObservationRepository(db)
            draft = await repo.get_by_event_id(event_id)
            if not draft:
                return
            await repo.delete(draft.id)
        await asyncio.to_thread(shutil.rmtree, self.directory(draft.id), True)


manual_observation_service = ManualObservationService()
