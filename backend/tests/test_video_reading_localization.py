"""Tests for localized video_reading presentation on owner record details (#1302)."""

import asyncio
from contextlib import asynccontextmanager, closing
from datetime import datetime, timezone
import os
import sqlite3

import aiosqlite
import httpx
import pytest

from app import database
from app.auth import create_access_token
from app.config import settings
from app.database import close_db, get_db, init_db
from app.main import app
from app.repositories.detection_repository import Detection, DetectionRepository
from app.routers import events
from app.services import bird_summary_names, detection_presenter
from app.services.bird_summary_names import resolve_reading_names
from app.services.detection_presenter import PresentationScope, present_detections
from app.services.species_catalog_resolver import SpeciesCatalogResolver
from app.services.species_names import SpeciesNameLookup
from app.services.species_reference import species_reference


def test_resolve_reading_names_localizes_common_and_paired_labels_in_russian(tmp_path):
    if not species_reference.available:
        pytest.skip("bundled species_reference.db absent")

    missing_catalog = tmp_path / "missing_catalog.db"
    resolver = SpeciesCatalogResolver(missing_catalog)
    lookup = SpeciesNameLookup(missing_catalog)

    keys = [
        ("Eurasian bullfinch", None),
        ("Great tit", None),
        ("Parus major (Great Tit)", None),
        ("Krupers nuthatch", None),
        ("Unknown Bird", None),
        ("background", None),
    ]
    ru = resolve_reading_names(keys, "ru", resolver=resolver, lookup=lookup)
    en = resolve_reading_names(keys, "en", resolver=resolver, lookup=lookup)

    assert ru[("Eurasian bullfinch", None)].scientific == "Pyrrhula pyrrhula"
    assert ru[("Eurasian bullfinch", None)].display == "Снегирь"

    assert ru[("Great tit", None)].scientific == "Parus major"
    assert ru[("Great tit", None)].display == "Большая синица"

    assert ru[("Parus major (Great Tit)", None)].scientific == "Parus major"
    assert ru[("Parus major (Great Tit)", None)].display == "Большая синица"

    assert ru[("Krupers nuthatch", None)].scientific == "Sitta krueperi"
    assert ru[("Krupers nuthatch", None)].display == "Рыжегрудый поползень"

    assert en[("Eurasian bullfinch", None)].display == "Eurasian Bullfinch"
    assert en[("Great tit", None)].display == "Great Tit"
    assert en[("Parus major (Great Tit)", None)].display == "Great Tit"
    assert en[("Krupers nuthatch", None)].display == "Krüper's Nuthatch"

    assert ("Unknown Bird", None) not in ru
    assert ("background", None) not in ru


def test_resolve_reading_names_uses_ebird_fallback_when_catalogue_lacks_language(tmp_path, monkeypatch):
    if not species_reference.available:
        pytest.skip("bundled species_reference.db absent")

    missing_catalog = tmp_path / "missing_catalog.db"
    resolver = SpeciesCatalogResolver(missing_catalog)
    lookup = SpeciesNameLookup(missing_catalog)

    class FakeLocalizedStore:
        def lookup_many(self, scientific_names, locale):
            assert locale == "ru"
            return {"pyrrhula pyrrhula": "Обыкновенный снегирь (eBird)"}

    monkeypatch.setattr(bird_summary_names, "localized_name_store", FakeLocalizedStore())
    monkeypatch.setattr(settings.ebird, "locale", "ru")

    named = resolve_reading_names(
        [("Eurasian bullfinch", None)],
        "ru",
        resolver=resolver,
        lookup=lookup,
    )
    assert named[("Eurasian bullfinch", None)].scientific == "Pyrrhula pyrrhula"
    assert named[("Eurasian bullfinch", None)].display == "Обыкновенный снегирь (eBird)"


