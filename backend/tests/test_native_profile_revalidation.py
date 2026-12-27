import asyncio
import signal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.native_crash_quarantine import NativeCrashQuarantine, NativeCrashQuarantinedError
from app.services.native_profile_revalidation import NativeProfileRevalidation, RevalidationContext


@pytest.fixture
def environment(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.native_profile_revalidation.sys.platform", "linux")
    profile = {"model_id": "bird", "provider": "intel_gpu", "model_sha256": "weights", "runtime_signature": "runtime"}
    policy = NativeCrashQuarantine(lambda: dict(profile), root=tmp_path / "incidents")
    policy.record(profile, -signal.SIGSEGV)
    restore = AsyncMock()
    cleanup = AsyncMock()
    retire_recovery = AsyncMock()
    context = RevalidationContext(
        dict(profile), policy, restore, cleanup, "subprocess", retire_recovery=retire_recovery
    )

    def getter():
        return context

    probe = AsyncMock(
        return_value={
            "profile_fingerprint": policy._key(profile),
            "active_provider": "intel_gpu",
            "model_sha256": "weights",
            "images_checked": 3,
            "video_frames_checked": 3,
            "finite": True,
            "nondegenerate": True,
            "pipeline_checked": True,
        }
    )
    runner = NativeProfileRevalidation(context_getter=getter, probe=probe, audit_root=tmp_path / "audit")
    return SimpleNamespace(
        profile=profile,
        policy=policy,
        restore=restore,
        cleanup=cleanup,
        retire_recovery=retire_recovery,
        context=context,
        probe=probe,
        runner=runner,
        root=tmp_path,
    )


async def start(env):
    return await env.runner.start(env.policy._key(env.profile), [b"image1", b"image2", b"image3"], b"clip")


async def finish(env):
    await env.runner.wait()
    return env.runner.status()


@pytest.mark.asyncio
async def test_success_releases_after_probe_and_audit_then_retires_recovery_before_restore(environment):
    e = environment
    original = next((e.root / "incidents").glob("*.json")).read_bytes()
    order: list[str] = []

    original_probe = e.probe

    async def checked_probe(*args):
        with pytest.raises(NativeCrashQuarantinedError):
            e.policy.guard(e.profile)
        order.append("probe")
        return await original_probe(*args)

    original_audit = e.runner._audit

    async def checked_audit(outcome=None):
        if outcome == "probe_passed":
            with pytest.raises(NativeCrashQuarantinedError):
                e.policy.guard(e.profile)
            order.append("audit:probe_passed")
        return await original_audit(outcome)

    async def retire_recovery(profile):
        assert e.policy.guard(profile) == profile
        order.append("retire")

    async def restore():
        assert e.policy.guard(e.profile) == e.profile
        order.append("restore")

    e.runner._probe = checked_probe
    e.runner._audit = checked_audit
    e.context.retire_recovery = retire_recovery
    e.context.restore = restore
    await start(e)
    status = await finish(e)
    assert status.state == "succeeded"
    assert order == ["probe", "audit:probe_passed", "retire", "restore"]
    e.cleanup.assert_awaited_once()
    e.probe.assert_awaited_once()
    assert e.policy.guard(e.profile) == e.profile
    assert next((e.root / "incidents").glob("*.json")).read_bytes() == original
    assert list((e.root / "audit").glob("*.json"))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        {"finite": False},
        {"nondegenerate": False},
        {"pipeline_checked": False},
        {"images_checked": 0},
        {"video_frames_checked": 0},
        {"active_provider": "cpu"},
        {"model_sha256": "different"},
        {"profile_fingerprint": "different"},
    ],
)
async def test_invalid_probe_never_releases_profile(environment, change):
    e = environment
    e.probe.return_value.update(change)
    await start(e)
    assert (await finish(e)).state == "failed"
    e.restore.assert_not_awaited()
    with pytest.raises(NativeCrashQuarantinedError):
        e.policy.guard(e.profile)


