"""Short-TTL response cache with single-flight coalescing for heavy read endpoints.

An open dashboard re-reads the same endpoints every few seconds. When each read
holds a pooled SQLite connection for tens of seconds, overlapping polls drain
the pool and live classification waits behind them. A browser abort does not
stop work that has already started.

Identical GETs for an allowlisted path are served from memory while the answer
is fresh. Identical GETs that arrive while one answer is being computed wait
for that one computation instead of each taking a connection. After the fresh
TTL, a dashboard figure up to ``STALE_SECONDS`` old is returned at once while
one refresh recomputes it.

The review queue is one of those figures. Dropping it on every saved detection
made the cache miss whenever birds were arriving, so polls waited on the full
computation. It now stays for its TTL. The visit and event lists do not: a new
or deleted capture advances a data version, and a list computed under an older
version is never served. Updates to an existing capture (video result,
reclassification) stay within the list TTL, because expiring on every one of
those drops the hit rate while video analysis is running.

Everything else, including media, SSE and ``/health``, passes straight through.
Disable the cache with ``YAWAMF_READ_CACHE=0``.
"""

from __future__ import annotations

import asyncio
import os
import time
from datetime import datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode

from starlette.types import ASGIApp, Message, Receive, Scope, Send

# path -> seconds an answer may be reused
CACHEABLE_GET_PATHS: dict[str, float] = {
    "/api/stats/daily-summary": 10.0,
    "/api/events/review-queue": 15.0,
    "/api/garden/visits": 10.0,
    "/api/leaderboard/species": 10.0,
    "/api/audio/species": 10.0,
    "/api/audio/summary": 10.0,
    "/api/diagnostics/workspace": 5.0,
    "/api/events/filters": 10.0,
    "/api/garden/timeline": 10.0,
}

# Live lists: (seconds an answer may be reused, seconds rolling instants are
# floored to for the key). Answers also expire when stored data changes, so the
# longer reuse never hides a new or removed capture.
LIVE_GET_PATHS: dict[str, tuple[float, int]] = {
    "/api/visits": (15.0, 60),
    "/api/events": (15.0, 60),
}
# A single record read is always answered fresh.
_LIVE_UNCACHED_PARAMS = (b"event_id=",)

# Broadcast types that add or remove list rows, or change who may see what.
_DATA_CHANGE_TYPES = frozenset(
    {
        "detection",
        "detection_deleted",
        "settings_updated",
        "public_access_changed",
    }
)
# A broadcast is also re-applied this many seconds later, in case a writer
# broadcast just before its own commit became visible to other connections.
DATA_CHANGE_REPEAT_SECONDS = 1.0

# Longest a follower waits for the identical in-flight computation before it
# runs its own, so one stuck computation cannot hold other readers forever.
COALESCE_WAIT_SECONDS = 60.0
MAX_ENTRIES = 256
MAX_BODY_BYTES = 4 * 1024 * 1024

# After its fresh TTL an answer may still be served, at once, while one refresh
# recomputes it, until it is this old. Without this, every TTL expiry made a
# poll wait for the full contended computation.
STALE_SECONDS = 90.0

# The dashboard sends its window as exact instants taken from the browser clock,
# so consecutive reads never repeat a query string. For the cache key only,
# those instants are floored; the request itself is passed through unchanged.
WINDOW_BUCKET_SECONDS = 10
_WINDOW_PARAMS = frozenset({"start_time", "end_time", "start", "end"})

_VOLATILE_HEADERS = frozenset(
    {
        b"user-agent",
        b"accept-encoding",
        b"connection",
        b"content-length",
        b"referer",
        b"x-real-ip",
        b"x-forwarded-for",
        b"x-forwarded-proto",
        b"x-forwarded-host",
        b"host",
        b"sec-fetch-dest",
        b"sec-fetch-mode",
        b"sec-fetch-site",
        b"sec-ch-ua",
        b"sec-ch-ua-mobile",
        b"sec-ch-ua-platform",
        b"priority",
        b"dnt",
        b"pragma",
        b"cache-control",
        b"if-none-match",
        b"if-modified-since",
        b"accept",
    }
)

_CACHE_HEADER = b"x-yawamf-read-cache"


def cache_enabled() -> bool:
    return os.environ.get("YAWAMF_READ_CACHE", "1") != "0"


class _Entry:
    __slots__ = ("status", "headers", "body", "stored", "expires", "data_version")

    def __init__(
        self,
        status: int,
        headers: list[tuple[bytes, bytes]],
        body: bytes,
        stored: float,
        ttl: float,
        data_version: int | None = None,
    ) -> None:
        self.status = status
        self.headers = headers
        self.body = body
        self.stored = stored
        self.expires = stored + ttl
        # None: not tied to data changes. Otherwise the data version it was computed under.
        self.data_version = data_version

    def fresh(self, now: float) -> bool:
        return self.expires > now

    def usable_stale(self, now: float) -> bool:
        return now - self.stored <= STALE_SECONDS


