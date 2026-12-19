"""Shape stored bird detections into the API detection view for one viewer.

Which name a viewer reads in their language, which nearby audio they may hear
about and which owner-only fields a guest never receives are decided here
once, so the event list, visits and later the daily summary and species detail
cannot drift apart. Network work such as asking Frigate which clips exist
happens before this is called; the presenter only reads the history
connection it is given.
"""

import asyncio
from collections.abc import Callable, Iterable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass

import aiosqlite
import structlog

from app.config import settings
from app.database import get_db
from app.models import ClassificationReading, DetectionBirdSummary, DetectionResponse
from app.repositories.audio_history_repository import AudioHistoryRepository
from app.repositories.bird_observation_repository import BirdObservationRepository
from app.repositories.detection_repository import Detection as StoredDetection
from app.services.frigate_event_check import EventAvailability
from app.services.i18n_service import i18n_service
from app.services.localized_names import localized_names as localized_name_store
from app.services.species_catalog_resolver import species_catalog_resolver
from app.services.species_names import SpeciesIdentityNames, normalize_language, species_name_lookup
from app.services.species_reference import species_reference
from app.services.bird_summary_names import (
    name_summaries,
    reading_names,
    resolve_label_names,
    resolve_reading_names,
    summary_labels,
)
from app.services.taxonomy.taxonomy_service import taxonomy_service
from app.utils.audio_localization import localize_audio_detections, localize_audio_species_name
from app.utils.canonical_species import (
    UNKNOWN_BIRD_DISPLAY_LABEL,
    should_hide_species_label,
    user_facing_species_fields,
)
from app.utils.public_access import approximate_coordinate, hide_public_audio_fields, refresh_public_audio_fields

log = structlog.get_logger()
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


async def load_manual_common_name_overrides(
    db: aiosqlite.Connection,
    *,
    taxa_ids: Iterable[int | None] = (),
    scientific_names: Iterable[str | None] = (),
) -> tuple[dict[int, str], dict[str, str]]:
    """Read owner-defined ``taxonomy_cache.manual_common_name`` overrides for a batch of species."""
    wanted_taxa = sorted({int(value) for value in taxa_ids if isinstance(value, int) and not isinstance(value, bool)})
    wanted_sci = sorted(
        {str(name).strip().casefold() for name in scientific_names if isinstance(name, str) and name.strip()}
    )
    if not wanted_taxa and not wanted_sci:
        return {}, {}

    by_taxa: dict[int, str] = {}
    by_sci: dict[str, str] = {}
    chunk_size = 400
    try:
        for offset in range(0, len(wanted_taxa), chunk_size):
            chunk = wanted_taxa[offset : offset + chunk_size]
            placeholders = ",".join(["?"] * len(chunk))
            async with db.execute(
                "SELECT taxa_id, scientific_name, manual_common_name"
                " FROM taxonomy_cache"
                " WHERE COALESCE(is_not_found, 0) = 0"
                "   AND manual_common_name IS NOT NULL"
                "   AND TRIM(manual_common_name) != ''"
                f"   AND taxa_id IN ({placeholders})",
                chunk,
            ) as cursor:
                for row in await cursor.fetchall():
                    override = str(row[2] or "").strip()
                    if not override:
                        continue
                    if row[0] is not None:
                        by_taxa[int(row[0])] = override
                    sci_key = str(row[1] or "").strip().casefold()
                    if sci_key:
                        by_sci[sci_key] = override

        for offset in range(0, len(wanted_sci), chunk_size):
            chunk = wanted_sci[offset : offset + chunk_size]
            placeholders = ",".join(["?"] * len(chunk))
            async with db.execute(
                "SELECT taxa_id, scientific_name, manual_common_name"
                " FROM taxonomy_cache"
                " WHERE COALESCE(is_not_found, 0) = 0"
                "   AND manual_common_name IS NOT NULL"
                "   AND TRIM(manual_common_name) != ''"
                f"   AND LOWER(scientific_name) IN ({placeholders})",
                chunk,
            ) as cursor:
                for row in await cursor.fetchall():
                    override = str(row[2] or "").strip()
                    if not override:
                        continue
                    if row[0] is not None:
                        by_taxa[int(row[0])] = override
                    sci_key = str(row[1] or "").strip().casefold()
                    if sci_key:
                        by_sci[sci_key] = override
    except Exception as exc:
        log.debug("Manual common-name override batch lookup skipped", error=str(exc))
    return by_taxa, by_sci


