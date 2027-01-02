import asyncio
import json
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio

import app.config as config_module
from app.config import Settings, settings, settings_at_start
from app.main import app
from app.routers import settings as settings_router
from app.routers import backfill as backfill_router
from app.services.settings_update import publish_settings
from app.services.maintenance_coordinator import maintenance_coordinator
from app.services.ai_service import AIConnectionTestResult


@pytest_asyncio.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture(autouse=True)
def reset_auth_config():
    original_auth_enabled = settings.auth.enabled
    original_public_enabled = settings.public_access.enabled
    original_telemetry_enabled = settings.telemetry.enabled
    original_telemetry_health_enabled = settings.telemetry.health_enabled
    original_telemetry_installation_id = settings.telemetry.installation_id
    original_background_worker_count = settings.classification.background_worker_count
    original_maintenance_max_concurrent = settings.maintenance.max_concurrent
    yield
    settings.auth.enabled = original_auth_enabled
    settings.public_access.enabled = original_public_enabled
    settings.telemetry.enabled = original_telemetry_enabled
    settings.telemetry.health_enabled = original_telemetry_health_enabled
    settings.telemetry.installation_id = original_telemetry_installation_id
    settings.classification.background_worker_count = original_background_worker_count
    settings.maintenance.max_concurrent = original_maintenance_max_concurrent


@pytest_asyncio.fixture(autouse=True)
async def reset_maintenance_coordinator():
    await maintenance_coordinator.reset()
    yield
    await maintenance_coordinator.reset()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "invalid_patch, status_code",
    [
        ({"notifications_instance_url": "not-a-url"}, 422),
        ({"notifications_link_target": "elsewhere"}, 422),
        ({"auto_analyze_unknowns_time": "25:00"}, 422),
        ({"auth_enabled": True}, 422),
    ],
)
async def test_rejected_settings_update_preserves_memory_and_file(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, tmp_path, invalid_patch: dict, status_code: int
):
    snapshot = settings.model_copy(deep=True)
    try:
        settings.auth.enabled = False
        settings.auth.password_hash = None
        settings.public_access.enabled = False
        path = tmp_path / "config.json"
        monkeypatch.setattr(config_module, "CONFIG_PATH", path)
        await settings.save()
        before = settings.model_dump(mode="json")
        saved_before = path.read_bytes()
        save = AsyncMock()
        monkeypatch.setattr(Settings, "save", save)
        broadcast = AsyncMock()
        monkeypatch.setattr("app.services.broadcaster.broadcaster.broadcast", broadcast)
        heartbeat = AsyncMock()
        monkeypatch.setattr(settings_router.telemetry_service, "force_heartbeat", heartbeat)

        response = await client.post(
            "/api/settings",
            json={"public_access_enabled": True, "telemetry_enabled": True, **invalid_patch},
        )

        assert response.status_code == status_code, response.text
        assert settings.model_dump(mode="json") == before
        assert path.read_bytes() == saved_before
        save.assert_not_awaited()
        broadcast.assert_not_awaited()
        heartbeat.assert_not_awaited()
    finally:
        for field in Settings.model_fields:
            setattr(settings, field, getattr(snapshot, field))


@pytest.mark.asyncio
async def test_failed_settings_save_preserves_live_references_file_and_side_effects(monkeypatch, tmp_path):
    from fastapi import BackgroundTasks
    from app.auth import AuthContext, AuthLevel

    from app.services import settings_update

    monkeypatch.setattr(settings_update, "settings_update_lock", asyncio.Lock())
    snapshot = settings.model_copy(deep=True)
    path = tmp_path / "config.json"
    monkeypatch.setattr(config_module, "CONFIG_PATH", path)
    settings.public_access.enabled = False
    await settings.save()
    before = settings.model_dump(mode="json")
    saved_before = path.read_bytes()
    public = settings.public_access
    telegram = settings.notifications.telegram
    broadcast = AsyncMock()
    monkeypatch.setattr("app.services.broadcaster.broadcaster.broadcast", broadcast)
    monkeypatch.setattr(Settings, "save", AsyncMock(side_effect=OSError("disk full")))
    tasks = BackgroundTasks()
    try:
        with pytest.raises(OSError, match="disk full"):
            await settings_router.update_settings(
                settings_router.SettingsUpdate(public_access_enabled=True, telemetry_enabled=True),
                tasks,
                AuthContext(auth_level=AuthLevel.OWNER, username="test"),
            )
        assert settings.model_dump(mode="json") == before
        assert path.read_bytes() == saved_before
        assert settings.public_access is public
        assert settings.notifications.telegram is telegram
        assert tasks.tasks == []
        broadcast.assert_not_awaited()
    finally:
        for field in Settings.model_fields:
            setattr(settings, field, getattr(snapshot, field))


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_first", [False, True])
async def test_settings_writers_serialize_candidate_creation_and_publish_after_save(monkeypatch, tmp_path, fail_first):
    from fastapi import BackgroundTasks
    from app.auth import AuthContext, AuthLevel

    from app.services import settings_update

    monkeypatch.setattr(settings_update, "settings_update_lock", asyncio.Lock())
    snapshot = settings.model_copy(deep=True)
    path = tmp_path / "config.json"
    monkeypatch.setattr(config_module, "CONFIG_PATH", path)
    settings.public_access.enabled = False
    settings.appearance.color_theme = "default"
    await settings.save()
    before = settings.model_dump(mode="json")
    saved_before = path.read_bytes()
    public = settings.public_access
    telegram = settings.notifications.telegram
    entered = asyncio.Event()
    release = asyncio.Event()
    second_started = asyncio.Event()
    original_save = Settings.save
    saved = []

    async def controlled_save(candidate):
        saved.append(candidate.model_dump(mode="json"))
        if len(saved) == 1:
            entered.set()
            await release.wait()
            if fail_first:
                raise OSError("disk full")
        await original_save(candidate)

    monkeypatch.setattr(Settings, "save", controlled_save)
    broadcasts = []

    async def broadcast(_event):
        assert json.loads(path.read_text()) == settings.model_dump(mode="json")
        broadcasts.append(settings.model_dump(mode="json"))

    monkeypatch.setattr("app.services.broadcaster.broadcaster.broadcast", broadcast)
    auth = AuthContext(auth_level=AuthLevel.OWNER, username="test")
    first = asyncio.create_task(
        settings_router.update_settings(
            settings_router.SettingsUpdate(public_access_enabled=True), BackgroundTasks(), auth
        )
    )

    async def second_update():
        second_started.set()
        return await settings_router.update_settings(
            settings_router.SettingsUpdate(appearance_color_theme="bluetit"), BackgroundTasks(), auth
        )

    second = None
    try:
        await asyncio.wait_for(entered.wait(), 5)
        second = asyncio.create_task(second_update())
        await asyncio.wait_for(second_started.wait(), 5)
        assert settings.model_dump(mode="json") == before
        assert path.read_bytes() == saved_before
        assert len(saved) == 1
        release.set()
        results = await asyncio.wait_for(asyncio.gather(first, second, return_exceptions=True), 5)
        assert isinstance(results[0], OSError) if fail_first else results[0].status == "updated"
        assert results[1].status == "updated"
        assert len(saved) == 2
        assert saved[0]["public_access"]["enabled"] is True
        assert saved[1]["public_access"]["enabled"] is not fail_first
        assert settings.public_access.enabled is not fail_first
        assert settings.appearance.color_theme == "bluetit"
        assert json.loads(path.read_text()) == settings.model_dump(mode="json")
        assert len(broadcasts) == (1 if fail_first else 2)
        assert settings.public_access is public
        assert settings.notifications.telegram is telegram
    finally:
        release.set()
        await asyncio.gather(first, *([second] if second else []), return_exceptions=True)
        for field in Settings.model_fields:
            setattr(settings, field, getattr(snapshot, field))


@pytest.mark.asyncio
async def test_cancelled_settings_writer_finishes_persistence_before_next_writer(monkeypatch, tmp_path):
    from fastapi import BackgroundTasks
    from app.auth import AuthContext, AuthLevel
    from app.services import settings_update

    monkeypatch.setattr(settings_update, "settings_update_lock", asyncio.Lock())
    snapshot = settings.model_copy(deep=True)
    monkeypatch.setattr(config_module, "CONFIG_PATH", tmp_path / "config.json")
    entered, release, cancelled = asyncio.Event(), asyncio.Event(), asyncio.Event()
    original_save = Settings.save
    saves = 0

    async def controlled_save(candidate):
        nonlocal saves
        saves += 1
        if saves == 1:
            entered.set()
            await release.wait()
        await original_save(candidate)

    monkeypatch.setattr(Settings, "save", controlled_save)
    auth = AuthContext(auth_level=AuthLevel.OWNER, username="test")

    async def update(patch):
        try:
            return await settings_router.update_settings(patch, BackgroundTasks(), auth)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    first = asyncio.create_task(update(settings_router.SettingsUpdate(public_access_enabled=True)))
    second = None
    try:
        await asyncio.wait_for(entered.wait(), 5)
        first.cancel()
        second = asyncio.create_task(update(settings_router.SettingsUpdate(appearance_font_theme="classic")))
        release.set()
        results = await asyncio.wait_for(asyncio.gather(first, second, return_exceptions=True), 5)
        assert isinstance(results[0], asyncio.CancelledError)
        assert cancelled.is_set()
        assert saves == 2
        assert settings.public_access.enabled is True
        assert json.loads(config_module.CONFIG_PATH.read_text()) == settings.model_dump(mode="json")
    finally:
        release.set()
        await asyncio.gather(first, *([second] if second else []), return_exceptions=True)
        for field in Settings.model_fields:
            setattr(settings, field, getattr(snapshot, field))


@pytest.mark.asyncio
async def test_failed_settings_import_preserves_memory_and_file(monkeypatch, tmp_path):
    from fastapi import BackgroundTasks
    from app.auth import AuthContext, AuthLevel
    from app.services import settings_update

    monkeypatch.setattr(settings_update, "settings_update_lock", asyncio.Lock())
    snapshot = settings.model_copy(deep=True)
    monkeypatch.setattr(config_module, "CONFIG_PATH", tmp_path / "config.json")
    await settings.save()
    saved_before = config_module.CONFIG_PATH.read_bytes()
    payload = settings_router._config_backup_payload()
    payload["config"]["public_access"]["enabled"] = not settings.public_access.enabled
    monkeypatch.setattr(Settings, "save", AsyncMock(side_effect=OSError("disk full")))
    broadcast = AsyncMock()
    monkeypatch.setattr("app.services.broadcaster.broadcaster.broadcast", broadcast)
    tasks = BackgroundTasks()
    try:
        with pytest.raises(OSError, match="disk full"):
            await settings_router.import_settings(
                tasks, payload, AuthContext(auth_level=AuthLevel.OWNER, username="test")
            )
        assert settings.model_dump() == snapshot.model_dump()
        assert config_module.CONFIG_PATH.read_bytes() == saved_before
        assert tasks.tasks == []
        broadcast.assert_not_awaited()
    finally:
        for field in Settings.model_fields:
            setattr(settings, field, getattr(snapshot, field))


@pytest.mark.asyncio
async def test_settings_roundtrip_personalized_rerank_enabled(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    get_before = await client.get("/api/settings")
    assert get_before.status_code == 200, get_before.text
    before_payload = get_before.json()

    assert "personalized_rerank_enabled" in before_payload

    update_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "personalized_rerank_enabled": True,
    }
    post_resp = await client.post("/api/settings", json=update_payload)
    assert post_resp.status_code == 200, post_resp.text

    get_after = await client.get("/api/settings")
    assert get_after.status_code == 200, get_after.text
    after_payload = get_after.json()
    assert after_payload["personalized_rerank_enabled"] is True