@pytest.mark.asyncio
async def test_profile_change_during_restore_cannot_release_old_or_new_profile(environment):
    e = environment

    async def restore():
        e.context.profile = e.profile | {"model_id": "changed"}

    e.context.restore = restore
    await start(e)
    assert (await finish(e)).state == "superseded"
    with pytest.raises(NativeCrashQuarantinedError):
        e.policy.guard(e.profile)


@pytest.mark.asyncio
async def test_new_incident_during_probe_prevents_release(environment):
    e = environment

    async def probe(*_args):
        e.policy.remember(e.profile, -signal.SIGSEGV)
        return dict(e.probe.return_value)

    e.probe.side_effect = probe
    await start(e)
    assert (await finish(e)).state == "superseded"
    with pytest.raises(NativeCrashQuarantinedError):
        e.policy.guard(e.profile)


@pytest.mark.asyncio
async def test_a_crash_while_the_approval_is_saved_is_not_reported_as_a_disk_fault(environment, monkeypatch):
    e = environment
    save = e.policy.save_approval

    def crash_then_save(profile):
        e.policy.record(profile, -signal.SIGSEGV)
        return save(profile)

    monkeypatch.setattr(e.policy, "save_approval", crash_then_save)
    await start(e)
    status = await finish(e)

    assert status.state == "superseded"
    assert "/config" not in status.message
    with pytest.raises(NativeCrashQuarantinedError):
        e.policy.guard(e.profile)


@pytest.mark.asyncio
async def test_duplicate_start_coalesces_and_cancel_keeps_block(environment):
    e = environment
    entered = asyncio.Event()
    reaped = asyncio.Event()

    async def probe(*_args):
        entered.set()
        try:
            await asyncio.Future()
        finally:
            reaped.set()

    e.probe.side_effect = probe
    first = await start(e)
    await entered.wait()
    second = await start(e)
    assert second.attempt_id == first.attempt_id
    await e.runner.cancel(first.attempt_id)
    assert reaped.is_set()
    assert (await finish(e)).state == "cancelled"
    e.restore.assert_not_awaited()
    with pytest.raises(NativeCrashQuarantinedError):
        e.policy.guard(e.profile)


@pytest.mark.asyncio
async def test_stale_owner_fingerprint_is_refused_without_probe(environment):
    e = environment
    with pytest.raises(ValueError, match="changed"):
        await e.runner.start("stale", [b"one", b"two", b"three"], b"clip")
    e.probe.assert_not_awaited()


@pytest.mark.asyncio
async def test_probe_profile_is_frozen_against_in_place_setting_changes(environment):
    e = environment

    async def probe(context, *_args):
        e.context.profile["provider"] = "cpu"
        assert context.profile["provider"] == "intel_gpu"
        return dict(e.probe.return_value)

    e.probe.side_effect = probe
    await start(e)
    assert (await finish(e)).state == "superseded"
    e.restore.assert_not_awaited()


@pytest.mark.asyncio
async def test_incomplete_child_cleanup_disables_further_attempts(environment):
    from app.services.native_profile_probe import ProbeCleanupFailed

    e = environment
    e.probe.side_effect = ProbeCleanupFailed("not reaped")
    await start(e)
    assert (await finish(e)).state == "failed"
    assert (await e.runner.inspect()).profile.eligible is False
    with pytest.raises(ValueError, match="cleanup"):
        await start(e)
    assert e.probe.await_count == 1


@pytest.mark.asyncio
async def test_cancel_request_disconnect_waits_for_child_cleanup(environment):
    e = environment
    entered = asyncio.Event()
    cleaning = asyncio.Event()
    allow_cleanup = asyncio.Event()

    async def probe(*_args):
        entered.set()
        try:
            await asyncio.Future()
        finally:
            cleaning.set()
            await allow_cleanup.wait()

    e.probe.side_effect = probe
    first = await start(e)
    await entered.wait()
    request = asyncio.create_task(e.runner.cancel(first.attempt_id))
    await cleaning.wait()
    request.cancel()
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    try:
        assert not request.done()
        assert e.runner.status().state == "running"
    finally:
        allow_cleanup.set()
        await asyncio.gather(request, return_exceptions=True)
        await e.runner.wait()
    assert e.runner.status().state == "cancelled"