async def load_cached_species_names(
    db: aiosqlite.Connection,
    scientific_names: Iterable[str | None],
    languages: Iterable[str],
) -> dict[str, dict[str, str]]:
    """The common names records head these species with, by casefolded scientific name and language.

    The owner's rename stands in every language, then the cached translation, then in English the
    cached canonical name. Only the cache is read: a name it lacks is left out, never fetched.
    """
    wanted = sorted({name.strip().casefold() for name in scientific_names if isinstance(name, str) and name.strip()})
    tags = list(dict.fromkeys(normalize_language(language) for language in languages))
    if not wanted or not tags:
        return {}
    languages_in = ",".join(["?"] * len(tags))
    found: dict[str, dict[str, str]] = {}
    renamed_species: set[str] = set()
    for start in range(0, len(wanted), _CACHED_NAMES_CHUNK_SIZE):
        chunk = wanted[start : start + _CACHED_NAMES_CHUNK_SIZE]
        async with db.execute(
            "SELECT LOWER(c.scientific_name), c.common_name, c.manual_common_name, t.language_code, t.common_name"
            " FROM taxonomy_cache c"
            f" LEFT JOIN taxonomy_translations t ON t.taxa_id = c.taxa_id AND t.language_code IN ({languages_in})"
            f" WHERE COALESCE(c.is_not_found, 0) = 0 AND LOWER(c.scientific_name) IN ({','.join(['?'] * len(chunk))})",
            [*tags, *chunk],
        ) as cursor:
            rows = await cursor.fetchall()
        for scientific, english, renamed, language, translated in rows:
            sci_key = str(scientific)
            names = found.setdefault(sci_key, {})
            if str(renamed or "").strip():
                names.update(dict.fromkeys(tags, str(renamed).strip()))
                renamed_species.add(sci_key)
                continue
            if sci_key in renamed_species:
                continue
            if "en" in tags and str(english or "").strip():
                names["en"] = str(english).strip()
            if language and language != "en" and str(translated or "").strip():
                names[str(language)] = str(translated).strip()
    return found


_SQLITE_IN_CHUNK_SIZE = 500
_CACHED_NAMES_CHUNK_SIZE = 400


