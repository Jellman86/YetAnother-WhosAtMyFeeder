"""A declared domestic bird reaches Garden instead of bird history, and bird records can follow it."""

import copy
import time
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import pytest_asyncio

from app.config import settings
from app.database import close_db, get_db, init_db
from app.main import app
from app.repositories.garden_repository import GardenRepository
from app.services.garden_capture_service import garden_capture_service

EVENT = "domestic-route-1"


@pytest_asyncio.fixture(autouse=True)
async def database():
    original = copy.deepcopy(settings.frigate)
    beta, auth, public = settings.system.beta_garden_animals, settings.auth.enabled, settings.public_access.enabled
    settings.system.beta_garden_animals = True
    settings.frigate.camera = ["greenhousecam", "feeder"]
    settings.frigate.garden_cameras = ["greenhousecam"]
    settings.frigate.garden_domestic_birds = ["chicken"]
    settings.auth.enabled = settings.public_access.enabled = False
    await init_db()
    async with get_db() as db:
        for table in ("garden_domestic_routes", "garden_captures"):
            await db.execute(f"DELETE FROM {table}")
        await db.execute("DELETE FROM detections WHERE frigate_event LIKE 'domestic-route-%'")
        await db.commit()
    yield
    settings.frigate = original
    settings.system.beta_garden_animals, settings.auth.enabled, settings.public_access.enabled = beta, auth, public
    await close_db()


def bird_event(label="bird", event_type="new", camera="greenhousecam"):
    return {
        "type": event_type,
        "after": {
            "id": EVENT,
            "camera": camera,
            "label": label,
            "start_time": time.time() - 30,
            "has_snapshot": True,
        },
    }


async def detections(event_id=EVENT):
    async with get_db() as db:
        row = await (await db.execute("SELECT COUNT(*) FROM detections WHERE frigate_event=?", (event_id,))).fetchone()
    return row[0]


async def garden_capture():
    async with get_db() as db:
        rows = await GardenRepository(db).list("confirmed", 20, 0)
    return rows[0] if rows else None


async def process(payload, *, top, accepted):
    """Run one Frigate bird event through the real processor with a stubbed classifier."""
    from app.services.event_processor import EventProcessor

    classifier = MagicMock()
    classifier.classify_async_live = AsyncMock(return_value=[top])
    with (
        patch("app.services.event_processor.frigate_client") as frigate,
        patch("app.services.event_processor.DetectionService") as detection_service,
        patch("app.services.event_processor.notification_service") as notifications,
        patch("app.services.event_processor.media_cache"),
        patch("app.services.event_processor.Image.open"),
    ):
        frigate.get_snapshot_with_error = AsyncMock(return_value=(b"fakeimage", None))
        service = detection_service.return_value
        service.select_usable_classification.return_value = (accepted, None if accepted else "range")
        service.save_detection = AsyncMock(return_value=(True, True))
        service.get_detection_by_frigate_event = AsyncMock(return_value=None)
        notifications.notify_detection = AsyncMock()
        processor = EventProcessor(classifier)
        enqueue = AsyncMock()
        processor._enqueue_notification_flow = enqueue
        await processor._process_event_payload(payload)
    return service, enqueue


@pytest.mark.asyncio
async def test_a_red_junglefowl_bird_event_becomes_the_owners_chicken_in_garden_not_a_detection():
    junglefowl = {"label": "Gallus gallus", "score": 0.93, "index": 7, "model_sha256": "m" * 64}
    # A range filter rejecting Red Junglefowl in Britain must not lose the owner's chicken.
    service, enqueue = await process(bird_event(), top=junglefowl, accepted=None)
    service.save_detection.assert_not_awaited()
    enqueue.assert_not_awaited()
    assert await detections() == 0
    capture = await garden_capture()
    assert capture is not None and capture.frigate_event == EVENT and capture.camera == "greenhousecam"
    assert capture.status == "confirmed" and capture.label == "bird"
    route = capture.domestic_route
    assert (route.domestic_bird, route.origin, route.source_label, route.source_score) == (
        "chicken",
        "bird_detection",
        "Gallus gallus",
        0.93,
    )
    # Later messages for the event are idempotent, and Frigate's bird label does not revoke it.
    await process(bird_event(event_type="update"), top=junglefowl, accepted=junglefowl)
    await garden_capture_service.process(bird_event(event_type="end"))
    async with get_db() as db:
        assert await GardenRepository(db).count("confirmed") == 1
    # A later person update revokes it, as for any Garden capture.
    await garden_capture_service.process(bird_event(label="person", event_type="update"))
    assert await garden_capture() is None


