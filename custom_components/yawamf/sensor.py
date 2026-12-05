"""Sensor platform for Yet Another WhosAtMyFeeder."""

from __future__ import annotations

from datetime import datetime
import json
from typing import Any

from homeassistant.components.sensor import (
    SensorEntity,
    SensorDeviceClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    DOMAIN,
    ATTR_EVENT_ID,
    ATTR_SCORE,
    ATTR_CAMERA,
    ATTR_TIMESTAMP,
    ATTR_FRIGATE_SCORE,
    ATTR_SUB_LABEL,
    ATTR_TEMPERATURE,
    ATTR_WEATHER,
)
from .coordinator import YAWAMFDataUpdateCoordinator

# Leave room for Home Assistant to add metadata before the recorder applies its 16 KiB limit.
VISITS_TODAY_ATTRIBUTE_BUDGET = 15 * 1024
VISITS_TODAY_SPECIES_LIMIT = 30
VISITS_TODAY_NAME_LIMIT = 80


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the sensor platform."""
    coordinator: YAWAMFDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]

    async_add_entities(
        [
            YAWAMFLastBirdSensor(coordinator),
            YAWAMFLastDetectionEventSensor(coordinator),
            YAWAMFLastDetectionTimestampSensor(coordinator),
            YAWAMFDailyCountSensor(coordinator),
            YAWAMFVisitsTodaySensor(coordinator),
        ]
    )


def _latest_detection(coordinator: YAWAMFDataUpdateCoordinator) -> dict[str, Any] | None:
    latest = coordinator.data.get("latest")
    return latest if isinstance(latest, dict) else None


def _latest_event_id(coordinator: YAWAMFDataUpdateCoordinator) -> str | None:
    latest = _latest_detection(coordinator)
    if not latest:
        return None
    event_id = latest.get("frigate_event")
    if isinstance(event_id, str) and event_id.strip():
        return event_id.strip()
    return None


def _latest_detection_timestamp(coordinator: YAWAMFDataUpdateCoordinator) -> datetime | None:
    latest = _latest_detection(coordinator)
    if not latest:
        return None
    raw_value = latest.get("detection_time")
    if not isinstance(raw_value, str) or not raw_value.strip():
        return None
    try:
        return datetime.fromisoformat(raw_value.replace("Z", "+00:00"))
    except ValueError:
        return None


class YAWAMFLastBirdSensor(CoordinatorEntity[YAWAMFDataUpdateCoordinator], SensorEntity):
    """Sensor showing the last bird detected."""

    _attr_name = "Last Bird Detected"
    _attr_unique_id = "last_bird_detected"
    _attr_icon = "mdi:bird"
    _attr_has_entity_name = True
    _attr_force_update = True

    def __init__(self, coordinator: YAWAMFDataUpdateCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry_id}_last_bird"
        self._last_event_id: str | None = None
        self._last_available: bool | None = None

    @property
    def native_value(self) -> str | None:
        """Return the state of the sensor."""
        latest = _latest_detection(self.coordinator)
        if latest:
            return latest.get("display_name")
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the state attributes."""
        latest = _latest_detection(self.coordinator)
        if not latest:
            return {}

        return {
            ATTR_EVENT_ID: latest.get("frigate_event"),
            ATTR_SCORE: latest.get("score"),
            ATTR_CAMERA: latest.get("camera_name"),
            ATTR_TIMESTAMP: latest.get("detection_time"),
            ATTR_FRIGATE_SCORE: latest.get("frigate_score"),
            ATTR_SUB_LABEL: latest.get("sub_label"),
            ATTR_TEMPERATURE: latest.get("temperature"),
            ATTR_WEATHER: latest.get("weather_condition"),
        }

    @callback
    def _handle_coordinator_update(self) -> None:
        """Emit a state update when a new detection arrives or availability changes.

        Suppressing writes for a repeated event keeps automations from firing
        twice for one visit; it must not also hide the sensor going
        unavailable when the coordinator stops reaching YA-WAMF.
        """
        event_id = _latest_event_id(self.coordinator)
        available = self.available
        if event_id == self._last_event_id and available == self._last_available:
            return
        self._last_event_id = event_id
        self._last_available = available
        self.async_write_ha_state()

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, self.coordinator.entry_id)},
            name="YA-WAMF",
            manufacturer="YA-WAMF",
            configuration_url=self.coordinator.url,
        )


class YAWAMFLastDetectionEventSensor(CoordinatorEntity[YAWAMFDataUpdateCoordinator], SensorEntity):
    """Sensor exposing the latest detection event ID for automations."""

    _attr_name = "Last Detection Event"
    _attr_icon = "mdi:identifier"
    _attr_has_entity_name = True

    def __init__(self, coordinator: YAWAMFDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry_id}_last_detection_event"

    @property
    def native_value(self) -> str | None:
        return _latest_event_id(self.coordinator)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        latest = _latest_detection(self.coordinator)
        if not latest:
            return {}
        return {
            "species": latest.get("display_name"),
            ATTR_CAMERA: latest.get("camera_name"),
            ATTR_TIMESTAMP: latest.get("detection_time"),
        }

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, self.coordinator.entry_id)},
            name="YA-WAMF",
            manufacturer="YA-WAMF",
            configuration_url=self.coordinator.url,
        )


