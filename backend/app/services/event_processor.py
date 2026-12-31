import json
import asyncio
import inspect
import time
import os
import structlog
from collections import Counter, deque
from datetime import datetime, timezone
from collections.abc import Awaitable, Callable, Mapping
from typing import Optional, Dict, Any, Tuple
from types import SimpleNamespace
from io import BytesIO
from PIL import Image

from app.config import settings
from app.services.classification_admission import ClassificationLeaseExpiredError
from app.services.classification_input_provenance import (
    build_snapshot_classification_input_context,
    cached_snapshot_input_provenance,
    frigate_snapshot_input_provenance,
)
from app.services.classifier_service import (  # type: ignore[attr-defined]
    CLASSIFIER_LIVE_IMAGE_ADMISSION_TIMEOUT_SECONDS,
    ClassifierService,
    LiveImageClassificationOverloadedError,
    resolve_live_classifier,
)
from app.services.held_species import names_a_waiting_capture
from app.services.high_quality_snapshot_service import high_quality_snapshot_service
from app.services.live_classification_deadlines import live_classification_timeout
from app.services.media_cache import media_cache
from app.services.frigate_client import frigate_client
from app.services.detection_service import DetectionService, NonBirdSaveRejection
from app.services.audio.audio_service import audio_service
from app.services.weather_service import weather_service
from app.services.ha_weather import illuminance_at_detection
from app.services.notification_orchestrator import NotificationOrchestrator
from app.services.notification_dispatcher import notification_dispatcher
from app.services.taxonomy.taxonomy_service import taxonomy_service
from app.services.error_diagnostics import error_diagnostics_history
from app.services.full_visit_clip_service import full_visit_clip_service
from app.services.mqtt_service import mqtt_service
from app.utils.frigate import is_ingest_label, parse_sub_label

# Backward-compat for tests that patch event_processor.notification_service
from app.services.notification_service import notification_service  # noqa: F401
from app.database import durable_work, get_db
from app.services.recording_snapshot_input import read_recording_snapshot, recording_frame_time
from app.utils.tasks import create_background_task
from app.repositories.detection_repository import DetectionRepository

log = structlog.get_logger()


def decode_image_bytes(contents: bytes) -> Image.Image:
    image = Image.open(BytesIO(contents))
    image.load()
    return image


FALSE_POSITIVE_TOMBSTONE_TTL_SECONDS = 600.0
# A classification that reached the filter and was rejected is a decision, not a
# failed ingest. Remembering that decision keeps the terminal `end` recovery from
# reclassifying an event whose snapshot Frigate has already discarded.
CLASSIFICATION_DECIDED_TOMBSTONE_TTL_SECONDS = 600.0
UPDATE_RECOVERY_RETRY_SECONDS = 5.0
EVENT_STAGE_TIMEOUT_CLASSIFY_SECONDS = max(1.0, float(os.getenv("EVENT_STAGE_TIMEOUT_CLASSIFY_SECONDS", "60")))
EVENT_STAGE_TIMEOUT_CONTEXT_SECONDS = max(0.5, float(os.getenv("EVENT_STAGE_TIMEOUT_CONTEXT_SECONDS", "6")))
EVENT_STAGE_TIMEOUT_AUDIO_CORRELATE_SECONDS = max(
    0.5, float(os.getenv("EVENT_STAGE_TIMEOUT_AUDIO_CORRELATE_SECONDS", "4"))
)
EVENT_STAGE_TIMEOUT_SAVE_AND_NOTIFY_SECONDS = max(
    1.0, float(os.getenv("EVENT_STAGE_TIMEOUT_SAVE_AND_NOTIFY_SECONDS", "6"))
)
EVENT_TAXONOMY_LOOKUP_TIMEOUT_SECONDS = max(0.25, float(os.getenv("EVENT_TAXONOMY_LOOKUP_TIMEOUT_SECONDS", "2")))
EVENT_PIPELINE_RECOVERY_WINDOW_SECONDS = max(1.0, float(os.getenv("EVENT_PIPELINE_RECOVERY_WINDOW_SECONDS", "300")))
LIVE_EVENT_STALE_SECONDS = max(1.0, float(settings.classification.live_event_stale_drop_seconds))
LIVE_EVENT_QUEUE_TIMEOUT_CAP_SECONDS = max(
    CLASSIFIER_LIVE_IMAGE_ADMISSION_TIMEOUT_SECONDS,
    float(
        os.getenv(
            "LIVE_EVENT_QUEUE_TIMEOUT_CAP_SECONDS",
            "6.0",
        )
    ),
)
LIVE_EVENT_PRESSURE_QUEUE_TIMEOUT_CAP_SECONDS = max(
    LIVE_EVENT_QUEUE_TIMEOUT_CAP_SECONDS,
    float(
        os.getenv(
            "LIVE_EVENT_PRESSURE_QUEUE_TIMEOUT_CAP_SECONDS",
            "15.0",
        )
    ),
)
EVENT_SNAPSHOT_UNAVAILABLE_RETRY_DELAY_SECONDS = max(
    0.5,
    float(os.getenv("EVENT_SNAPSHOT_UNAVAILABLE_RETRY_DELAY_SECONDS", "2.0")),
)
EVENT_SNAPSHOT_RECOVERY_EXTRA_RETRIES = max(
    0,
    int(os.getenv("EVENT_SNAPSHOT_RECOVERY_EXTRA_RETRIES", "5")),
)
# Short window around the detection start used to pull a classification frame from
# Frigate's continuous recording when no snapshot/thumbnail is available.
# Frigate serves a recording frame only once its stretch of recording is written: 11 to 13 seconds
# after the moment on a live install. A live event identified from the recording frame waits this
# long by default; owners can choose a different initial delay in settings.
RECORDING_FRAME_READY_SECONDS = max(1.0, float(os.getenv("RECORDING_FRAME_READY_SECONDS", "12")))
# The legacy total deadline minus readiness determines the bounded retry grace
# after the first read, independently of the owner's initial delay.
RECORDING_FRAME_DEADLINE_SECONDS = max(
    RECORDING_FRAME_READY_SECONDS, float(os.getenv("RECORDING_FRAME_DEADLINE_SECONDS", "30"))
)
# A camera whose recording frames did not arrive by the deadline (no recording, or recording off)
# is identified at once for this long, so its detections are not delayed for nothing.
RECORDING_FRAME_CAMERA_COOLDOWN_SECONDS = 600.0
RECORDING_FRAME_FALLBACK_BEFORE_SECONDS = max(0, int(os.getenv("RECORDING_FRAME_FALLBACK_BEFORE_SECONDS", "2")))
RECORDING_FRAME_FALLBACK_AFTER_SECONDS = max(1, int(os.getenv("RECORDING_FRAME_FALLBACK_AFTER_SECONDS", "8")))
_CLASSIFY_SNAPSHOT_OVERLOADED = object()
_CLASSIFY_SNAPSHOT_TIMED_OUT = object()


class EventData:
    """Data class to hold parsed event information."""

    def __init__(self, data: Dict[str, Any]):
        self.type: str = data.get("type")
        after = data.get("after", {})
        self.frigate_event: str = after.get("id", "unknown")
        self.camera: str = after.get("camera")
        self.label: str = after.get("label")
        self.start_time_ts: float = after.get("start_time", 0.0)
        self.end_time_known: bool = "end_time" in after
        self.end_time_ts: Optional[float] = after.get("end_time")
        self.received_at_ts: float = float(data.get("__received_at_ts") or time.time())
        # Set on the second pass of an event that waited for its recording frame to be written.
        self.recording_wait_done: bool = bool(data.get("__recording_wait_done"))
        parsed_sub_label = parse_sub_label(after.get("sub_label"))
        self.sub_label: Optional[str] = parsed_sub_label.label
        self.sub_label_score: Optional[float] = parsed_sub_label.score
        self.frigate_score: Optional[float] = after.get("top_score")
        self.data: Dict[str, Any] = after.get("data") if isinstance(after.get("data"), dict) else {}
        self.snapshot: Dict[str, Any] = after.get("snapshot") if isinstance(after.get("snapshot"), dict) else {}
        self.box = after.get("box")
        self.region = after.get("region")
        self.path_data = after.get("path_data")
        self.position_changes = after.get("position_changes")
        self.has_snapshot = after.get("has_snapshot")
        self.has_clip = after.get("has_clip")
        self.is_false_positive: bool = after.get("false_positive", False)

        if self.frigate_score is None and "data" in after:
            self.frigate_score = after["data"].get("top_score")
        # Create timezone-aware datetime (Frigate timestamps are in UTC)
        self.detection_dt: datetime = datetime.fromtimestamp(self.start_time_ts, tz=timezone.utc)

    def snapshot_context(self) -> Dict[str, Any]:
        """Return the bounded Frigate state needed for later crop recovery."""
        payload = dict(self.data)
        for key in ("box", "region", "path_data"):
            value = getattr(self, key, None)
            if key not in payload and value is not None:
                payload[key] = value
        context: Dict[str, Any] = {
            "start_time": self.start_time_ts,
            "data": payload,
        }
        if self.end_time_known:
            context["end_time"] = self.end_time_ts
        if self.snapshot:
            context["snapshot"] = self.snapshot
        for key in ("position_changes", "has_snapshot", "has_clip"):
            value = getattr(self, key, None)
            if value is not None:
                context[key] = value
        return context

    def not_retained_by_frigate(self) -> bool:
        """Whether Frigate's final event state says no durable media was kept."""
        return bool(
            self.end_time_known
            and self.end_time_ts is not None
            and isinstance(self.position_changes, int)
            and not isinstance(self.position_changes, bool)
            and self.position_changes == 0
            and self.has_snapshot is False
            and self.has_clip is False
        )


DROP_FAULT_SEVERITIES = frozenset({"warning", "error"})

_DROP_ERROR_REASONS = frozenset(
    {"classify_snapshot_unavailable", "classify_snapshot_timeout", "save_and_notify_failed"}
)

# Work held back on purpose that cannot cost a visit by itself. A retry the update
# cooldown pauses leaves the end event its own recovery attempt, whose failure is
# recorded under its own reason. A follow-up to an event Frigate called a false
# positive repeats Frigate's decision. Nest mode is the owner's setting, and the
# same species was already saved on that camera inside its window.
_DROP_HELD_BACK_REASONS = frozenset({"update_recovery_cooldown", "false_positive_tombstone_active", "nest_mode_dedupe"})