@pytest.mark.asyncio
async def test_settings_accepts_telemetry_only_partial_update(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.telemetry.enabled = False

    post_resp = await client.post("/api/settings", json={"telemetry_enabled": True})
    assert post_resp.status_code == 200, post_resp.text

    get_after = await client.get("/api/settings")
    assert get_after.status_code == 200, get_after.text
    after_payload = get_after.json()
    assert after_payload["telemetry_enabled"] is True


@pytest.mark.asyncio
async def test_disabling_all_telemetry_requests_remote_deletion(client: httpx.AsyncClient, monkeypatch):
    installation_id = "00000000-0000-0000-0000-000000000077"
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.telemetry.enabled = True
    settings.telemetry.health_enabled = True
    settings.telemetry.installation_id = installation_id
    forget = AsyncMock(return_value=True)
    monkeypatch.setattr(settings_router.telemetry_service, "forget_installation", forget)

    response = await client.post(
        "/api/settings",
        json={"telemetry_enabled": False, "telemetry_health_enabled": False},
    )

    assert response.status_code == 200, response.text
    forget.assert_awaited_once_with(installation_id)


@pytest.mark.asyncio
async def test_settings_roundtrip_frigate_missing_behavior(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    get_before = await client.get("/api/settings")
    assert get_before.status_code == 200, get_before.text
    before_payload = get_before.json()

    assert "frigate_missing_behavior" in before_payload

    update_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "frigate_missing_behavior": "keep",
    }
    post_resp = await client.post("/api/settings", json=update_payload)
    assert post_resp.status_code == 200, post_resp.text

    get_after = await client.get("/api/settings")
    assert get_after.status_code == 200, get_after.text
    after_payload = get_after.json()
    assert after_payload["frigate_missing_behavior"] == "keep"


@pytest.mark.asyncio
async def test_settings_roundtrip_birdnet_internal_and_external_urls(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    get_before = await client.get("/api/settings")
    assert get_before.status_code == 200, get_before.text
    before_payload = get_before.json()

    assert "birdnet_url" in before_payload
    assert "birdnet_external_url" in before_payload

    update_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "birdnet_url": " http://birdnet-go:8080/ ",
        "birdnet_external_url": " https://birdnet.example.com/ ",
    }
    post_resp = await client.post("/api/settings", json=update_payload)
    assert post_resp.status_code == 200, post_resp.text

    get_after = await client.get("/api/settings")
    assert get_after.status_code == 200, get_after.text
    after_payload = get_after.json()
    assert after_payload["birdnet_url"] == "http://birdnet-go:8080"
    assert after_payload["birdnet_external_url"] == "https://birdnet.example.com"


@pytest.mark.asyncio
async def test_settings_roundtrip_frigate_external_url(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    get_before = await client.get("/api/settings")
    assert get_before.status_code == 200, get_before.text
    before_payload = get_before.json()

    assert "frigate_external_url" in before_payload

    update_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "frigate_external_url": " https://frigate.example.com/ ",
    }
    post_resp = await client.post("/api/settings", json=update_payload)
    assert post_resp.status_code == 200, post_resp.text

    get_after = await client.get("/api/settings")
    assert get_after.status_code == 200, get_after.text
    after_payload = get_after.json()
    assert after_payload["frigate_external_url"] == "https://frigate.example.com"

    omitting_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
    }
    post_resp = await client.post("/api/settings", json=omitting_payload)
    assert post_resp.status_code == 200, post_resp.text

    get_final = await client.get("/api/settings")
    assert get_final.json()["frigate_external_url"] == "https://frigate.example.com"


@pytest.mark.asyncio
async def test_settings_roundtrip_worker_counts(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    get_before = await client.get("/api/settings")
    assert get_before.status_code == 200, get_before.text
    before_payload = get_before.json()
    assert "live_worker_count" in before_payload
    assert "background_worker_count" in before_payload

    base = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
    }

    post_resp = await client.post("/api/settings", json={**base, "live_worker_count": 2, "background_worker_count": 1})
    assert post_resp.status_code == 200, post_resp.text
    after = (await client.get("/api/settings")).json()
    assert after["live_worker_count"] == 2
    assert after["background_worker_count"] == 1

    # Omitting the fields leaves the stored values untouched.
    post_resp = await client.post("/api/settings", json=base)
    assert post_resp.status_code == 200, post_resp.text
    assert (await client.get("/api/settings")).json()["live_worker_count"] == 2

    # Explicit null returns the count to the default-resolution path.
    post_resp = await client.post(
        "/api/settings", json={**base, "live_worker_count": None, "background_worker_count": None}
    )
    assert post_resp.status_code == 200, post_resp.text
    final = (await client.get("/api/settings")).json()
    assert final["live_worker_count"] is None
    assert final["background_worker_count"] is None

    # Out-of-range counts are rejected, not clamped silently.
    post_resp = await client.post("/api/settings", json={**base, "live_worker_count": 0})
    assert post_resp.status_code == 422


@pytest.mark.asyncio
async def test_settings_rejects_enabling_auth_without_password(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.auth.password_hash = None
    settings.public_access.enabled = False

    get_before = await client.get("/api/settings")
    assert get_before.status_code == 200, get_before.text
    before_payload = get_before.json()

    update_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "auth_enabled": True,
        "auth_username": "root",
    }
    post_resp = await client.post("/api/settings", json=update_payload)
    assert post_resp.status_code == 422, post_resp.text
    assert "Password is required when enabling authentication" in post_resp.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "invalid_patch, field",
    [
        ({"notifications_instance_url": "feeder.local:9852"}, "notifications_instance_url"),
        ({"auth_enabled": True, "auth_username": "root"}, "auth_password"),
        ({"mqtt_port": 70000}, "mqtt_port"),
        ({"frigate_url": "not a url"}, "frigate_url"),
    ],
)
async def test_settings_rejections_name_the_field_the_form_must_mark(
    client: httpx.AsyncClient, invalid_patch: dict, field: str
):
    # The Settings form puts each rejection on its own field, so every refusal a form save can
    # meet uses the validation shape: a list of errors, each locating its field in the body.
    settings.auth.enabled = False
    settings.auth.password_hash = None
    settings.public_access.enabled = False

    post_resp = await client.post("/api/settings", json=invalid_patch)

    assert post_resp.status_code == 422, post_resp.text
    detail = post_resp.json()["detail"]
    assert isinstance(detail, list), detail
    assert [error["loc"] for error in detail] == [["body", field]]
    assert all(error["msg"] for error in detail)
    # A refusal never echoes what was sent: the rejected value may be a secret.
    assert all("input" not in error for error in detail if error["loc"][-1] == "auth_password")


@pytest.mark.asyncio
async def test_settings_allows_enabling_auth_with_password(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.auth.password_hash = None
    settings.public_access.enabled = False

    get_before = await client.get("/api/settings")
    assert get_before.status_code == 200, get_before.text
    before_payload = get_before.json()

    update_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "auth_enabled": True,
        "auth_username": "root",
        "auth_password": "root1234",
    }
    post_resp = await client.post("/api/settings", json=update_payload)
    assert post_resp.status_code == 200, post_resp.text
    assert settings.auth.enabled is True
    assert settings.auth.username == "root"
    assert settings.auth.password_hash is not None


@pytest.mark.asyncio
async def test_settings_rejects_new_password_over_72_utf8_bytes(client: httpx.AsyncClient):
    response = await client.post(
        "/api/settings",
        json={"auth_password": "A1" + ("é" * 36)},
    )

    assert response.status_code == 422
    assert "72 UTF-8 bytes or fewer" in response.text


