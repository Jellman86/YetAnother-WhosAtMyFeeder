"""Regression tests for dropped-apostrophe model label taxonomy resolution (#1289)."""

from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import aiosqlite
import httpx
import pytest

from app.config import settings
from app.repositories.detection_repository import Detection, DetectionRepository
from app.services.canonical_identity_repair_service import (
    CanonicalIdentityRepairService,
    repair_mapped_model_labels_in_db,
)
from app.services.detection_presenter import PresentationScope, present_detections, present_names
from app.services.detection_service import _lookup_capture_taxonomy
from app.services.species_reference import species_reference
from app.services.taxonomy.taxonomy_service import TaxonomyLookupUnavailable, TaxonomyService
from app.utils.api_datetime import serialize_storage_datetime, utc_naive_now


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


@pytest.mark.asyncio
async def test_present_detections_and_present_names_localize_null_taxa_repaired_row_in_russian(migrated_history_db):
    if not species_reference.available:
        pytest.skip("bundled species_reference.db absent")

    expected_ru = species_reference.localized_name("Sitta krueperi", "ru")
    assert expected_ru == "Рыжегрудый поползень"

    async with aiosqlite.connect(migrated_history_db) as db:
        repo = DetectionRepository(db)
        await repo.create(
            Detection(
                detection_time=datetime(2026, 5, 1, 10, 0, 0),
                detection_index=359,
                score=0.92,
                display_name="Krupers nuthatch",
                category_name="Krupers nuthatch",
                frigate_event="evt-kruper-ru-present",
                camera_name="feeder",
                scientific_name="Sitta krueperi",
                common_name="Krüper's Nuthatch",
                taxa_id=None,
                species_id=8780,
            )
        )
        await db.commit()
        stored = await repo.get_by_frigate_event("evt-kruper-ru-present")
        assert stored is not None

        ru_events = await present_detections(
            [stored],
            PresentationScope(language="ru", is_owner=True),
            db,
            clip_availability={},
            manual_observations={},
        )
        en_events = await present_detections(
            [stored],
            PresentationScope(language="en", is_owner=True),
            db,
            clip_availability={},
            manual_observations={},
        )
        ru_names = await present_names(stored, "ru", db)
        en_names = await present_names(stored, "en", db)

    assert ru_events[0].common_name == expected_ru
    assert ru_events[0].scientific_name == "Sitta krueperi"
    assert en_events[0].common_name == "Krüper's Nuthatch"
    assert ru_names.common_name == expected_ru
    assert en_names.common_name == "Krüper's Nuthatch"


@pytest.mark.asyncio
async def test_present_detections_respects_manual_common_name_override_and_custom_manual_tags(migrated_history_db):
    if not species_reference.available:
        pytest.skip("bundled species_reference.db absent")

    async with aiosqlite.connect(migrated_history_db) as db:
        await db.execute(
            """
            INSERT INTO taxonomy_cache
                (scientific_name, common_name, manual_common_name, taxa_id, is_not_found, last_updated)
            VALUES (?, ?, ?, NULL, 0, ?)
            """,
            ("Sitta krueperi", "Krüper's Nuthatch", "Мой особенный поползень", datetime.now().isoformat(sep=" ")),
        )
        repo = DetectionRepository(db)
        await repo.create(
            Detection(
                detection_time=datetime(2026, 5, 1, 10, 0, 0),
                detection_index=359,
                score=0.92,
                display_name="Krüper's Nuthatch",
                category_name="Krupers nuthatch",
                frigate_event="evt-kruper-override",
                camera_name="feeder",
                scientific_name="Sitta krueperi",
                common_name="Krüper's Nuthatch",
                taxa_id=None,
            )
        )
        await repo.create(
            Detection(
                detection_time=datetime(2026, 5, 1, 10, 5, 0),
                detection_index=1,
                score=1.0,
                display_name="My Garden Guest",
                category_name="My Garden Guest",
                frigate_event="evt-custom-manual",
                camera_name="feeder",
                scientific_name=None,
                common_name=None,
                taxa_id=None,
                manual_tagged=True,
            )
        )
        await db.commit()
        override_row = await repo.get_by_frigate_event("evt-kruper-override")
        manual_row = await repo.get_by_frigate_event("evt-custom-manual")
        assert override_row is not None and manual_row is not None

        presented = await present_detections(
            [override_row, manual_row],
            PresentationScope(language="ru", is_owner=True),
            db,
            clip_availability={},
            manual_observations={},
        )

    assert presented[0].common_name == "Мой особенный поползень"
    assert presented[1].display_name == "My Garden Guest"
    assert presented[1].common_name is None


