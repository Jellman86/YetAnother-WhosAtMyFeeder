import asyncio
import os
import collections
import contextlib
import types
import time
from pathlib import Path
from unittest.mock import ANY, AsyncMock, MagicMock

import pytest

from app.services import auto_video_classifier_service as auto_video_classifier_module
from app.config import settings

AutoVideoClassifierService = auto_video_classifier_module.AutoVideoClassifierService


class _FakeDbContext:
    async def __aenter__(self):
        return object()

    async def __aexit__(self, exc_type, exc, tb):
        return False


def _patch_detection_lookup(monkeypatch: pytest.MonkeyPatch, detection):
    repo = MagicMock()
    repo.get_by_frigate_event = AsyncMock(return_value=detection)
    repo.get_video_classification_origin = AsyncMock(return_value="batch")
    monkeypatch.setattr(auto_video_classifier_module, "get_db", lambda: _FakeDbContext())
    monkeypatch.setattr(auto_video_classifier_module, "DetectionRepository", lambda _db: repo)
    return repo


@pytest.mark.asyncio
async def test_queue_classification_dedupes_pending_event_ids():
    service = AutoVideoClassifierService()

    first = await service.queue_classification("evt-queue-1", "cam1")
    second = await service.queue_classification("evt-queue-1", "cam1")

    assert first == "queued"
    assert second == "duplicate"
    assert service.get_status()["pending"] == 1


@pytest.mark.asyncio
async def test_restore_unfinished_jobs_rebuilds_memory_queue_from_durable_status(monkeypatch):
    service = AutoVideoClassifierService()
    repo = MagicMock()
    repo.get_video_classification_recovery_candidates = AsyncMock(
        return_value=[
            {"event_id": "evt-recover-pending", "camera": "cam1", "status": "pending"},
            {"event_id": "evt-recover-processing", "camera": "cam2", "status": "processing"},
        ]
    )
    monkeypatch.setattr(auto_video_classifier_module, "get_db", lambda: _FakeDbContext())
    monkeypatch.setattr(auto_video_classifier_module, "DetectionRepository", lambda _db: repo)

    restored = await service._restore_unfinished_jobs()

    assert restored == 2
    assert service._pending_ids == {"evt-recover-pending", "evt-recover-processing"}
    first = service._pending_queue.get_nowait()
    second = service._pending_queue.get_nowait()
    assert [first[0], second[0]] == ["evt-recover-pending", "evt-recover-processing"]


@pytest.mark.asyncio
@pytest.mark.parametrize("retry_pool", ["_precheck_retry_tasks", "_worker_failure_retry_tasks"])
async def test_durable_recovery_does_not_steal_sleeping_retry_ownership(monkeypatch, retry_pool):
    service = AutoVideoClassifierService()
    repo = MagicMock()
    repo.get_video_classification_recovery_candidates = AsyncMock(
        return_value=[{"event_id": "missing-event", "camera": "cam1", "status": "pending"}]
    )
    monkeypatch.setattr(auto_video_classifier_module, "get_db", lambda: _FakeDbContext())
    monkeypatch.setattr(auto_video_classifier_module, "DetectionRepository", lambda _db: repo)
    sleeping = asyncio.create_task(asyncio.Event().wait())
    getattr(service, retry_pool)["missing-event"] = sleeping
    try:
        assert await service._restore_unfinished_jobs() == 0
        assert service._pending_queue.empty()
    finally:
        sleeping.cancel()
        await asyncio.gather(sleeping, return_exceptions=True)


@pytest.mark.asyncio
async def test_precheck_retry_enters_normal_queue_with_exhausted_retry_budget(monkeypatch):
    service = AutoVideoClassifierService()
    service._running = True
    _patch_detection_lookup(monkeypatch, types.SimpleNamespace(video_classification_status="pending"))
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(service, "_update_status", AsyncMock(return_value=True))
    process = AsyncMock()
    monkeypatch.setattr(service, "_process_event", process)
    service._schedule_precheck_retry(
        frigate_event="missing-event", camera="cam1", fallback_to_snapshot=False, source="live", next_attempt=1
    )
    await service._precheck_retry_tasks["missing-event"]
    process.assert_not_awaited()
    assert service._pending_queue.get_nowait() == ("missing-event", "cam1", True, False, "live")
    assert service._pending_metadata["missing-event"]["precheck_retry_attempt"] == 1
    jobs = service.get_jobs_snapshot()
    assert len(jobs) == 1
    assert jobs[0]["phase"] == "waiting"


@pytest.mark.asyncio
@pytest.mark.parametrize("retry_kind", ["precheck", "worker"])
async def test_sleeping_retries_stay_visible_until_cancelled(monkeypatch, retry_kind):
    service = AutoVideoClassifierService()
    service._running = True
    if retry_kind == "precheck":
        service._schedule_precheck_retry(
            frigate_event="waiting-event",
            camera="cam1",
            fallback_to_snapshot=False,
            source="live",
            next_attempt=1,
            manual_requested=True,
        )
    else:
        service._schedule_worker_failure_requeue(
            frigate_event="waiting-event",
            camera="cam1",
            fallback_to_snapshot=False,
            source="live",
            reason_code="video_worker_unavailable",
        )
    try:
        jobs = service.get_jobs_snapshot()
        assert len(jobs) == 1
        assert jobs[0]["event_id"] == "waiting-event"
        assert jobs[0]["status"] == "queued"
        assert jobs[0]["phase"] == ("waiting_for_clip" if retry_kind == "precheck" else "waiting_for_worker")
        assert jobs[0]["source"] == ("manual" if retry_kind == "precheck" else "live")
        assert jobs[0]["created_at"] is not None
        # Displaying a wait must not make it consume a scheduler slot.
        assert service._pending_queue.empty()
        assert not service._pending_ids
        monkeypatch.setattr(service, "_update_status", AsyncMock(return_value=True))
        assert await service.queue_classification("waiting-event", "cam1", source="manual") == "duplicate"
        assert service.get_jobs_snapshot()[0]["source"] == "manual"
    finally:
        await service.stop()
    assert service.get_jobs_snapshot() == []


@pytest.mark.asyncio
async def test_manual_request_joins_sleeping_precheck_retry(monkeypatch):
    service = AutoVideoClassifierService()
    sleeping = asyncio.create_task(asyncio.Event().wait())
    service._precheck_retry_tasks["missing-event"] = sleeping
    monkeypatch.setattr(service, "_update_status", AsyncMock(return_value=True))
    try:
        assert await service.queue_classification("missing-event", "cam1", source="manual") == "duplicate"
        assert "missing-event" in service._manual_requested_ids
        assert service._pending_queue.empty()
    finally:
        sleeping.cancel()
        await asyncio.gather(sleeping, return_exceptions=True)


@pytest.mark.asyncio
async def test_queued_precheck_retry_keeps_its_budget_when_dispatched(monkeypatch):
    service = AutoVideoClassifierService()
    monkeypatch.setattr(settings.classification, "auto_video_classification", True)
    monkeypatch.setattr(service, "_update_status", AsyncMock(return_value=True))
    started = asyncio.Event()
    attempts = []

    async def process(_event, _camera, **kwargs):
        attempts.append(kwargs["precheck_retry_attempt"])
        service._running = False
        started.set()

    monkeypatch.setattr(service, "_process_event", process)
    assert (
        await service.queue_classification("missing-event", "cam1", source="live", precheck_retry_attempt=1) == "queued"
    )
    service._running = True
    processor = asyncio.create_task(service._process_queue_loop())
    try:
        await asyncio.wait_for(started.wait(), 2)
        assert attempts == [1]
    finally:
        service._running = False
        processor.cancel()
        await asyncio.gather(processor, *list(service._active_tasks.values()), return_exceptions=True)


@pytest.mark.asyncio
async def test_worker_failure_retry_can_reenter_the_queue_it_owns(monkeypatch):
    service = AutoVideoClassifierService()
    service._running = True
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(service, "_update_status", AsyncMock(return_value=True))
    service._schedule_worker_failure_requeue(
        frigate_event="worker-retry",
        camera="cam1",
        reason_code="video_worker_unavailable",
        fallback_to_snapshot=False,
        source="live",
    )
    await service._worker_failure_retry_tasks["worker-retry"]
    assert service._pending_queue.get_nowait() == ("worker-retry", "cam1", True, False, "live")


