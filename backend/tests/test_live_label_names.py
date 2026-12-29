"""The bird names a running analysis is shown with, as the record beneath it names them (#1321)."""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
from io import BytesIO
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import pytest_asyncio
from PIL import Image

from app.config import settings
from app.database import get_db, pooled_connection_held
from app.main import app
from app.repositories.detection_repository import Detection, DetectionRepository
from app.services import auto_video_classifier_service as auto
from app.services.auto_video_classifier_service import AutoVideoClassifierService
from app.services.broadcaster import broadcaster
from app.services.detection_presenter import PresentationScope, present_detections
from app.services.detection_service import DetectionService
from app.services.species_reference import species_reference
from app.services.taxonomy.taxonomy_service import taxonomy_service
from app.utils.language import SUPPORTED_LANGUAGES

EVENT = "evt-live-label-names"


@pytest.fixture(autouse=True)
def needs_bundled_names():
    if not species_reference.available:
        pytest.skip("bundled species_reference.db absent")


@pytest.fixture(autouse=True)
def no_outside_lookup(monkeypatch):
    """A name for a running analysis comes from local stores only."""
    lookup = AsyncMock(side_effect=AssertionError("asked the network for a frame's name"))
    monkeypatch.setattr(taxonomy_service, "_lookup_localized_inaturalist", lookup)
    return lookup


@pytest_asyncio.fixture
async def cached_taxonomy():
    """Great tit as a feeder's own taxonomy cache holds it; yields a way to rename it."""

    async def clear() -> None:
        async with get_db() as db:
            await db.execute("DELETE FROM taxonomy_translations WHERE taxa_id = 203153")
            await db.execute("DELETE FROM taxonomy_cache WHERE scientific_name = 'Parus major'")
            await db.execute("DELETE FROM detections WHERE frigate_event = ?", (EVENT,))
            await db.commit()

    async def store(common: str, russian: str | None, owner_name: str | None = None) -> None:
        async with get_db() as db:
            await db.execute(
                "INSERT OR REPLACE INTO taxonomy_cache (scientific_name, common_name, manual_common_name, taxa_id, is_not_found)"
                " VALUES ('Parus major', ?, ?, 203153, 0)",
                (common, owner_name),
            )
            if russian:
                await db.execute(
                    "INSERT OR REPLACE INTO taxonomy_translations (taxa_id, language_code, common_name) VALUES (203153, 'ru', ?)",
                    (russian,),
                )
            await db.commit()

    await clear()
    yield store
    await clear()


async def store_great_tit_record() -> None:
    async with get_db() as db:
        await DetectionRepository(db).create(
            Detection(
                detection_time=datetime(2026, 12, 18, 9, 0, 0),
                detection_index=1,
                score=0.95,
                display_name="Great Tit",
                category_name="Great tit",
                frigate_event=EVENT,
                camera_name="feeder",
                scientific_name="Parus major",
                common_name="Great Tit",
                taxa_id=203153,
            )
        )
        await db.execute(
            "UPDATE detections SET video_classification_status = 'completed', video_classification_label = 'Great tit',"
            " video_classification_score = 0.91, reading_agreement = 'agree' WHERE frigate_event = ?",
            (EVENT,),
        )
        await db.commit()


@pytest.mark.asyncio
async def test_a_label_is_named_in_every_language_the_page_offers():
    from app.services.live_label_names import resolve_live_label_names

    named = (await resolve_live_label_names([("Great tit", None)]))[("Great tit", None)]

    assert named["label"] == "Great tit"
    assert named["scientific_name"] == "Parus major"
    assert set(named["common_names"]) == set(SUPPORTED_LANGUAGES)
    assert named["common_names"]["ru"] == "Большая синица"
    assert named["common_names"]["en"] == "Great Tit"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "label", ["Unknown", "Unknown Bird", "background", "No detection", "Feeder only", "Analyzing..."]
)
async def test_a_label_that_names_no_bird_is_the_placeholder_the_page_translates(monkeypatch, label):
    from app.services.live_label_names import resolve_live_label_names

    monkeypatch.setattr(settings.classification, "unknown_bird_labels", ["background", "Feeder only"])

    named = (await resolve_live_label_names([(label, None)]))[(label, None)]

    assert named == {"label": "Unknown Bird", "scientific_name": None, "common_names": {}}


