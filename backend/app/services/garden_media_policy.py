"""What YA-WAMF keeps of a Garden capture, decided without storage, network or settings.

Only a confirmed capture's media is kept. Its photograph is the full frame the
decision was made on; its clip is Frigate's event clip (or, for a motion
capture, the Frigate recording segment checked against Frigate person events
and served to the owner only), kept only while clips caching is on. A domestic
bird's photograph may instead be YA-WAMF's own copy of the whole frame its bird
model classified, because Frigate discards a stationary bird's event, snapshot
and all, within minutes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import math
import re
from typing import Any, Literal, Mapping, Sequence

from app.models.garden_media import KeptMediaRecord, PhotoSource

CAPTURE_ID = re.compile(r"[a-f0-9]{32}")
MOTION_CLIP_PREFIX = "garden_"
JPEG_MAGIC = b"\xff\xd8\xff"
PHOTO_BYTES_LIMIT = 16 * 1024 * 1024
MIN_CLIP_BYTES = 512
RETRY_AFTER = timedelta(hours=1)
CLIP_SETTLE_GRACE = timedelta(minutes=5)
SHORT_RETRY_AFTER = timedelta(minutes=1)

# A whole frame the bird model read straight from Frigate. A crop, a frame chosen later from video
# and a copy whose cropping was never recorded are not the evidence the record's decision read.
CLASSIFIED_FRAME_SOURCES = frozenset(
    {"frigate_snapshot", "frigate_snapshot_uncropped", "frigate_recording_frame", "frigate_recording_snapshot"}
)


@dataclass(frozen=True)
class ClassifiedFrame:
    """Which of YA-WAMF's own photos is the classified frame, and the checksum it was stored with."""

    reference: str
    sha256: str | None


@dataclass(frozen=True)
class KeepPlan:
    photo: bool
    clip: bool

    @property
    def anything(self) -> bool:
        return self.photo or self.clip


def valid_capture_id(value: object) -> bool:
    return isinstance(value, str) and CAPTURE_ID.fullmatch(value) is not None


def garden_motion_clip_event(capture_id: str) -> str | None:
    """Synthetic clip identifier for an owner-only Garden motion recording clip."""
    return f"{MOTION_CLIP_PREFIX}{capture_id}" if valid_capture_id(capture_id) else None


def capture_id_from_motion_clip_event(event_id: object) -> str | None:
    if not isinstance(event_id, str) or not event_id.startswith(MOTION_CLIP_PREFIX):
        return None
    capture_id = event_id.removeprefix(MOTION_CLIP_PREFIX)
    return capture_id if valid_capture_id(capture_id) else None


def motion_clip_window(
    clip_start: float,
    clip_end: float,
    *,
    recording_clip_enabled: bool,
    before_seconds: int,
    after_seconds: int,
) -> tuple[int, int]:
    """Recording clip bounds for a motion capture, matching bird full-visit padding when enabled."""
    core_start = max(0, math.floor(clip_start))
    core_end = max(core_start + 1, math.ceil(clip_end))
    if not recording_clip_enabled:
        return core_start, core_end
    padded_start = max(0, math.floor(clip_start - max(0, int(before_seconds))))
    padded_end = max(padded_start + 1, math.ceil(clip_end + max(0, int(after_seconds))))
    return padded_start, padded_end


def kept_media_retention_days(media_retention_days: int, history_retention_days: int) -> int:
    """The bird media rule: the media setting, or detection retention when it is 0. 0 keeps media."""
    return media_retention_days if media_retention_days > 0 else max(0, history_retention_days)


def within_retention(observed_at: datetime, now: datetime, retention_days: int) -> bool:
    return retention_days <= 0 or observed_at >= now - timedelta(days=retention_days)


def classified_frame_kept(source: str | None) -> bool:
    """Whether a photo the bird model classified is a whole frame Garden may keep as its photograph."""
    return source in CLASSIFIED_FRAME_SOURCES


