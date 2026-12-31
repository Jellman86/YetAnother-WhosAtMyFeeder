"""Reject one reviewed identification and block that species for future classification."""

from dataclasses import dataclass

from app.config import settings
from app.config_models import BlockedSpeciesEntry
from app.database import get_db
from app.repositories.detection_repository import OWNER_SPECIES_REJECTION, Detection, DetectionRepository
from app.services.review_decision_undo import decision_undo_ledger, record_decision
from app.services.settings_update import persist_alongside, run_settings_writer
from app.utils.blocked_species import is_blocked_species
from app.utils.canonical_species import should_hide_species_label, unknown_species_labels


def _matches(entry: BlockedSpeciesEntry, *, label: str, extra_labels: tuple[str | None, ...] = ()) -> bool:
    return is_blocked_species(
        blocked_labels=settings.classification.blocked_labels,
        blocked_species=settings.classification.blocked_species,
        label=label,
        scientific_name=entry.scientific_name,
        common_name=entry.common_name,
        taxa_id=entry.taxa_id,
        extra_labels=extra_labels,
    )


async def _already_rejected(
    repo: DetectionRepository, detection: Detection, detection_id: int, expected_category: str
) -> bool:
    if not detection.classification_input or detection.classification_input.source != OWNER_SPECIES_REJECTION:
        return False
    rejected = await repo.latest_rejected_species(detection_id)
    if rejected is None:
        return False
    category, entry = rejected
    return category.casefold() == expected_category.casefold() and _matches(entry, label=category)


@dataclass(frozen=True)
class SpeciesBlockResult:
    capture: Detection
    blocked_list_changed: bool
    was_held: bool = False
    undo_token: str | None = None


async def block_suggested_species(event_id: str, expected_category: str) -> SpeciesBlockResult | None:
    """Return the updated capture, or None when the identification shown is no longer actionable."""
    expected_category = expected_category.strip()

    async def write() -> SpeciesBlockResult | None:
        async with get_db() as db:
            await db.execute("BEGIN IMMEDIATE")
            repo = DetectionRepository(db)
            blocked_list_changed = False
            try:
                detection = await repo.get_by_frigate_event(event_id)
                if not detection or detection.id is None or detection.is_hidden or detection.manual_tagged:
                    return None
                category = detection.category_name.strip()
                if category.casefold() != expected_category.casefold() or should_hide_species_label(
                    category, extra_unknown_labels=unknown_species_labels()
                ):
                    if await _already_rejected(repo, detection, detection.id, expected_category):
                        # A retry after a lost answer gets the first block's undo, while it still stands.
                        standing = decision_undo_ledger.standing_token(
                            event_id=event_id, kind="block", now=await repo.read_decision_state(event_id)
                        )
                        return SpeciesBlockResult(detection, blocked_list_changed=False, undo_token=standing)
                    return None

                cached = await repo.get_taxonomy_names(detection.scientific_name or category)
                entry = BlockedSpeciesEntry(
                    scientific_name=detection.scientific_name or cached["scientific_name"] or category,
                    common_name=detection.common_name or cached["common_name"] or detection.display_name,
                    taxa_id=detection.taxa_id if detection.taxa_id is not None else cached["taxa_id"],
                )
                video_matches = is_blocked_species(
                    blocked_labels=[category, detection.display_name],
                    blocked_species=[entry],
                    label=detection.video_classification_label,
                )
                before = await repo.read_decision_state(event_id)
                await repo.reject_species(detection.id, video_result_blocked=video_matches)
                after = await repo.read_decision_state(event_id)
                updated = await repo.get_by_frigate_event(event_id)
                if _matches(entry, label=category, extra_labels=(detection.display_name,)):
                    await db.commit()
                else:
                    candidate = settings.model_copy(deep=True)
                    candidate.classification.blocked_species.append(entry)
                    await persist_alongside(settings, candidate, db.commit)
                    blocked_list_changed = True
            finally:
                if db.in_transaction:
                    await db.rollback()
            token = record_decision(
                event_id=event_id,
                kind="block",
                before=before,
                after=after,
                added_blocked_entry=entry if blocked_list_changed else None,
            )
            return SpeciesBlockResult(
                updated,
                blocked_list_changed=blocked_list_changed,
                was_held=detection.held_for_review,
                undo_token=token,
            )

    return await run_settings_writer(write)