@pytest.mark.asyncio
async def test_the_routed_bird_takes_the_frame_its_model_read_to_garden():
    from app.services.garden_domestic_service import garden_domestic_service

    junglefowl = {"label": "Gallus gallus", "score": 0.93, "index": 7}
    with patch.object(garden_domestic_service, "route_bird_event", new=AsyncMock(return_value=True)) as route:
        service, _ = await process(bird_event(), top=junglefowl, accepted=junglefowl)
    service.save_detection.assert_not_awaited()
    kwargs = route.await_args.kwargs
    assert kwargs["snapshot"] == b"fakeimage"
    # A live event's Frigate snapshot is a crop, which Garden does not keep as its whole photo.
    assert kwargs["snapshot_source"] == "frigate_snapshot_cropped"


@pytest.mark.asyncio
@pytest.mark.parametrize("declared", [[], ["turkey"]])
async def test_an_undeclared_chicken_stays_a_bird_detection(declared):
    settings.frigate.garden_domestic_birds = declared
    junglefowl = {"label": "Gallus gallus", "score": 0.93, "index": 7}
    service, _ = await process(bird_event(), top=junglefowl, accepted=junglefowl)
    service.save_detection.assert_awaited_once()
    assert await garden_capture() is None


@pytest.mark.asyncio
async def test_with_garden_off_the_declaration_has_no_effect():
    settings.system.beta_garden_animals = False
    junglefowl = {"label": "Gallus gallus", "score": 0.93, "index": 7}
    service, _ = await process(bird_event(), top=junglefowl, accepted=junglefowl)
    service.save_detection.assert_awaited_once()


async def bird_record(label="Gallus gallus", event_id="domestic-route-2"):
    async with get_db() as db:
        await db.execute(
            """INSERT INTO detections(detection_time,detection_index,score,display_name,category_name,
               frigate_event,camera_name,scientific_name) VALUES ('2026-10-31 09:00:00',1,0.91,?,?,?,'feeder',?)""",
            (label, label, event_id, label),
        )
        await db.commit()
    return event_id


@pytest.mark.asyncio
async def test_move_to_garden_hides_the_bird_record_and_names_the_capture_once():
    event_id = await bird_record()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(f"/api/events/{event_id}/move-to-garden")
        assert response.status_code == 200, response.text
        capture_id = response.json()["capture_id"]
        again = await client.post(f"/api/events/{event_id}/move-to-garden")
        assert again.status_code == 409
        garden = (await client.get("/api/garden", params={"status": "confirmed"})).json()["items"]
        assert [item["id"] for item in garden] == [capture_id]
        assert garden[0]["domestic_route"]["origin"] == "moved_from_birds"
        assert garden[0]["scientific_name"] == "Gallus gallus domesticus"
        options = {item["key"]: item for item in (await client.get("/api/garden/domestic-birds")).json()}
        assert options["chicken"]["declared"] and "Gallus gallus" in options["chicken"]["scientific_names"]
    async with get_db() as db:
        hidden = await (
            await db.execute("SELECT is_hidden FROM detections WHERE frigate_event=?", (event_id,))
        ).fetchone()
    # Hidden, not deleted: showing the bird record again restores it.
    assert hidden == (1,)


@pytest.mark.asyncio
async def test_move_to_garden_refuses_birds_the_owner_has_not_declared():
    event_id = await bird_record("Prunella modularis", "domestic-route-3")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(f"/api/events/{event_id}/move-to-garden")
    assert response.status_code == 409
    assert await garden_capture() is None
    assert await detections(event_id) == 1


@pytest.mark.asyncio
async def test_domestic_birds_round_trip_through_settings_and_reject_unknown_birds():
    settings.frigate.garden_domestic_birds = []
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/settings")).json()["garden_domestic_birds"] == []
        saved = await client.post("/api/settings", json={"garden_domestic_birds": ["chicken", "Chicken", "turkey"]})
        assert saved.status_code == 200, saved.text
        assert (await client.get("/api/settings")).json()["garden_domestic_birds"] == ["chicken", "turkey"]
        assert (await client.post("/api/settings", json={"garden_domestic_birds": ["pheasant"]})).status_code == 422
        assert (await client.post("/api/settings", json={"nest_dedupe_minutes": 31})).status_code == 200
    assert settings.frigate.garden_domestic_birds == ["chicken", "turkey"]


async def hidden(event_id):
    async with get_db() as db:
        row = await (await db.execute("SELECT is_hidden FROM detections WHERE frigate_event=?", (event_id,))).fetchone()
    return row[0]


