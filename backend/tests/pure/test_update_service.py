import httpx
import pytest
from structlog.testing import capture_logs
from unittest.mock import AsyncMock, patch

from app.config import settings
from app.services.update_service import FAILURE_RETRY_SECONDS, SUCCESS_TTL_SECONDS, UpdateService

CHANNELS = {
    "stable": {"version": "v2.12.0", "url": "https://example/releases/tag/v2.12.0"},
    "dev": {"version": "2.13.0", "commit": "abc1234def5678", "url": "https://example/tree/dev"},
    "branches": {
        "dev": {"version": "2.13.0", "commit": "abc1234def5678", "url": "https://example/tree/dev"},
        "main": {"version": "2.13.0", "commit": "def5678abc1234", "url": "https://example/tree/main"},
    },
}


@pytest.mark.asyncio
async def test_disabled_returns_no_check_without_fetching():
    svc = UpdateService()
    svc._fetch_channels = AsyncMock()
    with patch.object(settings.system, "update_check_enabled", False):
        status = await svc.get_status("2.10.0", branch="main", git_hash="deadbee")
    assert status["enabled"] is False
    assert status["update_available"] is False
    svc._fetch_channels.assert_not_awaited()


@pytest.mark.asyncio
async def test_stable_install_sees_newer_release():
    svc = UpdateService()
    svc._fetch_channels = AsyncMock(return_value=CHANNELS)
    with patch.object(settings.system, "update_check_enabled", True):
        status = await svc.get_status("2.10.0", branch="stable", git_hash="deadbee")
    assert status["channel"] == "stable"
    assert status["latest_version"] == "v2.12.0"
    assert status["update_available"] is True
    assert status["release_url"] == "https://example/releases/tag/v2.12.0"


@pytest.mark.asyncio
async def test_stable_install_on_latest_release_sees_no_update():
    svc = UpdateService()
    svc._fetch_channels = AsyncMock(return_value=CHANNELS)
    with patch.object(settings.system, "update_check_enabled", True):
        status = await svc.get_status("2.12.0", branch="stable", git_hash="deadbee")
    assert status["update_available"] is False


@pytest.mark.asyncio
async def test_dev_install_sees_newer_dev_commit():
    svc = UpdateService()
    svc._fetch_channels = AsyncMock(return_value=CHANNELS)
    with patch.object(settings.system, "update_check_enabled", True):
        status = await svc.get_status("2.13.0-dev+0000000", branch="dev", git_hash="0000000")
    assert status["channel"] == "dev"
    assert status["update_available"] is True  # running 0000000 != dev head abc1234
    assert status["latest_version"] == "2.13.0-dev+abc1234"
    assert status["release_url"] == "https://example/tree/dev"


@pytest.mark.asyncio
async def test_dev_install_on_current_head_sees_no_update():
    svc = UpdateService()
    svc._fetch_channels = AsyncMock(return_value=CHANNELS)
    with patch.object(settings.system, "update_check_enabled", True):
        status = await svc.get_status("2.13.0-dev+abc1234", branch="dev", git_hash="abc1234")
    assert status["update_available"] is False  # dev head abc1234def... starts with abc1234


@pytest.mark.asyncio
async def test_main_branch_install_compares_against_main_branch_row():
    svc = UpdateService()
    svc._fetch_channels = AsyncMock(return_value=CHANNELS)
    with patch.object(settings.system, "update_check_enabled", True):
        status = await svc.get_status("2.13.0+0000000", branch="main", git_hash="0000000")
    assert status["channel"] == "main"
    assert status["latest_version"] == "2.13.0-main+def5678"
    assert status["update_available"] is True
    assert status["release_url"] == "https://example/tree/main"


@pytest.mark.asyncio
async def test_dev_install_is_not_nagged_about_stable_releases():
    # A dev install must never surface the stable channel's release as an update.
    channels = {"stable": {"version": "v9.9.9", "url": "x"}, "dev": {"version": "2.13.0", "commit": "abc1234"}}
    svc = UpdateService()
    svc._fetch_channels = AsyncMock(return_value=channels)
    with patch.object(settings.system, "update_check_enabled", True):
        status = await svc.get_status("2.13.0-dev+abc1234", branch="dev", git_hash="abc1234")
    assert status["update_available"] is False


@pytest.mark.asyncio
async def test_result_is_cached_within_ttl():
    svc = UpdateService()
    svc._fetch_channels = AsyncMock(return_value=CHANNELS)
    with patch.object(settings.system, "update_check_enabled", True):
        await svc.get_status("2.10.0", branch="main", git_hash="x")
        await svc.get_status("2.10.0", branch="main", git_hash="x")
    svc._fetch_channels.assert_awaited_once()


@pytest.mark.asyncio
async def test_successful_result_refreshes_after_bounded_ttl():
    svc = UpdateService()
    svc._fetch_channels = AsyncMock(return_value=CHANNELS)
    with patch.object(settings.system, "update_check_enabled", True):
        await svc.get_status("2.10.0", branch="main", git_hash="x")
        svc._fetched_at -= SUCCESS_TTL_SECONDS + 1
        await svc.get_status("2.10.0", branch="main", git_hash="x")

    assert svc._fetch_channels.await_count == 2


