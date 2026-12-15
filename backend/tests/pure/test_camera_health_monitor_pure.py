import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import app.config as config_module
from app.config import Settings
from app.services.camera_health_monitor import (
    RETRY_BACKOFF_SECONDS,
    CameraOfflineTracker,
    format_duration,
    parse_monitored_camera_states,
)


class FakeClock:
    def __init__(self, start_mono: float = 1000.0, start_utc: datetime | None = None) -> None:
        self.mono = start_mono
        self.utc = start_utc or datetime(2026, 7, 1, 12, 0, 0, tzinfo=timezone.utc)

    def monotonic(self) -> float:
        return self.mono

    def now_utc(self) -> datetime:
        return self.utc

    def advance(self, seconds: float) -> None:
        self.mono += seconds
        self.utc = self.utc + timedelta(seconds=seconds)


@pytest.mark.parametrize(
    "seconds,expected",
    [
        (0, "0 s"),
        (45, "45 s"),
        (90, "1 min 30 s"),
        (120, "2 min"),
        (900, "15 min"),
        (3600, "1 h"),
        (3900, "1 h 5 min"),
    ],
)
def test_format_duration(seconds: int, expected: str):
    assert format_duration(seconds) == expected


def test_parse_monitored_camera_states_classifies_statuses_and_disabled_guards():
    payload = {
        "cameras": {
            "feeder_cam": {"camera_fps": 12.5},
            "down_cam": {"camera_fps": 0},
            "missing_fps": {"process_fps": 5.0},
            "bool_fps": {"camera_fps": False},
            "disabled_flag": {"camera_fps": 0, "enabled": False},
            "disabled_no_pids": {
                "camera_fps": 0,
                "detection_enabled": False,
                "pid": None,
                "capture_pid": None,
                "ffmpeg_pid": None,
            },
            "detection_off_still_capturing": {
                "camera_fps": 0,
                "detection_enabled": False,
                "pid": None,
                "capture_pid": 4321,
                "ffmpeg_pid": None,
            },
            "../bad_name": {"camera_fps": 0},
        }
    }

    parsed = parse_monitored_camera_states(payload)

    assert parsed == {
        "feeder_cam": "online",
        "down_cam": "offline",
        "missing_fps": "unknown",
        "bool_fps": "unknown",
        "disabled_flag": "disabled",
        "disabled_no_pids": "disabled",
        "detection_off_still_capturing": "offline",
    }


def test_parse_monitored_camera_states_respects_configured_scope():
    payload = {
        "cameras": {
            "feeder_cam": {"camera_fps": 0},
            "driveway_cam": {"camera_fps": 0},
        }
    }

    assert parse_monitored_camera_states(payload, configured_cameras=["feeder_cam"]) == {"feeder_cam": "offline"}
    assert parse_monitored_camera_states(payload, configured_cameras=[]) == {
        "feeder_cam": "offline",
        "driveway_cam": "offline",
    }


def test_tracker_suppresses_brief_blip_below_grace_window():
    clock = FakeClock()
    tracker = CameraOfflineTracker(monotonic_clock=clock.monotonic, utc_clock=clock.now_utc)

    assert tracker.observe({"feeder": "offline"}, grace_seconds=120, notify_recovery=True) == []
    clock.advance(90)
    assert tracker.observe({"feeder": "offline"}, grace_seconds=120, notify_recovery=True) == []
    clock.advance(20)
    assert tracker.observe({"feeder": "online"}, grace_seconds=120, notify_recovery=True) == []


def test_tracker_emits_single_offline_alert_then_single_recovery_alert():
    clock = FakeClock()
    tracker = CameraOfflineTracker(monotonic_clock=clock.monotonic, utc_clock=clock.now_utc)

    assert tracker.observe({"feeder": "offline"}, grace_seconds=120, notify_recovery=True) == []

    clock.advance(120)
    events = tracker.observe({"feeder": "offline"}, grace_seconds=120, notify_recovery=True)
    assert len(events) == 1
    assert events[0].kind == "offline"
    assert events[0].camera == "feeder"
    assert events[0].duration_seconds == 120
    tracker.mark_offline_alert_result("feeder", delivered=True, now_mono=clock.monotonic())

    # Further offline polls remain silent once alerted.
    clock.advance(600)
    assert tracker.observe({"feeder": "offline"}, grace_seconds=120, notify_recovery=True) == []

    # Recovery fires once with total outage duration.
    clock.advance(30)
    recovery = tracker.observe({"feeder": "online"}, grace_seconds=120, notify_recovery=True)
    assert len(recovery) == 1
    assert recovery[0].kind == "online"
    assert recovery[0].camera == "feeder"
    assert recovery[0].duration_seconds == 750
    tracker.mark_recovery_alert_result("feeder", delivered=True, now_mono=clock.monotonic())

    # Subsequent online polls stay silent.
    clock.advance(30)
    assert tracker.observe({"feeder": "online"}, grace_seconds=120, notify_recovery=True) == []