def _resolve_local_localized_names_sync(
    items: list[tuple[int | None, str | None]],
    language: str,
) -> tuple[dict[int, str], dict[str, str]]:
    """Resolve viewer-language names from local stores only (runs off the event loop).

    Precedence:
      1. Species catalogue (owner ``species_name_overrides`` then curated vernacular name in ``language``).
      2. Local eBird name store (``species_names.db``) for the matching locale.
      3. Bundled IOC ``species_reference.db`` localized name in ``language``.
    """
    tag = normalize_language(language)
    if tag == "en" or not items:
        return {}, {}

    explicit_species_ids: set[int] = set()
    sci_names: dict[str, str] = {}
    for species_id, scientific_name in items:
        if isinstance(species_id, int) and not isinstance(species_id, bool):
            explicit_species_ids.add(species_id)
        if isinstance(scientific_name, str) and scientific_name.strip():
            cleaned = scientific_name.strip()
            sci_names.setdefault(cleaned.casefold(), cleaned)

    sci_to_species_id: dict[str, int] = {}
    for sci_key, sci_text in sci_names.items():
        resolved_id, status = species_catalog_resolver.resolve_scientific_name(sci_text)
        if status == "resolved" and resolved_id is not None:
            sci_to_species_id[sci_key] = resolved_id

    by_species_id: dict[int, str] = {}
    by_scientific: dict[str, str] = {}

    all_species_ids = sorted(explicit_species_ids | set(sci_to_species_id.values()))
    if all_species_ids:
        for start in range(0, len(all_species_ids), _SQLITE_IN_CHUNK_SIZE):
            chunk_ids = all_species_ids[start : start + _SQLITE_IN_CHUNK_SIZE]
            catalogue_entries = species_name_lookup.language_names(chunk_ids, language=tag)
            for species_id, entry in catalogue_entries.items():
                if entry.in_language:
                    by_species_id[species_id] = entry.in_language
        for sci_key, species_id in sci_to_species_id.items():
            if species_id in by_species_id:
                by_scientific[sci_key] = by_species_id[species_id]

    unresolved_sci = [sci_text for sci_key, sci_text in sci_names.items() if sci_key not in by_scientific]
    if unresolved_sci:
        configured = settings.ebird.locale
        ebird_locale = configured if normalize_language(configured) == tag else tag
        for start in range(0, len(unresolved_sci), _SQLITE_IN_CHUNK_SIZE):
            chunk_sci = unresolved_sci[start : start + _SQLITE_IN_CHUNK_SIZE]
            ebird_hits = localized_name_store.lookup_many(chunk_sci, ebird_locale)
            for sci_key, localized in ebird_hits.items():
                if localized:
                    by_scientific[sci_key] = localized

    still_unresolved_sci = [sci_text for sci_key, sci_text in sci_names.items() if sci_key not in by_scientific]
    if still_unresolved_sci:
        ref_hits = species_reference.localized_names_many(still_unresolved_sci, tag)
        for sci_key, localized in ref_hits.items():
            if localized:
                by_scientific[sci_key] = localized

    return by_species_id, by_scientific


async def resolve_local_localized_names(
    items: Iterable[tuple[int | None, str | None]],
    language: str,
) -> tuple[dict[int, str], dict[str, str]]:
    """Resolve viewer-language names from local stores off the event loop in one batch."""
    tag = normalize_language(language)
    if tag == "en":
        return {}, {}
    unique_items: list[tuple[int | None, str | None]] = []
    seen: set[tuple[int | None, str | None]] = set()
    for species_id, scientific_name in items:
        valid_id = species_id if isinstance(species_id, int) and not isinstance(species_id, bool) else None
        cleaned_sci = scientific_name.strip() if isinstance(scientific_name, str) and scientific_name.strip() else None
        if valid_id is None and cleaned_sci is None:
            continue
        key = (valid_id, cleaned_sci.casefold() if cleaned_sci else None)
        if key in seen:
            continue
        seen.add(key)
        unique_items.append((valid_id, cleaned_sci))
    if not unique_items:
        return {}, {}
    try:
        return await asyncio.to_thread(_resolve_local_localized_names_sync, unique_items, tag)
    except Exception as exc:
        log.debug("Local localized species name fallback failed", language=tag, error=str(exc))
        return {}, {}