@pytest.mark.asyncio
async def test_keeping_a_bird_declares_it_and_moves_its_visible_records_to_garden_once():
    settings.frigate.garden_domestic_birds = []
    chickens = [await bird_record(event_id=f"domestic-route-k{i}") for i in range(3)]
    already_hidden = await bird_record(event_id="domestic-route-kh")
    async with get_db() as db:
        await db.execute("UPDATE detections SET is_hidden=1 WHERE frigate_event=?", (already_hidden,))
        await db.commit()
    dunnock = await bird_record("Prunella modularis", "domestic-route-kd")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/api/garden/domestic-birds/chicken/keep")
        assert response.status_code == 200, response.text
        assert response.json() == {"bird": "chicken", "declared": True, "moved": 3, "skipped": 0, "remaining": 0}
        again = await client.post("/api/garden/domestic-birds/chicken/keep")
        assert again.json() == {"bird": "chicken", "declared": False, "moved": 0, "skipped": 0, "remaining": 0}
        garden = (await client.get("/api/garden", params={"status": "confirmed"})).json()["items"]
    assert settings.frigate.garden_domestic_birds == ["chicken"]
    assert len(garden) == 3 and {item["domestic_route"]["origin"] for item in garden} == {"moved_from_birds"}
    # Hidden, not deleted, and only the bird the owner keeps.
    assert [await hidden(event) for event in chickens] == [1, 1, 1]
    assert [await detections(event) for event in chickens] == [1, 1, 1]
    assert await hidden(dunnock) == 0
    assert await hidden(already_hidden) == 1


@pytest.mark.asyncio
async def test_keeping_a_bird_moves_a_bounded_batch_and_says_how_many_remain(monkeypatch):
    from app.services import garden_domestic_service

    monkeypatch.setattr(garden_domestic_service, "KEEP_MOVE_LIMIT", 2)
    for i in range(3):
        await bird_record(event_id=f"domestic-route-b{i}")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        first = (await client.post("/api/garden/domestic-birds/chicken/keep")).json()
        second = (await client.post("/api/garden/domestic-birds/chicken/keep")).json()
    assert (first["moved"], first["remaining"]) == (2, 1)
    assert (second["moved"], second["remaining"]) == (1, 0)


@pytest.mark.asyncio
async def test_only_the_owner_can_keep_a_bird_and_only_a_known_one(monkeypatch):
    from app.auth import create_access_token

    settings.frigate.garden_domestic_birds = []
    event = await bird_record(event_id="domestic-route-ka")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post("/api/garden/domestic-birds/pheasant/keep")).status_code == 422
        monkeypatch.setattr(settings.auth, "enabled", True)
        assert (await client.post("/api/garden/domestic-birds/chicken/keep")).status_code == 401
        client.headers["Authorization"] = "Bearer " + create_access_token("garden-guest", auth_level="guest")
        assert (await client.post("/api/garden/domestic-birds/chicken/keep")).status_code == 403
    assert settings.frigate.garden_domestic_birds == []
    assert await hidden(event) == 0


async def renamed_record(event_id, label="Gallus gallus", *, manual_tagged=False):
    """A bird record a later crop or video result renamed after it arrived as another bird."""
    await bird_record(label, event_id)
    async with get_db() as db:
        await db.execute("UPDATE detections SET manual_tagged=? WHERE frigate_event=?", (int(manual_tagged), event_id))
        await db.commit()
    return event_id


@pytest.mark.asyncio
async def test_a_visit_renamed_to_a_kept_bird_after_it_arrived_moves_to_garden():
    from app.services.garden_domestic_service import garden_domestic_service

    event_id = await renamed_record("domestic-route-renamed")
    capture_id = await garden_domestic_service.move_renamed_detection(event_id)

    assert capture_id is not None
    assert await hidden(event_id) == 1
    capture = await garden_capture()
    assert capture is not None and capture.domestic_route.origin == "moved_from_birds"
    # A second automatic result for the same visit cannot make a second capture.
    assert await garden_domestic_service.move_renamed_detection(event_id) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("asked_by_owner", [False, True])
