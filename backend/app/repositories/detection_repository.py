from typing import TYPE_CHECKING, Callable, Collection, Iterable, Literal, Mapping, Optional, Sequence, cast
from dataclasses import dataclass
from datetime import datetime, timedelta, date, timezone, tzinfo
import aiosqlite
import asyncio
import json
import re
import time
import unicodedata
import structlog
from pydantic import ValidationError
from app.config_models import BlockedSpeciesEntry
from app.models.classification_evidence import ClassificationEvidence
from app.utils.blocked_species import is_blocked_species
from app.utils.decision_undo import DECISION_COLUMNS, DecisionState
from app.utils.frigate import normalize_sub_label
from app.utils.canonical_species import (
    UNKNOWN_BIRD_DISPLAY_LABEL,
    hidden_species_exact_labels,
    hidden_species_substrings,
    should_hide_species_label,
    user_facing_species_label,
)
from app.repositories.audio_history_repository import public_audio_evidence_sql
from app.repositories.catalogue_identity import species_ids_condition
from app.repositories.utc_window import stored_second_sql, stored_utc_sql, utc_outside_ranges_sql, utc_window_conditions
from app.utils.owner_confirmation import OWNER_NAMED_SPECIES_SQL_FUNCTION, owner_confirmed_sql, owner_named_species
from app.utils.new_species import (
    SpeciesIdentity,
    canonical_keys_for_identity,
    history_row_matches_candidate,
    is_new_species_candidate,
    normalize_species_key,
)
from app.utils.calendar_day import instance_timezone, local_date
from app.utils.local_hour_buckets import utc_hour_bucket_sql
from app.utils.api_datetime import (
    parse_storage_datetime as _parse_datetime,
    serialize_storage_datetime,
    utc_naive_datetime,
    utc_naive_now,
)
from app.utils.birdnet_payload import normalize_mapping_key, parse_mapping_filter_values

if TYPE_CHECKING:
    from app.repositories.sealed_day_repository import SealedDayCapture
    from app.services.window_visits import WindowVisits

log = structlog.get_logger()

# Recorded with the first classification when the stored species is a trusted
# Frigate sub-label rather than YA-WAMF's own identification.
INITIAL_LABEL_SOURCE_FRIGATE_SUBLABEL = "frigate_sublabel"
# Reserved dismissal key for the original "As Frigate recorded it" photo option,
# which has no row in snapshot_candidates.
AS_RECORDED_CANDIDATE_ID = "as-recorded"
CHOOSE_ANOTHER_PHOTOGRAPH_FIRST = "Choose another photograph before removing this one"


OWNER_SPECIES_REJECTION = "owner_species_rejection"
REVIEW_QUEUE_MAX_NEW_SPECIES_DAYS = 365
ReviewReason = Literal["unknown_species", "low_score", "new_species", "always_review"]


def _waiting_reason(
    display_name: Optional[str], category_name: Optional[str], score: Optional[float], threshold: float
) -> Optional[ReviewReason]:
    """Why an undecided detection needs a person, judged by the rule that presents it as unknown."""
    if user_facing_species_label(display_name, raw_label=category_name) == UNKNOWN_BIRD_DISPLAY_LABEL:
        return "unknown_species"
    return "low_score" if float(score or 0.0) < threshold else None


@dataclass(frozen=True)
class ReviewQueueEntry:
    detection: "Detection"
    reason: ReviewReason
    species_sightings: Optional[int] = None


# Needs your call's scan, read after every decision. Written as `is_hidden = 0 OR is_hidden IS
# NULL`, SQLite without planner statistics searched the hidden-flag index twice and visited every
# visible capture in the history; one COALESCE term keeps the search on the time index.
WAITING_IN_WINDOW_SQL = """
    SELECT d.id, d.frigate_event, d.detection_time, d.display_name, d.category_name, d.score,
           d.review_deferred_at
    FROM detections d
    WHERE COALESCE(d.is_hidden, 0) = 0
      AND COALESCE(d.held_for_review, 0) = 0
      AND COALESCE(d.manual_tagged, 0) = 0
      AND d.detection_time >= ?
      AND d.detection_time <= ?
"""

# Captures held for review (#1389) wait however old they are, so none can drop out of sight. They
# are counted from their own partial index and read only as far as the list shows, in the order of
# `_queue_position`: never skipped first, oldest first, then the skipped ones as they were skipped.
HELD_COUNT_SQL = "SELECT COUNT(*) FROM detections d WHERE d.held_for_review = 1"
HELD_IN_QUEUE_ORDER_SQL = """
    SELECT d.id, d.frigate_event, d.detection_time, d.review_deferred_at
    FROM detections d
    WHERE d.held_for_review = 1
    ORDER BY d.review_deferred_at IS NOT NULL, d.review_deferred_at, d.detection_time, d.id
    LIMIT ?
"""

# New-species discovery scans only detections inside the recent arrival window through the time
# index instead of walking every historical capture across the whole table (#1291).
NEW_SPECIES_RECENT_WINDOW_SQL = """
    SELECT d.id, d.detection_time, d.display_name, d.category_name,
           d.scientific_name, d.common_name, d.taxa_id, d.species_id,
           d.manual_tagged
    FROM detections d
    WHERE COALESCE(d.is_hidden, 0) = 0
      AND COALESCE(d.held_for_review, 0) = 0
      AND d.display_name IS NOT NULL
      AND d.detection_time >= ?
"""
NEW_SPECIES_RECENT_WINDOW_BEFORE_SQL = NEW_SPECIES_RECENT_WINDOW_SQL + "      AND d.detection_time <= ?\n"


@dataclass(frozen=True)
class _WaitingCapture:
    at: datetime
    row_id: int
    reason: ReviewReason
    sightings: Optional[int] = None
    # When the owner last skipped it in Needs your call (#1183); None if nobody has.
    deferred_at: Optional[datetime] = None


def _stored_deferral(value: object) -> Optional[datetime]:
    return utc_naive_datetime(_parse_datetime(value)) if value else None


def _queue_position(waiting: _WaitingCapture) -> tuple:
    """Captures nobody has put off come first, oldest first; skipped ones follow in the order they were skipped."""
    if waiting.deferred_at is None:
        return (0, waiting.at, waiting.at, waiting.row_id)
    return (1, waiting.deferred_at, waiting.at, waiting.row_id)


AI_PROMPT_CONTEXT_COLUMNS = ("id", "display_name", "detection_time", "temperature", "weather_condition")
AI_PROMPT_CONTEXT_PREDICATE = " AND ".join(f"{column} IS ?" for column in AI_PROMPT_CONTEXT_COLUMNS)


@dataclass(frozen=True)
class AIAnalysisRevision:
    analysis: str | None
    timestamp: str | None
    last_turn_id: int
    prompt_context: tuple


# Species alias sets change only when a new label variant lands, but the
# lookup reads the detections table - a fixed cost the species filter used to
# pay on every request (#258). Cached per process, briefly.
_SPECIES_ALIAS_CACHE: dict[tuple[str, str], tuple[float, dict]] = {}
_SPECIES_ALIAS_CACHE_TTL_SECONDS = 60.0
_SPECIES_ALIAS_CACHE_MAX_ENTRIES = 512
_EVENT_LOOKUP_CHUNK = 500  # well under SQLite's bound-variable limit
_VIDEO_SETTLE_CHUNK = 500  # well under SQLite's bound-variable limit

VideoJobOrigin = Literal["auto", "manual", "batch"]
# Who started a capture's video job. The values match the CHECK on
# detections.video_classification_origin (migration a7c3e1f9b2d4).
VIDEO_JOB_ORIGINS: tuple[VideoJobOrigin, ...] = ("auto", "manual", "batch")


def _video_job_origin(value: object) -> VideoJobOrigin:
    """A stored origin; a row from before the marker, or an unknown value, reads as automatic."""
    text = str(value or "").strip().lower()
    return cast(VideoJobOrigin, text) if text in VIDEO_JOB_ORIGINS else "auto"


def clear_species_alias_cache() -> None:
    _SPECIES_ALIAS_CACHE.clear()


@dataclass(frozen=True)
class SpeciesMatch:
    """What a species filter matches, as terms each compared with one or more columns.

    A filter renders the terms as one condition (``species_match_sql``); the Explorer's facet
    counts join every option's terms at once. Both read the same terms, so a count beside a
    species and the results of choosing it cannot match different records.
    """

    #: ``taxa_id`` equals the id.
    taxa_ids: tuple[int, ...] = ()
    #: ``taxa_id``, or for a record with none the id the taxonomy cache gives its names, equals the id.
    cached_taxa_ids: tuple[int, ...] = ()
    #: ``LOWER(scientific_name) = LOWER(name)``.
    scientific_names: tuple[str, ...] = ()
    #: Already lower case; any of the display, scientific or common name equals it.
    names: tuple[str, ...] = ()
    #: ``LOWER(display_name) = LOWER(name)``: the last resort when nothing else resolves.
    display_names: tuple[str, ...] = ()
    #: Already lower case; any of the display, category, scientific or common name equals it.
    labels: tuple[str, ...] = ()
    #: Already lower case ``LIKE`` patterns over the same four columns as ``labels``.
    label_patterns: tuple[str, ...] = ()

    def merged(self, other: "SpeciesMatch") -> "SpeciesMatch":
        """Records either match finds, as several names chosen together find them."""
        return SpeciesMatch(
            **{
                field: tuple(dict.fromkeys((*getattr(self, field), *getattr(other, field))))
                for field in self.__dataclass_fields__
            }
        )


def taxon_match(taxa_id: int) -> SpeciesMatch:
    """A filter by taxon id also finds a record with no id of its own through the taxonomy cache.

    A capture saved while iNaturalist could not be reached is named from the bundled reference,
    which carries no id, so captures and visits both read the cache or they list different records (#1155).
    """
    return SpeciesMatch(cached_taxa_ids=(taxa_id,))


def cached_names_match_sql(cache_alias: str, alias: str = "d") -> str:
    """The taxonomy cache rows under ``cache_alias`` that name the record under ``alias``."""
    return (
        f"(({alias}.scientific_name IS NOT NULL AND LOWER({cache_alias}.scientific_name) = LOWER({alias}.scientific_name))"
        f" OR ({alias}.scientific_name IS NULL AND (LOWER({cache_alias}.scientific_name) = LOWER({alias}.display_name)"
        f" OR LOWER({cache_alias}.common_name) = LOWER({alias}.display_name))))"
    )


def _label_columns(alias: str) -> tuple[str, ...]:
    return (
        f"LOWER({alias}.display_name)",
        f"LOWER({alias}.category_name)",
        f"LOWER(COALESCE({alias}.scientific_name, ''))",
        f"LOWER(COALESCE({alias}.common_name, ''))",
    )


def species_match_sql(
    match: SpeciesMatch, alias: str = "d", *, taxonomy_joined: bool = False, taxonomy_lookup: bool = False
) -> tuple[str, list]:
    """The terms as one condition on ``alias``.

    A cached taxon id reads ``tc_filter`` when it is joined. With ``taxonomy_lookup`` it reads the
    taxonomy cache in a subquery instead, for a reader that cannot take a join repeating a record.
    """
    clauses: list[str] = []
    params: list = []
    if match.labels:
        placeholders = ",".join("?" * len(match.labels))
        for column in _label_columns(alias):
            clauses.append(f"{column} IN ({placeholders})")
            params.extend(match.labels)
    for pattern in match.label_patterns:
        for column in _label_columns(alias):
            clauses.append(f"{column} LIKE ?")
            params.append(pattern)
    for taxa_id in match.taxa_ids:
        clauses.append(f"{alias}.taxa_id = ?")
        params.append(taxa_id)
    for taxa_id in match.cached_taxa_ids:
        if taxonomy_joined:
            clauses.append(f"COALESCE({alias}.taxa_id, tc_filter.taxa_id) = ?")
            params.append(taxa_id)
        elif taxonomy_lookup:
            clauses.append(
                f"({alias}.taxa_id = ? OR ({alias}.taxa_id IS NULL AND EXISTS (SELECT 1 FROM taxonomy_cache tc_lookup"
                f" WHERE tc_lookup.taxa_id = ? AND {cached_names_match_sql('tc_lookup', alias)})))"
            )
            params.extend([taxa_id, taxa_id])
        else:
            clauses.append(f"{alias}.taxa_id = ?")
            params.append(taxa_id)
    for name in match.scientific_names:
        clauses.append(f"LOWER({alias}.scientific_name) = LOWER(?)")
        params.append(name)
    if match.names:
        placeholders = ",".join("?" * len(match.names))
        clauses.append(
            f"(LOWER({alias}.display_name) IN ({placeholders}) "
            f"OR LOWER({alias}.scientific_name) IN ({placeholders}) "
            f"OR LOWER({alias}.common_name) IN ({placeholders}))"
        )
        params.extend([*match.names, *match.names, *match.names])
    for name in match.display_names:
        clauses.append(f"LOWER({alias}.display_name) = LOWER(?)")
        params.append(name)
    return "(" + " OR ".join(clauses or ["0"]) + ")", params


def _history_bounds_sql(start_date: datetime | None, end_date: datetime | None, column: str) -> tuple[str, list]:
    """Optional half-open history bounds by UTC instant, applied before grouping or pagination."""
    conditions, params = utc_window_conditions(column, start_date, end_date, end_inclusive=False)
    return "".join(f" AND {condition}" for condition in conditions), params


def _window_sql(column: str, start: datetime, end: datetime, *, end_inclusive: bool = False) -> tuple[str, list]:
    """One window by UTC instant, half-open unless ``end_inclusive``, as SQL and its parameters."""
    conditions, params = utc_window_conditions(column, start, end, end_inclusive=end_inclusive)
    return " AND ".join(conditions), params


def _fold_same_bird(rows: list[dict], combine: Callable[[dict, dict], None]) -> list[dict]:
    """Group summary rows that are the same bird under different identity keys.

    The canonical key prefers catalogue identity, so a row carrying `species_id`
    groups as `species:N` while one still waiting for the identity backfill
    groups as `taxon:N`. Those are different strings, and one bird then arrives
    as two rows. Same taxon, or same name when a taxon is missing, means the
    same bird here; `combine(target, row)` folds the second into the first.
    """
    by_taxa: dict[int, dict] = {}
    by_name: dict[str, dict] = {}
    merged: list[dict] = []
    for row in rows:
        taxa_id = row.get("taxa_id")
        name = str(row.get("species") or "").strip().lower()
        target = None
        if taxa_id is not None and taxa_id in by_taxa:
            target = by_taxa[taxa_id]
        elif name and name in by_name:
            target = by_name[name]
        if target is None:
            entry = dict(row)
            merged.append(entry)
            if taxa_id is not None:
                by_taxa[taxa_id] = entry
            if name:
                by_name[name] = entry
            continue
        combine(target, row)
        if target.get("taxa_id") is None and taxa_id is not None:
            target["taxa_id"] = taxa_id
            by_taxa[taxa_id] = target
        for field in ("scientific_name", "common_name"):
            if not target.get(field) and row.get(field):
                target[field] = row.get(field)
    return merged


def merge_species_count_rows(rows: list[dict]) -> list[dict]:
    """Fold count rows that are the same bird under different identity keys.

    The dashboard's keyed species list cannot survive one Dunnock arriving as
    two rows (#359). See `_fold_same_bird` for why that happens.
    """

    def combine(target: dict, row: dict) -> None:
        target["count"] = int(target.get("count") or 0) + int(row.get("count") or 0)
        target["visit_count"] = int(target.get("visit_count") or 0) + int(row.get("visit_count") or 0)
        row_time = row.get("latest_detection_time")
        target_time = target.get("latest_detection_time")
        if row_time is not None and (target_time is None or row_time > target_time):
            target["latest_detection_time"] = row_time
            target["latest_event"] = row.get("latest_event")

    merged = _fold_same_bird(rows, combine)
    merged.sort(key=lambda entry: int(entry.get("count") or 0), reverse=True)
    return merged


@dataclass(frozen=True)
class LeaderboardVisitCounts:
    """Visits in a leaderboard window and the one before it, as ``(window, previous)`` pairs."""

    by_key: dict[str, tuple[int, int]]
    # The visits of the one species the fold was asked to select, across every key it groups under.
    selected: tuple[int, int] = (0, 0)


def merge_species_leaderboard_rows(rows: list[dict]) -> list[dict]:
    """Fold leaderboard rows that are the same bird under different identity keys.

    The count path was folded for this in #359; the leaderboard was not, and an
    owner watched the duplicates multiply as each new detection resolved its
    identity while the older ones had not yet been backfilled (#386).
    """

    def combine(target: dict, row: dict) -> None:
        # A day total has no scores, so confidence is weighed by the stored captures it averaged.
        target_scored = int(target.get("window_scored_count", target.get("window_count")) or 0)
        row_scored = int(row.get("window_scored_count", row.get("window_count")) or 0)
        scored = target_scored + row_scored
        if scored:
            target["window_avg_confidence"] = (
                float(target.get("window_avg_confidence") or 0.0) * target_scored
                + float(row.get("window_avg_confidence") or 0.0) * row_scored
            ) / scored
        target["window_scored_count"] = scored
        target["window_count"] = int(target.get("window_count") or 0) + int(row.get("window_count") or 0)
        target["prev_count"] = int(target.get("prev_count") or 0) + int(row.get("prev_count") or 0)
        for field in (
            "window_confirmed_count",
            "window_audio_confirmed_count",
            "window_visit_count",
            "prev_visit_count",
        ):
            target[field] = int(target.get(field) or 0) + int(row.get(field) or 0)
        for field, pick in (("window_first_seen", min), ("window_last_seen", max)):
            left, right = target.get(field), row.get(field)
            if left is None or right is None:
                target[field] = left if right is None else right
            else:
                target[field] = pick(left, right)
        # Two groups' distinct-camera counts cannot be unioned after the fact. The
        # larger is the only figure that cannot claim more than was measured.
        target["window_camera_count"] = max(
            int(target.get("window_camera_count") or 0), int(row.get("window_camera_count") or 0)
        )

    merged = _fold_same_bird(rows, combine)
    merged.sort(key=lambda entry: int(entry.get("window_count") or 0), reverse=True)
    return merged


def _copy_alias_info(alias_info: dict) -> dict:
    copied = dict(alias_info)
    for key in ("display_labels", "match_names"):
        if isinstance(copied.get(key), list):
            copied[key] = list(copied[key])
    return copied


DETECTION_SELECT_COLUMNS = """d.id, d.detection_time, d.detection_index, d.score, d.display_name, d.category_name, d.frigate_event, d.camera_name,
                      d.is_hidden, d.frigate_score, d.sub_label, d.audio_confirmed, d.audio_species, d.audio_score,
                      d.temperature, d.weather_condition, d.weather_cloud_cover, d.weather_wind_speed, d.weather_wind_direction,
                      d.weather_precipitation, d.weather_rain, d.weather_snowfall, d.scientific_name, d.common_name, d.taxa_id,
                      d.video_classification_score, d.video_classification_label, d.video_classification_index,
                      d.video_classification_timestamp, d.video_classification_status, d.video_classification_error,
                      d.ai_analysis, d.ai_analysis_timestamp, d.manual_tagged, d.notified_at,
                      CASE WHEN f.detection_id IS NULL THEN 0 ELSE 1 END AS is_favorite,
                      d.video_classification_provider, d.video_classification_backend, d.video_classification_model_id, d.video_result_blocked,
                      d.frigate_status, d.frigate_missing_since, d.frigate_last_checked_at, d.frigate_last_error,
                      d.video_classification_input_source, d.video_classification_diagnostics,
                      d.species_id, d.model_artifact_id, d.model_output_index,
                      f.archive_snapshot_state, f.archive_clip_state, d.classification_input_json,
                      (SELECT i.classification_input_json FROM detection_initial_classifications i WHERE i.detection_id = d.id),
                      d.illuminance_lux, d.reading_agreement,
                      CASE WHEN d.reading_agreement = 'disagree' THEN (
                          SELECT json_object('display_name', i.display_name, 'category_name', i.category_name,
                                             'scientific_name', i.scientific_name, 'common_name', i.common_name,
                                             'score', i.score, 'model_output_index', i.model_output_index)
                          FROM detection_initial_classifications i WHERE i.detection_id = d.id
                      ) END,
                      d.classification_model_id, COALESCE(d.held_for_review, 0)"""


@dataclass(frozen=True)
class CaptureIdentity:
    """The names and taxon one or more captures store, without the captures themselves."""

    display_name: str
    category_name: str
    scientific_name: Optional[str] = None
    common_name: Optional[str] = None
    taxa_id: Optional[int] = None


@dataclass
class Detection:
    detection_time: datetime
    detection_index: int
    score: float
    display_name: str
    category_name: str
    frigate_event: str
    camera_name: str
    id: Optional[int] = None
    is_hidden: bool = False
    held_for_review: bool = False
    is_favorite: bool = False
    archive_state: Optional[str] = None
    classification_input: ClassificationEvidence | None = None
    initial_classification_input: ClassificationEvidence | None = None
    frigate_score: Optional[float] = None
    sub_label: Optional[str] = None
    manual_tagged: bool = False
    # Audio correlation fields
    audio_confirmed: bool = False
    audio_species: Optional[str] = None
    audio_score: Optional[float] = None
    # Weather fields
    temperature: Optional[float] = None
    weather_condition: Optional[str] = None
    weather_cloud_cover: Optional[float] = None
    weather_wind_speed: Optional[float] = None
    weather_wind_direction: Optional[float] = None
    weather_precipitation: Optional[float] = None
    weather_rain: Optional[float] = None
    weather_snowfall: Optional[float] = None
    # Light level in lx measured at the detection; None when nothing was measured.
    illuminance_lux: Optional[float] = None
    # Taxonomy fields
    scientific_name: Optional[str] = None
    common_name: Optional[str] = None
    taxa_id: Optional[int] = None
    # Canonical catalogue identity and artifact provenance (Phase 3)
    species_id: Optional[int] = None
    model_artifact_id: Optional[int] = None
    model_output_index: Optional[int] = None
    classification_model_id: Optional[str] = None
    notified_at: Optional[datetime] = None
    frigate_status: str = "present"
    frigate_missing_since: Optional[datetime] = None
    frigate_last_checked_at: Optional[datetime] = None
    frigate_last_error: Optional[str] = None
    # Video classification fields
    video_classification_score: Optional[float] = None
    video_classification_label: Optional[str] = None
    video_classification_index: Optional[int] = None
    video_classification_timestamp: Optional[datetime] = None
    video_classification_status: Optional[str] = None
    video_classification_error: Optional[str] = None
    video_classification_provider: Optional[str] = None
    video_classification_backend: Optional[str] = None
    video_classification_model_id: Optional[str] = None
    video_classification_input_source: Optional[str] = None
    video_classification_diagnostics: Optional[dict] = None
    # AI naturalist analysis fields
    ai_analysis: Optional[str] = None
    ai_analysis_timestamp: Optional[datetime] = None
    # Blocked label flag
    video_result_blocked: bool = False
    # Whether the snapshot and video readings name the same bird; None when never compared (#804).
    reading_agreement: Optional[str] = None
    # The first (snapshot) reading's names and score, read only when the readings disagree.
    snapshot_reading: Optional[dict] = None


@dataclass(frozen=True)
class SnapshotReading:
    """What the model said when the capture arrived, with the output that said it."""

    label: str
    score: float
    model_artifact_id: Optional[int]
    model_output_index: Optional[int]
    label_source: Optional[str]


@dataclass
class TimezoneRepairRow:
    id: int
    detection_time: datetime
    frigate_event: str
    camera_name: str
    display_name: str


def _normalize_species_lookup_name(value: str | None) -> str:
    """Normalize species names for accent-insensitive fallback matching."""
    if not value:
        return ""
    normalized = unicodedata.normalize("NFKD", value).casefold()
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    normalized = re.sub(r"[_\-]+", " ", normalized)
    normalized = re.sub(r"[^\w\s]", " ", normalized, flags=re.UNICODE)
    return re.sub(r"\s+", " ", normalized).strip()


def match_audio_history_visual_events(
    audio_items: list[dict],
    candidates: list[dict],
    *,
    window_seconds: int,
    camera_audio_mapping: dict[str, str],
) -> dict[int, str]:
    """Conservatively match audio rows to completed automatic video results."""
    resolved: dict[int, str] = {}
    bounded_window = max(0, int(window_seconds))

    for audio_item in audio_items:
        scientific_name = _normalize_species_lookup_name(audio_item.get("scientific_name"))
        audio_id = audio_item.get("id")
        if not scientific_name or not isinstance(audio_id, int):
            continue
        audio_time = _parse_datetime(audio_item.get("timestamp"))
        audio_time = (
            audio_time.replace(tzinfo=timezone.utc)
            if audio_time.tzinfo is None
            else audio_time.astimezone(timezone.utc)
        )
        audio_keys = {
            normalized
            for value in audio_item.get("_mapping_keys", set())
            if (normalized := normalize_mapping_key(value))
        }

        ranked: list[tuple[float, float, float, str]] = []
        for candidate in candidates:
            if _normalize_species_lookup_name(candidate.get("video_classification_label")) != scientific_name:
                continue
            candidate_time = _parse_datetime(candidate.get("detection_time"))
            candidate_time = (
                candidate_time.replace(tzinfo=timezone.utc)
                if candidate_time.tzinfo is None
                else candidate_time.astimezone(timezone.utc)
            )
            delta = abs((candidate_time - audio_time).total_seconds())
            if delta > bounded_window:
                continue

            mapping_value = camera_audio_mapping.get(str(candidate.get("camera_name") or ""))
            wildcard_mapping, mapping_keys = parse_mapping_filter_values(mapping_value)
            if not wildcard_mapping and not audio_keys.intersection(mapping_keys):
                continue

            event_id = str(candidate.get("frigate_event") or "").strip()
            if not event_id:
                continue
            score = float(candidate.get("video_classification_score") or 0.0)
            ranked.append((delta, -score, -candidate_time.timestamp(), event_id))

        if ranked:
            ranked.sort()
            resolved[audio_id] = ranked[0][3]

    return resolved


def _row_to_detection(row: aiosqlite.Row) -> Detection:
    """Convert a database row to a Detection object."""
    d = Detection(
        id=row[0],
        detection_time=_parse_datetime(row[1]),
        detection_index=row[2],
        score=row[3],
        display_name=row[4],
        category_name=row[5],
        frigate_event=row[6],
        camera_name=row[7],
        is_hidden=bool(row[8]) if len(row) > 8 else False,
        frigate_score=row[9] if len(row) > 9 else None,
        sub_label=normalize_sub_label(row[10]) if len(row) > 10 else None,
        audio_confirmed=bool(row[11]) if len(row) > 11 else False,
        audio_species=row[12] if len(row) > 12 else None,
        audio_score=row[13] if len(row) > 13 else None,
        temperature=row[14] if len(row) > 14 else None,
        weather_condition=row[15] if len(row) > 15 else None,
        weather_cloud_cover=row[16] if len(row) > 16 else None,
        weather_wind_speed=row[17] if len(row) > 17 else None,
        weather_wind_direction=row[18] if len(row) > 18 else None,
        weather_precipitation=row[19] if len(row) > 19 else None,
        weather_rain=row[20] if len(row) > 20 else None,
        weather_snowfall=row[21] if len(row) > 21 else None,
        scientific_name=row[22] if len(row) > 22 else None,
        common_name=row[23] if len(row) > 23 else None,
        taxa_id=row[24] if len(row) > 24 else None,
    )

    # Optional video fields (might not be in row if using older query)
    if len(row) > 25:
        d.video_classification_score = row[25]
        d.video_classification_label = row[26]
        d.video_classification_index = row[27]
        d.video_classification_timestamp = _parse_datetime(row[28]) if row[28] else None
        d.video_classification_status = row[29]
        d.video_classification_error = row[30] if len(row) > 30 else None

    # Optional AI analysis fields
    if len(row) > 31:
        d.ai_analysis = row[31]
        d.ai_analysis_timestamp = _parse_datetime(row[32]) if row[32] else None

    if len(row) > 33:
        d.manual_tagged = bool(row[33])

    if len(row) > 34:
        d.notified_at = _parse_datetime(row[34]) if row[34] else None

    if len(row) > 35:
        d.is_favorite = bool(row[35])

    if len(row) > 36:
        d.video_classification_provider = row[36]

    if len(row) > 37:
        d.video_classification_backend = row[37]

    if len(row) > 38:
        d.video_classification_model_id = row[38]

    if len(row) > 39:
        d.video_result_blocked = bool(row[39])

    if len(row) > 40:
        d.frigate_status = row[40] or "present"
    if len(row) > 41:
        d.frigate_missing_since = _parse_datetime(row[41]) if row[41] else None
    if len(row) > 42:
        d.frigate_last_checked_at = _parse_datetime(row[42]) if row[42] else None
    if len(row) > 43:
        d.frigate_last_error = row[43]
    if len(row) > 44:
        d.video_classification_input_source = row[44]
    if len(row) > 45 and row[45]:
        try:
            parsed_diagnostics = json.loads(row[45])
            d.video_classification_diagnostics = parsed_diagnostics if isinstance(parsed_diagnostics, dict) else None
        except (TypeError, ValueError, json.JSONDecodeError):
            d.video_classification_diagnostics = None

    if len(row) > 48:
        d.species_id = row[46]
        d.model_artifact_id = row[47]
        d.model_output_index = row[48]

    if len(row) > 50 and d.is_favorite:
        d.archive_state = derive_archive_state(row[49], row[50])

    if len(row) > 52:
        d.classification_input = _parse_classification_input(row[51])
        d.initial_classification_input = _parse_classification_input(row[52])

    if len(row) > 53:
        d.illuminance_lux = row[53]

    if len(row) > 55:
        d.reading_agreement = row[54]
        d.snapshot_reading = _parse_snapshot_reading(row[55])

    if len(row) > 56:
        d.classification_model_id = row[56]

    if len(row) > 57:
        d.held_for_review = bool(row[57])

    return d


def _parse_snapshot_reading(value: object) -> dict | None:
    if not isinstance(value, (str, bytes)):
        return None
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _parse_classification_input(value: object) -> ClassificationEvidence | None:
    if not isinstance(value, (str, bytes)):
        return None
    try:
        return ClassificationEvidence.model_validate_json(value)
    except ValidationError:
        return None


def _classification_input_json(evidence: ClassificationEvidence | None) -> str | None:
    return evidence.model_dump_json() if evidence else None


ARCHIVE_STATES = ("pending", "durable", "unavailable", "failed")


def derive_archive_state(snapshot_state: object, clip_state: object) -> str:
    """One word for what a favourite's archive holds.

    durable: the photograph is archived and the clip is archived or was honestly never there.
    unavailable: neither Frigate nor the cache had anything to keep. failed: an attempt that
    should have worked did not. pending: still to do.
    """
    snapshot = str(snapshot_state or "pending")
    clip = str(clip_state or "pending")
    if snapshot == "failed" or clip == "failed":
        return "failed"
    if snapshot == "pending" or clip == "pending":
        return "pending"
    if snapshot == "durable":
        return "durable"
    return "unavailable"


