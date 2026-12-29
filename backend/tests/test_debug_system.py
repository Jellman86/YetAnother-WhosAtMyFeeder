import asyncio
from unittest.mock import AsyncMock, patch

import aiosqlite
import httpx
import pytest
import pytest_asyncio


@pytest_asyncio.fixture
async def debug_client(history_pool):
    from app.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.mark.asyncio
async def test_debug_system_reports_healthy_database_probe(
    debug_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GET /api/debug/system probes the detections table and reports latency (#1252)."""
    from app.config import settings

    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)

    with patch("app.routers.debug.shutil.disk_usage", return_value=(1000, 400, 600)):
        response = await debug_client.get("/api/debug/system")

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["disk_usage"] == [1000, 400, 600]
    assert payload["db"]["ok"] is True
    assert isinstance(payload["db"]["latency_ms"], (int, float))
    assert payload["db"]["latency_ms"] >= 0
    assert payload["db"]["error"] is None


@pytest.mark.asyncio
async def test_debug_system_reports_database_probe_error_without_leaking_internals(
    debug_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed SQLite probe returns ok=False with a bounded safe error code (#1252)."""
    from app.config import settings
    from app.repositories.debug_repository import DebugRepository

    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)

    with (
        patch("app.routers.debug.shutil.disk_usage", return_value=(1000, 400, 600)),
        patch.object(
            DebugRepository,
            "probe",
            new=AsyncMock(side_effect=aiosqlite.OperationalError("database is locked")),
        ),
    ):
        response = await debug_client.get("/api/debug/system")

    assert response.status_code == 200, response.text
    assert response.json()["db"] == {"ok": False, "latency_ms": None, "error": "unreadable"}


@pytest.mark.asyncio
async def test_debug_system_bounds_slow_database_probe_with_timeout(
    debug_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hung database probe settles cleanly as timeout instead of blocking the page (#1252)."""
    from app.config import settings
    from app.repositories.debug_repository import DebugRepository

    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)

    async def slow_probe(_self: DebugRepository):
        await asyncio.sleep(5.0)
        return (True, 5000.0, None)

    with (
        patch("app.routers.debug.shutil.disk_usage", return_value=(1000, 400, 600)),
        patch("app.routers.debug.DB_PROBE_TIMEOUT_SECONDS", 0.05),
        patch.object(DebugRepository, "probe", new=slow_probe),
    ):
        response = await debug_client.get("/api/debug/system")

    assert response.status_code == 200, response.text
    assert response.json()["db"] == {"ok": False, "latency_ms": None, "error": "timeout"}
