"""The common name an owner gave a species, for every screen that names one.

A rename is stored twice: beside the provider's name in ``taxonomy_cache``, keyed on a spelling of
the scientific name, and in the species catalogue, keyed on the species. The sources the app shows
do not all spell a bird alike (BirdNET-Go may report `Corvus monedula` where iNaturalist has
`Coloeus monedula`), so a name is looked for by taxon, then by spelling, then by species (#1326).
It stands in every language, because it names the bird rather than translating it.
"""

import asyncio
import sqlite3
from collections.abc import Iterable

import aiosqlite
import structlog

from app.services.species_catalog_overrides import owner_names_by_species
from app.services.species_catalog_resolver import species_catalog_resolver

log = structlog.get_logger()

_CHUNK_SIZE = 400


def _species_ids(scientific_names: Iterable[str]) -> dict[str, int]:
    """The catalogue species each name stands for, by casefolded name. Local files: run it off the event loop."""
    found: dict[str, int] = {}
    for name in scientific_names:
        species_id, _ = species_catalog_resolver.resolve_scientific_name(name)
        if species_id is not None:
            found[name.strip().casefold()] = species_id
    return found


def _catalogue_owner_names(scientific_names: Iterable[str]) -> dict[str, str]:
    """Owner names the catalogue holds for these species, by casefolded scientific name."""
    names = owner_names_by_species()
    if not names:
        return {}
    return {key: names[species_id] for key, species_id in _species_ids(scientific_names).items() if species_id in names}


async def load_manual_common_name_overrides(
    db: aiosqlite.Connection,
    *,
    taxa_ids: Iterable[int | None] = (),
    scientific_names: Iterable[str | None] = (),
) -> tuple[dict[int, str], dict[str, str]]:
    """The owner's names for a batch of species: by taxon id, and by casefolded scientific name."""
    wanted_taxa = sorted({int(value) for value in taxa_ids if isinstance(value, int) and not isinstance(value, bool)})
    wanted_sci = sorted(
        {str(name).strip().casefold() for name in scientific_names if isinstance(name, str) and name.strip()}
    )
    by_taxa: dict[int, str] = {}
    by_sci: dict[str, str] = {}
    if not wanted_taxa and not wanted_sci:
        return by_taxa, by_sci

    try:
        for column, wanted in (("taxa_id", wanted_taxa), ("LOWER(scientific_name)", wanted_sci)):
            for offset in range(0, len(wanted), _CHUNK_SIZE):
                chunk = wanted[offset : offset + _CHUNK_SIZE]
                async with db.execute(
                    "SELECT taxa_id, scientific_name, manual_common_name"
                    " FROM taxonomy_cache"
                    " WHERE COALESCE(is_not_found, 0) = 0"
                    "   AND manual_common_name IS NOT NULL"
                    "   AND TRIM(manual_common_name) != ''"
                    f"   AND {column} IN ({','.join(['?'] * len(chunk))})",
                    chunk,
                ) as cursor:
                    rows = await cursor.fetchall()
                for taxa_id, scientific_name, manual_name in rows:
                    owner_name = str(manual_name).strip()
                    if taxa_id is not None:
                        by_taxa[int(taxa_id)] = owner_name
                    if sci_key := str(scientific_name or "").strip().casefold():
                        by_sci[sci_key] = owner_name
        unnamed = [name for name in wanted_sci if name not in by_sci]
        if unnamed:
            by_sci.update(await asyncio.to_thread(_catalogue_owner_names, unnamed))
    except (aiosqlite.Error, sqlite3.Error) as exc:
        log.debug("Manual common-name override batch lookup skipped", error=str(exc))
    return by_taxa, by_sci


async def owner_name_for(db: aiosqlite.Connection, scientific_name: str) -> str | None:
    """The owner's name for one species, whichever spelling of its scientific name it was given under."""
    _, by_sci = await load_manual_common_name_overrides(db, scientific_names=[scientific_name])
    return by_sci.get(scientific_name.strip().casefold())


async def cached_names_of_species(db: aiosqlite.Connection, scientific_name: str) -> list[str]:
    """Every scientific name the taxonomy cache files this species under, the one asked for first.

    Rows of one taxon are one species, and so is an owner-named row the catalogue places with it. A
    rename has to reach them all, or the name one screen saved would outlive a reset on another.
    """
    cursor = await db.execute(
        """SELECT scientific_name FROM taxonomy_cache
           WHERE taxa_id IN (
               SELECT taxa_id FROM taxonomy_cache WHERE LOWER(scientific_name) = LOWER(?) AND taxa_id IS NOT NULL
           )""",
        (scientific_name,),
    )
    same_taxon = [str(row[0]) for row in await cursor.fetchall()]
    await cursor.close()
    cursor = await db.execute("SELECT scientific_name FROM taxonomy_cache WHERE manual_common_name IS NOT NULL")
    renamed = [str(row[0]) for row in await cursor.fetchall()]
    await cursor.close()

    species_ids = await asyncio.to_thread(_species_ids, [scientific_name, *renamed])
    species_id = species_ids.get(scientific_name.strip().casefold())
    same_species = [
        name for name in renamed if species_id is not None and species_ids.get(name.strip().casefold()) == species_id
    ]
    names = {name.casefold(): name for name in (*same_species, *same_taxon, scientific_name)}
    return sorted(names.values(), key=lambda name: name.casefold() != scientific_name.casefold())


async def species_behind_owner_name(db: aiosqlite.Connection, name: str) -> str | None:
    """The scientific name of the one species the owner calls this, or None.

    Reference sources know the bird, not the owner's name for it, so a lookup outside the app asks
    with this instead. A name given to two species stands for neither.
    """
    wanted = name.strip().casefold()
    if not wanted:
        return None
    async with db.execute(
        """SELECT scientific_name, manual_common_name FROM taxonomy_cache
           WHERE manual_common_name IS NOT NULL AND COALESCE(is_not_found, 0) = 0
           ORDER BY taxa_id IS NULL, id"""
    ) as cursor:
        rows = await cursor.fetchall()
    found = [str(scientific) for scientific, manual in rows if str(manual).strip().casefold() == wanted]
    if not found:
        return None
    if len(found) > 1 and not set(found) <= set(await cached_names_of_species(db, found[0])):
        return None
    return found[0]
