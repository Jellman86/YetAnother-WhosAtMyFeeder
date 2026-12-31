import ipaddress
import json
import secrets as secrets_lib
import socket
from typing import Annotated, Any, Literal, Optional
from urllib.parse import urlsplit

import structlog
from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator
from pydantic_settings import NoDecode

from app.services.bird_model_region_resolver import normalize_bird_model_region
from app.services.garden_domestic_birds import DomesticBirdKey, normalize_domestic_birds
from app.services.visit_grouping import DEFAULT_VISIT_GAP_SECONDS, MAX_VISIT_GAP_SECONDS, MIN_VISIT_GAP_SECONDS

log = structlog.get_logger()

FrigateMissingBehavior = Literal["mark_missing", "keep", "delete"]
MediaIntegrityScanMedia = Literal["any", "clip", "snapshot"]
ExplorerView = Literal["cards", "list"]
# A 24-hour time of day, 00:00 to 23:59.
DailyTime = Annotated[str, StringConstraints(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")]


def normalize_crop_model_override(value: Any) -> str:
    normalized = str(value or "default").strip().lower()
    return normalized if normalized in {"default", "on", "off"} else "default"


def normalize_crop_source_override(value: Any) -> str:
    normalized = str(value or "default").strip().lower()
    return normalized if normalized in {"default", "standard", "high_quality"} else "default"


def normalize_crop_override_map(
    raw_value: Any,
    *,
    value_normalizer,
) -> dict[str, str]:
    if not isinstance(raw_value, dict):
        return {}
    normalized: dict[str, str] = {}
    for raw_key, raw_override in raw_value.items():
        key = str(raw_key or "").strip()
        if not key:
            continue
        normalized[key] = value_normalizer(raw_override)
    return normalized


LEGACY_DEFAULT_AI_ANALYSIS_PROMPT = """
You are an expert ornithologist and naturalist.
{frame_note}

Species identified by system: {species}
Time of detection: {time}
{weather_str}

Respond in Markdown with these exact section headings and short bullet points:
## Appearance
## Behavior
## Naturalist Note
## Seasonal Context

Keep the response concise (under 200 words). No extra sections.
{language_note}
""".strip()

DEFAULT_AI_ANALYSIS_PROMPT = """
You are an expert ornithologist and naturalist.
{frame_note}

Species identified by system: {species}
Time of detection: {time}
{weather_str}

Respond in Markdown with these exact section headings. Under each heading, write 1 short paragraph (no bullet lists):
## Appearance
## Behavior
## Naturalist Note
## Seasonal Context

Keep the response concise (under 200 words). No extra sections.
{language_note}
""".strip()

LEGACY_DEFAULT_AI_CONVERSATION_PROMPT = """
You are an expert ornithologist and naturalist. Continue a short Q&A about this detection.

Species identified by system: {species}
Previous analysis:
{analysis}

Conversation so far:
{history}

User question: {question}

Answer concisely in Markdown using the same headings as the analysis (## Appearance, ## Behavior, ## Naturalist Note, ## Seasonal Context).
If a section is not relevant, include it with a short "Not observed" bullet.
{language_note}
""".strip()

DEFAULT_AI_CONVERSATION_PROMPT = """
You are an expert ornithologist and naturalist. Continue a short Q&A about this detection.

Species identified by system: {species}
Previous analysis:
{analysis}

Conversation so far:
{history}

User question: {question}

Answer concisely in Markdown using the same headings as the analysis (## Appearance, ## Behavior, ## Naturalist Note, ## Seasonal Context).
Under each heading, write 1 short paragraph (no bullet lists). If a section is not relevant, write "Not observed."
{language_note}
""".strip()

DEFAULT_AI_CHART_PROMPT = """
You are a data analyst for bird feeder activity.
You are looking at a chart of detections over time.

Timeframe: {timeframe}
Total detections in range: {total_count}
Series shown: {series}
{weather_notes}
{sun_notes}

Respond in Markdown with these exact section headings and short bullet points:
## Overview
## Patterns
## Weather Correlations
## Notable Spikes/Dips
## Caveats

Keep it concise (under 200 words). No extra sections.
{language_note}
{notes}
""".strip()

# Default trusted proxy hosts for common reverse-proxy setups.
# These are only used when no env override or config value exists.
DEFAULT_TRUSTED_PROXY_HOSTS = [
    "yawamf-frontend",
    "nginx-rp",
    "cloudflare-tunnel",
]


def _expand_trusted_hosts(hosts: list[str]) -> list[str]:
    """Expand hostnames to IPs for ProxyHeadersMiddleware matching."""
    expanded: list[str] = []
    for host in hosts:
        if not host:
            continue
        host = host.strip()
        if not host:
            continue
        # Keep CIDR and valid IPs as-is
        try:
            if "/" in host:
                ipaddress.ip_network(host, strict=False)
                expanded.append(host)
                continue
            ipaddress.ip_address(host)
            expanded.append(host)
            continue
        except ValueError:
            pass

        # Resolve hostname to IPs
        try:
            _, _, ips = socket.gethostbyname_ex(host)
            expanded.extend(ips)
        except Exception:
            # Keep original hostname (may be used elsewhere)
            expanded.append(host)

    # De-duplicate while preserving order
    seen: set[str] = set()
    result: list[str] = []
    for host in expanded:
        if host not in seen:
            seen.add(host)
            result.append(host)
    return result


class FrigateSettings(BaseModel):
    frigate_url: str = Field(..., description="URL of the Frigate instance")
    frigate_external_url: str = Field(
        default="",
        description="Public/browser-facing base URL of the Frigate web UI (e.g. https://frigate.example.com). Used for the 'open in Frigate' links in the dashboard. Falls back to frigate_url if empty.",
    )
    frigate_auth_token: Optional[str] = Field(None, description="Optional Bearer token for Frigate proxy auth")
    main_topic: str = "frigate"
    camera: list[str] = Field(default_factory=list, description="List of cameras to monitor")
    ingest_labels: list[str] = Field(
        default_factory=lambda: ["bird"],
        description=(
            "Frigate event labels YA-WAMF acts on (#252). Add the labels your "
            "Frigate model uses for birds (e.g. duck, goose); everything here "
            "flows through the bird identification pipeline."
        ),
    )

    @field_validator("ingest_labels", mode="before")
    @classmethod
    def _normalize_ingest_labels(cls, value):
        from app.utils.frigate import normalize_ingest_labels

        return normalize_ingest_labels(value)

    clips_enabled: bool = Field(default=True, description="Enable fetching of video clips from Frigate")
    recording_clip_enabled: bool = Field(
        default=False,
        description="Enable full-visit recording clips from Frigate continuous recordings",
    )
    recording_clip_before_seconds: int = Field(
        default=30,
        ge=0,
        le=3600,
        description="Seconds of recording to include before the detection timestamp",
    )
    recording_clip_after_seconds: int = Field(
        default=90,
        ge=0,
        le=3600,
        description="Seconds of recording to include after the detection timestamp",
    )
    classification_image_source: Literal["frigate_snapshot", "recording_snapshot"] = Field(
        default="frigate_snapshot",
        description="Initial image source. Recording snapshots use a matching higher-resolution retained frame, with immediate snapshot fallback.",
    )
    recording_frame_delay_seconds: float = Field(
        default=12,
        ge=1,
        le=120,
        description="Initial recording-frame identification delay from the snapshot moment, in seconds.",
    )
    recording_frame_classification_fallback: bool = Field(
        default=True,
        description=(
            "When a detection has no snapshot/thumbnail/cached image, extract a frame "
            "from Frigate's continuous recording at the detection moment and classify "
            "that instead of dropping the detection. Requires Frigate recordings."
        ),
    )
    mqtt_server: str = "mqtt"
    mqtt_port: int = 1883
    mqtt_auth: bool = False
    mqtt_username: str = ""
    mqtt_password: str = ""
    birdnet_enabled: bool = Field(default=True, description="Enable BirdNET-Go integration")
    birdnet_url: str = Field(
        default="",
        description="Internal base URL the YA-WAMF backend uses to reach BirdNET-Go (e.g. http://birdnet-go:8080 on the docker network). Used to proxy spectrogram PNGs.",
    )
    birdnet_external_url: str = Field(
        default="",
        description="Public/browser-facing base URL of the BirdNET-Go web UI (e.g. https://birdnet.example.com). Used for the 'open in BirdNET-Go' links in the dashboard. Falls back to birdnet_url if empty.",
    )
    audio_topic: str = "birdnet/text"
    refill_topic: str = Field(
        default="",
        description="MQTT topic on which an automation records a feeder refill (#946). Empty is off.",
    )
    camera_audio_mapping: dict[str, str] = Field(
        default_factory=dict,
        description="Map Frigate camera name to BirdNET-Go sensor ID (e.g. {'front_feeder': 'front_mic'})",
    )
    camera_roles: dict[str, Literal["feeder", "nest"]] = Field(
        default_factory=dict,
        description="Per-camera role. 'feeder' (default) treats every Frigate event as a fresh visit; 'nest' deduplicates repeat detections of the same species within nest_dedupe_minutes to prevent inflation from a continuously-present nesting bird.",
    )
    garden_cameras: list[str] = Field(
        default_factory=list, description="Independent opt-in cameras for owner-reviewed animal captures"
    )
    garden_labels: list[str] = Field(
        default_factory=lambda: ["cat", "dog"], description="Supported animal labels to collect for garden review"
    )
    garden_motion_cameras: list[str] = Field(
        default_factory=list, description="Opt-in garden cameras for bounded CPU scans of retained motion recordings"
    )
    garden_motion_confidence: float = Field(
        0.5,
        ge=0.5,
        le=0.95,
        allow_inf_nan=False,
        strict=True,
        description="Minimum Cedar animal score for new motion proposals; person privacy threshold is unchanged",
    )
    garden_notifications_enabled: bool = Field(
        False, description="Opt in to Garden alerts independently of bird notifications"
    )
    garden_notifications_use_bird_channels: bool = Field(
        True,
        description=(
            "Send Garden alerts on whichever bird channels are switched on and configured. Off sends on "
            "garden_notification_channels instead. A saved config without this key follows the bird channels "
            "only when it chose no Garden channels"
        ),
    )
    garden_notification_channels: list[Literal["discord", "telegram", "pushover", "email"]] = Field(
        default_factory=list,
        max_length=4,
        description="Explicit Garden delivery channels using saved notification credentials, used while "
        "garden_notifications_use_bird_channels is off",
    )
    garden_notifications_include_photo: bool = Field(
        True,
        description="Attach the capture's saved animal crop, or its photo, to Garden alerts; text only when off "
        "or when no photo is available",
    )

    @model_validator(mode="before")
    @classmethod
    def _garden_channels_default_from_saved_choice(cls, data: object) -> object:
        # Configs saved before the bird-channel mode existed keep the channels they chose; one
        # that chose none could never send, so it now follows the bird channels.
        if isinstance(data, dict) and "garden_notifications_use_bird_channels" not in data:
            return {**data, "garden_notifications_use_bird_channels": not data.get("garden_notification_channels")}
        return data

    garden_automatic_naming: bool = Field(
        True,
        description="Confirm and name a Garden animal automatically when its species score reaches the naming threshold",
    )
    garden_naming_threshold: float = Field(
        0.8,
        ge=0.7,
        le=0.99,
        allow_inf_nan=False,
        strict=True,
        description="Minimum SpeciesNet score to name a Garden animal automatically; checks below it are dismissed and remain restorable",
    )
    garden_domestic_birds: list[DomesticBirdKey] = Field(
        default_factory=list,
        description="Domestic birds this install keeps; they are recorded as Garden animals on every camera, never as bird detections",
    )

    @field_validator("garden_motion_cameras", mode="before")
    @classmethod
    def _normalize_motion_cameras(cls, value: object) -> list[str]:
        from app.services.garden_motion_policy import normalize_motion_cameras

        return normalize_motion_cameras(value)

    @field_validator("garden_cameras", mode="before")
    @classmethod
    def _normalize_garden_cameras(cls, value: object) -> list[str]:
        from app.services.garden_capture_policy import normalize_garden_cameras

        return normalize_garden_cameras(value)

    @field_validator("garden_labels", mode="before")
    @classmethod
    def _normalize_garden_labels(cls, value: object) -> list[str]:
        from app.services.garden_capture_policy import normalize_garden_labels

        return normalize_garden_labels(value)

    @field_validator("garden_domestic_birds", mode="before")
    @classmethod
    def _normalize_garden_domestic_birds(cls, value: object) -> list[str]:
        return normalize_domestic_birds(value)

    nest_dedupe_minutes: int = Field(
        default=30,
        ge=1,
        le=720,
        description="For cameras with role='nest', collapse repeat detections of the same species within this many minutes into a single recorded detection.",
    )
    audio_buffer_hours: int = Field(
        default=24, ge=1, le=168, description="Hours to keep audio detections in buffer for correlation (1-168)"
    )
    audio_correlation_window_seconds: int = Field(
        default=300,
        ge=5,
        le=3600,
        description="Time window in seconds for audio-visual correlation (±N seconds from detection)",
    )
    audio_min_confidence: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Ignore BirdNET-Go audio detections below this confidence (0.0 stores everything)",
    )


# The live classifier lease is 30 s; the hard deadline sits just past it so a
# stuck worker is killed only after its request has already been given up.
DEFAULT_WORKER_HARD_DEADLINE_SECONDS = 35.0


# The saved selection on an install where nobody chose a model: the bundled MobileNet V2's file
# name, not a catalogue id. The model manager reads it as no choice and runs `mobilenet_v2_birds`
# from the bundled assets, and the TFLite backend opens the file by this name. Choosing a model in
# the Model manager replaces it with that model's catalogue id.
BUNDLED_CLASSIFIER_FILE = "model.tflite"


class ClassificationSettings(BaseModel):
    model: str = Field(
        default=BUNDLED_CLASSIFIER_FILE,
        description="The chosen classifier's catalogue id, or the bundled model's file name when none was chosen",
    )
    secondary_model_id: Optional[str] = Field(
        default=None,
        description="Optional second-opinion bird model id loaded on demand when requested on a capture",
    )
    secondary_model_idle_unload_seconds: int = Field(
        default=90,
        ge=-1,
        le=86400,
        strict=True,
        description="Seconds to keep the second-opinion worker loaded after a check (0 unloads immediately; -1 keeps it loaded)",
    )
    threshold: float = 0.7
    min_confidence: float = Field(
        default=0.4, ge=0.0, le=1.0, description="Minimum confidence floor (reject below this)"
    )
    bird_crop_detector_tier: Literal["fast", "accurate"] = Field(
        default="fast",
        description="Deprecated compatibility field; crop generation automatically tries accurate then fast",
    )
    bird_crop_accurate_detector: Literal["yolox_tiny", "rfdetr_nano"] = Field(
        default="yolox_tiny",
        description="Which accurate bird detector finds birds in full frames before identification",
    )
    bird_crop_inference_provider: Literal["auto", "cpu", "intel_cpu", "intel_gpu", "intel_npu", "cuda"] = Field(
        default="auto",
        description="Device preference for the accurate bird finder; unavailable choices fall back to CPU only",
    )
    bird_crop_source_priority: Literal[
        "frigate_hints_first",
        "crop_model_first",
        "crop_model_only",
        "frigate_hints_only",
    ] = Field(
        default="frigate_hints_first",
        description="Deprecated compatibility field; HQ snapshots choose the best available crop automatically",
    )
    blocked_labels: list[str] = Field(default=[], description="Labels to filter out completely (won't be saved)")
    blocked_species: list["BlockedSpeciesEntry"] = Field(
        default_factory=list,
        description="Structured blocked species entries keyed by taxonomy identity",
    )
    held_species: list["BlockedSpeciesEntry"] = Field(
        default_factory=list,
        description="Structured species entries held in Needs your call for manual review before entering history or stats",
    )
    notify_on_held_species: bool = Field(
        default=False,
        description="Allow normal detection notifications for species held for manual review",
    )
    unknown_bird_labels: list[str] = Field(
        default=["background", "Background"],
        description="Labels to relabel as 'Unknown Bird' (unidentifiable detections)",
    )
    trust_frigate_sublabel: bool = Field(
        default=True, description="Fall back to Frigate sublabel when YA-WAMF classification fails threshold"
    )
    write_frigate_sublabel: bool = Field(
        default=True, description="Write YA-WAMF species labels back to Frigate as event sublabels"
    )
    display_common_names: bool = Field(
        default=True, description="Display common names instead of scientific names when available"
    )
    scientific_name_primary: bool = Field(default=False, description="Show scientific name as the primary label in UI")
    personalized_rerank_enabled: bool = Field(
        default=False, description="Enable personalized camera/model-aware reranking from manual tags"
    )
    range_filter_enabled: bool = Field(
        default=False,
        description="Set aside automatic identifications of species eBird has never recorded in this region",
    )
    range_filter_region_level: Literal["county", "state", "country"] = Field(
        default="county",
        description="Finest eBird region the range filter uses; coarser locations use a coarser region",
    )
    # Auto Video Classification
    auto_video_classification: bool = Field(
        default=False, description="Automatically classify video clips when available"
    )
    video_classification_delay: int = Field(
        default=30, description="Seconds to wait before checking for clip (allow Frigate to finalize)"
    )
    video_classification_max_retries: int = Field(default=3, description="Max retries for clip availability")
    video_classification_retry_interval: int = Field(default=15, description="Seconds between retries")
    video_classification_max_concurrent: int = Field(
        default=1,
        ge=1,
        le=20,
        description="Legacy, ignored: video-job concurrency now follows the background worker count",
    )
    video_classification_failure_threshold: int = Field(
        default=5, ge=1, description="Failures in window to open circuit breaker"
    )
    video_classification_failure_window_minutes: int = Field(
        default=10, ge=1, description="Failure window size in minutes"
    )
    video_classification_failure_cooldown_minutes: int = Field(
        default=15, ge=1, description="Cooldown minutes when circuit breaker is open"
    )
    video_classification_timeout_seconds: int = Field(
        default=180, ge=30, description="Timeout for a single video classification run"
    )
    video_classification_stale_minutes: int = Field(
        default=15, ge=1, description="Mark pending/processing as failed after this many minutes"
    )
    video_classification_frames: int = Field(
        default=15, ge=5, le=100, description="Number of frames to sample for video classification"
    )
    strict_non_finite_output: bool = Field(
        default=True,
        description="Reject all-non-finite model output vectors and trigger runtime recovery/fallback",
    )
    inference_provider: str = Field(
        default="auto", description="Preferred inference provider: auto|cpu|cuda|intel_gpu|intel_cpu|intel_npu"
    )
    image_execution_mode: str = Field(
        default="subprocess",
        description="Image inference execution mode: subprocess|in_process",
    )
    # None derives the count from the configured concurrency (and a single
    # accelerator derives one worker); a set value is kept as written (#312).
    live_worker_count: Optional[int] = Field(
        default=None, ge=1, le=8, description="Live classifier worker process count; unset follows concurrency"
    )
    background_worker_count: Optional[int] = Field(
        default=None, ge=1, le=4, description="Background classifier worker process count; unset means one"
    )
    worker_heartbeat_timeout_seconds: float = Field(
        default=5.0, ge=0.5, le=60.0, description="Classifier worker heartbeat timeout in seconds"
    )
    # A video analysis is one long native job; a silence that means a hung
    # image worker is routine for it, and the hard deadline remains the backstop.
    video_worker_heartbeat_timeout_seconds: float = Field(
        default=30.0, ge=1.0, le=300.0, description="Video classifier worker heartbeat timeout in seconds"
    )
    worker_hard_deadline_seconds: float = Field(
        default=DEFAULT_WORKER_HARD_DEADLINE_SECONDS,
        ge=1.0,
        le=300.0,
        description="Hard deadline before killing a stuck classifier worker",
    )
    background_worker_hard_deadline_seconds: float = Field(
        default=120.0, ge=1.0, le=600.0, description="Hard deadline before killing a stuck background classifier worker"
    )
    worker_ready_timeout_seconds: float = Field(
        default=60.0,
        ge=1.0,
        le=300.0,
        description="Timeout while waiting for a classifier worker to load and report ready",
    )
    worker_restart_window_seconds: float = Field(
        default=60.0, ge=1.0, le=3600.0, description="Rolling window for classifier worker restart budget"
    )
    worker_restart_threshold: int = Field(
        default=3, ge=1, le=100, description="Restart count in window before classifier circuit breaker opens"
    )
    worker_breaker_cooldown_seconds: float = Field(
        default=60.0, ge=1.0, le=3600.0, description="Cooldown while classifier worker circuit breaker is open"
    )
    live_event_stale_drop_seconds: float = Field(
        default=30.0, ge=1.0, le=3600.0, description="Drop live events older than this before classifier admission"
    )
    live_event_coalescing_enabled: bool = Field(
        default=True, description="Coalesce duplicate live image classification requests before admission"
    )
    ai_pricing_json: str = Field(default="[]", description="JSON string containing AI pricing overrides")
    bird_model_region_override: str = Field(
        default="auto",
        description="Bird model region override: auto|eu|na",
    )
    crop_model_overrides: dict[str, str] = Field(
        default_factory=dict,
        description="Deprecated compatibility field; runtime crop policy comes from the model registry",
    )
    crop_source_overrides: dict[str, str] = Field(
        default_factory=dict,
        description="Deprecated compatibility field; runtime crop policy comes from the model registry",
    )

    # Classification output settings
    max_classification_results: int = Field(
        default=5, ge=1, le=20, description="Maximum number of top results to return from classifier"
    )

    # Wildlife/general animal model settings
    wildlife_model: str = Field(default="wildlife_model.tflite", description="Wildlife classification model file")
    wildlife_labels: str = Field(default="wildlife_labels.txt", description="Wildlife labels file")

    @field_validator("secondary_model_id", mode="before")
    @classmethod
    def validate_secondary_model_id(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        normalized = str(value).strip()
        return normalized or None

    @field_validator("inference_provider")
    @classmethod
    def validate_inference_provider(cls, v: str) -> str:
        normalized = (v or "auto").strip().lower()
        allowed = {"auto", "cpu", "cuda", "intel_gpu", "intel_cpu", "intel_npu"}
        if normalized not in allowed:
            log.warning("Invalid inference_provider in config; falling back to auto", value=v)
            return "auto"
        return normalized

    @field_validator("image_execution_mode")
    @classmethod
    def validate_image_execution_mode(cls, v: str) -> str:
        normalized = (v or "subprocess").strip().lower()
        allowed = {"in_process", "subprocess"}
        if normalized not in allowed:
            log.warning("Invalid image_execution_mode in config; falling back to subprocess", value=v)
            return "subprocess"
        return normalized

    @field_validator("bird_model_region_override")
    @classmethod
    def validate_bird_model_region_override(cls, v: str) -> str:
        normalized = normalize_bird_model_region(v)
        if normalized != (v or "auto").strip().lower():
            log.warning("Invalid bird_model_region_override in config; falling back to auto", value=v)
        return normalized

    @field_validator("crop_model_overrides", mode="before")
    @classmethod
    def validate_crop_model_overrides(cls, value: Any) -> dict[str, str]:
        return normalize_crop_override_map(value, value_normalizer=normalize_crop_model_override)

    @field_validator("crop_source_overrides", mode="before")
    @classmethod
    def validate_crop_source_overrides(cls, value: Any) -> dict[str, str]:
        return normalize_crop_override_map(value, value_normalizer=normalize_crop_source_override)


class MaintenanceSettings(BaseModel):
    retention_days: int = Field(default=0, ge=0, description="Days to keep detections (0 = unlimited)")
    cleanup_enabled: bool = Field(default=True, description="Enable automatic cleanup")
    max_concurrent: int = Field(
        default=1,
        ge=1,
        le=8,
        description="Per-kind maintenance concurrency default. Each kind (backfill, weather_backfill, video_classification, taxonomy_sync, timezone_repair, analyze_unknowns) gets this many slots unless overridden by per_kind_capacity. Different kinds no longer contend for a single global slot.",
    )
    per_kind_capacity: dict[str, int] = Field(
        default_factory=dict,
        description='Optional per-kind capacity overrides (e.g. {"video_classification": 2}). Kinds not listed use max_concurrent.',
    )
    total_max_concurrent: int = Field(
        default=3,
        ge=0,
        le=32,
        description="Overall cap on concurrent maintenance holders across all kinds (0 = unlimited). Default 3 gives ~2x headroom over steady-state load (1 continuous video_classification + occasional user-triggered kind) while preventing the 6-way pile-up that could saturate the DB pool.",
    )
    auto_delete_missing_clips: bool = Field(
        default=False, description="Auto-delete detections when the Frigate event/clip is missing"
    )
    frigate_missing_behavior: FrigateMissingBehavior = Field(
        default="mark_missing",
        description="How YA-WAMF should react when Frigate no longer has an event or retained media",
    )
    # Superseded by the `media_integrity_scan_*` fields below. Kept readable and
    # writable so an existing config, an older client and the documented
    # environment variables all keep working; the validator maps them.
    auto_purge_missing_clips: bool = Field(
        default=False, description="Deprecated: use media_integrity_scan_enabled with media='clip'"
    )
    auto_purge_missing_snapshots: bool = Field(
        default=False, description="Deprecated: use media_integrity_scan_enabled with media='snapshot'"
    )
    media_integrity_scan_enabled: bool = Field(
        default=False,
        description=(
            "Periodically ask Frigate whether it still holds each detection's event and media, "
            "and apply the configured upstream-missing behaviour"
        ),
    )
    media_integrity_scan_media: MediaIntegrityScanMedia = Field(
        default="any",
        description="Which media must be absent upstream for a detection to count as missing",
    )
    media_integrity_scan_interval_hours: int = Field(
        default=6, ge=1, le=168, description="Hours between media integrity scans"
    )
    media_integrity_scan_batch_size: int = Field(
        default=1000,
        ge=1,
        le=20000,
        description="Maximum detections re-checked against Frigate in one scan",
    )
    auto_analyze_unknowns: bool = Field(
        default=False, description="Analyze unknown detections once a day, at auto_analyze_unknowns_time"
    )
    auto_analyze_unknowns_time: DailyTime = Field(
        default="02:00",
        description="When the daily unknown analysis starts, as HH:MM in the server's time zone (TZ)",
    )

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_missing_behavior(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        normalized = dict(value)
        behavior = str(normalized.get("frigate_missing_behavior") or "").strip().lower()
        if behavior:
            normalized["frigate_missing_behavior"] = behavior
            return normalized
        if bool(normalized.get("auto_delete_missing_clips")):
            normalized["frigate_missing_behavior"] = "delete"
        else:
            normalized["frigate_missing_behavior"] = "mark_missing"
        return normalized

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_purge_flags(cls, value: Any) -> Any:
        """Carry the old per-media purge flags onto the media integrity scan.

        Someone who enabled only the clip scan keeps getting only the clip scan:
        collapsing both flags into one switch would quietly widen what counts as
        missing for them, and on `delete` that widens what gets removed.
        """
        if not isinstance(value, dict):
            return value
        normalized = dict(value)
        if "media_integrity_scan_enabled" in normalized:
            return normalized
        clips = bool(normalized.get("auto_purge_missing_clips"))
        snapshots = bool(normalized.get("auto_purge_missing_snapshots"))
        if not clips and not snapshots:
            return normalized
        normalized["media_integrity_scan_enabled"] = True
        if "media_integrity_scan_media" not in normalized:
            normalized["media_integrity_scan_media"] = (
                "any" if clips and snapshots else ("clip" if clips else "snapshot")
            )
        return normalized


class MediaCacheSettings(BaseModel):
    # Photographs, full-visit clips, previews and visit films are YA-WAMF's own record and are
    # always kept, within the retention settings below (#622). Only copies of Frigate's own
    # event clips, which Frigate already holds, stay optional.
    cache_clips: bool = Field(
        default=False, description="Keep copies of Frigate's event clips (may cause initial playback delay)"
    )
    high_quality_event_snapshots: bool = Field(
        default=False,
        description="Asynchronously replace cached event snapshots with a frame derived from the Frigate clip",
    )
    high_quality_event_snapshot_bird_crop: bool = Field(
        default=False,
        description="Deprecated compatibility field; HQ snapshots automatically attempt every available crop source",
    )
    high_quality_event_snapshot_jpeg_quality: int = Field(
        # 90 rather than 95: these are 4K frames, and on a live install 95 cost about 4 MB a
        # visit, most of all stored photographs, for little visible difference.
        default=90,
        ge=70,
        le=100,
        description="JPEG quality for derived high-quality event snapshots",
    )
    per_species_minimum: int = Field(
        default=0,
        ge=0,
        le=10000,
        description=(
            "Keep the newest N detections of each species, and their cached photographs, out of "
            "age-based cleanup (0 = off). Clips are not held by this floor."
        ),
    )
    per_species_maximum: int = Field(
        default=0,
        ge=0,
        le=10000,
        description="Maximum cached captures per species, excluding favourites (0 = unlimited). Detection history is kept.",
    )
    max_size_mb: int = Field(
        default=0,
        ge=0,
        le=1048576,
        description="Media cache budget in MiB (0 = unlimited). Oldest non-favourite media is removed; archives are excluded.",
    )
    automatic_multi_bird_scan: bool = Field(
        default=False,
        description="Automatically scan visit photos for additional birds; target-bird identification stays active",
    )
    bird_scan_mode: Literal["standard", "intensive"] = Field(
        default="intensive",
        description="Standard uses whole frames and up to 3 species crops. Intensive adds large-image tiles and up to 8 crops. Bird counts are not capped by the crop limit.",
    )
    retention_days: int = Field(
        default=0, ge=0, description="Days to keep cached media (0 = follow detection retention)"
    )
    storage_controls_migrated: bool = Field(
        default=False,
        description=(
            "Internal one-time migration marker (#622). The 'Media Cache' and 'Snapshots' switches "
            "were removed; an install that had either off had high-quality frames (and, with the "
            "cache off, full-visit clips) turned off once so its disk use does not jump. Persisted "
            "on the next save so a later choice is kept."
        ),
    )


class LocationSettings(BaseModel):
    latitude: Optional[float] = Field(None, description="Latitude for weather/sun data")
    longitude: Optional[float] = Field(None, description="Longitude for weather/sun data")
    state: Optional[str] = Field(None, description="Optional state/region for eBird export")
    country: Optional[str] = Field(None, description="Optional country for eBird export")
    automatic: bool = Field(True, description="Attempt to detect location automatically via IP")
    weather_unit_system: Literal["metric", "imperial", "british"] = Field(
        default="metric",
        description="Weather measurement unit system: metric, imperial, or british",
    )

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_temperature_unit(cls, data):
        if not isinstance(data, dict):
            return data
        migrated = dict(data)
        if "weather_unit_system" not in migrated or migrated.get("weather_unit_system") is None:
            legacy_unit = str(migrated.get("temperature_unit", "") or "").strip().lower()
            if legacy_unit == "fahrenheit":
                migrated["weather_unit_system"] = "imperial"
            elif legacy_unit == "celsius":
                migrated["weather_unit_system"] = "metric"
        return migrated

    @field_validator("weather_unit_system")
    @classmethod
    def validate_weather_unit_system(cls, v: str) -> str:
        normalized = (v or "metric").strip().lower()
        if normalized not in {"metric", "imperial", "british"}:
            log.warning("Invalid weather_unit_system in config; falling back to metric", value=v)
            return "metric"
        return normalized

    @property
    def temperature_unit(self) -> str:
        return "fahrenheit" if self.weather_unit_system == "imperial" else "celsius"

    @temperature_unit.setter
    def temperature_unit(self, value: str) -> None:
        normalized = (value or "celsius").strip().lower()
        self.weather_unit_system = "imperial" if normalized == "fahrenheit" else "metric"


class BirdWeatherSettings(BaseModel):
    enabled: bool = Field(default=False, description="Enable BirdWeather reporting")
    station_token: Optional[str] = Field(None, description="BirdWeather Station Token")


class HomeAssistantWeatherSettings(BaseModel):
    """Weather from Home Assistant's own sensors instead of the forecast API (#277).

    The weather entity is the general source; a per-category sensor override
    wins for its one reading. An unavailable sensor reads as unknown - it is
    never backfilled from a forecast and presented as measured.
    """

    enabled: bool = Field(default=False, description="Source live weather from Home Assistant")
    base_url: Optional[str] = Field(
        default=None, description="Home Assistant base URL, e.g. http://homeassistant.local:8123"
    )
    access_token: Optional[str] = Field(default=None, description="Home Assistant long-lived access token")
    weather_entity: Optional[str] = Field(
        default=None, description="Weather entity used as the general source, e.g. weather.home"
    )
    temperature_entity: Optional[str] = Field(default=None, description="Sensor overriding temperature")
    wind_speed_entity: Optional[str] = Field(default=None, description="Sensor overriding wind speed")
    wind_direction_entity: Optional[str] = Field(default=None, description="Sensor overriding wind direction (degrees)")
    cloud_cover_entity: Optional[str] = Field(default=None, description="Sensor overriding cloud cover (percent)")
    precipitation_entity: Optional[str] = Field(default=None, description="Sensor overriding precipitation")
    rain_entity: Optional[str] = Field(default=None, description="Sensor overriding rainfall")
    snowfall_entity: Optional[str] = Field(default=None, description="Sensor overriding snowfall")
    illuminance_entity: Optional[str] = Field(
        default=None, description="Illuminance sensor (lx) recorded with each detection, e.g. sensor.feeder_illuminance"
    )

    def override_entities(self) -> dict[str, str]:
        pairs = {
            "temperature": self.temperature_entity,
            "wind_speed": self.wind_speed_entity,
            "wind_direction": self.wind_direction_entity,
            "cloud_cover": self.cloud_cover_entity,
            "precipitation": self.precipitation_entity,
            "rain": self.rain_entity,
            "snowfall": self.snowfall_entity,
        }
        return {category: entity.strip() for category, entity in pairs.items() if entity and entity.strip()}

    def is_usable(self) -> bool:
        return bool(self.enabled and (self.base_url or "").strip() and (self.access_token or "").strip())

    def has_weather_source(self) -> bool:
        """Whether anything is named to supply weather, as distinct from the light level alone."""
        return bool((self.weather_entity or "").strip() or self.override_entities())


class EbirdSettings(BaseModel):
    enabled: bool = Field(default=False, description="Enable eBird enrichment")
    api_key: Optional[str] = Field(default=None, description="eBird API key")
    default_radius_km: int = Field(default=25, ge=1, le=50, description="Default search radius in km (1-50)")
    default_days_back: int = Field(default=14, ge=1, le=30, description="Days back for recent observations (1-30)")
    max_results: int = Field(default=25, ge=1, le=200, description="Maximum results to return")
    locale: str = Field(default="en", description="Locale for species common names")


class InaturalistSettings(BaseModel):
    enabled: bool = Field(default=False, description="Enable iNaturalist submissions")
    client_id: Optional[str] = Field(default=None, description="iNaturalist OAuth Client ID")
    client_secret: Optional[str] = Field(default=None, description="iNaturalist OAuth Client Secret")
    default_latitude: Optional[float] = Field(default=None, description="Default latitude for submissions")
    default_longitude: Optional[float] = Field(default=None, description="Default longitude for submissions")
    default_place_guess: Optional[str] = Field(default=None, description="Default place guess for submissions")


class EnrichmentSettings(BaseModel):
    mode: str = Field(default="per_enrichment", description="Enrichment source mode: single or per_enrichment")
    single_provider: str = Field(default="wikipedia", description="Provider used when mode=single")
    summary_source: str = Field(default="wikipedia", description="Provider for summaries/description")
    taxonomy_source: str = Field(default="inaturalist", description="Provider for taxonomy/common names")
    sightings_source: str = Field(default="disabled", description="Provider for nearby sightings")
    seasonality_source: str = Field(default="disabled", description="Provider for seasonality")
    rarity_source: str = Field(default="disabled", description="Provider for rarity indicators")
    links_sources: list[str] = Field(default=["wikipedia", "inaturalist"], description="Providers for external links")


class BlockedSpeciesEntry(BaseModel):
    scientific_name: Optional[str] = Field(default=None, description="Canonical scientific name")
    common_name: Optional[str] = Field(default=None, description="Common name used for display")
    taxa_id: Optional[int] = Field(default=None, description="Canonical taxonomy id")

    @field_validator("scientific_name", "common_name", mode="before")
    @classmethod
    def _normalize_name(cls, value: Any) -> Optional[str]:
        text = str(value or "").strip()
        return text or None

    @field_validator("taxa_id", mode="before")
    @classmethod
    def _normalize_taxa_id(cls, value: Any) -> Optional[int]:
        if value in (None, ""):
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @model_validator(mode="after")
    def _require_identity(self) -> "BlockedSpeciesEntry":
        if self.taxa_id is None and not self.scientific_name and not self.common_name:
            raise ValueError("blocked species entry requires at least one identity field")
        return self

    @model_validator(mode="after")
    def _drop_copied_scientific_name(self) -> "BlockedSpeciesEntry":
        # A failed lookup once returned the searched text as the scientific name, so blocks were
        # saved with the same text in both fields and no taxon id (#1166). That names nothing. The
        # text stays as the common name, which still blocks it; cleaning on every read covers a
        # saved config, an older open tab saving it back, and Block this species alike.
        if (
            self.taxa_id is None
            and self.scientific_name
            and self.common_name
            and self.scientific_name.casefold() == self.common_name.casefold()
        ):
            self.scientific_name = None
        return self


def normalize_blocked_species_entries(raw_value: Any) -> list["BlockedSpeciesEntry"]:
    if not isinstance(raw_value, list):
        return []

    normalized: list[BlockedSpeciesEntry] = []
    for raw_entry in raw_value:
        try:
            entry = (
                raw_entry
                if isinstance(raw_entry, BlockedSpeciesEntry)
                else BlockedSpeciesEntry.model_validate(raw_entry)
            )
        except Exception:
            continue
        normalized.append(entry)
    return normalized


DEFAULT_LLM_MODEL = "gemini-3.1-flash-lite"


class LLMSettings(BaseModel):
    enabled: bool = Field(default=False, description="Enable LLM integration")
    provider: str = Field(default="gemini", description="AI provider (gemini, openai, claude, openrouter)")
    api_key: Optional[str] = Field(default=None, description="API Key for the provider")
    model: str = Field(default=DEFAULT_LLM_MODEL, description="Model name to use")
    analysis_prompt_template: str = Field(
        default=DEFAULT_AI_ANALYSIS_PROMPT, description="Prompt template for detection analysis"
    )
    conversation_prompt_template: str = Field(
        default=DEFAULT_AI_CONVERSATION_PROMPT, description="Prompt template for follow-up conversation"
    )
    chart_prompt_template: str = Field(
        default=DEFAULT_AI_CHART_PROMPT, description="Prompt template for chart analysis"
    )


# The telemetry and update service. It moved off workers.dev, which some networks block by name
# (#1248); the old address still reaches the same worker, so a saved one moves on load.
TELEMETRY_SERVICE = "https://yawamf-telemetry.pownet.uk"
_RETIRED_TELEMETRY_SERVICE = "https://yawamf-telemetry.ya-wamf.workers.dev"


def telemetry_service_url(address: str | None) -> str | None:
    """The same path on the current service when the address is on the retired host, else unchanged."""
    if not address:
        return address
    try:
        parts = urlsplit(address)
    except ValueError:
        # A saved address can be malformed. Leave it for the request to handle so startup can continue.
        return address
    if f"{parts.scheme}://{parts.netloc}" != _RETIRED_TELEMETRY_SERVICE:
        return address
    return TELEMETRY_SERVICE + address[len(_RETIRED_TELEMETRY_SERVICE) :]


class TelemetrySettings(BaseModel):
    enabled: bool = Field(default=False, description="Enable anonymous usage statistics")
    url: Optional[str] = Field(default=f"{TELEMETRY_SERVICE}/heartbeat", description="Telemetry endpoint URL")
    installation_id: Optional[str] = Field(default=None, description="Unique anonymous installation ID")
    health_enabled: bool = Field(default=False, description="Enable anonymous health issue diagnostics")
    health_url: Optional[str] = Field(
        default=f"{TELEMETRY_SERVICE}/health-issues",
        description="Health issue diagnostics endpoint URL",
    )
    stats_url: Optional[str] = Field(
        default=f"{TELEMETRY_SERVICE}/stats/summary",
        description=(
            "Endpoint returning anonymous aggregate install counts for the About page. "
            "A plain GET with no payload; honours the same opt-out as the update check."
        ),
    )
    version_url: Optional[str] = Field(
        default=f"{TELEMETRY_SERVICE}/version",
        description=(
            "Endpoint returning the latest published YA-WAMF version for the in-app update prompt. "
            "A plain GET with no telemetry payload; the worker fetches and edge-caches it from GitHub."
        ),
    )


class DiscordSettings(BaseModel):
    enabled: bool = Field(default=False, description="Enable Discord notifications")
    webhook_url: Optional[str] = Field(default=None, description="Discord Webhook URL")
    username: str = Field(default="YA-WAMF", description="Username for the bot")
    include_snapshot: bool = Field(default=True, description="Include snapshot image")


class PushoverSettings(BaseModel):
    enabled: bool = Field(default=False, description="Enable Pushover notifications")
    user_key: Optional[str] = Field(default=None, description="Pushover User Key")
    api_token: Optional[str] = Field(default=None, description="Pushover API Token")
    priority: int = Field(default=0, ge=-2, le=2, description="Notification priority (-2 to 2)")
    device: Optional[str] = Field(
        default=None, description="Target device name(s), comma-separated. Leave blank to send to all devices."
    )
    include_snapshot: bool = Field(default=True, description="Include snapshot image")


class TelegramSettings(BaseModel):
    enabled: bool = Field(default=False, description="Enable Telegram notifications")
    bot_token: Optional[str] = Field(default=None, description="Telegram Bot Token")
    chat_id: Optional[str] = Field(default=None, description="Telegram Chat ID")
    include_snapshot: bool = Field(default=True, description="Include snapshot image")


class EmailSettings(BaseModel):
    enabled: bool = Field(default=False, description="Enable Email notifications")
    only_on_end: bool = Field(default=False, description="Only send email notifications on Frigate MQTT end events")
    # OAuth2 Settings
    use_oauth: bool = Field(default=False, description="Use OAuth2 authentication (Gmail/Outlook)")
    oauth_provider: Optional[str] = Field(default=None, description="OAuth provider: 'gmail' or 'outlook'")
    gmail_client_id: Optional[str] = Field(default=None, description="Gmail OAuth Client ID")
    gmail_client_secret: Optional[str] = Field(default=None, description="Gmail OAuth Client Secret")
    outlook_client_id: Optional[str] = Field(default=None, description="Outlook OAuth Client ID")
    outlook_client_secret: Optional[str] = Field(default=None, description="Outlook OAuth Client Secret")
    # Traditional SMTP Settings
    smtp_host: Optional[str] = Field(default=None, description="SMTP server hostname")
    smtp_port: int = Field(default=587, description="SMTP server port")
    smtp_username: Optional[str] = Field(default=None, description="SMTP username")
    smtp_password: Optional[str] = Field(default=None, description="SMTP password")
    smtp_use_tls: bool = Field(default=True, description="Use TLS for SMTP connection")
    # Email Settings
    from_email: Optional[str] = Field(default=None, description="Sender email address")
    to_email: Optional[str] = Field(default=None, description="Recipient email address")
    include_snapshot: bool = Field(default=True, description="Include bird snapshot image")
    dashboard_url: Optional[str] = Field(default=None, description="Dashboard URL for email links")


class NotificationFilterSettings(BaseModel):
    species_mode: Literal["none", "blacklist", "whitelist"] = Field(
        default="none",
        description="Species notification filter mode: none, blacklist, or whitelist",
    )
    species_whitelist: list[str] = Field(default=[], description="Only notify for these species (empty = all)")
    species_whitelist_structured: list["BlockedSpeciesEntry"] = Field(
        default_factory=list,
        description="Structured allow-list species entries keyed by taxonomy identity",
    )
    species_blacklist_structured: list["BlockedSpeciesEntry"] = Field(
        default_factory=list,
        description="Structured deny-list species entries keyed by taxonomy identity",
    )
    min_confidence: float = Field(default=0.7, description="Minimum confidence to trigger notification")
    audio_confirmed_only: bool = Field(default=False, description="Only notify if audio confirmed")
    camera_filters: dict[str, dict] = Field(default={}, description="Per-camera overrides")


class NotificationSettings(BaseModel):
    discord: DiscordSettings = DiscordSettings()
    pushover: PushoverSettings = PushoverSettings()
    telegram: TelegramSettings = TelegramSettings()
    email: EmailSettings = EmailSettings()
    filters: NotificationFilterSettings = NotificationFilterSettings()
    notification_language: str = Field(
        default="en", description="Language for notifications (en, es, fr, de, ja, ru, pt, it)"
    )
    instance_url: Optional[str] = Field(
        default=None,
        description="Public address of this install; notifications link back to the detection here",
    )
    link_target: Literal["yawamf", "frigate"] = Field(
        default="yawamf",
        description="Where a notification link opens: this install's Detections page, or the tracked object in Frigate",
    )
    mode: str = Field(default="standard", description="Notification mode: silent, final, standard, realtime, custom")
    notify_on_insert: bool = Field(default=True, description="Notify on new detection insert")
    notify_on_update: bool = Field(default=False, description="Notify on detection updates")
    delay_until_video: bool = Field(
        default=False, description="Delay notifications until video analysis completes (if enabled)"
    )
    video_fallback_timeout: int = Field(
        default=45, description="Seconds to wait for video before falling back to snapshot notification"
    )
    notification_cooldown_minutes: int = Field(
        default=0, description="Global cooldown between notifications in minutes (0 = disabled)"
    )
    camera_offline_enabled: bool = Field(
        default=False,
        description="Notify through enabled channels when Frigate stops receiving frames from a camera",
    )
    camera_offline_grace_seconds: int = Field(
        default=120,
        ge=30,
        le=3600,
        strict=True,
        description="Seconds a camera must stay offline continuously before sending an alert",
    )
    camera_offline_notify_recovery: bool = Field(
        default=True,
        description="Also send a notification when a previously offline camera comes back online",
    )


class VisitSettings(BaseModel):
    """How captures are grouped into visits, for birds and Garden animals alike.

    Its own section because the visit rule is not owned by naming, display or upkeep: every
    count of visits, live and in statistics, follows it.
    """

    gap_seconds: int = Field(
        default=DEFAULT_VISIT_GAP_SECONDS,
        ge=MIN_VISIT_GAP_SECONDS,
        le=MAX_VISIT_GAP_SECONDS,
        description=("Captures of one species on one camera no more than this many seconds apart count as one visit"),
    )


class AccessibilitySettings(BaseModel):
    high_contrast: bool = Field(default=False, description="Enable high contrast mode")
    dyslexia_font: bool = Field(default=False, description="Enable dyslexia-friendly font")
    reduced_motion: bool = Field(default=False, description="Reduce motion/animations")
    live_announcements: bool = Field(default=True, description="Enable screen reader live announcements")


class AppearanceSettings(BaseModel):
    explorer_view: ExplorerView = Field(
        default="cards",
        description=(
            "How the Explorer lists detections: 'cards' shows a snapshot per detection, "
            "'list' shows one compact row each, ordered so times line up for scanning"
        ),
    )
    # Mirrors the frontend font themes. Email clients may fall back to system fonts.
    font_theme: str = Field(default="classic", description="UI font theme: default, clean, studio, classic, compact")
    color_theme: str = Field(default="bluetit", description="UI color theme: default, bluetit")
    color_theme_default_migrated: bool = Field(
        default=False,
        description=(
            "Internal one-time migration marker. The colour theme default changed "
            "from 'default' (teal) to 'bluetit'; legacy configs persisted the old "
            "default even when unchosen. Once set, a deliberate later 'default' "
            "selection is preserved and never re-migrated."
        ),
    )


class SystemSettings(BaseModel):
    """System-level performance and resource settings"""

    broadcaster_max_queue_size: int = Field(
        default=100, ge=10, le=1000, description="Maximum SSE message queue size per subscriber"
    )
    broadcaster_max_consecutive_full: int = Field(
        default=10, ge=1, le=100, description="Remove subscriber after this many consecutive backpressure failures"
    )
    trusted_proxy_hosts: list[str] = Field(
        default_factory=lambda: DEFAULT_TRUSTED_PROXY_HOSTS.copy(),
        description="Trusted proxy hosts for X-Forwarded-* headers",
    )
    debug_ui_enabled: bool = Field(default=False, description="Expose debug UI sections in the web app")
    beta_garden_animals: bool = Field(
        default=False,
        description="Beta: collect and review non-bird garden visitors. Off unless the owner turns it on.",
    )
    update_check_enabled: bool = Field(
        default=True,
        description=(
            "Periodically check for a newer YA-WAMF release and show an in-app update prompt. "
            "Makes an anonymous, payload-free request to the project's telemetry service (cached); "
            "the About page's install count is read from the same service under the same switch. "
            "Disable to stop both."
        ),
    )


class AuthSettings(BaseModel):
    """Authentication configuration."""

    initial_setup_complete: bool = Field(
        default=False, description="Whether the first-run setup wizard has been completed"
    )
    enabled: bool = Field(
        default=False,
        description="Require authentication for full access (disabled by default for backward compatibility)",
    )
    username: str = Field(default="admin", description="Admin username")
    password_hash: Optional[str] = Field(
        default=None, description="Bcrypt hashed password (set via Settings UI or auth/initial-setup endpoint)"
    )
    session_secret: str = Field(
        default_factory=lambda: secrets_lib.token_urlsafe(32), description="Secret key for JWT tokens (auto-generated)"
    )
    oauth_token_secret: Optional[str] = Field(
        default=None,
        description="Secret key for encrypting persisted OAuth tokens; falls back to session_secret if unset",
    )
    session_version: int = Field(default=0, ge=0, description="Persisted login revocation generation")
    session_expiry_hours: int = Field(
        default=168,  # 7 days
        ge=1,
        le=720,  # 30 days max
        description="Session token validity in hours",
    )
    recovery_email: Optional[str] = Field(
        default=None,
        description="Owner recovery email address used for self-service password reset links",
    )
    sso_google_enabled: bool = Field(
        default=False,
        description="Enable opt-in Google OAuth2 owner sign-in",
    )
    sso_google_client_id: Optional[str] = Field(
        default=None,
        description="Google OAuth2 client ID for owner sign-in",
    )
    sso_google_client_secret: Optional[str] = Field(
        default=None,
        description="Google OAuth2 client secret for owner sign-in",
    )
    sso_google_allowed_identities: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        description="Verified Google emails or subject IDs (sub:...) permitted to sign in as owner",
    )
    sso_github_enabled: bool = Field(
        default=False,
        description="Enable opt-in GitHub OAuth2 owner sign-in",
    )
    sso_github_client_id: Optional[str] = Field(
        default=None,
        description="GitHub OAuth2 client ID for owner sign-in",
    )
    sso_github_client_secret: Optional[str] = Field(
        default=None,
        description="GitHub OAuth2 client secret for owner sign-in",
    )
    sso_github_allowed_identities: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        description="Verified GitHub emails or numeric user IDs (id:...) permitted to sign in as owner",
    )
    sso_oidc_enabled: bool = Field(
        default=False,
        description="Enable opt-in generic OpenID Connect (OIDC) owner sign-in",
    )
    sso_oidc_display_name: str = Field(
        default="OpenID Connect",
        description="Custom sign-in button label for the OpenID Connect provider",
    )
    sso_oidc_issuer_url: Optional[str] = Field(
        default=None,
        description="OpenID Connect issuer URL for discovery and token verification",
    )
    sso_oidc_client_id: Optional[str] = Field(
        default=None,
        description="OpenID Connect client ID for owner sign-in",
    )
    sso_oidc_client_secret: Optional[str] = Field(
        default=None,
        description="Optional OpenID Connect client secret for confidential clients",
    )
    sso_oidc_scopes: str = Field(
        default="openid email profile",
        description="Space-separated OpenID Connect scopes including openid",
    )
    sso_oidc_group_claim: str = Field(
        default="groups",
        description="Claim name checked for group:<name> allowed identities",
    )
    sso_oidc_allowed_identities: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        description="Verified emails, subject IDs (sub:...), or groups (group:...) permitted to sign in as owner",
    )

    @field_validator(
        "sso_google_allowed_identities",
        "sso_github_allowed_identities",
        "sso_oidc_allowed_identities",
        mode="before",
    )
    @classmethod
    def _coerce_sso_identity_list(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return []
            if text.startswith("["):
                try:
                    parsed = json.loads(text)
                    if isinstance(parsed, list):
                        return [str(item).strip() for item in parsed if str(item).strip()]
                except json.JSONDecodeError:
                    pass
            return [part.strip() for part in text.split(",") if part.strip()]
        if isinstance(value, (list, tuple, set)):
            return [str(item).strip() for item in value if str(item).strip()]
        return []


class PublicAccessSettings(BaseModel):
    """Public/guest access configuration."""

    enabled: bool = Field(default=False, description="Allow unauthenticated public access to view detections")
    show_camera_names: bool = Field(default=True, description="Show camera names to public visitors")
    # Per-medium switches (#291): audio previously had no control at all.
    show_audio: bool = Field(
        default=True, description="Show BirdNET audio detections and spectrograms to public visitors"
    )
    show_snapshots: bool = Field(default=True, description="Show detection snapshots and thumbnails to public visitors")
    show_clips: bool = Field(default=True, description="Show video clips to public visitors")
    # Approximate by default: the person doxxed by an exact location is the
    # person who never found this setting.
    location_precision: Literal["approximate", "exact"] = Field(
        default="approximate",
        description="How precisely guest-facing features may use the configured location",
    )
    show_ai_conversation: bool = Field(
        default=False, description="Allow public visitors to view AI conversation threads"
    )
    allow_clip_downloads: bool = Field(default=False, description="Allow public visitors to download clip files")
    historical_days_mode: str = Field(default="retention", description="History window mode: retention or custom")
    show_historical_days: int = Field(
        default=7, ge=0, le=365, description="Days of historical data visible to public (0 = live only)"
    )
    media_days_mode: str = Field(default="retention", description="Media window mode: retention or custom")
    media_historical_days: int = Field(
        default=7, ge=0, le=365, description="Days of media (snapshots/clips) visible to public (0 = live only)"
    )
    rate_limit_per_minute: int = Field(default=30, ge=1, le=100, description="API calls per minute for public users")
    external_base_url: Optional[str] = Field(
        default=None, description="Public-facing base URL used when generating share links"
    )
