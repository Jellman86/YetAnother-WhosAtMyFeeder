"""The Record's photo choice in use is one identity for the strip, its checkmark and removal (#1131).

An earlier photograph keeps the source of the photo it was, which is often the camera's own
snapshot. Choosing it must mark and protect that earlier photograph, not the camera's snapshot.
"""

import hashlib
import json
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

from fastapi import HTTPException
from PIL import Image
import pytest
import pytest_asyncio

from app.auth import AuthContext
from app.config import settings
from app.database import get_db
from app.repositories.detection_repository import AS_RECORDED_CANDIDATE_ID, Detection, DetectionRepository
from app.routers import proxy
from app.services import high_quality_snapshot_service as hq_module
from app.services import media_cache as cache_module
from app.services.archive_service import archive_service
from app.utils.api_datetime import utc_naive_now

OWNER = AuthContext("owner")


def jpeg(color: str) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (200, 200), color).save(buffer, "JPEG")
    return buffer.getvalue()


def choice(event: str, kind: str, color: str, *, source: str, selected: bool = False, **fields) -> dict:
    image = jpeg(color)
    if kind == "retained":
        identity = f"{event}__retained_snapshot__{hashlib.sha256(image).hexdigest()[:12]}"
        shape = {"source_mode": "retained_photo", "clip_variant": "retained_snapshot", "frame_index": 0}
    else:
        identity = f"{event}__full_frame__f150__{color}"
        shape = {"source_mode": "full_frame", "clip_variant": "event", "frame_index": 150}
    return {
        "candidate_id": identity,
        **shape,
        "classifier_label": None,
        "classifier_score": None,
        "ranking_score": 0 if kind == "retained" else 1,
        "image_bytes": image,
        "image_ref": identity + "__image",
        "content_sha256": hashlib.sha256(image).hexdigest(),
        "selected": selected,
        "snapshot_source": source,
        **fields,
    }


@pytest_asyncio.fixture
async def record(tmp_path, monkeypatch):
    """A visit whose scene replaced the camera's snapshot and kept an earlier photograph."""
    event = "saved-photo-" + uuid4().hex
    monkeypatch.setattr(settings.media_cache, "high_quality_event_snapshots", True)
    for name, path in (
        ("CACHE_BASE_DIR", tmp_path),
        ("SNAPSHOTS_DIR", tmp_path / "snapshots"),
        ("CLIPS_DIR", tmp_path / "clips"),
        ("PREVIEWS_DIR", tmp_path / "previews"),
    ):
        monkeypatch.setattr(cache_module, name, path)
    cache = cache_module.MediaCacheService()
    monkeypatch.setattr(cache_module, "media_cache", cache)
    monkeypatch.setattr(hq_module, "media_cache", cache)
    camera_original = jpeg("blue")
    monkeypatch.setattr(proxy.frigate_client, "get_snapshot", AsyncMock(return_value=camera_original))
    monkeypatch.setattr(
        proxy.frigate_client, "get_snapshot_with_error", AsyncMock(return_value=(camera_original, None))
    )
    monkeypatch.setattr(archive_service, "refresh_photograph", AsyncMock())
    earlier = choice(event, "retained", "red", source="frigate_snapshot")
    scene = choice(event, "scene", "green", source="hq_candidate_full_frame", selected=True)
    async with get_db() as db:
        repo = DetectionRepository(db)
        await repo.create(
            Detection(
                detection_time=utc_naive_now(),
                detection_index=0,
                score=0.9,
                display_name="Great Tit",
                category_name="Great Tit",
                frigate_event=event,
                camera_name="test",
            )
        )
    record = SimpleNamespace(event=event, cache=cache, earlier=earlier, scene=scene, camera_original=camera_original)
    await store(record, [earlier, scene])
    await cache.cache_snapshot(event, scene["image_bytes"], source=scene["snapshot_source"])
    yield record
    async with get_db() as db:
        await db.execute("DELETE FROM detections WHERE frigate_event=?", (event,))
        await db.execute("DELETE FROM snapshot_candidates WHERE frigate_event=?", (event,))
        await db.execute("DELETE FROM snapshot_candidate_dismissals WHERE frigate_event=?", (event,))
        await db.commit()


