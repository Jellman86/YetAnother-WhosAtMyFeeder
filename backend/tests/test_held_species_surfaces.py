"""Where a capture held for review may and may not appear, and what a decision changes (#1389)."""

import json
from contextlib import contextmanager
from datetime import timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import pytest_asyncio

from app.config import settings
from app.config_models import BlockedSpeciesEntry
from app.database import get_db
from app.main import app
from app.repositories.detection_repository import DetectionRepository, clear_species_alias_cache
from app.services.detection_service import DetectionService
from app.services.event_processor import EventProcessor
from app.services.notification_orchestrator import NotificationOrchestrator
from app.services.notification_service import NotificationService
from app.services.review_queue_cache import invalidate_review_queue_cache
from app.utils.api_datetime import serialize_storage_datetime, utc_naive_now

SISKIN = BlockedSpeciesEntry(scientific_name="Spinus pinus", common_name="Pine Siskin", taxa_id=145310)
#: Shaped like a Frigate event, so Explorer reads it as a record's id.
WAITING = "1767180000.123456-siskin"
BIRDS = {
    "Pine Siskin": ("Spinus pinus", 145310),
    "House Finch": ("Haemorhous mexicanus", 558425),
}

#: Every address that shows bird captures, counts or names to a reader.
PUBLISHED_READS = (
    "/api/events",
    "/api/events?fields=list",
    "/api/events?species=Pine%20Siskin",
    "/api/events?q=siskin",
    "/api/events/count",
    "/api/events/filters",
    "/api/events/hidden-count",
    "/api/events?only_hidden=true",
    "/api/events/new-species",
    "/api/visits",
    "/api/species",
    "/api/species/Pine%20Siskin/stats",
    "/api/leaderboard/species?span=week",
    "/api/leaderboard/species?span=all",
    "/api/leaderboard/portraits",
    "/api/stats/daily-summary?window=rolling",
    "/api/stats/daily-summary?window=today",
    "/api/stats/detections/daily?days=7",
    "/api/stats/detections/timeline?span=week",
    "/api/stats/detections/activity-heatmap?span=week",
    "/api/explorer/search?q=siskin",
    "/api/about/showcase",
    "/api/about/portrait",
    "/api/ebird/export",
)
OWNER_ONLY = ("/api/events/new-species", "/api/ebird", "/api/events/hidden-count", "/api/events?only_hidden")
GUEST_READS = tuple(url for url in PUBLISHED_READS if not url.startswith(OWNER_ONLY))


def _taxonomy(label: str, **_kwargs):
    for common, (scientific, taxa_id) in BIRDS.items():
        if (label or "").casefold() in {common.casefold(), scientific.casefold()}:
            return {"scientific_name": scientific, "common_name": common, "taxa_id": taxa_id}
    return {}


