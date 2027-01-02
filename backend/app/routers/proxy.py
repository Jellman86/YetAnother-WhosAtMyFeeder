import asyncio
import json
import re
import hashlib
import weakref
import secrets
import io
from dataclasses import dataclass
from pathlib import Path as FilePath
from time import perf_counter
from tempfile import NamedTemporaryFile
from urllib.parse import quote_plus, urlsplit
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, HTTPException, Response, Path, Query, Request, Depends, Security
from fastapi.responses import FileResponse, StreamingResponse
from starlette.background import BackgroundTask
from pydantic import BaseModel, Field, model_validator
from fastapi.security import HTTPAuthorizationCredentials
import httpx
import sqlite3
import structlog
from prometheus_client import Counter, Histogram
from typing import Annotated, Literal
from app.utils.diagnostic_redaction import redact_address, safe_error_message
from app.config import settings
from app.services.frigate_client import frigate_client
from app.services.high_quality_snapshot_service import high_quality_snapshot_service
from app.services.photo_choice_actions import photo_choice_lock
from app.services.photo_choice_membership import PhotoChoiceNotFound, PhotoChoiceRequestError, resolve_photo_choice
from app.services.photo_presence import is_doubtful_crop
from app.services.saved_photo_identity import SavedPhoto, resolve_saved_photo
from app.services.unrecognised_crops import unrecognised_crop_ids
from app.services.i18n_service import i18n_service
from app.services.review_decision_undo import record_counted_bird_sync
from app.utils.language import get_user_language
from app.utils.api_datetime import utc_naive_datetime
from app.utils.canonical_species import should_hide_species_label
from app.utils.tasks import finish_started_operation
from app.utils.frigate_recording import (
    RecordingCameraIssue,
    RecordingCapabilityReason,
    evaluate_recording_clip_capability,
)
from app.auth import (
    AuthContext,
    AuthLevel,
    require_owner,
    security,
    get_auth_context_with_legacy,
    api_key_header,
    api_key_query,
)
from app.ratelimit import guest_rate_limit, hls_rate_limit, share_create_rate_limit
from app.database import get_db
from app.repositories.detection_repository import (
    AS_RECORDED_CANDIDATE_ID,
    CHOOSE_ANOTHER_PHOTOGRAPH_FIRST,
    DetectionRepository,
)
from app.repositories.garden_repository import GardenRepository
from app.repositories.bird_observation_repository import (
    BirdObservationRepository,
    resolve_display_names_for_labels,
)
from app.services.bird_observation_selection import BirdCountRegion
from app.repositories.species_repository import SpeciesRepository
from app.repositories.video_share_repository import VideoShareRepository
from app.utils.api_datetime import serialize_api_datetime
from app.utils.public_access import public_media_window
from app.utils.integration_url import validated_http_base_url
from app.services.frigate_camera_health import parse_camera_stats, validate_camera_name
from app.utils.hls import is_hls_asset, rewrite_hls_playlist

router = APIRouter()

# Shared HTTP client for better connection pooling
_http_client: httpx.AsyncClient | None = None
# WeakValueDictionary: entries are automatically removed once no coroutine holds
# a reference to the lock, preventing unbounded growth with unique event IDs.
_preview_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()
_recording_clip_fetch_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()
_snapshot_generation_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()

VIDEO_PREVIEW_REQUESTS = Counter(
    "video_preview_requests_total",
    "Total timeline preview endpoint requests",
    ["endpoint", "outcome"],
)
VIDEO_PREVIEW_GENERATION = Counter(
    "video_preview_generation_total",
    "Total timeline preview generation attempts",
    ["outcome"],
)
VIDEO_PREVIEW_GENERATION_SECONDS = Histogram(
    "video_preview_generation_seconds",
    "Duration of timeline preview generation",
    ["outcome"],
)
SNAPSHOT_NO_STORE_HEADERS = {
    "Cache-Control": "no-store, max-age=0",
    "Pragma": "no-cache",
}
RECORDING_CLIP_READY_HEADER = "X-YAWAMF-Recording-Clip-Ready"
RECORDING_CLIP_STATE_HEADER = "X-YAWAMF-Recording-Clip-State"
RECORDING_CLIP_DURATION_HEADER = "X-YAWAMF-Recording-Clip-Duration"
CLIP_VARIANT_HEADER = "X-YAWAMF-Clip-Variant"
RecordingClipCacheState = Literal["complete", "partial"]
HIGH_QUALITY_SNAPSHOT_SOURCES = {
    "high_quality_snapshot",
    "high_quality_bird_crop",
    "hq_candidate_frigate_hint_crop",
    "hq_candidate_model_crop",
}
HLS_PLAYLIST_MEDIA_TYPE = "application/vnd.apple.mpegurl"


def _frigate_unreachable_detail(lang: str, auth: AuthContext | None) -> str:
    """Say Frigate could not be reached, naming its address only to the owner who configures it.

    The configured URL can carry reverse-proxy credentials in its userinfo, path or query, so even
    the owner sees only ``scheme://host[:port]``. Callers without a known owner get no address.
    """
    address = redact_address(str(settings.frigate.frigate_url or ""))
    if auth is not None and auth.is_owner and address:
        return i18n_service.translate("errors.proxy.connection_failed", lang, url=address)
    return i18n_service.translate("errors.proxy.frigate_unreachable", lang)


def get_http_client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None:
        _http_client = httpx.AsyncClient(timeout=30.0)
    return _http_client


async def _proxy_hls_asset(
    request: Request, upstream_url: str, asset: str, lang: str, auth: AuthContext | None = None
) -> Response:
    if not is_hls_asset(asset):
        raise HTTPException(status_code=400, detail="Invalid HLS asset")

    client = get_http_client()
    upstream_headers = frigate_client._get_headers()

    if asset.endswith(".m3u8"):
        try:
            upstream = await client.get(upstream_url, headers=upstream_headers, timeout=10.0)
            if upstream.status_code == 404:
                raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang))
            upstream.raise_for_status()
            try:
                playlist = rewrite_hls_playlist(upstream.text, request.query_params)
            except ValueError as exc:
                raise HTTPException(status_code=502, detail="Frigate returned an invalid HLS playlist") from exc
            return Response(
                content=playlist,
                media_type=HLS_PLAYLIST_MEDIA_TYPE,
                headers=SNAPSHOT_NO_STORE_HEADERS,
            )
        except HTTPException:
            raise
        except httpx.TimeoutException as exc:
            raise HTTPException(
                status_code=504, detail=i18n_service.translate("errors.proxy.frigate_timeout", lang)
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise HTTPException(
                status_code=exc.response.status_code,
                detail=i18n_service.translate("errors.proxy.frigate_error", lang, status_code=exc.response.status_code),
            ) from exc
        except httpx.RequestError as exc:
            raise HTTPException(
                status_code=502,
                detail=_frigate_unreachable_detail(lang, auth),
            ) from exc
        finally:
            if "upstream" in locals():
                await upstream.aclose()

    if range_header := request.headers.get("range"):
        upstream_headers["Range"] = range_header
    try:
        upstream = await client.send(client.build_request("GET", upstream_url, headers=upstream_headers), stream=True)
    except httpx.TimeoutException as exc:
        raise HTTPException(
            status_code=504, detail=i18n_service.translate("errors.proxy.frigate_timeout", lang)
        ) from exc
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=502,
            detail=_frigate_unreachable_detail(lang, auth),
        ) from exc

    if upstream.status_code == 404:
        await upstream.aclose()
        raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang))
    if upstream.status_code >= 400:
        status_code = upstream.status_code
        await upstream.aclose()
        raise HTTPException(
            status_code=status_code,
            detail=i18n_service.translate("errors.proxy.frigate_error", lang, status_code=status_code),
        )

    response_headers = {"Cache-Control": "no-store, max-age=0", "Pragma": "no-cache"}
    for header in ("content-length", "content-range", "accept-ranges"):
        if header in upstream.headers:
            response_headers[header] = upstream.headers[header]
    response_headers["Content-Type"] = "video/mp4"
    return StreamingResponse(
        upstream.aiter_bytes(),
        status_code=upstream.status_code,
        headers=response_headers,
        background=BackgroundTask(upstream.aclose),
    )


# Validate event_id format (Frigate uses UUIDs, numeric IDs, or timestamp-based IDs with dots)
EVENT_ID_PATTERN = re.compile(r"^[a-zA-Z0-9\-_.]+$")


def validate_event_id(event_id: str) -> bool:
    return bool(EVENT_ID_PATTERN.match(event_id)) and len(event_id) <= 64


def _is_probably_thumbnail_sized_snapshot(image_bytes: bytes, *, source: str | None = None) -> bool:
    """Detect obviously thumbnail-sized cached "snapshots" from earlier shared-cache behavior."""
    # Genuine distant-bird portraits can be smaller than a thumbnail. Only
    # repair ambiguous legacy entries; explicit snapshot provenance wins.
    if source in HIGH_QUALITY_SNAPSHOT_SOURCES | {
        "frigate_snapshot_cropped",
        "frigate_snapshot_unverified",
        "frigate_recording_snapshot",
        "video_evidence_crop",
        "video_evidence_full_frame",
    } or str(source or "").startswith("hq_candidate_"):
        return False
    if len(image_bytes) > 16_384:
        return False

    try:
        from PIL import Image

        with Image.open(io.BytesIO(image_bytes)) as img:
            width, height = img.size
    except Exception:
        return False

    return max(width, height) <= 256


def _build_display_thumbnail_from_snapshot(image_bytes: bytes) -> bytes:
    """Build a card-sized JPEG thumbnail from the canonical snapshot."""
    from PIL import Image

    with Image.open(io.BytesIO(image_bytes)) as img:
        rendered = img.convert("RGB")
        rendered.thumbnail((960, 720), Image.Resampling.LANCZOS)
        output = io.BytesIO()
        rendered.save(output, format="JPEG", quality=88, optimize=True)
        return output.getvalue()


def _cached_thumbnail_allowed_for_current_snapshot(metadata: dict | None, *, has_snapshot: bool) -> bool:
    """Return whether a cached thumbnail still matches the configured snapshot source."""
    from app.services.media_cache import cached_thumbnail_allowed_for_current_snapshot

    return cached_thumbnail_allowed_for_current_snapshot(metadata, has_snapshot=has_snapshot)


def _preview_lock(event_id: str) -> asyncio.Lock:
    lock = _preview_locks.get(event_id)
    if lock is None:
        lock = asyncio.Lock()
        _preview_locks[event_id] = lock
    return lock


def _recording_clip_fetch_lock(event_id: str) -> asyncio.Lock:
    lock = _recording_clip_fetch_locks.get(event_id)
    if lock is None:
        lock = asyncio.Lock()
        _recording_clip_fetch_locks[event_id] = lock
    return lock


def _snapshot_generation_lock(event_id: str) -> asyncio.Lock:
    lock = _snapshot_generation_locks.get(event_id)
    if lock is None:
        lock = asyncio.Lock()
        _snapshot_generation_locks[event_id] = lock
    return lock


def _hq_bird_crop_feature_enabled() -> bool:
    return bool(settings.media_cache.high_quality_event_snapshots)


async def _build_snapshot_status(event_id: str, *, check_original_frigate_snapshot: bool = True):
    from app.services.media_cache import media_cache

    cached = False
    source: str | None = None
    metadata: dict = {}
    original_frigate_snapshot_available: bool | None = None

    cached = await media_cache.get_snapshot(event_id) is not None
    if cached:
        metadata = await media_cache.get_snapshot_metadata(event_id) or {}
        source = str((metadata or {}).get("source") or "").strip() or None

    if event_id.startswith("manual_"):
        # Frigate never had an upload; its original photo is its own species photo.
        from app.services.manual_observation_service import manual_observation_service

        original_frigate_snapshot_available = bool(
            await manual_observation_service.path_for_event(event_id, preview=True)
        )
    elif check_original_frigate_snapshot:
        original_snapshot, _error = await frigate_client.get_snapshot_with_error(
            event_id,
            crop=True,
            quality=95,
            timeout=5.0,
        )
        original_frigate_snapshot_available = bool(original_snapshot)

    already_hq_bird_crop = source in {
        "high_quality_bird_crop",
        "video_evidence_crop",
        "hq_candidate_frigate_hint_crop",
        "hq_candidate_model_crop",
    }
    can_generate_hq_bird_crop = bool(_hq_bird_crop_feature_enabled() and not already_hq_bird_crop)
    event_hints = metadata.get("event_hints") if isinstance(metadata.get("event_hints"), dict) else {}
    hint_data = event_hints.get("data") if isinstance(event_hints.get("data"), dict) else {}
    hint_snapshot = event_hints.get("snapshot") if isinstance(event_hints.get("snapshot"), dict) else {}
    localization_hint_available = bool(
        any(hint_data.get(key) for key in ("box", "region", "path_data")) or hint_snapshot.get("box")
    )
    explicitly_not_retained = bool(
        event_hints.get("end_time") is not None
        and event_hints.get("position_changes") == 0
        and event_hints.get("has_snapshot") is False
        and event_hints.get("has_clip") is False
    )
    if original_frigate_snapshot_available is True:
        frigate_event_state = "available"
    elif original_frigate_snapshot_available is False:
        frigate_event_state = "not_retained" if explicitly_not_retained else "unavailable"
    else:
        frigate_event_state = "unchecked"

    return SnapshotStatusResponse(
        event_id=event_id,
        cached=cached,
        source=source,
        high_quality_event_snapshots_enabled=bool(settings.media_cache.high_quality_event_snapshots),
        high_quality_bird_crop_enabled=_hq_bird_crop_feature_enabled(),
        already_hq_bird_crop=already_hq_bird_crop,
        can_generate_hq_bird_crop=can_generate_hq_bird_crop,
        original_frigate_snapshot_available=original_frigate_snapshot_available,
        frigate_event_state=frigate_event_state,
        localization_hint_available=localization_hint_available,
    )


async def _read_saved_photo_files(event_id: str) -> tuple[bytes | None, dict, bool]:
    from app.services.archive_service import archive_service
    from app.services.media_cache import media_cache

    async with media_cache._snapshot_commit_lock(event_id):
        photo = await media_cache.get_snapshot(event_id, touch_access=False)
        if photo:
            return photo, await media_cache.get_snapshot_metadata(event_id) or {}, False
        if await media_cache._has_nonempty_snapshot(event_id):
            return None, {}, True

    # An archived favourite can still be the photo shown after its cache copy is gone.
    # The archive records a source, but does not bind choice metadata to its JPEG.
    if not event_id.startswith("manual_") and (archived := await archive_service.snapshot_path(event_id)) is not None:
        try:
            photo = await asyncio.to_thread(archived.read_bytes)
        except OSError:
            return None, {}, True
        return photo, {}, not photo
    return None, {}, False


async def _saved_photo(event_id: str, candidates: list[dict]) -> tuple[str | None, SavedPhoto]:
    """Read the photo and its choice while the caller holds the photo choice lock."""
    from app.services.media_cache import image_sha256_hex, media_cache

    photo, sidecar, unreadable = await _read_saved_photo_files(event_id)
    if unreadable:
        return None, SavedPhoto(None, None, frozenset(row["candidate_id"] for row in candidates))
    digest = await asyncio.to_thread(image_sha256_hex, photo) if photo else None
    source = str(sidecar.get("source") or "").strip() or None
    if sidecar.get("image_sha256") and sidecar["image_sha256"] != digest:
        source = None

    # Old rows may lack a digest. Verify only the rows that can provide choice
    # evidence ahead of a source match, without backfilling fingerprints on a read.
    selected = [row["candidate_id"] for row in candidates if row.get("selected")]
    verify = set(selected) if len(selected) == 1 else set()
    named = sidecar.get("manual_candidate_id")
    if sidecar.get("manual_selection") and isinstance(named, str):
        verify.add(named)
    evidence = []
    for row in candidates:
        if digest and row["candidate_id"] in verify and not row.get("content_sha256") and row.get("image_ref"):
            legacy_photo = await media_cache.get_snapshot(row["image_ref"], touch_access=False)
            if legacy_photo:
                row = {**row, "content_sha256": await asyncio.to_thread(image_sha256_hex, legacy_photo)}
        evidence.append(row)
    return source, resolve_saved_photo(source, sidecar, evidence, saved_digest=digest)


