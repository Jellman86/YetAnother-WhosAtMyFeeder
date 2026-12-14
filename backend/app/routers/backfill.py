from datetime import datetime, timedelta, timezone, tzinfo
from typing import Literal, Optional, List
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
import structlog
import asyncio
from uuid import uuid4

from app.utils.diagnostic_redaction import safe_error_message
from app.services.backfill_service import BackfillService
from app.services.i18n_service import i18n_service
from app.services.media_cache import media_cache
from app.services.weather_service import weather_service
from app.repositories.detection_repository import DetectionRepository
from app.repositories.maintenance_job_repository import MaintenanceJobRepository
from app.services.maintenance_run_history import BACKFILL_JOB_KINDS
from app.database import get_db
from app.utils.language import get_user_language
from app.auth import require_owner, AuthContext
from app.services.broadcaster import broadcaster
from app.services.mqtt_service import mqtt_service
from app.services.auto_video_classifier_service import auto_video_classifier
from app.services.canonical_identity_repair_service import canonical_identity_repair_service
from app.services.error_diagnostics import error_diagnostics_history
from app.services.maintenance_coordinator import maintenance_coordinator
from app.utils.tasks import create_background_task
from app.utils.timezone import calendar_timezone

router = APIRouter()
log = structlog.get_logger()

# Use shared classifier instance — BackfillService resolves it lazily on
# every access so a settings-driven reload that calls shutdown_classifier()
# (issue #50) doesn't leave us holding a closed coordinator.
backfill_service = BackfillService()


class BackfillJobStatus(BaseModel):
    id: str
    kind: str
    status: str
    processed: int = 0
    total: int = 0
    new_detections: int = 0
    updated: int = 0
    skipped: int = 0
    skipped_reasons: dict[str, int] = Field(default_factory=dict)
    errors: int = 0
    error_reasons: dict[str, int] = Field(default_factory=dict)
    message: str = ""
    started_at: Optional[str] = None
    last_progress_at: Optional[str] = None
    finished_at: Optional[str] = None


class BackfillResetCacheStats(BaseModel):
    snapshots_deleted: int
    clips_deleted: int
    bytes_freed: int


class BackfillResetPreviewResponse(BaseModel):
    """What a reset would delete right now, counted over the reset's own scope."""

    detection_count: int = Field(description="Every detection row a reset removes, hidden ones included.")


class BackfillResetResponse(BaseModel):
    status: str
    message: str
    deleted_count: int
    cache_stats: BackfillResetCacheStats


class BackfillResetCountChanged(BaseModel):
    """The count the owner confirmed no longer holds. Nothing was deleted."""

    code: Literal["reset_count_changed"] = "reset_count_changed"
    detection_count: int = Field(description="What a reset would delete now, to ask the owner again with.")


class BackfillResetRefusal(BaseModel):
    """A reset that did not run: the confirmed count changed, or another reset is under way."""

    detail: BackfillResetCountChanged | str


_JOB_STORE: dict[str, BackfillJobStatus] = {}
_LATEST_JOB_BY_KIND: dict[str, str] = {}
_JOB_TASKS: dict[str, asyncio.Task] = {}
_JOB_LOCK = asyncio.Lock()
_RESET_IN_PROGRESS = False
BACKFILL_DEPRIORITIZED_AGE_SECONDS = 15.0
BACKFILL_STALLED_AGE_SECONDS = 90.0
BACKFILL_STALE_JOB_AGE_SECONDS = 600.0
BACKFILL_WATCHDOG_INTERVAL_SECONDS = 60.0
WEATHER_FOLLOWUP_RETRY_SECONDS = 2.0
BACKFILL_JOB_HISTORY_LIMIT = 100
_stale_job_ids_reported: set[str] = set()


def _check_stale_backfill_jobs() -> None:
    now = datetime.now(timezone.utc)
    for job in _JOB_STORE.values():
        if job.status != "running":
            continue
        progress_at = job.last_progress_at or job.started_at
        if not progress_at or job.id in _stale_job_ids_reported:
            continue
        try:
            progress_dt = datetime.fromisoformat(progress_at)
            age = (now - progress_dt).total_seconds()
        except (ValueError, TypeError):
            continue
        if age >= BACKFILL_STALE_JOB_AGE_SECONDS:
            _stale_job_ids_reported.add(job.id)
            log.warning(
                "Stale backfill job detected",
                job_id=job.id,
                kind=job.kind,
                processed=job.processed,
                total=job.total,
                idle_seconds=round(age, 1),
            )
            error_diagnostics_history.record(
                source="backfill",
                component=job.kind,
                stage="watchdog",
                reason_code="stale_job",
                message=f"Backfill job has made no progress for {int(age)}s",
                severity="warning",
                context={
                    "job_id": job.id,
                    "kind": job.kind,
                    "processed": job.processed,
                    "total": job.total,
                    "idle_seconds": round(age, 1),
                },
            )


async def _backfill_watchdog_loop() -> None:
    while True:
        await asyncio.sleep(BACKFILL_WATCHDOG_INTERVAL_SECONDS)
        try:
            _check_stale_backfill_jobs()
        except Exception:
            pass


def start_watchdog() -> None:
    create_background_task(_backfill_watchdog_loop(), name="backfill_stale_job_watchdog")


def _maintenance_holder_id(kind: str, job_id: str) -> str:
    return f"{kind}:{job_id}"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _touch_job(job: BackfillJobStatus) -> None:
    job.last_progress_at = _now_iso()
    _stale_job_ids_reported.discard(job.id)


