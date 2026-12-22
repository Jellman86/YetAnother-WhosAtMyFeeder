import pytest
import numpy as np
import sys
import types
import asyncio
import json
import threading
import importlib
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock, patch, mock_open
from unittest.mock import AsyncMock
from PIL import Image

# Mock model_manager before it's imported by anything
mock_mm = MagicMock()
mock_mm.model_manager = MagicMock()
mock_mm.model_manager.get_active_model_paths.return_value = ("model.tflite", "labels.txt", 224)
mock_mm.model_manager.active_model_id = "default"
mock_mm.REMOTE_REGISTRY = []
_original_model_manager_module = sys.modules.get("app.services.model_manager")
sys.modules["app.services.model_manager"] = mock_mm

from app.services.classifier_service import (  # noqa: E402
    BackgroundImageClassificationUnavailableError,
    ClassifierService,
    VideoFrameCandidate,
    InvalidInferenceOutputError,
    LiveImageClassificationOverloadedError,
    ModelInstance,
    ONNXModelInstance,
    OpenVINOModelInstance,
    VideoClassificationWorkerError,
    _detect_acceleration_capabilities,
    _extract_openvino_unsupported_ops,
    _probe_openvino_gpu_plugin_error_safe,
    _probe_onnxruntime_cuda_provider_safe,
    _read_selected_video_frames,
    _select_video_frame_indices,
    _summarize_openvino_load_error,
)
from app.services.classification_admission import ClassificationLeaseExpiredError  # noqa: E402
from app.services import classifier_service as classifier_service_module  # noqa: E402
from app.services.inference import runtimes  # noqa: E402
from app.services.inference.diagnostics import summarize_numeric_array  # noqa: E402
from app.services.inference.input_selection import (  # noqa: E402
    input_context_extra,
    normalize_classification_input_context,
    tracked_frigate_box_for_frame,
    video_frame_input_context,
)
from app.services.inference.outputs import safe_softmax  # noqa: E402
from app.services.inference.provider_policy import (  # noqa: E402
    InferenceSelection,
    normalize_inference_provider,
    provider_capability_contract,
    reconcile_ort_active_provider,
    resolve_inference_selection,
)
from app.services.classifier_supervisor import (  # noqa: E402
    ClassifierWorkerCircuitOpenError,
    ClassifierWorkerDeadlineExceededError,
    ClassifierWorkerExitedError,
    ClassifierWorkerHeartbeatTimeoutError,
    ClassifierWorkerStartupTimeoutError,
)
from app.config import settings  # noqa: E402
from app.config_models import ClassificationSettings  # noqa: E402
from app.services.native_crash_quarantine import NativeCrashQuarantinedError  # noqa: E402


@pytest.mark.asyncio
async def test_video_preserves_repeated_event_target_when_another_bird_dominates_full_frames(
    mock_tflite,
    mock_os_path_exists,
    monkeypatch,
):
    model = types.SimpleNamespace(loaded=True, labels=["Cardinalis cardinalis", "Baeolophus bicolor"])
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()
    service._models["bird"] = model
    full = Image.new("RGB", (100, 100), "red")
    crop = Image.new("RGB", (40, 40), "blue")
    monkeypatch.setattr(
        service,
        "_video_frame_candidates",
        lambda image, **kwargs: [
            VideoFrameCandidate("full_frame", full, None),
            VideoFrameCandidate("model_crop", crop, (10, 20, 50, 60), (15, 25, 45, 55), 0.9),
        ],
    )
    monkeypatch.setattr(
        service,
        "_classify_raw_with_runtime_recovery",
        lambda image, **kwargs: (
            np.array([0.04, 0.96]) if image is crop else np.array([0.92, 0.08]),
            model,
        ),
    )
    monkeypatch.setattr(
        classifier_service_module,
        "_read_selected_video_frames",
        lambda cap, indices: iter((int(index), True, np.zeros((100, 100, 3), dtype=np.uint8)) for index in indices),
    )
    with patch("app.services.classifier_service.cv2.VideoCapture") as capture:
        capture.return_value.isOpened.return_value = True
        capture.return_value.get.side_effect = lambda prop: 30 if prop == 7 else 10
        results = service.classify_video(
            "/tmp/clip.mp4",
            max_frames=5,
            input_context={
                "event_target_labels": ["Baeolophus bicolor"],
                "include_video_diagnostics": True,
            },
        )
    assert results[0]["label"] == "Baeolophus bicolor"
    assert results[0]["input_source"] == "model_crop"
    assert results[0]["temporal_supporting_frames"] == 5
    evidence = results[0]["_video_snapshot_evidence"]
    assert evidence["crop_box"] == [10, 20, 50, 60]
    assert evidence["frame_width"] == evidence["frame_height"] == 100
    assert evidence["score"] == pytest.approx(0.96)
    assert evidence["frame_index"] == 0
    await service.shutdown()


@pytest.mark.asyncio
async def test_personalization_cannot_replace_a_verified_event_target(mock_tflite, mock_os_path_exists, monkeypatch):
    result = {"label": "Baeolophus bicolor", "score": 0.96, "index": 1, "event_target_selected": True}
    supervisor = types.SimpleNamespace(classify_video=AsyncMock(return_value=[result]))
    monkeypatch.setattr(settings.classification, "personalized_rerank_enabled", True)
    monkeypatch.setattr(settings.classification, "image_execution_mode", "subprocess")
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService(supervisor=supervisor)
    with patch.object(classifier_service_module.personalization_service, "rerank", new=AsyncMock()) as rerank:
        assert await service.classify_video_async("/tmp/clip.mp4", camera_name="cam") == [result]
        rerank.assert_not_awaited()
    await service.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("localized_bird", [True, False])
async def test_video_photo_does_not_select_high_species_confidence_without_a_localized_bird(
    mock_tflite,
    mock_os_path_exists,
    monkeypatch,
    localized_bird,
):
    model = types.SimpleNamespace(loaded=True, labels=["Baeolophus bicolor", "Cardinalis cardinalis"])
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()
    service._models["bird"] = model
    empty_hint = Image.new("RGB", (40, 40), "gray")
    bird = Image.new("RGB", (40, 40), "blue")
    monkeypatch.setattr(
        service,
        "_video_frame_candidates",
        lambda image, **kwargs: [
            VideoFrameCandidate("full_frame", image, None),
            VideoFrameCandidate("frigate_hint_crop", empty_hint, (60, 0, 100, 40)),
            *(
                [VideoFrameCandidate("model_crop", bird, (10, 20, 50, 60), (15, 25, 45, 55), 0.9)]
                if localized_bird
                else []
            ),
        ],
    )
    monkeypatch.setattr(
        service,
        "_classify_raw_with_runtime_recovery",
        lambda image, **kwargs: (
            np.array([0.82, 0.18]) if image is bird else np.array([0.99, 0.01]),
            model,
        ),
    )
    monkeypatch.setattr(
        classifier_service_module,
        "_read_selected_video_frames",
        lambda cap, indices: iter((int(index), True, np.zeros((100, 100, 3), dtype=np.uint8)) for index in indices),
    )
    with patch("app.services.classifier_service.cv2.VideoCapture") as capture:
        capture.return_value.isOpened.return_value = True
        capture.return_value.get.side_effect = lambda prop: 30 if prop == 7 else 10
        result = service.classify_video("/tmp/clip.mp4", max_frames=5)[0]
    assert result["label"] == "Baeolophus bicolor"
    evidence = result["_video_snapshot_evidence"]
    if localized_bird:
        assert evidence["input_source"] == "model_crop"
        assert evidence["crop_box"] == [10, 20, 50, 60]
        assert evidence["score"] == pytest.approx(0.82)
        assert evidence["presence_source"] == "bird_crop_detector"
    else:
        assert evidence is None
    await service.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("detector_confidence", [0.03, 0.9])
async def test_video_photo_keeps_actual_detector_evidence_and_rejects_exploratory_proposals(
    mock_tflite,
    mock_os_path_exists,
    monkeypatch,
    detector_confidence,
):
    from app.services.bird_crop_service import BirdCropService

    model = types.SimpleNamespace(loaded=True, labels=["Baeolophus bicolor", "Cardinalis cardinalis"])
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()
    service._models["bird"] = model
    cropper = BirdCropService()
    service._bird_crop_service = cropper
    monkeypatch.setattr(cropper, "get_status", lambda: {"installed": True, "enabled_for_runtime": True})
    monkeypatch.setattr(cropper, "_ensure_model_for_tier", lambda tier: object())
    monkeypatch.setattr(
        cropper,
        "_infer_candidates",
        lambda model, image: [
            {"box": (200, 200, 240, 240), "confidence": detector_confidence},
        ],
    )
    monkeypatch.setattr(
        service,
        "_classify_raw_with_runtime_recovery",
        lambda image, **kwargs: (
            np.array([0.99, 0.01]),
            model,
        ),
    )
    monkeypatch.setattr(
        classifier_service_module,
        "_read_selected_video_frames",
        lambda cap, indices: iter((int(index), True, np.zeros((600, 600, 3), dtype=np.uint8)) for index in indices),
    )
    with patch("app.services.classifier_service.cv2.VideoCapture") as capture:
        capture.return_value.isOpened.return_value = True
        capture.return_value.get.side_effect = lambda prop: 30 if prop == 7 else 10
        result = service.classify_video("/tmp/clip.mp4", max_frames=5)[0]
    assert result["label"] == "Baeolophus bicolor"
    evidence = result["_video_snapshot_evidence"]
    if detector_confidence < 0.08:
        assert evidence is None
    else:
        assert evidence["bird_box"] == [200, 200, 240, 240]
        assert evidence["crop_box"] != evidence["bird_box"]
        assert evidence["detector_confidence"] == pytest.approx(detector_confidence)
    await service.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("targets", [["Baeolophus bicolor"], []])
async def test_empty_frigate_hint_search_does_not_depend_on_species_provenance(
    targets,
    mock_tflite,
    mock_os_path_exists,
    monkeypatch,
):
    class Detector:
        def generate_video_classification_candidate_crops(self, image, *, max_crops):
            return [{"crop_image": image.crop((60, 60, 90, 90)), "box": (60, 60, 90, 90)}]

        def get_status(self):
            return {"installed": True, "enabled_for_runtime": True}

    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()
    service._bird_crop_service = Detector()
    monkeypatch.setattr(service, "_resolve_model_candidate_crop", lambda image, **kwargs: None)
    candidates = service._video_frame_candidates(
        Image.new("RGB", (100, 100)),
        input_context=normalize_classification_input_context(
            {
                "frigate_box": [0.1, 0.1, 0.78, 0.78],
                "event_target_labels": targets,
            }
        ),
    )
    assert [candidate.source for candidate in candidates] == ["full_frame", "frigate_hint_crop", "model_crop"]
    assert candidates[-1][2] == (60, 60, 90, 90)
    await service.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("priority", ["live", "background"])
async def test_native_crash_quarantine_never_uses_in_process_fallback(priority):
    service = ClassifierService.__new__(ClassifierService)
    service._classifier_supervisor = MagicMock()
    service._classifier_supervisor.classify = AsyncMock(side_effect=NativeCrashQuarantinedError("blocked"))
    service._classify_in_process_as_last_resort = AsyncMock()
    expected = (
        LiveImageClassificationOverloadedError if priority == "live" else BackgroundImageClassificationUnavailableError
    )
    with pytest.raises(expected, match="native_runtime_quarantined"):
        await service._run_supervised_inference(priority, Image.new("RGB", (4, 4)), None, None)
    service._classify_in_process_as_last_resort.assert_not_awaited()