async def _list_snapshot_candidates(event_id: str) -> list[dict]:
    async with get_db() as db:
        repo = DetectionRepository(db)
        return await repo.list_snapshot_candidates(event_id)


def _candidate_thumbnail_url(request: Request, event_id: str, candidate_id: str, version: str) -> str:
    return (
        request.url_for(
            "get_snapshot_candidate_thumbnail",
            event_id=event_id,
            candidate_id=candidate_id,
        ).path
        + f"?v={version}"
    )


def _candidate_image_url(request: Request, event_id: str, candidate_id: str, version: str) -> str:
    return (
        request.url_for(
            "get_snapshot_candidate_image",
            event_id=event_id,
            candidate_id=candidate_id,
        ).path
        + f"?v={version}"
    )


@dataclass(frozen=True)
class SnapshotCandidateListing:
    candidates: list[dict]
    source: str | None
    saved_photo: SavedPhoto
    as_recorded_dismissed: bool


async def _read_snapshot_candidate_listing(event_id: str) -> SnapshotCandidateListing:
    candidates = await _list_snapshot_candidates(event_id)
    source, saved_photo = await _saved_photo(event_id, candidates)
    async with get_db() as db:
        as_recorded_dismissed = await DetectionRepository(db).is_as_recorded_dismissed(event_id)
    offered = await _offered_photo_choices(event_id, candidates, saved_photo)
    return SnapshotCandidateListing(offered, source, saved_photo, as_recorded_dismissed)


async def _offered_photo_choices(event_id: str, candidates: list[dict], saved_photo: SavedPhoto) -> list[dict]:
    """Leave out crops with no recognised visitor, except ones in use as the photo or for a counted bird."""
    if not any(is_doubtful_crop(candidate) for candidate in candidates):
        return candidates
    async with get_db() as db:
        detection = await DetectionRepository(db).get_by_frigate_event(event_id)
        counted = {bird["candidate_id"] for bird in await BirdObservationRepository(db).list_for_event(event_id)}
    names = (
        [detection.display_name, detection.category_name, detection.scientific_name, detection.common_name]
        if detection
        else []
    )
    left_out = await unrecognised_crop_ids(candidates, visit_species=names)
    left_out -= counted | saved_photo.protected_candidate_ids | {saved_photo.candidate_id}
    return [candidate for candidate in candidates if candidate["candidate_id"] not in left_out]


async def _build_snapshot_candidates_response(
    request: Request,
    event_id: str,
    listing: SnapshotCandidateListing,
) -> "SnapshotCandidateListResponse":
    from app.services.media_cache import media_cache

    candidates = listing.candidates
    saved_photo = listing.saved_photo

    media_versions = await asyncio.gather(
        *(
            media_cache.get_cached_image_version(str(candidate.get(ref) or "").strip(), thumbnail=thumbnail)
            for candidate in candidates
            for ref, thumbnail in (("image_ref", False), ("thumbnail_ref", True))
        )
    )
    language = get_user_language(request)
    async with get_db() as db:
        birds = await BirdObservationRepository(db).named_for_event(event_id, language)
        candidate_label_names = await resolve_display_names_for_labels(
            db,
            (candidate.get("classifier_label") for candidate in candidates),
            language,
        )
    has_model_crop = any(str(c.get("source_mode") or "") == "model_crop" for c in candidates)
    model_crop_miss_reason: str | None = None
    if not has_model_crop:
        if not _hq_bird_crop_feature_enabled():
            model_crop_miss_reason = "crop_model_disabled"
        elif not high_quality_snapshot_service._bird_crop_model_available():
            model_crop_miss_reason = "crop_model_unavailable"
        elif candidates:
            model_crop_miss_reason = "no_model_crop_candidates"

    return SnapshotCandidateListResponse(
        event_id=event_id,
        current_source=listing.source,
        current_candidate_id=saved_photo.candidate_id,
        as_recorded_current=saved_photo.as_recorded is True,
        as_recorded_dismissed=listing.as_recorded_dismissed and saved_photo.as_recorded is not True,
        protected_photo_choice_ids=sorted(
            saved_photo.protected_candidate_ids
            | ({AS_RECORDED_CANDIDATE_ID} if saved_photo.protects_as_recorded else set())
        ),
        model_crop_miss_reason=model_crop_miss_reason,
        birds=[BirdObservationResponse.model_validate(bird) for bird in birds],
        candidates=[
            SnapshotCandidateResponse(
                candidate_id=str(candidate.get("candidate_id") or ""),
                frame_index=int(candidate.get("frame_index") or 0),
                frame_offset_seconds=(
                    float(candidate["frame_offset_seconds"])
                    if candidate.get("frame_offset_seconds") is not None
                    else None
                ),
                source_mode=str(candidate.get("source_mode") or "full_frame"),
                clip_variant=str(candidate.get("clip_variant") or "event"),
                crop_box=[float(value) for value in (candidate.get("crop_box") or [])] or None,
                crop_confidence=(
                    float(candidate["crop_confidence"]) if candidate.get("crop_confidence") is not None else None
                ),
                crop_strategy=(
                    str(candidate.get("crop_strategy")) if candidate.get("crop_strategy") is not None else None
                ),
                classifier_label=(
                    str(candidate.get("classifier_label")) if candidate.get("classifier_label") is not None else None
                ),
                classifier_common_name=(
                    candidate_label_names.get(str(candidate.get("classifier_label")).strip(), (None, None))[1]
                    if candidate.get("classifier_label") is not None
                    else None
                ),
                classifier_scientific_name=(
                    candidate_label_names.get(str(candidate.get("classifier_label")).strip(), (None, None))[0]
                    if candidate.get("classifier_label") is not None
                    else None
                ),
                classifier_score=(
                    float(candidate["classifier_score"]) if candidate.get("classifier_score") is not None else None
                ),
                ranking_score=float(candidate.get("ranking_score") or 0.0),
                selected=bool(candidate.get("selected")),
                photo_hidden=bool(candidate.get("photo_hidden"))
                and candidate["candidate_id"] != saved_photo.candidate_id,
                snapshot_source=(
                    str(candidate.get("snapshot_source")) if candidate.get("snapshot_source") is not None else None
                ),
                image_url=(
                    _candidate_image_url(
                        request,
                        event_id,
                        str(candidate.get("candidate_id") or ""),
                        media_versions[index * 2],
                    )
                    if media_versions[index * 2] is not None
                    else None
                ),
                thumbnail_url=_candidate_thumbnail_url(
                    request,
                    event_id,
                    str(candidate.get("candidate_id") or ""),
                    media_versions[index * 2 + 1],
                )
                if media_versions[index * 2 + 1] is not None
                else None,
            )
            for index, candidate in enumerate(candidates)
        ],
    )


def _pick_snapshot_candidate(candidates: list[dict], request: "SnapshotApplyRequest") -> dict | None:
    candidates = [item for item in candidates if item.get("source_mode") != "model_observation"]
    if request.mode == "candidate":
        target_id = str(request.candidate_id or "").strip()
        return next((item for item in candidates if str(item.get("candidate_id") or "") == target_id), None)
    if request.mode == "auto_best":
        return next((item for item in candidates if bool(item.get("selected"))), candidates[0] if candidates else None)
    mode_to_source = {
        "full_frame": "full_frame",
        "frigate_hint_crop": "frigate_hint_crop",
        "model_crop": "model_crop",
    }
    target_source = mode_to_source.get(request.mode)
    if not target_source:
        return None
    return next((item for item in candidates if str(item.get("source_mode") or "") == target_source), None)


def _format_vtt_timestamp(seconds: float) -> str:
    whole_ms = max(0, int(round(seconds * 1000)))
    hours = whole_ms // 3_600_000
    minutes = (whole_ms % 3_600_000) // 60_000
    secs = (whole_ms % 60_000) // 1000
    millis = whole_ms % 1000
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{millis:03d}"


def _build_sprite_url(request: Request, event_id: str) -> str:
    # Return a path-only URL so WebVTT cues remain valid regardless of
    # reverse-proxy Host header rewriting.
    sprite_url = request.url_for("proxy_clip_thumbnails_sprite", event_id=event_id).path
    params: list[str] = []
    # A share link is the guest's only credential for this event, so it must be
    # carried into the sprite URL. The owner's session is not: the browser sends
    # it as a cookie, and a token in a cue URL would land in every proxy log.
    share_token = request.query_params.get("share")
    if share_token:
        params.append(f"share={quote_plus(share_token)}")
    if params:
        sprite_url = f"{sprite_url}?{'&'.join(params)}"
    return sprite_url


def _share_base_url(request: Request) -> str:
    """Resolve the base URL used for externally shared links."""
    configured = (settings.public_access.external_base_url or "").strip()
    if configured:
        parsed = urlsplit(configured)
        if parsed.scheme in {"http", "https"} and parsed.netloc:
            return configured.rstrip("/")
        structlog.get_logger().warning(
            "Invalid PUBLIC_ACCESS__EXTERNAL_BASE_URL; falling back to request base",
            configured_value=configured,
        )
    return str(request.base_url).rstrip("/")


SHARE_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{16,256}$")


class VideoShareCreateRequest(BaseModel):
    event_id: str = Field(..., min_length=1, max_length=64)
    expires_in_minutes: int = Field(default=24 * 60, ge=5, le=7 * 24 * 60)
    watermark_label: str | None = Field(default=None, max_length=64)
    clip_variant: Literal["event", "recording"] = Field(default="event")


class VideoShareCreateResponse(BaseModel):
    link_id: int
    event_id: str
    token: str
    share_url: str
    expires_at: str
    expires_in_minutes: int
    watermark_label: str | None = None


class VideoShareInfoResponse(BaseModel):
    event_id: str
    expires_at: str
    watermark_label: str | None = None


class VideoShareLinkItemResponse(BaseModel):
    id: int
    event_id: str
    created_by: str | None = None
    watermark_label: str | None = None
    created_at: str
    expires_at: str
    is_active: bool
    remaining_seconds: int


class VideoShareLinkListResponse(BaseModel):
    event_id: str
    links: list[VideoShareLinkItemResponse]


class VideoShareLinkUpdateRequest(BaseModel):
    expires_in_minutes: int | None = Field(default=None, ge=5, le=7 * 24 * 60)
    watermark_label: str | None = Field(default=None, max_length=64)


class VideoShareRevokeResponse(BaseModel):
    status: str
    event_id: str
    link_id: int


class RecordingClipFetchResponse(BaseModel):
    event_id: str
    status: Literal["ready", "partial"]
    clip_variant: Literal["recording"] = "recording"
    recording_state: RecordingClipCacheState
    cached: bool


class FrigateTestResponse(BaseModel):
    status: str
    frigate_url: str
    version: str


class FrigateCameraStatusItem(BaseModel):
    camera: str
    status: Literal["online", "offline", "unknown"]
    camera_fps: float | None = None
    process_fps: float | None = None
    detection_fps: float | None = None


class FrigateCameraStatusResponse(BaseModel):
    cameras: list[FrigateCameraStatusItem]
    checked_at: str


class RecordingClipCapabilityResponse(BaseModel):
    supported: bool
    reason: RecordingCapabilityReason | None = None
    recordings_enabled: bool
    retention_days: float | None = None
    eligible_cameras: list[str]
    ineligible_cameras: dict[str, RecordingCameraIssue]


class SnapshotStatusResponse(BaseModel):
    event_id: str
    cached: bool
    source: str | None = None
    high_quality_event_snapshots_enabled: bool
    high_quality_bird_crop_enabled: bool
    already_hq_bird_crop: bool
    can_generate_hq_bird_crop: bool
    original_frigate_snapshot_available: bool | None = None
    frigate_event_state: Literal["available", "not_retained", "unavailable", "unchecked"] = "unchecked"
    localization_hint_available: bool = False


class SnapshotGenerateResponse(SnapshotStatusResponse):
    status: Literal[
        "already_hq_bird_crop",
        "generated_hq_bird_crop",
        "generated_hq_snapshot",
        "existing_crop_preserved",
        "manual_selection_preserved",
        "photo_settings_unreadable",
        "photo_set_aside",
    ]
    result: str


class SnapshotCandidateResponse(BaseModel):
    photo_hidden: bool = False
    candidate_id: str
    frame_index: int
    frame_offset_seconds: float | None = None
    source_mode: str
    clip_variant: str
    crop_box: list[float] | None = None
    crop_confidence: float | None = None
    crop_strategy: str | None = None
    classifier_label: str | None = None
    classifier_common_name: str | None = None
    classifier_scientific_name: str | None = None
    classifier_score: float | None = None
    ranking_score: float
    selected: bool
    snapshot_source: str | None = None
    image_url: str | None = None
    thumbnail_url: str | None = None


class BirdObservationResponse(BaseModel):
    id: int
    bird_index: int
    candidate_id: str
    clip_variant: str
    frame_index: int
    crop_box: list[float]
    detector_confidence: float | None = None
    species: str
    common_name: str | None = None
    scientific_name: str | None = None
    identity_source: Literal["crop", "visit", "manual"] = "crop"
    identity_score: float | None = None
    tracked: bool = Field(False, description="The bird Frigate tracked, which the visit's name is about")
    classifier_label: str | None = None
    classifier_common_name: str | None = None
    classifier_score: float
    manual_species: bool
    is_hidden: bool
    is_unknown: bool = False

    @model_validator(mode="after")
    def apply_unknown_species_policy(self) -> "BirdObservationResponse":
        self.is_unknown = should_hide_species_label(self.species)
        return self


class BirdObservationUpdateRequest(BaseModel):
    species: str | None = Field(default=None, min_length=1, max_length=120)
    is_hidden: bool | None = None
    undo_token: str | None = Field(
        default=None,
        max_length=128,
        description="The species pick this rename goes with, so undoing the pick puts the bird back too",
    )


class BirdScanRequest(BaseModel):
    candidate_id: str = Field(min_length=1, max_length=256)
    expected_media_version: str = Field(min_length=1, max_length=128)
    force: bool = False


class BirdScanResponse(BaseModel):
    event_id: str
    candidate_id: str
    status: Literal["not_scanned", "queued", "running", "completed", "failed"]
    available: bool
    unavailable_reason: str | None = None
    error: str | None = None
    result_count: int | None = None
    count_status: Literal["legacy", "complete", "incomplete", "ambiguous", "not_measured"] = "legacy"
    unconfirmed_regions: tuple[BirdCountRegion, ...] = ()
    excluded_regions: tuple[BirdCountRegion, ...] = ()
    retained_previous: bool = False
    updated_at: str | None = None
    # Progress, only while the scan is live: how many scans run first, then which step is running.
    queue_ahead: int | None = None
    started_at: str | None = None
    stage: Literal["detecting", "naming", "counting", "saving"] | None = None
    stage_done: int | None = None
    stage_total: int | None = None


class SnapshotCandidateListResponse(BaseModel):
    model_config = {"protected_namespaces": ()}

    event_id: str
    current_source: str | None = None
    current_candidate_id: str | None = None
    as_recorded_dismissed: bool = False
    as_recorded_current: bool = False
    protected_photo_choice_ids: list[str] = Field(default_factory=list)
    candidates: list[SnapshotCandidateResponse]
    birds: list[BirdObservationResponse] = Field(default_factory=list)
    model_crop_miss_reason: str | None = None


class SnapshotApplyRequest(BaseModel):
    mode: Literal[
        "candidate",
        "auto_best",
        "full_frame",
        "frigate_hint_crop",
        "model_crop",
        "revert_original",
    ] = "candidate"
    candidate_id: str | None = None


class SnapshotApplyResponse(SnapshotStatusResponse):
    status: Literal["applied"]
    applied_mode: str
    applied_candidate_id: str | None = None


def _iso_or_now(value: datetime | None) -> str:
    normalized = _normalize_utc_naive(value) or datetime.now(timezone.utc).replace(tzinfo=None)
    serialized = serialize_api_datetime(normalized)
    return serialized or ""