async def _track_job(job: BackfillJobStatus) -> None:
    if not job.started_at:
        job.started_at = _now_iso()
    _touch_job(job)
    _JOB_STORE[job.id] = job
    _LATEST_JOB_BY_KIND[job.kind] = job.id
    await _persist_job(job)


def _prune_terminal_jobs() -> None:
    """Bound in-process status history while retaining running and latest jobs."""
    terminal_jobs = sorted(
        (job for job in _JOB_STORE.values() if job.status != "running"),
        key=lambda job: job.finished_at or job.started_at or "",
        reverse=True,
    )
    retained_ids = {job.id for job in terminal_jobs[:BACKFILL_JOB_HISTORY_LIMIT]}
    retained_ids.update(_LATEST_JOB_BY_KIND.values())
    for job_id, job in list(_JOB_STORE.items()):
        if job.status == "running" or job_id in retained_ids:
            continue
        _JOB_STORE.pop(job_id, None)
        _stale_job_ids_reported.discard(job_id)


def _job_payload(job: BackfillJobStatus) -> dict:
    return job.model_dump()


async def _persist_job(job: BackfillJobStatus) -> None:
    async with get_db() as db:
        await MaintenanceJobRepository(db).save(_job_payload(job))


async def _publish_job(event_type: str, job: BackfillJobStatus) -> None:
    await _persist_job(job)
    await broadcaster.broadcast({"type": event_type, "data": _job_payload(job)})


async def recover_job_history() -> None:
    async with get_db() as db:
        repo = MaintenanceJobRepository(db)
        await repo.recover_interrupted()
        history = await repo.recent(kinds=BACKFILL_JOB_KINDS)
    for payload in history:
        job = BackfillJobStatus.model_validate(payload)
        _JOB_STORE[job.id] = job
        _LATEST_JOB_BY_KIND.setdefault(job.kind, job.id)


async def _register_request_task(task_id: str) -> bool:
    """Track synchronous request work so reset can cancel and await it safely."""
    async with _JOB_LOCK:
        if _RESET_IN_PROGRESS:
            return False
        task = asyncio.current_task()
        if task is None:
            return False
        _JOB_TASKS[task_id] = task
        return True


def _unregister_request_task(task_id: str) -> None:
    current = asyncio.current_task()
    if _JOB_TASKS.get(task_id) is current:
        _JOB_TASKS.pop(task_id, None)


async def _get_running_job(kind: str) -> Optional[BackfillJobStatus]:
    job_id = _LATEST_JOB_BY_KIND.get(kind)
    if not job_id:
        return None
    job = _JOB_STORE.get(job_id)
    if job and job.status == "running":
        return job
    return None


def _maintenance_busy_message() -> str:
    guard = _maintenance_guardrail_status()
    message = str(guard.get("maintenance_status_message") or "").strip()
    return message or "Maintenance work is already in progress."


def _maintenance_guardrail_status() -> dict:
    def _derive(status: dict) -> dict:
        pending_maintenance = int(status.get("pending_maintenance") or 0)
        active_maintenance = int(status.get("active_maintenance") or 0)
        oldest_pending_age = status.get("oldest_maintenance_pending_age_seconds")
        maintenance_state = str(status.get("maintenance_state") or "idle")
        return {
            **status,
            "reject_new_work": bool(
                status.get("maintenance_circuit_open")
                or maintenance_state == "stalled"
                or pending_maintenance >= 25
                or (isinstance(oldest_pending_age, (int, float)) and oldest_pending_age >= 45.0)
            ),
            "coalesce_analyze_unknowns": bool(pending_maintenance > 0 or active_maintenance > 0),
        }

    guard_getter = getattr(auto_video_classifier, "get_maintenance_guardrail_status", None)
    if callable(guard_getter):
        guard = guard_getter()
        if isinstance(guard, dict):
            if "reject_new_work" in guard and "coalesce_analyze_unknowns" in guard:
                return guard
            return _derive(guard)

    status_getter = getattr(auto_video_classifier, "get_status", None)
    if callable(status_getter):
        status = status_getter()
        if isinstance(status, dict):
            return _derive(status)
    return {}


class BackfillRequest(BaseModel):
    date_range: str = Field(default="week", description="Date range preset: 'day', 'week', 'month', or 'custom'")
    start_date: Optional[str] = Field(default=None, description="Start date for custom range (YYYY-MM-DD)")
    end_date: Optional[str] = Field(default=None, description="End date for custom range (YYYY-MM-DD)")
    cameras: Optional[List[str]] = Field(
        default=None, description="Optional list of cameras to backfill (defaults to configured cameras)"
    )


class BackfillResponse(BaseModel):
    status: str
    processed: int
    new_detections: int
    updated: int = 0
    skipped: int
    errors: int
    skipped_reasons: dict[str, int] = Field(default_factory=dict)
    error_reasons: dict[str, int] = Field(default_factory=dict)
    message: str


class WeatherBackfillRequest(BaseModel):
    date_range: str = Field(default="week", description="Date range preset: 'day', 'week', 'month', or 'custom'")
    start_date: Optional[str] = Field(default=None, description="Start date for custom range (YYYY-MM-DD)")
    end_date: Optional[str] = Field(default=None, description="End date for custom range (YYYY-MM-DD)")
    only_missing: bool = Field(default=True, description="Only fill detections missing weather fields")


