"""The durable video backlog drains newest-first, obeys the off switch and is counted honestly (#1213).

Each case runs the real queue, restore, cleanup and dispatch code of
`AutoVideoClassifierService` against the real repository SQL on a database built by the
production migrations. Only the analysis itself (`_process_event`) is replaced.
"""

import asyncio
from contextlib import asynccontextmanager
from datetime import timedelta

import aiosqlite
import pytest
import pytest_asyncio

from app.config import settings
from app.services import auto_video_classifier_service as module
from app.services.error_diagnostics import error_diagnostics_history
from app.utils.api_datetime import utc_naive_now

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def feeder(monkeypatch, migrated_history_db):
    path = migrated_history_db

    @asynccontextmanager
    async def database():
        async with aiosqlite.connect(path) as connection:
            await connection.execute("PRAGMA foreign_keys=ON")
            yield connection

    monkeypatch.setattr(module, "get_db", database)
    monkeypatch.setattr(module.broadcaster, "broadcast", _ignore)
    monkeypatch.setattr(settings.classification, "auto_video_classification", True)
    monkeypatch.setattr(settings.classification, "video_classification_stale_minutes", 15)
    monkeypatch.setattr(module, "MAX_PENDING_QUEUE", 6)
    monkeypatch.setattr(module, "DURABLE_RESTORE_PAGE_SIZE", 4)
    service = module.AutoVideoClassifierService()
    feeder = _Feeder(service, database)
    try:
        yield feeder
    finally:
        await service.stop()


async def _ignore(*_args, **_kwargs):
    return None


class _Feeder:
    def __init__(self, service, database):
        self.service = service
        self.database = database
        self._index = 0

    async def capture(
        self,
        event_id: str,
        *,
        age: timedelta,
        status: str | None = "pending",
        origin: str | None = None,
        hidden: bool = False,
        camera: str = "cam1",
        status_age: timedelta | None = None,
    ) -> None:
        self._index += 1
        now = utc_naive_now()
        async with self.database() as db:
            await db.execute(
                """
                INSERT INTO detections (
                    detection_time, detection_index, score, display_name, category_name,
                    frigate_event, camera_name, is_hidden, video_classification_status,
                    video_classification_timestamp, video_classification_origin
                ) VALUES (?, 1, 0.9, 'Robin', 'Robin', ?, ?, ?, ?, ?, ?)
                """,
                (
                    (now - age).isoformat(sep=" "),
                    event_id,
                    camera,
                    1 if hidden else 0,
                    status,
                    (now - (status_age if status_age is not None else age)).isoformat(sep=" "),
                    origin,
                ),
            )
            await db.commit()

    async def row(self, event_id: str) -> dict[str, object]:
        async with self.database() as db:
            async with db.execute(
                "SELECT video_classification_status, video_classification_error, video_classification_origin "
                "FROM detections WHERE frigate_event = ?",
                (event_id,),
            ) as cursor:
                status, error, origin = await cursor.fetchone()
        return {"status": status, "error": error, "origin": origin}

    def queued(self) -> list[tuple[str, str]]:
        """The memory queue in dispatch order, drained."""
        order = []
        while not self.service._pending_queue.empty():
            event_id, _camera, _skip, _fallback, source = self.service._pending_queue.get_nowait()
            self.service._pending_queue.task_done()
            order.append((event_id, source))
        return order


async def test_a_capture_deferred_by_a_full_queue_runs_before_the_older_automatic_backlog(feeder):
    for hour in range(10, 20):
        await feeder.capture(f"old-{hour}", age=timedelta(hours=hour))
    await feeder.capture("deferred-new", age=timedelta(minutes=2))

    assert await feeder.service._restore_unfinished_jobs() == 4

    order = feeder.queued()
    assert order[0] == ("deferred-new", "live")
    assert [source for _event, source in order] == ["live"] * 4
    # Newest first through the rest of the page as well.
    assert [event for event, _source in order[1:]] == ["old-10", "old-11", "old-12"]


