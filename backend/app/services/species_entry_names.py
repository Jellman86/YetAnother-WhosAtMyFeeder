"""The name to show for a saved species entry, in the reader's language, worked out when it is read.

A blocked species (and a notification species filter entry) keeps the common name it was saved
with. Blocking matches on that name and Settings saves the whole list back, so it is never
rewritten; a list added to over time in different languages therefore mixes them (#1165). The name
shown beside each entry is a rendering: by its taxon id, else by a scientific name that resolves to
a real taxon in the taxonomy cache or the species catalogue. An entry with neither has no identity
to name it by, and the caller shows what it was saved with.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

import structlog

from app.config_models import BlockedSpeciesEntry
from app.database import get_db
from app.repositories.species_repository import SpeciesRepository
from app.services.species_names import normalize_language
from app.services.taxonomy.taxonomy_service import taxonomy_service
from app.utils.audio_localization import local_names_for
from app.utils.heard_only_names import name_from_scientific_name

log = structlog.get_logger()

# A name the cache does not hold yet is asked of iNaturalist; a slow answer must not hold Settings.
TAXON_NAME_TIMEOUT_SECONDS = 5.0
# A list read in a new language for the first time asks for several names; a few at a time keeps
# the wait near one lookup without sending the whole list to the provider at once.
TAXON_NAME_CONCURRENCY = 4


async def _taxon_name(taxa_id: int, language: str, limit: asyncio.Semaphore) -> str | None:
    async with limit:
        return await _taxon_name_now(taxa_id, language)


async def _taxon_name_now(taxa_id: int, language: str) -> str | None:
    try:
        if language == "en":
            return await taxonomy_service.get_canonical_english_name(taxa_id)
        return await asyncio.wait_for(
            taxonomy_service.get_localized_common_name(taxa_id, language), timeout=TAXON_NAME_TIMEOUT_SECONDS
        )
    except Exception as error:
        log.warning("Saved species entry name lookup failed", taxa_id=taxa_id, lang=language, error=str(error))
        return None


async def names_for_entries(entries: Sequence[BlockedSpeciesEntry], language: str) -> list[str | None]:
    """One name per entry, in order, or None where the entry should show what it was saved with."""
    language = normalize_language(language)
    scientific_names = [entry.scientific_name for entry in entries if entry.taxa_id is None and entry.scientific_name]
    async with get_db() as db:
        cached_taxa = await SpeciesRepository(db).taxa_ids_for_scientific_names(scientific_names)

    def taxon_of(entry: BlockedSpeciesEntry) -> int | None:
        if entry.taxa_id is not None:
            return entry.taxa_id
        return cached_taxa.get((entry.scientific_name or "").casefold())

    # The connection is given back first: a name the cache lacks may be asked of the provider.
    taxa_ids = sorted({taxa_id for entry in entries if (taxa_id := taxon_of(entry)) is not None})
    limit = asyncio.Semaphore(TAXON_NAME_CONCURRENCY)
    looked_up = await asyncio.gather(*(_taxon_name(taxa_id, language, limit) for taxa_id in taxa_ids))
    taxon_names = dict(zip(taxa_ids, looked_up))
    names: list[str | None] = [taxon_names.get(taxon_of(entry)) for entry in entries]

    unnamed = [index for index, name in enumerate(names) if not name and entries[index].scientific_name]
    if unnamed:
        try:
            local = await asyncio.to_thread(
                local_names_for, [entries[index].scientific_name for index in unnamed], language
            )
        except Exception as error:
            log.warning("Saved species entry catalogue names failed", lang=language, error=str(error))
            local = {}
        for index in unnamed:
            entry = entries[index]
            catalogue, ebird_name = local.get((entry.scientific_name or "").strip().casefold(), (None, None))
            names[index] = name_from_scientific_name(
                entry.common_name or "", catalogue=catalogue, ebird_name=ebird_name
            )
    return names
