import pytest
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch


class MockCursor:
    def __init__(self, *, fetchone_result=None):
        self._fetchone_result = fetchone_result
        self.rowcount = 0

    async def fetchone(self):
        return self._fetchone_result

    async def fetchall(self):
        return []

    async def close(self):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class MockExecuteCall:
    def __init__(self, cursor):
        self._cursor = cursor

    def __await__(self):
        async def _inner():
            return self._cursor

        return _inner().__await__()

    async def __aenter__(self):
        return self._cursor

    async def __aexit__(self, exc_type, exc, tb):
        return False


class MockDB:
    def __init__(self):
        self.commit = AsyncMock()
        self.execute_calls = []

    def execute(self, *args, **kwargs):
        self.execute_calls.append((args, kwargs))
        return MockExecuteCall(MockCursor(fetchone_result=None))


@pytest.fixture
def mock_classifier():
    """Mock classifier service."""
    classifier = MagicMock()
    classifier.classify_video_async = AsyncMock(
        return_value=[
            {"label": "Turdus merula", "score": 0.95, "index": 0},
            {"label": "Cyanistes caeruleus", "score": 0.03, "index": 1},
        ]
    )
    classifier.get_admission_status.return_value = {"live": {"running": 0, "queued": 0}}
    return classifier


@pytest.fixture
def mock_frigate_client():
    """Mock Frigate client."""
    client = MagicMock()
    client.get_event_with_error = AsyncMock(return_value=({"data": {}}, None))
    client.download_clip_to_file = AsyncMock(return_value=(True, None))
    client.readiness.wait_until_ready = AsyncMock(return_value=True)
    return client


@pytest.fixture
def mock_db():
    """Mock database."""
    return MockDB()


@pytest.fixture
def mock_broadcaster():
    """Mock broadcaster."""
    broadcaster = MagicMock()
    broadcaster.broadcast = AsyncMock()
    return broadcaster


async def _wait_until(predicate, timeout=1.5):
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("Timed out waiting for expected condition")


