import hashlib
import pytest
import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch
from types import SimpleNamespace
from app.services.event_processor import CLASSIFICATION_DECIDED_TOMBSTONE_TTL_SECONDS, EventData, EventProcessor
from app.services.classification_admission import ClassificationLeaseExpiredError
from app.services.classifier_service import LiveImageClassificationOverloadedError


@pytest.fixture(autouse=True)
def _fresh_live_event_clock():
    with patch("app.services.event_processor.time.time", return_value=1700000001.0):
        yield


@pytest.mark.asyncio
async def test_process_mqtt_message_valid_bird():
    # Mock classifier
    classifier = MagicMock()
    classifier.classify_async_live = AsyncMock(return_value=[{"label": "Cardinal", "score": 0.95, "index": 1}])

    # Mock dependencies
    with (
        patch("app.services.event_processor.frigate_client") as mock_frigate,
        patch("app.services.event_processor.DetectionService") as MockDetectionService,
        patch("app.services.event_processor.media_cache") as mock_cache,
        patch("app.services.event_processor.audio_service") as mock_audio,
        patch("app.services.event_processor.weather_service") as mock_weather,
        patch("app.services.event_processor.notification_service") as mock_notif,
        patch("app.services.event_processor.taxonomy_service") as mock_taxonomy,
        patch("app.services.event_processor.Image.open"),
    ):
        # Mock EventProcessor with dependencies already patched
        processor = EventProcessor(classifier)

        mock_frigate.get_snapshot_with_error = AsyncMock(return_value=(b"fakeimage", None))
        mock_frigate.set_sublabel = AsyncMock()

        mock_cache.cache_snapshot = AsyncMock()

        mock_taxonomy.get_names = AsyncMock(
            return_value={"scientific_name": "Cardinalis cardinalis", "common_name": "Northern Cardinal"}
        )

        mock_det_service = MockDetectionService.return_value
        mock_det_service.filter_and_label.return_value = ({"label": "Cardinal", "score": 0.95}, None)
        mock_det_service.save_detection = AsyncMock(return_value=(True, True))
        mock_det_service.get_detection_by_frigate_event = AsyncMock(
            return_value=MagicMock(notified_at=None, held_for_review=False)
        )

        mock_audio.find_match = AsyncMock(return_value=None)
        mock_weather.get_current_weather = AsyncMock(return_value={})
        mock_notif.notify_detection = AsyncMock(return_value=False)

        payload = (
            b'{"after": {"id": "123", "label": "bird", "camera": "cam1", "start_time": 1700000000, "end_time": null}}'
        )

        await processor.process_mqtt_message(payload)

        classifier.classify_async_live.assert_awaited_once()
        assert classifier.classify_async_live.await_args.kwargs["input_context"] == {
            "is_cropped": True,
            "event_id": "123",
            "source_image_sha256": hashlib.sha256(b"fakeimage").hexdigest(),
            "input_source": "frigate_snapshot_cropped",
        }
        assert classifier.classify_async_live.await_args.kwargs["queue_timeout_seconds"] == pytest.approx(6.0)
        mock_det_service.save_detection.assert_called_once()
        mock_frigate.set_sublabel.assert_called_with("123", "Cardinal", score=0.95)


@pytest.mark.asyncio
async def test_process_mqtt_message_skips_frigate_write_back_when_disabled():
    classifier = MagicMock()
    classifier.classify_async_live = AsyncMock(return_value=[{"label": "Cardinal", "score": 0.95, "index": 1}])

    with (
        patch("app.services.event_processor.frigate_client") as mock_frigate,
        patch("app.services.event_processor.DetectionService") as MockDetectionService,
        patch("app.services.event_processor.media_cache") as mock_cache,
        patch("app.services.event_processor.audio_service") as mock_audio,
        patch("app.services.event_processor.weather_service") as mock_weather,
        patch("app.services.event_processor.notification_service") as mock_notif,
        patch("app.services.event_processor.taxonomy_service") as mock_taxonomy,
        patch("app.services.event_processor.Image.open"),
        patch("app.services.event_processor.settings.classification.write_frigate_sublabel", False, create=True),
    ):
        processor = EventProcessor(classifier)

        mock_frigate.get_snapshot_with_error = AsyncMock(return_value=(b"fakeimage", None))
        mock_frigate.set_sublabel = AsyncMock()
        mock_cache.cache_snapshot = AsyncMock()
        mock_taxonomy.get_names = AsyncMock(
            return_value={"scientific_name": "Cardinalis cardinalis", "common_name": "Northern Cardinal"}
        )

        mock_det_service = MockDetectionService.return_value
        mock_det_service.filter_and_label.return_value = ({"label": "Cardinal", "score": 0.95}, None)
        mock_det_service.save_detection = AsyncMock(return_value=(True, True))
        mock_det_service.get_detection_by_frigate_event = AsyncMock(
            return_value=MagicMock(notified_at=None, held_for_review=False)
        )

        mock_audio.find_match = AsyncMock(return_value=None)
        mock_weather.get_current_weather = AsyncMock(return_value={})
        mock_notif.notify_detection = AsyncMock(return_value=False)

        payload = b'{"after": {"id": "123", "label": "bird", "camera": "cam1", "start_time": 1700000000}}'
        await processor.process_mqtt_message(payload)

        mock_det_service.save_detection.assert_called_once()
        mock_frigate.set_sublabel.assert_not_called()


@pytest.mark.asyncio
async def test_process_mqtt_message_ignore_non_bird():
    classifier = MagicMock()
    processor = EventProcessor(classifier)

    payload = b'{"after": {"id": "124", "label": "person", "camera": "cam1"}}'
    await processor.process_mqtt_message(payload)

    classifier.classify_async.assert_not_called()


def test_parse_event_accepts_update_events_for_bounded_recovery():
    processor = EventProcessor(MagicMock())
    event = processor._parse_and_validate_event(
        {
            "type": "update",
            "after": {
                "id": "evt-update-1",
                "label": "bird",
                "camera": "cam1",
                "start_time": 1700000000,
            },
        }
    )
    assert event is not None
    assert event.type == "update"


def test_update_recovery_cooldown_is_per_event_and_expires_without_blocking_later_frames():
    processor = EventProcessor(MagicMock())
    with patch("app.services.event_processor.time.monotonic", return_value=100):
        assert processor._admit_update_recovery("first")
        assert not processor._admit_update_recovery("first")
        assert processor._admit_update_recovery("second")
    with patch("app.services.event_processor.time.monotonic", return_value=105):
        assert processor._admit_update_recovery("first")
    with patch("app.services.event_processor.time.monotonic", return_value=1000):
        assert processor._admit_update_recovery("third")
    assert processor._update_recovery_attempts == {"third": 1000}


def test_event_data_snapshot_context_preserves_localization_and_retention_signals():
    event = EventData(
        {
            "type": "end",
            "after": {
                "id": "evt-ephemeral",
                "label": "bird",
                "camera": "cam1",
                "start_time": 100.0,
                "end_time": 105.0,
                "box": [10, 20, 30, 40],
                "region": [0, 0, 100, 100],
                "position_changes": 0,
                "has_snapshot": False,
                "has_clip": False,
                "data": {"path_data": [[[20, 30], 102.0]]},
            },
        }
    )

    context = event.snapshot_context()

    assert context["data"] == {
        "box": [10, 20, 30, 40],
        "region": [0, 0, 100, 100],
        "path_data": [[[20, 30], 102.0]],
    }
    assert context["position_changes"] == 0
    assert context["has_snapshot"] is False
    assert context["has_clip"] is False
    assert event.not_retained_by_frigate() is True


@pytest.mark.asyncio
async def test_update_event_is_ignored_when_detection_already_exists():
    processor = EventProcessor(MagicMock())
    processor.detection_service.get_detection_by_frigate_event = AsyncMock(return_value=MagicMock())
    processor._classify_snapshot = AsyncMock()

    payload = (
        b'{"type":"update","after":{"id":"evt-update-existing","label":"bird","camera":"cam1","start_time":1700000000}}'
    )
    await processor.process_mqtt_message(payload)

    processor._classify_snapshot.assert_not_awaited()


@pytest.mark.asyncio
async def test_update_event_recovers_detection_when_initial_ingest_created_no_row():
    processor = EventProcessor(MagicMock())
    processor.detection_service.get_detection_by_frigate_event = AsyncMock(return_value=None)
    processor._classify_snapshot = AsyncMock(return_value=None)

    payload = (
        b'{"type":"update","after":{"id":"evt-update-recovery","label":"bird","camera":"cam1","start_time":1700000000}}'
    )
    await processor.process_mqtt_message(payload)

    processor._classify_snapshot.assert_awaited_once()


def test_parse_event_accepts_end_events():
    processor = EventProcessor(MagicMock())
    event = processor._parse_and_validate_event(
        {
            "type": "end",
            "after": {
                "id": "evt-end-1",
                "label": "bird",
                "camera": "cam1",
                "start_time": 1700000000,
            },
        }
    )
    assert event is not None
    assert event.type == "end"


def test_parse_event_accepts_false_positive_updates():
    processor = EventProcessor(MagicMock())
    event = processor._parse_and_validate_event(
        {
            "type": "update",
            "after": {
                "id": "evt-fp-1",
                "label": "bird",
                "camera": "cam1",
                "false_positive": True,
                "start_time": 1700000000,
            },
        }
    )
    assert event is not None
    assert event.is_false_positive is True


@pytest.mark.asyncio
async def test_process_mqtt_message_skips_new_after_false_positive_update():
    processor = EventProcessor(MagicMock())
    processor._handle_false_positive = AsyncMock()  # type: ignore[method-assign]
    processor._classify_snapshot = AsyncMock(  # type: ignore[method-assign]
        return_value=([{"label": "Cardinal", "score": 0.9, "index": 1}], b"img", "frigate_snapshot_cropped")
    )

    fp_payload = b'{"type":"update","after":{"id":"evt-race-1","label":"bird","camera":"cam1","start_time":1700000000,"false_positive":true}}'
    new_payload = b'{"type":"new","after":{"id":"evt-race-1","label":"bird","camera":"cam1","start_time":1700000000}}'

    await processor.process_mqtt_message(fp_payload)
    await processor.process_mqtt_message(new_payload)

    processor._handle_false_positive.assert_called_once_with("evt-race-1")
    processor._classify_snapshot.assert_not_called()


@pytest.mark.asyncio
async def test_process_mqtt_message_skips_end_event_classification():
    processor = EventProcessor(MagicMock())
    existing_detection = SimpleNamespace(
        display_name="Cardinal",
        score=0.9,
        audio_confirmed=False,
        audio_species=None,
    )
    processor.detection_service.get_detection_by_frigate_event = AsyncMock(return_value=existing_detection)
    processor._classify_snapshot = AsyncMock(  # type: ignore[method-assign]
        return_value=([{"label": "Cardinal", "score": 0.9, "index": 1}], b"img", "frigate_snapshot_cropped")
    )
    processor._trigger_auto_full_visit_generation = AsyncMock()  # type: ignore[method-assign]
    processor.notification_orchestrator.handle_notifications = AsyncMock()  # type: ignore[method-assign]

    async def enqueue_and_run(*, job_name, job_factory):
        assert job_name == "notify:evt-end-skip-1:end"
        await job_factory()
        return True

    end_payload = (
        b'{"type":"end","after":{"id":"evt-end-skip-1","label":"bird","camera":"cam1","start_time":1700000000}}'
    )
    with (
        patch("app.services.event_processor.settings.frigate.clips_enabled", True, create=True),
        patch("app.services.event_processor.settings.frigate.recording_clip_enabled", True, create=True),
        patch("app.services.event_processor.settings.media_cache.cache_clips", True, create=True),
        patch(
            "app.services.event_processor.notification_dispatcher.enqueue",
            new=AsyncMock(side_effect=enqueue_and_run),
        ),
    ):
        await processor.process_mqtt_message(end_payload)

    processor._classify_snapshot.assert_not_called()
    processor._trigger_auto_full_visit_generation.assert_awaited_once()
    processor.notification_orchestrator.handle_notifications.assert_awaited_once()
    notification_call = processor.notification_orchestrator.handle_notifications.await_args.kwargs
    assert notification_call["classification"] == {
        "label": "Cardinal",
        "score": 0.9,
        "audio_confirmed": False,
        "audio_species": None,
    }
    assert notification_call["snapshot_data"] is None
    assert notification_call["changed"] is False
    assert notification_call["was_inserted"] is False
    assert notification_call["event"].type == "end"