@pytest.mark.asyncio
async def test_native_crash_quarantine_video_reason_is_preserved():
    service = ClassifierService.__new__(ClassifierService)
    service._video_supervisor = MagicMock()
    service._video_supervisor.classify_video = AsyncMock(side_effect=NativeCrashQuarantinedError("blocked"))
    with pytest.raises(VideoClassificationWorkerError, match="native_runtime_quarantined"):
        await service.classify_video_async("unused.mp4", max_frames=1, propagate_worker_failure=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("priority", ["live", "background"])
async def test_native_crash_routes_same_image_to_isolated_cpu_without_loading_parent(priority):
    service = ClassifierService.__new__(ClassifierService)
    service._classifier_supervisor = MagicMock()
    service._classifier_supervisor.classify = AsyncMock(side_effect=NativeCrashQuarantinedError("blocked"))
    service._native_cpu_recovery = MagicMock()
    service._native_cpu_recovery.run = AsyncMock(return_value=[{"label": "bird", "score": 0.9}])
    service._classify_in_process_as_last_resort = AsyncMock()
    assert await service._run_supervised_inference(priority, Image.new("RGB", (4, 4)), None, None)
    arguments = service._native_cpu_recovery.run.call_args.kwargs
    assert arguments["priority"] == priority
    assert arguments["payload"]["width"] == 4
    assert arguments["payload"]["height"] == 4
    assert len(arguments["payload"]["image_rgb"]) == 4 * 4 * 3
    assert arguments["timeout_seconds"] <= (30 if priority == "live" else 45)
    service._classify_in_process_as_last_resort.assert_not_awaited()


@pytest.mark.asyncio
async def test_cpu_recovery_health_is_degraded_and_reports_cpu_not_idle_gpu():
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()
    service._image_execution_mode = "subprocess"
    service._classifier_supervisor = MagicMock()
    service._classifier_supervisor.get_metrics.return_value = {
        "live": {"workers": 1, "runtime": {"active_provider": "intel_gpu"}},
        "background": {"workers": 0, "last_exit_reason": "native_runtime_quarantined"},
    }
    service._native_cpu_recovery._states["background"] = {
        "status": "degraded",
        "recovered": True,
        "runtime": {"active_provider": "cpu", "inference_backend": "onnx", "model_id": "bird"},
    }
    try:
        assert service.check_health()["status"] == "degraded"
        recovery = service.check_health()["runtime_recovery"]["last_recovery"]
        assert recovery["status"] == "recovered"
        assert recovery["reason"] == "native_crash_same_model_cpu"
        assert recovery["recovered_provider"] == "cpu"
        assert recovery["failed_runtime"]["provider"] == "unknown"
        assert service.check_health()["background_image"]["status"] == "degraded"
        assert service._latest_worker_reported_runtime(service._get_supervisor_metrics())["active_provider"] == "cpu"
        service._native_cpu_recovery._states["background"]["status"] = "failed"
        assert service.check_health()["status"] == "error"
        service._native_cpu_recovery._states.clear()
        assert service._effective_runtime_recovery(service._get_supervisor_metrics()) is None
    finally:
        await service.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("remaining_workers", [0, 1])
async def test_native_quarantine_is_not_reported_as_healthy_with_idle_workers(remaining_workers):
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()
    service._image_execution_mode = "subprocess"
    service._classifier_supervisor = MagicMock()
    service._classifier_supervisor.get_metrics.return_value = {
        "live": {"workers": 0, "last_exit_reason": "native_runtime_quarantined", "circuit_open": False},
        "background": {"workers": remaining_workers, "last_exit_reason": None, "circuit_open": False},
    }
    try:
        assert service.check_health()["status"] == "error"
    finally:
        await service.shutdown()


# Restore the original module so this test file doesn't leak a mock into other tests.
if _original_model_manager_module is not None:
    sys.modules["app.services.model_manager"] = _original_model_manager_module
else:
    sys.modules.pop("app.services.model_manager", None)


@pytest.fixture
def mock_tflite():
    with patch("app.services.inference.runtimes.tflite") as mock:
        yield mock


@pytest.fixture
def mock_os_path_exists():
    with patch("os.path.exists") as mock:
        mock.return_value = True
        yield mock


@pytest.fixture(autouse=True)
def force_in_process_mode(monkeypatch, tmp_path):
    # Unit tests own provider capabilities. Installed-model gates exercise the
    # real accelerator; constructor tests must not probe the host repeatedly.
    monkeypatch.setattr(classifier_service_module, "_detect_cuda_hardware_available", lambda: False)
    monkeypatch.setenv("OPENVINO_CACHE_DIR", str(tmp_path / "openvino-cache"))
    original_mode = settings.classification.image_execution_mode
    settings.classification.image_execution_mode = "in_process"
    try:
        yield
    finally:
        settings.classification.image_execution_mode = original_mode


def test_runtime_benchmark_is_opt_in_by_default(monkeypatch):
    monkeypatch.delenv("CLASSIFIER_RUNTIME_BENCHMARK_ENABLED", raising=False)

    assert classifier_service_module._runtime_benchmark_enabled() is False


def _stub_init_bird_model(self):
    self._models["bird"] = MagicMock(loaded=True, error=None, labels=[], model_path="", labels_path="")


class _FallbackReadyModel:
    def __init__(self, results):
        self.loaded = True
        self.error = None
        self.labels = []
        self._results = list(results)
        self.cleanup_called = False

    def classify(self, _image):
        return list(self._results)

    def cleanup(self):
        self.cleanup_called = True

    def get_status(self):
        return {"loaded": True, "error": None}


def _make_three_band_image(width: int = 8, height: int = 4) -> Image.Image:
    image = Image.new("RGB", (width, height))
    for x in range(width):
        if x < width // 4:
            color = (0, 255, 0)
        elif x >= width - (width // 4):
            color = (0, 0, 255)
        else:
            color = (255, 0, 0)
        for y in range(height):
            image.putpixel((x, y), color)
    return image


class _SingleSlotBlockingSupervisor:
    def __init__(self):
        self.calls = []
        self.abort_calls = []
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self._slot_available = asyncio.Event()
        self._slot_available.set()

    async def classify(self, **kwargs):
        self.calls.append(dict(kwargs))
        await self._slot_available.wait()
        self._slot_available.clear()
        try:
            if len(self.calls) == 1:
                self.started.set()
                await self.release.wait()
                return [{"label": "Robin", "score": 0.97, "index": 0}]
            return [{"label": "Blackbird", "score": 0.91, "index": 0}]
        finally:
            self._slot_available.set()

    async def abort_request(self, *, priority: str, work_id: str, lease_token: int, reason: str):
        self.abort_calls.append(
            {
                "priority": priority,
                "work_id": work_id,
                "lease_token": lease_token,
                "reason": reason,
            }
        )
        self.release.set()

    def get_metrics(self):
        return {
            "live": {
                "workers": 1,
                "restarts": 0,
                "last_exit_reason": None,
                "last_runtime_recovery": None,
                "circuit_open": False,
                "circuit_open_until_monotonic": None,
            },
            "background": {
                "workers": 1,
                "restarts": 0,
                "last_exit_reason": None,
                "last_runtime_recovery": None,
                "circuit_open": False,
                "circuit_open_until_monotonic": None,
            },
            "video": {
                "workers": 1,
                "restarts": 0,
                "last_exit_reason": None,
                "last_runtime_recovery": None,
                "circuit_open": False,
                "circuit_open_until_monotonic": None,
            },
            "late_results_ignored": 0,
        }


def test_model_instance_load(mock_tflite, mock_os_path_exists):
    # Mock labels file content
    m = mock_open(read_data="Bird A\nBird B\n")
    with patch("builtins.open", m):
        model = ModelInstance("test", "model.tflite", "labels.txt")
        success = model.load()

    assert success is True
    assert model.loaded is True
    assert len(model.labels) == 2
    assert model.labels[0] == "Bird A"
    mock_tflite.Interpreter.assert_called_with(model_path="model.tflite")


def test_model_instance_classify(mock_tflite, mock_os_path_exists):
    # Mock labels and interpreter
    m = mock_open(read_data="Bird A\nBird B\n")
    with patch("builtins.open", m):
        model = ModelInstance("test", "model.tflite", "labels.txt")
        model.load()

    # Mock interpreter behavior
    interpreter = mock_tflite.Interpreter.return_value
    interpreter.get_input_details.return_value = [{"shape": [1, 224, 224, 3], "dtype": np.float32, "index": 0}]
    interpreter.get_output_details.return_value = [{"dtype": np.float32, "index": 0}]

    # Mock output tensor (probabilities)
    # [Bird A score, Bird B score]
    mock_output = np.array([[0.8, 0.2]], dtype=np.float32)
    interpreter.get_tensor.return_value = mock_output

    # Test image
    img = Image.new("RGB", (100, 100))
    results = model.classify(img)

    assert len(results) > 0
    assert results[0]["label"] == "Bird A"
    assert results[0]["score"] == pytest.approx(0.8)


def test_model_instance_quantizes_int8_input_and_dequantizes_int8_output():
    model = ModelInstance(
        "test",
        "model.tflite",
        "labels.txt",
        preprocessing={"normalization": "uint8"},
    )
    interpreter = MagicMock()
    interpreter.get_tensor.return_value = np.array([[-128, 127]], dtype=np.int8)
    model.interpreter = interpreter
    model.loaded = True
    model.labels = ["Bird A", "Bird B"]
    model.input_details = [
        {
            "shape": [1, 1, 1, 3],
            "dtype": np.int8,
            "index": 0,
            "quantization_parameters": {
                "scales": np.array([1.0], dtype=np.float32),
                "zero_points": np.array([-128], dtype=np.int32),
            },
        }
    ]
    model.output_details = [
        {
            "dtype": np.int8,
            "index": 0,
            "quantization_parameters": {
                "scales": np.array([1.0 / 255.0], dtype=np.float32),
                "zero_points": np.array([-128], dtype=np.int32),
            },
        }
    ]

    results = model.classify(Image.new("RGB", (1, 1), color=(0, 128, 255)))

    input_payload = interpreter.set_tensor.call_args.args[1]
    assert input_payload.dtype == np.int8
    assert input_payload.tolist() == [[[[-128, 0, 127]]]]
    assert results[0]["label"] == "Bird B"
    assert results[0]["score"] == pytest.approx(1.0)


def test_a_uint8_model_gets_its_pixels_unchanged_whatever_its_input_quantization():
    """The bundled MobileNet (Coral, uint8 in, scale 1/128, zero point 128) consumes raw RGB bytes.

    Quantizing the pixels again with that scale sent 128 * x + 128, so every pixel above 0 saturated
    at 255 and the model saw a white image: it named almost everything American White Pelican and
    scored 0.3% top-1 in a model evaluation.
    """
    model = ModelInstance("test", "model.tflite", "labels.txt", preprocessing={"normalization": "uint8"})
    interpreter = MagicMock()
    interpreter.get_tensor.return_value = np.array([[0, 255]], dtype=np.uint8)
    model.interpreter = interpreter
    model.loaded = True
    model.labels = ["Bird A", "Bird B"]
    model.input_details = [
        {
            "shape": [1, 1, 1, 3],
            "dtype": np.uint8,
            "index": 0,
            "quantization_parameters": {
                "scales": np.array([0.0078125], dtype=np.float32),
                "zero_points": np.array([128], dtype=np.int32),
            },
        }
    ]
    model.output_details = [
        {
            "dtype": np.uint8,
            "index": 0,
            "quantization_parameters": {
                "scales": np.array([1.0 / 256.0], dtype=np.float32),
                "zero_points": np.array([0], dtype=np.int32),
            },
        }
    ]

    model.classify(Image.new("RGB", (1, 1), color=(0, 128, 255)))

    input_payload = interpreter.set_tensor.call_args.args[1]
    assert input_payload.dtype == np.uint8
    assert input_payload.tolist() == [[[[0, 128, 255]]]]


def test_model_instance_rejects_int8_input_without_quantization_metadata():
    model = ModelInstance("test", "model.tflite", "labels.txt")
    model.interpreter = MagicMock()
    model.loaded = True
    model.input_details = [
        {
            "shape": [1, 1, 1, 3],
            "dtype": np.int8,
            "index": 0,
            "quantization_parameters": {},
        }
    ]
    model.output_details = [{"dtype": np.float32, "index": 0}]

    with pytest.raises(InvalidInferenceOutputError, match="missing valid quantization metadata"):
        model.classify_raw(Image.new("RGB", (1, 1), color="white"))


def test_onnx_model_instance_aggregates_grouped_nabirds_species_scores():
    model = ONNXModelInstance("test", "model.onnx", "labels.txt", input_size=224)
    model.loaded = True
    model.labels = [
        "American Goldfinch (Female/Nonbreeding Male)",
        "American Goldfinch (Male)",
        "House Sparrow (Female/Juvenile)",
    ]
    model.label_grouping = {"strategy": "strip_trailing_parenthetical"}
    model._preprocess = MagicMock(return_value=np.zeros((1, 3, 224, 224), dtype=np.float32))

    mock_session = MagicMock()
    mock_session.get_inputs.return_value = [types.SimpleNamespace(name="input")]
    mock_session.run.return_value = [np.array([[np.log(0.4), np.log(0.35), np.log(0.25)]], dtype=np.float32)]
    model.session = mock_session

    results = model.classify(Image.new("RGB", (32, 32), color="white"), top_k=5)

    assert [item["label"] for item in results] == ["American Goldfinch", "House Sparrow"]
    assert results[0]["score"] == pytest.approx(0.75, rel=1e-3)
    assert results[1]["score"] == pytest.approx(0.25, rel=1e-3)


@pytest.mark.parametrize("method_name", ["classify", "classify_raw"])
def test_onnx_model_instance_surfaces_runtime_failure_for_provider_recovery(method_name):
    model = ONNXModelInstance(
        "test",
        "model.onnx",
        "labels.txt",
        input_size=224,
        ort_providers=["CUDAExecutionProvider", "CPUExecutionProvider"],
    )
    model.loaded = True
    model.labels = ["Robin", "Sparrow"]
    model._preprocess = MagicMock(return_value=np.zeros((1, 3, 224, 224), dtype=np.float32))
    model.session = MagicMock()
    model.session.get_inputs.return_value = [types.SimpleNamespace(name="input")]
    model.session.run.side_effect = RuntimeError("CUDA execution provider failed")

    with pytest.raises(InvalidInferenceOutputError) as exc:
        getattr(model, method_name)(Image.new("RGB", (32, 32), color="white"))

    assert exc.value.backend == "onnxruntime"
    assert exc.value.provider == "CUDAExecutionProvider"
    assert "CUDA execution provider failed" in exc.value.detail


@pytest.mark.parametrize("active_provider", ["CUDAExecutionProvider", "CPUExecutionProvider"])
def test_onnx_model_instance_preloads_cuda_and_guards_only_sessions_created_on_cuda(active_provider):
    model = ONNXModelInstance(
        "test",
        "model.onnx",
        "labels.txt",
        input_size=224,
        ort_providers=["CUDAExecutionProvider", "CPUExecutionProvider"],
    )

    mock_session_options = MagicMock()
    mock_session = MagicMock()
    mock_session.get_providers.return_value = [active_provider]

    with (
        patch("app.services.inference.runtimes.ONNX_AVAILABLE", True),
        patch("app.services.classifier_service.os.path.exists", return_value=True),
        patch("builtins.open", mock_open(read_data="Bird A\n")),
        patch("app.services.inference.runtimes.preload_onnxruntime_cuda_runtime_libraries") as mock_preload,
        patch("app.services.inference.runtimes.ort") as mock_ort,
    ):
        mock_ort.SessionOptions.return_value = mock_session_options
        mock_ort.GraphOptimizationLevel.ORT_ENABLE_ALL = "ALL"
        mock_ort.InferenceSession.return_value = mock_session

        success = model.load()

    assert success is True
    mock_preload.assert_called_once_with()
    mock_ort.InferenceSession.assert_called_once()
    assert model._session_primary_provider == active_provider
    if active_provider == "CUDAExecutionProvider":
        mock_session.disable_fallback.assert_called_once_with()
    else:
        mock_session.disable_fallback.assert_not_called()
    model.cleanup()
    assert model._session_primary_provider is None


def test_onnx_model_probe_reports_active_provider_and_output_summary():
    fake_input = MagicMock()
    fake_input.name = "input"
    fake_session = MagicMock()
    fake_session.get_inputs.return_value = [fake_input]
    fake_session.get_providers.return_value = ["CUDAExecutionProvider", "CPUExecutionProvider"]
    fake_session.run.return_value = [np.array([[0.1, 0.2, 0.3]], dtype=np.float32)]

    model = ONNXModelInstance(
        "bird",
        "/tmp/model.onnx",
        "/tmp/labels.txt",
        input_size=8,
        ort_providers=["CUDAExecutionProvider", "CPUExecutionProvider"],
    )
    model.loaded = True
    model.session = fake_session

    report = model.probe(Image.new("RGB", (8, 8), color="white"))

    assert report["status"] == "ok"
    assert report["provider"] == "CUDAExecutionProvider"
    assert report["active_providers"] == ["CUDAExecutionProvider", "CPUExecutionProvider"]
    assert report["output_summary"]["shape"] == [3]
    assert report["output_summary"]["finite_count"] == 3


def test_onnx_preprocess_letterbox_respects_configured_padding_color():
    model = ONNXModelInstance(
        "test",
        "model.onnx",
        "labels.txt",
        preprocessing={
            "resize_mode": "letterbox",
            "padding_color": [64, 64, 64],
            "mean": [0.0, 0.0, 0.0],
            "std": [1.0, 1.0, 1.0],
        },
        input_size=4,
    )

    image = Image.new("RGB", (8, 4), color=(255, 0, 0))
    arr = model._preprocess(image)[0].transpose(1, 2, 0)

    assert arr[0, 0, 0] == pytest.approx(64.0 / 255.0, abs=1e-3)
    assert arr[2, 2, 0] == pytest.approx(1.0, abs=1e-3)


def test_onnx_preprocess_swaps_channels_when_color_space_is_bgr():
    # Regression guard: previously `color_space: BGR` on a classifier was
    # silently ignored (only the crop-detector path honored it), so a
    # BGR-trained classifier would have received RGB pixels and produced
    # garbage predictions. The ONNX/OpenVINO preprocess paths must now honor
    # BGR by reversing the channel axis before normalization.
    model = ONNXModelInstance(
        "test",
        "model.onnx",
        "labels.txt",
        preprocessing={
            "color_space": "BGR",
            "resize_mode": "direct_resize",
            "mean": [0.0, 0.0, 0.0],
            "std": [1.0, 1.0, 1.0],
        },
        input_size=2,
    )

    # Pure red RGB pixel should arrive on the blue plane in BGR order.
    arr = model._preprocess(Image.new("RGB", (2, 2), color=(255, 0, 0)))

    # Layout is NCHW: arr[0, 0] is the first channel.
    assert arr[0, 0, 0, 0] == pytest.approx(0.0, abs=1e-3)  # R pixel not on channel 0
    assert arr[0, 2, 0, 0] == pytest.approx(1.0, abs=1e-3)  # R pixel on channel 2 (B-slot in BGR)


def test_onnx_preprocess_ignores_invalid_non_rgb_color_space():
    model = ONNXModelInstance(
        "test",
        "model.onnx",
        "labels.txt",
        preprocessing={
            "color_space": "RGBA",
            "resize_mode": "direct_resize",
            "mean": [0.0, 0.0, 0.0],
            "std": [1.0, 1.0, 1.0],
        },
        input_size=4,
    )

    arr = model._preprocess(Image.new("RGB", (4, 4), color=(255, 0, 0)))

    assert arr.shape == (1, 3, 4, 4)


@pytest.mark.parametrize(
    "factory",
    [
        lambda preprocessing: ONNXModelInstance(
            "test",
            "model.onnx",
            "labels.txt",
            preprocessing=preprocessing,
            input_size=4,
        ),
        lambda preprocessing: OpenVINOModelInstance(
            "test",
            "model.onnx",
            "labels.txt",
            preprocessing=preprocessing,
            input_size=4,
            device_name="CPU",
            startup_self_test_enabled=False,
        ),
    ],
)
def test_model_preprocess_center_crop_removes_outer_edge_bands(factory):
    model = factory(
        {
            "resize_mode": "center_crop",
            "crop_pct": 1.0,
            "mean": [0.0, 0.0, 0.0],
            "std": [1.0, 1.0, 1.0],
        }
    )

    arr = model._preprocess(_make_three_band_image())[0].transpose(1, 2, 0)

    assert float(arr[:, 0, 0].mean()) > 0.8
    assert float(arr[:, 0, 1].mean()) < 0.2
    assert float(arr[:, 0, 2].mean()) < 0.2
    assert float(arr[:, -1, 0].mean()) > 0.8
    assert float(arr[:, -1, 1].mean()) < 0.2
    assert float(arr[:, -1, 2].mean()) < 0.2


@pytest.mark.parametrize("rounding", [None, "round", "floor"])
@pytest.mark.parametrize("size", [(137, 301), (301, 137)])
def test_center_crop_resize_rounding_is_explicit_and_preserves_existing_default(rounding, size):
    from app.services.inference.preprocessing import resize_with_preprocessing

    width, height = size
    pixels = np.random.default_rng(13).integers(0, 256, (height, width, 3), dtype=np.uint8)
    image = Image.fromarray(pixels)
    preprocessing = {"resize_mode": "center_crop", "interpolation": "bicubic", "crop_pct": 0.875}
    if rounding is not None:
        preprocessing["resize_rounding"] = rounding
    resize_long_edge = int(301 * 384 / 137) if rounding == "floor" else round(301 * 384 / 137)
    resized_size = (384, resize_long_edge) if width < height else (resize_long_edge, 384)
    expected = image.resize(resized_size, Image.Resampling.BICUBIC)
    left, top = (round((edge - 336) / 2) for edge in resized_size)
    expected = expected.crop((left, top, left + 336, top + 336))

    actual = resize_with_preprocessing(image, 336, preprocessing=preprocessing)

    np.testing.assert_array_equal(np.asarray(actual), np.asarray(expected))


@pytest.mark.parametrize(
    "factory",
    [
        lambda preprocessing: ONNXModelInstance(
            "test",
            "model.onnx",
            "labels.txt",
            preprocessing=preprocessing,
            input_size=4,
        ),
        lambda preprocessing: OpenVINOModelInstance(
            "test",
            "model.onnx",
            "labels.txt",
            preprocessing=preprocessing,
            input_size=4,
            device_name="CPU",
            startup_self_test_enabled=False,
        ),
    ],
)
def test_model_preprocess_direct_resize_preserves_full_frame_edges(factory):
    model = factory(
        {
            "resize_mode": "direct_resize",
            "mean": [0.0, 0.0, 0.0],
            "std": [1.0, 1.0, 1.0],
        }
    )

    arr = model._preprocess(_make_three_band_image())[0].transpose(1, 2, 0)

    assert float(arr[:, 0, 1].mean()) > 0.8
    assert float(arr[:, 0, 0].mean()) < 0.2
    assert float(arr[:, -1, 2].mean()) > 0.8
    assert float(arr[:, -1, 0].mean()) < 0.2


def test_safe_softmax_sanitizes_non_finite_logits():
    probs = safe_softmax(np.array([1.0, np.nan, 3.0], dtype=np.float32), context="test")

    assert probs.shape == (3,)
    assert np.isfinite(probs).all()
    assert probs[1] == pytest.approx(0.0)
    assert float(np.sum(probs)) == pytest.approx(1.0)


def test_safe_softmax_non_strict_mode_coerces_all_non_finite_logits(monkeypatch):
    original_value = settings.classification.strict_non_finite_output
    settings.classification.strict_non_finite_output = False

    try:
        probs = safe_softmax(np.array([np.nan, np.inf, -np.inf], dtype=np.float32), context="test")
    finally:
        settings.classification.strict_non_finite_output = original_value

    assert probs.shape == (3,)
    assert np.isfinite(probs).all()
    assert float(np.sum(probs)) == pytest.approx(1.0)


def test_classifier_supervisor_config_defaults():
    config = ClassificationSettings()

    # Inference does not share a process with the web service by default, and
    # unset worker counts follow the configured concurrency (#312).
    assert config.image_execution_mode == "subprocess"
    assert config.live_worker_count is None
    assert config.background_worker_count is None
    assert config.worker_heartbeat_timeout_seconds == pytest.approx(5.0)
    # A video analysis is a long native job, so its worker is judged on a longer silence.
    assert config.video_worker_heartbeat_timeout_seconds == pytest.approx(30.0)
    assert config.worker_hard_deadline_seconds == pytest.approx(35.0)
    assert config.background_worker_hard_deadline_seconds == pytest.approx(120.0)
    assert config.strict_non_finite_output is True
    assert config.worker_restart_window_seconds == pytest.approx(60.0)
    assert config.worker_restart_threshold == 3
    assert config.worker_breaker_cooldown_seconds == pytest.approx(60.0)
    assert config.live_event_stale_drop_seconds == pytest.approx(30.0)
    assert config.live_event_coalescing_enabled is True


@pytest.mark.asyncio
async def test_classifier_service_skips_main_bird_model_init_in_subprocess_mode():
    original_mode = settings.classification.image_execution_mode
    settings.classification.image_execution_mode = "subprocess"

    try:
        with patch.object(
            ClassifierService,
            "_init_bird_model",
            side_effect=AssertionError("main process should not eagerly load bird model"),
        ):
            service = ClassifierService(supervisor=MagicMock())
            assert "bird" not in service._models
            await service.shutdown()
    finally:
        settings.classification.image_execution_mode = original_mode


@pytest.mark.asyncio
async def test_classifier_startup_reports_unavailable_when_model_does_not_load():
    with (
        patch.object(ClassifierService, "_init_bird_model", return_value=None),
        patch.object(classifier_service_module.startup_status, "publish") as publish,
    ):
        service = ClassifierService()

    publish.assert_any_call("model_unavailable", 60)
    await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_status_distinguishes_configured_and_effective_model_ids():
    with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
        service = ClassifierService()

    with patch.object(
        service,
        "_resolve_active_bird_model_spec",
        return_value={
            "model_id": "mobilenet_v2_birds",
            "supported_inference_providers": ["cpu"],
        },
    ):
        status = service.get_status()

    assert status["effective_model_id"] == "mobilenet_v2_birds"
    assert "active_model_id" in status
    await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_status_names_the_effective_model_and_says_whether_its_file_exists(tmp_path):
    # Settings shows the model by the name its card carries, and must not call a model in use
    # when its weights are not on disk (the fallback path names a file that may be absent).
    with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
        service = ClassifierService()

    present = tmp_path / "model.tflite"
    present.write_bytes(b"weights")
    spec = {"model_id": "mobilenet_v2_birds", "supported_inference_providers": ["cpu"]}

    with patch.object(service, "_resolve_active_bird_model_spec", return_value={**spec, "model_path": str(present)}):
        status = service.get_status()
    assert status["effective_model_name"] == "MobileNet V2 (Fast)"
    assert status["active_model_installed"] is True

    missing = tmp_path / "absent" / "model.tflite"
    with patch.object(service, "_resolve_active_bird_model_spec", return_value={**spec, "model_path": str(missing)}):
        status = service.get_status()
    assert status["active_model_installed"] is False

    with patch.object(
        service,
        "_resolve_active_bird_model_spec",
        return_value={"model_id": "not-in-registry", "model_path": str(present)},
    ):
        status = service.get_status()
    assert status["effective_model_name"] is None
    await service.shutdown()


@pytest.mark.asyncio
async def test_status_reads_never_detect_acceleration_capabilities():
    caps = {
        "ort_available": False,
        "cuda_provider_installed": False,
        "cuda_hardware_available": False,
        "cuda_available": False,
        "openvino_available": True,
        "openvino_version": "2026.1",
        "openvino_import_path": "openvino.Core",
        "openvino_import_error": None,
        "openvino_probe_error": None,
        "openvino_gpu_probe_error": None,
        "intel_gpu_available": True,
        "intel_cpu_available": True,
        "openvino_devices": ["GPU", "CPU"],
        "dev_dri_present": True,
        "dev_dri_entries": ["renderD128"],
        "process_uid": 1000,
        "process_gid": 1000,
        "process_groups": [44],
    }

    with (
        patch.object(ClassifierService, "_init_bird_model", return_value=None),
        patch.object(
            classifier_service_module, "_detect_acceleration_capabilities", return_value=dict(caps)
        ) as mock_detect,
    ):
        service = ClassifierService()
        service.get_status()
        service.get_status()

        # Detected once, at construction. Reading status never detects.
        assert mock_detect.call_count == 1

        # Even with the reading past its TTL and the scheduler's grace, a status
        # read must not go and find out: detection spawns child processes and
        # this runs on the event loop, which stalled every concurrent request
        # behind it (#313).
        service._accel_caps_last_refreshed_monotonic = (
            (service._accel_caps_last_refreshed_monotonic or 0.0)
            - service._accel_caps_ttl_seconds
            - classifier_service_module.ACCEL_CAPS_STALE_GRACE_SECONDS
            - 1.0
        )
        status = service.get_status()

        assert mock_detect.call_count == 1
        assert status["accel_caps_stale"] is True, "a stale reading is reported as stale, not refreshed"

        # The scheduler refreshes it instead, off the request path.
        await service.refresh_accel_caps_off_request_path()

        assert mock_detect.call_count == 2
        assert service.get_status()["accel_caps_stale"] is False
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_routes_live_requests_through_supervisor(mock_tflite, mock_os_path_exists):
    original_mode = settings.classification.image_execution_mode
    settings.classification.image_execution_mode = "subprocess"

    class _FakeSupervisor:
        def __init__(self):
            self.calls = []

        async def classify(self, **kwargs):
            self.calls.append(kwargs)
            return [{"label": "Robin", "score": 0.97}]

        def get_metrics(self):
            return {
                "live": {"workers": 2, "restarts": 0, "last_exit_reason": None},
                "background": {"workers": 1, "restarts": 0, "last_exit_reason": None},
                "late_results_ignored": 0,
            }

    supervisor = _FakeSupervisor()

    try:
        with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
            service = ClassifierService(supervisor=supervisor)
            with patch.object(ClassifierService, "classify", side_effect=AssertionError("should use supervisor")):
                img = Image.new("RGB", (32, 32), color="red")
                results = await service.classify_async_live(img, camera_name="front", model_id="default")

            assert results[0]["label"] == "Robin"
            assert supervisor.calls[0]["priority"] == "live"
            assert supervisor.calls[0]["camera_name"] == "front"
            await service.shutdown()
    finally:
        settings.classification.image_execution_mode = original_mode


@pytest.mark.asyncio
async def test_classifier_service_routes_background_requests_through_supervisor(mock_tflite, mock_os_path_exists):
    original_mode = settings.classification.image_execution_mode
    settings.classification.image_execution_mode = "subprocess"

    class _FakeSupervisor:
        def __init__(self):
            self.calls = []

        async def classify(self, **kwargs):
            self.calls.append(kwargs)
            return [{"label": "Blackbird", "score": 0.83}]

        def get_metrics(self):
            return {
                "live": {"workers": 2, "restarts": 0, "last_exit_reason": None},
                "background": {"workers": 1, "restarts": 0, "last_exit_reason": None},
                "late_results_ignored": 0,
            }

    supervisor = _FakeSupervisor()

    try:
        with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
            service = ClassifierService(supervisor=supervisor)
            with patch.object(ClassifierService, "classify", side_effect=AssertionError("should use supervisor")):
                img = Image.new("RGB", (32, 32), color="blue")
                results = await service.classify_async_background(img, camera_name="garden", model_id="default")

            assert results[0]["label"] == "Blackbird"
            assert supervisor.calls[0]["priority"] == "background"
            assert supervisor.calls[0]["camera_name"] == "garden"
            await service.shutdown()
    finally:
        settings.classification.image_execution_mode = original_mode


@pytest.mark.asyncio
async def test_classifier_service_forwards_background_queue_timeout_override(mock_tflite, mock_os_path_exists):
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()
        service._image_execution_mode = "threadpool"
        service._run_coordinated_executor_inference = AsyncMock(return_value=[{"label": "Robin", "score": 0.9}])  # type: ignore[method-assign]

        img = Image.new("RGB", (32, 32), color="green")
        await service.classify_async_background(
            img,
            camera_name="garden",
            queue_timeout_seconds=3.5,
        )

        assert service._run_coordinated_executor_inference.await_args.kwargs["queue_timeout_seconds"] == 3.5
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_subprocess_live_queue_saturation_raises_fast(
    mock_tflite, mock_os_path_exists, monkeypatch
):
    original_mode = settings.classification.image_execution_mode
    original_toggle = settings.classification.personalized_rerank_enabled
    original_live_workers = settings.classification.live_worker_count
    settings.classification.image_execution_mode = "subprocess"
    settings.classification.personalized_rerank_enabled = False
    settings.classification.live_worker_count = 1
    monkeypatch.setattr(
        classifier_service_module,
        "CLASSIFIER_LIVE_IMAGE_ADMISSION_TIMEOUT_SECONDS",
        0.01,
        raising=False,
    )

    supervisor = _SingleSlotBlockingSupervisor()

    try:
        with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
            service = ClassifierService(supervisor=supervisor)
            img = Image.new("RGB", (32, 32), color="red")
            first_task = asyncio.create_task(service.classify_async_live(img, camera_name="front"))
            await asyncio.wait_for(supervisor.started.wait(), timeout=1.0)

            with pytest.raises(LiveImageClassificationOverloadedError, match="classify_snapshot_overloaded"):
                await asyncio.wait_for(service.classify_async_live(img, camera_name="front"), timeout=0.2)

            supervisor.release.set()
            assert (await first_task)[0]["label"] == "Robin"
            await service.shutdown()
    finally:
        settings.classification.image_execution_mode = original_mode
        settings.classification.personalized_rerank_enabled = original_toggle
        settings.classification.live_worker_count = original_live_workers


@pytest.mark.asyncio
async def test_classifier_service_subprocess_status_tracks_live_in_flight_requests(mock_tflite, mock_os_path_exists):
    original_mode = settings.classification.image_execution_mode
    original_toggle = settings.classification.personalized_rerank_enabled
    settings.classification.image_execution_mode = "subprocess"
    settings.classification.personalized_rerank_enabled = False
    supervisor = _SingleSlotBlockingSupervisor()

    try:
        with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
            service = ClassifierService(supervisor=supervisor)
            img = Image.new("RGB", (32, 32), color="green")
            task = asyncio.create_task(service.classify_async_live(img, camera_name="front"))
            await asyncio.wait_for(supervisor.started.wait(), timeout=1.0)

            assert service.get_status()["live_image_in_flight"] == 1

            supervisor.release.set()
            assert (await task)[0]["label"] == "Robin"
            assert service.get_status()["live_image_in_flight"] == 0
            await service.shutdown()
    finally:
        settings.classification.image_execution_mode = original_mode
        settings.classification.personalized_rerank_enabled = original_toggle


@pytest.mark.asyncio
async def test_classifier_service_subprocess_live_reclaims_stale_capacity_for_next_request(
    mock_tflite, mock_os_path_exists, monkeypatch
):
    import time
    from app.services import classification_admission as admission_module

    clock = [time.monotonic()]
    monkeypatch.setattr(admission_module, "time", types.SimpleNamespace(monotonic=lambda: clock[0], time=time.time))
    original_mode = settings.classification.image_execution_mode
    original_toggle = settings.classification.personalized_rerank_enabled
    original_live_workers = settings.classification.live_worker_count
    settings.classification.image_execution_mode = "subprocess"
    settings.classification.personalized_rerank_enabled = False
    settings.classification.live_worker_count = 1
    monkeypatch.setattr(
        classifier_service_module,
        "CLASSIFIER_LIVE_IMAGE_LEASE_TIMEOUT_SECONDS",
        60.0,
        raising=False,
    )

    supervisor = _SingleSlotBlockingSupervisor()

    try:
        with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
            service = ClassifierService(supervisor=supervisor)
            img = Image.new("RGB", (32, 32), color="yellow")
            first_task = asyncio.create_task(service.classify_async_live(img, camera_name="front"))
            await asyncio.wait_for(supervisor.started.wait(), timeout=1.0)

            # Expire the admitted lease after encoding reaches the worker, independent of host speed.
            clock[0] += 61.0
            with pytest.raises(ClassificationLeaseExpiredError):
                await asyncio.wait_for(first_task, timeout=2.0)

            results = await asyncio.wait_for(service.classify_async_live(img, camera_name="front"), timeout=2.0)

            assert results[0]["label"] == "Blackbird"
            assert supervisor.abort_calls
            await service.shutdown()
    finally:
        settings.classification.image_execution_mode = original_mode
        settings.classification.personalized_rerank_enabled = original_toggle
        settings.classification.live_worker_count = original_live_workers


@pytest.mark.asyncio
async def test_classifier_service_routes_video_requests_through_supervisor(mock_tflite, mock_os_path_exists):
    original_mode = settings.classification.image_execution_mode
    settings.classification.image_execution_mode = "subprocess"

    class _FakeSupervisor:
        def __init__(self):
            self.calls = []

        async def classify_video(self, **kwargs):
            self.calls.append(kwargs)
            callback = kwargs.get("progress_callback")
            if callback is not None:
                await callback(1, 3, 0.7, "Robin", None, 0, 3, "bird")
            return [{"label": "Robin", "score": 0.95, "index": 0}]

        def get_metrics(self):
            return {
                "live": {"workers": 2, "restarts": 0, "last_exit_reason": None, "last_runtime_recovery": None},
                "background": {"workers": 1, "restarts": 0, "last_exit_reason": None, "last_runtime_recovery": None},
                "video": {"workers": 1, "restarts": 0, "last_exit_reason": None, "last_runtime_recovery": None},
                "late_results_ignored": 0,
            }

    seen_progress: list[tuple[int, int, str]] = []

    async def _progress(*args):
        seen_progress.append((args[0], args[1], args[3]))

    supervisor = _FakeSupervisor()

    try:
        with (
            patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model),
            patch.object(ClassifierService, "classify_video", side_effect=AssertionError("should use supervisor")),
        ):
            service = ClassifierService(supervisor=supervisor)
            results = await service.classify_video_async(
                "/tmp/demo.mp4",
                max_frames=3,
                progress_callback=_progress,
                camera_name="front",
                model_id="default",
            )

            assert results[0]["label"] == "Robin"
            assert supervisor.calls[0]["video_path"] == "/tmp/demo.mp4"
            assert seen_progress == [(1, 3, "Robin")]
            await service.shutdown()
    finally:
        settings.classification.image_execution_mode = original_mode


@pytest.mark.asyncio
async def test_classifier_service_returns_diagnostics_separately_from_species_results(mock_tflite, mock_os_path_exists):
    class _DiagnosticSupervisor:
        async def classify_video(self, **_kwargs):
            return [
                {
                    "_video_diagnostics": {
                        "version": 1,
                        "outcome": "abstained",
                        "reason": "no_source_consensus",
                    }
                }
            ]

    captured: list[dict] = []
    with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
        service = ClassifierService(supervisor=_DiagnosticSupervisor())
        results = await service.classify_video_async(
            "/tmp/demo.mp4",
            max_frames=3,
            diagnostics_callback=lambda payload: captured.append(payload),
        )

        assert results == []
        assert captured == [
            {
                "version": 1,
                "outcome": "abstained",
                "reason": "no_source_consensus",
            }
        ]
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_aborts_isolated_video_worker_when_request_is_cancelled(
    mock_tflite,
    mock_os_path_exists,
):
    original_mode = settings.classification.image_execution_mode
    settings.classification.image_execution_mode = "in_process"

    class _BlockingVideoSupervisor:
        def __init__(self):
            self.started = asyncio.Event()
            self.abort_calls = []

        async def classify_video(self, **_kwargs):
            self.started.set()
            await asyncio.Event().wait()

        async def abort_request(self, **kwargs):
            self.abort_calls.append(dict(kwargs))
            return True

    supervisor = _BlockingVideoSupervisor()
    try:
        with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
            service = ClassifierService(supervisor=supervisor)
            task = asyncio.create_task(
                service.classify_video_async(
                    "/tmp/demo.mp4",
                    max_frames=3,
                    camera_name="front",
                )
            )
            await asyncio.wait_for(supervisor.started.wait(), timeout=1.0)

            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

            assert len(supervisor.abort_calls) == 1
            assert supervisor.abort_calls[0]["priority"] == "video"
            assert supervisor.abort_calls[0]["reason"] == "video_request_cancelled"
            assert supervisor.abort_calls[0]["lease_token"] == 1
            assert supervisor.abort_calls[0]["work_id"].startswith("video-")
            await service.shutdown()
    finally:
        settings.classification.image_execution_mode = original_mode


@pytest.mark.asyncio
async def test_classifier_service_forwards_video_input_context_through_supervisor(mock_tflite, mock_os_path_exists):
    original_mode = settings.classification.image_execution_mode
    settings.classification.image_execution_mode = "subprocess"

    class _FakeSupervisor:
        def __init__(self):
            self.calls = []

        async def classify_video(self, **kwargs):
            self.calls.append(kwargs)
            return [{"label": "Robin", "score": 0.95, "index": 0}]

        def get_metrics(self):
            return {
                "live": {"workers": 1, "restarts": 0, "last_exit_reason": None, "last_runtime_recovery": None},
                "background": {"workers": 1, "restarts": 0, "last_exit_reason": None, "last_runtime_recovery": None},
                "video": {"workers": 1, "restarts": 0, "last_exit_reason": None, "last_runtime_recovery": None},
                "late_results_ignored": 0,
            }

    supervisor = _FakeSupervisor()

    try:
        with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
            service = ClassifierService(supervisor=supervisor)
            results = await service.classify_video_async(
                "/tmp/demo.mp4",
                max_frames=3,
                camera_name="front",
                input_context={"is_cropped": False, "event_id": "evt-video"},
            )

            assert results[0]["label"] == "Robin"
            assert supervisor.calls[0]["input_context"]["is_cropped"] is False
            assert supervisor.calls[0]["input_context"]["event_id"] == "evt-video"
            await service.shutdown()
    finally:
        settings.classification.image_execution_mode = original_mode


@pytest.mark.asyncio
async def test_classifier_service_uses_extended_video_deadline_for_supervisor_workers(mock_tflite, mock_os_path_exists):
    original_mode = settings.classification.image_execution_mode
    original_worker_deadline = settings.classification.worker_hard_deadline_seconds
    original_background_worker_deadline = settings.classification.background_worker_hard_deadline_seconds
    original_video_timeout = settings.classification.video_classification_timeout_seconds
    settings.classification.image_execution_mode = "subprocess"
    settings.classification.worker_hard_deadline_seconds = 35.0
    settings.classification.background_worker_hard_deadline_seconds = 120.0
    settings.classification.video_classification_timeout_seconds = 180

    try:
        with (
            patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model),
            patch("app.services.classifier_service.ClassifierSupervisor") as mock_supervisor,
        ):
            service = ClassifierService()

            kwargs = mock_supervisor.call_args.kwargs
            assert kwargs["hard_deadline_seconds"] == 35.0
            assert kwargs["background_hard_deadline_seconds"] == 120.0
            assert kwargs["video_hard_deadline_seconds"] > 180.0
            assert kwargs["video_hard_deadline_seconds"] > kwargs["hard_deadline_seconds"]
            await service.shutdown()
    finally:
        settings.classification.image_execution_mode = original_mode
        settings.classification.worker_hard_deadline_seconds = original_worker_deadline
        settings.classification.background_worker_hard_deadline_seconds = original_background_worker_deadline
        settings.classification.video_classification_timeout_seconds = original_video_timeout


@pytest.mark.asyncio
async def test_classifier_service_can_propagate_supervisor_video_failure_reason(mock_tflite, mock_os_path_exists):
    original_mode = settings.classification.image_execution_mode
    settings.classification.image_execution_mode = "subprocess"

    class _FakeSupervisor:
        async def classify_video(self, **_kwargs):
            raise ClassifierWorkerDeadlineExceededError("worker hard deadline exceeded")

    try:
        with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
            service = ClassifierService(supervisor=_FakeSupervisor())
            with pytest.raises(VideoClassificationWorkerError, match="video_worker_deadline_exceeded") as excinfo:
                await service.classify_video_async(
                    "/tmp/demo.mp4",
                    max_frames=3,
                    camera_name="front",
                    propagate_worker_failure=True,
                )

            assert excinfo.value.reason_code == "video_worker_deadline_exceeded"
            await service.shutdown()
    finally:
        settings.classification.image_execution_mode = original_mode


@pytest.mark.asyncio
async def test_classifier_service_circuit_open_falls_back_to_in_process(mock_tflite, mock_os_path_exists):
    """An open circuit means the workers keep dying; dropping every detection
    until someone notices is worse than classifying in-process and saying so."""
    original_mode = settings.classification.image_execution_mode
    settings.classification.image_execution_mode = "subprocess"

    class _FakeSupervisor:
        async def classify(self, **_kwargs):
            raise ClassifierWorkerCircuitOpenError("live circuit open")

    sentinel = [{"display_name": "Robin", "score": 0.9, "index": 1}]
    try:
        with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
            service = ClassifierService(supervisor=_FakeSupervisor())
            service.classify = lambda image, camera_name=None, model_id=None, input_context=None: sentinel
            img = Image.new("RGB", (16, 16), color="green")
            results = await service.classify_async_live(img, camera_name="front")
            assert results == sentinel
            assert service.get_worker_fallback_status()["active"] is True
            assert service.get_worker_fallback_status()["reason"] == "circuit_open"
            await service.shutdown()
    finally:
        settings.classification.image_execution_mode = original_mode


@pytest.mark.asyncio
async def test_classifier_service_maps_supervisor_heartbeat_timeout_to_live_lease_expiry(
    mock_tflite, mock_os_path_exists
):
    original_mode = settings.classification.image_execution_mode
    settings.classification.image_execution_mode = "subprocess"

    class _FakeSupervisor:
        async def classify(self, **_kwargs):
            raise ClassifierWorkerHeartbeatTimeoutError("worker heartbeat timed out")

    try:
        with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
            service = ClassifierService(supervisor=_FakeSupervisor())
            img = Image.new("RGB", (16, 16), color="yellow")
            with pytest.raises(ClassificationLeaseExpiredError):
                await service.classify_async_live(img, camera_name="front")
            await service.shutdown()
    finally:
        settings.classification.image_execution_mode = original_mode


@pytest.mark.asyncio
async def test_classifier_service_classifies_in_process_when_live_workers_never_become_ready(
    mock_tflite, mock_os_path_exists
):
    """A pool killed mid-model-load used to drop every live detection as
    worker-unavailable. It now classifies in this process and says why."""
    original_mode = settings.classification.image_execution_mode
    settings.classification.image_execution_mode = "subprocess"

    class _FakeSupervisor:
        async def classify(self, **_kwargs):
            raise ClassifierWorkerStartupTimeoutError("worker startup timed out")

    def _load_fallback_model(self):
        self._models["bird"] = _FallbackReadyModel([{"label": "Robin", "score": 0.9, "index": 0}])

    try:
        with patch.object(ClassifierService, "_init_bird_model", new=_load_fallback_model):
            service = ClassifierService(supervisor=_FakeSupervisor())
            img = Image.new("RGB", (16, 16), color="orange")
            results = await service.classify_async_live(img, camera_name="front")
            assert results and results[0]["label"] == "Robin"
            fallback = service.get_worker_fallback_status()
            assert fallback["active"] is True
            assert fallback["reason"] == "worker_startup_timeout"
            await service.shutdown()
    finally:
        settings.classification.image_execution_mode = original_mode


@pytest.mark.asyncio
async def test_classifier_service_keeps_the_startup_timeout_error_when_no_fallback_model_can_load(
    mock_tflite, mock_os_path_exists
):
    """When the workers never start and this process cannot load a model either,
    the caller still gets the specific startup-timeout code, not a generic one."""
    original_mode = settings.classification.image_execution_mode
    settings.classification.image_execution_mode = "subprocess"

    class _FakeSupervisor:
        async def classify(self, **_kwargs):
            raise ClassifierWorkerStartupTimeoutError("worker startup timed out")

    def _cannot_load(self):
        raise RuntimeError("no model files on this host")

    try:
        with patch.object(ClassifierService, "_init_bird_model", new=_cannot_load):
            service = ClassifierService(supervisor=_FakeSupervisor())
            img = Image.new("RGB", (16, 16), color="purple")
            with pytest.raises(
                BackgroundImageClassificationUnavailableError, match="background_image_worker_startup_timeout"
            ):
                await service.classify_async_background(img, camera_name="garden")
            assert service.get_worker_fallback_status()["active"] is False
            await service.shutdown()
    finally:
        settings.classification.image_execution_mode = original_mode


