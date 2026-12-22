import asyncio
import time
import signal
import sys

import pytest

from app.services.classifier_supervisor import (
    ClassifierSupervisor,
    ClassifierWorkerCircuitOpenError,
    ClassifierWorkerDeadlineExceededError,
    ClassifierWorkerExitedError,
    ClassifierWorkerHeartbeatTimeoutError,
    ClassifierWorkerStartupTimeoutError,
)
from app.services.native_crash_quarantine import NativeCrashQuarantine, NativeCrashQuarantinedError


async def _wait_for_sent(created):
    async def sent():
        while not created or not created[0].sent_messages:
            await asyncio.sleep(0)

    await asyncio.wait_for(sent(), 2)


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform != "linux", reason="Linux signal/reaping contract, no macOS crash reporter")
async def test_real_native_child_crash_is_reaped_and_persistently_quarantined(tmp_path):
    from app.services.classifier_worker_client import ClassifierWorkerClient

    processes = []

    async def process_factory(**_kwargs):
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            "import os,resource,signal; resource.setrlimit(resource.RLIMIT_CORE,(0,0)); os.kill(os.getpid(),signal.SIGABRT)",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={},
        )
        processes.append(process)
        return process

    async def worker_factory(**kwargs):
        return ClassifierWorkerClient(
            worker_name=kwargs["worker_name"],
            worker_generation=kwargs["worker_generation"],
            heartbeat_timeout_seconds=5,
            process_factory=process_factory,
        )

    profile = {"model": "synthetic", "provider": "none"}
    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=5,
        hard_deadline_seconds=10,
        worker_factory=worker_factory,
        crash_quarantine=NativeCrashQuarantine(lambda: profile, root=tmp_path),
    )
    try:
        with pytest.raises(NativeCrashQuarantinedError):
            await asyncio.wait_for(supervisor._spawn_worker("live", 0, 1), 10)
        assert processes[0].returncode == -signal.SIGABRT
        with pytest.raises(NativeCrashQuarantinedError):
            NativeCrashQuarantine(lambda: profile, root=tmp_path).guard()
        assert not supervisor._cleanup_pending
    finally:
        await supervisor.shutdown()


@pytest.mark.asyncio
async def test_crashed_idle_worker_is_not_replaced_or_reused_by_another_pool(tmp_path):
    created = []

    async def factory(**kwargs):
        worker = _FakeWorker(kwargs["worker_name"], kwargs["worker_generation"])
        created.append(worker)
        return worker

    policy = NativeCrashQuarantine(lambda: {"model": "bird"}, root=tmp_path)
    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=5,
        hard_deadline_seconds=10,
        worker_factory=factory,
        crash_quarantine=policy,
    )
    try:
        await supervisor.start("live")
        await supervisor.start("background")
        created[0].exit_code = -signal.SIGSEGV
        await supervisor._replace_worker(
            "live", 0, reason="worker_exited", assignment_error=ClassifierWorkerExitedError("exited"), kill=False
        )
        assert len(created) == 2
        with pytest.raises(NativeCrashQuarantinedError):
            await supervisor.classify(
                priority="background",
                work_id="test",
                lease_token=1,
                image_rgb=b"\x00\x00\x00",
                width=1,
                height=1,
                camera_name=None,
                model_id=None,
            )
        assert created[1].sent_messages == []
        assert supervisor._metrics["live"]["last_exit_reason"] == "native_runtime_quarantined"
    finally:
        await supervisor.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("startup_error", [RuntimeError("exit before ready"), TimeoutError()])
async def test_native_startup_crash_blocks_every_pool_without_another_launch(tmp_path, startup_error):
    created = []

    async def factory(**kwargs):
        worker = _FakeWorker(kwargs["worker_name"], kwargs["worker_generation"])

        async def ready(**_kwargs):
            worker.exit_code = -signal.SIGSEGV
            raise startup_error

        worker.wait_until_ready = ready
        created.append(worker)
        return worker

    policy = NativeCrashQuarantine(lambda: {"model": "bird", "provider": "gpu"}, root=tmp_path)
    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=5,
        hard_deadline_seconds=10,
        worker_factory=factory,
        crash_quarantine=policy,
    )
    try:
        for priority in ("live", "background", "video", "live"):
            with pytest.raises(NativeCrashQuarantinedError):
                await supervisor._spawn_worker(priority, 0, 1)
        assert len(created) == 1
        assert created[0].closed
    finally:
        await supervisor.shutdown()


@pytest.mark.asyncio
async def test_worker_waiting_for_init_lock_rechecks_native_quarantine(tmp_path):
    created = asyncio.Event()
    worker = _FakeWorker("background-0", 1)
    started = []

    async def factory(**_kwargs):
        created.set()
        return worker

    async def start():
        started.append(True)

    worker.start = start
    policy = NativeCrashQuarantine(lambda: {"model": "bird"}, root=tmp_path)
    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=5,
        hard_deadline_seconds=10,
        worker_factory=factory,
        crash_quarantine=policy,
    )
    await supervisor._global_init_lock.acquire()
    task = asyncio.create_task(supervisor._spawn_worker("background", 0, 1))
    try:
        await asyncio.wait_for(created.wait(), 1)
        policy.record(policy.guard(), -signal.SIGABRT)
        supervisor._global_init_lock.release()
        with pytest.raises(NativeCrashQuarantinedError):
            await task
        assert not started
    finally:
        if supervisor._global_init_lock.locked():
            supervisor._global_init_lock.release()
        await supervisor.shutdown()


class _FakeWorker:
    def __init__(self, worker_name: str, worker_generation: int) -> None:
        self.worker_name = worker_name
        self.worker_generation = worker_generation
        self.sent_messages: list[dict] = []
        self.events: asyncio.Queue[dict] = asyncio.Queue()
        self.last_heartbeat_monotonic = time.monotonic()
        self.current_request_id: str | None = None
        self.busy = False
        self.ready = True
        self.exit_code: int | None = None
        self.recent_stderr_excerpt = ""
        self.stderr_truncated_bytes = 0
        self.terminated = False
        self.killed = False
        self.closed = False

    async def start(self) -> None:
        return None

    async def wait_until_ready(self, timeout_seconds: float = 1.0) -> None:
        return None

    async def send(self, message: dict) -> None:
        self.sent_messages.append(message)
        self.current_request_id = message.get("request_id")
        self.busy = True

    async def next_event(self) -> dict:
        return await self.events.get()

    async def terminate(self) -> None:
        self.terminated = True
        self.closed = True

    async def kill(self) -> None:
        self.killed = True
        self.closed = True

    async def wait_closed(self) -> None:
        return None

    def get_status(self) -> dict:
        return {
            "worker_name": self.worker_name,
            "worker_generation": self.worker_generation,
            "ready": self.ready,
            "busy": self.busy,
            "current_request_id": self.current_request_id,
            "last_heartbeat_monotonic": self.last_heartbeat_monotonic,
            "heartbeat_timeout_seconds": 0.05,
            "exit_code": self.exit_code,
            "recent_stderr_excerpt": self.recent_stderr_excerpt,
            "stderr_truncated_bytes": self.stderr_truncated_bytes,
        }


class _ActivityAwareFakeWorker(_FakeWorker):
    def __init__(self, worker_name: str, worker_generation: int) -> None:
        super().__init__(worker_name, worker_generation)
        self.last_activity_monotonic = self.last_heartbeat_monotonic

    def get_status(self) -> dict:
        return {
            **super().get_status(),
            "last_activity_monotonic": self.last_activity_monotonic,
        }


class _SlowReadyWorker(_FakeWorker):
    def __init__(self, worker_name: str, worker_generation: int, *, ready_delay_seconds: float) -> None:
        super().__init__(worker_name, worker_generation)
        self.ready_delay_seconds = float(ready_delay_seconds)
        self.ready_timeout_seen: float | None = None

    async def wait_until_ready(self, timeout_seconds: float = 1.0) -> None:
        self.ready_timeout_seen = float(timeout_seconds)
        await asyncio.sleep(min(self.ready_delay_seconds, timeout_seconds))
        if self.ready_delay_seconds > timeout_seconds:
            raise TimeoutError()


class _SendFailWorker(_FakeWorker):
    async def send(self, message: dict) -> None:
        self.sent_messages.append(message)
        self.current_request_id = message.get("request_id")
        self.busy = True
        raise ConnectionResetError("Connection lost")