@pytest.mark.asyncio
async def test_events_review_queue_and_species_endpoints_localize_repaired_detection_without_taxa_id(
    history_pool, monkeypatch
):
    if not species_reference.available:
        pytest.skip("bundled species_reference.db absent")

    from app.database import get_db
    from app.main import app
    from app.routers import events as events_router
    from app.services.review_queue_cache import invalidate_review_queue_cache

    expected_ru = species_reference.localized_name("Sitta krueperi", "ru")
    assert expected_ru == "Рыжегрудый поползень"

    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    monkeypatch.setattr(events_router, "batch_check_clips", AsyncMock(return_value={}))
    invalidate_review_queue_cache()

    recent_time = serialize_storage_datetime(utc_naive_now() - timedelta(hours=1))
    event_id = "evt-kruper-api-ru"
    try:
        async with get_db() as db:
            await db.execute("DELETE FROM detections")
            await db.execute("DELETE FROM taxonomy_cache")
            await db.execute("DELETE FROM taxonomy_translations")
            await db.execute(
                """
                INSERT INTO detections (
                    detection_time, detection_index, score, display_name, category_name,
                    frigate_event, camera_name, scientific_name, common_name, taxa_id,
                    species_id, is_hidden, manual_tagged
                ) VALUES (?, 359, 0.91, 'Krupers nuthatch', 'Krupers nuthatch',
                          ?, 'feeder', NULL, NULL, NULL, 8780, 0, 0)
                """,
                (recent_time, event_id),
            )
            await db.commit()
            repaired = await repair_mapped_model_labels_in_db(db)

        assert repaired["detections_repaired"] == 1

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            events_ru = await client.get("/api/events?limit=10", headers={"Accept-Language": "ru"})
            events_en = await client.get("/api/events?limit=10", headers={"Accept-Language": "en"})
            queue_ru = await client.get("/api/events/review-queue", headers={"Accept-Language": "ru"})
            queue_en = await client.get("/api/events/review-queue", headers={"Accept-Language": "en"})
            species_ru = await client.get("/api/species", headers={"Accept-Language": "ru"})
            species_en = await client.get("/api/species", headers={"Accept-Language": "en"})
            board_ru = await client.get("/api/leaderboard/species?span=week", headers={"Accept-Language": "ru"})
            board_en = await client.get("/api/leaderboard/species?span=week", headers={"Accept-Language": "en"})
            summary_ru = await client.get("/api/stats/daily-summary", headers={"Accept-Language": "ru"})
            summary_en = await client.get("/api/stats/daily-summary", headers={"Accept-Language": "en"})

        assert events_ru.status_code == 200
        assert events_en.status_code == 200
        assert queue_ru.status_code == 200
        assert queue_en.status_code == 200
        assert species_ru.status_code == 200
        assert species_en.status_code == 200
        assert board_ru.status_code == 200
        assert board_en.status_code == 200
        assert summary_ru.status_code == 200
        assert summary_en.status_code == 200

        assert events_ru.json()[0]["common_name"] == expected_ru
        assert events_ru.json()[0]["scientific_name"] == "Sitta krueperi"
        assert events_ru.json()[0]["display_name"] == "Krüper's Nuthatch"
        assert events_en.json()[0]["common_name"] == "Krüper's Nuthatch"

        assert queue_ru.json()["items"][0]["event"]["common_name"] == expected_ru
        assert queue_en.json()["items"][0]["event"]["common_name"] == "Krüper's Nuthatch"

        assert species_ru.json()[0]["common_name"] == expected_ru
        assert species_en.json()[0]["common_name"] == "Krüper's Nuthatch"

        assert board_ru.json()["species"][0]["common_name"] == expected_ru
        assert board_en.json()["species"][0]["common_name"] == "Krüper's Nuthatch"

        assert summary_ru.json()["latest_detection"]["common_name"] == expected_ru
        assert summary_en.json()["latest_detection"]["common_name"] == "Krüper's Nuthatch"
        assert summary_ru.json()["top_species"][0]["common_name"] == expected_ru
        assert summary_en.json()["top_species"][0]["common_name"] == "Krüper's Nuthatch"
    finally:
        async with get_db() as db:
            await db.execute("DELETE FROM detections WHERE frigate_event = ?", (event_id,))
            await db.commit()
        invalidate_review_queue_cache()


