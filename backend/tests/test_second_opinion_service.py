"""Unit tests for the on-demand isolated second-opinion worker service (#804)."""

import asyncio
from typing import Any

import pytest
from PIL import Image

from app.services.second_opinion_service import (
    SecondOpinionConfigError,
    SecondOpinionInferenceError,
    SecondOpinionModelNotInstalledError,
    SecondOpinionService,
)


class _FakeWorkerClient:
    def __init__(
        self,
        *,
        model_id_override: str,
        results: list[dict[str, Any]] | None = None,
        delay_seconds: float = 0.0,
        error_message: str | None = None,
        runtime: dict[str, Any] | None = None,
    ) -> None:
        self.model_id_override = model_id_override
        self._results = results or [{"label": "Cyanistes caeruleus", "score": 0.91, "index": 7}]
        self._delay_seconds = delay_seconds
        self._error_message = error_message
        self._runtime = runtime or {
            "inference_backend": "onnxruntime",
            "active_provider": "cpu",
            "model_id": model_id_override,
            "model_sha256": "abc123",
        }
        self.started = False
        self.terminated = False
        self.killed = False
        self.requests: list[dict[str, Any]] = []
        self._queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    async def start(self) -> None:
        self.started = True

    async def wait_until_ready(self, timeout_seconds: float = 5.0) -> None:
        return None

    async def send(self, message: dict[str, Any]) -> None:
        self.requests.append(message)

        async def _respond() -> None:
            if self._delay_seconds > 0:
                await asyncio.sleep(self._delay_seconds)
            if self._error_message:
                await self._queue.put(
                    {
                        "type": "error",
                        "worker_generation": message["worker_generation"],
                        "request_id": message["request_id"],
                        "work_id": message["work_id"],
                        "lease_token": message["lease_token"],
                        "error": self._error_message,
                    }
                )
            else:
                await self._queue.put(
                    {
                        "type": "result",
                        "worker_generation": message["worker_generation"],
                        "request_id": message["request_id"],
                        "work_id": message["work_id"],
                        "lease_token": message["lease_token"],
                        "results": list(self._results),
                        "runtime": dict(self._runtime),
                    }
                )

        asyncio.create_task(_respond())

    async def next_event(self) -> dict[str, Any]:
        return await self._queue.get()

    async def terminate(self) -> None:
        self.terminated = True

    async def kill(self) -> None:
        self.killed = True
        self.terminated = True

    def get_status(self) -> dict[str, Any]:
        return {
            "ready": self.started and not self.terminated,
            "transport_closed": self.terminated,
            "runtime": dict(self._runtime),
        }


