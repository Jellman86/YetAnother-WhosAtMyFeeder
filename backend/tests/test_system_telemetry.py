import asyncio
import os
import threading
from pathlib import Path

import httpx
import pytest

from app.main import app
from app.routers import stats as stats_router
from app.services.accelerator_telemetry import AcceleratorReading, AcceleratorSampler, NpuBusyTimeProbe
from app.services.system_telemetry import SystemTelemetrySample, SystemTelemetrySampler
from app.services.update_service import update_service


def test_process_sampler_without_posix_sysconf_reports_no_attribution(monkeypatch, tmp_path):
    from app.services.system_telemetry import ProcessLoadSampler

    monkeypatch.delattr(os, "sysconf", raising=False)
    sampler = ProcessLoadSampler(proc_root=tmp_path / "missing-proc")

    assert sampler.sample() == []


def test_process_sampler_with_unavailable_sysconf_reports_no_attribution(monkeypatch, tmp_path):
    from app.services.system_telemetry import ProcessLoadSampler

    def unavailable(name):
        raise ValueError("Unsupported configuration value")

    monkeypatch.setattr(os, "sysconf", unavailable, raising=False)
    sampler = ProcessLoadSampler(proc_root=tmp_path / "missing-proc")

    assert sampler.sample() == []


def _write_cpu_stat(path: Path, *, user: int, system: int, idle: int) -> None:
    path.write_text(f"cpu  {user} 0 {system} {idle} 0 0 0 0 0 0\n", encoding="utf-8")


def _npu(percent: float | None) -> tuple[AcceleratorReading, ...]:
    return (AcceleratorReading(id="accel0", kind="npu", label="NPU", scope="device", utilization_percent=percent),)


class _NoDrm:
    from app.services.accelerator_telemetry import DrmProbeDiagnostics

    diagnostics = DrmProbeDiagnostics()

    def read(self, now: float, pids: object) -> list[AcceleratorReading]:
        return []


class _NoNvidia:
    def read(self) -> list[AcceleratorReading]:
        return []


def test_sampler_reports_real_cpu_and_npu_utilization_from_counter_deltas(tmp_path: Path) -> None:
    proc_stat = tmp_path / "stat"
    npu_busy = tmp_path / "accel" / "accel0" / "device" / "npu_busy_time_us"
    npu_busy.parent.mkdir(parents=True)
    _write_cpu_stat(proc_stat, user=100, system=100, idle=800)
    npu_busy.write_text("100000\n", encoding="utf-8")
    clock_values = iter([10.0, 12.0])

    sampler = SystemTelemetrySampler(
        proc_stat_path=proc_stat,
        accelerator_sampler=AcceleratorSampler(
            npu_probe=NpuBusyTimeProbe(accel_root=tmp_path / "accel"),
            drm_probe=_NoDrm(),
            nvidia_probe=_NoNvidia(),
            clock=lambda: next(clock_values),
        ),
    )

    first = sampler.sample()
    assert first.cpu_percent is None
    assert first.primary_accelerator is not None
    assert first.primary_accelerator.label == "NPU"
    assert first.primary_accelerator.utilization_percent is None

    _write_cpu_stat(proc_stat, user=150, system=150, idle=900)
    npu_busy.write_text("500000\n", encoding="utf-8")

    second = sampler.sample()
    assert second.cpu_percent == 50.0
    assert second.primary_accelerator is not None
    assert second.primary_accelerator.kind == "npu"
    assert second.primary_accelerator.utilization_percent == 20.0


@pytest.mark.asyncio
async def test_system_telemetry_endpoint_returns_live_sample_without_caching(monkeypatch: pytest.MonkeyPatch) -> None:
    class StubSampler:
        def sample(self, pids=()) -> SystemTelemetrySample:
            return SystemTelemetrySample(cpu_percent=37.5, accelerators=_npu(18.2))

    monkeypatch.setattr(stats_router, "system_telemetry_sampler", StubSampler(), raising=False)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/system-telemetry")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "sampled_at": response.json()["sampled_at"],
        "cpu_percent": 37.5,
        "accelerator": {"kind": "npu", "label": "NPU", "utilization_percent": 18.2},
    }


