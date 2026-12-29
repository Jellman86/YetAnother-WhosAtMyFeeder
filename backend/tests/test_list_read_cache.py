"""Auth-safe short-TTL single-flight read caches for visits/events, plus hardening checks."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import jwt
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.auth import create_access_token
from app.config import settings
from app.database import (
    DEFAULT_DB_CACHE_SIZE_KB,
    DatabasePool,
    MAX_DB_CACHE_SIZE_KB,
    MIN_DB_CACHE_SIZE_KB,
    _parse_db_cache_size_kb,
    get_db,
)
from app.main import app
from app.repositories.detection_repository import DetectionRepository
from app.repositories.visit_repository import VisitRepository
from app.services import catalogue_labels
from app.services.broadcaster import broadcaster
from app.services.daily_summary_cache import (
    daily_summary_cache,
    daily_summary_cache_enabled,
    invalidate_daily_summary_cache,
    set_daily_summary_cache_enabled,
)
from app.services.list_read_cache import (
    LIST_READ_CACHE_TTL_SECONDS,
    events_list_cache,
    invalidate_list_read_caches,
    list_read_cache_enabled,
    set_list_read_cache_enabled,
    visits_list_cache,
)
from app.utils.api_datetime import serialize_storage_datetime, utc_naive_now

pytestmark = pytest.mark.usefixtures("history_pool")


@pytest_asyncio.fixture(autouse=True)
async def list_cache_on(monkeypatch):
    monkeypatch.delenv("YAWAMF_READ_CACHE", raising=False)
    set_list_read_cache_enabled(True)
    set_daily_summary_cache_enabled(True)
    invalidate_list_read_caches()
    invalidate_daily_summary_cache()
    async with get_db() as db:
        await db.execute("DELETE FROM detections")
        await db.commit()
    yield
    async with get_db() as db:
        await db.execute("DELETE FROM detections")
        await db.commit()
    invalidate_list_read_caches()
    invalidate_daily_summary_cache()
    set_list_read_cache_enabled(False)
    set_daily_summary_cache_enabled(False)


async def _seed(
    event_id: str,
    *,
    name: str = "European Robin",
    minutes_ago: int = 10,
    is_hidden: int = 0,
    camera: str = "feeder-cam",
) -> None:
    at = serialize_storage_datetime(utc_naive_now() - timedelta(minutes=minutes_ago))
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO detections (
                frigate_event, camera_name, detection_time, detection_index, score,
                display_name, category_name, scientific_name, is_hidden, manual_tagged
            )
            VALUES (?, ?, ?, 1, 0.95, ?, ?, 'Erithacus rubecula', ?, 1)
            """,
            (event_id, camera, at, name, name, is_hidden),
        )
        await db.commit()


@pytest.mark.asyncio
async def test_visits_and_events_caches_coalesce_reuse_and_expire(monkeypatch):
    await _seed("list-1", minutes_ago=20)
    await _seed("list-2", minutes_ago=5)

    clock = [200.0]
    monkeypatch.setattr("app.services.review_queue_cache._monotonic", lambda: clock[0])

    visit_calls = 0
    real_list_visits = VisitRepository.list_visits

    async def counting_list_visits(self, *args, **kwargs):
        nonlocal visit_calls
        visit_calls += 1
        return await real_list_visits(self, *args, **kwargs)

    event_calls = 0
    real_get_all = DetectionRepository.get_all

    async def counting_get_all(self, *args, **kwargs):
        nonlocal event_calls
        event_calls += 1
        return await real_get_all(self, *args, **kwargs)

    monkeypatch.setattr(VisitRepository, "list_visits", counting_list_visits)
    monkeypatch.setattr(DetectionRepository, "get_all", counting_get_all)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        v1 = await client.get("/api/visits?limit=10")
        v2 = await client.get("/api/visits?limit=10")
        assert v1.status_code == v2.status_code == 200
        assert v1.json() == v2.json()
        assert visit_calls == 1

        # Pagination X-Next-Offset header must be preserved on cache hits.
        e1 = await client.get("/api/events?limit=1")
        e2 = await client.get("/api/events?limit=1")
        assert e1.status_code == e2.status_code == 200
        assert e1.json() == e2.json()
        assert e1.headers.get("X-Next-Offset") == "1"
        assert e2.headers.get("X-Next-Offset") == "1"
        assert event_calls == 1

        # Varying arbitrary request headers must NOT bust or pollute the cache.
        e3 = await client.get("/api/events?limit=1", headers={"X-Noise-Probe": "abc123"})
        assert e3.status_code == 200
        assert event_calls == 1

        # After TTL expires, fresh reads run (no stale-while-revalidate).
        clock[0] += LIST_READ_CACHE_TTL_SECONDS + 1.0
        v3 = await client.get("/api/visits?limit=10")
        e4 = await client.get("/api/events?limit=1")
        assert v3.status_code == e4.status_code == 200
        assert visit_calls == 2
        assert event_calls == 2