@pytest.mark.asyncio
async def test_classifier_service_maps_supervisor_exit_during_send_to_background_unavailable(
    mock_tflite, mock_os_path_exists
):
    original_mode = settings.classification.image_execution_mode
    settings.classification.image_execution_mode = "subprocess"

    class _FakeSupervisor:
        async def classify(self, **_kwargs):
            raise ClassifierWorkerExitedError("worker send failed: ConnectionResetError")

    try:
        with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
            service = ClassifierService(supervisor=_FakeSupervisor())
            img = Image.new("RGB", (16, 16), color="purple")
            with pytest.raises(
                BackgroundImageClassificationUnavailableError, match="background_image_worker_unavailable"
            ):
                await service.classify_async_background(img, camera_name="garden")
            await service.shutdown()
    finally:
        settings.classification.image_execution_mode = original_mode


@pytest.mark.asyncio
async def test_classifier_service_init(mock_tflite, mock_os_path_exists):
    with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
        service = ClassifierService()
        assert "bird" in service._models
        assert service.model_loaded is True
        await service.shutdown()


@pytest.mark.asyncio
async def test_init_bird_model_falls_through_when_runtime_fallback_load_fails(monkeypatch):
    spec = {
        "model_path": "/tmp/bird.onnx",
        "labels_path": "/tmp/labels.txt",
        "input_size": 224,
        "preprocessing": {},
        "runtime": "onnx",
        "supported_inference_providers": ["intel_gpu", "intel_cpu", "cpu"],
    }

    openvino_model = MagicMock(model_path="", labels_path="")
    openvino_model.load.return_value = False
    openvino_model.error = "openvino compile failed"

    onnx_fallback_model = MagicMock(model_path="", labels_path="")
    onnx_fallback_model.load.return_value = False
    onnx_fallback_model.error = "onnx fallback failed"

    tflite_fallback_model = MagicMock(model_path="", labels_path="")
    tflite_fallback_model.loaded = True
    tflite_fallback_model.error = None
    tflite_fallback_model.labels = []

    def _fake_refresh(self, *, force=False):
        caps = {
            "openvino_available": True,
            "ort_available": True,
            "intel_cpu_available": True,
            "intel_gpu_available": True,
        }
        self._accel_caps = caps
        return caps

    def _fake_build(self, _spec, *, backend, provider):
        if backend == "tflite":
            return tflite_fallback_model
        raise AssertionError(f"unexpected backend fallback: {backend}/{provider}")

    monkeypatch.setattr(
        classifier_service_module,
        "resolve_inference_selection",
        lambda *_args, **_kwargs: InferenceSelection(
            requested_provider="auto",
            backend="openvino",
            active_provider="intel_gpu",
            openvino_device="GPU",
            fallback_reason=None,
        ),
    )
    monkeypatch.setattr(classifier_service_module, "OpenVINOModelInstance", lambda *args, **kwargs: openvino_model)
    monkeypatch.setattr(classifier_service_module, "ONNXModelInstance", lambda *args, **kwargs: onnx_fallback_model)

    with (
        patch.object(ClassifierService, "_resolve_active_bird_model_spec", return_value=spec),
        patch.object(ClassifierService, "_refresh_accel_caps", _fake_refresh),
        patch.object(ClassifierService, "_build_bird_model_for_backend", _fake_build),
    ):
        service = ClassifierService()

    try:
        assert service._models["bird"] is tflite_fallback_model
        assert service.model_loaded is True
        assert service._inference_backend == "tflite"
        openvino_model.load.assert_called_once()
        onnx_fallback_model.load.assert_called_once()
    finally:
        await service.shutdown()


@pytest.mark.asyncio
async def test_init_bird_model_surfaces_model_config_provider_warning_in_status():
    spec = {
        "model_path": "/tmp/bird.tflite",
        "labels_path": "/tmp/labels.txt",
        "input_size": 224,
        "preprocessing": {},
        "runtime": "tflite",
        "supported_inference_providers": ["cpu"],
        "model_config_warnings": [
            "Installed model_config.json advertised providers no longer supported by the current registry and they were ignored: intel_gpu"
        ],
    }

    bird_model = MagicMock(model_path="", labels_path="")
    bird_model.loaded = True
    bird_model.error = None
    bird_model.labels = []

    with (
        patch.object(ClassifierService, "_resolve_active_bird_model_spec", return_value=spec),
        patch.object(ClassifierService, "_build_bird_model_for_backend", return_value=bird_model),
    ):
        service = ClassifierService()

    try:
        status = service.get_status()
        assert status["fallback_reason"] is None
        assert status["model_config_warnings"] == [
            "Installed model_config.json advertised providers no longer supported by the current registry and they were ignored: intel_gpu"
        ]
    finally:
        await service.shutdown()


def test_host_validated_provider_policy_is_authoritative_without_widening_unreviewed_providers(monkeypatch):
    provider_warning = (
        "Installed model_config.json advertised providers no longer supported by the current "
        "registry and they were ignored: intel_gpu"
    )
    unrelated_warning = "Installed model config has an unrelated problem"
    spec = {
        "supported_inference_providers": ["cpu", "intel_cpu"],
        "model_config_warnings": [provider_warning, unrelated_warning],
        "model_config_provider_warnings": [provider_warning],
        "model_config_registry_unsupported_providers": ["intel_gpu"],
    }
    monkeypatch.setattr(
        classifier_service_module,
        "_host_validated_providers",
        lambda model_id, **_kwargs: ["intel_cpu", "intel_gpu"] if model_id == "eva02_large_inat21" else [],
    )

    resolved = classifier_service_module._apply_host_validated_provider_policy(
        spec,
        model_id="eva02_large_inat21",
    )

    assert resolved["supported_inference_providers"] == ["intel_cpu"]
    assert resolved["model_config_warnings"] == [provider_warning, unrelated_warning]
    assert resolved["host_added_inference_providers"] == []
    assert resolved["host_validated_inference_providers"] == ["intel_cpu"]


def test_live_classifier_ignores_validation_from_another_image_flavor(tmp_path, monkeypatch):
    eligibility = {
        "schema_version": 2,
        "generated_at": "2026-07-21T00:00:00Z",
        "models": {"small_birds": ["cpu"]},
        "model_image_flavors": {"small_birds": "intel"},
    }
    (tmp_path / "device_eligibility.json").write_text(json.dumps(eligibility), encoding="utf-8")
    monkeypatch.setenv("YAWAMF_EVAL_RUNS_DIR", str(tmp_path))
    monkeypatch.setenv("YAWAMF_IMAGE_FLAVOR", "cuda")

    assert classifier_service_module._host_validated_providers("small_birds") == []
    assert classifier_service_module._host_device_eligibility_summary()["model_count"] == 0


@pytest.mark.asyncio
async def test_init_bird_model_refuses_slow_openvino_gpu_runtime_and_exposes_benchmark(monkeypatch):
    spec = {
        "model_path": "/tmp/bird.onnx",
        "labels_path": "/tmp/labels.txt",
        "input_size": 224,
        "preprocessing": {},
        "runtime": "onnx",
        "supported_inference_providers": ["intel_gpu", "intel_cpu", "cpu"],
    }

    gpu_model = MagicMock(model_path="", labels_path="")
    gpu_model.load.return_value = True
    gpu_model.error = None
    gpu_model.labels = []
    gpu_model.get_status.return_value = {"loaded": True, "runtime": "openvino", "device": "GPU"}

    cpu_fallback = MagicMock(model_path="", labels_path="")
    cpu_fallback.load.return_value = True
    cpu_fallback.error = None
    cpu_fallback.labels = []
    cpu_fallback.get_status.return_value = {"loaded": True, "runtime": "onnx"}

    def _fake_refresh(self, *, force=False):
        caps = {
            "openvino_available": True,
            "ort_available": True,
            "intel_cpu_available": True,
            "intel_gpu_available": True,
        }
        self._accel_caps = caps
        return caps

    monkeypatch.setattr(
        classifier_service_module,
        "resolve_inference_selection",
        lambda *_args, **_kwargs: InferenceSelection(
            requested_provider="auto",
            backend="openvino",
            active_provider="intel_gpu",
            openvino_device="GPU",
            fallback_reason=None,
        ),
    )
    monkeypatch.setattr(classifier_service_module, "OpenVINOModelInstance", lambda *args, **kwargs: gpu_model)
    monkeypatch.setattr(classifier_service_module, "ONNXModelInstance", lambda *args, **kwargs: cpu_fallback)

    benchmark = {
        "status": "failed",
        "should_mount": False,
        "device": "GPU",
        "provider": "intel_gpu",
        "gpu_latency_seconds": 1.2,
        "cpu_latency_seconds": 0.1,
        "ratio": 12.0,
        "max_ratio": 5.0,
        "reason": "gpu_latency_ratio_exceeded",
    }

    with (
        patch.object(ClassifierService, "_resolve_active_bird_model_spec", return_value=spec),
        patch.object(ClassifierService, "_refresh_accel_caps", _fake_refresh),
        patch.object(ClassifierService, "_benchmark_runtime_candidate_against_cpu", return_value=benchmark),
    ):
        service = ClassifierService()

    try:
        assert service._models["bird"] is cpu_fallback
        assert service._inference_backend == "onnxruntime"
        assert service._active_inference_provider == "cpu"
        assert "runtime benchmark refused OpenVINO GPU" in service._inference_fallback_reason
        assert service._openvino_model_compile_ok is False
        assert "runtime benchmark refused OpenVINO GPU" in service._openvino_model_compile_error

        status = service.get_status()
        diagnostics = status["runtime_benchmarks"]["openvino/intel_gpu"]
        assert diagnostics["status"] == "failed"
        assert diagnostics["ratio"] == 12.0
        assert status["openvino_runtime"]["runtime_benchmarks"] == status["runtime_benchmarks"]

        health = service.check_health()
        assert health["runtime_benchmarks"]["openvino/intel_gpu"]["status"] == "failed"
    finally:
        await service.shutdown()


@pytest.mark.asyncio
async def test_init_bird_model_mounts_openvino_gpu_when_runtime_benchmark_passes(monkeypatch):
    spec = {
        "model_path": "/tmp/bird.onnx",
        "labels_path": "/tmp/labels.txt",
        "input_size": 224,
        "preprocessing": {},
        "runtime": "onnx",
        "supported_inference_providers": ["intel_gpu", "intel_cpu", "cpu"],
    }

    gpu_model = MagicMock(model_path="", labels_path="")
    gpu_model.load.return_value = True
    gpu_model.error = None
    gpu_model.labels = []
    gpu_model.get_status.return_value = {"loaded": True, "runtime": "openvino", "device": "GPU"}

    def _fake_refresh(self, *, force=False):
        caps = {
            "openvino_available": True,
            "ort_available": True,
            "intel_cpu_available": True,
            "intel_gpu_available": True,
        }
        self._accel_caps = caps
        return caps

    monkeypatch.setattr(
        classifier_service_module,
        "resolve_inference_selection",
        lambda *_args, **_kwargs: InferenceSelection(
            requested_provider="auto",
            backend="openvino",
            active_provider="intel_gpu",
            openvino_device="GPU",
            fallback_reason=None,
        ),
    )
    monkeypatch.setattr(classifier_service_module, "OpenVINOModelInstance", lambda *args, **kwargs: gpu_model)

    benchmark = {
        "status": "passed",
        "should_mount": True,
        "device": "GPU",
        "provider": "intel_gpu",
        "gpu_latency_seconds": 0.12,
        "cpu_latency_seconds": 0.1,
        "ratio": 1.2,
        "max_ratio": 5.0,
    }

    with (
        patch.object(ClassifierService, "_resolve_active_bird_model_spec", return_value=spec),
        patch.object(ClassifierService, "_refresh_accel_caps", _fake_refresh),
        patch.object(ClassifierService, "_benchmark_runtime_candidate_against_cpu", return_value=benchmark),
    ):
        service = ClassifierService()

    try:
        assert service._models["bird"] is gpu_model
        assert service._inference_backend == "openvino"
        assert service._active_inference_provider == "intel_gpu"
        assert service._openvino_model_compile_ok is True
        assert service.get_status()["runtime_benchmarks"]["openvino/intel_gpu"]["status"] == "passed"
    finally:
        await service.shutdown()


@pytest.mark.asyncio
async def test_init_bird_model_refuses_slow_onnxruntime_cuda_and_exposes_benchmark(monkeypatch):
    spec = {
        "model_path": "/tmp/bird.onnx",
        "labels_path": "/tmp/labels.txt",
        "input_size": 224,
        "preprocessing": {},
        "runtime": "onnx",
        "supported_inference_providers": ["cuda", "cpu"],
    }

    cuda_model = MagicMock(model_path="", labels_path="")
    cuda_model.load.return_value = True
    cuda_model.error = None
    cuda_model.labels = []
    cuda_model.session.get_providers.return_value = ["CUDAExecutionProvider", "CPUExecutionProvider"]
    cuda_model.get_status.return_value = {"loaded": True, "runtime": "onnx"}

    cpu_fallback = MagicMock(model_path="", labels_path="")
    cpu_fallback.load.return_value = True
    cpu_fallback.error = None
    cpu_fallback.labels = []
    cpu_fallback.get_status.return_value = {"loaded": True, "runtime": "onnx"}

    def _fake_refresh(self, *, force=False):
        caps = {
            "openvino_available": False,
            "ort_available": True,
            "cuda_available": True,
            "cuda_provider_installed": True,
            "cuda_hardware_available": True,
        }
        self._accel_caps = caps
        return caps

    def _fake_onnx_model(*args, **kwargs):
        providers = list(kwargs.get("ort_providers") or [])
        return cuda_model if "CUDAExecutionProvider" in providers else cpu_fallback

    monkeypatch.setattr(
        classifier_service_module,
        "resolve_inference_selection",
        lambda *_args, **_kwargs: InferenceSelection(
            requested_provider="auto",
            backend="onnxruntime",
            active_provider="cuda",
            ort_providers=("CUDAExecutionProvider", "CPUExecutionProvider"),
            openvino_device=None,
            fallback_reason=None,
        ),
    )
    monkeypatch.setattr(classifier_service_module, "ONNXModelInstance", _fake_onnx_model)

    benchmark = {
        "status": "failed",
        "should_mount": False,
        "backend": "onnxruntime",
        "provider": "cuda",
        "gpu_latency_seconds": 1.0,
        "cpu_latency_seconds": 0.1,
        "ratio": 10.0,
        "max_ratio": 5.0,
        "reason": "accelerated_latency_ratio_exceeded",
    }

    with (
        patch.object(ClassifierService, "_resolve_active_bird_model_spec", return_value=spec),
        patch.object(ClassifierService, "_refresh_accel_caps", _fake_refresh),
        patch.object(ClassifierService, "_benchmark_runtime_candidate_against_cpu", return_value=benchmark),
    ):
        service = ClassifierService()

    try:
        assert service._models["bird"] is cpu_fallback
        assert service._inference_backend == "onnxruntime"
        assert service._active_inference_provider == "cpu"
        assert "runtime benchmark refused ONNX Runtime CUDA" in service._inference_fallback_reason
        diagnostics = service.get_status()["runtime_benchmarks"]["onnxruntime/cuda"]
        assert diagnostics["status"] == "failed"
        assert diagnostics["ratio"] == 10.0
    finally:
        await service.shutdown()


@pytest.mark.asyncio
async def test_init_bird_model_mounts_onnxruntime_cuda_when_runtime_benchmark_passes(monkeypatch):
    spec = {
        "model_path": "/tmp/bird.onnx",
        "labels_path": "/tmp/labels.txt",
        "input_size": 224,
        "preprocessing": {},
        "runtime": "onnx",
        "supported_inference_providers": ["cuda", "cpu"],
    }

    cuda_model = MagicMock(model_path="", labels_path="")
    cuda_model.load.return_value = True
    cuda_model.error = None
    cuda_model.labels = []
    cuda_model.session.get_providers.return_value = ["CUDAExecutionProvider", "CPUExecutionProvider"]
    cuda_model.get_status.return_value = {"loaded": True, "runtime": "onnx"}

    def _fake_refresh(self, *, force=False):
        caps = {
            "openvino_available": False,
            "ort_available": True,
            "cuda_available": True,
            "cuda_provider_installed": True,
            "cuda_hardware_available": True,
        }
        self._accel_caps = caps
        return caps

    monkeypatch.setattr(
        classifier_service_module,
        "resolve_inference_selection",
        lambda *_args, **_kwargs: InferenceSelection(
            requested_provider="auto",
            backend="onnxruntime",
            active_provider="cuda",
            ort_providers=("CUDAExecutionProvider", "CPUExecutionProvider"),
            openvino_device=None,
            fallback_reason=None,
        ),
    )
    monkeypatch.setattr(classifier_service_module, "ONNXModelInstance", lambda *args, **kwargs: cuda_model)

    benchmark = {
        "status": "passed",
        "should_mount": True,
        "backend": "onnxruntime",
        "provider": "cuda",
        "gpu_latency_seconds": 0.05,
        "cpu_latency_seconds": 0.1,
        "ratio": 0.5,
        "max_ratio": 5.0,
    }

    with (
        patch.object(ClassifierService, "_resolve_active_bird_model_spec", return_value=spec),
        patch.object(ClassifierService, "_refresh_accel_caps", _fake_refresh),
        patch.object(ClassifierService, "_benchmark_runtime_candidate_against_cpu", return_value=benchmark),
    ):
        service = ClassifierService()

    try:
        assert service._models["bird"] is cuda_model
        assert service._inference_backend == "onnxruntime"
        assert service._active_inference_provider == "cuda"
        assert service.get_status()["runtime_benchmarks"]["onnxruntime/cuda"]["status"] == "passed"
    finally:
        await service.shutdown()


@pytest.mark.asyncio
async def test_classify_video_normalizes_birder_taxonomy_labels(mock_tflite, mock_os_path_exists):
    class _FakeBirdModel:
        loaded = True
        labels = [
            "04853_Animalia_Chordata_Mammalia_Carnivora_Felidae_Panthera_tigris",
            "00004_Animalia_Arthropoda_Arachnida_Araneae_Agelenidae_Eratigena_duellica",
        ]

    class _FakeCapture:
        def __init__(self, _path):
            self._index = 0

        def isOpened(self):
            return True

        def get(self, prop):
            if prop == classifier_service_module.cv2.CAP_PROP_FRAME_COUNT:
                return 3
            if prop == classifier_service_module.cv2.CAP_PROP_FPS:
                return 2
            return 0

        def set(self, *_args):
            return True

        def read(self):
            if self._index >= 3:
                return False, None
            self._index += 1
            return True, np.zeros((16, 16, 3), dtype=np.uint8)

        def release(self):
            return None

    fake_model = _FakeBirdModel()
    seen_progress_labels = []

    with (
        patch.object(ClassifierService, "_init_bird_model", return_value=None),
        patch("app.services.classifier_service.cv2.VideoCapture", _FakeCapture),
        patch("app.services.classifier_service.cv2.cvtColor", side_effect=lambda frame, _code: frame),
        patch.object(
            ClassifierService, "_classify_raw_with_runtime_recovery", return_value=(np.array([0.91, 0.09]), fake_model)
        ),
    ):
        service = ClassifierService()
        service._models["bird"] = fake_model

        def _progress_callback(**kwargs):
            seen_progress_labels.append(kwargs.get("top_label"))

        results = service.classify_video("/tmp/demo.mp4", max_frames=3, progress_callback=_progress_callback)

    assert results[0]["label"] == "Panthera tigris"
    assert seen_progress_labels
    assert all(label == "Panthera tigris" for label in seen_progress_labels if label)
    await service.shutdown()


@pytest.mark.asyncio
async def test_classify_video_reports_degenerate_near_uniform_confidence(mock_tflite, mock_os_path_exists):
    class _FakeBirdModel:
        loaded = True
        labels = [f"Class {i}" for i in range(2)]

    fake_model = _FakeBirdModel()
    # Scores can clear the configured acceptance threshold while still being
    # suspiciously close to a uniform distribution across this small label set.
    fake_probs = np.full(2, 0.55, dtype=np.float32)
    fake_frame = np.zeros((32, 32, 3), dtype=np.uint8)

    with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
        service = ClassifierService()
        service._models["bird"] = fake_model
        service._active_inference_provider = "intel_gpu"
        service._inference_backend = "openvino"

        with (
            patch.object(service, "_classify_raw_with_runtime_recovery", return_value=(fake_probs, fake_model)),
            patch("cv2.VideoCapture") as mock_capture,
        ):
            capture = mock_capture.return_value
            capture.isOpened.return_value = True
            capture.get.side_effect = lambda prop: 20 if prop == 7 else 10  # 7 is cv2.CAP_PROP_FRAME_COUNT
            capture.set.return_value = True
            capture.read.return_value = (True, fake_frame)
            results = service.classify_video(
                "/tmp/fake.mp4",
                max_frames=5,
                input_context={"include_video_diagnostics": True},
            )

        assert len(results) == 1
        assert results[0]["_video_diagnostics"]["outcome"] == "abstained"
        assert results[0]["_video_diagnostics"]["reason"] == "degenerate_output"
        await service.shutdown()


@pytest.mark.asyncio
async def test_classify_video_ignores_unknown_frames_when_known_evidence_exists(
    mock_tflite, mock_os_path_exists, monkeypatch
):
    frames = [
        np.full((8, 8, 3), 32, dtype=np.uint8),
        np.full((8, 8, 3), 64, dtype=np.uint8),
        np.full((8, 8, 3), 96, dtype=np.uint8),
    ]
    frame_scores = [
        np.array([0.96, 0.03, 0.01], dtype=np.float32),
        np.array([0.04, 0.72, 0.24], dtype=np.float32),
        np.array([0.03, 0.61, 0.36], dtype=np.float32),
    ]

    class _FakeCapture:
        def __init__(self, _path):
            self._index = 0

        def isOpened(self):
            return True

        def get(self, prop):
            import cv2

            if prop == cv2.CAP_PROP_FRAME_COUNT:
                return len(frames)
            if prop == cv2.CAP_PROP_FPS:
                return 2
            return 0

        def set(self, _prop, value):
            self._index = int(value)

        def read(self):
            if 0 <= self._index < len(frames):
                frame = frames[self._index]
                self._index += 1
                return True, frame
            return False, None

        def release(self):
            return None

    calls = {"count": 0}

    def _fake_classify_raw(_image, input_context=None):
        idx = min(calls["count"], len(frame_scores) - 1)
        calls["count"] += 1
        return frame_scores[idx], service._models["bird"]

    with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
        service = ClassifierService()
        service._models["bird"] = MagicMock(
            model_path="", labels_path="", loaded=True, labels=["Unknown", "Robin", "Blue Jay"]
        )
        monkeypatch.setattr("cv2.VideoCapture", _FakeCapture)
        monkeypatch.setattr(service, "_classify_raw_with_runtime_recovery", _fake_classify_raw)

        results = service.classify_video(
            "/tmp/demo.mp4",
            max_frames=3,
            input_context={"include_video_diagnostics": True},
        )

        assert results[0]["label"] == "Robin"
        assert all(result.get("label") != "Unknown" for result in results)
        diagnostics = results[-1]["_video_diagnostics"]
        assert diagnostics["version"] == 3
        assert diagnostics["aggregation"] == "sparse_top_k_median"
        assert diagnostics["minimum_frame_separation_seconds"] == 0.25
        assert diagnostics["sources"]["full_frame"]["top_candidates"] == [
            {
                "label": "Robin",
                "supporting_frames": 2,
                "support_ratio": 1.0,
                "median_score": pytest.approx(0.665),
                "pooled_frames": 2,
            }
        ]
        assert diagnostics["sources"]["full_frame"]["independent_frames"] == 3
        assert diagnostics["sources"]["full_frame"]["confident_coverage_ratio"] == pytest.approx(2 / 3, abs=1e-4)
        assert diagnostics["sources"]["full_frame"]["top_observations"][0]["label"] == "Robin"
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_classify_async(mock_tflite, mock_os_path_exists):
    with (
        patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model),
        patch.object(ClassifierService, "classify") as mock_classify,
    ):
        mock_classify.return_value = [{"label": "Robin", "score": 0.9}]
        service = ClassifierService()

        img = Image.new("RGB", (100, 100))
        results = await service.classify_async(img)

        assert results[0]["label"] == "Robin"
        mock_classify.assert_called_once()
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_recovers_from_invalid_openvino_gpu_output(mock_tflite, mock_os_path_exists):
    class _BrokenOpenVINOModel:
        loaded = True
        error = None
        labels = []

        def __init__(self):
            self.cleanup_called = False

        def classify(self, _image):
            raise InvalidInferenceOutputError(
                backend="openvino",
                provider="intel_gpu",
                detail="bird inference produced no finite probabilities",
                diagnostics={
                    "output_summary": {
                        "nan_count": 10000,
                        "finite_count": 0,
                    },
                    "compile_properties": {
                        "INFERENCE_PRECISION_HINT": "f32",
                        "NUM_STREAMS": "1",
                    },
                },
            )

        def cleanup(self):
            self.cleanup_called = True

        def get_status(self):
            return {"loaded": True, "error": None}

    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()
        broken = _BrokenOpenVINOModel()
        recovered = _FallbackReadyModel([{"label": "Unknown Bird", "score": 0.12, "index": 0}])
        service._models["bird"] = broken
        service._inference_backend = "openvino"
        service._active_inference_provider = "intel_gpu"
        service._accel_caps = {
            "openvino_available": True,
            "intel_cpu_available": True,
            "ort_available": True,
        }

        with (
            patch.object(
                service,
                "_load_runtime_fallback_bird_model",
                return_value=(
                    recovered,
                    "openvino",
                    "intel_cpu",
                    "Runtime fallback after invalid openvino/intel_gpu output: invalid logits; using openvino/intel_cpu",
                ),
            ) as mock_load,
            patch.object(
                service,
                "_attempt_gpu_retry_after_invalid_output",
                return_value=False,
            ),
        ):
            results = service.classify(Image.new("RGB", (32, 32), color="white"))

        assert results == [
            {
                "label": "Unknown Bird",
                "score": 0.12,
                "index": 0,
                "input_source": "full_frame",
                "input_is_cropped": False,
            }
        ]
        assert service._models["bird"] is recovered
        assert service._inference_backend == "openvino"
        assert service._active_inference_provider == "intel_cpu"
        assert service._runtime_invalid_output_failures == 1
        assert service._runtime_fallback_recoveries == 1
        last_recovery = service._inference_health.most_recent_recovery()
        assert last_recovery is not None
        assert last_recovery["status"] == "recovered"
        assert last_recovery["diagnostics"]["output_summary"]["nan_count"] == 10000
        assert last_recovery["diagnostics"]["compile_properties"]["INFERENCE_PRECISION_HINT"] == "f32"
        assert broken.cleanup_called is True
        assert "openvino/intel_cpu" in (service._inference_fallback_reason or "")
        mock_load.assert_called_once()
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_retries_gpu_once_before_cpu_fallback(mock_tflite, mock_os_path_exists):
    class _BrokenOpenVINOModel:
        loaded = True
        error = None
        labels = []

        def __init__(self):
            self.cleanup_called = False

        def classify(self, _image):
            raise InvalidInferenceOutputError(
                backend="openvino",
                provider="GPU",
                detail="bird inference produced no finite probabilities",
            )

        def cleanup(self):
            self.cleanup_called = True

        def get_status(self):
            return {"loaded": True, "error": None}

    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()
        broken = _BrokenOpenVINOModel()
        recovered_gpu = _FallbackReadyModel([{"label": "Robin", "score": 0.77, "index": 0}])
        service._models["bird"] = broken
        service._inference_backend = "openvino"
        service._active_inference_provider = "intel_gpu"
        service._accel_caps = {
            "openvino_available": True,
            "intel_gpu_available": True,
            "intel_cpu_available": True,
            "ort_available": True,
        }

        with (
            patch.object(
                service,
                "_build_bird_model_for_backend",
                return_value=recovered_gpu,
            ) as mock_build,
            patch.object(
                service,
                "_load_runtime_fallback_bird_model",
            ) as mock_fallback,
            patch.object(
                service,
                "_resolve_active_bird_model_spec",
                return_value={
                    "model_path": "/tmp/model.onnx",
                    "labels_path": "/tmp/labels.txt",
                    "input_size": 384,
                    "preprocessing": None,
                    "runtime": "onnx",
                },
            ),
        ):
            results = service.classify(Image.new("RGB", (32, 32), color="white"))

        assert results == [
            {"label": "Robin", "score": 0.77, "index": 0, "input_source": "full_frame", "input_is_cropped": False}
        ]
        assert service._models["bird"] is recovered_gpu
        assert service._inference_backend == "openvino"
        assert service._active_inference_provider == "intel_gpu"
        assert service._runtime_gpu_retries == 1
        assert service._runtime_fallback_recoveries == 0
        mock_build.assert_called()
        mock_fallback.assert_not_called()
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_auto_restores_gpu_after_cpu_fallback_cooldown(mock_tflite, mock_os_path_exists):
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()
        cpu_model = _FallbackReadyModel([{"label": "CPU Bird", "score": 0.2, "index": 0}])
        gpu_model = _FallbackReadyModel([{"label": "GPU Bird", "score": 0.9, "index": 0}])
        service._models["bird"] = cpu_model
        service._inference_backend = "openvino"
        service._active_inference_provider = "intel_cpu"
        service._gpu_restore_not_before_monotonic = 0.0
        service._accel_caps = {
            "openvino_available": True,
            "intel_gpu_available": True,
            "intel_cpu_available": True,
            "ort_available": True,
        }

        original_provider = settings.classification.inference_provider
        settings.classification.inference_provider = "auto"
        try:
            with (
                patch.object(
                    service,
                    "_build_bird_model_for_backend",
                    return_value=gpu_model,
                ) as mock_build,
                patch.object(
                    service,
                    "_resolve_active_bird_model_spec",
                    return_value={
                        "model_path": "/tmp/model.onnx",
                        "labels_path": "/tmp/labels.txt",
                        "input_size": 384,
                        "preprocessing": None,
                        "runtime": "onnx",
                    },
                ),
            ):
                results = service.classify(Image.new("RGB", (32, 32), color="white"))
        finally:
            settings.classification.inference_provider = original_provider

        assert results == [
            {"label": "GPU Bird", "score": 0.9, "index": 0, "input_source": "full_frame", "input_is_cropped": False}
        ]
        assert service._models["bird"] is gpu_model
        assert service._inference_backend == "openvino"
        assert service._active_inference_provider == "intel_gpu"
        assert service._runtime_gpu_restore_attempts == 1
        assert service._runtime_gpu_restore_successes == 1
        mock_build.assert_called()
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_auto_restore_gpu_skips_artifacts_that_disallow_intel_gpu(
    mock_tflite, mock_os_path_exists
):
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()
        cpu_model = _FallbackReadyModel([{"label": "CPU Bird", "score": 0.2, "index": 0}])
        service._models["bird"] = cpu_model
        service._inference_backend = "openvino"
        service._active_inference_provider = "intel_cpu"
        service._gpu_restore_not_before_monotonic = 0.0
        service._accel_caps = {
            "openvino_available": True,
            "intel_gpu_available": True,
            "intel_cpu_available": True,
            "ort_available": True,
        }

        original_provider = settings.classification.inference_provider
        settings.classification.inference_provider = "auto"
        try:
            with (
                patch.object(
                    service,
                    "_build_bird_model_for_backend",
                ) as mock_build,
                patch.object(
                    service,
                    "_resolve_active_bird_model_spec",
                    return_value={
                        "model_path": "/tmp/model.onnx",
                        "labels_path": "/tmp/labels.txt",
                        "input_size": 224,
                        "preprocessing": None,
                        "runtime": "onnx",
                        "supported_inference_providers": ["cpu", "intel_cpu"],
                    },
                ),
            ):
                results = service.classify(Image.new("RGB", (32, 32), color="white"))
        finally:
            settings.classification.inference_provider = original_provider

        assert results == [
            {"label": "CPU Bird", "score": 0.2, "index": 0, "input_source": "full_frame", "input_is_cropped": False}
        ]
        assert service._models["bird"] is cpu_model
        assert service._active_inference_provider == "intel_cpu"
        assert service._runtime_gpu_restore_attempts == 0
        mock_build.assert_not_called()
        await service.shutdown()


