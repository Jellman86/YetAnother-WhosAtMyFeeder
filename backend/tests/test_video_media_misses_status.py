"""Automatic video analysis reports how often Frigate had no event or clip (#1191).

Health reads `video_classifier.media_misses_common` to keep a rare miss as a notice and to open
an issue when misses are common. Every automatic run that finishes is measured once, whatever its
result, so Health recovers as soon as Frigate keeps clips again. Runs the owner starts, runs still
waiting to be retried and cancelled runs are not measured.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services import auto_video_classifier_service as module
from app.services.error_diagnostics import error_diagnostics_history

AutoVideoClassifierService = module.AutoVideoClassifierService


def _media(service) -> tuple[int, int, bool]:
    status = service.get_status()
    return status["media_miss_count"], status["media_attempts"], status["media_misses_common"]


@pytest.fixture(autouse=True)
def automatic_video_on(monkeypatch):
    monkeypatch.setattr(module.settings.classification, "auto_video_classification", True)
    monkeypatch.setattr(module.settings.frigate, "recording_clip_enabled", False)


@pytest.fixture
def service(monkeypatch):
    service = AutoVideoClassifierService()
    service._classifier = MagicMock()
    service._running = True
    monkeypatch.setattr(module.broadcaster, "broadcast", AsyncMock())
    monkeypatch.setattr(service, "_update_status", AsyncMock(return_value=True))
    monkeypatch.setattr(service, "_auto_delete_if_missing", AsyncMock())
    monkeypatch.setattr(module.media_cache, "has_clip", lambda event_id: False)
    monkeypatch.setattr(module.media_cache, "has_recording_clip", lambda event_id: False)
    return service


def _frigate_has_no_event(monkeypatch):
    # The precheck asks Frigate again a few seconds apart before it gives up.
    monkeypatch.setattr(module.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(
        module.frigate_client, "get_event_with_error", AsyncMock(return_value=(None, "event_not_found"))
    )


def _frigate_has_the_event(monkeypatch):
    monkeypatch.setattr(
        module.frigate_client, "get_event_with_error", AsyncMock(return_value=({"has_clip": True}, None))
    )


def _clip_found(monkeypatch, service):
    monkeypatch.setattr(service, "_wait_for_clip", AsyncMock(return_value=(True, None)))
    monkeypatch.setattr(module, "reconcile_snapshot_identity", AsyncMock(return_value="owner_identification_preserved"))


def test_a_new_service_reports_no_media_misses():
    assert _media(AutoVideoClassifierService()) == (0, 0, False)


@pytest.mark.asyncio
async def test_a_visit_frigate_never_kept_is_measured_as_a_media_miss(service, monkeypatch):
    _frigate_has_no_event(monkeypatch)
    monkeypatch.setattr(service, "_schedule_precheck_retry", lambda **kwargs: None)

    await service._process_event("evt-brief-visit", "cam1", skip_delay=True, source="live")
    # The first run hands the visit to its delayed retry (#1243); only the retry's answer counts.
    assert _media(service) == (0, 0, False)

    await service._process_event("evt-brief-visit", "cam1", skip_delay=True, source="live", precheck_retry_attempt=1)

    assert _media(service) == (1, 1, False)


@pytest.mark.asyncio
async def test_runs_that_found_a_clip_but_named_nothing_age_old_misses_out(service, monkeypatch):
    _frigate_has_the_event(monkeypatch)
    _clip_found(monkeypatch, service)
    service._classifier.classify_video_async = AsyncMock(return_value=[])
    for _ in range(15):
        service._media_misses.record(missed=True, source="live")

    for index in range(38):
        await service._process_event(f"evt-abstained-{index}", "cam1", skip_delay=True, source="live")

    assert service._classifier.classify_video_async.await_count == 38
    assert _media(service) == (12, 50, False)


@pytest.mark.asyncio
async def test_a_background_run_that_fell_back_to_its_snapshot_still_counts_and_records_the_miss(service, monkeypatch):
    error_diagnostics_history.clear()
    _frigate_has_the_event(monkeypatch)
    monkeypatch.setattr(
        service, "_load_preferred_clip", AsyncMock(return_value=(False, "clip_not_retained", "event", None))
    )
    monkeypatch.setattr(service, "_broadcast_snapshot_fallback", AsyncMock())
    fallback = AsyncMock(return_value=None)
    monkeypatch.setattr(service, "_classify_from_snapshot", fallback)

    await service._process_event(
        "evt-maintenance", "cam1", skip_delay=True, fallback_to_snapshot=True, source="maintenance"
    )

    fallback.assert_awaited_once()
    assert _media(service) == (1, 1, False)
    recorded = [
        event
        for event in error_diagnostics_history.snapshot(limit=50)["events"]
        if event["component"] == "auto_video_classifier" and event["reason_code"] == "clip_not_retained"
    ]
    assert [event["severity"] for event in recorded] == ["warning"]


@pytest.mark.asyncio
@pytest.mark.parametrize("snapshot_error", [None, "snapshot_fetch_failed"])
async def test_a_background_run_whose_event_was_gone_but_fell_back_to_its_snapshot_counts_as_a_miss(
    service, monkeypatch, snapshot_error
):
    error_diagnostics_history.clear()
    _frigate_has_no_event(monkeypatch)
    monkeypatch.setattr(service, "_broadcast_snapshot_fallback", AsyncMock())
    monkeypatch.setattr(service, "_classify_from_snapshot", AsyncMock(return_value=snapshot_error))

    await service._process_event(
        "evt-maintenance-gone", "cam1", skip_delay=True, fallback_to_snapshot=True, source="maintenance"
    )

    assert _media(service) == (1, 1, False)
    recorded = [
        event
        for event in error_diagnostics_history.snapshot(limit=50)["events"]
        if event["component"] == "auto_video_classifier"
        and event["reason_code"] == "event_not_found"
        and event["severity"] == "warning"
    ]
    assert len(recorded) == 1
    assert "switched to snapshot fallback" in recorded[0]["message"]


@pytest.mark.asyncio
async def test_runs_the_owner_started_are_not_measured(service, monkeypatch):
    _frigate_has_no_event(monkeypatch)
    monkeypatch.setattr(service, "_classify_from_snapshot", AsyncMock(return_value=None))
    monkeypatch.setattr(service, "_broadcast_snapshot_fallback", AsyncMock())

    await service._process_event("evt-manual", "cam1", skip_delay=True, source="manual")
    service._manual_requested_ids.add("evt-joined")
    await service._process_event("evt-joined", "cam1", skip_delay=True, source="live")

    assert _media(service) == (0, 0, False)


@pytest.mark.asyncio
async def test_a_run_the_owner_joined_stays_unmeasured_after_its_worker_retry(service, monkeypatch):
    event_id = "evt-joined-retry"
    monkeypatch.setattr(module, "WORKER_FAILURE_REQUEUE_DELAY_SECONDS", 0.001)
    worker_finished = asyncio.create_task(asyncio.sleep(0))
    service._active_tasks[event_id] = worker_finished
    assert await service.queue_classification(event_id, "cam1", source="manual") == "duplicate"
    service._schedule_worker_failure_requeue(
        frigate_event=event_id,
        camera="cam1",
        reason_code="video_worker_unavailable",
        fallback_to_snapshot=False,
        source="live",
    )
    await worker_finished
    service._cleanup_task(event_id, worker_finished)
    await service._worker_failure_retry_tasks[event_id]
    assert service._pending_queue.get_nowait() == (event_id, "cam1", True, False, "live")
    _frigate_has_the_event(monkeypatch)
    monkeypatch.setattr(
        service, "_load_preferred_clip", AsyncMock(return_value=(False, "clip_not_retained", "event", None))
    )
    monkeypatch.setattr(service, "_classify_from_snapshot", AsyncMock(return_value=None))
    monkeypatch.setattr(service, "_broadcast_snapshot_fallback", AsyncMock())

    await service._process_event(event_id, "cam1", skip_delay=True, source="live")

    assert _media(service) == (0, 0, False)


@pytest.mark.asyncio
async def test_a_run_cancelled_while_its_photo_was_being_updated_is_not_measured(service, monkeypatch):
    _frigate_has_the_event(monkeypatch)
    _clip_found(monkeypatch, service)
    monkeypatch.setattr(service, "_save_results", AsyncMock(return_value=True))
    service._classifier.classify_video_async = AsyncMock(return_value=[{"label": "bird", "score": 0.9}])
    photo_started = asyncio.Event()

    async def photo(*_args, **_kwargs):
        photo_started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(module, "replace_video_snapshot", photo)
    running = asyncio.create_task(service._process_event("evt-cancelled", "cam1", skip_delay=True, source="live"))
    await asyncio.wait_for(photo_started.wait(), timeout=2)
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running

    assert _media(service) == (0, 0, False)


@pytest.mark.asyncio
async def test_a_run_that_failed_after_naming_the_bird_is_measured_once(service, monkeypatch):
    _frigate_has_the_event(monkeypatch)
    _clip_found(monkeypatch, service)
    monkeypatch.setattr(service, "_save_results", AsyncMock(return_value=True))
    service._classifier.classify_video_async = AsyncMock(return_value=[{"label": "bird", "score": 0.9}])
    monkeypatch.setattr(module, "replace_video_snapshot", AsyncMock(side_effect=RuntimeError("disk full")))

    await service._process_event("evt-late-failure", "cam1", skip_delay=True, source="live")

    assert _media(service) == (0, 1, False)


@pytest.mark.asyncio
async def test_a_run_waiting_for_its_worker_to_come_back_is_measured_only_when_it_finishes(service, monkeypatch):
    _frigate_has_the_event(monkeypatch)
    _clip_found(monkeypatch, service)
    service._classifier.classify_video_async = AsyncMock(
        side_effect=module.VideoClassificationWorkerError("video_worker_unavailable")
    )
    scheduled = MagicMock()
    monkeypatch.setattr(service, "_schedule_worker_failure_requeue", scheduled)

    await service._process_event("evt-worker-lost", "cam1", skip_delay=True, source="live")

    scheduled.assert_called_once()
    assert _media(service) == (0, 0, False)


@pytest.mark.asyncio
async def test_turning_automatic_video_analysis_off_stops_judging_live_runs(service, monkeypatch):
    for _ in range(15):
        service._media_misses.record(missed=True, source="live")
    assert _media(service) == (15, 15, True)

    monkeypatch.setattr(module.settings.classification, "auto_video_classification", False)
    await service.trigger_classification("evt-after-off", "cam1")

    assert service._pending_queue.empty()
    assert _media(service) == (0, 0, False)


@pytest.mark.asyncio
async def test_a_worker_retry_the_queue_refused_is_measured_once_when_it_ends(service, monkeypatch):
    monkeypatch.setattr(module, "WORKER_FAILURE_REQUEUE_DELAY_SECONDS", 0.001)
    monkeypatch.setattr(service, "queue_classification", AsyncMock(return_value="blocked"))
    monkeypatch.setattr(service, "_broadcast_reclassification_completed", AsyncMock())
    service._schedule_worker_failure_requeue(
        frigate_event="evt-refused",
        camera="cam1",
        reason_code="video_worker_unavailable",
        fallback_to_snapshot=False,
        source="live",
    )

    await service._worker_failure_retry_tasks["evt-refused"]

    assert _media(service) == (0, 1, False)
