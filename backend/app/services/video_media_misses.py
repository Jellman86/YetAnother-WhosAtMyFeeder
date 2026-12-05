"""Whether Frigate is missing events and clips often enough during video analysis to need the owner.

A bird that only flies past is often too brief for Frigate to keep an event or a clip. The capture
is already saved from its snapshot, so one such miss costs nothing and Health lists it as a notice.
Misses that are common among recent automatic runs point at Frigate's recording or retention
settings, and Health opens an issue for them (#1191).

The rule follows the snapshot-miss precedent in `event_processor.snapshot_misses_common`
(20 events, 5 misses, 15%) with two differences. It reads a bounded window of the most recent
runs, so it heals once Frigate keeps clips again instead of staying common until a restart; a
window of 50 forgets fast enough that a smaller sample of 15 is enough to judge. Its share is
higher, 25%, because a missing clip loses no detection while a missing snapshot drops one, and
brief visits lose their clip more often than their snapshot. A feeder that reported 16 misses in
401 video runs (4%) stays a notice; Frigate with recordings off or retention shorter than the
video queue misses most runs and opens the issue within 15 runs.
"""

from collections import deque
from collections.abc import Iterable

# Frigate saying it has no event or clip for the visit. Timeouts, network errors, decode failures
# and worker faults are YA-WAMF's or the network's problem and stay open issues on their own.
VIDEO_MEDIA_MISS_REASONS: frozenset[str] = frozenset(
    {"event_not_found", "clip_not_found", "clip_not_retained", "clip_unavailable"}
)
VIDEO_MEDIA_MISSES_WINDOW = 50
VIDEO_MEDIA_MISSES_MIN_ATTEMPTS = 15
VIDEO_MEDIA_MISSES_MIN_MISSES = 5
VIDEO_MEDIA_MISSES_MIN_RATE = 0.25


def video_media_misses_common(outcomes: Iterable[bool]) -> bool:
    """Whether enough recent runs, each True when Frigate had no event or clip, missed to need the owner."""
    recorded = list(outcomes)
    attempts = len(recorded)
    misses = sum(recorded)
    return (
        attempts >= VIDEO_MEDIA_MISSES_MIN_ATTEMPTS
        and misses >= VIDEO_MEDIA_MISSES_MIN_MISSES
        and misses / attempts >= VIDEO_MEDIA_MISSES_MIN_RATE
    )


class VideoMediaMissWindow:
    """The most recent automatic video runs: which queue ran each, and whether Frigate had no event or clip."""

    def __init__(self) -> None:
        self._outcomes: deque[tuple[str, bool]] = deque(maxlen=VIDEO_MEDIA_MISSES_WINDOW)

    def record(self, *, missed: bool, source: str) -> None:
        self._outcomes.append((source, missed))

    def status(self, *, include_live: bool) -> dict[str, bool | int]:
        """The judgement over the runs that still happen.

        With automatic analysis of new visits turned off no live run will follow, so live runs
        already measured are left out rather than holding an issue open that nothing can close.
        Background runs, such as analysing older unknown visits, are still measured.
        """
        judged = [missed for source, missed in self._outcomes if include_live or source != "live"]
        return {
            "media_misses_common": video_media_misses_common(judged),
            "media_miss_count": sum(judged),
            "media_attempts": len(judged),
        }