def test_build_bird_model_for_backend_rejects_unsupported_provider():
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()

    spec = {
        "model_path": "/tmp/model.onnx",
        "labels_path": "/tmp/labels.txt",
        "input_size": 224,
        "preprocessing": {},
        "label_grouping": {},
        "supported_inference_providers": ["cpu", "intel_cpu"],
    }

    try:
        assert service._build_bird_model_for_backend(spec, backend="openvino", provider="intel_gpu") is None
        assert service._build_bird_model_for_backend(spec, backend="onnxruntime", provider="cuda") is None
    finally:
        asyncio.run(service.shutdown())


@pytest.mark.asyncio
async def test_classifier_service_recovers_raw_classification_from_invalid_openvino_gpu_output(
    mock_tflite, mock_os_path_exists
):
    class _BrokenOpenVINOModel:
        loaded = True
        error = None
        labels = []

        def __init__(self):
            self.cleanup_called = False

        def classify_raw(self, _image):
            raise InvalidInferenceOutputError(
                backend="openvino",
                provider="intel_gpu",
                detail="bird inference produced no finite probabilities",
            )

        def cleanup(self):
            self.cleanup_called = True

        def get_status(self):
            return {"loaded": True, "error": None}

    class _RecoveredRawModel(_FallbackReadyModel):
        def __init__(self, results):
            super().__init__(results)
            self.seen_images = []

        def classify_raw(self, image):
            self.seen_images.append(image)
            return np.array([0.8, 0.2], dtype=np.float32)

    class _FakeCropService:
        def __init__(self):
            self.calls = []

        def generate_crop(self, image):
            self.calls.append(image)
            return {
                "crop_image": Image.new("RGB", (8, 8), color="green"),
                "box": (1, 1, 9, 9),
                "reason": "selected",
            }

    with (
        patch.object(ClassifierService, "_init_bird_model", return_value=None),
        patch(
            "app.services.model_manager.model_manager.get_active_model_spec",
            return_value={
                "model_path": "/tmp/model.onnx",
                "labels_path": "/tmp/labels.txt",
                "input_size": 224,
                "preprocessing": {},
                "label_grouping": {},
                "runtime": "onnx",
                "crop_generator": {"enabled": True},
            },
        ),
    ):
        service = ClassifierService()
        broken = _BrokenOpenVINOModel()
        recovered = _RecoveredRawModel([])
        recovered.labels = ["Robin", "Sparrow"]
        service._models["bird"] = broken
        service._inference_backend = "openvino"
        service._active_inference_provider = "intel_gpu"
        crop_service = _FakeCropService()
        service._bird_crop_service = crop_service

        with patch.object(
            service,
            "_load_runtime_fallback_bird_model",
            return_value=(
                recovered,
                "openvino",
                "intel_cpu",
                "Runtime fallback after invalid openvino/intel_gpu output: invalid logits; using openvino/intel_cpu",
            ),
        ):
            image = Image.new("RGB", (32, 32), color="white")
            scores, active_model = service._classify_raw_with_runtime_recovery(image)

        assert np.allclose(scores, np.array([0.8, 0.2], dtype=np.float32))
        assert active_model is recovered
        assert service._models["bird"] is recovered
        assert broken.cleanup_called is True
        assert crop_service.calls == [image]
        assert recovered.seen_images[0].size == (8, 8)
        await service.shutdown()


def test_openvino_model_classify_raw_raises_invalid_output_on_runtime_exception():
    model = OpenVINOModelInstance(
        "bird",
        "/tmp/model.onnx",
        "/tmp/labels.txt",
        device_name="GPU",
    )
    model.loaded = True
    model.compiled_model = object()
    model.input_name = "input"
    model.labels = ["Robin", "Sparrow"]

    with patch.object(
        model,
        "_infer_logits",
        side_effect=RuntimeError("clFlush failed: CL_OUT_OF_RESOURCES"),
    ):
        with pytest.raises(InvalidInferenceOutputError) as exc:
            model.classify_raw(Image.new("RGB", (32, 32), color="white"))

    assert exc.value.backend == "openvino"
    assert exc.value.provider == "GPU"
    assert "CL_OUT_OF_RESOURCES" in exc.value.detail


def test_openvino_model_classify_raises_invalid_output_on_runtime_exception():
    model = OpenVINOModelInstance(
        "bird",
        "/tmp/model.onnx",
        "/tmp/labels.txt",
        device_name="GPU",
    )
    model.loaded = True
    model.compiled_model = object()
    model.input_name = "input"
    model.labels = ["Robin", "Sparrow"]

    with patch.object(
        model,
        "_infer_logits",
        side_effect=RuntimeError("clFlush failed: CL_OUT_OF_RESOURCES"),
    ):
        with pytest.raises(InvalidInferenceOutputError) as exc:
            model.classify(Image.new("RGB", (32, 32), color="white"))

    assert exc.value.backend == "openvino"
    assert exc.value.provider == "GPU"
    assert "CL_OUT_OF_RESOURCES" in exc.value.detail


def test_openvino_model_load_fails_when_gpu_startup_self_test_is_non_finite(mock_os_path_exists):
    fake_core = MagicMock()
    fake_core.read_model.return_value = object()
    fake_core.compile_model.return_value = MagicMock()

    with (
        patch("app.services.inference.runtimes.OPENVINO_AVAILABLE", True),
        patch("app.services.inference.runtimes.OpenVINOCore", return_value=fake_core),
        patch("builtins.open", mock_open(read_data="Bird A\nBird B\n")),
        patch.object(
            OpenVINOModelInstance,
            "_run_gpu_startup_self_test",
            side_effect=InvalidInferenceOutputError(
                backend="openvino",
                provider="GPU",
                detail="bird inference produced no finite probabilities during startup self-test",
                diagnostics={"output_summary": {"nan_count": 10000, "finite_count": 0}},
            ),
        ),
    ):
        model = OpenVINOModelInstance(
            "bird",
            "/tmp/model.onnx",
            "/tmp/labels.txt",
            device_name="GPU",
        )

        loaded = model.load()

    assert loaded is False
    assert model.loaded is False
    assert model.compiled_model is None
    assert "startup self-test" in (model.error or "")


def test_openvino_model_load_skips_gpu_startup_self_test_when_disabled(mock_os_path_exists):
    fake_core = MagicMock()
    fake_core.read_model.return_value = object()
    fake_compiled_model = MagicMock()
    fake_compiled_model.inputs = [MagicMock(get_any_name=MagicMock(return_value="input"))]
    fake_core.compile_model.return_value = fake_compiled_model

    with (
        patch("app.services.inference.runtimes.OPENVINO_AVAILABLE", True),
        patch("app.services.inference.runtimes.OpenVINOCore", return_value=fake_core),
        patch("builtins.open", mock_open(read_data="Bird A\nBird B\n")),
        patch.object(OpenVINOModelInstance, "_run_gpu_startup_self_test") as mock_self_test,
    ):
        model = OpenVINOModelInstance(
            "bird",
            "/tmp/model.onnx",
            "/tmp/labels.txt",
            device_name="GPU",
            startup_self_test_enabled=False,
        )

        loaded = model.load()

    assert loaded is True
    assert model.loaded is True
    mock_self_test.assert_not_called()


def test_summarize_numeric_array_marks_all_nan_output_kind():
    summary = summarize_numeric_array(
        np.full((1, 10000), np.nan, dtype=np.float32),
        name="output_logits",
    )

    assert summary["shape"] == [1, 10000]
    assert summary["nan_count"] == 10000
    assert summary["finite_count"] == 0
    assert summary["invalid_output_kind"] == "all_nan"


def test_summarize_numeric_array_marks_empty_output_kind():
    summary = summarize_numeric_array(
        np.array([], dtype=np.float32),
        name="output_logits",
    )

    assert summary["shape"] == [0]
    assert summary["element_count"] == 0
    assert summary["invalid_output_kind"] == "empty"


def test_extract_model_artifact_metadata_reports_hashes_and_onnx_metadata(tmp_path):
    model_path = tmp_path / "model.onnx"
    weights_path = tmp_path / "model.onnx.data"
    model_path.write_bytes(b"onnx-model")
    weights_path.write_bytes(b"weights-data")

    class _FakeOpset:
        def __init__(self, domain, version):
            self.domain = domain
            self.version = version

    fake_model = types.SimpleNamespace(
        producer_name="pytorch",
        producer_version="2.9.1",
        opset_import=[_FakeOpset("", 18)],
        graph=types.SimpleNamespace(
            input=[],
            output=[],
        ),
    )
    fake_onnx = types.SimpleNamespace(load=lambda *_args, **_kwargs: fake_model)
    original_import_module = importlib.import_module

    with patch(
        "importlib.import_module",
        side_effect=lambda name: fake_onnx if name == "onnx" else original_import_module(name),
    ):
        metadata = classifier_service_module._extract_model_artifact_metadata(str(model_path))

    assert metadata["model_sha256"]
    assert metadata["weights_sha256"]
    assert metadata["producer_name"] == "pytorch"
    assert metadata["producer_version"] == "2.9.1"
    assert metadata["opset"] == [{"domain": "ai.onnx", "version": 18}]


def test_openvino_model_load_applies_optional_gpu_debug_properties(mock_os_path_exists, monkeypatch):
    fake_core = MagicMock()
    fake_core.read_model.return_value = object()
    fake_core.compile_model.return_value = MagicMock()
    monkeypatch.setenv("OPENVINO_GPU_EXECUTION_MODE_HINT", "ACCURACY")
    monkeypatch.setenv("OPENVINO_GPU_ACTIVATIONS_SCALE_FACTOR", "8.0")

    with (
        patch("app.services.inference.runtimes.OPENVINO_AVAILABLE", True),
        patch("app.services.inference.runtimes.OpenVINOCore", return_value=fake_core),
        patch("builtins.open", mock_open(read_data="Bird A\nBird B\n")),
        patch.object(OpenVINOModelInstance, "_run_gpu_startup_self_test", return_value=None),
    ):
        model = OpenVINOModelInstance(
            "bird",
            "/tmp/model.onnx",
            "/tmp/labels.txt",
            device_name="GPU",
        )

        loaded = model.load()

    assert loaded is True
    _, _, kwargs = fake_core.compile_model.mock_calls[0]
    assert kwargs["config"]["EXECUTION_MODE_HINT"] == "ACCURACY"
    assert kwargs["config"]["ACTIVATIONS_SCALE_FACTOR"] == "8.0"


@pytest.mark.asyncio
async def test_classifier_service_falls_back_when_gpu_startup_self_test_fails(mock_os_path_exists):
    class _FakeOpenVINOModel:
        def __init__(self, *args, **kwargs):
            self.loaded = False
            self.error = "Failed OpenVINO model startup self-test: produced no finite probabilities"

        def load(self):
            return False

    class _FakeONNXModel:
        def __init__(self, *args, **kwargs):
            self.loaded = True
            self.error = None
            self.labels = []
            self.session = None

        def load(self):
            return True

        def get_status(self):
            return {"loaded": True, "error": None}

    caps = {
        "ort_available": True,
        "cuda_provider_installed": False,
        "cuda_hardware_available": False,
        "cuda_available": False,
        "openvino_available": True,
        "openvino_version": "2025.4.1",
        "openvino_import_path": "openvino.runtime.Core",
        "openvino_import_error": None,
        "openvino_probe_error": None,
        "openvino_gpu_probe_error": None,
        "intel_gpu_available": True,
        "intel_cpu_available": True,
        "openvino_devices": ["CPU", "GPU"],
        "dev_dri_present": True,
        "dev_dri_entries": ["card0", "renderD128"],
        "process_uid": 1000,
        "process_gid": 1000,
        "process_groups": [44, 107],
    }

    original_provider = settings.classification.inference_provider
    settings.classification.inference_provider = "auto"
    try:
        with (
            patch("app.services.classifier_service._detect_acceleration_capabilities", return_value=caps),
            patch.object(
                ClassifierService,
                "_resolve_active_bird_model_spec",
                return_value={
                    "model_path": "/tmp/model.onnx",
                    "labels_path": "/tmp/labels.txt",
                    "input_size": 384,
                    "preprocessing": None,
                    "runtime": "onnx",
                },
            ),
            patch("app.services.classifier_service.OpenVINOModelInstance", _FakeOpenVINOModel),
            patch("app.services.classifier_service.ONNXModelInstance", _FakeONNXModel),
        ):
            service = ClassifierService()
    finally:
        settings.classification.inference_provider = original_provider

    assert service._inference_backend == "onnxruntime"
    assert service._active_inference_provider == "cpu"
    assert "startup self-test" in (service._openvino_model_compile_error or "")
    await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_uses_tflite_asset_paths_when_onnx_fallback_reaches_tflite(
    mock_tflite, mock_os_path_exists
):
    with (
        patch.object(
            classifier_service_module,
            "_detect_acceleration_capabilities",
            return_value={
                "openvino_available": False,
                "ort_available": True,
                "intel_cpu_available": False,
                "intel_gpu_available": False,
            },
        ),
        patch.object(
            classifier_service_module,
            "resolve_inference_selection",
            return_value=InferenceSelection(
                requested_provider="auto",
                backend="onnxruntime",
                active_provider="cpu",
                ort_providers=("CPUExecutionProvider",),
                fallback_reason=None,
            ),
        ),
        patch.object(
            ClassifierService,
            "_resolve_active_bird_model_spec",
            return_value={
                "model_path": "/tmp/active/model.onnx",
                "labels_path": "/tmp/active/labels.txt",
                "input_size": 384,
                "preprocessing": {"mean": [0.5, 0.5, 0.5], "std": [0.5, 0.5, 0.5]},
                "runtime": "onnx",
            },
        ),
        patch.object(
            ClassifierService,
            "_get_model_paths",
            return_value=("/tmp/fallback/model.tflite", "/tmp/fallback/labels.txt"),
        ),
        patch("app.services.classifier_service.ONNXModelInstance") as mock_onnx_model,
        patch("app.services.classifier_service.ModelInstance") as mock_tflite_model,
    ):
        mock_onnx_model.return_value.load.return_value = False
        mock_tflite_model.return_value.load.return_value = True
        mock_tflite_model.return_value.loaded = True
        mock_tflite_model.return_value.error = None

        service = ClassifierService()

        mock_tflite_model.assert_called_with(
            "bird",
            "/tmp/fallback/model.tflite",
            "/tmp/fallback/labels.txt",
            preprocessing={"mean": [0.5, 0.5, 0.5], "std": [0.5, 0.5, 0.5]},
            label_grouping=None,
        )
        assert service._inference_backend == "tflite"
        assert service._active_inference_provider == "tflite"
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_health_reports_error_when_invalid_output_recovery_fails(mock_tflite, mock_os_path_exists):
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()
        service._models["bird"] = _FallbackReadyModel([{"label": "Robin", "score": 0.9, "index": 0}])
        service._publish_runtime_recovery(
            {
                "status": "failed",
                "failed_backend": "openvino",
                "failed_provider": "intel_gpu",
                "detail": "bird inference produced no finite probabilities",
                "at": 123.0,
            }
        )

        health = service.check_health()

        assert health["status"] == "error"
        assert health["runtime_recovery"]["last_recovery"]["status"] == "failed"
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_classify_async_applies_personalization_when_enabled(mock_tflite, mock_os_path_exists):
    original_toggle = settings.classification.personalized_rerank_enabled
    settings.classification.personalized_rerank_enabled = True
    try:
        with (
            patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model),
            patch.object(ClassifierService, "classify") as mock_classify,
            patch("app.services.classifier_service.personalization_service.rerank", new=AsyncMock()) as mock_rerank,
        ):
            mock_classify.return_value = [
                {"label": "Robin", "score": 0.8, "index": 0},
                {"label": "Sparrow", "score": 0.2, "index": 1},
            ]
            mock_rerank.return_value = [
                {"label": "Sparrow", "score": 0.55, "index": 1},
                {"label": "Robin", "score": 0.45, "index": 0},
            ]

            service = ClassifierService()
            img = Image.new("RGB", (100, 100))
            results = await service.classify_async(img, camera_name="front")

            assert results[0]["label"] == "Sparrow"
            mock_rerank.assert_awaited_once()
            kwargs = mock_rerank.await_args.kwargs
            assert kwargs["camera_name"] == "front"
            assert kwargs["model_id"] == service._resolve_active_model_id()
            await service.shutdown()
    finally:
        settings.classification.personalized_rerank_enabled = original_toggle


@pytest.mark.asyncio
async def test_classifier_service_classify_async_skips_personalization_when_disabled(mock_tflite, mock_os_path_exists):
    original_toggle = settings.classification.personalized_rerank_enabled
    settings.classification.personalized_rerank_enabled = False
    try:
        with (
            patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model),
            patch.object(ClassifierService, "classify") as mock_classify,
            patch("app.services.classifier_service.personalization_service.rerank", new=AsyncMock()) as mock_rerank,
        ):
            mock_classify.return_value = [{"label": "Robin", "score": 0.9, "index": 0}]
            service = ClassifierService()

            img = Image.new("RGB", (100, 100))
            results = await service.classify_async(img, camera_name="front")

            assert results[0]["label"] == "Robin"
            mock_rerank.assert_not_awaited()
            await service.shutdown()
    finally:
        settings.classification.personalized_rerank_enabled = original_toggle


@pytest.mark.asyncio
async def test_classifier_service_classify_async_returns_empty_when_image_queue_saturated(
    mock_tflite, mock_os_path_exists, monkeypatch
):
    original_toggle = settings.classification.personalized_rerank_enabled
    settings.classification.personalized_rerank_enabled = False
    started = threading.Event()
    release = threading.Event()

    def _blocking_classify(*_args, **_kwargs):
        started.set()
        release.wait(timeout=1.0)
        return [{"label": "Robin", "score": 0.9, "index": 0}]

    try:
        with (
            patch.object(ClassifierService, "_init_bird_model", return_value=None),
            patch.object(ClassifierService, "classify", side_effect=_blocking_classify),
        ):
            monkeypatch.setattr(
                classifier_service_module,
                "CLASSIFIER_IMAGE_MAX_CONCURRENT",
                1,
                raising=False,
            )
            service = ClassifierService()
            monkeypatch.setattr(
                classifier_service_module,
                "CLASSIFIER_IMAGE_ADMISSION_TIMEOUT_SECONDS",
                0.01,
                raising=False,
            )
            service._classification_admission._background_capacity = 1

            img = Image.new("RGB", (100, 100))
            first_task = asyncio.create_task(service.classify_async(img, camera_name="front"))
            await asyncio.wait_for(asyncio.to_thread(started.wait), timeout=1.0)
            results = await service.classify_async(img, camera_name="front")

            assert results == []
            release.set()
            await first_task
            await service.shutdown()
    finally:
        settings.classification.personalized_rerank_enabled = original_toggle


@pytest.mark.asyncio
async def test_classifier_service_classify_async_live_raises_when_live_queue_saturated(
    mock_tflite, mock_os_path_exists, monkeypatch
):
    original_toggle = settings.classification.personalized_rerank_enabled
    settings.classification.personalized_rerank_enabled = False
    started = threading.Event()
    release = threading.Event()

    def _blocking_classify(*_args, **_kwargs):
        started.set()
        release.wait(timeout=1.0)
        return [{"label": "Robin", "score": 0.9, "index": 0}]

    try:
        with (
            patch.object(ClassifierService, "_init_bird_model", return_value=None),
            patch.object(ClassifierService, "classify", side_effect=_blocking_classify),
        ):
            monkeypatch.setattr(
                classifier_service_module,
                "CLASSIFIER_IMAGE_MAX_CONCURRENT",
                1,
                raising=False,
            )
            service = ClassifierService()
            monkeypatch.setattr(
                classifier_service_module,
                "CLASSIFIER_LIVE_IMAGE_ADMISSION_TIMEOUT_SECONDS",
                0.01,
                raising=False,
            )
            service._classification_admission._live_capacity = 1

            img = Image.new("RGB", (100, 100))
            first_task = asyncio.create_task(service.classify_async_live(img, camera_name="front"))
            await asyncio.wait_for(asyncio.to_thread(started.wait), timeout=1.0)
            with pytest.raises(LiveImageClassificationOverloadedError, match="classify_snapshot_overloaded"):
                await service.classify_async_live(img, camera_name="front")

            release.set()
            assert (await first_task)[0]["label"] == "Robin"
            await service.shutdown()
    finally:
        settings.classification.personalized_rerank_enabled = original_toggle


@pytest.mark.asyncio
async def test_classifier_service_classify_async_live_keeps_capacity_reserved_until_worker_finishes(
    mock_tflite, mock_os_path_exists
):
    original_toggle = settings.classification.personalized_rerank_enabled
    settings.classification.personalized_rerank_enabled = False
    started = threading.Event()
    release = threading.Event()

    def _blocking_classify(*_args, **_kwargs):
        started.set()
        release.wait(timeout=1.0)
        return [{"label": "Robin", "score": 0.9, "index": 0}]

    try:
        with (
            patch.object(ClassifierService, "_init_bird_model", return_value=None),
            patch("app.services.classifier_service.ModelInstance.load", return_value=True),
            patch.object(ClassifierService, "classify", side_effect=_blocking_classify),
        ):
            service = ClassifierService()
            img = Image.new("RGB", (100, 100))

            task = asyncio.create_task(service.classify_async_live(img, camera_name="front"))
            await asyncio.wait_for(asyncio.to_thread(started.wait), timeout=1.0)

            assert service.get_status()["live_image_in_flight"] == 1

            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

            assert service.get_status()["live_image_in_flight"] == 1

            release.set()
            await asyncio.sleep(0.05)

            assert service.get_status()["live_image_in_flight"] == 0
            await service.shutdown()
    finally:
        settings.classification.personalized_rerank_enabled = original_toggle


@pytest.mark.asyncio
async def test_classifier_service_classify_async_live_isolated_from_non_live_executor(mock_tflite, mock_os_path_exists):
    original_toggle = settings.classification.personalized_rerank_enabled
    settings.classification.personalized_rerank_enabled = False
    shared_started = threading.Event()
    shared_release = threading.Event()
    live_started = threading.Event()

    def _blocking_non_live(*_args, **_kwargs):
        shared_started.set()
        shared_release.wait(timeout=1.0)
        return [{"label": "Robin", "score": 0.9, "index": 0}]

    def _fast_live(*_args, **_kwargs):
        live_started.set()
        return [{"label": "Robin", "score": 0.91, "index": 0}]

    try:
        with (
            patch.object(ClassifierService, "_init_bird_model", return_value=None),
            patch("app.services.classifier_service.ModelInstance.load", return_value=True),
        ):
            service = ClassifierService()
            service._image_executor.shutdown(wait=False, cancel_futures=True)
            service._image_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="test_shared_image_worker")
            service._executor = service._image_executor

            img = Image.new("RGB", (100, 100))

            with patch.object(service, "classify", side_effect=_blocking_non_live):
                shared_task = asyncio.create_task(service.classify_async(img, camera_name="front"))
                await asyncio.wait_for(asyncio.to_thread(shared_started.wait), timeout=1.0)

            with patch.object(service, "classify", side_effect=_fast_live):
                live_results = await asyncio.wait_for(
                    service.classify_async_live(img, camera_name="front"),
                    timeout=0.2,
                )

            assert live_started.is_set()
            assert live_results[0]["label"] == "Robin"

            shared_release.set()
            await asyncio.wait_for(shared_task, timeout=1.0)
            await service.shutdown()
    finally:
        settings.classification.personalized_rerank_enabled = original_toggle


@pytest.mark.asyncio
async def test_classifier_service_classify_async_live_reclaims_stale_capacity_for_next_request(
    mock_tflite, mock_os_path_exists, monkeypatch
):
    original_toggle = settings.classification.personalized_rerank_enabled
    settings.classification.personalized_rerank_enabled = False
    started = threading.Event()
    release = threading.Event()

    def _blocking_classify(*_args, **_kwargs):
        started.set()
        release.wait(timeout=1.0)
        return [{"label": "Robin", "score": 0.9, "index": 0}]

    try:
        with (
            patch.object(ClassifierService, "_init_bird_model", return_value=None),
            patch("app.services.classifier_service.ModelInstance.load", return_value=True),
            patch.object(ClassifierService, "classify", side_effect=_blocking_classify),
        ):
            monkeypatch.setattr(
                classifier_service_module,
                "CLASSIFIER_IMAGE_MAX_CONCURRENT",
                1,
                raising=False,
            )
            monkeypatch.setattr(
                classifier_service_module,
                "CLASSIFIER_LIVE_IMAGE_LEASE_TIMEOUT_SECONDS",
                0.01,
                raising=False,
            )
            service = ClassifierService()
            service._classification_admission._live_capacity = 1
            img = Image.new("RGB", (100, 100))

            first_task = asyncio.create_task(service.classify_async_live(img, camera_name="front"))
            await asyncio.wait_for(asyncio.to_thread(started.wait), timeout=1.0)

            with pytest.raises(ClassificationLeaseExpiredError):
                await first_task

            release.set()
            await asyncio.sleep(0.05)
            assert service._image_execution_mode == "subprocess"
            assert service._classification_admission.get_metrics()["live"]["running"] == 0
            await service.shutdown()
    finally:
        settings.classification.personalized_rerank_enabled = original_toggle


@pytest.mark.asyncio
async def test_classifier_service_live_abandoned_outcomes_include_runtime_context(
    mock_tflite, mock_os_path_exists, monkeypatch
):
    original_toggle = settings.classification.personalized_rerank_enabled
    settings.classification.personalized_rerank_enabled = False
    started = threading.Event()
    release = threading.Event()

    def _blocking_classify(*_args, **_kwargs):
        started.set()
        release.wait(timeout=1.0)
        return [{"label": "Robin", "score": 0.9, "index": 0}]

    try:
        with (
            patch.object(ClassifierService, "_init_bird_model", return_value=None),
            patch("app.services.classifier_service.ModelInstance.load", return_value=True),
            patch.object(ClassifierService, "classify", side_effect=_blocking_classify),
        ):
            monkeypatch.setattr(
                classifier_service_module,
                "CLASSIFIER_IMAGE_MAX_CONCURRENT",
                1,
                raising=False,
            )
            monkeypatch.setattr(
                classifier_service_module,
                "CLASSIFIER_LIVE_IMAGE_LEASE_TIMEOUT_SECONDS",
                0.01,
                raising=False,
            )
            service = ClassifierService()
            service._classification_admission._live_capacity = 1
            service._inference_backend = "openvino"
            service._active_inference_provider = "intel_gpu"
            service._accel_caps["intel_gpu_available"] = True
            service._accel_caps["intel_cpu_available"] = True
            service._openvino_runtime_snapshot = MagicMock(return_value={})
            img = Image.new("RGB", (100, 100))

            first_task = asyncio.create_task(
                service.classify_async_live(img, camera_name="front", model_id="eu_medium_focalnet_b")
            )
            await asyncio.wait_for(asyncio.to_thread(started.wait), timeout=1.0)

            with pytest.raises(ClassificationLeaseExpiredError):
                await first_task

            status = service.get_status()
            abandoned = [
                outcome
                for outcome in status["admission_recent_outcomes"]
                if outcome.get("priority") == "live" and outcome.get("outcome") == "abandoned"
            ]

            assert abandoned
            assert abandoned[-1]["kind"] == "live_image_inference"
            assert abandoned[-1]["lease_timeout_seconds"] == pytest.approx(0.01)
            assert abandoned[-1]["backend"] == "openvino"
            assert abandoned[-1]["provider"] == "intel_gpu"
            assert abandoned[-1]["model_id"] == "eu_medium_focalnet_b"
            assert abandoned[-1]["execution_mode"] == "in_process"
            assert status["image_execution_mode"] == "subprocess"
            assert status["inference_health"]["last_recovery"]["reason"] == "in_process_lease_expired"

            release.set()
            await service.shutdown()
    finally:
        settings.classification.personalized_rerank_enabled = original_toggle