@pytest.mark.asyncio
async def test_end_event_schedules_final_hq_snapshot_refresh_for_cached_detection():
    processor = EventProcessor(MagicMock())
    processor.detection_service.get_detection_by_frigate_event = AsyncMock(return_value=MagicMock())
    processor._classify_snapshot = AsyncMock()  # type: ignore[method-assign]
    processor._trigger_auto_full_visit_generation = AsyncMock()  # type: ignore[method-assign]
    processor._enqueue_notification_flow = AsyncMock()  # type: ignore[method-assign]
    payload = (
        b'{"type":"end","after":{"id":"evt-final-hq","label":"bird","camera":"cam1",'
        b'"start_time":1700000000,"end_time":1700000005,"data":'
        b'{"box":[0.1,0.2,0.3,0.4],"path_data":[[[0.25,0.6],1700000004]]},'
        b'"snapshot":{"box":[0.15,0.25,0.2,0.3],"frame_time":1700000004.5}}}'
    )

    with (
        patch("app.services.event_processor.media_cache") as mock_cache,
        patch("app.services.event_processor.high_quality_snapshot_service") as mock_hq,
    ):
        mock_cache.has_snapshot.return_value = True
        mock_hq.schedule_replacement_durable = AsyncMock(return_value=True)
        await processor.process_mqtt_message(payload)

    processor._classify_snapshot.assert_not_called()
    mock_hq.schedule_replacement_durable.assert_awaited_once_with(
        "evt-final-hq",
        final=True,
        event_data={
            "start_time": 1700000000,
            "end_time": 1700000005,
            "data": {
                "box": [0.1, 0.2, 0.3, 0.4],
                "path_data": [[[0.25, 0.6], 1700000004]],
            },
            "snapshot": {"box": [0.15, 0.25, 0.2, 0.3], "frame_time": 1700000004.5},
        },
    )


@pytest.mark.asyncio
async def test_process_mqtt_message_does_not_trigger_auto_full_visit_for_new_events():
    processor = EventProcessor(MagicMock())
    processor._classify_snapshot = AsyncMock(  # type: ignore[method-assign]
        return_value=([{"label": "Cardinal", "score": 0.9, "index": 1}], b"img", "frigate_snapshot_cropped")
    )
    processor._gather_context_data = AsyncMock(  # type: ignore[method-assign]
        return_value={"audio_match": None, "weather_data": {}}
    )
    processor._correlate_audio = AsyncMock(
        return_value={  # type: ignore[method-assign]
            "label": "Cardinal",
            "score": 0.9,
            "index": 1,
            "audio_confirmed": False,
            "audio_species": None,
            "audio_score": None,
        }
    )
    processor._save_detection = AsyncMock()  # type: ignore[method-assign]
    processor._trigger_auto_full_visit_generation = AsyncMock()  # type: ignore[method-assign]
    processor.detection_service.filter_and_label = MagicMock(  # type: ignore[attr-defined]
        return_value=({"label": "Cardinal", "score": 0.9, "index": 1}, None)
    )

    new_payload = (
        b'{"type":"new","after":{"id":"evt-new-no-full-visit","label":"bird","camera":"cam1","start_time":1700000000}}'
    )
    await processor.process_mqtt_message(new_payload)

    processor._trigger_auto_full_visit_generation.assert_not_called()


@pytest.mark.asyncio
async def test_process_mqtt_message_end_event_skips_auto_full_visit_when_recording_clips_disabled():
    processor = EventProcessor(MagicMock())
    processor.detection_service.get_detection_by_frigate_event = AsyncMock(return_value=MagicMock())
    processor._classify_snapshot = AsyncMock(  # type: ignore[method-assign]
        return_value=([{"label": "Cardinal", "score": 0.9, "index": 1}], b"img", "frigate_snapshot_cropped")
    )
    processor._trigger_auto_full_visit_generation = AsyncMock()  # type: ignore[method-assign]
    processor._enqueue_notification_flow = AsyncMock()  # type: ignore[method-assign]

    end_payload = (
        b'{"type":"end","after":{"id":"evt-end-disabled","label":"bird","camera":"cam1","start_time":1700000000}}'
    )
    with patch("app.services.event_processor.settings.frigate.recording_clip_enabled", False, create=True):
        await processor.process_mqtt_message(end_payload)

    processor._classify_snapshot.assert_not_called()
    processor._trigger_auto_full_visit_generation.assert_not_called()


@pytest.mark.asyncio
async def test_end_event_recovers_detection_when_initial_ingest_created_no_row():
    processor = EventProcessor(MagicMock())
    processor.detection_service.get_detection_by_frigate_event = AsyncMock(return_value=None)
    processor._classify_snapshot = AsyncMock(
        return_value=([{"label": "Cardinal", "score": 0.9, "index": 1}], b"img", "frigate_snapshot_cropped")
    )
    processor._gather_context_data = AsyncMock(return_value={"audio_match": None, "weather_data": {}})
    processor._correlate_audio = AsyncMock(
        return_value={
            "label": "Cardinal",
            "score": 0.9,
            "index": 1,
            "audio_confirmed": False,
            "audio_species": None,
            "audio_score": None,
        }
    )
    processor._save_detection = AsyncMock()
    processor._handle_terminal_event_enrichment = AsyncMock()
    processor.detection_service.filter_and_label = MagicMock(
        return_value=({"label": "Cardinal", "score": 0.9, "index": 1}, None)
    )

    payload = (
        b'{"type":"end","after":{"id":"evt-end-recovery","label":"bird","camera":"cam1",'
        b'"start_time":1699999000,"end_time":1700000000}}'
    )
    await processor.process_mqtt_message(payload)

    processor._classify_snapshot.assert_awaited_once()
    processor._save_detection.assert_awaited_once()
    processor._handle_terminal_event_enrichment.assert_awaited_once()


def _filtered_event_processor() -> EventProcessor:
    """Processor whose classifier succeeds but whose filter rejects the result."""
    processor = EventProcessor(MagicMock())
    processor.detection_service.get_detection_by_frigate_event = AsyncMock(return_value=None)
    processor._classify_snapshot = AsyncMock(  # type: ignore[method-assign]
        return_value=(
            [{"label": "Pontederia crassipes", "score": 0.05, "index": 1}],
            b"img",
            "frigate_snapshot_cropped",
        )
    )
    processor._save_detection = AsyncMock()  # type: ignore[method-assign]
    processor._handle_terminal_event_enrichment = AsyncMock()  # type: ignore[method-assign]
    processor.detection_service.filter_and_label = MagicMock(return_value=(None, "low_confidence"))
    return processor


@pytest.mark.asyncio
async def test_end_event_skips_terminal_recovery_when_classification_was_already_rejected():
    processor = _filtered_event_processor()

    new_payload = (
        b'{"type":"new","after":{"id":"evt-filtered-end","label":"bird","camera":"cam1","start_time":1700000000}}'
    )
    await processor.process_mqtt_message(new_payload)
    assert processor._classify_snapshot.await_count == 1

    end_payload = (
        b'{"type":"end","after":{"id":"evt-filtered-end","label":"bird","camera":"cam1",'
        b'"start_time":1700000000,"end_time":1700000004}}'
    )
    await processor.process_mqtt_message(end_payload)

    assert processor._classify_snapshot.await_count == 1
    processor._save_detection.assert_not_awaited()
    processor._handle_terminal_event_enrichment.assert_not_awaited()


@pytest.mark.asyncio
async def test_update_event_still_reclassifies_after_classification_filter_rejection():
    processor = _filtered_event_processor()

    new_payload = (
        b'{"type":"new","after":{"id":"evt-filtered-update","label":"bird","camera":"cam1","start_time":1700000000}}'
    )
    await processor.process_mqtt_message(new_payload)

    update_payload = (
        b'{"type":"update","after":{"id":"evt-filtered-update","label":"bird","camera":"cam1","start_time":1700000000}}'
    )
    await processor.process_mqtt_message(update_payload)

    assert processor._classify_snapshot.await_count == 2


def _update_payload(event_id: str, event_type: str) -> bytes:
    end_time = ',"end_time":1700000004' if event_type == "end" else ""
    return (
        f'{{"type":"{event_type}","after":{{"id":"{event_id}","label":"bird","camera":"cam1",'
        f'"start_time":1700000000{end_time}}}}}'
    ).encode()


async def _filter_then_pause_a_retry(processor: EventProcessor, event_id: str) -> None:
    """A filtered first frame, one admitted retry, then a retry the cooldown pauses."""
    with patch("app.services.event_processor.time.monotonic", return_value=500.0):
        await processor.process_mqtt_message(_update_payload(event_id, "new"))
        await processor.process_mqtt_message(_update_payload(event_id, "update"))
        await processor.process_mqtt_message(_update_payload(event_id, "update"))
    assert processor.get_status()["drop_reasons"]["update_recovery_cooldown"] == 1


@pytest.mark.asyncio
async def test_visit_lost_after_an_update_cooldown_is_still_recorded_as_a_fault():
    """The cooldown is never the only trace of a lost visit.

    The end event retries the visit even though the first frame was filtered, and when that
    final attempt fails it records its own fault, so Health still reports the loss.
    """
    processor = _filtered_event_processor()
    await _filter_then_pause_a_retry(processor, "evt-cooldown-lost")
    processor._classify_snapshot.return_value = None

    with patch("app.services.event_processor.time.monotonic", return_value=530.0):
        await processor.process_mqtt_message(_update_payload("evt-cooldown-lost", "end"))

    status = processor.get_status()
    assert processor._classify_snapshot.await_count == 3
    assert status["fault_drop_reasons"] == {"classify_snapshot_unavailable": 1}
    assert status["expected_drop_reasons"]["update_recovery_cooldown"] == 1


@pytest.mark.asyncio
async def test_visit_saved_after_an_update_cooldown_leaves_no_fault():
    processor = _filtered_event_processor()
    await _filter_then_pause_a_retry(processor, "evt-cooldown-saved")
    processor._classify_snapshot.return_value = (
        [{"label": "Common Wood-Pigeon", "score": 0.99, "index": 2}],
        b"img",
        "frigate_snapshot_cropped",
    )
    processor.detection_service.filter_and_label = MagicMock(
        return_value=({"label": "Common Wood-Pigeon", "score": 0.99, "index": 2}, None)
    )
    processor._gather_context_data = AsyncMock(return_value={"audio_match": None, "weather_data": {}})
    processor._correlate_audio = AsyncMock(
        return_value={
            "label": "Common Wood-Pigeon",
            "score": 0.99,
            "index": 2,
            "audio_confirmed": False,
            "audio_species": None,
            "audio_score": None,
        }
    )

    with patch("app.services.event_processor.time.monotonic", return_value=530.0):
        await processor.process_mqtt_message(_update_payload("evt-cooldown-saved", "end"))

    status = processor.get_status()
    processor._save_detection.assert_awaited_once()
    assert status["status"] == "ok"
    assert status["fault_drops"] == 0


def test_classification_decided_tombstone_expires_after_ttl():
    processor = EventProcessor(MagicMock())

    with patch("app.services.event_processor.time.monotonic", return_value=1000.0):
        processor._mark_classification_decided_tombstone("evt-ttl")
        assert processor._is_classification_decided_tombstone_active("evt-ttl") is True

    expired_at = 1000.0 + CLASSIFICATION_DECIDED_TOMBSTONE_TTL_SECONDS + 1.0
    with patch("app.services.event_processor.time.monotonic", return_value=expired_at):
        assert processor._is_classification_decided_tombstone_active("evt-ttl") is False


