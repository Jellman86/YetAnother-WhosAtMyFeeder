"""Pure unit tests for live measured health problem derivation."""

from app.models.service_connections import FrigateApiStatus, MqttConnectionStatus, ServiceConnectionsResponse
from app.services.capture_diagnostics_sanitizer import REDACTED_PATH
from app.services.health_problems import derive_measured_health_problems
from app.utils.diagnostic_redaction import REDACTED_VALUE


def _healthy_connections() -> ServiceConnectionsResponse:
    return ServiceConnectionsResponse(
        mqtt=MqttConnectionStatus(
            state="connected",
            server="broker.local",
            port=1883,
            connected_since="2026-12-20T12:00:00Z",
        ),
        frigate=FrigateApiStatus(
            state="reachable",
            url="http://frigate.local:5000",
            checked_at="2026-12-20T12:05:00Z",
            last_success_at="2026-12-20T12:05:00Z",
            availability="online",
        ),
        generated_at="2026-12-20T12:05:00Z",
    )


def _healthy_payload() -> dict:
    return {
        "status": "ok",
        "service": "ya-wamf-backend",
        "version": "2.27.0",
        "ml": {
            "status": "ok",
            "bird_finder": {
                "active": False,
                "model_id": "bird_crop_detector_accurate_rfdetr_nano",
                "provider": "intel_gpu",
                "reason": None,
                "reason_code": None,
                "action": None,
            },
            "models": {
                "bird": {
                    "loaded": True,
                    "runtime": "openvino",
                    "error": None,
                    "labels": {"valid": True},
                }
            },
            "live_image": {"status": "ok", "recovery_active": False},
            "background_image": {"status": "ok", "background_throttled": False, "queued": 0},
            "worker_pools": {
                "live": {"workers": 1, "circuit_open": False, "last_exit_reason": None},
                "background": {"workers": 1, "circuit_open": False, "last_exit_reason": None},
            },
            "runtime_recovery": {"last_recovery": None},
        },
        "db_pool": {"acquire_wait_max_ms": 12.0, "hold_ms_max": 45.0},
        "media_integrity_scan": {"enabled": True, "running": False, "last_run": {"status": "completed", "errors": 0}},
        "media_storage": {
            "available": True,
            "error": None,
            "set_aside_pending": 0,
            "kept_copies": 0,
        },
        "mqtt": {
            "connection_state": "connected",
            "pressure_level": "normal",
            "backlog_wait_active": False,
            "recent_handler_slot_wait_exhaustion": False,
            "stall_recovery_warning_active": False,
            "frigate_availability": {"status": "online"},
        },
        "frigate_api": {"state": "reachable", "last_failure": None},
        "video_classifier": {
            "status": "idle",
            "circuit_open": False,
            "manual_circuit_open": False,
            "maintenance_circuit_open": False,
            "media_misses_common": False,
        },
        "notification_dispatcher": {"dropped_jobs": 0},
        "event_pipeline": {
            "status": "ok",
            "critical_failure_active": False,
            "snapshot_misses_common": False,
        },
        "garden_motion_decode": {
            "state": "software",
            "decoder": "h264",
            "device": None,
            "message": "Decoding on CPU.",
            "consecutive_fallbacks": 0,
            "software_cameras": [],
        },
        "startup_warnings": [],
        "host": {"cpu_count": 4, "effective_cpus": 4.0},
    }


def test_healthy_system_produces_no_measured_problems():
    problems = derive_measured_health_problems(_healthy_payload(), _healthy_connections())
    assert problems == []


def test_historical_error_keys_never_produce_measured_problems():
    health = _healthy_payload()
    # Even if an unrelated historical diagnostics payload is passed inside health, live projection ignores it.
    health["backend_diagnostics"] = {
        "total_events": 12,
        "events": [{"id": "old-1", "severity": "critical", "reason_code": "historical_crash"}],
    }
    health["event_pipeline"]["critical_failures"] = 5
    health["ml"]["runtime_recovery"]["invalid_output_failures"] = 9
    problems = derive_measured_health_problems(health, _healthy_connections())
    assert problems == []


