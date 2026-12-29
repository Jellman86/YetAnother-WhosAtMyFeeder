"""An owner can name any species the app shows, and every screen that names it follows (#1326).

The three screens the request names read their names from different places: stored captures,
BirdNET-Go's calls and eBird's reports. Most birds only ever heard or reported nearby have no
taxonomy cache row, and the sources do not always agree on a scientific name.
"""

import sqlite3
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import pytest_asyncio

from app.config import settings
from app.database import get_db
from app.main import app
from app.services.species_catalog_migrations import upgrade_catalog
from app.services.taxonomy.taxonomy_service import TaxonomyLookupUnavailable, taxonomy_service

pytestmark = [pytest.mark.usefixtures("history_pool", "catalogue", "clean_history"), pytest.mark.asyncio]

URL = "/api/species/common-name-override"
SANDPIPER = "Actitis hypoleucos"
# BirdNET-Go's name for the jackdaw and iNaturalist's: one bird, recorded as synonyms.
HEARD_JACKDAW = "Corvus monedula"
SEEN_JACKDAW = "Coloeus monedula"
TIT = "Parus major"
TIT_TAXON = 203153


@pytest.fixture
def catalogue(tmp_path, monkeypatch):
    path = tmp_path / "species_catalog.db"
    upgrade_catalog(path)
    with sqlite3.connect(path) as db:
        for species_id, scientific, names in (
            (11, SANDPIPER, {"en": "Common Sandpiper", "de": "Flussuferläufer"}),
            (12, SEEN_JACKDAW, {"en": "Western Jackdaw", "de": "Dohle"}),
            (13, TIT, {"en": "Great Tit", "de": "Kohlmeise"}),
            (14, "Streptopelia decaocto", {"en": "collared dove", "de": "Türkentaube"}),
        ):
            db.execute("INSERT INTO species(species_id,rank,status) VALUES (?,'species','accepted')", (species_id,))
            db.execute(
                "INSERT INTO species_concepts(species_id,provider,provider_taxon_id,source_release,scientific_name) "
                "VALUES (?,'ioc',?,'14.2',?)",
                (species_id, scientific, scientific),
            )
            db.executemany(
                "INSERT INTO species_names(species_id,language_tag,name,name_kind,preferred,provider,source_release) "
                "VALUES (?,?,?,'vernacular',1,'ioc','14.2')",
                [(species_id, language, name) for language, name in names.items()],
            )
        db.execute(
            "INSERT INTO species_aliases(alias,alias_kind,species_id,resolution,source) "
            "VALUES (?,'synonym',12,'resolved','catalogue-of-life')",
            (HEARD_JACKDAW,),
        )
    monkeypatch.setenv("SPECIES_CATALOG_PATH", str(path))
    return path


@pytest_asyncio.fixture
async def clean_history():
    async def clear() -> None:
        async with get_db() as db:
            for table in (
                "audio_detections",
                "detections",
                "species_daily_rollup",
                "taxonomy_translations",
                "taxonomy_cache",
            ):
                await db.execute(f"DELETE FROM {table}")
            await db.commit()

    await clear()
    yield
    await clear()


@pytest.fixture(autouse=True)
def owner_access():
    saved = (settings.auth.enabled, settings.public_access.enabled, settings.ebird.enabled, settings.ebird.api_key)
    settings.auth.enabled = False
    settings.public_access.enabled = False
    yield
    settings.auth.enabled, settings.public_access.enabled, settings.ebird.enabled, settings.ebird.api_key = saved


@pytest_asyncio.fixture
async def client():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as value:
        yield value


async def _hear(scientific: str | None, species: str) -> None:
    async with get_db() as db:
        await db.execute(
            "INSERT INTO audio_detections (timestamp, species, confidence, sensor_id, raw_data, scientific_name)"
            " VALUES (?, ?, 0.9, 'patio', '{}', ?)",
            (
                (datetime.now(timezone.utc) - timedelta(minutes=5)).replace(tzinfo=None).isoformat(sep=" "),
                species,
                scientific,
            ),
        )
        await db.commit()


async def _cache(scientific: str, common: str | None, taxa_id: int | None, german: str | None = None) -> None:
    async with get_db() as db:
        await db.execute(
            "INSERT INTO taxonomy_cache (scientific_name, common_name, taxa_id, is_not_found) VALUES (?, ?, ?, 0)",
            (scientific, common, taxa_id),
        )
        if german:
            await db.execute(
                "INSERT INTO taxonomy_translations (taxa_id, language_code, common_name) VALUES (?, 'de', ?)",
                (taxa_id, german),
            )
        await db.commit()