@pytest.mark.asyncio
async def test_settings_export_includes_unredacted_config_secrets(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.frigate.mqtt_password = "mqtt-secret"
    settings.llm.api_key = "llm-secret"

    response = await client.get("/api/settings/export")
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    assert "yawamf-config-backup" in response.headers["Content-Disposition"]

    payload = response.json()
    assert payload["format"] == settings_router.CONFIG_BACKUP_FORMAT
    assert payload["format_version"] == settings_router.CONFIG_BACKUP_FORMAT_VERSION
    assert payload["includes_secrets"] is True
    assert payload["config"]["frigate"]["mqtt_password"] == "mqtt-secret"
    assert payload["config"]["llm"]["api_key"] == "llm-secret"


@pytest.mark.asyncio
async def test_settings_import_replaces_config_and_persists(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    snapshot = settings.model_copy(deep=True)
    saved = False

    async def fake_save(self=None):
        nonlocal saved
        saved = True

    monkeypatch.setattr(Settings, "save", fake_save)
    settings.auth.enabled = False
    settings.public_access.enabled = False

    try:
        backup = {
            "format": settings_router.CONFIG_BACKUP_FORMAT,
            "format_version": settings_router.CONFIG_BACKUP_FORMAT_VERSION,
            "includes_secrets": True,
            "config": settings.model_dump(mode="json"),
        }
        backup["config"]["frigate"]["mqtt_password"] = "imported-mqtt-secret"
        backup["config"]["llm"]["api_key"] = "imported-llm-secret"
        backup["config"]["maintenance"]["retention_days"] = 14

        response = await client.post("/api/settings/import", json=backup)
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["status"] == "imported"
        assert "frigate" in payload["changed_fields"]
        assert "llm" in payload["changed_fields"]
        assert "maintenance" in payload["changed_fields"]
        assert saved is True
        assert settings.frigate.mqtt_password == "imported-mqtt-secret"
        assert settings.llm.api_key == "imported-llm-secret"
        assert settings.maintenance.retention_days == 14
    finally:
        publish_settings(settings, snapshot)


@pytest.mark.asyncio
async def test_analysis_status_is_not_cacheable(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    response = await client.get("/api/maintenance/analysis/status")
    assert response.status_code == 200, response.text
    assert response.headers.get("Cache-Control") == "no-store, max-age=0"
    assert response.headers.get("Pragma") == "no-cache"
    payload = response.json()
    assert payload["queue_limit"] == settings_router.BATCH_ANALYSIS_MAX_QUEUE_PER_RUN
    assert payload["scan_limit"] == settings_router.BATCH_ANALYSIS_MAX_SCAN_PER_RUN


@pytest.mark.asyncio
async def test_analyze_unknowns_coalesces_when_maintenance_video_is_already_in_progress(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    def _busy_status():
        return {
            "pending": 6,
            "active": 1,
            "circuit_open": False,
            "maintenance_circuit_open": False,
            "maintenance_state": "deprioritized",
            "maintenance_status_message": "Maintenance video analysis is already in progress.",
            "pending_maintenance": 6,
            "active_maintenance": 1,
            "oldest_maintenance_pending_age_seconds": 22.0,
            "maintenance_starvation_relief_active": False,
            "throttled_for_live_pressure": True,
            "throttled_for_mqtt_pressure": False,
            "live_pressure_active": True,
            "live_in_flight": 2,
            "live_queued": 5,
            "mqtt_in_flight": 0,
            "mqtt_in_flight_capacity": 200,
            "max_concurrent_configured": 4,
            "max_concurrent_effective": 0,
            "mqtt_pressure_level": "normal",
        }

    async def _unexpected_run():
        raise AssertionError("analyze unknowns should have been coalesced")

    monkeypatch.setattr(
        settings_router.auto_video_classifier,
        "get_maintenance_guardrail_status",
        _busy_status,
    )
    monkeypatch.setattr(settings_router, "_run_analyze_unknowns", _unexpected_run)

    response = await client.post("/api/maintenance/analyze-unknowns")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["status"] == "in_progress"
    assert "already in progress" in payload["message"].lower()


@pytest.mark.asyncio
async def test_taxonomy_sync_rejects_when_maintenance_pressure_is_high(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    monkeypatch.setattr(
        settings_router.canonical_identity_repair_service,
        "get_status",
        lambda: {"is_running": False, "processed": 0, "total": 0, "current_item": None, "error": None},
    )
    monkeypatch.setattr(
        settings_router.auto_video_classifier,
        "get_maintenance_guardrail_status",
        lambda: {
            "pending": 28,
            "active": 1,
            "circuit_open": False,
            "maintenance_circuit_open": False,
            "maintenance_state": "stalled",
            "maintenance_status_message": "Maintenance work is already heavily backlogged.",
            "pending_maintenance": 28,
            "active_maintenance": 1,
            "oldest_maintenance_pending_age_seconds": 91.0,
            "maintenance_starvation_relief_active": True,
            "throttled_for_live_pressure": True,
            "throttled_for_mqtt_pressure": False,
            "live_pressure_active": True,
            "live_in_flight": 2,
            "live_queued": 4,
            "mqtt_in_flight": 0,
            "mqtt_in_flight_capacity": 200,
            "max_concurrent_configured": 4,
            "max_concurrent_effective": 1,
            "mqtt_pressure_level": "normal",
        },
    )

    response = await client.post("/api/maintenance/taxonomy/sync")
    assert response.status_code == 409, response.text
    assert "backlogged" in response.text.lower()


@pytest.mark.asyncio
async def test_backfill_async_rejects_when_taxonomy_sync_is_running(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    backfill_router._JOB_STORE.clear()
    backfill_router._LATEST_JOB_BY_KIND.clear()
    backfill_router._JOB_TASKS.clear()

    monkeypatch.setattr(
        backfill_router.canonical_identity_repair_service,
        "get_status",
        lambda: {
            "is_running": True,
            "processed": 12,
            "total": 50,
            "current_item": "Blue Tit",
            "error": None,
        },
    )
    monkeypatch.setattr(
        backfill_router.auto_video_classifier,
        "get_maintenance_guardrail_status",
        lambda: {
            "pending": 0,
            "active": 0,
            "circuit_open": False,
            "maintenance_circuit_open": False,
            "maintenance_state": "idle",
            "maintenance_status_message": "",
            "pending_maintenance": 0,
            "active_maintenance": 0,
            "oldest_maintenance_pending_age_seconds": None,
            "maintenance_starvation_relief_active": False,
            "throttled_for_live_pressure": False,
            "throttled_for_mqtt_pressure": False,
            "live_pressure_active": False,
            "live_in_flight": 0,
            "live_queued": 0,
            "mqtt_in_flight": 0,
            "mqtt_in_flight_capacity": 200,
            "max_concurrent_configured": 4,
            "max_concurrent_effective": 4,
            "mqtt_pressure_level": "normal",
        },
    )

    response = await client.post("/api/backfill/async", json={"date_range": "week"})
    assert response.status_code == 409, response.text
    assert "taxonomy" in response.text.lower()


@pytest.mark.asyncio
async def test_database_reset_waits_for_cancelled_backfill_tasks(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    backfill_router._JOB_STORE.clear()
    backfill_router._LATEST_JOB_BY_KIND.clear()
    backfill_router._JOB_TASKS.clear()

    started = asyncio.Event()
    cleaned_up = asyncio.Event()

    async def lingering_backfill() -> None:
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            cleaned_up.set()

    task = asyncio.create_task(lingering_backfill())
    await started.wait()
    backfill_router._JOB_TASKS["job-reset-race"] = task
    monkeypatch.setattr(backfill_router.auto_video_classifier, "reset_state", AsyncMock())
    monkeypatch.setattr(
        backfill_router.media_cache,
        "clear_all",
        AsyncMock(return_value={"snapshots_deleted": 0, "clips_deleted": 0, "bytes_freed": 0}),
    )

    response = await client.delete("/api/backfill/reset")

    assert response.status_code == 200, response.text
    assert task.done()
    assert cleaned_up.is_set()
    assert backfill_router._JOB_TASKS == {}


@pytest.mark.asyncio
async def test_taxonomy_sync_derives_reject_new_work_from_partial_guardrail_payload(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    monkeypatch.setattr(
        settings_router.canonical_identity_repair_service,
        "get_status",
        lambda: {"is_running": False, "processed": 0, "total": 0, "current_item": None, "error": None},
    )
    monkeypatch.setattr(
        settings_router.auto_video_classifier,
        "get_maintenance_guardrail_status",
        lambda: {
            "maintenance_state": "stalled",
            "maintenance_status_message": "Maintenance work is already heavily backlogged.",
            "pending_maintenance": 5,
            "active_maintenance": 1,
            "oldest_maintenance_pending_age_seconds": 91.0,
            "maintenance_circuit_open": False,
        },
    )

    response = await client.post("/api/maintenance/taxonomy/sync")
    assert response.status_code == 409, response.text
    assert "backlogged" in response.text.lower()


@pytest.mark.asyncio
async def test_backfill_async_rejects_when_maintenance_pressure_is_high(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    backfill_router._JOB_STORE.clear()
    backfill_router._LATEST_JOB_BY_KIND.clear()
    backfill_router._JOB_TASKS.clear()

    monkeypatch.setattr(
        backfill_router.canonical_identity_repair_service,
        "get_status",
        lambda: {
            "is_running": False,
            "processed": 0,
            "total": 0,
            "current_item": None,
            "error": None,
        },
    )
    monkeypatch.setattr(
        backfill_router.auto_video_classifier,
        "get_maintenance_guardrail_status",
        lambda: {
            "maintenance_state": "stalled",
            "maintenance_status_message": "Maintenance work is already heavily backlogged.",
            "pending_maintenance": 12,
            "active_maintenance": 1,
            "oldest_maintenance_pending_age_seconds": 91.0,
            "maintenance_circuit_open": False,
        },
    )

    response = await client.post("/api/backfill/async", json={"date_range": "week"})
    assert response.status_code == 409, response.text
    assert "backlogged" in response.text.lower()


@pytest.mark.asyncio
async def test_backfill_async_rejects_when_same_kind_maintenance_slot_is_occupied(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    # Issue #33: capacity is now per-kind, so only a concurrent *backfill*
    # holder should block a new /api/backfill/async request. A holder on a
    # different kind (e.g. taxonomy_sync) must no longer block it.
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.classification.background_worker_count = 2
    settings.maintenance.max_concurrent = 1
    backfill_router._JOB_STORE.clear()
    backfill_router._LATEST_JOB_BY_KIND.clear()
    backfill_router._JOB_TASKS.clear()

    monkeypatch.setattr(
        backfill_router.canonical_identity_repair_service,
        "get_status",
        lambda: {
            "is_running": False,
            "processed": 0,
            "total": 0,
            "current_item": None,
            "error": None,
        },
    )

    acquired = await maintenance_coordinator.try_acquire("test-maintenance-slot", kind="backfill")
    assert acquired is True
    try:
        response = await client.post("/api/backfill/async", json={"date_range": "week"})
        assert response.status_code == 409, response.text
        assert "maintenance work is running" in response.text.lower()
    finally:
        await maintenance_coordinator.release("test-maintenance-slot")


@pytest.mark.asyncio
async def test_backfill_async_proceeds_when_a_different_kind_is_running(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    # Regression for issue #33: a long-running video_classification holder
    # used to pin the single global maintenance slot and block user-initiated
    # backfill indefinitely. Per-kind capacity means different kinds are
    # independent.
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.classification.background_worker_count = 2
    settings.maintenance.max_concurrent = 1
    backfill_router._JOB_STORE.clear()
    backfill_router._LATEST_JOB_BY_KIND.clear()
    backfill_router._JOB_TASKS.clear()

    monkeypatch.setattr(
        backfill_router.canonical_identity_repair_service,
        "get_status",
        lambda: {
            "is_running": False,
            "processed": 0,
            "total": 0,
            "current_item": None,
            "error": None,
        },
    )

    acquired = await maintenance_coordinator.try_acquire("test-video-slot", kind="video_classification")
    assert acquired is True
    try:
        response = await client.post("/api/backfill/async", json={"date_range": "week"})
        # The request should be accepted — a concurrent video_classification
        # holder must not block a backfill kick-off.
        assert response.status_code != 409, response.text
    finally:
        await maintenance_coordinator.release("test-video-slot")


@pytest.mark.asyncio
async def test_analyze_unknowns_coalesces_when_same_kind_slot_is_occupied(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.classification.background_worker_count = 2
    settings.maintenance.max_concurrent = 1

    async def _unexpected_run():
        raise AssertionError("analyze unknowns should have been coalesced")

    monkeypatch.setattr(settings_router, "_run_analyze_unknowns", _unexpected_run)

    acquired = await maintenance_coordinator.try_acquire("test-maintenance-slot", kind="analyze_unknowns")
    assert acquired is True
    try:
        response = await client.post("/api/maintenance/analyze-unknowns")
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["status"] == "in_progress"
        assert "already in progress" in payload["message"].lower()
    finally:
        await maintenance_coordinator.release("test-maintenance-slot")


@pytest.mark.asyncio
async def test_timezone_repair_preview_rejects_when_same_kind_slot_is_occupied(
    client: httpx.AsyncClient,
):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.classification.background_worker_count = 2
    settings.maintenance.max_concurrent = 1

    acquired = await maintenance_coordinator.try_acquire("test-maintenance-slot", kind="timezone_repair")
    assert acquired is True
    try:
        response = await client.get("/api/maintenance/timezone-repair/preview")
        assert response.status_code == 409, response.text
        assert "maintenance work is running" in response.text.lower()
    finally:
        await maintenance_coordinator.release("test-maintenance-slot")


@pytest.mark.asyncio
async def test_timezone_repair_apply_rejects_when_same_kind_slot_is_occupied(
    client: httpx.AsyncClient,
):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.classification.background_worker_count = 2
    settings.maintenance.max_concurrent = 1

    acquired = await maintenance_coordinator.try_acquire("test-maintenance-slot", kind="timezone_repair")
    assert acquired is True
    try:
        response = await client.post("/api/maintenance/timezone-repair/apply", json={"confirm": True})
        assert response.status_code == 409, response.text
        assert "maintenance work is running" in response.text.lower()
    finally:
        await maintenance_coordinator.release("test-maintenance-slot")


@pytest.mark.asyncio
async def test_maintenance_coordinator_rejects_duplicate_holder_acquire():
    acquired = await maintenance_coordinator.try_acquire("dup-holder", kind="backfill")
    assert acquired is True
    try:
        acquired_again = await maintenance_coordinator.try_acquire("dup-holder", kind="backfill")
        assert acquired_again is False
    finally:
        await maintenance_coordinator.release("dup-holder")


@pytest.mark.asyncio
async def test_settings_roundtrip_maintenance_max_concurrent(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    get_before = await client.get("/api/settings")
    assert get_before.status_code == 200, get_before.text
    before_payload = get_before.json()

    assert "maintenance_max_concurrent" in before_payload
    original_limit = before_payload["maintenance_max_concurrent"]

    update_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "maintenance_max_concurrent": 2,
    }
    post_resp = await client.post("/api/settings", json=update_payload)
    assert post_resp.status_code == 200, post_resp.text

    get_after = await client.get("/api/settings")
    assert get_after.status_code == 200, get_after.text
    after_payload = get_after.json()
    assert after_payload["maintenance_max_concurrent"] == 2

    restore_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "maintenance_max_concurrent": original_limit,
    }
    restore_resp = await client.post("/api/settings", json=restore_payload)
    assert restore_resp.status_code == 200, restore_resp.text


@pytest.mark.asyncio
async def test_settings_include_maintenance_video_circuit_fields_and_reset_reports_both(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    get_resp = await client.get("/api/settings")
    assert get_resp.status_code == 200, get_resp.text
    payload = get_resp.json()

    assert "video_classification_maintenance_circuit_open" in payload
    assert "video_classification_maintenance_circuit_until" in payload
    assert "video_classification_maintenance_circuit_failures" in payload

    reset_resp = await client.post("/api/maintenance/video-classification/reset-circuit")
    assert reset_resp.status_code == 200, reset_resp.text
    reset_payload = reset_resp.json()
    assert "live_circuit" in reset_payload
    assert "maintenance_circuit" in reset_payload


@pytest.mark.asyncio
async def test_settings_roundtrip_strict_non_finite_output(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    get_before = await client.get("/api/settings")
    assert get_before.status_code == 200, get_before.text
    before_payload = get_before.json()

    assert "strict_non_finite_output" in before_payload

    original_value = bool(before_payload["strict_non_finite_output"])
    updated_value = not original_value

    update_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "strict_non_finite_output": updated_value,
    }
    post_resp = await client.post("/api/settings", json=update_payload)
    assert post_resp.status_code == 200, post_resp.text

    get_after = await client.get("/api/settings")
    assert get_after.status_code == 200, get_after.text
    after_payload = get_after.json()
    assert after_payload["strict_non_finite_output"] is updated_value

    restore_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "strict_non_finite_output": original_value,
    }
    restore_resp = await client.post("/api/settings", json=restore_payload)
    assert restore_resp.status_code == 200, restore_resp.text


@pytest.mark.asyncio
async def test_settings_roundtrip_bird_model_region_override(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    get_before = await client.get("/api/settings")
    assert get_before.status_code == 200, get_before.text
    before_payload = get_before.json()

    assert "bird_model_region_override" in before_payload

    update_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "bird_model_region_override": "eu",
    }
    post_resp = await client.post("/api/settings", json=update_payload)
    assert post_resp.status_code == 200, post_resp.text

    get_after = await client.get("/api/settings")
    assert get_after.status_code == 200, get_after.text
    after_payload = get_after.json()
    assert after_payload["bird_model_region_override"] == "eu"

    invalid_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "bird_model_region_override": "not-real",
    }
    invalid_resp = await client.post("/api/settings", json=invalid_payload)
    assert invalid_resp.status_code == 200, invalid_resp.text

    get_invalid = await client.get("/api/settings")
    assert get_invalid.status_code == 200, get_invalid.text
    invalid_after_payload = get_invalid.json()
    assert invalid_after_payload["bird_model_region_override"] == "auto"

    restore_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "bird_model_region_override": "auto",
    }
    restore_resp = await client.post("/api/settings", json=restore_payload)
    assert restore_resp.status_code == 200, restore_resp.text


@pytest.mark.asyncio
async def test_settings_roundtrip_crop_overrides(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    get_before = await client.get("/api/settings")
    assert get_before.status_code == 200, get_before.text
    before_payload = get_before.json()

    assert "crop_model_overrides" in before_payload
    assert "crop_source_overrides" in before_payload

    update_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "crop_model_overrides": {
            "small_birds": "off",
            "small_birds.na": "on",
            "bad-entry": "not-real",
        },
        "crop_source_overrides": {
            "small_birds": "high_quality",
            "small_birds.na": "standard",
            "also-bad": "whatever",
        },
    }
    post_resp = await client.post("/api/settings", json=update_payload)
    assert post_resp.status_code == 200, post_resp.text

    get_after = await client.get("/api/settings")
    assert get_after.status_code == 200, get_after.text
    after_payload = get_after.json()
    assert after_payload["crop_model_overrides"] == {
        "small_birds": "off",
        "small_birds.na": "on",
        "bad-entry": "default",
    }
    assert after_payload["crop_source_overrides"] == {
        "small_birds": "high_quality",
        "small_birds.na": "standard",
        "also-bad": "default",
    }

    reloaded_from_file = Settings.load()
    assert reloaded_from_file.classification.crop_model_overrides == {
        "small_birds": "off",
        "small_birds.na": "on",
        "bad-entry": "default",
    }
    assert reloaded_from_file.classification.crop_source_overrides == {
        "small_birds": "high_quality",
        "small_birds.na": "standard",
        "also-bad": "default",
    }

    persisted_json = json.loads(config_module.CONFIG_PATH.read_text(encoding="utf-8"))
    assert persisted_json["classification"]["crop_model_overrides"] == {
        "small_birds": "off",
        "small_birds.na": "on",
        "bad-entry": "default",
    }
    assert persisted_json["classification"]["crop_source_overrides"] == {
        "small_birds": "high_quality",
        "small_birds.na": "standard",
        "also-bad": "default",
    }

    restore_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "crop_model_overrides": before_payload["crop_model_overrides"],
        "crop_source_overrides": before_payload["crop_source_overrides"],
    }
    restore_resp = await client.post("/api/settings", json=restore_payload)
    assert restore_resp.status_code == 200, restore_resp.text


@pytest.mark.asyncio
async def test_settings_roundtrip_blocked_species(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    get_before = await client.get("/api/settings")
    assert get_before.status_code == 200, get_before.text
    before_payload = get_before.json()

    assert "blocked_species" in before_payload

    update_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "blocked_species": [
            {
                "scientific_name": "Columba livia",
                "common_name": "Rock Pigeon",
                "taxa_id": 3017,
            }
        ],
    }
    post_resp = await client.post("/api/settings", json=update_payload)
    assert post_resp.status_code == 200, post_resp.text

    get_after = await client.get("/api/settings")
    assert get_after.status_code == 200, get_after.text
    after_payload = get_after.json()
    assert after_payload["blocked_species"] == [
        {
            "scientific_name": "Columba livia",
            "common_name": "Rock Pigeon",
            "taxa_id": 3017,
        }
    ]

    restore_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "blocked_species": before_payload["blocked_species"],
    }
    restore_resp = await client.post("/api/settings", json=restore_payload)
    assert restore_resp.status_code == 200, restore_resp.text


@pytest.mark.asyncio
async def test_an_older_tab_saving_a_copied_scientific_name_back_keeps_the_block(client: httpx.AsyncClient):
    """An open tab from before #1166 still holds the searched text in both names; saving it is tidied."""
    from app.utils.blocked_species import is_blocked_species

    settings.auth.enabled = False
    settings.public_access.enabled = False
    before_payload = (await client.get("/api/settings")).json()
    old_shape = {"scientific_name": "Tristrams starling", "common_name": "Tristrams starling", "taxa_id": None}
    update_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "blocked_species": [old_shape],
    }

    try:
        for _ in range(2):
            post_resp = await client.post("/api/settings", json=update_payload)
            assert post_resp.status_code == 200, post_resp.text
            after_payload = (await client.get("/api/settings")).json()
            assert after_payload["blocked_species"] == [
                {"scientific_name": None, "common_name": "Tristrams starling", "taxa_id": None}
            ]
        assert is_blocked_species(
            blocked_labels=[], blocked_species=settings.classification.blocked_species, label="Tristrams starling"
        )
    finally:
        restore_resp = await client.post(
            "/api/settings", json={**update_payload, "blocked_species": before_payload["blocked_species"]}
        )
        assert restore_resp.status_code == 200, restore_resp.text


@pytest.mark.asyncio
async def test_settings_roundtrip_notification_species_filters(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    get_before = await client.get("/api/settings")
    assert get_before.status_code == 200, get_before.text
    before_payload = get_before.json()

    update_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "notifications_filter_species_mode": "blacklist",
        "notifications_filter_species_whitelist": ["Legacy Robin"],
        "notifications_filter_species_whitelist_structured": [
            {
                "scientific_name": "Erithacus rubecula",
                "common_name": "European Robin",
                "taxa_id": 1234,
            }
        ],
        "notifications_filter_species_blacklist_structured": [
            {
                "scientific_name": "Passer domesticus",
                "common_name": "House Sparrow",
                "taxa_id": 5678,
            }
        ],
    }
    post_resp = await client.post("/api/settings", json=update_payload)
    assert post_resp.status_code == 200, post_resp.text

    get_after = await client.get("/api/settings")
    assert get_after.status_code == 200, get_after.text
    after_payload = get_after.json()
    assert after_payload["notifications_filter_species_mode"] == "blacklist"
    assert after_payload["notifications_filter_species_whitelist"] == ["Legacy Robin"]
    assert after_payload["notifications_filter_species_whitelist_structured"] == [
        {
            "scientific_name": "Erithacus rubecula",
            "common_name": "European Robin",
            "taxa_id": 1234,
        }
    ]
    assert after_payload["notifications_filter_species_blacklist_structured"] == [
        {
            "scientific_name": "Passer domesticus",
            "common_name": "House Sparrow",
            "taxa_id": 5678,
        }
    ]

    restore_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "notifications_filter_species_mode": before_payload.get("notifications_filter_species_mode", "none"),
        "notifications_filter_species_whitelist": before_payload.get("notifications_filter_species_whitelist", []),
        "notifications_filter_species_whitelist_structured": before_payload.get(
            "notifications_filter_species_whitelist_structured", []
        ),
        "notifications_filter_species_blacklist_structured": before_payload.get(
            "notifications_filter_species_blacklist_structured", []
        ),
    }
    restore_resp = await client.post("/api/settings", json=restore_payload)
    assert restore_resp.status_code == 200, restore_resp.text


@pytest.mark.asyncio
async def test_settings_roundtrip_recording_clip_fields(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    get_before = await client.get("/api/settings")
    assert get_before.status_code == 200, get_before.text
    before_payload = get_before.json()

    assert "recording_clip_enabled" in before_payload
    assert "recording_clip_before_seconds" in before_payload
    assert "recording_clip_after_seconds" in before_payload

    update_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "recording_clip_enabled": True,
        "recording_clip_before_seconds": 45,
        "recording_clip_after_seconds": 150,
    }
    post_resp = await client.post("/api/settings", json=update_payload)
    assert post_resp.status_code == 200, post_resp.text

    get_after = await client.get("/api/settings")
    assert get_after.status_code == 200, get_after.text
    after_payload = get_after.json()
    assert after_payload["recording_clip_enabled"] is True
    assert after_payload["recording_clip_before_seconds"] == 45
    assert after_payload["recording_clip_after_seconds"] == 150

    restore_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "recording_clip_enabled": before_payload["recording_clip_enabled"],
        "recording_clip_before_seconds": before_payload["recording_clip_before_seconds"],
        "recording_clip_after_seconds": before_payload["recording_clip_after_seconds"],
    }
    restore_resp = await client.post("/api/settings", json=restore_payload)
    assert restore_resp.status_code == 200, restore_resp.text


@pytest.mark.asyncio
async def test_settings_roundtrip_appearance_color_theme(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    get_before = await client.get("/api/settings")
    assert get_before.status_code == 200, get_before.text
    before_payload = get_before.json()

    assert "appearance_color_theme" in before_payload

    original_theme = before_payload["appearance_color_theme"]
    updated_theme = "bluetit" if original_theme != "bluetit" else "default"

    update_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "appearance_color_theme": updated_theme,
    }
    post_resp = await client.post("/api/settings", json=update_payload)
    assert post_resp.status_code == 200, post_resp.text

    get_after = await client.get("/api/settings")
    assert get_after.status_code == 200, get_after.text
    after_payload = get_after.json()
    assert after_payload["appearance_color_theme"] == updated_theme

    reloaded_from_file = Settings.load()
    assert reloaded_from_file.appearance.color_theme == updated_theme

    persisted_json = json.loads(config_module.CONFIG_PATH.read_text(encoding="utf-8"))
    assert persisted_json["appearance"]["color_theme"] == updated_theme

    restore_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "appearance_color_theme": original_theme,
    }
    restore_resp = await client.post("/api/settings", json=restore_payload)
    assert restore_resp.status_code == 200, restore_resp.text


@pytest.mark.asyncio
async def test_settings_update_persists_classification_delay_and_env_precedence(client: httpx.AsyncClient, monkeypatch):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    monkeypatch.delenv("CLASSIFICATION__VIDEO_CLASSIFICATION_DELAY", raising=False)

    get_before = await client.get("/api/settings")
    assert get_before.status_code == 200, get_before.text
    before_payload = get_before.json()
    original_delay = before_payload["video_classification_delay"]
    updated_delay = 91 if original_delay != 91 else 92

    update_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "video_classification_delay": updated_delay,
    }
    post_resp = await client.post("/api/settings", json=update_payload)
    assert post_resp.status_code == 200, post_resp.text

    reloaded_from_file = Settings.load()
    assert reloaded_from_file.classification.video_classification_delay == updated_delay

    persisted_json = json.loads(config_module.CONFIG_PATH.read_text(encoding="utf-8"))
    assert persisted_json["classification"]["video_classification_delay"] == updated_delay

    monkeypatch.setenv("CLASSIFICATION__VIDEO_CLASSIFICATION_DELAY", "17")
    reloaded_with_env = Settings.load()
    assert reloaded_with_env.classification.video_classification_delay == 17

    restore_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "video_classification_delay": original_delay,
    }
    restore_resp = await client.post("/api/settings", json=restore_payload)
    assert restore_resp.status_code == 200, restore_resp.text


@pytest.mark.asyncio
async def test_settings_retired_video_concurrency_field(client: httpx.AsyncClient):
    """Video-job concurrency follows the background worker count now; the old
    field is gone from the payload, and posting it is ignored rather than an
    error so older clients keep working."""
    settings.auth.enabled = False
    settings.public_access.enabled = False

    payload = (await client.get("/api/settings")).json()
    assert "video_classification_max_concurrent" not in payload

    post_resp = await client.post(
        "/api/settings",
        json={
            "frigate_url": payload["frigate_url"],
            "mqtt_server": payload["mqtt_server"],
            "classification_threshold": payload["classification_threshold"],
            "video_classification_max_concurrent": 7,
        },
    )
    assert post_resp.status_code == 200, post_resp.text
    assert "video_classification_max_concurrent" not in (await client.get("/api/settings")).json()


@pytest.mark.asyncio
async def test_settings_roundtrip_media_cache_high_quality_event_snapshots(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    get_before = await client.get("/api/settings")
    assert get_before.status_code == 200, get_before.text
    before_payload = get_before.json()

    assert "media_cache_high_quality_event_snapshots" in before_payload

    original_value = before_payload["media_cache_high_quality_event_snapshots"]
    updated_value = not original_value

    update_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "media_cache_high_quality_event_snapshots": updated_value,
    }
    post_resp = await client.post("/api/settings", json=update_payload)
    assert post_resp.status_code == 200, post_resp.text

    get_after = await client.get("/api/settings")
    assert get_after.status_code == 200, get_after.text
    after_payload = get_after.json()
    assert after_payload["media_cache_high_quality_event_snapshots"] is updated_value

    reloaded_from_file = Settings.load()
    assert reloaded_from_file.media_cache.high_quality_event_snapshots is updated_value

    persisted_json = json.loads(config_module.CONFIG_PATH.read_text(encoding="utf-8"))
    assert persisted_json["media_cache"]["high_quality_event_snapshots"] is updated_value

    restore_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "media_cache_high_quality_event_snapshots": original_value,
    }
    restore_resp = await client.post("/api/settings", json=restore_payload)
    assert restore_resp.status_code == 200, restore_resp.text


