"""When Frigate's missing events and clips during automatic video analysis need the owner (#1191).

A bird that only flies past often leaves no event or clip in Frigate, and the capture is already
saved from its snapshot, so an occasional miss is a notice on Health. Misses become an open issue
only when they are common among the recent automatic video runs.
"""

import pytest

from app.services.video_media_misses import (
    VIDEO_MEDIA_MISS_REASONS,
    VIDEO_MEDIA_MISSES_WINDOW,
    VideoMediaMissWindow,
    video_media_misses_common,
)


def _outcomes(misses: int, attempts: int) -> list[bool]:
    return [True] * misses + [False] * (attempts - misses)


@pytest.mark.parametrize(
    "misses,attempts,common",
    [
        (0, 0, False),
        (1, 50, False),
        # Too few runs to judge, even when every one missed.
        (5, 14, False),
        (14, 14, False),
        (5, 15, True),
        # Four misses are never enough, whatever the share.
        (4, 15, False),
        (12, 50, False),
        (13, 50, True),
        (50, 50, True),
        # The reporter's measured share (16 misses in 401 runs) stays a notice in any full window.
        (2, 50, False),
    ],
)
def test_video_media_misses_are_common_only_past_the_thresholds(misses, attempts, common):
    assert video_media_misses_common(_outcomes(misses, attempts)) is common


def test_the_media_miss_reasons_are_frigate_saying_it_has_no_event_or_clip():
    assert VIDEO_MEDIA_MISS_REASONS == frozenset(
        {"event_not_found", "clip_not_found", "clip_not_retained", "clip_unavailable"}
    )


def test_the_window_keeps_only_the_most_recent_runs_so_it_heals_once_frigate_keeps_clips_again():
    window = VideoMediaMissWindow()
    for _ in range(VIDEO_MEDIA_MISSES_WINDOW):
        window.record(missed=True, source="live")
    assert window.status(include_live=True) == {
        "media_misses_common": True,
        "media_miss_count": VIDEO_MEDIA_MISSES_WINDOW,
        "media_attempts": VIDEO_MEDIA_MISSES_WINDOW,
    }

    for _ in range(VIDEO_MEDIA_MISSES_WINDOW - 12):
        window.record(missed=False, source="live")

    assert window.status(include_live=True) == {
        "media_misses_common": False,
        "media_miss_count": 12,
        "media_attempts": 50,
    }


def test_an_empty_window_reports_nothing_common():
    assert VideoMediaMissWindow().status(include_live=True) == {
        "media_misses_common": False,
        "media_miss_count": 0,
        "media_attempts": 0,
    }


def test_with_live_analysis_turned_off_only_the_background_runs_still_happening_are_judged():
    window = VideoMediaMissWindow()
    for _ in range(20):
        window.record(missed=True, source="live")
    for _ in range(3):
        window.record(missed=True, source="maintenance")

    assert window.status(include_live=False) == {
        "media_misses_common": False,
        "media_miss_count": 3,
        "media_attempts": 3,
    }
    assert window.status(include_live=True)["media_misses_common"] is True
