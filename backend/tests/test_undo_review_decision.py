"""Undoing the last decision made in Needs your call (#1179).

Undo puts the capture back exactly as it was before the decision, and nothing else. It refuses,
writing nothing, when anything changed the capture after the decision, and a block only takes its
species off the blocked list when that block put it there.
"""

from datetime import timedelta
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.config import settings
from app.config_models import BlockedSpeciesEntry
from app.database import get_db
from app.main import app
from app.repositories.bird_observation_repository import BirdObservationRepository
from app.services.bird_observation_selection import BirdObservation, BirdObservationSelection
from app.utils.api_datetime import serialize_storage_datetime, utc_naive_now

pytestmark = pytest.mark.usefixtures("history_pool")

SUGGESTED = "Onychognathus tristramii"
SUGGESTED_COMMON = "Tristram's Starling"
SPARROW = "Passer montanus"
SPARROW_COMMON = "Eurasian Tree Sparrow"
PHOTO_INPUT = '{"source":"recording_frame","supporting_frames":2}'
SUGGESTED_ENTRY = BlockedSpeciesEntry(scientific_name=SUGGESTED, common_name=SUGGESTED_COMMON, taxa_id=123)


@pytest.fixture(autouse=True)
def owner_without_sign_in(monkeypatch):
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    monkeypatch.setattr(settings.classification, "blocked_species", [])
    monkeypatch.setattr(settings.classification, "blocked_labels", [])
    monkeypatch.setattr(settings.classification, "display_common_names", True)
    from app.routers import events

    monkeypatch.setattr(events, "batch_check_clips", AsyncMock(return_value={}))
    monkeypatch.setattr(events, "_get_active_model_id_for_feedback", lambda: "undo-test-model")


@pytest.fixture
def broadcasts():
    sent = AsyncMock()
    with (
        patch("app.routers.events.broadcaster.broadcast", new=sent),
        patch(
            "app.routers.events.taxonomy_service.get_names",
            new=AsyncMock(return_value={"scientific_name": SPARROW, "common_name": SPARROW_COMMON, "taxa_id": 13858}),
        ),
        patch(
            "app.routers.events.audio_service.correlate_species",
            new=AsyncMock(return_value=(True, SPARROW, 0.71)),
        ),
    ):
        yield sent


def api(*, raise_app_exceptions: bool = True, headers: dict | None = None) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=raise_app_exceptions)
    return httpx.AsyncClient(transport=transport, base_url="http://test", headers=headers or {})


async def seed(event: str, *, earlier_choice: bool = False) -> None:
    async with get_db() as db:
        await db.execute("DELETE FROM classification_feedback WHERE frigate_event = ?", (event,))
        await db.execute("DELETE FROM detections WHERE frigate_event = ?", (event,))
        await db.execute(
            """
            INSERT INTO detections (frigate_event, camera_name, detection_time, detection_index, score,
                                    display_name, category_name, manual_tagged, is_hidden)
            VALUES (?, 'feeder', ?, 0, 0.2, 'Unknown Bird', 'Unknown Bird', 0, 0)
            """,
            (event, serialize_storage_datetime(utc_naive_now() - timedelta(hours=1))),
        )
        await db.execute(
            """
            UPDATE detections SET display_name = ?, category_name = ?, scientific_name = ?, common_name = ?,
                taxa_id = 123, score = 0.52, detection_index = 2, classification_input_json = ?,
                video_classification_label = ?, video_classification_score = 0.48,
                video_classification_status = 'completed', audio_confirmed = 1, audio_species = ?, audio_score = 0.6
            WHERE frigate_event = ?
            """,
            (SUGGESTED_COMMON, SUGGESTED, SUGGESTED, SUGGESTED_COMMON, PHOTO_INPUT, SUGGESTED, SUGGESTED, event),
        )
        if earlier_choice:
            await db.execute(
                """INSERT OR REPLACE INTO detection_species_choices
                   (detection_id, category_name, display_name, scientific_name, common_name)
                   SELECT id, 'Sturnus vulgaris', 'Common Starling', 'Sturnus vulgaris', 'Common Starling'
                   FROM detections WHERE frigate_event = ?""",
                (event,),
            )
        await db.commit()