class _GateReadyWorker(_FakeWorker):
    def __init__(self, worker_name: str, worker_generation: int, *, gate: asyncio.Event) -> None:
        super().__init__(worker_name, worker_generation)
        self._gate = gate
        self.ready_timeout_seen: float | None = None

    async def wait_until_ready(self, timeout_seconds: float = 1.0) -> None:
        self.ready_timeout_seen = float(timeout_seconds)
        await self._gate.wait()


class _ExitOnKillWorker(_FakeWorker):
    """Mirrors the real client: a killed process reports an exit code afterwards,
    which is what the watchdog sees on its next pass over the same slot."""

    async def kill(self) -> None:
        await super().kill()
        self.exit_code = -9


def _find_worker(created: list[_FakeWorker], worker_name: str, generation: int) -> _FakeWorker:
    for worker in created:
        if worker.worker_name == worker_name and worker.worker_generation == generation:
            return worker
    raise AssertionError(f"worker not found: {worker_name} gen={generation}")


@pytest.mark.asyncio
async def test_cancelled_startup_reaps_the_worker_before_returning():
    entered = asyncio.Event()
    worker = _FakeWorker("live-0", 1)

    async def wait_until_ready(**_kwargs):
        entered.set()
        await asyncio.Event().wait()

    worker.wait_until_ready = wait_until_ready

    async def factory(**_kwargs):
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=0,
        heartbeat_timeout_seconds=5,
        hard_deadline_seconds=10,
        worker_factory=factory,
    )
    startup = asyncio.create_task(supervisor._spawn_worker("live", 0, generation=1))
    await asyncio.wait_for(entered.wait(), 1)
    startup.cancel()
    with pytest.raises(asyncio.CancelledError):
        await startup
    assert worker.terminated
    assert worker.closed


@pytest.mark.asyncio
async def test_failed_cleanup_is_not_hidden_from_the_caller():
    worker = _FakeWorker("live-0", 1)

    async def terminate():
        raise TimeoutError("worker did not exit")

    worker.terminate = terminate
    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=0,
        heartbeat_timeout_seconds=5,
        hard_deadline_seconds=10,
    )
    with pytest.raises(TimeoutError, match="worker did not exit"):
        await supervisor._close_failed_worker(worker)
    assert supervisor._cleanup_pending["live-0"] is worker


@pytest.mark.asyncio
async def test_a_cleanup_timeout_blocks_replacement_until_the_old_worker_is_reaped():
    created = []

    async def factory(**kwargs):
        worker = _FakeWorker(kwargs["worker_name"], kwargs["worker_generation"])
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=0,
        heartbeat_timeout_seconds=5,
        hard_deadline_seconds=10,
        worker_factory=factory,
    )
    await supervisor.start("live")
    old = created[0]

    async def stuck():
        raise TimeoutError("still alive")

    old.kill = stuck
    old.terminate = stuck
    try:
        await supervisor.restart_pool("live")
        assert len(created) == 1
        assert supervisor._slots["live"][0].worker is None
        assert supervisor._cleanup_pending["live-0"] is old
        assert supervisor.get_metrics()["live"]["last_exit_reason"] == "cleanup_failed"
        await supervisor._restore_unavailable_slots("live")
        assert len(created) == 1
        old.terminate = lambda: _FakeWorker.terminate(old)
        await supervisor._restore_unavailable_slots("live")
        assert old.closed
        assert len(created) == 2
        assert not supervisor._cleanup_pending
    finally:
        old.terminate = lambda: _FakeWorker.terminate(old)
        await supervisor.shutdown()


@pytest.mark.asyncio
async def test_cancelled_replacement_retains_ownership_of_the_old_worker():
    created = []

    async def factory(**kwargs):
        worker = _FakeWorker(kwargs["worker_name"], kwargs["worker_generation"])
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=0,
        heartbeat_timeout_seconds=5,
        hard_deadline_seconds=10,
        worker_factory=factory,
    )
    await supervisor.start("live")
    entered = asyncio.Event()
    old = created[0]

    async def blocked_kill():
        entered.set()
        await asyncio.Event().wait()

    old.kill = blocked_kill
    replacement = asyncio.create_task(supervisor.restart_pool("live"))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        replacement.cancel()
        with pytest.raises(asyncio.CancelledError):
            await replacement
        assert len(created) == 1
        assert supervisor._cleanup_pending["live-0"] is old
        assert supervisor._slots["live"][0].worker is None
        assert not supervisor._replacing
    finally:
        await supervisor.shutdown()


@pytest.mark.asyncio
async def test_shutdown_cleans_other_workers_even_if_one_cleanup_fails():
    created = []

    async def factory(**kwargs):
        worker = _FakeWorker(kwargs["worker_name"], kwargs["worker_generation"])
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=2,
        background_worker_count=0,
        heartbeat_timeout_seconds=5,
        hard_deadline_seconds=10,
        worker_factory=factory,
    )
    await supervisor.start("live")

    async def stuck():
        raise TimeoutError("not reaped")

    created[0].terminate = stuck
    try:
        with pytest.raises(TimeoutError, match="not reaped"):
            await supervisor.shutdown()
        assert created[1].closed
        assert not supervisor._consumer_tasks
        assert supervisor._cleanup_pending["live-0"] is created[0]
    finally:
        created[0].terminate = lambda: _FakeWorker.terminate(created[0])
        await supervisor.shutdown()