@pytest.mark.asyncio
async def test_trigger_auto_full_visit_generation_schedules_background_service():
    processor = EventProcessor(MagicMock())
    event = SimpleNamespace(
        frigate_event="evt-end-background",
        camera="cam1",
    )

    with patch("app.services.event_processor.full_visit_clip_service") as mock_service:
        mock_service.trigger_background = MagicMock(return_value=object())
        await processor._trigger_auto_full_visit_generation(event)

    mock_service.trigger_background.assert_called_once_with(
        "evt-end-background",
        "cam1",
        source="mqtt_end",
        lang="en",
    )


@pytest.mark.asyncio
async def test_terminal_enrichment_isolates_media_queue_failures_after_durable_detection():
    processor = EventProcessor(MagicMock())
    event = SimpleNamespace(
        frigate_event="evt-terminal-side-effects",
        camera="cam1",
        start_time_ts=1700000000,
        end_time_ts=1700000005,
        data={},
        snapshot=None,
    )
    processor._auto_full_visit_enabled = MagicMock(return_value=True)  # type: ignore[method-assign]
    processor._trigger_auto_full_visit_generation = AsyncMock(  # type: ignore[method-assign]
        side_effect=RuntimeError("full")
    )

    with (
        patch("app.services.event_processor.media_cache.has_snapshot", return_value=True),
        patch(
            "app.services.event_processor.high_quality_snapshot_service.schedule_final_replacement",
            side_effect=RuntimeError("full"),
        ),
    ):
        await processor._handle_terminal_event_enrichment(event)

    processor._trigger_auto_full_visit_generation.assert_awaited_once_with(event)


@pytest.mark.asyncio
async def test_terminal_enrichment_records_event_frigate_did_not_retain():
    processor = EventProcessor(MagicMock())
    event = EventData(
        {
            "type": "end",
            "after": {
                "id": "evt-not-retained",
                "label": "bird",
                "camera": "cam1",
                "start_time": 100.0,
                "end_time": 105.0,
                "position_changes": 0,
                "has_snapshot": False,
                "has_clip": False,
            },
        }
    )
    processor._auto_full_visit_enabled = MagicMock(return_value=False)  # type: ignore[method-assign]
    repo = MagicMock()
    repo.mark_frigate_not_retained = AsyncMock(return_value=True)

    with (
        patch("app.services.event_processor.media_cache.has_snapshot", return_value=False),
        patch("app.services.event_processor.get_db") as mock_get_db,
        patch("app.services.event_processor.DetectionRepository", return_value=repo),
    ):
        mock_get_db.return_value.__aenter__.return_value = AsyncMock()
        await processor._handle_terminal_event_enrichment(event)

    repo.mark_frigate_not_retained.assert_awaited_once_with("evt-not-retained")


@pytest.mark.asyncio
async def test_enqueue_notification_flow_uses_dispatcher_queue():
    processor = EventProcessor(MagicMock())

    event = SimpleNamespace(
        frigate_event="evt-dispatch-1",
        camera="cam1",
        start_time_ts=1700000000,
        frigate_score=0.95,
        sub_label=None,
        type="new",
        detection_dt=None,
    )
    classification = {
        "label": "Cardinal",
        "score": 0.95,
        "input_source": "snapshot_model_crop",
        "audio_confirmed": False,
        "audio_species": None,
        "audio_score": None,
    }
    processor.notification_orchestrator.handle_notifications = AsyncMock()  # type: ignore[method-assign]

    with patch("app.services.event_processor.notification_dispatcher") as mock_dispatcher:
        mock_dispatcher.enqueue = AsyncMock(return_value=True)

        await processor._enqueue_notification_flow(
            event=event,
            classification=classification,
            snapshot_data=b"img",
            changed=True,
            was_inserted=True,
        )

    mock_dispatcher.enqueue.assert_awaited_once()
    processor.notification_orchestrator.handle_notifications.assert_not_awaited()


@pytest.mark.asyncio
async def test_slow_post_commit_work_cannot_delay_notification_handoff():
    processor = EventProcessor(MagicMock())
    processor._classify_snapshot = AsyncMock(
        return_value=([{"label": "Cardinal", "score": 0.95, "index": 1}], b"img", "frigate_snapshot_cropped")
    )
    processor._gather_context_data = AsyncMock(return_value={"audio_match": None, "weather_data": {}})
    processor._correlate_audio = AsyncMock(
        return_value={
            "label": "Cardinal",
            "score": 0.95,
            "index": 1,
            "audio_confirmed": False,
            "audio_species": None,
            "audio_score": None,
        }
    )
    processor.detection_service.filter_and_label = MagicMock(
        return_value=({"label": "Cardinal", "score": 0.95, "index": 1}, None)
    )
    processor.detection_service.save_detection = AsyncMock(return_value=(True, True))
    notification_handoff_started = asyncio.Event()
    release_notification_handoff = asyncio.Event()
    post_commit_started = asyncio.Event()
    release_post_commit = asyncio.Event()

    async def slow_notification_handoff(**_kwargs):
        notification_handoff_started.set()
        await release_notification_handoff.wait()

    async def slow_post_commit(**_kwargs):
        post_commit_started.set()
        await release_post_commit.wait()

    processor._enqueue_notification_flow = AsyncMock(side_effect=slow_notification_handoff)  # type: ignore[method-assign]
    processor._handle_detection_post_commit = AsyncMock(side_effect=slow_post_commit)  # type: ignore[method-assign]
    payload = (
        b'{"type":"new","after":{"id":"evt-slow-post-commit","label":"bird","camera":"cam1","start_time":1700000000}}'
    )

    with patch("app.services.event_processor.EVENT_STAGE_TIMEOUT_SAVE_AND_NOTIFY_SECONDS", 0.01):
        processing = asyncio.create_task(processor.process_mqtt_message(payload))
        await asyncio.wait_for(notification_handoff_started.wait(), timeout=0.1)
        await asyncio.sleep(0.02)

        processor.detection_service.save_detection.assert_awaited_once()
        assert processor.get_status()["fault_drop_reasons"] == {}

        release_notification_handoff.set()
        await asyncio.wait_for(post_commit_started.wait(), timeout=0.1)
        await asyncio.sleep(0.02)

        processor._enqueue_notification_flow.assert_awaited_once()
        assert processor.get_status()["fault_drop_reasons"] == {}

        release_post_commit.set()
        await processing


@pytest.mark.asyncio
async def test_slow_durable_save_finishes_without_dropping_the_capture(monkeypatch):
    processor = EventProcessor(MagicMock())
    processor._classify_snapshot = AsyncMock(
        return_value=([{"label": "Cardinal", "score": 0.95, "index": 1}], b"img", "frigate_snapshot_cropped")
    )
    processor._gather_context_data = AsyncMock(return_value={"audio_match": None, "weather_data": {}})
    processor._correlate_audio = AsyncMock(
        return_value={
            "label": "Cardinal",
            "score": 0.95,
            "index": 1,
            "audio_confirmed": False,
            "audio_species": None,
            "audio_score": None,
        }
    )
    processor.detection_service.filter_and_label = MagicMock(
        return_value=({"label": "Cardinal", "score": 0.95, "index": 1}, None)
    )
    processor._enqueue_notification_flow = AsyncMock()
    processor._handle_detection_post_commit = AsyncMock()
    entered = asyncio.Event()
    release = asyncio.Event()
    slow_notice = asyncio.Event()

    async def save(**_kwargs):
        entered.set()
        await release.wait()
        return True, True

    def record(**kwargs):
        if kwargs["reason_code"] == "save_slow":
            slow_notice.set()

    processor.detection_service.save_detection = AsyncMock(side_effect=save)
    monkeypatch.setattr("app.services.event_processor.EVENT_STAGE_TIMEOUT_SAVE_AND_NOTIFY_SECONDS", 0.01)
    monkeypatch.setattr("app.services.event_processor.error_diagnostics_history.record", record)
    payload = b'{"type":"new","after":{"id":"evt-slow-save","label":"bird","camera":"cam1","start_time":1700000000}}'
    processing = asyncio.create_task(processor.process_mqtt_message(payload))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        notice = asyncio.create_task(slow_notice.wait())
        try:
            done, _ = await asyncio.wait({processing, notice}, timeout=1, return_when=asyncio.FIRST_COMPLETED)
            assert done == {notice}, "the slow-save notice must arrive before the save ends"
        finally:
            notice.cancel()
            await asyncio.gather(notice, return_exceptions=True)
        assert processor.get_status()["fault_drop_reasons"] == {}
        processor._enqueue_notification_flow.assert_not_awaited()
    finally:
        release.set()
        await processing
    assert processor.get_status()["completed_events"] == 1
    assert processor.get_status()["fault_drop_reasons"] == {}
    processor.detection_service.save_detection.assert_awaited_once()
    processor._enqueue_notification_flow.assert_awaited_once()
    processor._handle_detection_post_commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_post_commit_side_effect_failure_does_not_turn_saved_detection_into_pipeline_failure():
    processor = EventProcessor(MagicMock())
    event = SimpleNamespace(
        frigate_event="evt-post-commit",
        camera="cam1",
        start_time_ts=1700000000,
        frigate_score=0.95,
        sub_label=None,
        type="new",
        detection_dt=None,
    )
    classification = {
        "label": "Cardinal",
        "score": 0.95,
        "audio_confirmed": False,
        "audio_species": None,
        "audio_score": None,
    }
    processor.detection_service.save_detection = AsyncMock(return_value=(True, True))

    with (
        patch(
            "app.services.event_processor.frigate_client.set_sublabel",
            new=AsyncMock(side_effect=RuntimeError("offline")),
        ),
        patch(
            "app.services.event_processor.notification_dispatcher.enqueue",
            new=AsyncMock(side_effect=RuntimeError("full")),
        ),
        patch("app.services.event_processor.settings.classification.write_frigate_sublabel", True, create=True),
        patch("app.services.event_processor.settings.classification.auto_video_classification", False, create=True),
        patch("app.services.event_processor.media_cache._available", False),
    ):
        result = await processor._save_detection(
            event=event,
            classification=classification,
            context={"weather_data": {}, "audio_match": None},
        )
        assert result == (True, True)
        await processor._enqueue_notification_flow(
            event=event,
            classification=classification,
            snapshot_data=None,
            changed=True,
            was_inserted=True,
        )
        await processor._handle_detection_post_commit(
            event=event,
            classification=classification,
            snapshot_data=None,
            changed=True,
        )

    processor.detection_service.save_detection.assert_awaited_once()


@pytest.mark.asyncio
async def test_detection_post_commit_schedules_high_quality_snapshot_replacement():
    processor = EventProcessor(MagicMock())

    event = SimpleNamespace(
        frigate_event="evt-hq-1",
        camera="cam1",
        start_time_ts=1700000000,
        frigate_score=0.95,
        sub_label=None,
        data={"box": [0.2, 0.3, 0.4, 0.5]},
        type="new",
        detection_dt=None,
    )
    classification = {
        "label": "Cardinal",
        "score": 0.95,
        "input_source": "snapshot_model_crop",
        "audio_confirmed": False,
        "audio_species": None,
        "audio_score": None,
    }
    with (
        patch("app.services.event_processor.media_cache") as mock_cache,
        patch("app.services.event_processor.high_quality_snapshot_service") as mock_hq,
        patch("app.services.event_processor.settings.classification.write_frigate_sublabel", False, create=True),
        patch("app.services.event_processor.settings.classification.auto_video_classification", False, create=True),
        patch("app.services.event_processor.settings.media_cache.high_quality_event_snapshots", True, create=True),
    ):
        mock_cache.cache_snapshot = AsyncMock()
        mock_hq.extract_event_hints.return_value = {
            "start_time": 1700000000,
            "data": {"box": [0.2, 0.3, 0.4, 0.5]},
        }
        mock_hq.schedule_replacement_durable = AsyncMock(return_value=True)

        await processor._handle_detection_post_commit(
            event=event,
            classification=classification,
            snapshot_data=b"img",
            changed=True,
            snapshot_source="frigate_snapshot_uncropped",
        )

        mock_cache.cache_snapshot.assert_awaited_once_with(
            "evt-hq-1",
            b"img",
            source="frigate_snapshot_uncropped",
            event_hints={
                "start_time": 1700000000,
                "data": {"box": [0.2, 0.3, 0.4, 0.5]},
            },
        )
    mock_hq.schedule_replacement_durable.assert_awaited_once_with(
        "evt-hq-1",
        event_data={
            "start_time": 1700000000,
            "end_time": None,
            "data": {"box": [0.2, 0.3, 0.4, 0.5]},
        },
    )


