"""Model provenance on detections: migration, persistence, lifecycle, and owner-only API (#1216)."""

from datetime import datetime, timedelta
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.auth import create_access_token
from app.config import settings
from app.database import get_db
from app.main import app
from app.repositories.detection_repository import Detection, DetectionRepository
from app.services.detection_service import DetectionService
from app.services.species_catalog_resolver import ShadowResolution
from app.utils.api_datetime import serialize_storage_datetime, utc_naive_now

REVISION = "c4e8a2f1d9b0"
PARENT = "a7c3e1f9b2d4"
COLUMN = "classification_model_id"


def _columns(db: sqlite3.Connection) -> set[str]:
    return {row[1] for row in db.execute("PRAGMA table_info(detections)")}


def test_classification_model_id_migration_round_trips_without_touching_rows(tmp_path):
    backend = Path(__file__).resolve().parents[1]
    path = tmp_path / "provenance.db"
    env = {**os.environ, "DB_PATH": str(path)}

    def alembic(*args: str) -> None:
        result = subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr

    alembic("upgrade", PARENT)
    with sqlite3.connect(path) as db:
        db.execute(
            """INSERT INTO detections(detection_time, detection_index, score, display_name, category_name,
               frigate_event, camera_name, model_artifact_id, model_output_index)
               VALUES ('2026-12-01 08:00:00', 42, 0.92, 'Robin', 'Erithacus rubecula',
               'evt-prov-mig', 'feeder', 7, 42)"""
        )

    alembic("upgrade", REVISION)
    with sqlite3.connect(path) as db:
        assert COLUMN in _columns(db)
        assert db.execute(f"SELECT {COLUMN}, model_artifact_id, model_output_index FROM detections").fetchall() == [
            (None, 7, 42)
        ]
        db.execute(f"UPDATE detections SET {COLUMN} = 'bioclip25_inat9025' WHERE frigate_event = 'evt-prov-mig'")
        assert db.execute(f"SELECT {COLUMN} FROM detections WHERE frigate_event = 'evt-prov-mig'").fetchone() == (
            "bioclip25_inat9025",
        )

    alembic("downgrade", PARENT)
    with sqlite3.connect(path) as db:
        assert COLUMN not in _columns(db)
        assert db.execute("SELECT frigate_event, model_artifact_id, model_output_index FROM detections").fetchall() == [
            ("evt-prov-mig", 7, 42)
        ]

    alembic("upgrade", REVISION)
    alembic("upgrade", REVISION)
    with sqlite3.connect(path) as db:
        assert COLUMN in _columns(db)
        assert db.execute("SELECT count(*) FROM detections").fetchone() == (1,)


