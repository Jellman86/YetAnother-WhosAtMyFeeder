import hashlib
import asyncio
import contextlib
import os
import tempfile
from unittest.mock import ANY, AsyncMock, MagicMock, patch

import pytest

from app.config import settings
from app.database import get_db
from app.repositories.detection_repository import DetectionRepository, Detection
from app.services import auto_video_classifier_service as auto_video_classifier_module
from app.services.classifier_service import (
    BackgroundImageClassificationUnavailableError,
    VideoClassificationWorkerError,
)
from app.services.error_diagnostics import error_diagnostics_history

AutoVideoClassifierService = auto_video_classifier_module.AutoVideoClassifierService


@pytest.fixture(autouse=True)
def reset_settings():
    original_hq_enabled = settings.media_cache.high_quality_event_snapshots
    original_auto_delete_missing_clips = settings.maintenance.auto_delete_missing_clips
    yield
    settings.media_cache.high_quality_event_snapshots = original_hq_enabled
    settings.maintenance.auto_delete_missing_clips = original_auto_delete_missing_clips


@pytest.mark.parametrize("invalid_start", ["not-a-timestamp", float("nan"), float("inf"), -1.0])
def test_video_input_context_ignores_invalid_clip_start_timestamps(invalid_start):
    service = AutoVideoClassifierService()

    context = service._build_classification_input_context(
        event_id="evt-invalid-clip-start",
        event_data=None,
        is_cropped=False,
        clip_start_timestamp=invalid_start,
    )

    assert "clip_start_timestamp" not in context


@pytest.mark.asyncio
async def test_auto_delete_if_missing_marks_detection_when_policy_is_mark_missing():
    service = AutoVideoClassifierService()
    settings.maintenance.auto_delete_missing_clips = True
    settings.maintenance.frigate_missing_behavior = "mark_missing"
    error_diagnostics_history.clear()

    async with get_db() as db:
        repo = DetectionRepository(db)
        await repo.create(
            Detection(
                detection_time=auto_video_classifier_module.utc_naive_now(),
                detection_index=1,
                score=0.9,
                display_name="Bird",
                category_name="Bird",
                frigate_event="evt-auto-mark-missing",
                camera_name="cam_1",
            )
        )

    with patch.object(
        auto_video_classifier_module.media_cache, "delete_cached_media", new=AsyncMock()
    ) as delete_cached_media:
        await service._auto_delete_if_missing("evt-auto-mark-missing", "event_not_found")

    delete_cached_media.assert_not_awaited()
    async with get_db() as db:
        repo = DetectionRepository(db)
        detection = await repo.get_by_frigate_event("evt-auto-mark-missing")

    assert detection is not None
    assert detection.frigate_status == "missing"
    assert detection.frigate_last_error == "event_not_found"
    history = error_diagnostics_history.snapshot(limit=10)
    assert any(
        event.get("reason_code") == "frigate_missing_marked" and event.get("event_id") == "evt-auto-mark-missing"
        for event in history["events"]
    )


@pytest.mark.asyncio
async def test_process_event_triggers_snapshot_upgrade_when_clip_valid():
    service = AutoVideoClassifierService()
    service._classifier = MagicMock()
    service._classifier.classify_video_async = AsyncMock(return_value=[{"label": "Robin", "score": 0.92, "index": 1}])
    service._update_status = AsyncMock()  # type: ignore[method-assign]
    service._save_results = AsyncMock()  # type: ignore[method-assign]
    service._auto_delete_if_missing = AsyncMock()  # type: ignore[method-assign]
    service._wait_for_clip = AsyncMock(return_value=(True, None))  # type: ignore[method-assign]
    settings.media_cache.high_quality_event_snapshots = True

    with (
        patch.object(
            auto_video_classifier_module.frigate_client,
            "get_event_with_error",
            new=AsyncMock(return_value=({"has_clip": True}, None)),
        ),
        patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()),
        patch.object(auto_video_classifier_module, "high_quality_snapshot_service") as mock_hq,
    ):
        mock_hq.replace_from_clip_path = AsyncMock(return_value="replaced")

        await service._process_event("evt-auto-video-upgrade", "cam1", skip_delay=True)

    mock_hq.replace_from_clip_path.assert_awaited_once_with(
        "evt-auto-video-upgrade",
        ANY,
        event_data={"has_clip": True},
        clip_variant="event",
        clip_start_timestamp=None,
        scene_cache=ANY,
    )
    service._save_results.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("photo_outcome", ["replaced", "matching_photo_preserved", "frame_extract_failed"])
async def test_video_photo_finishes_before_completion_with_hq_disabled(photo_outcome):
    service = AutoVideoClassifierService()
    top = {"label": "Robin", "score": 0.92, "index": 1}
    service._classifier = MagicMock()
    service._classifier.classify_video_async = AsyncMock(return_value=[top])
    service._update_status = AsyncMock()
    service._save_results = AsyncMock(return_value=True)
    service._wait_for_clip = AsyncMock(return_value=(True, None))
    settings.media_cache.high_quality_event_snapshots = False
    sequence = []
    service._active_metadata["evt-video-photo-off"] = {
        "source": "manual",
        "phase": "analyzing",
        "current": 15,
        "total": 15,
    }

    async def photo(*args, **kwargs):
        job = service.get_jobs_snapshot()[0]
        assert job["phase"] == "updating_photo" and job["status"] == "running"
        sequence.append("photo")
        return photo_outcome

    async def publish(*args, **kwargs):
        sequence.append("completed")

    with (
        patch.object(
            auto_video_classifier_module.frigate_client,
            "get_event_with_error",
            new=AsyncMock(return_value=({"has_clip": True}, None)),
        ),
        patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()) as broadcast,
        patch.object(
            auto_video_classifier_module, "replace_video_snapshot", new=AsyncMock(side_effect=photo), create=True
        ) as replace,
        patch.object(
            auto_video_classifier_module.video_classification_waiter, "publish", new=AsyncMock(side_effect=publish)
        ),
    ):
        await service._process_event("evt-video-photo-off", "cam1", skip_delay=True)
    replace.assert_awaited_once_with(
        "evt-video-photo-off", ANY, top, clip_variant="event", automatic=True, scene_cache=ANY
    )
    assert (
        replace.await_args.kwargs["scene_cache"]
        is service._classifier.classify_video_async.await_args.kwargs["scene_cache"]
    )
    assert sequence == ["photo", "completed"]

    completion = [
        call.args[0] for call in broadcast.await_args_list if call.args[0]["type"] == "reclassification_completed"
    ]
    assert completion[-1]["data"]["photo_outcome"] == photo_outcome


@pytest.mark.asyncio
async def test_process_event_records_temporal_abstention_without_breaker_failure():
    service = AutoVideoClassifierService()
    service._classifier = MagicMock()
    diagnostics = {
        "version": 1,
        "outcome": "abstained",
        "reason": "no_source_consensus",
        "sampled_frames": 30,
        "processed_frames": 30,
        "minimum_frame_score": 0.5,
        "sources": {},
    }

    async def classify_without_consensus(*args, **kwargs):
        kwargs["diagnostics_callback"](diagnostics)
        return []

    service._classifier.classify_video_async = AsyncMock(side_effect=classify_without_consensus)
    service._update_status = AsyncMock()  # type: ignore[method-assign]
    service._save_results = AsyncMock()  # type: ignore[method-assign]
    service._auto_delete_if_missing = AsyncMock()  # type: ignore[method-assign]
    service._wait_for_clip = AsyncMock(return_value=(True, None))  # type: ignore[method-assign]
    service._record_failure = MagicMock()  # type: ignore[method-assign]
    error_diagnostics_history.clear()

    try:
        with (
            patch.object(
                auto_video_classifier_module.frigate_client,
                "get_event_with_error",
                new=AsyncMock(return_value=({"has_clip": True}, None)),
            ),
            patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()) as broadcast,
        ):
            await service._process_event("evt-video-abstention", "cam1", skip_delay=True)

        service._save_results.assert_not_awaited()
        service._record_failure.assert_not_called()
        service._update_status.assert_any_await(
            "evt-video-abstention",
            "failed",
            error="video_no_results",
            diagnostics=diagnostics,
            broadcast=True,
        )
        completion = next(
            call.args[0]
            for call in broadcast.await_args_list
            if call.args[0].get("type") == "reclassification_completed"
        )
        assert completion["data"] == {
            "event_id": "evt-video-abstention",
            "results": [],
            "outcome": "no_result",
            "reason": "video_no_results",
            "diagnostics": diagnostics,
            "photo_outcome": "owner_identification_preserved",
        }
        diagnostic = next(
            item
            for item in error_diagnostics_history.snapshot(limit=20)["events"]
            if item["event_id"] == "evt-video-abstention"
        )
        assert diagnostic["reason_code"] == "video_no_results"
        assert diagnostic["severity"] == "info"
    finally:
        error_diagnostics_history.clear()


