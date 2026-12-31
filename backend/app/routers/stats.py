from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import Field
import os
import asyncio
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Awaitable, Callable, List, Optional, Literal
from collections import Counter
from app.database import get_db
from app.repositories.audio_history_repository import AudioHistoryRepository
from app.repositories.daily_totals_repository import DailyTotalsRepository
from app.repositories.detection_repository import DetectionRepository
from app.repositories.bird_observation_repository import BirdObservationRepository
from app.repositories.feeder_refill_repository import FeederRefillRepository
from app.repositories.health_repository import HealthRepository
from app.services.uptime import HEARTBEAT_INTERVAL_MINUTES, build_uptime_window
from app.services.weekday_hour_grid import weekday_hour_grid
from app.models import APIModel, DailyTotalsCoverage, DetectionResponse
from app.models.feeder_refill import StoredRefill
from app.config import settings
from app.services.accelerator_telemetry import DrmProbeSnapshot
from app.services.host_facts import collect_host_facts
from app.services.system_telemetry import process_load_sampler, system_telemetry_history, system_telemetry_sampler
from app.services.owner_species_names import load_manual_common_name_overrides
from app.services.detection_presenter import (
    present_names,
    resolve_local_localized_names,
    summary_detection_fields,
)
from app.services.daily_summary_cache import daily_summary_cache, daily_summary_cache_enabled
from app.services.taxonomy.taxonomy_service import taxonomy_service
from app.services.weather_service import weather_service
from app.auth import AuthContext, require_owner
from app.auth import get_auth_context_with_legacy
from app.ratelimit import daily_summary_rate_limit, guest_rate_limit
from app.utils.language import get_user_language
from app.utils.public_access import (
    hide_public_audio_fields,
    refresh_public_audio_fields,
    public_events_window,
    public_event_query_bounds,
    effective_public_events_days,
)
from app.utils.api_datetime import serialize_api_datetime, utc_naive_now
from app.utils.timezone import calendar_timezone
from app.utils.calendar_day import (
    CALENDAR_DAY_HELP,
    CalendarDay,
    clamp_window,
    instance_timezone,
    local_date,
    today_so_far,
)
from app.utils.local_hour_buckets import hour_alignment_segments, local_hour_start, local_hour_starts
from app.services.leaderboard_window import (
    LEADERBOARD_SPAN_DESCRIPTION,
    BoundedSpan,
    CustomWindowError,
    LeaderboardSpan,
    LeaderboardWindows,
    custom_timeline_bucket,
    leaderboard_windows,
)
from app.services.daily_history import (
    coverage,
    first_whole_day,
    local_midnight_utc,
    local_noon_utc,
    sealed_ranges,
    subtract_counts,
)
from app.services.daily_totals_lookup import species_history_keys
from app.services.sealed_species_counts import CountWindow, whole_days

router = APIRouter()


class SystemAcceleratorTelemetry(APIModel):
    kind: Literal["npu", "gpu"]
    label: str
    utilization_percent: float | None = None


class SystemTelemetryResponse(APIModel):
    sampled_at: str
    cpu_percent: float | None = None
    accelerator: SystemAcceleratorTelemetry | None = None


@router.get("/system-telemetry", response_model=SystemTelemetryResponse)
async def get_system_telemetry(
    response: Response, _auth: AuthContext = Depends(require_owner)
) -> SystemTelemetryResponse:
    """Return one live host-utilization sample. Visitors must not learn how busy the computer is."""

    def _sample():
        # GPU engine time is published per DRM client, so measuring it at all
        # needs the app's own pids. They only attribute counters and never
        # reach the response. This sampler keeps its own baselines, separate
        # from the history sampler's.
        return system_telemetry_sampler.sample(process_load_sampler.own_pids())

    sample = await asyncio.to_thread(_sample)
    response.headers["Cache-Control"] = "no-store"
    primary = sample.primary_accelerator
    accelerator = None
    if primary is not None:
        accelerator = SystemAcceleratorTelemetry(
            kind=primary.kind,
            label=primary.label,
            utilization_percent=primary.utilization_percent,
        )
    return SystemTelemetryResponse(
        sampled_at=datetime.now(timezone.utc).isoformat(),
        cpu_percent=sample.cpu_percent,
        accelerator=accelerator,
    )


class SystemHostFacts(APIModel):
    cpu_count: int | None = None
    cpu_quota: float | None = None
    memory_total_bytes: int | None = None
    memory_limit_bytes: int | None = None
    effective_cpus: float | None = None


class SystemAcceleratorIdentity(APIModel):
    kind: Literal["npu", "gpu"]
    label: str


class SystemAcceleratorSeries(SystemAcceleratorIdentity):
    """One accelerator the panel draws, and what its number actually covers.

    ``scope`` is the honest part: ``device`` is every user of the accelerator, and
    ``app`` is only the work this app submitted, which is all a container can see of
    a GPU. ``unreadable`` names why a present device has no number at all.
    """

    id: str
    scope: Literal["device", "app"]
    unreadable: str | None = None


class SystemHistoryPointResponse(APIModel):
    at: float
    cpu_percent: float | None = None
    accelerator_percent: float | None = None
    app_cpu_percent: float | None = None
    other_cpu_percent: float | None = None
    accelerators: dict[str, float | None] = Field(default_factory=dict)


class SystemProcessLoadResponse(APIModel):
    pid: int
    role: Literal["main", "live_worker", "background_worker", "video_worker", "ffmpeg", "other_child"]
    label: str
    detail: str | None = None
    cpu_percent: float | None = None
    rss_bytes: int | None = None
    accelerator: SystemAcceleratorIdentity | None = None


_WORKER_ROLE_TO_POOL = {
    "live_worker": "live",
    "background_worker": "background",
    "video_worker": "video",
}

_ACCELERATOR_PROVIDERS: dict[str, tuple[Literal["npu", "gpu"], str]] = {
    "intel_npu": ("npu", "NPU"),
    "intel_gpu": ("gpu", "Intel GPU"),
    "cuda": ("gpu", "NVIDIA GPU"),
}


def _worker_accelerators_from_status(status: object) -> dict[str, SystemAcceleratorIdentity]:
    """Map worker roles to the accelerator their pool actually reported loading.

    A configured provider is intentionally not enough: a worker may have fallen back to
    CPU. The ready message captured in ``worker_pools.*.runtime`` is the runtime truth.
    """
    if not isinstance(status, dict):
        return {}
    pools = status.get("worker_pools")
    if not isinstance(pools, dict):
        return {}
    result: dict[str, SystemAcceleratorIdentity] = {}
    for role, pool_name in _WORKER_ROLE_TO_POOL.items():
        pool = pools.get(pool_name)
        runtime = pool.get("runtime") if isinstance(pool, dict) else None
        provider = str(runtime.get("active_provider") or "").strip().lower() if isinstance(runtime, dict) else ""
        identity = _ACCELERATOR_PROVIDERS.get(provider)
        if identity is not None:
            result[role] = SystemAcceleratorIdentity(kind=identity[0], label=identity[1])
    return result


def _active_worker_accelerators() -> dict[str, SystemAcceleratorIdentity]:
    try:
        from app.services.classifier_service import get_classifier

        return _worker_accelerators_from_status(get_classifier().get_status())
    except Exception:  # noqa: BLE001 - diagnostics must degrade to unknown, never fail the panel
        return {}


class SystemTelemetryHistoryResponse(APIModel):
    sampled_at: str
    window_seconds: int
    interval_seconds: float
    host: SystemHostFacts
    # `accelerator` is the one the sidebar graph draws; `accelerators` is every device
    # this container can see, which on an Intel host is the GPU as well as the NPU.
    accelerator: SystemAcceleratorIdentity | None = None
    accelerators: list[SystemAcceleratorSeries] = Field(default_factory=list)
    points: list[SystemHistoryPointResponse]
    processes: list[SystemProcessLoadResponse]
    app_rss_bytes: int | None = None
    drm_diagnostics: list[DrmProbeSnapshot] = Field(default_factory=list)


