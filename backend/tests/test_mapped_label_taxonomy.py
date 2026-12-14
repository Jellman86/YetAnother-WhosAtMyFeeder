"""Regression tests for dropped-apostrophe model label taxonomy resolution (#1289)."""

from datetime import datetime
from unittest.mock import AsyncMock, patch

import aiosqlite
import pytest

from app.repositories.detection_repository import Detection, DetectionRepository
from app.services.canonical_identity_repair_service import (
    CanonicalIdentityRepairService,
    repair_mapped_model_labels_in_db,
)
from app.services.detection_service import _lookup_capture_taxonomy
from app.services.species_reference import species_reference
from app.services.taxonomy.taxonomy_service import TaxonomyLookupUnavailable, TaxonomyService


async def _create_taxonomy_cache(db: aiosqlite.Connection) -> None:
    await db.execute(
        """
        CREATE TABLE taxonomy_cache (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scientific_name TEXT NOT NULL UNIQUE,
            common_name TEXT,
            manual_common_name TEXT,
            taxa_id INTEGER,
            is_not_found INTEGER DEFAULT 0,
            thumbnail_url TEXT,
            last_updated TEXT
        )
        """
    )


@pytest.mark.asyncio
async def test_get_names_resolves_krupers_nuthatch_via_mapped_binomial_taxon():
    service = TaxonomyService()
    resolved = {
        "scientific_name": "Sitta krueperi",
        "common_name": "Krüper's Nuthatch",
        "taxa_id": 14817,
        "thumbnail_url": None,
    }
    service._lookup_inaturalist = AsyncMock(return_value=resolved)

    async with aiosqlite.connect(":memory:") as db:
        await _create_taxonomy_cache(db)
        await db.commit()

        result = await service.get_names("Krupers nuthatch", db=db)
        await db.commit()

        assert result == resolved
        service._lookup_inaturalist.assert_awaited_once_with("Sitta krueperi")

        # Subsequent lookup hits cache via the mapped binomial without hitting iNaturalist again.
        cached = await service.get_names("Krupers nuthatch", db=db)
        assert cached["scientific_name"] == "Sitta krueperi"
        assert cached["common_name"] == "Krüper's Nuthatch"
        assert cached["taxa_id"] == 14817
        assert service._lookup_inaturalist.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("label", "binomial", "common_name", "taxa_id"),
    [
        ("Audouins gull", "Ichthyaetus audouinii", "Audouin's Gull", 144517),
        ("Bairds sandpiper", "Calidris bairdii", "Baird's Sandpiper", 3844),
        ("Bonellis eagle", "Aquila fasciata", "Bonelli's Eagle", 5228),
        ("Blyths pipit", "Anthus godlewskii", "Blyth's Pipit", 13712),
        ("Cettis warbler", "Cettia cetti", "Cetti's Warbler", 116895),
        ("Corys shearwater", "Calonectris borealis", "Cory's Shearwater", 367461),
        ("Cretzschmars bunting", "Emberiza caesia", "Cretzschmar's Bunting", 9203),
    ],
)
async def test_get_names_resolves_multiple_dropped_apostrophe_model_labels(label, binomial, common_name, taxa_id):
    service = TaxonomyService()
    expected = {
        "scientific_name": binomial,
        "common_name": common_name,
        "taxa_id": taxa_id,
        "thumbnail_url": None,
    }
    service._lookup_inaturalist = AsyncMock(return_value=expected)

    async with aiosqlite.connect(":memory:") as db:
        await _create_taxonomy_cache(db)
        await db.commit()

        result = await service.get_names(label, db=db)

    assert result == expected
    service._lookup_inaturalist.assert_awaited_once_with(binomial)