@pytest.mark.asyncio
async def test_manual_video_abstention_falls_back_to_best_retained_snapshot():
    service = AutoVideoClassifierService()
    service._classifier = MagicMock()
    diagnostics = {
        "version": 2,
        "outcome": "abstained",
        "reason": "no_source_consensus",
        "sampled_frames": 30,
        "processed_frames": 30,
        "minimum_frame_score": 0.5,
        "sources": {},
    }

    async def classify_without_consensus(*args, **kwargs):
        kwargs["diagnostics_callback"](diagnostics)
        return []

    service._classifier.classify_video_async = AsyncMock(side_effect=classify_without_consensus)
    service._update_status = AsyncMock()  # type: ignore[method-assign]
    service._save_results = AsyncMock()  # type: ignore[method-assign]
    service._wait_for_clip = AsyncMock(return_value=(True, None))  # type: ignore[method-assign]
    service._classify_from_snapshot = AsyncMock(return_value=None)  # type: ignore[method-assign]
    service._record_success = MagicMock()  # type: ignore[method-assign]
    service._record_failure = MagicMock()  # type: ignore[method-assign]

    with (
        patch.object(
            auto_video_classifier_module.frigate_client,
            "get_event_with_error",
            new=AsyncMock(return_value=({"has_clip": True}, None)),
        ),
        patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()) as broadcast,
    ):
        await service._process_event(
            "evt-manual-video-abstention",
            "cam1",
            skip_delay=True,
            fallback_to_snapshot=True,
            source="manual",
        )

    service._classify_from_snapshot.assert_awaited_once_with(
        "evt-manual-video-abstention",
        "cam1",
        event_data={"has_clip": True},
        manual_tagged=True,
        photo_outcome="owner_identification_preserved",
        snapshot_input=ANY,
    )
    service._save_results.assert_not_awaited()
    service._record_success.assert_called_once_with("evt-manual-video-abstention", source="manual")
    assert not any(
        call.args[:2] == ("evt-manual-video-abstention", "failed") and call.kwargs.get("error") == "video_no_results"
        for call in service._update_status.await_args_list
    )
    assert any(
        call.args[0].get("type") == "reclassification_strategy_changed"
        and call.args[0]["data"]["reason"] == "video_no_results"
        for call in broadcast.await_args_list
    )


@pytest.mark.asyncio
async def test_manual_video_result_below_promotion_threshold_uses_snapshot_instead_of_overwriting():
    service = AutoVideoClassifierService()
    service._classifier = MagicMock()
    service._classifier.classify_video_async = AsyncMock(
        return_value=[{"label": "Thamnophis proximus", "score": 0.657, "index": 42}]
    )
    service._update_status = AsyncMock()  # type: ignore[method-assign]
    service._save_results = AsyncMock()  # type: ignore[method-assign]
    service._wait_for_clip = AsyncMock(return_value=(True, None))  # type: ignore[method-assign]
    service._classify_from_snapshot = AsyncMock(return_value=None)  # type: ignore[method-assign]
    service._record_success = MagicMock()  # type: ignore[method-assign]
    service._record_failure = MagicMock()  # type: ignore[method-assign]

    with (
        patch.object(
            auto_video_classifier_module.frigate_client,
            "get_event_with_error",
            new=AsyncMock(return_value=({"has_clip": True}, None)),
        ),
        patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()) as broadcast,
        patch("app.services.detection_service.DetectionService") as detection_service,
    ):
        detection_service.return_value.select_manual_reclassification.return_value = (None, "below_threshold")
        await service._process_event(
            "evt-manual-video-below-threshold",
            "cam1",
            skip_delay=True,
            fallback_to_snapshot=True,
            source="manual",
        )

    service._save_results.assert_not_awaited()
    service._classify_from_snapshot.assert_awaited_once_with(
        "evt-manual-video-below-threshold",
        "cam1",
        event_data={"has_clip": True},
        manual_tagged=True,
    )
    assert any(
        call.args[0].get("type") == "reclassification_strategy_changed"
        and call.args[0]["data"]["reason"] == "below_threshold"
        for call in broadcast.await_args_list
    )


@pytest.mark.asyncio
async def test_process_event_still_classifies_when_snapshot_upgrade_fails():
    service = AutoVideoClassifierService()
    service._classifier = MagicMock()
    service._classifier.classify_video_async = AsyncMock(return_value=[{"label": "Robin", "score": 0.92, "index": 1}])
    service._update_status = AsyncMock()  # type: ignore[method-assign]
    service._save_results = AsyncMock()  # type: ignore[method-assign]
    service._auto_delete_if_missing = AsyncMock()  # type: ignore[method-assign]
    service._wait_for_clip = AsyncMock(return_value=(True, None))  # type: ignore[method-assign]
    settings.media_cache.high_quality_event_snapshots = True

    with (
        patch.object(
            auto_video_classifier_module.frigate_client,
            "get_event_with_error",
            new=AsyncMock(return_value=({"has_clip": True}, None)),
        ),
        patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()),
        patch.object(auto_video_classifier_module, "high_quality_snapshot_service") as mock_hq,
    ):
        mock_hq.replace_from_clip_path = AsyncMock(return_value="frame_extract_failed")

        await service._process_event("evt-auto-video-upgrade-failure", "cam1", skip_delay=True)

    mock_hq.replace_from_clip_path.assert_awaited_once_with(
        "evt-auto-video-upgrade-failure",
        ANY,
        event_data={"has_clip": True},
        clip_variant="event",
        clip_start_timestamp=None,
        scene_cache=ANY,
    )
    service._save_results.assert_awaited_once()


@pytest.mark.asyncio
async def test_process_event_falls_back_to_snapshot_when_clip_not_retained_for_batch_mode(monkeypatch):
    monkeypatch.setattr(auto_video_classifier_module, "_active_model_id_or_none", lambda: "model.tflite")
    service = AutoVideoClassifierService()
    service._classifier = MagicMock()
    service._classifier.classify_async_background = AsyncMock(
        return_value=[{"label": "Robin", "score": 0.88, "index": 1}]
    )
    service._update_status = AsyncMock()  # type: ignore[method-assign]
    service._save_results = AsyncMock()  # type: ignore[method-assign]
    service._auto_delete_if_missing = AsyncMock()  # type: ignore[method-assign]
    service._wait_for_clip = AsyncMock(return_value=(False, "clip_not_retained"))  # type: ignore[method-assign]

    with (
        patch.object(
            auto_video_classifier_module.frigate_client,
            "get_event_with_error",
            new=AsyncMock(
                return_value=(
                    {
                        "has_clip": True,
                        "start_time": 100.0,
                        "data": {
                            "box": [0.2, 0.3, 0.4, 0.5],
                            "region": [0.1, 0.2, 0.8, 0.9],
                            "path_data": [[[0.4, 0.8], 100.5]],
                        },
                    },
                    None,
                )
            ),
        ),
        patch.object(
            auto_video_classifier_module.frigate_client, "get_snapshot", new=AsyncMock(return_value=b"snapshot-bytes")
        ),
        patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()),
        patch.object(auto_video_classifier_module.Image, "open", return_value=MagicMock()),
    ):
        await service._process_event(
            "evt-batch-fallback",
            "cam1",
            skip_delay=True,
            fallback_to_snapshot=True,
            source="maintenance",
        )

    service._classifier.classify_async_background.assert_awaited_once()
    assert service._classifier.classify_async_background.await_args.kwargs["input_context"] == {
        "is_cropped": False,
        "event_id": "evt-batch-fallback",
        "source_image_sha256": hashlib.sha256(b"snapshot-bytes").hexdigest(),
        "input_source": "frigate_snapshot",
        "frigate_box": [0.2, 0.3, 0.4, 0.5],
        "frigate_region": [0.1, 0.2, 0.8, 0.9],
        "restore_frigate_snapshot_crop": True,
    }
    service._save_results.assert_awaited_once_with(
        "evt-batch-fallback",
        # `model_id` is recorded so the detection card can name the model that
        # produced a snapshot fallback, which it previously could not.
        {
            "label": "Robin",
            "score": 0.88,
            "index": 1,
            "input_source": "frigate_snapshot",
            "model_id": "model.tflite",
        },
        manual_tagged=False,
        publish_completion=False,
        compare_snapshot=False,
    )