@pytest.mark.asyncio
async def test_a_label_no_local_store_knows_is_left_out_so_the_raw_label_stands():
    from app.services.live_label_names import resolve_live_label_names

    assert await resolve_live_label_names([("Backyard Bob", None), ("", None)]) == {}


@pytest.mark.asyncio
async def test_names_are_read_without_a_database_connection_held_across_other_work(monkeypatch):
    from app.services import live_label_names

    held_in_stores: list[bool] = []
    real = live_label_names.resolve_reading_names

    def watched(*args, **kwargs):
        held_in_stores.append(pooled_connection_held())
        return real(*args, **kwargs)

    monkeypatch.setattr(live_label_names, "resolve_reading_names", watched)
    await live_label_names.resolve_live_label_names([("Great tit", None)])

    assert held_in_stores and not any(held_in_stores)


@pytest.mark.asyncio
@pytest.mark.parametrize("owner_name", [None, "Мой синичка"])
@pytest.mark.parametrize("language", ["en", "ru"])
async def test_the_live_name_is_the_name_the_record_beneath_shows(cached_taxonomy, language, owner_name):
    """The heading, the Video analysis card and the overlay are one name, whatever wrote it."""
    from app.services.live_label_names import resolve_live_label_names

    # Deliberately unlike the bundled names, as iNaturalist's "Eurasian Jackdaw" is.
    await cached_taxonomy("Great Tit (feeder)", "Синица большая", owner_name)
    await store_great_tit_record()

    async with get_db() as db:
        stored = await DetectionRepository(db).get_by_frigate_event(EVENT)
        record = (
            await present_detections(
                [stored],
                PresentationScope(language, is_owner=True, include_reading_agreement=True, include_reading_names=True),
                db,
                clip_availability={},
                manual_observations={},
            )
        )[0]
    named = (await resolve_live_label_names([("Great tit", None)]))[("Great tit", None)]

    expected = owner_name or {"en": "Great Tit (feeder)", "ru": "Синица большая"}[language]
    assert record.common_name == expected
    assert record.video_reading.common_name == expected
    assert named["common_names"][language] == expected
    assert named["scientific_name"] == record.video_reading.scientific_name == record.scientific_name


# The run: progress reaches the stream in order, named, and never waits on a name.

FRAMES = [("Unknown", 0.61), ("Unknown", 0.93), ("Great tit", 0.91), ("Great tit", 0.92), ("Unknown", 0.27)]


@pytest.fixture
def run_video(monkeypatch):
    """One run through the real service; the classifier reports frames as the supervisor does."""
    sent: list[dict] = []

    async def record(message):
        sent.append(message)

    monkeypatch.setattr(auto.broadcaster, "broadcast", record)
    monkeypatch.setattr(auto.frigate_client, "get_event_with_error", AsyncMock(return_value=({"has_clip": True}, None)))
    monkeypatch.setattr(auto, "replace_video_snapshot", AsyncMock(return_value="matching_photo_preserved"))
    monkeypatch.setattr(settings.media_cache, "high_quality_event_snapshots", False)

    async def run(results=None, raises=None):
        service = AutoVideoClassifierService()
        service._update_status = AsyncMock()
        service._save_results = AsyncMock(return_value=True)
        service._auto_delete_if_missing = AsyncMock()
        service._persist_video_top_frames = AsyncMock()
        service._wait_for_clip = AsyncMock(return_value=(True, None))
        loop = asyncio.get_running_loop()
        timing = {}

        async def classify(_path, *, progress_callback, **_kwargs):
            started = loop.time()
            tasks = [
                # As ClassifierSupervisor does: one task per frame, none awaited before the result.
                asyncio.create_task(
                    progress_callback(place, len(FRAMES), score, label, "", place * 40 - 21, 202, "Focal", place * 1.0)
                )
                for place, (label, score) in enumerate(FRAMES, 1)
            ]
            await asyncio.gather(*tasks)
            timing["frames"] = loop.time() - started
            if raises:
                raise raises
            return results if results is not None else [{"label": "Great tit", "score": 0.91, "index": 1}]

        service._classifier = MagicMock()
        service._classifier.classify_video_async = classify
        await service._process_event(EVENT, "cam1", skip_delay=True)
        return service, timing

    return sent, run


