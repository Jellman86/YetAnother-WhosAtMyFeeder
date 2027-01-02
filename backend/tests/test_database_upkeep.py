"""Daily upkeep: choices of visits whose photos are gone (#1398), and planner statistics (#1400)."""

import asyncio
from contextlib import asynccontextmanager, closing
from datetime import datetime, timedelta
from io import BytesIO
import os
import sqlite3
import threading

from PIL import Image
import pytest
import pytest_asyncio

from app import database as database_module
from app.database import DatabasePool
from app.repositories.detection_repository import Detection, DetectionRepository
from app.services import database_upkeep as upkeep_module
from app.services import media_cache as cache_module
from app.services import media_storage_service as storage_module

MODES = ("model_crop", "full_frame", "frigate_hint_crop", "retained_photo")


def _jpeg() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (64, 48), "green").save(buffer, format="JPEG")
    return buffer.getvalue()


def _ref(event_id: str, index: int) -> str:
    return f"{event_id}__model_crop__f{index}__0123456789__image"


class Feeder:
    """A real database and media folder holding visits with saved photo choices."""

    def __init__(self, pool: DatabasePool, media: cache_module.MediaCacheService) -> None:
        self.pool, self.media = pool, media

    @asynccontextmanager
    async def db(self):
        connection = await self.pool.acquire()
        try:
            yield connection
        finally:
            await self.pool.release(connection)

    async def visit(self, event_id: str, *, minutes_ago: int, confirmed: bool = False) -> None:
        photo = _jpeg()
        choices = [
            {
                "candidate_id": f"c{index}",
                "frame_index": index,
                "source_mode": mode,
                "selected": index == 0,
                "image_ref": _ref(event_id, index),
                "content_sha256": f"{index}" * 64,
                "crop_box": [1, 1, 40, 40],
            }
            for index, mode in enumerate(MODES)
        ]
        async with self.db() as db:
            repository = DetectionRepository(db)
            await repository.create(
                Detection(
                    datetime.now() - timedelta(minutes=minutes_ago),
                    1,
                    0.9,
                    "Great Tit",
                    "Parus major",
                    event_id,
                    "feeder",
                    manual_tagged=confirmed,
                    scientific_name="Parus major",
                    common_name="Great Tit",
                )
            )
            await repository.replace_snapshot_candidates(event_id, choices)
        await self.media.cache_snapshot(event_id, photo, source="hq_candidate_model_crop")
        for index in range(len(MODES)):
            await self.media.cache_snapshot(_ref(event_id, index), photo, source="snapshot_candidate")

    async def choices(self, event_id: str) -> set[str]:
        async with self.db() as db:
            return {row["candidate_id"] for row in await DetectionRepository(db).list_snapshot_candidates(event_id)}

    async def apply_limits(self) -> int:
        return (await storage_module.MediaStorageService().enforce_limits())["visits_evicted"]


@pytest_asyncio.fixture
async def feeder(tmp_path, monkeypatch):
    path = tmp_path / "upkeep.db"
    with closing(sqlite3.connect(os.environ["DB_PATH"])) as source, closing(sqlite3.connect(path)) as target:
        source.backup(target)
        target.execute("DELETE FROM detections")
        target.execute("DELETE FROM snapshot_candidates")
        target.commit()
    for name in ("SNAPSHOTS_DIR", "CLIPS_DIR", "PREVIEWS_DIR"):
        (tmp_path / name).mkdir()
        monkeypatch.setattr(cache_module, name, tmp_path / name)
    media = cache_module.MediaCacheService()
    monkeypatch.setattr(cache_module, "media_cache", media)
    monkeypatch.setattr(storage_module.settings.media_cache, "per_species_maximum", 1)
    monkeypatch.setattr(storage_module.settings.media_cache, "max_size_mb", 0)
    pool = DatabasePool(str(path), pool_size=3)
    await pool.initialize()
    monkeypatch.setattr(database_module, "_db_pool", pool)
    monkeypatch.setattr(upkeep_module, "PAGE_PAUSE_SECONDS", 0)
    try:
        yield Feeder(pool, media)
    finally:
        await pool.close_all()


@pytest.mark.asyncio
async def test_choices_of_a_visit_removed_by_the_storage_limit_go_and_the_rest_stay(feeder):
    await feeder.visit("old", minutes_ago=30)
    await feeder.visit("new", minutes_ago=5)
    assert await feeder.apply_limits() == 1
    assert await feeder.choices("old") == {"c0", "c1", "c2", "c3"}

    service = upkeep_module.DatabaseUpkeepService()
    assert await service.remove_evicted_photo_choices() == 3

    assert await feeder.choices("old") == {"c0"}  # the photo that was in use
    assert await feeder.choices("new") == {"c0", "c1", "c2", "c3"}
    async with feeder.db() as db:
        assert await DetectionRepository(db).get_by_frigate_event("old") is not None
    assert await service.remove_evicted_photo_choices() == 0


