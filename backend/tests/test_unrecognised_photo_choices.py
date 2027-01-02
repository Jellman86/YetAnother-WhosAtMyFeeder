"""A crop that neither the bird finder nor the species model recognises is not a photo choice (#1394)."""

from io import BytesIO
import json
from uuid import uuid4

import httpx
from PIL import Image
import pytest
import pytest_asyncio

from app.database import get_db
from app.main import app
from app.repositories.detection_repository import Detection, DetectionRepository
from app.services import high_quality_snapshot_service as hq
from app.services import unrecognised_crops
from app.services.media_cache import media_cache
from app.services.unrecognised_crops import unrecognised_crop_ids
from app.utils.api_datetime import utc_naive_now


def crop(name: str, label: str | None, score: float, found: float, **changes) -> dict:
    return {
        "candidate_id": name,
        "frame_index": 26,
        "frame_offset_seconds": 1.0,
        "source_mode": "model_crop",
        "clip_variant": "event",
        "crop_box": [10, 10, 80, 80],
        "crop_confidence": found,
        "crop_strategy": "multi_native",
        "classifier_label": label,
        "classifier_score": score,
        "ranking_score": score,
        "selected": False,
        "snapshot_source": "hq_candidate_model_crop",
        **changes,
    }


# The capture reported in #1394: a good whole frame, and crops of fat, seeds and the feeder's edge.
WHOLE_FRAME = crop("whole", "Parus major", 0.895, 0.9, source_mode="full_frame", crop_box=None, selected=True)
OBJECTS = [
    crop("fat", "Unknown", 0.909, 0.041),
    crop("seeds", "Unknown", 0.776, 0.022),
    crop("edge", "Unknown", 0.711, 0.083, crop_strategy="sliced_2x2"),
]


@pytest_asyncio.fixture
async def listed():
    """Store a visit with the given crops and return what the photo picker is offered."""
    events: list[str] = []

    async def read(crops: list[dict], *, name: str = "Parus major", counted: str | None = None) -> dict:
        event = "unrecognised-" + uuid4().hex
        events.append(event)
        async with get_db() as db:
            repository = DetectionRepository(db)
            await repository.create(
                Detection(
                    detection_time=utc_naive_now(),
                    detection_index=0,
                    score=0.9,
                    display_name=name,
                    category_name=name,
                    frigate_event=event,
                    camera_name="test",
                )
            )
            await repository.replace_snapshot_candidates(event, crops)
            if counted is not None:
                await db.execute(
                    """INSERT INTO bird_observations
                       (frigate_event, bird_index, candidate_id, clip_variant, frame_index, crop_box_json,
                        detector_confidence, species, classifier_label, classifier_score)
                       VALUES (?, 0, ?, 'event', 26, ?, 0.1, 'Unknown Bird', 'Unknown', 0.7)""",
                    (event, counted, json.dumps([10, 10, 80, 80])),
                )
                await db.commit()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(f"/api/frigate/{event}/snapshot/candidates")
        assert response.status_code == 200
        async with get_db() as db:
            stored = await DetectionRepository(db).list_snapshot_candidates(event)
        assert {row["candidate_id"] for row in stored} == {row["candidate_id"] for row in crops}
        return response.json()

    yield read
    async with get_db() as db:
        for event in events:
            for table in ("bird_observations", "snapshot_candidates", "detections"):
                await db.execute(f"DELETE FROM {table} WHERE frigate_event = ?", (event,))
        await db.commit()


def ids(listing: dict) -> set[str]:
    return {candidate["candidate_id"] for candidate in listing["candidates"]}


@pytest.mark.asyncio
async def test_photo_picker_leaves_out_crops_of_food_and_feeder_parts(listed):
    assert ids(await listed([WHOLE_FRAME, *OBJECTS])) == {"whole"}


@pytest.mark.asyncio
async def test_photo_picker_keeps_faint_birds_the_finder_almost_missed(listed):
    faint = [
        crop("same-bird", "Parus major", 0.98, 0.02),
        crop("other-bird", "Passer montanus", 0.36, 0.1),
        crop("clear-but-unnamed", "Unknown", 0.9, 0.6),
    ]

    assert ids(await listed([WHOLE_FRAME, *faint, *OBJECTS])) == {"whole", *(item["candidate_id"] for item in faint)}


@pytest.mark.asyncio
async def test_photo_in_use_is_always_listed(listed):
    in_use = {**OBJECTS[0], "selected": True}

    assert "fat" in ids(await listed([{**WHOLE_FRAME, "selected": False}, in_use, *OBJECTS[1:]]))