@pytest.mark.asyncio
@pytest.mark.parametrize("agreement", ["agree", "cannot_compare", None])
async def test_present_detections_populates_localized_video_reading_without_disagreement(
    migrated_history_db, agreement
):
    if not species_reference.available:
        pytest.skip("bundled species_reference.db absent")

    async with aiosqlite.connect(migrated_history_db) as db:
        repo = DetectionRepository(db)
        await repo.create(
            Detection(
                detection_time=datetime(2026, 6, 1, 9, 0, 0),
                detection_index=1,
                score=0.95,
                display_name="Eurasian Bullfinch",
                category_name="Eurasian bullfinch",
                frigate_event=f"evt-bullfinch-{agreement}",
                camera_name="feeder",
                scientific_name="Pyrrhula pyrrhula",
                common_name="Eurasian Bullfinch",
                taxa_id=None,
            )
        )
        await db.execute(
            """
            UPDATE detections
               SET reading_agreement = ?,
                   video_classification_status = 'completed',
                   video_classification_label = 'Eurasian bullfinch',
                   video_classification_score = 0.91
             WHERE frigate_event = ?
            """,
            (agreement, f"evt-bullfinch-{agreement}"),
        )
        await db.commit()
        stored = await repo.get_by_frigate_event(f"evt-bullfinch-{agreement}")
        assert stored is not None

        presented = await present_detections(
            [stored],
            PresentationScope(
                language="ru",
                is_owner=True,
                include_reading_agreement=True,
                include_reading_names=True,
            ),
            db,
            clip_availability={},
            manual_observations={},
        )

    item = presented[0]
    assert item.reading_agreement == agreement
    assert item.snapshot_reading is None
    assert item.video_reading is not None
    assert item.video_reading.label == "Eurasian bullfinch"
    assert item.video_reading.scientific_name == "Pyrrhula pyrrhula"
    assert item.video_reading.common_name == "Снегирь"
    assert item.video_reading.score == pytest.approx(0.91)


@pytest.mark.asyncio
async def test_present_detections_honors_manual_common_name_override_and_unknown_video_labels(migrated_history_db):
    if not species_reference.available:
        pytest.skip("bundled species_reference.db absent")

    async with aiosqlite.connect(migrated_history_db) as db:
        await db.execute(
            """
            INSERT INTO taxonomy_cache
                (scientific_name, common_name, manual_common_name, taxa_id, is_not_found, last_updated)
            VALUES (?, ?, ?, NULL, 0, ?)
            """,
            ("Pyrrhula pyrrhula", "Eurasian Bullfinch", "Мой снегирь", datetime.now().isoformat(sep=" ")),
        )
        repo = DetectionRepository(db)
        for event_id, video_label in (
            ("evt-override", "Eurasian bullfinch"),
            ("evt-unknown", "background"),
            ("evt-paired", "Parus major (Great Tit)"),
        ):
            await repo.create(
                Detection(
                    detection_time=datetime(2026, 6, 1, 9, 0, 0),
                    detection_index=1,
                    score=0.92,
                    display_name="Parus major",
                    category_name="Parus major",
                    frigate_event=event_id,
                    camera_name="feeder",
                    scientific_name="Parus major",
                    common_name="Great Tit",
                    taxa_id=None,
                )
            )
            await db.execute(
                """
                UPDATE detections
                   SET reading_agreement = 'cannot_compare',
                       video_classification_status = 'completed',
                       video_classification_label = ?,
                       video_classification_score = 0.84
                 WHERE frigate_event = ?
                """,
                (video_label, event_id),
            )
        await db.commit()

        rows = [
            await repo.get_by_frigate_event("evt-override"),
            await repo.get_by_frigate_event("evt-unknown"),
            await repo.get_by_frigate_event("evt-paired"),
        ]
        assert all(row is not None for row in rows)

        presented = await present_detections(
            rows,
            PresentationScope(
                language="ru",
                is_owner=True,
                include_reading_agreement=True,
                include_reading_names=True,
            ),
            db,
            clip_availability={},
            manual_observations={},
        )

    by_id = {row.frigate_event: row for row in presented}
    assert by_id["evt-override"].video_reading is not None
    assert by_id["evt-override"].video_reading.common_name == "Мой снегирь"
    assert by_id["evt-override"].video_reading.scientific_name == "Pyrrhula pyrrhula"

    assert by_id["evt-unknown"].video_reading is not None
    assert by_id["evt-unknown"].video_reading.label == "Unknown Bird"
    assert by_id["evt-unknown"].video_reading.common_name is None
    assert by_id["evt-unknown"].video_reading.scientific_name is None

    assert by_id["evt-paired"].video_reading is not None
    assert by_id["evt-paired"].video_reading.common_name == "Большая синица"
    assert by_id["evt-paired"].video_reading.scientific_name == "Parus major"


