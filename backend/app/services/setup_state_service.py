"""Per-section setup readiness for the first-run / re-runnable setup wizard.

The wizard is a guided editor over the normal config (`/api/settings`); this service
answers the cheap, deterministic question "which sections look configured?" so both the
first-run flow and the re-run section map can render ✅/⚠/optional markers without the SPA
re-deriving readiness rules. The connection section also takes the broker and Frigate state
the service last measured, so saved values that cannot be reached are not shown as ready; the
full staged checks stay in the per-step *test* endpoints.

The core is a pure function over a settings object so it is unit-testable without a live
Frigate/MQTT/model.
"""

from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, Field

from app.models.service_connections import ServiceConnectionsResponse
from app.services.model_manager import is_retired_model, registry_artifact_kind, registry_model_name
from app.services.model_readiness import ModelReadiness

# Section ids line up with the wizard steps (welcome/language is not a config section).
SETUP_SECTION_IDS = ("account", "connection", "cameras", "location", "model", "quality", "integrations")

SectionStatus = Literal["ok", "attention", "optional"]


class SetupSectionState(BaseModel):
    """Readiness of one wizard section.

    - ``ok``: functional (explicitly configured, or a working default).
    - ``attention``: needs the user's input to work properly (e.g. no Frigate URL, no cameras).
    - ``optional``: an optional feature that is simply not enabled, including running without
      a password.
    """

    id: str
    status: SectionStatus
    detail: str | None = None
    detail_code: str | None = None
    detail_values: dict[str, str | int] = Field(default_factory=dict)


class SetupState(BaseModel):
    initial_setup_complete: bool
    sections: list[SetupSectionState]


def _account(settings) -> SetupSectionState:
    auth = settings.auth
    if getattr(auth, "password_hash", None):
        return SetupSectionState(
            id="account", status="ok", detail="Password protected", detail_code="account_password_protected"
        )
    if getattr(auth, "initial_setup_complete", False):
        # A deliberate choice for a trusted network, but it protects nothing, so it is not
        # reported the way a password is.
        return SetupSectionState(
            id="account", status="optional", detail="Authentication disabled", detail_code="account_auth_disabled"
        )
    return SetupSectionState(
        id="account", status="attention", detail="Not configured", detail_code="account_not_configured"
    )


def _connection(settings, connections: ServiceConnectionsResponse | None) -> SetupSectionState:
    url = (settings.frigate.frigate_url or "").strip()
    mqtt_server = (settings.frigate.mqtt_server or "").strip()
    missing: list[str] = []
    if not url.startswith(("http://", "https://")):
        missing.append("Frigate URL")
    if not mqtt_server:
        missing.append("MQTT broker")
    if settings.frigate.mqtt_auth and not (settings.frigate.mqtt_username or "").strip():
        missing.append("MQTT username")
    if settings.frigate.mqtt_auth and not settings.frigate.mqtt_password:
        missing.append("MQTT password")
    if not missing:
        return _measured_connection(url, connections)
    missing_codes = {
        "Frigate URL": "frigate_url",
        "MQTT broker": "mqtt_broker",
        "MQTT username": "mqtt_username",
        "MQTT password": "mqtt_password",
    }
    return SetupSectionState(
        id="connection",
        status="attention",
        detail=f"Set {', '.join(missing)}",
        detail_code="connection_missing",
        detail_values={"items": ",".join(missing_codes[item] for item in missing)},
    )


def _measured_connection(url: str, connections: ServiceConnectionsResponse | None) -> SetupSectionState:
    """Saved values say nothing about whether they work; a measurement does, when there is one."""
    unreachable: list[str] = []
    if connections is not None and connections.mqtt.state == "disconnected":
        unreachable.append("mqtt")
    if connections is not None and connections.frigate.state == "unreachable":
        unreachable.append("frigate")
    if unreachable:
        return SetupSectionState(
            id="connection",
            status="attention",
            detail="Could not reach "
            + " or ".join("the MQTT broker" if i == "mqtt" else "Frigate" for i in unreachable),
            detail_code="connection_unreachable",
            detail_values={"items": ",".join(unreachable)},
        )
    if connections is not None and connections.mqtt.state == "connected" and connections.frigate.state == "reachable":
        return SetupSectionState(
            id="connection",
            status="ok",
            detail=f"Connected: {url}",
            detail_code="connection_connected",
            detail_values={"url": url},
        )
    return SetupSectionState(
        id="connection", status="ok", detail=url, detail_code="connection_ready", detail_values={"url": url}
    )