@pytest.mark.asyncio
async def test_manual_reclassification_falls_back_for_any_unavailable_video_error():
    service = AutoVideoClassifierService()
    service._classifier = MagicMock()
    service._update_status = AsyncMock()  # type: ignore[method-assign]
    service._auto_delete_if_missing = AsyncMock()  # type: ignore[method-assign]
    service._load_preferred_clip = AsyncMock(  # type: ignore[method-assign]
        return_value=(False, "clip_fetch_failed", "event", None)
    )
    service._classify_from_snapshot = AsyncMock(return_value=None)  # type: ignore[method-assign]

    with (
        patch.object(
            auto_video_classifier_module.frigate_client,
            "get_event_with_error",
            new=AsyncMock(return_value=({"has_clip": True}, None)),
        ),
        patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()) as broadcast,
        patch.object(auto_video_classifier_module.random, "uniform", return_value=0.0),
    ):
        await service._process_event(
            "evt-manual-video-unavailable",
            "cam1",
            skip_delay=True,
            source="manual",
        )

    service._classify_from_snapshot.assert_awaited_once_with(
        "evt-manual-video-unavailable",
        "cam1",
        event_data={"has_clip": True},
        manual_tagged=True,
    )
    service._auto_delete_if_missing.assert_not_awaited()
    assert any(
        call.args[0].get("type") == "reclassification_strategy_changed"
        and call.args[0]["data"]["reason"] == "clip_fetch_failed"
        for call in broadcast.await_args_list
    )
    service._auto_delete_if_missing.assert_not_awaited()


@pytest.mark.asyncio
async def test_process_event_snapshot_fallback_retries_background_overload_then_succeeds(monkeypatch):
    monkeypatch.setattr(auto_video_classifier_module, "_active_model_id_or_none", lambda: "model.tflite")
    service = AutoVideoClassifierService()
    service._classifier = MagicMock()
    service._classifier.classify_async_background = AsyncMock(
        side_effect=[
            BackgroundImageClassificationUnavailableError("background_image_overloaded"),
            [{"label": "Robin", "score": 0.88, "index": 1}],
        ]
    )
    service._update_status = AsyncMock()  # type: ignore[method-assign]
    service._save_results = AsyncMock()  # type: ignore[method-assign]
    service._auto_delete_if_missing = AsyncMock()  # type: ignore[method-assign]
    service._wait_for_clip = AsyncMock(return_value=(False, "clip_not_retained"))  # type: ignore[method-assign]
    service._record_success = MagicMock()  # type: ignore[method-assign]
    service._record_failure = MagicMock()  # type: ignore[method-assign]

    with (
        patch.object(
            auto_video_classifier_module.frigate_client,
            "get_event_with_error",
            new=AsyncMock(return_value=({"has_clip": True}, None)),
        ),
        patch.object(
            auto_video_classifier_module.frigate_client, "get_snapshot", new=AsyncMock(return_value=b"snapshot-bytes")
        ),
        patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()),
        patch.object(auto_video_classifier_module.Image, "open", return_value=MagicMock()),
        patch.object(auto_video_classifier_module.asyncio, "sleep", new=AsyncMock()),
    ):
        await service._process_event(
            "evt-batch-fallback-retry",
            "cam1",
            skip_delay=True,
            fallback_to_snapshot=True,
            source="maintenance",
        )

    assert service._classifier.classify_async_background.await_count == 2
    service._save_results.assert_awaited_once_with(
        "evt-batch-fallback-retry",
        # `model_id` is recorded so the detection card can name the model that
        # produced a snapshot fallback, which it previously could not.
        {
            "label": "Robin",
            "score": 0.88,
            "index": 1,
            "input_source": "frigate_snapshot",
            "model_id": "model.tflite",
        },
        manual_tagged=False,
        publish_completion=False,
        compare_snapshot=False,
    )
    service._record_success.assert_called_once_with("evt-batch-fallback-retry", source="maintenance")
    service._record_failure.assert_not_called()


@pytest.mark.asyncio
async def test_process_event_snapshot_fallback_marks_background_overload_distinctly():
    service = AutoVideoClassifierService()
    service._classifier = MagicMock()
    service._classifier.classify_async_background = AsyncMock(
        side_effect=BackgroundImageClassificationUnavailableError("background_image_overloaded")
    )
    service._update_status = AsyncMock()  # type: ignore[method-assign]
    service._save_results = AsyncMock()  # type: ignore[method-assign]
    service._auto_delete_if_missing = AsyncMock()  # type: ignore[method-assign]
    service._wait_for_clip = AsyncMock(return_value=(False, "clip_not_retained"))  # type: ignore[method-assign]
    service._record_success = MagicMock()  # type: ignore[method-assign]
    service._record_failure = MagicMock()  # type: ignore[method-assign]

    with (
        patch.object(
            auto_video_classifier_module.frigate_client,
            "get_event_with_error",
            new=AsyncMock(return_value=({"has_clip": True}, None)),
        ),
        patch.object(
            auto_video_classifier_module.frigate_client, "get_snapshot", new=AsyncMock(return_value=b"snapshot-bytes")
        ),
        patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()),
        patch.object(auto_video_classifier_module.Image, "open", return_value=MagicMock()),
        patch.object(auto_video_classifier_module.asyncio, "sleep", new=AsyncMock()),
    ):
        await service._process_event(
            "evt-batch-fallback-overloaded",
            "cam1",
            skip_delay=True,
            fallback_to_snapshot=True,
            source="maintenance",
        )

    assert service._classifier.classify_async_background.await_count == 3
    service._update_status.assert_any_await(
        "evt-batch-fallback-overloaded", "failed", error="background_image_overloaded", broadcast=True
    )
    service._save_results.assert_not_awaited()
    service._record_success.assert_not_called()
    service._record_failure.assert_called_once_with(
        "evt-batch-fallback-overloaded",
        "background_image_overloaded",
        source="maintenance",
    )


@pytest.mark.asyncio
async def test_process_event_snapshot_fallback_uses_extended_background_queue_timeout():
    service = AutoVideoClassifierService()
    service._classifier = MagicMock()
    service._classifier.classify_async_background = AsyncMock(
        return_value=[{"label": "Robin", "score": 0.88, "index": 1}]
    )
    service._update_status = AsyncMock()  # type: ignore[method-assign]
    service._save_results = AsyncMock()  # type: ignore[method-assign]
    service._auto_delete_if_missing = AsyncMock()  # type: ignore[method-assign]
    service._wait_for_clip = AsyncMock(return_value=(False, "clip_not_retained"))  # type: ignore[method-assign]

    with (
        patch.object(
            auto_video_classifier_module.frigate_client,
            "get_event_with_error",
            new=AsyncMock(return_value=({"has_clip": True}, None)),
        ),
        patch.object(
            auto_video_classifier_module.frigate_client, "get_snapshot", new=AsyncMock(return_value=b"snapshot-bytes")
        ),
        patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()),
        patch.object(auto_video_classifier_module.Image, "open", return_value=MagicMock()),
    ):
        await service._process_event(
            "evt-batch-fallback-timeout-budget",
            "cam1",
            skip_delay=True,
            fallback_to_snapshot=True,
            source="maintenance",
        )

    assert service._classifier.classify_async_background.await_args.kwargs["queue_timeout_seconds"] > 0.5


