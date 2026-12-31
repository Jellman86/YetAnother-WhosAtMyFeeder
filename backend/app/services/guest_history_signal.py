"""Which field-free invalidation a guest's live stream receives for a history message.

A guest page must drop what it holds at once when records leave the shared history, but it must
not drop anything when a capture arrives, or a busy feeder would keep the page from ever loading.
So a narrowing travels as its own signal. Narrowing is an allowlist: a delete, an update whose
record is now hidden, or a record that left the history to wait for the owner. Any other message
about a capture held for review gives no signal, because a guest never had that capture; nor does
hiding or deleting one that was still waiting (``was_held``). Other recognised history messages are
ordinary changes. Neither signal carries an identifier or any other field from the producer.
"""

from collections.abc import Mapping
from typing import Final

PUBLIC_HISTORY_CHANGED: Final = "public_history_changed"
PUBLIC_HISTORY_NARROWED: Final = "public_history_narrowed"

_HISTORY_MESSAGE_TYPES: Final = frozenset(
    {"detection", "detection_updated", "detection_deleted", "audio_history_changed"}
)


def guest_history_signal(message: Mapping[str, object]) -> str | None:
    """The guest signal for an owner history message, or None when it tells a guest nothing."""
    event_type = message.get("type")
    if not isinstance(event_type, str) or event_type not in _HISTORY_MESSAGE_TYPES:
        return None
    payload = message.get("data")
    data = payload if isinstance(payload, Mapping) else {}
    if data.get("held_for_review") is True:
        return PUBLIC_HISTORY_NARROWED if data.get("left_history") is True else None
    if event_type == "detection_deleted" or (event_type != "detection" and data.get("is_hidden") is True):
        return None if data.get("was_held") is True else PUBLIC_HISTORY_NARROWED
    return PUBLIC_HISTORY_CHANGED