async def everything(event: str) -> dict:
    """The capture's row and every row a decision can add or replace for it."""
    async with get_db() as db:
        db.row_factory = None
        cursor = await db.execute("SELECT * FROM detections WHERE frigate_event = ?", (event,))
        names = [column[0] for column in cursor.description]
        row = await cursor.fetchone()
        detection = dict(zip(names, row))
        choice = await (
            await db.execute(
                """SELECT category_name, display_name, scientific_name, common_name
                   FROM detection_species_choices WHERE detection_id = ?""",
                (detection["id"],),
            )
        ).fetchone()
        feedback = await (
            await db.execute("SELECT id FROM classification_feedback WHERE frigate_event = ?", (event,))
        ).fetchall()
        rejections = await (
            await db.execute("SELECT id FROM detection_species_rejections WHERE detection_id = ?", (detection["id"],))
        ).fetchall()
    return {
        "detection": detection,
        "choice": tuple(choice) if choice else None,
        "feedback": sorted(r[0] for r in feedback),
        "rejections": sorted(r[0] for r in rejections),
    }


async def identify(event: str, name: str) -> httpx.Response:
    async with api() as client:
        return await client.patch(
            f"/api/events/{event}", json={"display_name": name, "expected_category_name": SUGGESTED}
        )


async def undo(event: str, token: str | None, **client_options) -> httpx.Response:
    async with api(**client_options) as client:
        return await client.post(f"/api/events/{event}/undo-decision", json={"undo_token": token or ""})


async def write_elsewhere(event: str, assignments: str) -> None:
    async with get_db() as db:
        await db.execute(f"UPDATE detections SET {assignments} WHERE frigate_event = ?", (event,))
        await db.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("pick", [SPARROW_COMMON, "Unknown Bird"])
@pytest.mark.parametrize("earlier_choice", [False, True])
async def test_undo_of_a_species_pick_restores_the_capture_exactly(broadcasts, pick, earlier_choice):
    await seed("pick", earlier_choice=earlier_choice)
    before = await everything("pick")

    decided = await identify("pick", pick)
    assert decided.status_code == 200, decided.text
    token = decided.json()["undo_token"]
    assert token
    changed = await everything("pick")
    assert changed["detection"]["manual_tagged"] == 1
    assert changed["feedback"], "the misclick taught a correction that the undo must take back"

    undone = await undo("pick", token)

    assert undone.status_code == 200, undone.text
    assert undone.json()["display_name"] == SUGGESTED_COMMON
    assert undone.json()["manual_tagged"] is False
    assert await everything("pick") == before
    sent = [call.args[0] for call in broadcasts.await_args_list]
    assert sent[-1]["type"] == "detection_updated"
    assert sent[-1]["data"]["display_name"] == SUGGESTED_COMMON


@pytest.mark.asyncio
async def test_undo_of_a_confirmation_restores_the_unconfirmed_capture_exactly(broadcasts):
    await seed("confirm")
    before = await everything("confirm")

    decided = await identify("confirm", SUGGESTED_COMMON)
    assert decided.json()["status"] == "unchanged"
    assert (await everything("confirm"))["detection"]["manual_tagged"] == 1

    assert (await undo("confirm", decided.json()["undo_token"])).status_code == 200
    assert await everything("confirm") == before


@pytest.mark.asyncio
async def test_undo_of_not_a_bird_shows_the_capture_again(broadcasts):
    await seed("hidden")
    before = await everything("hidden")
    async with api() as client:
        decided = await client.post("/api/events/hidden/hide")
    assert decided.json()["is_hidden"] is True

    undone = await undo("hidden", decided.json()["undo_token"])

    assert undone.status_code == 200, undone.text
    assert undone.json()["is_hidden"] is False
    assert await everything("hidden") == before