@pytest.mark.asyncio
async def test_precheck_retry_respects_manual_intent_joined_during_wait(monkeypatch):
    service = AutoVideoClassifierService()
    service._running = True
    _patch_detection_lookup(monkeypatch, types.SimpleNamespace(video_classification_status="pending"))
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(service, "_update_status", AsyncMock(return_value=True))
    service._manual_requested_ids.add("missing-event")
    service._schedule_precheck_retry(
        frigate_event="missing-event", camera="cam1", fallback_to_snapshot=False, source="live", next_attempt=1
    )
    await service._precheck_retry_tasks["missing-event"]
    assert service._pending_queue.get_nowait() == ("missing-event", "cam1", True, False, "live")
    assert service._pending_metadata["missing-event"]["manual_requested"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("queue_result,reason", [("blocked", "video_circuit_open"), ("deferred", "video_queue_full")])
async def test_precheck_retry_refusal_settles_instead_of_resetting_its_budget(monkeypatch, queue_result, reason):
    service = AutoVideoClassifierService()
    service._running = True
    _patch_detection_lookup(monkeypatch, types.SimpleNamespace(video_classification_status="pending"))
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(service, "queue_classification", AsyncMock(return_value=queue_result))
    monkeypatch.setattr(service, "_update_status", AsyncMock())
    monkeypatch.setattr(service, "_broadcast_reclassification_completed", AsyncMock())
    service._schedule_precheck_retry(
        frigate_event="missing-event", camera="cam1", fallback_to_snapshot=False, source="live", next_attempt=1
    )
    service._manual_requested_ids.add("missing-event")
    await service._precheck_retry_tasks["missing-event"]
    service._update_status.assert_awaited_once_with("missing-event", "failed", error=reason, broadcast=True)
    assert "missing-event" not in service._manual_requested_ids


@pytest.mark.asyncio
async def test_graceful_shutdown_returns_cancelled_active_job_to_pending(monkeypatch):
    service = AutoVideoClassifierService()
    lookup_started = asyncio.Event()
    never_complete = asyncio.Event()

    async def slow_event_lookup(*_args, **_kwargs):
        lookup_started.set()
        await never_complete.wait()

    service._update_status = AsyncMock()  # type: ignore[method-assign]
    monkeypatch.setattr(auto_video_classifier_module.frigate_client, "get_event_with_error", slow_event_lookup)
    monkeypatch.setattr(auto_video_classifier_module.broadcaster, "broadcast", AsyncMock())
    service._running = True
    task = asyncio.create_task(service._process_event("evt-shutdown-recovery", "cam1", skip_delay=True))
    await asyncio.wait_for(lookup_started.wait(), timeout=1.0)

    service._running = False
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    service._update_status.assert_any_await(
        "evt-shutdown-recovery",
        "pending",
        error=None,
        broadcast=False,
    )
    assert not any(call.args[1] == "failed" for call in service._update_status.await_args_list)


@pytest.mark.asyncio
async def test_cancelling_clip_acquisition_fails_the_job_and_leaves_no_clip_file(monkeypatch):
    service = AutoVideoClassifierService()
    loading = asyncio.Event()
    reserved: list[str] = []

    async def slow_clip_load(_event_id, dest_path, *, skip_delay=False):
        reserved.append(dest_path)
        loading.set()
        await asyncio.Event().wait()

    service._update_status = AsyncMock()  # type: ignore[method-assign]
    service._load_preferred_clip = slow_clip_load  # type: ignore[method-assign]
    monkeypatch.setattr(
        auto_video_classifier_module.frigate_client,
        "get_event_with_error",
        AsyncMock(return_value=({"id": "evt-acquire-cancel"}, None)),
    )
    monkeypatch.setattr(auto_video_classifier_module.broadcaster, "broadcast", AsyncMock())
    service._running = True
    task = asyncio.create_task(service._process_event("evt-acquire-cancel", "cam1", skip_delay=True))
    await asyncio.wait_for(loading.wait(), timeout=1.0)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert not os.path.exists(reserved[0])
    service._update_status.assert_any_await("evt-acquire-cancel", "failed", error="video_cancelled", broadcast=True)


@pytest.mark.asyncio
async def test_queue_classification_records_skip_delay_flag_per_job():
    service = AutoVideoClassifierService()

    await service.queue_classification("evt-queue-2", "cam1", skip_delay=False)
    event_id, camera, skip_delay, fallback_to_snapshot, source = service._pending_queue.get_nowait()
    service._pending_queue.task_done()

    assert event_id == "evt-queue-2"
    assert camera == "cam1"
    assert skip_delay is False
    assert fallback_to_snapshot is False
    assert source == "maintenance"


@pytest.mark.asyncio
async def test_queue_dispatch_keeps_original_time_for_clip_finalization(monkeypatch):
    service = AutoVideoClassifierService()
    event_id = "evt-queued-live-delay"
    queued_at = time.monotonic() - 60.0
    monkeypatch.setattr(
        service,
        "_get_mqtt_throttle_state",
        lambda _configured: {"throttled": False, "effective_max_concurrent": 1},
    )
    service._pending_queue.put_nowait((event_id, "cam1", False, False, "live"))
    service._pending_ids.add(event_id)
    service._pending_metadata[event_id] = {"queued_at": queued_at}
    dispatched_metadata = {}

    async def finish_job(*_args, **_kwargs):
        dispatched_metadata.update(service._active_metadata[event_id])
        service._running = False

    monkeypatch.setattr(service, "_process_event", AsyncMock(side_effect=finish_job))
    service._running = True
    try:
        await asyncio.wait_for(service._process_queue_loop(), timeout=2.0)
        assert dispatched_metadata["queued_at"] == queued_at
    finally:
        service._running = False
        await asyncio.gather(*service._active_tasks.values(), return_exceptions=True)


@pytest.mark.asyncio
async def test_existing_maintenance_relief_counts_one_slot_dispatches(monkeypatch):
    from app.services.mqtt_service import mqtt_service

    service = AutoVideoClassifierService()
    service._classifier = types.SimpleNamespace(get_admission_status=lambda: {"live": {"running": 1, "queued": 1}})
    monkeypatch.setattr(settings.classification, "background_worker_count", 4)
    monkeypatch.setattr(mqtt_service, "get_status", lambda: {"pressure_level": "normal"})
    monkeypatch.setattr(service, "_update_status", AsyncMock(return_value=True))
    monkeypatch.setattr(
        auto_video_classifier_module.maintenance_coordinator, "try_acquire", AsyncMock(return_value=True)
    )
    monkeypatch.setattr(auto_video_classifier_module.maintenance_coordinator, "release", AsyncMock())
    first_started, release_first, second_started = asyncio.Event(), asyncio.Event(), asyncio.Event()
    order = []

    async def process(event_id, *_args, **_kwargs):
        order.append(event_id)
        if len(order) == 1:
            first_started.set()
            await release_first.wait()
        else:
            second_started.set()
            service._running = False

    monkeypatch.setattr(service, "_process_event", process)
    for event_id in ("first", "second"):
        assert await service.queue_classification(event_id, "cam", source="maintenance") == "queued"
        service._pending_metadata[event_id]["queued_at"] = time.monotonic() - 60
    service._running = True
    processor = asyncio.create_task(service._process_queue_loop())
    try:
        await asyncio.wait_for(first_started.wait(), 1)
        await asyncio.sleep(0.05)
        assert order == ["first"]
        assert len(service._active_tasks) == 1
        assert service._pending_ids == {"second"}
        release_first.set()
        await asyncio.wait_for(second_started.wait(), 2)
        await asyncio.wait_for(processor, 2)
        await asyncio.gather(*list(service._active_tasks.values()))
        assert order == ["first", "second"]
        assert service._queue_metrics()["scheduler_pressure"]["relief_starts"] == 2
    finally:
        service._running = False
        release_first.set()
        processor.cancel()
        await asyncio.gather(processor, *list(service._active_tasks.values()), return_exceptions=True)


@pytest.mark.asyncio
async def test_scheduler_metrics_observe_existing_circuit_and_maintenance_waits(monkeypatch):
    service = AutoVideoClassifierService()
    monkeypatch.setattr(service, "_update_status", AsyncMock(return_value=True))
    monkeypatch.setattr(settings.classification, "auto_video_classification", True)
    for event_id, source in (("circuit", "live"), ("capacity", "maintenance")):
        assert await service.queue_classification(event_id, "cam", source=source) == "queued"

    monkeypatch.setattr(service, "_is_circuit_open", lambda source: source == "live")
    acquire = AsyncMock(return_value=False)
    monkeypatch.setattr(auto_video_classifier_module.maintenance_coordinator, "try_acquire", acquire)
    clock = [time.monotonic()]
    monkeypatch.setattr(auto_video_classifier_module, "time", types.SimpleNamespace(monotonic=lambda: clock[0]))

    async with service._queue_lock:
        assert not await service._dispatch_next_job({"effective_max_concurrent": 1})
        clock[0] += 1
        assert not await service._dispatch_next_job({"effective_max_concurrent": 1})
    clock[0] += 1
    service._observe_queue_state(None)
    assert service._pending_ids == {"circuit", "capacity"}
    assert service._pending_queue.qsize() == 2
    acquire.assert_awaited()
    assert service._queue_metrics()["scheduler_pressure"]["maintenance_capacity_wait_seconds"] == 2


@pytest.mark.asyncio
async def test_open_circuit_does_not_block_another_jobs_lane(monkeypatch):
    service = AutoVideoClassifierService()
    monkeypatch.setattr(service, "_update_status", AsyncMock(return_value=True))
    monkeypatch.setattr(settings.classification, "auto_video_classification", True)
    assert await service.queue_classification("circuit", "cam", source="live") == "queued"
    monkeypatch.setattr(service, "_is_circuit_open", lambda source: source == "live")

    previous = time.monotonic()
    async with service._queue_lock:
        assert not await service._dispatch_next_job({"effective_max_concurrent": 1})
    monkeypatch.setattr(auto_video_classifier_module, "time", types.SimpleNamespace(monotonic=lambda: previous + 2))
    service._observe_queue_state(None)
    assert service._queue_metrics()["scheduler_pressure"]["circuit_wait_seconds"] > 0
    monkeypatch.setattr(auto_video_classifier_module, "time", time)

    assert await service.queue_classification("ready", "cam", source="manual") == "queued"
    process = AsyncMock()
    monkeypatch.setattr(service, "_process_event", process)
    async with service._queue_lock:
        assert await service._dispatch_next_job({"effective_max_concurrent": 1})
    await asyncio.gather(*list(service._active_tasks.values()))
    process.assert_awaited_once()
    assert process.await_args.args[0] == "ready"
    assert service._pending_ids == {"circuit"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("queued_at", "skip_delay", "expected_sleeps"),
    [(40.0, False, []), (80.0, False, [10.0]), (100.0, False, [30.0]), (None, False, [30.0]), (80.0, True, [])],
)
async def test_clip_finalization_wait_credits_elapsed_queue_time(
    monkeypatch, tmp_path, queued_at, skip_delay, expected_sleeps
):
    service = AutoVideoClassifierService()
    event_id = "evt-elapsed-clip-delay"
    if queued_at is not None:
        service._active_metadata[event_id] = {"queued_at": queued_at}
    monkeypatch.setattr(settings.classification, "video_classification_delay", 30)
    monkeypatch.setattr(auto_video_classifier_module.time, "monotonic", lambda: 100.0)
    sleep = AsyncMock()
    monkeypatch.setattr(auto_video_classifier_module.asyncio, "sleep", sleep)
    download = AsyncMock(return_value=(True, None))
    monkeypatch.setattr(auto_video_classifier_module.frigate_client, "download_clip_to_file", download)
    monkeypatch.setattr(service, "_clip_file_error", AsyncMock(return_value=None))

    loaded, error = await service._wait_for_clip(event_id, str(tmp_path / "clip.mp4"), skip_delay=skip_delay)

    assert (loaded, error) == (True, None)
    assert [call.args[0] for call in sleep.await_args_list] == expected_sleeps
    download.assert_awaited_once()


@pytest.mark.asyncio
async def test_elapsed_finalization_grace_keeps_unavailable_clip_retry_backoff(monkeypatch, tmp_path):
    service = AutoVideoClassifierService()
    service._active_metadata["evt-delay-retry"] = {"queued_at": 80.0}
    monkeypatch.setattr(settings.classification, "video_classification_delay", 30)
    monkeypatch.setattr(settings.classification, "video_classification_max_retries", 3)
    monkeypatch.setattr(settings.classification, "video_classification_retry_interval", 15)
    monkeypatch.setattr(auto_video_classifier_module.time, "monotonic", lambda: 100.0)
    sleep = AsyncMock()
    monkeypatch.setattr(auto_video_classifier_module.asyncio, "sleep", sleep)
    download = AsyncMock(return_value=(False, "clip_unavailable"))
    monkeypatch.setattr(auto_video_classifier_module.frigate_client, "download_clip_to_file", download)

    result = await service._wait_for_clip("evt-delay-retry", str(tmp_path / "clip.mp4"))

    assert result == (False, "clip_unavailable")
    assert [call.args[0] for call in sleep.await_args_list] == [10.0, 15, 30, 60]
    assert download.await_count == 4


@pytest.mark.asyncio
async def test_clip_finalization_wait_remains_cancellable(monkeypatch, tmp_path):
    service = AutoVideoClassifierService()
    service._active_metadata["evt-delay-cancel"] = {"queued_at": time.monotonic()}
    monkeypatch.setattr(settings.classification, "video_classification_delay", 30)
    monkeypatch.setattr(auto_video_classifier_module.asyncio, "sleep", AsyncMock(side_effect=asyncio.CancelledError))
    download = AsyncMock()
    monkeypatch.setattr(auto_video_classifier_module.frigate_client, "download_clip_to_file", download)

    with pytest.raises(asyncio.CancelledError):
        await service._wait_for_clip("evt-delay-cancel", str(tmp_path / "clip.mp4"))

    download.assert_not_awaited()


@pytest.mark.asyncio
async def test_queue_classification_records_job_source_per_job():
    service = AutoVideoClassifierService()

    await service.queue_classification("evt-queue-live", "cam1", source="live")
    event_id, camera, skip_delay, fallback_to_snapshot, source = service._pending_queue.get_nowait()
    service._pending_queue.task_done()

    assert event_id == "evt-queue-live"
    assert camera == "cam1"
    assert skip_delay is True
    assert fallback_to_snapshot is False
    assert source == "live"


@pytest.mark.asyncio
async def test_manual_reclassify_joins_existing_event_owner_and_changes_job_presentation():
    service = AutoVideoClassifierService()
    service._update_status = AsyncMock(return_value=True)  # type: ignore[method-assign]

    assert (
        await service.queue_classification(
            "evt-manual-join",
            "cam1",
            source="maintenance",
        )
        == "queued"
    )
    assert (
        await service.queue_classification(
            "evt-manual-join",
            "cam1",
            fallback_to_snapshot=True,
            source="manual",
        )
        == "duplicate"
    )

    assert service._manual_requested_ids == {"evt-manual-join"}
    assert service._pending_metadata["evt-manual-join"]["manual_requested"] is True
    jobs = service.get_jobs_snapshot()
    assert jobs == [
        {
            **jobs[0],
            "id": "reclassify:evt-manual-join",
            "event_id": "evt-manual-join",
            "kind": "reclassify",
            "source": "manual",
            "status": "queued",
        }
    ]


@pytest.mark.asyncio
async def test_manual_reclassify_fails_fast_when_its_circuit_is_open(monkeypatch: pytest.MonkeyPatch):
    service = AutoVideoClassifierService()
    service._update_status = AsyncMock(return_value=True)  # type: ignore[method-assign]
    monkeypatch.setattr(settings.classification, "video_classification_failure_threshold", 1)

    service._record_failure("evt-manual-failure", "video_timeout", source="manual")

    assert (
        await service.queue_classification(
            "evt-manual-blocked",
            "cam1",
            source="manual",
        )
        == "blocked"
    )
    service._update_status.assert_not_awaited()
    assert service.get_status()["manual_circuit_open"] is True


def test_active_manual_job_snapshot_reports_real_frame_progress():
    service = AutoVideoClassifierService()
    service._active_metadata["evt-manual-progress"] = {
        "source": "manual",
        "manual_requested": True,
        "started_at_epoch": time.time() - 2,
        "updated_at_epoch": time.time(),
        "phase": "analyzing",
        "current": 7,
        "total": 15,
    }

    job = service.get_jobs_snapshot()[0]

    assert job["id"] == "reclassify:evt-manual-progress"
    assert job["kind"] == "reclassify"
    assert job["status"] == "running"
    assert job["phase"] == "analyzing"
    assert job["current"] == 7
    assert job["total"] == 15
    assert job["updated_at"] is not None


def test_active_job_snapshot_preserves_original_queue_timestamp():
    service = AutoVideoClassifierService()
    service._active_metadata["evt-stable-order"] = {
        "source": "maintenance",
        "queued_at_epoch": 1_700_000_000.0,
        "started_at_epoch": 1_700_000_010.0,
        "updated_at_epoch": 1_700_000_020.0,
        "phase": "analyzing",
        "current": 1,
        "total": 15,
    }

    job = service.get_jobs_snapshot()[0]

    assert job["created_at"] == "2023-11-14T22:13:20+00:00"
    assert job["updated_at"] == "2023-11-14T22:13:40+00:00"


@pytest.mark.asyncio
async def test_queue_classification_respects_bounded_capacity(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(auto_video_classifier_module, "MAX_PENDING_QUEUE", 2)
    service = AutoVideoClassifierService()
    service._update_status = AsyncMock(return_value=True)  # type: ignore[method-assign]

    first = await service.queue_classification("evt-capacity-1", "cam1")
    second = await service.queue_classification("evt-capacity-2", "cam1")
    third = await service.queue_classification("evt-capacity-3", "cam1")

    assert first == "queued"
    assert second == "queued"
    assert third == "deferred"
    assert service.get_status()["pending"] == 2
    assert service.get_status()["pending_available"] == 0


@pytest.mark.asyncio
async def test_queue_classification_does_not_claim_durable_deferral_without_a_detection(monkeypatch):
    monkeypatch.setattr(auto_video_classifier_module, "MAX_PENDING_QUEUE", 1)
    service = AutoVideoClassifierService()
    service._update_status = AsyncMock(return_value=False)  # type: ignore[method-assign]

    assert await service.queue_classification("evt-memory-only", "cam1") == "queued"
    assert await service.queue_classification("evt-not-durable", "cam1") == "full"


@pytest.mark.asyncio
async def test_queue_classification_reports_full_when_memory_and_durable_state_are_unavailable(monkeypatch):
    monkeypatch.setattr(auto_video_classifier_module, "MAX_PENDING_QUEUE", 1)
    service = AutoVideoClassifierService()
    service._update_status = AsyncMock(side_effect=RuntimeError("database unavailable"))  # type: ignore[method-assign]

    assert await service.queue_classification("evt-memory-only", "cam1") == "queued"
    assert await service.queue_classification("evt-no-recovery", "cam1") == "full"


@pytest.mark.asyncio
async def test_queue_classification_dedupes_under_concurrent_enqueues():
    service = AutoVideoClassifierService()

    results = await asyncio.gather(*[service.queue_classification("evt-race-1", "cam1") for _ in range(20)])

    assert results.count("queued") == 1
    assert results.count("duplicate") == 19
    assert service.get_status()["pending"] == 1


@pytest.mark.asyncio
async def test_recording_clip_listener_requeues_failed_detection_for_retriable_error(monkeypatch):
    service = AutoVideoClassifierService()
    service._running = True
    detection = types.SimpleNamespace(
        video_classification_status="failed",
        video_classification_error="clip_not_found",
        camera_name="cam1",
    )
    _patch_detection_lookup(monkeypatch, detection)
    queue = AsyncMock(return_value="queued")
    diagnostics = MagicMock()
    monkeypatch.setattr(service, "queue_classification", queue)
    monkeypatch.setattr(service, "_record_diagnostic", diagnostics)

    await service._on_recording_clip_cached("evt-late-clip")

    queue.assert_awaited_once_with(
        "evt-late-clip", "cam1", skip_delay=True, source="maintenance", origin="batch", captured_at_epoch=None
    )
    diagnostics.assert_called_once()
    assert diagnostics.call_args.kwargs["reason_code"] == "auto_classify_retry_after_late_clip"
    assert diagnostics.call_args.kwargs["context"] == {"prior_error": "clip_not_found"}


@pytest.mark.asyncio
async def test_recording_clip_listener_skips_completed_detection(monkeypatch):
    service = AutoVideoClassifierService()
    service._running = True
    detection = types.SimpleNamespace(
        video_classification_status="completed",
        video_classification_error="clip_not_found",
        camera_name="cam1",
    )
    _patch_detection_lookup(monkeypatch, detection)
    queue = AsyncMock(return_value="queued")
    monkeypatch.setattr(service, "queue_classification", queue)

    await service._on_recording_clip_cached("evt-completed")

    queue.assert_not_awaited()


@pytest.mark.asyncio
async def test_recording_clip_listener_skips_non_retriable_error(monkeypatch):
    service = AutoVideoClassifierService()
    service._running = True
    detection = types.SimpleNamespace(
        video_classification_status="failed",
        video_classification_error="clip_decode_failed",
        camera_name="cam1",
    )
    _patch_detection_lookup(monkeypatch, detection)
    queue = AsyncMock(return_value="queued")
    monkeypatch.setattr(service, "queue_classification", queue)

    await service._on_recording_clip_cached("evt-decode-failed")

    queue.assert_not_awaited()


@pytest.mark.asyncio
async def test_recording_clip_listener_skips_when_already_in_flight(monkeypatch):
    service = AutoVideoClassifierService()
    service._running = True
    task = asyncio.create_task(asyncio.sleep(60))
    service._active_tasks["evt-in-flight"] = task
    queue = AsyncMock(return_value="queued")
    monkeypatch.setattr(service, "queue_classification", queue)
    try:
        await service._on_recording_clip_cached("evt-in-flight")
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    queue.assert_not_awaited()


@pytest.mark.asyncio
async def test_recording_clip_listener_skips_when_precheck_retry_pending(monkeypatch):
    service = AutoVideoClassifierService()
    service._running = True
    task = asyncio.create_task(asyncio.sleep(60))
    service._precheck_retry_tasks["evt-precheck-pending"] = task
    queue = AsyncMock(return_value="queued")
    monkeypatch.setattr(service, "queue_classification", queue)
    try:
        await service._on_recording_clip_cached("evt-precheck-pending")
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    queue.assert_not_awaited()


@pytest.mark.asyncio
async def test_recording_clip_listener_handles_missing_detection(monkeypatch):
    service = AutoVideoClassifierService()
    service._running = True
    _patch_detection_lookup(monkeypatch, None)
    queue = AsyncMock(return_value="queued")
    monkeypatch.setattr(service, "queue_classification", queue)

    await service._on_recording_clip_cached("evt-missing")

    queue.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_status_prunes_completed_active_tasks():
    service = AutoVideoClassifierService()

    async def _done():
        return None

    task = asyncio.create_task(_done())
    await task
    service._active_tasks["evt-finished-1"] = task

    status = service.get_status()

    assert status["active"] == 0
    assert "evt-finished-1" not in service._active_tasks


@pytest.mark.asyncio
async def test_trigger_classification_uses_bounded_queue_path(monkeypatch: pytest.MonkeyPatch):
    service = AutoVideoClassifierService()
    queue = AsyncMock(return_value="queued")
    service.queue_classification = queue  # type: ignore[method-assign]

    monkeypatch.setattr(settings.classification, "auto_video_classification", True)

    await service.trigger_classification("evt-trigger-1", "cam1")

    queue.assert_awaited_once_with(
        "evt-trigger-1", "cam1", skip_delay=False, source="live", origin="auto", captured_at_epoch=ANY
    )


@pytest.mark.asyncio
async def test_trigger_classification_ignores_open_maintenance_circuit(monkeypatch: pytest.MonkeyPatch):
    service = AutoVideoClassifierService()
    queue = AsyncMock(return_value="queued")
    service.queue_classification = queue  # type: ignore[method-assign]

    monkeypatch.setattr(settings.classification, "auto_video_classification", True)
    monkeypatch.setattr(settings.classification, "video_classification_failure_threshold", 1)

    service._record_failure("evt-maint-open", "video_timeout", source="maintenance")
    assert service.get_status()["maintenance_circuit_open"] is True
    assert service.get_status()["circuit_open"] is False

    await service.trigger_classification("evt-trigger-live-ok", "cam1")

    queue.assert_awaited_once_with(
        "evt-trigger-live-ok", "cam1", skip_delay=False, source="live", origin="auto", captured_at_epoch=ANY
    )


@pytest.mark.asyncio
async def test_wait_for_clip_stops_retrying_on_terminal_clip_not_retained(monkeypatch: pytest.MonkeyPatch, tmp_path):
    service = AutoVideoClassifierService()
    fetch = AsyncMock(return_value=(False, "clip_not_retained"))
    monkeypatch.setattr(auto_video_classifier_module.frigate_client, "download_clip_to_file", fetch)
    monkeypatch.setattr(settings.classification, "video_classification_delay", 0)
    monkeypatch.setattr(settings.classification, "video_classification_max_retries", 4)
    monkeypatch.setattr(settings.classification, "video_classification_retry_interval", 0)

    loaded, error = await service._wait_for_clip("evt-no-recordings", str(tmp_path / "clip.mp4"), skip_delay=True)

    assert loaded is False
    assert error == "clip_not_retained"
    assert fetch.await_count == 1


@pytest.mark.asyncio
async def test_terminal_missing_clip_does_not_open_circuit():
    service = AutoVideoClassifierService()

    service._record_failure("evt-a", "clip_not_retained")
    service._record_failure("evt-b", "clip_not_retained")
    service._record_failure("evt-c", "clip_not_retained")

    status = service.get_status()
    assert status["failure_count"] == 0
    assert status["circuit_open"] is False


# ---------------------------------------------------------------------------
# Circuit-breaker: Frigate-connectivity errors must not count toward threshold
# ---------------------------------------------------------------------------

FRIGATE_SIDE_ERROR_CODES = [
    # Precheck / event lookup
    "event_not_found",
    "event_timeout",
    "event_request_error",
    "event_unknown_error",
    "event_http_404",
    "event_http_500",
    "event_http_503",
    # Clip fetch
    "clip_not_retained",
    "clip_not_found",
    "clip_timeout",
    "clip_request_error",
    "clip_unknown_error",
    "clip_http_400",
    "clip_http_502",
    "clip_invalid",
    "clip_decode_failed",
    # Snapshot fallback could not load any media before inference
    "snapshot_fetch_failed",
    # Task lifecycle
    "video_cancelled",
]

ML_INFERENCE_ERROR_CODES = [
    "video_timeout",
    "video_exception",
]

SAFE_VIDEO_OUTCOME_CODES = [
    "video_no_results",
]


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["live", "manual", "maintenance"])
async def test_frigate_connectivity_errors_do_not_increment_failure_count(source):
    """Every Frigate-side error code must be silently ignored by the circuit breaker."""
    service = AutoVideoClassifierService()
    for i, code in enumerate(FRIGATE_SIDE_ERROR_CODES):
        service._record_failure(f"evt-frigate-{i}", code, source=source)

    status = service.get_circuit_status(source)
    assert status["failure_count"] == 0, f"Expected 0 failures after Frigate-side errors, got {status['failure_count']}"
    assert status["open"] is False


@pytest.mark.asyncio
async def test_frigate_connectivity_errors_do_not_open_circuit_at_threshold(monkeypatch):
    """Accumulating Frigate errors past the configured threshold must not open the circuit."""
    monkeypatch.setattr(
        settings.classification,
        "video_classification_failure_threshold",
        3,
    )
    service = AutoVideoClassifierService()

    # Drive 5 Frigate-side failures — more than the threshold of 3.
    for i in range(5):
        service._record_failure(f"evt-fc-{i}", "event_not_found")

    status = service.get_status()
    assert status["circuit_open"] is False


@pytest.mark.asyncio
async def test_process_event_precheck_failures_do_not_increment_circuit_count(monkeypatch):
    """Frigate precheck failures must pass their error code through to _record_failure()."""
    service = AutoVideoClassifierService()

    monkeypatch.setattr(
        auto_video_classifier_module.frigate_client,
        "get_event_with_error",
        AsyncMock(return_value=(None, "event_http_503")),
    )
    monkeypatch.setattr(auto_video_classifier_module.broadcaster, "broadcast", AsyncMock())
    monkeypatch.setattr(service, "_update_status", AsyncMock())
    monkeypatch.setattr(service, "_auto_delete_if_missing", AsyncMock())
    monkeypatch.setattr(service, "_record_diagnostic", lambda *args, **kwargs: None)

    await service._process_event("evt-precheck-1", "cam1", skip_delay=True)

    status = service.get_status()
    assert status["failure_count"] == 0
    assert status["circuit_open"] is False


@pytest.mark.asyncio
async def test_ml_inference_errors_do_increment_failure_count():
    """ML inference failure codes must count toward the circuit-breaker threshold."""
    service = AutoVideoClassifierService()
    for i, code in enumerate(ML_INFERENCE_ERROR_CODES):
        service._record_failure(f"evt-ml-{i}", code)

    status = service.get_status()
    assert status["failure_count"] == len(ML_INFERENCE_ERROR_CODES)


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["live", "maintenance"])
async def test_safe_video_outcomes_do_not_increment_or_open_circuit(monkeypatch, source):
    """A healthy temporal abstention must not suppress later video work."""
    monkeypatch.setattr(
        settings.classification,
        "video_classification_failure_threshold",
        2,
    )
    service = AutoVideoClassifierService()

    for index in range(4):
        service._record_failure(
            f"evt-abstention-{source}-{index}",
            SAFE_VIDEO_OUTCOME_CODES[index % len(SAFE_VIDEO_OUTCOME_CODES)],
            source=source,
        )

    circuit = service.get_circuit_status(source)
    assert circuit["failure_count"] == 0
    assert circuit["open"] is False


