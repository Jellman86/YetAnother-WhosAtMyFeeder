"""Feeder refills over MQTT (#946): an opt-in topic a Home Assistant button or door sensor publishes to.

Anyone who can publish to the broker can publish here, so every message is untrusted. It must be a
small JSON object with only the known fields; anything else is dropped and logged by its reason,
never by its body. The same rules as the API then apply: no future times, only configured cameras,
the event id and the 15-minute cooldown fold repeats into one refill, and a daily cap and a limit on
the event ids each refill keeps stop a stuck sensor or a flood from filling the database. A refill
the owner deleted stays deleted: its event ids are remembered, so its retained message is refused.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import datetime
from typing import Literal

import structlog

from app.config_models import FrigateSettings
from app.database import get_db
from app.repositories.feeder_refill_repository import FeederRefillRepository
from app.services.feeder_refills import RefillRefused, RefillRequest, record_refill
from app.services.refill_cameras import refill_cameras_for
from app.utils.api_datetime import parse_exact_instant

log = structlog.get_logger()

MAX_PAYLOAD_BYTES = 2048
MAX_TOPIC_LENGTH = 200
# Refills a day from MQTT, whatever the cameras: far more than anyone fills feeders, far fewer than
# a sensor stuck open would send.
REFILL_MQTT_DAILY_CAP = 24
# Event ids one refill keeps for retries. Beyond this a new id inside the cooldown is still one
# refill, but nothing more is stored, so a flood of ids cannot grow the database.
REFILL_MQTT_EVENT_IDS_PER_REFILL = 24

IgnoredReason = Literal[
    "empty",
    "too_large",
    "not_json",
    "not_an_object",
    "duplicate_field",
    "unknown_field",
    "wrong_type",
    "unreadable_time",
    "retained_without_id",
    "retained_without_time",
]
_FIELDS = frozenset({"camera", "at", "id", "note"})


class RefillMessageIgnored(ValueError):
    """A message on the refill topic that is not a refill; `reason` names why, without its contents."""

    def __init__(self, reason: IgnoredReason) -> None:
        super().__init__(f"Refill message ignored: {reason}")
        self.reason: IgnoredReason = reason


def reserved_mqtt_topics(frigate: FrigateSettings) -> tuple[str, ...]:
    """The topic filters YA-WAMF already reads or Frigate publishes under, which a refill topic must stay out of."""
    main_topic = frigate.main_topic.strip()
    frigate_tree = (f"{main_topic}/#",) if main_topic else ()
    return (*frigate_tree, f"{main_topic}/events", f"{main_topic}/available", frigate.audio_topic)


def _filter_matches(topic_filter: str, topic: str) -> bool:
    """Whether an MQTT topic filter, with its + and # wildcards, matches an exact topic."""
    filter_levels = topic_filter.split("/")
    topic_levels = topic.split("/")
    for index, level in enumerate(filter_levels):
        if level == "#":
            # "frigate/#" also matches "frigate" itself.
            return True
        if index >= len(topic_levels) or (level != "+" and level != topic_levels[index]):
            return False
    return len(filter_levels) == len(topic_levels)


def normalize_refill_topic(value: str | None, *, reserved: Iterable[str] = ()) -> str:
    """The exact topic refills arrive on, or "" for off. A wildcard would hear other traffic."""
    topic = (value or "").strip()
    if not topic:
        return ""
    if len(topic) > MAX_TOPIC_LENGTH:
        raise ValueError(f"The refill topic can be at most {MAX_TOPIC_LENGTH} characters.")
    if "#" in topic or "+" in topic:
        raise ValueError("The refill topic must be one exact topic, without the wildcards # or +.")
    if topic.startswith("$") or not topic.isprintable():
        raise ValueError("The refill topic cannot start with $ or contain control characters.")
    if any(_filter_matches(topic_filter, topic) for topic_filter in reserved if topic_filter):
        raise ValueError("The refill topic must be outside Frigate's topic and differ from the BirdNET-Go topic.")
    return topic


def _reject_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
    keys = [key for key, _value in pairs]
    if len(keys) != len(set(keys)):
        raise RefillMessageIgnored("duplicate_field")
    return dict(pairs)


def _text(body: dict[str, object], field: str) -> str | None:
    value = body.get(field)
    if value is None:
        return None
    if not isinstance(value, str):
        raise RefillMessageIgnored("wrong_type")
    return value


def parse_refill_message(payload: bytes, *, retained: bool) -> RefillRequest:
    """Read one message as a refill request, or say why it is not one.

    A retained message is delivered again on every reconnect, so it is read only when it carries an
    event id, which keeps every delivery to one refill, and its own time, because it can arrive
    hours after the refill it describes.
    """
    if len(payload) > MAX_PAYLOAD_BYTES:
        raise RefillMessageIgnored("too_large")
    if not payload.strip():
        # Also how a retained message is cleared.
        raise RefillMessageIgnored("empty")
    try:
        body = json.loads(payload.decode("utf-8"), object_pairs_hook=_reject_duplicates)
    except (UnicodeDecodeError, ValueError) as error:
        if isinstance(error, RefillMessageIgnored):
            raise
        raise RefillMessageIgnored("not_json") from None
    if not isinstance(body, dict):
        raise RefillMessageIgnored("not_an_object")
    if set(body) - _FIELDS:
        raise RefillMessageIgnored("unknown_field")
    at_text = _text(body, "at")
    try:
        refilled_at = parse_exact_instant(at_text) if at_text is not None else None
    except ValueError:
        raise RefillMessageIgnored("unreadable_time") from None
    event_id = _text(body, "id")
    if retained and event_id is None:
        raise RefillMessageIgnored("retained_without_id")
    if retained and refilled_at is None:
        raise RefillMessageIgnored("retained_without_time")
    return RefillRequest(
        source="mqtt",
        refilled_at=refilled_at,
        camera_name=_text(body, "camera"),
        note=_text(body, "note"),
        source_event_id=event_id,
    )


async def record_refill_message(payload: bytes, *, retained: bool, now: datetime) -> str:
    """Record the refill a message asks for, and say what happened: recorded, a repeat, or why not."""
    try:
        request = parse_refill_message(payload, retained=retained)
    except RefillMessageIgnored as ignored:
        log.warning("Refill message ignored", reason=ignored.reason, payload_len=len(payload), retained=retained)
        return f"ignored:{ignored.reason}"
    cameras = await refill_cameras_for(request.camera_name)
    try:
        async with get_db() as db:
            decision = await record_refill(
                FeederRefillRepository(db),
                request,
                now=now,
                cameras=cameras,
                daily_cap=REFILL_MQTT_DAILY_CAP,
                max_event_ids_per_refill=REFILL_MQTT_EVENT_IDS_PER_REFILL,
                refuse_deleted_events=True,
            )
    except RefillRefused as refused:
        log.warning("Refill message refused", reason=refused.code, retained=retained)
        return f"refused:{refused.code}"
    log.info(
        "Refill message handled",
        outcome=decision.outcome,
        refill_id=decision.refill.id if decision.refill else None,
        camera=decision.refill.camera_name if decision.refill else None,
    )
    return decision.outcome
