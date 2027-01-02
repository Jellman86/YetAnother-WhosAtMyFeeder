"""Daily upkeep that keeps the database small and quick: old photo choices, then planner statistics."""

import asyncio
from collections.abc import Collection, Mapping
import time
from typing import Any

import structlog

from app.database import get_db, refresh_planner_statistics
from app.repositories.evicted_photo_choice_repository import EvictedPhotoChoiceRepository
from app.services import media_cache as cache_module
from app.services.evicted_photo_choices import unneeded_photo_choices
from app.services.high_quality_snapshot_service import HQ_PROCESSING_PIPELINE
from app.utils.tasks import create_background_task

log = structlog.get_logger()

# Long enough after a start for the first pages and waiting captures to go first.
FIRST_PASS_DELAY_SECONDS = 300.0
PASS_INTERVAL_SECONDS = 86400.0
VISITS_PER_PAGE = 100
# A pause between pages leaves room for other reads during the first pass over years of visits.
PAGE_PAUSE_SECONDS = 0.05


def _any_photo_left(event_id: str, choices: Collection[Mapping[str, Any]]) -> bool:
    """Whether any photograph of the visit is still on disk. A name that cannot be checked counts as one."""
    media = cache_module.media_cache
    try:
        paths = [media._snapshot_path(event_id)]
        for choice in choices:
            if choice["image_ref"]:
                paths.append(media._snapshot_path(choice["image_ref"]))
            if choice["thumbnail_ref"]:
                paths.append(media._thumbnail_path(choice["thumbnail_ref"]))
    except ValueError:
        return True
    return any(path.exists() for path in paths)


class DatabaseUpkeepService:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = create_background_task(self._loop(), name="database_upkeep")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _loop(self) -> None:
        await asyncio.sleep(FIRST_PASS_DELAY_SECONDS)
        while True:
            await self.run_once()
            await asyncio.sleep(PASS_INTERVAL_SECONDS)

    async def run_once(self) -> None:
        """One pass. Statistics come last, so they describe the tables as the first step left them."""
        started = time.monotonic()
        removed = tables = 0
        try:
            removed = await self.remove_evicted_photo_choices()
        except Exception as exc:
            log.warning("Old photo choices could not be removed; will retry tomorrow", error=str(exc))
        try:
            tables = await refresh_planner_statistics()
        except Exception as exc:
            log.warning("Database statistics could not be refreshed; will retry tomorrow", error=str(exc))
        log.info(
            "Database upkeep completed",
            photo_choices_removed=removed,
            tables_measured=tables,
            duration_seconds=round(time.monotonic() - started, 2),
        )

    async def remove_evicted_photo_choices(self) -> int:
        """Delete the saved choices of visits whose photographs were all removed to save space (#1398).

        Only a visit marked as evicted is looked at, and only when none of its files is left. Missing
        files alone prove nothing: a media folder that failed to mount looks the same.
        """
        if not cache_module.media_cache.available:
            return 0
        removed = 0
        last_event_id = ""
        while True:
            async with get_db() as db:
                repository = EvictedPhotoChoiceRepository(db)
                event_ids = await repository.visits_after(HQ_PROCESSING_PIPELINE, last_event_id, limit=VISITS_PER_PAGE)
                if not event_ids:
                    return removed
                choices, birds = await repository.choices_and_birds(event_ids)
            for event_id in event_ids:
                if unneeded_photo_choices(choices[event_id], birds[event_id]):
                    removed += await self._remove(event_id)
            last_event_id = event_ids[-1]
            await asyncio.sleep(PAGE_PAUSE_SECONDS)

    @staticmethod
    async def _remove(event_id: str) -> int:
        # Photos and their choices are written under this lock, so what is read here stays true.
        async with cache_module.media_cache._snapshot_commit_lock(event_id):
            async with get_db() as db:
                choices, birds = await EvictedPhotoChoiceRepository(db).choices_and_birds([event_id])
            # Other cleanups add to the set-aside names on this loop, so they are read here and not in a thread.
            if cache_module.media_cache._visit_has_set_aside({event_id}):
                return 0
            if await asyncio.to_thread(_any_photo_left, event_id, choices[event_id]):
                return 0
            unneeded = unneeded_photo_choices(choices[event_id], birds[event_id])
            async with get_db() as db:
                return await EvictedPhotoChoiceRepository(db).delete(HQ_PROCESSING_PIPELINE, event_id, unneeded)


database_upkeep_service = DatabaseUpkeepService()