@pytest.mark.asyncio
async def test_prepare_never_launches_native_work_and_cancel_prevents_late_upload(environment):
    e = environment
    prepared = await e.runner.prepare(e.policy._key(e.profile))
    assert prepared.state == "uploading"
    e.probe.assert_not_awaited()
    assert (await e.runner.cancel(prepared.attempt_id)).state == "cancelled"
    with pytest.raises(ValueError, match="upload"):
        await e.runner.start_prepared(prepared.attempt_id, [b"one", b"two", b"three"], b"clip")
    e.probe.assert_not_awaited()


@pytest.mark.asyncio
async def test_new_incident_while_uploading_prevents_native_launch(environment):
    e = environment
    prepared = await e.runner.prepare(e.policy._key(e.profile))
    e.policy.remember(e.profile, -signal.SIGSEGV)
    with pytest.raises(ValueError, match="incident"):
        await e.runner.start_prepared(prepared.attempt_id, [b"one", b"two", b"three"], b"clip")
    e.probe.assert_not_awaited()


@pytest.mark.asyncio
async def test_changed_profile_while_uploading_prevents_native_launch(environment):
    e = environment
    prepared = await e.runner.prepare(e.policy._key(e.profile))
    e.context.profile = e.profile | {"provider": "cpu"}
    with pytest.raises(ValueError, match="profile"):
        await e.runner.start_prepared(prepared.attempt_id, [b"one", b"two", b"three"], b"clip")
    e.probe.assert_not_awaited()


@pytest.mark.asyncio
async def test_expired_reservation_never_launches_probe(environment, monkeypatch):
    e = environment
    prepared = await e.runner.prepare(e.policy._key(e.profile), attempt_id="known-request")
    deadline = e.runner._upload_deadline
    monkeypatch.setattr(
        "app.services.native_profile_revalidation.time", SimpleNamespace(monotonic=lambda: deadline + 1)
    )
    with pytest.raises(ValueError, match="upload"):
        await e.runner.start_prepared(prepared.attempt_id, [b"one", b"two", b"three"], b"clip")
    assert e.runner.status().state == "failed"
    e.probe.assert_not_awaited()


@pytest.mark.asyncio
async def test_shutdown_cancels_upload_without_native_work(environment):
    e = environment
    await e.runner.prepare(e.policy._key(e.profile))
    await e.runner.shutdown()
    assert e.runner.status().state == "cancelled"
    e.probe.assert_not_awaited()


@pytest.mark.asyncio
async def test_duplicate_prepare_is_idempotent_but_cannot_replace_another_attempt(environment):
    e = environment
    first = await e.runner.prepare(e.policy._key(e.profile), attempt_id="first")
    assert await e.runner.prepare(e.policy._key(e.profile), attempt_id="first") == first
    with pytest.raises(ValueError, match="active"):
        await e.runner.prepare(e.policy._key(e.profile), attempt_id="second")
    await e.runner.abandon_upload("second")
    assert e.runner.status().state == "uploading"


@pytest.mark.asyncio
async def test_audit_failure_cannot_release_a_profile(environment):
    e = environment
    e.runner._audit = AsyncMock(side_effect=OSError("fixture permission failure"))
    await start(e)
    assert (await finish(e)).state == "failed"
    e.probe.assert_not_awaited()
    with pytest.raises(NativeCrashQuarantinedError):
        e.policy.guard(e.profile)


@pytest.mark.asyncio
async def test_live_pressure_prevents_probe_without_changing_incidents(environment):
    e = environment
    e.context.pressure = lambda: "Bird classification needs the hardware."
    await start(e)
    assert (await finish(e)).state == "failed"
    e.probe.assert_not_awaited()
    e.restore.assert_not_awaited()


@pytest.mark.asyncio
async def test_only_one_upload_stream_can_claim_a_reserved_attempt(environment):
    e = environment
    attempt = await e.runner.prepare(e.policy._key(e.profile))
    e.runner.claim_upload(attempt.attempt_id)
    with pytest.raises(ValueError, match="upload in progress"):
        e.runner.claim_upload(attempt.attempt_id)
    await e.runner.abandon_upload(attempt.attempt_id)
    with pytest.raises(ValueError, match="no longer current"):
        e.runner.claim_upload(attempt.attempt_id)
    e.probe.assert_not_awaited()