@pytest.mark.asyncio
async def test_failed_result_retries_after_short_bounded_ttl():
    svc = UpdateService()
    svc._fetch_channels = AsyncMock(
        side_effect=[RuntimeError("temporary"), CHANNELS],
    )
    with patch.object(settings.system, "update_check_enabled", True):
        first = await svc.get_status("2.10.0", branch="main", git_hash="x")
        svc._fetched_at -= FAILURE_RETRY_SECONDS + 1
        recovered = await svc.get_status("2.10.0", branch="main", git_hash="x")

    assert first["error"] == "fetch_failed"
    assert recovered["error"] is None
    assert recovered["update_available"] is True
    assert svc._fetch_channels.await_count == 2


@pytest.mark.asyncio
async def test_fetch_failure_degrades_gracefully():
    svc = UpdateService()
    svc._fetch_channels = AsyncMock(side_effect=RuntimeError("version_http_502"))
    with patch.object(settings.system, "update_check_enabled", True):
        status = await svc.get_status("2.10.0", branch="main", git_hash="x")
    assert status["update_available"] is False
    assert status["error"] == "fetch_failed"
    assert status["latest_version"] is None


@pytest.mark.asyncio
async def test_a_failed_check_keeps_the_last_result_and_the_time_it_was_checked():
    svc = UpdateService()
    svc._fetch_channels = AsyncMock(side_effect=[CHANNELS, RuntimeError("version_http_502")])
    with patch.object(settings.system, "update_check_enabled", True):
        good = await svc.get_status("2.10.0", branch="stable", git_hash="x")
        svc._fetched_at -= SUCCESS_TTL_SECONDS + 1
        failed = await svc.get_status("2.10.0", branch="stable", git_hash="x")

    assert failed["error"] == "fetch_failed"
    assert failed["latest_version"] == "v2.12.0"
    assert failed["update_available"] is True
    assert failed["checked_at"] == good["checked_at"]


@pytest.mark.asyncio
async def test_a_check_that_never_succeeded_has_no_checked_time():
    svc = UpdateService()
    svc._fetch_channels = AsyncMock(side_effect=RuntimeError("version_http_502"))
    with patch.object(settings.system, "update_check_enabled", True):
        status = await svc.get_status("2.10.0", branch="stable", git_hash="x")

    assert status["error"] == "fetch_failed"
    assert status["checked_at"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        (httpx.ConnectTimeout(""), "timeout"),
        (httpx.ConnectError(""), "ConnectError"),
        (httpx.InvalidURL("Invalid IPv6 address"), "InvalidURL"),
    ],
)
async def test_a_failed_check_logs_a_reason_once_until_it_recovers(failure, reason):
    svc = UpdateService()
    svc._fetch_channels = AsyncMock(side_effect=[failure, failure, CHANNELS, failure])
    with patch.object(settings.system, "update_check_enabled", True), capture_logs() as logs:
        for _ in range(4):
            await svc.get_status("2.10.0", branch="stable", git_hash="x")
            svc._fetched_at -= SUCCESS_TTL_SECONDS + 1

    failures = [entry for entry in logs if entry["event"] == "Update check failed"]
    assert [entry["log_level"] for entry in failures] == ["warning", "debug", "warning"]
    assert all(entry["reason"] == reason for entry in failures)


@pytest.mark.asyncio
async def test_a_failed_check_keeps_endpoint_credentials_and_exception_details_out_of_logs():
    address = "https://user:fake-password@example.test:9443/fake-path/version?access_token=fake-query#fake-fragment"
    svc = UpdateService()
    svc._fetch_channels = AsyncMock(side_effect=httpx.ConnectError(f"Could not reach {address}; fake-error-detail"))
    with (
        patch.object(settings.telemetry, "version_url", address),
        patch.object(settings.system, "update_check_enabled", True),
        capture_logs() as logs,
    ):
        status = await svc.get_status("2.26.4", branch="stable", git_hash="x")

    assert status["error"] == "fetch_failed"
    assert logs == [
        {
            "event": "Update check failed",
            "log_level": "warning",
            "reason": "ConnectError",
            "url": "https://example.test:9443",
        }
    ]


@pytest.mark.asyncio
async def test_an_update_server_http_error_logs_only_its_status_and_host():
    address = "https://example.test/fake-path/version?access_token=fake-query"
    transport = httpx.MockTransport(lambda _: httpx.Response(502, text="fake upstream response"))
    client = httpx.AsyncClient(transport=transport)
    with (
        patch.object(settings.telemetry, "version_url", address),
        patch.object(settings.system, "update_check_enabled", True),
        patch("app.services.update_service.httpx.AsyncClient", return_value=client),
        capture_logs() as logs,
    ):
        status = await UpdateService().get_status("2.26.4", branch="stable", git_hash="x")

    assert status["error"] == "fetch_failed"
    assert logs == [
        {
            "event": "Update check failed",
            "log_level": "warning",
            "reason": "version_http_502",
            "url": "https://example.test",
        }
    ]