async def resolve_notification_display_name(
    detection: object | None,
    *,
    language: str | None = None,
    db_factory: Callable[[], AbstractAsyncContextManager[aiosqlite.Connection]] | None = None,
) -> str | None:
    """Resolve the notification-language display name for a stored detection.

    Reads owner common-name overrides and cached taxonomy translations inside a
    short database checkout, then releases the connection before consulting
    local off-loop species stores so pool connections are never held across
    ``asyncio.to_thread``.
    """
    if detection is None:
        return None

    raw_display_name = getattr(detection, "display_name", None)
    raw_category_name = getattr(detection, "category_name", None)
    if not isinstance(raw_display_name, str) and not isinstance(raw_category_name, str):
        return None

    display_name = raw_display_name if isinstance(raw_display_name, str) else None
    category_name = raw_category_name if isinstance(raw_category_name, str) else None
    raw_scientific = getattr(detection, "scientific_name", None)
    scientific_name = raw_scientific.strip() if isinstance(raw_scientific, str) and raw_scientific.strip() else None
    raw_common = getattr(detection, "common_name", None)
    common_name = raw_common.strip() if isinstance(raw_common, str) and raw_common.strip() else None
    raw_taxa_id = getattr(detection, "taxa_id", None)
    taxa_id = raw_taxa_id if isinstance(raw_taxa_id, int) and not isinstance(raw_taxa_id, bool) else None
    raw_species_id = getattr(detection, "species_id", None)
    species_id = raw_species_id if isinstance(raw_species_id, int) and not isinstance(raw_species_id, bool) else None

    target_lang = normalize_language(
        language if language is not None else (getattr(settings.notifications, "notification_language", None) or "en")
    )

    public_species = user_facing_species_fields(
        display_name=display_name,
        category_name=category_name,
        scientific_name=scientific_name,
        common_name=common_name,
        taxa_id=taxa_id,
        extra_unknown_labels=settings.classification.unknown_bird_labels,
    )
    public_display = str(public_species.get("display_name") or "").strip()
    public_scientific_val = public_species.get("scientific_name")
    public_scientific = (
        public_scientific_val.strip()
        if isinstance(public_scientific_val, str) and public_scientific_val.strip()
        else None
    )
    public_common_val = public_species.get("common_name")
    public_common = (
        public_common_val.strip() if isinstance(public_common_val, str) and public_common_val.strip() else None
    )
    public_taxa_val = public_species.get("taxa_id")
    public_taxa_id = (
        public_taxa_val if isinstance(public_taxa_val, int) and not isinstance(public_taxa_val, bool) else None
    )

    if public_display == UNKNOWN_BIRD_DISPLAY_LABEL and public_scientific is None and public_taxa_id is None:
        translated = i18n_service.translate("errors.species.unknown_bird", lang=target_lang)
        if translated and translated != "errors.species.unknown_bird":
            return translated
        return UNKNOWN_BIRD_DISPLAY_LABEL

    # Custom manual tags without canonical taxonomy stay verbatim.
    if public_taxa_id is None and public_scientific is None:
        return public_display or None

    if (
        not settings.classification.display_common_names or settings.classification.scientific_name_primary
    ) and public_scientific is not None:
        return public_scientific

    sci_key = public_scientific.casefold() if public_scientific is not None else None
    manual_override: str | None = None
    db_localized: str | None = None
    open_db = db_factory or get_db
    try:
        async with open_db() as db:
            manual_by_taxa, manual_by_sci = await load_manual_common_name_overrides(
                db,
                taxa_ids=[public_taxa_id],
                scientific_names=[public_scientific],
            )
            manual_override = (manual_by_taxa.get(public_taxa_id) if public_taxa_id is not None else None) or (
                manual_by_sci.get(sci_key) if sci_key is not None else None
            )
            if not manual_override and public_taxa_id is not None:
                if target_lang != "en":
                    db_localized = await taxonomy_service.get_localized_common_name(public_taxa_id, target_lang, db=db)
                else:
                    db_localized = await taxonomy_service.get_canonical_english_name(public_taxa_id, db=db)
    except Exception as exc:
        log.debug("Notification display-name DB lookup skipped", error=str(exc))

    if manual_override:
        return manual_override
    if db_localized:
        return db_localized

    if target_lang != "en":
        local_by_species, local_by_sci = await resolve_local_localized_names(
            [(species_id, public_scientific)],
            target_lang,
        )
        local_name = (local_by_species.get(species_id) if species_id is not None else None) or (
            local_by_sci.get(sci_key) if sci_key is not None else None
        )
        if local_name:
            return local_name

    if public_common and (not public_display or (sci_key is not None and public_display.casefold() == sci_key)):
        return public_common
    return public_display or public_common


@dataclass(frozen=True)
class PresentedNames:
    """The names one detection shows a viewer."""

    display_name: str
    category_name: str | None
    scientific_name: str | None
    common_name: str | None
    taxa_id: int | None
    audio_species: str | None