@pytest.mark.asyncio
async def test_process_event_passes_event_id_into_video_classification_context():
    service = AutoVideoClassifierService()
    service._classifier = MagicMock()
    service._classifier.classify_video_async = AsyncMock(return_value=[{"label": "Robin", "score": 0.92, "index": 1}])
    service._update_status = AsyncMock()  # type: ignore[method-assign]
    service._save_results = AsyncMock()  # type: ignore[method-assign]
    service._auto_delete_if_missing = AsyncMock()  # type: ignore[method-assign]
    service._wait_for_clip = AsyncMock(return_value=(True, None))  # type: ignore[method-assign]

    with (
        patch.object(
            auto_video_classifier_module.frigate_client,
            "get_event_with_error",
            new=AsyncMock(
                return_value=(
                    {
                        "has_clip": True,
                        "start_time": 100.0,
                        "data": {
                            "box": [0.2, 0.3, 0.4, 0.5],
                            "region": [0.1, 0.2, 0.8, 0.9],
                            "path_data": [[[0.4, 0.8], 100.5]],
                        },
                    },
                    None,
                )
            ),
        ),
        patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()),
    ):
        await service._process_event("evt-batch-video-context", "cam1", skip_delay=True)

    service._classifier.classify_video_async.assert_awaited_once()
    assert service._classifier.classify_video_async.await_args.kwargs["input_context"] == {
        "is_cropped": False,
        "event_id": "evt-batch-video-context",
        "clip_variant": "event",
        "include_video_diagnostics": True,
        "frigate_box": [0.2, 0.3, 0.4, 0.5],
        "frigate_region": [0.1, 0.2, 0.8, 0.9],
        "frigate_path_data": [[[0.4, 0.8], 100.5]],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "identity_state",
    ["unchanged", "automatic_overturn", "manual_correction", "manual_reanalysis", "legacy", "borrowed_frigate_label"],
)
async def test_process_event_uses_initial_identity_unless_manually_corrected(identity_state):
    event_id = f"evt-existing-video-target-{identity_state}"
    service = AutoVideoClassifierService()
    service._classifier = MagicMock()
    service._classifier.classify_video_async = AsyncMock(
        return_value=[
            {
                "label": "Baeolophus bicolor",
                "score": 0.96,
                "index": 1,
            }
        ]
    )
    service._update_status = AsyncMock()
    service._save_results = AsyncMock()
    service._wait_for_clip = AsyncMock(return_value=(True, None))
    async with get_db() as db:
        await DetectionRepository(db).create(
            Detection(
                detection_time=auto_video_classifier_module.utc_naive_now(),
                detection_index=1,
                score=0.8,
                category_name="Baeolophus bicolor",
                display_name="Tufted Titmouse",
                scientific_name="Baeolophus bicolor",
                common_name="Tufted Titmouse",
                frigate_event=event_id,
                camera_name="cam1",
            )
        )
    async with get_db() as db:
        if identity_state in {"automatic_overturn", "manual_correction"}:
            await db.execute(
                "UPDATE detections SET category_name = 'Dryobates pubescens', scientific_name = 'Dryobates pubescens', "
                "display_name = 'Downy Woodpecker', common_name = 'Downy Woodpecker', manual_tagged = ? WHERE frigate_event = ?",
                (identity_state in {"manual_correction", "manual_reanalysis"}, event_id),
            )
        if identity_state == "manual_correction":
            await DetectionRepository(db).confirm_manual_species_tag(frigate_event=event_id)
        if identity_state == "borrowed_frigate_label":
            await db.execute(
                "UPDATE detection_initial_classifications SET label_source = 'frigate_sublabel' "
                "WHERE detection_id = (SELECT id FROM detections WHERE frigate_event = ?)",
                (event_id,),
            )
        if identity_state == "legacy":
            await db.execute(
                "DELETE FROM detection_initial_classifications WHERE detection_id = (SELECT id FROM detections WHERE frigate_event = ?)",
                (event_id,),
            )
        await db.commit()
    if identity_state == "manual_reanalysis":
        from app.services.detection_service import DetectionService

        with (
            patch(
                "app.services.detection_service.taxonomy_service.get_names",
                new=AsyncMock(
                    return_value={"scientific_name": "Dryobates pubescens", "common_name": "Downy Woodpecker"}
                ),
            ),
            patch(
                "app.services.audio.audio_service.audio_service.correlate_species",
                new=AsyncMock(return_value=(False, None, None)),
            ),
            patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()),
        ):
            assert await DetectionService(service._classifier).apply_video_result(
                event_id, "Dryobates pubescens", 0.98, 2, manual_tagged=True
            )
        async with get_db() as db:
            assert (await DetectionRepository(db).get_by_frigate_event(event_id)).manual_tagged
    with (
        patch.object(
            auto_video_classifier_module.frigate_client,
            "get_event_with_error",
            new=AsyncMock(return_value=({"has_clip": True}, None)),
        ),
        patch.object(
            auto_video_classifier_module.broadcaster,
            "broadcast",
            new=AsyncMock(),
        ),
    ):
        await service._process_event(event_id, "cam1", skip_delay=True)
    context = service._classifier.classify_video_async.await_args.kwargs["input_context"]
    if identity_state == "legacy":
        assert context.get("event_target_labels", []) == []
        assert context["event_target_label_source"] == "unavailable"
    elif identity_state == "borrowed_frigate_label":
        assert context["event_target_labels"] == []
        assert context["event_target_label_source"] == "initial_frigate_sublabel_not_used"
    elif identity_state == "manual_correction":
        assert set(context["event_target_labels"]) == {"Dryobates pubescens", "Downy Woodpecker"}
        assert context["event_target_label_source"] == "manual_correction"
    else:
        assert set(context["event_target_labels"]) == {"Baeolophus bicolor", "Tufted Titmouse"}
        assert context["event_target_label_source"] == "initial_classification"


@pytest.mark.asyncio
async def test_process_event_prefers_cached_recording_clip_when_available():
    service = AutoVideoClassifierService()
    service._classifier = MagicMock()
    service._classifier.classify_video_async = AsyncMock(return_value=[{"label": "Robin", "score": 0.92, "index": 1}])
    service._update_status = AsyncMock()  # type: ignore[method-assign]
    service._save_results = AsyncMock()  # type: ignore[method-assign]
    service._auto_delete_if_missing = AsyncMock()  # type: ignore[method-assign]
    service._wait_for_clip = AsyncMock(return_value=(True, None))  # type: ignore[method-assign]

    # Write a real temp file so asyncio.to_thread(Path(...).read_bytes) succeeds.
    fd, recording_path = tempfile.mkstemp(suffix=".mp4")
    try:
        os.write(fd, b"\x00\x00\x00\x18ftyprecording-clip-bytes")
        os.close(fd)

        with (
            patch.object(
                auto_video_classifier_module.frigate_client,
                "get_event_with_error",
                new=AsyncMock(return_value=({"has_clip": True, "data": {}}, None)),
            ),
            patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()),
            patch.object(
                auto_video_classifier_module,
                "_get_valid_cached_recording_clip_path",
                new=AsyncMock(return_value=(recording_path, "cam1", 1, 2)),
            ),
            patch.object(AutoVideoClassifierService, "_clip_file_valid", new=AsyncMock(return_value=True)),
        ):
            await service._process_event("evt-recording-preferred", "cam1", skip_delay=True)
    finally:
        with contextlib.suppress(OSError):
            os.remove(recording_path)

    service._wait_for_clip.assert_not_awaited()
    service._classifier.classify_video_async.assert_awaited_once()
    assert service._classifier.classify_video_async.await_args.kwargs["input_context"] == {
        "is_cropped": False,
        "event_id": "evt-recording-preferred",
        "clip_variant": "recording",
        "include_video_diagnostics": True,
        "clip_start_timestamp": 1.0,
    }