class _FakeModelManager:
    def __init__(
        self,
        *,
        active_model_id: str = "small_birds",
        installed: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self.active_model_id = active_model_id
        self._installed = installed or {
            "convnext_large_inat21": {
                "model_id": "convnext_large_inat21",
                "name": "ConvNeXt Large (High Accuracy)",
                "runtime": "onnx",
                "model_path": "/data/models/convnext_large_inat21/model.onnx",
                "labels_path": "/data/models/convnext_large_inat21/labels.txt",
            },
            "rope_vit_b14_inat21": {
                "model_id": "rope_vit_b14_inat21",
                "name": "RoPE ViT-B14",
                "runtime": "onnx",
                "model_path": "/data/models/rope_vit_b14_inat21/model.onnx",
                "labels_path": "/data/models/rope_vit_b14_inat21/labels.txt",
            },
        }

    def is_classifier_installed(self, model_id: str) -> bool:
        return model_id in self._installed

    def get_model_spec(self, model_id: str) -> dict[str, Any] | None:
        return self._installed.get(model_id)

    def _get_registry_model_meta(self, model_id: str) -> dict[str, Any] | None:
        if model_id == "bird_crop_detector":
            return {"id": model_id, "name": "Bird Crop Detector", "artifact_kind": "crop_detector"}
        if model_id in self._installed:
            return {"id": model_id, "name": self._installed[model_id]["name"], "artifact_kind": "classifier"}
        return {"id": model_id, "name": model_id, "artifact_kind": "classifier"}


def _sample_image() -> Image.Image:
    return Image.new("RGB", (64, 64), color=(80, 120, 160))


@pytest.mark.asyncio
async def test_second_opinion_service_starts_cold_reuses_warm_worker_and_unloads_after_idle_ttl():
    spawned: list[_FakeWorkerClient] = []

    def factory(*, worker_name: str, worker_generation: int, model_id_override: str, heartbeat_timeout_seconds: float):
        worker = _FakeWorkerClient(model_id_override=model_id_override)
        spawned.append(worker)
        return worker

    manager = _FakeModelManager()
    service = SecondOpinionService(
        idle_ttl_seconds=0.05,
        worker_client_factory=factory,
        model_manager_instance=manager,
    )

    assert service.get_status()["warm"] is False
    assert spawned == []

    first = await service.classify(_sample_image(), model_id="convnext_large_inat21", camera_name="feeder")
    assert first.model_id == "convnext_large_inat21"
    assert first.runtime == "onnxruntime"
    assert first.provider == "cpu"
    assert len(spawned) == 1
    assert service.get_status()["warm"] is True

    second = await service.classify(_sample_image(), model_id="convnext_large_inat21", camera_name="feeder")
    assert second.model_id == "convnext_large_inat21"
    assert len(spawned) == 1
    assert len(spawned[0].requests) == 2

    await asyncio.sleep(0.1)
    assert spawned[0].terminated is True
    assert service.get_status()["warm"] is False


@pytest.mark.asyncio
async def test_second_opinion_service_serializes_concurrent_calls_and_never_spawns_two_workers():
    spawned: list[_FakeWorkerClient] = []

    def factory(*, worker_name: str, worker_generation: int, model_id_override: str, heartbeat_timeout_seconds: float):
        worker = _FakeWorkerClient(model_id_override=model_id_override, delay_seconds=0.04)
        spawned.append(worker)
        return worker

    service = SecondOpinionService(
        idle_ttl_seconds=5.0,
        worker_client_factory=factory,
        model_manager_instance=_FakeModelManager(),
    )

    try:
        res_a, res_b = await asyncio.gather(
            service.classify(_sample_image(), model_id="convnext_large_inat21"),
            service.classify(_sample_image(), model_id="convnext_large_inat21"),
        )
        assert len(spawned) == 1
        assert len(spawned[0].requests) == 2
        assert res_a.model_id == "convnext_large_inat21"
        assert res_b.model_id == "convnext_large_inat21"
    finally:
        await service.shutdown()


@pytest.mark.asyncio
async def test_second_opinion_service_replaces_worker_on_model_change_and_invalidate():
    spawned: list[_FakeWorkerClient] = []

    def factory(*, worker_name: str, worker_generation: int, model_id_override: str, heartbeat_timeout_seconds: float):
        worker = _FakeWorkerClient(model_id_override=model_id_override)
        spawned.append(worker)
        return worker

    service = SecondOpinionService(
        idle_ttl_seconds=30.0,
        worker_client_factory=factory,
        model_manager_instance=_FakeModelManager(),
    )

    await service.classify(_sample_image(), model_id="convnext_large_inat21")
    assert len(spawned) == 1
    assert spawned[0].terminated is False

    await service.classify(_sample_image(), model_id="rope_vit_b14_inat21")
    assert len(spawned) == 2
    assert spawned[0].terminated is True
    assert spawned[1].terminated is False

    await service.invalidate()
    assert spawned[1].terminated is True
    assert service.get_status()["warm"] is False


@pytest.mark.asyncio
async def test_second_opinion_service_validates_configuration_and_installation():
    manager = _FakeModelManager(active_model_id="small_birds")
    service = SecondOpinionService(model_manager_instance=manager)

    with pytest.raises(SecondOpinionConfigError):
        await service.classify(_sample_image(), model_id="small_birds")

    with pytest.raises(SecondOpinionConfigError):
        await service.classify(_sample_image(), model_id="bird_crop_detector")

    with pytest.raises(SecondOpinionModelNotInstalledError):
        await service.classify(_sample_image(), model_id="eva02_large_inat21")


@pytest.mark.asyncio
async def test_second_opinion_service_terminates_worker_on_timeout():
    spawned: list[_FakeWorkerClient] = []

    def factory(*, worker_name: str, worker_generation: int, model_id_override: str, heartbeat_timeout_seconds: float):
        worker = _FakeWorkerClient(model_id_override=model_id_override, delay_seconds=0.5)
        spawned.append(worker)
        return worker

    service = SecondOpinionService(
        idle_ttl_seconds=30.0,
        request_timeout_seconds=0.05,
        worker_client_factory=factory,
        model_manager_instance=_FakeModelManager(),
    )

    with pytest.raises(SecondOpinionInferenceError):
        await service.classify(_sample_image(), model_id="convnext_large_inat21")

    assert len(spawned) == 1
    assert spawned[0].killed is True
    assert service.get_status()["warm"] is False


@pytest.mark.asyncio
async def test_second_opinion_service_kills_worker_on_cancellation_during_startup_and_inference():
    startup_entered = asyncio.Event()
    startup_release = asyncio.Event()

    class _SlowStartWorker(_FakeWorkerClient):
        async def wait_until_ready(self, timeout_seconds: float = 5.0) -> None:
            startup_entered.set()
            await startup_release.wait()

    spawned_startup: list[_FakeWorkerClient] = []

    def slow_start_factory(
        *, worker_name: str, worker_generation: int, model_id_override: str, heartbeat_timeout_seconds: float
    ):
        worker = _SlowStartWorker(model_id_override=model_id_override)
        spawned_startup.append(worker)
        return worker

    service = SecondOpinionService(
        idle_ttl_seconds=30.0,
        ready_timeout_seconds=10.0,
        request_timeout_seconds=10.0,
        worker_client_factory=slow_start_factory,
        model_manager_instance=_FakeModelManager(),
    )

    startup_task = asyncio.create_task(service.classify(_sample_image(), model_id="convnext_large_inat21"))
    await asyncio.wait_for(startup_entered.wait(), timeout=2.0)
    startup_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await startup_task

    assert len(spawned_startup) == 1
    assert spawned_startup[0].killed is True
    assert service.get_status()["warm"] is False

    # Now cancel mid-inference on a ready worker and ensure it is killed and not leaked warm.
    spawned_infer: list[_FakeWorkerClient] = []

    def slow_infer_factory(
        *, worker_name: str, worker_generation: int, model_id_override: str, heartbeat_timeout_seconds: float
    ):
        worker = _FakeWorkerClient(model_id_override=model_id_override, delay_seconds=5.0)
        spawned_infer.append(worker)
        return worker

    infer_service = SecondOpinionService(
        idle_ttl_seconds=30.0,
        ready_timeout_seconds=10.0,
        request_timeout_seconds=10.0,
        worker_client_factory=slow_infer_factory,
        model_manager_instance=_FakeModelManager(),
    )
    infer_task = asyncio.create_task(infer_service.classify(_sample_image(), model_id="convnext_large_inat21"))
    await asyncio.sleep(0.05)
    infer_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await infer_task

    assert len(spawned_infer) == 1
    assert spawned_infer[0].killed is True
    assert infer_service.get_status()["warm"] is False


@pytest.mark.asyncio
async def test_second_opinion_service_invalidates_family_worker_on_regional_variant_delete():
    spawned: list[_FakeWorkerClient] = []
    manager = _FakeModelManager(
        active_model_id="convnext_large_inat21",
        installed={
            "small_birds": {
                "model_id": "small_birds",
                "name": "Small Birds",
                "runtime": "onnx",
                "model_path": "/data/models/small_birds/eu/model.onnx",
                "labels_path": "/data/models/small_birds/eu/labels.txt",
            }
        },
    )

    def factory(*, worker_name: str, worker_generation: int, model_id_override: str, heartbeat_timeout_seconds: float):
        worker = _FakeWorkerClient(model_id_override=model_id_override)
        spawned.append(worker)
        return worker

    service = SecondOpinionService(
        idle_ttl_seconds=30.0,
        worker_client_factory=factory,
        model_manager_instance=manager,
    )
    await service.classify(_sample_image(), model_id="small_birds")
    assert service.get_status()["warm"] is True

    await service.invalidate("small_birds/eu")
    assert spawned[0].terminated is True
    assert service.get_status()["warm"] is False


@pytest.mark.asyncio
async def test_second_opinion_service_rejects_unknown_and_traversal_model_ids():
    class _StrictManager(_FakeModelManager):
        def _get_registry_model_meta(self, model_id: str) -> dict[str, Any] | None:
            if model_id in self._installed:
                return {"id": model_id, "name": self._installed[model_id]["name"], "artifact_kind": "classifier"}
            return None

    service = SecondOpinionService(model_manager_instance=_StrictManager())
    with pytest.raises(SecondOpinionConfigError):
        await service.classify(_sample_image(), model_id="../../etc/passwd")


@pytest.mark.asyncio
async def test_second_opinion_service_emits_stage_callbacks_and_tracks_cold_start():
    spawned: list[_FakeWorkerClient] = []

    def factory(*, worker_name: str, worker_generation: int, model_id_override: str, heartbeat_timeout_seconds: float):
        worker = _FakeWorkerClient(model_id_override=model_id_override)
        spawned.append(worker)
        return worker

    service = SecondOpinionService(
        idle_ttl_seconds=30.0,
        worker_client_factory=factory,
        model_manager_instance=_FakeModelManager(),
    )

    try:
        cold_stages: list[tuple[str, bool]] = []
        cold_result = await service.classify(
            _sample_image(),
            model_id="convnext_large_inat21",
            on_stage=lambda stage, warm: cold_stages.append((stage, warm)),
        )
        assert cold_result.cold_start is True
        assert cold_stages == [("loading_model", False), ("classifying", False)]

        warm_stages: list[tuple[str, bool]] = []
        warm_result = await service.classify(
            _sample_image(),
            model_id="convnext_large_inat21",
            on_stage=lambda stage, warm: warm_stages.append((stage, warm)),
        )
        assert warm_result.cold_start is False
        assert warm_stages == [("classifying", True)]

        switch_stages: list[tuple[str, bool]] = []
        switch_result = await service.classify(
            _sample_image(),
            model_id="rope_vit_b14_inat21",
            on_stage=lambda stage, warm: switch_stages.append((stage, warm)),
        )
        assert switch_result.cold_start is True
        assert switch_stages == [("loading_model", False), ("classifying", False)]

        def _failing_callback(_stage: str, _warm: bool) -> None:
            raise RuntimeError("callback failure must not abort inference")

        resilient_result = await service.classify(
            _sample_image(),
            model_id="rope_vit_b14_inat21",
            on_stage=_failing_callback,
        )
        assert resilient_result.cold_start is False
        assert resilient_result.model_id == "rope_vit_b14_inat21"
    finally:
        await service.shutdown()


@pytest.mark.asyncio
async def test_second_opinion_service_idle_unload_policies_immediate_keep_loaded_and_live_update():
    from app.config import settings

    original_ttl = settings.classification.secondary_model_idle_unload_seconds
    spawned: list[_FakeWorkerClient] = []

    def factory(*, worker_name: str, worker_generation: int, model_id_override: str, heartbeat_timeout_seconds: float):
        worker = _FakeWorkerClient(model_id_override=model_id_override)
        spawned.append(worker)
        return worker

    service = SecondOpinionService(
        worker_client_factory=factory,
        model_manager_instance=_FakeModelManager(),
    )

    try:
        # 0 = unload immediately after each check.
        settings.classification.secondary_model_idle_unload_seconds = 0
        await service.classify(_sample_image(), model_id="convnext_large_inat21")
        assert len(spawned) == 1
        assert spawned[0].terminated is True
        assert service.get_status() == {"warm": False, "model_id": None, "idle_ttl_seconds": 0.0}

        # -1 = keep loaded (no idle unload timer).
        settings.classification.secondary_model_idle_unload_seconds = -1
        await service.classify(_sample_image(), model_id="convnext_large_inat21")
        assert len(spawned) == 2
        assert spawned[1].terminated is False
        assert service.get_status() == {
            "warm": True,
            "model_id": "convnext_large_inat21",
            "idle_ttl_seconds": None,
        }
        assert service._idle_task is None

        # Switching policy to 0 while warm unloads immediately via apply_idle_policy().
        settings.classification.secondary_model_idle_unload_seconds = 0
        await service.apply_idle_policy()
        assert spawned[1].terminated is True
        assert service.get_status()["warm"] is False

        # Switching from keep-loaded to a positive TTL schedules unload cleanly.
        settings.classification.secondary_model_idle_unload_seconds = -1
        await service.classify(_sample_image(), model_id="convnext_large_inat21")
        assert service.get_status()["warm"] is True
        settings.classification.secondary_model_idle_unload_seconds = 3600
        await service.apply_idle_policy()
        assert service.get_status() == {
            "warm": True,
            "model_id": "convnext_large_inat21",
            "idle_ttl_seconds": 3600.0,
        }
        assert service._idle_task is not None and not service._idle_task.done()

        # Switching back to keep-loaded cancels the pending timer while keeping worker warm.
        settings.classification.secondary_model_idle_unload_seconds = -1
        await service.apply_idle_policy()
        assert service._idle_task is None
        assert service.get_status()["warm"] is True
    finally:
        settings.classification.secondary_model_idle_unload_seconds = original_ttl
        await service.shutdown()
