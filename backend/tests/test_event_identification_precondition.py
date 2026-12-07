"""A decision taken on a visit as it was shown must not overwrite a newer one.

The review queue works from a snapshot. If another tab corrects the visit first, a late
"Confirm" from the snapshot would put the old species back. The request names the
identification it was shown; the write happens only while the stored identification
still matches, in one conditional UPDATE, and otherwise the server answers 409 with what
the visit says now.
"""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch
import uuid

import httpx
import pytest
import pytest_asyncio

from app.config import settings
from app.database import get_db
from app.main import app
from app.repositories.detection_repository import DetectionRepository

pytestmark = pytest.mark.usefixtures("history_pool")


@pytest_asyncio.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture(autouse=True)
def open_owner_access():
    original_auth_enabled = settings.auth.enabled
    original_public_enabled = settings.public_access.enabled
    settings.auth.enabled = False
    settings.public_access.enabled = False
    yield
    settings.auth.enabled = original_auth_enabled
    settings.public_access.enabled = original_public_enabled


async def _seed(
    event_id: str,
    name: str = "Eurasian Bullfinch",
    scientific: str | None = "Pyrrhula pyrrhula",
    *,
    category_name: str | None = None,
    common_name: str | None = None,
    taxa_id: int | None = None,
) -> None:
    now = datetime.now(timezone.utc).isoformat(sep=" ")
    stored_category = category_name if category_name is not None else (scientific or name)
    stored_common = common_name if common_name is not None else (name if scientific is not None else None)
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO detections (
                detection_time, detection_index, score, display_name, category_name,
                frigate_event, camera_name, is_hidden, manual_tagged, scientific_name, common_name, taxa_id
            ) VALUES (?, 1, 0.57, ?, ?, ?, 'feeder', 0, 0, ?, ?, ?)
            """,
            (now, name, stored_category, event_id, scientific, stored_common, taxa_id),
        )
        await db.commit()


async def _background_identify(
    event_id: str,
    name: str,
    scientific: str,
    *,
    taxa_id: int | None = None,
) -> None:
    """A background worker identification written without setting manual_tagged."""
    async with get_db() as db:
        await db.execute(
            """UPDATE detections SET display_name = ?, category_name = ?, scientific_name = ?,
               common_name = ?, taxa_id = ?, manual_tagged = 0 WHERE frigate_event = ?""",
            (name, scientific, scientific, name, taxa_id, event_id),
        )
        await db.commit()


async def _correct_elsewhere(event_id: str, name: str, scientific: str) -> None:
    """Another tab's correction, written as the manual tag writes it."""
    async with get_db() as db:
        await db.execute(
            """UPDATE detections SET display_name = ?, category_name = ?, scientific_name = ?,
               common_name = ?, manual_tagged = 1 WHERE frigate_event = ?""",
            (name, scientific, scientific, name, event_id),
        )
        await db.commit()


async def _stored(event_id: str) -> tuple:
    async with get_db() as db:
        async with db.execute(
            "SELECT display_name, category_name, manual_tagged FROM detections WHERE frigate_event = ?",
            (event_id,),
        ) as cursor:
            return await cursor.fetchone()


async def _cleanup(event_id: str) -> None:
    async with get_db() as db:
        await db.execute("DELETE FROM classification_feedback WHERE frigate_event = ?", (event_id,))
        await db.execute("DELETE FROM detections WHERE frigate_event = ?", (event_id,))
        await db.commit()


def _quiet_services():
    return (
        patch("app.routers.events.taxonomy_service.get_names", new=AsyncMock(return_value={})),
        patch("app.routers.events.audio_service.correlate_species", new=AsyncMock(return_value=(False, None, None))),
        patch("app.routers.events.broadcaster.broadcast", new=AsyncMock()),
    )


