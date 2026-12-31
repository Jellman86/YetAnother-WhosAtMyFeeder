"""Where a capture held for review may and may not appear, and what a decision changes (#1389)."""

import asyncio
import json
from contextlib import contextmanager
from datetime import datetime, time, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import pytest_asyncio

from app.config import settings
from app.config_models import BlockedSpeciesEntry
from app.database import get_db
from app.main import app
from app.repositories.bird_observation_repository import BirdObservationRepository
from app.repositories.daily_totals_repository import DailyTotalsRepository
from app.repositories.detection_repository import DetectionRepository, clear_species_alias_cache
from app.repositories.garden_repository import GardenRepository
from app.repositories.range_filter_repository import RangeFilterRepository
from app.routers.events import invalidate_event_filters_cache
from app.routers.species import clear_portraits_cache
from app.services.detection_service import DetectionService
from app.services.event_processor import EventProcessor
from app.services.guest_history_signal import PUBLIC_HISTORY_NARROWED, guest_history_signal
from app.services.held_species import SpeciesNames, set_species_held
from app.services.history_retention import delete_aged_captures
from app.services.notification_orchestrator import NotificationOrchestrator
from app.services.notification_service import NotificationService
from app.services.review_queue_cache import invalidate_review_queue_cache
from app.utils.api_datetime import serialize_storage_datetime, utc_naive_now
from app.utils.calendar_day import instance_timezone, local_date

SISKIN = BlockedSpeciesEntry(scientific_name="Spinus pinus", common_name="Pine Siskin", taxa_id=145310)
SPARROW = BlockedSpeciesEntry(scientific_name="Passer domesticus", common_name="House Sparrow", taxa_id=13858)
#: Shaped like a Frigate event, so Explorer reads it as a record's id.
WAITING = "1767180000.123456-siskin"
BIRDS = {
    "Pine Siskin": ("Spinus pinus", 145310),
    "House Finch": ("Haemorhous mexicanus", 558425),
    "House Sparrow": ("Passer domesticus", 13858),
}

SPANS = ("today", "day", "week", "month", "all")
#: More than 90 days, so the chart draws months.
YEAR = "span=custom&start_date={year_ago}&end_date=today"
#: Every address that shows bird captures, counts or names to a reader.
PUBLISHED_READS = (
    "/api/events",
    "/api/events?fields=list",
    "/api/events?sort=oldest",
    "/api/events?camera=roof",
    "/api/events?species=Pine%20Siskin",
    "/api/events?species=Pine%20Siskin&sort=oldest",
    "/api/events?q=siskin",
    "/api/events?multiple_species_only=true",
    "/api/events?include_hidden=true",
    "/api/events?species=Pine%20Siskin&include_hidden=true",
    "/api/events/count",
    "/api/events/count?species=Pine%20Siskin",
    "/api/events/count?species=Pine%20Siskin&include_hidden=true",
    "/api/events/filters",
    "/api/events/hidden-count",
    "/api/events?only_hidden=true",
    "/api/events/new-species",
    "/api/visits",
    "/api/visits?species=Pine%20Siskin",
    "/api/species",
    "/api/species/search?q=sparrow",
    "/api/species/Pine%20Siskin/stats",
    "/api/species/House%20Finch/stats",
    *(f"/api/leaderboard/species?span={span}" for span in SPANS),
    f"/api/leaderboard/species?{YEAR}",
    "/api/leaderboard/portraits",
    "/api/stats/daily-summary?window=rolling",
    "/api/stats/daily-summary?window=today",
    "/api/stats/detections/daily?days=7",
    *(f"/api/stats/detections/timeline?span={span}&compare_species=Pine%20Siskin" for span in SPANS),
    f"/api/stats/detections/timeline?{YEAR}&compare_species=Pine%20Siskin",
    *(f"/api/stats/detections/activity-heatmap?span={span}" for span in SPANS),
    "/api/stats/detections/activity-heatmap?span=all&species=Pine%20Siskin",
    "/api/explorer/search?q=siskin",
    "/api/explorer/search?q={waiting}",
    "/api/audio/history",
    "/api/about/showcase",
    "/api/about/portrait",
    "/api/ebird/export",
)
OWNER_ONLY = (
    "/api/events/new-species",
    "/api/ebird",
    "/api/events/hidden-count",
    "/api/events?only_hidden",
    "/api/events?multiple_species_only",
    "/api/events?include_hidden",
    "/api/events?species=Pine%20Siskin&include_hidden",
    "/api/events/count?species=Pine%20Siskin&include_hidden",
)
#: The owner finds a waiting capture by its id, so only a guest's answer to that stays the same.
OWNER_READS = tuple(url for url in PUBLISHED_READS if "{waiting}" not in url)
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
            for table in (
                "species_daily_rollup",
                "detections",
                "garden_captures",
                "lost_captures",
                "species_daily_totals",
                "daily_totals_days",
                "taxonomy_cache",
                "taxonomy_translations",
            ):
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


