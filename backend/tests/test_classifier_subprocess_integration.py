"""Real pipes, processes and supervisor recovery; inference alone is synthetic."""

import asyncio
import sys

import pytest

from app.services.classifier_supervisor import (
    ClassifierSupervisor,
    ClassifierWorkerDeadlineExceededError,
    ClassifierWorkerExitedError,
)
from app.services.classifier_worker_client import ClassifierWorkerClient


async def classify(supervisor, priority, token):
    return await supervisor.classify(
        priority=priority,
        work_id=f"integration-{token}",
        lease_token=token,
        image_b64="test-mode-image",
        camera_name=None,
        model_id=None,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("failed_lane", ["live", "background"])
async def test_real_worker_exit_recovers_without_restarting_other_lane(monkeypatch, failed_lane):
    monkeypatch.setenv("YA_WAMF_CLASSIFIER_WORKER_TEST_MODE", "1")
    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=10,
        hard_deadline_seconds=15,
        worker_ready_timeout_seconds=10,
    )
    other_lane = "background" if failed_lane == "live" else "live"
    processes = []
    try:
        await asyncio.wait_for(
            asyncio.gather(classify(supervisor, "live", 1), classify(supervisor, "background", 2)), 30
        )
        slot = supervisor._slots[failed_lane][0]
        other = supervisor._slots[other_lane][0].worker._process
        old = slot.worker._process
        processes.extend([old, other])
        generation = slot.worker_generation
        old.kill()
        await asyncio.wait_for(old.wait(), 5)

        async def replaced():
            while True:
                current = supervisor._slots[failed_lane][0]
                if current.worker_generation > generation and current.worker.get_status()["ready"]:
                    return current.worker._process
                await asyncio.sleep(0.01)

        processes.append(await asyncio.wait_for(replaced(), 20))
        results = await asyncio.wait_for(
            asyncio.gather(*(classify(supervisor, lane, i + 10) for i, lane in enumerate(["live", "background"] * 8))),
            20,
        )
        assert all(rows == [{"label": "WorkerTest", "score": 0.99}] for rows in results)
        assert supervisor._slots[other_lane][0].worker._process is other
        assert not supervisor._assignments
        assert not supervisor._pending_requests
    finally:
        await supervisor.shutdown()
    assert all(process.returncode is not None for process in processes)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["exit", "deadline"])
