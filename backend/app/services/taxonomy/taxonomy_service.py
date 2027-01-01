import asyncio
import os

import aiosqlite
import httpx
import structlog

from app.services.localized_names import localized_names
from app.services.model_output_mapping import model_output_mapping
from app.services.owner_species_names import cached_names_of_species, owner_name_for
from app.services.species_reference import species_reference
from collections.abc import Collection, Iterable
from typing import Any, Optional, Dict
from datetime import datetime
from app.database import pooled_connection_held, get_db
from app.config import settings
from app.services.ebird_service import ebird_service
from app.utils.enrichment import get_effective_enrichment_settings
from app.utils.sqlite_names import NAMES_PER_READ, sqlite_lower

log = structlog.get_logger()


# A cached "not found" records that one lookup found nothing, which is a weaker
# claim than the species not existing. Re-test it periodically so a wrong negative
# cannot withhold a name indefinitely.
TAXONOMY_NOT_FOUND_RETRY_SECONDS = max(
    3600.0,
    float(os.getenv("TAXONOMY_NOT_FOUND_RETRY_SECONDS", str(7 * 24 * 3600))),
)


def _not_found(query_name: str) -> Dict[str, Any]:
    return {"scientific_name": query_name, "common_name": None, "taxa_id": None, "is_not_found": True}


def _negative_entry_expired(last_updated: Any, *, now: Optional[datetime] = None) -> bool:
    """Whether a cached not-found result is old enough to re-test.

    An unreadable or missing timestamp counts as expired: the cost of one extra
    lookup is smaller than withholding a species name forever.
    """
    if not last_updated:
        return True

    reference = now or datetime.now()
    if isinstance(last_updated, datetime):
        recorded = last_updated
    else:
        text = str(last_updated).strip()
        recorded = None
        for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
            try:
                recorded = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        if recorded is None:
            try:
                recorded = datetime.fromisoformat(text)
            except ValueError:
                return True

    if recorded.tzinfo is not None:
        recorded = recorded.replace(tzinfo=None)
    return (reference - recorded).total_seconds() > TAXONOMY_NOT_FOUND_RETRY_SECONDS


def _parenthetical_aliases(value: str) -> tuple[Optional[str], Optional[str]]:
    """Split a trailing parenthetical alias without regex backtracking."""
    normalized = value.strip()
    if not normalized.endswith(")"):
        return None, None
    opening = normalized.find("(")
    if opening < 0:
        return None, None
    left = normalized[:opening].strip() or None
    right = normalized[opening + 1 : -1].strip() or None
    return left, right


class TaxonomyLookupUnavailable(Exception):
    """The taxonomy provider could not be reached or did not return an answer.

    Distinct from the provider answering that it holds no matching taxon.
    """


#: `/v1/taxa?q=` is a search, not a lookup: it ranks by relevance and matches
#: synonyms, so the species asked for is not reliably first. Asking for one
#: result leaves nothing to check it against. Ten is enough for the exact match
#: to be on the page in every recorded case while staying one request.
_LOOKUP_PAGE_SIZE = 10


def _fold_for_match(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.casefold().split())


def _matching_taxon(results: list, query: str) -> Optional[Dict]:
    """The first candidate that is actually the name that was asked for.

    A candidate counts when the term it matched on, its scientific name, or its
    English common name is exactly the query. `matched_term` is what makes a
    genuine rename work: a model trained on `Regulus calendula` asks for that
    name, and the taxon now called `Corthylio calendula` reports matching on
    precisely it. The same field is what rejects the fuzzy hit, because for the
    query `Regulus regulus` that taxon reports matching on `Regulus calendula`,
    which is a different bird.
    """
    wanted = _fold_for_match(query)
    if not wanted:
        return None
    for taxon in results:
        if not isinstance(taxon, dict):
            continue
        for field in ("matched_term", "name", "preferred_common_name"):
            if _fold_for_match(taxon.get(field)) == wanted:
                return taxon
    return None