async def store(
    event_id: str,
    bird: str,
    *,
    minutes_ago: float = 10,
    score: float = 0.8,
    held=False,
    confirmed=False,
    hidden=False,
    camera="feeder",
):
    scientific, taxa_id = BIRDS[bird]
    async with get_db() as db:
        await db.execute(
            """INSERT INTO detections (frigate_event, camera_name, detection_time, detection_index, score,
                                       display_name, category_name, scientific_name, common_name, taxa_id,
                                       is_hidden, manual_tagged, held_for_review)
               VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                event_id,
                camera,
                serialize_storage_datetime(utc_naive_now() - timedelta(minutes=minutes_ago)),
                score,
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


def days_ago(days: int) -> float:
    """Minutes from now back to noon that many days ago, so captures minutes apart share a day."""
    noon = datetime.combine(local_date(utc_naive_now(), zone=instance_timezone()), time(12), instance_timezone())
    return (datetime.now(timezone.utc) - noon + timedelta(days=days)).total_seconds() / 60


async def clean_up_older_than(days: float = 30, *, species_floor: int = 0) -> int:
    """The scheduled cleanup's delete by age, which seals each day it touches first."""
    now = utc_naive_now()
    cutoff = now - timedelta(days=days)
    async with get_db() as db:
        return await delete_aged_captures(db, cutoff, now=now, species_floor=species_floor, source="test")


async def stored(event_id: str):
    async with get_db() as db:
        return await DetectionRepository(db).get_by_frigate_event(event_id)


async def settle() -> None:
    """Let the background calls a decision started finish."""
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


VOLATILE = {"generated_at", "as_of", "window_start", "window_end", "start", "end", "unresolved_count"}


def _stable(value):
    if isinstance(value, dict):
        return {key: _stable(item) for key, item in value.items() if key not in VOLATILE}
    return [_stable(item) for item in value] if isinstance(value, list) else value


async def read_all(urls) -> dict[str, object]:
    """Every answer worked out afresh: an earlier one kept in memory would hide a leak."""
    found = {}
    clear_portraits_cache()
    invalidate_event_filters_cache()
    year_ago = (datetime.now(timezone.utc) - timedelta(days=364)).date().isoformat()
    async with client() as http:
        for url in urls:
            response = await http.get(url.format(year_ago=year_ago, waiting=WAITING))
            assert response.status_code in {200, 404}, (url, response.text)
            try:
                found[url] = _stable(response.json())
            except json.JSONDecodeError:
                found[url] = response.text
    return found


async def identify_stored_captures() -> None:
    """Give each capture what a model adds: a catalogue identity (its taxon id stands in) and a clip reading."""
    async with get_db() as db:
        await db.execute(
            """UPDATE detections SET species_id = taxa_id, video_classification_status = 'completed',
                                     video_classification_label = scientific_name, video_classification_score = 0.9"""
        )
        await db.commit()


async def read_repositories() -> dict[str, object]:
    """Readers no address above shows the difference of: their routes need the species catalogue,
    ask only about Unknown bird, or filter the answer again."""
    now = utc_naive_now()
    since = now - timedelta(days=30)
    async with get_db() as db:
        repo, birds = DetectionRepository(db), BirdObservationRepository(db)
        identities = [taxa_id for _scientific, taxa_id in BIRDS.values()]
        window = {"window_start": since, "window_end": now, "prev_start": since - timedelta(days=90), "prev_end": since}
        return {
            "seen in the family tree": await repo.species_identity_counts(),
            "photographs in the family tree": await repo.newest_events_by_species(identities, per_species=5),
            "blocked names still in history": await repo.count_visible_captures_by_identity(),
            "one name's totals": await repo.get_species_aggregate_for_name("Pine Siskin"),
            "one name's recent days": await repo.get_window_metrics_for_species_name("Pine Siskin"),
            "one name's leaderboard row": await repo.get_species_leaderboard_window_for_name(
                species_name="Pine Siskin", **window
            ),
            "counted birds": await birds.count_visible_between(now - timedelta(days=1), now),
            "captures of several species": await birds.multiple_species_events(),
            "range filter preview": await RangeFilterRepository(db).recent_species_sightings(since),
            "birds to move to Garden": await GardenRepository(db).visible_bird_events(frozenset(identities), (), 50),
        }


@pytest.mark.asyncio
async def test_no_published_read_changes_while_captures_wait(feeder, monkeypatch):
    """Each waiting capture differs from the published ones in something a reader could show."""
    monkeypatch.setattr(settings.classification, "held_species", [SISKIN])
    monkeypatch.setattr(settings.frigate, "camera_audio_mapping", {"feeder": "*"})
    # The species a hold is for is one the feeder knows.
    await store("known", "Pine Siskin", minutes_ago=26 * 60, confirmed=True)
    async with get_db() as db:
        # Search finds this name only on a capture, and the call has a clip to be matched with.
        await db.execute("DELETE FROM taxonomy_cache WHERE common_name = 'House Sparrow'")
        await db.execute("DELETE FROM audio_detections")
        await db.execute(
            """INSERT INTO audio_detections (timestamp, species, scientific_name, confidence, source_resolved)
               VALUES (?, 'Pine Siskin', 'Spinus pinus', 0.9, 1)""",
            (serialize_storage_datetime(utc_naive_now() - timedelta(minutes=10)),),
        )
        await db.commit()
    await identify_stored_captures()
    owner_before, repositories_before = await read_all(OWNER_READS), await read_repositories()
    with as_guest():
        guest_before = await read_all(GUEST_READS)

    heard = {"audio_confirmed": True, "audio_species": "Pine Siskin", "audio_score": 0.9}
    assert await capture(WAITING, "Pine Siskin", **heard) == (True, True)
    assert (await stored(WAITING)).held_for_review is True
    await store("held-camera", "Pine Siskin", minutes_ago=20, held=True, camera="roof", score=0.5)
    # In the same hour as the published finch, whose averages and species it must not join.
    await store("held-species", "House Sparrow", minutes_ago=50, held=True)
    await store("held-long-ago", "House Finch", minutes_ago=100 * 24 * 60, held=True)
    async with get_db() as db:
        await db.executemany(
            """INSERT INTO bird_observations (frigate_event, bird_index, candidate_id, clip_variant, frame_index,
                                              crop_box_json, species, classifier_score)
               VALUES (?, ?, ?, 'event', 0, ?, ?, 0.9)""",
            [
                (WAITING, 0, "left", "[0, 0, 40, 40]", "Pine Siskin"),
                (WAITING, 1, "right", "[60, 60, 99, 99]", "House Finch"),
            ],
        )
        await db.commit()
    await identify_stored_captures()

    owner_after, repositories_after = await read_all(OWNER_READS), await read_repositories()
    assert [url for url in OWNER_READS if owner_after[url] != owner_before[url]] == []
    assert repositories_after == repositories_before
    with as_guest():
        guest_after = await read_all(GUEST_READS)
    assert [url for url in GUEST_READS if guest_after[url] != guest_before[url]] == []

    async with client() as http:
        queue = (await http.get("/api/events/review-queue")).json()
        record = (await http.get("/api/explorer/search?q=" + WAITING)).json()["record"]
    # The finch is this feeder's first, so it waits as a newcomer; the others only as held species.
    assert [(item["event"]["frigate_event"], item["reason"]) for item in queue["items"]] == [
        ("held-long-ago", "always_review"),
        ("finch", "new_species"),
        ("held-species", "always_review"),
        ("held-camera", "always_review"),
        (WAITING, "always_review"),
    ]
    assert queue["total"] == queue["unresolved_count"] + 1 == 5
    assert record["held_for_review"] is True


@pytest.mark.asyncio
async def test_confirming_publishes_everywhere_at_once_and_undo_takes_it_back(feeder, monkeypatch):
    monkeypatch.setattr(settings.classification, "held_species", [SISKIN])
    await capture("held-siskin", "Pine Siskin")
    before = await read_all(OWNER_READS)

    async with client() as http:
        confirmed = await http.patch(
            "/api/events/held-siskin", json={"display_name": "Pine Siskin", "expected_category_name": "Pine Siskin"}
        )
    assert confirmed.status_code == 200, confirmed.text
    after = await read_all(OWNER_READS)

    unchanged = {url for url in OWNER_READS if after[url] == before[url]}
    # Nothing is hidden, so those two stay empty; the species is known, so it is no newcomer to review.
    assert unchanged <= {
        "/api/events/hidden-count",
        "/api/events?only_hidden=true",
        "/api/events/new-species",
        "/api/explorer/search?q=siskin",
        "/api/leaderboard/portraits",
        "/api/about/showcase",
        # Another camera, another species, one bird, and no call heard.
        "/api/events?camera=roof",
        "/api/events/filters",
        "/api/events?multiple_species_only=true",
        "/api/species/House%20Finch/stats",
        "/api/species/search?q=sparrow",
        "/api/audio/history",
    }
    assert after["/api/events/count"]["count"] == before["/api/events/count"]["count"] + 1
    assert after["/api/stats/detections/daily?days=7"]["total_count"] == 2

    async with client() as http:
        undone = await http.post(
            "/api/events/held-siskin/undo-decision", json={"undo_token": confirmed.json()["undo_token"]}
        )
    assert undone.status_code == 200, undone.text
    assert await read_all(OWNER_READS) == before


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

    @pytest.mark.asyncio
    async def test_a_capture_that_waits_again_keeps_its_report_owed(self, feeder, monkeypatch):
        """The owner can undo a decision before its report has been taken."""
        monkeypatch.setattr(settings.classification, "held_species", [SISKIN])
        await capture(WAITING, "Pine Siskin")
        async with get_db() as db:
            assert await DetectionRepository(db).claim_birdweather_report(WAITING) is False
        await decide(WAITING, "Pine Siskin")
        feeder.birdweather.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_a_report_still_owed_survives_a_crash_right_after_the_save(self, feeder, monkeypatch):
        monkeypatch.setattr(settings.classification, "held_species", [SISKIN])
        feeder.page.side_effect = RuntimeError("stopped here")
        with pytest.raises(RuntimeError):
            await capture("held", "Pine Siskin")
        feeder.page.side_effect = None

        await decide("held", "Pine Siskin")
        feeder.birdweather.assert_called_once()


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
    @pytest.mark.parametrize("by", ["clip check", "better frame"])
    @pytest.mark.parametrize(
        ("before", "echoed", "put_back"),
        [(None, None, ""), ("bird 7", None, "bird 7"), (None, "House Finch", ""), ("bird 7", "House Finch", "bird 7")],
        ids=["none", "Frigate's own", "only ours", "ours over Frigate's own"],
    )
    async def test_a_reading_that_starts_the_hold_takes_the_old_name_back_from_frigate(
        self, feeder, monkeypatch, by, before, echoed, put_back
    ):
        """Frigate repeats the name YA-WAMF wrote in its next event, so that name is not Frigate's own."""
        monkeypatch.setattr(settings.classification, "held_species", [SISKIN])
        await capture("visit", "House Finch", score=0.75, sub_label=before)
        await self._after_save("visit", "House Finch")
        await settle()
        feeder.sublabel.reset_mock()

        if by == "clip check":
            if echoed:
                await capture("visit", "House Finch", score=0.8, sub_label=echoed)
            put_back = "" if echoed else put_back
            await DetectionService(MagicMock()).apply_video_result("visit", "Pine Siskin", 0.95, 1)
        else:
            await capture("visit", "Pine Siskin", score=0.85, sub_label=echoed)
        await settle()

        assert (await stored("visit")).held_for_review is True
        assert [call.args for call in feeder.sublabel.call_args_list] == [("visit", put_back)]

        # Undoing a later decision puts back the same label, not the name taken back here.
        feeder.sublabel.reset_mock()
        await undo("visit", await decide("visit", "Pine Siskin"))
        assert feeder.sublabel.call_args_list[-1].args == ("visit", put_back)

    @pytest.mark.asyncio
    async def test_a_label_frigate_gave_itself_is_kept_when_yawamf_writes_none(self, feeder, monkeypatch):
        monkeypatch.setattr(settings.classification, "held_species", [SISKIN])
        monkeypatch.setattr(settings.classification, "write_frigate_sublabel", False)
        await capture("visit", "House Finch", score=0.75, sub_label="House Finch")
        await capture("visit", "Pine Siskin", score=0.85)
        await settle()

        feeder.sublabel.assert_not_called()
        assert (await stored("visit")).sub_label == "House Finch"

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
    @pytest.mark.parametrize("held", [True, False])
    async def test_two_pages_changing_the_same_mark_at_once_change_it_once(self, feeder, monkeypatch, held):
        monkeypatch.setattr("app.services.settings_update.settings_update_lock", asyncio.Lock())
        monkeypatch.setattr(settings.classification, "held_species", [] if held else [SISKIN])
        siskin = SpeciesNames("Pine Siskin", "Spinus pinus", "Pine Siskin", 145310)

        changed = await asyncio.gather(set_species_held(siskin, held), set_species_held(siskin, held))

        assert settings.classification.held_species == ([SISKIN] if held else [])
        assert sorted(changed) == [False, True]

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


class TestGuestPages:
    @staticmethod
    def _keep_every_bird(monkeypatch) -> None:
        """Let any record be moved to Garden, as a domestic bird the owner keeps."""
        monkeypatch.setattr(settings.system, "beta_garden_animals", True)
        monkeypatch.setattr(settings.frigate, "garden_domestic_birds", ["chicken"])
        monkeypatch.setattr(
            "app.services.garden_domestic_service.domestic_bird_for_bird_label", lambda **_names: "chicken"
        )

    @staticmethod
    async def _remove(event_id: str, how: str) -> None:
        if how == "false positive":
            await EventProcessor.__new__(EventProcessor)._handle_false_positive(event_id)
            return
        async with client() as http:
            answer = await {
                "hide": lambda: http.post(f"/api/events/{event_id}/hide", json={"hidden": True}),
                "delete": lambda: http.delete(f"/api/events/{event_id}"),
                "bulk delete": lambda: http.post("/api/events/bulk/delete", json={"event_ids": [event_id]}),
                "move to Garden": lambda: http.post(f"/api/events/{event_id}/move-to-garden"),
            }[how]()
        assert answer.status_code == 200, answer.text

    @pytest.mark.asyncio
    @pytest.mark.parametrize("how", ["hide", "delete", "bulk delete", "false positive", "move to Garden"])
    async def test_a_guest_page_reloads_only_when_something_it_could_show_is_removed(self, feeder, monkeypatch, how):
        self._keep_every_bird(monkeypatch)
        await store("waiting", "Pine Siskin", held=True)
        await store("published", "Pine Siskin")
        signals = {}
        for event_id in ("waiting", "published"):
            feeder.page.reset_mock()
            await self._remove(event_id, how)
            signals[event_id] = {guest_history_signal(call.args[0]) for call in feeder.page.await_args_list} - {None}

        assert signals == {"waiting": set(), "published": {PUBLIC_HISTORY_NARROWED}}

    @pytest.mark.asyncio
    @pytest.mark.parametrize("how", ["delete", "bulk delete", "move to Garden", "better frame"])
    async def test_a_guest_page_is_told_when_the_capture_was_released_just_before_it_was_removed(
        self, feeder, monkeypatch, how
    ):
        """Whether guests could see it is read together with the write, so no release slips in between."""
        monkeypatch.setattr(settings.classification, "held_species", [SISKIN, SPARROW])
        self._keep_every_bird(monkeypatch)
        await store("waiting", "Pine Siskin", held=True)
        read = DetectionRepository.get_by_frigate_event
        releasing: list[asyncio.Task[int]] = []

        async def release() -> int:
            async with get_db() as db:
                cursor = await db.execute(
                    """UPDATE detections SET held_for_review = 0
                       WHERE frigate_event = 'waiting' AND is_hidden = 0 AND display_name = 'Pine Siskin'"""
                )
                await db.commit()
                return cursor.rowcount

        async def read_while_it_is_released(repo, event_id):
            found = await read(repo, event_id)
            if not releasing:
                releasing.append(asyncio.create_task(release()))
                await asyncio.wait(releasing, timeout=0.3)
            return found

        monkeypatch.setattr(DetectionRepository, "get_by_frigate_event", read_while_it_is_released)
        feeder.page.reset_mock()
        if how == "better frame":
            await capture("waiting", "House Sparrow", score=0.95)
        else:
            await self._remove("waiting", how)
        was_public = await releasing[0] == 1
        told = [guest_history_signal(call.args[0]) for call in feeder.page.await_args_list]
        assert (PUBLIC_HISTORY_NARROWED in told) == was_public

    @pytest.mark.asyncio
    async def test_undoing_a_decision_narrows_a_guest_page_only_when_the_capture_was_public(self, feeder):
        await store("waiting", "Pine Siskin", held=True)
        tokens = {"hidden": await hide("waiting", True)}
        signals = {}
        for decision in ("hidden", "confirmed"):
            if decision == "confirmed":
                tokens[decision] = await decide("waiting", "Pine Siskin")
            feeder.page.reset_mock()
            await undo("waiting", tokens[decision])
            assert (await stored("waiting")).held_for_review is True
            signals[decision] = [guest_history_signal(call.args[0]) for call in feeder.page.await_args_list]
        assert signals == {"hidden": [None], "confirmed": [PUBLIC_HISTORY_NARROWED]}


class TestInaturalist:
    @pytest.mark.asyncio
    async def test_a_waiting_capture_cannot_be_drafted_or_submitted(self, feeder, monkeypatch):
        service = "app.routers.inaturalist.inaturalist_service"
        monkeypatch.setattr(settings.inaturalist, "enabled", True)
        monkeypatch.setattr(f"{service}.get_valid_token", AsyncMock(return_value={"access_token": "t"}))
        created = AsyncMock(return_value={"results": [{"id": 7}]})
        monkeypatch.setattr(f"{service}.create_observation", created)
        monkeypatch.setattr(f"{service}.get_snapshot_bytes", AsyncMock(return_value=None))
        await store("held", "Pine Siskin", held=True)

        async with client() as http:
            for path in ("draft", "submit"):
                refused = await http.post(f"/api/inaturalist/{path}", json={"event_id": "held"})
                assert refused.status_code == 409, refused.text
                assert refused.json()["detail"] == (
                    "This capture is waiting for your decision. Confirm it or pick another species, then submit it."
                )
            created.assert_not_awaited()

            await decide("held", "Pine Siskin")
            assert (await http.post("/api/inaturalist/draft", json={"event_id": "held"})).status_code == 200
            assert (await http.post("/api/inaturalist/submit", json={"event_id": "held"})).status_code == 200
        created.assert_awaited_once()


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


async def decide(event_id: str, bird: str, *, shown: str = "Pine Siskin") -> str:
    """Confirm the capture as ``bird``, or rename it, and return the token that undoes it."""
    async with client() as http:
        answer = await http.patch(
            f"/api/events/{event_id}", json={"display_name": bird, "expected_category_name": shown}
        )
    assert answer.status_code == 200, answer.text
    await settle()
    return answer.json()["undo_token"]


async def hide(event_id: str, hidden: bool) -> str:
    async with client() as http:
        answer = await http.post(f"/api/events/{event_id}/hide", json={"hidden": hidden})
    assert answer.status_code == 200, answer.text
    return answer.json()["undo_token"]


async def undo(event_id: str, token: str) -> None:
    async with client() as http:
        answer = await http.post(f"/api/events/{event_id}/undo-decision", json={"undo_token": token})
    assert answer.status_code == 200, answer.text
    await settle()


async def all_time(bird: str) -> tuple[int, int, int, int]:
    """One species' all-time captures on the Leaderboard, the species list and its own page, and its visits."""
    async with client() as http:
        ranked = (await http.get("/api/leaderboard/species?span=all")).json()["species"]
        listed = (await http.get("/api/species")).json()
        page = await http.get(f"/api/species/{bird}/stats")
    assert page.status_code in {200, 404}, page.text
    row = next((item for item in ranked if item["species"] == bird), {})
    return (
        row.get("window_count", 0),
        next((item["count"] for item in listed if item["species"] == bird), 0),
        page.json()["total_sightings"] if page.status_code == 200 else 0,
        row.get("window_visit_count", 0),
    )


async def daily() -> int:
    """All captures in the per-day counts the statistics page draws."""
    async with client() as http:
        return (await http.get("/api/stats/detections/daily?days=90")).json()["total_count"]


async def charted() -> int:
    async with client() as http:
        return (await http.get("/api/stats/detections/timeline?span=all")).json()["total_count"]


NONE, ONCE = (0, 0, 0, 0), (1, 1, 1, 1)


class TestSealedDays:
    """A capture can wait past the day an age cleanup sealed its day's totals."""

    @pytest_asyncio.fixture(autouse=True)
    async def waiting_on_a_sealed_day(self, feeder, monkeypatch):
        monkeypatch.setattr(settings.classification, "held_species", [SISKIN])
        await store("gone", "House Finch", minutes_ago=days_ago(40) + 90)
        await store("held", "Pine Siskin", minutes_ago=days_ago(40), held=True)
        assert await clean_up_older_than(30) == 1
        assert await all_time("Pine Siskin") == NONE
        assert await all_time("House Finch") == (2, 2, 2, 2)
        assert await charted() == 2

    @pytest.mark.asyncio
    async def test_a_confirmed_capture_counts_once_and_undo_takes_it_out(self, feeder):
        for _ in range(2):
            token = await decide("held", "Pine Siskin")
            assert await all_time("Pine Siskin") == ONCE
            assert await charted() == 3
            await decide("held", "Pine Siskin")
            assert await all_time("Pine Siskin") == ONCE

            await undo("held", token)
            assert (await stored("held")).held_for_review is True
            assert await all_time("Pine Siskin") == NONE
            assert await charted() == 2

    @pytest.mark.asyncio
    async def test_a_chart_of_removed_and_stored_captures_leaves_out_a_waiting_species(self, feeder):
        """Such a day names its species twice over: from the removed captures' records and from the rows."""
        await store("lost", "House Finch", minutes_ago=days_ago(2))
        await store("still-here", "House Finch", minutes_ago=days_ago(2) + 60)
        await store("waiting", "House Sparrow", minutes_ago=days_ago(2) + 120, held=True)
        async with get_db() as db:
            assert await DailyTotalsRepository(db).delete_lost_capture(
                "lost", zone=instance_timezone(), now=utc_naive_now()
            )

        async def species_that_day() -> int:
            async with client() as http:
                points = (await http.get("/api/stats/detections/timeline?span=month")).json()["points"]
            return max(point["unique_species"] for point in points)

        assert await species_that_day() == 1
        await decide("waiting", "House Sparrow", shown="House Sparrow")
        assert await species_that_day() == 2

    @pytest.mark.asyncio
    async def test_a_renamed_capture_counts_once_under_the_owners_name(self, feeder):
        await decide("held", "House Finch")
        assert await all_time("House Finch") == (3, 3, 3, 3)
        assert await all_time("Pine Siskin") == NONE

        # A second correction moves it; it is never counted under both names.
        second = await decide("held", "Pine Siskin", shown="Haemorhous mexicanus")
        assert await all_time("House Finch") == (2, 2, 2, 2)
        assert await all_time("Pine Siskin") == ONCE
        await undo("held", second)
        assert await all_time("House Finch") == (3, 3, 3, 3)
        assert await all_time("Pine Siskin") == NONE
        assert await charted() == 3

    @pytest.mark.asyncio
    @pytest.mark.parametrize("by", ["clip check", "better frame"])
    async def test_a_capture_released_by_a_later_reading_counts_once(self, feeder, by):
        if by == "clip check":
            await DetectionService(MagicMock()).apply_video_result("held", "House Finch", 0.95, 2)
        else:
            await capture("held", "House Finch", score=0.95, minutes_ago=days_ago(40))
        assert (await stored("held")).held_for_review is False
        assert await all_time("House Finch") == (3, 3, 3, 3)
        assert await charted() == 3

        # Read again as the species that waits, it leaves the counts with the history.
        await DetectionService(MagicMock()).apply_video_result("held", "Pine Siskin", 0.99, 1)
        assert (await stored("held")).held_for_review is True
        assert await all_time("House Finch") == (2, 2, 2, 2)
        assert await charted() == 2

    @pytest.mark.asyncio
    async def test_a_hidden_capture_counts_only_once_it_is_shown(self, feeder):
        await undo("held", await hide("held", True))
        assert (await stored("held")).held_for_review is True
        await hide("held", True)
        assert await charted() == 2
        await hide("held", False)
        assert await all_time("Pine Siskin") == ONCE
        await hide("held", True)
        assert await all_time("Pine Siskin") == NONE

    @pytest.mark.asyncio
    async def test_a_blocked_suggestion_counts_as_an_unknown_bird_until_it_is_named(self, feeder):
        async with client() as http:
            blocked = await http.post("/api/events/held/block-species", json={"expected_category_name": "Pine Siskin"})
        assert blocked.status_code == 200, blocked.text
        assert await charted() == 3

        await decide("held", "House Finch", shown="Unknown Bird")
        assert await charted() == 3
        assert await all_time("House Finch") == (3, 3, 3, 3)

    @pytest.mark.asyncio
    async def test_captures_of_one_visit_count_as_one_visit(self, feeder):
        await store("one", "Pine Siskin", minutes_ago=days_ago(37), held=True)
        await store("two", "Pine Siskin", minutes_ago=days_ago(37) + 0.5, held=True)
        await clean_up_older_than(30)
        first = await decide("one", "Pine Siskin")
        await decide("two", "Pine Siskin")
        assert await all_time("Pine Siskin") == (2, 2, 2, 1)
        await undo("one", first)
        assert await all_time("Pine Siskin") == ONCE

    @pytest.mark.asyncio
    async def test_a_visit_across_midnight_counts_as_one_visit(self, feeder):
        midnight = days_ago(37) - 12 * 60
        await store("before", "Pine Siskin", minutes_ago=midnight + 0.25, held=True)
        await store("after", "Pine Siskin", minutes_ago=midnight - 0.25, held=True)
        # Something on each day for the cleanup to remove, so that it seals both.
        await store("finch-before", "House Finch", minutes_ago=midnight + 90)
        await store("finch-after", "House Finch", minutes_ago=midnight - 90)
        assert await clean_up_older_than(30) == 2
        await decide("before", "Pine Siskin")
        await decide("after", "Pine Siskin")
        assert await all_time("Pine Siskin") == (2, 2, 2, 1)

    @pytest.mark.asyncio
    async def test_a_capture_that_is_still_counted_keeps_its_visit(self, feeder):
        """The ordinary half of a visit is cleaned up; taking the decided half back leaves that one counted."""
        await store("ordinary", "Pine Siskin", minutes_ago=days_ago(37) + 0.5)
        await store("waiting", "Pine Siskin", minutes_ago=days_ago(37), held=True)
        await store("finch-that-day", "House Finch", minutes_ago=days_ago(37) + 90)
        assert await clean_up_older_than(30, species_floor=1) == 1
        await decide("waiting", "Pine Siskin")
        assert await all_time("Pine Siskin") == (2, 2, 2, 1)
        assert await clean_up_older_than(30, species_floor=1) == 1
        assert await stored("ordinary") is None
        await hide("waiting", True)
        assert await all_time("Pine Siskin") == ONCE

    @pytest.mark.asyncio
    async def test_a_capture_added_again_after_its_day_was_sealed_is_never_counted_again(self, feeder):
        """Frigate can keep an event longer than YA-WAMF does, so a backfill brings back one already counted."""
        for _ in range(2):
            await decide("held", "Pine Siskin")
            assert await clean_up_older_than(30) == 1
            assert await all_time("Pine Siskin") == ONCE
            await store("held", "Pine Siskin", minutes_ago=days_ago(40), held=True)
            assert await all_time("Pine Siskin") == ONCE
        await decide("held", "House Finch")
        assert await all_time("House Finch") == (2, 2, 2, 2)
        assert await charted() == 3

    @pytest.mark.asyncio
    async def test_a_capture_waiting_on_two_sealed_days_is_counted_once(self, feeder, monkeypatch):
        """After the instance's time zone changes, the next day sealed can reach back over the last one."""
        noon = days_ago(34)
        await store("early", "House Finch", minutes_ago=noon)
        await store("waiting", "House Sparrow", minutes_ago=noon - 11 * 60, held=True)
        assert await clean_up_older_than(33) == 1
        monkeypatch.setenv("TZ", "Asia/Tokyo")
        await store("late", "House Finch", minutes_ago=noon - 14 * 60)
        assert await clean_up_older_than(32) == 1

        await decide("waiting", "House Sparrow", shown="House Sparrow")
        assert await all_time("House Sparrow") == ONCE

    @pytest.mark.asyncio
    @pytest.mark.parametrize("sealed_as", ["House Finch", None])
    async def test_a_capture_first_held_after_the_seal_takes_nothing_from_another_bird(self, feeder, sealed_as):
        """What its day counted it as is not known any more, so the day's totals stay as they were sealed."""
        await store("sparrow", "House Sparrow", minutes_ago=days_ago(35) + 90, confirmed=True)
        await store("kept", "House Finch", minutes_ago=days_ago(35))
        async with get_db() as db:
            await db.execute(
                "INSERT INTO detection_favorites (detection_id) SELECT id FROM detections WHERE frigate_event = 'kept'"
            )
            await db.commit()
        if sealed_as is None:
            await hide("kept", True)
        await clean_up_older_than(30)
        if sealed_as is None:
            await hide("kept", False)
        sealed = await charted()
        await DetectionService(MagicMock()).apply_video_result("kept", "House Sparrow", 0.95, 2)
        await DetectionService(MagicMock()).apply_video_result("kept", "Pine Siskin", 0.99, 1)
        assert (await stored("kept")).held_for_review is True
        await decide("kept", "Pine Siskin")

        assert await all_time("House Sparrow") == ONCE
        assert await charted() == sealed

    @pytest.mark.asyncio
    @pytest.mark.parametrize("removed_by", ["cleanup", "frigate"])
    async def test_a_decision_leaves_the_daily_counts_of_removed_captures_alone(self, feeder, removed_by):
        """The daily rollup is built from rows. Once some of a day's are gone, building it again would lose them."""
        ago = days_ago(35 if removed_by == "cleanup" else 3)
        await store("removed", "House Finch", minutes_ago=ago)
        await store("waiting", "Pine Siskin", minutes_ago=ago, held=True)
        async with get_db() as db:
            await db.execute("DELETE FROM species_daily_rollup")
            await db.commit()
        before = await daily()
        if removed_by == "cleanup":
            assert await clean_up_older_than(30) == 1
        else:
            async with get_db() as db:
                assert await DailyTotalsRepository(db).delete_lost_capture(
                    "removed", zone=instance_timezone(), now=utc_naive_now()
                )
        token = await decide("waiting", "Pine Siskin")
        assert await daily() == before
        await undo("waiting", token)
        assert await daily() == before

    @pytest.mark.asyncio
    async def test_a_decision_is_added_to_the_daily_counts_of_a_day_beside_a_cleaned_up_one(self, feeder):
        await store("removed", "House Finch", minutes_ago=days_ago(31))
        await store("waiting", "Pine Siskin", minutes_ago=days_ago(30), held=True)
        async with get_db() as db:
            await db.execute("DELETE FROM species_daily_rollup")
            await db.commit()
        before = await daily()
        midnight_between = days_ago(30) + 12 * 60
        assert await clean_up_older_than(midnight_between / (24 * 60)) == 1
        token = await decide("waiting", "Pine Siskin")
        assert await daily() == before + 1
        await undo("waiting", token)
        assert await daily() == before

    @pytest.mark.asyncio
    async def test_a_cleanup_during_a_decision_does_not_lose_the_daily_counts(self, feeder, monkeypatch):
        await store("removed", "House Finch", minutes_ago=days_ago(35))
        await store("waiting", "Pine Siskin", minutes_ago=days_ago(35), held=True)
        async with get_db() as db:
            await db.execute("DELETE FROM species_daily_rollup")
            await db.commit()
        before = await daily()
        check = DetectionRepository._rows_were_removed_from
        cleaning: list[asyncio.Task[int]] = []

        async def check_while_it_is_cleaned_up(repo, day):
            removed = await check(repo, day)
            if not cleaning:
                cleaning.append(asyncio.create_task(clean_up_older_than(30)))
                await asyncio.wait(cleaning, timeout=0.3)
            return removed

        monkeypatch.setattr(DetectionRepository, "_rows_were_removed_from", check_while_it_is_cleaned_up)
        await decide("waiting", "Pine Siskin")
        assert await cleaning[0] >= 1
        assert await daily() == before + 1

    @pytest.mark.asyncio
    async def test_ordinary_retention_applies_after_the_decision_and_keeps_the_count(self, feeder):
        assert await clean_up_older_than(30) == 0
        await decide("held", "Pine Siskin")
        assert await clean_up_older_than(30) == 1
        assert await stored("held") is None
        assert await all_time("Pine Siskin") == ONCE
        assert await charted() == 3

    @pytest.mark.asyncio
    async def test_a_waiting_capture_does_not_take_a_species_kept_place(self, feeder):
        """The newest captures each species keeps are ones a reader can see."""
        await store("shown", "Pine Siskin", minutes_ago=days_ago(38), confirmed=True)
        await store("newer", "Pine Siskin", minutes_ago=days_ago(36), held=True)
        assert await clean_up_older_than(30, species_floor=1) == 0
        assert await stored("shown") is not None and await stored("newer") is not None

    @pytest.mark.asyncio
    async def test_deleting_the_capture_after_the_decision_takes_it_out(self, feeder):
        await decide("held", "Pine Siskin")
        async with client() as http:
            assert (await http.delete("/api/events/held")).status_code == 200
        assert await all_time("Pine Siskin") == NONE
        assert await charted() == 2

    @pytest.mark.asyncio
    async def test_a_capture_decided_before_the_seal_stays_counted_once_however_often_it_is_undone(self, feeder):
        """It was an ordinary capture when its day was sealed, and a sealed day does not follow those."""
        await store("recent", "Pine Siskin", minutes_ago=days_ago(20), held=True)
        token = await decide("recent", "Pine Siskin")
        async with get_db() as db:
            await db.execute(
                "INSERT INTO detection_favorites (detection_id) SELECT id FROM detections WHERE frigate_event = 'recent'"
            )
            await db.commit()
        assert await clean_up_older_than(10) == 0
        assert await all_time("Pine Siskin") == ONCE

        await undo("recent", token)
        assert await all_time("Pine Siskin") == ONCE
        await decide("recent", "Pine Siskin")
        assert await all_time("Pine Siskin") == ONCE

    @pytest.mark.asyncio
    async def test_a_decision_that_cannot_be_counted_is_not_saved(self, feeder, monkeypatch):
        """The count and the decision are one write, so no crash can leave one without the other."""
        monkeypatch.setattr(
            "app.repositories.sealed_day_repository.SealedDayRepository._count", AsyncMock(side_effect=RuntimeError)
        )
        with pytest.raises(RuntimeError):
            await decide("held", "Pine Siskin")
        assert (await stored("held")).held_for_review is True
        assert await charted() == 2

    @pytest.mark.asyncio
    async def test_correcting_a_capture_that_never_waited_still_leaves_a_sealed_day_alone(self, feeder):
        await store("kept", "House Finch", minutes_ago=days_ago(35), confirmed=True)
        async with get_db() as db:
            await db.execute(
                "INSERT INTO detection_favorites (detection_id) SELECT id FROM detections WHERE frigate_event = 'kept'"
            )
            await db.commit()
        await clean_up_older_than(30)
        assert await charted() == 3
        await hide("kept", True)
        assert await charted() == 3

    @pytest.mark.asyncio
    async def test_deleting_all_history_leaves_nothing_behind(self, feeder):
        await decide("held", "Pine Siskin")
        async with get_db() as db:
            await DetectionRepository(db).delete_all_if_count_is(None)
            for table in ("sealed_day_captures", "species_daily_totals", "daily_totals_days"):
                async with db.execute(f"SELECT COUNT(*) FROM {table}") as cursor:
                    assert (await cursor.fetchone())[0] == 0, table
