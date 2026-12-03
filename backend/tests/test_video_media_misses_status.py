"""Automatic video analysis reports how often Frigate had no event or clip (#1191).

Health reads `video_classifier.media_misses_common` to keep a rare miss as a notice and to open
an issue when misses are common. Only automatic runs are measured: an owner retrying an old visit
whose clip has expired says nothing about how Frigate is keeping clips now.
"""

from unittest.mock import AsyncMock

import pytest

from app.services import auto_video_classifier_service as auto_video_classifier_module

AutoVideoClassifierService = auto_video_classifier_module.AutoVideoClassifierService


def _media(status: dict) -> dict:
    return {key: status[key] for key in ("media_misses_common", "media_miss_count", "media_attempts")}


def test_a_new_service_reports_no_media_misses():
    assert _media(AutoVideoClassifierService().get_status()) == {
        "media_misses_common": False,
        "media_miss_count": 0,
        "media_attempts": 0,
    }


@pytest.mark.parametrize("source", ["live", "maintenance"])
def test_automatic_runs_that_found_no_event_or_clip_are_counted_against_every_finished_run(source):
    service = AutoVideoClassifierService()
    for index, reason in enumerate(("event_not_found", "clip_not_found", "clip_not_retained", "clip_unavailable")):
        service._record_failure(f"evt-miss-{index}", reason, source=source)
    service._record_failure("evt-slow", "video_timeout", source=source)
    service._record_success("evt-named", source=source)

    assert _media(service.get_status()) == {"media_misses_common": False, "media_miss_count": 4, "media_attempts": 6}


def test_misses_in_a_quarter_of_recent_automatic_runs_are_common():
    service = AutoVideoClassifierService()
    for index in range(5):
        service._record_failure(f"evt-miss-{index}", "event_not_found", source="live")
    for index in range(10):
        service._record_success(f"evt-named-{index}", source="live")

    assert _media(service.get_status()) == {"media_misses_common": True, "media_miss_count": 5, "media_attempts": 15}


def test_manual_runs_and_cancelled_runs_are_not_measured():
    service = AutoVideoClassifierService()
    service._record_failure("evt-manual", "event_not_found", source="manual")
    service._manual_requested_ids.add("evt-joined")
    service._record_failure("evt-joined", "clip_not_retained", source="live")
    service._record_failure("evt-restart", "video_cancelled", source="live")

    assert _media(service.get_status()) == {"media_misses_common": False, "media_miss_count": 0, "media_attempts": 0}


@pytest.mark.asyncio
async def test_a_visit_frigate_never_kept_is_measured_as_a_media_miss(monkeypatch):
    service = AutoVideoClassifierService()
    service._running = True
    monkeypatch.setattr(
        auto_video_classifier_module.frigate_client,
        "get_event_with_error",
        AsyncMock(return_value=(None, "event_not_found")),
    )
    monkeypatch.setattr(auto_video_classifier_module.broadcaster, "broadcast", AsyncMock())
    monkeypatch.setattr(service, "_update_status", AsyncMock())
    monkeypatch.setattr(service, "_auto_delete_if_missing", AsyncMock())
    monkeypatch.setattr(service, "_record_diagnostic", lambda *args, **kwargs: None)
    monkeypatch.setattr(auto_video_classifier_module.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(auto_video_classifier_module.media_cache, "has_clip", lambda event_id: False)
    monkeypatch.setattr(auto_video_classifier_module.media_cache, "has_recording_clip", lambda event_id: False)
    monkeypatch.setattr(auto_video_classifier_module.settings.frigate, "recording_clip_enabled", False)

    await service._process_event("evt-brief-visit", "cam1", skip_delay=True, source="live")

    assert _media(service.get_status()) == {"media_misses_common": False, "media_miss_count": 1, "media_attempts": 1}
