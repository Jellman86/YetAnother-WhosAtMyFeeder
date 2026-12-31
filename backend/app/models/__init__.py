from app.models.classification_evidence import ClassificationEvidence
from app.services.reading_agreement import ReadingAgreement
from pydantic import (
    BaseModel,
    Field,
    PrivateAttr,
    SerializerFunctionWrapHandler,
    computed_field,
    field_serializer,
    field_validator,
    model_serializer,
)
from datetime import date, datetime
from urllib.parse import urlparse
from typing import Literal
from app.utils.api_datetime import serialize_api_datetime
from app.utils.reference_images import bounded_reference_thumbnail
from app.utils.reference_text import reference_plain_text

# What Frigate answered when YA-WAMF asked about one event. Only `not_found` is evidence
# that the event is gone; the rest are a question that went unanswered.
FrigateEventCheck = Literal["found", "not_found", "unreachable", "timed_out", "unauthorized", "failed", "not_checked"]


class OAuthAuthorizeResponse(BaseModel):
    """Redirect target returned when starting an OAuth authorization flow."""

    authorization_url: str
    state: str | None = None


class MessageResponse(BaseModel):
    """Generic single-message result for actions with no structured payload."""

    message: str


class APIModel(BaseModel):
    @field_serializer(
        "detection_time",
        "video_classification_timestamp",
        "ai_analysis_timestamp",
        "frigate_missing_since",
        "frigate_last_checked_at",
        "first_seen",
        "last_seen",
        "cached_at",
        "start_time",
        "end_time",
        check_fields=False,
        when_used="json",
    )
    def _serialize_datetime_fields(self, value: datetime | None) -> str | None:
        return serialize_api_datetime(value)


class ClassificationReading(BaseModel):
    """One reading of a capture, named as the visit itself is named."""

    label: str = Field(..., description="The label the model gave, as stored")
    scientific_name: str | None = Field(None, description="Catalogue scientific name, when the label resolves")
    common_name: str | None = Field(
        None, description="Catalogue name in the reader's language; for the snapshot, its stored name otherwise"
    )
    score: float


class Detection(APIModel):
    id: int | None = None
    detection_time: datetime
    detection_index: int
    score: float
    display_name: str
    category_name: str
    frigate_event: str
    observation_source: str = "frigate"
    camera_name: str
    is_hidden: bool = False
    held_for_review: bool = False
    is_favorite: bool = False
    # The favourite's archive, derived from per-asset states (#178); None when not a favourite.
    archive_state: str | None = None
    frigate_score: float | None = None
    sub_label: str | None = None
    manual_tagged: bool = False
    classification_input: ClassificationEvidence | None = None
    initial_classification_input: ClassificationEvidence | None = None
    # Audio correlation fields
    audio_confirmed: bool = False
    audio_species: str | None = None
    audio_score: float | None = None
    audio_context_species: list[str] | None = None
    # Weather fields
    temperature: float | None = None
    weather_condition: str | None = None
    weather_cloud_cover: float | None = None
    weather_wind_speed: float | None = None
    weather_wind_direction: float | None = None
    weather_precipitation: float | None = None
    weather_rain: float | None = None
    weather_snowfall: float | None = None
    # Measured light level in lx from a Home Assistant sensor; null when none was measured.
    illuminance_lux: float | None = None
    # Taxonomy fields
    scientific_name: str | None = None
    common_name: str | None = None
    taxa_id: int | None = None
    # The species catalogue's opaque identity, the one a visit is grouped by.
    species_id: int | None = None
    # Owner-only provenance for the classifier that produced the stored primary name (#1216).
    model_id: str | None = None
    model_name: str | None = None
    model_artifact_id: int | None = None
    model_output_index: int | None = None
    frigate_status: str = "present"
    frigate_missing_since: datetime | None = None
    frigate_last_checked_at: datetime | None = None
    frigate_last_error: str | None = None
    # Video classification fields
    video_classification_score: float | None = None
    video_classification_label: str | None = None
    video_classification_timestamp: datetime | None = None
    video_classification_status: str | None = None
    video_classification_error: str | None = None
    video_classification_provider: str | None = None
    video_classification_backend: str | None = None
    video_classification_model_id: str | None = None
    video_classification_model_name: str | None = None
    video_classification_input_source: str | None = None
    video_classification_diagnostics: dict[str, object] | None = None
    # Owner-only: whether the snapshot and video readings name the same bird, None when never
    # compared (#804). video_reading is populated whenever a video label is present (#1302);
    # snapshot_reading is populated when the two readings disagree.
    reading_agreement: ReadingAgreement | None = None
    snapshot_reading: ClassificationReading | None = None
    video_reading: ClassificationReading | None = None
    # AI naturalist analysis fields
    ai_analysis: str | None = None
    ai_analysis_timestamp: datetime | None = None

    @model_serializer(mode="wrap")
    def _serialize_reading_evidence(self, handler: SerializerFunctionWrapHandler):
        data = handler(self)
        for field in ("reading_agreement", "snapshot_reading", "video_reading"):
            if field not in self.model_fields_set:
                data.pop(field, None)
        return data