@pytest.mark.asyncio
async def test_missing_files_alone_never_remove_a_choice(feeder):
    # What an unmounted media folder looks like: nothing on disk, and no visit marked as evicted.
    await feeder.visit("visit", minutes_ago=5)
    for path in cache_module.SNAPSHOTS_DIR.iterdir():
        path.unlink()

    assert await upkeep_module.DatabaseUpkeepService().remove_evicted_photo_choices() == 0
    assert await feeder.choices("visit") == {"c0", "c1", "c2", "c3"}


@pytest.mark.asyncio
@pytest.mark.parametrize("left", ["old", _ref("old", 2)])
async def test_an_evicted_visit_with_a_photo_on_disk_keeps_its_choices(feeder, left):
    await feeder.visit("old", minutes_ago=30)
    await feeder.visit("new", minutes_ago=5)
    await feeder.apply_limits()
    await feeder.media.cache_snapshot(left, _jpeg(), source="snapshot_candidate")

    assert await upkeep_module.DatabaseUpkeepService().remove_evicted_photo_choices() == 0
    assert await feeder.choices("old") == {"c0", "c1", "c2", "c3"}


@pytest.mark.asyncio
async def test_a_confirmed_visit_that_kept_its_photo_keeps_its_choices(feeder):
    await feeder.visit("old", minutes_ago=30, confirmed=True)
    await feeder.visit("new", minutes_ago=5)
    await feeder.apply_limits()

    assert await upkeep_module.DatabaseUpkeepService().remove_evicted_photo_choices() == 0
    assert await feeder.choices("old") == {"c0", "c1", "c2", "c3"}


@pytest.mark.asyncio
async def test_a_photo_the_owner_removed_stays_removed_after_its_file_is_gone(feeder):
    await feeder.visit("old", minutes_ago=30)
    await feeder.visit("new", minutes_ago=5)
    async with feeder.db() as db:
        await DetectionRepository(db).set_snapshot_candidate_dismissals("old", ["c1"], True)
    await feeder.apply_limits()

    assert await upkeep_module.DatabaseUpkeepService().remove_evicted_photo_choices() == 2
    async with feeder.db() as db:
        rows = await DetectionRepository(db).list_snapshot_candidates("old")
    assert {row["candidate_id"]: row["photo_hidden"] for row in rows} == {"c0": False, "c1": True}


@pytest.mark.asyncio
async def test_a_counted_bird_keeps_the_choices_that_name_it(feeder):
    await feeder.visit("old", minutes_ago=30)
    await feeder.visit("new", minutes_ago=5)
    async with feeder.db() as db:
        await db.execute(
            """INSERT INTO bird_observations
               (frigate_event, bird_index, candidate_id, clip_variant, frame_index, crop_box_json, species, classifier_label,
                classifier_score) VALUES ('old', 0, 'c3', 'event', 1, '[1, 1, 40, 40]', 'Parus major', 'Parus major', 0.9)"""
        )
        await db.commit()
    await feeder.apply_limits()

    assert await upkeep_module.DatabaseUpkeepService().remove_evicted_photo_choices() == 1
    assert await feeder.choices("old") == {"c0", "c1", "c3"}


@pytest.mark.asyncio
async def test_a_visit_whose_photos_are_being_made_again_is_left_alone(feeder, monkeypatch):
    await feeder.visit("old", minutes_ago=30)
    await feeder.visit("new", minutes_ago=5)
    await feeder.apply_limits()
    any_photo_left = upkeep_module._any_photo_left

    def requested_meanwhile(event_id, choices):
        with closing(sqlite3.connect(feeder.pool.database_path)) as db:
            db.execute("UPDATE processing_job_state SET status = 'queued', last_error = NULL WHERE event_id = 'old'")
            db.commit()
        return any_photo_left(event_id, choices)

    monkeypatch.setattr(upkeep_module, "_any_photo_left", requested_meanwhile)
    assert await upkeep_module.DatabaseUpkeepService().remove_evicted_photo_choices() == 0
    assert await feeder.choices("old") == {"c0", "c1", "c2", "c3"}


@pytest.mark.asyncio
async def test_every_evicted_visit_is_reached_however_many_there_are(feeder, monkeypatch):
    monkeypatch.setattr(upkeep_module, "VISITS_PER_PAGE", 3)
    for index in range(8):
        await feeder.visit(f"visit-{index}", minutes_ago=60 - index)
    assert await feeder.apply_limits() == 7

    assert await upkeep_module.DatabaseUpkeepService().remove_evicted_photo_choices() == 7 * 3
    assert [len(await feeder.choices(f"visit-{index}")) for index in range(8)] == [1] * 7 + [4]


async def _plans(feeder: Feeder, count: int) -> list[str]:
    connections = [await feeder.pool.acquire() for _ in range(count)]
    try:
        plans = []
        for connection in connections:
            rows = await connection.execute_fetchall(
                "EXPLAIN QUERY PLAN SELECT note FROM upkeep_probe WHERE many = 5 AND few = 1"
            )
            plans.append(rows[0][3])
        return plans
    finally:
        for connection in connections:
            await feeder.pool.release(connection)


