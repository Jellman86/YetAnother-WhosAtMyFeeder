"""Captures that kept a blocked species' name are counted for the owner, and reachable in the Explorer.

A capture blocked before Block cleared the name (#1146) has a name, so it is not Unresolved, and its
species is blocked, so it is never suggested again. Settings counts such captures per blocked entry
and names the Explorer filter that lists them.
"""

from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.auth import create_access_token
from app.config import settings
from app.config_models import BlockedSpeciesEntry
from app.database import close_db, get_db, init_db
from app.main import app
from app.repositories.detection_repository import DetectionRepository
from app.utils.api_datetime import serialize_storage_datetime, utc_naive_now

STARLING = BlockedSpeciesEntry(
    scientific_name="Onychognathus tristramii", common_name="Tristram's Starling", taxa_id=123
)
IBIS = BlockedSpeciesEntry(scientific_name="Bostrychia hagedash", common_name="Hadeda Ibis", taxa_id=456)
LEFTOVERS = "/api/settings/blocked-species/leftovers"


@pytest.fixture(autouse=True)
def clean_settings(monkeypatch):
    monkeypatch.setattr(settings.classification, "blocked_species", [])
    monkeypatch.setattr(settings.classification, "blocked_labels", [])
    from app.routers import events

    monkeypatch.setattr(events, "batch_check_clips", AsyncMock(return_value={}))


@pytest_asyncio.fixture(autouse=True)
async def clean_captures():
    await init_db()
    try:
        async with get_db() as db:
            await db.execute("DELETE FROM detections")
            await db.execute("DELETE FROM taxonomy_cache")
            await db.commit()
        yield
    finally:
        await close_db()


async def seed(
    event: str,
    display: str,
    *,
    category: str | None = None,
    scientific: str | None = None,
    common: str | None = None,
    taxa_id: int | None = None,
    manual: bool = False,
    hidden: bool = False,
) -> None:
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO detections (frigate_event, camera_name, detection_time, detection_index, score,
                                    display_name, category_name, scientific_name, common_name, taxa_id,
                                    manual_tagged, is_hidden)
            VALUES (?, 'feeder', ?, 0, 0.79, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event,
                serialize_storage_datetime(utc_naive_now() - timedelta(hours=len(event))),
                display,
                category or display,
                scientific,
                common,
                taxa_id,
                manual,
                hidden,
            ),
        )
        await db.commit()


async def seed_starling(event: str, **overrides) -> None:
    await seed(
        event,
        "Tristram's Starling",
        category=STARLING.scientific_name,
        scientific=STARLING.scientific_name,
        common=STARLING.common_name,
        taxa_id=STARLING.taxa_id,
        **overrides,
    )


def client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def leftovers() -> dict:
    async with client() as api:
        response = await api.get(LEFTOVERS)
    assert response.status_code == 200, response.text
    return response.json()


async def explorer_events(species: str) -> set[str]:
    async with client() as api:
        response = await api.get("/api/events", params={"species": species, "limit": 100})
    assert response.status_code == 200, response.text
    return {event["frigate_event"] for event in response.json()}


async def blocked_by_matcher(entry: BlockedSpeciesEntry) -> set[str]:
    """The captures the block matcher itself says carry this entry's name."""
    async with get_db() as db:
        repo = DetectionRepository(db)
        captures = await repo.get_all(limit=500)
        return {
            capture.frigate_event
            for capture in captures
            if await repo.species_is_blocked(capture, blocked_labels=(), blocked_species=(entry,))
        }


@pytest.mark.asyncio
async def test_nothing_is_reported_when_no_capture_carries_a_blocked_name(monkeypatch):
    monkeypatch.setattr(settings.classification, "blocked_species", [STARLING])
    await seed("robin", "American Robin", scientific="Turdus migratorius", taxa_id=9)

    assert await leftovers() == {"species": [], "labels": []}


@pytest.mark.asyncio
async def test_each_blocked_species_counts_the_captures_the_block_matcher_finds(monkeypatch):
    monkeypatch.setattr(settings.classification, "blocked_species", [STARLING, IBIS])
    await seed_starling("s1")
    await seed_starling("s22")
    await seed_starling("s333")
    await seed("ibis", "Hadeda Ibis", scientific=IBIS.scientific_name, common=IBIS.common_name, taxa_id=IBIS.taxa_id)
    await seed("robin", "American Robin", scientific="Turdus migratorius", taxa_id=9)

    report = await leftovers()

    counts = {item["scientific_name"]: item["capture_count"] for item in report["species"]}
    assert counts == {STARLING.scientific_name: 3, IBIS.scientific_name: 1}
    assert counts[STARLING.scientific_name] == len(await blocked_by_matcher(STARLING))
    assert counts[IBIS.scientific_name] == len(await blocked_by_matcher(IBIS))
    starling = next(item for item in report["species"] if item["taxa_id"] == STARLING.taxa_id)
    assert starling["common_name"] == STARLING.common_name


@pytest.mark.asyncio
async def test_the_explorer_filter_it_names_lists_exactly_the_counted_captures(monkeypatch):
    monkeypatch.setattr(settings.classification, "blocked_species", [STARLING])
    await seed_starling("s1")
    await seed_starling("s22")
    await seed("robin", "American Robin", scientific="Turdus migratorius", taxa_id=9)

    [starling] = (await leftovers())["species"]

    assert starling["explorer_species"] == "taxa:123"
    shown = await explorer_events(starling["explorer_species"])
    assert shown == {"s1", "s22"} == await blocked_by_matcher(STARLING)
    assert starling["capture_count"] == len(shown)