async def block(event: str) -> httpx.Response:
    async with api() as client:
        return await client.post(f"/api/events/{event}/block-species", json={"expected_category_name": SUGGESTED})


@pytest.mark.asyncio
async def test_undo_of_a_block_restores_the_capture_and_removes_the_entry_it_added(broadcasts):
    await seed("blocked")
    before = await everything("blocked")

    decided = await block("blocked")
    assert decided.status_code == 200, decided.text
    assert settings.classification.blocked_species == [SUGGESTED_ENTRY]
    assert (await everything("blocked"))["rejections"]

    undone = await undo("blocked", decided.json()["undo_token"])

    assert undone.status_code == 200, undone.text
    assert undone.json()["display_name"] == SUGGESTED_COMMON
    assert await everything("blocked") == before
    assert settings.classification.blocked_species == []
    changes = [call.args[0] for call in broadcasts.await_args_list if call.args[0]["type"] == "settings_updated"]
    assert len(changes) == 2, "the block and its undo each tell other tabs the list changed"


@pytest.mark.asyncio
async def test_stale_settings_tabs_keep_a_needs_your_call_block_and_its_undo(broadcasts):
    event = "blocked-between-settings-reads"
    await seed(event)
    async with api() as client:
        before_block = (await client.get("/api/settings")).json()
        decided = await block(event)
        assert decided.status_code == 200, decided.text
        while_blocked = (await client.get("/api/settings")).json()

        async def save_from(loaded: dict) -> dict:
            response = await client.post(
                "/api/settings",
                json={
                    "classification_threshold": loaded["classification_threshold"],
                    "blocked_species": loaded["blocked_species"],
                    "blocked_species_base": loaded["blocked_species"],
                },
            )
            assert response.status_code == 200, response.text
            return (await client.get("/api/settings")).json()

        assert (await save_from(before_block))["blocked_species"] == [SUGGESTED_ENTRY.model_dump()]
        undone = await undo(event, decided.json()["undo_token"])
        assert undone.status_code == 200, undone.text
        assert (await save_from(while_blocked))["blocked_species"] == []


@pytest.mark.asyncio
async def test_undo_of_a_block_leaves_a_list_that_already_named_the_species_alone(broadcasts, monkeypatch):
    monkeypatch.setattr(settings.classification, "blocked_species", [SUGGESTED_ENTRY])
    await seed("already")
    before = await everything("already")

    decided = await block("already")
    assert decided.status_code == 200, decided.text

    assert (await undo("already", decided.json()["undo_token"])).status_code == 200
    assert await everything("already") == before
    assert settings.classification.blocked_species == [SUGGESTED_ENTRY]
    assert not [call for call in broadcasts.await_args_list if call.args[0]["type"] == "settings_updated"]


@pytest.mark.asyncio
async def test_undo_of_a_block_whose_entry_was_already_removed_in_settings_leaves_the_list_alone(
    broadcasts, monkeypatch
):
    await seed("removed")
    before = await everything("removed")
    decided = await block("removed")
    monkeypatch.setattr(settings.classification, "blocked_species", [])

    assert (await undo("removed", decided.json()["undo_token"])).status_code == 200
    assert await everything("removed") == before
    assert settings.classification.blocked_species == []


@pytest.mark.asyncio
async def test_undo_of_a_block_keeps_the_entry_a_later_block_of_another_capture_relies_on(broadcasts):
    await seed("first-block")
    await seed("second-block")
    before = await everything("first-block")
    first = await block("first-block")
    second = await block("second-block")
    assert first.status_code == 200 and second.status_code == 200, (first.text, second.text)
    second_blocked = await everything("second-block")
    broadcasts.reset_mock()

    undone = await undo("first-block", first.json()["undo_token"])

    assert undone.status_code == 200, undone.text
    assert await everything("first-block") == before
    assert await everything("second-block") == second_blocked
    assert settings.classification.blocked_species == [SUGGESTED_ENTRY], "the second block still stands on it"
    assert not [call for call in broadcasts.await_args_list if call.args[0]["type"] == "settings_updated"]