def _cameras(settings) -> SetupSectionState:
    cameras = settings.frigate.camera or []
    if cameras:
        label = "1 camera" if len(cameras) == 1 else f"{len(cameras)} cameras"
        return SetupSectionState(
            id="cameras", status="ok", detail=label, detail_code="cameras_count", detail_values={"count": len(cameras)}
        )
    return SetupSectionState(id="cameras", status="ok", detail="All cameras", detail_code="cameras_all")


def _valid_coordinates(latitude: float | None, longitude: float | None) -> bool:
    if latitude is None or longitude is None:
        return False
    return (
        math.isfinite(latitude)
        and math.isfinite(longitude)
        and -90.0 <= latitude <= 90.0
        and -180.0 <= longitude <= 180.0
    )


def _location(settings) -> SetupSectionState:
    location = settings.location
    place = ", ".join(part for part in ((location.state or "").strip(), (location.country or "").strip()) if part)
    if location.automatic:
        if place:
            return SetupSectionState(
                id="location",
                status="ok",
                detail=f"Auto-detect ({place})",
                detail_code="location_auto_resolved",
                detail_values={"place": place},
            )
        return SetupSectionState(
            id="location",
            status="ok",
            detail="Auto-detect",
            detail_code="location_auto",
        )
    if _valid_coordinates(location.latitude, location.longitude):
        if place:
            return SetupSectionState(
                id="location",
                status="ok",
                detail=place,
                detail_code="location_manual_place",
                detail_values={"place": place},
            )
        coords = f"{location.latitude:.2f}, {location.longitude:.2f}"
        return SetupSectionState(
            id="location",
            status="ok",
            detail=coords,
            detail_code="location_manual_coords",
            detail_values={"coords": coords},
        )
    return SetupSectionState(
        id="location",
        status="attention",
        detail="Enter latitude and longitude",
        detail_code="location_missing",
    )


def _model(settings, active_model_id: str | None, readiness: ModelReadiness | None) -> SetupSectionState:
    """The identification model's section.

    `readiness` is read from the classifier's runtime report, the one the model step shows; None
    when nobody could read it. A weights file on disk is not enough: a model that could not be
    loaded needs attention, and one that is only chosen is never reported as ready.
    """
    model_id = str(active_model_id or settings.classification.model or "").strip()
    if is_retired_model(model_id):
        return SetupSectionState(
            id="model",
            status="attention",
            detail="The saved classifier has been retired",
            detail_code="model_retired",
        )
    if model_id and registry_artifact_kind(model_id) != "classifier":
        return SetupSectionState(
            id="model",
            status="attention",
            detail="A crop detector is selected as the classifier",
            detail_code="model_wrong_kind",
        )
    # Anything the registry does not list runs the bundled model, whatever the saved name says.
    name = registry_model_name(model_id)
    shown = name or "The bundled model"
    if readiness == "missing":
        return SetupSectionState(
            id="model",
            status="attention",
            detail=f"{shown} is not on this install",
            detail_code="model_missing",
            detail_values={"model": name or ""},
        )
    if readiness == "failed":
        return SetupSectionState(
            id="model",
            status="attention",
            detail=f"{shown} is installed but could not be loaded",
            detail_code="model_failed",
            detail_values={"model": name or ""},
        )
    if readiness == "loading":
        # Neither working nor broken: it is said as it is, and never as ready.
        return SetupSectionState(
            id="model",
            status="optional",
            detail=f"{shown} is loading",
            detail_code="model_loading",
            detail_values={"model": name or ""},
        )
    if readiness in ("ready", "running"):
        return SetupSectionState(
            id="model",
            status="ok",
            detail=name or "Bundled model",
            detail_code=f"model_{readiness}",
            detail_values={"model": name or ""},
        )
    if name:
        return SetupSectionState(
            id="model", status="ok", detail=name, detail_code="model_selected", detail_values={"model": name}
        )
    return SetupSectionState(id="model", status="ok", detail="Bundled fallback", detail_code="model_fallback")


def _quality(settings) -> SetupSectionState:
    # HQ snapshot / crop settings have working defaults; always functional.
    detail = "Best available snapshots" if settings.media_cache.high_quality_event_snapshots else "Standard snapshots"
    return SetupSectionState(
        id="quality",
        status="ok",
        detail=detail,
        detail_code="quality_best" if settings.media_cache.high_quality_event_snapshots else "quality_standard",
    )


