"""Persistence operations for species taxonomy, search, and information caches."""

from datetime import datetime
from collections.abc import Sequence
import unicodedata

import aiosqlite

from app.utils.species_aliases import looks_like_scientific_name, parse_species_alias_label


def fold_species_search_text(value: str | None) -> str:
    """Normalize and casefold text for Unicode-aware species search."""
    if not value:
        return ""
    return unicodedata.normalize("NFC", value).casefold()


# The picker can rank from the covering index alone. Require the index because older
# statistics can otherwise send the ranking back to the hidden-flag index (#1188).
MOST_DETECTED_LABELS_SQL = """
    SELECT display_name FROM detections INDEXED BY idx_detections_visible_species_time
    WHERE is_hidden = 0 AND held_for_review = 0 AND TRIM(COALESCE(display_name, '')) != ''
    GROUP BY display_name
    ORDER BY COUNT(*) DESC, MAX(detection_time) DESC
"""


class SpeciesRepository:
    """Own SQL used by the species HTTP surface."""

    def __init__(self, db: aiosqlite.Connection) -> None:
        self.db = db
        self._folded_translations_cache: dict[str, set[tuple[int, str]]] | None = None

    async def resolve_exact_species(self, name: str, model_labels: list[str]) -> str | None:
        """Accept a complete known name, rejecting partial and ambiguous common names."""
        key = name.strip().casefold()
        async with self.db.execute(
            """SELECT scientific_name, LOWER(scientific_name)=LOWER(?) FROM taxonomy_cache
               WHERE LOWER(scientific_name)=LOWER(?) OR LOWER(common_name)=LOWER(?)
                  OR LOWER(manual_common_name)=LOWER(?)
               UNION SELECT COALESCE(NULLIF(scientific_name,''), category_name),
                            LOWER(scientific_name)=LOWER(?) FROM detections
               WHERE LOWER(scientific_name)=LOWER(?) OR LOWER(common_name)=LOWER(?)
                  OR LOWER(category_name)=LOWER(?) OR LOWER(display_name)=LOWER(?)
               UNION SELECT tc.scientific_name, 0 FROM taxonomy_translations tt
               JOIN taxonomy_cache tc ON tc.taxa_id=tt.taxa_id WHERE LOWER(tt.common_name)=LOWER(?)""",
            (name.strip(),) * 10,
        ) as cursor:
            rows = await cursor.fetchall()
        matches = {str(row[0]).strip().casefold(): str(row[0]).strip() for row in rows if row[0]}
        scientific_matches = {str(row[0]).strip().casefold(): str(row[0]).strip() for row in rows if row[0] and row[1]}
        bare_labels: dict[str, str] = {}
        for label in model_labels:
            scientific, common = parse_species_alias_label(label)
            if scientific and key in {label.strip().casefold(), scientific.casefold(), (common or "").casefold()}:
                matches[scientific.casefold()] = scientific
                if scientific.casefold() == key:
                    scientific_matches[scientific.casefold()] = scientific
            elif label.strip().casefold() == key:
                bare_labels[key] = label.strip()
                if looks_like_scientific_name(label):
                    scientific_matches[key] = label.strip()
        # The selected scientific identity remains exact even if another species
        # happens to use that text as a common name.
        if scientific_matches:
            return next(iter(scientific_matches.values())) if len(scientific_matches) == 1 else None
        if not matches:
            matches = bare_labels
        return next(iter(matches.values())) if len(matches) == 1 else None

    async def taxa_ids_for_scientific_names(self, names: Sequence[str]) -> dict[str, int]:
        """The taxon id the cache holds for each scientific name, keyed casefolded.

        Only a row a lookup resolved counts: a not-found row keeps the text it was asked for in its
        scientific name column, which names no taxon.
        """
        wanted = sorted({name.strip().casefold() for name in names if name and name.strip()})
        if not wanted:
            return {}
        placeholders = ",".join("?" * len(wanted))
        async with self.db.execute(
            f"""SELECT LOWER(scientific_name), taxa_id FROM taxonomy_cache
                WHERE LOWER(scientific_name) IN ({placeholders})
                  AND taxa_id IS NOT NULL AND COALESCE(is_not_found, 0) = 0""",
            wanted,
        ) as cursor:
            rows = await cursor.fetchall()
        return {str(name).casefold(): int(taxa_id) for name, taxa_id in rows}

    async def translated_common_names(self, taxa_ids: Sequence[int], language: str) -> dict[int, str]:
        """The common name the cache holds for each taxon in `language`, where it holds one."""
        wanted = sorted(set(taxa_ids))
        if not wanted:
            return {}
        placeholders = ",".join("?" * len(wanted))
        async with self.db.execute(
            f"""SELECT taxa_id, common_name FROM taxonomy_translations
                WHERE language_code = ? AND taxa_id IN ({placeholders})""",
            [language, *wanted],
        ) as cursor:
            rows = await cursor.fetchall()
        return {int(taxa_id): str(name) for taxa_id, name in rows if name}

    async def lookup_taxonomy(self, candidate: str, language: str) -> tuple[str | None, str | None, int | None] | None:
        return await self.lookup_taxonomy_for_names([candidate], language)

    async def lookup_taxonomy_for_names(
        self, names: Sequence[str], language: str, *, accept_not_found: bool = True
    ) -> tuple[str | None, str | None, int | None] | None:
        """The species the first resolvable name stands for, named in the reader's language.

        Every name is tried against the cache's own names before any is tried as a translation, so
        a label shaped "Local name (Scientific name)" keeps its scientific identity even when the
        local name means another species in some language. A not-found placeholder is the last
        resort: it records that iNaturalist had no answer, not what the name means. A caller that
        offers the answer as an identity to save passes `accept_not_found=False`, because the
        placeholder's scientific name is only the text that was looked up (#1166).

        A translation never overrules a scientific name the label states itself: "Probmes (Probus
        novus)" stays unresolved rather than becoming the species "Probmes" means in another
        language, even while Probus novus is not cached yet.
        """
        stated_scientific_names = {name.strip().casefold() for name in names if looks_like_scientific_name(name)}
        placeholder = None
        for name in names:
            row = await self._lookup_cached_name(name)
            if row is None:
                continue
            if row[4]:
                placeholder = placeholder or row
                continue
            return await self._name_for_reader(row, language)
        for name in names:
            row = await self._lookup_taxonomy_by_translated_name(name, language)
            if row is None:
                continue
            # Only another part of the same label can veto: "Sikora bogatka" on its own looks like a
            # scientific name but is the Polish common name being translated.
            vetoing_names = stated_scientific_names - {name.strip().casefold()}
            if vetoing_names and str(row[0] or "").strip().casefold() not in vetoing_names:
                continue
            return await self._name_for_reader(row, language)
        if placeholder is not None and accept_not_found:
            return await self._name_for_reader(placeholder, language)
        return None

    async def _lookup_cached_name(self, name: str) -> aiosqlite.Row | None:
        async with self.db.execute(
            """SELECT scientific_name, COALESCE(manual_common_name, common_name), taxa_id,
                      manual_common_name, COALESCE(is_not_found, 0) FROM taxonomy_cache
               WHERE LOWER(scientific_name) = LOWER(?) OR LOWER(common_name) = LOWER(?)
                  OR LOWER(manual_common_name) = LOWER(?)
               ORDER BY COALESCE(is_not_found, 0) ASC LIMIT 1""",
            (name, name, name),
        ) as cursor:
            row = await cursor.fetchone()
        if row is not None or (name.isascii() and "ss" not in name.lower()):
            return row
        target = fold_species_search_text(name)
        if not target:
            return None
        async with self.db.execute(
            """SELECT scientific_name, COALESCE(manual_common_name, common_name), taxa_id,
                      manual_common_name, COALESCE(is_not_found, 0), common_name
               FROM taxonomy_cache
               ORDER BY COALESCE(is_not_found, 0) ASC"""
        ) as cursor:
            for candidate in await cursor.fetchall():
                if any(
                    value and fold_species_search_text(str(value)) == target
                    for value in (candidate[0], candidate[5], candidate[3])
                ):
                    return candidate[:5]
        return None

    async def _name_for_reader(self, row: aiosqlite.Row, language: str) -> tuple[str | None, str | None, int | None]:
        scientific_name, common_name, taxa_id, manual_common_name = row[0], row[1], row[2], row[3]
        if language != "en" and taxa_id and not manual_common_name:
            async with self.db.execute(
                "SELECT common_name FROM taxonomy_translations WHERE taxa_id = ? AND language_code = ?",
                (taxa_id, language),
            ) as cursor:
                translated = await cursor.fetchone()
            if translated and translated[0]:
                common_name = translated[0]
        return scientific_name, common_name, taxa_id

    async def _get_folded_translations_index(self) -> dict[str, set[tuple[int, str]]]:
        if self._folded_translations_cache is not None:
            return self._folded_translations_cache
        index: dict[str, set[tuple[int, str]]] = {}
        async with self.db.execute(
            "SELECT DISTINCT taxa_id, language_code, common_name FROM taxonomy_translations"
        ) as cursor:
            for taxa_id, language_code, common_name in await cursor.fetchall():
                folded = fold_species_search_text(str(common_name)) if common_name else ""
                if folded:
                    index.setdefault(folded, set()).add((taxa_id, language_code))
        self._folded_translations_cache = index
        return index

    async def _lookup_taxonomy_by_translated_name(self, candidate: str, language: str) -> aiosqlite.Row | None:
        """The cached species a stored translated common name ("Большая синица") stands for.

        Labels can keep the name a model or an earlier owner wrote in another language. A name is
        trusted only when it points at one species: in the reader's own language first, then across
        every language. A name two species share is left unresolved rather than guessed.
        """
        cleaned = candidate.strip()
        if not cleaned:
            return None
        # Fast indexed/SQL path covers exact-case and ASCII case-insensitive matches without scanning.
        async with self.db.execute(
            "SELECT DISTINCT taxa_id, language_code FROM taxonomy_translations WHERE LOWER(common_name) = LOWER(?)",
            (cleaned,),
        ) as cursor:
            matches = list(await cursor.fetchall())

        # SQLite LOWER() folds ASCII only; fall back to a per-repository NFC+casefold index when needed.
        if not matches and (not cleaned.isascii() or "ss" in cleaned.lower()):
            target = fold_species_search_text(cleaned)
            if target:
                folded_index = await self._get_folded_translations_index()
                matches = list(folded_index.get(target, ()))

        in_reader_language = {taxa_id for taxa_id, language_code in matches if language_code == language}
        every_language = {taxa_id for taxa_id, _ in matches}
        candidates = in_reader_language or every_language
        if len(candidates) != 1:
            return None
        async with self.db.execute(
            """SELECT scientific_name, COALESCE(manual_common_name, common_name), taxa_id, manual_common_name,
                      COALESCE(is_not_found, 0)
               FROM taxonomy_cache WHERE taxa_id = ? AND COALESCE(is_not_found, 0) = 0 LIMIT 1""",
            (next(iter(candidates)),),
        ) as cursor:
            return await cursor.fetchone()

    async def get_cached_info(self, *, species_name: str, taxa_id: int | None, language: str) -> aiosqlite.Row | None:
        columns = """title, description, extract, thumbnail_url, wikipedia_url, source, source_url,
                     summary_source, summary_source_url, scientific_name, conservation_status, cached_at, taxa_id,
                     identity_checked"""
        if taxa_id:
            cursor = await self.db.execute(
                f"SELECT {columns} FROM species_info_cache WHERE taxa_id = ? AND language = ? ORDER BY cached_at DESC LIMIT 1",
                (taxa_id, language),
            )
        else:
            cursor = await self.db.execute(
                f"SELECT {columns} FROM species_info_cache WHERE species_name = ? AND language = ?",
                (species_name, language),
            )
        try:
            return await cursor.fetchone()
        finally:
            await cursor.close()

    async def save_cached_info(
        self,
        *,
        species_name: str,
        taxa_id: int | None,
        language: str,
        values: dict[str, object],
        cached_at: datetime,
        identity_checked: bool = False,
    ) -> None:
        existing = None
        if taxa_id:
            cursor = await self.db.execute(
                "SELECT id FROM species_info_cache WHERE taxa_id = ? AND language = ? LIMIT 1", (taxa_id, language)
            )
            existing = await cursor.fetchone()
            await cursor.close()

        payload = (
            species_name,
            language,
            values.get("title"),
            taxa_id,
            values.get("description"),
            values.get("extract"),
            values.get("thumbnail_url"),
            values.get("wikipedia_url"),
            values.get("source"),
            values.get("source_url"),
            values.get("summary_source"),
            values.get("summary_source_url"),
            values.get("scientific_name"),
            values.get("conservation_status"),
            cached_at,
            1 if identity_checked else 0,
        )
        if existing:
            cursor = await self.db.execute(
                "SELECT id FROM species_info_cache WHERE species_name = ? AND language = ? LIMIT 1",
                (species_name, language),
            )
            name_row = await cursor.fetchone()
            await cursor.close()
            if name_row and name_row[0] != existing[0]:
                await self.db.execute("DELETE FROM species_info_cache WHERE id = ?", (name_row[0],))
            await self.db.execute(
                """UPDATE species_info_cache SET species_name=?, language=?, title=?, taxa_id=?, description=?,
                   extract=?, thumbnail_url=?, wikipedia_url=?, source=?, source_url=?, summary_source=?,
                   summary_source_url=?, scientific_name=?, conservation_status=?, cached_at=?, identity_checked=?
                   WHERE id=?""",
                (*payload, existing[0]),
            )
        else:
            await self.db.execute(
                """INSERT INTO species_info_cache
                   (species_name, language, title, taxa_id, description, extract, thumbnail_url, wikipedia_url,
                    source, source_url, summary_source, summary_source_url, scientific_name, conservation_status, cached_at,
                    identity_checked)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(species_name, language) DO UPDATE SET language=excluded.language,
                    title=excluded.title, taxa_id=excluded.taxa_id, description=excluded.description,
                    extract=excluded.extract, thumbnail_url=excluded.thumbnail_url,
                    wikipedia_url=excluded.wikipedia_url, source=excluded.source, source_url=excluded.source_url,
                    summary_source=excluded.summary_source, summary_source_url=excluded.summary_source_url,
                    scientific_name=excluded.scientific_name, conservation_status=excluded.conservation_status,
                    cached_at=excluded.cached_at, identity_checked=excluded.identity_checked""",
                payload,
            )
        await self.db.commit()

    async def search_labels(self, query: str, language: str, *, limit: int | None = None) -> list[str]:
        """Search cached, translated, and recorded species labels with full Unicode case folding.

        SQLite's built-in LOWER() and LIKE only fold ASCII, so non-ASCII scripts
        such as Cyrillic or accented Latin must be folded in Python (#1288).
        """
        needle = fold_species_search_text(query.strip())
        if not needle:
            return []
        if limit is not None and limit <= 0:
            return []

        labels: list[str] = []
        seen: set[str] = set()

        def _collect(values: Sequence[object]) -> bool:
            for value in values:
                if not value:
                    continue
                text = str(value)
                if text in seen:
                    continue
                seen.add(text)
                labels.append(text)
                if limit is not None and len(labels) >= limit:
                    return True
            return False

        def _row_matches(values: Sequence[object]) -> bool:
            return any(value and needle in fold_species_search_text(str(value)) for value in values)

        async with self.db.execute(
            "SELECT scientific_name, common_name, manual_common_name FROM taxonomy_cache"
        ) as cursor:
            for scientific_name, common_name, manual_common_name in await cursor.fetchall():
                if _row_matches((scientific_name, common_name, manual_common_name)):
                    if _collect((scientific_name, manual_common_name or common_name)):
                        return labels

        if language != "en":
            async with self.db.execute(
                """SELECT tt.common_name, tc.scientific_name, COALESCE(tc.manual_common_name, tc.common_name)
                   FROM taxonomy_translations tt
                   JOIN taxonomy_cache tc ON tc.taxa_id = tt.taxa_id
                   WHERE tt.language_code = ?""",
                (language,),
            ) as cursor:
                for translated_name, scientific_name, effective_common in await cursor.fetchall():
                    if _row_matches((translated_name,)):
                        if _collect((scientific_name, effective_common)):
                            return labels

        async with self.db.execute(
            """SELECT DISTINCT display_name, category_name, scientific_name, common_name
               FROM detections
               WHERE is_hidden = 0 AND COALESCE(held_for_review, 0) = 0"""
        ) as cursor:
            for row in await cursor.fetchall():
                if _row_matches(row):
                    if _collect(row):
                        return labels

        return labels

    async def most_detected_labels(self) -> list[str]:
        """Every species name this installation has recorded on a visible capture, most captures first.

        Not limited: the caller drops names it will not offer (Unknown bird, blocked species) and
        then takes its page, and an installation records tens of species, not thousands.
        """
        async with self.db.execute(MOST_DETECTED_LABELS_SQL) as cursor:
            return [row[0] for row in await cursor.fetchall()]

    async def clear_cached_info(self, species_name: str, taxa_id: int | None) -> None:
        if taxa_id:
            await self.db.execute(
                "DELETE FROM species_info_cache WHERE species_name = ? OR taxa_id = ?", (species_name, taxa_id)
            )
        else:
            await self.db.execute("DELETE FROM species_info_cache WHERE species_name = ?", (species_name,))
        await self.db.commit()