class BirdSpeciesCount(BaseModel):
    species: str = Field(..., description="The stored label, usually the classifier's scientific name")
    count: int
    common_name: str | None = Field(
        None, description="Catalogue name in the reader's language, when the label resolves"
    )
    scientific_name: str | None = Field(None, description="Catalogue scientific name, when the label resolves")
    species_id: int | None = Field(
        None, description="Catalogue species id, when the label resolves; compare it with a capture's species_id"
    )


class DetectionBirdSummary(BaseModel):
    """Localized birds stored for one capture: owner decisions, not unique individuals.

    Owner-only. Null means no observation evidence is stored, which is not a measured zero.
    """

    counted: int
    unknown: int
    excluded: int
    species: list[BirdSpeciesCount]
    hint_only: bool


class DetectionResponse(Detection):
    video_result_blocked: bool = Field(default=False, exclude_if=lambda blocked: not blocked)
    has_clip: bool = False  # Clip availability from Frigate
    has_snapshot: bool = True  # Snapshot availability from Frigate
    has_frigate_event: bool = True  # Event still exists in Frigate
    # What Frigate answered when asked about the event. Only `not_found` means it is gone;
    # `has_frigate_event` is also false when Frigate could not be asked.
    frigate_event_check: FrigateEventCheck = "not_checked"
    observation_notes: str | None = None
    observation_latitude: float | None = None
    observation_longitude: float | None = None
    observation_location_source: str | None = None
    bird_summary: DetectionBirdSummary | None = None


class DetectionListItemResponse(APIModel):
    classification_input: ClassificationEvidence | None = None
    manual_tagged: bool = False
    id: int | None = None
    detection_time: datetime
    detection_index: int
    score: float
    display_name: str
    category_name: str
    camera_name: str
    frigate_event: str
    observation_source: str = "frigate"
    is_hidden: bool = False
    held_for_review: bool = False
    is_favorite: bool = False
    # The favourite's archive, derived from per-asset states (#178); None when not a favourite.
    archive_state: str | None = None
    has_clip: bool = False
    has_snapshot: bool = True
    has_frigate_event: bool = True
    frigate_event_check: FrigateEventCheck = "not_checked"
    audio_species: str | None = None
    audio_score: float | None = None
    audio_confirmed: bool = False
    audio_context_species: list[str] | None = None
    observation_notes: str | None = None
    observation_latitude: float | None = None
    observation_longitude: float | None = None
    observation_location_source: str | None = None
    bird_summary: DetectionBirdSummary | None = None


class DetectionVisitResponse(APIModel):
    visit_id: str
    start_time: datetime
    end_time: datetime
    capture_count: int
    best_score: float
    needs_review: bool
    audio_confirmed: bool
    owner_confirmed: bool = False
    representative: DetectionResponse
    latest: DetectionResponse
    peak_capture: DetectionResponse | None = None


class DetectionVisitsResponse(BaseModel):
    visits: list[DetectionVisitResponse]
    total: int
    #: Every capture the `total` matching visits hold, read with them, so never fewer than `total`.
    capture_total: int
    gap_seconds: int


class VisitCapturesResponse(BaseModel):
    captures: list[DetectionResponse]
    total: int


class FrigateEvent(APIModel):
    id: str
    camera: str
    label: str
    start_time: float
    top_score: float | None = None
    false_positive: bool | None = None


# Species detail models
class CameraStats(APIModel):
    camera_name: str
    count: int
    percentage: float