def _integrations(settings) -> SetupSectionState:
    notifications = settings.notifications
    configured: list[str] = []
    incomplete: list[str] = []
    # BirdNET-Go is on by default, so being on says nothing about whether anyone set it up. Its URL
    # is the one part a person has to provide, and the only thing that can be checked.
    birdnet_unconfirmed = False
    if settings.frigate.birdnet_enabled:
        if not (settings.frigate.mqtt_server and settings.frigate.audio_topic):
            incomplete.append("BirdNET-Go")
        elif (settings.frigate.birdnet_url or "").strip():
            configured.append("BirdNET-Go")
        else:
            birdnet_unconfirmed = True

    enabled_notification_channels = [
        channel
        for channel in ("discord", "pushover", "telegram", "email")
        if getattr(getattr(notifications, channel, None), "enabled", False)
    ]
    if enabled_notification_channels:
        notification_ready = True
        if "discord" in enabled_notification_channels:
            notification_ready = notification_ready and bool(notifications.discord.webhook_url)
        if "pushover" in enabled_notification_channels:
            notification_ready = notification_ready and bool(
                notifications.pushover.user_key and notifications.pushover.api_token
            )
        if "telegram" in enabled_notification_channels:
            notification_ready = notification_ready and bool(
                notifications.telegram.bot_token and notifications.telegram.chat_id
            )
        if "email" in enabled_notification_channels:
            email = notifications.email
            if email.use_oauth:
                provider = str(email.oauth_provider or "").lower()
                notification_ready = notification_ready and (
                    bool(email.gmail_client_id and email.gmail_client_secret)
                    if provider == "gmail"
                    else bool(email.outlook_client_id and email.outlook_client_secret)
                    if provider == "outlook"
                    else False
                )
            else:
                notification_ready = notification_ready and bool(
                    email.smtp_host and email.from_email and email.to_email
                )
        (configured if notification_ready else incomplete).append("Notifications")

    if settings.ha_weather.enabled:
        ha_ready = settings.ha_weather.is_usable() and (
            settings.ha_weather.has_weather_source() or bool((settings.ha_weather.illuminance_entity or "").strip())
        )
        (configured if ha_ready else incomplete).append("Home Assistant weather")
    if settings.ebird.enabled:
        (configured if settings.ebird.api_key else incomplete).append("eBird")
    if settings.inaturalist.enabled:
        (configured if settings.inaturalist.client_id and settings.inaturalist.client_secret else incomplete).append(
            "iNaturalist"
        )
    if settings.birdweather.enabled:
        (configured if settings.birdweather.station_token else incomplete).append("BirdWeather")
    if settings.llm.enabled:
        (configured if settings.llm.api_key else incomplete).append("AI analysis")

    if incomplete:
        detail = f"Needs setup: {', '.join(incomplete)}"
        if configured:
            detail += f" · Configured: {', '.join(configured)}"
        settings_targets: list[str] = []
        if any(
            name in incomplete
            for name in ("Home Assistant weather", "eBird", "iNaturalist", "BirdWeather", "AI analysis")
        ):
            settings_targets.append("integrations")
        if "Notifications" in incomplete:
            settings_targets.append("notifications")
        detail_values: dict[str, str | int] = {
            "incomplete": ", ".join(incomplete),
            "configured": ", ".join(configured),
        }
        if settings_targets:
            detail_values["settings_targets"] = ",".join(settings_targets)
        return SetupSectionState(
            id="integrations",
            status="attention",
            detail=detail,
            detail_code="integrations_incomplete",
            detail_values=detail_values,
        )
    if configured:
        return SetupSectionState(
            id="integrations",
            status="ok",
            detail=", ".join(configured),
            detail_code="integrations_configured",
            detail_values={"configured": ", ".join(configured)},
        )
    if birdnet_unconfirmed:
        return SetupSectionState(
            id="integrations",
            status="optional",
            detail="BirdNET-Go is listening over MQTT, with no URL to check it",
            detail_code="integrations_birdnet_listening",
        )
    return SetupSectionState(
        id="integrations", status="optional", detail="None enabled", detail_code="integrations_none"
    )


def compute_setup_state(
    settings,
    *,
    active_model_id: str | None = None,
    model_readiness: ModelReadiness | None = None,
    connections: ServiceConnectionsResponse | None = None,
) -> SetupState:
    """Derive per-section readiness from the current settings, running model, the readiness
    its runtime reports, and the measured connections (pure, no I/O: the caller does the measuring)."""
    return SetupState(
        initial_setup_complete=bool(getattr(settings.auth, "initial_setup_complete", False)),
        sections=[
            _account(settings),
            _connection(settings, connections),
            _cameras(settings),
            _location(settings),
            _model(settings, active_model_id, model_readiness),
            _quality(settings),
            _integrations(settings),
        ],
    )