@pytest.mark.asyncio
async def test_system_telemetry_endpoint_supplies_app_pids_for_gpu_sampling(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, list[int]] = {}

    class StubSampler:
        def sample(self, pids=()) -> SystemTelemetrySample:
            seen["pids"] = list(pids)
            return SystemTelemetrySample(cpu_percent=37.5, accelerators=_npu(18.2))

    class StubProcessSampler:
        def own_pids(self) -> list[int]:
            return [4242, 4243]

    monkeypatch.setattr(stats_router, "system_telemetry_sampler", StubSampler(), raising=False)
    monkeypatch.setattr(stats_router, "process_load_sampler", StubProcessSampler(), raising=False)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/system-telemetry")

    assert response.status_code == 200
    # DRM engine time is per client: without the app's pids the sidebar
    # cannot measure GPU use at all. The pids only attribute counters;
    # they are not part of the response.
    assert seen["pids"] == [4242, 4243]
    assert "4242" not in response.text


def test_own_pids_lists_the_app_tree_without_consuming_cpu_baselines(tmp_path: Path) -> None:
    from app.services.system_telemetry import ProcessLoadSampler

    proc = tmp_path / "proc"
    _write_process(proc, 100, ppid=1, comm="python", ticks=0, rss_pages=100, cmdline=["python", "-m", "uvicorn"])
    _write_process(
        proc,
        101,
        ppid=100,
        comm="python",
        ticks=0,
        rss_pages=50,
        cmdline=["python", "-m", "app.services.classifier_worker_process", "video-0", "3"],
    )
    _write_process(proc, 200, ppid=1, comm="frigate", ticks=0, rss_pages=999, cmdline=["frigate"])
    clock_values = iter([0.0, 2.0])
    sampler = ProcessLoadSampler(
        proc_root=proc,
        pid=100,
        cpu_count=4,
        clock_ticks_per_second=100,
        page_size=4096,
        clock=lambda: next(clock_values),
    )

    assert sampler.own_pids() == [100, 101]
    # Listing pids for the sidebar must not consume the history sampler's
    # CPU-delta baselines: the first real sample still has nothing to diff.
    assert all(load.cpu_percent is None for load in sampler.sample())


@pytest.mark.asyncio
async def test_telemetry_device_reads_do_not_run_on_the_request_event_loop(monkeypatch) -> None:
    event_loop_thread = threading.get_ident()

    class DeviceSampler:
        def sample(self, pids=()) -> SystemTelemetrySample:
            assert threading.get_ident() != event_loop_thread
            return SystemTelemetrySample(cpu_percent=12.5)

    monkeypatch.setattr(stats_router, "system_telemetry_sampler", DeviceSampler())
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/system-telemetry")
    assert response.status_code == 200
    assert response.json()["cpu_percent"] == 12.5
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.asyncio
async def test_waiting_for_a_telemetry_device_keeps_other_requests_responsive(monkeypatch) -> None:
    entered = threading.Event()
    release = threading.Event()
    finished = threading.Event()

    class BlockedDeviceSampler:
        def sample(self, pids=()) -> SystemTelemetrySample:
            entered.set()
            try:
                # A watchdog keeps the broken implementation from hanging the test.
                release.wait(timeout=2)
                return SystemTelemetrySample(cpu_percent=None)
            finally:
                finished.set()

    monkeypatch.setattr(stats_router, "system_telemetry_sampler", BlockedDeviceSampler())
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        telemetry = asyncio.create_task(client.get("/api/system-telemetry"))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            version = await client.get("/api/version")
            assert version.status_code == 200
            assert not finished.is_set(), "Telemetry blocked an unrelated API request"
        finally:
            release.set()
            await telemetry


@pytest.mark.asyncio
async def test_update_status_endpoint_is_never_browser_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    async def stub_status(current_version: str, branch: str, git_hash: str) -> dict:
        return {
            "current_version": current_version,
            "channel": branch,
            "latest_version": f"2.17.0-{branch}+abcdef0",
            "update_available": True,
            "release_url": "https://example.test/tree/dev",
            "checked_at": "2026-08-13T00:00:00+00:00",
            "enabled": True,
            "error": None,
        }

    monkeypatch.setattr(update_service, "get_status", stub_status)
    monkeypatch.setenv("APP_VERSION", "2.17.0-dev+1234567")
    monkeypatch.setenv("APP_BRANCH", "dev")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/update-status")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store, max-age=0"
    assert response.json()["update_available"] is True