@pytest_asyncio.fixture
async def feeder(history_pool, monkeypatch):
    """An owner without sign-in, one published House Finch, and nothing that reaches the network."""
    classification = settings.classification
    for name, value in {
        "threshold": 0.7,
        "min_confidence": 0.4,
        "blocked_labels": [],
        "blocked_species": [],
        "held_species": [],
        "notify_on_held_species": False,
        "display_common_names": True,
        "range_filter_enabled": False,
        "write_frigate_sublabel": True,
        "auto_video_classification": False,
    }.items():
        monkeypatch.setattr(classification, name, value)
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    monkeypatch.setattr(type(settings), "save", AsyncMock())

    outside = SimpleNamespace(
        birdweather=AsyncMock(return_value=True), sublabel=AsyncMock(return_value=True), page=AsyncMock()
    )
    monkeypatch.setattr("app.services.birdweather_service.birdweather_service.report_detection", outside.birdweather)
    monkeypatch.setattr("app.services.frigate_client.frigate_client.set_sublabel", outside.sublabel)
    monkeypatch.setattr("app.services.broadcaster.broadcaster.broadcast", outside.page)
    monkeypatch.setattr("app.routers.events.batch_check_clips", AsyncMock(return_value={}))
    monkeypatch.setattr("app.routers.events._get_active_model_id_for_feedback", lambda: "test-model")
    monkeypatch.setattr("app.routers.stats.weather_service.get_hourly_weather", AsyncMock(return_value={}))
    monkeypatch.setattr(
        "app.services.taxonomy.taxonomy_service.taxonomy_service.get_names", AsyncMock(side_effect=_taxonomy)
    )
    monkeypatch.setattr(
        "app.services.audio.audio_service.audio_service.correlate_species",
        AsyncMock(return_value=(False, None, None)),
    )

    async def clear() -> None:
        async with get_db() as db:
            for table in ("species_daily_rollup", "detections", "taxonomy_cache", "taxonomy_translations"):
                await db.execute(f"DELETE FROM {table}")
            await db.commit()

    await clear()
    async with get_db() as db:
        await db.executemany(
            "INSERT INTO taxonomy_cache (scientific_name, common_name, taxa_id, is_not_found) VALUES (?, ?, ?, 0)",
            [(scientific, common, taxa_id) for common, (scientific, taxa_id) in BIRDS.items()],
        )
        await db.execute(
            "INSERT INTO taxonomy_translations (taxa_id, language_code, common_name) VALUES (145310, 'fr', 'Tarin des pins')"
        )
        await db.commit()
    clear_species_alias_cache()
    await store("finch", "House Finch", minutes_ago=50)
    yield outside
    await clear()
    invalidate_review_queue_cache()
    clear_species_alias_cache()


