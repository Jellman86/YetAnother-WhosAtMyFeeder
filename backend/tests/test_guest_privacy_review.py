"""Guest privacy through real routes, migrated history, and the live broadcaster."""

import asyncio
from contextlib import asynccontextmanager, closing
from datetime import datetime, timedelta, timezone
import json
import os
import sqlite3
from unittest.mock import AsyncMock
from app.services.nearby_species_service import NearbyLookup
from app.repositories.audio_history_repository import AudioHistoryRepository

import aiosqlite
import httpx
import pytest
from starlette.requests import Request

from app.auth import AuthContext, AuthLevel, StreamAuth, create_access_token
from app.config import settings
from app.main import app, sse_endpoint
from app.routers import ai, audio, events, species, stats, visits
from app.services.broadcaster import broadcaster
from app.services import detection_presenter
from app.services.species_names import SpeciesIdentityNames


NO_NEARBY_CHECK = NearbyLookup(report=None, current=False, configured=False)


@pytest.fixture
def private_history(monkeypatch, tmp_path):
    path = tmp_path / "history.db"
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    with closing(sqlite3.connect(os.environ["DB_PATH"])) as source, closing(sqlite3.connect(path)) as db:
        source.backup(db)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("DELETE FROM detections")
        db.execute("DELETE FROM audio_detections")
        for name, stamp, hidden in (
            ("visible", today + timedelta(seconds=1), 0),
            ("hidden", today + timedelta(seconds=2), 1),
            ("old", today - timedelta(seconds=1), 0),
        ):
            db.execute(
                """INSERT INTO detections (frigate_event, camera_name, detection_time,
                   detection_index, score, display_name, category_name, is_hidden, ai_analysis)
                   VALUES (?, 'secret-camera', ?, 1, .9, 'Robin', 'Robin', ?, ?)""",
                (name, stamp.replace(tzinfo=None).isoformat(sep=" "), hidden, f"analysis-{name}"),
            )
            db.execute(
                "INSERT INTO ai_conversation_turns (frigate_event, role, content, created_at) VALUES (?, 'user', ?, ?)",
                (name, f"conversation-{name}", stamp.replace(tzinfo=None).isoformat(sep=" ")),
            )
        for identifier, stamp, hidden, label, raw in (
            (101, today + timedelta(seconds=1), 0, "Visible", {"detectionId": 101}),
            (102, today + timedelta(seconds=2), 1, "Hidden", {"id": 102}),
            (103, today - timedelta(seconds=1), 0, "Old", {"detection_id": "103"}),
            (104, today + timedelta(seconds=3), 0, "Malformed", "broken-json"),
        ):
            db.execute(
                """INSERT INTO audio_detections (timestamp, species, confidence, sensor_id, raw_data, is_hidden)
                   VALUES (?, ?, .9, ?, ?, ?)""",
                (
                    stamp.replace(tzinfo=None).isoformat(sep=" "),
                    label,
                    f"source-{label}",
                    json.dumps(raw) if isinstance(raw, dict) else raw,
                    hidden,
                ),
            )
        db.commit()

    @asynccontextmanager
    async def history_db():
        async with aiosqlite.connect(path) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("PRAGMA foreign_keys=ON")
            yield db

    for router in (ai, audio, events, species, stats, visits):
        monkeypatch.setattr(router, "get_db", history_db)
    monkeypatch.setattr(settings.auth, "enabled", True)
    monkeypatch.setattr(settings.auth, "initial_setup_complete", True)
    monkeypatch.setattr(settings.auth, "username", "owner")
    monkeypatch.setattr(settings.public_access, "enabled", True)
    monkeypatch.setattr(settings.public_access, "show_ai_conversation", True)
    monkeypatch.setattr(settings.public_access, "show_audio", True)
    monkeypatch.setattr(settings.public_access, "historical_days_mode", "custom")
    monkeypatch.setattr(settings.public_access, "show_historical_days", 0)
    monkeypatch.setattr(settings.public_access, "show_camera_names", True)
    monkeypatch.setattr(settings.frigate, "birdnet_url", "http://birdnet.fixture")
    monkeypatch.setattr(settings.frigate, "camera_audio_mapping", {"secret-camera": "*"})
    monkeypatch.setattr(audio, "localize_audio_detections", AsyncMock())
    return today, history_db