@pytest.mark.asyncio
async def test_get_names_bypasses_and_replaces_fresh_negative_cache_entry_for_mapped_label():
    """A fresh is_not_found=1 row for 'Krupers nuthatch' must not stay stuck for 7 days (#1289)."""
    service = TaxonomyService()
    resolved = {
        "scientific_name": "Sitta krueperi",
        "common_name": "Krüper's Nuthatch",
        "taxa_id": 14817,
        "thumbnail_url": None,
    }
    service._lookup_inaturalist = AsyncMock(return_value=resolved)

    async with aiosqlite.connect(":memory:") as db:
        await _create_taxonomy_cache(db)
        await db.execute(
            """
            INSERT INTO taxonomy_cache
                (scientific_name, common_name, taxa_id, is_not_found, thumbnail_url, last_updated)
            VALUES (?, NULL, NULL, 1, NULL, ?)
            """,
            ("Krupers nuthatch", datetime.now().isoformat(sep=" ")),
        )
        await db.commit()

        result = await service.get_names("Krupers nuthatch", db=db)
        await db.commit()

        async with db.execute(
            "SELECT scientific_name, common_name, taxa_id, is_not_found FROM taxonomy_cache ORDER BY id"
        ) as cursor:
            rows = await cursor.fetchall()

    assert result == resolved
    service._lookup_inaturalist.assert_awaited_once_with("Sitta krueperi")
    assert rows == [("Sitta krueperi", "Krüper's Nuthatch", 14817, 0)]


@pytest.mark.asyncio
async def test_get_names_falls_back_to_bundled_species_reference_offline_for_mapped_label():
    if not species_reference.available:
        pytest.skip("bundled species_reference.db absent")

    service = TaxonomyService()
    service._lookup_inaturalist = AsyncMock(side_effect=TaxonomyLookupUnavailable("offline"))

    async with aiosqlite.connect(":memory:") as db:
        await _create_taxonomy_cache(db)
        await db.execute(
            """
            INSERT INTO taxonomy_cache
                (scientific_name, common_name, taxa_id, is_not_found, thumbnail_url, last_updated)
            VALUES (?, NULL, NULL, 1, NULL, ?)
            """,
            ("Krupers nuthatch", datetime.now().isoformat(sep=" ")),
        )
        await db.commit()

        result = await service.get_names("Krupers nuthatch", db=db)

    assert result["scientific_name"] == "Sitta krueperi"
    assert result["common_name"] is not None
    assert "Nuthatch" in result["common_name"] or "поползень" in result["common_name"].lower()
    assert not result.get("is_not_found")


@pytest.mark.asyncio
async def test_lookup_capture_taxonomy_forwards_model_output_context_for_mapped_label():
    eu_model_sha = "dccbb727fce3ed0eba460a857de5c2203e8858364de5093d45b9a8c364eb7786"
    resolved = {
        "scientific_name": "Sitta krueperi",
        "common_name": "Krüper's Nuthatch",
        "taxa_id": 14817,
        "thumbnail_url": None,
    }
    service = TaxonomyService()
    service._lookup_inaturalist = AsyncMock(return_value=resolved)

    async with aiosqlite.connect(":memory:") as db:
        await _create_taxonomy_cache(db)
        await db.commit()
        with patch("app.services.detection_service.taxonomy_service", service):
            result = await _lookup_capture_taxonomy(
                "Krupers nuthatch",
                operation="detection save",
                db=db,
                model_sha256=eu_model_sha,
                output_index=359,
            )

    assert result == resolved
    service._lookup_inaturalist.assert_awaited_once_with("Sitta krueperi")


