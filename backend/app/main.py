from fastapi import FastAPI, Depends, status, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, Response, JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
import structlog
import asyncio
import ipaddress
import os
import json
from datetime import datetime, timedelta, timezone
import sys  # Trigger CI rebuild
import traceback
from time import monotonic
from contextlib import asynccontextmanager
from typing import Awaitable, Callable, TypedDict
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST, Counter
from pydantic import BaseModel
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.database import (
    init_db,
    close_db,
    get_db,
    get_db_path_diagnostics,
    is_db_pool_initialized,
    get_db_pool_status,
    DatabasePoolTimeout,
)
from app.services.native_crash_quarantine import set_aside_shutdown_aborts
from app.services.media_integrity_scan import (
    get_media_integrity_scan_status,
    run_media_integrity_scan,
)
from app.version import compose_app_version, normalize_app_branch
from app.models.classifier_reports import ClassifierHealthReport
from app.services.mqtt_service import mqtt_service
from app.services.service_connections import current_frigate_reachability
from app.services.classifier_service import (
    CLASSIFIER_ACCEL_PROBE_TTL_SECONDS,
    get_classifier,
    refresh_accel_caps_if_running,
    shutdown_classifier,
)
from app.services.event_processor import EventProcessor
from app.services.media_cache import media_cache
from app.services.database_upkeep import database_upkeep_service
from app.services.media_storage_service import media_storage_service
from app.services.full_visit_clip_service import full_visit_clip_service
from app.services.archive_service import archive_service
from app.services.broadcaster import broadcaster
from app.services.guest_history_signal import guest_history_signal
from app.services.telemetry_service import telemetry_service
from app.services.system_telemetry import system_telemetry_history_service
from app.services.system_status import status_event
from app.services.system_status_readings import SystemStatusReadings
from app.services.system_status_runtime import configure_status_readings, system_status_service
from app.services.auto_video_classifier_service import auto_video_classifier
from app.services.high_quality_snapshot_service import high_quality_snapshot_service
from app.services.bird_scan_service import bird_scan_service
from app.services.notification_dispatcher import notification_dispatcher
from app.services.camera_health_monitor import camera_health_monitor
from app.services.frigate_client import frigate_client
from app.repositories.garden_repository import GardenRepository
from app.routers import garden
from app.repositories.detection_repository import DetectionRepository
from app.repositories.health_repository import HealthRepository
from app.services.uptime import HEARTBEAT_INTERVAL_MINUTES
from app.routers import (
    about,
    events,
    explorer,
    visits,
    proxy,
    settings as settings_router,
    species,
    backfill,
    classifier,
    native_profile,
    models,
    ai,
    stats,
    stats_ai,
    debug,
    audio,
    email,
    inaturalist,
    ebird,
    diagnostics,
    geocoding,
    model_eval,
    setup as setup_router,
    auth as auth_router,
    jobs as jobs_router,
    status as status_router,
    manual_observations,
    range_filter,
    refills,
    taxonomy,
)
from app.config import settings, _expand_trusted_hosts
from app.middleware.language import LanguageMiddleware
from app.middleware.public_calendar import PublicCalendarMiddleware
from app.utils.calendar_day import instance_timezone
from app.utils.daily_schedule import DailySchedule
from app.utils.tasks import create_background_task
from app.services.history_retention import RetentionPaused, delete_aged_captures
from app.utils.diagnostic_redaction import configured_secrets, redact_connection_error, safe_connection_error
from app.utils.runtime_flavor import get_image_flavor
from app.services.label_enrichment import start_background_map_refresh
from app.services.localized_names import start_background_refresh
from app.services.startup_status import startup_status
from app.ratelimit import limiter
from app.auth import StreamAuth, get_stream_auth_context
from app.auth import caller_is_owner, get_auth_context_with_legacy
from app.auth import get_oauth_router_auth_context


# Version management
def get_base_version() -> str:
    """Read base version from VERSION file or environment."""
    # Check environment variable first
    if os.environ.get("APP_VERSION_BASE"):
        return os.environ.get("APP_VERSION_BASE")

    version_file = os.path.join(os.path.dirname(__file__), "..", "..", "VERSION")
    try:
        with open(version_file, "r") as f:
            return f.read().strip()
    except (FileNotFoundError, IOError):
        # Fallback if VERSION file doesn't exist
        return "2.2.0"


def get_git_hash() -> str:
    """Get git commit hash from environment or by running git."""
    # First check environment variable (set during Docker build)
    git_hash = os.environ.get("GIT_HASH", "").strip()
    if git_hash:
        return git_hash

    # Try to get from git command (for development)
    try:
        import subprocess

        result = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=5)
        if result.returncode == 0:
            return result.stdout.strip()
    except (subprocess.SubprocessError, FileNotFoundError):
        pass

    return "unknown"


def get_app_branch() -> str:
    """Get app branch from environment or by running git."""
    # First check environment variable (set during Docker build)
    branch = os.environ.get("APP_BRANCH", "").strip()
    if branch:
        return branch

    # Try to get from git command (for development)
    try:
        import subprocess

        result = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True, timeout=5)
        if result.returncode == 0:
            return result.stdout.strip()
    except (subprocess.SubprocessError, FileNotFoundError):
        pass

    return "unknown"


BASE_VERSION = get_base_version()
GIT_HASH = get_git_hash()

# How often the scheduler wakes to check whether hardware capabilities have
# expired, away from any request path. A wake is a monotonic comparison; a
# probe — child processes with five second timeouts — runs only once the
# reading is older than CLASSIFIER_ACCEL_PROBE_TTL_SECONDS (#313).
ACCEL_CAPS_REFRESH_SECONDS = min(60.0, CLASSIFIER_ACCEL_PROBE_TTL_SECONDS)
APP_BRANCH = get_app_branch()

APP_BRANCH = normalize_app_branch(APP_BRANCH)
APP_VERSION = compose_app_version(BASE_VERSION, APP_BRANCH, GIT_HASH)

os.environ["APP_VERSION"] = APP_VERSION  # Make available to other services
os.environ["APP_BRANCH"] = APP_BRANCH


class VersionResponse(BaseModel):
    version: str
    base_version: str


class ReadinessResponse(BaseModel):
    ready: bool
    db_pool_initialized: bool
    startup_warnings: list[dict[str, object]]
    startup_instance_id: str
    startup_started_at: str | None


# Metrics
EVENTS_PROCESSED = Counter("events_processed_total", "Total number of events processed")
DETECTIONS_TOTAL = Counter("detections_total", "Total number of bird detections")
API_REQUESTS = Counter("api_requests_total", "Total API requests")
RATE_LIMIT_EXCEEDED = Counter("rate_limit_exceeded_total", "Total rate limit violations")


def _is_testing() -> bool:
    """
    Detect test runs (pytest sets PYTEST_CURRENT_TEST only while a test is executing).
    This must be evaluated at runtime (inside lifespan), not just at import time.
    """
    return "pytest" in sys.modules or bool(os.getenv("PYTEST_CURRENT_TEST")) or os.getenv("YA_WAMF_TESTING") == "1"


log = structlog.get_logger()
event_processor: EventProcessor | None = None

# Cleanup task control
cleanup_task = None
media_integrity_task = None
unknown_analysis_task = None
cleanup_running = True
heartbeat_task = None
accel_caps_task = None
heartbeat_running = True
CLEANUP_INTERVAL_HOURS = 24  # Run cleanup every 24 hours
UNKNOWN_ANALYSIS_POLL_SECONDS = 30
UNKNOWN_ANALYSIS_RETRY_SECONDS = 120
UNKNOWN_ANALYSIS_MAX_RETRIES = 5