@pytest.mark.asyncio
async def test_classifier_service_native_lease_expiry_quarantines_parent_runtime(
    mock_tflite, mock_os_path_exists, monkeypatch
):
    original_toggle = settings.classification.personalized_rerank_enabled
    settings.classification.personalized_rerank_enabled = False
    started = threading.Event()
    release = threading.Event()

    def _blocking_classify(*_args, **_kwargs):
        started.set()
        release.wait(timeout=1.0)
        return [{"label": "Robin", "score": 0.9, "index": 0}]

    try:
        with (
            patch.object(ClassifierService, "_init_bird_model", return_value=None),
            patch("app.services.classifier_service.ModelInstance.load", return_value=True),
            patch.object(ClassifierService, "classify", side_effect=_blocking_classify),
        ):
            monkeypatch.setattr(
                classifier_service_module,
                "CLASSIFIER_IMAGE_MAX_CONCURRENT",
                1,
                raising=False,
            )
            monkeypatch.setattr(
                classifier_service_module,
                "CLASSIFIER_LIVE_IMAGE_LEASE_TIMEOUT_SECONDS",
                0.01,
                raising=False,
            )
            service = ClassifierService()
            service._classification_admission._live_capacity = 1
            service._inference_backend = "openvino"
            service._active_inference_provider = "intel_gpu"
            service._accel_caps["intel_gpu_available"] = True
            service._accel_caps["intel_cpu_available"] = True
            service._openvino_runtime_snapshot = MagicMock(return_value={})
            img = Image.new("RGB", (100, 100))

            task = asyncio.create_task(
                service.classify_async_live(img, camera_name="front", model_id="eu_medium_focalnet_b")
            )
            await asyncio.wait_for(asyncio.to_thread(started.wait), timeout=1.0)
            with pytest.raises(ClassificationLeaseExpiredError):
                await task

            status = service.get_status()

            assert service._image_execution_mode == "subprocess"
            assert status["image_execution_mode"] == "subprocess"
            last_recovery = status["inference_health"]["last_recovery"]
            assert last_recovery is not None
            assert last_recovery["reason"] == "in_process_lease_expired"
            assert last_recovery["failed_provider"] == "intel_gpu"
            assert last_recovery["restart_recommended"] is True

            release.set()
            await service.shutdown()
    finally:
        release.set()
        settings.classification.personalized_rerank_enabled = original_toggle


@pytest.mark.asyncio
async def test_register_gpu_unhealthy_signal_triggers_fallback_from_maintenance_timeouts(
    mock_tflite, mock_os_path_exists, monkeypatch
):
    """Maintenance video timeouts should trigger the same GPU fallback as live
    lease expiries. Exercises the issue-33 path where overnight batch runs see
    no live traffic to surface an unhealthy Intel GPU on their own."""
    fallback_model = MagicMock(model_path="", labels_path="", loaded=True, error=None)
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        monkeypatch.setattr(
            classifier_service_module,
            "CLASSIFIER_LIVE_GPU_LEASE_FALLBACK_THRESHOLD",
            2,
            raising=False,
        )
        service = ClassifierService()
        service._inference_backend = "openvino"
        service._active_inference_provider = "intel_gpu"
        service._image_execution_mode = "in_process"
        service._accel_caps["intel_gpu_available"] = True
        service._accel_caps["intel_cpu_available"] = True
        service._load_runtime_fallback_bird_model = MagicMock(
            model_path="",
            labels_path="",
            return_value=(fallback_model, "openvino", "intel_cpu", "maintenance fallback"),
        )

        service.register_gpu_unhealthy_signal("maintenance_video_timeout", event_id="evt-1")
        # After first signal, threshold not yet met — no quarantine.
        assert service._models.get("bird") is not fallback_model

        service.register_gpu_unhealthy_signal("snapshot_fallback_lease_expired", event_id="evt-2")
        # A parent process is quarantined rather than hot-swapping while a
        # stalled native call may still reference the old model.
        assert service._image_execution_mode == "subprocess"
        service._load_runtime_fallback_bird_model.assert_not_called()
        recovery = service._inference_health.most_recent_recovery()
        assert recovery is not None
        assert recovery["reason"] == "in_process_gpu_unhealthy"

        await service.shutdown()


@pytest.mark.asyncio
async def test_register_gpu_unhealthy_signal_uses_inference_health_verdict_for_fallback(
    mock_tflite, mock_os_path_exists, monkeypatch
):
    fallback_model = MagicMock(model_path="", labels_path="", loaded=True, error=None)
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        monkeypatch.setattr(
            classifier_service_module,
            "CLASSIFIER_LIVE_GPU_LEASE_FALLBACK_THRESHOLD",
            2,
            raising=False,
        )
        service = ClassifierService()
        service._inference_backend = "openvino"
        service._active_inference_provider = "intel_gpu"
        service._image_execution_mode = "in_process"
        service._accel_caps["intel_gpu_available"] = True
        service._accel_caps["intel_cpu_available"] = True
        service._load_runtime_fallback_bird_model = MagicMock(
            model_path="",
            labels_path="",
            return_value=(fallback_model, "openvino", "intel_cpu", "inference health fallback"),
        )
        runtime_key = classifier_service_module.RuntimeKey.from_values(
            "openvino",
            "intel_gpu",
            service._resolve_active_model_id(),
        )
        service._inference_health.record(runtime_key, outcome="lease_expired", latency_seconds=1.0)
        service._inference_health.record(runtime_key, outcome="lease_expired", latency_seconds=1.0)
        assert not hasattr(service, "_gpu_unhealthy_signal_times")

        service.register_gpu_unhealthy_signal("live_lease_expiry", event_id="evt-health")

        assert service._image_execution_mode == "subprocess"
        recovery = service._inference_health.most_recent_recovery()
        assert recovery is not None
        assert recovery["reason"] == "in_process_gpu_unhealthy"
        service._load_runtime_fallback_bird_model.assert_not_called()

        await service.shutdown()


@pytest.mark.asyncio
async def test_register_gpu_unhealthy_signal_does_not_depend_on_legacy_signal_deque(
    mock_tflite, mock_os_path_exists, monkeypatch
):
    fallback_model = MagicMock(model_path="", labels_path="", loaded=True, error=None)
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        monkeypatch.setattr(
            classifier_service_module,
            "CLASSIFIER_LIVE_GPU_LEASE_FALLBACK_THRESHOLD",
            2,
            raising=False,
        )
        service = ClassifierService()
        service._inference_backend = "openvino"
        service._active_inference_provider = "intel_gpu"
        service._image_execution_mode = "in_process"
        service._accel_caps["intel_gpu_available"] = True
        service._accel_caps["intel_cpu_available"] = True
        service._load_runtime_fallback_bird_model = MagicMock(
            model_path="",
            labels_path="",
            return_value=(fallback_model, "openvino", "intel_cpu", "inference health fallback"),
        )
        runtime_key = classifier_service_module.RuntimeKey.from_values(
            "openvino",
            "intel_gpu",
            service._resolve_active_model_id(),
        )
        service._inference_health.record(runtime_key, outcome="lease_expired", latency_seconds=1.0)
        service._inference_health.record(runtime_key, outcome="lease_expired", latency_seconds=1.0)
        assert not hasattr(service, "_gpu_unhealthy_signal_times")

        service.register_gpu_unhealthy_signal("live_lease_expiry", event_id="evt-health")

        assert service._image_execution_mode == "subprocess"
        service._load_runtime_fallback_bird_model.assert_not_called()

        await service.shutdown()


@pytest.mark.asyncio
async def test_register_gpu_unhealthy_signal_does_not_double_count_live_lease_expiry(
    mock_tflite, mock_os_path_exists, monkeypatch
):
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        monkeypatch.setattr(
            classifier_service_module,
            "CLASSIFIER_LIVE_GPU_LEASE_FALLBACK_THRESHOLD",
            2,
            raising=False,
        )
        service = ClassifierService()
        service._inference_backend = "openvino"
        service._active_inference_provider = "intel_gpu"
        service._image_execution_mode = "in_process"
        service._load_runtime_fallback_bird_model = MagicMock(model_path="", labels_path="")
        runtime_key = classifier_service_module.RuntimeKey.from_values(
            "openvino",
            "intel_gpu",
            service._resolve_active_model_id(),
        )
        service._inference_health.record(runtime_key, outcome="lease_expired", latency_seconds=1.0)

        service.register_gpu_unhealthy_signal("live_lease_expiry", event_id="evt-one-lease")

        assert service._inference_health.verdict(runtime_key) == "healthy"
        service._load_runtime_fallback_bird_model.assert_not_called()

        await service.shutdown()


@pytest.mark.asyncio
async def test_register_gpu_unhealthy_signal_noop_off_openvino_intel_gpu(mock_tflite, mock_os_path_exists, monkeypatch):
    """Signals from non-OpenVINO-GPU runtimes must not trigger a model swap."""
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        monkeypatch.setattr(
            classifier_service_module,
            "CLASSIFIER_LIVE_GPU_LEASE_FALLBACK_THRESHOLD",
            1,
            raising=False,
        )
        service = ClassifierService()
        service._inference_backend = "onnxruntime"
        service._active_inference_provider = "cpu"
        service._image_execution_mode = "in_process"
        service._load_runtime_fallback_bird_model = MagicMock(model_path="", labels_path="")

        service.register_gpu_unhealthy_signal("maintenance_video_timeout")
        service._load_runtime_fallback_bird_model.assert_not_called()
        await service.shutdown()


@pytest.mark.asyncio
async def test_live_image_gpu_fallback_cooldown_comes_from_inference_health(
    mock_tflite, mock_os_path_exists, monkeypatch
):
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        monkeypatch.setattr(
            classifier_service_module,
            "CLASSIFIER_LIVE_GPU_LEASE_FALLBACK_THRESHOLD",
            2,
            raising=False,
        )
        service = ClassifierService()
        service._inference_backend = "openvino"
        service._active_inference_provider = "intel_cpu"
        service._image_execution_mode = "in_process"
        runtime_key = classifier_service_module.RuntimeKey.from_values(
            "openvino",
            "intel_gpu",
            service._resolve_active_model_id(),
        )
        service._inference_health.record(runtime_key, outcome="lease_expired", latency_seconds=1.0)
        service._inference_health.record(runtime_key, outcome="lease_expired", latency_seconds=1.0)
        service._publish_runtime_recovery(
            {
                "status": "recovered",
                "failed_backend": "openvino",
                "failed_provider": "intel_gpu",
                "failed_runtime": {
                    "backend": "openvino",
                    "provider": "intel_gpu",
                    "model_id": service._resolve_active_model_id(),
                },
                "recovered_backend": "openvino",
                "recovered_provider": "intel_cpu",
                "reason": "live_gpu_lease_expiry_fallback",
                "at": 123.0,
            }
        )

        status = service.get_status()
        last_recovery = status["inference_health"]["last_recovery"]
        gpu_runtime_snapshot = status["inference_health"]["runtimes"][
            f"openvino/intel_gpu/{service._resolve_active_model_id()}"
        ]

        assert last_recovery is not None
        assert last_recovery["recovered_provider"] == "intel_cpu"
        assert last_recovery["reason"] == "live_gpu_lease_expiry_fallback"
        assert status["live_image"]["recovery_active"] is True
        # Cooldown from inference_health.record(unhealthy) must propagate.
        assert gpu_runtime_snapshot["verdict"] == "unhealthy"
        assert (gpu_runtime_snapshot["cooldown_remaining_seconds"] or 0) > 0
        assert service._live_gpu_lease_fallback_cooldown_remaining() > 0
        assert service._live_gpu_lease_fallback_active() is True
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_status_exposes_additive_inference_health(mock_tflite, mock_os_path_exists):
    with patch.object(ClassifierService, "_init_bird_model", _stub_init_bird_model):
        service = ClassifierService()
        service._inference_backend = "openvino"
        service._active_inference_provider = "intel_gpu"

        status = service.get_status()

        assert status["inference_health"]["status"] == "ok"
        assert status["inference_health"]["runtimes"] == {}
        assert status["inference_health"]["last_recovery"] is None
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_health_exposes_additive_inference_health(mock_tflite, mock_os_path_exists):
    with patch.object(ClassifierService, "_init_bird_model", _stub_init_bird_model):
        service = ClassifierService()

        health = service.check_health()

        assert health["inference_health"]["status"] == "ok"
        assert health["inference_health"]["runtimes"] == {}
        await service.shutdown()


@pytest.mark.asyncio
async def test_coordinated_inference_records_inference_health_without_changing_results(
    mock_tflite, mock_os_path_exists
):
    with patch.object(ClassifierService, "_init_bird_model", _stub_init_bird_model):
        service = ClassifierService()
        service._inference_backend = "openvino"
        service._active_inference_provider = "intel_gpu"
        service._models["bird"].classify.return_value = []
        image = Image.new("RGB", (100, 100))

        results = await service.classify_async_background(
            image,
            camera_name="front",
            model_id="eu_medium_focalnet_b",
        )
        status = service.get_status()
        runtime = status["inference_health"]["runtimes"]["openvino/intel_gpu/eu_medium_focalnet_b"]

        assert results == []
        assert runtime["verdict"] == "healthy"
        assert runtime["samples"] == 1
        assert runtime["last_outcome"] == "ok"
        assert status["inference_health"]["last_recovery"] is None
        await service.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "outcome"),
    [
        (ClassificationLeaseExpiredError("live", "live_image_inference", 2), "lease_expired"),
        (ClassifierWorkerExitedError("worker exited after assignment"), "exception"),
    ],
)
async def test_coordinated_inference_excludes_worker_wait_from_failure_latency(
    mock_tflite, mock_os_path_exists, monkeypatch, error, outcome
):
    with patch.object(ClassifierService, "_init_bird_model", _stub_init_bird_model):
        service = ClassifierService()
    now = 100.0
    assigned_at = None
    monkeypatch.setattr(
        classifier_service_module,
        "time",
        types.SimpleNamespace(monotonic=lambda: now, time=classifier_service_module.time.time),
    )

    async def run():
        nonlocal now, assigned_at
        now += 30
        assigned_at = now
        now += 2
        raise error

    try:
        with pytest.raises(type(error)):
            await service._run_coordinated_inference(
                "live", "live_image_inference", run, inference_started_at=lambda: assigned_at
            )
        [runtime] = service._inference_health.snapshot()["runtimes"].values()
        assert runtime["last_outcome"] == outcome
        assert runtime["latency_health_seconds"]["p95"] == 2
    finally:
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_restores_gpu_after_live_lease_fallback_from_onnx_cpu(
    mock_tflite, mock_os_path_exists
):
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()

    cpu_model = _FallbackReadyModel([{"label": "CPU Bird", "score": 0.2, "index": 0}])
    gpu_model = _FallbackReadyModel([{"label": "GPU Bird", "score": 0.9, "index": 0}])
    service._models["bird"] = cpu_model
    service._inference_backend = "onnxruntime"
    service._active_inference_provider = "cpu"
    service._gpu_restore_not_before_monotonic = 0.0
    service._publish_runtime_recovery(
        {
            "status": "recovered",
            "failed_backend": "openvino",
            "failed_provider": "intel_gpu",
            "recovered_backend": "onnxruntime",
            "recovered_provider": "cpu",
            "detail": "Live OpenVINO Intel GPU inference exceeded lease repeatedly; using a safer live-image fallback during cooldown",
            "reason": "live_gpu_lease_expiry_fallback",
            "at": 123.0,
            "cooldown_seconds": 600,
        }
    )
    service._accel_caps = {
        "openvino_available": True,
        "intel_gpu_available": True,
        "intel_cpu_available": True,
        "ort_available": True,
    }

    original_provider = settings.classification.inference_provider
    settings.classification.inference_provider = "auto"
    try:
        with (
            patch.object(
                service,
                "_build_bird_model_for_backend",
                return_value=gpu_model,
            ) as mock_build,
            patch.object(
                service,
                "_resolve_active_bird_model_spec",
                return_value={
                    "model_path": "/tmp/model.onnx",
                    "labels_path": "/tmp/labels.txt",
                    "input_size": 384,
                    "preprocessing": None,
                    "runtime": "onnx",
                    "supported_inference_providers": ["cpu", "intel_cpu", "intel_gpu"],
                },
            ),
        ):
            results = service.classify(Image.new("RGB", (32, 32), color="white"))
    finally:
        settings.classification.inference_provider = original_provider

    assert results == [
        {"label": "GPU Bird", "score": 0.9, "index": 0, "input_source": "full_frame", "input_is_cropped": False}
    ]
    assert service._models["bird"] is gpu_model
    assert service._inference_backend == "openvino"
    assert service._active_inference_provider == "intel_gpu"
    assert service._runtime_gpu_restore_attempts == 1
    assert service._runtime_gpu_restore_successes == 1
    mock_build.assert_called()
    await service.shutdown()


@pytest.mark.asyncio
async def test_runtime_benchmark_seeds_inference_health_baseline(mock_tflite, mock_os_path_exists):
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()

    benchmark = service._record_runtime_benchmark(
        {
            "key": "openvino/intel_gpu",
            "backend": "openvino",
            "provider": "intel_gpu",
            "status": "passed",
            "candidate_latency_seconds": 0.125,
        }
    )
    runtime_key = classifier_service_module.RuntimeKey.from_values(
        "openvino",
        "intel_gpu",
        service._resolve_active_model_id(),
    )

    snapshot = service._inference_health.snapshot()
    runtime = snapshot["runtimes"][runtime_key.display()]

    assert benchmark["status"] == "passed"
    assert runtime["baseline_p95_latency_seconds"] == 0.125
    await service.shutdown()


@pytest.mark.asyncio
async def test_coordinated_inference_marks_latency_load_affected_under_pressure(mock_tflite, mock_os_path_exists):
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()

    service._inference_backend = "openvino"
    service._active_inference_provider = "intel_gpu"
    original_get_metrics = service._classification_admission.get_metrics
    call_count = 0

    def _pressure_once_then_real():
        nonlocal call_count
        call_count += 1
        metrics = original_get_metrics()
        if call_count <= 1:
            metrics["live"]["running"] = 1
        return metrics

    async def _runner():
        return [{"label": "Robin", "score": 0.9, "index": 0}]

    service._classification_admission.get_metrics = MagicMock(side_effect=_pressure_once_then_real)
    context = service._classification_admission_context(model_id="medium_birds")

    results = await service._run_coordinated_inference(
        "live",
        "live_image_inference",
        _runner,
        context=context,
    )
    runtime_key = classifier_service_module.RuntimeKey.from_values(
        "openvino",
        "intel_gpu",
        "medium_birds",
    )
    runtime = service._inference_health.snapshot()["runtimes"][runtime_key.display()]

    assert results == [{"label": "Robin", "score": 0.9, "index": 0}]
    assert runtime["latency_seconds"]["p95"] is not None
    assert runtime["latency_health_samples"] == 0
    assert runtime["load_affected_latency_samples"] == 1
    await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_classify_async_live_passes_custom_queue_timeout(mock_tflite, mock_os_path_exists):
    original_toggle = settings.classification.personalized_rerank_enabled
    settings.classification.personalized_rerank_enabled = False

    try:
        with (
            patch.object(ClassifierService, "_init_bird_model", return_value=None),
            patch("app.services.classifier_service.ModelInstance.load", return_value=True),
        ):
            service = ClassifierService()
            img = Image.new("RGB", (100, 100))

            with patch.object(
                service,
                "_run_live_image_inference",
                new=AsyncMock(return_value=[{"label": "Robin", "score": 0.92, "index": 0}]),
            ) as mock_run:
                results = await service.classify_async_live(
                    img,
                    camera_name="front",
                    queue_timeout_seconds=1.75,
                )

            assert results[0]["label"] == "Robin"
            assert mock_run.await_args.kwargs["queue_timeout_seconds"] == pytest.approx(1.75)
            await service.shutdown()
    finally:
        settings.classification.personalized_rerank_enabled = original_toggle


@pytest.mark.asyncio
async def test_classifier_service_isolates_video_work_from_image_executors(mock_tflite, mock_os_path_exists):
    class _FakeLoop:
        def __init__(self, real_loop):
            self.executors = []
            self._real_loop = real_loop

        async def run_in_executor(self, executor, func, *args):
            self.executors.append(executor)
            return func(*args)

        def create_task(self, coro):
            return self._real_loop.create_task(coro)

        def create_future(self):
            return self._real_loop.create_future()

    original_toggle = settings.classification.personalized_rerank_enabled
    settings.classification.personalized_rerank_enabled = False
    try:
        real_loop = asyncio.get_running_loop()
        with (
            patch.object(ClassifierService, "_init_bird_model", return_value=None),
            patch("app.services.classifier_service.ModelInstance.load", return_value=True),
            patch.object(ClassifierService, "classify", return_value=[{"label": "Robin", "score": 0.9, "index": 0}]),
            patch("app.services.classifier_service.asyncio.get_running_loop") as mock_get_loop,
        ):
            fake_loop = _FakeLoop(real_loop)
            mock_get_loop.return_value = fake_loop
            supervisor = MagicMock()
            supervisor.classify_video = AsyncMock(return_value=[{"label": "Robin", "score": 0.9, "index": 0}])
            supervisor.shutdown = AsyncMock()
            service = ClassifierService(supervisor=supervisor)

            img = Image.new("RGB", (100, 100))
            await service.classify_async(img, camera_name="front")
            await service.classify_async_background(img, camera_name="front")
            await service.classify_video_async("/tmp/demo.mp4", max_frames=5, camera_name="front")

            assert fake_loop.executors[0] is service._image_executor
            assert fake_loop.executors[1] is service._background_image_executor
            assert len(fake_loop.executors) == 2
            supervisor.classify_video.assert_awaited_once()
            assert service._image_executor is not service._video_executor
            assert service._background_image_executor is not service._video_executor
            assert service._background_image_executor is not service._image_executor
            await service.shutdown()
    finally:
        settings.classification.personalized_rerank_enabled = original_toggle


@pytest.mark.asyncio
async def test_classifier_service_accepts_input_context_and_normalizes_is_cropped(mock_tflite, mock_os_path_exists):
    class _InputContextAwareBirdModel:
        def __init__(self):
            self.loaded = True
            self.error = None
            self.labels = ["Robin"]
            self.seen_input_contexts = []

        def classify(self, image, input_context=None):
            self.seen_input_contexts.append(input_context)
            return [{"label": "Robin", "score": 0.91, "index": 0}]

    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()
        bird_model = _InputContextAwareBirdModel()
        service._models["bird"] = bird_model
        image = Image.new("RGB", (32, 32))

        sync_results = service.classify(image, input_context={"is_cropped": True})
        async_results = await service.classify_async(image, input_context={"is_cropped": "not-a-bool"})

        assert sync_results[0]["label"] == "Robin"
        assert async_results[0]["label"] == "Robin"
        assert bird_model.seen_input_contexts[0].is_cropped is True
        assert bird_model.seen_input_contexts[1].is_cropped is False
        await service.shutdown()


def test_video_frame_indices_bias_event_clips_toward_center():
    event_indices = _select_video_frame_indices(total_frames=120, sample_count=12, clip_variant="event")
    recording_indices = _select_video_frame_indices(total_frames=120, sample_count=12, clip_variant="recording")

    assert len(event_indices) == 12
    assert len(recording_indices) == 12
    assert event_indices[0] == 0
    assert event_indices[-1] == 119
    assert recording_indices[0] == 0
    assert recording_indices[-1] == 119

    event_center = sum(30 <= idx < 90 for idx in event_indices)
    recording_center = sum(30 <= idx < 90 for idx in recording_indices)

    assert event_center > recording_center


def test_video_frame_indices_cover_edges_for_recording_clips():
    recording_indices = _select_video_frame_indices(total_frames=180, sample_count=15, clip_variant="recording")

    assert len(recording_indices) == 15
    assert recording_indices[0] == 0
    assert recording_indices[-1] == 179
    assert any(idx < 36 for idx in recording_indices)
    assert any(idx >= 144 for idx in recording_indices)
    assert any(54 <= idx < 126 for idx in recording_indices)


def test_recording_sampler_does_not_fill_duplicate_targets_from_clip_start():
    recording_indices = _select_video_frame_indices(total_frames=700, sample_count=30, clip_variant="recording")

    assert len(recording_indices) == 30
    assert len(set(recording_indices.tolist())) == 30
    assert recording_indices[:4].tolist() != [0, 1, 2, 3]
    assert recording_indices[1] >= 10


def test_selected_video_frames_are_read_in_one_forward_pass():
    class _Capture:
        def __init__(self):
            self.reads = 0

        def read(self):
            frame = np.full((2, 2, 3), self.reads, dtype=np.uint8)
            self.reads += 1
            return True, frame

    capture = _Capture()

    selected = list(_read_selected_video_frames(capture, [0, 3, 7]))

    assert capture.reads == 8
    assert [(index, ok, int(frame[0, 0, 0])) for index, ok, frame in selected] == [
        (0, True, 0),
        (3, True, 3),
        (7, True, 7),
    ]


def test_video_consensus_counts_only_frames_where_dynamic_crop_exists(mock_tflite, mock_os_path_exists, monkeypatch):
    class _SparseCropBirdModel:
        loaded = True
        labels = ["Wood Pigeon", "Sparrowhawk"]

        def classify_raw(self, image):
            if image.size == (60, 60):
                return np.array([0.88, 0.12], dtype=np.float32)
            return np.array([0.34, 0.33], dtype=np.float32)

    class _SparseCropService:
        def __init__(self):
            self.calls = 0

        def get_status(self):
            return {"installed": True, "enabled_for_runtime": True}

        def generate_classification_candidate_crop(self, image):
            self.calls += 1
            if self.calls not in {1, 5, 9}:
                return {"crop_image": None, "reason": "no_candidate"}
            return {
                "crop_image": image.crop((20, 20, 80, 80)),
                "box": (20, 20, 80, 80),
                "confidence": 0.88,
                "reason": "selected",
            }

    class _TenFrameCapture:
        def __init__(self, _path):
            self._index = 0

        def isOpened(self):
            return True

        def get(self, prop):
            if prop == classifier_service_module.cv2.CAP_PROP_FRAME_COUNT:
                return 10
            if prop == classifier_service_module.cv2.CAP_PROP_FPS:
                return 10
            return 0

        def set(self, _prop, value):
            self._index = int(value)

        def read(self):
            if 0 <= self._index < 10:
                return True, np.full((100, 100, 3), 48 + self._index, dtype=np.uint8)
            return False, None

        def release(self):
            return None

    with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
        service = ClassifierService()
        service._models["bird"] = _SparseCropBirdModel()
        service._bird_crop_service = _SparseCropService()
        monkeypatch.setattr(classifier_service_module.cv2, "VideoCapture", _TenFrameCapture)
        monkeypatch.setattr(classifier_service_module.cv2, "cvtColor", lambda frame, _code: frame)
        monkeypatch.setattr(settings.classification, "min_confidence", 0.45)

        results = service.classify_video("/tmp/demo.mp4", max_frames=10)

        assert results[0]["label"] == "Wood Pigeon"
        assert results[0]["input_source"] == "model_crop"
        assert results[0]["temporal_evaluated_frames"] == 3


@pytest.mark.asyncio
async def test_classifier_service_classify_video_forwards_input_context_to_frame_classification(
    mock_tflite, mock_os_path_exists, monkeypatch
):
    frames = [
        np.full((8, 8, 3), 32, dtype=np.uint8),
        np.full((8, 8, 3), 64, dtype=np.uint8),
        np.full((8, 8, 3), 96, dtype=np.uint8),
    ]

    class _FakeCapture:
        def __init__(self, _path):
            self._index = 0

        def isOpened(self):
            return True

        def get(self, prop):
            import cv2

            if prop == cv2.CAP_PROP_FRAME_COUNT:
                return len(frames)
            return 0

        def set(self, _prop, value):
            self._index = int(value)

        def read(self):
            if 0 <= self._index < len(frames):
                frame = frames[self._index]
                self._index += 1
                return True, frame
            return False, None

        def release(self):
            return None

    seen_contexts = []

    def _fake_classify_raw(_image, input_context=None):
        seen_contexts.append(input_context)
        return np.array([0.8, 0.2], dtype=np.float32), service._models["bird"]

    with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
        service = ClassifierService()
        service._models["bird"] = MagicMock(model_path="", labels_path="", labels=["Robin", "Sparrow"])
        monkeypatch.setattr("cv2.VideoCapture", _FakeCapture)
        monkeypatch.setattr(service, "_classify_raw_with_runtime_recovery", _fake_classify_raw)

        results = service.classify_video(
            "/tmp/demo.mp4",
            max_frames=3,
            input_context={"is_cropped": False, "event_id": "evt-video"},
        )

        assert results[0]["label"] == "Robin"
        assert len(seen_contexts) == 3
        assert all(context.is_cropped is False for context in seen_contexts)
        assert all(getattr(context, "event_id", None) == "evt-video" for context in seen_contexts)
        await service.shutdown()