async def present_names(
    detection: StoredDetection,
    language: str,
    db: aiosqlite.Connection,
    *,
    manual_overrides: tuple[dict[int, str], dict[str, str]] | None = None,
    local_localized_names: tuple[dict[int, str], dict[str, str]] | None = None,
) -> PresentedNames:
    """Common name in the viewer's language, unknown labels folded, heard species named the same way.

    One detection at a time, for surfaces that show only a handful; the event
    list resolves a whole page's names together in `present_detections`.
    """
    normalized_lang = normalize_language(language)
    if manual_overrides is not None:
        manual_by_taxa, manual_by_sci = manual_overrides
    else:
        manual_by_taxa, manual_by_sci = await load_manual_common_name_overrides(
            db,
            taxa_ids=[detection.taxa_id],
            scientific_names=[detection.scientific_name],
        )
    sci_key = str(detection.scientific_name or "").strip().casefold() or None
    species_id = (
        getattr(detection, "species_id", None)
        if detection.scientific_name is not None or detection.taxa_id is not None
        else None
    )
    manual_override = (manual_by_taxa.get(detection.taxa_id) if detection.taxa_id else None) or (
        manual_by_sci.get(sci_key) if sci_key else None
    )

    common_name = detection.common_name
    resolved_visual_localized: str | None = None
    if manual_override:
        common_name = manual_override
        resolved_visual_localized = manual_override
    else:
        if detection.taxa_id:
            if normalized_lang != "en":
                localized = await taxonomy_service.get_localized_common_name(detection.taxa_id, language, db=db)
                if localized:
                    common_name = localized
                    resolved_visual_localized = localized
            else:
                canonical = await taxonomy_service.get_canonical_english_name(detection.taxa_id, db=db)
                if canonical:
                    common_name = canonical
                    resolved_visual_localized = canonical

        if (
            resolved_visual_localized is None
            and detection.taxa_id is None
            and normalized_lang != "en"
            and (species_id is not None or sci_key)
        ):
            if local_localized_names is not None:
                local_by_species, local_by_sci = local_localized_names
            else:
                local_by_species, local_by_sci = await resolve_local_localized_names(
                    [(species_id, detection.scientific_name)],
                    normalized_lang,
                )
            local_name = (local_by_species.get(species_id) if species_id is not None else None) or (
                local_by_sci.get(sci_key) if sci_key else None
            )
            if local_name:
                common_name = local_name
                resolved_visual_localized = local_name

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
        if detection.audio_confirmed and resolved_visual_localized and public_species.get("common_name") is not None:
            audio_species = resolved_visual_localized
        else:
            confirmed_taxa_id = (
                int(public_species["taxa_id"]) if detection.audio_confirmed and public_species.get("taxa_id") else None
            )
            resolved = await localize_audio_species_name(
                audio_species, language, db, confirmed_taxa_id=confirmed_taxa_id
            )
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


def _snapshot_reading_key(snapshot: dict) -> tuple[str, int | None]:
    return (
        str(snapshot.get("category_name") or snapshot.get("scientific_name") or ""),
        snapshot.get("model_output_index"),
    )


def _collect_reading_keys(events: list[StoredDetection]) -> set[tuple[str, int | None]]:
    """Every snapshot/video reading key needed for a page of owner detail records."""
    unknown_labels = settings.classification.unknown_bird_labels
    keys: set[tuple[str, int | None]] = set()
    for event in events:
        video_label = str(event.video_classification_label or "").strip()
        if video_label and not should_hide_species_label(video_label, extra_unknown_labels=unknown_labels):
            keys.add((video_label, getattr(event, "video_classification_index", None)))
        snapshot = getattr(event, "snapshot_reading", None)
        if getattr(event, "reading_agreement", None) == "disagree" and isinstance(snapshot, dict) and video_label:
            snap_key = _snapshot_reading_key(snapshot)
            if snap_key[0] and not should_hide_species_label(snap_key[0], extra_unknown_labels=unknown_labels):
                keys.add(snap_key)
    return keys


async def resolve_event_reading_names(
    events: list[StoredDetection], language: str
) -> dict[tuple[str, int | None], SpeciesIdentityNames]:
    """Resolve snapshot and video reading names off the event loop without holding a DB connection."""
    keys = _collect_reading_keys(events)
    if not keys:
        return {}
    return await asyncio.to_thread(resolve_reading_names, keys, language)


