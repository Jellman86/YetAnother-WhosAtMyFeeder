"""End-to-end invariants for always-hold-for-review species (#1389)."""

from datetime import timedelta, timezone
from pathlib import Path
import os
import sqlite3
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import pytest_asyncio

from app.config import settings
from app.config_models import BlockedSpeciesEntry
from app.database import get_db
from app.main import app
from app.repositories.detection_repository import DetectionRepository
from app.repositories.ebird_repository import EbirdRepository
from app.repositories.species_repository import MOST_DETECTED_LABELS_SQL, SpeciesRepository
from app.services.detection_service import DetectionService
from app.services.notification_orchestrator import NotificationOrchestrator
from app.utils.api_datetime import serialize_storage_datetime, utc_naive_now

PINE_SISKIN = BlockedSpeciesEntry(scientific_name="Spinus pinus", common_name="Pine Siskin", taxa_id=145310)
HOUSE_FINCH = BlockedSpeciesEntry(scientific_name="Haemorhous mexicanus", common_name="House Finch", taxa_id=558425)


@pytest_asyncio.fixture
async def clean_env(history_pool, monkeypatch):
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    monkeypatch.setattr(settings.classification, "threshold", 0.7)
    monkeypatch.setattr(settings.classification, "min_confidence", 0.4)
    monkeypatch.setattr(settings.classification, "blocked_labels", [])
    monkeypatch.setattr(settings.classification, "blocked_species", [])
    monkeypatch.setattr(settings.classification, "held_species", [])
    monkeypatch.setattr(settings.classification, "notify_on_held_species", False)
    monkeypatch.setattr(settings.classification, "display_common_names", True)
    monkeypatch.setattr(settings.classification, "range_filter_enabled", False)
    monkeypatch.setattr(settings.birdweather, "enabled", False)
    monkeypatch.setattr("app.services.held_captures.frigate_client.set_sublabel", AsyncMock(return_value=True))

    from app.routers import events

    monkeypatch.setattr(events, "batch_check_clips", AsyncMock(return_value={}))
    monkeypatch.setattr(events, "_get_active_model_id_for_feedback", lambda: "test-model")

    async def clear() -> None:
        async with get_db() as db:
            for table in (
                "classification_feedback",
                "detection_species_choices",
                "detection_species_rejections",
                "detection_favorites",
                "detections",
                "species_daily_totals",
                "daily_totals_days",
                "lost_captures",
                "taxonomy_cache",
            ):
                await db.execute(f"DELETE FROM {table}")
            await db.commit()

    await clear()
    async with get_db() as db:
        await db.executemany(
            "INSERT INTO taxonomy_cache (scientific_name, common_name, taxa_id, is_not_found) VALUES (?, ?, ?, 0)",
            [
                ("Spinus pinus", "Pine Siskin", 145310),
                ("Haemorhous mexicanus", "House Finch", 558425),
            ],
        )
        await db.commit()
    yield
    await clear()


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def _taxonomy_lookup(label: str, **_kwargs):
    normalized = (label or "").strip().casefold()
    if normalized in {"pine siskin", "spinus pinus", "carduelis pinus"}:
        return {"scientific_name": "Spinus pinus", "common_name": "Pine Siskin", "taxa_id": 145310}
    if normalized in {"house finch", "haemorhous mexicanus"}:
        return {"scientific_name": "Haemorhous mexicanus", "common_name": "House Finch", "taxa_id": 558425}
    return {}


