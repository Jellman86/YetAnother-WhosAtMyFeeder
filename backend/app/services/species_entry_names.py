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
from app.services.owner_species_names import load_manual_common_name_overrides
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
# A long list read in a new language asks for this many names each time it is read, not every
# missing one at once; an answer is cached, so the next read asks for the next few. The rest show
# what they were saved with until then.
TAXON_NAME_PROVIDER_LOOKUPS_PER_READ = 12


async def _provider_name(taxa_id: int, language: str, limit: asyncio.Semaphore) -> str | None:
    async with limit:
        try:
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
        repo = SpeciesRepository(db)
        cached_taxa = await repo.taxa_ids_for_scientific_names(scientific_names)

        def taxon_of(entry: BlockedSpeciesEntry) -> int | None:
            if entry.taxa_id is not None:
                return entry.taxa_id
            return cached_taxa.get((entry.scientific_name or "").casefold())

        taxa_ids = sorted({taxa_id for entry in entries if (taxa_id := taxon_of(entry)) is not None})
        if language == "en":
            taxon_names: dict[int, str | None] = {
                taxa_id: await taxonomy_service.get_canonical_english_name(taxa_id, db=db) for taxa_id in taxa_ids
            }
        else:
            taxon_names = dict(await repo.translated_common_names(taxa_ids, language))
        by_taxon, by_scientific_name = await load_manual_common_name_overrides(
            db, taxa_ids=taxa_ids, scientific_names=(entry.scientific_name for entry in entries)
        )
        taxon_names.update(by_taxon)

    # The connection is given back first: a name the cache lacks is asked of the provider.
    if language != "en":
        to_ask = [taxa_id for taxa_id in taxa_ids if not taxon_names.get(taxa_id)]
        to_ask = to_ask[:TAXON_NAME_PROVIDER_LOOKUPS_PER_READ]
        limit = asyncio.Semaphore(TAXON_NAME_CONCURRENCY)
        answers = await asyncio.gather(*(_provider_name(taxa_id, language, limit) for taxa_id in to_ask))
        taxon_names.update(zip(to_ask, answers))
    names: list[str | None] = [
        by_scientific_name.get((entry.scientific_name or "").strip().casefold()) or taxon_names.get(taxon_of(entry))
        for entry in entries
    ]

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
