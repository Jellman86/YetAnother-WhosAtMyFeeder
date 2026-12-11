"""The telemetry and update service moved off workers.dev, which some networks block (#1248)."""

import json
from pathlib import Path

import pytest

from app.config import Settings
from app.config_loader import load_settings_instance
from app.config_models import TelemetrySettings, telemetry_service_url

OLD = "https://yawamf-telemetry.ya-wamf.workers.dev"
NEW = "https://yawamf-telemetry.pownet.uk"
PATHS = {
    "url": "/heartbeat",
    "health_url": "/health-issues",
    "stats_url": "/stats/summary",
    "version_url": "/version",
}


@pytest.fixture(autouse=True)
def _no_telemetry_env(monkeypatch):
    for key in ("URL", "HEALTH_URL", "STATS_URL", "VERSION_URL"):
        monkeypatch.delenv(f"TELEMETRY__{key}", raising=False)


def test_every_default_uses_the_service_address():
    defaults = TelemetrySettings()

    assert {key: getattr(defaults, key) for key in PATHS} == {key: NEW + path for key, path in PATHS.items()}


@pytest.mark.parametrize("path", sorted(PATHS.values()))
def test_an_address_on_the_retired_host_moves_to_the_same_path(path):
    assert telemetry_service_url(OLD + path) == NEW + path


@pytest.mark.parametrize(
    "address",
    [
        None,
        "",
        "https://telemetry.example.org/heartbeat",
        "https://yawamf-telemetry.ya-wamf.workers.dev.example.org/heartbeat",
        "http://yawamf-telemetry.ya-wamf.workers.dev/heartbeat",
        NEW + "/heartbeat",
    ],
)
def test_any_other_address_is_kept_as_it_is(address):
    assert telemetry_service_url(address) == address


def test_saved_settings_on_the_retired_host_load_with_the_service_address(tmp_path: Path):
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({"telemetry": {key: OLD + path for key, path in PATHS.items()}}))

    loaded = load_settings_instance(Settings, config_path)

    assert {key: getattr(loaded.telemetry, key) for key in PATHS} == {key: NEW + path for key, path in PATHS.items()}


def test_an_environment_address_on_the_retired_host_moves_too(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TELEMETRY__URL", OLD + "/heartbeat")

    loaded = load_settings_instance(Settings, tmp_path / "config.json")

    assert loaded.telemetry.url == NEW + "/heartbeat"


def test_a_saved_custom_address_is_kept(tmp_path: Path):
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({"telemetry": {"version_url": "https://telemetry.example.org/version"}}))

    loaded = load_settings_instance(Settings, config_path)

    assert loaded.telemetry.version_url == "https://telemetry.example.org/version"


def test_a_malformed_saved_update_address_does_not_prevent_settings_loading(tmp_path: Path):
    address = "https://[broken-ipv6/version"
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({"telemetry": {"version_url": address}}))

    loaded = load_settings_instance(Settings, config_path)

    assert loaded.telemetry.version_url == address