@pytest.mark.asyncio
async def test_ml_inference_errors_open_circuit_at_threshold(monkeypatch):
    """Enough ML inference failures must open the circuit breaker."""
    monkeypatch.setattr(
        settings.classification,
        "video_classification_failure_threshold",
        3,
    )
    service = AutoVideoClassifierService()

    for i in range(3):
        service._record_failure(f"evt-ml-open-{i}", "video_timeout")

    status = service.get_status()
    assert status["circuit_open"] is True


@pytest.mark.asyncio
async def test_maintenance_ml_inference_errors_open_only_maintenance_circuit(monkeypatch):
    monkeypatch.setattr(
        settings.classification,
        "video_classification_failure_threshold",
        2,
    )
    service = AutoVideoClassifierService()

    service._record_failure("evt-maint-1", "video_timeout", source="maintenance")
    service._record_failure("evt-maint-2", "video_timeout", source="maintenance")

    status = service.get_status()
    assert status["circuit_open"] is False
    assert status["failure_count"] == 0
    assert status["maintenance_circuit_open"] is True
    assert status["maintenance_failure_count"] == 2


@pytest.mark.asyncio
async def test_mixed_errors_only_ml_failures_count_toward_circuit(monkeypatch):
    """Interleaved Frigate and ML errors: only ML errors push the counter forward."""
    monkeypatch.setattr(
        settings.classification,
        "video_classification_failure_threshold",
        3,
    )
    service = AutoVideoClassifierService()

    # Two ML failures and many Frigate failures — circuit must stay closed.
    service._record_failure("evt-m1", "video_timeout")
    service._record_failure("evt-f1", "event_not_found")
    service._record_failure("evt-f2", "clip_timeout")
    service._record_failure("evt-f3", "event_http_503")
    service._record_failure("evt-m2", "video_exception")

    status = service.get_status()
    assert status["failure_count"] == 2
    assert status["circuit_open"] is False