@pytest.mark.asyncio
async def test_update_status_endpoint_requires_owner_access(monkeypatch: pytest.MonkeyPatch) -> None:
    """Public guests must not see the owner's update check or upgrade banner data (#1257)."""
    from app.auth import AuthContext, AuthLevel, require_owner
    from app.config import settings
    from app.main import app
    from app.services.update_service import update_service

    async def stub_status(current_version: str, *, branch: str, git_hash: str) -> dict:
        return {
            "current_version": current_version,
            "channel": branch,
            "latest_version": f"2.17.0-{branch}+abcdef0",
            "update_available": True,
            "release_url": "https://example.test/tree/dev",
            "checked_at": "2026-08-13T00:00:00+00:00",
            "enabled": True,
            "error": None,
        }

    monkeypatch.setattr(update_service, "get_status", stub_status)
    monkeypatch.setattr(settings.auth, "enabled", True)
    monkeypatch.setattr(settings.auth, "initial_setup_complete", True)
    monkeypatch.setattr(settings.public_access, "enabled", True)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        denied = await client.get("/api/update-status")
        assert denied.status_code in (401, 403)

        app.dependency_overrides[require_owner] = lambda: AuthContext(AuthLevel.OWNER, "owner")
        try:
            allowed = await client.get("/api/update-status")
        finally:
            app.dependency_overrides.pop(require_owner, None)

    assert allowed.status_code == 200
    assert allowed.json()["update_available"] is True


def test_process_sampler_names_crop_and_garden_workers_instead_of_python(tmp_path: Path) -> None:
    """Known Python child worker modules are given readable labels instead of python3.13 (#1253)."""
    from app.services.system_telemetry import ProcessLoadSampler

    proc = tmp_path / "proc"
    _write_process(proc, 100, ppid=1, comm="uvicorn", ticks=0, rss_pages=100, cmdline=["python3.13", "-m", "uvicorn"])
    _write_process(
        proc,
        101,
        ppid=100,
        comm="python3.13",
        ticks=0,
        rss_pages=40,
        cmdline=["/usr/local/bin/python3.13", "-m", "app.services.crop_process_worker"],
    )
    _write_process(
        proc,
        102,
        ppid=100,
        comm="python3.13",
        ticks=0,
        rss_pages=30,
        cmdline=["/usr/local/bin/python3.13", "-m", "app.services.garden_motion_worker"],
    )
    _write_process(
        proc,
        103,
        ppid=100,
        comm="python3.13",
        ticks=0,
        rss_pages=20,
        cmdline=["/usr/local/bin/python3.13", "-m", "app.services.garden_worker"],
    )
    sampler = ProcessLoadSampler(proc_root=proc, pid=100, cpu_count=4, clock_ticks_per_second=100, page_size=4096)
    by_pid = {load.pid: load for load in sampler.sample()}

    assert (by_pid[101].role, by_pid[101].label) == ("other_child", "crop worker")
    assert (by_pid[102].role, by_pid[102].label) == ("other_child", "garden motion worker")
    assert (by_pid[103].role, by_pid[103].label) == ("other_child", "garden worker")


def _write_process(
    proc: Path, pid: int, *, ppid: int, comm: str, ticks: int, rss_pages: int, cmdline: list[str]
) -> None:
    folder = proc / str(pid)
    folder.mkdir(parents=True, exist_ok=True)
    # Field order after the comm: state, ppid, ... utime is the 14th field of the line, stime the 15th.
    rest = ["S", str(ppid), "1", "1", "0", "-1", "0", "0", "0", "0", "0", str(ticks), "0", "0", "0"]
    (folder / "stat").write_text(f"{pid} ({comm}) " + " ".join(rest) + "\n", encoding="utf-8")
    (folder / "statm").write_text(f"{rss_pages + 10} {rss_pages} 0 0 0 0 0\n", encoding="utf-8")
    (folder / "cmdline").write_bytes(b"\0".join(part.encode() for part in cmdline) + b"\0")


