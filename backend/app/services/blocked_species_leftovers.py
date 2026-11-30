"""Captures that still carry a name the owner has since blocked.

Blocking stops a species being named again; it does not rename what is already stored. This
counts those captures per blocked entry so Settings can point the owner at them. Nothing is changed.
"""

from dataclasses import dataclass
from typing import Sequence

from app.config_models import BlockedSpeciesEntry
from app.repositories.detection_repository import CaptureIdentity, DetectionRepository
from app.utils.canonical_species import should_hide_species_label, unknown_species_labels


@dataclass
class _Tally:
    capture_count: int = 0
    # Identities arrive largest first, so the first one seen is the one most captures store.
    explorer_species: str | None = None

    def add(self, identity: CaptureIdentity, captures: int) -> None:
        self.capture_count += captures
        if self.explorer_species is None:
            self.explorer_species = explorer_species_value(identity)


@dataclass(frozen=True)
class BlockedSpeciesLeftover:
    entry: BlockedSpeciesEntry
    capture_count: int
    explorer_species: str


@dataclass(frozen=True)
class BlockedLabelLeftover:
    label: str
    capture_count: int
    explorer_species: str


@dataclass(frozen=True)
class BlockedNameLeftovers:
    species: list[BlockedSpeciesLeftover]
    labels: list[BlockedLabelLeftover]


def explorer_species_value(identity: CaptureIdentity) -> str:
    """The value the Explorer's species filter offers for captures stored with this identity."""
    return f"taxa:{identity.taxa_id}" if identity.taxa_id else identity.display_name


def _has_no_species(identity: CaptureIdentity) -> bool:
    unknown = unknown_species_labels()
    return any(
        should_hide_species_label(name, extra_unknown_labels=unknown)
        for name in (identity.display_name, identity.category_name)
    )


async def captures_still_carrying_blocked_names(
    repo: DetectionRepository,
    *,
    blocked_labels: Sequence[str],
    blocked_species: Sequence[BlockedSpeciesEntry],
) -> BlockedNameLeftovers:
    """Visible captures per blocked entry, judged by the matcher that blocks new identifications."""
    species_tallies = [_Tally() for _ in blocked_species]
    label_tallies = [_Tally() for _ in blocked_labels]
    if blocked_labels or blocked_species:
        for identity, captures in await repo.count_visible_captures_by_identity():
            if _has_no_species(identity):
                continue
            if not await repo.species_is_blocked(
                identity, blocked_labels=blocked_labels, blocked_species=blocked_species
            ):
                continue
            for entry, tally in zip(blocked_species, species_tallies):
                if await repo.species_is_blocked(identity, blocked_labels=(), blocked_species=(entry,)):
                    tally.add(identity, captures)
            for label, tally in zip(blocked_labels, label_tallies):
                if await repo.species_is_blocked(identity, blocked_labels=(label,), blocked_species=()):
                    tally.add(identity, captures)
    return BlockedNameLeftovers(
        species=[
            BlockedSpeciesLeftover(entry, tally.capture_count, tally.explorer_species)
            for entry, tally in zip(blocked_species, species_tallies)
            if tally.explorer_species is not None
        ],
        labels=[
            BlockedLabelLeftover(label, tally.capture_count, tally.explorer_species)
            for label, tally in zip(blocked_labels, label_tallies)
            if tally.explorer_species is not None
        ],
    )
