"""Shape stored bird detections into the API detection view for one viewer.

Which name a viewer reads in their language, which nearby audio they may hear
about and which owner-only fields a guest never receives are decided here
once, so the event list, visits and later the daily summary and species detail
cannot drift apart. Network work such as asking Frigate which clips exist
happens before this is called; the presenter only reads the history
connection it is given.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass

import aiosqlite

from app.config import settings
from app.models import ClassificationReading, DetectionBirdSummary, DetectionResponse
from app.repositories.audio_history_repository import AudioHistoryRepository
from app.repositories.bird_observation_repository import BirdObservationRepository
from app.repositories.detection_repository import Detection as StoredDetection
from app.services.frigate_event_check import EventAvailability
from app.services.species_catalog_resolver import species_catalog_resolver
from app.services.bird_summary_names import (
    name_summaries,
    reading_names,
    resolve_label_names,
    resolve_reading_names,
    summary_labels,
)
from app.services.taxonomy.taxonomy_service import taxonomy_service
from app.utils.audio_localization import localize_audio_detections, localize_audio_species_name
from app.utils.canonical_species import user_facing_species_fields
from app.utils.public_access import approximate_coordinate, hide_public_audio_fields, refresh_public_audio_fields

LOCALIZED_NAME_CONCURRENCY = 5


@dataclass(frozen=True)
class PresentationScope:
    """Who is looking, in which language."""

    language: str
    is_owner: bool
    include_reading_agreement: bool = False
    include_reading_names: bool = False

    @property
    def hides_camera_names(self) -> bool:
        return not self.is_owner and settings.public_access.enabled and not settings.public_access.show_camera_names


def video_classification_model_name(model_id: str | None) -> str | None:
    """A display name for the model that produced a classification.

    Falls back to the id itself when the registry does not know it. Returning
    nothing hid the model entirely on the detection card, which reads as "no
    model was involved" rather than "this model is no longer published" (§5).
    """
    normalized = str(model_id or "").strip()
    if not normalized:
        return None
    try:
        from app.services.model_manager import REMOTE_REGISTRY

        registry = list(REMOTE_REGISTRY)
    except Exception:
        return normalized

    model_meta = next((m for m in registry if m.get("id") == normalized), None)
    if model_meta:
        return str(model_meta.get("name") or "").strip() or normalized

    # A regional model is addressed as `parent/region`; the variant is nested
    # under its parent and carries no id of its own, so an exact match misses.
    if "/" in normalized:
        parent_id, _, region = normalized.partition("/")
        parent = next((m for m in registry if m.get("id") == parent_id), None)
        variant = dict((parent or {}).get("region_variants", {}).get(region) or {})
        if variant or parent:
            base = str(variant.get("name") or (parent or {}).get("name") or parent_id).strip()
            label = region.strip().upper()
            return f"{base} ({label})" if base and label else base or normalized

    return normalized


def detection_model_provenance(
    *,
    classification_model_id: str | None,
    model_artifact_id: int | None,
    model_output_index: int | None,
    resolve_artifact_model_id: Callable[[int], str | None] | None = None,
) -> tuple[str | None, str | None, int | None, int | None]:
    """Resolve the model that produced a detection's stored primary name (#1216).

    Prefers the explicit ``classification_model_id`` stored at classification time so
    custom or unregistered models keep their provenance, and falls back to the species
    catalogue's ``model_artifacts.registry_id`` for historical rows that only hold
    ``model_artifact_id``. Non-model rows (Frigate sublabel, audio, owner rename) carry
    neither and return all ``None``.
    """
    artifact_id = model_artifact_id if type(model_artifact_id) is int else None
    output_index = model_output_index if type(model_output_index) is int else None
    raw_model_id = str(classification_model_id or "").strip() or None
    if raw_model_id is None and artifact_id is not None:
        resolver = resolve_artifact_model_id or species_catalog_resolver.model_id_for_artifact_id
        resolved = resolver(artifact_id)
        raw_model_id = str(resolved or "").strip() or None
    if raw_model_id and raw_model_id.startswith("local:"):
        raw_model_id = raw_model_id[len("local:") :].strip() or None
    model_name = video_classification_model_name(raw_model_id) if raw_model_id else None
    return raw_model_id, model_name, artifact_id, output_index


@dataclass(frozen=True)
class PresentedNames:
    """The names one detection shows a viewer."""

    display_name: str
    category_name: str | None
    scientific_name: str | None
    common_name: str | None
    taxa_id: int | None
    audio_species: str | None


async def present_names(detection: StoredDetection, language: str, db: aiosqlite.Connection) -> PresentedNames:
    """Common name in the viewer's language, unknown labels folded, heard species named the same way.

    One detection at a time, for surfaces that show only a handful; the event
    list resolves a whole page's names together in `present_detections`.
    """
    common_name = detection.common_name
    if detection.taxa_id:
        if language != "en":
            localized = await taxonomy_service.get_localized_common_name(detection.taxa_id, language, db=db)
            if localized:
                common_name = localized
        else:
            canonical = await taxonomy_service.get_canonical_english_name(detection.taxa_id, db=db)
            if canonical:
                common_name = canonical

    public_species = user_facing_species_fields(
        display_name=detection.display_name,
        category_name=detection.category_name,
        scientific_name=detection.scientific_name,
        common_name=common_name,
        taxa_id=detection.taxa_id,
        extra_unknown_labels=settings.classification.unknown_bird_labels,
    )

    audio_species = detection.audio_species
    if audio_species:
        confirmed_taxa_id = (
            int(public_species["taxa_id"]) if detection.audio_confirmed and public_species.get("taxa_id") else None
        )
        resolved = await localize_audio_species_name(audio_species, language, db, confirmed_taxa_id=confirmed_taxa_id)
        if resolved:
            audio_species = resolved

    return PresentedNames(
        display_name=str(public_species["display_name"]),
        category_name=public_species["category_name"],
        scientific_name=public_species["scientific_name"],
        common_name=public_species["common_name"],
        taxa_id=public_species["taxa_id"],
        audio_species=audio_species,
    )


def summary_detection_fields(
    detection: StoredDetection, names: PresentedNames, *, hides_camera_names: bool
) -> dict[str, object]:
    """The fields a summarised detection carries on the daily summary and species detail."""
    return {
        "id": detection.id,
        "detection_time": detection.detection_time,
        "detection_index": detection.detection_index,
        "score": detection.score,
        "display_name": names.display_name,
        "category_name": names.category_name,
        "frigate_event": detection.frigate_event,
        "camera_name": "Hidden" if hides_camera_names else detection.camera_name,
        "is_hidden": detection.is_hidden,
        "is_favorite": detection.is_favorite,
        "frigate_score": detection.frigate_score,
        "sub_label": detection.sub_label,
        "audio_confirmed": detection.audio_confirmed,
        "audio_species": names.audio_species,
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
        "scientific_name": names.scientific_name,
        "common_name": names.common_name,
        "taxa_id": names.taxa_id,
    }


async def _disagreeing_readings(
    events: list[StoredDetection], language: str
) -> dict[str, tuple[ClassificationReading, ClassificationReading]]:
    """Both readings of each capture whose readings disagree, named in one catalogue lookup (#804)."""
    pending: list[tuple[StoredDetection, dict, str]] = []
    for event in events:
        snapshot = getattr(event, "snapshot_reading", None)
        video_label = str(event.video_classification_label or "").strip()
        if getattr(event, "reading_agreement", None) != "disagree" or not isinstance(snapshot, dict) or not video_label:
            continue
        pending.append((event, snapshot, video_label))
    if not pending:
        return {}

    def snapshot_key(snapshot: dict) -> tuple[str, int | None]:
        return str(snapshot.get("category_name") or snapshot.get("scientific_name") or ""), snapshot.get(
            "model_output_index"
        )

    keys = {snapshot_key(snapshot) for _event, snapshot, _label in pending}
    keys.update((label, event.video_classification_index) for event, _snapshot, label in pending)
    names = await asyncio.to_thread(resolve_reading_names, keys, language)
    readings: dict[str, tuple[ClassificationReading, ClassificationReading]] = {}
    for event, snapshot, video_label in pending:
        first = reading_names(
            str(snapshot.get("category_name") or snapshot.get("display_name") or ""),
            float(snapshot.get("score") or 0.0),
            names.get(snapshot_key(snapshot)),
            stored_scientific=snapshot.get("scientific_name"),
            stored_common=snapshot.get("common_name"),
        )
        second = reading_names(
            video_label,
            float(event.video_classification_score or 0.0),
            names.get((video_label, event.video_classification_index)),
        )
        readings[event.frigate_event] = (
            ClassificationReading.model_validate(first),
            ClassificationReading.model_validate(second),
        )
    return readings


async def present_detections(
    events: list[StoredDetection],
    scope: PresentationScope,
    db: aiosqlite.Connection,
    *,
    clip_availability: dict[str, EventAvailability],
    manual_observations: dict[str, dict[str, object]],
) -> list[DetectionResponse]:
    """The detection view of each stored row, in order, with everything this viewer may not see removed."""
    language = scope.language
    event_ids = [event.frigate_event for event in events]
    audio_history = AudioHistoryRepository(db)
    # Get labels that should be displayed as "Unknown Bird"
    unknown_labels = settings.classification.unknown_bird_labels

    # Preload localized names for this page to avoid per-row network calls.
    localized_names: dict[int, str] = {}
    taxa_ids = {event.taxa_id for event in events if event.taxa_id}
    if taxa_ids:
        semaphore = asyncio.Semaphore(LOCALIZED_NAME_CONCURRENCY)

        async def lookup(taxa_id: int) -> tuple[int, str | None]:
            async with semaphore:
                name = (
                    await taxonomy_service.get_localized_common_name(taxa_id, language, db=db)
                    if language != "en"
                    else await taxonomy_service.get_canonical_english_name(taxa_id, db=db)
                )
                return taxa_id, name

        results = await asyncio.gather(*(lookup(taxa_id) for taxa_id in taxa_ids))
        localized_names = {taxa_id: name for taxa_id, name in results if name}

    bird_summaries = await BirdObservationRepository(db).summaries_for_events(event_ids) if scope.is_owner else {}
    if bird_summaries:
        label_names = await asyncio.to_thread(resolve_label_names, summary_labels(bird_summaries), language)
        bird_summaries = name_summaries(bird_summaries, label_names)

    readings = await _disagreeing_readings(events, language) if scope.is_owner and scope.include_reading_names else {}

    public_audio = {}
    if not scope.is_owner:
        if settings.public_access.show_audio:
            public_audio = await audio_history.get_public_audio_for_detections(events)
        for event in events:
            await refresh_public_audio_fields(event, audio_history, public_audio.get(event.frigate_event, {}))

    # Pre-resolve unconfirmed audio_species names concurrently.
    # audio_confirmed species are resolved via localized_names[taxa_id] in the loop below.
    unconfirmed_audio_species: set[str] = {
        event.audio_species.strip() for event in events if event.audio_species and not event.audio_confirmed
    }
    unconfirmed_audio_canonical: dict[str, str] = {}
    if unconfirmed_audio_species:

        async def resolve_unconfirmed(comname: str) -> tuple[str, str | None]:
            return comname, await localize_audio_species_name(comname, language, db)

        audio_pairs = await asyncio.gather(*(resolve_unconfirmed(n) for n in unconfirmed_audio_species))
        unconfirmed_audio_canonical = {k: v for k, v in audio_pairs if v}

    owner_audio_contexts = {}
    if scope.is_owner:
        owner_audio_contexts = await audio_history.get_audio_contexts_for_detections(
            [event for event in events if event.audio_species and not event.audio_confirmed],
            settings.frigate.camera_audio_mapping or {},
            settings.frigate.audio_correlation_window_seconds,
        )

    nearby_audio_by_event: dict[str, list[dict]] = {}
    for event in events:
        if not scope.is_owner and not settings.public_access.show_audio:
            continue
        if event.audio_confirmed or not event.audio_species:
            continue
        # The suppressed count is for the detail view, which explains an empty
        # result; the event list only needs the species it can show.
        if scope.is_owner:
            nearby_audio_by_event[event.frigate_event], _ = owner_audio_contexts[event.frigate_event]
        else:
            nearby_audio_by_event[event.frigate_event] = public_audio.get(event.frigate_event, {}).get("context", [])
    # The whole page's heard calls are named together, so the name stores are read once, not once per event.
    await localize_audio_detections(
        [item for nearby_audio in nearby_audio_by_event.values() for item in nearby_audio], language, db
    )

    audio_context_species_by_event: dict[str, list[str]] = {}
    for event in events:
        nearby_audio = nearby_audio_by_event.get(event.frigate_event)
        if nearby_audio is None:
            continue

        seen_species: set[str] = set()
        ordered_species: list[str] = []

        raw_primary = str(event.audio_species or "").strip()
        primary_heard = unconfirmed_audio_canonical.get(raw_primary, raw_primary)
        if primary_heard:
            ordered_species.append(primary_heard)
            seen_species.add(primary_heard.casefold())

        for item in nearby_audio:
            species_name = str(item.get("species") or "").strip()
            if not species_name:
                continue
            species_key = species_name.casefold()
            if species_key in seen_species:
                continue
            seen_species.add(species_key)
            ordered_species.append(species_name)
            if len(ordered_species) >= 4:
                break

        if ordered_species:
            audio_context_species_by_event[event.frigate_event] = ordered_species

    # Convert to response models with clip info
    response_events = []
    for event in events:
        manual_metadata = manual_observations.get(event.frigate_event, {})
        # Transform unknown bird labels for display
        public_species = user_facing_species_fields(
            display_name=event.display_name,
            category_name=event.category_name,
            scientific_name=event.scientific_name,
            common_name=event.common_name,
            taxa_id=event.taxa_id,
            extra_unknown_labels=unknown_labels,
        )
        display_name = str(public_species["display_name"])
        category_name = public_species["category_name"]
        common_name = public_species["common_name"]
        scientific_name = public_species["scientific_name"]
        taxa_id = public_species["taxa_id"]
        # Replace stored name with canonical/localized name to handle BirdNET locale mismatch
        if taxa_id:
            localized_name = localized_names.get(taxa_id)
            if localized_name:
                common_name = localized_name

        # Resolve audio_species: confirmed case shares taxa_id with visual detection;
        # unconfirmed (or confirmed-but-no-taxa_id) was pre-resolved above.
        raw_audio_species = event.audio_species
        if raw_audio_species:
            if event.audio_confirmed and taxa_id:
                # Same species as visual — canonical name already in localized_names
                resolved_audio = localized_names.get(taxa_id) or raw_audio_species
            elif event.audio_confirmed:
                # Confirmed but taxonomy not enriched yet — nothing to resolve
                resolved_audio = raw_audio_species
            else:
                resolved_audio = unconfirmed_audio_canonical.get(raw_audio_species.strip(), raw_audio_species)
        else:
            resolved_audio = raw_audio_species

        response_event = DetectionResponse(
            id=event.id,
            classification_input=event.classification_input if scope.is_owner else None,
            initial_classification_input=event.initial_classification_input if scope.is_owner else None,
            detection_time=event.detection_time,
            detection_index=event.detection_index,
            score=event.score,
            display_name=display_name,
            category_name=category_name,
            frigate_event=event.frigate_event,
            observation_source="manual_upload" if event.frigate_event.startswith("manual_") else "frigate",
            observation_notes=manual_metadata.get("notes"),
            observation_latitude=(
                approximate_coordinate(manual_metadata.get("latitude"))
                if not scope.is_owner and settings.public_access.location_precision == "approximate"
                else manual_metadata.get("latitude")
            ),
            observation_longitude=(
                approximate_coordinate(manual_metadata.get("longitude"))
                if not scope.is_owner and settings.public_access.location_precision == "approximate"
                else manual_metadata.get("longitude")
            ),
            observation_location_source=manual_metadata.get("location_source"),
            camera_name="Hidden" if scope.hides_camera_names else event.camera_name,
            has_clip=clip_availability.get(event.frigate_event, {}).get("has_clip", False),
            has_snapshot=clip_availability.get(event.frigate_event, {}).get("has_snapshot", False),
            has_frigate_event=clip_availability.get(event.frigate_event, {}).get("has_frigate_event", False),
            frigate_event_check=clip_availability.get(event.frigate_event, {}).get(
                "frigate_event_check", "not_checked"
            ),
            is_hidden=event.is_hidden,
            is_favorite=event.is_favorite,
            archive_state=event.archive_state,
            frigate_score=event.frigate_score,
            sub_label=event.sub_label,
            manual_tagged=event.manual_tagged,
            audio_confirmed=event.audio_confirmed,
            audio_species=resolved_audio,
            audio_score=event.audio_score,
            audio_context_species=audio_context_species_by_event.get(event.frigate_event),
            temperature=event.temperature,
            weather_condition=event.weather_condition,
            weather_cloud_cover=event.weather_cloud_cover,
            weather_wind_speed=event.weather_wind_speed,
            weather_wind_direction=event.weather_wind_direction,
            weather_precipitation=event.weather_precipitation,
            weather_rain=event.weather_rain,
            weather_snowfall=event.weather_snowfall,
            illuminance_lux=getattr(event, "illuminance_lux", None),
            scientific_name=scientific_name,
            common_name=common_name,
            taxa_id=taxa_id,
            species_id=getattr(event, "species_id", None),
            frigate_status=event.frigate_status,
            frigate_missing_since=event.frigate_missing_since,
            frigate_last_checked_at=event.frigate_last_checked_at,
            frigate_last_error=event.frigate_last_error,
            video_classification_score=event.video_classification_score,
            video_classification_label=event.video_classification_label,
            video_classification_timestamp=event.video_classification_timestamp,
            video_classification_status=event.video_classification_status,
            video_classification_error=event.video_classification_error,
            video_classification_provider=event.video_classification_provider,
            video_classification_backend=event.video_classification_backend,
            video_classification_model_id=event.video_classification_model_id,
            video_classification_model_name=video_classification_model_name(event.video_classification_model_id),
            video_classification_input_source=event.video_classification_input_source,
            video_classification_diagnostics=event.video_classification_diagnostics,
            video_result_blocked=scope.is_owner and bool(getattr(event, "video_result_blocked", False)),
            ai_analysis=event.ai_analysis,
            ai_analysis_timestamp=event.ai_analysis_timestamp,
        )
        if scope.is_owner:
            model_id, model_name, model_artifact_id, model_output_index = detection_model_provenance(
                classification_model_id=getattr(event, "classification_model_id", None),
                model_artifact_id=getattr(event, "model_artifact_id", None),
                model_output_index=getattr(event, "model_output_index", None),
            )
            response_event.model_id = model_id
            response_event.model_name = model_name
            response_event.model_artifact_id = model_artifact_id
            response_event.model_output_index = model_output_index
            summary = bird_summaries.get(event.frigate_event)
            response_event.bird_summary = DetectionBirdSummary.model_validate(summary) if summary else None
            if scope.include_reading_agreement:
                response_event.reading_agreement = getattr(event, "reading_agreement", None)
            if scope.include_reading_names:
                response_event.snapshot_reading, response_event.video_reading = readings.get(
                    event.frigate_event, (None, None)
                )
        if not scope.is_owner:
            # Public HTTP responses are the authoritative projection used after
            # SSE invalidation; producer diagnostics are owner information.
            for field in (
                "frigate_last_error",
                "model_id",
                "model_name",
                "model_artifact_id",
                "model_output_index",
                "video_classification_error",
                "video_classification_diagnostics",
                "video_classification_provider",
                "video_classification_backend",
                "video_classification_model_id",
                "video_classification_model_name",
                "video_classification_input_source",
            ):
                setattr(response_event, field, None)
            if not settings.public_access.show_audio:
                hide_public_audio_fields(response_event)
            if not settings.public_access.show_ai_conversation:
                response_event.ai_analysis = None
                response_event.ai_analysis_timestamp = None
        response_events.append(response_event)
    return response_events
