import hashlib
from datetime import datetime, timezone
import io
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import pytest_asyncio
from PIL import Image

from app.auth import AuthContext, AuthLevel, require_owner
from app.config import settings
from app.database import get_db
from app.main import app
from app.routers import classifier as classifier_router
from app.services.detection_service import DetectionService, OwnerRequestIdentity

pytestmark = pytest.mark.usefixtures("history_pool")


@pytest_asyncio.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture(autouse=True)
def reset_auth_config():
    original_auth_enabled = settings.auth.enabled
    original_public_enabled = settings.public_access.enabled
    original_hq_enabled = settings.media_cache.high_quality_event_snapshots
    yield
    settings.auth.enabled = original_auth_enabled
    settings.public_access.enabled = original_public_enabled
    settings.media_cache.high_quality_event_snapshots = original_hq_enabled


async def _insert_detection(event_id: str, species_name: str, camera_name: str) -> None:
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO detections (
                detection_time, detection_index, score, display_name, category_name,
                frigate_event, camera_name, is_hidden, manual_tagged
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0)
            """,
            (
                datetime.now(timezone.utc).isoformat(sep=" "),
                1,
                0.77,
                species_name,
                species_name,
                event_id,
                camera_name,
            ),
        )
        await db.commit()


async def _delete_detection(event_id: str) -> None:
    async with get_db() as db:
        await db.execute("DELETE FROM detections WHERE frigate_event = ?", (event_id,))
        await db.commit()


def _image_bytes(*, color: str = "white", image_format: str = "JPEG") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), color=color).save(buffer, format=image_format)
    return buffer.getvalue()


@pytest.mark.asyncio
async def test_reclassify_video_enqueues_canonical_manual_job(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    event_id = "evt-reclassify-video-queued"
    await _insert_detection(event_id, "Unknown Bird", "cam1")

    try:
        with patch(
            "app.routers.events.auto_video_classifier.queue_classification",
            new=AsyncMock(return_value="queued"),
        ) as queue:
            response = await client.post(
                f"/api/events/{event_id}/reclassify",
                params={"strategy": "video"},
            )

        assert response.status_code == 200, response.text
        assert response.json() == {
            "status": "queued",
            "queue_state": "queued",
            "event_id": event_id,
            "old_species": "Unknown Bird",
            "new_species": "Unknown Bird",
            "new_score": 0.77,
            "updated": False,
            "actual_strategy": "video",
        }
        queue.assert_awaited_once_with(
            event_id,
            "cam1",
            skip_delay=True,
            fallback_to_snapshot=True,
            source="manual",
            requested_for=OwnerRequestIdentity("Unknown Bird", False),
        )
    finally:
        await _delete_detection(event_id)


@pytest.mark.asyncio
async def test_reclassify_video_joins_existing_event_job(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    event_id = "evt-reclassify-video-duplicate"
    await _insert_detection(event_id, "Unknown Bird", "cam1")

    try:
        with patch(
            "app.routers.events.auto_video_classifier.queue_classification",
            new=AsyncMock(return_value="duplicate"),
        ):
            response = await client.post(
                f"/api/events/{event_id}/reclassify",
                params={"strategy": "video"},
            )

        assert response.status_code == 200, response.text
        assert response.json()["status"] == "queued"
        assert response.json()["queue_state"] == "duplicate"
    finally:
        await _delete_detection(event_id)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("queue_state", "expected_detail"),
    [
        ("blocked", "temporarily paused"),
        ("full", "at capacity"),
    ],
)
async def test_reclassify_video_reports_queue_backpressure(
    client: httpx.AsyncClient,
    queue_state: str,
    expected_detail: str,
):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    event_id = f"evt-reclassify-video-{queue_state}"
    await _insert_detection(event_id, "Unknown Bird", "cam1")

    try:
        with patch(
            "app.routers.events.auto_video_classifier.queue_classification",
            new=AsyncMock(return_value=queue_state),
        ):
            response = await client.post(
                f"/api/events/{event_id}/reclassify",
                params={"strategy": "video"},
            )

        assert response.status_code == 503, response.text
        assert expected_detail in response.json()["detail"]
    finally:
        await _delete_detection(event_id)


@pytest.mark.asyncio
async def test_reclassify_completed_snapshot_does_not_assume_crop_query_was_applied(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    event_id = "evt-reclassify-snapshot-context"
    await _insert_detection(event_id, "Unknown Bird", "cam1")
    app.dependency_overrides[require_owner] = lambda: AuthContext(auth_level=AuthLevel.OWNER, username="owner")

    classifier = MagicMock()
    classifier.classify_async = AsyncMock(return_value=[{"label": "Robin", "score": 0.91, "index": 1}])

    try:
        with (
            patch("app.routers.events.get_classifier", return_value=classifier),
            patch("app.routers.events.frigate_client") as mock_frigate,
            patch("app.services.detection_service.DetectionService") as mock_detection_service,
            patch("app.routers.events.broadcaster.broadcast", new_callable=AsyncMock),
        ):
            mock_frigate.get_event_with_error = AsyncMock(
                return_value=(
                    {
                        "has_clip": False,
                        "data": {
                            "box": [0.2, 0.3, 0.4, 0.5],
                            "region": [0.1, 0.2, 0.8, 0.9],
                        },
                    },
                    None,
                )
            )
            mock_frigate.get_snapshot = AsyncMock(return_value=_image_bytes())
            mock_detection_service.return_value.apply_video_result = AsyncMock()

            response = await client.post(
                f"/api/events/{event_id}/reclassify",
                params={"strategy": "snapshot"},
            )

        assert response.status_code == 200, response.text
        classifier.classify_async.assert_awaited_once()
        assert classifier.classify_async.await_args.kwargs["input_context"] == {
            "is_cropped": False,
            "event_id": event_id,
            "input_source": "frigate_snapshot",
            "source_image_sha256": hashlib.sha256(_image_bytes()).hexdigest(),
            "frigate_box": [0.2, 0.3, 0.4, 0.5],
            "frigate_region": [0.1, 0.2, 0.8, 0.9],
            "restore_frigate_snapshot_crop": True,
        }
    finally:
        await _delete_detection(event_id)
        app.dependency_overrides.pop(require_owner, None)


@pytest.mark.asyncio
async def test_reclassify_snapshot_preserves_identification_when_result_is_below_threshold(
    client: httpx.AsyncClient,
):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    event_id = "evt-reclassify-snapshot-below-threshold"
    await _insert_detection(event_id, "Eurasian Blackbird", "cam1")
    classifier = MagicMock()
    classifier.classify_async = AsyncMock(return_value=[{"label": "Thamnophis proximus", "score": 0.657, "index": 42}])

    try:
        with (
            patch.object(settings.classification, "threshold", 0.7),
            patch.object(settings.classification, "min_confidence", 0.5),
            patch("app.routers.events.get_classifier", return_value=classifier),
            patch("app.routers.events.frigate_client") as mock_frigate,
            patch.object(DetectionService, "apply_video_result", new=AsyncMock()) as apply_result,
            patch("app.routers.events.broadcaster.broadcast", new_callable=AsyncMock),
        ):
            mock_frigate.get_event_with_error = AsyncMock(return_value=({"has_clip": False}, None))
            mock_frigate.get_snapshot = AsyncMock(return_value=_image_bytes())

            response = await client.post(
                f"/api/events/{event_id}/reclassify",
                params={"strategy": "snapshot"},
            )

        assert response.status_code == 200, response.text
        assert response.json()["status"] == "no_result"
        assert response.json()["reason"] == "below_threshold"
        assert response.json()["updated"] is False
        assert response.json()["new_species"] == "Eurasian Blackbird"
        apply_result.assert_not_awaited()
    finally:
        await _delete_detection(event_id)


@pytest.mark.asyncio
async def test_classifier_test_endpoint_passes_full_frame_input_context(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    original_mode = classifier_router.classifier_service._image_execution_mode
    classifier_router.classifier_service._image_execution_mode = "subprocess"
    app.dependency_overrides[require_owner] = lambda: AuthContext(auth_level=AuthLevel.OWNER, username="owner")

    try:
        classifier_router.classifier_service.classify = MagicMock(
            side_effect=AssertionError("direct classify should not be used")
        )
        classifier_router.classifier_service.classify_async_background = AsyncMock(
            return_value=[{"label": "Robin", "score": 0.93, "index": 1}]
        )

        image_buffer = io.BytesIO()
        Image.new("RGB", (8, 8), color="white").save(image_buffer, format="PNG")
        response = await client.post(
            "/api/classifier/test",
            files={"image": ("bird.png", image_buffer.getvalue(), "image/png")},
        )

        assert response.status_code == 200, response.text
        classifier_router.classifier_service.classify_async_background.assert_awaited_once()
        assert classifier_router.classifier_service.classify_async_background.await_args.kwargs["input_context"] == {
            "is_cropped": False
        }
    finally:
        classifier_router.classifier_service._image_execution_mode = original_mode
        app.dependency_overrides.pop(require_owner, None)


@pytest.mark.asyncio
async def test_classifier_wildlife_test_endpoint_passes_full_frame_input_context(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    app.dependency_overrides[require_owner] = lambda: AuthContext(auth_level=AuthLevel.OWNER, username="owner")

    try:
        classifier_router.classifier_service.classify_wildlife_async = AsyncMock(
            return_value=[{"label": "Mammal", "score": 0.94, "index": 2}]
        )

        image_buffer = io.BytesIO()
        Image.new("RGB", (8, 8), color="white").save(image_buffer, format="PNG")
        response = await client.post(
            "/api/classifier/wildlife/test",
            files={"image": ("animal.png", image_buffer.getvalue(), "image/png")},
        )

        assert response.status_code == 200, response.text
        classifier_router.classifier_service.classify_wildlife_async.assert_awaited_once()
        assert classifier_router.classifier_service.classify_wildlife_async.await_args.kwargs["input_context"] == {
            "is_cropped": False
        }
    finally:
        app.dependency_overrides.pop(require_owner, None)


@pytest.mark.asyncio
async def test_reclassify_snapshot_uses_cached_snapshot_when_frigate_event_not_found(client: httpx.AsyncClient):
    """Use a locally cached snapshot when Frigate no longer knows the event."""
    settings.auth.enabled = False
    settings.public_access.enabled = False
    event_id = "evt-reclassify-snapshot-cached"
    await _insert_detection(event_id, "Unknown Bird", "cam1")

    image_buffer = io.BytesIO()
    Image.new("RGB", (8, 8), color="green").save(image_buffer, format="JPEG")
    classifier = MagicMock()
    classifier.classify_async = AsyncMock(return_value=[{"label": "Robin", "score": 0.88, "index": 1}])

    try:
        with (
            patch("app.routers.events.get_classifier", return_value=classifier),
            patch("app.routers.events.frigate_client") as mock_frigate,
            patch("app.services.detection_service.DetectionService") as mock_detection_service,
            patch("app.routers.events.broadcaster.broadcast", new_callable=AsyncMock),
            patch("app.routers.events.media_cache") as mock_cache,
        ):
            mock_frigate.get_event_with_error = AsyncMock(return_value=(None, "event_not_found"))
            mock_frigate.get_snapshot = AsyncMock(return_value=None)
            mock_cache.get_snapshot = AsyncMock(return_value=image_buffer.getvalue())
            mock_detection_service.return_value.apply_video_result = AsyncMock()

            response = await client.post(f"/api/events/{event_id}/reclassify")

        assert response.status_code == 200, response.text
        assert response.json()["status"] == "success"
        mock_frigate.get_snapshot.assert_not_awaited()
        classifier.classify_async.assert_awaited_once()
    finally:
        await _delete_detection(event_id)


@pytest.mark.asyncio
async def test_reclassify_snapshot_falls_back_to_cached_snapshot_when_frigate_fetch_fails(
    client: httpx.AsyncClient,
):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    event_id = "evt-reclassify-snapshot-frigate-empty"
    await _insert_detection(event_id, "Unknown Bird", "cam1")

    image_buffer = io.BytesIO()
    Image.new("RGB", (8, 8), color="blue").save(image_buffer, format="JPEG")
    classifier = MagicMock()
    classifier.classify_async = AsyncMock(return_value=[{"label": "Robin", "score": 0.88, "index": 1}])

    try:
        with (
            patch("app.routers.events.get_classifier", return_value=classifier),
            patch("app.routers.events.frigate_client") as mock_frigate,
            patch("app.services.detection_service.DetectionService") as mock_detection_service,
            patch("app.routers.events.broadcaster.broadcast", new_callable=AsyncMock),
            patch("app.routers.events.media_cache") as mock_cache,
        ):
            mock_frigate.get_event_with_error = AsyncMock(return_value=({"has_clip": False}, None))
            mock_frigate.get_snapshot = AsyncMock(return_value=None)
            mock_cache.get_snapshot = AsyncMock(return_value=image_buffer.getvalue())
            mock_detection_service.return_value.apply_video_result = AsyncMock()

            response = await client.post(f"/api/events/{event_id}/reclassify")

        assert response.status_code == 200, response.text
        assert response.json()["status"] == "success"
        classifier.classify_async.assert_awaited_once()
    finally:
        await _delete_detection(event_id)


@pytest.mark.asyncio
async def test_reclassify_snapshot_returns_502_when_both_frigate_and_cache_empty(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    event_id = "evt-reclassify-snapshot-no-source"
    await _insert_detection(event_id, "Unknown Bird", "cam1")

    try:
        with (
            patch("app.routers.events.frigate_client") as mock_frigate,
            patch("app.routers.events.broadcaster.broadcast", new_callable=AsyncMock),
            patch("app.routers.events.media_cache") as mock_cache,
        ):
            mock_frigate.get_event_with_error = AsyncMock(return_value=(None, "event_not_found"))
            mock_frigate.get_snapshot = AsyncMock(return_value=None)
            mock_cache.get_snapshot = AsyncMock(return_value=None)

            response = await client.post(f"/api/events/{event_id}/reclassify")

        assert response.status_code == 502, response.text
    finally:
        await _delete_detection(event_id)


@pytest.mark.asyncio
async def test_events_classify_wildlife_passes_cropped_input_context(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    event_id = "evt-classify-wildlife-context"
    await _insert_detection(event_id, "Unknown Bird", "cam1")
    app.dependency_overrides[require_owner] = lambda: AuthContext(auth_level=AuthLevel.OWNER, username="owner")

    classifier = MagicMock()
    classifier.classify_wildlife_async = AsyncMock(return_value=[{"label": "Mammal", "score": 0.94, "index": 2}])

    try:
        with (
            patch("app.routers.events.get_classifier", return_value=classifier),
            patch("app.routers.events.frigate_client") as mock_frigate,
        ):
            mock_frigate.get_snapshot = AsyncMock(return_value=_image_bytes())

            response = await client.post(f"/api/events/{event_id}/classify-wildlife")

        assert response.status_code == 200, response.text
        classifier.classify_wildlife_async.assert_awaited_once()
        assert classifier.classify_wildlife_async.await_args.kwargs["input_context"] == {"is_cropped": True}
    finally:
        await _delete_detection(event_id)
        app.dependency_overrides.pop(require_owner, None)


@pytest.mark.asyncio
async def test_reclassify_snapshot_forwards_the_producing_models_checksum(client: httpx.AsyncClient):
    """Without it the refinement resolves no identity and overwrites the detection's species_id and model
    provenance with nulls."""
    settings.auth.enabled = False
    settings.public_access.enabled = False
    event_id = "evt-reclassify-snapshot-provenance"
    await _insert_detection(event_id, "Unknown Bird", "cam1")
    app.dependency_overrides[require_owner] = lambda: AuthContext(auth_level=AuthLevel.OWNER, username="owner")

    classifier = MagicMock()
    classifier.classify_async = AsyncMock(
        return_value=[{"label": "Robin", "score": 0.91, "index": 1, "model_sha256": "c" * 64}]
    )

    try:
        with (
            patch("app.routers.events.get_classifier", return_value=classifier),
            patch("app.routers.events.frigate_client") as mock_frigate,
            patch("app.services.detection_service.DetectionService") as mock_detection_service,
            patch("app.routers.events.broadcaster.broadcast", new_callable=AsyncMock),
        ):
            mock_frigate.get_event_with_error = AsyncMock(return_value=({"has_clip": False, "data": {}}, None))
            mock_frigate.get_snapshot = AsyncMock(return_value=_image_bytes())
            mock_detection_service.return_value.apply_video_result = AsyncMock()

            response = await client.post(f"/api/events/{event_id}/reclassify", params={"strategy": "snapshot"})

        assert response.status_code == 200, response.text
        applied = mock_detection_service.return_value.apply_video_result.await_args.kwargs
        assert applied["video_model_sha256"] == "c" * 64
        assert applied["persist_video_result"] is False
    finally:
        await _delete_detection(event_id)
        app.dependency_overrides.pop(require_owner, None)


@pytest.mark.asyncio
async def test_snapshot_reanalysis_does_not_claim_success_when_final_promotion_is_rejected(client):
    event_id = "evt-fresh-rejection"
    settings.auth.enabled = False
    settings.public_access.enabled = False
    await _insert_detection(event_id, "Robin", "birdcam")
    classifier = MagicMock()
    classifier.classify_async = AsyncMock(
        return_value=[{"label": "Sciurus carolinensis", "score": 0.99, "index": 4844}]
    )
    try:
        with (
            patch("app.routers.events.get_classifier", return_value=classifier),
            patch("app.routers.events.frigate_client") as frigate,
            patch.object(DetectionService, "apply_video_result", new=AsyncMock(return_value=False)),
            patch("app.routers.events.broadcaster.broadcast", new=AsyncMock()) as broadcast,
        ):
            frigate.get_event_with_error = AsyncMock(return_value=({"has_clip": False}, None))
            frigate.get_snapshot = AsyncMock(return_value=_image_bytes())
            response = await client.post(f"/api/events/{event_id}/reclassify", params={"strategy": "snapshot"})
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "no_result"
        assert response.json()["updated"] is False
        assert response.json()["new_species"] == "Robin"
        assert all(
            call.args[1].get("status") != "success"
            for call in broadcast.await_args_list
            if len(call.args) > 1 and isinstance(call.args[1], dict)
        )
    finally:
        await _delete_detection(event_id)


@pytest.mark.asyncio
async def test_reclassify_snapshot_broadcasts_localized_display_name(client: httpx.AsyncClient):
    """reclassification_completed carries the stored localized display_name (#1256)."""
    event_id = "evt-reclassify-localized-ru"
    settings.auth.enabled = False
    settings.public_access.enabled = False
    await _insert_detection(event_id, "Большая синица", "birdcam")
    async with get_db() as db:
        await db.execute(
            "UPDATE detections SET category_name = ?, common_name = ?, scientific_name = ? WHERE frigate_event = ?",
            ("Great tit", "Great Tit", "Parus major", event_id),
        )
        await db.commit()

    classifier = MagicMock()
    classifier.classify_async = AsyncMock(return_value=[{"label": "Great tit", "score": 0.94, "index": 1}])

    try:
        with (
            patch("app.routers.events.get_classifier", return_value=classifier),
            patch("app.routers.events.frigate_client") as frigate,
            patch.object(DetectionService, "apply_video_result", new=AsyncMock(return_value=True)),
            patch("app.routers.events.broadcaster.broadcast", new=AsyncMock()) as broadcast,
        ):
            frigate.get_event_with_error = AsyncMock(return_value=({"has_clip": False}, None))
            frigate.get_snapshot = AsyncMock(return_value=_image_bytes())
            response = await client.post(f"/api/events/{event_id}/reclassify", params={"strategy": "snapshot"})

        assert response.status_code == 200, response.text
        completed = [
            call.args[0]["data"]
            for call in broadcast.await_args_list
            if call.args and call.args[0].get("type") == "reclassification_completed"
        ]
        assert len(completed) == 1
        assert completed[0]["display_name"] == "Большая синица"
    finally:
        await _delete_detection(event_id)


@pytest.mark.asyncio
async def test_auto_video_reclassify_broadcasts_localized_display_name():
    """AutoVideoClassifierService resolves and emits the localized display_name (#1256)."""
    from app.services.auto_video_classifier_service import AutoVideoClassifierService

    event_id = "evt-auto-video-localized-ru"
    await _insert_detection(event_id, "Большая синица", "birdcam")
    async with get_db() as db:
        await db.execute(
            "UPDATE detections SET category_name = ?, common_name = ?, scientific_name = ? WHERE frigate_event = ?",
            ("Great tit", "Great Tit", "Parus major", event_id),
        )
        await db.commit()

    try:
        resolved = await AutoVideoClassifierService._resolve_notification_display_name(event_id)
        assert resolved == "Большая синица"

        with patch("app.services.auto_video_classifier_service.broadcaster.broadcast", new=AsyncMock()) as broadcast:
            await AutoVideoClassifierService._broadcast_reclassification_completed(
                event_id,
                [{"label": "Great tit", "score": 0.94}],
                outcome="success",
                display_name=resolved,
            )

        broadcast.assert_awaited_once()
        payload = broadcast.await_args.args[0]
        assert payload["type"] == "reclassification_completed"
        assert payload["data"]["display_name"] == "Большая синица"
    finally:
        await _delete_detection(event_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("taxa_id", [14801, None])
async def test_manual_tagged_detection_broadcasts_localized_name_in_auto_and_manual_reclassify(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    taxa_id: int | None,
):
    """Manually tagged detections with English stored display_name localize to notification_language (#1256)."""
    from app.services.auto_video_classifier_service import AutoVideoClassifierService
    from app.services import detection_presenter

    event_id = f"evt-manual-tag-nuthatch-{taxa_id or 'no-taxa'}"
    settings.auth.enabled = False
    settings.public_access.enabled = False
    monkeypatch.setattr(settings.notifications, "notification_language", "ru")
    monkeypatch.setattr(settings.classification, "display_common_names", True)

    await _insert_detection(event_id, "Eurasian Nuthatch", "birdcam")
    async with get_db() as db:
        await db.execute(
            """
            UPDATE detections
            SET category_name = ?, common_name = ?, scientific_name = ?, taxa_id = ?, manual_tagged = 1
            WHERE frigate_event = ?
            """,
            ("Eurasian Nuthatch", "Eurasian Nuthatch", "Sitta europaea", taxa_id, event_id),
        )
        await db.commit()

    classifier = MagicMock()
    classifier.classify_async = AsyncMock(return_value=[{"label": "Eurasian nuthatch", "score": 0.91, "index": 2}])

    try:
        with (
            patch.object(
                detection_presenter.taxonomy_service,
                "get_localized_common_name",
                new=AsyncMock(return_value=None),
            ),
            patch.object(
                detection_presenter,
                "resolve_local_localized_names",
                new=AsyncMock(return_value=({}, {"sitta europaea": "Обыкновенный поползень"})),
            ),
        ):
            auto_resolved = await AutoVideoClassifierService._resolve_notification_display_name(event_id)
            assert auto_resolved == "Обыкновенный поползень"

            with (
                patch("app.routers.events.get_classifier", return_value=classifier),
                patch("app.routers.events.frigate_client") as frigate,
                patch.object(DetectionService, "apply_video_result", new=AsyncMock(return_value=True)),
                patch("app.routers.events.broadcaster.broadcast", new=AsyncMock()) as broadcast,
            ):
                frigate.get_event_with_error = AsyncMock(return_value=({"has_clip": False}, None))
                frigate.get_snapshot = AsyncMock(return_value=_image_bytes())
                response = await client.post(f"/api/events/{event_id}/reclassify", params={"strategy": "snapshot"})

        assert response.status_code == 200, response.text
        completed = [
            call.args[0]["data"]
            for call in broadcast.await_args_list
            if call.args and call.args[0].get("type") == "reclassification_completed"
        ]
        assert len(completed) == 1
        assert completed[0]["display_name"] == "Обыкновенный поползень"
    finally:
        await _delete_detection(event_id)


@pytest.mark.asyncio
async def test_manual_tagged_detection_uses_cached_taxonomy_translation_when_present(
    monkeypatch: pytest.MonkeyPatch,
):
    """Cached taxonomy_translations hits localize without calling local fallback (#1256)."""
    from app.services.auto_video_classifier_service import AutoVideoClassifierService
    from app.services import detection_presenter

    event_id = "evt-manual-tag-cached-ru"
    monkeypatch.setattr(settings.notifications, "notification_language", "ru")
    monkeypatch.setattr(settings.classification, "display_common_names", True)

    await _insert_detection(event_id, "Eurasian Nuthatch", "birdcam")
    async with get_db() as db:
        await db.execute(
            """
            UPDATE detections
            SET category_name = ?, common_name = ?, scientific_name = ?, taxa_id = ?, manual_tagged = 1
            WHERE frigate_event = ?
            """,
            ("Eurasian Nuthatch", "Eurasian Nuthatch", "Sitta europaea", 14801, event_id),
        )
        await db.execute(
            "INSERT OR REPLACE INTO taxonomy_translations (taxa_id, language_code, common_name) VALUES (?, ?, ?)",
            (14801, "ru", "Обыкновенный поползень"),
        )
        await db.commit()

    local_fallback = AsyncMock(return_value=({}, {}))
    try:
        with patch.object(detection_presenter, "resolve_local_localized_names", new=local_fallback):
            resolved = await AutoVideoClassifierService._resolve_notification_display_name(event_id)
        assert resolved == "Обыкновенный поползень"
        local_fallback.assert_not_awaited()
    finally:
        async with get_db() as db:
            await db.execute(
                "DELETE FROM taxonomy_translations WHERE taxa_id = ? AND language_code = ?",
                (14801, "ru"),
            )
            await db.commit()
        await _delete_detection(event_id)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stored_display", "stored_category", "extra_unknown_labels"),
    [
        ("Unknown Bird", "Unknown Bird", []),
        ("Mystery feeder bird", "Mystery feeder bird", ["Mystery feeder bird"]),
    ],
)
async def test_unknown_bird_broadcasts_localized_unknown_label_in_auto_and_manual_reclassify(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    stored_display: str,
    stored_category: str,
    extra_unknown_labels: list[str],
):
    """Unknown Bird and configured unknown_bird_labels localize in reclassification notifications (#1256)."""
    from app.services.auto_video_classifier_service import AutoVideoClassifierService

    event_id = f"evt-unknown-ru-{hashlib.sha1(stored_display.encode()).hexdigest()[:8]}"
    settings.auth.enabled = False
    settings.public_access.enabled = False
    monkeypatch.setattr(settings.notifications, "notification_language", "ru")
    monkeypatch.setattr(settings.classification, "unknown_bird_labels", list(extra_unknown_labels))

    await _insert_detection(event_id, stored_display, "birdcam")
    async with get_db() as db:
        await db.execute(
            "UPDATE detections SET category_name = ?, common_name = NULL, scientific_name = NULL, taxa_id = NULL WHERE frigate_event = ?",
            (stored_category, event_id),
        )
        await db.commit()

    classifier = MagicMock()
    classifier.classify_async = AsyncMock(return_value=[{"label": "Great tit", "score": 0.91, "index": 1}])

    try:
        assert await AutoVideoClassifierService._resolve_notification_display_name(event_id) == "Неизвестная птица"

        with (
            patch("app.routers.events.get_classifier", return_value=classifier),
            patch("app.routers.events.frigate_client") as frigate,
            patch.object(DetectionService, "apply_video_result", new=AsyncMock(return_value=True)),
            patch("app.routers.events.broadcaster.broadcast", new=AsyncMock()) as broadcast,
        ):
            frigate.get_event_with_error = AsyncMock(return_value=({"has_clip": False}, None))
            frigate.get_snapshot = AsyncMock(return_value=_image_bytes())
            response = await client.post(f"/api/events/{event_id}/reclassify", params={"strategy": "snapshot"})

        assert response.status_code == 200, response.text
        completed = [
            call.args[0]["data"]
            for call in broadcast.await_args_list
            if call.args and call.args[0].get("type") == "reclassification_completed"
        ]
        assert len(completed) == 1
        assert completed[0]["display_name"] == "Неизвестная птица"
    finally:
        await _delete_detection(event_id)


@pytest.mark.asyncio
async def test_notification_display_name_preserves_owner_override_custom_tag_and_scientific_mode(
    monkeypatch: pytest.MonkeyPatch,
):
    """Owner overrides, custom manual tags, and scientific-name mode all win as configured (#1256)."""
    from app.services.auto_video_classifier_service import AutoVideoClassifierService
    from app.services import detection_presenter

    override_event = "evt-owner-override-ru"
    custom_event = "evt-custom-tag-ru"
    monkeypatch.setattr(settings.notifications, "notification_language", "ru")
    monkeypatch.setattr(settings.classification, "display_common_names", True)

    await _insert_detection(override_event, "Eurasian Nuthatch", "birdcam")
    await _insert_detection(custom_event, "Backyard Bob", "birdcam")
    async with get_db() as db:
        await db.execute(
            """
            UPDATE detections
            SET category_name = ?, common_name = ?, scientific_name = ?, taxa_id = ?, manual_tagged = 1
            WHERE frigate_event = ?
            """,
            ("Eurasian Nuthatch", "Eurasian Nuthatch", "Sitta europaea", 14801, override_event),
        )
        await db.execute(
            """
            UPDATE detections
            SET category_name = ?, common_name = NULL, scientific_name = NULL, taxa_id = NULL, manual_tagged = 1
            WHERE frigate_event = ?
            """,
            ("Backyard Bob", custom_event),
        )
        await db.execute(
            """
            INSERT OR REPLACE INTO taxonomy_cache
                (scientific_name, common_name, manual_common_name, taxa_id, is_not_found)
            VALUES (?, ?, ?, ?, 0)
            """,
            ("Sitta europaea", "Eurasian Nuthatch", "Мой поползень", 14801),
        )
        await db.commit()

    try:
        with patch.object(
            detection_presenter,
            "resolve_local_localized_names",
            new=AsyncMock(return_value=({}, {"sitta europaea": "Обыкновенный поползень"})),
        ):
            assert (
                await AutoVideoClassifierService._resolve_notification_display_name(override_event) == "Мой поползень"
            )
            assert await AutoVideoClassifierService._resolve_notification_display_name(custom_event) == "Backyard Bob"

            monkeypatch.setattr(settings.classification, "display_common_names", False)
            assert (
                await AutoVideoClassifierService._resolve_notification_display_name(override_event) == "Sitta europaea"
            )
    finally:
        async with get_db() as db:
            await db.execute("DELETE FROM taxonomy_cache WHERE scientific_name = ?", ("Sitta europaea",))
            await db.commit()
        await _delete_detection(override_event)
        await _delete_detection(custom_event)


@pytest.mark.asyncio
async def test_notification_display_name_releases_db_before_local_offloop_lookup(
    monkeypatch: pytest.MonkeyPatch,
):
    """resolve_notification_display_name must not hold get_db() across resolve_local_localized_names (#1256)."""
    import contextlib
    from types import SimpleNamespace
    from app.services import detection_presenter

    monkeypatch.setattr(settings.notifications, "notification_language", "ru")
    monkeypatch.setattr(settings.classification, "display_common_names", True)

    active_db_checkouts = 0
    observed_checkouts_during_local_lookup: list[int] = []

    @contextlib.asynccontextmanager
    async def tracked_get_db():
        nonlocal active_db_checkouts
        active_db_checkouts += 1
        try:
            async with get_db() as db:
                yield db
        finally:
            active_db_checkouts -= 1

    async def fake_resolve_local(items, language):
        observed_checkouts_during_local_lookup.append(active_db_checkouts)
        return {}, {"sitta europaea": "Обыкновенный поползень"}

    detection = SimpleNamespace(
        display_name="Eurasian Nuthatch",
        category_name="Eurasian Nuthatch",
        common_name="Eurasian Nuthatch",
        scientific_name="Sitta europaea",
        taxa_id=14801,
        species_id=None,
    )

    with (
        patch.object(
            detection_presenter.taxonomy_service, "get_localized_common_name", new=AsyncMock(return_value=None)
        ),
        patch.object(detection_presenter, "resolve_local_localized_names", new=fake_resolve_local),
    ):
        resolved = await detection_presenter.resolve_notification_display_name(
            detection,
            db_factory=tracked_get_db,
        )

    assert resolved == "Обыкновенный поползень"
    assert observed_checkouts_during_local_lookup == [0]
    assert active_db_checkouts == 0


async def _visit(event_id: str) -> dict:
    async with get_db() as db:
        async with db.execute(
            "SELECT display_name, category_name, manual_tagged, video_classification_label, "
            "video_classification_status FROM detections WHERE frigate_event = ?",
            (event_id,),
        ) as cursor:
            row = await cursor.fetchone()
    return dict(zip(("display", "category", "manual", "video_label", "video_status"), row, strict=True))


async def _owner_names(event_id: str, name: str) -> None:
    async with get_db() as db:
        await db.execute(
            "UPDATE detections SET display_name=?, category_name=?, manual_tagged=1 WHERE frigate_event=?",
            (name, name, event_id),
        )
        await db.commit()


@pytest.fixture
def quiet_names():
    names = {"scientific_name": None, "common_name": None, "taxa_id": None}
    with (
        patch("app.services.detection_service.taxonomy_service.get_names", new=AsyncMock(return_value=names)),
        patch("app.services.detection_service.broadcaster.broadcast", new=AsyncMock()),
        patch("app.routers.events.broadcaster.broadcast", new=AsyncMock()),
        patch.object(DetectionService, "is_known_nonbird", new=AsyncMock(return_value=False)),
    ):
        yield


@pytest.mark.asyncio
@pytest.mark.parametrize("then", ["nothing", "named", "restart", "restart_and_named"])
async def test_a_name_the_owner_gives_after_asking_for_a_reclassification_stands(
    client: httpx.AsyncClient, quiet_names, then
):
    """A queued video can take many minutes; its answer replaced the name typed meanwhile."""
    from app.services.auto_video_classifier_service import auto_video_classifier

    settings.auth.enabled = False
    settings.public_access.enabled = False
    event_id = f"evt-named-since-{then}"
    await _insert_detection(event_id, "Unknown Bird", "cam1")
    try:
        with (
            patch.object(auto_video_classifier, "_manual_request_identities", {}, create=True),
            patch.object(auto_video_classifier, "_admit_video_job", new=AsyncMock(return_value="queued")),
        ):
            response = await client.post(f"/api/events/{event_id}/reclassify", params={"strategy": "video"})
            assert response.status_code == 200, response.text
            if "restart" in then:
                auto_video_classifier._manual_request_identities.clear()
            if "named" in then:
                await _owner_names(event_id, "Dunnock")

            await auto_video_classifier._save_results(
                event_id, {"label": "House Sparrow", "score": 0.95, "index": 3}, manual_tagged=True
            )

        visit = await _visit(event_id)
        assert visit["video_status"] == "completed"
        assert visit["video_label"] == "House Sparrow"
        assert visit["category"] == ("Dunnock" if "named" in then else "House Sparrow")
    finally:
        await _delete_detection(event_id)


@pytest.mark.asyncio
async def test_asking_again_still_replaces_the_owners_earlier_name(client: httpx.AsyncClient, quiet_names):
    from app.repositories.detection_repository import DetectionRepository

    event_id = "evt-asked-after-naming"
    await _insert_detection(event_id, "Unknown Bird", "cam1")
    await _owner_names(event_id, "Dunnock")
    async with get_db() as db:
        asked_about = OwnerRequestIdentity.of(await DetectionRepository(db).get_by_frigate_event(event_id))
    try:
        await DetectionService(MagicMock()).apply_video_result(
            event_id,
            "House Sparrow",
            0.95,
            3,
            manual_tagged=True,
            requested_for=asked_about,
        )
        assert (await _visit(event_id))["category"] == "House Sparrow"
    finally:
        await _delete_detection(event_id)


@pytest.mark.asyncio
@pytest.mark.parametrize(("owner_named", "confirmed"), [(None, False), ("Dunnock", False), ("House Sparrow", True)])
async def test_scoring_again_is_the_models_decision_not_the_owners(
    client: httpx.AsyncClient, quiet_names, owner_named, confirmed
):
    """Asking for another score marked the visit owner confirmed, whatever the model said."""
    settings.auth.enabled = False
    settings.public_access.enabled = False
    event_id = f"evt-scored-again-{owner_named}"
    await _insert_detection(event_id, "Unknown Bird", "cam1")
    if owner_named:
        await _owner_names(event_id, owner_named)
    classifier = MagicMock()
    classifier.classify_async = AsyncMock(return_value=[{"label": "House Sparrow", "score": 0.95, "index": 3}])
    try:
        with (
            patch("app.routers.events.get_classifier", return_value=classifier),
            patch("app.routers.events.frigate_client") as mock_frigate,
        ):
            mock_frigate.get_event_with_error = AsyncMock(return_value=({"has_clip": False}, None))
            mock_frigate.get_snapshot = AsyncMock(return_value=_image_bytes())
            response = await client.post(f"/api/events/{event_id}/reclassify", params={"strategy": "snapshot"})
        assert response.status_code == 200, response.text
        assert (await _visit(event_id))["category"] == "House Sparrow"
        listed = await client.get("/api/events", params={"owner_confirmed_only": True, "limit": 100})
        assert (event_id in {row["frigate_event"] for row in listed.json()}) is confirmed
    finally:
        await _delete_detection(event_id)


@pytest.mark.asyncio
@pytest.mark.parametrize(("video_label", "confirmed"), [("Picoides pubescens", True), ("House Sparrow", False)])
async def test_a_video_the_owner_asked_for_keeps_only_a_confirmation_it_agrees_with(
    client: httpx.AsyncClient, video_label, confirmed
):
    """The same species can carry an older scientific name in the model's label list."""
    from app.repositories.detection_repository import DetectionRepository
    from app.services.auto_video_classifier_service import auto_video_classifier

    event_id = f"evt-video-agrees-{confirmed}"
    downy = {"scientific_name": "Dryobates pubescens", "common_name": "Downy Woodpecker", "taxa_id": 792990}
    sparrow = {"scientific_name": "Passer domesticus", "common_name": "House Sparrow", "taxa_id": 13858}
    await _insert_detection(event_id, "Unknown Bird", "cam1")
    async with get_db() as db:
        repo = DetectionRepository(db)
        await repo.apply_manual_species_tag(
            frigate_event=event_id,
            display_name="Downy Woodpecker",
            category_name="Dryobates pubescens",
            audio_confirmed=False,
            audio_species=None,
            audio_score=None,
            **downy,
        )
        await db.commit()
        asked_about = OwnerRequestIdentity.of(await repo.get_by_frigate_event(event_id))
    broadcast = AsyncMock()
    try:
        with (
            patch.object(auto_video_classifier, "_manual_request_identities", {event_id: asked_about}),
            patch(
                "app.services.detection_service.taxonomy_service.get_names",
                new=AsyncMock(return_value=downy if confirmed else sparrow),
            ),
            patch("app.services.detection_service.broadcaster.broadcast", new=broadcast),
            patch.object(DetectionService, "is_known_nonbird", new=AsyncMock(return_value=False)),
        ):
            await auto_video_classifier._save_results(
                event_id, {"label": video_label, "score": 0.95, "index": 3}, manual_tagged=True
            )
        async with get_db() as db:
            visit = await DetectionRepository(db).get_by_frigate_event(event_id)
        assert visit.score == 0.95
        assert bool(visit.manual_tagged) is confirmed
        named_by = visit.classification_input.source if visit.classification_input else None
        assert (named_by == "owner_species_choice") is confirmed
        live = [c.args[0]["data"] for c in broadcast.await_args_list if c.args[0]["type"] == "detection_updated"]
        assert [bool(data["manual_tagged"]) for data in live] == [confirmed]
    finally:
        await _delete_detection(event_id)


@pytest.mark.asyncio
async def test_confirming_the_shown_name_while_the_answer_is_being_saved_stands(client, quiet_names):
    event_id = "evt-confirmed-while-saving"
    await _insert_detection(event_id, "Dunnock", "cam1")

    async def confirmed_meanwhile(*args, **kwargs):
        await _owner_names(event_id, "Dunnock")
        return {"scientific_name": None, "common_name": None, "taxa_id": None}

    try:
        with patch("app.services.detection_service.taxonomy_service.get_names", new=confirmed_meanwhile):
            await DetectionService(MagicMock()).apply_video_result(
                event_id,
                "House Sparrow",
                0.95,
                3,
                manual_tagged=True,
                requested_for=OwnerRequestIdentity("Dunnock", False),
            )
        assert (await _visit(event_id))["category"] == "Dunnock"
    finally:
        await _delete_detection(event_id)


@pytest.mark.asyncio
async def test_a_request_that_waited_in_the_database_still_replaces_the_earlier_name(client, quiet_names):
    """A full queue leaves a job to the database; the next request must not forget what it was for."""
    from app.services.auto_video_classifier_service import auto_video_classifier

    settings.auth.enabled = False
    settings.public_access.enabled = False
    waiting, other = "evt-deferred", "evt-asked-next"
    await _insert_detection(waiting, "Unknown Bird", "cam1")
    await _insert_detection(other, "Unknown Bird", "cam1")
    await _owner_names(waiting, "Dunnock")
    try:
        with (
            patch.object(auto_video_classifier, "_manual_request_identities", {}),
            patch.object(auto_video_classifier, "_admit_video_job", new=AsyncMock(return_value="deferred")),
        ):
            for event_id in (waiting, other):
                await client.post(f"/api/events/{event_id}/reclassify", params={"strategy": "video"})
            await auto_video_classifier._save_results(
                waiting, {"label": "House Sparrow", "score": 0.95, "index": 3}, manual_tagged=True
            )
        assert (await _visit(waiting))["category"] == "House Sparrow"
    finally:
        await _delete_detection(waiting)
        await _delete_detection(other)


@pytest.mark.asyncio
async def test_a_name_given_while_the_snapshot_is_read_again_stands(client: httpx.AsyncClient, quiet_names):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    event_id = "evt-named-during-snapshot"
    await _insert_detection(event_id, "Unknown Bird", "cam1")

    async def classify(*args, **kwargs):
        await _owner_names(event_id, "Dunnock")
        return [{"label": "House Sparrow", "score": 0.95, "index": 3}]

    classifier = MagicMock()
    classifier.classify_async = classify
    try:
        with (
            patch("app.routers.events.get_classifier", return_value=classifier),
            patch("app.routers.events.frigate_client") as mock_frigate,
        ):
            mock_frigate.get_event_with_error = AsyncMock(return_value=({"has_clip": False}, None))
            mock_frigate.get_snapshot = AsyncMock(return_value=_image_bytes())
            response = await client.post(f"/api/events/{event_id}/reclassify", params={"strategy": "snapshot"})
        assert response.status_code == 200, response.text
        assert (await _visit(event_id))["category"] == "Dunnock"
        assert response.json()["new_species"] == "Dunnock"
    finally:
        await _delete_detection(event_id)