def _normalize_utc_naive(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _build_video_share_link_item(row: tuple[object, ...], now: datetime | None = None) -> VideoShareLinkItemResponse:
    current = _normalize_utc_naive(now) or datetime.now(timezone.utc).replace(tzinfo=None)
    link_id, event_id, created_by, watermark_label, created_raw, expires_raw, revoked = row
    created_at = _normalize_utc_naive(_parse_db_timestamp(created_raw))
    expires_at = _normalize_utc_naive(_parse_db_timestamp(expires_raw))

    if not expires_at:
        expires_at = current

    remaining_seconds = max(0, int((expires_at - current).total_seconds()))
    is_active = (not bool(revoked)) and remaining_seconds > 0

    return VideoShareLinkItemResponse(
        id=int(link_id),
        event_id=str(event_id),
        created_by=str(created_by) if created_by is not None else None,
        watermark_label=str(watermark_label) if watermark_label is not None else None,
        created_at=_iso_or_now(created_at),
        expires_at=_iso_or_now(expires_at),
        is_active=is_active,
        remaining_seconds=remaining_seconds,
    )


def _hash_share_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _parse_db_timestamp(value: object) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        normalized = value.replace("Z", "+00:00")
        for fmt in (None, "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f"):
            try:
                if fmt is None:
                    dt = datetime.fromisoformat(normalized)
                else:
                    dt = datetime.strptime(value, fmt)
                # Normalize any timezone-aware values to naive UTC for comparison/storage consistency.
                if dt.tzinfo is not None:
                    dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
                return dt
            except ValueError:
                continue
    return None


async def _resolve_video_share_token(share_token: str, event_id: str | None = None) -> dict[str, object] | None:
    if not SHARE_TOKEN_PATTERN.match(share_token):
        return None

    token_hash = _hash_share_token(share_token)
    async with get_db() as db:
        row = await VideoShareRepository(db).get_by_token_hash(token_hash)

    if not row:
        return None

    frigate_event, watermark_label, expires_raw, revoked = row
    expires_at = _parse_db_timestamp(expires_raw)
    if not expires_at:
        return None
    if bool(revoked):
        return None
    if expires_at <= datetime.now(timezone.utc).replace(tzinfo=None):
        return None
    if event_id and frigate_event != event_id:
        return None

    return {
        "frigate_event": frigate_event,
        "watermark_label": watermark_label,
        "expires_at": expires_at,
    }


async def _create_video_share_token(
    event_id: str,
    expires_in_minutes: int,
    created_by: str | None,
    watermark_label: str | None,
) -> tuple[int, str, datetime]:
    expires_at = datetime.utcnow() + timedelta(minutes=expires_in_minutes)

    async with get_db() as db:
        repo = VideoShareRepository(db)
        for _ in range(5):
            token = secrets.token_urlsafe(24)
            token_hash = _hash_share_token(token)
            try:
                link_id = await repo.create(
                    token_hash=token_hash,
                    event_id=event_id,
                    created_by=created_by,
                    watermark_label=watermark_label,
                    expires_at=expires_at,
                )
                return link_id, token, expires_at
            except sqlite3.IntegrityError:
                # Extremely unlikely hash collision/token replay; retry with a fresh token.
                continue

    raise RuntimeError("Failed to create a unique video share token")


async def _list_active_video_share_links(event_id: str) -> list[VideoShareLinkItemResponse]:
    now = datetime.utcnow()
    async with get_db() as db:
        rows = await VideoShareRepository(db).list_active(event_id, now)

    return [_build_video_share_link_item(row, now=now) for row in rows]


async def _update_video_share_link(
    event_id: str,
    link_id: int,
    *,
    expires_in_minutes: int | None,
    watermark_provided: bool,
    watermark_label: str | None,
) -> VideoShareLinkItemResponse | None:
    now = datetime.utcnow()
    if expires_in_minutes is None and not watermark_provided:
        return None

    async with get_db() as db:
        repo = VideoShareRepository(db)
        existing = await repo.get_active(event_id, link_id, now)

        if not existing:
            return None
        updated = await repo.update_active(
            event_id,
            link_id,
            expires_at=now + timedelta(minutes=expires_in_minutes) if expires_in_minutes is not None else None,
            update_watermark=watermark_provided,
            watermark_label=watermark_label,
        )

    if not updated:
        return None

    return _build_video_share_link_item(updated, now=datetime.utcnow())


async def _revoke_video_share_link(event_id: str, link_id: int) -> bool:
    now = datetime.utcnow()
    async with get_db() as db:
        return await VideoShareRepository(db).revoke_active(event_id, link_id, now)


async def cleanup_expired_video_share_links() -> int:
    """Delete stale share links (expired and revoked) to keep table size bounded."""
    now = datetime.now(timezone.utc)
    async with get_db() as db:
        return await VideoShareRepository(db).delete_expired_or_revoked(now)


def _has_valid_share_context(request: Request, event_id: str) -> bool:
    share = getattr(request.state, "video_share", None)
    return bool(share and share.get("frigate_event") == event_id)


async def get_proxy_auth_context(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
    header_key: str = Security(api_key_header),
    query_key: str = Security(api_key_query),
) -> AuthContext:
    share_token = request.query_params.get("share")
    event_id = request.path_params.get("event_id")
    if share_token and event_id and validate_event_id(event_id):
        share = await _resolve_video_share_token(share_token, event_id)
        if share:
            request.state.video_share = share
            return AuthContext(auth_level=AuthLevel.GUEST, username="video_share")

    return await get_auth_context_with_legacy(request, credentials, header_key, query_key)


async def require_event_access(event_id: str, auth: AuthContext, lang: str, media: str = "snapshot") -> None:
    """Ensure guests can only access visible, recent events, and only the
    media kinds the owner shares (#291)."""
    if auth.is_owner:
        return

    from app.services.garden_media_policy import capture_id_from_motion_clip_event

    if capture_id_from_motion_clip_event(event_id) is not None:
        raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.event_not_found", lang))

    if settings.public_access.enabled:
        if media == "snapshot" and not settings.public_access.show_snapshots:
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.event_not_found", lang))
        if media == "clip" and not settings.public_access.show_clips:
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.event_not_found", lang))

    garden_seen: str | None = None
    try:
        async with get_db() as db:
            repo = DetectionRepository(db)
            detection = await repo.get_by_frigate_event(event_id)
            # A confirmed Garden animal's event is shared as a bird detection's is.
            if detection is None and settings.system.beta_garden_animals and settings.public_access.enabled:
                garden_seen = await GardenRepository(db).confirmed_observed_at(event_id)
    except sqlite3.OperationalError as exc:
        log = structlog.get_logger()
        log.warning("Failed to check event access; refusing media", error_type=type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail=i18n_service.translate("errors.proxy.access_check_unavailable", lang),
            headers={"Retry-After": "5"},
        ) from exc

    if garden_seen is not None:
        seen_at = datetime.fromisoformat(garden_seen)
    elif (
        not detection
        or detection.is_hidden
        or getattr(detection, "held_for_review", False)
        or not detection.detection_time
    ):
        raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.event_not_found", lang))
    else:
        seen_at = detection.detection_time

    if settings.public_access.enabled:
        cutoff, end = public_media_window()
        stamp = utc_naive_datetime(seen_at)
        if stamp < cutoff.replace(tzinfo=None) or (end is not None and stamp >= end.replace(tzinfo=None)):
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.event_not_found", lang))


def _normalize_detection_timestamp(value: datetime | None) -> int | None:
    if value is None:
        return None
    if value.tzinfo is None:
        # Detection rows have historically been stored as naive local wall time.
        # Treat naive values as local time here so full-visit clip windows line up
        # with the detection shown in Explorer instead of being shifted as UTC.
        value = value.astimezone()
    else:
        value = value.astimezone(timezone.utc)
    return int(value.timestamp())


def _timestamp_from_event_id(event_id: str) -> int | None:
    raw = (event_id or "").strip()
    if not raw:
        return None

    prefix = raw.split("-", 1)[0]
    try:
        parsed = float(prefix)
    except (TypeError, ValueError):
        return None
    if parsed <= 0:
        return None
    return int(parsed)


async def _resolve_recording_clip_detection_timestamp(
    event_id: str,
    detection_time: datetime | None,
) -> int | None:
    # Frigate's timestamp-prefixed event ids are the cheapest reliable source.
    # Prefer them so clip probes do not trigger an extra Frigate API lookup.
    event_id_timestamp = _timestamp_from_event_id(event_id)
    if event_id_timestamp is not None:
        return event_id_timestamp

    # Explicit timezone data is already unambiguous, so prefer it before
    # incurring a Frigate API lookup. The network fallback is mainly for
    # legacy naive rows or nonstandard event ids.
    if detection_time is not None and detection_time.tzinfo is not None:
        return _normalize_detection_timestamp(detection_time)

    try:
        event_data = await frigate_client.get_event(event_id)
    except Exception as exc:
        structlog.get_logger().warning(
            "Failed to fetch Frigate event while resolving recording clip timestamp",
            event_id=event_id,
            error=safe_error_message(exc),
        )
        event_data = None

    if isinstance(event_data, dict):
        start_time = event_data.get("start_time")
        try:
            if start_time is not None:
                parsed = float(start_time)
                if parsed > 0:
                    return int(parsed)
        except (TypeError, ValueError):
            pass

    return _normalize_detection_timestamp(detection_time)


async def _get_recording_clip_context(event_id: str, lang: str) -> tuple[str, int, int]:
    async with get_db() as db:
        repo = DetectionRepository(db)
        detection = await repo.get_by_frigate_event(event_id)

    if not detection or not detection.detection_time or not detection.camera_name:
        raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.event_not_found", lang))

    detected_at = await _resolve_recording_clip_detection_timestamp(
        event_id,
        detection.detection_time,
    )
    if detected_at is None:
        raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.event_not_found", lang))

    start_ts = max(0, detected_at - settings.frigate.recording_clip_before_seconds)
    end_ts = detected_at + settings.frigate.recording_clip_after_seconds
    if end_ts <= start_ts:
        end_ts = start_ts + 1

    return detection.camera_name, start_ts, end_ts


def _minimum_acceptable_recording_clip_duration_seconds(start_ts: int, end_ts: int) -> float:
    expected = max(1.0, float(end_ts - start_ts))
    tolerance = max(expected - 2.0, expected * 0.9)
    return max(1.0, min(expected, tolerance))


async def _get_valid_cached_recording_clip_path(event_id: str, lang: str):
    cached_path, state, _duration, camera_name, start_ts, end_ts = await _get_cached_recording_clip_details(
        event_id,
        lang,
    )
    return (cached_path if state == "complete" else None), camera_name, start_ts, end_ts


async def _get_cached_recording_clip_details(
    event_id: str,
    lang: str,
    *,
    resolve_context: bool = True,
) -> tuple[FilePath | None, RecordingClipCacheState | None, float | None, str | None, int | None, int | None]:
    from app.services.media_cache import media_cache

    raw_cached_path: FilePath | None = None
    raw_cached_path = media_cache.get_recording_clip_path(event_id)
    if not raw_cached_path:
        if not resolve_context:
            return None, None, None, None, None, None
        camera_name, start_ts, end_ts = await _get_recording_clip_context(event_id, lang)
        return None, None, None, camera_name, start_ts, end_ts

    try:
        camera_name, start_ts, end_ts = await _get_recording_clip_context(event_id, lang)
    except HTTPException:
        duration = media_cache.get_recording_clip_duration_seconds(event_id)
        state: RecordingClipCacheState | None = "partial" if duration is not None else None
        return (raw_cached_path if state else None), state, duration, None, None, None

    min_duration = _minimum_acceptable_recording_clip_duration_seconds(start_ts, end_ts)
    complete_path = media_cache.get_recording_clip_path(
        event_id,
        min_duration_seconds=min_duration,
    )
    duration = media_cache.get_recording_clip_duration_seconds(event_id)
    if complete_path:
        return complete_path, "complete", duration, camera_name, start_ts, end_ts
    if duration is None:
        return None, None, None, camera_name, start_ts, end_ts
    return raw_cached_path, "partial", duration, camera_name, start_ts, end_ts


def _recording_clip_response_headers(
    state: RecordingClipCacheState,
    duration_seconds: float | None,
    *,
    include_variant: bool = False,
) -> dict[str, str]:
    headers = {
        RECORDING_CLIP_READY_HEADER: "cached" if state == "complete" else "partial",
        RECORDING_CLIP_STATE_HEADER: state,
    }
    if duration_seconds is not None:
        headers[RECORDING_CLIP_DURATION_HEADER] = f"{duration_seconds:.2f}"
    if include_variant:
        headers[CLIP_VARIANT_HEADER] = "recording"
    return headers


async def _is_no_recordings_response(response: httpx.Response) -> bool:
    if response.status_code not in {400, 404}:
        return False
    try:
        payload = response.json()
    except Exception:
        payload = None
    if payload is None:
        try:
            await response.aread()
        except Exception:
            return False
        try:
            payload = response.json()
        except Exception:
            payload = None
    message = str((payload or {}).get("message") or response.text or "")
    return "No recordings found for the specified time range" in message


async def _probe_recording_clip_response(
    clip_url: str,
    headers: dict[str, str],
    *,
    timeout: float,
) -> tuple[httpx.AsyncClient, httpx.Response]:
    client = get_http_client()
    req = client.build_request("GET", clip_url, headers=headers, timeout=timeout)
    response = await client.send(req, stream=True)
    return client, response


async def _recording_clip_exists_for_share(event_id: str, lang: str) -> bool:
    if not settings.frigate.clips_enabled or not settings.frigate.recording_clip_enabled:
        raise HTTPException(status_code=403, detail=i18n_service.translate("errors.clip_disabled", lang))

    cached_path, camera_name, start_ts, end_ts = await _get_valid_cached_recording_clip_path(event_id, lang)
    if cached_path:
        return True

    clip_url = frigate_client.get_camera_recording_clip_url(camera_name, start_ts, end_ts)
    headers = frigate_client._get_headers()
    _client, response = await _probe_recording_clip_response(clip_url, headers, timeout=10.0)
    try:
        if await _is_no_recordings_response(response) or response.status_code == 404:
            return False
        response.raise_for_status()
        return True
    finally:
        await response.aclose()


async def _fetch_recording_clip_ready(
    event_id: str, lang: str, auth: AuthContext | None = None
) -> RecordingClipCacheState:
    from app.services.media_cache import media_cache, _MIN_VALID_CLIP_BYTES

    cached_path, state, _duration, camera_name, start_ts, end_ts = await _get_cached_recording_clip_details(
        event_id,
        lang,
    )
    if cached_path and state == "complete":
        return "complete"

    lock = _recording_clip_fetch_lock(event_id)
    async with lock:
        cached_path, state, _duration, camera_name, start_ts, end_ts = await _get_cached_recording_clip_details(
            event_id,
            lang,
        )
        if cached_path and state == "complete":
            return "complete"

        clip_url = frigate_client.get_camera_recording_clip_url(camera_name, start_ts, end_ts)
        headers = frigate_client._get_headers()

        client = httpx.AsyncClient(timeout=120.0)
        req = client.build_request("GET", clip_url, headers=headers)
        response = await client.send(req, stream=True)
        try:
            if await _is_no_recordings_response(response) or response.status_code == 404:
                raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang))
            response.raise_for_status()

            # Stored before it is served, so a replayed visit is not fetched twice; a host that
            # cannot write media streams it instead.
            should_cache = media_cache.available
            if should_cache:
                cached = await media_cache.cache_recording_clip_streaming(event_id, response.aiter_bytes())
                if not cached:
                    raise HTTPException(
                        status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang)
                    )
                _path, cached_state, _duration, _camera, _start, _end = await _get_cached_recording_clip_details(
                    event_id,
                    lang,
                )
                if cached_state is None:
                    raise HTTPException(
                        status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang)
                    )
                return cached_state

            total_size = 0
            async for chunk in response.aiter_bytes():
                if chunk:
                    total_size += len(chunk)
            if total_size < _MIN_VALID_CLIP_BYTES:
                raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang))
            return "complete"
        except HTTPException:
            raise
        except httpx.TimeoutException:
            raise HTTPException(status_code=504, detail=i18n_service.translate("errors.proxy.frigate_timeout", lang))
        except httpx.HTTPStatusError as e:
            raise HTTPException(
                status_code=e.response.status_code,
                detail=i18n_service.translate("errors.proxy.frigate_error", lang, status_code=e.response.status_code),
            )
        except httpx.RequestError:
            raise HTTPException(
                status_code=502,
                detail=_frigate_unreachable_detail(lang, auth),
            )
        finally:
            await response.aclose()
            await client.aclose()


