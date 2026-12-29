"""Pure eligibility rules for the new-species review queue (#1270).

A species stays in the new-species queue while it has no manual confirmation,
has no recorded history before ``first_seen_cutoff`` (across live detections,
sealed daily totals, and lost captures), and has appeared on at most
``max_days`` distinct calendar days. Counting distinct days rather than raw
detections keeps a single-day burst of misidentifications in the queue until an
owner reviews it, while durable daily totals prevent already-established feeder
regulars from re-entering the queue on short-retention installs.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime


@dataclass(frozen=True)
class SpeciesIdentity:
    """Identity fields used to match a candidate species to durable history."""

    species_key: str
    canonical_key: str | None = None
    display_name: str | None = None
    scientific_name: str | None = None
    common_name: str | None = None
    species_id: int | None = None
    taxa_id: int | None = None


def normalize_species_key(scientific_name: str | None, display_name: str | None) -> str:
    """Lowercase scientific name when present, else trimmed display name."""
    scientific = (scientific_name or "").strip()
    if scientific:
        return scientific.lower()
    return (display_name or "").strip().lower()


def canonical_keys_for_identity(identity: SpeciesIdentity) -> set[str]:
    """Synthesize every canonical key tier this identity can match in durable history."""
    keys: set[str] = set()
    if identity.canonical_key:
        keys.add(identity.canonical_key)
    if identity.species_id is not None:
        keys.add(f"species:{identity.species_id}")
    if identity.taxa_id is not None:
        keys.add(f"taxon:{identity.taxa_id}")
    sci = (identity.scientific_name or "").strip().lower()
    if sci:
        keys.add(f"name:{sci}")
    disp = (identity.display_name or "").strip().lower()
    if disp:
        keys.add(f"label:{disp}")
    return keys


def _strong_canonical_keys(identity: SpeciesIdentity) -> set[str]:
    """Non-label canonical keys that identify a taxon without colliding shared common names."""
    keys: set[str] = set()
    if identity.canonical_key and not identity.canonical_key.startswith("label:"):
        keys.add(identity.canonical_key)
    if identity.species_id is not None:
        keys.add(f"species:{identity.species_id}")
    if identity.taxa_id is not None:
        keys.add(f"taxon:{identity.taxa_id}")
    sci = (identity.scientific_name or "").strip().lower()
    if sci:
        keys.add(f"name:{sci}")
    return keys


def _name_tokens(identity: SpeciesIdentity) -> set[str]:
    tokens: set[str] = set()
    for raw in (identity.species_key, identity.display_name, identity.common_name):
        cleaned = (raw or "").strip().lower()
        if cleaned:
            tokens.add(cleaned)
    return tokens


def history_row_matches_candidate(candidate: SpeciesIdentity, history: SpeciesIdentity) -> bool:
    """Whether a live or durable-history row belongs to the same species as ``candidate``.

    Matches on canonical key (including cross-tier synthesized species/taxon/name
    keys), normalized species key, catalogue ``species_id``, or iNaturalist
    ``taxa_id``. When one side lacks a scientific name, falls back to matching
    its display/common name or label key against the other side so taxonomy
    enrichment or localization on one side still links back to unenriched
    detections without colliding two species that carry different scientific
    names.
    """
    if candidate.canonical_key and history.canonical_key == candidate.canonical_key:
        return True
    if _strong_canonical_keys(candidate) & _strong_canonical_keys(history):
        return True
    if candidate.species_key and history.species_key == candidate.species_key:
        return True
    if candidate.species_id is not None and history.species_id == candidate.species_id:
        return True
    if candidate.taxa_id is not None and history.taxa_id == candidate.taxa_id:
        return True

    candidate_sci = (candidate.scientific_name or "").strip()
    history_sci = (history.scientific_name or "").strip()
    if not candidate_sci or not history_sci:
        if _name_tokens(candidate) & _name_tokens(history):
            return True
        if canonical_keys_for_identity(candidate) & canonical_keys_for_identity(history):
            return True
    return False


def is_new_species_candidate(
    *,
    confirmed: bool,
    first_seen: datetime,
    first_seen_cutoff: datetime,
    live_days: Collection[date],
    max_days: int,
    sealed_days: Collection[date] = (),
    lost_days: Collection[date] = (),
    lost_earliest_seen: datetime | None = None,
    cutoff_day: date | None = None,
) -> bool:
    """Decide whether an unconfirmed species still belongs in the new-species queue."""
    if confirmed:
        return False
    if first_seen < first_seen_cutoff:
        return False
    if lost_earliest_seen is not None and lost_earliest_seen < first_seen_cutoff:
        return False

    effective_cutoff_day = cutoff_day if cutoff_day is not None else first_seen_cutoff.date()
    if any(day < effective_cutoff_day for day in sealed_days):
        return False

    distinct_days = set(live_days) | set(sealed_days) | set(lost_days)
    return len(distinct_days) <= max(1, int(max_days))
