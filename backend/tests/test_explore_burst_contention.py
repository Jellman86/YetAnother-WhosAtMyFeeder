"""An Explorer read nobody is waiting for must not hold up the page somebody asked for (#1390)."""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager

import pytest
import uvicorn
from fastapi import Request
from httpx import AsyncClient

from app.config import settings
from app.database import DatabasePool, get_db, interrupt_if_cancelled
from app.main import app
from app.repositories.detection_repository import DetectionRepository
from app.repositories.explorer_facet_repository import ExplorerFacetRepository
from app.repositories.visit_repository import VisitPage, VisitRepository
from app.services.list_read_cache import invalidate_list_read_caches, set_list_read_cache_enabled
from app.services.review_queue_cache import ReviewQueueCache
from app.utils.client_disconnect import run_while_connected

# Several seconds of work for SQLite, so a read that is not stopped is plainly still running.
SLOW_SQL = "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 40000000) SELECT COUNT(*) FROM n"
PROMPT_SECONDS = 2.0


async def _until(condition, seconds: float = PROMPT_SECONDS) -> None:
    async with asyncio.timeout(seconds):
        while not condition():
            await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_an_abandoned_read_stops_once_another_read_is_waiting():
    cache = ReviewQueueCache(ttl_seconds=30.0)
    started, stopped = asyncio.Event(), asyncio.Event()

    async def slow():
        started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            stopped.set()
            raise

    async def page_2():
        return "page 2"

    first = asyncio.create_task(cache.get_or_compute(("page 1",), slow))
    await started.wait()
    first.cancel()
    await asyncio.gather(first, return_exceptions=True)
    assert not stopped.is_set()

    async with asyncio.timeout(PROMPT_SECONDS):
        assert await cache.get_or_compute(("page 2",), page_2) == "page 2"
    assert stopped.is_set()
    assert cache.max_active_computes == 1


@pytest.mark.asyncio
async def test_a_read_abandoned_while_another_already_waits_stops_at_once():
    cache = ReviewQueueCache(ttl_seconds=30.0)
    started = asyncio.Event()

    async def slow():
        started.set()
        await asyncio.sleep(30)

    async def page_2():
        return "page 2"

    first = asyncio.create_task(cache.get_or_compute(("page 1",), slow))
    await started.wait()
    second = asyncio.create_task(cache.get_or_compute(("page 2",), page_2))
    await asyncio.sleep(0.02)
    assert not second.done()

    first.cancel()
    async with asyncio.timeout(PROMPT_SECONDS):
        assert await second == "page 2"


@pytest.mark.asyncio
async def test_an_abandoned_read_nobody_waits_behind_is_finished_and_kept():
    """A browser that timed out finds the answer when it asks again, rather than starting over for ever."""
    cache = ReviewQueueCache(ttl_seconds=30.0)
    started, release = asyncio.Event(), asyncio.Event()
    runs = 0

    async def compute():
        nonlocal runs
        runs += 1
        started.set()
        await release.wait()
        return "answer"

    first = asyncio.create_task(cache.get_or_compute(("page 1",), compute))
    await started.wait()
    first.cancel()
    await asyncio.gather(first, return_exceptions=True)
    release.set()
    await asyncio.sleep(0.02)

    assert await cache.get_or_compute(("page 1",), compute) == "answer"
    assert runs == 1


@pytest.mark.asyncio
async def test_a_caller_never_joins_a_read_that_is_being_stopped():
    cache = ReviewQueueCache(ttl_seconds=30.0)
    started = asyncio.Event()
    runs = 0

    async def compute():
        nonlocal runs
        runs += 1
        started.set()
        if runs == 1:
            await asyncio.sleep(30)
        return runs

    async def other():
        return "other"

    first = asyncio.create_task(cache.get_or_compute(("page 1",), compute))
    await started.wait()
    first.cancel()
    await asyncio.gather(first, return_exceptions=True)
    waiting = asyncio.create_task(cache.get_or_compute(("page 2",), other))
    again = asyncio.create_task(cache.get_or_compute(("page 1",), compute))
    async with asyncio.timeout(PROMPT_SECONDS):
        assert await waiting == "other"
        assert await again == 2