async def _skewed_table(feeder: Feeder) -> None:
    async with feeder.db() as db:
        await db.executescript(
            """CREATE TABLE upkeep_probe (many INTEGER, few INTEGER, note TEXT);
               CREATE INDEX probe_many ON upkeep_probe (many);
               CREATE INDEX probe_few ON upkeep_probe (few);"""
        )
        await db.executemany("INSERT INTO upkeep_probe VALUES (?, 1, 'x')", [(index,) for index in range(5000)])
        await db.commit()


@pytest.mark.asyncio
async def test_every_open_connection_plans_with_the_new_statistics(feeder):
    await _skewed_table(feeder)
    assert all("probe_few" in plan for plan in await _plans(feeder, 3))

    assert await database_module.refresh_planner_statistics() > 0

    await _plans(feeder, 3)  # a connection rereads them when it is next returned
    assert all("probe_many" in plan for plan in await _plans(feeder, 3))


@pytest.mark.asyncio
async def test_connections_take_the_new_statistics_while_another_program_is_writing(feeder):
    await _skewed_table(feeder)
    await database_module.refresh_planner_statistics()
    with closing(sqlite3.connect(feeder.pool.database_path)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        async with asyncio.timeout(2):
            await _plans(feeder, 3)
            assert all("probe_many" in plan for plan in await _plans(feeder, 3))
        writer.rollback()


@pytest.mark.asyncio
async def test_a_second_refresh_measures_no_table_that_has_rows_again(feeder):
    await _skewed_table(feeder)
    await database_module.refresh_planner_statistics()
    async with feeder.db() as db:
        pending = [row[0] for row in await db.execute_fetchall(database_module.LIST_OUTDATED_STATISTICS)]
        for statement in pending:
            table = statement.rsplit(".", 1)[1]
            assert (await db.execute_fetchall(f"SELECT COUNT(*) FROM {table}"))[0][0] == 0


@pytest.mark.asyncio
async def test_statistics_are_still_refreshed_when_old_choices_cannot_be_removed(feeder, monkeypatch):
    await _skewed_table(feeder)
    service = upkeep_module.DatabaseUpkeepService()

    async def fails():
        raise OSError("disk")

    monkeypatch.setattr(service, "remove_evicted_photo_choices", fails)
    await service.run_once()
    await _plans(feeder, 3)
    assert all("probe_many" in plan for plan in await _plans(feeder, 3))


@pytest.mark.asyncio
async def test_tables_measured_before_a_failure_reach_every_open_connection(feeder, monkeypatch):
    await _skewed_table(feeder)
    # The probe table first, then a statement that fails as a locked database would.
    monkeypatch.setattr(
        database_module,
        "LIST_OUTDATED_STATISTICS",
        "SELECT 'ANALYZE main.upkeep_probe' UNION ALL SELECT 'ANALYZE main.no_such_table'",
    )
    with pytest.raises(sqlite3.OperationalError):
        await database_module.refresh_planner_statistics()

    await _plans(feeder, 3)
    assert all("probe_many" in plan for plan in await _plans(feeder, 3))


@pytest.mark.asyncio
async def test_files_set_aside_by_another_cleanup_meanwhile_do_not_end_the_pass(feeder):
    # The other cleanup adds names on the event loop, so they may not be read from a worker thread.
    await feeder.visit("old", minutes_ago=30)
    await feeder.visit("new", minutes_ago=5)
    await feeder.apply_limits()
    loop_thread = threading.get_ident()
    readers: list[int] = []

    class Names(set):
        def __iter__(self):
            readers.append(threading.get_ident())
            return super().__iter__()

    feeder.media._set_aside_pending = Names({cache_module.SNAPSHOTS_DIR / "other.jpg"})
    assert await upkeep_module.DatabaseUpkeepService().remove_evicted_photo_choices() == 3
    assert readers and set(readers) == {loop_thread}


@pytest.mark.asyncio
async def test_a_visit_whose_photo_is_set_aside_keeps_its_choices(feeder):
    await feeder.visit("old", minutes_ago=30)
    await feeder.visit("new", minutes_ago=5)
    await feeder.apply_limits()
    feeder.media._set_aside_pending = {cache_module.SNAPSHOTS_DIR / "old.jpg"}

    assert await upkeep_module.DatabaseUpkeepService().remove_evicted_photo_choices() == 0
    assert await feeder.choices("old") == {"c0", "c1", "c2", "c3"}


@pytest.mark.asyncio
async def test_upkeep_runs_after_the_start_and_then_every_day(monkeypatch):
    service = upkeep_module.DatabaseUpkeepService()
    waits: list[float] = []
    passes: list[int] = []

    async def sleep(seconds):
        waits.append(seconds)
        if len(waits) == 3:
            raise asyncio.CancelledError

    async def run_once():
        passes.append(len(waits))

    monkeypatch.setattr(upkeep_module.asyncio, "sleep", sleep)
    monkeypatch.setattr(service, "run_once", run_once)
    with pytest.raises(asyncio.CancelledError):
        await service._loop()
    assert waits == [300.0, 86400.0, 86400.0]
    assert passes == [1, 2]