@pytest.mark.asyncio
async def test_a_rejection_older_than_the_block_does_not_keep_its_entry(broadcasts, monkeypatch):
    await seed("older-block")
    await seed("newer-block")
    assert (await block("older-block")).status_code == 200
    monkeypatch.setattr(settings.classification, "blocked_species", [])
    before = await everything("newer-block")
    decided = await block("newer-block")
    assert settings.classification.blocked_species == [SUGGESTED_ENTRY]

    assert (await undo("newer-block", decided.json()["undo_token"])).status_code == 200
    assert await everything("newer-block") == before
    assert settings.classification.blocked_species == []


@pytest.mark.asyncio
async def test_a_failed_settings_save_leaves_the_block_in_place_and_the_undo_can_be_retried(broadcasts, monkeypatch):
    await seed("retry")
    before = await everything("retry")
    decided = await block("retry")
    blocked = await everything("retry")
    token = decided.json()["undo_token"]

    with monkeypatch.context() as failing:
        failing.setattr(type(settings), "save", AsyncMock(side_effect=OSError("save failed")))
        failed = await undo("retry", token, raise_app_exceptions=False)

    assert failed.status_code == 500
    assert await everything("retry") == blocked
    assert settings.classification.blocked_species == [SUGGESTED_ENTRY]
    assert (await undo("retry", token)).status_code == 200
    assert await everything("retry") == before
    assert settings.classification.blocked_species == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "newer_change",
    [
        "display_name = 'House Sparrow', category_name = 'Passer domesticus'",
        "video_classification_status = 'pending', video_classification_label = NULL",
        "is_hidden = 1",
    ],
)
async def test_undo_is_refused_and_writes_nothing_after_a_newer_change(broadcasts, newer_change):
    await seed("newer")
    decided = await identify("newer", SPARROW_COMMON)
    await write_elsewhere("newer", newer_change)
    newer = await everything("newer")

    refused = await undo("newer", decided.json()["undo_token"])

    assert refused.status_code == 409, refused.text
    detail = refused.json()["detail"]
    assert detail["code"] == "decision_changed"
    assert "changed after" in detail["message"]
    assert await everything("newer") == newer


@pytest.mark.asyncio
async def test_undo_of_a_block_is_refused_after_a_video_result_and_keeps_the_block(broadcasts):
    await seed("video-after-block")
    decided = await block("video-after-block")
    await write_elsewhere("video-after-block", "video_classification_score = 0.97")
    newer = await everything("video-after-block")

    refused = await undo("video-after-block", decided.json()["undo_token"])

    assert refused.status_code == 409
    assert await everything("video-after-block") == newer
    assert settings.classification.blocked_species == [SUGGESTED_ENTRY]


@pytest.mark.asyncio
async def test_a_later_decision_on_the_same_capture_makes_the_earlier_undo_refuse(broadcasts):
    await seed("twice")
    first = await identify("twice", SPARROW_COMMON)
    async with api() as client:
        second = await client.patch("/api/events/twice", json={"display_name": "Unknown Bird"})
    assert second.status_code == 200
    newer = await everything("twice")

    assert (await undo("twice", first.json()["undo_token"])).status_code == 409
    assert await everything("twice") == newer