@pytest.mark.asyncio
async def test_detection_post_commit_skips_high_quality_snapshot_replacement_when_unchanged():
    processor = EventProcessor(MagicMock())

    event = SimpleNamespace(
        frigate_event="evt-hq-unchanged",
        camera="cam1",
        start_time_ts=1700000000,
        frigate_score=0.95,
        sub_label=None,
        type="new",
        detection_dt=None,
    )
    classification = {
        "label": "Cardinal",
        "score": 0.95,
        "audio_confirmed": False,
        "audio_species": None,
        "audio_score": None,
    }
    with (
        patch("app.services.event_processor.media_cache") as mock_cache,
        patch("app.services.event_processor.high_quality_snapshot_service") as mock_hq,
        patch("app.services.event_processor.settings.classification.write_frigate_sublabel", False, create=True),
        patch("app.services.event_processor.settings.classification.auto_video_classification", False, create=True),
        patch("app.services.event_processor.settings.media_cache.high_quality_event_snapshots", True, create=True),
    ):
        mock_cache.cache_snapshot = AsyncMock()
        mock_hq.schedule_replacement_durable = AsyncMock(return_value=True)

        await processor._handle_detection_post_commit(
            event=event,
            classification=classification,
            snapshot_data=b"img",
            changed=False,
        )

    mock_cache.cache_snapshot.assert_not_awaited()
    mock_hq.schedule_replacement_durable.assert_not_awaited()


@pytest.mark.asyncio
async def test_process_mqtt_message_logs_filter_drop_reason():
    classifier = MagicMock()
    processor = EventProcessor(classifier)
    processor._classify_snapshot = AsyncMock(  # type: ignore[method-assign]
        return_value=([{"label": "Sparrow", "score": 0.12, "index": 1}], b"img", "frigate_snapshot_cropped")
    )
    processor._save_detection = AsyncMock()  # type: ignore[method-assign]
    processor.detection_service.filter_and_label = MagicMock(return_value=(None, "low_confidence"))  # type: ignore[attr-defined]

    payload = b'{"type":"new","after":{"id":"evt-drop-1","label":"bird","camera":"cam1","start_time":1700000000}}'

    with patch("app.services.event_processor.log") as mock_log:
        await processor.process_mqtt_message(payload)

    processor._save_detection.assert_not_called()
    mock_log.info.assert_any_call(
        "Dropping MQTT event after classification filter",
        event_id="evt-drop-1",
        reason="low_confidence",
        label="Sparrow",
        score=0.12,
    )
    status = processor.get_status()
    assert status["started_events"] == 1
    assert status["dropped_events"] == 1
    assert status["drop_reasons"]["filter_low_confidence"] == 1


def test_record_drop_classifies_expected_filtering_as_info():
    from app.services.error_diagnostics import error_diagnostics_history

    processor = EventProcessor(MagicMock())
    processor._record_drop("evt-drop-info-1", "filter_low_confidence")
    processor._record_drop("evt-drop-info-2", "filter_blocked_label")
    processor._record_drop("evt-drop-err", "classify_snapshot_unavailable")
    processor._record_drop("evt-drop-warn", "live_event_stale")

    events = error_diagnostics_history.snapshot(component="event_processor", limit=1000)["events"]
    severity_by_reason = {e["reason_code"]: e["severity"] for e in events}

    # Expected, config-driven filtering is informational — kept out of health telemetry.
    assert severity_by_reason["drop_filter_low_confidence"] == "info"
    assert severity_by_reason["drop_filter_blocked_label"] == "info"
    # Genuine failures retain their severity.
    assert severity_by_reason["drop_classify_snapshot_unavailable"] == "error"
    assert severity_by_reason["drop_live_event_stale"] == "warning"


@pytest.mark.parametrize(
    "started,drop_reasons,common",
    [
        (247, {"classify_snapshot_unavailable": 1}, False),
        (30, {"classify_snapshot_unavailable": 6}, True),
        (19, {"classify_snapshot_unavailable": 19}, False),
        (100, {"classify_snapshot_unavailable": 4}, False),
        (1000, {"classify_snapshot_unavailable": 100}, False),
        (33, {"classify_snapshot_unavailable": 5}, True),
        (34, {"classify_snapshot_unavailable": 5}, False),
        (30, {"classify_snapshot_unavailable": 3, "classify_snapshot_timeout": 3}, True),
        (30, {"filter_low_confidence": 20}, False),
    ],
)
def test_snapshot_misses_are_common_only_past_the_advisory_thresholds(started, drop_reasons, common):
    from app.services.event_processor import snapshot_misses_common

    assert snapshot_misses_common(started, drop_reasons) is common


def test_one_snapshot_miss_in_many_events_is_recorded_but_not_common():
    processor = EventProcessor(MagicMock())
    processor._started_events = 247
    processor._record_drop("evt-miss", "classify_snapshot_unavailable", camera="greenhousecam")

    status = processor.get_status()

    assert status["fault_drop_reasons"] == {"classify_snapshot_unavailable": 1}
    assert status["snapshot_misses_common"] is False
    assert status["status"] == "ok"


def test_snapshot_misses_in_six_of_thirty_events_are_common():
    processor = EventProcessor(MagicMock())
    processor._started_events = 30
    for index in range(6):
        processor._record_drop(f"evt-miss-{index}", "classify_snapshot_unavailable", camera="greenhousecam")

    assert processor.get_status()["snapshot_misses_common"] is True


@pytest.mark.asyncio
async def test_process_mqtt_message_logs_stage_timeout_for_classification():
    classifier = MagicMock()
    processor = EventProcessor(classifier)
    processor._save_detection = AsyncMock()  # type: ignore[method-assign]

    async def _slow_classify(_event):
        await asyncio.sleep(0.05)
        return ([{"label": "Sparrow", "score": 0.82, "index": 1}], b"img", "frigate_snapshot_cropped")

    processor._classify_snapshot = _slow_classify  # type: ignore[method-assign]
    payload = b'{"type":"new","after":{"id":"evt-timeout-1","label":"bird","camera":"cam1","start_time":1700000000}}'

    with (
        patch("app.services.event_processor.log") as mock_log,
        patch("app.services.event_processor.EVENT_STAGE_TIMEOUT_CLASSIFY_SECONDS", 0.01),
    ):
        await processor.process_mqtt_message(payload)

    processor._save_detection.assert_not_called()
    mock_log.warning.assert_any_call(
        "MQTT event stage timed out",
        event_id="evt-timeout-1",
        stage="classify_snapshot",
        timeout_seconds=0.01,
    )
    status = processor.get_status()
    assert status["stage_timeouts"]["classify_snapshot"] == 1
    assert status["drop_reasons"]["classify_snapshot_timeout"] == 1
    assert status["critical_failures"] == 1


@pytest.mark.asyncio
async def test_process_mqtt_message_records_distinct_overload_drop_reason():
    classifier = MagicMock()
    processor = EventProcessor(classifier)
    processor._save_detection = AsyncMock()  # type: ignore[method-assign]

    async def _overloaded_classify(_event):
        raise RuntimeError("classify_snapshot_overloaded")

    processor._classify_snapshot = _overloaded_classify  # type: ignore[method-assign]
    payload = b'{"type":"new","after":{"id":"evt-overload-1","label":"bird","camera":"cam1","start_time":1700000000}}'

    await processor.process_mqtt_message(payload)

    status = processor.get_status()
    assert status["drop_reasons"]["classify_snapshot_overloaded"] == 1
    assert "classify_snapshot_unavailable" not in status["drop_reasons"]


@pytest.mark.asyncio
async def test_process_mqtt_message_caps_live_queue_timeout_to_remaining_freshness():
    classifier = MagicMock()
    classifier.classify_async_live = AsyncMock(return_value=[{"label": "Cardinal", "score": 0.95, "index": 1}])

    with (
        patch("app.services.event_processor.frigate_client") as mock_frigate,
        patch("app.services.event_processor.DetectionService") as MockDetectionService,
        patch("app.services.event_processor.media_cache") as mock_cache,
        patch("app.services.event_processor.audio_service") as mock_audio,
        patch("app.services.event_processor.weather_service") as mock_weather,
        patch("app.services.event_processor.notification_service") as mock_notif,
        patch("app.services.event_processor.taxonomy_service") as mock_taxonomy,
        patch("app.services.event_processor.Image.open"),
    ):
        processor = EventProcessor(classifier)

        mock_frigate.get_snapshot_with_error = AsyncMock(return_value=(b"fakeimage", None))
        mock_frigate.set_sublabel = AsyncMock()
        mock_cache.cache_snapshot = AsyncMock()
        mock_taxonomy.get_names = AsyncMock(
            return_value={"scientific_name": "Cardinalis cardinalis", "common_name": "Northern Cardinal"}
        )

        mock_det_service = MockDetectionService.return_value
        mock_det_service.filter_and_label.return_value = ({"label": "Cardinal", "score": 0.95}, None)
        mock_det_service.save_detection = AsyncMock(return_value=(True, True))
        mock_det_service.get_detection_by_frigate_event = AsyncMock(
            return_value=MagicMock(notified_at=None, held_for_review=False)
        )

        mock_audio.find_match = AsyncMock(return_value=None)
        mock_weather.get_current_weather = AsyncMock(return_value={})
        mock_notif.notify_detection = AsyncMock(return_value=False)

        event_received_at = 1700000001.0 - 29.0
        payload = {
            "after": {"id": "evt-freshness-budget", "label": "bird", "camera": "cam1", "start_time": 1700000000},
            "__received_at_ts": event_received_at,
        }

        await processor._process_event_payload(payload)

        assert classifier.classify_async_live.await_args.kwargs["queue_timeout_seconds"] == pytest.approx(1.0)


def test_live_queue_timeout_extends_when_live_classifier_is_saturated():
    classifier = MagicMock()
    classifier.get_status.return_value = {
        "live_image_in_flight": 2,
        "live_image_queued": 0,
        "live_image_max_concurrent": 2,
    }
    processor = EventProcessor(classifier)
    event = SimpleNamespace(received_at_ts=1700000001.0)

    with patch("app.services.event_processor.time.time", return_value=1700000002.0):
        timeout_seconds = processor._live_classification_queue_timeout_seconds(event)

    assert timeout_seconds == pytest.approx(15.0)


def test_live_queue_timeout_still_caps_to_remaining_freshness_under_pressure():
    classifier = MagicMock()
    classifier.get_status.return_value = {
        "live_image_in_flight": 2,
        "live_image_queued": 1,
        "live_image_max_concurrent": 2,
    }
    processor = EventProcessor(classifier)
    event = SimpleNamespace(received_at_ts=1700000001.0 - 29.0)

    with patch("app.services.event_processor.time.time", return_value=1700000001.0):
        timeout_seconds = processor._live_classification_queue_timeout_seconds(event)

    assert timeout_seconds == pytest.approx(1.0)


@pytest.mark.asyncio
async def test_process_mqtt_message_preserves_live_overload_from_classifier_service():
    classifier = MagicMock()
    classifier.classify_async_live = AsyncMock(
        side_effect=LiveImageClassificationOverloadedError("classify_snapshot_overloaded")
    )

    with (
        patch("app.services.event_processor.frigate_client") as mock_frigate,
        patch("app.services.event_processor.Image.open", return_value=MagicMock()),
    ):
        processor = EventProcessor(classifier)
        mock_frigate.get_snapshot_with_error = AsyncMock(return_value=(b"fakeimage", None))

        payload = (
            b'{"type":"new","after":{"id":"evt-overload-live","label":"bird","camera":"cam1","start_time":1700000000}}'
        )
        await processor.process_mqtt_message(payload)

    status = processor.get_status()
    assert status["drop_reasons"]["classify_snapshot_overloaded"] == 1
    assert "classify_snapshot_unavailable" not in status["drop_reasons"]