def of_type(sent: list[dict], kind: str) -> list[dict]:
    return [message["data"] for message in sent if message["type"] == kind]


@pytest.mark.asyncio
async def test_a_run_streams_each_frame_with_its_name_beside_the_raw_label(run_video):
    sent, run = run_video
    await run()

    progress = of_type(sent, "reclassification_progress")
    assert [frame["current_frame"] for frame in progress] == [1, 2, 3, 4, 5]
    assert [frame["top_label"] for frame in progress] == [label for label, _ in FRAMES]
    assert progress[0]["top_label_names"]["label"] == "Unknown Bird"
    assert progress[2]["top_label_names"]["common_names"]["ru"] == "Большая синица"
    # The clip position stays in the stream for other readers.
    assert (progress[1]["frame_index"], progress[1]["clip_total"]) == (59, 202)

    (completed,) = of_type(sent, "reclassification_completed")
    assert completed["results"][0]["label"] == "Great tit"
    assert completed["results"][0]["label_names"]["common_names"]["ru"] == "Большая синица"
    assert sent[-1]["type"] == "reclassification_completed"


@pytest.mark.asyncio
async def test_a_slow_name_holds_up_neither_the_frames_nor_their_order(run_video, monkeypatch):
    from app.services import live_label_names

    asked: list[str] = []
    real = live_label_names.resolve_live_label_names

    async def slow(keys, **kwargs):
        keys = list(keys)
        asked.extend(label for label, index in keys if index is None)
        await asyncio.sleep(0.15)
        return await real(keys, **kwargs)

    monkeypatch.setattr(live_label_names, "resolve_live_label_names", slow)
    sent, run = run_video
    _service, timing = await run()

    assert timing["frames"] < 0.1, "the classifier waited for a name"
    assert asked == ["Unknown", "Great tit"], "each distinct label is named once in a run"
    kinds = [message["type"] for message in sent if message["type"].startswith("reclassification_")]
    assert kinds == ["reclassification_started", *["reclassification_progress"] * 5, "reclassification_completed"]
    assert [frame["current_frame"] for frame in of_type(sent, "reclassification_progress")] == [1, 2, 3, 4, 5]


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["raises", "hangs"])
async def test_a_naming_fault_leaves_raw_labels_and_the_run_finishes(run_video, monkeypatch, fault):
    from app.services import live_label_names

    asked = 0

    async def broken(_keys, **_kwargs):
        nonlocal asked
        asked += 1
        if fault == "raises":
            raise RuntimeError("catalogue unreadable")
        await asyncio.Event().wait()

    monkeypatch.setattr(live_label_names, "resolve_live_label_names", broken)
    monkeypatch.setattr(live_label_names, "NAMING_TIMEOUT_SECONDS", 0.05)
    sent, run = run_video
    service, _timing = await asyncio.wait_for(run(), timeout=5)

    service._save_results.assert_awaited_once()
    progress = of_type(sent, "reclassification_progress")
    assert [frame["top_label"] for frame in progress] == [label for label, _ in FRAMES]
    assert all(frame["top_label_names"] is None for frame in progress)
    (completed,) = of_type(sent, "reclassification_completed")
    assert completed["outcome"] == "success"
    assert completed["results"][0]["label"] == "Great tit"
    # One fault ends naming for the frames; only the result asks once more.
    assert asked == 2