async def test_real_inflight_failure_is_bounded_and_next_request_recovers(failure):
    processes = []

    async def spawn(**kwargs):
        # Only the inference function is replaced; framing, pipes, heartbeat,
        # task ownership, process termination and replacement are production code.
        program = """
import asyncio, sys
from app.services.classifier_worker_process import run_worker_main
async def inference(**kwargs):
    if kwargs['image_b64'] == 'stall':
        await asyncio.Event().wait()
    return [{'label': 'Recovered', 'score': 0.9}]
asyncio.run(run_worker_main(classify_fn=inference, worker_generation=int(sys.argv[1]), heartbeat_interval_seconds=0.02))
"""
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            program,
            str(kwargs["worker_generation"]),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        processes.append(process)
        return process

    async def factory(**kwargs):
        return ClassifierWorkerClient(
            worker_name=kwargs["worker_name"],
            worker_generation=kwargs["worker_generation"],
            heartbeat_timeout_seconds=5,
            process_factory=spawn,
        )

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=1,
        heartbeat_timeout_seconds=5,
        hard_deadline_seconds=1,
        worker_ready_timeout_seconds=10,
        worker_factory=factory,
    )
    request = None
    try:
        await supervisor.start("background")
        request = asyncio.create_task(
            supervisor.classify(
                priority="background",
                work_id="blocked",
                lease_token=1,
                image_b64="stall",
                camera_name=None,
                model_id=None,
            )
        )

        async def busy():
            while not supervisor._slots["background"][0].worker.get_status()["busy"]:
                await asyncio.sleep(0.01)

        await asyncio.wait_for(busy(), 5)
        if failure == "exit":
            processes[0].kill()
        expected = ClassifierWorkerExitedError if failure == "exit" else ClassifierWorkerDeadlineExceededError
        with pytest.raises(expected):
            await asyncio.wait_for(request, 10)
        assert await asyncio.wait_for(classify(supervisor, "background", 2), 15) == [
            {"label": "Recovered", "score": 0.9}
        ]
        assert len(processes) == 2
        assert not supervisor._assignments
    finally:
        if request is not None:
            request.cancel()
            await asyncio.gather(request, return_exceptions=True)
        await supervisor.shutdown()
    assert all(process.returncode is not None for process in processes)


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="POSIX SIGTERM handling")
async def test_worker_process_terminates_cleanly_on_sigterm_without_running_atexit_hooks():
    import os
    import signal
    from app.services.classifier_worker_protocol import decode_protocol_message

    env = {**os.environ, "YA_WAMF_CLASSIFIER_WORKER_TEST_MODE": "1"}
    program = """
import atexit, os, signal
from app.services import classifier_worker_process

def _abort_in_atexit():
    os.abort()

atexit.register(_abort_in_atexit)

original_builder = classifier_worker_process._build_default_classify_fn

def _builder_that_installs_bad_sigterm():
    # Simulate a native runtime installing a broken SIGTERM handler during model load.
    signal.signal(signal.SIGTERM, lambda _s, _f: os.abort())
    return original_builder()

classifier_worker_process._build_default_classify_fn = _builder_that_installs_bad_sigterm
classifier_worker_process.main()
"""
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        program,
        "live-0",
        "1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    try:
        ready_line = await asyncio.wait_for(process.stdout.readline(), 10)
        assert decode_protocol_message(ready_line)["type"] == "ready"
        process.send_signal(signal.SIGTERM)
        exit_code = await asyncio.wait_for(process.wait(), 5)
        assert exit_code == -signal.SIGTERM
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="POSIX SIGTERM handling")
async def test_worker_process_sigterm_terminates_immediately_during_native_call():
    import os
    import signal
    import time

    env = {**os.environ, "YA_WAMF_CLASSIFIER_WORKER_TEST_MODE": "1"}
    program = """
import ctypes, os, sys
from app.services import classifier_worker_process

def _blocking_native_builder():
    sys.stderr.write("ENTER_NATIVE\\n")
    sys.stderr.flush()
    libc = ctypes.CDLL(None)
    # Block main thread inside a native C call so a deferred Python SIGTERM
    # handler would stall for the full sleep duration, whereas SIG_DFL exits now.
    libc.sleep(10)
    os.abort()

classifier_worker_process._build_default_classify_fn = _blocking_native_builder
classifier_worker_process.main()
"""
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        program,
        "live-0",
        "1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    try:
        marker = await asyncio.wait_for(process.stderr.readline(), 10)
        assert b"ENTER_NATIVE" in marker
        started = time.monotonic()
        process.send_signal(signal.SIGTERM)
        exit_code = await asyncio.wait_for(process.wait(), 3)
        elapsed = time.monotonic() - started
        assert exit_code == -signal.SIGTERM
        assert elapsed < 3.0
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