def drop_reason_severity(reason: str) -> str:
    """Classify why an event was dropped.

    `info` is the pipeline working: expected, config-driven filtering (low
    confidence, blocked labels and species), and work it held back on purpose
    when a later step still gets its chance. It must never be counted as a
    fault: a feeder that rejects a blurry rabbit is healthy. `warning` and
    `error` are real faults that cost the user a detection.
    """
    reason_key = str(reason or "unknown")
    if reason_key.startswith("filter_") or reason_key in _DROP_HELD_BACK_REASONS:
        return "info"
    if reason_key in _DROP_ERROR_REASONS:
        return "error"
    return "warning"


# Frigate keeps no snapshot for a bird that only flies past, so an occasional miss is ordinary
# and not by itself a reason to call the system Degraded. These thresholds say when misses are
# common enough to need the owner: a meaningful sample, several misses, and a material share.
SNAPSHOT_MISS_REASONS = ("classify_snapshot_unavailable", "classify_snapshot_timeout")
SNAPSHOT_MISSES_MIN_STARTED = 20
SNAPSHOT_MISSES_MIN_DROPPED = 5
SNAPSHOT_MISSES_MIN_RATE = 0.15


def snapshot_misses_common(started_events: int, drop_reasons: Mapping[str, int]) -> bool:
    """Whether Frigate has had no snapshot for enough started events to need the owner."""
    dropped = sum(int(drop_reasons.get(reason, 0)) for reason in SNAPSHOT_MISS_REASONS)
    return (
        started_events >= SNAPSHOT_MISSES_MIN_STARTED
        and dropped >= SNAPSHOT_MISSES_MIN_DROPPED
        and dropped / started_events >= SNAPSHOT_MISSES_MIN_RATE
    )