async def test_a_new_capture_enters_a_full_memory_queue_ahead_of_older_automatic_work(feeder):
    for minute in range(6):
        await feeder.capture(f"queued-{minute}", age=timedelta(minutes=30 - minute), status=None)
        assert await feeder.service.trigger_classification(f"queued-{minute}", "cam1") is None
    await feeder.capture("brand-new", age=timedelta(seconds=5), status=None)

    await feeder.service.trigger_classification("brand-new", "cam1")

    assert feeder.service._pending_queue.qsize() == 6
    assert "brand-new" in feeder.service._pending_ids
    # The oldest automatic job left memory, not the database: it is still waiting there.
    assert "queued-0" not in feeder.service._pending_ids
    assert (await feeder.row("queued-0"))["status"] == "pending"
    assert feeder.queued()[0] == ("brand-new", "live")


async def test_owner_work_is_restored_before_automatic_work_and_keeps_its_lane(feeder):
    await feeder.capture("auto-recent", age=timedelta(minutes=1))
    await feeder.capture("batch-old", age=timedelta(days=3), origin="batch")
    await feeder.capture("manual-old", age=timedelta(days=5), origin="manual")

    assert await feeder.service._restore_unfinished_jobs() == 3

    assert sorted(feeder.queued()) == [("auto-recent", "live"), ("batch-old", "maintenance"), ("manual-old", "manual")]


async def test_restore_takes_one_bounded_page_and_tops_up_only_what_has_drained(feeder):
    for minute in range(10):
        await feeder.capture(f"waiting-{minute}", age=timedelta(minutes=minute + 1))

    assert await feeder.service._restore_unfinished_jobs() == 4
    assert await feeder.service._restore_unfinished_jobs() == 0
    assert feeder.service._pending_queue.qsize() == 4

    feeder.service._pending_queue.get_nowait()
    feeder.service._pending_queue.task_done()
    assert await feeder.service._restore_unfinished_jobs() == 1
    assert feeder.service._pending_queue.qsize() == 4


async def test_with_automatic_analysis_off_the_watchdog_settles_automatic_backlog_and_restores_owner_work(
    feeder, monkeypatch
):
    monkeypatch.setattr(settings.classification, "auto_video_classification", False)
    await feeder.capture("auto-legacy", age=timedelta(minutes=5))
    await feeder.capture("auto-marked", age=timedelta(minutes=6), origin="auto")
    await feeder.capture("manual-request", age=timedelta(minutes=7), origin="manual")
    await feeder.capture("batch-run", age=timedelta(minutes=8), origin="batch")

    await feeder.service._maintain_durable_backlog()

    assert sorted(feeder.queued()) == [("batch-run", "maintenance"), ("manual-request", "manual")]
    for event_id in ("auto-legacy", "auto-marked"):
        assert await feeder.row(event_id) == {
            "status": None,
            "error": "auto_video_off",
            "origin": "auto" if event_id == "auto-marked" else None,
        }
    assert (await feeder.row("manual-request"))["status"] == "pending"
    assert feeder.service.get_status()["settled_jobs_by_reason"]["auto_video_off"] == 2


async def test_turning_automatic_analysis_off_stops_queued_automatic_jobs_but_not_an_owner_request(feeder, monkeypatch):
    started: list[str] = []

    async def analyse(event_id, *_args, **_kwargs):
        started.append(event_id)

    monkeypatch.setattr(feeder.service, "_process_event", analyse)
    for event_id in ("live-1", "live-2", "asked-for"):
        await feeder.capture(event_id, age=timedelta(minutes=1), status=None)
    await feeder.service.trigger_classification("live-1", "cam1")
    await feeder.service.trigger_classification("live-2", "cam1")
    assert await feeder.service.queue_classification("asked-for", "cam1", source="manual") == "queued"
    monkeypatch.setattr(settings.classification, "auto_video_classification", False)

    feeder.service._running = True
    loop = asyncio.create_task(feeder.service._process_queue_loop())
    try:
        for _ in range(200):
            if feeder.service._pending_queue.empty() and not feeder.service._active_tasks:
                break
            await asyncio.sleep(0.01)
    finally:
        feeder.service._running = False
        await asyncio.wait_for(loop, 3)

    assert started == ["asked-for"]
    assert await feeder.row("live-1") == {"status": None, "error": "auto_video_off", "origin": "auto"}
    assert (await feeder.row("live-2"))["error"] == "auto_video_off"


