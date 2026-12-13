import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import pytest_asyncio

import app.config as config_module
from app.config import settings
from app.main import app
from app.services.camera_health_monitor import (
    CAMERA_HEALTH_DISCORD_FOOTER,
    CAMERA_OFFLINE_DISCORD_COLOR,
    CAMERA_OFFLINE_TELEGRAM_ICON,
    CAMERA_ONLINE_DISCORD_COLOR,
    CAMERA_ONLINE_TELEGRAM_ICON,
    CameraAlertEvent,
    CameraHealthMonitor,
    CameraOfflineTracker,
    monitored_camera_scope,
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
        assert d_msg.link.url == "https://feeder.example.com/system-health"
        assert d_msg.link.label == "Zustand öffnen"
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
async def test_monitor_escapes_camera_names_with_underscores_in_discord_and_telegram(
    restore_settings,
):
    settings.notifications.notification_language = "en"
    settings.notifications.instance_url = "https://feeder.example.com"
    settings.notifications.discord.enabled = True
    settings.notifications.discord.webhook_url = "https://discord.example/api/webhooks/123/secret"
    settings.notifications.discord.username = "YA-WAMF"
    settings.notifications.telegram.enabled = True
    settings.notifications.telegram.bot_token = "tg-token"
    settings.notifications.telegram.chat_id = "tg-chat"
    settings.notifications.pushover.enabled = False
    settings.notifications.email.enabled = False

    captured: dict[str, dict] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if "discord.example" in str(request.url):
            captured["discord"] = body
            return httpx.Response(200, json={"id": "1"})
        captured["telegram"] = body
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock_http:
        monitor = CameraHealthMonitor(http_client=mock_http)
        try:
            event = CameraAlertEvent(
                kind="offline",
                camera="front_feeder_1",
                occurred_at=datetime(2026, 7, 1, 12, 2, 0, tzinfo=timezone.utc),
                duration_seconds=120,
            )
            assert await monitor.deliver_alert(event) is True
        finally:
            await monitor.stop()

    discord_embed = captured["discord"]["embeds"][0]
    assert r"front\_feeder\_1" in discord_embed["title"]
    assert r"front\_feeder\_1" in discord_embed["description"]
    assert discord_embed["url"] == "https://feeder.example.com/system-health"

    telegram_payload = captured["telegram"]
    assert telegram_payload["parse_mode"] == "HTML"
    assert "<b>Camera offline: front_feeder_1</b>" in telegram_payload["text"]
    assert telegram_payload["reply_markup"]["inline_keyboard"] == [
        [{"text": "Open Health", "url": "https://feeder.example.com/system-health"}]
    ]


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


@pytest.mark.asyncio
async def test_monitor_poll_pauses_tracker_on_frigate_http_error(
    monkeypatch: pytest.MonkeyPatch,
    restore_settings,
):
    clock = FakeClock()
    tracker = CameraOfflineTracker(monotonic_clock=clock.monotonic, utc_clock=clock.now_utc)
    monitor = CameraHealthMonitor(tracker=tracker)

    settings.notifications.camera_offline_enabled = True
    settings.notifications.camera_offline_grace_seconds = 60
    settings.frigate.frigate_url = "http://frigate:5000"
    settings.frigate.camera = []
    monkeypatch.setattr("app.services.camera_health_monitor.mqtt_service.frigate_availability", lambda: "online")

    offline_resp = MagicMock()
    offline_resp.raise_for_status = MagicMock()
    offline_resp.json.return_value = {"cameras": {"feeder": {"camera_fps": 0}}}
    frigate_get = AsyncMock(side_effect=[offline_resp, httpx.ConnectError("refused"), offline_resp])
    monkeypatch.setattr("app.services.camera_health_monitor.frigate_client.get", frigate_get)

    try:
        assert await monitor.poll_once() == []
        clock.advance(45)
        # Frigate request fails -> pause_all resets the un-alerted timer.
        assert await monitor.poll_once() == []
        clock.advance(30)
        # 75s total elapsed, but only 0s since Frigate returned -> still no alert.
        assert await monitor.poll_once() == []
    finally:
        await monitor.stop()


@pytest.mark.asyncio
async def test_monitor_resets_tracker_when_frigate_url_changes(
    monkeypatch: pytest.MonkeyPatch,
    restore_settings,
):
    clock = FakeClock()
    tracker = CameraOfflineTracker(monotonic_clock=clock.monotonic, utc_clock=clock.now_utc)
    monitor = CameraHealthMonitor(tracker=tracker)

    settings.notifications.camera_offline_enabled = True
    settings.notifications.camera_offline_grace_seconds = 60
    settings.frigate.frigate_url = "http://frigate-a:5000"
    settings.frigate.camera = []
    monkeypatch.setattr("app.services.camera_health_monitor.mqtt_service.frigate_availability", lambda: "online")

    offline_resp = MagicMock()
    offline_resp.raise_for_status = MagicMock()
    offline_resp.json.return_value = {"cameras": {"feeder": {"camera_fps": 0}}}
    monkeypatch.setattr("app.services.camera_health_monitor.frigate_client.get", AsyncMock(return_value=offline_resp))

    try:
        assert await monitor.poll_once() == []
        clock.advance(60)
        # Switching to a different Frigate instance resets prior outage state.
        settings.frigate.frigate_url = "http://frigate-b:5000"
        await monitor.notify_settings_changed()
        assert await monitor.poll_once() == []
    finally:
        await monitor.stop()


def test_monitored_camera_scope_respects_empty_watch_all_and_garden_beta(restore_settings):
    # Empty frigate.camera means watch every camera Frigate reports, even with Garden beta on.
    settings.frigate.camera = []
    settings.frigate.garden_cameras = ["garden_1"]
    settings.system.beta_garden_animals = True
    assert monitored_camera_scope() == []

    # With explicit bird cameras configured, union garden_cameras only when Garden beta is enabled.
    settings.frigate.camera = ["feeder_1"]
    settings.frigate.garden_cameras = ["garden_1", "feeder_1"]
    settings.system.beta_garden_animals = False
    assert monitored_camera_scope() == ["feeder_1"]

    settings.system.beta_garden_animals = True
    assert monitored_camera_scope() == ["feeder_1", "garden_1"]


# ---------------------------------------------------------------------------
# Settings API, validation, and import tests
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
@pytest.mark.parametrize(
    "payload",
    [
        {"cameras": ["feeder_1"]},
        {"garden_cameras": ["garden_1"]},
        {"beta_garden_animals": True},
        {"frigate_url": "http://frigate-2:5000"},
    ],
)
async def test_settings_api_wakes_monitor_when_scope_or_frigate_url_changes(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    restore_settings,
    payload: dict,
):
    settings.auth.enabled = False
    settings.frigate.camera = []
    settings.frigate.garden_cameras = []
    settings.system.beta_garden_animals = False
    settings.frigate.frigate_url = "http://frigate-1:5000"

    monkeypatch.setattr(config_module, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr("app.services.broadcaster.broadcaster.broadcast", AsyncMock())
    wake = AsyncMock()
    monkeypatch.setattr("app.services.camera_health_monitor.camera_health_monitor.notify_settings_changed", wake)

    response = await client.post("/api/settings", json=payload)
    assert response.status_code == 200, response.text
    wake.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_grace", [29, 3601, True, False, "120", 120.5])
async def test_settings_api_and_import_reject_invalid_camera_offline_grace_seconds(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    restore_settings,
    bad_grace,
):
    settings.auth.enabled = False
    settings.notifications.camera_offline_grace_seconds = 120
    monkeypatch.setattr(config_module, "CONFIG_PATH", tmp_path / "config.json")

    post_response = await client.post(
        "/api/settings",
        json={"notifications_camera_offline_grace_seconds": bad_grace},
    )
    assert post_response.status_code == 422
    assert settings.notifications.camera_offline_grace_seconds == 120

    backup = settings.model_dump(mode="json")
    backup["notifications"]["camera_offline_grace_seconds"] = bad_grace
    import_response = await client.post("/api/settings/import", json={"config": backup})
    assert import_response.status_code == 422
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