@pytest.mark.asyncio
async def test_a_spent_unknown_or_misdirected_token_is_refused_plainly(broadcasts):
    await seed("spent")
    await seed("elsewhere")
    decided = await identify("spent", SPARROW_COMMON)
    token = decided.json()["undo_token"]

    misdirected = await undo("elsewhere", token)
    assert misdirected.status_code == 410
    assert misdirected.json()["detail"]["code"] == "undo_unavailable"
    assert "can no longer be undone" in misdirected.json()["detail"]["message"]

    assert (await undo("spent", token)).status_code == 200
    assert (await undo("spent", token)).status_code == 410
    assert (await undo("spent", "never-issued")).status_code == 410


@pytest.mark.asyncio
async def test_a_guest_cannot_undo_a_decision(broadcasts, monkeypatch):
    from app.auth import create_access_token

    await seed("guarded")
    decided = await identify("guarded", SPARROW_COMMON)
    after = await everything("guarded")
    monkeypatch.setattr(settings.auth, "enabled", True)
    monkeypatch.setattr(settings.auth, "session_secret", "undo-decision-secret-with-enough-characters")
    monkeypatch.setattr(settings, "api_key", None)
    monkeypatch.setattr(settings.public_access, "enabled", True)
    guest = {"Authorization": "Bearer " + create_access_token("undo-guest", "guest")}

    refused = await undo("guarded", decided.json()["undo_token"], headers=guest)
    anonymous = await undo("guarded", decided.json()["undo_token"])

    assert refused.status_code == 403
    assert anonymous.status_code in (401, 403)
    assert await everything("guarded") == after


async def seed_counted_bird(event: str) -> int:
    selection = BirdObservationSelection(
        "frigate_snapshot",
        0,
        "whole",
        (
            BirdObservation("bird-1", (10, 10, 60, 60), 0.9, "Unknown Bird", "Unknown Bird", 0.31),
            BirdObservation("bird-2", (70, 10, 120, 60), 0.9, SUGGESTED, SUGGESTED, 0.91),
        ),
    )
    async with get_db() as db:
        repo = BirdObservationRepository(db)
        await repo.replace_generated(event, selection)
        return (await repo.list_for_event(event))[0]["id"]


async def counted_bird(event: str, bird_id: int) -> tuple:
    async with get_db() as db:
        return await (
            await db.execute(
                "SELECT species, manual_species, is_hidden FROM bird_observations WHERE frigate_event = ? AND id = ?",
                (event, bird_id),
            )
        ).fetchone()


@pytest.mark.asyncio
async def test_undo_also_puts_back_the_counted_bird_the_pick_named(broadcasts):
    await seed("counted")
    bird_id = await seed_counted_bird("counted")
    bird_before = await counted_bird("counted", bird_id)
    before = await everything("counted")
    decided = await identify("counted", SPARROW_COMMON)
    token = decided.json()["undo_token"]
    async with api() as client:
        synced = await client.patch(
            f"/api/frigate/counted/birds/{bird_id}", json={"species": SPARROW, "undo_token": token}
        )
    assert synced.status_code == 200, synced.text
    assert (await counted_bird("counted", bird_id))[:2] == (SPARROW, 1)

    assert (await undo("counted", token)).status_code == 200
    assert await counted_bird("counted", bird_id) == bird_before
    assert await everything("counted") == before


@pytest.mark.asyncio
async def test_undo_is_refused_when_the_counted_bird_was_renamed_since(broadcasts):
    await seed("counted-later")
    bird_id = await seed_counted_bird("counted-later")
    decided = await identify("counted-later", SPARROW_COMMON)
    token = decided.json()["undo_token"]
    async with api() as client:
        await client.patch(
            f"/api/frigate/counted-later/birds/{bird_id}", json={"species": SPARROW, "undo_token": token}
        )
        await client.patch(f"/api/frigate/counted-later/birds/{bird_id}", json={"species": SUGGESTED})
    after = await everything("counted-later")

    assert (await undo("counted-later", token)).status_code == 409
    assert (await counted_bird("counted-later", bird_id))[0] == SUGGESTED
    assert await everything("counted-later") == after