async def _ensure_preview_assets(event_id: str, lang: str, auth: AuthContext | None = None) -> str:
    """Ensure preview sprite + manifest exist in media cache."""
    from app.services.media_cache import media_cache
    from app.services.video_preview_service import video_preview_service

    if not media_cache.available:
        raise HTTPException(status_code=503, detail=i18n_service.translate("errors.proxy.preview_disabled", lang))

    if media_cache.get_preview_sprite_path(event_id) and await media_cache.get_preview_manifest(event_id):
        return "cache_hit"

    lock = _preview_lock(event_id)
    async with lock:
        # Another request may have generated assets while waiting.
        if media_cache.get_preview_sprite_path(event_id) and await media_cache.get_preview_manifest(event_id):
            return "cache_hit"

        clip_path = media_cache.get_clip_path(event_id)
        temp_clip: FilePath | None = None

        if clip_path is None:
            clip_url = f"{settings.frigate.frigate_url}/api/events/{event_id}/clip.mp4"
            headers = frigate_client._get_headers()
            client = get_http_client()
            try:
                resp = await client.get(clip_url, headers=headers, timeout=60.0)
                if resp.status_code == 404:
                    raise HTTPException(
                        status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang)
                    )
                resp.raise_for_status()
                if not resp.content:
                    raise HTTPException(status_code=502, detail=i18n_service.translate("errors.proxy.empty_clip", lang))
                # Reject Frigate stub responses (clip not retained).
                # Frigate returns ~78 bytes for expired clips; no valid MP4 is
                # this small, so treat anything under the same threshold used by
                # the media cache as a missing clip rather than crashing OpenCV.
                from app.services.media_cache import _MIN_VALID_CLIP_BYTES

                if len(resp.content) < _MIN_VALID_CLIP_BYTES:
                    raise HTTPException(
                        status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang)
                    )
                with NamedTemporaryFile(delete=False, suffix=".mp4") as tmp:
                    tmp.write(resp.content)
                    temp_clip = FilePath(tmp.name)
                clip_path = temp_clip
            except HTTPException:
                raise
            except httpx.TimeoutException:
                raise HTTPException(
                    status_code=504, detail=i18n_service.translate("errors.proxy.frigate_timeout", lang)
                )
            except httpx.HTTPStatusError as e:
                raise HTTPException(
                    status_code=e.response.status_code,
                    detail=i18n_service.translate(
                        "errors.proxy.frigate_error", lang, status_code=e.response.status_code
                    ),
                )
            except httpx.RequestError:
                raise HTTPException(
                    status_code=502,
                    detail=_frigate_unreachable_detail(lang, auth),
                )

        try:
            started = perf_counter()
            sprite_bytes, cues = video_preview_service.generate(clip_path)
            manifest_json = json.dumps(
                {
                    "version": 1,
                    "event_id": event_id,
                    "tile_width": video_preview_service.tile_width,
                    "tile_height": video_preview_service.tile_height,
                    "cues": [c.__dict__ for c in cues],
                }
            )
            cached = await media_cache.cache_preview_assets(event_id, sprite_bytes, manifest_json)
            if not cached:
                VIDEO_PREVIEW_GENERATION.labels(outcome="cache_write_failed").inc()
                VIDEO_PREVIEW_GENERATION_SECONDS.labels(outcome="cache_write_failed").observe(perf_counter() - started)
                raise HTTPException(
                    status_code=500, detail=i18n_service.translate("errors.proxy.preview_generation_failed", lang)
                )
            VIDEO_PREVIEW_GENERATION.labels(outcome="generated").inc()
            VIDEO_PREVIEW_GENERATION_SECONDS.labels(outcome="generated").observe(perf_counter() - started)
            return "generated"
        except HTTPException:
            raise
        except Exception:
            VIDEO_PREVIEW_GENERATION.labels(outcome="error").inc()
            raise HTTPException(
                status_code=500, detail=i18n_service.translate("errors.proxy.preview_generation_failed", lang)
            )
        finally:
            if temp_clip is not None:
                try:
                    await asyncio.to_thread(temp_clip.unlink, missing_ok=True)
                except Exception:
                    pass


@router.post("/video-share", response_model=VideoShareCreateResponse)
@share_create_rate_limit()
async def create_video_share_link(
    request: Request,
    payload: VideoShareCreateRequest,
    auth: AuthContext = Depends(get_proxy_auth_context),
):
    lang = get_user_language(request)
    if not auth.is_owner:
        raise HTTPException(status_code=403, detail="Owner privileges required for this operation")

    event_id = payload.event_id.strip()
    if not validate_event_id(event_id):
        raise HTTPException(status_code=400, detail=i18n_service.translate("errors.proxy.invalid_event_id", lang))

    if not settings.frigate.clips_enabled:
        raise HTTPException(status_code=403, detail=i18n_service.translate("errors.clip_disabled", lang))

    from app.services.garden_media_policy import capture_id_from_motion_clip_event

    if capture_id_from_motion_clip_event(event_id) is not None:
        raise HTTPException(
            status_code=403,
            detail="Motion capture clips are owner-only and cannot be shared",
        )

    clip_variant = payload.clip_variant or "event"
    if clip_variant == "event":
        try:
            event_data = await frigate_client.get_event(event_id)
        except Exception:
            event_data = None

        if not event_data or not event_data.get("has_clip", False):
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_available", lang))
    else:
        recording_exists = await _recording_clip_exists_for_share(event_id, lang)
        if not recording_exists:
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang))

    watermark = payload.watermark_label.strip() if payload.watermark_label else None
    if watermark == "":
        watermark = None

    if watermark is None:
        watermark = auth.username or "Shared"

    link_id, token, expires_at = await _create_video_share_token(
        event_id=event_id,
        expires_in_minutes=payload.expires_in_minutes,
        created_by=auth.username,
        watermark_label=watermark,
    )

    base = _share_base_url(request)
    share_url = f"{base}/events?event={quote_plus(event_id)}&video=1&share={quote_plus(token)}"
    if clip_variant == "recording":
        share_url = f"{share_url}&clip=recording"

    structlog.get_logger().info(
        "VIDEO_SHARE_AUDIT: Share link created",
        event_type="video_share_link_created",
        event_id=event_id,
        link_id=link_id,
        created_by=auth.username,
        expires_in_minutes=payload.expires_in_minutes,
        watermark_label=watermark,
    )

    return VideoShareCreateResponse(
        link_id=link_id,
        event_id=event_id,
        token=token,
        share_url=share_url,
        expires_at=expires_at.isoformat(),
        expires_in_minutes=payload.expires_in_minutes,
        watermark_label=watermark,
    )


@router.get("/video-share/{event_id}", response_model=VideoShareInfoResponse)
async def get_video_share_info(
    request: Request,
    event_id: str = Path(..., min_length=1, max_length=64),
    auth: AuthContext = Depends(get_proxy_auth_context),
):
    lang = get_user_language(request)
    if not validate_event_id(event_id):
        raise HTTPException(status_code=400, detail=i18n_service.translate("errors.proxy.invalid_event_id", lang))

    share = getattr(request.state, "video_share", None)
    if not share or share.get("frigate_event") != event_id:
        if auth.is_owner:
            share_token = request.query_params.get("share")
            if share_token:
                share = await _resolve_video_share_token(share_token, event_id)
        if not share:
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.event_not_found", lang))

    expires_at = share.get("expires_at")
    if not isinstance(expires_at, datetime):
        raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.event_not_found", lang))

    return VideoShareInfoResponse(
        event_id=event_id,
        expires_at=expires_at.isoformat(),
        watermark_label=share.get("watermark_label"),
    )


@router.get("/video-share/{event_id}/links", response_model=VideoShareLinkListResponse)
async def list_video_share_links(
    request: Request,
    event_id: str = Path(..., min_length=1, max_length=64),
    auth: AuthContext = Depends(get_proxy_auth_context),
):
    lang = get_user_language(request)
    if not auth.is_owner:
        raise HTTPException(status_code=403, detail="Owner privileges required for this operation")

    if not validate_event_id(event_id):
        raise HTTPException(status_code=400, detail=i18n_service.translate("errors.proxy.invalid_event_id", lang))

    links = await _list_active_video_share_links(event_id)
    return VideoShareLinkListResponse(event_id=event_id, links=links)


@router.patch("/video-share/{event_id}/links/{link_id}", response_model=VideoShareLinkItemResponse)
async def update_video_share_link(
    request: Request,
    payload: VideoShareLinkUpdateRequest,
    event_id: str = Path(..., min_length=1, max_length=64),
    link_id: int = Path(..., ge=1),
    auth: AuthContext = Depends(get_proxy_auth_context),
):
    lang = get_user_language(request)
    if not auth.is_owner:
        raise HTTPException(status_code=403, detail="Owner privileges required for this operation")

    if not validate_event_id(event_id):
        raise HTTPException(status_code=400, detail=i18n_service.translate("errors.proxy.invalid_event_id", lang))

    fields_set = set(payload.model_fields_set)
    has_expiry_update = "expires_in_minutes" in fields_set
    has_watermark_update = "watermark_label" in fields_set
    if not has_expiry_update and not has_watermark_update:
        raise HTTPException(status_code=400, detail="At least one update field must be provided")

    watermark: str | None = None
    if has_watermark_update:
        raw_watermark = payload.watermark_label
        if raw_watermark is not None:
            raw_watermark = raw_watermark.strip()
        watermark = raw_watermark or None

    updated = await _update_video_share_link(
        event_id=event_id,
        link_id=link_id,
        expires_in_minutes=payload.expires_in_minutes if has_expiry_update else None,
        watermark_provided=has_watermark_update,
        watermark_label=watermark,
    )

    if not updated:
        raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.event_not_found", lang))

    structlog.get_logger().info(
        "VIDEO_SHARE_AUDIT: Share link updated",
        event_type="video_share_link_updated",
        event_id=event_id,
        link_id=link_id,
        updated_by=auth.username,
        expires_in_minutes=payload.expires_in_minutes if has_expiry_update else None,
        watermark_updated=has_watermark_update,
    )
    return updated


@router.post("/video-share/{event_id}/links/{link_id}/revoke", response_model=VideoShareRevokeResponse)
async def revoke_video_share_link(
    request: Request,
    event_id: str = Path(..., min_length=1, max_length=64),
    link_id: int = Path(..., ge=1),
    auth: AuthContext = Depends(get_proxy_auth_context),
):
    lang = get_user_language(request)
    if not auth.is_owner:
        raise HTTPException(status_code=403, detail="Owner privileges required for this operation")

    if not validate_event_id(event_id):
        raise HTTPException(status_code=400, detail=i18n_service.translate("errors.proxy.invalid_event_id", lang))

    revoked = await _revoke_video_share_link(event_id=event_id, link_id=link_id)
    if not revoked:
        raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.event_not_found", lang))

    structlog.get_logger().info(
        "VIDEO_SHARE_AUDIT: Share link revoked",
        event_type="video_share_link_revoked",
        event_id=event_id,
        link_id=link_id,
        revoked_by=auth.username,
    )
    return VideoShareRevokeResponse(status="revoked", event_id=event_id, link_id=link_id)


@router.get("/frigate/test", response_model=FrigateTestResponse)
async def test_frigate_connection(
    request: Request,
    url: str | None = Query(default=None, max_length=2048),
    auth: AuthContext = Depends(require_owner),
):
    """Test connection to Frigate and return status with details."""
    try:
        base_url = validated_http_base_url(
            url if url is not None else settings.frigate.frigate_url,
            integration_name="Frigate",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    version_url = f"{base_url}/api/version"
    client = get_http_client()
    saved_base_url = str(settings.frigate.frigate_url or "").strip().rstrip("/")
    # Never forward a stored Frigate bearer token to a different on-screen host.
    headers = frigate_client._get_headers() if base_url == saved_base_url else {}
    lang = get_user_language(request)
    try:
        resp = await client.get(version_url, headers=headers, timeout=10.0)
        resp.raise_for_status()
        version = resp.text.strip().strip('"')
        return {"status": "ok", "frigate_url": redact_address(base_url), "version": version}
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail=i18n_service.translate("errors.proxy.frigate_timeout", lang))
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 401:
            raise HTTPException(
                status_code=401, detail=i18n_service.translate("errors.proxy.frigate_auth_failed", lang)
            )
        raise HTTPException(
            status_code=e.response.status_code,
            detail=i18n_service.translate("errors.proxy.frigate_error", lang, status_code=e.response.status_code),
        )
    except httpx.RequestError:
        raise HTTPException(
            status_code=502,
            detail=i18n_service.translate("errors.proxy.connection_failed", lang, url=redact_address(base_url)),
        )


@router.get("/frigate/config", response_class=Response)
async def proxy_config(request: Request, auth: AuthContext = Depends(require_owner)):
    url = f"{settings.frigate.frigate_url}/api/config"
    client = get_http_client()
    headers = frigate_client._get_headers()
    lang = get_user_language(request)
    try:
        resp = await client.get(url, headers=headers)
        resp.raise_for_status()
        return Response(content=resp.content, media_type=resp.headers.get("content-type", "application/json"))
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail=i18n_service.translate("errors.proxy.frigate_timeout", lang))
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 401:
            raise HTTPException(
                status_code=401, detail=i18n_service.translate("errors.proxy.frigate_auth_failed", lang)
            )
        raise HTTPException(
            status_code=e.response.status_code,
            detail=i18n_service.translate("errors.proxy.frigate_error", lang, status_code=e.response.status_code),
        )
    except httpx.RequestError:
        raise HTTPException(
            status_code=502,
            detail=_frigate_unreachable_detail(lang, auth),
        )


@router.get("/frigate/recording-clip-capability", response_model=RecordingClipCapabilityResponse)
async def get_recording_clip_capability(auth: AuthContext = Depends(require_owner)):
    try:
        frigate_config = await frigate_client.get_config()
    except Exception:
        frigate_config = None

    return evaluate_recording_clip_capability(
        frigate_config=frigate_config,
        selected_cameras=settings.frigate.camera,
    )


@router.get("/frigate/{event_id}/snapshot/status", response_model=SnapshotStatusResponse)
async def get_snapshot_status(
    event_id: str = Path(..., min_length=1, max_length=64),
    auth: AuthContext = Depends(require_owner),
):
    del auth
    if not validate_event_id(event_id):
        raise HTTPException(status_code=400, detail="Invalid event ID format")
    return await _build_snapshot_status(event_id)


@router.post("/frigate/{event_id}/snapshot/hq-bird-crop", response_model=SnapshotGenerateResponse)
async def generate_hq_bird_crop_snapshot(
    event_id: str = Path(..., min_length=1, max_length=64),
    regenerate: bool = Query(False, description="Regenerate frame choices even when an HQ crop already exists"),
    auth: AuthContext = Depends(require_owner),
):
    del auth
    if not validate_event_id(event_id):
        raise HTTPException(status_code=400, detail="Invalid event ID format")
    if not _hq_bird_crop_feature_enabled():
        raise HTTPException(status_code=409, detail="HQ bird crop snapshots are not enabled")
    async with _snapshot_generation_lock(event_id):
        before = await _build_snapshot_status(event_id)
        if before.already_hq_bird_crop and not regenerate:
            return SnapshotGenerateResponse(
                **before.model_dump(),
                status="already_hq_bird_crop",
                result="already_hq_bird_crop",
            )

        async with get_db() as db:
            from app.repositories.processing_job_repository import ProcessingJobRepository
            from app.services.high_quality_snapshot_service import HQ_PROCESSING_PIPELINE

            await ProcessingJobRepository(db).enqueue(HQ_PROCESSING_PIPELINE, event_id, force=True)
        result = await high_quality_snapshot_service.process_event(event_id, manual_override=regenerate)
        after = await _build_snapshot_status(event_id)
        if result == "bird_crop_replaced":
            status = "generated_hq_bird_crop"
        elif result == "replaced":
            status = "generated_hq_snapshot"
        elif result in {
            "existing_crop_preserved",
            "manual_selection_preserved",
            "photo_settings_unreadable",
            "photo_set_aside",
        }:
            # The photo was kept, which is an answer rather than an error, so the record can say why.
            status = result
        else:
            raise HTTPException(status_code=409, detail=f"HQ bird crop generation unavailable: {result}")

        return SnapshotGenerateResponse(
            **after.model_dump(),
            status=status,
            result=result,
        )