@router.get("/system-telemetry/history", response_model=SystemTelemetryHistoryResponse)
async def get_system_telemetry_history(
    response: Response, auth: AuthContext = Depends(require_owner)
) -> SystemTelemetryHistoryResponse:
    """The last half hour of host load and what this app's own processes took of it.

    Owner only: it names this container's processes. Anything else on the host is
    the remainder and is never identified.
    """
    response.headers["Cache-Control"] = "no-store"
    return build_system_telemetry_history()


def build_system_telemetry_history() -> SystemTelemetryHistoryResponse:
    """Serialize the existing bounded history without sampling or native work."""
    snapshot = system_telemetry_history.snapshot()
    facts = collect_host_facts()
    worker_accelerators = (
        _active_worker_accelerators() if any(load.role in _WORKER_ROLE_TO_POOL for load in snapshot.processes) else {}
    )
    accelerator = None
    if snapshot.accelerator_kind in ("npu", "gpu") and snapshot.accelerator_label:
        accelerator = SystemAcceleratorIdentity(kind=snapshot.accelerator_kind, label=snapshot.accelerator_label)
    measured_rss = [load.rss_bytes for load in snapshot.processes if load.rss_bytes is not None]
    return SystemTelemetryHistoryResponse(
        sampled_at=datetime.now(timezone.utc).isoformat(),
        window_seconds=snapshot.window_seconds,
        interval_seconds=snapshot.interval_seconds,
        drm_diagnostics=snapshot.drm_diagnostics,
        host=SystemHostFacts(
            cpu_count=facts.get("cpu_count"),
            cpu_quota=facts.get("cpu_quota"),
            memory_total_bytes=facts.get("memory_total_bytes"),
            memory_limit_bytes=facts.get("memory_limit_bytes"),
            effective_cpus=facts.get("effective_cpus"),
        ),
        accelerator=accelerator,
        accelerators=[
            SystemAcceleratorSeries(
                id=reading.id,
                kind=reading.kind,
                label=reading.label,
                scope=reading.scope,
                unreadable=reading.unreadable,
            )
            for reading in snapshot.accelerators
        ],
        points=[
            SystemHistoryPointResponse(
                at=point.at,
                cpu_percent=point.cpu_percent,
                accelerator_percent=point.accelerator_percent,
                app_cpu_percent=point.app_cpu_percent,
                other_cpu_percent=point.other_cpu_percent,
                accelerators=point.accelerators,
            )
            for point in snapshot.points
        ],
        processes=[
            SystemProcessLoadResponse(
                pid=load.pid,
                role=load.role,
                label=load.label,
                detail=load.detail,
                cpu_percent=load.cpu_percent,
                rss_bytes=load.rss_bytes,
                accelerator=worker_accelerators.get(load.role),
            )
            for load in snapshot.processes
        ],
        app_rss_bytes=sum(measured_rss) if measured_rss else None,
    )


class UpdateStatusResponse(APIModel):
    current_version: str
    channel: str
    latest_version: str | None = None
    update_available: bool
    release_url: str
    checked_at: str | None = None
    enabled: bool
    error: str | None = None


@router.get("/update-status", response_model=UpdateStatusResponse)
async def get_update_status(
    response: Response,
    _auth: AuthContext = Depends(require_owner),
) -> UpdateStatusResponse:
    """Report whether a newer YA-WAMF release is available (in-app update prompt).

    A notification only — YA-WAMF never updates itself; pulling a new image is left to the
    orchestrator. Honours the `system.update_check_enabled` opt-out and never blocks.
    """
    from app.services.update_service import update_service

    # The shared UI store owns freshness and the backend owns its short Worker/D1 cache.
    # Intermediate browser/proxy caching would make both controls ineffective.
    response.headers["Cache-Control"] = "no-store, max-age=0"
    current_version = os.environ.get("APP_VERSION", "unknown")
    # APP_VERSION is "<base>-<branch>+<hash>" (branch image) or "<base>+<hash>" (release).
    # Prefer APP_BRANCH from the image build because stable releases intentionally omit the
    # channel from the display version string.
    before_plus, _, git_hash = current_version.partition("+")
    branch = os.environ.get("APP_BRANCH", "").strip() or (
        before_plus.split("-", 1)[1] if "-" in before_plus else "stable"
    )
    return UpdateStatusResponse.model_validate(
        await update_service.get_status(current_version, branch=branch, git_hash=git_hash)
    )


class DailySpeciesSummary(APIModel):
    species: str
    count: int
    # Visits, the dashboard's unit: frames of one species on one camera within the visit gap fold
    # into one. `count` stays the detection (frame) count.
    visit_count: int = 0
    latest_event: str  # Used for thumbnail
    # When `latest_event` was captured: the species' last sighting in the window.
    last_seen: Optional[datetime] = None
    scientific_name: str | None = None
    common_name: str | None = None
    taxa_id: int | None = None


class DailyCameraVisits(APIModel):
    camera: str
    visits: int
    last_seen: Optional[datetime] = None


class DailySummaryResponse(APIModel):
    # The window every count below covers: the rolling 24 hours, or today on the instance's clock.
    window: Literal["rolling", "today"] = "rolling"
    window_start: str
    window_end: str
    hourly_distribution: List[int]
    top_species: List[DailySpeciesSummary]
    latest_detection: Optional[DetectionResponse]
    total_count: int
    audio_confirmations: int
    counted_birds: int = 0
    counted_captures: int = 0
    # Visits in the same window: in total, by local hour each visit began, and by camera. A guest
    # who may not see camera names gets no camera breakdown.
    visit_count: int = 0
    hourly_visits: List[int] = Field(default_factory=lambda: [0] * 24)
    camera_visits: Optional[List[DailyCameraVisits]] = None
    # Of `visit_count`, the visits that are Unknown birds: once named, one can join a visit of the
    # same species on the same camera, so Visits can fall (#1096). Read from the same visit
    # openings as `visit_count`, and equal to the `top_species` "Unknown Bird" row's `visit_count`.
    unknown_visit_count: int = 0
    # The named species among `top_species`: its "Unknown Bird" row is not a species (#1146).
    species_count: int = 0
    # The visible captures `visit_count`'s visits were folded from, from the same reading (#1152).
    # `total_count` stays the hourly frame count, read on its own.
    capture_count: int = 0
    # Visible undecided captures in this window (unknown species or below the naming threshold).
    unresolved_count: int = 0


class DailyCount(APIModel):
    date: str
    count: int


class DailyWeatherSummary(APIModel):
    date: str
    condition: Optional[str] = None
    precip_total: Optional[float] = None
    rain_total: Optional[float] = None
    snow_total: Optional[float] = None
    wind_max: Optional[float] = None
    wind_avg: Optional[float] = None
    cloud_avg: Optional[float] = None
    temp_avg: Optional[float] = None
    sunrise: Optional[str] = None
    sunset: Optional[str] = None
    am_condition: Optional[str] = None
    am_rain: Optional[float] = None
    am_snow: Optional[float] = None
    am_wind: Optional[float] = None
    am_cloud: Optional[float] = None
    am_temp: Optional[float] = None
    pm_condition: Optional[str] = None
    pm_rain: Optional[float] = None
    pm_snow: Optional[float] = None
    pm_wind: Optional[float] = None
    pm_cloud: Optional[float] = None
    pm_temp: Optional[float] = None


class DetectionsTimelineResponse(APIModel):
    days: int
    total_count: int
    daily: List[DailyCount]
    weather: Optional[List[DailyWeatherSummary]] = None


class DetectionsTimelinePoint(APIModel):
    bucket_start: str
    label: str
    count: int
    unique_species: int = 0
    avg_confidence: Optional[float] = None


