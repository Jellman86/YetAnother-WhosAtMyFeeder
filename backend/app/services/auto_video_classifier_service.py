from __future__ import annotations

import asyncio
import contextlib
import math
import os
from pathlib import Path
import random
import shutil
import structlog
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Callable, Optional, Dict, Literal, cast
from io import BytesIO
from PIL import Image

from app.config import settings
from app.services.video_job_identity import reclassification_started_message, video_job_id
from app.services.frigate_client import frigate_client
from app.services.frigate_readiness import FRIGATE_NOT_READY
from app.services.high_quality_snapshot_service import high_quality_snapshot_service
from app.services.hq_classification_refinement import crop_labels_disputing_full_frame
from app.services import classifier_service as classifier_service_module
from app.services.broadcaster import broadcaster
from app.services.detection_presenter import resolve_notification_display_name
from app.services.live_label_names import (
    RunProgressStream,
    chosen_first,
    resolve_detection_label_names,
    with_label_names,
)
from app.services.media_cache import media_cache
from app.services.video_snapshot_service import reconcile_snapshot_identity, replace_video_snapshot
from app.services.video_scene_cache import VideoSceneCache
from app.services.video_classification_waiter import video_classification_waiter
from app.services.error_diagnostics import error_diagnostics_history
from app.services.frigate_missing_policy import apply_missing_policy
from app.services.maintenance_coordinator import maintenance_coordinator
from app.services.classification_input_provenance import (
    classification_evidence,
    ClassificationInputProvenance,
    build_snapshot_classification_input_context,
    load_snapshot_classification_input,
)
from app.database import get_db
from app.repositories.detection_repository import INITIAL_LABEL_SOURCE_FRIGATE_SUBLABEL, DetectionRepository
from app.routers.proxy import _get_valid_cached_recording_clip_path
from app.utils.tasks import create_background_task
from app.utils.system_stats import get_ram_usage_string
from app.utils.canonical_species import should_hide_species_label, user_facing_species_fields
from app.utils.api_datetime import serialize_api_datetime, utc_naive_datetime, utc_naive_now  # noqa: F401 - compatibility for tests
from app.utils.video_analysis import rank_video_top_frames
from app.utils.frigate_track import compact_frigate_path_data
from app.services.video_acquisition import ClipUnavailable, acquire_video_clip
from app.services.video_media_misses import VIDEO_MEDIA_MISS_REASONS, VideoMediaMissWindow

if TYPE_CHECKING:
    from app.repositories.detection_repository import Detection, VideoJobOrigin
    from app.services.detection_service import NonBirdSaveRejection, OwnerRequestIdentity

log = structlog.get_logger()


def resolve_video_concurrency(*, configured_background: int | None) -> int:
    """Video jobs classify through the background worker pool one image per
    worker, so job concurrency is the resolved background worker count - a
    separate knob could only queue or starve (#312 follow-up). Mirrors the
    background branch of classifier_service.resolve_image_worker_counts."""
    return max(1, int(configured_background)) if configured_background else 1


def decode_image_bytes(contents: bytes) -> Image.Image:
    image = Image.open(BytesIO(contents))
    image.load()
    return image


MAX_PENDING_QUEUE = 1000
# What an owner was looking at when they asked, for their latest requests; about 100 bytes each.
MAX_REMEMBERED_REQUESTS = 2000
# The durable queue is each capture's `video_classification_status`; the memory queue only holds
# what runs next. Restore tops the memory queue up to this many jobs from the database, never to
# its full capacity, so fresh captures and owner requests are never queued behind a reclaimed
# backlog. At one page a minute it still outpaces any real video throughput.
DURABLE_RESTORE_PAGE_SIZE = 200
# An automatic job whose capture is older than this is settled as not analysed instead of
# waiting on. Many owners keep Frigate recordings for a day, so an older clip may already be gone
# (the batch run reports those as frigate_retention_expired), and a result a day late no longer
# helps the notification or the live view it was for. Frigate keeps alert and detection clips ten
# days by default, so the owner can still analyse a settled capture by hand or with
# "Analyse all unknowns".
AUTOMATIC_BACKLOG_MAX_AGE = timedelta(hours=24)
# How many rows one cleanup pass settles for each reason, so a large backlog is trimmed over a few
# minutes instead of in one long write.
BACKLOG_SETTLE_BATCH = 500
# Error codes kept on a capture whose automatic job was settled as not analysed.
AUTO_VIDEO_OFF = "auto_video_off"
AUTO_VIDEO_BACKLOG_EXPIRED = "auto_video_backlog_expired"
STALE_TIMEOUT = "stale_timeout"
MAINTENANCE_VIDEO_STARVATION_RELIEF_SECONDS = 5.0
MAINTENANCE_DEPRIORITIZED_AGE_SECONDS = 15.0
MAINTENANCE_STALLED_AGE_SECONDS = 90.0
MAINTENANCE_REJECT_NEW_WORK_PENDING_THRESHOLD = 25
MAINTENANCE_REJECT_NEW_WORK_AGE_SECONDS = 45.0
MAINTENANCE_STATUS_DIAGNOSTIC_COOLDOWN_SECONDS = 60.0
# A job that outlives this threshold is considered stuck (e.g. hung in post-classification
# HQ snapshot generation) and will be forcibly cancelled by the stale watchdog so that the
# maintenance coordinator slot it holds is released.
_MAX_JOB_AGE_SECONDS = 600  # 10 minutes — any job exceeding this is stuck
_HQ_SNAPSHOT_TIMEOUT_SECONDS = 120.0  # generous ceiling for post-classification HQ work

# ---------------------------------------------------------------------------
# Circuit-breaker failure classification
# ---------------------------------------------------------------------------
# The circuit breaker exists to protect against a broken ML *inference*
# pipeline (timed-out or crashed workers). It must NOT open because Frigate was
# temporarily unreachable, because a task was cancelled during a normal
# service reset / shutdown, or because a healthy temporal run abstained when
# its frames lacked a confident consensus.
#
# Errors that originate on the Frigate side (connectivity, HTTP errors,
# timing races) or from task lifecycle events are excluded from the failure
# counter.  Only genuine ML inference failures count toward the threshold.

# Fixed error codes that must never increment the circuit-breaker counter.
_FRIGATE_CONNECTIVITY_ERRORS: frozenset[str] = frozenset(
    {
        # --- Event precheck errors (frigate_client.get_event_with_error) ---
        "event_not_found",  # Frigate 404: either an MQTT/DB race (event not yet committed) or the bird
        # did not accumulate enough frames to pass Frigate's min_initialized/threshold
        # gates — so Frigate published MQTT but never wrote the event to its DB.
        # See docs/troubleshooting/frigate-event-not-found.md for full details.
        "event_timeout",  # Frigate API request timed out
        "event_request_error",  # Network error reaching Frigate
        "event_unknown_error",  # Unexpected error during event fetch
        FRIGATE_NOT_READY,  # Frigate's API is starting or unreachable; the read was deferred
        # --- Clip fetch errors (frigate_client.get_clip_with_error) ---
        "clip_not_retained",  # Continuous recordings disabled or retention window expired (expected)
        "clip_not_found",  # Frigate 404 for clip (transient or expected)
        "clip_timeout",  # Clip fetch timed out
        "clip_request_error",  # Network error reaching Frigate
        "clip_unknown_error",  # Unexpected error during clip fetch
        "clip_invalid",  # Frigate returned a stub or non-MP4 body
        "clip_decode_failed",  # Frigate returned bytes that could not be decoded as video
        # --- Snapshot fallback media fetch (no inference was attempted) ---
        "snapshot_fetch_failed",  # No retained or upstream snapshot was available
        # --- Task lifecycle (not an inference failure) ---
        "video_cancelled",  # Task was cancelled during reset_state() or service shutdown
    }
)

# Dynamic error-code prefixes also excluded from the circuit-breaker counter.
# These cover the pattern "event_http_<status>" and "clip_http_<status>"
# produced when Frigate returns an unexpected HTTP status code.
_FRIGATE_CONNECTIVITY_ERROR_PREFIXES: tuple[str, ...] = (
    "event_http_",  # e.g. event_http_500, event_http_503
    "clip_http_",  # e.g. clip_http_400, clip_http_502
)
_NON_BREAKER_VIDEO_OUTCOMES: frozenset[str] = frozenset(
    {
        # classify_video() deliberately returns no candidates when valid frame
        # evidence is weak, ambiguous, hidden/unknown, or disagrees across
        # input representations. Worker/runtime failures are propagated as
        # typed errors before this outcome reaches the service.
        "video_no_results",
        "low_confidence",
        "below_threshold",
        "blocked_label",
        "blocked_species",
        "abstention_label",
        "unknown_catchall",
        "snapshot_no_usable_result",
    }
)
SNAPSHOT_FALLBACK_MAX_ATTEMPTS = 3
# Whole frames the high-quality photo pipeline may leave as the event photograph.
_HQ_WHOLE_FRAME_SNAPSHOT_SOURCES = frozenset({"hq_candidate_full_frame", "high_quality_snapshot"})
SNAPSHOT_FALLBACK_BACKGROUND_IMAGE_ADMISSION_TIMEOUT_SECONDS = 3.0
_VIDEO_TOP_FRAMES_LIMIT = 8
# When the precheck aborts because Frigate has no event yet AND no clip is
# cached locally, retry once. Frigate answers 404 for a visit it has not yet
# written, and a full clip auto-fetch may still be running (#1243). 60 seconds
# covers the common Frigate clip-finalisation lag without piling up retries
# during a real outage.
_PRECHECK_NO_CLIP_RETRY_DELAY_SECONDS = 60

# A classifier worker restarted mid-analysis says nothing about the visit, so
# the visit goes back on the queue once the worker has had time to come back.
# Bounded, so a clip that reliably hangs the worker still fails in the end.
WORKER_FAILURE_REQUEUE_REASONS: frozenset[str] = frozenset(
    {
        "video_worker_unavailable",
        "video_worker_heartbeat_timeout",
        "video_worker_startup_timeout",
        "video_worker_circuit_open",
    }
)
# Errors that say Frigate itself no longer has the event or its clip. Only these may
# apply the missing-media policy, which can delete a record (#1096). Excluded on
# purpose: ``clip_unavailable`` (the worker's own word when no clip loaded, given even
# when Frigate was never asked), ``clip_not_found`` (a 404 Frigate also answers while
# it is still writing the clip), ``clip_invalid`` and ``clip_decode_failed`` (a local
# read or decode of a downloaded file failed), timeouts, HTTP and network errors, and
# ``video_exception``.
MISSING_UPSTREAM_MEDIA_ERRORS: frozenset[str] = frozenset({"event_not_found", "clip_not_retained"})
WORKER_FAILURE_MAX_REQUEUES = 2
WORKER_FAILURE_REQUEUE_DELAY_SECONDS = 20.0
_PRECHECK_NO_CLIP_MAX_RETRIES = 1
_RETRIABLE_ON_LATE_CLIP_ERRORS: frozenset[str] = frozenset(
    {
        "clip_not_found",
        "clip_not_retained",
        "event_not_found",
        "clip_unavailable",
    }
)
BackgroundImageClassificationUnavailableError = getattr(
    classifier_service_module,
    "BackgroundImageClassificationUnavailableError",
    RuntimeError,
)
get_classifier = classifier_service_module.get_classifier
resolve_live_classifier = getattr(
    classifier_service_module,
    "resolve_live_classifier",
    lambda classifier=None: classifier or get_classifier(),
)
VideoClassificationWorkerError = classifier_service_module.VideoClassificationWorkerError
JobSource = Literal["live", "manual", "maintenance"]
BreakerSource = Literal["live", "manual", "maintenance", "recovery"]
QueuedVideoJob = tuple[str, str, bool, bool, JobSource]
# The lane a job runs in follows who started it: automatic work keeps live priority, an owner's
# request its manual lane, and a batch run the maintenance lane.
_SOURCE_FOR_ORIGIN: dict[VideoJobOrigin, JobSource] = {"auto": "live", "manual": "manual", "batch": "maintenance"}
_ORIGIN_FOR_SOURCE: dict[JobSource, VideoJobOrigin] = {"live": "auto", "manual": "manual", "maintenance": "batch"}


def _dispatch_rank(source: JobSource, index: int) -> tuple[int, float, int]:
    if source == "manual":
        return (0, index, index)
    if source == "live":
        return (1, -index, index)
    return (2, index, index)


class VideoJobQueue(asyncio.Queue[QueuedVideoJob]):
    """Bounded queue that gives owner requests and new captures a chance to run."""

    def _init(self, maxsize: int) -> None:
        self._queue: deque[QueuedVideoJob] = deque()
        self._items_available = asyncio.Event()

    def _put(self, item: QueuedVideoJob) -> None:
        self._queue.append(item)
        self._items_available.set()

    def _get(self) -> QueuedVideoJob:
        return self._take(lambda job, index: _dispatch_rank(job[4], index))

    def _take(self, rank: Callable[[QueuedVideoJob, int], tuple[int, float, int] | None]) -> QueuedVideoJob:
        best = min(
            (priority for index, job in enumerate(self._queue) if (priority := rank(job, index)) is not None),
            default=None,
        )
        if best is None:
            raise asyncio.QueueEmpty
        index = best[2]
        item = self._queue[index]
        del self._queue[index]
        return item

    def take_ready(self, rank: Callable[[QueuedVideoJob, int], tuple[int, float, int] | None]) -> QueuedVideoJob:
        item = self._take(rank)
        self._wakeup_next(self._putters)
        return item

    async def wait_for_items(self) -> None:
        if self.empty():
            self._items_available.clear()
            await self._items_available.wait()

    def remove_where(
        self, predicate: Callable[[QueuedVideoJob], bool], *, limit: int | None = None
    ) -> list[QueuedVideoJob]:
        """Take queued jobs out without running them, oldest first."""
        removed: list[QueuedVideoJob] = []
        kept: deque[QueuedVideoJob] = deque()
        for item in self._queue:
            if (limit is None or len(removed) < limit) and predicate(item):
                removed.append(item)
            else:
                kept.append(item)
        self._queue = kept
        for _ in removed:
            self.task_done()
        return removed


def _empty_breaker_state() -> dict[BreakerSource, dict[str, object]]:
    sources: tuple[BreakerSource, ...] = ("live", "manual", "maintenance", "recovery")
    return {source: {"failure_events": deque(), "failure_event_ids": set(), "open_until": None} for source in sources}


def _empty_timeout_state() -> dict[JobSource, dict[str, object]]:
    return {
        "live": {"count": 0, "last": None},
        "manual": {"count": 0, "last": None},
        "maintenance": {"count": 0, "last": None},
    }


def _active_model_id_or_none() -> str | None:
    """The model currently doing classification, or nothing if it cannot be known."""
    try:
        from app.services.model_manager import model_manager

        return str(getattr(model_manager, "active_model_id", "") or "").strip() or None
    except Exception:
        return None


def attach_classification_provenance(
    result: dict,
    *,
    input_source: str | None,
    model_id: str | None,
) -> dict:
    """Record which model and which input produced a classification.

    The video path builds its results with provenance attached. The snapshot
    fallback ranks probabilities through a helper that carries none, so the
    model id was never recorded and the detection card could not name the model
    that did the work. Measured on a live install: 11 completed classifications
    with no model id, every one from a snapshot source.

    Anything the classifier already reported wins; this only fills gaps, so a
    result that knows its own model is never relabelled with the active one.
    """
    enriched = dict(result)
    if input_source:
        enriched.setdefault("input_source", input_source)
    normalized_model_id = str(model_id or "").strip()
    if normalized_model_id:
        enriched.setdefault("model_id", normalized_model_id)
    return enriched