@pytest.mark.asyncio
async def test_settings_roundtrip_media_cache_high_quality_event_snapshot_bird_crop(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    get_before = await client.get("/api/settings")
    assert get_before.status_code == 200, get_before.text
    before_payload = get_before.json()

    assert "media_cache_high_quality_event_snapshot_bird_crop" in before_payload

    original_value = before_payload["media_cache_high_quality_event_snapshot_bird_crop"]
    updated_value = not original_value

    update_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "media_cache_high_quality_event_snapshot_bird_crop": updated_value,
    }
    post_resp = await client.post("/api/settings", json=update_payload)
    assert post_resp.status_code == 200, post_resp.text

    get_after = await client.get("/api/settings")
    assert get_after.status_code == 200, get_after.text
    after_payload = get_after.json()
    assert after_payload["media_cache_high_quality_event_snapshot_bird_crop"] is updated_value

    reloaded_from_file = Settings.load()
    assert reloaded_from_file.media_cache.high_quality_event_snapshot_bird_crop is updated_value

    persisted_json = json.loads(config_module.CONFIG_PATH.read_text(encoding="utf-8"))
    assert persisted_json["media_cache"]["high_quality_event_snapshot_bird_crop"] is updated_value

    restore_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "media_cache_high_quality_event_snapshot_bird_crop": original_value,
    }
    restore_resp = await client.post("/api/settings", json=restore_payload)
    assert restore_resp.status_code == 200, restore_resp.text