def test_mqtt_disconnected_and_not_configured_and_pressure_conditions():
    conns = _healthy_connections()
    conns = conns.model_copy(
        update={
            "mqtt": conns.mqtt.model_copy(
                update={
                    "state": "disconnected",
                    "last_error": "Connection refused to mqtt://user:supersecret@broker.local:1883 at /config/mqtt.conf",
                }
            )
        }
    )
    problems = derive_measured_health_problems(_healthy_payload(), conns, secrets=("supersecret",))
    mqtt_problem = next(p for p in problems if p.id == "mqtt_disconnected")
    assert mqtt_problem.component == "mqtt"
    assert mqtt_problem.severity == "error"
    assert "supersecret" not in mqtt_problem.summary
    assert "/config/mqtt.conf" not in mqtt_problem.summary
    assert REDACTED_PATH in mqtt_problem.summary

    not_cfg = _healthy_connections()
    not_cfg = not_cfg.model_copy(update={"mqtt": not_cfg.mqtt.model_copy(update={"state": "not_configured"})})
    problems_not_cfg = derive_measured_health_problems(_healthy_payload(), not_cfg)
    assert any(p.id == "mqtt_not_configured" and p.severity == "error" for p in problems_not_cfg)

    health = _healthy_payload()
    health["mqtt"]["pressure_level"] = "critical"
    health["mqtt"]["backlog_wait_active"] = True
    health["mqtt"]["stall_recovery_warning_active"] = True
    problems_degraded = derive_measured_health_problems(health, _healthy_connections())
    ids = {p.id for p in problems_degraded}
    assert {"mqtt_pressure", "mqtt_backlog", "mqtt_frigate_topic_silent"}.issubset(ids)


def test_frigate_unreachable_and_offline_availability():
    conns = _healthy_connections()
    conns = conns.model_copy(
        update={
            "frigate": conns.frigate.model_copy(
                update={
                    "state": "unreachable",
                    "last_failure": "timeout",
                    "availability": "offline",
                }
            )
        }
    )
    problems = derive_measured_health_problems(_healthy_payload(), conns)
    by_id = {p.id: p for p in problems}
    assert "frigate_unreachable" in by_id
    assert by_id["frigate_unreachable"].severity == "error"
    assert "timeout" in by_id["frigate_unreachable"].summary.lower()
    assert "frigate_mqtt_offline" in by_id
    assert by_id["frigate_mqtt_offline"].severity == "error"


def test_missing_or_failed_classifier_model_and_bird_finder_conditions():
    health = _healthy_payload()
    health["ml"]["status"] = "error"
    health["ml"]["models"]["bird"] = {
        "loaded": False,
        "runtime": "onnx",
        "error": "Model file missing at /data/models/bird.onnx with token=secret123",
        "labels": {"valid": False, "status": "mismatch"},
    }
    health["ml"]["bird_finder"] = {
        "active": True,
        "model_id": "bird_crop_detector_accurate_rfdetr_nano",
        "provider": "cpu",
        "reason": "GPU probe failed on /dev/dri/renderD128",
        "action": "Check devices in Settings.",
    }
    problems = derive_measured_health_problems(health, _healthy_connections(), secrets=("secret123",))
    by_id = {p.id: p for p in problems}
    assert "classifier_model_failed" in by_id
    assert by_id["classifier_model_failed"].severity == "error"
    assert "/data/models/bird.onnx" not in by_id["classifier_model_failed"].summary
    assert "secret123" not in by_id["classifier_model_failed"].summary
    assert REDACTED_VALUE in by_id["classifier_model_failed"].summary
    assert "classifier_labels_invalid" in by_id
    assert "bird_finder_cpu_fallback" in by_id
    assert by_id["bird_finder_cpu_fallback"].severity == "warning"