class EventProcessor:
    def __init__(self, classifier: ClassifierService | None = None):
        # `classifier` is a starting reference. The `classifier` property
        # re-resolves against the singleton on every access so a settings-driven
        # reload (which replaces the singleton) doesn't leave us holding a
        # closed ClassifierService (issue #50). Tests that inject a MagicMock
        # via the constructor keep working because resolve_live_classifier()
        # leaves non-ClassifierService references untouched.
        self._classifier_ref: ClassifierService | None = classifier
        self.detection_service = DetectionService(self.classifier)
        self.notification_orchestrator = NotificationOrchestrator()
        self._false_positive_tombstones: dict[str, float] = {}
        self._classification_decided_tombstones: dict[str, float] = {}
        self._update_recovery_attempts: dict[str, float] = {}
        # Events waiting for their recording frame: the background task, and an `end` that arrived
        # meanwhile, replayed once the event has been identified.
        self._recording_waits: dict[str, dict[str, Any]] = {}
        self._recording_unavailable_until: dict[str, float] = {}
        self._sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep
        self._started_events = 0
        self._completed_events = 0
        self._dropped_events = 0
        self._stage_timeouts: Counter[str] = Counter()
        self._stage_failures: Counter[str] = Counter()
        self._stage_fallbacks: Counter[str] = Counter()
        # Events Frigate announced and then kept no snapshot for: expected, so counted rather than warned.
        self._snapshot_not_found_events = 0
        self._drop_reasons: Counter[str] = Counter()
        self._recent_outcomes: deque[dict[str, Any]] = deque(maxlen=50)
        self._last_stage_timeout: dict[str, Any] | None = None
        self._last_stage_failure: dict[str, Any] | None = None
        self._last_drop: dict[str, Any] | None = None
        self._last_completed: dict[str, Any] | None = None
        self._last_critical_failure_monotonic: float | None = None
        self._last_critical_failure: dict[str, Any] | None = None
        self._active_live_event_keys: set[str] = set()

    def _passes_label_gate(self, event) -> bool:
        """Only configured Frigate labels enter the pipeline (#252)."""
        return is_ingest_label(event.label, settings.frigate.ingest_labels)

    @property
    def classifier(self) -> ClassifierService:
        refreshed = resolve_live_classifier(self._classifier_ref)
        if refreshed is not self._classifier_ref:
            self._classifier_ref = refreshed
        return refreshed

    def _utc_now(self) -> str:
        return datetime.now(timezone.utc).isoformat()

    def _is_critical_stage(self, stage: str) -> bool:
        return stage in {"classify_snapshot", "save_and_notify"}

    def _record_critical_failure(self, stage: str, event_id: str, kind: str, **details: Any) -> None:
        if not self._is_critical_stage(stage):
            return
        payload = {
            "event_id": event_id,
            "stage": stage,
            "kind": kind,
            "timestamp": self._utc_now(),
        }
        payload.update(details)
        self._last_critical_failure_monotonic = time.monotonic()
        self._last_critical_failure = payload

    def _critical_failure_active(self) -> bool:
        if self._last_critical_failure_monotonic is None:
            return False
        age = time.monotonic() - self._last_critical_failure_monotonic
        return age < EVENT_PIPELINE_RECOVERY_WINDOW_SECONDS

    def _has_historical_critical_failure(self) -> bool:
        return self._last_critical_failure_monotonic is not None

    def _record_recent_outcome(self, event_id: str, outcome: str, **details: Any) -> None:
        payload = {
            "event_id": event_id,
            "outcome": outcome,
            "timestamp": self._utc_now(),
        }
        payload.update(details)
        self._recent_outcomes.append(payload)

    def _record_drop(self, event_id: str, reason: str, **details: Any) -> None:
        reason_key = str(reason or "unknown")
        self._dropped_events += 1
        self._drop_reasons[reason_key] += 1
        payload = {
            "event_id": event_id,
            "reason": reason_key,
            "timestamp": self._utc_now(),
        }
        payload.update(details)
        self._last_drop = payload
        severity = drop_reason_severity(reason_key)
        error_diagnostics_history.record(
            source="event_pipeline",
            component="event_processor",
            stage=str(details.get("stage", "") or "") or None,
            reason_code=f"drop_{reason_key}",
            message=f"Dropped event due to {reason_key}",
            severity=severity,
            event_id=event_id,
            context=dict(details) if details else None,
        )
        self._record_recent_outcome(event_id, "dropped", reason=reason_key, severity=severity, **details)

    def _record_completed(self, event_id: str, duration_ms: float) -> None:
        self._completed_events += 1
        payload = {
            "event_id": event_id,
            "duration_ms": round(duration_ms, 1),
            "timestamp": self._utc_now(),
        }
        self._last_completed = payload
        self._record_recent_outcome(event_id, "completed", duration_ms=round(duration_ms, 1))

    def _record_stage_timeout(self, stage: str, event_id: str, timeout_seconds: float) -> None:
        self._stage_timeouts[stage] += 1
        payload = {
            "event_id": event_id,
            "stage": stage,
            "timeout_seconds": timeout_seconds,
            "timestamp": self._utc_now(),
        }
        self._last_stage_timeout = payload
        self._record_critical_failure(stage, event_id, "timeout", timeout_seconds=timeout_seconds)
        error_diagnostics_history.record(
            source="event_pipeline",
            component="event_processor",
            stage=stage,
            reason_code="stage_timeout",
            message=f"Stage {stage} timed out after {timeout_seconds}s",
            severity="error",
            event_id=event_id,
            context={"timeout_seconds": timeout_seconds, "error_type": "TimeoutError", "stage": stage},
        )
        self._record_recent_outcome(
            event_id,
            "stage_timeout",
            stage=stage,
            timeout_seconds=timeout_seconds,
        )

    def _record_slow_save(self, event_id: str, threshold_seconds: float) -> None:
        error_diagnostics_history.record(
            source="event_pipeline",
            component="event_processor",
            stage="save_and_notify",
            reason_code="save_slow",
            message="The capture save exceeded its warning threshold.",
            severity="warning",
            event_id=event_id,
            context={"stage": "save_and_notify", "threshold_seconds": threshold_seconds},
        )
        log.warning("Detection save is still running", event_id=event_id, threshold_seconds=threshold_seconds)

    def _record_stage_failure(self, stage: str, event_id: str, error: str, error_type: str | None = None) -> None:
        self._stage_failures[stage] += 1
        error_type = error_type or "UnknownError"
        payload = {
            "event_id": event_id,
            "stage": stage,
            "error": error,
            "error_type": error_type,
            "timestamp": self._utc_now(),
        }
        self._last_stage_failure = payload
        self._record_critical_failure(stage, event_id, "failure", error=error, error_type=error_type)
        error_diagnostics_history.record(
            source="event_pipeline",
            component="event_processor",
            stage=stage,
            reason_code="stage_failure",
            message=f"Stage {stage} failed: {error}",
            severity="critical",
            event_id=event_id,
            # `error` is free text kept for the local Errors view; the telemetry health report
            # keeps only allow-listed keys, so `error_type` (the exception class) is what makes
            # a critical stage failure diagnosable in the fleet data instead of empty context.
            context={"error": error, "error_type": error_type, "stage": stage},
        )
        self._record_recent_outcome(event_id, "stage_failure", stage=stage, error=error, error_type=error_type)

    def _record_stage_fallback(self, stage: str, event_id: str) -> None:
        self._stage_fallbacks[stage] += 1
        self._record_recent_outcome(event_id, "stage_fallback", stage=stage)

    def _is_classify_snapshot_overload(self, stage: str, error: Exception) -> bool:
        if stage != "classify_snapshot":
            return False
        return isinstance(error, LiveImageClassificationOverloadedError) or str(error) == "classify_snapshot_overloaded"

    def _is_classify_snapshot_lease_expired(self, stage: str, error: Exception) -> bool:
        return stage == "classify_snapshot" and isinstance(error, ClassificationLeaseExpiredError)

    def get_status(self) -> dict[str, Any]:
        stage_timeouts = dict(self._stage_timeouts)
        stage_failures = dict(self._stage_failures)
        stage_fallbacks = dict(self._stage_fallbacks)
        drop_reasons = dict(self._drop_reasons)
        critical_failures = (
            int(stage_timeouts.get("classify_snapshot", 0))
            + int(stage_failures.get("classify_snapshot", 0))
            + int(stage_timeouts.get("save_and_notify", 0))
            + int(stage_failures.get("save_and_notify", 0))
        )
        incomplete_events = max(0, self._started_events - self._completed_events - self._dropped_events)
        expected_drop_reasons = {
            reason: count for reason, count in drop_reasons.items() if drop_reason_severity(reason) == "info"
        }
        fault_drop_reasons = {
            reason: count
            for reason, count in drop_reasons.items()
            if drop_reason_severity(reason) in DROP_FAULT_SEVERITIES
        }
        critical_failure_active = self._critical_failure_active()
        has_unresolved_post_failure_work = self._has_historical_critical_failure() and incomplete_events > 0
        return {
            "status": "degraded" if (critical_failure_active or has_unresolved_post_failure_work) else "ok",
            "started_events": self._started_events,
            "completed_events": self._completed_events,
            "dropped_events": self._dropped_events,
            "incomplete_events": incomplete_events,
            "stage_timeouts": stage_timeouts,
            "stage_failures": stage_failures,
            "stage_fallbacks": stage_fallbacks,
            "snapshot_not_found_events": self._snapshot_not_found_events,
            "drop_reasons": drop_reasons,
            "expected_drops": sum(expected_drop_reasons.values()),
            "fault_drops": sum(fault_drop_reasons.values()),
            "expected_drop_reasons": expected_drop_reasons,
            "fault_drop_reasons": fault_drop_reasons,
            "snapshot_misses_common": snapshot_misses_common(self._started_events, drop_reasons),
            "critical_failures": critical_failures,
            "last_stage_timeout": self._last_stage_timeout,
            "last_stage_failure": self._last_stage_failure,
            "last_drop": self._last_drop,
            "last_completed": self._last_completed,
            "last_critical_failure": self._last_critical_failure,
            "critical_failure_recovery_window_seconds": EVENT_PIPELINE_RECOVERY_WINDOW_SECONDS,
            "critical_failure_active": critical_failure_active,
            "has_unresolved_post_failure_work": has_unresolved_post_failure_work,
            "recent_outcomes": list(self._recent_outcomes),
            "recording_frame_waits": len(self._recording_waits),
        }

    async def _run_stage(
        self,
        *,
        event_id: str,
        stage: str,
        timeout_seconds: float,
        coro,
        fallback: Any = None,
    ) -> tuple[bool, Any]:
        slow_save_warning: asyncio.TimerHandle | None = None
        try:
            if stage == "save_and_notify":
                # MQTT writes are durable under pool pressure. Cancelling the save can
                # drop a capture or report a drop after its upsert already committed.
                slow_save_warning = asyncio.get_running_loop().call_later(
                    timeout_seconds, self._record_slow_save, event_id, timeout_seconds
                )
                return True, await coro
            if stage == "classify_snapshot":
                async with live_classification_timeout(timeout_seconds):
                    return True, await coro
            return True, await asyncio.wait_for(coro, timeout=timeout_seconds)
        except asyncio.TimeoutError:
            self._record_stage_timeout(stage, event_id, timeout_seconds)
            log.warning(
                "MQTT event stage timed out",
                event_id=event_id,
                stage=stage,
                timeout_seconds=timeout_seconds,
            )
            if stage == "classify_snapshot":
                return False, _CLASSIFY_SNAPSHOT_TIMED_OUT
            return False, fallback
        except asyncio.CancelledError:
            raise
        except Exception as e:
            if self._is_classify_snapshot_overload(stage, e):
                log.warning(
                    "MQTT event stage overloaded",
                    event_id=event_id,
                    stage=stage,
                    error=str(e),
                )
                return False, _CLASSIFY_SNAPSHOT_OVERLOADED
            if self._is_classify_snapshot_lease_expired(stage, e):
                timeout_seconds = float(getattr(e, "timeout_seconds", EVENT_STAGE_TIMEOUT_CLASSIFY_SECONDS))
                self._record_stage_timeout(stage, event_id, timeout_seconds)
                error_diagnostics_history.record(
                    source="event_pipeline",
                    component="event_processor",
                    stage=stage,
                    reason_code="classify_snapshot_lease_expired",
                    message=f"Stage {stage} classifier lease expired after {timeout_seconds}s",
                    severity="error",
                    event_id=event_id,
                    context={
                        "timeout_seconds": timeout_seconds,
                        "priority": getattr(e, "priority", None),
                        "kind": getattr(e, "kind", None),
                        "backend": getattr(e, "backend", None),
                        "provider": getattr(e, "provider", None),
                        "model_id": getattr(e, "model_id", None),
                        "execution_mode": getattr(e, "execution_mode", None),
                    },
                )
                log.warning(
                    "MQTT event stage lease expired",
                    event_id=event_id,
                    stage=stage,
                    timeout_seconds=timeout_seconds,
                )
                return False, _CLASSIFY_SNAPSHOT_TIMED_OUT
            self._record_stage_failure(stage, event_id, str(e), error_type=type(e).__name__)
            log.error(
                "MQTT event stage failed",
                event_id=event_id,
                stage=stage,
                error=str(e),
                exc_info=True,
            )
            return False, fallback
        finally:
            if slow_save_warning is not None:
                slow_save_warning.cancel()

    async def _lookup_taxonomy_aliases(self, query: str, event_id: str | None = None) -> Dict[str, Any]:
        try:
            taxonomy = await asyncio.wait_for(
                taxonomy_service.get_names(query),
                timeout=EVENT_TAXONOMY_LOOKUP_TIMEOUT_SECONDS,
            )
            if isinstance(taxonomy, dict):
                return taxonomy
        except asyncio.TimeoutError:
            log.warning(
                "Taxonomy alias lookup timed out during audio correlation",
                event_id=event_id,
                query=query,
                timeout_seconds=EVENT_TAXONOMY_LOOKUP_TIMEOUT_SECONDS,
            )
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.debug(
                "Taxonomy alias lookup failed during audio correlation",
                event_id=event_id,
                query=query,
                error=str(e),
            )
        return {}

    async def process_audio_message(self, payload: bytes):
        """Process audio detections from BirdNET-Go."""
        try:
            data = json.loads(payload)
            # Delivered once, and dropped on any exception below, exactly as a
            # Frigate event is. Wait for a connection rather than lose a heard
            # bird.
            with durable_work():
                await audio_service.add_detection(data)
        except Exception as e:
            log.error("Failed to process audio message", error=str(e))

    async def process_mqtt_message(self, payload: bytes):
        """Main entry point for processing Frigate MQTT events."""
        event_id = "unknown"
        try:
            data = json.loads(payload)
            if isinstance(data, dict):
                # Only YA-WAMF stamps when a message arrived and marks its own recording-frame replay. A
                # message that set its own time could be dropped as stale or held fresh past the live
                # deadline, and one that claimed to be a replay would skip the wait and the update cooldown.
                data["__received_at_ts"] = time.time()
                data.pop("__recording_wait_done", None)
                after = data.get("after")
                if isinstance(after, dict):
                    event_id = str(after.get("id") or "unknown")
            # Frigate delivers an event once, and the handler below turns any
            # exception into a logged drop. So this pipeline waits for a database
            # connection however long it takes rather than being refused one:
            # waiting delays a detection, refusing loses it.
            with durable_work():
                await self._process_event_payload(data)
        except json.JSONDecodeError as e:
            log.error("Invalid JSON payload", error=str(e))
        except Exception as e:
            log.error("Error processing event", event_id=event_id, error=str(e), exc_info=True)
            return

    async def _process_event_payload(self, data: Dict[str, Any]) -> None:
        """Process a decoded MQTT payload end-to-end with guardrails."""
        from app.services.garden_capture_service import garden_capture_service

        try:
            await garden_capture_service.process(data)
        except Exception:
            # Garden collection must not interrupt bird identification.
            log.exception("Garden capture collection failed")
        after = data.get("after") if isinstance(data, dict) else None
        if isinstance(after, dict) and not is_ingest_label(after.get("label"), settings.frigate.ingest_labels):
            return
        event = self._parse_and_validate_event(data)
        if not event:
            return
        self._started_events += 1
        started = time.monotonic()
        recovering_terminal_event = False

        if event.is_false_positive:
            self._mark_false_positive_tombstone(event.frigate_event)
            log.info("Frigate marked event as false positive - cleaning up", event_id=event.frigate_event)
            await self._handle_false_positive(event.frigate_event)
            duration_ms = (time.monotonic() - started) * 1000.0
            self._record_completed(event.frigate_event, duration_ms)
            self._record_recent_outcome(event.frigate_event, "false_positive_cleanup")
            return

        if self._is_false_positive_tombstone_active(event.frigate_event):
            log.info("Skipping event previously marked as false positive", event_id=event.frigate_event)
            self._record_drop(event.frigate_event, "false_positive_tombstone_active", camera=event.camera)
            return

        event_type = (event.type or "new").lower()
        waiting = self._recording_waits.get(event.frigate_event)
        if waiting is not None and not event.recording_wait_done:
            # Refresh the paired best-frame hints without restarting the timer.
            # An end is also replayed after identification for its final media work.
            if event_type == "end":
                waiting["end_data"] = dict(data)
            if event_type == "end" or waiting["end_data"] is None:
                incoming = dict(data.get("after") or {})
                latest_after = {**waiting["latest_after"], **incoming}
                if not incoming.get("snapshot") and recording_frame_time(incoming) is not None:
                    latest_after.pop("snapshot", None)
                waiting["latest_after"] = latest_after
            self._record_completed(event.frigate_event, (time.monotonic() - started) * 1000.0)
            self._record_recent_outcome(event.frigate_event, f"{event_type}_held_for_recording_frame")
            return
        if event_type == "end":
            try:
                existing_detection = await self.detection_service.get_detection_by_frigate_event(event.frigate_event)
            except Exception as exc:
                log.warning(
                    "Skipping terminal MQTT recovery because detection lookup failed",
                    event_id=event.frigate_event,
                    error=str(exc),
                )
                self._record_drop(event.frigate_event, "end_recovery_lookup_failed", camera=event.camera)
                return
            if existing_detection is not None:
                self._update_recovery_attempts.pop(event.frigate_event, None)
                await self._handle_terminal_event_enrichment(event)
                await self._enqueue_notification_flow(
                    event=event,
                    classification={
                        "label": existing_detection.display_name,
                        "score": existing_detection.score,
                        "audio_confirmed": existing_detection.audio_confirmed,
                        "audio_species": existing_detection.audio_species,
                    },
                    snapshot_data=None,
                    changed=False,
                    was_inserted=False,
                )
                duration_ms = (time.monotonic() - started) * 1000.0
                self._record_completed(event.frigate_event, duration_ms)
                self._record_recent_outcome(
                    event.frigate_event,
                    "end_event_handled",
                    auto_full_visit_enabled=self._auto_full_visit_enabled(),
                )
                return
            update_recovery_attempted = self._update_recovery_attempts.pop(event.frigate_event, None) is not None
            if self._is_classification_decided_tombstone_active(event.frigate_event) and not update_recovery_attempted:
                log.info(
                    "Skipping terminal recovery - classification already rejected this event",
                    event_id=event.frigate_event,
                    camera=event.camera,
                )
                duration_ms = (time.monotonic() - started) * 1000.0
                self._record_completed(event.frigate_event, duration_ms)
                self._record_recent_outcome(event.frigate_event, "end_event_classification_already_decided")
                return
            recovering_terminal_event = True
            log.info(
                "Retrying missing initial detection from final Frigate event state",
                event_id=event.frigate_event,
                camera=event.camera,
            )

        if event_type == "update":
            try:
                existing_detection = await self.detection_service.get_detection_by_frigate_event(event.frigate_event)
            except Exception as exc:
                log.warning(
                    "Skipping MQTT update because recovery-state lookup failed",
                    event_id=event.frigate_event,
                    error=str(exc),
                )
                self._record_drop(event.frigate_event, "update_recovery_lookup_failed", camera=event.camera)
                return
            if existing_detection is not None:
                self._update_recovery_attempts.pop(event.frigate_event, None)
                duration_ms = (time.monotonic() - started) * 1000.0
                self._record_completed(event.frigate_event, duration_ms)
                self._record_recent_outcome(event.frigate_event, "update_already_ingested")
                return
            # A replay after the recording-frame wait is the retry that was already admitted, so its
            # own admission must not pause it; separate update messages are still throttled.
            if not event.recording_wait_done and not self._admit_update_recovery(event.frigate_event):
                self._record_drop(event.frigate_event, "update_recovery_cooldown", camera=event.camera)
                return
            log.info(
                "Retrying failed initial ingest from Frigate update",
                event_id=event.frigate_event,
                camera=event.camera,
            )

        wait_seconds = None if recovering_terminal_event else self._recording_wait_seconds(event, event_type)
        if wait_seconds is not None:
            log.info(
                "Waiting for the recording frame before identifying",
                event_id=event.frigate_event,
                camera=event.camera,
                wait_seconds=round(wait_seconds, 1),
            )
            self._schedule_recording_wait(event, data, wait_seconds)
            self._record_completed(event.frigate_event, (time.monotonic() - started) * 1000.0)
            self._record_recent_outcome(event.frigate_event, "waiting_for_recording_frame")
            return

        if not recovering_terminal_event and self._is_stale_live_event(event):
            age_seconds = round(self._live_event_age_seconds(event), 1)
            log.info(
                "Dropping stale live MQTT event before classification",
                event_id=event.frigate_event,
                age_seconds=age_seconds,
                stale_after_seconds=LIVE_EVENT_STALE_SECONDS,
            )
            self._record_drop(
                event.frigate_event,
                "live_event_stale",
                camera=event.camera,
                age_seconds=age_seconds,
                stale_after_seconds=LIVE_EVENT_STALE_SECONDS,
            )
            return

        if not self._try_acquire_live_event_key(event):
            event_key = self._live_event_key(event)
            log.info(
                "Coalescing duplicate live MQTT event",
                event_id=event.frigate_event,
                event_key=event_key,
            )
            self._record_drop(
                event.frigate_event,
                "live_event_coalesced",
                camera=event.camera,
                event_key=event_key,
            )
            return

        classify_started = time.monotonic()
        try:
            _classification_ok, classification_result = await self._run_stage(
                event_id=event.frigate_event,
                stage="classify_snapshot",
                timeout_seconds=EVENT_STAGE_TIMEOUT_CLASSIFY_SECONDS,
                coro=self._classify_snapshot(event),
                fallback=None,
            )
        finally:
            self._release_live_event_key(event)
        classify_duration_ms = round((time.monotonic() - classify_started) * 1000.0, 1)

        if classification_result is _CLASSIFY_SNAPSHOT_OVERLOADED:
            self._record_drop(
                event.frigate_event, "classify_snapshot_overloaded", stage="classify_snapshot", camera=event.camera
            )
            return
        if classification_result is _CLASSIFY_SNAPSHOT_TIMED_OUT:
            self._record_drop(
                event.frigate_event, "classify_snapshot_timeout", stage="classify_snapshot", camera=event.camera
            )
            return
        if not classification_result:
            log.info(
                "Dropping MQTT event after classification stage failure",
                event_id=event.frigate_event,
                stage="classify_snapshot",
            )
            self._record_drop(event.frigate_event, "classify_snapshot_unavailable", camera=event.camera)
            return

        results, snapshot_data, snapshot_source = classification_result
        trusted_frigate_fallback_available = bool(settings.classification.trust_frigate_sublabel and event.sub_label)
        if not results and not trusted_frigate_fallback_available:
            log.info(
                "Dropping MQTT event because classifier returned no results",
                event_id=event.frigate_event,
            )
            self._record_drop(event.frigate_event, "classifier_empty_results", camera=event.camera)
            return

        top, reason = self._select_usable_classification(
            results,
            event.frigate_event,
            event.sub_label,
            event.frigate_score,
            event.sub_label_score,
        )
        if await self._route_declared_domestic_bird(
            event, results[0] if results else None, top, started, snapshot_data, snapshot_source
        ):
            return
        if not top:
            top_candidate = results[0] if results else {}
            log.info(
                "Dropping MQTT event after classification filter",
                event_id=event.frigate_event,
                reason=reason or "unknown",
                label=top_candidate.get("label"),
                score=top_candidate.get("score"),
            )
            self._record_drop(
                event.frigate_event,
                f"filter_{reason or 'unknown'}",
                label=top_candidate.get("label"),
                score=top_candidate.get("score"),
            )
            if reason == "out_of_range":
                await self._record_range_skip(event, results)
            self._mark_classification_decided_tombstone(event.frigate_event)
            return

        context_ok, context_result = await self._run_stage(
            event_id=event.frigate_event,
            stage="gather_context",
            timeout_seconds=EVENT_STAGE_TIMEOUT_CONTEXT_SECONDS,
            coro=self._gather_context_data(event),
            fallback={"audio_match": None, "weather_data": {}},
        )
        context = context_result if isinstance(context_result, dict) else {"audio_match": None, "weather_data": {}}
        if not context_ok:
            self._record_stage_fallback("gather_context", event.frigate_event)
            log.info(
                "Proceeding without full context after stage failure",
                event_id=event.frigate_event,
                stage="gather_context",
            )

        _audio_ok, top_with_audio = await self._run_stage(
            event_id=event.frigate_event,
            stage="correlate_audio",
            timeout_seconds=EVENT_STAGE_TIMEOUT_AUDIO_CORRELATE_SECONDS,
            coro=self._correlate_audio(
                top,
                context.get("audio_match"),
                event.frigate_event,
                target_time=event.detection_dt,
                camera_name=event.camera,
            ),
            fallback=top,
        )
        if not isinstance(top_with_audio, dict):
            self._record_stage_fallback("correlate_audio", event.frigate_event)
            top_with_audio = top

        save_ok, save_result = await self._run_stage(
            event_id=event.frigate_event,
            stage="save_and_notify",
            timeout_seconds=EVENT_STAGE_TIMEOUT_SAVE_AND_NOTIFY_SECONDS,
            coro=self._save_detection(
                event,
                top_with_audio,
                context,
            ),
            fallback=None,
        )
        if not save_ok:
            self._record_drop(event.frigate_event, "save_and_notify_failed", camera=event.camera)
            return

        if isinstance(save_result, tuple):
            changed, was_inserted = save_result
            await self._record_capture_diagnostic_steps(
                event=event,
                classification=top_with_audio,
                snapshot_source=snapshot_source,
                classify_duration_ms=classify_duration_ms,
                changed=changed,
                was_inserted=was_inserted,
            )
            # Queue admission is separate from the save. Once the database
            # commit succeeds, an overloaded optional integration must not
            # cancel notification hand-off or classify the detection as lost.
            await self._enqueue_notification_flow(
                event=event,
                classification=top_with_audio,
                snapshot_data=snapshot_data,
                changed=changed,
                was_inserted=was_inserted,
            )
            await self._handle_detection_post_commit(
                event=event,
                classification=top_with_audio,
                snapshot_data=snapshot_data,
                changed=changed,
                snapshot_source=snapshot_source,
            )

        if recovering_terminal_event:
            await self._handle_terminal_event_enrichment(event)

        duration_ms = (time.monotonic() - started) * 1000.0
        self._record_completed(event.frigate_event, duration_ms)
        log.debug(
            "Completed MQTT event processing",
            event_id=event.frigate_event,
            duration_ms=round(duration_ms, 1),
        )

    async def _record_capture_diagnostic_steps(
        self,
        *,
        event: EventData,
        classification: Dict[str, Any],
        snapshot_source: str | None,
        classify_duration_ms: float,
        changed: bool,
        was_inserted: bool,
    ) -> None:
        from app.services.capture_diagnostics_service import capture_diagnostics_service

        steps: list[dict[str, Any]] = [
            {
                "stage": "frigate",
                "status": "ok",
                "title": f"Frigate {event.type or 'new'} event received",
                "summary": f"Camera {event.camera}; label {event.label}",
                "recorded_at": event.detection_dt,
                "data": {
                    "event_type": event.type,
                    "camera": event.camera,
                    "label": event.label,
                    "frigate_score": event.frigate_score,
                    "sub_label": event.sub_label,
                    "has_snapshot": event.has_snapshot,
                    "has_clip": event.has_clip,
                },
            },
            {
                "stage": "media",
                "status": "fallback"
                if snapshot_source
                in {"frigate_snapshot_uncropped", "frigate_thumbnail", "frigate_recording_frame", "unavailable"}
                else "ok",
                "title": "Snapshot acquired for classification",
                "summary": f"Source: {snapshot_source or 'unknown'}",
                "data": {"input_source": snapshot_source or "unknown"},
            },
            {
                "stage": "classification",
                "status": "fallback" if classification.get("source") == "frigate_fallback" else "ok",
                "title": "Snapshot classification completed",
                "summary": f"{classification.get('label')} ({round(float(classification.get('score') or 0.0) * 100, 1)}%)",
                "duration_ms": classify_duration_ms,
                "data": {
                    "label": classification.get("label"),
                    "score": classification.get("score"),
                    "source": classification.get("source"),
                    "model_id": classification.get("model_id"),
                    "provider": classification.get("inference_provider"),
                    "backend": classification.get("inference_backend"),
                    "input_source": snapshot_source,
                },
            },
        ]
        if classification.get("audio_confirmed") or classification.get("audio_species"):
            steps.append(
                {
                    "stage": "audio",
                    "status": "ok" if classification.get("audio_confirmed") else "info",
                    "title": "BirdNET audio correlation",
                    "summary": (
                        f"Audio confirmed {classification.get('audio_species')}"
                        if classification.get("audio_confirmed")
                        else f"Also heard {classification.get('audio_species')}"
                    ),
                    "data": {
                        "audio_confirmed": bool(classification.get("audio_confirmed")),
                        "audio_species": classification.get("audio_species"),
                        "audio_score": classification.get("audio_score"),
                    },
                }
            )
        steps.append(
            {
                "stage": "storage",
                "status": "ok" if changed else "info",
                "title": "Detection saved"
                if was_inserted
                else ("Detection updated" if changed else "Detection unchanged"),
                "summary": f"Saved={was_inserted}, updated={changed and not was_inserted}",
                "data": {"was_inserted": was_inserted, "changed": changed},
            }
        )
        await capture_diagnostics_service.record_steps("bird", event.frigate_event, steps)

    async def _route_declared_domestic_bird(
        self,
        event: EventData,
        top: dict | None,
        accepted: dict | None,
        started: float,
        snapshot: bytes | None,
        snapshot_source: str | None,
    ) -> bool:
        """Domestic birds the owner keeps become Garden animals here, before bird admission.

        ``top`` is the model's raw top result. Any admission filter that can reject it,
        such as a range filter, belongs in selection, which this point already follows
        for the accepted result and precedes for the raw one, so a declared chicken that
        a filter would reject still reaches Garden rather than being lost.
        """
        from app.services.garden_domestic_service import garden_domestic_service

        routed = await garden_domestic_service.route_bird_event(
            event_id=event.frigate_event,
            camera=event.camera,
            start_time=event.start_time_ts,
            # The bird model just read Frigate's snapshot, so it exists unless Frigate kept nothing.
            has_snapshot=not event.not_retained_by_frigate(),
            top=top,
            accepted=accepted,
            snapshot=snapshot,
            snapshot_source=snapshot_source,
        )
        if routed:
            self._mark_classification_decided_tombstone(event.frigate_event)
            self._record_completed(event.frigate_event, (time.monotonic() - started) * 1000.0)
            self._record_recent_outcome(event.frigate_event, "domestic_bird_routed_to_garden")
        return routed

    def _recording_wait_seconds(self, event: EventData, event_type: str) -> float | None:
        """How long a live event must wait for its recording frame to be written, or None."""
        if settings.frigate.classification_image_source != "recording_snapshot":
            return None
        if event_type not in {"new", "update"} or event.recording_wait_done:
            return None
        until = self._recording_unavailable_until.get(event.camera or "")
        if until is not None and time.monotonic() < until:
            return None
        frame_time = recording_frame_time(event.snapshot_context())
        if frame_time is None:
            return None
        delay = settings.frigate.recording_frame_delay_seconds
        wait = min(delay, frame_time + delay - time.time())
        return wait if wait > 0 else None

    def _note_recording_frame_outcome(self, camera: str | None, reason: str) -> None:
        if not camera:
            return
        if reason == "recording_not_ready":
            self._recording_unavailable_until[camera] = time.monotonic() + RECORDING_FRAME_CAMERA_COOLDOWN_SECONDS
        elif reason == "recording_frame":
            self._recording_unavailable_until.pop(camera, None)

    def _schedule_recording_wait(self, event: EventData, data: Dict[str, Any], wait_seconds: float) -> None:
        rerun = dict(data)
        rerun["__recording_wait_done"] = True
        entry: dict[str, Any] = {"end_data": None, "latest_after": dict(data.get("after") or {})}
        entry["task"] = create_background_task(
            self._identify_after_recording_wait(event.frigate_event, rerun, wait_seconds),
            name=f"recording_frame_wait:{event.frigate_event}",
        )
        self._recording_waits[event.frigate_event] = entry

    async def _identify_after_recording_wait(self, event_id: str, data: Dict[str, Any], wait_seconds: float) -> None:
        try:
            await self._sleep(wait_seconds)
            pending = self._recording_waits.get(event_id)
            if pending is not None:
                data["after"] = dict(pending["latest_after"])
            # Fresh for the live checks: the wait was deliberate, not a backlog.
            data["__received_at_ts"] = time.time()
            await self._process_payload_durably(data)
        finally:
            entry = self._recording_waits.pop(event_id, None)
        end_data = entry.get("end_data") if entry else None
        if end_data is not None:
            # Held behind the same deliberate wait, so it is no staler than the replay it follows.
            end_data["__received_at_ts"] = time.time()
            await self._process_payload_durably(end_data)

    async def _process_payload_durably(self, data: Dict[str, Any]) -> None:
        """Run a payload the way an MQTT message runs: durable, and never raising."""
        event_id = str((data.get("after") or {}).get("id") or "unknown")
        try:
            with durable_work():
                await self._process_event_payload(data)
        except Exception as e:
            log.error("Error processing event", event_id=event_id, error=str(e), exc_info=True)

    async def _handle_terminal_event_enrichment(self, event: EventData) -> None:
        """Schedule final media work only after the detection is durable."""
        try:
            from app.repositories.visit_repository import VisitRepository

            async with get_db() as db:
                await VisitRepository(db).save_event_bounds(
                    event.frigate_event,
                    getattr(event, "start_time_ts", None),
                    getattr(event, "end_time_ts", None),
                )
        except Exception as exc:
            log.warning("Could not retain event bounds", event_id=event.frigate_event, error=str(exc))
        try:
            retention_check = getattr(event, "not_retained_by_frigate", None)
            if callable(retention_check) and retention_check():
                async with get_db() as db:
                    await DetectionRepository(db).mark_frigate_not_retained(event.frigate_event)
        except Exception as exc:
            log.warning(
                "Detection saved but Frigate retention state update failed",
                event_id=event.frigate_event,
                error=str(exc),
            )
        try:
            if media_cache.has_snapshot(event.frigate_event):
                event_context = self._snapshot_context(event)
                try:
                    await media_cache.update_snapshot_event_hints(
                        event.frigate_event,
                        high_quality_snapshot_service.extract_event_hints(event_context),
                    )
                except Exception as exc:
                    log.warning(
                        "Detection saved but final snapshot hints were not persisted",
                        event_id=event.frigate_event,
                        error=str(exc),
                    )
                await high_quality_snapshot_service.schedule_replacement_durable(
                    event.frigate_event,
                    event_data=event_context,
                    final=True,
                )
        except Exception as exc:
            log.warning(
                "Detection saved but final snapshot scheduling failed",
                event_id=event.frigate_event,
                error=str(exc),
            )
        try:
            if self._auto_full_visit_enabled():
                await self._trigger_auto_full_visit_generation(event)
        except Exception as exc:
            log.warning(
                "Detection saved but full-visit scheduling failed",
                event_id=event.frigate_event,
                error=str(exc),
            )

    @staticmethod
    def _snapshot_context(event: EventData) -> Dict[str, Any]:
        context_builder = getattr(event, "snapshot_context", None)
        if callable(context_builder):
            return context_builder()
        # Lightweight event stand-ins are used by maintenance callers and
        # tests; keep the prior payload contract for those objects.
        payload = getattr(event, "data", {})
        context: Dict[str, Any] = {
            "start_time": getattr(event, "start_time_ts", 0.0),
            "end_time": getattr(event, "end_time_ts", None),
            "data": payload if isinstance(payload, dict) else {},
        }
        snapshot = getattr(event, "snapshot", None)
        if isinstance(snapshot, dict) and snapshot:
            context["snapshot"] = snapshot
        return context

    def _prune_false_positive_tombstones(self) -> None:
        now = time.monotonic()
        expired = [event_id for event_id, expiry in self._false_positive_tombstones.items() if expiry <= now]
        for event_id in expired:
            self._false_positive_tombstones.pop(event_id, None)

    def _mark_false_positive_tombstone(self, event_id: str) -> None:
        if not event_id:
            return
        self._prune_false_positive_tombstones()
        self._false_positive_tombstones[event_id] = time.monotonic() + FALSE_POSITIVE_TOMBSTONE_TTL_SECONDS

    def _is_false_positive_tombstone_active(self, event_id: str) -> bool:
        if not event_id:
            return False
        self._prune_false_positive_tombstones()
        expiry = self._false_positive_tombstones.get(event_id)
        return bool(expiry and expiry > time.monotonic())

    def _prune_classification_decided_tombstones(self) -> None:
        now = time.monotonic()
        expired = [event_id for event_id, expiry in self._classification_decided_tombstones.items() if expiry <= now]
        for event_id in expired:
            self._classification_decided_tombstones.pop(event_id, None)

    def _admit_update_recovery(self, event_id: str) -> bool:
        now = time.monotonic()
        for expired_id, attempted_at in list(self._update_recovery_attempts.items()):
            if now - attempted_at >= CLASSIFICATION_DECIDED_TOMBSTONE_TTL_SECONDS:
                self._update_recovery_attempts.pop(expired_id, None)
        previous = self._update_recovery_attempts.get(event_id)
        if previous is not None and now - previous < UPDATE_RECOVERY_RETRY_SECONDS:
            return False
        self._update_recovery_attempts[event_id] = now
        return True

    def _mark_classification_decided_tombstone(self, event_id: str) -> None:
        if not event_id:
            return
        self._prune_classification_decided_tombstones()
        self._classification_decided_tombstones[event_id] = (
            time.monotonic() + CLASSIFICATION_DECIDED_TOMBSTONE_TTL_SECONDS
        )

    def _is_classification_decided_tombstone_active(self, event_id: str) -> bool:
        if not event_id:
            return False
        self._prune_classification_decided_tombstones()
        expiry = self._classification_decided_tombstones.get(event_id)
        return bool(expiry and expiry > time.monotonic())

    def _select_usable_classification(
        self,
        results: list,
        frigate_event: str,
        sub_label: str | None,
        frigate_score: float | None,
        sub_label_score: float | None = None,
    ) -> tuple[dict | None, str | None]:
        selector = getattr(self.detection_service, "select_usable_classification", None)
        if callable(selector):
            selection = selector(
                results,
                frigate_event,
                sub_label,
                frigate_score,
                sub_label_score,
            )
            if isinstance(selection, tuple) and len(selection) == 2:
                return selection

        if not results:
            return None, "no_prediction"
        return self.detection_service.filter_and_label(
            results[0],
            frigate_event,
            sub_label,
            frigate_score,
            sub_label_score,
        )

    async def _record_range_skip(self, event, results: list) -> None:
        recorder = getattr(self.detection_service, "record_range_skip", None)
        if not callable(recorder):
            return
        try:
            await recorder(
                results,
                event.frigate_event,
                event.sub_label,
                event.frigate_score,
                event.sub_label_score,
                camera=event.camera,
                detected_at=event.detection_dt,
            )
        except Exception as error:  # noqa: BLE001 - a missing record never changes the skip itself
            log.warning("Range skip not recorded", event_id=event.frigate_event, error=type(error).__name__)

    async def _handle_false_positive(self, frigate_event_id: str):
        """Take a detection out of view when Frigate withdraws its event.

        Hidden rather than deleted. This fires automatically from an MQTT
        message with nothing in front of it, and §1 prefers a soft delete for
        exactly that reason: Frigate withdrawing its claim is good grounds to
        stop showing a detection and poor grounds to destroy an owner's record
        of it. Hidden detections are already excluded from the events list and
        from the daily rollups, so the visible result matches a delete while
        staying recoverable. A detection the owner tagged themselves is left
        alone; that tag is their own judgement and outranks Frigate's.
        Cached media stays available for recovery and follows the ordinary
        retention/budget policy, including its favourite protections.
        """
        try:
            async with get_db() as db:
                repo = DetectionRepository(db)
                await repo.lock_for_write()
                before = await repo.get_by_frigate_event(frigate_event_id)
                hidden = await repo.hide_detection(frigate_event_id, skip_manually_tagged=True)
                if hidden:
                    log.info("Hid false positive detection", event_id=frigate_event_id)

                    # Notify frontend of deletion (if SSE connected)
                    from app.services.broadcaster import broadcaster

                    await broadcaster.broadcast(
                        {
                            "type": "detection_deleted",
                            "data": {
                                "frigate_event": frigate_event_id,
                                "timestamp": datetime.now(timezone.utc).isoformat(),
                                "was_held": before is not None and bool(before.held_for_review),
                            },
                        }
                    )
        except Exception as e:
            log.error("Failed to cleanup false positive", event_id=frigate_event_id, error=str(e))

    def _parse_and_validate_event(self, data: Dict[str, Any]) -> Optional[EventData]:
        """Parse MQTT message and validate it should be processed.

        Returns:
            EventData if valid, None if should be skipped
        """
        after = data.get("after", {})
        if not after:
            return None

        event = EventData(data)
        event_type = (event.type or "new").lower()

        # Log processing start
        if event_type == "new" or event.is_false_positive:
            log.info(
                "Processing MQTT event",
                event_id=event.frigate_event,
                label=event.label,
                type=event.type,
                false_positive=event.is_false_positive,
            )

        if not self._passes_label_gate(event):
            return None

        # Updates are admitted only for a later database-backed recovery check;
        # existing detections are never repeatedly reclassified.
        if not event.is_false_positive and event_type not in {"new", "update", "end"}:
            return None

        if not event.frigate_event or event.frigate_event == "unknown":
            log.warning("Skipping event with missing id", event_id=event.frigate_event)
            return None

        if not event.camera:
            log.warning("Skipping event with missing camera", event_id=event.frigate_event)
            return None

        # Filter by camera if configured
        if settings.frigate.camera and event.camera not in settings.frigate.camera:
            # Only log this once per event (on new) to avoid spam
            if event_type == "new":
                log.info("Filtering event by camera", camera=event.camera, allowed=settings.frigate.camera)
            return None

        return event

    def _live_event_key(self, event: EventData) -> str:
        return f"{event.camera}:{event.frigate_event}"

    def _auto_full_visit_enabled(self) -> bool:
        return bool(
            settings.frigate.clips_enabled and settings.frigate.recording_clip_enabled and media_cache.available
        )

    def _live_event_age_seconds(self, event: EventData) -> float:
        if event.received_at_ts <= 0:
            return 0.0
        return max(0.0, time.time() - float(event.received_at_ts))

    def _live_classification_queue_timeout_seconds(self, event: EventData) -> float:
        remaining_freshness = max(0.0, LIVE_EVENT_STALE_SECONDS - self._live_event_age_seconds(event))
        timeout_cap = (
            LIVE_EVENT_PRESSURE_QUEUE_TIMEOUT_CAP_SECONDS
            if self._live_classifier_pressure_active()
            else LIVE_EVENT_QUEUE_TIMEOUT_CAP_SECONDS
        )
        return max(
            CLASSIFIER_LIVE_IMAGE_ADMISSION_TIMEOUT_SECONDS,
            min(timeout_cap, remaining_freshness),
        )

    def _is_stale_live_event(self, event: EventData) -> bool:
        if event.is_false_positive:
            return False
        return self._live_event_age_seconds(event) >= LIVE_EVENT_STALE_SECONDS

    def _live_classifier_pressure_active(self) -> bool:
        get_status = getattr(self.classifier, "get_status", None)
        if not callable(get_status):
            return False
        try:
            status = get_status()
        except Exception:
            return False
        if not isinstance(status, dict):
            return False

        live_image = status.get("live_image")
        if not isinstance(live_image, dict):
            live_image = {}

        def _metric(*keys: str) -> float:
            for key in keys:
                value = status.get(key)
                if value is None:
                    value = live_image.get(key)
                try:
                    return max(0.0, float(value))
                except (TypeError, ValueError):
                    continue
            return 0.0

        running = _metric("live_image_in_flight", "in_flight")
        queued = _metric("live_image_queued", "queued")
        capacity = _metric("live_image_max_concurrent", "max_concurrent")
        return queued > 0.0 or (capacity > 0.0 and running >= capacity)

    def _mqtt_snapshot_recovery_active(self) -> bool:
        try:
            status = mqtt_service.get_status() or {}
        except Exception:
            return False

        if not isinstance(status, dict):
            return False

        if bool(status.get("intentional_reconnect_pending")):
            return True

        if bool(status.get("stall_recovery_warning_active")):
            return True

        topic_ages = status.get("topic_last_message_age_seconds") or {}
        if not isinstance(topic_ages, dict):
            return False

        frigate_age = topic_ages.get("frigate")
        birdnet_age = topic_ages.get("birdnet")
        try:
            stale_after_seconds = float(status.get("frigate_topic_stale_seconds") or 0.0)
        except (TypeError, ValueError):
            stale_after_seconds = 0.0

        if stale_after_seconds <= 0.0:
            return False
        if birdnet_age is None:
            return False
        try:
            birdnet_age = float(birdnet_age)
        except (TypeError, ValueError):
            return False
        if birdnet_age > max(10.0, stale_after_seconds / 2.0):
            return False
        if frigate_age is None:
            return True
        try:
            return float(frigate_age) >= stale_after_seconds
        except (TypeError, ValueError):
            return False

    def _snapshot_unavailable_retry_budget(self, event: EventData) -> int:
        retries = 1
        if self._mqtt_snapshot_recovery_active():
            retries += EVENT_SNAPSHOT_RECOVERY_EXTRA_RETRIES

        remaining_freshness = max(0.0, LIVE_EVENT_STALE_SECONDS - self._live_event_age_seconds(event))
        freshness_retry_cap = max(
            1,
            int(remaining_freshness // EVENT_SNAPSHOT_UNAVAILABLE_RETRY_DELAY_SECONDS),
        )
        return min(retries, freshness_retry_cap)

    def _try_acquire_live_event_key(self, event: EventData) -> bool:
        if not getattr(settings.classification, "live_event_coalescing_enabled", True):
            return True
        event_key = self._live_event_key(event)
        if event_key in self._active_live_event_keys:
            return False
        self._active_live_event_keys.add(event_key)
        return True

    def _release_live_event_key(self, event: EventData) -> None:
        if not getattr(settings.classification, "live_event_coalescing_enabled", True):
            return
        self._active_live_event_keys.discard(self._live_event_key(event))

    async def _trigger_auto_full_visit_generation(self, event: EventData) -> None:
        """Schedule automatic full-visit generation for a completed event.

        This is a narrow hook so end-of-event behavior can evolve without
        tangling with the main `new`-event ingest pipeline.
        """
        full_visit_clip_service.trigger_background(
            event.frigate_event,
            event.camera,
            source="mqtt_end",
            lang="en",
        )

    async def _classify_snapshot(self, event: EventData) -> Optional[Tuple[list, Optional[bytes], str]]:
        """Classify snapshot or use Frigate sublabel if trusted.

        Returns:
            Tuple of (classification_results, snapshot_data, snapshot_source) if successful, None otherwise
        """
        # Normal classification path
        try:
            retry_budget = self._snapshot_unavailable_retry_budget(event)
            snapshot_data: bytes | None = None
            # This is the live MQTT path: an absent/unknown end marker is an
            # active event, while a known non-null end marker is completed.
            # Keeping that distinction aligned with the requested Frigate
            # representation prevents both missed crops and double-cropping.
            event_snapshot_state = self._snapshot_context(event)
            event_snapshot_state["camera"] = event.camera
            event_snapshot_state.setdefault("end_time", None)
            snapshot_provenance = frigate_snapshot_input_provenance(event_snapshot_state)
            if settings.frigate.classification_image_source == "recording_snapshot":
                snapshot_provenance = cached_snapshot_input_provenance({"source": "frigate_snapshot"})
            snapshot_source = snapshot_provenance.input_source
            last_snapshot_error: str | None = None
            for retry_index in range(retry_budget + 1):
                snapshot_data, last_snapshot_error = await frigate_client.get_snapshot_with_error(
                    event.frigate_event,
                    crop=snapshot_provenance.is_cropped,
                    quality=95,
                )
                if snapshot_data:
                    break

                if retry_index >= retry_budget:
                    break

                if retry_budget > 1:
                    log.info(
                        "Snapshot unavailable during Frigate recovery, retrying",
                        event_id=event.frigate_event,
                        retry_attempt=retry_index + 1,
                        retry_budget=retry_budget,
                        retry_delay_seconds=EVENT_SNAPSHOT_UNAVAILABLE_RETRY_DELAY_SECONDS,
                    )
                else:
                    log.info("Snapshot unavailable, retrying once", event_id=event.frigate_event)

                remaining_freshness = max(0.0, LIVE_EVENT_STALE_SECONDS - self._live_event_age_seconds(event))
                if remaining_freshness <= 0.0:
                    break
                await asyncio.sleep(min(EVENT_SNAPSHOT_UNAVAILABLE_RETRY_DELAY_SECONDS, remaining_freshness))
            if not snapshot_data:
                snapshot_data, snapshot_source = await self._load_snapshot_classification_fallback(
                    event.frigate_event,
                    camera=getattr(event, "camera", None),
                    start_time_ts=getattr(event, "start_time_ts", None),
                )
                if last_snapshot_error == "snapshot_not_found":
                    self._snapshot_not_found_events += 1
                    log.info(
                        "Frigate has no snapshot for this event",
                        event_id=event.frigate_event,
                        reason=last_snapshot_error,
                        fallback=snapshot_source,
                    )
                snapshot_provenance = cached_snapshot_input_provenance({"source": snapshot_source})
                if snapshot_source == "frigate_recording_snapshot" and snapshot_data:
                    # The fallback's source label cannot carry alignment. Verify
                    # the retained photo again before using or republishing hints.
                    try:
                        metadata_result = media_cache.get_snapshot_metadata(event.frigate_event)
                        metadata = await metadata_result if inspect.isawaitable(metadata_result) else metadata_result
                        if isinstance(metadata, dict) and metadata.get("source") == "frigate_recording_snapshot":
                            snapshot_provenance = await asyncio.to_thread(
                                cached_snapshot_input_provenance, metadata, snapshot_data=snapshot_data
                            )
                    except Exception as exc:
                        log.debug(
                            "Cached recording alignment unavailable", event_id=event.frigate_event, error=str(exc)
                        )
            if not snapshot_data:
                if settings.classification.trust_frigate_sublabel and event.sub_label:
                    log.info(
                        "Snapshot unavailable; deferring to trusted Frigate sublabel fallback",
                        event_id=event.frigate_event,
                        sub_label=event.sub_label,
                        sub_label_score=getattr(event, "sub_label_score", None),
                    )
                    return ([], None, "unavailable")
                log.info(
                    "Skipping MQTT event - snapshot unavailable after retry",
                    event_id=event.frigate_event,
                    last_snapshot_error=last_snapshot_error,
                )
                return None

            frame_time = recording_frame_time(event_snapshot_state)
            waited_for_recording = bool(getattr(event, "recording_wait_done", False))
            recording_read = await read_recording_snapshot(
                event.frigate_event,
                event_snapshot_state,
                snapshot_data,
                snapshot_provenance,
                # Only an event that waited keeps retrying; any other read is one bounded attempt.
                ready_by=(
                    time.time() + max(0.0, RECORDING_FRAME_DEADLINE_SECONDS - RECORDING_FRAME_READY_SECONDS)
                    if waited_for_recording and frame_time is not None
                    else None
                ),
                sleep=self._sleep,
            )
            snapshot_data, snapshot_provenance = recording_read.snapshot, recording_read.provenance
            if waited_for_recording:
                self._note_recording_frame_outcome(getattr(event, "camera", None), recording_read.reason)
            snapshot_source = snapshot_provenance.input_source
            event.recording_alignment = snapshot_provenance.recording_alignment()
            image = await asyncio.to_thread(decode_image_bytes, snapshot_data)
            results = await self.classifier.classify_async_live(
                image,
                camera_name=event.camera,
                input_context=build_snapshot_classification_input_context(
                    event_id=event.frigate_event,
                    event_data=event_snapshot_state,
                    provenance=snapshot_provenance,
                    snapshot_data=snapshot_data,
                ),
                queue_timeout_seconds=self._live_classification_queue_timeout_seconds(event),
            )

            if not results:
                if settings.classification.trust_frigate_sublabel and event.sub_label:
                    log.info(
                        "Classifier returned no usable result; deferring to trusted Frigate sublabel fallback",
                        event_id=event.frigate_event,
                        sub_label=event.sub_label,
                        sub_label_score=getattr(event, "sub_label_score", None),
                    )
                    return ([], snapshot_data, snapshot_source)
                log.info("Skipping MQTT event - classifier returned empty results", event_id=event.frigate_event)
                return None

            for result in results:
                if isinstance(result, dict):
                    result.setdefault("input_source", snapshot_source)

            return (results, snapshot_data, snapshot_source)

        except (LiveImageClassificationOverloadedError, ClassificationLeaseExpiredError):
            raise
        except Exception as e:
            log.error("Classification failed", event_id=event.frigate_event, error=str(e))
            return None

    async def _load_snapshot_classification_fallback(
        self,
        event_id: str,
        camera: Optional[str] = None,
        start_time_ts: Optional[float] = None,
    ) -> tuple[Optional[bytes], str]:
        """Try progressively less ideal snapshot sources before dropping the event."""
        snapshot_data, error = await frigate_client.get_snapshot_with_error(event_id, crop=False, quality=95)
        if snapshot_data:
            self._record_stage_fallback("classify_snapshot", event_id)
            log.info("Using uncropped Frigate snapshot fallback for classification", event_id=event_id)
            return snapshot_data, "frigate_snapshot_uncropped"

        thumbnail_data = await frigate_client.get_thumbnail(event_id)
        if thumbnail_data:
            self._record_stage_fallback("classify_snapshot", event_id)
            log.info("Using Frigate thumbnail fallback for classification", event_id=event_id)
            return thumbnail_data, "frigate_thumbnail"

        cached_snapshot = await media_cache.get_snapshot(event_id)
        if cached_snapshot:
            try:
                metadata_result = media_cache.get_snapshot_metadata(event_id)
                metadata = await metadata_result if inspect.isawaitable(metadata_result) else metadata_result
            except Exception as exc:
                log.debug("Cached snapshot provenance unavailable", event_id=event_id, error=str(exc))
                metadata = None
            cached_provenance = await asyncio.to_thread(
                cached_snapshot_input_provenance, metadata, snapshot_data=cached_snapshot
            )
            self._record_stage_fallback("classify_snapshot", event_id)
            log.info("Using cached snapshot fallback for classification", event_id=event_id)
            return cached_snapshot, cached_provenance.input_source

        # Last resort: pull a frame from Frigate's continuous recording, which usually
        # still covers a briefly-tracked bird whose event snapshot was never persisted.
        recording_frame = await self._load_recording_frame_fallback(event_id, camera, start_time_ts)
        if recording_frame:
            self._record_stage_fallback("classify_snapshot", event_id)
            log.info("Using Frigate recording-frame fallback for classification", event_id=event_id)
            return recording_frame, "frigate_recording_frame"

        log.debug(
            "No classification snapshot fallback available",
            event_id=event_id,
            uncropped_snapshot_error=error,
        )
        return None, "unavailable"

    async def _load_recording_frame_fallback(
        self,
        event_id: str,
        camera: Optional[str],
        start_time_ts: Optional[float],
    ) -> Optional[bytes]:
        """Extract a representative classification frame from Frigate's continuous recording.

        Returns JPEG bytes, or None when the fallback is disabled, the inputs are
        missing, the recording is not retained, or frame extraction fails. Any failure
        leaves the caller to drop the event exactly as before.
        """
        if not settings.frigate.recording_frame_classification_fallback:
            return None
        if not camera or not start_time_ts:
            return None

        after = int(start_time_ts) - RECORDING_FRAME_FALLBACK_BEFORE_SECONDS
        before = int(start_time_ts) + RECORDING_FRAME_FALLBACK_AFTER_SECONDS
        clip_bytes, error = await frigate_client.get_recording_clip_with_error(camera, after, before)
        if not clip_bytes:
            log.debug(
                "Recording-frame fallback: no recording clip",
                event_id=event_id,
                camera=camera,
                error=error,
            )
            return None

        try:
            frame_bytes = await asyncio.to_thread(high_quality_snapshot_service._extract_snapshot_from_clip, clip_bytes)
        except Exception as exc:
            log.warning(
                "Recording-frame fallback: frame extraction failed",
                event_id=event_id,
                camera=camera,
                error=str(exc),
            )
            return None
        return frame_bytes or None

    async def _gather_context_data(self, event: EventData) -> Dict[str, Any]:
        """Gather audio and weather context data in parallel.

        Returns:
            Dict with 'audio_match' and 'weather_data' keys
        """

        async def fetch_audio():
            """Fetch audio match with error handling."""
            try:
                return await audio_service.find_match(
                    event.detection_dt,
                    camera_name=event.camera,
                    window_seconds=settings.frigate.audio_correlation_window_seconds,
                )
            except Exception as e:
                log.warning("Audio match failed", error=str(e))
                return None

        async def fetch_weather():
            """Fetch weather with error handling."""
            try:
                return await weather_service.get_current_weather()
            except Exception as e:
                log.warning("Weather fetch failed", error=str(e))
                return None

        # Execute both lookups in parallel
        audio_match, weather_data = await asyncio.gather(fetch_audio(), fetch_weather(), return_exceptions=False)

        return {"audio_match": audio_match, "weather_data": weather_data}

    async def _correlate_audio(
        self,
        classification: Dict[str, Any],
        audio_match,
        event_id: str | None = None,
        *,
        target_time: datetime | None = None,
        camera_name: str | None = None,
    ) -> Dict[str, Any]:
        """Correlate audio detection with visual classification.

        Modifies classification dict with audio correlation data.

        Returns:
            Updated classification dict
        """
        # Initialize audio fields (only set when confirmed or used for upgrade)
        classification["audio_confirmed"] = False
        classification["audio_species"] = None
        classification["audio_score"] = None

        visual_label = classification["label"]
        if target_time is not None:
            try:
                confirmed, matched_species, matched_score = await audio_service.correlate_species(
                    target_time=target_time,
                    species_name=visual_label,
                    camera_name=camera_name,
                    window_seconds=settings.frigate.audio_correlation_window_seconds,
                )
                if confirmed:
                    classification["audio_confirmed"] = True
                    classification["audio_species"] = matched_species
                    classification["audio_score"] = matched_score
                    log.info(
                        "Audio confirmed visual detection with species-first correlation",
                        species=visual_label,
                        visual_score=classification["score"],
                        audio_score=matched_score,
                    )
                    return classification
            except Exception as exc:
                log.warning(
                    "Species-first audio correlation failed; falling back to nearby context",
                    event_id=event_id,
                    species=visual_label,
                    error=str(exc),
                )

        if not audio_match:
            return classification

        audio_species = audio_match.species
        audio_score = audio_match.confidence
        visual_label_normalized = str(visual_label or "").strip().lower()
        audio_species_normalized = str(audio_species or "").strip().lower()
        audio_scientific_normalized = str(getattr(audio_match, "scientific_name", "") or "").strip().lower()

        visual_aliases = {visual_label_normalized}
        try:
            taxonomy = await self._lookup_taxonomy_aliases(visual_label, event_id=event_id)
            sci = str(taxonomy.get("scientific_name") or "").strip().lower()
            common = str(taxonomy.get("common_name") or "").strip().lower()
            if sci:
                visual_aliases.add(sci)
            if common:
                visual_aliases.add(common)
        except Exception as e:
            log.debug("Visual taxonomy lookup failed during audio correlation", label=visual_label, error=str(e))

        audio_aliases = {audio_species_normalized}
        if audio_scientific_normalized:
            audio_aliases.add(audio_scientific_normalized)
        else:
            try:
                audio_taxonomy = await self._lookup_taxonomy_aliases(audio_species, event_id=event_id)
                audio_sci = str(audio_taxonomy.get("scientific_name") or "").strip().lower()
                audio_common = str(audio_taxonomy.get("common_name") or "").strip().lower()
                if audio_sci:
                    audio_aliases.add(audio_sci)
                if audio_common:
                    audio_aliases.add(audio_common)
            except Exception as e:
                log.debug("Audio taxonomy lookup failed during audio correlation", species=audio_species, error=str(e))

        # Logic 1: Confirmation - audio matches visual
        if visual_aliases.intersection(audio_aliases):
            classification["audio_confirmed"] = True
            classification["audio_species"] = audio_species
            classification["audio_score"] = audio_score
            log.info(
                "Audio confirmed visual detection",
                species=visual_label,
                visual_score=classification["score"],
                audio_score=audio_score,
            )
        else:
            # Mismatch: Attach audio species/score for 'also heard' display, but don't confirm or upgrade
            classification["audio_confirmed"] = False
            classification["audio_species"] = audio_species
            classification["audio_score"] = audio_score
            log.debug("Audio recorded as heard (not confirmed)", visual=visual_label, audio=audio_species)

        return classification

    def _extract_weather_fields(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Extract weather fields from context payload."""
        weather = context.get("weather_data") or {}
        return {
            "temperature": weather.get("temperature"),
            "weather_condition": weather.get("condition_text"),
            "weather_cloud_cover": weather.get("cloud_cover"),
            "weather_wind_speed": weather.get("wind_speed"),
            "weather_wind_direction": weather.get("wind_direction"),
            "weather_precipitation": weather.get("precipitation"),
            "weather_rain": weather.get("rain"),
            "weather_snowfall": weather.get("snowfall"),
            "illuminance_lux": weather.get("illuminance_lux"),
        }

    async def _enqueue_notification_flow(
        self,
        *,
        event: Any,
        classification: Dict[str, Any],
        snapshot_data: Optional[bytes],
        changed: bool,
        was_inserted: bool,
    ) -> None:
        """Queue notification policy evaluation without blocking MQTT ingest."""
        notify_event = SimpleNamespace(
            frigate_event=event.frigate_event,
            camera=event.camera,
            detection_dt=event.detection_dt,
            type=event.type,
            weather_condition=getattr(event, "weather_condition", None),
        )
        notify_classification = dict(classification)

        async def _run_notification_flow() -> None:
            await self.notification_orchestrator.handle_notifications(
                event=notify_event,
                classification=notify_classification,
                snapshot_data=snapshot_data,
                changed=changed,
                was_inserted=was_inserted,
            )

        job_name = f"notify:{event.frigate_event}:{event.type or 'new'}"
        try:
            enqueued = await notification_dispatcher.enqueue(job_name=job_name, job_factory=_run_notification_flow)
        except Exception as exc:
            enqueued = False
            log.warning(
                "Detection saved but notification scheduling failed",
                event_id=event.frigate_event,
                error=str(exc),
            )
        if not enqueued:
            log.warning("Notification queue saturated; dropping notification job", event_id=event.frigate_event)

    async def _save_detection(
        self,
        event: EventData,
        classification: Dict[str, Any],
        context: Dict[str, Any],
    ) -> tuple[bool, bool] | None:
        """Commit a detection before any optional integration work runs.

        Args:
            event: Parsed event data
            classification: Classification result with audio correlation
            context: Context data (audio_match, weather_data)
        """
        label = classification["label"]
        # Nest-mode dedupe: collapse repeat detections of the same species on a
        # nest camera within nest_dedupe_minutes. The detection_service.save
        # path is upsert-keyed by frigate_event, so two distinct events from
        # the same nesting bird would both land. Skip the save+notify entirely
        # when a same-species detection already exists in the dedupe window.
        camera_role = (settings.frigate.camera_roles or {}).get(event.camera, "feeder")
        if camera_role == "nest" and label:
            async with get_db() as db:
                repo = DetectionRepository(db)
                if await repo.has_recent_detection_for_species(
                    camera=event.camera,
                    display_name=label,
                    within_minutes=settings.frigate.nest_dedupe_minutes,
                ):
                    log.info(
                        "Skipping nest-mode dedupe of repeat detection",
                        event_id=event.frigate_event,
                        camera=event.camera,
                        species=label,
                        dedupe_minutes=settings.frigate.nest_dedupe_minutes,
                    )
                    self._record_drop(
                        event.frigate_event,
                        "nest_mode_dedupe",
                        camera=event.camera,
                        species=label,
                        dedupe_minutes=settings.frigate.nest_dedupe_minutes,
                    )
                    return

        weather_fields = self._extract_weather_fields(context)
        measured_lux = weather_fields["illuminance_lux"]
        if measured_lux is not None:
            # The sensor was read now; it describes this event only if the event is recent.
            measured_lux = illuminance_at_detection(
                measured_lux, detected_at=event.detection_dt, now=datetime.now(timezone.utc)
            )

        # Save detection (upsert)
        outcome = await self.detection_service.save_detection(
            frigate_event=event.frigate_event,
            camera=event.camera,
            start_time=event.start_time_ts,
            **({"end_time": event.end_time_ts} if getattr(event, "end_time_ts", None) is not None else {}),
            classification=classification,
            frigate_score=event.frigate_score,
            sub_label=event.sub_label,
            audio_confirmed=classification["audio_confirmed"],
            audio_species=classification["audio_species"],
            audio_score=classification["audio_score"],
            temperature=weather_fields["temperature"],
            weather_condition=weather_fields["weather_condition"],
            weather_cloud_cover=weather_fields["weather_cloud_cover"],
            weather_wind_speed=weather_fields["weather_wind_speed"],
            weather_wind_direction=weather_fields["weather_wind_direction"],
            weather_precipitation=weather_fields["weather_precipitation"],
            weather_rain=weather_fields["weather_rain"],
            weather_snowfall=weather_fields["weather_snowfall"],
            illuminance_lux=measured_lux,
        )

        if isinstance(outcome, NonBirdSaveRejection):
            self._record_drop(event.frigate_event, "filter_non_bird", camera=event.camera)
            return None
        return outcome

    async def _handle_detection_post_commit(
        self,
        *,
        event: EventData,
        classification: Dict[str, Any],
        snapshot_data: Optional[bytes],
        changed: bool,
        snapshot_source: str | None = None,
    ) -> None:
        """Run optional Frigate and media work after save and notification hand-off."""
        label = classification["label"]
        score = classification["score"]

        if (
            settings.classification.write_frigate_sublabel
            and classification.get("source") != "frigate_fallback"
            and (score >= settings.classification.threshold or classification["audio_confirmed"])
        ):
            try:
                # A failed read counts as held: Frigate can be told later, but not untold.
                saved = await self.detection_service.get_detection_by_frigate_event(event.frigate_event)
                if not await names_a_waiting_capture(saved, label):
                    await frigate_client.set_sublabel(event.frigate_event, label, score=score)
            except Exception as exc:
                log.warning(
                    "Detection saved but Frigate sublabel update failed",
                    event_id=event.frigate_event,
                    error=str(exc),
                )

        if changed:
            # Cache snapshot if we updated the DB (ensures image matches score)
            if snapshot_data:
                snapshot_cached = False
                try:
                    event_context = self._snapshot_context(event)
                    await media_cache.cache_snapshot(
                        event.frigate_event,
                        snapshot_data,
                        source=str(snapshot_source or "frigate_snapshot"),
                        event_hints=high_quality_snapshot_service.extract_event_hints(event_context),
                        **(
                            {"recording_alignment": event.recording_alignment}
                            if getattr(event, "recording_alignment", None)
                            else {}
                        ),
                    )
                    snapshot_cached = True
                except Exception as exc:
                    log.warning(
                        "Detection saved but snapshot cache update failed",
                        event_id=event.frigate_event,
                        error=str(exc),
                    )
                if snapshot_cached and settings.media_cache.high_quality_event_snapshots:
                    try:
                        await high_quality_snapshot_service.schedule_replacement_durable(
                            event.frigate_event,
                            event_data=event_context,
                        )
                    except Exception as exc:
                        log.warning(
                            "Detection saved but high-quality snapshot scheduling failed",
                            event_id=event.frigate_event,
                            error=str(exc),
                        )

            # Trigger auto video classification
            if settings.classification.auto_video_classification:
                from app.services.auto_video_classifier_service import auto_video_classifier

                try:
                    await auto_video_classifier.trigger_classification(
                        event.frigate_event, event.camera, captured_at_epoch=event.start_time_ts
                    )
                except Exception as exc:
                    log.warning(
                        "Detection saved but video classification scheduling failed",
                        event_id=event.frigate_event,
                        error=str(exc),
                    )
        else:
            log.debug(
                "Detection unchanged after upsert",
                event_id=event.frigate_event,
                score=score,
            )