@pytest.mark.asyncio
async def test_visits_cache_coalesces_concurrent_requests(monkeypatch):
    await _seed("coal-1")
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0
    real_list_visits = VisitRepository.list_visits

    async def slow_list_visits(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return await real_list_visits(self, *args, **kwargs)

    monkeypatch.setattr(VisitRepository, "list_visits", slow_list_visits)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        t1 = asyncio.create_task(client.get("/api/visits?limit=24"))
        await started.wait()
        t2 = asyncio.create_task(client.get("/api/visits?limit=24"))
        t3 = asyncio.create_task(client.get("/api/visits?limit=24"))
        await asyncio.sleep(0.02)
        release.set()
        responses = await asyncio.gather(t1, t2, t3)

    assert all(r.status_code == 200 for r in responses)
    assert responses[0].json() == responses[1].json() == responses[2].json()
    assert calls == 1


@pytest.mark.asyncio
async def test_single_event_lookup_always_bypasses_events_cache(monkeypatch):
    await _seed("single-1")
    event_calls = 0
    real_get_all = DetectionRepository.get_all

    async def counting_get_all(self, *args, **kwargs):
        nonlocal event_calls
        event_calls += 1
        return await real_get_all(self, *args, **kwargs)

    monkeypatch.setattr(DetectionRepository, "get_all", counting_get_all)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r1 = await client.get("/api/events?event_id=single-1")
        r2 = await client.get("/api/events?event_id=single-1")
        assert r1.status_code == r2.status_code == 200
        assert event_calls == 2


@pytest.mark.asyncio
async def test_list_caches_enforce_auth_and_revocation_before_cache(monkeypatch):
    await _seed("auth-1", camera="secret-cam")
    monkeypatch.setattr(settings.auth, "enabled", True)
    monkeypatch.setattr(settings.auth, "session_secret", "test-secret-key-for-list-read-cache")
    monkeypatch.setattr(settings.auth, "username", "owner")
    monkeypatch.setattr(settings.auth, "session_version", 1)
    monkeypatch.setattr(settings.public_access, "enabled", False)

    valid_token = create_access_token("owner")
    expired_token = jwt.encode(
        {
            "username": "owner",
            "auth_level": "owner",
            "exp": datetime.now(timezone.utc) - timedelta(minutes=5),
            "iat": datetime.now(timezone.utc) - timedelta(minutes=10),
            "session_version": 1,
        },
        settings.auth.session_secret,
        algorithm="HS256",
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Owner populates both caches.
        for path in ("/api/visits?limit=10", "/api/events?limit=10"):
            ok = await client.get(path, headers={"Authorization": f"Bearer {valid_token}"})
            assert ok.status_code == 200

            # Unauthenticated and expired tokens must be rejected immediately, never served cached owner data.
            unauth = await client.get(path)
            assert unauth.status_code == 401
            expired = await client.get(path, headers={"Authorization": f"Bearer {expired_token}"})
            assert expired.status_code == 401

        # Revoking session_version must immediately reject the previously valid token even while cache is warm.
        monkeypatch.setattr(settings.auth, "session_version", 2)
        for path in ("/api/visits?limit=10", "/api/events?limit=10"):
            revoked = await client.get(path, headers={"Authorization": f"Bearer {valid_token}"})
            assert revoked.status_code == 401


@pytest.mark.asyncio
async def test_list_caches_isolate_owner_and_guest_views(monkeypatch):
    await _seed("pub-1", camera="private-backyard-cam")
    monkeypatch.setattr(settings.auth, "enabled", True)
    monkeypatch.setattr(settings.auth, "session_secret", "test-secret-key-for-list-read-cache")
    monkeypatch.setattr(settings.auth, "username", "owner")
    monkeypatch.setattr(settings.auth, "session_version", 1)
    monkeypatch.setattr(settings.public_access, "enabled", True)
    monkeypatch.setattr(settings.public_access, "show_camera_names", False)

    owner_token = create_access_token("owner")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        owner_resp = await client.get("/api/events?limit=10", headers={"Authorization": f"Bearer {owner_token}"})
        guest_resp = await client.get("/api/events?limit=10")
        assert owner_resp.status_code == guest_resp.status_code == 200
        assert owner_resp.json()[0]["camera_name"] == "private-backyard-cam"
        assert guest_resp.json()[0]["camera_name"] == "Hidden"


@pytest.mark.asyncio
async def test_list_caches_invalidate_on_mutations_and_broadcasts():
    await _seed("mut-1")
    await _seed("mut-2", minutes_ago=25)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        v_before = await client.get("/api/visits?limit=10")
        e_before = await client.get("/api/events?limit=10")
        assert v_before.json()["capture_total"] == 2
        assert len(e_before.json()) == 2

        hide = await client.post("/api/events/mut-1/hide")
        assert hide.status_code == 200

        v_after = await client.get("/api/visits?limit=10")
        e_after = await client.get("/api/events?limit=10")
        assert v_after.json()["capture_total"] == 1
        assert len(e_after.json()) == 1

        # Warm summary + list caches, then emit a background reclassification broadcast.
        await client.get("/api/stats/daily-summary")
        assert len(visits_list_cache._entries) > 0
        assert len(events_list_cache._entries) > 0
        assert len(daily_summary_cache._entries) > 0

        await broadcaster.broadcast({"type": "reclassification_completed", "data": {"event_id": "mut-2"}})
        assert len(visits_list_cache._entries) == 0
        assert len(events_list_cache._entries) == 0
        assert len(daily_summary_cache._entries) == 0


@pytest.mark.asyncio
async def test_yawamf_read_cache_env_toggle_disables_all_read_caches(monkeypatch):
    monkeypatch.setenv("YAWAMF_READ_CACHE", "0")
    assert not list_read_cache_enabled()
    assert not daily_summary_cache_enabled()

    await _seed("env-1")
    calls = 0
    real_get_all = DetectionRepository.get_all

    async def counting_get_all(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        return await real_get_all(self, *args, **kwargs)

    monkeypatch.setattr(DetectionRepository, "get_all", counting_get_all)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r1 = await client.get("/api/events?limit=10")
        r2 = await client.get("/api/events?limit=10")
        assert r1.status_code == r2.status_code == 200
        assert calls == 2


def test_catalogue_label_cache_is_bounded(tmp_path, monkeypatch):
    catalogue_labels._LABEL_CACHE.clear()
    fake_file = tmp_path / "catalog.db"
    fake_file.write_bytes(b"SQLite format 3\x00" + b"\x00" * 64)

    monkeypatch.setattr(
        catalogue_labels,
        "_catalogue_labels_for_model_uncached",
        lambda checksum, catalog_path=None: [f"label-{checksum}"],
    )
    try:
        total = catalogue_labels._LABEL_CACHE_MAX_ENTRIES + 12
        for i in range(total):
            result = catalogue_labels.catalogue_labels_for_model(f"{i:064x}", catalog_path=fake_file)
            assert result == [f"label-{i:064x}"]
        assert len(catalogue_labels._LABEL_CACHE) <= catalogue_labels._LABEL_CACHE_MAX_ENTRIES
    finally:
        catalogue_labels._LABEL_CACHE.clear()


@pytest.mark.asyncio
async def test_db_cache_size_kb_parsing_clamping_and_pragma(tmp_path):
    assert DEFAULT_DB_CACHE_SIZE_KB == 64000
    assert _parse_db_cache_size_kb(None) == 64000
    assert _parse_db_cache_size_kb("") == 64000
    assert _parse_db_cache_size_kb("not-a-number") == 64000
    assert _parse_db_cache_size_kb("16000") == 16000
    assert _parse_db_cache_size_kb("500") == MIN_DB_CACHE_SIZE_KB
    assert _parse_db_cache_size_kb("999999") == MAX_DB_CACHE_SIZE_KB

    pool = DatabasePool(str(tmp_path / "cache_size.db"), pool_size=1, cache_size_kb=16000)
    await pool.initialize()
    try:
        conn = await pool.acquire("test_cache_size")
        try:
            async with conn.execute("PRAGMA cache_size;") as cursor:
                row = await cursor.fetchone()
            assert row is not None
            assert int(row[0]) == -16000
        finally:
            await pool.release(conn)
    finally:
        await pool.close_all()
