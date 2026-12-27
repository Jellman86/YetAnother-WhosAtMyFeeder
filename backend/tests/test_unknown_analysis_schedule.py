"""Starting the container cleans up, but only the owner's chosen time analyses unknowns (#1357)."""

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app import main
from app.config_models import MaintenanceSettings


@pytest.fixture
def analysis(monkeypatch):
    run = AsyncMock(return_value={"status": "queued", "accepted": 1})
    monkeypatch.setattr(main.settings.maintenance, "auto_analyze_unknowns", True)
    monkeypatch.setattr(main.settings.classification, "auto_video_classification", True)
    monkeypatch.setattr(main.settings_router, "_run_analyze_unknowns", run)
    monkeypatch.setattr(main, "cleanup_running", True)
    return run


@pytest.mark.asyncio
async def test_startup_cleanup_does_not_analyse_unknowns(monkeypatch, analysis):
    monkeypatch.setattr(main.settings.maintenance, "retention_days", 0)
    monkeypatch.setattr(main.settings.media_cache, "retention_days", 0)

    await main.run_cleanup()

    analysis.assert_not_awaited()


async def _run_scheduler_for(monkeypatch, *, start: datetime, minutes: int) -> list[datetime]:
    """Drive the real loop on a fake clock and return when it asked for an analysis."""
    clock = {"now": start}
    ran_at: list[datetime] = []

    async def fake_sleep(seconds):
        clock["now"] += timedelta(seconds=seconds)
        if clock["now"] >= start + timedelta(minutes=minutes):
            monkeypatch.setattr(main, "cleanup_running", False)

    async def analyse(*, scheduled):
        assert scheduled is True
        ran_at.append(clock["now"])
        return {"status": "queued", "accepted": 1}

    monkeypatch.setattr(main.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(main, "instance_timezone", lambda: timezone.utc)
    monkeypatch.setattr(main.settings_router, "_run_analyze_unknowns", analyse)
    await main.unknown_analysis_scheduler(clock=lambda: clock["now"])
    return ran_at


@pytest.mark.asyncio
async def test_the_analysis_runs_at_the_chosen_time_each_day(monkeypatch, analysis):
    monkeypatch.setattr(main.settings.maintenance, "auto_analyze_unknowns_time", "03:15")
    start = datetime(2026, 12, 25, 11, 7, tzinfo=timezone.utc)

    ran_at = await _run_scheduler_for(monkeypatch, start=start, minutes=2 * 24 * 60)

    assert [at.replace(second=0) for at in ran_at] == [
        datetime(2026, 12, 26, 3, 15, tzinfo=timezone.utc),
        datetime(2026, 12, 27, 3, 15, tzinfo=timezone.utc),
    ]


@pytest.mark.asyncio
async def test_the_analysis_never_runs_while_the_daily_run_is_off(monkeypatch, analysis):
    monkeypatch.setattr(main.settings.maintenance, "auto_analyze_unknowns", False)
    start = datetime(2026, 12, 25, 1, 0, tzinfo=timezone.utc)

    assert await _run_scheduler_for(monkeypatch, start=start, minutes=24 * 60) == []


def test_an_install_without_the_setting_gets_a_quiet_night_time():
    assert MaintenanceSettings().auto_analyze_unknowns_time == "02:00"


@pytest.mark.parametrize("value", ["2:00", "24:00", "12:60", "", "noon", "02:00:00"])
def test_a_time_that_is_not_hh_mm_is_refused(value):
    with pytest.raises(ValidationError):
        MaintenanceSettings(auto_analyze_unknowns_time=value)


@pytest.mark.asyncio
async def test_the_saved_time_survives_a_reload_and_is_shown_with_the_servers_zone(monkeypatch, tmp_path):
    from fastapi import BackgroundTasks

    import app.config as config_module
    from app.auth import AuthContext, AuthLevel
    from app.config import Settings, settings

    snapshot = settings.model_copy(deep=True)
    monkeypatch.setattr(config_module, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setenv("TZ", "Europe/Moscow")
    owner = AuthContext(auth_level=AuthLevel.OWNER, username="test")
    try:
        await main.settings_router.update_settings(
            main.settings_router.SettingsUpdate(auto_analyze_unknowns_time="04:45"), BackgroundTasks(), owner
        )
        shown = await main.settings_router.get_settings(owner)
        saved = json.loads((tmp_path / "config.json").read_text())
    finally:
        for field in Settings.model_fields:
            setattr(settings, field, getattr(snapshot, field))

    assert saved["maintenance"]["auto_analyze_unknowns_time"] == "04:45"
    assert shown["auto_analyze_unknowns_time"] == "04:45"
    assert shown["instance_timezone"] == "Europe/Moscow"


@pytest.mark.asyncio
@pytest.mark.parametrize("busy", ["deferred", "in_progress"])
async def test_the_daily_run_waits_for_other_maintenance_instead_of_skipping_the_day(monkeypatch, analysis, busy):
    analysis.side_effect = [{"status": busy, "accepted": 0}] * 2 + [{"status": "queued", "accepted": 3}]
    monkeypatch.setattr(main.asyncio, "sleep", AsyncMock())

    assert await main._run_scheduled_unknown_analysis() is True
    await main._retry_scheduled_unknown_analysis()

    assert analysis.await_count == 3