async def _run_scheduled_unknown_analysis() -> bool:
    """Run scheduled analysis; return whether it could not start yet and needs a retry."""
    if not (settings.maintenance.auto_analyze_unknowns and settings.classification.auto_video_classification):
        return False
    try:
        result = await settings_router._run_analyze_unknowns(scheduled=True)
        if result.get("reason") == "frigate_unavailable":
            log.info(
                "Scheduled unknown analysis waiting for Frigate", retry_after_seconds=UNKNOWN_ANALYSIS_RETRY_SECONDS
            )
            return True
        if result.get("status") in {"deferred", "in_progress"}:
            log.info(
                "Scheduled unknown analysis waiting for other maintenance work",
                retry_after_seconds=UNKNOWN_ANALYSIS_RETRY_SECONDS,
            )
            return True
        if result.get("accepted", 0) > 0:
            log.info("Scheduled analyze unknowns completed", **result)
    except Exception as e:
        log.error("Scheduled analyze unknowns failed", error=str(e))
    return False


async def _retry_scheduled_unknown_analysis() -> None:
    """Retry the daily run while Frigate or other maintenance work is in the way, a bounded number of times."""
    for _ in range(UNKNOWN_ANALYSIS_MAX_RETRIES):
        if not cleanup_running or not settings.maintenance.auto_analyze_unknowns:
            return
        await asyncio.sleep(UNKNOWN_ANALYSIS_RETRY_SECONDS)
        if not cleanup_running or not await _run_scheduled_unknown_analysis():
            return
    log.warning("Scheduled unknown analysis retries exhausted; the next daily run will try again")


async def run_cleanup() -> None:
    """Execute cleanup of old detections and media cache."""
    try:
        now = datetime.now(timezone.utc)
        favorite_event_ids: set[str] = set()

        species_floor = settings.media_cache.per_species_minimum

        # Detection cleanup
        if settings.maintenance.retention_days > 0 and settings.maintenance.cleanup_enabled:
            cutoff = now - timedelta(days=settings.maintenance.retention_days)
            async with get_db() as db:
                repo = DetectionRepository(db)
                favorite_event_ids = await repo.get_favorite_frigate_event_ids()
                # Seals each day's totals before deleting any of its captures (#949). If sealing
                # fails nothing is deleted and Health says so; the rest of cleanup still runs.
                try:
                    deleted_count = await delete_aged_captures(
                        db, cutoff, now=now, species_floor=species_floor, source="scheduled_cleanup"
                    )
                except RetentionPaused:
                    deleted_count = 0
                deleted_audio_count = await repo.delete_audio_detections_older_than(cutoff)
                await GardenRepository(db).delete_older_than(cutoff)
            if deleted_count > 0:
                log.info(
                    "Automatic cleanup completed",
                    deleted_count=deleted_count,
                    retention_days=settings.maintenance.retention_days,
                    cutoff=cutoff.isoformat(),
                )
            if deleted_audio_count > 0:
                log.info(
                    "Automatic audio cleanup completed",
                    deleted_count=deleted_audio_count,
                    retention_days=settings.maintenance.retention_days,
                    cutoff=cutoff.isoformat(),
                )

        # Media cache cleanup
        cache_retention = settings.media_cache.retention_days
        if cache_retention == 0:
            cache_retention = settings.maintenance.retention_days
        if cache_retention > 0:
            async with get_db() as db:
                repo = DetectionRepository(db)
                if not favorite_event_ids:
                    favorite_event_ids = await repo.get_favorite_frigate_event_ids()
                # Favourites keep everything; the per-species floor and captures held for review keep
                # photographs only (#178, #1389); owner-confirmed captures keep their main photograph
                # while clips and alternates age out (#1109).
                kept_photo_ids = await repo.get_species_floor_frigate_event_ids(species_floor)
                kept_photo_ids |= await repo.get_held_frigate_event_ids()
                owner_confirmed_ids = await repo.get_owner_confirmed_frigate_event_ids()
            cache_stats = await media_cache.cleanup_old_media(
                cache_retention,
                protected_event_ids=favorite_event_ids,
                protected_snapshot_event_ids=kept_photo_ids,
                protected_canonical_photo_event_ids=owner_confirmed_ids,
            )
            if cache_stats["snapshots_deleted"] > 0 or cache_stats["clips_deleted"] > 0:
                log.info("Media cache cleanup completed", **cache_stats)
        # Garden's kept media follows the same retention, and anything deleted with its history goes too.
        from app.services.garden_media_cache import garden_media_cache

        await garden_media_cache.apply_retention()

        # The archive is never aged out; only a directory with no favourite behind it goes.
        archive_sweep = await archive_service.orphan_sweep()
        if archive_sweep["removed"] > 0:
            log.info("Favourite archive orphan sweep completed", **archive_sweep)

        # Video share-link cleanup
        deleted_share_links = await proxy.cleanup_expired_video_share_links()
        if deleted_share_links > 0:
            log.info("Video share-link cleanup completed", deleted_count=deleted_share_links)

        # Expired password reset token cleanup
        from app.services.password_reset_service import cleanup_expired_password_reset_tokens

        pruned_reset_tokens = await cleanup_expired_password_reset_tokens()
        if pruned_reset_tokens > 0:
            log.info("Password reset token cleanup completed", deleted_count=pruned_reset_tokens)

        # Per-capture diagnostic traces retention (14-day rolling window)
        from app.services.capture_diagnostics_service import capture_diagnostics_service

        pruned_traces = await capture_diagnostics_service.prune_older_than(days=14)
        if pruned_traces > 0:
            log.info("Capture diagnostic traces cleanup completed", deleted_count=pruned_traces)

    except Exception as e:
        log.error("Error during cleanup execution", error=str(e))


async def cleanup_scheduler():
    """Background task that runs cleanup on a fixed interval."""
    global cleanup_running

    # Run cleanup once on startup (handles missed cleanups from downtime)
    log.info("Running startup cleanup...")
    await run_cleanup()

    # Then run on fixed interval
    while cleanup_running:
        try:
            # Sleep for the interval, checking for cancellation periodically
            for _ in range(CLEANUP_INTERVAL_HOURS):
                if not cleanup_running:
                    break
                await asyncio.sleep(3600)  # check every hour

            if cleanup_running:
                await run_cleanup()

        except asyncio.CancelledError:
            break
        except Exception as e:
            log.error("Cleanup task error", error=str(e))
            # On error, wait 1 hour before retrying
            await asyncio.sleep(3600)
        except BaseException as e:
            # Catch-all for anything else (unlikely but safe)
            log.critical("Cleanup task critical failure", error=str(e))
            await asyncio.sleep(3600)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


async def unknown_analysis_scheduler(clock: Callable[[], datetime] = _utc_now) -> None:
    """Analyse unknowns once a day at the owner's chosen time (#1357).

    Separate from cleanup, which also runs at startup: this batch is heavy, so a restart must
    neither start it nor move its time.
    """
    schedule = DailySchedule(settings.maintenance.auto_analyze_unknowns_time, now=clock(), zone=instance_timezone())
    while cleanup_running:
        try:
            await asyncio.sleep(UNKNOWN_ANALYSIS_POLL_SECONDS)
            if not cleanup_running:
                break
            if not schedule.take_due(settings.maintenance.auto_analyze_unknowns_time, now=clock()):
                continue
            if await _run_scheduled_unknown_analysis():
                await _retry_scheduled_unknown_analysis()
        except asyncio.CancelledError:
            break
        except Exception as e:
            log.error("Unknown analysis schedule error", error=str(e))


async def media_integrity_scheduler():
    """Background task that runs the media integrity scan on its own interval.

    Deliberately sleeps before its first run rather than scanning at startup:
    the scan asks Frigate about a batch of events, and startup is when Frigate,
    the model and the migrations are already competing for the box. An owner who
    wants it now has the button in Settings.
    """
    while cleanup_running:
        try:
            # Re-read the interval every hour rather than once per cycle:
            # otherwise an owner shortening it from a week to an hour waits the
            # old week to find out whether the change worked.
            elapsed_hours = 0
            while cleanup_running:
                await asyncio.sleep(3600)
                elapsed_hours += 1
                if elapsed_hours >= max(1, int(settings.maintenance.media_integrity_scan_interval_hours)):
                    break

            if cleanup_running and settings.maintenance.media_integrity_scan_enabled:
                result = await run_media_integrity_scan()
                if result.status not in ("disabled", "nothing_to_check"):
                    log.info("Scheduled media integrity scan finished", **result.as_dict())
        except asyncio.CancelledError:
            break
        except Exception as e:
            log.error("Media integrity scan task error", error=str(e))
            await asyncio.sleep(3600)