class WeatherBackfillResponse(BaseModel):
    status: str
    processed: int
    updated: int
    skipped: int
    errors: int
    error_reasons: dict[str, int] = Field(default_factory=dict)
    message: str


def _build_skipped_message(skipped: int, skipped_reasons: Optional[dict[str, int]] = None) -> str:
    """Build a human-readable skipped summary from reason counters."""
    if skipped <= 0:
        return ""

    reasons = {str(k): int(v) for k, v in (skipped_reasons or {}).items() if k and int(v) > 0}
    if not reasons:
        return f"{skipped} skipped"

    already_exists = reasons.pop("already_exists", 0)
    invalid_scores = reasons.pop("invalid_score", 0)
    low_confidence = reasons.pop("low_confidence", 0)
    other_skips = sum(reasons.values())

    parts: list[str] = []
    if already_exists > 0:
        parts.append(f"{already_exists} already existed")
    if invalid_scores > 0:
        parts.append(f"{invalid_scores} had invalid classifier scores")
    if low_confidence > 0:
        parts.append(f"{low_confidence} were below the confidence threshold")
    if other_skips > 0:
        parts.append(f"{other_skips} skipped by filters/validation")

    if not parts:
        return f"{skipped} skipped"
    return ", ".join(parts)


def _build_running_message(job: BackfillJobStatus, classifier_status: Optional[dict] = None) -> str:
    classifier_status = classifier_status or {}
    total = max(0, int(job.total or 0))
    processed = max(0, int(job.processed or 0))
    worker_pools = classifier_status.get("worker_pools") or {}
    live_worker = worker_pools.get("live") or {}
    background_worker = worker_pools.get("background") or {}
    worker_recovery_active = bool(live_worker.get("circuit_open")) or bool(background_worker.get("circuit_open"))

    if job.kind == "weather":
        if total <= 0:
            return "Scanning detections for missing weather"
        return "Filling weather history"

    background_status = classifier_status.get("background") or {}
    oldest_queued_age = background_status.get("oldest_queued_age_seconds")
    if (
        classifier_status.get("background_throttled")
        and processed <= 0
        and isinstance(oldest_queued_age, (int, float))
        and oldest_queued_age >= BACKFILL_STALLED_AGE_SECONDS
    ):
        return "Stalled while waiting for maintenance classifier capacity"
    if (
        classifier_status.get("background_throttled")
        and processed <= 0
        and isinstance(oldest_queued_age, (int, float))
        and oldest_queued_age >= BACKFILL_DEPRIORITIZED_AGE_SECONDS
    ):
        return "Deprioritized while live detections keep classifier capacity"
    if total <= 0:
        return "Scanning historical events"
    if worker_recovery_active and processed <= 0:
        return "Paused while classifier workers recover"
    if worker_recovery_active:
        return "Waiting for classifier workers to recover"
    if classifier_status.get("background_throttled") and processed <= 0:
        return "Paused while live detections use classifier capacity"
    if classifier_status.get("background_throttled"):
        return "Throttled by live detections"
    if processed <= 0:
        return f"Queued {total} historical event(s)"
    return "Processing historical events"


def _build_error_message(errors: int, error_reasons: Optional[dict[str, int]] = None) -> str:
    if errors <= 0:
        return ""

    reasons = {str(k): int(v) for k, v in (error_reasons or {}).items() if k and int(v) > 0}
    if not reasons:
        return f"{errors} error(s)"

    labels = [
        ("fetch_snapshot_failed", "missing snapshots"),
        ("background_image_worker_unavailable", "classifier worker unavailable"),
        ("background_image_worker_startup_timeout", "classifier startup timeout"),
        ("background_image_worker_timed_out", "classifier worker timeout"),
        ("background_image_lease_expired", "classifier lease expiry"),
        ("background_image_overloaded", "classifier overload"),
        ("background_image_circuit_open", "classifier recovery pause"),
        ("background_image_model_unavailable", "classifier model unavailable"),
        ("classification_failed", "empty classifier result"),
        ("timeout", "timed out"),
        ("exception", "processing exception"),
    ]
    parts: list[str] = []
    for reason_code, label in labels:
        count = reasons.pop(reason_code, 0)
        if count > 0:
            parts.append(f"{count} {label}")
    other_errors = sum(reasons.values())
    if other_errors > 0:
        parts.append(f"{other_errors} other error(s)")
    return ", ".join(parts) if parts else f"{errors} error(s)"


def _resolve_date_range(
    date_range: str,
    start_date: Optional[str],
    end_date: Optional[str],
    lang: str,
    *,
    user_timezone: tzinfo = timezone.utc,
) -> tuple[datetime, datetime]:
    now = datetime.now(timezone.utc)
    if date_range == "day":
        return now - timedelta(days=1), now
    if date_range == "week":
        return now - timedelta(weeks=1), now
    if date_range == "month":
        return now - timedelta(days=30), now
    if date_range == "custom":
        if not start_date or not end_date:
            raise HTTPException(
                status_code=400, detail=i18n_service.translate("errors.backfill.invalid_time_range", lang)
            )
        try:
            start_day = datetime.strptime(start_date, "%Y-%m-%d").date()
            end_day = datetime.strptime(end_date, "%Y-%m-%d").date()
            start = datetime.combine(start_day, datetime.min.time(), tzinfo=user_timezone)
            end = datetime.combine(end_day + timedelta(days=1), datetime.min.time(), tzinfo=user_timezone)
            return start.astimezone(timezone.utc), end.astimezone(timezone.utc)
        except ValueError:
            raise HTTPException(
                status_code=400, detail=i18n_service.translate("errors.backfill.invalid_time_range", lang)
            )
    raise HTTPException(status_code=400, detail=i18n_service.translate("errors.backfill.invalid_time_range", lang))