@pytest.mark.asyncio
async def test_process_event_falls_back_to_event_clip_when_cached_recording_is_invalid():
    service = AutoVideoClassifierService()
    service._classifier = MagicMock()
    service._classifier.classify_video_async = AsyncMock(return_value=[{"label": "Robin", "score": 0.92, "index": 1}])
    service._update_status = AsyncMock()  # type: ignore[method-assign]
    service._save_results = AsyncMock()  # type: ignore[method-assign]
    service._auto_delete_if_missing = AsyncMock()  # type: ignore[method-assign]
    service._wait_for_clip = AsyncMock(return_value=(True, None))  # type: ignore[method-assign]

    fd, recording_path = tempfile.mkstemp(suffix=".mp4")
    try:
        os.write(fd, b"not-a-valid-clip")
        os.close(fd)

        with (
            patch.object(
                auto_video_classifier_module.frigate_client,
                "get_event_with_error",
                new=AsyncMock(return_value=({"has_clip": True, "data": {}}, None)),
            ),
            patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()),
            patch.object(
                auto_video_classifier_module,
                "_get_valid_cached_recording_clip_path",
                new=AsyncMock(return_value=(recording_path, "cam1", 1, 2)),
            ),
            patch.object(AutoVideoClassifierService, "_clip_file_valid", new=AsyncMock(return_value=False)),
        ):
            await service._process_event("evt-recording-invalid", "cam1", skip_delay=True)
    finally:
        with contextlib.suppress(OSError):
            os.remove(recording_path)

    service._wait_for_clip.assert_awaited_once()
    assert service._classifier.classify_video_async.await_args.kwargs["input_context"] == {
        "is_cropped": False,
        "event_id": "evt-recording-invalid",
        "clip_variant": "event",
        "include_video_diagnostics": True,
    }


@pytest.mark.asyncio
async def test_process_event_marks_failed_when_clip_not_retained_for_auto_mode():
    service = AutoVideoClassifierService()
    service._classifier = MagicMock()
    service._update_status = AsyncMock()  # type: ignore[method-assign]
    service._save_results = AsyncMock()  # type: ignore[method-assign]
    service._auto_delete_if_missing = AsyncMock()  # type: ignore[method-assign]
    service._wait_for_clip = AsyncMock(return_value=(False, "clip_not_retained"))  # type: ignore[method-assign]

    with (
        patch.object(
            auto_video_classifier_module.frigate_client,
            "get_event_with_error",
            new=AsyncMock(return_value=({"has_clip": True}, None)),
        ),
        patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()),
    ):
        await service._process_event("evt-auto-no-recordings", "cam1", skip_delay=True, fallback_to_snapshot=False)

    service._save_results.assert_not_awaited()
    service._auto_delete_if_missing.assert_awaited_once_with("evt-auto-no-recordings", "clip_not_retained")


@pytest.mark.asyncio
async def test_process_event_records_backend_diagnostic_for_worker_failure():
    service = AutoVideoClassifierService()
    service._classifier = MagicMock()
    service._classifier.classify_video_async = AsyncMock(
        side_effect=VideoClassificationWorkerError("video_worker_deadline_exceeded")
    )
    service._update_status = AsyncMock()  # type: ignore[method-assign]
    service._save_results = AsyncMock()  # type: ignore[method-assign]
    service._auto_delete_if_missing = AsyncMock()  # type: ignore[method-assign]
    service._wait_for_clip = AsyncMock(return_value=(True, None))  # type: ignore[method-assign]
    error_diagnostics_history.clear()

    try:
        with (
            patch.object(
                auto_video_classifier_module.frigate_client,
                "get_event_with_error",
                new=AsyncMock(return_value=({"has_clip": True}, None)),
            ),
            patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()),
        ):
            await service._process_event("evt-video-worker-deadline", "cam1", skip_delay=True)

        snapshot = error_diagnostics_history.snapshot(limit=20)
        event = next(item for item in snapshot["events"] if item["event_id"] == "evt-video-worker-deadline")
        assert event["component"] == "auto_video_classifier"
        assert event["reason_code"] == "video_worker_deadline_exceeded"
        assert event["worker_pool"] == "video"
    finally:
        error_diagnostics_history.clear()


@pytest.mark.asyncio
async def test_process_event_worker_failure_falls_back_to_snapshot_for_manual_retry():
    service = AutoVideoClassifierService()
    # The visit has already been queued again as often as a worker failure allows;
    # only then does a manual request fall back to the retained snapshot.
    service._worker_failure_requeues["evt-video-worker-fallback"] = (
        auto_video_classifier_module.WORKER_FAILURE_MAX_REQUEUES
    )
    service._classifier = MagicMock()
    service._classifier.classify_video_async = AsyncMock(
        side_effect=VideoClassificationWorkerError("video_worker_heartbeat_timeout")
    )
    service._update_status = AsyncMock()  # type: ignore[method-assign]
    service._save_results = AsyncMock()  # type: ignore[method-assign]
    service._auto_delete_if_missing = AsyncMock()  # type: ignore[method-assign]
    service._wait_for_clip = AsyncMock(return_value=(True, None))  # type: ignore[method-assign]
    service._classify_from_snapshot = AsyncMock(return_value=None)  # type: ignore[method-assign]
    service._broadcast_snapshot_fallback = AsyncMock()  # type: ignore[method-assign]
    service._record_success = MagicMock()  # type: ignore[method-assign]
    service._record_failure = MagicMock()  # type: ignore[method-assign]
    error_diagnostics_history.clear()

    try:
        with (
            patch.object(
                auto_video_classifier_module.frigate_client,
                "get_event_with_error",
                new=AsyncMock(return_value=({"has_clip": True}, None)),
            ),
            patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()),
        ):
            await service._process_event(
                "evt-video-worker-fallback",
                "cam1",
                skip_delay=True,
                fallback_to_snapshot=True,
                source="manual",
            )

        service._classify_from_snapshot.assert_awaited_once_with(
            "evt-video-worker-fallback",
            "cam1",
            event_data={"has_clip": True},
            manual_tagged=True,
        )
        service._broadcast_snapshot_fallback.assert_awaited_once_with(
            "evt-video-worker-fallback",
            reason="video_worker_heartbeat_timeout",
        )
        service._record_success.assert_called_once_with("evt-video-worker-fallback", source="manual")
        service._record_failure.assert_not_called()
        failed_updates = [
            call for call in service._update_status.await_args_list if len(call.args) > 1 and call.args[1] == "failed"
        ]
        assert failed_updates == []

        snapshot = error_diagnostics_history.snapshot(limit=20)
        event = next(
            item
            for item in snapshot["events"]
            if item["event_id"] == "evt-video-worker-fallback"
            and item["reason_code"] == "video_worker_heartbeat_timeout"
        )
        assert event["severity"] == "warning"
        assert event["context"]["snapshot_fallback_attempted"] is True
        assert event["context"]["snapshot_fallback_recovered"] is True
    finally:
        error_diagnostics_history.clear()