# ---------------------------------------------------------------------------
# reset_circuit: lightweight circuit reset without queue drain
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reset_circuit_clears_circuit_state(monkeypatch):
    """reset_circuit() must clear failure state and reclose the circuit."""
    monkeypatch.setattr(
        settings.classification,
        "video_classification_failure_threshold",
        2,
    )
    service = AutoVideoClassifierService()

    service._record_failure("evt-rc-1", "video_timeout")
    service._record_failure("evt-rc-2", "video_exception")
    assert service.get_status()["circuit_open"] is True

    service.reset_circuit()

    status = service.get_status()
    assert status["circuit_open"] is False
    assert status["failure_count"] == 0


@pytest.mark.asyncio
async def test_reset_circuit_preserves_pending_queue(monkeypatch):
    """reset_circuit() must leave pending queue entries intact."""
    monkeypatch.setattr(
        settings.classification,
        "video_classification_failure_threshold",
        2,
    )
    service = AutoVideoClassifierService()

    await service.queue_classification("evt-q1", "cam1")
    await service.queue_classification("evt-q2", "cam1")

    service._record_failure("evt-rc-1", "video_timeout")
    service._record_failure("evt-rc-2", "video_timeout")
    assert service.get_status()["circuit_open"] is True

    service.reset_circuit()

    # Queue must still have both items.
    assert service.get_status()["pending"] == 2
    assert service.get_status()["circuit_open"] is False