@router.get("/backfill/reset/preview", response_model=BackfillResetPreviewResponse)
async def preview_reset(_auth: AuthContext = Depends(require_owner)) -> BackfillResetPreviewResponse:
    """How many detections a reset would delete: the number its confirmation states. Owner only."""
    async with get_db() as db:
        return BackfillResetPreviewResponse(detection_count=await DetectionRepository(db).count_all())


@router.delete(
    "/backfill/reset",
    response_model=BackfillResetResponse,
    responses={
        409: {
            "model": BackfillResetRefusal,
            "description": (
                "Nothing was deleted. Either `expected_count` is no longer the number of detections "
                "(`detail.code` is `reset_count_changed` and `detail.detection_count` is the current "
                "number), or a reset is already in progress (`detail` is a sentence)."
            ),
        }
    },
)
async def reset_database(
    request: Request,
    expected_count: int | None = Query(
        None,
        ge=0,
        description="The detection count the owner was shown. The reset is refused if it no longer holds.",
    ),
    _auth: AuthContext = Depends(require_owner),
) -> BackfillResetResponse:
    """
    Reset the database: Delete ALL detections and clear media cache. Owner only.

    With `expected_count`, nothing is deleted unless that is still the number of detections once
    ingest has stopped: a 409 carries the current count so the owner can be asked again.
    """
    global _RESET_IN_PROGRESS
    async with _JOB_LOCK:
        if _RESET_IN_PROGRESS:
            raise HTTPException(status_code=409, detail="A database reset is already in progress.")
        _RESET_IN_PROGRESS = True
        current_task = asyncio.current_task()
        tasks = [task for task in set(_JOB_TASKS.values()) if task is not current_task and not task.done()]
        for task in tasks:
            task.cancel()

    mqtt_service.pause()
    try:
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await auto_video_classifier.reset_state()

        # Pausing ingest does not drain a handler that is already running, so the repository
        # compares and deletes inside one write-locked transaction: the number confirmed is the
        # number deleted, or nothing is.
        async with get_db() as db:
            deleted_count, current_count = await DetectionRepository(db).delete_all_if_count_is(expected_count)
        if deleted_count is None:
            raise HTTPException(
                status_code=409,
                detail=BackfillResetCountChanged(detection_count=current_count).model_dump(),
            )
        from app.services.review_queue_cache import invalidate_review_queue_cache

        invalidate_review_queue_cache()

        # Clear media cache, and the favourite archive: a reset is the one action meant to leave nothing.
        cache_stats = await media_cache.clear_all()
        from app.services.archive_service import archive_service

        archive_stats = await archive_service.remove_all()

        log.warning(
            "Database reset triggered by user",
            deleted_detections=deleted_count,
            cache_stats=cache_stats,
            archive_stats=archive_stats,
        )

        return {
            "status": "success",
            "message": (
                f"Deleted {deleted_count} detections, cleared cache ({cache_stats['snapshots_deleted']} snapshots, "
                f"{cache_stats['clips_deleted']} clips) and removed {archive_stats['removed']} archived favourites."
            ),
            "deleted_count": deleted_count,
            "cache_stats": cache_stats,
        }
    except HTTPException:
        raise
    except Exception as e:
        log.error("Database reset failed", error=safe_error_message(e))
        raise HTTPException(status_code=500, detail=safe_error_message(e))
    finally:
        async with _JOB_LOCK:
            _JOB_TASKS.clear()
            _JOB_STORE.clear()
            _LATEST_JOB_BY_KIND.clear()
            _stale_job_ids_reported.clear()
            _RESET_IN_PROGRESS = False
        mqtt_service.resume()