@pytest.mark.usefixtures("history_pool")
class TestDetectionModelProvenanceLifecycle:
    @pytest.fixture(autouse=True)
    def configure_env(self, monkeypatch):
        monkeypatch.setattr(settings.auth, "enabled", True)
        monkeypatch.setattr(settings.public_access, "enabled", True)
        monkeypatch.setattr(settings.public_access, "show_camera_names", True)
        monkeypatch.setattr(settings.public_access, "show_ai_conversation", False)
        monkeypatch.setattr(settings.public_access, "show_audio", True)
        monkeypatch.setattr(settings.classification, "blocked_species", [])
        monkeypatch.setattr(settings.classification, "blocked_labels", [])
        monkeypatch.setattr(settings.classification, "display_common_names", True)
        from app.routers import events

        monkeypatch.setattr(events, "batch_check_clips", AsyncMock(return_value={}))
        monkeypatch.setattr(events, "_get_active_model_id_for_feedback", lambda: "bioclip25_inat9025")

    @pytest.mark.asyncio
    async def test_events_api_returns_model_provenance_for_owner_and_redacts_for_guest(self, monkeypatch):
        from app.services import detection_presenter

        now = serialize_storage_datetime(utc_naive_now() - timedelta(minutes=5))
        async with get_db() as db:
            for event_id in ("evt-explicit-model", "evt-legacy-artifact", "evt-manual-only"):
                await db.execute("DELETE FROM detections WHERE frigate_event = ?", (event_id,))
            await db.execute(
                """
                INSERT INTO detections (
                    detection_time, detection_index, score, display_name, category_name,
                    scientific_name, common_name, frigate_event, camera_name,
                    model_artifact_id, model_output_index, classification_model_id
                ) VALUES
                    (?, 12, 0.94, 'European Robin', 'Erithacus rubecula',
                     'Erithacus rubecula', 'European Robin', 'evt-explicit-model', 'feeder',
                     NULL, 12, 'custom_lab_classifier'),
                    (?, 42, 0.91, 'Eurasian Blue Tit', 'Cyanistes caeruleus',
                     'Cyanistes caeruleus', 'Eurasian Blue Tit', 'evt-legacy-artifact', 'feeder',
                     7, 42, NULL),
                    (?, 0, 1.0, 'Eurasian Wren', 'Troglodytes troglodytes',
                     'Troglodytes troglodytes', 'Eurasian Wren', 'evt-manual-only', 'feeder',
                     NULL, NULL, NULL)
                """,
                (now, now, now),
            )
            await db.commit()

        monkeypatch.setattr(
            detection_presenter.species_catalog_resolver,
            "model_id_for_artifact_id",
            lambda artifact_id: "small_birds/eu" if artifact_id == 7 else None,
        )

        owner_headers = {"Authorization": f"Bearer {create_access_token('owner')}"}
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            owner_list = await client.get("/api/events?limit=20", headers=owner_headers)
            assert owner_list.status_code == 200
            owner_by_id = {row["frigate_event"]: row for row in owner_list.json()}

            explicit = owner_by_id["evt-explicit-model"]
            assert explicit["model_id"] == "custom_lab_classifier"
            assert explicit["model_name"] == "custom_lab_classifier"
            assert explicit["model_artifact_id"] is None
            assert explicit["model_output_index"] == 12

            legacy = owner_by_id["evt-legacy-artifact"]
            assert legacy["model_id"] == "small_birds/eu"
            assert legacy["model_name"] is not None
            assert "Europe" in legacy["model_name"] or "Small" in legacy["model_name"]
            assert legacy["model_artifact_id"] == 7
            assert legacy["model_output_index"] == 42

            manual = owner_by_id["evt-manual-only"]
            assert manual["model_id"] is None
            assert manual["model_name"] is None
            assert manual["model_artifact_id"] is None
            assert manual["model_output_index"] is None

            owner_detail = await client.get("/api/events?event_id=evt-legacy-artifact", headers=owner_headers)
            assert owner_detail.status_code == 200
            assert len(owner_detail.json()) == 1
            assert owner_detail.json()[0]["model_id"] == "small_birds/eu"
            assert owner_detail.json()[0]["model_artifact_id"] == 7
            assert owner_detail.json()[0]["model_output_index"] == 42

            # Guests must never receive model provenance on list, detail, or custom fields queries.
            guest_list = await client.get("/api/events?limit=20")
            assert guest_list.status_code == 200
            guest_by_id = {row["frigate_event"]: row for row in guest_list.json()}
            for event_id in ("evt-explicit-model", "evt-legacy-artifact", "evt-manual-only"):
                row = guest_by_id[event_id]
                assert row["model_id"] is None
                assert row["model_name"] is None
                assert row["model_artifact_id"] is None
                assert row["model_output_index"] is None

            guest_detail = await client.get(
                "/api/events?event_id=evt-legacy-artifact&fields=model_id,model_name,model_artifact_id,model_output_index"
            )
            assert guest_detail.status_code == 200
            assert len(guest_detail.json()) == 1
            detail_body = guest_detail.json()[0]
            assert "model_id" not in detail_body
            assert "model_name" not in detail_body
            assert "model_artifact_id" not in detail_body
            assert "model_output_index" not in detail_body

    @pytest.mark.asyncio
    async def test_manual_confirm_keeps_provenance_while_rename_clears_and_undo_restores(self, monkeypatch):
        event_confirm = "evt-prov-confirm"
        event_rename = "evt-prov-rename"
        now = serialize_storage_datetime(utc_naive_now() - timedelta(minutes=10))

        async with get_db() as db:
            for event_id in (event_confirm, event_rename):
                await db.execute("DELETE FROM classification_feedback WHERE frigate_event = ?", (event_id,))
                await db.execute("DELETE FROM detections WHERE frigate_event = ?", (event_id,))
                await db.execute(
                    """
                    INSERT INTO detections (
                        detection_time, detection_index, score, display_name, category_name,
                        scientific_name, common_name, taxa_id, frigate_event, camera_name,
                        model_artifact_id, model_output_index, classification_model_id, manual_tagged
                    ) VALUES (
                        ?, 18, 0.88, 'European Robin', 'Erithacus rubecula',
                        'Erithacus rubecula', 'European Robin', 12716, ?, 'feeder',
                        5, 18, 'bioclip25_inat9025', 0
                    )
                    """,
                    (now, event_id),
                )
            await db.commit()

        # Confirming the same species preserves model provenance.
        async with get_db() as db:
            repo = DetectionRepository(db)
            await repo.apply_manual_species_tag(
                frigate_event=event_confirm,
                display_name="European Robin",
                category_name="Erithacus rubecula",
                scientific_name="Erithacus rubecula",
                common_name="European Robin",
                taxa_id=12716,
                audio_confirmed=False,
                audio_species=None,
                audio_score=None,
            )
            kept = await repo.get_by_frigate_event(event_confirm)
            assert kept is not None
            assert kept.classification_model_id == "bioclip25_inat9025"
            assert kept.model_artifact_id == 5
            assert kept.model_output_index == 18

        # Renaming to a different species via API clears provenance, and Undo restores it.
        owner_headers = {"Authorization": f"Bearer {create_access_token('owner')}"}
        transport = httpx.ASGITransport(app=app)
        with (
            patch("app.routers.events.broadcaster.broadcast", new=AsyncMock()),
            patch(
                "app.routers.events.taxonomy_service.get_names",
                new=AsyncMock(
                    return_value={
                        "scientific_name": "Passer montanus",
                        "common_name": "Eurasian Tree Sparrow",
                        "taxa_id": 13858,
                    }
                ),
            ),
            patch(
                "app.routers.events.audio_service.correlate_species",
                new=AsyncMock(return_value=(False, None, None)),
            ),
        ):
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                rename_resp = await client.patch(
                    f"/api/events/{event_rename}",
                    json={"display_name": "Passer montanus"},
                    headers=owner_headers,
                )
                assert rename_resp.status_code == 200
                undo_token = rename_resp.json()["undo_token"]
                assert undo_token

                async with get_db() as db:
                    repo = DetectionRepository(db)
                    renamed = await repo.get_by_frigate_event(event_rename)
                    assert renamed is not None
                    assert renamed.classification_model_id is None
                    assert renamed.model_artifact_id is None
                    assert renamed.model_output_index is None

                undo_resp = await client.post(
                    f"/api/events/{event_rename}/undo-decision",
                    json={"undo_token": undo_token},
                    headers=owner_headers,
                )
                assert undo_resp.status_code == 200

                async with get_db() as db:
                    repo = DetectionRepository(db)
                    restored = await repo.get_by_frigate_event(event_rename)
                    assert restored is not None
                    assert restored.classification_model_id == "bioclip25_inat9025"
                    assert restored.model_artifact_id == 5
                    assert restored.model_output_index == 18

    @pytest.mark.asyncio
    async def test_manual_tag_with_secondary_model_id_records_provenance_and_undo_restores(self):
        event_id = "evt-prov-second-opinion"
        now = serialize_storage_datetime(utc_naive_now() - timedelta(minutes=8))

        async with get_db() as db:
            await db.execute("DELETE FROM classification_feedback WHERE frigate_event = ?", (event_id,))
            await db.execute("DELETE FROM detections WHERE frigate_event = ?", (event_id,))
            await db.execute(
                """
                INSERT INTO detections (
                    detection_time, detection_index, score, display_name, category_name,
                    scientific_name, common_name, taxa_id, frigate_event, camera_name,
                    model_artifact_id, model_output_index, classification_model_id, manual_tagged
                ) VALUES (
                    ?, 18, 0.72, 'European Robin', 'Erithacus rubecula',
                    'Erithacus rubecula', 'European Robin', 12716, ?, 'feeder',
                    5, 18, 'mobilenet_v2_birds', 0
                )
                """,
                (now, event_id),
            )
            await db.commit()

        owner_headers = {"Authorization": f"Bearer {create_access_token('owner')}"}
        transport = httpx.ASGITransport(app=app)
        broadcast_mock = AsyncMock()
        with (
            patch("app.routers.events.broadcaster.broadcast", new=broadcast_mock),
            patch(
                "app.routers.events.taxonomy_service.get_names",
                new=AsyncMock(
                    return_value={
                        "scientific_name": "Passer montanus",
                        "common_name": "Eurasian Tree Sparrow",
                        "taxa_id": 13858,
                    }
                ),
            ),
            patch(
                "app.routers.events.audio_service.correlate_species",
                new=AsyncMock(return_value=(False, None, None)),
            ),
        ):
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                patch_resp = await client.patch(
                    f"/api/events/{event_id}",
                    json={
                        "display_name": "Passer montanus",
                        "model_id": "convnext_large_inat21",
                    },
                    headers=owner_headers,
                )
                assert patch_resp.status_code == 200
                body = patch_resp.json()
                assert body["status"] == "updated"
                assert body["manual_tagged"] is True
                assert body["model_id"] == "convnext_large_inat21"
                assert body["model_name"] is not None
                assert body["model_artifact_id"] is None
                assert body["model_output_index"] is None
                undo_token = body["undo_token"]
                assert undo_token

                # SSE broadcast carries the secondary model provenance too.
                assert broadcast_mock.await_count >= 1
                broadcast_data = broadcast_mock.await_args_list[-1].args[0]["data"]
                assert broadcast_data["model_id"] == "convnext_large_inat21"
                assert broadcast_data["model_name"] == body["model_name"]

                # Persisted detection row and GET /api/events expose the secondary model.
                async with get_db() as db:
                    updated = await DetectionRepository(db).get_by_frigate_event(event_id)
                    assert updated is not None
                    assert updated.classification_model_id == "convnext_large_inat21"
                    assert updated.model_artifact_id is None
                    assert updated.model_output_index is None

                events_resp = await client.get(f"/api/events?event_id={event_id}", headers=owner_headers)
                assert events_resp.status_code == 200
                assert events_resp.json()[0]["model_id"] == "convnext_large_inat21"
                assert events_resp.json()[0]["model_name"] == body["model_name"]

                # Undo restores the original model provenance cleanly.
                undo_resp = await client.post(
                    f"/api/events/{event_id}/undo-decision",
                    json={"undo_token": undo_token},
                    headers=owner_headers,
                )
                assert undo_resp.status_code == 200
                async with get_db() as db:
                    restored = await DetectionRepository(db).get_by_frigate_event(event_id)
                    assert restored is not None
                    assert restored.classification_model_id == "mobilenet_v2_birds"
                    assert restored.model_artifact_id == 5
                    assert restored.model_output_index == 18

                # Setting Unknown Bird never attributes a passed model_id.
                unknown_resp = await client.patch(
                    f"/api/events/{event_id}",
                    json={"display_name": "Unknown Bird", "model_id": "convnext_large_inat21"},
                    headers=owner_headers,
                )
                assert unknown_resp.status_code == 200
                assert unknown_resp.json()["model_id"] is None
                assert unknown_resp.json()["model_name"] is None