@pytest.mark.asyncio
async def test_startup_mapped_label_repair_heals_taxa_id_refreshes_display_name_and_invalidates_review_queue_cache(
    migrated_history_db, monkeypatch
):
    if not species_reference.available:
        pytest.skip("bundled species_reference.db absent")

    monkeypatch.setattr(settings.classification, "display_common_names", True)

    async with aiosqlite.connect(migrated_history_db) as db:
        repo = DetectionRepository(db)
        # Unrepaired row
        await repo.create(
            Detection(
                detection_time=datetime(2026, 5, 1, 10, 0, 0),
                detection_index=359,
                score=0.91,
                display_name="Krupers nuthatch",
                category_name="Krupers nuthatch",
                frigate_event="evt-kruper-fresh",
                camera_name="feeder",
                scientific_name=None,
                common_name=None,
                taxa_id=None,
            )
        )
        # Row already partially repaired by an earlier version (common_name set, taxa_id NULL, raw display_name)
        await repo.create(
            Detection(
                detection_time=datetime(2026, 5, 1, 10, 2, 0),
                detection_index=359,
                score=0.90,
                display_name="Krupers nuthatch",
                category_name="Krupers nuthatch",
                frigate_event="evt-kruper-partial",
                camera_name="feeder",
                scientific_name="Sitta krueperi",
                common_name="Krüper's Nuthatch",
                taxa_id=None,
            )
        )
        # Manual tag must never be modified
        await repo.create(
            Detection(
                detection_time=datetime(2026, 5, 1, 10, 4, 0),
                detection_index=359,
                score=0.95,
                display_name="Krupers nuthatch",
                category_name="Krupers nuthatch",
                frigate_event="evt-kruper-manual-keep",
                camera_name="feeder",
                scientific_name="Sitta krueperi",
                common_name="Krüper's Nuthatch",
                taxa_id=None,
                manual_tagged=True,
            )
        )
        await db.commit()

        with patch("app.services.canonical_identity_repair_service.invalidate_review_queue_cache") as mock_invalidate:
            first = await repair_mapped_model_labels_in_db(db)
            second = await repair_mapped_model_labels_in_db(db)

            assert first["detections_repaired"] == 2
            assert second == {"negative_cache_cleared": 0, "detections_repaired": 0}
            assert mock_invalidate.call_count == 1

            async with db.execute(
                """
                SELECT frigate_event, display_name, scientific_name, common_name, taxa_id
                FROM detections ORDER BY frigate_event
                """
            ) as cursor:
                after_first = {row[0]: row[1:] for row in await cursor.fetchall()}

            assert after_first["evt-kruper-fresh"] == ("Krüper's Nuthatch", "Sitta krueperi", "Krüper's Nuthatch", None)
            assert after_first["evt-kruper-partial"] == (
                "Krüper's Nuthatch",
                "Sitta krueperi",
                "Krüper's Nuthatch",
                None,
            )
            assert after_first["evt-kruper-manual-keep"] == (
                "Krupers nuthatch",
                "Sitta krueperi",
                "Krüper's Nuthatch",
                None,
            )

            # Later, taxonomy_cache learns Sitta krueperi's iNaturalist taxa_id.
            await db.execute(
                """
                INSERT INTO taxonomy_cache
                    (scientific_name, common_name, taxa_id, is_not_found, last_updated)
                VALUES ('Sitta krueperi', 'Krüper''s Nuthatch', 14817, 0, ?)
                """,
                (datetime.now().isoformat(sep=" "),),
            )
            await db.commit()

            third = await repair_mapped_model_labels_in_db(db)
            fourth = await repair_mapped_model_labels_in_db(db)

            assert third["detections_repaired"] == 2
            assert fourth == {"negative_cache_cleared": 0, "detections_repaired": 0}
            assert mock_invalidate.call_count == 2

            async with db.execute(
                """
                SELECT frigate_event, display_name, scientific_name, common_name, taxa_id
                FROM detections ORDER BY frigate_event
                """
            ) as cursor:
                after_third = {row[0]: row[1:] for row in await cursor.fetchall()}

    assert after_third["evt-kruper-fresh"] == ("Krüper's Nuthatch", "Sitta krueperi", "Krüper's Nuthatch", 14817)
    assert after_third["evt-kruper-partial"] == ("Krüper's Nuthatch", "Sitta krueperi", "Krüper's Nuthatch", 14817)
    assert after_third["evt-kruper-manual-keep"] == (
        "Krupers nuthatch",
        "Sitta krueperi",
        "Krüper's Nuthatch",
        None,
    )


