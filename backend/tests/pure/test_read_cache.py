"""Short-TTL read cache: hits, coalescing, staleness and live-list invalidation."""

from __future__ import annotations

import asyncio

import pytest

from app.middleware import read_cache
from app.middleware.language import LanguageMiddleware
from app.middleware.public_calendar import PublicCalendarMiddleware
from app.middleware.read_cache import ReadCacheMiddleware, cache, cache_rule, normalize_query


@pytest.fixture(autouse=True)
def isolated_cache(monkeypatch, disable_dashboard_read_cache):
    monkeypatch.setenv("YAWAMF_READ_CACHE", "1")
    monkeypatch.setattr(read_cache, "DATA_CHANGE_REPEAT_SECONDS", 3600.0)
    cache.invalidate()
    cache.generation = 0
    cache.data_version = 0
    cache.data_changes = 0
    cache.hits = 0
    cache.coalesced = 0
    cache.misses = 0
    cache.invalidations = 0
    cache.inflight.clear()
    cache.inflight_version.clear()
    yield
    for task in list(read_cache._background_tasks):
        task.cancel()
    cache.entries.clear()
    cache.inflight.clear()


def _scope(path: str, query: bytes = b"", method: str = "GET", headers: list | None = None) -> dict:
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": query,
        "headers": [(b"accept-language", b"en")] if headers is None else headers,
        "client": ("127.0.0.1", 1234),
        "server": ("test", 80),
    }


async def _receive():
    return {"type": "http.request", "body": b"", "more_body": False}


class _App:
    def __init__(self, body: bytes = b"{}", status: int = 200, delay: float = 0, headers: list | None = None):
        self.body = body
        self.status = status
        self.delay = delay
        self.extra_headers = headers or []
        self.calls = 0

    async def __call__(self, scope, receive, send):
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        await send(
            {
                "type": "http.response.start",
                "status": self.status,
                "headers": [(b"content-type", b"application/json"), *self.extra_headers],
            }
        )
        await send({"type": "http.response.body", "body": self.body})


async def _call(middleware: ReadCacheMiddleware, scope: dict) -> list[dict]:
    messages: list[dict] = []

    async def send(message):
        messages.append(message)

    await middleware(scope, _receive, send)
    return messages


def _header(messages: list[dict], name: bytes) -> bytes | None:
    for message in messages:
        if message["type"] != "http.response.start":
            continue
        for key, value in message.get("headers", []):
            if key.lower() == name:
                return value
    return None


def _body(messages: list[dict]) -> bytes:
    return b"".join(message.get("body", b"") for message in messages if message["type"] == "http.response.body")


async def _drain() -> None:
    while read_cache._background_tasks:
        await asyncio.gather(*list(read_cache._background_tasks))


@pytest.mark.asyncio
async def test_a_repeated_dashboard_read_is_served_from_memory():
    app = _App(body=b'{"visits":1}')
    middleware = ReadCacheMiddleware(app)
    scope = _scope("/api/stats/daily-summary", b"window=today")

    first = await _call(middleware, scope)
    second = await _call(middleware, scope)

    assert app.calls == 1
    assert _header(first, b"x-yawamf-read-cache") is None
    assert _header(second, b"x-yawamf-read-cache") == b"hit"
    assert _body(second) == b'{"visits":1}'
    assert cache.hits == 1
    assert cache.misses == 1


@pytest.mark.asyncio
async def test_identical_in_flight_reads_share_one_computation():
    app = _App(delay=0.05, body=b'{"ok":true}')
    middleware = ReadCacheMiddleware(app)
    scope = _scope("/api/events/review-queue")

    first, second = await asyncio.gather(_call(middleware, scope), _call(middleware, scope))

    assert app.calls == 1
    assert _body(first) == _body(second) == b'{"ok":true}'
    assert {_header(first, b"x-yawamf-read-cache"), _header(second, b"x-yawamf-read-cache")} == {
        None,
        b"coalesced",
    }
    assert cache.coalesced == 1


@pytest.mark.asyncio
async def test_a_stale_dashboard_answer_returns_at_once_and_refreshes_once(monkeypatch):
    clock = {"now": 1_000.0}
    monkeypatch.setattr(read_cache.time, "monotonic", lambda: clock["now"])
    app = _App(body=b"first")
    middleware = ReadCacheMiddleware(app)
    scope = _scope("/api/stats/daily-summary")

    await _call(middleware, scope)
    clock["now"] = 1_011.0
    app.body = b"second"
    stale = await _call(middleware, scope)
    await _drain()
    fresh = await _call(middleware, scope)

    assert _header(stale, b"x-yawamf-read-cache") == b"stale"
    assert _body(stale) == b"first"
    assert app.calls == 2
    assert _header(fresh, b"x-yawamf-read-cache") == b"hit"
    assert _body(fresh) == b"second"