def test_tracker_recovery_delivery_failure_retries_after_backoff_and_handles_relapse():
    clock = FakeClock()
    tracker = CameraOfflineTracker(
        monotonic_clock=clock.monotonic,
        utc_clock=clock.now_utc,
        retry_backoff_seconds=RETRY_BACKOFF_SECONDS,
    )

    tracker.observe({"feeder": "offline"}, grace_seconds=60, notify_recovery=True)
    clock.advance(60)
    assert [e.kind for e in tracker.observe({"feeder": "offline"}, grace_seconds=60, notify_recovery=True)] == [
        "offline"
    ]
    tracker.mark_offline_alert_result("feeder", delivered=True, now_mono=clock.monotonic())

    # Camera recovers, but outbound delivery fails transiently.
    clock.advance(30)
    recovery = tracker.observe({"feeder": "online"}, grace_seconds=60, notify_recovery=True)
    assert [(e.kind, e.duration_seconds) for e in recovery] == [("online", 90)]
    tracker.mark_recovery_alert_result("feeder", delivered=False, now_mono=clock.monotonic())

    # Silent until retry backoff elapses.
    clock.advance(RETRY_BACKOFF_SECONDS - 1)
    assert tracker.observe({"feeder": "online"}, grace_seconds=60, notify_recovery=True) == []

    # Retries once backoff elapses with the recorded outage duration.
    clock.advance(1)
    retry = tracker.observe({"feeder": "online"}, grace_seconds=60, notify_recovery=True)
    assert [(e.kind, e.duration_seconds) for e in retry] == [("online", 90)]
    tracker.mark_recovery_alert_result("feeder", delivered=False, now_mono=clock.monotonic())

    # If the camera drops offline again before recovery succeeds, no duplicate offline alert fires.
    clock.advance(10)
    assert tracker.observe({"feeder": "offline"}, grace_seconds=60, notify_recovery=True) == []

    # When it stabilizes online again, recovery emits immediately with updated total outage duration.
    clock.advance(20)
    final_recovery = tracker.observe({"feeder": "online"}, grace_seconds=60, notify_recovery=True)
    assert [(e.kind, e.duration_seconds) for e in final_recovery] == [("online", 90 + int(RETRY_BACKOFF_SECONDS) + 30)]
    tracker.mark_recovery_alert_result("feeder", delivered=True, now_mono=clock.monotonic())

    clock.advance(30)
    assert tracker.observe({"feeder": "online"}, grace_seconds=60, notify_recovery=True) == []


def test_tracker_suppresses_recovery_when_disabled_and_allows_future_outage():
    clock = FakeClock()
    tracker = CameraOfflineTracker(monotonic_clock=clock.monotonic, utc_clock=clock.now_utc)

    tracker.observe({"feeder": "offline"}, grace_seconds=60, notify_recovery=False)
    clock.advance(60)
    events = tracker.observe({"feeder": "offline"}, grace_seconds=60, notify_recovery=False)
    assert [e.kind for e in events] == ["offline"]
    tracker.mark_offline_alert_result("feeder", delivered=True, now_mono=clock.monotonic())

    clock.advance(30)
    assert tracker.observe({"feeder": "online"}, grace_seconds=60, notify_recovery=False) == []

    # A second outage later should alert again after the grace window.
    clock.advance(30)
    assert tracker.observe({"feeder": "offline"}, grace_seconds=60, notify_recovery=False) == []
    clock.advance(60)
    second_events = tracker.observe({"feeder": "offline"}, grace_seconds=60, notify_recovery=False)
    assert [e.kind for e in second_events] == ["offline"]