async def _capture(event: str, scientific: str, common: str, taxa_id: int | None) -> None:
    async with get_db() as db:
        await db.execute(
            """INSERT INTO detections (detection_time, detection_index, score, display_name, category_name,
                   frigate_event, camera_name, scientific_name, common_name, taxa_id)
               VALUES (?, 1, 0.9, ?, ?, ?, 'patio', ?, ?, ?)""",
            (datetime.now(timezone.utc).isoformat(sep=" "), common, scientific, event, scientific, common, taxa_id),
        )
        await db.commit()


async def _row(scientific: str):
    async with get_db() as db:
        async with db.execute(
            "SELECT common_name, manual_common_name, taxa_id, is_not_found FROM taxonomy_cache WHERE scientific_name=?",
            (scientific,),
        ) as cursor:
            return await cursor.fetchone()


async def _rename(client, scientific: str, name: str, language: str = "en") -> dict:
    response = await client.put(
        URL, json={"scientific_name": scientific, "common_name": name}, headers={"Accept-Language": language}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _reset(client, scientific: str, language: str = "en") -> dict:
    response = await client.delete(URL, params={"scientific_name": scientific}, headers={"Accept-Language": language})
    assert response.status_code == 200, response.text
    return response.json()


async def _heard_names(client, scientific: str, language: str = "en") -> dict[str, str]:
    """The name of one heard species on every read that lists it."""
    headers = {"Accept-Language": language}
    now = datetime.now(timezone.utc)
    board = (await client.get("/api/audio/species", params={"span": "day"}, headers=headers)).json()["species"]
    summary = (await client.get("/api/audio/summary", headers=headers)).json()["top_species"]
    log = (await client.get("/api/audio/history", headers=headers)).json()["items"]
    bands = (
        await client.get(
            "/api/audio/heard-groups",
            params={"start_date": (now - timedelta(hours=1)).isoformat(), "end_date": now.isoformat()},
            headers=headers,
        )
    ).json()["groups"]
    return {
        "leaderboard": next(row["species"] for row in board if row["scientific_name"] == scientific),
        "summary": next(row["species"] for row in summary if row["scientific_name"] == scientific),
        "log": next(row["species"] for row in log if row["scientific_name"] == scientific),
        "bands": next(row["species"] for row in bands if row["scientific_name"] == scientific),
    }


async def test_a_species_only_ever_heard_can_be_named_and_every_heard_list_follows(client):
    await _hear(SANDPIPER, "Common Sandpiper")
    before = await _heard_names(client, SANDPIPER)
    assert set(before.values()) == {"Common Sandpiper"}

    saved = await _rename(client, SANDPIPER, "River Bobber")

    assert saved["manual_common_name"] == "River Bobber"
    assert saved["original_common_name"] == "Common Sandpiper"
    assert set((await _heard_names(client, SANDPIPER)).values()) == {"River Bobber"}

    cleared = await _reset(client, SANDPIPER)

    assert cleared["manual_common_name"] is None
    assert cleared["original_common_name"] == "Common Sandpiper"
    assert await _heard_names(client, SANDPIPER) == before
    assert await _row(SANDPIPER) is None, "a row that only held the owner's name must not outlive it"


async def test_the_owners_name_stands_in_every_language_and_reset_brings_each_one_back(client):
    await _hear(SANDPIPER, "Common Sandpiper")
    await _hear(TIT, "Great Tit")
    await _cache(TIT, "Great Tit", TIT_TAXON, german="Kohlmeise")

    for scientific, german in ((SANDPIPER, "Flussuferläufer"), (TIT, "Kohlmeise")):
        saved = await _rename(client, scientific, "Mein Vogel", language="de")
        assert saved["original_common_name"] == german
        for language in ("de", "en", "ru"):
            names = await _heard_names(client, scientific, language)
            assert set(names.values()) == {"Mein Vogel"}, (scientific, language)
        assert (await _reset(client, scientific, language="de"))["original_common_name"] == german
        assert set((await _heard_names(client, scientific, "de")).values()) == {german}


async def test_naming_a_call_names_the_same_bird_seen_under_another_scientific_name(client):
    await _hear(HEARD_JACKDAW, "Jackdaw")
    await _cache(SEEN_JACKDAW, "Western Jackdaw", 7056)
    await _capture("seen-jackdaw", SEEN_JACKDAW, "Western Jackdaw", 7056)

    async def seen() -> set[str]:
        events = (await client.get("/api/events")).json()
        species = (await client.get("/api/species")).json()
        stats = (await client.get(f"/api/species/{SEEN_JACKDAW}/stats")).json()
        return {
            next(row["common_name"] for row in events if row["frigate_event"] == "seen-jackdaw"),
            next(row["common_name"] for row in species if row["scientific_name"] == SEEN_JACKDAW),
            stats["common_name"],
        }

    original = await seen()
    await _rename(client, HEARD_JACKDAW, "Jack")
    assert await seen() == {"Jack"}
    assert set((await _heard_names(client, HEARD_JACKDAW)).values()) == {"Jack"}

    # The editor on the seen bird knows about the name, and resetting it there clears it everywhere.
    read = (await client.get(URL, params={"scientific_name": SEEN_JACKDAW})).json()
    assert read["manual_common_name"] == "Jack"
    await _reset(client, SEEN_JACKDAW)
    assert await seen() == original
    assert "Jack" not in (await _heard_names(client, HEARD_JACKDAW)).values()


async def test_live_updates_saved_entries_and_about_use_a_name_given_under_another_spelling(client):
    from app.config_models import BlockedSpeciesEntry
    from app.routers.about import _localized_name
    from app.services.detection_presenter import load_cached_species_names
    from app.services.species_entry_names import names_for_entries

    await _cache(SEEN_JACKDAW, "Western Jackdaw", 7056, german="Dohle")
    entry = BlockedSpeciesEntry(scientific_name=SEEN_JACKDAW, common_name="Western Jackdaw", taxa_id=7056)

    async def names(language: str) -> set[str | None]:
        async with get_db() as db:
            live = (await load_cached_species_names(db, [SEEN_JACKDAW], [language]))[SEEN_JACKDAW.casefold()][language]
            about = await _localized_name(7056, SEEN_JACKDAW, language, db)
        return {live, about, *(await names_for_entries([entry], language))}

    assert (await names("en"), await names("de")) == ({"Western Jackdaw"}, {"Dohle"})
    # Stored before the camera's row existed, so only the catalogue ties the two spellings together.
    from app.services.species_catalog_overrides import write_catalogue_override

    assert write_catalogue_override(12, "Jack")
    assert (await names("en"), await names("de")) == ({"Jack"}, {"Jack"})


async def test_a_bird_named_under_two_spellings_is_still_one_bird_to_reference_sources(client):
    from app.services.owner_species_names import species_behind_owner_name

    await _cache(SEEN_JACKDAW, "Western Jackdaw", 7056)
    await _rename(client, HEARD_JACKDAW, "Jack")
    await _rename(client, SEEN_JACKDAW, "Jack")
    async with get_db() as db:
        assert await species_behind_owner_name(db, "jack") == SEEN_JACKDAW
    await _rename(client, SANDPIPER, "Jack")
    async with get_db() as db:
        assert await species_behind_owner_name(db, "jack") is None


async def test_a_second_name_given_on_another_screen_replaces_the_first(client):
    await _hear(HEARD_JACKDAW, "Jackdaw")
    await _cache(SEEN_JACKDAW, "Western Jackdaw", 7056)
    await _capture("seen-jackdaw", SEEN_JACKDAW, "Western Jackdaw", 7056)
    await _rename(client, HEARD_JACKDAW, "First")
    await _rename(client, SEEN_JACKDAW, "Second")

    assert set((await _heard_names(client, HEARD_JACKDAW)).values()) == {"Second"}
    assert (await client.get("/api/events")).json()[0]["common_name"] == "Second"


NOTABLE = {
    "speciesCode": "comsan",
    "comName": "Common Sandpiper",
    "sciName": SANDPIPER,
    "obsDt": "2026-12-19 08:30",
    "locName": "Nearby Reserve",
    "howMany": 1,
    "lat": 51.5,
    "lng": -0.14,
    "obsValid": True,
    "obsReviewed": False,
}


@pytest.mark.parametrize("path", ["/api/ebird/notable", f"/api/ebird/nearby?scientific_name={SANDPIPER}"])
async def test_ebird_reports_carry_the_owners_name(client, monkeypatch, path):
    settings.ebird.enabled = True
    settings.ebird.api_key = "test-key"
    monkeypatch.setattr(settings.location, "latitude", 51.5)
    monkeypatch.setattr(settings.location, "longitude", -0.14)
    from app.routers import ebird

    monkeypatch.setattr(ebird.ebird_service, "get_recent_observations", AsyncMock(return_value=[NOTABLE]))
    monkeypatch.setattr(ebird.ebird_service, "resolve_species_code", AsyncMock(return_value="comsan"))
    monkeypatch.setattr(ebird.ebird_service, "species_level_code", AsyncMock(return_value="comsan"))
    monkeypatch.setattr(ebird.taxonomy_service, "get_names", AsyncMock(return_value={}))

    async def name() -> str:
        return (await client.get(path)).json()["results"][0]["common_name"]

    assert await name() == "Common Sandpiper"
    await _rename(client, SANDPIPER, "River Bobber")
    assert await name() == "River Bobber"
    await _reset(client, SANDPIPER)
    assert await name() == "Common Sandpiper"


async def test_a_call_is_found_by_the_name_the_owner_gave_it(client):
    await _hear(SANDPIPER, "Common Sandpiper")
    await _rename(client, SANDPIPER, "River Bobber")
    for field in ("search", "species"):
        answer = (await client.get("/api/audio/history", params={field: "bobber"})).json()
        assert [row["species"] for row in answer["items"]] == ["River Bobber"], field


async def test_a_named_bird_still_gains_its_taxonomy_when_the_camera_sees_it(client):
    """The row that keeps the owner's name must not stand in for a provider answer."""
    await _rename(client, SANDPIPER, "River Bobber")
    found = {"scientific_name": SANDPIPER, "common_name": "Common Sandpiper", "taxa_id": 3841, "thumbnail_url": "x"}

    asked: list[str] = []

    async def lookup(name: str):
        asked.append(name)
        return dict(found)

    with patch.object(taxonomy_service, "_lookup_inaturalist", side_effect=lookup):
        by_owner_name = await taxonomy_service.get_names("River Bobber")
    assert asked == [SANDPIPER], "the provider is asked about the bird, not the owner's name for it"
    assert by_owner_name["taxa_id"] == 3841
    assert by_owner_name["common_name"] == "River Bobber"
    assert await _row(SANDPIPER) == ("Common Sandpiper", "River Bobber", 3841, 0)

    await _reset(client, SANDPIPER)
    assert await _row(SANDPIPER) == ("Common Sandpiper", None, 3841, 0)


@pytest.mark.parametrize("answer", [None, TaxonomyLookupUnavailable("down")])
async def test_a_failed_lookup_never_loses_the_owners_name(client, answer):
    await _rename(client, SANDPIPER, "River Bobber")
    lookup = AsyncMock(side_effect=answer) if isinstance(answer, Exception) else AsyncMock(return_value=None)
    with patch.object(taxonomy_service, "_lookup_inaturalist", lookup):
        first = await taxonomy_service.get_names(SANDPIPER, force_refresh=True)
        await taxonomy_service.get_names(SANDPIPER)
        calls = lookup.await_count
        await taxonomy_service.get_names(SANDPIPER)
    assert first["common_name"] == "River Bobber"
    assert first["scientific_name"] == SANDPIPER
    if answer is None:
        assert lookup.await_count == calls, "an answered miss is not asked again on every visit"
    assert (await client.get(URL, params={"scientific_name": SANDPIPER})).json()["manual_common_name"] == "River Bobber"


async def test_a_name_the_provider_could_not_place_can_still_be_named(client):
    async with get_db() as db:
        await db.execute("INSERT INTO taxonomy_cache (scientific_name, is_not_found) VALUES (?, 1)", (SANDPIPER,))
        await db.commit()
    assert (await _rename(client, SANDPIPER, "River Bobber"))["effective_common_name"] == "River Bobber"


async def test_reset_restores_a_capture_whose_species_no_provider_has_named(client):
    """Nothing but the capture itself holds its original name, so naming must not write over it."""
    await _capture("unplaced", SANDPIPER, "Common Sandpiper", None)
    await _rename(client, SANDPIPER, "River Bobber")
    await _capture("while-renamed", SANDPIPER, "River Bobber", None)
    assert {row["common_name"] for row in (await client.get("/api/events")).json()} == {"River Bobber"}
    await _reset(client, SANDPIPER)
    rows = (await client.get("/api/events")).json()
    assert "River Bobber" not in {value for row in rows for value in (row["common_name"], row["display_name"])}
    assert next(row for row in rows if row["frigate_event"] == "unplaced")["common_name"] == "Common Sandpiper"


async def test_species_details_are_looked_up_by_the_bird_not_the_owners_name(client, monkeypatch):
    from app.routers import species as species_router

    monkeypatch.setattr(species_router, "_resolve_summary_sources", lambda: ["ebird"])
    asked: list[str] = []

    async def ebird_info(name: str, lang: str):
        asked.append(name)
        return species_router.SpeciesInfo(title=name, extract="A wader.", thumbnail_url="x", source="eBird")

    monkeypatch.setattr(species_router, "_fetch_ebird_info", ebird_info)
    await _hear(SANDPIPER, "Common Sandpiper")
    await _rename(client, SANDPIPER, "River Bobber")
    response = await client.get("/api/species/River Bobber/info")
    assert response.status_code == 200, response.text
    assert asked == [SANDPIPER]


async def test_an_unnamed_species_reads_as_unnamed_not_as_missing(client):
    response = await client.get(URL, params={"scientific_name": SANDPIPER}, headers={"Accept-Language": "de"})
    assert response.status_code == 200
    assert response.json() == {
        "scientific_name": SANDPIPER,
        "provider_common_name": None,
        "manual_common_name": None,
        "effective_common_name": None,
        "original_common_name": "Flussuferläufer",
    }


async def test_only_the_owner_can_read_set_or_reset_a_name(client, monkeypatch):
    settings.auth.enabled = True
    settings.public_access.enabled = True
    body = {"scientific_name": SANDPIPER, "common_name": "Hijacked"}
    assert (await client.get(URL, params={"scientific_name": SANDPIPER})).status_code in (401, 403)
    assert (await client.put(URL, json=body)).status_code in (401, 403)
    assert (await client.delete(URL, params={"scientific_name": SANDPIPER})).status_code in (401, 403)
    assert await _row(SANDPIPER) is None


@pytest.mark.parametrize("body", [{"common_name": "x"}, {"scientific_name": "  ", "common_name": "x"}])
async def test_a_name_without_a_scientific_name_is_refused(client, body):
    assert (await client.put(URL, json=body)).status_code == 422


async def test_the_original_of_a_bird_never_heard_is_the_name_its_captures_carry(client):
    # The catalogue spells it in its own way, which no screen showing this bird does.
    await _cache("Streptopelia decaocto", "Eurasian Collared-Dove", None)

    names = (await client.get(URL, params={"scientific_name": "Streptopelia decaocto"})).json()

    assert names["original_common_name"] == "Eurasian Collared-Dove"


async def test_override_lookup_never_blocks_a_held_pool_connection(monkeypatch):
    """Busy read paths must never run off-loop catalogue I/O while holding a pooled speciesid.db connection."""
    from app.database import pooled_connection_held
    from app.services import owner_species_names, species_catalog_overrides

    held_during_catalogue_read: list[bool] = []
    real_read = species_catalog_overrides.owner_names_by_species

    def watched(*args, **kwargs):
        held_during_catalogue_read.append(pooled_connection_held())
        return real_read(*args, **kwargs)

    monkeypatch.setattr(species_catalog_overrides, "owner_names_by_species", watched)
    monkeypatch.setattr(owner_species_names, "owner_names_by_species", watched, raising=False)

    # Even before warmup, calling inside get_db() must never touch disk while a pool connection is held.
    async with get_db() as db:
        await owner_species_names.load_manual_common_name_overrides(db, scientific_names=[SANDPIPER, TIT])
    assert not any(held_during_catalogue_read)


async def test_name_without_owner_uses_an_index_on_audio_detections():
    async with get_db() as db:
        async with db.execute(
            "EXPLAIN QUERY PLAN SELECT species FROM audio_detections "
            "WHERE LOWER(scientific_name) = LOWER(?) ORDER BY timestamp DESC LIMIT 1",
            (SANDPIPER,),
        ) as cursor:
            plan = " ".join(str(row[3]) for row in await cursor.fetchall())
    assert "SEARCH audio_detections" in plan, plan
    assert "idx_audio_detections_lower_scientific" in plan, plan


async def test_renaming_a_synonym_updates_already_cached_canonical_spelling_and_captures(client):
    """If the camera already cached Coloeus monedula, renaming Corvus monedula must reach it everywhere."""
    jackdaw_taxon = 7056
    await _cache(SEEN_JACKDAW, "Western Jackdaw", jackdaw_taxon, german="Dohle")
    await _capture("jackdaw-seen-1", SEEN_JACKDAW, "Western Jackdaw", jackdaw_taxon)

    await _rename(client, HEARD_JACKDAW, "Jack")

    canonical = await taxonomy_service.get_names(SEEN_JACKDAW)
    assert canonical["common_name"] == "Jack"
    assert await taxonomy_service.get_localized_common_name(jackdaw_taxon, "de") == "Jack"
    assert await taxonomy_service.get_canonical_english_name(jackdaw_taxon) == "Jack"

    filtered = (await client.get("/api/events", params={"species": "Jack"})).json()
    assert [row["frigate_event"] for row in filtered] == ["jackdaw-seen-1"]

    search = (await client.get("/api/species/search", params={"q": "Coloeus"})).json()
    assert any(row.get("common_name") == "Jack" for row in search)


async def test_owner_rename_survives_first_inaturalist_lookup_under_canonical_synonym_or_case(client):
    """Renaming Corvus monedula before caching must not vanish on the second lookup after iNat returns Coloeus monedula."""
    await _rename(client, HEARD_JACKDAW, "Jack")
    inat_answer = {
        "scientific_name": SEEN_JACKDAW,
        "common_name": "Western Jackdaw",
        "taxa_id": 7056,
        "thumbnail_url": None,
    }
    lookup = AsyncMock(return_value=inat_answer)
    with patch.object(taxonomy_service, "_lookup_inaturalist", lookup):
        first = await taxonomy_service.get_names(HEARD_JACKDAW)
        second = await taxonomy_service.get_names(HEARD_JACKDAW)
        canonical = await taxonomy_service.get_names(SEEN_JACKDAW)
    assert first["common_name"] == "Jack"
    assert second["common_name"] == "Jack"
    assert canonical["common_name"] == "Jack"
    assert lookup.await_count == 1, "resolved synonym should not trigger repeated iNaturalist lookups"

    # Case-only variant rename must also stay merged without leaving a stale placeholder row.
    await _rename(client, SANDPIPER.lower(), "River Bobber")
    sandpiper_answer = {
        "scientific_name": SANDPIPER,
        "common_name": "Common Sandpiper",
        "taxa_id": 3841,
        "thumbnail_url": None,
    }
    lookup2 = AsyncMock(return_value=sandpiper_answer)
    with patch.object(taxonomy_service, "_lookup_inaturalist", lookup2):
        s1 = await taxonomy_service.get_names(SANDPIPER.lower())
        s2 = await taxonomy_service.get_names(SANDPIPER)
    assert s1["common_name"] == "River Bobber"
    assert s2["common_name"] == "River Bobber"
    assert lookup2.await_count == 1


async def test_explorer_species_filters_update_immediately_after_rename_and_reset(client):
    from app.routers.events import invalidate_event_filters_cache

    invalidate_event_filters_cache()
    await _cache(TIT, "Great Tit", TIT_TAXON)
    await _capture("tit-filter-1", TIT, "Great Tit", TIT_TAXON)

    initial = (await client.get("/api/events/filters")).json()["species"]
    assert any(row["common_name"] == "Great Tit" for row in initial), initial

    await _rename(client, TIT, "Big Tit")
    after_rename = (await client.get("/api/events/filters")).json()["species"]
    assert any(row["common_name"] == "Big Tit" for row in after_rename), after_rename
    assert not any(row["common_name"] == "Great Tit" for row in after_rename), after_rename

    await _reset(client, TIT)
    after_reset = (await client.get("/api/events/filters")).json()["species"]
    assert any(row["common_name"] == "Great Tit" for row in after_reset), after_reset


async def test_species_range_resolves_owners_name_before_querying_gbif(client, monkeypatch):
    from app.routers import species as species_router

    asked: list[str] = []

    async def fake_gbif(query_name: str):
        asked.append(query_name)
        return 2481776

    monkeypatch.setattr(species_router, "_get_gbif_taxon_key", fake_gbif)
    await _rename(client, SANDPIPER, "River Bobber")

    response = await client.get("/api/species/River Bobber/range")
    assert response.status_code == 200, response.text
    assert asked == [SANDPIPER]


async def test_ebird_export_never_writes_owner_custom_name_when_renamed_before_provider_cache(client):
    """Renaming a bird before provider caching must not leak the custom name into eBird CSV Column 1."""
    import csv
    import io

    await _rename(client, SANDPIPER, "River Bobber")
    # Capture recorded while iNaturalist was unavailable stores the custom name and taxa_id = NULL.
    await _capture("sandpiper-offline", SANDPIPER, "River Bobber", None)

    with patch.object(
        taxonomy_service, "_lookup_inaturalist", AsyncMock(side_effect=TaxonomyLookupUnavailable("down"))
    ):
        response = await client.get("/api/ebird/export")
    assert response.status_code == 200, response.text
    rows = list(csv.reader(io.StringIO(response.text)))
    assert rows, "export should include the bird capture"
    common_names = [row[0] for row in rows]
    assert "River Bobber" not in common_names
    assert common_names[0] in ("Common Sandpiper", SANDPIPER)


async def test_ebird_nearby_resolves_scientific_name_before_shared_custom_species_name(client, monkeypatch):
    """When two species share a custom name, /api/ebird/nearby must use scientific_name first."""
    from app.routers import ebird as ebird_router

    settings.ebird.enabled = True
    settings.ebird.api_key = "test-key"
    monkeypatch.setattr(settings.location, "latitude", 51.5)
    monkeypatch.setattr(settings.location, "longitude", -0.1)

    await _rename(client, SANDPIPER, "House Sparrow")
    await _rename(client, TIT, "House Sparrow")

    asked: list[str] = []

    async def fake_resolve(name: str, **_kwargs):
        asked.append(name)
        return "comsan" if name == SANDPIPER else "houspa"

    async def fake_species_level(code: str):
        return code

    async def fake_recent(**_kwargs):
        return []

    monkeypatch.setattr(ebird_router.ebird_service, "resolve_species_code", fake_resolve)
    monkeypatch.setattr(ebird_router.ebird_service, "species_level_code", fake_species_level)
    monkeypatch.setattr(ebird_router.ebird_service, "get_recent_observations", fake_recent)

    response = await client.get(
        "/api/ebird/nearby",
        params={"species_name": "House Sparrow", "scientific_name": SANDPIPER},
    )
    assert response.status_code == 200, response.text
    assert asked == [SANDPIPER]


async def test_renaming_synonym_propagates_when_speciesnet_holds_duplicate_concept(client, catalogue):
    """Real shipped catalogues carry a google-speciesnet concept for Corvus monedula beside IOC Coloeus monedula."""
    with sqlite3.connect(catalogue) as db:
        db.execute("INSERT INTO species(species_id, rank, status) VALUES (21899, 'species', 'accepted')")
        db.execute(
            "INSERT INTO species_concepts(species_id, provider, provider_taxon_id, source_release, scientific_name) "
            "VALUES (21899, 'google-speciesnet', 'sn-jackdaw', '2026', ?)",
            (HEARD_JACKDAW,),
        )

    await _cache(SEEN_JACKDAW, "Eurasian Jackdaw", 144505, german="Dohle")
    await _capture("jackdaw-seen-sn", SEEN_JACKDAW, "Eurasian Jackdaw", 144505)
    await _hear(HEARD_JACKDAW, "Eurasian Jackdaw")

    await _rename(client, HEARD_JACKDAW, "Chimney Rogue")

    events = (await client.get("/api/events", params={"species": "Chimney Rogue"})).json()
    assert [row["frigate_event"] for row in events] == ["jackdaw-seen-sn"]
    assert events[0]["common_name"] == "Chimney Rogue"

    filters = (await client.get("/api/events/filters")).json()
    assert any(item.get("common_name") == "Chimney Rogue" for item in filters["species"])

    read = (await client.get(URL, params={"scientific_name": SEEN_JACKDAW})).json()
    assert read["manual_common_name"] == "Chimney Rogue"

    # Clearing via the accepted scientific name resets both synonyms cleanly.
    await _reset(client, SEEN_JACKDAW)
    after = (await client.get("/api/events", params={"species": "Eurasian Jackdaw"})).json()
    assert [row["frigate_event"] for row in after] == ["jackdaw-seen-sn"]
    assert after[0]["common_name"] == "Eurasian Jackdaw"
