"""Monitor Frigate camera frame rates and alert when a camera goes offline or recovers (#1276)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

import httpx
import structlog

from app.config import settings
from app.services.frigate_camera_health import (
    CAMERA_STATS_TIMEOUT_SECONDS,
    finite_camera_metric,
    validate_camera_name,
)
from app.services.frigate_client import frigate_client
from app.services.garden_notification_transport import channel_configured
from app.services.i18n_service import i18n_service
from app.services.mqtt_service import mqtt_service
from app.services.notification_links import instance_base
from app.services.notifications.message import DeliveryResult, NotificationMessage, SubjectLink
from app.services.notifications.transports.discord import DiscordCredentials, DiscordOptions, DiscordTransport
from app.services.notifications.transports.email import EmailCredentials, EmailTransport
from app.services.notifications.transports.pushover import PushoverCredentials, PushoverOptions, PushoverTransport
from app.services.notifications.transports.telegram import TelegramCredentials, TelegramOptions, TelegramTransport
from app.services.smtp_service import smtp_service
from app.utils.tasks import create_background_task

log = structlog.get_logger()

POLL_INTERVAL_SECONDS = 30.0
RETRY_BACKOFF_SECONDS = 300.0
CAMERA_OFFLINE_DISCORD_COLOR = 15158332
CAMERA_ONLINE_DISCORD_COLOR = 3066993
CAMERA_HEALTH_DISCORD_FOOTER = "YA-WAMF Camera Health"
CAMERA_OFFLINE_TELEGRAM_ICON = "⚠️"
CAMERA_ONLINE_TELEGRAM_ICON = "✅"

CameraStatus = Literal["online", "offline", "disabled", "unknown"]
CameraAlertKind = Literal["offline", "online"]


@dataclass(frozen=True)
class CameraAlertEvent:
    kind: CameraAlertKind
    camera: str
    occurred_at: datetime
    duration_seconds: int


@dataclass
class _CameraState:
    offline_since_monotonic: float | None = None
    offline_started_at: datetime | None = None
    alert_sent: bool = False
    last_attempt_monotonic: float | None = None
    recovery_pending: bool = False
    recovery_duration_seconds: int = 0
    last_recovery_attempt_monotonic: float | None = None


def format_duration(seconds: int) -> str:
    """Format an outage duration into a short, readable string such as '2 min' or '1 h 5 min'."""
    total = max(0, int(seconds))
    if total < 60:
        return f"{total} s"
    if total < 3600:
        minutes, remainder = divmod(total, 60)
        return f"{minutes} min" if remainder == 0 else f"{minutes} min {remainder} s"
    hours, remainder = divmod(total, 3600)
    minutes = remainder // 60
    return f"{hours} h" if minutes == 0 else f"{hours} h {minutes} min"


def _is_camera_intentionally_disabled(metrics: Mapping[str, object]) -> bool:
    if metrics.get("enabled") is False:
        return True
    return (
        metrics.get("detection_enabled") is False
        and metrics.get("pid") is None
        and metrics.get("capture_pid") is None
        and metrics.get("ffmpeg_pid") is None
    )


def parse_monitored_camera_states(
    payload: object,
    configured_cameras: Collection[str] | None = None,
) -> dict[str, CameraStatus]:
    """Extract monitored camera states from a Frigate /api/stats payload."""
    raw_cameras = payload.get("cameras") if isinstance(payload, dict) else None
    if not isinstance(raw_cameras, dict):
        return {}

    scoped = (
        {name.strip() for name in configured_cameras if isinstance(name, str) and name.strip()}
        if configured_cameras
        else set()
    )

    states: dict[str, CameraStatus] = {}
    for camera, raw_metrics in raw_cameras.items():
        if not isinstance(camera, str) or not validate_camera_name(camera):
            continue
        if scoped and camera not in scoped:
            continue
        metrics = raw_metrics if isinstance(raw_metrics, dict) else {}
        if _is_camera_intentionally_disabled(metrics):
            states[camera] = "disabled"
            continue
        camera_fps = finite_camera_metric(metrics.get("camera_fps"))
        if camera_fps is None:
            states[camera] = "unknown"
        elif camera_fps > 0:
            states[camera] = "online"
        else:
            states[camera] = "offline"
    return states


def monitored_camera_scope() -> list[str]:
    """Configured cameras to watch; empty means watch every valid camera Frigate reports."""
    cameras = [name.strip() for name in settings.frigate.camera if isinstance(name, str) and name.strip()]
    if not cameras:
        return []
    if settings.system.beta_garden_animals:
        for name in settings.frigate.garden_cameras:
            if isinstance(name, str) and name.strip():
                cameras.append(name.strip())
    return list(dict.fromkeys(cameras))


class CameraOfflineTracker:
    """Pure, deterministic state machine for per-camera outage grace windows and recovery alerts."""

    def __init__(
        self,
        *,
        monotonic_clock: Callable[[], float] = time.monotonic,
        utc_clock: Callable[[], datetime] | None = None,
        retry_backoff_seconds: float = RETRY_BACKOFF_SECONDS,
    ) -> None:
        self._monotonic = monotonic_clock
        self._utc = utc_clock or (lambda: datetime.now(timezone.utc))
        self._retry_backoff_seconds = retry_backoff_seconds
        self._states: dict[str, _CameraState] = {}

    def reset(self) -> None:
        self._states.clear()

    def pause_all(self, now_mono: float | None = None) -> None:
        """Pause outage timers while Frigate itself is unreachable or offline.

        Cameras that already alerted keep their alerted state so recovery still fires once
        Frigate and the camera return. Un-alerted timers reset so Frigate gets a full fresh
        grace window after restarting.
        """
        _ = now_mono
        for camera in list(self._states):
            if not self._states[camera].alert_sent:
                del self._states[camera]

    def observe(
        self,
        camera_states: Mapping[str, CameraStatus],
        *,
        grace_seconds: int,
        notify_recovery: bool,
        monitored_scope: Collection[str] | None = None,
    ) -> list[CameraAlertEvent]:
        now_mono = self._monotonic()
        now_utc = self._utc()

        if monitored_scope:
            scope_set = {name.strip() for name in monitored_scope if isinstance(name, str) and name.strip()}
            for camera in list(self._states):
                if camera not in scope_set:
                    del self._states[camera]

        # Clear un-alerted timers for cameras absent from this stats snapshot so
        # grace windows require continuous camera_fps == 0 observations.
        for camera in list(self._states):
            if camera not in camera_states and not self._states[camera].alert_sent:
                del self._states[camera]

        events: list[CameraAlertEvent] = []
        for camera, status in sorted(camera_states.items()):
            if status == "disabled":
                self._states.pop(camera, None)
                continue

            if status == "unknown":
                existing = self._states.get(camera)
                if existing is not None and not existing.alert_sent:
                    del self._states[camera]
                continue

            if status == "online":
                existing = self._states.get(camera)
                if existing is None:
                    continue
                if not existing.alert_sent or not notify_recovery:
                    self._states.pop(camera, None)
                    continue
                if not existing.recovery_pending:
                    existing.recovery_pending = True
                    existing.recovery_duration_seconds = (
                        int(max(0.0, now_mono - existing.offline_since_monotonic))
                        if existing.offline_since_monotonic is not None
                        else 0
                    )
                    existing.last_recovery_attempt_monotonic = None
                if (
                    existing.last_recovery_attempt_monotonic is None
                    or (now_mono - existing.last_recovery_attempt_monotonic) >= self._retry_backoff_seconds
                ):
                    events.append(
                        CameraAlertEvent(
                            kind="online",
                            camera=camera,
                            occurred_at=now_utc,
                            duration_seconds=existing.recovery_duration_seconds,
                        )
                    )
                continue

            # status == "offline"
            state = self._states.get(camera)
            if state is None:
                state = _CameraState(offline_since_monotonic=now_mono, offline_started_at=now_utc)
                self._states[camera] = state
            elif state.offline_since_monotonic is None:
                state.offline_since_monotonic = now_mono
                state.offline_started_at = now_utc
            if state.recovery_pending:
                state.recovery_pending = False
                state.last_recovery_attempt_monotonic = None

            elapsed = max(0.0, now_mono - state.offline_since_monotonic)
            if not state.alert_sent and elapsed >= grace_seconds:
                if (
                    state.last_attempt_monotonic is None
                    or (now_mono - state.last_attempt_monotonic) >= self._retry_backoff_seconds
                ):
                    events.append(
                        CameraAlertEvent(
                            kind="offline",
                            camera=camera,
                            occurred_at=now_utc,
                            duration_seconds=int(elapsed),
                        )
                    )
        return events

    def mark_offline_alert_result(
        self,
        camera: str,
        *,
        delivered: bool,
        now_mono: float | None = None,
    ) -> None:
        state = self._states.get(camera)
        if state is None:
            return
        timestamp = self._monotonic() if now_mono is None else now_mono
        state.last_attempt_monotonic = timestamp
        if delivered:
            state.alert_sent = True

    def mark_recovery_alert_result(
        self,
        camera: str,
        *,
        delivered: bool,
        now_mono: float | None = None,
    ) -> None:
        state = self._states.get(camera)
        if state is None:
            return
        if delivered:
            self._states.pop(camera, None)
            return
        timestamp = self._monotonic() if now_mono is None else now_mono
        state.last_recovery_attempt_monotonic = timestamp


def enabled_configured_channels() -> list[str]:
    """Enabled notification channels that have valid delivery credentials configured."""
    cfg = settings.notifications
    enabled_flags = (
        ("discord", cfg.discord.enabled),
        ("pushover", cfg.pushover.enabled),
        ("telegram", cfg.telegram.enabled),
        ("email", cfg.email.enabled),
    )
    return [name for name, enabled in enabled_flags if enabled and channel_configured(name)]


def build_camera_alert_message(event: CameraAlertEvent) -> NotificationMessage:
    lang = settings.notifications.notification_language
    duration = format_duration(event.duration_seconds)
    if event.kind == "offline":
        title = i18n_service.translate("notification.camera_offline_title", lang=lang, camera=event.camera)
        body = i18n_service.translate(
            "notification.camera_offline_body",
            lang=lang,
            camera=event.camera,
            duration=duration,
        )
    else:
        title = i18n_service.translate("notification.camera_online_title", lang=lang, camera=event.camera)
        body = i18n_service.translate(
            "notification.camera_online_body",
            lang=lang,
            camera=event.camera,
            duration=duration,
        )
    base = instance_base(settings.notifications)
    link = (
        SubjectLink(f"{base}/system-health", i18n_service.translate("notification.camera_health_link", lang=lang))
        if base
        else None
    )
    return NotificationMessage(
        title=title,
        body=body,
        link=link,
        occurred_at=event.occurred_at,
    )


class CameraHealthMonitor:
    """Background poller that alerts when Frigate cameras stay offline past the grace window."""

    def __init__(
        self,
        *,
        poll_interval_seconds: float = POLL_INTERVAL_SECONDS,
        tracker: CameraOfflineTracker | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._poll_interval_seconds = poll_interval_seconds
        self._tracker = tracker or CameraOfflineTracker()
        self._http_client = http_client
        self._owns_http_client = http_client is None
        self._task: asyncio.Task[None] | None = None
        self._wake_event: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._running = False
        self._last_frigate_url: str | None = None

    def _get_http_client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(timeout=10.0)
            self._owns_http_client = True
        return self._http_client

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        if self._running and self._loop is loop and self._task is not None and not self._task.done():
            return
        self._loop = loop
        self._wake_event = asyncio.Event()
        self._running = True
        self._get_http_client()
        self._task = create_background_task(self._run_loop(), name="camera_health_monitor")

    async def stop(self) -> None:
        self._running = False
        if self._wake_event is not None:
            self._wake_event.set()
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        if self._http_client is not None and self._owns_http_client and not self._http_client.is_closed:
            await self._http_client.aclose()
        if self._owns_http_client:
            self._http_client = None
        self._tracker.reset()
        self._last_frigate_url = None

    def _sync_frigate_url(self) -> str:
        current_url = (settings.frigate.frigate_url or "").strip()
        if self._last_frigate_url is not None and current_url != self._last_frigate_url:
            self._tracker.reset()
        self._last_frigate_url = current_url or None
        return current_url

    async def notify_settings_changed(self) -> None:
        current_url = self._sync_frigate_url()
        if not settings.notifications.camera_offline_enabled or not current_url:
            self._tracker.reset()
        if self._wake_event is not None and self._loop is asyncio.get_running_loop():
            self._wake_event.set()

    async def _send_channel(
        self,
        channel: str,
        event: CameraAlertEvent,
        message: NotificationMessage,
    ) -> DeliveryResult | None:
        cfg = settings.notifications
        client = self._get_http_client()
        if channel == "discord" and cfg.discord.webhook_url:
            color = CAMERA_OFFLINE_DISCORD_COLOR if event.kind == "offline" else CAMERA_ONLINE_DISCORD_COLOR
            options = DiscordOptions(
                username=cfg.discord.username,
                footer=CAMERA_HEALTH_DISCORD_FOOTER,
                color=color,
            )
            return await DiscordTransport(client).send(
                message,
                DiscordCredentials(cfg.discord.webhook_url),
                options,
            )
        if channel == "pushover" and cfg.pushover.api_token and cfg.pushover.user_key:
            credentials = PushoverCredentials(cfg.pushover.api_token, cfg.pushover.user_key)
            options = PushoverOptions(priority=cfg.pushover.priority, device=cfg.pushover.device)
            return await PushoverTransport(client).send(message, credentials, options)
        if channel == "telegram" and cfg.telegram.bot_token and cfg.telegram.chat_id:
            icon = CAMERA_OFFLINE_TELEGRAM_ICON if event.kind == "offline" else CAMERA_ONLINE_TELEGRAM_ICON
            credentials = TelegramCredentials(cfg.telegram.bot_token, cfg.telegram.chat_id)
            return await TelegramTransport(client).send(message, credentials, TelegramOptions(icon=icon))
        if channel == "email" and cfg.email.to_email:
            email = cfg.email
            credentials = EmailCredentials(
                to_email=email.to_email,
                from_email=email.from_email,
                oauth_provider=email.oauth_provider if email.use_oauth else None,
                smtp_host=email.smtp_host,
                smtp_port=email.smtp_port,
                smtp_username=email.smtp_username,
                smtp_password=email.smtp_password,
                use_tls=email.smtp_use_tls,
            )
            return await EmailTransport(smtp_service).send(message, credentials)
        return None

    async def deliver_alert(self, event: CameraAlertEvent) -> bool:
        channels = enabled_configured_channels()
        if not channels:
            log.debug("camera_health_alert_no_enabled_channels", camera=event.camera, event_kind=event.kind)
            return False

        message = build_camera_alert_message(event)
        delivered_any = False
        for channel in channels:
            result = await self._send_channel(channel, event, message)
            if result is None:
                continue
            if result.sent:
                delivered_any = True
            else:
                log.warning(
                    "camera_health_channel_delivery_failed",
                    channel=channel,
                    camera=event.camera,
                    event_kind=event.kind,
                    error_type=result.error_type,
                    status_code=result.status_code,
                )
        return delivered_any

    async def poll_once(self) -> list[CameraAlertEvent]:
        current_url = self._sync_frigate_url()
        if not settings.notifications.camera_offline_enabled or not current_url:
            self._tracker.reset()
            return []

        availability_attr = getattr(mqtt_service, "frigate_availability", None)
        availability = availability_attr() if callable(availability_attr) else availability_attr
        if availability == "offline":
            self._tracker.pause_all()
            return []

        try:
            resp = await frigate_client.get("api/stats", timeout=CAMERA_STATS_TIMEOUT_SECONDS)
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            log.debug("camera_health_monitor_frigate_unreachable", error_type=type(exc).__name__)
            self._tracker.pause_all()
            return []

        configured = monitored_camera_scope()
        states = parse_monitored_camera_states(payload, configured_cameras=configured)
        events = self._tracker.observe(
            states,
            grace_seconds=settings.notifications.camera_offline_grace_seconds,
            notify_recovery=settings.notifications.camera_offline_notify_recovery,
            monitored_scope=configured,
        )
        for event in events:
            delivered = await self.deliver_alert(event)
            if event.kind == "offline":
                self._tracker.mark_offline_alert_result(event.camera, delivered=delivered)
            else:
                self._tracker.mark_recovery_alert_result(event.camera, delivered=delivered)
        return events

    async def _run_loop(self) -> None:
        while self._running:
            if self._wake_event is None:
                self._wake_event = asyncio.Event()
            self._wake_event.clear()

            if not settings.notifications.camera_offline_enabled or not (settings.frigate.frigate_url or "").strip():
                self._tracker.reset()
                try:
                    await self._wake_event.wait()
                except asyncio.CancelledError:
                    break
                continue

            try:
                await self.poll_once()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                log.warning("camera_health_monitor_poll_failed", error_type=type(exc).__name__)

            if not self._running:
                break
            try:
                await asyncio.wait_for(self._wake_event.wait(), timeout=self._poll_interval_seconds)
            except asyncio.TimeoutError:
                pass
            except asyncio.CancelledError:
                break


camera_health_monitor = CameraHealthMonitor()
