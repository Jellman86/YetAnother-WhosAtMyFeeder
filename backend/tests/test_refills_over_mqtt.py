"""Messages on the refill topic record refills under the same rules as the API, and no more (#946)."""

import json
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from structlog.testing import capture_logs

from app.config import settings
from app.database import close_db, get_db, init_db
from app.repositories.feeder_refill_repository import DELETED_EVENT_IDS_KEPT, FeederRefillRepository
from app.services import refill_cameras
from app.services.refill_mqtt import REFILL_MQTT_DAILY_CAP, REFILL_MQTT_EVENT_IDS_PER_REFILL, record_refill_message

NOW = datetime(2026, 11, 28, 9, 30, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def fresh_frigate_camera_list(monkeypatch):
    # Each test reads Frigate's camera list afresh, not one an earlier test kept.
    monkeypatch.setattr(refill_cameras, "_frigate_cameras_read", None)


@pytest_asyncio.fixture
async def refills(monkeypatch):
    monkeypatch.setattr(settings.frigate, "camera", ["birdcam", "patiocam"])
    await init_db()
    await forget_every_refill()
    yield
    await forget_every_refill()
    await close_db()


async def forget_every_refill() -> None:
    async with get_db() as db:
        await db.execute("DELETE FROM feeder_refill_event_aliases")
        await db.execute("DELETE FROM feeder_refills")
        await db.execute("DELETE FROM feeder_refill_deleted_events")
        await db.commit()


async def stored() -> list[tuple]:
    async with get_db() as db:
        async with db.execute(
            "SELECT camera_name, source, source_event_id, refilled_at FROM feeder_refills ORDER BY id"
        ) as cursor:
            return list(await cursor.fetchall())


def message(**body) -> bytes:
    return json.dumps(body).encode()


@pytest.mark.asyncio
async def test_a_message_records_a_refill_from_mqtt(refills):
    outcome = await record_refill_message(message(camera="birdcam", id="door-1"), retained=False, now=NOW)
    assert outcome == "recorded"
    assert await stored() == [("birdcam", "mqtt", "door-1", "2026-11-28 09:30:00")]


@pytest.mark.asyncio
async def test_a_retained_message_replayed_on_every_reconnect_records_one_refill(refills):
    payload = message(camera="birdcam", id="door-1", at="2026-11-28T08:00:00Z")
    outcomes = [
        await record_refill_message(payload, retained=True, now=NOW + timedelta(hours=hour)) for hour in range(3)
    ]
    assert outcomes == ["recorded", "same_event", "same_event"]
    assert len(await stored()) == 1


async def delete_refill_with_event(event_id: str) -> None:
    async with get_db() as db:
        repository = FeederRefillRepository(db)
        refill = await repository.by_source_event_id(event_id)
        assert refill is not None
        assert await repository.delete(refill.id)


@pytest.mark.asyncio
async def test_a_deleted_refill_stays_deleted_when_its_retained_message_comes_again(refills):
    payload = message(camera="birdcam", id="door-1", at="2026-11-28T08:00:00Z")
    assert await record_refill_message(payload, retained=True, now=NOW) == "recorded"
    await delete_refill_with_event("door-1")

    after_reconnect = await record_refill_message(payload, retained=True, now=NOW + timedelta(hours=1))
    after_restart = await record_refill_message(payload, retained=True, now=NOW + timedelta(days=2))

    assert (after_reconnect, after_restart) == ("refused:deleted_refill", "refused:deleted_refill")
    assert await stored() == []


@pytest.mark.asyncio
async def test_an_event_id_folded_into_a_deleted_refill_does_not_bring_it_back(refills):
    await record_refill_message(message(id="lid-1"), retained=False, now=NOW)
    await record_refill_message(message(id="lid-2"), retained=False, now=NOW + timedelta(minutes=5))
    await delete_refill_with_event("lid-1")

    again = await record_refill_message(
        message(id="lid-2", at="2026-11-28T09:35:00Z"), retained=True, now=NOW + timedelta(hours=2)
    )

    assert again == "refused:deleted_refill"
    assert await stored() == []


@pytest.mark.asyncio
async def test_a_new_event_after_a_deleted_refill_is_still_recorded(refills):
    await record_refill_message(message(id="door-1"), retained=False, now=NOW)
    await delete_refill_with_event("door-1")

    outcome = await record_refill_message(message(id="door-2"), retained=False, now=NOW + timedelta(minutes=1))

    assert outcome == "recorded"
    assert [row[2] for row in await stored()] == ["door-2"]


@pytest.mark.asyncio
async def test_the_deleted_event_ids_kept_are_bounded_and_the_newest_are_kept(refills):
    async with get_db() as db:
        await db.executemany(
            "INSERT INTO feeder_refill_deleted_events (source_event_id, deleted_at) VALUES (?, '2026-11-01 00:00:00')",
            [(f"old-{index}",) for index in range(DELETED_EVENT_IDS_KEPT + 5)],
        )
        await db.commit()
    await record_refill_message(message(id="newest"), retained=False, now=NOW)
    await delete_refill_with_event("newest")

    async with get_db() as db:
        async with db.execute("SELECT source_event_id FROM feeder_refill_deleted_events") as cursor:
            kept = {row[0] for row in await cursor.fetchall()}

    assert len(kept) == DELETED_EVENT_IDS_KEPT
    assert "newest" in kept
    assert "old-0" not in kept


@pytest.mark.asyncio
async def test_api_aliases_cannot_push_a_deleted_refills_mqtt_events_out_of_the_tombstones(refills):
    primary = message(id="door-1", at="2026-11-28T09:30:00Z")
    alias = message(id="door-2", at="2026-11-28T09:35:00Z")
    assert await record_refill_message(primary, retained=True, now=NOW) == "recorded"
    assert await record_refill_message(alias, retained=True, now=NOW + timedelta(minutes=5)) == "within_cooldown"
    async with get_db() as db:
        refill = await FeederRefillRepository(db).by_source_event_id("door-1")
        assert refill is not None
        await db.executemany(
            "INSERT INTO feeder_refill_event_aliases (source_event_id, refill_id) VALUES (?, ?)",
            [(f"later-api-{index}", refill.id) for index in range(DELETED_EVENT_IDS_KEPT)],
        )
        await db.commit()
    await delete_refill_with_event("door-1")

    for payload in (alias, primary):
        assert (
            await record_refill_message(payload, retained=True, now=NOW + timedelta(hours=1))
            == "refused:deleted_refill"
        )
    assert await stored() == []


async def event_ids_kept() -> int:
    async with get_db() as db:
        async with db.execute("SELECT COUNT(*) FROM feeder_refill_event_aliases") as cursor:
            row = await cursor.fetchone()
    return int(row[0])


@pytest.mark.asyncio
async def test_a_flood_of_new_ids_within_the_cooldown_keeps_a_bounded_number_of_event_ids(refills):
    outcomes = [
        await record_refill_message(message(id=f"flood-{index}"), retained=False, now=NOW + timedelta(seconds=index))
        for index in range(REFILL_MQTT_EVENT_IDS_PER_REFILL + 20)
    ]
    assert outcomes[0] == "recorded"
    assert set(outcomes[1:]) == {"within_cooldown"}
    assert len(await stored()) == 1
    assert await event_ids_kept() == REFILL_MQTT_EVENT_IDS_PER_REFILL


@pytest.mark.asyncio
async def test_an_event_id_folded_into_a_refill_is_still_one_refill_when_it_comes_again(refills):
    await record_refill_message(message(id="lid-1"), retained=False, now=NOW)
    await record_refill_message(message(id="lid-2"), retained=False, now=NOW + timedelta(minutes=5))
    again = await record_refill_message(message(id="lid-2"), retained=False, now=NOW + timedelta(hours=2))
    assert again == "same_event"
    assert len(await stored()) == 1


@pytest.mark.asyncio
async def test_a_repeated_press_within_the_cooldown_is_one_refill(refills):
    first = await record_refill_message(message(camera="birdcam"), retained=False, now=NOW)
    second = await record_refill_message(message(camera="birdcam"), retained=False, now=NOW + timedelta(minutes=4))
    assert (first, second) == ("recorded", "within_cooldown")
    assert len(await stored()) == 1


@pytest.mark.asyncio
async def test_a_future_time_or_unknown_camera_is_refused_and_nothing_is_stored(refills):
    future = await record_refill_message(message(at="2026-11-28T10:30:00Z"), retained=False, now=NOW)
    camera = await record_refill_message(message(camera="frontdoor"), retained=False, now=NOW)
    assert (future, camera) == ("refused:future_time", "refused:unknown_camera")
    assert await stored() == []


@pytest.mark.asyncio
async def test_a_stuck_sensor_stops_at_the_daily_cap(refills):
    outcomes = [
        await record_refill_message(
            message(id=f"stuck-{index}"), retained=False, now=NOW + timedelta(minutes=16 * index)
        )
        for index in range(REFILL_MQTT_DAILY_CAP + 2)
    ]
    assert outcomes.count("recorded") == REFILL_MQTT_DAILY_CAP
    assert outcomes[-2:] == ["refused:daily_cap", "refused:daily_cap"]
    assert len(await stored()) == REFILL_MQTT_DAILY_CAP


@pytest.mark.asyncio
async def test_the_cap_counts_only_the_last_24_hours_of_mqtt_refills(refills):
    for index in range(REFILL_MQTT_DAILY_CAP):
        assert (
            await record_refill_message(
                message(id=f"day-one-{index}"), retained=False, now=NOW + timedelta(minutes=16 * index)
            )
            == "recorded"
        )
    next_day = NOW + timedelta(hours=24, minutes=16 * REFILL_MQTT_DAILY_CAP)
    assert await record_refill_message(message(id="day-two"), retained=False, now=next_day) == "recorded"


@pytest.mark.asyncio
async def test_a_malformed_message_is_dropped_and_logged_without_its_body(refills):
    with capture_logs() as logs:
        outcome = await record_refill_message(
            b'{"camera": "birdcam", "token": "abc123secret"}', retained=False, now=NOW
        )
    assert outcome == "ignored:unknown_field"
    assert await stored() == []
    assert logs and all("abc123secret" not in repr(entry) for entry in logs)
    assert any(entry.get("reason") == "unknown_field" for entry in logs)


@pytest.fixture
def owner_settings(monkeypatch, tmp_path):
    import app.config as config_module

    monkeypatch.setattr(config_module, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    monkeypatch.setattr(settings.frigate, "main_topic", "frigate")
    monkeypatch.setattr(settings.frigate, "audio_topic", "birdnet/text")
    monkeypatch.setattr(settings.frigate, "refill_topic", "")
    return settings.frigate


@pytest.mark.asyncio
async def test_the_refill_topic_is_off_by_default_and_saved_trimmed(owner_settings):
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/settings")).json()["refill_topic"] == ""
        saved = await client.post("/api/settings", json={"refill_topic": "  yawamf/refill "})
        assert saved.status_code == 200, saved.text
        assert owner_settings.refill_topic == "yawamf/refill"
        assert (await client.get("/api/settings")).json()["refill_topic"] == "yawamf/refill"
        cleared = await client.post("/api/settings", json={"refill_topic": ""})
        assert cleared.status_code == 200, cleared.text
        assert owner_settings.refill_topic == ""


@pytest.mark.asyncio
@pytest.mark.parametrize("topic", ["yawamf/#", "+/refill", "frigate/events", "frigate/stats", "birdnet/text", "$SYS/x"])
async def test_a_refill_topic_that_would_hear_other_traffic_is_refused_on_save(owner_settings, topic):
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        refused = await client.post("/api/settings", json={"refill_topic": topic})
    assert refused.status_code == 422
    assert refused.json()["detail"][0]["loc"] == ["body", "refill_topic"]
    assert owner_settings.refill_topic == ""


def test_the_refill_topic_can_be_set_from_the_environment(monkeypatch, tmp_path):
    import app.config as config_module
    from app.config import Settings

    monkeypatch.setattr(config_module, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.delenv("FRIGATE__REFILL_TOPIC", raising=False)
    assert Settings.load().frigate.refill_topic == ""
    monkeypatch.setenv("FRIGATE__REFILL_TOPIC", "home/feeder/refill")
    assert Settings.load().frigate.refill_topic == "home/feeder/refill"


@pytest.mark.asyncio
async def test_with_every_frigate_camera_watched_a_message_may_name_a_frigate_camera(refills, monkeypatch):
    monkeypatch.setattr(settings.frigate, "camera", [])

    async def read_frigate_config():
        return {"cameras": {"birdcam": {}}}

    monkeypatch.setattr(refill_cameras, "read_frigate_config", read_frigate_config)
    named = await record_refill_message(message(camera="birdcam"), retained=False, now=NOW)
    unknown = await record_refill_message(message(camera="frontdoor"), retained=False, now=NOW)
    assert (named, unknown) == ("recorded", "refused:unknown_camera")
    assert [row[0] for row in await stored()] == ["birdcam"]


@pytest.mark.asyncio
async def test_a_burst_of_messages_naming_a_camera_reads_frigate_once(refills, monkeypatch):
    # A sensor or automation that floods the topic must not become a flood of Frigate config reads.
    monkeypatch.setattr(settings.frigate, "camera", [])
    reads: list[int] = []

    async def read_frigate_config():
        reads.append(1)
        return {"cameras": {"birdcam": {}}}

    monkeypatch.setattr(refill_cameras, "read_frigate_config", read_frigate_config)
    outcomes = [
        await record_refill_message(message(camera="birdcam", id=f"door-{n}"), retained=False, now=NOW)
        for n in range(20)
    ]
    assert outcomes[0] == "recorded"
    assert set(outcomes[1:]) == {"within_cooldown"}
    assert len(reads) == 1
