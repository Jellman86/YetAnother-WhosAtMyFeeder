from datetime import datetime, timezone
import os
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from app.auth import AuthContext, require_owner
from app.models.capture_diagnostics import (
    CaptureDiagnosticKind,
    CaptureDiagnosticLogResponse,
    RecentCaptureDiagnosticItem,
    RecentCaptureDiagnosticsResponse,
)
from app.models.health_diagnostics import (
    SUPPORT_SNAPSHOT_SCHEMA_VERSION,
    MeasuredHealthProblem,
)
from app.models.service_connections import ServiceConnectionsResponse
from app.routers.stats import SystemTelemetryHistoryResponse, build_system_telemetry_history
from app.services.capture_diagnostics_sanitizer import (
    format_utc_z,
    sanitize_diagnostic_payload,
    sanitize_diagnostic_text,
)
from app.services.capture_diagnostics_service import capture_diagnostics_service
from app.services.error_diagnostics import error_diagnostics_history
from app.services.health_problems import derive_measured_health_problems
from app.services.media_probe import collect_video_sample_diagnostic
from app.services.service_connections import collect_service_connections
from app.utils.diagnostic_redaction import configured_secrets

router = APIRouter(prefix="/diagnostics", tags=["diagnostics"])

WORKSPACE_SCHEMA_VERSION = "2026-03-12.owner-incident-workspace.v1"
BUNDLE_SCHEMA_VERSION = "2026-08-15.owner-diagnostics-bundle.v2"

_BACKFILL_STALE_JOB_SECONDS = 600.0

_VIDEO_DIAGNOSTIC_COMPONENTS = {"auto_video_classifier", "video_classifier"}
_VIDEO_BREAKER_REASON_CODES = {"video_circuit_open", "video_circuit_opened", "circuit_open"}


class DiagnosticDismissalStateResponse(BaseModel):
    dismissed_count: int = Field(description="How many occurrences the dismissal covers; a later one ends it.")
    dismissed_at: str = Field(description="When the owner dismissed it.")


class BackendDiagnosticEventResponse(BaseModel):
    id: str
    source: str
    component: str
    stage: str | None = None
    reason_code: str
    message: str
    severity: Literal["info", "warning", "error", "critical"]
    event_id: str | None = None
    context: dict[str, Any] | None = None
    timestamp: str
    correlation_key: str | None = None
    job_id: str | None = None
    worker_pool: str | None = None
    runtime_recovery: dict[str, Any] | None = None
    snapshot_ref: str | None = None
    count: int = Field(1, description="How many times this fault was recorded; repeats share one entry.")
    first_seen: str | None = Field(None, description="When the first occurrence was recorded.")
    last_seen: str | None = Field(None, description="When the newest occurrence was recorded; equals `timestamp`.")
    dismissed: bool = Field(
        False,
        description="Hidden on Health by the owner. False again once an occurrence newer than the dismissal is recorded.",
    )
    dismissal: DiagnosticDismissalStateResponse | None = Field(None, description="Set while `dismissed` is true.")


class BackendDiagnosticsSnapshotResponse(BaseModel):
    captured_at: str
    capacity: int
    total_events: int = Field(description="Distinct entries held, after repeats are grouped.")
    total_occurrences: int = Field(0, description="Recorded occurrences across every entry held.")
    dismissed_events: int = Field(0, description="Entries held that the owner has dismissed, across every entry held.")
    filtered_events: int
    returned_events: int
    severity_counts: dict[str, int]
    component_counts: dict[str, int]
    events: list[BackendDiagnosticEventResponse]


class VideoClassifierFocusedDiagnosticsResponse(BaseModel):
    circuit_open: bool
    open_until: str | None = None
    failure_count: int
    pending: int
    active: int
    latest_circuit_opened: BackendDiagnosticEventResponse | None = None
    likely_last_error: str | None = None
    candidate_failure_events: list[BackendDiagnosticEventResponse] = Field(default_factory=list)
    recent_events: list[BackendDiagnosticEventResponse] = Field(default_factory=list)