@pytest.mark.asyncio
async def test_an_answer_older_than_the_stale_window_is_recomputed(monkeypatch):
    clock = {"now": 1_000.0}
    monkeypatch.setattr(read_cache.time, "monotonic", lambda: clock["now"])
    app = _App()
    middleware = ReadCacheMiddleware(app)

    await _call(middleware, _scope("/api/audio/summary"))
    clock["now"] = 1_000.0 + read_cache.STALE_SECONDS + 1
    await _call(middleware, _scope("/api/audio/summary"))

    assert app.calls == 2
    assert cache.misses == 2


@pytest.mark.asyncio
async def test_the_review_queue_is_not_dropped_when_a_detection_is_saved():
    app = _App(body=b"queue")
    middleware = ReadCacheMiddleware(app)
    scope = _scope("/api/events/review-queue")

    await _call(middleware, scope)
    read_cache.on_broadcast({"type": "detection"})
    second = await _call(middleware, scope)

    assert app.calls == 1
    assert _header(second, b"x-yawamf-read-cache") == b"hit"
    assert cache.data_changes == 1


@pytest.mark.asyncio
async def test_a_new_or_deleted_capture_expires_the_visit_and_event_lists():
    app = _App(body=b"rows")
    middleware = ReadCacheMiddleware(app)
    assert middleware.live_enabled
    events = _scope("/api/events", b"limit=50")
    visits = _scope("/api/visits", b"limit=12")

    await _call(middleware, events)
    await _call(middleware, visits)
    read_cache.on_broadcast({"type": "detection"})
    await _call(middleware, events)
    read_cache.on_broadcast({"type": "detection_deleted"})
    await _call(middleware, visits)

    assert app.calls == 4


@pytest.mark.asyncio
async def test_an_update_to_an_existing_capture_stays_within_the_list_ttl():
    app = _App()
    middleware = ReadCacheMiddleware(app)
    scope = _scope("/api/events", b"limit=50")

    await _call(middleware, scope)
    read_cache.on_broadcast({"type": "detection_updated"})
    read_cache.on_broadcast({"type": "reclassification"})
    await _call(middleware, scope)

    assert app.calls == 1
    assert cache.data_changes == 0


@pytest.mark.asyncio
async def test_a_single_event_read_is_never_cached():
    app = _App()
    middleware = ReadCacheMiddleware(app)
    scope = _scope("/api/events", b"limit=50&event_id=abc")

    await _call(middleware, scope)
    await _call(middleware, scope)

    assert app.calls == 2
    assert cache_rule("/api/events", b"event_id=abc") is None


@pytest.mark.asyncio
async def test_a_write_under_api_clears_cached_reads_and_a_write_elsewhere_does_not():
    app = _App()
    middleware = ReadCacheMiddleware(app)
    summary = _scope("/api/stats/daily-summary")

    await _call(middleware, summary)
    await _call(middleware, _scope("/health", method="POST"))
    cached = await _call(middleware, summary)
    await _call(middleware, _scope("/api/settings", method="POST"))
    recomputed = await _call(middleware, summary)

    assert _header(cached, b"x-yawamf-read-cache") == b"hit"
    assert _header(recomputed, b"x-yawamf-read-cache") is None
    assert app.calls == 4


@pytest.mark.asyncio
async def test_errors_cookies_and_oversized_bodies_are_not_stored(monkeypatch):
    monkeypatch.setattr(read_cache, "MAX_BODY_BYTES", 4)
    middleware_status = ReadCacheMiddleware(_App(status=503))
    scope = _scope("/api/events/filters")
    await _call(middleware_status, scope)
    await _call(middleware_status, scope)

    middleware_cookie = ReadCacheMiddleware(_App(headers=[(b"set-cookie", b"session=secret")]))
    await _call(middleware_cookie, scope)
    await _call(middleware_cookie, scope)

    middleware_large = ReadCacheMiddleware(_App(body=b"12345"))
    await _call(middleware_large, scope)
    await _call(middleware_large, scope)

    assert middleware_status.app.calls == 2
    assert middleware_cookie.app.calls == 2
    assert middleware_large.app.calls == 2


@pytest.mark.asyncio
async def test_answers_do_not_cross_credentials_and_ignore_volatile_headers():
    app = _App()
    middleware = ReadCacheMiddleware(app)
    path = "/api/leaderboard/species"

    await _call(middleware, _scope(path, headers=[(b"authorization", b"Bearer one"), (b"user-agent", b"a")]))
    await _call(middleware, _scope(path, headers=[(b"authorization", b"Bearer one"), (b"user-agent", b"b")]))
    await _call(middleware, _scope(path, headers=[(b"authorization", b"Bearer two"), (b"user-agent", b"a")]))

    assert app.calls == 2