def test_open_circuit_breakers_native_cpu_recovery_and_worker_quarantine():
    health = _healthy_payload()
    health["ml"]["worker_pools"]["live"]["circuit_open"] = True
    health["ml"]["worker_pools"]["background"]["last_exit_reason"] = "native_runtime_quarantined"
    health["ml"]["native_cpu_recovery"] = {
        "live": {"status": "degraded", "reason": "Fell back to CPU worker"},
        "video": {"status": "failed", "reason": "CPU recovery failed"},
    }
    health["video_classifier"]["circuit_open"] = True
    health["video_classifier"]["manual_circuit_open"] = True
    health["video_classifier"]["maintenance_circuit_open"] = True

    problems = derive_measured_health_problems(health, _healthy_connections())
    by_id = {p.id: p for p in problems}
    assert by_id["worker_circuit_open_live"].severity == "error"
    assert by_id["worker_quarantined_background"].severity == "error"
    assert by_id["native_cpu_recovery_live"].severity == "warning"
    assert by_id["native_cpu_recovery_video"].severity == "error"
    assert by_id["video_classifier_circuit_open"].severity == "warning"
    assert by_id["video_classifier_manual_circuit_open"].severity == "warning"
    assert by_id["video_classifier_maintenance_circuit_open"].severity == "warning"


def test_media_restoration_unreadable_recordings_miss_rates_disk_pressure_and_startup_warnings():
    health = _healthy_payload()
    health["media_storage"] = {
        "available": False,
        "error": "No space left on device at /data/media_cache",
        "set_aside_pending": 3,
        "kept_copies": 2,
        "disk_free_bytes": 512 * 1024 * 1024,  # 512 MiB (< 1 GiB -> error)
    }
    health["media_integrity_scan"]["last_run"] = {"status": "completed", "errors": 4}
    health["garden_motion_decode"] = {
        "state": "probe_failed",
        "message": "ffmpeg failed on /data/recordings",
        "consecutive_fallbacks": 3,
    }
    health["event_pipeline"]["snapshot_misses_common"] = True
    health["event_pipeline"]["status"] = "degraded"
    health["event_pipeline"]["critical_failure_active"] = True
    health["video_classifier"]["media_misses_common"] = True
    health["db_pool"] = {"acquire_wait_max_ms": 6200.0, "hold_ms_max": 100.0}
    health["notification_dispatcher"]["dropped_jobs"] = 2
    health["startup_warnings"] = [
        {"phase": "taxonomy", "error": "Failed reading /data/taxonomy.db with api_key=leak-me"},
    ]

    problems = derive_measured_health_problems(health, _healthy_connections(), secrets=("leak-me",))
    by_id = {p.id: p for p in problems}

    assert by_id["media_storage_unavailable"].severity == "error"
    assert "/data/media_cache" not in by_id["media_storage_unavailable"].summary
    assert by_id["media_restoration_pending"].severity == "warning"
    assert by_id["media_kept_copies"].severity == "warning"
    assert by_id["disk_pressure"].severity == "error"
    assert by_id["media_integrity_scan_errors"].severity == "warning"
    assert by_id["motion_recordings_unreadable"].severity == "warning"
    assert "/data/recordings" not in by_id["motion_recordings_unreadable"].summary
    assert by_id["frigate_snapshot_misses_high"].severity == "warning"
    assert by_id["frigate_video_media_misses_high"].severity == "warning"
    assert by_id["event_pipeline_degraded"].severity == "error"
    assert by_id["db_pool_degraded"].severity == "warning"
    assert by_id["notifications_dropped"].severity == "warning"
    assert "startup_warning_0" in by_id
    assert by_id["startup_warning_0"].severity == "warning"
    assert "/data/taxonomy.db" not in by_id["startup_warning_0"].summary
    assert "leak-me" not in by_id["startup_warning_0"].summary


def test_disk_pressure_warning_between_1gib_and_5gib():
    health = _healthy_payload()
    health["media_storage"]["disk_free_bytes"] = 3 * 1024 * 1024 * 1024  # 3 GiB
    problems = derive_measured_health_problems(health, _healthy_connections())
    disk_problem = next(p for p in problems if p.id == "disk_pressure")
    assert disk_problem.severity == "warning"