def test_process_sampler_names_this_apps_processes_and_only_those(tmp_path: Path) -> None:
    """The app, its classifier workers and an ffmpeg it spawned are named; an unrelated
    process on the host is never listed. CPU is the share of the whole host over the
    interval, so it is on the same scale as the host figure."""
    from app.services.system_telemetry import ProcessLoadSampler

    proc = tmp_path / "proc"
    _write_process(proc, 100, ppid=1, comm="python", ticks=0, rss_pages=100, cmdline=["python", "-m", "uvicorn"])
    _write_process(
        proc,
        101,
        ppid=100,
        comm="python",
        ticks=0,
        rss_pages=50,
        cmdline=["python", "-m", "app.services.classifier_worker_process", "video-0", "3"],
    )
    _write_process(proc, 102, ppid=101, comm="ffmpeg", ticks=0, rss_pages=5, cmdline=["ffmpeg", "-i", "clip.mp4"])
    _write_process(proc, 200, ppid=1, comm="frigate", ticks=0, rss_pages=999, cmdline=["frigate"])
    clock_values = iter([0.0, 2.0])
    sampler = ProcessLoadSampler(
        proc_root=proc,
        pid=100,
        cpu_count=4,
        clock_ticks_per_second=100,
        page_size=4096,
        clock=lambda: next(clock_values),
    )

    first = sampler.sample()
    assert [load.pid for load in first] == [100, 101, 102]
    assert all(load.cpu_percent is None for load in first)

    # Two seconds later: the worker burned 4 s of CPU across 4 cores (50% of the host), the
    # main process 0.4 s (5%), ffmpeg nothing.
    _write_process(proc, 100, ppid=1, comm="python", ticks=40, rss_pages=100, cmdline=["python", "-m", "uvicorn"])
    _write_process(
        proc,
        101,
        ppid=100,
        comm="python",
        ticks=400,
        rss_pages=50,
        cmdline=["python", "-m", "app.services.classifier_worker_process", "video-0", "3"],
    )
    second = {load.pid: load for load in sampler.sample()}

    assert second[100].role == "main" and second[100].label == "YA-WAMF"
    assert second[100].cpu_percent == 5.0
    assert second[100].rss_bytes == 100 * 4096
    assert second[101].role == "video_worker" and second[101].label == "video-0"
    assert second[101].cpu_percent == 50.0
    assert second[102].role == "ffmpeg" and second[102].cpu_percent == 0.0
    assert 200 not in second


def test_history_keeps_a_rolling_window_and_measures_the_rest_of_the_host() -> None:
    from app.services.system_telemetry import ProcessLoad, SystemTelemetryHistory

    history = SystemTelemetryHistory(window_seconds=15, interval_seconds=5)
    sample = SystemTelemetrySample(cpu_percent=40.0, accelerators=_npu(12.0))
    processes = [
        ProcessLoad(pid=1, role="main", label="YA-WAMF", detail=None, cpu_percent=5.0, rss_bytes=10),
        ProcessLoad(pid=2, role="live_worker", label="live-0", detail=None, cpu_percent=25.5, rss_bytes=20),
    ]
    for at in (0.0, 5.0, 10.0, 15.0):
        history.record(sample, processes, at=at)

    snapshot = history.snapshot()
    assert [point.at for point in snapshot.points] == [5.0, 10.0, 15.0], "the window is three samples wide"
    assert snapshot.points[-1].app_cpu_percent == 30.5
    assert snapshot.points[-1].other_cpu_percent == 9.5
    assert snapshot.accelerator_label == "NPU"
    assert [load.label for load in snapshot.processes] == ["YA-WAMF", "live-0"]

    # The remainder can never be negative, however the per-process reads round.
    history.record(
        SystemTelemetrySample(cpu_percent=3.0),
        processes,
        at=20.0,
    )
    assert history.snapshot().points[-1].other_cpu_percent == 0.0