@pytest.mark.asyncio
@pytest.mark.parametrize("route,method", [("analyze", "POST"), ("conversation", "GET")])
@pytest.mark.parametrize("event,expected", [("visible", 200), ("hidden", 404), ("old", 404), ("unknown", 404)])
async def test_guest_ai_requires_current_visible_parent(private_history, route, method, event, expected):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        response = await client.request(method, f"/api/events/{event}/{route}")
        owner = await client.request(
            method, f"/api/events/old/{route}", headers={"Authorization": f"Bearer {create_access_token('owner')}"}
        )
    assert response.status_code == expected, response.text
    assert owner.status_code == 200, owner.text
    if expected != 200:
        assert f"analysis-{event}" not in response.text
        assert f"conversation-{event}" not in response.text


@pytest.mark.asyncio
@pytest.mark.parametrize("route,method", [("analyze", "POST"), ("conversation", "GET")])
async def test_guest_ai_switch_covers_cached_answers(private_history, monkeypatch, route, method):
    monkeypatch.setattr(settings.public_access, "show_ai_conversation", False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        response = await client.request(method, f"/api/events/visible/{route}")
    assert response.status_code == 403
    assert "analysis-visible" not in response.text


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["history?days=3650", "summary?days=3650", "species?span=all"])
async def test_guest_audio_windows_filter_before_counts(private_history, route):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        response = await client.get(f"/api/audio/{route}")
        owner = await client.get(
            f"/api/audio/{route}", headers={"Authorization": f"Bearer {create_access_token('owner')}"}
        )
    assert response.status_code == 200, response.text
    assert '"Old"' not in response.text and "source-Old" not in response.text
    assert '"Hidden"' not in response.text and "source-Hidden" not in response.text
    assert "Visible" in response.text
    assert "Old" in owner.text
    if route.startswith(("history", "summary")):
        assert response.json()["total"] == 2