@pytest.mark.asyncio
async def test_startup_mapped_label_repair_respects_scientific_display_preference(migrated_history_db, monkeypatch):
    if not species_reference.available:
        pytest.skip("bundled species_reference.db absent")

    monkeypatch.setattr(settings.classification, "display_common_names", False)

    async with aiosqlite.connect(migrated_history_db) as db:
        await DetectionRepository(db).create(
            Detection(
                detection_time=datetime(2026, 5, 1, 10, 0, 0),
                detection_index=359,
                score=0.91,
                display_name="Krupers nuthatch",
                category_name="Krupers nuthatch",
                frigate_event="evt-kruper-sci-pref",
                camera_name="feeder",
                scientific_name=None,
                common_name=None,
                taxa_id=None,
            )
        )
        await db.commit()

        first = await repair_mapped_model_labels_in_db(db)
        second = await repair_mapped_model_labels_in_db(db)

        async with db.execute(
            "SELECT display_name, scientific_name, common_name FROM detections WHERE frigate_event = 'evt-kruper-sci-pref'"
        ) as cursor:
            row = await cursor.fetchone()

    assert first["detections_repaired"] == 1
    assert second["detections_repaired"] == 0
    assert row == ("Sitta krueperi", "Sitta krueperi", "Krüper's Nuthatch")


@pytest.mark.asyncio
async def test_canonical_identity_repair_heals_taxa_id_and_refreshes_raw_display_name(migrated_history_db, monkeypatch):
    monkeypatch.setattr(settings.classification, "display_common_names", True)
    resolved = {
        "scientific_name": "Sitta krueperi",
        "common_name": "Krüper's Nuthatch",
        "taxa_id": 14817,
    }
    async with aiosqlite.connect(migrated_history_db) as db:
        repo = DetectionRepository(db)
        await repo.create(
            Detection(
                detection_time=datetime(2026, 5, 1, 10, 0, 0),
                detection_index=359,
                score=0.91,
                display_name="Krupers nuthatch",
                category_name="Krupers nuthatch",
                frigate_event="evt-kruper-online-heal",
                camera_name="feeder",
                scientific_name="Sitta krueperi",
                common_name="Krüper's Nuthatch",
                taxa_id=None,
            )
        )
        await repo.create(
            Detection(
                detection_time=datetime(2026, 5, 1, 10, 5, 0),
                detection_index=359,
                score=0.95,
                display_name="Krupers nuthatch",
                category_name="Krupers nuthatch",
                frigate_event="evt-kruper-online-manual",
                camera_name="feeder",
                scientific_name="Sitta krueperi",
                common_name="Krüper's Nuthatch",
                taxa_id=None,
                manual_tagged=True,
            )
        )
        await db.commit()

        with patch(
            "app.services.canonical_identity_repair_service.taxonomy_service.get_names",
            new=AsyncMock(return_value=resolved),
        ):
            summary = await CanonicalIdentityRepairService().run(db=db, batch_size=50)

        async with db.execute(
            "SELECT frigate_event, display_name, scientific_name, common_name, taxa_id FROM detections ORDER BY frigate_event"
        ) as cursor:
            rows = {row[0]: row[1:] for row in await cursor.fetchall()}

    assert summary["updated"] == 2
    assert rows["evt-kruper-online-heal"] == ("Krüper's Nuthatch", "Sitta krueperi", "Krüper's Nuthatch", 14817)
    # Manual tag gets missing taxa_id healed by explicit taxonomy repair without overwriting manual display_name.
    assert rows["evt-kruper-online-manual"] == ("Krupers nuthatch", "Sitta krueperi", "Krüper's Nuthatch", 14817)