async def store(record, rows: list[dict]) -> None:
    for row in rows:
        await record.cache.cache_snapshot(row["image_ref"], row["image_bytes"], source="snapshot_candidate")
    async with get_db() as db:
        await DetectionRepository(db).replace_snapshot_candidates(
            record.event, [{key: value for key, value in row.items() if key != "image_bytes"} for row in rows]
        )


def listing_request() -> MagicMock:
    request = MagicMock()
    request.url_for.side_effect = lambda name, **kwargs: SimpleNamespace(path=f"/api/{name}/{kwargs['candidate_id']}")
    request.headers = {}
    return request


async def listing(record):
    return await proxy.get_snapshot_candidates(listing_request(), event_id=record.event, auth=OWNER)


async def use(record, candidate_id: str | None):
    mode = "candidate" if candidate_id else "revert_original"
    return await proxy.apply_snapshot_candidate(
        proxy.SnapshotApplyRequest(mode=mode, candidate_id=candidate_id), event_id=record.event, auth=OWNER
    )


async def remove(record, candidate_id: str, *, dismissed: bool = True, expected: dict[str, str] | None = None):
    return await proxy.dismiss_snapshot_candidate(
        listing_request(),
        proxy.SnapshotDismissRequest(dismissed=dismissed, expected_content_identities=expected),
        event_id=record.event,
        candidate_id=candidate_id,
        auth=OWNER,
    )


async def assert_refused(record, candidate_id: str) -> None:
    with pytest.raises(HTTPException) as refused:
        await remove(record, candidate_id)
    assert refused.value.status_code == 409


async def hidden_ids(record) -> set[str]:
    async with get_db() as db:
        rows = await DetectionRepository(db).list_snapshot_candidates(record.event)
    return {row["candidate_id"] for row in rows if row["photo_hidden"]}


@pytest.mark.asyncio
async def test_using_an_earlier_camera_photo_lists_that_photo_as_the_one_in_use(record):
    applied = await use(record, record.earlier["candidate_id"])
    assert applied.applied_candidate_id == record.earlier["candidate_id"]

    listed = await listing(record)

    assert listed.current_source == "frigate_snapshot"
    assert listed.current_candidate_id == record.earlier["candidate_id"]
    assert await record.cache.get_snapshot(record.event) == record.earlier["image_bytes"]


@pytest.mark.asyncio
async def test_the_earlier_photo_in_use_cannot_be_removed(record):
    await use(record, record.earlier["candidate_id"])

    await assert_refused(record, record.earlier["candidate_id"])

    assert await hidden_ids(record) == set()
    assert await record.cache.get_snapshot(record.event) == record.earlier["image_bytes"]


@pytest.mark.asyncio
async def test_the_camera_snapshot_can_be_removed_and_undone_while_an_earlier_photo_is_in_use(record):
    await use(record, record.earlier["candidate_id"])

    removed = await remove(record, AS_RECORDED_CANDIDATE_ID)
    assert removed.as_recorded_dismissed is True
    assert removed.current_candidate_id == record.earlier["candidate_id"]
    targets = {target.candidate_id: target.content_identity for target in removed.changed_dismissals}
    assert targets == {AS_RECORDED_CANDIDATE_ID: AS_RECORDED_CANDIDATE_ID}

    restored = await remove(record, AS_RECORDED_CANDIDATE_ID, dismissed=False, expected=targets)
    assert restored.as_recorded_dismissed is False
    assert restored.current_candidate_id == record.earlier["candidate_id"]
    assert await record.cache.get_snapshot(record.event) == record.earlier["image_bytes"]


