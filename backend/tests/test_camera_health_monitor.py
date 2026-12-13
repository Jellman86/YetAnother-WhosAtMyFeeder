import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import pytest_asyncio

import app.config as config_module
from app.config import Settings, settings
from app.main import app
from app.services.camera_health_monitor import (
    CAMERA_HEALTH_DISCORD_FOOTER,
    CAMERA_OFFLINE_DISCORD_COLOR,
    CAMERA_OFFLINE_TELEGRAM_ICON,
    CAMERA_ONLINE_DISCORD_COLOR,
    CAMERA_ONLINE_TELEGRAM_ICON,
    RETRY_BACKOFF_SECONDS,
    CameraAlertEvent,
    CameraHealthMonitor,
    CameraOfflineTracker,
    format_duration,
    monitored_camera_scope,
    parse_monitored_camera_states,
)
from app.services.notifications.message import DeliveryResult
from app.services.settings_update import publish_settings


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


@pytest_asyncio.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client


@pytest.fixture
def restore_settings():
    snapshot = settings.model_copy(deep=True)
    yield
    publish_settings(settings, snapshot)


# ---------------------------------------------------------------------------
# Pure parser & formatter tests
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Pure state machine tests
# ---------------------------------------------------------------------------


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

    # Subsequent online polls stay silent.
    clock.advance(30)
    assert tracker.observe({"feeder": "online"}, grace_seconds=120, notify_recovery=True) == []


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

    # 30s later cam_b is only 30s into its fresh window -> still silent.
    clock.advance(30)
    assert tracker.observe({"cam_a": "online", "cam_b": "offline"}, grace_seconds=60, notify_recovery=True) == []

    # 30s more (60s fresh window elapsed) -> cam_b alerts.
    clock.advance(30)
    later = tracker.observe({"cam_a": "online", "cam_b": "offline"}, grace_seconds=60, notify_recovery=True)
    assert [(e.camera, e.kind) for e in later] == [("cam_b", "offline")]


def test_tracker_disabled_and_unknown_cameras_never_alert():
    clock = FakeClock()
    tracker = CameraOfflineTracker(monotonic_clock=clock.monotonic, utc_clock=clock.now_utc)

    tracker.observe({"cam_a": "offline", "cam_b": "offline"}, grace_seconds=60, notify_recovery=True)
    clock.advance(40)
    # cam_a becomes disabled; cam_b reports unknown FPS.
    assert tracker.observe({"cam_a": "disabled", "cam_b": "unknown"}, grace_seconds=60, notify_recovery=True) == []

    clock.advance(40)
    # Both timers were cleared, so neither immediately fires at t=80.
    assert tracker.observe({"cam_a": "disabled", "cam_b": "offline"}, grace_seconds=60, notify_recovery=True) == []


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


