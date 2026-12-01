"""Blocking a suggestion rejects one identification and keeps the capture."""

import asyncio
import json
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.config import settings
from app.database import close_db, get_db, init_db
from app.main import app
from app.repositories.detection_repository import DetectionRepository
from app.services import detection_service as detection_module
from app.utils.api_datetime import serialize_storage_datetime, utc_naive_now

REJECTED = "Onychognathus tristramii"
REAL_BIRD = "Parus major"
PHOTO_INPUT = '{"source":"recording_frame","supporting_frames":2}'


@pytest.fixture(autouse=True)
def clean_settings(monkeypatch):
    monkeypatch.setattr(settings.classification, "blocked_species", [])
    monkeypatch.setattr(settings.classification, "blocked_labels", [])
    monkeypatch.setattr(settings.classification, "threshold", 0.6)
    from app.routers import events

    monkeypatch.setattr(events, "batch_check_clips", AsyncMock(return_value={}))


@pytest_asyncio.fixture(autouse=True)
async def clean_captures():
    await init_db()
    try:
        async with get_db() as db:
            await db.execute("DELETE FROM detections")
            await db.commit()
        yield
    finally:
        await close_db()


async def seed(event: str, *, age: int = 2, manual: bool = False, hidden: bool = False):
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO detections (frigate_event, camera_name, detection_time, detection_index, score,
                                    display_name, category_name, manual_tagged, is_hidden)
            VALUES (?, 'feeder', ?, 0, 0.2, 'Unknown Bird', 'Unknown Bird', ?, ?)
            """,
            (event, serialize_storage_datetime(utc_naive_now() - timedelta(hours=age)), manual, hidden),
        )
        await db.execute(
            """
            UPDATE detections SET display_name = 'Tristram''s Starling', category_name = ?, scientific_name = ?,
                common_name = 'Tristram''s Starling', taxa_id = 123, score = 0.79, detection_index = 2,
                classification_input_json = ?, video_classification_label = ?, video_classification_score = 0.79,
                video_classification_status = 'completed', audio_confirmed = 1, audio_species = ?, audio_score = 0.8
            WHERE frigate_event = ?
            """,
            (REJECTED, REJECTED, PHOTO_INPUT, REJECTED, REJECTED, event),
        )
        await db.commit()


def client(*, raise_app_exceptions: bool = True):
    return AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=raise_app_exceptions), base_url="http://test"
    )


async def block(event: str, name: str = REJECTED):
    async with client() as api:
        return await api.post(f"/api/events/{event}/block-species", json={"expected_category_name": name})


async def stored(event: str):
    async with get_db() as db:
        return await DetectionRepository(db).get_by_frigate_event(event)


async def rejected(event: str):
    async with get_db() as db:
        rows = await (
            await db.execute(
                """
                SELECT r.classification_json FROM detection_species_rejections r
                JOIN detections d ON r.detection_id = d.id WHERE d.frigate_event = ? ORDER BY r.id
                """,
                (event,),
            )
        ).fetchall()
    return [json.loads(row[0]) for row in rows]


@pytest.mark.asyncio
@pytest.mark.parametrize("hours", [2, 72])
async def test_block_keeps_only_the_selected_capture_as_unconfirmed_unknown_with_rejected_history(hours):
    await seed("other-capture", age=hours + 1)
    await seed("selected-capture", age=hours)
    original = await stored("selected-capture")
    response = await block("selected-capture")
    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved["display_name"] == "Unknown Bird"
    assert saved["scientific_name"] is None
    assert saved["manual_tagged"] is False
    assert saved["audio_confirmed"] is False
    assert saved["video_classification_label"] == REJECTED
    assert saved["video_result_blocked"] is True
    actual = await stored("selected-capture")
    assert actual.detection_time == original.detection_time
    assert actual.species_id is None and actual.taxa_id is None
    assert (await stored("other-capture")).category_name == REJECTED
    assert settings.classification.blocked_species[0].taxa_id == 123
    history = await rejected("selected-capture")
    assert len(history) == 1
    assert history[0]["scientific_name"] == REJECTED
    assert history[0]["score"] == 0.79
    assert history[0]["classification_input"]["supporting_frames"] == 2
    async with get_db() as db:
        first = await DetectionRepository(db).get_snapshot_reading("selected-capture")
    assert first.label == "Unknown Bird"

    assert (await block("selected-capture")).status_code == 200
    assert await rejected("selected-capture") == history
    assert len(settings.classification.blocked_species) == 1
    async with client() as api:
        queue = (await api.get("/api/events/review-queue")).json()
        assert [(item["event"]["frigate_event"], item["reason"]) for item in queue["items"]] == (
            [("selected-capture", "unknown_species")] if hours < 24 else []
        )
        unblocked = await api.post("/api/settings", json={"blocked_species": []})
    assert unblocked.status_code == 200
    assert (await stored("selected-capture")).display_name == "Unknown Bird"
    assert await rejected("selected-capture") == history


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("shown", "manual", "hidden"), [(REAL_BIRD, False, False), (REJECTED, True, False), (REJECTED, False, True)]
)
async def test_stale_confirmation_or_hidden_capture_cannot_block(shown, manual, hidden):
    await seed("stale", manual=manual, hidden=hidden)
    result = await block("stale", shown)
    assert result.status_code == 409
    assert result.json()["detail"]["code"] == "identification_changed"
    assert settings.classification.blocked_species == []
    assert (await stored("stale")).category_name == REJECTED
    assert await rejected("stale") == []


@pytest.mark.asyncio
async def test_failed_settings_save_keeps_identification_and_can_be_retried(monkeypatch):
    await seed("settings-failed")
    async with client(raise_app_exceptions=False) as api:
        with monkeypatch.context() as temporary:
            temporary.setattr(type(settings), "save", AsyncMock(side_effect=OSError("save failed")))
            result = await api.post(
                "/api/events/settings-failed/block-species", json={"expected_category_name": REJECTED}
            )
    assert result.status_code == 500
    assert (await stored("settings-failed")).category_name == REJECTED
    assert await rejected("settings-failed") == []
    assert settings.classification.blocked_species == []
    assert (await block("settings-failed")).status_code == 200


@pytest.fixture
def video(monkeypatch):
    async def names(name, db=None):
        return {"scientific_name": name, "common_name": None, "taxa_id": 123 if name == REJECTED else None}

    monkeypatch.setattr(detection_module.taxonomy_service, "get_names", names)
    monkeypatch.setattr(
        detection_module,
        "_catalog_identity_for_refinement",
        AsyncMock(return_value=MagicMock(species_id=None, model_artifact_id=None, model_output_index=None)),
    )
    from app.services.archive_service import archive_service
    from app.services.audio.audio_service import audio_service

    monkeypatch.setattr(audio_service, "correlate_species", AsyncMock(return_value=(False, None, None)))
    monkeypatch.setattr(archive_service, "refresh_photograph", AsyncMock())
    monkeypatch.setattr(detection_module.broadcaster, "broadcast", AsyncMock())
    service = detection_module.DetectionService(MagicMock())
    monkeypatch.setattr(service, "is_known_nonbird", AsyncMock(return_value=False))
    return service


@pytest.mark.asyncio
async def test_later_video_read_keeps_blocked_name_as_evidence(video):
    await seed("later-video")
    assert (await block("later-video")).status_code == 200
    assert await video.apply_video_result("later-video", REJECTED, 0.95, 3) is False
    actual = await stored("later-video")
    assert actual.display_name == "Unknown Bird"
    assert actual.video_result_blocked is True
    assert actual.video_classification_score == 0.95
    assert (await rejected("later-video"))[0]["score"] == 0.79


@pytest.mark.asyncio
async def test_video_that_passed_the_block_check_cannot_restore_the_rejected_name(video, monkeypatch):
    await seed("in-flight")
    passed_check = asyncio.Event()
    resume_write = asyncio.Event()

    write_primary = DetectionRepository.update_primary_classification

    async def pause_before_write(repo, **fields):
        passed_check.set()
        await resume_write.wait()
        return await write_primary(repo, **fields)

    monkeypatch.setattr(DetectionRepository, "update_primary_classification", pause_before_write)
    analysis = asyncio.create_task(video.apply_video_result("in-flight", REJECTED, 0.95, 3))
    try:
        await asyncio.wait_for(passed_check.wait(), timeout=5)
        assert (await block("in-flight")).status_code == 200
    finally:
        resume_write.set()
        promoted = await analysis
    assert promoted is False
    assert (await stored("in-flight")).display_name == "Unknown Bird"


@pytest.mark.asyncio
async def test_later_video_can_name_the_capture_as_another_species_and_keep_the_rejection(video):
    await seed("different-species")
    assert (await block("different-species")).status_code == 200
    assert await video.apply_video_result("different-species", REAL_BIRD, 0.95, 3) is True
    actual = await stored("different-species")
    assert actual.scientific_name == REAL_BIRD
    assert actual.manual_tagged is False
    assert (await rejected("different-species"))[0]["scientific_name"] == REJECTED


@pytest.mark.asyncio
async def test_block_tells_other_open_tabs_that_the_blocked_list_changed(monkeypatch):
    from app.routers import events

    sent = AsyncMock()
    monkeypatch.setattr(events.broadcaster, "broadcast", sent)
    await seed("first")
    await seed("second")

    assert (await block("first")).status_code == 200
    assert (await block("second")).status_code == 200

    changes = [call.args[0] for call in sent.await_args_list if call.args[0]["type"] == "settings_updated"]
    assert [change["data"]["changed_fields"] for change in changes] == [["blocked_species"]]


@pytest.mark.asyncio
async def test_blocking_a_name_no_lookup_resolved_saves_no_scientific_name():
    """The label is not a scientific name just because nothing else named the bird (#1166)."""
    label = "Tristrams starling"
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO detections (frigate_event, camera_name, detection_time, detection_index, score,
                                    display_name, category_name, classification_input_json)
            VALUES ('unresolved', 'feeder', ?, 0, 0.79, ?, ?, ?)
            """,
            (serialize_storage_datetime(utc_naive_now() - timedelta(hours=2)), label, label, PHOTO_INPUT),
        )
        await db.commit()

    assert (await block("unresolved", label)).status_code == 200

    assert [entry.model_dump() for entry in settings.classification.blocked_species] == [
        {"scientific_name": None, "common_name": label, "taxa_id": None}
    ]
