"""Tests for the wizard setup-readiness service and the /api/setup/state endpoint."""

import httpx
import pytest
import pytest_asyncio

from app.config import Settings
from app.config_models import (
    AuthSettings,
    BirdWeatherSettings,
    ClassificationSettings,
    EbirdSettings,
    FrigateSettings,
    HomeAssistantWeatherSettings,
    InaturalistSettings,
    LLMSettings,
    LocationSettings,
    NotificationSettings,
)
from app.models.service_connections import FrigateApiStatus, MqttConnectionStatus, ServiceConnectionsResponse
from app.services.setup_state_service import SETUP_SECTION_IDS, compute_setup_state


@pytest_asyncio.fixture
async def client():
    from app.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


def _settings(*, frigate=None, auth=None, **overrides) -> Settings:
    """Build an isolated Settings (no env/.env) with sensible defaults for the wizard tests."""
    return Settings(
        _env_file=None,
        frigate=frigate or FrigateSettings(frigate_url="http://frigate:5000", camera=["front"]),
        auth=auth or AuthSettings(),
        **overrides,
    )


def _by_id(state):
    return {s.id: s for s in state.sections}


def test_all_wizard_sections_present():
    state = compute_setup_state(_settings())
    assert [s.id for s in state.sections] == list(SETUP_SECTION_IDS)


def test_account_attention_when_not_set_up():
    state = compute_setup_state(_settings(auth=AuthSettings(initial_setup_complete=False)))
    assert _by_id(state)["account"].status == "attention"


def test_account_ok_when_password_set():
    state = compute_setup_state(_settings(auth=AuthSettings(password_hash="hashed")))
    assert _by_id(state)["account"].status == "ok"


def test_account_without_a_password_is_a_choice_not_a_configured_protection():
    # Running without a password is allowed on a trusted network, but it protects nothing,
    # so it must not be shown in the colour and words of a configured safeguard.
    state = compute_setup_state(_settings(auth=AuthSettings(initial_setup_complete=True)))
    account = _by_id(state)["account"]
    assert account.status == "optional"
    assert account.detail_code == "account_auth_disabled"
    assert account.detail == "Authentication disabled"
    assert state.initial_setup_complete is True


def _connections(*, mqtt="connected", frigate="reachable"):
    return ServiceConnectionsResponse(
        mqtt=MqttConnectionStatus(state=mqtt, server="mqtt.invalid", port=1883),
        frigate=FrigateApiStatus(state=frigate, url="http://frigate:5000"),
        generated_at="2026-11-13T18:00:00Z",
    )


def test_connection_that_was_measured_working_says_connected():
    state = compute_setup_state(_settings(), connections=_connections())
    connection = _by_id(state)["connection"]
    assert connection.status == "ok"
    assert connection.detail_code == "connection_connected"
    assert connection.detail_values == {"url": "http://frigate:5000"}


def test_connection_with_saved_values_that_cannot_be_reached_needs_attention():
    state = compute_setup_state(_settings(), connections=_connections(mqtt="disconnected", frigate="unreachable"))
    connection = _by_id(state)["connection"]
    assert connection.status == "attention"
    assert connection.detail_code == "connection_unreachable"
    assert connection.detail_values == {"items": "mqtt,frigate"}


def test_connection_not_yet_measured_reports_only_what_is_saved():
    state = compute_setup_state(_settings(), connections=_connections(mqtt="connecting", frigate="unchecked"))
    connection = _by_id(state)["connection"]
    assert connection.status == "ok"
    assert connection.detail_code == "connection_ready"


def test_connection_attention_when_url_missing():
    frigate = FrigateSettings(frigate_url="", camera=["front"])
    state = compute_setup_state(_settings(frigate=frigate))
    assert _by_id(state)["connection"].status == "attention"


def test_connection_ok_when_url_set():
    state = compute_setup_state(_settings())
    conn = _by_id(state)["connection"]
    assert conn.status == "ok"
    assert conn.detail == "http://frigate:5000"


def test_connection_attention_when_mqtt_broker_missing():
    frigate = FrigateSettings(frigate_url="http://frigate:5000", mqtt_server="", camera=["front"])
    state = compute_setup_state(_settings(frigate=frigate))

    connection = _by_id(state)["connection"]
    assert connection.status == "attention"
    assert "MQTT" in connection.detail