@pytest.mark.asyncio
async def test_held_species_detection_stays_out_of_published_surfaces_and_queues_individually(clean_env, monkeypatch):
    monkeypatch.setattr(settings.classification, "held_species", [PINE_SISKIN])
    monkeypatch.setattr(settings.birdweather, "enabled", True)
    monkeypatch.setattr(settings.birdweather, "station_token", "token")

    now = utc_naive_now()
    # Seed an already-confirmed Pine Siskin and an established House Finch so Pine Siskin is NOT a new species.
    async with get_db() as db:
        await db.executemany(
            """
            INSERT INTO detections (
                frigate_event, camera_name, detection_time, detection_index, score,
                display_name, category_name, scientific_name, common_name, taxa_id,
                is_hidden, manual_tagged, held_for_review
            )
            VALUES (?, 'feeder', ?, 1, 0.92, ?, ?, ?, ?, ?, 0, ?, 0)
            """,
            [
                (
                    "confirmed-siskin",
                    serialize_storage_datetime(now - timedelta(days=5)),
                    "Pine Siskin",
                    "Spinus pinus",
                    "Spinus pinus",
                    "Pine Siskin",
                    145310,
                    1,
                ),
                (
                    "regular-finch",
                    serialize_storage_datetime(now - timedelta(days=20)),
                    "House Finch",
                    "Haemorhous mexicanus",
                    "Haemorhous mexicanus",
                    "House Finch",
                    558425,
                    1,
                ),
            ],
        )
        await db.commit()

    service = DetectionService(MagicMock())
    birdweather_report = AsyncMock()
    broadcast = AsyncMock()
    service.broadcaster = SimpleNamespace(broadcast=broadcast)

    with (
        patch("app.services.detection_service.taxonomy_service.get_names", side_effect=_taxonomy_lookup),
        patch("app.services.detection_service.birdweather_service.report_detection", new=birdweather_report),
    ):
        # One recent held Pine Siskin and one older than 24h (must never be orphaned!)
        changed_1, inserted_1 = await service.save_detection(
            frigate_event="held-siskin-1",
            camera="feeder",
            start_time=(now - timedelta(hours=1)).replace(tzinfo=timezone.utc).timestamp(),
            classification={"label": "Pine Siskin", "score": 0.94, "index": 1},
        )
        changed_2, inserted_2 = await service.save_detection(
            frigate_event="held-siskin-old",
            camera="feeder",
            start_time=(now - timedelta(hours=48)).replace(tzinfo=timezone.utc).timestamp(),
            classification={"label": "Spinus pinus", "score": 0.91, "index": 1},
        )
        # Normal House Finch must publish immediately.
        changed_3, inserted_3 = await service.save_detection(
            frigate_event="published-finch-1",
            camera="feeder",
            start_time=(now - timedelta(minutes=30)).replace(tzinfo=timezone.utc).timestamp(),
            classification={"label": "House Finch", "score": 0.95, "index": 2},
        )

    assert (changed_1, inserted_1) == (True, True)
    assert (changed_2, inserted_2) == (True, True)
    assert (changed_3, inserted_3) == (True, True)
    # Only the published House Finch is reported to BirdWeather, never the held Pine Siskins.
    assert birdweather_report.await_count == 1
    assert birdweather_report.await_args.kwargs["scientific_name"] == "Haemorhous mexicanus"

    async with _client() as client:
        # Published feed, count, visits, and daily summary exclude held captures.
        events_res = await client.get("/api/events")
        assert events_res.status_code == 200
        listed_ids = {item["frigate_event"] for item in events_res.json()}
        assert "published-finch-1" in listed_ids
        assert "held-siskin-1" not in listed_ids
        assert "held-siskin-old" not in listed_ids

        count_res = await client.get("/api/events/count")
        assert count_res.json()["count"] == 3  # confirmed-siskin, regular-finch, published-finch-1

        visits_res = await client.get("/api/visits")
        assert visits_res.status_code == 200
        visit_event_ids = {visit["representative"]["frigate_event"] for visit in visits_res.json()["visits"]}
        assert "held-siskin-1" not in visit_event_ids
        assert "held-siskin-old" not in visit_event_ids

        # Hidden list MUST NOT include held captures.
        hidden_res = await client.get("/api/events?only_hidden=true")
        assert hidden_res.json() == []
        assert (await client.get("/api/events/hidden-count")).json()["hidden_count"] == 0

        # Daily summary excludes held captures from published totals/species, includes them in owner unresolved_count.
        summary_res = await client.get("/api/stats/daily-summary?window=rolling")
        summary = summary_res.json()
        assert summary["total_count"] == 1
        assert summary["visit_count"] == 1
        assert summary["species_count"] == 1
        assert [sp["species"] for sp in summary["top_species"]] == ["House Finch"]
        assert summary["unresolved_count"] == 2

        # Species stats for Pine Siskin only count the confirmed sighting, not the two held ones.
        siskin_stats = (await client.get("/api/species/Pine%20Siskin/stats")).json()
        assert siskin_stats["total_sightings"] == 1

        # Needs your call lists BOTH held captures individually with reason="always_review", oldest first.
        queue_res = await client.get("/api/events/review-queue")
        queue = queue_res.json()
        assert queue["total"] == 2
        assert queue["unresolved_count"] == 2
        assert queue["additional_new_species_count"] == 0
        assert [(item["event"]["frigate_event"], item["reason"]) for item in queue["items"]] == [
            ("held-siskin-old", "always_review"),
            ("held-siskin-1", "always_review"),
        ]
        assert queue["items"][0]["event"]["held_for_review"] is True

        # Owner can still open a held record directly by frigate_event (for Open full record / notification links).
        direct_res = await client.get("/api/events?event_id=held-siskin-1&limit=1&fields=detail")
        assert [item["frigate_event"] for item in direct_res.json()] == ["held-siskin-1"]
        assert direct_res.json()[0]["held_for_review"] is True

    # eBird export and species picker ranking exclude held detections too.
    async with get_db() as db:
        ebird_rows = [row async for row in EbirdRepository(db).iter_export_rows(start=None, end_exclusive=None)]
        assert len(ebird_rows) == 3
        ranked = await SpeciesRepository(db).most_detected_labels()
        assert ranked[0] == "House Finch"
        async with db.execute("EXPLAIN QUERY PLAN " + MOST_DETECTED_LABELS_SQL) as cursor:
            plan = [str(row[3]) for row in await cursor.fetchall()]
        assert "COVERING INDEX idx_detections_visible_species_time" in plan[0]

    # Guest views must NEVER see held captures anywhere (not even by frigate_event or in unresolved_count).
    monkeypatch.setattr(settings.auth, "enabled", True)
    monkeypatch.setattr(settings.auth, "password_hash", "not-a-real-hash")
    monkeypatch.setattr(settings.public_access, "enabled", True)
    monkeypatch.setattr(settings.public_access, "show_historical_days", 30)
    monkeypatch.setattr(settings.public_access, "historical_days_mode", "custom")

    async with _client() as client:
        guest_direct = await client.get("/api/events?event_id=held-siskin-1&limit=1")
        assert guest_direct.status_code == 200
        assert guest_direct.json() == []

        guest_summary = (await client.get("/api/stats/daily-summary?window=rolling")).json()
        assert guest_summary["total_count"] == 1
        assert guest_summary["unresolved_count"] == 0

        guest_snapshot = await client.get("/api/frigate/held-siskin-1/snapshot.jpg")
        assert guest_snapshot.status_code == 404