class YAWAMFLastDetectionTimestampSensor(CoordinatorEntity[YAWAMFDataUpdateCoordinator], SensorEntity):
    """Sensor exposing the latest detection timestamp as a HA timestamp."""

    _attr_name = "Last Detection Time"
    _attr_icon = "mdi:clock-outline"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_has_entity_name = True

    def __init__(self, coordinator: YAWAMFDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry_id}_last_detection_time"

    @property
    def native_value(self) -> datetime | None:
        return _latest_detection_timestamp(self.coordinator)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        latest = _latest_detection(self.coordinator)
        if not latest:
            return {}
        return {
            "species": latest.get("display_name"),
            ATTR_EVENT_ID: latest.get("frigate_event"),
            ATTR_CAMERA: latest.get("camera_name"),
        }

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, self.coordinator.entry_id)},
            name="YA-WAMF",
            manufacturer="YA-WAMF",
            configuration_url=self.coordinator.url,
        )


class YAWAMFDailyCountSensor(CoordinatorEntity[YAWAMFDataUpdateCoordinator], SensorEntity):
    """Sensor showing total detections in the rolling 24-hour summary window."""

    _attr_name = "Bird Count (24h)"
    _attr_unique_id = "daily_bird_count"
    _attr_icon = "mdi:counter"
    _attr_native_unit_of_measurement = "birds"
    _attr_has_entity_name = True

    def __init__(self, coordinator: YAWAMFDataUpdateCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry_id}_daily_count"

    @property
    def native_value(self) -> int:
        """Return the state of the sensor."""
        value = self.coordinator.data.get("count_24h", 0)
        return value if isinstance(value, int) else 0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "window": "rolling_24h",
        }

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, self.coordinator.entry_id)},
            name="YA-WAMF",
            manufacturer="YA-WAMF",
            configuration_url=self.coordinator.url,
        )


def _today_summary(coordinator: YAWAMFDataUpdateCoordinator) -> dict[str, Any] | None:
    today = coordinator.data.get("today")
    return today if isinstance(today, dict) else None


def _count_or_none(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 2**63 - 1:
        return value
    return None


def _short_text_or_none(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()[:VISITS_TODAY_NAME_LIMIT]
    return text.encode("utf-8", errors="replace").decode("utf-8")


def _today_species_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": _short_text_or_none(row.get("common_name")) or _short_text_or_none(row.get("species")),
        "scientific_name": _short_text_or_none(row.get("scientific_name")),
        "visits": _count_or_none(row.get("visit_count")),
        "captures": _count_or_none(row.get("count")),
        # In the daily summary from YA-WAMF 2.26.3; older versions leave it out.
        "last_seen": _short_text_or_none(row.get("last_seen")),
    }


class YAWAMFVisitsTodaySensor(CoordinatorEntity[YAWAMFDataUpdateCoordinator], SensorEntity):
    """Visits since midnight in Home Assistant's time zone, with the day's species as attributes.

    Visits are what YA-WAMF's dashboard counts: several captures of one bird make one visit. The
    count can fall during the day when an Unknown bird is named and joins another visit, so it has
    no state class that would read a fall as a reset.
    """

    _attr_name = "Visits Today"
    _attr_icon = "mdi:calendar-today"
    _attr_native_unit_of_measurement = "visits"
    _attr_has_entity_name = True
    # Keep the per-species list live for dashboards and templates without writing a fresh copy
    # into Home Assistant's recorder on every visit.
    _unrecorded_attributes = frozenset({"species"})

    def __init__(self, coordinator: YAWAMFDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry_id}_visits_today"

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None

    @property
    def native_value(self) -> int | None:
        today = _today_summary(self.coordinator)
        if today is None:
            return None
        return _count_or_none(today.get("visit_count"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        today = _today_summary(self.coordinator)
        if today is None:
            return {}
        rows = today.get("top_species")
        rows = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
        species = [_today_species_row(row) for row in rows[:VISITS_TODAY_SPECIES_LIMIT]]
        # The end of the window changes on every poll, even when there is nothing new to record.
        attributes = {
            "window_start": _short_text_or_none(today.get("window_start")),
            "captures": _count_or_none(today.get("capture_count")),
            "species_count": _count_or_none(today.get("species_count")),
            "unknown_bird_visits": _count_or_none(today.get("unknown_visit_count")),
            "species": species,
            "species_truncated": len(rows) > VISITS_TODAY_SPECIES_LIMIT,
        }
        while (
            len(json.dumps(attributes, ensure_ascii=False, separators=(",", ":")).encode())
            > VISITS_TODAY_ATTRIBUTE_BUDGET
        ):
            species.pop()
            attributes["species_truncated"] = True
        return attributes

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, self.coordinator.entry_id)},
            name="YA-WAMF",
            manufacturer="YA-WAMF",
            configuration_url=self.coordinator.url,
        )
