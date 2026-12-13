"""Needs your call must cover every detection waiting in its window, not a recent page (#917).

The Dashboard used to count from its newest 50 detections, so an unknown bird fell out of the
queue as soon as 50 others had arrived, and the panel could say nothing was waiting.
"""

from datetime import timedelta, timezone

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.config import settings
from app.database import close_db, get_db, init_db
from app.main import app
from app.utils.api_datetime import serialize_storage_datetime, utc_naive_now
from app.utils.canonical_species import UNKNOWN_BIRD_DISPLAY_LABEL, user_facing_species_label

THRESHOLD = 0.6


@pytest_asyncio.fixture(autouse=True)
async def clean_detections(monkeypatch):
    monkeypatch.setattr(settings.classification, "threshold", THRESHOLD)
    await init_db()
    try:
        async with get_db() as db:
            await db.execute("DELETE FROM detections")
            await db.execute("DELETE FROM species_daily_totals")
            await db.execute("DELETE FROM daily_totals_days")
            await db.execute("DELETE FROM lost_captures")
            await db.commit()
        yield
    finally:
        await close_db()


async def seed(
    event: str,
    *,
    name: str = "European Robin",
    category: str | None = None,
    score: float = 0.9,
    age_hours: float = 1,
    hidden: int = 0,
    manual: int = 0,
    scientific: str | None = "Erithacus rubecula",
    stored_at: str | None = None,
) -> None:
    at = stored_at or serialize_storage_datetime(utc_naive_now() - timedelta(hours=age_hours))
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO detections (frigate_event, camera_name, detection_time, detection_index, score,
                                    display_name, category_name, scientific_name, is_hidden, manual_tagged)
            VALUES (?, 'cam', ?, 1, ?, ?, ?, ?, ?, ?)
            """,
            (event, at, score, name, category if category is not None else name, scientific, hidden, manual),
        )
        await db.commit()


async def seed_established_species() -> None:
    """Enough history that a regular is not also a new-species candidate."""
    for index in range(5):
        await seed(f"history-{index}", age_hours=24 * 20 + index)


async def read_queue(query: str = "") -> dict:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(f"/api/events/review-queue{query}")
    assert response.status_code == 200, response.text
    return response.json()


def events(data: dict) -> list[str]:
    return [item["event"]["frigate_event"] for item in data["items"]]


@pytest.mark.asyncio
async def test_unknown_birds_stay_in_the_queue_however_many_visits_arrive_after_them():
    await seed_established_species()
    for index in range(24):
        await seed(f"unknown-{index}", name="Unknown Bird", age_hours=20 - index / 10, scientific=None)
    for index in range(60):
        await seed(f"named-{index}", age_hours=2 - index / 100)

    data = await read_queue("?limit=500")

    assert data["total"] == 24
    assert len(data["items"]) == 24
    assert {item["reason"] for item in data["items"]} == {"unknown_species"}


@pytest.mark.asyncio
async def test_total_stays_true_when_the_list_is_limited_and_oldest_comes_first():
    await seed_established_species()
    for index in range(9):
        await seed(f"unknown-{index}", name="Unknown Bird", age_hours=9 - index, scientific=None)

    data = await read_queue("?limit=4")

    assert data["total"] == 9
    assert events(data) == ["unknown-0", "unknown-1", "unknown-2", "unknown-3"]


@pytest.mark.asyncio
async def test_only_detections_inside_the_window_are_waiting():
    await seed_established_species()
    await seed("inside", name="Unknown Bird", age_hours=23, scientific=None)
    await seed("outside", name="Unknown Bird", age_hours=25, scientific=None)

    data = await read_queue()

    assert events(data) == ["inside"]
    assert data["window_start"] < data["window_end"]


@pytest.mark.asyncio
async def test_a_score_on_the_threshold_is_named_and_one_below_it_waits():
    await seed_established_species()
    await seed("on-threshold", score=THRESHOLD)
    await seed("below-threshold", score=THRESHOLD - 0.01)

    data = await read_queue()

    assert events(data) == ["below-threshold"]
    assert {item["reason"] for item in data["items"]} == {"low_score"}


@pytest.mark.asyncio
async def test_hidden_and_owner_decided_detections_ask_for_nothing():
    await seed_established_species()
    await seed("hidden", name="Unknown Bird", hidden=1, scientific=None)
    await seed("owner-unknown", name="Unknown Bird", manual=1, scientific=None)
    await seed("owner-low", score=0.1, manual=1)

    data = await read_queue()

    assert data["total"] == 0
    assert data["items"] == []


@pytest.mark.parametrize(
    "name, category",
    [
        ("Unknown Bird", "Unknown Bird"),
        ("unknown bird", "unknown bird"),
        ("  Unknown Bird  ", "Unknown Bird"),
        ("background", "background"),
        ("Unidentified", "Unidentified"),
        ("Thrushes and allies", "Thrushes and allies"),
        ("Life", "Life"),
        ("", "background"),
        ("European Robin", "background"),
    ],
)
@pytest.mark.asyncio
async def test_every_label_shown_as_unknown_is_queued_as_unknown(name, category):
    assert user_facing_species_label(name, raw_label=category) == UNKNOWN_BIRD_DISPLAY_LABEL
    await seed_established_species()
    await seed("presented-unknown", name=name, category=category)

    data = await read_queue()

    assert events(data) == ["presented-unknown"]
    assert data["items"][0]["reason"] == "unknown_species"
    assert data["items"][0]["event"]["display_name"] == UNKNOWN_BIRD_DISPLAY_LABEL


@pytest.mark.parametrize("name", ["European Robin", "Sand allies"])
@pytest.mark.asyncio
async def test_a_named_species_is_not_mistaken_for_an_unknown_one(name):
    assert user_facing_species_label(name, raw_label=name) != UNKNOWN_BIRD_DISPLAY_LABEL
    await seed_established_species()
    await seed("named-1", name=name)
    await seed("named-2", name=name)
    await seed("named-3", name=name)
    await seed("named-4", name=name)

    data = await read_queue()

    assert data["total"] == 0


@pytest.mark.parametrize("name", ["Unknown  Bird", "Unknown\tBird", "\t"])
@pytest.mark.asyncio
async def test_labels_only_python_reads_as_unknown_are_still_queued(name):
    assert user_facing_species_label(name, raw_label="Unknown Bird") == UNKNOWN_BIRD_DISPLAY_LABEL
    await seed_established_species()
    await seed("odd-whitespace", name=name, category="Unknown Bird", score=0.95, scientific=None)

    data = await read_queue()

    assert events(data) == ["odd-whitespace"]


@pytest.mark.asyncio
async def test_every_stored_time_format_is_placed_correctly_in_the_window():
    await seed_established_species()
    now = utc_naive_now()
    old_t = (now - timedelta(hours=25)).isoformat()
    inside_t = (now - timedelta(hours=1)).isoformat()
    oldest_inside = (now - timedelta(hours=20)).isoformat()
    aware = (now - timedelta(hours=10)).replace(tzinfo=timezone.utc).isoformat()
    newer_space = serialize_storage_datetime(now - timedelta(hours=5))
    for event, stored_at in (
        ("before-window-t", old_t),
        ("inside-t", inside_t),
        ("oldest-t", oldest_inside),
        ("aware", aware),
        ("space", newer_space),
    ):
        await seed(event, name="Unknown Bird", scientific=None, stored_at=stored_at)

    data = await read_queue()

    assert events(data) == ["oldest-t", "aware", "space", "inside-t"]
    assert data["total"] == 4
    assert events(await read_queue("?limit=1")) == ["oldest-t"]


@pytest.mark.asyncio
async def test_every_new_species_is_counted_however_many_there_are():
    await seed_established_species()
    for index in range(205):
        await seed(f"new-{index}", name=f"Species {index}", age_hours=48, scientific=f"Genus species{index}")

    data = await read_queue("?limit=3")

    assert data["total"] == 205
    assert len(data["items"]) == 3


@pytest.mark.asyncio
async def test_a_new_species_older_than_the_window_is_counted_once_and_says_why():
    await seed_established_species()
    await seed("newcomer", name="Hadeda Ibis", age_hours=72, scientific="Bostrychia hagedash", score=0.9)
    await seed("waiting", name="Unknown Bird", age_hours=2, scientific=None)

    data = await read_queue()

    assert data["total"] == 2
    assert events(data) == ["newcomer", "waiting"]
    newcomer = data["items"][0]
    assert newcomer["reason"] == "new_species"
    assert newcomer["species_sightings"] == 1


@pytest.mark.asyncio
async def test_a_detection_qualifying_both_ways_counts_once_with_the_sharper_reason():
    await seed_established_species()
    await seed("both", name="Hadeda Ibis", age_hours=2, scientific="Bostrychia hagedash", score=0.2)

    data = await read_queue()

    assert data["total"] == 1
    assert events(data) == ["both"]
    assert data["items"][0]["reason"] == "new_species"


@pytest.mark.asyncio
async def test_a_limit_reaches_newcomers_and_waiting_detections_in_one_oldest_first_order():
    await seed_established_species()
    await seed("waiting-old", name="Unknown Bird", age_hours=20, scientific=None)
    await seed("newcomer", name="Hadeda Ibis", age_hours=72, scientific="Bostrychia hagedash")
    await seed("waiting-new", name="Unknown Bird", age_hours=1, scientific=None)

    data = await read_queue("?limit=2")

    assert data["total"] == 3
    assert events(data) == ["newcomer", "waiting-old"]


@pytest.mark.asyncio
async def test_guests_cannot_read_the_queue(monkeypatch):
    monkeypatch.setattr(settings.auth, "enabled", True)
    monkeypatch.setattr(settings.auth, "password_hash", "not-a-real-hash")
    monkeypatch.setattr(settings.public_access, "enabled", True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/events/review-queue")
    assert response.status_code in {401, 403}


@pytest.mark.asyncio
async def test_blocked_species_are_filtered_from_both_new_species_reads(monkeypatch):
    from app.config_models import BlockedSpeciesEntry

    monkeypatch.setattr(settings.classification, "blocked_labels", ["Other Bird"])
    monkeypatch.setattr(
        settings.classification, "blocked_species", [BlockedSpeciesEntry(scientific_name="Onychognathus tristramii")]
    )
    await seed("blocked", name="Tristram's Starling", scientific="Onychognathus tristramii")
    await seed("blocked-label", name="Alt name", category="Other Bird (Adult Male)", scientific="Other bird")
    await seed("still-shown", name="Great Tit", scientific="Parus major")

    data = await read_queue("?limit=1")
    assert events(data) == ["still-shown"]
    assert data["total"] == data["additional_new_species_count"] == 1
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/events/new-species?max_sightings=3")
    assert [item["frigate_event"] for item in response.json()["items"]] == ["still-shown"]


@pytest.mark.asyncio
async def test_additional_new_species_count_excludes_overlap_even_when_the_read_is_paginated():
    await seed("unnamed", name="Unknown Bird", age_hours=4, scientific=None)
    await seed("both", name="Hadeda Ibis", age_hours=3, scientific="Bostrychia hagedash", score=0.2)
    await seed("newer", name="Great Tit", age_hours=2, scientific="Parus major")
    await seed("outside", name="Black Swan", age_hours=72, scientific="Cygnus atratus", score=0.2)

    data = await read_queue("?limit=1")
    assert data["total"] == 4
    assert data["unresolved_count"] == 2
    assert data["additional_new_species_count"] == 2
    assert events(data) == ["outside"]


@pytest.mark.asyncio
async def test_single_day_burst_of_new_species_stays_as_one_review_queue_item():
    """Six unconfirmed detections in one afternoon stay in review-queue as one entry (#1270)."""
    await seed_established_species()
    for index in range(6):
        await seed(
            f"siskin-{index}",
            name="Pine Siskin",
            scientific="Spinus pinus",
            score=0.78,
            age_hours=2 - index * 0.1,
        )

    data = await read_queue()

    assert data["total"] == 1
    assert data["unresolved_count"] == 0
    assert data["additional_new_species_count"] == 1
    assert events(data) == ["siskin-5"]
    assert data["items"][0]["reason"] == "new_species"
    assert data["items"][0]["species_sightings"] == 6


@pytest.mark.asyncio
async def test_review_queue_excludes_short_retention_regular_backed_by_daily_totals():
    await seed_established_species()
    await seed("finch-1", name="House Finch", scientific="Haemorhous mexicanus", score=0.92, age_hours=1)
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO daily_totals_days (day, sealed_at, complete)
            VALUES (date('now', '-20 days'), datetime('now', '-13 days'), 1)
            """
        )
        await db.execute(
            """
            INSERT INTO species_daily_totals (
                day, species_key, species_id, taxa_id, scientific_name, common_name,
                display_name, capture_count, visit_count
            )
            VALUES (
                date('now', '-20 days'), 'species:999', 999, 1001, 'Haemorhous mexicanus',
                'House Finch', 'House Finch', 12, 4
            )
            """
        )
        await db.commit()

    data = await read_queue()

    assert data["total"] == 0
    assert data["items"] == []


@pytest.mark.asyncio
async def test_noncanonical_substring_label_is_queued_as_unknown_not_new_species():
    """Non-canonical labels like 'Finches and allies' never enter the new-species queue."""
    await seed_established_species()
    await seed("sub-1", name="Finches and allies", category="Finches and allies", score=0.95, scientific=None)
    await seed("sub-2", name="Rare Finch", category="Finches and allies", score=0.95, scientific=None)

    data = await read_queue()

    assert data["total"] == 2
    assert data["unresolved_count"] == 2
    assert data["additional_new_species_count"] == 0
    assert {item["reason"] for item in data["items"]} == {"unknown_species"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        new_species_res = await client.get("/api/events/new-species")
    assert new_species_res.status_code == 200
    assert new_species_res.json()["items"] == []