async def test_automatic_backlog_older_than_the_limit_settles_with_its_reason(feeder):
    limit = module.AUTOMATIC_BACKLOG_MAX_AGE
    await feeder.capture("too-old", age=limit + timedelta(hours=1))
    await feeder.capture("recent", age=limit - timedelta(hours=1))
    await feeder.capture("old-batch", age=limit * 3, origin="batch")
    await feeder.capture("old-manual", age=limit * 3, origin="manual")
    before = len(error_diagnostics_history.snapshot(limit=500)["events"])

    await feeder.service._maintain_durable_backlog()

    assert await feeder.row("too-old") == {"status": None, "error": "auto_video_backlog_expired", "origin": None}
    assert sorted(event for event, _source in feeder.queued()) == ["old-batch", "old-manual", "recent"]
    events = error_diagnostics_history.snapshot(limit=500)["events"]
    assert len(events) > before
    assert any(
        event["reason_code"] == "video_backlog_settled"
        and (event.get("context") or {}).get("auto_video_backlog_expired") == 1
        for event in events
    )


async def test_an_expired_automatic_job_already_in_memory_is_settled_instead_of_run(feeder, monkeypatch):
    started: list[str] = []

    async def analyse(event_id, *_args, **_kwargs):
        started.append(event_id)

    monkeypatch.setattr(feeder.service, "_process_event", analyse)
    await feeder.capture("aged-in-memory", age=timedelta(hours=1))
    assert await feeder.service._restore_unfinished_jobs() == 1
    monkeypatch.setattr(module, "AUTOMATIC_BACKLOG_MAX_AGE", timedelta(minutes=30))

    await feeder.service._maintain_durable_backlog()

    assert feeder.service._pending_queue.empty()
    assert "aged-in-memory" not in feeder.service._pending_ids
    assert (await feeder.row("aged-in-memory"))["error"] == "auto_video_backlog_expired"
    assert started == []


async def test_cleanup_settles_orphaned_rows_while_the_queue_is_busy_and_leaves_owned_rows_alone(feeder):
    stale = timedelta(minutes=30)
    await feeder.capture("busy-1", age=timedelta(minutes=1), status=None)
    await feeder.service.trigger_classification("busy-1", "cam1")
    await feeder.capture("hidden-orphan", age=stale, hidden=True)
    await feeder.capture("hidden-processing", age=stale, status="processing", hidden=True)
    await feeder.capture("hidden-fresh", age=timedelta(minutes=1), hidden=True)
    await feeder.capture("hidden-owned", age=stale, hidden=True)
    await feeder.capture("hidden-retrying", age=stale, hidden=True)
    feeder.service._pending_ids.add("hidden-owned")
    sleeping = asyncio.create_task(asyncio.Event().wait())
    feeder.service._precheck_retry_tasks["hidden-retrying"] = sleeping
    try:
        await feeder.service._maintain_durable_backlog()
    finally:
        sleeping.cancel()
        await asyncio.gather(sleeping, return_exceptions=True)

    for event_id in ("hidden-orphan", "hidden-processing"):
        row = await feeder.row(event_id)
        assert (row["status"], row["error"]) == ("failed", "stale_timeout")
    for event_id in ("hidden-fresh", "hidden-owned", "hidden-retrying", "busy-1"):
        assert (await feeder.row(event_id))["status"] == "pending"
    assert feeder.service.get_status()["settled_jobs_by_reason"]["stale_timeout"] == 2