# ---------------------------------------------------------------------------
# Transport dispatch & monitor polling tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_monitor_dispatches_localized_alerts_bypassing_bird_filters_and_cooldown(
    monkeypatch: pytest.MonkeyPatch,
    restore_settings,
):
    # Enable restrictive bird filters, silent mode, cooldown, and email only_on_end:
    # camera health alerts must bypass all of them.
    settings.notifications.mode = "silent"
    settings.notifications.notification_cooldown_minutes = 60
    settings.notifications.filters.species_mode = "whitelist"
    settings.notifications.filters.species_whitelist = ["Only Rare Bird"]
    settings.notifications.filters.min_confidence = 0.99
    settings.notifications.filters.audio_confirmed_only = True
    settings.notifications.notification_language = "de"
    settings.notifications.instance_url = "https://feeder.example.com"

    settings.notifications.discord.enabled = True
    settings.notifications.discord.webhook_url = "https://discord.example/api/webhooks/123/secret"
    settings.notifications.discord.username = "YA-WAMF"

    settings.notifications.pushover.enabled = True
    settings.notifications.pushover.api_token = "pushover-token"
    settings.notifications.pushover.user_key = "pushover-user"
    settings.notifications.pushover.priority = 1
    settings.notifications.pushover.device = "phone"

    settings.notifications.telegram.enabled = True
    settings.notifications.telegram.bot_token = "tg-token"
    settings.notifications.telegram.chat_id = "tg-chat"

    settings.notifications.email.enabled = True
    settings.notifications.email.only_on_end = True
    settings.notifications.email.use_oauth = False
    settings.notifications.email.smtp_host = "smtp.example.com"
    settings.notifications.email.from_email = "from@example.com"
    settings.notifications.email.to_email = "to@example.com"

    discord_send = AsyncMock(return_value=DeliveryResult(sent=True, status_code=200))
    pushover_send = AsyncMock(return_value=DeliveryResult(sent=True, status_code=200))
    telegram_send = AsyncMock(return_value=DeliveryResult(sent=True, status_code=200))
    email_send = AsyncMock(return_value=DeliveryResult(sent=True))

    monkeypatch.setattr("app.services.camera_health_monitor.DiscordTransport.send", discord_send)
    monkeypatch.setattr("app.services.camera_health_monitor.PushoverTransport.send", pushover_send)
    monkeypatch.setattr("app.services.camera_health_monitor.TelegramTransport.send", telegram_send)
    monkeypatch.setattr("app.services.camera_health_monitor.EmailTransport.send", email_send)

    monitor = CameraHealthMonitor()
    try:
        offline_event = CameraAlertEvent(
            kind="offline",
            camera="birdfeeder",
            occurred_at=datetime(2026, 7, 1, 12, 2, 0, tzinfo=timezone.utc),
            duration_seconds=120,
        )
        assert await monitor.deliver_alert(offline_event) is True

        assert discord_send.await_count == 1
        d_msg, d_creds, d_opts = discord_send.await_args.args
        assert d_msg.title == "Kamera offline: birdfeeder"
        assert "2 min" in d_msg.body
        assert "Prüfen Sie" in d_msg.body
        assert d_msg.link is not None
        assert d_msg.link.url == "https://feeder.example.com/health"
        assert d_msg.link.label == "Systemzustand öffnen"
        assert d_opts.color == CAMERA_OFFLINE_DISCORD_COLOR
        assert d_opts.footer == CAMERA_HEALTH_DISCORD_FOOTER
        assert d_creds.webhook_url == "https://discord.example/api/webhooks/123/secret"

        assert telegram_send.await_count == 1
        _t_msg, _t_creds, t_opts = telegram_send.await_args.args
        assert t_opts.icon == CAMERA_OFFLINE_TELEGRAM_ICON

        assert pushover_send.await_count == 1
        _p_msg, _p_creds, p_opts = pushover_send.await_args.args
        assert p_opts.priority == 1
        assert p_opts.device == "phone"

        assert email_send.await_count == 1

        # Recovery uses green/teal Discord color and checkmark Telegram icon.
        online_event = CameraAlertEvent(
            kind="online",
            camera="birdfeeder",
            occurred_at=datetime(2026, 7, 1, 12, 17, 0, tzinfo=timezone.utc),
            duration_seconds=900,
        )
        assert await monitor.deliver_alert(online_event) is True
        _, _, d_online_opts = discord_send.await_args.args
        assert d_online_opts.color == CAMERA_ONLINE_DISCORD_COLOR
        _, _, t_online_opts = telegram_send.await_args.args
        assert t_online_opts.icon == CAMERA_ONLINE_TELEGRAM_ICON
    finally:
        await monitor.stop()


@pytest.mark.asyncio
async def test_monitor_poll_skips_when_disabled_or_frigate_offline(
    monkeypatch: pytest.MonkeyPatch,
    restore_settings,
):
    frigate_get = AsyncMock()
    monkeypatch.setattr("app.services.camera_health_monitor.frigate_client.get", frigate_get)
    monkeypatch.setattr("app.services.camera_health_monitor.mqtt_service.frigate_availability", lambda: "online")

    monitor = CameraHealthMonitor()
    try:
        settings.notifications.camera_offline_enabled = False
        assert await monitor.poll_once() == []
        frigate_get.assert_not_awaited()

        settings.notifications.camera_offline_enabled = True
        settings.frigate.frigate_url = "http://frigate:5000"
        monkeypatch.setattr("app.services.camera_health_monitor.mqtt_service.frigate_availability", lambda: "offline")
        assert await monitor.poll_once() == []
        frigate_get.assert_not_awaited()
    finally:
        await monitor.stop()


def test_monitored_camera_scope_includes_garden_cameras_only_when_beta_enabled(restore_settings):
    settings.frigate.camera = ["feeder_1"]
    settings.frigate.garden_cameras = ["garden_1", "feeder_1"]
    settings.system.beta_garden_animals = False
    assert monitored_camera_scope() == ["feeder_1"]

    settings.system.beta_garden_animals = True
    assert monitored_camera_scope() == ["feeder_1", "garden_1"]


