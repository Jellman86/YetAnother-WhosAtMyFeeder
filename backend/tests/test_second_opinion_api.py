"""API tests for second-opinion model settings and POST /api/events/{event_id}/second-opinion (#804)."""

from datetime import datetime, timezone
import io
import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import pytest_asyncio
from PIL import Image

from app.config import settings
from app.database import get_db
from app.main import app
from app.repositories.detection_repository import DetectionRepository
from app.services.classification_input_provenance import ClassificationInputProvenance
from app.services.model_manager import model_manager
from app.services.second_opinion_service import (
    SecondOpinionConfigError,
    SecondOpinionInferenceError,
    SecondOpinionModelNotInstalledError,
    SecondOpinionRunResult,
)

pytestmark = pytest.mark.usefixtures("history_pool")


@pytest_asyncio.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client


@pytest.fixture(autouse=True)
def reset_second_opinion_settings():
    original_auth = settings.auth.enabled
    original_public = settings.public_access.enabled
    original_secondary = settings.classification.secondary_model_id
    original_idle_unload = settings.classification.secondary_model_idle_unload_seconds
    yield
    settings.auth.enabled = original_auth
    settings.public_access.enabled = original_public
    settings.classification.secondary_model_id = original_secondary
    settings.classification.secondary_model_idle_unload_seconds = original_idle_unload