@pytest.mark.asyncio
async def test_an_older_capture_with_only_a_label_is_counted_and_found_by_its_name(monkeypatch):
    monkeypatch.setattr(settings.classification, "blocked_species", [STARLING])
    await seed("old", "Tristram's Starling")

    [starling] = (await leftovers())["species"]

    assert starling["capture_count"] == 1
    assert starling["explorer_species"] == "Tristram's Starling"
    assert await explorer_events(starling["explorer_species"]) == {"old"} == await blocked_by_matcher(STARLING)


@pytest.mark.asyncio
async def test_a_label_the_taxonomy_cache_knows_is_bridged_as_the_matcher_bridges_it(monkeypatch):
    monkeypatch.setattr(settings.classification, "blocked_species", [BlockedSpeciesEntry(taxa_id=123)])
    async with get_db() as db:
        await db.execute(
            "INSERT INTO taxonomy_cache (scientific_name, common_name, taxa_id) VALUES (?, ?, ?)",
            (STARLING.scientific_name, STARLING.common_name, STARLING.taxa_id),
        )
        await db.commit()
    await seed("old", "Tristram's Starling")

    [starling] = (await leftovers())["species"]

    assert starling["capture_count"] == 1
    assert await explorer_events(starling["explorer_species"]) == {"old"}


@pytest.mark.asyncio
async def test_captures_with_and_without_the_taxon_id_share_one_link_when_the_cache_knows_the_name(monkeypatch):
    monkeypatch.setattr(settings.classification, "blocked_species", [STARLING])
    async with get_db() as db:
        await db.execute(
            "INSERT INTO taxonomy_cache (scientific_name, common_name, taxa_id) VALUES (?, ?, ?)",
            (STARLING.scientific_name, STARLING.common_name, STARLING.taxa_id),
        )
        await db.commit()
    await seed_starling("s1")
    await seed_starling("s22")
    await seed("old", "Tristram's Starling")

    [starling] = (await leftovers())["species"]

    assert starling["capture_count"] == 3
    assert starling["explorer_species"] == "taxa:123"
    assert await explorer_events(starling["explorer_species"]) == {"s1", "s22", "old"}


@pytest.mark.asyncio
async def test_hidden_and_unknown_bird_captures_are_not_counted(monkeypatch):
    monkeypatch.setattr(settings.classification, "blocked_species", [STARLING])
    await seed_starling("seen")
    await seed_starling("hidden", hidden=True)
    await seed("rejected", "Unknown Bird")

    [starling] = (await leftovers())["species"]

    assert starling["capture_count"] == 1


@pytest.mark.asyncio
async def test_an_owner_confirmed_capture_still_counts_because_the_explorer_shows_it(monkeypatch):
    monkeypatch.setattr(settings.classification, "blocked_species", [STARLING])
    await seed_starling("auto")
    await seed_starling("confirmed", manual=True)

    [starling] = (await leftovers())["species"]

    assert starling["capture_count"] == 2
    assert await explorer_events(starling["explorer_species"]) == {"auto", "confirmed"}


@pytest.mark.asyncio
async def test_an_older_blocked_label_is_counted_apart_from_the_species(monkeypatch):
    monkeypatch.setattr(settings.classification, "blocked_labels", ["Hadeda Ibis"])
    monkeypatch.setattr(settings.classification, "blocked_species", [STARLING])
    await seed_starling("s1")
    await seed("ibis", "Hadeda Ibis (juvenile)")

    report = await leftovers()

    assert [(item["scientific_name"], item["capture_count"]) for item in report["species"]] == [
        (STARLING.scientific_name, 1)
    ]
    assert report["labels"] == [
        {"label": "Hadeda Ibis", "capture_count": 1, "explorer_species": "Hadeda Ibis (juvenile)"}
    ]


@pytest.mark.asyncio
async def test_nothing_is_changed_by_reading(monkeypatch):
    monkeypatch.setattr(settings.classification, "blocked_species", [STARLING])
    await seed_starling("s1")

    await leftovers()

    async with get_db() as db:
        stored = await DetectionRepository(db).get_by_frigate_event("s1")
    assert stored.display_name == "Tristram's Starling"
    assert stored.scientific_name == STARLING.scientific_name
    assert settings.classification.blocked_species == [STARLING]


@pytest.mark.asyncio
async def test_a_guest_cannot_read_which_names_are_blocked(monkeypatch):
    monkeypatch.setattr(settings.classification, "blocked_species", [STARLING])
    monkeypatch.setattr(settings.auth, "enabled", True)
    monkeypatch.setattr(settings.auth, "session_secret", "blocked-leftovers-secret-with-enough-characters")
    monkeypatch.setattr(settings, "api_key", None)
    monkeypatch.setattr(settings.public_access, "enabled", True)
    await seed_starling("s1")

    async with client() as api:
        anonymous = await api.get(LEFTOVERS)
        guest = await api.get(
            LEFTOVERS, headers={"Authorization": "Bearer " + create_access_token("leftovers-guest", "guest")}
        )

    assert anonymous.status_code in (401, 403)
    assert guest.status_code == 403
    assert "Tristram" not in anonymous.text + guest.text