@pytest.mark.asyncio
async def test_a_slow_first_name_leaves_only_the_frames_before_it_raw(monkeypatch):
    """The name stores load once per process; on a busy machine that outlasted the wait for one name."""
    from app.services import live_label_names

    loaded = asyncio.Event()
    asked: list[str] = []

    async def slow_at_first(keys, **_kwargs):
        (key,) = keys
        asked.append(key[0])
        await loaded.wait()
        return {key: {"label": key[0], "scientific_name": key[0], "common_names": {"en": "Named"}}}

    monkeypatch.setattr(live_label_names, "resolve_live_label_names", slow_at_first)
    monkeypatch.setattr(live_label_names, "NAMING_TIMEOUT_SECONDS", 0.02)
    sent: list[dict] = []

    async def record(message):
        sent.append(message["data"])
        if len(sent) == 3:
            loaded.set()
            await asyncio.sleep(0)
            await asyncio.sleep(0)

    async with live_label_names.RunProgressStream(record) as stream:
        for label in ("Pica pica", "Parus major", "Pica pica", "Pica pica", "Parus major"):
            stream.publish({"top_label": label})

    assert [(frame["top_label"], bool(frame["top_label_names"])) for frame in sent] == [
        ("Pica pica", False),
        ("Parus major", False),
        ("Pica pica", False),
        ("Pica pica", True),
        ("Parus major", True),
    ]
    assert asked == ["Pica pica", "Parus major"]


@pytest.mark.asyncio
async def test_frames_reported_after_the_run_was_given_up_are_not_streamed(run_video, monkeypatch):
    """A decode thread outlives its timeout; a late frame would reopen a finished overlay."""
    from app.services.live_label_names import RunProgressStream

    sent: list[dict] = []

    async def record(message):
        sent.append(message)

    stream = RunProgressStream(record)
    stream.publish({"current_frame": 1, "top_label": "Great tit"})
    await stream.close()
    stream.publish({"current_frame": 2, "top_label": "Great tit"})
    await asyncio.sleep(0)

    assert [message["data"]["current_frame"] for message in sent] == [1]


# The snapshot route.


def jpeg() -> bytes:
    out = BytesIO()
    Image.new("RGB", (16, 16), "white").save(out, format="JPEG")
    return out.getvalue()


@pytest.mark.asyncio
async def test_the_snapshot_route_leads_with_the_species_it_saved_and_names_it(cached_taxonomy, monkeypatch):
    """An abstaining first output is skipped for the bird below it, so that bird is the final result."""
    from app.routers import events

    await cached_taxonomy("Great Tit", "Большая синица")
    await store_great_tit_record()
    settings.auth.enabled = False
    settings.public_access.enabled = False
    monkeypatch.setattr(settings.classification, "threshold", 0.5)
    classifier = MagicMock()
    classifier.classify_async = AsyncMock(
        return_value=[
            {"label": "Unknown", "score": 0.95, "index": 9},
            {"label": "Great tit", "score": 0.9, "index": 1},
        ]
    )
    monkeypatch.setattr(events, "get_classifier", lambda: classifier)
    frigate = MagicMock()
    frigate.get_event_with_error = AsyncMock(return_value=({"has_clip": False}, None))
    frigate.get_snapshot = AsyncMock(return_value=jpeg())
    monkeypatch.setattr(events, "frigate_client", frigate)
    monkeypatch.setattr(DetectionService, "apply_video_result", AsyncMock(return_value=True))
    queue = await broadcaster.subscribe()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post(f"/api/events/{EVENT}/reclassify", params={"strategy": "snapshot"})
        assert response.status_code == 200, response.text
        messages = [queue.get_nowait() for _ in range(queue.qsize())]
    finally:
        await broadcaster.unsubscribe(queue)

    (completed,) = of_type(messages, "reclassification_completed")
    assert [result["label"] for result in completed["results"]] == ["Great tit", "Unknown"]
    assert completed["results"][0]["label_names"]["common_names"]["ru"] == "Большая синица"
    assert completed["results"][1]["label_names"]["label"] == "Unknown Bird"