@pytest.mark.asyncio
async def test_crop_of_a_counted_bird_is_listed_so_the_count_can_be_reviewed(listed):
    assert ids(await listed([WHOLE_FRAME, *OBJECTS], counted="edge")) == {"whole", "edge"}


@pytest.mark.asyncio
async def test_naming_the_visit_brings_back_the_crops_of_that_animal(listed):
    squirrel = crop("squirrel", "Sciurus carolinensis", 0.45, 0.05)

    assert "squirrel" not in ids(await listed([WHOLE_FRAME, squirrel]))
    assert "squirrel" in ids(await listed([WHOLE_FRAME, squirrel], name="Sciurus carolinensis"))


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["auto_best", "model_crop"])
async def test_choosing_a_photo_by_kind_never_picks_a_crop_that_is_not_offered(listed, mode):
    # Nothing is selected after going back to the recorded photo, so the highest-ranked choice is taken.
    faint_bird = crop("bird", "Parus major", 0.5, 0.1)
    photo = BytesIO()
    Image.new("RGB", (64, 48), "green").save(photo, format="JPEG")
    event = (await listed([{**WHOLE_FRAME, "selected": False}, faint_bird, *OBJECTS]))["event_id"]
    for name in ("whole", "bird", "fat"):
        await media_cache.cache_snapshot(f"{event}__{name}", photo.getvalue(), source="snapshot_candidate")
    async with get_db() as db:
        await db.execute(
            "UPDATE snapshot_candidates SET image_ref = frigate_event || '__' || candidate_id WHERE frigate_event = ?",
            (event,),
        )
        await db.commit()

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(f"/api/frigate/{event}/snapshot/apply", json={"mode": mode})
    assert response.status_code == 200, response.text
    assert response.json()["applied_candidate_id"] == {"auto_best": "whole", "model_crop": "bird"}[mode]


@pytest.mark.asyncio
async def test_without_the_bird_list_a_named_crop_is_kept(monkeypatch):
    class NoReference:
        available = False

        def lookup(self, _label):
            return None

    monkeypatch.setattr(unrecognised_crops, "species_reference", NoReference())
    crops = [crop("seal", "Halichoerus grypus", 0.3, 0.02), OBJECTS[0]]

    assert await unrecognised_crop_ids(crops, visit_species=["Parus major"]) == {"fat"}


def test_an_unrecognised_crop_never_takes_a_real_photo_choice_place():
    service = hq.HighQualitySnapshotService()
    birds = [crop(f"bird{index}", "Parus major", 0.9 - index * 0.01, 0.8) for index in range(16)]
    final_object = crop("final-object", "Halichoerus grypus", 0.1, 0.02, clip_variant="frigate_snapshot")
    clip_object = crop("clip-object", "Thamnophis sirtalis", 0.95, 0.03)

    saved = service._select_persisted_candidates(
        [clip_object, *birds, final_object],
        selected_candidate=birds[0],
        unrecognised_ids=frozenset({"final-object", "clip-object"}),
    )

    assert {item["candidate_id"] for item in saved} == {item["candidate_id"] for item in birds}


def test_an_unrecognised_crop_is_still_saved_as_evidence_when_there_is_room():
    service = hq.HighQualitySnapshotService()
    birds = [crop(f"bird{index}", "Parus major", 0.9 - index * 0.01, 0.8) for index in range(14)]
    objects = [crop(f"object{index}", "Halichoerus grypus", 0.1, 0.02) for index in range(5)]

    saved = service._select_persisted_candidates(
        [*birds, *objects],
        selected_candidate=birds[0],
        unrecognised_ids=frozenset(item["candidate_id"] for item in objects),
    )

    assert len(saved) == hq.HQ_MAX_PERSISTED_CANDIDATES
    assert {item["candidate_id"] for item in birds} < {item["candidate_id"] for item in saved}


@pytest.mark.asyncio
async def test_a_full_scan_saves_another_photo_of_the_bird_before_a_crop_of_an_ornament(monkeypatch):
    service = hq.HighQualitySnapshotService()
    birds = [
        crop(f"bird{index}", "Parus major", 0.9 - index * 0.01, 0.8, frame_index=index, image_bytes=b"jpeg")
        for index in range(hq.HQ_MAX_PERSISTED_CANDIDATES)
    ]
    ornament = crop("ornament", "Halichoerus grypus", 0.1, 0.02, image_bytes=b"jpeg")

    async def as_scored(candidate):
        return dict(candidate)

    monkeypatch.setattr(service, "_score_snapshot_candidate", as_scored)

    bundle = await service._score_and_select_snapshot_candidates(
        "no-such-visit", [*birds, ornament], include_additional_birds=False
    )

    assert {item["candidate_id"] for item in bundle["candidates"]} == {item["candidate_id"] for item in birds}