def _record_startup_warning(app: FastAPI, phase: str, error: str) -> None:
    warnings = getattr(app.state, "startup_warnings", [])
    warnings.append({"phase": phase, "error": error})
    app.state.startup_warnings = warnings


async def _run_lifecycle_phase(
    app: FastAPI,
    phase: str,
    action: Callable[[], Awaitable[None]],
    fatal: bool,
    startup_phase: str | None = None,
    startup_progress: int | None = None,
) -> None:
    """Run startup/shutdown phase with explicit timing and failure context."""
    if startup_phase is not None and startup_progress is not None:
        await asyncio.to_thread(startup_status.publish, startup_phase, startup_progress)
    started_at = monotonic()
    log.info("Lifecycle phase starting", phase=phase, fatal=fatal)
    try:
        await action()
    except Exception as e:
        duration_ms = round((monotonic() - started_at) * 1000, 2)
        log.error(
            "Lifecycle phase failed",
            phase=phase,
            fatal=fatal,
            duration_ms=duration_ms,
            error=str(e),
            exc_info=True,
        )
        if fatal:
            await asyncio.to_thread(startup_status.mark_failed, startup_phase or phase)
            raise RuntimeError(f"Lifecycle phase failed: {phase}") from e
        _record_startup_warning(app, phase, str(e))
    else:
        duration_ms = round((monotonic() - started_at) * 1000, 2)
        log.info("Lifecycle phase completed", phase=phase, duration_ms=duration_ms)


def _log_startup_diagnostics(test_mode: bool) -> None:
    """Emit startup diagnostics once so permission/config issues are obvious."""
    log.info(
        "Startup diagnostics",
        test_mode=test_mode,
        app_version=APP_VERSION,
        image_flavor=get_image_flavor(),
        db=get_db_path_diagnostics(),
        media_cache=media_cache.get_status(),
        mqtt_server=settings.frigate.mqtt_server,
        telemetry_enabled=settings.telemetry.enabled,
        auto_video_classification=settings.classification.auto_video_classification,
    )


async def _return_interrupted_age_cleanup() -> None:
    """Files an age cleanup set aside before a crash go back before anything reads the cache.

    The archive, the record and new photos must never see them as missing; the storage sweep
    returns any left over later as a safety net.
    """
    async with media_cache.housekeeping_lock:
        await media_cache.return_age_staged_files()


async def _revalidate_stale_accelerators() -> None:
    """Identification model first, so the bird finder's check never delays it."""
    from app.services.bird_finder_revalidation import bird_finder_revalidation
    from app.services.provider_revalidation import provider_revalidation

    await provider_revalidation.run()
    while True:
        await bird_finder_revalidation.run()
        await asyncio.sleep(300)


async def _start_mqtt_service_task() -> None:
    global event_processor
    if event_processor is None:
        event_processor = EventProcessor()
    create_background_task(mqtt_service.start(event_processor), name="mqtt_service_start")


async def heartbeat_scheduler(instance_id: str):
    """Record that the application is alive, on a fixed interval.

    Gaps between heartbeats are the only honest uptime signal available without an
    external monitor, so this loop is deliberately dull and failure-tolerant.
    """
    global heartbeat_running

    while heartbeat_running:
        try:
            async with get_db() as db:
                repo = HealthRepository(db)
                await repo.record_heartbeat(instance_id)
                if (
                    datetime.now(timezone.utc).hour == 4
                    and datetime.now(timezone.utc).minute < HEARTBEAT_INTERVAL_MINUTES
                ):
                    await repo.prune()
        except asyncio.CancelledError:
            break
        except Exception as e:
            # A missed heartbeat reads as a short gap, which is honest enough.
            log.warning("heartbeat_write_failed", error=str(e))

        try:
            await asyncio.sleep(HEARTBEAT_INTERVAL_MINUTES * 60)
        except asyncio.CancelledError:
            break


async def _start_heartbeat_scheduler_task(instance_id: str) -> None:
    global heartbeat_task, accel_caps_task

    async def accel_caps_scheduler() -> None:
        """Keep hardware capabilities current away from any request.

        Detection spawns child processes that import an inference runtime. It
        used to happen inline on a status request, stalling every concurrent
        request behind it (#313).
        """
        while True:
            try:
                await refresh_accel_caps_if_running()
            except Exception as error:  # noqa: BLE001 - a probe failure must not end the loop
                log.warning("Acceleration capability refresh failed", error=str(error))
            await asyncio.sleep(ACCEL_CAPS_REFRESH_SECONDS)

    accel_caps_task = create_background_task(accel_caps_scheduler(), name="accel_caps_scheduler")
    heartbeat_task = create_background_task(heartbeat_scheduler(instance_id), name="heartbeat_scheduler")


async def _start_cleanup_scheduler_task() -> None:
    global cleanup_task, media_integrity_task, unknown_analysis_task
    cleanup_task = create_background_task(cleanup_scheduler(), name="cleanup_scheduler")
    media_integrity_task = create_background_task(media_integrity_scheduler(), name="media_integrity_scheduler")
    unknown_analysis_task = create_background_task(unknown_analysis_scheduler(), name="unknown_analysis_scheduler")