@pytest.mark.asyncio
async def test_startup_mapped_label_repair_clears_negative_cache_and_fills_unresolved_detections(migrated_history_db):
    if not species_reference.available:
        pytest.skip("bundled species_reference.db absent")

    async with aiosqlite.connect(migrated_history_db) as db:
        await db.executemany(
            """
            INSERT INTO taxonomy_cache
                (scientific_name, common_name, taxa_id, is_not_found, thumbnail_url, last_updated)
            VALUES (?, ?, ?, ?, NULL, ?)
            """,
            [
                ("Krupers nuthatch", None, None, 1, datetime.now().isoformat(sep=" ")),
                ("Genuinely unknown bird", None, None, 1, datetime.now().isoformat(sep=" ")),
            ],
        )
        repo = DetectionRepository(db)
        await repo.create(
            Detection(
                detection_time=datetime(2026, 5, 1, 10, 0, 0),
                detection_index=359,
                score=0.91,
                display_name="Krupers nuthatch",
                category_name="Krupers nuthatch",
                frigate_event="evt-kruper-null-sci",
                camera_name="feeder",
                scientific_name=None,
                common_name=None,
                taxa_id=None,
            )
        )
        await repo.create(
            Detection(
                detection_time=datetime(2026, 5, 1, 10, 5, 0),
                detection_index=359,
                score=0.89,
                display_name="Krupers nuthatch",
                category_name="Krupers nuthatch",
                frigate_event="evt-kruper-legacy-sci",
                camera_name="feeder",
                scientific_name="Krupers nuthatch",
                common_name=None,
                taxa_id=None,
            )
        )
        await repo.create(
            Detection(
                detection_time=datetime(2026, 5, 1, 10, 10, 0),
                detection_index=359,
                score=0.95,
                display_name="Krupers nuthatch",
                category_name="Krupers nuthatch",
                frigate_event="evt-kruper-manual",
                camera_name="feeder",
                scientific_name=None,
                common_name=None,
                taxa_id=None,
                manual_tagged=True,
            )
        )
        await db.commit()

        first = await repair_mapped_model_labels_in_db(db)
        second = await repair_mapped_model_labels_in_db(db)

        async with db.execute(
            "SELECT scientific_name, is_not_found FROM taxonomy_cache ORDER BY scientific_name"
        ) as cursor:
            cache_rows = await cursor.fetchall()
        async with db.execute(
            "SELECT frigate_event, scientific_name, common_name, taxa_id FROM detections ORDER BY frigate_event"
        ) as cursor:
            detection_rows = {row[0]: row[1:] for row in await cursor.fetchall()}

    assert first["negative_cache_cleared"] == 1
    assert first["detections_repaired"] == 2
    assert second == {"negative_cache_cleared": 0, "detections_repaired": 0}
    assert cache_rows == [("Genuinely unknown bird", 1)]
    assert detection_rows["evt-kruper-null-sci"][0] == "Sitta krueperi"
    assert detection_rows["evt-kruper-null-sci"][1] is not None
    assert detection_rows["evt-kruper-legacy-sci"][0] == "Sitta krueperi"
    assert detection_rows["evt-kruper-legacy-sci"][1] is not None
    # Manual tags are never overwritten automatically.
    assert detection_rows["evt-kruper-manual"] == (None, None, None)


@pytest.mark.asyncio
async def test_canonical_identity_repair_replaces_legacy_mapped_placeholder_scientific_name(migrated_history_db):
    resolved = {
        "scientific_name": "Sitta krueperi",
        "common_name": "Krüper's Nuthatch",
        "taxa_id": 14817,
    }
    async with aiosqlite.connect(migrated_history_db) as db:
        await DetectionRepository(db).create(
            Detection(
                detection_time=datetime(2026, 5, 1, 10, 0, 0),
                detection_index=359,
                score=0.91,
                display_name="Krupers nuthatch",
                category_name="Krupers nuthatch",
                frigate_event="evt-kruper-repair",
                camera_name="feeder",
                scientific_name="Krupers nuthatch",
                common_name=None,
                taxa_id=None,
            )
        )
        await db.commit()

        with patch(
            "app.services.canonical_identity_repair_service.taxonomy_service.get_names",
            new=AsyncMock(return_value=resolved),
        ):
            summary = await CanonicalIdentityRepairService().run(db=db, batch_size=50)

        async with db.execute(
            "SELECT scientific_name, common_name, taxa_id FROM detections WHERE frigate_event = 'evt-kruper-repair'"
        ) as cursor:
            row = await cursor.fetchone()

    assert summary["updated"] == 1
    assert row == ("Sitta krueperi", "Krüper's Nuthatch", 14817)


@pytest.mark.asyncio
async def test_mapped_label_repeated_miss_caches_negative_under_mapped_taxon(migrated_history_db):
    """If both iNaturalist and species_reference miss a mapped taxon, do not loop iNaturalist forever."""
    from app.services.taxonomy.taxonomy_service import taxonomy_service

    inat_mock = AsyncMock(return_value=None)
    async with aiosqlite.connect(migrated_history_db) as db:
        with (
            patch.object(taxonomy_service, "_lookup_inaturalist", new=inat_mock),
            patch("app.services.taxonomy.taxonomy_service.species_reference.lookup", return_value=None),
        ):
            first = await taxonomy_service.get_names("Krupers nuthatch", db=db)
            second = await taxonomy_service.get_names("Krupers nuthatch", db=db)

        async with db.execute(
            "SELECT scientific_name, is_not_found FROM taxonomy_cache WHERE is_not_found = 1"
        ) as cursor:
            negatives = await cursor.fetchall()

    assert first["is_not_found"] is True
    assert second["is_not_found"] is True
    # First call queries iNaturalist for mapped taxon + raw label; second call hits negative cache.
    assert inat_mock.await_count == 2
    assert negatives == [("Sitta krueperi", 1)]