@router.get("/frigate/{event_id}/snapshot/candidates", response_model=SnapshotCandidateListResponse)
async def get_snapshot_candidates(
    request: Request,
    event_id: str = Path(..., min_length=1, max_length=64),
    auth: AuthContext = Depends(require_owner),
):
    del auth
    if not validate_event_id(event_id):
        raise HTTPException(status_code=400, detail="Invalid event ID format")
    async with photo_choice_lock(event_id):
        listing = await _read_snapshot_candidate_listing(event_id)
    return await _build_snapshot_candidates_response(request, event_id, listing)


@router.get("/frigate/{event_id}/birds/scan", response_model=BirdScanResponse)
async def get_bird_scan(
    event_id: str = Path(..., min_length=1, max_length=64),
    candidate_id: str = Query(..., min_length=1, max_length=256),
    expected_media_version: str | None = Query(None, min_length=1, max_length=128),
    auth: AuthContext = Depends(require_owner),
) -> BirdScanResponse:
    from app.repositories.bird_scan_repository import BirdScanNotFoundError
    from app.services.bird_scan_service import bird_scan_service

    del auth
    if not validate_event_id(event_id):
        raise HTTPException(status_code=400, detail="Invalid event ID format")
    try:
        return BirdScanResponse.model_validate(
            await bird_scan_service.get_status(event_id, candidate_id, expected_media_version=expected_media_version)
        )
    except BirdScanNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Detection not found") from exc


@router.post("/frigate/{event_id}/birds/scan", response_model=BirdScanResponse, status_code=202)
async def request_bird_scan(
    request: BirdScanRequest,
    event_id: str = Path(..., min_length=1, max_length=64),
    auth: AuthContext = Depends(require_owner),
) -> BirdScanResponse:
    from app.repositories.bird_scan_repository import BirdScanBusyError, BirdScanNotFoundError
    from app.services.bird_scan_service import BirdScanUnavailable, bird_scan_service

    del auth
    if not validate_event_id(event_id):
        raise HTTPException(status_code=400, detail="Invalid event ID format")
    try:
        result = await bird_scan_service.enqueue(
            event_id, request.candidate_id, force=request.force, expected_media_version=request.expected_media_version
        )
        return BirdScanResponse.model_validate(result)
    except BirdScanNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Detection not found") from exc
    except BirdScanBusyError as exc:
        raise HTTPException(status_code=409, detail="scan_in_progress") from exc
    except BirdScanUnavailable as exc:
        raise HTTPException(
            status_code=429 if str(exc) == "queue_full" else 409, detail=safe_error_message(exc)
        ) from exc


@router.patch("/frigate/{event_id}/birds/{bird_id}", response_model=BirdObservationResponse)
async def update_counted_bird(
    request: Request,
    update: BirdObservationUpdateRequest,
    event_id: str = Path(..., min_length=1, max_length=64),
    bird_id: int = Path(..., ge=1),
    auth: AuthContext = Depends(require_owner),
) -> BirdObservationResponse:
    del auth
    if not validate_event_id(event_id):
        raise HTTPException(status_code=400, detail="Invalid event ID format")
    if (update.species is None) == (update.is_hidden is None):
        raise HTTPException(status_code=400, detail="Change either species or visibility")
    species = update.species.strip() if update.species is not None else None
    if update.species is not None and not species:
        raise HTTPException(status_code=400, detail="Species is required")
    async with get_db() as db:
        repo = BirdObservationRepository(db)
        if species is not None:
            from app.services.classifier_service import get_classifier

            species = await SpeciesRepository(db).resolve_exact_species(species, get_classifier().labels)
            if not species or should_hide_species_label(species):
                raise HTTPException(status_code=400, detail="Choose a complete species from the search results")
            if update.undo_token:
                updated = await record_counted_bird_sync(
                    db, token=update.undo_token, event_id=event_id, bird_id=bird_id, species=species
                )
            else:
                updated = await repo.set_species(event_id, bird_id, species)
        else:
            updated = await repo.set_hidden(event_id, bird_id, bool(update.is_hidden))
        if not updated:
            raise HTTPException(status_code=404, detail="Counted bird not found")
        birds = await repo.named_for_event(event_id, get_user_language(request))
    bird = next((item for item in birds if item["id"] == bird_id), None)
    if bird is None:
        raise HTTPException(status_code=404, detail="Counted bird not found")
    return BirdObservationResponse.model_validate(bird)


@router.get("/frigate/{event_id}/snapshot/candidates/{candidate_id}/thumbnail.jpg", response_class=Response)
async def get_snapshot_candidate_thumbnail(
    event_id: str = Path(..., min_length=1, max_length=64),
    candidate_id: str = Path(..., min_length=1, max_length=160),
    auth: AuthContext = Depends(require_owner),
):
    del auth
    if not validate_event_id(event_id):
        raise HTTPException(status_code=400, detail="Invalid event ID format")
    candidates = await _list_snapshot_candidates(event_id)
    candidate = next((item for item in candidates if str(item.get("candidate_id") or "") == candidate_id), None)
    if candidate is None:
        raise HTTPException(status_code=404, detail="Snapshot candidate not found")
    from app.services.media_cache import media_cache

    thumbnail_ref = str(candidate.get("thumbnail_ref") or "").strip()
    if not thumbnail_ref:
        raise HTTPException(status_code=404, detail="Snapshot candidate thumbnail unavailable")
    thumbnail_bytes = await media_cache.get_thumbnail(thumbnail_ref)
    if not thumbnail_bytes:
        raise HTTPException(status_code=404, detail="Snapshot candidate thumbnail unavailable")
    return Response(content=thumbnail_bytes, media_type="image/jpeg", headers=SNAPSHOT_NO_STORE_HEADERS)


@router.get("/frigate/{event_id}/snapshot/candidates/{candidate_id}/image.jpg", response_class=Response)
async def get_snapshot_candidate_image(
    event_id: str = Path(..., min_length=1, max_length=64),
    candidate_id: str = Path(..., min_length=1, max_length=160),
    auth: AuthContext = Depends(require_owner),
):
    """Return the retained full-resolution candidate for the large preview surface."""
    del auth
    if not validate_event_id(event_id):
        raise HTTPException(status_code=400, detail="Invalid event ID format")
    candidates = await _list_snapshot_candidates(event_id)
    candidate = next((item for item in candidates if str(item.get("candidate_id") or "") == candidate_id), None)
    if candidate is None:
        raise HTTPException(status_code=404, detail="Snapshot candidate not found")
    from app.services.media_cache import media_cache

    image_ref = str(candidate.get("image_ref") or "").strip()
    if not image_ref:
        raise HTTPException(status_code=404, detail="Snapshot candidate image unavailable")
    image_bytes = await media_cache.get_snapshot(image_ref)
    if not image_bytes:
        raise HTTPException(status_code=404, detail="Snapshot candidate image unavailable")
    return Response(content=image_bytes, media_type="image/jpeg", headers=SNAPSHOT_NO_STORE_HEADERS)


PhotoChoiceCandidateId = Annotated[str, Field(min_length=1, max_length=160)]


class SnapshotDismissRequest(BaseModel):
    dismissed: bool
    # The other framings behind the same thumbnail, removed or restored with candidate_id in one
    # step, so removing a folded photo never leaves its whole frame standing in for it (#1107).
    companion_candidate_ids: list[PhotoChoiceCandidateId] | None = Field(default=None, max_length=16)
    # Restore only: the pixels each dismissal was bound to when it was made. A dismissal of
    # replacement pixels made since then is a later removal, and Undo leaves it in place.
    expected_content_identities: (
        dict[PhotoChoiceCandidateId, Annotated[str, Field(min_length=1, max_length=160)]] | None
    ) = Field(default=None, max_length=17)


class SnapshotDismissalTarget(BaseModel):
    candidate_id: str
    content_identity: str


class SnapshotDismissResponse(SnapshotCandidateListResponse):
    # The dismissals this request created (removing) or cleared (restoring); ones that already
    # stood, or were already gone, are not listed. An Undo restores exactly these.
    changed_dismissals: list[SnapshotDismissalTarget] = Field(default_factory=list)


@router.patch("/frigate/{event_id}/snapshot/candidates/{candidate_id}", response_model=SnapshotDismissResponse)
async def dismiss_snapshot_candidate(
    request: Request,
    body: SnapshotDismissRequest,
    event_id: str = Path(..., min_length=1, max_length=64),
    candidate_id: str = Path(..., min_length=1, max_length=160),
    auth: AuthContext = Depends(require_owner),
):
    if not validate_event_id(event_id):
        raise HTTPException(400, "Invalid event ID format")
    async with photo_choice_lock(event_id):
        return await _dismiss_snapshot_candidate(request, body, event_id, candidate_id)


async def _dismiss_snapshot_candidate(
    request: Request, body: SnapshotDismissRequest, event_id: str, candidate_id: str
) -> SnapshotDismissResponse:
    expected = body.expected_content_identities
    if expected is not None:
        if body.dismissed:
            raise HTTPException(400, "Expected photographs apply to restoring a photo choice")
        named = {candidate_id, *(body.companion_candidate_ids or [])}
        if not expected or set(expected) != named:
            raise HTTPException(400, "Restore only the exact photo choices named in this request")
    candidates = await _list_snapshot_candidates(event_id)
    try:
        members = resolve_photo_choice(candidates, candidate_id, body.companion_candidate_ids)
    except PhotoChoiceRequestError as error:
        raise HTTPException(400, str(error)) from error
    except PhotoChoiceNotFound as error:
        raise HTTPException(404, str(error)) from error
    verified_digests: dict[str, str] = {}
    if body.dismissed and candidate_id != AS_RECORDED_CANDIDATE_ID:
        from app.services.media_cache import media_cache

        for member in members:
            member_id = str(member["candidate_id"])
            if not member.get("content_sha256") and not member.get("photo_hidden"):
                image_ref = str(member.get("image_ref") or "").strip()
                if image_ref:
                    image_bytes = await media_cache.get_snapshot(image_ref)
                    if image_bytes:
                        verified_digests[member_id] = hashlib.sha256(image_bytes).hexdigest()
    _, saved_photo = await _saved_photo(event_id, candidates)
    async with get_db() as db:
        repository = DetectionRepository(db)
        try:
            if candidate_id == AS_RECORDED_CANDIDATE_ID:
                changed = await repository.dismiss_as_recorded_snapshot(
                    event_id,
                    body.dismissed,
                    is_current=saved_photo.protects_as_recorded,
                    expected_content_identity=expected.get(candidate_id) if expected is not None else None,
                )
            else:
                if body.dismissed and any(
                    member["candidate_id"] in saved_photo.protected_candidate_ids for member in members
                ):
                    raise ValueError(CHOOSE_ANOTHER_PHOTOGRAPH_FIRST)
                changed = await repository.set_snapshot_candidate_dismissals(
                    event_id,
                    [str(member["candidate_id"]) for member in members],
                    body.dismissed,
                    expected_content_identities=expected,
                    verified_digests=verified_digests or None,
                    # The saved photo resolved past these marks, so they no longer name the photo in use.
                    stale_selection={
                        str(member["candidate_id"])
                        for member in members
                        if member.get("selected") and member["candidate_id"] not in saved_photo.protected_candidate_ids
                    },
                )
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
    if changed is None:
        raise HTTPException(404, "Photo choice unavailable")
    listing = await _build_snapshot_candidates_response(
        request, event_id, await _read_snapshot_candidate_listing(event_id)
    )
    return SnapshotDismissResponse(
        **listing.model_dump(),
        changed_dismissals=[SnapshotDismissalTarget(**target) for target in changed],
    )


@router.post("/frigate/{event_id}/snapshot/apply", response_model=SnapshotApplyResponse)
async def apply_snapshot_candidate(
    request_body: SnapshotApplyRequest,
    event_id: str = Path(..., min_length=1, max_length=64),
    auth: AuthContext = Depends(require_owner),
):
    del auth
    if not validate_event_id(event_id):
        raise HTTPException(status_code=400, detail="Invalid event ID format")
    async with photo_choice_lock(event_id):
        return await _apply_snapshot_candidate(request_body, event_id)


async def _apply_snapshot_candidate(request_body: SnapshotApplyRequest, event_id: str) -> SnapshotApplyResponse:
    from app.services.archive_service import archive_service
    from app.services.media_cache import media_cache, validate_film_alignment
    from app.utils.image_io import decode_image_bytes

    applied_candidate_id: str | None = None
    candidate_metadata: dict = {}
    if request_body.mode == "revert_original":
        async with get_db() as db:
            if await DetectionRepository(db).is_as_recorded_dismissed(event_id):
                raise HTTPException(409, "Restore this photo choice before using it")

        if event_id.startswith("manual_"):
            # The upload's own species photo is the original and remains an owner choice.
            from app.services.manual_observation_service import manual_observation_service

            image_unavailable = "Original photo unavailable"
            own_photo = await manual_observation_service.path_for_event(event_id, preview=True)
            if own_photo is None:
                raise HTTPException(status_code=404, detail=image_unavailable)
            image_bytes = await asyncio.to_thread(own_photo.read_bytes)
            snapshot_source = "manual_upload"
        else:
            image_unavailable = "Original Frigate snapshot unavailable"
            image_bytes = await frigate_client.get_snapshot(event_id, crop=True, quality=95)
            if not image_bytes:
                raise HTTPException(status_code=404, detail=image_unavailable)
            snapshot_source = "frigate_snapshot"
    else:
        if request_body.mode == "candidate":
            candidates = await _list_snapshot_candidates(event_id)
        else:
            # Picked by kind and not by name, so only among the photos a person would be offered (#1394).
            candidates = (await _read_snapshot_candidate_listing(event_id)).candidates
        candidate = _pick_snapshot_candidate(candidates, request_body)
        if candidate is None:
            raise HTTPException(status_code=404, detail="Snapshot candidate unavailable")
        if candidate.get("photo_hidden"):
            raise HTTPException(409, "Restore this photo choice before using it")

        image_unavailable = "Snapshot candidate image unavailable"
        image_ref = str(candidate.get("image_ref") or "").strip()
        if not image_ref:
            raise HTTPException(status_code=409, detail=image_unavailable)
        async with media_cache._snapshot_commit_lock(image_ref):
            image_bytes = await media_cache.get_snapshot(image_ref)
            candidate_metadata = await media_cache.get_snapshot_metadata(image_ref) or {}
        if not image_bytes:
            raise HTTPException(status_code=409, detail=image_unavailable)
        snapshot_source = str(candidate.get("snapshot_source") or "high_quality_snapshot")
        applied_candidate_id = str(candidate.get("candidate_id") or "")

    try:
        await asyncio.to_thread(decode_image_bytes, image_bytes)
    except Exception:
        raise HTTPException(status_code=409, detail=image_unavailable) from None
    alignment = validate_film_alignment(candidate_metadata.get("film_alignment"), image_bytes)

    async def commit_choice() -> None:
        replaced = await media_cache.replace_snapshot(
            event_id,
            image_bytes,
            source=snapshot_source,
            manual_selection=True,
            manual_candidate_id=applied_candidate_id or None,
            film_alignment=alignment,
        )
        if not replaced:
            raise HTTPException(status_code=409, detail="Snapshot apply failed")
        async with get_db() as db:
            await DetectionRepository(db).mark_selected_snapshot_candidate(event_id, applied_candidate_id)

    # Keep the photo choice lock through publication and the selected-candidate update.
    await finish_started_operation(commit_choice(), name="snapshot_choice_commit")
    await archive_service.refresh_photograph(event_id)
    after = await _build_snapshot_status(event_id)
    return SnapshotApplyResponse(
        **after.model_dump(),
        status="applied",
        applied_mode=request_body.mode,
        applied_candidate_id=applied_candidate_id,
    )


