"""End-to-end API, reconstruction, recording, bounding, and privacy tests for capture diagnostics."""

from datetime import datetime, timedelta, timezone
import hashlib
import time
import uuid

import httpx
import pytest
import pytest_asyncio

from app.config import settings
from app.database import close_db, get_db, init_db
from app.main import app
from app.models.garden import (
    GardenAutomaticCheck,
    GardenIdentification,
    GardenPresenceMass,
    GardenSpecies,
)
from app.models.garden_crop import GardenCropEvidence
from app.models.garden_media import KeptMediaRecord
from app.models.garden_motion import MotionSource
from app.models.inference_execution import InferenceExecution
from app.repositories.capture_diagnostics_repository import (
    MAX_STEPS_PER_CAPTURE,
    CaptureDiagnosticsRepository,
)
from app.repositories.detection_repository import Detection, DetectionRepository
from app.repositories.garden_repository import GardenRepository
from app.services.capture_diagnostics_sanitizer import REDACTED_PATH
from app.services.capture_diagnostics_service import capture_diagnostics_service
from app.services.garden_automatic_policy import AUTO_NAMING_MIN_LONG_EDGE
from app.utils.api_datetime import serialize_storage_datetime
from app.utils.diagnostic_redaction import REDACTED_VALUE


@pytest_asyncio.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest_asyncio.fixture(autouse=True)
async def isolated_db():
    await init_db()
    yield
    async with get_db() as db:
        for table in (
            "capture_diagnostic_traces",
            "garden_owner_identifications",
            "garden_domestic_routes",
            "garden_saved_crops",
            "garden_kept_media",
            "garden_automatic_checks",
            "garden_identifications",
            "garden_motion_sources",
            "garden_motion_cursors",
            "garden_captures",
            "video_classification_top_frames",
            "snapshot_candidates",
            "audio_detections",
            "detections",
        ):
            await db.execute(f"DELETE FROM {table}")
        await db.commit()
    await close_db()


@pytest.fixture(autouse=True)
def reset_auth_settings():
    orig_auth = settings.auth.enabled
    orig_public = settings.public_access.enabled
    orig_mqtt_pw = settings.frigate.mqtt_password
    orig_audio_mapping = dict(settings.frigate.camera_audio_mapping or {})
    yield
    settings.auth.enabled = orig_auth
    settings.public_access.enabled = orig_public
    settings.frigate.mqtt_password = orig_mqtt_pw
    settings.frigate.camera_audio_mapping = orig_audio_mapping


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


async def _seed_bird_detection(event_id: str, *, detection_time: datetime | None = None) -> None:
    observed = detection_time or datetime(2026, 12, 20, 14, 30, 0)
    async with get_db() as db:
        repo = DetectionRepository(db)
        await repo.create(
            Detection(
                detection_time=observed,
                detection_index=12,
                score=0.91,
                display_name="European Robin",
                category_name="Erithacus rubecula",
                frigate_event=event_id,
                camera_name="feeder-north",
                frigate_score=0.88,
                sub_label="Robin",
                audio_confirmed=True,
                audio_species="European Robin",
                audio_score=0.84,
                temperature=7.5,
                weather_condition="Cloudy",
                scientific_name="Erithacus rubecula",
                common_name="European Robin",
                classification_model_id="eva02_large_inat21",
                manual_tagged=True,
            )
        )
        await repo.update_video_classification(
            frigate_event=event_id,
            label="Erithacus rubecula",
            score=0.95,
            index=12,
            status="completed",
            provider="intel_gpu",
            backend="openvino",
            model_id="eva02_large_inat21",
            input_source="frigate_clip",
            diagnostics={"frames_analyzed": 8, "duration_ms": 412.5},
        )
        await repo.mark_notified(event_id, timestamp=observed + timedelta(seconds=3))
        await repo.replace_snapshot_candidates(
            event_id,
            [
                {
                    "candidate_id": "cand-1",
                    "frame_index": 4,
                    "frame_offset_seconds": 1.2,
                    "source_mode": "clip",
                    "clip_variant": "event",
                    "crop_box": [0.1, 0.1, 0.3, 0.4],
                    "crop_confidence": 0.92,
                    "crop_strategy": "detector",
                    "classifier_label": "Erithacus rubecula",
                    "classifier_score": 0.94,
                    "ranking_score": 0.96,
                    "selected": True,
                    "snapshot_source": "video_frame",
                }
            ],
        )
        await db.execute(
            """
            INSERT INTO audio_detections (timestamp, species, scientific_name, confidence, sensor_id, is_hidden)
            VALUES (?, ?, ?, ?, ?, 0)
            """,
            (
                serialize_storage_datetime(observed + timedelta(seconds=5)),
                "European Robin",
                "Erithacus rubecula",
                0.84,
                "birdnet-patio",
            ),
        )
        await db.commit()


