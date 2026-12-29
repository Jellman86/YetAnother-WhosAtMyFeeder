"""A visitor who isn't signed in gets no sign of how busy the computer is (#1371)."""

import httpx
import pytest

from app.auth import create_access_token
from app.config import settings
from app.main import app
from app.routers import classifier as classifier_router

VISITOR_HEALTH_FIELDS = {
    "status",
    "service",
    "version",
    "startup_warnings",
    "startup_instance_id",
    "startup_started_at",
}

CLASSIFIER_REPORT = {
    "image_execution_mode": "subprocess",
    "active_model_id": "bird_model",
    "effective_model_id": "bird_model",
    "effective_model_name": "Bird model",
    "active_model_installed": True,
    "labels_count": 42,
    "runtime_source": "worker",
    "active_provider": "intel_gpu",
    "inference_backend": "openvino",
    "fallback_reason": None,
    "worker_in_process_fallback": {
        "active": True,
        "reason": "workers keep stopping",
        "active_seconds": 12.5,
        "classifications": 9,
    },
    "inference_health": {
        "status": "ok",
        "runtimes": {"openvino/intel_gpu/bird_model": {"samples": 32, "p95_ms": 180.0}},
    },
    "worker_pools": {"live": {"workers": 1, "restarts": 0}},
    "live_image": {"pressure_level": "high", "in_flight": 1, "queued": 7},
    "background_image_queued": 5,
    "background_throttled": True,
    "admission_recent_outcomes": [{"work_id": "background-1", "outcome": "running"}],
}


@pytest.fixture
def shared_with_visitors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings.auth, "enabled", True)
    monkeypatch.setattr(settings.auth, "initial_setup_complete", True)
    monkeypatch.setattr(settings.public_access, "enabled", True)


@pytest.fixture
def classifier_report(monkeypatch: pytest.MonkeyPatch) -> None:
    async def collect_status() -> dict[str, object]:
        return dict(CLASSIFIER_REPORT)

    monkeypatch.setattr(classifier_router.classifier_service, "collect_status", collect_status)


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def _owner() -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token('owner')}"}


@pytest.mark.asyncio
async def test_the_load_sample_is_for_the_owner_only(shared_with_visitors: None) -> None:
    async with _client() as client:
        visitor = await client.get("/api/system-telemetry")
        owner = await client.get("/api/system-telemetry", headers=_owner())

    assert visitor.status_code == 403
    assert "cpu_percent" not in visitor.text
    assert owner.status_code == 200
    assert "cpu_percent" in owner.json()


@pytest.mark.asyncio
@pytest.mark.parametrize("public_access", [True, False])
async def test_health_tells_a_visitor_whether_it_works_and_not_how_busy_it_is(
    shared_with_visitors: None, monkeypatch: pytest.MonkeyPatch, public_access: bool
) -> None:
    monkeypatch.setattr(settings.public_access, "enabled", public_access)
    async with _client() as client:
        visitor = await client.get("/health")
        rejected_token = await client.get("/health", headers={"Authorization": "Bearer not-a-token"})
        owner = await client.get("/health", headers=_owner())

    # Container health checks and uptime monitors ask without signing in, whatever is shared.
    assert visitor.status_code == rejected_token.status_code == owner.status_code == 200
    assert visitor.headers["cache-control"] == "no-store, max-age=0"
    assert set(visitor.json()) == set(rejected_token.json()) == VISITOR_HEALTH_FIELDS
    assert visitor.json()["status"] == owner.json()["status"]
    assert {"ml", "db_pool", "host", "process_memory", "event_pipeline"} <= set(owner.json())


@pytest.mark.asyncio
@pytest.mark.parametrize("public_access", [True, False])
async def test_the_deprecated_api_key_gets_the_owners_reports(
    shared_with_visitors: None, classifier_report: None, monkeypatch: pytest.MonkeyPatch, public_access: bool
) -> None:
    monkeypatch.setattr(settings, "api_key", "legacy-key")
    monkeypatch.setattr(settings.public_access, "enabled", public_access)
    async with _client() as client:
        health = await client.get("/health", headers={"X-API-Key": "legacy-key"})
        classifier = await client.get("/api/classifier/status", headers={"X-API-Key": "legacy-key"})
        wrong_key = await client.get("/health", headers={"X-API-Key": "not-the-key"})

    assert "db_pool" in health.json()
    assert "live_image" in classifier.json()
    assert set(wrong_key.json()) == VISITOR_HEALTH_FIELDS


@pytest.mark.asyncio
async def test_health_gives_the_full_report_when_sign_in_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings.auth, "enabled", False)
    async with _client() as client:
        response = await client.get("/health")

    assert "db_pool" in response.json()


@pytest.mark.asyncio
async def test_the_classifier_tells_a_visitor_what_names_birds_and_not_how_much_work_is_waiting(
    shared_with_visitors: None, classifier_report: None
) -> None:
    async with _client() as client:
        visitor = (await client.get("/api/classifier/status")).json()
        owner = (await client.get("/api/classifier/status", headers=_owner())).json()

    assert visitor == {
        "image_execution_mode": "subprocess",
        "active_model_id": "bird_model",
        "effective_model_id": "bird_model",
        "effective_model_name": "Bird model",
        "active_model_installed": True,
        "labels_count": 42,
        "runtime_source": "worker",
        "active_provider": "intel_gpu",
        "inference_backend": "openvino",
        "fallback_reason": None,
        "worker_in_process_fallback": {"active": True},
        "inference_health": {"status": "ok"},
    }
    assert owner["live_image"] == CLASSIFIER_REPORT["live_image"]
    assert owner["worker_in_process_fallback"] == CLASSIFIER_REPORT["worker_in_process_fallback"]
    assert owner["admission_recent_outcomes"] == CLASSIFIER_REPORT["admission_recent_outcomes"]
