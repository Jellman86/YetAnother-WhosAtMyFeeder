"""Shared helpers for localizing BirdNET-Go species names at response time.

BirdNET-Go publishes `comName` in whichever locale it is configured for.
These helpers canonicalize those strings to the user's display language
via `taxonomy_cache` — the same transform applied to visual detections.

A species only ever heard has no cache row (#1160), so a row the cache cannot
name falls back to its scientific name, read against the local species
catalogue and eBird name store. Both are local files, read once per page.
"""

import asyncio
from collections.abc import Collection, Mapping
from typing import Iterable, Optional

import structlog
import aiosqlite
from app.config import settings
from app.database import get_db
from app.services.audio_identity import resolve_audio_identity
from app.services.localized_names import localized_names
from app.services.owner_species_names import load_manual_common_name_overrides
from app.services.species_catalog_resolver import species_catalog_resolver
from app.services.species_names import SpeciesLanguageNames, normalize_language, species_name_lookup
from app.services.taxonomy.taxonomy_service import taxonomy_service
from app.utils.heard_only_names import name_from_scientific_name, species_named_by
from app.utils.sqlite_names import NAMES_PER_READ, sqlite_lower

log = structlog.get_logger()


async def _taxa_by_common_name(db: aiosqlite.Connection, table: str, names: set[str]) -> dict[str, int]:
    """The taxon of each name in one table of common names, by the name as `sqlite_lower` folds it."""
    wanted = sorted({sqlite_lower(name) for name in names})
    found: dict[str, int] = {}
    for offset in range(0, len(wanted), NAMES_PER_READ):
        chunk = wanted[offset : offset + NAMES_PER_READ]
        async with db.execute(
            f"SELECT LOWER(common_name), taxa_id FROM {table}"
            f" WHERE LOWER(common_name) IN ({','.join('?' * len(chunk))}) AND taxa_id IS NOT NULL ORDER BY rowid",
            chunk,
        ) as cursor:
            async for name, taxa_id in cursor:
                found.setdefault(name, int(taxa_id))
    return found


async def _resolve_taxa_ids(
    db: aiosqlite.Connection, keys: Collection[tuple[str, str]]
) -> dict[tuple[str, str], int | None]:
    """Resolve each (scientific, species) pair to a taxa_id from whatever identifier it has.

    Order of preference:
      1. `scientific` looks like a real Latin scientific name and the
         taxonomy_cache row keyed by it has a non-null taxa_id.
      2. `taxonomy_cache.common_name` row matches `species` text (handles
         the case where BirdNET-Go has been running in English and the
         canonical English name is what got cached visually).
      3. `taxonomy_translations.common_name` row matches `species` text
         in *any* language code (handles BirdNET-Go running in Russian /
         German / etc., where the visual path has already cached the
         localised name during a prior visual classification of the same
         species).

    A pair maps to None if no path yields a taxon, and its stored species string is shown
    verbatim. Every step reads for the whole page at once, so the connection is held for a few
    reads however many species were heard (#1399). Nothing here calls out to iNaturalist.
    """
    resolved: dict[tuple[str, str], int | None] = dict.fromkeys(keys)
    try:
        by_scientific = await taxonomy_service.cached_taxa_ids(db, {scientific for scientific, _ in keys if scientific})
        resolved = {key: by_scientific.get(key[0]) for key in keys}
    except Exception as exc:
        log.warning("Audio taxonomy cache lookup failed", error=str(exc))
    for table in ("taxonomy_cache", "taxonomy_translations"):
        unresolved = [key for key, taxa_id in resolved.items() if not taxa_id and key[1]]
        if not unresolved:
            break
        try:
            by_common = await _taxa_by_common_name(db, table, {species for _, species in unresolved})
        except Exception as exc:
            log.warning("Audio common-name lookup failed", table=table, error=str(exc))
            continue
        for key in unresolved:
            resolved[key] = by_common.get(sqlite_lower(key[1]))
    return resolved


async def _identities_for(
    detections: list[dict],
    db: aiosqlite.Connection | None,
    *,
    owner_names: bool,
) -> dict[tuple[str, str], tuple[int | None, str | None]]:
    """Resolve every distinct (scientific, species) pair to its taxa_id and the owner's name for it.

    This is the only part that needs a connection, and it is all local reads, so when the caller
    has none it borrows one only for this.
    """
    keys = {((d.get("scientific_name") or "").strip(), (d.get("species") or "").strip()) for d in detections}

    async def resolve_all(conn: aiosqlite.Connection) -> dict[tuple[str, str], tuple[int | None, str | None]]:
        taxa = await _resolve_taxa_ids(conn, keys)
        by_taxa, by_sci = (
            await load_manual_common_name_overrides(
                conn, taxa_ids=taxa.values(), scientific_names=(scientific for scientific, _ in keys)
            )
            if owner_names
            else ({}, {})
        )
        return {
            key: (taxa_id, by_sci.get(key[0].casefold()) or (by_taxa.get(taxa_id) if taxa_id is not None else None))
            for key, taxa_id in taxa.items()
        }

    if db is not None:
        return await resolve_all(db)
    async with get_db() as conn:
        return await resolve_all(conn)