async def store(event_id: str, bird: str, *, minutes_ago: float = 10, held=False, confirmed=False, hidden=False):
    scientific, taxa_id = BIRDS[bird]
    async with get_db() as db:
        await db.execute(
            """INSERT INTO detections (frigate_event, camera_name, detection_time, detection_index, score,
                                       display_name, category_name, scientific_name, common_name, taxa_id,
                                       is_hidden, manual_tagged, held_for_review)
               VALUES (?, 'feeder', ?, 1, 0.8, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                event_id,
                serialize_storage_datetime(utc_naive_now() - timedelta(minutes=minutes_ago)),
                bird,
                bird,
                scientific,
                bird,
                taxa_id,
                hidden,
                confirmed,
                held,
            ),
        )
        await db.commit()
    invalidate_review_queue_cache()


async def capture(event_id: str, bird: str, *, score=0.9, minutes_ago: float = 10, **options):
    start = (utc_naive_now() - timedelta(minutes=minutes_ago)).replace(tzinfo=timezone.utc).timestamp()
    return await DetectionService(MagicMock()).save_detection(
        frigate_event=event_id,
        camera="feeder",
        start_time=start,
        classification={"label": bird, "score": score, "index": 1},
        **options,
    )


async def stored(event_id: str):
    async with get_db() as db:
        return await DetectionRepository(db).get_by_frigate_event(event_id)


async def settle() -> None:
    """Let the background calls a decision started finish."""
    import asyncio

    for _ in range(5):
        await asyncio.sleep(0)


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@contextmanager
def as_guest():
    with (
        patch.object(settings.auth, "enabled", True),
        patch.object(settings.auth, "password_hash", "not-a-real-hash"),
        patch.object(settings.public_access, "enabled", True),
        patch.object(settings.public_access, "historical_days_mode", "custom"),
        patch.object(settings.public_access, "show_historical_days", 30),
        patch.object(settings.public_access, "show_ai_conversation", False),
    ):
        yield


VOLATILE = {"generated_at", "as_of", "window_start", "window_end", "start", "end", "unresolved_count", "taxa"}


def _stable(value):
    if isinstance(value, dict):
        return {key: _stable(item) for key, item in value.items() if key not in VOLATILE}
    return [_stable(item) for item in value] if isinstance(value, list) else value


async def read_all(urls) -> dict[str, object]:
    found = {}
    async with client() as http:
        for url in urls:
            response = await http.get(url)
            assert response.status_code in {200, 404}, (url, response.text)
            try:
                found[url] = _stable(response.json())
            except json.JSONDecodeError:
                found[url] = response.text
    return found


@pytest.mark.asyncio
async def test_no_published_read_changes_when_a_held_capture_arrives(feeder, monkeypatch):
    monkeypatch.setattr(settings.classification, "held_species", [SISKIN])
    owner_before = await read_all(PUBLISHED_READS)
    with as_guest():
        guest_before = await read_all(GUEST_READS)

    assert await capture(WAITING, "Pine Siskin") == (True, True)
    assert (await stored(WAITING)).held_for_review is True

    assert await read_all(PUBLISHED_READS) == owner_before
    with as_guest():
        assert await read_all(GUEST_READS) == guest_before

    async with client() as http:
        queue = (await http.get("/api/events/review-queue")).json()
        record = (await http.get("/api/explorer/search?q=" + WAITING)).json()["record"]
    # The finch is this feeder's first, so it waits as a newcomer; the siskin only as a held species.
    assert {(item["event"]["frigate_event"], item["reason"]) for item in queue["items"]} == {
        ("finch", "new_species"),
        (WAITING, "always_review"),
    }
    assert record["held_for_review"] is True


@pytest.mark.asyncio
async def test_confirming_publishes_everywhere_at_once_and_undo_takes_it_back(feeder, monkeypatch):
    monkeypatch.setattr(settings.classification, "held_species", [SISKIN])
    await capture("held-siskin", "Pine Siskin")
    before = await read_all(PUBLISHED_READS)

    async with client() as http:
        confirmed = await http.patch(
            "/api/events/held-siskin", json={"display_name": "Pine Siskin", "expected_category_name": "Pine Siskin"}
        )
    assert confirmed.status_code == 200, confirmed.text
    after = await read_all(PUBLISHED_READS)

    unchanged = {url for url in PUBLISHED_READS if after[url] == before[url]}
    # Nothing is hidden, so those two stay empty; the species is known, so it is no newcomer to review.
    assert unchanged <= {
        "/api/events/hidden-count",
        "/api/events?only_hidden=true",
        "/api/events/new-species",
        "/api/explorer/search?q=siskin",
        "/api/leaderboard/portraits",
        "/api/about/showcase",
    }
    assert after["/api/events/count"]["count"] == before["/api/events/count"]["count"] + 1
    assert after["/api/stats/detections/daily?days=7"]["total_count"] == 2

    async with client() as http:
        undone = await http.post(
            "/api/events/held-siskin/undo-decision", json={"undo_token": confirmed.json()["undo_token"]}
        )
    assert undone.status_code == 200, undone.text
    assert await read_all(PUBLISHED_READS) == before


@pytest.mark.asyncio
async def test_confirming_one_capture_does_not_stop_the_next_being_held(feeder, monkeypatch):
    monkeypatch.setattr(settings.classification, "held_species", [SISKIN])
    await capture("first", "Pine Siskin")
    async with client() as http:
        await http.patch(
            "/api/events/first", json={"display_name": "Pine Siskin", "expected_category_name": "Pine Siskin"}
        )
    await capture("second", "Pine Siskin", minutes_ago=5)

    assert (await stored("first")).held_for_review is False
    assert (await stored("second")).held_for_review is True


@pytest.mark.asyncio
async def test_marking_and_unmarking_leave_stored_captures_as_they_are(feeder, monkeypatch):
    await capture("in-history", "Pine Siskin", score=0.75)
    monkeypatch.setattr(settings.classification, "held_species", [SISKIN])
    await capture("waiting", "Pine Siskin", score=0.75)
    # The same bird read again, by a better frame and by the clip check, is no new capture.
    await capture("in-history", "Pine Siskin", score=0.85)
    await DetectionService(MagicMock()).apply_video_result("in-history", "Pine Siskin", 0.95, 1)
    assert (await stored("in-history")).score == 0.95
    assert (await stored("in-history")).held_for_review is False

    monkeypatch.setattr(settings.classification, "held_species", [])
    await capture("waiting", "Pine Siskin", score=0.85)
    await DetectionService(MagicMock()).apply_video_result("waiting", "Pine Siskin", 0.95, 1)
    assert (await stored("waiting")).score == 0.95
    assert (await stored("waiting")).held_for_review is True


@pytest.mark.asyncio
async def test_a_better_frame_naming_another_bird_holds_or_releases_the_capture(feeder, monkeypatch):
    monkeypatch.setattr(settings.classification, "held_species", [SISKIN])
    await capture("visit", "House Finch", score=0.75)
    feeder.page.reset_mock()

    await capture("visit", "Pine Siskin", score=0.85)
    assert (await stored("visit")).held_for_review is True
    told = feeder.page.await_args.args[0]["data"]
    assert (told["held_for_review"], told["left_history"]) == (True, True)

    await capture("visit", "House Finch", score=0.95)
    assert (await stored("visit")).held_for_review is False


@pytest.mark.asyncio
async def test_a_capture_the_owner_decided_is_never_held_again(feeder, monkeypatch):
    await store("decided", "House Finch", confirmed=True)
    monkeypatch.setattr(settings.classification, "held_species", [SISKIN])

    # The owner asks for a fresh reading of a record they decided, and it now names a held species.
    await DetectionService(MagicMock()).apply_video_result("decided", "Pine Siskin", 0.99, 1, manual_tagged=True)

    assert (await stored("decided")).display_name == "Pine Siskin"
    assert (await stored("decided")).held_for_review is False


@pytest.mark.asyncio
async def test_open_pages_are_told_a_video_status_with_the_held_state(feeder, monkeypatch):
    from app.services.auto_video_classifier_service import auto_video_classifier

    await store("waiting", "Pine Siskin", held=True)
    feeder.page.reset_mock()
    await auto_video_classifier._update_status("waiting", "processing", broadcast=True)

    assert feeder.page.await_args.args[0]["data"]["held_for_review"] is True


class TestBirdWeather:
    @pytest.mark.asyncio
    async def test_a_held_capture_is_reported_once_however_often_it_is_decided(self, feeder, monkeypatch):
        monkeypatch.setattr(settings.classification, "held_species", [SISKIN])
        await capture("held", "Pine Siskin")
        await settle()
        feeder.birdweather.assert_not_called()

        async with client() as http:
            for _ in range(2):
                answer = await http.patch(
                    "/api/events/held", json={"display_name": "Pine Siskin", "expected_category_name": "Pine Siskin"}
                )
                await settle()
                await http.post("/api/events/held/undo-decision", json={"undo_token": answer.json()["undo_token"]})

        feeder.birdweather.assert_called_once()
        assert feeder.birdweather.call_args.kwargs["scientific_name"] == "Spinus pinus"
        assert feeder.birdweather.call_args.kwargs["confidence"] == 0.9

    @pytest.mark.asyncio
    async def test_a_renamed_capture_is_reported_under_the_owners_name_without_the_models_score(
        self, feeder, monkeypatch
    ):
        monkeypatch.setattr(settings.classification, "held_species", [SISKIN])
        await capture("held", "Pine Siskin")
        async with client() as http:
            await http.patch(
                "/api/events/held", json={"display_name": "House Finch", "expected_category_name": "Pine Siskin"}
            )
        await settle()

        feeder.birdweather.assert_called_once()
        assert feeder.birdweather.call_args.kwargs["scientific_name"] == "Haemorhous mexicanus"
        assert feeder.birdweather.call_args.kwargs["confidence"] is None

    @pytest.mark.asyncio
    async def test_a_hidden_capture_is_reported_only_when_the_owner_shows_it_again(self, feeder, monkeypatch):
        monkeypatch.setattr(settings.classification, "held_species", [SISKIN])
        await capture("held", "Pine Siskin")
        async with client() as http:
            await http.post("/api/events/held/hide", json={"hidden": True})
            await settle()
            feeder.birdweather.assert_not_called()
            await http.post("/api/events/held/hide", json={"hidden": False})
            await settle()
        feeder.birdweather.assert_called_once()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("by", ["clip check", "better frame"])
    async def test_a_capture_released_by_a_later_reading_is_reported_under_its_new_name(self, feeder, monkeypatch, by):
        monkeypatch.setattr(settings.classification, "held_species", [SISKIN])
        await capture("held", "Pine Siskin", score=0.75)
        if by == "clip check":
            await DetectionService(MagicMock()).apply_video_result("held", "House Finch", 0.95, 2)
        else:
            await capture("held", "House Finch", score=0.95)
        await settle()

        feeder.birdweather.assert_called_once()
        assert feeder.birdweather.call_args.kwargs["scientific_name"] == "Haemorhous mexicanus"

    @pytest.mark.asyncio
    async def test_a_replay_of_history_is_not_reported_when_it_is_released(self, feeder, monkeypatch):
        monkeypatch.setattr(settings.classification, "held_species", [SISKIN])
        await capture("held", "Pine Siskin", report_to_birdweather=False)
        async with client() as http:
            await http.patch(
                "/api/events/held", json={"display_name": "Pine Siskin", "expected_category_name": "Pine Siskin"}
            )
        await settle()
        feeder.birdweather.assert_not_called()


class TestFrigateSubLabel:
    @staticmethod
    async def _after_save(event_id: str, bird: str, *, service=None) -> None:
        processor = EventProcessor.__new__(EventProcessor)
        processor.detection_service = service or DetectionService(MagicMock())
        await processor._handle_detection_post_commit(
            event=SimpleNamespace(frigate_event=event_id, camera="feeder", start_time_ts=0.0),
            classification={"label": bird, "score": 0.9, "audio_confirmed": False},
            snapshot_data=None,
            changed=False,
        )

    @pytest.mark.asyncio
    async def test_frigate_hears_the_name_on_release_and_loses_it_on_undo(self, feeder, monkeypatch):
        monkeypatch.setattr(settings.classification, "held_species", [SISKIN])
        await capture("held", "Pine Siskin", sub_label="bird 7")
        await self._after_save("held", "Pine Siskin")
        feeder.sublabel.assert_not_called()

        async with client() as http:
            answer = await http.patch(
                "/api/events/held", json={"display_name": "Pine Siskin", "expected_category_name": "Pine Siskin"}
            )
            await settle()
            feeder.sublabel.assert_called_once_with("held", "Pine Siskin", score=0.9)
            await http.post("/api/events/held/undo-decision", json={"undo_token": answer.json()["undo_token"]})
            await settle()
        assert feeder.sublabel.call_args.args == ("held", "bird 7")

    @pytest.mark.asyncio
    async def test_a_frame_naming_a_held_species_is_not_written_over_another_bird(self, feeder, monkeypatch):
        monkeypatch.setattr(settings.classification, "held_species", [SISKIN])
        await self._after_save("finch", "Pine Siskin")
        feeder.sublabel.assert_not_called()

        await self._after_save("finch", "House Finch")
        feeder.sublabel.assert_called_once_with("finch", "House Finch", score=0.9)

    @pytest.mark.asyncio
    async def test_nothing_is_written_while_the_held_state_cannot_be_read(self, feeder):
        service = SimpleNamespace(get_detection_by_frigate_event=AsyncMock(side_effect=RuntimeError("busy")))
        await self._after_save("held", "Pine Siskin", service=service)
        feeder.sublabel.assert_not_called()


class TestMarkingASpecies:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("name", ["Pine Siskin", "Spinus pinus", "Tarin des pins"])
    async def test_a_species_is_marked_and_unmarked_by_any_of_its_names(self, feeder, name):
        await store("in-history", "Pine Siskin")
        async with client() as http:
            http.headers["Accept-Language"] = "fr"
            url = f"/api/species/{name}/hold-for-review"
            assert (await http.get(url)).json() == {"held_for_review": False}
            assert (await http.put(url, json={"held_for_review": True})).json() == {"held_for_review": True}

            assert settings.classification.held_species == [SISKIN]
            assert feeder.page.await_args.args[0]["data"]["changed_fields"] == ["held_species"]
            assert (await http.get("/api/species/Spinus pinus/hold-for-review")).json() == {"held_for_review": True}
            assert (await stored("in-history")).held_for_review is False

            # Marking again adds nothing; unmarking leaves a waiting capture for a decision.
            await http.put(url, json={"held_for_review": True})
            assert settings.classification.held_species == [SISKIN]
            await store("waiting", "Pine Siskin", held=True)
            await http.put(url, json={"held_for_review": False})
        assert settings.classification.held_species == []
        assert (await stored("waiting")).held_for_review is True

    @pytest.mark.asyncio
    async def test_unknown_bird_cannot_be_held(self, feeder):
        async with client() as http:
            answer = await http.put("/api/species/Unknown Bird/hold-for-review", json={"held_for_review": True})
        assert answer.status_code == 422
        assert settings.classification.held_species == []

    @pytest.mark.asyncio
    async def test_a_guest_can_neither_read_nor_change_the_mark(self, feeder):
        with as_guest():
            async with client() as http:
                url = "/api/species/Pine Siskin/hold-for-review"
                assert (await http.get(url)).status_code in {401, 403}
                assert (await http.put(url, json={"held_for_review": True})).status_code in {401, 403}
        assert settings.classification.held_species == []


class TestAlerts:
    EVENT = SimpleNamespace(frigate_event="held", camera="feeder", type="new", detection_dt=utc_naive_now())

    @staticmethod
    def _reading(bird: str) -> dict:
        return {"label": bird, "score": 0.9, "audio_confirmed": True, "audio_species": bird}

    @pytest.mark.asyncio
    @pytest.mark.parametrize("notify", [False, True])
    async def test_a_frame_naming_a_held_species_never_alerts_while_the_capture_is_another_bird(
        self, feeder, monkeypatch, notify
    ):
        monkeypatch.setattr(settings.classification, "held_species", [SISKIN])
        monkeypatch.setattr(settings.classification, "notify_on_held_species", notify)
        monkeypatch.setattr(settings.notifications, "mode", "standard")
        monkeypatch.setattr(settings.notifications, "delay_until_video", False)
        orchestrator = NotificationOrchestrator()
        orchestrator._send_notification = AsyncMock(return_value=True)

        event = SimpleNamespace(**{**vars(self.EVENT), "frigate_event": "finch"})
        await orchestrator.handle_notifications(event, self._reading("Pine Siskin"), None, True, True)

        orchestrator._send_notification.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_an_alert_about_a_held_capture_asks_and_claims_nothing(self, feeder, monkeypatch):
        """The wording each channel gets, with the channels themselves replaced."""
        monkeypatch.setattr(settings.classification, "held_species", [SISKIN])
        monkeypatch.setattr(settings.classification, "notify_on_held_species", True)
        monkeypatch.setattr(settings.notifications, "mode", "standard")
        monkeypatch.setattr(settings.notifications, "delay_until_video", False)
        monkeypatch.setattr(settings.notifications, "notification_language", "en")
        await store("held", "Pine Siskin", held=True)
        notify = AsyncMock(return_value=True)
        monkeypatch.setattr("app.services.notification_orchestrator.notification_service.notify_detection", notify)
        await NotificationOrchestrator().handle_notifications(
            self.EVENT, self._reading("Pine Siskin"), b"jpeg", True, True
        )
        assert notify.await_args.kwargs["needs_review"] is True

        sent = AsyncMock(return_value=SimpleNamespace(sent=True, error_type=None, status_code=200))
        service = NotificationService()
        monkeypatch.setattr(settings.notifications.discord, "webhook_url", "https://discord.test/hook")
        monkeypatch.setattr("app.services.notification_service.DiscordTransport.send", sent)
        from app.services.notification_service import AlertWording

        await service.deliver_discord(
            "Pine Siskin", 0.9, "feeder", utc_naive_now(), "", True, "en", None, wording=AlertWording(needs_review=True)
        )
        message = sent.await_args.args[0]
        assert message.title == "Needs your call: Pine Siskin?"
        assert message.body == (
            "This capture from feeder may be Pine Siskin (90% sure). It stays out of your history until you decide."
        )