def test_tracker_pause_all_resets_unalerted_timers_but_preserves_alerted_state():
    clock = FakeClock()
    tracker = CameraOfflineTracker(monotonic_clock=clock.monotonic, utc_clock=clock.now_utc)

    # cam_a alerts before Frigate drops; cam_b is mid-grace window.
    tracker.observe({"cam_a": "offline"}, grace_seconds=60, notify_recovery=True)
    clock.advance(60)
    events = tracker.observe({"cam_a": "offline", "cam_b": "offline"}, grace_seconds=60, notify_recovery=True)
    assert [(e.camera, e.kind) for e in events] == [("cam_a", "offline")]
    tracker.mark_offline_alert_result("cam_a", delivered=True, now_mono=clock.monotonic())

    # Advance 45s (cam_b at 45/60s), then Frigate drops.
    clock.advance(45)
    tracker.pause_all(clock.monotonic())

    # 30s later Frigate returns: cam_b gets a fresh grace window, while cam_a recovers.
    clock.advance(30)
    resumed = tracker.observe({"cam_a": "online", "cam_b": "offline"}, grace_seconds=60, notify_recovery=True)
    assert [(e.camera, e.kind) for e in resumed] == [("cam_a", "online")]
    tracker.mark_recovery_alert_result("cam_a", delivered=True, now_mono=clock.monotonic())

    # 30s later cam_b is only 30s into its fresh window -> still silent.
    clock.advance(30)
    assert tracker.observe({"cam_a": "online", "cam_b": "offline"}, grace_seconds=60, notify_recovery=True) == []

    # 30s more (60s fresh window elapsed) -> cam_b alerts.
    clock.advance(30)
    later = tracker.observe({"cam_a": "online", "cam_b": "offline"}, grace_seconds=60, notify_recovery=True)
    assert [(e.camera, e.kind) for e in later] == [("cam_b", "offline")]


def test_tracker_disabled_unknown_and_missing_cameras_clear_unalerted_timers():
    clock = FakeClock()
    tracker = CameraOfflineTracker(monotonic_clock=clock.monotonic, utc_clock=clock.now_utc)

    tracker.observe(
        {"cam_a": "offline", "cam_b": "offline", "cam_c": "offline"}, grace_seconds=60, notify_recovery=True
    )
    clock.advance(40)
    # cam_a becomes disabled; cam_b reports unknown FPS; cam_c is temporarily absent from /api/stats.
    assert tracker.observe({"cam_a": "disabled", "cam_b": "unknown"}, grace_seconds=60, notify_recovery=True) == []

    clock.advance(40)
    # All three timers were cleared, so none immediately fires at t=80.
    assert (
        tracker.observe(
            {"cam_a": "disabled", "cam_b": "offline", "cam_c": "offline"},
            grace_seconds=60,
            notify_recovery=True,
        )
        == []
    )


def test_tracker_delivery_failure_retries_only_after_backoff():
    clock = FakeClock()
    tracker = CameraOfflineTracker(
        monotonic_clock=clock.monotonic,
        utc_clock=clock.now_utc,
        retry_backoff_seconds=RETRY_BACKOFF_SECONDS,
    )

    tracker.observe({"feeder": "offline"}, grace_seconds=60, notify_recovery=True)
    clock.advance(60)
    first = tracker.observe({"feeder": "offline"}, grace_seconds=60, notify_recovery=True)
    assert len(first) == 1
    tracker.mark_offline_alert_result("feeder", delivered=False, now_mono=clock.monotonic())

    # Before backoff elapses, no retry is emitted.
    clock.advance(RETRY_BACKOFF_SECONDS - 1)
    assert tracker.observe({"feeder": "offline"}, grace_seconds=60, notify_recovery=True) == []

    # Once backoff elapses, retry is emitted.
    clock.advance(1)
    retry = tracker.observe({"feeder": "offline"}, grace_seconds=60, notify_recovery=True)
    assert len(retry) == 1
    assert retry[0].kind == "offline"
    tracker.mark_offline_alert_result("feeder", delivered=True, now_mono=clock.monotonic())

    # After successful delivery, stays silent.
    clock.advance(RETRY_BACKOFF_SECONDS + 60)
    assert tracker.observe({"feeder": "offline"}, grace_seconds=60, notify_recovery=True) == []


