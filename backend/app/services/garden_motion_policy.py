"""Bounded recording selection and evidence identity, independent of bird ingest."""

from collections.abc import Iterable
import math
import re

import numpy as np

from app.models.garden_motion import (
    MotionSource,
    MOTION_CATCHUP_BUDGET,
    MOTION_CATCHUP_SECONDS,
    MOTION_QUEUE_LIMIT,
    MOTION_INTERVAL_SECONDS,
    MOTION_CATCHUP_INTERVAL_SECONDS,
)


# Owner review of 104 dismissed photos and 28 confirmed visitors (#641): fixtures
# changed at most 1.4x their surroundings, real animals at least 1.5x.
STILL_PROPOSAL_MOTION_RATIO = 1.4
_CHANGED_PIXEL_FLOOR = 1.0
# Cameras exposed to continuous ambient motion (wind, rain, fog, or night IR grain)
# report motion > 0 on nearly every 10 s segment. Once at least this many distinct
# segments cover at least this much of the backlog window with varying motion values,
# require segments to exceed the rolling upper quartile (p75) so peak animal movement
# is scanned promptly instead of being dropped by the 10-minute backlog cap.
AMBIENT_MOTION_MIN_SEGMENTS = 36
AMBIENT_MOTION_MIN_COVERED_SECONDS = 360.0


def box_motion_ratio(frames: list[np.ndarray], box_xywh: object) -> float | None:
    """How much the box changes between sampled frames, relative to the ring around it.

    Frames are greyscale arrays of one shape. A ring one box-width wide cancels
    changes that affect the whole scene, such as infrared noise or exposure.
    None means the change could not be measured.
    """
    try:
        x, y, w, h = (float(value) for value in box_xywh)  # type: ignore[union-attr]
    except (TypeError, ValueError):
        return None
    if len(frames) < 2 or not all(math.isfinite(v) for v in (x, y, w, h)) or w <= 0 or h <= 0:
        return None
    if x < 0 or y < 0 or x + w > 1.0001 or y + h > 1.0001:
        return None
    height, width = frames[0].shape[:2]
    if any(frame.shape[:2] != (height, width) for frame in frames):
        return None
    left, top = int(x * width), int(y * height)
    right, bottom = max(left + 1, int((x + w) * width)), max(top + 1, int((y + h) * height))
    box_w, box_h = right - left, bottom - top
    ring_left, ring_top = max(0, left - box_w), max(0, top - box_h)
    ring_right, ring_bottom = min(width, right + box_w), min(height, bottom + box_h)
    inside_change = ring_change = 0.0
    for earlier, later in zip(frames, frames[1:]):
        difference = np.abs(later.astype(np.float32) - earlier.astype(np.float32))
        inside_change = max(inside_change, float(difference[top:bottom, left:right].mean()))
        ring = difference[ring_top:ring_bottom, ring_left:ring_right]
        outside = np.ones(ring.shape, dtype=bool)
        outside[top - ring_top : bottom - ring_top, left - ring_left : right - ring_left] = False
        if outside.any():
            ring_change = max(ring_change, float(ring[outside].mean()))
    return inside_change / max(ring_change, _CHANGED_PIXEL_FLOOR)


def motion_scan_interval(outcome: str | None, queued_windows: int, *, recent_scans: int) -> int:
    """Catch up faster only after completed work, and only within the cycle's budget."""
    if (
        outcome in {"candidate", "no_candidate", "person_rejected", "still_rejected", "unusable_recording"}
        and queued_windows > 0
        and recent_scans < MOTION_CATCHUP_BUDGET
    ):
        return MOTION_CATCHUP_INTERVAL_SECONDS
    return MOTION_INTERVAL_SECONDS


def recent_scan_count(started: Iterable[float], *, now: float) -> int:
    """Scans started within the current backlog window, which is the budget's cycle."""
    return sum(1 for at in started if now - at < MOTION_CATCHUP_SECONDS)


def motion_key(source: MotionSource) -> str:
    # Model changes and different sampled frames cannot resurrect the same clip.
    return source.key