# ---------------------------------------------------------------------------
# Settings API, validation, import, and defensive config/env fallback tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_settings_api_round_trip_and_wakes_monitor(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    restore_settings,
):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.notifications.camera_offline_enabled = False
    settings.notifications.camera_offline_grace_seconds = 120
    settings.notifications.camera_offline_notify_recovery = True

    monkeypatch.setattr(config_module, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr("app.services.broadcaster.broadcaster.broadcast", AsyncMock())
    wake = AsyncMock()
    monkeypatch.setattr("app.services.camera_health_monitor.camera_health_monitor.notify_settings_changed", wake)

    initial = await client.get("/api/settings")
    assert initial.status_code == 200
    body = initial.json()
    assert body["notifications_camera_offline_enabled"] is False
    assert body["notifications_camera_offline_grace_seconds"] == 120
    assert body["notifications_camera_offline_notify_recovery"] is True

    updated = await client.post(
        "/api/settings",
        json={
            "notifications_camera_offline_enabled": True,
            "notifications_camera_offline_grace_seconds": 300,
            "notifications_camera_offline_notify_recovery": False,
        },
    )
    assert updated.status_code == 200, updated.text
    wake.assert_awaited_once()

    after = await client.get("/api/settings")
    assert after.status_code == 200
    after_body = after.json()
    assert after_body["notifications_camera_offline_enabled"] is True
    assert after_body["notifications_camera_offline_grace_seconds"] == 300
    assert after_body["notifications_camera_offline_notify_recovery"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_grace", [29, 3601, True, False])
async def test_settings_api_rejects_invalid_camera_offline_grace_seconds(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    restore_settings,
    bad_grace,
):
    settings.auth.enabled = False
    settings.notifications.camera_offline_grace_seconds = 120
    monkeypatch.setattr(config_module, "CONFIG_PATH", tmp_path / "config.json")

    response = await client.post(
        "/api/settings",
        json={"notifications_camera_offline_grace_seconds": bad_grace},
    )
    assert response.status_code == 422
    assert settings.notifications.camera_offline_grace_seconds == 120


@pytest.mark.asyncio
async def test_settings_import_applies_camera_offline_fields_and_wakes_monitor(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    restore_settings,
):
    settings.auth.enabled = False
    settings.notifications.camera_offline_enabled = False
    settings.notifications.camera_offline_grace_seconds = 120
    settings.notifications.camera_offline_notify_recovery = True

    monkeypatch.setattr(config_module, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr("app.services.broadcaster.broadcaster.broadcast", AsyncMock())
    wake = AsyncMock()
    monkeypatch.setattr("app.services.camera_health_monitor.camera_health_monitor.notify_settings_changed", wake)

    backup = settings.model_dump(mode="json")
    backup["notifications"]["camera_offline_enabled"] = True
    backup["notifications"]["camera_offline_grace_seconds"] = 240
    backup["notifications"]["camera_offline_notify_recovery"] = False

    response = await client.post("/api/settings/import", json={"config": backup})
    assert response.status_code == 200, response.text
    assert settings.notifications.camera_offline_enabled is True
    assert settings.notifications.camera_offline_grace_seconds == 240
    assert settings.notifications.camera_offline_notify_recovery is False
    wake.assert_awaited_once()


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
    monkeypatch.setenv("NOTIFICATIONS__CAMERA_OFFLINE_ENABLED", "true")
    monkeypatch.setenv("NOTIFICATIONS__CAMERA_OFFLINE_GRACE_SECONDS", "360")
    monkeypatch.setenv("NOTIFICATIONS__CAMERA_OFFLINE_NOTIFY_RECOVERY", "false")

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


def test_all_backend_locales_define_camera_offline_keys_without_em_dashes():
    locales_dir = Path(__file__).resolve().parents[1] / "locales"
    expected_locales = {"en", "de", "es", "fr", "it", "ja", "pt", "ru", "zh"}
    found_locales = {p.stem for p in locales_dir.glob("*.json")}
    assert expected_locales.issubset(found_locales)

    for locale in sorted(expected_locales):
        data = json.loads((locales_dir / f"{locale}.json").read_text(encoding="utf-8"))
        notif = data["notification"]
        for key in (
            "camera_offline_title",
            "camera_offline_body",
            "camera_online_title",
            "camera_online_body",
            "camera_health_link",
        ):
            value = notif[key]
            assert isinstance(value, str) and value.strip(), f"{locale}.{key}"
            assert "\u2014" not in value and "\u2013" not in value, f"dash in {locale}.{key}"
        assert "{camera}" in notif["camera_offline_title"]
        assert "{camera}" in notif["camera_offline_body"]
        assert "{duration}" in notif["camera_offline_body"]
        assert "{camera}" in notif["camera_online_title"]
        assert "{camera}" in notif["camera_online_body"]
        assert "{duration}" in notif["camera_online_body"]


@pytest.mark.asyncio
async def test_monitor_background_loop_wakes_immediately_on_settings_change(
    monkeypatch: pytest.MonkeyPatch,
    restore_settings,
):
    polled = MagicMock()
    clock = FakeClock()

    async def fake_get(path: str, timeout: float = 10.0):
        polled(path)
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        resp.json.return_value = {"cameras": {"feeder": {"camera_fps": 10.0}}}
        return resp

    monkeypatch.setattr("app.services.camera_health_monitor.frigate_client.get", fake_get)
    monkeypatch.setattr("app.services.camera_health_monitor.mqtt_service.frigate_availability", lambda: "online")
    settings.notifications.camera_offline_enabled = False
    settings.frigate.frigate_url = "http://frigate:5000"

    monitor = CameraHealthMonitor(
        poll_interval_seconds=60.0,
        tracker=CameraOfflineTracker(monotonic_clock=clock.monotonic, utc_clock=clock.now_utc),
    )
    await monitor.start()
    try:
        # While disabled, loop sleeps without polling Frigate.
        import asyncio

        await asyncio.sleep(0.05)
        assert polled.call_count == 0

        # Enabling and notifying wakes the loop immediately.
        settings.notifications.camera_offline_enabled = True
        await monitor.notify_settings_changed()
        for _ in range(20):
            if polled.call_count > 0:
                break
            await asyncio.sleep(0.01)
        assert polled.call_count >= 1
    finally:
        await monitor.stop()
