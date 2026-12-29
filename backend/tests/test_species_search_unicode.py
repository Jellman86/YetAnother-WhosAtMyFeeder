"""Unicode case-insensitive species search across cache, translations, and detections (#1288)."""

import os
import sqlite3
import uuid
from contextlib import closing
from unittest.mock import patch

import aiosqlite
import httpx
import pytest
import pytest_asyncio

from app.config import settings
from app.database import get_db
from app.main import app
from app.repositories.species_repository import SpeciesRepository


class _MockClassifier:
    def __init__(self, labels: list[str]) -> None:
        self.labels = labels


@pytest_asyncio.fixture
async def repository(tmp_path):
    path = tmp_path / "species_unicode.db"
    with closing(sqlite3.connect(os.environ["DB_PATH"])) as source, closing(sqlite3.connect(path)) as target:
        source.backup(target)
        target.execute("DELETE FROM detections")
        target.execute("DELETE FROM taxonomy_translations")
        target.execute("DELETE FROM taxonomy_cache")
        target.commit()
    async with aiosqlite.connect(path) as db:
        await db.executemany(
            "INSERT INTO taxonomy_cache (scientific_name, common_name, manual_common_name, taxa_id) VALUES (?, ?, ?, ?)",
            [
                ("Sitta neumayer", "Western Rock Nuthatch", None, 14820),
                ("Otis tarda", "Great Bustard", None, 2001),
                ("Merops apiaster", "European Bee-eater", None, 2002),
                ("Sturnus vulgaris", "Common Starling", None, 2003),
                ("Ciconia ciconia", "White Stork", None, 2004),
                ("Parus major", "Great Tit", "Большая синица", 145252),
            ],
        )
        await db.executemany(
            "INSERT INTO taxonomy_translations (taxa_id, language_code, common_name) VALUES (?, ?, ?)",
            [
                (14820, "ru", "Малый скальный поползень"),
                (2001, "de", "Großtrappe"),
                (2001, "de_alt", "Östliche Großtrappe"),
                (2002, "pl", "Żółna"),
                (2003, "fr", "Étourneau sansonnet"),
                (2004, "es", "Cigüeña blanca"),
            ],
        )
        await db.executemany(
            """
            INSERT INTO detections (
                detection_time, detection_index, score, display_name, category_name,
                frigate_event, camera_name, is_hidden, manual_tagged,
                scientific_name, common_name, taxa_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?)
            """,
            [
                (
                    "2026-04-08 10:00:00",
                    1,
                    0.91,
                    "Малый скальный поползень",
                    "Western Rock Nuthatch",
                    "evt-ru-1",
                    "feeder",
                    "Sitta neumayer",
                    "Western Rock Nuthatch",
                    14820,
                ),
                (
                    "2026-04-08 10:01:00",
                    2,
                    0.88,
                    "Ährengrasmücke",
                    "Ährengrasmücke",
                    "evt-de-1",
                    "feeder",
                    None,
                    None,
                    None,
                ),
                (
                    "2026-04-08 10:02:00",
                    3,
                    0.85,
                    "Żółna",
                    "European Bee-eater",
                    "evt-pl-1",
                    "feeder",
                    "Merops apiaster",
                    "European Bee-eater",
                    2002,
                ),
                (
                    "2026-04-08 10:03:00",
                    4,
                    0.84,
                    "Étourneau sansonnet",
                    "Common Starling",
                    "evt-fr-1",
                    "feeder",
                    "Sturnus vulgaris",
                    "Common Starling",
                    2003,
                ),
                (
                    "2026-04-08 10:04:00",
                    5,
                    0.83,
                    "Cigüeña blanca",
                    "White Stork",
                    "evt-es-1",
                    "feeder",
                    "Ciconia ciconia",
                    "White Stork",
                    2004,
                ),
            ],
        )
        await db.commit()
        yield SpeciesRepository(db)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query",
    [
        "Малый скальный поползень",
        "малый скальный поползень",
        "МАЛЫЙ СКАЛЬНЫЙ ПОПОЛЗЕНЬ",
        "Малый",
        "малый",
    ],
)
async def test_search_labels_matches_cyrillic_in_taxonomy_translations_regardless_of_case(repository, query):
    # Remove detection rows so the match must come from taxonomy_translations alone.
    await repository.db.execute("DELETE FROM detections")
    await repository.db.commit()

    labels = await repository.search_labels(query, "ru")

    assert "Sitta neumayer" in labels


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query",
    [
        "Малый скальный поползень",
        "малый скальный поползень",
        "МАЛЫЙ",
    ],
)
async def test_search_labels_matches_cyrillic_in_detections_regardless_of_case(repository, query):
    # Remove translations so the match must come from detections alone.
    await repository.db.execute("DELETE FROM taxonomy_translations")
    await repository.db.commit()

    labels = await repository.search_labels(query, "ru")

    assert "Sitta neumayer" in labels or "Малый скальный поползень" in labels


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query",
    [
        "Большая синица",
        "большая синица",
        "БОЛЬШАЯ",
    ],
)
async def test_search_labels_matches_cyrillic_in_taxonomy_cache_manual_name(repository, query):
    await repository.db.execute("DELETE FROM detections")
    await repository.db.execute("DELETE FROM taxonomy_translations")
    await repository.db.commit()

    labels = await repository.search_labels(query, "en")

    assert "Parus major" in labels


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("query", "language", "expected"),
    [
        ("ährengrasmücke", "de", "Ährengrasmücke"),
        ("ÄHRENGRASMÜCKE", "de", "Ährengrasmücke"),
        ("grosstrappe", "de", "Otis tarda"),
        ("GROßTRAPPE", "de", "Otis tarda"),
        ("żółna", "pl", "Merops apiaster"),
        ("ŻÓŁNA", "pl", "Merops apiaster"),
        ("étourneau", "fr", "Sturnus vulgaris"),
        ("ÉTOURNEAU", "fr", "Sturnus vulgaris"),
        ("cigüeña", "es", "Ciconia ciconia"),
        ("CIGÜEÑA", "es", "Ciconia ciconia"),
    ],
)
async def test_search_labels_matches_german_polish_french_and_spanish_diacritics(repository, query, language, expected):
    labels = await repository.search_labels(query, language)

    assert expected in labels