async def _insert_detection(
    event_id: str,
    *,
    display_name: str,
    category_name: str,
    scientific_name: str | None = None,
    common_name: str | None = None,
    taxa_id: int | None = None,
    score: float = 0.72,
    camera_name: str = "feeder",
) -> None:
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO detections (
                detection_time, detection_index, score, display_name, category_name,
                scientific_name, common_name, taxa_id,
                frigate_event, camera_name, is_hidden, manual_tagged
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0)
            """,
            (
                datetime.now(timezone.utc).isoformat(sep=" "),
                1,
                score,
                display_name,
                category_name,
                scientific_name,
                common_name,
                taxa_id,
                event_id,
                camera_name,
            ),
        )
        await db.commit()


async def _delete_detection(event_id: str) -> None:
    async with get_db() as db:
        await db.execute("DELETE FROM detections WHERE frigate_event = ?", (event_id,))
        await db.commit()


def _sample_jpeg_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), color=(100, 140, 90)).save(buf, format="JPEG")
    return buf.getvalue()


@pytest.mark.asyncio
async def test_settings_round_trip_and_validation_for_secondary_model_id(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    with (
        patch.object(model_manager, "active_model_id", "small_birds"),
        patch(
            "app.services.second_opinion_service.second_opinion_service.invalidate",
            new=AsyncMock(),
        ) as invalidate,
    ):
        saved = await client.post("/api/settings", json={"secondary_model_id": "  convnext_large_inat21  "})
        assert saved.status_code == 200, saved.text
        invalidate.assert_awaited()

        read = await client.get("/api/settings")
        assert read.status_code == 200
        body = read.json()
        assert body["secondary_model_id"] == "convnext_large_inat21"
        assert body["active_model_id"] == "small_birds"

        # Blank string normalizes back to None
        cleared = await client.post("/api/settings", json={"secondary_model_id": "   "})
        assert cleared.status_code == 200, cleared.text
        assert (await client.get("/api/settings")).json()["secondary_model_id"] is None

        # Setting secondary_model_id to match active model is rejected cleanly
        same = await client.post("/api/settings", json={"secondary_model_id": "small_birds"})
        assert same.status_code == 422


@pytest.mark.asyncio
async def test_settings_round_trip_and_validation_for_secondary_model_idle_unload(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    with (
        patch(
            "app.services.second_opinion_service.second_opinion_service.apply_idle_policy",
            new=AsyncMock(),
        ) as apply_idle_policy,
        patch(
            "app.services.second_opinion_service.second_opinion_service.invalidate",
            new=AsyncMock(),
        ) as invalidate,
    ):
        assert (await client.get("/api/settings")).json()["secondary_model_idle_unload_seconds"] == 90

        for value in (3600, -1, 0, 600):
            resp = await client.post("/api/settings", json={"secondary_model_idle_unload_seconds": value})
            assert resp.status_code == 200, resp.text
            assert (await client.get("/api/settings")).json()["secondary_model_idle_unload_seconds"] == value

        assert apply_idle_policy.await_count == 4
        invalidate.assert_not_awaited()

        # Invalid out-of-range and boolean values are refused with 422.
        for bad in (-2, 86401, True):
            rejected = await client.post("/api/settings", json={"secondary_model_idle_unload_seconds": bad})
            assert rejected.status_code == 422


@pytest.mark.asyncio
async def test_settings_import_applies_second_opinion_idle_policy_and_invalidation(client: httpx.AsyncClient):
    from app.services.model_manager import model_manager
    from app.services.second_opinion_policy import canonical_model_id

    # An import stores the model's canonical id, so start from it: otherwise the first import also
    # counts as a model change, unless an earlier test happened to leave the canonical id behind.
    settings.classification.model = canonical_model_id(model_manager.active_model_id or settings.classification.model)
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.classification.secondary_model_id = "convnext_large_inat21"
    settings.classification.secondary_model_idle_unload_seconds = -1

    base_payload = settings.model_dump(mode="json")

    with (
        patch(
            "app.services.second_opinion_service.second_opinion_service.apply_idle_policy",
            new=AsyncMock(),
        ) as apply_idle_policy,
        patch(
            "app.services.second_opinion_service.second_opinion_service.invalidate",
            new=AsyncMock(),
        ) as invalidate,
    ):
        # Changing only secondary_model_idle_unload_seconds via backup import runs apply_idle_policy().
        ttl_payload = {
            **base_payload,
            "classification": {
                **base_payload["classification"],
                "secondary_model_idle_unload_seconds": 0,
            },
        }
        resp = await client.post("/api/settings/import", json=ttl_payload)
        assert resp.status_code == 200, resp.text
        assert settings.classification.secondary_model_idle_unload_seconds == 0
        apply_idle_policy.assert_awaited_once()
        invalidate.assert_not_awaited()

        # Clearing secondary_model_id via backup import invalidates the worker.
        clear_payload = {
            **ttl_payload,
            "classification": {
                **ttl_payload["classification"],
                "secondary_model_id": None,
            },
        }
        resp2 = await client.post("/api/settings/import", json=clear_payload)
        assert resp2.status_code == 200, resp2.text
        assert settings.classification.secondary_model_id is None
        invalidate.assert_awaited_once()

        # Boolean idle unload value in imported JSON is rejected with 422.
        bad_payload = {
            **clear_payload,
            "classification": {
                **clear_payload["classification"],
                "secondary_model_idle_unload_seconds": True,
            },
        }
        bad_resp = await client.post("/api/settings/import", json=bad_payload)
        assert bad_resp.status_code == 422


@pytest.mark.asyncio
async def test_second_opinion_requires_owner_access(client: httpx.AsyncClient):
    settings.auth.enabled = True
    settings.public_access.enabled = True

    response = await client.post("/api/events/evt-auth-check/second-opinion")
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_second_opinion_returns_404_when_event_missing(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.classification.secondary_model_id = "convnext_large_inat21"

    response = await client.post("/api/events/evt-does-not-exist/second-opinion")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_second_opinion_returns_400_when_unconfigured_and_409_when_uninstalled(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.classification.secondary_model_id = None
    event_id = "evt-second-opinion-errors"
    await _insert_detection(
        event_id,
        display_name="European Robin",
        category_name="European Robin",
        scientific_name="Erithacus rubecula",
        common_name="European Robin",
        taxa_id=12942,
    )
    try:
        unconfigured = await client.post(f"/api/events/{event_id}/second-opinion")
        assert unconfigured.status_code == 400

        with (
            patch(
                "app.routers.events.frigate_client.get_event_with_error",
                new=AsyncMock(return_value=(None, None)),
            ),
            patch(
                "app.routers.events.load_snapshot_classification_input",
                new=AsyncMock(
                    return_value=(
                        _sample_jpeg_bytes(),
                        ClassificationInputProvenance(input_source="cached_snapshot", is_cropped=False),
                    )
                ),
            ),
            patch(
                "app.routers.events.second_opinion_service.classify",
                new=AsyncMock(side_effect=SecondOpinionModelNotInstalledError("Model not installed")),
            ),
        ):
            missing = await client.post(
                f"/api/events/{event_id}/second-opinion",
                json={"model_id": "eva02_large_inat21"},
            )
            assert missing.status_code == 409

        with (
            patch(
                "app.routers.events.frigate_client.get_event_with_error",
                new=AsyncMock(return_value=(None, None)),
            ),
            patch(
                "app.routers.events.load_snapshot_classification_input",
                new=AsyncMock(
                    return_value=(
                        _sample_jpeg_bytes(),
                        ClassificationInputProvenance(input_source="cached_snapshot", is_cropped=False),
                    )
                ),
            ),
            patch(
                "app.routers.events.second_opinion_service.classify",
                new=AsyncMock(side_effect=SecondOpinionConfigError("Matches active model")),
            ),
        ):
            same_model = await client.post(
                f"/api/events/{event_id}/second-opinion",
                json={"model_id": "small_birds"},
            )
            assert same_model.status_code == 400
    finally:
        await _delete_detection(event_id)


@pytest.mark.asyncio
async def test_second_opinion_enriches_candidates_localizes_and_never_mutates_detection(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.classification.secondary_model_id = "convnext_large_inat21"
    event_id = "evt-second-opinion-disagree"
    await _insert_detection(
        event_id,
        display_name="House Sparrow",
        category_name="House Sparrow",
        scientific_name="Passer domesticus",
        common_name="House Sparrow",
        taxa_id=13858,
        score=0.68,
    )

    fake_run = SecondOpinionRunResult(
        model_id="convnext_large_inat21",
        model_name="ConvNeXt Large (High Accuracy)",
        runtime="onnxruntime",
        provider="cpu",
        latency_ms=142,
        model_sha256="deadbeef",
        results=[
            {"label": "Passer montanus", "score": 0.94, "index": 11},
            {"label": "Passer domesticus", "score": 0.04, "index": 12},
            {"label": "Erithacus rubecula", "score": 0.01, "index": 13},
            {"label": "Cyanistes caeruleus", "score": 0.005, "index": 14},
        ],
        cold_start=True,
    )

    async def fake_get_names(name: str, **_kwargs):
        mapping = {
            "Passer montanus": {
                "scientific_name": "Passer montanus",
                "common_name": "Eurasian Tree Sparrow",
                "taxa_id": 13859,
            },
            "Passer domesticus": {
                "scientific_name": "Passer domesticus",
                "common_name": "House Sparrow",
                "taxa_id": 13858,
            },
            "Erithacus rubecula": {
                "scientific_name": "Erithacus rubecula",
                "common_name": "European Robin",
                "taxa_id": 12942,
            },
        }
        return mapping.get(name, {})

    async def fake_localized_name(taxa_id: int, lang: str):
        if lang == "de":
            return {13859: "Feldsperling", 13858: "Haussperling", 12942: "Rotkehlchen"}.get(taxa_id)
        return None

    try:
        with (
            patch(
                "app.routers.events.frigate_client.get_event_with_error",
                new=AsyncMock(return_value=(None, None)),
            ),
            patch(
                "app.routers.events.load_snapshot_classification_input",
                new=AsyncMock(
                    return_value=(
                        _sample_jpeg_bytes(),
                        ClassificationInputProvenance(input_source="cached_snapshot", is_cropped=False),
                    )
                ),
            ),
            patch(
                "app.routers.events.second_opinion_service.classify",
                new=AsyncMock(return_value=fake_run),
            ) as mock_classify,
            patch("app.routers.events.taxonomy_service.get_names", side_effect=fake_get_names),
            patch(
                "app.routers.events.taxonomy_service.get_localized_common_name",
                side_effect=fake_localized_name,
            ),
        ):
            response = await client.post(
                f"/api/events/{event_id}/second-opinion",
                headers={"Accept-Language": "de"},
            )

        assert response.status_code == 200, response.text
        data = response.json()
        assert data["event_id"] == event_id
        assert data["model_id"] == "convnext_large_inat21"
        assert data["model_name"] == "ConvNeXt Large (High Accuracy)"
        assert data["runtime"] == "onnxruntime"
        assert data["provider"] == "cpu"
        assert data["latency_ms"] == 142
        assert data["cold_start"] is True
        assert data["agrees"] is False
        assert data["current_species"] == "Haussperling"
        assert len(data["candidates"]) == 3
        assert data["candidates"][0]["common_name"] == "Feldsperling"
        assert data["candidates"][0]["display_name"] == "Feldsperling"
        assert data["candidates"][0]["scientific_name"] == "Passer montanus"
        assert data["candidates"][0]["taxa_id"] == 13859
        assert data["candidates"][0]["score"] == pytest.approx(0.94)
        mock_classify.assert_awaited_once()

        # Verify the detection in SQLite was NOT mutated
        async with get_db() as db:
            stored = await DetectionRepository(db).get_by_frigate_event(event_id)
        assert stored is not None
        assert stored.display_name == "House Sparrow"
        assert stored.scientific_name == "Passer domesticus"
        assert stored.taxa_id == 13858
        assert stored.score == pytest.approx(0.68)
        assert stored.manual_tagged is False
    finally:
        await _delete_detection(event_id)


@pytest.mark.asyncio
async def test_second_opinion_agrees_when_top_candidate_matches_by_taxa_across_languages(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.classification.secondary_model_id = "convnext_large_inat21"
    event_id = "evt-second-opinion-agree"
    await _insert_detection(
        event_id,
        display_name="Eurasian Blue Tit",
        category_name="Eurasian Blue Tit",
        scientific_name="Cyanistes caeruleus",
        common_name="Eurasian Blue Tit",
        taxa_id=144854,
        score=0.81,
    )

    fake_run = SecondOpinionRunResult(
        model_id="convnext_large_inat21",
        model_name="ConvNeXt Large (High Accuracy)",
        runtime="onnxruntime",
        provider="cpu",
        latency_ms=95,
        model_sha256="deadbeef",
        results=[{"label": "Cyanistes caeruleus", "score": 0.96, "index": 4}],
    )

    try:
        with (
            patch(
                "app.routers.events.frigate_client.get_event_with_error",
                new=AsyncMock(return_value=(None, None)),
            ),
            patch(
                "app.routers.events.load_snapshot_classification_input",
                new=AsyncMock(
                    return_value=(
                        _sample_jpeg_bytes(),
                        ClassificationInputProvenance(input_source="cached_snapshot", is_cropped=False),
                    )
                ),
            ),
            patch(
                "app.routers.events.second_opinion_service.classify",
                new=AsyncMock(return_value=fake_run),
            ),
            patch(
                "app.routers.events.taxonomy_service.get_names",
                new=AsyncMock(
                    return_value={
                        "scientific_name": "Cyanistes caeruleus",
                        "common_name": "Eurasian Blue Tit",
                        "taxa_id": 144854,
                    }
                ),
            ),
            patch(
                "app.routers.events.taxonomy_service.get_localized_common_name",
                new=AsyncMock(return_value="Blaumeise"),
            ),
        ):
            response = await client.post(
                f"/api/events/{event_id}/second-opinion",
                headers={"Accept-Language": "de"},
            )

        assert response.status_code == 200, response.text
        data = response.json()
        assert data["agrees"] is True
        assert data["candidates"][0]["display_name"] == "Blaumeise"
    finally:
        await _delete_detection(event_id)


@pytest.mark.asyncio
async def test_second_opinion_filters_abstention_labels_and_deduplicates_species(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.classification.secondary_model_id = "convnext_large_inat21"
    event_id = "evt-second-opinion-abstention"
    await _insert_detection(
        event_id,
        display_name="House Sparrow",
        category_name="House Sparrow",
        scientific_name="Passer domesticus",
        common_name="House Sparrow",
        taxa_id=13858,
        score=0.72,
    )

    fake_run = SecondOpinionRunResult(
        model_id="convnext_large_inat21",
        model_name="ConvNeXt Large (High Accuracy)",
        runtime="onnxruntime",
        provider="cpu",
        latency_ms=80,
        model_sha256="deadbeef",
        results=[
            {"label": "Background", "score": 0.99, "index": 0},
            {"label": "Not a bird", "score": 0.92, "index": 1},
            {"label": "Passer montanus", "score": 0.85, "index": 2},
            {"label": "Eurasian Tree Sparrow", "score": 0.40, "index": 3},
        ],
    )

    async def fake_get_names(name: str):
        if name in {"Passer montanus", "Eurasian Tree Sparrow"}:
            return {
                "scientific_name": "Passer montanus",
                "common_name": "Eurasian Tree Sparrow",
                "taxa_id": 13859,
            }
        return {}

    try:
        with (
            patch(
                "app.routers.events.frigate_client.get_event_with_error",
                new=AsyncMock(return_value=(None, None)),
            ),
            patch(
                "app.routers.events.load_snapshot_classification_input",
                new=AsyncMock(
                    return_value=(
                        _sample_jpeg_bytes(),
                        ClassificationInputProvenance(input_source="cached_snapshot", is_cropped=False),
                    )
                ),
            ),
            patch(
                "app.routers.events.second_opinion_service.classify",
                new=AsyncMock(return_value=fake_run),
            ),
            patch("app.routers.events.taxonomy_service.get_names", side_effect=fake_get_names),
            patch(
                "app.routers.events.taxonomy_service.get_canonical_english_name",
                new=AsyncMock(return_value="Eurasian Tree Sparrow"),
            ),
        ):
            response = await client.post(f"/api/events/{event_id}/second-opinion")

        assert response.status_code == 200, response.text
        data = response.json()
        assert len(data["candidates"]) == 1
        assert data["candidates"][0]["scientific_name"] == "Passer montanus"
        assert data["candidates"][0]["display_name"] == "Eurasian Tree Sparrow"
    finally:
        await _delete_detection(event_id)


@pytest.mark.asyncio
async def test_second_opinion_returns_502_on_corrupt_snapshot_bytes(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.classification.secondary_model_id = "convnext_large_inat21"
    event_id = "evt-second-opinion-corrupt"
    await _insert_detection(
        event_id,
        display_name="House Sparrow",
        category_name="House Sparrow",
    )

    try:
        with (
            patch(
                "app.routers.events.frigate_client.get_event_with_error",
                new=AsyncMock(return_value=(None, None)),
            ),
            patch(
                "app.routers.events.load_snapshot_classification_input",
                new=AsyncMock(
                    return_value=(
                        b"not-a-valid-image",
                        ClassificationInputProvenance(input_source="cached_snapshot", is_cropped=False),
                    )
                ),
            ),
        ):
            response = await client.post(f"/api/events/{event_id}/second-opinion")

        assert response.status_code == 502
    finally:
        await _delete_detection(event_id)


@pytest.mark.asyncio
async def test_second_opinion_ndjson_streams_ordered_stage_frames_and_result(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.classification.secondary_model_id = "convnext_large_inat21"
    event_id = "evt-second-opinion-ndjson"
    await _insert_detection(
        event_id,
        display_name="Eurasian Blue Tit",
        category_name="Eurasian Blue Tit",
        scientific_name="Cyanistes caeruleus",
        common_name="Eurasian Blue Tit",
        taxa_id=144854,
        score=0.81,
    )

    async def fake_cold_classify(_image, *, on_stage=None, **_kwargs):
        if on_stage is not None:
            on_stage("loading_model", False)
            on_stage("classifying", False)
        return SecondOpinionRunResult(
            model_id="convnext_large_inat21",
            model_name="ConvNeXt Large (High Accuracy)",
            runtime="onnxruntime",
            provider="cpu",
            latency_ms=310,
            model_sha256="deadbeef",
            results=[{"label": "Cyanistes caeruleus", "score": 0.96, "index": 4}],
            cold_start=True,
        )

    async def fake_warm_classify(_image, *, on_stage=None, **_kwargs):
        if on_stage is not None:
            on_stage("classifying", True)
        return SecondOpinionRunResult(
            model_id="convnext_large_inat21",
            model_name="ConvNeXt Large (High Accuracy)",
            runtime="onnxruntime",
            provider="cpu",
            latency_ms=65,
            model_sha256="deadbeef",
            results=[{"label": "Cyanistes caeruleus", "score": 0.97, "index": 4}],
            cold_start=False,
        )

    try:
        with (
            patch(
                "app.routers.events.frigate_client.get_event_with_error",
                new=AsyncMock(return_value=(None, None)),
            ),
            patch(
                "app.routers.events.load_snapshot_classification_input",
                new=AsyncMock(
                    return_value=(
                        _sample_jpeg_bytes(),
                        ClassificationInputProvenance(input_source="cached_snapshot", is_cropped=False),
                    )
                ),
            ),
            patch(
                "app.routers.events.taxonomy_service.get_names",
                new=AsyncMock(
                    return_value={
                        "scientific_name": "Cyanistes caeruleus",
                        "common_name": "Eurasian Blue Tit",
                        "taxa_id": 144854,
                    }
                ),
            ),
            patch(
                "app.routers.events.taxonomy_service.get_canonical_english_name",
                new=AsyncMock(return_value="Eurasian Blue Tit"),
            ),
        ):
            with patch("app.routers.events.second_opinion_service.classify", side_effect=fake_cold_classify):
                cold_resp = await client.post(
                    f"/api/events/{event_id}/second-opinion",
                    headers={"Accept": "application/x-ndjson"},
                )

            assert cold_resp.status_code == 200, cold_resp.text
            assert cold_resp.headers["content-type"].startswith("application/x-ndjson")
            assert cold_resp.headers["cache-control"] == "no-cache"
            assert cold_resp.headers["x-accel-buffering"] == "no"

            cold_frames = [json.loads(line) for line in cold_resp.text.splitlines() if line.strip()]
            assert cold_frames[:-1] == [
                {"type": "stage", "stage": "preparing"},
                {"type": "stage", "stage": "loading_model", "warm": False},
                {"type": "stage", "stage": "classifying", "warm": False},
                {"type": "stage", "stage": "comparing"},
            ]
            assert cold_frames[-1]["type"] == "result"
            cold_data = cold_frames[-1]["data"]
            assert cold_data["event_id"] == event_id
            assert cold_data["cold_start"] is True
            assert cold_data["agrees"] is True
            assert cold_data["latency_ms"] == 310
            assert cold_data["candidates"][0]["display_name"] == "Eurasian Blue Tit"

            with patch("app.routers.events.second_opinion_service.classify", side_effect=fake_warm_classify):
                warm_resp = await client.post(
                    f"/api/events/{event_id}/second-opinion",
                    headers={"Accept": "application/x-ndjson"},
                )

            assert warm_resp.status_code == 200, warm_resp.text
            warm_frames = [json.loads(line) for line in warm_resp.text.splitlines() if line.strip()]
            assert warm_frames[:-1] == [
                {"type": "stage", "stage": "preparing"},
                {"type": "stage", "stage": "classifying", "warm": True},
                {"type": "stage", "stage": "comparing"},
            ]
            assert warm_frames[-1]["type"] == "result"
            assert warm_frames[-1]["data"]["cold_start"] is False
            assert warm_frames[-1]["data"]["latency_ms"] == 65
    finally:
        await _delete_detection(event_id)


@pytest.mark.asyncio
async def test_second_opinion_ndjson_streams_error_frames_and_keeps_upfront_http_errors(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.classification.secondary_model_id = None
    event_id = "evt-second-opinion-ndjson-errors"
    await _insert_detection(
        event_id,
        display_name="European Robin",
        category_name="European Robin",
    )

    try:
        # Upfront 404 and 400 checks still return HTTP errors before streaming begins.
        missing_event = await client.post(
            "/api/events/evt-missing-ndjson/second-opinion",
            headers={"Accept": "application/x-ndjson"},
        )
        assert missing_event.status_code == 404

        unconfigured = await client.post(
            f"/api/events/{event_id}/second-opinion",
            headers={"Accept": "application/x-ndjson"},
        )
        assert unconfigured.status_code == 400

        with (
            patch(
                "app.routers.events.frigate_client.get_event_with_error",
                new=AsyncMock(return_value=(None, None)),
            ),
            patch(
                "app.routers.events.load_snapshot_classification_input",
                new=AsyncMock(
                    return_value=(
                        _sample_jpeg_bytes(),
                        ClassificationInputProvenance(input_source="cached_snapshot", is_cropped=False),
                    )
                ),
            ),
        ):
            with patch(
                "app.routers.events.second_opinion_service.classify",
                new=AsyncMock(side_effect=SecondOpinionModelNotInstalledError("Model is not installed")),
            ):
                not_installed_resp = await client.post(
                    f"/api/events/{event_id}/second-opinion",
                    json={"model_id": "eva02_large_inat21"},
                    headers={"Accept": "application/x-ndjson"},
                )
            assert not_installed_resp.status_code == 200
            frames_409 = [json.loads(line) for line in not_installed_resp.text.splitlines() if line.strip()]
            assert frames_409 == [
                {"type": "stage", "stage": "preparing"},
                {"type": "error", "status": 409, "detail": "Model is not installed"},
            ]

            with patch(
                "app.routers.events.second_opinion_service.classify",
                new=AsyncMock(side_effect=SecondOpinionInferenceError("Worker timed out")),
            ):
                inference_err_resp = await client.post(
                    f"/api/events/{event_id}/second-opinion",
                    json={"model_id": "convnext_large_inat21"},
                    headers={"Accept": "application/x-ndjson"},
                )
            assert inference_err_resp.status_code == 200
            frames_503 = [json.loads(line) for line in inference_err_resp.text.splitlines() if line.strip()]
            assert frames_503 == [
                {"type": "stage", "stage": "preparing"},
                {"type": "error", "status": 503, "detail": "Worker timed out"},
            ]
    finally:
        await _delete_detection(event_id)


@pytest.mark.asyncio
async def test_delete_model_clears_configured_secondary_model_and_invalidates_worker(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.classification.secondary_model_id = "convnext_large_inat21"

    with (
        patch.object(model_manager, "delete_installed_model", return_value=4096) as delete_installed,
        patch(
            "app.services.second_opinion_service.second_opinion_service.invalidate",
            new=AsyncMock(),
        ) as invalidate,
        patch(
            "app.services.broadcaster.broadcaster.broadcast",
            new=AsyncMock(),
        ) as broadcast,
    ):
        # Deleting an unrelated model leaves secondary_model_id intact.
        unrelated = await client.delete("/api/models/rope_vit_b14_inat21")
        assert unrelated.status_code == 200, unrelated.text
        delete_installed.assert_called_with("rope_vit_b14_inat21")
        invalidate.assert_awaited_with("rope_vit_b14_inat21")
        assert settings.classification.secondary_model_id == "convnext_large_inat21"
        broadcast.assert_not_awaited()

        # Deleting the configured secondary model clears it and broadcasts settings_updated.
        deleted = await client.delete("/api/models/convnext_large_inat21")
        assert deleted.status_code == 200, deleted.text
        invalidate.assert_awaited_with("convnext_large_inat21")
        assert settings.classification.secondary_model_id is None
        broadcast.assert_awaited_once()
        event = broadcast.await_args.args[0]
        assert event["type"] == "settings_updated"
        assert event["data"]["changed_fields"] == ["secondary_model_id"]


@pytest.mark.asyncio
async def test_delete_regional_variant_clears_family_secondary_model_only_when_no_variant_remains(
    client: httpx.AsyncClient,
):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.classification.secondary_model_id = "small_birds"

    with (
        patch.object(model_manager, "delete_installed_model", return_value=2048),
        patch(
            "app.services.second_opinion_service.second_opinion_service.invalidate",
            new=AsyncMock(),
        ) as invalidate,
        patch(
            "app.services.broadcaster.broadcaster.broadcast",
            new=AsyncMock(),
        ) as broadcast,
    ):
        # When another regional variant is still installed, keep secondary_model_id set to the family id.
        with patch.object(model_manager, "is_classifier_installed", return_value=True):
            kept = await client.delete("/api/models/small_birds/na")
            assert kept.status_code == 200, kept.text
            invalidate.assert_awaited_with("small_birds/na")
            assert settings.classification.secondary_model_id == "small_birds"
            broadcast.assert_not_awaited()

        # Deleting the last installed regional variant clears the family secondary_model_id.
        with patch.object(model_manager, "is_classifier_installed", return_value=False):
            cleared = await client.delete("/api/models/small_birds/eu")
            assert cleared.status_code == 200, cleared.text
            invalidate.assert_awaited_with("small_birds/eu")
            assert settings.classification.secondary_model_id is None
            broadcast.assert_awaited_once()
            event = broadcast.await_args.args[0]
            assert event["type"] == "settings_updated"
            assert event["data"]["changed_fields"] == ["secondary_model_id"]


@pytest.mark.asyncio
async def test_second_opinion_ndjson_client_disconnect_cancels_worker_classify():
    import asyncio

    settings.auth.enabled = False
    settings.classification.secondary_model_id = "convnext_large_inat21"
    event_id = "evt-second-opinion-disconnect"
    await _insert_detection(
        event_id,
        display_name="House Sparrow",
        category_name="House Sparrow",
        scientific_name="Passer domesticus",
        common_name="House Sparrow",
        taxa_id=13858,
    )

    classify_started = asyncio.Event()
    classify_cancelled = asyncio.Event()

    async def slow_classify(*_args, on_stage=None, **_kwargs):
        if on_stage is not None:
            on_stage("loading_model", False)
        classify_started.set()
        try:
            await asyncio.sleep(30.0)
        except asyncio.CancelledError:
            classify_cancelled.set()
            raise

    sent_messages: list[dict] = []
    disconnect_now = asyncio.Event()
    receive_calls = 0

    async def receive():
        nonlocal receive_calls
        receive_calls += 1
        if receive_calls == 1:
            return {"type": "http.request", "body": b"{}", "more_body": False}
        await disconnect_now.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        sent_messages.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": f"/api/events/{event_id}/second-opinion",
        "raw_path": f"/api/events/{event_id}/second-opinion".encode(),
        "query_string": b"",
        "headers": [
            (b"accept", b"application/x-ndjson"),
            (b"content-type", b"application/json"),
            (b"host", b"test"),
        ],
        "client": ("127.0.0.1", 12345),
        "server": ("test", 80),
    }

    try:
        with (
            patch(
                "app.routers.events.frigate_client.get_event_with_error",
                new=AsyncMock(return_value=(None, None)),
            ),
            patch(
                "app.routers.events.load_snapshot_classification_input",
                new=AsyncMock(
                    return_value=(
                        _sample_jpeg_bytes(),
                        ClassificationInputProvenance(input_source="cached_snapshot", is_cropped=False),
                    )
                ),
            ),
            patch(
                "app.routers.events.second_opinion_service.classify",
                side_effect=slow_classify,
            ),
        ):
            asgi_task = asyncio.create_task(app(scope, receive, send))
            await asyncio.wait_for(classify_started.wait(), timeout=5.0)
            disconnect_now.set()
            await asyncio.wait_for(classify_cancelled.wait(), timeout=5.0)
            await asyncio.wait_for(asgi_task, timeout=5.0)

        assert classify_cancelled.is_set()
        assert any(msg.get("type") == "http.response.start" and msg.get("status") == 200 for msg in sent_messages)
    finally:
        await _delete_detection(event_id)