class _ThreeFrameCapture:
    def __init__(self, _path):
        self._index = 0

    def isOpened(self):
        return True

    def get(self, prop):
        if prop == classifier_service_module.cv2.CAP_PROP_FRAME_COUNT:
            return 3
        if prop == classifier_service_module.cv2.CAP_PROP_FPS:
            return 2
        return 0

    def set(self, _prop, value):
        self._index = int(value)

    def read(self):
        if 0 <= self._index < 3:
            frame = np.full((100, 100, 3), 48 + self._index, dtype=np.uint8)
            self._index += 1
            return True, frame
        return False, None

    def release(self):
        return None


@pytest.mark.asyncio
async def test_classify_video_compares_frigate_crop_when_model_crop_policy_is_disabled(
    mock_tflite, mock_os_path_exists, monkeypatch
):
    class _FrameAwareBirdModel:
        loaded = True
        labels = ["Wood Pigeon", "Sparrowhawk"]

        def __init__(self):
            self.seen_sizes = []

        def classify_raw(self, image):
            self.seen_sizes.append(image.size)
            if image.size == (100, 100):
                return np.array([0.34, 0.33], dtype=np.float32)
            return np.array([0.82, 0.18], dtype=np.float32)

    with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
        service = ClassifierService()
        model = _FrameAwareBirdModel()
        service._models["bird"] = model
        service._bird_crop_service = None
        monkeypatch.setattr(classifier_service_module.cv2, "VideoCapture", _ThreeFrameCapture)
        monkeypatch.setattr(classifier_service_module.cv2, "cvtColor", lambda frame, _code: frame)
        monkeypatch.setattr(settings.classification, "min_confidence", 0.45)
        monkeypatch.setattr(
            service,
            "_resolve_active_bird_model_spec",
            lambda: {"crop_generator": {"enabled": False}},
        )

        results = service.classify_video(
            "/tmp/demo.mp4",
            max_frames=3,
            input_context={
                "is_cropped": False,
                "clip_start_timestamp": 100.0,
                "event_id": "evt-distant-bird",
                "frigate_box": [0.1, 0.1, 0.78, 0.78],
            },
        )

        assert results[0]["label"] == "Wood Pigeon"
        assert results[0]["input_source"] == "frigate_hint_crop"
        assert results[0]["input_is_cropped"] is True
        assert model.seen_sizes.count((100, 100)) == 0
        assert model.seen_sizes.count((78, 78)) == 3
        assert model.seen_sizes.count((96, 96)) == 3
        await service.shutdown()


@pytest.mark.asyncio
async def test_classify_video_prioritizes_tracked_bird_when_full_frame_shows_another_species(
    mock_tflite, mock_os_path_exists, monkeypatch
):
    class _DisagreeingBirdModel:
        loaded = True
        labels = ["Wood Pigeon", "Sparrowhawk"]

        def classify_raw(self, image):
            if image.size == (100, 100):
                return np.array([0.91, 0.09], dtype=np.float32)
            return np.array([0.08, 0.92], dtype=np.float32)

    with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
        service = ClassifierService()
        service._models["bird"] = _DisagreeingBirdModel()
        service._bird_crop_service = None
        monkeypatch.setattr(classifier_service_module.cv2, "VideoCapture", _ThreeFrameCapture)
        monkeypatch.setattr(classifier_service_module.cv2, "cvtColor", lambda frame, _code: frame)
        monkeypatch.setattr(settings.classification, "min_confidence", 0.45)

        results = service.classify_video(
            "/tmp/demo.mp4",
            max_frames=3,
            input_context={"is_cropped": False, "clip_start_timestamp": 100.0, "frigate_box": [0.1, 0.1, 0.78, 0.78]},
        )

        assert results[0]["label"] == "Sparrowhawk"
        assert results[0]["input_source"] == "frigate_hint_crop"
        await service.shutdown()


@pytest.mark.asyncio
async def test_classify_video_uses_full_frame_when_crop_hints_are_invalid(
    mock_tflite, mock_os_path_exists, monkeypatch
):
    class _FullFrameBirdModel:
        loaded = True
        labels = ["Wood Pigeon", "Sparrowhawk"]

        def classify_raw(self, _image):
            return np.array([0.81, 0.19], dtype=np.float32)

    with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
        service = ClassifierService()
        service._models["bird"] = _FullFrameBirdModel()
        service._bird_crop_service = None
        monkeypatch.setattr(classifier_service_module.cv2, "VideoCapture", _ThreeFrameCapture)
        monkeypatch.setattr(classifier_service_module.cv2, "cvtColor", lambda frame, _code: frame)
        monkeypatch.setattr(settings.classification, "min_confidence", 0.45)

        results = service.classify_video(
            "/tmp/demo.mp4",
            max_frames=3,
            input_context={"is_cropped": False, "frigate_box": [2.0, 2.0, 1.0, 1.0]},
        )

        assert results[0]["input_source"] == "full_frame"
        assert results[0]["input_is_cropped"] is False
        await service.shutdown()


@pytest.mark.asyncio
async def test_classify_video_uses_dynamic_model_crop_when_no_frigate_hint_exists(
    mock_tflite, mock_os_path_exists, monkeypatch
):
    class _FrameAwareBirdModel:
        loaded = True
        labels = ["Wood Pigeon", "Sparrowhawk"]

        def classify_raw(self, image):
            if image.size == (100, 100):
                return np.array([0.35, 0.34], dtype=np.float32)
            return np.array([0.84, 0.16], dtype=np.float32)

    class _CropService:
        def __init__(self):
            self.normal_calls = 0
            self.candidate_calls = 0

        def get_status(self):
            return {"installed": True, "enabled_for_runtime": True}

        def generate_classification_crop(self, image):
            self.normal_calls += 1
            return {"crop_image": None, "reason": "below_threshold"}

        def generate_classification_candidate_crop(self, image):
            self.candidate_calls += 1
            return {
                "crop_image": image.crop((20, 20, 80, 80)),
                "box": (20, 20, 80, 80),
                "confidence": 0.88,
                "reason": "selected",
            }

    with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
        service = ClassifierService()
        service._models["bird"] = _FrameAwareBirdModel()
        crop_service = _CropService()
        service._bird_crop_service = crop_service
        monkeypatch.setattr(classifier_service_module.cv2, "VideoCapture", _ThreeFrameCapture)
        monkeypatch.setattr(classifier_service_module.cv2, "cvtColor", lambda frame, _code: frame)
        monkeypatch.setattr(settings.classification, "min_confidence", 0.45)

        results = service.classify_video(
            "/tmp/demo.mp4",
            max_frames=3,
            input_context={"is_cropped": False, "event_id": "evt-model-crop"},
        )

        assert results[0]["input_source"] == "model_crop"
        assert results[0]["input_is_cropped"] is True
        assert crop_service.candidate_calls == 3
        assert crop_service.normal_calls == 0
        await service.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("reuse_scene", [False, True])
@pytest.mark.parametrize("missing_safe_open", [False, True])
async def test_classify_video_accepts_three_sparse_independent_model_crops_in_a_long_visit(
    mock_tflite, mock_os_path_exists, monkeypatch, tmp_path, reuse_scene, missing_safe_open
):
    import os

    if missing_safe_open:
        monkeypatch.delattr(os, "O_NOFOLLOW", raising=False)
    can_share_scene = bool(getattr(os, "O_NOFOLLOW", None))

    class _FrameAwareBirdModel:
        loaded = True
        labels = ["Wood Pigeon", "Sparrowhawk"]

        def classify_raw(self, image):
            if image.size == (60, 60):
                return np.array([0.88, 0.12], dtype=np.float32)
            return np.array([0.35, 0.34], dtype=np.float32)

    class _SparseCropService:
        def __init__(self):
            self.calls = 0

        def get_status(self):
            return {"installed": True, "enabled_for_runtime": True}

        def generate_classification_candidate_crop(self, image):
            self.calls += 1
            if self.calls not in {5, 15, 25}:
                return {"crop_image": None, "reason": "no_detection"}
            return {
                "crop_image": image.crop((20, 20, 80, 80)),
                "box": (20, 20, 80, 80),
                "detector_box": (20, 20, 80, 80),
                "confidence": 0.82,
                "reason": "selected",
            }

    class _ThirtyFrameCapture:
        def __init__(self, _path):
            self._index = 0

        def isOpened(self):
            return True

        def get(self, prop):
            if prop == classifier_service_module.cv2.CAP_PROP_FRAME_COUNT:
                return 30
            if prop == classifier_service_module.cv2.CAP_PROP_FPS:
                return 1
            return 0

        def set(self, _prop, value):
            self._index = int(value)

        def read(self):
            if not 0 <= self._index < 30:
                return False, None
            self._index += 1
            return True, np.zeros((100, 100, 3), dtype=np.uint8)

        def release(self):
            return None

    with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
        service = ClassifierService()
        service._models["bird"] = _FrameAwareBirdModel()
        service._bird_crop_service = _SparseCropService()
        monkeypatch.setattr(classifier_service_module.cv2, "VideoCapture", _ThirtyFrameCapture)
        monkeypatch.setattr(classifier_service_module.cv2, "cvtColor", lambda frame, _code: frame)
        monkeypatch.setattr(settings.classification, "min_confidence", 0.45)

        clip = tmp_path / "sparse-visit.mp4"
        clip.write_bytes(b"test decoder owns pixels")
        directory = tmp_path / "scenes"
        directory.mkdir()
        context = {"is_cropped": False, "include_video_diagnostics": True}
        if reuse_scene:
            context["_video_scene_directory"] = str(directory)
        results = service.classify_video(
            str(clip),
            max_frames=30,
            input_context=context,
        )

        assert results[0]["label"] == "Wood Pigeon"
        assert results[0]["input_source"] == "model_crop"
        diagnostics = results[-1]["_video_diagnostics"]
        assert diagnostics["sources"]["model_crop"]["evaluated_frames"] == 3
        assert diagnostics["sources"]["model_crop"]["independent_frames"] == 3
        assert diagnostics["sources"]["model_crop"]["top_candidates"][0]["supporting_frames"] == 3
        assert diagnostics["performance"]["decode_strategy"] == "sequential_forward"
        assert diagnostics["performance"]["candidate_counts"] == {
            "full_frame": 30,
            "model_crop": 3,
        }
        assert set(diagnostics["performance"]["stage_ms"]) == {
            "decode",
            "frame_preparation",
            "candidate_generation",
            "bird_inference",
            "total",
        }
        if reuse_scene:
            from app.services.video_scene_cache import VideoSceneCache

            cache = VideoSceneCache()
            assert diagnostics["performance"]["winning_scene"]["saved"] is can_share_scene
            assert cache.load(directory, clip, "event") is can_share_scene
            scene = cache.scene_for(clip, "event", results[0]["_video_snapshot_evidence"])
            if can_share_scene:
                assert scene is not None and scene.size == (100, 100)
            else:
                assert scene is None
                assert list(directory.iterdir()) == []
        await service.shutdown()


@pytest.mark.asyncio
async def test_video_model_crop_uses_frigate_hint_as_guided_search_region(
    mock_tflite, mock_os_path_exists, monkeypatch
):
    class _CropService:
        def __init__(self):
            self.guided_calls = []

        def get_status(self):
            return {"installed": True, "enabled_for_runtime": True}

        def generate_guided_classification_candidate_crop(self, image, *, search_box):
            self.guided_calls.append((image.size, search_box))
            return {
                "crop_image": image.crop((20, 20, 80, 80)),
                "box": (20, 20, 80, 80),
                "confidence": 0.88,
                "reason": "selected",
                "strategy": "frigate_guided",
            }

        def generate_classification_candidate_crop(self, _image):
            raise AssertionError("native candidate path should not run when a Frigate hint exists")

    with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
        service = ClassifierService()
        crop_service = _CropService()
        service._bird_crop_service = crop_service
        input_context = normalize_classification_input_context(
            {"is_cropped": False, "frigate_box": [0.1, 0.1, 0.78, 0.78]}
        )

        candidates = service._video_frame_candidates(
            Image.new("RGB", (100, 100), "white"),
            input_context=input_context,
        )

        assert [candidate.source for candidate in candidates] == ["full_frame", "frigate_hint_crop", "model_crop"]
        assert crop_service.guided_calls == [((100, 100), (1, 1, 97, 97))]
        await service.shutdown()


@pytest.mark.asyncio
async def test_video_frigate_hint_follows_time_aligned_tracking_path(mock_tflite, mock_os_path_exists):
    with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
        service = ClassifierService()
        context = normalize_classification_input_context(
            {
                "is_cropped": False,
                "frigate_box": [0.1, 0.1, 0.2, 0.2],
                "frigate_path_data": [
                    [[0.2, 0.3], 100.0],
                    [[0.8, 0.9], 102.0],
                ],
                "clip_start_timestamp": 100.0,
            }
        )

        first_box = tracked_frigate_box_for_frame(context, frame_offset_seconds=0.0)
        last_box = tracked_frigate_box_for_frame(context, frame_offset_seconds=2.0)
        unaligned_box = tracked_frigate_box_for_frame(context, frame_offset_seconds=1.0)

        assert first_box == pytest.approx([0.1, 0.1, 0.2, 0.2])
        assert last_box == pytest.approx([0.7, 0.7, 0.2, 0.2])
        assert unaligned_box is None
        await service.shutdown()


@pytest.mark.asyncio
async def test_video_withholds_pixel_tracking_size_when_detect_resolution_is_unknown(mock_tflite, mock_os_path_exists):
    with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
        service = ClassifierService()
        context = normalize_classification_input_context(
            {
                "is_cropped": False,
                "frigate_box": [10, 20, 30, 40],
                "frigate_path_data": [[[0.5, 0.6], 100.0]],
                "clip_start_timestamp": 100.0,
            }
        )

        tracked = tracked_frigate_box_for_frame(
            context,
            frame_offset_seconds=0.0,
            image_size=(100, 100),
        )

        assert tracked is None
        await service.shutdown()


@pytest.mark.asyncio
async def test_recording_frames_never_reuse_a_static_frigate_box_outside_its_tracking_time(
    mock_tflite, mock_os_path_exists
):
    with patch.object(ClassifierService, "_init_bird_model", new=_stub_init_bird_model):
        service = ClassifierService()
        context = normalize_classification_input_context(
            {
                "is_cropped": False,
                "clip_variant": "recording",
                "frigate_box": [0.1, 0.1, 0.2, 0.2],
                "frigate_region": [0.05, 0.05, 0.4, 0.4],
                "frigate_path_data": [[[0.8, 0.9], 102.0]],
                "clip_start_timestamp": 100.0,
            }
        )

        aligned = video_frame_input_context(context, frame_offset_seconds=2.0)
        unaligned = video_frame_input_context(context, frame_offset_seconds=8.0)

        assert input_context_extra(aligned, "frigate_box") == pytest.approx([0.7, 0.7, 0.2, 0.2])
        assert input_context_extra(aligned, "frigate_region") is None
        assert input_context_extra(unaligned, "frigate_box") is None
        assert input_context_extra(unaligned, "frigate_region") is None
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_applies_crop_when_enabled_and_input_is_not_cropped(mock_tflite, mock_os_path_exists):
    class _CropAwareBirdModel:
        def __init__(self):
            self.loaded = True
            self.error = None
            self.labels = ["Robin"]
            self.seen_images = []

        def classify(self, image, input_context=None):
            self.seen_images.append(image)
            return [{"label": "Robin", "score": 0.91, "index": 0}]

    class _FakeCropService:
        def __init__(self):
            self.calls = []

        def generate_crop(self, image):
            self.calls.append(image)
            return {
                "crop_image": Image.new("RGB", (8, 8), color="green"),
                "box": (1, 1, 9, 9),
                "confidence": 0.88,
                "reason": "selected",
            }

    with (
        patch.object(ClassifierService, "_init_bird_model", return_value=None),
        patch(
            "app.services.model_manager.model_manager.get_active_model_spec",
            return_value={
                "model_path": "/tmp/model.onnx",
                "labels_path": "/tmp/labels.txt",
                "input_size": 224,
                "preprocessing": {},
                "label_grouping": {},
                "runtime": "onnx",
                "crop_generator": {"enabled": True},
            },
        ),
    ):
        service = ClassifierService()
        bird_model = _CropAwareBirdModel()
        crop_service = _FakeCropService()
        service._models["bird"] = bird_model
        service._bird_crop_service = crop_service

        image = Image.new("RGB", (32, 32), color="red")
        results = service.classify(
            image,
            input_context={"is_cropped": False, "input_source": "full_frame"},
        )

        assert results[0]["label"] == "Robin"
        assert results[0]["input_source"] == "snapshot_model_crop"
        assert results[0]["input_is_cropped"] is True
        assert crop_service.calls == [image]
        assert bird_model.seen_images[0] is not image
        assert bird_model.seen_images[0].size == (8, 8)
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_skips_crop_when_input_is_already_cropped(mock_tflite, mock_os_path_exists):
    class _CropAwareBirdModel:
        def __init__(self):
            self.loaded = True
            self.error = None
            self.labels = ["Robin"]
            self.seen_images = []

        def classify(self, image, input_context=None):
            self.seen_images.append(image)
            return [{"label": "Robin", "score": 0.91, "index": 0}]

    class _FakeCropService:
        def __init__(self):
            self.calls = []

        def generate_crop(self, image):
            self.calls.append(image)
            return {"crop_image": Image.new("RGB", (8, 8), color="green"), "box": (1, 1, 9, 9), "reason": "selected"}

    with (
        patch.object(ClassifierService, "_init_bird_model", return_value=None),
        patch(
            "app.services.model_manager.model_manager.get_active_model_spec",
            return_value={
                "model_path": "/tmp/model.onnx",
                "labels_path": "/tmp/labels.txt",
                "input_size": 224,
                "preprocessing": {},
                "label_grouping": {},
                "runtime": "onnx",
                "crop_generator": {"enabled": True},
            },
        ),
    ):
        service = ClassifierService()
        bird_model = _CropAwareBirdModel()
        crop_service = _FakeCropService()
        service._models["bird"] = bird_model
        service._bird_crop_service = crop_service

        image = Image.new("RGB", (32, 32), color="red")
        results = service.classify(
            image,
            input_context={"is_cropped": True, "input_source": "frigate_snapshot_cropped"},
        )

        assert results[0]["label"] == "Robin"
        assert results[0]["input_source"] == "frigate_snapshot_cropped"
        assert results[0]["input_is_cropped"] is True
        assert crop_service.calls == []
        assert bird_model.seen_images[0] is image
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_skips_crop_when_manifest_disables_it(mock_tflite, mock_os_path_exists):
    class _CropAwareBirdModel:
        def __init__(self):
            self.loaded = True
            self.error = None
            self.labels = ["Robin"]
            self.seen_images = []

        def classify(self, image, input_context=None):
            self.seen_images.append(image)
            return [{"label": "Robin", "score": 0.91, "index": 0}]

    class _FakeCropService:
        def __init__(self):
            self.calls = []

        def generate_crop(self, image):
            self.calls.append(image)
            return {"crop_image": Image.new("RGB", (8, 8), color="green"), "box": (1, 1, 9, 9), "reason": "selected"}

    with (
        patch.object(ClassifierService, "_init_bird_model", return_value=None),
        patch(
            "app.services.model_manager.model_manager.get_active_model_spec",
            return_value={
                "model_path": "/tmp/model.onnx",
                "labels_path": "/tmp/labels.txt",
                "input_size": 224,
                "preprocessing": {},
                "label_grouping": {},
                "runtime": "onnx",
                "crop_generator": {"enabled": False},
            },
        ),
    ):
        service = ClassifierService()
        bird_model = _CropAwareBirdModel()
        crop_service = _FakeCropService()
        service._models["bird"] = bird_model
        service._bird_crop_service = crop_service

        image = Image.new("RGB", (32, 32), color="red")
        results = service.classify(
            image,
            input_context={"is_cropped": False, "input_source": "full_frame"},
        )

        assert results[0]["label"] == "Robin"
        assert results[0]["input_source"] == "full_frame"
        assert results[0]["input_is_cropped"] is False
        assert crop_service.calls == []
        assert bird_model.seen_images[0] is image
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_falls_back_to_original_image_when_crop_service_returns_no_crop(
    mock_tflite, mock_os_path_exists
):
    class _CropAwareBirdModel:
        def __init__(self):
            self.loaded = True
            self.error = None
            self.labels = ["Robin"]
            self.seen_images = []

        def classify(self, image, input_context=None):
            self.seen_images.append(image)
            return [{"label": "Robin", "score": 0.91, "index": 0}]

    class _FakeCropService:
        def __init__(self):
            self.calls = []

        def generate_crop(self, image):
            self.calls.append(image)
            return {"crop_image": None, "reason": "no_candidate"}

    with (
        patch.object(ClassifierService, "_init_bird_model", return_value=None),
        patch(
            "app.services.model_manager.model_manager.get_active_model_spec",
            return_value={
                "model_path": "/tmp/model.onnx",
                "labels_path": "/tmp/labels.txt",
                "input_size": 224,
                "preprocessing": {},
                "label_grouping": {},
                "runtime": "onnx",
                "crop_generator": {"enabled": True},
            },
        ),
    ):
        service = ClassifierService()
        bird_model = _CropAwareBirdModel()
        crop_service = _FakeCropService()
        service._models["bird"] = bird_model
        service._bird_crop_service = crop_service

        image = Image.new("RGB", (32, 32), color="red")
        results = service.classify(image, input_context={"is_cropped": False})

        assert results[0]["label"] == "Robin"
        assert crop_service.calls == [image]
        assert bird_model.seen_images[0] is image
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_continues_with_original_image_when_crop_generation_raises(
    mock_tflite, mock_os_path_exists
):
    class _CropAwareBirdModel:
        def __init__(self):
            self.loaded = True
            self.error = None
            self.labels = ["Robin"]
            self.seen_images = []

        def classify(self, image, input_context=None):
            self.seen_images.append(image)
            return [{"label": "Robin", "score": 0.91, "index": 0}]

    class _ExplodingCropService:
        def __init__(self):
            self.calls = []

        def generate_crop(self, image):
            self.calls.append(image)
            raise RuntimeError("crop boom")

    with (
        patch.object(ClassifierService, "_init_bird_model", return_value=None),
        patch(
            "app.services.model_manager.model_manager.get_active_model_spec",
            return_value={
                "model_path": "/tmp/model.onnx",
                "labels_path": "/tmp/labels.txt",
                "input_size": 224,
                "preprocessing": {},
                "label_grouping": {},
                "runtime": "onnx",
                "crop_generator": {"enabled": True},
            },
        ),
    ):
        service = ClassifierService()
        bird_model = _CropAwareBirdModel()
        crop_service = _ExplodingCropService()
        service._models["bird"] = bird_model
        service._bird_crop_service = crop_service

        image = Image.new("RGB", (32, 32), color="red")
        results = service.classify(image, input_context={"is_cropped": False})

        assert results[0]["label"] == "Robin"
        assert crop_service.calls == [image]
        assert bird_model.seen_images[0] is image
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_prefers_high_quality_source_before_crop_generation(mock_tflite, mock_os_path_exists):
    class _CropAwareBirdModel:
        def __init__(self):
            self.loaded = True
            self.error = None
            self.labels = ["Robin"]
            self.seen_images = []

        def classify(self, image, input_context=None):
            self.seen_images.append(image)
            return [{"label": "Robin", "score": 0.91, "index": 0}]

    class _FakeCropService:
        def __init__(self):
            self.calls = []

        def generate_crop(self, image):
            self.calls.append(image)
            return {
                "crop_image": Image.new("RGB", (12, 12), color="green"),
                "box": (1, 1, 13, 13),
                "confidence": 0.88,
                "reason": "selected",
            }

    class _FakeCropSourceResolver:
        def __init__(self):
            self.calls = []

        def resolve(self, image, *, input_context, source_preference):
            self.calls.append(
                {
                    "image": image,
                    "input_context": input_context,
                    "source_preference": source_preference,
                }
            )
            return Image.new("RGB", (48, 48), color="blue"), {"source_reason": "high_quality"}

    with (
        patch.object(ClassifierService, "_init_bird_model", return_value=None),
        patch(
            "app.services.model_manager.model_manager.get_active_model_spec",
            return_value={
                "model_path": "/tmp/model.onnx",
                "labels_path": "/tmp/labels.txt",
                "input_size": 224,
                "preprocessing": {},
                "label_grouping": {},
                "runtime": "onnx",
                "crop_generator": {"enabled": True, "source_preference": "high_quality"},
            },
        ),
    ):
        service = ClassifierService()
        bird_model = _CropAwareBirdModel()
        crop_service = _FakeCropService()
        crop_source_resolver = _FakeCropSourceResolver()
        service._models["bird"] = bird_model
        service._bird_crop_service = crop_service
        service._crop_source_resolver = crop_source_resolver

        image = Image.new("RGB", (32, 32), color="red")
        results = service.classify(image, input_context={"is_cropped": False, "event_id": "evt-1"})

        assert results[0]["label"] == "Robin"
        assert crop_source_resolver.calls[0]["image"] is image
        assert crop_source_resolver.calls[0]["source_preference"] == "high_quality"
        assert crop_service.calls[0].size == (48, 48)
        assert bird_model.seen_images[0].size == (12, 12)
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_falls_back_to_original_image_when_high_quality_source_resolution_fails(
    mock_tflite, mock_os_path_exists
):
    class _CropAwareBirdModel:
        def __init__(self):
            self.loaded = True
            self.error = None
            self.labels = ["Robin"]
            self.seen_images = []

        def classify(self, image, input_context=None):
            self.seen_images.append(image)
            return [{"label": "Robin", "score": 0.91, "index": 0}]

    class _FakeCropService:
        def __init__(self):
            self.calls = []

        def generate_crop(self, image):
            self.calls.append(image)
            return {"crop_image": None, "reason": "no_candidate"}

    class _ExplodingCropSourceResolver:
        def __init__(self):
            self.calls = []

        def resolve(self, image, *, input_context, source_preference):
            self.calls.append(
                {
                    "image": image,
                    "input_context": input_context,
                    "source_preference": source_preference,
                }
            )
            raise RuntimeError("hq source boom")

    with (
        patch.object(ClassifierService, "_init_bird_model", return_value=None),
        patch(
            "app.services.model_manager.model_manager.get_active_model_spec",
            return_value={
                "model_path": "/tmp/model.onnx",
                "labels_path": "/tmp/labels.txt",
                "input_size": 224,
                "preprocessing": {},
                "label_grouping": {},
                "runtime": "onnx",
                "crop_generator": {"enabled": True, "source_preference": "high_quality"},
            },
        ),
    ):
        service = ClassifierService()
        bird_model = _CropAwareBirdModel()
        crop_service = _FakeCropService()
        crop_source_resolver = _ExplodingCropSourceResolver()
        service._models["bird"] = bird_model
        service._bird_crop_service = crop_service
        service._crop_source_resolver = crop_source_resolver

        image = Image.new("RGB", (32, 32), color="red")
        results = service.classify(image, input_context={"is_cropped": False, "event_id": "evt-1"})

        assert results[0]["label"] == "Robin"
        assert crop_source_resolver.calls[0]["image"] is image
        assert crop_service.calls == [image]
        assert bird_model.seen_images[0] is image
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_uses_original_image_when_high_quality_source_has_no_crop_candidate(
    mock_tflite, mock_os_path_exists
):
    class _CropAwareBirdModel:
        def __init__(self):
            self.loaded = True
            self.error = None
            self.labels = ["Robin"]
            self.seen_images = []

        def classify(self, image, input_context=None):
            self.seen_images.append(image)
            return [{"label": "Robin", "score": 0.91, "index": 0}]

    class _FakeCropService:
        def __init__(self):
            self.calls = []

        def generate_crop(self, image):
            self.calls.append(image)
            return {"crop_image": None, "reason": "no_candidate"}

    class _FakeCropSourceResolver:
        def __init__(self):
            self.calls = []

        def resolve(self, image, *, input_context, source_preference):
            self.calls.append(
                {
                    "image": image,
                    "input_context": input_context,
                    "source_preference": source_preference,
                }
            )
            return Image.new("RGB", (48, 48), color="blue"), {"source_reason": "high_quality_snapshot"}

    with (
        patch.object(ClassifierService, "_init_bird_model", return_value=None),
        patch(
            "app.services.model_manager.model_manager.get_active_model_spec",
            return_value={
                "model_path": "/tmp/model.onnx",
                "labels_path": "/tmp/labels.txt",
                "input_size": 224,
                "preprocessing": {},
                "label_grouping": {},
                "runtime": "onnx",
                "crop_generator": {"enabled": True, "source_preference": "high_quality"},
            },
        ),
    ):
        service = ClassifierService()
        bird_model = _CropAwareBirdModel()
        crop_service = _FakeCropService()
        crop_source_resolver = _FakeCropSourceResolver()
        service._models["bird"] = bird_model
        service._bird_crop_service = crop_service
        service._crop_source_resolver = crop_source_resolver

        image = Image.new("RGB", (32, 32), color="red")
        results = service.classify(image, input_context={"is_cropped": False, "event_id": "evt-1"})

        assert results[0]["label"] == "Robin"
        assert crop_service.calls[0].size == (48, 48)
        assert bird_model.seen_images[0] is image
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_prefers_frigate_box_hint_before_detector(mock_tflite, mock_os_path_exists):
    class _CropAwareBirdModel:
        def __init__(self):
            self.loaded = True
            self.error = None
            self.labels = ["Robin"]
            self.seen_images = []

        def classify(self, image, input_context=None):
            self.seen_images.append(image)
            return [{"label": "Robin", "score": 0.91, "index": 0}]

    class _FakeCropService:
        def __init__(self):
            self.calls = []
            self.expand_ratio = 0.12
            self.min_crop_size = 96

        def generate_crop(self, image):
            self.calls.append(image)
            return {"crop_image": None, "reason": "no_candidate"}

    class _FakeCropSourceResolver:
        def resolve(self, image, *, input_context, source_preference):
            return Image.new("RGB", (400, 400), color="blue"), {"source_reason": "high_quality_snapshot"}

    with (
        patch.object(ClassifierService, "_init_bird_model", return_value=None),
        patch(
            "app.services.model_manager.model_manager.get_active_model_spec",
            return_value={
                "model_path": "/tmp/model.onnx",
                "labels_path": "/tmp/labels.txt",
                "input_size": 224,
                "preprocessing": {},
                "label_grouping": {},
                "runtime": "onnx",
                "crop_generator": {"enabled": True, "source_preference": "high_quality"},
            },
        ),
    ):
        service = ClassifierService()
        bird_model = _CropAwareBirdModel()
        crop_service = _FakeCropService()
        service._models["bird"] = bird_model
        service._bird_crop_service = crop_service
        service._crop_source_resolver = _FakeCropSourceResolver()

        image = Image.new("RGB", (32, 32), color="red")
        results = service.classify(
            image,
            input_context={
                "is_cropped": False,
                "event_id": "evt-1",
                "frigate_box": [0.25, 0.25, 0.5, 0.5],
            },
        )

        assert results[0]["label"] == "Robin"
        assert results[0]["input_source"] == "snapshot_frigate_hint_crop"
        assert results[0]["input_is_cropped"] is True
        assert crop_service.calls == []
        assert bird_model.seen_images[0].size == (248, 248)
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_restores_completed_frigate_crop_when_model_crop_policy_is_disabled(
    mock_tflite, mock_os_path_exists
):
    class _CropAwareBirdModel:
        def __init__(self):
            self.loaded = True
            self.error = None
            self.labels = ["Robin"]
            self.seen_images = []

        def classify(self, image, input_context=None):
            self.seen_images.append(image)
            return [{"label": "Robin", "score": 0.91, "index": 0}]

    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()
        bird_model = _CropAwareBirdModel()
        service._models["bird"] = bird_model
        service._bird_crop_service = None
        spec_resolver = MagicMock(return_value={"crop_generator": {"enabled": False}})
        service._resolve_active_bird_model_spec = spec_resolver

        image = Image.new("RGB", (800, 600), color="red")
        results = service.classify(
            image,
            input_context={
                "is_cropped": False,
                "event_id": "evt-completed",
                "input_source": "frigate_snapshot",
                "frigate_box": [0.25, 0.25, 0.25, 0.25],
                "restore_frigate_snapshot_crop": True,
            },
        )

        assert results[0]["label"] == "Robin"
        assert results[0]["input_source"] == "snapshot_frigate_hint_crop"
        assert results[0]["input_is_cropped"] is True
        assert results[0]["input_frame_size"] == [800, 600]
        assert results[0]["input_box"] == [150, 75, 450, 375]
        assert bird_model.seen_images[0].size == (300, 300)
        spec_resolver.assert_not_called()
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_never_restores_frigate_crop_over_known_crop(mock_tflite, mock_os_path_exists):
    class _CropAwareBirdModel:
        def __init__(self):
            self.loaded = True
            self.error = None
            self.labels = ["Robin"]
            self.seen_images = []

        def classify(self, image, input_context=None):
            self.seen_images.append(image)
            return [{"label": "Robin", "score": 0.91, "index": 0}]

    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()
        bird_model = _CropAwareBirdModel()
        service._models["bird"] = bird_model
        service._resolve_active_bird_model_spec = MagicMock(return_value={"crop_generator": {"enabled": True}})

        image = Image.new("RGB", (120, 120), color="red")
        results = service.classify(
            image,
            input_context={
                "is_cropped": True,
                "input_source": "frigate_snapshot_cropped",
                "frigate_box": [0.25, 0.25, 0.5, 0.5],
                "restore_frigate_snapshot_crop": True,
            },
        )

        assert bird_model.seen_images[0] is image
        assert results[0]["input_source"] == "frigate_snapshot_cropped"
        assert results[0]["input_is_cropped"] is True
        service._resolve_active_bird_model_spec.assert_not_called()
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_can_prefer_crop_model_before_frigate_hint(mock_tflite, mock_os_path_exists):
    class _CropAwareBirdModel:
        def __init__(self):
            self.loaded = True
            self.error = None
            self.labels = ["Robin"]
            self.seen_images = []

        def classify(self, image, input_context=None):
            self.seen_images.append(image)
            return [{"label": "Robin", "score": 0.91, "index": 0}]

    class _FakeCropService:
        def __init__(self):
            self.calls = []
            self.expand_ratio = 0.12
            self.min_crop_size = 96

        def generate_crop(self, image):
            self.calls.append(image)
            return {
                "crop_image": Image.new("RGB", (18, 20), color="green"),
                "box": (2, 3, 20, 23),
                "reason": "selected",
            }

    class _FakeCropSourceResolver:
        def resolve(self, image, *, input_context, source_preference):
            return Image.new("RGB", (400, 400), color="blue"), {"source_reason": "high_quality_snapshot"}

    with (
        patch.object(ClassifierService, "_init_bird_model", return_value=None),
        patch(
            "app.services.model_manager.model_manager.get_active_model_spec",
            return_value={
                "model_path": "/tmp/model.onnx",
                "labels_path": "/tmp/labels.txt",
                "input_size": 224,
                "preprocessing": {},
                "label_grouping": {},
                "runtime": "onnx",
                "crop_generator": {"enabled": True, "source_preference": "high_quality"},
            },
        ),
        patch("app.services.classifier_service.settings.classification.bird_crop_source_priority", "crop_model_first"),
    ):
        service = ClassifierService()
        bird_model = _CropAwareBirdModel()
        crop_service = _FakeCropService()
        service._models["bird"] = bird_model
        service._bird_crop_service = crop_service
        service._crop_source_resolver = _FakeCropSourceResolver()

        image = Image.new("RGB", (32, 32), color="red")
        results = service.classify(
            image,
            input_context={
                "is_cropped": False,
                "event_id": "evt-1",
                "frigate_box": [0.25, 0.25, 0.5, 0.5],
            },
        )

        assert results[0]["label"] == "Robin"
        assert len(crop_service.calls) == 1
        assert crop_service.calls[0].size == (400, 400)
        assert bird_model.seen_images[0].size == (18, 20)
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_resets_crop_generator_when_active_model_path_missing(
    mock_tflite, mock_os_path_exists
):
    with (
        patch.object(ClassifierService, "_init_bird_model", return_value=None),
        patch(
            "app.services.model_manager.model_manager.get_active_model_spec",
            return_value={
                "model_path": "/tmp/missing-model.onnx",
                "labels_path": "/tmp/missing-labels.txt",
                "input_size": 224,
                "preprocessing": {},
                "label_grouping": {},
                "runtime": "onnx",
                "crop_generator": {"enabled": True},
            },
        ),
        patch.object(
            ClassifierService,
            "_get_model_paths",
            return_value=("/tmp/bundled/model.tflite", "/tmp/bundled/labels.txt"),
        ),
        patch(
            "os.path.exists",
            side_effect=lambda path: False if path == "/tmp/missing-model.onnx" else True,
        ),
    ):
        service = ClassifierService()

        spec = service._resolve_active_bird_model_spec()

        assert spec["model_path"] == "/tmp/bundled/model.tflite"
        assert spec["labels_path"] == "/tmp/bundled/labels.txt"
        assert spec["crop_generator"]["enabled"] is False
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_forwards_input_context_through_subprocess_supervisor(
    mock_tflite, mock_os_path_exists
):
    class _FakeSupervisor:
        def __init__(self):
            self.calls = []

        async def classify(self, **kwargs):
            self.calls.append(kwargs)
            return [{"label": "Robin", "score": 0.93, "index": 0}]

    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService(supervisor=_FakeSupervisor())
        image = Image.new("RGB", (32, 32))

        results = await service._run_supervised_inference(
            "background",
            image,
            "front",
            "bird-model",
            {"is_cropped": True},
        )

        assert results[0]["label"] == "Robin"
        assert service._classifier_supervisor.calls[0]["input_context"]["is_cropped"] is True
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_classify_wildlife_async_forwards_input_context(mock_tflite, mock_os_path_exists):
    class _WildlifeModel:
        def __init__(self):
            self.loaded = True
            self.calls = []

        def classify(self, image, input_context=None):
            self.calls.append(input_context)
            return [{"label": "Sparrow", "score": 0.88, "index": 0}]

    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()
        wildlife = _WildlifeModel()
        service._models["wildlife"] = wildlife
        image = Image.new("RGB", (32, 32))

        results = await service.classify_wildlife_async(image, input_context={"is_cropped": True})

        assert results[0]["label"] == "Sparrow"
        assert wildlife.calls[0].is_cropped is True
        await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_video_progress_callback_failure_does_not_drop_results(
    mock_tflite, mock_os_path_exists
):
    original_toggle = settings.classification.personalized_rerank_enabled
    settings.classification.personalized_rerank_enabled = False

    class _LoadedBirdModel:
        loaded = True
        labels = ["Robin", "Blackbird"]

    class _FakeCapture:
        def __init__(self, _path):
            self._index = 0

        def isOpened(self):
            return True

        def get(self, prop):
            if prop == classifier_service_module.cv2.CAP_PROP_FRAME_COUNT:
                return 3
            if prop == classifier_service_module.cv2.CAP_PROP_FPS:
                return 2
            return 0

        def set(self, *_args):
            return True

        def read(self):
            if self._index >= 3:
                return False, None
            self._index += 1
            return True, np.zeros((16, 16, 3), dtype=np.uint8)

        def release(self):
            return None

    try:
        with (
            patch.object(ClassifierService, "_init_bird_model", return_value=None),
            patch("app.services.classifier_service.cv2.VideoCapture", _FakeCapture),
            patch("app.services.classifier_service.cv2.cvtColor", side_effect=lambda frame, _code: frame),
            patch.object(
                ClassifierService,
                "_classify_raw_with_runtime_recovery",
                return_value=(np.array([0.91, 0.09]), _LoadedBirdModel()),
            ),
        ):
            service = ClassifierService()
            service._models["bird"] = _LoadedBirdModel()

            def _broken_progress(**_kwargs):
                raise TimeoutError("simulated slow progress delivery")

            results = service.classify_video("/tmp/demo.mp4", max_frames=3, progress_callback=_broken_progress)

            assert results
            assert results[0]["label"] == "Robin"
            await service.shutdown()
    finally:
        settings.classification.personalized_rerank_enabled = original_toggle