_GARDEN_SEED_SEQ = 0


async def _seed_garden_capture(
    *, decision_reason: str | None = "crop_too_small", clip_start: float | None = None
) -> str:
    global _GARDEN_SEED_SEQ
    _GARDEN_SEED_SEQ += 1
    start_ts = clip_start if clip_start is not None else (time.time() - 3600.0 + _GARDEN_SEED_SEQ * 20.0)
    image_bytes = b"\xff\xd8\xff\xe0test-garden-jpeg\xff\xd9"
    image_sha = _sha256(image_bytes)
    clip_sha = _sha256(b"clip")
    det_sha = _sha256(b"detector")
    model_sha = _sha256(b"speciesnet-model")
    pkg_sha = _sha256(b"speciesnet-pkg")
    crop_bytes = b"crop-jpeg"
    crop_sha = _sha256(crop_bytes)

    # On a 1920x1080 frame (scale = 1280/1920 = 2/3), a 0.04 x 0.04 box has
    # effective long edge = 0.04 * 1920 * (1280/1920) = 51.2 px (< 64 px floor).
    box = (0.2, 0.2, 0.04, 0.04)
    source = MotionSource(
        camera="patio",
        clip_start=start_ts,
        clip_end=start_ts + 10.0,
        frame_index=15,
        frame_offset=3.0,
        clip_sha256=clip_sha,
        image_sha256=image_sha,
        detector_sha256=det_sha,
        detector_score=0.81,
        animal_confidence=0.6,
        box_xywh=box,
    )
    async with get_db() as db:
        repo = GardenRepository(db)
        capture_id = await repo.capture_motion(source, image_bytes)
        assert capture_id is not None
        capture = await repo.get(capture_id)
        assert capture is not None

        check = GardenAutomaticCheck(
            outcome="animal",
            checked_at="2026-12-20T14:35:00",
            policy_version=2,
            decision_reason=decision_reason,
            naming_score=0.92,
            naming_threshold=0.85,
            execution=InferenceExecution(
                model_id="garden-speciesnet-4.0.3a",
                provider="intel_gpu",
                requested_provider="intel_gpu",
                devices=["GPU.0"],
                checked_at="2026-12-20T14:35:00Z",
            ),
            image_sha256=image_sha,
            variant="4.0.3a",
            model_sha256=model_sha,
            package_sha256=pkg_sha,
            mass=GardenPresenceMass(bird=0.02, animal=0.91, human=0.01, non_animal=0.04, other=0.02),
            box_xywh=box,
            devices=["GPU.0"],
        )
        await repo.save_automatic_check(capture, check)
        capture = await repo.get(capture_id)
        assert capture is not None

        ident = GardenIdentification(
            outcome="suggestion",
            reason="matched",
            review="accepted",
            automatic=False,
            taxon_id="taxon-fox",
            species_id=42,
            name="Red Fox",
            rank="species",
            score=0.92,
            geofenced=True,
            country="GBR",
            variant="4.0.3b",
            provider="intel_gpu",
            devices=["GPU.0"],
            model_sha256=model_sha,
            package_sha256=pkg_sha,
            image_sha256=image_sha,
            output_index=7,
            input_kind="tracked_crop",
            box_xywh=box,
            frame_size=(1920, 1080),
            identified_at="2026-12-20T14:35:05Z",
        )
        await repo.save_identification(capture, ident)
        capture = await repo.review(capture_id, "confirmed")
        assert capture is not None

        crop_evidence = GardenCropEvidence(
            source_kind="motion",
            source_sha256=image_sha,
            crop_sha256=crop_sha,
            frame_size=(1920, 1080),
            image_size=(96, 96),
            box_xywh=box,
            source_start=start_ts,
            source_end=start_ts + 10.0,
        )
        await repo.save_crop(capture, crop_evidence, crop_bytes)
        capture = await repo.get(capture_id)
        assert capture is not None
        await repo.save_kept_media(
            capture,
            KeptMediaRecord(
                photo_state="kept",
                photo_source="motion_photo",
                photo_sha256=image_sha,
                photo_bytes=len(image_bytes),
                clip_state="kept",
                clip_sha256=clip_sha,
                clip_bytes=20480,
                source_start=start_ts,
                source_end=start_ts + 10.0,
            ),
        )
        capture = await repo.get(capture_id)
        assert capture is not None
        await repo.rename_species(
            capture_id,
            capture.review_token,
            GardenSpecies(species_id=42, name="Red Fox", scientific_name="Vulpes vulpes"),
        )
        return capture_id


