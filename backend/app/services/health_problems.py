"""Pure projection of live measured health problems from health and connection readings.

Every problem returned here is derived strictly from currently measured live
subsystem state (`health` and `connections`) and never from historical
`error_diagnostics_history` entries.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from app.models.health_diagnostics import MeasuredHealthProblem, MeasuredHealthProblemSeverity
from app.models.service_connections import ServiceConnectionsResponse
from app.services.capture_diagnostics_sanitizer import sanitize_diagnostic_text

_DB_POOL_DEGRADED_WAIT_MS = 5000.0
_DB_POOL_DEGRADED_HOLD_MS = 5000.0
_DISK_WARNING_FREE_BYTES = 5 * 1024 * 1024 * 1024  # 5 GiB
_DISK_ERROR_FREE_BYTES = 1 * 1024 * 1024 * 1024  # 1 GiB
_DISK_PRESSURE_USED_PERCENT = 90.0


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _clean_text(value: Any, *, secrets: Sequence[str], max_length: int = 512) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return sanitize_diagnostic_text(text, secrets=secrets, max_length=max_length)


def _format_gib(byte_count: float) -> str:
    return f"{byte_count / (1024**3):.1f} GiB"


def _connections_dicts(
    connections: ServiceConnectionsResponse | Mapping[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if isinstance(connections, ServiceConnectionsResponse):
        dumped = connections.model_dump(mode="json")
        return _as_dict(dumped.get("mqtt")), _as_dict(dumped.get("frigate"))
    if isinstance(connections, Mapping):
        return _as_dict(connections.get("mqtt")), _as_dict(connections.get("frigate"))
    return {}, {}


def _collect_connection_problems(
    health: Mapping[str, Any],
    mqtt_conn: dict[str, Any],
    frigate_conn: dict[str, Any],
    *,
    secrets: Sequence[str],
) -> list[MeasuredHealthProblem]:
    problems: list[MeasuredHealthProblem] = []
    mqtt_health = _as_dict(health.get("mqtt"))
    frigate_api = _as_dict(health.get("frigate_api"))

    mqtt_state = str(mqtt_conn.get("state") or mqtt_health.get("connection_state") or "").strip().lower()
    if mqtt_state == "not_configured":
        problems.append(
            MeasuredHealthProblem(
                id="mqtt_not_configured",
                component="mqtt",
                severity="error",
                title="MQTT broker is not configured",
                summary="No MQTT broker address is configured, so live Frigate events cannot arrive.",
                action_hint="Configure the MQTT broker host and credentials in Settings.",
            )
        )
    elif mqtt_state in {"disconnected", "stopped"}:
        detail = _clean_text(mqtt_conn.get("last_error"), secrets=secrets)
        summary = (
            f"MQTT broker session is {mqtt_state}: {detail}"
            if detail
            else f"The MQTT broker session is {mqtt_state} and retrying."
        )
        problems.append(
            MeasuredHealthProblem(
                id="mqtt_disconnected",
                component="mqtt",
                severity="error",
                title="MQTT broker disconnected",
                summary=summary,
                action_hint="Check broker host, port, credentials, and network reachability in Settings.",
            )
        )

    pressure = str(mqtt_health.get("pressure_level") or "").strip().lower()
    if pressure in {"high", "critical"}:
        severity: MeasuredHealthProblemSeverity = "error" if pressure == "critical" else "warning"
        problems.append(
            MeasuredHealthProblem(
                id="mqtt_pressure",
                component="mqtt",
                severity=severity,
                title="MQTT message queue under pressure",
                summary=f"Live MQTT ingest pressure is {pressure}.",
                action_hint="Check classifier throughput and camera event volume.",
            )
        )

    if mqtt_health.get("backlog_wait_active") or mqtt_health.get("recent_handler_slot_wait_exhaustion"):
        problems.append(
            MeasuredHealthProblem(
                id="mqtt_backlog",
                component="mqtt",
                severity="warning",
                title="MQTT handler backlog active",
                summary="Incoming MQTT events are waiting for free handler slots.",
                action_hint="Monitor classification latency and worker pool availability.",
            )
        )

    if mqtt_health.get("stall_recovery_warning_active"):
        problems.append(
            MeasuredHealthProblem(
                id="mqtt_frigate_topic_silent",
                component="mqtt",
                severity="warning",
                title="Frigate MQTT topic is silent",
                summary="BirdNET traffic is active while Frigate events remain silent after reconnects.",
                action_hint="Verify Frigate is publishing events to the configured MQTT topic.",
            )
        )

    frigate_state = str(frigate_conn.get("state") or frigate_api.get("state") or "").strip().lower()
    if frigate_state == "unreachable":
        failure_kind = _clean_text(
            frigate_conn.get("last_failure") or frigate_api.get("last_failure"),
            secrets=secrets,
            max_length=64,
        )
        summary = (
            f"The latest request to Frigate failed ({failure_kind})."
            if failure_kind
            else "The latest request to Frigate failed."
        )
        problems.append(
            MeasuredHealthProblem(
                id="frigate_unreachable",
                component="frigate",
                severity="error",
                title="Frigate API is unreachable",
                summary=summary,
                action_hint="Check the Frigate URL, authentication, and network access in Settings.",
            )
        )

    frigate_avail = (
        str(frigate_conn.get("availability") or _as_dict(mqtt_health.get("frigate_availability")).get("status") or "")
        .strip()
        .lower()
    )
    if frigate_avail == "offline":
        problems.append(
            MeasuredHealthProblem(
                id="frigate_mqtt_offline",
                component="frigate",
                severity="error",
                title="Frigate reported offline on MQTT",
                summary="Frigate announced an offline availability state on MQTT.",
                action_hint="Check that Frigate is running and connected to the MQTT broker.",
            )
        )

    return problems


def _collect_classifier_and_worker_problems(
    health: Mapping[str, Any],
    *,
    secrets: Sequence[str],
) -> list[MeasuredHealthProblem]:
    problems: list[MeasuredHealthProblem] = []
    ml = _as_dict(health.get("ml"))
    if not ml:
        return problems

    models = _as_dict(ml.get("models"))
    bird_model = _as_dict(models.get("bird"))
    explained_ml_error = False

    bird_error = _clean_text(bird_model.get("error"), secrets=secrets)
    if bird_model.get("loaded") is False or bird_error:
        explained_ml_error = True
        summary = (
            f"Active bird classifier model failed to load: {bird_error}"
            if bird_error
            else "Active bird classifier model is not loaded."
        )
        is_catalogue_error = bool(bird_error and "catalogue" in bird_error.lower())
        action_hint = (
            "Refresh or restore /data/species_catalog.db (POST /api/taxonomy/catalogue/refresh or restore from backup), "
            "then check Health diagnostics."
            if is_catalogue_error
            else "Verify or re-download the active bird model in Settings -> Models."
        )
        problems.append(
            MeasuredHealthProblem(
                id="classifier_model_failed",
                component="classifier",
                severity="error",
                title="Bird classifier model failed to load",
                summary=summary,
                action_hint=action_hint,
            )
        )

    labels_info = _as_dict(bird_model.get("labels"))
    labels_status = str(labels_info.get("status") or "").strip().lower()
    if labels_info.get("valid") is False or labels_status in {"invalid", "mismatch", "missing"}:
        explained_ml_error = True
        problems.append(
            MeasuredHealthProblem(
                id="classifier_labels_invalid",
                component="classifier",
                severity="error",
                title="Bird classifier labels could not be verified",
                summary="The active bird model's label file is missing or failed integrity verification.",
                action_hint="Re-download the active bird model in Settings -> Models.",
            )
        )

    # Worker pools: circuit breakers, quarantine, and native CPU recovery.
    worker_pools = _as_dict(ml.get("worker_pools"))
    recovery_by_pool: dict[str, dict[str, Any]] = {}
    for pool_name, raw_state in _as_dict(ml.get("native_cpu_recovery")).items():
        if isinstance(raw_state, dict):
            recovery_by_pool[str(pool_name)] = raw_state

    for pool_name in sorted(worker_pools):
        pool = _as_dict(worker_pools.get(pool_name))
        if not pool:
            continue
        if pool.get("circuit_open") is True:
            explained_ml_error = True
            problems.append(
                MeasuredHealthProblem(
                    id=f"worker_circuit_open_{pool_name}",
                    component="classifier_workers",
                    severity="error",
                    title=f"{pool_name.capitalize()} classifier worker circuit is open",
                    summary=f"The {pool_name} classifier worker pool paused after repeated failures.",
                    action_hint="Inspect recent capture diagnostics or restart the classifier runtime.",
                )
            )
        last_exit = str(pool.get("last_exit_reason") or "").strip().lower()
        if last_exit == "native_runtime_quarantined" or pool.get("quarantined") is True:
            explained_ml_error = True
            problems.append(
                MeasuredHealthProblem(
                    id=f"worker_quarantined_{pool_name}",
                    component="classifier_workers",
                    severity="error",
                    title=f"{pool_name.capitalize()} classifier worker profile is quarantined",
                    summary=(f"The {pool_name} worker pool quarantined its native acceleration profile after a crash."),
                    action_hint="Run provider validation or switch execution provider in Settings.",
                )
            )
        pool_recovery = pool.get("native_cpu_recovery")
        if isinstance(pool_recovery, dict) and pool_name not in recovery_by_pool:
            recovery_by_pool[str(pool_name)] = pool_recovery

    emitted_cpu_recovery = False
    for pool_name in sorted(recovery_by_pool):
        rec = recovery_by_pool[pool_name]
        rec_status = str(rec.get("status") or "").strip().lower()
        if rec_status in {"degraded", "recovering", "failed", "active"} or rec.get("active") is True:
            emitted_cpu_recovery = True
            if rec_status == "failed":
                explained_ml_error = True
            severity: MeasuredHealthProblemSeverity = "error" if rec_status == "failed" else "warning"
            reason = _clean_text(rec.get("reason") or rec.get("error"), secrets=secrets)
            summary = (
                f"{pool_name.capitalize()} worker CPU recovery is {rec_status}: {reason}"
                if reason
                else f"{pool_name.capitalize()} worker is running in CPU recovery ({rec_status or 'active'})."
            )
            problems.append(
                MeasuredHealthProblem(
                    id=f"native_cpu_recovery_{pool_name}",
                    component="classifier_workers",
                    severity=severity,
                    title=f"{pool_name.capitalize()} worker is in CPU recovery",
                    summary=summary,
                    action_hint="Validate your accelerator profile in Settings to return from CPU fallback.",
                )
            )

    last_recovery = _as_dict(_as_dict(ml.get("runtime_recovery")).get("last_recovery"))
    last_recovery_status = str(last_recovery.get("status") or "").strip().lower()
    if not emitted_cpu_recovery and last_recovery_status in {"failed", "recovering", "degraded"}:
        if last_recovery_status == "failed":
            explained_ml_error = True
        severity = "error" if last_recovery_status == "failed" else "warning"
        reason = _clean_text(last_recovery.get("reason") or last_recovery.get("error"), secrets=secrets)
        summary = (
            f"Classifier runtime recovery is {last_recovery_status}: {reason}"
            if reason
            else f"Classifier runtime recovery is {last_recovery_status}."
        )
        problems.append(
            MeasuredHealthProblem(
                id="runtime_recovery_degraded",
                component="classifier_workers",
                severity=severity,
                title="Classifier runtime recovery active",
                summary=summary,
                action_hint="Review execution provider settings and runtime health.",
            )
        )

    live_image = _as_dict(ml.get("live_image"))
    live_image_status = str(live_image.get("status") or "").strip().lower()
    if not emitted_cpu_recovery and (
        live_image.get("recovery_active") is True or live_image_status not in {"", "ok", "healthy"}
    ):
        problems.append(
            MeasuredHealthProblem(
                id="classifier_live_image_degraded",
                component="classifier",
                severity="error" if live_image_status == "error" else "warning",
                title="Live image classification is degraded",
                summary=f"Live image classification is currently {live_image_status or 'recovering'}.",
                action_hint="Check active worker pools and accelerator health in Settings.",
            )
        )

    if str(ml.get("status") or "").strip().lower() == "error" and not explained_ml_error:
        problems.append(
            MeasuredHealthProblem(
                id="classifier_unhealthy",
                component="classifier",
                severity="error",
                title="Bird classifier runtime is unhealthy",
                summary="The active bird classification runtime is reporting an error state.",
                action_hint="Inspect active model installation and execution provider settings.",
            )
        )

    bird_finder = _as_dict(ml.get("bird_finder"))
    if bird_finder.get("active") is True:
        reason = _clean_text(bird_finder.get("reason"), secrets=secrets)
        action = _clean_text(bird_finder.get("action"), secrets=secrets, max_length=256)
        problems.append(
            MeasuredHealthProblem(
                id="bird_finder_cpu_fallback",
                component="bird_finder",
                severity="warning",
                title="Bird finder is running on CPU",
                summary=reason or "The configured bird finder fell back to CPU execution.",
                action_hint=action or "Run device checks for the bird finder in Settings.",
            )
        )
    elif (
        bird_finder.get("installed") is False
        or bird_finder.get("chosen_installed") is False
        or str(bird_finder.get("status") or "").strip().lower() in {"missing", "error", "failed"}
    ):
        bf_status = str(bird_finder.get("status") or "missing").strip().lower()
        reason = _clean_text(bird_finder.get("reason") or bird_finder.get("error"), secrets=secrets)
        problems.append(
            MeasuredHealthProblem(
                id="bird_finder_unavailable",
                component="bird_finder",
                severity="error" if bf_status in {"error", "failed"} else "warning",
                title="Bird finder is unavailable",
                summary=reason or f"The selected bird finder is currently {bf_status}.",
                action_hint="Download or verify the bird finder model in Settings -> Models.",
            )
        )

    return problems


def _collect_video_and_pipeline_problems(health: Mapping[str, Any]) -> list[MeasuredHealthProblem]:
    problems: list[MeasuredHealthProblem] = []
    video = _as_dict(health.get("video_classifier"))

    if video.get("circuit_open") is True:
        problems.append(
            MeasuredHealthProblem(
                id="video_classifier_circuit_open",
                component="video_classifier",
                severity="warning",
                title="Automatic video classification circuit is open",
                summary="Automatic video classification is temporarily paused after repeated failures.",
                action_hint="Inspect recent capture diagnostics for clip decode or worker failures.",
            )
        )
    if video.get("manual_circuit_open") is True:
        problems.append(
            MeasuredHealthProblem(
                id="video_classifier_manual_circuit_open",
                component="video_classifier",
                severity="warning",
                title="Manual video reclassification circuit is open",
                summary="Manual video reclassification is temporarily paused after repeated failures.",
                action_hint="Wait for the cooldown to expire or check worker health.",
            )
        )
    if video.get("maintenance_circuit_open") is True:
        problems.append(
            MeasuredHealthProblem(
                id="video_classifier_maintenance_circuit_open",
                component="video_classifier",
                severity="warning",
                title="Maintenance video analysis circuit is open",
                summary="Background maintenance video analysis is temporarily paused after repeated failures.",
                action_hint="Check clip availability and worker health before retrying batch analysis.",
            )
        )
    if video.get("media_misses_common") is True:
        problems.append(
            MeasuredHealthProblem(
                id="frigate_video_media_misses_high",
                component="video_classifier",
                severity="warning",
                title="High Frigate clip miss rate",
                summary="Frigate events or clips are frequently missing during video classification.",
                action_hint="Check Frigate clip retention and recording settings.",
            )
        )

    pipeline = _as_dict(health.get("event_pipeline"))
    if pipeline.get("snapshot_misses_common") is True:
        problems.append(
            MeasuredHealthProblem(
                id="frigate_snapshot_misses_high",
                component="event_pipeline",
                severity="warning",
                title="High Frigate snapshot miss rate",
                summary="Frigate snapshots are frequently unavailable when detections arrive.",
                action_hint="Check Frigate snapshot retention and event delivery latency.",
            )
        )
    if str(pipeline.get("status") or "").strip().lower() == "degraded" or pipeline.get("critical_failure_active"):
        is_critical = bool(pipeline.get("critical_failure_active"))
        problems.append(
            MeasuredHealthProblem(
                id="event_pipeline_degraded",
                component="event_pipeline",
                severity="error" if is_critical else "warning",
                title="Detection pipeline is degraded",
                summary=(
                    "Critical snapshot classification or save failures are actively occurring."
                    if is_critical
                    else "The live detection pipeline is currently degraded."
                ),
                action_hint="Inspect recent capture diagnostic logs to see which pipeline stage is failing.",
            )
        )

    db_pool = _as_dict(health.get("db_pool"))
    wait_ms = float(db_pool.get("acquire_wait_max_ms") or 0.0)
    hold_ms = float(db_pool.get("hold_ms_max") or 0.0)
    if wait_ms >= _DB_POOL_DEGRADED_WAIT_MS or hold_ms >= _DB_POOL_DEGRADED_HOLD_MS:
        problems.append(
            MeasuredHealthProblem(
                id="db_pool_degraded",
                component="database",
                severity="warning",
                title="Database pool experiencing contention",
                summary=f"Recent SQLite pool wait ({wait_ms:.0f} ms) or hold ({hold_ms:.0f} ms) exceeded thresholds.",
                action_hint="Check disk I/O contention and concurrent background maintenance jobs.",
            )
        )

    notif = _as_dict(health.get("notification_dispatcher"))
    dropped_jobs = int(notif.get("dropped_jobs") or 0)
    if dropped_jobs > 0:
        problems.append(
            MeasuredHealthProblem(
                id="notifications_dropped",
                component="notifications",
                severity="warning",
                title="Notifications were dropped",
                summary=f"{dropped_jobs} notification job(s) were dropped while the dispatcher queue was saturated.",
                action_hint="Check notification channel latency and provider availability.",
            )
        )

    return problems


def _collect_storage_and_startup_problems(
    health: Mapping[str, Any],
    *,
    secrets: Sequence[str],
) -> list[MeasuredHealthProblem]:
    problems: list[MeasuredHealthProblem] = []
    media_storage = _as_dict(health.get("media_storage"))

    if media_storage.get("available") is False:
        err = _clean_text(media_storage.get("error"), secrets=secrets)
        problems.append(
            MeasuredHealthProblem(
                id="media_storage_unavailable",
                component="media_storage",
                severity="error",
                title="Media storage is unavailable",
                summary=err or "The media cache directory cannot be written.",
                action_hint="Check disk space, mount status, and directory permissions for /data.",
            )
        )

    pending_restore = int(media_storage.get("set_aside_pending") or 0)
    if pending_restore > 0:
        problems.append(
            MeasuredHealthProblem(
                id="media_restoration_pending",
                component="media_storage",
                severity="warning",
                title="Media files waiting to be restored",
                summary=f"{pending_restore} file(s) set aside during cleanup are waiting to be restored.",
                action_hint="Allow cleanup recovery to complete or inspect media cache permissions.",
            )
        )

    kept_copies = int(media_storage.get("kept_copies") or 0)
    if kept_copies > 0:
        problems.append(
            MeasuredHealthProblem(
                id="media_kept_copies",
                component="media_storage",
                severity="warning",
                title="Recovery copies remain in media storage",
                summary=f"{kept_copies} recovery copy file(s) remain beside newer media files.",
                action_hint="Let scheduled storage cleanup reconcile recovery copies.",
            )
        )

    # Disk pressure check from explicit media_storage / host readings.
    host = _as_dict(health.get("host"))
    disk_free_raw = media_storage.get("disk_free_bytes")
    if disk_free_raw is None:
        disk_free_raw = host.get("disk_free_bytes")
    disk_used_pct_raw = media_storage.get("disk_used_percent")
    if disk_used_pct_raw is None:
        disk_used_pct_raw = host.get("disk_used_percent")
    explicit_pressure = bool(
        media_storage.get("disk_pressure") or media_storage.get("low_disk_space") or host.get("disk_pressure")
    )

    disk_severity: MeasuredHealthProblemSeverity | None = None
    disk_summary: str | None = None
    if isinstance(disk_free_raw, (int, float)) and not isinstance(disk_free_raw, bool):
        if disk_free_raw < _DISK_ERROR_FREE_BYTES:
            disk_severity = "error"
            disk_summary = f"Critically low free disk space ({_format_gib(float(disk_free_raw))} remaining)."
        elif disk_free_raw < _DISK_WARNING_FREE_BYTES:
            disk_severity = "warning"
            disk_summary = f"Low free disk space ({_format_gib(float(disk_free_raw))} remaining)."
    if (
        disk_severity is None
        and isinstance(disk_used_pct_raw, (int, float))
        and not isinstance(disk_used_pct_raw, bool)
    ):
        if disk_used_pct_raw >= 95.0:
            disk_severity = "error"
            disk_summary = f"Disk utilization is critically high ({disk_used_pct_raw:.1f}% used)."
        elif disk_used_pct_raw >= _DISK_PRESSURE_USED_PERCENT:
            disk_severity = "warning"
            disk_summary = f"Disk utilization is high ({disk_used_pct_raw:.1f}% used)."
    if disk_severity is None and explicit_pressure:
        disk_severity = "warning"
        disk_summary = "Low free disk space was detected on storage."

    if disk_severity is not None and disk_summary is not None:
        problems.append(
            MeasuredHealthProblem(
                id="disk_pressure",
                component="media_storage",
                severity=disk_severity,
                title="Disk space is running low",
                summary=disk_summary,
                action_hint="Free disk space or tighten media retention limits in Settings.",
            )
        )

    integrity_last = _as_dict(_as_dict(health.get("media_integrity_scan")).get("last_run"))
    integrity_errors = int(integrity_last.get("errors") or 0)
    if integrity_errors > 0:
        problems.append(
            MeasuredHealthProblem(
                id="media_integrity_scan_errors",
                component="media_storage",
                severity="warning",
                title="Unreadable recordings during media integrity scan",
                summary=f"The latest media integrity scan reported {integrity_errors} unreadable or errored item(s).",
                action_hint="Check Frigate recording retention and storage health.",
            )
        )

    motion_decode = _as_dict(health.get("garden_motion_decode"))
    motion_state = str(motion_decode.get("state") or "").strip().lower()
    if motion_state in {"probe_failed", "unavailable", "error"}:
        msg = _clean_text(motion_decode.get("message"), secrets=secrets)
        problems.append(
            MeasuredHealthProblem(
                id="motion_recordings_unreadable",
                component="garden_motion",
                severity="warning",
                title="Motion recordings decoder failed",
                summary=msg or f"Garden motion recording decoder is in state '{motion_state}'.",
                action_hint="Check FFmpeg and GPU/VA-API access for Garden motion recordings.",
            )
        )

    startup_warnings = health.get("startup_warnings")
    if isinstance(startup_warnings, list):
        for idx, raw_warning in enumerate(startup_warnings):
            if isinstance(raw_warning, dict):
                phase = _clean_text(raw_warning.get("phase"), secrets=secrets, max_length=64) or "startup"
                error = _clean_text(raw_warning.get("error") or raw_warning.get("message"), secrets=secrets)
                summary = (
                    f"Startup phase '{phase}' reported a warning: {error}"
                    if error
                    else f"Startup phase '{phase}' reported a warning."
                )
            else:
                error = _clean_text(raw_warning, secrets=secrets)
                summary = error or "A non-fatal startup warning was recorded."
            problems.append(
                MeasuredHealthProblem(
                    id=f"startup_warning_{idx}",
                    component="startup",
                    severity="warning",
                    title="Startup warning recorded",
                    summary=summary,
                    action_hint="Review startup configuration and logs if the affected feature is needed.",
                )
            )

    return problems


def derive_measured_health_problems(
    health: Mapping[str, Any] | None,
    connections: ServiceConnectionsResponse | Mapping[str, Any] | None = None,
    *,
    secrets: Sequence[str] = (),
) -> list[MeasuredHealthProblem]:
    """Derive live measured health problems from current ``health`` and ``connections`` snapshots."""
    health_map: Mapping[str, Any] = health if isinstance(health, Mapping) else {}
    mqtt_conn, frigate_conn = _connections_dicts(connections)

    return [
        *_collect_connection_problems(health_map, mqtt_conn, frigate_conn, secrets=secrets),
        *_collect_classifier_and_worker_problems(health_map, secrets=secrets),
        *_collect_video_and_pipeline_problems(health_map),
        *_collect_storage_and_startup_problems(health_map, secrets=secrets),
    ]
