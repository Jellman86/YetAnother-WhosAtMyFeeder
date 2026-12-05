"""Skip for now sends a capture to the back of Needs your call, on every device (#1183).

A skipped capture is marked deferred on the server. The queue lists the captures nobody has put
off first, oldest first, then the deferred ones in the order they were skipped. Deferred captures
stay counted. A decision, a hide or a delete clears the mark, and Undo puts it back as it was.
"""

from datetime import timedelta

import httpx
import pytest

from app.config import settings
from app.database import get_db
from app.repositories import detection_repository
from app.utils.api_datetime import serialize_storage_datetime, utc_naive_now
from tests.test_undo_review_decision import (  # noqa: F401 - the fixtures are used by name
    SPARROW_COMMON,
    SUGGESTED_COMMON,
    api,
    block,
    broadcasts,
    everything,
    identify,
    owner_without_sign_in,
    seed,
    undo,
)

# The decisions here are answered without the taxonomy, audio and broadcast services.
pytestmark = pytest.mark.usefixtures("history_pool", "broadcasts")


async def clear_detections() -> None:
    async with get_db() as db:
        await db.execute("DELETE FROM detections")
        await db.commit()


async def seed_unknown(event: str, *, age_hours: float, name: str = "Unknown Bird", scientific: str | None = None):
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO detections (frigate_event, camera_name, detection_time, detection_index, score,
                                    display_name, category_name, scientific_name, manual_tagged, is_hidden)
            VALUES (?, 'feeder', ?, 0, 0.2, ?, ?, ?, 0, 0)
            """,
            (
                event,
                serialize_storage_datetime(utc_naive_now() - timedelta(hours=age_hours)),
                name,
                name,
                scientific,
            ),
        )
        await db.commit()


async def seed_established_species() -> None:
    """Enough confirmed history that a named regular is not also a new-species candidate."""
    for index in range(5):
        await seed_unknown(
            f"history-{index}", age_hours=24 * 20 + index, name="European Robin", scientific="Erithacus rubecula"
        )
    async with get_db() as db:
        await db.execute("UPDATE detections SET manual_tagged = 1, score = 0.9 WHERE frigate_event LIKE 'history-%'")
        await db.commit()


async def defer(event: str, **client_options) -> httpx.Response:
    async with api(**client_options) as client:
        return await client.post(f"/api/events/{event}/defer-review")


async def queue(query: str = "?limit=500") -> dict:
    async with api() as client:
        response = await client.get(f"/api/events/review-queue{query}")
    assert response.status_code == 200, response.text
    return response.json()


def listed(data: dict) -> list[str]:
    return [item["event"]["frigate_event"] for item in data["items"]]


async def deferred_at(event: str):
    return (await everything(event))["detection"]["review_deferred_at"]


async def set_deferred(event: str, hours_ago: float) -> None:
    async with get_db() as db:
        await db.execute(
            "UPDATE detections SET review_deferred_at = ? WHERE frigate_event = ?",
            (serialize_storage_datetime(utc_naive_now() - timedelta(hours=hours_ago)), event),
        )
        await db.commit()


@pytest.mark.asyncio
async def test_a_skipped_capture_goes_behind_every_capture_nobody_has_put_off():
    await clear_detections()
    await seed_established_species()
    for index in range(4):
        await seed_unknown(f"unknown-{index}", age_hours=10 - index)

    skipped = await defer("unknown-0")

    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["deferred"] is True
    data = await queue()
    assert listed(data) == ["unknown-1", "unknown-2", "unknown-3", "unknown-0"]
    assert data["total"] == 4, "a deferred capture is still waiting and still counted"


@pytest.mark.asyncio
async def test_deferred_captures_come_back_in_the_order_they_were_skipped():
    await clear_detections()
    await seed_established_species()
    for index in range(4):
        await seed_unknown(f"unknown-{index}", age_hours=10 - index)
    await set_deferred("unknown-1", hours_ago=1)
    await set_deferred("unknown-0", hours_ago=0.5)

    data = await queue()

    assert listed(data) == ["unknown-2", "unknown-3", "unknown-1", "unknown-0"]


@pytest.mark.asyncio
async def test_skips_at_the_same_clock_instant_follow_write_order(monkeypatch):
    await clear_detections()
    await seed_established_species()
    for index in range(3):
        await seed_unknown(f"unknown-{index}", age_hours=10 - index)
    fixed_time = utc_naive_now()
    monkeypatch.setattr(detection_repository, "utc_naive_now", lambda: fixed_time)

    for event in ("unknown-1", "unknown-0"):
        assert (await defer(event)).json()["deferred"] is True

    assert listed(await queue()) == ["unknown-2", "unknown-1", "unknown-0"]
    assert (await defer("unknown-1")).json()["deferred"] is True
    assert listed(await queue()) == ["unknown-2", "unknown-0", "unknown-1"]


@pytest.mark.asyncio
async def test_undo_restores_skip_order_even_when_the_only_deferral_was_cleared(monkeypatch):
    await clear_detections()
    await seed_established_species()
    await seed_unknown("older", age_hours=4)
    await seed_unknown("newer", age_hours=2)
    fixed_time = utc_naive_now()
    monkeypatch.setattr(detection_repository, "utc_naive_now", lambda: fixed_time)

    assert (await defer("newer")).json()["deferred"] is True
    earlier_skip = await deferred_at("newer")
    async with api() as client:
        decision = await client.post("/api/events/newer/hide")
    assert decision.status_code == 200, decision.text
    assert await deferred_at("newer") is None
    assert (await defer("older")).json()["deferred"] is True
    response = await undo("newer", decision.json()["undo_token"])

    assert response.status_code == 200, response.text
    assert await deferred_at("newer") == earlier_skip
    assert listed(await queue()) == ["newer", "older"]


@pytest.mark.asyncio
@pytest.mark.parametrize("age_hours", [400 * 24, -2])
async def test_a_capture_outside_the_longest_supported_lookback_is_not_deferred(age_hours):
    await clear_detections()
    await seed_unknown("out-of-window", age_hours=age_hours)
    response = await defer("out-of-window")
    assert response.status_code == 200, response.text
    assert response.json()["deferred"] is False
    assert await deferred_at("out-of-window") is None


@pytest.mark.asyncio
async def test_a_short_list_reads_the_captures_nobody_has_put_off_first_and_the_count_stays_whole():
    await clear_detections()
    await seed_established_species()
    for index in range(5):
        await seed_unknown(f"unknown-{index}", age_hours=10 - index)
    await set_deferred("unknown-0", hours_ago=1)
    await set_deferred("unknown-1", hours_ago=1)

    data = await queue("?limit=3")

    assert listed(data) == ["unknown-2", "unknown-3", "unknown-4"]
    assert data["total"] == 5
    assert data["unresolved_count"] == 5


@pytest.mark.asyncio
async def test_a_deferred_new_species_goes_to_the_back_too():
    await clear_detections()
    await seed_established_species()
    await seed_unknown("newcomer", age_hours=72, name="Hadeda Ibis", scientific="Bostrychia hagedash")
    await seed_unknown("waiting", age_hours=2)
    assert listed(await queue()) == ["newcomer", "waiting"]

    assert (await defer("newcomer")).status_code == 200

    data = await queue()
    assert listed(data) == ["waiting", "newcomer"]
    assert data["total"] == 2


@pytest.mark.asyncio
async def test_a_deferred_capture_still_leaves_the_rolling_window():
    await clear_detections()
    await seed_established_species()
    await seed_unknown("old", age_hours=25)
    await seed_unknown("recent", age_hours=2)
    assert (await defer("old")).status_code == 200

    data = await queue()

    assert listed(data) == ["recent"]
    assert data["total"] == 1


@pytest.mark.asyncio
async def test_skipping_again_moves_the_capture_behind_the_others_skipped_since():
    await clear_detections()
    await seed_established_species()
    for index in range(3):
        await seed_unknown(f"unknown-{index}", age_hours=10 - index)
    await set_deferred("unknown-0", hours_ago=2)
    await set_deferred("unknown-1", hours_ago=1)

    assert (await defer("unknown-0")).status_code == 200

    assert listed(await queue()) == ["unknown-2", "unknown-1", "unknown-0"]


@pytest.mark.asyncio
async def test_a_decided_or_hidden_capture_is_not_deferred():
    await clear_detections()
    await seed_unknown("decided", age_hours=2)
    await seed_unknown("hidden", age_hours=2)
    async with get_db() as db:
        await db.execute("UPDATE detections SET manual_tagged = 1 WHERE frigate_event = 'decided'")
        await db.execute("UPDATE detections SET is_hidden = 1 WHERE frigate_event = 'hidden'")
        await db.commit()

    for event in ("decided", "hidden"):
        answer = await defer(event)
        assert answer.status_code == 200, answer.text
        assert answer.json()["deferred"] is False
        assert await deferred_at(event) is None


@pytest.mark.asyncio
async def test_deferring_a_capture_that_does_not_exist_is_not_found():
    await clear_detections()

    assert (await defer("missing")).status_code == 404


@pytest.mark.asyncio
async def test_a_guest_cannot_defer_a_capture(monkeypatch):
    from app.auth import create_access_token

    await clear_detections()
    await seed_unknown("guarded", age_hours=2)
    monkeypatch.setattr(settings.auth, "enabled", True)
    monkeypatch.setattr(settings.auth, "session_secret", "defer-review-secret-with-enough-characters")
    monkeypatch.setattr(settings, "api_key", None)
    monkeypatch.setattr(settings.public_access, "enabled", True)
    guest = {"Authorization": "Bearer " + create_access_token("defer-guest", "guest")}

    refused = await defer("guarded", headers=guest)
    anonymous = await defer("guarded")

    assert refused.status_code == 403
    assert anonymous.status_code in (401, 403)
    assert await deferred_at("guarded") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("pick", [SPARROW_COMMON, "Unknown Bird", "confirm"])
async def test_a_decision_clears_the_deferral_and_its_undo_puts_it_back(pick):
    await seed("decide")
    assert (await defer("decide")).status_code == 200
    before = await everything("decide")
    assert before["detection"]["review_deferred_at"] is not None

    decided = await identify("decide", SUGGESTED_COMMON if pick == "confirm" else pick)
    assert decided.status_code == 200, decided.text
    assert await deferred_at("decide") is None

    undone = await undo("decide", decided.json()["undo_token"])

    assert undone.status_code == 200, undone.text
    assert await everything("decide") == before


@pytest.mark.asyncio
async def test_not_a_bird_clears_the_deferral_and_its_undo_puts_it_back():
    await seed("hide")
    assert (await defer("hide")).status_code == 200
    before = await everything("hide")
    async with api() as client:
        decided = await client.post("/api/events/hide/hide")
    assert decided.json()["is_hidden"] is True
    assert await deferred_at("hide") is None

    assert (await undo("hide", decided.json()["undo_token"])).status_code == 200
    assert await everything("hide") == before


@pytest.mark.asyncio
async def test_undo_of_a_decision_on_a_capture_never_skipped_leaves_it_undeferred():
    await seed("fresh")
    before = await everything("fresh")
    decided = await identify("fresh", SPARROW_COMMON)

    assert (await undo("fresh", decided.json()["undo_token"])).status_code == 200
    assert await everything("fresh") == before
    assert before["detection"]["review_deferred_at"] is None


@pytest.mark.asyncio
async def test_a_block_leaves_the_capture_waiting_with_its_deferral_and_a_skip_after_it_does_not_stop_undo(monkeypatch):
    monkeypatch.setattr(settings.classification, "blocked_species", [])
    await seed("blocked")
    assert (await defer("blocked")).status_code == 200
    first_deferral = await deferred_at("blocked")
    before = await everything("blocked")

    decided = await block("blocked")
    assert decided.status_code == 200, decided.text
    assert await deferred_at("blocked") == first_deferral, "a block leaves the capture waiting for a species"

    assert (await defer("blocked")).status_code == 200
    skipped_since = await deferred_at("blocked")

    undone = await undo("blocked", decided.json()["undo_token"])

    assert undone.status_code == 200, undone.text
    restored = await everything("blocked")
    assert restored["detection"]["review_deferred_at"] == skipped_since, "the newer skip stands"
    restored["detection"]["review_deferred_at"] = first_deferral
    assert restored == before


@pytest.mark.asyncio
async def test_a_long_queue_keeps_its_count_and_one_order_however_much_is_read():
    await clear_detections()
    await seed_established_species()
    for index in range(120):
        await seed_unknown(f"unknown-{index:03d}", age_hours=20 - index / 10)
    skipped = [f"unknown-{index:03d}" for index in range(0, 120, 4)]
    for event in skipped:
        assert (await defer(event)).json()["deferred"] is True
    unseen = [f"unknown-{index:03d}" for index in range(120) if index % 4]

    whole = await queue("?limit=500")
    first_page = await queue("?limit=12")

    assert listed(whole) == unseen + skipped, "unseen oldest first, then skipped in the order they were skipped"
    assert whole["total"] == first_page["total"] == whole["unresolved_count"] == 120
    assert listed(first_page) == listed(whole)[:12]


@pytest.mark.asyncio
async def test_skips_between_other_decisions_keep_their_order_and_the_count_falls_only_by_the_decisions():
    await clear_detections()
    await seed_established_species()
    for index in range(5):
        await seed_unknown(f"unknown-{index}", age_hours=10 - index)

    assert (await defer("unknown-0")).status_code == 200
    async with api() as client:
        assert (await client.post("/api/events/unknown-1/hide")).status_code == 200
    assert (await defer("unknown-2")).status_code == 200
    async with api() as client:
        decided = await client.patch("/api/events/unknown-3", json={"display_name": SPARROW_COMMON})
    assert decided.status_code == 200, decided.text

    data = await queue()
    assert listed(data) == ["unknown-4", "unknown-0", "unknown-2"]
    assert data["total"] == 3


@pytest.mark.asyncio
async def test_a_stale_decision_writes_nothing_and_the_capture_stays_deferred():
    await seed("stale")
    assert (await defer("stale")).status_code == 200
    before = await everything("stale")

    async with api() as client:
        refused = await client.patch(
            "/api/events/stale", json={"display_name": SPARROW_COMMON, "expected_category_name": "Sturnus vulgaris"}
        )

    assert refused.status_code == 409, refused.text
    assert await everything("stale") == before


@pytest.mark.asyncio
async def test_undo_is_refused_and_the_deferral_stays_cleared_when_another_tab_decided_since():
    await seed("contested")
    assert (await defer("contested")).status_code == 200
    decided = await identify("contested", SPARROW_COMMON)
    async with api() as client:
        other_tab = await client.patch("/api/events/contested", json={"display_name": "Unknown Bird"})
    assert other_tab.status_code == 200, other_tab.text
    after_other_tab = await everything("contested")

    refused = await undo("contested", decided.json()["undo_token"])

    assert refused.status_code == 409, refused.text
    assert await everything("contested") == after_other_tab
    assert after_other_tab["detection"]["review_deferred_at"] is None


@pytest.mark.asyncio
async def test_deleting_a_deferred_capture_takes_it_out_of_the_queue_and_the_count():
    await clear_detections()
    await seed_established_species()
    await seed_unknown("gone", age_hours=3)
    await seed_unknown("kept", age_hours=2)
    assert (await defer("gone")).status_code == 200

    async with api() as client:
        assert (await client.delete("/api/events/gone")).status_code == 200

    data = await queue()
    assert listed(data) == ["kept"]
    assert data["total"] == 1