class BackfillFocusedDiagnosticsResponse(BaseModel):
    jobs: list[dict[str, Any]]
    running_jobs: list[dict[str, Any]]
    failed_jobs: list[dict[str, Any]]
    stale_jobs: list[dict[str, Any]]
    has_stale_running_job: bool
    recent_errors: list[BackendDiagnosticEventResponse]
    snapshot_at: str


class FocusedDiagnosticsResponse(BaseModel):
    video_classifier: VideoClassifierFocusedDiagnosticsResponse | None = None
    backfill: BackfillFocusedDiagnosticsResponse | None = None


class DiagnosticsWorkspaceResponse(BaseModel):
    system_telemetry: SystemTelemetryHistoryResponse | None = None
    workspace_schema_version: str
    backend_diagnostics: BackendDiagnosticsSnapshotResponse
    focused_diagnostics: FocusedDiagnosticsResponse
    health: dict[str, Any]
    connections: ServiceConnectionsResponse | None = None
    classifier: dict[str, Any]
    taxonomy_repair: dict[str, Any]
    maintenance_coordinator: dict[str, Any]
    startup_warnings: list[dict[str, Any]]


class DiagnosticsBundleSummaryResponse(BaseModel):
    health_status: str
    diagnostic_events: int
    startup_warning_count: int
    backfill_stale_jobs: int
    backfill_running_jobs: int
    backfill_failed_jobs: int
    video_sample_format: str = "unknown"
    dismissed_events: int = 0


class DiagnosticsBundleServerResponse(BaseModel):
    service: str
    version: str
    startup_instance_id: str


class MediaSampleResponse(BaseModel):
    """How this instance's clips are packaged.

    Safari refuses HEVC tagged `hev1` in a video element while QuickTime plays
    it, so a report of "the download works but the page does not" is answered
    here rather than by asking for ffprobe output.
    """

    available: bool = False
    event_id: str | None = None
    source: str | None = None
    bytes_read: int = 0
    codec_tag: str | None = None
    codec: str | None = None
    safari_compatible: bool | None = None
    note: str = ""


class DiagnosticsBundleResponse(BaseModel):
    system_telemetry: SystemTelemetryHistoryResponse | None = None
    schema_version: str
    generated_at: str
    summary: DiagnosticsBundleSummaryResponse
    server: DiagnosticsBundleServerResponse
    workspace: DiagnosticsWorkspaceResponse
    health: dict[str, Any]
    classifier: dict[str, Any]
    taxonomy_repair: dict[str, Any]
    maintenance_coordinator: dict[str, Any]
    startup_warnings: list[dict[str, Any]]
    backend_diagnostics: BackendDiagnosticsSnapshotResponse
    focused_diagnostics: FocusedDiagnosticsResponse
    media_sample: MediaSampleResponse


class ClearDiagnosticsWorkspaceResponse(BaseModel):
    cleared_events: int
    remaining_events: int


DiagnosticEntryId = Annotated[str, Field(min_length=1, max_length=64)]


class DiagnosticDismissalEntryRequest(BaseModel):
    id: DiagnosticEntryId
    count: int = Field(ge=1, strict=True, description="How many occurrences the owner saw, the entry's `count`.")


class DismissDiagnosticsRequest(BaseModel):
    entries: list[DiagnosticDismissalEntryRequest] = Field(min_length=1, max_length=200)


class DiagnosticDismissalResponse(BaseModel):
    id: str
    component: str
    reason_code: str
    dismissed_count: int
    dismissed_at: str


class DismissDiagnosticsResponse(BaseModel):
    dismissed: list[DiagnosticDismissalResponse]
    missing: list[str] = Field(description="Entries no longer in the history, so there was nothing to dismiss.")


class RestoreDiagnosticsRequest(BaseModel):
    ids: list[DiagnosticEntryId] = Field(min_length=1, max_length=200)


class RestoreDiagnosticsResponse(BaseModel):
    restored: list[str] = Field(description="Entries that were dismissed and now show again.")


class DiagnosticsHealthDetailResponse(BaseModel):
    """Owner-only live subsystem health, connections, and measured problems."""

    generated_at: str
    health: dict[str, Any]
    connections: ServiceConnectionsResponse
    measured_problems: list[MeasuredHealthProblem]


