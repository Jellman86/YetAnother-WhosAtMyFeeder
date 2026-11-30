"""The species search says when it could not identify a name, and what to save when it could.

A failed lookup used to come back with the searched text as its scientific name (#1166), so the
blocked species picker saved an entry that looked canonical but named nothing. A name the search
cannot resolve now comes back without a scientific name. A name it can resolve also carries the
name the taxonomy cache holds for it, so a block saved from any language stores one name (#1165).
"""

import uuid
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.config import settings
from app.database import get_db
from app.main import app

pytestmark = pytest.mark.usefixtures("history_pool")


class _Classifier:
    def __init__(self, labels: list[str]) -> None:
        self.labels = labels


@pytest.fixture(autouse=True)
def owner_without_sign_in(monkeypatch):
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)


@pytest.fixture(autouse=True)
def no_feeder_history():
    with patch(
        "app.repositories.species_repository.SpeciesRepository.most_detected_labels",
        new=AsyncMock(return_value=[]),
    ):
        yield


async def _search(query: str, labels: list[str], *, language: str = "en") -> list[dict]:
    with patch("app.routers.species.get_classifier", return_value=_Classifier(labels)):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get(
                "/api/species/search",
                params={"q": query, "limit": 20, "hydrate_missing": "true"},
                headers={"Accept-Language": language},
            )
    assert response.status_code == 200, response.text
    return response.json()


def _letters() -> str:
    """A unique suffix that keeps a name shaped like a scientific name."""
    return "".join(chr(ord("a") + int(digit, 16)) for digit in uuid.uuid4().hex[:6])


async def _execute(sql: str, *params) -> None:
    async with get_db() as db:
        await db.execute(sql, params)
        await db.commit()


@pytest.mark.asyncio
async def test_a_name_inaturalist_did_not_know_comes_back_without_a_scientific_name():
    label = f"Tristrams starling {uuid.uuid4().hex[:6]}"
    await _execute(
        "INSERT INTO taxonomy_cache (scientific_name, common_name, taxa_id, is_not_found, last_updated)"
        " VALUES (?, NULL, NULL, 1, CURRENT_TIMESTAMP)",
        label,
    )
    try:
        with patch(
            "app.services.taxonomy.taxonomy_service.TaxonomyService._lookup_inaturalist",
            new=AsyncMock(return_value=None),
        ) as provider:
            results = await _search(label, [label])
    finally:
        await _execute("DELETE FROM taxonomy_cache WHERE scientific_name = ?", label)

    assert [(item["id"], item["scientific_name"], item["common_name"], item["taxa_id"]) for item in results] == [
        (label, None, None, None)
    ]
    provider.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_lookup_that_misses_during_the_search_adds_no_scientific_name():
    label = f"Tristrams starling {uuid.uuid4().hex[:6]}"
    miss = {"scientific_name": label, "common_name": None, "taxa_id": None, "is_not_found": True}
    with patch("app.routers.species.taxonomy_service.get_names", new=AsyncMock(return_value=miss)):
        results = await _search(label, [label])

    assert [(item["scientific_name"], item["common_name"], item["taxa_id"]) for item in results] == [
        (None, None, None)
    ]


@pytest.mark.asyncio
async def test_a_resolved_species_carries_the_name_to_save_beside_the_readers_name():
    taxa_id = 990_000 + uuid.uuid4().int % 9_000
    scientific = f"Onychognathus tristramii{_letters()}"
    await _execute(
        "INSERT INTO taxonomy_cache (scientific_name, common_name, taxa_id) VALUES (?, ?, ?)",
        scientific,
        "Tristram's Starling",
        taxa_id,
    )
    await _execute(
        "INSERT INTO taxonomy_translations (taxa_id, language_code, common_name) VALUES (?, 'it', ?)",
        taxa_id,
        "Storno di Tristram",
    )
    try:
        italian = await _search(scientific, [scientific], language="it")
        english = await _search(scientific, [scientific], language="en")
    finally:
        await _execute("DELETE FROM taxonomy_translations WHERE taxa_id = ?", taxa_id)
        await _execute("DELETE FROM taxonomy_cache WHERE taxa_id = ?", taxa_id)

    assert [(item["common_name"], item["canonical_common_name"], item["taxa_id"]) for item in italian] == [
        ("Storno di Tristram", "Tristram's Starling", taxa_id)
    ]
    assert [(item["common_name"], item["canonical_common_name"]) for item in english] == [
        ("Tristram's Starling", "Tristram's Starling")
    ]


@pytest.mark.asyncio
async def test_a_name_with_no_taxon_saves_the_name_it_was_found_under():
    scientific = f"Probus alias{_letters()}"
    label = f"{scientific} (Alias Prob)"
    with patch("app.routers.species.taxonomy_service.get_names", new=AsyncMock(return_value=None)):
        results = await _search(scientific, [label], language="de")

    assert [(item["scientific_name"], item["common_name"], item["canonical_common_name"]) for item in results] == [
        (scientific, "Alias Prob", "Alias Prob")
    ]
