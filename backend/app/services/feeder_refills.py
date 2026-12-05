"""Feeder refills: when the owner, or an automation acting for them, filled a feeder (#946).

A refill explains a jump in visits that weather and time of day do not, so it is kept beside the
detection history and never changes it. Every request is untrusted: the time, camera, note and
automation event id are checked here before anything is stored.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Literal

from app.models.feeder_refill import NewRefill, RefillSource, StoredRefill
from app.utils.api_datetime import utc_naive_datetime

if TYPE_CHECKING:
    from app.repositories.feeder_refill_repository import FeederRefillRepository

RefillOutcome = Literal["recorded", "same_event", "within_cooldown"]
RefusalCode = Literal[
    "future_time",
    "unknown_camera",
    "cameras_unreadable",
    "note_too_long",
    "invalid_source_event_id",
    "daily_cap",
    "deleted_refill",
]
# Where the cameras a refill may name came from: those chosen in Settings; with none chosen, every
# Frigate camera is watched, so Frigate's own list; or that list could not be read.
CameraListSource = Literal["chosen", "frigate", "frigate_unreadable"]

# One trip to the feeder can be recorded twice: a double tap, or a door sensor that opens and
# closes. Refills of one camera this close together are one refill.
REFILL_COOLDOWN = timedelta(minutes=15)
NOTE_MAX_LENGTH = 280
SOURCE_EVENT_ID_MAX_LENGTH = 128

_REFUSALS: dict[RefusalCode, str] = {
    "future_time": "A refill cannot be recorded in the future. Check the time and its time zone.",
    "unknown_camera": "That camera is not one YA-WAMF watches. Choose a configured camera or leave the camera empty.",
    "cameras_unreadable": (
        "YA-WAMF watches every Frigate camera but could not read Frigate's camera list, so it cannot check "
        "that camera. Leave the camera empty, or try again when Frigate can be reached."
    ),
    "note_too_long": f"A refill note can be at most {NOTE_MAX_LENGTH} characters.",
    "invalid_source_event_id": (
        f"An automation event id must be 1 to {SOURCE_EVENT_ID_MAX_LENGTH} printable characters with no line breaks."
    ),
    "daily_cap": "This source has recorded as many refills as it may in the last 24 hours, so this one was not stored.",
    "deleted_refill": "The refill for this automation event was deleted, so it is not recorded again.",
}
# The window a source's daily cap counts its stored refills over.
DAILY_CAP_WINDOW = timedelta(hours=24)


class RefillRefused(ValueError):
    """A refill request that cannot be stored, with a plain-language reason."""

    def __init__(self, code: RefusalCode) -> None:
        super().__init__(_REFUSALS[code])
        self.code: RefusalCode = code


@dataclass(frozen=True)
class RefillRequest:
    source: RefillSource
    refilled_at: datetime | None = None
    camera_name: str | None = None
    note: str | None = None
    source_event_id: str | None = None


@dataclass(frozen=True)
class RefillDecision:
    """What happened to a refill request, and the refill stored for it or the stored one it repeats."""

    outcome: RefillOutcome
    refill: StoredRefill | None = None


def _plain_note(note: str | None) -> str | None:
    if note is None:
        return None
    if len(note) > NOTE_MAX_LENGTH:
        raise RefillRefused("note_too_long")
    # Line breaks, tabs and other control characters become spaces, so a note is one line of text.
    spaced = "".join(" " if unicodedata.category(character)[0] == "C" else character for character in note)
    return " ".join(spaced.split()) or None


def _source_event_id(value: str | None) -> str | None:
    if value is None:
        return None
    # Refused rather than tidied, so two different automation events never become one id.
    if not value or len(value) > SOURCE_EVENT_ID_MAX_LENGTH or not value.isprintable() or value != value.strip():
        raise RefillRefused("invalid_source_event_id")
    return value


@dataclass(frozen=True)
class RefillCameras:
    """The cameras a refill may name, and where that list came from."""

    names: tuple[str, ...]
    source: CameraListSource


def _camera_names(values: Iterable[object] | None) -> tuple[str, ...]:
    names = (value.strip() for value in values or () if isinstance(value, str))
    return tuple(dict.fromkeys(name for name in names if name))


def refill_cameras(chosen: Iterable[str] | None, frigate_cameras: Iterable[str] | None) -> RefillCameras:
    """The cameras chosen in Settings; with none chosen every Frigate camera is watched, so Frigate's.

    `frigate_cameras` is None when Frigate's list could not be read.
    """
    names = _camera_names(chosen)
    if names:
        return RefillCameras(names=names, source="chosen")
    if frigate_cameras is None:
        return RefillCameras(names=(), source="frigate_unreadable")
    return RefillCameras(names=_camera_names(frigate_cameras), source="frigate")


def _camera(value: str | None, cameras: RefillCameras) -> str | None:
    if value is None or not value.strip():
        return None
    name = value.strip()
    if name in cameras.names:
        return name
    raise RefillRefused("cameras_unreadable" if cameras.source == "frigate_unreadable" else "unknown_camera")


def prepare_refill(request: RefillRequest, *, now: datetime, cameras: RefillCameras) -> NewRefill:
    """Check a refill request against the clock and the cameras YA-WAMF watches, or refuse it."""
    current = utc_naive_datetime(now)
    at = current.replace(microsecond=0) if request.refilled_at is None else utc_naive_datetime(request.refilled_at)
    if at > current:
        raise RefillRefused("future_time")
    return NewRefill(
        refilled_at=at,
        camera_name=_camera(request.camera_name, cameras),
        source=request.source,
        note=_plain_note(request.note),
        source_event_id=_source_event_id(request.source_event_id),
    )


def decide_refill(
    refill: NewRefill, *, same_event: StoredRefill | None, nearby: Sequence[StoredRefill]
) -> RefillDecision:
    """Whether a checked refill is new, a repeat of one automation event, or the same trip to the feeder."""
    if same_event is not None:
        return RefillDecision("same_event", same_event)
    candidates = [
        stored
        for stored in nearby
        if stored.camera_name == refill.camera_name and abs(stored.refilled_at - refill.refilled_at) <= REFILL_COOLDOWN
    ]
    if not candidates:
        return RefillDecision("recorded")
    nearest = min(candidates, key=lambda stored: (abs(stored.refilled_at - refill.refilled_at), stored.id))
    return RefillDecision("within_cooldown", nearest)


async def record_refill(
    repository: FeederRefillRepository,
    request: RefillRequest,
    *,
    now: datetime,
    cameras: RefillCameras,
    daily_cap: int | None = None,
    max_event_ids_per_refill: int | None = None,
    refuse_deleted_events: bool = False,
) -> RefillDecision:
    """Store a refill unless it repeats one already stored; return what happened and the refill.

    With `daily_cap`, a new refill is refused once its source has stored that many in the last 24
    hours, so a stuck sensor cannot fill the table. A repeat of a stored refill is still answered.
    With `max_event_ids_per_refill`, a refill stops keeping the ids of events folded into it once it
    holds that many, so a flood of new ids inside the cooldown cannot grow the database.
    With `refuse_deleted_events`, an event id whose refill the owner deleted is refused, because a
    broker delivers a retained message again on every reconnect.
    """
    refill = prepare_refill(request, now=now, cameras=cameras)
    # Checking and storing share one write transaction, so two requests for one trip cannot both
    # find the cooldown window empty and both be stored.
    async with repository.write_transaction():
        event_id = refill.source_event_id
        if refuse_deleted_events and event_id is not None and await repository.was_deleted(event_id):
            raise RefillRefused("deleted_refill")
        same_event = await repository.by_source_event_id(event_id) if event_id is not None else None
        nearby = []
        if same_event is None:
            # A valid instant near either end of the calendar can have a cooldown extending beyond it.
            start = max(refill.refilled_at, datetime.min + REFILL_COOLDOWN) - REFILL_COOLDOWN
            end = min(refill.refilled_at, datetime.max - REFILL_COOLDOWN) + REFILL_COOLDOWN
            nearby = await repository.near(refill.camera_name, start, end)
        decision = decide_refill(refill, same_event=same_event, nearby=nearby)
        if decision.refill is None:
            stored_at = utc_naive_datetime(now)
            if daily_cap is not None:
                recent = await repository.count_created_since(refill.source, stored_at - DAILY_CAP_WINDOW)
                if recent >= daily_cap:
                    raise RefillRefused("daily_cap")
            return RefillDecision("recorded", await repository.insert(refill, created_at=stored_at))
        if decision.outcome == "within_cooldown" and event_id is not None:
            if (
                max_event_ids_per_refill is None
                or await repository.count_source_events(decision.refill.id) < max_event_ids_per_refill
            ):
                await repository.remember_source_event(event_id, decision.refill.id)
        return decision