@pytest.mark.asyncio
async def test_events_api_returns_localized_video_reading_to_owner_only(tmp_path, monkeypatch):
    if not species_reference.available:
        pytest.skip("bundled species_reference.db absent")

    path = tmp_path / "events_ru_video.db"
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with closing(sqlite3.connect(os.environ["DB_PATH"])) as source, closing(sqlite3.connect(path)) as db:
        source.backup(db)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("DELETE FROM detections")
        db.execute(
            """
            INSERT INTO detections (
                frigate_event, camera_name, detection_time, detection_index, score,
                display_name, category_name, scientific_name, common_name, taxa_id,
                is_hidden, reading_agreement, video_classification_status,
                video_classification_label, video_classification_score
            )
            VALUES (?, 'feeder', ?, 1, 0.96, 'Eurasian bullfinch', 'Eurasian bullfinch',
                    'Pyrrhula pyrrhula', 'Eurasian Bullfinch', NULL,
                    0, 'agree', 'completed', 'Eurasian bullfinch', 0.93)
            """,
            ("evt-ru-agree", now.isoformat(sep=" ")),
        )
        db.commit()

    @asynccontextmanager
    async def history_db():
        async with aiosqlite.connect(path) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("PRAGMA foreign_keys=ON")
            yield db

    monkeypatch.setattr(events, "get_db", history_db)
    monkeypatch.setattr(settings.auth, "enabled", True)
    monkeypatch.setattr(settings.auth, "initial_setup_complete", True)
    monkeypatch.setattr(settings.auth, "username", "owner")
    monkeypatch.setattr(settings.public_access, "enabled", True)
    monkeypatch.setattr(settings.public_access, "historical_days_mode", "custom")
    monkeypatch.setattr(settings.public_access, "show_historical_days", 7)

    owner_headers = {
        "Authorization": f"Bearer {create_access_token('owner')}",
        "Accept-Language": "ru",
    }
    guest_headers = {"Accept-Language": "ru"}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        owner = await client.get(
            "/api/events",
            params={"event_id": "evt-ru-agree", "fields": "detail"},
            headers=owner_headers,
        )
        guest = await client.get(
            "/api/events",
            params={"event_id": "evt-ru-agree", "fields": "detail"},
            headers=guest_headers,
        )

    assert owner.status_code == 200, owner.text
    assert guest.status_code == 200, guest.text

    owner_row = owner.json()[0]
    assert owner_row["common_name"] == "Снегирь"
    assert owner_row["reading_agreement"] == "agree"
    assert owner_row["snapshot_reading"] is None
    assert owner_row["video_reading"] == {
        "label": "Eurasian bullfinch",
        "scientific_name": "Pyrrhula pyrrhula",
        "common_name": "Снегирь",
        "score": pytest.approx(0.93),
    }

    guest_row = guest.json()[0]
    assert "reading_agreement" not in guest_row
    assert "snapshot_reading" not in guest_row
    assert "video_reading" not in guest_row