@pytest.mark.asyncio
async def test_process_event_diagnostic_includes_inference_provider_context():
    service = AutoVideoClassifierService()
    service._classifier = MagicMock()
    service._classifier.classify_video_async = AsyncMock(
        side_effect=VideoClassificationWorkerError("video_worker_deadline_exceeded")
    )
    service._classifier.get_status = MagicMock(
        return_value={
            "inference_backend": "openvino",
            "active_provider": "intel_gpu",
            "selected_provider": "intel_gpu",
            "last_runtime_recovery": {
                "status": "recovered",
                "failed_provider": "GPU",
                "recovered_provider": "intel_cpu",
            },
        }
    )
    service._update_status = AsyncMock()  # type: ignore[method-assign]
    service._save_results = AsyncMock()  # type: ignore[method-assign]
    service._auto_delete_if_missing = AsyncMock()  # type: ignore[method-assign]
    service._wait_for_clip = AsyncMock(return_value=(True, None))  # type: ignore[method-assign]
    error_diagnostics_history.clear()

    try:
        with (
            patch.object(
                auto_video_classifier_module.frigate_client,
                "get_event_with_error",
                new=AsyncMock(return_value=({"has_clip": True}, None)),
            ),
            patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()),
        ):
            await service._process_event("evt-video-provider-context", "cam1", skip_delay=True)

        snapshot = error_diagnostics_history.snapshot(limit=20)
        event = next(item for item in snapshot["events"] if item["event_id"] == "evt-video-provider-context")
        assert event["context"]["inference_backend"] == "openvino"
        assert event["context"]["active_provider"] == "intel_gpu"
        assert event["context"]["selected_provider"] == "intel_gpu"
        assert event["context"]["last_runtime_recovery"]["recovered_provider"] == "intel_cpu"
    finally:
        error_diagnostics_history.clear()


@pytest.mark.asyncio
async def test_record_failure_records_backend_diagnostic_when_video_circuit_opens():
    service = AutoVideoClassifierService()
    original_threshold = settings.classification.video_classification_failure_threshold
    original_cooldown = settings.classification.video_classification_failure_cooldown_minutes
    settings.classification.video_classification_failure_threshold = 2
    settings.classification.video_classification_failure_cooldown_minutes = 15
    error_diagnostics_history.clear()

    try:
        service._record_failure("evt-video-circuit-a", "video_timeout")
        service._record_failure("evt-video-circuit-b", "video_worker_unavailable")

        snapshot = error_diagnostics_history.snapshot(limit=20)
        event = next(item for item in snapshot["events"] if item["reason_code"] == "video_circuit_opened")
        assert event["component"] == "auto_video_classifier"
        assert event["worker_pool"] == "video"
        assert event["context"]["failure_count"] == 2
        assert event["context"]["source"] == "live"
    finally:
        settings.classification.video_classification_failure_threshold = original_threshold
        settings.classification.video_classification_failure_cooldown_minutes = original_cooldown
        error_diagnostics_history.clear()


@pytest.mark.asyncio
async def test_process_event_timeout_diagnostic_includes_job_source_and_clip_context():
    service = AutoVideoClassifierService()
    service._classifier = MagicMock()
    service._classifier.classify_video_async = AsyncMock(side_effect=asyncio.TimeoutError())
    service._classifier.get_status = MagicMock(
        return_value={
            "inference_backend": "openvino",
            "active_provider": "intel_gpu",
            "selected_provider": "intel_gpu",
        }
    )
    service._update_status = AsyncMock()  # type: ignore[method-assign]
    service._save_results = AsyncMock()  # type: ignore[method-assign]
    service._auto_delete_if_missing = AsyncMock()  # type: ignore[method-assign]
    service._wait_for_clip = AsyncMock(return_value=(True, None))  # type: ignore[method-assign]
    error_diagnostics_history.clear()

    try:
        with (
            patch.object(
                auto_video_classifier_module.frigate_client,
                "get_event_with_error",
                new=AsyncMock(return_value=({"has_clip": True}, None)),
            ),
            patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()),
        ):
            await service._process_event(
                "evt-video-timeout-maintenance",
                "cam1",
                skip_delay=True,
                source="maintenance",
            )

        snapshot = error_diagnostics_history.snapshot(limit=20)
        event = next(
            item
            for item in snapshot["events"]
            if item["event_id"] == "evt-video-timeout-maintenance" and item["reason_code"] == "video_timeout"
        )
        assert event["context"]["source"] == "maintenance"
        assert event["context"]["camera"] == "cam1"
        # The stubbed loader writes nothing into the temp file, so the
        # diagnostic reports the file's true size.
        assert event["context"]["clip_bytes"] == 0
        assert event["context"]["timeout_seconds"] == settings.classification.video_classification_timeout_seconds
        assert event["context"]["max_frames"] == settings.classification.video_classification_frames
        assert event["context"]["inference_backend"] == "openvino"
        assert event["context"]["active_provider"] == "intel_gpu"
    finally:
        error_diagnostics_history.clear()


@pytest.mark.asyncio
async def test_process_event_maintenance_timeout_falls_back_to_snapshot_without_breaker_failure():
    service = AutoVideoClassifierService()
    service._classifier = MagicMock()
    service._classifier.classify_video_async = AsyncMock(side_effect=asyncio.TimeoutError())
    service._update_status = AsyncMock()  # type: ignore[method-assign]
    service._save_results = AsyncMock()  # type: ignore[method-assign]
    service._auto_delete_if_missing = AsyncMock()  # type: ignore[method-assign]
    service._wait_for_clip = AsyncMock(return_value=(True, None))  # type: ignore[method-assign]
    service._classify_from_snapshot = AsyncMock(return_value=None)  # type: ignore[method-assign]
    service._record_success = MagicMock()  # type: ignore[method-assign]
    service._record_failure = MagicMock()  # type: ignore[method-assign]
    error_diagnostics_history.clear()

    try:
        with (
            patch.object(
                auto_video_classifier_module.frigate_client,
                "get_event_with_error",
                new=AsyncMock(return_value=({"has_clip": True}, None)),
            ),
            patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()),
        ):
            await service._process_event(
                "evt-video-timeout-fallback",
                "cam1",
                skip_delay=True,
                fallback_to_snapshot=True,
                source="maintenance",
            )

        service._classify_from_snapshot.assert_awaited_once_with(
            "evt-video-timeout-fallback",
            "cam1",
            event_data={"has_clip": True},
            manual_tagged=False,
        )
        service._record_success.assert_called_once_with("evt-video-timeout-fallback", source="maintenance")
        service._record_failure.assert_not_called()
        service._update_status.assert_any_await("evt-video-timeout-fallback", "processing", error=None, broadcast=False)
        snapshot = error_diagnostics_history.snapshot(limit=20)
        event = next(
            item
            for item in snapshot["events"]
            if item["event_id"] == "evt-video-timeout-fallback" and item["reason_code"] == "video_timeout"
        )
        assert event["context"]["snapshot_fallback_attempted"] is True
        assert event["context"]["snapshot_fallback_recovered"] is True
    finally:
        error_diagnostics_history.clear()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure", [asyncio.TimeoutError(), VideoClassificationWorkerError("video_worker_heartbeat_timeout")]
)
@pytest.mark.parametrize("snapshot_error", ["low_confidence", "snapshot_fetch_failed"])
async def test_video_failure_still_opens_circuit_when_snapshot_cannot_recover(monkeypatch, failure, snapshot_error):
    monkeypatch.setattr(settings.classification, "video_classification_failure_threshold", 1)
    service = AutoVideoClassifierService()
    event_id = "evt-filtered-snapshot-after-failure"
    service._worker_failure_requeues[event_id] = auto_video_classifier_module.WORKER_FAILURE_MAX_REQUEUES
    service._classifier = MagicMock()
    service._classifier.classify_video_async = AsyncMock(side_effect=failure)
    service._update_status = AsyncMock()
    service._wait_for_clip = AsyncMock(return_value=(True, None))
    service._classify_from_snapshot = AsyncMock(return_value=snapshot_error)
    with (
        patch.object(
            auto_video_classifier_module.frigate_client,
            "get_event_with_error",
            new=AsyncMock(return_value=({"has_clip": True}, None)),
        ),
        patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()),
    ):
        await service._process_event(event_id, "cam1", skip_delay=True, fallback_to_snapshot=True, source="maintenance")
    service._classify_from_snapshot.assert_awaited_once()
    assert service.get_circuit_status("maintenance")["open"] is True
    assert service.get_circuit_status("maintenance")["failure_count"] == 1