def test_connection_attention_when_mqtt_auth_credentials_are_missing():
    frigate = FrigateSettings(
        frigate_url="http://frigate:5000",
        mqtt_server="mqtt",
        mqtt_auth=True,
        mqtt_username="",
        mqtt_password="",
        camera=["front"],
    )
    state = compute_setup_state(_settings(frigate=frigate))

    connection = _by_id(state)["connection"]
    assert connection.status == "attention"
    assert connection.detail_values == {"items": "mqtt_username,mqtt_password"}


def test_cameras_ok_when_empty_list_watches_all_cameras():
    frigate = FrigateSettings(frigate_url="http://frigate:5000", camera=[])
    state = compute_setup_state(_settings(frigate=frigate))
    cameras = _by_id(state)["cameras"]
    assert cameras.status == "ok"
    assert cameras.detail == "All cameras"
    assert cameras.detail_code == "cameras_all"


def test_cameras_ok_and_counts():
    frigate = FrigateSettings(frigate_url="http://frigate:5000", camera=["front", "back"])
    state = compute_setup_state(_settings(frigate=frigate))
    cameras = _by_id(state)["cameras"]
    assert cameras.status == "ok"
    assert cameras.detail == "2 cameras"
    assert cameras.detail_values == {"count": 2}


def test_location_ok_when_automatic_with_or_without_resolved_place():
    auto_only = _by_id(compute_setup_state(_settings(location=LocationSettings(automatic=True))))["location"]
    assert auto_only.status == "ok"
    assert auto_only.detail_code == "location_auto"

    auto_resolved = _by_id(
        compute_setup_state(
            _settings(location=LocationSettings(automatic=True, state="Oregon", country="United States"))
        )
    )["location"]
    assert auto_resolved.status == "ok"
    assert auto_resolved.detail_code == "location_auto_resolved"
    assert auto_resolved.detail_values == {"place": "Oregon, United States"}


def test_location_ok_when_manual_with_valid_coordinates():
    with_place = _by_id(
        compute_setup_state(
            _settings(
                location=LocationSettings(
                    automatic=False,
                    latitude=51.5,
                    longitude=-0.12,
                    state="England",
                    country="United Kingdom",
                )
            )
        )
    )["location"]
    assert with_place.status == "ok"
    assert with_place.detail_code == "location_manual_place"
    assert with_place.detail_values == {"place": "England, United Kingdom"}

    coords_only = _by_id(
        compute_setup_state(_settings(location=LocationSettings(automatic=False, latitude=12.5, longitude=-45.25)))
    )["location"]
    assert coords_only.status == "ok"
    assert coords_only.detail_code == "location_manual_coords"
    assert coords_only.detail_values == {"coords": "12.50, -45.25"}


def test_location_needs_attention_when_manual_without_valid_coordinates():
    missing = _by_id(compute_setup_state(_settings(location=LocationSettings(automatic=False))))["location"]
    assert missing.status == "attention"
    assert missing.detail_code == "location_missing"

    out_of_range = _by_id(
        compute_setup_state(_settings(location=LocationSettings(automatic=False, latitude=95.0, longitude=10.0)))
    )["location"]
    assert out_of_range.status == "attention"
    assert out_of_range.detail_code == "location_missing"


def test_a_model_that_is_naming_birds_is_ok_and_says_running():
    state = compute_setup_state(_settings(), active_model_id="small_birds", model_readiness="running")

    model = _by_id(state)["model"]
    assert model.status == "ok"
    assert model.detail_code == "model_running"
    assert model.detail_values == {"model": "Small Birds"}


def test_an_installed_model_waiting_for_its_first_detection_is_ready():
    model = _by_id(compute_setup_state(_settings(), active_model_id="small_birds", model_readiness="ready"))["model"]

    assert model.status == "ok"
    assert model.detail_code == "model_ready"


def test_a_chosen_model_that_is_not_on_this_install_needs_attention():
    state = compute_setup_state(_settings(), active_model_id="small_birds", model_readiness="missing")

    model = _by_id(state)["model"]
    assert model.status == "attention"
    assert model.detail_code == "model_missing"
    assert model.detail_values == {"model": "Small Birds"}


def test_an_installed_model_that_could_not_load_is_not_ok():
    # Weights on disk, labels unreadable: the file exists and nothing can name a bird.
    state = compute_setup_state(_settings(), active_model_id="small_birds", model_readiness="failed")

    model = _by_id(state)["model"]
    assert model.status == "attention"
    assert model.detail_code == "model_failed"
    assert model.detail_values == {"model": "Small Birds"}