@pytest.mark.asyncio
async def test_events_detail_resolves_reading_names_without_holding_a_db_connection(monkeypatch):
    if not species_reference.available:
        pytest.skip("bundled species_reference.db absent")

    await init_db()
    try:
        async with get_db() as db:
            await db.execute("DELETE FROM detections")
            now = datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S.%f")
            await db.execute(
                """
                INSERT INTO detections (
                    frigate_event, camera_name, detection_time, detection_index, score,
                    display_name, category_name, scientific_name, common_name, taxa_id,
                    is_hidden, reading_agreement, video_classification_status,
                    video_classification_label, video_classification_score
                )
                VALUES ('evt-pool-check', 'feeder', ?, 1, 0.94, 'Eurasian bullfinch',
                        'Eurasian bullfinch', 'Pyrrhula pyrrhula', 'Eurasian Bullfinch', NULL,
                        0, 'agree', 'completed', 'Eurasian bullfinch', 0.91)
                """,
                (now,),
            )
            await db.commit()

        owners: dict[int, asyncio.Task] = {}
        acquire = database._db_pool.acquire
        release = database._db_pool.release

        async def tracked_acquire(*args, **kwargs):
            connection = await acquire(*args, **kwargs)
            owners[id(connection)] = asyncio.current_task()
            return connection

        async def tracked_release(connection):
            owner = owners.get(id(connection))
            try:
                await release(connection)
            finally:
                if owners.get(id(connection)) is owner:
                    owners.pop(id(connection), None)

        monkeypatch.setattr(database._db_pool, "acquire", tracked_acquire)
        monkeypatch.setattr(database._db_pool, "release", tracked_release)

        held_during_lookup: list[int] = []
        original_resolve = detection_presenter.resolve_event_reading_names

        async def tracked_resolve(event_rows, language):
            held = sum(owner is asyncio.current_task() for owner in owners.values())
            held_during_lookup.append(held)
            return await original_resolve(event_rows, language)

        monkeypatch.setattr(detection_presenter, "resolve_event_reading_names", tracked_resolve)

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get(
                "/api/events",
                params={"event_id": "evt-pool-check", "fields": "detail"},
                headers={"Accept-Language": "ru"},
            )

        assert response.status_code == 200, response.text
        assert held_during_lookup == [0], f"Reading lookup ran inside a DB pool hold: {held_during_lookup}"
        body = response.json()[0]
        assert body["video_reading"]["common_name"] == "Снегирь"
    finally:
        await close_db()


def test_resolve_reading_names_chunks_catalogue_lookups_at_500_ids():
    from types import SimpleNamespace

    from app.services.bird_summary_names import _SQLITE_IN_CHUNK_SIZE, resolve_reading_names

    total = 1050
    keys = [(f"Syntheticus birdus_{i}", None) for i in range(total)]
    sci_to_id = {f"Syntheticus birdus_{i}": i + 1 for i in range(total)}
    resolve_chunk_sizes: list[int] = []
    lang_chunk_sizes: list[int] = []

    class FakeResolver:
        def ensure_loaded(self) -> bool:
            return True

        def cached_species_id_for_recorded_output(self, _index: int | None, label: str):
            return sci_to_id.get(label)

        def cached_species_id_for_name(self, name: str):
            return sci_to_id.get(name)

    class FakeLookup:
        def resolve(self, species_ids, *, language: str = "en"):
            batch = list(species_ids)
            resolve_chunk_sizes.append(len(batch))
            return {
                sid: SimpleNamespace(display=f"Bird {sid}", scientific=f"Syntheticus birdus_{sid - 1}") for sid in batch
            }

        def language_names(self, species_ids, *, language: str = "en"):
            batch = list(species_ids)
            lang_chunk_sizes.append(len(batch))
            return {
                sid: SimpleNamespace(in_language=f"Птица {sid}", scientific=f"Syntheticus birdus_{sid - 1}")
                for sid in batch
            }

    result = resolve_reading_names(keys, "ru", resolver=FakeResolver(), lookup=FakeLookup())

    assert len(result) == total
    assert resolve_chunk_sizes == [_SQLITE_IN_CHUNK_SIZE, _SQLITE_IN_CHUNK_SIZE, total - 2 * _SQLITE_IN_CHUNK_SIZE]
    assert lang_chunk_sizes == [_SQLITE_IN_CHUNK_SIZE, _SQLITE_IN_CHUNK_SIZE, total - 2 * _SQLITE_IN_CHUNK_SIZE]
    assert result[("Syntheticus birdus_1049", None)].display == "Bird 1050"