@pytest.mark.asyncio
async def test_two_reads_slower_than_their_browsers_wait_are_both_answered_in_the_end():
    """Each gives way once. If they did so every time, both would start over for ever and neither would finish."""
    cache = ReviewQueueCache(ttl_seconds=30.0)
    running: list[str] = []
    finish = asyncio.Event()

    def ask(page: str) -> asyncio.Task[str]:
        async def compute():
            running.append(page)
            await finish.wait()
            return page

        return asyncio.create_task(cache.get_or_compute((page,), compute))

    async def give_up(caller: asyncio.Task[str]) -> None:
        caller.cancel()
        await asyncio.gather(caller, return_exceptions=True)

    page_1 = ask("page 1")
    await _until(lambda: running == ["page 1"])
    page_2 = ask("page 2")
    await asyncio.sleep(0)
    await give_up(page_1)
    await _until(lambda: running == ["page 1", "page 2"])
    page_1 = ask("page 1")
    await asyncio.sleep(0)
    await give_up(page_2)
    await _until(lambda: running == ["page 1", "page 2", "page 1"])
    page_2 = ask("page 2")
    await asyncio.sleep(0)
    await give_up(page_1)
    finish.set()

    async with asyncio.timeout(PROMPT_SECONDS):
        assert await page_2 == "page 2"
        assert await ask("page 1") == "page 1"
    assert running == ["page 1", "page 2", "page 1", "page 2"]


@pytest.mark.asyncio
async def test_a_read_that_gave_way_before_and_has_not_started_again_never_holds_up_a_wanted_page():
    """Turning quickly through pages opened before must not leave each of them to be read in full first."""
    cache = ReviewQueueCache(ttl_seconds=30.0)
    running: list[str] = []
    finish = asyncio.Event()

    def ask(page: str) -> asyncio.Task[str]:
        async def compute():
            running.append(page)
            await finish.wait()
            return page

        return asyncio.create_task(cache.get_or_compute((page,), compute))

    async def turn_to(page: str, leaving: asyncio.Task[str]) -> asyncio.Task[str]:
        leaving.cancel()
        await asyncio.gather(leaving, return_exceptions=True)
        reading = ask(page)
        await asyncio.sleep(0)
        return reading

    reading = ask("page 1")
    for page in ("page 2", "page 3"):
        await _until(lambda: len(running) == int(page[-1]) - 1)
        reading = await turn_to(page, reading)
    await _until(lambda: running == ["page 1", "page 2", "page 3"])
    # Page 1 gave way before, so this time it keeps its turn; page 2 has not had one yet.
    reading = await turn_to("page 1", reading)
    await _until(lambda: running[-1] == "page 1")
    reading = await turn_to("page 2", reading)
    reading = await turn_to("page 4", reading)
    finish.set()
    async with asyncio.timeout(PROMPT_SECONDS):
        assert await reading == "page 4"
    assert running == ["page 1", "page 2", "page 3", "page 1", "page 4"]


@pytest.mark.asyncio
async def test_a_read_cancelled_as_its_answer_arrives_leaves_a_connection_that_can_save(tmp_path):
    """SQLite's interrupt outlives the read while its unread answer does, and fails whatever runs next."""
    pool = DatabasePool(str(tmp_path / "history.db"), pool_size=1)
    await pool.initialize()
    try:
        connection = await pool.acquire("setup")
        await connection.execute("CREATE TABLE seen (name TEXT)")
        await connection.executemany("INSERT INTO seen VALUES (?)", [("Robin",)] * 50)
        await connection.commit()
        await pool.release(connection)

        async def read():
            held = await pool.acquire("read")
            try:
                async with interrupt_if_cancelled(held):
                    await held.execute("SELECT name FROM seen")
            finally:
                await pool.release(held)

        task = asyncio.create_task(read())
        await asyncio.sleep(0)
        # The loop stands still while SQLite answers, so the cancel is next in line behind the answer.
        time.sleep(0.05)
        asyncio.get_running_loop().call_soon(task.cancel)
        # Holding the outcome keeps the unread answer alive, as an error report or the collector's delay does.
        with pytest.raises(asyncio.CancelledError) as _outcome:
            await task

        connection = await pool.acquire("save")
        await connection.execute("INSERT INTO seen VALUES ('Wren')")
        await connection.commit()
        assert await connection.execute_fetchall("SELECT COUNT(*) FROM seen") == [(51,)]
        await pool.release(connection)
        assert pool.get_status()["available_connections"] == 1
    finally:
        await pool.close_all()


@pytest.mark.asyncio
async def test_a_read_cancelled_after_the_pool_closed_is_still_cancelled(tmp_path):
    pool = DatabasePool(str(tmp_path / "history.db"), pool_size=1)
    await pool.initialize()
    connection = await pool.acquire("read")

    async def read():
        async with interrupt_if_cancelled(connection):
            await asyncio.sleep(30)

    task = asyncio.create_task(read())
    await asyncio.sleep(0)
    await pool.close_all()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