def local_names_for(
    scientific_names: Iterable[str], language: str, *, owner_names: bool = True
) -> dict[str, tuple[Optional[SpeciesLanguageNames], Optional[str]]]:
    """Catalogue and eBird names for a set of scientific names, keyed casefolded.

    Synchronous file reads, one batch per store: run it off the event loop.
    """
    names = {name.strip() for name in scientific_names if name and name.strip()}
    identities = {name.casefold(): resolve_audio_identity(name, resolver=species_catalog_resolver) for name in names}
    catalogue = species_name_lookup.language_names(
        {species_id for species_id in identities.values() if species_id is not None},
        language=language,
        owner_names=owner_names,
    )
    # The eBird store holds the owner's configured locale only, and never English. It is
    # stored as configured, so a reader of `pt` finds the names kept under `pt_BR`.
    configured = settings.ebird.locale
    ebird_locale = configured if normalize_language(configured) == language else language
    ebird = localized_names.lookup_many(names, ebird_locale) if language != "en" else {}
    return {
        key: (catalogue.get(species_id) if species_id is not None else None, ebird.get(key))
        for key, species_id in identities.items()
    }


async def _name_from_scientific_names(detections: list[dict], lang: str, *, owner_names: bool = True) -> None:
    """In-place: name each row the cache could not by its scientific name, where a local store can."""
    scientific_names = {(d.get("scientific_name") or "").strip() for d in detections} - {""}
    if not scientific_names:
        return
    language = normalize_language(lang)
    try:
        local_names = await asyncio.to_thread(local_names_for, scientific_names, language, owner_names=owner_names)
    except Exception as exc:
        log.warning("Audio scientific-name fallback failed", lang=language, error=str(exc))
        return
    for d in detections:
        scientific = (d.get("scientific_name") or "").strip()
        catalogue, ebird_name = local_names.get(scientific.casefold(), (None, None))
        chosen = name_from_scientific_name((d.get("species") or "").strip(), catalogue=catalogue, ebird_name=ebird_name)
        if chosen:
            d["species"] = chosen


def _search_names_for(
    scientific_names: Iterable[str], language: str
) -> tuple[dict[str, list[Optional[str]]], dict[str, frozenset[str]]]:
    """The names each species is shown under in `language`, and every other name the catalogue records.

    Both keyed by casefolded scientific name. Synchronous file reads: run it off the event loop.
    """
    local_names = local_names_for(scientific_names, language)
    shown: dict[str, list[Optional[str]]] = {}
    for key, (catalogue, ebird_name) in local_names.items():
        shown[key] = [ebird_name]
        if catalogue is not None:
            shown[key].extend((catalogue.in_language, catalogue.stand_in))
    identities = {
        key: species_id
        for key in local_names
        if (species_id := resolve_audio_identity(key, resolver=species_catalog_resolver)) is not None
    }
    recorded = species_name_lookup.other_names(set(identities.values()))
    other = {key: recorded[species_id] for key, species_id in identities.items() if species_id in recorded}
    return shown, other


async def scientific_names_known_as(
    text: str | None, lang: str, heard: Iterable[str], *, owner_names: Mapping[str, str] | None = None
) -> frozenset[str]:
    """The casefolded scientific names, out of `heard`, with a name containing `text`.

    A heard-only species is shown under the local stores' name, not the string BirdNET-Go
    stored, so a search for the name on screen needs this to find it (#1160). Any other name the
    catalogue records for it, in another language or under a former genus, finds it too (#1162),
    within the limits `species_named_by` sets. `owner_names` are the names the owner gave these
    species, by casefolded scientific name: they are on screen, so they always count. Local files
    only, read once per call, off the event loop; only the owner's names on failure.
    """
    needle = (text or "").strip()
    names = {name.strip() for name in heard if name and name.strip()}
    if not needle or not names:
        return frozenset()
    try:
        shown, other = await asyncio.to_thread(_search_names_for, names, normalize_language(lang))
    except Exception as exc:
        log.warning("Audio name search fallback failed", lang=lang, error=str(exc))
        shown, other = {}, {}
    for key, owner_name in (owner_names or {}).items():
        shown.setdefault(key, []).append(owner_name)
    return species_named_by(needle, shown=shown, other=other)