@asynccontextmanager
async def lifespan(app: FastAPI):
    global cleanup_task, media_integrity_task, unknown_analysis_task
    global cleanup_running, heartbeat_task, heartbeat_running, accel_caps_task
    test_mode = _is_testing()
    from app.services.crop_process_session import open_crop_processes

    open_crop_processes()

    revalidation_task = None
    audio_source_backfill_task = None
    # Startup
    cleanup_running = True
    cleanup_task = None
    media_integrity_task = None
    unknown_analysis_task = None
    heartbeat_running = not test_mode
    heartbeat_task = None
    accel_caps_task = None
    app.state.startup_warnings = []
    startup_started_at = datetime.now(timezone.utc)
    app.state.startup_started_at = startup_started_at.isoformat()
    app.state.startup_instance_id = f"{startup_started_at.strftime('%Y%m%dT%H%M%S.%fZ')}-{os.getpid()}"
    _log_startup_diagnostics(test_mode)
    if test_mode:
        # Keep tests fast and deterministic: skip migrations + external/background services.
        log.info("Test mode enabled: skipping DB init and background services startup")
    else:
        # Before anything can start a worker, which reads these records first.
        await asyncio.to_thread(set_aside_shutdown_aborts)
        await _run_lifecycle_phase(
            app,
            "db_init",
            init_db,
            fatal=True,
            startup_phase="database",
            startup_progress=68,
        )
        await _run_lifecycle_phase(
            app,
            "media_cache_return_interrupted_cleanup",
            _return_interrupted_age_cleanup,
            fatal=False,
        )
        from app.services.garden_capture_service import garden_capture_service

        await _run_lifecycle_phase(
            app,
            "garden_review_init",
            garden_capture_service.initialize,
            fatal=False,
            startup_phase="database",
            startup_progress=69,
        )
        from app.services.species_catalog_store import start_species_catalog

        await _run_lifecycle_phase(
            app,
            "species_catalog_init",
            start_species_catalog,
            fatal=False,
            startup_phase="database",
            startup_progress=70,
        )
        from app.services.garden_identification import garden_identification_service

        await _run_lifecycle_phase(
            app,
            "garden_catalogue_init",
            garden_identification_service.initialize,
            fatal=False,
            startup_phase="database",
            startup_progress=70,
        )
        from app.services.species_catalog_overrides import warm_owner_names_cache
        from app.services.species_catalog_resolver import species_catalog_resolver

        await _run_lifecycle_phase(
            app,
            "bird_output_groups_init",
            lambda: asyncio.to_thread(species_catalog_resolver.warm_output_groups),
            fatal=False,
            startup_phase="database",
            startup_progress=70,
        )
        await _run_lifecycle_phase(
            app,
            "owner_species_names_init",
            lambda: asyncio.to_thread(warm_owner_names_cache),
            fatal=False,
            startup_phase="database",
            startup_progress=70,
        )
        from app.services.species_catalog_backfill import start_background_catalog_backfill

        create_background_task(start_background_catalog_backfill(), name="species_catalog_backfill")
        from app.services.audio.source_backfill import start_background_audio_source_backfill

        audio_source_backfill_task = create_background_task(
            start_background_audio_source_backfill(), name="audio_source_backfill"
        )
        await _run_lifecycle_phase(
            app,
            "notification_dispatcher_start",
            notification_dispatcher.start,
            fatal=False,
            startup_phase="starting_services",
            startup_progress=76,
        )
        await _run_lifecycle_phase(
            app,
            "camera_health_monitor_start",
            camera_health_monitor.start,
            fatal=False,
            startup_phase="starting_services",
            startup_progress=76,
        )
        from app.services.model_manager import model_manager

        await _run_lifecycle_phase(
            app,
            "retired_model_reconciliation",
            model_manager.reconcile_retired_model_selection,
            fatal=False,
            startup_phase="starting_services",
            startup_progress=72,
        )
        create_background_task(model_manager.ensure_installed_model_configs(), name="model_config_refresh")
        from app.services.legacy_cudnn import fetch_for_this_card_if_needed

        # A GTX 10-series or older card needs an older cuDNN than the image carries (#1242).
        create_background_task(fetch_for_this_card_if_needed(), name="legacy_cudnn_fetch")
        from app.services.species_catalog_compatibility import start_background_local_mapping_import

        create_background_task(start_background_local_mapping_import(), name="local_model_mapping_import")
        await _run_lifecycle_phase(
            app,
            "telemetry_start",
            telemetry_service.start,
            fatal=False,
            startup_phase="starting_services",
            startup_progress=83,
        )
        await _run_lifecycle_phase(
            app,
            "system_telemetry_history_start",
            system_telemetry_history_service.start,
            fatal=False,
            startup_phase="starting_services",
            startup_progress=84,
        )
        await _run_lifecycle_phase(
            app,
            "system_status_start",
            system_status_service.start,
            fatal=False,
            startup_phase="starting_services",
            startup_progress=84,
        )
        await _run_lifecycle_phase(
            app,
            "bird_scan_start",
            bird_scan_service.start,
            fatal=False,
            startup_phase="starting_services",
            startup_progress=86,
        )
        await _run_lifecycle_phase(
            app,
            "auto_video_classifier_start",
            auto_video_classifier.start,
            fatal=False,
            startup_phase="starting_services",
            startup_progress=86,
        )
        await _run_lifecycle_phase(
            app,
            "model_taxon_map_refresh",
            start_background_map_refresh,
            fatal=False,
            startup_phase="starting_services",
            startup_progress=87,
        )
        await _run_lifecycle_phase(
            app,
            "localized_names_refresh",
            start_background_refresh,
            fatal=False,
            startup_phase="starting_services",
            startup_progress=88,
        )
        from app.services.range_filter_service import range_filter_service

        await _run_lifecycle_phase(app, "range_filter_start", range_filter_service.start, fatal=False)
        await _run_lifecycle_phase(
            app,
            "media_storage_start",
            media_storage_service.start,
            fatal=False,
        )
        await _run_lifecycle_phase(app, "database_upkeep_start", database_upkeep_service.start, fatal=False)
        await _run_lifecycle_phase(
            app,
            "high_quality_snapshot_start",
            high_quality_snapshot_service.start,
            fatal=False,
            startup_phase="starting_services",
            startup_progress=89,
        )
        await _run_lifecycle_phase(
            app,
            "full_visit_clip_start",
            full_visit_clip_service.start,
            fatal=False,
            startup_phase="starting_services",
            startup_progress=92,
        )
        await _run_lifecycle_phase(
            app,
            "favorite_archive_start",
            archive_service.start,
            fatal=False,
            startup_phase="starting_services",
            startup_progress=93,
        )
        revalidation_task = create_background_task(_revalidate_stale_accelerators(), name="provider_revalidation")
        # Intake opens only after every downstream worker can accept work.
        await _run_lifecycle_phase(
            app,
            "mqtt_service_task_start",
            _start_mqtt_service_task,
            fatal=False,
            startup_phase="starting_services",
            startup_progress=94,
        )
        await _run_lifecycle_phase(
            app,
            "heartbeat_scheduler_task_start",
            lambda: _start_heartbeat_scheduler_task(app.state.startup_instance_id),
            fatal=False,
        )
        from app.services.garden_motion import garden_motion_service

        await _run_lifecycle_phase(app, "garden_motion_start", garden_motion_service.start, fatal=False)
        from app.services.garden_automatic_review import garden_automatic_review_service

        await _run_lifecycle_phase(
            app, "garden_automatic_review_start", garden_automatic_review_service.start, fatal=False
        )
        await _run_lifecycle_phase(
            app,
            "cleanup_scheduler_task_start",
            _start_cleanup_scheduler_task,
            fatal=False,
            startup_phase="starting_services",
            startup_progress=95,
        )
        await backfill.recover_job_history()
        backfill.start_watchdog()
        await asyncio.to_thread(startup_status.publish, "finalizing", 97)
        log.info(
            "Background cleanup scheduler started",
            interval_hours=CLEANUP_INTERVAL_HOURS,
            retention_days=settings.maintenance.retention_days,
            enabled=settings.maintenance.cleanup_enabled,
        )
    await asyncio.to_thread(startup_status.mark_ready)
    yield

    # Shutdown
    from app.services.audio.source_backfill import stop_audio_source_backfill
    from app.services.frigate_event_availability import frigate_event_availability

    # Before anything closes the database it writes to.
    await stop_audio_source_backfill(audio_source_backfill_task)
    await frigate_event_availability.clear()
    if revalidation_task is not None:
        revalidation_task.cancel()
        try:
            await revalidation_task
        except asyncio.CancelledError:
            pass
    if accel_caps_task and not test_mode:
        accel_caps_task.cancel()
        try:
            await accel_caps_task
        except asyncio.CancelledError:
            pass

    heartbeat_running = False
    if heartbeat_task and not test_mode:
        heartbeat_task.cancel()
        try:
            await heartbeat_task
        except asyncio.CancelledError:
            pass

    cleanup_running = False
    if cleanup_task and not test_mode:
        cleanup_task.cancel()
        try:
            await cleanup_task
        except asyncio.CancelledError:
            pass
    if media_integrity_task and not test_mode:
        media_integrity_task.cancel()
        try:
            await media_integrity_task
        except asyncio.CancelledError:
            pass
    if unknown_analysis_task and not test_mode:
        unknown_analysis_task.cancel()
        try:
            await unknown_analysis_task
        except asyncio.CancelledError:
            pass
    if not test_mode:
        from app.services.garden_motion import garden_motion_service
        from app.services.garden_automatic_review import garden_automatic_review_service
        from app.services.garden_identification import garden_identification_service

        await _run_lifecycle_phase(
            app, "garden_automatic_review_stop", garden_automatic_review_service.stop, fatal=False
        )
        await _run_lifecycle_phase(app, "garden_motion_stop", garden_motion_service.stop, fatal=False)
        await _run_lifecycle_phase(app, "garden_identification_stop", garden_identification_service.stop, fatal=False)
        # Quiesce external intake first. MQTT drains in-flight handlers before
        # downstream queues are stopped, preventing late work from being
        # accepted into a service that has already shut down.
        await _run_lifecycle_phase(app, "mqtt_service_stop", mqtt_service.stop, fatal=False)
        await _run_lifecycle_phase(app, "notification_dispatcher_stop", notification_dispatcher.stop, fatal=False)
        await _run_lifecycle_phase(app, "camera_health_monitor_stop", camera_health_monitor.stop, fatal=False)
        await _run_lifecycle_phase(app, "database_upkeep_stop", database_upkeep_service.stop, fatal=False)
        await _run_lifecycle_phase(app, "media_storage_stop", media_storage_service.stop, fatal=False)
        await _run_lifecycle_phase(app, "high_quality_snapshot_stop", high_quality_snapshot_service.stop, fatal=False)
        await _run_lifecycle_phase(app, "bird_scan_stop", bird_scan_service.stop, fatal=False)
        await _run_lifecycle_phase(app, "auto_video_classifier_stop", auto_video_classifier.stop, fatal=False)
        await _run_lifecycle_phase(app, "full_visit_clip_stop", full_visit_clip_service.stop, fatal=False)
        await _run_lifecycle_phase(app, "favorite_archive_stop", archive_service.stop, fatal=False)
        await _run_lifecycle_phase(app, "system_status_stop", system_status_service.stop, fatal=False)
        await _run_lifecycle_phase(
            app, "system_telemetry_history_stop", system_telemetry_history_service.stop, fatal=False
        )
        from app.services.range_filter_service import range_filter_service

        await _run_lifecycle_phase(app, "range_filter_stop", range_filter_service.stop, fatal=False)
        await _run_lifecycle_phase(app, "telemetry_stop", telemetry_service.stop, fatal=False)
        await _run_lifecycle_phase(app, "frigate_client_close", frigate_client.close, fatal=False)
        from app.services.native_profile_revalidation import native_profile_revalidation

        await _run_lifecycle_phase(app, "native_revalidation_stop", native_profile_revalidation.shutdown, fatal=False)
        from app.services.second_opinion_service import second_opinion_service

        await _run_lifecycle_phase(app, "second_opinion_shutdown", second_opinion_service.shutdown, fatal=False)
        await _run_lifecycle_phase(app, "classifier_shutdown", shutdown_classifier, fatal=False)
        from app.services.crop_process_session import close_crop_processes

        await _run_lifecycle_phase(
            app, "crop_process_shutdown", lambda: asyncio.to_thread(close_crop_processes), fatal=False
        )
        from app.services.password_reset_service import drain_pending_password_reset_tasks

        await _run_lifecycle_phase(
            app,
            "password_reset_tasks_drain",
            lambda: drain_pending_password_reset_tasks(timeout=5.0),
            fatal=False,
        )
    await close_db()  # Close database connection pool