def test_history_retains_accelerator_descriptors_across_unmeasured_gaps_until_window_expires() -> None:
    from app.services.system_telemetry import SystemTelemetryHistory

    history = SystemTelemetryHistory(window_seconds=15, interval_seconds=5)
    gpu = AcceleratorReading(id="drm:card0", kind="gpu", label="Intel GPU", scope="app", utilization_percent=None)

    history.record(SystemTelemetrySample(cpu_percent=19.0, accelerators=(gpu,)), [], at=0.0)
    history.record(SystemTelemetrySample(cpu_percent=20.0, accelerators=()), [], at=5.0)

    mid = history.snapshot()
    assert [(item.id, item.label, item.utilization_percent) for item in mid.accelerators] == [
        ("drm:card0", "Intel GPU", None)
    ]
    assert mid.accelerator_kind == "gpu"
    assert mid.accelerator_label == "Intel GPU"
    assert mid.points[-1].accelerator_percent is None

    # Once the window rolls completely past every sample containing the device, its descriptor expires.
    history.record(SystemTelemetrySample(cpu_percent=21.0, accelerators=()), [], at=10.0)
    history.record(SystemTelemetrySample(cpu_percent=22.0, accelerators=()), [], at=15.0)
    expired = history.snapshot()
    assert expired.accelerators == []
    assert expired.accelerator_kind is None
    assert expired.accelerator_label is None


def test_primary_accelerator_prefers_readable_unmeasured_gpu_over_unreadable_device() -> None:
    nvidia = AcceleratorReading(
        id="nvidia-0",
        kind="gpu",
        label="NVIDIA GPU",
        scope="device",
        utilization_percent=None,
        unreadable="nvidia_no_counter",
    )
    intel = AcceleratorReading(
        id="gpu-0000:00:02.0",
        kind="gpu",
        label="Intel GPU",
        scope="app",
        utilization_percent=None,
    )
    sample = SystemTelemetrySample(cpu_percent=12.0, accelerators=(nvidia, intel))
    assert sample.primary_accelerator == intel


@pytest.mark.asyncio
async def test_system_telemetry_endpoint_distinguishes_named_null_zero_and_absent_accelerator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    samples = iter(
        [
            SystemTelemetrySample(
                cpu_percent=19.0,
                accelerators=(
                    AcceleratorReading(
                        id="drm:card0", kind="gpu", label="Intel GPU", scope="app", utilization_percent=None
                    ),
                ),
            ),
            SystemTelemetrySample(
                cpu_percent=19.0,
                accelerators=(
                    AcceleratorReading(
                        id="drm:card0", kind="gpu", label="Intel GPU", scope="app", utilization_percent=0.0
                    ),
                ),
            ),
            SystemTelemetrySample(cpu_percent=19.0, accelerators=()),
        ]
    )

    class StubSampler:
        def sample(self, pids=()) -> SystemTelemetrySample:
            return next(samples)

    monkeypatch.setattr(stats_router, "system_telemetry_sampler", StubSampler(), raising=False)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        first = (await client.get("/api/system-telemetry")).json()
        second = (await client.get("/api/system-telemetry")).json()
        third = (await client.get("/api/system-telemetry")).json()

    assert first["accelerator"] == {"kind": "gpu", "label": "Intel GPU", "utilization_percent": None}
    assert second["accelerator"] == {"kind": "gpu", "label": "Intel GPU", "utilization_percent": 0.0}
    assert third["accelerator"] is None


