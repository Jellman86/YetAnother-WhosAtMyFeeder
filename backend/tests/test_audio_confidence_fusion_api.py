"""Integration and privacy tests for GET /api/audio/fusion/event/{event_id}."""

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import json
import sqlite3

import httpx
import pytest
import pytest_asyncio

from app.config import settings
from app.database import get_db
from app.main import app
from app.routers import audio as audio_router

pytestmark = pytest.mark.usefixtures("history_pool")


@pytest_asyncio.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client


@pytest.fixture(autouse=True)
def reset_fusion_test_settings():
    orig_auth = settings.auth.enabled
    orig_public = settings.public_access.enabled
    orig_show_audio = settings.public_access.show_audio
    orig_show_cameras = settings.public_access.show_camera_names
    orig_hist_days = settings.public_access.show_historical_days
    orig_hist_mode = settings.public_access.historical_days_mode
    orig_mapping = dict(settings.frigate.camera_audio_mapping)
    orig_window = settings.frigate.audio_correlation_window_seconds
    yield
    settings.auth.enabled = orig_auth
    settings.public_access.enabled = orig_public
    settings.public_access.show_audio = orig_show_audio
    settings.public_access.show_camera_names = orig_show_cameras
    settings.public_access.show_historical_days = orig_hist_days
    settings.public_access.historical_days_mode = orig_hist_mode
    settings.frigate.camera_audio_mapping = orig_mapping
    settings.frigate.audio_correlation_window_seconds = orig_window


async def _seed_detection(
    *,
    event_id: str,
    target: datetime,
    score: float,
    display_name: str,
    category_name: str,
    scientific_name: str | None = None,
    common_name: str | None = None,
    species_id: int | None = None,
    camera_name: str = "feeder-cam",
    is_hidden: int = 0,
    manual_tagged: int = 0,
) -> None:
    async with get_db() as db:
        await db.execute("DELETE FROM detections WHERE frigate_event = ?", (event_id,))
        await db.execute(
            """
            INSERT INTO detections (
                detection_time, detection_index, score, display_name, category_name,
                frigate_event, camera_name, is_hidden, manual_tagged,
                scientific_name, common_name, species_id,
                audio_confirmed, audio_species, audio_score
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, NULL)
            """,
            (
                target.isoformat(sep=" "),
                1,
                score,
                display_name,
                category_name,
                event_id,
                camera_name,
                is_hidden,
                manual_tagged,
                scientific_name,
                common_name,
                species_id,
            ),
        )
        await db.commit()


