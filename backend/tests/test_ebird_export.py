import csv
import io
import uuid
from datetime import datetime
from unittest.mock import AsyncMock, Mock, patch

import httpx
import pytest
import pytest_asyncio

from app.config import settings
from app.database import get_db
from app.main import app
from app.services.taxonomy.taxonomy_service import taxonomy_service


@pytest_asyncio.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture(autouse=True)
def reset_auth_and_ebird_settings():
    original_auth_enabled = settings.auth.enabled
    original_public_enabled = settings.public_access.enabled
    original_ebird_enabled = settings.ebird.enabled
    original_ebird_api_key = settings.ebird.api_key
    original_ebird_locale = settings.ebird.locale
    original_lat = settings.location.latitude
    original_lng = settings.location.longitude
    original_state = getattr(settings.location, "state", None)
    original_country = getattr(settings.location, "country", None)

    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.location.latitude = 51.501
    settings.location.longitude = -0.142

    yield

    settings.auth.enabled = original_auth_enabled
    settings.public_access.enabled = original_public_enabled
    settings.ebird.enabled = original_ebird_enabled
    settings.ebird.api_key = original_ebird_api_key
    settings.ebird.locale = original_ebird_locale
    settings.location.latitude = original_lat
    settings.location.longitude = original_lng
    settings.location.state = original_state
    settings.location.country = original_country


@pytest_asyncio.fixture(autouse=True)
async def clear_detections():
    async with get_db() as db:
        await db.execute("DELETE FROM detections")
        await db.execute("DELETE FROM taxonomy_cache")
        await db.execute("DELETE FROM taxonomy_translations")
        await db.commit()
    yield
    async with get_db() as db:
        await db.execute("DELETE FROM detections")
        await db.execute("DELETE FROM taxonomy_cache")
        await db.execute("DELETE FROM taxonomy_translations")
        await db.commit()


async def _insert_detection(
    *,
    frigate_event: str,
    detection_time: datetime,
    score: float,
    display_name: str,
    scientific_name: str,
    common_name: str,
    taxa_id: int | None = None,
    camera_name: str = "feeder",
    is_hidden: bool = False,
    video_classification_provider: str | None = None,
    video_classification_backend: str | None = None,
) -> None:
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO detections (
                detection_time, detection_index, score, display_name, category_name,
                frigate_event, camera_name, is_hidden, scientific_name, common_name, taxa_id,
                video_classification_provider, video_classification_backend
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                detection_time,
                0,
                score,
                display_name,
                display_name,
                frigate_event,
                camera_name,
                1 if is_hidden else 0,
                scientific_name,
                common_name,
                taxa_id,
                video_classification_provider,
                video_classification_backend,
            ),
        )
        await db.commit()


