"""Record each Needs your call decision so the owner can undo the last one (#1179).

Each decision reads the capture inside its own write transaction, before writing and again before
committing, and keeps both readings under an opaque token. Undo writes back only what the decision
changed, and only while the capture still reads as the decision left it.
"""

from dataclasses import dataclass
from typing import Literal

import aiosqlite
import structlog

from app.config import settings
from app.config_models import BlockedSpeciesEntry
from app.database import get_db
from app.repositories.bird_observation_repository import BirdObservationRepository
from app.repositories.detection_repository import Detection, DetectionRepository
from app.services.settings_update import persist_alongside, run_settings_writer
from app.utils.decision_undo import (
    CountedBirdChange,
    DecisionKind,
    DecisionState,
    DecisionUndo,
    DecisionUndoLedger,
    added_ids,
    entry_relied_on,
    restored_columns,
    still_as_decided,
)

log = structlog.get_logger()

decision_undo_ledger = DecisionUndoLedger()


class UndoRefused(Exception):
    """Nothing was written: the token is gone, or the capture changed after the decision."""

    def __init__(self, code: Literal["undo_unavailable", "decision_changed"]) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class UndoResult:
    capture: Detection
    kind: DecisionKind
    blocked_list_changed: bool


async def read_before_decision(
    db: aiosqlite.Connection, repo: DetectionRepository, event_id: str
) -> DecisionState | None:
    """Take the write lock, then read the capture as it stands before the decision writes."""
    if not db.in_transaction:
        await db.execute("BEGIN IMMEDIATE")
    return await repo.read_decision_state(event_id)


def record_decision(
    *,
    event_id: str,
    kind: DecisionKind,
    before: DecisionState | None,
    after: DecisionState | None,
    added_blocked_entry: BlockedSpeciesEntry | None = None,
) -> str | None:
    """Keep a committed decision for undo and return its token."""
    if before is None or after is None:
        return None
    return decision_undo_ledger.issue(
        event_id=event_id, kind=kind, before=before, after=after, added_blocked_entry=added_blocked_entry
    )


async def record_counted_bird_sync(
    db: aiosqlite.Connection, *, token: str, event_id: str, bird_id: int, species: str
) -> bool:
    """Rename the counted bird the pick named, keeping its prior name with the pick's undo.

    The prior name is read under the same write lock as the rename, so nothing can come between.
    Returns whether the bird was renamed.
    """
    repo = BirdObservationRepository(db)
    if not db.in_transaction:
        await db.execute("BEGIN IMMEDIATE")
    prior = await repo.species_state(event_id, bird_id)
    renamed = await repo.set_species(event_id, bird_id, species)
    if renamed and prior is not None:
        decision_undo_ledger.attach_counted_bird(
            token,
            event_id=event_id,
            change=CountedBirdChange(
                bird_id=bird_id, prior_species=prior[0], prior_manual=prior[1], synced_species=species
            ),
        )
    return renamed


def _without_entry(entries: list[BlockedSpeciesEntry], entry: BlockedSpeciesEntry) -> list[BlockedSpeciesEntry]:
    remaining = list(entries)
    remaining.remove(entry)
    return remaining


async def _entry_to_take_off(repo: DetectionRepository, undo: DecisionUndo) -> BlockedSpeciesEntry | None:
    """The blocked-list entry undoing this block takes off, if any.

    Only an entry this block added and the list still holds, and only while no block of another
    capture made since relies on it; otherwise the species stays blocked.
    """
    entry = undo.added_blocked_entry
    if entry is None or entry not in settings.classification.blocked_species:
        return None
    added = added_ids(undo.before.rejection_ids, undo.after.rejection_ids)
    since = await repo.rejected_species_since(max(added, default=0), other_than=undo.before.detection_id)
    return None if entry_relied_on(entry, since) else entry


async def _restore(undo: DecisionUndo) -> UndoResult:
    async with get_db() as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            repo = DetectionRepository(db)
            birds = BirdObservationRepository(db)
            now = await repo.read_decision_state(undo.event_id)
            bird_now = (
                await birds.species_state(undo.event_id, undo.counted_bird.bird_id) if undo.counted_bird else None
            )
            if not still_as_decided(undo, now, counted_bird_now=bird_now):
                raise UndoRefused("decision_changed")

            feedback_changed = (
                undo.before.feedback_rows != undo.after.feedback_rows
                or undo.before.feedback_ids != undo.after.feedback_ids
            )
            await repo.restore_decision_state(
                detection_id=undo.before.detection_id,
                frigate_event=undo.event_id,
                columns=restored_columns(undo),
                species_choice=undo.before.species_choice,
                remove_feedback_ids=(),
                restore_feedback_rows=undo.before.feedback_rows if feedback_changed else None,
                remove_rejection_ids=added_ids(undo.before.rejection_ids, undo.after.rejection_ids),
            )
            if undo.counted_bird:
                change = undo.counted_bird
                await birds.restore_species(undo.event_id, change.bird_id, change.prior_species, change.prior_manual)

            entry = await _entry_to_take_off(repo, undo)
            blocked_list_changed = entry is not None
            if entry is not None:
                candidate = settings.model_copy(deep=True)
                candidate.classification.blocked_species = _without_entry(
                    candidate.classification.blocked_species, entry
                )
                await persist_alongside(settings, candidate, db.commit)
            else:
                await db.commit()
            capture = await repo.get_by_frigate_event(undo.event_id)
        finally:
            if db.in_transaction:
                await db.rollback()
    log.info("Decision undone", event_id=undo.event_id, kind=undo.kind, blocked_list_changed=blocked_list_changed)
    return UndoResult(capture=capture, kind=undo.kind, blocked_list_changed=blocked_list_changed)


async def undo_decision(event_id: str, token: str) -> UndoResult:
    """Put the capture back as it was before the decision, or refuse without writing."""
    undo = decision_undo_ledger.take(token, event_id=event_id)
    if undo is None:
        raise UndoRefused("undo_unavailable")
    try:
        if undo.added_blocked_entry is not None:
            # The blocked list lives in the settings file: change it and the database together.
            return await run_settings_writer(lambda: _restore(undo))
        return await _restore(undo)
    except UndoRefused:
        raise
    except BaseException:
        decision_undo_ledger.put_back(undo)
        raise