@router.post("/backfill", response_model=BackfillResponse)
async def backfill_detections(
    backfill_request: BackfillRequest, request: Request, auth: AuthContext = Depends(require_owner)
):
    """
    Fetch historical bird detections from Frigate and process them. Owner only.

    This endpoint queries Frigate's event API for past bird detections,
    classifies them using the ML model, and saves new detections to the database.
    Existing detections (by frigate_event ID) are skipped to avoid duplicates.

    Date range options:
    - 'day': Last 24 hours
    - 'week': Last 7 days
    - 'month': Last 30 days
    - 'custom': Use start_date and end_date parameters
    """
    lang = get_user_language(request)
    user_timezone = calendar_timezone(request)
    if _RESET_IN_PROGRESS:
        raise HTTPException(status_code=409, detail="A database reset is in progress.")
    holder_id = _maintenance_holder_id("backfill_detections_sync", str(uuid4()))
    acquired = await maintenance_coordinator.try_acquire(holder_id, kind="backfill")
    if not acquired:
        raise HTTPException(status_code=409, detail=_maintenance_busy_message())
    if not await _register_request_task(holder_id):
        await maintenance_coordinator.release(holder_id)
        raise HTTPException(status_code=409, detail="A database reset is in progress.")
    try:
        start, end = _resolve_date_range(
            backfill_request.date_range,
            backfill_request.start_date,
            backfill_request.end_date,
            lang,
            user_timezone=user_timezone,
        )

        # Validate date range
        if start >= end:
            raise HTTPException(
                status_code=400, detail=i18n_service.translate("errors.backfill.invalid_time_range", lang)
            )

        # Run the backfill
        result = await backfill_service.run_backfill(start, end, backfill_request.cameras)

        # Build message
        if result.new_detections > 0:
            message = f"Added {result.new_detections} new detection(s)"
        else:
            message = "No new detections found"

        if result.updated > 0:
            message += f", {result.updated} existing detection(s) improved"

        if result.skipped > 0:
            message += f", {_build_skipped_message(result.skipped, result.skipped_reasons)}"

        if result.errors > 0:
            message += f", {_build_error_message(result.errors, result.error_reasons)}"

        return BackfillResponse(
            status="failed" if result.stopped_reason else "completed",
            processed=result.processed,
            new_detections=result.new_detections,
            updated=result.updated,
            skipped=result.skipped,
            errors=result.errors,
            skipped_reasons=result.skipped_reasons,
            error_reasons=result.error_reasons,
            message=result.stopped_reason or message,
        )

    except HTTPException:
        raise
    except Exception as e:
        log.error("Backfill failed", error=safe_error_message(e))
        raise HTTPException(
            status_code=500,
            detail=i18n_service.translate("errors.backfill.processing_error", lang, error=safe_error_message(e)),
        )
    finally:
        _unregister_request_task(holder_id)
        await maintenance_coordinator.release(holder_id)