@pytest.mark.asyncio
async def test_process_mqtt_message_records_live_lease_expiry_as_timeout_drop():
    classifier = MagicMock()
    classifier.classify_async_live = AsyncMock(
        side_effect=ClassificationLeaseExpiredError(
            "live",
            "snapshot_classification",
            0.01,
            context={
                "backend": "openvino",
                "provider": "intel_gpu",
                "model_id": "bird-model",
                "execution_mode": "in_process",
            },
        )
    )

    with (
        patch("app.services.event_processor.frigate_client") as mock_frigate,
        patch("app.services.event_processor.error_diagnostics_history") as mock_diagnostics,
        patch("app.services.event_processor.Image.open", return_value=MagicMock()),
    ):
        processor = EventProcessor(classifier)
        mock_frigate.get_snapshot_with_error = AsyncMock(return_value=(b"fakeimage", None))

        payload = (
            b'{"type":"new","after":{"id":"evt-lease-timeout","label":"bird","camera":"cam1","start_time":1700000000}}'
        )
        await processor.process_mqtt_message(payload)

    status = processor.get_status()
    assert status["stage_timeouts"]["classify_snapshot"] == 1
    assert status["drop_reasons"]["classify_snapshot_timeout"] == 1
    assert any(
        call.kwargs.get("reason_code") == "classify_snapshot_lease_expired"
        and call.kwargs.get("event_id") == "evt-lease-timeout"
        and call.kwargs.get("context", {}).get("backend") == "openvino"
        and call.kwargs.get("context", {}).get("provider") == "intel_gpu"
        and call.kwargs.get("context", {}).get("model_id") == "bird-model"
        and call.kwargs.get("context", {}).get("execution_mode") == "in_process"
        for call in mock_diagnostics.record.call_args_list
    )


@pytest.mark.asyncio
async def test_process_mqtt_message_audio_taxonomy_lookup_timeout_falls_back():
    classifier = MagicMock()
    processor = EventProcessor(classifier)
    processor._save_detection = AsyncMock()  # type: ignore[method-assign]
    processor._classify_snapshot = AsyncMock(  # type: ignore[method-assign]
        return_value=([{"label": "Blue Tit", "score": 0.9, "index": 1}], b"img", "frigate_snapshot_cropped")
    )
    processor.detection_service.filter_and_label = MagicMock(  # type: ignore[attr-defined]
        return_value=({"label": "Blue Tit", "score": 0.9, "index": 1}, None)
    )

    audio_match = MagicMock()
    audio_match.species = "Woodpigeon"
    audio_match.scientific_name = None
    audio_match.confidence = 0.88
    processor._gather_context_data = AsyncMock(  # type: ignore[method-assign]
        return_value={"audio_match": audio_match, "weather_data": {}}
    )

    async def _slow_taxonomy(_query):
        await asyncio.sleep(0.05)
        return {"scientific_name": "columba palumbus", "common_name": "Common Wood-Pigeon"}

    payload = (
        b'{"type":"new","after":{"id":"evt-audio-tax-timeout","label":"bird","camera":"cam1","start_time":1700000000}}'
    )

    with (
        patch("app.services.event_processor.log") as mock_log,
        patch("app.services.event_processor.taxonomy_service.get_names", new=AsyncMock(side_effect=_slow_taxonomy)),
        patch("app.services.event_processor.EVENT_TAXONOMY_LOOKUP_TIMEOUT_SECONDS", 0.01),
    ):
        await processor.process_mqtt_message(payload)

    processor._save_detection.assert_called_once()
    mock_log.warning.assert_any_call(
        "Taxonomy alias lookup timed out during audio correlation",
        event_id="evt-audio-tax-timeout",
        query="Blue Tit",
        timeout_seconds=0.01,
    )


@pytest.mark.asyncio
async def test_process_mqtt_message_status_tracks_completed_event():
    classifier = MagicMock()
    processor = EventProcessor(classifier)
    processor._classify_snapshot = AsyncMock(  # type: ignore[method-assign]
        return_value=([{"label": "Sparrow", "score": 0.95, "index": 1}], b"img", "frigate_snapshot_cropped")
    )
    processor._gather_context_data = AsyncMock(  # type: ignore[method-assign]
        return_value={"audio_match": None, "weather_data": {}}
    )
    processor._correlate_audio = AsyncMock(
        return_value={  # type: ignore[method-assign]
            "label": "Sparrow",
            "score": 0.95,
            "index": 1,
            "audio_confirmed": False,
            "audio_species": None,
            "audio_score": None,
        }
    )
    processor._save_detection = AsyncMock()  # type: ignore[method-assign]
    processor.detection_service.filter_and_label = MagicMock(  # type: ignore[attr-defined]
        return_value=({"label": "Sparrow", "score": 0.95, "index": 1}, None)
    )

    payload = b'{"type":"new","after":{"id":"evt-done-1","label":"bird","camera":"cam1","start_time":1700000000}}'
    await processor.process_mqtt_message(payload)

    status = processor.get_status()
    assert status["started_events"] == 1
    assert status["completed_events"] == 1
    assert status["dropped_events"] == 0
    assert status["critical_failures"] == 0


@pytest.mark.asyncio
async def test_a_live_event_received_too_long_ago_is_dropped_before_classification():
    processor = EventProcessor(MagicMock())
    processor._classify_snapshot = AsyncMock(  # type: ignore[method-assign]
        return_value=([{"label": "Sparrow", "score": 0.95, "index": 1}], b"img", "frigate_snapshot_cropped")
    )

    payload = b'{"type":"new","after":{"id":"evt-stale-live-1","label":"bird","camera":"cam1","start_time":1700000000},"__received_at_ts":1700000000.0}'

    with (
        patch("app.services.event_processor.time.time", return_value=1700000100.0),
        patch("app.services.event_processor.LIVE_EVENT_STALE_SECONDS", 30.0),
    ):
        await processor._process_event_payload(json.loads(payload))

    processor._classify_snapshot.assert_not_called()
    status = processor.get_status()
    assert status["started_events"] == 1
    assert status["dropped_events"] == 1
    assert status["drop_reasons"]["live_event_stale"] == 1


@pytest.mark.asyncio
async def test_a_backlog_event_received_recently_is_not_dropped_as_stale():
    classifier = MagicMock()
    processor = EventProcessor(classifier)
    processor._classify_snapshot = AsyncMock(  # type: ignore[method-assign]
        return_value=([{"label": "Sparrow", "score": 0.95, "index": 1}], b"img", "frigate_snapshot_cropped")
    )
    processor._gather_context_data = AsyncMock(  # type: ignore[method-assign]
        return_value={"audio_match": None, "weather_data": {}}
    )
    processor._correlate_audio = AsyncMock(
        return_value={  # type: ignore[method-assign]
            "label": "Sparrow",
            "score": 0.95,
            "index": 1,
            "audio_confirmed": False,
            "audio_species": None,
            "audio_score": None,
        }
    )
    processor._save_detection = AsyncMock()  # type: ignore[method-assign]
    processor.detection_service.filter_and_label = MagicMock(  # type: ignore[attr-defined]
        return_value=({"label": "Sparrow", "score": 0.95, "index": 1}, None)
    )

    payload = b'{"type":"new","after":{"id":"evt-backlog-live-1","label":"bird","camera":"cam1","start_time":1700000000},"__received_at_ts":1700000099.5}'

    with (
        patch("app.services.event_processor.time.time", return_value=1700000100.0),
        patch("app.services.event_processor.LIVE_EVENT_STALE_SECONDS", 30.0),
    ):
        await processor._process_event_payload(json.loads(payload))

    processor._classify_snapshot.assert_awaited_once()
    status = processor.get_status()
    assert "live_event_stale" not in status["drop_reasons"]
    assert status["completed_events"] == 1


@pytest.mark.asyncio
async def test_process_mqtt_message_coalesces_duplicate_live_event_while_active():
    classifier = MagicMock()
    processor = EventProcessor(classifier)
    classify_started = asyncio.Event()
    release_classify = asyncio.Event()

    async def _blocked_classify(_event):
        classify_started.set()
        await release_classify.wait()
        return ([{"label": "Sparrow", "score": 0.95, "index": 1}], b"img", "frigate_snapshot_cropped")

    processor._classify_snapshot = _blocked_classify  # type: ignore[method-assign]
    processor._gather_context_data = AsyncMock(  # type: ignore[method-assign]
        return_value={"audio_match": None, "weather_data": {}}
    )
    processor._correlate_audio = AsyncMock(
        return_value={  # type: ignore[method-assign]
            "label": "Sparrow",
            "score": 0.95,
            "index": 1,
            "audio_confirmed": False,
            "audio_species": None,
            "audio_score": None,
        }
    )
    processor._save_detection = AsyncMock()  # type: ignore[method-assign]
    processor.detection_service.filter_and_label = MagicMock(  # type: ignore[attr-defined]
        return_value=({"label": "Sparrow", "score": 0.95, "index": 1}, None)
    )

    payload = (
        b'{"type":"new","after":{"id":"evt-coalesce-live-1","label":"bird","camera":"cam1","start_time":1700000000}}'
    )

    first_task = asyncio.create_task(processor.process_mqtt_message(payload))
    await classify_started.wait()

    await processor.process_mqtt_message(payload)

    release_classify.set()
    await first_task

    processor._save_detection.assert_awaited_once()
    status = processor.get_status()
    assert status["started_events"] == 2
    assert status["completed_events"] == 1
    assert status["dropped_events"] == 1
    assert status["drop_reasons"]["live_event_coalesced"] == 1


@pytest.mark.asyncio
async def test_process_mqtt_message_allows_retry_after_classification_when_first_save_is_blocked():
    classifier = MagicMock()
    processor = EventProcessor(classifier)
    first_save_started = asyncio.Event()
    release_first_save = asyncio.Event()
    classify_calls = 0
    save_calls = 0

    async def _classify(_event):
        nonlocal classify_calls
        classify_calls += 1
        return ([{"label": "Sparrow", "score": 0.95, "index": 1}], b"img", "frigate_snapshot_cropped")

    async def _save(*_args, **_kwargs):
        nonlocal save_calls
        save_calls += 1
        if save_calls == 1:
            first_save_started.set()
            await release_first_save.wait()
        return None

    processor._classify_snapshot = _classify  # type: ignore[method-assign]
    processor._gather_context_data = AsyncMock(  # type: ignore[method-assign]
        return_value={"audio_match": None, "weather_data": {}}
    )
    processor._correlate_audio = AsyncMock(
        return_value={  # type: ignore[method-assign]
            "label": "Sparrow",
            "score": 0.95,
            "index": 1,
            "audio_confirmed": False,
            "audio_species": None,
            "audio_score": None,
        }
    )
    processor._save_detection = _save  # type: ignore[method-assign]
    processor.detection_service.filter_and_label = MagicMock(  # type: ignore[attr-defined]
        return_value=({"label": "Sparrow", "score": 0.95, "index": 1}, None)
    )

    payload = (
        b'{"type":"new","after":{"id":"evt-save-retry-live-1","label":"bird","camera":"cam1","start_time":1700000000}}'
    )

    first_task = asyncio.create_task(processor.process_mqtt_message(payload))
    await first_save_started.wait()

    await processor.process_mqtt_message(payload)

    release_first_save.set()
    await first_task

    status = processor.get_status()
    assert classify_calls == 2
    assert save_calls == 2
    assert "live_event_coalesced" not in status["drop_reasons"]
    assert status["completed_events"] == 2