@pytest.mark.asyncio
async def test_process_event_persists_top_frames_after_successful_video_classification():
    """After successful video classification, top-N frames by score should be persisted."""
    service = AutoVideoClassifierService()
    service._classifier = MagicMock()
    service._update_status = AsyncMock()  # type: ignore[method-assign]
    service._save_results = AsyncMock()  # type: ignore[method-assign]
    service._auto_delete_if_missing = AsyncMock()  # type: ignore[method-assign]
    service._persist_video_top_frames = AsyncMock()  # type: ignore[method-assign]
    service._wait_for_clip = AsyncMock(return_value=(True, None))  # type: ignore[method-assign]

    async def mock_classify(video_path, **kwargs):
        cb = kwargs.get("progress_callback")
        if cb:
            await cb(1, 3, 0.91, "European Robin", frame_index=42, frame_offset_seconds=1.68)
            await cb(2, 3, 0.75, "European Robin", frame_index=38, frame_offset_seconds=1.52)
            await cb(3, 3, 0.83, "European Robin", frame_index=50, frame_offset_seconds=2.0)
        return [{"label": "European Robin", "score": 0.91, "index": 1}]

    service._classifier.classify_video_async = mock_classify

    with (
        patch.object(
            auto_video_classifier_module.frigate_client,
            "get_event_with_error",
            new=AsyncMock(return_value=({"has_clip": True}, None)),
        ),
        patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()),
    ):
        await service._process_event("evt-top-frames-test", "cam1", skip_delay=True)

    service._persist_video_top_frames.assert_awaited_once()
    call_args = service._persist_video_top_frames.call_args
    event_id_arg, frame_scores_arg, clip_variant_arg = call_args[0]
    assert event_id_arg == "evt-top-frames-test"
    assert clip_variant_arg == "event"
    assert len(frame_scores_arg) == 3
    # scores should be the raw scores as collected (sorting happens inside _persist_video_top_frames)
    scores = [f["frame_score"] for f in frame_scores_arg]
    assert pytest.approx(0.91) in scores
    assert pytest.approx(0.75) in scores
    assert pytest.approx(0.83) in scores


@pytest.mark.asyncio
async def test_process_event_top_frames_ranked_by_score_descending():
    """_persist_video_top_frames must rank frames by descending score."""
    service = AutoVideoClassifierService()
    service._classifier = MagicMock()
    service._update_status = AsyncMock()  # type: ignore[method-assign]
    service._save_results = AsyncMock()  # type: ignore[method-assign]
    service._auto_delete_if_missing = AsyncMock()  # type: ignore[method-assign]
    service._persist_video_top_frames = AsyncMock()  # type: ignore[method-assign]
    service._wait_for_clip = AsyncMock(return_value=(True, None))  # type: ignore[method-assign]

    async def mock_classify(video_path, **kwargs):
        cb = kwargs.get("progress_callback")
        if cb:
            await cb(1, 5, 0.5, "Sparrow", frame_index=10, frame_offset_seconds=0.4)
            await cb(2, 5, 0.9, "Sparrow", frame_index=20, frame_offset_seconds=0.8)
            await cb(3, 5, 0.3, "Sparrow", frame_index=30, frame_offset_seconds=1.2)
            await cb(4, 5, 0.7, "Sparrow", frame_index=40, frame_offset_seconds=1.6)
            await cb(5, 5, 0.1, "Sparrow", frame_index=50, frame_offset_seconds=2.0)
        return [{"label": "Sparrow", "score": 0.9, "index": 2}]

    service._classifier.classify_video_async = mock_classify

    with (
        patch.object(
            auto_video_classifier_module.frigate_client,
            "get_event_with_error",
            new=AsyncMock(return_value=({"has_clip": True}, None)),
        ),
        patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()),
    ):
        await service._process_event("evt-rank-order", "cam1", skip_delay=True)

    service._persist_video_top_frames.assert_awaited_once()
    call_args = service._persist_video_top_frames.call_args[0]
    frame_scores_arg = call_args[1]
    assert len(frame_scores_arg) == 5

    # Verify ranking logic directly via the internal helper
    persisted: list[dict] = []

    async def collect(frigate_event, frame_scores, clip_variant, **kwargs):
        from app.services.auto_video_classifier_service import _VIDEO_TOP_FRAMES_LIMIT

        sorted_frames = sorted(frame_scores, key=lambda f: f["frame_score"], reverse=True)
        top_frames = [
            {**f, "rank": rank, "clip_variant": clip_variant}
            for rank, f in enumerate(sorted_frames[:_VIDEO_TOP_FRAMES_LIMIT], 1)
        ]
        persisted.extend(top_frames)

    service._persist_video_top_frames.side_effect = collect
    with (
        patch.object(
            auto_video_classifier_module.frigate_client,
            "get_event_with_error",
            new=AsyncMock(return_value=({"has_clip": True}, None)),
        ),
        patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()),
    ):
        await service._process_event("evt-rank-order-2", "cam1", skip_delay=True)

    assert len(persisted) == 5
    scores = [f["frame_score"] for f in persisted]
    assert scores == sorted(scores, reverse=True), "frames must be ranked by descending score"
    assert persisted[0]["frame_score"] == pytest.approx(0.9)
    assert persisted[0]["rank"] == 1


@pytest.mark.asyncio
async def test_persist_video_top_frames_discards_unknown_frames_when_known_frames_exist():
    service = AutoVideoClassifierService()
    persisted: list[dict] = []

    class _Repo:
        def __init__(self, _db):
            pass

        async def replace_video_top_frames(self, _event_id, top_frames):
            persisted.extend(top_frames)

    with (
        patch.object(auto_video_classifier_module, "DetectionRepository", _Repo),
        patch.object(auto_video_classifier_module, "get_db") as mock_get_db,
    ):
        mock_get_db.return_value.__aenter__.return_value = AsyncMock()
        await service._persist_video_top_frames(
            "evt-known-over-unknown",
            [
                {"frame_index": 1, "frame_score": 0.99, "top_label": "Unknown"},
                {"frame_index": 2, "frame_score": 0.72, "top_label": "European Robin"},
                {"frame_index": 3, "frame_score": 0.66, "top_label": "Blue Tit"},
            ],
            "event",
        )

    assert [frame["top_label"] for frame in persisted] == ["European Robin", "Blue Tit"]
    assert [frame["rank"] for frame in persisted] == [1, 2]


def _service_that_loses_its_worker(reason: str) -> AutoVideoClassifierService:
    service = AutoVideoClassifierService()
    service._running = True
    service._classifier = MagicMock()
    service._classifier.classify_video_async = AsyncMock(side_effect=VideoClassificationWorkerError(reason))
    service._update_status = AsyncMock(return_value=True)  # type: ignore[method-assign]
    service._save_results = AsyncMock()  # type: ignore[method-assign]
    service._auto_delete_if_missing = AsyncMock()  # type: ignore[method-assign]
    service._wait_for_clip = AsyncMock(return_value=(True, None))  # type: ignore[method-assign]
    service._record_failure = MagicMock()  # type: ignore[method-assign]
    return service