async def localize_audio_detections(
    detections: list[dict],
    lang: str,
    db: aiosqlite.Connection | None = None,
    *,
    owner_names: bool = True,
) -> None:
    """In-place: replace locale-dependent `species` in a list of audio detection dicts.

    Each dict should have a `scientific_name` key (may be None/empty) and a
    `species` key. A dict the taxonomy cache cannot name is named from its
    scientific name by the local stores; one neither can name is left
    unchanged — graceful degradation. The owner's own name for a species comes
    before all of them, in every language; `owner_names=False` says what it is
    called without one.

    Call it after giving any pooled connection back. Naming a species can ask
    a provider over the network, and the lookups open their own short-lived
    connection for the cache; they are never handed the caller's (#392).
    """
    identities = await _identities_for(detections, db, owner_names=owner_names)
    unnamed: list[dict] = []
    for d in detections:
        scientific = (d.get("scientific_name") or "").strip()
        species = (d.get("species") or "").strip()
        taxa_id, owner_name = identities.get((scientific, species), (None, None))
        if owner_name:
            d["species"] = owner_name
            continue

        if not taxa_id:
            unnamed.append(d)
            continue

        # A caller that still holds a connection lends it for the cache read, so the
        # lookup does not open a second one beside it. The lookup itself refuses to
        # go to the network while that connection is held, so lending it is safe.
        try:
            if lang != "en":
                resolved = await taxonomy_service.get_localized_common_name(
                    taxa_id, lang, db=db, owner_name=owner_names
                )
            else:
                resolved = await taxonomy_service.get_canonical_english_name(taxa_id, db=db, owner_name=owner_names)
        except Exception as exc:
            log.warning(
                "Audio name localization failed", scientific=scientific, species=species, lang=lang, error=str(exc)
            )
            resolved = None

        if resolved:
            d["species"] = resolved
        else:
            unnamed.append(d)

    await _name_from_scientific_names(unnamed, lang, owner_names=owner_names)


async def localize_audio_species_name(
    comname: str | None,
    lang: str,
    db: aiosqlite.Connection | None = None,
    confirmed_taxa_id: int | None = None,
) -> str | None:
    """Return the canonical/localized name for a single BirdNET-Go `comName` string.

    When `confirmed_taxa_id` is provided (visual + audio matched the same species), we
    skip the audio_detections lookup and resolve directly — the visual taxa_id is
    authoritative. Otherwise, we look up the matching scientific name from audio_detections
    to drive the taxonomy resolution.

    Returns the resolved name, or None if it cannot be determined (caller should fall back
    to the original stored value).
    """
    if not comname:
        return None

    if confirmed_taxa_id is not None:
        try:
            if lang != "en":
                return await taxonomy_service.get_localized_common_name(confirmed_taxa_id, lang, db=db)
            else:
                return await taxonomy_service.get_canonical_english_name(confirmed_taxa_id, db=db)
        except Exception as exc:
            log.warning("Audio confirmed name localization failed", taxa_id=confirmed_taxa_id, error=str(exc))
            return None

    # Unconfirmed: look up scientific_name from audio_detections, then go
    # through the same shared resolver so we benefit from common_name and
    # translation fallbacks.
    async def read_scientific_and_resolve(conn: aiosqlite.Connection) -> tuple[str | None, int | None, str | None]:
        try:
            async with conn.execute(
                "SELECT scientific_name FROM audio_detections WHERE species = ? AND scientific_name IS NOT NULL LIMIT 1",
                (comname.strip(),),
            ) as cursor:
                row = await cursor.fetchone()
        except Exception as exc:
            log.warning("Audio scientific_name lookup failed", species=comname, error=str(exc))
            row = None
        scientific = row[0].strip() if row and row[0] else None
        key = (scientific or "", comname.strip())
        taxa_id = (await _resolve_taxa_ids(conn, [key]))[key]
        by_taxa, by_sci = await load_manual_common_name_overrides(
            conn, taxa_ids=[taxa_id], scientific_names=[scientific]
        )
        owner_name = by_sci.get((scientific or "").casefold()) or (by_taxa.get(taxa_id) if taxa_id else None)
        return scientific, taxa_id, owner_name

    if db is not None:
        scientific, taxa_id, owner_name = await read_scientific_and_resolve(db)
    else:
        async with get_db() as conn:
            scientific, taxa_id, owner_name = await read_scientific_and_resolve(conn)
    if owner_name:
        return owner_name

    resolved = None
    if taxa_id:
        try:
            if lang != "en":
                resolved = await taxonomy_service.get_localized_common_name(taxa_id, lang, db=db)
            else:
                resolved = await taxonomy_service.get_canonical_english_name(taxa_id, db=db)
        except Exception as exc:
            log.warning("Audio unconfirmed name localization failed", species=comname, error=str(exc))
    if resolved:
        return resolved

    stored = comname.strip()
    rows = [{"species": stored, "scientific_name": scientific}]
    await _name_from_scientific_names(rows, lang)
    return rows[0]["species"] if rows[0]["species"] != stored else None


async def name_without_owner(scientific_name: str, lang: str, *, provider_name: str | None = None) -> str | None:
    """What the app calls a species when the owner's own name for it is left out, or None if nothing names it.

    The same sources, in the same order, as a heard call is named by, so the name an owner is told
    a reset brings back is the one that comes back. In English a bird never heard goes by the provider's
    name, as its captures do.
    """
    async with get_db() as db:
        async with db.execute(
            "SELECT species FROM audio_detections WHERE LOWER(scientific_name) = LOWER(?) ORDER BY timestamp DESC LIMIT 1",
            (scientific_name,),
        ) as cursor:
            heard = await cursor.fetchone()
    if provider_name and not heard and normalize_language(lang) == "en":
        return provider_name
    rows = [{"species": str(heard[0] if heard else provider_name or ""), "scientific_name": scientific_name}]
    await localize_audio_detections(rows, lang, owner_names=False)
    return rows[0]["species"] or None