@pytest.mark.asyncio
async def test_a_result_is_named_by_its_model_output_without_changing_the_saved_result():
    from app.services.live_label_names import with_label_names

    result = {"label": "Great tit", "score": 0.91, "index": 1}
    (named,) = await with_label_names([result])

    assert named["label_names"]["scientific_name"] == "Parus major"
    assert "label_names" not in result


@pytest.mark.asyncio
async def test_a_database_that_cannot_answer_still_leaves_the_local_names():
    from app.services.live_label_names import resolve_live_label_names

    @asynccontextmanager
    async def no_database():
        raise RuntimeError("pool exhausted")
        yield

    named = await resolve_live_label_names([("Great tit", None)], db_factory=no_database)

    assert named[("Great tit", None)]["common_names"]["ru"] == "Большая синица"


@pytest.mark.asyncio
async def test_cancelled_run_awaits_stream_and_naming_cleanup_before_returning(monkeypatch):
    """Shutting down a run must finish unwinding naming tasks (and any DB handle) before returning."""
    from app.services import live_label_names

    started = asyncio.Event()
    cleaned_up = False

    async def slow_lookup(_keys, **_kwargs):
        nonlocal cleaned_up
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            cleaned_up = True

    monkeypatch.setattr(live_label_names, "resolve_live_label_names", slow_lookup)

    async def noop(_message):
        pass

    async def runner():
        async with live_label_names.RunProgressStream(noop) as stream:
            stream.publish({"current_frame": 1, "top_label": "Great tit"})
            await started.wait()
            await asyncio.Event().wait()

    task = asyncio.create_task(runner())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert cleaned_up


@pytest.mark.asyncio
async def test_a_shutdown_during_a_failed_runs_cleanup_is_not_swallowed(monkeypatch):
    """A worker stopped while its timed-out run unwinds must still see the cancellation."""
    from app.services import live_label_names

    started, unwinding, unwound = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def slow_lookup(_keys, **_kwargs):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            unwinding.set()
            await unwound.wait()

    monkeypatch.setattr(live_label_names, "resolve_live_label_names", slow_lookup)

    async def noop(_message):
        pass

    async def worker():
        try:
            async with live_label_names.RunProgressStream(noop) as stream:
                stream.publish({"current_frame": 1, "top_label": "Great tit"})
                await started.wait()
                raise TimeoutError
        except TimeoutError:
            return "carried on"

    task = asyncio.create_task(worker())
    await unwinding.wait()
    task.cancel()
    await asyncio.sleep(0)
    unwound.set()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
async def test_normal_close_awaits_cancelled_late_naming_cleanup_before_returning(monkeypatch):
    """A late naming task still unwinding when the run ends finishes cleanup before close returns."""
    from app.services import live_label_names

    started = asyncio.Event()
    cleaned_up = False

    async def hung_lookup(_keys, **_kwargs):
        nonlocal cleaned_up
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            cleaned_up = True

    monkeypatch.setattr(live_label_names, "resolve_live_label_names", hung_lookup)
    monkeypatch.setattr(live_label_names, "NAMING_TIMEOUT_SECONDS", 0.02)

    async def noop(_message):
        pass

    async with live_label_names.RunProgressStream(noop) as stream:
        stream.publish({"current_frame": 1, "top_label": "Great tit"})
        await started.wait()

    assert cleaned_up