@pytest.mark.asyncio
async def test_safe_probe_failure_reaches_owner_status_and_audit_without_releasing_profile(environment):
    import json
    from app.services.native_profile_probe_result import failure_message

    e = environment
    message = failure_message({"reason": "device_failure", "device_code": "CL_OUT_OF_RESOURCES"})
    e.probe.side_effect = ValueError(message)
    await start(e)
    status = await finish(e)
    assert status.state == "failed" and status.message == message
    assert "CL_OUT_OF_RESOURCES" in status.message
    e.restore.assert_not_awaited()
    with pytest.raises(NativeCrashQuarantinedError):
        e.policy.guard()
    audit = json.loads(next((e.root / "audit").glob("*.json")).read_text())
    assert audit["message"] == message and audit["state"] == "failed"


@pytest.mark.asyncio
async def test_unverifiable_incident_evidence_disables_check_and_refuses_upload(environment):
    e = environment
    next((e.root / "incidents").glob("*.json")).write_text("DUMMY-corrupt-incident")
    view = await e.runner.inspect()
    assert view.profile.blocked and not view.profile.eligible
    assert "could not be verified" in view.profile.reason
    with pytest.raises(ValueError, match="could not be verified"):
        await start(e)
    e.probe.assert_not_awaited()


@pytest.mark.asyncio
async def test_owner_inspection_checks_worker_approval_off_the_event_loop(environment, monkeypatch):
    import threading

    e = environment
    loop_thread = threading.get_ident()
    threads = []
    original = e.policy.worker_approval

    def inspect_approval(profile):
        threads.append(threading.get_ident())
        return original(profile)

    monkeypatch.setattr(e.policy, "worker_approval", inspect_approval)
    await e.runner.inspect()
    assert threads and all(thread != loop_thread for thread in threads)


@pytest.mark.asyncio
async def test_probe_passed_audit_failure_prevents_release_and_recovery_retirement(environment):
    e = environment
    original_audit = e.runner._audit

    async def fail_probe_passed(outcome=None):
        if outcome == "probe_passed":
            raise OSError("disk full")
        return await original_audit(outcome)

    e.runner._audit = fail_probe_passed
    await start(e)
    assert (await finish(e)).state == "failed"
    e.retire_recovery.assert_not_awaited()
    e.restore.assert_not_awaited()
    with pytest.raises(NativeCrashQuarantinedError):
        e.policy.guard(e.profile)


@pytest.mark.asyncio
async def test_cancel_during_restore_revokes_release_so_profile_stays_blocked(environment):
    e = environment
    entered = asyncio.Event()

    async def slow_restore():
        entered.set()
        await asyncio.Future()

    e.context.restore = slow_restore
    attempt = await start(e)
    await entered.wait()
    await e.runner.cancel(attempt.attempt_id)
    assert (await finish(e)).state == "cancelled"
    with pytest.raises(NativeCrashQuarantinedError):
        e.policy.guard(e.profile)


@pytest.mark.asyncio
async def test_new_incident_during_restore_revokes_release_and_marks_superseded(environment):
    e = environment

    async def crash_during_restore():
        e.policy.remember(e.profile, -signal.SIGSEGV)

    e.context.restore = crash_during_restore
    await start(e)
    assert (await finish(e)).state == "superseded"
    with pytest.raises(NativeCrashQuarantinedError):
        e.policy.guard(e.profile)