# ---------------------------------------------------------------------------
# get_circuit_status: open_until must be UTC
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_circuit_status_open_until_is_utc(monkeypatch):
    """open_until in get_circuit_status() must carry a UTC offset."""
    monkeypatch.setattr(
        settings.classification,
        "video_classification_failure_threshold",
        1,
    )
    service = AutoVideoClassifierService()
    service._record_failure("evt-utc-1", "video_timeout")

    status = service.get_circuit_status()
    assert status["open"] is True
    open_until = status["open_until"]
    assert open_until is not None
    # A UTC-aware isoformat string ends with "+00:00".
    assert open_until.endswith("+00:00"), f"Expected UTC offset in open_until, got: {open_until!r}"


# ---------------------------------------------------------------------------
# Circuit breaker auto-close after cooldown
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_circuit_auto_closes_after_cooldown_expires(monkeypatch):
    """The circuit must auto-close and clear failure history once the cooldown elapses."""
    monkeypatch.setattr(
        settings.classification,
        "video_classification_failure_threshold",
        2,
    )
    monkeypatch.setattr(
        settings.classification,
        "video_classification_failure_cooldown_minutes",
        5,
    )
    service = AutoVideoClassifierService()

    # Open the circuit.
    service._record_failure("evt-ac-1", "video_timeout")
    service._record_failure("evt-ac-2", "video_exception")
    assert service._is_circuit_open() is True
    assert service.get_status()["failure_count"] == 2

    # Advance time past the cooldown window (5 min = 300 s).
    service._circuit_open_until = time.time() - 1

    assert service._is_circuit_open() is False
    # Failure history must be cleared after the cooldown auto-close.
    assert service.get_status()["failure_count"] == 0
    assert len(service._failure_events) == 0
    assert len(service._failure_event_ids) == 0


@pytest.mark.asyncio
async def test_get_status_reports_timeout_counters_per_source():
    service = AutoVideoClassifierService()

    service._record_timeout(
        "evt-live-timeout",
        source="live",
        context={"camera": "cam-live", "timeout_seconds": 180, "clip_bytes": 1234},
    )
    service._record_timeout(
        "evt-maint-timeout",
        source="maintenance",
        context={"camera": "cam-maint", "timeout_seconds": 180, "clip_bytes": 5678},
    )

    status = service.get_status()

    assert status["live_timeout_count"] == 1
    assert status["maintenance_timeout_count"] == 1
    assert status["last_live_timeout"]["event_id"] == "evt-live-timeout"
    assert status["last_live_timeout"]["camera"] == "cam-live"
    assert status["last_maintenance_timeout"]["event_id"] == "evt-maint-timeout"
    assert status["last_maintenance_timeout"]["clip_bytes"] == 5678


@pytest.mark.asyncio
async def test_process_event_uses_cached_clip_when_precheck_returns_event_not_found(monkeypatch):
    """When Frigate precheck returns event_not_found but a clip is locally cached,
    _process_event must call _load_preferred_clip instead of aborting at the precheck."""
    import asyncio as _asyncio

    service = AutoVideoClassifierService()

    monkeypatch.setattr(
        auto_video_classifier_module.frigate_client,
        "get_event_with_error",
        AsyncMock(return_value=(None, "event_not_found")),
    )
    monkeypatch.setattr(auto_video_classifier_module.broadcaster, "broadcast", AsyncMock())
    monkeypatch.setattr(service, "_update_status", AsyncMock())
    monkeypatch.setattr(service, "_auto_delete_if_missing", AsyncMock())
    monkeypatch.setattr(service, "_record_diagnostic", lambda *args, **kwargs: None)
    monkeypatch.setattr(_asyncio, "sleep", AsyncMock())

    monkeypatch.setattr(
        auto_video_classifier_module.media_cache,
        "has_clip",
        lambda event_id: True,
    )
    hints = {"start_time": 100.0, "data": {"box": [0.25, 0.35, 0.04, 0.14], "region": [0.17, 0.31, 0.17, 0.30]}}
    monkeypatch.setattr(
        auto_video_classifier_module.media_cache,
        "get_snapshot_metadata",
        AsyncMock(return_value={"event_hints": hints}),
    )
    # _load_preferred_clip returns no clip — this causes a graceful early exit after
    # the precheck bypass without needing to mock the entire classification pipeline.
    load_clip_mock = AsyncMock(return_value=(None, "clip_not_retained", "event", None))
    monkeypatch.setattr(service, "_load_preferred_clip", load_clip_mock)
    monkeypatch.setattr(service, "_record_failure", lambda *args, **kwargs: None)

    snapshot = AsyncMock(return_value=None)
    monkeypatch.setattr(service, "_classify_from_snapshot", snapshot)
    await service._process_event("evt-cached-clip", "cam1", skip_delay=True, fallback_to_snapshot=True)

    # Key assertion: precheck bypass occurred — _load_preferred_clip was called.
    load_clip_mock.assert_awaited_once()

    assert snapshot.await_args.kwargs["event_data"] == hints


