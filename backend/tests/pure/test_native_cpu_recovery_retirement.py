"""Pure tests for retiring CPU recovery when native profile revalidation succeeds (#1284)."""

from __future__ import annotations

import asyncio
import signal
from unittest.mock import AsyncMock

import pytest

from app.services.classifier_supervisor import ClassifierSupervisor
from app.services.native_cpu_recovery import NativeCpuRecovery
from app.services.native_crash_quarantine import NativeCrashQuarantine, NativeCrashQuarantinedError
from app.services.native_profile_revalidation import NativeProfileRevalidation, RevalidationContext


PROFILE = {
    "model_id": "convnext_large_inat21",
    "provider": "intel_gpu",
    "model_sha256": "weights-abc",
    "external_weights_sha256": None,
    "labels_sha256": "labels-def",
    "runtime_signature": "runtime-v1",
}
CPU_RUNTIME = {
    **PROFILE,
    "active_provider": "intel_cpu",
    "inference_backend": "openvino",
}


class _FakeCpuWorker:
    worker_name = "native-cpu"
    worker_generation = 1

    def __init__(self, *, exit_code_on_kill: int | None = None) -> None:
        self.runtime = dict(CPU_RUNTIME)
        self.closed = False
        self.exit_code: int | None = None
        self._exit_code_on_kill = exit_code_on_kill
        self.sent: list[dict] = []

    async def start(self) -> None:
        pass

    async def wait_until_ready(self, **_kwargs) -> None:
        pass

    def get_status(self) -> dict:
        return {"runtime": self.runtime, "exit_code": self.exit_code, "ready": not self.closed}

    async def send(self, message: dict) -> None:
        self.sent.append(message)

    async def next_event(self) -> dict:
        return {
            **self.sent[-1],
            "type": "result",
            "runtime": self.runtime,
            "results": [{"label": "Robin", "score": 0.91}],
        }

    async def kill(self) -> None:
        if self._exit_code_on_kill is not None:
            self.exit_code = self._exit_code_on_kill
        self.closed = True

    async def wait_closed(self) -> None:
        while not self.closed:
            await asyncio.sleep(0.001)