@pytest.mark.asyncio
async def test_present_names_matches_present_detections_for_confirmed_audio_override_and_custom_manual_tag(
    migrated_history_db,
):
    if not species_reference.available:
        pytest.skip("bundled species_reference.db absent")

    async with aiosqlite.connect(migrated_history_db) as db:
        await db.execute(
            """
            INSERT INTO taxonomy_cache
                (scientific_name, common_name, manual_common_name, taxa_id, is_not_found, last_updated)
            VALUES (?, ?, ?, ?, 0, ?)
            """,
            ("Sitta krueperi", "Krüper's Nuthatch", "Мой поползень", 14817, datetime.now().isoformat(sep=" ")),
        )
        repo = DetectionRepository(db)
        await repo.create(
            Detection(
                detection_time=datetime(2026, 5, 1, 10, 0, 0),
                detection_index=359,
                score=0.92,
                display_name="Krüper's Nuthatch",
                category_name="Krupers nuthatch",
                frigate_event="evt-kruper-audio-override",
                camera_name="feeder",
                scientific_name="Sitta krueperi",
                common_name="Krüper's Nuthatch",
                taxa_id=14817,
                species_id=8780,
                audio_species="Krüper's Nuthatch",
                audio_confirmed=True,
            )
        )
        await repo.create(
            Detection(
                detection_time=datetime(2026, 5, 1, 10, 5, 0),
                detection_index=1,
                score=1.0,
                display_name="My Garden Bird",
                category_name="My Garden Bird",
                frigate_event="evt-manual-residual-sid",
                camera_name="feeder",
                scientific_name=None,
                common_name=None,
                taxa_id=None,
                species_id=8780,
                manual_tagged=True,
            )
        )
        await db.commit()
        audio_row = await repo.get_by_frigate_event("evt-kruper-audio-override")
        manual_row = await repo.get_by_frigate_event("evt-manual-residual-sid")
        assert audio_row is not None and manual_row is not None

        presented = await present_detections(
            [audio_row, manual_row],
            PresentationScope(language="ru", is_owner=True),
            db,
            clip_availability={},
            manual_observations={},
        )
        audio_names = await present_names(audio_row, "ru", db)
        manual_names = await present_names(manual_row, "ru", db)

    assert presented[0].common_name == "Мой поползень"
    assert presented[0].audio_species == "Мой поползень"
    assert audio_names.common_name == "Мой поползень"
    assert audio_names.audio_species == "Мой поползень"

    assert presented[1].common_name is None
    assert manual_names.common_name is None


