import asyncio
import json
import os
import time
import unicodedata
from collections.abc import AsyncIterator, Callable, Collection
from contextlib import suppress
from contextvars import ContextVar
from dataclasses import dataclass
from fastapi import APIRouter, Body, HTTPException, Query, Request, Response, Depends
from fastapi.responses import StreamingResponse
from typing import List, Optional, Literal
from datetime import datetime, date, timedelta, timezone, tzinfo
from pydantic import BaseModel, Field
import structlog
from PIL import Image

from app.utils.diagnostic_redaction import safe_error_message
from app.database import get_db, interrupt_if_cancelled
from app.models import DetectionListItemResponse, DetectionResponse
from app.repositories.detection_repository import DetectionRepository, Detection as StoredDetection
from app.repositories.detection_repository import REVIEW_QUEUE_MAX_NEW_SPECIES_DAYS
from app.repositories.explorer_facet_repository import ExplorerFacetRepository, FacetCount, OptionFilter
from app.repositories.visit_repository import VisitRepository
from app.config import settings
from app.services.detection_service import OwnerRequestIdentity
from app.services.classifier_service import get_classifier
from app.services.frigate_client import frigate_client
from app.services.frigate_event_absence import frigate_event_absence
from app.services.frigate_event_check import EventAvailability, classify_event_check
from app.services.frigate_event_availability import DEFAULT_CONCURRENCY, frigate_event_availability
from app.services.auto_video_classifier_service import auto_video_classifier
from app.services.media_cache import media_cache
from app.services.archive_service import archive_service, retry_due_at
from app.services.broadcaster import broadcaster
from app.services import detection_presenter
from app.services.owner_species_names import load_manual_common_name_overrides
from app.services.detection_presenter import (
    LOCALIZED_NAME_CONCURRENCY,
    PresentationScope,
    detection_model_provenance,
    present_detections,
    present_names,
    resolve_local_localized_names,
    resolve_notification_display_name,
    video_classification_model_name,
)
from app.services.live_label_names import chosen_first, resolve_detection_label_names, with_label_names
from app.services.explorer_search import bird_taxon_members
from app.services.explorer_facets import Facet, FacetScope, facet_scope, viewer_scope
from app.services.review_decision_undo import (
    UndoRefused,
    decision_undo_ledger,
    read_before_decision,
    record_decision,
    undo_decision,
)
from app.services.held_captures import follow_hold_change
from app.services.review_queue_cache import invalidate_review_queue_cache, review_queue_cache
from app.services.review_species_block import block_suggested_species
from app.services.second_opinion_policy import (
    SecondOpinionCandidateIdentity,
    SecondOpinionSubject,
    canonical_model_id,
    top_candidate_agrees,
)
from app.services.second_opinion_service import (
    SecondOpinionConfigError,
    SecondOpinionInferenceError,
    SecondOpinionModelNotInstalledError,
    second_opinion_service,
)
from app.services.taxonomy.taxonomy_service import taxonomy_service
from app.services.audio.audio_service import audio_service
from app.services.i18n_service import i18n_service
from app.services.classification_input_provenance import (
    classification_evidence,
    build_snapshot_classification_input_context,
    load_snapshot_classification_input,
)
from app.utils.language import get_user_language
from app.utils.blocked_species import is_blocked_species
from app.auth import require_owner, AuthContext
from app.auth import get_auth_context_with_legacy
from app.ratelimit import guest_rate_limit
from app.utils.public_access import (
    public_events_cutoff,
    public_events_window,
)
from app.utils.calendar_day import CalendarDay, calendar_window, clamp_window, local_date, today_so_far
from app.utils.client_disconnect import run_while_connected
from app.utils.timezone import calendar_timezone
from app.utils.api_datetime import ExactInstant, serialize_api_datetime, utc_naive_datetime, utc_naive_now
from app.utils.canonical_species import (
    UNKNOWN_BIRD_DISPLAY_LABEL as CANONICAL_UNKNOWN_BIRD_DISPLAY_LABEL,
    hidden_species_exact_labels,
    should_hide_species_label,
    unknown_species_labels,
    user_facing_species_fields,
)

router = APIRouter()


def decode_image_bytes(contents: bytes) -> Image.Image:
    """Fully decode image bytes outside the async event loop."""
    from io import BytesIO

    image = Image.open(BytesIO(contents))
    image.load()
    return image


class DeleteEventResponse(BaseModel):
    """Response returned after deleting one event."""

    status: Literal["deleted"]
    event_id: str


class ManualTagResponse(BaseModel):
    """Response returned after applying or skipping a manual species tag."""

    status: Literal["updated", "unchanged"]
    event_id: str
    new_species: str
    species: str | None = None
    old_species: str | None = None
    category_name: str | None = None
    scientific_name: str | None = None
    common_name: str | None = None
    taxa_id: int | None = None
    manual_tagged: bool
    model_id: str | None = None
    model_name: str | None = None
    model_artifact_id: int | None = None
    model_output_index: int | None = None
    photo_changed: bool = False
    undo_token: str | None = Field(
        default=None,
        description="Undoes this decision through POST /api/events/{event_id}/undo-decision; absent when it cannot be undone",
    )


def _build_event_classification_input_context(
    *,
    event_id: str,
    event_data: dict | None,
    is_cropped: bool,
    clip_variant: Literal["event", "recording"] = "event",
) -> dict[str, object]:
    context: dict[str, object] = {
        "is_cropped": bool(is_cropped),
        "event_id": str(event_id),
        "clip_variant": str(clip_variant or "event"),
    }
    payload = dict((event_data or {}).get("data") or {})
    frigate_box = payload.get("box")
    frigate_region = payload.get("region")
    if isinstance(frigate_box, (list, tuple)) and len(frigate_box) == 4:
        context["frigate_box"] = list(frigate_box)
    if isinstance(frigate_region, (list, tuple)) and len(frigate_region) == 4:
        context["frigate_region"] = list(frigate_region)
    return context


log = structlog.get_logger()


CLIP_CHECK_CONCURRENCY = DEFAULT_CONCURRENCY
CLIP_CHECK_TIMEOUT_SECONDS = 2.0
_USE_AVAILABILITY_CACHE: ContextVar[bool] = ContextVar("use_frigate_availability_cache", default=False)
EVENT_FILTERS_CACHE_TTL_SECONDS = 60
UNKNOWN_BIRD_FILTER_ALIAS = "alias:unknown_bird"
UNKNOWN_BIRD_DISPLAY_LABEL = CANONICAL_UNKNOWN_BIRD_DISPLAY_LABEL
MAX_FILTER_DATE_RANGE_DAYS = 365


MAX_EXACT_WINDOW = timedelta(days=MAX_FILTER_DATE_RANGE_DAYS)


def _enforce_exact_window(
    start: Optional[datetime], end: Optional[datetime], *, names_a_day: bool, zone: tzinfo
) -> None:
    """Check the caller's own exact window, before any guest allowance narrows it.

    Between two instants its length is elapsed time, so the viewer's zone cannot turn one request
    into two answers. A bound named as a day already lies on the viewer's clock, so the window keeps
    the calendar rule: the longest range of days can also be read up to an instant of its last day.
    """
    if start is None or end is None:
        return
    if end < start:
        raise HTTPException(status_code=400, detail="The end time is before the start time")
    if names_a_day:
        _enforce_max_date_range(local_date(start, zone=zone), local_date(end, zone=zone))
    elif end - start > MAX_EXACT_WINDOW:
        raise HTTPException(
            status_code=400,
            detail=f"The end time must be at most {MAX_FILTER_DATE_RANGE_DAYS} days after the start time",
        )


def _enforce_max_date_range(start_date: Optional[date], end_date: Optional[date]) -> None:
    if start_date is None or end_date is None:
        return
    if (end_date - start_date).days > MAX_FILTER_DATE_RANGE_DAYS:
        raise HTTPException(
            status_code=400,
            detail=f"The end date must be at most {MAX_FILTER_DATE_RANGE_DAYS} days after the start date",
        )


_LAST_INSTANT = timedelta(microseconds=1)
CALENDAR_DAY_HELP = (
    "an ISO date or `today`, read as a calendar day in the zone `X-Timezone` names, else the instance's `TZ`, else UTC"
)
EXACT_START_HELP = (
    "Exact start instant (inclusive): an ISO 8601 date and time with `Z` or a `±HH:MM` offset; overrides start_date"
)
EXACT_END_HELP = (
    "Exact end instant (inclusive): an ISO 8601 date and time with `Z` or a `±HH:MM` offset; overrides end_date"
)
OWNER_CONFIRMED_HELP = (
    "Owner: only records an owner named a species for (a species pick, a confirmed upload or a requested "
    "video reclassification); a visit matches when any capture in view does. Ignored for visitors"
)
NEXT_OFFSET_HEADER = "X-Next-Offset"


def requested_calendar_window(
    start_day: CalendarDay | None, end_day: CalendarDay | None, zone: tzinfo
) -> tuple[Optional[datetime], Optional[datetime]]:
    """Naive-UTC bounds for the calendar days a request names, on the viewer's clock."""
    return calendar_window(start_day, end_day, now=utc_naive_now().replace(tzinfo=timezone.utc), zone=zone)


def guest_history_window(
    auth: AuthContext, start: Optional[datetime], end: Optional[datetime]
) -> tuple[Optional[datetime], Optional[datetime]]:
    """Intersect a naive-UTC window with a guest's allowance; an owner's is unchanged.

    A window wholly outside the allowance stays inverted, so it reads nothing rather than failing.
    """
    if not auth.is_owner and settings.public_access.enabled:
        floor, ceiling = public_events_window()
        start, end = clamp_window(
            start,
            end,
            floor=floor.replace(tzinfo=None),
            ceiling=None if ceiling is None else ceiling.replace(tzinfo=None) - _LAST_INSTANT,
        )
    return start, end


def visible_history_window(
    auth: AuthContext, start: Optional[datetime], end: Optional[datetime], zone: tzinfo
) -> tuple[Optional[datetime], Optional[datetime]]:
    """Narrow a naive-UTC window to what this viewer may see, then bound its length.

    A guest's allowance is intersected with the request after the zone is resolved, so no
    date, keyword or ``X-Timezone`` can widen it.
    """
    start, end = guest_history_window(auth, start, end)
    _enforce_max_date_range(local_date(start, zone=zone), local_date(end, zone=zone))
    return start, end


def visible_request_window(
    request: Request,
    auth: AuthContext,
    start_day: CalendarDay | None,
    end_day: CalendarDay | None,
    start_time: datetime | None,
    end_time: datetime | None,
) -> tuple[Optional[datetime], Optional[datetime]]:
    """Exact instants win over calendar days; the viewer's allowance narrows either.

    Days keep their calendar rule. A window with an exact bound is checked as the caller sent it,
    then narrowed, so a well-formed window outside a guest's allowance reads nothing.
    """
    zone = calendar_timezone(request)
    # A day an instant replaces is never resolved: a calendar edge has no local midnight in UTC.
    day_start, day_end = requested_calendar_window(
        start_day if start_time is None else None, end_day if end_time is None else None, zone
    )
    if start_time is None and end_time is None:
        return visible_history_window(auth, day_start, day_end, zone)
    start = utc_naive_datetime(start_time) if start_time else day_start
    end = utc_naive_datetime(end_time) if end_time else day_end
    _enforce_exact_window(start, end, names_a_day=start_time is None or end_time is None, zone=zone)
    return guest_history_window(auth, start, end)


def parse_species_filter(species: Optional[str]) -> tuple[Optional[str], Optional[int]]:
    """Parse species filter into display_name or taxa_id."""
    if not species:
        return None, None
    if species.startswith("taxa:"):
        try:
            return None, int(species.split(":", 1)[1])
        except ValueError:
            return species, None
    return species, None


def resolve_species_display_filter_aliases(
    species_name: Optional[str],
    taxa_id: Optional[int],
) -> tuple[Optional[str], Optional[list[str]]]:
    """Map UI display aliases (e.g. 'Unknown Bird') to underlying stored labels."""
    if taxa_id is not None or not species_name:
        return species_name, None
    normalized_species = _normalize_species_name(species_name)
    if species_name != UNKNOWN_BIRD_FILTER_ALIAS and normalized_species != _normalize_species_name(
        UNKNOWN_BIRD_DISPLAY_LABEL
    ):
        return species_name, None

    aliases: list[str] = []
    seen: set[str] = set()
    for candidate in unknown_species_labels():
        value = str(candidate or "").strip()
        if not value:
            continue
        key = value.casefold()
        if key in seen:
            continue
        seen.add(key)
        aliases.append(value)

    if not aliases:
        aliases = [UNKNOWN_BIRD_DISPLAY_LABEL]
    return None, aliases