def test_the_bundled_fallback_is_not_called_configured_when_its_file_is_absent():
    settings = _settings()
    settings.classification.model = "model.tflite"

    model = _by_id(compute_setup_state(settings, active_model_id="model.tflite", model_readiness="missing"))["model"]

    assert model.status == "attention"
    assert model.detail_code == "model_missing"
    assert model.detail_values == {"model": ""}


def test_a_model_that_is_still_loading_is_not_called_running():
    model = _by_id(compute_setup_state(_settings(), active_model_id="small_birds", model_readiness="loading"))["model"]

    assert model.status == "optional"
    assert model.detail_code == "model_loading"
    assert model.detail_values == {"model": "Small Birds"}


@pytest.mark.asyncio
async def test_the_endpoint_does_not_report_a_reloading_classifier_as_running(client, monkeypatch):
    from app.routers import setup as setup_router

    class Reloading:
        async def collect_status(self) -> dict:
            # The old model has been dropped and its replacement is not loaded yet.
            return {"active_model_installed": True, "runtime_source": "in_process"}

    monkeypatch.setattr(setup_router, "get_classifier", lambda: Reloading())

    payload = (await client.get("/api/setup/state")).json()
    model = next(section for section in payload["sections"] if section["id"] == "model")

    assert model["detail_code"] == "model_loading"
    assert model["status"] != "ok"


@pytest.mark.parametrize("readiness", [None, "checking", "unknown"])
def test_a_model_nobody_checked_is_reported_as_chosen_only(readiness):
    model = _by_id(compute_setup_state(_settings(), active_model_id="small_birds", model_readiness=readiness))["model"]

    assert model.detail_code == "model_selected"


@pytest.mark.asyncio
async def test_the_endpoint_reports_a_classifier_that_failed_to_load_as_needing_attention(client, monkeypatch):
    from app.routers import setup as setup_router

    class BrokenInstall:
        async def collect_status(self) -> dict:
            return {
                "active_model_installed": True,
                "runtime_source": "in_process",
                "loaded": False,
                "error": "labels.txt missing",
            }

    monkeypatch.setattr(setup_router, "get_classifier", lambda: BrokenInstall())

    payload = (await client.get("/api/setup/state")).json()
    model = next(section for section in payload["sections"] if section["id"] == "model")

    assert model["status"] == "attention"
    assert model["detail_code"] == "model_failed"


def test_model_needs_attention_when_crop_detector_was_saved_as_classifier():
    state = compute_setup_state(_settings(classification=ClassificationSettings(model="bird_crop_detector")))

    model = _by_id(state)["model"]
    assert model.status == "attention"
    assert "crop detector" in model.detail.lower()
    assert model.detail_code == "model_wrong_kind"


def test_model_needs_attention_when_saved_classifier_was_retired():
    state = compute_setup_state(_settings(classification=ClassificationSettings(model="moganet_s_eu_common")))

    model = _by_id(state)["model"]
    assert model.status == "attention"
    assert "retired" in model.detail.lower()
    assert model.detail_code == "model_retired"


def test_integrations_optional_when_all_disabled():
    frigate = FrigateSettings(frigate_url="http://frigate:5000", camera=["front"], birdnet_enabled=False)
    state = compute_setup_state(_settings(frigate=frigate))
    assert _by_id(state)["integrations"].status == "optional"


def test_integrations_need_attention_when_enabled_without_required_credentials():
    frigate = FrigateSettings(frigate_url="http://frigate:5000", camera=["front"], birdnet_enabled=True, audio_topic="")
    state = compute_setup_state(
        _settings(
            frigate=frigate,
            ebird=EbirdSettings(enabled=True),
            birdweather=BirdWeatherSettings(enabled=True),
            llm=LLMSettings(enabled=True),
        )
    )
    integrations = _by_id(state)["integrations"]
    assert integrations.status == "attention"
    assert integrations.detail_code == "integrations_incomplete"
    for name in ("BirdNET-Go", "eBird", "BirdWeather", "AI analysis"):
        assert name in integrations.detail
    assert integrations.detail_values["settings_targets"] == "integrations"