@pytest.mark.asyncio
async def test_classifier_supervisor_starts_live_and_background_pools():
    created: list[_FakeWorker] = []

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        worker = _FakeWorker(worker_name, worker_generation)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=2,
        background_worker_count=1,
        heartbeat_timeout_seconds=0.05,
        hard_deadline_seconds=0.1,
        worker_factory=_factory,
    )
    await supervisor.start()

    metrics = supervisor.get_metrics()
    assert metrics["live"]["workers"] == 2
    assert metrics["background"]["workers"] == 1

    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_classifier_supervisor_classify_starts_requested_pool_only():
    created: list[_FakeWorker] = []

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        worker = _FakeWorker(worker_name, worker_generation)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=2,
        background_worker_count=1,
        heartbeat_timeout_seconds=0.5,
        hard_deadline_seconds=1.0,
        worker_factory=_factory,
    )

    task = asyncio.create_task(
        supervisor.classify(
            priority="background",
            work_id="background-1",
            lease_token=1,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="garden",
            model_id="default",
        )
    )
    await _wait_for_sent(created)

    assert [worker.worker_name for worker in created] == ["background-0"]
    await created[0].events.put(
        {
            "type": "result",
            "worker_generation": 1,
            "request_id": created[0].sent_messages[0]["request_id"],
            "work_id": "background-1",
            "lease_token": 1,
            "results": [{"label": "Robin", "score": 0.8}],
        }
    )

    results = await task
    assert results[0]["label"] == "Robin"
    metrics = supervisor.get_metrics()
    assert metrics["live"]["workers"] == 0
    assert metrics["background"]["workers"] == 1

    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_classifier_supervisor_raises_startup_timeout_with_metrics():
    created: list[_SlowReadyWorker] = []

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        worker = _SlowReadyWorker(
            worker_name,
            worker_generation,
            ready_delay_seconds=0.1,
        )
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=0.5,
        hard_deadline_seconds=1.0,
        worker_factory=_factory,
        worker_ready_timeout_seconds=0.02,
    )

    with pytest.raises(ClassifierWorkerStartupTimeoutError):
        await supervisor.classify(
            priority="background",
            work_id="background-timeout",
            lease_token=1,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="garden",
            model_id="default",
        )

    assert created[0].ready_timeout_seen == pytest.approx(0.02)
    metrics = supervisor.get_metrics()
    assert metrics["background"]["workers"] == 0
    assert metrics["background"]["last_exit_reason"] == "startup_timeout"

    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_classifier_supervisor_assigns_work_to_idle_worker():
    created: list[_FakeWorker] = []

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        worker = _FakeWorker(worker_name, worker_generation)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=0.5,
        hard_deadline_seconds=1.0,
        worker_factory=_factory,
    )
    await supervisor.start()

    task = asyncio.create_task(
        supervisor.classify(
            priority="live",
            work_id="live-1",
            lease_token=1,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="front",
            model_id="default",
        )
    )
    await _wait_for_sent(created)
    assert created[0].sent_messages[0]["type"] == "classify"
    await created[0].events.put(
        {
            "type": "result",
            "worker_generation": 1,
            "request_id": created[0].sent_messages[0]["request_id"],
            "work_id": "live-1",
            "lease_token": 1,
            "results": [{"label": "Robin", "score": 0.91}],
        }
    )

    results = await task
    assert results[0]["label"] == "Robin"

    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_classifier_supervisor_replaces_worker_after_heartbeat_timeout():
    created: list[_FakeWorker] = []

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        worker = _FakeWorker(worker_name, worker_generation)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=0.05,
        hard_deadline_seconds=1.0,
        worker_factory=_factory,
        watchdog_interval_seconds=0.01,
    )
    await supervisor.start()

    task = asyncio.create_task(
        supervisor.classify(
            priority="live",
            work_id="live-2",
            lease_token=2,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="front",
            model_id="default",
        )
    )
    await asyncio.sleep(0.01)
    created[0].last_heartbeat_monotonic = time.monotonic() - 1.0

    with pytest.raises(ClassifierWorkerHeartbeatTimeoutError):
        await task

    assert created[0].killed is True
    assert supervisor.get_metrics()["live"]["restarts"] == 1

    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_classifier_supervisor_keeps_busy_worker_when_progress_is_recent():
    created: list[_ActivityAwareFakeWorker] = []

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        worker = _ActivityAwareFakeWorker(worker_name, worker_generation)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=0.05,
        hard_deadline_seconds=1.0,
        worker_factory=_factory,
        watchdog_interval_seconds=0.01,
    )
    await supervisor.start()

    task = asyncio.create_task(
        supervisor.classify(
            priority="live",
            work_id="live-progress",
            lease_token=2,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="front",
            model_id="default",
        )
    )
    await asyncio.sleep(0.01)
    created[0].last_heartbeat_monotonic = time.monotonic() - 1.0
    created[0].last_activity_monotonic = time.monotonic()
    await asyncio.sleep(0.03)

    assert task.done() is False
    assert created[0].killed is False

    await created[0].events.put(
        {
            "type": "result",
            "worker_generation": 1,
            "request_id": created[0].current_request_id,
            "work_id": "live-progress",
            "lease_token": 2,
            "results": [],
        }
    )
    assert await task == []
    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_classifier_supervisor_replaces_worker_after_hard_deadline():
    created: list[_FakeWorker] = []

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        worker = _FakeWorker(worker_name, worker_generation)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=5.0,
        hard_deadline_seconds=0.05,
        worker_factory=_factory,
        watchdog_interval_seconds=0.01,
    )
    await supervisor.start()

    task = asyncio.create_task(
        supervisor.classify(
            priority="live",
            work_id="live-3",
            lease_token=3,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="front",
            model_id="default",
        )
    )

    with pytest.raises(ClassifierWorkerDeadlineExceededError):
        await task

    assert created[0].killed is True
    assert supervisor.get_metrics()["live"]["restarts"] == 1

    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_classifier_supervisor_abort_request_replaces_matching_worker():
    created: list[_FakeWorker] = []

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        worker = _FakeWorker(worker_name, worker_generation)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=5.0,
        hard_deadline_seconds=1.0,
        worker_factory=_factory,
        watchdog_interval_seconds=0.01,
    )
    await supervisor.start()

    task = asyncio.create_task(
        supervisor.classify(
            priority="live",
            work_id="live-abort",
            lease_token=7,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="front",
            model_id="default",
        )
    )
    await _wait_for_sent(created)

    aborted = await supervisor.abort_request(
        priority="live",
        work_id="live-abort",
        lease_token=7,
    )

    assert aborted is True
    with pytest.raises(ClassifierWorkerDeadlineExceededError, match="worker aborted after lease expiry"):
        await task
    assert created[0].killed is True
    assert supervisor.get_metrics()["live"]["restarts"] == 1

    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_classifier_supervisor_abort_request_ignores_stale_token():
    created: list[_FakeWorker] = []

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        worker = _FakeWorker(worker_name, worker_generation)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=5.0,
        hard_deadline_seconds=1.0,
        worker_factory=_factory,
        watchdog_interval_seconds=0.01,
    )
    await supervisor.start()

    task = asyncio.create_task(
        supervisor.classify(
            priority="live",
            work_id="live-stale",
            lease_token=8,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="front",
            model_id="default",
        )
    )
    await _wait_for_sent(created)

    aborted = await supervisor.abort_request(
        priority="live",
        work_id="live-stale",
        lease_token=999,
    )

    assert aborted is False
    assert created[0].killed is False

    await created[0].events.put(
        {
            "type": "result",
            "worker_generation": 1,
            "request_id": created[0].sent_messages[0]["request_id"],
            "work_id": "live-stale",
            "lease_token": 8,
            "results": [{"label": "Robin", "score": 0.88}],
        }
    )

    results = await task
    assert results[0]["label"] == "Robin"

    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_classifier_supervisor_allows_background_deadline_override():
    created: list[_FakeWorker] = []

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        worker = _FakeWorker(worker_name, worker_generation)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=5.0,
        hard_deadline_seconds=0.05,
        background_hard_deadline_seconds=0.5,
        worker_factory=_factory,
        watchdog_interval_seconds=0.01,
    )

    task = asyncio.create_task(
        supervisor.classify(
            priority="background",
            work_id="background-deadline-override",
            lease_token=1,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="garden",
            model_id="default",
        )
    )
    await asyncio.sleep(0.1)

    worker = created[0]
    assert worker.killed is False
    await worker.events.put(
        {
            "type": "result",
            "worker_generation": 1,
            "request_id": worker.sent_messages[0]["request_id"],
            "work_id": "background-deadline-override",
            "lease_token": 1,
            "results": [{"label": "Robin", "score": 0.91}],
        }
    )
    results = await task
    assert results[0]["label"] == "Robin"

    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_classifier_supervisor_replaces_worker_after_send_transport_failure():
    created: list[_FakeWorker] = []

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        if worker_generation == 1:
            worker = _SendFailWorker(worker_name, worker_generation)
        else:
            worker = _FakeWorker(worker_name, worker_generation)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=5.0,
        hard_deadline_seconds=1.0,
        worker_factory=_factory,
        watchdog_interval_seconds=0.01,
    )

    with pytest.raises(ClassifierWorkerExitedError, match="worker send failed"):
        await supervisor.classify(
            priority="background",
            work_id="background-send-failure",
            lease_token=1,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="garden",
            model_id="default",
        )

    metrics = supervisor.get_metrics()
    assert metrics["background"]["restarts"] == 1
    assert metrics["background"]["last_exit_reason"] == "send_failed"
    assert metrics["background"]["workers"] == 1
    assert len(created) == 2

    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_classifier_supervisor_starts_pool_workers_sequentially():
    created: list[_GateReadyWorker] = []
    gate = asyncio.Event()
    first_created = asyncio.Event()

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        worker = _GateReadyWorker(worker_name, worker_generation, gate=gate)
        created.append(worker)
        first_created.set()
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        video_worker_count=2,
        heartbeat_timeout_seconds=5.0,
        hard_deadline_seconds=1.0,
        worker_factory=_factory,
    )

    start_task = asyncio.create_task(supervisor.start("video"))
    try:
        await asyncio.wait_for(first_created.wait(), 2)
        assert [worker.worker_name for worker in created] == ["video-0"]
        gate.set()
        await asyncio.wait_for(start_task, 2)
        assert [worker.worker_name for worker in created] == ["video-0", "video-1"]
    finally:
        gate.set()
        start_task.cancel()
        await asyncio.gather(start_task, return_exceptions=True)
        await supervisor.shutdown()