def _normalize_species_name(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    normalized = unicodedata.normalize("NFKD", str(value)).casefold()
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    normalized = " ".join(normalized.split())
    return normalized or None


def _manual_update_is_alias_noop(detection, requested_species: str, resolved_aliases: dict) -> bool:
    """Return True when manual tag request is only a label-style/localization alias."""
    requested_norm = _normalize_species_name(requested_species)
    existing_names = {
        _normalize_species_name(getattr(detection, "display_name", None)),
        _normalize_species_name(getattr(detection, "category_name", None)),
        _normalize_species_name(getattr(detection, "scientific_name", None)),
        _normalize_species_name(getattr(detection, "common_name", None)),
    }
    existing_names.discard(None)

    if requested_norm and requested_norm in existing_names:
        return True

    resolved_scientific = _normalize_species_name(resolved_aliases.get("scientific_name"))
    existing_scientific = _normalize_species_name(getattr(detection, "scientific_name", None))
    if resolved_scientific and existing_scientific and resolved_scientific != existing_scientific:
        return False

    existing_taxa_id = getattr(detection, "taxa_id", None)
    resolved_taxa_id = resolved_aliases.get("taxa_id")
    if existing_taxa_id is not None and resolved_taxa_id is not None and existing_taxa_id == resolved_taxa_id:
        return True

    if resolved_scientific and (
        (existing_scientific and resolved_scientific == existing_scientific) or resolved_scientific in existing_names
    ):
        return True

    alias_match_names = {_normalize_species_name(name) for name in (resolved_aliases.get("match_names") or [])}
    alias_match_names.discard(None)
    if (
        alias_match_names
        and alias_match_names.intersection(existing_names)
        and existing_taxa_id is None
        and resolved_taxa_id is None
        and not existing_scientific
        and not resolved_scientific
    ):
        return True

    return False


def _get_active_model_id_for_feedback() -> str:
    try:
        from app.services.model_manager import model_manager

        active_model_id = str(getattr(model_manager, "active_model_id", "") or "").strip()
        if active_model_id:
            return active_model_id
    except Exception:
        pass

    configured_model = str(getattr(settings.classification, "model", "") or "").strip()
    return configured_model or "unknown"


async def cached_media_flags(event_id: str) -> dict[str, bool]:
    from app.services.archive_service import archive_service

    cached_snapshot = media_cache.has_snapshot(event_id)
    cached_clip = media_cache.has_clip(event_id) or media_cache.has_recording_clip(event_id)
    return {
        "has_clip": bool(cached_clip or await archive_service.video_path(event_id)),
        "has_snapshot": bool(cached_snapshot or await archive_service.snapshot_path(event_id)),
    }


async def local_media_availability(event_ids: list[str]) -> dict[str, EventAvailability]:
    """What this server holds for each event, without asking Frigate, and saying it did not ask."""
    return {
        event_id: {
            "has_frigate_event": False,
            "frigate_event_check": "not_checked",
            **await cached_media_flags(event_id),
        }
        for event_id in event_ids
    }


async def _check_manual_availability(event_id: str) -> EventAvailability:
    """Read local media flags for a manual observation without touching Frigate."""
    from app.services.manual_observation_service import manual_observation_service

    snapshot = await manual_observation_service.path_for_event(event_id, preview=True)
    media = await manual_observation_service.path_for_event(event_id, preview=False)
    return {
        "has_frigate_event": False,
        "frigate_event_check": "not_checked",
        "has_clip": bool(media and media.suffix.lower() in {".mp4", ".mov", ".webm"}),
        "has_snapshot": bool(snapshot),
    }


async def _check_upstream_frigate_availability(event_id: str) -> EventAvailability:
    """Read one event's upstream Frigate availability without local cache/archive flags."""
    try:
        event_data, error = await frigate_client.get_event_with_error(
            event_id,
            timeout=CLIP_CHECK_TIMEOUT_SECONDS,
        )
        if not event_data:
            if error == "event_not_found" and frigate_event_absence.record_absent(event_id):
                log.info(
                    "Frigate no longer has this event; serving cached media only",
                    event_id=event_id,
                )
            return {
                "has_frigate_event": False,
                "frigate_event_check": classify_event_check(None, error, frigate_client.readiness.not_ready_cause),
                "has_clip": False,
                "has_snapshot": False,
            }
        frigate_event_absence.record_present(event_id)
        return {
            "has_frigate_event": True,
            "frigate_event_check": "found",
            "has_clip": bool(event_data.get("has_clip", False)),
            "has_snapshot": bool(event_data.get("has_snapshot", True)),
        }
    except Exception:
        return {
            "has_frigate_event": False,
            "frigate_event_check": "failed",
            "has_clip": False,
            "has_snapshot": False,
        }


async def batch_check_clips(event_ids: list[str]) -> dict[str, EventAvailability]:
    """Check Frigate event/media availability for unique event ids.

    Shares in-flight checks and a process-wide concurrency cap across requests.
    List presenters opt into short-lived upstream caching through
    ``_USE_AVAILABILITY_CACHE``; direct calls and single-event views ask Frigate
    live. Local media cache and archive flags are always merged live so newly
    saved or evicted local media is reflected immediately.
    """
    if not event_ids:
        return {}

    unique_ids = list(dict.fromkeys(event_ids))
    manual_ids = [event_id for event_id in unique_ids if event_id.startswith("manual_")]
    frigate_ids = [event_id for event_id in unique_ids if not event_id.startswith("manual_")]

    manual_by_id: dict[str, EventAvailability] = {}
    if manual_ids:
        manual_values = await asyncio.gather(*(_check_manual_availability(event_id) for event_id in manual_ids))
        manual_by_id = dict(zip(manual_ids, manual_values, strict=True))

    upstream_by_id: dict[str, EventAvailability] = {}
    local_by_id: dict[str, dict[str, bool]] = {}
    if frigate_ids:
        upstream_by_id = await frigate_event_availability.resolve_many(
            frigate_ids,
            _check_upstream_frigate_availability,
            use_cache=_USE_AVAILABILITY_CACHE.get(),
        )
        local_values = await asyncio.gather(*(cached_media_flags(event_id) for event_id in frigate_ids))
        local_by_id = dict(zip(frigate_ids, local_values, strict=True))

    results: dict[str, EventAvailability] = {}
    for event_id in unique_ids:
        if event_id in manual_by_id:
            results[event_id] = manual_by_id[event_id]
        else:
            upstream = upstream_by_id[event_id]
            local = local_by_id[event_id]
            results[event_id] = {
                "has_frigate_event": upstream["has_frigate_event"],
                "frigate_event_check": upstream["frigate_event_check"],
                "has_clip": upstream["has_clip"] or local["has_clip"],
                "has_snapshot": upstream["has_snapshot"] or local["has_snapshot"],
            }
    return results


def _detection_updated_payload(detection, overrides: dict | None = None) -> dict:
    # NOTE: common_name and audio_species here are the raw stored values (potentially a
    # non-English locale from BirdNET-Go). Localizing them would require async taxonomy
    # calls and per-client language awareness, which the synchronous SSE broadcast path
    # does not support. Clients receiving SSE updates should re-fetch via GET /events
    # for fully localized names if this matters for their use case.
    public_species = user_facing_species_fields(
        display_name=detection.display_name,
        category_name=getattr(detection, "category_name", None),
        scientific_name=getattr(detection, "scientific_name", None),
        common_name=getattr(detection, "common_name", None),
        taxa_id=getattr(detection, "taxa_id", None),
    )
    model_id, model_name, model_artifact_id, model_output_index = detection_model_provenance(
        classification_model_id=getattr(detection, "classification_model_id", None),
        model_artifact_id=getattr(detection, "model_artifact_id", None),
        model_output_index=getattr(detection, "model_output_index", None),
    )
    payload = {
        "frigate_event": detection.frigate_event,
        "display_name": public_species["display_name"],
        "category_name": public_species["category_name"],
        "score": detection.score,
        "timestamp": serialize_api_datetime(detection.detection_time),
        "camera": detection.camera_name,
        "is_hidden": detection.is_hidden,
        "held_for_review": bool(getattr(detection, "held_for_review", False)),
        "is_favorite": detection.is_favorite,
        "archive_state": getattr(detection, "archive_state", None),
        "frigate_score": detection.frigate_score,
        "sub_label": detection.sub_label,
        "manual_tagged": detection.manual_tagged,
        "audio_confirmed": detection.audio_confirmed,
        "audio_species": detection.audio_species,
        "audio_score": detection.audio_score,
        "temperature": detection.temperature,
        "weather_condition": detection.weather_condition,
        "weather_cloud_cover": detection.weather_cloud_cover,
        "weather_wind_speed": detection.weather_wind_speed,
        "weather_wind_direction": detection.weather_wind_direction,
        "weather_precipitation": detection.weather_precipitation,
        "weather_rain": detection.weather_rain,
        "weather_snowfall": detection.weather_snowfall,
        "illuminance_lux": getattr(detection, "illuminance_lux", None),
        "scientific_name": public_species["scientific_name"],
        "common_name": public_species["common_name"],
        "taxa_id": public_species["taxa_id"],
        "model_id": model_id,
        "model_name": model_name,
        "model_artifact_id": model_artifact_id,
        "model_output_index": model_output_index,
        "video_classification_score": detection.video_classification_score,
        "video_classification_label": detection.video_classification_label,
        "video_classification_status": detection.video_classification_status,
        "video_classification_error": detection.video_classification_error,
        "video_classification_diagnostics": getattr(detection, "video_classification_diagnostics", None),
        "video_classification_provider": detection.video_classification_provider,
        "video_classification_backend": detection.video_classification_backend,
        "video_classification_model_id": detection.video_classification_model_id,
        "video_classification_input_source": getattr(detection, "video_classification_input_source", None),
        "video_classification_model_name": video_classification_model_name(detection.video_classification_model_id),
        "video_classification_timestamp": serialize_api_datetime(detection.video_classification_timestamp),
        "video_result_blocked": bool(detection.video_result_blocked),
    }
    for field in ("classification_input", "initial_classification_input"):
        evidence = getattr(detection, field, None)
        if evidence is not None:
            payload[field] = evidence.model_dump(mode="json")
    if overrides:
        payload.update(overrides)
    return payload


# get_classifier is now imported from classifier_service


class EventFilterSpecies(BaseModel):
    """Species filter option with taxonomy data."""

    value: str
    display_name: str
    scientific_name: Optional[str] = None
    common_name: Optional[str] = None
    taxa_id: Optional[int] = None
    #: Results choosing this species would give under the other filters, counted in `unit`.
    count: int = 0


class EventFilterTotals(BaseModel):
    """Counts for the facets that are a flag rather than a value, in the response's `unit`."""

    total: int = 0
    favorites: int = 0
    audio_matched: int = 0
    video_analysed: int = 0
    #: Owner: hidden records under the other filters; always 0 for a visitor.
    hidden: int = 0


class EventFilters(BaseModel):
    """Available filter options for events, each counted as choosing it would show."""

    species: List[EventFilterSpecies]
    cameras: List[str]
    #: Results per camera under the other filters. Empty when camera names are hidden from guests.
    camera_counts: dict[str, int] = {}
    totals: EventFilterTotals = EventFilterTotals()
    #: What every count counts: single captures, or visits grouped by the shared visit rule.
    unit: Literal["captures", "visits"] = "captures"
    #: The visit gap the visits were grouped with; null when captures are counted.
    gap_seconds: Optional[int] = None


@dataclass(frozen=True)
class _EventFilterOptions:
    """The options the rail offers, before any count: the slow part, resolved once per cache window."""

    species: list[EventFilterSpecies]
    cameras: list[str]
    #: When the history was read for them: an answer built from them is no fresher.
    read_at: float


class _EventFilterCache:
    """An owner's option lists, and the answer to the request with no window or filter, for a minute.

    As before the counts followed the filters: a forced refresh empties it. A request that started
    before the refresh never writes back what it read. Counts under a window or a filter are never
    kept; they are read with the results, from the history as it is.
    """

    def __init__(self) -> None:
        self.options: dict[tuple, tuple[float, _EventFilterOptions]] = {}
        self.answers: dict[tuple, tuple[float, EventFilters]] = {}
        #: Moves on every clear; a store from an earlier generation is refused.
        self.generation = 0

    @staticmethod
    def _fresh(entry: tuple | None, now: float) -> bool:
        return entry is not None and (now - entry[0]) < EVENT_FILTERS_CACHE_TTL_SECONDS

    def option(self, key: tuple, now: float) -> "_EventFilterOptions | None":
        entry = self.options.get(key)
        return entry[1] if entry is not None and self._fresh(entry, now) else None

    def answer(self, key: tuple, now: float) -> "EventFilters | None":
        entry = self.answers.get(key)
        return entry[1] if entry is not None and self._fresh(entry, now) else None

    def keep_option(self, key: tuple, now: float, generation: int, options: "_EventFilterOptions") -> None:
        if generation == self.generation:
            self.options[key] = (now, options)

    def keep_answer(self, key: tuple, now: float, generation: int, answer: "EventFilters") -> None:
        if generation == self.generation:
            self.answers[key] = (now, answer)

    def clear(self) -> None:
        self.generation += 1
        self.options.clear()
        self.answers.clear()


_event_filters_cache = _EventFilterCache()
#: The cache's clock, apart from the event loop's, so a test can move it.
_monotonic = time.monotonic


def invalidate_event_filters_cache() -> None:
    """Drop cached owner filter options and counts after species names change."""
    _event_filters_cache.clear()


async def _follow_hold_decision(
    repo: DetectionRepository, capture, *, was_held: bool, renamed_by_owner: bool = False
) -> None:
    """Bring totals, filter options and outside services in line after the owner decided a held capture."""
    await follow_hold_change(repo, capture, was_held=was_held, renamed_by_owner=renamed_by_owner)
    if capture is not None and was_held != capture.held_for_review:
        invalidate_event_filters_cache()


def _event_filter_start_date(auth: AuthContext, now: datetime | None = None) -> datetime | None:
    """Match facet visibility to the same history boundary as guest event lists."""
    if auth.is_owner or not settings.public_access.enabled:
        return None
    return public_events_cutoff(now).replace(tzinfo=None)


class EventsCountResponse(BaseModel):
    """Response for events count endpoint."""

    count: int
    filtered: bool
    #: The visits the counted captures belong to, read with them; null unless `with_visit_count` asked for it.
    visit_count: Optional[int] = None


async def _event_filter_options(
    request: Request, auth: AuthContext, *, hide_camera_names: bool, hidden: bool, generation: int
) -> _EventFilterOptions:
    """Every species and camera the viewer's visible history holds, named in their language.

    Options do not follow the chosen period, so a species not seen today can still be chosen. An
    owner's view of hidden records offers what those records hold.
    """
    policy_now = datetime.now(timezone.utc)
    start_date = _event_filter_start_date(auth, policy_now)
    end_date = None if auth.is_owner else public_events_window(policy_now)[1]
    lang = get_user_language(request)
    cache_scope = start_date.date().isoformat() if start_date else "owner"
    cache_key = (lang, hide_camera_names, cache_scope, hidden, tuple(settings.classification.unknown_bird_labels or ()))
    now = _monotonic()
    if auth.is_owner:
        cached = _event_filters_cache.option(cache_key, now)
        if cached is not None:
            return cached
    # Names are resolved without a connection. Each species that is not yet
    # cached costs an iNaturalist request with a ten-second timeout, five at a
    # time, against a pool of five — so the connection is released around the
    # whole loop and each cache read takes its own.
    async with get_db() as db:
        repo = DetectionRepository(db)
        species_rows = await repo.get_unique_species_with_taxonomy(
            start_date=start_date, end_date=end_date, hidden=hidden
        )
        cameras = (
            []
            if hide_camera_names
            else await repo.get_unique_cameras(start_date=start_date, end_date=end_date, hidden=hidden)
        )

    unknown_label_keys = {
        key
        for key in (
            _normalize_species_name(UNKNOWN_BIRD_DISPLAY_LABEL),
            *(_normalize_species_name(v) for v in (settings.classification.unknown_bird_labels or [])),
        )
        if key
    }

    semaphore = asyncio.Semaphore(LOCALIZED_NAME_CONCURRENCY)

    async def resolve_base_taxonomy(
        row: tuple[str, Optional[str], Optional[str], Optional[int]],
    ) -> tuple[EventFilterSpecies, bool]:
        display_name, scientific_name, common_name, taxa_id = row
        if (
            _normalize_species_name(display_name) in unknown_label_keys
            or should_hide_species_label(display_name)
            or should_hide_species_label(scientific_name)
            or should_hide_species_label(common_name)
        ):
            return (
                EventFilterSpecies(
                    value=UNKNOWN_BIRD_FILTER_ALIAS,
                    display_name=UNKNOWN_BIRD_DISPLAY_LABEL,
                    scientific_name=None,
                    common_name=None,
                    taxa_id=None,
                ),
                True,
            )
        async with semaphore:
            taxonomy = await taxonomy_service.get_names(display_name)
            sci_name = scientific_name or taxonomy.get("scientific_name") or display_name
            com_name = common_name or taxonomy.get("common_name")
            t_id = taxa_id or taxonomy.get("taxa_id")
            # The filter value has to be something the events query can match. A
            # taxa id resolved live from taxonomy is fine for naming and
            # localisation, but only the stored id is guaranteed to exist on a
            # row, so an unstored id would offer a species that returns nothing.
            value = f"taxa:{taxa_id}" if taxa_id else display_name
            return (
                EventFilterSpecies(
                    value=value,
                    display_name=sci_name or display_name,
                    scientific_name=sci_name,
                    common_name=com_name,
                    taxa_id=t_id,
                ),
                False,
            )

    base_pairs = await asyncio.gather(*(resolve_base_taxonomy(row) for row in species_rows)) if species_rows else []

    manual_by_taxa: dict[int, str] = {}
    manual_by_sci: dict[str, str] = {}
    non_unknown_items = [item for item, is_unknown in base_pairs if not is_unknown]
    if non_unknown_items:
        async with get_db() as db:
            manual_by_taxa, manual_by_sci = await load_manual_common_name_overrides(
                db,
                taxa_ids=(item.taxa_id for item in non_unknown_items),
                scientific_names=(item.scientific_name for item in non_unknown_items),
            )

    async def localize_species(item: EventFilterSpecies, is_unknown: bool) -> tuple[EventFilterSpecies, bool]:
        if is_unknown:
            return item, False
        sci_key = str(item.scientific_name or "").strip().casefold() or None
        manual_override = (manual_by_taxa.get(item.taxa_id) if item.taxa_id else None) or (
            manual_by_sci.get(sci_key) if sci_key else None
        )
        if manual_override:
            return item.model_copy(update={"common_name": manual_override}), False
        if item.taxa_id:
            async with semaphore:
                if lang != "en":
                    localized = await taxonomy_service.get_localized_common_name(item.taxa_id, lang)
                else:
                    localized = await taxonomy_service.get_canonical_english_name(item.taxa_id)
            if localized:
                return item.model_copy(update={"common_name": localized}), False
            return item, False
        return item, bool(lang != "en" and sci_key)

    resolved_pairs = (
        await asyncio.gather(*(localize_species(item, is_unknown) for item, is_unknown in base_pairs))
        if base_pairs
        else []
    )
    fallback_sci = [
        (None, item.scientific_name)
        for item, needs_fallback in resolved_pairs
        if needs_fallback and item.scientific_name
    ]
    local_by_sci: dict[str, str] = {}
    if fallback_sci and lang != "en":
        _, local_by_sci = await resolve_local_localized_names(fallback_sci, lang)

    resolved = [
        item.model_copy(update={"common_name": localized})
        if needs_fallback
        and item.scientific_name
        and (localized := local_by_sci.get(item.scientific_name.strip().casefold()))
        else item
        for item, needs_fallback in resolved_pairs
    ]

    # Deduplicate: taxa_id is most canonical, then scientific_name, then raw value.
    # The SQL query already collapses most variants, but taxonomy resolution in
    # resolve_species() may surface a taxa_id or scientific_name for rows that
    # the SQL could not group (e.g. parenthetical display names with no stored
    # scientific_name), so a second pass here catches any residual duplicates.
    seen: dict[str, EventFilterSpecies] = {}
    for item in resolved:
        if item.taxa_id:
            key = f"taxa:{item.taxa_id}"
        elif item.scientific_name:
            key = f"sci:{item.scientific_name.strip().lower()}"
        else:
            key = item.value.lower()
        seen.setdefault(key, item)

    options = _EventFilterOptions(species=list(seen.values()), cameras=cameras, read_at=now)
    if auth.is_owner:
        _event_filters_cache.keep_option(cache_key, now, generation, options)
    return options


def _option_filter(value: str) -> OptionFilter:
    """A species option as the results read it when it is chosen."""
    species_name, taxa_id = parse_species_filter(value)
    species_name, aliases = resolve_species_display_filter_aliases(species_name, taxa_id)
    return OptionFilter(species=species_name, species_any=tuple(aliases) if aliases else None, taxa_id=taxa_id)


@router.get("/events/filters", response_model=EventFilters)
@guest_rate_limit()
async def get_event_filters(
    request: Request,
    force_refresh: bool = Query(
        default=False, description="Bypass short-lived filter cache and fetch fresh species/camera options"
    ),
    unit: Optional[Literal["captures", "visits"]] = Query(
        default=None,
        description="What each count counts: single captures (when not given), or visits grouped by the shared visit rule",
    ),
    start_date: Optional[CalendarDay] = Query(default=None, description=f"First day (inclusive): {CALENDAR_DAY_HELP}"),
    end_date: Optional[CalendarDay] = Query(default=None, description=f"Last day (inclusive): {CALENDAR_DAY_HELP}"),
    start_time: Optional[ExactInstant] = Query(default=None, description=EXACT_START_HELP),
    end_time: Optional[ExactInstant] = Query(default=None, description=EXACT_END_HELP),
    species: Optional[str] = Query(default=None, description="Chosen species; counts every facet but the species list"),
    taxon: Optional[int] = Query(
        default=None, ge=1, description="Chosen catalogue taxon; counts every facet but the species list"
    ),
    camera: Optional[str] = Query(default=None, description="Chosen camera; counts every facet but the camera list"),
    favorites: bool = Query(default=False, description="Count only favourites"),
    audio_confirmed_only: bool = Query(default=False, description="Count only audio matches"),
    multiple_species_only: bool = Query(
        default=False, description="Owner: count only captures with at least two named bird species"
    ),
    owner_confirmed_only: bool = Query(default=False, description=OWNER_CONFIRMED_HELP),
    only_hidden: bool = Query(
        default=False, description="Owner: count only hidden records, and offer the species and cameras they hold"
    ),
    auth: AuthContext = Depends(get_auth_context_with_legacy),
):
    """Filter options (species and cameras), each counted as choosing it would show.

    Counts follow the window and the other filters, the way the events or visits list reads them;
    a facet is never narrowed by its own choice, and a species is counted by its own filter. A
    visitor's counts keep their history window.
    """
    # The window is checked before any name is resolved, so a malformed one costs nothing.
    start, end = visible_request_window(request, auth, start_date, end_date, start_time, end_time)
    hide_camera_names = (
        not auth.is_owner and settings.public_access.enabled and not settings.public_access.show_camera_names
    )
    hidden_view = auth.is_owner and only_hidden
    visits = unit == "visits"
    counted_unit: Literal["captures", "visits"] = "visits" if visits else "captures"
    # Read once, so the gap the response reports is the gap these visits were grouped with.
    gap_seconds = settings.visits.gap_seconds
    # Only the request with no window and no filter is kept, as it always was: anything scoped is
    # read with its results, from the history as it is now.
    unscoped = not any(
        (
            unit,
            start_date,
            end_date,
            start_time,
            end_time,
            species,
            taxon,
            camera,
            favorites,
            audio_confirmed_only,
            multiple_species_only,
            owner_confirmed_only,
            only_hidden,
        )
    )
    answer_key = (get_user_language(request), tuple(settings.classification.unknown_bird_labels or ()))
    now = _monotonic()
    if auth.is_owner and force_refresh:
        _event_filters_cache.clear()
    # Taken before anything is read, so a refresh during this read keeps what it reads out of the cache.
    generation = _event_filters_cache.generation
    if auth.is_owner and unscoped:
        cached_answer = _event_filters_cache.answer(answer_key, now)
        if cached_answer is not None:
            return cached_answer

    options = await _event_filter_options(
        request, auth, hide_camera_names=hide_camera_names, hidden=hidden_view, generation=generation
    )
    species_name, taxa_id = parse_species_filter(species)
    species_name, species_aliases = resolve_species_display_filter_aliases(species_name, taxa_id)
    scope = viewer_scope(
        FacetScope(
            start=start,
            end=end,
            camera=camera,
            hidden_only=only_hidden,
            species=species_name,
            species_any=tuple(species_aliases) if species_aliases else None,
            taxa_id=taxa_id,
            species_ids=await bird_taxon_members(taxon) if taxon else None,
            favorites=favorites,
            audio_only=audio_confirmed_only,
            multiple_species_only=multiple_species_only,
            owner_confirmed_only=owner_confirmed_only,
        ),
        owner=auth.is_owner,
        show_audio=settings.public_access.show_audio,
        show_camera_names=not hide_camera_names,
    )
    # What a visitor is not shown is not counted: hidden records, unshared cameras and audio.
    flags = [Facet.TOTAL, Facet.FAVOURITES, Facet.VIDEO]
    if auth.is_owner or settings.public_access.show_audio:
        flags.append(Facet.AUDIO)

    async def count_facets() -> list[dict[str, int]]:
        async with get_db() as db, interrupt_if_cancelled(db):
            repo = ExplorerFacetRepository(db)
            if auth.is_owner and (only_hidden or await repo.has_hidden_detections()):
                flags.append(Facet.HIDDEN)
            facets = [
                FacetCount(
                    facet_scope(scope, Facet.SPECIES),
                    by="species",
                    options={option.value: _option_filter(option.value) for option in options.species},
                ),
                *(FacetCount(facet_scope(scope, flag)) for flag in flags),
            ]
            if not hide_camera_names:
                facets.append(FacetCount(facet_scope(scope, Facet.CAMERA), by="camera"))
            return await repo.facet_counts(facets, visits=visits, gap_seconds=gap_seconds)

    counts = await run_while_connected(request, count_facets())
    species_counts = counts[0]
    totals = {flag.value: tallies.get("", 0) for flag, tallies in zip(flags, counts[1 : 1 + len(flags)], strict=True)}
    camera_counts = {} if hide_camera_names else {name: n for name, n in sorted(counts[-1].items()) if name}

    result = EventFilters(
        species=[
            option.model_copy(update={"count": species_counts.get(option.value, 0)}) for option in options.species
        ],
        # A camera the counts found is offered even before the kept list has caught up with it.
        cameras=sorted(set(options.cameras) | {name for name, n in camera_counts.items() if n > 0}),
        camera_counts=camera_counts,
        totals=EventFilterTotals(**totals),
        unit=counted_unit,
        gap_seconds=gap_seconds if visits else None,
    )
    if auth.is_owner and unscoped:
        # Dated by its option list, so the answer expires no later than the list inside it.
        _event_filters_cache.keep_answer(answer_key, min(now, options.read_at), generation, result)
    return result


# Field presets for the events API
_LIST_FIELDS = {
    "id",
    "detection_time",
    "detection_index",
    "score",
    "display_name",
    "category_name",
    "camera_name",
    "frigate_event",
    "observation_source",
    "is_hidden",
    "held_for_review",
    "is_favorite",
    "archive_state",
    "has_clip",
    "has_snapshot",
    "has_frigate_event",
    "frigate_event_check",
    "audio_species",
    "audio_score",
    "audio_confirmed",
    "audio_context_species",
    "bird_summary",
    "classification_input",
    "manual_tagged",
}
# Localized birds are owner evidence from the private candidate scan, never a guest field.
_OWNER_ONLY_FIELDS = {
    "bird_summary",
    "classification_input",
    "held_for_review",
    "initial_classification_input",
    "model_id",
    "model_name",
    "model_artifact_id",
    "model_output_index",
    "reading_agreement",
    "snapshot_reading",
    "video_reading",
}


def _filter_event_fields(event: dict, fields: set[str] | None) -> dict:
    """Return event dict with only requested fields, ensuring required fields are always included."""
    if not fields:
        return event
    # Always include required fields from Detection model
    required = {
        "detection_time",
        "detection_index",
        "score",
        "display_name",
        "category_name",
        "frigate_event",
        "camera_name",
    }
    return {k: v for k, v in event.items() if k in fields or k in required}


@router.get(
    "/events",
    response_model=list[DetectionResponse | DetectionListItemResponse],
    response_model_exclude_unset=True,
    responses={
        200: {
            "description": (
                "Full DetectionResponse[] by default. With fields=list, returns "
                "DetectionListItemResponse[]. Custom comma-separated fields return "
                "a partial event projection plus required navigation fields."
            ),
            "model": List[DetectionResponse] | List[DetectionListItemResponse],
            "headers": {
                NEXT_OFFSET_HEADER: {
                    "description": "The `offset` of the next page. Present only while more events match.",
                    "schema": {"type": "integer", "minimum": 1},
                }
            },
        }
    },
)
@guest_rate_limit()
async def get_events(
    request: Request,
    response: Response,
    limit: int = Query(default=50, ge=1, le=500, description="Number of events to return"),
    offset: int = Query(
        default=0,
        ge=0,
        description=f"Number of events to skip. While more events match, the response carries {NEXT_OFFSET_HEADER}.",
    ),
    start_date: Optional[CalendarDay] = Query(default=None, description=f"First day (inclusive): {CALENDAR_DAY_HELP}"),
    end_date: Optional[CalendarDay] = Query(default=None, description=f"Last day (inclusive): {CALENDAR_DAY_HELP}"),
    start_time: Optional[ExactInstant] = Query(default=None, description=EXACT_START_HELP),
    end_time: Optional[ExactInstant] = Query(default=None, description=EXACT_END_HELP),
    species: Optional[str] = Query(default=None, description="Filter by species name"),
    camera: Optional[str] = Query(default=None, description="Filter by camera name"),
    event_id: Optional[str] = Query(default=None, max_length=255, description="Filter by exact Frigate event ID"),
    taxon: Optional[int] = Query(
        default=None, ge=1, description="Catalogue taxon: only species at or beneath it (see /explorer/search)"
    ),
    favorites: bool = Query(default=False, description="Only return favorited detections"),
    audio_confirmed_only: bool = Query(default=False, description="Only return detections with audio confirmation"),
    multiple_species_only: bool = Query(
        default=False, description="Owner: captures with at least two named bird species"
    ),
    owner_confirmed_only: bool = Query(default=False, description=OWNER_CONFIRMED_HELP),
    sort: Literal["newest", "oldest", "confidence"] = Query(default="newest", description="Sort order"),
    include_hidden: bool = Query(default=False, description="Include hidden/ignored detections"),
    only_hidden: bool = Query(default=False, description="Return only hidden/ignored detections"),
    fields: Optional[str] = Query(
        default=None,
        description="Comma-separated field names to return. Use 'list' for minimal fields, 'detail' for all. Default: all fields.",
    ),
    auth: AuthContext = Depends(get_auth_context_with_legacy),
):
    """Get paginated events with optional filters.

    Public users see limited historical data based on settings.
    """
    hide_camera_names = (
        not auth.is_owner and settings.public_access.enabled and not settings.public_access.show_camera_names
    )

    start_datetime, end_datetime = visible_request_window(request, auth, start_date, end_date, start_time, end_time)

    # Apply public access restrictions
    if not auth.is_owner and settings.public_access.enabled:
        # Limit result count for guests
        limit = min(limit, 50)

        # Never show hidden detections to guests
        include_hidden = False
        only_hidden = False

        if not settings.public_access.show_audio:
            audio_confirmed_only = False

        # Prevent camera-based filtering if camera names are hidden
        if hide_camera_names:
            camera = None

    async def _compute() -> tuple[list[DetectionResponse] | list[dict[str, object]], str | None]:
        species_ids = await bird_taxon_members(taxon) if taxon else None

        async with get_db() as db, interrupt_if_cancelled(db):
            repo = DetectionRepository(db)

            species_name, taxa_id = parse_species_filter(species)
            species_name, species_aliases = resolve_species_display_filter_aliases(species_name, taxa_id)
            # One row past the page says whether another page exists, without a second count query.
            events = await repo.get_all(
                limit=limit + 1,
                offset=offset,
                start_date=start_datetime,
                end_date=end_datetime,
                species=species_name,
                species_any=species_aliases,
                taxa_id=taxa_id,
                camera=camera,
                sort=sort,
                include_hidden=include_hidden,
                hidden_only=only_hidden,
                include_held=bool(event_id and auth.is_owner and not only_hidden),
                favorite_only=favorites,
                audio_confirmed_only=audio_confirmed_only,
                public_audio_evidence=not auth.is_owner,
                multiple_species_only=multiple_species_only and auth.is_owner,
                owner_confirmed_only=owner_confirmed_only and auth.is_owner,
                frigate_event=event_id,
                species_ids=species_ids,
            )

        next_offset: str | None = None
        if len(events) > limit:
            events = events[:limit]
            next_offset = str(offset + limit)
        presented = await present_events(
            events,
            request,
            auth,
            fields,
            include_reading_evidence=bool(event_id or fields),
            use_availability_cache=not bool(event_id),
        )
        return presented, next_offset

    from app.services.list_read_cache import (
        events_list_cache,
        list_read_cache_enabled,
        list_read_settings_fingerprint,
    )

    if event_id is not None or not list_read_cache_enabled():
        presented, next_offset = await run_while_connected(request, _compute())
    else:
        user_tz = calendar_timezone(request)
        zone_key = getattr(user_tz, "key", None) or str(user_tz)
        guest_day_bucket = ""
        if not auth.is_owner and settings.public_access.enabled:
            guest_day_bucket = (
                today_so_far(now=utc_naive_now().replace(tzinfo=timezone.utc), zone=user_tz)[0].date().isoformat()
            )
        cache_key = (
            "events",
            get_user_language(request),
            zone_key,
            guest_day_bucket,
            list_read_settings_fingerprint(auth.is_owner),
            limit,
            offset,
            start_date,
            end_date,
            start_time.isoformat() if start_time is not None else None,
            end_time.isoformat() if end_time is not None else None,
            species,
            camera,
            taxon,
            bool(favorites),
            bool(audio_confirmed_only),
            bool(multiple_species_only and auth.is_owner),
            bool(owner_confirmed_only and auth.is_owner),
            sort,
            bool(include_hidden),
            bool(only_hidden),
            fields,
        )
        presented, next_offset = await run_while_connected(
            request, events_list_cache.get_or_compute(cache_key, _compute)
        )

    if next_offset is not None:
        response.headers[NEXT_OFFSET_HEADER] = next_offset
    return presented


async def present_events(
    events: list[StoredDetection],
    request: Request,
    auth: AuthContext,
    fields: str | None = None,
    *,
    ask_frigate_about: Collection[str] | None = None,
    include_reading_evidence: bool = False,
    use_availability_cache: bool = False,
) -> list[DetectionResponse] | list[dict[str, object]]:
    """Present stored events; ``ask_frigate_about`` limits the Frigate checks to those ids.

    The rest report the media this server holds and ``frigate_event_check: not_checked``.
    """
    if fields == "list":
        selected_fields = _LIST_FIELDS
    elif not fields or fields == "detail":
        selected_fields = None
    else:
        selected_fields = {f.strip() for f in fields.split(",") if f.strip()} | {"id", "frigate_event"}
    if selected_fields and not auth.is_owner:
        selected_fields = selected_fields - _OWNER_ONLY_FIELDS

    scope = PresentationScope(
        language=get_user_language(request),
        is_owner=auth.is_owner,
        include_reading_agreement=include_reading_evidence
        and (selected_fields is None or "reading_agreement" in selected_fields),
        include_reading_names=include_reading_evidence
        and (selected_fields is None or not {"snapshot_reading", "video_reading"}.isdisjoint(selected_fields)),
    )
    event_ids = [event.frigate_event for event in events]
    async with get_db() as db:
        from app.repositories.manual_observation_repository import ManualObservationRepository

        manual_observation_metadata = await ManualObservationRepository(db).metadata_by_event_ids(event_ids)

    # Asking Frigate about every event on the page is a network round trip per
    # event, and the pool has five connections. Holding one across that made a
    # busy page block everything else needing the database, which is what an
    # owner experienced as the whole interface being slow (#300). The rows are
    # already read, so the connection is given back first.
    token = _USE_AVAILABILITY_CACHE.set(use_availability_cache)
    try:
        if ask_frigate_about is None:
            clip_availability = await batch_check_clips(event_ids)
        else:
            asked = [event_id for event_id in dict.fromkeys(event_ids) if event_id in ask_frigate_about]
            clip_availability = {
                **await local_media_availability([event_id for event_id in event_ids if event_id not in asked]),
                **await batch_check_clips(asked),
            }
    finally:
        _USE_AVAILABILITY_CACHE.reset(token)

    local_fallback_items = [
        (getattr(event, "species_id", None) if event.scientific_name is not None else None, event.scientific_name)
        for event in events
        if event.taxa_id is None and event.scientific_name is not None
    ]
    local_localized_names = await resolve_local_localized_names(local_fallback_items, scope.language)
    precomputed_reading_names = (
        await detection_presenter.resolve_event_reading_names(events, scope.language)
        if scope.is_owner and scope.include_reading_names
        else None
    )

    async with get_db() as db:
        response_events = await present_detections(
            events,
            scope,
            db,
            clip_availability=clip_availability,
            manual_observations=manual_observation_metadata,
            local_localized_names=local_localized_names,
            precomputed_reading_names=precomputed_reading_names,
        )

    if selected_fields:
        return [_filter_event_fields(e.model_dump(mode="json"), selected_fields) for e in response_events]

    return response_events


class HiddenCountResponse(BaseModel):
    """Response for hidden count endpoint."""

    hidden_count: int


@router.get("/events/hidden-count", response_model=HiddenCountResponse)
async def get_hidden_count(auth: AuthContext = Depends(require_owner)):
    """Get count of hidden detections. Owner only."""
    async with get_db() as db:
        repo = DetectionRepository(db)
        count = await repo.get_hidden_count()
        return HiddenCountResponse(hidden_count=count)


class NewSpeciesSighting(BaseModel):
    """The latest sighting of a species with no confirmed history here."""

    frigate_event: str
    display_name: str
    common_name: Optional[str] = None
    scientific_name: Optional[str] = None
    taxa_id: Optional[int] = None
    camera_name: str
    detection_time: str
    score: float
    manual_tagged: bool
    is_hidden: bool
    species_sightings: int


class NewSpeciesQueueResponse(BaseModel):
    items: List[NewSpeciesSighting]
    max_sightings: int
    window_days: int


@router.get("/events/new-species", response_model=NewSpeciesQueueResponse)
async def get_new_species_queue(
    max_sightings: int = Query(
        default=3, ge=1, le=50, description="A species seen on more distinct days is established"
    ),
    window_days: int = Query(
        default=14, ge=1, le=REVIEW_QUEUE_MAX_NEW_SPECIES_DAYS, description="Only species first seen this recently"
    ),
    auth: AuthContext = Depends(require_owner),
):
    """Species that appeared recently and no person has confirmed (#310).

    Each item is the species' latest sighting, so the review queue can ask
    the one question a first record deserves: is this bird real here, a
    misidentification to correct, or a label to block? Owner only;
    confirmation is a curator's job.
    """
    cutoff = utc_naive_now() - timedelta(days=window_days)
    async with get_db() as db:
        repo = DetectionRepository(db)
        candidates = await repo.get_new_species_candidates(
            max_sightings=max_sightings,
            first_seen_cutoff=cutoff,
            excluded_labels=hidden_species_exact_labels(),
            blocked_labels=settings.classification.blocked_labels,
            blocked_species=settings.classification.blocked_species,
        )
    return NewSpeciesQueueResponse(
        items=[
            NewSpeciesSighting(
                frigate_event=detection.frigate_event,
                display_name=detection.display_name,
                common_name=detection.common_name,
                scientific_name=detection.scientific_name,
                taxa_id=detection.taxa_id,
                camera_name=detection.camera_name,
                # Explicit UTC, like every other timestamp this API returns: a
                # naive string is read as local time by the browser (#363).
                detection_time=serialize_api_datetime(detection.detection_time) or "",
                score=float(detection.score or 0.0),
                manual_tagged=bool(detection.manual_tagged),
                is_hidden=bool(detection.is_hidden),
                species_sightings=sightings,
            )
            for detection, sightings in candidates
        ],
        max_sightings=max_sightings,
        window_days=window_days,
    )


class ReviewQueueItem(BaseModel):
    event: DetectionResponse
    reason: Literal["unknown_species", "low_score", "new_species", "always_review"]
    species_sightings: Optional[int] = None


class ReviewQueueResponse(BaseModel):
    items: List[ReviewQueueItem]
    total: int = Field(description="Everything waiting, however many items were asked for")
    unresolved_count: int = Field(
        description="Undecided captures without a reliable name in the selected window, "
        "and every capture held for review, whatever its age"
    )
    additional_new_species_count: int = Field(description="New-species entries beyond the unresolved captures")
    window_start: str
    window_end: str


# Above any model's label count, so every new species is counted however many there are.
REVIEW_QUEUE_NEW_SPECIES_LIMIT = 20_000


@router.get("/events/review-queue", response_model=ReviewQueueResponse)
async def get_review_queue(
    request: Request,
    limit: int = Query(default=12, ge=1, le=500, description="How many to list, oldest first and skipped ones last"),
    window: Literal["rolling", "today"] = Query(
        default="rolling",
        description=(
            "`rolling`: the last `window_hours`. `today`: from local midnight to now, in the zone `X-Timezone` "
            "names, else the instance's `TZ`, else UTC, as `GET /api/stats/daily-summary?window=today` counts it."
        ),
    ),
    window_hours: int = Query(
        default=24, ge=1, le=168, description="How far back a detection can still be waiting, for the rolling window"
    ),
    max_sightings: int = Query(
        default=3, ge=1, le=50, description="A species seen on more distinct days is established"
    ),
    window_days: int = Query(
        default=14, ge=1, le=REVIEW_QUEUE_MAX_NEW_SPECIES_DAYS, description="Only species first seen this recently"
    ),
    auth: AuthContext = Depends(require_owner),
):
    """Everything waiting on a person: the source of Needs your call (#917).

    Counted here rather than from a recent page of detections, so a visit stays
    queued however many others arrive after it. Owner only. The window bounds the captures that
    wait for a species, so the queue agrees with the day summary's ``unresolved_count`` for the same
    window; a new species waits whenever it was first seen in the last ``window_days``. A capture of
    a species the owner always holds waits until it is decided, whatever its age (``always_review``).
    """
    window_end = utc_naive_now()
    zone = calendar_timezone(request)
    if window == "today":
        window_start, _ = today_so_far(now=window_end.replace(tzinfo=timezone.utc), zone=zone)
    else:
        window_start = window_end - timedelta(hours=window_hours)

    lang = get_user_language(request)
    zone_key = getattr(zone, "key", None) or str(zone)
    day_bucket = window_start.date().isoformat() if window == "today" else ""
    cache_key = (
        auth.is_owner,
        lang,
        limit,
        window,
        window_hours,
        max_sightings,
        window_days,
        zone_key,
        os.environ.get("TZ", ""),
        day_bucket,
        round(float(settings.classification.threshold), 6),
        tuple(settings.classification.blocked_labels or ()),
        tuple(
            (entry.scientific_name or "", entry.common_name or "", entry.taxa_id)
            for entry in (settings.classification.blocked_species or ())
        ),
        tuple(
            (entry.scientific_name or "", entry.common_name or "", entry.taxa_id)
            for entry in (settings.classification.held_species or ())
        ),
        tuple(settings.classification.unknown_bird_labels or ()),
        bool(settings.classification.display_common_names),
        bool(settings.classification.scientific_name_primary),
    )

    async def _compute() -> ReviewQueueResponse:
        async with get_db() as db:
            repo = DetectionRepository(db)
            entries, total, unresolved_count = await repo.get_review_queue(
                window_start=window_start,
                window_end=window_end,
                threshold=settings.classification.threshold,
                max_sightings=max_sightings,
                first_seen_cutoff=window_end - timedelta(days=window_days),
                blocked_labels=settings.classification.blocked_labels,
                blocked_species=settings.classification.blocked_species,
                new_species_limit=REVIEW_QUEUE_NEW_SPECIES_LIMIT,
                limit=limit,
            )
        presented = await present_events(
            [entry.detection for entry in entries],
            request,
            auth,
            use_availability_cache=True,
        )
        by_event = {event.frigate_event: event for event in presented}
        return ReviewQueueResponse(
            items=[
                ReviewQueueItem(
                    event=by_event[entry.detection.frigate_event],
                    reason=entry.reason,
                    species_sightings=entry.species_sightings,
                )
                for entry in entries
                if entry.detection.frigate_event in by_event
            ],
            total=total,
            unresolved_count=unresolved_count,
            additional_new_species_count=total - unresolved_count,
            window_start=serialize_api_datetime(window_start) or "",
            window_end=serialize_api_datetime(window_end) or "",
        )

    return await review_queue_cache.get_or_compute(cache_key, _compute)


@router.get("/events/count", response_model=EventsCountResponse)
@guest_rate_limit()
async def get_events_count(
    request: Request,
    start_date: Optional[CalendarDay] = Query(default=None, description=f"First day (inclusive): {CALENDAR_DAY_HELP}"),
    end_date: Optional[CalendarDay] = Query(default=None, description=f"Last day (inclusive): {CALENDAR_DAY_HELP}"),
    start_time: Optional[ExactInstant] = Query(default=None, description=EXACT_START_HELP),
    end_time: Optional[ExactInstant] = Query(default=None, description=EXACT_END_HELP),
    species: Optional[str] = Query(default=None, description="Filter by species name"),
    camera: Optional[str] = Query(default=None, description="Filter by camera name"),
    favorites: bool = Query(default=False, description="Only count favorited detections"),
    audio_confirmed_only: bool = Query(default=False, description="Only count detections with audio confirmation"),
    multiple_species_only: bool = Query(
        default=False, description="Owner: captures with at least two named bird species"
    ),
    owner_confirmed_only: bool = Query(default=False, description=OWNER_CONFIRMED_HELP),
    include_hidden: bool = Query(default=False, description="Include hidden/ignored detections"),
    only_hidden: bool = Query(default=False, description="Count only hidden/ignored detections"),
    taxon: Optional[int] = Query(
        default=None, ge=1, description="Catalogue taxon: only species at or beneath it (see /explorer/search)"
    ),
    with_visit_count: bool = Query(
        default=False,
        description="Also count the visits the counted captures belong to, in the same reading. "
        "Not available with include_hidden, as hidden and visible records are grouped apart",
    ),
    auth: AuthContext = Depends(get_auth_context_with_legacy),
):
    """Get total count of events (optionally filtered). Public users see limited historical data."""
    hide_camera_names = (
        not auth.is_owner and settings.public_access.enabled and not settings.public_access.show_camera_names
    )
    start_datetime, end_datetime = visible_request_window(request, auth, start_date, end_date, start_time, end_time)
    # Apply public access restrictions
    if not auth.is_owner and settings.public_access.enabled:
        include_hidden = False
        only_hidden = False
        if not settings.public_access.show_audio:
            audio_confirmed_only = False
        if hide_camera_names:
            camera = None

    species_ids = await bird_taxon_members(taxon) if taxon else None

    species_name, taxa_id = parse_species_filter(species)
    species_name, species_aliases = resolve_species_display_filter_aliases(species_name, taxa_id)
    capture_filters = {
        "species": species_name,
        "species_any": species_aliases,
        "taxa_id": taxa_id,
        "camera": camera,
        "favorite_only": favorites,
        "audio_confirmed_only": audio_confirmed_only,
        "public_audio_evidence": not auth.is_owner,
        "multiple_species_only": multiple_species_only and auth.is_owner,
        "owner_confirmed_only": owner_confirmed_only and auth.is_owner,
        "species_ids": species_ids,
    }

    async def read_counts() -> tuple[int, int | None]:
        async with get_db() as db, interrupt_if_cancelled(db):
            if with_visit_count and (only_hidden or not include_hidden):
                return await VisitRepository(db).capture_and_visit_counts(
                    start=start_datetime,
                    end=end_datetime,
                    hidden_only=only_hidden,
                    gap_seconds=settings.visits.gap_seconds,
                    **capture_filters,
                )
            count = await DetectionRepository(db).get_count(
                start_date=start_datetime,
                end_date=end_datetime,
                include_hidden=include_hidden,
                hidden_only=only_hidden,
                **capture_filters,
            )
            return count, None

    count, visit_count = await run_while_connected(request, read_counts())
    # Determine if any filters are applied
    filtered = any(
        [
            start_date,
            end_date,
            start_time,
            end_time,
            species,
            camera,
            favorites,
            audio_confirmed_only,
            only_hidden,
            taxon,
            owner_confirmed_only and auth.is_owner,
        ]
    )

    return EventsCountResponse(count=count, filtered=filtered, visit_count=visit_count)


@router.delete("/events/{event_id}", response_model=DeleteEventResponse)
async def delete_event(event_id: str, request: Request, auth: AuthContext = Depends(require_owner)):
    """Delete a detection by its Frigate event ID. Owner only."""
    lang = get_user_language(request)
    async with get_db() as db:
        repo = DetectionRepository(db)
        await repo.lock_for_write()
        detection = await repo.get_by_frigate_event(event_id)
        if not detection:
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.detection_not_found", lang=lang))

        deleted = await repo.delete_by_frigate_event(event_id)
        if deleted:
            invalidate_review_queue_cache()
            if event_id.startswith("manual_"):
                from app.services.manual_observation_service import manual_observation_service

                await manual_observation_service.delete_saved_event_media(event_id)
            await archive_service.remove(event_id)
            await broadcaster.broadcast(
                {
                    "type": "detection_deleted",
                    "data": {
                        "frigate_event": event_id,
                        "timestamp": serialize_api_datetime(detection.detection_time),
                        "was_held": bool(detection.held_for_review),
                    },
                }
            )
            return {"status": "deleted", "event_id": event_id}
        raise HTTPException(status_code=404, detail=i18n_service.translate("errors.detection_not_found", lang=lang))


class HideResponse(BaseModel):
    """Response for hide/unhide action."""

    status: str
    event_id: str
    is_hidden: bool
    undo_token: str | None = Field(
        default=None,
        description="Undoes this decision through POST /api/events/{event_id}/undo-decision; absent when it cannot be undone",
    )


class FavoriteResponse(BaseModel):
    """Response for favorite/unfavorite action."""

    status: str
    event_id: str
    is_favorite: bool
    archive_state: str | None = None


class HideRequest(BaseModel):
    hidden: bool = Field(
        description="The state to set. Setting the state the detection already has changes nothing and offers no undo"
    )


@router.post("/events/{event_id}/hide", response_model=HideResponse)
async def toggle_hide_event(
    event_id: str,
    request: Request,
    body: Optional[HideRequest] = Body(default=None),
    auth: AuthContext = Depends(require_owner),
):
    """Hide or show a detection. Owner only.

    With ``{"hidden": true}`` or ``{"hidden": false}`` the detection is set to that state, so a
    repeated or stale request never flips it back; this is what Needs your call sends. Without a
    body the hidden status toggles.
    """
    lang = get_user_language(request)
    async with get_db() as db:
        repo = DetectionRepository(db)
        before = await read_before_decision(db, repo, event_id)
        new_status = await repo.toggle_hidden(event_id, hidden=body.hidden if body else None, commit=False)

        if new_status is None:
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.detection_not_found", lang=lang))
        after = await repo.read_decision_state(event_id)
        await db.commit()
        if before is not None and before == after:
            # Already as asked: nothing changed, so there is nothing to undo or announce.
            return HideResponse(status="unchanged", event_id=event_id, is_hidden=new_status, undo_token=None)
        invalidate_review_queue_cache()
        undo_token = record_decision(event_id=event_id, kind="hide", before=before, after=after)

        detection = await repo.get_by_frigate_event(event_id)
        if detection:
            # Hiding ends a hold. Shown again, the capture may still owe BirdWeather its report.
            was_held = before is not None and bool(before.columns["held_for_review"])
            await _follow_hold_decision(repo, detection, was_held=was_held)
            payload = _detection_updated_payload(detection, overrides={"was_held": was_held})
            await broadcaster.broadcast({"type": "detection_updated", "data": payload})

        action = "hidden" if new_status else "unhidden"
        log.info(f"Detection {action}", event_id=event_id, is_hidden=new_status)

        return HideResponse(status="updated", event_id=event_id, is_hidden=new_status, undo_token=undo_token)


class ReviewDeferralResponse(BaseModel):
    event_id: str
    deferred: bool = Field(
        description="Whether the skip was saved. False for a decided, hidden or out-of-range capture."
    )


@router.post("/events/{event_id}/defer-review", response_model=ReviewDeferralResponse)
async def defer_review(event_id: str, request: Request, auth: AuthContext = Depends(require_owner)):
    """Skip for now: send a waiting capture to the back of Needs your call, on every device. Owner only.

    The capture stays waiting and counted. The queue lists it after every capture nobody has
    skipped, in the order captures were skipped. Deciding, hiding or deleting the capture clears it.
    """
    async with get_db() as db:
        deferred = await DetectionRepository(db).defer_review(event_id)
    if deferred is None:
        lang = get_user_language(request)
        raise HTTPException(status_code=404, detail=i18n_service.translate("errors.detection_not_found", lang=lang))
    if deferred:
        invalidate_review_queue_cache()
    return ReviewDeferralResponse(event_id=event_id, deferred=deferred)


class MoveToGardenResponse(BaseModel):
    event_id: str
    capture_id: str = Field(description="The Garden capture that now records this domestic bird")


@router.post("/events/{event_id}/move-to-garden", response_model=MoveToGardenResponse)
async def move_event_to_garden(event_id: str, auth: AuthContext = Depends(require_owner)) -> MoveToGardenResponse:
    """Record a declared domestic bird's detection as a Garden animal. Owner only.

    The bird record is hidden, not deleted: showing it again restores it to bird history.
    """
    from app.services.garden_domestic_service import garden_domestic_service

    moved = await garden_domestic_service.move_detection(event_id)
    invalidate_review_queue_cache()
    async with get_db() as db:
        detection = await DetectionRepository(db).get_by_frigate_event(event_id)
    if detection:
        payload = _detection_updated_payload(detection, overrides={"was_held": moved.was_held})
        await broadcaster.broadcast({"type": "detection_updated", "data": payload})
    log.info("Detection moved to Garden", event_id=event_id, capture_id=moved.capture_id)
    return MoveToGardenResponse(event_id=event_id, capture_id=moved.capture_id)


@router.post("/events/{event_id}/favorite", response_model=FavoriteResponse)
async def favorite_event(event_id: str, request: Request, auth: AuthContext = Depends(require_owner)):
    """Mark a detection as favorite. Owner only."""
    lang = get_user_language(request)
    async with get_db() as db:
        repo = DetectionRepository(db)
        result = await repo.favorite_detection(event_id, created_by=auth.username)
        if result is None:
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.detection_not_found", lang=lang))
        invalidate_review_queue_cache()

        detection = await repo.get_by_frigate_event(event_id)
        if detection:
            await broadcaster.broadcast({"type": "detection_updated", "data": _detection_updated_payload(detection)})

    # The star is a promise; the archive worker makes it true (#178). A visit starred twice
    # keeps whatever its archive already holds.
    archive_service.enqueue(event_id)
    async with get_db() as db:
        favorite = await DetectionRepository(db).get_favorite_archive(event_id)
    return FavoriteResponse(
        status="updated",
        event_id=event_id,
        is_favorite=True,
        archive_state=favorite["state"] if favorite else "pending",
    )


@router.delete("/events/{event_id}/favorite", response_model=FavoriteResponse)
async def unfavorite_event(event_id: str, request: Request, auth: AuthContext = Depends(require_owner)):
    """Remove favorite marker from a detection. Owner only."""
    lang = get_user_language(request)
    async with get_db() as db:
        repo = DetectionRepository(db)
        result = await repo.unfavorite_detection(event_id)
        if result is None:
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.detection_not_found", lang=lang))
        invalidate_review_queue_cache()

        detection = await repo.get_by_frigate_event(event_id)
        if detection:
            await broadcaster.broadcast({"type": "detection_updated", "data": _detection_updated_payload(detection)})

    # Unfavouriting is the one everyday action that removes an archive; the confirmation says so.
    await archive_service.remove(event_id)
    return FavoriteResponse(status="updated", event_id=event_id, is_favorite=False, archive_state=None)


class ArchiveStatusResponse(BaseModel):
    event_id: str
    is_favorite: bool
    state: str | None = None
    snapshot_state: str | None = None
    clip_state: str | None = None
    has_recording: bool = False
    bytes: int = 0
    attempts: int = 0
    error: str | None = None
    archived_at: str | None = None
    updated_at: str | None = None
    retry_at: str | None = None


async def _archive_status(event_id: str) -> ArchiveStatusResponse:
    async with get_db() as db:
        favorite = await DetectionRepository(db).get_favorite_archive(event_id)
    if favorite is None:
        return ArchiveStatusResponse(event_id=event_id, is_favorite=False)
    retry_at = retry_due_at(favorite["attempts"], favorite["updated_at"]) if favorite["state"] == "failed" else None
    return ArchiveStatusResponse(
        event_id=event_id,
        is_favorite=True,
        state=favorite["state"],
        snapshot_state=favorite["snapshot_state"],
        clip_state=favorite["clip_state"],
        has_recording=(await archive_service.recording_path(event_id)) is not None,
        bytes=favorite["bytes"],
        attempts=favorite["attempts"],
        error=favorite["error"],
        archived_at=serialize_api_datetime(favorite["archived_at"]),
        updated_at=serialize_api_datetime(favorite["updated_at"]),
        retry_at=serialize_api_datetime(retry_at),
    )


@router.get("/events/{event_id}/archive", response_model=ArchiveStatusResponse)
async def get_event_archive(event_id: str, request: Request, auth: AuthContext = Depends(require_owner)):
    """What the favourite's archive holds, per asset. Owner only."""
    lang = get_user_language(request)
    async with get_db() as db:
        if await DetectionRepository(db).get_by_frigate_event(event_id) is None:
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.detection_not_found", lang=lang))
    return await _archive_status(event_id)


@router.post("/events/{event_id}/archive/retry", response_model=ArchiveStatusResponse)
async def retry_event_archive(event_id: str, request: Request, auth: AuthContext = Depends(require_owner)):
    """Try a failed archive again now, with a clean attempt count. Owner only."""
    lang = get_user_language(request)
    async with get_db() as db:
        repo = DetectionRepository(db)
        if await repo.get_favorite_archive(event_id) is None:
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.detection_not_found", lang=lang))
        await repo.reset_favorite_archive(event_id)
    archive_service.enqueue(event_id)
    return await _archive_status(event_id)


class UpdateDetectionRequest(BaseModel):
    """Request to manually update a detection's species."""

    display_name: str = Field(..., min_length=1, description="New species name")
    expected_category_name: Optional[str] = Field(
        None,
        min_length=1,
        description=(
            "The stored identification (category_name) the owner was shown. When given, the update "
            "applies only while the detection still carries it; otherwise the answer is 409 with what "
            "the detection says now."
        ),
    )
    model_id: Optional[str] = Field(
        None,
        min_length=1,
        max_length=256,
        description=(
            "Optional identifier of the model whose suggestion the owner is applying "
            "(for example, from a second-opinion check). Stored as the capture's model provenance."
        ),
    )


class CurrentIdentification(BaseModel):
    """What a detection's identification reads now."""

    display_name: str
    category_name: str
    scientific_name: Optional[str] = None
    common_name: Optional[str] = None
    manual_tagged: bool


class IdentificationChangedDetail(BaseModel):
    """Why a decision was refused: the identification changed after it was shown."""

    code: Literal["identification_changed"]
    message: str = Field(..., description="Plain-language reason, in the request's language")
    current: CurrentIdentification


class IdentificationChangedResponse(BaseModel):
    """409 body of PATCH /api/events/{event_id} when `expected_category_name` no longer holds."""

    detail: IdentificationChangedDetail


class BlockSuggestedSpeciesRequest(BaseModel):
    expected_category_name: str = Field(
        min_length=1, max_length=1024, description="The identification shown to the owner"
    )


class BulkManualTagRequest(BaseModel):
    """Request to manually update multiple detections to the same species."""

    event_ids: List[str] = Field(..., min_length=1, max_length=200, description="Frigate event IDs to retag")
    display_name: str = Field(..., min_length=1, description="New species name")


class BulkManualTagResponse(BaseModel):
    status: str
    requested_count: int
    updated_count: int
    unchanged_count: int
    missing_count: int
    failed_count: int
    updated_event_ids: List[str]
    unchanged_event_ids: List[str]
    missing_event_ids: List[str]
    failed_event_ids: List[str]
    new_species: str | None = None


class BulkDeleteRequest(BaseModel):
    """Request to delete multiple detections."""

    event_ids: List[str] = Field(..., min_length=1, max_length=200, description="Frigate event IDs to delete")


class BulkDeleteResponse(BaseModel):
    deleted_count: int
    missing_count: int
    deleted_event_ids: List[str]
    missing_event_ids: List[str]


class ReclassifyResponse(BaseModel):
    """Response from reclassification."""

    status: Literal["queued", "success", "no_result"]
    reason: (
        Literal[
            "no_confident_result",
            "below_threshold",
            "low_confidence",
            "blocked_label",
            "abstention_label",
            "invalid_score",
            "non_bird",
            "out_of_range",
        ]
        | None
    ) = None
    queue_state: Literal["queued", "duplicate"] | None = None
    event_id: str
    old_species: str
    new_species: str
    new_score: float
    updated: bool
    actual_strategy: Literal["snapshot", "video"]


class ClassificationStatusResponse(BaseModel):
    event_id: str
    video_classification_status: str | None = None
    video_classification_error: str | None = None
    video_classification_timestamp: str | None = None
    video_classification_provider: str | None = None
    video_classification_backend: str | None = None
    video_classification_model_id: str | None = None
    video_classification_model_name: str | None = None
    video_classification_input_source: str | None = None
    video_classification_diagnostics: dict[str, object] | None = None


@router.get("/events/{event_id}/classification-status", response_model=ClassificationStatusResponse)
async def get_event_classification_status(event_id: str, request: Request, auth: AuthContext = Depends(require_owner)):
    """Get current video classification status for a single event. Owner only."""
    lang = get_user_language(request)
    async with get_db() as db:
        repo = DetectionRepository(db)
        detection = await repo.get_by_frigate_event(event_id)
        if not detection:
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.detection_not_found", lang=lang))

        ts = detection.video_classification_timestamp
        return ClassificationStatusResponse(
            event_id=event_id,
            video_classification_status=detection.video_classification_status,
            video_classification_error=detection.video_classification_error,
            video_classification_timestamp=ts.isoformat() if ts else None,
            video_classification_provider=detection.video_classification_provider,
            video_classification_backend=detection.video_classification_backend,
            video_classification_model_id=detection.video_classification_model_id,
            video_classification_model_name=video_classification_model_name(detection.video_classification_model_id),
            video_classification_input_source=detection.video_classification_input_source,
            video_classification_diagnostics=detection.video_classification_diagnostics,
        )


async def _prefetch_manual_tag_taxonomy(
    event_id: str, requested_species: str, lang: str, lookup_cache: dict[str, dict] | None = None
) -> dict:
    """Resolve the provider identity before opening the connection used for the update."""
    new_species = requested_species.strip()
    unknown_labels = {*(label.lower() for label in settings.classification.unknown_bird_labels), "unknown bird"}
    normalized_label = "Unknown Bird" if new_species.lower() in unknown_labels else new_species
    if normalized_label == "Unknown Bird" or should_hide_species_label(normalized_label):
        return {}

    async with get_db() as db:
        repo = DetectionRepository(db)
        detection = await repo.get_by_frigate_event(event_id)
        if not detection or _normalize_species_name(detection.display_name) == _normalize_species_name(new_species):
            return {}
        resolved_aliases = await repo.resolve_species_aliases(new_species, language=lang)
        if _manual_update_is_alias_noop(detection, new_species, resolved_aliases):
            return {}
        taxonomy_lookup_name = (
            resolved_aliases.get("scientific_name") or resolved_aliases.get("common_name") or normalized_label
        )

    if lookup_cache is not None and taxonomy_lookup_name in lookup_cache:
        return lookup_cache[taxonomy_lookup_name]

    try:
        result = await taxonomy_service.get_names(taxonomy_lookup_name, force_refresh=True)
        # A miss hands back the searched text as its scientific name; it names nothing (#1166).
        taxonomy = result if isinstance(result, dict) and not result.get("is_not_found") else {}
    except Exception as exc:
        log.warning(
            "Manual tag taxonomy lookup failed; using local alias resolution fallback",
            event_id=event_id,
            requested_species=new_species,
            taxonomy_lookup_name=taxonomy_lookup_name,
            error=safe_error_message(exc),
        )
        taxonomy = {}
    if lookup_cache is not None:
        lookup_cache[taxonomy_lookup_name] = taxonomy
    return taxonomy


def _shown_identification_stands(detection, expected_category_name: str | None) -> bool:
    """Whether the detection still carries the identification the owner was shown."""
    if expected_category_name is None:
        return True
    return (detection.category_name or "").strip().lower() == expected_category_name.strip().lower()


def _merge_species_aliases(resolved_aliases: dict, extra: dict) -> dict:
    """Combine local alias lookup with resolved taxonomy fields for same-species matching."""
    if not extra:
        return resolved_aliases
    merged = dict(resolved_aliases or {})
    if not merged.get("scientific_name") and extra.get("scientific_name"):
        merged["scientific_name"] = extra["scientific_name"]
    if not merged.get("common_name") and extra.get("common_name"):
        merged["common_name"] = extra["common_name"]
    if merged.get("taxa_id") is None and extra.get("taxa_id") is not None:
        merged["taxa_id"] = extra["taxa_id"]
    match_names = list(merged.get("match_names") or [])
    for key in ("scientific_name", "common_name"):
        value = extra.get(key)
        if value and value not in match_names:
            match_names.append(value)
    if match_names:
        merged["match_names"] = match_names
    return merged


async def _identification_changed(repo: DetectionRepository, event_id: str, lang: str) -> HTTPException:
    """409 for a decision taken on an identification that has since changed elsewhere.

    It says, in words and as data, what the detection reads now, so the page can show it
    instead of the snapshot the owner acted on.
    """
    current = await repo.get_by_frigate_event(event_id)
    if current is None:
        return HTTPException(status_code=404, detail=i18n_service.translate("errors.detection_not_found", lang))
    names = await present_names(current, lang, repo.db)
    species = (
        (
            names.common_name
            if settings.classification.display_common_names and names.common_name
            else names.display_name
        )
        or names.category_name
        or ""
    )
    detail = IdentificationChangedDetail(
        code="identification_changed",
        message=i18n_service.translate("errors.events.identification_changed", lang, species=species),
        current=CurrentIdentification(
            display_name=names.display_name,
            category_name=names.category_name,
            scientific_name=names.scientific_name,
            common_name=names.common_name,
            manual_tagged=bool(current.manual_tagged),
        ),
    )
    return HTTPException(status_code=409, detail=detail.model_dump())


class BlockedCaptureResponse(DetectionResponse):
    """The capture after Block this species, with the token that undoes the block."""

    undo_token: str | None = Field(
        default=None,
        description="Undoes this decision through POST /api/events/{event_id}/undo-decision; absent when it cannot be undone",
    )


@router.post(
    "/events/{event_id}/block-species",
    response_model=BlockedCaptureResponse,
    responses={409: {"model": IdentificationChangedResponse}},
)
async def reject_suggested_species(
    event_id: str, update: BlockSuggestedSpeciesRequest, request: Request, auth: AuthContext = Depends(require_owner)
) -> BlockedCaptureResponse:
    """Block the species and return the same capture waiting for identification. Owner only."""
    result = await block_suggested_species(event_id, update.expected_category_name)
    if result is None:
        async with get_db() as db:
            raise await _identification_changed(DetectionRepository(db), event_id, get_user_language(request))
    capture = result.capture
    if result.was_held:
        async with get_db() as db:
            await _follow_hold_decision(DetectionRepository(db), capture, was_held=True)
    invalidate_review_queue_cache()
    await broadcaster.broadcast(
        {"type": "detection_updated", "data": _detection_updated_payload(capture, overrides={"species_id": None})}
    )
    if result.blocked_list_changed:
        # The same notice a Settings save sends, so another open tab knows its copy of the list is stale.
        await broadcaster.broadcast(
            {"type": "settings_updated", "data": {"changed_fields": ["blocked_species"], "updated_by": auth.username}}
        )
    presented = (await present_events([capture], request, auth))[0]
    return BlockedCaptureResponse(**dict(presented), undo_token=result.undo_token)


class UndoDecisionRequest(BaseModel):
    undo_token: str = Field(max_length=128, description="The `undo_token` the decision answered with")


class UndoRefusedDetail(BaseModel):
    """Why an undo wrote nothing."""

    code: Literal["undo_unavailable", "decision_changed"]
    message: str = Field(..., description="Plain-language reason, in the request's language")


class UndoRefusedResponse(BaseModel):
    detail: UndoRefusedDetail


@router.post(
    "/events/{event_id}/undo-decision",
    response_model=DetectionResponse,
    responses={
        409: {
            "model": UndoRefusedResponse,
            "description": "The capture changed after the decision; nothing was written.",
        },
        410: {
            "model": UndoRefusedResponse,
            "description": "The decision can no longer be undone; nothing was written.",
        },
    },
)
async def undo_review_decision(
    event_id: str, body: UndoDecisionRequest, request: Request, auth: AuthContext = Depends(require_owner)
) -> DetectionResponse:
    """Put a capture back exactly as it was before a Needs your call decision. Owner only.

    Refused, writing nothing, when the capture changed after the decision. A block only takes its
    species off the blocked list when that block put it there.
    """
    lang = get_user_language(request)
    try:
        result = await undo_decision(event_id, body.undo_token)
    except UndoRefused as refused:
        status = 409 if refused.code == "decision_changed" else 410
        detail = UndoRefusedDetail(
            code=refused.code, message=i18n_service.translate(f"errors.events.{refused.code}", lang)
        )
        raise HTTPException(status_code=status, detail=detail.model_dump()) from refused
    capture = result.capture
    if capture.held_for_review:
        # Only a decided capture has an undo, so this one was not held a moment ago.
        async with get_db() as db:
            await _follow_hold_decision(DetectionRepository(db), capture, was_held=False)
    invalidate_review_queue_cache()
    # A hidden capture was already out of the history, so only the other decisions take one out of it.
    left_history = bool(capture.held_for_review) and result.kind != "hide"
    await broadcaster.broadcast(
        {
            "type": "detection_updated",
            "data": _detection_updated_payload(capture, overrides={"left_history": left_history}),
        }
    )
    if result.blocked_list_changed:
        await broadcaster.broadcast(
            {"type": "settings_updated", "data": {"changed_fields": ["blocked_species"], "updated_by": auth.username}}
        )
    return (await present_events([capture], request, auth))[0]


async def _apply_manual_tag_update(
    *,
    db,
    repo: DetectionRepository,
    detection,
    requested_species: str,
    lang: str,
    prefetched_taxonomy: dict,
    expected_category_name: str | None = None,
    classification_model_id: str | None = None,
    record_undo: bool = False,
) -> dict:
    """Apply one manual species decision. With ``record_undo`` the answer carries an ``undo_token``."""
    old_species = detection.display_name
    old_category_name = detection.category_name
    old_score = detection.score
    was_held = bool(detection.held_for_review)
    new_species = requested_species.strip()
    event_id = detection.frigate_event
    requested_model_id = canonical_model_id(classification_model_id) or None

    log.debug(
        "Manual tag request",
        event_id=event_id,
        old_species=old_species,
        new_species=new_species,
        frigate_event=detection.frigate_event,
    )

    def _provenance_fields(source) -> dict[str, str | int | None]:
        resolved_model_id, resolved_model_name, artifact_id, output_index = detection_model_provenance(
            classification_model_id=getattr(source, "classification_model_id", None),
            model_artifact_id=getattr(source, "model_artifact_id", None),
            model_output_index=getattr(source, "model_output_index", None),
        )
        return {
            "model_id": resolved_model_id,
            "model_name": resolved_model_name,
            "model_artifact_id": artifact_id,
            "model_output_index": output_index,
        }

    async def confirm_existing_species(
        *,
        target=detection,
        confirm_expected: str | None = expected_category_name,
        confirm_model_id: str | None = None,
    ) -> dict:
        target_species = target.display_name
        before = await read_before_decision(db, repo, event_id) if record_undo else None
        if not await repo.confirm_manual_species_tag(
            frigate_event=event_id,
            expected_category_name=confirm_expected,
            classification_model_id=confirm_model_id,
        ):
            await db.rollback()
            raise await _identification_changed(repo, event_id, lang)
        after = await repo.read_decision_state(event_id) if record_undo else None
        await db.commit()
        from app.services.capture_diagnostics_service import capture_diagnostics_service

        await capture_diagnostics_service.record_step(
            "bird",
            event_id,
            stage="owner_action",
            status="ok",
            title="Owner confirmed species",
            summary=f"Confirmed {target_species or new_species}",
            data={"action": "confirm", "species": target_species or new_species, "model_id": confirm_model_id},
            db=db,
        )
        invalidate_review_queue_cache()
        undo_token = record_decision(event_id=event_id, kind="confirm", before=before, after=after)

        refreshed_detection = await repo.get_by_frigate_event(event_id)
        payload_source = refreshed_detection or target
        await _follow_hold_decision(repo, refreshed_detection, was_held=was_held)
        await broadcaster.broadcast(
            {
                "type": "detection_updated",
                "data": _detection_updated_payload(
                    payload_source,
                    overrides={"manual_tagged": True},
                ),
            }
        )
        return {
            "status": "unchanged",
            "event_id": event_id,
            "species": target_species or new_species,
            "old_species": target_species,
            "new_species": target_species or new_species,
            "category_name": target.category_name,
            "scientific_name": target.scientific_name,
            "common_name": target.common_name,
            "taxa_id": target.taxa_id,
            "manual_tagged": True,
            **_provenance_fields(payload_source),
            "undo_token": undo_token,
        }

    shown_stands = _shown_identification_stands(detection, expected_category_name)
    unknown_labels = {
        *(label.lower() for label in settings.classification.unknown_bird_labels),
        "unknown bird",
    }
    normalized_label = "Unknown Bird" if new_species.lower() in unknown_labels else new_species
    is_unknown_or_hidden = normalized_label == "Unknown Bird" or should_hide_species_label(normalized_label)
    applied_model_id = None if is_unknown_or_hidden else requested_model_id

    if _normalize_species_name(old_species) == _normalize_species_name(new_species):
        if not shown_stands and is_unknown_or_hidden:
            raise await _identification_changed(repo, event_id, lang)
        return await confirm_existing_species(
            confirm_expected=expected_category_name if shown_stands else detection.category_name,
            confirm_model_id=applied_model_id,
        )

    if normalized_label != "Unknown Bird" and should_hide_species_label(normalized_label):
        if not shown_stands:
            raise await _identification_changed(repo, event_id, lang)
        raise HTTPException(
            status_code=400,
            detail="Manual tags must target a specific species name",
        )

    resolved_aliases = await repo.resolve_species_aliases(new_species, language=lang)
    merged_aliases = _merge_species_aliases(resolved_aliases, prefetched_taxonomy)
    if _manual_update_is_alias_noop(detection, new_species, merged_aliases):
        if not shown_stands and is_unknown_or_hidden:
            raise await _identification_changed(repo, event_id, lang)
        log.info(
            "Manual tag request resolved to existing species alias",
            event_id=event_id,
            old_species=old_species,
            requested_species=new_species,
            scientific_name=merged_aliases.get("scientific_name"),
            taxa_id=merged_aliases.get("taxa_id"),
        )
        return await confirm_existing_species(
            confirm_expected=expected_category_name if shown_stands else detection.category_name,
            confirm_model_id=applied_model_id,
        )

    # Refuse stale updates before audio correlation or DB writes unless the owner picked the
    # same species the detection now holds (#1232).
    if not shown_stands:
        raise await _identification_changed(repo, event_id, lang)

    taxonomy = prefetched_taxonomy if normalized_label != "Unknown Bird" else {}

    # A name nothing resolves stays the capture's label, without a scientific name (#1166).
    sci_name = taxonomy.get("scientific_name") or resolved_aliases.get("scientific_name")
    com_name = taxonomy.get("common_name") or resolved_aliases.get("common_name")
    t_id = taxonomy.get("taxa_id") if taxonomy.get("taxa_id") is not None else resolved_aliases.get("taxa_id")

    if not sci_name or not com_name or t_id is None:
        canonical_cache_names = await repo.get_taxonomy_names(sci_name or normalized_label)
        if canonical_cache_names.get("scientific_name"):
            sci_name = canonical_cache_names["scientific_name"]
        if not com_name and canonical_cache_names.get("common_name"):
            com_name = canonical_cache_names["common_name"]
        if t_id is None and canonical_cache_names.get("taxa_id") is not None:
            t_id = canonical_cache_names["taxa_id"]

    # Guard: prevent tagging a detection as a species on the blocked list
    if is_blocked_species(
        blocked_labels=settings.classification.blocked_labels,
        blocked_species=getattr(settings.classification, "blocked_species", []),
        label=new_species,
        scientific_name=sci_name,
        common_name=com_name,
        taxa_id=t_id,
    ):
        raise HTTPException(
            status_code=422, detail="This species is on your blocked labels list. Remove it from the blocklist first."
        )

    stored_category_name = sci_name or normalized_label
    stored_display_name = stored_category_name
    if settings.classification.display_common_names and com_name:
        stored_display_name = com_name
    elif not settings.classification.display_common_names and sci_name:
        stored_display_name = sci_name

    try:
        audio_confirmed, audio_species, audio_score = await audio_service.correlate_species(
            target_time=detection.detection_time,
            species_name=sci_name or normalized_label,
            camera_name=detection.camera_name,
            taxonomy={"scientific_name": sci_name, "common_name": com_name},
        )
    except Exception as exc:
        log.warning(
            "Audio re-correlation failed during manual tag update; continuing without audio confirmation",
            event_id=event_id,
            requested_species=new_species,
            scientific_name=sci_name,
            error=safe_error_message(exc),
        )
        audio_confirmed, audio_species, audio_score = False, None, None

    detection.display_name = stored_display_name
    detection.category_name = stored_category_name
    detection.scientific_name = sci_name
    detection.common_name = com_name
    detection.taxa_id = t_id

    # A correction changes which bird this is, so its catalogue identity has to
    # change with it. Resolving off the loop: the resolver reads its own
    # database. An unresolvable name records no identity rather than keeping
    # the previous species' one (#360).
    corrected_species_id = None
    if sci_name:
        try:
            from app.services.species_catalog_resolver import species_catalog_resolver

            corrected_species_id, _reason = await asyncio.to_thread(
                species_catalog_resolver.resolve_scientific_name, sci_name
            )
        except Exception as exc:  # pragma: no cover - identity stays unknown
            log.warning(
                "Could not resolve corrected species identity", error=safe_error_message(exc), event_id=event_id
            )

    before = await read_before_decision(db, repo, event_id) if record_undo else None
    written = await repo.apply_manual_species_tag(
        expected_category_name=expected_category_name,
        frigate_event=event_id,
        display_name=stored_display_name,
        category_name=stored_category_name,
        scientific_name=sci_name,
        common_name=com_name,
        taxa_id=t_id,
        audio_confirmed=audio_confirmed,
        audio_species=audio_species,
        audio_score=audio_score,
        species_id=corrected_species_id,
        classification_model_id=applied_model_id,
    )
    if not written:
        await db.rollback()
        current = await repo.get_by_frigate_event(event_id)
        resolved_target = _merge_species_aliases(
            merged_aliases,
            {"scientific_name": sci_name, "common_name": com_name, "taxa_id": t_id},
        )
        if (
            current is not None
            and not is_unknown_or_hidden
            and (
                _normalize_species_name(current.display_name) == _normalize_species_name(new_species)
                or _manual_update_is_alias_noop(current, new_species, resolved_target)
            )
        ):
            return await confirm_existing_species(
                target=current,
                confirm_expected=current.category_name,
                confirm_model_id=applied_model_id,
            )
        raise await _identification_changed(repo, event_id, lang)

    model_id = _get_active_model_id_for_feedback()
    predicted_label = (old_category_name or old_species or "").strip()
    corrected_label = (stored_category_name or stored_display_name or "").strip()
    if (
        predicted_label
        and corrected_label
        and predicted_label != corrected_label
        and not (detection.classification_input and detection.classification_input.is_whole_view)
    ):
        await repo.insert_classification_feedback(
            frigate_event=event_id,
            camera_name=detection.camera_name,
            model_id=model_id,
            predicted_label=predicted_label,
            corrected_label=corrected_label,
            predicted_score=old_score,
            source="manual_tag",
        )
    after = await repo.read_decision_state(event_id) if record_undo else None
    await db.commit()
    from app.services.capture_diagnostics_service import capture_diagnostics_service

    await capture_diagnostics_service.record_step(
        "bird",
        event_id,
        stage="owner_action",
        status="ok",
        title="Owner renamed species",
        summary=f"Changed {old_species or 'unknown'} to {stored_display_name}",
        data={
            "action": "rename",
            "old_species": old_species,
            "new_species": stored_display_name,
            "scientific_name": sci_name,
            "model_id": applied_model_id,
        },
        db=db,
    )
    undo_token = record_decision(event_id=event_id, kind="identify", before=before, after=after)

    log.info(
        "Manually updated detection species",
        event_id=event_id,
        old_species=old_species,
        new_species=stored_display_name,
        requested_species=new_species,
        scientific=sci_name,
        audio_confirmed=audio_confirmed,
        audio_species=audio_species,
    )

    refreshed_detection = await repo.get_by_frigate_event(event_id)
    payload_source = refreshed_detection or detection
    await _follow_hold_decision(repo, refreshed_detection, was_held=was_held, renamed_by_owner=True)
    invalidate_review_queue_cache()
    await broadcaster.broadcast(
        {
            "type": "detection_updated",
            "data": _detection_updated_payload(
                payload_source,
                overrides={
                    "display_name": stored_display_name,
                    "manual_tagged": True,
                    "audio_confirmed": audio_confirmed,
                    "audio_species": audio_species,
                    "audio_score": audio_score,
                    "scientific_name": sci_name,
                    "common_name": com_name,
                    "taxa_id": t_id,
                },
            ),
        }
    )

    return {
        "status": "updated",
        "event_id": event_id,
        "old_species": old_species,
        "new_species": stored_display_name,
        "category_name": stored_category_name,
        "scientific_name": sci_name,
        "common_name": com_name,
        "taxa_id": t_id,
        "manual_tagged": True,
        **_provenance_fields(payload_source),
        "undo_token": undo_token,
    }


def _resolve_catalogue_language_name(scientific_name: str, lang: str) -> str | None:
    """Offline fallback to the bundled species catalogue when no iNaturalist translation is available."""
    from app.services.species_catalog_resolver import species_catalog_resolver
    from app.services.species_names import species_name_lookup

    species_id, status = species_catalog_resolver.resolve_scientific_name(scientific_name)
    if status != "resolved" or species_id is None:
        return None
    entry = species_name_lookup.language_names([species_id], language=lang).get(species_id)
    return entry.in_language if entry and entry.in_language else None


async def _localize_manual_tag_result(result: dict, lang: str) -> dict:
    """Localize `common_name` for the request language without holding a pooled DB connection."""
    taxa_id = result.get("taxa_id")
    scientific_name = result.get("scientific_name")
    if not taxa_id and not scientific_name:
        return result

    resolved_common: str | None = None
    if taxa_id:
        if lang != "en":
            resolved_common = await taxonomy_service.get_localized_common_name(int(taxa_id), lang)
        else:
            resolved_common = await taxonomy_service.get_canonical_english_name(int(taxa_id))

    if not resolved_common and lang != "en" and scientific_name:
        try:
            resolved_common = await asyncio.to_thread(_resolve_catalogue_language_name, str(scientific_name), lang)
        except Exception as exc:  # pragma: no cover - catalogue is optional
            log.debug(
                "Species catalogue localization fallback failed",
                scientific_name=scientific_name,
                lang=lang,
                error=safe_error_message(exc),
            )

    if resolved_common:
        result["common_name"] = resolved_common
    return result


async def _photo_follows_species(result: dict, requested_species: str) -> bool:
    """Move an uploaded video's photo to the bird its corrected species names.

    Runs after the request's database connection is released: it reads its own draft row and may
    decode a frame from the upload, which must not hold a pooled connection meanwhile.
    """
    event_id = str(result.get("event_id") or "")
    if result.get("status") != "updated" or not event_id.startswith("manual_"):
        return False
    from app.services.manual_observation_service import manual_observation_service

    try:
        return await manual_observation_service.follow_species(
            event_id,
            [requested_species, result.get("new_species"), result.get("scientific_name"), result.get("common_name")],
        )
    except Exception as exc:
        # The correction is already saved; a photo that cannot follow keeps the previous one.
        log.warning(
            "Uploaded video photo did not follow the corrected species",
            event_id=event_id,
            error=safe_error_message(exc),
        )
        return False


@router.post(
    "/events/{event_id}/reclassify",
    response_model=ReclassifyResponse,
    response_model_exclude_none=True,
)
async def reclassify_event(
    event_id: str,
    request: Request,
    strategy: Literal["snapshot", "video"] = Query("snapshot", description="Classification strategy"),
    auth: AuthContext = Depends(require_owner),
):
    """
    Re-run the classifier on an existing detection.

    Can use either a single snapshot or a video clip (Temporal Ensemble).
    """
    lang = get_user_language(request)

    # Read the detection, then release the connection. What follows fetches the
    # event and snapshot from Frigate and runs model inference, none of which
    # needs a connection — and `apply_video_result` below acquires its own. A
    # request holding one here while waiting for a second is how concurrent
    # reclassifications deadlocked a five-connection pool.
    async with get_db() as db:
        detection = await DetectionRepository(db).get_by_frigate_event(event_id)

        if not detection:
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.detection_not_found", lang=lang))

    old_species = detection.display_name

    # Temporal reclassification is always owned by the canonical bounded
    # video queue. Returning immediately avoids reverse-proxy timeouts and
    # client-disconnect orphan work; the Jobs API and SSE stream carry
    # durable progress/completion. The queue deduplicates this event across
    # live, maintenance, backfill, and manual callers.
    if strategy == "video":
        queue_state = await auto_video_classifier.queue_classification(
            event_id,
            detection.camera_name,
            skip_delay=True,
            fallback_to_snapshot=True,
            source="manual",
            requested_for=OwnerRequestIdentity.of(detection),
        )
        if queue_state == "blocked":
            raise HTTPException(
                status_code=503,
                detail=i18n_service.translate("errors.events.video_analysis_paused", lang=lang),
            )
        if queue_state == "full":
            raise HTTPException(
                status_code=503,
                detail=i18n_service.translate("errors.events.video_analysis_capacity", lang=lang),
            )
        return ReclassifyResponse(
            status="queued",
            queue_state="duplicate" if queue_state == "duplicate" else "queued",
            event_id=event_id,
            old_species=old_species,
            new_species=detection.display_name,
            new_score=detection.score,
            updated=False,
            actual_strategy="video",
        )

    classifier = get_classifier()
    started_reclassification = False
    completion_broadcasted = False

    async def broadcast_reclassification_started(mode: Literal["snapshot", "video"]) -> None:
        nonlocal started_reclassification
        started_reclassification = True
        await broadcaster.broadcast(
            {"type": "reclassification_started", "data": {"event_id": event_id, "strategy": mode}}
        )

    async def broadcast_reclassification_completed(
        results_payload: list,
        outcome: Literal["success", "no_result"],
        reason: str | None = None,
        display_name: str | None = None,
        saved_detection: object | None = None,
    ) -> None:
        nonlocal completion_broadcasted
        if completion_broadcasted:
            return
        completion_broadcasted = True
        named_results = await with_label_names(results_payload)
        data: dict = {
            "event_id": event_id,
            "results": named_results,
            "outcome": outcome,
        }
        if reason:
            data["reason"] = reason
        if display_name:
            data["display_name"] = display_name
        if saved_detection is not None:
            display_name_names = await resolve_detection_label_names(
                saved_detection,
                named_results=named_results,
                db_factory=get_db,
            )
            if display_name_names:
                data["display_name_names"] = display_name_names
        await broadcaster.broadcast({"type": "reclassification_completed", "data": data})

    async def broadcast_reclassification_failed(error: str) -> None:
        nonlocal completion_broadcasted
        if completion_broadcasted:
            return
        completion_broadcasted = True
        await broadcaster.broadcast({"type": "reclassification_failed", "data": {"event_id": event_id, "error": error}})

    try:
        # Snapshot work remains synchronous because it is bounded to one
        # image. Video work returned above and is exclusively queue-owned.
        event_data, _event_error = await frigate_client.get_event_with_error(event_id, timeout=8.0)
        effective_strategy: Literal["snapshot", "video"] = "snapshot"
        results = []

        if effective_strategy == "snapshot":
            await broadcast_reclassification_started("snapshot")

            snapshot_data, snapshot_provenance = await load_snapshot_classification_input(
                event_id,
                event_data=event_data,
                media_cache_service=media_cache,
                frigate_client_service=frigate_client,
            )
            if not snapshot_data:
                raise HTTPException(
                    status_code=502, detail=i18n_service.translate("errors.events.snapshot_fetch_failed", lang)
                )

            image = await asyncio.to_thread(decode_image_bytes, snapshot_data)
            results = await classifier.classify_async(
                image,
                camera_name=detection.camera_name,
                input_context=build_snapshot_classification_input_context(
                    event_id=event_id,
                    event_data=event_data,
                    provenance=snapshot_provenance,
                    snapshot_data=snapshot_data,
                ),
            )
            for result in results:
                if isinstance(result, dict):
                    result.setdefault("input_source", snapshot_provenance.input_source)

        if not results:
            log.info(
                "Reclassification completed without a confident result; preserving existing identification",
                event_id=event_id,
                strategy=effective_strategy,
            )
            await broadcast_reclassification_completed([], "no_result", "no_confident_result")
            return ReclassifyResponse(
                status="no_result",
                reason="no_confident_result",
                event_id=event_id,
                old_species=old_species,
                new_species=detection.display_name,
                new_score=detection.score,
                updated=False,
                actual_strategy=effective_strategy,
            )

        # Apply the result via DetectionService to ensure consistent logic (Unknown Bird relabeling, audio, etc)
        from app.services.detection_service import DetectionService

        svc = DetectionService(classifier)
        selection = svc.select_manual_reclassification(results, event_id)
        _reason = None
        if isinstance(selection, tuple) and len(selection) == 2:
            top, _reason = selection
        else:
            top = results[0]
        if not top:
            log.info(
                "Reclassification candidates were filtered; preserving existing identification",
                event_id=event_id,
                strategy=effective_strategy,
                reason=_reason,
            )
            terminal_reason = _reason or "no_confident_result"
            await broadcast_reclassification_completed(
                [],
                "no_result",
                terminal_reason,
            )
            return ReclassifyResponse(
                status="no_result",
                reason=terminal_reason,
                event_id=event_id,
                old_species=old_species,
                new_species=detection.display_name,
                new_score=detection.score,
                updated=False,
                actual_strategy=effective_strategy,
            )
        applied = await svc.apply_video_result(
            frigate_event=event_id,
            video_label=top["label"],
            video_score=top["score"],
            video_index=top["index"],
            manual_tagged=True,
            requested_for=OwnerRequestIdentity.of(detection),
            persist_video_result=False,
            video_provider=top.get("inference_provider"),
            video_backend=top.get("inference_backend"),
            video_model_id=top.get("model_id"),
            video_model_sha256=top.get("model_sha256"),
            video_input_source=top.get("input_source"),
            input_evidence=classification_evidence(top),
            **({"admission_candidates": top["admission_candidates"]} if top.get("admission_candidates") else {}),
            **({"range_fallback": top["range_fallback"]} if top.get("range_fallback") else {}),
        )

        from app.services.detection_service import NonBirdSaveRejection

        if applied is False or isinstance(applied, NonBirdSaveRejection):
            rejection_reason = "non_bird" if isinstance(applied, NonBirdSaveRejection) else "no_confident_result"
            await broadcast_reclassification_completed([], "no_result", rejection_reason)
            # The owner may have named the visit while the photo was being read.
            async with get_db() as db:
                detection = await DetectionRepository(db).get_by_frigate_event(event_id) or detection
            return ReclassifyResponse(
                status="no_result",
                reason=rejection_reason,
                event_id=event_id,
                old_species=old_species,
                new_species=detection.display_name,
                new_score=detection.score,
                updated=False,
                actual_strategy=effective_strategy,
            )

        # Re-fetch updated detection for the response
        async with get_db() as db:
            updated_detection = await DetectionRepository(db).get_by_frigate_event(event_id)
        if not updated_detection:
            updated_detection = detection  # Fallback

        notification_display_name = await resolve_notification_display_name(
            updated_detection,
            db_factory=get_db,
        )
        invalidate_review_queue_cache()
        await broadcast_reclassification_completed(
            chosen_first(top, results),
            "success",
            display_name=notification_display_name,
            saved_detection=updated_detection,
        )
        return ReclassifyResponse(
            status="success",
            event_id=event_id,
            old_species=old_species,
            new_species=updated_detection.display_name,
            new_score=updated_detection.score,
            updated=True,
            actual_strategy=effective_strategy,
        )
    except HTTPException as exc:
        if started_reclassification and not completion_broadcasted:
            await broadcast_reclassification_failed(str(exc.detail))
        raise
    except Exception as exc:
        if started_reclassification and not completion_broadcasted:
            await broadcast_reclassification_failed("reclassification_failed")
        log.error(
            "Unexpected reclassification failure",
            event_id=event_id,
            strategy=strategy,
            error=safe_error_message(exc),
            exc_info=True,
        )
        raise HTTPException(
            status_code=500, detail=i18n_service.translate("errors.events.reclassification_failed", lang)
        ) from exc


class SecondOpinionRequest(BaseModel):
    model_id: Optional[str] = Field(
        default=None,
        max_length=128,
        description="Optional installed bird model id override; defaults to settings.classification.secondary_model_id",
    )


class SecondOpinionCandidate(BaseModel):
    label: str
    display_name: str
    scientific_name: Optional[str] = None
    common_name: Optional[str] = None
    taxa_id: Optional[int] = None
    score: float


class SecondOpinionResponse(BaseModel):
    event_id: str
    model_id: str
    model_name: str
    runtime: Optional[str] = None
    provider: Optional[str] = None
    latency_ms: int
    cold_start: bool = False
    agrees: bool
    current_species: str
    candidates: list[SecondOpinionCandidate]


async def _enrich_second_opinion_candidate(
    raw_label: str,
    score: float,
    *,
    lang: str,
) -> tuple[SecondOpinionCandidate, SecondOpinionCandidateIdentity]:
    from app.utils.canonical_species import rewrite_label

    label = str(raw_label or "").strip()
    lookup_name = rewrite_label(label) or label
    scientific_name: Optional[str] = None
    common_name: Optional[str] = None
    taxa_id: Optional[int] = None
    species_id: Optional[int] = None

    if lookup_name and not should_hide_species_label(lookup_name):
        try:
            taxonomy = await taxonomy_service.get_names(lookup_name)
        except Exception as exc:
            log.debug(
                "Second-opinion taxonomy lookup failed",
                label=label,
                error=safe_error_message(exc),
            )
            taxonomy = None
        if isinstance(taxonomy, dict):
            scientific_name = taxonomy.get("scientific_name") or None
            common_name = taxonomy.get("common_name") or None
            raw_taxa = taxonomy.get("taxa_id")
            if raw_taxa is not None:
                try:
                    taxa_id = int(raw_taxa)
                except (TypeError, ValueError):
                    taxa_id = None

        if taxa_id is not None:
            try:
                if lang != "en":
                    localized = await taxonomy_service.get_localized_common_name(taxa_id, lang)
                else:
                    localized = await taxonomy_service.get_canonical_english_name(taxa_id)
                if localized:
                    common_name = localized
            except Exception as exc:
                log.debug(
                    "Second-opinion common name localization failed",
                    taxa_id=taxa_id,
                    lang=lang,
                    error=safe_error_message(exc),
                )
        if not common_name and lang != "en" and scientific_name:
            try:
                catalogue_name = await asyncio.to_thread(_resolve_catalogue_language_name, scientific_name, lang)
                if catalogue_name:
                    common_name = catalogue_name
            except Exception:
                pass
        if scientific_name:
            try:
                from app.services.species_catalog_resolver import species_catalog_resolver

                resolved_species_id, status = await asyncio.to_thread(
                    species_catalog_resolver.resolve_scientific_name, scientific_name
                )
                if status == "resolved" and resolved_species_id is not None:
                    species_id = int(resolved_species_id)
            except Exception:
                pass

    public_fields = user_facing_species_fields(
        display_name=common_name or scientific_name or label,
        category_name=label,
        scientific_name=scientific_name,
        common_name=common_name,
        taxa_id=taxa_id,
    )
    display_name = str(public_fields["display_name"] or label)
    final_scientific = public_fields["scientific_name"] if isinstance(public_fields["scientific_name"], str) else None
    final_common = public_fields["common_name"] if isinstance(public_fields["common_name"], str) else None
    final_taxa_id = public_fields["taxa_id"] if isinstance(public_fields["taxa_id"], int) else None

    candidate = SecondOpinionCandidate(
        label=label,
        display_name=display_name,
        scientific_name=final_scientific,
        common_name=final_common,
        taxa_id=final_taxa_id,
        score=float(score),
    )
    identity = SecondOpinionCandidateIdentity(
        label=label,
        display_name=display_name,
        scientific_name=final_scientific,
        common_name=final_common,
        taxa_id=final_taxa_id,
        species_id=species_id,
    )
    return candidate, identity


async def _localized_current_species_label(detection, *, lang: str) -> str:
    common_name = detection.common_name
    if detection.taxa_id is not None:
        try:
            if lang != "en":
                localized = await taxonomy_service.get_localized_common_name(int(detection.taxa_id), lang)
            else:
                localized = await taxonomy_service.get_canonical_english_name(int(detection.taxa_id))
            if localized:
                common_name = localized
        except Exception:
            pass
    elif lang != "en" and detection.scientific_name:
        try:
            catalogue_name = await asyncio.to_thread(_resolve_catalogue_language_name, detection.scientific_name, lang)
            if catalogue_name:
                common_name = catalogue_name
        except Exception:
            pass

    public_fields = user_facing_species_fields(
        display_name=common_name or detection.display_name,
        category_name=detection.category_name,
        scientific_name=detection.scientific_name,
        common_name=common_name,
        taxa_id=detection.taxa_id,
    )
    return str(public_fields["display_name"] or detection.display_name)


def _emit_second_opinion_stage(
    on_stage: Callable[[str, bool | None], None] | None,
    stage: str,
    warm: bool | None = None,
) -> None:
    if on_stage is None:
        return
    try:
        on_stage(stage, warm)
    except Exception:
        pass


async def _execute_second_opinion(
    detection,
    *,
    event_id: str,
    requested_model_id: str | None,
    lang: str,
    on_stage: Callable[[str, bool | None], None] | None = None,
) -> SecondOpinionResponse:
    _emit_second_opinion_stage(on_stage, "preparing", None)

    is_frigate = getattr(detection, "observation_source", "frigate") == "frigate"
    if is_frigate:
        event_data, _event_error = await frigate_client.get_event_with_error(event_id, timeout=8.0)
    else:
        event_data = None
    snapshot_data, snapshot_provenance = await load_snapshot_classification_input(
        event_id,
        event_data=event_data,
        media_cache_service=media_cache,
        frigate_client_service=frigate_client,
        allow_frigate_fallback=is_frigate,
    )
    if not snapshot_data:
        raise HTTPException(
            status_code=502,
            detail=i18n_service.translate("errors.events.snapshot_fetch_failed", lang),
        )

    try:
        image = await asyncio.to_thread(decode_image_bytes, snapshot_data)
    except Exception as exc:
        log.warning("Second-opinion snapshot decode failed", event_id=event_id, error=safe_error_message(exc))
        raise HTTPException(
            status_code=502,
            detail=i18n_service.translate("errors.events.snapshot_fetch_failed", lang),
        ) from exc
    input_context = build_snapshot_classification_input_context(
        event_id=event_id,
        event_data=event_data,
        provenance=snapshot_provenance,
        snapshot_data=snapshot_data,
    )

    def _on_service_stage(stage: str, warm: bool) -> None:
        _emit_second_opinion_stage(on_stage, stage, warm)

    try:
        run_result = await second_opinion_service.classify(
            image,
            model_id=requested_model_id,
            camera_name=detection.camera_name,
            input_context=input_context,
            on_stage=_on_service_stage if on_stage is not None else None,
        )
    except SecondOpinionConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SecondOpinionModelNotInstalledError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except SecondOpinionInferenceError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    _emit_second_opinion_stage(on_stage, "comparing", None)

    from app.utils.canonical_species import rewrite_label

    sorted_raw = sorted(
        (
            item
            for item in run_result.results
            if isinstance(item, dict)
            and item.get("label")
            and not should_hide_species_label(str(item.get("label") or ""))
            and not should_hide_species_label(
                rewrite_label(str(item.get("label") or "")) or str(item.get("label") or "")
            )
        ),
        key=lambda item: float(item.get("score") or 0.0),
        reverse=True,
    )

    candidates: list[SecondOpinionCandidate] = []
    candidate_identities: list[SecondOpinionCandidateIdentity] = []
    seen_species_keys: set[str] = set()
    for raw_item in sorted_raw:
        if len(candidates) >= 3:
            break
        candidate, identity = await _enrich_second_opinion_candidate(
            str(raw_item.get("label") or ""),
            float(raw_item.get("score") or 0.0),
            lang=lang,
        )
        if should_hide_species_label(candidate.display_name):
            continue
        if identity.species_id is not None:
            dedupe_key = f"species:{identity.species_id}"
        elif identity.taxa_id is not None:
            dedupe_key = f"taxon:{identity.taxa_id}"
        elif identity.scientific_name:
            dedupe_key = f"sci:{identity.scientific_name.strip().lower()}"
        else:
            dedupe_key = f"disp:{candidate.display_name.strip().lower()}"
        if dedupe_key in seen_species_keys:
            continue
        seen_species_keys.add(dedupe_key)
        candidates.append(candidate)
        candidate_identities.append(identity)

    subject = SecondOpinionSubject(
        display_name=detection.display_name,
        category_name=detection.category_name,
        scientific_name=detection.scientific_name,
        common_name=detection.common_name,
        taxa_id=detection.taxa_id,
        species_id=getattr(detection, "species_id", None),
    )
    agrees = top_candidate_agrees(subject, candidate_identities)
    current_species = await _localized_current_species_label(detection, lang=lang)

    from app.services.capture_diagnostics_service import capture_diagnostics_service

    await capture_diagnostics_service.record_step(
        "bird",
        event_id,
        stage="second_opinion",
        status="ok",
        title="Second-opinion classification completed",
        summary=f"{run_result.model_name} ({'agrees' if agrees else 'disagrees'})",
        duration_ms=float(run_result.latency_ms),
        data={
            "model_id": run_result.model_id,
            "model_name": run_result.model_name,
            "runtime": run_result.runtime,
            "provider": run_result.provider,
            "cold_start": run_result.cold_start,
            "agrees": agrees,
            "top_candidates": [
                {"display_name": c.display_name, "scientific_name": c.scientific_name, "score": c.score}
                for c in candidates
            ],
        },
    )

    return SecondOpinionResponse(
        event_id=event_id,
        model_id=run_result.model_id,
        model_name=run_result.model_name,
        runtime=run_result.runtime,
        provider=run_result.provider,
        latency_ms=run_result.latency_ms,
        cold_start=run_result.cold_start,
        agrees=agrees,
        current_species=current_species,
        candidates=candidates,
    )


@router.post(
    "/events/{event_id}/second-opinion",
    response_model=SecondOpinionResponse,
)
async def second_opinion_event(
    event_id: str,
    request: Request,
    model_id: Optional[str] = Query(
        default=None,
        max_length=128,
        description="Optional installed bird model id override",
    ),
    body: Optional[SecondOpinionRequest] = Body(default=None),
    auth: AuthContext = Depends(require_owner),
) -> SecondOpinionResponse | StreamingResponse:
    """Run an on-demand second-opinion bird model on a capture's snapshot without mutating it. Owner only."""
    lang = get_user_language(request)

    async with get_db() as db:
        detection = await DetectionRepository(db).get_by_frigate_event(event_id)
        if not detection:
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.detection_not_found", lang=lang))

    requested_model_id = (body.model_id if body and body.model_id is not None else None) or model_id
    if not requested_model_id and not (settings.classification.secondary_model_id or "").strip():
        raise HTTPException(
            status_code=400,
            detail="No second-opinion model is configured. Choose one in Settings under Models.",
        )

    accept_header = (request.headers.get("accept") or "").lower()
    if "application/x-ndjson" not in accept_header:
        return await _execute_second_opinion(
            detection,
            event_id=event_id,
            requested_model_id=requested_model_id,
            lang=lang,
        )

    queue: asyncio.Queue[str | None] = asyncio.Queue()

    def _push_frame(payload: dict[str, object]) -> None:
        queue.put_nowait(json.dumps(payload, separators=(",", ":")) + "\n")

    def _on_stage(stage: str, warm: bool | None) -> None:
        frame: dict[str, object] = {"type": "stage", "stage": stage}
        if warm is not None:
            frame["warm"] = warm
        _push_frame(frame)

    async def _run() -> None:
        try:
            response = await _execute_second_opinion(
                detection,
                event_id=event_id,
                requested_model_id=requested_model_id,
                lang=lang,
                on_stage=_on_stage,
            )
            _push_frame({"type": "result", "data": response.model_dump(mode="json")})
        except HTTPException as exc:
            _push_frame({"type": "error", "status": exc.status_code, "detail": exc.detail})
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning(
                "Second-opinion streaming run failed unexpectedly",
                event_id=event_id,
                error=safe_error_message(exc),
            )
            _push_frame(
                {
                    "type": "error",
                    "status": 503,
                    "detail": "The second-opinion model could not finish checking this photograph. Try again in a moment.",
                }
            )
        finally:
            queue.put_nowait(None)

    async def _stream() -> AsyncIterator[str]:
        task = asyncio.create_task(_run())
        try:
            while True:
                try:
                    line = await asyncio.wait_for(queue.get(), timeout=0.25)
                except TimeoutError:
                    if await request.is_disconnected():
                        break
                    continue
                if line is None:
                    break
                yield line
        finally:
            if not task.done():
                task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    return StreamingResponse(
        _stream(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.patch("/events/bulk/manual-tag", response_model=BulkManualTagResponse)
async def bulk_manual_tag_events(
    update_request: BulkManualTagRequest, request: Request, auth: AuthContext = Depends(require_owner)
):
    lang = get_user_language(request)
    requested_ids = []
    seen_ids = set()
    for raw_event_id in update_request.event_ids:
        event_id = str(raw_event_id or "").strip()
        if not event_id or event_id in seen_ids:
            continue
        seen_ids.add(event_id)
        requested_ids.append(event_id)

    if not requested_ids:
        raise HTTPException(status_code=400, detail="No valid event IDs supplied")

    updated_event_ids: list[str] = []
    unchanged_event_ids: list[str] = []
    missing_event_ids: list[str] = []
    failed_event_ids: list[str] = []
    last_new_species: str | None = None
    taxonomy_lookup_cache: dict[str, dict] = {}

    for event_id in requested_ids:
        try:
            prefetched_taxonomy = await _prefetch_manual_tag_taxonomy(
                event_id, update_request.display_name, lang, taxonomy_lookup_cache
            )
            async with get_db() as db:
                repo = DetectionRepository(db)
                detection = await repo.get_by_frigate_event(event_id)
                if not detection:
                    missing_event_ids.append(event_id)
                    continue
                result = await _apply_manual_tag_update(
                    db=db,
                    repo=repo,
                    detection=detection,
                    requested_species=update_request.display_name,
                    lang=lang,
                    prefetched_taxonomy=prefetched_taxonomy,
                )
        except Exception as exc:
            failed_event_ids.append(event_id)
            log.error(
                "Bulk manual tag update failed for event",
                event_id=event_id,
                requested_species=update_request.display_name,
                error=safe_error_message(exc),
                exc_info=True,
            )
            continue
        if result.get("status") == "updated":
            updated_event_ids.append(event_id)
            last_new_species = result.get("new_species") or last_new_species
            await _photo_follows_species(result, update_request.display_name)
        else:
            unchanged_event_ids.append(event_id)
            last_new_species = result.get("new_species") or last_new_species

    status = (
        "updated"
        if updated_event_ids
        else ("unchanged" if unchanged_event_ids else ("failed" if failed_event_ids else "missing"))
    )
    return BulkManualTagResponse(
        status=status,
        requested_count=len(requested_ids),
        updated_count=len(updated_event_ids),
        unchanged_count=len(unchanged_event_ids),
        missing_count=len(missing_event_ids),
        failed_count=len(failed_event_ids),
        updated_event_ids=updated_event_ids,
        unchanged_event_ids=unchanged_event_ids,
        missing_event_ids=missing_event_ids,
        failed_event_ids=failed_event_ids,
        new_species=last_new_species,
    )


@router.post("/events/bulk/delete", response_model=BulkDeleteResponse)
async def bulk_delete_events(body: BulkDeleteRequest, auth: AuthContext = Depends(require_owner)):
    """Delete multiple detections by Frigate event ID. Owner only."""
    requested_ids: list[str] = []
    seen_ids: set[str] = set()
    for raw_id in body.event_ids:
        event_id = str(raw_id or "").strip()
        if not event_id or event_id in seen_ids:
            continue
        seen_ids.add(event_id)
        requested_ids.append(event_id)

    if not requested_ids:
        raise HTTPException(status_code=400, detail="No valid event IDs supplied")

    deleted_event_ids: list[str] = []
    missing_event_ids: list[str] = []

    async with get_db() as db:
        repo = DetectionRepository(db)
        for event_id in requested_ids:
            await repo.lock_for_write()
            detection = await repo.get_by_frigate_event(event_id)
            if not detection:
                missing_event_ids.append(event_id)
                continue
            deleted = await repo.delete_by_frigate_event(event_id)
            if deleted:
                await archive_service.remove(event_id)
            if deleted:
                await broadcaster.broadcast(
                    {
                        "type": "detection_deleted",
                        "data": {
                            "frigate_event": event_id,
                            "timestamp": serialize_api_datetime(detection.detection_time),
                            "was_held": bool(detection.held_for_review),
                        },
                    }
                )
                deleted_event_ids.append(event_id)
            else:
                missing_event_ids.append(event_id)

    if deleted_event_ids:
        invalidate_review_queue_cache()
    return BulkDeleteResponse(
        deleted_count=len(deleted_event_ids),
        missing_count=len(missing_event_ids),
        deleted_event_ids=deleted_event_ids,
        missing_event_ids=missing_event_ids,
    )


@router.patch(
    "/events/{event_id}",
    response_model=ManualTagResponse,
    responses={
        409: {
            "model": IdentificationChangedResponse,
            "description": "The identification named in `expected_category_name` changed elsewhere; nothing was written.",
        }
    },
)
async def update_event(
    event_id: str, update_request: UpdateDetectionRequest, request: Request, auth: AuthContext = Depends(require_owner)
):
    """
    Manually update a detection's species name. Owner only.
    Use this to correct misidentifications.
    """
    lang = get_user_language(request)
    prefetched_taxonomy = await _prefetch_manual_tag_taxonomy(event_id, update_request.display_name, lang)
    async with get_db() as db:
        repo = DetectionRepository(db)
        detection = await repo.get_by_frigate_event(event_id)

        if not detection:
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.detection_not_found", lang))

        result = await _apply_manual_tag_update(
            db=db,
            repo=repo,
            detection=detection,
            requested_species=update_request.display_name,
            lang=lang,
            prefetched_taxonomy=prefetched_taxonomy,
            expected_category_name=update_request.expected_category_name,
            classification_model_id=update_request.model_id,
            record_undo=True,
        )
    result["photo_changed"] = await _photo_follows_species(result, update_request.display_name)
    result = await _localize_manual_tag_result(result, lang)
    if result["photo_changed"]:
        # Undo cannot put the uploaded video's photo back, so it does not offer to.
        decision_undo_ledger.discard(result["undo_token"])
        result["undo_token"] = None
    return result


class WildlifeClassification(BaseModel):
    """A single wildlife classification result."""

    label: str
    score: float
    index: int


class WildlifeClassifyResponse(BaseModel):
    """Response from wildlife classification."""

    status: str
    event_id: str
    classifications: List[WildlifeClassification]


@router.post("/events/{event_id}/classify-wildlife", response_model=WildlifeClassifyResponse)
async def classify_wildlife(event_id: str, request: Request, auth: AuthContext = Depends(require_owner)):
    """
    Classify a detection using the general wildlife model. Owner only.
    Fetches the snapshot from Frigate and runs it through the wildlife classifier.
    Does NOT update the database - user can manually tag if desired.
    """
    lang = get_user_language(request)
    # The connection is needed only to confirm the detection exists. The
    # snapshot fetch and the wildlife model run afterwards, without one.
    async with get_db() as db:
        detection = await DetectionRepository(db).get_by_frigate_event(event_id)

        if not detection:
            raise HTTPException(status_code=404, detail=i18n_service.translate("errors.detection_not_found", lang))

    # Fetch snapshot from Frigate using centralized client
    snapshot_data = await frigate_client.get_snapshot(event_id, crop=True, quality=95)
    if not snapshot_data:
        raise HTTPException(status_code=502, detail=i18n_service.translate("errors.events.snapshot_fetch_failed", lang))

    # Classify with wildlife model
    image = await asyncio.to_thread(decode_image_bytes, snapshot_data)
    classifier = get_classifier()
    results = await classifier.classify_wildlife_async(
        image,
        input_context={"is_cropped": True},
    )

    if not results:
        # Wildlife model not available or no results
        wildlife_status = classifier.get_wildlife_status()
        if not wildlife_status.get("enabled"):
            raise HTTPException(
                status_code=503, detail=i18n_service.translate("errors.events.wildlife_model_unavailable", lang)
            )
        raise HTTPException(status_code=500, detail=i18n_service.translate("errors.events.classification_failed", lang))

    classifications = [WildlifeClassification(label=r["label"], score=r["score"], index=r["index"]) for r in results]

    log.info(
        "Wildlife classification complete",
        event_id=event_id,
        top_result=results[0]["label"] if results else None,
        top_score=results[0]["score"] if results else None,
    )

    return WildlifeClassifyResponse(status="success", event_id=event_id, classifications=classifications)
