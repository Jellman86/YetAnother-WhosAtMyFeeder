"""Backend tests for one-step pending Garden naming and non-mutating Garden second opinion."""

from __future__ import annotations

import io
from datetime import timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from PIL import Image

from app.config import settings
from app.database import get_db
from app.main import app
from app.models.garden import GardenSpecies
from app.repositories.garden_repository import GardenRepository
from app.services.ai_service import ai_service
from app.services.garden_capture_service import garden_capture_service
from app.services.garden_crop_service import garden_crop_service
from app.services.garden_identification import (
    _parse_ai_garden_candidates,
    garden_identification_service,
)
from app.services.garden_media_cache import garden_media_cache
from app.utils.api_datetime import utc_naive_now

pytestmark = pytest.mark.usefixtures("history_pool")


@pytest_asyncio.fixture(autouse=True)
async def clean_garden():
    async with get_db() as db:
        for table in (
            "garden_owner_identifications",
            "garden_domestic_routes",
            "garden_saved_crops",
            "garden_kept_media",
            "garden_automatic_checks",
            "garden_identifications",
            "garden_motion_sources",
            "garden_captures",
        ):
            await db.execute(f"DELETE FROM {table}")
        await db.commit()
    yield
    async with get_db() as db:
        for table in (
            "garden_owner_identifications",
            "garden_domestic_routes",
            "garden_saved_crops",
            "garden_kept_media",
            "garden_automatic_checks",
            "garden_identifications",
            "garden_motion_sources",
            "garden_captures",
        ):
            await db.execute(f"DELETE FROM {table}")
        await db.commit()


def _sample_jpeg() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (128, 96), color=(64, 120, 72)).save(out, format="JPEG")
    return out.getvalue()