@router.get("/frigate/{event_id}/snapshot/original.jpg", response_class=Response)
async def proxy_original_snapshot(
    event_id: str = Path(..., min_length=1, max_length=64),
    auth: AuthContext = Depends(require_owner),
):
    del auth
    if not validate_event_id(event_id):
        raise HTTPException(status_code=400, detail="Invalid event ID format")
    if event_id.startswith("manual_"):
        from app.services.manual_observation_service import manual_observation_service

        own_photo = await manual_observation_service.path_for_event(event_id, preview=True)
        if not own_photo:
            raise HTTPException(status_code=404, detail="Original photo unavailable")
        return FileResponse(own_photo, media_type="image/jpeg", headers=SNAPSHOT_NO_STORE_HEADERS)
    snapshot_bytes = await frigate_client.get_snapshot(event_id, crop=True, quality=95)
    if not snapshot_bytes:
        raise HTTPException(status_code=404, detail="Original Frigate snapshot unavailable")
    return Response(content=snapshot_bytes, media_type="image/jpeg", headers=SNAPSHOT_NO_STORE_HEADERS)


@router.get("/frigate/{event_id}/snapshot.jpg", response_class=Response)
@guest_rate_limit()
async def proxy_snapshot(
    request: Request,
    event_id: str = Path(..., min_length=1, max_length=64),
    auth: AuthContext = Depends(get_proxy_auth_context),
):
    from app.services.media_cache import media_cache

    lang = get_user_language(request)

    if not validate_event_id(event_id):
        raise HTTPException(status_code=400, detail=i18n_service.translate("errors.proxy.invalid_event_id", lang))

    if not _has_valid_share_context(request, event_id):
        await require_event_access(event_id, auth, lang, media="snapshot")

    if event_id.startswith("manual_"):
        from app.services.manual_observation_service import manual_observation_service

        # A chosen or generated photo is held in the cache as for any visit.
        if chosen := await media_cache.get_snapshot(event_id):
            return Response(content=chosen, media_type="image/jpeg", headers=SNAPSHOT_NO_STORE_HEADERS)
        manual_snapshot = await manual_observation_service.path_for_event(event_id, preview=True)
        if not manual_snapshot:
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.snapshot_not_found", lang))
        return FileResponse(manual_snapshot, media_type="image/jpeg", headers=SNAPSHOT_NO_STORE_HEADERS)

    # Check cache first
    retained_legacy_photo: bytes | None = None
    cached = await media_cache.get_snapshot(event_id)
    if cached:
        metadata = await media_cache.get_snapshot_metadata(event_id) or {}
        if metadata.get("manual_selection") or not _is_probably_thumbnail_sized_snapshot(
            cached, source=metadata.get("source")
        ):
            return Response(content=cached, media_type="image/jpeg", headers=SNAPSHOT_NO_STORE_HEADERS)
        # Keep the last retained image until a replacement is fetched.
        # Frigate may have already expired this historical event.
        retained_legacy_photo = cached

    # The cache is the live photograph; a favourite's archived copy stands in when the cache has
    # nothing, and outlives Frigate's own rotation (#178).
    from app.services.archive_service import archive_service

    archived = await archive_service.snapshot_path(event_id)
    if archived is not None:
        return FileResponse(archived, media_type="image/jpeg", headers=SNAPSHOT_NO_STORE_HEADERS)

    # Fetch from Frigate
    url = f"{settings.frigate.frigate_url}/api/events/{event_id}/snapshot.jpg"
    client = get_http_client()
    headers = frigate_client._get_headers()
    try:
        resp = await client.get(
            url,
            headers=headers,
            params={"crop": 1, "quality": 95},
        )
        if resp.status_code == 404:
            if retained_legacy_photo is not None:
                return Response(
                    content=retained_legacy_photo, media_type="image/jpeg", headers=SNAPSHOT_NO_STORE_HEADERS
                )
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.snapshot_not_found", lang))
        resp.raise_for_status()

        # Cache the response
        await media_cache.cache_snapshot(event_id, resp.content, source="frigate_snapshot_unverified")

        return Response(
            content=resp.content,
            media_type=resp.headers.get("content-type", "image/jpeg"),
            headers=SNAPSHOT_NO_STORE_HEADERS,
        )
    except httpx.TimeoutException:
        if retained_legacy_photo is not None:
            return Response(content=retained_legacy_photo, media_type="image/jpeg", headers=SNAPSHOT_NO_STORE_HEADERS)
        raise HTTPException(status_code=504, detail=i18n_service.translate("errors.proxy.frigate_timeout", lang))
    except httpx.HTTPStatusError as e:
        if retained_legacy_photo is not None:
            return Response(content=retained_legacy_photo, media_type="image/jpeg", headers=SNAPSHOT_NO_STORE_HEADERS)
        raise HTTPException(
            status_code=e.response.status_code,
            detail=i18n_service.translate("errors.proxy.frigate_error", lang, status_code=e.response.status_code),
        )
    except httpx.RequestError:
        if retained_legacy_photo is not None:
            return Response(content=retained_legacy_photo, media_type="image/jpeg", headers=SNAPSHOT_NO_STORE_HEADERS)
        raise HTTPException(
            status_code=502,
            detail=_frigate_unreachable_detail(lang, auth),
        )


@router.get("/frigate/camera/{camera}/latest.jpg", response_class=Response)
async def proxy_latest_camera_snapshot(
    request: Request,
    camera: str = Path(..., min_length=1, max_length=64),
    auth: AuthContext = Depends(require_owner),
):
    """Proxy latest snapshot for a camera from Frigate."""
    lang = get_user_language(request)

    if not validate_camera_name(camera):
        raise HTTPException(status_code=400, detail=i18n_service.translate("errors.proxy.invalid_event_id", lang))

    url = f"{settings.frigate.frigate_url}/api/{camera}/latest.jpg"
    client = get_http_client()
    headers = frigate_client._get_headers()
    try:
        resp = await client.get(url, headers=headers)
        resp.raise_for_status()
        return Response(
            content=resp.content,
            media_type=resp.headers.get("content-type", "image/jpeg"),
            headers=SNAPSHOT_NO_STORE_HEADERS,
        )
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail=i18n_service.translate("errors.proxy.frigate_timeout", lang))
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=e.response.status_code,
            detail=i18n_service.translate("errors.proxy.frigate_error", lang, status_code=e.response.status_code),
        )
    except httpx.RequestError:
        raise HTTPException(
            status_code=502,
            detail=_frigate_unreachable_detail(lang, auth),
        )


@router.get("/frigate/cameras/status", response_model=FrigateCameraStatusResponse)
async def get_frigate_camera_status(
    request: Request,
    response: Response,
    auth: AuthContext = Depends(require_owner),
):
    """Return lightweight per-camera health derived from Frigate's stats feed."""
    lang = get_user_language(request)
    try:
        resp = await frigate_client.get("api/stats", timeout=10.0)
        resp.raise_for_status()
        payload = resp.json()
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail=i18n_service.translate("errors.proxy.frigate_timeout", lang))
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=exc.response.status_code,
            detail=i18n_service.translate("errors.proxy.frigate_error", lang, status_code=exc.response.status_code),
        )
    except (httpx.RequestError, json.JSONDecodeError, ValueError, TypeError):
        raise HTTPException(
            status_code=502,
            detail=_frigate_unreachable_detail(lang, auth),
        )

    camera_items = [
        FrigateCameraStatusItem.model_validate(camera.model_dump()) for camera in parse_camera_stats(payload)
    ]

    response.headers.update(SNAPSHOT_NO_STORE_HEADERS)
    return FrigateCameraStatusResponse(
        cameras=camera_items,
        checked_at=datetime.now(timezone.utc).isoformat(),
    )


async def _resolve_garden_motion_clip_target(
    capture_id: str, auth: AuthContext, lang: str
) -> tuple[FilePath | None, tuple[str, int, int] | None]:
    """Resolve an owner-only Garden motion clip to either its kept file or a person-checked Frigate window."""
    if not auth.is_owner:
        raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang))

    from app.services.frigate_client import FrigateEventsFetchError
    from app.services.garden_media_cache import garden_media_cache

    kept = await garden_media_cache.capture_clip(capture_id)
    if kept is not None:
        return kept, None

    async with get_db() as db:
        capture = await GardenRepository(db).get(capture_id)
    if capture is None or capture.status in {"blocked", "dismissed"} or capture.motion_source is None:
        raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang))

    try:
        window = await garden_media_cache.resolve_motion_clip_window(capture)
    except (FrigateEventsFetchError, httpx.HTTPError, TimeoutError):
        raise HTTPException(status_code=502, detail=_frigate_unreachable_detail(lang, auth))
    if window is None:
        raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang))
    return None, (capture.motion_source.camera, window[0], window[1])


@router.head("/frigate/{event_id}/clip.mp4")
@guest_rate_limit()
async def check_clip_exists(
    request: Request,
    event_id: str = Path(..., min_length=1, max_length=64),
    auth: AuthContext = Depends(get_proxy_auth_context),
):
    """Check if a clip exists for an event by checking the event details."""
    lang = get_user_language(request)
    from app.services.garden_media_policy import capture_id_from_motion_clip_event
    from app.services.media_cache import media_cache

    if not validate_event_id(event_id):
        raise HTTPException(status_code=400, detail=i18n_service.translate("errors.proxy.invalid_event_id", lang))

    if motion_capture_id := capture_id_from_motion_clip_event(event_id):
        if not auth.is_owner:
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang))
        if not settings.frigate.clips_enabled:
            raise HTTPException(status_code=403, detail=i18n_service.translate("errors.clip_disabled", lang))
        kept, target = await _resolve_garden_motion_clip_target(motion_capture_id, auth, lang)
        if kept is not None:
            return Response(status_code=200)
        assert target is not None
        camera_name, start_ts, end_ts = target
        clip_url = frigate_client.get_camera_recording_clip_url(camera_name, start_ts, end_ts)
        resp = None
        try:
            _client, resp = await _probe_recording_clip_response(clip_url, frigate_client._get_headers(), timeout=10.0)
            if await _is_no_recordings_response(resp) or resp.status_code == 404:
                raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang))
            resp.raise_for_status()
            return Response(status_code=200)
        except HTTPException:
            raise
        except httpx.TimeoutException:
            raise HTTPException(status_code=504, detail=i18n_service.translate("errors.proxy.frigate_timeout", lang))
        except httpx.HTTPStatusError as e:
            raise HTTPException(
                status_code=e.response.status_code,
                detail=i18n_service.translate("errors.proxy.frigate_error", lang, status_code=e.response.status_code),
            )
        except httpx.RequestError:
            raise HTTPException(status_code=502, detail=_frigate_unreachable_detail(lang, auth))
        finally:
            if resp is not None:
                await resp.aclose()

    if not _has_valid_share_context(request, event_id):
        await require_event_access(event_id, auth, lang, media="clip")

    if event_id.startswith("manual_"):
        from app.services.manual_observation_service import manual_observation_service

        manual_media = await manual_observation_service.path_for_event(event_id, preview=False)
        if manual_media and manual_media.suffix.lower() in {".mp4", ".mov", ".webm"}:
            return Response(status_code=200)
        raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang))

    if not settings.frigate.clips_enabled:
        raise HTTPException(status_code=403, detail=i18n_service.translate("errors.clip_disabled", lang))

    from app.services.garden_media_cache import garden_media_cache

    garden_event, garden_clip = await garden_media_cache.event_clip(event_id)
    if garden_clip is not None:
        return Response(status_code=200)

    (
        recording_cached_path,
        recording_state,
        duration,
        _camera,
        _start,
        _end,
    ) = await _get_cached_recording_clip_details(event_id, lang, resolve_context=False)
    if recording_cached_path and recording_state:
        return Response(
            status_code=200,
            headers=_recording_clip_response_headers(
                recording_state,
                duration,
                include_variant=True,
            ),
        )
    if not garden_event and settings.media_cache.cache_clips and media_cache.get_clip_path(event_id):
        return Response(status_code=200)

    from app.services.archive_service import archive_service

    if await archive_service.video_path(event_id) is not None:
        return Response(status_code=200)

    # Frigate doesn't support HEAD for clips, so check event exists instead
    url = f"{settings.frigate.frigate_url}/api/events/{event_id}"
    client = get_http_client()
    headers = frigate_client._get_headers()
    try:
        resp = await client.get(url, headers=headers, timeout=10.0)
        if resp.status_code == 404:
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.event_not_found", lang))
        resp.raise_for_status()
        # Check if event has a clip
        event_data = resp.json()
        has_clip = event_data.get("has_clip", False)
        if not has_clip:
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_available", lang))
        return Response(status_code=200)
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail=i18n_service.translate("errors.proxy.frigate_timeout", lang))
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=e.response.status_code,
            detail=i18n_service.translate("errors.proxy.frigate_error", lang, status_code=e.response.status_code),
        )
    except httpx.RequestError:
        raise HTTPException(
            status_code=502,
            detail=_frigate_unreachable_detail(lang, auth),
        )


# Cache for HEAD responses to avoid repeated Frigate checks
_head_response_cache: dict[str, tuple[float, int]] = {}
HEAD_CACHE_TTL = 300  # 5 minutes


@router.head("/frigate/{event_id}/recording-clip.mp4")
@guest_rate_limit()
async def check_recording_clip_exists(
    request: Request,
    event_id: str = Path(..., min_length=1, max_length=64),
    auth: AuthContext = Depends(get_proxy_auth_context),
):
    lang = get_user_language(request)

    if not settings.frigate.clips_enabled or not settings.frigate.recording_clip_enabled:
        raise HTTPException(status_code=403, detail=i18n_service.translate("errors.clip_disabled", lang))

    if not validate_event_id(event_id):
        raise HTTPException(status_code=400, detail=i18n_service.translate("errors.proxy.invalid_event_id", lang))

    from app.services.garden_media_policy import capture_id_from_motion_clip_event

    if capture_id_from_motion_clip_event(event_id) is not None:
        raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang))

    if not _has_valid_share_context(request, event_id):
        await require_event_access(event_id, auth, lang, media="clip")

    from app.services.archive_service import archive_service

    if await archive_service.recording_path(event_id) is not None:
        return Response(status_code=200, headers=_recording_clip_response_headers("complete", None))

    import time

    now = time.time()
    if event_id in _head_response_cache:
        cached_time, cached_status = _head_response_cache[event_id]
        if now - cached_time < HEAD_CACHE_TTL:
            return Response(status_code=cached_status)

    cached_path, state, duration, camera_name, start_ts, end_ts = await _get_cached_recording_clip_details(
        event_id,
        lang,
    )
    if cached_path and state:
        return Response(
            status_code=200,
            headers=_recording_clip_response_headers(state, duration),
        )

    clip_url = frigate_client.get_camera_recording_clip_url(camera_name, start_ts, end_ts)
    headers = frigate_client._get_headers()

    try:
        _client, resp = await _probe_recording_clip_response(clip_url, headers, timeout=10.0)
        if await _is_no_recordings_response(resp):
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang))
        if resp.status_code == 404:
            _head_response_cache[event_id] = (now, 404)
            raise HTTPException(
                status_code=404,
                detail=i18n_service.translate("errors.proxy.clip_not_found", lang),
            )
        resp.raise_for_status()
        _head_response_cache[event_id] = (now, 200)
        return Response(status_code=200, headers={"X-YAWAMF-Recording-Clip-Ready": "available"})
    except HTTPException:
        raise
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail=i18n_service.translate("errors.proxy.frigate_timeout", lang))
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=e.response.status_code,
            detail=i18n_service.translate("errors.proxy.frigate_error", lang, status_code=e.response.status_code),
        )
    except httpx.RequestError:
        raise HTTPException(
            status_code=502,
            detail=_frigate_unreachable_detail(lang, auth),
        )
    finally:
        if "resp" in locals():
            await resp.aclose()


