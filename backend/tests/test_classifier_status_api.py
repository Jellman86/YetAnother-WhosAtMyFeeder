import uuid
import io
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from PIL import Image

from app.auth import AuthContext, AuthLevel, require_owner
from app.main import app
from app.config import settings
from app.database import get_db
from app.routers import classifier as classifier_router

pytestmark = pytest.mark.usefixtures("history_pool")


@pytest_asyncio.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture(autouse=True)
def reset_auth_config():
    original_auth_enabled = settings.auth.enabled
    original_public_enabled = settings.public_access.enabled
    yield
    settings.auth.enabled = original_auth_enabled
    settings.public_access.enabled = original_public_enabled
    app.dependency_overrides.pop(require_owner, None)


@pytest.mark.asyncio
async def test_classifier_status_includes_personalization_summary(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    event_prefix = f"status-{uuid.uuid4().hex[:8]}"
    async with get_db() as db:
        for idx in range(20):
            await db.execute(
                """
                INSERT INTO classification_feedback (
                    frigate_event, camera_name, model_id, predicted_label, corrected_label, predicted_score, source
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"{event_prefix}-{idx}",
                    "front",
                    "default",
                    "Blue Tit",
                    "Great Tit",
                    0.82,
                    "manual_tag",
                ),
            )
        await db.commit()

    try:
        response = await client.get("/api/classifier/status")
        assert response.status_code == 200, response.text
        payload = response.json()

        assert "personalized_rerank_enabled" in payload
        assert payload["personalization_min_feedback_tags"] == 20
        assert payload["personalization_feedback_rows"] >= 20
        assert payload["personalization_active_camera_models"] >= 1
    finally:
        async with get_db() as db:
            await db.execute("DELETE FROM classification_feedback WHERE frigate_event LIKE ?", (f"{event_prefix}-%",))
            await db.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", ["test", "classify"])
async def test_classifier_test_endpoint_uses_supervised_path_in_subprocess_mode(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, endpoint
):
    original_mode = settings.classification.image_execution_mode
    original_execution_mode = classifier_router.classifier_service._image_execution_mode
    settings.classification.image_execution_mode = "subprocess"
    classifier_router.classifier_service._image_execution_mode = "subprocess"
    app.dependency_overrides[require_owner] = lambda: AuthContext(auth_level=AuthLevel.OWNER, username="owner")

    async def _fake_background_classify(_image, camera_name=None, model_id=None, input_context=None):
        assert input_context == {"is_cropped": False}
        return [{"label": "Robin", "score": 0.93, "index": 1}]

    monkeypatch.setattr(
        classifier_router.classifier_service,
        "classify",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("direct classify should not be used")),
    )
    monkeypatch.setattr(
        classifier_router.classifier_service,
        "classify_async_background",
        _fake_background_classify,
    )
    image_buffer = io.BytesIO()
    Image.new("RGB", (8, 8), color="white").save(image_buffer, format="PNG")

    try:
        response = await client.post(
            f"/api/classifier/{endpoint}",
            files={"image": ("bird.png", image_buffer.getvalue(), "image/png")},
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["status"] == "ok"
        assert payload["results" if endpoint == "test" else "predictions"][0]["label"] == "Robin"
    finally:
        classifier_router.classifier_service._image_execution_mode = original_execution_mode
        settings.classification.image_execution_mode = original_mode


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", ["test", "classify"])
async def test_classifier_upload_endpoints_use_admission_even_in_process(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, endpoint
):
    original_mode = settings.classification.image_execution_mode
    settings.classification.image_execution_mode = "in_process"

    fake_classifier = SimpleNamespace(_image_execution_mode="in_process")
    fake_classifier.collect_status = AsyncMock(return_value={})
    seen_input_contexts: list[object] = []

    async def _fake_classify(_image, input_context=None):
        seen_input_contexts.append(input_context)
        return [{"label": "Robin", "score": 0.93, "index": 1}]

    fake_classifier.classify_async_background = _fake_classify
    monkeypatch.setattr(classifier_router, "classifier_service", fake_classifier)
    app.dependency_overrides[require_owner] = lambda: AuthContext(auth_level=AuthLevel.OWNER, username="owner")

    image_buffer = io.BytesIO()
    Image.new("RGB", (8, 8), color="white").save(image_buffer, format="PNG")

    try:
        response = await client.post(
            f"/api/classifier/{endpoint}",
            files={"image": ("bird.png", image_buffer.getvalue(), "image/png")},
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["status"] == "ok"
        assert payload["results" if endpoint == "test" else "predictions"][0]["label"] == "Robin"
        assert seen_input_contexts == [{"is_cropped": False}]
    finally:
        settings.classification.image_execution_mode = original_mode


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", ["test", "classify", "probe", "wildlife/test"])
async def test_classifier_upload_endpoints_reject_oversized_images_before_classifying(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, endpoint
):
    classify_calls = []
    monkeypatch.setattr(classifier_router, "MAX_IMAGE_BYTES", 10)
    monkeypatch.setattr(
        classifier_router.classifier_service,
        "classify_async_background",
        AsyncMock(side_effect=lambda *_a, **_k: classify_calls.append(1)),
    )
    app.dependency_overrides[require_owner] = lambda: AuthContext(auth_level=AuthLevel.OWNER, username="owner")

    image_buffer = io.BytesIO()
    Image.new("RGB", (8, 8), color="white").save(image_buffer, format="PNG")
    assert len(image_buffer.getvalue()) > 10

    response = await client.post(
        f"/api/classifier/{endpoint}",
        files={"image": ("bird.png", image_buffer.getvalue(), "image/png")},
    )

    assert response.status_code == 413, response.text
    assert classify_calls == []


@pytest.mark.asyncio
async def test_classifier_upload_endpoints_reject_images_over_the_pixel_limit(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr("app.utils.image_io.MAX_IMAGE_PIXELS", 10)
    app.dependency_overrides[require_owner] = lambda: AuthContext(auth_level=AuthLevel.OWNER, username="owner")

    image_buffer = io.BytesIO()
    Image.new("RGB", (8, 8), color="white").save(image_buffer, format="PNG")

    response = await client.post(
        "/api/classifier/classify",
        files={"image": ("bird.png", image_buffer.getvalue(), "image/png")},
    )

    assert response.status_code == 413, response.text


@pytest.mark.asyncio
async def test_classifier_test_upload_reports_undecodable_images_without_erroring(client: httpx.AsyncClient):
    app.dependency_overrides[require_owner] = lambda: AuthContext(auth_level=AuthLevel.OWNER, username="owner")

    response = await client.post(
        "/api/classifier/test",
        files={"image": ("bird.png", b"not an image", "image/png")},
    )

    assert response.status_code == 200, response.text
    assert "error" in response.json()


@pytest.mark.asyncio
async def test_default_model_download_reloads_through_supported_service_api(client, monkeypatch, tmp_path):
    import hashlib

    model_bytes = b"\x00" * 2048
    model_sha = hashlib.sha256(model_bytes).hexdigest()
    requested_paths: list[str] = []

    async def upstream(request):
        requested_paths.append(request.url.path)
        assert request.url.path.endswith(".tflite"), f"unexpected download: {request.url}"
        return httpx.Response(200, content=model_bytes)

    upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_: upstream_client)
    monkeypatch.setattr(classifier_router, "Path", lambda _: tmp_path)
    monkeypatch.setattr(
        "app.services.model_manager.model_manager._get_registry_model_meta",
        lambda model_id: (
            {
                "id": "mobilenet_v2_birds",
                "download_url": "https://models.test/mobilenet_v2_1.0_224_inat_bird_quant.tflite",
                "sha256": model_sha,
            }
            if model_id == "mobilenet_v2_birds"
            else None
        ),
    )
    monkeypatch.setattr(
        "app.services.catalogue_labels.catalogue_labels_for_model",
        lambda sha: ["Robin", "Blue Tit"] if sha == model_sha else None,
    )
    fake_classifier = SimpleNamespace(reload_bird_model=AsyncMock())
    monkeypatch.setattr(classifier_router, "classifier_service", fake_classifier)
    app.dependency_overrides[require_owner] = lambda: AuthContext(auth_level=AuthLevel.OWNER, username="owner")
    response = await client.post("/api/classifier/download")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["status"] == "ok", response.text
    assert payload["labels_count"] == 2
    fake_classifier.reload_bird_model.assert_awaited_once()
    assert (tmp_path / "model.tflite").read_bytes() == model_bytes
    assert not (tmp_path / "labels.txt").exists()
    assert len(requested_paths) == 1


@pytest.mark.asyncio
async def test_default_model_download_fails_closed_on_missing_catalogue_or_bad_checksum(client, monkeypatch, tmp_path):
    model_bytes = b"\x01" * 2048
    expected_sha = "a" * 64

    async def upstream(_request):
        return httpx.Response(200, content=model_bytes)

    upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_: upstream_client)
    monkeypatch.setattr(classifier_router, "Path", lambda _: tmp_path)
    monkeypatch.setattr(
        "app.services.model_manager.model_manager._get_registry_model_meta",
        lambda _model_id: {
            "id": "mobilenet_v2_birds",
            "download_url": "https://models.test/model.tflite",
            "sha256": expected_sha,
        },
    )
    fake_classifier = SimpleNamespace(reload_bird_model=AsyncMock())
    monkeypatch.setattr(classifier_router, "classifier_service", fake_classifier)
    app.dependency_overrides[require_owner] = lambda: AuthContext(auth_level=AuthLevel.OWNER, username="owner")

    # 1. Missing catalogue mapping fails closed before downloading anything.
    monkeypatch.setattr("app.services.catalogue_labels.catalogue_labels_for_model", lambda _sha: None)
    resp_no_cat = await client.post("/api/classifier/download")
    assert resp_no_cat.status_code == 200
    assert resp_no_cat.json()["status"] == "error"
    assert "catalogue" in resp_no_cat.json()["message"].lower()
    assert not (tmp_path / "model.tflite").exists()

    # 2. Checksum mismatch rejects the downloaded weights without saving or reloading.
    monkeypatch.setattr("app.services.catalogue_labels.catalogue_labels_for_model", lambda _sha: ["Robin"])
    resp_bad_sha = await client.post("/api/classifier/download")
    assert resp_bad_sha.status_code == 200
    assert resp_bad_sha.json()["status"] == "error"
    assert "checksum" in resp_bad_sha.json()["message"].lower()
    assert not (tmp_path / "model.tflite").exists()
    fake_classifier.reload_bird_model.assert_not_awaited()


@pytest.mark.asyncio
async def test_default_model_download_verifies_existing_file_and_redownloads_if_corrupt(client, monkeypatch, tmp_path):
    """An existing model.tflite on disk with a mismatched digest must be re-downloaded, not trusted."""
    import hashlib

    valid_bytes = b"\x02" * 2048
    valid_sha = hashlib.sha256(valid_bytes).hexdigest()
    (tmp_path / "model.tflite").write_bytes(b"corrupt-existing-bytes")
    downloads: list[str] = []

    async def upstream(request):
        downloads.append(request.url.path)
        return httpx.Response(200, content=valid_bytes)

    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **_: real_async_client(transport=httpx.MockTransport(upstream)),
    )
    monkeypatch.setattr(classifier_router, "Path", lambda _: tmp_path)
    monkeypatch.setattr(
        "app.services.model_manager.model_manager._get_registry_model_meta",
        lambda _model_id: {
            "id": "mobilenet_v2_birds",
            "download_url": "https://models.test/model.tflite",
            "sha256": valid_sha,
        },
    )
    monkeypatch.setattr(
        "app.services.catalogue_labels.catalogue_labels_for_model",
        lambda sha: ["Robin", "Blue Tit"] if sha == valid_sha else None,
    )
    fake_classifier = SimpleNamespace(reload_bird_model=AsyncMock())
    monkeypatch.setattr(classifier_router, "classifier_service", fake_classifier)
    app.dependency_overrides[require_owner] = lambda: AuthContext(auth_level=AuthLevel.OWNER, username="owner")

    # 1. Corrupt existing file triggers re-download and reload
    first = await client.post("/api/classifier/download")
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "ok"
    assert "already downloaded" not in first.json()["message"].lower()
    assert len(downloads) == 1
    assert (tmp_path / "model.tflite").read_bytes() == valid_bytes
    fake_classifier.reload_bird_model.assert_awaited_once()

    # 2. Second call with verified on-disk file skips download
    second = await client.post("/api/classifier/download")
    assert second.status_code == 200, second.text
    assert second.json()["status"] == "ok"
    assert "already downloaded" in second.json()["message"].lower()
    assert len(downloads) == 1


@pytest.mark.asyncio
async def test_classifier_probe_endpoint_returns_runtime_diagnostics_for_synthetic_gpu_probe(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    app.dependency_overrides[require_owner] = lambda: AuthContext(auth_level=AuthLevel.OWNER, username="owner")

    monkeypatch.setattr(
        classifier_router.classifier_service,
        "probe_bird_runtime",
        lambda **_kwargs: {
            "device": "GPU",
            "synthetic_image": True,
            "status": "invalid_output",
            "runtime": {
                "backend": "openvino",
                "provider": "intel_gpu",
            },
            "model": {
                "model_path": "/models/bird.onnx",
                "input_size": 384,
                "model_type": "onnx",
            },
            "compile_properties": {
                "INFERENCE_PRECISION_HINT": "f32",
                "NUM_STREAMS": "1",
            },
            "output_summary": {
                "nan_count": 10000,
                "finite_count": 0,
            },
        },
    )

    response = await client.post("/api/classifier/probe", params={"device": "GPU", "synthetic_image": "true"})
    assert response.status_code == 200, response.text
    payload = response.json()

    assert payload["device"] == "GPU"
    assert payload["synthetic_image"] is True
    assert payload["runtime"]["backend"] == "openvino"
    assert payload["compile_properties"]["INFERENCE_PRECISION_HINT"] == "f32"
    assert payload["output_summary"]["nan_count"] == 10000


@pytest.mark.asyncio
async def test_classifier_status_endpoint_returns_artifact_fingerprint_and_compatibility(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(
        classifier_router.classifier_service,
        "get_status",
        lambda: {
            "loaded": True,
            "labels_loaded": 10000,
            "selected_provider": "auto",
            "active_provider": "intel_gpu",
            "inference_backend": "openvino",
            "openvino_runtime": {
                "selected_provider": "auto",
                "active_provider": "intel_gpu",
                "inference_backend": "openvino",
                "model": {
                    "model_path": "/models/bird.onnx",
                    "input_size": 384,
                    "model_sha256": "abc123",
                    "weights_sha256": "def456",
                    "producer_name": "pytorch",
                    "producer_version": "2.9.1",
                    "opset": [{"domain": "ai.onnx", "version": 18}],
                },
                "compatibility": {
                    "devices": {
                        "GPU": {
                            "artifact_trust_state": "untrusted",
                            "last_probe_status": "invalid_output",
                        },
                        "CPU": {
                            "artifact_trust_state": "trusted",
                            "last_probe_status": "ok",
                        },
                    },
                },
            },
        },
    )

    response = await client.get("/api/classifier/status")
    assert response.status_code == 200, response.text
    payload = response.json()

    assert payload["openvino_runtime"]["model"]["model_sha256"] == "abc123"
    assert payload["openvino_runtime"]["model"]["weights_sha256"] == "def456"
    assert payload["openvino_runtime"]["model"]["producer_name"] == "pytorch"
    assert payload["openvino_runtime"]["model"]["producer_version"] == "2.9.1"
    assert payload["openvino_runtime"]["model"]["opset"] == [{"domain": "ai.onnx", "version": 18}]
    assert payload["openvino_runtime"]["compatibility"]["devices"]["GPU"]["artifact_trust_state"] == "untrusted"
    assert payload["openvino_runtime"]["compatibility"]["devices"]["GPU"]["last_probe_status"] == "invalid_output"
    assert payload["openvino_runtime"]["compatibility"]["devices"]["CPU"]["artifact_trust_state"] == "trusted"


@pytest.mark.asyncio
async def test_classifier_status_exposes_crop_detector_readiness(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(
        classifier_router.classifier_service,
        "get_status",
        lambda: {
            "loaded": True,
            "crop_detector": {
                "model_id": "bird_crop_detector",
                "installed": False,
                "healthy": False,
                "enabled_for_runtime": False,
                "reason": "not_installed",
            },
        },
    )

    response = await client.get("/api/classifier/status")
    assert response.status_code == 200, response.text
    payload = response.json()

    assert payload["crop_detector"]["model_id"] == "bird_crop_detector"
    assert payload["crop_detector"]["installed"] is False
    assert payload["crop_detector"]["healthy"] is False
    assert payload["crop_detector"]["enabled_for_runtime"] is False
    assert payload["crop_detector"]["reason"] == "not_installed"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "runtime",
    [
        {
            "image_execution_mode": "in_process",
            "runtime_source": "in_process",
            "loaded": True,
            "enabled": True,
            "error": None,
            "labels_count": 12,
        },
        {
            "image_execution_mode": "subprocess",
            "runtime_source": "planned",
            "labels_count": None,
            "worker_pools": {"live": {"workers": 0, "runtime": None}, "late_results_ignored": 0},
        },
        {
            "image_execution_mode": "subprocess",
            "runtime_source": "worker",
            "effective_model_id": "bird-model",
            "inference_health": {"status": "ok", "samples": 3},
            "worker_pools": {"live": {"workers": 1, "runtime": {"backend": "onnx", "provider": "cpu"}}},
        },
        {
            "image_execution_mode": "subprocess",
            "runtime_source": "in_process_fallback",
            "worker_in_process_fallback": {
                "active": True,
                "reason": "circuit",
                "active_seconds": 1.5,
                "classifications": 2,
            },
        },
        {
            "image_execution_mode": "in_process",
            "native_runtime_quarantine": {
                "status": "recovering",
                "restart_recommended": True,
                "failed_runtime": {"backend": "onnx", "provider": "cpu"},
            },
            "inference_health": {"status": "unhealthy"},
        },
    ],
)
async def test_operational_status_contract_preserves_runtime_fields_and_omissions(client, monkeypatch, runtime):
    from app.auth import get_auth_context_with_legacy

    monkeypatch.setattr(
        classifier_router, "classifier_service", SimpleNamespace(collect_status=AsyncMock(return_value=dict(runtime)))
    )
    monkeypatch.setattr(classifier_router.personalization_service, "get_status_summary", AsyncMock(return_value={}))
    app.dependency_overrides[get_auth_context_with_legacy] = lambda: AuthContext(
        auth_level=AuthLevel.OWNER, username="test"
    )
    try:
        response = await client.get("/api/classifier/status")
        assert response.status_code == 200, response.text
        assert response.json() == {
            **runtime,
            "personalized_rerank_enabled": settings.classification.personalized_rerank_enabled,
            "personalization_min_feedback_tags": classifier_router.personalization_service.min_feedback_tags,
            "personalization_feedback_rows": 0,
            "personalization_manual_feedback_rows": 0,
            "personalization_video_feedback_rows": 0,
            "personalization_video_feedback_weight": (classifier_router.personalization_service.video_consensus_weight),
            "personalization_active_camera_models": 0,
        }
        schema = app.openapi()["paths"]["/api/classifier/status"]["get"]["responses"]["200"]["content"][
            "application/json"
        ]["schema"]
        assert schema == {"$ref": "#/components/schemas/ClassifierStatusResponse"}
    finally:
        app.dependency_overrides.pop(get_auth_context_with_legacy, None)


def test_patching_the_live_classifier_proxy_is_undone_on_the_current_classifier(monkeypatch):
    """A patch through the router's proxy lands on, and is removed from, the live classifier.

    Test tooling restores some patches by deleting the attribute; the proxy must forward that
    delete, or the patch outlives its test on the shared classifier.
    """
    from app.routers import classifier as classifier_router

    live = classifier_router.get_classifier()
    original = type(live).get_status
    with monkeypatch.context() as patch:
        patch.setattr(classifier_router.classifier_service, "get_status", lambda: {"patched": True})
        assert classifier_router.classifier_service.get_status() == {"patched": True}
    # Whichever way the patch is undone, the live classifier answers with its own method again.
    assert live.get_status.__func__ is original
    setattr(classifier_router.classifier_service, "probe_marker", 1)
    assert getattr(live, "probe_marker") == 1
    delattr(classifier_router.classifier_service, "probe_marker")
    assert not hasattr(live, "probe_marker")


@pytest.mark.asyncio
async def test_classifier_status_reports_last_finder_failure_from_a_different_runtime(client, monkeypatch, tmp_path):
    from app.services import bird_finder_revalidation as recovery
    from app.services import model_validation as validation

    finder = "bird_crop_detector_accurate_rfdetr_nano"
    monkeypatch.setenv("YAWAMF_EVAL_RUNS_DIR", str(tmp_path))
    monkeypatch.setattr(recovery, "selected_finder", lambda: (finder, "abc"))
    monkeypatch.setattr(settings.classification, "bird_crop_inference_provider", "cpu")
    recovery._write_ledger_entry(
        "old-runtime",
        {
            "state": "failed",
            "model_id": finder,
            "providers": ["intel_npu"],
            "reason": "The accelerator did not match the CPU.",
            "checked_at": "2026-11-12T21:59:27Z",
        },
    )
    runner = recovery.BirdFinderRevalidation()
    await runner.run()
    monkeypatch.setattr(recovery, "bird_finder_revalidation", runner)
    from app.services.bird_crop_service import BirdCropService

    monkeypatch.setattr(
        classifier_router.classifier_service,
        "get_status",
        lambda: {
            "loaded": True,
            "crop_detector": BirdCropService().get_status(),
        },
    )
    response = await client.get("/api/classifier/status")
    assert response.status_code == 200, response.text
    check = response.json()["crop_detector"]["device_check"]
    assert check["state"] == "failed"
    assert check["runtime_current"] is False
    assert check["providers"] == ["intel_npu"]
    assert check["checked_at"] == "2026-11-12T21:59:27Z"
    assert check["reason"] == "The accelerator did not match the CPU."
    assert check["reason_code"] == "mismatch"
    assert validation.host_eligible_providers(finder) == []


@pytest.mark.asyncio
async def test_startup_revalidation_revisits_waiting_finder_without_rerunning_classifier(monkeypatch):
    import asyncio
    import app.main as main_module
    from app.services.bird_finder_revalidation import bird_finder_revalidation
    from app.services.provider_revalidation import provider_revalidation

    finder_run = AsyncMock()
    classifier_run = AsyncMock()
    pauses = []

    async def pause(seconds):
        pauses.append(seconds)
        if len(pauses) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(bird_finder_revalidation, "run", finder_run)
    monkeypatch.setattr(provider_revalidation, "run", classifier_run)
    monkeypatch.setattr(main_module.asyncio, "sleep", pause)
    with pytest.raises(asyncio.CancelledError):
        await main_module._revalidate_stale_accelerators()
    assert classifier_run.await_count == 1
    assert finder_run.await_count == 2
    assert pauses == [300, 300]


@pytest.mark.asyncio
async def test_rfdetr_cpu_fallback_degrades_health_and_records_actionable_diagnostic(client, monkeypatch):
    from app.services import error_diagnostics

    history = error_diagnostics.ErrorDiagnosticsHistory()
    monkeypatch.setattr(error_diagnostics, "error_diagnostics_history", history)
    problem = {
        "active": True,
        "model_id": "bird_crop_detector_accurate_rfdetr_nano",
        "provider": "cpu",
        "reason": "NPU and GPU failed validation",
        "action": "Check devices for RF-DETR Nano in Settings.",
    }
    monkeypatch.setattr(
        classifier_router.classifier_service, "_crop_detector_status", lambda _: {"cpu_fallback": problem}
    )
    monkeypatch.setattr(classifier_router.classifier_service, "_finder_cpu_warning", None, raising=False)
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "degraded"
    assert response.json()["ml"]["bird_finder"] == problem
    events = history.snapshot()["events"]
    assert len(events) == 1
    assert events[0]["reason_code"] == "rfdetr_cpu_fallback"
    assert "Check devices" in events[0]["message"]
    assert "NPU and GPU failed" in events[0]["message"]
    await client.get("/health")
    assert history.snapshot()["events"][0]["count"] == 1


@pytest.mark.asyncio
async def test_cpu_incident_identity_ignores_changes_to_the_reason_sentence(client, monkeypatch):
    from app.services import error_diagnostics

    history = error_diagnostics.ErrorDiagnosticsHistory()
    monkeypatch.setattr(error_diagnostics, "error_diagnostics_history", history)
    problem = {
        "active": True,
        "model_id": "bird_crop_detector_accurate_rfdetr_nano",
        "provider": "cpu",
        "reason_code": "unfinished",
        "reason": "First wording",
        "action": "Check devices",
    }
    monkeypatch.setattr(
        classifier_router.classifier_service, "_crop_detector_status", lambda _: {"cpu_fallback": problem}
    )
    monkeypatch.setattr(classifier_router.classifier_service, "_finder_cpu_warning", None, raising=False)
    await client.get("/health")
    problem["reason"] = "Different wording for the same condition"
    await client.get("/health")
    assert len(history.snapshot()["events"]) == 1
    assert history.snapshot()["events"][0]["count"] == 1


@pytest.mark.asyncio
async def test_one_ongoing_cpu_condition_is_one_incident_while_the_check_code_cycles(client, monkeypatch):
    from app.services import error_diagnostics

    history = error_diagnostics.ErrorDiagnosticsHistory()
    monkeypatch.setattr(error_diagnostics, "error_diagnostics_history", history)
    problem = {
        "active": True,
        "model_id": "bird_crop_detector_accurate_rfdetr_nano",
        "provider": "cpu",
        "reason_code": "driver_changed",
        "reason": "Checking",
        "action": "Check devices",
    }
    monkeypatch.setattr(
        classifier_router.classifier_service, "_crop_detector_status", lambda _: {"cpu_fallback": problem}
    )
    monkeypatch.setattr(classifier_router.classifier_service, "_finder_cpu_warning", None, raising=False)
    for code in ("driver_changed", "unfinished", "interrupted", "unfinished", "no_positive_baseline"):
        problem["reason_code"] = code
        await client.get("/health")
    events = history.snapshot()["events"]
    assert len(events) == 1
    assert events[0]["count"] == 1