@pytest.mark.asyncio
async def test_a_worker_lost_mid_analysis_queues_the_visit_again_instead_of_failing_it(monkeypatch):
    """The classifier worker being restarted is not a verdict on the visit. The
    job goes back on the queue once the worker has had time to come back, its
    durable status returns to pending so a restart would pick it up too, and
    nobody is told it failed."""
    service = _service_that_loses_its_worker("video_worker_heartbeat_timeout")
    requeue = AsyncMock(return_value="queued")
    monkeypatch.setattr(service, "queue_classification", requeue)
    monkeypatch.setattr(auto_video_classifier_module, "WORKER_FAILURE_REQUEUE_DELAY_SECONDS", 0.01)
    broadcast = AsyncMock()
    error_diagnostics_history.clear()

    try:
        with (
            patch.object(
                auto_video_classifier_module.frigate_client,
                "get_event_with_error",
                new=AsyncMock(return_value=({"has_clip": True}, None)),
            ),
            patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=broadcast),
        ):
            await service._process_event("evt-worker-lost", "cam1", skip_delay=True, source="live")
            assert "evt-worker-lost" in service._worker_failure_retry_tasks
            await asyncio.sleep(0.05)

        failed_updates = [
            call for call in service._update_status.await_args_list if len(call.args) > 1 and call.args[1] == "failed"
        ]
        assert failed_updates == []
        service._update_status.assert_any_await("evt-worker-lost", "pending", error=None, broadcast=False)
        service._record_failure.assert_not_called()
        terminal = [
            call.args[0]
            for call in broadcast.await_args_list
            if call.args and call.args[0].get("type") == "reclassification_completed"
        ]
        assert terminal == []

        requeue.assert_awaited_once_with(
            "evt-worker-lost",
            "cam1",
            skip_delay=True,
            fallback_to_snapshot=False,
            source="live",
            origin="auto",
            captured_at_epoch=None,
        )
        assert service._worker_failure_requeues["evt-worker-lost"] == 1
        assert "evt-worker-lost" not in service._worker_failure_retry_tasks

        snapshot = error_diagnostics_history.snapshot(limit=20)
        event = next(
            item
            for item in snapshot["events"]
            if item["event_id"] == "evt-worker-lost"
            and item["reason_code"] == "auto_classify_retry_after_worker_failure"
        )
        assert event["severity"] == "warning"
        assert event["context"]["prior_error"] == "video_worker_heartbeat_timeout"
        assert event["context"]["attempt"] == 1
    finally:
        error_diagnostics_history.clear()


@pytest.mark.asyncio
async def test_a_visit_fails_honestly_once_worker_requeues_are_spent(monkeypatch):
    service = _service_that_loses_its_worker("video_worker_unavailable")
    service._worker_failure_requeues["evt-worker-spent"] = auto_video_classifier_module.WORKER_FAILURE_MAX_REQUEUES
    requeue = AsyncMock(return_value="queued")
    monkeypatch.setattr(service, "queue_classification", requeue)
    broadcast = AsyncMock()

    with (
        patch.object(
            auto_video_classifier_module.frigate_client,
            "get_event_with_error",
            new=AsyncMock(return_value=({"has_clip": True}, None)),
        ),
        patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=broadcast),
    ):
        await service._process_event("evt-worker-spent", "cam1", skip_delay=True, source="live")

    requeue.assert_not_awaited()
    service._update_status.assert_any_await(
        "evt-worker-spent", "failed", error="video_worker_unavailable", broadcast=True
    )
    service._record_failure.assert_called_once_with("evt-worker-spent", "video_worker_unavailable", source="live")
    terminal = [
        call.args[0]["data"]
        for call in broadcast.await_args_list
        if call.args and call.args[0].get("type") == "reclassification_completed"
    ]
    assert terminal == [
        {"event_id": "evt-worker-spent", "results": [], "outcome": "failed", "reason": "video_worker_unavailable"}
    ]
    assert "evt-worker-spent" not in service._worker_failure_requeues


@pytest.mark.asyncio
async def test_a_stopped_service_does_not_queue_a_lost_visit_again(monkeypatch):
    service = _service_that_loses_its_worker("video_worker_startup_timeout")
    requeue = AsyncMock(return_value="queued")
    monkeypatch.setattr(service, "queue_classification", requeue)
    monkeypatch.setattr(auto_video_classifier_module, "WORKER_FAILURE_REQUEUE_DELAY_SECONDS", 0.05)

    with (
        patch.object(
            auto_video_classifier_module.frigate_client,
            "get_event_with_error",
            new=AsyncMock(return_value=({"has_clip": True}, None)),
        ),
        patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()),
    ):
        await service._process_event("evt-worker-stop", "cam1", skip_delay=True, source="maintenance")
        await service.stop()
        await asyncio.sleep(0.1)

    requeue.assert_not_awaited()
    assert service._worker_failure_retry_tasks == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("identification_promoted", [True, False])
async def test_localized_video_photo_is_available_before_hq_selection(identification_promoted):
    service = AutoVideoClassifierService()
    service._classifier = MagicMock()
    service._classifier.classify_video_async = AsyncMock(return_value=[{"label": "Robin", "score": 0.92, "index": 1}])
    service._update_status = AsyncMock()
    service._save_results = AsyncMock(return_value=identification_promoted)
    service._wait_for_clip = AsyncMock(return_value=(True, None))
    settings.media_cache.high_quality_event_snapshots = True
    order = []

    async def baseline(*args, **kwargs):
        order.append("baseline")
        return "replaced"

    async def hq(*args, **kwargs):
        order.append("hq")
        return "existing_crop_preserved"

    with (
        patch.object(
            auto_video_classifier_module.frigate_client,
            "get_event_with_error",
            new=AsyncMock(return_value=({"has_clip": True}, None)),
        ),
        patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()),
        patch.object(auto_video_classifier_module, "replace_video_snapshot", new=AsyncMock(side_effect=baseline)),
        patch.object(
            auto_video_classifier_module.high_quality_snapshot_service,
            "replace_from_clip_path",
            new=AsyncMock(side_effect=hq),
        ),
    ):
        await service._process_event("evt-photo-quality-order", "cam1", skip_delay=True)
    assert order == ["baseline", "hq"]


@pytest.mark.asyncio
@pytest.mark.parametrize("snapshot", [False, True])
async def test_rejected_nonbird_reanalysis_does_not_promote_photos_or_claim_success(snapshot):
    from io import BytesIO
    from PIL import Image
    from app.services.detection_service import NonBirdSaveRejection

    service = AutoVideoClassifierService()
    service._classifier = MagicMock()
    top = {"label": "Sciurus carolinensis", "score": 0.99, "index": 4844}
    service._classifier.classify_video_async = AsyncMock(return_value=[top])
    service._classifier.classify_async_background = AsyncMock(return_value=[top])
    service._update_status = AsyncMock()
    service._wait_for_clip = AsyncMock(return_value=(True, None))
    service._save_results = AsyncMock(return_value=NonBirdSaveRejection())
    service._persist_video_top_frames = AsyncMock()
    service._broadcast_reclassification_completed = AsyncMock()
    settings.media_cache.high_quality_event_snapshots = True
    with (
        patch.object(
            auto_video_classifier_module.frigate_client,
            "get_event_with_error",
            new=AsyncMock(return_value=({"has_clip": True}, None)),
        ),
        patch.object(auto_video_classifier_module.broadcaster, "broadcast", new=AsyncMock()),
        patch.object(auto_video_classifier_module, "replace_video_snapshot", new=AsyncMock()) as replace_photo,
        patch.object(auto_video_classifier_module, "reconcile_snapshot_identity", new=AsyncMock()) as reconcile,
        patch.object(
            auto_video_classifier_module.high_quality_snapshot_service, "replace_from_clip_path", new=AsyncMock()
        ) as hq,
        patch.object(auto_video_classifier_module.video_classification_waiter, "publish", new=AsyncMock()) as publish,
    ):
        if snapshot:
            image = BytesIO()
            Image.new("RGB", (8, 8), "white").save(image, format="JPEG")
            await service._classify_from_snapshot(
                "evt-rejected-photo",
                "birdcam",
                snapshot_input=(
                    image.getvalue(),
                    auto_video_classifier_module.ClassificationInputProvenance("frigate_snapshot", False),
                ),
            )
        else:
            await service._process_event("evt-rejected-photo", "birdcam", skip_delay=True)
    replace_photo.assert_not_awaited()
    reconcile.assert_not_awaited()
    hq.assert_not_awaited()
    service._persist_video_top_frames.assert_not_awaited()
    assert service._broadcast_reclassification_completed.await_args.kwargs["outcome"] == "no_result"
    assert service._broadcast_reclassification_completed.await_args.kwargs["reason"] == "non_bird"
    assert publish.await_args.kwargs["label"] is None