@pytest.mark.asyncio
async def test_search_labels_respects_optional_limit(repository):
    labels = await repository.search_labels("a", "en", limit=2)

    assert len(labels) <= 2


@pytest.mark.asyncio
async def test_lookup_taxonomy_matches_translated_cyrillic_case_insensitively(repository):
    assert await repository.lookup_taxonomy("малый скальный поползень", "ru") == (
        "Sitta neumayer",
        "Малый скальный поползень",
        14820,
    )


@pytest.mark.asyncio
@pytest.mark.usefixtures("history_pool")
@pytest.mark.parametrize(
    "query",
    ["Малый скальный поползень", "малый скальный поползень", "МАЛЫЙ"],
)
async def test_species_search_api_finds_capitalized_and_lowercased_cyrillic_in_translations(query):
    original_auth = settings.auth.enabled
    original_public = settings.public_access.enabled
    settings.auth.enabled = False
    settings.public_access.enabled = False
    taxa_id = 980_000 + uuid.uuid4().int % 9_000
    scientific = f"Sitta neumayer{uuid.uuid4().hex[:4]}"

    async with get_db() as db:
        await db.execute(
            "INSERT INTO taxonomy_cache (scientific_name, common_name, taxa_id) VALUES (?, ?, ?)",
            (scientific, "Western Rock Nuthatch", taxa_id),
        )
        await db.execute(
            "INSERT INTO taxonomy_translations (taxa_id, language_code, common_name) VALUES (?, 'ru', ?)",
            (taxa_id, "Малый скальный поползень"),
        )
        await db.commit()

    try:
        with patch("app.routers.species.get_classifier", return_value=_MockClassifier([])):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                response = await client.get(
                    "/api/species/search",
                    params={"q": query, "limit": 20},
                    headers={"Accept-Language": "ru"},
                )
        assert response.status_code == 200, response.text
        payload = response.json()
        matched = [item for item in payload if item["scientific_name"] == scientific]
        assert len(matched) == 1, f"expected {scientific} for query {query!r}, got {payload}"
        assert matched[0]["common_name"] == "Малый скальный поползень"
        assert matched[0]["taxa_id"] == taxa_id
    finally:
        settings.auth.enabled = original_auth
        settings.public_access.enabled = original_public
        async with get_db() as db:
            await db.execute("DELETE FROM taxonomy_translations WHERE taxa_id = ?", (taxa_id,))
            await db.execute("DELETE FROM taxonomy_cache WHERE taxa_id = ?", (taxa_id,))
            await db.commit()