@pytest.mark.asyncio
async def test_timeout_exits_stream_immediately_without_waiting_on_queued_naming(monkeypatch):
    """A timed-out or crashed classification must not stall its failure/fallback path on queued frames."""
    from app.services import live_label_names

    async def sluggish(_keys, **_kwargs):
        await asyncio.sleep(0.08)
        return {}

    monkeypatch.setattr(live_label_names, "resolve_live_label_names", sluggish)
    monkeypatch.setattr(live_label_names, "NAMING_TIMEOUT_SECONDS", 0.1)

    async def noop(_message):
        pass

    loop = asyncio.get_running_loop()
    started = loop.time()
    with pytest.raises(asyncio.TimeoutError):
        async with live_label_names.RunProgressStream(noop) as stream:
            for index in range(5):
                stream.publish({"current_frame": index + 1, "top_label": f"Species {index}"})
            raise asyncio.TimeoutError()
    elapsed = loop.time() - started

    assert elapsed < 0.05


@pytest.mark.asyncio
async def test_normal_close_caps_total_drain_wait_across_many_sluggish_labels(monkeypatch):
    """Draining queued frames on completion waits at most one naming budget in total, keeping every frame in order."""
    from app.services import live_label_names

    async def sluggish(_keys, **_kwargs):
        await asyncio.sleep(0.08)
        return {}

    monkeypatch.setattr(live_label_names, "resolve_live_label_names", sluggish)
    monkeypatch.setattr(live_label_names, "NAMING_TIMEOUT_SECONDS", 0.1)

    sent: list[dict] = []

    async def record(message):
        sent.append(message["data"])

    loop = asyncio.get_running_loop()
    started = loop.time()
    async with live_label_names.RunProgressStream(record) as stream:
        for index in range(5):
            stream.publish({"current_frame": index + 1, "top_label": f"Species {index}"})
    elapsed = loop.time() - started

    assert [frame["current_frame"] for frame in sent] == [1, 2, 3, 4, 5]
    assert elapsed < 0.25


@pytest.mark.asyncio
async def test_progress_stream_bounds_queued_frames_in_memory(monkeypatch):
    """A stalled consumer must not accumulate unbounded frame thumbnails in memory."""
    from app.services import live_label_names

    gate = asyncio.Event()
    first_seen = asyncio.Event()
    sent: list[int] = []

    async def blocked_broadcast(message):
        frame_no = message["data"]["current_frame"]
        sent.append(frame_no)
        if frame_no == 1:
            first_seen.set()
            await gate.wait()

    monkeypatch.setattr(live_label_names, "resolve_live_label_names", AsyncMock(return_value={}))
    monkeypatch.setattr(live_label_names, "MAX_QUEUED_FRAMES", 4)

    stream = live_label_names.RunProgressStream(blocked_broadcast)
    stream.publish({"current_frame": 1, "top_label": "Great tit", "frame_thumb": "x" * 100})
    await first_seen.wait()
    for frame_no in range(2, 12):
        stream.publish({"current_frame": frame_no, "top_label": "Great tit", "frame_thumb": "x" * 100})
    assert stream._frames.qsize() <= 4
    gate.set()
    await stream.close()

    assert sent[0] == 1
    assert sent[-1] == 11
    assert len(sent) <= 5


@pytest.mark.asyncio
async def test_cached_species_names_keep_owner_rename_across_case_variants():
    """A duplicate case-variant row without a manual override must never overwrite the owner's rename."""
    from app.services.detection_presenter import load_cached_species_names

    async with get_db() as db:
        await db.execute("DELETE FROM taxonomy_cache WHERE LOWER(scientific_name) = 'parus major'")
        await db.execute(
            "INSERT INTO taxonomy_cache (scientific_name, common_name, manual_common_name, taxa_id, is_not_found)"
            " VALUES ('Parus major', 'Great Tit', 'Мой синичка', 203153, 0)"
        )
        await db.execute(
            "INSERT INTO taxonomy_cache (scientific_name, common_name, manual_common_name, taxa_id, is_not_found)"
            " VALUES ('parus major', 'Great Tit', NULL, 203154, 0)"
        )
        await db.commit()
        try:
            loaded = await load_cached_species_names(db, ["Parus major"], ["en", "ru", "en"])
        finally:
            await db.execute("DELETE FROM taxonomy_cache WHERE LOWER(scientific_name) = 'parus major'")
            await db.commit()

    assert loaded["parus major"] == {"en": "Мой синичка", "ru": "Мой синичка"}