@router.post("/backfill/async", response_model=BackfillJobStatus)
async def backfill_detections_async(
    backfill_request: BackfillRequest, request: Request, auth: AuthContext = Depends(require_owner)
):
    """Run detection backfill in the background and return a job status."""
    lang = get_user_language(request)
    user_timezone = calendar_timezone(request)
    taxonomy_status = canonical_identity_repair_service.get_status()
    if taxonomy_status.get("is_running"):
        raise HTTPException(
            status_code=409, detail="Taxonomy repair is currently running. Please wait for it to finish."
        )

    guard = _maintenance_guardrail_status()
    if bool(guard.get("reject_new_work")):
        raise HTTPException(status_code=409, detail=_maintenance_busy_message())

    async with _JOB_LOCK:
        if _RESET_IN_PROGRESS:
            raise HTTPException(status_code=409, detail="A database reset is in progress.")
        running = await _get_running_job("detections")
        if running:
            return running

        job = BackfillJobStatus(id=str(uuid4()), kind="detections", status="running", started_at=_now_iso())
        holder_id = _maintenance_holder_id("backfill_detections", job.id)
        acquired = await maintenance_coordinator.try_acquire(holder_id, kind="backfill")
        if not acquired:
            raise HTTPException(status_code=409, detail=_maintenance_busy_message())
        try:
            await _track_job(job)
        except BaseException:
            _JOB_STORE.pop(job.id, None)
            if _LATEST_JOB_BY_KIND.get(job.kind) == job.id:
                _LATEST_JOB_BY_KIND.pop(job.kind, None)
            await maintenance_coordinator.release(holder_id)
            raise

    async def runner():
        try:
            start, end = _resolve_date_range(
                backfill_request.date_range,
                backfill_request.start_date,
                backfill_request.end_date,
                lang,
                user_timezone=user_timezone,
            )
            if start >= end:
                raise HTTPException(
                    status_code=400, detail=i18n_service.translate("errors.backfill.invalid_time_range", lang)
                )

            job.message = "Querying Frigate API for historical events..."
            await _publish_job("backfill_started", job)

            def note_fetch_progress(found: int) -> None:
                job.message = f"Querying Frigate API — {found} event(s) found"
                _touch_job(job)

            events = await backfill_service.fetch_frigate_events(
                start.timestamp(),
                end.timestamp(),
                backfill_request.cameras,
                progress_callback=note_fetch_progress,
            )
            job.total = len(events)
            job.processed = 0
            _touch_job(job)
            job.message = _build_running_message(job, backfill_service.classifier.get_admission_status())
            last_broadcast = 0
            broadcast_every = max(1, job.total // 20) if job.total else 1
            await _publish_job("backfill_progress", job)

            async for _event, status, reason in backfill_service.iter_historical_results(events):
                job.processed += 1
                _touch_job(job)
                if status == "new":
                    job.new_detections += 1
                elif status == "updated":
                    job.updated += 1
                elif status == "skipped":
                    job.skipped += 1
                    if reason:
                        job.skipped_reasons[reason] = job.skipped_reasons.get(reason, 0) + 1
                else:
                    job.errors += 1
                    if reason:
                        job.error_reasons[reason] = job.error_reasons.get(reason, 0) + 1
                await _persist_job(job)
                if job.processed - last_broadcast >= broadcast_every or job.processed == job.total:
                    last_broadcast = job.processed
                    job.message = _build_running_message(job, backfill_service.classifier.get_admission_status())
                    await _publish_job("backfill_progress", job)
            if job.new_detections > 0:
                message = f"Added {job.new_detections} new detection(s)"
            else:
                message = "No new detections found"
            if job.updated:
                message += f", {job.updated} existing detection(s) improved"
            if job.skipped:
                message += f", {_build_skipped_message(job.skipped, job.skipped_reasons)}"
            if job.errors:
                message += f", {_build_error_message(job.errors, job.error_reasons)}"
            job.message = message
            job.status = "completed"
            job.finished_at = _now_iso()
            await _publish_job("backfill_complete", job)

            weather_request = WeatherBackfillRequest(
                date_range=backfill_request.date_range,
                start_date=backfill_request.start_date,
                end_date=backfill_request.end_date,
                only_missing=True,
            )
            _schedule_weather_followup(weather_request, lang, user_timezone, detection_job_id=job.id)
        except asyncio.CancelledError:
            log.warning("Async backfill cancelled", job_id=job.id)
            if _JOB_STORE.get(job.id) is job:
                job.status = "failed"
                job.message = "Backfill cancelled"
                job.finished_at = _now_iso()
                await _publish_job("backfill_failed", job)
            raise
        except Exception as e:
            log.error("Async backfill failed", error=safe_error_message(e))
            job.status = "failed"
            job.message = str(e)
            job.finished_at = _now_iso()
            error_diagnostics_history.record(
                source="backfill",
                component="detections",
                stage="job",
                reason_code="job_failed",
                message="Async detection backfill failed",
                severity="error",
                context={"job_id": job.id, "error": str(e) or repr(e)},
            )
            await _publish_job("backfill_failed", job)
        finally:
            try:
                await _persist_job(job)
                _prune_terminal_jobs()
            finally:
                await maintenance_coordinator.release(holder_id)

    coroutine = runner()
    try:
        task = create_background_task(coroutine, name=f"backfill_job:{job.id}")
    except Exception:
        coroutine.close()
        job.status = "failed"
        job.message = "Could not start backfill job"
        job.finished_at = _now_iso()
        _prune_terminal_jobs()
        await maintenance_coordinator.release(holder_id)
        raise
    _JOB_TASKS[job.id] = task
    task.add_done_callback(lambda _: _JOB_TASKS.pop(job.id, None))
    return job


@router.post("/backfill/weather", response_model=WeatherBackfillResponse)
async def backfill_weather(
    backfill_request: WeatherBackfillRequest, request: Request, auth: AuthContext = Depends(require_owner)
):
    """Backfill missing weather fields for detections in a date range."""
    lang = get_user_language(request)
    user_timezone = calendar_timezone(request)
    if _RESET_IN_PROGRESS:
        raise HTTPException(status_code=409, detail="A database reset is in progress.")
    holder_id = _maintenance_holder_id("backfill_weather_sync", str(uuid4()))
    acquired = await maintenance_coordinator.try_acquire(holder_id, kind="weather_backfill")
    if not acquired:
        raise HTTPException(status_code=409, detail=_maintenance_busy_message())
    if not await _register_request_task(holder_id):
        await maintenance_coordinator.release(holder_id)
        raise HTTPException(status_code=409, detail="A database reset is in progress.")
    try:
        start, end = _resolve_date_range(
            backfill_request.date_range,
            backfill_request.start_date,
            backfill_request.end_date,
            lang,
            user_timezone=user_timezone,
        )

        if start >= end:
            raise HTTPException(
                status_code=400, detail=i18n_service.translate("errors.backfill.invalid_time_range", lang)
            )

        # Read, then fetch, then write. The weather archive is an external host
        # and can be slow or down; a backfill is long-running by nature, so a
        # connection held across that call is capacity lost for the whole run.
        async with get_db() as db:
            detections = await DetectionRepository(db).list_for_weather_backfill(
                start.strftime("%Y-%m-%d %H:%M:%S"), end.strftime("%Y-%m-%d %H:%M:%S"), backfill_request.only_missing
            )

        if not detections:
            return WeatherBackfillResponse(
                status="completed",
                processed=0,
                updated=0,
                skipped=0,
                errors=0,
                message="No detections found in range",
            )

        hourly = await weather_service.get_hourly_weather(start, end)
        if not hourly:
            return WeatherBackfillResponse(
                status="completed",
                processed=len(detections),
                updated=0,
                skipped=len(detections),
                errors=0,
                message="Weather archive unavailable for range",
            )

        async with get_db() as db:
            repo = DetectionRepository(db)

            updated = 0
            skipped = 0
            errors = 0
            error_reasons: dict[str, int] = {}

            for det in detections:
                try:
                    time_str = det["detection_time"]
                    if time_str.endswith("Z"):
                        time_str = time_str.replace("Z", "+00:00")
                    det_time = datetime.fromisoformat(time_str)
                    if det_time.tzinfo is None:
                        det_time = det_time.replace(tzinfo=timezone.utc)
                    det_time = det_time.astimezone(timezone.utc)

                    base_hour = det_time.replace(minute=0, second=0, microsecond=0)
                    if det_time.minute >= 30:
                        base_hour = base_hour + timedelta(hours=1)
                    hour_key = base_hour.strftime("%Y-%m-%dT%H:00")
                    weather = hourly.get(hour_key)
                    if not weather:
                        skipped += 1
                        continue

                    await repo.update_weather_fields(
                        det["frigate_event"],
                        weather.get("temperature"),
                        weather.get("condition_text"),
                        weather.get("cloud_cover"),
                        weather.get("wind_speed"),
                        weather.get("wind_direction"),
                        weather.get("precipitation"),
                        weather.get("rain"),
                        weather.get("snowfall"),
                    )
                    updated += 1
                except Exception as e:
                    errors += 1
                    error_reasons["exception"] = error_reasons.get("exception", 0) + 1
                    log.warning(
                        "Weather backfill failed", error=safe_error_message(e), event_id=det.get("frigate_event")
                    )

            message = f"Updated {updated} detection(s)"
            if skipped:
                message += f", {skipped} skipped"
            if errors:
                message += f", {_build_error_message(errors, error_reasons)}"

            return WeatherBackfillResponse(
                status="completed",
                processed=len(detections),
                updated=updated,
                skipped=skipped,
                errors=errors,
                error_reasons=error_reasons,
                message=message,
            )
    except HTTPException:
        raise
    except Exception as e:
        log.error("Weather backfill failed", error=safe_error_message(e))
        raise HTTPException(
            status_code=500,
            detail=i18n_service.translate("errors.backfill.processing_error", lang, error=safe_error_message(e)),
        )
    finally:
        _unregister_request_task(holder_id)
        await maintenance_coordinator.release(holder_id)


async def _start_weather_backfill_async(
    backfill_request: WeatherBackfillRequest,
    lang: str,
    *,
    raise_on_busy: bool = True,
    user_timezone: tzinfo = timezone.utc,
) -> Optional[BackfillJobStatus]:
    """Shared async-job entrypoint used by the public router and chained calls
    from the detection backfill. When ``raise_on_busy`` is False this returns
    ``None`` if a weather job is already running or the maintenance lane is
    saturated, so chained callers can skip silently."""
    async with _JOB_LOCK:
        if _RESET_IN_PROGRESS:
            if raise_on_busy:
                raise HTTPException(status_code=409, detail="A database reset is in progress.")
            return None
        running = await _get_running_job("weather")
        if running:
            return running if raise_on_busy else None

        job = BackfillJobStatus(id=str(uuid4()), kind="weather", status="running", started_at=_now_iso())
        holder_id = _maintenance_holder_id("backfill_weather", job.id)
        acquired = await maintenance_coordinator.try_acquire(holder_id, kind="weather_backfill")
        if not acquired:
            if raise_on_busy:
                raise HTTPException(status_code=409, detail=_maintenance_busy_message())
            return None
        try:
            await _track_job(job)
        except BaseException:
            _JOB_STORE.pop(job.id, None)
            if _LATEST_JOB_BY_KIND.get(job.kind) == job.id:
                _LATEST_JOB_BY_KIND.pop(job.kind, None)
            await maintenance_coordinator.release(holder_id)
            raise

    async def runner():
        try:
            start, end = _resolve_date_range(
                backfill_request.date_range,
                backfill_request.start_date,
                backfill_request.end_date,
                lang,
                user_timezone=user_timezone,
            )
            if start >= end:
                raise HTTPException(
                    status_code=400, detail=i18n_service.translate("errors.backfill.invalid_time_range", lang)
                )

            # Read, then fetch, then write. This job runs unattended and can
            # cover months of detections; a connection held across the weather
            # archive call is capacity taken from the UI for the whole run.
            async with get_db() as db:
                detections = await DetectionRepository(db).list_for_weather_backfill(
                    start.strftime("%Y-%m-%d %H:%M:%S"),
                    end.strftime("%Y-%m-%d %H:%M:%S"),
                    backfill_request.only_missing,
                )

            job.total = len(detections)
            _touch_job(job)
            last_broadcast = 0
            broadcast_every = max(1, job.total // 20) if job.total else 1
            await _publish_job("backfill_started", job)
            if not detections:
                job.status = "completed"
                job.message = "No detections found in range"
                job.finished_at = _now_iso()
                await _publish_job("backfill_complete", job)
                return

            hourly = await weather_service.get_hourly_weather(start, end)
            if not hourly:
                job.processed = job.total
                job.skipped = job.total
                job.status = "completed"
                job.message = "Weather archive unavailable for range"
                job.finished_at = _now_iso()
                await _publish_job("backfill_complete", job)
                return

            async with get_db() as db:
                repo = DetectionRepository(db)

                for det in detections:
                    try:
                        time_str = det["detection_time"]
                        if time_str.endswith("Z"):
                            time_str = time_str.replace("Z", "+00:00")
                        det_time = datetime.fromisoformat(time_str)
                        if det_time.tzinfo is None:
                            det_time = det_time.replace(tzinfo=timezone.utc)
                        det_time = det_time.astimezone(timezone.utc)

                        base_hour = det_time.replace(minute=0, second=0, microsecond=0)
                        if det_time.minute >= 30:
                            base_hour = base_hour + timedelta(hours=1)
                        hour_key = base_hour.strftime("%Y-%m-%dT%H:00")
                        weather = hourly.get(hour_key)
                        if not weather:
                            job.skipped += 1
                        else:
                            await repo.update_weather_fields(
                                det["frigate_event"],
                                weather.get("temperature"),
                                weather.get("condition_text"),
                                weather.get("cloud_cover"),
                                weather.get("wind_speed"),
                                weather.get("wind_direction"),
                                weather.get("precipitation"),
                                weather.get("rain"),
                                weather.get("snowfall"),
                            )
                            job.updated += 1
                    except Exception as e:
                        job.errors += 1
                        job.error_reasons["exception"] = job.error_reasons.get("exception", 0) + 1
                        log.warning(
                            "Weather backfill failed", error=safe_error_message(e), event_id=det.get("frigate_event")
                        )
                    # Cancellation has no completed outcome to count.
                    job.processed += 1
                    _touch_job(job)
                    if job.processed - last_broadcast >= broadcast_every or job.processed == job.total:
                        last_broadcast = job.processed
                        await _publish_job("backfill_progress", job)

                message = f"Updated {job.updated} detection(s)"
                if job.skipped:
                    message += f", {job.skipped} skipped"
                if job.errors:
                    message += f", {_build_error_message(job.errors, job.error_reasons)}"
                job.message = message
                job.status = "completed"
                job.finished_at = _now_iso()
                await _publish_job("backfill_complete", job)
        except asyncio.CancelledError:
            log.warning("Async weather backfill cancelled", job_id=job.id)
            if _JOB_STORE.get(job.id) is job:
                job.status = "failed"
                job.message = "Weather backfill cancelled"
                job.finished_at = _now_iso()
                await _publish_job("backfill_failed", job)
            raise
        except Exception as e:
            log.error("Async weather backfill failed", error=safe_error_message(e))
            job.status = "failed"
            job.message = str(e)
            job.finished_at = _now_iso()
            error_diagnostics_history.record(
                source="backfill",
                component="weather",
                stage="job",
                reason_code="job_failed",
                message="Async weather backfill failed",
                severity="error",
                context={"job_id": job.id, "error": str(e) or repr(e)},
            )
            await _publish_job("backfill_failed", job)
        finally:
            _prune_terminal_jobs()
            await maintenance_coordinator.release(holder_id)

    coroutine = runner()
    try:
        task = create_background_task(coroutine, name=f"backfill_weather_job:{job.id}")
    except Exception:
        coroutine.close()
        job.status = "failed"
        job.message = "Could not start weather backfill job"
        job.finished_at = _now_iso()
        _prune_terminal_jobs()
        await maintenance_coordinator.release(holder_id)
        raise
    _JOB_TASKS[job.id] = task
    task.add_done_callback(lambda _: _JOB_TASKS.pop(job.id, None))
    return job


def _schedule_weather_followup(
    backfill_request: WeatherBackfillRequest,
    lang: str,
    user_timezone: tzinfo,
    *,
    detection_job_id: str,
) -> None:
    """Run an only-missing weather pass once the weather lane is available.

    A concurrent manual weather pass may have queried the database before the
    detection import finished. Waiting and running again closes that race
    without overwriting rows the first pass already enriched.
    """

    followup_id = f"weather_followup:{detection_job_id}"
    existing = _JOB_TASKS.get(followup_id)
    if existing and not existing.done():
        return

    async def runner() -> None:
        while True:
            if _RESET_IN_PROGRESS:
                return
            try:
                started = await _start_weather_backfill_async(
                    backfill_request,
                    lang,
                    raise_on_busy=False,
                    user_timezone=user_timezone,
                )
                if started is not None:
                    log.info(
                        "Queued weather follow-up after detection backfill",
                        detection_job_id=detection_job_id,
                        weather_job_id=started.id,
                    )
                    return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning(
                    "Weather follow-up could not start yet",
                    detection_job_id=detection_job_id,
                    error_type=type(exc).__name__,
                )
            await asyncio.sleep(WEATHER_FOLLOWUP_RETRY_SECONDS)

    task = create_background_task(runner(), name=followup_id)
    _JOB_TASKS[followup_id] = task
    task.add_done_callback(lambda _: _JOB_TASKS.pop(followup_id, None))


@router.post("/backfill/weather/async", response_model=BackfillJobStatus)
async def backfill_weather_async(
    backfill_request: WeatherBackfillRequest, request: Request, auth: AuthContext = Depends(require_owner)
):
    """Run weather backfill in the background and return a job status."""
    lang = get_user_language(request)
    job = await _start_weather_backfill_async(
        backfill_request,
        lang,
        user_timezone=calendar_timezone(request),
    )
    if job is None:
        # raise_on_busy defaults to True so this should not happen, but guard
        # against future changes.
        raise HTTPException(status_code=409, detail=_maintenance_busy_message())
    return job


@router.get("/backfill/status", response_model=BackfillJobStatus | None)
async def get_backfill_status(
    kind: Optional[str] = None, _auth: AuthContext = Depends(require_owner)
) -> BackfillJobStatus | None:
    """Return the latest backfill job status (optionally filtered by kind)."""
    if kind:
        job_id = _LATEST_JOB_BY_KIND.get(kind)
        if job_id and job_id in _JOB_STORE:
            return _JOB_STORE[job_id]
        async with get_db() as db:
            payload = await MaintenanceJobRepository(db).latest(kind)
        return BackfillJobStatus.model_validate(payload) if payload else None
    if not _LATEST_JOB_BY_KIND:
        async with get_db() as db:
            payload = await MaintenanceJobRepository(db).latest(kinds=BACKFILL_JOB_KINDS)
        return BackfillJobStatus.model_validate(payload) if payload else None
    latest = max(_JOB_STORE.values(), key=lambda j: j.started_at or "")
    return latest


@router.get("/backfill/status/{job_id}", response_model=BackfillJobStatus)
async def get_backfill_status_by_id(job_id: str, auth: AuthContext = Depends(require_owner)):
    job = _JOB_STORE.get(job_id)
    if not job:
        async with get_db() as db:
            payload = await MaintenanceJobRepository(db).get(job_id)
        if payload:
            return BackfillJobStatus.model_validate(payload)
        raise HTTPException(status_code=404, detail="Backfill job not found")
    return job