@pytest.mark.asyncio
async def test_the_cache_can_be_turned_off(monkeypatch):
    monkeypatch.setenv("YAWAMF_READ_CACHE", "0")
    app = _App()
    middleware = ReadCacheMiddleware(app)
    scope = _scope("/api/garden/timeline")

    await _call(middleware, scope)
    await _call(middleware, scope)

    assert app.calls == 2
    assert cache.entries == {}


@pytest.mark.asyncio
async def test_a_follower_stops_waiting_when_the_shared_computation_does_not_finish(monkeypatch):
    monkeypatch.setattr(read_cache, "COALESCE_WAIT_SECONDS", 0.05)
    app = _App(delay=0.3)
    middleware = ReadCacheMiddleware(app)
    scope = _scope("/api/garden/visits")

    leader = asyncio.create_task(_call(middleware, scope))
    await asyncio.sleep(0.01)
    await _call(middleware, scope)
    await leader

    assert app.calls == 2


@pytest.mark.asyncio
async def test_a_live_list_does_not_wait_on_a_computation_started_before_the_change():
    app = _App(delay=0.2, body=b"before")
    middleware = ReadCacheMiddleware(app)
    scope = _scope("/api/visits", b"limit=12")

    leader = asyncio.create_task(_call(middleware, scope))
    await asyncio.sleep(0.01)
    cache.data_changed()
    follower = await _call(middleware, scope)
    await leader

    assert app.calls == 2
    assert _body(follower) == b"before"
    assert _header(follower, b"x-yawamf-read-cache") is None


@pytest.mark.asyncio
async def test_a_disconnected_client_does_not_cancel_the_shared_computation():
    started = asyncio.Event()
    release = asyncio.Event()

    class _Gated:
        calls = 0

        async def __call__(self, scope, receive, send):
            self.calls += 1
            started.set()
            await release.wait()
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"kept"})

    app = _Gated()
    middleware = ReadCacheMiddleware(app)
    scope = _scope("/api/diagnostics/workspace")
    leader = asyncio.create_task(_call(middleware, scope))
    await started.wait()
    leader.cancel()
    with pytest.raises(asyncio.CancelledError):
        await leader
    release.set()
    await _drain()
    follower = await _call(middleware, scope)

    assert app.calls == 1
    assert _header(follower, b"x-yawamf-read-cache") == b"hit"
    assert _body(follower) == b"kept"


@pytest.mark.asyncio
async def test_a_stale_refresh_finishes_through_the_inner_request_middleware(monkeypatch):
    clock = {"now": 5_000.0}
    monkeypatch.setattr(read_cache.time, "monotonic", lambda: clock["now"])
    app = _App(body=b"inner")
    middleware = ReadCacheMiddleware(PublicCalendarMiddleware(LanguageMiddleware(app)))
    scope = _scope("/api/events/filters")

    await _call(middleware, scope)
    clock["now"] = 5_011.0
    await _call(middleware, scope)
    await asyncio.wait_for(_drain(), timeout=2)

    assert app.calls == 2


@pytest.mark.asyncio
async def test_the_oldest_cached_answer_is_dropped_when_the_cache_is_full(monkeypatch):
    monkeypatch.setattr(read_cache, "MAX_ENTRIES", 2)
    app = _App()
    middleware = ReadCacheMiddleware(app)
    first = _scope("/api/audio/summary", b"n=1")
    second = _scope("/api/audio/species", b"n=1")
    third = _scope("/api/events/filters", b"n=1")

    await _call(middleware, first)
    await _call(middleware, second)
    await _call(middleware, third)
    await _call(middleware, first)

    assert app.calls == 4
    assert len(cache.entries) == 2


def test_rolling_window_instants_share_a_bucket_and_a_single_record_does_not():
    early = b"start_time=2026-12-21T15:00:01Z&end_time=2026-12-21T16:00:02Z&limit=12"
    later = b"limit=12&end_time=2026-12-21T16:00:08Z&start_time=2026-12-21T15:00:09Z"
    next_bucket = b"start_time=2026-12-21T15:00:11Z&end_time=2026-12-21T16:00:08Z&limit=12"

    assert normalize_query(early, 60) == normalize_query(later, 60)
    assert normalize_query(early, 10) != normalize_query(next_bucket, 10)
    assert normalize_query(b"start_time=not-a-date", 10) == b"start_time=not-a-date"
    assert cache_rule("/api/visits", b"limit=12") == (15.0, 60, True)
    assert cache_rule("/api/events", b"event_id=kept") is None
    assert cache_rule("/health", b"") is None


def test_broadcasts_other_than_a_data_change_are_ignored():
    read_cache.on_broadcast("not-a-message")  # type: ignore[arg-type]
    read_cache.on_broadcast({"type": "detection_updated"})

    assert cache.data_changes == 0