@pytest.mark.asyncio
async def test_stale_agree_after_manual_tag_does_not_overwrite_video_reading_with_primary_species(tmp_path):
    if not species_reference.available:
        pytest.skip("bundled species_reference.db absent")

    path = tmp_path / "stale_agree_manual.db"
    with closing(sqlite3.connect(os.environ["DB_PATH"])) as source, closing(sqlite3.connect(path)) as db:
        source.backup(db)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("DELETE FROM detections")
        db.execute("DELETE FROM taxonomy_cache")
        db.execute(
            """
            INSERT INTO taxonomy_cache (scientific_name, common_name, manual_common_name, taxa_id, is_not_found, last_updated)
            VALUES ('Parus major', 'Great Tit', 'Моя синица', 13094, 0, CURRENT_TIMESTAMP)
            """
        )
        db.commit()

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    retagged_resolvable = Detection(
        id=1,
        detection_time=now,
        detection_index=1,
        score=0.95,
        display_name="Great Tit",
        category_name="Parus major",
        frigate_event="evt-retagged-resolvable",
        camera_name="feeder",
        scientific_name="Parus major",
        common_name="Great Tit",
        taxa_id=13094,
        manual_tagged=True,
        reading_agreement="agree",
        video_classification_status="completed",
        video_classification_label="Eurasian bullfinch",
        video_classification_score=0.91,
    )
    retagged_unknown_label = Detection(
        id=2,
        detection_time=now,
        detection_index=2,
        score=0.95,
        display_name="Great Tit",
        category_name="Parus major",
        frigate_event="evt-retagged-unresolvable",
        camera_name="feeder",
        scientific_name="Parus major",
        common_name="Great Tit",
        taxa_id=13094,
        manual_tagged=True,
        reading_agreement="agree",
        video_classification_status="completed",
        video_classification_label="Unrecognized Model Species X",
        video_classification_score=0.84,
    )

    precomputed = await detection_presenter.resolve_event_reading_names(
        [retagged_resolvable, retagged_unknown_label], "ru"
    )
    async with aiosqlite.connect(path) as db:
        presented = await detection_presenter.present_detections(
            [retagged_resolvable, retagged_unknown_label],
            detection_presenter.PresentationScope(language="ru", is_owner=True, include_reading_names=True),
            db,
            clip_availability={},
            manual_observations={},
            precomputed_reading_names=precomputed,
        )

    by_id = {row.frigate_event: row for row in presented}
    # Video reading keeps Bullfinch in Russian and never adopts Parus major's manual override.
    assert by_id["evt-retagged-resolvable"].video_reading is not None
    assert by_id["evt-retagged-resolvable"].video_reading.scientific_name == "Pyrrhula pyrrhula"
    assert by_id["evt-retagged-resolvable"].video_reading.common_name == "Снегирь"

    # Unresolvable video label on a manually re-tagged row does not stamp Parus major onto video_reading.
    assert by_id["evt-retagged-unresolvable"].video_reading is not None
    assert by_id["evt-retagged-unresolvable"].video_reading.label == "Unrecognized Model Species X"
    assert by_id["evt-retagged-unresolvable"].video_reading.scientific_name is None
    assert by_id["evt-retagged-unresolvable"].video_reading.common_name is None