@pytest.mark.asyncio
async def test_guest_call_grid_counts_only_what_the_guest_summary_counts(private_history):
    owner_headers = {"Authorization": f"Bearer {create_access_token('owner')}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        grid = await client.get("/api/audio/activity-heatmap?days=3650")
        summary = await client.get("/api/audio/summary?days=3650")
        owner = await client.get("/api/audio/activity-heatmap?days=3650", headers=owner_headers)
    assert grid.status_code == 200, grid.text
    # The guest window drops "Old" and hiding drops "Hidden", exactly as the summary does.
    assert grid.json()["total_count"] == summary.json()["total"] == 2
    assert owner.json()["total_count"] == 3
    # The window it states is the guest's clamped one, not the ten years asked for.
    assert grid.json()["window_start"] > owner.json()["window_start"]


@pytest.mark.asyncio
async def test_guest_call_grid_ignores_a_source_filter_when_sources_are_private(private_history, monkeypatch):
    monkeypatch.setattr(settings.public_access, "show_camera_names", False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        named = await client.get("/api/audio/activity-heatmap?days=3650&source=source-Visible")
        unnamed = await client.get("/api/audio/activity-heatmap?days=3650&source=no-such-source")
    # A guest cannot probe source names through the counts: the filter is dropped, not applied.
    assert named.json()["total_count"] == unnamed.json()["total_count"] == 2


@pytest.mark.asyncio
async def test_guest_species_grid_keeps_the_guest_window_hiding_and_private_sources(private_history, monkeypatch):
    _, history_db = private_history
    async with history_db() as db:
        await db.execute("UPDATE audio_detections SET scientific_name = 'Erithacus rubecula'")
        await db.commit()
    owner_headers = {"Authorization": f"Bearer {create_access_token('owner')}"}
    url = "/api/audio/activity-heatmap?days=3650&scientific_name=Erithacus%20rubecula"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        guest = await client.get(url)
        owner = await client.get(url, headers=owner_headers)
        monkeypatch.setattr(settings.public_access, "show_camera_names", False)
        named = await client.get(f"{url}&source=source-Visible")
        unnamed = await client.get(f"{url}&source=no-such-source")
    # Asking for one species exactly changes nothing a guest may see: "Old" is outside the guest
    # window and "Hidden" is hidden, exactly as without the filter.
    assert guest.status_code == 200, guest.text
    assert guest.json()["total_count"] == 2
    assert owner.json()["total_count"] == 3
    # Nor can it probe private source names through the counts.
    assert named.json()["total_count"] == unnamed.json()["total_count"] == 2


@pytest.mark.asyncio
async def test_guest_call_grid_is_refused_when_audio_is_not_shared(private_history, monkeypatch):
    monkeypatch.setattr(settings.public_access, "show_audio", False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        response = await client.get("/api/audio/activity-heatmap")
    assert response.status_code == 403
    assert "cells" not in response.text


@pytest.mark.asyncio
@pytest.mark.parametrize("event_context", [False, True])
async def test_guest_context_clamps_before_mapping_counts_and_limit(private_history, event_context):
    today, _ = private_history
    url = "/api/audio/context/event/visible" if event_context else "/api/audio/context"
    params = {} if event_context else {"timestamp": today.isoformat(), "limit": 1}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        response = await client.get(url, params=params)
    assert response.status_code == 200, response.text
    assert response.json()[0]["species"] == "Visible"
    assert "Old" not in response.text
    assert response.headers["X-YAWAMF-Audio-Suppressed-By-Mapping"] == "0"


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["clip", "spectrogram"])
@pytest.mark.parametrize("identifier,expected", [(101, 206), (102, 404), (103, 404), (99999, 404)])
async def test_guest_audio_media_requires_stored_visible_upstream_id(
    private_history, monkeypatch, route, identifier, expected
):
    upstream = AsyncMock(
        return_value=httpx.Response(
            206,
            content=b"audio-fixture",
            headers={"content-type": "audio/mp4", "content-range": "bytes 0-12/13", "accept-ranges": "bytes"},
        )
    )
    original_client = httpx.AsyncClient

    class MediaClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        get = upstream

    monkeypatch.setattr(audio.httpx, "AsyncClient", lambda **kwargs: MediaClient())
    async with original_client(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        response = await client.get(f"/api/audio/{route}/{identifier}", headers={"Range": "bytes=0-12"})
    # Spectrograms return the complete image response even if the fixture has a range status.
    assert response.status_code == (200 if route == "spectrogram" and expected == 206 else expected), response.text
    assert upstream.await_count == (1 if identifier == 101 else 0)
    if identifier == 101:
        assert response.content == b"audio-fixture"
        assert "no-store" in response.headers["cache-control"]
        if route == "clip":
            assert upstream.call_args.kwargs["headers"] == {"Range": "bytes=0-12"}


@pytest.mark.asyncio
async def test_guest_recent_uses_persisted_visibility_not_stale_memory(private_history, monkeypatch):
    monkeypatch.setattr(
        audio.audio_service,
        "get_recent_detections",
        AsyncMock(
            return_value=[
                {
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "species": "Hidden",
                    "confidence": 0.9,
                    "sensor_id": "private-mic",
                    "birdnet_id": 102,
                }
            ]
        ),
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        response = await client.get("/api/audio/recent?limit=1")
    assert response.status_code == 200, response.text
    assert response.json()[0]["species"] == "Malformed"
    assert "Hidden" not in response.text


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["history", "context/event/visible", "recent"])
async def test_guest_source_privacy_hides_both_source_fields(private_history, monkeypatch, route):
    monkeypatch.setattr(settings.public_access, "show_camera_names", False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        response = await client.get(f"/api/audio/{route}")
    assert response.status_code == 200, response.text
    assert "source-" not in response.text


@pytest.mark.asyncio
async def test_guest_sse_never_carries_raw_object_or_owner_payload(private_history):
    request = Request({"type": "http", "method": "GET", "path": "/api/sse", "headers": [], "query_string": b""})
    response = await sse_endpoint(request, StreamAuth(AuthContext(AuthLevel.GUEST), None))
    try:
        await response.body_iterator.__anext__()
        await broadcaster.broadcast({"type": "unknown_future_owner_message", "data": {"secret": "private"}})
        await broadcaster.broadcast({"type": "garden_history_changed"})
        await broadcaster.broadcast(
            {"type": "detection_updated", "data": {"frigate_event": "hidden", "secret": "private"}}
        )
        frame = await asyncio.wait_for(response.body_iterator.__anext__(), 1)
        assert json.loads(frame.removeprefix("data: ")) == {"type": "public_history_changed"}
        await broadcaster.broadcast({"type": "settings_updated", "data": {"secret": "private"}})
        frame = await asyncio.wait_for(response.body_iterator.__anext__(), 1)
        assert json.loads(frame.removeprefix("data: ")) == {"type": "public_access_changed"}
        settings.public_access.enabled = False
        await broadcaster.broadcast({"type": "detection", "data": {"secret": "private"}})
        frame = await asyncio.wait_for(response.body_iterator.__anext__(), 1)
        assert json.loads(frame.removeprefix("data: ")) == {"type": "public_access_changed"}
        with pytest.raises(StopAsyncIteration):
            await asyncio.wait_for(response.body_iterator.__anext__(), 1)
    finally:
        await response.body_iterator.aclose()


@pytest.mark.asyncio
async def test_guest_sse_tells_a_narrowing_apart_from_a_change_without_any_fields(private_history):
    request = Request({"type": "http", "method": "GET", "path": "/api/sse", "headers": [], "query_string": b""})
    response = await sse_endpoint(request, StreamAuth(AuthContext(AuthLevel.GUEST), None))
    deliveries = [
        (
            {"type": "detection_updated", "data": {"frigate_event": "hidden", "is_hidden": True, "secret": "x"}},
            "public_history_narrowed",
        ),
        ({"type": "detection_deleted", "data": {"frigate_event": "gone", "secret": "x"}}, "public_history_narrowed"),
        ({"type": "detection", "data": {"frigate_event": "new", "secret": "x"}}, "public_history_changed"),
        (
            {"type": "detection_updated", "data": {"frigate_event": "back", "is_hidden": False, "secret": "x"}},
            "public_history_changed",
        ),
        ({"type": "detection_updated", "data": "malformed"}, "public_history_changed"),
        ({"type": "audio_history_changed", "data": {"is_hidden": True, "secret": "x"}}, "public_history_narrowed"),
        ({"type": "audio_history_changed", "data": {"is_hidden": False, "secret": "x"}}, "public_history_changed"),
    ]
    try:
        await response.body_iterator.__anext__()
        await broadcaster.broadcast({"type": ["detection_deleted"], "data": {"secret": "private"}})
        for message, expected_type in deliveries:
            await broadcaster.broadcast(message)
            frame = await asyncio.wait_for(response.body_iterator.__anext__(), 1)
            assert json.loads(frame.removeprefix("data: ")) == {"type": expected_type}
    finally:
        await response.body_iterator.aclose()


@pytest.mark.asyncio
async def test_owner_sse_still_receives_the_raw_hide_and_never_the_guest_narrowing(private_history):
    request = Request({"type": "http", "method": "GET", "path": "/api/sse", "headers": [], "query_string": b""})
    response = await sse_endpoint(request, StreamAuth(AuthContext(AuthLevel.OWNER), None))
    hide = {"type": "detection_updated", "data": {"frigate_event": "hidden", "is_hidden": True}}
    try:
        await response.body_iterator.__anext__()
        await broadcaster.broadcast(hide)
        frame = await asyncio.wait_for(response.body_iterator.__anext__(), 1)
        while json.loads(frame.removeprefix("data: ")).get("type") == "status":
            frame = await asyncio.wait_for(response.body_iterator.__anext__(), 1)
        assert json.loads(frame.removeprefix("data: ")) == hide
    finally:
        await response.body_iterator.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path,method",
    [
        ("/api/audio/clip/101", "GET"),
        ("/api/audio/spectrogram/101", "GET"),
        ("/api/audio/history", "GET"),
        ("/api/audio/recent", "GET"),
        ("/api/audio/summary", "GET"),
        ("/api/audio/activity-heatmap", "GET"),
        ("/api/audio/heard-groups?start_date={today}&end_date={tomorrow}", "GET"),
        ("/api/audio/species", "GET"),
        ("/api/audio/context/event/visible", "GET"),
        ("/api/events/visible/analyze", "POST"),
        ("/api/events/visible/conversation", "GET"),
    ],
)
async def test_visibility_database_failure_is_closed_and_retryable(private_history, monkeypatch, path, method):
    @asynccontextmanager
    async def unavailable():
        raise sqlite3.OperationalError("private-path.db locked")
        yield

    monkeypatch.setattr(audio, "get_db", unavailable)
    monkeypatch.setattr(ai, "get_db", unavailable)
    # Today's window is read as the test runs, so a run collected before midnight still asks for the current day.
    now = datetime.now(timezone.utc)
    path = path.format(
        today=now.strftime("%Y-%m-%dT00:00:00Z"),
        tomorrow=(now + timedelta(days=1)).strftime("%Y-%m-%dT00:00:00Z"),
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        response = await client.request(method, path)
    assert response.status_code == 503, response.text
    assert response.headers["retry-after"] == "5"
    assert "private-path" not in response.text


@pytest.mark.asyncio
async def test_owner_source_list_database_failure_is_retryable_and_private(private_history, monkeypatch):
    @asynccontextmanager
    async def unavailable():
        raise sqlite3.OperationalError("private-path.db locked")
        yield

    monkeypatch.setattr(audio, "get_db", unavailable)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        response = await client.get(
            "/api/audio/sources", headers={"Authorization": f"Bearer {create_access_token('owner')}"}
        )
    assert response.status_code == 503, response.text
    assert response.headers["retry-after"] == "5"
    assert "private-path" not in response.text


@pytest.mark.asyncio
async def test_owner_sse_keeps_detailed_payload(private_history):
    request = Request({"type": "http", "method": "GET", "path": "/api/sse", "headers": [], "query_string": b""})
    response = await sse_endpoint(request, StreamAuth(AuthContext(AuthLevel.OWNER), None))
    message = {"type": "reclassification_progress", "data": {"event_id": "hidden", "diagnostics": {"secret": "owner"}}}
    try:
        await response.body_iterator.__anext__()
        status = await asyncio.wait_for(response.body_iterator.__anext__(), 10)
        assert json.loads(status.removeprefix("data: "))["type"] == "status"
        await broadcaster.broadcast(message)
        frame = await asyncio.wait_for(response.body_iterator.__anext__(), 1)
        assert json.loads(frame.removeprefix("data: ")) == message
    finally:
        await response.body_iterator.aclose()


@pytest.mark.asyncio
async def test_media_identity_payload_precedence_and_hidden_collision(private_history):
    from app.repositories.detection_repository import DetectionRepository

    today, factory = private_history
    async with factory() as db:
        await db.execute(
            "UPDATE audio_detections SET raw_data = ? WHERE species='Visible'",
            (json.dumps({"detectionId": 666, "id": 101}),),
        )
        await db.commit()
        repo = DetectionRepository(db)
        assert not await AudioHistoryRepository(repo.db).public_birdnet_media_visible(101, today)
        await db.execute(
            "UPDATE audio_detections SET raw_data = ? WHERE species='Visible'",
            (json.dumps({"detection_id": " 00101 "}),),
        )
        await db.commit()
        assert await AudioHistoryRepository(repo.db).public_birdnet_media_visible(101, today)
        await db.execute("UPDATE audio_detections SET raw_data = ? WHERE species='Hidden'", (json.dumps({"id": 101}),))
        await db.commit()
        assert not await AudioHistoryRepository(repo.db).public_birdnet_media_visible(101, today)


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["/api/events", "/api/stats/daily-summary", "/api/species/Robin/stats"])
async def test_audio_switch_covers_visual_history_representations(private_history, monkeypatch, route):
    _, factory = private_history
    async with factory() as db:
        await db.execute("UPDATE detections SET audio_species = 'Old', audio_score = .99, audio_confirmed = 0")
        await db.commit()
    monkeypatch.setattr(settings.public_access, "show_audio", False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        response = await client.get(route)
    assert response.status_code == 200, response.text
    assert '"Old"' not in response.text
    if route == "/api/events":
        assert response.json()[0]["audio_context_species"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "route",
    [
        "/api/species",
        "/api/species/Robin/stats",
        "/api/leaderboard/species?span=week",
        "/api/leaderboard/species?span=all",
        "/api/stats/detections/daily?days=30",
        "/api/stats/detections/timeline?span=all&compare_species=Robin",
        "/api/stats/detections/activity-heatmap?span=all&species=Robin",
    ],
)
async def test_guest_visual_statistics_respect_history_window(private_history, monkeypatch, route):
    monkeypatch.setattr(stats.weather_service, "get_hourly_weather", AsyncMock(return_value={}))
    monkeypatch.setattr(species.nearby_species_service, "lookup", AsyncMock(return_value=NO_NEARBY_CHECK))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        response = await client.get(route)
        owner = await client.get(route, headers={"Authorization": f"Bearer {create_access_token('owner')}"})
    assert response.status_code == 200, response.text
    assert owner.status_code == 200, owner.text
    data, owner_data = response.json(), owner.json()
    if route == "/api/species":
        assert data[0]["count"] == 1
        assert owner_data[0]["count"] == 2
    elif "/Robin/stats" in route:
        assert data["total_sightings"] == 1
        assert owner_data["total_sightings"] == 2
        assert {x["frigate_event"] for x in data["recent_sightings"]} == {"visible"}
    elif "/leaderboard/" in route:
        assert data["species"][0]["window_count"] == 1
        assert owner_data["species"][0]["window_count"] == 2
        assert data["species"][0]["window_visit_count"] == 1
    else:
        assert data["total_count"] == 1
        assert owner_data["total_count"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["/api/events", "/api/stats/daily-summary", "/api/species/Robin/stats"])
@pytest.mark.parametrize("audio_visible", [False, True])
async def test_guest_visual_audio_requires_current_visible_evidence(private_history, route, audio_visible):
    _, db_factory = private_history
    async with db_factory() as db:
        await db.execute(
            "UPDATE detections SET audio_confirmed=1, audio_species='Visible', audio_score=.9 WHERE frigate_event='visible'"
        )
        await db.execute("UPDATE audio_detections SET is_hidden=? WHERE species='Visible'", (not audio_visible,))
        await db.commit()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        response = await client.get(route)
        owner = await client.get(route, headers={"Authorization": f"Bearer {create_access_token('owner')}"})
    assert response.status_code == 200, response.text
    data = response.json()
    detection = (
        data[0]
        if route == "/api/events"
        else data["latest_detection"]
        if route.endswith("daily-summary")
        else data["recent_sightings"][0]
    )
    assert detection["audio_confirmed"] is audio_visible
    assert detection["audio_species"] == ("Visible" if audio_visible else None)
    if route.endswith("daily-summary"):
        assert data["audio_confirmations"] == int(audio_visible)
    assert '"audio_confirmed":true' in owner.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "route",
    [
        "/api/leaderboard/species?span=week",
        "/api/events/filters?force_refresh=true",
        "/api/events?audio_confirmed_only=true",
        "/api/events/count?audio_confirmed_only=true",
    ],
)
async def test_guest_audio_aggregates_require_current_evidence(private_history, monkeypatch, route):
    _, db_factory = private_history
    monkeypatch.setattr(species.nearby_species_service, "lookup", AsyncMock(return_value=NO_NEARBY_CHECK))
    async with db_factory() as db:
        await db.execute(
            "UPDATE detections SET audio_confirmed=1, audio_species='Hidden', audio_score=.9 WHERE frigate_event='visible'"
        )
        await db.commit()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        response = await client.get(route)
    assert response.status_code == 200, response.text
    data = response.json()
    if "/leaderboard/" in route:
        assert data["species"][0]["window_audio_confirmed_count"] == 0
    elif "/filters" in route:
        assert data["totals"]["audio_matched"] == 0
    elif "/count" in route:
        assert data["count"] == 0
    else:
        assert data == []


@pytest.mark.asyncio
@pytest.mark.parametrize("data", [None, ["private"], "private", 7])
async def test_guest_settings_invalidation_handles_malformed_producer_data(private_history, data):
    request = Request({"type": "http", "method": "GET", "path": "/api/sse", "headers": [], "query_string": b""})
    response = await sse_endpoint(request, StreamAuth(AuthContext(AuthLevel.GUEST), None))
    try:
        await response.body_iterator.__anext__()
        await broadcaster.broadcast({"type": "settings_updated", "data": data})
        frame = await asyncio.wait_for(response.body_iterator.__anext__(), 1)
        assert json.loads(frame.removeprefix("data: ")) == {"type": "public_access_changed"}
    finally:
        await response.body_iterator.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [1, 30, 100])
async def test_public_auth_status_advertises_refresh_budget(private_history, monkeypatch, limit):
    monkeypatch.setattr(settings.public_access, "rate_limit_per_minute", limit)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        response = await client.get("/api/auth/status")
    assert response.status_code == 200, response.text
    assert response.json()["public_access_rate_limit_per_minute"] == limit
    assert "password_hash" not in response.text


@pytest.mark.asyncio
@pytest.mark.parametrize("fields", ["list", "detail", "classification_input,initial_classification_input"])
async def test_classifier_input_coordinates_are_owner_only(private_history, fields):
    _, history_db = private_history
    async with history_db() as db:
        await db.execute(
            "UPDATE detections SET classification_input_json=? WHERE frigate_event='visible'",
            ('{"source":"snapshot_model_crop","is_cropped":true,"box":[10,20,30,40],"frame_size":[100,100]}',),
        )
        await db.commit()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        guest = await client.get("/api/events", params={"fields": fields})
        owner = await client.get(
            "/api/events",
            params={"fields": fields},
            headers={"Authorization": f"Bearer {create_access_token('owner')}"},
        )
    assert guest.status_code == owner.status_code == 200
    assert not any(row.get("classification_input") or row.get("initial_classification_input") for row in guest.json())
    visible = next(row for row in owner.json() if row["frigate_event"] == "visible")
    assert visible["classification_input"]["box"] == [10, 20, 30, 40]


@pytest.mark.asyncio
@pytest.mark.parametrize("fields", [None, "detail", "reading_agreement,snapshot_reading,video_reading"])
async def test_reading_disagreement_is_owner_work(private_history, monkeypatch, fields):
    _, history_db = private_history
    magpie = SpeciesIdentityNames(display="Elster", scientific="Pica pica", species_id=7)
    monkeypatch.setattr(
        detection_presenter, "resolve_reading_names", lambda readings, language: {("Pica pica", None): magpie}
    )
    async with history_db() as db:
        await db.execute(
            """UPDATE detections SET reading_agreement='disagree', video_classification_status='completed',
               video_classification_label='Pica pica', video_classification_score=.68
               WHERE frigate_event='visible'"""
        )
        await db.commit()
    params = {"fields": fields} if fields is not None else {"event_id": "visible"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        guest = await client.get("/api/events", params=params)
        owner = await client.get(
            "/api/events",
            params=params,
            headers={"Authorization": f"Bearer {create_access_token('owner')}"},
        )
    assert guest.status_code == owner.status_code == 200
    assert all({"reading_agreement", "snapshot_reading", "video_reading"}.isdisjoint(row) for row in guest.json())
    visible = next(row for row in owner.json() if row["frigate_event"] == "visible")
    assert visible["reading_agreement"] == "disagree"
    # The catalogue cannot name "Robin" here, so the snapshot keeps its stored label.
    assert visible["snapshot_reading"] == {
        "label": "Robin",
        "scientific_name": None,
        "common_name": None,
        "score": pytest.approx(0.9),
    }
    assert visible["video_reading"] == {
        "label": "Pica pica",
        "scientific_name": "Pica pica",
        "common_name": "Elster",
        "score": pytest.approx(0.68),
    }


@pytest.mark.asyncio
async def test_both_readings_take_the_readers_catalogue_names(private_history, monkeypatch):
    _, history_db = private_history
    magpie = SpeciesIdentityNames(display="Elster", scientific="Pica pica", species_id=7)
    crow = SpeciesIdentityNames(display="Aaskrähe", scientific="Corvus corone", species_id=8)
    asked = []

    def resolve(readings, language):
        asked.append((readings, language))
        return {("Pica pica (Eurasian Magpie)", None): magpie, ("Corvus corone", None): crow}

    monkeypatch.setattr(detection_presenter, "resolve_reading_names", resolve)
    async with history_db() as db:
        await db.execute(
            """UPDATE detections SET reading_agreement='disagree', video_classification_status='completed',
               video_classification_label='Pica pica (Eurasian Magpie)', video_classification_score=.68
               WHERE frigate_event='visible'"""
        )
        await db.execute(
            """UPDATE detection_initial_classifications SET category_name='Corvus corone',
               scientific_name='Corvus corone', common_name='Carrion Crow', score=.98
               WHERE detection_id = (SELECT id FROM detections WHERE frigate_event='visible')"""
        )
        await db.commit()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        owner = await client.get(
            "/api/events",
            params={"fields": "detail"},
            headers={"Authorization": f"Bearer {create_access_token('owner')}", "Accept-Language": "de"},
        )
    assert owner.status_code == 200, owner.text
    visible = next(row for row in owner.json() if row["frigate_event"] == "visible")
    assert visible["snapshot_reading"]["common_name"] == "Aaskrähe"
    assert visible["video_reading"] == {
        "label": "Pica pica (Eurasian Magpie)",
        "scientific_name": "Pica pica",
        "common_name": "Elster",
        "score": pytest.approx(0.68),
    }
    # One lookup for the page, holding only the disagreeing readings' names.
    assert asked == [({("Corvus corone", None), ("Pica pica (Eurasian Magpie)", None)}, "de")]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path", ["/api/events", "/api/events?fields=list", "/api/visits", "/api/visits/visible/captures"]
)
async def test_event_and_visit_lists_skip_reading_evidence_and_its_name_lookup(private_history, monkeypatch, path):
    _, history_db = private_history
    monkeypatch.setattr(events, "batch_check_clips", AsyncMock(return_value={}))
    async with history_db() as db:
        await db.execute("UPDATE detections SET camera_name='other-camera' WHERE frigate_event='old'")
        await db.execute(
            """UPDATE detections SET reading_agreement='disagree', video_classification_status='completed',
               video_classification_label='Pica pica', video_classification_score=.68
               WHERE frigate_event='visible'"""
        )
        await db.commit()
    resolve_readings = AsyncMock(return_value={})
    monkeypatch.setattr(detection_presenter, "resolve_event_reading_names", resolve_readings)
    owner_headers = {"Authorization": f"Bearer {create_access_token('owner')}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        owner = await client.get(path, headers=owner_headers)
        guest = await client.get(path)

    for response in (owner, guest):
        assert response.status_code == 200, response.text
        assert '"frigate_event":"visible"' in response.text
        assert all(
            f'"{key}"' not in response.text for key in ("reading_agreement", "snapshot_reading", "video_reading")
        )
    resolve_readings.assert_not_awaited()