@router.post("/frigate/{event_id}/recording-clip/fetch", response_model=RecordingClipFetchResponse)
@guest_rate_limit()
async def fetch_recording_clip(
    request: Request,
    event_id: str = Path(..., min_length=1, max_length=64),
    auth: AuthContext = Depends(get_proxy_auth_context),
):
    lang = get_user_language(request)

    if not settings.frigate.clips_enabled or not settings.frigate.recording_clip_enabled:
        raise HTTPException(status_code=403, detail=i18n_service.translate("errors.clip_disabled", lang))

    if not validate_event_id(event_id):
        raise HTTPException(status_code=400, detail=i18n_service.translate("errors.proxy.invalid_event_id", lang))

    from app.services.garden_media_policy import capture_id_from_motion_clip_event

    if capture_id_from_motion_clip_event(event_id) is not None:
        raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang))

    if not _has_valid_share_context(request, event_id):
        await require_event_access(event_id, auth, lang, media="clip")

    from app.services.media_cache import media_cache

    recording_state = await _fetch_recording_clip_ready(event_id, lang, auth)
    return RecordingClipFetchResponse(
        event_id=event_id,
        status="ready" if recording_state == "complete" else "partial",
        clip_variant="recording",
        recording_state=recording_state,
        cached=media_cache.available,
    )


@router.get("/frigate/{event_id}/hls/{asset}", response_class=Response)
@hls_rate_limit()
async def proxy_event_hls(
    request: Request,
    event_id: str = Path(..., min_length=1, max_length=64),
    asset: str = Path(..., min_length=1, max_length=64),
    auth: AuthContext = Depends(get_proxy_auth_context),
):
    """Proxy Frigate's event HLS playlists and fragmented MP4 assets."""
    lang = get_user_language(request)
    if not settings.frigate.clips_enabled:
        raise HTTPException(status_code=403, detail=i18n_service.translate("errors.clip_disabled", lang))
    if not validate_event_id(event_id):
        raise HTTPException(status_code=400, detail=i18n_service.translate("errors.proxy.invalid_event_id", lang))
    from app.services.garden_media_policy import capture_id_from_motion_clip_event

    if capture_id_from_motion_clip_event(event_id) is not None:
        raise HTTPException(status_code=404, detail="Motion clips are served through MP4 playback")
    if not is_hls_asset(asset):
        raise HTTPException(status_code=400, detail="Invalid HLS asset")
    if not _has_valid_share_context(request, event_id):
        await require_event_access(event_id, auth, lang, media="clip")

    from app.services.archive_service import archive_service

    if await archive_service.video_path(event_id) is not None:
        raise HTTPException(status_code=404, detail="Archived video is available through MP4 playback")

    upstream_url = f"{settings.frigate.frigate_url}/vod/event/{event_id}/{asset}"
    return await _proxy_hls_asset(request, upstream_url, asset, lang, auth)


@router.get("/frigate/{event_id}/recording-hls/{asset}", response_class=Response)
@hls_rate_limit()
async def proxy_recording_hls(
    request: Request,
    event_id: str = Path(..., min_length=1, max_length=64),
    asset: str = Path(..., min_length=1, max_length=64),
    auth: AuthContext = Depends(get_proxy_auth_context),
):
    """Proxy HLS for the same continuous-recording window as a full-visit clip."""
    lang = get_user_language(request)
    if not settings.frigate.clips_enabled or not settings.frigate.recording_clip_enabled:
        raise HTTPException(status_code=403, detail=i18n_service.translate("errors.clip_disabled", lang))
    if not validate_event_id(event_id):
        raise HTTPException(status_code=400, detail=i18n_service.translate("errors.proxy.invalid_event_id", lang))
    from app.services.garden_media_policy import capture_id_from_motion_clip_event

    if capture_id_from_motion_clip_event(event_id) is not None:
        raise HTTPException(status_code=404, detail="Motion clips are served through MP4 playback")
    if not is_hls_asset(asset):
        raise HTTPException(status_code=400, detail="Invalid HLS asset")
    if not _has_valid_share_context(request, event_id):
        await require_event_access(event_id, auth, lang, media="clip")

    from app.services.archive_service import archive_service

    if await archive_service.recording_path(event_id) is not None:
        raise HTTPException(status_code=404, detail="Archived video is available through MP4 playback")

    camera_name, start_ts, end_ts = await _get_recording_clip_context(event_id, lang)
    if not validate_camera_name(camera_name):
        raise HTTPException(status_code=400, detail="Invalid Frigate camera name")
    upstream_url = f"{settings.frigate.frigate_url}/vod/{camera_name}/start/{start_ts}/end/{end_ts}/{asset}"
    return await _proxy_hls_asset(request, upstream_url, asset, lang, auth)


@router.get("/frigate/{event_id}/clip.mp4", response_class=StreamingResponse)
@guest_rate_limit()
async def proxy_clip(
    request: Request,
    event_id: str = Path(..., min_length=1, max_length=64),
    auth: AuthContext = Depends(get_proxy_auth_context),
):
    """Proxy video clip from Frigate with Range support and streaming."""
    from app.services.media_cache import media_cache

    lang = get_user_language(request)
    download_requested = request.query_params.get("download") == "1"
    request_started = perf_counter()
    log = structlog.get_logger()

    if not validate_event_id(event_id):
        raise HTTPException(status_code=400, detail=i18n_service.translate("errors.proxy.invalid_event_id", lang))

    if not _has_valid_share_context(request, event_id):
        await require_event_access(event_id, auth, lang, media="clip")

    if event_id.startswith("manual_"):
        from app.services.manual_observation_service import manual_observation_service

        manual_media = await manual_observation_service.path_for_event(event_id, preview=False)
        if not manual_media or manual_media.suffix.lower() not in {".mp4", ".mov", ".webm"}:
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang))
        media_type = {".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}.get(
            manual_media.suffix.lower(), "application/octet-stream"
        )
        return FileResponse(
            manual_media,
            media_type=media_type,
            filename=f"{event_id}{manual_media.suffix.lower()}",
            headers={
                "Content-Disposition": f"{'attachment' if download_requested else 'inline'}; filename={event_id}{manual_media.suffix.lower()}"
            },
        )

    if not settings.frigate.clips_enabled:
        raise HTTPException(status_code=403, detail=i18n_service.translate("errors.clip_disabled", lang))

    from app.services.garden_media_policy import capture_id_from_motion_clip_event

    if motion_capture_id := capture_id_from_motion_clip_event(event_id):
        if not auth.is_owner:
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang))
        kept, target = await _resolve_garden_motion_clip_target(motion_capture_id, auth, lang)
        if kept is not None:
            log.info("proxy_clip_garden_motion_kept_hit", capture_id=motion_capture_id, download=download_requested)
            return FileResponse(
                path=kept,
                media_type="video/mp4",
                filename=f"{event_id}.mp4",
                headers={
                    "Cache-Control": "private, no-store",
                    "Content-Disposition": f"{'attachment' if download_requested else 'inline'}; filename={event_id}.mp4",
                },
            )
        assert target is not None
        camera_name, start_ts, end_ts = target
        clip_url = frigate_client.get_camera_recording_clip_url(camera_name, start_ts, end_ts)
        headers = frigate_client._get_headers()
        if range_header := request.headers.get("range"):
            headers["Range"] = range_header
        client = httpx.AsyncClient(timeout=120.0)
        try:
            req = client.build_request("GET", clip_url, headers=headers)
            r = await client.send(req, stream=True)
        except httpx.TimeoutException:
            await client.aclose()
            raise HTTPException(status_code=504, detail=i18n_service.translate("errors.proxy.frigate_timeout", lang))
        except httpx.RequestError:
            await client.aclose()
            raise HTTPException(status_code=502, detail=_frigate_unreachable_detail(lang, auth))
        if await _is_no_recordings_response(r) or r.status_code == 404:
            await r.aclose()
            await client.aclose()
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang))
        if r.status_code >= 400:
            status_code = r.status_code
            await r.aclose()
            await client.aclose()
            raise HTTPException(
                status_code=status_code,
                detail=i18n_service.translate("errors.proxy.frigate_error", lang, status_code=status_code),
            )
        response_headers = {
            "Cache-Control": "private, no-store",
            "Content-Disposition": f"{'attachment' if download_requested else 'inline'}; filename={event_id}.mp4",
            "Accept-Ranges": "bytes",
        }
        if "content-length" in r.headers:
            response_headers["Content-Length"] = r.headers["content-length"]
        if "content-range" in r.headers:
            response_headers["Content-Range"] = r.headers["content-range"]

        async def _stream_motion_clip():
            try:
                async for chunk in r.aiter_bytes(chunk_size=65536):
                    yield chunk
            finally:
                await r.aclose()
                await client.aclose()

        return StreamingResponse(
            _stream_motion_clip(),
            status_code=r.status_code,
            media_type="video/mp4",
            headers=response_headers,
        )

    if download_requested and (not auth.is_owner) and (not settings.public_access.allow_clip_downloads):
        raise HTTPException(status_code=403, detail=i18n_service.translate("errors.proxy.download_forbidden", lang))

    # A confirmed Garden animal's kept clip outlasts Frigate's retention. Any other Garden
    # event is streamed without entering the bird cache: unreviewed media is never kept.
    from app.services.garden_media_cache import garden_media_cache

    garden_event, garden_clip = await garden_media_cache.event_clip(event_id)
    if garden_clip is not None:
        log.info("proxy_clip_garden_kept_hit", event_id=event_id, download=download_requested)
        return FileResponse(
            path=garden_clip,
            media_type="video/mp4",
            filename=f"{event_id}.mp4",
            headers={
                "Content-Disposition": f"{'attachment' if download_requested else 'inline'}; filename={event_id}.mp4"
            },
        )

    # Check cache first
    (
        recording_cached_path,
        recording_state,
        duration,
        _camera,
        _start,
        _end,
    ) = await _get_cached_recording_clip_details(event_id, lang, resolve_context=False)
    if recording_cached_path and recording_state:
        log.info(
            "proxy_clip_recording_cache_hit",
            event_id=event_id,
            recording_state=recording_state,
            recording_duration_seconds=round(duration, 2) if duration is not None else None,
            download=download_requested,
            duration_ms=round((perf_counter() - request_started) * 1000, 2),
        )
        response_headers = _recording_clip_response_headers(
            recording_state,
            duration,
            include_variant=True,
        )
        response_headers["Content-Disposition"] = (
            f"{'attachment' if download_requested else 'inline'}; filename={event_id}.mp4"
        )
        return FileResponse(
            path=recording_cached_path,
            media_type="video/mp4",
            filename=f"{event_id}.mp4",
            headers=response_headers,
        )
    if settings.media_cache.cache_clips and not garden_event:
        cached_path = media_cache.get_clip_path(event_id)
        if cached_path:
            log.info(
                "proxy_clip_cache_hit",
                event_id=event_id,
                download=download_requested,
                duration_ms=round((perf_counter() - request_started) * 1000, 2),
            )
            # Serve from cache - FileResponse handles Range requests automatically
            return FileResponse(
                path=cached_path,
                media_type="video/mp4",
                filename=f"{event_id}.mp4",
                headers={
                    "Content-Disposition": f"{'attachment' if download_requested else 'inline'}; filename={event_id}.mp4"
                },
            )

    from app.services.archive_service import archive_service

    archived_clip = await archive_service.video_path(event_id)
    if archived_clip is not None:
        return FileResponse(
            archived_clip,
            media_type="video/mp4",
            filename=f"{event_id}.mp4",
            headers={
                "Content-Disposition": f"{'attachment' if download_requested else 'inline'}; filename={event_id}.mp4"
            },
        )

    # Verify clip exists in Frigate before attempting download
    try:
        event_data = await frigate_client.get_event(event_id)
        if not event_data:
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.event_not_found", lang))
        if not event_data.get("has_clip", False):
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_available", lang))
    except Exception as e:
        if isinstance(e, HTTPException):
            raise e
        # If checking fails, proceed cautiously (maybe Frigate API is weird) but log it
        # Or better, just fail here to prevent empty downloads
        pass

    clip_url = f"{settings.frigate.frigate_url}/api/events/{event_id}/clip.mp4"
    headers = frigate_client._get_headers()

    # Forward Range header if present (only when not caching)
    range_header = request.headers.get("range")
    should_cache = settings.media_cache.cache_clips and media_cache.available and not garden_event
    log.debug(
        "proxy_clip_start",
        event_id=event_id,
        download=download_requested,
        has_range=bool(range_header),
        should_cache=should_cache,
    )

    if range_header and not should_cache:
        headers["Range"] = range_header

    # We need to maintain the client context for the duration of the streaming response
    client = httpx.AsyncClient(timeout=120.0)
    req = client.build_request("GET", clip_url, headers=headers)

    # Manually handle the request to inspect status before streaming
    r = await client.send(req, stream=True)

    if r.status_code == 404:
        await r.aclose()
        await client.aclose()
        raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang))

    # If caching is enabled, download and cache the clip first (blocking operation)
    if should_cache:
        try:
            cached_path = await media_cache.cache_clip_streaming(event_id, r.aiter_bytes())
            await r.aclose()
            await client.aclose()

            if cached_path:
                log.info(
                    "proxy_clip_cached_from_frigate",
                    event_id=event_id,
                    download=download_requested,
                    duration_ms=round((perf_counter() - request_started) * 1000, 2),
                )
                return FileResponse(
                    path=cached_path,
                    media_type="video/mp4",
                    filename=f"{event_id}.mp4",
                    headers={
                        "Content-Disposition": f"{'attachment' if download_requested else 'inline'}; filename={event_id}.mp4"
                    },
                )

            # If caching returned None, it means the file was empty (0 bytes) or failed.
            # Do NOT fallback to streaming the broken content.
            raise HTTPException(status_code=502, detail=i18n_service.translate("errors.proxy.empty_clip", lang))

        except HTTPException:
            raise
        except Exception:
            # Ensure cleanup if something goes wrong during caching attempt
            await r.aclose()
            await client.aclose()
            # If it was a generic exception (not our empty file check), we might try direct streaming
            # but usually it's safer to fail.
            raise HTTPException(status_code=502, detail=i18n_service.translate("errors.proxy.media_fetch_failed", lang))

    # Stream directly from Frigate
    response_headers = {
        "Content-Disposition": f"{'attachment' if download_requested else 'inline'}; filename={event_id}.mp4",
    }

    # If we are here, we are proxying directly.
    # Check if we got valid content length from Frigate to ensure it's not empty
    content_len = r.headers.get("content-length")
    if content_len and int(content_len) == 0:
        await r.aclose()
        await client.aclose()
        raise HTTPException(status_code=502, detail=i18n_service.translate("errors.proxy.empty_clip", lang))

    if "content-length" in r.headers:
        response_headers["Content-Length"] = r.headers["content-length"]
    if "content-range" in r.headers:
        response_headers["Content-Range"] = r.headers["content-range"]
    if "accept-ranges" in r.headers:
        response_headers["Accept-Ranges"] = r.headers["accept-ranges"]
    if "content-type" in r.headers:
        response_headers["Content-Type"] = r.headers["content-type"]
    else:
        response_headers["Content-Type"] = "video/mp4"

    log.info(
        "proxy_clip_streaming_from_frigate",
        event_id=event_id,
        download=download_requested,
        status_code=r.status_code,
        has_range=bool(range_header),
        content_length=r.headers.get("content-length"),
        duration_ms=round((perf_counter() - request_started) * 1000, 2),
    )

    async def cleanup():
        await r.aclose()
        await client.aclose()

    return StreamingResponse(
        r.aiter_bytes(), status_code=r.status_code, headers=response_headers, background=BackgroundTask(cleanup)
    )