@pytest.mark.asyncio
async def test_classifier_supervisor_uses_video_specific_ready_timeout():
    created: list[_SlowReadyWorker] = []

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        worker = _SlowReadyWorker(worker_name, worker_generation, ready_delay_seconds=0.03)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        video_worker_count=1,
        heartbeat_timeout_seconds=5.0,
        hard_deadline_seconds=1.0,
        worker_ready_timeout_seconds=0.02,
        video_worker_ready_timeout_seconds=0.05,
        worker_factory=_factory,
    )

    task = asyncio.create_task(
        supervisor.classify_video(
            work_id="video-ready-timeout",
            lease_token=1,
            video_path="/tmp/test.mp4",
        )
    )
    await _wait_for_sent(created)

    assert created[0].ready_timeout_seen == pytest.approx(0.05)
    await created[0].events.put(
        {
            "type": "result",
            "worker_generation": 1,
            "request_id": created[0].sent_messages[0]["request_id"],
            "work_id": "video-ready-timeout",
            "lease_token": 1,
            "results": [{"label": "Robin", "score": 0.8}],
        }
    )
    results = await task
    assert results[0]["label"] == "Robin"

    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_classifier_supervisor_replaces_crashed_worker():
    created: list[_FakeWorker] = []

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        worker = _FakeWorker(worker_name, worker_generation)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=5.0,
        hard_deadline_seconds=1.0,
        worker_factory=_factory,
        watchdog_interval_seconds=0.01,
    )
    await supervisor.start()

    created[0].exit_code = 9
    await asyncio.sleep(0.05)

    assert supervisor.get_metrics()["live"]["restarts"] == 1
    assert supervisor.get_metrics()["live"]["last_exit_reason"] == "exit_code_9"

    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_classifier_supervisor_ignores_stale_results_from_replaced_worker():
    created: list[_FakeWorker] = []

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        worker = _FakeWorker(worker_name, worker_generation)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=0.05,
        hard_deadline_seconds=1.0,
        worker_factory=_factory,
        watchdog_interval_seconds=0.01,
    )
    await supervisor.start()

    first_task = asyncio.create_task(
        supervisor.classify(
            priority="live",
            work_id="live-4",
            lease_token=4,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="front",
            model_id="default",
        )
    )
    await _wait_for_sent(created)
    first_request_id = created[0].sent_messages[0]["request_id"]
    created[0].last_heartbeat_monotonic = time.monotonic() - 1.0

    with pytest.raises(ClassifierWorkerHeartbeatTimeoutError):
        await first_task

    await created[0].events.put(
        {
            "type": "result",
            "worker_generation": 1,
            "request_id": first_request_id,
            "work_id": "live-4",
            "lease_token": 4,
            "results": [{"label": "Old", "score": 0.1}],
        }
    )

    second_task = asyncio.create_task(
        supervisor.classify(
            priority="live",
            work_id="live-5",
            lease_token=5,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="front",
            model_id="default",
        )
    )
    replacement_live_worker = _find_worker(created, "live-0", 2)
    for _ in range(20):
        if replacement_live_worker.sent_messages:
            break
        await asyncio.sleep(0.01)
    assert replacement_live_worker.sent_messages
    await replacement_live_worker.events.put(
        {
            "type": "result",
            "worker_generation": 2,
            "request_id": replacement_live_worker.sent_messages[0]["request_id"],
            "work_id": "live-5",
            "lease_token": 5,
            "results": [{"label": "New", "score": 0.95}],
        }
    )

    results = await second_task
    assert results[0]["label"] == "New"
    assert supervisor.get_metrics()["late_results_ignored"] == 1

    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_classifier_supervisor_opens_circuit_after_restart_budget_exhausted():
    created: list[_FakeWorker] = []

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        worker = _FakeWorker(worker_name, worker_generation)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=5.0,
        hard_deadline_seconds=1.0,
        worker_factory=_factory,
        watchdog_interval_seconds=0.01,
        restart_window_seconds=60.0,
        restart_threshold=2,
        breaker_cooldown_seconds=0.5,
    )
    await supervisor.start()

    created[0].exit_code = 7
    await asyncio.sleep(0.05)
    _find_worker(created, "live-0", 2).exit_code = 8
    await asyncio.sleep(0.05)

    metrics = supervisor.get_metrics()
    assert metrics["live"]["circuit_open"] is True

    with pytest.raises(ClassifierWorkerCircuitOpenError):
        await supervisor.classify(
            priority="live",
            work_id="live-circuit",
            lease_token=9,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="front",
            model_id="default",
        )

    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_classifier_supervisor_allows_recovery_after_cooldown_expires():
    created: list[_FakeWorker] = []

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        worker = _FakeWorker(worker_name, worker_generation)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=5.0,
        hard_deadline_seconds=1.0,
        worker_factory=_factory,
        watchdog_interval_seconds=0.01,
        restart_window_seconds=60.0,
        restart_threshold=1,
        breaker_cooldown_seconds=0.05,
    )
    await supervisor.start()

    created[0].exit_code = 7
    await asyncio.sleep(0.05)

    with pytest.raises(ClassifierWorkerCircuitOpenError):
        await supervisor.classify(
            priority="live",
            work_id="live-open",
            lease_token=10,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="front",
            model_id="default",
        )

    await asyncio.sleep(0.06)

    task = asyncio.create_task(
        supervisor.classify(
            priority="live",
            work_id="live-recovered",
            lease_token=11,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="front",
            model_id="default",
        )
    )
    replacement_live_worker = _find_worker(created, "live-0", 2)
    for _ in range(20):
        if replacement_live_worker.sent_messages:
            break
        await asyncio.sleep(0.01)
    assert replacement_live_worker.sent_messages
    await replacement_live_worker.events.put(
        {
            "type": "result",
            "worker_generation": 2,
            "request_id": replacement_live_worker.sent_messages[0]["request_id"],
            "work_id": "live-recovered",
            "lease_token": 11,
            "results": [{"label": "Recovered", "score": 0.99}],
        }
    )

    results = await task
    assert results[0]["label"] == "Recovered"
    assert supervisor.get_metrics()["live"]["circuit_open"] is False

    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_classifier_supervisor_records_worker_stderr_on_exit():
    created: list[_FakeWorker] = []

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        worker = _FakeWorker(worker_name, worker_generation)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=0.5,
        hard_deadline_seconds=1.0,
        worker_factory=_factory,
        watchdog_interval_seconds=0.01,
    )
    await supervisor.start()

    created[0].recent_stderr_excerpt = "import failed"
    created[0].stderr_truncated_bytes = 12
    created[0].exit_code = 17

    await asyncio.sleep(0.05)

    metrics = supervisor.get_metrics()
    assert metrics["live"]["last_exit_reason"] == "exit_code_17"
    assert metrics["live"]["last_stderr_excerpt"] == "import failed"
    assert metrics["live"]["last_stderr_truncated_bytes"] == 12

    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_classifier_supervisor_records_worker_runtime_recovery():
    created: list[_FakeWorker] = []

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        worker = _FakeWorker(worker_name, worker_generation)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=0.5,
        hard_deadline_seconds=1.0,
        worker_factory=_factory,
        watchdog_interval_seconds=0.01,
    )
    await supervisor.start()

    task = asyncio.create_task(
        supervisor.classify(
            priority="live",
            work_id="live-recovery-1",
            lease_token=14,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="front",
            model_id="default",
        )
    )
    await _wait_for_sent(created)
    request_id = created[0].sent_messages[0]["request_id"]
    await created[0].events.put(
        {
            "type": "runtime_recovery",
            "worker_generation": 1,
            "request_id": request_id,
            "work_id": "live-recovery-1",
            "lease_token": 14,
            "recovery": {
                "status": "recovered",
                "failed_backend": "openvino",
                "failed_provider": "GPU",
                "recovered_backend": "openvino",
                "recovered_provider": "intel_cpu",
                "detail": "invalid probabilities",
                "at": 123.0,
            },
        }
    )
    await created[0].events.put(
        {
            "type": "result",
            "worker_generation": 1,
            "request_id": request_id,
            "work_id": "live-recovery-1",
            "lease_token": 14,
            "results": [{"label": "Robin", "score": 0.91}],
        }
    )

    await task

    metrics = supervisor.get_metrics()
    assert metrics["live"]["last_runtime_recovery"]["failed_provider"] == "GPU"
    assert metrics["live"]["last_runtime_recovery"]["recovered_provider"] == "intel_cpu"

    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_classifier_supervisor_does_not_block_result_on_slow_async_progress_callback():
    created: list[_FakeWorker] = []
    progress_started = asyncio.Event()
    release_progress = asyncio.Event()
    progress_args: list[tuple] = []

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        worker = _FakeWorker(worker_name, worker_generation)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=0.5,
        hard_deadline_seconds=1.0,
        worker_factory=_factory,
        watchdog_interval_seconds=0.01,
    )
    await supervisor.start("video")

    async def _slow_progress(*args):
        progress_args.append(args)
        progress_started.set()
        await release_progress.wait()

    task = asyncio.create_task(
        supervisor.classify_video(
            work_id="video-progress-1",
            lease_token=21,
            video_path="/tmp/demo.mp4",
            stride=5,
            max_frames=3,
            progress_callback=_slow_progress,
        )
    )
    await _wait_for_sent(created)
    request_id = created[0].sent_messages[0]["request_id"]

    await created[0].events.put(
        {
            "type": "progress",
            "worker_generation": 1,
            "request_id": request_id,
            "work_id": "video-progress-1",
            "lease_token": 21,
            "current_frame": 1,
            "total_frames": 3,
            "frame_score": 0.7,
            "top_label": "Robin",
            "frame_offset_seconds": 1.25,
        }
    )
    await progress_started.wait()
    await created[0].events.put(
        {
            "type": "result",
            "worker_generation": 1,
            "request_id": request_id,
            "work_id": "video-progress-1",
            "lease_token": 21,
            "results": [{"label": "Robin", "score": 0.91}],
        }
    )

    results = await asyncio.wait_for(task, timeout=0.2)
    assert results[0]["label"] == "Robin"
    assert progress_args[0][8] == 1.25

    release_progress.set()
    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_classifier_supervisor_survives_replacement_start_failure():
    created: list[_FakeWorker] = []
    factory_calls = 0

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        nonlocal factory_calls
        factory_calls += 1
        if factory_calls == 2:
            raise RuntimeError("replacement failed to start")
        worker = _FakeWorker(worker_name, worker_generation)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=0.05,
        hard_deadline_seconds=1.0,
        worker_factory=_factory,
        watchdog_interval_seconds=0.01,
        restart_window_seconds=60.0,
        restart_threshold=1,
        breaker_cooldown_seconds=0.5,
    )
    await supervisor.start("live")

    task = asyncio.create_task(
        supervisor.classify(
            priority="live",
            work_id="live-replacement-failure",
            lease_token=12,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="front",
            model_id="default",
        )
    )
    await asyncio.sleep(0.01)
    created[0].last_heartbeat_monotonic = time.monotonic() - 1.0

    with pytest.raises(ClassifierWorkerHeartbeatTimeoutError):
        await task

    await asyncio.sleep(0.05)

    assert supervisor._watchdog_task is not None
    assert supervisor._watchdog_task.done() is False
    metrics = supervisor.get_metrics()
    assert metrics["live"]["restarts"] == 1
    assert metrics["live"]["last_exit_reason"] == "startup_failed"
    assert metrics["live"]["circuit_open"] is True

    with pytest.raises(ClassifierWorkerCircuitOpenError):
        await supervisor.classify(
            priority="live",
            work_id="live-replacement-failure-open",
            lease_token=13,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="front",
            model_id="default",
        )

    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_classifier_supervisor_aborts_unassigned_request():
    created: list[_FakeWorker] = []

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        # We need the worker to start successfully initially so we can block the slot
        worker = _FakeWorker(worker_name, worker_generation)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=5.0,
        hard_deadline_seconds=1.0,
        worker_factory=_factory,
        watchdog_interval_seconds=0.01,
        restart_threshold=3,
        breaker_cooldown_seconds=60.0,
    )

    # 1. Start a long-running classification to occupy the only slot
    task1 = asyncio.create_task(
        supervisor.classify(
            priority="live",
            work_id="live-1",
            lease_token=1,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="front",
            model_id="default",
        )
    )

    # Allow task to get the slot
    await asyncio.sleep(0.05)

    # 2. Try to classify again. This will block in _wait_for_idle_slot
    task2 = asyncio.create_task(
        supervisor.classify(
            priority="live",
            work_id="live-2-aborted",
            lease_token=2,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="front",
            model_id="default",
        )
    )

    # Allow task2 to enter _wait_for_idle_slot
    await asyncio.sleep(0.05)

    # 3. Abort the unassigned request
    aborted = await supervisor.abort_request(
        priority="live",
        work_id="live-2-aborted",
        lease_token=2,
    )

    assert aborted is True

    # Task 2 should now raise DeadlineExceededError
    with pytest.raises(ClassifierWorkerDeadlineExceededError, match="worker aborted before assignment"):
        await task2

    # Clean up
    task1.cancel()
    try:
        await task1
    except asyncio.CancelledError:
        pass

    created[0].killed = True
    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_classifier_supervisor_fails_fast_on_zero_workers():
    start_failures = 0

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        nonlocal start_failures
        if start_failures > 0:
            raise ClassifierWorkerStartupTimeoutError("failed to start")
        start_failures += 1
        return _FakeWorker(worker_name, worker_generation)

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=5.0,
        hard_deadline_seconds=1.0,
        worker_factory=_factory,
        watchdog_interval_seconds=0.01,
        restart_threshold=3,
        breaker_cooldown_seconds=60.0,
    )

    # Pre-start the pool successfully
    await supervisor.start("live")

    # Kill the worker
    supervisor._slots["live"][0].worker = None

    with pytest.raises(ClassifierWorkerExitedError, match="No active workers available"):
        await supervisor.classify(
            priority="live",
            work_id="live-fail-fast",
            lease_token=3,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="front",
            model_id="default",
        )

    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_first_load_gets_the_warmup_window_for_the_ready_handshake():
    """A worker says ready only after it has loaded its model, so the handshake
    budget is the model-load budget. With a warm-up window configured, a load
    slower than the bare ready timeout must not be a startup failure."""
    created: list[_SlowReadyWorker] = []

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        worker = _SlowReadyWorker(worker_name, worker_generation, ready_delay_seconds=0.05)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=0.1,
        hard_deadline_seconds=1.0,
        worker_factory=_factory,
        worker_ready_timeout_seconds=0.02,
        warmup_liveness_timeout_seconds=0.3,
    )

    task = asyncio.create_task(
        supervisor.classify(
            priority="live",
            work_id="slow-load",
            lease_token=1,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="garden",
            model_id="default",
        )
    )
    await asyncio.sleep(0.1)

    assert created[0].ready_timeout_seen == pytest.approx(0.3)
    await created[0].events.put(
        {
            "type": "result",
            "worker_generation": 1,
            "request_id": created[0].sent_messages[0]["request_id"],
            "work_id": "slow-load",
            "lease_token": 1,
            "results": [{"label": "Robin", "score": 0.8}],
        }
    )
    results = await task
    assert results[0]["label"] == "Robin"
    metrics = supervisor.get_metrics()
    assert metrics["live"]["workers"] == 1
    assert metrics["live"]["last_exit_reason"] is None
    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_without_a_warmup_window_the_ready_timeout_is_unchanged():
    created: list[_SlowReadyWorker] = []

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        worker = _SlowReadyWorker(worker_name, worker_generation, ready_delay_seconds=0.1)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=0.5,
        hard_deadline_seconds=1.0,
        worker_factory=_factory,
        worker_ready_timeout_seconds=0.02,
    )

    with pytest.raises(ClassifierWorkerStartupTimeoutError):
        await supervisor.classify(
            priority="live",
            work_id="slow-load",
            lease_token=1,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="garden",
            model_id="default",
        )

    assert created[0].ready_timeout_seen == pytest.approx(0.02)
    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_supervisor_records_the_runtime_a_worker_reports_when_it_becomes_ready():
    class _ReportingWorker(_FakeWorker):
        def get_status(self) -> dict:
            status = super().get_status()
            status["runtime"] = {
                "inference_backend": "openvino",
                "active_provider": "intel_npu",
                "model_id": "rope_vit_b14_inat21",
            }
            return status

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        return _ReportingWorker(worker_name, worker_generation)

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=0.5,
        hard_deadline_seconds=1.0,
        worker_factory=_factory,
    )
    await supervisor.start("live")

    metrics = supervisor.get_metrics()
    assert metrics["live"]["runtime"] == {
        "inference_backend": "openvino",
        "active_provider": "intel_npu",
        "model_id": "rope_vit_b14_inat21",
    }
    assert metrics["background"]["runtime"] is None, "only a pool that started has a runtime to report"
    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_a_request_queued_during_a_replacement_waits_for_the_new_worker():
    """A worker killed mid-job keeps its slot until the replacement is ready. A
    request arriving meanwhile must wait for the fresh worker, never be handed
    to the dead one, and the watchdog must not count the same death twice."""
    created: list[_FakeWorker] = []
    gate = asyncio.Event()

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        if worker_generation == 1:
            worker: _FakeWorker = _ExitOnKillWorker(worker_name, worker_generation)
        else:
            worker = _GateReadyWorker(worker_name, worker_generation, gate=gate)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=0.05,
        hard_deadline_seconds=1.0,
        worker_factory=_factory,
        watchdog_interval_seconds=0.01,
    )
    await supervisor.start()

    first = asyncio.create_task(
        supervisor.classify(
            priority="live",
            work_id="live-1",
            lease_token=1,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="front",
            model_id="default",
        )
    )
    await asyncio.sleep(0.01)
    dead = _find_worker(created, "live-0", 1)
    dead.last_heartbeat_monotonic = time.monotonic() - 1.0
    with pytest.raises(ClassifierWorkerHeartbeatTimeoutError):
        await first

    second = asyncio.create_task(
        supervisor.classify(
            priority="live",
            work_id="live-2",
            lease_token=1,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="front",
            model_id="default",
        )
    )
    await asyncio.sleep(0.05)  # several watchdog passes while the replacement still loads
    assert len(dead.sent_messages) == 1, "the queued request went to the dead worker"
    assert not second.done()

    gate.set()
    await asyncio.sleep(0.02)
    fresh = _find_worker(created, "live-0", 2)
    assert fresh.sent_messages[0]["type"] == "classify"
    await fresh.events.put(
        {
            "type": "result",
            "worker_generation": 2,
            "request_id": fresh.sent_messages[0]["request_id"],
            "work_id": "live-2",
            "lease_token": 1,
            "results": [{"label": "Robin", "score": 0.9}],
        }
    )
    results = await second
    assert results[0]["label"] == "Robin"

    metrics = supervisor.get_metrics()["live"]
    assert metrics["restarts"] == 1
    assert metrics["workers"] == 1
    assert [w.worker_generation for w in created if w.worker_name == "live-0"] == [1, 2]

    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_a_waiter_is_released_when_the_replacement_fails_to_start():
    """Waiting for a replacement must not become waiting forever: if the new
    worker cannot start, the queued request fails so its owner can queue again."""
    created: list[_FakeWorker] = []
    release_failed_spawn = asyncio.Event()

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        if worker_name == "live-0" and any(w.worker_name == "live-0" for w in created):
            # The replacement is under way for as long as the gate holds, then never starts.
            await release_failed_spawn.wait()
            raise RuntimeError("no worker for you")
        worker = _ExitOnKillWorker(worker_name, worker_generation)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=0.05,
        hard_deadline_seconds=1.0,
        worker_factory=_factory,
        watchdog_interval_seconds=0.01,
    )
    await supervisor.start()

    first = asyncio.create_task(
        supervisor.classify(
            priority="live",
            work_id="live-1",
            lease_token=1,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="front",
            model_id="default",
        )
    )
    await asyncio.sleep(0.01)
    _find_worker(created, "live-0", 1).last_heartbeat_monotonic = time.monotonic() - 1.0
    with pytest.raises(ClassifierWorkerHeartbeatTimeoutError):
        await first

    second = asyncio.create_task(
        supervisor.classify(
            priority="live",
            work_id="live-2",
            lease_token=1,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name="front",
            model_id="default",
        )
    )
    await asyncio.sleep(0.05)
    assert not second.done(), "the queued request must wait while the replacement is under way"
    assert len(_find_worker(created, "live-0", 1).sent_messages) == 1

    release_failed_spawn.set()
    with pytest.raises(ClassifierWorkerExitedError):
        await asyncio.wait_for(second, timeout=1.0)
    assert supervisor.get_metrics()["live"]["workers"] == 0

    await supervisor.shutdown()