async def _insert_taxonomy_cache(*, scientific_name: str, common_name: str, taxa_id: int) -> None:
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO taxonomy_cache (scientific_name, common_name, taxa_id, is_not_found)
            VALUES (?, ?, ?, 0)
            """,
            (scientific_name, common_name, taxa_id),
        )
        await db.commit()


async def _insert_taxonomy_translation(*, taxa_id: int, language_code: str, common_name: str) -> None:
    async with get_db() as db:
        await db.execute(
            """
            INSERT OR REPLACE INTO taxonomy_translations (taxa_id, language_code, common_name)
            VALUES (?, ?, ?)
            """,
            (taxa_id, language_code, common_name),
        )
        await db.commit()


def _read_csv_rows(payload: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(payload)))


@pytest.mark.asyncio
async def test_ebird_export_is_strict_19_column_csv_without_header(client: httpx.AsyncClient):
    settings.ebird.enabled = False
    settings.ebird.api_key = None

    event_id = f"evt-{uuid.uuid4().hex[:8]}"
    await _insert_detection(
        frigate_event=event_id,
        detection_time=datetime(2026, 3, 12, 7, 5, 22),
        score=0.8421,
        display_name="Localized Name",
        scientific_name="Turdus merula",
        common_name="Common Blackbird",
        camera_name="garden",
    )

    response = await client.get("/api/ebird/export")

    assert response.status_code == 200, response.text
    rows = _read_csv_rows(response.text)
    assert len(rows) == 1

    row = rows[0]
    assert len(row) == 19
    assert row[0] == "Common Blackbird"
    assert row[1] == "Turdus"
    assert row[2] == "merula"
    assert row[8] == "03/12/2026"
    assert row[9] == "07:05"
    assert row[10] == ""
    assert row[11] == ""
    assert row[12] == "Stationary"
    assert row[14] == "0"
    assert row[18] == "Exported from YA-WAMF; confidence 0.84"


@pytest.mark.asyncio
async def test_ebird_export_omits_hidden_detections(client: httpx.AsyncClient):
    settings.ebird.enabled = False
    settings.ebird.api_key = None

    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 12, 8, 0, 0),
        score=0.9,
        display_name="Hidden Bird",
        scientific_name="Parus major",
        common_name="Great Tit",
        is_hidden=True,
    )

    response = await client.get("/api/ebird/export")

    assert response.status_code == 200, response.text
    assert _read_csv_rows(response.text) == []


@pytest.mark.asyncio
async def test_ebird_export_filters_to_inclusive_requested_date_range(client: httpx.AsyncClient):
    settings.ebird.enabled = False
    settings.ebird.api_key = None

    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 11, 18, 0, 0),
        score=0.91,
        display_name="Bird One",
        scientific_name="Parus major",
        common_name="Great Tit",
    )
    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 12, 7, 30, 0),
        score=0.88,
        display_name="Bird Two",
        scientific_name="Turdus merula",
        common_name="Common Blackbird",
    )
    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 13, 8, 15, 0),
        score=0.8,
        display_name="Bird Three",
        scientific_name="Cyanistes caeruleus",
        common_name="Blue Tit",
    )

    response = await client.get("/api/ebird/export", params={"from": "2026-03-12", "to": "2026-03-13"})

    assert response.status_code == 200, response.text
    rows = _read_csv_rows(response.text)
    assert len(rows) == 2
    assert {(row[0], row[8]) for row in rows} == {
        ("Common Blackbird", "03/12/2026"),
        ("Blue Tit", "03/13/2026"),
    }


@pytest.mark.asyncio
async def test_ebird_export_supports_open_ended_date_range_filters(client: httpx.AsyncClient):
    settings.ebird.enabled = False
    settings.ebird.api_key = None

    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 10, 7, 0, 0),
        score=0.76,
        display_name="Bird One",
        scientific_name="Parus major",
        common_name="Great Tit",
    )
    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 12, 7, 30, 0),
        score=0.88,
        display_name="Bird Two",
        scientific_name="Turdus merula",
        common_name="Common Blackbird",
    )
    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 14, 8, 15, 0),
        score=0.8,
        display_name="Bird Three",
        scientific_name="Cyanistes caeruleus",
        common_name="Blue Tit",
    )

    from_response = await client.get("/api/ebird/export", params={"from": "2026-03-12"})
    to_response = await client.get("/api/ebird/export", params={"to": "2026-03-12"})

    assert from_response.status_code == 200, from_response.text
    assert to_response.status_code == 200, to_response.text

    from_rows = _read_csv_rows(from_response.text)
    to_rows = _read_csv_rows(to_response.text)

    assert {(row[0], row[8]) for row in from_rows} == {
        ("Common Blackbird", "03/12/2026"),
        ("Blue Tit", "03/14/2026"),
    }
    assert {(row[0], row[8]) for row in to_rows} == {
        ("Great Tit", "03/10/2026"),
        ("Common Blackbird", "03/12/2026"),
    }


@pytest.mark.asyncio
async def test_ebird_export_prefers_english_taxonomy_common_name_over_localized_detection_name(
    client: httpx.AsyncClient,
):
    settings.ebird.enabled = True
    settings.ebird.api_key = "test-token"
    settings.ebird.locale = "ru"

    taxa_id = 424242
    await _insert_taxonomy_cache(
        scientific_name="Turdus merula",
        common_name="Common Blackbird",
        taxa_id=taxa_id,
    )
    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 12, 9, 0, 0),
        score=0.77,
        display_name="Merel UI",
        scientific_name="Turdus merula",
        common_name="Amsel Localized",
        taxa_id=taxa_id,
    )

    response = await client.get("/api/ebird/export")

    assert response.status_code == 200, response.text
    rows = _read_csv_rows(response.text)
    assert len(rows) == 1
    assert rows[0][0] == "Common Blackbird"


@pytest.mark.asyncio
async def test_ebird_export_does_not_duplicate_rows_when_multiple_taxonomy_cache_entries_share_taxa_id(
    client: httpx.AsyncClient,
):
    settings.ebird.enabled = False
    settings.ebird.api_key = None

    taxa_id = 515151
    await _insert_taxonomy_cache(
        scientific_name="Turdus merula",
        common_name="Common Blackbird",
        taxa_id=taxa_id,
    )
    await _insert_taxonomy_cache(
        scientific_name="Merula merula",
        common_name="Blackbird Alias",
        taxa_id=taxa_id,
    )
    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 12, 10, 0, 0),
        score=0.81,
        display_name="Blackbird UI",
        scientific_name="Turdus merula",
        common_name="Localized Blackbird",
        taxa_id=taxa_id,
    )

    response = await client.get("/api/ebird/export")

    assert response.status_code == 200, response.text
    rows = _read_csv_rows(response.text)
    assert len(rows) == 1
    assert rows[0][0] == "Common Blackbird"


@pytest.mark.asyncio
async def test_ebird_export_rejects_invalid_date_query(client: httpx.AsyncClient):
    settings.ebird.enabled = False
    settings.ebird.api_key = None

    response = await client.get("/api/ebird/export", params={"from": "2026-13-40"})

    assert response.status_code == 400
    assert "Invalid date" in response.text


@pytest.mark.asyncio
async def test_ebird_export_rejects_inverted_date_range_query(client: httpx.AsyncClient):
    settings.ebird.enabled = False
    settings.ebird.api_key = None

    response = await client.get("/api/ebird/export", params={"from": "2026-03-13", "to": "2026-03-12"})

    assert response.status_code == 400
    assert "Invalid date range" in response.text


@pytest.mark.asyncio
async def test_ebird_export_tolerates_non_finite_score_metadata(client: httpx.AsyncClient):
    settings.ebird.enabled = False
    settings.ebird.api_key = None

    event_id = f"evt-{uuid.uuid4().hex[:8]}"
    await _insert_detection(
        frigate_event=event_id,
        detection_time=datetime(2026, 3, 12, 11, 0, 0),
        score=0.91,
        display_name="Bad Score Bird",
        scientific_name="Parus major",
        common_name="Great Tit",
    )
    async with get_db() as db:
        await db.execute(
            "UPDATE detections SET score = ? WHERE frigate_event = ?",
            ("bad-score", event_id),
        )
        await db.commit()

    response = await client.get("/api/ebird/export")

    assert response.status_code == 200, response.text
    rows = _read_csv_rows(response.text)
    assert len(rows) == 1
    assert rows[0][0] == "Great Tit"
    assert rows[0][18] == "Exported from YA-WAMF"


@pytest.mark.asyncio
async def test_ebird_export_uses_daily_duration_window_per_date(client: httpx.AsyncClient):
    settings.ebird.enabled = False
    settings.ebird.api_key = None

    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 12, 7, 5, 0),
        score=0.71,
        display_name="Bird One",
        scientific_name="Parus major",
        common_name="Great Tit",
    )
    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 12, 7, 47, 0),
        score=0.74,
        display_name="Bird Two",
        scientific_name="Parus major",
        common_name="Great Tit",
    )

    response = await client.get("/api/ebird/export", params={"from": "2026-03-12", "to": "2026-03-12"})

    assert response.status_code == 200, response.text
    rows = _read_csv_rows(response.text)
    # Two Great Tit detections on the same date/camera aggregate into one checklist row.
    assert len(rows) == 1
    assert rows[0][0] == "Great Tit"
    assert rows[0][3] == "1"  # conservative checklist export count
    assert rows[0][9] == "07:05"  # checklist start = earliest detection
    assert rows[0][14] == "42"  # duration = span from 07:05 to 07:47


@pytest.mark.asyncio
async def test_ebird_export_computes_duration_per_exported_date_bucket(client: httpx.AsyncClient):
    settings.ebird.enabled = False
    settings.ebird.api_key = None

    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 11, 6, 0, 0),
        score=0.55,
        display_name="Older Bird",
        scientific_name="Parus major",
        common_name="Great Tit",
    )
    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 11, 6, 10, 0),
        score=0.65,
        display_name="Older Bird Two",
        scientific_name="Parus major",
        common_name="Great Tit",
    )
    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 12, 7, 0, 0),
        score=0.75,
        display_name="Newer Bird",
        scientific_name="Turdus merula",
        common_name="Common Blackbird",
    )
    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 12, 7, 45, 0),
        score=0.85,
        display_name="Newer Bird Two",
        scientific_name="Turdus merula",
        common_name="Common Blackbird",
    )

    response = await client.get("/api/ebird/export")

    assert response.status_code == 200, response.text
    rows = _read_csv_rows(response.text)
    # 2 Great Tit on 03/11 + 2 Common Blackbird on 03/12 → 2 aggregated rows
    assert len(rows) == 2
    by_date = {row[8]: row for row in rows}
    # 03/11: Great Tit checklist starts 06:00, duration = 10 min (06:00→06:10)
    assert by_date["03/11/2026"][0] == "Great Tit"
    assert by_date["03/11/2026"][3] == "1"
    assert by_date["03/11/2026"][9] == "06:00"
    assert by_date["03/11/2026"][14] == "10"
    # 03/12: Common Blackbird checklist starts 07:00, duration = 45 min (07:00→07:45)
    assert by_date["03/12/2026"][0] == "Common Blackbird"
    assert by_date["03/12/2026"][3] == "1"
    assert by_date["03/12/2026"][9] == "07:00"
    assert by_date["03/12/2026"][14] == "45"


@pytest.mark.asyncio
async def test_ebird_export_includes_available_runtime_metadata_in_submission_comments(client: httpx.AsyncClient):
    settings.ebird.enabled = False
    settings.ebird.api_key = None

    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 12, 12, 0, 0),
        score=0.953,
        display_name="Metadata Bird",
        scientific_name="Turdus merula",
        common_name="Common Blackbird",
        video_classification_provider="intel_gpu",
        video_classification_backend="openvino",
    )

    response = await client.get("/api/ebird/export")

    assert response.status_code == 200, response.text
    rows = _read_csv_rows(response.text)
    assert len(rows) == 1
    assert rows[0][18] == "Exported from YA-WAMF; provider intel_gpu; backend openvino; confidence 0.95"


@pytest.mark.asyncio
async def test_ebird_export_uses_configured_state_and_country_when_present(client: httpx.AsyncClient):
    settings.ebird.enabled = False
    settings.ebird.api_key = None
    settings.location.state = "California"
    settings.location.country = "United States"

    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 12, 12, 30, 0),
        score=0.88,
        display_name="Region Bird",
        scientific_name="Turdus merula",
        common_name="Common Blackbird",
    )

    response = await client.get("/api/ebird/export")

    assert response.status_code == 200, response.text
    rows = _read_csv_rows(response.text)
    assert len(rows) == 1
    assert rows[0][10] == "California"
    assert rows[0][11] == "United States"


@pytest.mark.asyncio
async def test_ebird_export_excludes_unknown_bird_rows(client: httpx.AsyncClient):
    settings.ebird.enabled = False
    settings.ebird.api_key = None

    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 12, 12, 30, 0),
        score=0.51,
        display_name="Unknown Bird",
        scientific_name="Unknown Bird",
        common_name="Unknown Bird",
    )

    response = await client.get("/api/ebird/export")

    assert response.status_code == 200, response.text
    assert _read_csv_rows(response.text) == []


class _ExportEvidenceResolver:
    """Catalogue evidence: index 0 of artifact 7 is a bird, index 1 a squirrel.

    Like the real resolver, an output's group only counts when it binds to
    the row's current scientific name; a corrected identity no longer
    matches the output that produced the original name."""

    _OUTPUT_NAMES = {0: "Cyanistes caeruleus", 1: "Sciurus carolinensis"}

    def ensure_loaded(self) -> bool:
        return True

    def model_sha256_for_artifact_id(self, artifact_id):
        return "a" * 64 if artifact_id == 7 else None

    def cached_output_group(self, model_sha256, output_index, label):
        if self._OUTPUT_NAMES.get(output_index) != label:
            return "unknown"
        return {0: "bird", 1: "nonbird"}.get(output_index, "unknown")

    def cached_species_group(self, scientific_name):
        return {"Cyanistes caeruleus": "bird", "Sciurus carolinensis": "nonbird"}.get(
            str(scientific_name or ""), "unknown"
        )


async def _set_export_provenance(frigate_event: str, *, manual_tagged: bool, artifact_id, output_index) -> None:
    async with get_db() as db:
        await db.execute(
            "UPDATE detections SET manual_tagged = ?, model_artifact_id = ?, model_output_index = ? WHERE frigate_event = ?",
            (1 if manual_tagged else 0, artifact_id, output_index, frigate_event),
        )
        await db.commit()


@pytest.mark.asyncio
async def test_ebird_export_excludes_positively_evidenced_nonbirds_but_keeps_owner_corrections(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    from app.routers import ebird as ebird_router

    monkeypatch.setattr(ebird_router, "species_catalog_resolver", _ExportEvidenceResolver(), raising=False)
    when = datetime(2026, 3, 12, 12, 30, 0)

    bird = f"evt-{uuid.uuid4().hex[:8]}"
    await _insert_detection(
        frigate_event=bird,
        detection_time=when,
        score=0.9,
        display_name="Blue Tit",
        scientific_name="Cyanistes caeruleus",
        common_name="Blue Tit",
    )
    await _set_export_provenance(bird, manual_tagged=False, artifact_id=7, output_index=0)

    squirrel = f"evt-{uuid.uuid4().hex[:8]}"
    await _insert_detection(
        frigate_event=squirrel,
        detection_time=when,
        score=0.9,
        display_name="Eastern Gray Squirrel",
        scientific_name="Sciurus carolinensis",
        common_name="Eastern Gray Squirrel",
    )
    await _set_export_provenance(squirrel, manual_tagged=False, artifact_id=7, output_index=1)

    confirmed_squirrel = f"evt-{uuid.uuid4().hex[:8]}"
    await _insert_detection(
        frigate_event=confirmed_squirrel,
        detection_time=when,
        score=0.9,
        display_name="Eastern Gray Squirrel",
        scientific_name="Sciurus carolinensis",
        common_name="Eastern Gray Squirrel",
        camera_name="garden",
    )
    # Confirming an unchanged identity is also manual_tagged; the evidence
    # still binds to the current name, so it stays out.
    await _set_export_provenance(confirmed_squirrel, manual_tagged=True, artifact_id=7, output_index=1)

    corrected = f"evt-{uuid.uuid4().hex[:8]}"
    await _insert_detection(
        frigate_event=corrected,
        detection_time=when,
        score=0.9,
        display_name="Blue Tit",
        scientific_name="Cyanistes caeruleus",
        common_name="Blue Tit",
    )
    # The owner corrected what the squirrel output produced; the stale
    # model index must not veto their current identity.
    await _set_export_provenance(corrected, manual_tagged=True, artifact_id=7, output_index=1)

    uncatalogued = f"evt-{uuid.uuid4().hex[:8]}"
    await _insert_detection(
        frigate_event=uncatalogued,
        detection_time=when,
        score=0.9,
        display_name="House Sparrow",
        scientific_name="Passer domesticus",
        common_name="House Sparrow",
    )

    response = await client.get("/api/ebird/export")

    assert response.status_code == 200, response.text
    assert "Squirrel" not in response.text
    assert "Sciurus" not in response.text
    names = [row[0] for row in _read_csv_rows(response.text)]
    assert sorted(names) == ["Blue Tit", "House Sparrow"], names
    assert "House Sparrow" in names, "absent evidence must not prove a non-bird"


@pytest.mark.asyncio
async def test_ebird_export_falls_back_to_scientific_name_when_common_name_missing(client: httpx.AsyncClient):
    """When all stored names are non-ASCII and iNaturalist is unavailable,
    the exporter should fall back to the scientific name rather than crashing."""
    settings.ebird.enabled = False
    settings.ebird.api_key = None

    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 12, 13, 0, 0),
        score=0.96,
        display_name="Большая синица",
        scientific_name="Parus major",
        common_name="Большая синица",
    )

    # Simulate iNaturalist being unreachable so the enrichment pass finds nothing —
    # the exporter must still fall back to scientific name gracefully.
    with (
        patch.object(
            taxonomy_service,
            "get_names",
            new_callable=AsyncMock,
            return_value={"scientific_name": "Parus major", "common_name": None, "taxa_id": None},
        ),
        patch.object(taxonomy_service, "get_localized_common_name", new_callable=AsyncMock, return_value=None),
    ):
        response = await client.get("/api/ebird/export")

    assert response.status_code == 200, response.text
    rows = _read_csv_rows(response.text)
    assert len(rows) == 1
    # Should fall back to scientific name in the common name column (index 0)
    assert rows[0][0] == "Parus major"
    # Species comment (column 4) and submission comment (column 18) should annotate the fallback
    assert "common name unavailable" in rows[0][4]
    assert "common name unavailable" in rows[0][18]


@pytest.mark.asyncio
async def test_ebird_export_range_filter_still_applies_after_strict_row_suppression(client: httpx.AsyncClient):
    settings.ebird.enabled = False
    settings.ebird.api_key = None

    taxa_id = 737373
    await _insert_taxonomy_cache(
        scientific_name="Parus major",
        common_name="Great Tit",
        taxa_id=taxa_id,
    )
    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 11, 7, 0, 0),
        score=0.9,
        display_name="Большая синица",
        scientific_name="Parus major",
        common_name="Большая синица",
        taxa_id=taxa_id,
    )
    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 12, 7, 0, 0),
        score=0.55,
        display_name="Unknown Bird",
        scientific_name="Unknown Bird",
        common_name="Unknown Bird",
    )
    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 13, 7, 0, 0),
        score=0.9,
        display_name="Большая синица",
        scientific_name="Parus major",
        common_name="Большая синица",
        taxa_id=taxa_id,
    )

    response = await client.get("/api/ebird/export", params={"from": "2026-03-12", "to": "2026-03-13"})

    assert response.status_code == 200, response.text
    rows = _read_csv_rows(response.text)
    assert len(rows) == 1
    assert rows[0][0] == "Great Tit"
    assert rows[0][8] == "03/13/2026"


@pytest.mark.asyncio
async def test_ebird_export_uses_taxonomy_translations_english_when_cache_is_localized(
    client: httpx.AsyncClient,
):
    """When taxonomy_cache holds a localized (non-ASCII) name and taxonomy_translations
    has an English entry, the export must use the English translation rather than
    falling back to the scientific name.  This is the real-world scenario for Russian
    (or any non-Latin-script) locale users whose taxonomy_cache is populated in their
    native language.
    """
    settings.ebird.enabled = False
    settings.ebird.api_key = None

    taxa_id = 848484
    # taxonomy_cache has the Russian name — no English entry here
    await _insert_taxonomy_cache(
        scientific_name="Parus major",
        common_name="Большая синица",
        taxa_id=taxa_id,
    )
    # taxonomy_translations has the English name
    await _insert_taxonomy_translation(taxa_id=taxa_id, language_code="en", common_name="Great Tit")

    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 18, 8, 0, 0),
        score=0.94,
        display_name="Большая синица",
        scientific_name="Parus major",
        common_name="Большая синица",
        taxa_id=taxa_id,
    )

    response = await client.get("/api/ebird/export")

    assert response.status_code == 200, response.text
    rows = _read_csv_rows(response.text)
    assert len(rows) == 1
    # Must resolve to the English translation, not "Parus major"
    assert rows[0][0] == "Great Tit"


@pytest.mark.asyncio
async def test_ebird_export_aggregates_species_within_checklist(client: httpx.AsyncClient):
    """Multiple species on the same date/camera produce one row each; same species aggregates."""
    settings.ebird.enabled = False
    settings.ebird.api_key = None

    # 3 Great Tit + 1 Blackbird on same date/camera
    for i in range(3):
        await _insert_detection(
            frigate_event=f"evt-gt-{uuid.uuid4().hex[:8]}",
            detection_time=datetime(2026, 3, 15, 8, 0 + i * 10, 0),
            score=0.70 + i * 0.05,
            display_name="Great Tit",
            scientific_name="Parus major",
            common_name="Great Tit",
        )
    await _insert_detection(
        frigate_event=f"evt-bb-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 15, 8, 15, 0),
        score=0.92,
        display_name="Common Blackbird",
        scientific_name="Turdus merula",
        common_name="Common Blackbird",
    )

    response = await client.get("/api/ebird/export")

    assert response.status_code == 200, response.text
    rows = _read_csv_rows(response.text)
    assert len(rows) == 2
    by_species = {row[0]: row for row in rows}
    # Great Tit: aggregated row keeps the best score but conservative count=1
    assert by_species["Great Tit"][3] == "1"
    assert by_species["Great Tit"][9] == "08:00"
    assert by_species["Great Tit"][4] == "AI confidence 0.80"
    # Common Blackbird: count=1, start=08:00 (checklist start is earliest across all species)
    assert by_species["Common Blackbird"][3] == "1"
    # Both share the same checklist duration (span of all detections: 08:00→08:20 = 20 min)
    assert by_species["Great Tit"][14] == "20"
    assert by_species["Common Blackbird"][14] == "20"


@pytest.mark.asyncio
async def test_ebird_export_separates_checklists_by_camera(client: httpx.AsyncClient):
    """Same species on the same date but different cameras produce separate checklist rows."""
    settings.ebird.enabled = False
    settings.ebird.api_key = None

    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 16, 9, 0, 0),
        score=0.88,
        display_name="Great Tit",
        scientific_name="Parus major",
        common_name="Great Tit",
        camera_name="feeder_front",
    )
    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 16, 9, 5, 0),
        score=0.91,
        display_name="Great Tit",
        scientific_name="Parus major",
        common_name="Great Tit",
        camera_name="feeder_back",
    )

    response = await client.get("/api/ebird/export")

    assert response.status_code == 200, response.text
    rows = _read_csv_rows(response.text)
    assert len(rows) == 2
    locations = {row[5] for row in rows}
    assert locations == {"Home (feeder_front)", "Home (feeder_back)"}
    # Each is count=1 since they're separate checklists
    assert all(row[3] == "1" for row in rows)


@pytest.mark.asyncio
async def test_ebird_export_uses_taxonomy_translations_english_via_scientific_name_join(
    client: httpx.AsyncClient,
):
    """English name should be found via the scientific_name → taxonomy_cache → taxa_id
    → taxonomy_translations chain even when the detection has no taxa_id stored.
    """
    settings.ebird.enabled = False
    settings.ebird.api_key = None

    taxa_id = 919191
    await _insert_taxonomy_cache(
        scientific_name="Cyanistes caeruleus",
        common_name="Лазоревка",  # Russian — localized
        taxa_id=taxa_id,
    )
    await _insert_taxonomy_translation(taxa_id=taxa_id, language_code="en", common_name="Eurasian Blue Tit")

    await _insert_detection(
        frigate_event=f"evt-{uuid.uuid4().hex[:8]}",
        detection_time=datetime(2026, 3, 18, 9, 0, 0),
        score=0.91,
        display_name="Лазоревка",
        scientific_name="Cyanistes caeruleus",
        common_name="Лазоревка",
        taxa_id=None,  # no taxa_id stored on detection — must resolve via sci_name chain
    )

    response = await client.get("/api/ebird/export")

    assert response.status_code == 200, response.text
    rows = _read_csv_rows(response.text)
    assert len(rows) == 1
    assert rows[0][0] == "Eurasian Blue Tit"


@pytest.mark.asyncio
@pytest.mark.parametrize("guest_token", [False, True])
async def test_precise_export_rejects_guests_before_reading_private_history(client, monkeypatch, guest_token):
    from app.auth import AuthLevel, create_access_token
    from app.routers import ebird

    monkeypatch.setattr(settings.auth, "enabled", True)
    monkeypatch.setattr(settings.public_access, "enabled", True)
    monkeypatch.setattr(settings.public_access, "show_camera_names", False)
    monkeypatch.setattr(settings.public_access, "show_historical_days", 1)
    monkeypatch.setattr(settings.public_access, "location_precision", "approximate")
    await _insert_detection(
        frigate_event="private-export-fixture",
        detection_time=datetime(2020, 1, 1),
        score=0.9,
        display_name="European Robin",
        scientific_name="Erithacus rubecula",
        common_name="European Robin",
        camera_name="private-fixture-camera",
    )
    load = Mock()
    monkeypatch.setattr(ebird.species_catalog_resolver, "ensure_loaded", load)
    headers = (
        {"Authorization": f"Bearer {create_access_token('guest', auth_level=AuthLevel.GUEST)}"} if guest_token else {}
    )
    response = await client.get("/api/ebird/export", headers=headers)
    assert response.status_code == 403
    assert "private-fixture-camera" not in response.text
    assert "51.501" not in response.text
    load.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["owner", "legacy_header", "legacy_query", "auth_disabled"])
async def test_precise_export_preserves_authorized_offline_access(client, monkeypatch, mode):
    from app.auth import create_access_token

    monkeypatch.setattr(settings.auth, "enabled", mode != "auth_disabled")
    monkeypatch.setattr(settings.public_access, "enabled", mode in {"owner", "auth_disabled"})
    monkeypatch.setattr(settings, "api_key", "DUMMY-EXPORT-LEGACY-KEY")
    monkeypatch.setattr(settings.ebird, "enabled", False)
    monkeypatch.setattr(settings.ebird, "api_key", None)
    await _insert_detection(
        frigate_event="owner-export-fixture",
        detection_time=datetime(2020, 1, 1),
        score=0.9,
        display_name="European Robin",
        scientific_name="Erithacus rubecula",
        common_name="European Robin",
        camera_name="private-fixture-camera",
    )
    headers = {"Authorization": f"Bearer {create_access_token('owner')}"} if mode == "owner" else {}
    if mode == "legacy_header":
        headers["X-API-Key"] = "DUMMY-EXPORT-LEGACY-KEY"
    params = {"api_key": "DUMMY-EXPORT-LEGACY-KEY"} if mode == "legacy_query" else {}
    response = await client.get("/api/ebird/export", headers=headers, params=params)
    assert response.status_code == 200
    assert "private-fixture-camera" in response.text
    assert "51.501" in response.text
    assert "01/01/2020" in response.text


@pytest.mark.asyncio
async def test_precise_export_requires_authentication_when_private(client, monkeypatch):
    monkeypatch.setattr(settings.auth, "enabled", True)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    response = await client.get("/api/ebird/export")
    assert response.status_code == 401


@pytest.mark.asyncio
@pytest.mark.usefixtures("history_pool")
async def test_ebird_export_holds_no_database_connection_while_it_looks_names_up_or_downloads(monkeypatch):
    """A slow name lookup or a slow download must not keep one of the pool's connections."""
    from fastapi import Request

    from app import database
    from app.routers.ebird import export_ebird_csv

    for index, species in enumerate(("Turdus merula", "Erithacus rubecula")):
        await _insert_detection(
            frigate_event=f"evt-hold-{index}",
            detection_time=datetime(2026, 3, 12 + index, 7, 5, 22),
            score=0.9,
            display_name=species,
            scientific_name=species,
            common_name=species,
        )
    held = []

    async def get_names(name):
        held.append(len(database._db_pool._checked_out))
        return {"scientific_name": name, "common_name": "English Name", "taxa_id": None}

    monkeypatch.setattr(taxonomy_service, "get_names", get_names)
    before = len(database._db_pool._checked_out)
    route = export_ebird_csv
    while hasattr(route, "__wrapped__"):
        route = route.__wrapped__
    request = Request({"type": "http", "method": "GET", "path": "/", "headers": [], "query_string": b""})

    response = await route(**_export_arguments(route, request))
    assert await anext(response.body_iterator)
    held.append(len(database._db_pool._checked_out))
    await response.body_iterator.aclose()

    assert held == [before] * 3


def _export_arguments(route, request):
    import inspect

    from app.auth import AuthContext, AuthLevel

    values = {"request": request, "auth": AuthContext(auth_level=AuthLevel.OWNER, username="owner")}
    return {name: values.get(name) for name in inspect.signature(route).parameters}