def test_event_processor_status_recovers_after_stale_critical_failure():
    processor = EventProcessor(MagicMock())
    processor._stage_timeouts["classify_snapshot"] = 1
    processor._last_critical_failure_monotonic = 10.0

    with (
        patch("app.services.event_processor.time.monotonic", return_value=20.0),
        patch("app.services.event_processor.EVENT_PIPELINE_RECOVERY_WINDOW_SECONDS", 5.0),
    ):
        status = processor.get_status()

    assert status["critical_failures"] == 1
    assert status["status"] == "ok"


def test_event_processor_status_stays_degraded_when_incomplete_events_remain_after_critical_failure():
    processor = EventProcessor(MagicMock())
    processor._stage_timeouts["classify_snapshot"] = 1
    processor._started_events = 3
    processor._completed_events = 1
    processor._dropped_events = 1
    processor._last_critical_failure_monotonic = 10.0

    with (
        patch("app.services.event_processor.time.monotonic", return_value=20.0),
        patch("app.services.event_processor.EVENT_PIPELINE_RECOVERY_WINDOW_SECONDS", 5.0),
    ):
        status = processor.get_status()

    assert status["critical_failures"] == 1
    assert status["incomplete_events"] == 1
    assert status["status"] == "degraded"


@pytest.mark.asyncio
async def test_classify_snapshot_extends_retry_budget_during_frigate_stall_recovery():
    classifier = MagicMock()
    classifier.classify_async_live = AsyncMock(return_value=[{"label": "Sparrow", "score": 0.95, "index": 1}])
    processor = EventProcessor(classifier)
    event = SimpleNamespace(
        frigate_event="evt-stall-retry-1",
        camera="cam1",
        sub_label=None,
        frigate_score=None,
        is_false_positive=False,
        received_at_ts=1700000001.0,
        end_time_known=True,
        end_time_ts=None,
    )

    with (
        patch("app.services.event_processor.frigate_client") as mock_frigate,
        patch("app.services.event_processor.mqtt_service") as mock_mqtt,
        patch("app.services.event_processor.Image.open", return_value=MagicMock()),
        patch("app.services.event_processor.asyncio.sleep", new=AsyncMock()) as mock_sleep,
    ):
        mock_frigate.get_snapshot_with_error = AsyncMock(
            side_effect=[
                (None, "snapshot_not_found"),
                (None, "snapshot_not_found"),
                (None, "snapshot_not_found"),
                (b"fakeimage", None),
            ]
        )
        mock_mqtt.get_status.return_value = {
            "last_reconnect_reason": "frigate_topic_stalled",
            "intentional_reconnect_pending": False,
            "stall_recovery_warning_active": False,
            "topic_last_message_age_seconds": {"frigate": 320.0, "birdnet": 1.0},
            "frigate_topic_stale_seconds": 300.0,
        }

        result = await processor._classify_snapshot(event)

    assert result is not None
    results, snapshot_data, snapshot_source = result
    assert results[0]["label"] == "Sparrow"
    assert snapshot_data == b"fakeimage"
    assert snapshot_source == "frigate_snapshot_cropped"
    assert mock_frigate.get_snapshot_with_error.await_count == 4
    assert mock_sleep.await_count == 3


@pytest.mark.asyncio
async def test_classify_snapshot_does_not_skip_local_model_for_trusted_frigate_sublabel():
    classifier = MagicMock()
    classifier.classify_async_live = AsyncMock(return_value=[{"label": "Wood Pigeon", "score": 0.93, "index": 1}])
    processor = EventProcessor(classifier)
    event = SimpleNamespace(
        frigate_event="evt-trusted-sublabel-local-first",
        camera="cam1",
        sub_label="Eurasian Collared Dove",
        sub_label_score=0.82,
        frigate_score=0.96,
        is_false_positive=False,
        received_at_ts=1700000001.0,
    )

    with (
        patch("app.services.event_processor.frigate_client") as mock_frigate,
        patch("app.services.event_processor.decode_image_bytes", return_value=MagicMock()),
        patch("app.services.event_processor.settings.classification.trust_frigate_sublabel", True),
    ):
        mock_frigate.get_snapshot_with_error = AsyncMock(return_value=(b"fakeimage", None))
        result = await processor._classify_snapshot(event)

    assert result is not None
    assert result[0][0]["label"] == "Wood Pigeon"
    assert result[1] == b"fakeimage"
    classifier.classify_async_live.assert_awaited_once()


@pytest.mark.asyncio
async def test_audio_confirmation_preserves_visual_confidence_provenance():
    processor = EventProcessor(MagicMock())
    processor._lookup_taxonomy_aliases = AsyncMock(
        return_value={"scientific_name": "Columba palumbus", "common_name": "Wood Pigeon"}
    )
    classification = {"label": "Columba palumbus", "score": 0.63, "index": 1}
    audio_match = SimpleNamespace(
        species="Wood Pigeon",
        scientific_name="Columba palumbus",
        confidence=0.96,
    )

    result = await processor._correlate_audio(classification, audio_match, "evt-audio-provenance")

    assert result["score"] == pytest.approx(0.63)
    assert result["audio_confirmed"] is True
    assert result["audio_score"] == pytest.approx(0.96)


@pytest.mark.asyncio
async def test_classify_snapshot_keeps_single_retry_without_frigate_recovery_signal():
    classifier = MagicMock()
    classifier.classify_async_live = AsyncMock(return_value=[{"label": "Sparrow", "score": 0.95, "index": 1}])
    processor = EventProcessor(classifier)
    event = SimpleNamespace(
        frigate_event="evt-stall-retry-2",
        camera="cam1",
        sub_label=None,
        frigate_score=None,
        is_false_positive=False,
        received_at_ts=1700000001.0,
    )

    with (
        patch("app.services.event_processor.frigate_client") as mock_frigate,
        patch("app.services.event_processor.mqtt_service") as mock_mqtt,
        patch("app.services.event_processor.asyncio.sleep", new=AsyncMock()) as mock_sleep,
    ):
        mock_frigate.get_snapshot_with_error = AsyncMock(
            side_effect=[
                (None, "snapshot_not_found"),
                (None, "snapshot_not_found"),
                (None, "snapshot_not_found"),
            ]
        )
        mock_frigate.get_thumbnail = AsyncMock(return_value=None)
        mock_cache = MagicMock()
        mock_mqtt.get_status.return_value = {
            "last_reconnect_reason": None,
            "intentional_reconnect_pending": False,
            "stall_recovery_warning_active": False,
            "topic_last_message_age_seconds": {"frigate": 1.0, "birdnet": 1.0},
            "frigate_topic_stale_seconds": 300.0,
        }

        with patch("app.services.event_processor.media_cache", mock_cache):
            mock_cache.get_snapshot = AsyncMock(return_value=None)
            result = await processor._classify_snapshot(event)

    assert result is None
    assert mock_frigate.get_snapshot_with_error.await_count == 3
    assert mock_sleep.await_count == 1


def test_snapshot_retry_budget_does_not_stay_elevated_after_frigate_traffic_resumes():
    processor = EventProcessor(MagicMock())
    event = SimpleNamespace(
        frigate_event="evt-stall-retry-3",
        camera="cam1",
        sub_label=None,
        frigate_score=None,
        is_false_positive=False,
        received_at_ts=1700000001.0,
    )

    with patch("app.services.event_processor.mqtt_service") as mock_mqtt:
        mock_mqtt.get_status.return_value = {
            "last_reconnect_reason": "frigate_topic_stalled",
            "intentional_reconnect_pending": False,
            "stall_recovery_warning_active": False,
            "topic_last_message_age_seconds": {"frigate": 0.4, "birdnet": 0.2},
            "frigate_topic_stale_seconds": 300.0,
        }

        retry_budget = processor._snapshot_unavailable_retry_budget(event)

    assert retry_budget == 1


@pytest.mark.asyncio
async def test_classify_snapshot_caps_retry_sleep_to_remaining_freshness():
    classifier = MagicMock()
    processor = EventProcessor(classifier)
    event = SimpleNamespace(
        frigate_event="evt-stall-retry-4",
        camera="cam1",
        sub_label=None,
        frigate_score=None,
        is_false_positive=False,
        received_at_ts=1700000001.0,
    )

    with (
        patch("app.services.event_processor.frigate_client") as mock_frigate,
        patch("app.services.event_processor.mqtt_service") as mock_mqtt,
        patch("app.services.event_processor.asyncio.sleep", new=AsyncMock()) as mock_sleep,
        patch("app.services.event_processor.time.time", return_value=1700000045.2),
        patch("app.services.event_processor.LIVE_EVENT_STALE_SECONDS", 45.0),
    ):
        mock_frigate.get_snapshot_with_error = AsyncMock(
            side_effect=[
                (None, "snapshot_not_found"),
                (None, "snapshot_not_found"),
                (None, "snapshot_not_found"),
            ]
        )
        mock_frigate.get_thumbnail = AsyncMock(return_value=None)
        mock_mqtt.get_status.return_value = {
            "last_reconnect_reason": None,
            "intentional_reconnect_pending": False,
            "stall_recovery_warning_active": False,
            "topic_last_message_age_seconds": {"frigate": 1.0, "birdnet": 1.0},
            "frigate_topic_stale_seconds": 300.0,
        }

        with patch("app.services.event_processor.media_cache") as mock_cache:
            mock_cache.get_snapshot = AsyncMock(return_value=None)
            result = await processor._classify_snapshot(event)

    assert result is None
    assert mock_frigate.get_snapshot_with_error.await_count == 3
    mock_sleep.assert_awaited_once_with(pytest.approx(0.8))


@pytest.mark.asyncio
async def test_classify_snapshot_falls_back_to_uncropped_snapshot_when_cropped_missing():
    classifier = MagicMock()
    classifier.classify_async_live = AsyncMock(return_value=[{"label": "Sparrow", "score": 0.95, "index": 1}])
    processor = EventProcessor(classifier)
    event = SimpleNamespace(
        frigate_event="evt-fallback-uncropped",
        camera="cam1",
        sub_label=None,
        frigate_score=None,
        is_false_positive=False,
        received_at_ts=1700000001.0,
    )

    image_mock = MagicMock()
    image_mock.convert.return_value = image_mock

    with (
        patch("app.services.event_processor.frigate_client") as mock_frigate,
        patch("app.services.event_processor.mqtt_service") as mock_mqtt,
        patch("app.services.event_processor.media_cache") as mock_cache,
        patch("app.services.event_processor.Image.open", return_value=image_mock),
        patch("app.services.event_processor.asyncio.sleep", new=AsyncMock()) as mock_sleep,
    ):
        mock_frigate.get_snapshot_with_error = AsyncMock(
            side_effect=[
                (None, "snapshot_not_found"),
                (None, "snapshot_not_found"),
                (b"uncropped-bytes", None),
            ]
        )
        mock_frigate.get_thumbnail = AsyncMock(return_value=None)
        mock_cache.get_snapshot = AsyncMock(return_value=None)
        mock_mqtt.get_status.return_value = {
            "last_reconnect_reason": None,
            "intentional_reconnect_pending": False,
            "stall_recovery_warning_active": False,
            "topic_last_message_age_seconds": {"frigate": 1.0, "birdnet": 1.0},
            "frigate_topic_stale_seconds": 300.0,
        }

        result = await processor._classify_snapshot(event)

    assert result is not None
    results, snapshot_data, snapshot_source = result
    assert results[0]["label"] == "Sparrow"
    assert snapshot_data == b"uncropped-bytes"
    assert snapshot_source == "frigate_snapshot_uncropped"
    assert mock_frigate.get_snapshot_with_error.await_args_list[0].kwargs == {"crop": True, "quality": 95}
    assert mock_frigate.get_snapshot_with_error.await_args_list[1].kwargs == {"crop": True, "quality": 95}
    assert mock_frigate.get_snapshot_with_error.await_args_list[2].kwargs == {"crop": False, "quality": 95}
    mock_frigate.get_thumbnail.assert_not_awaited()
    mock_cache.get_snapshot.assert_not_awaited()
    mock_sleep.assert_awaited_once()