@pytest.mark.asyncio
async def test_held_capture_confirm_reassign_hide_block_and_undo_round_trips(clean_env, monkeypatch):
    monkeypatch.setattr(settings.classification, "held_species", [PINE_SISKIN])
    now = utc_naive_now()

    async with get_db() as db:
        for idx, event_id in enumerate(("held-confirm", "held-reassign", "held-hide", "held-block", "held-defer")):
            await db.execute(
                """
                INSERT INTO detections (
                    frigate_event, camera_name, detection_time, detection_index, score,
                    display_name, category_name, scientific_name, common_name, taxa_id,
                    is_hidden, manual_tagged, held_for_review
                )
                VALUES (?, 'feeder', ?, 1, 0.91, 'Pine Siskin', 'Spinus pinus', 'Spinus pinus', 'Pine Siskin', 145310, 0, 0, 1)
                """,
                (event_id, serialize_storage_datetime(now - timedelta(hours=30 - idx))),
            )
        await db.commit()

    with (
        patch("app.routers.events.broadcaster.broadcast", new=AsyncMock()),
        patch("app.routers.events.taxonomy_service.get_names", side_effect=_taxonomy_lookup),
        patch("app.routers.events.audio_service.correlate_species", new=AsyncMock(return_value=(False, None, None))),
    ):
        async with _client() as client:
            # 1. Confirm held Pine Siskin -> publishes, then Undo -> re-holds!
            confirm_res = await client.patch(
                "/api/events/held-confirm",
                json={"display_name": "Pine Siskin", "expected_category_name": "Spinus pinus"},
            )
            assert confirm_res.status_code == 200
            confirm_token = confirm_res.json()["undo_token"]
            assert confirm_token
            published_ids = {item["frigate_event"] for item in (await client.get("/api/events")).json()}
            assert "held-confirm" in published_ids

            undo_confirm = await client.post(
                "/api/events/held-confirm/undo-decision", json={"undo_token": confirm_token}
            )
            assert undo_confirm.status_code == 200
            assert undo_confirm.json()["held_for_review"] is True
            assert undo_confirm.json()["manual_tagged"] is False
            published_ids = {item["frigate_event"] for item in (await client.get("/api/events")).json()}
            assert "held-confirm" not in published_ids

            # 2. Reassign held Pine Siskin to House Finch -> publishes as House Finch, then Undo -> re-holds as Pine Siskin!
            reassign_res = await client.patch(
                "/api/events/held-reassign",
                json={"display_name": "House Finch", "expected_category_name": "Spinus pinus"},
            )
            assert reassign_res.status_code == 200
            reassign_token = reassign_res.json()["undo_token"]
            assert reassign_token
            published = {item["frigate_event"]: item for item in (await client.get("/api/events")).json()}
            assert published["held-reassign"]["display_name"] == "House Finch"
            assert published["held-reassign"]["held_for_review"] is False

            undo_reassign = await client.post(
                "/api/events/held-reassign/undo-decision", json={"undo_token": reassign_token}
            )
            assert undo_reassign.status_code == 200
            assert undo_reassign.json()["display_name"] == "Pine Siskin"
            assert undo_reassign.json()["held_for_review"] is True

            # 3. Hide held capture -> hidden & not held, then Undo -> unhidden & held again!
            hide_res = await client.post("/api/events/held-hide/hide", json={"hidden": True})
            assert hide_res.status_code == 200
            hide_token = hide_res.json()["undo_token"]
            assert hide_token
            assert (await client.get("/api/events/hidden-count")).json()["hidden_count"] == 1

            undo_hide = await client.post("/api/events/held-hide/undo-decision", json={"undo_token": hide_token})
            assert undo_hide.status_code == 200
            assert undo_hide.json()["is_hidden"] is False
            assert undo_hide.json()["held_for_review"] is True

            # 4. Block species on held capture -> Unknown Bird & held cleared, Undo -> restored as held Pine Siskin!
            block_res = await client.post(
                "/api/events/held-block/block-species", json={"expected_category_name": "Spinus pinus"}
            )
            assert block_res.status_code == 200
            block_token = block_res.json()["undo_token"]
            assert block_token
            assert block_res.json()["held_for_review"] is False

            undo_block = await client.post("/api/events/held-block/undo-decision", json={"undo_token": block_token})
            assert undo_block.status_code == 200
            assert undo_block.json()["held_for_review"] is True
            assert undo_block.json()["display_name"] == "Pine Siskin"

            # 5. Defer ("Skip for now") works on held captures even older than 24h!
            defer_res = await client.post("/api/events/held-defer/defer-review")
            assert defer_res.status_code == 200
            assert defer_res.json()["deferred"] is True


