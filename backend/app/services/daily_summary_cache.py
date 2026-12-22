"""Short-TTL cache with single-flight coalescing for GET /api/stats/daily-summary."""

from app.services.review_queue_cache import ReviewQueueCache

DAILY_SUMMARY_CACHE_TTL_SECONDS = 10.0
DAILY_SUMMARY_CACHE_MAX_ENTRIES = 64

# Tests turn this off: they change the database directly and read the summary again.
_enabled = True

daily_summary_cache = ReviewQueueCache(
    ttl_seconds=DAILY_SUMMARY_CACHE_TTL_SECONDS,
    max_entries=DAILY_SUMMARY_CACHE_MAX_ENTRIES,
)


def daily_summary_cache_enabled() -> bool:
    from app.services.list_read_cache import read_cache_env_enabled

    return _enabled and read_cache_env_enabled()


def set_daily_summary_cache_enabled(enabled: bool) -> None:
    global _enabled
    _enabled = enabled


def invalidate_daily_summary_cache() -> None:
    daily_summary_cache.invalidate()