@pytest.mark.asyncio
async def test_system_telemetry_history_is_for_the_owner_only(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.system_telemetry import ProcessLoad, SystemTelemetryHistory

    history = SystemTelemetryHistory(window_seconds=10, interval_seconds=5)
    history.record(
        SystemTelemetrySample(cpu_percent=16.3, accelerators=_npu(0.0)),
        [ProcessLoad(pid=7, role="main", label="YA-WAMF", detail=None, cpu_percent=3.1, rss_bytes=1_000)],
        at=1_789_000_000.0,
    )
    monkeypatch.setattr(stats_router, "system_telemetry_history", history, raising=False)
    monkeypatch.setattr(stats_router, "_active_worker_accelerators", lambda: {}, raising=False)
    monkeypatch.setattr(
        stats_router,
        "collect_host_facts",
        lambda: {
            "cpu_count": 14,
            "cpu_quota": None,
            "memory_total_bytes": 24_000,
            "memory_limit_bytes": None,
            "effective_cpus": 14.0,
        },
        raising=False,
    )
    from app.config import settings

    monkeypatch.setattr(settings.auth, "enabled", True)
    monkeypatch.setattr(settings.auth, "initial_setup_complete", True)
    monkeypatch.setattr(settings.public_access, "enabled", True)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        denied = await client.get("/api/system-telemetry/history")
        assert denied.status_code in (401, 403)

        from app.auth import AuthContext, AuthLevel, require_owner

        app.dependency_overrides[require_owner] = lambda: AuthContext(AuthLevel.OWNER, "owner")
        try:
            response = await client.get("/api/system-telemetry/history")
        finally:
            app.dependency_overrides.pop(require_owner, None)

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["window_seconds"] == 10
    assert body["interval_seconds"] == 5.0
    assert body["host"] == {
        "cpu_count": 14,
        "cpu_quota": None,
        "memory_total_bytes": 24_000,
        "memory_limit_bytes": None,
        "effective_cpus": 14.0,
    }
    assert body["accelerator"] == {"kind": "npu", "label": "NPU"}
    assert body["accelerators"] == [
        {"id": "accel0", "kind": "npu", "label": "NPU", "scope": "device", "unreadable": None}
    ]
    assert body["points"] == [
        {
            "at": 1_789_000_000.0,
            "cpu_percent": 16.3,
            "accelerator_percent": 0.0,
            "app_cpu_percent": 3.1,
            "other_cpu_percent": 13.2,
            "accelerators": {"accel0": 0.0},
        }
    ]
    assert body["processes"] == [
        {
            "pid": 7,
            "role": "main",
            "label": "YA-WAMF",
            "detail": None,
            "cpu_percent": 3.1,
            "rss_bytes": 1_000,
            "accelerator": None,
        }
    ]
    assert body["app_rss_bytes"] == 1_000


def test_worker_accelerators_use_reported_runtime_and_ignore_cpu_or_plans() -> None:
    mapped = stats_router._worker_accelerators_from_status(
        {
            "active_provider": "intel_npu",
            "worker_pools": {
                "live": {"runtime": {"active_provider": "intel_npu"}},
                "background": {"runtime": {"active_provider": "intel_cpu"}},
                "video": {"runtime": {"active_provider": "cuda"}},
            },
        }
    )

    assert mapped["live_worker"].model_dump() == {"kind": "npu", "label": "NPU"}
    assert "background_worker" not in mapped
    assert mapped["video_worker"].model_dump() == {"kind": "gpu", "label": "NVIDIA GPU"}


@pytest.mark.asyncio
async def test_history_service_records_a_sample_each_tick() -> None:
    from app.services.system_telemetry import (
        ProcessLoad,
        SystemTelemetryHistory,
        SystemTelemetryHistoryService,
    )

    class StubSampler:
        def sample(self, pids: object = ()) -> SystemTelemetrySample:
            return SystemTelemetrySample(cpu_percent=10.0)

    class StubProcesses:
        def sample(self) -> list[ProcessLoad]:
            return [ProcessLoad(pid=1, role="main", label="YA-WAMF", detail=None, cpu_percent=2.0, rss_bytes=1)]

    history = SystemTelemetryHistory(window_seconds=100, interval_seconds=0.01)
    ticks = iter(range(1, 100))
    service = SystemTelemetryHistoryService(
        history=history, sampler=StubSampler(), process_sampler=StubProcesses(), wall_clock=lambda: float(next(ticks))
    )
    await service.start()
    await asyncio.sleep(0.08)
    await service.stop()

    points = history.snapshot().points
    assert len(points) >= 3
    assert points[0].other_cpu_percent == 8.0


def test_history_exports_only_the_last_two_drm_samples(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.accelerator_telemetry import DrmProbeDiagnostics
    from app.services.system_telemetry import SystemTelemetryHistory

    history = SystemTelemetryHistory()
    for at in (10.0, 15.0, 20.0):
        history.record(
            SystemTelemetrySample(cpu_percent=None, drm_diagnostics=DrmProbeDiagnostics(permission_denied=2)), [], at=at
        )
    monkeypatch.setattr(stats_router, "system_telemetry_history", history)
    body = stats_router.build_system_telemetry_history().model_dump(mode="json")
    assert [sample["at"] for sample in body["drm_diagnostics"]] == [15.0, 20.0]
    assert body["drm_diagnostics"][1]["diagnostic"]["permission_denied"] == 2
    history.record(SystemTelemetrySample(cpu_percent=None, drm_diagnostics=DrmProbeDiagnostics()), [], at=25.0)
    assert [sample.at for sample in history.snapshot().drm_diagnostics] == [20.0, 25.0]
    assert body["drm_diagnostics"][1]["at"] == 20.0
