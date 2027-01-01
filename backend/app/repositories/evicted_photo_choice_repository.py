"""Saved photo choices of visits whose photographs were removed to save space."""

from typing import Any

import aiosqlite

_CHOICE_FIELDS = (
    "frigate_event",
    "candidate_id",
    "clip_variant",
    "frame_index",
    "source_mode",
    "content_sha256",
    "image_ref",
    "thumbnail_ref",
    "selected",
    "dismissed",
)


class EvictedPhotoChoiceRepository:
    def __init__(self, db: aiosqlite.Connection) -> None:
        self.db = db

    async def visits_after(self, pipeline: str, event_id: str, *, limit: int) -> list[str]:
        """The next evicted visits, by event id, that still have choices not in use."""
        async with self.db.execute(
            """SELECT event_id FROM processing_job_state
               WHERE pipeline = ? AND event_id > ? AND last_error = 'storage_evicted'
                 AND EXISTS (SELECT 1 FROM snapshot_candidates
                             WHERE frigate_event = processing_job_state.event_id AND selected = 0)
               ORDER BY event_id LIMIT ?""",
            (pipeline, event_id, limit),
        ) as cursor:
            return [str(row[0]) for row in await cursor.fetchall()]

    async def choices_and_birds(
        self, event_ids: list[str]
    ) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
        """The saved choices and counted birds of each visit."""
        marks = ",".join("?" * len(event_ids))
        choices: dict[str, list[dict[str, Any]]] = {event_id: [] for event_id in event_ids}
        birds: dict[str, list[dict[str, Any]]] = {event_id: [] for event_id in event_ids}
        async with self.db.execute(
            f"""SELECT frigate_event, candidate_id, clip_variant, frame_index, source_mode, content_sha256,
                       image_ref, thumbnail_ref, selected,
                       EXISTS (SELECT 1 FROM snapshot_candidate_dismissals removed
                               WHERE removed.frigate_event = snapshot_candidates.frigate_event
                                 AND removed.candidate_id = snapshot_candidates.candidate_id)
                FROM snapshot_candidates WHERE frigate_event IN ({marks})""",
            event_ids,
        ) as cursor:
            async for row in cursor:
                choices[row[0]].append(dict(zip(_CHOICE_FIELDS, row)))
        async with self.db.execute(
            f"""SELECT frigate_event, candidate_id, clip_variant, frame_index
                FROM bird_observations WHERE frigate_event IN ({marks})""",
            event_ids,
        ) as cursor:
            async for event_id, candidate_id, clip_variant, frame_index in cursor:
                birds[event_id].append(
                    {"candidate_id": candidate_id, "clip_variant": clip_variant, "frame_index": frame_index}
                )
        return choices, birds

    async def delete(self, pipeline: str, event_id: str, candidate_ids: set[str]) -> int:
        """Delete these choices, unless the visit is no longer evicted or one has come into use."""
        ids = sorted(candidate_ids)
        cursor = await self.db.execute(
            f"""DELETE FROM snapshot_candidates
                WHERE frigate_event = ? AND candidate_id IN ({",".join("?" * len(ids))}) AND selected = 0
                  AND NOT EXISTS (SELECT 1 FROM snapshot_candidate_dismissals removed
                                  WHERE removed.frigate_event = snapshot_candidates.frigate_event
                                    AND removed.candidate_id = snapshot_candidates.candidate_id)
                  AND EXISTS (SELECT 1 FROM processing_job_state state
                              WHERE state.pipeline = ? AND state.event_id = snapshot_candidates.frigate_event
                                AND state.last_error = 'storage_evicted')""",
            [event_id, *ids, pipeline],
        )
        deleted = cursor.rowcount
        await cursor.close()
        await self.db.commit()
        return deleted