def test_normalize_inference_provider_defaults_to_auto_for_invalid_value():
    assert normalize_inference_provider(None) == "auto"
    assert normalize_inference_provider("") == "auto"
    assert normalize_inference_provider("not-real") == "auto"


def test_resolve_inference_selection_auto_prefers_intel_gpu_then_cuda():
    caps = {
        "ort_available": True,
        "cuda_available": True,
        "openvino_available": True,
        "intel_gpu_available": True,
        "intel_cpu_available": True,
    }
    sel = resolve_inference_selection("auto", caps)
    assert sel.active_provider == "intel_gpu"
    assert sel.backend == "openvino"
    assert sel.openvino_device == "GPU"
    assert sel.fallback_reason is None


def test_provider_capability_contract_filters_image_and_orders_active_runtime_path():
    contract = provider_capability_contract(
        caps={
            "ort_available": True,
            "cuda_available": True,
            "openvino_available": True,
            "intel_cpu_available": True,
            "intel_gpu_available": True,
            "intel_npu_available": True,
        },
        packaged_providers=("cpu", "intel_cpu", "intel_gpu", "intel_npu"),
        supported_providers=["cpu", "intel_cpu", "intel_gpu", "intel_npu"],
        active_backend="openvino",
        active_provider="intel_npu",
    )

    assert contract == {
        "host_available_providers": ["intel_npu", "intel_cpu", "cpu", "intel_gpu"],
        "available_providers": ["intel_npu", "intel_cpu", "cpu", "intel_gpu"],
        "provider_preference_order": ["intel_npu", "intel_cpu", "cpu"],
    }
    assert "cuda" not in contract["available_providers"]


def test_provider_capability_contract_hides_hardware_the_active_model_cannot_run():
    contract = provider_capability_contract(
        caps={
            "ort_available": True,
            "cuda_available": False,
            "openvino_available": True,
            "intel_cpu_available": True,
            "intel_gpu_available": True,
            "intel_npu_available": True,
        },
        packaged_providers=("cpu", "intel_cpu", "intel_gpu", "intel_npu"),
        supported_providers=["cpu", "intel_cpu"],
        active_backend="openvino",
        active_provider="intel_cpu",
    )

    assert contract == {
        "host_available_providers": ["intel_cpu", "cpu", "intel_npu", "intel_gpu"],
        "available_providers": ["intel_cpu", "cpu"],
        "provider_preference_order": ["intel_cpu", "cpu"],
    }


def test_provider_capability_contract_keeps_cuda_fallback_order_truthful():
    contract = provider_capability_contract(
        caps={
            "ort_available": True,
            "cuda_available": True,
            "openvino_available": False,
            "intel_cpu_available": False,
            "intel_gpu_available": False,
            "intel_npu_available": False,
        },
        packaged_providers=("cpu", "cuda"),
        supported_providers=["cpu", "cuda"],
        active_backend="onnxruntime",
        active_provider="cuda",
    )

    assert contract == {
        "host_available_providers": ["cuda", "cpu"],
        "available_providers": ["cuda", "cpu"],
        "provider_preference_order": ["cuda", "cpu"],
    }


@pytest.mark.parametrize(
    "requested,caps,expected_provider,expected_backend,expected_device",
    [
        (
            "auto",
            {
                "ort_available": True,
                "cuda_available": True,
                "openvino_available": True,
                "intel_gpu_available": True,
                "intel_cpu_available": True,
            },
            "intel_gpu",
            "openvino",
            "GPU",
        ),
        (
            "auto",
            {
                "ort_available": True,
                "cuda_available": True,
                "openvino_available": False,
                "intel_gpu_available": False,
                "intel_cpu_available": False,
            },
            "cuda",
            "onnxruntime",
            None,
        ),
        (
            "auto",
            {
                "ort_available": True,
                "cuda_available": False,
                "openvino_available": True,
                "intel_gpu_available": True,
                "intel_cpu_available": True,
            },
            "intel_gpu",
            "openvino",
            "GPU",
        ),
        (
            "auto",
            {
                "ort_available": True,
                "cuda_available": False,
                "openvino_available": True,
                "intel_gpu_available": False,
                "intel_cpu_available": True,
            },
            "intel_cpu",
            "openvino",
            "CPU",
        ),
        (
            "auto",
            {
                "ort_available": True,
                "cuda_available": False,
                "openvino_available": False,
                "intel_gpu_available": False,
                "intel_cpu_available": False,
            },
            "cpu",
            "onnxruntime",
            None,
        ),
        (
            "cuda",
            {
                "ort_available": True,
                "cuda_available": True,
                "openvino_available": True,
                "intel_gpu_available": True,
                "intel_cpu_available": True,
            },
            "cuda",
            "onnxruntime",
            None,
        ),
        (
            "cuda",
            {
                "ort_available": True,
                "cuda_available": True,
                "openvino_available": False,
                "intel_gpu_available": False,
                "intel_cpu_available": False,
            },
            "cuda",
            "onnxruntime",
            None,
        ),
        (
            "cuda",
            {
                "ort_available": True,
                "cuda_available": False,
                "openvino_available": True,
                "intel_gpu_available": True,
                "intel_cpu_available": True,
            },
            "intel_gpu",
            "openvino",
            "GPU",
        ),
        (
            "cuda",
            {
                "ort_available": True,
                "cuda_available": False,
                "openvino_available": True,
                "intel_gpu_available": False,
                "intel_cpu_available": True,
            },
            "cpu",
            "onnxruntime",
            None,
        ),
        (
            "cuda",
            {
                "ort_available": True,
                "cuda_available": False,
                "openvino_available": False,
                "intel_gpu_available": False,
                "intel_cpu_available": False,
            },
            "cpu",
            "onnxruntime",
            None,
        ),
        (
            "intel_gpu",
            {
                "ort_available": True,
                "cuda_available": True,
                "openvino_available": True,
                "intel_gpu_available": True,
                "intel_cpu_available": True,
            },
            "intel_gpu",
            "openvino",
            "GPU",
        ),
        (
            "intel_gpu",
            {
                "ort_available": True,
                "cuda_available": True,
                "openvino_available": True,
                "intel_gpu_available": False,
                "intel_cpu_available": True,
            },
            "intel_cpu",
            "openvino",
            "CPU",
        ),
        (
            "intel_gpu",
            {
                "ort_available": True,
                "cuda_available": True,
                "openvino_available": False,
                "intel_gpu_available": False,
                "intel_cpu_available": False,
            },
            "cpu",
            "onnxruntime",
            None,
        ),
        (
            "cpu",
            {
                "ort_available": True,
                "cuda_available": True,
                "openvino_available": True,
                "intel_gpu_available": True,
                "intel_cpu_available": True,
            },
            "cpu",
            "onnxruntime",
            None,
        ),
        (
            "cpu",
            {
                "ort_available": False,
                "cuda_available": False,
                "openvino_available": True,
                "intel_gpu_available": True,
                "intel_cpu_available": True,
            },
            "intel_cpu",
            "openvino",
            "CPU",
        ),
    ],
)
def test_resolve_inference_selection_provider_matrix(
    requested,
    caps,
    expected_provider,
    expected_backend,
    expected_device,
):
    caps = {
        "cuda_provider_installed": bool(caps.get("cuda_available")),
        "cuda_hardware_available": bool(caps.get("cuda_available")),
        "cuda_probe_error": None,
        **caps,
    }
    sel = resolve_inference_selection(requested, caps)
    assert sel.active_provider == expected_provider
    assert sel.backend == expected_backend
    assert sel.openvino_device == expected_device


def test_resolve_inference_selection_cuda_falls_back_to_cpu_when_unavailable():
    caps = {
        "ort_available": True,
        "cuda_available": False,
        "cuda_provider_installed": False,
        "cuda_hardware_available": False,
        "cuda_probe_error": None,
        "openvino_available": False,
        "intel_gpu_available": False,
        "intel_cpu_available": False,
    }
    sel = resolve_inference_selection("cuda", caps)
    assert sel.active_provider == "cpu"
    assert sel.backend == "onnxruntime"
    assert sel.ort_providers == ("CPUExecutionProvider",)
    assert sel.fallback_reason is not None


def test_resolve_inference_selection_cuda_falls_back_to_openvino_gpu_when_available():
    caps = {
        "ort_available": True,
        "cuda_available": False,
        "cuda_provider_installed": False,
        "cuda_hardware_available": False,
        "cuda_probe_error": None,
        "openvino_available": True,
        "intel_gpu_available": True,
        "intel_cpu_available": True,
    }
    sel = resolve_inference_selection("cuda", caps)
    assert sel.active_provider == "intel_gpu"
    assert sel.backend == "openvino"
    assert sel.openvino_device == "GPU"
    assert "CUDA requested" in (sel.fallback_reason or "")


def test_resolve_inference_selection_cuda_falls_back_to_cpu_when_probe_fails():
    caps = {
        "ort_available": True,
        "cuda_available": False,
        "cuda_provider_installed": True,
        "cuda_hardware_available": True,
        "cuda_probe_error": "OSError: libcublasLt.so.12: cannot open shared object file",
        "openvino_available": False,
        "intel_gpu_available": False,
        "intel_cpu_available": False,
    }
    sel = resolve_inference_selection("cuda", caps)
    assert sel.active_provider == "cpu"
    assert sel.backend == "onnxruntime"
    assert sel.ort_providers == ("CPUExecutionProvider",)
    assert "failed runtime probe" in (sel.fallback_reason or "")
    assert "libcublasLt.so.12" in (sel.fallback_reason or "")


def test_resolve_inference_selection_cuda_probe_failure_uses_openvino_gpu_when_available():
    caps = {
        "ort_available": True,
        "cuda_available": False,
        "cuda_provider_installed": True,
        "cuda_hardware_available": True,
        "cuda_probe_error": "OSError: libcublasLt.so.12: cannot open shared object file",
        "openvino_available": True,
        "intel_gpu_available": True,
        "intel_cpu_available": True,
    }
    sel = resolve_inference_selection("cuda", caps)
    assert sel.active_provider == "intel_gpu"
    assert sel.backend == "openvino"
    assert sel.openvino_device == "GPU"
    assert "failed runtime probe" in (sel.fallback_reason or "")
    assert "libcublasLt.so.12" in (sel.fallback_reason or "")


def test_resolve_inference_selection_intel_gpu_falls_back_to_intel_cpu_when_possible():
    caps = {
        "ort_available": True,
        "cuda_available": False,
        "openvino_available": True,
        "intel_gpu_available": False,
        "intel_cpu_available": True,
    }
    sel = resolve_inference_selection("intel_gpu", caps)
    assert sel.active_provider == "intel_cpu"
    assert sel.backend == "openvino"
    assert sel.openvino_device == "CPU"
    assert sel.fallback_reason is not None


def test_resolve_inference_selection_auto_skips_intel_gpu_when_model_disallows_it():
    caps = {
        "ort_available": True,
        "cuda_available": False,
        "openvino_available": True,
        "intel_gpu_available": True,
        "intel_cpu_available": True,
    }

    sel = resolve_inference_selection("auto", caps, supported_providers=["cpu", "intel_cpu"])

    assert sel.active_provider == "intel_cpu"
    assert sel.backend == "openvino"
    assert sel.openvino_device == "CPU"
    assert sel.fallback_reason is None


@pytest.mark.asyncio
async def test_classifier_service_respects_artifact_provider_constraints(mock_os_path_exists):
    original_provider = settings.classification.inference_provider
    settings.classification.inference_provider = "auto"

    class _FakeOpenVINOModel:
        created_devices = []

        def __init__(self, *_args, device_name="CPU", **_kwargs):
            self.device_name = device_name
            self.loaded = False
            self.error = None
            self.labels = []
            _FakeOpenVINOModel.created_devices.append(device_name)

        def load(self):
            self.loaded = True
            return True

        def cleanup(self):
            return None

        def current_compile_properties(self):
            return {}

        def startup_self_test_status(self):
            return {"enabled": False, "ran": False, "error": None, "diagnostics": {}}

        def get_status(self):
            return {"loaded": self.loaded, "error": self.error}

    try:
        with (
            patch.object(
                classifier_service_module,
                "_detect_acceleration_capabilities",
                return_value={
                    "openvino_available": True,
                    "ort_available": True,
                    "intel_cpu_available": True,
                    "intel_gpu_available": True,
                    "cuda_available": False,
                },
            ),
            patch.object(
                ClassifierService,
                "_resolve_active_bird_model_spec",
                return_value={
                    "model_path": "/tmp/active/model.onnx",
                    "labels_path": "/tmp/active/labels.txt",
                    "input_size": 224,
                    "preprocessing": {},
                    "runtime": "onnx",
                    "supported_inference_providers": ["cpu", "intel_cpu"],
                },
            ),
            patch("app.services.classifier_service.OpenVINOModelInstance", _FakeOpenVINOModel),
        ):
            service = ClassifierService()
    finally:
        settings.classification.inference_provider = original_provider

    assert service._inference_backend == "openvino"
    assert service._active_inference_provider == "intel_cpu"
    assert _FakeOpenVINOModel.created_devices == ["CPU"]
    assert service._inference_fallback_reason is None
    await service.shutdown()


def test_detect_acceleration_capabilities_does_not_report_cuda_available_without_nvidia_device():
    with (
        patch("app.services.inference.runtimes.ONNX_AVAILABLE", True),
        patch("app.services.inference.runtimes.preload_onnxruntime_cuda_runtime_libraries") as mock_preload,
        patch("app.services.inference.runtimes.ort") as mock_ort,
        patch("app.services.classifier_service._detect_cuda_hardware_available", return_value=False),
    ):
        mock_ort.get_available_providers.return_value = ["CUDAExecutionProvider", "CPUExecutionProvider"]

        caps = _detect_acceleration_capabilities()

    assert caps["ort_available"] is True
    assert caps["cuda_provider_installed"] is True
    assert caps["cuda_available"] is False
    mock_preload.assert_called_once_with()


def test_detect_acceleration_capabilities_does_not_report_cuda_available_when_probe_fails():
    with (
        patch("app.services.inference.runtimes.ONNX_AVAILABLE", True),
        patch("app.services.inference.runtimes.preload_onnxruntime_cuda_runtime_libraries") as mock_preload,
        patch("app.services.inference.runtimes.ort") as mock_ort,
        patch("app.services.classifier_service._detect_cuda_hardware_available", return_value=True),
        patch(
            "app.services.classifier_service._probe_onnxruntime_cuda_provider_safe",
            return_value={"ok": False, "error": "OSError: libcublasLt.so.12: cannot open shared object file"},
        ),
    ):
        mock_ort.get_available_providers.return_value = ["CUDAExecutionProvider", "CPUExecutionProvider"]

        caps = _detect_acceleration_capabilities()

    assert caps["ort_available"] is True
    assert caps["cuda_provider_installed"] is True
    assert caps["cuda_hardware_available"] is True
    assert caps["cuda_available"] is False
    assert "libcublasLt.so.12" in (caps["cuda_probe_error"] or "")
    mock_preload.assert_called_once_with()


def test_detect_acceleration_capabilities_preloads_onnxruntime_cuda_runtime_before_provider_probe():
    events: list[str] = []

    def _record_preload():
        events.append("preload")

    def _record_provider_check():
        events.append("providers")
        return ["CUDAExecutionProvider", "CPUExecutionProvider"]

    with (
        patch("app.services.inference.runtimes.ONNX_AVAILABLE", True),
        patch(
            "app.services.inference.runtimes.preload_onnxruntime_cuda_runtime_libraries", side_effect=_record_preload
        ),
        patch("app.services.inference.runtimes.ort") as mock_ort,
        patch("app.services.classifier_service._detect_cuda_hardware_available", return_value=False),
    ):
        mock_ort.get_available_providers.side_effect = _record_provider_check
        _detect_acceleration_capabilities()

    assert events[:2] == ["preload", "providers"]


def test_openvino_import_supports_top_level_core_when_runtime_module_missing():
    fake_openvino = types.SimpleNamespace(Core=object, __version__="2026.0.0")

    def fake_import_module(name: str):
        if name == "openvino.runtime":
            raise ModuleNotFoundError("No module named 'openvino.runtime'")
        if name == "openvino":
            return fake_openvino
        raise AssertionError(f"unexpected import: {name}")

    with patch("importlib.import_module", side_effect=fake_import_module):
        support = runtimes.detect_openvino_support()

    assert support["available"] is True
    assert support["core_class"] is object
    assert support["version"] == "2026.0.0"
    assert support["import_path"] == "openvino.Core"


def test_reconcile_ort_active_provider_downgrades_cuda_when_session_is_cpu_only():
    active, reason = reconcile_ort_active_provider(
        requested_active_provider="cuda",
        session_providers=["CPUExecutionProvider"],
    )
    assert active == "cpu"
    assert reason is not None
    assert "without CUDAExecutionProvider" in reason


def test_probe_openvino_gpu_plugin_error_safe_reports_nonzero_subprocess_exit():
    completed = types.SimpleNamespace(returncode=139, stdout="", stderr="")
    with patch("app.services.classifier_service.subprocess.run", return_value=completed):
        err = _probe_openvino_gpu_plugin_error_safe()
    assert err is not None
    assert "exit code 139" in err


def test_probe_onnxruntime_cuda_provider_safe_reports_nonzero_subprocess_exit():
    completed = types.SimpleNamespace(returncode=139, stdout="", stderr="")
    with patch("app.services.classifier_service.subprocess.run", return_value=completed):
        result = _probe_onnxruntime_cuda_provider_safe()
    assert result["ok"] is False
    assert "exit code 139" in (result["error"] or "")


def test_probe_onnxruntime_cuda_provider_safe_uses_real_session_and_inference():
    observed: dict[str, object] = {}

    def _fake_run(args, **kwargs):
        observed["args"] = list(args)
        return types.SimpleNamespace(returncode=0, stdout='{"ok": true, "error": null}\n', stderr="")

    with patch("app.services.classifier_service.subprocess.run", side_effect=_fake_run):
        result = _probe_onnxruntime_cuda_provider_safe()

    script = str((observed.get("args") or [None, None, ""])[2])
    assert "preload_dlls" in script
    assert "InferenceSession" in script
    assert "sess.run" in script
    assert "CUDAExecutionProvider" in script
    assert result["ok"] is True


def test_preload_onnxruntime_cuda_runtime_libraries_uses_empty_directory_search():
    mock_ort = MagicMock()
    mock_ort.preload_dlls = MagicMock()

    with patch.object(runtimes, "ort", mock_ort):
        runtimes.preload_onnxruntime_cuda_runtime_libraries()

    mock_ort.preload_dlls.assert_called_once_with(directory="")


def test_preload_onnxruntime_cuda_runtime_libraries_noops_without_preload_api():
    mock_ort = types.SimpleNamespace()

    with patch.object(runtimes, "ort", mock_ort):
        runtimes.preload_onnxruntime_cuda_runtime_libraries()


def test_detect_acceleration_capabilities_uses_safe_openvino_device_probe():
    with (
        patch("app.services.inference.runtimes.ONNX_AVAILABLE", False),
        patch("app.services.inference.runtimes.OPENVINO_AVAILABLE", True),
        patch(
            "app.services.inference.runtimes.OpenVINOCore",
            side_effect=AssertionError("must not instantiate OpenVINO Core in-process"),
        ),
        patch(
            "app.services.classifier_service._probe_openvino_devices_safe",
            return_value={
                "ok": True,
                "devices": ["CPU", "GPU"],
                "error": None,
                "gpu_probe_error": None,
            },
        ),
    ):
        caps = _detect_acceleration_capabilities()

    assert caps["openvino_available"] is True
    assert caps["openvino_devices"] == ["CPU", "GPU"]
    assert caps["intel_cpu_available"] is True
    assert caps["intel_gpu_available"] is True