@pytest.mark.asyncio
async def test_filters_and_species_stats_respect_manual_override_and_localize_null_taxa(history_pool, monkeypatch):
    if not species_reference.available:
        pytest.skip("bundled species_reference.db absent")

    from app.database import get_db
    from app.main import app
    from app.routers import events as events_router

    expected_ru = species_reference.localized_name("Sitta krueperi", "ru")
    assert expected_ru == "Рыжегрудый поползень"

    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    monkeypatch.setattr(events_router, "batch_check_clips", AsyncMock(return_value={}))
    events_router._event_filters_cache.clear()

    recent_time = serialize_storage_datetime(utc_naive_now() - timedelta(hours=1))
    event_id_override = "evt-kruper-filter-override"
    event_id_stats = "evt-kruper-stats-ru"
    try:
        async with get_db() as db:
            await db.execute("DELETE FROM detections")
            await db.execute("DELETE FROM taxonomy_cache")
            await db.execute("DELETE FROM taxonomy_translations")
            await db.execute(
                """
                INSERT INTO taxonomy_cache
                    (scientific_name, common_name, manual_common_name, taxa_id, is_not_found, last_updated)
                VALUES ('Sitta krueperi', 'Krüper''s Nuthatch', 'Мой особый поползень', 14817, 0, CURRENT_TIMESTAMP)
                """
            )
            # Unrepaired row (stored scientific_name and taxa_id are NULL) must still honor manual_common_name in /filters.
            await db.execute(
                """
                INSERT INTO detections (
                    detection_time, detection_index, score, display_name, category_name,
                    frigate_event, camera_name, scientific_name, common_name, taxa_id,
                    species_id, is_hidden, manual_tagged
                ) VALUES (?, 359, 0.91, 'Krupers nuthatch', 'Krupers nuthatch',
                          ?, 'feeder', NULL, NULL, NULL, 8780, 0, 0)
                """,
                (recent_time, event_id_override),
            )
            await db.commit()

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            filters_ru = await client.get("/api/events/filters", headers={"Accept-Language": "ru"})
        assert filters_ru.status_code == 200
        species_items = filters_ru.json()["species"]
        assert len(species_items) == 1
        assert species_items[0]["common_name"] == "Мой особый поползень"

        # Now clear the manual override and check /api/species/{species}/stats localizes a taxa_id=NULL species in Russian.
        events_router._event_filters_cache.clear()
        async with get_db() as db:
            await db.execute("DELETE FROM detections")
            await db.execute("DELETE FROM taxonomy_cache")
            await db.execute(
                """
                INSERT INTO detections (
                    detection_time, detection_index, score, display_name, category_name,
                    frigate_event, camera_name, scientific_name, common_name, taxa_id,
                    species_id, is_hidden, manual_tagged
                ) VALUES (?, 359, 0.91, 'Krüper''s Nuthatch', 'Krupers nuthatch',
                          ?, 'feeder', 'Sitta krueperi', 'Krüper''s Nuthatch', NULL, 8780, 0, 0)
                """,
                (recent_time, event_id_stats),
            )
            await db.commit()

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            stats_ru = await client.get("/api/species/Sitta%20krueperi/stats", headers={"Accept-Language": "ru"})
        assert stats_ru.status_code == 200
        payload = stats_ru.json()
        assert payload["common_name"] == expected_ru
        assert payload["recent_sightings"][0]["common_name"] == expected_ru
    finally:
        async with get_db() as db:
            await db.execute(
                "DELETE FROM detections WHERE frigate_event IN (?, ?)", (event_id_override, event_id_stats)
            )
            await db.execute("DELETE FROM taxonomy_cache WHERE scientific_name = 'Sitta krueperi'")
            await db.commit()
        events_router._event_filters_cache.clear()


def test_species_reference_localized_names_many_chunks_over_500_and_normalizes_regional_tags():
    if not species_reference.available:
        pytest.skip("bundled species_reference.db absent")

    names = [f"Syntheticus birdus_{i}" for i in range(550)] + ["Sitta krueperi"]
    ru_hits = species_reference.localized_names_many(names, "ru-RU")
    zh_hits = species_reference.localized_names_many(["Sitta krueperi"], "zh-CN")
    pt_hits = species_reference.localized_names_many(["Sitta krueperi"], "pt-BR")

    assert ru_hits["sitta krueperi"] == "Рыжегрудый поползень"
    assert zh_hits.get("sitta krueperi")
    assert pt_hits.get("sitta krueperi")