async def _seed_pending(capture_id: str, *, has_snapshot: int = 1) -> str:
    observed_at = (utc_naive_now() - timedelta(minutes=5)).isoformat()
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO garden_captures (
                id, event_key, frigate_event, camera, label, observed_at, status, has_snapshot, automation_overridden
            )
            VALUES (?, ?, ?, 'greenhousecam', 'animal', ?, 'pending', ?, 0)
            """,
            (capture_id, f"key-{capture_id}", f"evt-{capture_id}", observed_at, has_snapshot),
        )
        await db.commit()
        capture = await GardenRepository(db).get(capture_id)
        assert capture is not None
        return capture.review_token


@pytest.mark.asyncio
async def test_rename_species_confirms_and_names_pending_capture_in_one_step(monkeypatch):
    token = await _seed_pending("pending-goat-1", has_snapshot=1)
    goat = GardenSpecies(species_id=4242, name="Domestic Goat", scientific_name="Capra hircus")
    monkeypatch.setattr(
        garden_identification_service.catalog,
        "owner_species",
        lambda species_id=None, query=None, language="en": [goat] if species_id == 4242 else [],
    )
    collected_crops: list[str] = []
    collected_media: list[str] = []

    async def fake_crop_collect(cid: str):
        collected_crops.append(cid)

    async def fake_media_collect(cid: str):
        collected_media.append(cid)

    monkeypatch.setattr(garden_crop_service, "collect", fake_crop_collect)
    monkeypatch.setattr(garden_media_cache, "collect", fake_media_collect)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.put(
            "/api/garden/pending-goat-1/species",
            json={"species_id": 4242, "review_token": token},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "confirmed"
        assert body["owner_identification"]["species_id"] == 4242
        assert body["owner_identification"]["name"] == "Domestic Goat"
        assert body["automatic_check_overridden"] is True

    assert collected_crops == ["pending-goat-1"]
    assert collected_media == ["pending-goat-1"]


@pytest.mark.asyncio
async def test_rename_species_refuses_pending_capture_without_photo(monkeypatch):
    token = await _seed_pending("pending-no-photo", has_snapshot=0)
    goat = GardenSpecies(species_id=4242, name="Domestic Goat", scientific_name="Capra hircus")
    monkeypatch.setattr(
        garden_identification_service.catalog,
        "owner_species",
        lambda species_id=None, query=None, language="en": [goat] if species_id == 4242 else [],
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.put(
            "/api/garden/pending-no-photo/species",
            json={"species_id": 4242, "review_token": token},
        )
        assert resp.status_code == 409


@pytest.mark.asyncio
async def test_garden_second_opinion_ai_works_on_pending_without_mutating_and_resolves_catalog(monkeypatch):
    await _seed_pending("ai-goat-1", has_snapshot=1)
    monkeypatch.setattr(settings.llm, "enabled", True)
    monkeypatch.setattr(settings.llm, "provider", "openrouter")
    monkeypatch.setattr(settings.llm, "model", "google/gemini-2.5-flash")
    monkeypatch.setattr(settings.llm, "api_key", "test-key")

    sample_bytes = _sample_jpeg()

    async def fake_snapshot(capture_id: str) -> bytes:
        assert capture_id == "ai-goat-1"
        return sample_bytes

    async def fake_analyze_images(prompt: str, images: list[tuple[bytes, str]], feature: str = "analysis") -> str:
        assert len(images) >= 1
        assert "CANDIDATES:" in prompt
        return (
            "The animal has a pale coat, upright ears, and stocky build typical of a goat in a paddock.\n"
            "CANDIDATES: Domestic Goat (Capra hircus) | Domestic Sheep (Ovis aries)"
        )

    goat = GardenSpecies(species_id=4242, name="Domestic Goat", scientific_name="Capra hircus")
    sheep = GardenSpecies(species_id=4243, name="Domestic Sheep", scientific_name="Ovis aries")

    def fake_owner_species(species_id=None, query=None, language="en"):
        if query and "capra" in query.casefold():
            return [goat]
        if query and "ovis" in query.casefold():
            return [sheep]
        return []

    monkeypatch.setattr(garden_capture_service, "snapshot", fake_snapshot)
    monkeypatch.setattr(ai_service, "analyze_images", fake_analyze_images)
    monkeypatch.setattr(garden_identification_service.catalog, "owner_species", fake_owner_species)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        status_resp = await client.get("/api/garden/identification")
        assert status_resp.status_code == 200
        assert status_resp.json()["llm_ready"] is True
        assert "openrouter" in status_resp.json()["llm_label"]

        resp = await client.post("/api/garden/ai-goat-1/second-opinion", json={"source": "ai"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["source"] == "ai"
        assert "pale coat" in data["summary"]
        assert "CANDIDATES:" not in data["summary"]
        assert [c["species_id"] for c in data["candidates"]] == [4242, 4243]
        assert data["candidates"][0]["name"] == "Domestic Goat"

    # Must NOT have mutated the pending capture
    async with get_db() as db:
        after = await GardenRepository(db).get("ai-goat-1")
        assert after is not None
        assert after.status == "pending"
        assert after.owner_identification is None


@pytest.mark.asyncio
async def test_garden_second_opinion_ai_surfaces_provider_error_cleanly(monkeypatch):
    from app.services.ai_service import AIAnalysisError

    await _seed_pending("ai-error-1", has_snapshot=1)
    monkeypatch.setattr(settings.llm, "enabled", True)
    monkeypatch.setattr(settings.llm, "provider", "openrouter")
    monkeypatch.setattr(settings.llm, "model", "openrouter/free")
    monkeypatch.setattr(settings.llm, "api_key", "test-key")

    sample_bytes = _sample_jpeg()

    async def fake_snapshot(capture_id: str) -> bytes:
        assert capture_id == "ai-error-1"
        return sample_bytes

    async def fake_analyze_images(prompt: str, images: list[tuple[bytes, str]], feature: str = "analysis"):
        return AIAnalysisError(
            "No provider is currently available for 'openrouter/free'.",
            http_status_hint=503,
            retryable=True,
        )

    monkeypatch.setattr(garden_capture_service, "snapshot", fake_snapshot)
    monkeypatch.setattr(ai_service, "analyze_images", fake_analyze_images)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post("/api/garden/ai-error-1/second-opinion", json={"source": "ai"})
        assert resp.status_code == 503
        assert resp.json()["detail"] == "No provider is currently available for 'openrouter/free'."


def test_parse_ai_garden_candidates_handles_variants():
    summary, items = _parse_ai_garden_candidates(
        "Small reddish mammal with bushy tail.\nCANDIDATES: Red Fox (Vulpes vulpes) | Domestic Cat (Felis catus)"
    )
    assert summary == "Small reddish mammal with bushy tail."
    assert items == [("Red Fox", "Vulpes vulpes"), ("Domestic Cat", "Felis catus")]

    summary_none, items_none = _parse_ai_garden_candidates("Only moving foliage visible.\nCANDIDATES: none")
    assert summary_none == "Only moving foliage visible."
    assert items_none == []
