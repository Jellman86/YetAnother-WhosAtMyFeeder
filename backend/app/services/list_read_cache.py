"""Auth-safe short-TTL single-flight read caches for GET /api/visits and GET /api/events."""

from __future__ import annotations

import os
from typing import Any

from app.config import settings
from app.services.broadcaster import broadcaster
from app.services.review_queue_cache import ReviewQueueCache, invalidate_review_queue_cache

LIST_READ_CACHE_TTL_SECONDS = 10.0
LIST_READ_CACHE_MAX_ENTRIES = 64

READ_CACHE_INVALIDATING_BROADCAST_TYPES = frozenset(
    {
        "detection",
        "detection_updated",
        "detection_deleted",
        "reclassification_completed",
        "reclassification_failed",
        "audio_detected",
        "audio_history_changed",
        "settings_updated",
        "public_access_changed",
    }
)

# Tests turn this off so fixtures mutating SQLite directly never read a cached list.
_enabled = True
_listener_registered = False

visits_list_cache = ReviewQueueCache(
    ttl_seconds=LIST_READ_CACHE_TTL_SECONDS,
    max_entries=LIST_READ_CACHE_MAX_ENTRIES,
)
events_list_cache = ReviewQueueCache(
    ttl_seconds=LIST_READ_CACHE_TTL_SECONDS,
    max_entries=LIST_READ_CACHE_MAX_ENTRIES,
)


def read_cache_env_enabled() -> bool:
    """Return False when operators explicitly disable short-lived read caching via YAWAMF_READ_CACHE=0."""
    raw = os.environ.get("YAWAMF_READ_CACHE", "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def list_read_cache_enabled() -> bool:
    return _enabled and read_cache_env_enabled()


def set_list_read_cache_enabled(enabled: bool) -> None:
    global _enabled
    _enabled = enabled


def invalidate_list_read_caches() -> None:
    visits_list_cache.invalidate()
    events_list_cache.invalidate()


def list_read_settings_fingerprint(is_owner: bool) -> tuple[Any, ...]:
    """Snapshot every runtime setting that can alter presented visits/events rows."""
    public = settings.public_access
    classification = settings.classification
    return (
        bool(is_owner),
        bool(public.enabled),
        bool(public.show_camera_names) if not is_owner else True,
        bool(public.show_audio) if not is_owner else True,
        bool(public.show_ai_conversation) if not is_owner else True,
        str(public.location_precision) if not is_owner else "exact",
        str(public.historical_days_mode) if not is_owner else "all",
        int(public.show_historical_days) if not is_owner else 0,
        int(settings.visits.gap_seconds),
        round(float(classification.threshold), 6),
        tuple(classification.unknown_bird_labels or ()),
        bool(classification.display_common_names),
        bool(classification.scientific_name_primary),
        str(settings.ebird.locale or ""),
        int(settings.frigate.audio_correlation_window_seconds),
        os.environ.get("TZ", ""),
    )


def _invalidate_on_broadcast(message: dict[str, Any]) -> None:
    if isinstance(message, dict) and message.get("type") in READ_CACHE_INVALIDATING_BROADCAST_TYPES:
        invalidate_review_queue_cache()


def register_read_cache_broadcaster_listener() -> None:
    """Ensure background broadcasts (video reclassification, MQTT audio, deletions) invalidate read caches."""
    global _listener_registered
    if _listener_registered:
        return
    broadcaster.add_listener(_invalidate_on_broadcast)
    _listener_registered = True


register_read_cache_broadcaster_listener()