@pytest.mark.asyncio
async def test_detection_service_persists_model_id_and_skips_fallbacks(monkeypatch):
    from app.services import detection_service as module

    created: list[Detection] = []

    class FakeRepo:
        def __init__(self, _db):
            pass

        async def lock_for_write(self):
            return None

        async def get_by_frigate_event(self, _event_id):
            return None

        async def upsert_if_higher_score(self, detection: Detection, **_kwargs):
            created.append(detection)
            return True, True

        async def sync_daily_rollup_for_date(self, _date):
            return None

    class FakeDbCtx:
        async def __aenter__(self):
            db = MagicMock()
            db.commit = AsyncMock()
            return db

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(module, "get_db", lambda: FakeDbCtx())
    monkeypatch.setattr(module, "DetectionRepository", FakeRepo)
    monkeypatch.setattr(module.broadcaster, "broadcast", AsyncMock())
    monkeypatch.setattr(module.taxonomy_service, "get_names", AsyncMock(return_value={}))
    monkeypatch.setattr(
        "app.services.audio.audio_service.audio_service.correlate_species", AsyncMock(return_value=(False, None, None))
    )
    monkeypatch.setattr(
        module.species_catalog_resolver, "model_id_for_artifact_id", lambda aid: "small_birds/eu" if aid == 9 else None
    )
    monkeypatch.setattr(
        module,
        "_catalog_shadow_resolution",
        AsyncMock(
            return_value=ShadowResolution(verdict="agree", species_id=101, model_artifact_id=9, model_output_index=3)
        ),
    )

    service = DetectionService(classifier=MagicMock())
    monkeypatch.setattr(service, "is_known_nonbird", AsyncMock(return_value=False))
    monkeypatch.setattr(service, "_is_blocked_with_taxonomy", AsyncMock(return_value=False))

    # 1) Registered classifier result uses catalogue registry_id.
    await service.save_detection(
        frigate_event="evt-svc-registered",
        camera="feeder",
        start_time=datetime(2026, 12, 1, 9, 0, 0).timestamp(),
        classification={"label": "Cyanistes caeruleus", "score": 0.91, "index": 3, "model_id": "fallback_id"},
    )
    assert created[-1].classification_model_id == "small_birds/eu"
    assert created[-1].model_artifact_id == 9
    assert created[-1].model_output_index == 3

    # 2) Unregistered classifier result falls back to classification["model_id"].
    monkeypatch.setattr(
        module,
        "_catalog_shadow_resolution",
        AsyncMock(return_value=ShadowResolution(verdict="unavailable")),
    )
    await service.save_detection(
        frigate_event="evt-svc-unregistered",
        camera="feeder",
        start_time=datetime(2026, 12, 1, 9, 1, 0).timestamp(),
        classification={"label": "Erithacus rubecula", "score": 0.87, "index": 5, "model_id": "custom_local_model"},
    )
    assert created[-1].classification_model_id == "custom_local_model"

    # 3) Frigate fallback and audio fallback must never claim a classifier model.
    for source in ("frigate_fallback", "audio_fallback"):
        await service.save_detection(
            frigate_event=f"evt-svc-{source}",
            camera="feeder",
            start_time=datetime(2026, 12, 1, 9, 2, 0).timestamp(),
            classification={
                "label": "Erithacus rubecula",
                "score": 0.75,
                "index": -1,
                "source": source,
                "model_id": "should_not_persist",
            },
        )
        assert created[-1].classification_model_id is None
        assert created[-1].model_artifact_id is None
        assert created[-1].model_output_index is None