@pytest.mark.asyncio
async def test_capture_diagnostics_requires_owner_auth(client: httpx.AsyncClient):
    event_id = f"1797783641.{uuid.uuid4().hex[:6]}"
    await _seed_bird_detection(event_id)
    capture_id = await _seed_garden_capture()

    settings.auth.enabled = True
    settings.public_access.enabled = False
    assert (await client.get(f"/api/diagnostics/captures/bird/{event_id}")).status_code == 401
    assert (await client.get(f"/api/diagnostics/captures/garden/{capture_id}")).status_code == 401

    settings.public_access.enabled = True
    assert (await client.get(f"/api/diagnostics/captures/bird/{event_id}")).status_code == 403
    assert (await client.get(f"/api/diagnostics/captures/garden/{capture_id}")).status_code == 403


@pytest.mark.asyncio
async def test_capture_diagnostics_returns_404_with_no_store_when_missing(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    bird_resp = await client.get("/api/diagnostics/captures/bird/missing-event-999")
    assert bird_resp.status_code == 404
    assert bird_resp.headers.get("cache-control") == "private, no-store"

    garden_resp = await client.get("/api/diagnostics/captures/garden/" + "a" * 32)
    assert garden_resp.status_code == 404
    assert garden_resp.headers.get("cache-control") == "private, no-store"


@pytest.mark.asyncio
async def test_bird_capture_diagnostics_reconstructs_existing_capture_with_zero_traces(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.frigate.camera_audio_mapping = {"feeder-north": "birdnet-patio"}
    event_id = f"1797783641.875355-{uuid.uuid4().hex[:6]}"
    await _seed_bird_detection(event_id)

    resp = await client.get(f"/api/diagnostics/captures/bird/{event_id}")
    assert resp.status_code == 200, resp.text
    assert resp.headers.get("cache-control") == "private, no-store"

    body = resp.json()
    assert body["schema_version"] == "2026-12-20.capture-diagnostic-log.v1"
    assert body["capture_kind"] == "bird"
    assert body["capture_id"] == event_id
    assert body["trace_source"] == "reconstructed"
    assert body["trace_truncated"] is False
    assert body["generated_at"].endswith("Z")

    summary = body["summary"]
    assert summary["camera"] == "feeder-north"
    assert summary["observed_at"].endswith("Z")
    assert summary["outcome"] == "manual_confirmed"
    assert summary["display_name"] == "European Robin"
    assert summary["scientific_name"] == "Erithacus rubecula"
    assert summary["model_id"] == "eva02_large_inat21"
    assert summary["provider"] == "intel_gpu"

    stages = [step["stage"] for step in body["steps"]]
    assert {"frigate", "media", "classification", "audio", "video", "notification", "owner_action", "storage"}.issubset(
        set(stages)
    )
    assert all(step["timestamp"].endswith("Z") for step in body["steps"])

    evidence = body["evidence"]
    assert evidence["detection"]["frigate_event"] == event_id
    assert evidence["video"]["provider"] == "intel_gpu"
    assert evidence["video"]["backend"] == "openvino"
    assert evidence["audio"]["audio_confirmed"] is True
    assert len(evidence["audio"]["nearby_matches"]) >= 1
    assert evidence["media"]["snapshot_candidates_count"] == 1
    assert evidence["weather"]["temperature"] == 7.5


@pytest.mark.asyncio
async def test_garden_capture_diagnostics_reconstructs_crop_floor_and_subsystems(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    capture_id = await _seed_garden_capture(decision_reason="crop_too_small")

    resp = await client.get(f"/api/diagnostics/captures/garden/{capture_id}")
    assert resp.status_code == 200, resp.text
    assert resp.headers.get("cache-control") == "private, no-store"

    body = resp.json()
    assert body["schema_version"] == "2026-12-20.capture-diagnostic-log.v1"
    assert body["capture_kind"] == "garden"
    assert body["capture_id"] == capture_id
    assert body["trace_source"] == "reconstructed"
    assert body["trace_truncated"] is False

    summary = body["summary"]
    assert summary["camera"] == "patio"
    assert summary["outcome"] == "confirmed"
    assert summary["display_name"] == "Red Fox"
    assert summary["scientific_name"] == "Vulpes vulpes"
    assert summary["source_kind"] == "motion"
    assert summary["has_snapshot"] is True
    assert summary["has_clip"] is True
    assert summary["decision_reason"] == "crop_too_small"

    crop_step = next(step for step in body["steps"] if step["stage"] == "crop")
    assert crop_step["status"] == "veto"
    assert crop_step["data"]["effective_crop_long_edge_px"] == 51.2
    assert crop_step["data"]["auto_naming_min_long_edge_px"] == AUTO_NAMING_MIN_LONG_EDGE
    assert crop_step["data"]["meets_auto_naming_floor"] is False

    evidence = body["evidence"]
    assert evidence["automatic_check"]["effective_crop_long_edge_px"] == 51.2
    assert evidence["automatic_check"]["auto_naming_min_long_edge_px"] == AUTO_NAMING_MIN_LONG_EDGE
    assert evidence["automatic_check"]["mass"]["animal"] == 0.91
    assert evidence["motion_source"]["detector_score"] == 0.81
    assert evidence["owner_identification"]["scientific_name"] == "Vulpes vulpes"
    assert evidence["kept_media"]["clip_state"] == "kept"


@pytest.mark.asyncio
async def test_recorded_steps_sanitize_merge_cap_and_prune(client: httpx.AsyncClient, monkeypatch):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.frigate.mqtt_password = "ultra-secret-mqtt-pass"
    event_id = f"1797783641.live-{uuid.uuid4().hex[:6]}"
    await _seed_bird_detection(event_id)

    ok = await capture_diagnostics_service.record_step(
        "bird",
        event_id,
        stage="second_opinion",
        status="ok",
        title="Second opinion checked",
        summary="Read /data/models/alt.onnx with ultra-secret-mqtt-pass",
        duration_ms=42.5,
        data={
            "api_key": "raw-api-key",
            "model_path": "/config/models/alt.onnx",
            "url": "https://user:pw@frigate.local/api/events/1?token=abc",
        },
    )
    assert ok is True

    resp = await client.get(f"/api/diagnostics/captures/bird/{event_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["trace_source"] == "hybrid"
    assert body["trace_truncated"] is False

    so_step = next(step for step in body["steps"] if step["stage"] == "second_opinion")
    assert "ultra-secret-mqtt-pass" not in (so_step["summary"] or "")
    assert "/data/models/alt.onnx" not in (so_step["summary"] or "")
    assert REDACTED_VALUE in (so_step["summary"] or "")
    assert REDACTED_PATH in (so_step["summary"] or "")
    assert so_step["data"]["api_key"] == REDACTED_VALUE
    assert "/config/models/alt.onnx" not in so_step["data"]["model_path"]
    assert "pw" not in so_step["data"]["url"]
    assert "abc" not in so_step["data"]["url"]

    # Recording beyond MAX_STEPS_PER_CAPTURE caps returned steps and marks trace_truncated=True.
    extra_steps = [
        {
            "stage": "policy",
            "status": "info",
            "title": f"Extra step {i}",
            "summary": f"Step {i}",
            "data": {"index": i},
        }
        for i in range(MAX_STEPS_PER_CAPTURE + 5)
    ]
    await capture_diagnostics_service.record_steps("bird", event_id, extra_steps)

    capped_resp = await client.get(f"/api/diagnostics/captures/bird/{event_id}")
    assert capped_resp.status_code == 200
    capped_body = capped_resp.json()
    assert capped_body["trace_truncated"] is True
    recorded_count = sum(1 for step in capped_body["steps"] if step["id"].startswith("trace:"))
    assert recorded_count == MAX_STEPS_PER_CAPTURE

    # Pruning removes rows older than the retention window while preserving fresh ones.
    old_ts = datetime.now(timezone.utc) - timedelta(days=20)
    await capture_diagnostics_service.record_step(
        "bird",
        "prune-target-event",
        stage="frigate",
        status="info",
        title="Old trace",
        recorded_at=old_ts,
    )
    pruned = await capture_diagnostics_service.prune_older_than(days=14)
    assert pruned >= 1
    async with get_db() as db:
        remaining_old, _ = await CaptureDiagnosticsRepository(db).list_steps("bird", "prune-target-event")
        remaining_fresh, _ = await CaptureDiagnosticsRepository(db).list_steps("bird", event_id)
    assert remaining_old == []
    assert len(remaining_fresh) == MAX_STEPS_PER_CAPTURE

    # Best-effort recording MUST NEVER raise when DB access fails.
    def failing_db():
        raise RuntimeError("db unavailable")

    monkeypatch.setattr("app.services.capture_diagnostics_service.get_db", failing_db)
    assert (
        await capture_diagnostics_service.record_step(
            "bird",
            event_id,
            stage="policy",
            status="info",
            title="Must not raise",
        )
        is False
    )


@pytest.mark.asyncio
async def test_garden_block_capture_and_retention_delete_traces(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    capture_id = await _seed_garden_capture()

    await capture_diagnostics_service.record_step(
        "garden",
        capture_id,
        stage="classification",
        status="ok",
        title="Recorded check",
        data={"outcome": "animal"},
    )
    async with get_db() as db:
        rows, _ = await CaptureDiagnosticsRepository(db).list_steps("garden", capture_id)
        assert len(rows) == 1

        blocked = await GardenRepository(db).block_capture(capture_id)
        assert blocked is True
        rows_after, _ = await CaptureDiagnosticsRepository(db).list_steps("garden", capture_id)
        assert rows_after == []

    # Blocked capture returns 404.
    resp = await client.get(f"/api/diagnostics/captures/garden/{capture_id}")
    assert resp.status_code == 404

    # Garden age-based retention also deletes associated traces.
    old_event_id = f"old-garden-{uuid.uuid4().hex[:8]}"
    async with get_db() as db:
        repo = GardenRepository(db)
        assert await repo.capture(old_event_id, "patio", "animal", "2024-01-01T00:00:00", True) is True
        old_capture = await repo.find_by_frigate_event(old_event_id)
        assert old_capture is not None
        old_capture_id = old_capture.id

    await capture_diagnostics_service.record_step(
        "garden",
        old_capture_id,
        stage="trigger",
        status="ok",
        title="Old garden capture",
    )
    async with get_db() as db:
        await GardenRepository(db).delete_older_than(datetime(2025, 1, 1, 0, 0, 0))
        old_rows, _ = await CaptureDiagnosticsRepository(db).list_steps("garden", old_capture_id)
        assert old_rows == []


@pytest.mark.asyncio
async def test_garden_automatic_review_never_retains_traces_on_human_rejected(monkeypatch):
    from unittest.mock import AsyncMock
    from app.services import garden_automatic_review as review_module
    from app.services.garden_automatic_review import GardenAutomaticReviewService
    from app.services.garden_identification import GardenIdentificationService

    image_bytes = b"\xff\xd8\xff\xe0human-test-jpeg\xff\xd9"
    image_sha = _sha256(image_bytes)
    start_ts = time.time() - 3600.0 + float(uuid.uuid4().int % 600)
    source = MotionSource(
        camera="patio",
        clip_start=start_ts,
        clip_end=start_ts + 10.0,
        frame_index=2,
        frame_offset=1.0,
        clip_sha256=_sha256(b"clip-h"),
        image_sha256=image_sha,
        detector_sha256=_sha256(b"det-h"),
        detector_score=0.77,
        animal_confidence=0.6,
        box_xywh=(0.1, 0.1, 0.3, 0.4),
    )
    async with get_db() as db:
        capture_id = await GardenRepository(db).capture_motion(source, image_bytes)
        assert capture_id is not None

    # Seed a pre-existing trace row to confirm human_rejected removes it too.
    await capture_diagnostics_service.record_step(
        "garden",
        capture_id,
        stage="trigger",
        status="ok",
        title="Pre-existing trace",
    )

    pkg_sha = _sha256(b"pkg-h")
    model_sha = _sha256(b"mod-h")
    fake_bundle = {"package_sha256": pkg_sha, "model_sha256": {"4.0.3a": model_sha}, "outputs": []}

    isolated_ident = GardenIdentificationService()
    monkeypatch.setattr(review_module, "garden_identification_service", isolated_ident)
    monkeypatch.setattr(isolated_ident, "error", None)
    monkeypatch.setattr(isolated_ident, "busy", False)
    monkeypatch.setattr(isolated_ident, "ensure_model", AsyncMock())
    monkeypatch.setattr(isolated_ident, "settle_worker", AsyncMock())
    monkeypatch.setattr(isolated_ident.catalog, "load", lambda: fake_bundle)
    monkeypatch.setattr("app.services.garden_automatic_review.garden_collection_cameras", lambda: ["patio"])
    monkeypatch.setattr("app.services.garden_automatic_review.bird_work_pending", lambda _p: False)
    monkeypatch.setattr(
        "app.services.garden_automatic_review.garden_motion_service.clear_cameras",
        AsyncMock(return_value={"patio"}),
    )
    monkeypatch.setattr(
        "app.services.garden_automatic_review.garden_motion_service._camera_clear",
        AsyncMock(return_value=True),
    )
    monkeypatch.setattr(
        "app.services.garden_automatic_review.garden_capture_service.snapshot",
        AsyncMock(return_value=image_bytes),
    )
    monkeypatch.setattr("app.services.garden_automatic_review.broadcaster.broadcast", AsyncMock())

    svc = GardenAutomaticReviewService()
    monkeypatch.setattr(
        svc.runtime,
        "run",
        AsyncMock(
            return_value=(
                {
                    "package_sha256": pkg_sha,
                    "frame_size": [1920, 1080],
                    "devices": ["CPU"],
                    "predictions": [],
                    "assessment": {
                        "mass": {"bird": 0.0, "animal": 0.05, "human": 0.90, "non_animal": 0.05, "other": 0.0},
                        "human_winner": True,
                    },
                },
                "cpu",
            )
        ),
    )

    await svc._check_next()

    async with get_db() as db:
        assert await GardenRepository(db).get(capture_id) is None
        rows, _ = await CaptureDiagnosticsRepository(db).list_steps("garden", capture_id)
        assert rows == []


@pytest.mark.asyncio
async def test_bird_deletion_and_retention_delete_traces(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    event_a = f"1797783641.del-{uuid.uuid4().hex[:6]}"
    event_b = f"1797783641.old-{uuid.uuid4().hex[:6]}"
    event_c = f"1797783641.new-{uuid.uuid4().hex[:6]}"

    await _seed_bird_detection(event_a, detection_time=datetime(2026, 12, 20, 12, 0, 0))
    await _seed_bird_detection(event_b, detection_time=datetime(2026, 1, 1, 12, 0, 0))
    await _seed_bird_detection(event_c, detection_time=datetime(2026, 12, 20, 13, 0, 0))

    for ev in (event_a, event_b, event_c):
        await capture_diagnostics_service.record_step(
            "bird",
            ev,
            stage="classification",
            status="ok",
            title="Classified",
        )

    async with get_db() as db:
        det_repo = DetectionRepository(db)
        trace_repo = CaptureDiagnosticsRepository(db)

        assert await det_repo.delete_by_frigate_event(event_a) is True
        assert (await trace_repo.list_steps("bird", event_a))[0] == []

        deleted = await det_repo.delete_older_than(datetime(2026, 6, 1, 0, 0, 0))
        assert deleted >= 1
        assert (await trace_repo.list_steps("bird", event_b))[0] == []
        assert len((await trace_repo.list_steps("bird", event_c))[0]) == 1

    assert (await client.get(f"/api/diagnostics/captures/bird/{event_a}")).status_code == 404
    assert (await client.get(f"/api/diagnostics/captures/bird/{event_b}")).status_code == 404
    assert (await client.get(f"/api/diagnostics/captures/bird/{event_c}")).status_code == 200


@pytest.mark.asyncio
async def test_bird_capture_diagnostics_preserves_all_evidence_sections_for_rich_capture(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.frigate.camera_audio_mapping = {"feeder-north": "birdnet-patio"}
    event_id = f"1797783641.rich-{uuid.uuid4().hex[:6]}"
    observed = datetime(2026, 12, 20, 14, 30, 0)

    await _seed_bird_detection(event_id, detection_time=observed)
    async with get_db() as db:
        repo = DetectionRepository(db)
        await repo.update_video_classification(
            frigate_event=event_id,
            label="Erithacus rubecula",
            score=0.95,
            index=12,
            status="completed",
            provider="intel_gpu",
            backend="openvino",
            model_id="eva02_large_inat21",
            input_source="frigate_clip",
            diagnostics={
                "frames_analyzed": 10,
                "duration_ms": 612.4,
                "clip_variant": "event",
                "frame_scores": [0.85 + i * 0.01 for i in range(10)],
                "per_frame": [
                    {
                        "frame_index": idx * 3,
                        "offset_seconds": round(idx * 0.4, 2),
                        "decode_ms": 11.2,
                        "crop_ms": 8.4,
                        "infer_ms": 41.5,
                        "crop_box": [0.1, 0.12, 0.35, 0.42],
                        "top_k": [
                            {"label": "Erithacus rubecula", "score": round(0.84 + idx * 0.01, 3)},
                            {"label": "Turdus merula", "score": 0.08},
                        ],
                    }
                    for idx in range(10)
                ],
                "worker_metrics": {"decode_ms": 112.0, "crop_ms": 84.5, "infer_ms": 415.9},
            },
        )
        await repo.replace_video_top_frames(
            event_id,
            [
                {
                    "clip_variant": "event",
                    "frame_index": idx * 3,
                    "frame_offset_seconds": round(idx * 0.4, 2),
                    "frame_score": round(0.82 + idx * 0.015, 3),
                    "top_label": "Erithacus rubecula",
                    "top_score": round(0.84 + idx * 0.014, 3),
                    "rank": idx + 1,
                }
                for idx in range(10)
            ],
        )
        await repo.replace_snapshot_candidates(
            event_id,
            [
                {
                    "candidate_id": f"cand-{idx + 1}",
                    "frame_index": idx * 2,
                    "frame_offset_seconds": round(idx * 0.35, 2),
                    "source_mode": "clip",
                    "clip_variant": "event",
                    "crop_box": [0.1, 0.12, 0.35, 0.42],
                    "crop_confidence": round(0.80 + idx * 0.01, 3),
                    "crop_strategy": "detector",
                    "classifier_label": "Erithacus rubecula",
                    "classifier_score": round(0.83 + idx * 0.01, 3),
                    "ranking_score": round(0.85 + idx * 0.01, 3),
                    "selected": idx == 0,
                    "snapshot_source": "video_frame",
                }
                for idx in range(12)
            ],
        )
        await db.execute(
            """
            UPDATE detections
            SET ai_analysis = ?,
                ai_analysis_timestamp = ?,
                weather_cloud_cover = ?,
                weather_wind_speed = ?,
                weather_wind_direction = ?,
                weather_precipitation = ?,
                weather_rain = ?,
                weather_snowfall = ?,
                illuminance_lux = ?
            WHERE frigate_event = ?
            """,
            (
                "European Robin perched on the north feeder tray.",
                serialize_storage_datetime(observed + timedelta(seconds=15)),
                65.0,
                11.4,
                210.0,
                0.0,
                0.0,
                0.0,
                4200.0,
                event_id,
            ),
        )
        for idx in range(9):
            await db.execute(
                """
                INSERT INTO audio_detections (timestamp, species, scientific_name, confidence, sensor_id, is_hidden)
                VALUES (?, ?, ?, ?, ?, 0)
                """,
                (
                    serialize_storage_datetime(observed + timedelta(seconds=10 + idx)),
                    "European Robin",
                    "Erithacus rubecula",
                    round(0.75 + idx * 0.02, 2),
                    "birdnet-patio",
                ),
            )
        await db.commit()

    resp = await client.get(f"/api/diagnostics/captures/bird/{event_id}")
    assert resp.status_code == 200, resp.text
    evidence = resp.json()["evidence"]

    expected_keys = {
        "detection",
        "frigate",
        "classification",
        "video",
        "audio",
        "media",
        "weather",
        "ai_analysis",
    }
    assert expected_keys.issubset(set(evidence.keys()))
    assert "_truncated" not in evidence
    assert len(evidence["video"]["top_frames"]) == 10
    assert len(evidence["media"]["snapshot_candidates"]) == 12
    assert evidence["weather"]["temperature"] == 7.5
    assert evidence["weather"]["condition"] == "Cloudy"
    assert evidence["ai_analysis"]["available"] is True
    assert evidence["ai_analysis"]["timestamp"].endswith("Z")

    def _assert_no_truncation(node):
        if isinstance(node, dict):
            assert "_truncated" not in node
            for val in node.values():
                _assert_no_truncation(val)
        elif isinstance(node, list):
            for item in node:
                assert item != "[truncated]"
                _assert_no_truncation(item)

    _assert_no_truncation(evidence)