class SupportSnapshotResponse(BaseModel):
    """Owner-only sanitized support snapshot without Frigate probes or incident sprawl."""

    schema_version: str = SUPPORT_SNAPSHOT_SCHEMA_VERSION
    generated_at: str
    app_version: str
    health: dict[str, Any]
    connections: ServiceConnectionsResponse
    measured_problems: list[MeasuredHealthProblem]
    system_telemetry: SystemTelemetryHistoryResponse | None = None
    recent_captures: list[RecentCaptureDiagnosticItem]


def _is_video_diagnostic_event(event: dict[str, Any]) -> bool:
    component = str(event.get("component") or "").strip().lower()
    worker_pool = str(event.get("worker_pool") or "").strip().lower()
    return component in _VIDEO_DIAGNOSTIC_COMPONENTS or worker_pool == "video"


def _video_failure_reason(event: dict[str, Any]) -> str | None:
    if event.get("severity") not in {"warning", "error", "critical"}:
        return None
    context = event.get("context")
    context = context if isinstance(context, dict) else {}
    if context.get("snapshot_fallback_recovered") is True:
        return None
    reason = str(event.get("reason_code") or "").strip()
    if reason.lower() == "video_circuit_opened":
        cause = context.get("last_error")
        if isinstance(cause, str):
            return cause.strip() or None
        return None
    if reason.lower() in _VIDEO_BREAKER_REASON_CODES | {"native_cpu_recovery_degraded"}:
        return None
    return reason or None


def _copy_event(event: dict[str, Any] | None) -> dict[str, Any] | None:
    return dict(event) if isinstance(event, dict) else None


def _build_video_classifier_focus(
    backend_snapshot: dict[str, Any],
    health: dict[str, Any],
) -> dict[str, Any]:
    events = backend_snapshot.get("events") if isinstance(backend_snapshot, dict) else []
    health_video = health.get("video_classifier") if isinstance(health, dict) else {}
    health_video = health_video if isinstance(health_video, dict) else {}

    video_events = [
        _copy_event(event) for event in events if isinstance(event, dict) and _is_video_diagnostic_event(event)
    ]
    video_events = [event for event in video_events if event is not None]
    recent_events = video_events[:8]

    latest_circuit_opened = next(
        (
            _copy_event(event)
            for event in video_events
            if str(event.get("reason_code") or "").strip().lower() == "video_circuit_opened"
        ),
        None,
    )
    candidate_failure_events = [
        event
        for event in video_events
        if str(event.get("reason_code") or "").strip().lower() not in _VIDEO_BREAKER_REASON_CODES
        and _video_failure_reason(event) is not None
    ][:5]
    likely_last_error = next(
        (reason for event in video_events if (reason := _video_failure_reason(event)) is not None), None
    )

    return {
        "circuit_open": bool(health_video.get("circuit_open")),
        "open_until": health_video.get("open_until") or None,
        "failure_count": int(health_video.get("failure_count") or 0),
        "pending": int(health_video.get("pending") or 0),
        "active": int(health_video.get("active") or 0),
        "latest_circuit_opened": latest_circuit_opened,
        "likely_last_error": likely_last_error,
        "candidate_failure_events": candidate_failure_events,
        "recent_events": recent_events,
    }


def _build_backfill_focus(backend_snapshot: dict[str, Any]) -> dict[str, Any]:
    from app.routers.backfill import _JOB_STORE

    now_iso = datetime.now(timezone.utc).isoformat()

    jobs: list[dict[str, Any]] = []
    stale_jobs: list[dict[str, Any]] = []

    for job in _JOB_STORE.values():
        job_dict = job.model_dump()
        started_at_str = job_dict.get("started_at")
        age_seconds: float | None = None
        if started_at_str and job_dict.get("status") == "running":
            try:
                started_dt = datetime.fromisoformat(started_at_str)
                age_seconds = (datetime.now(timezone.utc) - started_dt).total_seconds()
                job_dict["age_seconds"] = round(age_seconds, 1)
            except (ValueError, TypeError):
                pass
        jobs.append(job_dict)
        if (
            job_dict.get("status") == "running"
            and isinstance(age_seconds, float)
            and age_seconds >= _BACKFILL_STALE_JOB_SECONDS
        ):
            stale_jobs.append(job_dict)

    running_jobs = [j for j in jobs if j.get("status") == "running"]
    failed_jobs = [j for j in jobs if j.get("status") == "failed"]

    events = backend_snapshot.get("events") if isinstance(backend_snapshot, dict) else []
    recent_errors = [
        _copy_event(ev) for ev in events if isinstance(ev, dict) and str(ev.get("source") or "").lower() == "backfill"
    ][:8]
    recent_errors = [ev for ev in recent_errors if ev is not None]

    return {
        "jobs": jobs,
        "running_jobs": running_jobs,
        "failed_jobs": failed_jobs,
        "stale_jobs": stale_jobs,
        "has_stale_running_job": len(stale_jobs) > 0,
        "recent_errors": recent_errors,
        "snapshot_at": now_iso,
    }