class TaxonomyService:
    """Service to handle bidirectional scientific <-> common name lookups using iNaturalist."""

    API_URL = "https://api.inaturalist.org/v1/taxa"

    def __init__(self):
        self._client: Optional[httpx.AsyncClient] = None
        self._client_lock = asyncio.Lock()
        # Cache fills scheduled off a request, keyed so a page of rows asks once.
        self._background_fills: dict[tuple[int, str], asyncio.Task] = {}

    async def _get_client(self) -> httpx.AsyncClient:
        """Get HTTP client with thread-safe lazy initialization."""
        if self._client is None:
            async with self._client_lock:
                # Double-check pattern to avoid race condition
                if self._client is None:
                    self._client = httpx.AsyncClient(timeout=10.0)
        return self._client

    async def _resolve_mapped_taxon(
        self,
        query_name: str,
        *,
        model_sha256: Optional[str] = None,
        output_index: Optional[int] = None,
    ) -> Optional[str]:
        if model_output_mapping.loaded:
            return model_output_mapping.resolve_taxon(
                query_name,
                model_sha256=model_sha256,
                output_index=output_index,
            )
        return await asyncio.to_thread(
            model_output_mapping.resolve_taxon,
            query_name,
            model_sha256=model_sha256,
            output_index=output_index,
        )

    async def get_names(
        self,
        query_name: str,
        db: Optional[aiosqlite.Connection] = None,
        force_refresh: bool = False,
        *,
        model_sha256: Optional[str] = None,
        output_index: Optional[int] = None,
    ) -> Dict[str, Optional[str]]:
        """
        Get both scientific and common names for a given name.
        Checks local cache first, then pings iNaturalist.
        If configured, tries to use eBird for the common name preference.

        A miss returns the queried text as `scientific_name` and sets `is_not_found`. Anything that
        saves or offers an identity checks that flag first and keeps no scientific name: the text is
        what was asked, not a scientific name anything resolved (#1166).
        """
        mapped_taxon = await self._resolve_mapped_taxon(
            query_name,
            model_sha256=model_sha256,
            output_index=output_index,
        )
        has_distinct_mapped_taxon = bool(mapped_taxon and mapped_taxon.casefold() != query_name.strip().casefold())

        # A row holding only the owner's name, kept as the answer if no provider can describe the bird.
        owner_named: Optional[Dict[str, Any]] = None

        # 1. Check Cache (skip if forcing refresh)
        if force_refresh:
            cached = await self._get_from_cache(query_name, db=db)
            if cached and "provider_lookup_due" in cached:
                owner_named = cached
        else:
            if has_distinct_mapped_taxon and mapped_taxon:
                cached_mapped = await self._get_from_cache(mapped_taxon, db=db)
                if cached_mapped:
                    if cached_mapped.get("provider_lookup_due"):
                        owner_named = cached_mapped
                    elif not cached_mapped.get("is_not_found"):
                        return cached_mapped
                    elif str(cached_mapped.get("scientific_name") or "").strip().casefold() == mapped_taxon.casefold():
                        return _not_found(query_name)
            cached = None if owner_named else await self._get_from_cache(query_name, db=db)
            if cached:
                if cached.get("is_not_found"):
                    # A known model output mapping supersedes a previously recorded miss
                    # for the raw label (e.g. dropped apostrophes like "Krupers nuthatch").
                    if not has_distinct_mapped_taxon:
                        return _not_found(query_name)
                elif cached.get("provider_lookup_due"):
                    owner_named = cached
                else:
                    return cached

        if owner_named:
            # Providers know the bird, not the name the owner gave it (#1326).
            query_name = str(owner_named["scientific_name"])
            mapped_taxon, has_distinct_mapped_taxon = None, False

        # 2. Lookup from iNaturalist (Base)
        # We always need iNat for the taxa_id and scientific name structure
        log.info(
            "Taxonomy lookup (iNaturalist)",
            query=query_name,
            mapped_taxon=mapped_taxon if has_distinct_mapped_taxon else None,
            force_refresh=force_refresh,
        )

        # Prefer an unambiguous mapped binomial from model_output_mappings.json, then raw name and parentheticals.
        lookup_names: list[str] = []
        if has_distinct_mapped_taxon and mapped_taxon:
            lookup_names.append(mapped_taxon)
        if query_name not in lookup_names:
            lookup_names.append(query_name)
        left, right = _parenthetical_aliases(query_name)
        if left or right:
            if left and left not in lookup_names:
                lookup_names.append(left)
            if right and right not in lookup_names:
                lookup_names.append(right)

        result = None
        lookup_unavailable = False
        for name in lookup_names:
            try:
                result = await self._lookup_inaturalist(name)
            except TaxonomyLookupUnavailable:
                lookup_unavailable = True
                break
            if result:
                break

        if not result and owner_named:
            if not lookup_unavailable:
                # Remembers when it was asked, so every visit does not ask again.
                await self._save_to_cache(_not_found(query_name), db=db)
            return owner_named

        if not result:
            # The bundled reference answers when the network could not. It is
            # deliberately here rather than ahead of iNaturalist: a hit carries no
            # taxon id, so resolving from it first would cost enrichment the id it
            # needs for every covered species. Placed here it costs nothing and
            # gives offline installs, and installs riding out an outage, a name.
            # Local SQLite reads, so off the event loop (CLAUDE.md 4).
            reference_hit = None
            reference_candidates = (mapped_taxon, query_name) if has_distinct_mapped_taxon else (query_name,)
            for candidate in reference_candidates:
                if not candidate:
                    continue
                reference_hit = await asyncio.to_thread(species_reference.lookup, candidate, settings.ebird.locale)
                if reference_hit:
                    break
            if reference_hit:
                # The reference ships English only. A locale the owner has already
                # pulled from eBird names the bird in their language even now,
                # with nothing reachable.
                localized = localized_names.lookup(reference_hit.get("scientific_name"), settings.ebird.locale)
                if localized:
                    reference_hit["common_name"] = localized
                log.info(
                    "Taxonomy resolved from bundled reference",
                    query=query_name,
                    scientific_name=reference_hit.get("scientific_name"),
                    localized=bool(localized),
                    lookup_unavailable=lookup_unavailable,
                )
                # Not cached: the row would carry no taxon id, and a later lookup
                # with the network back should still be able to supply one.
                return {
                    "scientific_name": reference_hit.get("scientific_name"),
                    "common_name": reference_hit.get("common_name"),
                    "taxa_id": None,
                }

            # 4. Save Failure to Cache (to prevent retrying forever), but only when
            # iNaturalist actually answered. Recording a provider outage as
            # "no such species" would withhold the name until something repairs it.
            if not lookup_unavailable:
                negative_name = mapped_taxon if (has_distinct_mapped_taxon and mapped_taxon) else query_name
                await self._save_to_cache(
                    {"scientific_name": negative_name, "common_name": None, "taxa_id": None, "is_not_found": True},
                    db=db,
                    replace_negative_name=query_name if negative_name != query_name else None,
                )
            return _not_found(query_name)

        # 3. Enrichment Override (eBird)
        # If user prefers eBird common names, try to fetch and store as translation
        effective = get_effective_enrichment_settings()
        if effective["taxonomy_source"] == "ebird":
            try:
                sci_name = result.get("scientific_name") or query_name
                locale = settings.ebird.locale or "en"
                ebird_common = await ebird_service.get_common_name(sci_name, locale=locale)

                if ebird_common:
                    if locale == "en":
                        # Overwrite English common name in main result
                        log.info(
                            "Overriding canonical common name with eBird (en)",
                            original=result.get("common_name"),
                            ebird=ebird_common,
                        )
                        result["common_name"] = ebird_common
                    else:
                        # Store as translation, do NOT overwrite the main result (which should remain English for exporter compatibility)
                        log.info(
                            "Storing localized eBird common name in translations", locale=locale, ebird=ebird_common
                        )
                        await self._save_translation_to_cache(result["taxa_id"], locale, ebird_common, db=db)
            except Exception as e:
                log.warning("Failed to lookup eBird common name", error=str(e))

        # 4. Save Success to Cache
        await self._save_to_cache(result, db=db, replace_negative_name=query_name)
        owner_override = await self._preserve_owner_override_on_resolved(result, owner_named=owner_named, db=db)
        if owner_override:
            result["common_name"] = owner_override
        return result

    async def _preserve_owner_override_on_resolved(
        self,
        result: Dict[str, Any],
        *,
        owner_named: Optional[Dict[str, Any]],
        db: Optional[aiosqlite.Connection] = None,
    ) -> Optional[str]:
        """Keep an owner's rename attached when a provider resolves under a canonical synonym or casing."""
        canonical_sci = str(result.get("scientific_name") or "").strip()
        if not canonical_sci:
            return owner_named["common_name"] if owner_named else None

        async def _apply(conn: aiosqlite.Connection) -> Optional[str]:
            override = (
                str(owner_named["common_name"]).strip() if owner_named and owner_named.get("common_name") else None
            )
            if not override:
                override = await owner_name_for(conn, canonical_sci)
            if not override:
                return None

            await conn.execute(
                "UPDATE taxonomy_cache SET manual_common_name = ?, is_not_found = 0 WHERE LOWER(scientific_name) = LOWER(?)",
                (override, canonical_sci),
            )
            if owner_named:
                placeholder_sci = str(owner_named.get("scientific_name") or "").strip()
                if placeholder_sci and placeholder_sci != canonical_sci:
                    if placeholder_sci.casefold() == canonical_sci.casefold():
                        # Case-only duplicate placeholder: drop it so only the canonical row remains.
                        await conn.execute(
                            """DELETE FROM taxonomy_cache
                               WHERE scientific_name = ? AND common_name IS NULL AND taxa_id IS NULL""",
                            (placeholder_sci,),
                        )
                    else:
                        # Synonym placeholder (e.g. Corvus monedula -> Coloeus monedula): populate
                        # taxon and provider fields so future lookups hit cache and stay linked.
                        await conn.execute(
                            """UPDATE taxonomy_cache
                               SET common_name = COALESCE(?, common_name),
                                   taxa_id = COALESCE(?, taxa_id),
                                   thumbnail_url = COALESCE(thumbnail_url, ?),
                                   manual_common_name = ?,
                                   is_not_found = 0,
                                   last_updated = ?
                               WHERE LOWER(scientific_name) = LOWER(?)""",
                            (
                                result.get("common_name"),
                                result.get("taxa_id"),
                                result.get("thumbnail_url"),
                                override,
                                datetime.now(),
                                placeholder_sci,
                            ),
                        )
            return override

        if db is not None:
            return await _apply(db)
        async with get_db() as conn:
            override = await _apply(conn)
            if override:
                await conn.commit()
            return override

    async def _get_from_cache(self, name: str, db: Optional[aiosqlite.Connection] = None) -> Optional[Dict]:
        """Check the local taxonomy_cache table."""
        try:
            if db:
                return await self._query_cache(db, name)
            else:
                async with get_db() as db:
                    return await self._query_cache(db, name)
        except Exception as e:
            log.warning("Taxonomy cache lookup failed", error=str(e))
        return None

    async def _query_cache(self, db: aiosqlite.Connection, name: str) -> Optional[Dict]:
        async with db.execute(
            """SELECT scientific_name, COALESCE(manual_common_name, common_name), taxa_id,
                      is_not_found, thumbnail_url, last_updated,
                      manual_common_name IS NOT NULL AND common_name IS NULL AND taxa_id IS NULL
               FROM taxonomy_cache
               WHERE LOWER(scientific_name) = LOWER(?)
                  OR LOWER(common_name) = LOWER(?)
                  OR LOWER(manual_common_name) = LOWER(?)
               ORDER BY is_not_found ASC, last_updated DESC
               LIMIT 1""",
            (name, name, name),
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                if bool(row[3]) and _negative_entry_expired(row[5]):
                    # Report a miss so the caller looks the species up again.
                    return None
                found = {
                    "scientific_name": row[0],
                    "common_name": row[1],
                    "taxa_id": row[2],
                    "is_not_found": bool(row[3]),
                    "thumbnail_url": row[4],
                }
                if row[6]:
                    found["provider_lookup_due"] = _negative_entry_expired(row[5])
                return found
        return None

    async def cached_taxa_ids(self, db: aiosqlite.Connection, names: Collection[str]) -> dict[str, int]:
        """The taxon `_query_cache` finds for each name, read for all of them together.

        Names with no cached taxon are left out. A name may be a scientific, common or owner's name.
        """
        folded = {name: sqlite_lower(name) for name in names}
        wanted = sorted(set(folded.values()))
        best: dict[str, int | None] = {}
        for offset in range(0, len(wanted), NAMES_PER_READ):
            chunk = wanted[offset : offset + NAMES_PER_READ]
            marks = ",".join("?" * len(chunk))
            async with db.execute(
                f"""SELECT LOWER(scientific_name), LOWER(common_name), LOWER(manual_common_name),
                          taxa_id, is_not_found, last_updated
                   FROM taxonomy_cache
                   WHERE LOWER(scientific_name) IN ({marks})
                      OR LOWER(common_name) IN ({marks})
                      OR LOWER(manual_common_name) IN ({marks})
                   ORDER BY is_not_found ASC, last_updated DESC""",
                chunk * 3,
            ) as cursor:
                in_chunk = set(chunk)
                async for *row_names, taxa_id, is_not_found, last_updated in cursor:
                    expired = bool(is_not_found) and _negative_entry_expired(last_updated)
                    for name in in_chunk.intersection(row_names):
                        best.setdefault(name, None if expired else taxa_id)
        return {name: int(taxon) for name, key in folded.items() if (taxon := best.get(key))}

    async def _save_to_cache(
        self,
        data: Dict,
        db: Optional[aiosqlite.Connection] = None,
        replace_negative_name: Optional[str] = None,
    ):
        """Save a lookup result to the local cache."""
        if db:
            if replace_negative_name:
                await self._delete_negative_cache_match(db, replace_negative_name)
            await self._insert_cache(db, data)
        else:
            async with get_db() as db:
                if replace_negative_name:
                    await self._delete_negative_cache_match(db, replace_negative_name)
                await self._insert_cache(db, data)
                await db.commit()

    async def _delete_negative_cache_match(self, db: aiosqlite.Connection, name: str) -> None:
        """Remove an obsolete negative row before storing a successful alias lookup."""
        await db.execute(
            """DELETE FROM taxonomy_cache
               WHERE is_not_found = 1
                 AND (LOWER(scientific_name) = LOWER(?) OR LOWER(common_name) = LOWER(?))""",
            (name, name),
        )

    async def _insert_cache(self, db: aiosqlite.Connection, data: Dict):
        await db.execute(
            """INSERT INTO taxonomy_cache
               (scientific_name, common_name, taxa_id, is_not_found, thumbnail_url, last_updated) 
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(scientific_name) DO UPDATE SET
                   common_name = COALESCE(excluded.common_name, taxonomy_cache.common_name),
                   -- A lookup may correct an id, but a failed one may never take an
                   -- identity away: features key on the id a row carries, and nulling
                   -- it turns an offered species into an empty filter (#301).
                   taxa_id = COALESCE(excluded.taxa_id, taxonomy_cache.taxa_id),
                   is_not_found = CASE
                       -- Nor may it hide the name an owner gave a bird (#1326).
                       WHEN (taxonomy_cache.taxa_id IS NOT NULL OR taxonomy_cache.manual_common_name IS NOT NULL)
                           AND excluded.taxa_id IS NULL
                           THEN taxonomy_cache.is_not_found
                       ELSE excluded.is_not_found
                   END,
                   thumbnail_url = COALESCE(excluded.thumbnail_url, taxonomy_cache.thumbnail_url),
                   last_updated = excluded.last_updated""",
            (
                data["scientific_name"],
                data["common_name"],
                data.get("taxa_id"),
                1 if data.get("is_not_found") else 0,
                data.get("thumbnail_url"),
                datetime.now(),
            ),
        )

    async def _lookup_inaturalist(self, name: str) -> Optional[Dict]:
        """Query the iNaturalist API.

        Returns the taxon, or None when iNaturalist answered and holds no match.
        Raises :class:`TaxonomyLookupUnavailable` when the request itself failed,
        because "we could not ask" says nothing about whether the taxon exists.
        """
        try:
            params = {"q": name, "per_page": _LOOKUP_PAGE_SIZE, "locale": "en"}

            client = await self._get_client()
            resp = await client.get(self.API_URL, params=params)
            resp.raise_for_status()
            data = resp.json()

            if not isinstance(data, dict):
                raise ValueError("iNaturalist response is not an object")

            total_results = data.get("total_results")
            if not isinstance(total_results, int) or isinstance(total_results, bool):
                raise ValueError("iNaturalist response has an invalid total_results value")
            if total_results == 0:
                return None

            results = data.get("results")
            if not isinstance(results, list) or not results or not isinstance(results[0], dict):
                raise ValueError("iNaturalist response has no usable result")

            taxon = _matching_taxon(results, name)
            if taxon is None:
                # The provider answered and holds nothing it agrees is this
                # name. Saying so leaves the model's own label standing, which
                # is the honest outcome; taking the top hit instead recorded a
                # Goldcrest as a Ruby-crowned Kinglet.
                log.info(
                    "iNaturalist returned no result matching the name asked for",
                    query=name,
                    candidates=len(results),
                )
                return None

            scientific_name = taxon.get("name")
            taxa_id = taxon.get("id")
            if not isinstance(scientific_name, str) or not scientific_name.strip():
                raise ValueError("iNaturalist result has no scientific name")
            if not isinstance(taxa_id, int) or isinstance(taxa_id, bool):
                raise ValueError("iNaturalist result has no numeric taxon id")

            common_name = taxon.get("preferred_common_name")
            if not isinstance(common_name, str):
                common_name = None
            photo = taxon.get("default_photo")
            photo = photo if isinstance(photo, dict) else {}
            thumbnail_url = photo.get("square_url")
            if not isinstance(thumbnail_url, str):
                thumbnail_url = None

            return {
                "scientific_name": scientific_name,
                "common_name": common_name,
                "taxa_id": taxa_id,
                "thumbnail_url": thumbnail_url,
            }
        except Exception as e:
            log.warning("iNaturalist lookup failed", query=name, error=str(e))
            raise TaxonomyLookupUnavailable(str(e)) from e

    async def get_canonical_english_name(
        self, taxa_id: int, db: Optional[aiosqlite.Connection] = None, *, owner_name: bool = True
    ) -> Optional[str]:
        """Return the canonical English common name from taxonomy_cache for a taxa_id.

        This is the authoritative English name stored at classification/taxonomy time,
        used to normalize display when the detection row may have been stored with a
        non-English common_name (e.g. after a language switch). `owner_name=False` leaves
        the owner's rename out, for showing what a species is called without it.
        """
        if not taxa_id:
            return None
        try:
            if db:
                return await self._query_canonical_english(db, taxa_id, owner_name=owner_name)
            async with get_db() as conn:
                return await self._query_canonical_english(conn, taxa_id, owner_name=owner_name)
        except Exception as e:
            log.warning("Canonical English name lookup failed", taxa_id=taxa_id, error=str(e))
        return None

    async def _query_canonical_english(
        self, db: aiosqlite.Connection, taxa_id: int, *, owner_name: bool
    ) -> Optional[str]:
        async with db.execute(
            """SELECT COALESCE(CASE WHEN ? THEN manual_common_name END, common_name)
               FROM taxonomy_cache WHERE taxa_id = ? AND is_not_found = 0 LIMIT 1""",
            (owner_name, taxa_id),
        ) as cursor:
            row = await cursor.fetchone()
        return row[0] if row and row[0] else None

    async def get_common_name_override(
        self, scientific_name: str, db: aiosqlite.Connection
    ) -> Dict[str, Optional[str]]:
        """Return provider, manual, and effective names for a species, cached yet or not.

        The owner's name may have been given under another spelling of the scientific name.
        """
        async with db.execute(
            """SELECT scientific_name, common_name, manual_common_name
               FROM taxonomy_cache
               WHERE LOWER(scientific_name) = LOWER(?) AND is_not_found = 0
               LIMIT 1""",
            (scientific_name,),
        ) as cursor:
            row = await cursor.fetchone()
        stored_name, provider_name, manual_name = row if row else (scientific_name, None, None)
        manual_name = manual_name or await owner_name_for(db, scientific_name)
        return {
            "scientific_name": stored_name,
            "provider_common_name": provider_name,
            "manual_common_name": manual_name,
            "effective_common_name": manual_name or provider_name,
        }

    async def set_common_name_override(
        self,
        scientific_name: str,
        common_name: str,
        db: aiosqlite.Connection,
        *,
        catalogue_names: Optional[Iterable[str]] = None,
        mirror_to_catalogue: bool = True,
    ) -> Dict[str, Optional[str]]:
        """Set a manual name without replacing provider-owned taxonomy data.

        A bird only ever heard, or only reported nearby, has no cached row, so naming one keeps a
        row with nothing but the name in it. Without a time of its own, that row still lets the
        first provider lookup describe the bird.
        """
        for name in await cached_names_of_species(db, scientific_name, catalogue_names=catalogue_names):
            cursor = await db.execute(
                """UPDATE taxonomy_cache SET manual_common_name = ?, is_not_found = 0
                   WHERE LOWER(scientific_name) = LOWER(?)""",
                (common_name, name),
            )
            stored = cursor.rowcount > 0
            await cursor.close()
            if not stored:
                await db.execute(
                    """INSERT INTO taxonomy_cache (scientific_name, manual_common_name, is_not_found, last_updated)
                       VALUES (?, ?, 0, NULL)""",
                    (name, common_name),
                )
        if mirror_to_catalogue:
            await self.mirror_override_to_catalogue(scientific_name, common_name)
        return await self.get_common_name_override(scientific_name, db)

    async def clear_common_name_override(
        self,
        scientific_name: str,
        db: aiosqlite.Connection,
        *,
        catalogue_names: Optional[Iterable[str]] = None,
        mirror_to_catalogue: bool = True,
    ) -> Dict[str, Optional[str]]:
        """Clear a manual name and expose the provider value again.

        A row that held nothing else goes with it, so the species is as unknown as it was before.
        """
        for name in await cached_names_of_species(db, scientific_name, catalogue_names=catalogue_names):
            await db.execute(
                """DELETE FROM taxonomy_cache
                   WHERE LOWER(scientific_name) = LOWER(?) AND manual_common_name IS NOT NULL
                     AND common_name IS NULL AND taxa_id IS NULL AND thumbnail_url IS NULL""",
                (name,),
            )
            await db.execute(
                "UPDATE taxonomy_cache SET manual_common_name = NULL WHERE LOWER(scientific_name) = LOWER(?)",
                (name,),
            )
        if mirror_to_catalogue:
            await self.mirror_override_to_catalogue(scientific_name, None)
        return await self.get_common_name_override(scientific_name, db)

    async def mirror_override_to_catalogue(self, scientific_name: str, common_name: Optional[str]) -> None:
        await self._mirror_override_to_catalogue(scientific_name, common_name)

    async def _mirror_override_to_catalogue(self, scientific_name: str, common_name: Optional[str]) -> None:
        """Record the rename in the catalogue, against the species it names.

        The catalogue is the store of record: it keys on the species rather
        than on a spelling of it, and it survives a taxon being renamed
        upstream. The detection-database copy above is kept because the
        pre-3.0 name-recovery readers still consult it.

        Never fatal. A rename the owner made is already saved by the time this
        runs, and a catalogue that cannot take it is a naming gap rather than a
        lost decision.
        """
        import asyncio

        from app.services.species_catalog_overrides import clear_catalogue_override, write_catalogue_override
        from app.services.species_catalog_resolver import species_catalog_resolver

        try:
            species_id, _ = await asyncio.to_thread(species_catalog_resolver.resolve_scientific_name, scientific_name)
            if species_id is None:
                return
            if common_name:
                await asyncio.to_thread(write_catalogue_override, species_id, common_name)
            else:
                await asyncio.to_thread(clear_catalogue_override, species_id)
        except Exception as error:  # pragma: no cover - defensive
            log.debug("Owner rename not mirrored to the catalogue", name=scientific_name, error=str(error))

    async def get_localized_common_name(
        self, taxa_id: int, lang: str, db: Optional[aiosqlite.Connection] = None, *, owner_name: bool = True
    ) -> Optional[str]:
        """
        Get the localized common name for a species.
        Checks cache first, then pings iNaturalist.

        The owner's rename stands in every language, so it comes first. English is the exception:
        screens read it through `get_canonical_english_name`, and the eBird export asks here for
        the provider's own English name, which eBird can match.
        """
        if not taxa_id:
            return None

        # 1. Check Cache
        cached = await self._get_translation_from_cache(taxa_id, lang, db=db, owner_name=owner_name and lang != "en")
        if cached:
            return cached

        # 2. Never wait on the network while the caller holds a pooled connection.
        # The pool has five, the provider timeout is ten seconds, and one uncached
        # species stalled everything else needing the database (#392). Answer with
        # what is cached, which is nothing, and fill the cache off the request so
        # the next render has the name.
        if pooled_connection_held():
            self._schedule_background_fill(taxa_id, lang)
            return None

        # 3. Lookup from iNaturalist
        log.info("Localized taxonomy lookup (iNaturalist)", taxa_id=taxa_id, lang=lang)
        result = await self._lookup_localized_inaturalist(taxa_id, lang)

        if result:
            # 4. Save to Cache
            await self._save_translation_to_cache(taxa_id, lang, result, db=db)
            return result

        return None

    def _schedule_background_fill(self, taxa_id: int, lang: str) -> None:
        """Fetch and cache one name off the request, once per name at a time."""
        key = (taxa_id, lang)
        existing = self._background_fills.get(key)
        if existing is not None and not existing.done():
            return

        async def fill() -> None:
            try:
                result = await self._lookup_localized_inaturalist(taxa_id, lang)
                if result:
                    await self._save_translation_to_cache(taxa_id, lang, result)
            except Exception as error:  # pragma: no cover - the request already answered
                log.warning("Background name fill failed", taxa_id=taxa_id, lang=lang, error=str(error))
            finally:
                self._background_fills.pop(key, None)

        self._background_fills[key] = asyncio.create_task(fill())

    async def wait_for_background_fills(self) -> None:
        """Let every scheduled fill finish. Tests and shutdown use this."""
        pending = [task for task in self._background_fills.values() if not task.done()]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    async def _get_translation_from_cache(
        self, taxa_id: int, lang: str, db: Optional[aiosqlite.Connection] = None, *, owner_name: bool = False
    ) -> Optional[str]:
        """Check for the owner's rename when asked to, then the taxonomy_translations table."""
        try:
            if db:
                return await self._query_translation_cache(db, taxa_id, lang, owner_name=owner_name)
            else:
                async with get_db() as db:
                    return await self._query_translation_cache(db, taxa_id, lang, owner_name=owner_name)
        except Exception as e:
            log.warning("Taxonomy translation cache lookup failed", error=str(e))
        return None

    async def _query_translation_cache(
        self, db: aiosqlite.Connection, taxa_id: int, lang: str, *, owner_name: bool = False
    ) -> Optional[str]:
        if owner_name:
            async with db.execute(
                """SELECT manual_common_name FROM taxonomy_cache
                   WHERE taxa_id = ? AND manual_common_name IS NOT NULL AND is_not_found = 0 LIMIT 1""",
                (taxa_id,),
            ) as cursor:
                row = await cursor.fetchone()
            if row and row[0]:
                return row[0]
        async with db.execute(
            "SELECT common_name FROM taxonomy_translations WHERE taxa_id = ? AND language_code = ?", (taxa_id, lang)
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                return row[0]
        return None

    async def _save_translation_to_cache(
        self, taxa_id: int, lang: str, common_name: str, db: Optional[aiosqlite.Connection] = None
    ):
        """Save a translation to the local cache."""
        if db:
            await self._insert_translation_cache(db, taxa_id, lang, common_name)
            await db.commit()
        else:
            async with get_db() as db:
                await self._insert_translation_cache(db, taxa_id, lang, common_name)
                await db.commit()

    async def _insert_translation_cache(self, db: aiosqlite.Connection, taxa_id: int, lang: str, common_name: str):
        await db.execute(
            """INSERT OR REPLACE INTO taxonomy_translations 
               (taxa_id, language_code, common_name) 
               VALUES (?, ?, ?)""",
            (taxa_id, lang, common_name),
        )

    async def _lookup_localized_inaturalist(self, taxa_id: int, lang: str) -> Optional[str]:
        """Query the iNaturalist API for a specific taxon and locale."""
        try:
            url = f"{self.API_URL}/{taxa_id}"
            params = {"locale": lang}

            client = await self._get_client()
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()

            if data.get("total_results", 0) > 0:
                taxon = data["results"][0]
                # iNaturalist returns preferred_common_name for the requested locale
                return taxon.get("preferred_common_name")
        except Exception as e:
            log.warning("Localized iNaturalist lookup failed", taxa_id=taxa_id, lang=lang, error=str(e))

        return None

    async def close(self):
        if self._client:
            await self._client.aclose()
            self._client = None


taxonomy_service = TaxonomyService()