@pytest.mark.asyncio
@pytest.mark.skipif(not hasattr(os := __import__("os"), "waitid"), reason="POSIX waitid contract")
async def test_restart_pool_still_quarantines_unreaped_sigabrt_in_reap_race_window(monkeypatch, tmp_path):
    import os
    import threading
    import time
    from app.services.classifier_worker_client import ClassifierWorkerClient
    from app.services.native_crash_quarantine import NativeCrashQuarantine, NativeCrashQuarantinedError

    release = threading.Event()
    real_waitpid = os.waitpid

    def gated_waitpid(pid: int, options: int):
        if options == 0:
            release.wait(10)
        return real_waitpid(pid, options)

    monkeypatch.setattr(os, "waitpid", gated_waitpid)

    profile = {"model_id": "bird", "provider": "intel_gpu"}
    policy = NativeCrashQuarantine(lambda: dict(profile), root=tmp_path)
    program = """
import json, os, resource, signal, sys, time
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
sys.stdout.write(json.dumps({"type": "ready", "worker_generation": 1, "runtime": {"active_provider": "intel_gpu"}}) + "\\n")
sys.stdout.flush()
sys.stdin.readline()
os.kill(os.getpid(), signal.SIGABRT)
"""
    spawned: list[asyncio.subprocess.Process] = []

    async def process_factory(**_kwargs):
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            program,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        spawned.append(proc)
        return proc

    async def worker_factory(*, worker_name: str, worker_generation: int, **_kwargs):
        return ClassifierWorkerClient(
            worker_name=worker_name,
            worker_generation=worker_generation,
            heartbeat_timeout_seconds=5,
            process_factory=process_factory,
        )

    supervisor = ClassifierSupervisor(
        live_worker_count=1,
        background_worker_count=0,
        heartbeat_timeout_seconds=5,
        hard_deadline_seconds=10,
        worker_factory=worker_factory,
        crash_quarantine=policy,
        watchdog_interval_seconds=60,
    )
    try:
        await supervisor.start("live")
        proc = spawned[0]
        # Trigger a genuine SIGABRT while the reaper is gated so exit_code stays None.
        proc.stdin.write(b"crash\n")
        await proc.stdin.drain()
        deadline = time.monotonic() + 10
        while os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is None:
            assert time.monotonic() < deadline, "child never aborted"
            await asyncio.sleep(0.01)

        worker = supervisor._slots["live"][0].worker
        assert worker is not None
        assert worker.get_status()["exit_code"] is None

        restart_task = asyncio.create_task(supervisor.restart_pool("live"))
        await asyncio.sleep(0.05)
        release.set()
        await asyncio.wait_for(restart_task, 10)

        assert list(tmp_path.glob("*.json"))
        with pytest.raises(NativeCrashQuarantinedError):
            policy.guard()
    finally:
        release.set()
        await supervisor.shutdown()


@pytest.mark.asyncio
async def test_worker_process_exits_zero_on_stdin_eof_without_running_atexit_hooks():
    import os
    from app.services.classifier_worker_protocol import decode_protocol_message

    env = {**os.environ, "YA_WAMF_CLASSIFIER_WORKER_TEST_MODE": "1"}
    program = """
import atexit, os
from app.services import classifier_worker_process

atexit.register(os.abort)
classifier_worker_process.main()
"""
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        program,
        "live-0",
        "1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    try:
        ready_line = await asyncio.wait_for(process.stdout.readline(), 10)
        assert decode_protocol_message(ready_line)["type"] == "ready"
        process.stdin.close()
        exit_code = await asyncio.wait_for(process.wait(), 5)
        assert exit_code == 0
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform != "linux", reason="Linux signal contract without macOS crash reporter")
async def test_worker_process_does_not_mask_genuine_sigabrt_during_inference():
    import os
    import signal
    from app.services.classifier_worker_protocol import (
        build_classify_request,
        decode_protocol_message,
        encode_protocol_message,
    )

    env = {**os.environ, "YA_WAMF_CLASSIFIER_WORKER_TEST_MODE": "1"}
    program = """
import os, resource, signal
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
from app.services import classifier_worker_process

def _crashing_builder():
    def _crash(**_kwargs):
        os.kill(os.getpid(), signal.SIGABRT)
    return _crash

classifier_worker_process._build_default_classify_fn = _crashing_builder
classifier_worker_process.main()
"""
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        program,
        "live-0",
        "1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    try:
        ready_line = await asyncio.wait_for(process.stdout.readline(), 10)
        assert decode_protocol_message(ready_line)["type"] == "ready"
        req = build_classify_request(
            worker_generation=1,
            request_id="req-crash",
            work_id="work-crash",
            lease_token=1,
            image_b64="payload",
            camera_name=None,
            model_id=None,
        )
        process.stdin.write(encode_protocol_message(req))
        await process.stdin.drain()
        exit_code = await asyncio.wait_for(process.wait(), 5)
        assert exit_code == -signal.SIGABRT
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