def test_integrations_ha_weather_readiness_and_settings_targets():
    frigate = FrigateSettings(frigate_url="http://frigate:5000", camera=["front"], birdnet_enabled=False)

    incomplete_ha = compute_setup_state(
        _settings(
            frigate=frigate,
            ha_weather=HomeAssistantWeatherSettings(enabled=True, base_url="http://ha:8123", access_token="tok"),
        )
    )
    section = _by_id(incomplete_ha)["integrations"]
    assert section.status == "attention"
    assert "Home Assistant weather" in section.detail
    assert section.detail_values["settings_targets"] == "integrations"

    ready_ha = compute_setup_state(
        _settings(
            frigate=frigate,
            ha_weather=HomeAssistantWeatherSettings(
                enabled=True,
                base_url="http://ha:8123",
                access_token="tok",
                weather_entity="weather.home",
            ),
        )
    )
    ready_section = _by_id(ready_ha)["integrations"]
    assert ready_section.status == "ok"
    assert "Home Assistant weather" in ready_section.detail

    notifications = NotificationSettings()
    notifications.discord.enabled = True
    notif_only = compute_setup_state(_settings(frigate=frigate, notifications=notifications))
    assert _by_id(notif_only)["integrations"].detail_values["settings_targets"] == "notifications"

    both = compute_setup_state(
        _settings(
            frigate=frigate,
            notifications=notifications,
            ebird=EbirdSettings(enabled=True),
        )
    )
    assert _by_id(both)["integrations"].detail_values["settings_targets"] == "integrations,notifications"

    birdnet_only = compute_setup_state(
        _settings(
            frigate=FrigateSettings(
                frigate_url="http://frigate:5000", camera=["front"], birdnet_enabled=True, audio_topic=""
            )
        )
    )
    assert "settings_targets" not in _by_id(birdnet_only)["integrations"].detail_values


def test_integrations_ok_only_when_enabled_integrations_have_required_configuration():
    frigate = FrigateSettings(
        frigate_url="http://frigate:5000",
        mqtt_server="mqtt",
        audio_topic="birdnet",
        birdnet_url="http://birdnet:8080",
        camera=["front"],
        birdnet_enabled=True,
    )
    notifications = NotificationSettings()
    notifications.discord.enabled = True
    notifications.discord.webhook_url = "https://discord.example/webhook"
    state = compute_setup_state(
        _settings(
            frigate=frigate,
            notifications=notifications,
            ebird=EbirdSettings(enabled=True, api_key="ebird-key"),
            inaturalist=InaturalistSettings(enabled=True, client_id="client", client_secret="secret"),
            birdweather=BirdWeatherSettings(enabled=True, station_token="station"),
            llm=LLMSettings(enabled=True, api_key="llm-key"),
        )
    )

    integrations = _by_id(state)["integrations"]
    assert integrations.status == "ok"
    assert integrations.detail_code == "integrations_configured"
    for name in ("BirdNET-Go", "Notifications", "eBird", "iNaturalist", "BirdWeather", "AI analysis"):
        assert name in integrations.detail


@pytest.mark.asyncio
async def test_endpoint_returns_setup_state(client):
    response = await client.get("/api/setup/state")
    assert response.status_code == 200
    payload = response.json()
    assert "initial_setup_complete" in payload
    assert [s["id"] for s in payload["sections"]] == list(SETUP_SECTION_IDS)


def test_model_names_the_running_model_rather_than_the_saved_file_name():
    settings = _settings()
    settings.classification.model = "model.tflite"
    state = compute_setup_state(settings, active_model_id="small_birds")
    section = _by_id(state)["model"]
    assert section.detail == "Small Birds"
    assert section.detail_values == {"model": "Small Birds"}


def test_model_says_bundled_when_nobody_has_chosen_one():
    settings = _settings()
    settings.classification.model = "model.tflite"
    section = _by_id(compute_setup_state(settings, active_model_id="model.tflite"))["model"]
    assert section.status == "ok"
    assert section.detail_code == "model_fallback"


def test_birdnet_left_on_by_default_is_not_called_configured():
    frigate = FrigateSettings(frigate_url="http://frigate:5000", birdnet_enabled=True, audio_topic="birdnet")
    section = _by_id(compute_setup_state(_settings(frigate=frigate)))["integrations"]
    assert section.status == "optional"
    assert section.detail_code == "integrations_birdnet_listening"
    assert "BirdNET-Go" not in section.detail_values.get("configured", "")


def test_birdnet_with_a_url_is_configured():
    frigate = FrigateSettings(
        frigate_url="http://frigate:5000",
        birdnet_enabled=True,
        audio_topic="birdnet",
        birdnet_url="http://birdnet:8080",
    )
    section = _by_id(compute_setup_state(_settings(frigate=frigate)))["integrations"]
    assert section.status == "ok"
    assert "BirdNET-Go" in section.detail_values["configured"]