class DetectionRepository:
    def __init__(self, db: aiosqlite.Connection) -> None:
        self.db = db
        self._table_exists_cache: dict[str, bool] = {}

    async def get_initial_classification_labels(self, frigate_event: str) -> list[str] | None:
        if not await self._table_exists("detection_initial_classifications"):
            return None
        async with self.db.execute(
            """SELECT i.category_name, i.scientific_name, i.common_name, i.display_name
               FROM detection_initial_classifications i
               JOIN detections d ON d.id = i.detection_id WHERE d.frigate_event = ?""",
            (frigate_event,),
        ) as cursor:
            row = await cursor.fetchone()
        return list(dict.fromkeys(str(label) for label in row if label)) if row is not None else None

    async def get_snapshot_reading(self, frigate_event: str) -> SnapshotReading | None:
        """The capture's first reading as the model gave it, for comparing a later reading with."""
        if not await self._table_exists("detection_initial_classifications"):
            return None
        async with self.db.execute(
            """SELECT i.category_name, i.score, i.model_artifact_id, i.model_output_index, i.label_source
               FROM detection_initial_classifications i
               JOIN detections d ON d.id = i.detection_id WHERE d.frigate_event = ?""",
            (frigate_event,),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return None
        return SnapshotReading(
            label=str(row[0]),
            score=float(row[1]),
            model_artifact_id=row[2],
            model_output_index=row[3],
            label_source=row[4],
        )

    async def get_initial_label_source(self, frigate_event: str) -> str | None:
        """Where the first stored label came from, or None when it was not recorded."""
        if not await self._table_exists("detection_initial_classifications"):
            return None
        async with self.db.execute(
            """SELECT i.label_source FROM detection_initial_classifications i
               JOIN detections d ON d.id = i.detection_id WHERE d.frigate_event = ?""",
            (frigate_event,),
        ) as cursor:
            row = await cursor.fetchone()
        return str(row[0]) if row is not None and row[0] else None

    async def has_unchanged_initial_label_from(self, frigate_event: str, label_source: str) -> bool:
        """Whether the stored label is still the first one, and that one came from ``label_source``.

        Any later write that changed the species or its score (a better classification, a
        video result, an owner choice) means the current label no longer rests on that source.
        """
        if not await self._table_exists("detection_initial_classifications"):
            return False
        async with self.db.execute(
            """SELECT 1 FROM detection_initial_classifications i
               JOIN detections d ON d.id = i.detection_id
               WHERE d.frigate_event = ? AND i.label_source = ?
                 AND d.category_name = i.category_name AND d.score = i.score""",
            (frigate_event, label_source),
        ) as cursor:
            return await cursor.fetchone() is not None

    async def _record_initial_label_source(self, frigate_event: str, label_source: str) -> None:
        if await self._table_exists("detection_initial_classifications"):
            await self.db.execute(
                """UPDATE detection_initial_classifications SET label_source = ?
                   WHERE detection_id = (SELECT id FROM detections WHERE frigate_event = ?)""",
                (label_source, frigate_event),
            )

    async def get_owner_species_choice_labels(self, frigate_event: str) -> list[str] | None:
        if not await self._table_exists("detection_species_choices"):
            return None
        async with self.db.execute(
            """SELECT c.category_name, c.scientific_name, c.common_name, c.display_name
               FROM detection_species_choices c JOIN detections d ON d.id = c.detection_id
               WHERE d.frigate_event = ?""",
            (frigate_event,),
        ) as cursor:
            row = await cursor.fetchone()
        return list(dict.fromkeys(str(label) for label in row if label)) if row is not None else None

    async def _record_owner_species_choice(self, frigate_event: str) -> None:
        if await self._table_exists("detection_species_choices"):
            await self.db.execute(
                """INSERT OR REPLACE INTO detection_species_choices
                   (detection_id, category_name, display_name, scientific_name, common_name)
                   SELECT id, category_name, display_name, scientific_name, common_name
                   FROM detections WHERE frigate_event = ?""",
                (frigate_event,),
            )

    async def replace_snapshot_candidates(
        self,
        frigate_event: str,
        candidates: list[dict],
    ) -> None:
        if not await self._table_exists("snapshot_candidates"):
            return
        previous = {row["candidate_id"]: row for row in await self.list_snapshot_candidates(frigate_event)}
        now = serialize_storage_datetime(utc_naive_now())
        await self.db.execute(
            "DELETE FROM snapshot_candidates WHERE frigate_event = ?",
            (frigate_event,),
        )
        for candidate in candidates:
            crop_box = candidate.get("crop_box")
            crop_box_json = json.dumps(crop_box) if crop_box is not None else None
            await self.db.execute(
                """
                INSERT INTO snapshot_candidates (
                    frigate_event,
                    candidate_id,
                    frame_index,
                    frame_offset_seconds,
                    source_mode,
                    clip_variant,
                    crop_box_json,
                    crop_confidence,
                    crop_strategy,
                    classifier_label,
                    classifier_score,
                    ranking_score,
                    selected,
                    thumbnail_ref,
                    image_ref,
                    snapshot_source,
                    content_sha256,
                    created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    frigate_event,
                    str(candidate.get("candidate_id") or ""),
                    int(candidate.get("frame_index") or 0),
                    candidate.get("frame_offset_seconds"),
                    str(candidate.get("source_mode") or "full_frame"),
                    str(candidate.get("clip_variant") or "event"),
                    crop_box_json,
                    candidate.get("crop_confidence"),
                    candidate.get("crop_strategy"),
                    candidate.get("classifier_label"),
                    candidate.get("classifier_score"),
                    float(candidate.get("ranking_score") or 0.0),
                    1 if bool(candidate.get("selected")) else 0,
                    candidate.get("thumbnail_ref"),
                    candidate.get("image_ref"),
                    candidate.get("snapshot_source"),
                    candidate.get("content_sha256"),
                    candidate.get("created_at")
                    or previous.get(str(candidate.get("candidate_id") or ""), {}).get("created_at")
                    or now,
                ),
            )
        await self.db.commit()

    async def list_snapshot_candidates(self, frigate_event: str) -> list[dict]:
        if not await self._table_exists("snapshot_candidates"):
            return []
        dismissed = "0"
        if await self._table_exists("snapshot_candidate_dismissals"):
            dismissed = """EXISTS (SELECT 1 FROM snapshot_candidate_dismissals x
                WHERE x.frigate_event = snapshot_candidates.frigate_event
                  AND x.candidate_id = snapshot_candidates.candidate_id
                  AND x.content_identity = COALESCE(snapshot_candidates.content_sha256, snapshot_candidates.candidate_id))"""
        async with self.db.execute(
            f"""
            SELECT
                candidate_id,
                frame_index,
                frame_offset_seconds,
                source_mode,
                clip_variant,
                crop_box_json,
                crop_confidence,
                crop_strategy,
                classifier_label,
                classifier_score,
                ranking_score,
                selected,
                thumbnail_ref,
                image_ref,
                snapshot_source,
                content_sha256,
                created_at, {dismissed} AS photo_hidden
            FROM snapshot_candidates
            WHERE frigate_event = ?
            ORDER BY ranking_score DESC, frame_index ASC, candidate_id ASC
            """,
            (frigate_event,),
        ) as cursor:
            rows = await cursor.fetchall()

        result: list[dict] = []
        for row in rows:
            crop_box = None
            if row[5]:
                try:
                    crop_box = json.loads(row[5])
                except Exception:
                    crop_box = None
            result.append(
                {
                    "candidate_id": row[0],
                    "frame_index": row[1],
                    "frame_offset_seconds": row[2],
                    "source_mode": row[3],
                    "clip_variant": row[4],
                    "crop_box": crop_box,
                    "crop_confidence": row[6],
                    "crop_strategy": row[7],
                    "classifier_label": row[8],
                    "classifier_score": row[9],
                    "ranking_score": row[10],
                    "selected": bool(row[11]),
                    "thumbnail_ref": row[12],
                    "image_ref": row[13],
                    "snapshot_source": row[14],
                    "content_sha256": row[15],
                    "created_at": row[16],
                    "photo_hidden": bool(row[17]) and not bool(row[11]),
                }
            )
        return result

    async def list_snapshot_recovery_candidates(self, after_id: int, *, limit: int = 100) -> list[tuple[int, str]]:
        async with self.db.execute(
            "SELECT id, frigate_event FROM detections WHERE id>? ORDER BY id LIMIT ?", (after_id, limit)
        ) as cursor:
            rows = await cursor.fetchall()
        return [(int(row[0]), str(row[1])) for row in rows]

    async def set_snapshot_candidate_dismissals(
        self,
        event_id: str,
        candidate_ids: Sequence[str],
        dismissed: bool,
        *,
        expected_content_identities: Mapping[str, str] | None = None,
        verified_digests: Mapping[str, str] | None = None,
        stale_selection: Collection[str] = frozenset(),
    ) -> list[dict[str, str]] | None:
        """Remove or restore the candidates of one photo choice together, in one transaction.

        Returns the dismissals this call created or cleared, each with the pixels it is bound
        to, so an Undo can restore exactly those. A removal that already stood is left alone and
        not reported. When ``verified_digests`` supplies a SHA-256 for a legacy candidate that has
        no stored digest yet, the digest is bound to the candidate and its dismissal in the same
        transaction so a later identical regeneration keeps Undo working. Restoring with an
        expected identity map leaves a dismissal bound to other pixels — or any member missing
        from a supplied map — in place. Returns None when a candidate is gone or its pixels
        changed while the removal was written.

        ``stale_selection`` names marked members the caller has proved are not the photo in use;
        their marks are cleared in the same transaction so they can be removed.
        """
        by_id = {item["candidate_id"]: item for item in await self.list_snapshot_candidates(event_id)}
        members = [by_id.get(candidate_id) for candidate_id in candidate_ids]
        if any(member is None for member in members):
            return None
        found = [member for member in members if member is not None]
        if dismissed and any(member["selected"] and member["candidate_id"] not in stale_selection for member in found):
            raise ValueError(CHOOSE_ANOTHER_PHOTOGRAPH_FIRST)
        changed: list[dict[str, str]] = []
        try:
            if dismissed:
                for member in found:
                    if member["selected"]:
                        await self.db.execute(
                            """UPDATE snapshot_candidates SET selected = 0, updated_at = CURRENT_TIMESTAMP
                            WHERE frigate_event = ? AND candidate_id = ?""",
                            (event_id, member["candidate_id"]),
                        )
            for member in found:
                candidate_id = member["candidate_id"]
                if dismissed:
                    if member["photo_hidden"]:
                        continue
                    legacy_digest = (verified_digests or {}).get(candidate_id)
                    if not member.get("content_sha256") and legacy_digest:
                        await self.db.execute(
                            """UPDATE snapshot_candidates SET content_sha256 = ?
                            WHERE frigate_event = ? AND candidate_id = ?
                              AND content_sha256 IS NULL AND selected = 0""",
                            (legacy_digest, event_id, candidate_id),
                        )
                        identity = legacy_digest
                    else:
                        identity = member.get("content_sha256") or candidate_id
                    await self.db.execute(
                        """INSERT INTO snapshot_candidate_dismissals (frigate_event, candidate_id, content_identity)
                        SELECT frigate_event, candidate_id, COALESCE(content_sha256, candidate_id)
                        FROM snapshot_candidates WHERE frigate_event = ? AND candidate_id = ? AND selected = 0
                          AND COALESCE(content_sha256, candidate_id) = ?
                        ON CONFLICT(frigate_event, candidate_id)
                        DO UPDATE SET content_identity = excluded.content_identity""",
                        (event_id, candidate_id, identity),
                    )
                    if await self._last_statement_changes() == 0:
                        async with self.db.execute(
                            "SELECT selected FROM snapshot_candidates WHERE frigate_event = ? AND candidate_id = ?",
                            (event_id, candidate_id),
                        ) as cursor:
                            current = await cursor.fetchone()
                        await self.db.rollback()
                        if current and current[0]:
                            raise ValueError(CHOOSE_ANOTHER_PHOTOGRAPH_FIRST)
                        return None
                    changed.append({"candidate_id": candidate_id, "content_identity": identity})
                else:
                    if expected_content_identities is not None:
                        expected = expected_content_identities.get(candidate_id)
                        if not expected:
                            continue
                    else:
                        expected = None
                    async with self.db.execute(
                        """DELETE FROM snapshot_candidate_dismissals
                        WHERE frigate_event = ? AND candidate_id = ? AND (? IS NULL OR content_identity = ?)
                        RETURNING content_identity""",
                        (event_id, candidate_id, expected, expected),
                    ) as cursor:
                        cleared = await cursor.fetchone()
                    if cleared is not None:
                        changed.append({"candidate_id": candidate_id, "content_identity": str(cleared[0])})
            await self.db.commit()
        except BaseException:
            await self.db.rollback()
            raise
        return changed

    async def is_as_recorded_dismissed(self, frigate_event: str) -> bool:
        if not await self._table_exists("snapshot_candidate_dismissals"):
            return False
        async with self.db.execute(
            """SELECT 1 FROM snapshot_candidate_dismissals
            WHERE frigate_event = ? AND candidate_id = ? LIMIT 1""",
            (frigate_event, AS_RECORDED_CANDIDATE_ID),
        ) as cursor:
            return await cursor.fetchone() is not None

    async def dismiss_as_recorded_snapshot(
        self,
        event_id: str,
        dismissed: bool,
        *,
        is_current: bool,
        expected_content_identity: str | None = None,
    ) -> list[dict[str, str]] | None:
        """Remove or restore the camera's own snapshot; returns the dismissal changed, None without a capture."""
        async with self.db.execute(
            "SELECT 1 FROM detections WHERE frigate_event = ? LIMIT 1",
            (event_id,),
        ) as cursor:
            if await cursor.fetchone() is None:
                return None
        if dismissed and is_current:
            raise ValueError(CHOOSE_ANOTHER_PHOTOGRAPH_FIRST)
        target = {"candidate_id": AS_RECORDED_CANDIDATE_ID, "content_identity": AS_RECORDED_CANDIDATE_ID}
        if dismissed:
            await self.db.execute(
                """INSERT INTO snapshot_candidate_dismissals (frigate_event, candidate_id, content_identity)
                VALUES (?, ?, ?)
                ON CONFLICT(frigate_event, candidate_id) DO NOTHING""",
                (event_id, AS_RECORDED_CANDIDATE_ID, AS_RECORDED_CANDIDATE_ID),
            )
        elif expected_content_identity not in (None, AS_RECORDED_CANDIDATE_ID):
            return []
        else:
            await self.db.execute(
                "DELETE FROM snapshot_candidate_dismissals WHERE frigate_event = ? AND candidate_id = ?",
                (event_id, AS_RECORDED_CANDIDATE_ID),
            )
        changed = await self._last_statement_changes() > 0
        await self.db.commit()
        return [target] if changed else []

    async def bind_legacy_snapshot_candidate_dismissal(self, event_id: str, candidate_id: str, digest: str) -> None:
        """Bind verified legacy pixels inside the caller's candidate replacement transaction."""
        await self.db.execute(
            """UPDATE snapshot_candidate_dismissals SET content_identity = ?
            WHERE frigate_event = ? AND candidate_id = ? AND content_identity = candidate_id
              AND EXISTS (SELECT 1 FROM snapshot_candidates s
                  WHERE s.frigate_event = snapshot_candidate_dismissals.frigate_event
                    AND s.candidate_id = snapshot_candidate_dismissals.candidate_id
                    AND s.content_sha256 IS NULL AND s.selected = 0)""",
            (digest, event_id, candidate_id),
        )

    async def get_selected_snapshot_candidate(self, frigate_event: str) -> Optional[dict]:
        candidates = await self.list_snapshot_candidates(frigate_event)
        for candidate in candidates:
            if candidate.get("selected"):
                return candidate
        return candidates[0] if candidates else None

    async def mark_selected_snapshot_candidate(
        self,
        frigate_event: str,
        candidate_id: Optional[str],
    ) -> None:
        """Mark the currently applied snapshot candidate for an event.

        Passing None clears selection, which is used when reverting to the
        original Frigate snapshot.
        """
        if not await self._table_exists("snapshot_candidates"):
            return
        await self.db.execute(
            """
            UPDATE snapshot_candidates
            SET selected = 0, updated_at = CURRENT_TIMESTAMP
            WHERE frigate_event = ?
            """,
            (frigate_event,),
        )
        if candidate_id:
            await self.db.execute(
                """
                UPDATE snapshot_candidates
                SET selected = 1, updated_at = CURRENT_TIMESTAMP
                WHERE frigate_event = ? AND candidate_id = ?
                """,
                (frigate_event, candidate_id),
            )
        await self.db.commit()

    async def replace_video_top_frames(
        self,
        frigate_event: str,
        frames: list[dict],
    ) -> None:
        if not await self._table_exists("video_classification_top_frames"):
            return
        await self.db.execute(
            "DELETE FROM video_classification_top_frames WHERE frigate_event = ?",
            (frigate_event,),
        )
        for frame in frames:
            await self.db.execute(
                """
                INSERT INTO video_classification_top_frames (
                    frigate_event,
                    clip_variant,
                    frame_index,
                    frame_offset_seconds,
                    frame_score,
                    top_label,
                    top_score,
                    rank
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    frigate_event,
                    str(frame.get("clip_variant") or "event"),
                    int(frame.get("frame_index") or 0),
                    frame.get("frame_offset_seconds"),
                    float(frame.get("frame_score") or 0.0),
                    frame.get("top_label"),
                    frame.get("top_score"),
                    int(frame.get("rank") or 0),
                ),
            )
        await self.db.commit()

    async def list_video_top_frames(self, frigate_event: str) -> list[dict]:
        if not await self._table_exists("video_classification_top_frames"):
            return []
        async with self.db.execute(
            """
            SELECT
                clip_variant,
                frame_index,
                frame_offset_seconds,
                frame_score,
                top_label,
                top_score,
                rank
            FROM video_classification_top_frames
            WHERE frigate_event = ?
            ORDER BY rank ASC, frame_index ASC
            """,
            (frigate_event,),
        ) as cursor:
            rows = await cursor.fetchall()
        return [
            {
                "clip_variant": row[0],
                "frame_index": row[1],
                "frame_offset_seconds": row[2],
                "frame_score": row[3],
                "top_label": row[4],
                "top_score": row[5],
                "rank": row[6],
            }
            for row in rows
        ]

    @staticmethod
    def _canonical_key_sql(
        *,
        detection_alias: str = "d",
        taxonomy_alias: str | None = "tc",
    ) -> str:
        """The key that decides whether two detections are the same bird.

        Catalogue identity first, then the older text keys for rows the
        catalogue cannot identify, so nothing that groups today stops grouping.

        A scientific name is not stable. When a taxon is split, lumped or
        synonymised, `Parus caeruleus` and `Cyanistes caeruleus` become two
        different birds to anything keying on the text, and history divides with
        nothing to warn anyone. The catalogue's opaque `species_id` does not
        move when a name does.

        Each source is namespaced because `species_id` and `taxa_id` are
        integers from different databases with overlapping ranges: on a live
        install `taxa_id` spans 487 to 1,289,423 and `species_id` spans 1,391 to
        17,542. Cast bare into one key space they would merge unrelated species.
        `'species:' || NULL` is NULL, so an absent id still falls through.
        """
        taxon_id = (
            f"COALESCE({detection_alias}.taxa_id, {taxonomy_alias}.taxa_id)"
            if taxonomy_alias
            else f"{detection_alias}.taxa_id"
        )
        scientific = (
            f"COALESCE({detection_alias}.scientific_name, {taxonomy_alias}.scientific_name)"
            if taxonomy_alias
            else f"{detection_alias}.scientific_name"
        )
        return (
            f"COALESCE("
            f"'species:' || CAST({detection_alias}.species_id AS TEXT), "
            f"'taxon:' || CAST({taxon_id} AS TEXT), "
            f"'name:' || LOWER({scientific}), "
            f"'label:' || LOWER({detection_alias}.display_name))"
        )

    @staticmethod
    def _taxonomy_join_sql(*, detection_alias: str = "d", taxonomy_alias: str = "tc") -> str:
        return (
            f"LEFT JOIN taxonomy_cache {taxonomy_alias} "
            f"ON ("
            # Keep each OR arm indexable. Nesting the scientific/common-name
            # alternatives under a null check makes SQLite scan taxonomy_cache
            # per capture, despite the existing lowercased-name indexes (#762).
            f"LOWER({taxonomy_alias}.scientific_name) = "
            f"LOWER(COALESCE({detection_alias}.scientific_name, {detection_alias}.display_name)) "
            f"OR ({detection_alias}.scientific_name IS NULL AND "
            f"LOWER({taxonomy_alias}.common_name) = LOWER({detection_alias}.display_name))"
            f")"
        )

    async def _build_canonical_species_condition(
        self,
        *,
        detection_alias: str,
        species_name: str,
        has_taxonomy_cache: bool,
    ) -> tuple[str, list]:
        match = await self.species_match(species_name)
        return species_match_sql(match, detection_alias, taxonomy_joined=has_taxonomy_cache)

    async def species_match(self, species_name: str) -> SpeciesMatch:
        """The terms a filter for one species name matches, from ``resolve_species_aliases``.

        A hidden label (Unknown Bird and its kin) matches by label across four columns; any other
        name by its resolved taxon id, scientific name and the names it is known by.
        """
        if should_hide_species_label(species_name):
            exact_labels = [str(label).strip().lower() for label in hidden_species_exact_labels() if str(label).strip()]
            fragments = [
                str(fragment).strip().lower() for fragment in hidden_species_substrings() if str(fragment).strip()
            ]
            if exact_labels or fragments:
                return SpeciesMatch(
                    labels=tuple(dict.fromkeys(exact_labels)),
                    label_patterns=tuple(f"%{fragment}%" for fragment in fragments),
                )

        alias_info = await self.resolve_species_aliases(species_name)
        taxa_id = alias_info.get("taxa_id")
        scientific_name = alias_info.get("scientific_name")
        match_names = [str(name).strip() for name in (alias_info.get("match_names") or []) if str(name).strip()]
        match = SpeciesMatch(
            taxa_ids=(taxa_id,) if taxa_id is not None else (),
            scientific_names=(scientific_name,) if scientific_name else (),
            names=tuple(dict.fromkeys(name.lower() for name in match_names)),
        )
        if match == SpeciesMatch():
            return SpeciesMatch(display_names=(species_name,))
        return match

    async def _canonical_species_query_parts(
        self,
        *,
        detection_alias: str,
        species_name: str,
    ) -> tuple[str, str, list]:
        # No join. Its only job was to reach a detection whose own scientific
        # name is absent, through its display name, to the species searched
        # for, and the alias resolver already produces those names. The join
        # cost a scan of the whole taxonomy cache per detection row, because
        # its conditions are ORs across different columns wrapped in LOWER(),
        # which no index can serve.
        join_sql = ""
        condition, params = await self._build_canonical_species_condition(
            detection_alias=detection_alias,
            species_name=species_name,
            has_taxonomy_cache=False,
        )

        # Grouping keys on catalogue identity, so filtering has to follow it or
        # the two disagree: the leaderboard merges a renamed taxon into one row,
        # and opening that row shows only the rows still carrying the name that
        # was searched for.
        #
        # Resolved to concrete ids first rather than left as a subquery. A
        # subquery here is evaluated once, but it still scans the whole
        # detections table, and this runs on the events list where a species
        # filter was already the slowest of the three filters. Measured on a
        # 96,108 row database: 54ms as a subquery against 16ms resolved.
        identity_ids = await self._species_ids_for_name(species_name)
        if identity_ids:
            placeholders = ",".join(["?"] * len(identity_ids))
            condition = f"(({condition}) OR {detection_alias}.species_id IN ({placeholders}))"
            params = [*params, *identity_ids]
        return join_sql, condition, params

    async def _species_ids_for_name(self, species_name: str) -> list[int]:
        """Catalogue identities already recorded against this name.

        Read from `detections` rather than the catalogue: the identity we want is
        the one history actually carries, and it keeps this inside one database
        (§3).

        Each arm is a bare `LOWER(column)` so the lowercased-name indexes can
        serve it. Wrapping `common_name` in `COALESCE` to tolerate NULL cost the
        index and took this from 7ms to 46ms on a 96,108 row database; a NULL
        simply does not match, which is the behaviour wanted anyway.
        """
        name = str(species_name or "").strip()
        if not name:
            return []
        async with self.db.execute(
            """
            SELECT DISTINCT species_id FROM detections
            WHERE species_id IS NOT NULL
              AND (LOWER(scientific_name) = LOWER(?) OR LOWER(display_name) = LOWER(?)
                   OR LOWER(common_name) = LOWER(?))
            """,
            (name, name, name),
        ) as cursor:
            rows = await cursor.fetchall()
        return [int(row[0]) for row in rows if row and row[0] is not None]

    async def _last_statement_changes(self) -> int:
        """Return rows changed by the most recent write statement on this connection."""
        cursor = await self.db.execute("SELECT changes()")
        row = await cursor.fetchone()
        await cursor.close()
        return int(row[0]) if row and row[0] is not None else 0

    async def lock_for_write(self) -> None:
        """Take the write lock, so that what is read next is still true when it is written.

        The write that follows commits and lets go of it; returning the connection does too.
        """
        if not self.db.in_transaction:
            await self.db.execute("BEGIN IMMEDIATE")

    async def _sealed_day_before(self, capture: int | str) -> "SealedDayCapture | None":
        """Call before any write that can publish, hold back or delete a capture (#1389).

        A capture still waiting when its day's totals were sealed is in none of them; ``_sealed_day_after``
        keeps them in step with it.
        """
        from app.repositories.sealed_day_repository import SealedDayRepository

        return await SealedDayRepository(self.db).before_write(capture)

    async def _sealed_day_after(self, earlier: "SealedDayCapture | None") -> None:
        """Call after that write, before it is committed."""
        from app.repositories.sealed_day_repository import SealedDayRepository

        await SealedDayRepository(self.db).after_write(earlier)

    async def _table_exists(self, table_name: str) -> bool:
        cached = self._table_exists_cache.get(table_name)
        if cached is not None:
            return cached
        async with self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ? LIMIT 1",
            (table_name,),
        ) as cursor:
            row = await cursor.fetchone()
        exists = row is not None
        self._table_exists_cache[table_name] = exists
        return exists

    _ALLOWED_PRAGMA_TABLES: frozenset[str] = frozenset(
        {
            "detections",
            "taxonomy_cache",
            "species_daily_rollup",
            "species_info_cache",
            "classification_feedback",
            "oauth_tokens",
            "snapshot_candidates",
            "video_classification_top_frames",
        }
    )

    async def _table_columns(self, table_name: str) -> set[str]:
        if table_name not in self._ALLOWED_PRAGMA_TABLES:
            raise ValueError(f"Unexpected table name passed to _table_columns: {table_name!r}")
        if not await self._table_exists(table_name):
            return set()
        async with self.db.execute(f"PRAGMA table_info({table_name})") as cursor:
            rows = await cursor.fetchall()
        return {row[1] for row in rows if row and len(row) > 1}

    async def get_by_frigate_event(self, frigate_event: str) -> Optional[Detection]:
        async with self.db.execute(
            f"""SELECT {DETECTION_SELECT_COLUMNS}
               FROM detections d
               LEFT JOIN detection_favorites f ON f.detection_id = d.id
               WHERE d.frigate_event = ?""",
            (frigate_event,),
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                return _row_to_detection(row)
            return None

    async def get_by_frigate_events(self, frigate_events: Collection[str]) -> dict[str, Detection]:
        """Many detections by event id in a few bounded queries, keyed by event id; missing ids are absent."""
        wanted = list(dict.fromkeys(frigate_events))
        found: dict[str, Detection] = {}
        for start in range(0, len(wanted), _EVENT_LOOKUP_CHUNK):
            chunk = wanted[start : start + _EVENT_LOOKUP_CHUNK]
            placeholders = ",".join("?" for _ in chunk)
            async with self.db.execute(
                f"""SELECT {DETECTION_SELECT_COLUMNS}
                   FROM detections d
                   LEFT JOIN detection_favorites f ON f.detection_id = d.id
                   WHERE d.frigate_event IN ({placeholders})""",
                chunk,
            ) as cursor:
                for row in await cursor.fetchall():
                    detection = _row_to_detection(row)
                    found[detection.frigate_event] = detection
        return found

    async def has_recent_detection_for_species(
        self,
        camera: str,
        display_name: str,
        within_minutes: int,
    ) -> bool:
        """Return True if a non-hidden detection of the same display_name exists
        on the given camera within the last `within_minutes` minutes.

        Used by the nest-mode dedupe guard so a continuously-present nesting
        bird does not produce a fresh detection per Frigate event.
        """
        if not camera or not display_name or within_minutes <= 0:
            return False
        async with self.db.execute(
            """SELECT 1 FROM detections
               WHERE camera_name = ?
                 AND LOWER(display_name) = LOWER(?)
                 AND COALESCE(is_hidden, 0) = 0
                 AND detection_time >= datetime('now', ?)
               LIMIT 1""",
            (camera, display_name, f"-{int(within_minutes)} minutes"),
        ) as cursor:
            row = await cursor.fetchone()
            return row is not None

    async def get_by_id(self, detection_id: int) -> Optional[Detection]:
        async with self.db.execute(
            f"""SELECT {DETECTION_SELECT_COLUMNS}
               FROM detections d
               LEFT JOIN detection_favorites f ON f.detection_id = d.id
               WHERE d.id = ?""",
            (detection_id,),
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                return _row_to_detection(row)
            return None

    async def count_timezone_repair_rows(self, *, detected_after: datetime | None = None) -> int:
        query = """
            SELECT COUNT(*)
            FROM detections
            WHERE frigate_event IS NOT NULL
              AND frigate_event != ''
        """
        params: list[object] = []
        if detected_after is not None:
            query += " AND datetime(detection_time) >= datetime(?)"
            params.append(detected_after.strftime("%Y-%m-%d %H:%M:%S"))
        async with self.db.execute(query, params) as cursor:
            row = await cursor.fetchone()
        return int(row[0] or 0) if row else 0

    async def list_timezone_repair_rows(
        self,
        *,
        detected_after: datetime | None = None,
        limit: int | None = None,
    ) -> list[TimezoneRepairRow]:
        query = """
            SELECT id, detection_time, frigate_event, camera_name, display_name
            FROM detections
            WHERE frigate_event IS NOT NULL
              AND frigate_event != ''
        """
        params: list[object] = []
        if detected_after is not None:
            query += " AND datetime(detection_time) >= datetime(?)"
            params.append(detected_after.strftime("%Y-%m-%d %H:%M:%S"))
        query += " ORDER BY detection_time DESC"
        if limit is not None:
            query += " LIMIT ?"
            params.append(int(limit))

        async with self.db.execute(query, params) as cursor:
            rows = await cursor.fetchall()
        return [
            TimezoneRepairRow(
                id=int(row[0]),
                detection_time=_parse_datetime(row[1]),
                frigate_event=str(row[2]),
                camera_name=str(row[3] or ""),
                display_name=str(row[4] or ""),
            )
            for row in rows
        ]

    async def update_detection_time_by_id(self, detection_id: int, detection_time: datetime) -> int:
        await self.db.execute(
            "UPDATE detections SET detection_time = ? WHERE id = ?",
            (detection_time, detection_id),
        )
        await self.db.commit()
        return await self._last_statement_changes()

    async def get_recent_full_visit_candidates(
        self,
        *,
        detected_before: datetime,
        detected_after: datetime,
        limit: int = 100,
    ) -> list[Detection]:
        async with self.db.execute(
            f"""SELECT {DETECTION_SELECT_COLUMNS}
               FROM detections d
               LEFT JOIN detection_favorites f ON f.detection_id = d.id
               LEFT JOIN processing_job_state p ON p.event_id = d.frigate_event AND p.pipeline = 'full_visit_clip'
               WHERE d.frigate_event IS NOT NULL
                 AND d.frigate_event != ''
                 AND d.frigate_event NOT GLOB 'manual_*'
                 AND d.camera_name IS NOT NULL
                 AND d.camera_name != ''
                 AND d.detection_time <= ?
                 AND d.detection_time >= ?
                 AND (p.event_id IS NULL OR p.status IN ('queued', 'retryable'))
                 AND (p.retry_after IS NULL OR julianday(p.retry_after) <= julianday(?))
               ORDER BY d.detection_time DESC, d.id DESC
               LIMIT ?""",
            (detected_before, detected_after, serialize_storage_datetime(utc_naive_now()), limit),
        ) as cursor:
            rows = await cursor.fetchall()
        return [_row_to_detection(row) for row in rows]

    async def update_video_classification(
        self,
        frigate_event: str,
        label: Optional[str],
        score: float,
        index: int,
        status: str = "completed",
        provider: Optional[str] = None,
        backend: Optional[str] = None,
        model_id: Optional[str] = None,
        input_source: Optional[str] = None,
        diagnostics: Optional[dict] = None,
        blocked: bool = False,
        reading_agreement: Optional[str] = None,
    ) -> None:
        """Update video classification results for an event.

        ``reading_agreement`` is this video reading compared with the snapshot reading; it is
        written with the reading so a later reading never keeps an earlier comparison.
        """
        now = utc_naive_now()
        await self.db.execute(
            """
            UPDATE detections
            SET video_classification_label = ?,
                video_classification_score = ?,
                video_classification_index = ?,
                video_classification_timestamp = ?,
                video_classification_status = ?,
                video_classification_error = NULL,
                video_classification_provider = ?,
                video_classification_backend = ?,
                video_classification_model_id = ?,
                video_classification_input_source = ?,
                video_classification_diagnostics = ?,
                video_result_blocked = ?,
                reading_agreement = ?
            WHERE frigate_event = ?
        """,
            (
                label,
                score,
                index,
                now,
                status,
                provider,
                backend,
                model_id,
                input_source,
                json.dumps(diagnostics, separators=(",", ":"), sort_keys=True) if diagnostics else None,
                blocked,
                reading_agreement,
                frigate_event,
            ),
        )
        await self.db.commit()

    async def update_primary_classification(
        self,
        *,
        frigate_event: str,
        display_name: str,
        category_name: str,
        score: float,
        detection_index: int,
        scientific_name: str | None,
        common_name: str | None,
        taxa_id: int | None,
        audio_confirmed: bool,
        audio_species: str | None,
        audio_score: float | None,
        manual_override: bool,
        confirmation_stands: bool = False,
        held_for_review: bool | None = None,
        species_id: int | None = None,
        model_artifact_id: int | None = None,
        model_output_index: int | None = None,
        classification_model_id: str | None = None,
        classification_input: ClassificationEvidence | None = None,
        whole_frame_correction_of: ClassificationEvidence | None = None,
        expected_category_name: str | None = None,
        expected_manual_tagged: bool | None = None,
        withdraw_video_feedback: bool = False,
    ) -> bool:
        """Update the canonical identity without racing a manual correction.

        Automatic refinements may still be recorded in their source-specific
        columns, but they must never replace an identity a user has confirmed.
        The permission check belongs in the same SQL statement as the write so a
        concurrent manual tag cannot be lost between a service read and update.

        ``manual_override`` is an owner asking for another score. It may replace a name they
        gave earlier, and the visit then carries the model's name, not an owner's confirmation.
        ``confirmation_stands`` says the model named the very bird they had confirmed.

        ``whole_frame_correction_of`` marks a crop-consensus correction of a name read
        from one whole frame. It is applied only while the visit is still visible and
        still carries exactly that whole-frame input, so hiding the visit, or a newer
        identification landing, after the service's read wins over the correction.

        A video result can take time to resolve taxonomy. With `expected_category_name`,
        it leaves a capture alone if its identification changed during that work, and with
        `expected_manual_tagged` also if the owner confirmed the same name meanwhile.
        """
        expected_input = (
            _classification_input_json(whole_frame_correction_of) if whole_frame_correction_of is not None else None
        )
        # A better reading of the same label can arrive while taxonomy is unavailable.
        # Preserve the identity already recorded for that label at the time of the write.
        unresolved = (
            scientific_name is None
            and common_name is None
            and taxa_id is None
            and not should_hide_species_label(category_name)
        )
        sealed_day = await self._sealed_day_before(frigate_event)
        async with self.db.execute(
            "SELECT category_name FROM detections WHERE frigate_event = ?",
            (frigate_event,),
        ) as cursor:
            prior_row = await cursor.fetchone()
        prior_category = str(prior_row[0]).strip().casefold() if prior_row and prior_row[0] else None
        new_category = str(category_name or "").strip().casefold()

        await self.db.execute(
            """
            UPDATE detections
            SET display_name = CASE
                    WHEN :unresolved AND category_name = :category_name AND scientific_name IS NOT NULL
                    THEN display_name ELSE :display_name
                END,
                category_name = :category_name,
                score = :score,
                detection_index = :detection_index,
                scientific_name = CASE WHEN :unresolved AND category_name = :category_name
                    THEN scientific_name ELSE :scientific_name END,
                common_name = CASE WHEN :unresolved AND category_name = :category_name
                    THEN common_name ELSE :common_name END,
                taxa_id = CASE WHEN :unresolved AND category_name = :category_name
                    THEN taxa_id ELSE :taxa_id END,
                species_id = CASE WHEN :unresolved AND category_name = :category_name
                    THEN COALESCE(:species_id, species_id) ELSE :species_id END,
                model_artifact_id = :model_artifact_id,
                model_output_index = :model_output_index,
                classification_model_id = :classification_model_id,
                classification_input_json = :classification_input,
                audio_confirmed = :audio_confirmed,
                audio_species = :audio_species,
                audio_score = :audio_score,
                manual_tagged = CASE WHEN :confirmation_stands THEN manual_tagged ELSE 0 END,
                held_for_review = CASE
                    WHEN COALESCE(is_hidden, 0) = 1 THEN 0
                    ELSE COALESCE(:held_for_review, held_for_review)
                END
            WHERE frigate_event = :frigate_event
              AND (:manual_override OR COALESCE(manual_tagged, 0) = 0)
              AND (:expected_input IS NULL OR (COALESCE(is_hidden, 0) = 0 AND classification_input_json IS :expected_input))
              AND (:expected_category IS NULL OR category_name IS :expected_category)
              AND (:expected_manual IS NULL OR COALESCE(manual_tagged, 0) = :expected_manual)
            """,
            {
                "display_name": display_name,
                "category_name": category_name,
                "score": score,
                "detection_index": detection_index,
                "scientific_name": scientific_name,
                "common_name": common_name,
                "taxa_id": taxa_id,
                "species_id": species_id,
                "model_artifact_id": model_artifact_id,
                "model_output_index": model_output_index,
                "classification_model_id": classification_model_id,
                "classification_input": _classification_input_json(classification_input),
                "audio_confirmed": 1 if audio_confirmed else 0,
                "audio_species": audio_species,
                "audio_score": audio_score,
                "manual_override": 1 if manual_override else 0,
                "confirmation_stands": 1 if confirmation_stands else 0,
                "held_for_review": None if held_for_review is None else (1 if held_for_review else 0),
                "frigate_event": frigate_event,
                "expected_input": expected_input,
                "expected_category": expected_category_name,
                "expected_manual": None if expected_manual_tagged is None else int(expected_manual_tagged),
                "unresolved": unresolved,
            },
        )
        changed = await self._last_statement_changes() > 0
        await self._sealed_day_after(sealed_day)
        if changed and (withdraw_video_feedback or prior_category != new_category):
            from app.services.personalization_service import FEEDBACK_SOURCE_VIDEO_CONSENSUS

            await self.delete_classification_feedback_for_event(
                frigate_event,
                source=FEEDBACK_SOURCE_VIDEO_CONSENSUS,
                commit=False,
            )
        await self.db.commit()
        return changed

    async def update_video_status(
        self,
        frigate_event: str,
        status: str,
        error: Optional[str] = None,
        diagnostics: Optional[dict] = None,
        *,
        origin: VideoJobOrigin | None = None,
        expected: tuple[str | None, datetime | None] | None = None,
    ) -> bool:
        """Update video classification status and optionally start a job with a new origin."""
        origin_update = ", video_classification_origin = ?" if origin is not None else ""
        expected_filter = ""
        expected_params: tuple[str | None, ...] = ()
        if expected is not None:
            previous_status, previous_timestamp = expected
            expected_filter = (
                f"AND video_classification_status IS ? AND {stored_utc_sql('video_classification_timestamp')} IS ?"
            )
            expected_params = (
                previous_status,
                serialize_storage_datetime(previous_timestamp) if previous_timestamp is not None else None,
            )
        await self.db.execute(
            f"""
            UPDATE detections
            SET video_classification_status = ?,
                video_classification_error = ?,
                video_classification_diagnostics = ?,
                video_classification_timestamp = ?
                {origin_update}
            WHERE frigate_event = ? {expected_filter}
            """,
            (
                status,
                error,
                json.dumps(diagnostics, separators=(",", ":"), sort_keys=True) if diagnostics else None,
                utc_naive_now(),
                *((origin,) if origin is not None else ()),
                frigate_event,
                *expected_params,
            ),
        )
        changed = await self._last_statement_changes()
        await self.db.commit()
        return changed > 0

    async def set_video_classification_origin(self, frigate_event: str, origin: VideoJobOrigin) -> bool:
        """Record who started the capture's video job, so a restart can tell the kinds apart."""
        if origin not in VIDEO_JOB_ORIGINS:
            raise ValueError(f"unknown video job origin: {origin!r}")
        await self.db.execute(
            "UPDATE detections SET video_classification_origin = ? WHERE frigate_event = ?",
            (origin, frigate_event),
        )
        changed = await self._last_statement_changes()
        await self.db.commit()
        return changed > 0

    async def get_video_classification_origin(self, frigate_event: str) -> VideoJobOrigin:
        """Who started the capture's last video job; a row from before the marker reads as automatic."""
        async with self.db.execute(
            "SELECT video_classification_origin FROM detections WHERE frigate_event = ?",
            (frigate_event,),
        ) as cursor:
            row = await cursor.fetchone()
        return _video_job_origin(row[0] if row else None)

    async def get_video_classification_recovery_candidates(
        self,
        limit: int = 1000,
        *,
        include_automatic: bool = True,
        automatic_captured_after: datetime | None = None,
        batch_only: bool = False,
    ) -> list[dict[str, object]]:
        """Unfinished video jobs to reclaim, placing manual requests and batch jobs first.

        Each kind is newest capture first, so a capture deferred by a full queue is reclaimed ahead
        of the older backlog. Automatic jobs are left out when automatic analysis is off, and when
        their capture is older than `automatic_captured_after`; the backlog cleanup settles those.
        """
        safe_limit = max(1, min(int(limit), 5000))
        origin = "COALESCE(video_classification_origin, 'auto')"
        automatic_conditions = ["0"] if not include_automatic else []
        params: list[object] = []
        if include_automatic and automatic_captured_after is not None:
            automatic_conditions.append(f"{stored_utc_sql('detection_time')} >= ?")
            params.append(serialize_storage_datetime(utc_naive_datetime(automatic_captured_after)))
        automatic_filter = (
            f"AND ({origin} != 'auto' OR ({' AND '.join(automatic_conditions)}))" if automatic_conditions else ""
        )
        origin_filter = f"AND {origin} = 'batch'" if batch_only else automatic_filter
        async with self.db.execute(
            f"""
            SELECT frigate_event, camera_name, COALESCE(video_classification_status, 'pending'),
                   {origin}, detection_time
            FROM detections
            WHERE video_classification_status IN ('pending', 'processing')
              AND (is_hidden = 0 OR is_hidden IS NULL)
              AND TRIM(COALESCE(camera_name, '')) != ''
              {origin_filter}
            ORDER BY CASE {origin} WHEN 'manual' THEN 0 WHEN 'batch' THEN 1 ELSE 2 END,
                     CASE WHEN {origin} = 'batch' THEN detection_time END ASC,
                     {stored_utc_sql("detection_time")} DESC, id DESC
            LIMIT ?
            """,
            (*(() if batch_only else params), safe_limit),
        ) as cursor:
            rows = await cursor.fetchall()
        return [
            {
                "event_id": str(row[0]),
                "camera": str(row[1] or ""),
                "status": str(row[2]),
                "origin": _video_job_origin(row[3]),
                "captured_at": _parse_datetime(row[4]) if row[4] else None,
            }
            for row in rows
            if row[0] and row[1]
        ]

    async def get_unfinished_automatic_video_jobs(self, *, captured_before: datetime | None, limit: int) -> list[str]:
        """Automatic jobs still waiting or marked running, oldest capture first, hidden captures included."""
        params: list[object] = []
        age_filter = ""
        if captured_before is not None:
            age_filter = f"AND {stored_utc_sql('detection_time')} < ?"
            params.append(serialize_storage_datetime(utc_naive_datetime(captured_before)))
        async with self.db.execute(
            f"""
            SELECT frigate_event
            FROM detections
            WHERE video_classification_status IN ('pending', 'processing')
              AND COALESCE(video_classification_origin, 'auto') = 'auto'
              {age_filter}
            ORDER BY detection_time ASC, id ASC
            LIMIT ?
            """,
            (*params, max(1, int(limit))),
        ) as cursor:
            return [str(row[0]) for row in await cursor.fetchall() if row[0]]

    async def settle_automatic_video_jobs(self, frigate_events: Collection[str], reason: str) -> list[str]:
        """Return automatic jobs that will not run to "not analysed", keeping why in the error column.

        Only rows still waiting or marked running, and still automatic, move: a job that finished, or
        that an owner took over, in the meantime keeps its state.
        """
        return await self._settle_unfinished_video_jobs(
            frigate_events,
            status=None,
            error=reason,
            condition="COALESCE(video_classification_origin, 'auto') = 'auto'",
        )

    async def get_orphaned_video_jobs(self, *, max_age_minutes: int, limit: int) -> list[str]:
        """Unfinished jobs restore can never reclaim: a hidden capture, or one without a camera.

        Only rows whose status has not changed for `max_age_minutes` are returned.
        """
        cutoff = utc_naive_now() - timedelta(minutes=max(1, int(max_age_minutes)))
        async with self.db.execute(
            f"""
            SELECT frigate_event
            FROM detections
            WHERE video_classification_status IN ('pending', 'processing')
              AND (is_hidden = 1 OR TRIM(COALESCE(camera_name, '')) = '')
              AND (video_classification_timestamp IS NULL
                   OR {stored_utc_sql("video_classification_timestamp")} < ?)
            ORDER BY id ASC
            LIMIT ?
            """,
            (serialize_storage_datetime(cutoff), max(1, int(limit))),
        ) as cursor:
            return [str(row[0]) for row in await cursor.fetchall() if row[0]]

    async def fail_stale_video_jobs(self, frigate_events: Collection[str], *, max_age_minutes: int) -> list[str]:
        """Mark unfinished jobs that still cannot be restored and have not changed recently."""
        cutoff = utc_naive_now() - timedelta(minutes=max(1, int(max_age_minutes)))
        return await self._settle_unfinished_video_jobs(
            frigate_events,
            status="failed",
            error="stale_timeout",
            condition=(
                "(is_hidden = 1 OR TRIM(COALESCE(camera_name, '')) = '') "
                f"AND (video_classification_timestamp IS NULL "
                f"OR {stored_utc_sql('video_classification_timestamp')} < ?)"
            ),
            condition_params=(serialize_storage_datetime(cutoff),),
        )

    async def _settle_unfinished_video_jobs(
        self,
        frigate_events: Collection[str],
        *,
        status: str | None,
        error: str,
        condition: str,
        condition_params: tuple[str, ...] = (),
    ) -> list[str]:
        events = list(dict.fromkeys(str(event) for event in frigate_events if event))
        settled: list[str] = []
        now = serialize_storage_datetime(utc_naive_now())
        for start in range(0, len(events), _VIDEO_SETTLE_CHUNK):
            chunk = events[start : start + _VIDEO_SETTLE_CHUNK]
            placeholders = ", ".join("?" for _ in chunk)
            async with self.db.execute(
                f"""
                UPDATE detections
                SET video_classification_status = ?,
                    video_classification_error = ?,
                    video_classification_timestamp = ?
                WHERE frigate_event IN ({placeholders})
                  AND video_classification_status IN ('pending', 'processing')
                  AND {condition}
                RETURNING frigate_event
                """,
                (status, error, now, *chunk, *condition_params),
            ) as cursor:
                settled.extend(str(row[0]) for row in await cursor.fetchall())
        await self.db.commit()
        return settled

    async def count_video_backlog_by_origin(self, *, owned: Collection[str]) -> dict[str, int]:
        """Count unfinished jobs with a camera that are waiting outside the scheduler."""
        counts: dict[str, int] = dict.fromkeys(VIDEO_JOB_ORIGINS, 0)
        async with self.db.execute(
            """
            SELECT COALESCE(video_classification_origin, 'auto'), count(*)
            FROM detections
            WHERE video_classification_status IN ('pending', 'processing')
              AND (is_hidden = 0 OR is_hidden IS NULL)
              AND TRIM(COALESCE(camera_name, '')) != ''
              AND frigate_event NOT IN (SELECT value FROM json_each(?))
            GROUP BY COALESCE(video_classification_origin, 'auto')
            """,
            (json.dumps(list(owned)),),
        ) as cursor:
            for origin, count in await cursor.fetchall():
                counts[_video_job_origin(origin)] += int(count)
        return counts

    async def mark_notified(self, frigate_event: str, timestamp: Optional[datetime] = None) -> None:
        """Mark a detection as notified."""
        if timestamp is None:
            timestamp = utc_naive_now()
        await self.db.execute(
            "UPDATE detections SET notified_at = ? WHERE frigate_event = ?", (timestamp, frigate_event)
        )
        await self.db.commit()

    async def insert_classification_feedback(
        self,
        *,
        frigate_event: Optional[str],
        camera_name: str,
        model_id: str,
        predicted_label: str,
        corrected_label: str,
        predicted_score: Optional[float],
        source: str = "manual_tag",
        expected_category_name: Optional[str] = None,
        commit: bool = False,
    ) -> bool:
        """Insert a feedback row for personalization learning.

        Returns False (without raising) when table/schema support is unavailable or
        when safety invariants reject the feedback row.
        """
        from app.services.personalization_service import (
            FEEDBACK_SOURCE_MANUAL_TAG,
            FEEDBACK_SOURCE_VIDEO_CONSENSUS,
            normalize_feedback_source,
        )

        if not await self._table_exists("classification_feedback"):
            return False

        normalized_source = normalize_feedback_source(source)

        if frigate_event and await self._table_exists("detection_initial_classifications"):
            async with self.db.execute(
                """SELECT i.classification_input_json FROM detection_initial_classifications i
                   JOIN detections d ON d.id = i.detection_id WHERE d.frigate_event = ?""",
                (frigate_event,),
            ) as cursor:
                row = await cursor.fetchone()
            evidence = _parse_classification_input(row[0]) if row else None
            if evidence is not None and evidence.is_whole_view:
                return False

        if not camera_name or not model_id or not predicted_label or not corrected_label:
            log.warning(
                "Skipping classification feedback insert due to missing required fields",
                camera_name=bool(camera_name),
                model_id=bool(model_id),
                predicted_label=bool(predicted_label),
                corrected_label=bool(corrected_label),
            )
            return False

        if normalized_source == FEEDBACK_SOURCE_VIDEO_CONSENSUS and frigate_event:
            has_species_choices = await self._table_exists("detection_species_choices")
            started_tx = False
            try:
                if not self.db.in_transaction:
                    await self.db.execute("BEGIN IMMEDIATE")
                    started_tx = True

                await self.db.execute(
                    "DELETE FROM classification_feedback WHERE frigate_event = ? AND source = ?",
                    (frigate_event, FEEDBACK_SOURCE_VIDEO_CONSENSUS),
                )
                from app.services.classification_input_provenance import classification_evidence

                async with self.db.execute(
                    """SELECT classification_input_json, video_classification_input_source
                       FROM detections WHERE frigate_event = ?""",
                    (frigate_event,),
                ) as cursor:
                    det_input_row = await cursor.fetchone()
                if det_input_row is not None:
                    current_evidence = _parse_classification_input(det_input_row[0])
                    video_source_evidence = (
                        classification_evidence({"input_source": det_input_row[1]}) if det_input_row[1] else None
                    )
                    if (current_evidence is not None and current_evidence.is_whole_view) or (
                        video_source_evidence is not None and video_source_evidence.is_whole_view
                    ):
                        if commit or started_tx:
                            await self.db.commit()
                        return False
                choices_guard = (
                    """
                    AND NOT EXISTS (
                        SELECT 1 FROM detection_species_choices sc
                        WHERE sc.detection_id = d.id
                    )
                    """
                    if has_species_choices
                    else ""
                )
                await self.db.execute(
                    f"""
                    INSERT INTO classification_feedback (
                        frigate_event, camera_name, model_id, predicted_label, corrected_label, predicted_score, source
                    )
                    SELECT ?, ?, ?, ?, ?, ?, ?
                    FROM detections d
                    WHERE d.frigate_event = ?
                      AND COALESCE(d.manual_tagged, 0) = 0
                      AND COALESCE(d.is_hidden, 0) = 0
                      AND COALESCE(d.held_for_review, 0) = 0
                      AND (? IS NULL OR LOWER(TRIM(d.category_name)) = LOWER(TRIM(?)))
                      AND NOT EXISTS (
                          SELECT 1 FROM classification_feedback mf
                          WHERE mf.frigate_event = d.frigate_event
                            AND mf.source = ?
                      )
                      {choices_guard}
                    """,
                    (
                        frigate_event,
                        camera_name,
                        model_id,
                        predicted_label,
                        corrected_label,
                        predicted_score,
                        normalized_source,
                        frigate_event,
                        expected_category_name,
                        expected_category_name,
                        FEEDBACK_SOURCE_MANUAL_TAG,
                    ),
                )
                inserted = (await self._last_statement_changes()) > 0
                if commit or started_tx:
                    await self.db.commit()
                return inserted
            except Exception as exc:
                if started_tx and self.db.in_transaction:
                    await self.db.rollback()
                log.warning(
                    "Failed to insert classification feedback; continuing without personalization feedback",
                    error=str(exc),
                    frigate_event=frigate_event,
                    camera_name=camera_name,
                    model_id=model_id,
                    source=normalized_source,
                )
                return False

        try:
            await self.db.execute(
                """
                INSERT INTO classification_feedback (
                    frigate_event, camera_name, model_id, predicted_label, corrected_label, predicted_score, source
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    frigate_event,
                    camera_name,
                    model_id,
                    predicted_label,
                    corrected_label,
                    predicted_score,
                    normalized_source,
                ),
            )
            if commit:
                await self.db.commit()
            return True
        except Exception as exc:
            log.warning(
                "Failed to insert classification feedback; continuing without personalization feedback",
                error=str(exc),
                frigate_event=frigate_event,
                camera_name=camera_name,
                model_id=model_id,
                source=normalized_source,
            )
            return False

    async def delete_classification_feedback_for_event(
        self,
        frigate_event: str,
        *,
        source: str | None = None,
        commit: bool = False,
    ) -> int:
        """Delete feedback rows for one detection, optionally limited to one feedback source."""
        if not frigate_event or not await self._table_exists("classification_feedback"):
            return 0
        if source is None:
            async with self.db.execute(
                "DELETE FROM classification_feedback WHERE frigate_event = ?",
                (frigate_event,),
            ) as cursor:
                deleted = cursor.rowcount or 0
        else:
            async with self.db.execute(
                "DELETE FROM classification_feedback WHERE frigate_event = ? AND source = ?",
                (frigate_event, source),
            ) as cursor:
                deleted = cursor.rowcount or 0
        if commit:
            await self.db.commit()
        return deleted

    async def delete_classification_feedback_for_events(
        self,
        frigate_events: Collection[str],
        *,
        source: str | None = None,
        commit: bool = False,
    ) -> int:
        """Delete feedback rows for many detections in bounded chunks."""
        unique_events = [event_id for event_id in dict.fromkeys(frigate_events) if event_id]
        if not unique_events or not await self._table_exists("classification_feedback"):
            return 0
        deleted = 0
        chunk_size = 500
        for offset in range(0, len(unique_events), chunk_size):
            chunk = unique_events[offset : offset + chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            if source is None:
                async with self.db.execute(
                    f"DELETE FROM classification_feedback WHERE frigate_event IN ({placeholders})",
                    chunk,
                ) as cursor:
                    deleted += cursor.rowcount or 0
            else:
                async with self.db.execute(
                    f"DELETE FROM classification_feedback WHERE source = ? AND frigate_event IN ({placeholders})",
                    [source, *chunk],
                ) as cursor:
                    deleted += cursor.rowcount or 0
        if commit:
            await self.db.commit()
        return deleted

    async def get_ai_prompt_context(self, frigate_event: str) -> tuple[Detection, AIAnalysisRevision] | None:
        """Read the prompt and its compare-and-swap token from the same SQLite snapshot."""
        context_columns = ", ".join(f"d.{column}" for column in AI_PROMPT_CONTEXT_COLUMNS)
        async with self.db.execute(
            f"""SELECT {DETECTION_SELECT_COLUMNS}, d.ai_analysis, d.ai_analysis_timestamp,
                       (SELECT COALESCE(MAX(id), 0) FROM ai_conversation_turns
                        WHERE frigate_event = d.frigate_event), {context_columns}
                FROM detections d LEFT JOIN detection_favorites f ON f.detection_id = d.id
                WHERE d.frigate_event = ?""",
            (frigate_event,),
        ) as cursor:
            row = await cursor.fetchone()
        if not row:
            return None
        context_size = len(AI_PROMPT_CONTEXT_COLUMNS)
        revision_start = len(row) - context_size - 3
        revision = AIAnalysisRevision(
            row[revision_start], row[revision_start + 1], row[revision_start + 2], tuple(row[-context_size:])
        )
        return _row_to_detection(row[:revision_start]), revision

    async def get_ai_analysis_revision(self, frigate_event: str) -> AIAnalysisRevision | None:
        context = await self.get_ai_prompt_context(frigate_event)
        return context[1] if context else None

    async def update_ai_analysis(
        self,
        frigate_event: str,
        analysis: str,
        *,
        expected_revision: AIAnalysisRevision,
        reset_conversation: bool,
    ) -> datetime | None:
        """Replace only the context read before external work; clear its chat atomically."""
        now = utc_naive_now()
        try:
            await self.db.execute("BEGIN IMMEDIATE")
            cursor = await self.db.execute(
                f"""UPDATE detections SET ai_analysis = ?, ai_analysis_timestamp = ?
                   WHERE frigate_event = ? AND ai_analysis IS ? AND ai_analysis_timestamp IS ?
                     AND (SELECT COALESCE(MAX(id), 0) FROM ai_conversation_turns WHERE frigate_event = ?) = ?
                     AND {AI_PROMPT_CONTEXT_PREDICATE}""",
                (
                    analysis,
                    now,
                    frigate_event,
                    expected_revision.analysis,
                    expected_revision.timestamp,
                    frigate_event,
                    expected_revision.last_turn_id,
                    *expected_revision.prompt_context,
                ),
            )
            if cursor.rowcount != 1:
                await self.db.rollback()
                return None
            if reset_conversation:
                await self.db.execute("DELETE FROM ai_conversation_turns WHERE frigate_event = ?", (frigate_event,))
            await self.db.commit()
        except BaseException:
            await self.db.rollback()
            raise
        return now

    async def hide_detection(self, frigate_event: str, *, skip_manually_tagged: bool = False) -> bool:
        """Hide a detection, idempotently. Returns whether a row was hidden.

        Distinct from `toggle_hidden`, which flips whatever is there: an
        automatic caller needs to say what it wants, not invert an unknown
        state, or a second event would put the detection back on show.
        """
        query = "UPDATE detections SET is_hidden = 1 WHERE frigate_event = ? AND (is_hidden = 0 OR is_hidden IS NULL)"
        if skip_manually_tagged:
            query += " AND (manual_tagged = 0 OR manual_tagged IS NULL)"
        sealed_day = await self._sealed_day_before(frigate_event)
        await self.db.execute(query, (frigate_event,))
        changed = await self._last_statement_changes()
        await self._sealed_day_after(sealed_day)
        if changed > 0:
            from app.services.personalization_service import FEEDBACK_SOURCE_VIDEO_CONSENSUS

            await self.delete_classification_feedback_for_event(
                frigate_event,
                source=FEEDBACK_SOURCE_VIDEO_CONSENSUS,
                commit=False,
            )
        await self.db.commit()
        return changed > 0

    async def toggle_hidden(
        self, frigate_event: str, *, hidden: Optional[bool] = None, commit: bool = True
    ) -> Optional[bool]:
        """Toggle the hidden status of a detection, or set it to ``hidden`` when given.

        Returns the new hidden status, or None if not found. Setting a state the detection already
        has writes nothing, so a repeated or stale request cannot flip it back. With
        ``commit=False`` the caller commits, so it can read the result inside the same write.
        """
        detection = await self.get_by_frigate_event(frigate_event)
        if not detection:
            return None

        new_status = (not detection.is_hidden) if hidden is None else hidden
        if new_status != bool(detection.is_hidden):
            sealed_day = await self._sealed_day_before(frigate_event)
            await self.db.execute(
                "UPDATE detections SET is_hidden = ? WHERE frigate_event = ?", (1 if new_status else 0, frigate_event)
            )
            await self._sealed_day_after(sealed_day)
            if new_status:
                from app.services.personalization_service import FEEDBACK_SOURCE_VIDEO_CONSENSUS

                await self.delete_classification_feedback_for_event(
                    frigate_event,
                    source=FEEDBACK_SOURCE_VIDEO_CONSENSUS,
                    commit=False,
                )
        if commit:
            await self.db.commit()
        return new_status

    async def favorite_detection(self, frigate_event: str, created_by: Optional[str] = None) -> Optional[bool]:
        """Mark detection as favorite. Returns True if detection exists, None if not found."""
        await self.db.execute(
            """INSERT OR IGNORE INTO detection_favorites (detection_id, created_by)
               SELECT id, ? FROM detections WHERE frigate_event = ?""",
            (created_by, frigate_event),
        )
        inserted = await self._last_statement_changes()
        await self.db.commit()
        if inserted:
            return True
        detection = await self.get_by_frigate_event(frigate_event)
        return True if detection and detection.is_favorite else None

    async def get_favorite_archive(self, frigate_event: str) -> Optional[dict]:
        """The favourite row's archive fields, or None when the visit is not a favourite."""
        async with self.db.execute(
            """
            SELECT f.archive_snapshot_state, f.archive_clip_state, f.archive_bytes, f.archive_attempts,
                   f.archive_error, f.archived_at, f.archive_updated_at, f.created_at, d.detection_time
            FROM detection_favorites f
            INNER JOIN detections d ON d.id = f.detection_id
            WHERE d.frigate_event = ?
            """,
            (frigate_event,),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return None
        return {
            "snapshot_state": row[0] or "pending",
            "clip_state": row[1] or "pending",
            "bytes": int(row[2] or 0),
            "attempts": int(row[3] or 0),
            "error": row[4],
            "archived_at": _parse_datetime(row[5]) if row[5] else None,
            "updated_at": _parse_datetime(row[6]) if row[6] else None,
            "favorited_at": _parse_datetime(row[7]) if row[7] else None,
            "detection_time": _parse_datetime(row[8]) if row[8] else None,
            "state": derive_archive_state(row[0], row[1]),
        }

    async def update_favorite_archive(
        self,
        frigate_event: str,
        *,
        snapshot_state: str,
        clip_state: str,
        bytes_on_disk: int,
        attempts: int,
        error: Optional[str],
        archived_at: Optional[datetime],
        updated_at: datetime,
    ) -> bool:
        """Record the archive's state; False when the visit is no longer a favourite."""
        async with self.db.execute(
            """
            UPDATE detection_favorites
            SET archive_snapshot_state = ?, archive_clip_state = ?, archive_bytes = ?, archive_attempts = ?,
                archive_error = ?, archived_at = ?, archive_updated_at = ?
            WHERE detection_id = (SELECT id FROM detections WHERE frigate_event = ?)
            """,
            (
                snapshot_state,
                clip_state,
                int(bytes_on_disk),
                int(attempts),
                error,
                archived_at.isoformat(sep=" ") if archived_at else None,
                updated_at.isoformat(sep=" "),
                frigate_event,
            ),
        ) as cursor:
            changed = (cursor.rowcount or 0) > 0
        await self.db.commit()
        return changed

    async def reset_favorite_archive(self, frigate_event: str) -> bool:
        """Back to pending with a clean attempt count, for an explicit retry."""
        async with self.db.execute(
            """
            UPDATE detection_favorites
            SET archive_snapshot_state = CASE WHEN archive_snapshot_state = 'durable' THEN 'durable' ELSE 'pending' END,
                archive_clip_state = CASE WHEN archive_clip_state = 'durable' THEN 'durable' ELSE 'pending' END,
                archive_attempts = 0, archive_error = NULL, archive_updated_at = NULL
            WHERE detection_id = (SELECT id FROM detections WHERE frigate_event = ?)
            """,
            (frigate_event,),
        ) as cursor:
            changed = (cursor.rowcount or 0) > 0
        await self.db.commit()
        return changed

    async def mark_favorite_snapshot_pending(self, frigate_event: str) -> bool:
        """The photograph changed; a favourite's archived copy is stale until re-acquired."""
        async with self.db.execute(
            """
            UPDATE detection_favorites
            SET archive_snapshot_state = 'pending', archive_updated_at = NULL
            WHERE detection_id = (SELECT id FROM detections WHERE frigate_event = ?)
            """,
            (frigate_event,),
        ) as cursor:
            changed = (cursor.rowcount or 0) > 0
        await self.db.commit()
        return changed

    async def list_unfinished_favorite_archives(self) -> list[dict]:
        """Every favourite whose archive is not at an end state, oldest favourite first."""
        async with self.db.execute(
            """
            SELECT d.frigate_event, f.archive_snapshot_state, f.archive_clip_state, f.archive_attempts,
                   f.archive_updated_at
            FROM detection_favorites f
            INNER JOIN detections d ON d.id = f.detection_id
            WHERE f.archive_snapshot_state IN ('pending', 'failed') OR f.archive_clip_state IN ('pending', 'failed')
            ORDER BY f.created_at ASC, f.id ASC
            """
        ) as cursor:
            rows = await cursor.fetchall()
        return [
            {
                "frigate_event": row[0],
                "state": derive_archive_state(row[1], row[2]),
                "attempts": int(row[3] or 0),
                "updated_at": _parse_datetime(row[4]) if row[4] else None,
            }
            for row in rows
        ]

    async def favorite_archive_totals(self) -> dict:
        """Counts by derived state and archived bytes, for the storage line."""
        async with self.db.execute(
            "SELECT archive_snapshot_state, archive_clip_state, archive_bytes FROM detection_favorites"
        ) as cursor:
            rows = await cursor.fetchall()
        totals = {"favorites": 0, "durable": 0, "pending": 0, "failed": 0, "unavailable": 0, "bytes": 0}
        for snapshot_state, clip_state, bytes_on_disk in rows:
            totals["favorites"] += 1
            totals[derive_archive_state(snapshot_state, clip_state)] += 1
            totals["bytes"] += int(bytes_on_disk or 0)
        return totals

    async def unfavorite_detection(self, frigate_event: str) -> Optional[bool]:
        """Remove favorite marker. Returns True if detection exists, None if not found."""
        detection = await self.get_by_frigate_event(frigate_event)
        if not detection or detection.id is None:
            return None

        await self.db.execute("DELETE FROM detection_favorites WHERE detection_id = ?", (detection.id,))
        await self.db.commit()
        return True

    async def clear_all_favorites(self) -> int:
        """Remove all favorite markers and return number of removed rows."""
        async with self.db.execute("DELETE FROM detection_favorites") as cursor:
            deleted = cursor.rowcount or 0
        await self.db.commit()
        return deleted

    async def clear_classification_feedback(self, *, source: str | None = None) -> int:
        """Remove personalized re-ranking classification feedback, optionally scoped to one source."""
        if not await self._table_exists("classification_feedback"):
            return 0

        if source is None or source == "all":
            async with self.db.execute("DELETE FROM classification_feedback") as cursor:
                deleted = cursor.rowcount or 0
        else:
            async with self.db.execute(
                "DELETE FROM classification_feedback WHERE COALESCE(NULLIF(TRIM(source), ''), 'manual_tag') = ?",
                (source,),
            ) as cursor:
                deleted = cursor.rowcount or 0
        await self.db.commit()
        return deleted

    async def clear_all_classification_feedback(self) -> int:
        """Remove all personalized re-ranking classification feedback and return number of removed rows."""
        return await self.clear_classification_feedback(source=None)

    async def get_hidden_count(self) -> int:
        """Get count of hidden detections."""
        async with self.db.execute("SELECT COUNT(*) FROM detections WHERE is_hidden = 1") as cursor:
            row = await cursor.fetchone()
            return row[0] if row else 0

    async def _load_durable_species_history(
        self,
        identities: Sequence[SpeciesIdentity],
        *,
        before: datetime | None,
        zone: tzinfo,
    ) -> tuple[list[tuple[SpeciesIdentity, date]], list[tuple[SpeciesIdentity, datetime]]]:
        """Read durable sealed daily totals and lost captures relevant to ``identities``."""
        if not identities:
            return [], []

        has_daily_totals = await self._table_exists("species_daily_totals")
        has_lost_captures = await self._table_exists("lost_captures")
        if not has_daily_totals and not has_lost_captures:
            return [], []

        before_utc = utc_naive_datetime(before) if before is not None else None
        before_local = local_date(before_utc, zone=zone) if before_utc is not None else None
        before_day = before_local.isoformat() if before_local is not None else None
        before_stamp = serialize_storage_datetime(before_utc) if before_utc is not None else None

        sealed_rows: list[tuple[SpeciesIdentity, date]] = []
        lost_rows: list[tuple[SpeciesIdentity, datetime]] = []
        chunk_size = 100

        for start in range(0, len(identities), chunk_size):
            chunk = identities[start : start + chunk_size]
            canonical_keys = sorted({key for item in chunk for key in canonical_keys_for_identity(item)})
            keys = sorted(
                {
                    value
                    for item in chunk
                    for value in (
                        item.species_key,
                        (item.display_name or "").strip().lower(),
                        (item.common_name or "").strip().lower(),
                    )
                    if value
                }
            )
            species_ids = sorted({item.species_id for item in chunk if item.species_id is not None})
            taxa_ids = sorted({item.taxa_id for item in chunk if item.taxa_id is not None})
            if not canonical_keys and not keys and not species_ids and not taxa_ids:
                continue

            if has_daily_totals:
                clauses: list[str] = []
                params: list = []
                if canonical_keys:
                    placeholders = ",".join("?" for _ in canonical_keys)
                    clauses.append(f"species_key IN ({placeholders})")
                    params.extend(canonical_keys)
                if keys:
                    placeholders = ",".join("?" for _ in keys)
                    clauses.append(
                        f"LOWER(COALESCE(NULLIF(TRIM(scientific_name), ''), display_name)) IN ({placeholders})"
                    )
                    params.extend(keys)
                    clauses.append(f"LOWER(TRIM(display_name)) IN ({placeholders})")
                    params.extend(keys)
                    clauses.append(f"LOWER(TRIM(common_name)) IN ({placeholders})")
                    params.extend(keys)
                if species_ids:
                    placeholders = ",".join("?" for _ in species_ids)
                    clauses.append(f"species_id IN ({placeholders})")
                    params.extend(species_ids)
                if taxa_ids:
                    placeholders = ",".join("?" for _ in taxa_ids)
                    clauses.append(f"taxa_id IN ({placeholders})")
                    params.extend(taxa_ids)
                where_sql = f"({' OR '.join(clauses)})"
                if before_day is not None:
                    where_sql += " AND day <= ?"
                    params.append(before_day)
                async with self.db.execute(
                    f"""
                    SELECT species_key,
                           LOWER(COALESCE(NULLIF(TRIM(scientific_name), ''), display_name)) AS normalized_key,
                           display_name,
                           scientific_name,
                           common_name,
                           species_id,
                           taxa_id,
                           day
                    FROM species_daily_totals
                    WHERE {where_sql}
                    """,
                    params,
                ) as cursor:
                    for (
                        canonical_key,
                        normalized_key,
                        display_name,
                        scientific_name,
                        common_name,
                        species_id,
                        taxa_id,
                        day_raw,
                    ) in await cursor.fetchall():
                        if not day_raw:
                            continue
                        sealed_rows.append(
                            (
                                SpeciesIdentity(
                                    species_key=str(normalized_key or ""),
                                    canonical_key=str(canonical_key) if canonical_key else None,
                                    display_name=str(display_name) if display_name is not None else None,
                                    scientific_name=str(scientific_name) if scientific_name is not None else None,
                                    common_name=str(common_name) if common_name is not None else None,
                                    species_id=int(species_id) if species_id is not None else None,
                                    taxa_id=int(taxa_id) if taxa_id is not None else None,
                                ),
                                date.fromisoformat(str(day_raw)),
                            )
                        )

            if has_lost_captures:
                lost_utc = stored_utc_sql("lc.detection_time")
                clauses = []
                params = []
                if canonical_keys:
                    placeholders = ",".join("?" for _ in canonical_keys)
                    clauses.append(f"lc.species_key IN ({placeholders})")
                    params.extend(canonical_keys)
                if keys:
                    placeholders = ",".join("?" for _ in keys)
                    clauses.append(
                        f"LOWER(COALESCE(NULLIF(TRIM(lc.scientific_name), ''), lc.display_name)) IN ({placeholders})"
                    )
                    params.extend(keys)
                    clauses.append(f"LOWER(TRIM(lc.display_name)) IN ({placeholders})")
                    params.extend(keys)
                    clauses.append(f"LOWER(TRIM(lc.common_name)) IN ({placeholders})")
                    params.extend(keys)
                if species_ids:
                    placeholders = ",".join("?" for _ in species_ids)
                    clauses.append(f"lc.species_id IN ({placeholders})")
                    params.extend(species_ids)
                if taxa_ids:
                    placeholders = ",".join("?" for _ in taxa_ids)
                    clauses.append(f"lc.taxa_id IN ({placeholders})")
                    params.extend(taxa_ids)
                where_sql = (
                    f"({' OR '.join(clauses)}) "
                    "AND NOT EXISTS (SELECT 1 FROM detections d2 WHERE d2.frigate_event = lc.frigate_event)"
                )
                if before_stamp is not None:
                    where_sql += f" AND {lost_utc} < ?"
                    params.append(before_stamp)
                async with self.db.execute(
                    f"""
                    SELECT lc.species_key,
                           LOWER(COALESCE(NULLIF(TRIM(lc.scientific_name), ''), lc.display_name)) AS normalized_key,
                           lc.display_name,
                           lc.scientific_name,
                           lc.common_name,
                           lc.species_id,
                           lc.taxa_id,
                           {lost_utc} AS detected_at
                    FROM lost_captures lc
                    WHERE {where_sql}
                    """,
                    params,
                ) as cursor:
                    for (
                        canonical_key,
                        normalized_key,
                        display_name,
                        scientific_name,
                        common_name,
                        species_id,
                        taxa_id,
                        detected_at_raw,
                    ) in await cursor.fetchall():
                        if not detected_at_raw:
                            continue
                        lost_rows.append(
                            (
                                SpeciesIdentity(
                                    species_key=str(normalized_key or ""),
                                    canonical_key=str(canonical_key) if canonical_key else None,
                                    display_name=str(display_name) if display_name is not None else None,
                                    scientific_name=str(scientific_name) if scientific_name is not None else None,
                                    common_name=str(common_name) if common_name is not None else None,
                                    species_id=int(species_id) if species_id is not None else None,
                                    taxa_id=int(taxa_id) if taxa_id is not None else None,
                                ),
                                utc_naive_datetime(_parse_datetime(detected_at_raw)),
                            )
                        )

        return sealed_rows, lost_rows

    @staticmethod
    def _build_canonical_key(
        species_id: int | None,
        taxa_id: int | None,
        scientific_name: str | None,
        display_name: str,
    ) -> str:
        if species_id is not None:
            return f"species:{species_id}"
        if taxa_id is not None:
            return f"taxon:{taxa_id}"
        if scientific_name is not None:
            return f"name:{scientific_name.lower()}"
        return f"label:{display_name.lower()}"

    async def _lookup_taxonomy_for_recent_rows(
        self,
        rows: Sequence[tuple[int, datetime, str, str | None, str | None, str | None, int | None, int | None, bool]],
    ) -> tuple[
        dict[str, list[tuple[str | None, str | None, int | None]]],
        dict[str, list[tuple[str | None, str | None, int | None]]],
    ]:
        """Batch-resolve taxonomy_cache entries only for names present in the recent window."""
        sci_keys = sorted({(sci or disp).lower() for _, _, disp, _, sci, _, _, _, _ in rows})
        common_keys = sorted({disp.lower() for _, _, disp, _, sci, _, _, _, _ in rows if sci is None})
        by_sci: dict[str, list[tuple[str | None, str | None, int | None]]] = {}
        by_common: dict[str, list[tuple[str | None, str | None, int | None]]] = {}
        chunk_size = 200

        for start in range(0, len(sci_keys), chunk_size):
            chunk = sci_keys[start : start + chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            async with self.db.execute(
                f"""
                SELECT LOWER(scientific_name), scientific_name,
                       COALESCE(manual_common_name, common_name), taxa_id
                FROM taxonomy_cache
                WHERE LOWER(scientific_name) IN ({placeholders})
                """,
                chunk,
            ) as cursor:
                for key, sci_name, comm_name, taxa_id in await cursor.fetchall():
                    if key:
                        by_sci.setdefault(str(key), []).append(
                            (
                                str(sci_name) if sci_name is not None else None,
                                str(comm_name) if comm_name is not None else None,
                                int(taxa_id) if taxa_id is not None else None,
                            )
                        )

        for start in range(0, len(common_keys), chunk_size):
            chunk = common_keys[start : start + chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            async with self.db.execute(
                f"""
                SELECT LOWER(common_name), scientific_name,
                       COALESCE(manual_common_name, common_name), taxa_id
                FROM taxonomy_cache
                WHERE LOWER(common_name) IN ({placeholders})
                """,
                chunk,
            ) as cursor:
                for key, sci_name, comm_name, taxa_id in await cursor.fetchall():
                    if key:
                        by_common.setdefault(str(key), []).append(
                            (
                                str(sci_name) if sci_name is not None else None,
                                str(comm_name) if comm_name is not None else None,
                                int(taxa_id) if taxa_id is not None else None,
                            )
                        )
        return by_sci, by_common

    async def _has_prior_live_history(
        self,
        identities: Sequence[SpeciesIdentity],
        *,
        cutoff_utc: datetime,
        excluded_labels: list[str] | None,
        excluded_lower: Sequence[str],
        has_taxonomy_cache: bool,
    ) -> bool:
        """Check whether any visible, named detection before ``cutoff_utc`` matches ``identities``.

        Uses indexed LIMIT 1 probes rather than a full table scan so established species with
        thousands of older captures stop at the first matching historical row.
        """
        species_ids: set[int] = set()
        taxa_ids: set[int] = set()
        sci_names: set[str] = set()
        all_names: set[str] = set()
        has_unenriched = False

        for ident in identities:
            if ident.species_id is not None:
                species_ids.add(ident.species_id)
            if ident.taxa_id is not None:
                taxa_ids.add(ident.taxa_id)
            sci = (ident.scientific_name or "").strip().lower()
            if sci:
                sci_names.add(sci)
                all_names.add(sci)
            else:
                has_unenriched = True
            for raw in (ident.display_name, ident.common_name, ident.species_key):
                cleaned = (raw or "").strip().lower()
                if cleaned:
                    all_names.add(cleaned)

        # Expand via taxonomy_cache so an unenriched historical row (NULL scientific_name)
        # still links to an enriched recent candidate and vice versa.
        if has_taxonomy_cache:
            tc_clauses: list[str] = []
            tc_params: list = []
            if taxa_ids:
                placeholders = ",".join("?" for _ in taxa_ids)
                tc_clauses.append(f"taxa_id IN ({placeholders})")
                tc_params.extend(sorted(taxa_ids))
            if sci_names:
                placeholders = ",".join("?" for _ in sci_names)
                tc_clauses.append(f"LOWER(scientific_name) IN ({placeholders})")
                tc_params.extend(sorted(sci_names))
            if has_unenriched and all_names:
                placeholders = ",".join("?" for _ in all_names)
                tc_clauses.append(f"LOWER(scientific_name) IN ({placeholders})")
                tc_params.extend(sorted(all_names))
                tc_clauses.append(f"LOWER(common_name) IN ({placeholders})")
                tc_params.extend(sorted(all_names))
            if tc_clauses:
                async with self.db.execute(
                    f"""
                    SELECT scientific_name, common_name, manual_common_name, taxa_id
                    FROM taxonomy_cache
                    WHERE {" OR ".join(tc_clauses)}
                    """,
                    tc_params,
                ) as cursor:
                    for tc_sci, tc_comm, tc_manual, tc_taxa_id in await cursor.fetchall():
                        if tc_taxa_id is not None:
                            taxa_ids.add(int(tc_taxa_id))
                        if tc_sci:
                            cleaned_sci = str(tc_sci).strip().lower()
                            if cleaned_sci:
                                sci_names.add(cleaned_sci)
                                all_names.add(cleaned_sci)
                        for raw in (tc_comm, tc_manual):
                            cleaned = str(raw).strip().lower() if raw else ""
                            if cleaned:
                                all_names.add(cleaned)

        wide_cutoff_end = (cutoff_utc + timedelta(days=2)).date().isoformat()
        cutoff_stamp = serialize_storage_datetime(cutoff_utc)
        det_utc = stored_utc_sql("d.detection_time")
        named_clause = f"AND {OWNER_NAMED_SPECIES_SQL_FUNCTION}(d.display_name, d.category_name) = 1"
        excluded_sql = ""
        excluded_params: list = []
        if excluded_lower:
            placeholders = ",".join("?" for _ in excluded_lower)
            excluded_sql = f"AND LOWER(d.display_name) NOT IN ({placeholders})"
            excluded_params = list(excluded_lower)

        common_tail_base = (
            f"AND COALESCE(d.is_hidden, 0) = 0 "
            f"AND COALESCE(d.held_for_review, 0) = 0 "
            f"AND d.display_name IS NOT NULL "
            f"AND {det_utc} < ? "
            f"{named_clause} "
            f"{excluded_sql}"
        )
        base_params = [cutoff_stamp, *excluded_params]

        async def _probe(
            where_prefix: str,
            value: object,
            *,
            extra_filter: str = "",
            use_time_range: bool = True,
        ) -> bool:
            time_filter = "AND d.detection_time < ? " if use_time_range else ""
            params = [value, wide_cutoff_end, *base_params] if use_time_range else [value, *base_params]
            query = (
                "SELECT d.display_name, d.scientific_name, d.common_name, d.taxa_id, d.species_id "
                f"FROM detections d WHERE {where_prefix} {extra_filter} {time_filter}{common_tail_base}"
            )
            async with self.db.execute(query, params) as cursor:
                async for row in cursor:
                    disp_raw, sci_raw, comm_raw, taxa_raw, sp_raw = row
                    disp = str(disp_raw).strip() if disp_raw is not None else ""
                    if not disp or should_hide_species_label(disp, extra_unknown_labels=excluded_labels):
                        continue
                    sci = str(sci_raw).strip() if sci_raw is not None and str(sci_raw).strip() else None
                    comm = str(comm_raw).strip() if comm_raw is not None and str(comm_raw).strip() else None
                    hist_taxa = int(taxa_raw) if taxa_raw is not None else None
                    hist_sp = int(sp_raw) if sp_raw is not None else None
                    matched_tc: list[tuple[str | None, str | None, int | None]] = []
                    if has_taxonomy_cache and (sci is None or hist_taxa is None):
                        if sci is not None:
                            tc_sql = (
                                "SELECT scientific_name, COALESCE(manual_common_name, common_name), taxa_id "
                                "FROM taxonomy_cache WHERE LOWER(scientific_name) = ?"
                            )
                            tc_args: tuple[str, ...] = (sci.lower(),)
                        else:
                            tc_sql = (
                                "SELECT scientific_name, COALESCE(manual_common_name, common_name), taxa_id "
                                "FROM taxonomy_cache WHERE LOWER(scientific_name) = ? OR LOWER(common_name) = ?"
                            )
                            tc_args = (disp.lower(), disp.lower())
                        async with self.db.execute(tc_sql, tc_args) as tc_cursor:
                            for tc_sci, tc_comm, tc_taxa in await tc_cursor.fetchall():
                                matched_tc.append(
                                    (
                                        str(tc_sci).strip() if tc_sci is not None and str(tc_sci).strip() else None,
                                        str(tc_comm).strip() if tc_comm is not None and str(tc_comm).strip() else None,
                                        int(tc_taxa) if tc_taxa is not None else None,
                                    )
                                )
                    if not matched_tc:
                        matched_tc = [(None, None, None)]
                    for tc_sci, tc_comm, tc_taxa in matched_tc:
                        resolved_sci = sci if sci is not None else tc_sci
                        resolved_comm = comm if comm is not None else tc_comm
                        resolved_taxa = hist_taxa if hist_taxa is not None else tc_taxa
                        canonical_key = self._build_canonical_key(hist_sp, resolved_taxa, resolved_sci, disp)
                        hist_ident = SpeciesIdentity(
                            species_key=normalize_species_key(resolved_sci, disp),
                            canonical_key=canonical_key,
                            display_name=disp,
                            scientific_name=resolved_sci,
                            common_name=resolved_comm,
                            species_id=hist_sp,
                            taxa_id=resolved_taxa,
                        )
                        if any(history_row_matches_candidate(cand, hist_ident) for cand in identities):
                            return True
            return False

        # idx_detections_species_id is single-column (species_id); omitting the bare detection_time
        # range keeps SQLite on idx_detections_species_id instead of scanning idx_detections_time.
        for sp_id in sorted(species_ids):
            if await _probe("d.species_id = ?", sp_id, use_time_range=False):
                return True
        for t_id in sorted(taxa_ids):
            if await _probe("d.taxa_id = ?", t_id):
                return True
        for sci in sorted(sci_names):
            if await _probe("LOWER(d.scientific_name) = ?", sci):
                return True

        unenriched_guard = "" if has_unenriched else "AND (d.scientific_name IS NULL OR TRIM(d.scientific_name) = '')"
        for name in sorted(all_names):
            if await _probe("LOWER(d.display_name) = ?", name, extra_filter=unenriched_guard):
                return True
            if await _probe("LOWER(d.common_name) = ?", name, extra_filter=unenriched_guard):
                return True
        return False

    async def get_new_species_candidates(
        self,
        *,
        max_sightings: int,
        first_seen_cutoff: datetime,
        excluded_labels: list[str] | None = None,
        limit: int = 20,
        before: datetime | None = None,
        blocked_labels: Sequence[str] = (),
        blocked_species: Sequence[BlockedSpeciesEntry] = (),
    ) -> list[tuple[Detection, int]]:
        """Species with no confirmed history, represented by their latest sighting.

        A species qualifies while it has no manually confirmed detections, has no
        recorded history before ``first_seen_cutoff`` (across live detections,
        sealed daily totals, and lost captures), and has been seen on at most
        ``max_sightings`` distinct instance-local calendar days. Counting
        distinct days rather than raw detections keeps single-day bursts of
        misidentifications in the queue until an owner reviews them, while sealed
        daily totals prevent already-established feeder regulars from re-entering
        the queue on short-retention installs. With ``before``, history is read
        as it stood then, exclusive: a sighting at or after it is the next read's.
        """
        max_days = max(1, int(max_sightings))
        zone = instance_timezone()
        cutoff_utc = utc_naive_datetime(first_seen_cutoff)
        before_utc = utc_naive_datetime(before) if before is not None else None
        if before_utc is not None and before_utc <= cutoff_utc:
            return []
        cutoff_local_day = local_date(cutoff_utc, zone=zone)

        excluded = [label.strip().lower() for label in (excluded_labels or []) if label and label.strip()]
        excluded_set = set(excluded)

        # Phase 1: scan only the recent arrival window via idx_detections_time.
        # Any qualifying new species must have at least one visible detection at or after cutoff_utc.
        wide_start = (cutoff_utc - timedelta(days=1)).date().isoformat()
        if before_utc is not None:
            wide_end = (before_utc + timedelta(days=2)).date().isoformat()
            recent_sql = NEW_SPECIES_RECENT_WINDOW_BEFORE_SQL
            recent_params: tuple = (wide_start, wide_end)
        else:
            recent_sql = NEW_SPECIES_RECENT_WINDOW_SQL
            recent_params = (wide_start,)

        async with self.db.execute(recent_sql, recent_params) as cursor:
            raw_rows = await cursor.fetchall()
        if not raw_rows:
            return []

        # The recent window is tens of thousands of captures and a few dozen labels.
        # Unknown/hidden checks normalize each string; repeating them per row blocked
        # the event loop. One answer per distinct string is the same answer.
        named_species: dict[tuple[str, str | None], int] = {}
        hidden_label: dict[str, bool] = {}

        def _owner_named(display_name: str, category_name: str | None) -> int:
            key = (display_name, category_name)
            cached = named_species.get(key)
            if cached is None:
                cached = owner_named_species(display_name, category_name)
                named_species[key] = cached
            return cached

        def _label_hidden(label: str) -> bool:
            cached = hidden_label.get(label)
            if cached is None:
                cached = should_hide_species_label(label, extra_unknown_labels=excluded_labels)
                hidden_label[label] = cached
            return cached

        filtered_rows: list[
            tuple[int, datetime, str, str | None, str | None, str | None, int | None, int | None, bool]
        ] = []
        for row_id, det_time_raw, disp_raw, cat_raw, sci_raw, comm_raw, taxa_raw, sp_raw, manual_raw in raw_rows:
            if not det_time_raw or disp_raw is None:
                continue
            at = utc_naive_datetime(_parse_datetime(det_time_raw))
            if at < cutoff_utc or (before_utc is not None and at >= before_utc):
                continue
            disp = str(disp_raw)
            if disp.lower() in excluded_set:
                continue
            cat = str(cat_raw) if cat_raw is not None else None
            if _owner_named(disp, cat) != 1:
                continue
            disp_trimmed = disp.strip()
            if not disp_trimmed or _label_hidden(disp_trimmed):
                continue
            filtered_rows.append(
                (
                    int(row_id),
                    at,
                    disp,
                    cat,
                    str(sci_raw) if sci_raw is not None else None,
                    str(comm_raw) if comm_raw is not None else None,
                    int(taxa_raw) if taxa_raw is not None else None,
                    int(sp_raw) if sp_raw is not None else None,
                    bool(manual_raw),
                )
            )
        if not filtered_rows:
            return []

        has_taxonomy_cache = await self._table_exists("taxonomy_cache")
        by_sci: dict[str, list[tuple[str | None, str | None, int | None]]] = {}
        by_common: dict[str, list[tuple[str | None, str | None, int | None]]] = {}
        if has_taxonomy_cache:
            by_sci, by_common = await self._lookup_taxonomy_for_recent_rows(filtered_rows)

        @dataclass
        class _LiveSpeciesGroup:
            canonical_key: str
            row_ids: set[int]
            live_days: set[date]
            confirmed: bool
            first_seen: datetime
            latest_id: int
            species_id: int | None
            taxa_id: int | None
            scientific_name: str | None
            common_name: str | None
            display_name: str

        groups_by_key: dict[str, _LiveSpeciesGroup] = {}
        for row_id, at, disp, _cat, sci_raw, comm_raw, taxa_raw, sp_raw, is_confirmed in filtered_rows:
            matched_tc: list[tuple[str | None, str | None, int | None]] = []
            if has_taxonomy_cache:
                sci_lookup_key = (sci_raw or disp).lower()
                matched_tc.extend(by_sci.get(sci_lookup_key, ()))
                if sci_raw is None:
                    matched_tc.extend(by_common.get(disp.lower(), ()))
            if not matched_tc:
                matched_tc = [(None, None, None)]

            local_day = local_date(at, zone=zone)
            disp_trimmed = disp.strip()
            for tc_sci, tc_comm, tc_taxa_id in matched_tc:
                resolved_taxa = taxa_raw if taxa_raw is not None else tc_taxa_id
                resolved_sci_raw = sci_raw if sci_raw is not None else tc_sci
                resolved_comm_raw = comm_raw if comm_raw is not None else tc_comm
                resolved_sci = (
                    resolved_sci_raw.strip() if resolved_sci_raw is not None and resolved_sci_raw.strip() else None
                )
                resolved_comm = (
                    resolved_comm_raw.strip() if resolved_comm_raw is not None and resolved_comm_raw.strip() else None
                )
                canonical_key = self._build_canonical_key(sp_raw, resolved_taxa, resolved_sci_raw, disp)
                group = groups_by_key.get(canonical_key)
                if group is None:
                    groups_by_key[canonical_key] = _LiveSpeciesGroup(
                        canonical_key=canonical_key,
                        row_ids={row_id},
                        live_days={local_day} if local_day is not None else set(),
                        confirmed=is_confirmed,
                        first_seen=at,
                        latest_id=row_id,
                        species_id=sp_raw,
                        taxa_id=resolved_taxa,
                        scientific_name=resolved_sci,
                        common_name=resolved_comm,
                        display_name=disp_trimmed,
                    )
                else:
                    group.row_ids.add(row_id)
                    if local_day is not None:
                        group.live_days.add(local_day)
                    if is_confirmed:
                        group.confirmed = True
                    if at < group.first_seen:
                        group.first_seen = at
                    if row_id > group.latest_id:
                        group.latest_id = row_id
                    if sp_raw is not None and (group.species_id is None or sp_raw > group.species_id):
                        group.species_id = sp_raw
                    if resolved_taxa is not None and (group.taxa_id is None or resolved_taxa > group.taxa_id):
                        group.taxa_id = resolved_taxa
                    if resolved_sci is not None and (
                        group.scientific_name is None or resolved_sci > group.scientific_name
                    ):
                        group.scientific_name = resolved_sci
                    if resolved_comm is not None and (group.common_name is None or resolved_comm > group.common_name):
                        group.common_name = resolved_comm
                    if disp_trimmed > group.display_name:
                        group.display_name = disp_trimmed

        # Merge recent groups representing the same species (e.g. unenriched alongside enriched rows).
        @dataclass
        class _MergedLiveCluster:
            canonical_keys: list[str]
            identities: list[SpeciesIdentity]
            row_ids: set[int]
            live_days: set[date]
            confirmed: bool
            first_seen: datetime
            latest_id: int

        clusters: list[_MergedLiveCluster] = []
        for group in groups_by_key.values():
            identity = SpeciesIdentity(
                species_key=normalize_species_key(group.scientific_name, group.display_name),
                canonical_key=group.canonical_key or None,
                display_name=group.display_name,
                scientific_name=group.scientific_name,
                common_name=group.common_name,
                species_id=group.species_id,
                taxa_id=group.taxa_id,
            )
            matching_indices = [
                idx
                for idx, cluster in enumerate(clusters)
                if any(history_row_matches_candidate(identity, existing) for existing in cluster.identities)
            ]
            if not matching_indices:
                clusters.append(
                    _MergedLiveCluster(
                        canonical_keys=[group.canonical_key],
                        identities=[identity],
                        row_ids=set(group.row_ids),
                        live_days=set(group.live_days),
                        confirmed=group.confirmed,
                        first_seen=group.first_seen,
                        latest_id=group.latest_id,
                    )
                )
                continue

            primary = clusters[matching_indices[0]]
            primary.canonical_keys.append(group.canonical_key)
            primary.identities.append(identity)
            primary.row_ids.update(group.row_ids)
            primary.live_days.update(group.live_days)
            primary.confirmed = primary.confirmed or group.confirmed
            if group.first_seen < primary.first_seen:
                primary.first_seen = group.first_seen
            if group.latest_id > primary.latest_id:
                primary.latest_id = group.latest_id
            for extra_idx in reversed(matching_indices[1:]):
                extra = clusters.pop(extra_idx)
                primary.canonical_keys.extend(extra.canonical_keys)
                primary.identities.extend(extra.identities)
                primary.row_ids.update(extra.row_ids)
                primary.live_days.update(extra.live_days)
                primary.confirmed = primary.confirmed or extra.confirmed
                if extra.first_seen < primary.first_seen:
                    primary.first_seen = extra.first_seen
                if extra.latest_id > primary.latest_id:
                    primary.latest_id = extra.latest_id

        # Regular feeder species seen on > max_days days or already confirmed in the recent window
        # are eliminated immediately without ever touching older history.
        recent_survivors = [
            cluster for cluster in clusters if not cluster.confirmed and len(cluster.live_days) <= max_days
        ]
        if not recent_survivors:
            return []
        recent_survivors.sort(key=lambda item: item.first_seen, reverse=True)

        # Phase 2: for only the surviving candidates, check via indexed LIMIT 1 probes whether any
        # visible named detection existed before cutoff_utc.
        await owner_confirmed_sql(self.db, "d")
        preliminary_clusters: list[_MergedLiveCluster] = []
        for cluster in recent_survivors:
            if await self._has_prior_live_history(
                cluster.identities,
                cutoff_utc=cutoff_utc,
                excluded_labels=excluded_labels,
                excluded_lower=excluded,
                has_taxonomy_cache=has_taxonomy_cache,
            ):
                continue
            preliminary_clusters.append(cluster)

        if not preliminary_clusters:
            return []

        all_candidate_identities = [identity for cluster in preliminary_clusters for identity in cluster.identities]
        sealed_history, lost_history = await self._load_durable_species_history(
            all_candidate_identities,
            before=before,
            zone=zone,
        )

        # Evaluate day counts and durable history before loading full Detection rows.
        eligible_clusters: list[_MergedLiveCluster] = []
        for cluster in preliminary_clusters:
            sealed_days = {
                day
                for history_identity, day in sealed_history
                if any(history_row_matches_candidate(ident, history_identity) for ident in cluster.identities)
            }
            matching_lost = [
                detected_at
                for history_identity, detected_at in lost_history
                if any(history_row_matches_candidate(ident, history_identity) for ident in cluster.identities)
            ]
            lost_days = {local_day for dt in matching_lost if (local_day := local_date(dt, zone=zone)) is not None}
            if not is_new_species_candidate(
                confirmed=False,
                first_seen=cluster.first_seen,
                first_seen_cutoff=cutoff_utc,
                live_days=cluster.live_days,
                max_days=max_days,
                sealed_days=sealed_days,
                lost_days=lost_days,
                lost_earliest_seen=min(matching_lost) if matching_lost else None,
                cutoff_day=cutoff_local_day,
            ):
                continue
            eligible_clusters.append(cluster)

        if not eligible_clusters:
            return []

        chunk_size = 200
        latest_ids = [cluster.latest_id for cluster in eligible_clusters]
        detections_by_id: dict[int, Detection] = {}
        for start in range(0, len(latest_ids), chunk_size):
            id_chunk = latest_ids[start : start + chunk_size]
            id_placeholders = ",".join("?" for _ in id_chunk)
            async with self.db.execute(
                f"""
                SELECT {DETECTION_SELECT_COLUMNS}
                FROM detections d
                LEFT JOIN detection_favorites f ON f.detection_id = d.id
                WHERE d.id IN ({id_placeholders})
                """,
                id_chunk,
            ) as cursor:
                for row in await cursor.fetchall():
                    detection = _row_to_detection(row)
                    if detection.id is not None:
                        detections_by_id[detection.id] = detection

        candidates: list[tuple[Detection, int]] = []
        for cluster in eligible_clusters:
            detection = detections_by_id.get(cluster.latest_id)
            if detection is None:
                continue
            if _label_hidden(detection.display_name or "") or (
                detection.category_name and _label_hidden(detection.category_name)
            ):
                continue
            if (blocked_labels or blocked_species) and await self.species_is_blocked(
                detection, blocked_labels=blocked_labels, blocked_species=blocked_species
            ):
                continue
            candidates.append((detection, len(cluster.row_ids)))
            if len(candidates) >= max(1, limit):
                break
        return candidates

    async def count_visible_captures_by_identity(self) -> list[tuple[CaptureIdentity, int]]:
        """Every identity a visible capture stores, with how many captures store it, largest first.

        One grouped read of the history, so a rule can be applied once per identity rather than
        once per capture.
        """
        async with self.db.execute(
            """
            SELECT d.display_name, d.category_name, d.scientific_name, d.common_name, d.taxa_id, COUNT(*) AS captures
            FROM detections d
            WHERE (d.is_hidden = 0 OR d.is_hidden IS NULL)
              AND COALESCE(d.held_for_review, 0) = 0
              AND d.display_name IS NOT NULL
            GROUP BY d.display_name, d.category_name, d.scientific_name, d.common_name, d.taxa_id
            ORDER BY captures DESC, d.display_name ASC
            """
        ) as cursor:
            return [
                (
                    CaptureIdentity(
                        display_name=row[0],
                        category_name=row[1] or row[0],
                        scientific_name=row[2],
                        common_name=row[3],
                        taxa_id=row[4],
                    ),
                    int(row[5]),
                )
                for row in await cursor.fetchall()
            ]

    async def species_is_blocked(
        self,
        detection: Detection | CaptureIdentity,
        *,
        blocked_labels: Sequence[str],
        blocked_species: Sequence[BlockedSpeciesEntry],
    ) -> bool:
        scientific, common, taxa_id = detection.scientific_name, detection.common_name, detection.taxa_id
        label = detection.category_name or detection.display_name
        if is_blocked_species(
            blocked_labels=blocked_labels,
            blocked_species=blocked_species,
            label=label,
            extra_labels=[detection.display_name],
            scientific_name=scientific,
            common_name=common,
            taxa_id=taxa_id,
        ):
            return True
        if not label or (scientific and common and taxa_id is not None):
            return False
        # Older captures can carry a localized or raw label without its canonical identity.
        cached = await self.get_taxonomy_names(scientific or label)
        return is_blocked_species(
            blocked_labels=blocked_labels,
            blocked_species=blocked_species,
            label=label,
            extra_labels=[detection.display_name, scientific, common],
            scientific_name=cached["scientific_name"],
            common_name=cached["common_name"],
            taxa_id=taxa_id if taxa_id is not None else cached["taxa_id"],
        )

    async def _scan_waiting_in_window(
        self,
        *,
        window_start: datetime,
        window_end: datetime,
        threshold: float,
    ) -> dict[str, _WaitingCapture]:
        """Visible undecided detections inside [window_start, window_end) judged by presentation rules."""
        # Text bounds a day wider than the window keep the index in use for every stored format.
        wide_start = (window_start - timedelta(days=1)).date().isoformat()
        wide_end = (window_end + timedelta(days=2)).date().isoformat()
        async with self.db.execute(WAITING_IN_WINDOW_SQL, (wide_start, wide_end)) as cursor:
            rows = await cursor.fetchall()

        waiting: dict[str, _WaitingCapture] = {}
        for row_id, frigate_event, detection_time, display_name, category_name, score, deferred_at in rows:
            at = utc_naive_datetime(_parse_datetime(detection_time))
            if not window_start <= at < window_end:
                continue
            reason = _waiting_reason(display_name, category_name, score, threshold)
            if reason:
                waiting[frigate_event] = _WaitingCapture(
                    at, int(row_id), reason, deferred_at=_stored_deferral(deferred_at)
                )
        return waiting

    async def count_held_for_review(self) -> int:
        """Captures waiting because the owner always holds their species, whatever their age."""
        async with self.db.execute(HELD_COUNT_SQL) as cursor:
            row = await cursor.fetchone()
        return int(row[0]) if row else 0

    async def _first_held_for_review(self, limit: int) -> dict[str, _WaitingCapture]:
        async with self.db.execute(HELD_IN_QUEUE_ORDER_SQL, (max(1, int(limit)),)) as cursor:
            rows = await cursor.fetchall()
        return {
            frigate_event: _WaitingCapture(
                utc_naive_datetime(_parse_datetime(detection_time)),
                int(row_id),
                "always_review",
                deferred_at=_stored_deferral(deferred_at),
            )
            for row_id, frigate_event, detection_time, deferred_at in rows
        }

    async def count_unresolved_in_window(
        self,
        *,
        window_start: datetime,
        window_end: datetime,
        threshold: float,
        include_held: bool = False,
    ) -> int:
        """Count visible undecided detections inside [window_start, window_end).

        ``include_held`` adds every capture held for review, whatever its age, as the queue lists them.
        """
        waiting = await self._scan_waiting_in_window(
            window_start=window_start,
            window_end=window_end,
            threshold=threshold,
        )
        return len(waiting) + (await self.count_held_for_review() if include_held else 0)

    async def get_review_queue(
        self,
        *,
        window_start: datetime,
        window_end: datetime,
        threshold: float,
        max_sightings: int,
        first_seen_cutoff: datetime,
        new_species_limit: int,
        blocked_labels: Sequence[str],
        blocked_species: Sequence[BlockedSpeciesEntry],
        limit: int,
    ) -> tuple[list[ReviewQueueEntry], int, int]:
        # The candidate groups and the unresolved count describe one SQLite snapshot.
        await self.db.execute("BEGIN")
        try:
            new_species = await self.get_new_species_candidates(
                max_sightings=max_sightings,
                first_seen_cutoff=first_seen_cutoff,
                excluded_labels=hidden_species_exact_labels(),
                blocked_labels=blocked_labels,
                blocked_species=blocked_species,
                limit=new_species_limit,
                before=window_end,
            )
            return await self._read_review_queue(
                window_start=window_start,
                window_end=window_end,
                threshold=threshold,
                new_species=new_species,
                limit=limit,
            )
        finally:
            await self.db.rollback()

    async def _read_review_queue(
        self,
        *,
        window_start: datetime,
        window_end: datetime,
        threshold: float,
        new_species: list[tuple[Detection, int]],
        limit: int,
    ) -> tuple[list[ReviewQueueEntry], int, int]:
        """What is waiting on a person, with the full count however long the list is.

        A detection waits when it is visible, no person has decided it, it falls inside the
        window, and it has no species or scores below the threshold. Each new species' latest
        sighting waits too, wherever it falls, and counts once if it qualifies both ways. A capture
        held for review waits whatever its age, and is in neither of those groups.

        The captures nobody has skipped come first, oldest first, and the skipped ones after them
        in the order they were skipped (#1183). A skipped capture is still waiting and still counted.

        The window's rows are judged here rather than in SQL, by the same functions that present
        them: SQLite's text handling differs from Python's on whitespace and non-ASCII labels, and
        comparing stored times as text misplaces any row not written in today's format. The count
        and the list also come from one read, so they cannot disagree.
        """
        waiting = await self._scan_waiting_in_window(
            window_start=window_start,
            window_end=window_end,
            threshold=threshold,
        )
        held_count = await self.count_held_for_review()
        unresolved_count = len(waiting) + held_count
        newcomers = {detection.frigate_event: detection for detection, _sightings in new_species}
        newcomer_deferrals = await self._review_deferrals([int(d.id or 0) for d in newcomers.values()])
        # "First of its kind here" is the sharper question than "shaky score".
        for detection, sightings in new_species:
            at = utc_naive_datetime(detection.detection_time)
            row_id = int(detection.id or 0)
            waiting[detection.frigate_event] = _WaitingCapture(
                at, row_id, "new_species", sightings, deferred_at=newcomer_deferrals.get(row_id)
            )

        total = len(waiting) + held_count
        if held_count:
            waiting.update(await self._first_held_for_review(limit))
        ordered = sorted(waiting.items(), key=lambda item: _queue_position(item[1]))[: max(1, int(limit))]
        to_read = [item[1].row_id for item in ordered if item[0] not in newcomers]
        detections: dict[str, Detection] = dict(newcomers)
        if to_read:
            placeholders = ",".join("?" for _ in to_read)
            async with self.db.execute(
                f"""
                SELECT {DETECTION_SELECT_COLUMNS}
                FROM detections d
                LEFT JOIN detection_favorites f ON f.detection_id = d.id
                WHERE d.id IN ({placeholders})
                """,
                to_read,
            ) as cursor:
                for row in await cursor.fetchall():
                    detection = _row_to_detection(row)
                    detections[detection.frigate_event] = detection

        entries = [
            ReviewQueueEntry(detections[event], item.reason, item.sightings)
            for event, item in ordered
            if event in detections
        ]
        return entries, total, unresolved_count

    async def _review_deferrals(self, row_ids: Sequence[int]) -> dict[int, datetime]:
        """When each of these captures was last skipped, for those that were."""
        if not row_ids:
            return {}
        placeholders = ",".join("?" for _ in row_ids)
        async with self.db.execute(
            f"SELECT id, review_deferred_at FROM detections WHERE id IN ({placeholders}) "
            "AND review_deferred_at IS NOT NULL",
            list(row_ids),
        ) as cursor:
            return {int(row_id): _stored_deferral(value) for row_id, value in await cursor.fetchall()}

    async def claim_birdweather_report(self, frigate_event: str) -> bool:
        """Take the report a released capture still owes. True once per capture, however it is decided again."""
        await self.db.execute(
            """UPDATE detections SET birdweather_report_due = 0
               WHERE frigate_event = ? AND birdweather_report_due = 1
                 AND held_for_review = 0 AND COALESCE(is_hidden, 0) = 0""",
            (frigate_event,),
        )
        claimed = await self._last_statement_changes() > 0
        await self.db.commit()
        return claimed

    async def defer_review(self, frigate_event: str) -> Optional[bool]:
        """Send a capture to the back of Needs your call (#1183). None when there is no such capture.

        A decided or hidden capture, or one outside the longest supported queue lookback, is left
        unchanged. A capture held for review has no lookback. Skipping again moves it behind the captures skipped since.
        """
        await self.db.execute("BEGIN IMMEDIATE")
        try:
            async with self.db.execute(
                """SELECT id, detection_time, is_hidden, manual_tagged, held_for_review
                   FROM detections WHERE frigate_event = ?""",
                (frigate_event,),
            ) as cursor:
                capture = await cursor.fetchone()
            if capture is None:
                return None
            row_id, detection_time, hidden, decided, held = capture
            now = utc_naive_now()
            cutoff = now - timedelta(days=REVIEW_QUEUE_MAX_NEW_SPECIES_DAYS)
            in_lookback = cutoff <= utc_naive_datetime(_parse_datetime(detection_time)) < now
            if hidden or decided or not (held or in_lookback):
                return False
            async with self.db.execute(
                "SELECT last_deferred_at FROM review_deferral_clock WHERE singleton = 1"
            ) as cursor:
                previous = await cursor.fetchone()
            # Reserve the next time in SQLite's write order. Undo can restore a cleared mark,
            # so the last assigned time must survive even when no capture currently has it.
            if previous:
                now = max(now, utc_naive_datetime(_parse_datetime(previous[0])) + timedelta(microseconds=1))
            deferred_at = serialize_storage_datetime(now)
            await self.db.execute(
                "INSERT INTO review_deferral_clock (singleton, last_deferred_at) VALUES (1, ?) "
                "ON CONFLICT (singleton) DO UPDATE SET last_deferred_at = excluded.last_deferred_at",
                (deferred_at,),
            )
            await self.db.execute("UPDATE detections SET review_deferred_at = ? WHERE id = ?", (deferred_at, row_id))
            await self.db.commit()
            return True
        finally:
            if self.db.in_transaction:
                await self.db.rollback()

    async def delete_by_frigate_event(self, frigate_event: str, *, preserve_favorites: bool = False) -> bool:
        """Delete a detection by Frigate event ID. Returns True if deleted."""
        query = "DELETE FROM detections WHERE frigate_event = ?"
        if preserve_favorites:
            query += """ AND NOT EXISTS (
                SELECT 1 FROM detection_favorites f WHERE f.detection_id = detections.id
            )"""
        sealed_day = await self._sealed_day_before(frigate_event)
        await self.db.execute(query, (frigate_event,))
        changed = await self._last_statement_changes()
        await self._sealed_day_after(sealed_day)
        if changed > 0:
            from app.repositories.capture_diagnostics_repository import CaptureDiagnosticsRepository
            from app.services.personalization_service import FEEDBACK_SOURCE_VIDEO_CONSENSUS

            await CaptureDiagnosticsRepository(self.db).delete_for_capture("bird", frigate_event, commit=False)
            await self.delete_classification_feedback_for_event(
                frigate_event,
                source=FEEDBACK_SOURCE_VIDEO_CONSENSUS,
                commit=False,
            )
        await self.db.commit()
        return changed > 0

    async def create(self, detection: Detection) -> None:
        sub_label = normalize_sub_label(detection.sub_label)
        checked_at = utc_naive_now()
        try:
            await self.db.execute(
                """
                INSERT INTO detections (detection_time, detection_index, score, display_name, category_name, frigate_event, camera_name, is_hidden, held_for_review, frigate_score, sub_label, audio_confirmed, audio_species, audio_score, temperature, weather_condition, weather_cloud_cover, weather_wind_speed, weather_wind_direction, weather_precipitation, weather_rain, weather_snowfall, scientific_name, common_name, taxa_id, species_id, model_artifact_id, model_output_index, classification_model_id, manual_tagged, frigate_status, frigate_missing_since, frigate_last_checked_at, frigate_last_error, classification_input_json, illuminance_lux)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
                (
                    detection.detection_time,
                    detection.detection_index,
                    detection.score,
                    detection.display_name,
                    detection.category_name,
                    detection.frigate_event,
                    detection.camera_name,
                    1 if detection.is_hidden else 0,
                    1 if (detection.held_for_review and not detection.is_hidden and not detection.manual_tagged) else 0,
                    detection.frigate_score,
                    sub_label,
                    1 if detection.audio_confirmed else 0,
                    detection.audio_species,
                    detection.audio_score,
                    detection.temperature,
                    detection.weather_condition,
                    detection.weather_cloud_cover,
                    detection.weather_wind_speed,
                    detection.weather_wind_direction,
                    detection.weather_precipitation,
                    detection.weather_rain,
                    detection.weather_snowfall,
                    detection.scientific_name,
                    detection.common_name,
                    detection.taxa_id,
                    detection.species_id,
                    detection.model_artifact_id,
                    detection.model_output_index,
                    detection.classification_model_id,
                    1 if detection.manual_tagged else 0,
                    "present",
                    None,
                    checked_at,
                    None,
                    _classification_input_json(detection.classification_input),
                    detection.illuminance_lux,
                ),
            )
            await self.db.commit()
        except aiosqlite.IntegrityError as e:
            if "UNIQUE constraint failed: detections.frigate_event" in str(e):
                log.debug(
                    "Duplicate frigate_event insert skipped (idempotent)",
                    frigate_event=detection.frigate_event,
                )
            else:
                raise

    async def update(self, detection: Detection) -> None:
        sub_label = normalize_sub_label(detection.sub_label)
        checked_at = utc_naive_now()
        await self.db.execute(
            """
            UPDATE detections
            SET detection_time = ?, detection_index = ?, score = ?, display_name = ?, category_name = ?, frigate_score = ?, sub_label = ?, audio_confirmed = ?, audio_species = ?, audio_score = ?, temperature = ?, weather_condition = ?, weather_cloud_cover = ?, weather_wind_speed = ?, weather_wind_direction = ?, weather_precipitation = ?, weather_rain = ?, weather_snowfall = ?, scientific_name = ?, common_name = ?, taxa_id = ?, manual_tagged = ?, held_for_review = ?, frigate_status = 'present', frigate_missing_since = NULL, frigate_last_checked_at = ?, frigate_last_error = NULL, classification_input_json = ?
            WHERE frigate_event = ?
        """,
            (
                detection.detection_time,
                detection.detection_index,
                detection.score,
                detection.display_name,
                detection.category_name,
                detection.frigate_score,
                sub_label,
                detection.audio_confirmed,
                detection.audio_species,
                detection.audio_score,
                detection.temperature,
                detection.weather_condition,
                detection.weather_cloud_cover,
                detection.weather_wind_speed,
                detection.weather_wind_direction,
                detection.weather_precipitation,
                detection.weather_rain,
                detection.weather_snowfall,
                detection.scientific_name,
                detection.common_name,
                detection.taxa_id,
                1 if detection.manual_tagged else 0,
                1 if (detection.held_for_review and not detection.is_hidden and not detection.manual_tagged) else 0,
                checked_at,
                _classification_input_json(detection.classification_input),
                detection.frigate_event,
            ),
        )
        await self.db.commit()

    async def list_for_weather_backfill(self, start: str, end: str, only_missing: bool = True) -> list[dict]:
        """Return detections within range for weather backfill."""
        query = """
            SELECT frigate_event, detection_time, temperature, weather_condition, weather_cloud_cover,
                   weather_wind_speed, weather_wind_direction, weather_precipitation, weather_rain, weather_snowfall
            FROM detections
            WHERE datetime(detection_time) >= datetime(?)
              AND datetime(detection_time) < datetime(?)
        """
        params = [start, end]
        if only_missing:
            query += """
                AND (
                    temperature IS NULL OR
                    weather_condition IS NULL OR
                    weather_cloud_cover IS NULL OR
                    weather_wind_speed IS NULL OR
                    weather_wind_direction IS NULL OR
                    weather_precipitation IS NULL OR
                    weather_rain IS NULL OR
                    weather_snowfall IS NULL
                )
            """
        cursor = await self.db.execute(query, params)
        rows = await cursor.fetchall()
        return [
            {
                "frigate_event": row[0],
                "detection_time": row[1],
                "temperature": row[2],
                "weather_condition": row[3],
                "weather_cloud_cover": row[4],
                "weather_wind_speed": row[5],
                "weather_wind_direction": row[6],
                "weather_precipitation": row[7],
                "weather_rain": row[8],
                "weather_snowfall": row[9],
            }
            for row in rows
        ]

    async def update_weather_fields(
        self,
        frigate_event: str,
        temperature: float | None,
        weather_condition: str | None,
        cloud_cover: float | None,
        wind_speed: float | None,
        wind_direction: float | None,
        precipitation: float | None,
        rain: float | None,
        snowfall: float | None,
    ) -> None:
        await self.db.execute(
            """
            UPDATE detections
            SET temperature = ?,
                weather_condition = ?,
                weather_cloud_cover = ?,
                weather_wind_speed = ?,
                weather_wind_direction = ?,
                weather_precipitation = ?,
                weather_rain = ?,
                weather_snowfall = ?
            WHERE frigate_event = ?
        """,
            (
                temperature,
                weather_condition,
                cloud_cover,
                wind_speed,
                wind_direction,
                precipitation,
                rain,
                snowfall,
                frigate_event,
            ),
        )
        await self.db.commit()

    async def set_sub_label(self, frigate_event: str, sub_label: str | None) -> None:
        await self.db.execute("UPDATE detections SET sub_label = ? WHERE frigate_event = ?", (sub_label, frigate_event))
        await self.db.commit()

    async def upsert_if_higher_score(
        self,
        detection: Detection,
        *,
        initial_label_source: str | None = None,
        birdweather_report_due: bool = False,
    ) -> tuple[bool, bool]:
        """Insert if missing, otherwise update only when score/audio is better.

        ``initial_label_source`` is recorded with the first classification, in the
        same transaction as the insert, and never on an update. With ``birdweather_report_due``, a
        capture this write leaves held for review remembers in the same transaction that it has yet
        to be reported to BirdWeather.

        Returns:
            Tuple of (was_inserted, was_updated)
        """
        sub_label = normalize_sub_label(detection.sub_label)
        checked_at = utc_naive_now()
        insert_params = (
            detection.detection_time,
            detection.detection_index,
            detection.score,
            detection.display_name,
            detection.category_name,
            detection.frigate_event,
            detection.camera_name,
            1 if detection.is_hidden else 0,
            1 if (detection.held_for_review and not detection.is_hidden and not detection.manual_tagged) else 0,
            detection.frigate_score,
            sub_label,
            1 if detection.audio_confirmed else 0,
            detection.audio_species,
            detection.audio_score,
            detection.temperature,
            detection.weather_condition,
            detection.weather_cloud_cover,
            detection.weather_wind_speed,
            detection.weather_wind_direction,
            detection.weather_precipitation,
            detection.weather_rain,
            detection.weather_snowfall,
            getattr(detection, "scientific_name", None),
            getattr(detection, "common_name", None),
            getattr(detection, "taxa_id", None),
            detection.species_id,
            detection.model_artifact_id,
            detection.model_output_index,
            detection.classification_model_id,
            1 if detection.manual_tagged else 0,
            "present",
            None,
            checked_at,
            None,
            _classification_input_json(detection.classification_input),
            detection.illuminance_lux,
        )

        # Attempt insert first.
        await self.db.execute(
            """
            INSERT OR IGNORE INTO detections
            (detection_time, detection_index, score, display_name, category_name, frigate_event, camera_name, is_hidden, held_for_review, frigate_score, sub_label, audio_confirmed, audio_species, audio_score, temperature, weather_condition, weather_cloud_cover, weather_wind_speed, weather_wind_direction, weather_precipitation, weather_rain, weather_snowfall, scientific_name, common_name, taxa_id, species_id, model_artifact_id, model_output_index, classification_model_id, manual_tagged, frigate_status, frigate_missing_since, frigate_last_checked_at, frigate_last_error, classification_input_json, illuminance_lux)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            insert_params,
        )
        inserted = await self._last_statement_changes() > 0
        if inserted:
            if initial_label_source:
                await self._record_initial_label_source(detection.frigate_event, initial_label_source)
            if birdweather_report_due and detection.held_for_review:
                await self._note_birdweather_report_due(detection.frigate_event)
            await self.db.commit()
            return (True, False)

        # Existing row: update only when it improves quality.
        sealed_day = await self._sealed_day_before(detection.frigate_event)
        await self.db.execute(
            """
            UPDATE detections
            SET detection_time = :detection_time,
                detection_index = :detection_index,
                score = :score,
                display_name = :display_name,
                category_name = :category_name,
                frigate_score = CASE
                    WHEN :frigate_score IS NULL THEN frigate_score
                    WHEN frigate_score IS NULL THEN :frigate_score
                    ELSE MAX(:frigate_score, frigate_score)
                END,
                sub_label = COALESCE(:sub_label, sub_label),
                audio_confirmed = CASE
                    WHEN :audio_confirmed = 1 THEN 1
                    ELSE COALESCE(audio_confirmed, 0)
                END,
                audio_species = CASE
                    WHEN :audio_confirmed = 1
                     AND COALESCE(:audio_score, -1) >= COALESCE(audio_score, -1)
                    THEN COALESCE(:audio_species, audio_species)
                    ELSE audio_species
                END,
                audio_score = CASE
                    WHEN :audio_confirmed = 1
                     AND :audio_score IS NOT NULL
                     AND :audio_score >= COALESCE(audio_score, -1)
                    THEN :audio_score
                    ELSE audio_score
                END,
                temperature = COALESCE(:temperature, temperature),
                weather_condition = COALESCE(:weather_condition, weather_condition),
                weather_cloud_cover = COALESCE(:weather_cloud_cover, weather_cloud_cover),
                weather_wind_speed = COALESCE(:weather_wind_speed, weather_wind_speed),
                weather_wind_direction = COALESCE(:weather_wind_direction, weather_wind_direction),
                weather_precipitation = COALESCE(:weather_precipitation, weather_precipitation),
                weather_rain = COALESCE(:weather_rain, weather_rain),
                weather_snowfall = COALESCE(:weather_snowfall, weather_snowfall),
                -- The first reading is the one taken nearest the detection; a later frame
                -- of the same event neither replaces nor erases it.
                illuminance_lux = COALESCE(illuminance_lux, :illuminance_lux),
                scientific_name = CASE
                    WHEN LOWER(TRIM(:category_name)) = LOWER(TRIM(category_name))
                    THEN COALESCE(:scientific_name, scientific_name)
                    ELSE :scientific_name
                END,
                common_name = CASE
                    WHEN LOWER(TRIM(:category_name)) = LOWER(TRIM(category_name))
                    THEN COALESCE(:common_name, common_name)
                    ELSE :common_name
                END,
                taxa_id = CASE
                    WHEN LOWER(TRIM(:category_name)) = LOWER(TRIM(category_name))
                    THEN COALESCE(:taxa_id, taxa_id)
                    ELSE :taxa_id
                END,
                species_id = CASE
                    WHEN LOWER(TRIM(:category_name)) = LOWER(TRIM(category_name))
                    THEN COALESCE(:species_id, species_id)
                    ELSE :species_id
                END,
                model_artifact_id = :model_artifact_id,
                model_output_index = :model_output_index,
                classification_model_id = :classification_model_id,
                classification_input_json = :classification_input_json,
                manual_tagged = manual_tagged,
                -- The hold follows the name. A better frame of the same bird changes nothing: a
                -- capture already in history stays there, and one already waiting still waits.
                held_for_review = CASE
                    WHEN COALESCE(is_hidden, 0) = 1 THEN 0
                    WHEN LOWER(TRIM(:category_name)) = LOWER(TRIM(category_name))
                      OR LOWER(TRIM(:scientific_name)) = LOWER(TRIM(scientific_name))
                      OR :species_id = species_id
                      OR :taxa_id = taxa_id
                    THEN held_for_review
                    ELSE :held_for_review
                END,
                frigate_status = 'present',
                frigate_missing_since = NULL,
                frigate_last_checked_at = :checked_at,
                frigate_last_error = NULL
            WHERE frigate_event = :frigate_event
              AND COALESCE(manual_tagged, 0) = 0
              AND (
                    :score > score
                    OR (
                        :audio_confirmed = 1
                        AND (
                            COALESCE(audio_confirmed, 0) = 0
                            OR COALESCE(:audio_score, -1) > COALESCE(audio_score, -1)
                        )
                    )
              )
        """,
            {
                "detection_time": detection.detection_time,
                "detection_index": detection.detection_index,
                "score": detection.score,
                "display_name": detection.display_name,
                "category_name": detection.category_name,
                "frigate_score": detection.frigate_score,
                "sub_label": sub_label,
                "audio_confirmed": 1 if detection.audio_confirmed else 0,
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
                "illuminance_lux": detection.illuminance_lux,
                "scientific_name": getattr(detection, "scientific_name", None),
                "common_name": getattr(detection, "common_name", None),
                "taxa_id": getattr(detection, "taxa_id", None),
                "species_id": detection.species_id,
                "model_artifact_id": detection.model_artifact_id,
                "model_output_index": detection.model_output_index,
                "classification_model_id": detection.classification_model_id,
                "classification_input_json": _classification_input_json(detection.classification_input),
                "held_for_review": 1 if detection.held_for_review else 0,
                "checked_at": checked_at,
                "frigate_event": detection.frigate_event,
            },
        )
        updated = await self._last_statement_changes() > 0
        await self._sealed_day_after(sealed_day)
        if updated and birdweather_report_due:
            await self._note_birdweather_report_due(detection.frigate_event)
        if updated and await self._table_exists("classification_feedback"):
            from app.services.personalization_service import FEEDBACK_SOURCE_VIDEO_CONSENSUS

            await self.db.execute(
                """
                DELETE FROM classification_feedback
                WHERE frigate_event = ?
                  AND source = ?
                  AND (
                      LOWER(TRIM(corrected_label)) != LOWER(TRIM(?))
                      OR EXISTS (
                          SELECT 1 FROM detections d
                          WHERE d.frigate_event = classification_feedback.frigate_event
                            AND COALESCE(d.held_for_review, 0) = 1
                      )
                  )
                """,
                (
                    detection.frigate_event,
                    FEEDBACK_SOURCE_VIDEO_CONSENSUS,
                    detection.category_name or "",
                ),
            )
        await self.db.commit()
        return (False, updated)

    async def _note_birdweather_report_due(self, frigate_event: str) -> None:
        await self.db.execute(
            "UPDATE detections SET birdweather_report_due = 1 WHERE frigate_event = ? AND held_for_review = 1",
            (frigate_event,),
        )

    async def distinct_scientific_names_without_identity(self) -> list[str]:
        """Every distinct scientific name on rows that have no canonical identity yet."""
        cursor = await self.db.execute(
            "SELECT DISTINCT scientific_name FROM detections"
            " WHERE species_id IS NULL AND scientific_name IS NOT NULL AND TRIM(scientific_name) != ''"
        )
        rows = await cursor.fetchall()
        return [str(row[0]) for row in rows]

    async def assign_species_id_by_scientific_name(self, scientific_name: str, species_id: int) -> int:
        """Backfill one resolved name onto its identity-less rows; returns rows changed.

        Only `species_id` is written: name snapshots and artifact provenance
        are never touched, and an identity already present is never replaced.
        """
        await self.db.execute(
            "UPDATE detections SET species_id = ?"
            " WHERE species_id IS NULL AND LOWER(TRIM(scientific_name)) = LOWER(TRIM(?))",
            (species_id, scientific_name),
        )
        changed = await self._last_statement_changes()
        await self.db.commit()
        return changed

    async def distinct_scientific_names_with_identity(self) -> list[str]:
        """Every distinct scientific name on rows that already carry an identity."""
        cursor = await self.db.execute(
            "SELECT DISTINCT scientific_name FROM detections"
            " WHERE species_id IS NOT NULL AND scientific_name IS NOT NULL AND TRIM(scientific_name) != ''"
        )
        rows = await cursor.fetchall()
        return [str(row[0]) for row in rows]

    async def repair_species_id_by_scientific_name(self, scientific_name: str, species_id: int) -> int:
        """Correct rows whose identity names a different bird than their own name.

        Before manual corrections carried identity, a hand-retagged detection
        kept the old bird's `species_id` under the new name, so the leaderboard
        showed one species twice (#386). The row's scientific name is what the
        owner asserted, so identity is re-derived from it. Only `species_id` is
        written and only where it disagrees; agreeing rows are untouched.
        """
        await self.db.execute(
            "UPDATE detections SET species_id = ?"
            " WHERE species_id IS NOT NULL AND species_id != ?"
            " AND LOWER(TRIM(scientific_name)) = LOWER(TRIM(?))",
            (species_id, species_id, scientific_name),
        )
        changed = await self._last_statement_changes()
        await self.db.commit()
        return changed

    async def insert_if_not_exists(self, detection: Detection) -> bool:
        """Atomically insert a detection only if it doesn't already exist.

        Uses SQLite's INSERT OR IGNORE to prevent race conditions.
        Useful for backfill operations where we don't want to update existing records.

        Args:
            detection: The detection to insert

        Returns:
            True if inserted, False if already existed
        """
        sub_label = normalize_sub_label(detection.sub_label)
        checked_at = utc_naive_now()
        await self.db.execute(
            """
            INSERT OR IGNORE INTO detections
            (detection_time, detection_index, score, display_name, category_name, frigate_event, camera_name, is_hidden, held_for_review, frigate_score, sub_label, audio_confirmed, audio_species, audio_score, temperature, weather_condition, weather_cloud_cover, weather_wind_speed, weather_wind_direction, weather_precipitation, weather_rain, weather_snowfall, scientific_name, common_name, taxa_id, species_id, model_artifact_id, model_output_index, classification_model_id, manual_tagged, frigate_status, frigate_missing_since, frigate_last_checked_at, frigate_last_error, classification_input_json, illuminance_lux)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                detection.detection_time,
                detection.detection_index,
                detection.score,
                detection.display_name,
                detection.category_name,
                detection.frigate_event,
                detection.camera_name,
                1 if detection.is_hidden else 0,
                1 if (detection.held_for_review and not detection.is_hidden and not detection.manual_tagged) else 0,
                detection.frigate_score,
                sub_label,
                1 if detection.audio_confirmed else 0,
                detection.audio_species,
                detection.audio_score,
                detection.temperature,
                detection.weather_condition,
                detection.weather_cloud_cover,
                detection.weather_wind_speed,
                detection.weather_wind_direction,
                detection.weather_precipitation,
                detection.weather_rain,
                detection.weather_snowfall,
                detection.scientific_name,
                detection.common_name,
                detection.taxa_id,
                detection.species_id,
                detection.model_artifact_id,
                detection.model_output_index,
                detection.classification_model_id,
                1 if detection.manual_tagged else 0,
                "present",
                None,
                checked_at,
                None,
                _classification_input_json(detection.classification_input),
                detection.illuminance_lux,
            ),
        )
        changes = await self._last_statement_changes()
        await self.db.commit()
        return changes > 0

    def _species_fast_path_eligible(
        self,
        *,
        species: str | None,
        species_any: list[str] | None,
        taxa_id: int | None,
        sort: str,
        start_date: datetime | None,
        end_date: datetime | None,
        camera: str | None,
        favorite_only: bool,
        audio_confirmed_only: bool,
        frigate_event: str | None,
    ) -> bool:
        """The pathological shape is a bare species filter ordered by time.

        Any other filter narrows the walk on its own (the reporter measured a
        date range fixing it), and the hidden-species label matching needs
        LIKE fragments no index serves, so only the bare shape takes the
        seek-per-branch path.
        """
        if not (species or species_any or taxa_id is not None):
            return False
        if sort not in ("newest", "oldest"):
            return False
        if start_date or end_date or camera or frigate_event:
            return False
        if favorite_only or audio_confirmed_only:
            return False
        if species and should_hide_species_label(species):
            return False
        if any(should_hide_species_label(name) for name in species_any or []):
            return False
        return True

    async def _collect_species_filter_terms(
        self,
        species: str | None,
        species_any: list[str] | None,
        taxa_id: int | None,
    ) -> tuple[list[int], list[str], dict[str, list[str]]]:
        taxa_ids: list[int] = []
        names: list[str] = []
        # The general query's join is not symmetric: a row carrying its own
        # scientific name is matched on that name alone, and only a row with
        # no scientific name is matched on its display name. Keeping the two
        # roles apart is what stops the seek claiming rows the count will not.
        cache_terms: dict[str, list[str]] = {"scientific": [], "display": []}

        def _add_taxa(value: int | None) -> None:
            if value is not None and value not in taxa_ids:
                taxa_ids.append(int(value))

        def _add_name(value: str | None) -> None:
            lowered = str(value or "").strip().lower()
            if lowered and lowered not in names:
                names.append(lowered)

        _add_taxa(taxa_id)
        for requested in [species, *(species_any or [])]:
            if not requested:
                continue
            alias_info = await self.resolve_species_aliases(requested)
            _add_taxa(alias_info.get("taxa_id"))
            _add_name(alias_info.get("scientific_name"))
            for name in alias_info.get("match_names") or []:
                _add_name(name)

        # The general query reaches a row whose own taxon id was never filled
        # by joining the taxonomy cache; these names let the fast path reach
        # the same rows by seek, and they are applied only where the row has
        # no taxon of its own, which is exactly what that COALESCE means.
        if taxa_ids and await self._table_exists("taxonomy_cache"):
            placeholders = ",".join("?" for _ in taxa_ids)
            async with self.db.execute(
                f"SELECT scientific_name, common_name FROM taxonomy_cache WHERE taxa_id IN ({placeholders})",
                taxa_ids,
            ) as cursor:
                for row in await cursor.fetchall():
                    scientific = str(row[0] or "").strip().lower()
                    common = str(row[1] or "").strip().lower()
                    if scientific and scientific not in cache_terms["scientific"]:
                        cache_terms["scientific"].append(scientific)
                    for value in (scientific, common):
                        if value and value not in cache_terms["display"]:
                            cache_terms["display"].append(value)
        return taxa_ids, names, cache_terms

    def _build_species_fast_path_query(
        self,
        *,
        taxa_ids: list[int],
        names: list[str],
        cache_terms: dict[str, list[str]] | None = None,
        limit: int,
        offset: int,
        sort: str,
        include_hidden: bool,
        hidden_only: bool,
        include_held: bool = False,
    ) -> tuple[str, list]:
        """One newest-first (or oldest-first) seek per species term.

        Each branch takes its own top of the (term, time) index, capped at
        limit+offset, and the outer query orders the merged candidates. Both
        extremes stay seeks: a rare species has few candidates, a common one
        caps every branch at a page.
        """
        direction = "DESC" if sort == "newest" else "ASC"
        if hidden_only:
            hidden_clause = "is_hidden = 1"
        elif include_hidden:
            hidden_clause = "1 = 1" if include_held else "COALESCE(held_for_review, 0) = 0"
        else:
            hidden_clause = (
                "(is_hidden = 0 OR is_hidden IS NULL)"
                if include_held
                else "(is_hidden = 0 OR is_hidden IS NULL) AND COALESCE(held_for_review, 0) = 0"
            )
        branch_limit = max(1, int(limit)) + max(0, int(offset))

        branches: list[str] = []
        params: list = []

        def _branch(where: str, value: int | str) -> None:
            branches.append(
                f"SELECT id FROM (SELECT id FROM detections WHERE {where} AND {hidden_clause} "
                f"ORDER BY detection_time {direction}, id {direction} LIMIT {branch_limit})"
            )
            params.append(value)

        for taxa in taxa_ids:
            _branch("taxa_id = ?", taxa)
        for column in ("display_name", "scientific_name", "common_name"):
            for name in names:
                _branch(f"LOWER({column}) = ?", name)

        # The cache only identifies a row that has no taxon of its own, and
        # then only through the column the join would have used.
        terms = cache_terms or {}
        for name in terms.get("scientific") or []:
            _branch("LOWER(scientific_name) = ? AND taxa_id IS NULL", name)
        for name in terms.get("display") or []:
            _branch("LOWER(display_name) = ? AND taxa_id IS NULL AND scientific_name IS NULL", name)

        union = " UNION ".join(branches)
        query = (
            f"SELECT {DETECTION_SELECT_COLUMNS} FROM detections d "
            "LEFT JOIN detection_favorites f ON f.detection_id = d.id "
            f"WHERE d.id IN ({union}) ORDER BY d.detection_time {direction}, d.id {direction} LIMIT ? OFFSET ?"
        )
        params.extend([limit, offset])
        return query, params

    async def get_all(
        self,
        limit: int = 50,
        offset: int = 0,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        species: str | None = None,
        species_any: list[str] | None = None,
        taxa_id: int | None = None,
        camera: str | None = None,
        sort: str = "newest",
        include_hidden: bool = False,
        hidden_only: bool = False,
        include_held: bool = False,
        favorite_only: bool = False,
        audio_confirmed_only: bool = False,
        public_audio_evidence: bool = False,
        multiple_species_only: bool = False,
        owner_confirmed_only: bool = False,
        frigate_event: str | None = None,
        species_ids: Collection[int] | None = None,
    ) -> list[Detection]:
        if (
            species_ids is None
            and not multiple_species_only
            and not owner_confirmed_only
            and self._species_fast_path_eligible(
                species=species,
                species_any=species_any,
                taxa_id=taxa_id,
                sort=sort,
                start_date=start_date,
                end_date=end_date,
                camera=camera,
                favorite_only=favorite_only,
                audio_confirmed_only=audio_confirmed_only,
                frigate_event=frigate_event,
            )
        ):
            taxa_ids, names, cache_terms = await self._collect_species_filter_terms(species, species_any, taxa_id)
            if taxa_ids or names:
                query, params = self._build_species_fast_path_query(
                    taxa_ids=taxa_ids,
                    names=names,
                    cache_terms=cache_terms,
                    limit=limit,
                    offset=offset,
                    sort=sort,
                    include_hidden=include_hidden,
                    hidden_only=hidden_only,
                    include_held=include_held,
                )
                async with self.db.execute(query, params) as cursor:
                    rows = await cursor.fetchall()
                return [_row_to_detection(row) for row in rows]

        has_taxonomy_cache = await self._table_exists("taxonomy_cache")
        # The join is kept only for a `taxa_id` filter, which still reads the
        # cached taxon id for a detection that has none of its own. Species
        # filtering no longer needs it: the alias resolver supplies the names
        # the join used to reach, and the join cost a scan of the whole
        # taxonomy cache per detection row plus a DISTINCT over every column.
        needs_taxonomy_cache = bool(has_taxonomy_cache and taxa_id is not None)
        query = (
            """
            SELECT """
            + ("DISTINCT " if needs_taxonomy_cache else "")
            + DETECTION_SELECT_COLUMNS
            + """
            FROM detections d
            LEFT JOIN detection_favorites f ON f.detection_id = d.id
        """
        )
        if needs_taxonomy_cache:
            query += f"\n            LEFT JOIN taxonomy_cache tc_filter ON {cached_names_match_sql('tc_filter')}\n"
        params: list = []
        conditions = []

        # Hidden rows are excluded by default; the Explorer's Hidden facet
        # asks for them exclusively, which outranks merely including them.
        if hidden_only:
            conditions.append("d.is_hidden = 1")
        elif not include_hidden:
            conditions.append("(d.is_hidden = 0 OR d.is_hidden IS NULL)")
        if not hidden_only and not include_held:
            conditions.append("COALESCE(d.held_for_review, 0) = 0")

        window_conditions, window_params = utc_window_conditions(
            "d.detection_time", start_date, end_date, end_inclusive=True
        )
        conditions += window_conditions
        params += window_params
        if species:
            species_condition, species_params = await self._build_canonical_species_condition(
                detection_alias="d",
                species_name=species,
                has_taxonomy_cache=False,
            )
            conditions.append(species_condition)
            params.extend(species_params)
        if species_any:
            any_clauses: list[str] = []
            any_params: list = []
            for species_name in species_any:
                clause, clause_params = await self._build_canonical_species_condition(
                    detection_alias="d",
                    species_name=species_name,
                    has_taxonomy_cache=False,
                )
                any_clauses.append(clause)
                any_params.extend(clause_params)
            if any_clauses:
                conditions.append("(" + " OR ".join(any_clauses) + ")")
                params.extend(any_params)
        if taxa_id is not None:
            if needs_taxonomy_cache:
                conditions.append("COALESCE(d.taxa_id, tc_filter.taxa_id) = ?")
            else:
                conditions.append("d.taxa_id = ?")
            params.append(taxa_id)
        if camera:
            conditions.append("d.camera_name = ?")
            params.append(camera)
        if favorite_only:
            conditions.append("f.detection_id IS NOT NULL")
        if audio_confirmed_only:
            conditions.append("d.audio_confirmed = 1")
            if public_audio_evidence:
                evidence_sql, evidence_params = await public_audio_evidence_sql(self.db)
                conditions.append(evidence_sql)
                params.extend(evidence_params)
        if frigate_event:
            conditions.append("d.frigate_event = ?")
            params.append(frigate_event)
        species_ids_clause, species_ids_params = species_ids_condition(species_ids, "d.species_id")
        if species_ids_clause:
            conditions.append(species_ids_clause)
            params.extend(species_ids_params)

        if multiple_species_only:
            from app.repositories.bird_observation_repository import BirdObservationRepository

            clause, values = await BirdObservationRepository(self.db).multiple_species_condition(
                start=start_date, end=end_date, camera=camera, hidden_only=hidden_only, include_hidden=include_hidden
            )
            conditions.append(clause)
            params.extend(values)
        if owner_confirmed_only:
            conditions.append(await owner_confirmed_sql(self.db, "d"))
        if conditions:
            query += " WHERE " + " AND ".join(conditions)

        # Apply sort order
        # The id breaks ties, so captures saved in the same instant keep one order across pages.
        if sort == "oldest":
            query += " ORDER BY d.detection_time ASC, d.id ASC"
        elif sort == "confidence":
            query += " ORDER BY d.score DESC, d.detection_time DESC, d.id DESC"
        elif sort == "newest_utc":
            query += f" ORDER BY {stored_utc_sql('d.detection_time')} DESC, d.id DESC"
        else:  # newest (default)
            query += " ORDER BY d.detection_time DESC, d.id DESC"

        query += " LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        async with self.db.execute(query, params) as cursor:
            rows = await cursor.fetchall()
            return [_row_to_detection(row) for row in rows]

    async def get_count(
        self,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        species: str | None = None,
        species_any: list[str] | None = None,
        taxa_id: int | None = None,
        camera: str | None = None,
        include_hidden: bool = False,
        hidden_only: bool = False,
        favorite_only: bool = False,
        exclude_favorites: bool = False,
        audio_confirmed_only: bool = False,
        public_audio_evidence: bool = False,
        exclude_species_floor: int = 0,
        multiple_species_only: bool = False,
        owner_confirmed_only: bool = False,
        species_ids: Collection[int] | None = None,
    ) -> int:
        """Get total count of detections, optionally filtered."""
        joins, conditions, params = await self.capture_filter_sql(
            start_date=start_date,
            end_date=end_date,
            species=species,
            species_any=species_any,
            taxa_id=taxa_id,
            camera=camera,
            include_hidden=include_hidden,
            hidden_only=hidden_only,
            favorite_only=favorite_only,
            exclude_favorites=exclude_favorites,
            audio_confirmed_only=audio_confirmed_only,
            public_audio_evidence=public_audio_evidence,
            exclude_species_floor=exclude_species_floor,
            multiple_species_only=multiple_species_only,
            owner_confirmed_only=owner_confirmed_only,
            species_ids=species_ids,
        )
        # The taxonomy join can match a detection more than once.
        counted = "COUNT(DISTINCT d.id)" if "tc_filter" in joins else "COUNT(*)"
        query = f"SELECT {counted} FROM detections d {joins}"
        if conditions:
            query += " WHERE " + " AND ".join(conditions)

        async with self.db.execute(query, params) as cursor:
            row = await cursor.fetchone()
            return row[0] if row else 0

    async def capture_filter_sql(
        self,
        *,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        species: str | None = None,
        species_any: list[str] | None = None,
        taxa_id: int | None = None,
        camera: str | None = None,
        include_hidden: bool = False,
        hidden_only: bool = False,
        favorite_only: bool = False,
        exclude_favorites: bool = False,
        audio_confirmed_only: bool = False,
        public_audio_evidence: bool = False,
        exclude_species_floor: int = 0,
        multiple_species_only: bool = False,
        owner_confirmed_only: bool = False,
        species_ids: Collection[int] | None = None,
    ) -> tuple[str, list[str], list]:
        """The joins and conditions on ``detections d`` that the capture count applies.

        Join parameters are never needed, so every parameter belongs to the conditions.
        """
        has_taxonomy_cache = await self._table_exists("taxonomy_cache")
        # The join is kept only for a `taxa_id` filter, which still reads the
        # cached taxon id for a detection that has none of its own. Species
        # filtering no longer needs it: the alias resolver supplies the names
        # the join used to reach, and the join cost a scan of the whole
        # taxonomy cache per detection row plus a DISTINCT over every column.
        needs_taxonomy_cache = bool(has_taxonomy_cache and taxa_id is not None)
        joins = "LEFT JOIN detection_favorites f ON f.detection_id = d.id"
        if needs_taxonomy_cache:
            joins += f"\n            LEFT JOIN taxonomy_cache tc_filter ON {cached_names_match_sql('tc_filter')}\n"
        params: list = []
        conditions = []

        # Hidden rows are excluded by default; the Explorer's Hidden facet
        # asks for them exclusively, which outranks merely including them.
        if hidden_only:
            conditions.append("d.is_hidden = 1")
        elif not include_hidden:
            conditions.append("(d.is_hidden = 0 OR d.is_hidden IS NULL)")
        if not hidden_only:
            conditions.append("COALESCE(d.held_for_review, 0) = 0")

        window_conditions, window_params = utc_window_conditions(
            "d.detection_time", start_date, end_date, end_inclusive=True
        )
        conditions += window_conditions
        params += window_params
        if species:
            species_condition, species_params = await self._build_canonical_species_condition(
                detection_alias="d",
                species_name=species,
                has_taxonomy_cache=False,
            )
            conditions.append(species_condition)
            params.extend(species_params)
        if species_any:
            any_clauses: list[str] = []
            any_params: list = []
            for species_name in species_any:
                clause, clause_params = await self._build_canonical_species_condition(
                    detection_alias="d",
                    species_name=species_name,
                    has_taxonomy_cache=False,
                )
                any_clauses.append(clause)
                any_params.extend(clause_params)
            if any_clauses:
                conditions.append("(" + " OR ".join(any_clauses) + ")")
                params.extend(any_params)
        if taxa_id is not None:
            taxa_condition, taxa_params = species_match_sql(
                taxon_match(taxa_id), "d", taxonomy_joined=needs_taxonomy_cache
            )
            conditions.append(taxa_condition)
            params.extend(taxa_params)
        if camera:
            conditions.append("d.camera_name = ?")
            params.append(camera)
        if favorite_only and exclude_favorites:
            conditions.append("1 = 0")
        elif favorite_only:
            conditions.append("f.detection_id IS NOT NULL")
        elif exclude_favorites:
            conditions.append("f.detection_id IS NULL")

        if audio_confirmed_only:
            conditions.append("d.audio_confirmed = 1")
            if public_audio_evidence:
                evidence_sql, evidence_params = await public_audio_evidence_sql(self.db)
                conditions.append(evidence_sql)
                params.extend(evidence_params)
        if exclude_species_floor > 0:
            conditions.append(f"d.id NOT IN ({self._species_floor_sql(exclude_species_floor)})")
        species_ids_clause, species_ids_params = species_ids_condition(species_ids, "d.species_id")
        if species_ids_clause:
            conditions.append(species_ids_clause)
            params.extend(species_ids_params)

        if multiple_species_only:
            from app.repositories.bird_observation_repository import BirdObservationRepository

            clause, values = await BirdObservationRepository(self.db).multiple_species_condition(
                start=start_date, end=end_date, camera=camera, hidden_only=hidden_only, include_hidden=include_hidden
            )
            conditions.append(clause)
            params.extend(values)
        if owner_confirmed_only:
            conditions.append(await owner_confirmed_sql(self.db, "d"))
        return joins, conditions, params

    async def get_unique_species(self) -> list[str]:
        """Get list of unique species names, sorted alphabetically."""
        async with self.db.execute(
            "SELECT DISTINCT display_name FROM detections "
            "WHERE COALESCE(held_for_review, 0) = 0 ORDER BY display_name ASC"
        ) as cursor:
            rows = await cursor.fetchall()
            return [row[0] for row in rows]

    async def get_unique_species_with_taxonomy(
        self,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        *,
        hidden: bool = False,
    ) -> list[tuple[str, str | None, str | None, int | None]]:
        """Get unique species, pre-grouped to avoid duplicates from display_name variants.

        Strategy:
        1. Join detections with taxonomy_cache to fill in missing taxa_id wherever
           scientific_name is known, so rows that share a scientific name but have
           inconsistent taxa_id storage are treated as the same species.
        2. Collect DISTINCT (display_name, scientific_name, common_name, taxa_id)
           combinations to keep the working set small before ranking.
        3. Use a window function to pick one canonical row per species group, ranked
           by: taxa_id present > scientific_name present > common_name present, then
           alphabetically by display_name for determinism.

        This means "Great tit", "Great tit (Parus major)", "Parus major (Great tit)"
        all collapse to a single row before Python taxonomy resolution runs, removing
        the source of duplicate entries in the Explorer species filter. ``hidden``
        lists the species of hidden records instead, for a view of only those.
        """
        start_filter, params = _history_bounds_sql(start_date, end_date, "d.detection_time")
        visibility = (
            "d.is_hidden = 1"
            if hidden
            else "(d.is_hidden = 0 OR d.is_hidden IS NULL) AND COALESCE(d.held_for_review, 0) = 0"
        )
        species_key = "COALESCE(CAST(taxa_id AS TEXT), LOWER(scientific_name), LOWER(display_name))"
        async with self.db.execute(
            f"""
            WITH species_rows AS (
                -- Enrich taxa_id from taxonomy_cache when the detection is missing it
                -- but has a known scientific_name we can join on. The stored id is
                -- kept separately: grouping may use the enriched id, but the value
                -- offered to the filter may not - the cache is rewritten whenever a
                -- lookup corrects an id, and a filter keyed on a cache-only id goes
                -- from counted to empty without any detection changing (#301).
                SELECT
                    d.display_name,
                    d.scientific_name,
                    d.common_name,
                    d.taxa_id AS stored_taxa_id,
                    COALESCE(d.taxa_id, tc.taxa_id) AS taxa_id
                FROM detections d
                LEFT JOIN taxonomy_cache tc
                    ON d.scientific_name IS NOT NULL
                    AND LOWER(tc.scientific_name) = LOWER(d.scientific_name)
                WHERE {visibility}
                  {start_filter}
            ),
            -- The id a filter can safely be keyed on: one some detection row
            -- actually stores, per species group.
            group_stored AS (
                SELECT {species_key} AS species_key, MAX(stored_taxa_id) AS stored_taxa_id
                FROM species_rows
                GROUP BY species_key
            ),
            species_distinct AS (
                SELECT DISTINCT display_name, scientific_name, common_name, taxa_id
                FROM species_rows
            ),
            ranked AS (
                SELECT
                    display_name,
                    scientific_name,
                    common_name,
                    taxa_id,
                    {species_key} AS species_key,
                    ROW_NUMBER() OVER (
                        -- Group all name variants for the same species together:
                        -- first by taxa_id (most canonical), then by scientific_name,
                        -- then by the raw display_name as a last resort.
                        PARTITION BY {species_key}
                        ORDER BY
                            (taxa_id IS NOT NULL) DESC,
                            (scientific_name IS NOT NULL) DESC,
                            (common_name IS NOT NULL) DESC,
                            display_name ASC
                    ) AS rn
                FROM species_distinct
            )
            SELECT
                ranked.display_name,
                ranked.scientific_name,
                ranked.common_name,
                group_stored.stored_taxa_id AS taxa_id
            FROM ranked
            LEFT JOIN group_stored ON group_stored.species_key = ranked.species_key
            WHERE ranked.rn = 1
            ORDER BY ranked.display_name ASC
            """,
            params,
        ) as cursor:
            return await cursor.fetchall()

    async def has_hidden_detections(self) -> bool:
        async with self.db.execute("SELECT 1 FROM detections WHERE is_hidden = 1 LIMIT 1") as cursor:
            return await cursor.fetchone() is not None

    async def get_unique_cameras(
        self, start_date: datetime | None = None, *, end_date: datetime | None = None, hidden: bool = False
    ) -> list[str]:
        """Get list of unique camera names, sorted alphabetically; of hidden records with ``hidden``."""
        start_filter, params = _history_bounds_sql(start_date, end_date, "detection_time")
        visibility = (
            "is_hidden = 1" if hidden else "(is_hidden = 0 OR is_hidden IS NULL) AND COALESCE(held_for_review, 0) = 0"
        )
        async with self.db.execute(
            f"""
            SELECT DISTINCT camera_name
            FROM detections
            WHERE {visibility}
              {start_filter}
            ORDER BY camera_name ASC
            """,
            params,
        ) as cursor:
            rows = await cursor.fetchall()
            return [row[0] for row in rows]

    async def get_all_frigate_event_ids(self) -> list[str]:
        """Get all Frigate event IDs."""
        async with self.db.execute(
            "SELECT frigate_event FROM detections WHERE frigate_event NOT LIKE 'manual\\_%' ESCAPE '\\'"
        ) as cursor:
            rows = await cursor.fetchall()
            return [row[0] for row in rows]

    _REJECTED_SPECIES_COLUMNS = """
        json_extract(classification_json, '$.category_name'),
        json_extract(classification_json, '$.scientific_name'),
        json_extract(classification_json, '$.common_name'),
        json_extract(classification_json, '$.display_name'),
        json_extract(classification_json, '$.taxa_id')
    """

    @staticmethod
    def _rejected_species(row: tuple) -> tuple[str, BlockedSpeciesEntry]:
        category, scientific, common, display, taxa_id = row
        return category, BlockedSpeciesEntry(
            scientific_name=scientific or category, common_name=common or display, taxa_id=taxa_id
        )

    async def latest_rejected_species(self, detection_id: int) -> tuple[str, BlockedSpeciesEntry] | None:
        async with self.db.execute(
            f"""SELECT {self._REJECTED_SPECIES_COLUMNS}
                FROM detection_species_rejections WHERE detection_id = ? ORDER BY id DESC LIMIT 1""",
            (detection_id,),
        ) as cursor:
            row = await cursor.fetchone()
        return self._rejected_species(row) if row is not None else None

    async def rejected_species_since(
        self, rejection_id: int, *, other_than: int
    ) -> list[tuple[str, BlockedSpeciesEntry]]:
        """The species other captures had rejected after the given rejection, for undoing a block (#1179)."""
        async with self.db.execute(
            f"""SELECT {self._REJECTED_SPECIES_COLUMNS}
                FROM detection_species_rejections WHERE id > ? AND detection_id != ? ORDER BY id""",
            (rejection_id, other_than),
        ) as cursor:
            rows = await cursor.fetchall()
        return [self._rejected_species(row) for row in rows if row[0]]

    async def reject_species(self, detection_id: int, *, video_result_blocked: bool) -> None:
        """Archive the primary reading and clear it inside the caller's write transaction."""
        await self.db.execute(
            """
            INSERT INTO detection_species_rejections (detection_id, rejected_at, classification_json)
            SELECT id, ?, json_object(
                'display_name', display_name, 'category_name', category_name,
                'scientific_name', scientific_name, 'common_name', common_name,
                'taxa_id', taxa_id, 'species_id', species_id, 'score', score, 'detection_index', detection_index,
                'model_artifact_id', model_artifact_id, 'model_output_index', model_output_index,
                'classification_model_id', classification_model_id,
                'classification_input', CASE WHEN json_valid(classification_input_json)
                    THEN json(classification_input_json) ELSE classification_input_json END,
                'audio_confirmed', audio_confirmed, 'audio_species', audio_species, 'audio_score', audio_score
            )
            FROM detections WHERE id = ?
            """,
            (serialize_storage_datetime(utc_naive_now()), detection_id),
        )
        sealed_day = await self._sealed_day_before(detection_id)
        await self.db.execute(
            """
            UPDATE detections
            SET display_name = ?, category_name = ?, score = 0, detection_index = 0,
                scientific_name = NULL, common_name = NULL, taxa_id = NULL, species_id = NULL,
                model_artifact_id = NULL, model_output_index = NULL, classification_model_id = NULL,
                classification_input_json = ?,
                audio_confirmed = 0, audio_species = NULL, audio_score = NULL,
                held_for_review = 0,
                video_result_blocked = CASE WHEN ? THEN 1 ELSE video_result_blocked END
            WHERE id = ?
            """,
            (
                UNKNOWN_BIRD_DISPLAY_LABEL,
                UNKNOWN_BIRD_DISPLAY_LABEL,
                _classification_input_json(ClassificationEvidence(source=OWNER_SPECIES_REJECTION)),
                video_result_blocked,
                detection_id,
            ),
        )
        await self._sealed_day_after(sealed_day)
        if await self._table_exists("classification_feedback"):
            from app.services.personalization_service import FEEDBACK_SOURCE_VIDEO_CONSENSUS

            await self.db.execute(
                """
                DELETE FROM classification_feedback
                WHERE source = ?
                  AND frigate_event = (SELECT frigate_event FROM detections WHERE id = ?)
                """,
                (FEEDBACK_SOURCE_VIDEO_CONSENSUS, detection_id),
            )

    async def read_decision_state(self, frigate_event: str) -> DecisionState | None:
        """The capture's decision fields and the rows a decision adds or replaces, for undo (#1179)."""
        columns = ", ".join(DECISION_COLUMNS)
        async with self.db.execute(
            f"SELECT id, {columns} FROM detections WHERE frigate_event = ?", (frigate_event,)
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return None
        detection_id = int(row[0])
        choice = None
        if await self._table_exists("detection_species_choices"):
            async with self.db.execute(
                """SELECT category_name, display_name, scientific_name, common_name
                   FROM detection_species_choices WHERE detection_id = ?""",
                (detection_id,),
            ) as cursor:
                choice_row = await cursor.fetchone()
            choice = tuple(choice_row) if choice_row is not None else None
        feedback_ids: frozenset[int] = frozenset()
        feedback_rows: tuple[tuple[object, ...], ...] = ()
        if await self._table_exists("classification_feedback"):
            async with self.db.execute(
                """SELECT id, created_at, frigate_event, camera_name, model_id,
                          predicted_label, corrected_label, predicted_score, source
                   FROM classification_feedback
                   WHERE frigate_event = ?
                   ORDER BY id ASC""",
                (frigate_event,),
            ) as cursor:
                rows = await cursor.fetchall()
                feedback_ids = frozenset(int(r[0]) for r in rows)
                feedback_rows = tuple(tuple(r) for r in rows)
        rejection_ids: frozenset[int] = frozenset()
        if await self._table_exists("detection_species_rejections"):
            async with self.db.execute(
                "SELECT id FROM detection_species_rejections WHERE detection_id = ?", (detection_id,)
            ) as cursor:
                rejection_ids = frozenset(int(r[0]) for r in await cursor.fetchall())
        return DecisionState(
            detection_id=detection_id,
            columns=dict(zip(DECISION_COLUMNS, row[1:])),
            species_choice=choice,
            feedback_ids=feedback_ids,
            rejection_ids=rejection_ids,
            feedback_rows=feedback_rows,
        )

    async def restore_decision_state(
        self,
        *,
        detection_id: int,
        columns: Mapping[str, object],
        species_choice: tuple[object, ...] | None,
        remove_feedback_ids: Collection[int],
        remove_rejection_ids: Collection[int],
        frigate_event: str | None = None,
        restore_feedback_rows: Collection[tuple[object, ...]] | None = None,
    ) -> None:
        """Write a capture's prior decision state back inside the caller's write transaction."""
        unknown = set(columns) - set(DECISION_COLUMNS)
        if unknown:
            raise ValueError(f"Not a decision column: {sorted(unknown)}")
        if columns:
            assignments = ", ".join(f"{column} = ?" for column in columns)
            sealed_day = await self._sealed_day_before(detection_id)
            await self.db.execute(
                f"UPDATE detections SET {assignments} WHERE id = ?", (*columns.values(), detection_id)
            )
            await self._sealed_day_after(sealed_day)
        if await self._table_exists("detection_species_choices"):
            await self.db.execute("DELETE FROM detection_species_choices WHERE detection_id = ?", (detection_id,))
            if species_choice is not None:
                await self.db.execute(
                    """INSERT INTO detection_species_choices
                       (detection_id, category_name, display_name, scientific_name, common_name)
                       VALUES (?, ?, ?, ?, ?)""",
                    (detection_id, *species_choice),
                )
        if restore_feedback_rows is not None and frigate_event and await self._table_exists("classification_feedback"):
            await self.db.execute("DELETE FROM classification_feedback WHERE frigate_event = ?", (frigate_event,))
            for feedback_row in restore_feedback_rows:
                row_id = feedback_row[0]
                async with self.db.execute(
                    "SELECT 1 FROM classification_feedback WHERE id = ? LIMIT 1",
                    (row_id,),
                ) as cursor:
                    id_taken = (await cursor.fetchone()) is not None
                if id_taken:
                    await self.db.execute(
                        """INSERT INTO classification_feedback (
                               created_at, frigate_event, camera_name, model_id,
                               predicted_label, corrected_label, predicted_score, source
                           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        feedback_row[1:],
                    )
                else:
                    await self.db.execute(
                        """INSERT INTO classification_feedback (
                               id, created_at, frigate_event, camera_name, model_id,
                               predicted_label, corrected_label, predicted_score, source
                           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        feedback_row,
                    )
        elif remove_feedback_ids:
            await self.db.executemany(
                "DELETE FROM classification_feedback WHERE id = ?", [(i,) for i in remove_feedback_ids]
            )
        if remove_rejection_ids:
            await self.db.executemany(
                "DELETE FROM detection_species_rejections WHERE id = ? AND detection_id = ?",
                [(i, detection_id) for i in remove_rejection_ids],
            )

    async def apply_manual_species_tag(
        self,
        *,
        frigate_event: str,
        display_name: str,
        category_name: str,
        scientific_name: str | None,
        common_name: str | None,
        taxa_id: int | None,
        audio_confirmed: bool,
        audio_species: str | None,
        audio_score: float | None,
        species_id: int | None = None,
        expected_category_name: str | None = None,
        classification_model_id: str | None = None,
    ) -> bool:
        """Persist the database fields owned by a manual species correction.

        `species_id` is the catalogue identity of the species being corrected
        to; None means the catalogue could not identify it, which is recorded
        honestly rather than left pointing at the previous species.

        When `classification_model_id` is provided (for example, the owner
        accepted a second-opinion model's suggestion), that model is recorded
        as the provenance for the saved species name while clearing any prior
        model's catalogue artifact/output index. When omitted, renaming clears
        the previous model's provenance (#1216).

        With `expected_category_name`, the correction applies only while the stored
        identification is still the one the owner was shown, checked in the same
        UPDATE so a change made elsewhere in the meantime is never overwritten.
        Returns whether the row was written.
        """
        normalized_model_id = str(classification_model_id or "").strip() or None
        sealed_day = await self._sealed_day_before(frigate_event)
        async with self.db.execute(
            """
            UPDATE detections
            SET display_name = ?, category_name = ?,
                scientific_name = ?, common_name = ?, taxa_id = ?,
                -- A corrected bird must not keep the identity of the species
                -- it used to be: that files it with the wrong bird wherever
                -- catalogue identity decides grouping. Cleared, the row falls
                -- back to its names until the identity backfill resolves it.
                species_id = CASE
                    WHEN LOWER(TRIM(?)) = LOWER(TRIM(category_name)) THEN species_id
                    ELSE ?
                END,
                -- A bird renamed by the owner must not attribute the new name to the old model (#1216).
                -- When the owner accepts a secondary model's suggestion (#1290), store that model id
                -- and clear any artifact/output index left over from the earlier model.
                model_artifact_id = CASE
                    WHEN ? IS NOT NULL THEN NULL
                    WHEN LOWER(TRIM(?)) = LOWER(TRIM(category_name)) THEN model_artifact_id
                    ELSE NULL
                END,
                model_output_index = CASE
                    WHEN ? IS NOT NULL THEN NULL
                    WHEN LOWER(TRIM(?)) = LOWER(TRIM(category_name)) THEN model_output_index
                    ELSE NULL
                END,
                classification_model_id = CASE
                    WHEN ? IS NOT NULL THEN ?
                    WHEN LOWER(TRIM(?)) = LOWER(TRIM(category_name)) THEN classification_model_id
                    ELSE NULL
                END,
                audio_confirmed = ?, audio_species = ?, audio_score = ?,
                manual_tagged = 1, classification_input_json = '{"source":"owner_species_choice"}'
            WHERE frigate_event = ?
              AND (? IS NULL OR LOWER(TRIM(category_name)) = LOWER(TRIM(?)))
            """,
            (
                display_name,
                category_name,
                scientific_name,
                common_name,
                taxa_id,
                category_name,
                species_id,
                normalized_model_id,
                category_name,
                normalized_model_id,
                category_name,
                normalized_model_id,
                normalized_model_id,
                category_name,
                int(audio_confirmed),
                audio_species,
                audio_score,
                frigate_event,
                expected_category_name,
                expected_category_name,
            ),
        ) as cursor:
            written = (cursor.rowcount or 0) > 0
        await self._sealed_day_after(sealed_day)
        if written:
            from app.services.personalization_service import FEEDBACK_SOURCE_VIDEO_CONSENSUS

            await self._record_owner_species_choice(frigate_event)
            await self.delete_classification_feedback_for_event(
                frigate_event,
                source=FEEDBACK_SOURCE_VIDEO_CONSENSUS,
            )
        return written

    async def confirm_manual_species_tag(
        self,
        *,
        frigate_event: str,
        expected_category_name: str | None = None,
        classification_model_id: str | None = None,
    ) -> bool:
        """Record a human confirmation without rewriting the stored species identity.

        With `expected_category_name`, only while the stored identification is still the one
        the owner was shown (see `apply_manual_species_tag`). Returns whether the row was written.
        """
        normalized_model_id = str(classification_model_id or "").strip() or None
        sealed_day = await self._sealed_day_before(frigate_event)
        async with self.db.execute(
            """UPDATE detections SET manual_tagged = 1,
               classification_input_json = '{"source":"owner_species_choice"}',
               model_artifact_id = CASE WHEN ? IS NOT NULL THEN NULL ELSE model_artifact_id END,
               model_output_index = CASE WHEN ? IS NOT NULL THEN NULL ELSE model_output_index END,
               classification_model_id = CASE WHEN ? IS NOT NULL THEN ? ELSE classification_model_id END
               WHERE frigate_event = ?
                 AND (? IS NULL OR LOWER(TRIM(category_name)) = LOWER(TRIM(?)))""",
            (
                normalized_model_id,
                normalized_model_id,
                normalized_model_id,
                normalized_model_id,
                frigate_event,
                expected_category_name,
                expected_category_name,
            ),
        ) as cursor:
            written = (cursor.rowcount or 0) > 0
        await self._sealed_day_after(sealed_day)
        if written:
            from app.services.personalization_service import FEEDBACK_SOURCE_VIDEO_CONSENSUS

            await self._record_owner_species_choice(frigate_event)
            await self.delete_classification_feedback_for_event(
                frigate_event,
                source=FEEDBACK_SOURCE_VIDEO_CONSENSUS,
            )
        return written

    def _species_floor_sql(self, minimum: int) -> str:
        """Ids of the newest `minimum` visible detections of each canonical species.

        Partitioned by the same key that decides whether two detections are the same bird,
        so a renamed or split taxon keeps one floor, not two. Hidden rows neither count
        towards the floor nor are held by it.
        """
        key = self._canonical_key_sql(detection_alias="fl", taxonomy_alias="tcf")
        join = self._taxonomy_join_sql(detection_alias="fl", taxonomy_alias="tcf")
        return f"""
            SELECT id FROM (
                SELECT fl.id AS id,
                       ROW_NUMBER() OVER (PARTITION BY {key} ORDER BY fl.detection_time DESC, fl.id DESC) AS rn
                FROM detections fl
                {join}
                WHERE (fl.is_hidden = 0 OR fl.is_hidden IS NULL)
                  AND COALESCE(fl.held_for_review, 0) = 0
            ) WHERE rn <= {int(minimum)}
        """

    async def get_species_floor_frigate_event_ids(self, minimum: int) -> set[str]:
        """The floor as event ids, for the media cache's file-based cleanup."""
        if minimum <= 0:
            return set()
        async with self.db.execute(
            f"SELECT d.frigate_event FROM detections d WHERE d.id IN ({self._species_floor_sql(minimum)})"
        ) as cursor:
            rows = await cursor.fetchall()
        return {row[0] for row in rows}

    async def get_held_frigate_event_ids(self) -> set[str]:
        """Captures held for review. Their photos stay until the owner has decided by them (#1389)."""
        async with self.db.execute("SELECT frigate_event FROM detections WHERE held_for_review = 1") as cursor:
            return {row[0] for row in await cursor.fetchall()}

    async def get_favorite_frigate_event_ids(self) -> set[str]:
        """Get Frigate event IDs that are marked as favorites."""
        async with self.db.execute(
            """
            SELECT d.frigate_event
            FROM detections d
            INNER JOIN detection_favorites f ON f.detection_id = d.id
            """
        ) as cursor:
            rows = await cursor.fetchall()
            return {row[0] for row in rows}

    async def get_owner_confirmed_frigate_event_ids(self) -> set[str]:
        """Get Frigate event IDs whose species was confirmed by an owner."""
        confirmed = await owner_confirmed_sql(self.db, "d")
        async with self.db.execute(f"SELECT d.frigate_event FROM detections d WHERE {confirmed}") as cursor:
            rows = await cursor.fetchall()
            return {row[0] for row in rows}

    # The scan re-checks what might have changed and skips what cannot have.
    # `manual_%` events are an owner's own records with no Frigate event behind
    # them: asking would 404 and mark their own observation missing. A row
    # already `missing` is skipped because Frigate does not un-retire an event,
    # so re-asking is a request that can only ever get the same answer — and on
    # a year of history against days of retention that is nearly every row.
    _STALE_FRIGATE_CANDIDATE_WHERE = """
        FROM detections
        WHERE frigate_event IS NOT NULL
          AND frigate_event NOT LIKE 'manual\\_%' ESCAPE '\\'
          AND COALESCE(frigate_status, 'present') NOT IN ('missing', 'not_retained')
          AND (frigate_last_checked_at IS NULL OR frigate_last_checked_at < ?)
    """

    async def get_stale_frigate_check_candidates(
        self,
        *,
        limit: int,
        checked_before: datetime,
    ) -> list[dict]:
        """Detections whose upstream state has not been confirmed recently.

        Ordered so a NULL `frigate_last_checked_at` — never looked at — comes
        before a row merely checked long ago, then oldest first, so a bounded
        run always advances the least certain rows.
        """
        async with self.db.execute(
            f"""
            SELECT frigate_event, camera_name
            {self._STALE_FRIGATE_CANDIDATE_WHERE}
            ORDER BY frigate_last_checked_at IS NOT NULL, frigate_last_checked_at ASC
            LIMIT ?
            """,
            (checked_before.isoformat(sep=" "), int(limit)),
        ) as cursor:
            rows = await cursor.fetchall()
        return [{"frigate_event": row[0], "camera_name": row[1]} for row in rows]

    async def count_stale_frigate_check_candidates(self, *, checked_before: datetime) -> int:
        """How many detections a scan still has to get to."""
        async with self.db.execute(
            f"SELECT COUNT(*) {self._STALE_FRIGATE_CANDIDATE_WHERE}",
            (checked_before.isoformat(sep=" "),),
        ) as cursor:
            row = await cursor.fetchone()
        return int(row[0]) if row and row[0] is not None else 0

    async def mark_frigate_missing(
        self,
        frigate_event: str,
        *,
        error: str,
        checked_at: datetime | None = None,
    ) -> bool:
        checked = checked_at or utc_naive_now()
        await self.db.execute(
            """
            UPDATE detections
            SET frigate_status = 'missing',
                frigate_missing_since = COALESCE(frigate_missing_since, ?),
                frigate_last_checked_at = ?,
                frigate_last_error = ?
            WHERE frigate_event = ?
            """,
            (checked, checked, error, frigate_event),
        )
        changed = await self._last_statement_changes()
        await self.db.commit()
        return changed > 0

    async def mark_frigate_not_retained(self, frigate_event: str) -> bool:
        """Record Frigate's explicit final state when it retained no event media."""
        checked = utc_naive_now()
        await self.db.execute(
            """
            UPDATE detections
            SET frigate_status = 'not_retained',
                frigate_missing_since = COALESCE(frigate_missing_since, ?),
                frigate_last_checked_at = ?,
                frigate_last_error = 'frigate_event_not_retained'
            WHERE frigate_event = ?
            """,
            (checked, checked, frigate_event),
        )
        changed = await self._last_statement_changes()
        await self.db.commit()
        return changed > 0

    async def record_frigate_check(self, frigate_event: str, *, checked_at: datetime | None = None) -> None:
        """Record that upstream was asked about this detection and confirmed it.

        Separate from `mark_frigate_present`, which only touches rows that are
        not already cleanly present: that restores state, this records that a
        check happened. Without it a healthy row is never stamped, so it stays
        permanently stale and every scan re-asks about the same detections while
        the real backlog never moves.
        """
        await self.db.execute(
            "UPDATE detections SET frigate_last_checked_at = ? WHERE frigate_event = ?",
            ((checked_at or utc_naive_now()).isoformat(sep=" "), frigate_event),
        )
        await self.db.commit()

    async def mark_frigate_present(
        self,
        frigate_event: str,
        *,
        checked_at: datetime | None = None,
    ) -> bool:
        checked = checked_at or utc_naive_now()
        await self.db.execute(
            """
            UPDATE detections
            SET frigate_status = 'present',
                frigate_missing_since = NULL,
                frigate_last_checked_at = ?,
                frigate_last_error = NULL
            WHERE frigate_event = ?
              AND (
                  COALESCE(frigate_status, 'present') != 'present'
                  OR frigate_missing_since IS NOT NULL
                  OR frigate_last_error IS NOT NULL
              )
            """,
            (checked, frigate_event),
        )
        changed = await self._last_statement_changes()
        await self.db.commit()
        return changed > 0

    async def get_taxonomy_names(self, name: str, language: str | None = None) -> dict:
        """Get scientific and common names for a species from cache.

        Supports lookup by scientific/common names and localized common names (when
        `taxonomy_translations` exists and `language` is provided).
        """
        result = {"scientific_name": None, "common_name": None, "taxa_id": None}
        normalized_lookup = _normalize_species_lookup_name(name)

        async with self.db.execute(
            """SELECT scientific_name, COALESCE(manual_common_name, common_name), taxa_id,
                      manual_common_name
               FROM taxonomy_cache
               WHERE (LOWER(scientific_name) = LOWER(?)
                      OR LOWER(common_name) = LOWER(?)
                      OR LOWER(manual_common_name) = LOWER(?))
                 -- A cached miss keeps the searched text where a scientific name goes; it names nothing.
                 AND COALESCE(is_not_found, 0) = 0""",
            (name, name, name),
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                result = {"scientific_name": row[0], "common_name": row[1], "taxa_id": row[2]}
                has_manual_override = bool(row[3])
            else:
                has_manual_override = False

        if (
            result["taxa_id"] is None
            and language
            and language != "en"
            and await self._table_exists("taxonomy_translations")
        ):
            async with self.db.execute(
                """SELECT tc.scientific_name, COALESCE(tc.manual_common_name, tc.common_name),
                          tc.taxa_id, tt.common_name, tc.manual_common_name
                   FROM taxonomy_translations tt
                   JOIN taxonomy_cache tc ON tc.taxa_id = tt.taxa_id
                   WHERE tt.language_code = ?
                     AND LOWER(tt.common_name) = LOWER(?)
                     AND COALESCE(tc.is_not_found, 0) = 0
                   LIMIT 1""",
                (language, name),
            ) as cursor:
                row = await cursor.fetchone()
                if row:
                    result = {
                        "scientific_name": row[0],
                        "common_name": row[1] if row[4] else (row[3] or row[1]),
                        "taxa_id": row[2],
                    }
                    return result

        # Accent-insensitive fallback for localized names (e.g. "comun" vs "común").
        # This scans rows only after indexed/case-insensitive lookups miss.
        if (
            result["taxa_id"] is None
            and normalized_lookup
            and language
            and language != "en"
            and await self._table_exists("taxonomy_translations")
        ):
            async with self.db.execute(
                """SELECT tc.scientific_name, COALESCE(tc.manual_common_name, tc.common_name),
                          tc.taxa_id, tt.common_name, tc.manual_common_name
                   FROM taxonomy_translations tt
                   JOIN taxonomy_cache tc ON tc.taxa_id = tt.taxa_id
                   WHERE tt.language_code = ?
                     AND COALESCE(tc.is_not_found, 0) = 0""",
                (language,),
            ) as cursor:
                rows = await cursor.fetchall()
            for row in rows:
                if _normalize_species_lookup_name(row[3]) == normalized_lookup:
                    result = {
                        "scientific_name": row[0],
                        "common_name": row[1] if row[4] else (row[3] or row[1]),
                        "taxa_id": row[2],
                    }
                    return result

        # Language-agnostic localized fallback for repair/maintenance paths that
        # do not know the source language of the stored display name.
        if result["taxa_id"] is None and normalized_lookup and await self._table_exists("taxonomy_translations"):
            async with self.db.execute(
                """SELECT tc.scientific_name, COALESCE(tc.manual_common_name, tc.common_name),
                          tc.taxa_id, tt.common_name, tc.manual_common_name
                   FROM taxonomy_translations tt
                   JOIN taxonomy_cache tc ON tc.taxa_id = tt.taxa_id
                   WHERE COALESCE(tc.is_not_found, 0) = 0"""
            ) as cursor:
                rows = await cursor.fetchall()
            for row in rows:
                if _normalize_species_lookup_name(row[3]) == normalized_lookup:
                    result = {
                        "scientific_name": row[0],
                        "common_name": row[1] if row[4] else (row[3] or row[1]),
                        "taxa_id": row[2],
                    }
                    return result

        if result["taxa_id"] is None and normalized_lookup:
            async with self.db.execute(
                """SELECT scientific_name, COALESCE(manual_common_name, common_name),
                          taxa_id, manual_common_name FROM taxonomy_cache
                   WHERE COALESCE(is_not_found, 0) = 0"""
            ) as cursor:
                rows = await cursor.fetchall()
            for row in rows:
                if (
                    _normalize_species_lookup_name(row[0]) == normalized_lookup
                    or _normalize_species_lookup_name(row[1]) == normalized_lookup
                ):
                    result = {"scientific_name": row[0], "common_name": row[1], "taxa_id": row[2]}
                    has_manual_override = bool(row[3])
                    break

        if (
            result["taxa_id"] is not None
            and not has_manual_override
            and language
            and language != "en"
            and await self._table_exists("taxonomy_translations")
        ):
            async with self.db.execute(
                """SELECT common_name FROM taxonomy_translations
                   WHERE taxa_id = ? AND language_code = ?
                   LIMIT 1""",
                (result["taxa_id"], language),
            ) as cursor:
                row = await cursor.fetchone()
                if row and row[0]:
                    result["common_name"] = row[0]

        return result

    async def apply_owner_common_name(
        self,
        scientific_name: str,
        *,
        owner_name: str | None,
        provider_name: str | None,
        previous_owner_name: str | None,
    ) -> None:
        """Carry a species' new name, or its own name back, into the captures stored under it.

        With no provider name, a capture's own common name is the only record of what it was called,
        so only captures stored under the owner's earlier name are touched. Every screen puts the
        owner's name first when it reads, so nothing on show depends on the rest being rewritten.
        """
        common_name = owner_name or provider_name
        if provider_name:
            await self.db.execute(
                "UPDATE detections SET common_name = ? WHERE LOWER(scientific_name) = LOWER(?)",
                (common_name, scientific_name),
            )
        elif previous_owner_name:
            await self.db.execute(
                "UPDATE detections SET common_name = ? WHERE LOWER(scientific_name) = LOWER(?) AND common_name = ?",
                (common_name, scientific_name, previous_owner_name),
            )
        if previous_owner_name:
            # Captures taken while the bird was renamed were stored under that name.
            await self.db.execute(
                """UPDATE detections SET display_name = COALESCE(?, scientific_name)
                   WHERE LOWER(scientific_name) = LOWER(?) AND display_name = ?""",
                (common_name, scientific_name, previous_owner_name),
            )

    async def resolve_species_aliases(self, species_name: str, language: str | None = None) -> dict:
        """Resolve a species identifier into taxonomy metadata and matching display labels.

        Returns a dict with:
        - scientific_name / common_name / taxa_id
        - display_labels: distinct `detections.display_name` values representing the species
        - match_names: names suitable for matching across display/scientific columns

        The result is cached briefly per process: the display-label lookup
        reads the detections table, and it used to run on every filtered
        request as a fixed overhead (#258). A new label variant appears in
        the alias set within the TTL, which the filter can tolerate.
        """
        cache_key = (str(species_name or "").strip().lower(), str(language or ""))
        cached = _SPECIES_ALIAS_CACHE.get(cache_key)
        if cached is not None and (time.monotonic() - cached[0]) < _SPECIES_ALIAS_CACHE_TTL_SECONDS:
            return _copy_alias_info(cached[1])
        alias_info = await self._resolve_species_aliases_uncached(species_name, language=language)
        _SPECIES_ALIAS_CACHE[cache_key] = (time.monotonic(), _copy_alias_info(alias_info))
        if len(_SPECIES_ALIAS_CACHE) > _SPECIES_ALIAS_CACHE_MAX_ENTRIES:
            oldest_key = min(_SPECIES_ALIAS_CACHE, key=lambda key: _SPECIES_ALIAS_CACHE[key][0])
            _SPECIES_ALIAS_CACHE.pop(oldest_key, None)
        return alias_info

    async def _resolve_species_aliases_uncached(self, species_name: str, language: str | None = None) -> dict:
        taxonomy = await self.get_taxonomy_names(species_name, language=language)
        taxa_id = taxonomy.get("taxa_id")
        scientific_name = taxonomy.get("scientific_name")
        common_name = taxonomy.get("common_name")

        match_names: list[str] = []
        for candidate in [species_name, scientific_name, common_name]:
            if not candidate:
                continue
            candidate = str(candidate).strip()
            if candidate and candidate not in match_names:
                match_names.append(candidate)

        # If we have a taxa_id and a non-English request, also include the English common name
        # so display-label queries can match historical rows when label style changes.
        if taxa_id is not None:
            async with self.db.execute(
                "SELECT scientific_name, common_name FROM taxonomy_cache"
                " WHERE taxa_id = ? AND COALESCE(is_not_found, 0) = 0 LIMIT 1",
                (taxa_id,),
            ) as cursor:
                row = await cursor.fetchone()
                if row:
                    for candidate in [row[0], row[1]]:
                        if candidate and candidate not in match_names:
                            match_names.append(candidate)
                    scientific_name = scientific_name or row[0]
                    # Preserve localized common_name if already resolved
                    if common_name is None:
                        common_name = row[1]

        display_labels: list[str] = []
        if taxa_id is not None:
            lowered_names = [n for n in match_names if n]
            if lowered_names:
                placeholders = ",".join(["?"] * len(lowered_names))
                async with self.db.execute(
                    f"""SELECT DISTINCT display_name
                        FROM detections
                        WHERE taxa_id = ?
                           OR LOWER(display_name) IN ({placeholders})
                           OR LOWER(scientific_name) IN ({placeholders})
                           OR LOWER(common_name) IN ({placeholders})
                        ORDER BY display_name ASC""",
                    (
                        taxa_id,
                        *[n.lower() for n in lowered_names],
                        *[n.lower() for n in lowered_names],
                        *[n.lower() for n in lowered_names],
                    ),
                ) as cursor:
                    display_labels = [row[0] for row in await cursor.fetchall() if row and row[0]]
        elif match_names:
            placeholders = ",".join(["?"] * len(match_names))
            lowered = [n.lower() for n in match_names]
            async with self.db.execute(
                f"""SELECT DISTINCT display_name
                    FROM detections
                    WHERE LOWER(display_name) IN ({placeholders})
                       OR LOWER(scientific_name) IN ({placeholders})
                       OR LOWER(common_name) IN ({placeholders})
                    ORDER BY display_name ASC""",
                (*lowered, *lowered, *lowered),
            ) as cursor:
                display_labels = [row[0] for row in await cursor.fetchall() if row and row[0]]

        if not display_labels and species_name:
            display_labels = [species_name]

        return {
            "scientific_name": scientific_name,
            "common_name": common_name,
            "taxa_id": taxa_id,
            "display_labels": display_labels,
            "match_names": match_names,
        }

    def _retention_eligible_sql(self, preserve_favorites: bool, species_floor: int) -> str:
        """The rows an age cleanup removes: older than the cutoff (the one bound parameter),
        hidden or not, less favourites when kept, the per-species floor and captures held for
        review, which wait for the owner however old they are (#1389).

        The delete and its read-only preview share this, so the count a user is shown before
        saving a shorter retention is the count the cleanup deletes.
        """
        query = """
            SELECT d.id
            FROM detections d
            LEFT JOIN detection_favorites f ON f.detection_id = d.id
            WHERE d.detection_time < ? AND COALESCE(d.held_for_review, 0) = 0
        """
        if preserve_favorites:
            query += " AND f.detection_id IS NULL"
        if species_floor > 0:
            query += f" AND d.id NOT IN ({self._species_floor_sql(species_floor)})"
        return query

    async def count_older_than(
        self,
        cutoff_date: datetime,
        preserve_favorites: bool = False,
        species_floor: int = 0,
    ) -> int:
        """How many detections ``delete_older_than`` would remove with the same arguments. Read-only."""
        query = f"SELECT COUNT(*) FROM ({self._retention_eligible_sql(preserve_favorites, species_floor)})"
        async with self.db.execute(query, (cutoff_date.isoformat(sep=" "),)) as cursor:
            row = await cursor.fetchone()
            return int(row[0]) if row else 0

    async def delete_older_than(
        self,
        cutoff_date: datetime,
        chunk_size: int = 1000,
        preserve_favorites: bool = False,
        species_floor: int = 0,
    ) -> int:
        """Delete detections older than the cutoff date in chunks to avoid locking.

        `species_floor` keeps the newest N of each species regardless of age (#178).
        """
        total_deleted = 0
        cutoff_str = cutoff_date.isoformat(sep=" ")
        from app.repositories.capture_diagnostics_repository import CaptureDiagnosticsRepository

        trace_repo = CaptureDiagnosticsRepository(self.db)
        eligible_sql = self._retention_eligible_sql(preserve_favorites, species_floor)
        # One statement chooses and deletes, so a capture the owner favourites meanwhile is kept.
        delete_chunk_query = f"""
            DELETE FROM detections
            WHERE id IN (
                {eligible_sql}
                LIMIT ?
            )
            RETURNING frigate_event
        """

        while True:
            async with self.db.execute(delete_chunk_query, (cutoff_str, chunk_size)) as cursor:
                rows = await cursor.fetchall()
            if not rows:
                break
            event_ids = [str(row[0]) for row in rows if row[0]]
            if event_ids:
                from app.services.personalization_service import FEEDBACK_SOURCE_VIDEO_CONSENSUS

                await trace_repo.delete_for_captures("bird", event_ids, commit=False)
                await self.delete_classification_feedback_for_events(
                    event_ids,
                    source=FEEDBACK_SOURCE_VIDEO_CONSENSUS,
                    commit=False,
                )
            await self.db.commit()
            total_deleted += len(rows)
            # Brief sleep to yield the event loop and allow other queries
            await asyncio.sleep(0.01)

        return total_deleted

    async def delete_audio_detections_older_than(
        self,
        cutoff_date: datetime,
        chunk_size: int = 1000,
    ) -> int:
        """Delete BirdNET-Go audio detections older than the cutoff date in chunks.

        Hidden rows remain as replay tombstones. Visible rows are purged by age. Chunked to
        mirror ``delete_older_than`` and avoid long write locks.
        """
        total_deleted = 0
        cutoff_str = serialize_storage_datetime(cutoff_date)

        while True:
            query = """
                DELETE FROM audio_detections
                WHERE id IN (
                    SELECT id
                    FROM audio_detections
                    WHERE timestamp < ? AND is_hidden = 0
                    LIMIT ?
                )
            """
            async with self.db.execute(query, (cutoff_str, chunk_size)) as cursor:
                if cursor.rowcount == 0:
                    break
                total_deleted += cursor.rowcount
                await self.db.commit()
                # Brief sleep to yield the event loop and allow other queries
                await asyncio.sleep(0.01)

        return total_deleted

    async def count_all(self) -> int:
        """Every detection row `delete_all` would remove: hidden rows included, no filter at all."""
        async with self.db.execute("SELECT COUNT(*) FROM detections") as cursor:
            row = await cursor.fetchone()
        return int(row[0]) if row and row[0] is not None else 0

    async def _count_all_in_transaction(self) -> int:
        """The reset's count, read while the caller holds the write lock."""
        async with self.db.execute("SELECT COUNT(*) FROM detections") as cursor:
            row = await cursor.fetchone()
        return int(row[0]) if row and row[0] is not None else 0

    async def delete_all_if_count_is(self, expected_count: int | None) -> tuple[int | None, int]:
        """Delete ALL detections, but only if there are exactly `expected_count` of them.

        Returns `(deleted, counted)`; `deleted` is None when the count did not match and nothing
        was removed. `expected_count=None` deletes whatever is there.

        The count and the delete are one transaction that takes SQLite's write lock before
        counting. Pausing ingest does not stop a handler that is already running, so without
        the lock a detection written between the two statements was deleted on a number nobody
        had confirmed. Under it, that write either lands first and is counted, or waits.
        """
        await self.db.execute("BEGIN IMMEDIATE")
        try:
            counted = await self._count_all_in_transaction()
            if expected_count is not None and counted != expected_count:
                await self.db.rollback()
                return None, counted
            cursor = await self.db.execute("DELETE FROM detections")
            deleted = cursor.rowcount
            await cursor.close()
            # The daily totals are history too: deleting all of it leaves no count behind.
            await self.db.execute("DELETE FROM species_daily_totals")
            await self.db.execute("DELETE FROM daily_totals_days")
            await self.db.execute("DELETE FROM lost_captures")
            from app.repositories.capture_diagnostics_repository import CaptureDiagnosticsRepository

            await CaptureDiagnosticsRepository(self.db).delete_all_for_kind("bird", commit=False)
            if await self._table_exists("classification_feedback"):
                from app.services.personalization_service import FEEDBACK_SOURCE_VIDEO_CONSENSUS

                await self.db.execute(
                    "DELETE FROM classification_feedback WHERE source = ?",
                    (FEEDBACK_SOURCE_VIDEO_CONSENSUS,),
                )
            await self.db.commit()
            return deleted, counted
        except BaseException:
            await self.db.rollback()
            raise

    async def get_unknown_detections(
        self, *, limit: int | None = None, captured_after: datetime | None = None
    ) -> list[Detection]:
        """Get unresolved detections labeled as 'Unknown Bird', newest first."""
        join_sql, species_condition, params = await self._canonical_species_query_parts(
            detection_alias="d",
            species_name="Unknown Bird",
        )
        query_params = list(params)
        age_filter = ""
        if captured_after is not None:
            age_filter = f"AND {stored_utc_sql('d.detection_time')} >= ?"
            query_params.append(serialize_storage_datetime(captured_after))
        query = f"""
            SELECT {DETECTION_SELECT_COLUMNS}
            FROM detections d
            LEFT JOIN detection_favorites f ON f.detection_id = d.id
            {join_sql}
            WHERE {species_condition}
              AND COALESCE(d.video_classification_status, '') NOT IN ('pending', 'processing')
              AND COALESCE(d.video_classification_error, '') NOT IN ('clip_not_retained', 'frigate_retention_expired')
            {age_filter}
            ORDER BY d.detection_time DESC, d.id DESC
        """
        if limit is not None:
            query += " LIMIT ?"
            query_params.append(max(1, int(limit)))
        async with self.db.execute(query, query_params) as cursor:
            rows = await cursor.fetchall()
            return [_row_to_detection(row) for row in rows]

    async def get_oldest_detection_date(self) -> datetime | None:
        """Get the date of the oldest detection."""
        async with self.db.execute("SELECT MIN(detection_time) FROM detections") as cursor:
            row = await cursor.fetchone()
            if row and row[0]:
                return _parse_datetime(row[0])
            return None

    async def get_detection_time_bounds(
        self, *, start_date: datetime | None = None, end_date: datetime | None = None
    ) -> tuple[datetime | None, datetime | None]:
        """Return the first and last visible capture instants as naive UTC."""
        bounds_sql, bounds_params = _history_bounds_sql(start_date, end_date, "detection_time")
        instant = stored_utc_sql("detection_time")
        async with self.db.execute(
            f"SELECT MIN({instant}), MAX({instant}) FROM detections WHERE (is_hidden = 0 OR is_hidden IS NULL) AND COALESCE(held_for_review, 0) = 0{bounds_sql}",
            bounds_params,
        ) as cursor:
            row = await cursor.fetchone()
            if not row:
                return (None, None)
            return (_parse_datetime(row[0]) if row[0] else None, _parse_datetime(row[1]) if row[1] else None)

    async def get_feeder_species_history(
        self, *, start_date: datetime | None = None, end_date: datetime | None = None
    ) -> list[dict]:
        """Every species the feeder has seen: when first and last, how often, and whether a person confirmed it."""
        canonical_key = self._canonical_key_sql(taxonomy_alias=None)
        bounds_sql, bounds_params = _history_bounds_sql(start_date, end_date, "d.detection_time")
        confirmed_sql = await owner_confirmed_sql(self.db, "d")
        zone = instance_timezone()

        def _local_day_iso(raw: object) -> str | None:
            if not raw:
                return None
            day = local_date(utc_naive_datetime(_parse_datetime(raw)), zone=zone)
            return day.isoformat() if day is not None else None

        await self.db.create_function("yawamf_local_day", 1, _local_day_iso)
        query = f"""
            WITH keyed AS (
                SELECT d.id, d.detection_time, d.display_name, d.common_name, d.scientific_name, d.taxa_id,
                       CASE WHEN {confirmed_sql} THEN 1 ELSE 0 END AS is_confirmed,
                       {canonical_key} AS species_key
                FROM detections d
                WHERE (d.is_hidden = 0 OR d.is_hidden IS NULL) AND COALESCE(d.held_for_review, 0) = 0 AND d.display_name IS NOT NULL{bounds_sql}
            ),
            latest AS (
                SELECT species_key, display_name, common_name, scientific_name, taxa_id,
                       ROW_NUMBER() OVER (PARTITION BY species_key ORDER BY detection_time DESC, id DESC) AS row_num
                FROM keyed
            )
            SELECT keyed.species_key, MIN(keyed.detection_time), MAX(keyed.detection_time), COUNT(*),
                   MAX(keyed.is_confirmed),
                   COUNT(DISTINCT yawamf_local_day(keyed.detection_time)),
                   latest.display_name, latest.common_name, latest.scientific_name, latest.taxa_id
            FROM keyed
            JOIN latest ON latest.species_key = keyed.species_key AND latest.row_num = 1
            GROUP BY keyed.species_key
        """
        async with self.db.execute(query, bounds_params) as cursor:
            rows = await cursor.fetchall()
        return [
            {
                "species": row[6],
                "common_name": row[7],
                "scientific_name": row[8],
                "taxa_id": row[9],
                "first_seen": _parse_datetime(row[1]),
                "last_seen": _parse_datetime(row[2]),
                "detections": int(row[3]),
                "confirmed": bool(row[4]),
                "days_seen": int(row[5]),
            }
            for row in rows
            if row[1] and row[2]
        ]

    async def get_daily_visit_counts(
        self,
        *,
        utc_offset_minutes: int = 0,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> dict[str, int]:
        """Visits per local calendar day, by the leaderboard's visit rule.

        The offset is the viewer's, so a day is the viewer's day; it is a fixed shift, so a
        daylight-saving change moves the boundary by an hour on the days either side of it.
        """
        from app.repositories.visit_repository import VisitRepository

        cte, params = await VisitRepository(self.db).grouping_cte(start=start_date, end=end_date)
        offset = f"{int(utc_offset_minutes):+d} minutes"
        async with self.db.execute(
            f"WITH {cte} SELECT date(detection_time, ?) AS day, COUNT(DISTINCT visit_id) "
            "FROM visit_members WHERE visit_position = 1 GROUP BY day",
            [*params, offset],
        ) as cursor:
            rows = await cursor.fetchall()
        return {str(row[0]): int(row[1]) for row in rows if row[0]}

    async def get_timebucket_counts_hourly(
        self, start: datetime, end: datetime, *, align_minutes: int = 0
    ) -> dict[str, int]:
        """Counts grouped by UTC hour bucket within [start, end), each starting ``align_minutes`` past the hour."""
        window_sql, window_params = _window_sql("detection_time", start, end)
        stamp = stored_second_sql("detection_time")
        query = f"""
            SELECT {utc_hour_bucket_sql(stamp, align_minutes)} as bucket, COUNT(*) as c
            FROM detections
            WHERE {window_sql}
              AND (is_hidden = 0 OR is_hidden IS NULL)
              AND COALESCE(held_for_review, 0) = 0
            GROUP BY bucket
            ORDER BY bucket ASC
        """
        async with self.db.execute(query, window_params) as cursor:
            rows = await cursor.fetchall()
        return {row[0]: int(row[1] or 0) for row in rows if row and row[0]}

    async def get_timebucket_counts_halfday(self, start: datetime, end: datetime) -> dict[str, int]:
        """Counts grouped by half-day (AM/PM) within [start, end).

        Bucket key is an ISO timestamp string for the bucket start in UTC:
        - YYYY-MM-DDT00:00:00Z for AM
        - YYYY-MM-DDT12:00:00Z for PM
        """
        window_sql, window_params = _window_sql("detection_time", start, end)
        stamp = stored_second_sql("detection_time")
        query = f"""
            SELECT
                date({stamp}) as d,
                CASE WHEN CAST(strftime('%H', {stamp}) AS integer) < 12 THEN 0 ELSE 12 END as hour_start,
                COUNT(*) as c
            FROM detections
            WHERE {window_sql}
              AND (is_hidden = 0 OR is_hidden IS NULL)
              AND COALESCE(held_for_review, 0) = 0
            GROUP BY d, hour_start
            ORDER BY d ASC, hour_start ASC
        """
        async with self.db.execute(query, window_params) as cursor:
            rows = await cursor.fetchall()
        out: dict[str, int] = {}
        for d, hour_start, c in rows:
            if not d:
                continue
            hh = "00" if int(hour_start or 0) == 0 else "12"
            key = f"{d}T{hh}:00:00Z"
            out[key] = int(c or 0)
        return out

    async def get_timebucket_counts_daily(self, start: datetime, end: datetime) -> dict[str, int]:
        """Counts grouped by day within [start, end). Key is YYYY-MM-DD."""
        window_sql, window_params = _window_sql("detection_time", start, end)
        stamp = stored_second_sql("detection_time")
        query = f"""
            SELECT date({stamp}) as d, COUNT(*) as c
            FROM detections
            WHERE {window_sql}
              AND (is_hidden = 0 OR is_hidden IS NULL)
              AND COALESCE(held_for_review, 0) = 0
            GROUP BY d
            ORDER BY d ASC
        """
        async with self.db.execute(query, window_params) as cursor:
            rows = await cursor.fetchall()
        return {row[0]: int(row[1] or 0) for row in rows if row and row[0]}

    async def get_timebucket_counts_monthly(self, start: datetime, end: datetime) -> dict[str, int]:
        """Counts grouped by month within [start, end). Key is YYYY-MM-01."""
        window_sql, window_params = _window_sql("detection_time", start, end)
        stamp = stored_second_sql("detection_time")
        query = f"""
            SELECT strftime('%Y-%m-01', {stamp}) as m, COUNT(*) as c
            FROM detections
            WHERE {window_sql}
              AND (is_hidden = 0 OR is_hidden IS NULL)
              AND COALESCE(held_for_review, 0) = 0
            GROUP BY m
            ORDER BY m ASC
        """
        async with self.db.execute(query, window_params) as cursor:
            rows = await cursor.fetchall()
        return {row[0]: int(row[1] or 0) for row in rows if row and row[0]}

    async def get_timebucket_metrics(
        self, start: datetime, end: datetime, bucket: str, *, align_minutes: int = 0
    ) -> dict[str, dict]:
        """Bucketed aggregate metrics for timeline charts.

        Returns per-bucket totals:
        - count
        - unique_species
        - avg_confidence
        """
        window_sql, window_params = _window_sql("d.detection_time", start, end)
        stamp = stored_second_sql("d.detection_time")
        if bucket == "hour":
            query = f"""
                SELECT
                    {utc_hour_bucket_sql(stamp, align_minutes)} as bucket,
                    COUNT(*) as c,
                    COUNT(DISTINCT COALESCE(
                        CAST(d.taxa_id AS TEXT),
                        LOWER(d.scientific_name),
                        (
                            SELECT LOWER(tc.scientific_name)
                            FROM taxonomy_cache tc
                            WHERE LOWER(d.display_name) = LOWER(tc.scientific_name)
                               OR LOWER(d.display_name) = LOWER(tc.common_name)
                            LIMIT 1
                        ),
                        LOWER(d.display_name)
                    )) as unique_species,
                    AVG(d.score) as avg_confidence
                FROM detections d
                WHERE {window_sql}
                  AND (d.is_hidden = 0 OR d.is_hidden IS NULL)
                  AND COALESCE(d.held_for_review, 0) = 0
                GROUP BY bucket
                ORDER BY bucket ASC
            """
            params = window_params
        elif bucket == "halfday":
            query = f"""
                SELECT
                    date({stamp}) as d,
                    CASE WHEN CAST(strftime('%H', {stamp}) AS integer) < 12 THEN 0 ELSE 12 END as hour_start,
                    COUNT(*) as c,
                    COUNT(DISTINCT COALESCE(
                        CAST(d.taxa_id AS TEXT),
                        LOWER(d.scientific_name),
                        (
                            SELECT LOWER(tc.scientific_name)
                            FROM taxonomy_cache tc
                            WHERE LOWER(d.display_name) = LOWER(tc.scientific_name)
                               OR LOWER(d.display_name) = LOWER(tc.common_name)
                            LIMIT 1
                        ),
                        LOWER(d.display_name)
                    )) as unique_species,
                    AVG(d.score) as avg_confidence
                FROM detections d
                WHERE {window_sql}
                  AND (d.is_hidden = 0 OR d.is_hidden IS NULL)
                  AND COALESCE(d.held_for_review, 0) = 0
                GROUP BY d, hour_start
                ORDER BY d ASC, hour_start ASC
            """
            params = window_params
        elif bucket == "day":
            query = f"""
                SELECT
                    date({stamp}) as d,
                    COUNT(*) as c,
                    COUNT(DISTINCT COALESCE(
                        CAST(d.taxa_id AS TEXT),
                        LOWER(d.scientific_name),
                        (
                            SELECT LOWER(tc.scientific_name)
                            FROM taxonomy_cache tc
                            WHERE LOWER(d.display_name) = LOWER(tc.scientific_name)
                               OR LOWER(d.display_name) = LOWER(tc.common_name)
                            LIMIT 1
                        ),
                        LOWER(d.display_name)
                    )) as unique_species,
                    AVG(d.score) as avg_confidence
                FROM detections d
                WHERE {window_sql}
                  AND (d.is_hidden = 0 OR d.is_hidden IS NULL)
                  AND COALESCE(d.held_for_review, 0) = 0
                GROUP BY d
                ORDER BY d ASC
            """
            params = window_params
        else:
            query = f"""
                SELECT
                    strftime('%Y-%m-01', {stamp}) as m,
                    COUNT(*) as c,
                    COUNT(DISTINCT COALESCE(
                        CAST(d.taxa_id AS TEXT),
                        LOWER(d.scientific_name),
                        (
                            SELECT LOWER(tc.scientific_name)
                            FROM taxonomy_cache tc
                            WHERE LOWER(d.display_name) = LOWER(tc.scientific_name)
                               OR LOWER(d.display_name) = LOWER(tc.common_name)
                            LIMIT 1
                        ),
                        LOWER(d.display_name)
                    )) as unique_species,
                    AVG(d.score) as avg_confidence
                FROM detections d
                WHERE {window_sql}
                  AND (d.is_hidden = 0 OR d.is_hidden IS NULL)
                  AND COALESCE(d.held_for_review, 0) = 0
                GROUP BY m
                ORDER BY m ASC
            """
            params = window_params

        async with self.db.execute(query, params) as cursor:
            rows = await cursor.fetchall()

        out: dict[str, dict] = {}
        for row in rows:
            if bucket == "halfday":
                d = row[0]
                hour_start = int(row[1] or 0)
                if not d:
                    continue
                hh = "00" if hour_start == 0 else "12"
                key = f"{d}T{hh}:00:00Z"
                c = row[2]
                unique_species = row[3]
                avg_confidence = row[4]
            elif bucket == "day":
                d = row[0]
                if not d:
                    continue
                key = f"{d}T00:00:00Z"
                c = row[1]
                unique_species = row[2]
                avg_confidence = row[3]
            elif bucket == "month":
                m = row[0]
                if not m:
                    continue
                key = f"{m}T00:00:00Z"
                c = row[1]
                unique_species = row[2]
                avg_confidence = row[3]
            else:
                key = row[0]
                if not key:
                    continue
                c = row[1]
                unique_species = row[2]
                avg_confidence = row[3]

            out[key] = {
                "count": int(c or 0),
                "unique_species": int(unique_species or 0),
                "avg_confidence": float(avg_confidence) if avg_confidence is not None else None,
            }
        return out

    async def get_timebucket_species_counts(
        self,
        start: datetime,
        end: datetime,
        bucket: str,
        species_map: dict[str, list[str]],
    ) -> dict[str, dict[str, int]]:
        """Counts by timeline bucket for selected species labels.

        species_map maps output species names to one or more display_name labels.
        """
        if not species_map:
            return {}

        selected_labels: set[str] = set()
        reverse_map: dict[str, list[str]] = {}
        for output_species, labels in species_map.items():
            for label in labels:
                selected_labels.add(label)
                reverse_map.setdefault(label, []).append(output_species)
        if not selected_labels:
            return {}

        placeholders = ",".join(["?"] * len(selected_labels))
        labels_params = tuple(selected_labels)

        window_sql, window_params = _window_sql("detection_time", start, end)
        stamp = stored_second_sql("detection_time")
        if bucket == "hour":
            query = f"""
                SELECT
                    strftime('%Y-%m-%dT%H:00:00Z', {stamp}) as bucket_key,
                    display_name,
                    scientific_name,
                    COUNT(*) as c
                FROM detections
                WHERE {window_sql}
                  AND (is_hidden = 0 OR is_hidden IS NULL)
                  AND COALESCE(held_for_review, 0) = 0
                  AND (display_name IN ({placeholders}) OR scientific_name IN ({placeholders}))
                GROUP BY bucket_key, display_name, scientific_name
                ORDER BY bucket_key ASC
            """
            params = (*window_params, *labels_params, *labels_params)
        elif bucket == "halfday":
            query = f"""
                SELECT
                    date({stamp}) as d,
                    CASE WHEN CAST(strftime('%H', {stamp}) AS integer) < 12 THEN 0 ELSE 12 END as hour_start,
                    display_name,
                    scientific_name,
                    COUNT(*) as c
                FROM detections
                WHERE {window_sql}
                  AND (is_hidden = 0 OR is_hidden IS NULL)
                  AND COALESCE(held_for_review, 0) = 0
                  AND (display_name IN ({placeholders}) OR scientific_name IN ({placeholders}))
                GROUP BY d, hour_start, display_name, scientific_name
                ORDER BY d ASC, hour_start ASC
            """
            params = (*window_params, *labels_params, *labels_params)
        elif bucket == "day":
            query = f"""
                SELECT
                    date({stamp}) as d,
                    display_name,
                    scientific_name,
                    COUNT(*) as c
                FROM detections
                WHERE {window_sql}
                  AND (is_hidden = 0 OR is_hidden IS NULL)
                  AND COALESCE(held_for_review, 0) = 0
                  AND (display_name IN ({placeholders}) OR scientific_name IN ({placeholders}))
                GROUP BY d, display_name, scientific_name
                ORDER BY d ASC
            """
            params = (*window_params, *labels_params, *labels_params)
        else:
            query = f"""
                SELECT
                    strftime('%Y-%m-01', {stamp}) as m,
                    display_name,
                    scientific_name,
                    COUNT(*) as c
                FROM detections
                WHERE {window_sql}
                  AND (is_hidden = 0 OR is_hidden IS NULL)
                  AND COALESCE(held_for_review, 0) = 0
                  AND (display_name IN ({placeholders}) OR scientific_name IN ({placeholders}))
                GROUP BY m, display_name, scientific_name
                ORDER BY m ASC
            """
            params = (*window_params, *labels_params, *labels_params)

        async with self.db.execute(query, params) as cursor:
            rows = await cursor.fetchall()

        out: dict[str, dict[str, int]] = {}
        for row in rows:
            if bucket == "halfday":
                d = row[0]
                hour_start = int(row[1] or 0)
                label = row[2]
                sci_name = row[3]
                count = int(row[4] or 0)
                if not d:
                    continue
                hh = "00" if hour_start == 0 else "12"
                bucket_key = f"{d}T{hh}:00:00Z"
            elif bucket == "day":
                d = row[0]
                label = row[1]
                sci_name = row[2]
                count = int(row[3] or 0)
                if not d:
                    continue
                bucket_key = f"{d}T00:00:00Z"
            elif bucket == "month":
                m = row[0]
                label = row[1]
                sci_name = row[2]
                count = int(row[3] or 0)
                if not m:
                    continue
                bucket_key = f"{m}T00:00:00Z"
            else:
                bucket_key = row[0]
                label = row[1]
                sci_name = row[2]
                count = int(row[3] or 0)
                if not bucket_key:
                    continue

            # We need to find which "output species" this row belongs to.
            # It could match by display_name OR by scientific_name.
            target_species_set: set[str] = set()
            if label and label in reverse_map:
                target_species_set.update(reverse_map[label])
            if sci_name and sci_name in reverse_map:
                target_species_set.update(reverse_map[sci_name])

            for output_species in target_species_set:
                out.setdefault(bucket_key, {})
                out[bucket_key][output_species] = out[bucket_key].get(output_species, 0) + count
        return out

    async def get_timebucket_species_counts_for_names(
        self,
        start: datetime,
        end: datetime,
        bucket: str,
        species_names: list[str],
        *,
        language: str | None = None,
        align_minutes: int = 0,
    ) -> dict[str, dict[str, int]]:
        """Counts by timeline bucket for canonical species selections.

        Uses the same canonical/unknown matching rules as the main species queries,
        so selections like "Unknown Bird" also include hidden noncanonical labels.
        """
        if not species_names:
            return {}

        out: dict[str, dict[str, int]] = {}

        for species_name in species_names:
            name = str(species_name or "").strip()
            if not name:
                continue

            join_sql, species_condition, species_params = await self._canonical_species_query_parts(
                detection_alias="d",
                species_name=name,
            )

            window_sql, window_params = _window_sql("d.detection_time", start, end)
            stamp = stored_second_sql("d.detection_time")
            if bucket == "hour":
                query = f"""
                    SELECT
                        {utc_hour_bucket_sql(stamp, align_minutes)} as bucket_key,
                        COUNT(*) as c
                    FROM detections d
                    {join_sql}
                    WHERE {window_sql}
                      AND (d.is_hidden = 0 OR d.is_hidden IS NULL)
                      AND COALESCE(d.held_for_review, 0) = 0
                      AND {species_condition}
                    GROUP BY bucket_key
                    ORDER BY bucket_key ASC
                """
            elif bucket == "halfday":
                query = f"""
                    SELECT
                        date({stamp}) as d,
                        CASE WHEN CAST(strftime('%H', {stamp}) AS integer) < 12 THEN 0 ELSE 12 END as hour_start,
                        COUNT(*) as c
                    FROM detections d
                    {join_sql}
                    WHERE {window_sql}
                      AND (d.is_hidden = 0 OR d.is_hidden IS NULL)
                      AND COALESCE(d.held_for_review, 0) = 0
                      AND {species_condition}
                    GROUP BY d, hour_start
                    ORDER BY d ASC, hour_start ASC
                """
            elif bucket == "day":
                query = f"""
                    SELECT
                        date({stamp}) as d,
                        COUNT(*) as c
                    FROM detections d
                    {join_sql}
                    WHERE {window_sql}
                      AND (d.is_hidden = 0 OR d.is_hidden IS NULL)
                      AND COALESCE(d.held_for_review, 0) = 0
                      AND {species_condition}
                    GROUP BY d
                    ORDER BY d ASC
                """
            else:
                query = f"""
                    SELECT
                        strftime('%Y-%m-01', {stamp}) as m,
                        COUNT(*) as c
                    FROM detections d
                    {join_sql}
                    WHERE {window_sql}
                      AND (d.is_hidden = 0 OR d.is_hidden IS NULL)
                      AND COALESCE(d.held_for_review, 0) = 0
                      AND {species_condition}
                    GROUP BY m
                    ORDER BY m ASC
                """

            params = [*window_params, *species_params]
            async with self.db.execute(query, params) as cursor:
                rows = await cursor.fetchall()

            for row in rows:
                if bucket == "halfday":
                    d = row[0]
                    hour_start = int(row[1] or 0)
                    count = int(row[2] or 0)
                    if not d:
                        continue
                    hh = "00" if hour_start == 0 else "12"
                    bucket_key = f"{d}T{hh}:00:00Z"
                elif bucket == "day":
                    d = row[0]
                    count = int(row[1] or 0)
                    if not d:
                        continue
                    bucket_key = f"{d}T00:00:00Z"
                elif bucket == "month":
                    m = row[0]
                    count = int(row[1] or 0)
                    if not m:
                        continue
                    bucket_key = f"{m}T00:00:00Z"
                else:
                    bucket_key = row[0]
                    count = int(row[1] or 0)
                    if not bucket_key:
                        continue

                out.setdefault(bucket_key, {})
                out[bucket_key][name] = out[bucket_key].get(name, 0) + count

        return out

    async def get_activity_heatmap_utc_hourly_counts(
        self,
        start: datetime,
        end: datetime,
        species_name: str | None = None,
        *,
        align_minutes: int = 0,
    ) -> list[tuple[datetime, int]]:
        """Return visible detection counts grouped by UTC hour buckets, optionally for one species.

        Each bucket starts ``align_minutes`` past the UTC hour, where the viewer's local hours start.

        The species filter is the same canonical selection a species' own page uses, so a
        renamed or folded taxon shows the same detections here as everywhere else.
        """
        join_sql, species_condition, species_params = "", "1 = 1", []
        if species_name:
            join_sql, species_condition, species_params = await self._canonical_species_query_parts(
                detection_alias="d",
                species_name=species_name,
            )
        window_sql, window_params = _window_sql("d.detection_time", start, end)
        stamp = stored_second_sql("d.detection_time")
        query = f"""
            SELECT
                {utc_hour_bucket_sql(stamp, align_minutes)} as bucket_start,
                COUNT(*) as c
            FROM detections d
            {join_sql}
            WHERE {window_sql}
              AND (d.is_hidden = 0 OR d.is_hidden IS NULL)
              AND COALESCE(d.held_for_review, 0) = 0
              AND {species_condition}
            GROUP BY bucket_start
            ORDER BY bucket_start ASC
        """
        async with self.db.execute(query, (*window_params, *species_params)) as cursor:
            rows = await cursor.fetchall()

        out: list[tuple[datetime, int]] = []
        for row in rows:
            bucket_start = utc_naive_datetime(_parse_datetime(row[0]))
            count = int(row[1] or 0)
            if count <= 0:
                continue
            out.append((bucket_start, count))
        return out

    async def species_identity_counts(
        self, *, start_date: datetime | None = None, end_date: datetime | None = None
    ) -> dict[int, int]:
        """Visible detections per catalogue identity, for placing what was seen here on the taxonomy."""
        bounds_sql, bounds_params = _history_bounds_sql(start_date, end_date, "d.detection_time")
        query = f"""
            SELECT d.species_id, COUNT(*) FROM detections d
            WHERE d.species_id IS NOT NULL AND (d.is_hidden = 0 OR d.is_hidden IS NULL) AND COALESCE(d.held_for_review, 0) = 0{bounds_sql}
            GROUP BY d.species_id
        """
        async with self.db.execute(query, bounds_params) as cursor:
            return {int(species_id): int(count) for species_id, count in await cursor.fetchall()}

    async def newest_events_by_species(
        self,
        species_ids: Collection[int],
        *,
        per_species: int,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> dict[int, list[tuple[str, str]]]:
        """Each species' newest visible Frigate events and their times, newest first, ``per_species`` at most."""
        ids = sorted({int(species_id) for species_id in species_ids})
        if not ids:
            return {}
        bounds_sql, bounds_params = _history_bounds_sql(start_date, end_date, "d.detection_time")
        query = f"""
            SELECT species_id, frigate_event, detection_time FROM (
                SELECT d.species_id, d.frigate_event, d.detection_time, ROW_NUMBER() OVER (
                    PARTITION BY d.species_id ORDER BY d.detection_time DESC, d.id DESC
                ) AS position
                FROM detections d
                WHERE d.species_id IN ({",".join("?" * len(ids))})
                  AND (d.is_hidden = 0 OR d.is_hidden IS NULL)
                  AND COALESCE(d.held_for_review, 0) = 0{bounds_sql}
            ) WHERE position <= ? ORDER BY species_id, position
        """
        found: dict[int, list[tuple[str, str]]] = {}
        async with self.db.execute(query, [*ids, *bounds_params, max(1, int(per_species))]) as cursor:
            for species_id, event, detected_at in await cursor.fetchall():
                found.setdefault(int(species_id), []).append((str(event), str(detected_at)))
        return found

    async def seen_species_ids(self) -> set[int]:
        """Every catalogue identity with a detection, hidden ones included, for resolving a group of species."""
        async with self.db.execute("SELECT DISTINCT species_id FROM detections WHERE species_id IS NOT NULL") as cursor:
            return {int(row[0]) for row in await cursor.fetchall()}

    async def find_record(
        self,
        frigate_event: str,
        *,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        include_hidden: bool = False,
    ) -> Detection | None:
        """One detection by its Frigate event, only when it lies in the window and, unless asked, is not hidden."""
        bounds_sql, bounds_params = _history_bounds_sql(start_date, end_date, "d.detection_time")
        hidden_sql = (
            ""
            if include_hidden
            else " AND (d.is_hidden = 0 OR d.is_hidden IS NULL) AND COALESCE(d.held_for_review, 0) = 0"
        )
        async with self.db.execute(
            f"""SELECT {DETECTION_SELECT_COLUMNS}
               FROM detections d
               LEFT JOIN detection_favorites f ON f.detection_id = d.id
               WHERE d.frigate_event = ?{hidden_sql}{bounds_sql}""",
            (frigate_event, *bounds_params),
        ) as cursor:
            row = await cursor.fetchone()
        return _row_to_detection(row) if row else None

    async def get_species_leaderboard_base(
        self,
        *,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        sealed_ranges: Sequence[tuple[datetime, datetime]] = (),
    ) -> list[dict]:
        """Get leaderboard base stats per species with taxonomy and time bounds.

        ``count`` leaves out the captures inside ``sealed_ranges``, which those days' totals count;
        every other figure describes all stored captures.
        """
        canonical_key = self._canonical_key_sql()
        taxonomy_join = self._taxonomy_join_sql()
        bounds_sql, bounds_params = _history_bounds_sql(start_date, end_date, "d.detection_time")
        live_sql, live_params = utc_outside_ranges_sql("d.detection_time", sealed_ranges)
        query = f"""
            SELECT
                {canonical_key} as unified_id,
                SUM(CASE WHEN {live_sql} THEN 1 ELSE 0 END) as total_count,
                COALESCE(MAX(tc.scientific_name), MAX(d.scientific_name)) as scientific_name,
                COALESCE(MAX(tc.manual_common_name), MAX(d.common_name), MAX(tc.common_name)) as common_name,
                MAX(d.display_name) as display_name,
                COALESCE(MAX(d.taxa_id), MAX(tc.taxa_id)) as taxa_id,
                MIN(d.detection_time) as first_seen,
                MAX(d.detection_time) as last_seen,
                AVG(d.score) as avg_confidence,
                MAX(d.score) as max_confidence,
                MIN(d.score) as min_confidence,
                COUNT(DISTINCT d.camera_name) as camera_count,
                MAX(d.species_id) as species_id,
                MAX(tc.manual_common_name) as manual_common_name
            FROM detections d
            {taxonomy_join}
            WHERE (d.is_hidden = 0 OR d.is_hidden IS NULL) AND COALESCE(d.held_for_review, 0) = 0{bounds_sql}
            GROUP BY {canonical_key}
            ORDER BY total_count DESC
        """
        async with self.db.execute(query, [*live_params, *bounds_params]) as cursor:
            rows = await cursor.fetchall()
            return [
                {
                    "species": row[4],
                    "count": int(row[1] or 0),
                    "scientific_name": row[2],
                    "common_name": row[3],
                    "taxa_id": row[5],
                    # The grouping key itself, so callers join on it rather than
                    # rebuilding the same rule and drifting out of step.
                    "unified_key": row[0],
                    "first_seen": _parse_datetime(row[6]) if row[6] else None,
                    "last_seen": _parse_datetime(row[7]) if row[7] else None,
                    "avg_confidence": row[8] or 0.0,
                    "max_confidence": row[9] or 0.0,
                    "min_confidence": row[10] or 0.0,
                    "camera_count": row[11] or 0,
                    # The group's catalogue identity, so a name can be chosen
                    # for the group rather than taken from one of its rows.
                    # Every row in a group shares it, so MAX is just "the one".
                    "species_id": int(row[12]) if row[12] is not None else None,
                    # An owner rename still wins over any catalogue name.
                    "manual_common_name": row[13],
                }
                for row in rows
            ]

    async def leaderboard_visit_counts(
        self,
        *,
        window_start: datetime,
        window_end: datetime,
        prev_start: datetime,
        prev_end: datetime,
        sealed_ranges: Sequence[tuple[datetime, datetime]] = (),
        selected_species: str | None = None,
    ) -> LeaderboardVisitCounts:
        """Visits per canonical species in a window and the one before it, by the shared visit rule.

        Each window counts its visible portion of a visit once, and is folded once: the species
        named by ``selected_species`` (the Unknown bird row) is counted from the same fold as the
        ranked species, because folding a long history is the costly part (#1148). Visits that open
        inside ``sealed_ranges`` are left out; those days' totals count them.
        """
        from app.repositories.visit_repository import VisitRepository

        key_sql, join_sql = self._canonical_key_sql(), self._taxonomy_join_sql()
        live_sql, live_params = utc_outside_ranges_sql("d.detection_time", sealed_ranges)
        selected_sql, selected_params = "0", []
        if selected_species is not None:
            _, selected_sql, selected_params = await self._canonical_species_query_parts(
                detection_alias="d", species_name=selected_species
            )
        by_key: dict[str, list[int]] = {}
        selected = [0, 0]
        for index, (start, end) in enumerate(((window_start, window_end), (prev_start, prev_end))):
            if start >= end:
                continue
            cte, params = await VisitRepository(self.db).openings_cte(start=start, end=end - timedelta(microseconds=1))
            # The taxonomy join can match a capture twice, so a visit is counted once per key.
            query = f"""WITH {cte}, keyed AS (
                SELECT DISTINCT d.id, {key_sql} AS key FROM visit_openings d {join_sql} WHERE {live_sql}
            )
            SELECT 0 AS for_selected, key, COUNT(*) FROM keyed GROUP BY key
            UNION ALL
            SELECT 1, NULL, COUNT(*) FROM visit_openings d WHERE {live_sql} AND ({selected_sql})"""
            async with self.db.execute(query, [*params, *live_params, *live_params, *selected_params]) as cursor:
                for for_selected, key, count in await cursor.fetchall():
                    if for_selected:
                        selected[index] = int(count)
                    else:
                        by_key.setdefault(key, [0, 0])[index] = int(count)
        return LeaderboardVisitCounts(
            by_key={key: (value[0], value[1]) for key, value in by_key.items()},
            selected=(selected[0], selected[1]),
        )

    async def get_species_leaderboard_window(
        self,
        window_start: datetime,
        window_end: datetime,
        prev_start: datetime,
        prev_end: datetime,
        *,
        public_audio_evidence: bool = False,
        sealed_ranges: Sequence[tuple[datetime, datetime]] = (),
        sealed_rows: Mapping[str, dict] | None = None,
        visit_counts: LeaderboardVisitCounts | None = None,
    ) -> list[dict]:
        """Get leaderboard stats for a rolling window and the prior window.

        Notes:
        - Uses detection_time timestamps (not rollups) so it supports 24h windows.
        - Returns rows for any species that appears in either window; caller can filter to window_count > 0.
        - Captures and visits inside ``sealed_ranges`` are left out of the counts, because
          ``sealed_rows`` (keyed like the rows, by canonical key) carries those days' totals instead.
          Times, confidence and cameras still describe every stored capture in the window.
        - ``visit_counts`` is the fold of these same windows and sealed ranges when the caller has
          it already; without it the windows are folded here.
        """
        canonical_key = self._canonical_key_sql()
        taxonomy_join = self._taxonomy_join_sql()
        audio_evidence_sql, audio_evidence_params = (
            await public_audio_evidence_sql(self.db) if public_audio_evidence else ("1 = 1", [])
        )
        live_sql, live_params = utc_outside_ranges_sql("d.detection_time", sealed_ranges)
        span_sql, span_params = _window_sql("d.detection_time", prev_start, window_end)
        instant = stored_utc_sql("d.detection_time")
        current_window = f"{instant} >= bounds.current_start AND {instant} < bounds.current_end"
        prior_window = f"{instant} >= bounds.previous_start AND {instant} < bounds.previous_end"
        window_params = [
            serialize_storage_datetime(bound) for bound in (window_start, window_end, prev_start, prev_end)
        ]
        query = f"""
            WITH bounds(current_start, current_end, previous_start, previous_end) AS (VALUES (?, ?, ?, ?))
            SELECT
                {canonical_key} as unified_id,
                COALESCE(MAX(tc.scientific_name), MAX(d.scientific_name)) as scientific_name,
                COALESCE(MAX(tc.manual_common_name), MAX(d.common_name), MAX(tc.common_name)) as common_name,
                MAX(d.display_name) as display_name,
                COALESCE(MAX(d.taxa_id), MAX(tc.taxa_id)) as taxa_id,

                SUM(CASE WHEN {current_window} AND {live_sql} THEN 1 ELSE 0 END) as window_count,
                SUM(CASE WHEN {prior_window} AND {live_sql} THEN 1 ELSE 0 END) as prev_count,

                MIN(CASE WHEN {current_window} THEN {instant} ELSE NULL END) as window_first_seen,
                MAX(CASE WHEN {current_window} THEN {instant} ELSE NULL END) as window_last_seen,

                AVG(CASE WHEN {current_window} THEN d.score ELSE NULL END) as window_avg_confidence,
                COUNT(DISTINCT CASE WHEN {current_window} THEN d.camera_name ELSE NULL END) as window_camera_count,
                SUM(CASE WHEN {current_window} AND d.manual_tagged = 1 THEN 1 ELSE 0 END) as window_confirmed_count,
                SUM(CASE WHEN {current_window} AND d.audio_confirmed = 1 AND {audio_evidence_sql} THEN 1 ELSE 0 END) as window_audio_confirmed_count,
                SUM(CASE WHEN {current_window} THEN 1 ELSE 0 END) as window_scored_count
            FROM detections d CROSS JOIN bounds
            {taxonomy_join}
            WHERE (d.is_hidden = 0 OR d.is_hidden IS NULL)
              AND COALESCE(d.held_for_review, 0) = 0
              AND {span_sql}
            GROUP BY {canonical_key}
        """
        params = (
            *window_params,
            *live_params,
            *live_params,
            *audio_evidence_params,
            *span_params,
        )
        async with self.db.execute(query, params) as cursor:
            rows = await cursor.fetchall()
        if visit_counts is None:
            visit_counts = await self.leaderboard_visit_counts(
                window_start=window_start,
                window_end=window_end,
                prev_start=prev_start,
                prev_end=prev_end,
                sealed_ranges=sealed_ranges,
            )
        visits = visit_counts.by_key

        by_key = {
            row[0]: {
                "species": row[3],
                "scientific_name": row[1],
                "common_name": row[2],
                "taxa_id": row[4],
                "window_count": int(row[5] or 0),
                "prev_count": int(row[6] or 0),
                "window_first_seen": _parse_datetime(row[7]) if row[7] else None,
                "window_last_seen": _parse_datetime(row[8]) if row[8] else None,
                "window_avg_confidence": float(row[9] or 0.0),
                "window_camera_count": int(row[10] or 0),
                "window_confirmed_count": int(row[11] or 0),
                "window_audio_confirmed_count": int(row[12] or 0),
                "window_scored_count": int(row[13] or 0),
                "window_visit_count": visits.get(row[0], (0, 0))[0],
                "prev_visit_count": visits.get(row[0], (0, 0))[1],
            }
            for row in rows
        }
        for key, sealed in (sealed_rows or {}).items():
            row = by_key.get(key)
            if row is None:
                by_key[key] = dict(sealed)
                continue
            for field in ("window_count", "prev_count", "window_visit_count", "prev_visit_count"):
                row[field] += int(sealed.get(field) or 0)

        return merge_species_leaderboard_rows(list(by_key.values()))

    async def get_species_leaderboard_window_for_labels(
        self,
        labels: list[str],
        window_start: datetime,
        window_end: datetime,
        prev_start: datetime,
        prev_end: datetime,
    ) -> dict | None:
        """Aggregate window stats across a list of labels (e.g. unknown-bird label set)."""
        if not labels:
            return None
        placeholders = ",".join(["?"] * len(labels))
        span_sql, span_params = _window_sql("detection_time", prev_start, window_end)
        instant = stored_utc_sql("detection_time")
        current_window = f"{instant} >= bounds.current_start AND {instant} < bounds.current_end"
        prior_window = f"{instant} >= bounds.previous_start AND {instant} < bounds.previous_end"
        window_params = [
            serialize_storage_datetime(bound) for bound in (window_start, window_end, prev_start, prev_end)
        ]
        query = f"""
            WITH bounds(current_start, current_end, previous_start, previous_end) AS (VALUES (?, ?, ?, ?))
            SELECT
                SUM(CASE WHEN {current_window} THEN 1 ELSE 0 END) as window_count,
                SUM(CASE WHEN {prior_window} THEN 1 ELSE 0 END) as prev_count,
                MIN(CASE WHEN {current_window} THEN {instant} ELSE NULL END) as window_first_seen,
                MAX(CASE WHEN {current_window} THEN {instant} ELSE NULL END) as window_last_seen,
                AVG(CASE WHEN {current_window} THEN score ELSE NULL END) as window_avg_confidence,
                COUNT(DISTINCT CASE WHEN {current_window} THEN camera_name ELSE NULL END) as window_camera_count
            FROM detections CROSS JOIN bounds
            WHERE (is_hidden = 0 OR is_hidden IS NULL)
              AND COALESCE(held_for_review, 0) = 0
              AND display_name IN ({placeholders})
              AND {span_sql}
        """
        params = (
            *window_params,
            *labels,
            *span_params,
        )
        async with self.db.execute(query, params) as cursor:
            row = await cursor.fetchone()
            if not row:
                return None
            window_count = int(row[0] or 0)
            prev_count = int(row[1] or 0)
            if window_count == 0 and prev_count == 0:
                return None
            return {
                "window_count": window_count,
                "prev_count": prev_count,
                "window_first_seen": _parse_datetime(row[2]) if row[2] else None,
                "window_last_seen": _parse_datetime(row[3]) if row[3] else None,
                "window_avg_confidence": float(row[4] or 0.0),
                "window_camera_count": int(row[5] or 0),
            }

    async def get_latest_rollup_date(self) -> date | None:
        async with self.db.execute("SELECT MAX(rollup_date) FROM species_daily_rollup") as cursor:
            row = await cursor.fetchone()
            if row and row[0]:
                return datetime.strptime(row[0], "%Y-%m-%d").date()
            return None

    async def ensure_recent_rollups(self, lookback_days: int = 90) -> None:
        """Ensure daily rollups exist for the recent lookback window."""
        today = datetime.utcnow().date()
        latest = await self.get_latest_rollup_date()
        if latest is None:
            start_date = today - timedelta(days=lookback_days)
        else:
            start_date = latest + timedelta(days=1)
        if start_date > today:
            return
        await self.upsert_daily_rollups(start_date, today)

    async def upsert_daily_rollups(self, start_date: date, end_date: date) -> None:
        """Rebuild rollups between start_date and end_date (inclusive)."""
        rows, rollup_has_canonical_columns = await self._build_daily_rollup_rows(start_date, end_date)
        if not rows:
            return
        await self._insert_daily_rollup_rows(
            "species_daily_rollup",
            rows,
            canonical=rollup_has_canonical_columns,
            upsert=True,
        )
        await self.db.commit()

    async def refresh_daily_rollup(self, day: date) -> None:
        """Rebuild one day's rollup, if it has been built, after captures joined or left the history.

        A day that has lost rows, to an age cleanup or because Frigate dropped the event, keeps the
        rollup it has: built again from the rows left, it would forget the captures removed.
        """
        latest = await self.get_latest_rollup_date()
        if latest is None or day > latest:
            return
        # Held from the check to the rebuild, so no cleanup can remove rows in between.
        await self.lock_for_write()
        if await self._rows_were_removed_from(day):
            await self.db.rollback()
            return
        await self.db.execute("DELETE FROM species_daily_rollup WHERE rollup_date = ?", (day.isoformat(),))
        await self.upsert_daily_rollups(day, day)
        await self.db.commit()

    async def _rows_were_removed_from(self, day: date) -> bool:
        if not await self._table_exists("daily_totals_days"):
            return False
        # A rollup day is a UTC day, so in most zones it reaches into two of the local days that are sealed.
        zone, start = instance_timezone(), datetime(day.year, day.month, day.day)
        first, last = (local_date(moment, zone=zone) for moment in (start, start + timedelta(days=1, microseconds=-1)))
        async with self.db.execute(
            """SELECT EXISTS (SELECT 1 FROM daily_totals_days WHERE day BETWEEN ? AND ?)
                   OR EXISTS (SELECT 1 FROM lost_captures WHERE date(detection_time) = ?)""",
            (str(first), str(last), day.isoformat()),
        ) as cursor:
            row = await cursor.fetchone()
        return bool(row and row[0])

    async def _build_daily_rollup_rows(
        self,
        start_date: date,
        end_date: date,
    ) -> tuple[list[tuple], bool]:
        start_dt = datetime.combine(start_date, datetime.min.time())
        end_dt = datetime.combine(end_date + timedelta(days=1), datetime.min.time())
        rollup_columns = await self._table_columns("species_daily_rollup")
        rollup_has_canonical_columns = "canonical_key" in rollup_columns
        if await self._table_exists("taxonomy_cache"):
            query = """
                WITH enriched AS (
                    SELECT
                        date(d.detection_time) as rollup_date,
                        d.display_name,
                        COALESCE(d.scientific_name, tc.scientific_name) as scientific_name,
                        COALESCE(d.common_name, tc.common_name) as common_name,
                        COALESCE(d.taxa_id, tc.taxa_id) as taxa_id,
                        d.camera_name,
                        d.score,
                        d.detection_time,
                        d.species_id,
                        {canonical_key} as canonical_key
                    FROM detections d
                    {taxonomy_join}
                    WHERE d.detection_time >= ? AND d.detection_time < ?
                      AND (d.is_hidden = 0 OR d.is_hidden IS NULL)
                      AND COALESCE(d.held_for_review, 0) = 0
                )
                SELECT
                    rollup_date,
                    canonical_key,
                    COALESCE(
                        MAX(CASE
                            WHEN common_name IS NOT NULL AND LOWER(display_name) = LOWER(common_name) THEN display_name
                            END),
                        MAX(common_name),
                        MIN(display_name)
                    ) as display_name,
                    MAX(scientific_name) as scientific_name,
                    MAX(common_name) as common_name,
                    MAX(taxa_id) as taxa_id,
                    COUNT(*) as detection_count,
                    COUNT(DISTINCT camera_name) as camera_count,
                    AVG(score) as avg_confidence,
                    MAX(score) as max_confidence,
                    MIN(score) as min_confidence,
                    MIN(detection_time) as first_seen,
                    MAX(detection_time) as last_seen,
                    -- Stored alongside the key rather than only inside it, so
                    -- the column and the key cannot disagree and the identity
                    -- is joinable without parsing a string.
                    MAX(species_id) as species_id
                FROM enriched
                GROUP BY rollup_date, canonical_key
            """.format(
                canonical_key=self._canonical_key_sql(detection_alias="d", taxonomy_alias="tc"),
                taxonomy_join=self._taxonomy_join_sql(detection_alias="d", taxonomy_alias="tc"),
            )
        else:
            query = """
                WITH enriched AS (
                    SELECT
                        date(detection_time) as rollup_date,
                        display_name,
                        scientific_name,
                        common_name,
                        taxa_id,
                        camera_name,
                        score,
                        detection_time,
                        species_id,
                        -- Same key as the joined branch above, so an install
                        -- without a taxonomy cache does not end up with a
                        -- differently-keyed rollup.
                        COALESCE(
                            'species:' || CAST(species_id AS TEXT),
                            'taxon:' || CAST(taxa_id AS TEXT),
                            'name:' || LOWER(scientific_name),
                            'label:' || LOWER(display_name)
                        ) as canonical_key
                    FROM detections
                    WHERE detection_time >= ? AND detection_time < ?
                      AND (is_hidden = 0 OR is_hidden IS NULL)
                      AND COALESCE(held_for_review, 0) = 0
                )
                SELECT
                    rollup_date,
                    canonical_key,
                    COALESCE(
                        MAX(CASE
                            WHEN common_name IS NOT NULL AND LOWER(display_name) = LOWER(common_name) THEN display_name
                            END),
                        MAX(common_name),
                        MIN(display_name)
                    ) as display_name,
                    MAX(scientific_name) as scientific_name,
                    MAX(common_name) as common_name,
                    MAX(taxa_id) as taxa_id,
                    COUNT(*) as detection_count,
                    COUNT(DISTINCT camera_name) as camera_count,
                    AVG(score) as avg_confidence,
                    MAX(score) as max_confidence,
                    MIN(score) as min_confidence,
                    MIN(detection_time) as first_seen,
                    MAX(detection_time) as last_seen,
                    -- Stored alongside the key rather than only inside it, so
                    -- the column and the key cannot disagree and the identity
                    -- is joinable without parsing a string.
                    MAX(species_id) as species_id
                FROM enriched
                GROUP BY rollup_date, canonical_key
            """
        async with self.db.execute(query, (start_dt, end_dt)) as cursor:
            rows = await cursor.fetchall()
        return rows, rollup_has_canonical_columns

    async def _insert_daily_rollup_rows(
        self,
        table_name: str,
        rows: list[tuple],
        *,
        canonical: bool,
        upsert: bool = False,
    ) -> None:
        if not rows:
            return
        if canonical:
            conflict_sql = ""
            if upsert:
                conflict_sql = """
                    ON CONFLICT(rollup_date, canonical_key) DO UPDATE SET
                        display_name=excluded.display_name,
                        scientific_name=excluded.scientific_name,
                        common_name=excluded.common_name,
                        taxa_id=excluded.taxa_id,
                        detection_count=excluded.detection_count,
                        camera_count=excluded.camera_count,
                        avg_confidence=excluded.avg_confidence,
                        max_confidence=excluded.max_confidence,
                        min_confidence=excluded.min_confidence,
                        first_seen=excluded.first_seen,
                        last_seen=excluded.last_seen,
                        species_id=excluded.species_id
                """
            await self.db.executemany(
                f"""INSERT INTO {table_name}
                        (rollup_date, canonical_key, display_name, scientific_name, common_name, taxa_id,
                         detection_count, camera_count, avg_confidence, max_confidence, min_confidence, first_seen,
                         last_seen, species_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    {conflict_sql}""",
                rows,
            )
        else:
            legacy_rows = [(row[0], row[2], row[6], row[7], row[8], row[9], row[10], row[11], row[12]) for row in rows]
            conflict_sql = ""
            if upsert:
                conflict_sql = """
                    ON CONFLICT(rollup_date, display_name) DO UPDATE SET
                        detection_count=excluded.detection_count,
                        camera_count=excluded.camera_count,
                        avg_confidence=excluded.avg_confidence,
                        max_confidence=excluded.max_confidence,
                        min_confidence=excluded.min_confidence,
                        first_seen=excluded.first_seen,
                        last_seen=excluded.last_seen
                """
            await self.db.executemany(
                f"""INSERT INTO {table_name}
                       (rollup_date, display_name, detection_count, camera_count,
                        avg_confidence, max_confidence, min_confidence, first_seen, last_seen)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    {conflict_sql}""",
                legacy_rows,
            )

    async def _clone_table_sql(self, source_table: str, target_table: str) -> str:
        async with self.db.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name = ? LIMIT 1",
            (source_table,),
        ) as cursor:
            row = await cursor.fetchone()
        if not row or not row[0]:
            raise RuntimeError(f"missing table schema for {source_table}")

        cloned_sql = re.sub(
            rf"^(\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?)([`\"]?){re.escape(source_table)}\2",
            rf"\1{target_table}",
            row[0],
            count=1,
            flags=re.IGNORECASE,
        )
        if cloned_sql == row[0]:
            raise RuntimeError(f"unable to clone schema for {source_table}")
        return cloned_sql

    async def _table_index_sql(self, table_name: str) -> list[str]:
        async with self.db.execute(
            """
            SELECT sql
            FROM sqlite_master
            WHERE type = 'index'
              AND tbl_name = ?
              AND sql IS NOT NULL
            ORDER BY name
            """,
            (table_name,),
        ) as cursor:
            rows = await cursor.fetchall()
        return [str(row[0]) for row in rows if row and row[0]]

    async def rebuild_all_rollups(self, start_date: date, end_date: date) -> int:
        rows, rollup_has_canonical_columns = await self._build_daily_rollup_rows(start_date, end_date)
        rebuild_table = "species_daily_rollup_rebuild"
        rebuild_sql = await self._clone_table_sql("species_daily_rollup", rebuild_table)
        index_sql = await self._table_index_sql("species_daily_rollup")
        await self.db.execute("BEGIN")
        try:
            await self.db.execute(f"DROP TABLE IF EXISTS {rebuild_table}")
            await self.db.execute(rebuild_sql)

            await self._insert_daily_rollup_rows(
                rebuild_table,
                rows,
                canonical=rollup_has_canonical_columns,
            )

            await self.db.execute("ALTER TABLE species_daily_rollup RENAME TO species_daily_rollup_backup")
            await self.db.execute(f"ALTER TABLE {rebuild_table} RENAME TO species_daily_rollup")
            await self.db.execute("DROP TABLE species_daily_rollup_backup")
            for statement in index_sql:
                await self.db.execute(statement)

            await self.db.commit()
            return len(rows)
        except Exception:
            await self.db.rollback()
            raise

    async def get_total_daily_counts(self, days: int = 30) -> list[dict]:
        """Get total detection counts per day for the last N days (inclusive)."""
        if days <= 0:
            return []
        query = """
            SELECT rollup_date, SUM(detection_count) as total_count
            FROM species_daily_rollup
            WHERE rollup_date >= date('now', ?)
            GROUP BY rollup_date
            ORDER BY rollup_date ASC
        """
        window = f"-{days - 1} day"
        async with self.db.execute(query, (window,)) as cursor:
            rows = await cursor.fetchall()

        counts_by_date = {row[0]: row[1] or 0 for row in rows}
        start_date = datetime.utcnow().date() - timedelta(days=days - 1)
        results: list[dict] = []
        for i in range(days):
            day = start_date + timedelta(days=i)
            key = day.strftime("%Y-%m-%d")
            results.append({"date": key, "count": counts_by_date.get(key, 0)})
        return results

    async def list_cached_media_visits(self, event_ids: list[str]) -> list[dict]:
        """Resolve ownership, canonical species, favourite, owner-confirmed and held state in bounded pages."""
        key = self._canonical_key_sql()
        join = self._taxonomy_join_sql()
        confirmed = await owner_confirmed_sql(self.db, "d")
        result = []
        for start in range(0, len(event_ids), 400):
            page = event_ids[start : start + 400]
            placeholders = ",".join("?" for _ in page)
            async with self.db.execute(
                f"""SELECT d.frigate_event, {key}, d.detection_time,
                    EXISTS(SELECT 1 FROM detection_favorites f WHERE f.detection_id=d.id),
                    CASE WHEN {confirmed} THEN 1 ELSE 0 END, d.held_for_review
                    FROM detections d {join} WHERE d.frigate_event IN ({placeholders})""",
                page,
            ) as cursor:
                rows = await cursor.fetchall()
            result.extend(
                {
                    "event_id": row[0],
                    "species_key": row[1],
                    "detected_at": str(row[2]),
                    "is_favorite": bool(row[3]),
                    "owner_confirmed": bool(row[4]),
                    "held_for_review": bool(row[5]),
                }
                for row in rows
            )
        return result

    async def get_unified_species_window_metrics(
        self, lookback_days: int = 30, *, start_date: datetime | None = None, end_date: datetime | None = None
    ) -> dict[str, dict]:
        """Aggregate recent per-species metrics using a stable unified key.

        Keyed by `_canonical_key_sql`, the same rule the leaderboard groups by.
        """
        window = f"-{lookback_days} day"
        # The same key and the same join as the leaderboard, because the
        # leaderboard looks its trends up in this result by that key. Matching
        # only by coincidence is how a species silently shows a flat trend:
        # without the join a row whose scientific name is absent keys on its
        # label here and on the cached scientific name there.
        canonical_key = self._canonical_key_sql()
        taxonomy_join = self._taxonomy_join_sql()
        bounds_sql, bounds_params = _history_bounds_sql(start_date, end_date, "d.detection_time")
        query = f"""
            SELECT
                {canonical_key} as unified_key,
                SUM(CASE WHEN d.detection_time >= datetime('now','-1 day') THEN 1 ELSE 0 END) as count_1d,
                SUM(CASE WHEN d.detection_time >= datetime('now','-7 day') THEN 1 ELSE 0 END) as count_7d,
                SUM(CASE WHEN d.detection_time >= datetime('now','-30 day') THEN 1 ELSE 0 END) as count_30d,
                SUM(CASE WHEN d.detection_time >= datetime('now','-14 day')
                          AND d.detection_time < datetime('now','-7 day') THEN 1 ELSE 0 END) as count_prev_7d,
                COUNT(DISTINCT CASE WHEN d.detection_time >= datetime('now','-14 day') THEN date(d.detection_time) END) as days_seen_14d,
                COUNT(DISTINCT CASE WHEN d.detection_time >= datetime('now','-30 day') THEN date(d.detection_time) END) as days_seen_30d,
                MAX(d.detection_time) as last_seen_recent
            FROM detections d
            {taxonomy_join}
            WHERE d.detection_time >= datetime('now', ?)
              AND (d.is_hidden = 0 OR d.is_hidden IS NULL)
              AND COALESCE(d.held_for_review, 0) = 0{bounds_sql}
            GROUP BY unified_key
        """
        async with self.db.execute(query, [window, *bounds_params]) as cursor:
            rows = await cursor.fetchall()

        metrics: dict[str, dict] = {}
        for row in rows:
            metrics[row[0]] = {
                "count_1d": row[1] or 0,
                "count_7d": row[2] or 0,
                "count_30d": row[3] or 0,
                "count_prev_7d": row[4] or 0,
                "days_seen_14d": row[5] or 0,
                "days_seen_30d": row[6] or 0,
                "last_seen_recent": _parse_datetime(row[7]) if row[7] else None,
            }
        return metrics

    async def get_window_metrics_for_species_name(
        self,
        species_name: str,
        lookback_days: int = 30,
        *,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> dict:
        """Aggregate recent per-species metrics directly from detections."""
        window = f"-{lookback_days} day"
        join_sql, species_condition, params = await self._canonical_species_query_parts(
            detection_alias="d",
            species_name=species_name,
        )
        bounds_sql, bounds_params = _history_bounds_sql(start_date, end_date, "d.detection_time")
        async with self.db.execute(
            f"""
                SELECT
                    SUM(CASE WHEN d.detection_time >= datetime('now','-1 day') THEN 1 ELSE 0 END) as count_1d,
                    SUM(CASE WHEN d.detection_time >= datetime('now','-7 day') THEN 1 ELSE 0 END) as count_7d,
                    SUM(CASE WHEN d.detection_time >= datetime('now','-30 day') THEN 1 ELSE 0 END) as count_30d,
                    SUM(CASE WHEN d.detection_time >= datetime('now','-14 day')
                              AND d.detection_time < datetime('now','-7 day') THEN 1 ELSE 0 END) as count_prev_7d,
                    COUNT(DISTINCT CASE WHEN d.detection_time >= datetime('now','-14 day') THEN date(d.detection_time) END) as days_seen_14d,
                    COUNT(DISTINCT CASE WHEN d.detection_time >= datetime('now','-30 day') THEN date(d.detection_time) END) as days_seen_30d,
                    MAX(d.detection_time) as last_seen_recent
                FROM detections d
                {join_sql}
                WHERE d.detection_time >= datetime('now', ?)
                  AND (d.is_hidden = 0 OR d.is_hidden IS NULL)
                  AND COALESCE(d.held_for_review, 0) = 0
                  AND {species_condition}{bounds_sql}
            """,
            [window, *params, *bounds_params],
        ) as cursor:
            row = await cursor.fetchone()
        if not row:
            return {}
        return {
            "count_1d": row[0] or 0,
            "count_7d": row[1] or 0,
            "count_30d": row[2] or 0,
            "count_prev_7d": row[3] or 0,
            "days_seen_14d": row[4] or 0,
            "days_seen_30d": row[5] or 0,
            "last_seen_recent": _parse_datetime(row[6]) if row[6] else None,
        }

    async def get_species_aggregate_for_labels(self, labels: list[str]) -> dict | None:
        """Aggregate stats across multiple display_name labels."""
        if not labels:
            return None
        placeholders = ",".join(["?"] * len(labels))
        query = f"""
            SELECT COUNT(*), MIN(detection_time), MAX(detection_time),
                   AVG(score), MAX(score), MIN(score),
                   COUNT(DISTINCT camera_name)
            FROM detections
            WHERE display_name IN ({placeholders})
              AND (is_hidden = 0 OR is_hidden IS NULL)
              AND COALESCE(held_for_review, 0) = 0
        """
        async with self.db.execute(query, labels) as cursor:
            row = await cursor.fetchone()
        if not row or row[0] == 0:
            return None
        return {
            "count": row[0],
            "first_seen": _parse_datetime(row[1]) if row[1] else None,
            "last_seen": _parse_datetime(row[2]) if row[2] else None,
            "avg_confidence": row[3] or 0.0,
            "max_confidence": row[4] or 0.0,
            "min_confidence": row[5] or 0.0,
            "camera_count": row[6] or 0,
        }

    async def get_species_aggregate_for_name(
        self,
        species_name: str,
        *,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        sealed_ranges: Sequence[tuple[datetime, datetime]] = (),
    ) -> dict | None:
        """Aggregate stats for a canonical species selection.

        ``count`` leaves out the captures inside ``sealed_ranges``; the caller adds those days' totals.
        """
        join_sql, species_condition, params = await self._canonical_species_query_parts(
            detection_alias="d",
            species_name=species_name,
        )
        bounds_sql, bounds_params = _history_bounds_sql(start_date, end_date, "d.detection_time")
        live_sql, live_params = utc_outside_ranges_sql("d.detection_time", sealed_ranges)
        async with self.db.execute(
            f"""
                SELECT SUM(CASE WHEN {live_sql} THEN 1 ELSE 0 END), MIN(d.detection_time), MAX(d.detection_time),
                       AVG(d.score), MAX(d.score), MIN(d.score),
                       COUNT(DISTINCT d.camera_name)
                FROM detections d
                {join_sql}
                WHERE {species_condition}{bounds_sql}
                  AND (d.is_hidden = 0 OR d.is_hidden IS NULL)
                  AND COALESCE(d.held_for_review, 0) = 0
            """,
            [*live_params, *params, *bounds_params],
        ) as cursor:
            row = await cursor.fetchone()
        if not row or row[1] is None:
            return None
        return {
            "count": int(row[0] or 0),
            "first_seen": _parse_datetime(row[1]) if row[1] else None,
            "last_seen": _parse_datetime(row[2]) if row[2] else None,
            "avg_confidence": row[3] or 0.0,
            "max_confidence": row[4] or 0.0,
            "min_confidence": row[5] or 0.0,
            "camera_count": row[6] or 0,
        }

    async def get_species_basic_stats(
        self, species_name: str, *, start_date: datetime | None = None, end_date: datetime | None = None
    ) -> dict:
        """Get basic stats for a species: count, min/max dates, confidence stats."""
        join_sql, species_condition, params = await self._canonical_species_query_parts(
            detection_alias="d",
            species_name=species_name,
        )
        bounds_sql, bounds_params = _history_bounds_sql(start_date, end_date, "d.detection_time")
        async with self.db.execute(
            f"""SELECT COUNT(*), MIN(d.detection_time), MAX(d.detection_time),
                       AVG(d.score), MAX(d.score), MIN(d.score)
                FROM detections d
                {join_sql}
                WHERE ({species_condition}) AND (d.is_hidden = 0 OR d.is_hidden IS NULL) AND COALESCE(d.held_for_review, 0) = 0{bounds_sql}""",
            [*params, *bounds_params],
        ) as cursor:
            row = await cursor.fetchone()
            if row and row[0] > 0:
                return {
                    "total": row[0],
                    "first_seen": _parse_datetime(row[1]) if row[1] else None,
                    "last_seen": _parse_datetime(row[2]) if row[2] else None,
                    "avg_confidence": row[3] or 0.0,
                    "max_confidence": row[4] or 0.0,
                    "min_confidence": row[5] or 0.0,
                }
            return {
                "total": 0,
                "first_seen": None,
                "last_seen": None,
                "avg_confidence": 0.0,
                "max_confidence": 0.0,
                "min_confidence": 0.0,
            }

    async def get_species_leaderboard_window_for_name(
        self,
        species_name: str,
        window_start: datetime,
        window_end: datetime,
        prev_start: datetime,
        prev_end: datetime,
        *,
        public_audio_evidence: bool = False,
        sealed_ranges: Sequence[tuple[datetime, datetime]] = (),
        visit_counts: LeaderboardVisitCounts | None = None,
    ) -> dict | None:
        """Aggregate leaderboard window stats for a canonical species selection.

        Captures and visits inside ``sealed_ranges`` are left out of the counts; the caller adds
        those days' totals. ``visit_counts`` is the fold of these same windows and sealed ranges
        with this species selected, when the caller has it already.
        """
        join_sql, species_condition, params = await self._canonical_species_query_parts(
            detection_alias="d",
            species_name=species_name,
        )
        audio_evidence_sql, audio_evidence_params = (
            await public_audio_evidence_sql(self.db) if public_audio_evidence else ("1 = 1", [])
        )
        live_sql, live_params = utc_outside_ranges_sql("d.detection_time", sealed_ranges)
        span_sql, span_params = _window_sql("d.detection_time", prev_start, window_end)
        instant = stored_utc_sql("d.detection_time")
        current_window = f"{instant} >= bounds.current_start AND {instant} < bounds.current_end"
        prior_window = f"{instant} >= bounds.previous_start AND {instant} < bounds.previous_end"
        window_params = [
            serialize_storage_datetime(bound) for bound in (window_start, window_end, prev_start, prev_end)
        ]
        async with self.db.execute(
            f"""
                WITH bounds(current_start, current_end, previous_start, previous_end) AS (VALUES (?, ?, ?, ?))
                SELECT
                    SUM(CASE WHEN {current_window} AND {live_sql} THEN 1 ELSE 0 END) as window_count,
                    SUM(CASE WHEN {prior_window} AND {live_sql} THEN 1 ELSE 0 END) as prev_count,
                    MIN(CASE WHEN {current_window} THEN {instant} ELSE NULL END) as window_first_seen,
                    MAX(CASE WHEN {current_window} THEN {instant} ELSE NULL END) as window_last_seen,
                    AVG(CASE WHEN {current_window} THEN d.score ELSE NULL END) as window_avg_confidence,
                    COUNT(DISTINCT CASE WHEN {current_window} THEN d.camera_name ELSE NULL END) as window_camera_count,
                    SUM(CASE WHEN {current_window} AND d.manual_tagged = 1 THEN 1 ELSE 0 END) as window_confirmed_count,
                    SUM(CASE WHEN {current_window} AND d.audio_confirmed = 1 AND {audio_evidence_sql} THEN 1 ELSE 0 END) as window_audio_confirmed_count,
                    SUM(CASE WHEN {current_window} THEN 1 ELSE 0 END) as window_scored_count
                FROM detections d CROSS JOIN bounds
                {join_sql}
                WHERE (d.is_hidden = 0 OR d.is_hidden IS NULL)
                  AND COALESCE(d.held_for_review, 0) = 0
                  AND {span_sql}
                  AND {species_condition}
            """,
            [
                *window_params,
                *live_params,
                *live_params,
                *audio_evidence_params,
                # The rows span both windows, or prev_count could never be anything but 0.
                *span_params,
                *params,
            ],
        ) as cursor:
            row = await cursor.fetchone()
        if not row:
            return None
        if visit_counts is None:
            visit_counts = await self.leaderboard_visit_counts(
                window_start=window_start,
                window_end=window_end,
                prev_start=prev_start,
                prev_end=prev_end,
                sealed_ranges=sealed_ranges,
                selected_species=species_name,
            )
        window_visits, prev_visits = visit_counts.selected
        window_count = int(row[0] or 0)
        prev_count = int(row[1] or 0)
        return {
            "window_count": window_count,
            "prev_count": prev_count,
            "window_first_seen": _parse_datetime(row[2]) if row[2] else None,
            "window_last_seen": _parse_datetime(row[3]) if row[3] else None,
            "window_avg_confidence": float(row[4] or 0.0),
            "window_camera_count": int(row[5] or 0),
            "window_confirmed_count": int(row[6] or 0),
            "window_audio_confirmed_count": int(row[7] or 0),
            # Stored captures the average was taken over; none means no score was measured.
            "window_scored_count": int(row[8] or 0),
            "window_visit_count": window_visits,
            "prev_visit_count": prev_visits,
        }

    async def get_camera_breakdown(
        self, species_name: str, *, start_date: datetime | None = None, end_date: datetime | None = None
    ) -> list[dict]:
        """Get detection counts grouped by camera."""
        join_sql, species_condition, params = await self._canonical_species_query_parts(
            detection_alias="d",
            species_name=species_name,
        )
        bounds_sql, bounds_params = _history_bounds_sql(start_date, end_date, "d.detection_time")
        async with self.db.execute(
            f"""SELECT d.camera_name, COUNT(*) as count
                FROM detections d
                {join_sql}
                WHERE ({species_condition}) AND (d.is_hidden = 0 OR d.is_hidden IS NULL) AND COALESCE(d.held_for_review, 0) = 0{bounds_sql}
                GROUP BY d.camera_name ORDER BY count DESC""",
            [*params, *bounds_params],
        ) as cursor:
            rows = await cursor.fetchall()
            total = sum(row[1] for row in rows)
            return [
                {"camera_name": row[0], "count": row[1], "percentage": (row[1] / total * 100) if total > 0 else 0.0}
                for row in rows
            ]

    async def get_hourly_distribution(self, species_name: str) -> list[int]:
        """Get 24-element list of detection counts per hour."""
        join_sql, species_condition, params = await self._canonical_species_query_parts(
            detection_alias="d",
            species_name=species_name,
        )
        async with self.db.execute(
            f"""SELECT strftime('%H', d.detection_time) as hour, COUNT(*)
                FROM detections d
                {join_sql}
                WHERE ({species_condition}) AND COALESCE(d.held_for_review, 0) = 0
                GROUP BY hour""",
            params,
        ) as cursor:
            rows = await cursor.fetchall()
            distribution = [0] * 24
            for row in rows:
                hour = int(row[0])
                distribution[hour] = row[1]
            return distribution

    async def get_daily_distribution(self, species_name: str) -> list[int]:
        """Get 7-element list of detection counts per day of week (0=Sunday)."""
        join_sql, species_condition, params = await self._canonical_species_query_parts(
            detection_alias="d",
            species_name=species_name,
        )
        async with self.db.execute(
            f"""SELECT strftime('%w', d.detection_time) as dow, COUNT(*)
                FROM detections d
                {join_sql}
                WHERE ({species_condition}) AND COALESCE(d.held_for_review, 0) = 0
                GROUP BY dow""",
            params,
        ) as cursor:
            rows = await cursor.fetchall()
            distribution = [0] * 7
            for row in rows:
                dow = int(row[0])
                distribution[dow] = row[1]
            return distribution

    async def get_monthly_distribution(self, species_name: str) -> list[int]:
        """Get 12-element list of detection counts per month (1-12)."""
        join_sql, species_condition, params = await self._canonical_species_query_parts(
            detection_alias="d",
            species_name=species_name,
        )
        async with self.db.execute(
            f"""SELECT strftime('%m', d.detection_time) as month, COUNT(*)
                FROM detections d
                {join_sql}
                WHERE ({species_condition}) AND COALESCE(d.held_for_review, 0) = 0
                GROUP BY month""",
            params,
        ) as cursor:
            rows = await cursor.fetchall()
            distribution = [0] * 12
            for row in rows:
                month = int(row[0]) - 1  # Convert 1-12 to 0-11 index
                distribution[month] = row[1]
            return distribution

    async def get_global_hourly_distribution(self, start_date: datetime, end_date: datetime) -> list[int]:
        """Get 24-element list of detection counts per hour for ALL species in range."""
        window_sql, window_params = _window_sql("detection_time", start_date, end_date, end_inclusive=True)
        stamp = stored_second_sql("detection_time")
        async with self.db.execute(
            f"""SELECT strftime('%H', {stamp}) as hour, COUNT(*)
               FROM detections 
               WHERE {window_sql}
               AND (is_hidden = 0 OR is_hidden IS NULL)
               AND COALESCE(held_for_review, 0) = 0
               GROUP BY hour""",
            window_params,
        ) as cursor:
            rows = await cursor.fetchall()
            distribution = [0] * 24
            for row in rows:
                hour = int(row[0])
                distribution[hour] = row[1]
            return distribution

    async def get_species_utc_hourly_counts(
        self, species_name: str, *, start_date: datetime | None = None, end_date: datetime | None = None
    ) -> list[tuple[datetime, int]]:
        """Return counts grouped by UTC hour buckets for a canonical species lookup."""
        join_sql, species_condition, params = await self._canonical_species_query_parts(
            detection_alias="d",
            species_name=species_name,
        )
        bounds_sql, bounds_params = _history_bounds_sql(start_date, end_date, "d.detection_time")
        stamp = stored_second_sql("d.detection_time")
        async with self.db.execute(
            f"""
                SELECT strftime('%Y-%m-%d %H:00:00', {stamp}) as bucket_start, COUNT(*)
                FROM detections d
                {join_sql}
                WHERE ({species_condition}) AND (d.is_hidden = 0 OR d.is_hidden IS NULL) AND COALESCE(d.held_for_review, 0) = 0{bounds_sql}
                GROUP BY bucket_start
                ORDER BY bucket_start ASC
            """,
            [*params, *bounds_params],
        ) as cursor:
            rows = await cursor.fetchall()

        out: list[tuple[datetime, int]] = []
        for row in rows:
            bucket_start = _parse_datetime(row[0])
            count = int(row[1] or 0)
            if count <= 0:
                continue
            out.append((bucket_start, count))
        return out

    async def get_camera_last_seen(self, start_date: datetime, end_date: datetime) -> dict[str, datetime]:
        """The latest visible detection per camera in a time range."""
        window_sql, window_params = _window_sql("detection_time", start_date, end_date, end_inclusive=True)
        async with self.db.execute(
            f"""SELECT camera_name, MAX(detection_time) FROM detections
               WHERE {window_sql}
                 AND (is_hidden = 0 OR is_hidden IS NULL)
                 AND COALESCE(held_for_review, 0) = 0
               GROUP BY camera_name""",
            window_params,
        ) as cursor:
            rows = await cursor.fetchall()
        return {str(row[0]): _parse_datetime(row[1]) for row in rows if row[0] and row[1]}

    async def get_window_visits(
        self, start_date: datetime, end_date: datetime, *, extra_unknown_labels: Iterable[str] | None = None
    ) -> "WindowVisits":
        """The window's visits and species rows, from one reading of its visible captures.

        A visit follows the leaderboard's rule: a detection opens one unless the same species was
        on the same camera within the owner's visit gap of the last verified event end, or capture
        time. Visits, the Unknown birds among them and the species rows all come from this one
        statement, so they describe one moment, and each visit is counted once (#1096).
        """
        from app.repositories.visit_repository import VisitRepository
        from app.services.window_visits import VisitMember, WindowVisits, summarize_window_visits

        visit_cte, visit_params = await VisitRepository(self.db).grouping_cte(start=start_date, end=end_date)
        canonical_key = self._canonical_key_sql(taxonomy_alias=None)
        async with self.db.execute(
            f"""WITH {visit_cte}
            SELECT d.id, d.detection_time, d.camera_name, d.frigate_event, d.display_name, d.category_name,
                   d.scientific_name, d.common_name, d.taxa_id, d.visit_identity, d.visit_number,
                   d.visit_position, {canonical_key}
            FROM visit_members d""",
            visit_params,
        ) as cursor:
            rows = await cursor.fetchall()
        summary = summarize_window_visits(
            (
                VisitMember(
                    id=int(row[0]),
                    # Older rows can carry a UTC offset; every time is compared as naive UTC.
                    at=utc_naive_datetime(_parse_datetime(row[1])),
                    camera=row[2],
                    frigate_event=row[3],
                    display_name=row[4],
                    category_name=row[5],
                    scientific_name=row[6],
                    common_name=row[7],
                    taxa_id=row[8],
                    visit_key=(row[9], row[2], row[10]),
                    visit_position=int(row[11]),
                    species_key=row[12],
                )
                for row in rows
            ),
            extra_unknown_labels=extra_unknown_labels,
        )
        return WindowVisits(
            visits=summary.visits, species=merge_species_count_rows(summary.species), unknown=summary.unknown
        )

    async def get_audio_visual_match_candidates(
        self,
        *,
        start_date: datetime,
        end_date: datetime,
        scientific_names: set[str],
        maximum_end: datetime | None = None,
    ) -> list[dict]:
        """Return bounded automatic video results eligible for audio-history links."""
        normalized_names = sorted(
            {normalized for name in scientific_names if (normalized := _normalize_species_lookup_name(name))}
        )
        if not normalized_names:
            return []

        placeholders = ", ".join("?" for _ in normalized_names)
        params: list[object] = [
            start_date.isoformat(sep=" "),
            end_date.isoformat(sep=" "),
            *normalized_names,
        ]
        query = f"""SELECT frigate_event, detection_time, camera_name,
                           video_classification_label, video_classification_score
                    FROM detections
                    WHERE detection_time >= ?
                      AND detection_time <= ?
                      AND (is_hidden = 0 OR is_hidden IS NULL)
                      AND COALESCE(held_for_review, 0) = 0
                      AND (manual_tagged = 0 OR manual_tagged IS NULL)
                      AND video_classification_status = 'completed'
                      AND video_classification_label IS NOT NULL
                      AND LOWER(TRIM(video_classification_label)) IN ({placeholders})"""
        if maximum_end is not None:
            query += " AND detection_time < ?"
            params.append(serialize_storage_datetime(maximum_end))
        async with self.db.execute(query, params) as cursor:
            rows = await cursor.fetchall()
        return [
            {
                "frigate_event": row[0],
                "detection_time": row[1],
                "camera_name": row[2],
                "video_classification_label": row[3],
                "video_classification_score": row[4],
            }
            for row in rows
        ]

    async def get_audio_confirmations_count(
        self, start_date: datetime, end_date: datetime, *, public_evidence: bool = False
    ) -> int:
        """Count confirmations, with current public evidence for anonymous summaries."""
        evidence_sql, evidence_params = await public_audio_evidence_sql(self.db) if public_evidence else ("1 = 1", [])
        window_sql, window_params = _window_sql("d.detection_time", start_date, end_date, end_inclusive=True)
        async with self.db.execute(
            f"""SELECT COUNT(*) FROM detections d
               WHERE {window_sql}
               AND d.audio_confirmed = 1
               AND (d.is_hidden = 0 OR d.is_hidden IS NULL)
               AND COALESCE(d.held_for_review, 0) = 0
               AND {evidence_sql}""",
            [*window_params, *evidence_params],
        ) as cursor:
            row = await cursor.fetchone()
            return int(row[0] or 0)

    async def get_recent_by_species(
        self,
        species_name: str,
        limit: int = 5,
        include_hidden: bool = False,
        *,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> list[Detection]:
        """Get most recent detections for a species."""
        join_sql, species_condition, params = await self._canonical_species_query_parts(
            detection_alias="d",
            species_name=species_name,
        )
        bounds_sql, bounds_params = _history_bounds_sql(start_date, end_date, "d.detection_time")
        if include_hidden:
            query = f"""SELECT {DETECTION_SELECT_COLUMNS}
                   FROM detections d
                   LEFT JOIN detection_favorites f ON f.detection_id = d.id
                   {join_sql}
                   WHERE {species_condition}{bounds_sql}
                   ORDER BY d.detection_time DESC LIMIT ?"""
            params = [*params, *bounds_params, limit]
        else:
            query = f"""SELECT {DETECTION_SELECT_COLUMNS}
                   FROM detections d
                   LEFT JOIN detection_favorites f ON f.detection_id = d.id
                   {join_sql}
                   WHERE {species_condition}{bounds_sql} AND (d.is_hidden = 0 OR d.is_hidden IS NULL) AND COALESCE(d.held_for_review, 0) = 0
                   ORDER BY d.detection_time DESC LIMIT ?"""
            params = [*params, *bounds_params, limit]

        async with self.db.execute(query, params) as cursor:
            rows = await cursor.fetchall()
            return [_row_to_detection(row) for row in rows]