@pytest.mark.asyncio
async def test_video_reclassification_holds_unholds_and_never_reholds_owner_confirmed(clean_env, monkeypatch):
    monkeypatch.setattr(settings.classification, "held_species", [PINE_SISKIN])
    now = utc_naive_now()

    async with get_db() as db:
        await db.executemany(
            """
            INSERT INTO detections (
                frigate_event, camera_name, detection_time, detection_index, score,
                display_name, category_name, scientific_name, common_name, taxa_id,
                is_hidden, manual_tagged, held_for_review
            )
            VALUES (?, 'feeder', ?, 1, 0.80, ?, ?, ?, ?, ?, 0, ?, ?)
            """,
            [
                # Non-held capture that video upgrades to held Pine Siskin
                (
                    "video-into-held",
                    serialize_storage_datetime(now - timedelta(minutes=20)),
                    "House Finch",
                    "Haemorhous mexicanus",
                    "Haemorhous mexicanus",
                    "House Finch",
                    558425,
                    0,
                    0,
                ),
                # Held capture that video upgrades to non-held House Finch
                (
                    "video-out-of-held",
                    serialize_storage_datetime(now - timedelta(minutes=15)),
                    "Pine Siskin",
                    "Spinus pinus",
                    "Spinus pinus",
                    "Pine Siskin",
                    145310,
                    0,
                    1,
                ),
                # Owner-confirmed Pine Siskin: must NEVER be re-held by video
                (
                    "owner-confirmed-siskin",
                    serialize_storage_datetime(now - timedelta(minutes=10)),
                    "Pine Siskin",
                    "Spinus pinus",
                    "Spinus pinus",
                    "Pine Siskin",
                    145310,
                    1,
                    0,
                ),
            ],
        )
        await db.commit()

    service = DetectionService(MagicMock())
    broadcast = AsyncMock()
    service.broadcaster = SimpleNamespace(broadcast=broadcast)

    with (
        patch("app.services.detection_service.taxonomy_service.get_names", side_effect=_taxonomy_lookup),
        patch(
            "app.services.audio.audio_service.audio_service.correlate_species",
            new=AsyncMock(return_value=(False, None, None)),
        ),
    ):
        await service.apply_video_result("video-into-held", "Pine Siskin", 0.95, 1)
        await service.apply_video_result("video-out-of-held", "House Finch", 0.95, 2)
        await service.apply_video_result("owner-confirmed-siskin", "Pine Siskin", 0.98, 1, manual_tagged=False)
        await service.apply_video_result("owner-confirmed-siskin", "Pine Siskin", 0.99, 1, manual_tagged=True)

    async with get_db() as db:
        repo = DetectionRepository(db)
        into_held = await repo.get_by_frigate_event("video-into-held")
        out_of_held = await repo.get_by_frigate_event("video-out-of-held")
        owner_confirmed = await repo.get_by_frigate_event("owner-confirmed-siskin")

    assert into_held is not None and into_held.held_for_review is True
    assert out_of_held is not None and out_of_held.held_for_review is False
    assert (
        owner_confirmed is not None
        and owner_confirmed.manual_tagged is True
        and owner_confirmed.held_for_review is False
    )