@pytest.mark.asyncio
async def test_process_event_uses_cached_recording_clip_when_precheck_returns_event_not_found(monkeypatch):
    """When Frigate precheck returns event_not_found and only a cached *recording*
    clip (full-visit) is present (no event clip), _process_event must still bypass
    the precheck abort and hand off to _load_preferred_clip, which prefers the
    recording clip."""
    import asyncio as _asyncio

    service = AutoVideoClassifierService()

    monkeypatch.setattr(
        auto_video_classifier_module.frigate_client,
        "get_event_with_error",
        AsyncMock(return_value=(None, "event_not_found")),
    )
    monkeypatch.setattr(auto_video_classifier_module.broadcaster, "broadcast", AsyncMock())
    monkeypatch.setattr(service, "_update_status", AsyncMock())
    monkeypatch.setattr(service, "_auto_delete_if_missing", AsyncMock())
    monkeypatch.setattr(service, "_record_diagnostic", lambda *args, **kwargs: None)
    monkeypatch.setattr(_asyncio, "sleep", AsyncMock())

    monkeypatch.setattr(
        auto_video_classifier_module.media_cache,
        "has_clip",
        lambda event_id: False,
    )
    monkeypatch.setattr(
        auto_video_classifier_module.media_cache,
        "has_recording_clip",
        lambda event_id: True,
    )
    load_clip_mock = AsyncMock(return_value=(None, "clip_not_retained", "recording", 100.0))
    monkeypatch.setattr(service, "_load_preferred_clip", load_clip_mock)
    monkeypatch.setattr(service, "_record_failure", lambda *args, **kwargs: None)

    await service._process_event("evt-cached-recording-only", "cam1", skip_delay=True)

    load_clip_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_process_event_schedules_precheck_retry_when_recording_clips_enabled_and_no_cached_clip(monkeypatch):
    """When the precheck aborts with event_not_found and no cached clip is available
    yet, but the user has full-visit recording clips enabled, _process_event must
    schedule a single delayed retry instead of permanently marking the detection
    failed. The recording-clip auto-fetch is asynchronous and often arrives a few
    seconds after auto-classify first runs."""
    import asyncio as _asyncio

    service = AutoVideoClassifierService()
    service._running = True

    monkeypatch.setattr(
        auto_video_classifier_module.frigate_client,
        "get_event_with_error",
        AsyncMock(return_value=(None, "event_not_found")),
    )
    monkeypatch.setattr(auto_video_classifier_module.broadcaster, "broadcast", AsyncMock())
    monkeypatch.setattr(service, "_update_status", AsyncMock())
    monkeypatch.setattr(service, "_auto_delete_if_missing", AsyncMock())
    monkeypatch.setattr(service, "_record_diagnostic", lambda *args, **kwargs: None)
    monkeypatch.setattr(_asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(
        auto_video_classifier_module.media_cache,
        "has_clip",
        lambda event_id: False,
    )
    monkeypatch.setattr(
        auto_video_classifier_module.media_cache,
        "has_recording_clip",
        lambda event_id: False,
    )
    monkeypatch.setattr(auto_video_classifier_module.settings.frigate, "recording_clip_enabled", True)

    schedule_calls: list[dict] = []

    def _capture_schedule(**kwargs):
        schedule_calls.append(kwargs)

    monkeypatch.setattr(service, "_schedule_precheck_retry", _capture_schedule)

    await service._process_event("evt-retry-pending", "cam1", skip_delay=True)

    # Retry was scheduled — exactly once — with a fresh attempt counter.
    assert len(schedule_calls) == 1, schedule_calls
    assert schedule_calls[0]["frigate_event"] == "evt-retry-pending"
    assert schedule_calls[0]["next_attempt"] == 1
    # Must NOT have marked the detection failed, recorded a circuit failure,
    # auto-deleted, or broadcast a completion that would dismiss the UI overlay.
    for call in service._update_status.await_args_list:
        assert call.args[1] != "failed", "retry path should not mark detection failed"
    service._auto_delete_if_missing.assert_not_called()
    completion_broadcasts = [
        c
        for c in auto_video_classifier_module.broadcaster.broadcast.await_args_list
        if c.args and c.args[0].get("type") == "reclassification_completed"
    ]
    assert completion_broadcasts == [], "retry path must not broadcast reclassification_completed"


@pytest.mark.asyncio
async def test_process_event_aborts_after_max_precheck_retries(monkeypatch):
    """A second precheck-retry attempt must abort permanently — we never want to
    pile up retries indefinitely while Frigate is genuinely missing the event."""
    import asyncio as _asyncio

    service = AutoVideoClassifierService()
    service._running = True

    monkeypatch.setattr(
        auto_video_classifier_module.frigate_client,
        "get_event_with_error",
        AsyncMock(return_value=(None, "event_not_found")),
    )
    monkeypatch.setattr(auto_video_classifier_module.broadcaster, "broadcast", AsyncMock())
    monkeypatch.setattr(service, "_update_status", AsyncMock())
    monkeypatch.setattr(service, "_auto_delete_if_missing", AsyncMock())
    monkeypatch.setattr(service, "_record_diagnostic", lambda *args, **kwargs: None)
    monkeypatch.setattr(_asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(auto_video_classifier_module.media_cache, "has_clip", lambda event_id: False)
    monkeypatch.setattr(auto_video_classifier_module.media_cache, "has_recording_clip", lambda event_id: False)
    monkeypatch.setattr(auto_video_classifier_module.settings.frigate, "recording_clip_enabled", True)

    schedule_calls: list[dict] = []
    monkeypatch.setattr(service, "_schedule_precheck_retry", lambda **kw: schedule_calls.append(kw))

    await service._process_event("evt-second-attempt", "cam1", skip_delay=True, precheck_retry_attempt=1)

    # No further retry scheduled; abort path took over.
    assert schedule_calls == []
    service._update_status.assert_any_await("evt-second-attempt", "failed", error="event_not_found", broadcast=True)


@pytest.mark.asyncio
async def test_manual_reclassification_falls_back_after_event_precheck_is_exhausted(monkeypatch):
    service = AutoVideoClassifierService()
    service._running = True

    monkeypatch.setattr(
        auto_video_classifier_module.frigate_client,
        "get_event_with_error",
        AsyncMock(return_value=(None, "event_not_found")),
    )
    monkeypatch.setattr(auto_video_classifier_module.broadcaster, "broadcast", AsyncMock())
    monkeypatch.setattr(service, "_update_status", AsyncMock())
    monkeypatch.setattr(service, "_auto_delete_if_missing", AsyncMock())
    monkeypatch.setattr(service, "_record_diagnostic", lambda *args, **kwargs: None)
    monkeypatch.setattr(service, "_classify_from_snapshot", AsyncMock(return_value=None))
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(auto_video_classifier_module.media_cache, "has_clip", lambda event_id: False)
    monkeypatch.setattr(auto_video_classifier_module.media_cache, "has_recording_clip", lambda event_id: False)
    monkeypatch.setattr(auto_video_classifier_module.settings.frigate, "recording_clip_enabled", False)

    await service._process_event(
        "evt-manual-no-frigate-event",
        "cam1",
        skip_delay=True,
        source="manual",
        precheck_retry_attempt=1,
    )

    service._classify_from_snapshot.assert_awaited_once_with(
        "evt-manual-no-frigate-event",
        "cam1",
        event_data=None,
        manual_tagged=True,
    )
    service._auto_delete_if_missing.assert_not_awaited()
    assert not any(call.args[1] == "failed" for call in service._update_status.await_args_list if len(call.args) > 1)


@pytest.mark.asyncio
async def test_process_event_retries_event_not_found_without_full_clips(monkeypatch):
    """Frigate answers 404 while it has not yet written a running event (#1243). The
    delayed retry must not depend on full clips being enabled: the event's own clip
    usually exists a minute later, and without the retry the visit never gets one."""
    service = AutoVideoClassifierService()
    service._running = True

    monkeypatch.setattr(
        auto_video_classifier_module.frigate_client,
        "get_event_with_error",
        AsyncMock(return_value=(None, "event_not_found")),
    )
    monkeypatch.setattr(auto_video_classifier_module.broadcaster, "broadcast", AsyncMock())
    monkeypatch.setattr(service, "_update_status", AsyncMock())
    monkeypatch.setattr(service, "_auto_delete_if_missing", AsyncMock())
    monkeypatch.setattr(service, "_record_diagnostic", lambda *args, **kwargs: None)
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(auto_video_classifier_module.media_cache, "has_clip", lambda event_id: False)
    monkeypatch.setattr(auto_video_classifier_module.media_cache, "has_recording_clip", lambda event_id: False)
    monkeypatch.setattr(auto_video_classifier_module.settings.frigate, "recording_clip_enabled", False)

    schedule_calls: list[dict] = []
    monkeypatch.setattr(service, "_schedule_precheck_retry", lambda **kw: schedule_calls.append(kw))

    await service._process_event("evt-no-full-clips", "cam1", skip_delay=True)

    assert [call["next_attempt"] for call in schedule_calls] == [1]
    assert not any(call.args[1] == "failed" for call in service._update_status.await_args_list if len(call.args) > 1)
    service._auto_delete_if_missing.assert_not_awaited()


@pytest.mark.asyncio
async def test_maintenance_precheck_does_not_wait_on_an_old_visit_without_full_clips(monkeypatch):
    """A maintenance run reaches visits Frigate may have dropped long ago. Without a full clip
    that could still arrive, a delayed retry only postpones the same answer."""
    service = AutoVideoClassifierService()
    service._running = True

    monkeypatch.setattr(
        auto_video_classifier_module.frigate_client,
        "get_event_with_error",
        AsyncMock(return_value=(None, "event_not_found")),
    )
    monkeypatch.setattr(auto_video_classifier_module.broadcaster, "broadcast", AsyncMock())
    monkeypatch.setattr(service, "_update_status", AsyncMock())
    monkeypatch.setattr(service, "_auto_delete_if_missing", AsyncMock())
    monkeypatch.setattr(service, "_record_diagnostic", lambda *args, **kwargs: None)
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(auto_video_classifier_module.media_cache, "has_clip", lambda event_id: False)
    monkeypatch.setattr(auto_video_classifier_module.media_cache, "has_recording_clip", lambda event_id: False)
    monkeypatch.setattr(auto_video_classifier_module.settings.frigate, "recording_clip_enabled", False)

    schedule_calls: list[dict] = []
    monkeypatch.setattr(service, "_schedule_precheck_retry", lambda **kw: schedule_calls.append(kw))

    await service._process_event("evt-old-visit", "cam1", skip_delay=True, source="maintenance")

    assert schedule_calls == []
    service._update_status.assert_any_await("evt-old-visit", "failed", error="event_not_found", broadcast=True)


@pytest.mark.asyncio
async def test_live_precheck_waits_for_the_finalization_delay_before_asking_frigate(monkeypatch):
    """A live job is queued while the visit is still running. Asking Frigate at once
    finds no event yet (#1243), so the configured delay comes before the precheck."""
    service = AutoVideoClassifierService()
    service._active_metadata["evt-fresh"] = {"queued_at": time.monotonic()}
    order: list[tuple] = []

    async def _sleep(seconds):
        order.append(("sleep", seconds))

    async def _get_event(event_id, timeout=8.0):
        order.append(("get_event",))
        return {"id": event_id, "has_clip": True}, None

    monkeypatch.setattr(auto_video_classifier_module.frigate_client, "get_event_with_error", _get_event)
    monkeypatch.setattr(auto_video_classifier_module.broadcaster, "broadcast", AsyncMock())
    monkeypatch.setattr(service, "_update_status", AsyncMock())
    monkeypatch.setattr(service, "_record_diagnostic", lambda *args, **kwargs: None)
    monkeypatch.setattr(asyncio, "sleep", _sleep)
    monkeypatch.setattr(auto_video_classifier_module.settings.classification, "video_classification_delay", 30)

    async def _stop_after_precheck(*args, **kwargs):
        raise RuntimeError("stop after precheck")

    monkeypatch.setattr(auto_video_classifier_module, "acquire_video_clip", _stop_after_precheck)

    with contextlib.suppress(RuntimeError):
        await service._process_event("evt-fresh", "cam1", skip_delay=False)

    first_query = order.index(("get_event",))
    waited_before_query = sum(entry[1] for entry in order[:first_query] if entry[0] == "sleep")
    assert waited_before_query == pytest.approx(30, abs=1)


@pytest.mark.asyncio
async def test_finalization_delay_is_not_spent_twice(monkeypatch, tmp_path):
    """The clip download reuses the same grace window, so waiting before the precheck
    must not add a second full delay before polling for the clip."""
    service = AutoVideoClassifierService()
    service._active_metadata["evt-once"] = {"queued_at": time.monotonic() - 30}
    sleeps: list[float] = []

    async def _sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", _sleep)
    monkeypatch.setattr(auto_video_classifier_module.settings.classification, "video_classification_delay", 30)
    monkeypatch.setattr(
        auto_video_classifier_module.frigate_client,
        "download_clip_to_file",
        AsyncMock(return_value=(False, "clip_not_retained")),
    )

    await service._wait_for_clip("evt-once", str(tmp_path / "clip.mp4"))

    assert sleeps == []


@pytest.mark.asyncio
async def test_process_event_still_fails_when_precheck_returns_event_not_found_and_no_cached_clip(monkeypatch):
    """When Frigate precheck returns event_not_found and there is no cached clip,
    _process_event must record the failure as before (no regression)."""
    service = AutoVideoClassifierService()

    monkeypatch.setattr(
        auto_video_classifier_module.frigate_client,
        "get_event_with_error",
        AsyncMock(return_value=(None, "event_not_found")),
    )
    monkeypatch.setattr(auto_video_classifier_module.broadcaster, "broadcast", AsyncMock())
    monkeypatch.setattr(service, "_update_status", AsyncMock())
    monkeypatch.setattr(service, "_auto_delete_if_missing", AsyncMock())
    monkeypatch.setattr(service, "_record_diagnostic", lambda *args, **kwargs: None)
    import asyncio as _asyncio

    monkeypatch.setattr(_asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(
        auto_video_classifier_module.media_cache,
        "has_clip",
        lambda event_id: False,
    )
    monkeypatch.setattr(
        auto_video_classifier_module.media_cache,
        "has_recording_clip",
        lambda event_id: False,
    )

    await service._process_event("evt-no-cache", "cam1", skip_delay=True)

    # No cached clip → abort path taken: _update_status called with "failed"
    assert service.get_status()["failure_count"] == 0  # event_not_found excluded from circuit
    service._update_status.assert_any_await("evt-no-cache", "failed", error="event_not_found", broadcast=True)


@pytest.mark.asyncio
async def test_load_preferred_clip_uses_cached_event_clip_before_polling_frigate(monkeypatch, tmp_path):
    """_load_preferred_clip must serve the cached event clip (media_cache) instead of
    calling _wait_for_clip when a valid event clip is locally cached.

    This prevents the scenario where the precheck bypass fires (has_clip=True) but
    _wait_for_clip still goes to Frigate, fails, and triggers _auto_delete_if_missing
    — which would delete the cached media we just confirmed was present."""
    service = AutoVideoClassifierService()

    valid_clip = b"\x00\x00\x00\x18ftypisomcachedclip"
    cached = tmp_path / "cached.mp4"
    cached.write_bytes(valid_clip)
    dest = tmp_path / "dest.mp4"

    monkeypatch.setattr(
        auto_video_classifier_module.media_cache,
        "get_clip_path",
        lambda event_id: str(cached),
    )
    monkeypatch.setattr(
        auto_video_classifier_module.media_cache,
        "get_recording_clip_path",
        lambda event_id: None,
    )
    monkeypatch.setattr(service, "_clip_file_valid", AsyncMock(return_value=True))

    wait_for_clip_mock = AsyncMock(return_value=(False, "clip_not_found"))
    monkeypatch.setattr(service, "_wait_for_clip", wait_for_clip_mock)

    # No recording clip cached.
    monkeypatch.setattr(
        auto_video_classifier_module,
        "_get_valid_cached_recording_clip_path",
        AsyncMock(return_value=(None, None, None, None)),
    )

    loaded, clip_error, clip_variant, clip_start_timestamp = await service._load_preferred_clip(
        "evt-cached-event-clip", str(dest), skip_delay=True
    )

    assert loaded is True
    assert clip_error is None
    assert clip_variant == "event"
    assert clip_start_timestamp is None
    # The cached clip was copied disk-to-disk into the destination.
    assert dest.read_bytes() == valid_clip
    wait_for_clip_mock.assert_not_awaited()  # must NOT have gone to Frigate


@pytest.mark.asyncio
async def test_load_preferred_clip_classifies_retained_partial_recording(monkeypatch, tmp_path):
    service = AutoVideoClassifierService()
    valid_clip = b"\x00\x00\x00\x18ftypisompartialrecording"
    partial = tmp_path / "partial.mp4"
    partial.write_bytes(valid_clip)
    dest = tmp_path / "dest.mp4"

    monkeypatch.setattr(
        auto_video_classifier_module,
        "_get_valid_cached_recording_clip_path",
        AsyncMock(return_value=(None, "cam1", 100, 130)),
    )
    monkeypatch.setattr(
        auto_video_classifier_module.media_cache,
        "get_recording_clip_path",
        lambda event_id: str(partial),
    )
    monkeypatch.setattr(auto_video_classifier_module.media_cache, "get_clip_path", lambda event_id: None)
    monkeypatch.setattr(service, "_clip_file_valid", AsyncMock(return_value=True))
    wait_for_clip_mock = AsyncMock(return_value=(False, "clip_not_found"))
    monkeypatch.setattr(service, "_wait_for_clip", wait_for_clip_mock)

    loaded, clip_error, clip_variant, clip_start_timestamp = await service._load_preferred_clip(
        "evt-partial-recording",
        str(dest),
        skip_delay=True,
    )

    assert loaded is True
    assert clip_error is None
    assert clip_variant == "recording"
    assert clip_start_timestamp == 100.0
    assert dest.read_bytes() == valid_clip
    wait_for_clip_mock.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("healthy_tail", [False, True])
async def test_35_missing_snapshots_settle_without_inference_circuit(monkeypatch, healthy_tail):
    service = auto_video_classifier_module.AutoVideoClassifierService()
    states = {f"missing-{i}": "pending" for i in range(35)}
    expected = {event: "failed" for event in states}
    if healthy_tail:
        states["healthy-after-missing"] = "pending"
        expected["healthy-after-missing"] = "completed"
    attempts = collections.defaultdict(list)
    active = 0
    peak = 0
    real_sleep = asyncio.sleep

    async def accelerated_sleep(seconds):
        await real_sleep(min(seconds, 0.005))

    async def update(event, status, **kwargs):
        states[event] = status
        return True

    class FakeDb:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *args):
            return False

    repo = MagicMock()
    repo.get_by_frigate_event = AsyncMock(
        side_effect=lambda event: types.SimpleNamespace(video_classification_status=states[event])
    )
    repo.get_video_classification_recovery_candidates = AsyncMock(
        side_effect=lambda **kwargs: [
            {"event_id": event, "camera": "cam1", "status": status, "origin": "batch"}
            for event, status in states.items()
            if status in {"pending", "processing"}
        ]
    )
    monkeypatch.setattr(auto_video_classifier_module, "get_db", FakeDb)
    monkeypatch.setattr(auto_video_classifier_module, "DetectionRepository", lambda db: repo)
    monkeypatch.setattr(auto_video_classifier_module, "resolve_video_concurrency", lambda **kwargs: 2)
    monkeypatch.setattr(asyncio, "sleep", accelerated_sleep)
    monkeypatch.setattr(
        auto_video_classifier_module.frigate_client,
        "get_event_with_error",
        AsyncMock(return_value=(None, "event_not_found")),
    )
    monkeypatch.setattr(auto_video_classifier_module.broadcaster, "broadcast", AsyncMock())
    monkeypatch.setattr(auto_video_classifier_module.media_cache, "has_clip", lambda event: False)
    monkeypatch.setattr(auto_video_classifier_module.media_cache, "has_recording_clip", lambda event: False)
    monkeypatch.setattr(auto_video_classifier_module.settings.frigate, "recording_clip_enabled", True)
    monkeypatch.setattr(
        auto_video_classifier_module.maintenance_coordinator, "try_acquire", AsyncMock(return_value=True)
    )
    monkeypatch.setattr(auto_video_classifier_module.maintenance_coordinator, "release", AsyncMock())
    monkeypatch.setattr(service, "_update_status", update)
    monkeypatch.setattr(service, "_auto_delete_if_missing", AsyncMock())
    monkeypatch.setattr(service, "_record_diagnostic", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        auto_video_classifier_module,
        "load_snapshot_classification_input",
        AsyncMock(
            side_effect=lambda event, **kwargs: (
                (Path(__file__).parent / "fixtures/crop_detector_images/feeder_real/feeder_robin_01.jpg").read_bytes()
                if event == "healthy-after-missing"
                else None,
                auto_video_classifier_module.ClassificationInputProvenance("frigate_snapshot", False),
            )
        ),
    )
    monkeypatch.setattr(
        auto_video_classifier_module, "reconcile_snapshot_identity", AsyncMock(return_value="existing_photo_preserved")
    )
    monkeypatch.setattr(service, "_broadcast_reclassification_completed", AsyncMock())
    monkeypatch.setattr(
        auto_video_classifier_module.settings.classification, "video_classification_failure_threshold", 5
    )
    monkeypatch.setattr(
        auto_video_classifier_module.settings.classification, "video_classification_failure_cooldown_minutes", 15
    )
    service._classifier = MagicMock()
    service._classifier.get_admission_status.return_value = {}
    service._classifier.classify_async_background = AsyncMock(
        return_value=[{"label": "Robin", "score": 0.99, "index": 1}]
    )

    async def save_result(event, result, **kwargs):
        states[event] = "completed"
        return True

    monkeypatch.setattr(service, "_save_results", AsyncMock(side_effect=save_result))
    monkeypatch.setattr(auto_video_classifier_module, "_active_model_id_or_none", lambda: "test-model")
    original_process = service._process_event

    async def observed(event, camera, **kwargs):
        nonlocal active, peak
        attempts[event].append(kwargs.get("precheck_retry_attempt", 0))
        active += 1
        peak = max(peak, active)
        try:
            await original_process(event, camera, **kwargs)
        finally:
            active -= 1

    monkeypatch.setattr(service, "_process_event", observed)
    service._running = True
    assert await service._restore_unfinished_jobs() == len(states)
    processor = asyncio.create_task(service._process_queue_loop())
    try:
        deadline = asyncio.get_running_loop().time() + 5
        while asyncio.get_running_loop().time() < deadline:
            # Recovery must not reclaim sleeping retries while the missing-media backlog drains.
            await service._restore_unfinished_jobs()
            await real_sleep(0.001)
            if states == expected and not service.get_jobs_snapshot():
                break
        assert states == expected, (
            collections.Counter(states.values()),
            service.get_circuit_status("maintenance"),
        )
        assert dict(attempts) == {event: [0, 1] for event in states}, dict(attempts)
        assert peak <= 2, peak
        assert service.get_circuit_status("maintenance")["failure_count"] == 0
        assert not service.get_circuit_status("maintenance")["open"]
        assert service._pending_queue.empty()
        assert service.get_jobs_snapshot() == []
        assert not service._precheck_retry_tasks
        assert service._classifier.classify_async_background.await_count == int(healthy_tail)
        assert service._save_results.await_count == int(healthy_tail)
        assert auto_video_classifier_module.reconcile_snapshot_identity.await_count == len(states)
        service._auto_delete_if_missing.assert_not_awaited()
    finally:
        service._processor_task = processor
        await service.stop()


@pytest.mark.asyncio
async def test_a_restored_job_waits_for_frigate_and_reads_the_event_once_it_answers(monkeypatch):
    """A job restored at startup runs while Frigate may still be starting. Its event read
    must come after Frigate answers, and a read deferred as not ready is asked again."""
    service = AutoVideoClassifierService()
    order: list[str] = []

    class Readiness:
        async def wait_until_ready(self, timeout_seconds: float | None = None) -> bool:
            order.append("wait")
            return True

    answers = iter(
        [
            (None, auto_video_classifier_module.FRIGATE_NOT_READY),
            ({"id": "evt-restored", "has_clip": True}, None),
        ]
    )

    async def read_event(_event_id, timeout=10.0):
        order.append("read")
        return next(answers)

    monkeypatch.setattr(auto_video_classifier_module.frigate_client, "readiness", Readiness())
    monkeypatch.setattr(auto_video_classifier_module.frigate_client, "get_event_with_error", read_event)
    monkeypatch.setattr(auto_video_classifier_module.broadcaster, "broadcast", AsyncMock())
    monkeypatch.setattr(service, "_update_status", AsyncMock())
    monkeypatch.setattr(service, "_auto_delete_if_missing", AsyncMock())
    monkeypatch.setattr(service, "_record_diagnostic", lambda *args, **kwargs: None)
    monkeypatch.setattr(service, "_record_failure", lambda *args, **kwargs: None)
    load_clip = AsyncMock(return_value=(None, "clip_not_retained", "event", None))
    monkeypatch.setattr(service, "_load_preferred_clip", load_clip)
    monkeypatch.setattr(service, "_classify_from_snapshot", AsyncMock(return_value=None))

    await service._process_event("evt-restored", "cam1", skip_delay=True, fallback_to_snapshot=True)

    assert order == ["wait", "read", "wait", "read"]
    load_clip.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_job_waiting_for_frigate_says_so_until_frigate_answers(monkeypatch):
    """The jobs banner names what restored work waits on, so the wait must be in the job's phase,
    and it must not linger once Frigate answers."""
    service = AutoVideoClassifierService()
    service._active_metadata["evt-waiting"] = {"phase": "preparing", "source": "maintenance"}
    phases_seen: list[str] = []

    class Readiness:
        async def wait_until_ready(self, timeout_seconds: float | None = None) -> bool:
            if timeout_seconds == 0:
                return False
            phases_seen.append(service._active_metadata["evt-waiting"]["phase"])
            return True

    async def read_event(_event_id, timeout=10.0):
        phases_seen.append(service._active_metadata["evt-waiting"]["phase"])
        return ({"id": "evt-waiting", "has_clip": True}, None)

    monkeypatch.setattr(auto_video_classifier_module.frigate_client, "readiness", Readiness())
    monkeypatch.setattr(auto_video_classifier_module.frigate_client, "get_event_with_error", read_event)
    monkeypatch.setattr(auto_video_classifier_module.broadcaster, "broadcast", AsyncMock())
    monkeypatch.setattr(service, "_update_status", AsyncMock())
    monkeypatch.setattr(service, "_auto_delete_if_missing", AsyncMock())
    monkeypatch.setattr(service, "_record_diagnostic", lambda *args, **kwargs: None)
    monkeypatch.setattr(service, "_record_failure", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        service, "_load_preferred_clip", AsyncMock(return_value=(None, "clip_not_retained", "event", None))
    )
    monkeypatch.setattr(service, "_classify_from_snapshot", AsyncMock(return_value=None))

    await service._process_event("evt-waiting", "cam1", skip_delay=True, fallback_to_snapshot=True)

    assert phases_seen == ["waiting_for_frigate", "preparing"]