async def present_detections(
    events: list[StoredDetection],
    scope: PresentationScope,
    db: aiosqlite.Connection,
    *,
    clip_availability: dict[str, EventAvailability],
    manual_observations: dict[str, dict[str, object]],
    local_localized_names: tuple[dict[int, str], dict[str, str]] | None = None,
    precomputed_reading_names: dict[tuple[str, int | None], SpeciesIdentityNames] | None = None,
) -> list[DetectionResponse]:
    """The detection view of each stored row, in order, with everything this viewer may not see removed."""
    language = scope.language
    normalized_lang = normalize_language(language)
    event_ids = [event.frigate_event for event in events]
    audio_history = AudioHistoryRepository(db)
    # Get labels that should be displayed as "Unknown Bird"
    unknown_labels = settings.classification.unknown_bird_labels

    if scope.is_owner and scope.include_reading_names:
        resolved_reading_names = (
            precomputed_reading_names
            if precomputed_reading_names is not None
            else await resolve_event_reading_names(events, language)
        )
    else:
        resolved_reading_names = {}

    reading_scientific_names = [
        *(found.scientific for found in resolved_reading_names.values() if found.scientific),
        *(
            snapshot.get("scientific_name")
            for event in events
            if scope.is_owner
            and scope.include_reading_names
            and getattr(event, "reading_agreement", None) == "disagree"
            and isinstance((snapshot := getattr(event, "snapshot_reading", None)), dict)
            and snapshot.get("scientific_name")
        ),
    ]
    manual_by_taxa, manual_by_sci = await load_manual_common_name_overrides(
        db,
        taxa_ids=(event.taxa_id for event in events),
        scientific_names=(*(event.scientific_name for event in events), *reading_scientific_names),
    )

    # A reading is named as the records of its species are, so one record never shows two names for it.
    cached_reading_names = await load_cached_species_names(db, reading_scientific_names, [normalized_lang])

    def known_reading_name(scientific_key: str | None) -> str | None:
        return cached_reading_names.get(scientific_key or "", {}).get(normalized_lang)

    # Preload localized names for this page to avoid per-row network calls.
    localized_names: dict[int, str] = {}
    taxa_ids = {event.taxa_id for event in events if event.taxa_id and event.taxa_id not in manual_by_taxa}
    if taxa_ids:
        semaphore = asyncio.Semaphore(LOCALIZED_NAME_CONCURRENCY)

        async def lookup(taxa_id: int) -> tuple[int, str | None]:
            async with semaphore:
                name = (
                    await taxonomy_service.get_localized_common_name(taxa_id, language, db=db)
                    if normalized_lang != "en"
                    else await taxonomy_service.get_canonical_english_name(taxa_id, db=db)
                )
                return taxa_id, name

        results = await asyncio.gather(*(lookup(taxa_id) for taxa_id in taxa_ids))
        localized_names = {taxa_id: name for taxa_id, name in results if name}

    local_by_species: dict[int, str] = {}
    local_by_sci: dict[str, str] = {}
    if normalized_lang != "en":
        if local_localized_names is not None:
            local_by_species, local_by_sci = local_localized_names
        else:
            local_fallback_items: list[tuple[int | None, str | None]] = []
            for event in events:
                if event.taxa_id is not None:
                    continue
                sci_key = str(event.scientific_name or "").strip().casefold() or None
                if sci_key and sci_key in manual_by_sci:
                    continue
                event_species_id = getattr(event, "species_id", None) if event.scientific_name is not None else None
                if event_species_id is not None or sci_key:
                    local_fallback_items.append((event_species_id, event.scientific_name))
            if local_fallback_items:
                local_by_species, local_by_sci = await resolve_local_localized_names(
                    local_fallback_items, normalized_lang
                )

    bird_summaries = await BirdObservationRepository(db).summaries_for_events(event_ids) if scope.is_owner else {}
    if bird_summaries:
        label_names = await asyncio.to_thread(resolve_label_names, summary_labels(bird_summaries), language)
        bird_summaries = name_summaries(bird_summaries, label_names)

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
        species_id = getattr(event, "species_id", None) if scientific_name is not None or taxa_id is not None else None
        sci_key = str(scientific_name or "").strip().casefold() or None
        # Replace stored name with owner override, canonical/localized cache name, or local bundled name.
        manual_override = (manual_by_taxa.get(taxa_id) if taxa_id else None) or (
            manual_by_sci.get(sci_key) if sci_key else None
        )
        resolved_localized = (
            manual_override
            or (localized_names.get(taxa_id) if taxa_id else None)
            or (
                (local_by_species.get(species_id) if species_id is not None else None)
                or (local_by_sci.get(sci_key) if sci_key else None)
                if taxa_id is None
                else None
            )
        )
        if resolved_localized:
            common_name = resolved_localized

        # Resolve audio_species: confirmed case shares identity with visual detection;
        # unconfirmed was pre-resolved above.
        raw_audio_species = event.audio_species
        if raw_audio_species:
            if event.audio_confirmed and resolved_localized:
                resolved_audio = resolved_localized
            elif event.audio_confirmed:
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
                video_label = str(event.video_classification_label or "").strip()
                snapshot_reading_model: ClassificationReading | None = None
                video_reading_model: ClassificationReading | None = None
                if video_label:
                    if should_hide_species_label(video_label, extra_unknown_labels=unknown_labels):
                        video_reading_model = ClassificationReading(
                            label=UNKNOWN_BIRD_DISPLAY_LABEL,
                            scientific_name=None,
                            common_name=None,
                            score=float(event.video_classification_score or 0.0),
                        )
                    else:
                        video_found = resolved_reading_names.get(
                            (video_label, getattr(event, "video_classification_index", None))
                        )
                        video_sci = video_found.scientific if video_found else None
                        video_sci_key = str(video_sci or "").strip().casefold() or None
                        video_species_id = video_found.species_id if video_found else None
                        if video_species_id is not None and species_id is not None:
                            same_species_as_event = video_species_id == species_id
                        elif video_sci_key is not None and sci_key is not None:
                            same_species_as_event = video_sci_key == sci_key
                        else:
                            same_species_as_event = (
                                not bool(getattr(event, "manual_tagged", False))
                                and getattr(event, "reading_agreement", None) == "agree"
                            )
                        video_manual_override = (
                            (manual_by_sci.get(video_sci_key) if video_sci_key else None)
                            or (manual_by_taxa.get(taxa_id) if same_species_as_event and taxa_id else None)
                            or (manual_by_sci.get(sci_key) if same_species_as_event and sci_key else None)
                        )
                        stored_video_sci = scientific_name if (video_found is None and same_species_as_event) else None
                        stored_video_common = common_name if (video_found is None and same_species_as_event) else None
                        video_reading_model = ClassificationReading.model_validate(
                            reading_names(
                                video_label,
                                float(event.video_classification_score or 0.0),
                                video_found,
                                stored_scientific=stored_video_sci,
                                stored_common=stored_video_common,
                                known_common_name=video_manual_override or known_reading_name(video_sci_key),
                            )
                        )

                    snapshot = getattr(event, "snapshot_reading", None)
                    if getattr(event, "reading_agreement", None) == "disagree" and isinstance(snapshot, dict):
                        snap_key = _snapshot_reading_key(snapshot)
                        snap_found = resolved_reading_names.get(snap_key)
                        snap_sci = (snap_found.scientific if snap_found else None) or snapshot.get("scientific_name")
                        snap_sci_key = str(snap_sci or "").strip().casefold() or None
                        snap_manual_override = manual_by_sci.get(snap_sci_key) if snap_sci_key else None
                        snapshot_reading_model = ClassificationReading.model_validate(
                            reading_names(
                                str(snapshot.get("category_name") or snapshot.get("display_name") or ""),
                                float(snapshot.get("score") or 0.0),
                                snap_found,
                                stored_scientific=snapshot.get("scientific_name"),
                                stored_common=snapshot.get("common_name"),
                                known_common_name=snap_manual_override or known_reading_name(snap_sci_key),
                            )
                        )

                response_event.snapshot_reading = snapshot_reading_model
                response_event.video_reading = video_reading_model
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