@pytest.mark.asyncio
async def test_classify_snapshot_falls_back_to_thumbnail_before_drop():
    classifier = MagicMock()
    classifier.classify_async_live = AsyncMock(return_value=[{"label": "Sparrow", "score": 0.95, "index": 1}])
    processor = EventProcessor(classifier)
    event = SimpleNamespace(
        frigate_event="evt-fallback-thumbnail",
        camera="cam1",
        sub_label=None,
        frigate_score=None,
        is_false_positive=False,
        received_at_ts=1700000001.0,
    )

    image_mock = MagicMock()
    image_mock.convert.return_value = image_mock

    with (
        patch("app.services.event_processor.frigate_client") as mock_frigate,
        patch("app.services.event_processor.mqtt_service") as mock_mqtt,
        patch("app.services.event_processor.media_cache") as mock_cache,
        patch("app.services.event_processor.Image.open", return_value=image_mock),
        patch("app.services.event_processor.asyncio.sleep", new=AsyncMock()) as mock_sleep,
    ):
        mock_frigate.get_snapshot_with_error = AsyncMock(
            side_effect=[
                (None, "snapshot_not_found"),
                (None, "snapshot_not_found"),
                (None, "snapshot_not_found"),
            ]
        )
        mock_frigate.get_thumbnail = AsyncMock(return_value=b"thumb-bytes")
        mock_cache.get_snapshot = AsyncMock(return_value=None)
        mock_mqtt.get_status.return_value = {
            "last_reconnect_reason": None,
            "intentional_reconnect_pending": False,
            "stall_recovery_warning_active": False,
            "topic_last_message_age_seconds": {"frigate": 1.0, "birdnet": 1.0},
            "frigate_topic_stale_seconds": 300.0,
        }

        result = await processor._classify_snapshot(event)

    assert result is not None
    _, snapshot_data, snapshot_source = result
    assert snapshot_data == b"thumb-bytes"
    assert snapshot_source == "frigate_thumbnail"
    mock_cache.get_snapshot.assert_not_awaited()
    mock_sleep.assert_awaited_once()


@pytest.mark.asyncio
async def test_classify_snapshot_falls_back_to_cached_snapshot_before_drop():
    classifier = MagicMock()
    classifier.classify_async_live = AsyncMock(return_value=[{"label": "Sparrow", "score": 0.95, "index": 1}])
    processor = EventProcessor(classifier)
    event = SimpleNamespace(
        frigate_event="evt-fallback-cache",
        camera="cam1",
        sub_label=None,
        frigate_score=None,
        is_false_positive=False,
        received_at_ts=1700000001.0,
    )

    image_mock = MagicMock()
    image_mock.convert.return_value = image_mock

    with (
        patch("app.services.event_processor.frigate_client") as mock_frigate,
        patch("app.services.event_processor.mqtt_service") as mock_mqtt,
        patch("app.services.event_processor.media_cache") as mock_cache,
        patch("app.services.event_processor.Image.open", return_value=image_mock),
        patch("app.services.event_processor.asyncio.sleep", new=AsyncMock()) as mock_sleep,
    ):
        mock_frigate.get_snapshot_with_error = AsyncMock(
            side_effect=[
                (None, "snapshot_not_found"),
                (None, "snapshot_not_found"),
                (None, "snapshot_not_found"),
            ]
        )
        mock_frigate.get_thumbnail = AsyncMock(return_value=None)
        mock_cache.get_snapshot = AsyncMock(return_value=b"cached-bytes")
        mock_cache.get_snapshot_metadata = AsyncMock(return_value={"source": "high_quality_bird_crop"})
        mock_mqtt.get_status.return_value = {
            "last_reconnect_reason": None,
            "intentional_reconnect_pending": False,
            "stall_recovery_warning_active": False,
            "topic_last_message_age_seconds": {"frigate": 1.0, "birdnet": 1.0},
            "frigate_topic_stale_seconds": 300.0,
        }

        result = await processor._classify_snapshot(event)

    assert result is not None
    _, snapshot_data, snapshot_source = result
    assert snapshot_data == b"cached-bytes"
    assert snapshot_source == "high_quality_bird_crop"
    assert classifier.classify_async_live.await_args.kwargs["input_context"] == {
        "is_cropped": True,
        "event_id": "evt-fallback-cache",
        "source_image_sha256": hashlib.sha256(b"cached-bytes").hexdigest(),
        "input_source": "high_quality_bird_crop",
    }
    mock_cache.get_snapshot.assert_awaited_once_with("evt-fallback-cache")
    mock_sleep.assert_awaited_once()


@pytest.mark.asyncio
async def test_classify_snapshot_does_not_claim_crop_for_ended_frigate_event():
    classifier = MagicMock()
    classifier.classify_async_live = AsyncMock(return_value=[{"label": "Sparrow", "score": 0.95, "index": 1}])
    processor = EventProcessor(classifier)
    event = SimpleNamespace(
        frigate_event="evt-ended",
        camera="cam1",
        sub_label=None,
        frigate_score=None,
        is_false_positive=False,
        received_at_ts=1700000001.0,
        end_time_known=True,
        end_time_ts=1700000000.5,
        data={
            "box": [0.2, 0.3, 0.4, 0.5],
            "region": [0.1, 0.2, 0.8, 0.9],
        },
    )

    with (
        patch("app.services.event_processor.frigate_client") as mock_frigate,
        patch("app.services.event_processor.Image.open", return_value=MagicMock()),
    ):
        mock_frigate.get_snapshot_with_error = AsyncMock(return_value=(b"saved-snapshot", None))

        result = await processor._classify_snapshot(event)

    assert result is not None
    _, snapshot_data, snapshot_source = result
    assert snapshot_data == b"saved-snapshot"
    assert snapshot_source == "frigate_snapshot"
    assert classifier.classify_async_live.await_args.kwargs["input_context"] == {
        "is_cropped": False,
        "event_id": "evt-ended",
        "source_image_sha256": hashlib.sha256(b"saved-snapshot").hexdigest(),
        "input_source": "frigate_snapshot",
        "frigate_box": [0.2, 0.3, 0.4, 0.5],
        "frigate_region": [0.1, 0.2, 0.8, 0.9],
        "restore_frigate_snapshot_crop": True,
    }
    mock_frigate.get_snapshot_with_error.assert_awaited_once_with(
        "evt-ended",
        crop=False,
        quality=95,
    )


@pytest.mark.asyncio
async def test_recording_frame_fallback_extracts_frame_from_recording_window():
    processor = EventProcessor(MagicMock())
    with (
        patch("app.services.event_processor.frigate_client") as mock_frigate,
        patch("app.services.event_processor.high_quality_snapshot_service") as mock_hqss,
        patch(
            "app.services.event_processor.settings.frigate.recording_frame_classification_fallback", True, create=True
        ),
    ):
        mock_frigate.get_recording_clip_with_error = AsyncMock(return_value=(b"clip-bytes", None))
        mock_hqss._extract_snapshot_from_clip = MagicMock(return_value=b"frame-jpeg")

        frame = await processor._load_recording_frame_fallback("evt-rec", "cam1", 1700000000.0)

    assert frame == b"frame-jpeg"
    # window is start-2 .. start+8
    mock_frigate.get_recording_clip_with_error.assert_awaited_once_with("cam1", 1699999998, 1700000008)
    mock_hqss._extract_snapshot_from_clip.assert_called_once_with(b"clip-bytes")


@pytest.mark.asyncio
async def test_recording_frame_fallback_disabled_skips_recording():
    processor = EventProcessor(MagicMock())
    with (
        patch("app.services.event_processor.frigate_client") as mock_frigate,
        patch(
            "app.services.event_processor.settings.frigate.recording_frame_classification_fallback", False, create=True
        ),
    ):
        mock_frigate.get_recording_clip_with_error = AsyncMock()
        frame = await processor._load_recording_frame_fallback("evt-rec", "cam1", 1700000000.0)

    assert frame is None
    mock_frigate.get_recording_clip_with_error.assert_not_awaited()


@pytest.mark.asyncio
async def test_recording_frame_fallback_none_when_recording_not_retained():
    processor = EventProcessor(MagicMock())
    with (
        patch("app.services.event_processor.frigate_client") as mock_frigate,
        patch("app.services.event_processor.high_quality_snapshot_service") as mock_hqss,
        patch(
            "app.services.event_processor.settings.frigate.recording_frame_classification_fallback", True, create=True
        ),
    ):
        mock_frigate.get_recording_clip_with_error = AsyncMock(return_value=(None, "clip_not_retained"))
        mock_hqss._extract_snapshot_from_clip = MagicMock()
        frame = await processor._load_recording_frame_fallback("evt-rec", "cam1", 1700000000.0)

    assert frame is None
    mock_hqss._extract_snapshot_from_clip.assert_not_called()


@pytest.mark.asyncio
async def test_recording_frame_fallback_none_without_camera_or_timestamp():
    processor = EventProcessor(MagicMock())
    with (
        patch("app.services.event_processor.frigate_client") as mock_frigate,
        patch(
            "app.services.event_processor.settings.frigate.recording_frame_classification_fallback", True, create=True
        ),
    ):
        mock_frigate.get_recording_clip_with_error = AsyncMock()
        assert await processor._load_recording_frame_fallback("evt", None, 1700000000.0) is None
        assert await processor._load_recording_frame_fallback("evt", "cam1", None) is None
    mock_frigate.get_recording_clip_with_error.assert_not_awaited()


@pytest.mark.asyncio
async def test_classify_snapshot_falls_back_to_recording_frame_before_drop():
    classifier = MagicMock()
    classifier.classify_async_live = AsyncMock(return_value=[{"label": "Sparrow", "score": 0.95, "index": 1}])
    processor = EventProcessor(classifier)
    event = SimpleNamespace(
        frigate_event="evt-rec-frame",
        camera="cam1",
        start_time_ts=1700000000.0,
        sub_label=None,
        frigate_score=None,
        is_false_positive=False,
        received_at_ts=1700000001.0,
    )

    image_mock = MagicMock()
    image_mock.convert.return_value = image_mock

    with (
        patch("app.services.event_processor.frigate_client") as mock_frigate,
        patch("app.services.event_processor.mqtt_service") as mock_mqtt,
        patch("app.services.event_processor.media_cache") as mock_cache,
        patch("app.services.event_processor.high_quality_snapshot_service") as mock_hqss,
        patch(
            "app.services.event_processor.settings.frigate.recording_frame_classification_fallback", True, create=True
        ),
        patch("app.services.event_processor.Image.open", return_value=image_mock),
        patch("app.services.event_processor.asyncio.sleep", new=AsyncMock()),
    ):
        mock_frigate.get_snapshot_with_error = AsyncMock(return_value=(None, "snapshot_not_found"))
        mock_frigate.get_thumbnail = AsyncMock(return_value=None)
        mock_cache.get_snapshot = AsyncMock(return_value=None)
        mock_frigate.get_recording_clip_with_error = AsyncMock(return_value=(b"clip-bytes", None))
        mock_hqss._extract_snapshot_from_clip = MagicMock(return_value=b"recording-frame")
        mock_mqtt.get_status.return_value = {
            "last_reconnect_reason": None,
            "intentional_reconnect_pending": False,
            "stall_recovery_warning_active": False,
            "topic_last_message_age_seconds": {"frigate": 1.0, "birdnet": 1.0},
            "frigate_topic_stale_seconds": 300.0,
        }

        result = await processor._classify_snapshot(event)

    assert result is not None
    _, snapshot_data, snapshot_source = result
    assert snapshot_data == b"recording-frame"
    assert snapshot_source == "frigate_recording_frame"
    mock_frigate.get_recording_clip_with_error.assert_awaited_once_with("cam1", 1699999998, 1700000008)