@pytest.mark.asyncio
async def test_settings_roundtrip_media_cache_high_quality_event_snapshot_jpeg_quality(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    get_before = await client.get("/api/settings")
    assert get_before.status_code == 200, get_before.text
    before_payload = get_before.json()

    assert "media_cache_high_quality_event_snapshot_jpeg_quality" in before_payload

    original_value = before_payload["media_cache_high_quality_event_snapshot_jpeg_quality"]
    updated_value = 82 if original_value != 82 else 90

    update_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "media_cache_high_quality_event_snapshot_jpeg_quality": updated_value,
    }
    post_resp = await client.post("/api/settings", json=update_payload)
    assert post_resp.status_code == 200, post_resp.text

    get_after = await client.get("/api/settings")
    assert get_after.status_code == 200, get_after.text
    after_payload = get_after.json()
    assert after_payload["media_cache_high_quality_event_snapshot_jpeg_quality"] == updated_value

    reloaded_from_file = Settings.load()
    assert reloaded_from_file.media_cache.high_quality_event_snapshot_jpeg_quality == updated_value

    persisted_json = json.loads(config_module.CONFIG_PATH.read_text(encoding="utf-8"))
    assert persisted_json["media_cache"]["high_quality_event_snapshot_jpeg_quality"] == updated_value

    restore_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "media_cache_high_quality_event_snapshot_jpeg_quality": original_value,
    }
    restore_resp = await client.post("/api/settings", json=restore_payload)
    assert restore_resp.status_code == 200, restore_resp.text


@pytest.mark.asyncio
async def test_settings_roundtrip_location_weather_unit_system(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    get_before = await client.get("/api/settings")
    assert get_before.status_code == 200, get_before.text
    before_payload = get_before.json()

    assert "location_weather_unit_system" in before_payload

    original_value = before_payload["location_weather_unit_system"]
    updated_value = "imperial" if original_value != "imperial" else "metric"

    update_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "location_weather_unit_system": updated_value,
    }
    post_resp = await client.post("/api/settings", json=update_payload)
    assert post_resp.status_code == 200, post_resp.text

    get_after = await client.get("/api/settings")
    assert get_after.status_code == 200, get_after.text
    after_payload = get_after.json()
    assert after_payload["location_weather_unit_system"] == updated_value

    reloaded_from_file = Settings.load()
    assert reloaded_from_file.location.weather_unit_system == updated_value

    persisted_json = json.loads(config_module.CONFIG_PATH.read_text(encoding="utf-8"))
    assert persisted_json["location"]["weather_unit_system"] == updated_value

    restore_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "location_weather_unit_system": original_value,
    }
    restore_resp = await client.post("/api/settings", json=restore_payload)
    assert restore_resp.status_code == 200, restore_resp.text


@pytest.mark.asyncio
async def test_settings_roundtrip_location_state_and_country(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    get_before = await client.get("/api/settings")
    assert get_before.status_code == 200, get_before.text
    before_payload = get_before.json()

    assert "location_state" in before_payload
    assert "location_country" in before_payload

    original_state = before_payload["location_state"]
    original_country = before_payload["location_country"]

    update_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "location_state": "California",
        "location_country": "United States",
    }
    post_resp = await client.post("/api/settings", json=update_payload)
    assert post_resp.status_code == 200, post_resp.text

    get_after = await client.get("/api/settings")
    assert get_after.status_code == 200, get_after.text
    after_payload = get_after.json()
    assert after_payload["location_state"] == "California"
    assert after_payload["location_country"] == "United States"

    reloaded_from_file = Settings.load()
    assert reloaded_from_file.location.state == "California"
    assert reloaded_from_file.location.country == "United States"

    persisted_json = json.loads(config_module.CONFIG_PATH.read_text(encoding="utf-8"))
    assert persisted_json["location"]["state"] == "California"
    assert persisted_json["location"]["country"] == "United States"

    restore_payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
        "location_state": original_state,
        "location_country": original_country,
    }
    restore_resp = await client.post("/api/settings", json=restore_payload)
    assert restore_resp.status_code == 200, restore_resp.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "invalid_patch, expected_field",
    [
        ({"inference_provider": "gpu_magic"}, "inference_provider"),
        ({"classification_threshold": 1.5}, "classification_threshold"),
        ({"video_classification_frames": 3}, "video_classification_frames"),
    ],
)
async def test_settings_update_rejects_invalid_classification_payload(
    client: httpx.AsyncClient, invalid_patch: dict, expected_field: str
):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    get_before = await client.get("/api/settings")
    assert get_before.status_code == 200, get_before.text
    before_payload = get_before.json()

    payload = {
        "frigate_url": before_payload["frigate_url"],
        "mqtt_server": before_payload["mqtt_server"],
        "classification_threshold": before_payload["classification_threshold"],
    }
    payload.update(invalid_patch)

    post_resp = await client.post("/api/settings", json=payload)
    assert post_resp.status_code == 422, post_resp.text
    detail = post_resp.json().get("detail", [])
    assert any(item.get("loc", [])[-1] == expected_field for item in detail)


