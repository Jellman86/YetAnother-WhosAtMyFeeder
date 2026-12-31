"""Which species the owner always holds for review, and marking or unmarking one (#1389).

A species is matched by what it is, not by the text a capture shows: by taxon id, by scientific or
common name in any language the taxonomy cache holds, and through the catalogue's identity for a
renamed or synonymous scientific name.
"""

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

import structlog

from app.config import Settings, settings
from app.config_models import BlockedSpeciesEntry
from app.database import get_db
from app.repositories.detection_repository import Detection, DetectionRepository
from app.services.owner_species_names import species_behind_owner_name
from app.services.settings_update import commit_settings_change
from app.services.species_catalog_resolver import species_catalog_resolver
from app.utils.blocked_species import matches_species_filter
from app.utils.canonical_species import should_hide_species_label, unknown_species_labels

log = structlog.get_logger()

CatalogueIdentity = Callable[[str | None], int | None]


@dataclass(frozen=True)
class SpeciesNames:
    """Everything known about the bird a capture or a request names."""

    label: str
    scientific_name: str | None = None
    common_name: str | None = None
    taxa_id: int | None = None
    species_id: int | None = None
    other_names: tuple[str | None, ...] = ()


def catalogue_identity(scientific_name: str | None) -> int | None:
    species_id, _status = species_catalog_resolver.resolve_scientific_name(scientific_name)
    return species_id


def matching_entries(
    entries: Sequence[BlockedSpeciesEntry],
    species: SpeciesNames,
    *,
    identity_of: CatalogueIdentity = catalogue_identity,
) -> list[BlockedSpeciesEntry]:
    """The entries that name this bird.

    Where the catalogue knows both birds, its identity decides: two species can share a common name,
    and one species can have had several scientific names. Next, two known taxon ids decide. Only a
    bird known by neither is matched by any name it shares with the entry.
    """
    if not entries:
        return []
    species_id = species.species_id if species.species_id is not None else identity_of(species.scientific_name)

    def names(entry: BlockedSpeciesEntry) -> bool:
        if entry.taxa_id is not None and entry.taxa_id == species.taxa_id:
            return True
        entry_id = identity_of(entry.scientific_name) if species_id is not None else None
        if entry_id is not None:
            return entry_id == species_id
        if entry.taxa_id is not None and species.taxa_id is not None:
            return False
        return matches_species_filter(
            labels=(),
            species_entries=[entry],
            label=species.label,
            scientific_name=species.scientific_name,
            common_name=species.common_name,
            taxa_id=species.taxa_id,
            extra_labels=species.other_names,
        )

    return [entry for entry in entries if names(entry)]


async def with_cached_names(species: SpeciesNames, repo: DetectionRepository | None = None) -> SpeciesNames:
    """The same bird with missing names and taxon id filled from the taxonomy cache, a local read."""
    complete = species.taxa_id is not None and species.scientific_name and species.common_name
    key = (species.scientific_name or species.label or "").strip()
    if complete or not key or should_hide_species_label(species.label):
        return species
    try:
        if repo is not None:
            cached = await repo.get_taxonomy_names(key)
        else:
            async with get_db() as db:
                cached = await DetectionRepository(db).get_taxonomy_names(key)
    except Exception as exc:
        log.debug("Taxonomy cache lookup for a species list failed", label=species.label, error=str(exc))
        return species
    if not isinstance(cached, dict):
        return species
    return replace(
        species,
        scientific_name=species.scientific_name or cached.get("scientific_name"),
        common_name=species.common_name or cached.get("common_name"),
        taxa_id=species.taxa_id if species.taxa_id is not None else cached.get("taxa_id"),
    )


async def is_held_species(species: SpeciesNames, repo: DetectionRepository | None = None) -> bool:
    """Whether new captures named as this bird wait for the owner."""
    entries = settings.classification.held_species
    if not entries or should_hide_species_label(species.label, extra_unknown_labels=unknown_species_labels()):
        return False
    known = await with_cached_names(species, repo)
    return bool(await asyncio.to_thread(matching_entries, entries, known))


async def names_a_waiting_capture(stored: Detection | None, label: str) -> bool:
    """Whether publishing ``label`` for this capture would tell of a bird the owner has not decided.

    That is a capture held for review, or a frame that names a held species while the capture is
    stored as another bird the owner has not confirmed either.
    """
    if stored is not None and stored.held_for_review:
        return True
    if stored is not None and stored.manual_tagged:
        return False
    return await is_held_species(SpeciesNames(label))


async def species_named(name: str, language: str | None = None) -> SpeciesNames:
    """The bird a page calls ``name``: a scientific, common, translated or owner's name."""
    async with get_db() as db:
        repo = DetectionRepository(db)
        found = await repo.get_taxonomy_names(name, language=language)
        if not found.get("scientific_name"):
            found = await repo.get_taxonomy_names(await species_behind_owner_name(db, name) or name)
        scientific_name = found.get("scientific_name")
        if scientific_name:
            # The list keeps the canonical names; each page translates them for its reader.
            found = {**found, **await repo.get_taxonomy_names(scientific_name)}
    if not scientific_name and await asyncio.to_thread(catalogue_identity, name) is not None:
        scientific_name = name
    return SpeciesNames(name, scientific_name, found.get("common_name"), found.get("taxa_id"))


async def set_species_held(species: SpeciesNames, held: bool) -> bool:
    """Mark or unmark one species for every later capture. Returns whether the list changed.

    Captures already stored are left as they are, those in history and those waiting alike.
    """
    known = await with_cached_names(species)
    # Off the event loop, because the first match loads the catalogue.
    if held == bool(await asyncio.to_thread(matching_entries, settings.classification.held_species, known)):
        return False
    changed = False

    def change(candidate: Settings) -> None:
        nonlocal changed
        listed = candidate.classification.held_species
        # Matched again under the settings lock: another page may have changed the list meanwhile.
        present = matching_entries(listed, known)
        changed = held != bool(present)
        if changed:
            candidate.classification.held_species = (
                [*listed, _entry_for(known)] if held else [entry for entry in listed if entry not in present]
            )

    await commit_settings_change(change)
    return changed


def _entry_for(species: SpeciesNames) -> BlockedSpeciesEntry:
    return BlockedSpeciesEntry(
        scientific_name=species.scientific_name,
        common_name=species.common_name or species.label,
        taxa_id=species.taxa_id,
    )