@router.get("/frigate/{event_id}/recording-clip.mp4", response_class=StreamingResponse)
@guest_rate_limit()
async def proxy_recording_clip(
    request: Request,
    event_id: str = Path(..., min_length=1, max_length=64),
    auth: AuthContext = Depends(get_proxy_auth_context),
):
    """Proxy a full-visit clip from Frigate camera recordings."""
    from app.services.media_cache import media_cache

    lang = get_user_language(request)
    download_requested = request.query_params.get("download") == "1"
    request_started = perf_counter()
    log = structlog.get_logger()

    if not settings.frigate.clips_enabled or not settings.frigate.recording_clip_enabled:
        raise HTTPException(status_code=403, detail=i18n_service.translate("errors.clip_disabled", lang))

    if not validate_event_id(event_id):
        raise HTTPException(status_code=400, detail=i18n_service.translate("errors.proxy.invalid_event_id", lang))

    from app.services.garden_media_policy import capture_id_from_motion_clip_event

    if capture_id_from_motion_clip_event(event_id) is not None:
        raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang))

    if not _has_valid_share_context(request, event_id):
        await require_event_access(event_id, auth, lang, media="clip")

    if download_requested and (not auth.is_owner) and (not settings.public_access.allow_clip_downloads):
        raise HTTPException(status_code=403, detail=i18n_service.translate("errors.proxy.download_forbidden", lang))

    from app.services.archive_service import archive_service

    archived_recording = await archive_service.recording_path(event_id)
    if archived_recording is not None:
        return FileResponse(
            archived_recording,
            media_type="video/mp4",
            filename=f"{event_id}_recording.mp4",
            headers={
                **_recording_clip_response_headers("complete", None),
                "Content-Disposition": f"{'attachment' if download_requested else 'inline'}; filename={event_id}_recording.mp4",
            },
        )

    cached_path, state, duration, camera_name, start_ts, end_ts = await _get_cached_recording_clip_details(
        event_id,
        lang,
    )
    if cached_path and state:
        log.info(
            "proxy_recording_clip_cache_hit",
            event_id=event_id,
            recording_state=state,
            recording_duration_seconds=round(duration, 2) if duration is not None else None,
            download=download_requested,
            duration_ms=round((perf_counter() - request_started) * 1000, 2),
        )
        response_headers = _recording_clip_response_headers(state, duration)
        response_headers["Content-Disposition"] = (
            f"{'attachment' if download_requested else 'inline'}; filename={event_id}_recording.mp4"
        )
        return FileResponse(
            path=cached_path,
            media_type="video/mp4",
            filename=f"{event_id}_recording.mp4",
            headers=response_headers,
        )

    clip_url = frigate_client.get_camera_recording_clip_url(camera_name, start_ts, end_ts)
    headers = frigate_client._get_headers()

    range_header = request.headers.get("range")

    should_cache = media_cache.available
    log.debug(
        "proxy_recording_clip_start",
        event_id=event_id,
        camera_name=camera_name,
        download=download_requested,
        has_range=bool(range_header),
        should_cache=should_cache,
    )

    if range_header and not should_cache:
        headers["Range"] = range_header

    client = httpx.AsyncClient(timeout=120.0)
    req = client.build_request("GET", clip_url, headers=headers)
    r = await client.send(req, stream=True)

    if await _is_no_recordings_response(r) or r.status_code == 404:
        await r.aclose()
        await client.aclose()
        raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang))

    if should_cache:
        try:
            cached_path = await media_cache.cache_recording_clip_streaming(event_id, r.aiter_bytes())
            await r.aclose()
            await client.aclose()

            if cached_path:
                log.info(
                    "proxy_recording_clip_cached_from_frigate",
                    event_id=event_id,
                    camera_name=camera_name,
                    download=download_requested,
                    duration_ms=round((perf_counter() - request_started) * 1000, 2),
                )
                return FileResponse(
                    path=cached_path,
                    media_type="video/mp4",
                    filename=f"{event_id}_recording.mp4",
                    headers={
                        "Content-Disposition": f"{'attachment' if download_requested else 'inline'}; filename={event_id}_recording.mp4"
                    },
                )

            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_found", lang))
        except HTTPException:
            raise
        except Exception:
            await r.aclose()
            await client.aclose()
            raise HTTPException(status_code=502, detail=i18n_service.translate("errors.proxy.media_fetch_failed", lang))

    response_headers = {
        "Content-Disposition": f"{'attachment' if download_requested else 'inline'}; filename={event_id}_recording.mp4",
    }

    content_len = r.headers.get("content-length")
    if content_len and int(content_len) == 0:
        await r.aclose()
        await client.aclose()
        raise HTTPException(status_code=502, detail=i18n_service.translate("errors.proxy.empty_clip", lang))

    if "content-length" in r.headers:
        response_headers["Content-Length"] = r.headers["content-length"]
    if "content-range" in r.headers:
        response_headers["Content-Range"] = r.headers["content-range"]
    if "accept-ranges" in r.headers:
        response_headers["Accept-Ranges"] = r.headers["accept-ranges"]
    response_headers["Content-Type"] = r.headers.get("content-type", "video/mp4")

    log.info(
        "proxy_recording_clip_streaming_from_frigate",
        event_id=event_id,
        camera_name=camera_name,
        download=download_requested,
        status_code=r.status_code,
        has_range=bool(range_header),
        content_length=r.headers.get("content-length"),
        duration_ms=round((perf_counter() - request_started) * 1000, 2),
    )

    async def cleanup():
        await r.aclose()
        await client.aclose()

    return StreamingResponse(
        r.aiter_bytes(), status_code=r.status_code, headers=response_headers, background=BackgroundTask(cleanup)
    )


@router.get("/frigate/{event_id}/clip-thumbnails.vtt", response_class=Response)
@guest_rate_limit()
async def proxy_clip_thumbnails_vtt(
    request: Request,
    event_id: str = Path(..., min_length=1, max_length=64),
    auth: AuthContext = Depends(get_proxy_auth_context),
):
    """Return WebVTT timeline preview metadata for a clip."""
    from app.services.media_cache import media_cache

    lang = get_user_language(request)
    endpoint_name = "vtt"
    request_started = perf_counter()
    log = structlog.get_logger()

    if not settings.frigate.clips_enabled:
        VIDEO_PREVIEW_REQUESTS.labels(endpoint=endpoint_name, outcome="http_403").inc()
        raise HTTPException(status_code=403, detail=i18n_service.translate("errors.clip_disabled", lang))

    if not validate_event_id(event_id):
        VIDEO_PREVIEW_REQUESTS.labels(endpoint=endpoint_name, outcome="http_400").inc()
        raise HTTPException(status_code=400, detail=i18n_service.translate("errors.proxy.invalid_event_id", lang))

    if not _has_valid_share_context(request, event_id):
        await require_event_access(event_id, auth, lang, media="clip")

    try:
        event_data = await frigate_client.get_event(event_id)
        if not event_data:
            VIDEO_PREVIEW_REQUESTS.labels(endpoint=endpoint_name, outcome="http_404").inc()
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.event_not_found", lang))
        if not event_data.get("has_clip", False):
            VIDEO_PREVIEW_REQUESTS.labels(endpoint=endpoint_name, outcome="http_404").inc()
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.clip_not_available", lang))
    except HTTPException:
        raise
    except Exception:
        VIDEO_PREVIEW_REQUESTS.labels(endpoint=endpoint_name, outcome="http_502").inc()
        raise HTTPException(status_code=502, detail=i18n_service.translate("errors.proxy.media_fetch_failed", lang))

    try:
        generation_outcome = await _ensure_preview_assets(event_id, lang, auth)
    except HTTPException as exc:
        VIDEO_PREVIEW_REQUESTS.labels(endpoint=endpoint_name, outcome=f"http_{exc.status_code}").inc()
        raise
    manifest_json = await media_cache.get_preview_manifest(event_id)
    if not manifest_json:
        VIDEO_PREVIEW_REQUESTS.labels(endpoint=endpoint_name, outcome="http_404").inc()
        raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.preview_not_found", lang))

    try:
        manifest = json.loads(manifest_json)
        cues = manifest.get("cues", [])
    except Exception:
        VIDEO_PREVIEW_REQUESTS.labels(endpoint=endpoint_name, outcome="http_500").inc()
        raise HTTPException(
            status_code=500, detail=i18n_service.translate("errors.proxy.preview_generation_failed", lang)
        )

    sprite_url = _build_sprite_url(request, event_id)
    lines = ["WEBVTT", ""]
    for cue in cues:
        start = _format_vtt_timestamp(float(cue["start"]))
        end = _format_vtt_timestamp(float(cue["end"]))
        x = int(cue["x"])
        y = int(cue["y"])
        w = int(cue["w"])
        h = int(cue["h"])
        lines.append(f"{start} --> {end}")
        lines.append(f"{sprite_url}#xywh={x},{y},{w},{h}")
        lines.append("")

    VIDEO_PREVIEW_REQUESTS.labels(endpoint=endpoint_name, outcome=f"ok_{generation_outcome}").inc()
    log.info(
        "proxy_clip_thumbnails_vtt_served",
        event_id=event_id,
        generation_outcome=generation_outcome,
        cue_count=len(cues),
        duration_ms=round((perf_counter() - request_started) * 1000, 2),
    )
    return Response(
        content="\n".join(lines),
        media_type="text/vtt; charset=utf-8",
        headers={"Cache-Control": "private, max-age=300"},
    )


@router.get("/frigate/{event_id}/clip-thumbnails.jpg", response_class=Response)
@guest_rate_limit()
async def proxy_clip_thumbnails_sprite(
    request: Request,
    event_id: str = Path(..., min_length=1, max_length=64),
    auth: AuthContext = Depends(get_proxy_auth_context),
):
    """Return generated sprite image for clip timeline previews."""
    from app.services.media_cache import media_cache

    lang = get_user_language(request)
    endpoint_name = "sprite"
    request_started = perf_counter()
    log = structlog.get_logger()

    if not settings.frigate.clips_enabled:
        VIDEO_PREVIEW_REQUESTS.labels(endpoint=endpoint_name, outcome="http_403").inc()
        raise HTTPException(status_code=403, detail=i18n_service.translate("errors.clip_disabled", lang))

    if not validate_event_id(event_id):
        VIDEO_PREVIEW_REQUESTS.labels(endpoint=endpoint_name, outcome="http_400").inc()
        raise HTTPException(status_code=400, detail=i18n_service.translate("errors.proxy.invalid_event_id", lang))

    if not _has_valid_share_context(request, event_id):
        await require_event_access(event_id, auth, lang, media="clip")
    try:
        generation_outcome = await _ensure_preview_assets(event_id, lang, auth)
    except HTTPException as exc:
        VIDEO_PREVIEW_REQUESTS.labels(endpoint=endpoint_name, outcome=f"http_{exc.status_code}").inc()
        raise

    sprite_path = media_cache.get_preview_sprite_path(event_id)
    if not sprite_path:
        VIDEO_PREVIEW_REQUESTS.labels(endpoint=endpoint_name, outcome="http_404").inc()
        raise HTTPException(status_code=404, detail=i18n_service.translate("errors.proxy.preview_not_found", lang))

    VIDEO_PREVIEW_REQUESTS.labels(endpoint=endpoint_name, outcome=f"ok_{generation_outcome}").inc()
    log.info(
        "proxy_clip_thumbnails_sprite_served",
        event_id=event_id,
        generation_outcome=generation_outcome,
        duration_ms=round((perf_counter() - request_started) * 1000, 2),
    )
    return FileResponse(
        path=sprite_path,
        media_type="image/jpeg",
        filename=f"{event_id}-thumbnails.jpg",
        headers={"Cache-Control": "private, max-age=300"},
    )


@router.get("/frigate/{event_id}/thumbnail.jpg", response_class=Response)
@guest_rate_limit()
async def proxy_thumb(
    request: Request,
    event_id: str = Path(..., min_length=1, max_length=64),
    auth: AuthContext = Depends(get_proxy_auth_context),
):
    from app.services.media_cache import media_cache

    log = structlog.get_logger()

    lang = get_user_language(request)

    if not validate_event_id(event_id):
        raise HTTPException(status_code=400, detail=i18n_service.translate("errors.proxy.invalid_event_id", lang))

    if not _has_valid_share_context(request, event_id):
        await require_event_access(event_id, auth, lang, media="snapshot")

    if event_id.startswith("manual_"):
        from app.services.manual_observation_service import manual_observation_service

        if chosen := await media_cache.get_snapshot(event_id):
            return Response(content=chosen, media_type="image/jpeg", headers=SNAPSHOT_NO_STORE_HEADERS)
        manual_thumbnail = await manual_observation_service.path_for_event(event_id, preview=True)
        if not manual_thumbnail:
            raise HTTPException(
                status_code=404, detail=i18n_service.translate("errors.proxy.thumbnail_not_found", lang)
            )
        return FileResponse(manual_thumbnail, media_type="image/jpeg", headers=SNAPSHOT_NO_STORE_HEADERS)

    cached = await media_cache.get_thumbnail(event_id)
    snapshot_cached = await media_cache.get_snapshot(event_id)
    thumbnail_metadata = await media_cache.get_thumbnail_metadata(event_id)
    if snapshot_cached:
        if (
            cached
            and _cached_thumbnail_allowed_for_current_snapshot(thumbnail_metadata, has_snapshot=True)
            and (
                thumbnail_metadata.get("source") == "snapshot_derived"
                or not _is_probably_thumbnail_sized_snapshot(cached)
            )
        ):
            return Response(content=cached, media_type="image/jpeg", headers=SNAPSHOT_NO_STORE_HEADERS)
        try:
            derived = await asyncio.to_thread(_build_display_thumbnail_from_snapshot, snapshot_cached)
            await media_cache.cache_thumbnail(event_id, derived, source="snapshot_derived")
            return Response(content=derived, media_type="image/jpeg", headers=SNAPSHOT_NO_STORE_HEADERS)
        except Exception:
            # Fall back to any cached thumbnail or Frigate thumbnail fetch below.
            if cached and _cached_thumbnail_allowed_for_current_snapshot(thumbnail_metadata, has_snapshot=True):
                return Response(content=cached, media_type="image/jpeg", headers=SNAPSHOT_NO_STORE_HEADERS)
    elif (
        cached
        and not _is_probably_thumbnail_sized_snapshot(cached)
        and _cached_thumbnail_allowed_for_current_snapshot(thumbnail_metadata, has_snapshot=False)
    ):
        return Response(content=cached, media_type="image/jpeg", headers=SNAPSHOT_NO_STORE_HEADERS)

    from app.services.archive_service import archive_service

    archived = await archive_service.snapshot_path(event_id)
    if archived is not None:
        try:
            contents = await asyncio.to_thread(archived.read_bytes)
            derived = await asyncio.to_thread(_build_display_thumbnail_from_snapshot, contents)
            return Response(content=derived, media_type="image/jpeg", headers=SNAPSHOT_NO_STORE_HEADERS)
        except (OSError, ValueError):
            log.warning("Archived card photograph unavailable", event_id=event_id)

    # Snapshot caching controls persistence, not the quality of photographs on cards.
    snapshot, _error = await frigate_client.get_snapshot_with_error(event_id, crop=True, quality=95, timeout=10.0)
    if snapshot:
        try:
            derived = await asyncio.to_thread(_build_display_thumbnail_from_snapshot, snapshot)
            await media_cache.cache_snapshot(event_id, snapshot, source="frigate_snapshot_unverified")
            await media_cache.cache_thumbnail(event_id, derived, source="snapshot_derived")
            return Response(content=derived, media_type="image/jpeg", headers=SNAPSHOT_NO_STORE_HEADERS)
        except (OSError, ValueError):
            log.debug("Card snapshot could not be decoded", event_id=event_id)

    url = f"{settings.frigate.frigate_url}/api/events/{event_id}/thumbnail.jpg"
    client = get_http_client()
    headers = frigate_client._get_headers()
    try:
        resp = await client.get(url, headers=headers)
        if resp.status_code == 404:
            raise HTTPException(
                status_code=404, detail=i18n_service.translate("errors.proxy.thumbnail_not_found", lang)
            )
        resp.raise_for_status()

        # Cache the response using a dedicated thumbnail key.
        await media_cache.cache_thumbnail(event_id, resp.content, source="frigate_thumbnail")

        return Response(
            content=resp.content,
            media_type=resp.headers.get("content-type", "image/jpeg"),
            headers=SNAPSHOT_NO_STORE_HEADERS,
        )
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail=i18n_service.translate("errors.proxy.frigate_timeout", lang))
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=e.response.status_code,
            detail=i18n_service.translate("errors.proxy.frigate_error", lang, status_code=e.response.status_code),
        )
    except httpx.RequestError:
        raise HTTPException(
            status_code=502,
            detail=_frigate_unreachable_detail(lang, auth),
        )