def test_tracker_reset_clears_state():
    clock = FakeClock()
    tracker = CameraOfflineTracker(monotonic_clock=clock.monotonic, utc_clock=clock.now_utc)

    tracker.observe({"feeder": "offline"}, grace_seconds=60, notify_recovery=True)
    clock.advance(60)
    assert len(tracker.observe({"feeder": "offline"}, grace_seconds=60, notify_recovery=True)) == 1
    tracker.mark_offline_alert_result("feeder", delivered=True, now_mono=clock.monotonic())

    tracker.reset()
    clock.advance(30)
    # No recovery alert after reset.
    assert tracker.observe({"feeder": "online"}, grace_seconds=60, notify_recovery=True) == []


def test_camera_offline_env_overrides_config_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps(
            {
                "notifications": {
                    "camera_offline_enabled": False,
                    "camera_offline_grace_seconds": 180,
                    "camera_offline_notify_recovery": True,
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(config_module, "CONFIG_PATH", config_path)
    monkeypatch.setenv("NOTIFICATIONS__CAMERA_OFFLINE_ENABLED", " true ")
    monkeypatch.setenv("NOTIFICATIONS__CAMERA_OFFLINE_GRACE_SECONDS", "360")
    monkeypatch.setenv("NOTIFICATIONS__CAMERA_OFFLINE_NOTIFY_RECOVERY", " false ")

    loaded = Settings.load()
    assert loaded.notifications.camera_offline_enabled is True
    assert loaded.notifications.camera_offline_grace_seconds == 360
    assert loaded.notifications.camera_offline_notify_recovery is False


@pytest.mark.parametrize("bad_env_value", ["", "   ", "soon", "10", "29", "3601", "9999", "120.5"])
def test_camera_offline_grace_env_invalid_values_fall_back_to_default(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    bad_env_value: str,
):
    config_path = tmp_path / "config.json"
    config_path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(config_module, "CONFIG_PATH", config_path)
    monkeypatch.setenv("NOTIFICATIONS__CAMERA_OFFLINE_GRACE_SECONDS", bad_env_value)

    loaded = Settings.load()
    assert loaded.notifications.camera_offline_grace_seconds == 120


@pytest.mark.parametrize("bad_file_value", ["", "soon", True, False, 10, 29, 3601, 9999, 120.5, None])
def test_camera_offline_grace_config_json_invalid_values_fall_back_to_default(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    bad_file_value,
):
    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps({"notifications": {"camera_offline_grace_seconds": bad_file_value}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(config_module, "CONFIG_PATH", config_path)
    monkeypatch.delenv("NOTIFICATIONS__CAMERA_OFFLINE_GRACE_SECONDS", raising=False)

    loaded = Settings.load()
    assert loaded.notifications.camera_offline_grace_seconds == 120


@pytest.mark.parametrize("bad_bool", ["", "   ", "invalid", "yesplease", "2"])
def test_camera_offline_bool_env_invalid_values_fall_back_to_defaults(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    bad_bool: str,
):
    config_path = tmp_path / "config.json"
    config_path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(config_module, "CONFIG_PATH", config_path)
    monkeypatch.setenv("NOTIFICATIONS__CAMERA_OFFLINE_ENABLED", bad_bool)
    monkeypatch.setenv("NOTIFICATIONS__CAMERA_OFFLINE_NOTIFY_RECOVERY", bad_bool)

    loaded = Settings.load()
    assert loaded.notifications.camera_offline_enabled is False
    assert loaded.notifications.camera_offline_notify_recovery is True


@pytest.mark.parametrize("bad_bool", ["", "invalid", 2, [], {}, None])
def test_camera_offline_bool_config_json_invalid_values_fall_back_to_defaults(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    bad_bool,
):
    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps(
            {
                "notifications": {
                    "camera_offline_enabled": bad_bool,
                    "camera_offline_notify_recovery": bad_bool,
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(config_module, "CONFIG_PATH", config_path)
    monkeypatch.delenv("NOTIFICATIONS__CAMERA_OFFLINE_ENABLED", raising=False)
    monkeypatch.delenv("NOTIFICATIONS__CAMERA_OFFLINE_NOTIFY_RECOVERY", raising=False)

    loaded = Settings.load()
    assert loaded.notifications.camera_offline_enabled is False
    assert loaded.notifications.camera_offline_notify_recovery is True