app = FastAPI(title="Yet Another WhosAtMyFeeder API", version=APP_VERSION, lifespan=lifespan)

# Trust proxy headers (X-Forwarded-Proto, X-Forwarded-For) for correct scheme/IP detection
configured_trusted_proxy_hosts = list(settings.system.trusted_proxy_hosts)
if "*" in configured_trusted_proxy_hosts:
    resolved_trusted_proxy_hosts = ["*"]
else:
    # Expand DNS names to IPs so ProxyHeadersMiddleware can match client IPs.
    resolved_trusted_proxy_hosts = _expand_trusted_hosts(configured_trusted_proxy_hosts)
app.state.trusted_proxy_hosts_configured = configured_trusted_proxy_hosts
app.state.trusted_proxy_hosts_resolved = resolved_trusted_proxy_hosts
app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=resolved_trusted_proxy_hosts)

# Setup structured logging
log = structlog.get_logger()

# Add rate limiter to app state
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


# Custom rate limit exceeded handler with metrics
@app.exception_handler(RateLimitExceeded)
async def custom_rate_limit_handler(request: Request, exc: RateLimitExceeded):
    RATE_LIMIT_EXCEEDED.inc()
    log.warning("Rate limit exceeded", ip=get_remote_address(request), path=request.url.path)
    return Response(
        content='{"detail":"Rate limit exceeded. Please try again later."}',
        status_code=429,
        headers={"Retry-After": str(exc.detail)},
        media_type="application/json",
    )


@app.exception_handler(RequestValidationError)
async def request_validation_handler(request: Request, exc: RequestValidationError) -> Response:
    """Refuse a malformed request by field, even when JSON cannot repeat what it contained.

    FastAPI's answer quotes the rejected input. Half of a surrogate pair or a NaN can be read from
    a request but not written in a response, which would turn the refusal into a server error.
    """
    try:
        return await request_validation_exception_handler(request, exc)
    except ValueError:
        reasons = [{key: error[key] for key in ("type", "loc", "msg")} for error in exc.errors()]
        return Response(json.dumps({"detail": reasons}), status_code=422, media_type="application/json")


@app.exception_handler(DatabasePoolTimeout)
async def db_pool_timeout_handler(request: Request, exc: DatabasePoolTimeout):
    """Answer a saturated connection pool honestly.

    This is capacity, not corruption: nothing is wrong with the request and
    retrying it later will work, so it must not be dressed up as a 500. The
    holder named in the exception goes to the log, where an owner can act on
    it, and not to the client, which cannot.
    """
    log.error(
        "Database connection pool exhausted",
        path=request.url.path,
        method=request.method,
        error=str(exc),
    )
    return JSONResponse(
        status_code=503,
        content={"detail": "The server is busy waiting for the database. Please try again in a moment."},
        headers={"Retry-After": "5"},
    )


# A queue this long means requests are already being made to wait.
DB_POOL_DEGRADED_WAIT_MS = 5000.0
# A connection held this long is doing something that does not need one. It is
# the earlier signal: waits only start once the pool has already run dry.
DB_POOL_DEGRADED_HOLD_MS = 5000.0


def db_pool_is_degraded(db_pool_health: dict) -> bool:
    """Whether the connection pool is in a state an owner should be told about.

    Both inputs are windowed, so a burst that has passed stops counting. The
    lifetime peaks stay in diagnostics for context but must never drive status,
    or one bad minute would report the install as unhealthy forever.
    """
    return (
        float(db_pool_health.get("acquire_wait_max_ms") or 0.0) >= DB_POOL_DEGRADED_WAIT_MS
        or float(db_pool_health.get("hold_ms_max") or 0.0) >= DB_POOL_DEGRADED_HOLD_MS
    )


configure_status_readings(
    SystemStatusReadings(
        startup_instance_id=lambda: str(getattr(app.state, "startup_instance_id", "unknown")),
        version=APP_VERSION,
        startup_warning_count=lambda: len(getattr(app.state, "startup_warnings", []) or []),
        event_pipeline_status=lambda: event_processor.get_status() if event_processor is not None else None,
        db_pool_degraded=lambda: db_pool_is_degraded(get_db_pool_status()),
    )
)


# Global exception handler for unexpected 500s
@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    # The traceback is redacted here rather than rendered from exc_info, because an HTTP client
    # error repeats the request URL, and an integration URL can carry credentials.
    log.error(
        "Unhandled exception",
        path=request.url.path,
        method=request.method,
        error_type=type(exc).__name__,
        error=safe_connection_error(exc),
        traceback=redact_connection_error("".join(traceback.format_exception(exc)), configured_secrets()),
    )
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


app.add_middleware(LanguageMiddleware)
app.add_middleware(PublicCalendarMiddleware)

# CORS configuration - Note: wildcard origins cannot be used with credentials
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-YAWAMF-Audio-Suppressed-By-Mapping", "X-Next-Offset"],
)

# Auth router - no auth required (provides login endpoint)
app.include_router(auth_router.router, prefix="/api", tags=["auth"])