@pytest.mark.asyncio
async def test_video_pool_keeps_a_busy_worker_within_its_own_heartbeat_budget():
    """A video analysis is a long native job; a silence that would be fatal for
    an image worker is normal for it. The video pool judges liveness by its own
    budget while the live pool keeps the short one."""
    created: list[_FakeWorker] = []

    async def _factory(*, worker_name: str, worker_generation: int, **_kwargs):
        worker = _FakeWorker(worker_name, worker_generation)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=0.05,
        video_heartbeat_timeout_seconds=1.0,
        hard_deadline_seconds=1.0,
        video_hard_deadline_seconds=2.0,
        worker_factory=_factory,
        watchdog_interval_seconds=0.01,
    )

    task = asyncio.create_task(supervisor.classify_video(work_id="video-1", lease_token=1, video_path="/tmp/clip.mp4"))
    await asyncio.sleep(0.02)
    video_worker = _find_worker(created, "video-0", 1)
    video_worker.last_heartbeat_monotonic = time.monotonic() - 0.3
    await asyncio.sleep(0.05)
    assert video_worker.killed is False
    assert not task.done()

    await video_worker.events.put(
        {
            "type": "result",
            "worker_generation": 1,
            "request_id": video_worker.sent_messages[0]["request_id"],
            "work_id": "video-1",
            "lease_token": 1,
            "results": [{"label": "Dunnock", "score": 0.95}],
        }
    )
    results = await task
    assert results[0]["label"] == "Dunnock"
    assert supervisor.get_metrics()["video"]["restarts"] == 0

    await supervisor.shutdown()