@pytest.mark.asyncio
async def test_notification_display_name_respects_scientific_name_primary(cached_taxonomy, monkeypatch):
    """Hobbyist naming (scientific_name_primary) names the notification by scientific name too."""
    from app.services.detection_presenter import resolve_notification_display_name

    await cached_taxonomy("Great Tit", "Большая синица")
    await store_great_tit_record()
    monkeypatch.setattr(settings.classification, "display_common_names", True)
    monkeypatch.setattr(settings.classification, "scientific_name_primary", True)
    monkeypatch.setattr(settings.notifications, "notification_language", "ru")

    async with get_db() as db:
        detection = await DetectionRepository(db).get_by_frigate_event(EVENT)
    resolved = await resolve_notification_display_name(detection, db_factory=get_db)

    assert resolved == "Parus major"


@pytest.mark.asyncio
async def test_reclassification_completed_carries_display_name_names_for_the_readers_language(
    cached_taxonomy, run_video, monkeypatch
):
    """A Russian reader sees a Russian notification even when the server's notification language is English."""
    await cached_taxonomy("Great Tit", "Большая синица")
    await store_great_tit_record()
    monkeypatch.setattr(settings.notifications, "notification_language", "en")

    sent, run = run_video
    await run()

    (completed,) = of_type(sent, "reclassification_completed")
    assert completed["display_name"] == "Great Tit"
    assert completed["display_name_names"]["scientific_name"] == "Parus major"
    assert completed["display_name_names"]["common_names"]["ru"] == "Большая синица"
    assert completed["display_name_names"]["common_names"]["en"] == "Great Tit"


@pytest.mark.asyncio
async def test_detection_label_names_handles_custom_tags_unknowns_and_unchanged_records(monkeypatch):
    """Custom tags keep display_name verbatim; custom unknowns become the placeholder; kept records resolve their own species."""
    from types import SimpleNamespace
    from app.services.live_label_names import resolve_detection_label_names

    monkeypatch.setattr(settings.classification, "unknown_bird_labels", ["Mystery feeder bird"])

    custom = SimpleNamespace(
        display_name="Backyard Bob", category_name="Backyard Bob", scientific_name=None, common_name=None, taxa_id=None
    )
    assert await resolve_detection_label_names(custom) is None

    unknown = SimpleNamespace(
        display_name="Mystery feeder bird",
        category_name="Mystery feeder bird",
        scientific_name=None,
        common_name=None,
        taxa_id=None,
    )
    assert await resolve_detection_label_names(unknown) == {
        "label": "Unknown Bird",
        "scientific_name": None,
        "common_names": {},
    }

    kept = SimpleNamespace(
        display_name="Eurasian Blue Tit",
        category_name="Eurasian Blue Tit",
        scientific_name="Cyanistes caeruleus",
        common_name="Eurasian Blue Tit",
        taxa_id=None,
    )
    named = await resolve_detection_label_names(
        kept,
        named_results=[
            {
                "label": "Great tit",
                "label_names": {
                    "label": "Great tit",
                    "scientific_name": "Parus major",
                    "common_names": {"ru": "Большая синица"},
                },
            }
        ],
    )
    assert named is not None
    assert named["scientific_name"] == "Cyanistes caeruleus"
    assert named["common_names"]["ru"] == "Лазоревка"