# Public/mixed access routers - use new auth system with legacy fallback
app.include_router(events.router, prefix="/api", dependencies=[Depends(get_auth_context_with_legacy)])
app.include_router(visits.router, prefix="/api", dependencies=[Depends(get_auth_context_with_legacy)])
app.include_router(explorer.router, prefix="/api", dependencies=[Depends(get_auth_context_with_legacy)])
app.include_router(about.router, prefix="/api", tags=["about"], dependencies=[Depends(get_auth_context_with_legacy)])
app.include_router(proxy.router, prefix="/api", dependencies=[Depends(proxy.get_proxy_auth_context)])
app.include_router(species.router, prefix="/api", dependencies=[Depends(get_auth_context_with_legacy)])
app.include_router(
    taxonomy.router, prefix="/api", tags=["taxonomy"], dependencies=[Depends(get_auth_context_with_legacy)]
)
app.include_router(native_profile.router, prefix="/api", dependencies=[Depends(get_auth_context_with_legacy)])
app.include_router(classifier.router, prefix="/api", dependencies=[Depends(get_auth_context_with_legacy)])
app.include_router(ai.router, prefix="/api", tags=["ai"], dependencies=[Depends(get_auth_context_with_legacy)])
app.include_router(stats.router, prefix="/api", tags=["stats"], dependencies=[Depends(get_auth_context_with_legacy)])
app.include_router(stats_ai.router, prefix="/api", tags=["stats"], dependencies=[Depends(get_auth_context_with_legacy)])
app.include_router(audio.router, prefix="/api", tags=["audio"], dependencies=[Depends(get_auth_context_with_legacy)])

# Owner-only routers - require authentication
app.include_router(settings_router.router, prefix="/api", dependencies=[Depends(get_auth_context_with_legacy)])
app.include_router(setup_router.router, prefix="/api", tags=["setup"])
app.include_router(
    backfill.router, prefix="/api", tags=["backfill"], dependencies=[Depends(get_auth_context_with_legacy)]
)
app.include_router(models.router, prefix="/api", tags=["models"], dependencies=[Depends(get_auth_context_with_legacy)])
app.include_router(debug.router, prefix="/api", tags=["debug"], dependencies=[Depends(get_auth_context_with_legacy)])
app.include_router(
    diagnostics.router, prefix="/api", tags=["diagnostics"], dependencies=[Depends(get_auth_context_with_legacy)]
)
app.include_router(
    model_eval.router, prefix="/api", tags=["diagnostics"], dependencies=[Depends(get_auth_context_with_legacy)]
)
app.include_router(jobs_router.router, prefix="/api", dependencies=[Depends(get_auth_context_with_legacy)])
app.include_router(status_router.router, prefix="/api", dependencies=[Depends(get_auth_context_with_legacy)])
app.include_router(garden.router, prefix="/api", dependencies=[Depends(get_auth_context_with_legacy)])
app.include_router(garden.public_router, prefix="/api", dependencies=[Depends(get_auth_context_with_legacy)])
app.include_router(manual_observations.router, prefix="/api", dependencies=[Depends(get_auth_context_with_legacy)])
app.include_router(email.router, prefix="/api", tags=["email"], dependencies=[Depends(get_oauth_router_auth_context)])
app.include_router(
    inaturalist.router, prefix="/api", tags=["inaturalist"], dependencies=[Depends(get_oauth_router_auth_context)]
)
app.include_router(ebird.router, prefix="/api", tags=["ebird"], dependencies=[Depends(get_auth_context_with_legacy)])
app.include_router(range_filter.router, prefix="/api", dependencies=[Depends(get_auth_context_with_legacy)])
app.include_router(refills.router, prefix="/api", dependencies=[Depends(get_auth_context_with_legacy)])
app.include_router(geocoding.router, prefix="/api", dependencies=[Depends(get_auth_context_with_legacy)])