def _classify(supervisor: ClassifierSupervisor, work_id: str) -> "asyncio.Task[list[dict]]":
    return asyncio.create_task(
        supervisor.classify(
            priority="background",
            work_id=work_id,
            lease_token=1,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name=None,
            model_id=None,
        )
    )


async def _cancelled(task: asyncio.Task) -> None:
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
async def test_a_request_cancelled_while_its_pool_starts_leaves_the_loading_worker_alive():
    """A cold NPU compile of a large model outlasts a 15 s request lease. Cancelling the request
    used to terminate the worker mid-compile, so nothing was cached and every later request started
    the same cold load and timed out again (ConvNeXt Large: 299 of 299 in a model evaluation)."""
    gate = asyncio.Event()
    created: list[_FakeWorker] = []

    async def factory(**kwargs):
        worker = _GateReadyWorker(kwargs["worker_name"], kwargs["worker_generation"], gate=gate)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=5,
        hard_deadline_seconds=10,
        worker_factory=factory,
    )
    try:
        first = _classify(supervisor, "first")
        while not created:
            await asyncio.sleep(0)
        await _cancelled(first)
        assert not created[0].terminated and not created[0].killed

        gate.set()
        second = _classify(supervisor, "second")
        await _wait_for_sent(created)
        assert len(created) == 1
        assert created[0].sent_messages[0]["work_id"] == "second"
        await _cancelled(second)
    finally:
        await supervisor.shutdown()


@pytest.mark.asyncio
async def test_a_request_cancelled_while_a_lost_worker_is_restored_leaves_the_replacement_alive():
    gate = asyncio.Event()
    created: list[_FakeWorker] = []

    async def factory(**kwargs):
        if created:
            worker = _GateReadyWorker(kwargs["worker_name"], kwargs["worker_generation"], gate=gate)
        else:
            worker = _FakeWorker(kwargs["worker_name"], kwargs["worker_generation"])
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=0,
        background_worker_count=1,
        heartbeat_timeout_seconds=5,
        hard_deadline_seconds=10,
        worker_factory=factory,
    )
    try:
        await supervisor.start("background")
        supervisor._record_unavailable_slot("background", 0, "startup_failed")

        first = _classify(supervisor, "first")
        while len(created) < 2:
            await asyncio.sleep(0)
        await _cancelled(first)
        assert not created[1].terminated and not created[1].killed

        gate.set()
        second = _classify(supervisor, "second")
        while not created[1].sent_messages:
            await asyncio.sleep(0)
        assert len(created) == 2
        assert created[1].sent_messages[0]["work_id"] == "second"
        await _cancelled(second)
    finally:
        await supervisor.shutdown()


@pytest.mark.asyncio
async def test_supervisor_records_completed_finder_execution_from_the_current_lease():
    created = []

    async def factory(*, worker_name, worker_generation, **kwargs):
        worker = _FakeWorker(worker_name, worker_generation)
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=5,
        hard_deadline_seconds=5,
        worker_factory=factory,
    )
    try:
        task = asyncio.create_task(
            supervisor.classify(
                priority="live",
                work_id="fixture",
                lease_token=1,
                image_rgb=b"\x00\x00\x00",
                width=1,
                height=1,
                camera_name=None,
                model_id=None,
            )
        )
        await _wait_for_sent(created)
        request = created[0].sent_messages[0]
        evidence = {
            "model_id": "finder",
            "provider": "intel_npu",
            "devices": ["NPU"],
            "checked_at": "2026-10-25T08:00:00Z",
        }
        runtime = {"active_provider": "intel_npu", "crop_execution": evidence}
        await created[0].events.put(
            {
                "type": "result",
                "worker_generation": created[0].worker_generation,
                "request_id": request["request_id"],
                "work_id": request["work_id"],
                "lease_token": request["lease_token"],
                "results": [],
                "runtime": runtime,
            }
        )
        await task
        assert supervisor.get_metrics()["live"]["runtime"]["crop_execution"] == evidence
        assert supervisor.get_metrics()["live"]["crop_execution"]["devices"] == ["NPU"]
        # No assignment owns this late result, so it cannot replace accepted evidence.
        await created[0].events.put({"type": "result", "runtime": {"crop_execution": {"provider": "cpu"}}})
        await asyncio.sleep(0.01)
        assert supervisor.get_metrics()["live"]["runtime"]["crop_execution"] == evidence
        task = asyncio.create_task(
            supervisor.classify(
                priority="live",
                work_id="no-crop",
                lease_token=2,
                image_rgb=b"\x00\x00\x00",
                width=1,
                height=1,
                camera_name=None,
                model_id=None,
            )
        )

        async def sent_again():
            while len(created[0].sent_messages) < 2:
                await asyncio.sleep(0)

        await asyncio.wait_for(sent_again(), 2)
        request = created[0].sent_messages[-1]
        await created[0].events.put(
            {
                "type": "result",
                "worker_generation": created[0].worker_generation,
                "request_id": request["request_id"],
                "work_id": request["work_id"],
                "lease_token": request["lease_token"],
                "results": [],
                "runtime": {"active_provider": "intel_npu", "crop_execution": None},
            }
        )
        await task
        assert supervisor.get_metrics()["live"]["crop_execution"]["devices"] == ["NPU"]
    finally:
        await supervisor.shutdown()