class DetectionsTimelineWeatherPoint(APIModel):
    bucket_start: str
    temp_avg: Optional[float] = None
    wind_avg: Optional[float] = None
    precip_total: Optional[float] = None
    rain_total: Optional[float] = None
    snow_total: Optional[float] = None
    condition_text: Optional[str] = None


class DetectionsTimelineComparePoint(APIModel):
    bucket_start: str
    count: int


class DetectionsTimelineCompareSeries(APIModel):
    species: str
    points: List[DetectionsTimelineComparePoint]


class DetectionsTimelineRefill(APIModel):
    id: int
    refilled_at: str = Field(description="When the feeder was filled, in UTC")
    camera_name: Optional[str] = None
    note: Optional[str] = Field(default=None, description="Plain text; show it as text, never as markup")


TIMELINE_REFILL_LIMIT = 500


def _timeline_refill(stored: StoredRefill) -> DetectionsTimelineRefill:
    return DetectionsTimelineRefill(
        id=stored.id,
        refilled_at=serialize_api_datetime(stored.refilled_at) or "",
        camera_name=stored.camera_name,
        note=stored.note,
    )


class DetectionsTimelineSpanResponse(APIModel):
    span: str
    bucket: str
    window_start: str
    window_end: str
    total_count: int
    points: List[DetectionsTimelinePoint]
    compare_series: Optional[List[DetectionsTimelineCompareSeries]] = None
    weather: Optional[list[DetectionsTimelineWeatherPoint]] = None
    sunrise_range: Optional[str] = None
    sunset_range: Optional[str] = None
    daily_totals: DailyTotalsCoverage = Field(default_factory=DailyTotalsCoverage)
    refills: Optional[List[DetectionsTimelineRefill]] = Field(
        default=None,
        description=(
            "Up to 500 of the owner's newest feeder refills inside this window, oldest first. Null for a guest: "
            "refill times show when someone was in the garden."
        ),
    )
    latest_refill: Optional[DetectionsTimelineRefill] = Field(
        default=None,
        description="The owner's newest refill up to window_end, inside the window or not; null for a guest",
    )


class DetectionsActivityHeatmapCell(APIModel):
    day_of_week: int  # 0=Sunday..6=Saturday
    hour: int  # 0..23
    count: int


class DetectionsActivityHeatmapResponse(APIModel):
    span: str
    window_start: str
    window_end: str
    total_count: int
    max_cell_count: int
    # The species the grid is limited to, or null for every species.
    species: Optional[str] = None
    cells: List[DetectionsActivityHeatmapCell]