def test_record_stage_failure_captures_exception_type_in_context():
    processor = EventProcessor(MagicMock())
    with patch("app.services.event_processor.error_diagnostics_history") as mock_history:
        processor._record_stage_failure("classify_snapshot", "evt-9", "kaboom", error_type="RuntimeError")

    mock_history.record.assert_called_once()
    kwargs = mock_history.record.call_args.kwargs
    assert kwargs["reason_code"] == "stage_failure"
    assert kwargs["severity"] == "critical"
    # error_type/stage are allow-listed for telemetry so the failure is diagnosable in fleet data;
    # the free-text error is kept only for the local Errors view.
    assert kwargs["context"]["error_type"] == "RuntimeError"
    assert kwargs["context"]["stage"] == "classify_snapshot"
    assert kwargs["context"]["error"] == "kaboom"


def test_record_stage_failure_defaults_unknown_exception_type():
    processor = EventProcessor(MagicMock())
    with patch("app.services.event_processor.error_diagnostics_history") as mock_history:
        processor._record_stage_failure("save_and_notify", "evt-10", "boom")

    kwargs = mock_history.record.call_args.kwargs
    assert kwargs["context"]["error_type"] == "UnknownError"


def test_drop_reason_severity_separates_expected_filtering_from_faults():
    """Expected filtering and real faults must not share one counter.

    The Errors page reads these to decide whether the pipeline is healthy, so a
    detection rejected by the confidence threshold must never be indistinguishable
    from a snapshot fetch that failed.
    """
    from app.services.event_processor import drop_reason_severity

    for expected in (
        "filter_low_confidence",
        "filter_below_threshold",
        "filter_blocked_label",
        "filter_abstention_label",
        "filter_invalid_score",
    ):
        assert drop_reason_severity(expected) == "info"

    for fault in (
        "classify_snapshot_unavailable",
        "classify_snapshot_timeout",
        "save_and_notify_failed",
    ):
        assert drop_reason_severity(fault) == "error"

    for warning in (
        "classify_snapshot_overloaded",
        "classifier_empty_results",
        "end_recovery_lookup_failed",
        "update_recovery_lookup_failed",
        "live_event_stale",
        "live_event_coalesced",
        "something_new",
    ):
        assert drop_reason_severity(warning) == "warning"


def test_deliberately_deferred_or_deduplicated_work_is_information_not_a_fault():
    """Work the pipeline holds back on purpose never costs a visit by itself.

    A retry paused by the update cooldown leaves the end event its own recovery, a skipped
    follow-up to a Frigate false positive repeats Frigate's own decision, and nest mode is
    the owner's setting with the earlier visit already saved. Any real loss after these is
    recorded under its own reason.
    """
    from app.services.event_processor import drop_reason_severity

    for held_back in (
        "update_recovery_cooldown",
        "false_positive_tombstone_active",
        "nest_mode_dedupe",
    ):
        assert drop_reason_severity(held_back) == "info"


def test_get_status_reports_expected_and_fault_drops_separately():
    processor = EventProcessor(MagicMock())
    processor._record_drop("evt-1", "filter_low_confidence", label="Sparrow", score=0.12)
    processor._record_drop("evt-2", "filter_low_confidence", label="Rabbit", score=0.2)
    processor._record_drop("evt-3", "filter_blocked_label", label="Mountain Lion")
    processor._record_drop("evt-4", "classifier_empty_results")

    status = processor.get_status()

    assert status["dropped_events"] == 4
    assert status["expected_drops"] == 3
    assert status["fault_drops"] == 1
    assert status["expected_drop_reasons"] == {"filter_low_confidence": 2, "filter_blocked_label": 1}
    assert status["fault_drop_reasons"] == {"classifier_empty_results": 1}


def test_update_recovery_cooldown_leaves_the_pipeline_healthy_and_is_recorded_as_information():
    processor = EventProcessor(MagicMock())
    with patch("app.services.event_processor.error_diagnostics_history") as mock_history:
        processor._record_drop("evt-cooldown", "update_recovery_cooldown", camera="patiocam")

    status = processor.get_status()

    assert status["status"] == "ok"
    assert status["fault_drops"] == 0
    assert status["fault_drop_reasons"] == {}
    assert status["expected_drop_reasons"] == {"update_recovery_cooldown": 1}
    assert mock_history.record.call_args.kwargs["severity"] == "info"
    assert status["recent_outcomes"][-1]["severity"] == "info"


def test_recent_drop_outcomes_carry_their_severity():
    processor = EventProcessor(MagicMock())
    processor._record_drop("evt-1", "filter_low_confidence", label="Rabbit", score=0.2)
    processor._record_drop("evt-2", "classifier_empty_results")
    processor._record_drop("evt-3", "save_and_notify_failed")

    outcomes = processor.get_status()["recent_outcomes"]

    assert [outcome["severity"] for outcome in outcomes] == ["info", "warning", "error"]


def test_expected_filtering_alone_leaves_the_pipeline_healthy():
    """A feeder that filters low-confidence frames is working, not degraded."""
    processor = EventProcessor(MagicMock())
    for index in range(12):
        processor._record_drop(f"evt-{index}", "filter_low_confidence", label="Rabbit", score=0.2)

    status = processor.get_status()

    assert status["status"] == "ok"
    assert status["fault_drops"] == 0
    assert status["expected_drops"] == 12


@pytest.mark.asyncio
async def test_final_nonbird_save_rejection_is_an_expected_drop_without_post_commit_work():
    from app.services.detection_service import NonBirdSaveRejection

    processor = EventProcessor(MagicMock())
    processor.detection_service.save_detection = AsyncMock(return_value=NonBirdSaveRejection())
    processor.detection_service.is_known_nonbird = AsyncMock(
        side_effect=AssertionError("Do not reconstruct a save decision")
    )
    event = SimpleNamespace(
        frigate_event="evt-final-nonbird", camera="birdcam", start_time_ts=1700000000, frigate_score=0.9, sub_label=None
    )
    result = await processor._save_detection(
        event,
        {
            "label": "Sciurus carolinensis",
            "score": 0.99,
            "audio_confirmed": False,
            "audio_species": None,
            "audio_score": None,
        },
        {"weather_data": {}, "audio_match": None},
    )
    assert result is None
    assert processor.get_status()["expected_drop_reasons"]["filter_non_bird"] == 1
    assert processor.get_status()["fault_drop_reasons"] == {}
    processor.detection_service.is_known_nonbird.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("age_seconds, expected", [(20, 900.0), (3600, None)])
async def test_measured_light_is_saved_only_with_an_event_it_was_measured_for(age_seconds, expected):
    """A lux reading is taken when the event is processed, so a replayed backlog gets none (#945)."""
    from datetime import datetime, timedelta, timezone

    processor = EventProcessor(MagicMock())
    processor.detection_service.save_detection = AsyncMock(return_value=(True, True))
    detected = datetime.now(timezone.utc) - timedelta(seconds=age_seconds)
    event = SimpleNamespace(
        frigate_event="evt-lux",
        camera="birdcam",
        start_time_ts=detected.timestamp(),
        detection_dt=detected,
        frigate_score=0.9,
        sub_label=None,
    )

    await processor._save_detection(
        event,
        {"label": "Robin", "score": 0.9, "audio_confirmed": False, "audio_species": None, "audio_score": None},
        {"weather_data": {"temperature": 9.0, "illuminance_lux": 900.0}, "audio_match": None},
    )

    saved = processor.detection_service.save_detection.await_args.kwargs
    assert saved["illuminance_lux"] == expected
    # The weather is unaffected by the age of the event, as before.
    assert saved["temperature"] == 9.0


def _frigate_discarded_event(event_id: str) -> SimpleNamespace:
    return SimpleNamespace(
        frigate_event=event_id,
        camera="greenhousecam",
        start_time_ts=1700000000.0,
        sub_label=None,
        frigate_score=None,
        is_false_positive=False,
        received_at_ts=1700000001.0,
    )


async def _classify_with_frigate_missing_the_snapshot(processor, event, *, recording_frame: bytes | None):
    from structlog.testing import capture_logs

    from app.services.error_diagnostics import ErrorDiagnosticsHistory

    history = ErrorDiagnosticsHistory()
    image_mock = MagicMock()
    image_mock.convert.return_value = image_mock
    with (
        patch("app.services.event_processor.frigate_client") as mock_frigate,
        patch("app.services.event_processor.mqtt_service") as mock_mqtt,
        patch("app.services.event_processor.media_cache") as mock_cache,
        patch("app.services.event_processor.high_quality_snapshot_service") as mock_hqss,
        patch("app.services.event_processor.error_diagnostics_history", history),
        patch(
            "app.services.event_processor.settings.frigate.recording_frame_classification_fallback", True, create=True
        ),
        patch("app.services.event_processor.Image.open", return_value=image_mock),
        patch("app.services.event_processor.asyncio.sleep", new=AsyncMock()),
        capture_logs() as records,
    ):
        mock_frigate.get_snapshot_with_error = AsyncMock(return_value=(None, "snapshot_not_found"))
        mock_frigate.get_thumbnail = AsyncMock(return_value=None)
        mock_cache.get_snapshot = AsyncMock(return_value=None)
        mock_frigate.get_recording_clip_with_error = AsyncMock(
            return_value=(b"clip-bytes", None) if recording_frame else (None, "recording_not_found")
        )
        mock_hqss._extract_snapshot_from_clip = MagicMock(return_value=recording_frame)
        mock_mqtt.get_status.return_value = {
            "last_reconnect_reason": None,
            "intentional_reconnect_pending": False,
            "stall_recovery_warning_active": False,
            "topic_last_message_age_seconds": {"frigate": 1.0, "birdnet": 1.0},
            "frigate_topic_stale_seconds": 300.0,
        }
        result = await processor._classify_snapshot(event)
    return result, records, history


@pytest.mark.asyncio
async def test_a_snapshot_frigate_discarded_is_logged_once_at_info_and_never_reaches_health():
    classifier = MagicMock()
    classifier.classify_async_live = AsyncMock(return_value=[{"label": "Sparrow", "score": 0.95, "index": 1}])
    processor = EventProcessor(classifier)

    result, records, history = await _classify_with_frigate_missing_the_snapshot(
        processor, _frigate_discarded_event("1794988555.071635-1tgeb3"), recording_frame=b"recording-frame"
    )

    assert result is not None and result[2] == "frigate_recording_frame"
    missing = [record for record in records if record.get("reason") == "snapshot_not_found"]
    assert len(missing) == 1
    assert missing[0]["log_level"] == "info"
    assert missing[0]["event_id"] == "1794988555.071635-1tgeb3"
    assert [record for record in records if record.get("log_level") in {"warning", "error", "critical"}] == []
    assert history.snapshot()["total_events"] == 0
    status = processor.get_status()
    assert status["snapshot_not_found_events"] == 1
    assert status["stage_fallbacks"] == {"classify_snapshot": 1}


@pytest.mark.asyncio
async def test_a_snapshot_frigate_discarded_with_no_fallback_left_is_still_reported_lost():
    """Only the expected half is quiet: an event every fallback failed for cost a detection."""
    processor = EventProcessor(MagicMock())

    result, records, _history = await _classify_with_frigate_missing_the_snapshot(
        processor, _frigate_discarded_event("evt-lost"), recording_frame=None
    )

    assert result is None
    assert processor.get_status()["snapshot_not_found_events"] == 1
    with patch("app.services.event_processor.error_diagnostics_history") as mock_history:
        processor._record_drop("evt-lost", "classify_snapshot_unavailable", camera="birdcam")
    assert mock_history.record.call_args.kwargs["severity"] == "error"
    assert mock_history.record.call_args.kwargs["context"]["camera"] == "birdcam"


@pytest.mark.asyncio
async def test_a_slow_snapshot_keeps_its_deadline_during_unrelated_worker_recovery():
    classifier = MagicMock()
    classifier.live_worker_recovery_budget.return_value = 0.5
    processor = EventProcessor(classifier)

    async def fetch_snapshot():
        await asyncio.sleep(0.2)
        return ["late snapshot"]

    ok, _ = await processor._run_stage(
        event_id="slow-snapshot", stage="classify_snapshot", timeout_seconds=0.01, coro=fetch_snapshot()
    )
    assert not ok
    assert processor.get_status()["stage_timeouts"] == {"classify_snapshot": 1}