@pytest.mark.asyncio
async def test_live_burst_waits_for_replacement_without_spending_inference_lease(monkeypatch):
    from PIL import Image

    from app.services import classification_admission, classifier_service
    from app.services.classification_admission import ClassificationLeaseExpiredError

    gate = asyncio.Event()
    spawned = asyncio.Event()
    created = []
    clock = [time.monotonic()]
    monkeypatch.setattr(
        classification_admission, "time", type("Clock", (), {"monotonic": lambda: clock[0], "time": time.time})
    )
    monkeypatch.setattr(classifier_service.settings.classification, "image_execution_mode", "subprocess")
    monkeypatch.setattr(classifier_service, "CLASSIFIER_LIVE_IMAGE_LEASE_TIMEOUT_SECONDS", 1.0)

    class Replacement(_GateReadyWorker):
        async def send(self, message):
            await super().send(message)
            await self.events.put(
                {
                    "type": "result",
                    "worker_generation": self.worker_generation,
                    **{key: message[key] for key in ("request_id", "work_id", "lease_token")},
                    "results": [{"label": "Robin", "score": 0.9}],
                }
            )

    async def factory(*, worker_name, worker_generation, **kwargs):
        if worker_generation == 1:
            worker = _ExitOnKillWorker(worker_name, worker_generation)
        else:
            worker = Replacement(worker_name, worker_generation, gate=gate)
            spawned.set()
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=60,
        hard_deadline_seconds=60,
        worker_factory=factory,
    )
    service = classifier_service.ClassifierService(supervisor=supervisor)
    image = Image.new("RGB", (32, 32))
    tasks = []

    async def classify():
        return await service.classify_async_live(image, queue_timeout_seconds=0.02)

    try:
        tasks.append(asyncio.create_task(classify()))
        await _wait_for_sent(created)
        clock[0] += 2
        with pytest.raises(ClassificationLeaseExpiredError):
            await asyncio.wait_for(tasks[0], 1)
        await asyncio.wait_for(spawned.wait(), 1)
        tasks.extend(asyncio.create_task(classify()) for _ in range(4))
        # Wait on the admission timers, independently of the clock driving leases.
        done, _ = await asyncio.wait(tasks[1:], timeout=0.08)
        assert not done
        clock[0] += 2
        gate.set()
        assert await asyncio.wait_for(asyncio.gather(*tasks[1:]), 1) == [[{"label": "Robin", "score": 0.9}]] * 4
        assert created[0].killed
        assert supervisor.get_metrics()["live"]["restarts"] == 1
        assert service.get_admission_status()["live"]["abandoned"] == 1
    finally:
        gate.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        await service.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("replacement_ready", [True, False])
async def test_mqtt_bounds_classification_recovery_and_keeps_a_result_when_ready(monkeypatch, replacement_ready):
    from PIL import Image

    from app.services import classifier_service, mqtt_service
    from app.services.event_processor import EventProcessor

    ready = asyncio.Event()
    spawned = asyncio.Event()
    assigned = asyncio.Event()
    release_result = asyncio.Event()
    results = []

    class Replacement(_GateReadyWorker):
        async def send(self, message):
            await super().send(message)
            assigned.set()
            await release_result.wait()
            await self.events.put(
                {
                    "type": "result",
                    "worker_generation": self.worker_generation,
                    **{key: message[key] for key in ("request_id", "work_id", "lease_token")},
                    "results": [{"label": "Robin", "score": 0.9}],
                }
            )

    async def factory(*, worker_name, worker_generation, **kwargs):
        if worker_generation == 1:
            return _FakeWorker(worker_name, worker_generation)
        spawned.set()
        return Replacement(worker_name, worker_generation, gate=ready)

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=60,
        hard_deadline_seconds=60,
        worker_factory=factory,
    )
    monkeypatch.setattr(classifier_service.settings.classification, "image_execution_mode", "subprocess")
    monkeypatch.setattr(mqtt_service, "MQTT_FRIGATE_HANDLER_TIMEOUT_SECONDS", 0.25)
    monkeypatch.setattr(supervisor, "live_worker_wait_budget", lambda: 0.25)
    service = classifier_service.ClassifierService(supervisor=supervisor)
    processor = EventProcessor(service)
    classify = processor._run_stage

    async def process(_payload):
        result = await classify(
            event_id="recovered",
            stage="classify_snapshot",
            timeout_seconds=0.15,
            coro=service.classify_async_live(Image.new("RGB", (32, 32))),
        )
        results.append(result)

    monkeypatch.setattr(processor, "process_mqtt_message", process)
    dispatch = replacement = None
    try:
        await supervisor.start("live")
        replacement = asyncio.create_task(
            supervisor._replace_worker(
                "live", 0, reason="worker_exited", assignment_error=ClassifierWorkerExitedError("test exit"), kill=False
            )
        )
        await asyncio.wait_for(spawned.wait(), 1)
        dispatch = asyncio.create_task(mqtt_service.MQTTService()._dispatch_frigate_message(processor, b"{}"))
        if replacement_ready:
            await asyncio.sleep(0.03)
            ready.set()
            await asyncio.wait_for(assigned.wait(), 0.1)
            await asyncio.sleep(0.27)
            release_result.set()
        await asyncio.wait_for(dispatch, 1)
        if replacement_ready:
            assert results == [(True, [{"label": "Robin", "score": 0.9}])]
            assert not processor.get_status()["stage_timeouts"]
        else:
            assert len(results) == 1 and results[0][0] is False
            assert not assigned.is_set()
            assert service.get_admission_status()["live"]["running"] == 0
    finally:
        ready.set()
        release_result.set()
        await asyncio.gather(*(task for task in (dispatch, replacement) if task is not None), return_exceptions=True)
        await service.shutdown()


@pytest.mark.asyncio
async def test_shutdown_abort_of_live_workers_does_not_quarantine_profile(tmp_path):
    profile = {"model_id": "bird", "provider": "intel_gpu"}
    policy = NativeCrashQuarantine(lambda: dict(profile), root=tmp_path)
    created: list[_FakeWorker] = []

    class _AbortOnTerminateWorker(_FakeWorker):
        async def terminate(self) -> None:
            self.exit_code = -signal.SIGABRT
            await super().terminate()

    async def factory(**kwargs):
        worker = _AbortOnTerminateWorker(kwargs["worker_name"], kwargs["worker_generation"])
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        video_worker_count=1,
        heartbeat_timeout_seconds=5,
        hard_deadline_seconds=10,
        worker_factory=factory,
        crash_quarantine=policy,
    )
    await supervisor.start()
    assert len(created) == 3

    await supervisor.shutdown()

    assert all(worker.terminated and worker.exit_code == -signal.SIGABRT for worker in created)
    assert list(tmp_path.glob("*.json")) == []
    assert policy.guard() == profile
    assert NativeCrashQuarantine(lambda: dict(profile), root=tmp_path).guard() == profile


@pytest.mark.asyncio
async def test_restart_pool_abort_of_live_worker_does_not_quarantine_profile(tmp_path):
    profile = {"model_id": "bird", "provider": "intel_gpu"}
    policy = NativeCrashQuarantine(lambda: dict(profile), root=tmp_path)
    created: list[_FakeWorker] = []

    class _AbortOnStopWorker(_FakeWorker):
        async def kill(self) -> None:
            self.exit_code = -signal.SIGABRT
            await super().kill()

        async def terminate(self) -> None:
            self.exit_code = -signal.SIGABRT
            await super().terminate()

    async def factory(**kwargs):
        worker = _AbortOnStopWorker(kwargs["worker_name"], kwargs["worker_generation"])
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=0,
        heartbeat_timeout_seconds=5,
        hard_deadline_seconds=10,
        worker_factory=factory,
        crash_quarantine=policy,
    )
    try:
        await supervisor.start("live")
        await supervisor.restart_pool("live")
        assert len(created) == 2
        assert created[0].exit_code == -signal.SIGABRT
        assert list(tmp_path.glob("*.json")) == []
        assert policy.guard() == profile
        assert supervisor._slots["live"][0].worker is created[1]
    finally:
        await supervisor.shutdown()