async def test_status_reports_the_database_backlog_apart_from_the_memory_queue(feeder):
    for minute in range(7):
        await feeder.capture(f"auto-{minute}", age=timedelta(minutes=minute + 1))
    await feeder.capture("batch-1", age=timedelta(hours=2), origin="batch")
    await feeder.capture("manual-1", age=timedelta(hours=3), origin="manual")

    await feeder.service._maintain_durable_backlog()
    status = feeder.service.get_status()

    assert status["pending"] == 4
    # The page took the owner's request and the three newest automatic jobs.
    assert status["durable_backlog"] == 5
    assert status["durable_backlog_by_origin"] == {"auto": 4, "manual": 0, "batch": 1}
    assert isinstance(status["durable_backlog_counted_at"], str)
    assert status["restore_page_size"] == 4
    assert status["automatic_backlog_max_age_hours"] == module.AUTOMATIC_BACKLOG_MAX_AGE.total_seconds() / 3600


async def test_the_jobs_lanes_report_the_database_backlog_by_lane(feeder, monkeypatch):
    from app.services import jobs_snapshot

    monkeypatch.setattr(jobs_snapshot, "auto_video_classifier", feeder.service)
    for minute in range(6):
        await feeder.capture(f"auto-{minute}", age=timedelta(minutes=minute + 1))
    await feeder.capture("batch-1", age=timedelta(hours=2), origin="batch")
    await feeder.service._maintain_durable_backlog()

    snapshot = await jobs_snapshot.build_jobs_snapshot(saved_high_quality_jobs=[])
    lanes = {lane.kind: lane for lane in snapshot.lanes}

    assert (lanes["auto_video"].queued, lanes["auto_video"].durable_backlog) == (4, 2)
    # A lane with nothing in memory still shows the work waiting in the database.
    assert (lanes["video_analysis"].queued, lanes["video_analysis"].durable_backlog) == (0, 1)
    assert lanes["video_analysis"].state == "queued"
    assert "reclassify" not in lanes


async def test_each_queue_path_records_who_started_the_job(feeder):
    for event_id in ("from-capture", "from-owner", "from-batch", "joined-by-owner"):
        await feeder.capture(event_id, age=timedelta(minutes=1), status=None)

    await feeder.service.trigger_classification("from-capture", "cam1")
    await feeder.service.queue_classification("from-owner", "cam1", source="manual")
    await feeder.service.queue_classification("from-batch", "cam1", source="maintenance", origin="batch")
    await feeder.service.trigger_classification("joined-by-owner", "cam1")
    assert await feeder.service.queue_classification("joined-by-owner", "cam1", source="manual") == "duplicate"

    assert (await feeder.row("from-capture"))["origin"] == "auto"
    assert (await feeder.row("from-owner"))["origin"] == "manual"
    assert (await feeder.row("from-batch"))["origin"] == "batch"
    assert (await feeder.row("joined-by-owner"))["origin"] == "manual"


async def test_a_job_an_owner_joined_still_runs_after_automatic_analysis_is_turned_off(feeder, monkeypatch):
    await feeder.capture("joined", age=timedelta(minutes=1), status=None)
    await feeder.service.trigger_classification("joined", "cam1")
    await feeder.service.queue_classification("joined", "cam1", source="manual")
    monkeypatch.setattr(settings.classification, "auto_video_classification", False)

    await feeder.service._maintain_durable_backlog()

    assert "joined" in feeder.service._pending_ids
    assert (await feeder.row("joined"))["status"] == "pending"


async def test_settling_never_rewrites_a_row_that_finished_meanwhile(feeder, monkeypatch):
    monkeypatch.setattr(settings.classification, "auto_video_classification", False)
    await feeder.capture("finished", age=timedelta(minutes=1), status="completed")
    await feeder.capture("failed", age=timedelta(minutes=1), status="failed")

    await feeder.service._maintain_durable_backlog()

    assert (await feeder.row("finished"))["status"] == "completed"
    assert (await feeder.row("failed"))["status"] == "failed"