async def _collect_workspace_payload(limit: int) -> dict[str, Any]:
    from app.main import collect_health_payload
    from app.routers.classifier import classifier_service
    from app.routers.settings import canonical_identity_repair_service
    from app.services.maintenance_coordinator import maintenance_coordinator

    # Measured first, so the health verdict below already counts a Frigate that stopped answering.
    connections = await collect_service_connections(refresh_frigate=True)
    health = await collect_health_payload()
    backend_diagnostics = error_diagnostics_history.snapshot(limit=limit)
    taxonomy_repair = canonical_identity_repair_service.get_status()
    maintenance_status = await maintenance_coordinator.get_status()
    return {
        "workspace_schema_version": WORKSPACE_SCHEMA_VERSION,
        "system_telemetry": build_system_telemetry_history().model_dump(),
        "backend_diagnostics": backend_diagnostics,
        "focused_diagnostics": {
            "video_classifier": _build_video_classifier_focus(backend_diagnostics, health),
            "backfill": _build_backfill_focus(backend_diagnostics),
        },
        "health": health,
        "connections": connections.model_dump(),
        "classifier": await classifier_service.collect_status(),
        "taxonomy_repair": taxonomy_repair,
        "maintenance_coordinator": maintenance_status,
        "startup_warnings": health.get("startup_warnings") or [],
    }


async def _collect_bundle_payload(limit: int) -> dict[str, Any]:
    workspace = await _collect_workspace_payload(limit)
    health = workspace.get("health") if isinstance(workspace, dict) else {}
    health = health if isinstance(health, dict) else {}
    backend_diagnostics = workspace.get("backend_diagnostics") if isinstance(workspace, dict) else {}
    backend_diagnostics = backend_diagnostics if isinstance(backend_diagnostics, dict) else {}
    classifier = workspace.get("classifier") if isinstance(workspace, dict) else {}
    classifier = classifier if isinstance(classifier, dict) else {}
    taxonomy_repair = workspace.get("taxonomy_repair") if isinstance(workspace, dict) else {}
    taxonomy_repair = taxonomy_repair if isinstance(taxonomy_repair, dict) else {}
    maintenance_status = workspace.get("maintenance_coordinator") if isinstance(workspace, dict) else {}
    maintenance_status = maintenance_status if isinstance(maintenance_status, dict) else {}
    startup_warnings = workspace.get("startup_warnings") if isinstance(workspace, dict) else []
    startup_warnings = startup_warnings if isinstance(startup_warnings, list) else []

    media_sample = await collect_video_sample_diagnostic()

    focused = workspace.get("focused_diagnostics") or {}
    backfill_focus = focused.get("backfill") if isinstance(focused, dict) else {}
    backfill_focus = backfill_focus if isinstance(backfill_focus, dict) else {}

    return {
        "schema_version": BUNDLE_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "summary": {
            "health_status": health.get("status") or "unknown",
            "diagnostic_events": int(backend_diagnostics.get("returned_events") or 0),
            "startup_warning_count": len(startup_warnings),
            "backfill_stale_jobs": len(backfill_focus.get("stale_jobs") or []),
            "backfill_running_jobs": len(backfill_focus.get("running_jobs") or []),
            "backfill_failed_jobs": len(backfill_focus.get("failed_jobs") or []),
            "video_sample_format": media_sample.get("codec_tag") or "unknown",
            "dismissed_events": int(backend_diagnostics.get("dismissed_events") or 0),
        },
        "server": {
            "service": health.get("service") or "unknown",
            "version": health.get("version") or "unknown",
            "startup_instance_id": health.get("startup_instance_id") or "unknown",
        },
        "workspace": workspace,
        "system_telemetry": workspace.get("system_telemetry"),
        "health": health,
        "classifier": classifier,
        "taxonomy_repair": taxonomy_repair,
        "maintenance_coordinator": maintenance_status,
        "startup_warnings": startup_warnings,
        "backend_diagnostics": backend_diagnostics,
        "focused_diagnostics": workspace.get("focused_diagnostics") or {},
        "media_sample": media_sample,
    }