@pytest.mark.asyncio
async def test_restart_pool_still_quarantines_worker_that_crashed_before_restart(tmp_path):
    profile = {"model_id": "bird", "provider": "intel_gpu"}
    policy = NativeCrashQuarantine(lambda: dict(profile), root=tmp_path)
    created: list[_FakeWorker] = []

    async def factory(**kwargs):
        worker = _FakeWorker(kwargs["worker_name"], kwargs["worker_generation"])
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=0,
        heartbeat_timeout_seconds=5,
        hard_deadline_seconds=10,
        worker_factory=factory,
        crash_quarantine=policy,
        watchdog_interval_seconds=60,
    )
    try:
        await supervisor.start("live")
        created[0].exit_code = -signal.SIGABRT
        await supervisor.restart_pool("live")
        assert list(tmp_path.glob("*.json"))
        with pytest.raises(NativeCrashQuarantinedError):
            policy.guard()
        assert len(created) == 1
    finally:
        await supervisor.shutdown()


@pytest.mark.asyncio
async def test_genuine_midflight_crash_still_quarantines_profile(tmp_path):
    profile = {"model_id": "bird", "provider": "intel_gpu"}
    policy = NativeCrashQuarantine(lambda: dict(profile), root=tmp_path)
    created: list[_FakeWorker] = []

    async def factory(**kwargs):
        worker = _FakeWorker(kwargs["worker_name"], kwargs["worker_generation"])
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=0,
        heartbeat_timeout_seconds=5,
        hard_deadline_seconds=10,
        worker_factory=factory,
        crash_quarantine=policy,
        watchdog_interval_seconds=0.01,
    )
    try:
        await supervisor.start("live")
        request = asyncio.create_task(
            supervisor.classify(
                priority="live",
                work_id="midflight-1",
                lease_token=1,
                image_rgb=b"\x00\x00\x00",
                width=1,
                height=1,
                camera_name=None,
                model_id=None,
            )
        )
        await _wait_for_sent(created)
        created[0].exit_code = -signal.SIGABRT
        with pytest.raises(NativeCrashQuarantinedError):
            await asyncio.wait_for(request, 2)
        assert list(tmp_path.glob("*.json"))
        with pytest.raises(NativeCrashQuarantinedError):
            NativeCrashQuarantine(lambda: dict(profile), root=tmp_path).guard()
    finally:
        await supervisor.shutdown()


@pytest.mark.asyncio
async def test_shutdown_suppresses_concurrent_retirement_event_quarantine(tmp_path):
    from app.services.classifier_worker_protocol import build_retirement_event

    profile = {"model_id": "bird", "provider": "intel_gpu"}
    policy = NativeCrashQuarantine(lambda: dict(profile), root=tmp_path)
    created: list[_FakeWorker] = []

    class _RetireOnTerminateWorker(_FakeWorker):
        async def terminate(self) -> None:
            if self.current_request_id is not None:
                await self.events.put(
                    build_retirement_event(
                        worker_generation=self.worker_generation,
                        request_id=self.current_request_id,
                        work_id="shutdown-race",
                        lease_token=1,
                        error_code="CL_OUT_OF_RESOURCES",
                        error="teardown race",
                    )
                )
            self.exit_code = -signal.SIGABRT
            await asyncio.sleep(0)
            await super().terminate()

    async def factory(**kwargs):
        worker = _RetireOnTerminateWorker(kwargs["worker_name"], kwargs["worker_generation"])
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=0,
        heartbeat_timeout_seconds=5,
        hard_deadline_seconds=10,
        worker_factory=factory,
        crash_quarantine=policy,
    )
    await supervisor.start("live")
    request = asyncio.create_task(
        supervisor.classify(
            priority="live",
            work_id="shutdown-race",
            lease_token=1,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name=None,
            model_id=None,
        )
    )
    await _wait_for_sent(created)
    await supervisor.shutdown()
    request.cancel()
    await asyncio.gather(request, return_exceptions=True)

    assert list(tmp_path.glob("*.json")) == []
    assert policy.guard() == profile


@pytest.mark.asyncio
async def test_concurrent_start_and_classify_during_shutdown_do_not_clear_shutdown_guard(tmp_path):
    profile = {"model_id": "bird", "provider": "intel_gpu"}
    policy = NativeCrashQuarantine(lambda: dict(profile), root=tmp_path)
    created: list[_FakeWorker] = []
    terminate_started = asyncio.Event()
    release_terminate = asyncio.Event()

    class _SlowAbortOnTerminateWorker(_FakeWorker):
        async def terminate(self) -> None:
            terminate_started.set()
            await release_terminate.wait()
            self.exit_code = -signal.SIGABRT
            await super().terminate()

    async def factory(**kwargs):
        worker = _SlowAbortOnTerminateWorker(kwargs["worker_name"], kwargs["worker_generation"])
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=0,
        heartbeat_timeout_seconds=5,
        hard_deadline_seconds=10,
        worker_factory=factory,
        crash_quarantine=policy,
    )
    await supervisor.start("live")
    shutdown_task = asyncio.create_task(supervisor.shutdown())
    await asyncio.wait_for(terminate_started.wait(), 2)

    with pytest.raises(ClassifierWorkerExitedError, match="shutting down"):
        await supervisor.start("live")
    with pytest.raises(ClassifierWorkerExitedError, match="shutting down"):
        await supervisor.classify(
            priority="live",
            work_id="during-shutdown",
            lease_token=1,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name=None,
            model_id=None,
        )
    assert supervisor._shutting_down is True

    release_terminate.set()
    await asyncio.wait_for(shutdown_task, 2)
    assert len(created) == 1
    assert list(tmp_path.glob("*.json")) == []
    assert policy.guard() == profile


@pytest.mark.asyncio
async def test_shutdown_still_closes_workers_if_consumer_task_failed_with_exception():
    created: list[_FakeWorker] = []

    async def factory(**kwargs):
        worker = _FakeWorker(kwargs["worker_name"], kwargs["worker_generation"])
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=0,
        heartbeat_timeout_seconds=5,
        hard_deadline_seconds=10,
        worker_factory=factory,
    )
    await supervisor.start("live")

    async def failing_consumer():
        raise RuntimeError("boom in consumer")

    bad_task = asyncio.create_task(failing_consumer())
    supervisor._consumer_tasks.add(bad_task)
    await asyncio.sleep(0)

    await supervisor.shutdown()
    assert created[0].closed is True
    assert not supervisor._cleanup_pending


@pytest.mark.asyncio
async def test_handle_worker_retirement_returns_early_when_shutting_down(tmp_path):
    from app.services.classifier_worker_protocol import build_retirement_event

    profile = {"model_id": "bird", "provider": "intel_gpu"}
    policy = NativeCrashQuarantine(lambda: dict(profile), root=tmp_path)
    created: list[_FakeWorker] = []

    async def factory(**kwargs):
        worker = _FakeWorker(kwargs["worker_name"], kwargs["worker_generation"])
        created.append(worker)
        return worker

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=0,
        heartbeat_timeout_seconds=5,
        hard_deadline_seconds=10,
        worker_factory=factory,
        crash_quarantine=policy,
    )
    await supervisor.start("live")
    request = asyncio.create_task(
        supervisor.classify(
            priority="live",
            work_id="retire-during-shutdown",
            lease_token=1,
            image_rgb=b"\x00\x00\x00",
            width=1,
            height=1,
            camera_name=None,
            model_id=None,
        )
    )
    await _wait_for_sent(created)
    slot = supervisor._slots["live"][0]
    assignment = supervisor._assignments[slot.worker_name]
    supervisor._shutting_down = True
    await supervisor._handle_worker_retirement(
        slot,
        slot.worker_generation,
        slot.worker,
        assignment,
        build_retirement_event(
            worker_generation=slot.worker_generation,
            request_id=assignment.request_id,
            work_id="retire-during-shutdown",
            lease_token=1,
            error_code="CL_OUT_OF_RESOURCES",
            error="shutdown race",
        ),
    )
    await supervisor.shutdown()
    request.cancel()
    await asyncio.gather(request, return_exceptions=True)
    assert list(tmp_path.glob("*.json")) == []
    assert policy.guard() == profile