def normalize_motion_cameras(value: object) -> list[str]:
    if (
        not isinstance(value, list)
        or len(value) > 100
        or any(not isinstance(v, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", v) for v in value)
    ):
        raise ValueError("Motion cameras must be a list of at most 100 safe Frigate camera names")
    return list(dict.fromkeys(value))


def _number(value: object) -> bool:
    return type(value) in (float, int) and math.isfinite(value)


def choose_segment(records: object, *, after: float, now: float) -> tuple[float, float] | None:
    windows = recording_queue(records, after=after, now=now)
    return windows[0] if windows else None


def ambient_motion_floor(records: object, *, now: float) -> float:
    """Adaptive motion floor for cameras experiencing continuous ambient noise.

    Returns 0.0 (disabled) for quiet or sporadic cameras, sparse histories, or
    constant synthetic motion values. When a camera has continuous positive motion
    covering at least ``AMBIENT_MOTION_MIN_COVERED_SECONDS`` across at least
    ``AMBIENT_MOTION_MIN_SEGMENTS`` distinct completed segments inside the backlog
    window, returns the 75th-percentile motion value so sub-noise segments are
    skipped and stronger movement is scanned without falling behind.
    """
    if not isinstance(records, list) or len(records) > 2048 or not _number(now):
        return 0.0
    floor = max(now - MOTION_CATCHUP_SECONDS, 0.0)
    ceiling = now - 20.0
    if ceiling <= floor:
        return 0.0
    segments: dict[tuple[float, float], float] = {}
    intervals: list[tuple[float, float]] = []
    for record in records:
        if not isinstance(record, dict):
            continue
        start, end, motion = (record.get(k) for k in ("start_time", "end_time", "motion"))
        if not all(_number(v) for v in (start, end, motion)):
            continue
        if 0 < start < end <= ceiling and end > floor and motion > 0:
            clipped_start = float(max(start, floor))
            clipped_end = float(min(end, ceiling))
            if clipped_end - clipped_start < 0.1:
                continue
            key = (round(float(start), 3), round(float(end), 3))
            previous = segments.get(key)
            motion_val = float(motion)
            if previous is None or motion_val > previous:
                segments[key] = motion_val
            intervals.append((clipped_start, clipped_end))
    if len(segments) < AMBIENT_MOTION_MIN_SEGMENTS:
        return 0.0
    merged: list[tuple[float, float]] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    covered = sum(end - start for start, end in merged)
    if covered < AMBIENT_MOTION_MIN_COVERED_SECONDS:
        return 0.0
    values = sorted(segments.values())
    median = values[len(values) // 2]
    p75 = values[(3 * len(values)) // 4]
    if values[-1] <= median or values[-1] <= p75:
        return 0.0
    return p75


def latest_completed_motion_end(records: object, *, after: float, now: float) -> float | None:
    """End timestamp of the newest completed positive-motion record after ``after``."""
    if not isinstance(records, list) or len(records) > 2048 or not _number(after) or not _number(now):
        return None
    ceiling = now - 20.0
    latest: float | None = None
    for record in records:
        if not isinstance(record, dict):
            continue
        start, end, motion = (record.get(k) for k in ("start_time", "end_time", "motion"))
        if not all(_number(v) for v in (start, end, motion)):
            continue
        if 0 < start < end <= ceiling and end > after and motion > 0:
            end_val = float(end)
            if latest is None or end_val > latest:
                latest = end_val
    return latest


def _merged_motion(
    records: object, *, floor: float, ceiling: float, now: float, min_motion: float = 0.0
) -> list[tuple[float, float]]:
    """Completed motion between ``floor`` and ``ceiling``, with overlapping records merged.

    Frigate returns overlapping records, including one that straddles the saved
    cursor. Merging before splitting means duplicate metadata cannot replay a window.
    """
    if (
        not isinstance(records, list)
        or len(records) > 2048
        or not _number(floor)
        or not _number(now)
        or not _number(min_motion)
    ):
        return []
    candidates = []
    for record in records:
        if not isinstance(record, dict):
            continue
        start, end, motion = (record.get(k) for k in ("start_time", "end_time", "motion"))
        if not all(_number(v) for v in (start, end, motion)):
            continue
        if 0 < start < end <= now - 20 and end > floor and start < ceiling and motion > min_motion:
            candidates.append((float(max(start, floor)), float(min(end, ceiling))))
    merged: list[tuple[float, float]] = []
    for start, end in sorted(candidates):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _windows(merged: list[tuple[float, float]], limit: int | None) -> list[tuple[float, float]]:
    windows: list[tuple[float, float]] = []
    for start, end in merged:
        while end - start >= 0.1:
            stop = min(end, start + 10)
            windows.append((start, stop))
            if len(windows) == limit:
                return windows
            start = stop
    return windows


def recording_queue(records: object, *, after: float, now: float, min_motion: float = 0.0) -> list[tuple[float, float]]:
    """Reconstruct a bounded oldest-first queue from retained recording metadata.

    Only the completed cursor needs to survive a restart.
    """
    if not _number(after) or not _number(now):
        return []
    floor = max(after, now - MOTION_CATCHUP_SECONDS, 0)
    return _windows(
        _merged_motion(records, floor=floor, ceiling=now, now=now, min_motion=min_motion), MOTION_QUEUE_LIMIT
    )


def count_motion_windows(records: object, *, floor: float, ceiling: float, now: float, min_motion: float = 0.0) -> int:
    """Count completed 10 s motion windows between ``floor`` and ``ceiling``."""
    if not _number(floor) or not _number(ceiling) or not _number(now) or ceiling <= floor:
        return 0
    return len(_windows(_merged_motion(records, floor=floor, ceiling=ceiling, now=now, min_motion=min_motion), None))


def skipped_backlog_windows(records: object, *, cursor: float | None, now: float) -> int:
    """Motion windows between the saved cursor and the backlog window that will never be scanned."""
    if cursor is None or not _number(cursor) or not _number(now):
        return 0
    floor = now - MOTION_CATCHUP_SECONDS
    if cursor >= floor:
        return 0
    return count_motion_windows(records, floor=cursor, ceiling=floor, now=now)


def camera_pressure(stats: object, camera: str) -> bool:
    if not isinstance(stats, dict) or not isinstance(cameras := stats.get("cameras"), dict):
        return True
    if camera not in cameras:
        return True
    for name, value in cameras.items():
        if not isinstance(value, dict):
            return True
        if name != camera and not value.get("detection_enabled"):
            continue
        fps, processed, skipped = (value.get(k) for k in ("camera_fps", "process_fps", "skipped_fps"))
        if not all(_number(v) for v in (fps, processed, skipped)):
            return True
        if fps <= 0 or processed < fps * 0.8 or not 0 <= skipped <= 0.5:
            return True
    return False