def test_summarize_openvino_load_error_includes_unsupported_ops():
    err = (
        "Failed to load OpenVINO model: Exception from src/inference/src/cpp/core.cpp:93:\n"
        "OpenVINO does not support the following ONNX operations: "
        "SequenceEmpty, ConcatFromSequence, SequenceInsert"
    )
    msg = _summarize_openvino_load_error(err, "GPU")
    assert "unsupported ONNX ops" in msg
    assert "SequenceEmpty" in msg
    assert "ConcatFromSequence" in msg
    assert "SequenceInsert" in msg
    assert "using ONNX Runtime CPU" in msg


def test_extract_openvino_unsupported_ops_parses_list():
    err = (
        "Exception from src/inference/src/cpp/core.cpp:93:\n"
        "OpenVINO does not support the following ONNX operations: "
        "SequenceEmpty, ConcatFromSequence, SequenceInsert"
    )
    ops = _extract_openvino_unsupported_ops(err)
    assert ops == ["SequenceEmpty", "ConcatFromSequence", "SequenceInsert"]


def test_summarize_openvino_load_error_truncates_long_error_text():
    err = "Failed to load OpenVINO model: " + ("x" * 1000)
    msg = _summarize_openvino_load_error(err, "CPU")
    assert "OpenVINO CPU could not compile this model on this host" in msg
    assert "using ONNX Runtime CPU" in msg
    assert len(msg) < 420


def test_classifier_status_exposes_openvino_model_compile_diagnostics():
    caps = {
        "ort_available": True,
        "cuda_provider_installed": False,
        "cuda_hardware_available": False,
        "cuda_available": False,
        "openvino_available": True,
        "openvino_version": "2026.0.0",
        "openvino_import_path": "openvino.Core",
        "openvino_import_error": None,
        "openvino_probe_error": None,
        "openvino_gpu_probe_error": None,
        "intel_gpu_available": True,
        "intel_cpu_available": True,
        "openvino_devices": ["CPU", "GPU"],
        "dev_dri_present": True,
        "dev_dri_entries": ["card0", "renderD128"],
        "process_uid": 1000,
        "process_gid": 1000,
        "process_groups": [44, 992],
    }

    with (
        patch.object(ClassifierService, "_init_bird_model", return_value=None),
        patch("app.services.classifier_service._detect_acceleration_capabilities", return_value=caps),
    ):
        service = ClassifierService()

    service._openvino_model_compile_ok = False
    service._openvino_model_compile_device = "GPU"
    service._openvino_model_compile_error = "unsupported ONNX ops: SequenceEmpty"
    service._openvino_model_compile_unsupported_ops = ["SequenceEmpty"]
    status = service.get_status()

    assert status["openvino_model_compile_ok"] is False
    assert status["openvino_model_compile_device"] == "GPU"
    assert "SequenceEmpty" in (status["openvino_model_compile_error"] or "")
    assert status["openvino_model_compile_unsupported_ops"] == ["SequenceEmpty"]


@pytest.mark.asyncio
async def test_classifier_status_exposes_image_flavor_and_provider_mismatch(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("YAWAMF_IMAGE_FLAVOR", "cpu")
    original_provider = settings.classification.inference_provider
    settings.classification.inference_provider = "cuda"

    try:
        with patch.object(ClassifierService, "_init_bird_model", return_value=None):
            service = ClassifierService()

        status = service.get_status()

        assert status["image_flavor"] == "cpu"
        assert status["packaged_inference_providers"] == ["cpu"]
        assert status["image_flavor_warning"] == "selected_provider_not_packaged"
        assert settings.classification.inference_provider == "cuda"
        await service.shutdown()
    finally:
        settings.classification.inference_provider = original_provider


@pytest.mark.asyncio
async def test_classifier_status_exposes_openvino_runtime_diagnostics_block():
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()

    service._image_execution_mode = "in_process"
    service._active_inference_provider = "intel_gpu"
    service._inference_backend = "openvino"
    service._publish_runtime_recovery(
        {
            "status": "recovered",
            "failed_backend": "openvino",
            "failed_provider": "GPU",
            "recovered_backend": "openvino",
            "recovered_provider": "intel_cpu",
            "detail": "non-finite logits",
            "at": 123.0,
            "diagnostics": {
                "compile_properties": {
                    "INFERENCE_PRECISION_HINT": "f32",
                    "NUM_STREAMS": "1",
                },
                "output_summary": {
                    "nan_count": 10000,
                    "finite_count": 0,
                },
            },
        }
    )
    service._models["bird"] = MagicMock(model_path="", labels_path="")
    service._models["bird"].get_status.return_value = {
        "loaded": True,
        "runtime": "openvino",
        "device": "GPU",
        "model_path": "/models/bird.onnx",
        "input_size": 384,
    }
    service._resolve_active_bird_model_spec = MagicMock(
        return_value={
            "model_path": "/models/bird.onnx",
            "labels_path": "/models/labels.txt",
            "input_size": 384,
            "preprocessing": {"mean": [0.1, 0.2, 0.3], "std": [0.4, 0.5, 0.6]},
            "runtime": "onnx",
        }
    )
    service._bird_model_artifact_metadata = {
        "model_sha256": "abc123",
        "weights_sha256": "def456",
        "producer_name": "pytorch",
        "producer_version": "2.9.1",
        "opset": [{"domain": "ai.onnx", "version": 18}],
    }
    service._bird_model_compatibility = {
        "devices": {
            "GPU": {
                "artifact_trust_state": "untrusted",
                "last_probe_status": "invalid_output",
            }
        }
    }

    status = service.get_status()

    assert status["openvino_runtime"]["selected_provider"] == "auto"
    assert status["openvino_runtime"]["active_provider"] == "intel_gpu"
    assert status["openvino_runtime"]["inference_backend"] == "openvino"
    assert status["openvino_runtime"]["gpu_settings"]["startup_self_test_enabled"] is True
    assert status["openvino_runtime"]["model"]["model_path"] == "/models/bird.onnx"
    assert status["openvino_runtime"]["model"]["input_size"] == 384
    assert status["openvino_runtime"]["model"]["preprocessing"]["mean"] == [0.1, 0.2, 0.3]
    assert status["openvino_runtime"]["model"]["model_sha256"] == "abc123"
    assert status["openvino_runtime"]["model"]["weights_sha256"] == "def456"
    assert status["openvino_runtime"]["model"]["producer_name"] == "pytorch"
    assert status["openvino_runtime"]["model"]["producer_version"] == "2.9.1"
    assert status["openvino_runtime"]["model"]["opset"] == [{"domain": "ai.onnx", "version": 18}]
    assert status["openvino_runtime"]["compatibility"]["devices"]["GPU"]["artifact_trust_state"] == "untrusted"
    assert status["openvino_runtime"]["compatibility"]["devices"]["GPU"]["last_probe_status"] == "invalid_output"
    last_recovery = status["inference_health"]["last_recovery"]
    assert last_recovery is not None
    assert last_recovery["diagnostics"]["compile_properties"]["INFERENCE_PRECISION_HINT"] == "f32"
    assert last_recovery["diagnostics"]["output_summary"]["nan_count"] == 10000
    await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_status_disables_gpu_startup_self_test_in_worker_process_mode():
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService(worker_process_mode=True)

    status = service.get_status()

    assert status["openvino_runtime"]["gpu_settings"]["startup_self_test_enabled"] is False
    await service.shutdown()


@pytest.mark.asyncio
async def test_probe_bird_runtime_updates_compatibility_state_from_probe_result():
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()

    service._resolve_active_bird_model_spec = MagicMock(
        return_value={
            "model_path": "/models/bird.onnx",
            "labels_path": "/models/labels.txt",
            "input_size": 384,
            "preprocessing": {"mean": [0.1, 0.2, 0.3], "std": [0.4, 0.5, 0.6]},
            "runtime": "onnx",
        }
    )

    fake_model = MagicMock()
    fake_model.load.return_value = True
    fake_model.error = None
    fake_model.current_compile_properties.return_value = {"INFERENCE_PRECISION_HINT": "f32"}
    fake_model.startup_self_test_status.return_value = {"enabled": True, "ran": True, "error": None, "diagnostics": {}}
    fake_model.probe.return_value = {
        "status": "invalid_output",
        "output_summary": {
            "shape": [1, 10000],
            "nan_count": 10000,
            "finite_count": 0,
            "invalid_output_kind": "all_nan",
        },
    }

    with patch("app.services.classifier_service.OpenVINOModelInstance", return_value=fake_model):
        report = service.probe_bird_runtime(device="GPU", synthetic_image=True)

    assert report["status"] == "invalid_output"
    assert report["output_summary"]["invalid_output_kind"] == "all_nan"
    assert service._bird_model_compatibility["devices"]["GPU"]["artifact_trust_state"] == "untrusted"
    assert service._bird_model_compatibility["devices"]["GPU"]["last_probe_status"] == "invalid_output"
    await service.shutdown()


@pytest.mark.asyncio
async def test_cpu_probe_does_not_overwrite_gpu_compatibility_state():
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()

    service._bird_model_compatibility = {
        "devices": {
            "GPU": {
                "artifact_trust_state": "untrusted",
                "last_probe_status": "invalid_output",
            }
        }
    }
    service._update_bird_model_compatibility(device="CPU", status="ok")

    assert service._bird_model_compatibility["devices"]["GPU"]["artifact_trust_state"] == "untrusted"
    assert service._bird_model_compatibility["devices"]["CPU"]["artifact_trust_state"] == "trusted"
    await service.shutdown()


def test_openvino_infer_output_tensor_uses_compiled_output_handle_and_preserves_nan_shape(mock_os_path_exists):
    infer_request = MagicMock()
    infer_request.infer.return_value = {"wrong": np.array([], dtype=np.float64)}
    compiled_model = MagicMock()
    compiled_model.outputs = ["output0"]
    compiled_model.create_infer_request.return_value = infer_request
    infer_request.infer.return_value = {"output0": np.full((1, 10000), np.nan, dtype=np.float32)}

    model = OpenVINOModelInstance(
        "bird",
        "/tmp/model.onnx",
        "/tmp/labels.txt",
        device_name="GPU",
    )
    model.loaded = True
    model.compiled_model = compiled_model
    model.input_name = "input"

    logits = model._infer_output_tensor(Image.new("RGB", (32, 32), color="white"))

    assert logits.shape == (1, 10000)
    assert np.isnan(logits).all()


def test_openvino_infer_output_tensor_can_run_during_startup_self_test_before_loaded_flag(mock_os_path_exists):
    infer_request = MagicMock()
    compiled_model = MagicMock()
    compiled_model.outputs = ["output0"]
    compiled_model.create_infer_request.return_value = infer_request
    infer_request.infer.return_value = {"output0": np.full((1, 10000), np.nan, dtype=np.float32)}

    model = OpenVINOModelInstance(
        "bird",
        "/tmp/model.onnx",
        "/tmp/labels.txt",
        device_name="GPU",
    )
    model.loaded = False
    model.compiled_model = compiled_model
    model.input_name = "input"

    logits = model._infer_output_tensor(Image.new("RGB", (32, 32), color="white"))

    assert logits.shape == (1, 10000)
    assert np.isnan(logits).all()


def test_openvino_classify_raw_preprocesses_each_image_once(mock_os_path_exists):
    infer_request = MagicMock()
    infer_request.infer.return_value = {"output0": np.array([[2.0, 1.0]], dtype=np.float32)}
    compiled_model = MagicMock()
    compiled_model.outputs = ["output0"]
    compiled_model.create_infer_request.return_value = infer_request
    compiled_model.inputs[0].get_partial_shape.side_effect = RuntimeError("shape unavailable")
    input_tensor = np.zeros((1, 3, 224, 224), dtype=np.float32)

    model = OpenVINOModelInstance(
        "bird",
        "/tmp/model.onnx",
        "/tmp/labels.txt",
        device_name="NPU",
    )
    model.loaded = True
    model.compiled_model = compiled_model
    model.input_name = "input"
    model.labels = ["Robin", "Sparrow"]
    model._preprocess = MagicMock(return_value=input_tensor)

    scores = model.classify_raw(Image.new("RGB", (32, 32), color="white"))

    assert scores.shape == (2,)
    model._preprocess.assert_called_once()
    infer_request.infer.assert_called_once_with({"input": input_tensor})


def test_openvino_gpu_startup_self_test_preserves_all_nan_output_diagnostics(mock_os_path_exists):
    model = OpenVINOModelInstance(
        "bird",
        "/tmp/model.onnx",
        "/tmp/labels.txt",
        device_name="GPU",
    )
    model.loaded = True
    model.compiled_model = MagicMock()
    model.input_name = "input"

    with patch.object(model, "_infer_output_tensor", return_value=np.full((1, 10000), np.nan, dtype=np.float32)):
        with pytest.raises(InvalidInferenceOutputError) as exc:
            model._run_gpu_startup_self_test()

    summary = exc.value.diagnostics["output_summary"]
    assert summary["shape"] == [1, 10000]
    assert summary["nan_count"] == 10000
    assert summary["invalid_output_kind"] == "all_nan"


@pytest.mark.asyncio
async def test_classifier_check_health_exposes_live_image_pressure():
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()

    service._live_image_admission_timeouts = 4
    service._classification_admission.get_metrics = MagicMock(
        return_value={  # type: ignore[method-assign]
            "live": {
                "capacity": 2,
                "queued": 0,
                "running": 1,
                "completed": 0,
                "failed": 0,
                "abandoned": 0,
                "rejected": 0,
                "oldest_running_age_seconds": 1.0,
            },
            "background": {
                "capacity": 1,
                "queued": 0,
                "running": 0,
                "completed": 0,
                "failed": 0,
                "abandoned": 0,
                "rejected": 0,
                "oldest_running_age_seconds": None,
            },
            "late_completions_ignored": 0,
            "recent_outcomes": [],
            "background_throttled": False,
            "closed": False,
        }
    )
    health = service.check_health()

    assert health["live_image"]["max_concurrent"] >= 1
    assert health["live_image"]["in_flight"] == 1
    assert health["live_image"]["admission_timeouts"] == 4
    await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_check_health_keeps_transient_live_saturation_out_of_degraded_status():
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()

    service._classification_admission.get_metrics = MagicMock(
        return_value={  # type: ignore[method-assign]
            "live": {
                "capacity": 2,
                "queued": 1,
                "running": 2,
                "completed": 0,
                "failed": 0,
                "abandoned": 0,
                "rejected": 0,
                "oldest_running_age_seconds": 1.0,
            },
            "background": {
                "capacity": 1,
                "queued": 0,
                "running": 0,
                "completed": 0,
                "failed": 0,
                "abandoned": 0,
                "rejected": 0,
                "oldest_running_age_seconds": None,
            },
            "late_completions_ignored": 0,
            "recent_outcomes": [],
            "background_throttled": True,
            "closed": False,
        }
    )

    health = service.check_health()

    assert health["live_image"]["pressure_level"] == "high"
    assert health["live_image"]["status"] == "ok"
    await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_get_admission_status_is_lightweight_and_exposes_throttle_state():
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()

    service._classification_admission.get_metrics = MagicMock(
        return_value={  # type: ignore[method-assign]
            "live": {
                "capacity": 2,
                "queued": 0,
                "running": 1,
                "completed": 0,
                "failed": 0,
                "abandoned": 0,
                "rejected": 0,
                "oldest_running_age_seconds": 0.5,
            },
            "background": {
                "capacity": 1,
                "queued": 3,
                "running": 0,
                "completed": 0,
                "failed": 0,
                "abandoned": 0,
                "rejected": 0,
                "oldest_queued_age_seconds": 12.5,
                "oldest_running_age_seconds": None,
            },
            "late_completions_ignored": 0,
            "recent_outcomes": [],
            "background_throttled": True,
            "background_starvation_relief_active": True,
            "closed": False,
        }
    )

    with patch(
        "app.services.classifier_service._detect_acceleration_capabilities",
        side_effect=AssertionError("should not probe runtimes"),
    ):
        status = service.get_admission_status()

    assert status["background_throttled"] is True
    assert status["background"]["queued"] == 3
    assert status["background"]["oldest_queued_age_seconds"] == pytest.approx(12.5)
    assert status["background_starvation_relief_active"] is True
    await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_check_health_exposes_supervisor_pool_state():
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()

    service._classifier_supervisor = MagicMock()
    service._classifier_supervisor.get_metrics.return_value = {
        "live": {
            "workers": 2,
            "restarts": 3,
            "last_exit_reason": "heartbeat_timeout",
            "circuit_open": True,
            "circuit_open_until_monotonic": 123.0,
        },
        "background": {
            "workers": 1,
            "restarts": 0,
            "last_exit_reason": None,
            "circuit_open": False,
            "circuit_open_until_monotonic": None,
        },
        "late_results_ignored": 4,
    }
    service._image_execution_mode = "subprocess"

    health = service.check_health()
    status = service.get_admission_status()

    assert health["execution_mode"] == "subprocess"
    assert health["worker_pools"]["live"]["workers"] == 2
    assert health["worker_pools"]["live"]["circuit_open"] is True
    assert health["live_image"]["status"] == "degraded"
    assert health["live_image"]["recovery_active"] is True
    assert status["worker_pools"]["live"]["restarts"] == 3
    assert status["late_results_ignored"] == 4
    await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_check_health_uses_worker_runtime_state_in_subprocess_mode():
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()

    service._classifier_supervisor = MagicMock()
    service._classifier_supervisor.get_metrics.return_value = {
        "live": {
            "workers": 2,
            "restarts": 1,
            "last_exit_reason": None,
            "last_runtime_recovery": {
                "status": "recovered",
                "failed_backend": "openvino",
                "failed_provider": "GPU",
                "recovered_backend": "openvino",
                "recovered_provider": "intel_cpu",
                "detail": "invalid probabilities",
                "at": 123.0,
            },
            "circuit_open": False,
            "circuit_open_until_monotonic": None,
        },
        "background": {
            "workers": 1,
            "restarts": 0,
            "last_exit_reason": None,
            "last_runtime_recovery": None,
            "circuit_open": False,
            "circuit_open_until_monotonic": None,
        },
        "late_results_ignored": 0,
    }
    service._image_execution_mode = "subprocess"
    service._classification_admission.get_metrics = MagicMock(
        return_value={
            "live": {
                "capacity": 2,
                "queued": 0,
                "running": 0,
                "completed": 0,
                "failed": 0,
                "abandoned": 0,
                "rejected": 0,
                "oldest_running_age_seconds": None,
            },
            "background": {
                "capacity": 1,
                "queued": 0,
                "running": 0,
                "completed": 0,
                "failed": 0,
                "abandoned": 0,
                "rejected": 0,
                "oldest_running_age_seconds": None,
            },
            "late_completions_ignored": 0,
            "recent_outcomes": [],
            "background_throttled": False,
            "closed": False,
        }
    )

    health = service.check_health()
    status = service.get_status()

    assert health["status"] == "ok"
    assert health["runtime_recovery"]["last_recovery"]["failed_provider"] == "GPU"
    assert status["inference_health"]["last_recovery"]["recovered_provider"] == "intel_cpu"
    await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_status_uses_video_worker_runtime_truth_in_subprocess_mode():
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()

    service._classifier_supervisor = MagicMock()
    service._classifier_supervisor.get_metrics.return_value = {
        "live": {
            "workers": 0,
            "restarts": 0,
            "last_exit_reason": None,
            "last_runtime_recovery": None,
            "circuit_open": False,
            "circuit_open_until_monotonic": None,
        },
        "background": {
            "workers": 0,
            "restarts": 0,
            "last_exit_reason": None,
            "last_runtime_recovery": None,
            "circuit_open": False,
            "circuit_open_until_monotonic": None,
        },
        "video": {
            "workers": 2,
            "restarts": 0,
            "last_exit_reason": None,
            "last_runtime_recovery": {
                "status": "recovered",
                "failed_backend": "openvino",
                "failed_provider": "GPU",
                "recovered_backend": "openvino",
                "recovered_provider": "intel_cpu",
                "detail": "bird inference produced no finite probabilities",
                "at": 456.0,
            },
            "circuit_open": False,
            "circuit_open_until_monotonic": None,
        },
        "late_results_ignored": 0,
    }
    service._image_execution_mode = "subprocess"
    service._active_inference_provider = "tflite"
    service._inference_backend = "tflite"

    status = service.get_status()

    assert status["selected_provider"] == "auto"
    assert status["active_provider"] == "intel_cpu"
    assert status["inference_backend"] == "openvino"
    assert status["inference_health"]["last_recovery"]["recovered_provider"] == "intel_cpu"
    await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_check_health_is_ok_before_lazy_subprocess_workers_start():
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()

    service._classifier_supervisor = MagicMock()
    service._classifier_supervisor.get_metrics.return_value = {
        "live": {
            "workers": 0,
            "restarts": 0,
            "last_exit_reason": None,
            "last_runtime_recovery": None,
            "circuit_open": False,
            "circuit_open_until_monotonic": None,
        },
        "background": {
            "workers": 0,
            "restarts": 0,
            "last_exit_reason": None,
            "last_runtime_recovery": None,
            "circuit_open": False,
            "circuit_open_until_monotonic": None,
        },
        "video": {
            "workers": 0,
            "restarts": 0,
            "last_exit_reason": None,
            "last_runtime_recovery": None,
            "circuit_open": False,
            "circuit_open_until_monotonic": None,
        },
        "late_results_ignored": 0,
    }
    service._image_execution_mode = "subprocess"
    service._classification_admission.get_metrics = MagicMock(
        return_value={
            "live": {
                "capacity": 2,
                "queued": 0,
                "running": 0,
                "completed": 0,
                "failed": 0,
                "abandoned": 0,
                "rejected": 0,
                "oldest_running_age_seconds": None,
            },
            "background": {
                "capacity": 1,
                "queued": 0,
                "running": 0,
                "completed": 0,
                "failed": 0,
                "abandoned": 0,
                "rejected": 0,
                "oldest_running_age_seconds": None,
            },
            "late_completions_ignored": 0,
            "recent_outcomes": [],
            "background_throttled": False,
            "closed": False,
        }
    )

    health = service.check_health()

    assert health["status"] == "ok"
    await service.shutdown()


@pytest.mark.asyncio
async def test_classifier_service_shutdown_closes_all_executors():
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()

    await service.shutdown()

    assert service._image_executor._shutdown is True
    assert service._live_image_executor._shutdown is True
    assert service._background_image_executor._shutdown is True
    assert service._video_executor._shutdown is True


@pytest.mark.parametrize("targets", [["Haemorhous mexicanus"], []])
def test_unknown_clip_timeline_cannot_search_for_the_event_species_in_unrelated_birds(monkeypatch, targets):
    service = ClassifierService.__new__(ClassifierService)

    class Detector:
        def generate_video_classification_candidate_crops(self, image, *, max_crops):
            return [
                {"crop_image": image.crop((75, 60, 85, 80)), "box": (75, 60, 85, 80)},
                {"crop_image": image.crop((24, 35, 29, 49)), "box": (24, 35, 29, 49)},
            ]

    service._bird_crop_service = Detector()
    monkeypatch.setattr(service, "_resolve_frigate_hint_crop", lambda image, **kwargs: None)
    context = normalize_classification_input_context(
        {
            "clip_variant": "event",
            "frigate_region": [0.17, 0.31, 0.17, 0.30],
            "frigate_box": [0.25, 0.35, 0.04, 0.14],
            "frigate_path_data": [[[0.27, 0.49], 100]],
            "event_target_labels": targets,
        }
    )
    frame_context = video_frame_input_context(context, frame_offset_seconds=14, image_size=(100, 100))
    candidates = service._video_frame_candidates(Image.new("RGB", (100, 100)), input_context=frame_context)
    assert "frigate_box" not in frame_context.model_dump()
    assert all(candidate.crop_box is not None for candidate in candidates)
    assert not any(candidate.crop_box == (75, 60, 85, 80) for candidate in candidates)
    assert any(candidate.crop_box == (24, 35, 29, 49) for candidate in candidates)
    assert candidates[0][0] == "frigate_region_crop"


@pytest.mark.parametrize("variant", ["event", "recording"])
def test_unknown_timeline_subject_region_includes_moving_path_without_precise_hints(variant):
    context = normalize_classification_input_context(
        {
            "clip_variant": variant,
            "frigate_box": [0.2, 0.3, 0.1, 0.2],
            "frigate_region": [0.1, 0.2, 0.3, 0.4],
            "frigate_path_data": [[[0.8, 0.9], 100], [[float("nan"), 0.5], 101], [[True, 0.5], 102]],
        }
    )
    frame = video_frame_input_context(context, frame_offset_seconds=1, image_size=(1000, 1000)).model_dump()
    assert frame["event_subject_region"] == pytest.approx([0.1, 0.2, 0.75, 0.7])
    assert "frigate_box" not in frame
    assert "frigate_region" not in frame


def test_video_does_not_apply_detect_pixel_hints_to_a_different_recording_resolution(monkeypatch):
    service = ClassifierService.__new__(ClassifierService)
    service._bird_crop_service = None
    monkeypatch.setattr(service, "_resolve_frigate_hint_crop", lambda image, **kwargs: None)
    context = normalize_classification_input_context(
        {
            "frigate_box": [326, 255, 378, 353],
            "frigate_region": [220, 230, 434, 444],
            "frigate_path_data": [[[0.27, 0.49], 100]],
            "clip_start_timestamp": 100,
        }
    )
    frame = video_frame_input_context(context, frame_offset_seconds=0, image_size=(3840, 2160))
    assert "event_subject_region" not in frame.model_dump()
    assert "frigate_box" not in frame.model_dump()
    assert service._video_frame_candidates(Image.new("RGB", (3840, 2160)), input_context=frame)[0][0] == "full_frame"


@pytest.mark.asyncio
async def test_a_video_result_carries_the_checksum_of_the_model_that_produced_it(
    mock_tflite,
    mock_os_path_exists,
    monkeypatch,
):
    """A video result can be applied after a model switch, and regional variants share a model id, so the
    result must name the producing weights itself."""
    model = types.SimpleNamespace(
        loaded=True, labels=["Baeolophus bicolor", "Cardinalis cardinalis"], loaded_artifact_sha256="c" * 64
    )
    with patch.object(ClassifierService, "_init_bird_model", return_value=None):
        service = ClassifierService()
    service._models["bird"] = model
    bird = Image.new("RGB", (40, 40), "blue")
    monkeypatch.setattr(
        service,
        "_video_frame_candidates",
        lambda image, **kwargs: [
            VideoFrameCandidate("full_frame", image, None),
            VideoFrameCandidate("model_crop", bird, (10, 20, 50, 60), (15, 25, 45, 55), 0.9),
        ],
    )
    monkeypatch.setattr(
        service,
        "_classify_raw_with_runtime_recovery",
        lambda image, **kwargs: (np.array([0.82, 0.18]) if image is bird else np.array([0.99, 0.01]), model),
    )
    monkeypatch.setattr(
        classifier_service_module,
        "_read_selected_video_frames",
        lambda cap, indices: iter((int(index), True, np.zeros((100, 100, 3), dtype=np.uint8)) for index in indices),
    )
    with patch("app.services.classifier_service.cv2.VideoCapture") as capture:
        capture.return_value.isOpened.return_value = True
        capture.return_value.get.side_effect = lambda prop: 30 if prop == 7 else 10
        result = service.classify_video("/tmp/clip.mp4", max_frames=5)[0]

    assert result["model_sha256"] == "c" * 64


def test_detect_acceleration_capabilities_reports_an_older_card_waiting_for_its_cudnn():
    """A GTX 10-series card (#1242) is detected, but CUDA stays off, with the reason, until the
    cuDNN it needs is in place; the bundled cuDNN probe would pass on it and then fail every
    convolution."""
    from app.utils.cuda_runtime import CudnnUnavailableError

    with (
        patch("app.services.inference.runtimes.ONNX_AVAILABLE", True),
        patch(
            "app.services.inference.runtimes.preload_onnxruntime_cuda_runtime_libraries",
            side_effect=CudnnUnavailableError("legacy_cudnn_missing", "needs an older cuDNN"),
        ),
        patch("app.services.inference.runtimes.ort") as mock_ort,
        patch("app.services.classifier_service._detect_cuda_hardware_available", return_value=True),
        patch("app.services.classifier_service.host_cudnn_choice", return_value="legacy"),
        patch("app.services.classifier_service._probe_onnxruntime_cuda_provider_safe") as probe,
    ):
        mock_ort.get_available_providers.return_value = ["CUDAExecutionProvider", "CPUExecutionProvider"]

        caps = _detect_acceleration_capabilities()

    assert caps["cuda_provider_installed"] is True
    assert caps["cuda_hardware_available"] is True
    assert caps["cuda_available"] is False
    assert caps["cuda_probe_error"] == "needs an older cuDNN"
    assert caps["cuda_library"]["choice"] == "legacy"
    assert caps["cuda_library"]["unavailable_reason"] == "legacy_cudnn_missing"
    assert caps["cuda_library"]["legacy"]["version"] == "9.10.2.21"
    probe.assert_not_called()


def test_cuda_probe_runs_a_convolution_on_the_cudnn_chosen_for_the_card(tmp_path):
    observed: dict[str, object] = {}

    def _fake_run(args, **kwargs):
        observed["args"] = list(args)
        observed["env"] = kwargs.get("env")
        return types.SimpleNamespace(returncode=0, stdout='{"ok": true, "error": null}\n', stderr="")

    with (
        patch("app.services.classifier_service.subprocess.run", side_effect=_fake_run),
        patch("app.services.classifier_service.host_cudnn_choice", return_value="legacy"),
        patch("app.services.classifier_service.installed_legacy_cudnn_dir", return_value=tmp_path),
    ):
        result = _probe_onnxruntime_cuda_provider_safe()

    script = str((observed.get("args") or [None, None, ""])[2])
    # An Identity probe never touches cuDNN, so it passed on cards whose convolutions all failed.
    assert "CONV_PROBE_MODEL" in script
    assert "YAWAMF_CUDNN_DIRECTORY" in script
    assert (observed["env"] or {}).get("YAWAMF_CUDNN_DIRECTORY") == str(tmp_path)
    assert result["ok"] is True