def classified_frame_reference(
    event_id: str, record_photo: Mapping[str, Any], photo_choices: Sequence[dict[str, Any]]
) -> ClassifiedFrame | None:
    """The whole frame a bird record was first classified from, among the photos YA-WAMF holds.

    A later high-quality pass may replace the record's photo with a crop; it retains the photo it
    replaced among the record's photo choices, so the earliest retained original is the classified
    frame. The record's photo (its cache metadata here) stands in only while it is still that
    frame: its provenance says so, it carries the digest of the bytes it describes, and the owner
    did not choose it. A photo the owner hid is never used.
    """
    originals = [
        choice
        for choice in photo_choices
        if choice.get("source_mode") == "retained_photo"
        and classified_frame_kept(choice.get("snapshot_source"))
        and choice.get("image_ref")
        and not choice.get("photo_hidden")
    ]
    if originals:
        first = min(originals, key=lambda choice: str(choice.get("created_at") or ""))
        return ClassifiedFrame(reference=str(first["image_ref"]), sha256=first.get("content_sha256"))
    digest = record_photo.get("image_sha256")
    if (
        classified_frame_kept(record_photo.get("source"))
        and not record_photo.get("manual_selection")
        and isinstance(digest, str)
        and len(digest) == 64
    ):
        return ClassifiedFrame(reference=event_id, sha256=digest)
    return None


def settled_missing_source(*, from_bird_record: bool) -> PhotoSource:
    """The source a photo that cannot be found at all is recorded under, so it is never due again.

    A moved bird record's photo is looked for in YA-WAMF's own copy too; recording it under the
    classified frame says that look has happened (see ``own_copy_due``).
    """
    return "classified_frame" if from_bird_record else "frigate_snapshot"


def own_copy_due(state: KeptMediaRecord | None, *, from_bird_record: bool) -> bool:
    """A moved bird record's photo was recorded missing before YA-WAMF looked for its own copy.

    Older versions asked only Frigate. Looking once records the result under the classified frame,
    found or not, so the same capture is never looked at again.
    """
    return (
        from_bird_record
        and state is not None
        and state.photo_state == "missing"
        and state.photo_source == "frigate_snapshot"
    )


def keep_plan(
    *,
    status: str,
    motion: bool,
    camera_enabled: bool,
    within_window: bool,
    clips_wanted: bool,
    state: KeptMediaRecord | None,
    now_iso: str,
    from_bird_record: bool = False,
) -> KeepPlan:
    """Which parts to fetch now. Settled outcomes (missing, changed, evicted) are never retried."""
    if status != "confirmed" or not camera_enabled or not within_window:
        return KeepPlan(photo=False, clip=False)
    retry_due = state is None or state.retry_after is None or state.retry_after <= now_iso
    photo = (
        state is None
        or (state.photo_state == "retry" and retry_due)
        or own_copy_due(state, from_bird_record=from_bird_record)
    )
    clip_possible = clips_wanted
    clip = clip_possible and (state is None or state.clip_state is None or (state.clip_state == "retry" and retry_due))
    return KeepPlan(photo=photo, clip=clip)


def decision_image_sha256(automatic_sha256: str | None, identification_sha256: str | None) -> str | None:
    """The photograph a recorded decision was made on, when one was recorded."""
    return automatic_sha256 or identification_sha256


def photo_outcome(
    image: bytes | None, *, expected_sha256: str | None, sha256: str | None
) -> Literal["kept", "missing", "changed"]:
    """Keep only a plausible JPEG that is the same evidence any recorded decision used."""
    if not image:
        return "missing"
    if len(image) > PHOTO_BYTES_LIMIT or not image.startswith(JPEG_MAGIC):
        return "changed"
    if expected_sha256 is not None and sha256 != expected_sha256:
        return "changed"
    return "kept"


def frigate_photo_error_state(error: str | None) -> Literal["missing", "retry"]:
    """A 404 is Frigate saying the snapshot is gone; anything else may be a passing failure."""
    return "missing" if error == "snapshot_not_found" else "retry"


def frigate_clip_error_state(error: str | None, *, settling: bool = False) -> Literal["missing", "retry"]:
    if error == "clip_not_found" and settling:
        return "retry"
    return "missing" if error in {"clip_not_found", "clip_not_retained"} else "retry"


def eviction_key(capture_id: str) -> str:
    """A Garden entry's key in the shared media budget, which never collides with a Frigate event ID."""
    return f"garden:{capture_id}"


def capture_id_from_eviction_key(key: str) -> str | None:
    prefix, _, capture_id = key.partition(":")
    return capture_id if prefix == "garden" and valid_capture_id(capture_id) else None