class _FakeSupervisorWorker:
    def __init__(self, worker_name: str, worker_generation: int) -> None:
        self.worker_name = worker_name
        self.worker_generation = worker_generation
        self.closed = False
        self.exit_code: int | None = None
        self.runtime = {
            "inference_backend": "openvino",
            "active_provider": "intel_gpu",
            "model_id": PROFILE["model_id"],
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

    async def next_event(self) -> dict:
        return await self._events.get()

    async def send(self, _message: dict) -> None:
        pass

    async def terminate(self) -> None:
        self.closed = True

    async def kill(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_retire_released_closes_worker_clears_state_without_recording_fault(tmp_path):
    policy = NativeCrashQuarantine(lambda: dict(PROFILE), root=tmp_path)
    policy.record(PROFILE, -signal.SIGSEGV)
    incident_files_before = {p.name: p.read_bytes() for p in tmp_path.glob("*.json")}
    # Simulate a worker whose status reports a signal exit code on kill; controlled
    # retirement must never treat it as a fresh native fault or quarantine the CPU profile.
    worker = _FakeCpuWorker(exit_code_on_kill=-signal.SIGABRT)
    runner = NativeCpuRecovery(lambda: dict(PROFILE), policy, worker_factory=lambda: worker)

    result = await runner.run(
        priority="live",
        timeout_seconds=5,
        payload={"image_rgb": b"\x00\x00\x00", "width": 1, "height": 1, "camera_name": None, "model_id": None},
    )
    assert result
    assert runner.snapshot()["live"]["status"] == "degraded"
    assert runner._warm_seconds
    assert runner._reported_states
    assert runner._source_profile is not None
    assert runner._profile is not None

    retired = await runner.retire_released(PROFILE | {"legacy_profile_keys": ["ignored"]})
    assert retired is True
    assert worker.closed is True
    assert runner._worker is None
    assert runner._profile is None
    assert runner._source_profile is None
    assert runner.snapshot() == {}
    assert runner._warm_seconds == {}
    assert runner._reported_states == set()
    assert not runner._closed
    # Saved crash files are untouched and CPU recovery profile was not quarantined.
    assert {p.name: p.read_bytes() for p in tmp_path.glob("*.json")} == incident_files_before
    assert policy.guard(PROFILE | {"provider": "cpu"}) == PROFILE | {"provider": "cpu"}
    assert policy.guard(PROFILE | {"provider": "intel_cpu"}) == PROFILE | {"provider": "intel_cpu"}

    # Idempotent when called again after retirement.
    assert await runner.retire_released(PROFILE) is False


@pytest.mark.asyncio
async def test_retire_released_is_noop_when_inactive_or_different_profile(tmp_path):
    policy = NativeCrashQuarantine(lambda: dict(PROFILE), root=tmp_path)
    policy.record(PROFILE, -signal.SIGSEGV)
    worker = _FakeCpuWorker()
    runner = NativeCpuRecovery(lambda: dict(PROFILE), policy, worker_factory=lambda: worker)

    # Inactive: idempotent no-op.
    assert await runner.retire_released(PROFILE) is False

    await runner.run(
        priority="live",
        timeout_seconds=5,
        payload={"image_rgb": b"\x00\x00\x00", "width": 1, "height": 1, "camera_name": None, "model_id": None},
    )
    # Different profile must NOT retire the active recovery worker.
    other_profile = PROFILE | {"model_id": "different-model"}
    assert await runner.retire_released(other_profile) is False
    assert worker.closed is False
    assert runner._worker is worker
    assert runner.snapshot()["live"]["status"] == "degraded"

    await runner.shutdown()


@pytest.mark.asyncio
async def test_retire_released_clears_failed_recovery_state_even_without_running_worker(tmp_path):
    policy = NativeCrashQuarantine(lambda: dict(PROFILE), root=tmp_path)
    policy.record(PROFILE, -signal.SIGSEGV)
    worker = _FakeCpuWorker()
    worker.runtime["active_provider"] = "intel_gpu"  # Rejected by _validate_runtime -> failed state, worker closed.
    runner = NativeCpuRecovery(lambda: dict(PROFILE), policy, worker_factory=lambda: worker)

    with pytest.raises(Exception):
        await runner.run(
            priority="live",
            timeout_seconds=5,
            payload={"image_rgb": b"\x00\x00\x00", "width": 1, "height": 1, "camera_name": None, "model_id": None},
        )
    assert runner._worker is None
    assert runner.snapshot()["live"]["status"] == "failed"

    assert await runner.retire_released(PROFILE) is True
    assert runner.snapshot() == {}
    assert runner._source_profile is None
    assert runner._profile is None
    assert runner._reported_states == set()


@pytest.mark.asyncio
async def test_revalidation_orders_release_before_retire_before_restore(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.native_profile_revalidation.sys.platform", "linux")
    policy = NativeCrashQuarantine(lambda: dict(PROFILE), root=tmp_path / "incidents")
    policy.record(PROFILE, -signal.SIGSEGV)
    events: list[str] = []

    original_release = policy.release_after_revalidation

    def tracked_release(profile, token):
        ok = original_release(profile, token)
        events.append(f"release:{ok}")
        return ok

    policy.release_after_revalidation = tracked_release

    async def retire_recovery(profile):
        # Profile must ALREADY be released before retiring CPU recovery.
        assert policy.guard(profile) == profile
        events.append("retire")

    async def restore():
        # Profile must ALREADY be released and CPU recovery retired before restore.
        assert policy.guard(PROFILE) == PROFILE
        events.append("restore")

    context = RevalidationContext(
        dict(PROFILE),
        policy,
        restore,
        AsyncMock(),
        "subprocess",
        retire_recovery=retire_recovery,
    )
    probe = AsyncMock(
        return_value={
            "profile_fingerprint": policy._key(PROFILE),
            "active_provider": "intel_gpu",
            "model_sha256": PROFILE["model_sha256"],
            "images_checked": 3,
            "video_frames_checked": 3,
            "finite": True,
            "nondegenerate": True,
            "pipeline_checked": True,
        }
    )
    runner = NativeProfileRevalidation(context_getter=lambda: context, probe=probe, audit_root=tmp_path / "audit")

    await runner.start(policy._key(PROFILE), [b"img1", b"img2", b"img3"], b"clip")
    await runner.wait()

    assert runner.status().state == "succeeded"
    assert events == ["release:True", "retire", "restore"]
    assert policy.guard(PROFILE) == PROFILE


@pytest.mark.asyncio
async def test_revalidation_does_not_retire_recovery_and_still_restores_when_release_superseded(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.native_profile_revalidation.sys.platform", "linux")
    policy = NativeCrashQuarantine(lambda: dict(PROFILE), root=tmp_path / "incidents")
    policy.record(PROFILE, -signal.SIGSEGV)
    retire_recovery = AsyncMock()
    restore = AsyncMock()

    context = RevalidationContext(
        dict(PROFILE),
        policy,
        restore,
        AsyncMock(),
        "subprocess",
        retire_recovery=retire_recovery,
    )

    async def probe_with_new_incident(*_args):
        policy.remember(PROFILE, -signal.SIGSEGV)
        return {
            "profile_fingerprint": policy._key(PROFILE),
            "active_provider": "intel_gpu",
            "model_sha256": PROFILE["model_sha256"],
            "images_checked": 3,
            "video_frames_checked": 3,
            "finite": True,
            "nondegenerate": True,
            "pipeline_checked": True,
        }

    runner = NativeProfileRevalidation(
        context_getter=lambda: context,
        probe=probe_with_new_incident,
        audit_root=tmp_path / "audit",
    )

    await runner.start(policy._key(PROFILE), [b"img1", b"img2", b"img3"], b"clip")
    await runner.wait()

    assert runner.status().state == "superseded"
    retire_recovery.assert_not_awaited()
    restore.assert_awaited_once()
    with pytest.raises(NativeCrashQuarantinedError):
        policy.guard(PROFILE)


@pytest.mark.asyncio
async def test_revalidation_revokes_release_if_restore_fails_or_cancels(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.native_profile_revalidation.sys.platform", "linux")
    policy = NativeCrashQuarantine(lambda: dict(PROFILE), root=tmp_path / "incidents")
    policy.record(PROFILE, -signal.SIGSEGV)

    async def failing_restore():
        raise RuntimeError("pool restart failed")

    context = RevalidationContext(
        dict(PROFILE),
        policy,
        failing_restore,
        AsyncMock(),
        "subprocess",
        retire_recovery=AsyncMock(),
    )
    probe = AsyncMock(
        return_value={
            "profile_fingerprint": policy._key(PROFILE),
            "active_provider": "intel_gpu",
            "model_sha256": PROFILE["model_sha256"],
            "images_checked": 3,
            "video_frames_checked": 3,
            "finite": True,
            "nondegenerate": True,
            "pipeline_checked": True,
        }
    )
    runner = NativeProfileRevalidation(context_getter=lambda: context, probe=probe, audit_root=tmp_path / "audit")

    await runner.start(policy._key(PROFILE), [b"img1", b"img2", b"img3"], b"clip")
    await runner.wait()

    assert runner.status().state == "failed"
    with pytest.raises(NativeCrashQuarantinedError):
        policy.guard(PROFILE)


@pytest.mark.asyncio
async def test_supervisor_restart_pool_clears_quarantine_exit_reason_only_when_released(tmp_path):
    policy = NativeCrashQuarantine(lambda: dict(PROFILE), root=tmp_path)
    policy.record(PROFILE, -signal.SIGSEGV)
    created: list[_FakeSupervisorWorker] = []

    async def factory(**kwargs):
        worker = _FakeSupervisorWorker(kwargs["worker_name"], kwargs["worker_generation"])
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=5,
        hard_deadline_seconds=10,
        worker_factory=factory,
        crash_quarantine=policy,
    )
    try:
        with pytest.raises(NativeCrashQuarantinedError):
            await supervisor.classify(
                priority="live",
                work_id="w1",
                lease_token=1,
                image_rgb=b"\x00\x00\x00",
                width=1,
                height=1,
                camera_name=None,
                model_id=None,
            )
        assert supervisor.get_metrics()["live"]["last_exit_reason"] == "native_runtime_quarantined"

        # While still quarantined, restart_pool must keep native_runtime_quarantined.
        await supervisor.restart_pool()
        assert supervisor.get_metrics()["live"]["last_exit_reason"] == "native_runtime_quarantined"

        # Once released, restart_pool clears stale quarantine exit reason so health is not stuck error.
        token = policy.capture_revalidation(PROFILE)
        assert policy.release_after_revalidation(PROFILE, token)
        await supervisor.restart_pool()
        assert supervisor.get_metrics()["live"]["last_exit_reason"] is None
        assert supervisor.get_metrics()["live"]["runtime"] is None

        # Next start spawns cleanly with process-local worker approval attached.
        await supervisor.start("live")
        assert len(created) == 1
        assert created[0]._native_worker_approval is not None
        assert supervisor.get_metrics()["live"]["workers"] == 1
    finally:
        await supervisor.shutdown()


@pytest.mark.asyncio
async def test_retire_released_rejects_queued_and_post_release_waiters_without_repoisoning(tmp_path):
    """A waiter queued behind an active CPU recovery call must not respawn CPU recovery after release."""
    from app.services.native_cpu_recovery import NativeCpuRecoveryUnavailable

    policy = NativeCrashQuarantine(lambda: dict(PROFILE), root=tmp_path)
    policy.record(PROFILE, -signal.SIGSEGV)
    first_in_flight = asyncio.Event()
    release_first = asyncio.Event()
    workers_created = 0

    class _BlockingCpuWorker(_FakeCpuWorker):
        async def next_event(self):
            first_in_flight.set()
            await release_first.wait()
            return await super().next_event()

    def worker_factory():
        nonlocal workers_created
        workers_created += 1
        return _BlockingCpuWorker()

    runner = NativeCpuRecovery(lambda: dict(PROFILE), policy, worker_factory=worker_factory)
    payload = {"image_rgb": b"\x00\x00\x00", "width": 1, "height": 1, "camera_name": None, "model_id": None}

    first_task = asyncio.create_task(runner.run(priority="live", timeout_seconds=5, payload=payload))
    await first_in_flight.wait()

    # Queue a second caller behind the in-flight recovery request.
    queued_task = asyncio.create_task(runner.run(priority="background", timeout_seconds=5, payload=payload))
    await asyncio.sleep(0)

    # Release quarantine and queue retire_released() (which acquires lock at priority rank 0).
    token = policy.capture_revalidation(PROFILE)
    assert policy.release_after_revalidation(PROFILE, token)
    retire_task = asyncio.create_task(runner.retire_released(PROFILE))
    await asyncio.sleep(0)

    # Let the first call finish; retire_released runs ahead of queued_task.
    release_first.set()
    await first_task
    assert await retire_task is True

    # The queued caller must be rejected without spawning a new worker or writing degraded state.
    with pytest.raises(NativeCpuRecoveryUnavailable):
        await queued_task
    assert workers_created == 1
    assert runner.snapshot() == {}
    assert runner._worker is None

    # A stale caller entering right after retire_released() while still released is also rejected.
    with pytest.raises(NativeCpuRecoveryUnavailable):
        await runner.run(priority="live", timeout_seconds=5, payload=payload)
    assert workers_created == 1
    assert runner.snapshot() == {}

    # If a fresh native crash re-quarantines the profile later, CPU recovery works again.
    policy.record(PROFILE, -signal.SIGSEGV)
    release_first.set()
    results = await runner.run(priority="live", timeout_seconds=5, payload=payload)
    assert results == [{"label": "Robin", "score": 0.91}]
    assert workers_created == 2
    assert runner.snapshot()["live"]["status"] == "degraded"
    await runner.shutdown()