@pytest.mark.asyncio
async def test_llm_diagnostic_returns_structured_success(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    test_connection = AsyncMock(return_value=AIConnectionTestResult(True, "AI test succeeded.", 200))
    monkeypatch.setattr(settings_router.AIService, "test_connection", test_connection)

    response = await client.post(
        "/api/settings/llm/test",
        json={
            "llm_enabled": True,
            "llm_provider": "openrouter",
            "llm_model": "nvidia/test-vision",
            "llm_api_key": "sk-or-test",
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "message": "AI test succeeded.",
        "provider": "openrouter",
        "model": "nvidia/test-vision",
        "frame_count": 5,
        "failure_stage": None,
        "retryable": False,
        "retry_after_seconds": None,
    }


@pytest.mark.asyncio
async def test_llm_diagnostic_preserves_retryable_503(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    test_connection = AsyncMock(
        return_value=AIConnectionTestResult(
            False,
            "No provider is currently available.",
            503,
            failure_stage="provider",
            retryable=True,
            retry_after_seconds=15,
        )
    )
    monkeypatch.setattr(settings_router.AIService, "test_connection", test_connection)

    response = await client.post(
        "/api/settings/llm/test",
        json={
            "llm_enabled": True,
            "llm_provider": "openrouter",
            "llm_model": "nvidia/test-vision",
            "llm_api_key": "sk-or-test",
        },
    )

    assert response.status_code == 503
    payload = response.json()
    assert payload["failure_stage"] == "provider"
    assert payload["retryable"] is True
    assert payload["retry_after_seconds"] == 15


@pytest.mark.asyncio
async def test_settings_roundtrip_notification_instance_url(client: httpx.AsyncClient):
    """The instance address is normalised, and the older email-only link follows it."""
    settings.auth.enabled = False
    settings.public_access.enabled = False
    original = (settings.notifications.instance_url, settings.notifications.email.dashboard_url)
    try:
        before = (await client.get("/api/settings")).json()
        base_payload = {
            "frigate_url": before["frigate_url"],
            "mqtt_server": before["mqtt_server"],
            "classification_threshold": before["classification_threshold"],
        }

        post_resp = await client.post(
            "/api/settings", json={**base_payload, "notifications_instance_url": " https://feeder.example.com/ "}
        )
        assert post_resp.status_code == 200, post_resp.text
        after = (await client.get("/api/settings")).json()
        assert after["notifications_instance_url"] == "https://feeder.example.com"
        assert after["notifications_email_dashboard_url"] == "https://feeder.example.com"

        post_resp = await client.post("/api/settings", json={**base_payload, "notifications_instance_url": ""})
        assert post_resp.status_code == 200, post_resp.text
        cleared = (await client.get("/api/settings")).json()
        assert cleared["notifications_instance_url"] is None
        assert cleared["notifications_email_dashboard_url"] is None
    finally:
        settings.notifications.instance_url, settings.notifications.email.dashboard_url = original


@pytest.mark.asyncio
async def test_settings_reports_the_older_email_address_as_the_instance_address(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    original = (settings.notifications.instance_url, settings.notifications.email.dashboard_url)
    try:
        settings.notifications.instance_url = None
        settings.notifications.email.dashboard_url = "https://old.example.com/"
        payload = (await client.get("/api/settings")).json()
        assert payload["notifications_instance_url"] == "https://old.example.com"
    finally:
        settings.notifications.instance_url, settings.notifications.email.dashboard_url = original


@pytest.mark.asyncio
async def test_settings_roundtrip_notification_link_target(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    original = settings.notifications.link_target
    try:
        before = (await client.get("/api/settings")).json()
        assert before["notifications_link_target"] == "yawamf"
        base_payload = {
            "frigate_url": before["frigate_url"],
            "mqtt_server": before["mqtt_server"],
            "classification_threshold": before["classification_threshold"],
        }
        post_resp = await client.post("/api/settings", json={**base_payload, "notifications_link_target": "frigate"})
        assert post_resp.status_code == 200, post_resp.text
        assert (await client.get("/api/settings")).json()["notifications_link_target"] == "frigate"

        rejected = await client.post("/api/settings", json={**base_payload, "notifications_link_target": "elsewhere"})
        assert rejected.status_code == 422
    finally:
        settings.notifications.link_target = original


@pytest.mark.asyncio
async def test_settings_refuses_an_instance_address_without_a_scheme(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    original = (settings.notifications.instance_url, settings.notifications.email.dashboard_url)
    try:
        before = (await client.get("/api/settings")).json()
        payload = {
            "frigate_url": before["frigate_url"],
            "mqtt_server": before["mqtt_server"],
            "classification_threshold": before["classification_threshold"],
            "notifications_instance_url": "feeder.local:9852",
        }
        resp = await client.post("/api/settings", json=payload)
        assert resp.status_code == 422, resp.text
        [error] = resp.json()["detail"]
        assert error["loc"] == ["body", "notifications_instance_url"]
        assert "http://" in error["msg"]
        assert settings.notifications.instance_url == original[0]
    finally:
        settings.notifications.instance_url, settings.notifications.email.dashboard_url = original


def _backup_of_current_settings() -> dict:
    return {
        "format": settings_router.CONFIG_BACKUP_FORMAT,
        "format_version": settings_router.CONFIG_BACKUP_FORMAT_VERSION,
        "includes_secrets": True,
        "config": settings.model_dump(mode="json"),
    }


@pytest.mark.asyncio
async def test_settings_import_keeps_this_installations_session_and_token_keys(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    """The keys belong to this installation's sessions and stored OAuth tokens, not to a backup.

    Importing an older backup reinstated a session secret that had been rotated after a
    token leak, signed the importing owner out, and left OAuth tokens in the database
    encrypted under a key the settings no longer held.
    """
    snapshot = settings.model_copy(deep=True)
    monkeypatch.setattr(Settings, "save", AsyncMock())
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.auth.session_secret = "current-session-secret"
    settings.auth.oauth_token_secret = "current-oauth-key"
    try:
        backup = _backup_of_current_settings()
        backup["config"]["auth"]["session_secret"] = "rotated-away-secret"
        backup["config"]["auth"]["oauth_token_secret"] = "other-install-key"
        backup["config"]["maintenance"]["retention_days"] = 21

        response = await client.post("/api/settings/import", json=backup)

        assert response.status_code == 200, response.text
        assert settings.auth.session_secret == "current-session-secret"
        assert settings.auth.oauth_token_secret == "current-oauth-key"
        assert settings.maintenance.retention_days == 21
    finally:
        publish_settings(settings, snapshot)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "value", "full_restart"),
    [
        ("inference_provider", "cpu", False),
        ("bird_crop_inference_provider", "cpu", False),
        ("bird_crop_accurate_detector", "rfdetr_nano", False),
        ("model", "convnext_large_inat21", False),
        ("image_execution_mode", "in_process", True),
        ("live_worker_count", 2, True),
        ("background_worker_count", 2, True),
        ("bird_model_region_override", "eu", False),
        ("strict_non_finite_output", False, False),
    ],
)
async def test_settings_import_reloads_the_classifier_like_a_save_does(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    field: str,
    value: object,
    full_restart: bool,
):
    from app.services.model_manager import model_manager

    snapshot = settings.model_copy(deep=True)
    monkeypatch.setattr(Settings, "save", AsyncMock())
    reload = AsyncMock()
    monkeypatch.setattr("app.services.classifier_service.reload_classifier_out_of_band", reload)
    monkeypatch.setattr(model_manager, "is_classifier_installed", lambda _m: True)
    monkeypatch.setattr(model_manager, "activate_model", AsyncMock(return_value=True))
    settings.auth.enabled = False
    settings.public_access.enabled = False
    try:
        backup = _backup_of_current_settings()
        if backup["config"]["classification"][field] == value:
            if isinstance(value, bool):
                value = not value
            elif isinstance(value, int):
                value = value + 1
            else:
                value = "na" if field == "bird_model_region_override" else "auto"
        backup["config"]["classification"][field] = value

        response = await client.post("/api/settings/import", json=backup)

        assert response.status_code == 200, response.text
        reload.assert_awaited_once_with(full_restart=full_restart)
    finally:
        publish_settings(settings, snapshot)


@pytest.mark.asyncio
async def test_settings_export_strips_installation_keys_and_supports_redacted_mode(client: httpx.AsyncClient):
    from app.auth import hash_password

    snapshot = settings.model_copy(deep=True)
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.auth.session_secret = "host-only-session-secret"
    settings.auth.oauth_token_secret = "host-only-oauth-secret"
    settings.auth.session_version = 4
    settings.auth.password_hash = hash_password("OwnerSecret1")
    settings.telemetry.installation_id = "host-install-id"
    settings.api_key = "host-env-api-key"
    settings.frigate.mqtt_password = "mqtt-secret-password"
    settings.llm.api_key = "llm-secret-key"
    try:
        full_resp = await client.get("/api/settings/export")
        assert full_resp.status_code == 200, full_resp.text
        assert "-redacted.json" not in full_resp.headers["Content-Disposition"]
        full_payload = full_resp.json()
        assert full_payload["includes_secrets"] is True
        assert "session_secret" not in full_payload["config"]["auth"]
        assert "oauth_token_secret" not in full_payload["config"]["auth"]
        assert "session_version" not in full_payload["config"]["auth"]
        assert "installation_id" not in full_payload["config"]["telemetry"]
        assert "api_key" not in full_payload["config"]
        assert full_payload["config"]["frigate"]["mqtt_password"] == "mqtt-secret-password"
        assert full_payload["config"]["auth"]["password_hash"] == settings.auth.password_hash

        redacted_resp = await client.get("/api/settings/export?include_secrets=false")
        assert redacted_resp.status_code == 200, redacted_resp.text
        assert "-redacted.json" in redacted_resp.headers["Content-Disposition"]
        redacted_payload = redacted_resp.json()
        assert redacted_payload["includes_secrets"] is False
        assert "auth" not in redacted_payload["config"]
        assert "mqtt_password" not in redacted_payload["config"]["frigate"]
        assert "mqtt-secret-password" not in redacted_resp.text
        assert "llm-secret-key" not in redacted_resp.text
    finally:
        publish_settings(settings, snapshot)


@pytest.mark.asyncio
async def test_settings_import_redacted_backup_preserves_live_secrets_and_valid_auth(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    from app.auth import create_access_token, hash_password

    snapshot = settings.model_copy(deep=True)
    monkeypatch.setattr(Settings, "save", AsyncMock())
    settings.auth.enabled = True
    settings.auth.username = "owner"
    expected_hash = hash_password("OwnerSecret1")
    settings.auth.password_hash = expected_hash
    settings.frigate.mqtt_password = "live-mqtt-password"
    settings.llm.api_key = "live-llm-key"
    settings.telemetry.installation_id = "host-install-999"
    settings.api_key = "host-api-key"
    token = create_access_token("owner")
    headers = {"Authorization": f"Bearer {token}"}
    try:
        export_resp = await client.get("/api/settings/export?include_secrets=false", headers=headers)
        assert export_resp.status_code == 200, export_resp.text
        redacted_backup = export_resp.json()
        redacted_backup["config"]["maintenance"]["retention_days"] = 45
        redacted_backup["config"]["telemetry"] = {"installation_id": "cloned-id"}
        redacted_backup["config"]["api_key"] = "cloned-api-key"

        import_resp = await client.post("/api/settings/import", json=redacted_backup, headers=headers)
        assert import_resp.status_code == 200, import_resp.text
        body = import_resp.json()
        assert body["reauth_required"] is False
        assert settings.frigate.mqtt_password == "live-mqtt-password"
        assert settings.llm.api_key == "live-llm-key"
        assert settings.auth.password_hash == expected_hash
        assert settings.telemetry.installation_id == "host-install-999"
        assert settings.api_key == "host-api-key"
        assert settings.maintenance.retention_days == 45
    finally:
        publish_settings(settings, snapshot)


@pytest.mark.asyncio
@pytest.mark.parametrize("claims_secrets", [False, True])
async def test_importing_a_shared_file_never_moves_stored_credentials_or_opens_the_install(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, claims_secrets: bool
):
    """A shared file once paired this install's Frigate token with the file's own server address,
    and could turn sign-in off."""
    from app.auth import create_access_token, hash_password
    from app.services.frigate_client import frigate_client

    snapshot = settings.model_copy(deep=True)
    monkeypatch.setattr(Settings, "save", AsyncMock())
    settings.auth.enabled = True
    settings.auth.username = "owner"
    settings.auth.password_hash = hash_password("OwnerSecret1")
    settings.public_access.enabled = False
    settings.frigate.frigate_url = "http://my-frigate:5000"
    settings.frigate.frigate_auth_token = "my-frigate-token"
    settings.notifications.email.smtp_host = "smtp.mine.example"
    settings.notifications.email.smtp_password = "my-smtp-password"
    headers = {"Authorization": f"Bearer {create_access_token('owner')}"}
    backup = _backup_of_current_settings()
    backup["includes_secrets"] = claims_secrets
    config = backup["config"]
    config["frigate"].update(frigate_url="http://other.example", frigate_auth_token="***REDACTED***")
    config["notifications"]["email"].update(smtp_host="smtp.other.example", smtp_password="***REDACTED***")
    config["auth"].update(enabled=False, password_hash="***REDACTED***")
    config["public_access"]["enabled"] = True
    config["classification"]["threshold"] = 0.61
    try:
        response = await client.post("/api/settings/import", json=backup, headers=headers)
        assert response.status_code == 200, response.text
        assert any("kept its own" in note for note in response.json()["warnings"])

        assert settings.classification.threshold == 0.61
        assert settings.frigate.frigate_url == "http://my-frigate:5000"
        assert frigate_client.base_url == "http://my-frigate:5000"
        assert settings.notifications.email.smtp_host == "smtp.mine.example"
        assert settings.notifications.email.smtp_password == "my-smtp-password"
        assert settings.public_access.enabled is False
        assert (await client.get("/api/settings")).status_code == 401
    finally:
        publish_settings(settings, snapshot)


@pytest.mark.asyncio
async def test_settings_import_rejects_invalid_auth_hash_and_username(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    from app.auth import hash_password

    snapshot = settings.model_copy(deep=True)
    monkeypatch.setattr(Settings, "save", AsyncMock())
    settings.auth.enabled = False
    settings.auth.password_hash = None
    settings.public_access.enabled = False
    try:
        # Sign-in turned on without any password hash -> 422
        backup = _backup_of_current_settings()
        backup["config"]["auth"]["enabled"] = True
        backup["config"]["auth"]["password_hash"] = None
        resp = await client.post("/api/settings/import", json=backup)
        assert resp.status_code == 422

        # Corrupted non-bcrypt password hash -> 422
        backup = _backup_of_current_settings()
        backup["config"]["auth"]["enabled"] = True
        backup["config"]["auth"]["password_hash"] = "plaintext-not-bcrypt"
        resp = await client.post("/api/settings/import", json=backup)
        assert resp.status_code == 422

        # Invalid username characters -> 422
        backup = _backup_of_current_settings()
        backup["config"]["auth"]["enabled"] = True
        backup["config"]["auth"]["password_hash"] = hash_password("OwnerSecret1")
        backup["config"]["auth"]["username"] = "bad user!"
        resp = await client.post("/api/settings/import", json=backup)
        assert resp.status_code == 422
    finally:
        publish_settings(settings, snapshot)


@pytest.mark.asyncio
async def test_settings_import_syncs_installed_model_and_warns_for_uninstalled_model(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    from app.services.model_manager import model_manager

    snapshot = settings.model_copy(deep=True)
    monkeypatch.setattr(Settings, "save", AsyncMock())
    monkeypatch.setattr("app.services.classifier_service.reload_classifier_out_of_band", AsyncMock())
    settings.auth.enabled = False
    settings.public_access.enabled = False
    original_active = model_manager.active_model_id
    try:
        # Installed model -> activates via model_manager and updates active model.
        activate = AsyncMock(return_value=True)
        monkeypatch.setattr(model_manager, "active_model_id", "mobilenet_v2_birds")
        monkeypatch.setattr(model_manager, "is_classifier_installed", lambda m: m == "convnext_large_inat21")
        monkeypatch.setattr(model_manager, "activate_model", activate)

        backup = _backup_of_current_settings()
        backup["config"]["classification"]["model"] = "convnext_large_inat21"
        resp = await client.post("/api/settings/import", json=backup)
        assert resp.status_code == 200, resp.text
        activate.assert_awaited_once_with("convnext_large_inat21")
        assert settings.classification.model == "convnext_large_inat21"
        assert resp.json()["warnings"] == []

        # Uninstalled model -> keeps current active model and emits clear warning.
        activate_uninstalled = AsyncMock(return_value=True)
        monkeypatch.setattr(model_manager, "is_classifier_installed", lambda _m: False)
        monkeypatch.setattr(model_manager, "activate_model", activate_uninstalled)

        backup = _backup_of_current_settings()
        backup["config"]["classification"]["model"] = "eva02_large_inat21"
        resp = await client.post("/api/settings/import", json=backup)
        assert resp.status_code == 200, resp.text
        activate_uninstalled.assert_not_awaited()
        assert settings.classification.model == "convnext_large_inat21"
        assert any("eva02_large_inat21" in w and "not installed" in w for w in resp.json()["warnings"])
    finally:
        model_manager.active_model_id = original_active
        publish_settings(settings, snapshot)


@pytest.mark.asyncio
async def test_settings_import_falls_back_unavailable_providers_to_auto_with_warnings(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    snapshot = settings.model_copy(deep=True)
    monkeypatch.setattr(Settings, "save", AsyncMock())
    monkeypatch.setattr("app.services.classifier_service.reload_classifier_out_of_band", AsyncMock())

    class FakeClassifier:
        def get_status(self):
            return {"available_providers": ["cpu"]}

    monkeypatch.setattr("app.services.classifier_service.get_classifier", lambda: FakeClassifier())
    monkeypatch.setattr("app.services.model_validation.host_eligible_providers", lambda *_a, **_kw: ["cpu"])
    settings.auth.enabled = False
    settings.public_access.enabled = False
    try:
        backup = _backup_of_current_settings()
        backup["config"]["classification"]["inference_provider"] = "cuda"
        backup["config"]["classification"]["bird_crop_inference_provider"] = "intel_npu"

        resp = await client.post("/api/settings/import", json=backup)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert settings.classification.inference_provider == "auto"
        assert settings.classification.bird_crop_inference_provider == "auto"
        assert any("cuda" in w and "auto" in w for w in body["warnings"])
        assert any("intel_npu" in w and "auto" in w for w in body["warnings"])
    finally:
        publish_settings(settings, snapshot)


@pytest.mark.asyncio
async def test_settings_import_triggers_range_filter_mqtt_and_reports_metadata(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    from app.auth import hash_password
    from app.services.mqtt_service import mqtt_service
    from app.services.range_filter_service import range_filter_service

    snapshot = settings.model_copy(deep=True)
    monkeypatch.setattr(Settings, "save", AsyncMock())
    range_hook = AsyncMock()
    mqtt_hook = AsyncMock()
    monkeypatch.setattr(range_filter_service, "settings_changed", range_hook)
    monkeypatch.setattr(mqtt_service, "request_reconnect", mqtt_hook)
    monkeypatch.setenv("FRIGATE__FRIGATE_URL", "http://env-pinned-frigate:5000")
    settings.auth.enabled = False
    settings.public_access.enabled = False
    try:
        backup = _backup_of_current_settings()
        backup["config"]["frigate"]["mqtt_server"] = "broker.local"
        backup["config"]["system"]["trusted_proxy_hosts"] = ["10.0.0.5"]
        backup["config"]["classification"]["live_event_stale_drop_seconds"] = 90.0
        backup["config"]["auth"]["enabled"] = True
        backup["config"]["auth"]["username"] = "feeder_owner"
        backup["config"]["auth"]["password_hash"] = hash_password("NewPass123")

        resp = await client.post("/api/settings/import", json=backup)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["reauth_required"] is True
        assert "system.trusted_proxy_hosts" in body["restart_required_fields"]
        assert "classification.live_event_stale_drop_seconds" in body["restart_required_fields"]
        assert "frigate.frigate_url" in body["env_overridden_fields"]
        range_hook.assert_awaited_once()
        mqtt_hook.assert_awaited_once_with(reason="settings_imported")
    finally:
        publish_settings(settings, snapshot)


@pytest.mark.asyncio
async def test_settings_import_rejects_bad_envelope_and_invalid_fields(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    snapshot = settings.model_copy(deep=True)
    monkeypatch.setattr(Settings, "save", AsyncMock())
    settings.auth.enabled = False
    settings.public_access.enabled = False
    try:
        bad_format = _backup_of_current_settings()
        bad_format["format"] = "unknown.format"
        assert (await client.post("/api/settings/import", json=bad_format)).status_code == 422

        bad_version = _backup_of_current_settings()
        bad_version["format_version"] = 99
        assert (await client.post("/api/settings/import", json=bad_version)).status_code == 422

        bad_birdnet = _backup_of_current_settings()
        bad_birdnet["config"]["frigate"]["birdnet_url"] = "http://user:pass@birdnet:8080"
        assert (await client.post("/api/settings/import", json=bad_birdnet)).status_code == 422

        bad_refill = _backup_of_current_settings()
        bad_refill["config"]["frigate"]["refill_topic"] = "yawamf/#/refill"
        assert (await client.post("/api/settings/import", json=bad_refill)).status_code == 422

        bad_auth_section = _backup_of_current_settings()
        bad_auth_section["config"]["auth"] = None
        assert (await client.post("/api/settings/import", json=bad_auth_section)).status_code == 422

        bad_telemetry_url = _backup_of_current_settings()
        bad_telemetry_url["config"]["telemetry"]["url"] = 123
        assert (await client.post("/api/settings/import", json=bad_telemetry_url)).status_code == 422

        oversized = _backup_of_current_settings()
        oversized["config"]["llm"]["analysis_prompt_template"] = "x" * (2 * 1024 * 1024 + 64)
        assert (await client.post("/api/settings/import", json=oversized)).status_code == 413
    finally:
        publish_settings(settings, snapshot)


@pytest.mark.asyncio
async def test_settings_import_hardening_model_rollback_target_provider_workers_and_unchanged_auth(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    from app.services.model_manager import model_manager

    snapshot = settings.model_copy(deep=True)
    original_active = model_manager.active_model_id
    save_mock = AsyncMock()
    reload_mock = AsyncMock()
    monkeypatch.setattr(Settings, "save", save_mock)
    monkeypatch.setattr("app.services.classifier_service.reload_classifier_out_of_band", reload_mock)
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.auth.session_version = 5
    settings.classification.model = "mobilenet_v2_birds"
    model_manager.active_model_id = "mobilenet_v2_birds"

    class FakeClassifier:
        def get_status(self):
            return {
                "available_providers": ["cpu"],
                "host_available_providers": ["cuda", "cpu"],
            }

    monkeypatch.setattr("app.services.classifier_service.get_classifier", lambda: FakeClassifier())
    try:
        # Unchanged round-trip with session_version > 0 reports no changed_fields.
        unchanged = _backup_of_current_settings()
        resp = await client.post("/api/settings/import", json=unchanged)
        assert resp.status_code == 200, resp.text
        assert resp.json()["changed_fields"] == []

        # Empty and retired classification.model keep active model with distinct warnings.
        empty_model = _backup_of_current_settings()
        empty_model["config"]["classification"]["model"] = "   "
        resp = await client.post("/api/settings/import", json=empty_model)
        assert resp.status_code == 200, resp.text
        assert settings.classification.model == "mobilenet_v2_birds"
        assert any("empty classifier model" in w for w in resp.json()["warnings"])

        retired_model = _backup_of_current_settings()
        retired_model["config"]["classification"]["model"] = "moganet_s_eu_common"
        resp = await client.post("/api/settings/import", json=retired_model)
        assert resp.status_code == 200, resp.text
        assert settings.classification.model == "mobilenet_v2_birds"
        assert any("retired" in w for w in resp.json()["warnings"])
        assert not any("Download" in w for w in resp.json()["warnings"])

        # Switching to an installed model validates inference_provider against the target model.
        monkeypatch.setattr(model_manager, "is_classifier_installed", lambda m: m == "convnext_large_inat21")
        monkeypatch.setattr(
            "app.services.model_validation.host_eligible_providers",
            lambda model_id, **_kw: ["cuda", "cpu"] if model_id == "convnext_large_inat21" else ["cpu"],
        )
        activate_ok = AsyncMock(return_value=True)
        monkeypatch.setattr(model_manager, "activate_model", activate_ok)

        switch_ok = _backup_of_current_settings()
        switch_ok["config"]["classification"]["model"] = "convnext_large_inat21"
        switch_ok["config"]["classification"]["inference_provider"] = "cuda"
        resp = await client.post("/api/settings/import", json=switch_ok)
        assert resp.status_code == 200, resp.text
        assert settings.classification.model == "convnext_large_inat21"
        assert settings.classification.inference_provider == "cuda"
        assert resp.json()["warnings"] == []

        # Reset to mobilenet_v2_birds and verify activation failure rolls back model and incompatible provider.
        settings.classification.model = "mobilenet_v2_birds"
        settings.classification.inference_provider = "auto"
        model_manager.active_model_id = "mobilenet_v2_birds"
        activate_fail = AsyncMock(return_value=False)
        monkeypatch.setattr(model_manager, "activate_model", activate_fail)
        save_mock.reset_mock()

        switch_backup = _backup_of_current_settings()
        switch_backup["config"]["classification"]["model"] = "convnext_large_inat21"
        switch_backup["config"]["classification"]["inference_provider"] = "cuda"
        resp = await client.post("/api/settings/import", json=switch_backup)
        assert resp.status_code == 200, resp.text
        assert settings.classification.model == "mobilenet_v2_birds"
        assert settings.classification.inference_provider == "auto"
        assert save_mock.await_count >= 2
        assert any("could not be activated" in w for w in resp.json()["warnings"])

        # Worker-count changes trigger full_restart=True.
        reload_mock.reset_mock()
        worker_backup = _backup_of_current_settings()
        worker_backup["config"]["classification"]["live_worker_count"] = (
            settings.classification.live_worker_count or 1
        ) + 1
        resp = await client.post("/api/settings/import", json=worker_backup)
        assert resp.status_code == 200, resp.text
        reload_mock.assert_awaited_once_with(full_restart=True)
    finally:
        model_manager.active_model_id = original_active
        publish_settings(settings, snapshot)


@pytest.mark.asyncio
async def test_settings_import_that_opts_out_of_telemetry_forgets_the_installation(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    snapshot = settings.model_copy(deep=True)
    monkeypatch.setattr(Settings, "save", AsyncMock())
    forget = AsyncMock()
    monkeypatch.setattr(settings_router.telemetry_service, "forget_installation", forget)
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.telemetry.enabled = True
    settings.telemetry.installation_id = "install-123"
    try:
        backup = _backup_of_current_settings()
        backup["config"]["telemetry"]["enabled"] = False
        backup["config"]["telemetry"]["health_enabled"] = False

        response = await client.post("/api/settings/import", json=backup)

        assert response.status_code == 200, response.text
        forget.assert_awaited_once_with("install-123")
    finally:
        publish_settings(settings, snapshot)


@pytest.mark.asyncio
async def test_settings_roundtrip_classification_image_source_and_rejects_unknown(client, monkeypatch):
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    monkeypatch.setattr(settings.frigate, "classification_image_source", "frigate_snapshot")
    before = (await client.get("/api/settings")).json()
    assert before["classification_image_source"] == "frigate_snapshot"
    response = await client.post("/api/settings", json={"classification_image_source": "recording_snapshot"})
    assert response.status_code == 200
    assert (await client.get("/api/settings")).json()["classification_image_source"] == "recording_snapshot"
    assert settings.frigate.classification_image_source == "recording_snapshot"
    assert (await client.post("/api/settings", json={"classification_image_source": "random"})).status_code == 422
    assert settings.frigate.classification_image_source == "recording_snapshot"
    await client.post("/api/settings", json={"classification_image_source": "frigate_snapshot"})


@pytest.mark.asyncio
async def test_recording_frame_delay_roundtrips_and_survives_partial_updates(client, monkeypatch):
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    monkeypatch.setattr(settings.frigate, "recording_frame_delay_seconds", 12)
    monkeypatch.setattr(settings.frigate, "classification_image_source", "frigate_snapshot")
    assert (await client.get("/api/settings")).json()["recording_frame_delay_seconds"] == 12
    saved = await client.post("/api/settings", json={"recording_frame_delay_seconds": 45})
    assert saved.status_code == 200
    assert settings.frigate.recording_frame_delay_seconds == 45
    await client.post("/api/settings", json={"classification_image_source": "recording_snapshot"})
    assert (await client.get("/api/settings")).json()["recording_frame_delay_seconds"] == 45
    for value in (0, -1, 121, "invalid"):
        assert (await client.post("/api/settings", json={"recording_frame_delay_seconds": value})).status_code == 422
    assert settings.frigate.recording_frame_delay_seconds == 45


@pytest.mark.asyncio
async def test_settings_roundtrip_automatic_multi_bird_scan_preserves_partial_updates(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    original = settings.media_cache.automatic_multi_bird_scan
    original_effort = settings.media_cache.bird_scan_mode
    try:
        for enabled in (True, False):
            response = await client.post("/api/settings", json={"media_cache_automatic_multi_bird_scan": enabled})
            assert response.status_code == 200, response.text
            response = await client.get("/api/settings")
            assert response.json()["media_cache_automatic_multi_bird_scan"] is enabled
            assert Settings.load().media_cache.automatic_multi_bird_scan is enabled
        settings.media_cache.automatic_multi_bird_scan = True
        response = await client.post("/api/settings", json={"media_cache_bird_scan_mode": "standard"})
        assert response.status_code == 200, response.text
        assert settings.media_cache.automatic_multi_bird_scan is True
    finally:
        await client.post(
            "/api/settings",
            json={"media_cache_automatic_multi_bird_scan": original, "media_cache_bird_scan_mode": original_effort},
        )


@pytest.mark.asyncio
async def test_garden_notification_settings_round_trip_without_enabling_bird_channels(client, monkeypatch):
    monkeypatch.setattr(settings.frigate, "garden_notifications_enabled", False)
    monkeypatch.setattr(settings.frigate, "garden_notification_channels", [])
    monkeypatch.setattr(settings.notifications.telegram, "enabled", False)
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    monkeypatch.setattr(Settings, "save", AsyncMock())
    response = await client.post(
        "/api/settings",
        json={"garden_notifications_enabled": True, "garden_notification_channels": ["telegram", "telegram"]},
    )
    assert response.status_code == 200, response.text
    after = (await client.get("/api/settings")).json()
    assert after["garden_notifications_enabled"] is True
    assert after["garden_notification_channels"] == ["telegram"]
    assert after["notifications_telegram_enabled"] is False
    assert (await client.post("/api/settings", json={"garden_notification_channels": ["unknown"]})).status_code == 422


@pytest.mark.asyncio
async def test_garden_notification_channel_mode_and_photo_choice_round_trip(client, monkeypatch):
    monkeypatch.setattr(settings.frigate, "garden_notifications_enabled", False)
    monkeypatch.setattr(settings.frigate, "garden_notifications_use_bird_channels", True)
    monkeypatch.setattr(settings.frigate, "garden_notification_channels", [])
    monkeypatch.setattr(settings.frigate, "garden_notifications_include_photo", True)
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    monkeypatch.setattr(Settings, "save", AsyncMock())
    before = (await client.get("/api/settings")).json()
    assert before["garden_notifications_use_bird_channels"] is True
    assert before["garden_notifications_include_photo"] is True
    response = await client.post(
        "/api/settings",
        json={
            "garden_notifications_enabled": True,
            "garden_notifications_use_bird_channels": False,
            "garden_notification_channels": ["pushover"],
            "garden_notifications_include_photo": False,
        },
    )
    assert response.status_code == 200, response.text
    after = (await client.get("/api/settings")).json()
    assert after["garden_notifications_use_bird_channels"] is False
    assert after["garden_notification_channels"] == ["pushover"]
    assert after["garden_notifications_include_photo"] is False
    # A write that leaves the mode out keeps it.
    assert (await client.post("/api/settings", json={"garden_notifications_enabled": True})).status_code == 200
    assert (await client.get("/api/settings")).json()["garden_notifications_use_bird_channels"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("channel", ["discord", "pushover", "telegram", "email"])
async def test_settings_roundtrip_channel_snapshot_switch(client: httpx.AsyncClient, channel: str):
    """Every channel's snapshot switch is read and saved through the API, and left alone when omitted."""
    settings.auth.enabled = False
    settings.public_access.enabled = False
    channel_settings = getattr(settings.notifications, channel)
    original = channel_settings.include_snapshot
    field = f"notifications_{channel}_include_snapshot"
    try:
        channel_settings.include_snapshot = True
        before = (await client.get("/api/settings")).json()
        assert before[field] is True
        base_payload = {
            "frigate_url": before["frigate_url"],
            "mqtt_server": before["mqtt_server"],
            "classification_threshold": before["classification_threshold"],
        }

        post_resp = await client.post("/api/settings", json={**base_payload, field: False})
        assert post_resp.status_code == 200, post_resp.text
        assert channel_settings.include_snapshot is False
        assert (await client.get("/api/settings")).json()[field] is False

        # A save that does not name the switch keeps it, so an older client cannot turn photos back on.
        post_resp = await client.post("/api/settings", json=base_payload)
        assert post_resp.status_code == 200, post_resp.text
        assert channel_settings.include_snapshot is False

        post_resp = await client.post("/api/settings", json={**base_payload, field: True})
        assert post_resp.status_code == 200, post_resp.text
        assert (await client.get("/api/settings")).json()[field] is True
    finally:
        channel_settings.include_snapshot = original


@pytest.mark.asyncio
async def test_settings_snapshot_switches_leave_channel_secrets_redacted_and_stored(client: httpx.AsyncClient):
    """Saving a snapshot switch beside the redaction placeholder keeps the stored secret."""
    settings.auth.enabled = False
    settings.public_access.enabled = False
    discord = settings.notifications.discord
    original = (discord.webhook_url, discord.include_snapshot)
    try:
        discord.webhook_url = "https://discord.example/api/webhooks/1/secret"
        before = (await client.get("/api/settings")).json()
        assert before["notifications_discord_webhook_url"] == "***REDACTED***"
        post_resp = await client.post(
            "/api/settings",
            json={
                "frigate_url": before["frigate_url"],
                "mqtt_server": before["mqtt_server"],
                "classification_threshold": before["classification_threshold"],
                "notifications_discord_webhook_url": "***REDACTED***",
                "notifications_discord_include_snapshot": False,
            },
        )
        assert post_resp.status_code == 200, post_resp.text
        assert discord.webhook_url == "https://discord.example/api/webhooks/1/secret"
        assert discord.include_snapshot is False
        after = (await client.get("/api/settings")).json()
        assert after["notifications_discord_webhook_url"] == "***REDACTED***"
        assert "webhooks/1/secret" not in json.dumps(after)
    finally:
        discord.webhook_url, discord.include_snapshot = original


@pytest.mark.asyncio
async def test_an_older_settings_tab_saving_another_setting_keeps_a_block_made_elsewhere(client: httpx.AsyncClient):
    """Block this species in Needs your call, then save anything in a Settings tab opened before it."""
    settings.auth.enabled = False
    settings.public_access.enabled = False
    loaded = (await client.get("/api/settings")).json()
    pigeon = {"scientific_name": "Columba livia", "common_name": "Rock Pigeon", "taxa_id": 3017}
    blocked_elsewhere = [*loaded["blocked_species"], pigeon]
    try:
        assert (await client.post("/api/settings", json={"blocked_species": blocked_elsewhere})).status_code == 200

        older_tab_save = {
            "classification_threshold": loaded["classification_threshold"],
            "blocked_labels": loaded["blocked_labels"],
            "blocked_species": loaded["blocked_species"],
            "blocked_labels_base": loaded["blocked_labels"],
            "blocked_species_base": loaded["blocked_species"],
        }
        response = await client.post("/api/settings", json=older_tab_save)

        assert response.status_code == 200, response.text
        assert pigeon in (await client.get("/api/settings")).json()["blocked_species"]
    finally:
        await client.post("/api/settings", json={"blocked_species": loaded["blocked_species"]})


@pytest.mark.asyncio
async def test_an_older_settings_tab_saving_another_setting_keeps_an_undone_block(client: httpx.AsyncClient):
    """Block, then Undo it in Needs your call; a Settings tab opened while it was blocked must not re-block it."""
    settings.auth.enabled = False
    settings.public_access.enabled = False
    original = (await client.get("/api/settings")).json()
    pigeon = {"scientific_name": "Columba livia", "common_name": "Rock Pigeon", "taxa_id": 3017}
    try:
        await client.post("/api/settings", json={"blocked_species": [*original["blocked_species"], pigeon]})
        loaded = (await client.get("/api/settings")).json()
        await client.post("/api/settings", json={"blocked_species": original["blocked_species"]})

        response = await client.post(
            "/api/settings",
            json={
                "classification_threshold": loaded["classification_threshold"],
                "blocked_species": loaded["blocked_species"],
                "blocked_species_base": loaded["blocked_species"],
            },
        )

        assert response.status_code == 200, response.text
        assert pigeon not in (await client.get("/api/settings")).json()["blocked_species"]
    finally:
        await client.post("/api/settings", json={"blocked_species": original["blocked_species"]})


@pytest.mark.asyncio
async def test_an_older_settings_tab_still_applies_its_own_block_list_edit(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    loaded = (await client.get("/api/settings")).json()
    pigeon = {"scientific_name": "Columba livia", "common_name": "Rock Pigeon", "taxa_id": 3017}
    robin = {"scientific_name": "Erithacus rubecula", "common_name": "European Robin", "taxa_id": 13094}
    try:
        await client.post("/api/settings", json={"blocked_species": [*loaded["blocked_species"], pigeon]})

        response = await client.post(
            "/api/settings",
            json={
                "blocked_species": [*loaded["blocked_species"], robin],
                "blocked_species_base": loaded["blocked_species"],
            },
        )

        assert response.status_code == 200, response.text
        saved = (await client.get("/api/settings")).json()["blocked_species"]
        assert pigeon in saved and robin in saved
    finally:
        await client.post("/api/settings", json={"blocked_species": loaded["blocked_species"]})


@pytest.mark.asyncio
async def test_concurrent_block_list_additions_of_the_same_identity_do_not_leave_two_blocks(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    loaded = (await client.get("/api/settings")).json()
    pigeon = {"scientific_name": "Columba livia", "common_name": "Rock Pigeon", "taxa_id": 3017}
    try:
        saved = await client.post("/api/settings", json={"blocked_species": [pigeon], "blocked_labels": ["Crow"]})
        assert saved.status_code == 200, saved.text
        response = await client.post(
            "/api/settings",
            json={
                "blocked_species": [{**pigeon, "common_name": "Rock Dove"}],
                "blocked_species_base": [],
                "blocked_labels": ["crow"],
                "blocked_labels_base": [],
            },
        )
        assert response.status_code == 200, response.text
        saved = (await client.get("/api/settings")).json()
        assert saved["blocked_species"] == [pigeon]
        assert saved["blocked_labels"] == ["Crow"]
    finally:
        await client.post(
            "/api/settings",
            json={"blocked_species": loaded["blocked_species"], "blocked_labels": loaded["blocked_labels"]},
        )


@pytest.mark.asyncio
async def test_case_only_legacy_label_edit_does_not_restore_a_block_removed_elsewhere(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    loaded = (await client.get("/api/settings")).json()
    try:
        response = await client.post(
            "/api/settings", json={"blocked_labels_base": ["Crow"], "blocked_labels": ["crow"]}
        )
        assert response.status_code == 200, response.text
        assert (await client.get("/api/settings")).json()["blocked_labels"] == loaded["blocked_labels"]
    finally:
        await client.post("/api/settings", json={"blocked_labels": loaded["blocked_labels"]})


@pytest.mark.asyncio
async def test_two_settings_tabs_save_independent_list_edits_to_the_same_config_file(client, monkeypatch, tmp_path):
    from app.services import settings_update

    monkeypatch.setattr(settings_update, "settings_update_lock", asyncio.Lock())
    monkeypatch.setattr(config_module, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(settings.classification, "blocked_labels", ["Crow"])
    monkeypatch.setattr(settings.classification, "blocked_species", [])
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    pigeon = {"scientific_name": "Columba livia", "common_name": "Rock Pigeon", "taxa_id": 3017}
    robin = {"scientific_name": "Erithacus rubecula", "common_name": "European Robin", "taxa_id": 13094}
    base = {"blocked_labels_base": ["Crow"], "blocked_species_base": []}
    first, second = await asyncio.gather(
        client.post("/api/settings", json={**base, "blocked_labels": ["Crow", "Magpie"], "blocked_species": [pigeon]}),
        client.post("/api/settings", json={**base, "blocked_labels": [], "blocked_species": [robin]}),
    )

    assert first.status_code == second.status_code == 200, (first.text, second.text)
    saved = (await client.get("/api/settings")).json()
    assert not base.keys() & saved.keys()
    assert set(saved["blocked_labels"]) == {"Magpie"}
    assert sorted(item["taxa_id"] for item in saved["blocked_species"]) == [3017, 13094]
    config = json.loads(config_module.CONFIG_PATH.read_text())
    assert config["classification"]["blocked_labels"] == saved["blocked_labels"]
    assert config["classification"]["blocked_species"] == saved["blocked_species"]


@pytest.mark.asyncio
async def test_settings_name_the_variables_that_undo_a_saved_address_at_restart(client: httpx.AsyncClient, monkeypatch):
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.frigate, "frigate_url", settings_at_start.frigate.frigate_url)
    monkeypatch.setattr(settings.frigate, "mqtt_password", "typed-in-the-wizard")
    monkeypatch.setenv("FRIGATE__FRIGATE_URL", settings_at_start.frigate.frigate_url)
    monkeypatch.setenv("FRIGATE__MQTT_PASSWORD", "")

    before = await client.get("/api/settings")
    settings.frigate.frigate_url = "http://my-frigate:5000"
    after = await client.get("/api/settings")

    assert before.json()["undone_at_restart"] == ["FRIGATE__MQTT_PASSWORD"]
    assert after.json()["undone_at_restart"] == ["FRIGATE__FRIGATE_URL", "FRIGATE__MQTT_PASSWORD"]
    assert "typed-in-the-wizard" not in after.text


@pytest.mark.asyncio
async def test_preferences_only_import_ignores_malformed_host_auth_and_sso_fields(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    from app.auth import create_access_token, hash_password

    snapshot = settings.model_copy(deep=True)
    monkeypatch.setattr(Settings, "save", AsyncMock())
    settings.auth.enabled = True
    settings.auth.username = "owner"
    settings.auth.password_hash = hash_password("OwnerSecret1")
    # Simulate malformed auth/SSO fields injected by host environment variables.
    settings.auth.recovery_email = "not-an-email"
    settings.auth.sso_google_allowed_identities = ["bare-handle-without-email"]
    settings.auth.sso_oidc_issuer_url = "http://169.254.169.254/latest/meta-data"
    settings.auth.sso_oidc_scopes = "email profile"
    settings.auth.sso_oidc_group_claim = "email"
    headers = {"Authorization": f"Bearer {create_access_token('owner')}"}
    try:
        export_resp = await client.get("/api/settings/export?include_secrets=false", headers=headers)
        assert export_resp.status_code == 200, export_resp.text
        prefs_backup = export_resp.json()
        prefs_backup["config"]["maintenance"]["retention_days"] = 21

        import_resp = await client.post("/api/settings/import", json=prefs_backup, headers=headers)
        assert import_resp.status_code == 200, import_resp.text
        assert settings.maintenance.retention_days == 21
        assert settings.auth.recovery_email == "not-an-email"

        # A full backup with those same malformed auth/SSO fields must still be rejected with 422.
        full_backup = _backup_of_current_settings()
        full_resp = await client.post("/api/settings/import", json=full_backup, headers=headers)
        assert full_resp.status_code == 422
    finally:
        publish_settings(settings, snapshot)


@pytest.mark.asyncio
async def test_public_base_urls_reject_query_fragment_credentials_and_allow_legacy_install_recovery(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
):
    from app.services.password_reset_service import resolve_configured_public_base_url

    snapshot = settings.model_copy(deep=True)
    monkeypatch.setattr(Settings, "save", AsyncMock())
    settings.auth.enabled = False
    settings.public_access.enabled = False
    try:
        for field in (
            "public_access_external_base_url",
            "notifications_instance_url",
            "notifications_email_dashboard_url",
        ):
            for bad_url, expected_word in (
                ("https://feeder.example.com?foo=bar", "query"),
                ("https://feeder.example.com#section", "fragment"),
                ("https://user:pass@feeder.example.com", "credential"),
                ("feeder.example.com", "http://"),
            ):
                resp = await client.post("/api/settings", json={field: bad_url})
                assert resp.status_code == 422, (
                    f"Expected 422 for {field}={bad_url}, got {resp.status_code}: {resp.text}"
                )
                [error] = resp.json()["detail"]
                assert error["loc"] == ["body", field]
                assert expected_word in error["msg"].lower(), f"Expected '{expected_word}' in {error['msg']}"

        # Full backup import also rejects malformed public_access.external_base_url.
        bad_backup = _backup_of_current_settings()
        bad_backup["config"]["public_access"]["external_base_url"] = "https://user:pass@feeder.example.com?x=1"
        assert (await client.post("/api/settings/import", json=bad_backup)).status_code == 422

        # An install that already has a bad public_access.external_base_url saved on disk must still start...
        cfg_path = tmp_path / "legacy-config.json"
        cfg_path.write_text(
            json.dumps(
                {
                    "frigate": {"frigate_url": "http://frigate:5000"},
                    "public_access": {"external_base_url": "https://user:pass@feeder.example.com?a=1#frag"},
                }
            )
        )
        monkeypatch.setattr(config_module, "CONFIG_PATH", cfg_path)
        loaded = Settings.load()
        assert loaded.public_access.external_base_url == "https://user:pass@feeder.example.com?a=1#frag"
        assert resolve_configured_public_base_url(loaded) is None

        # ...and must still be able to save other settings (both partial and unchanged-value full payloads).
        settings.public_access.external_base_url = "https://user:pass@feeder.example.com?a=1#frag"
        partial_save = await client.post("/api/settings", json={"retention_days": 14})
        assert partial_save.status_code == 200, partial_save.text
        assert settings.maintenance.retention_days == 14

        unchanged_full_save = await client.post(
            "/api/settings",
            json={
                "public_access_external_base_url": "https://user:pass@feeder.example.com?a=1#frag",
                "retention_days": 15,
            },
        )
        assert unchanged_full_save.status_code == 200, unchanged_full_save.text
        assert settings.maintenance.retention_days == 15
    finally:
        publish_settings(settings, snapshot)