async def _seed_audio(rows: list[tuple]) -> None:
    async with get_db() as db:
        await db.execute("DELETE FROM audio_detections")
        for row in rows:
            await db.execute(
                """
                INSERT INTO audio_detections (
                    timestamp, species, confidence, sensor_id, raw_data, scientific_name, species_id, is_hidden
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                row,
            )
        await db.commit()


@pytest.mark.asyncio
async def test_fusion_endpoint_matches_by_canonical_species_id_and_preserves_raw_score(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.frigate.camera_audio_mapping = {"feeder-cam": "FeederMic"}
    settings.frigate.audio_correlation_window_seconds = 300

    target = datetime.now(timezone.utc).replace(microsecond=0)
    event_id = "evt-fusion-canonical-match"
    await _seed_detection(
        event_id=event_id,
        target=target,
        score=0.72,
        display_name="Western Jackdaw",
        category_name="Coloeus monedula",
        scientific_name="Coloeus monedula",
        common_name="Western Jackdaw",
        species_id=777,
    )
    await _seed_audio(
        [
            (
                (target + timedelta(seconds=12)).isoformat(sep=" "),
                "Eurasian Jackdaw",
                0.90,
                "FeederMic",
                json.dumps({"detectionId": 4101, "nm": "FeederMic"}),
                "Corvus monedula",
                777,
                0,
            )
        ]
    )

    fusion_res = await client.get(f"/api/audio/fusion/event/{event_id}")
    assert fusion_res.status_code == 200, fusion_res.text
    payload = fusion_res.json()

    assert payload["event_id"] == event_id
    assert payload["agreement_state"] == "agreement"
    assert payload["visual_score"] == 0.72
    assert payload["audio_score"] == 0.90
    assert 0.72 < payload["fused_score"] <= 0.87
    assert payload["score_delta"] > 0.0
    assert payload["manual_tagged"] is False
    assert payload["admission_policy"] == "visual_only"
    assert payload["explanation_code"] == "agreement_boosted"
    assert payload["factors"]["match_basis"] == "species_id"
    assert payload["factors"]["sensor_link_quality"] == "explicit"
    assert payload["factors"]["time_delta_seconds"] == 12
    assert payload["selected_call"]["birdnet_id"] == 4101

    # Context endpoint also agrees on canonical species_id without breaking its array contract.
    context_res = await client.get(f"/api/audio/context/event/{event_id}")
    assert context_res.status_code == 200
    assert len(context_res.json()) == 1
    assert context_res.json()[0]["matches_visual"] is True

    # Raw visual score in detections table was never overwritten.
    async with get_db() as db:
        async with db.execute("SELECT score, audio_score FROM detections WHERE frigate_event = ?", (event_id,)) as cur:
            stored_score, stored_audio_score = await cur.fetchone()
    assert stored_score == 0.72
    assert stored_audio_score is None


@pytest.mark.asyncio
async def test_fusion_endpoint_excludes_hidden_audio_and_reports_silence(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.frigate.camera_audio_mapping = {"feeder-cam": "FeederMic"}
    settings.frigate.audio_correlation_window_seconds = 300

    target = datetime.now(timezone.utc).replace(microsecond=0)
    event_id = "evt-fusion-hidden-audio"
    await _seed_detection(
        event_id=event_id,
        target=target,
        score=0.78,
        display_name="European Robin",
        category_name="Erithacus rubecula",
        scientific_name="Erithacus rubecula",
        species_id=101,
    )
    await _seed_audio(
        [
            (
                (target + timedelta(seconds=5)).isoformat(sep=" "),
                "European Robin",
                0.96,
                "FeederMic",
                json.dumps({"detectionId": 4102, "nm": "FeederMic"}),
                "Erithacus rubecula",
                101,
                1,  # hidden by owner
            )
        ]
    )

    response = await client.get(f"/api/audio/fusion/event/{event_id}")
    assert response.status_code == 200, response.text
    payload = response.json()

    assert payload["agreement_state"] == "no_audio"
    assert payload["fused_score"] == 0.78
    assert payload["score_delta"] == 0.0
    assert payload["selected_call"] is None


@pytest.mark.asyncio
async def test_fusion_endpoint_handles_disagreement_unmapped_manual_tag_and_unknown(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.frigate.camera_audio_mapping = {"feeder-cam": "FeederMic"}
    settings.frigate.audio_correlation_window_seconds = 300

    target = datetime.now(timezone.utc).replace(microsecond=0)
    await _seed_detection(
        event_id="evt-fusion-disagree",
        target=target,
        score=0.58,
        display_name="European Robin",
        category_name="Erithacus rubecula",
        scientific_name="Erithacus rubecula",
        species_id=101,
    )
    await _seed_detection(
        event_id="evt-fusion-unmapped",
        target=target,
        score=0.74,
        display_name="European Robin",
        category_name="Erithacus rubecula",
        scientific_name="Erithacus rubecula",
        species_id=101,
        camera_name="unlinked-cam",
    )
    await _seed_detection(
        event_id="evt-fusion-manual",
        target=target,
        score=0.61,
        display_name="European Robin",
        category_name="Erithacus rubecula",
        scientific_name="Erithacus rubecula",
        species_id=101,
        manual_tagged=1,
    )
    await _seed_detection(
        event_id="evt-fusion-unknown",
        target=target,
        score=0.42,
        display_name="Unknown Bird",
        category_name="Unknown Bird",
    )
    await _seed_audio(
        [
            (
                (target + timedelta(seconds=6)).isoformat(sep=" "),
                "Blue Tit",
                0.92,
                "FeederMic",
                json.dumps({"detectionId": 4201, "nm": "FeederMic"}),
                "Cyanistes caeruleus",
                202,
                0,
            )
        ]
    )

    disagree = (await client.get("/api/audio/fusion/event/evt-fusion-disagree")).json()
    assert disagree["agreement_state"] == "disagreement"
    assert disagree["fused_score"] < 0.58
    assert disagree["score_delta"] < 0.0

    unmapped = (await client.get("/api/audio/fusion/event/evt-fusion-unmapped")).json()
    assert unmapped["agreement_state"] == "unmapped_sensor"
    assert unmapped["fused_score"] == 0.74
    assert unmapped["score_delta"] == 0.0
    assert unmapped["factors"]["suppressed_by_mapping"] == 1

    manual = (await client.get("/api/audio/fusion/event/evt-fusion-manual")).json()
    assert manual["agreement_state"] == "owner_confirmed"
    assert manual["manual_tagged"] is True
    assert manual["fused_score"] == 0.61
    assert manual["score_delta"] == 0.0

    unknown = (await client.get("/api/audio/fusion/event/evt-fusion-unknown")).json()
    assert unknown["agreement_state"] == "unknown_visual"
    assert unknown["fused_score"] == 0.42
    assert unknown["score_delta"] == 0.0


@pytest.mark.asyncio
async def test_fusion_endpoint_respects_guest_privacy_and_redacts_sensor_names(client: httpx.AsyncClient):
    settings.auth.enabled = True
    settings.public_access.enabled = True
    settings.public_access.show_audio = True
    settings.public_access.show_camera_names = False
    settings.public_access.historical_days_mode = "custom"
    settings.public_access.show_historical_days = 0
    settings.frigate.camera_audio_mapping = {"secret-garden-cam": "PrivateGardenMic"}
    settings.frigate.audio_correlation_window_seconds = 300

    # Noon UTC keeps `target - 10s` safely inside today's UTC window at any wall-clock time.
    now = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0)
    await _seed_detection(
        event_id="evt-fusion-guest-visible",
        target=now,
        score=0.72,
        display_name="European Robin",
        category_name="Erithacus rubecula",
        scientific_name="Erithacus rubecula",
        species_id=101,
        camera_name="secret-garden-cam",
    )
    await _seed_detection(
        event_id="evt-fusion-guest-hidden",
        target=now,
        score=0.72,
        display_name="European Robin",
        category_name="Erithacus rubecula",
        scientific_name="Erithacus rubecula",
        species_id=101,
        camera_name="secret-garden-cam",
        is_hidden=1,
    )
    await _seed_audio(
        [
            (
                (now - timedelta(seconds=10)).isoformat(sep=" "),
                "European Robin",
                0.91,
                "PrivateGardenMic",
                json.dumps({"detectionId": 4301, "nm": "PrivateGardenMic"}),
                "Erithacus rubecula",
                101,
                0,
            )
        ]
    )

    # Guest with show_audio=True gets fusion, with sensor names redacted.
    res = await client.get("/api/audio/fusion/event/evt-fusion-guest-visible")
    assert res.status_code == 200, res.text
    payload = res.json()
    assert payload["agreement_state"] == "agreement"
    assert payload["selected_call"]["sensor_id"] is None
    assert payload["selected_call"]["source_name"] is None
    assert "PrivateGardenMic" not in res.text
    assert "secret-garden-cam" not in res.text

    # Hidden event is 404 to guest.
    hidden_res = await client.get("/api/audio/fusion/event/evt-fusion-guest-hidden")
    assert hidden_res.status_code == 404

    # Turning show_audio off refuses guest with 403.
    settings.public_access.show_audio = False
    denied = await client.get("/api/audio/fusion/event/evt-fusion-guest-visible")
    assert denied.status_code == 403


@pytest.mark.asyncio
async def test_fusion_endpoint_returns_503_on_database_error_without_leaking_path(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    settings.auth.enabled = False

    @asynccontextmanager
    async def broken_db():
        raise sqlite3.OperationalError("secret-db-path.db locked")
        yield

    monkeypatch.setattr(audio_router, "get_db", broken_db)
    response = await client.get("/api/audio/fusion/event/any-event")
    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"
    assert "secret-db-path" not in response.text


@pytest.mark.asyncio
async def test_fusion_endpoint_wildcard_and_manual_upload_and_guest_window_clamping(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.frigate.camera_audio_mapping = {"feeder-cam": "*", "explicit-cam": "FeederMic"}
    settings.frigate.audio_correlation_window_seconds = 300

    today_midnight = datetime.now(timezone.utc).replace(hour=0, minute=0, second=30, microsecond=0)
    await _seed_detection(
        event_id="evt-fusion-wildcard",
        target=today_midnight,
        score=0.72,
        display_name="European Robin",
        category_name="Erithacus rubecula",
        scientific_name="Erithacus rubecula",
        species_id=101,
        camera_name="feeder-cam",
    )
    await _seed_detection(
        event_id="evt-fusion-explicit",
        target=today_midnight,
        score=0.72,
        display_name="European Robin",
        category_name="Erithacus rubecula",
        scientific_name="Erithacus rubecula",
        species_id=101,
        camera_name="explicit-cam",
    )
    await _seed_detection(
        event_id="manual_evt-upload",
        target=today_midnight,
        score=0.72,
        display_name="European Robin",
        category_name="Erithacus rubecula",
        scientific_name="Erithacus rubecula",
        species_id=101,
        camera_name="feeder-cam",
    )
    # Audio 60 seconds earlier lies on yesterday UTC (outside today-only guest window).
    await _seed_audio(
        [
            (
                (today_midnight - timedelta(seconds=60)).isoformat(sep=" "),
                "European Robin",
                0.92,
                "FeederMic",
                json.dumps({"detectionId": 4401, "nm": "FeederMic"}),
                "Erithacus rubecula",
                101,
                0,
            )
        ]
    )

    wildcard_payload = (await client.get("/api/audio/fusion/event/evt-fusion-wildcard")).json()
    explicit_payload = (await client.get("/api/audio/fusion/event/evt-fusion-explicit")).json()
    upload_payload = (await client.get("/api/audio/fusion/event/manual_evt-upload")).json()

    assert wildcard_payload["factors"]["sensor_link_quality"] == "wildcard"
    assert explicit_payload["factors"]["sensor_link_quality"] == "explicit"
    assert explicit_payload["fused_score"] > wildcard_payload["fused_score"] > 0.72
    assert upload_payload["agreement_state"] == "unmapped_sensor"
    assert upload_payload["score_delta"] == 0.0

    # Guest with today-only public window must not see yesterday's call at 23:59:30 UTC.
    settings.auth.enabled = True
    settings.public_access.enabled = True
    settings.public_access.show_audio = True
    settings.public_access.historical_days_mode = "custom"
    settings.public_access.show_historical_days = 0

    guest_payload = (await client.get("/api/audio/fusion/event/evt-fusion-explicit")).json()
    assert guest_payload["agreement_state"] == "no_audio"
    assert guest_payload["fused_score"] == 0.72
    assert guest_payload["score_delta"] == 0.0
    assert guest_payload["factors"]["suppressed_by_mapping"] == 0


@pytest.mark.asyncio
async def test_fusion_endpoint_clamps_malformed_out_of_range_audio_confidence(client: httpx.AsyncClient):
    """P1-1: stored audio confidence > 1.0 or < 0.0 must clamp cleanly instead of raising 500."""
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.frigate.camera_audio_mapping = {"feeder-cam": "FeederMic"}
    settings.frigate.audio_correlation_window_seconds = 300

    target = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0)
    await _seed_detection(
        event_id="evt-fusion-high-raw-conf",
        target=target,
        score=0.72,
        display_name="European Robin",
        category_name="Erithacus rubecula",
        scientific_name="Erithacus rubecula",
        species_id=101,
    )
    await _seed_audio(
        [
            (
                (target + timedelta(seconds=5)).isoformat(sep=" "),
                "European Robin",
                92.0,
                "FeederMic",
                json.dumps({"detectionId": 5101, "nm": "FeederMic"}),
                "Erithacus rubecula",
                101,
                0,
            )
        ]
    )

    high_res = await client.get("/api/audio/fusion/event/evt-fusion-high-raw-conf")
    assert high_res.status_code == 200, high_res.text
    high_payload = high_res.json()
    assert high_payload["audio_score"] == 1.0
    assert high_payload["selected_call"]["confidence"] == 1.0
    assert high_payload["fused_score"] <= 0.99

    high_ctx = await client.get("/api/audio/context/event/evt-fusion-high-raw-conf")
    assert high_ctx.status_code == 200, high_ctx.text
    assert high_ctx.json()[0]["confidence"] == 1.0

    await _seed_audio(
        [
            (
                (target + timedelta(seconds=5)).isoformat(sep=" "),
                "European Robin",
                -0.5,
                "FeederMic",
                json.dumps({"detectionId": 5102, "nm": "FeederMic"}),
                "Erithacus rubecula",
                101,
                0,
            )
        ]
    )

    neg_res = await client.get("/api/audio/fusion/event/evt-fusion-high-raw-conf")
    assert neg_res.status_code == 200, neg_res.text
    neg_payload = neg_res.json()
    assert neg_payload["audio_score"] == 0.0
    assert neg_payload["selected_call"]["confidence"] == 0.0
    assert neg_payload["score_delta"] == 0.0

    neg_ctx = await client.get("/api/audio/context/event/evt-fusion-high-raw-conf")
    assert neg_ctx.status_code == 200, neg_ctx.text
    assert neg_ctx.json()[0]["confidence"] == 0.0


@pytest.mark.asyncio
async def test_fusion_endpoint_reports_other_microphones_for_linked_camera(client: httpx.AsyncClient):
    """P1-3: linked camera with calls only on another mic reports no_audio_other_sensors."""
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.frigate.camera_audio_mapping = {"feeder-cam": "FeederMic"}
    settings.frigate.audio_correlation_window_seconds = 300

    target = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0)
    await _seed_detection(
        event_id="evt-fusion-other-mic",
        target=target,
        score=0.76,
        display_name="European Robin",
        category_name="Erithacus rubecula",
        scientific_name="Erithacus rubecula",
        species_id=101,
    )
    await _seed_audio(
        [
            (
                (target + timedelta(seconds=8)).isoformat(sep=" "),
                "Blue Tit",
                0.88,
                "BackyardMic",
                json.dumps({"detectionId": 5201, "nm": "BackyardMic"}),
                "Cyanistes caeruleus",
                202,
                0,
            )
        ]
    )

    res = await client.get("/api/audio/fusion/event/evt-fusion-other-mic")
    assert res.status_code == 200, res.text
    payload = res.json()
    assert payload["agreement_state"] == "no_audio"
    assert payload["factors"]["sensor_link_quality"] == "explicit"
    assert payload["factors"]["suppressed_by_mapping"] == 1
    assert payload["explanation_code"] == "no_audio_other_sensors"


@pytest.mark.asyncio
async def test_event_context_includes_fusion_selected_match_even_past_eight_nearer_calls(client: httpx.AsyncClient):
    """P1-4: 9 nearer non-matching calls + 1 matching call at +40s must stay aligned across context and fusion."""
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.frigate.camera_audio_mapping = {"feeder-cam": "FeederMic"}
    settings.frigate.audio_correlation_window_seconds = 300

    target = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0)
    event_id = "evt-fusion-nine-sparrows-one-robin"
    await _seed_detection(
        event_id=event_id,
        target=target,
        score=0.74,
        display_name="European Robin",
        category_name="Erithacus rubecula",
        scientific_name="Erithacus rubecula",
        species_id=101,
    )
    rows = [
        (
            (target + timedelta(seconds=offset)).isoformat(sep=" "),
            "House Sparrow",
            0.91,
            "FeederMic",
            json.dumps({"detectionId": 5400 + offset, "nm": "FeederMic"}),
            "Passer domesticus",
            303,
            0,
        )
        for offset in range(1, 10)
    ]
    rows.append(
        (
            (target + timedelta(seconds=40)).isoformat(sep=" "),
            "European Robin",
            0.89,
            "FeederMic",
            json.dumps({"detectionId": 5500, "nm": "FeederMic"}),
            "Erithacus rubecula",
            101,
            0,
        )
    )
    await _seed_audio(rows)

    fusion_res = await client.get(f"/api/audio/fusion/event/{event_id}")
    assert fusion_res.status_code == 200, fusion_res.text
    fusion_payload = fusion_res.json()
    assert fusion_payload["agreement_state"] == "agreement"
    assert fusion_payload["selected_call"]["birdnet_id"] == 5500

    context_res = await client.get(f"/api/audio/context/event/{event_id}")
    assert context_res.status_code == 200, context_res.text
    context_items = context_res.json()
    assert len(context_items) == 8
    matched_items = [item for item in context_items if item["birdnet_id"] == 5500]
    assert len(matched_items) == 1
    assert matched_items[0]["matches_visual"] is True
