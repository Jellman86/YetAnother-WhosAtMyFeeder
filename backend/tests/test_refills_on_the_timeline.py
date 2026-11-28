"""The Leaderboard timeline carries the owner's refills for its own window; a guest's carries none (#946)."""

from datetime import datetime, timedelta, timezone

import httpx
import pytest
import pytest_asyncio

from app.auth import create_access_token
from app.config import settings
from app.database import close_db, get_db, init_db
from app.main import app
from app.models.feeder_refill import NewRefill
from app.repositories.feeder_refill_repository import FeederRefillRepository
from app.routers import stats


@pytest_asyncio.fixture
async def refills_stored(monkeypatch):
    monkeypatch.setattr(settings.auth, "enabled", True)
    monkeypatch.setattr(settings.public_access, "enabled", True)
    monkeypatch.setattr(settings.public_access, "rate_limit_per_minute", 1000)
    monkeypatch.setattr(settings.public_access, "show_camera_names", True)
    await init_db()
    now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    async with get_db() as db:
        await db.execute("DELETE FROM feeder_refill_event_aliases")
        await db.execute("DELETE FROM feeder_refills")
        await db.commit()
        repo = FeederRefillRepository(db)
        async with repo.write_transaction():
            for days, camera, note in (
                (2, "birdcam", "Sunflower <b>hearts</b>"),
                (5, None, None),
                (20, "birdcam", None),
            ):
                await repo.insert(NewRefill(now - timedelta(days=days), camera, "manual", note, None))
    yield now
    async with get_db() as db:
        await db.execute("DELETE FROM feeder_refill_event_aliases")
        await db.execute("DELETE FROM feeder_refills")
        await db.commit()
    await close_db()


def client(token: str | None = None) -> httpx.AsyncClient:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", headers=headers)


def iso(value: datetime) -> str:
    return value.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")


@pytest.mark.asyncio
async def test_the_owner_timeline_carries_refills_inside_its_window_oldest_first(refills_stored):
    now = refills_stored
    async with client(create_access_token("owner")) as owner:
        week = (await owner.get("/api/stats/detections/timeline", params={"span": "week"})).json()
    assert [refill["refilled_at"] for refill in week["refills"]] == [
        iso(now - timedelta(days=5)),
        iso(now - timedelta(days=2)),
    ]
    newest = week["refills"][1]
    assert newest["camera_name"] == "birdcam"
    assert newest["note"] == "Sunflower <b>hearts</b>"
    assert isinstance(newest["id"], int)
    assert week["latest_refill"] == newest


@pytest.mark.asyncio
async def test_the_latest_refill_is_named_even_when_it_falls_before_the_window(refills_stored):
    now = refills_stored
    async with client(create_access_token("owner")) as owner:
        today = (await owner.get("/api/stats/detections/timeline", params={"span": "day"})).json()
    assert today["refills"] == []
    assert today["latest_refill"]["refilled_at"] == iso(now - timedelta(days=2))


@pytest.mark.asyncio
async def test_all_time_with_no_capture_history_still_reports_the_latest_refill(refills_stored):
    # The suite's history is shared, so a capture another test left behind is removed first.
    async with get_db() as db:
        await db.execute("DELETE FROM detections")
        await db.commit()
    async with client(create_access_token("owner")) as owner:
        response = await owner.get("/api/stats/detections/timeline", params={"span": "all"})
    assert response.status_code == 200
    body = response.json()
    assert body["points"] == []
    assert body["refills"] == []
    assert body["latest_refill"]["refilled_at"] == iso(refills_stored - timedelta(days=2))


@pytest.mark.asyncio
async def test_the_capped_window_keeps_the_newest_refills_in_chronological_order(refills_stored, monkeypatch):
    monkeypatch.setattr(stats, "TIMELINE_REFILL_LIMIT", 2)
    async with client(create_access_token("owner")) as owner:
        body = (await owner.get("/api/stats/detections/timeline", params={"span": "month"})).json()
    assert [refill["refilled_at"] for refill in body["refills"]] == [
        iso(refills_stored - timedelta(days=5)),
        iso(refills_stored - timedelta(days=2)),
    ]
    assert body["latest_refill"] == body["refills"][-1]


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/stats/detections/timeline", "/api/refills"])
async def test_owner_refill_responses_are_not_stored_in_http_caches(refills_stored, path):
    async with client(create_access_token("owner")) as owner:
        response = await owner.get(path)
    assert response.status_code == 200
    assert "no-store" in response.headers.get("Cache-Control", "")


@pytest.mark.asyncio
async def test_an_owner_with_no_refills_gets_empty_refills_and_no_latest(refills_stored):
    async with get_db() as db:
        await db.execute("DELETE FROM feeder_refills")
        await db.commit()
    async with client(create_access_token("owner")) as owner:
        week = (await owner.get("/api/stats/detections/timeline", params={"span": "week"})).json()
    assert week["refills"] == []
    assert week["latest_refill"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("guest_token, auth_enabled", [(False, True), (True, True), (True, False)])
@pytest.mark.parametrize("span", ["all", "week"])
async def test_a_guest_timeline_carries_no_refills_at_all(refills_stored, guest_token, auth_enabled, span, monkeypatch):
    monkeypatch.setattr(settings.auth, "enabled", auth_enabled)

    async def unexpected_read(*_args, **_kwargs):
        pytest.fail("Guest timelines must not query the refill history")

    monkeypatch.setattr(FeederRefillRepository, "for_chart", unexpected_read)
    monkeypatch.setattr(FeederRefillRepository, "latest", unexpected_read)
    token = create_access_token("visitor", "guest") if guest_token else None
    async with client(token) as guest:
        response = await guest.get("/api/stats/detections/timeline", params={"span": span})
        refill_list = await guest.get("/api/refills")
    assert refill_list.status_code == 403
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["refills"] is None
    assert body["latest_refill"] is None
    assert "Sunflower" not in response.text


@pytest.mark.asyncio
async def test_the_refill_list_names_the_latest_refill_wherever_it_falls(refills_stored):
    now = refills_stored
    async with client(create_access_token("owner")) as owner:
        page = (
            await owner.get("/api/refills", params={"start": iso(now - timedelta(hours=1)), "end": iso(now)})
        ).json()
    assert page["items"] == []
    assert page["latest"]["refilled_at"] == iso(now - timedelta(days=2))


@pytest.mark.asyncio
async def test_reading_latest_after_deleting_it_finds_older_refills_outside_the_window(refills_stored):
    async with client(create_access_token("owner")) as owner:
        params = {"span": "day"}
        timeline = (await owner.get("/api/stats/detections/timeline", params=params)).json()
        deleted = await owner.delete(f"/api/refills/{timeline['latest_refill']['id']}")
        assert deleted.status_code == 200
        end = timeline["window_end"]
        page = (await owner.get("/api/refills", params={"start": end, "end": end, "limit": 1})).json()
        refreshed = (await owner.get("/api/stats/detections/timeline", params=params)).json()
    assert page["items"] == []
    assert page["latest"]["refilled_at"] == iso(refills_stored - timedelta(days=5))
    assert refreshed["refills"] == []
    assert refreshed["latest_refill"]["id"] == page["latest"]["id"]
