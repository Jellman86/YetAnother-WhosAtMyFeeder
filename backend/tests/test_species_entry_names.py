"""Saved species entries are shown in the reader's language, and never rewritten to show it (#1165).

A blocked species keeps the common name it was added under, because blocking matches on it and
Settings saves the whole list back. The name shown beside it is worked out when it is read: by the
taxon id, else by a scientific name that resolves to a real taxon. An entry with neither shows the
name it was saved with.
"""

import sqlite3
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import pytest_asyncio

from app.config import settings
from app.database import get_db
from app.main import app
from app.services.localized_names import LocalizedNameStore
from app.services.species_catalog_migrations import upgrade_catalog
from app.services.species_catalog_resolver import SpeciesCatalogResolver
from app.services.species_names import SpeciesNameLookup
from app.utils import audio_localization

pytestmark = pytest.mark.usefixtures("history_pool")

NAMES = "/api/settings/species-names"
CRAG_MARTIN_ID = 5301


@pytest.fixture(autouse=True)
def owner_without_sign_in(monkeypatch):
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)


@pytest.fixture(autouse=True)
def no_provider():
    with patch(
        "app.services.taxonomy.taxonomy_service.TaxonomyService._lookup_localized_inaturalist",
        new=AsyncMock(return_value=None),
    ):
        yield


@pytest.fixture(autouse=True)
def local_catalogue(tmp_path, monkeypatch):
    """A species catalogue that knows the crag martin by its scientific name only."""
    path = tmp_path / "catalog.db"
    upgrade_catalog(path)
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO species(species_id,rank,status) VALUES (?,'species','accepted')", (CRAG_MARTIN_ID,))
        db.execute(
            "INSERT INTO species_concepts(species_id,provider,provider_taxon_id,source_release,scientific_name) "
            "VALUES (?,'ioc','Ptyonoprogne rupestris','14.2','Ptyonoprogne rupestris')",
            (CRAG_MARTIN_ID,),
        )
        db.executemany(
            "INSERT INTO species_names(species_id,language_tag,name,name_kind,preferred,provider,source_release) "
            "VALUES (?,?,?,'vernacular',1,'ioc','14.2')",
            [
                (CRAG_MARTIN_ID, "en", "Eurasian Crag Martin"),
                (CRAG_MARTIN_ID, "it", "Rondine montana"),
                (CRAG_MARTIN_ID, "ru", "Скалистая ласточка"),
            ],
        )
    monkeypatch.setattr(audio_localization, "species_catalog_resolver", SpeciesCatalogResolver(path))
    monkeypatch.setattr(audio_localization, "species_name_lookup", SpeciesNameLookup(path))
    monkeypatch.setattr(audio_localization, "localized_names", LocalizedNameStore(tmp_path / "species_names.db"))


@pytest_asyncio.fixture(autouse=True)
async def cached_taxonomy():
    async with get_db() as db:
        await db.execute("DELETE FROM taxonomy_translations")
        await db.execute("DELETE FROM taxonomy_cache")
        await db.executemany(
            "INSERT INTO taxonomy_cache (scientific_name, common_name, taxa_id) VALUES (?, ?, ?)",
            [("Baeolophus bicolor", "Tufted Titmouse", 13632), ("Passer italiae", "Italian Sparrow", 201233)],
        )
        await db.executemany(
            "INSERT INTO taxonomy_translations (taxa_id, language_code, common_name) VALUES (?, ?, ?)",
            [
                (13632, "ru", "Американская гренадерка"),
                (13632, "it", "Cincia bicolore"),
                (201233, "it", "Passera d'Italia"),
            ],
        )
        await db.commit()
    yield
    async with get_db() as db:
        await db.execute("DELETE FROM taxonomy_translations")
        await db.execute("DELETE FROM taxonomy_cache")
        await db.commit()


async def names_for(entries: list[dict], language: str) -> list[str | None]:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(NAMES, json={"entries": entries}, headers={"Accept-Language": language})
    assert response.status_code == 200, response.text
    return response.json()["names"]


TITMOUSE_ADDED_IN_RUSSIAN = {
    "common_name": "Американская гренадерка",
    "scientific_name": "Baeolophus bicolor",
    "taxa_id": 13632,
}
SPARROW_BY_SCIENTIFIC_NAME = {"common_name": "Итальянский воробей", "scientific_name": "Passer italiae"}
CRAG_MARTIN = {"common_name": "Eurasian Crag Martin", "scientific_name": "Ptyonoprogne rupestris"}
UNRESOLVED = {"common_name": "Tristrams starling", "scientific_name": "Tristrams starling"}