class AutoVideoClassifierService:
    """
    Service to automatically classify video clips from Frigate events.

    This service polls Frigate for clip availability, downloads it,
    runs the temporal ensemble classifier, and saves results to the DB.
    """

    def __init__(self):
        self._active_tasks: Dict[str, asyncio.Task] = {}
        # `_classifier` is exposed as a property that re-resolves against the
        # singleton on every access — see issue #50. Tests that overwrite
        # `service._classifier = mock` use the property setter, which pins the
        # mock for the lifetime of that test.
        self._classifier_ref = get_classifier()
        self._breaker_state = _empty_breaker_state()
        self._timeout_state = _empty_timeout_state()
        # Whether Frigate had the event and clip for each recent automatic run (#1191).
        self._media_misses = VideoMediaMissWindow()
        self._pending_queue = VideoJobQueue(maxsize=MAX_PENDING_QUEUE)
        self._pending_ids: set[str] = set()
        self._pending_metadata: dict[str, dict[str, object]] = {}
        self._active_metadata: dict[str, dict[str, object]] = {}
        # Manual requests may join queued live/maintenance work. Keep one
        # physical event owner while preserving user-initiated fallback and
        # feedback semantics for the eventual result.
        self._manual_requested_ids: set[str] = set()
        # What each visit was called when its owner asked for a reclassification. Outlives the
        # marker above, which a finishing task clears before its own retry sets it again.
        self._manual_request_identities: dict[str, "OwnerRequestIdentity"] = {}
        self._queue_lock = asyncio.Lock()
        self._processor_task: Optional[asyncio.Task] = None
        self._stale_task: Optional[asyncio.Task] = None
        self._running = False
        self._last_mqtt_throttle_log_ts: float = 0.0
        # Fixed-size, scheduler-observed counters. Health polling must not accrue time.
        self._queue_observed_at: float | None = None
        self._queue_observation: dict[str, bool] | None = None
        self._queue_pressure_seconds = {
            "observed_seconds": 0.0,
            "live_pressure_seconds": 0.0,
            "mqtt_critical_seconds": 0.0,
            "live_gate_closed_seconds": 0.0,
            "capacity_wait_seconds": 0.0,
            "circuit_wait_seconds": 0.0,
            "maintenance_capacity_wait_seconds": 0.0,
        }
        self._queue_transition_counts = {"starts": 0, "relief_starts": 0, "finishes": 0}
        self._maintenance_last_progress_at: float | None = None
        self._last_reported_maintenance_state: str | None = None
        self._last_reported_maintenance_state_at: float | None = None
        # Sleeping retry tasks scheduled by _schedule_precheck_retry. Tracked
        # so stop()/reset_state() can cancel them and so we never schedule a
        # second concurrent retry for the same event_id.
        self._precheck_retry_tasks: Dict[str, asyncio.Task] = {}
        self._retry_metadata: dict[str, dict[str, object]] = {}
        # How often each visit has gone back on the queue after its worker was
        # lost, and the sleeping tasks that will queue them; both cleared when
        # the visit ends one way or the other.
        self._worker_failure_requeues: Dict[str, int] = {}
        self._worker_failure_retry_tasks: Dict[str, asyncio.Task] = {}
        # Jobs waiting in the database and not held in memory, counted by the backlog watchdog;
        # health reads never touch the database.
        self._durable_backlog: dict[str, object] = {
            "total": 0,
            "by_origin": dict.fromkeys(("auto", "manual", "batch"), 0),
            "counted_at": None,
        }
        self._settled_jobs_by_reason: dict[str, int] = dict.fromkeys(
            (AUTO_VIDEO_OFF, AUTO_VIDEO_BACKLOG_EXPIRED, STALE_TIMEOUT), 0
        )

    @property
    def _classifier(self):  # type: ignore[override]
        refreshed = resolve_live_classifier(self._classifier_ref)
        if refreshed is not self._classifier_ref:
            self._classifier_ref = refreshed
        return refreshed

    @_classifier.setter
    def _classifier(self, value) -> None:
        # Tests assign directly (e.g. ``service._classifier = fake``).
        # Pin the value via the same backing field used by the getter so the
        # next access still routes through resolve_live_classifier (which
        # leaves non-ClassifierService objects untouched, so mocks survive).
        self._classifier_ref = value

    @staticmethod
    def _maintenance_holder_id(source: JobSource, event_id: str) -> str:
        return f"{source}:{event_id}"

    async def start(self):
        """Start the queue processor."""
        if self._running:
            return
        self._running = True
        # Belt-and-braces idempotency for stop/start cycles and tests.
        media_cache.unregister_recording_clip_listener(self._on_recording_clip_cached)
        media_cache.register_recording_clip_listener(self._on_recording_clip_cached)
        self._processor_task = create_background_task(self._process_queue_loop(), name="video_classifier_queue")
        self._stale_task = create_background_task(self._stale_watchdog_loop(), name="video_classifier_stale_watchdog")
        recovered = await self._restore_unfinished_jobs()
        log.info("AutoVideoClassifierService started")
        if recovered:
            log.info("Recovered unfinished video classifications", recovered=recovered)

    async def stop(self):
        """Stop the queue processor."""
        self._running = False
        self._observe_queue_state(None)
        media_cache.unregister_recording_clip_listener(self._on_recording_clip_cached)
        if self._processor_task:
            self._processor_task.cancel()
            try:
                await self._processor_task
            except asyncio.CancelledError:
                pass
        if self._stale_task:
            self._stale_task.cancel()
            try:
                await self._stale_task
            except asyncio.CancelledError:
                pass
        active_tasks = list(self._active_tasks.values())
        for task in active_tasks:
            task.cancel()
        if active_tasks:
            await asyncio.gather(*active_tasks, return_exceptions=True)
        self._active_tasks.clear()
        # Cancel any sleeping precheck retries so they do not fire after stop.
        for retry_task in list(self._precheck_retry_tasks.values()):
            retry_task.cancel()
        self._precheck_retry_tasks.clear()
        self._cancel_worker_failure_requeues()
        self._retry_metadata.clear()
        while not self._pending_queue.empty():
            try:
                self._pending_queue.get_nowait()
                self._pending_queue.task_done()
            except asyncio.QueueEmpty:
                break
        self._pending_ids.clear()
        self._pending_metadata.clear()
        self._active_metadata.clear()
        self._manual_requested_ids.clear()
        self._manual_request_identities.clear()
        self._timeout_state = _empty_timeout_state()
        log.info("AutoVideoClassifierService stopped")

    async def _on_recording_clip_cached(self, event_id: str) -> None:
        """Re-queue stranded video classification when a late recording clip lands."""
        if not self._running:
            return
        self._cleanup_completed_tasks()
        if event_id in self._active_tasks or event_id in self._pending_ids:
            return
        if event_id in self._precheck_retry_tasks or event_id in self._worker_failure_retry_tasks:
            return
        if self._is_circuit_open("live") and self._is_circuit_open("maintenance"):
            return

        try:
            async with get_db() as db:
                repo = DetectionRepository(db)
                detection = await repo.get_by_frigate_event(event_id)
        except Exception as exc:
            log.warning(
                "Recording-clip-cached lookup failed",
                event_id=event_id,
                error=str(exc),
            )
            return

        if detection is None:
            return

        status = (getattr(detection, "video_classification_status", "") or "").strip().lower()
        if status != "failed":
            return

        error = (getattr(detection, "video_classification_error", "") or "").strip().lower()
        if error not in _RETRIABLE_ON_LATE_CLIP_ERRORS:
            return

        camera = (getattr(detection, "camera_name", "") or "").strip()
        if not camera:
            return

        try:
            async with get_db() as db:
                origin = await DetectionRepository(db).get_video_classification_origin(event_id)
        except Exception as exc:
            log.warning("Recording-clip-cached origin lookup failed", event_id=event_id, error=str(exc))
            return
        # Re-running an automatic job is automatic work too: the off switch stops it.
        if origin == "auto" and not settings.classification.auto_video_classification:
            return
        detection_time = getattr(detection, "detection_time", None)

        log.info(
            "Recording clip arrived after auto-classify failed; re-queueing",
            event_id=event_id,
            prior_error=error,
        )
        self._record_diagnostic(
            event_id,
            reason_code="auto_classify_retry_after_late_clip",
            message=(
                "Recording clip became available after auto-classification had failed; "
                "re-running video classification with the cached clip."
            ),
            severity="info",
            context={"prior_error": error},
        )
        await self.queue_classification(
            event_id,
            camera,
            skip_delay=True,
            source="maintenance",
            origin=origin,
            captured_at_epoch=(
                detection_time.replace(tzinfo=timezone.utc).timestamp()
                if isinstance(detection_time, datetime)
                else None
            ),
        )

    async def reset_state(self):
        """Cancel active tasks and clear pending queue without stopping the service."""
        # Cancel sleeping precheck retries first so they don't try to enqueue
        # work into the state we're about to clear.
        for retry_task in list(self._precheck_retry_tasks.values()):
            retry_task.cancel()
        self._precheck_retry_tasks.clear()
        self._cancel_worker_failure_requeues()
        self._retry_metadata.clear()
        for task in self._active_tasks.values():
            task.cancel()
        for task in list(self._active_tasks.values()):
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception as e:
                log.error("Video classifier task failed during reset", error=str(e))
        self._active_tasks.clear()

        # Drain pending queue
        while not self._pending_queue.empty():
            try:
                item = self._pending_queue.get_nowait()
                self._pending_metadata.pop(str(item[0]), None)
                self._pending_queue.task_done()
            except asyncio.QueueEmpty:
                break
        self._pending_ids.clear()
        self._pending_metadata.clear()
        self._active_metadata.clear()
        self._manual_requested_ids.clear()
        self._manual_request_identities.clear()

        # Reset circuit breaker state
        self._reset_all_breakers()
        self._note_queue_transition()

    async def _process_queue_loop(self):
        """Background loop to process queued classification tasks."""
        while self._running:
            try:
                self._cleanup_completed_tasks()

                max_concurrent = resolve_video_concurrency(
                    configured_background=settings.classification.background_worker_count
                )
                throttle_state = self._get_mqtt_throttle_state(max_concurrent)
                effective_max = throttle_state["effective_max_concurrent"]
                self._observe_queue_state(throttle_state)

                if throttle_state["throttled"]:
                    now = time.time()
                    if now - self._last_mqtt_throttle_log_ts >= 15:
                        self._last_mqtt_throttle_log_ts = now
                        log.info(
                            "Throttling background video classification",
                            throttled_for_mqtt_pressure=throttle_state["throttled_for_mqtt_pressure"],
                            throttled_for_live_pressure=throttle_state["throttled_for_live_pressure"],
                            mqtt_pressure_level=throttle_state["mqtt_pressure_level"],
                            mqtt_in_flight=throttle_state["mqtt_in_flight"],
                            mqtt_capacity=throttle_state["mqtt_capacity"],
                            live_in_flight=throttle_state["live_in_flight"],
                            live_queued=throttle_state["live_queued"],
                            configured_max=max_concurrent,
                            effective_max=effective_max,
                        )

                if effective_max <= 0:
                    await asyncio.sleep(1)
                    continue

                if len(self._active_tasks) >= effective_max:
                    await asyncio.sleep(1)
                    continue

                async with self._queue_lock:
                    dispatched = await self._dispatch_next_job(throttle_state)
                    pending = not self._pending_queue.empty()
                if pending and not dispatched:
                    await asyncio.sleep(1)
                elif not pending and not dispatched:
                    try:
                        await asyncio.wait_for(self._pending_queue.wait_for_items(), timeout=1.0)
                    except asyncio.TimeoutError:
                        pass

            except asyncio.CancelledError:
                break
            except Exception as e:
                log.error("Error in video classification queue loop", error=str(e))
                await asyncio.sleep(5)

    async def _dispatch_next_job(self, throttle_state: dict) -> bool:
        """Transfer ownership to a worker or settle a queued job while admission is locked."""
        relief = throttle_state.get("maintenance_starvation_relief_active")
        batch_wait = throttle_state.get("oldest_maintenance_pending_age_seconds")
        batch_due = (
            isinstance(batch_wait, (int, float))
            and batch_wait >= MAINTENANCE_VIDEO_STARVATION_RELIEF_SECONDS
            and time.monotonic() - (self._maintenance_last_progress_at or 0)
            >= MAINTENANCE_VIDEO_STARVATION_RELIEF_SECONDS
        )
        capacity_blocked = False
        circuit_blocked = False

        def rank(job: QueuedVideoJob, index: int) -> tuple[int, float, int] | None:
            nonlocal circuit_blocked
            event_id, *_args, queued_source = job
            source = self._dispatch_source(event_id, queued_source)
            if self._automatic_job_settle_reason(event_id) is None:
                if capacity_blocked and source == "maintenance":
                    return None
                if self._is_circuit_open(self._job_breaker_source(event_id, source)):
                    circuit_blocked = True
                    return None
            if source == "maintenance" and (relief or batch_due):
                return (0, index, index) if relief else (1, index, index)
            if source == "live":
                captured = self._job_captured_at_epoch(event_id)
                if captured is not None:
                    return (2, -captured, index)
                return (2, -index, index)
            return (3, index, index) if source == "maintenance" else _dispatch_rank(source, index)

        while True:
            try:
                job = self._pending_queue.take_ready(rank)
            except asyncio.QueueEmpty:
                blocked_reason = "maintenance_capacity" if capacity_blocked else "circuit" if circuit_blocked else None
                self._observe_queue_state(throttle_state, blocked_reason=blocked_reason)
                return False
            frigate_event, camera, skip_delay, fallback_to_snapshot, queued_source = job
            source = self._dispatch_source(frigate_event, queued_source)
            maintenance_holder_id = None
            try:
                if frigate_event in self._active_tasks:
                    self._release_from_memory([job])
                    return True

                settle_reason = self._automatic_job_settle_reason(frigate_event)
                if settle_reason is not None:
                    settled = await self._settle_automatic_jobs([frigate_event], settle_reason)
                    if not settled and not self._job_metadata(frigate_event).get("durable"):
                        await video_classification_waiter.publish(frigate_event, "skipped", error=settle_reason)
                    self._release_from_memory([job])
                    return True

                if source == "maintenance":
                    holder_id = self._maintenance_holder_id(source, frigate_event)
                    if not await maintenance_coordinator.try_acquire(holder_id, kind="video_classification"):
                        self._pending_queue.put_nowait(job)
                        capacity_blocked = True
                        continue
                    maintenance_holder_id = holder_id

                # Start task - skip initial delay for queued (historical) tasks
                pending_metadata = self._pending_metadata.get(frigate_event, {})
                task = create_background_task(
                    self._process_event(
                        frigate_event,
                        camera,
                        skip_delay=skip_delay,
                        fallback_to_snapshot=fallback_to_snapshot,
                        source=source,
                        precheck_retry_attempt=int(pending_metadata.get("precheck_retry_attempt") or 0),
                    ),
                    name=f"video_classifier:{frigate_event}",
                )
                self._active_tasks[frigate_event] = task
                started_at_epoch = time.time()
                self._active_metadata[frigate_event] = {
                    "source": source,
                    "queued_at": pending_metadata.get("queued_at", time.monotonic()),
                    "started_at": time.monotonic(),
                    # Keep the queue admission time as the job's identity timestamp.
                    # Replacing it with the worker start time made rows jump whenever
                    # queued work became active.
                    "queued_at_epoch": pending_metadata.get("queued_at_epoch", started_at_epoch),
                    "started_at_epoch": started_at_epoch,
                    "updated_at_epoch": started_at_epoch,
                    "phase": "preparing",
                    "current": 0,
                    "total": int(settings.classification.video_classification_frames or 0),
                    "manual_requested": (source == "manual" or frigate_event in self._manual_requested_ids),
                    "maintenance_holder_id": maintenance_holder_id,
                    "origin": pending_metadata.get("origin"),
                    "recovered": pending_metadata.get("recovered", False),
                    "captured_at_epoch": pending_metadata.get("captured_at_epoch"),
                }
                if source == "maintenance":
                    self._maintenance_last_progress_at = time.monotonic()
                task.add_done_callback(lambda t, eid=frigate_event: self._cleanup_task(eid, t))
                # Only clear pending dedupe marker after active registration.
                self._pending_ids.discard(frigate_event)
                self._pending_metadata.pop(frigate_event, None)
                self._queue_transition_counts["starts"] += 1
                if throttle_state.get("maintenance_starvation_relief_active"):
                    self._queue_transition_counts["relief_starts"] += 1
                self._note_queue_transition()

                log.debug(
                    "Started queued video classification",
                    event_id=frigate_event,
                    queue_size=self._pending_queue.qsize(),
                )
                return True
            except Exception:
                if maintenance_holder_id:
                    await maintenance_coordinator.release(maintenance_holder_id)
                self._release_from_memory([job])
                log.exception("Failed to start queued video classification", event_id=frigate_event)
                return True
            finally:
                self._pending_queue.task_done()

    def _dispatch_source(self, event_id: str, queued_source: JobSource) -> JobSource:
        return "manual" if event_id in self._manual_requested_ids else queued_source

    def _get_mqtt_throttle_state(self, configured_max: int) -> dict:
        """Reduce background concurrency when MQTT ingest pressure or Live Classifier pressure rises."""
        configured = max(1, int(configured_max or 1))

        # 1. Check MQTT Pressure
        try:
            from app.services.mqtt_service import mqtt_service

            mqtt_status = mqtt_service.get_status()
            mqtt_level = str(mqtt_status.get("pressure_level") or "normal")
            in_flight = int(mqtt_status.get("in_flight") or 0)
            capacity = int(mqtt_status.get("in_flight_capacity") or 0)
        except Exception:
            mqtt_status = {}
            mqtt_level = "unknown"
            in_flight = 0
            capacity = 0

        # 2. Check Live Classifier Pressure
        live_in_flight = 0
        live_queued = 0
        live_pressure_active = False
        try:
            admission_status = self._classifier.get_admission_status()
            live_status = admission_status.get("live") or {}
            live_in_flight = int(live_status.get("running") or 0)
            live_queued = int(live_status.get("queued") or 0)
            # Drain existing video work but stop starting new work whenever any live work exists.
            live_pressure_active = live_in_flight > 0 or live_queued > 0
        except Exception:
            live_in_flight = 0
            live_queued = 0
            live_pressure_active = False

        oldest_maintenance_pending_age = self._oldest_pending_age_seconds(source="maintenance")
        maintenance_starvation_relief_active = bool(
            live_pressure_active
            and mqtt_level != "critical"
            and isinstance(oldest_maintenance_pending_age, (int, float))
            and oldest_maintenance_pending_age >= MAINTENANCE_VIDEO_STARVATION_RELIEF_SECONDS
        )

        effective = configured

        # Priority 1: MQTT ingest pressure (system-wide safety)
        if mqtt_level == "critical":
            effective = 0
        elif mqtt_level == "high":
            effective = min(effective, 1)
        elif mqtt_level == "elevated":
            effective = min(effective, max(1, configured // 2))

        mqtt_throttled = effective < configured

        # Priority 2: Live event pressure (UI responsiveness)
        # Drain in-flight video work, but do not start new video jobs while live work exists.
        # If maintenance work has been starved for a sustained window, allow one
        # queued maintenance slot through unless MQTT pressure is already critical.
        if live_pressure_active and not maintenance_starvation_relief_active:
            effective = 0
        elif maintenance_starvation_relief_active:
            effective = max(1, min(effective, 1))

        throttled = effective < configured
        return {
            "throttled": throttled,
            "throttled_for_mqtt_pressure": mqtt_throttled,
            "throttled_for_live_pressure": live_pressure_active,
            "maintenance_starvation_relief_active": maintenance_starvation_relief_active,
            "configured_max_concurrent": configured,
            "effective_max_concurrent": effective,
            "mqtt_pressure_level": mqtt_level,
            "mqtt_in_flight": in_flight,
            "mqtt_capacity": capacity,
            "mqtt_status": mqtt_status,
            "live_pressure_active": live_pressure_active,
            "live_in_flight": live_in_flight,
            "live_queued": live_queued,
            "oldest_maintenance_pending_age_seconds": oldest_maintenance_pending_age,
        }

    def _observe_queue_state(self, throttle: dict | None, *, blocked_reason: str | None = None) -> None:
        """Accrue the previous scheduler observation; never called by status getters."""
        now = time.monotonic()
        if self._queue_observation is not None and self._queue_observed_at is not None:
            elapsed = max(0.0, now - self._queue_observed_at)
            self._queue_pressure_seconds["observed_seconds"] += elapsed
            for name, active in self._queue_observation.items():
                if active:
                    self._queue_pressure_seconds[name] += elapsed
        self._queue_observed_at = now
        if throttle is None:
            self._queue_observation = None
            return
        pending = bool(self._pending_metadata)
        critical = throttle.get("mqtt_pressure_level") == "critical"
        live = bool(throttle.get("live_pressure_active"))
        effective = int(throttle.get("effective_max_concurrent") or 0)
        self._queue_observation = {
            "live_pressure_seconds": live,
            "mqtt_critical_seconds": critical,
            "live_gate_closed_seconds": pending and live and not critical and effective == 0,
            "capacity_wait_seconds": pending and effective > 0 and len(self._active_tasks) >= effective,
            "circuit_wait_seconds": pending and blocked_reason == "circuit",
            "maintenance_capacity_wait_seconds": pending and blocked_reason == "maintenance_capacity",
        }

    def _note_queue_transition(self) -> None:
        if self._running:
            self._observe_queue_state(
                self._get_mqtt_throttle_state(
                    resolve_video_concurrency(configured_background=settings.classification.background_worker_count)
                )
            )

    @staticmethod
    def _reported_job_source(metadata: dict[str, object]) -> JobSource:
        """Match Jobs' manual-request overlay without changing physical ownership."""
        source = "manual" if metadata.get("manual_requested") else str(metadata.get("source") or "maintenance")
        return cast(JobSource, source if source in {"live", "manual", "maintenance"} else "maintenance")

    def _queue_metrics(self) -> dict[str, object]:
        now = time.monotonic()
        pending = dict.fromkeys(("live", "manual", "maintenance"), 0)
        active = dict(pending)
        oldest: dict[str, float | None] = dict.fromkeys(pending)
        phases: dict[str, int] = {}
        for metadata in self._pending_metadata.values():
            source = self._reported_job_source(metadata)
            pending[source] += 1
            queued_at = metadata.get("queued_at")
            if isinstance(queued_at, (int, float)) and math.isfinite(queued_at):
                age = max(0.0, now - queued_at)
                oldest[source] = max(oldest[source] or 0.0, age)
        for metadata in self._active_metadata.values():
            active[self._reported_job_source(metadata)] += 1
            phase = str(metadata.get("phase") or "preparing")
            if phase not in {"preparing", "analyzing", "updating_photo"}:
                phase = "other"
            phases[phase] = phases.get(phase, 0) + 1
        pressure = {name: round(value, 3) for name, value in self._queue_pressure_seconds.items()}
        observed = self._queue_pressure_seconds["observed_seconds"]
        return {
            "pending_by_source": pending,
            "oldest_pending_age_seconds_by_source": {
                source: round(age, 3) if age is not None else None for source, age in oldest.items()
            },
            "active_by_source": active,
            "active_by_phase": phases,
            "scheduler_pressure": {
                **pressure,
                "live_pressure_fraction": self._queue_pressure_seconds["live_pressure_seconds"] / observed
                if observed > 0
                else None,
                **self._queue_transition_counts,
            },
        }

    def _cancel_stuck_tasks(self) -> int:
        """Cancel active tasks that have been running longer than _MAX_JOB_AGE_SECONDS.

        A hung task (e.g. blocked inside HQ snapshot generation after a successful
        classification run) will never fire its done-callback, so the maintenance
        coordinator slot it holds is never released.  Forcibly cancelling it lets
        the CancelledError propagate through _process_event, which triggers
        _cleanup_task via the done-callback and releases the coordinator.

        Returns the number of tasks cancelled.
        """
        now = time.monotonic()
        cancelled = 0
        for event_id, task in list(self._active_tasks.items()):
            if task.done():
                continue
            metadata = self._active_metadata.get(event_id) or {}
            started_at = metadata.get("started_at")
            if not isinstance(started_at, (int, float)):
                continue
            job_age = now - float(started_at)
            if job_age > _MAX_JOB_AGE_SECONDS:
                log.warning(
                    "Cancelling stuck video classification task",
                    event_id=event_id,
                    job_age_seconds=round(job_age, 1),
                    max_age_seconds=_MAX_JOB_AGE_SECONDS,
                    source=metadata.get("source"),
                )
                task.cancel()
                cancelled += 1
        return cancelled

    async def _stale_watchdog_loop(self):
        """Keep the durable backlog moving and honest, and cancel tasks that hold a slot too long."""
        while self._running:
            try:
                await self._maintain_durable_backlog()
                stuck_count = self._cancel_stuck_tasks()
                if stuck_count:
                    log.warning("Cancelled stuck video classification tasks", count=stuck_count)
            except asyncio.CancelledError:
                break
            except Exception as e:
                log.error("Error in stale watchdog loop", error=str(e))
            await asyncio.sleep(60)

    def _breaker_bucket(self, source: BreakerSource) -> dict[str, object]:
        return self._breaker_state[source]

    def _timeout_bucket(self, source: JobSource) -> dict[str, object]:
        return self._timeout_state[source]

    def _reset_all_breakers(self) -> None:
        self._breaker_state = _empty_breaker_state()

    @property
    def _failure_events(self) -> deque[tuple[float, str]]:
        return cast(deque[tuple[float, str]], self._breaker_bucket("live")["failure_events"])

    @_failure_events.setter
    def _failure_events(self, value: deque[tuple[float, str]]) -> None:
        self._breaker_bucket("live")["failure_events"] = value

    @property
    def _failure_event_ids(self) -> set[str]:
        return cast(set[str], self._breaker_bucket("live")["failure_event_ids"])

    @_failure_event_ids.setter
    def _failure_event_ids(self, value: set[str]) -> None:
        self._breaker_bucket("live")["failure_event_ids"] = value

    @property
    def _circuit_open_until(self) -> float | None:
        return cast(float | None, self._breaker_bucket("live")["open_until"])

    @_circuit_open_until.setter
    def _circuit_open_until(self, value: float | None) -> None:
        self._breaker_bucket("live")["open_until"] = value

    def _job_breaker_source(self, event_id: str, source: JobSource) -> BreakerSource:
        if source == "live" and self._job_metadata(event_id).get("recovered"):
            return "recovery"
        return source

    def _prune_failures(self, source: BreakerSource):
        window = settings.classification.video_classification_failure_window_minutes * 60
        now = time.time()
        failure_events = cast(deque[tuple[float, str]], self._breaker_bucket(source)["failure_events"])
        failure_event_ids = cast(set[str], self._breaker_bucket(source)["failure_event_ids"])
        while failure_events and now - failure_events[0][0] > window:
            _, event_id = failure_events.popleft()
            failure_event_ids.discard(event_id)

    def _note_finished_run(self, event_id: str, media_miss: Optional[str], source: JobSource) -> None:
        """Measure one finished automatic run against Frigate keeping its event and clip.

        Called once per run that reached an end, whatever its result. A manual run, or one a
        manual request joined, often reaches an old visit whose clip has expired, which says
        nothing about Frigate now.
        """
        if source == "manual" or event_id in self._manual_requested_ids:
            return
        self._media_misses.record(missed=media_miss is not None, source=source)

    def _record_failure(self, event_id: str, error: Optional[str] = None, *, source: JobSource = "live"):
        # Frigate-connectivity and task-lifecycle errors do not count toward the
        # circuit-breaker threshold. Neither do healthy classifier abstentions.
        # Only genuine ML inference failures count.
        if error is not None:
            if error in _FRIGATE_CONNECTIVITY_ERRORS or error in _NON_BREAKER_VIDEO_OUTCOMES:
                return
            if any(error.startswith(pfx) for pfx in _FRIGATE_CONNECTIVITY_ERROR_PREFIXES):
                return
        source = self._job_breaker_source(event_id, source)
        self._prune_failures(source)
        failure_events = cast(deque[tuple[float, str]], self._breaker_bucket(source)["failure_events"])
        failure_event_ids = cast(set[str], self._breaker_bucket(source)["failure_event_ids"])
        if event_id in failure_event_ids:
            return
        now = time.time()
        failure_events.append((now, event_id))
        failure_event_ids.add(event_id)

        threshold = settings.classification.video_classification_failure_threshold
        if len(failure_events) >= threshold:
            cooldown = settings.classification.video_classification_failure_cooldown_minutes * 60
            self._breaker_bucket(source)["open_until"] = now + cooldown
            log.warning(
                "Video classification circuit opened",
                failures=len(failure_events),
                source=source,
                cooldown_minutes=settings.classification.video_classification_failure_cooldown_minutes,
            )
            error_diagnostics_history.record(
                source="video_classifier",
                component="auto_video_classifier",
                reason_code="video_circuit_opened",
                message="Video classification circuit opened after repeated failures",
                severity="error",
                event_id=event_id,
                correlation_key=f"video:circuit_open:{source}",
                worker_pool="video",
                context={
                    "failure_count": len(failure_events),
                    "cooldown_minutes": settings.classification.video_classification_failure_cooldown_minutes,
                    "last_error": error,
                    "source": source,
                },
            )

    def _record_success(self, event_id: str, *, source: JobSource = "live"):
        self._worker_failure_requeues.pop(event_id, None)
        source = self._job_breaker_source(event_id, source)
        self._prune_failures(source)
        failure_events = cast(deque[tuple[float, str]], self._breaker_bucket(source)["failure_events"])
        failure_event_ids = cast(set[str], self._breaker_bucket(source)["failure_event_ids"])
        if event_id in failure_event_ids:
            failure_event_ids.discard(event_id)
            self._breaker_bucket(source)["failure_events"] = deque(
                [(ts, eid) for ts, eid in failure_events if eid != event_id]
            )

    def _record_timeout(self, event_id: str, *, source: JobSource = "live", context: Optional[dict] = None) -> None:
        bucket = self._timeout_bucket(source)
        bucket["count"] = int(bucket.get("count") or 0) + 1
        details = {
            "event_id": event_id,
            "observed_at": datetime.now(timezone.utc).isoformat(),
        }
        if context:
            details.update(dict(context))
        bucket["last"] = details

    def _is_circuit_open(self, source: BreakerSource = "live") -> bool:
        open_until = cast(float | None, self._breaker_bucket(source)["open_until"])
        if not open_until:
            return False
        now = time.time()
        if now >= open_until:
            bucket = self._breaker_bucket(source)
            cast(deque[tuple[float, str]], bucket["failure_events"]).clear()
            cast(set[str], bucket["failure_event_ids"]).clear()
            bucket["open_until"] = None
            return False
        return True

    def get_circuit_status(self, source: BreakerSource = "live") -> dict:
        open_status = self._is_circuit_open(source)
        until = None
        open_until = cast(float | None, self._breaker_bucket(source)["open_until"])
        if open_status and open_until:
            # Always emit UTC so diagnostics tools and the frontend display a
            # consistent timezone regardless of where the container is running.
            until = datetime.fromtimestamp(open_until, tz=timezone.utc).isoformat()
        failure_events = cast(deque[tuple[float, str]], self._breaker_bucket(source)["failure_events"])
        return {
            "open": open_status,
            "open_until": until,
            "failure_count": len(failure_events),
            "source": source,
        }

    def reset_circuit(self) -> None:
        """Reset only the circuit breaker state.

        Unlike ``reset_state()``, this does not drain the pending queue or
        cancel active tasks.  It is the right tool for manually recovering
        from a false-positive open circuit (e.g. one caused by a transient
        Frigate outage) without discarding queued work.
        """
        self._reset_all_breakers()
        log.info("Video classification circuit breaker reset manually")

    def get_status(self) -> dict:
        """Get current queue status."""
        self._cleanup_completed_tasks()
        circuit = self.get_circuit_status("live")
        manual_circuit = self.get_circuit_status("manual")
        maintenance_circuit = self.get_circuit_status("maintenance")
        live_timeout = self._timeout_bucket("live")
        manual_timeout = self._timeout_bucket("manual")
        maintenance_timeout = self._timeout_bucket("maintenance")
        pending = self._pending_queue.qsize()
        configured_max = resolve_video_concurrency(
            configured_background=settings.classification.background_worker_count
        )
        throttle_state = self._get_mqtt_throttle_state(configured_max)
        maintenance_summary = self._maintenance_status_summary(throttle_state)
        self._emit_maintenance_status_diagnostic(maintenance_summary)
        active = len(self._active_tasks)
        status = self._queue_status(
            pending=pending,
            active=active,
            circuit_open=bool(circuit["open"] or manual_circuit["open"] or maintenance_circuit["open"]),
        )
        return {
            "status": status,
            "pending": pending,
            "active": active,
            "circuit_open": circuit["open"],
            "open_until": circuit["open_until"],
            "failure_count": circuit["failure_count"],
            "manual_circuit_open": manual_circuit["open"],
            "manual_open_until": manual_circuit["open_until"],
            "manual_failure_count": manual_circuit["failure_count"],
            "maintenance_circuit_open": maintenance_circuit["open"],
            "maintenance_open_until": maintenance_circuit["open_until"],
            "maintenance_failure_count": maintenance_circuit["failure_count"],
            "live_timeout_count": int(live_timeout["count"]),
            "manual_timeout_count": int(manual_timeout["count"]),
            "maintenance_timeout_count": int(maintenance_timeout["count"]),
            "last_live_timeout": live_timeout["last"],
            "last_manual_timeout": manual_timeout["last"],
            "last_maintenance_timeout": maintenance_timeout["last"],
            **self._media_misses.status(include_live=bool(settings.classification.auto_video_classification)),
            "pending_capacity": MAX_PENDING_QUEUE,
            "pending_available": max(0, MAX_PENDING_QUEUE - pending),
            # `pending` is the memory queue. These are the jobs waiting in the database behind it,
            # as the backlog watchdog last counted them.
            "durable_backlog": int(cast(int, self._durable_backlog["total"])),
            "durable_backlog_by_origin": dict(cast(dict[str, int], self._durable_backlog["by_origin"])),
            "durable_backlog_counted_at": self._durable_backlog["counted_at"],
            "restore_page_size": DURABLE_RESTORE_PAGE_SIZE,
            "automatic_backlog_max_age_hours": AUTOMATIC_BACKLOG_MAX_AGE.total_seconds() / 3600,
            "settled_jobs_by_reason": dict(self._settled_jobs_by_reason),
            "max_concurrent_configured": configured_max,
            "max_concurrent_effective": throttle_state["effective_max_concurrent"],
            "mqtt_pressure_level": throttle_state["mqtt_pressure_level"],
            "throttled_for_mqtt_pressure": throttle_state["throttled_for_mqtt_pressure"],
            "throttled_for_live_pressure": throttle_state["throttled_for_live_pressure"],
            "maintenance_starvation_relief_active": throttle_state["maintenance_starvation_relief_active"],
            "live_pressure_active": throttle_state["live_pressure_active"],
            "live_in_flight": throttle_state["live_in_flight"],
            "live_queued": throttle_state["live_queued"],
            "mqtt_in_flight": throttle_state["mqtt_in_flight"],
            "mqtt_in_flight_capacity": throttle_state["mqtt_capacity"],
            **maintenance_summary,
            **self._queue_metrics(),
        }

    def get_jobs_snapshot(self) -> list[dict[str, object]]:
        """Return current per-event work for the owner Jobs view."""
        jobs: list[dict[str, object]] = []
        waiting = {
            event_id: metadata
            for event_id, metadata in self._retry_metadata.items()
            if any(
                task is not None and not task.done()
                for task in (self._precheck_retry_tasks.get(event_id), self._worker_failure_retry_tasks.get(event_id))
            )
        }
        for event_id, metadata in {**waiting, **self._pending_metadata}.items():
            if event_id in self._active_metadata:
                continue
            source = self._reported_job_source(metadata)
            queued_at = metadata.get("queued_at_epoch")
            updated_at = metadata.get("updated_at_epoch")
            kind = "reclassify" if source == "manual" else "auto_video" if source == "live" else "video_analysis"
            jobs.append(
                {
                    "id": video_job_id(event_id, source),
                    "event_id": event_id,
                    "kind": kind,
                    "source": source,
                    "status": "queued",
                    "phase": str(metadata.get("phase") or "waiting"),
                    "current": max(0, int(metadata.get("current") or 0)),
                    "total": max(0, int(metadata.get("total") or 0)),
                    "unit": "frames",
                    "route": f"/events?detection={event_id}",
                    "created_at": (
                        datetime.fromtimestamp(float(queued_at), tz=timezone.utc).isoformat()
                        if isinstance(queued_at, (int, float))
                        else None
                    ),
                    "updated_at": (
                        datetime.fromtimestamp(float(updated_at), tz=timezone.utc).isoformat()
                        if isinstance(updated_at, (int, float))
                        else None
                    ),
                    "error": None,
                }
            )
        for event_id, metadata in self._active_metadata.items():
            source = self._reported_job_source(metadata)
            started_at = metadata.get("queued_at_epoch") or metadata.get("started_at_epoch")
            updated_at = metadata.get("updated_at_epoch")
            kind = "reclassify" if source == "manual" else "auto_video" if source == "live" else "video_analysis"
            started_iso = (
                datetime.fromtimestamp(float(started_at), tz=timezone.utc).isoformat()
                if isinstance(started_at, (int, float))
                else None
            )
            jobs.append(
                {
                    "id": video_job_id(event_id, source),
                    "event_id": event_id,
                    "kind": kind,
                    "source": source,
                    "status": "running",
                    "phase": str(metadata.get("phase") or "analyzing"),
                    "current": max(0, int(metadata.get("current") or 0)),
                    "total": max(0, int(metadata.get("total") or 0)),
                    "unit": "frames",
                    "route": f"/events?detection={event_id}",
                    "created_at": started_iso,
                    "updated_at": (
                        datetime.fromtimestamp(float(updated_at), tz=timezone.utc).isoformat()
                        if isinstance(updated_at, (int, float))
                        else started_iso
                    ),
                    "error": None,
                }
            )
        return jobs

    @staticmethod
    def _queue_status(*, pending: int, active: int, circuit_open: bool) -> str:
        if circuit_open:
            return "open"
        if active > 0:
            return "processing"
        if pending > 0:
            return "queued"
        return "idle"

    async def queue_classification(
        self,
        frigate_event: str,
        camera: str,
        *,
        skip_delay: bool = True,
        fallback_to_snapshot: bool = False,
        source: JobSource = "maintenance",
        precheck_retry_attempt: int = 0,
        origin: VideoJobOrigin | None = None,
        captured_at_epoch: float | None = None,
        requested_for: "OwnerRequestIdentity | None" = None,
    ) -> Literal["queued", "duplicate", "deferred", "full", "blocked"]:
        """
        Queue a video classification task.
        Use this for bulk operations or retries.

        `origin` records who started the job so a restart can tell automatic, manual and batch
        work apart. A retry keeps the origin of its current owner, including any manual request
        that joined while it was waiting.
        """
        async with self._queue_lock:
            self._cleanup_completed_tasks()
            if requested_for is not None:
                # Kept by age, not by who holds the job: a full queue leaves jobs to the database.
                self._manual_request_identities.pop(frigate_event, None)
                self._manual_request_identities[frigate_event] = requested_for
                while len(self._manual_request_identities) > MAX_REMEMBERED_REQUESTS:
                    self._manual_request_identities.pop(next(iter(self._manual_request_identities)))
            retry_tasks = (
                self._precheck_retry_tasks.get(frigate_event),
                self._worker_failure_retry_tasks.get(frigate_event),
            )
            current_task = asyncio.current_task()
            retrying = current_task is not None and current_task in retry_tasks
            owned_elsewhere = (
                frigate_event in self._active_tasks
                or frigate_event in self._pending_ids
                or any(task is not None and task is not current_task for task in retry_tasks)
            )
            if owned_elsewhere:
                if source != "manual":
                    return "duplicate"
                # Persist the promotion with dispatch and backlog cleanup locked out.
                # A worker or retry can still finish while the write is in progress.
                await self._record_job_origin(frigate_event, "manual")
                if frigate_event in self._owned_event_ids():
                    self._manual_requested_ids.add(frigate_event)
                    self._job_metadata(frigate_event).update(
                        manual_requested=True,
                        origin="manual",
                        updated_at_epoch=time.time(),
                    )
                    self._note_queue_transition()
                    return "duplicate"
            if retrying:
                origin = self._job_origin(frigate_event)
                captured_at_epoch = self._job_captured_at_epoch(frigate_event)
            return await self._admit_video_job(
                frigate_event,
                camera,
                skip_delay,
                fallback_to_snapshot,
                source,
                precheck_retry_attempt,
                origin or _ORIGIN_FOR_SOURCE[source],
                captured_at_epoch,
                retrying,
            )

    async def _admit_video_job(
        self,
        frigate_event: str,
        camera: str,
        skip_delay: bool,
        fallback_to_snapshot: bool,
        source: JobSource,
        precheck_retry_attempt: int,
        origin: VideoJobOrigin,
        captured_at_epoch: float | None,
        retrying: bool,
    ) -> Literal["queued", "deferred", "full", "blocked"]:
        recovered = retrying and bool(self._job_metadata(frigate_event).get("recovered"))
        dispatch_source = "manual" if origin == "manual" else source
        breaker_source = "recovery" if dispatch_source == "live" and recovered else dispatch_source
        automatic_disabled = origin == "auto" and not settings.classification.auto_video_classification
        if not automatic_disabled and self._is_circuit_open(breaker_source):
            if source == "live" and not skip_delay and not retrying:
                await self._fail_fresh_capture_at_open_circuit(frigate_event)
            return "blocked"
        if dispatch_source == "manual" and self._pending_queue.full():
            if not await self._release_job_for_admission():
                return "full"
        status_persisted = False
        try:
            status_persisted = bool(
                await self._update_status(frigate_event, "pending", error=None, broadcast=False, origin=origin)
            )
            if not status_persisted:
                log.warning(
                    "Unable to persist queued video status because the detection does not exist",
                    event_id=frigate_event,
                )
        except Exception as exc:
            log.warning("Unable to persist queued video status", event_id=frigate_event, error=str(exc))
        job: QueuedVideoJob = (frigate_event, camera, bool(skip_delay), bool(fallback_to_snapshot), source)
        if source == "live" and self._pending_queue.full():
            await self._release_job_for_admission()
        if retrying and self._pending_queue.full():
            # Restoring this retry as fresh work would reset its attempt budget.
            return "full"
        try:
            self._pending_queue.put_nowait(job)
        except asyncio.QueueFull:
            log.warning(
                (
                    "Video classification memory queue full; durable pending job will be reclaimed"
                    if status_persisted
                    else "Video classification queue full and durable pending state was unavailable"
                ),
                event_id=frigate_event,
                queue_size=self._pending_queue.qsize(),
                max_pending=MAX_PENDING_QUEUE,
            )
            return "deferred" if status_persisted else "full"
        self._pending_ids.add(frigate_event)
        if origin == "manual":
            self._manual_requested_ids.add(frigate_event)
        self._pending_metadata[frigate_event] = {
            "source": source,
            "origin": origin,
            "durable": status_persisted,
            "recovered": recovered,
            "retrying": retrying,
            "captured_at_epoch": captured_at_epoch,
            "queued_at": time.monotonic(),
            "queued_at_epoch": time.time(),
            "updated_at_epoch": time.time(),
            "phase": "waiting",
            "current": 0,
            "total": int(settings.classification.video_classification_frames or 0),
            "manual_requested": source == "manual" or frigate_event in self._manual_requested_ids,
            "precheck_retry_attempt": precheck_retry_attempt,
        }
        self._note_queue_transition()
        log.debug("Queued video classification", event_id=frigate_event, queue_size=self._pending_queue.qsize())
        return "queued"

    async def record_batch_precheck_failure(self, detection: Detection, reason: str, *, origin: VideoJobOrigin) -> bool:
        """Keep a batch's media precheck from replacing a newer job or result."""
        event_id = detection.frigate_event
        async with self._queue_lock:
            if event_id in self._owned_event_ids():
                return False
            async with get_db() as db:
                updated = await DetectionRepository(db).update_video_status(
                    event_id,
                    "failed",
                    error=reason,
                    origin=origin,
                    expected=(detection.video_classification_status, detection.video_classification_timestamp),
                )
            if updated:
                await video_classification_waiter.publish(event_id, "failed", error=reason)
            return updated

    async def _record_job_origin(self, frigate_event: str, origin: VideoJobOrigin) -> None:
        try:
            async with get_db() as db:
                await DetectionRepository(db).set_video_classification_origin(frigate_event, origin)
        except Exception as exc:
            log.warning("Unable to record who started the video job", event_id=frigate_event, error=str(exc))

    def _job_is_automatic(self, event_id: str) -> bool:
        return self._job_origin(event_id) == "auto"

    def _job_metadata(self, event_id: str) -> dict[str, object]:
        return (
            self._pending_metadata.get(event_id)
            or self._active_metadata.get(event_id)
            or self._retry_metadata.get(event_id)
            or {}
        )

    def _job_origin(self, event_id: str) -> VideoJobOrigin:
        if event_id in self._manual_requested_ids:
            return "manual"
        metadata = self._job_metadata(event_id)
        origin = metadata.get("origin")
        if origin in _SOURCE_FOR_ORIGIN:
            return cast("VideoJobOrigin", origin)
        source = metadata.get("source")
        return _ORIGIN_FOR_SOURCE.get(cast(JobSource, source), "batch")

    def _job_captured_at_epoch(self, event_id: str) -> float | None:
        metadata = self._job_metadata(event_id)
        captured = metadata.get("captured_at_epoch")
        return float(captured) if isinstance(captured, (int, float)) and math.isfinite(captured) else None

    def _automatic_job_settle_reason(self, event_id: str) -> str | None:
        """Why a queued automatic job must not run now, or None when it may."""
        if not self._job_is_automatic(event_id):
            return None
        if not settings.classification.auto_video_classification:
            return AUTO_VIDEO_OFF
        captured = self._job_captured_at_epoch(event_id)
        if captured is not None and time.time() - captured > AUTOMATIC_BACKLOG_MAX_AGE.total_seconds():
            return AUTO_VIDEO_BACKLOG_EXPIRED
        return None

    def _release_from_memory(self, jobs: list[QueuedVideoJob]) -> None:
        for event_id, *_rest in jobs:
            self._pending_ids.discard(event_id)
            self._pending_metadata.pop(event_id, None)
        if jobs:
            self._note_queue_transition()

    async def _release_job_for_admission(self, *, allow_batch: bool = True) -> bool:
        """Free a slot using a recoverable job with no process-local retry budget."""

        def rank(job: QueuedVideoJob, index: int) -> tuple[int, float, int] | None:
            event_id = job[0]
            metadata = self._job_metadata(event_id)
            if not metadata.get("durable") or metadata.get("retrying"):
                return None
            origin = self._job_origin(event_id)
            if origin == "auto":
                captured = self._job_captured_at_epoch(event_id) or float(metadata.get("queued_at_epoch") or 0)
                return (0, captured, index)
            if origin == "batch" and allow_batch:
                return (1, -index, index)
            return None

        try:
            released = self._pending_queue.take_ready(rank)
        except asyncio.QueueEmpty:
            return False
        self._pending_queue.task_done()
        self._release_from_memory([released])
        event_id = released[0]
        # The durable job may run later. A current notification can use its photograph now.
        await video_classification_waiter.publish(event_id, "skipped", error="video_deferred_to_backlog")
        log.info("Released queued video job to the durable backlog", event_id=event_id)
        return True

    def _owned_event_ids(self) -> set[str]:
        """Captures something in this process holds: the memory queue, a worker or a sleeping retry."""
        return (
            set(self._pending_ids)
            | set(self._active_tasks)
            | set(self._precheck_retry_tasks)
            | set(self._worker_failure_retry_tasks)
        )

    async def _restore_unfinished_jobs(self) -> int:
        async with self._queue_lock:
            return await self._restore_video_page()

    async def _restore_video_page(self) -> int:
        """Top the memory queue up to one page from the durable backlog, the most urgent work first.

        Reserve room for owner work during continuous automatic arrivals. The dispatcher
        decides which job runs first once they are in memory.
        """
        room = DURABLE_RESTORE_PAGE_SIZE - self._pending_queue.qsize()
        batch_only = room <= 0
        owned = self._owned_event_ids()
        if batch_only and any(self._job_origin(event_id) == "batch" for event_id in owned):
            return 0
        if batch_only:
            room = 1
        try:
            async with get_db() as db:
                candidates = await DetectionRepository(db).get_video_classification_recovery_candidates(
                    limit=room + len(owned),
                    include_automatic=bool(settings.classification.auto_video_classification),
                    automatic_captured_after=utc_naive_now() - AUTOMATIC_BACKLOG_MAX_AGE,
                    batch_only=batch_only,
                )
        except Exception as exc:
            log.warning("Unable to recover unfinished video classifications", error=str(exc))
            return 0

        # Taken after the read and used before the next await, so nothing can claim a row in between.
        owned.update(self._owned_event_ids())
        page: list[dict[str, object]] = []
        for candidate in candidates:
            event_id = str(candidate.get("event_id") or "").strip()
            camera = str(candidate.get("camera") or "").strip()
            # A pending database row may already have a delayed retry owner. Taking
            # it here resets its retry budget and can keep missing clips cycling forever.
            if not event_id or not camera or event_id in owned:
                continue
            page.append(candidate)
            if len(page) >= room:
                break
        if batch_only and (not page or not await self._release_job_for_admission(allow_batch=False)):
            return 0
        # Automatic work runs newest first, so the oldest of the page goes in first.
        automatic = [candidate for candidate in page if candidate.get("origin", "auto") == "auto"]
        owner_work = [candidate for candidate in page if candidate.get("origin", "auto") != "auto"]

        restored = 0
        for candidate in [*owner_work, *reversed(automatic)]:
            event_id = str(candidate["event_id"]).strip()
            camera = str(candidate["camera"]).strip()
            origin = cast("VideoJobOrigin", candidate.get("origin") or "auto")
            source = _SOURCE_FOR_ORIGIN.get(origin, "maintenance")
            captured_at = candidate.get("captured_at")
            try:
                self._pending_queue.put_nowait((event_id, camera, True, True, source))
            except asyncio.QueueFull:
                break
            self._pending_ids.add(event_id)
            if source == "manual":
                self._manual_requested_ids.add(event_id)
            self._pending_metadata[event_id] = {
                "source": source,
                "origin": origin,
                "captured_at_epoch": (
                    utc_naive_datetime(captured_at).replace(tzinfo=timezone.utc).timestamp()
                    if isinstance(captured_at, datetime)
                    else None
                ),
                "queued_at": time.monotonic(),
                "queued_at_epoch": time.time(),
                "updated_at_epoch": time.time(),
                "phase": "waiting",
                "current": 0,
                "total": int(settings.classification.video_classification_frames or 0),
                "manual_requested": source == "manual",
                "recovered": True,
                "durable": True,
            }
            restored += 1
        if restored:
            self._note_queue_transition()
        return restored

    async def _maintain_durable_backlog(self) -> None:
        """One watchdog pass over the durable backlog; it runs whether or not the queue is busy.

        Settles automatic work that must not run, and unfinished rows nothing can reclaim, then
        reclaims one page and counts what still waits in the database. Rows the memory queue, a
        worker or a sleeping retry holds are never touched.
        """
        async with self._queue_lock:
            await self._settle_automatic_backlog()
            await self._settle_orphaned_jobs()
            await self._restore_video_page()
            await self._count_durable_backlog()

    async def _settle_automatic_backlog(self) -> None:
        settled: dict[str, int] = {}
        if not settings.classification.auto_video_classification:
            reasons: list[tuple[str, datetime | None]] = [(AUTO_VIDEO_OFF, None)]
        else:
            reasons = [(AUTO_VIDEO_BACKLOG_EXPIRED, utc_naive_now() - AUTOMATIC_BACKLOG_MAX_AGE)]
        for reason, captured_before in reasons:
            in_memory = self._pending_queue.remove_where(
                lambda job, reason=reason: self._automatic_job_settle_reason(job[0]) == reason,
                limit=BACKLOG_SETTLE_BATCH,
            )
            removed = {job[0] for job in in_memory}
            for event_id in removed:
                if not self._job_metadata(event_id).get("durable"):
                    await video_classification_waiter.publish(event_id, "skipped", error=reason)
            self._release_from_memory(in_memory)
            owned = self._owned_event_ids()
            async with get_db() as db:
                waiting = await DetectionRepository(db).get_unfinished_automatic_video_jobs(
                    captured_before=captured_before,
                    limit=BACKLOG_SETTLE_BATCH + len(owned),
                )
            remaining = BACKLOG_SETTLE_BATCH - len(in_memory)
            unowned = [event_id for event_id in waiting if event_id not in owned and event_id not in removed][
                :remaining
            ]
            count = await self._settle_automatic_jobs(
                [*(job[0] for job in in_memory), *unowned], reason, diagnostic=False
            )
            if count:
                settled[reason] = count
        if settled:
            self._record_backlog_settled(settled)

    async def _settle_automatic_jobs(self, event_ids: list[str], reason: str, *, diagnostic: bool = True) -> int:
        """Return automatic jobs to "not analysed" with the reason kept on the capture."""
        if not event_ids:
            return 0
        async with get_db() as db:
            settled = await DetectionRepository(db).settle_automatic_video_jobs(event_ids, reason)
        for event_id in settled:
            # A notification waiting on this capture's video result goes out on its photograph now.
            await video_classification_waiter.publish(event_id, "skipped", error=reason)
        self._settled_jobs_by_reason[reason] = self._settled_jobs_by_reason.get(reason, 0) + len(settled)
        if settled:
            log.info("Settled automatic video jobs as not analysed", reason=reason, count=len(settled))
            if diagnostic:
                self._record_backlog_settled({reason: len(settled)})
        return len(settled)

    async def _settle_orphaned_jobs(self) -> None:
        """Fail unfinished rows of hidden or camera-less captures, which restore can never reclaim."""
        owned = self._owned_event_ids()
        max_age = settings.classification.video_classification_stale_minutes
        async with get_db() as db:
            repo = DetectionRepository(db)
            orphaned = await repo.get_orphaned_video_jobs(
                max_age_minutes=max_age, limit=BACKLOG_SETTLE_BATCH + len(owned)
            )
            unowned = [event_id for event_id in orphaned if event_id not in owned][:BACKLOG_SETTLE_BATCH]
            failed = await repo.fail_stale_video_jobs(unowned, max_age_minutes=max_age) if unowned else []
        for event_id in failed:
            await video_classification_waiter.publish(event_id, "failed", error=STALE_TIMEOUT)
        if failed:
            self._settled_jobs_by_reason[STALE_TIMEOUT] += len(failed)
            log.warning("Reset stale video classifications", count=len(failed), max_age_minutes=max_age)

    def _record_backlog_settled(self, counts: dict[str, int]) -> None:
        expired = counts.get(AUTO_VIDEO_BACKLOG_EXPIRED, 0)
        error_diagnostics_history.record(
            source="video_classifier",
            component="auto_video_classifier",
            reason_code="video_backlog_settled",
            message=(
                "Automatic video jobs were settled as not analysed: "
                + ", ".join(f"{count} {reason}" for reason, count in sorted(counts.items()))
            ),
            # Turning automatic analysis off is the owner's choice; a backlog that outlived the
            # age limit means video analysis could not keep up.
            severity="warning" if expired else "info",
            correlation_key="video:backlog-settled",
            worker_pool="video",
            context={
                **counts,
                "automatic_backlog_max_age_hours": AUTOMATIC_BACKLOG_MAX_AGE.total_seconds() / 3600,
            },
        )

    async def _count_durable_backlog(self) -> None:
        try:
            async with get_db() as db:
                by_origin = await DetectionRepository(db).count_video_backlog_by_origin(owned=self._owned_event_ids())
        except Exception as exc:
            log.warning("Unable to count the durable video backlog", error=str(exc))
            return
        self._durable_backlog = {
            "total": sum(by_origin.values()),
            "by_origin": by_origin,
            "counted_at": datetime.now(timezone.utc).isoformat(),
        }

    def _cleanup_task(self, frigate_event: str, task: asyncio.Task):
        """Safely cleanup a completed task from the active tasks dict."""
        if self._active_tasks.get(frigate_event) is not task:
            return
        try:
            self._active_tasks.pop(frigate_event, None)
            metadata = self._active_metadata.pop(frigate_event, None)
            if metadata is not None:
                self._queue_transition_counts["finishes"] += 1
            self._manual_requested_ids.discard(frigate_event)
            self._note_queue_transition()
            maintenance_holder_id = None
            if isinstance(metadata, dict) and str(metadata.get("source") or "") == "maintenance":
                self._maintenance_last_progress_at = time.monotonic()
                maintenance_holder_id = str(metadata.get("maintenance_holder_id") or "").strip() or None
            if maintenance_holder_id:
                asyncio.get_running_loop().create_task(maintenance_coordinator.release(maintenance_holder_id))
            if task.cancelled():
                log.debug("Video classification task was cancelled", event_id=frigate_event)
            elif task.exception():
                log.error(
                    "Video classification task failed with exception",
                    event_id=frigate_event,
                    error=str(task.exception()),
                )
        except Exception as e:
            log.error("Error during task cleanup", event_id=frigate_event, error=str(e))

    def _oldest_pending_age_seconds(self, *, source: JobSource | None = None) -> float | None:
        now = time.monotonic()
        ages: list[float] = []
        for metadata in self._pending_metadata.values():
            if source is not None and str(metadata.get("source") or "") != source:
                continue
            queued_at = metadata.get("queued_at")
            if isinstance(queued_at, (int, float)):
                ages.append(max(0.0, now - float(queued_at)))
        if not ages:
            return None
        return round(max(ages), 3)

    def _count_active_jobs(self, *, source: JobSource | None = None) -> int:
        count = 0
        for metadata in self._active_metadata.values():
            if source is not None and str(metadata.get("source") or "") != source:
                continue
            count += 1
        return count

    def _note_job_progress(
        self,
        event_id: str,
        *,
        current: int | None = None,
        total: int | None = None,
        phase: str | None = None,
    ) -> None:
        """Update the canonical owner snapshot without blocking inference."""
        metadata = self._active_metadata.get(event_id)
        if not isinstance(metadata, dict):
            return
        if current is not None:
            metadata["current"] = max(0, int(current))
        if total is not None:
            metadata["total"] = max(0, int(total))
        if phase:
            metadata["phase"] = str(phase)
        metadata["updated_at_epoch"] = time.time()
        if str(metadata.get("source") or "") == "maintenance":
            self._maintenance_last_progress_at = time.monotonic()

    def _maintenance_status_summary(self, throttle_state: dict | None = None) -> dict[str, object]:
        throttle = throttle_state or self._get_mqtt_throttle_state(
            resolve_video_concurrency(configured_background=settings.classification.background_worker_count)
        )
        coordinator_status = maintenance_coordinator.get_status_nowait()
        active_by_kind = coordinator_status.get("active_by_kind") or {}
        pending_maintenance = sum(
            1 for metadata in self._pending_metadata.values() if str(metadata.get("source") or "") == "maintenance"
        )
        active_video_maintenance = self._count_active_jobs(source="maintenance")
        active_external_maintenance = max(
            0,
            int(coordinator_status.get("active_total") or 0) - active_video_maintenance,
        )
        active_maintenance = active_video_maintenance + active_external_maintenance
        oldest_pending_age = throttle.get("oldest_maintenance_pending_age_seconds")
        maintenance_circuit_open = bool(self.get_circuit_status("maintenance")["open"])
        now = time.monotonic()
        seconds_since_progress = (
            round(max(0.0, now - float(self._maintenance_last_progress_at)), 3)
            if isinstance(self._maintenance_last_progress_at, (int, float))
            else None
        )

        state = "idle"
        message = ""
        if maintenance_circuit_open:
            state = "recovering"
            message = "Maintenance video circuit is recovering after repeated failures"
        elif pending_maintenance <= 0 and active_maintenance <= 0:
            state = "idle"
            message = ""
        elif pending_maintenance > 0 and bool(throttle.get("throttled_for_live_pressure")):
            starvation_relief = bool(throttle.get("maintenance_starvation_relief_active"))
            if starvation_relief and active_maintenance > 0:
                state = "running"
                message = "Maintenance work is running at reduced capacity while live detections are active"
            elif starvation_relief:
                state = "queued"
                message = "Maintenance work is queued and will process one at a time while live detections are active"
            elif isinstance(oldest_pending_age, (int, float)) and oldest_pending_age >= MAINTENANCE_STALLED_AGE_SECONDS:
                state = "stalled"
                message = "Maintenance work is stalled while waiting for maintenance classifier capacity"
            elif (
                isinstance(oldest_pending_age, (int, float))
                and oldest_pending_age >= MAINTENANCE_DEPRIORITIZED_AGE_SECONDS
            ):
                state = "deprioritized"
                message = "Maintenance work is deprioritized while live detections keep classifier capacity"
            else:
                state = "queued"
                message = "Maintenance work is queued behind live detections"
        elif pending_maintenance > 0:
            state = "queued"
            message = "Maintenance work is queued"
        elif active_maintenance > 0:
            state = "running"
            message = "Maintenance work is running"

        return {
            "pending_maintenance": pending_maintenance,
            "active_maintenance": active_maintenance,
            "active_video_maintenance": active_video_maintenance,
            "active_external_maintenance": active_external_maintenance,
            "maintenance_capacity": int(coordinator_status.get("capacity") or 1),
            "maintenance_available": int(coordinator_status.get("available") or 0),
            "active_maintenance_by_kind": dict(active_by_kind) if isinstance(active_by_kind, dict) else {},
            "oldest_maintenance_pending_age_seconds": oldest_pending_age,
            "maintenance_seconds_since_progress": seconds_since_progress,
            "maintenance_state": state,
            "maintenance_status_message": message,
            "maintenance_circuit_open": maintenance_circuit_open,
        }

    def get_maintenance_guardrail_status(self) -> dict[str, object]:
        throttle_state = self._get_mqtt_throttle_state(
            resolve_video_concurrency(configured_background=settings.classification.background_worker_count)
        )
        summary = self._maintenance_status_summary(throttle_state)
        oldest_pending_age = summary.get("oldest_maintenance_pending_age_seconds")
        pending_maintenance = int(summary.get("pending_maintenance") or 0)
        state = str(summary.get("maintenance_state") or "idle")
        reject_new_work = bool(
            summary.get("maintenance_circuit_open")
            or state == "stalled"
            or pending_maintenance >= MAINTENANCE_REJECT_NEW_WORK_PENDING_THRESHOLD
            or (
                isinstance(oldest_pending_age, (int, float))
                and oldest_pending_age >= MAINTENANCE_REJECT_NEW_WORK_AGE_SECONDS
            )
        )
        coalesce_analyze_unknowns = bool(
            int(summary.get("pending_maintenance") or 0) > 0 or int(summary.get("active_maintenance") or 0) > 0
        )
        return {
            **summary,
            "reject_new_work": reject_new_work,
            "coalesce_analyze_unknowns": coalesce_analyze_unknowns,
        }

    def _emit_maintenance_status_diagnostic(self, summary: dict[str, object]) -> None:
        state = str(summary.get("maintenance_state") or "idle")
        if state not in {"deprioritized", "stalled", "recovering"}:
            self._last_reported_maintenance_state = None
            self._last_reported_maintenance_state_at = None
            return
        now = time.monotonic()
        if (
            self._last_reported_maintenance_state == state
            and isinstance(self._last_reported_maintenance_state_at, (int, float))
            and (now - float(self._last_reported_maintenance_state_at)) < MAINTENANCE_STATUS_DIAGNOSTIC_COOLDOWN_SECONDS
        ):
            return

        self._last_reported_maintenance_state = state
        self._last_reported_maintenance_state_at = now
        severity = "warning" if state == "deprioritized" else "error"
        reason_code = f"maintenance_{state}"
        error_diagnostics_history.record(
            source="video_classifier",
            component="auto_video_classifier",
            reason_code=reason_code,
            message=str(summary.get("maintenance_status_message") or "Maintenance work is not making healthy progress"),
            severity=severity,
            correlation_key="maintenance:queue-state",
            worker_pool="video",
            context={
                "pending_maintenance": int(summary.get("pending_maintenance") or 0),
                "active_maintenance": int(summary.get("active_maintenance") or 0),
                "oldest_maintenance_pending_age_seconds": summary.get("oldest_maintenance_pending_age_seconds"),
                "maintenance_seconds_since_progress": summary.get("maintenance_seconds_since_progress"),
            },
        )

    async def trigger_classification(
        self, frigate_event: str, camera: str, *, captured_at_epoch: float | None = None
    ) -> None:
        """
        Trigger automatic video classification for an event.
        Queue through the same bounded scheduler used by batch analysis.
        """
        if not settings.classification.auto_video_classification:
            return

        result = await self.queue_classification(
            frigate_event,
            camera,
            skip_delay=False,
            source="live",
            origin="auto",
            captured_at_epoch=captured_at_epoch if captured_at_epoch is not None else time.time(),
        )
        if result == "duplicate":
            log.debug("Video classification already queued/active; skipping duplicate", event_id=frigate_event)
        elif result == "deferred":
            log.warning(
                "Video classification deferred to durable recovery backlog",
                event_id=frigate_event,
                queue_size=self._pending_queue.qsize(),
                max_pending=MAX_PENDING_QUEUE,
            )
        elif result == "full":
            self._record_diagnostic(
                frigate_event,
                reason_code="video_queue_full",
                message="Video classification queue and durable recovery path were unavailable",
                severity="warning",
                context={"queue_size": self._pending_queue.qsize(), "max_pending": MAX_PENDING_QUEUE},
            )

    async def _fail_fresh_capture_at_open_circuit(self, frigate_event: str) -> None:
        log.warning("Circuit breaker open, skipping auto video classification", event_id=frigate_event)
        self._record_diagnostic(
            frigate_event,
            reason_code="video_circuit_open",
            message="Video classification skipped because the circuit breaker is open",
            severity="warning",
        )
        await self._update_status(frigate_event, "failed", error="circuit_open", broadcast=True)

    def _cleanup_completed_tasks(self):
        """Remove all completed/failed tasks from the active tasks dict."""
        completed = [(event_id, task) for event_id, task in self._active_tasks.items() if task.done()]
        for event_id, task in completed:
            self._cleanup_task(event_id, task)
        if completed:
            log.debug("Cleaned up completed tasks", count=len(completed))

    def _build_classification_input_context(
        self,
        *,
        event_id: str,
        event_data: dict | None,
        is_cropped: bool,
        clip_variant: Literal["event", "recording"] = "event",
        clip_start_timestamp: float | None = None,
    ) -> dict[str, object]:
        context: dict[str, object] = {
            "is_cropped": bool(is_cropped),
            "event_id": str(event_id),
            "clip_variant": str(clip_variant or "event"),
            "include_video_diagnostics": True,
        }
        payload = dict((event_data or {}).get("data") or {})
        frigate_box = payload.get("box")
        frigate_region = payload.get("region")
        if isinstance(frigate_box, (list, tuple)) and len(frigate_box) == 4:
            context["frigate_box"] = list(frigate_box)
        if isinstance(frigate_region, (list, tuple)) and len(frigate_region) == 4:
            context["frigate_region"] = list(frigate_region)
        # data.box is the box at snapshot_frame_time: the bird the event's photograph shows.
        snapshot_time = payload.get("snapshot_frame_time")
        if (
            not isinstance(snapshot_time, bool)
            and isinstance(snapshot_time, (int, float))
            and math.isfinite(snapshot_time)
            and snapshot_time > 0
        ):
            context["frigate_snapshot_frame_time"] = float(snapshot_time)
        raw_path_data = payload.get("path_data")
        if isinstance(raw_path_data, list):
            path_data = compact_frigate_path_data(raw_path_data, limit=100)
            if path_data:
                context["frigate_path_data"] = path_data
        if clip_start_timestamp is not None:
            try:
                normalized_clip_start = float(clip_start_timestamp)
            except (TypeError, ValueError):
                normalized_clip_start = -1.0
            if math.isfinite(normalized_clip_start) and normalized_clip_start >= 0:
                context["clip_start_timestamp"] = normalized_clip_start
        return context

    async def _process_event(
        self,
        frigate_event: str,
        camera: str,
        skip_delay: bool = False,
        fallback_to_snapshot: bool = False,
        source: JobSource = "live",
        precheck_retry_attempt: int = 0,
    ):
        """Main workflow for processing a video clip.

        ``precheck_retry_attempt`` is incremented when the precheck has already
        aborted once due to Frigate ``event_not_found`` with no cached clip
        available. We schedule one delayed retry so the recording-clip auto-fetch
        has time to populate the cache before we permanently fail the job.
        """
        log.info(
            "Starting auto video classification",
            event_id=frigate_event,
            camera=camera,
            skip_delay=skip_delay,
            source=source,
        )
        tmp_path: str | None = None  # pre-declared so CancelledError handler is always safe
        # Frigate's answer when it had no event or clip for this run, and whether the run ends here
        # (not handed to a retry, not cancelled), so Health measures each finished run once.
        media_miss: str | None = None
        finishes_here = True
        try:

            def snapshot_fallback_requested() -> bool:
                # Evaluate at each decision point: a manual request may join an
                # already-running live/maintenance owner after this task starts.
                return bool(fallback_to_snapshot) or source == "manual" or frigate_event in self._manual_requested_ids

            def manual_reclassification_requested() -> bool:
                return source == "manual" or frigate_event in self._manual_requested_ids

            # 1. Update status in DB to 'pending'
            await self._update_status(frigate_event, "pending", error=None, broadcast=False)

            # Broadcast start
            await broadcaster.broadcast(
                reclassification_started_message(
                    frigate_event, manual=manual_reclassification_requested(), source=source
                )
            )

            # A live job is queued while the visit is still running, and Frigate has
            # often not written the event yet (#1243). Spend the finalization delay
            # before asking; the clip download below reuses the same window.
            if not skip_delay:
                await self._wait_for_finalization_grace(frigate_event)

            # Retry precheck on event_not_found to handle the Frigate race condition
            # where the MQTT `end` event fires before the event is queryable via API.
            # Only retry for 404 (transient); fail fast on timeouts, 5xx, etc.
            _PRECHECK_RETRIES = 3
            _PRECHECK_RETRY_DELAY = 2.0
            event_data, event_error = None, None
            _precheck_attempts = 0
            for _attempt in range(_PRECHECK_RETRIES + 1):
                _precheck_attempts = _attempt + 1
                # A job restored at startup runs while Frigate may still be starting.
                # Waiting here keeps it queued instead of failing it on a 500, and the
                # phase says so, because the wait can last many minutes.
                if not await frigate_client.readiness.wait_until_ready(timeout_seconds=0):
                    self._note_job_progress(frigate_event, phase="waiting_for_frigate")
                    await frigate_client.readiness.wait_until_ready()
                    self._note_job_progress(frigate_event, phase="preparing")
                event_data, event_error = await frigate_client.get_event_with_error(frigate_event, timeout=8.0)
                if event_error == FRIGATE_NOT_READY and _attempt < _PRECHECK_RETRIES:
                    continue
                if not event_error or event_error != "event_not_found":
                    break
                if _attempt < _PRECHECK_RETRIES:
                    log.info(
                        "Frigate event not yet available, retrying precheck",
                        event_id=frigate_event,
                        attempt=_attempt + 1,
                        max_attempts=_PRECHECK_RETRIES,
                        delay=_PRECHECK_RETRY_DELAY,
                    )
                    await asyncio.sleep(_PRECHECK_RETRY_DELAY)

            if event_error:
                # When the Frigate event API returns event_not_found but we already
                # have the clip cached locally, skip the abort and proceed with the
                # cache.  Two known causes: transient MQTT/DB race where Frigate has
                # not yet committed the event, or the bird did not accumulate enough
                # frames to pass Frigate's min_initialized/threshold gates so Frigate
                # sent MQTT but never wrote the event to its DB.
                # We accept either a cached event clip or a cached recording/full-visit
                # clip — _load_preferred_clip prefers the recording clip anyway, so a
                # playable recording clip is enough to run video classification.
                # See docs/troubleshooting/frigate-event-not-found.md
                from app.services.retained_visit_video import has_retained_video

                _has_event_clip = media_cache.has_clip(frigate_event) or await has_retained_video(frigate_event)
                _has_recording_clip = media_cache.has_recording_clip(frigate_event)
                if event_error == "event_not_found" and (_has_event_clip or _has_recording_clip):
                    log.info(
                        "Frigate event not found but cached clip exists; proceeding with cached clip",
                        event_id=frigate_event,
                        attempts=_precheck_attempts,
                        has_event_clip=_has_event_clip,
                        has_recording_clip=_has_recording_clip,
                    )
                    self._record_diagnostic(
                        frigate_event,
                        reason_code="precheck_cache_bypass",
                        message=(
                            "Frigate event not found but cached clip present; classification will use local cache. "
                            "This is normal for brief detections — see docs/troubleshooting/frigate-event-not-found.md"
                        ),
                        severity="info",
                        context={
                            "precheck_error": event_error,
                            "attempts": _precheck_attempts,
                            "has_event_clip": _has_event_clip,
                            "has_recording_clip": _has_recording_clip,
                        },
                    )
                    metadata = await media_cache.get_snapshot_metadata(frigate_event) or {}
                    persisted_hints = metadata.get("event_hints")
                    event_data = high_quality_snapshot_service.extract_event_hints(
                        persisted_hints if isinstance(persisted_hints, dict) else None
                    )
                    if not isinstance(event_data, dict):
                        event_data = None
                else:
                    if event_error in VIDEO_MEDIA_MISS_REASONS:
                        media_miss = event_error
                    # A live visit may not be written by Frigate yet (#1243), and a full
                    # clip auto-fetch may still be running. Schedule one delayed retry
                    # before marking the visit failed. A maintenance run over an old
                    # visit gains nothing from waiting unless a full clip may arrive.
                    can_retry_event_not_found = (
                        event_error == "event_not_found"
                        and precheck_retry_attempt < _PRECHECK_NO_CLIP_MAX_RETRIES
                        and (source == "live" or bool(getattr(settings.frigate, "recording_clip_enabled", False)))
                        and not self._is_circuit_open(self._job_breaker_source(frigate_event, source))
                        and self._running
                        and frigate_event not in self._precheck_retry_tasks
                    )
                    if can_retry_event_not_found:
                        log.info(
                            "Frigate event_not_found and no cached clip yet; scheduling precheck retry",
                            event_id=frigate_event,
                            attempts=_precheck_attempts,
                            retry_in_seconds=_PRECHECK_NO_CLIP_RETRY_DELAY_SECONDS,
                        )
                        self._record_diagnostic(
                            frigate_event,
                            reason_code="precheck_retry_pending_clip",
                            message=(
                                "Frigate has no event or clip for this visit yet; "
                                f"asking again in {_PRECHECK_NO_CLIP_RETRY_DELAY_SECONDS} seconds."
                            ),
                            severity="info",
                            context={
                                "error": event_error,
                                "attempts": _precheck_attempts,
                                "retry_in_seconds": _PRECHECK_NO_CLIP_RETRY_DELAY_SECONDS,
                                "retry_attempt": precheck_retry_attempt + 1,
                            },
                        )
                        # Keep DB status as 'pending' — do NOT mark failed,
                        # do NOT _record_failure, do NOT _auto_delete_if_missing,
                        # do NOT broadcast reclassification_completed. The retry
                        # will broadcast its own reclassification_started which
                        # the UI store treats idempotently.
                        self._schedule_precheck_retry(
                            frigate_event=frigate_event,
                            camera=camera,
                            fallback_to_snapshot=fallback_to_snapshot,
                            # Preserve user intent after the owning queue task has
                            # returned and cleaned up _manual_requested_ids.
                            source=source,
                            manual_requested=manual_reclassification_requested(),
                            next_attempt=precheck_retry_attempt + 1,
                        )
                        finishes_here = False
                        return

                    if snapshot_fallback_requested():
                        log.info(
                            "Falling back to snapshot classification after Frigate event precheck failed",
                            event_id=frigate_event,
                            error=event_error,
                        )
                        self._record_diagnostic(
                            frigate_event,
                            reason_code="video_precheck_snapshot_fallback",
                            message=(
                                "Frigate could not supply the event or video clip; "
                                "classification is continuing with the best available snapshot."
                            ),
                            severity="info",
                            context={
                                "precheck_error": event_error,
                                "attempts": _precheck_attempts,
                                "retry_attempt": precheck_retry_attempt,
                            },
                        )
                        if media_miss is not None and not manual_reclassification_requested():
                            self._record_media_miss_with_snapshot_fallback(frigate_event, media_miss)
                        await self._broadcast_snapshot_fallback(
                            frigate_event,
                            reason=event_error or "event_unavailable",
                        )
                        snapshot_error = await self._classify_from_snapshot(
                            frigate_event,
                            camera,
                            event_data=event_data,
                            manual_tagged=(source == "manual" or frigate_event in self._manual_requested_ids),
                        )
                        if snapshot_error is None:
                            self._record_success(frigate_event, source=source)
                        else:
                            self._record_failure(frigate_event, snapshot_error, source=source)
                        return

                    log.warning(
                        "Frigate event precheck failed",
                        event_id=frigate_event,
                        error=event_error,
                        attempts=_precheck_attempts,
                        retry_attempt=precheck_retry_attempt,
                    )
                    self._record_diagnostic(
                        frigate_event,
                        reason_code=event_error,
                        message=(
                            "Frigate event precheck failed during video classification and no cached clip was found. "
                            "If this is event_not_found, the detection may have been too brief for Frigate to confirm — "
                            "see docs/troubleshooting/frigate-event-not-found.md"
                            if event_error == "event_not_found"
                            else "Frigate event precheck failed during video classification"
                        ),
                        severity="warning",
                        context={
                            "error": event_error,
                            "attempts": _precheck_attempts,
                            "retry_attempt": precheck_retry_attempt,
                        },
                    )
                    await self._update_status(frigate_event, "failed", error=event_error, broadcast=True)
                    self._record_failure(frigate_event, event_error, source=source)
                    await self._auto_delete_if_missing(frigate_event, event_error)
                    await self._broadcast_reclassification_completed(
                        frigate_event,
                        [],
                        outcome="failed",
                        reason=event_error,
                    )
                    return

            # 2. Prefer a cached recording/full-visit clip when available.
            acquired = await acquire_video_clip(
                lambda dest_path: self._load_preferred_clip(frigate_event, dest_path, skip_delay=skip_delay)
            )
            if isinstance(acquired, ClipUnavailable):
                clip_error = acquired.error
                if (clip_error or "clip_unavailable") in VIDEO_MEDIA_MISS_REASONS:
                    media_miss = clip_error or "clip_unavailable"
                if snapshot_fallback_requested():
                    log.info(
                        "Falling back to snapshot classification because video is unavailable",
                        event_id=frigate_event,
                        error=clip_error,
                    )
                    if media_miss is not None and not manual_reclassification_requested():
                        self._record_media_miss_with_snapshot_fallback(frigate_event, media_miss)
                    await self._broadcast_snapshot_fallback(
                        frigate_event,
                        reason=clip_error or "clip_unavailable",
                        jitter=True,
                    )
                    snapshot_error = await self._classify_from_snapshot(
                        frigate_event,
                        camera,
                        event_data=event_data,
                        manual_tagged=(source == "manual" or frigate_event in self._manual_requested_ids),
                    )
                    if snapshot_error is None:
                        self._record_success(frigate_event, source=source)
                    else:
                        self._record_failure(frigate_event, snapshot_error, source=source)
                    return
                log.warning("Clip not available after retries", event_id=frigate_event)
                self._record_diagnostic(
                    frigate_event,
                    reason_code=clip_error or "clip_unavailable",
                    message="Video clip was not available for classification",
                    severity="warning",
                    context={"error": clip_error or "clip_unavailable"},
                )
                await self._update_status(
                    frigate_event, "failed", error=clip_error or "clip_unavailable", broadcast=True
                )
                self._record_failure(frigate_event, clip_error or "clip_unavailable", source=source)
                await self._auto_delete_if_missing(frigate_event, clip_error or "clip_unavailable")
                await self._broadcast_reclassification_completed(
                    frigate_event,
                    [],
                    outcome="failed",
                    reason=clip_error or "clip_unavailable",
                )
                return
            tmp_path = acquired.clip_path
            clip_variant = acquired.clip_variant
            clip_start_timestamp = acquired.clip_start_timestamp

            try:
                # 4. Run classification
                await self._update_status(frigate_event, "processing", error=None, broadcast=False)
                self._note_job_progress(
                    frigate_event,
                    current=0,
                    total=int(settings.classification.video_classification_frames or 0),
                    phase="analyzing",
                )

                _video_frame_scores: list[dict] = []
                video_diagnostics: dict | None = None

                def capture_video_diagnostics(payload: dict) -> None:
                    nonlocal video_diagnostics
                    video_diagnostics = dict(payload)

                async def progress_callback(
                    current_frame,
                    total_frames,
                    frame_score,
                    top_label,
                    frame_thumb=None,
                    frame_index=None,
                    clip_total=None,
                    model_name=None,
                    frame_offset_seconds=None,
                ):
                    self._note_job_progress(
                        frigate_event,
                        current=current_frame,
                        total=total_frames,
                        phase="analyzing",
                    )
                    # Accumulate per-frame score data for top-frame persistence
                    if frame_index is not None and frame_score is not None:
                        _video_frame_scores.append(
                            {
                                "frame_index": int(frame_index) - 1,
                                "frame_offset_seconds": frame_offset_seconds,
                                "frame_score": float(frame_score),
                                "top_label": top_label,
                                "top_score": float(frame_score),
                            }
                        )
                    # Queued for SSE, so naming a label never holds up the next frame.
                    progress_stream.publish(
                        {
                            "event_id": frigate_event,
                            "current_frame": current_frame,
                            "total_frames": total_frames,
                            "frame_score": frame_score,
                            "top_label": top_label,
                            "frame_thumb": frame_thumb,
                            "frame_index": frame_index,
                            "clip_total": clip_total,
                            "model_name": model_name,
                            "ram_usage": get_ram_usage_string(),
                        }
                    )

                timeout = settings.classification.video_classification_timeout_seconds
                try:
                    input_context = self._build_classification_input_context(
                        event_id=frigate_event,
                        event_data=event_data,
                        is_cropped=False,
                        clip_variant=clip_variant,
                        # Event clips include configurable pre-capture footage.
                        # An event timestamp cannot establish their first frame.
                        clip_start_timestamp=clip_start_timestamp,
                    )
                    async with get_db() as db:
                        target_repo = DetectionRepository(db)
                        target_detection = await target_repo.get_by_frigate_event(frigate_event)
                        initial_labels = await target_repo.get_initial_classification_labels(frigate_event)
                        initial_label_source = await target_repo.get_initial_label_source(frigate_event)
                        owner_labels = await target_repo.get_owner_species_choice_labels(frigate_event)
                    if target_detection is not None:
                        if target_detection.manual_tagged and owner_labels is not None:
                            target_labels = owner_labels
                            target_source = "manual_correction"
                        elif initial_label_source == INITIAL_LABEL_SOURCE_FRIGATE_SUBLABEL:
                            # YA-WAMF's classifier did not support the borrowed sub-label on the
                            # event crop. As a prior it would favour that species wherever else it
                            # appears in the clip, e.g. a different bird sitting in view throughout.
                            target_labels = []
                            target_source = "initial_frigate_sublabel_not_used"
                        else:
                            target_labels = initial_labels or []
                            target_source = "initial_classification" if initial_labels is not None else "unavailable"
                        input_context["event_target_labels"] = [
                            str(label) for label in target_labels if label and not should_hide_species_label(label)
                        ]
                        input_context["event_target_label_source"] = target_source
                    video_scenes = VideoSceneCache()
                    # Leaving sends every queued frame, so no outcome below can overtake one.
                    async with RunProgressStream(broadcaster.broadcast) as progress_stream:
                        results = await asyncio.wait_for(
                            self._classifier.classify_video_async(
                                tmp_path,
                                max_frames=settings.classification.video_classification_frames,
                                progress_callback=progress_callback,
                                camera_name=camera,
                                input_context=input_context,
                                propagate_worker_failure=True,
                                diagnostics_callback=capture_video_diagnostics,
                                scene_cache=video_scenes,
                            ),
                            timeout=timeout,
                        )
                except asyncio.TimeoutError:
                    log.warning("Video classification timed out", event_id=frigate_event, timeout_seconds=timeout)
                    timeout_context = {
                        "timeout_seconds": timeout,
                        "source": source,
                        "camera": camera,
                        "clip_bytes": await asyncio.to_thread(os.path.getsize, tmp_path),
                        "max_frames": settings.classification.video_classification_frames,
                    }
                    timeout_context.update(await asyncio.to_thread(self._clip_probe_context_sync, tmp_path))

                    # Signal the classifier that a maintenance video timeout
                    # just happened. Combined with live lease expiries this
                    # feeds the shared OpenVINO Intel GPU health verdict and
                    # can trigger CPU fallback once the runtime is unhealthy,
                    # which matters during
                    # overnight batch runs when there is no live traffic to
                    # surface the unhealthy GPU on its own (issue #33).
                    signal_fn = getattr(self._classifier, "register_gpu_unhealthy_signal", None)
                    if callable(signal_fn):
                        try:
                            signal_fn(f"{source}_video_timeout", event_id=frigate_event)
                        except Exception:
                            pass

                    if (
                        source in {"manual", "maintenance"} or frigate_event in self._manual_requested_ids
                    ) and snapshot_fallback_requested():
                        timeout_context["snapshot_fallback_attempted"] = True
                        await self._broadcast_snapshot_fallback(
                            frigate_event,
                            reason="video_timeout",
                        )
                        snapshot_error = await self._classify_from_snapshot(
                            frigate_event,
                            camera,
                            event_data=event_data,
                            manual_tagged=(source == "manual" or frigate_event in self._manual_requested_ids),
                        )
                        timeout_context["snapshot_fallback_recovered"] = snapshot_error is None
                        if snapshot_error is not None:
                            timeout_context["snapshot_fallback_error"] = snapshot_error
                        self._record_timeout(frigate_event, source=source, context=timeout_context)
                        self._record_diagnostic(
                            frigate_event,
                            reason_code="video_timeout",
                            message="Video classification exceeded the configured timeout",
                            severity="warning" if snapshot_error is None else "error",
                            context=timeout_context,
                        )
                        if snapshot_error is None:
                            self._record_success(frigate_event, source=source)
                        else:
                            self._record_failure(frigate_event, "video_timeout", source=source)
                        return

                    self._record_timeout(frigate_event, source=source, context=timeout_context)
                    self._record_diagnostic(
                        frigate_event,
                        reason_code="video_timeout",
                        message="Video classification exceeded the configured timeout",
                        severity="error",
                        context=timeout_context,
                    )
                    await self._update_status(frigate_event, "failed", error="video_timeout", broadcast=True)
                    self._record_failure(frigate_event, "video_timeout", source=source)
                    await self._broadcast_reclassification_completed(
                        frigate_event,
                        [],
                        outcome="failed",
                        reason="video_timeout",
                    )
                    return
                except VideoClassificationWorkerError as exc:
                    reason_code = exc.reason_code
                    if await self._requeue_after_worker_failure(
                        frigate_event,
                        camera,
                        reason_code=reason_code,
                        fallback_to_snapshot=fallback_to_snapshot,
                        source=source,
                    ):
                        finishes_here = False
                        return
                    worker_context = {"error": reason_code}
                    if snapshot_fallback_requested():
                        worker_context["snapshot_fallback_attempted"] = True
                        await self._broadcast_snapshot_fallback(
                            frigate_event,
                            reason=reason_code,
                        )
                        snapshot_error = await self._classify_from_snapshot(
                            frigate_event,
                            camera,
                            event_data=event_data,
                            manual_tagged=manual_reclassification_requested(),
                        )
                        worker_context["snapshot_fallback_recovered"] = snapshot_error is None
                        if snapshot_error is not None:
                            worker_context["snapshot_fallback_error"] = snapshot_error
                        self._record_diagnostic(
                            frigate_event,
                            reason_code=reason_code,
                            message="Video classification worker failed; snapshot fallback was attempted",
                            severity="warning" if snapshot_error is None else "error",
                            context=worker_context,
                        )
                        if snapshot_error is None:
                            self._record_success(frigate_event, source=source)
                        else:
                            self._record_failure(frigate_event, reason_code, source=source)
                        return

                    self._record_diagnostic(
                        frigate_event,
                        reason_code=reason_code,
                        message="Video classification worker failed before producing results",
                        severity="error",
                        context=worker_context,
                    )
                    self._worker_failure_requeues.pop(frigate_event, None)
                    await self._update_status(frigate_event, "failed", error=reason_code, broadcast=True)
                    self._record_failure(frigate_event, reason_code, source=source)
                    await self._broadcast_reclassification_completed(
                        frigate_event,
                        [],
                        outcome="failed",
                        reason=reason_code,
                    )
                    return

                if results and manual_reclassification_requested():
                    from app.services.detection_service import DetectionService

                    manual_result, rejection_reason = DetectionService(self._classifier).select_manual_reclassification(
                        results, frigate_event
                    )
                    if manual_result is None:
                        fallback_reason = rejection_reason or "video_no_usable_result"
                        log.info(
                            "Manual video result did not clear promotion rules; trying retained snapshot",
                            event_id=frigate_event,
                            reason=fallback_reason,
                        )
                        self._record_diagnostic(
                            frigate_event,
                            reason_code="video_result_not_promotable",
                            message=(
                                "Video frames reached temporal consensus but the result did not clear the "
                                "configured promotion rules; retained snapshot fallback was requested"
                            ),
                            severity="info",
                            context={
                                "reason": fallback_reason,
                                "video_diagnostics": video_diagnostics,
                            },
                        )
                        await self._broadcast_snapshot_fallback(
                            frigate_event,
                            reason=fallback_reason,
                        )
                        snapshot_error = await self._classify_from_snapshot(
                            frigate_event,
                            camera,
                            event_data=event_data,
                            manual_tagged=True,
                        )
                        if snapshot_error is None:
                            self._record_success(frigate_event, source=source)
                        else:
                            self._record_failure(frigate_event, snapshot_error, source=source)
                        return
                    results = [manual_result]

                if results:
                    top = results[0]
                    # 5. Save results to DB
                    usable_result = await self._save_results(
                        frigate_event,
                        top,
                        publish_completion=False,
                        video_diagnostics=video_diagnostics,
                        manual_tagged=(source == "manual" or frigate_event in self._manual_requested_ids),
                    )
                    self._record_success(frigate_event, source=source)
                    from app.services.detection_service import NonBirdSaveRejection

                    if isinstance(usable_result, NonBirdSaveRejection):
                        await self._complete_nonbird_result(frigate_event)
                        return

                    # Persist top video-analysis frames for HQ snapshot reuse
                    if _video_frame_scores or top.get("_video_snapshot_evidence"):
                        await self._persist_video_top_frames(
                            frigate_event, _video_frame_scores, clip_variant, snapshot_evidence=top
                        )

                    # The video's own winning photograph goes in first, so the HQ
                    # scan compares its candidates against a localized incumbent
                    # rather than whatever the live snapshot happened to be.
                    self._note_job_progress(frigate_event, phase="updating_photo")
                    photo_outcome = await replace_video_snapshot(
                        frigate_event,
                        Path(tmp_path),
                        top,
                        clip_variant=clip_variant,
                        automatic=not manual_reclassification_requested(),
                        scene_cache=video_scenes,
                    )

                    # Generate HQ snapshot after top frames are persisted so the
                    # crop model works on the best-scored frames from this run.
                    # Wrapped with a hard timeout: replace_from_clip_path runs
                    # asyncio.to_thread CPU work (ONNX bird-crop model) and a
                    # synchronous classifier.classify() call with no inner timeout.
                    # A hang here holds the maintenance coordinator slot forever.
                    if settings.media_cache.high_quality_event_snapshots:
                        try:
                            await asyncio.wait_for(
                                high_quality_snapshot_service.replace_from_clip_path(
                                    frigate_event,
                                    Path(tmp_path),
                                    event_data=event_data,
                                    clip_variant=clip_variant,
                                    clip_start_timestamp=clip_start_timestamp,
                                    scene_cache=video_scenes,
                                ),
                                timeout=_HQ_SNAPSHOT_TIMEOUT_SECONDS,
                            )
                        except asyncio.TimeoutError:
                            log.warning(
                                "High-quality snapshot generation timed out",
                                event_id=frigate_event,
                                timeout_seconds=_HQ_SNAPSHOT_TIMEOUT_SECONDS,
                            )
                        except Exception as e:
                            log.warning(
                                "High-quality snapshot upgrade failed during auto video classification",
                                event_id=frigate_event,
                                error=str(e),
                            )

                    log.info("Video photograph update settled", event_id=frigate_event, photo_outcome=photo_outcome)
                    if photo_outcome not in {"replaced", "matching_photo_preserved"}:
                        self._record_diagnostic(
                            frigate_event,
                            reason_code="video_photo_update",
                            message="Video photograph update finished",
                            severity="warning"
                            if photo_outcome in {"frame_extract_failed", "snapshot_replace_failed"}
                            else "info",
                            context={"photo_outcome": photo_outcome},
                        )
                    await video_classification_waiter.publish(
                        frigate_event,
                        "completed",
                        label=top.get("label")
                        if usable_result and not should_hide_species_label(top.get("label"))
                        else None,
                        score=top.get("score") if usable_result else None,
                        error=None,
                    )

                    # Broadcast completion
                    detection = await self._load_detection_for_notification(frigate_event)
                    display_name = await resolve_notification_display_name(detection, db_factory=get_db)
                    await self._broadcast_reclassification_completed(
                        frigate_event,
                        results,
                        outcome="success",
                        photo_outcome=photo_outcome,
                        display_name=display_name,
                        detection=detection,
                    )

                    log.info(
                        "Auto video classification completed",
                        event_id=frigate_event,
                        label=top["label"],
                        score=top["score"],
                    )
                else:
                    log.info(
                        "Video classification abstained without a confident temporal result",
                        event_id=frigate_event,
                    )
                    snapshot_input = None
                    if snapshot_fallback_requested():
                        # Photograph reconciliation must not change the image
                        # or provenance used by the established fallback policy.
                        snapshot_input = await load_snapshot_classification_input(
                            frigate_event,
                            event_data=event_data,
                            media_cache_service=media_cache,
                            frigate_client_service=frigate_client,
                        )
                    self._note_job_progress(frigate_event, phase="updating_photo")
                    try:
                        photo_outcome = await asyncio.wait_for(
                            reconcile_snapshot_identity(
                                frigate_event,
                                clip_path=Path(tmp_path),
                                event_data=event_data,
                                clip_variant=clip_variant,
                                clip_start_timestamp=clip_start_timestamp,
                                automatic=not manual_reclassification_requested(),
                            ),
                            timeout=_HQ_SNAPSHOT_TIMEOUT_SECONDS,
                        )
                    except asyncio.TimeoutError:
                        photo_outcome = "photo_scan_timeout"
                    self._record_diagnostic(
                        frigate_event,
                        reason_code="video_no_results",
                        message="Video classification completed without a confident temporal result",
                        severity="info",
                        context={**(video_diagnostics or {}), "photo_outcome": photo_outcome},
                    )
                    if snapshot_fallback_requested():
                        await self._broadcast_snapshot_fallback(
                            frigate_event,
                            reason="video_no_results",
                            jitter=not manual_reclassification_requested(),
                        )
                        snapshot_error = await self._classify_from_snapshot(
                            frigate_event,
                            camera,
                            event_data=event_data,
                            manual_tagged=manual_reclassification_requested(),
                            photo_outcome=photo_outcome,
                            snapshot_input=snapshot_input,
                        )
                        if snapshot_error is None:
                            self._record_success(frigate_event, source=source)
                        else:
                            self._record_failure(frigate_event, snapshot_error, source=source)
                        return
                    await self._update_status(
                        frigate_event,
                        "failed",
                        error="video_no_results",
                        diagnostics=video_diagnostics,
                        broadcast=True,
                    )
                    await self._broadcast_reclassification_completed(
                        frigate_event,
                        [],
                        outcome="no_result",
                        reason="video_no_results",
                        diagnostics=video_diagnostics,
                        photo_outcome=photo_outcome,
                    )

            finally:
                # Always cleanup temp file
                with contextlib.suppress(OSError):
                    await asyncio.to_thread(os.remove, tmp_path)

        except asyncio.CancelledError:
            finishes_here = False
            log.info("Video classification task cancelled", event_id=frigate_event)
            # The acquisition stage removes its own file until it hands the clip over.
            if tmp_path is not None:
                with contextlib.suppress(OSError):
                    await asyncio.to_thread(os.remove, tmp_path)
            if self._running:
                self._record_diagnostic(
                    frigate_event,
                    reason_code="video_cancelled",
                    message="Video classification task was cancelled",
                    severity="warning",
                )
                await self._update_status(frigate_event, "failed", error="video_cancelled", broadcast=True)
                self._record_failure(frigate_event, "video_cancelled", source=source)
            else:
                # A graceful container stop is not a failed classification.
                # Return the durable row to pending so start-up recovery can
                # reclaim it in the next process.
                await self._update_status(frigate_event, "pending", error=None, broadcast=False)
            raise
        except Exception as e:
            log.error(
                "Video classification failed",
                event_id=frigate_event,
                error=str(e),
                error_type=type(e).__name__,
                error_repr=repr(e),
            )
            self._record_diagnostic(
                frigate_event,
                reason_code="video_exception",
                message="Video classification failed with an unexpected exception",
                severity="error",
                context={"error": str(e), "error_type": type(e).__name__, "error_repr": repr(e)},
            )
            await self._update_status(frigate_event, "failed", error="video_exception", broadcast=True)
            self._record_failure(frigate_event, "video_exception", source=source)
            # A fault inside YA-WAMF says nothing about Frigate's media, so the
            # missing-media policy is never applied here (#1096).
            await self._broadcast_reclassification_completed(
                frigate_event,
                [],
                outcome="failed",
                reason="video_exception",
            )
        finally:
            if finishes_here:
                self._note_finished_run(frigate_event, media_miss, source)

    def _record_media_miss_with_snapshot_fallback(self, frigate_event: str, media_miss: str) -> None:
        """Keep an automatic run's media miss on Health when it switches to snapshot fallback.

        The window counts the miss either way; this is the evidence Health lists beside it, so a
        background run that often falls back is not left with a count and nothing to show.
        """
        self._record_diagnostic(
            frigate_event,
            reason_code=media_miss,
            message="Frigate had no event or clip for video analysis. The run switched to snapshot fallback.",
            severity="warning",
            context={"error": media_miss, "snapshot_fallback": True},
        )

    def _record_diagnostic(
        self,
        frigate_event: str,
        *,
        reason_code: str,
        message: str,
        severity: Literal["info", "warning", "error", "critical"] = "warning",
        context: Optional[dict] = None,
    ) -> None:
        merged_context = self._classifier_runtime_context()
        if context:
            merged_context.update(context)
        error_diagnostics_history.record(
            source="video_classifier",
            component="auto_video_classifier",
            reason_code=reason_code,
            message=message,
            severity=severity,
            event_id=frigate_event,
            correlation_key=f"video:{frigate_event}",
            worker_pool="video",
            context=merged_context or None,
        )

    def _classifier_runtime_context(self) -> dict:
        status_fn = getattr(self._classifier, "get_status", None)
        if not callable(status_fn):
            return {}
        try:
            status = status_fn() or {}
        except Exception:
            return {}
        if not isinstance(status, dict):
            return {}
        context: dict = {}
        for key in ("inference_backend", "active_provider", "selected_provider"):
            value = status.get(key)
            if value is not None:
                context[key] = value
        inference_health = status.get("inference_health")
        recovery: dict | None = None
        if isinstance(inference_health, dict):
            health_recovery = inference_health.get("last_recovery")
            if isinstance(health_recovery, dict):
                recovery = dict(health_recovery)
        if recovery is None:
            legacy_recovery = status.get("last_runtime_recovery")
            if isinstance(legacy_recovery, dict):
                recovery = dict(legacy_recovery)
        if recovery is not None:
            context["last_runtime_recovery"] = recovery
        return context

    @staticmethod
    def _clip_probe_context_sync(clip_path: str) -> dict:
        import cv2

        context: dict = {}
        cap = cv2.VideoCapture(clip_path)
        try:
            if not cap.isOpened():
                return context
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
            frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            if frame_count > 0:
                context["clip_frame_count"] = frame_count
            if fps > 0:
                context["clip_fps"] = round(fps, 3)
            if frame_count > 0 and fps > 0:
                context["clip_duration_seconds"] = round(frame_count / fps, 3)
            return context
        finally:
            cap.release()

    async def _wait_for_finalization_grace(self, frigate_event: str) -> None:
        """Wait out what is left of the configured delay that lets Frigate finish a visit.

        The grace starts when the visit is queued, not when a busy worker reaches it,
        so a backlog does not spend another full delay, and a second call for the same
        job waits only for what remains.
        """
        delay = float(settings.classification.video_classification_delay)
        queued_at = self._active_metadata.get(frigate_event, {}).get("queued_at")
        if isinstance(queued_at, (int, float)):
            delay -= max(0.0, time.monotonic() - queued_at)
        if delay > 0.0:
            await asyncio.sleep(delay)

    async def _wait_for_clip(
        self, frigate_event: str, dest_path: str, skip_delay: bool = False
    ) -> tuple[bool, Optional[str]]:
        """Poll Frigate for clip availability with retries, streaming into dest_path."""
        if not skip_delay:
            await self._wait_for_finalization_grace(frigate_event)

        max_retries = settings.classification.video_classification_max_retries
        retry_interval = settings.classification.video_classification_retry_interval

        last_error: Optional[str] = None
        for attempt in range(max_retries + 1):
            log.debug("Polling for clip", event_id=frigate_event, attempt=attempt)
            downloaded, error = await frigate_client.download_clip_to_file(frigate_event, dest_path, timeout=10.0)

            if downloaded:
                validation_error = await self._clip_file_error(dest_path)
                if validation_error is None:
                    return True, None
                last_error = validation_error
            else:
                last_error = error or "clip_unavailable"

            if last_error == "clip_not_retained":
                break

            if attempt < max_retries:
                # Exponential backoff: 1x, 2x, 4x...
                wait_time = retry_interval * (2**attempt)
                log.debug(f"Clip not ready, waiting {wait_time}s", event_id=frigate_event)
                await asyncio.sleep(wait_time)

        return False, last_error

    async def _load_preferred_clip(
        self,
        frigate_event: str,
        dest_path: str,
        *,
        skip_delay: bool = False,
    ) -> tuple[bool, Optional[str], Literal["event", "recording"], float | None]:
        """Fill dest_path with the preferred clip: a cached recording/full-visit
        clip when available, otherwise the polled event clip.

        Cached clips are copied disk-to-disk and Frigate downloads are streamed,
        so no whole clip ever transits this process's heap (#341).
        """

        async def _copy_and_validate(source_path: str) -> bool:
            try:
                await asyncio.to_thread(shutil.copyfile, source_path, dest_path)
            except OSError:
                return False
            return await self._clip_file_valid(dest_path)

        recording_start_ts: float | int | None = None
        try:
            (
                recording_cached_path,
                _camera_name,
                recording_start_ts,
                _end_ts,
            ) = await _get_valid_cached_recording_clip_path(
                frigate_event,
                "en",
            )
            if recording_cached_path:
                log.info("Using cached recording clip for auto video classification", event_id=frigate_event)
                if await _copy_and_validate(str(recording_cached_path)):
                    return (
                        True,
                        None,
                        "recording",
                        float(recording_start_ts) if recording_start_ts is not None else None,
                    )
                log.warning(
                    "Cached recording clip was invalid; falling back to Frigate event clip",
                    event_id=frigate_event,
                    cached_path=str(recording_cached_path),
                )
        except Exception as exc:
            log.debug(
                "Failed to resolve cached recording clip for auto video classification",
                event_id=frigate_event,
                error=str(exc),
            )

        partial_recording_path = media_cache.get_recording_clip_path(frigate_event)
        if partial_recording_path:
            try:
                if await _copy_and_validate(str(partial_recording_path)):
                    log.info(
                        "Using retained partial recording clip for auto video classification",
                        event_id=frigate_event,
                    )
                    return (
                        True,
                        None,
                        "recording",
                        float(recording_start_ts) if recording_start_ts is not None else None,
                    )
            except Exception as exc:
                log.debug(
                    "Failed to read retained partial recording clip",
                    event_id=frigate_event,
                    error=str(exc),
                )

        # Check the event clip cache before polling Frigate live.  This covers the
        # case where the precheck bypass fired (Frigate API 404 but clip cached) — if
        # we skip straight to _wait_for_clip, it will call Frigate again, fail for the
        # same reason, and potentially trigger _auto_delete_if_missing against media
        # we just confirmed is present.
        cached_clip_path = media_cache.get_clip_path(frigate_event)
        if cached_clip_path:
            try:
                if await _copy_and_validate(str(cached_clip_path)):
                    log.info("Using cached event clip for auto video classification", event_id=frigate_event)
                    return True, None, "event", None
                log.warning(
                    "Cached event clip was invalid; falling back to Frigate fetch",
                    event_id=frigate_event,
                    cached_path=str(cached_clip_path),
                )
            except Exception as exc:
                log.debug(
                    "Failed to read cached event clip for auto video classification",
                    event_id=frigate_event,
                    error=str(exc),
                )

        # A favourite's archive and an uploaded video outlive Frigate and the cache, and the player plays
        # them, so a rescore must find them too (#481).
        from app.services.retained_visit_video import retained_event_clip, retained_recording_clip

        for kept_path, variant in (
            (await retained_recording_clip(frigate_event), "recording"),
            (await retained_event_clip(frigate_event), "event"),
        ):
            if kept_path is not None and await _copy_and_validate(str(kept_path)):
                log.info(
                    "Using the visit's kept video for video classification", event_id=frigate_event, variant=variant
                )
                return True, None, variant, None
        if frigate_event.startswith("manual_"):
            return False, "clip_unavailable", "event", None

        loaded, clip_error = await self._wait_for_clip(frigate_event, dest_path, skip_delay=skip_delay)
        return loaded, clip_error, "event", None

    @staticmethod
    def _clip_decodes_sync(clip_path: str) -> bool:
        """Synchronous inner check — runs in a thread so it cannot block the event loop."""
        import cv2

        cap = cv2.VideoCapture(clip_path)
        if not cap.isOpened():
            cap.release()
            return False
        ok, _frame = cap.read()
        cap.release()
        return ok

    async def _clip_file_error(self, clip_path: str) -> Optional[str]:
        """Validate the clip file; None when good, else the error code.

        A non-MP4 body (Frigate answering 200 with an error stub) reports
        `clip_invalid`; a real MP4 that will not decode reports
        `clip_decode_failed` - the interface words the two differently.

        Works on the file directly - clips used to be validated as bytes and
        written to a temp file for cv2 anyway, so keeping them in memory bought
        nothing but glibc arena high-water in the API process (#341).

        cv2.VideoCapture and cap.read() are synchronous and can block
        indefinitely on corrupt or truncated MP4s.  Running them in a
        thread prevents the asyncio event loop from stalling (which would
        also silently disable all other timeouts in the job).
        """

        def _has_mp4_header() -> bool:
            try:
                with open(clip_path, "rb") as handle:
                    head = handle.read(32)
            except OSError:
                return False
            return bool(head) and (head.startswith(b"\x00\x00\x00\x18ftyp") or b"ftyp" in head)

        if not await asyncio.to_thread(_has_mp4_header):
            return "clip_invalid"
        try:
            decodes = await asyncio.wait_for(
                asyncio.to_thread(self._clip_decodes_sync, clip_path),
                timeout=30.0,
            )
        except asyncio.TimeoutError:
            log.warning("Clip decode check timed out — treating clip as invalid")
            return "clip_decode_failed"
        return None if decodes else "clip_decode_failed"

    async def _clip_file_valid(self, clip_path: str) -> bool:
        return await self._clip_file_error(clip_path) is None

    async def _requeue_after_worker_failure(
        self,
        frigate_event: str,
        camera: str,
        *,
        reason_code: str,
        fallback_to_snapshot: bool,
        source: JobSource,
    ) -> bool:
        """Put a visit back on the queue when its classifier worker was lost
        mid-analysis. Returns False when the failure is the visit's own to
        report: a reason that a fresh worker would not change, or a visit that
        has already been queued again as often as allowed."""
        if reason_code not in WORKER_FAILURE_REQUEUE_REASONS or not self._running:
            return False
        attempt = self._worker_failure_requeues.get(frigate_event, 0) + 1
        if attempt > WORKER_FAILURE_MAX_REQUEUES:
            return False
        self._worker_failure_requeues[frigate_event] = attempt
        log.warning(
            "Video classification worker lost mid-analysis; visit queued again",
            event_id=frigate_event,
            reason=reason_code,
            attempt=attempt,
            max_attempts=WORKER_FAILURE_MAX_REQUEUES,
            delay_seconds=WORKER_FAILURE_REQUEUE_DELAY_SECONDS,
            source=source,
        )
        self._record_diagnostic(
            frigate_event,
            reason_code="auto_classify_retry_after_worker_failure",
            message=(
                "The classifier worker was restarted during this analysis; the visit is queued again "
                "rather than marked failed."
            ),
            severity="warning",
            context={
                "prior_error": reason_code,
                "attempt": attempt,
                "max_attempts": WORKER_FAILURE_MAX_REQUEUES,
                "delay_seconds": WORKER_FAILURE_REQUEUE_DELAY_SECONDS,
            },
        )
        # Durable state says pending again, so a process restart in the gap
        # recovers the visit the same way it recovers any other queued one.
        await self._update_status(frigate_event, "pending", error=None, broadcast=False)
        self._schedule_worker_failure_requeue(
            frigate_event=frigate_event,
            camera=camera,
            reason_code=reason_code,
            fallback_to_snapshot=fallback_to_snapshot,
            source=source,
        )
        return True

    def _track_retry_task(
        self,
        event_id: str,
        task: asyncio.Task,
        pool: Dict[str, asyncio.Task],
        *,
        source: JobSource,
        phase: str,
        manual_requested: bool = False,
    ) -> None:
        # Waiting for media or a recovering worker is still unfinished work.
        # Keep it visible without treating it as an admitted scheduler item.
        metadata = {
            **self._active_metadata.get(event_id, {}),
            "source": source,
            "manual_requested": manual_requested or event_id in self._manual_requested_ids or source == "manual",
            "queued_at_epoch": self._active_metadata.get(event_id, {}).get("queued_at_epoch", time.time()),
            "updated_at_epoch": time.time(),
            "phase": phase,
        }
        pool[event_id] = task
        self._retry_metadata[event_id] = metadata

        def cleanup(completed: asyncio.Task) -> None:
            # A cancelled task may finish after a replacement was scheduled.
            if pool.get(event_id) is completed:
                pool.pop(event_id, None)
            if self._retry_metadata.get(event_id) is metadata:
                self._retry_metadata.pop(event_id, None)

        task.add_done_callback(cleanup)

    def _schedule_worker_failure_requeue(
        self,
        *,
        frigate_event: str,
        camera: str,
        reason_code: str,
        fallback_to_snapshot: bool,
        source: JobSource,
    ) -> None:
        if frigate_event in self._worker_failure_retry_tasks:
            return
        # The queue task that owned the visit clears its manual marker when it returns, so the
        # retry carries the owner's request itself, as the precheck retry does.
        manual_requested = source == "manual" or frigate_event in self._manual_requested_ids

        async def _delayed_requeue() -> None:
            try:
                await asyncio.sleep(WORKER_FAILURE_REQUEUE_DELAY_SECONDS)
            except asyncio.CancelledError:
                return
            if not self._running:
                return
            if frigate_event in self._active_tasks or frigate_event in self._pending_ids:
                log.debug(
                    "Worker-failure requeue skipped; another job already owns this event",
                    event_id=frigate_event,
                )
                return
            if manual_requested:
                self._manual_requested_ids.add(frigate_event)
            outcome = await self.queue_classification(
                frigate_event,
                camera,
                skip_delay=True,
                fallback_to_snapshot=fallback_to_snapshot,
                source=source,
            )
            if outcome in {"queued", "duplicate", "deferred"}:
                return
            # The queue would not take it back (its circuit is open, or it is
            # full with no durable fallback): report the original failure honestly.
            log.warning(
                "Worker-failure requeue refused; marking the visit failed",
                event_id=frigate_event,
                reason=reason_code,
                queue_outcome=outcome,
            )
            self._worker_failure_requeues.pop(frigate_event, None)
            await self._update_status(frigate_event, "failed", error=reason_code, broadcast=True)
            self._record_failure(frigate_event, reason_code, source=source)
            # The run handed to this retry ends here; its clip had loaded, so Frigate kept it.
            self._note_finished_run(frigate_event, None, source)
            self._manual_requested_ids.discard(frigate_event)
            await self._broadcast_reclassification_completed(frigate_event, [], outcome="failed", reason=reason_code)

        task = create_background_task(_delayed_requeue(), name=f"video_classifier_requeue:{frigate_event}")
        self._track_retry_task(
            frigate_event,
            task,
            self._worker_failure_retry_tasks,
            source=source,
            phase="waiting_for_worker",
            manual_requested=manual_requested,
        )

    def _cancel_worker_failure_requeues(self) -> None:
        for retry_task in list(self._worker_failure_retry_tasks.values()):
            retry_task.cancel()
        self._worker_failure_retry_tasks.clear()
        self._worker_failure_requeues.clear()

    def _schedule_precheck_retry(
        self,
        *,
        frigate_event: str,
        camera: str,
        fallback_to_snapshot: bool,
        source: JobSource,
        next_attempt: int,
        manual_requested: bool = False,
    ) -> None:
        """Schedule one delayed re-run of _process_event after the precheck
        aborted with no cached clip available.

        Idempotent: if a retry is already pending for this event_id, do nothing.
        """
        if frigate_event in self._precheck_retry_tasks:
            return

        async def _delayed_retry() -> None:
            try:
                await asyncio.sleep(_PRECHECK_NO_CLIP_RETRY_DELAY_SECONDS)
            except asyncio.CancelledError:
                return
            if not self._running:
                return
            # Don't pile on if the user manually requeued or if a fresh
            # MQTT-driven attempt is already running for this event.
            if frigate_event in self._active_tasks or frigate_event in self._pending_ids:
                log.debug(
                    "Precheck retry skipped — another job is already in flight for this event",
                    event_id=frigate_event,
                )
                return
            # If a manual reclassify (or any other path) has already completed
            # the video classification while we slept, skip the retry — running
            # _process_event again would either re-broadcast a started/completed
            # overlay or, on abort, overwrite the now-good
            # video_classification_status back to 'failed'.
            try:
                async with get_db() as db:
                    repo = DetectionRepository(db)
                    existing = await repo.get_by_frigate_event(frigate_event)
            except Exception as exc:
                log.warning(
                    "Precheck retry skipped — detection lookup failed",
                    event_id=frigate_event,
                    error=str(exc),
                )
                return
            if existing is None:
                log.debug(
                    "Precheck retry skipped — detection no longer exists",
                    event_id=frigate_event,
                )
                return
            current_video_status = (getattr(existing, "video_classification_status", None) or "").strip().lower()
            if current_video_status in {"completed", "failed"}:
                log.debug(
                    "Precheck retry skipped — video classification already settled",
                    event_id=frigate_event,
                    current_status=current_video_status,
                )
                return
            log.info(
                "Running deferred precheck retry",
                event_id=frigate_event,
                retry_attempt=next_attempt,
            )
            try:
                # Re-enter the scheduler so a batch of simultaneous retries cannot
                # bypass concurrency, live-work priority or the task watchdog.
                if manual_requested:
                    self._manual_requested_ids.add(frigate_event)
                outcome = await self.queue_classification(
                    frigate_event,
                    camera,
                    skip_delay=True,
                    fallback_to_snapshot=fallback_to_snapshot,
                    source=source,
                    precheck_retry_attempt=next_attempt,
                )
                if outcome not in {"queued", "duplicate"}:
                    self._manual_requested_ids.discard(frigate_event)
                    reason = "video_circuit_open" if outcome == "blocked" else "video_queue_full"
                    await self._update_status(frigate_event, "failed", error=reason, broadcast=True)
                    await self._broadcast_reclassification_completed(frigate_event, [], outcome="failed", reason=reason)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.error(
                    "Deferred precheck retry failed",
                    event_id=frigate_event,
                    error=str(exc),
                    exc_info=True,
                )

        task = create_background_task(
            _delayed_retry(),
            name=f"video_classifier_retry:{frigate_event}",
        )
        self._track_retry_task(
            frigate_event,
            task,
            self._precheck_retry_tasks,
            source=source,
            phase="waiting_for_clip",
            manual_requested=manual_requested,
        )

    async def _auto_delete_if_missing(self, frigate_event: str, error: str):
        """Apply the configured missing-upstream policy when Frigate has lost the event or clip.

        The policy can delete the record, so only ``MISSING_UPSTREAM_MEDIA_ERRORS`` count:
        a local decode, read or worker failure is not evidence that Frigate lost anything
        (#1096). A record the owner added by hand never came from Frigate, so it never
        qualifies either.
        """
        if not settings.maintenance.auto_delete_missing_clips:
            return
        if error not in MISSING_UPSTREAM_MEDIA_ERRORS or frigate_event.startswith("manual_"):
            return

        try:
            async with get_db() as db:
                repo = DetectionRepository(db)
                await apply_missing_policy(
                    repo=repo,
                    frigate_event=frigate_event,
                    error=error,
                    source="auto_video_classifier",
                    media_kind="clip",
                    broadcast_delete=True,
                )
        except Exception as e:
            log.error("Failed to apply missing clip policy", event_id=frigate_event, error=str(e))

    @staticmethod
    async def _load_detection_for_notification(frigate_event: str) -> object | None:
        try:
            async with get_db() as db:
                return await DetectionRepository(db).get_by_frigate_event(frigate_event)
        except Exception:
            return None

    @staticmethod
    async def _resolve_notification_display_name(frigate_event: str) -> str | None:
        """Read the saved detection and resolve its notification-localized display name."""
        detection = await AutoVideoClassifierService._load_detection_for_notification(frigate_event)
        return await resolve_notification_display_name(detection, db_factory=get_db)

    @staticmethod
    async def _broadcast_reclassification_completed(
        frigate_event: str,
        results: list,
        *,
        outcome: Literal["success", "no_result", "failed"],
        reason: str | None = None,
        diagnostics: dict | None = None,
        photo_outcome: str | None = None,
        display_name: str | None = None,
        detection: object | None = None,
    ) -> None:
        """Publish an explicit terminal result for progress and notification clients."""
        named_results = await with_label_names(results)
        data: dict = {
            "event_id": frigate_event,
            "results": named_results,
            "outcome": outcome,
        }
        if photo_outcome:
            data["photo_outcome"] = photo_outcome
        if reason:
            data["reason"] = reason
        if diagnostics:
            data["diagnostics"] = diagnostics
        if display_name:
            data["display_name"] = display_name
        if detection is not None:
            display_name_names = await resolve_detection_label_names(
                detection,
                named_results=named_results,
                db_factory=get_db,
            )
            if display_name_names:
                data["display_name_names"] = display_name_names
        await broadcaster.broadcast({"type": "reclassification_completed", "data": data})

    async def _update_status(
        self,
        frigate_event: str,
        status: str,
        error: Optional[str] = None,
        diagnostics: Optional[dict] = None,
        broadcast: bool = False,
        *,
        origin: VideoJobOrigin | None = None,
    ) -> bool:
        """Update video classification status in DB."""
        async with get_db() as db:
            repo = DetectionRepository(db)
            updated = await repo.update_video_status(
                frigate_event,
                status,
                error=error,
                diagnostics=diagnostics,
                **({"origin": origin} if origin is not None else {}),
            )
            await video_classification_waiter.publish(frigate_event, status, error=error)
            if broadcast:
                det = await repo.get_by_frigate_event(frigate_event)
                if det:
                    public_species = user_facing_species_fields(
                        display_name=det.display_name,
                        category_name=det.category_name,
                        scientific_name=det.scientific_name,
                        common_name=det.common_name,
                        taxa_id=det.taxa_id,
                    )
                    await broadcaster.broadcast(
                        {
                            "type": "detection_updated",
                            "data": {
                                "frigate_event": frigate_event,
                                "display_name": public_species["display_name"],
                                "category_name": public_species["category_name"],
                                "score": det.score,
                                "timestamp": serialize_api_datetime(det.detection_time),
                                "camera": det.camera_name,
                                "is_hidden": det.is_hidden,
                                "held_for_review": det.held_for_review,
                                "is_favorite": det.is_favorite,
                                "frigate_score": det.frigate_score,
                                "sub_label": det.sub_label,
                                "manual_tagged": det.manual_tagged,
                                "audio_confirmed": det.audio_confirmed,
                                "audio_species": det.audio_species,
                                "audio_score": det.audio_score,
                                "temperature": det.temperature,
                                "weather_condition": det.weather_condition,
                                "weather_cloud_cover": det.weather_cloud_cover,
                                "weather_wind_speed": det.weather_wind_speed,
                                "weather_wind_direction": det.weather_wind_direction,
                                "weather_precipitation": det.weather_precipitation,
                                "weather_rain": det.weather_rain,
                                "weather_snowfall": det.weather_snowfall,
                                "illuminance_lux": det.illuminance_lux,
                                "scientific_name": public_species["scientific_name"],
                                "common_name": public_species["common_name"],
                                "taxa_id": public_species["taxa_id"],
                                "video_classification_score": det.video_classification_score,
                                "video_classification_label": det.video_classification_label,
                                "video_classification_status": det.video_classification_status,
                                "video_classification_error": det.video_classification_error,
                                "video_classification_diagnostics": det.video_classification_diagnostics,
                                "video_classification_provider": det.video_classification_provider,
                                "video_classification_backend": det.video_classification_backend,
                                "video_classification_input_source": det.video_classification_input_source,
                                "video_classification_timestamp": serialize_api_datetime(
                                    det.video_classification_timestamp
                                ),
                            },
                        }
                    )
            if updated and status in {"processing", "failed", "skipped", "cancelled"}:
                from app.services.capture_diagnostics_service import capture_diagnostics_service

                step_status = "info" if status == "processing" else ("error" if status == "failed" else "skipped")
                await capture_diagnostics_service.record_step(
                    "bird",
                    frigate_event,
                    stage="video",
                    status=step_status,
                    title=f"Video classification {status}",
                    summary=error or f"Status transitioned to {status}",
                    data={
                        "status": status,
                        "error": error,
                        "origin": origin,
                        "diagnostics": diagnostics,
                    },
                    db=db,
                )
            return updated

    async def _persist_video_top_frames(
        self,
        frigate_event: str,
        frame_scores: list[dict],
        clip_variant: str,
        *,
        snapshot_evidence: dict | None = None,
    ) -> None:
        """Persist top-N video-analysis frames for HQ snapshot reuse."""
        try:
            top_frames = rank_video_top_frames(
                frame_scores,
                limit=_VIDEO_TOP_FRAMES_LIMIT,
                clip_variant=clip_variant,
            )
            evidence = (snapshot_evidence or {}).get("_video_snapshot_evidence")
            if isinstance(evidence, dict) and type(evidence.get("frame_index")) is int:
                frame_index = evidence["frame_index"]
                preferred = {
                    "frame_index": frame_index,
                    "frame_offset_seconds": evidence.get("frame_offset_seconds"),
                    "frame_score": evidence["score"],
                    "top_score": evidence["score"],
                    "top_label": snapshot_evidence.get("label"),
                    "clip_variant": clip_variant,
                }
                top_frames = [preferred] + [frame for frame in top_frames if frame["frame_index"] != frame_index]
                top_frames = [
                    {**frame, "rank": rank} for rank, frame in enumerate(top_frames[:_VIDEO_TOP_FRAMES_LIMIT], 1)
                ]
            async with get_db() as db:
                await DetectionRepository(db).replace_video_top_frames(frigate_event, top_frames)
        except Exception as e:
            log.warning("Failed to persist video top frames", event_id=frigate_event, error=str(e))

    async def _save_results(
        self,
        frigate_event: str,
        result: dict,
        *,
        video_diagnostics: dict | None = None,
        manual_tagged: bool = False,
        publish_completion: bool = True,
        compare_snapshot: bool = True,
    ) -> bool | None | NonBirdSaveRejection:
        """Save final results via DetectionService to handle intelligent overrides."""
        from app.services.detection_service import (
            UNKNOWN_REQUEST_IDENTITY,
            DetectionService,
            NonBirdSaveRejection,
        )

        svc = DetectionService(self._classifier)

        usable_result = await svc.apply_video_result(
            frigate_event=frigate_event,
            video_label=result["label"],
            video_score=result["score"],
            video_index=result["index"],
            video_provider=result.get("inference_provider"),
            video_backend=result.get("inference_backend"),
            video_model_id=result.get("model_id"),
            video_model_sha256=result.get("model_sha256"),
            video_input_source=result.get("input_source"),
            input_evidence=classification_evidence(result),
            **({"admission_candidates": result["admission_candidates"]} if result.get("admission_candidates") else {}),
            video_diagnostics=video_diagnostics,
            video_consensus_evidence=result if compare_snapshot else None,
            manual_tagged=manual_tagged,
            compare_snapshot=compare_snapshot,
            requested_for=self._manual_request_identities.get(frigate_event, UNKNOWN_REQUEST_IDENTITY),
        )
        if publish_completion:
            await video_classification_waiter.publish(
                frigate_event,
                "completed",
                label=result.get("label")
                if usable_result and not should_hide_species_label(result.get("label"))
                else None,
                score=result.get("score") if usable_result else None,
                error=None,
            )
        from app.services.capture_diagnostics_service import capture_diagnostics_service

        is_veto = isinstance(usable_result, NonBirdSaveRejection) or usable_result is False
        duration_ms = None
        if isinstance(video_diagnostics, dict):
            raw_dur = video_diagnostics.get("duration_ms") or video_diagnostics.get("inference_ms")
            if isinstance(raw_dur, (int, float)) and raw_dur >= 0:
                duration_ms = float(raw_dur)
        await capture_diagnostics_service.record_step(
            "bird",
            frigate_event,
            stage="video",
            status="veto" if is_veto else "ok",
            title="Video classification completed",
            summary=f"{result.get('label')} ({round(float(result.get('score') or 0.0) * 100, 1)}%)",
            duration_ms=duration_ms,
            data={
                "label": result.get("label"),
                "score": result.get("score"),
                "provider": result.get("inference_provider"),
                "backend": result.get("inference_backend"),
                "model_id": result.get("model_id"),
                "input_source": result.get("input_source"),
                "frames_analyzed": (
                    video_diagnostics.get("frames_analyzed") if isinstance(video_diagnostics, dict) else None
                ),
                "owner_requested": manual_tagged,
                "accepted": bool(usable_result) and not isinstance(usable_result, NonBirdSaveRejection),
            },
        )
        return usable_result
        # _record_success is already called on completion in _process_event.

    async def _complete_nonbird_result(self, frigate_event: str) -> None:
        await video_classification_waiter.publish(
            frigate_event,
            "completed",
            label=None,
            score=None,
            error=None,
        )
        await self._broadcast_reclassification_completed(
            frigate_event,
            [],
            outcome="no_result",
            reason="non_bird",
        )

    async def _classify_from_snapshot(
        self,
        frigate_event: str,
        camera: str,
        *,
        event_data: dict | None = None,
        manual_tagged: bool = False,
        photo_outcome: str | None = None,
        snapshot_input: tuple[bytes | None, ClassificationInputProvenance] | None = None,
    ) -> str | None:
        """Fallback path for queued user-initiated analysis when Frigate clips are no longer retained."""
        snapshot_data, provenance = (
            snapshot_input
            if snapshot_input is not None
            else await load_snapshot_classification_input(
                frigate_event,
                event_data=event_data,
                media_cache_service=media_cache,
                frigate_client_service=frigate_client,
            )
        )

        async def settle_photo() -> str:
            return (
                photo_outcome
                if photo_outcome is not None
                else await reconcile_snapshot_identity(frigate_event, automatic=not manual_tagged)
            )

        if not snapshot_data:
            photo_outcome = await settle_photo()
            await self._update_status(frigate_event, "failed", error="snapshot_fetch_failed", broadcast=True)
            await self._broadcast_reclassification_completed(
                frigate_event,
                [],
                outcome="failed",
                reason="snapshot_fetch_failed",
                photo_outcome=photo_outcome,
            )
            return "snapshot_fetch_failed"

        await self._update_status(frigate_event, "processing", error=None, broadcast=False)
        image = await asyncio.to_thread(decode_image_bytes, snapshot_data)
        results: list[dict] = []
        input_context = build_snapshot_classification_input_context(
            event_id=frigate_event,
            event_data=event_data,
            provenance=provenance,
            snapshot_data=snapshot_data,
        )
        last_unavailable_error: str | None = None
        for attempt in range(1, SNAPSHOT_FALLBACK_MAX_ATTEMPTS + 1):
            try:
                results = await self._classifier.classify_async_background(
                    image,
                    camera_name=camera,
                    input_context=input_context,
                    queue_timeout_seconds=SNAPSHOT_FALLBACK_BACKGROUND_IMAGE_ADMISSION_TIMEOUT_SECONDS,
                )
                last_unavailable_error = None
                break
            except BackgroundImageClassificationUnavailableError as exc:
                last_unavailable_error = str(exc) or "background_image_unavailable"
                if attempt >= SNAPSHOT_FALLBACK_MAX_ATTEMPTS:
                    break
                backoff_seconds = min(0.5 * attempt, 1.5)
                log.info(
                    "Snapshot fallback classification delayed by background image pressure; retrying",
                    event_id=frigate_event,
                    attempt=attempt,
                    max_attempts=SNAPSHOT_FALLBACK_MAX_ATTEMPTS,
                    retry_in_seconds=backoff_seconds,
                    error=last_unavailable_error,
                )
                await asyncio.sleep(backoff_seconds)

        if last_unavailable_error is not None:
            photo_outcome = await settle_photo()
            # A repeated "lease expired" here is another strong signal that
            # OpenVINO Intel GPU inference is stuck — usually because the
            # orphaned video-inference thread from the preceding video_timeout
            # is still holding the GPU. Feed it into the shared fallback so
            # the next batch items swap to CPU instead of stacking more
            # orphaned work (issue #33).
            if last_unavailable_error == "background_image_lease_expired":
                signal_fn = getattr(self._classifier, "register_gpu_unhealthy_signal", None)
                if callable(signal_fn):
                    try:
                        signal_fn("snapshot_fallback_lease_expired", event_id=frigate_event)
                    except Exception:
                        pass
            self._record_diagnostic(
                frigate_event,
                reason_code=last_unavailable_error,
                message="Snapshot fallback classification could not acquire background image capacity",
                severity="warning",
                context={"attempts": SNAPSHOT_FALLBACK_MAX_ATTEMPTS},
            )
            await self._update_status(frigate_event, "failed", error=last_unavailable_error, broadcast=True)
            await self._broadcast_reclassification_completed(
                frigate_event,
                [],
                outcome="failed",
                reason=last_unavailable_error,
                photo_outcome=photo_outcome,
            )
            return last_unavailable_error

        if not results:
            photo_outcome = await settle_photo()
            await self._update_status(frigate_event, "failed", error="snapshot_no_results", broadcast=True)
            await self._broadcast_reclassification_completed(
                frigate_event,
                [],
                outcome="no_result",
                reason="snapshot_no_results",
                photo_outcome=photo_outcome,
            )
            return "snapshot_no_results"

        from app.services.detection_service import DetectionService

        svc = DetectionService(self._classifier)
        selection = (
            svc.select_manual_reclassification(results, frigate_event)
            if manual_tagged
            else svc.select_usable_classification(results, frigate_event)
        )
        top, reason = selection
        if not top:
            photo_outcome = await settle_photo()
            await self._update_status(
                frigate_event, "failed", error=reason or "snapshot_no_usable_result", broadcast=True
            )
            await self._broadcast_reclassification_completed(
                frigate_event,
                [],
                outcome="no_result",
                reason=reason or "snapshot_no_usable_result",
                photo_outcome=photo_outcome,
            )
            return reason or "snapshot_no_usable_result"
        if not manual_tagged and await self._crops_dispute_hq_whole_frame(frigate_event, provenance, top):
            photo_outcome = await settle_photo()
            await self._update_status(frigate_event, "failed", error="snapshot_no_usable_result", broadcast=True)
            await self._broadcast_reclassification_completed(
                frigate_event,
                [],
                outcome="no_result",
                reason="snapshot_no_usable_result",
                photo_outcome=photo_outcome,
            )
            return "snapshot_no_usable_result"
        top_with_provenance = attach_classification_provenance(
            top,
            input_source=provenance.input_source,
            model_id=_active_model_id_or_none(),
        )
        usable_result = await self._save_results(
            frigate_event,
            top_with_provenance,
            manual_tagged=manual_tagged,
            publish_completion=False,
            compare_snapshot=False,
        )
        from app.services.detection_service import NonBirdSaveRejection

        if isinstance(usable_result, NonBirdSaveRejection):
            await self._complete_nonbird_result(frigate_event)
            return None
        photo_outcome = await reconcile_snapshot_identity(frigate_event, automatic=not manual_tagged)
        await video_classification_waiter.publish(
            frigate_event,
            "completed",
            label=top.get("label") if usable_result and not should_hide_species_label(top.get("label")) else None,
            score=top.get("score") if usable_result else None,
            error=None,
        )
        detection = await self._load_detection_for_notification(frigate_event)
        display_name = await resolve_notification_display_name(detection, db_factory=get_db)
        await self._broadcast_reclassification_completed(
            frigate_event,
            chosen_first(top, results),
            outcome="success",
            photo_outcome=photo_outcome,
            display_name=display_name,
            detection=detection,
        )
        log.info(
            "Snapshot fallback classification completed",
            event_id=frigate_event,
            label=top["label"],
            score=top["score"],
        )
        return None

    async def _crops_dispute_hq_whole_frame(
        self, frigate_event: str, provenance: ClassificationInputProvenance, top: dict
    ) -> bool:
        """Whether the photo is an HQ whole frame whose species every crop of the visit disputes.

        HQ may display a whole frame when no crop is trusted enough to be the photo. That choice
        is about the picture; it must not let an automatic re-read of the whole frame rename the
        bird, or re-confirm a name, against crops of the same visit.
        """
        if provenance.is_cropped or provenance.input_source not in _HQ_WHOLE_FRAME_SNAPSHOT_SOURCES:
            return False
        async with get_db() as db:
            candidates = await DetectionRepository(db).list_snapshot_candidates(frigate_event)
        crop_labels = crop_labels_disputing_full_frame([top.get("label")], candidates)
        if not crop_labels:
            return False
        log.info(
            "Snapshot fallback result not applied: crops of the visit name a different species than the whole frame",
            event_id=frigate_event,
            input_source=provenance.input_source,
            label=top.get("label"),
            score=top.get("score"),
            crop_labels=crop_labels,
        )
        self._record_diagnostic(
            frigate_event,
            reason_code="snapshot_whole_frame_disputed_by_crops",
            message="Snapshot fallback kept the existing identification because the visit's crops name another species",
            severity="info",
            context={"input_source": provenance.input_source, "label": top.get("label"), "crop_labels": crop_labels},
        )
        return True

    @staticmethod
    async def _broadcast_snapshot_fallback(
        frigate_event: str,
        *,
        reason: str,
        jitter: bool = False,
    ) -> None:
        """Expose a video-to-snapshot downgrade and optionally stagger bulk work."""
        await broadcaster.broadcast(
            {
                "type": "reclassification_strategy_changed",
                "data": {
                    "event_id": frigate_event,
                    "from": "video",
                    "to": "snapshot",
                    "reason": reason,
                },
            }
        )
        from app.services.capture_diagnostics_service import capture_diagnostics_service

        await capture_diagnostics_service.record_step(
            "bird",
            frigate_event,
            stage="video",
            status="fallback",
            title="Video classification fell back to snapshot",
            summary=f"Reason: {reason}",
            data={"from": "video", "to": "snapshot", "reason": reason},
        )
        if jitter:
            # Bulk recovery can make many retained-clip misses converge on the
            # single background-image admission slot at once.
            await asyncio.sleep(random.uniform(0.0, 0.5))


# Global singleton
auto_video_classifier = AutoVideoClassifierService()