class TestAutoVideoClassifierService:
    """Unit tests for AutoVideoClassifierService."""

    @pytest.mark.asyncio
    async def test_trigger_classification_disabled(self):
        """Test that classification doesn't start when disabled."""
        from app.services.auto_video_classifier_service import AutoVideoClassifierService

        with patch("app.services.auto_video_classifier_service.settings") as mock_settings:
            mock_settings.classification.auto_video_classification = False

            service = AutoVideoClassifierService()
            await service.trigger_classification("test-event", "BirdCam")

            # Should not start any tasks
            assert len(service._active_tasks) == 0

    @pytest.mark.asyncio
    async def test_trigger_classification_already_in_progress(self):
        """Test that duplicate classification requests are ignored."""
        from app.services.auto_video_classifier_service import AutoVideoClassifierService

        with patch("app.services.auto_video_classifier_service.settings") as mock_settings:
            mock_settings.classification.auto_video_classification = True

            service = AutoVideoClassifierService()

            # Add a fake task
            fake_task = asyncio.create_task(asyncio.sleep(0.1))
            service._active_tasks["test-event"] = fake_task

            # Try to trigger again
            await service.trigger_classification("test-event", "BirdCam")

            # Should still have only one task
            assert len(service._active_tasks) == 1
            assert service._active_tasks["test-event"] == fake_task

            # Cleanup
            fake_task.cancel()
            try:
                await fake_task
            except asyncio.CancelledError:
                pass

    @pytest.mark.asyncio
    async def test_successful_classification(self, mock_classifier, mock_frigate_client, mock_db, mock_broadcaster):
        """Test successful video classification flow."""
        from app.services.auto_video_classifier_service import AutoVideoClassifierService

        with (
            patch("app.services.auto_video_classifier_service.settings") as mock_settings,
            patch("app.services.auto_video_classifier_service.frigate_client", mock_frigate_client),
            patch("app.services.auto_video_classifier_service.get_db") as mock_get_db,
            patch("app.services.auto_video_classifier_service.broadcaster", mock_broadcaster),
            patch("app.services.auto_video_classifier_service.get_classifier", return_value=mock_classifier),
            patch.object(AutoVideoClassifierService, "_clip_file_error", new=AsyncMock(return_value=None)),
            patch.object(AutoVideoClassifierService, "_save_results", new=AsyncMock()) as save_results,
        ):
            mock_settings.classification.auto_video_classification = True
            mock_settings.classification.video_classification_delay = 0  # No delay for testing
            mock_settings.classification.video_classification_max_retries = 1
            mock_settings.classification.video_classification_retry_interval = 0
            mock_settings.classification.video_classification_timeout_seconds = 5
            mock_settings.classification.video_classification_frames = 15
            mock_settings.classification.video_classification_stale_minutes = 15
            mock_settings.media_cache.high_quality_event_snapshots = False

            mock_get_db.return_value.__aenter__.return_value = mock_db

            service = AutoVideoClassifierService()
            await service.start()
            try:
                await service.trigger_classification("test-event-123", "BirdCam")
                await _wait_until(lambda: mock_classifier.classify_video_async.called)
                await _wait_until(lambda: "test-event-123" not in service._active_tasks)

                save_results.assert_awaited_once()
                assert save_results.await_args.args == (
                    "test-event-123",
                    {"label": "Turdus merula", "score": 0.95, "index": 0},
                )
                completions = [
                    call.args[0]
                    for call in mock_broadcaster.broadcast.await_args_list
                    if call.args[0].get("type") == "reclassification_completed"
                ]
                assert completions[-1]["data"]["outcome"] == "success"
                assert mock_broadcaster.broadcast.called
                assert mock_frigate_client.get_event_with_error.called
                assert mock_frigate_client.download_clip_to_file.called
                assert mock_db.commit.await_count >= 1
            finally:
                await service.stop()

    @pytest.mark.asyncio
    async def test_clip_not_available(self, mock_classifier, mock_db, mock_broadcaster):
        """Test handling when Frigate clip is not available."""
        from app.services.auto_video_classifier_service import AutoVideoClassifierService

        # Mock Frigate client that returns no clip bytes.
        mock_frigate = MagicMock()
        mock_frigate.get_event_with_error = AsyncMock(return_value=({"data": {}}, None))
        mock_frigate.download_clip_to_file = AsyncMock(return_value=(False, "clip_not_found"))
        mock_frigate.readiness.wait_until_ready = AsyncMock(return_value=True)

        with (
            patch("app.services.auto_video_classifier_service.settings") as mock_settings,
            patch("app.services.auto_video_classifier_service.frigate_client", mock_frigate),
            patch("app.services.auto_video_classifier_service.get_db") as mock_get_db,
            patch("app.services.auto_video_classifier_service.broadcaster", mock_broadcaster),
            patch("app.services.auto_video_classifier_service.get_classifier", return_value=mock_classifier),
        ):
            mock_settings.classification.auto_video_classification = True
            mock_settings.classification.video_classification_delay = 0
            mock_settings.classification.video_classification_max_retries = 1
            mock_settings.classification.video_classification_retry_interval = 0
            mock_settings.classification.video_classification_timeout_seconds = 5
            mock_settings.classification.video_classification_frames = 15
            mock_settings.classification.video_classification_stale_minutes = 15

            mock_get_db.return_value.__aenter__.return_value = mock_db

            service = AutoVideoClassifierService()
            await service.start()
            try:
                await service.trigger_classification("test-event-456", "BirdCam")
                await _wait_until(lambda: mock_frigate.download_clip_to_file.called)
                await _wait_until(
                    lambda: (
                        "test-event-456" not in service._active_tasks and "test-event-456" not in service._pending_ids
                    )
                )

                assert mock_broadcaster.broadcast.called
                mock_classifier.classify_video_async.assert_not_awaited()
            finally:
                await service.stop()

    @pytest.mark.asyncio
    async def test_task_cleanup_on_completion(self, mock_classifier, mock_frigate_client, mock_db, mock_broadcaster):
        """Test that completed tasks are removed from _active_tasks."""
        from app.services.auto_video_classifier_service import AutoVideoClassifierService

        with (
            patch("app.services.auto_video_classifier_service.settings") as mock_settings,
            patch("app.services.auto_video_classifier_service.frigate_client", mock_frigate_client),
            patch("app.services.auto_video_classifier_service.get_db") as mock_get_db,
            patch("app.services.auto_video_classifier_service.broadcaster", mock_broadcaster),
            patch("app.services.auto_video_classifier_service.get_classifier", return_value=mock_classifier),
        ):
            mock_settings.classification.auto_video_classification = True
            mock_settings.classification.video_classification_delay = 0
            mock_settings.classification.video_classification_max_retries = 1
            mock_settings.classification.video_classification_retry_interval = 0
            mock_settings.classification.video_classification_timeout_seconds = 5
            mock_settings.classification.video_classification_frames = 15
            mock_settings.classification.video_classification_stale_minutes = 15

            mock_get_db.return_value.__aenter__.return_value = mock_db

            service = AutoVideoClassifierService()
            await service.start()
            try:
                await service.trigger_classification("test-cleanup", "BirdCam")
                await _wait_until(
                    lambda: "test-cleanup" in service._pending_ids or "test-cleanup" in service._active_tasks
                )
                await _wait_until(
                    lambda: "test-cleanup" not in service._active_tasks and "test-cleanup" not in service._pending_ids
                )
            finally:
                await service.stop()

    @pytest.mark.asyncio
    async def test_save_results_records_diagnostic_step_for_accepted_and_vetoed_results(self, mock_classifier):
        """Real _save_results must handle both accepted results and NonBirdSaveRejection without NameError."""
        from app.services.auto_video_classifier_service import AutoVideoClassifierService
        from app.services.detection_service import NonBirdSaveRejection

        service = AutoVideoClassifierService()
        service._classifier = mock_classifier
        record_step = AsyncMock(return_value=True)
        result_payload = {
            "label": "Pica pica",
            "score": 0.958,
            "index": 42,
            "inference_provider": "intel_npu",
            "inference_backend": "openvino",
            "model_id": "dinov2_b14_inat21_metadata_336",
            "input_source": "full_frame",
        }

        with (
            patch(
                "app.services.detection_service.DetectionService.apply_video_result",
                new=AsyncMock(return_value=True),
            ),
            patch(
                "app.services.auto_video_classifier_service.video_classification_waiter.publish",
                new=AsyncMock(),
            ),
            patch(
                "app.services.capture_diagnostics_service.capture_diagnostics_service.record_step",
                new=record_step,
            ),
        ):
            accepted = await service._save_results(
                "evt-save-ok",
                result_payload,
                video_diagnostics={"duration_ms": 125.5, "frames_analyzed": 30},
            )
        assert accepted is True
        record_step.assert_awaited_once()
        assert record_step.await_args.kwargs["status"] == "ok"
        assert record_step.await_args.kwargs["data"]["accepted"] is True

        record_step.reset_mock()
        rejection = NonBirdSaveRejection()
        with (
            patch(
                "app.services.detection_service.DetectionService.apply_video_result",
                new=AsyncMock(return_value=rejection),
            ),
            patch(
                "app.services.auto_video_classifier_service.video_classification_waiter.publish",
                new=AsyncMock(),
            ),
            patch(
                "app.services.capture_diagnostics_service.capture_diagnostics_service.record_step",
                new=record_step,
            ),
        ):
            vetoed = await service._save_results("evt-save-veto", result_payload)
        assert vetoed is rejection
        record_step.assert_awaited_once()
        assert record_step.await_args.kwargs["status"] == "veto"
        assert record_step.await_args.kwargs["data"]["accepted"] is False


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