async def test_open_pages_are_told_when_a_new_name_moves_the_visit_to_garden(asked_by_owner):
    """Every rename announces the visit as visible first; a page left there offers a move that fails."""
    from app.services.detection_service import DetectionService

    event_id = await renamed_record("domestic-route-told", "Phasianus colchicus")
    chicken = {"scientific_name": "Gallus gallus", "common_name": "Red Junglefowl", "taxa_id": 3632}
    service = DetectionService(MagicMock())
    told = AsyncMock()
    with (
        patch("app.services.detection_service.taxonomy_service.get_names", new=AsyncMock(return_value=chicken)),
        patch.object(service, "broadcaster", MagicMock(broadcast=told)),
        patch.object(DetectionService, "is_known_nonbird", new=AsyncMock(return_value=False)),
    ):
        assert await service.apply_video_result(event_id, "Gallus gallus", 0.99, 7, manual_tagged=asked_by_owner)

    assert await hidden(event_id) == 1
    updates = [call.args[0]["data"] for call in told.await_args_list if call.args[0]["type"] == "detection_updated"]
    assert [(bool(data["is_hidden"]), data["moved_to_garden"]) for data in updates] == [(False, False), (True, True)]
    assert updates[-1]["scientific_name"] == "Gallus gallus"


@pytest.mark.asyncio
async def test_a_name_the_owner_confirmed_is_never_moved_automatically():
    from app.services.garden_domestic_service import garden_domestic_service

    event_id = await renamed_record("domestic-route-owner", manual_tagged=True)
    assert await garden_domestic_service.move_renamed_detection(event_id) is None
    assert await hidden(event_id) == 0
    assert await garden_capture() is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "label,declared,garden_on",
    [
        ("Prunella modularis", ["chicken"], True),
        ("Gallus gallus", ["turkey"], True),
        ("Gallus gallus", ["chicken"], False),
    ],
)
async def test_a_rename_that_is_not_a_declared_kept_bird_stays_in_bird_history(label, declared, garden_on):
    from app.services.garden_domestic_service import garden_domestic_service

    settings.frigate.garden_domestic_birds = declared
    settings.system.beta_garden_animals = garden_on
    event_id = await renamed_record("domestic-route-other", label)
    assert await garden_domestic_service.move_renamed_detection(event_id) is None
    assert await hidden(event_id) == 0
    assert await garden_capture() is None


def _route(detection_id):
    from app.models.garden import GardenDomesticRoute

    return GardenDomesticRoute(
        domestic_bird="chicken",
        origin="moved_from_birds",
        source_label="Gallus gallus",
        detection_id=detection_id,
        routed_at="2026-10-31T09:00:00Z",
    )


async def _move_directly(event_id, *, require_unconfirmed):
    async with get_db() as db:
        (detection_id,) = await (
            await db.execute("SELECT id FROM detections WHERE frigate_event=?", (event_id,))
        ).fetchone()
        return await GardenRepository(db).move_detection_to_garden(
            detection_id,
            event_id,
            "feeder",
            "2026-10-31T09:00:00",
            True,
            _route(detection_id),
            require_unconfirmed=require_unconfirmed,
        )


@pytest.mark.asyncio
async def test_an_automatic_move_writes_nothing_when_the_owner_has_confirmed_the_name():
    event_id = await renamed_record("domestic-route-confirmed-write", manual_tagged=True)

    assert await _move_directly(event_id, require_unconfirmed=True) is None

    # The Garden capture is rolled back with the refused hide, so nothing is half moved.
    assert await hidden(event_id) == 0
    assert await garden_capture() is None


@pytest.mark.asyncio
async def test_the_owner_can_still_move_a_record_whose_name_they_confirmed():
    event_id = await renamed_record("domestic-route-confirmed-owner", manual_tagged=True)

    assert await _move_directly(event_id, require_unconfirmed=False) is not None

    assert await hidden(event_id) == 1
    assert await garden_capture() is not None


@pytest.mark.asyncio
async def test_an_owner_confirmation_during_an_automatic_move_keeps_the_record_in_bird_history():
    from app.services.garden_domestic_service import garden_domestic_service

    event_id = await renamed_record("domestic-route-confirm-race")
    move = GardenRepository.move_detection_to_garden

    async def confirm_then_move(repository, *args, **kwargs):
        # The owner confirms the name after the service read the record and before it writes.
        async with get_db() as db:
            await db.execute("UPDATE detections SET manual_tagged=1 WHERE frigate_event=?", (event_id,))
            await db.commit()
        return await move(repository, *args, **kwargs)

    with patch.object(GardenRepository, "move_detection_to_garden", confirm_then_move):
        assert await garden_domestic_service.move_renamed_detection(event_id) is None

    assert await hidden(event_id) == 0
    assert await garden_capture() is None


@pytest.mark.asyncio
async def test_move_to_garden_moves_a_record_whose_name_the_owner_confirmed():
    event_id = await renamed_record("domestic-route-confirmed-endpoint", manual_tagged=True)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(f"/api/events/{event_id}/move-to-garden")
    assert response.status_code == 200, response.text
    assert await hidden(event_id) == 1
    capture = await garden_capture()
    assert capture is not None and capture.id == response.json()["capture_id"]