@router.get("/errors", response_model=BackendDiagnosticsSnapshotResponse)
async def get_error_diagnostics_history(
    limit: int = Query(default=200, ge=1, le=1000),
    source: str | None = Query(default=None),
    component: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    _auth: AuthContext = Depends(require_owner),
):
    """Return recent backend diagnostics events for operator troubleshooting."""
    return error_diagnostics_history.snapshot(
        limit=limit,
        source=source,
        component=component,
        severity=severity,
    )


@router.get("/workspace", response_model=DiagnosticsWorkspaceResponse, deprecated=True)
async def get_owner_workspace_diagnostics(
    limit: int = Query(default=200, ge=1, le=1000),
    _auth: AuthContext = Depends(require_owner),
):
    """Return bounded diagnostics evidence for the owner incident workspace."""
    return await _collect_workspace_payload(limit)


@router.get("/connections", response_model=ServiceConnectionsResponse)
async def get_service_connections(
    _auth: AuthContext = Depends(require_owner),
) -> ServiceConnectionsResponse:
    """Whether the MQTT broker session is up and Frigate's API answers, as last measured.

    A Frigate reading older than a minute is refreshed with one short request first.
    """
    return await collect_service_connections(refresh_frigate=True)


@router.get("/bundle", response_model=DiagnosticsBundleResponse)
async def get_owner_diagnostics_bundle(
    limit: int = Query(default=200, ge=1, le=1000),
    _auth: AuthContext = Depends(require_owner),
):
    """Return the full owner diagnostics bundle as one exportable JSON payload."""
    return await _collect_bundle_payload(limit)


@router.post("/clear", response_model=ClearDiagnosticsWorkspaceResponse, deprecated=True)
async def clear_owner_workspace_diagnostics(
    _auth: AuthContext = Depends(require_owner),
):
    """Clear bounded backend diagnostics history for the owner workspace."""
    cleared_events = error_diagnostics_history.clear()
    return {
        "cleared_events": cleared_events,
        "remaining_events": 0,
    }


@router.post("/dismissals", response_model=DismissDiagnosticsResponse, deprecated=True)
async def dismiss_owner_workspace_diagnostics(
    body: DismissDiagnosticsRequest,
    _auth: AuthContext = Depends(require_owner),
):
    """Hide backend history entries on Health for everyone, each up to the occurrences the owner saw.

    Nothing is deleted: a newer occurrence shows the entry again, restore shows it now, and
    clearing the error history removes the dismissals with everything else.
    """
    result = error_diagnostics_history.dismiss([(entry.id, entry.count) for entry in body.entries])
    return {"dismissed": result.dismissed, "missing": result.missing}


@router.post("/dismissals/restore", response_model=RestoreDiagnosticsResponse, deprecated=True)
async def restore_owner_workspace_diagnostics(
    body: RestoreDiagnosticsRequest,
    _auth: AuthContext = Depends(require_owner),
):
    """Show dismissed backend history entries on Health again."""
    return {"restored": error_diagnostics_history.restore(body.ids)}


async def _collect_sanitized_health_detail() -> tuple[
    dict[str, Any],
    ServiceConnectionsResponse,
    list[MeasuredHealthProblem],
]:
    from app.main import collect_health_payload

    connections = await collect_service_connections(refresh_frigate=True)
    raw_health = await collect_health_payload()
    try:
        secrets = configured_secrets()
    except Exception:
        secrets = ()

    if connections.mqtt.last_error:
        connections = connections.model_copy(
            update={
                "mqtt": connections.mqtt.model_copy(
                    update={"last_error": sanitize_diagnostic_text(connections.mqtt.last_error, secrets=secrets)}
                )
            }
        )

    sanitized_health = sanitize_diagnostic_payload(
        raw_health,
        secrets=secrets,
        max_depth=12,
        max_nodes=4096,
        max_items=256,
    )
    health_dict = sanitized_health if isinstance(sanitized_health, dict) else {}
    measured_problems = derive_measured_health_problems(health_dict, connections, secrets=secrets)
    return health_dict, connections, measured_problems