@pytest.mark.asyncio
async def test_confirm_applies_while_the_shown_identification_still_stands(client: httpx.AsyncClient):
    event_id = f"precondition-{uuid.uuid4().hex[:10]}"
    await _seed(event_id)
    try:
        names, audio, broadcast = _quiet_services()
        with names, audio, broadcast:
            response = await client.patch(
                f"/api/events/{event_id}",
                json={"display_name": "Eurasian Bullfinch", "expected_category_name": "Pyrrhula pyrrhula"},
            )
        assert response.status_code == 200, response.text
        assert response.json()["manual_tagged"] is True
        assert await _stored(event_id) == ("Eurasian Bullfinch", "Pyrrhula pyrrhula", 1)
    finally:
        await _cleanup(event_id)


@pytest.mark.asyncio
async def test_a_stale_confirm_is_refused_and_says_what_the_visit_reads_now(client: httpx.AsyncClient):
    event_id = f"precondition-{uuid.uuid4().hex[:10]}"
    await _seed(event_id)
    try:
        await _correct_elsewhere(event_id, "Common Chaffinch", "Fringilla coelebs")
        names, audio, broadcast = _quiet_services()
        with names, audio, broadcast as mock_broadcast:
            response = await client.patch(
                f"/api/events/{event_id}",
                json={"display_name": "Eurasian Bullfinch", "expected_category_name": "Pyrrhula pyrrhula"},
            )
        assert response.status_code == 409, response.text
        detail = response.json()["detail"]
        assert detail["code"] == "identification_changed"
        assert "changed elsewhere" in detail["message"]
        assert "Common Chaffinch" in detail["message"]
        assert detail["current"]["display_name"] == "Common Chaffinch"
        assert detail["current"]["category_name"] == "Fringilla coelebs"
        assert detail["current"]["manual_tagged"] is True
        mock_broadcast.assert_not_awaited()
        # The newer correction stands.
        assert await _stored(event_id) == ("Common Chaffinch", "Fringilla coelebs", 1)
    finally:
        await _cleanup(event_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("requested_species", ["Parus major", "Great Tit"])
async def test_same_species_pick_after_background_identification_confirms_instead_of_conflicting(
    client: httpx.AsyncClient, requested_species: str
):
    """When the background worker already named the same species the owner picked, confirm it (#1232)."""
    event_id = f"precondition-{uuid.uuid4().hex[:10]}"
    await _seed(event_id, name="Unknown Bird", scientific=None, category_name="Unknown Bird")
    try:
        await _background_identify(event_id, "Great Tit", "Parus major", taxa_id=13094)
        names, audio, broadcast = _quiet_services()
        with names, audio as mock_audio, broadcast as mock_broadcast:
            response = await client.patch(
                f"/api/events/{event_id}",
                json={"display_name": requested_species, "expected_category_name": "Unknown Bird"},
            )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["status"] == "unchanged"
        assert payload["manual_tagged"] is True
        assert payload["new_species"] == "Great Tit"
        assert payload["category_name"] == "Parus major"
        assert isinstance(payload["undo_token"], str)
        mock_audio.assert_not_awaited()
        mock_broadcast.assert_awaited_once()
        assert mock_broadcast.await_args.args[0]["data"]["manual_tagged"] is True
        assert await _stored(event_id) == ("Great Tit", "Parus major", 1)
        async with get_db() as db:
            async with db.execute(
                "SELECT COUNT(*) FROM classification_feedback WHERE frigate_event = ?", (event_id,)
            ) as cursor:
                assert (await cursor.fetchone())[0] == 0
    finally:
        await _cleanup(event_id)


@pytest.mark.asyncio
async def test_same_species_pick_matching_by_taxa_id_after_background_identification_confirms(
    client: httpx.AsyncClient,
):
    """A localized name that resolves to the same taxon confirms cleanly instead of returning 409 (#1232)."""
    event_id = f"precondition-{uuid.uuid4().hex[:10]}"
    await _seed(event_id, name="Unknown Bird", scientific=None, category_name="Unknown Bird")
    try:
        await _background_identify(event_id, "Great Tit", "Parus major", taxa_id=13094)
        with (
            patch(
                "app.routers.events.taxonomy_service.get_names",
                new=AsyncMock(
                    return_value={"scientific_name": "Parus major", "common_name": "Great Tit", "taxa_id": 13094}
                ),
            ),
            patch("app.routers.events.audio_service.correlate_species", new=AsyncMock()) as mock_audio,
            patch("app.routers.events.broadcaster.broadcast", new=AsyncMock()) as mock_broadcast,
        ):
            response = await client.patch(
                f"/api/events/{event_id}",
                json={"display_name": "Kohlmeise", "expected_category_name": "Unknown Bird"},
                headers={"Accept-Language": "de"},
            )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["status"] == "unchanged"
        assert payload["manual_tagged"] is True
        assert payload["new_species"] == "Great Tit"
        mock_audio.assert_not_awaited()
        mock_broadcast.assert_awaited_once()
        assert await _stored(event_id) == ("Great Tit", "Parus major", 1)
    finally:
        await _cleanup(event_id)


@pytest.mark.asyncio
async def test_different_species_pick_after_background_identification_still_returns_409(
    client: httpx.AsyncClient,
):
    """When the background worker named a different species than the owner picked, still refuse with 409 (#1232)."""
    event_id = f"precondition-{uuid.uuid4().hex[:10]}"
    await _seed(event_id, name="Unknown Bird", scientific=None, category_name="Unknown Bird")
    try:
        await _background_identify(event_id, "Blue Tit", "Cyanistes caeruleus", taxa_id=144851)
        names, audio, broadcast = _quiet_services()
        with names, audio as mock_audio, broadcast as mock_broadcast:
            response = await client.patch(
                f"/api/events/{event_id}",
                json={"display_name": "Parus major", "expected_category_name": "Unknown Bird"},
            )
        assert response.status_code == 409, response.text
        detail = response.json()["detail"]
        assert detail["code"] == "identification_changed"
        assert detail["current"]["display_name"] == "Blue Tit"
        assert detail["current"]["category_name"] == "Cyanistes caeruleus"
        assert detail["current"]["manual_tagged"] is False
        mock_audio.assert_not_awaited()
        mock_broadcast.assert_not_awaited()
        assert await _stored(event_id) == ("Blue Tit", "Cyanistes caeruleus", 0)
    finally:
        await _cleanup(event_id)


@pytest.mark.asyncio
async def test_same_species_race_between_read_and_write_confirms_instead_of_conflicting(
    client: httpx.AsyncClient,
):
    """If the background worker writes the same species mid-request, confirm it instead of failing (#1232)."""
    event_id = f"precondition-{uuid.uuid4().hex[:10]}"
    await _seed(event_id, name="Unknown Bird", scientific=None, category_name="Unknown Bird")
    try:

        async def background_names_same_species(**_kwargs):
            await _background_identify(event_id, "Great Tit", "Parus major", taxa_id=13094)
            return False, None, None

        with (
            patch(
                "app.routers.events.taxonomy_service.get_names",
                new=AsyncMock(
                    return_value={"scientific_name": "Parus major", "common_name": "Great Tit", "taxa_id": 13094}
                ),
            ),
            patch(
                "app.routers.events.audio_service.correlate_species",
                new=AsyncMock(side_effect=background_names_same_species),
            ),
            patch("app.routers.events.broadcaster.broadcast", new=AsyncMock()) as mock_broadcast,
        ):
            response = await client.patch(
                f"/api/events/{event_id}",
                json={"display_name": "Parus major", "expected_category_name": "Unknown Bird"},
            )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["status"] == "unchanged"
        assert payload["manual_tagged"] is True
        assert payload["new_species"] == "Great Tit"
        mock_broadcast.assert_awaited_once()
        assert await _stored(event_id) == ("Great Tit", "Parus major", 1)
    finally:
        await _cleanup(event_id)


@pytest.mark.asyncio
async def test_a_stale_pick_of_another_species_is_refused_too(client: httpx.AsyncClient):
    event_id = f"precondition-{uuid.uuid4().hex[:10]}"
    await _seed(event_id)
    try:
        await _correct_elsewhere(event_id, "Common Chaffinch", "Fringilla coelebs")
        names, audio, broadcast = _quiet_services()
        with names, audio, broadcast:
            response = await client.patch(
                f"/api/events/{event_id}",
                json={"display_name": "House Sparrow", "expected_category_name": "Pyrrhula pyrrhula"},
            )
        assert response.status_code == 409, response.text
        assert await _stored(event_id) == ("Common Chaffinch", "Fringilla coelebs", 1)
    finally:
        await _cleanup(event_id)


@pytest.mark.asyncio
async def test_a_change_between_the_read_and_the_write_is_still_refused(client: httpx.AsyncClient):
    """The window the early check cannot close: the conditional UPDATE closes it."""
    event_id = f"precondition-{uuid.uuid4().hex[:10]}"
    await _seed(event_id)
    try:

        async def correct_while_correlating(**_kwargs):
            await _correct_elsewhere(event_id, "Common Chaffinch", "Fringilla coelebs")
            return False, None, None

        with (
            patch("app.routers.events.taxonomy_service.get_names", new=AsyncMock(return_value={})),
            patch(
                "app.routers.events.audio_service.correlate_species",
                new=AsyncMock(side_effect=correct_while_correlating),
            ),
            patch("app.routers.events.broadcaster.broadcast", new=AsyncMock()) as mock_broadcast,
        ):
            response = await client.patch(
                f"/api/events/{event_id}",
                json={"display_name": "House Sparrow", "expected_category_name": "Pyrrhula pyrrhula"},
            )
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["current"]["display_name"] == "Common Chaffinch"
        mock_broadcast.assert_not_awaited()
        assert await _stored(event_id) == ("Common Chaffinch", "Fringilla coelebs", 1)
        async with get_db() as db:
            async with db.execute(
                "SELECT COUNT(*) FROM classification_feedback WHERE frigate_event = ?", (event_id,)
            ) as cursor:
                assert (await cursor.fetchone())[0] == 0
    finally:
        await _cleanup(event_id)


@pytest.mark.asyncio
async def test_identify_without_a_shown_identification_behaves_as_before(client: httpx.AsyncClient):
    """The record and bulk retag send no precondition and keep last-write-wins."""
    event_id = f"precondition-{uuid.uuid4().hex[:10]}"
    await _seed(event_id)
    try:
        await _correct_elsewhere(event_id, "Common Chaffinch", "Fringilla coelebs")
        names, audio, broadcast = _quiet_services()
        with names, audio, broadcast:
            response = await client.patch(f"/api/events/{event_id}", json={"display_name": "House Sparrow"})
        assert response.status_code == 200, response.text
        assert (await _stored(event_id))[0] == "House Sparrow"
    finally:
        await _cleanup(event_id)


@pytest.mark.asyncio
async def test_repository_writes_only_while_the_expected_identification_stands():
    event_id = f"precondition-{uuid.uuid4().hex[:10]}"
    await _seed(event_id)
    try:
        async with get_db() as db:
            repo = DetectionRepository(db)
            assert (
                await repo.confirm_manual_species_tag(
                    frigate_event=event_id, expected_category_name="Fringilla coelebs"
                )
                is False
            )
            applied = await repo.apply_manual_species_tag(
                frigate_event=event_id,
                display_name="House Sparrow",
                category_name="Passer domesticus",
                scientific_name="Passer domesticus",
                common_name="House Sparrow",
                taxa_id=None,
                audio_confirmed=False,
                audio_species=None,
                audio_score=None,
                expected_category_name="Fringilla coelebs",
            )
            assert applied is False
            await db.commit()
        assert await _stored(event_id) == ("Eurasian Bullfinch", "Pyrrhula pyrrhula", 0)

        async with get_db() as db:
            repo = DetectionRepository(db)
            # Matching ignores case and surrounding space, as species names do elsewhere.
            assert (
                await repo.confirm_manual_species_tag(
                    frigate_event=event_id, expected_category_name=" pyrrhula PYRRHULA "
                )
                is True
            )
            await db.commit()
        assert await _stored(event_id) == ("Eurasian Bullfinch", "Pyrrhula pyrrhula", 1)
    finally:
        await _cleanup(event_id)


def test_the_conflict_is_part_of_the_api_contract():
    """Generated clients type the 409 from the schema instead of guessing its shape."""
    schema = app.openapi()
    responses = schema["paths"]["/api/events/{event_id}"]["patch"]["responses"]
    assert "409" in responses
    ref = responses["409"]["content"]["application/json"]["schema"]["$ref"]
    body = schema["components"]["schemas"][ref.rsplit("/", 1)[-1]]
    detail_ref = body["properties"]["detail"]["$ref"]
    detail = schema["components"]["schemas"][detail_ref.rsplit("/", 1)[-1]]
    assert set(detail["required"]) >= {"code", "message", "current"}
    assert detail["properties"]["code"]["const"] == "identification_changed"
    current_ref = detail["properties"]["current"]["$ref"]
    current = schema["components"]["schemas"][current_ref.rsplit("/", 1)[-1]]
    assert set(current["properties"]) == {
        "display_name",
        "category_name",
        "scientific_name",
        "common_name",
        "manual_tagged",
    }


@pytest.mark.asyncio
async def test_a_stale_confirm_returns_localized_current_common_name_for_non_english_reader(client: httpx.AsyncClient):
    event_id = f"precondition-{uuid.uuid4().hex[:10]}"
    chaffinch_taxa_id = 918000 + int(uuid.uuid4().hex[:4], 16)
    await _seed(event_id)
    try:
        async with get_db() as db:
            await db.execute(
                "INSERT OR REPLACE INTO taxonomy_cache (scientific_name, common_name, taxa_id) VALUES (?, ?, ?)",
                ("Fringilla coelebs", "Common Chaffinch", chaffinch_taxa_id),
            )
            await db.execute(
                "INSERT OR REPLACE INTO taxonomy_translations (taxa_id, language_code, common_name) VALUES (?, ?, ?)",
                (chaffinch_taxa_id, "de", "Buchfink"),
            )
            await db.execute(
                """UPDATE detections SET display_name = ?, category_name = ?, scientific_name = ?,
                   common_name = ?, taxa_id = ?, manual_tagged = 1 WHERE frigate_event = ?""",
                (
                    "Common Chaffinch",
                    "Fringilla coelebs",
                    "Fringilla coelebs",
                    "Common Chaffinch",
                    chaffinch_taxa_id,
                    event_id,
                ),
            )
            await db.commit()

        names, audio, broadcast = _quiet_services()
        with names, audio, broadcast:
            response = await client.patch(
                f"/api/events/{event_id}",
                json={"display_name": "Eurasian Bullfinch", "expected_category_name": "Pyrrhula pyrrhula"},
                headers={"Accept-Language": "de"},
            )

        assert response.status_code == 409, response.text
        detail = response.json()["detail"]
        assert detail["current"]["common_name"] == "Buchfink"
        assert "Buchfink" in detail["message"]
    finally:
        async with get_db() as db:
            await db.execute("DELETE FROM taxonomy_translations WHERE taxa_id = ?", (chaffinch_taxa_id,))
            await db.execute("DELETE FROM taxonomy_cache WHERE taxa_id = ?", (chaffinch_taxa_id,))
            await db.commit()
        await _cleanup(event_id)