def _parse_sun_datetime(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except Exception:
        return None


def _format_clock_range(values: list[str]) -> Optional[str]:
    parsed = [_parse_sun_datetime(v) for v in values if v]
    parsed = [dt for dt in parsed if dt is not None]
    if not parsed:
        return None
    parsed.sort(key=lambda dt: (dt.hour, dt.minute))
    start = parsed[0].strftime("%H:%M")
    end = parsed[-1].strftime("%H:%M")
    return start if start == end else f"{start}–{end}"


def _parse_utc_bucket_key(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc).replace(tzinfo=None)


def _localized_bucket_key_and_label(
    utc_bucket_start: datetime,
    bucket: Literal["hour", "day", "month"],
    user_tz,
    *,
    detailed_hour_label: bool = False,
) -> tuple[str, str]:
    local_dt = utc_bucket_start.replace(tzinfo=timezone.utc).astimezone(user_tz)
    if bucket == "month":
        local_start = local_dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        label = local_start.strftime("%b %Y")
    elif bucket == "day":
        local_start = local_dt.replace(hour=0, minute=0, second=0, microsecond=0)
        label = local_start.strftime("%b %d")
    else:
        label = local_dt.strftime("%b %d %H:00") if detailed_hour_label else local_dt.strftime("%H:00")
        # Minutes are kept: a local hour in Kolkata (UTC+5:30) begins at half past a UTC hour, and
        # one cut short by a half-hour clock change begins at the change.
        return local_hour_start(utc_bucket_start, user_tz).strftime("%Y-%m-%dT%H:%M:00Z"), label
    key = local_start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:00Z")
    return key, label


def _build_local_timeline_points(
    window_start: datetime,
    window_end: datetime,
    bucket: Literal["hour", "day", "month"],
    user_tz,
    *,
    detailed_hour_label: bool = False,
) -> list[DetectionsTimelinePoint]:
    points_by_key: dict[str, DetectionsTimelinePoint] = {}
    if bucket == "hour":
        # One instant in every local hour of the window, the half hour a clock change leaves included;
        # flooring to the UTC hour first would add the local hour before the window in Kolkata.
        for instant in local_hour_starts(window_start, window_end, user_tz):
            key, label = _localized_bucket_key_and_label(
                instant,
                bucket,
                user_tz,
                detailed_hour_label=detailed_hour_label,
            )
            if key not in points_by_key:
                points_by_key[key] = DetectionsTimelinePoint(
                    bucket_start=key,
                    label=label,
                    count=0,
                )
        return list(points_by_key.values())

    start_d = local_date(window_start, zone=user_tz)
    end_d = local_date(window_end, zone=user_tz)
    if start_d is None or end_d is None or start_d > end_d:
        return []

    if bucket == "day":
        current_d = start_d
        while current_d <= end_d:
            key, label = _localized_bucket_key_and_label(local_midnight_utc(current_d, user_tz), "day", user_tz)
            if key not in points_by_key:
                points_by_key[key] = DetectionsTimelinePoint(bucket_start=key, label=label, count=0)
            if current_d == date.max:
                break
            current_d += timedelta(days=1)
        return list(points_by_key.values())

    year, month = start_d.year, start_d.month
    while (year, month) <= (end_d.year, end_d.month):
        key, label = _localized_bucket_key_and_label(
            local_midnight_utc(date(year, month, 1), user_tz), "month", user_tz
        )
        if key not in points_by_key:
            points_by_key[key] = DetectionsTimelinePoint(bucket_start=key, label=label, count=0)
        if month == 12:
            if year == date.max.year:
                break
            year += 1
            month = 1
        else:
            month += 1
    return list(points_by_key.values())


def _bucket_from(key, piece_start: datetime, zone: tzinfo):
    """A bucket key as the start of the local hour it counts, never earlier than its piece.

    SQL cuts a piece into UTC-aligned buckets, but a piece's first bucket can begin before it: after
    a half-hour clock change on Lord Howe Island, 02:40 is in the hour that began at the change, not
    in the aligned bucket that began half an hour before, even when the window itself opens later.
    """
    if isinstance(key, tuple):
        return (_bucket_from(key[0], piece_start, zone), *key[1:])
    counted_from = max(_parse_utc_bucket_key(key), piece_start)
    return local_hour_start(counted_from, zone).strftime("%Y-%m-%dT%H:%M:00Z")


async def _by_local_hour(
    read: Callable[..., Awaitable[dict]],
    start: datetime,
    end: datetime,
    zone: tzinfo,
    merge: Callable[[dict, dict], None] | None = None,
) -> dict:
    """``read`` over ``[start, end)`` in hour buckets that begin where the viewer's local hours do.

    Counts are summed per bucket; ``merge`` folds values that are not counts.
    """
    found: dict = {}
    for piece_start, piece_end, alignment in hour_alignment_segments(start, end, zone):
        part = await read(piece_start, piece_end, align_minutes=alignment)
        if merge is None:
            moved: dict = {}
            for key, value in part.items():
                local_key = _bucket_from(key, piece_start, zone)
                moved[local_key] = moved.get(local_key, 0) + value
            part = moved
        else:
            part = {_bucket_from(key, piece_start, zone): value for key, value in part.items()}
        if merge is not None:
            merge(found, part)
            continue
        for key, value in part.items():
            found[key] = found.get(key, 0) + value
    return found


@router.get("/stats/daily-summary", response_model=DailySummaryResponse)
@daily_summary_rate_limit()
async def get_daily_summary(
    request: Request,
    window: Literal["rolling", "today"] = Query(
        default="rolling",
        description=(
            "`rolling`: the last 24 hours. `today`: from local midnight to now, in the zone `X-Timezone` "
            "names, else the instance's `TZ`, else UTC."
        ),
    ),
    auth: AuthContext = Depends(get_auth_context_with_legacy),
):
    """Summarise detections over the last 24 hours, or over today so far."""
    lang = getattr(request.state, "language", "en")
    hide_camera_names = (
        not auth.is_owner and settings.public_access.enabled and not settings.public_access.show_camera_names
    )
    user_tz = calendar_timezone(request)
    zone_key = getattr(user_tz, "key", None) or str(user_tz)
    day_bucket = ""
    if window == "today":
        day_bucket = today_so_far(now=utc_naive_now().replace(tzinfo=timezone.utc), zone=user_tz)[0].date().isoformat()
    public = settings.public_access
    cache_key = (
        window,
        lang,
        auth.is_owner,
        hide_camera_names,
        bool(public.show_audio) if not auth.is_owner else True,
        zone_key,
        os.environ.get("TZ", ""),
        day_bucket,
        round(float(settings.classification.threshold), 6),
        tuple(settings.classification.unknown_bird_labels or ()),
        int(settings.visits.gap_seconds),
        bool(public.enabled),
        public.historical_days_mode,
        int(public.show_historical_days),
    )

    async def _compute() -> DailySummaryResponse:
        lang = getattr(request.state, "language", "en")
        hide_camera_names = (
            not auth.is_owner and settings.public_access.enabled and not settings.public_access.show_camera_names
        )
        user_tz = calendar_timezone(request)
        end_dt = utc_naive_now()
        if window == "today":
            start_dt, _ = today_so_far(now=end_dt.replace(tzinfo=timezone.utc), zone=user_tz)
        else:
            start_dt = end_dt - timedelta(hours=24)
        if not auth.is_owner:
            floor, ceiling = public_events_window(end_dt.replace(tzinfo=timezone.utc))
            start_dt, end_dt = clamp_window(
                start_dt,
                end_dt,
                floor=floor.replace(tzinfo=None),
                ceiling=ceiling.replace(tzinfo=None) if ceiling is not None else None,
            )
        # Every count reads the half-open window [start_dt, end_dt), as Needs your call does: a capture at
        # window_end belongs to the next read. Queries that take an inclusive end get its last instant.
        last_instant = end_dt - timedelta(microseconds=1)

        async with get_db() as db:
            repo = DetectionRepository(db)

            # 1. Hourly distribution, each capture in the local hour it was made in, also off the whole hour
            hourly = [0] * 24
            for bucket_key, count in (
                await _by_local_hour(repo.get_timebucket_counts_hourly, start_dt, end_dt, user_tz)
            ).items():
                hourly[_parse_utc_bucket_key(bucket_key).replace(tzinfo=timezone.utc).astimezone(user_tz).hour] += int(
                    count
                )

            # 2. Visits and species. One reading of the window's captures gives Visits, the Unknown birds
            # among them and every species row, so they always agree and each visit counts once (#1096).
            window_visits = await repo.get_window_visits(
                start_dt, last_instant, extra_unknown_labels=settings.classification.unknown_bird_labels
            )
            openings = window_visits.visits

            # 3. Latest detection (read before override batch so overrides cover both species and latest)
            latest_raw = await repo.get_all(limit=1, start_date=start_dt, end_date=last_instant, sort="newest_utc")
            latest_row = latest_raw[0] if latest_raw else None

            manual_by_taxa, manual_by_sci = await load_manual_common_name_overrides(
                db,
                taxa_ids=[
                    *(s.get("taxa_id") for s in window_visits.species),
                    *([latest_row.taxa_id] if latest_row else []),
                ],
                scientific_names=[
                    *(s.get("scientific_name") for s in window_visits.species),
                    *([latest_row.scientific_name] if latest_row else []),
                ],
            )

            summary_species = []
            species_fallback_indices: list[tuple[int, int | None, str | None]] = []
            for s in window_visits.species:
                common_name = s.get("common_name")
                taxa_id = s.get("taxa_id")
                sci_key = str(s.get("scientific_name") or "").strip().casefold() or None
                manual_override = (manual_by_taxa.get(taxa_id) if taxa_id else None) or (
                    manual_by_sci.get(sci_key) if sci_key else None
                )
                if manual_override:
                    common_name = manual_override
                elif taxa_id:
                    if lang != "en":
                        localized = await taxonomy_service.get_localized_common_name(taxa_id, lang, db=db)
                    else:
                        localized = await taxonomy_service.get_canonical_english_name(taxa_id, db=db)
                    if localized:
                        common_name = localized
                elif lang != "en" and (s.get("species_id") is not None or sci_key):
                    species_fallback_indices.append(
                        (len(summary_species), s.get("species_id"), s.get("scientific_name"))
                    )

                summary_species.append(
                    DailySpeciesSummary(
                        species=s["species"],
                        count=s["count"],
                        visit_count=int(s.get("visit_count") or 0),
                        latest_event=s["latest_event"],
                        last_seen=s.get("latest_detection_time"),
                        scientific_name=s.get("scientific_name"),
                        common_name=common_name,
                        taxa_id=taxa_id,
                    )
                )

            if window_visits.unknown:
                unknown = window_visits.unknown
                summary_species.append(
                    DailySpeciesSummary(
                        species=unknown["species"],
                        count=unknown["count"],
                        visit_count=unknown["visit_count"],
                        latest_event=unknown["latest_event"],
                        last_seen=unknown["latest_detection_time"],
                    )
                )

            latest_detection = None
            if latest_row is not None:
                if not auth.is_owner:
                    await refresh_public_audio_fields(latest_row, AudioHistoryRepository(db))
                names = await present_names(
                    latest_row,
                    lang,
                    db,
                    manual_overrides=(manual_by_taxa, manual_by_sci),
                    local_localized_names=({}, {}),
                )
                latest_detection = DetectionResponse(
                    **summary_detection_fields(latest_row, names, hides_camera_names=hide_camera_names),
                    manual_tagged=latest_row.manual_tagged,
                )

            if latest_detection is not None and not auth.is_owner and not settings.public_access.show_audio:
                hide_public_audio_fields(latest_detection)
            total_today = sum(hourly)
            audio_confirmations = await repo.get_audio_confirmations_count(
                start_dt, last_instant, public_evidence=not auth.is_owner
            )
            if not auth.is_owner and not settings.public_access.show_audio:
                audio_confirmations = 0
            bird_counts = await BirdObservationRepository(db).count_visible_between(start_dt, end_dt)

            hourly_visits = [0] * 24
            visits_by_camera: dict[str, int] = {}
            for opening in openings:
                local_hour = opening.opened_at.replace(tzinfo=timezone.utc).astimezone(user_tz).hour
                hourly_visits[local_hour] += 1
                camera = str(opening.camera or "")
                visits_by_camera[camera] = visits_by_camera.get(camera, 0) + 1
            camera_visits = None
            if not hide_camera_names:
                last_seen = await repo.get_camera_last_seen(start_dt, last_instant)
                camera_visits = [
                    DailyCameraVisits(camera=camera, visits=visits, last_seen=last_seen.get(camera))
                    for camera, visits in sorted(visits_by_camera.items(), key=lambda item: (-item[1], item[0]))
                    if camera
                ]

            unresolved_count = await repo.count_unresolved_in_window(
                window_start=start_dt,
                window_end=end_dt,
                threshold=settings.classification.threshold,
                include_held=auth.is_owner,
            )

        # Release the pooled DB connection before any off-loop local reference lookup for rows without taxa_id.
        if lang != "en":
            fallback_items: list[tuple[int | None, str | None]] = [
                (sid, sci_name) for _, sid, sci_name in species_fallback_indices
            ]
            latest_needs_local = False
            latest_sid: int | None = None
            latest_sci_key: str | None = None
            if latest_row is not None and latest_detection is not None and latest_row.taxa_id is None:
                latest_sci_key = str(latest_detection.scientific_name or "").strip().casefold() or None
                if latest_detection.scientific_name is not None and not (
                    latest_sci_key and latest_sci_key in manual_by_sci
                ):
                    latest_sid = getattr(latest_row, "species_id", None)
                    if latest_sid is not None or latest_sci_key:
                        latest_needs_local = True
                        fallback_items.append((latest_sid, latest_detection.scientific_name))

            if fallback_items:
                local_by_species, local_by_sci = await resolve_local_localized_names(fallback_items, lang)
                for idx, sid, sci_name in species_fallback_indices:
                    sci_key = str(sci_name or "").strip().casefold() or None
                    localized = (local_by_species.get(sid) if sid is not None else None) or (
                        local_by_sci.get(sci_key) if sci_key else None
                    )
                    if localized:
                        summary_species[idx] = summary_species[idx].model_copy(update={"common_name": localized})
                if latest_needs_local and latest_detection is not None:
                    local_latest = (local_by_species.get(latest_sid) if latest_sid is not None else None) or (
                        local_by_sci.get(latest_sci_key) if latest_sci_key else None
                    )
                    if local_latest:
                        updates: dict[str, object] = {"common_name": local_latest}
                        if latest_detection.audio_confirmed and latest_detection.audio_species:
                            updates["audio_species"] = local_latest
                        latest_detection = latest_detection.model_copy(update=updates)

        # Visits first, as the dashboard counts them; frames break ties.
        summary_species.sort(key=lambda x: (x.visit_count, x.count), reverse=True)

        return DailySummaryResponse(
            window=window,
            window_start=serialize_api_datetime(start_dt),
            window_end=serialize_api_datetime(end_dt),
            hourly_distribution=hourly,
            top_species=summary_species,
            latest_detection=latest_detection,
            total_count=total_today,
            audio_confirmations=audio_confirmations,
            counted_birds=bird_counts["birds"],
            counted_captures=bird_counts["captures"],
            visit_count=len(openings),
            unknown_visit_count=sum(1 for opening in openings if opening.unknown),
            species_count=window_visits.species_count,
            capture_count=window_visits.capture_count,
            hourly_visits=hourly_visits,
            camera_visits=camera_visits,
            unresolved_count=unresolved_count,
        )

    if not daily_summary_cache_enabled():
        return await _compute()
    return await daily_summary_cache.get_or_compute(cache_key, _compute)


@router.get("/stats/detections/daily", response_model=DetectionsTimelineResponse)
@guest_rate_limit()
async def get_detection_timeline(
    request: Request, days: int = 30, auth: AuthContext = Depends(get_auth_context_with_legacy)
):
    """Get total detections per day for the last N days (inclusive)."""
    if days < 1 or days > 365:
        days = 30

    if not auth.is_owner:
        days = min(days, effective_public_events_days() + 1)

    # Counts come from the database; the weather that annotates them comes
    # from an external API. Holding a connection across that call put a
    # third-party network round trip between the dashboard and every other
    # request on the server.
    async with get_db() as db:
        repo = DetectionRepository(db)
        await repo.ensure_recent_rollups(max(days, 90))
        daily = await repo.get_total_daily_counts(days=days)

    total = sum(item["count"] for item in daily)
    weather_summary: List[DailyWeatherSummary] = []

    if daily:
        start_date = datetime.strptime(daily[0]["date"], "%Y-%m-%d")
        end_date = datetime.strptime(daily[-1]["date"], "%Y-%m-%d")
        hourly = await weather_service.get_hourly_weather(start_date, end_date)

        if hourly:
            stats: dict[str, dict] = {}
            for time_str, weather in hourly.items():
                try:
                    dt = datetime.fromisoformat(time_str)
                    date_key = dt.date().isoformat()
                except ValueError:
                    continue

                entry = stats.setdefault(
                    date_key,
                    {
                        "precip_total": 0.0,
                        "rain_total": 0.0,
                        "snow_total": 0.0,
                        "wind_max": None,
                        "wind_sum": 0.0,
                        "wind_count": 0,
                        "cloud_sum": 0.0,
                        "cloud_count": 0,
                        "temp_sum": 0.0,
                        "temp_count": 0,
                        "conditions": [],
                    },
                )

                precip = weather.get("precipitation")
                rain = weather.get("rain")
                snow = weather.get("snowfall")
                wind = weather.get("wind_speed")
                cloud = weather.get("cloud_cover")
                temp = weather.get("temperature")
                condition = weather.get("condition_text")

                if precip is not None:
                    entry["precip_total"] += float(precip)
                if rain is not None:
                    entry["rain_total"] += float(rain)
                if snow is not None:
                    entry["snow_total"] += float(snow)
                if wind is not None:
                    entry["wind_max"] = wind if entry["wind_max"] is None else max(entry["wind_max"], wind)
                    entry["wind_sum"] += float(wind)
                    entry["wind_count"] += 1
                if cloud is not None:
                    entry["cloud_sum"] += float(cloud)
                    entry["cloud_count"] += 1
                if temp is not None:
                    entry["temp_sum"] += float(temp)
                    entry["temp_count"] += 1
                if condition:
                    entry["conditions"].append(condition)

            sun = await weather_service.get_daily_sun_times(start_date, end_date)

            for item in daily:
                date_key = item["date"]
                entry = stats.get(date_key)
                if not entry:
                    continue
                conditions = entry["conditions"]
                condition = Counter(conditions).most_common(1)[0][0] if conditions else None
                cloud_avg = None
                if entry["cloud_count"]:
                    cloud_avg = entry["cloud_sum"] / entry["cloud_count"]
                temp_avg = None
                if entry["temp_count"]:
                    temp_avg = entry["temp_sum"] / entry["temp_count"]
                wind_avg = None
                if entry["wind_count"]:
                    wind_avg = entry["wind_sum"] / entry["wind_count"]

                am_key = f"{date_key}T10:00"
                pm_key = f"{date_key}T17:00"
                am_weather = hourly.get(am_key, {})
                pm_weather = hourly.get(pm_key, {})
                sun_entry = sun.get(date_key, {}) if sun else {}

                weather_summary.append(
                    DailyWeatherSummary(
                        date=date_key,
                        condition=condition,
                        precip_total=entry["precip_total"],
                        rain_total=entry["rain_total"],
                        snow_total=entry["snow_total"],
                        wind_max=entry["wind_max"],
                        wind_avg=wind_avg,
                        cloud_avg=cloud_avg,
                        temp_avg=temp_avg,
                        sunrise=sun_entry.get("sunrise"),
                        sunset=sun_entry.get("sunset"),
                        am_condition=am_weather.get("condition_text"),
                        am_rain=am_weather.get("rain"),
                        am_snow=am_weather.get("snowfall"),
                        am_wind=am_weather.get("wind_speed"),
                        am_cloud=am_weather.get("cloud_cover"),
                        am_temp=am_weather.get("temperature"),
                        pm_condition=pm_weather.get("condition_text"),
                        pm_rain=pm_weather.get("rain"),
                        pm_snow=pm_weather.get("snowfall"),
                        pm_wind=pm_weather.get("wind_speed"),
                        pm_cloud=pm_weather.get("cloud_cover"),
                        pm_temp=pm_weather.get("temperature"),
                    )
                )

    return DetectionsTimelineResponse(
        days=days, total_count=total, daily=[DailyCount(**item) for item in daily], weather=weather_summary or None
    )


def _bounded_span_window(
    span: BoundedSpan,
    now: datetime,
    zone: tzinfo,
    bounds: dict[str, datetime | None],
    *,
    start_date: CalendarDay | None = None,
    end_date: CalendarDay | None = None,
) -> LeaderboardWindows:
    """The leaderboard's window for ``span``, so its charts count what its rankings count."""
    bound_start, bound_end = bounds.get("start_date"), bounds.get("end_date")
    try:
        return leaderboard_windows(
            span,
            now=now.replace(tzinfo=timezone.utc),
            zone=zone,
            start_date=start_date,
            end_date=end_date,
            floor=bound_start.replace(tzinfo=None) if bound_start is not None else None,
            ceiling=bound_end.replace(tzinfo=None) if bound_end is not None else None,
        )
    except CustomWindowError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/stats/detections/timeline", response_model=DetectionsTimelineSpanResponse)
@guest_rate_limit()
async def get_detection_timeline_span(
    request: Request,
    response: Response,
    auth: AuthContext = Depends(get_auth_context_with_legacy),
    span: LeaderboardSpan = Query(
        "week", description=f"Time span for the timeline. {LEADERBOARD_SPAN_DESCRIPTION} `all`: every stored capture."
    ),
    start_date: CalendarDay | None = Query(
        None,
        description=f"First day (inclusive, required when `span` is `custom`): {CALENDAR_DAY_HELP}",
    ),
    end_date: CalendarDay | None = Query(
        None,
        description=f"Last day (inclusive, required when `span` is `custom`): {CALENDAR_DAY_HELP}",
    ),
    include_weather: bool = Query(False, description="Include weather overlays (best-effort)"),
    compare_species: Optional[List[str]] = Query(
        None, description="Optional species names to include as compare lines"
    ),
):
    """Get detections over time for a span that ends now or a custom date range.

    Span definitions (UI semantics):
    - today: local midnight to now, bucketed hourly
    - day: last 24 hours, this local hour so far and the 23 before it, bucketed hourly
    - week: last 7 days, today so far and the 6 whole local days before it, bucketed daily
    - month: last 30 days, today so far and the 29 whole local days before it, bucketed daily
    - custom: inclusive local calendar days [start_date, end_date], bucketed hourly (1 day), daily (2-90 days) or monthly (>90 days)
    - all: bucketed dynamically based on available history
    """
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    lang = get_user_language(request)
    user_tz = calendar_timezone(request)
    response.headers["Cache-Control"] = "no-store"

    bounds = {} if auth.is_owner else public_event_query_bounds(now.replace(tzinfo=timezone.utc))
    zone = instance_timezone()
    # A guest sees no sealed day that began before their window, not even its boundary day.
    history_floor = None if auth.is_owner else first_whole_day(bounds["start_date"].replace(tzinfo=None), zone)

    reported_end: datetime
    if span != "all":
        windows = _bounded_span_window(span, now, user_tz, bounds, start_date=start_date, end_date=end_date)
        window_start, window_end, reported_end = windows.start, windows.end, windows.reported_end

    # Everything below is annotation from an external weather API and pure
    # shaping of rows already read. The connection is released first so a
    # slow or unreachable weather host cannot hold pool capacity.
    async with get_db() as db:
        repo = DetectionRepository(db)
        totals_repo = DailyTotalsRepository(db)

        if span in ("today", "day"):
            bucket = "hour"
            points = (
                _build_local_timeline_points(
                    window_start,
                    reported_end,
                    bucket,
                    user_tz,
                    detailed_hour_label=False,
                )
                if window_end > window_start
                else []
            )

        elif span in ("week", "month"):
            bucket = "day"
            points = (
                _build_local_timeline_points(
                    window_start,
                    reported_end,
                    bucket,
                    user_tz,
                )
                if window_end > window_start
                else []
            )

        elif span == "custom":
            assert start_date is not None and end_date is not None
            bucket = custom_timeline_bucket(start_date, end_date, now=now.replace(tzinfo=timezone.utc), zone=user_tz)
            points = (
                _build_local_timeline_points(
                    window_start,
                    reported_end,
                    bucket,
                    user_tz,
                    detailed_hour_label=False,
                )
                if window_end > window_start
                else []
            )

        else:
            oldest, newest = await repo.get_detection_time_bounds(**bounds)
            # History reaches back to the first sealed day or the oldest capture Frigate lost, if
            # either is older than every stored capture.
            first_sealed = await totals_repo.first_sealed_day(history_floor)
            earliest = [
                instant
                for instant in (
                    oldest.replace(tzinfo=None) if oldest else None,
                    local_midnight_utc(first_sealed, zone) if first_sealed is not None else None,
                    await totals_repo.oldest_lost_capture(bounds.get("start_date"), bounds.get("end_date")),
                )
                if instant is not None
            ]
            oldest = min(earliest) if earliest else None
            if not oldest:
                latest = await FeederRefillRepository(db).latest(now) if auth.is_owner else None
                return DetectionsTimelineSpanResponse(
                    span="all",
                    bucket="day",
                    window_start=now.replace(tzinfo=timezone.utc).isoformat(),
                    window_end=now.replace(tzinfo=timezone.utc).isoformat(),
                    total_count=0,
                    points=[],
                    refills=[] if auth.is_owner else None,
                    latest_refill=_timeline_refill(latest) if latest else None,
                )

            window_start = oldest.replace(tzinfo=None)
            window_end = now
            reported_end = now
            total_days = max(0.0, (window_end - window_start).total_seconds() / 86400.0)

            if total_days <= 2:
                bucket = "hour"
                points = _build_local_timeline_points(
                    window_start,
                    window_end,
                    bucket,
                    user_tz,
                    detailed_hour_label=True,
                )
            elif total_days <= 180:
                bucket = "day"
                points = _build_local_timeline_points(
                    window_start,
                    window_end,
                    bucket,
                    user_tz,
                )
            else:
                bucket = "month"
                points = _build_local_timeline_points(
                    window_start,
                    window_end,
                    bucket,
                    user_tz,
                )

        points_by_key = {point.bucket_start: point for point in points}
        # A sealed day is counted from its daily totals alone; an hour bucket cannot hold a day's total.
        sealed: dict = {}
        if bucket != "hour" and window_end > window_start:
            # Only days wholly inside [window_start, window_end): matches leaderboard species so
            # viewer timezones differing from TZ never drop or over-count partial sealed end-days.
            whole = whole_days(CountWindow(window_start, window_end), zone, history_floor)
            sealed = await totals_repo.sealed_days(whole[0], whole[1]) if whole is not None else {}
        # Stored captures inside a sealed day's exact UTC range are already in its total.
        ranges = [
            (max(range_start, window_start), min(range_end, window_end))
            for range_start, range_end in sealed_ranges(sealed, zone)
        ]

        def bucket_of_day(day) -> str:
            key, _label = _localized_bucket_key_and_label(local_noon_utc(day, zone), bucket, user_tz)
            return key

        async def in_ranges(read) -> dict:
            found: dict = {}
            for range_start, range_end in ranges:
                for key, value in (await _by_local_hour(read, range_start, range_end, user_tz)).items():
                    found[key] = found.get(key, 0) + value
            return found

        hourly_counts = subtract_counts(
            await _by_local_hour(repo.get_timebucket_counts_hourly, window_start, window_end, user_tz),
            await in_ranges(repo.get_timebucket_counts_hourly),
        )
        # A capture Frigate lost still counts on its live day.
        lost_buckets: set[str] = set()
        for key, count in (
            await _by_local_hour(totals_repo.lost_hourly_counts, window_start, window_end, user_tz)
        ).items():
            hourly_counts[key] = hourly_counts.get(key, 0) + count
            lost_key, _label = _localized_bucket_key_and_label(
                _parse_utc_bucket_key(key), bucket, user_tz, detailed_hour_label=(bucket == "hour" and span == "all")
            )
            lost_buckets.add(lost_key)
        hourly_metrics = await _by_local_hour(
            lambda start, end, **aligned: repo.get_timebucket_metrics(start, end, "hour", **aligned),
            window_start,
            window_end,
            user_tz,
            merge=lambda found, part: found.update(part),
        )
        metric_rollups: dict[str, dict[str, float | int]] = {}

        for bucket_key, count in hourly_counts.items():
            utc_bucket = _parse_utc_bucket_key(bucket_key)
            local_key, _label = _localized_bucket_key_and_label(
                utc_bucket,
                bucket,
                user_tz,
                detailed_hour_label=(bucket == "hour" and span == "all"),
            )
            point = points_by_key.get(local_key)
            if not point:
                continue
            point.count += int(count)

            metrics = hourly_metrics.get(bucket_key, {})
            rollup = metric_rollups.setdefault(local_key, {"unique_species": 0, "confidence_sum": 0.0, "weight": 0})
            rollup["unique_species"] = max(int(rollup["unique_species"]), int(metrics.get("unique_species") or 0))
            avg_confidence = metrics.get("avg_confidence")
            weight = int(metrics.get("count") or count or 0)
            if avg_confidence is not None and weight > 0:
                rollup["confidence_sum"] = float(rollup["confidence_sum"]) + (float(avg_confidence) * weight)
                rollup["weight"] = int(rollup["weight"]) + weight

        sealed_species: dict[str, set[str]] = {}
        sealed_counts: dict[str, int] = {}
        for total in await totals_repo.totals(min(sealed), max(sealed)) if sealed else []:
            point = points_by_key.get(bucket_of_day(total.day))
            if point is None:
                continue
            sealed_counts[point.bucket_start] = sealed_counts.get(point.bucket_start, 0) + total.capture_count
            sealed_species.setdefault(point.bucket_start, set()).add(total.species_key)

        ordered = sorted(points, key=lambda item: item.bucket_start)
        for index, point in enumerate(ordered):
            metrics = metric_rollups.get(point.bucket_start, {})
            species_here = sealed_species.get(point.bucket_start, set())
            live_unique = int(metrics.get("unique_species") or 0)
            if (species_here or point.bucket_start in lost_buckets) and point.count > 0:
                # A bucket that mixes sealed days, stored captures and lost captures counts each
                # species once across all of them.
                bucket_end = (
                    _parse_utc_bucket_key(ordered[index + 1].bucket_start) if index + 1 < len(ordered) else window_end
                )
                live_keys = await totals_repo.live_species_keys(
                    max(_parse_utc_bucket_key(point.bucket_start), window_start), bucket_end, exclude=ranges
                )
                point.unique_species = len(species_here | live_keys)
            else:
                point.unique_species = max(live_unique, len(species_here))
            point.count += sealed_counts.get(point.bucket_start, 0)
            weight = int(metrics.get("weight") or 0)
            point.avg_confidence = (
                float(metrics["confidence_sum"]) / weight
                if weight > 0 and metrics.get("confidence_sum") is not None
                else None
            )

        compare_series = None
        if compare_species:
            sanitized_compare: list[str] = []
            for raw in compare_species:
                name = (raw or "").strip()
                if not name or name in sanitized_compare:
                    continue
                sanitized_compare.append(name)
                if len(sanitized_compare) >= 8:
                    break

            if sanitized_compare:

                async def compare_counts_between(range_start: datetime, range_end: datetime, **aligned) -> dict:
                    found = await repo.get_timebucket_species_counts_for_names(
                        start=range_start,
                        end=range_end,
                        bucket="hour",
                        species_names=sanitized_compare,
                        language=lang,
                        **aligned,
                    )
                    return {(key, name): count for key, row in found.items() for name, count in row.items()}

                live_compare = subtract_counts(
                    await _by_local_hour(compare_counts_between, window_start, window_end, user_tz),
                    await in_ranges(compare_counts_between),
                )
                localized_compare_counts: dict[str, dict[str, int]] = {}

                def add_compare(utc_bucket: datetime, selected: str, count: int) -> None:
                    local_key, _label = _localized_bucket_key_and_label(
                        utc_bucket,
                        bucket,
                        user_tz,
                        detailed_hour_label=(bucket == "hour" and span == "all"),
                    )
                    row = localized_compare_counts.setdefault(local_key, {})
                    row[selected] = row.get(selected, 0) + int(count)

                for (bucket_key, selected), count in live_compare.items():
                    add_compare(_parse_utc_bucket_key(bucket_key), selected, count)
                for selected in sanitized_compare:
                    keys = await species_history_keys(db, selected)
                    lost = await _by_local_hour(
                        lambda start, end, keys=keys, **aligned: totals_repo.lost_hourly_counts(
                            start, end, species_keys=keys, **aligned
                        ),
                        window_start,
                        window_end,
                        user_tz,
                    )
                    for bucket_key, count in lost.items():
                        add_compare(_parse_utc_bucket_key(bucket_key), selected, count)
                    for total in (
                        await totals_repo.totals(min(sealed), max(sealed), species_keys=keys) if sealed else []
                    ):
                        row = localized_compare_counts.setdefault(bucket_of_day(total.day), {})
                        row[selected] = row.get(selected, 0) + total.capture_count
                compare_series = []
                for selected in sanitized_compare:
                    compare_series.append(
                        DetectionsTimelineCompareSeries(
                            species=selected,
                            points=[
                                DetectionsTimelineComparePoint(
                                    bucket_start=point.bucket_start,
                                    count=int(localized_compare_counts.get(point.bucket_start, {}).get(selected, 0)),
                                )
                                for point in points
                            ],
                        )
                    )

        # The owner's refills explain a jump in visits. A guest is never told them: they show when
        # someone was in the garden.
        refills: Optional[List[DetectionsTimelineRefill]] = None
        latest_refill: Optional[DetectionsTimelineRefill] = None
        if auth.is_owner:
            refill_repository = FeederRefillRepository(db)
            stored_refills = await refill_repository.for_chart(window_start, window_end, limit=TIMELINE_REFILL_LIMIT)
            refills = [_timeline_refill(stored) for stored in stored_refills]
            latest = stored_refills[-1] if stored_refills else await refill_repository.latest(window_end)
            latest_refill = _timeline_refill(latest) if latest else None
    weather_points = None
    sunrise_range = None
    sunset_range = None

    if include_weather and points:
        # Don't hammer the weather archive for very large windows.
        window_days = max(0.0, (window_end - window_start).total_seconds() / 86400.0)
        if window_days <= 31 and bucket in ("hour", "halfday", "day"):
            try:
                hourly_weather = await weather_service.get_hourly_weather(window_start, window_end)
                sun = await weather_service.get_daily_sun_times(window_start, window_end)

                def _point_key(dt: datetime) -> str:
                    # The minutes are kept, as in the chart's own points: a day in Kolkata begins at 18:30 UTC.
                    return dt.strftime("%Y-%m-%dT%H:%M:00Z")

                def _weather_at_hour(dt: datetime) -> dict:
                    raw = hourly_weather.get(dt.strftime("%Y-%m-%dT%H:00")) or hourly_weather.get(
                        dt.strftime("%Y-%m-%dT%H:00Z")
                    )
                    if raw is None:
                        # Try parsing the keys if the API format differs.
                        return {}
                    return raw or {}

                def _agg_bucket_range(start_dt: datetime, end_dt: datetime) -> dict:
                    temps = []
                    winds = []
                    precip = 0.0
                    rain = 0.0
                    snow = 0.0
                    precip_seen = False
                    rain_seen = False
                    snow_seen = False
                    codes: list[int] = []
                    cursor = start_dt.replace(minute=0, second=0, microsecond=0)
                    stop = end_dt.replace(minute=0, second=0, microsecond=0)
                    while cursor < stop:
                        hdt = cursor
                        w = _weather_at_hour(hdt) or {}
                        t = w.get("temperature")
                        if t is not None:
                            try:
                                temps.append(float(t))
                            except Exception:
                                pass
                        ws = w.get("wind_speed")
                        if ws is not None:
                            try:
                                winds.append(float(ws))
                            except Exception:
                                pass
                        p = w.get("precipitation")
                        if p is not None:
                            try:
                                precip += float(p)
                                precip_seen = True
                            except Exception:
                                pass
                        r = w.get("rain")
                        if r is not None:
                            try:
                                rain += float(r)
                                rain_seen = True
                            except Exception:
                                pass
                        s = w.get("snowfall")
                        if s is not None:
                            try:
                                snow += float(s)
                                snow_seen = True
                            except Exception:
                                pass
                        code = w.get("condition_code")
                        if code is not None:
                            try:
                                codes.append(int(code))
                            except Exception:
                                pass
                        cursor = cursor + timedelta(hours=1)

                    mode_code = None
                    if codes:
                        mode_code = Counter(codes).most_common(1)[0][0]

                    return {
                        "bucket_start": _point_key(start_dt),
                        "temp_avg": (sum(temps) / len(temps)) if temps else None,
                        "wind_avg": (sum(winds) / len(winds)) if winds else None,
                        "precip_total": precip if precip_seen else None,
                        "rain_total": rain if rain_seen else None,
                        "snow_total": snow if snow_seen else None,
                        "condition_text": weather_service._get_condition_text(mode_code)
                        if mode_code is not None
                        else None,
                    }

                # Aggregate weather per timeline point.
                weather_points: list[DetectionsTimelineWeatherPoint] = []
                point_starts = [
                    datetime.fromisoformat(point.bucket_start.replace("Z", "+00:00"))
                    .astimezone(timezone.utc)
                    .replace(tzinfo=None)
                    for point in points
                ]
                for idx, p in enumerate(points):
                    start_dt = point_starts[idx]
                    end_dt = point_starts[idx + 1] if idx + 1 < len(point_starts) else window_end
                    weather_points.append(DetectionsTimelineWeatherPoint(**_agg_bucket_range(start_dt, end_dt)))

                # Compute sunrise/sunset range over the window (daily)
                if sun:
                    sunrise_times = [v.get("sunrise") for v in sun.values() if v and v.get("sunrise")]
                    sunset_times = [v.get("sunset") for v in sun.values() if v and v.get("sunset")]
                    sunrise_range = _format_clock_range(sunrise_times)
                    sunset_range = _format_clock_range(sunset_times)
            except Exception:
                weather_points = None
                sunrise_range = None
                sunset_range = None

    total_count = sum(p.count for p in points)
    covered = coverage({day: seal.complete for day, seal in sealed.items()})
    return DetectionsTimelineSpanResponse(
        span=span,
        bucket=bucket,
        window_start=window_start.replace(tzinfo=timezone.utc).isoformat(),
        window_end=reported_end.replace(tzinfo=timezone.utc).isoformat(),
        total_count=total_count,
        daily_totals=DailyTotalsCoverage(
            totals_through=covered.totals_through, complete_from=covered.complete_from, partial=covered.partial
        ),
        points=points,
        compare_series=compare_series,
        weather=weather_points,
        sunrise_range=sunrise_range,
        sunset_range=sunset_range,
        refills=refills,
        latest_refill=latest_refill,
    )


class UptimeBucketResponse(APIModel):
    start: str
    state: Literal["up", "down", "unknown"]
    samples: int


class UptimeWindowResponse(APIModel):
    window_start: str
    window_end: str
    bucket_minutes: int
    heartbeat_interval_minutes: int
    buckets: list[UptimeBucketResponse]
    #: Null when nothing was recorded in the window, which is not the same as zero uptime.
    uptime_ratio: Optional[float] = None
    longest_gap_minutes: int
    longest_gap_start: Optional[str] = None


@router.get("/stats/uptime", response_model=UptimeWindowResponse)
async def get_uptime(
    hours: int = Query(24, ge=1, le=168),
    bucket_minutes: int = Query(60, ge=5, le=240),
    auth: AuthContext = Depends(require_owner),
) -> UptimeWindowResponse:
    """Availability over a recent window, derived from heartbeat rows.

    A bucket with no heartbeat is reported as down; a bucket from before the first
    heartbeat ever recorded is reported as unknown, because a fresh install has no
    history and that is not an outage.
    """
    del auth
    async with get_db() as db:
        repo = HealthRepository(db)
        now = datetime.now(timezone.utc)
        samples = await repo.list_samples_since(now - timedelta(hours=hours))
        first_recorded_at = await repo.first_sample_at()

    window = build_uptime_window(
        samples,
        now=now,
        hours=hours,
        bucket_minutes=bucket_minutes,
        first_recorded_at=first_recorded_at,
    )

    return UptimeWindowResponse(
        window_start=serialize_api_datetime(window.window_start),
        window_end=serialize_api_datetime(window.window_end),
        bucket_minutes=window.bucket_minutes,
        heartbeat_interval_minutes=HEARTBEAT_INTERVAL_MINUTES,
        buckets=[
            UptimeBucketResponse(
                start=serialize_api_datetime(bucket.start),
                state=bucket.state,
                samples=bucket.samples,
            )
            for bucket in window.buckets
        ],
        uptime_ratio=window.uptime_ratio,
        longest_gap_minutes=window.longest_gap_minutes,
        longest_gap_start=(serialize_api_datetime(window.longest_gap_start) if window.longest_gap_start else None),
    )


@router.get("/stats/detections/activity-heatmap", response_model=DetectionsActivityHeatmapResponse)
@guest_rate_limit()
async def get_detection_activity_heatmap(
    request: Request,
    auth: AuthContext = Depends(get_auth_context_with_legacy),
    span: LeaderboardSpan = Query(
        "week", description=f"Time span for the heatmap. {LEADERBOARD_SPAN_DESCRIPTION} `all`: every stored capture."
    ),
    start_date: CalendarDay | None = Query(
        None,
        description=f"First day (inclusive, required when `span` is `custom`): {CALENDAR_DAY_HELP}",
    ),
    end_date: CalendarDay | None = Query(
        None,
        description=f"Last day (inclusive, required when `span` is `custom`): {CALENDAR_DAY_HELP}",
    ),
    species: Optional[str] = Query(None, max_length=200, description="Limit the grid to one species"),
):
    """Get detection activity grouped by weekday and hour for the leaderboard's span."""
    species_name = species.strip() if species and species.strip() else None
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    user_tz = calendar_timezone(request)

    bounds = {} if auth.is_owner else public_event_query_bounds(now.replace(tzinfo=timezone.utc))
    if span != "all":
        windows = _bounded_span_window(span, now, user_tz, bounds, start_date=start_date, end_date=end_date)
        window_start, window_end, reported_end = windows.start, windows.end, windows.reported_end

    async with get_db() as db:
        repo = DetectionRepository(db)

        if span == "all":
            oldest, _newest = await repo.get_detection_time_bounds(**bounds)
            if oldest:
                window_start = oldest.replace(tzinfo=None)
            else:
                window_start = now
            window_end = now
            reported_end = now

        utc_hourly_counts = (
            [
                # A piece's first bucket can begin before the piece: it counts in the hour the piece opens in.
                (local_hour_start(max(bucket_start, piece_start), user_tz), count)
                for piece_start, piece_end, alignment in hour_alignment_segments(window_start, window_end, user_tz)
                for bucket_start, count in await repo.get_activity_heatmap_utc_hourly_counts(
                    piece_start, piece_end, species_name=species_name, align_minutes=alignment
                )
            ]
            if window_end > window_start
            else []
        )
        grid = weekday_hour_grid(utc_hourly_counts, user_tz)

        return DetectionsActivityHeatmapResponse(
            span=span,
            window_start=window_start.replace(tzinfo=timezone.utc).isoformat(),
            window_end=reported_end.replace(tzinfo=timezone.utc).isoformat(),
            total_count=grid.total_count,
            max_cell_count=grid.max_cell_count,
            species=species_name,
            cells=[
                DetectionsActivityHeatmapCell(day_of_week=cell.day_of_week, hour=cell.hour, count=cell.count)
                for cell in grid.cells
            ],
        )