def _bucket_instant(value: str, bucket_seconds: int = WINDOW_BUCKET_SECONDS) -> str:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    floored = int(parsed.timestamp() // bucket_seconds * bucket_seconds)
    return f"b{floored}"


def normalize_query(query: bytes, bucket_seconds: int = WINDOW_BUCKET_SECONDS) -> bytes:
    if not query:
        return query
    try:
        pairs = parse_qsl(query.decode("latin-1"), keep_blank_values=True)
    except ValueError:
        return query
    normalized = sorted(
        (name, _bucket_instant(value, bucket_seconds) if name in _WINDOW_PARAMS else value) for name, value in pairs
    )
    return urlencode(normalized).encode("latin-1")


def cache_key(scope: Scope, bucket_seconds: int = WINDOW_BUCKET_SECONDS) -> tuple:
    raw_headers = scope.get("headers", [])
    headers = tuple(sorted((k.lower(), v) for k, v in raw_headers if k.lower() not in _VOLATILE_HEADERS))
    query = scope.get("query_string", b"")
    if isinstance(query, str):
        query = query.encode("latin-1")
    return (scope["path"], normalize_query(query, bucket_seconds), headers)


def cache_rule(path: str, query: bytes) -> tuple[float, int, bool] | None:
    """``(ttl, key bucket seconds, live)`` for a cacheable GET, or None to pass it through."""
    live = LIVE_GET_PATHS.get(path)
    if live is not None:
        if any(query.startswith(param) or (b"&" + param) in query for param in _LIVE_UNCACHED_PARAMS):
            return None
        return live[0], live[1], True
    ttl = CACHEABLE_GET_PATHS.get(path)
    if ttl is None:
        return None
    return ttl, WINDOW_BUCKET_SECONDS, False


class ReadCache:
    def __init__(self) -> None:
        self.entries: dict[tuple, _Entry] = {}
        self.inflight: dict[tuple, asyncio.Future] = {}
        # Data version each live in-flight computation started under.
        self.inflight_version: dict[tuple, int] = {}
        self.generation = 0
        self.data_version = 0
        self.data_changes = 0
        self.hits = 0
        self.coalesced = 0
        self.misses = 0
        self.invalidations = 0

    def invalidate(self) -> None:
        self.generation += 1
        self.entries.clear()
        self.invalidations += 1

    def data_changed(self) -> None:
        """Stored data changed: no live-list answer computed before now is served again."""
        self.data_version += 1
        self.data_changes += 1

    def get(self, key: tuple) -> _Entry | None:
        """The stored answer if it is fresh or still usable while it refreshes."""
        entry = self.entries.get(key)
        if entry is None:
            return None
        now = time.monotonic()
        if entry.data_version is not None and (entry.data_version != self.data_version or not entry.fresh(now)):
            # Live lists are fresh or recomputed; they are never served stale.
            self.entries.pop(key, None)
            return None
        if not entry.usable_stale(now):
            self.entries.pop(key, None)
            return None
        return entry

    def store(self, key: tuple, entry: _Entry) -> None:
        if len(self.entries) >= MAX_ENTRIES:
            now = time.monotonic()
            for stale in [stored_key for stored_key, stored in self.entries.items() if not stored.usable_stale(now)]:
                self.entries.pop(stale, None)
            while len(self.entries) >= MAX_ENTRIES and self.entries:
                self.entries.pop(next(iter(self.entries)))
        self.entries[key] = entry


cache = ReadCache()
_background_tasks: set[asyncio.Task] = set()


def on_broadcast(message: dict[str, Any]) -> None:
    """Broadcaster listener: must return at once and never raise."""
    if not isinstance(message, dict) or message.get("type") not in _DATA_CHANGE_TYPES:
        return
    cache.data_changed()
    try:
        asyncio.get_running_loop().call_later(DATA_CHANGE_REPEAT_SECONDS, cache.data_changed)
    except RuntimeError:
        pass


_listener_registered = False


def register_data_change_listener() -> bool:
    """Subscribe the cache to the app's broadcaster once. False if it cannot be reached."""
    global _listener_registered
    if _listener_registered:
        return True
    try:
        from app.services.broadcaster import broadcaster
    except Exception:
        return False
    broadcaster.add_listener(on_broadcast)
    _listener_registered = True
    return True


def _background_receive() -> Receive:
    """Body for a refresh the client did not send, which never looks disconnected.

    The inner language middleware reads the request body before it calls the
    route. Answering that read with an empty body lets the refresh reach the
    route; waiting forever after that keeps a client abort from cancelling it.
    """
    body_sent = False

    async def receive() -> Message:
        nonlocal body_sent
        if not body_sent:
            body_sent = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.get_running_loop().create_future()
        return {"type": "http.disconnect"}

    return receive


async def _drop_send(_message: Message) -> None:
    return None


async def _send_entry(send: Send, entry: _Entry, state: str) -> None:
    headers = [(key, value) for key, value in entry.headers if key.lower() != _CACHE_HEADER]
    headers.append((_CACHE_HEADER, state.encode()))
    await send({"type": "http.response.start", "status": entry.status, "headers": headers})
    await send({"type": "http.response.body", "body": entry.body})


def _finish(future: asyncio.Future):
    def callback(task: asyncio.Task) -> None:
        if not task.cancelled():
            task.exception()
        if not future.done():
            future.set_result(None)

    return callback


class ReadCacheMiddleware:
    """Pure ASGI middleware. See the module docstring."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        # Without the data-change listener the live lists would not expire on a new
        # capture, so they are then not cached at all.
        self.live_enabled = register_data_change_listener()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not cache_enabled():
            await self.app(scope, receive, send)
            return
        method = scope.get("method", "GET")
        path = scope.get("path", "")
        if method not in ("GET", "HEAD", "OPTIONS"):
            writing = path.startswith("/api/")
            if writing:
                cache.invalidate()
            try:
                await self.app(scope, receive, send)
            finally:
                if writing:
                    cache.invalidate()
            return
        query = scope.get("query_string", b"")
        if isinstance(query, str):
            query = query.encode("latin-1")
        rule = cache_rule(path, query) if method == "GET" else None
        if rule is None or (rule[2] and not self.live_enabled):
            await self.app(scope, receive, send)
            return
        ttl, bucket_seconds, live = rule

        key = cache_key(scope, bucket_seconds)
        now = time.monotonic()
        hit = cache.get(key)
        if hit is not None:
            if hit.fresh(now):
                cache.hits += 1
                await _send_entry(send, hit, "hit")
                return
            # Stale but usable: answer now, and refresh once in the background.
            pending = cache.inflight.get(key)
            if pending is None or pending.done():
                self._start(scope, key, ttl, live, receive=None)
            cache.hits += 1
            await _send_entry(send, hit, "stale")
            return

        pending = cache.inflight.get(key)
        if live and pending is not None and cache.inflight_version.get(key) != cache.data_version:
            # Started before the latest data change: its answer may lack the change.
            pending = None
        if pending is not None and not pending.done():
            try:
                entry = await asyncio.wait_for(asyncio.shield(pending), COALESCE_WAIT_SECONDS)
            except TimeoutError:
                entry = None
            if entry is not None and (not live or entry.data_version == cache.data_version):
                cache.coalesced += 1
                await _send_entry(send, entry, "coalesced")
                return
            # Not cacheable, failed, or computed under an older list version.
            await self.app(scope, receive, send)
            return

        cache.misses += 1
        computation = self._start(scope, key, ttl, live, receive=receive, send=send)
        # Shielded: if this client disconnects, the computation still finishes,
        # stores its answer and releases whatever it holds.
        await asyncio.shield(computation)

    def _start(
        self,
        scope: Scope,
        key: tuple,
        ttl: float,
        live: bool,
        receive: Receive | None,
        send: Send | None = None,
    ) -> asyncio.Task:
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()
        cache.inflight[key] = future
        if live:
            cache.inflight_version[key] = cache.data_version
        else:
            cache.inflight_version.pop(key, None)
        if send is None:
            computation = loop.create_task(
                self._compute(scope, _background_receive(), _drop_send, key, ttl, live, future)
            )
        else:
            assert receive is not None
            computation = loop.create_task(self._compute(scope, receive, send, key, ttl, live, future))
        _background_tasks.add(computation)
        computation.add_done_callback(_background_tasks.discard)
        computation.add_done_callback(_finish(future))
        return computation

    async def _compute(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
        key: tuple,
        ttl: float,
        live: bool,
        future: asyncio.Future,
    ) -> None:
        generation = cache.generation
        # Read before the computation starts: a change during it leaves this answer already outdated.
        data_version = cache.data_version if live else None
        started = False
        status = 0
        headers: list[tuple[bytes, bytes]] = []
        chunks: list[bytes] = []
        size = 0
        cacheable = True
        client_gone = False

        async def capture(message: Message) -> None:
            nonlocal started, status, headers, size, cacheable, client_gone
            if message["type"] == "http.response.start":
                started = True
                status = int(message["status"])
                headers = list(message.get("headers", []))
                if status != 200 or any(header_name.lower() == b"set-cookie" for header_name, _ in headers):
                    cacheable = False
            elif message["type"] == "http.response.body":
                body = message.get("body", b"")
                if cacheable:
                    size += len(body)
                    if size > MAX_BODY_BYTES:
                        cacheable = False
                        chunks.clear()
                    else:
                        chunks.append(body)
            if client_gone:
                return
            try:
                await send(message)
            except Exception:
                client_gone = True

        completed = False
        try:
            await self.app(scope, receive, capture)
            completed = True
        finally:
            entry = None
            if completed and cacheable and started and generation == cache.generation:
                entry = _Entry(status, headers, b"".join(chunks), time.monotonic(), ttl, data_version)
                cache.store(key, entry)
            if cache.inflight.get(key) is future:
                cache.inflight.pop(key, None)
                cache.inflight_version.pop(key, None)
            if not future.done():
                future.set_result(entry)