async def test_a_cancelled_read_gives_its_connection_back_without_finishing_the_query(tmp_path):
    pool = DatabasePool(str(tmp_path / "history.db"), pool_size=1)
    await pool.initialize()
    try:
        connection = await pool.acquire("read")

        async def read():
            async with interrupt_if_cancelled(connection):
                await connection.execute_fetchall(SLOW_SQL)

        task = asyncio.create_task(read())
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        async with asyncio.timeout(PROMPT_SECONDS):
            await pool.release(connection)
        # The connection is as good as new for the next reader.
        assert await connection.execute_fetchall("SELECT 1") == [(1,)]
    finally:
        await pool.close_all()


@pytest.mark.asyncio
async def test_a_request_that_cannot_tell_whether_its_client_is_there_is_answered():
    async def work():
        await asyncio.sleep(0)
        return "answer"

    assert await run_while_connected(Request({"type": "http", "path": "/", "headers": []}), work()) == "answer"


@asynccontextmanager
async def _served():
    """The app behind a real server: only a real connection can be dropped the way a browser drops one."""
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, lifespan="off", log_level="error"))
    serving = asyncio.create_task(server.serve())
    try:
        await _until(lambda: server.started, 10)
        yield server.servers[0].sockets[0].getsockname()[1]
    finally:
        server.should_exit = True
        await serving


async def _abandon(port: int, path: str, started: asyncio.Event) -> None:
    _, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(f"GET {path} HTTP/1.1\r\nHost: test\r\n\r\n".encode())
    await writer.drain()
    async with asyncio.timeout(PROMPT_SECONDS):
        await started.wait()
    writer.close()


@pytest.mark.asyncio
@pytest.mark.usefixtures("history_pool")
@pytest.mark.parametrize(
    ("abandoned", "next_page"),
    [
        ("/api/visits?limit=24&offset=0", "/api/visits?limit=24&offset=24"),
        ("/api/visits/visit-1/captures", "/api/visits?limit=24&offset=24"),
        ("/api/events?limit=24&offset=0&fields=list", "/api/events?limit=24&offset=24&fields=list"),
        ("/api/events/count", "/api/visits?limit=24&offset=24"),
        ("/api/events/count?with_visit_count=true", "/api/visits?limit=24&offset=24"),
        ("/api/events/filters?unit=visits&force_refresh=true", "/api/visits?limit=24&offset=24"),
    ],
)
async def test_the_next_page_does_not_wait_for_a_read_the_browser_gave_up_on(monkeypatch, abandoned, next_page):
    monkeypatch.delenv("YAWAMF_READ_CACHE", raising=False)
    monkeypatch.setattr(settings.auth, "enabled", False)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    set_list_read_cache_enabled(True)
    invalidate_list_read_caches()
    started, stopped = asyncio.Event(), asyncio.Event()

    async def slow(self):
        started.set()
        try:
            await self.db.execute_fetchall(SLOW_SQL)
        except asyncio.CancelledError:
            stopped.set()
            raise

    async def list_visits(self, *, offset, **_):
        if offset == 0:
            await slow(self)
        return VisitPage([], 30, 30)

    async def get_all(self, *, offset, **_):
        if offset == 0:
            await slow(self)
        return []

    async def facet_counts(self, facets, **_):
        await slow(self)
        return [{} for _ in facets]

    async def visit_captures(self, visit_id, **_):
        await slow(self)
        return [], 0

    async def capture_and_visit_counts(self, **_):
        await slow(self)
        return 0, 0

    async def get_count(self, **_):
        await slow(self)
        return 0

    monkeypatch.setattr(VisitRepository, "list_visits", list_visits)
    monkeypatch.setattr(VisitRepository, "visit_captures", visit_captures)
    monkeypatch.setattr(VisitRepository, "capture_and_visit_counts", capture_and_visit_counts)
    monkeypatch.setattr(DetectionRepository, "get_count", get_count)
    monkeypatch.setattr(DetectionRepository, "get_all", get_all)
    monkeypatch.setattr(ExplorerFacetRepository, "facet_counts", facet_counts)
    try:
        async with _served() as port, AsyncClient(base_url=f"http://127.0.0.1:{port}") as client:
            await _abandon(port, abandoned, started)
            asked = time.monotonic()
            page_2 = await client.get(next_page, timeout=20)
            assert page_2.status_code == 200
            assert time.monotonic() - asked < PROMPT_SECONDS
            await _until(stopped.is_set)
            # The stopped read's connection is back too, not still busy with a query nobody wants.
            async with asyncio.timeout(PROMPT_SECONDS):
                async with get_db() as db:
                    assert await db.execute_fetchall("SELECT 1") == [(1,)]
    finally:
        invalidate_list_read_caches()
        set_list_read_cache_enabled(False)