async def _safe_call_next(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    """
    Handle disconnect-related middleware errors without surfacing noisy 500s.

    Starlette can raise RuntimeError("No response returned.") when the client disconnects
    while middleware is still awaiting call_next(). Treat that as client-closed.
    """
    try:
        return await call_next(request)
    except asyncio.CancelledError:
        if await request.is_disconnected():
            log.info("Request cancelled after client disconnect", path=request.url.path, method=request.method)
            return Response(status_code=499)
        raise
    except RuntimeError as exc:
        if str(exc) == "No response returned." and await request.is_disconnected():
            log.info("Client disconnected before response was returned", path=request.url.path, method=request.method)
            return Response(status_code=499)
        raise


def _is_trusted_proxy_client(client_host: str | None, trusted_proxy_hosts: list[str]) -> bool:
    """Return true if the immediate client is a trusted proxy."""
    if not client_host:
        return False
    return "*" in trusted_proxy_hosts or client_host in trusted_proxy_hosts


def _classify_https_warning_reason(
    request_scheme: str,
    client_host: str | None,
    forwarded_proto: str | None,
    trusted_proxy_hosts: list[str],
) -> str:
    """Classify why a request resolved to HTTP for actionable warning logs."""
    if request_scheme == "https":
        return "secure_request"

    if forwarded_proto:
        normalized_proto = forwarded_proto.split(",")[0].strip().lower()
        if _is_trusted_proxy_client(client_host, trusted_proxy_hosts):
            if normalized_proto in {"http", "ws"}:
                return "trusted_proxy_forwarded_non_https"
            if normalized_proto in {"https", "wss"}:
                return "trusted_proxy_scheme_mismatch"
            return "trusted_proxy_forwarded_unknown_proto"
        return "untrusted_forwarded_proto_ignored"

    return "direct_http_request"


def _is_internal_client_host(client_host: str | None) -> bool:
    """Return true if the client address is loopback or private (within the trust boundary).

    Such traffic (the monolith's bundled nginx over loopback, or another container on the
    Docker network) never crosses an untrusted network, so a plaintext-HTTP request from it
    does not expose credentials to an outside party.
    """
    if not client_host:
        return False
    try:
        ip = ipaddress.ip_address(client_host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private or ip.is_link_local


def _should_warn_auth_over_http(warning_reason: str, client_host: str | None) -> bool:
    """Decide whether an authenticated HTTP request warrants a credential-exposure warning.

    A trusted proxy forwarding a non-HTTPS scheme reflects a real client leg over plaintext,
    so it always warns. Otherwise the request is treated as HTTP based on the direct
    connection, which is only a genuine exposure when that connection comes from outside the
    trust boundary — internal/private clients (e.g. the bundled nginx or Docker-network
    services polling the API) must not raise the alarm.
    """
    if warning_reason in {"untrusted_forwarded_proto_ignored", "direct_http_request"}:
        return not _is_internal_client_host(client_host)
    if warning_reason == "secure_request":
        return False
    return True


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    """Add security headers to all responses."""
    response = await _safe_call_next(request, call_next)

    # Only add HSTS if using HTTPS
    if request.url.scheme == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

    # General security headers
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"

    # Content Security Policy - allow self and inline styles (needed for some UI)
    # Adjust as needed for your specific requirements
    csp_policy = (
        "default-src 'self'; "
        "script-src 'self' https://static.cloudflareinsights.com; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "style-src-elem 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "img-src 'self' data: https:; "
        "font-src 'self' data: https://fonts.gstatic.com; "
        "connect-src 'self' https://cloudflareinsights.com https://static.cloudflareinsights.com; "
        "object-src 'none'; "
        "base-uri 'self'; "
        "frame-ancestors 'none';"
    )
    response.headers["Content-Security-Policy"] = csp_policy

    # Referrer Policy - don't leak URLs to external sites
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"

    # Permissions Policy - disable unnecessary browser features
    response.headers["Permissions-Policy"] = (
        "geolocation=(), microphone=(), camera=(), payment=(), usb=(), magnetometer=(), gyroscope=(), accelerometer=()"
    )

    return response


@app.middleware("http")
async def check_https_warning(request: Request, call_next):
    """Log warning if authentication is enabled over HTTP."""
    # Only check on non-health endpoints to avoid log spam
    if request.url.path not in ["/health", "/metrics"]:
        if settings.auth.enabled and request.url.scheme != "https":
            resolved_trusted_hosts = getattr(app.state, "trusted_proxy_hosts_resolved", [])
            client_host = request.client.host if request.client else None
            x_forwarded_proto = request.headers.get("x-forwarded-proto")
            warning_reason = _classify_https_warning_reason(
                request_scheme=request.url.scheme,
                client_host=client_host,
                forwarded_proto=x_forwarded_proto,
                trusted_proxy_hosts=resolved_trusted_hosts,
            )

            # Internal/private clients (the bundled nginx, Docker-network services) stay within
            # the trust boundary, so plaintext HTTP from them is not a credential-exposure risk.
            # Log warning once per minute to avoid spam.
            should_log = _should_warn_auth_over_http(warning_reason, client_host) and (
                not hasattr(app.state, "_last_https_warning")
                or (datetime.now() - app.state._last_https_warning).total_seconds() > 60
            )
            if should_log:
                app.state._last_https_warning = datetime.now()
                log.warning(
                    "Authentication enabled over HTTP - credentials may be exposed",
                    path=request.url.path,
                    host=request.headers.get("host"),
                    client=client_host,
                    scheme=request.url.scheme,
                    warning_reason=warning_reason,
                    x_forwarded_proto=x_forwarded_proto,
                    x_forwarded_for=request.headers.get("x-forwarded-for"),
                    x_forwarded_host=request.headers.get("x-forwarded-host"),
                    trusted_proxy_hosts_configured=getattr(app.state, "trusted_proxy_hosts_configured", []),
                    trusted_proxy_hosts_resolved=resolved_trusted_hosts,
                    recommendation="Use HTTPS in production for secure authentication",
                )
            # Warn if proxy trust is wide open
            if "*" in resolved_trusted_hosts:
                if not hasattr(app.state, "_last_proxy_warning"):
                    app.state._last_proxy_warning = datetime.now()
                    log.warning(
                        "Proxy headers trust all hosts",
                        recommendation="Configure SYSTEM__TRUSTED_PROXY_HOSTS to restrict trusted proxies",
                    )
                else:
                    if (datetime.now() - app.state._last_proxy_warning).total_seconds() > 60:
                        app.state._last_proxy_warning = datetime.now()
                        log.warning(
                            "Proxy headers trust all hosts",
                            recommendation="Configure SYSTEM__TRUSTED_PROXY_HOSTS to restrict trusted proxies",
                        )

    response = await _safe_call_next(request, call_next)
    return response


@app.middleware("http")
async def count_requests(request, call_next):
    API_REQUESTS.inc()
    response = await _safe_call_next(request, call_next)
    return response


def _naming_health() -> dict[str, object]:
    """Where bird names come from when the network cannot answer.

    Reported because a reference or a locale that is not there is invisible
    otherwise: naming simply falls back and nobody learns why the names are in
    English or missing.
    """
    from app.services.localized_names import localized_names
    from app.services.species_reference import species_reference
    from app.services import species_catalog_status as catalog_status_module

    try:
        reference = species_reference.status()
    except Exception:  # pragma: no cover - health must never fail
        reference = {"available": False}
    try:
        localized = localized_names.status()
    except Exception:  # pragma: no cover
        localized = {"available": False}
    try:
        catalog = catalog_status_module.species_catalog_status.status()
    except Exception:  # pragma: no cover
        catalog = {"available": False, "species_count": 0, "active_release": None, "artifacts": []}
    try:
        from app.services.species_catalog_resolver import species_catalog_resolver

        catalog["shadow"] = species_catalog_resolver.stats()
    except Exception:  # pragma: no cover
        pass
    try:
        from app.services.species_catalog_backfill import last_backfill_summary

        catalog["backfill"] = last_backfill_summary()
    except Exception:  # pragma: no cover
        pass
    try:
        from app.services.species_catalog_compatibility import last_local_mapping_report

        catalog["local_mapping"] = last_local_mapping_report()
    except Exception:  # pragma: no cover
        pass
    try:
        from app.services.species_catalog_overrides import override_summary

        catalog["owner_renames"] = override_summary()
    except Exception:  # pragma: no cover
        pass
    try:
        from app.services.species_catalog_store import last_release_offer

        catalog["release_offer"] = last_release_offer()
    except Exception:  # pragma: no cover
        pass
    return {"species_reference": reference, "localized_names": localized, "species_catalog": catalog}


class HealthFileReadings(TypedDict):
    """The parts of the health report that read files, SQLite or /proc, done in worker threads.

    The classifier's part reads the state the loop owns from a copy taken on the loop.
    """

    ml: ClassifierHealthReport
    naming: dict[str, object]
    host: dict[str, object]
    process_memory: dict[str, object]


def _read_health_files() -> tuple[dict[str, object], dict[str, object], dict[str, object]]:
    from app.services.host_facts import collect_host_facts
    from app.services.process_memory import collect_process_memory

    return _naming_health(), collect_host_facts(), collect_process_memory()


async def collect_health_payload() -> dict[str, object]:
    """The health report, as `/health` and the diagnostics workspace serve it.

    Its file, SQLite and /proc reads run in worker threads so the event loop keeps
    serving; the rest is composed on the loop by `build_health_payload`.
    """
    ml = await get_classifier().collect_health()
    naming, host, process_memory = await asyncio.to_thread(_read_health_files)
    return build_health_payload(HealthFileReadings(ml=ml, naming=naming, host=host, process_memory=process_memory))


def build_health_payload(files: HealthFileReadings) -> dict[str, object]:
    """Compose the health report from `files` and the services' live state.

    Runs on the event loop, never in a worker thread. Every service below keeps
    its counters, windows and maps on the loop and updates them without locks; a
    read from another thread can meet a write part-way through, which answered
    /health with "deque mutated during iteration" on a busy feeder. On the loop no
    write can land mid-read, and nothing here does blocking I/O.
    """
    from app.services.process_memory import audio_buffer_entries

    startup_warnings = getattr(app.state, "startup_warnings", [])
    startup_instance_id = getattr(app.state, "startup_instance_id", "unknown")
    startup_started_at = getattr(app.state, "startup_started_at", None)
    classifier_health = files["ml"]
    mqtt_health = mqtt_service.get_status()
    frigate_api = current_frigate_reachability()
    video_health = auto_video_classifier.get_status()
    high_quality_snapshot_health = high_quality_snapshot_service.get_status()
    notification_dispatch_health = notification_dispatcher.get_status()
    db_pool_health = get_db_pool_status()
    event_pipeline_health = (
        event_processor.get_status()
        if event_processor is not None
        else {
            "status": "unknown",
            "started_events": 0,
            "completed_events": 0,
            "dropped_events": 0,
            "incomplete_events": 0,
            "critical_failures": 0,
            "stage_timeouts": {},
            "stage_failures": {},
            "stage_fallbacks": {},
            "snapshot_not_found_events": 0,
            "drop_reasons": {},
            "last_stage_timeout": None,
            "last_stage_failure": None,
            "last_drop": None,
            "last_completed": None,
            "recent_outcomes": [],
        }
    )
    from app.services.garden_motion import garden_motion_service

    health = {
        "status": "ok",
        "service": "ya-wamf-backend",
        "version": APP_VERSION,
        "ml": classifier_health,
        "naming": files["naming"],
        "db_pool": db_pool_health,
        "media_integrity_scan": get_media_integrity_scan_status(),
        # Photographs and visit media are always kept, so a folder that cannot be written is a
        # fault to report, not a setting someone chose (#622).
        "media_storage": {
            "available": media_cache.available,
            "error": media_cache.unavailable_reason,
            # Files an interrupted cleanup set aside that have not gone back yet; Health's incident
            # for them is open while this is above zero and closes by itself at zero.
            "set_aside_pending": media_cache.set_aside_pending_count,
            # Recovery copies kept beside a newer file at their name; open while above zero.
            "kept_copies": media_cache.kept_copies_count,
        },
        "mqtt": mqtt_health,
        "frigate_api": {"state": frigate_api.state, "last_failure": frigate_api.last_failure},
        "video_classifier": video_health,
        "high_quality_snapshots": high_quality_snapshot_health,
        "notification_dispatcher": notification_dispatch_health,
        "event_pipeline": event_pipeline_health,
        # Whether garden motion recordings decode on the Intel GPU or the CPU, and why. CPU decode
        # is a power cost, not a fault, so it never degrades the status above.
        "garden_motion_decode": garden_motion_service.decode_health(),
        "startup_warnings": startup_warnings,
        # The machine this is running on. A performance report cannot be sized
        # without it, and two bundles were exchanged on #300 before anyone could
        # say whether the host was a small box or a large one.
        "host": files["host"],
        # Where this process's memory sits. Resident memory grew eightfold in a
        # day with no change of model (#314), and a curve without attribution
        # can only be guessed at.
        "process_memory": {**files["process_memory"], "audio_buffer_entries": audio_buffer_entries()},
        "startup_instance_id": startup_instance_id,
        "startup_started_at": startup_started_at,
    }
    live_image_health = health["ml"].get("live_image") or {}
    live_image_status = str(live_image_health.get("status") or "").lower()

    # If startup had degraded phases or ML is unhealthy, top-level status should reflect it
    if (
        health["ml"]["status"] != "ok"
        or (live_image_status not in {"", "ok", "healthy"} or bool(live_image_health.get("recovery_active")))
        or startup_warnings
        or bool(mqtt_health.get("backlog_wait_active"))
        or bool(mqtt_health.get("recent_handler_slot_wait_exhaustion"))
        or bool(mqtt_health.get("stall_recovery_warning_active"))
        or int(notification_dispatch_health.get("dropped_jobs") or 0) > 0
        or event_pipeline_health.get("status") != "ok"
        or db_pool_is_degraded(db_pool_health)
        or not media_cache.available
        # No new detection can arrive without the broker, and none can be saved without Frigate.
        or mqtt_health.get("connection_state") in {"disconnected", "not_configured"}
        or frigate_api.state == "unreachable"
    ):
        health["status"] = "degraded"

    return health


# What `/health` tells a caller who isn't the owner: whether the app works, never how busy the
# computer is or what the cameras saw. New report fields stay with the owner unless listed here.
_VISITOR_HEALTH_FIELDS = (
    "status",
    "service",
    "version",
    "startup_warnings",
    "startup_instance_id",
    "startup_started_at",
)


@app.get("/health")
async def health_check(response: Response, is_owner: bool = Depends(caller_is_owner)) -> dict[str, object]:
    response.headers["Cache-Control"] = "no-store, max-age=0"
    health = await collect_health_payload()
    return health if is_owner else {field: health[field] for field in _VISITOR_HEALTH_FIELDS}


@app.get("/ready", response_model=ReadinessResponse)
async def readiness_check(response: Response) -> ReadinessResponse | JSONResponse:
    """Kubernetes/Compose readiness probe endpoint.

    Ready requires:
    - DB pool initialized (or test mode)
    - no non-fatal startup warnings recorded
    """
    startup_warnings = getattr(app.state, "startup_warnings", [])
    db_ready = is_db_pool_initialized() or _is_testing()
    ready = db_ready and not startup_warnings

    payload = ReadinessResponse(
        ready=ready,
        db_pool_initialized=db_ready,
        startup_warnings=startup_warnings,
        startup_instance_id=getattr(app.state, "startup_instance_id", "unknown"),
        startup_started_at=getattr(app.state, "startup_started_at", None),
    )
    if ready:
        response.headers["Cache-Control"] = "no-store, max-age=0"
        return payload
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content=payload.model_dump(),
        headers={"Cache-Control": "no-store, max-age=0"},
    )


@app.get("/api/sse")
async def sse_endpoint(request: Request, stream_auth: StreamAuth = Depends(get_stream_auth_context)):
    """Server-Sent Events endpoint for real-time updates.

    Opens with a Bearer header, a single-use ``?ticket=`` from
    ``POST /api/auth/stream-ticket``, or as a guest when public access is on.
    The session token is deliberately not accepted in the query string: nginx
    writes the full request line to its error log while the upstream is
    starting, and a ticket logged there is worthless a minute later.
    """
    auth = stream_auth.context
    session_exp = stream_auth.session_exp

    async def event_generator():
        queue = await broadcaster.subscribe()
        message_count = 0
        # Check token expiry every 60 events or heartbeats (~20 minutes idle, or
        # every 60 messages under active traffic — whichever comes first).
        _EXPIRY_CHECK_INTERVAL = 60
        try:
            # Send initial connection message with auth level
            yield f"data: {json.dumps({'type': 'connected', 'message': 'SSE Connected', 'auth_level': auth.auth_level})}\n\n"
            if auth.is_owner:
                # The status a page paints from, so a fresh or reconnected stream needs no reads.
                try:
                    snapshot = await system_status_service.current()
                    yield f"data: {json.dumps(status_event(snapshot))}\n\n"
                except Exception as exc:  # noqa: BLE001 - the stream works without it; the next push follows
                    log.warning("sse_status_snapshot_failed", error=str(exc))

            while True:
                try:
                    # Wait for a message or a timeout for heartbeat
                    message = await asyncio.wait_for(queue.get(), timeout=20.0)

                    # A subscriber the broadcaster dropped for falling behind receives nothing more,
                    # yet its heartbeats would keep the page believing it is live. End the stream so
                    # the page reconnects and starts again from a fresh status snapshot.
                    if not broadcaster.is_subscribed(queue):
                        log.info("sse_stream_closed_after_backpressure")
                        return

                    if (
                        stream_auth.session_version is not None
                        and stream_auth.session_version != settings.auth.session_version
                    ):
                        yield f"data: {json.dumps({'type': 'session_expired', 'message': 'Session has changed'})}\n\n"
                        return

                    if not auth.is_owner:
                        # Re-evaluate sharing on every delivery, not only at connect.
                        if not settings.public_access.enabled:
                            yield f"data: {json.dumps({'type': 'public_access_changed'})}\n\n"
                            return
                        # Guests receive invalidations only. The HTTP history routes
                        # re-check current parent visibility and sharing preferences.
                        # Never forward raw producer fields, IDs, diagnostics, or
                        # future owner message types through a denylist.
                        event_type = message.get("type")
                        history_signal = guest_history_signal(message)
                        if history_signal is not None:
                            message = {"type": history_signal}
                        elif event_type == "settings_updated":
                            data = message.get("data")
                            fields = data.get("changed_fields") if isinstance(data, dict) else None
                            if isinstance(fields, list) and not any(
                                isinstance(field, str)
                                and (
                                    field.startswith("public_access")
                                    or field in {"maintenance", "maintenance_retention_days"}
                                )
                                for field in fields
                            ):
                                continue
                            message = {"type": "public_access_changed"}
                        else:
                            continue

                    yield f"data: {json.dumps(message)}\n\n"
                except asyncio.TimeoutError:
                    if not broadcaster.is_subscribed(queue):
                        return
                    if (
                        stream_auth.session_version is not None
                        and stream_auth.session_version != settings.auth.session_version
                    ):
                        yield f"data: {json.dumps({'type': 'session_expired', 'message': 'Session has changed'})}\n\n"
                        return
                    if not auth.is_owner and not settings.public_access.enabled:
                        yield f"data: {json.dumps({'type': 'public_access_changed'})}\n\n"
                        return
                    # Send a JSON heartbeat rather than a comment-only frame. Some
                    # browser/proxy combinations are less reliable at keeping SSE
                    # streams alive when idle traffic is only comments.
                    yield f"data: {json.dumps({'type': 'heartbeat'})}\n\n"

                message_count += 1
                # Re-validate token expiry periodically (active traffic and idle both covered)
                if session_exp is not None and message_count % _EXPIRY_CHECK_INTERVAL == 0:
                    if datetime.now(timezone.utc) >= session_exp:
                        yield f"data: {json.dumps({'type': 'session_expired', 'message': 'Session token has expired'})}\n\n"
                        return
        finally:
            await broadcaster.unsubscribe(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/version", response_model=VersionResponse)
async def get_version():
    """Return the application version info. Git hash and branch are omitted from
    the unauthenticated response to reduce reconnaissance surface; they are
    available in the authenticated /api/health endpoint."""
    return {
        "version": APP_VERSION,
        "base_version": BASE_VERSION,
    }


@app.get("/metrics")
async def metrics():
    """Prometheus metrics endpoint."""
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