@pytest.mark.asyncio
async def test_protection_moves_back_to_the_camera_snapshot_after_reverting_to_it(record):
    await use(record, record.earlier["candidate_id"])
    await use(record, None)

    listed = await listing(record)
    assert listed.current_source == "frigate_snapshot"
    assert listed.current_candidate_id is None
    await assert_refused(record, AS_RECORDED_CANDIDATE_ID)

    removed = await remove(record, record.earlier["candidate_id"])
    targets = {target.candidate_id: target.content_identity for target in removed.changed_dismissals}
    assert targets == {record.earlier["candidate_id"]: record.earlier["content_sha256"]}
    await remove(record, record.earlier["candidate_id"], dismissed=False, expected=targets)
    assert await hidden_ids(record) == set()


@pytest.mark.asyncio
async def test_choosing_one_of_two_earlier_camera_photos_marks_and_protects_only_that_one(record):
    second = choice(record.event, "retained", "yellow", source="frigate_snapshot")
    await store(record, [record.earlier, second, record.scene])

    await use(record, second["candidate_id"])

    assert (await listing(record)).current_candidate_id == second["candidate_id"]
    await assert_refused(record, second["candidate_id"])
    removed = await remove(record, record.earlier["candidate_id"])
    assert [target.candidate_id for target in removed.changed_dismissals] == [record.earlier["candidate_id"]]
    assert removed.current_candidate_id == second["candidate_id"]


@pytest.mark.asyncio
async def test_two_unmarked_photos_sharing_the_saved_source_are_both_kept(record):
    """Rows stored before photos had digests cannot be told apart by source, so neither goes."""
    crop_source = "hq_candidate_model_crop"
    live = choice(record.event, "scene", "purple", source=crop_source, content_sha256=None)
    kept = choice(record.event, "retained", "orange", source=crop_source, content_sha256=None)
    unrelated = {**record.scene, "selected": False}
    await store(record, [kept, live, unrelated])
    await record.cache.cache_snapshot(record.event, jpeg("white"), source=crop_source)

    listed = await listing(record)

    assert listed.current_candidate_id is None
    await assert_refused(record, live["candidate_id"])
    await assert_refused(record, kept["candidate_id"])
    removed = await remove(record, unrelated["candidate_id"])
    assert [target.candidate_id for target in removed.changed_dismissals] == [unrelated["candidate_id"]]


@pytest.mark.asyncio
async def test_a_record_saved_before_choices_were_named_follows_its_marked_photo(record):
    await use(record, record.earlier["candidate_id"])
    sidecar_path = record.cache._snapshot_metadata_path(record.event)
    legacy = json.loads(sidecar_path.read_text())
    legacy.pop("manual_candidate_id")
    sidecar_path.write_text(json.dumps(legacy))

    assert (await listing(record)).current_candidate_id == record.earlier["candidate_id"]
    await assert_refused(record, record.earlier["candidate_id"])
    removed = await remove(record, AS_RECORDED_CANDIDATE_ID)
    assert removed.as_recorded_dismissed is True


@pytest.mark.asyncio
async def test_a_record_reverted_before_choices_were_named_keeps_the_camera_snapshot_protected(record):
    await use(record, None)
    sidecar_path = record.cache._snapshot_metadata_path(record.event)
    legacy = json.loads(sidecar_path.read_text())
    legacy.pop("manual_candidate_id")
    sidecar_path.write_text(json.dumps(legacy))

    assert (await listing(record)).current_candidate_id is None
    await assert_refused(record, AS_RECORDED_CANDIDATE_ID)


@pytest.mark.asyncio
async def test_a_refresh_that_overlaps_the_choice_cannot_unprotect_the_photo_in_use(record):
    await use(record, record.earlier["candidate_id"])
    # A candidate refresh that read the rows before the choice commits them afterwards.
    await store(record, [{**record.earlier, "selected": False}, {**record.scene, "selected": True}])

    listed = await listing(record)

    assert listed.current_candidate_id == record.earlier["candidate_id"]
    await assert_refused(record, record.earlier["candidate_id"])
    assert await hidden_ids(record) == set()
    assert await record.cache.get_snapshot(record.event) == record.earlier["image_bytes"]