class DailyTotalsCoverage(BaseModel):
    """How far back a chart's counts come from sealed daily totals instead of stored captures (#949).

    `totals_through` is the last such day (null when the chart reads only stored captures).
    `partial` is true when some of those days were sealed after older captures were already
    removed, before daily totals were kept; `complete_from` is then the first day whose total is
    whole, if any.
    """

    totals_through: date | None = None
    complete_from: date | None = None
    partial: bool = False


class SpeciesStats(APIModel):
    species_name: str
    scientific_name: str | None = None
    common_name: str | None = None
    taxa_id: int | None = None
    total_sightings: int
    first_seen: datetime | None
    last_seen: datetime | None
    cameras: list[CameraStats]
    hourly_distribution: list[int]  # 24 elements (0-23 hours)
    daily_distribution: list[int]  # 7 elements (0=Sunday, 6=Saturday)
    monthly_distribution: list[int]  # 12 elements (1-12 months)
    avg_confidence: float
    max_confidence: float
    min_confidence: float
    recent_sightings: list[Detection]
    # The first day this species is counted on, from stored captures or sealed daily totals.
    history_first_day: date | None = None
    daily_totals: DailyTotalsCoverage = Field(default_factory=DailyTotalsCoverage)


class SpeciesInfo(APIModel):
    title: str
    description: str | None = None
    extract: str | None = None
    thumbnail_url: str | None = None
    wikipedia_url: str | None = None
    source: str | None = None
    source_url: str | None = None
    summary_source: str | None = None
    summary_source_url: str | None = None
    scientific_name: str | None = None
    conservation_status: str | None = None
    taxa_id: int | None = None
    cached_at: datetime | None = None
    # The description was accepted as this taxon's when it was fetched. Kept with the cached row,
    # never sent: a client is shown a description or none.
    _identity_checked: bool = PrivateAttr(default=False)

    @computed_field(
        description="The language the description is written in, when its source says: a Wikipedia edition's code such as `en`. It can differ from the language asked for."
    )
    @property
    def summary_language(self) -> str | None:
        """Read from the summary's own address, so a cached row says it too, with nothing more stored."""
        if not self.extract or (self.summary_source or "").casefold() != "wikipedia":
            return None
        host = (urlparse(self.summary_source_url or "").hostname or "").casefold()
        edition, _, site = host.partition(".")
        return edition if site == "wikipedia.org" and edition.replace("-", "").isalpha() else None

    @property
    def identity_checked(self) -> bool:
        return self._identity_checked

    def mark_identity_checked(self, checked: bool = True) -> None:
        self._identity_checked = checked

    @field_validator("extract", "description")
    @classmethod
    def readable_reference_text(cls, value: str | None) -> str | None:
        return reference_plain_text(value)

    @field_validator("thumbnail_url")
    @classmethod
    def bound_reference_photo(cls, value: str | None) -> str | None:
        return bounded_reference_thumbnail(value)


class SpeciesRangeMap(APIModel):
    status: str
    taxon_key: int | None = None
    map_tile_url: str | None = None
    source: str | None = None
    source_url: str | None = None
    message: str | None = None


class SpeciesCountItem(APIModel):
    """One row of the species leaderboard/list with rolling-window metrics."""

    species: str
    count: int
    scientific_name: str | None = None
    common_name: str | None = None
    taxa_id: int | None = None
    first_seen: datetime | None = None
    last_seen: datetime | None = None
    avg_confidence: float | None = None
    max_confidence: float | None = None
    min_confidence: float | None = None
    camera_count: int | None = None
    count_1d: int = 0
    count_7d: int = 0
    count_30d: int = 0
    days_seen_14d: int = 0
    days_seen_30d: int = 0
    trend_delta: int = 0
    trend_percent: float = 0.0


class SpeciesSearchResult(BaseModel):
    """One taxonomy match returned by the species search / manual-tag picker."""

    id: str
    display_name: str
    scientific_name: str | None = None
    common_name: str | None = None
    taxa_id: int | None = None
    canonical_common_name: str | None = Field(
        default=None,
        description=(
            "The common name the taxonomy cache holds for the species, the same in every interface "
            "language. `common_name` is in the reader's language; a saved entry keeps this one, so "
            "a list saved from different languages names each species one way."
        ),
    )