@pytest.mark.asyncio
async def test_an_entry_with_a_taxon_id_is_named_in_the_readers_language():
    assert await names_for([TITMOUSE_ADDED_IN_RUSSIAN], "it") == ["Cincia bicolore"]
    assert await names_for([TITMOUSE_ADDED_IN_RUSSIAN], "en") == ["Tufted Titmouse"]


@pytest.mark.asyncio
async def test_a_scientific_name_the_cache_holds_is_used_when_there_is_no_taxon_id():
    assert await names_for([SPARROW_BY_SCIENTIFIC_NAME], "it") == ["Passera d'Italia"]


@pytest.mark.asyncio
async def test_a_scientific_name_only_the_species_catalogue_knows_is_named_from_it():
    assert await names_for([CRAG_MARTIN], "it") == ["Rondine montana"]
    assert await names_for([CRAG_MARTIN], "ru") == ["Скалистая ласточка"]


@pytest.mark.asyncio
async def test_an_entry_with_no_identity_keeps_the_name_it_was_saved_with():
    assert await names_for([UNRESOLVED, {"common_name": "Some local bird"}], "it") == [None, None]


@pytest.mark.asyncio
async def test_names_come_back_in_the_order_they_were_asked():
    entries = [UNRESOLVED, CRAG_MARTIN, TITMOUSE_ADDED_IN_RUSSIAN]

    assert await names_for(entries, "it") == [None, "Rondine montana", "Cincia bicolore"]


@pytest.mark.asyncio
async def test_reading_names_leaves_the_saved_list_alone(monkeypatch):
    from app.config_models import BlockedSpeciesEntry

    saved = [BlockedSpeciesEntry.model_validate(TITMOUSE_ADDED_IN_RUSSIAN)]
    monkeypatch.setattr(settings.classification, "blocked_species", saved)

    await names_for([TITMOUSE_ADDED_IN_RUSSIAN], "en")

    assert [entry.common_name for entry in settings.classification.blocked_species] == ["Американская гренадерка"]


@pytest.mark.asyncio
async def test_a_guest_or_a_stranger_cannot_read_saved_names(monkeypatch):
    from app.auth import create_access_token

    monkeypatch.setattr(settings.auth, "enabled", True)
    monkeypatch.setattr(settings.auth, "session_secret", "species-entry-names-secret-with-enough-characters")
    monkeypatch.setattr(settings, "api_key", None)
    monkeypatch.setattr(settings.public_access, "enabled", True)
    body = {"entries": [TITMOUSE_ADDED_IN_RUSSIAN]}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        anonymous = await client.post(NAMES, json=body)
        guest = await client.post(
            NAMES, json=body, headers={"Authorization": "Bearer " + create_access_token("names-guest", "guest")}
        )

    assert anonymous.status_code in (401, 403)
    assert guest.status_code == 403
    assert "Titmouse" not in anonymous.text + guest.text


@pytest.mark.asyncio
async def test_a_list_longer_than_settings_can_hold_is_refused():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(NAMES, json={"entries": [{"common_name": f"Bird {n}"} for n in range(501)]})

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_a_long_list_asks_the_provider_for_a_few_names_each_read():
    from app.services import species_entry_names

    uncached = [{"common_name": f"Bird {n}", "taxa_id": 900000 + n} for n in range(30)]
    asked: list[int] = []

    async def provider(self, taxa_id: int, lang: str) -> str:
        asked.append(taxa_id)
        return f"Uccello {taxa_id}"

    with patch("app.services.taxonomy.taxonomy_service.TaxonomyService._lookup_localized_inaturalist", new=provider):
        first = await names_for([TITMOUSE_ADDED_IN_RUSSIAN, *uncached], "it")
        assert len(asked) == species_entry_names.TAXON_NAME_PROVIDER_LOOKUPS_PER_READ
        assert first[0] == "Cincia bicolore"
        assert sum(name is not None for name in first[1:]) == len(asked)

        await names_for([TITMOUSE_ADDED_IN_RUSSIAN, *uncached], "it")

    # The second read asks for the next few, never again for a name it has cached.
    assert len(asked) == 2 * species_entry_names.TAXON_NAME_PROVIDER_LOOKUPS_PER_READ
    assert len(set(asked)) == len(asked)