@router.get("/health", response_model=DiagnosticsHealthDetailResponse)
async def get_diagnostics_health_detail(
    response: Response,
    _auth: AuthContext = Depends(require_owner),
) -> DiagnosticsHealthDetailResponse:
    """Return owner-only live subsystem health, connections, and live measured problems."""
    response.headers["Cache-Control"] = "private, no-store"
    health, connections, measured_problems = await _collect_sanitized_health_detail()
    return DiagnosticsHealthDetailResponse(
        generated_at=format_utc_z(datetime.now(timezone.utc)),
        health=health,
        connections=connections,
        measured_problems=measured_problems,
    )


@router.get("/snapshot", response_model=SupportSnapshotResponse)
async def get_support_diagnostics_snapshot(
    response: Response,
    _auth: AuthContext = Depends(require_owner),
) -> SupportSnapshotResponse:
    """Return a sanitized owner-only support snapshot without triggering Frigate media probes."""
    response.headers["Cache-Control"] = "private, no-store"
    health, connections, measured_problems = await _collect_sanitized_health_detail()
    recent = await capture_diagnostics_service.list_recent_captures(limit=20)
    app_version = str(health.get("version") or os.environ.get("APP_VERSION") or "unknown")
    return SupportSnapshotResponse(
        schema_version=SUPPORT_SNAPSHOT_SCHEMA_VERSION,
        generated_at=format_utc_z(datetime.now(timezone.utc)),
        app_version=app_version,
        health=health,
        connections=connections,
        measured_problems=measured_problems,
        system_telemetry=build_system_telemetry_history(),
        recent_captures=recent.items,
    )


@router.get("/captures/recent", response_model=RecentCaptureDiagnosticsResponse)
async def list_recent_capture_diagnostics(
    response: Response,
    limit: int = Query(default=25, ge=1, le=100),
    kind: CaptureDiagnosticKind | None = Query(default=None),
    _auth: AuthContext = Depends(require_owner),
) -> RecentCaptureDiagnosticsResponse:
    """Return bounded recent bird and Garden captures enriched with trace summaries.

    Includes soft-hidden bird detections with ``outcome="hidden"`` because this
    endpoint is strictly owner-only diagnostics. Excludes blocked Garden captures
    and orphan traces.
    """
    response.headers["Cache-Control"] = "private, no-store"
    return await capture_diagnostics_service.list_recent_captures(limit=limit, kind=kind)


@router.get("/captures/bird/{event_id}", response_model=CaptureDiagnosticLogResponse)
async def get_bird_capture_diagnostics(
    event_id: str,
    response: Response,
    _auth: AuthContext = Depends(require_owner),
) -> CaptureDiagnosticLogResponse:
    """Return the sanitized per-capture diagnostic timeline and evidence for a bird detection."""
    response.headers["Cache-Control"] = "private, no-store"
    report = await capture_diagnostics_service.get_bird_diagnostics(event_id)
    if report is None:
        raise HTTPException(
            status_code=404,
            detail="Bird capture not found",
            headers={"Cache-Control": "private, no-store"},
        )
    return report


@router.get("/captures/garden/{capture_id}", response_model=CaptureDiagnosticLogResponse)
async def get_garden_capture_diagnostics(
    capture_id: str,
    response: Response,
    _auth: AuthContext = Depends(require_owner),
) -> CaptureDiagnosticLogResponse:
    """Return the sanitized per-capture diagnostic timeline and evidence for a Garden capture."""
    response.headers["Cache-Control"] = "private, no-store"
    report = await capture_diagnostics_service.get_garden_diagnostics(capture_id)
    if report is None:
        raise HTTPException(
            status_code=404,
            detail="Garden capture not found",
            headers={"Cache-Control": "private, no-store"},
        )
    return report