@pytest.mark.asyncio
async def test_revalidation_retires_cpu_recovery_and_restores_status_health_and_inference_health(tmp_path, monkeypatch):
    from PIL import Image

    from app import main as app_main
    from app.config import settings
    from app.services.classifier_service import ClassifierService
    from app.services.classifier_supervisor import ClassifierSupervisor
    from app.services.native_cpu_recovery import NativeCpuRecovery
    from app.services.native_profile_revalidation import current_context

    monkeypatch.setattr("app.services.native_profile_revalidation.sys.platform", "linux")
    monkeypatch.setattr(settings.classification, "image_execution_mode", "subprocess")
    monkeypatch.setattr(settings.classification, "inference_provider", "intel_gpu")

    model_file = tmp_path / "bird.onnx"
    labels_file = tmp_path / "labels.txt"
    model_file.write_bytes(b"fixture-model-bytes")
    labels_file.write_text("Robin\nBlue Tit\n", encoding="utf-8")

    spec = {
        "model_id": "convnext_large_inat21",
        "model_sha256": None,
        "model_path": str(model_file),
        "labels_path": str(labels_file),
        "input_size": 224,
        "preprocessing": None,
        "label_grouping": {},
        "runtime": "onnx",
        "resolved_region": "eu",
        "supported_inference_providers": ["intel_gpu", "intel_cpu", "cpu"],
        "candidate_inference_providers": ["intel_gpu", "intel_cpu", "cpu"],
        "model_config_warnings": [],
        "host_added_inference_providers": [],
        "host_validated_inference_providers": ["intel_gpu", "intel_cpu", "cpu"],
        "host_provider_preference_order": ["intel_gpu", "intel_cpu", "cpu"],
        "host_validation_applied": True,
        "crop_generator": {"enabled": False},
    }

    gpu_workers: list = []

    class _FakeGpuWorker:
        def __init__(self, worker_name: str, worker_generation: int) -> None:
            self.worker_name = worker_name
            self.worker_generation = worker_generation
            self.closed = False
            self.exit_code: int | None = None
            self.runtime = {
                "inference_backend": "openvino",
                "active_provider": "intel_gpu",
                "model_id": spec["model_id"],
            }
            self._native_worker_approval = None
            self._events: asyncio.Queue = asyncio.Queue()

        async def start(self) -> None:
            pass

        async def wait_until_ready(self, **_kwargs) -> None:
            pass

        def get_status(self) -> dict:
            return {
                "runtime": self.runtime,
                "exit_code": self.exit_code,
                "ready": not self.closed,
                "transport_closed": self.closed,
            }

        async def send(self, message: dict) -> None:
            await self._events.put(
                {
                    "type": "result",
                    "worker_generation": self.worker_generation,
                    "request_id": message["request_id"],
                    "work_id": message["work_id"],
                    "lease_token": message["lease_token"],
                    "runtime": self.runtime,
                    "results": [{"label": "Robin", "score": 0.94}],
                }
            )

        async def next_event(self) -> dict:
            return await self._events.get()

        async def terminate(self) -> None:
            self.closed = True

        async def kill(self) -> None:
            self.closed = True

        async def wait_closed(self) -> None:
            while not self.closed:
                await asyncio.sleep(0.001)

    async def gpu_worker_factory(**kwargs):
        worker = _FakeGpuWorker(kwargs["worker_name"], kwargs["worker_generation"])
        gpu_workers.append(worker)
        return worker

    monkeypatch.setattr(
        "app.services.classifier_service._detect_acceleration_capabilities",
        lambda: {
            "ort_available": True,
            "cuda_provider_installed": False,
            "cuda_hardware_available": False,
            "cuda_available": False,
            "cuda_probe_error": None,
            "cuda_library": None,
            "openvino_available": True,
            "openvino_version": "2025.0",
            "openvino_import_path": None,
            "openvino_import_error": None,
            "openvino_probe_error": None,
            "openvino_gpu_probe_error": None,
            "intel_gpu_available": True,
            "intel_cpu_available": True,
            "intel_npu_available": False,
            "openvino_devices": ["CPU", "GPU"],
            "dev_accel_present": False,
            "dev_dri_present": True,
            "dev_dri_entries": ["renderD128"],
            "process_uid": 1000,
            "process_gid": 1000,
            "process_groups": [],
        },
    )

    service = ClassifierService(
        crash_quarantine_factory=lambda getter: NativeCrashQuarantine(getter, root=tmp_path / "incidents")
    )
    service._resolve_active_bird_model_spec = lambda: dict(spec)
    service._resolve_active_model_id = lambda: spec["model_id"]
    service._crop_detector_status = lambda _metrics: {"cpu_fallback": {"active": False}}
    await service._classifier_supervisor.shutdown()
    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        video_worker_count=1,
        heartbeat_timeout_seconds=5,
        hard_deadline_seconds=10,
        worker_factory=gpu_worker_factory,
        crash_quarantine=service._native_crash_quarantine,
    )
    service._classifier_supervisor = supervisor
    service._video_supervisor = supervisor

    launch_profile = service._native_launch_profile()
    cpu_runtime = {
        "model_id": launch_profile["model_id"],
        "model_sha256": launch_profile["model_sha256"],
        "external_weights_sha256": launch_profile["external_weights_sha256"],
        "labels_sha256": launch_profile["labels_sha256"],
        "active_provider": "intel_cpu",
        "inference_backend": "openvino",
    }

    class _FakeCpuRecoveryWorker:
        worker_name = "native-cpu"
        worker_generation = 1

        def __init__(self) -> None:
            self.closed = False
            self.sent: list[dict] = []

        async def start(self) -> None:
            pass

        async def wait_until_ready(self, **_kwargs) -> None:
            pass

        def get_status(self) -> dict:
            return {"runtime": dict(cpu_runtime), "exit_code": None, "ready": not self.closed}

        async def send(self, message: dict) -> None:
            self.sent.append(message)

        async def next_event(self) -> dict:
            return {
                **self.sent[-1],
                "type": "result",
                "runtime": dict(cpu_runtime),
                "results": [{"label": "Robin", "score": 0.88}],
            }

        async def kill(self) -> None:
            self.closed = True

        async def wait_closed(self) -> None:
            while not self.closed:
                await asyncio.sleep(0.001)

    cpu_worker = _FakeCpuRecoveryWorker()
    monkeypatch.setattr(
        "app.services.model_validation.host_eligible_providers",
        lambda *_args, **_kwargs: ["intel_gpu", "intel_cpu", "cpu"],
    )
    service._native_cpu_recovery = NativeCpuRecovery(
        service._native_launch_profile,
        service._native_crash_quarantine,
        worker_factory=lambda: cpu_worker,
    )
    monkeypatch.setattr("app.services.classifier_service.get_classifier", lambda: service)

    try:
        # 1. Quarantine the GPU profile and serve one live classification via Intel CPU recovery.
        service._native_crash_quarantine.record(launch_profile, -signal.SIGSEGV)
        image = Image.new("RGB", (8, 8))
        pre_results = await service.classify_async_live(image)
        assert pre_results[0]["label"] == "Robin"
        assert len(cpu_worker.sent) == 1
        assert gpu_workers == []

        pre_status = service.get_status()
        assert pre_status["active_provider"] == "intel_cpu"
        assert "CPU recovery" in (pre_status["fallback_reason"] or "")
        assert pre_status["worker_pools"]["live"]["native_cpu_recovery"]["status"] == "degraded"

        pre_health = service.check_health()
        assert pre_health["status"] == "degraded"
        assert pre_health["native_cpu_recovery"]["live"]["status"] == "degraded"
        assert pre_health["live_image"]["status"] == "degraded"
        assert pre_health["live_image"]["recovery_active"] is True

        pre_cpu_samples = (
            service._inference_health.snapshot()["runtimes"]
            .get(f"openvino/intel_cpu/{spec['model_id']}", {})
            .get("samples", 0)
        )
        assert pre_cpu_samples == 1

        # Patch surrounding health dependencies to isolate /health ML status behavior.
        monkeypatch.setattr(app_main.mqtt_service, "get_status", lambda: {"connection_state": "connected"})
        monkeypatch.setattr(app_main.auto_video_classifier, "get_status", lambda: {"status": "idle"})
        monkeypatch.setattr(app_main.high_quality_snapshot_service, "get_status", lambda: {"status": "ok"})
        monkeypatch.setattr(app_main.notification_dispatcher, "get_status", lambda: {"dropped_jobs": 0})
        monkeypatch.setattr(app_main, "get_db_pool_status", lambda: {"status": "ok"})
        monkeypatch.setattr(app_main, "db_pool_is_degraded", lambda _s: False)
        monkeypatch.setattr(app_main, "get_media_integrity_scan_status", lambda: {"status": "idle"})
        monkeypatch.setattr(app_main, "event_processor", SimpleNamespace(get_status=lambda: {"status": "ok"}))
        monkeypatch.setattr(
            app_main,
            "media_cache",
            SimpleNamespace(available=True, unavailable_reason=None, set_aside_pending_count=0, kept_copies_count=0),
        )
        reachable = SimpleNamespace(state="reachable", last_failure=None)
        monkeypatch.setattr(app_main, "current_frigate_reachability", lambda: reachable)
        monkeypatch.setattr(app_main.app.state, "startup_warnings", [], raising=False)

        pre_http_health = app_main.build_health_payload(
            {"ml": pre_health, "naming": {}, "host": {}, "process_memory": {}}
        )
        assert pre_http_health["status"] == "degraded"

        # 2. Complete owner revalidation through current_context() wiring.
        probe = AsyncMock(
            return_value={
                "profile_fingerprint": service._native_crash_quarantine._key(launch_profile),
                "active_provider": "intel_gpu",
                "model_sha256": launch_profile["model_sha256"],
                "auxiliary_checked": [],
                "images_checked": 3,
                "video_frames_checked": 3,
                "finite": True,
                "nondegenerate": True,
                "pipeline_checked": True,
            }
        )
        revalidator = NativeProfileRevalidation(
            context_getter=current_context,
            probe=probe,
            audit_root=tmp_path / "audit",
        )
        # Ensure auxiliary_checked matches the real launch profile's auxiliary artifacts.
        from app.services.native_profile_revalidation import auxiliary_components

        probe.return_value["auxiliary_checked"] = auxiliary_components(launch_profile)

        await revalidator.start(
            service._native_crash_quarantine._key(launch_profile),
            [b"photo-1", b"photo-2", b"photo-3"],
            b"video-clip",
        )
        await revalidator.wait()
        assert revalidator.status().state == "succeeded"
        assert cpu_worker.closed is True

        # 3. Immediately after revalidation (before any new native worker boots):
        #    status and /health must no longer report stale intel_cpu recovery or degraded state.
        post_status = service.get_status()
        assert post_status["fallback_reason"] is None
        assert post_status["active_provider"] == "intel_gpu"
        assert post_status["inference_backend"] == "openvino"
        assert post_status["runtime_source"] == "planned"
        assert "native_cpu_recovery" not in post_status["worker_pools"]["live"]
        assert post_status["worker_pools"]["live"]["last_runtime_recovery"] is None
        assert post_status["worker_pools"]["live"]["last_exit_reason"] is None

        post_health = service.check_health()
        assert post_health["status"] == "ok"
        assert "native_cpu_recovery" not in post_health
        assert post_health["live_image"]["status"] == "ok"
        assert post_health["live_image"]["recovery_active"] is False
        assert post_health["runtime_recovery"]["last_recovery"] is None

        post_http_health = app_main.build_health_payload(
            {"ml": post_health, "naming": {}, "host": {}, "process_memory": {}}
        )
        assert post_http_health["status"] == "ok"

        # 4. Subsequent classification runs on the released native GPU worker and records
        #    inference_health under openvino/intel_gpu rather than stale intel_cpu.
        post_results = await service.classify_async_live(image)
        assert post_results[0]["label"] == "Robin"
        assert len(gpu_workers) == 1
        assert gpu_workers[0]._native_worker_approval is not None
        assert len(cpu_worker.sent) == 1  # CPU recovery was not invoked again.

        after_status = service.get_status()
        assert after_status["active_provider"] == "intel_gpu"
        assert after_status["runtime_source"] == "worker"
        assert after_status["fallback_reason"] is None

        health_snapshot = service._inference_health.snapshot()["runtimes"]
        assert health_snapshot[f"openvino/intel_gpu/{spec['model_id']}"]["samples"] == 1
        assert health_snapshot[f"openvino/intel_cpu/{spec['model_id']}"]["samples"] == 1
    finally:
        await service.shutdown()