@pytest.mark.asyncio
async def test_notification_orchestrator_respects_notify_on_held_species_setting(clean_env, monkeypatch):
    monkeypatch.setattr(settings.classification, "held_species", [PINE_SISKIN])
    monkeypatch.setattr(settings.notifications, "mode", "standard")
    monkeypatch.setattr(settings.notifications, "delay_until_video", False)
    monkeypatch.setattr(settings.classification, "auto_video_classification", False)

    now = utc_naive_now()
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO detections (
                frigate_event, camera_name, detection_time, detection_index, score,
                display_name, category_name, scientific_name, common_name, taxa_id,
                is_hidden, manual_tagged, held_for_review
            )
            VALUES ('held-notify-1', 'feeder', ?, 1, 0.93, 'Pine Siskin', 'Spinus pinus', 'Spinus pinus', 'Pine Siskin', 145310, 0, 0, 1)
            """,
            (serialize_storage_datetime(now),),
        )
        await db.commit()

    orchestrator = NotificationOrchestrator()
    event = SimpleNamespace(
        frigate_event="held-notify-1",
        camera="feeder",
        detection_dt=now.replace(tzinfo=timezone.utc),
        type="new",
        weather_condition=None,
    )
    classification = {
        "label": "Pine Siskin",
        "score": 0.93,
        "audio_confirmed": False,
        "audio_species": None,
    }

    with patch.object(orchestrator, "_send_and_mark_notified", new=AsyncMock()) as send_mock:
        monkeypatch.setattr(settings.classification, "notify_on_held_species", False)
        await orchestrator.handle_notifications(event, classification, None, changed=True, was_inserted=True)
        assert send_mock.await_count == 0

        monkeypatch.setattr(settings.classification, "notify_on_held_species", True)
        await orchestrator.handle_notifications(event, classification, None, changed=True, was_inserted=True)
        assert send_mock.await_count == 1


@pytest.mark.asyncio
async def test_notify_after_video_rechecks_final_held_state(clean_env, monkeypatch):
    monkeypatch.setattr(settings.classification, "held_species", [PINE_SISKIN])
    monkeypatch.setattr(settings.classification, "threshold", 0.7)
    now = utc_naive_now()

    async with get_db() as db:
        await db.executemany(
            """
            INSERT INTO detections (
                frigate_event, camera_name, detection_time, detection_index, score,
                display_name, category_name, scientific_name, common_name, taxa_id,
                is_hidden, manual_tagged, held_for_review, video_classification_status
            )
            VALUES (?, 'feeder', ?, 1, 0.92, ?, ?, ?, ?, ?, 0, 0, ?, 'completed')
            """,
            [
                (
                    "vid-still-held",
                    serialize_storage_datetime(now),
                    "Pine Siskin",
                    "Spinus pinus",
                    "Spinus pinus",
                    "Pine Siskin",
                    145310,
                    1,
                ),
                (
                    "vid-unheld",
                    serialize_storage_datetime(now),
                    "House Finch",
                    "Haemorhous mexicanus",
                    "Haemorhous mexicanus",
                    "House Finch",
                    558425,
                    0,
                ),
            ],
        )
        await db.commit()

    orchestrator = NotificationOrchestrator()
    classification = {"label": "Pine Siskin", "score": 0.92, "audio_confirmed": False, "audio_species": None}

    with (
        patch.object(orchestrator, "_send_notification", new=AsyncMock(return_value=True)) as send_mock,
        patch.object(orchestrator, "_mark_notified", new=AsyncMock()),
    ):
        monkeypatch.setattr(settings.classification, "notify_on_held_species", False)
        held_evt = SimpleNamespace(
            frigate_event="vid-still-held",
            camera="feeder",
            detection_dt=now.replace(tzinfo=timezone.utc),
            type="new",
            weather_condition=None,
        )
        await orchestrator._notify_after_video(held_evt, classification, False, None)
        assert send_mock.await_count == 0

        # Video reclassified a held Pine Siskin snapshot into a non-held House Finch -> notifies!
        unheld_evt = SimpleNamespace(
            frigate_event="vid-unheld",
            camera="feeder",
            detection_dt=now.replace(tzinfo=timezone.utc),
            type="new",
            weather_condition=None,
        )
        await orchestrator._notify_after_video(unheld_evt, classification, False, None)
        assert send_mock.await_count == 1
        assert send_mock.await_args.kwargs["label"] == "Haemorhous mexicanus"

        # With notify_on_held_species=True, the still-held capture also notifies!
        monkeypatch.setattr(settings.classification, "notify_on_held_species", True)
        await orchestrator._notify_after_video(held_evt, classification, False, None)
        assert send_mock.await_count == 2
        assert send_mock.await_args.kwargs["label"] == "Spinus pinus"


@pytest.mark.asyncio
async def test_settings_api_persists_held_species_with_optimistic_base_and_notify_flag(clean_env, monkeypatch):
    monkeypatch.setattr(type(settings), "save", AsyncMock())

    with patch("app.services.broadcaster.broadcaster.broadcast", new=AsyncMock()):
        async with _client() as client:
            res = await client.post(
                "/api/settings",
                json={
                    "held_species": [PINE_SISKIN.model_dump()],
                    "held_species_base": [],
                    "notify_on_held_species": True,
                },
            )
            assert res.status_code == 200, res.text
            body = (await client.get("/api/settings")).json()
            assert body["held_species"] == [PINE_SISKIN.model_dump()]
            assert body["notify_on_held_species"] is True

            # Concurrent save with stale base adds House Finch without dropping Pine Siskin!
            res2 = await client.post(
                "/api/settings",
                json={
                    "held_species": [HOUSE_FINCH.model_dump()],
                    "held_species_base": [],
                },
            )
            assert res2.status_code == 200, res2.text
            body = (await client.get("/api/settings")).json()
            assert body["held_species"] == [PINE_SISKIN.model_dump(), HOUSE_FINCH.model_dump()]
            assert body["notify_on_held_species"] is True


def test_held_for_review_migration_upgrade_downgrade_reupgrade_and_trigger(tmp_path: Path):
    backend = Path(__file__).resolve().parents[1]
    db_path = tmp_path / "held_migration.db"
    env = {**os.environ, "DB_PATH": str(db_path)}

    def alembic(*args: str) -> None:
        result = subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr

    alembic("upgrade", "f4a9c2e8b1d0")
    with sqlite3.connect(db_path) as db:
        before_schema = db.execute("SELECT type, name, sql FROM sqlite_master ORDER BY type, name").fetchall()
        db.execute(
            """INSERT INTO detections(detection_time, detection_index, score, display_name, category_name,
               frigate_event, camera_name, manual_tagged, is_hidden)
               VALUES ('2026-12-01 08:00:00', 0, 0.9, 'Robin', 'Robin', 'pre-existing', 'feeder', 0, 0)"""
        )
        db.commit()

    alembic("upgrade", "head")
    with sqlite3.connect(db_path) as db:
        cols = {row[1] for row in db.execute("PRAGMA table_info(detections)").fetchall()}
        assert "held_for_review" in cols
        assert db.execute("SELECT held_for_review FROM detections WHERE frigate_event = 'pre-existing'").fetchone() == (
            0,
        )
        # Trigger clears held_for_review automatically when manual_tagged or is_hidden is set to 1.
        db.execute("UPDATE detections SET held_for_review = 1 WHERE frigate_event = 'pre-existing'")
        db.execute("UPDATE detections SET manual_tagged = 1 WHERE frigate_event = 'pre-existing'")
        assert db.execute("SELECT held_for_review FROM detections WHERE frigate_event = 'pre-existing'").fetchone() == (
            0,
        )
        upgraded_schema = db.execute("SELECT type, name, sql FROM sqlite_master ORDER BY type, name").fetchall()

        # A sealed day's record of a capture goes with the capture and with the day; the day's total stays.
        db.commit()
        db.execute("PRAGMA foreign_keys = ON")
        day = ("2026-12-01",)
        db.execute("INSERT INTO daily_totals_days (day, sealed_at, complete) VALUES (?, '2026-12-31 00:00:00', 1)", day)
        db.execute(
            """INSERT INTO species_daily_totals (day, species_key, display_name, capture_count, visit_count)
               VALUES (?, 'label:robin', 'Robin', 1, 1)""",
            day,
        )
        records = "SELECT COUNT(*) FROM sealed_day_captures"
        record = "INSERT INTO sealed_day_captures SELECT id, ?, 'label:robin' FROM detections"
        db.execute(record, day)
        db.execute("SAVEPOINT gone")
        for gone in ("detections", "daily_totals_days"):
            db.execute(f"DELETE FROM {gone}")
            assert db.execute(records).fetchone() == (0,), gone
            db.execute("ROLLBACK TO gone")
            assert db.execute(records).fetchone() == (1,)
        db.commit()

    # Re-running upgrade is idempotent; downgrade restores exact prior schema; re-upgrade restores upgraded schema.
    alembic("upgrade", "head")
    alembic("downgrade", "f4a9c2e8b1d0")
    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT type, name, sql FROM sqlite_master ORDER BY type, name").fetchall() == before_schema
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("SELECT capture_count FROM species_daily_totals").fetchall() == [(1,)]
        assert db.execute("SELECT frigate_event FROM detections").fetchall() == [("pre-existing",)]

    alembic("upgrade", "head")
    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT type, name, sql FROM sqlite_master ORDER BY type, name").fetchall() == upgraded_schema
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