@pytest.mark.asyncio
async def test_apply_video_result_updates_classification_model_id_on_override(monkeypatch):
    from app.services import detection_service as module

    primary_updates: list[dict] = []

    class FakeRepo:
        def __init__(self, _db):
            pass

        async def get_by_frigate_event(self, _event_id):
            existing = MagicMock(spec=Detection)
            existing.score = 0.55
            existing.display_name = "Unknown Bird"
            existing.category_name = "Unknown Bird"
            existing.scientific_name = None
            existing.common_name = None
            existing.taxa_id = None
            existing.species_id = None
            existing.model_artifact_id = None
            existing.model_output_index = None
            existing.classification_model_id = "mobilenet_v2_birds"
            existing.detection_time = datetime(2026, 12, 1, 9, 0, 0)
            existing.camera_name = "feeder"
            existing.is_hidden = False
            existing.is_favorite = False
            existing.manual_tagged = False
            existing.audio_species = None
            existing.audio_score = None
            existing.audio_confirmed = False
            existing.video_classification_label = None
            existing.video_classification_score = None
            existing.video_classification_status = "processing"
            existing.video_classification_model_id = None
            existing.video_classification_model_name = None
            existing.frigate_score = 0.8
            existing.sub_label = None
            existing.temperature = None
            existing.weather_condition = None
            existing.weather_cloud_cover = None
            existing.weather_wind_speed = None
            existing.weather_wind_direction = None
            existing.weather_precipitation = None
            existing.weather_rain = None
            existing.weather_snowfall = None
            existing.illuminance_lux = None
            existing.reading_agreement = None
            existing.video_result_blocked = False
            existing.classification_input = None
            return existing

        async def update_video_classification(self, **_kwargs):
            return None

        async def update_primary_classification(self, **kwargs):
            primary_updates.append(kwargs)
            return True

        async def has_unchanged_initial_label_from(self, *_args, **_kwargs):
            return False

        async def record_reading_agreement(self, *_args, **_kwargs):
            return None

        async def sync_daily_rollup_for_date(self, _date):
            return None

    class FakeDbCtx:
        async def __aenter__(self):
            db = MagicMock()
            db.commit = AsyncMock()
            return db

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(module, "get_db", lambda: FakeDbCtx())
    monkeypatch.setattr(module, "DetectionRepository", FakeRepo)
    monkeypatch.setattr(module.broadcaster, "broadcast", AsyncMock())
    monkeypatch.setattr(
        module.taxonomy_service,
        "get_names",
        AsyncMock(
            return_value={
                "scientific_name": "Erithacus rubecula",
                "common_name": "European Robin",
                "taxa_id": 12716,
            }
        ),
    )
    monkeypatch.setattr(
        "app.services.audio.audio_service.audio_service.correlate_species", AsyncMock(return_value=(False, None, None))
    )
    monkeypatch.setattr(
        module.species_catalog_resolver,
        "model_id_for_artifact_id",
        lambda aid: "bioclip25_inat9025" if aid == 11 else None,
    )
    monkeypatch.setattr(
        module,
        "_catalog_identity_for_refinement",
        AsyncMock(
            return_value=ShadowResolution(verdict="agree", species_id=42, model_artifact_id=11, model_output_index=88)
        ),
    )

    service = DetectionService(classifier=MagicMock())
    monkeypatch.setattr(service, "is_known_nonbird", AsyncMock(return_value=False))
    monkeypatch.setattr(service, "_is_blocked_with_taxonomy", AsyncMock(return_value=False))

    await service.apply_video_result(
        frigate_event="evt-video-override",
        video_label="Erithacus rubecula",
        video_score=0.93,
        video_index=88,
        video_model_id="bioclip25_inat9025",
    )
    assert len(primary_updates) == 1
    assert primary_updates[0]["classification_model_id"] == "bioclip25_inat9025"
    assert primary_updates[0]["model_artifact_id"] == 11
    assert primary_updates[0]["model_output_index"] == 88
