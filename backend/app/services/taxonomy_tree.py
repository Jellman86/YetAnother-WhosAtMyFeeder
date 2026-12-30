"""A taxon's place in the classification, read from the species catalogue.

Every catalogue taxon points at the next higher one, so a lineage is a walk up
`parent_species_id` and a branch is the taxa that point at one parent. Birds take
genus, family and order from IOC and the ranks above Aves from Catalogue of Life;
`source` on each taxon says which. It is a ranked classification as those sources
publish it, not an evolutionary tree: nothing here has dates or branch lengths,
and a taxon with no recorded parent is shown as the gap it is.

Never raises into a read path: an absent or unreadable catalogue yields nothing.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Iterable, Literal, Mapping, Optional

import structlog

from app.services.higher_taxon_names import (
    higher_taxon_all_names,
    higher_taxon_name,
    is_placeholder_vernacular,
    load_higher_taxon_names,
)
from app.services.species_names import DEFAULT_LANGUAGE, normalize_language, vernacular_case
from app.utils.search_text import match_strength, normalize_search_text

log = structlog.get_logger()

#: The ranks a lineage normally shows. Intermediate ranks a source records (Catalogue of Life
#: puts subphylum, infraphylum, parvphylum and megaclass between Chordata and Aves) are kept and
#: returned, flagged so a view can collapse them.
PRINCIPAL_RANKS = ("kingdom", "phylum", "class", "order", "family", "genus", "species")

#: The ranks a person searches by: a species and the groups it is named in. Ranks above order
#: would match nearly everything seen here.
SEARCHABLE_RANKS = ("species", "genus", "family", "order")

#: A guard against a cycle in the parent links: no real lineage is this deep.
_MAX_DEPTH = 40


@dataclass(frozen=True)
class Taxon:
    taxon_id: int
    rank: str
    scientific_name: str
    name: Optional[str]
    source: Optional[str]
    principal: bool
    parent_id: Optional[int] = None
    species_count: Optional[int] = None
    #: Species beneath this taxon (or this species itself) with a detection here, and how many detections.
    seen_species: Optional[int] = None
    seen_count: Optional[int] = None
    #: The accepted concept's authority and year exactly as the source publishes it; None when unrecorded.
    authorship: Optional[str] = None


@dataclass(frozen=True)
class OtherName:
    language: str
    name: str
    preferred: bool


@dataclass(frozen=True)
class OtherNames:
    """A taxon's common names outside the reader's language, preferred first within each language."""

    names: tuple[OtherName, ...]
    #: Languages among all of them, so a reader knows how many a bounded list stands for.
    languages: int
    truncated: bool


@dataclass(frozen=True)
class NamedTaxon:
    """A taxon with every name a reader might search it by."""

    taxon_id: int
    rank: str
    scientific_name: str
    #: The reader's language, else English, as a lineage names it.
    name: Optional[str]
    #: The reader's language, English, the owner's own name and the scientific name.
    names: tuple[str, ...]


MatchKind = Literal["common", "scientific", "synonym"]


@dataclass(frozen=True)
class TaxonSearchHit:
    """One taxon matched by a family-tree search, with the name that matched."""

    taxon: Taxon
    matched_name: str
    matched_kind: MatchKind


@dataclass(frozen=True)
class TaxonSearchResult:
    hits: tuple[TaxonSearchHit, ...]
    truncated: bool


def _display_name(name: Optional[str], scientific_name: str) -> Optional[str]:
    """A common name as a reader should see it.

    SpeciesNet labels unresolved higher ranks as "<name> species", "<name> order", or
    "<name> family", which are placeholders rather than vernacular names.
    """
    if not name:
        return None
    cleaned = name.strip()
    if not cleaned or is_placeholder_vernacular(cleaned, scientific_name):
        return None
    return cleaned


def _with_seen(taxon: "Taxon", seen: Optional[dict[int, tuple[int, int]]]) -> "Taxon":
    if seen is None:
        return taxon
    species, count = seen.get(taxon.taxon_id, (0, 0))
    return replace(taxon, seen_species=species, seen_count=count)


def _taxon(
    row: sqlite3.Row,
    names: Mapping[int, str],
    concepts: Mapping[int, tuple[str, str, Optional[str]]],
    counts: Mapping[int, int],
) -> "Taxon":
    taxon_id = int(row["species_id"])
    scientific_name, source, authorship = concepts.get(taxon_id, ("", None, None))
    return Taxon(
        taxon_id=taxon_id,
        rank=str(row["rank"]),
        scientific_name=scientific_name,
        name=_display_name(names.get(taxon_id), scientific_name),
        source=source,
        principal=str(row["rank"]) in PRINCIPAL_RANKS,
        parent_id=row["parent_species_id"],
        species_count=counts.get(taxon_id),
        authorship=authorship,
    )


class TaxonomyTree:
    def __init__(self, path: Optional[Path] = None) -> None:
        self._path = path

    def _connect(self) -> Optional[sqlite3.Connection]:
        path = self._path
        if path is None:
            from app.services.species_catalog_store import default_catalog_path

            path = default_catalog_path()
        try:
            connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        except sqlite3.Error as error:
            log.debug("Species catalogue unavailable for the taxonomy", error=str(error))
            return None
        connection.row_factory = sqlite3.Row
        return connection

    @staticmethod
    def _ranks_map(connection: sqlite3.Connection, ids: list[int]) -> dict[int, str]:
        if not ids:
            return {}
        placeholders = ",".join("?" * len(ids))
        return {
            int(row["species_id"]): str(row["rank"])
            for row in connection.execute(
                f"SELECT species_id, rank FROM species WHERE species_id IN ({placeholders})", ids
            )
        }

    @classmethod
    def _names(
        cls,
        connection: sqlite3.Connection,
        ids: list[int],
        language: str,
        *,
        concepts: Optional[Mapping[int, tuple[str, str, Optional[str]]]] = None,
        ranks: Optional[Mapping[int, str]] = None,
    ) -> dict[int, str]:
        if not ids:
            return {}
        resolved_concepts = concepts if concepts is not None else cls._concepts(connection, ids)
        resolved_ranks = ranks if ranks is not None else cls._ranks_map(connection, ids)
        placeholders = ",".join("?" * len(ids))
        found: dict[int, dict[str, str]] = {}
        for row in connection.execute(
            f"SELECT species_id, language_tag, name, provider FROM species_names"
            f" WHERE species_id IN ({placeholders}) AND language_tag IN (?, ?)"
            " ORDER BY preferred DESC,"
            " CASE provider"
            "   WHEN 'ioc-world-bird-list-master' THEN 0"
            "   WHEN 'ioc-world-bird-list' THEN 1"
            "   WHEN 'yawamf-higher-taxa' THEN 2"
            "   WHEN 'google-speciesnet' THEN 9"
            "   ELSE 5"
            " END, id",
            [*ids, language, DEFAULT_LANGUAGE],
        ):
            taxon_id = int(row["species_id"])
            scientific = resolved_concepts.get(taxon_id, ("", "", None))[0]
            # SpeciesNet names its taxa in lowercase; other sources' casing is their own.
            raw = vernacular_case(str(row["name"])) if row["provider"] == "google-speciesnet" else str(row["name"])
            cleaned = _display_name(raw, scientific)
            if not cleaned:
                continue
            found.setdefault(taxon_id, {}).setdefault(str(row["language_tag"]), cleaned)
        for row in connection.execute(
            f"SELECT species_id, language_tag, name FROM species_name_overrides WHERE species_id IN ({placeholders})",
            ids,
        ):
            tag = str(row["language_tag"] or "")
            if tag in ("", language):
                cleaned = str(row["name"] or "").strip()
                if cleaned:
                    found.setdefault(int(row["species_id"]), {})["override"] = cleaned

        result: dict[int, str] = {}
        for taxon_id in ids:
            names = found.get(taxon_id, {})
            rank = resolved_ranks.get(taxon_id, "")
            scientific = resolved_concepts.get(taxon_id, ("", "", None))[0]
            chosen = (
                names.get("override")
                or names.get(language)
                or higher_taxon_name(rank, scientific, language)
                or names.get(DEFAULT_LANGUAGE)
                or higher_taxon_name(rank, scientific, DEFAULT_LANGUAGE)
            )
            if chosen:
                result[taxon_id] = chosen
        return result

    @classmethod
    def _searchable_names(
        cls,
        connection: sqlite3.Connection,
        ids: list[int],
        language: str,
        *,
        concepts: Optional[Mapping[int, tuple[str, str, Optional[str]]]] = None,
        ranks: Optional[Mapping[int, str]] = None,
    ) -> dict[int, list[str]]:
        """Every vernacular name a reader may type for each taxon: their language's, English and the owner's own."""
        if not ids:
            return {}
        resolved_concepts = concepts if concepts is not None else cls._concepts(connection, ids)
        resolved_ranks = ranks if ranks is not None else cls._ranks_map(connection, ids)
        placeholders = ",".join("?" * len(ids))
        found: dict[int, list[str]] = {}
        for row in connection.execute(
            f"SELECT species_id, name, provider FROM species_names"
            f" WHERE species_id IN ({placeholders}) AND language_tag IN (?, ?)",
            [*ids, language, DEFAULT_LANGUAGE],
        ):
            taxon_id = int(row["species_id"])
            scientific = resolved_concepts.get(taxon_id, ("", "", None))[0]
            raw = vernacular_case(str(row["name"])) if row["provider"] == "google-speciesnet" else str(row["name"])
            cleaned = _display_name(raw, scientific)
            if cleaned:
                found.setdefault(taxon_id, []).append(cleaned)
        for row in connection.execute(
            f"SELECT species_id, language_tag, name FROM species_name_overrides WHERE species_id IN ({placeholders})",
            ids,
        ):
            if str(row["language_tag"] or "") in ("", language):
                cleaned = str(row["name"] or "").strip()
                if cleaned:
                    found.setdefault(int(row["species_id"]), []).append(cleaned)
        for taxon_id in ids:
            rank = resolved_ranks.get(taxon_id, "")
            scientific = resolved_concepts.get(taxon_id, ("", "", None))[0]
            for tag in (language, DEFAULT_LANGUAGE):
                curated = higher_taxon_name(rank, scientific, tag)
                if curated:
                    found.setdefault(taxon_id, []).append(curated)
        return found

    @staticmethod
    def _concepts(connection: sqlite3.Connection, ids: list[int]) -> dict[int, tuple[str, str, Optional[str]]]:
        """Each taxon's accepted concept: its scientific name, provider and authorship.

        The authorship is the one stored for that name, taken from another concept of the same
        name when the leading one has none, because an authority belongs to a name. It is used as
        the source wrote it, parentheses and all; nothing here adds or removes them.
        """
        if not ids:
            return {}
        placeholders = ",".join("?" * len(ids))
        concepts: dict[int, tuple[str, str, Optional[str]]] = {}
        authorities: dict[tuple[int, str], str] = {}
        # IOC first where a taxon carries several concepts: it owns bird naming.
        for row in connection.execute(
            f"SELECT species_id, scientific_name, provider, authorship FROM species_concepts"
            f" WHERE species_id IN ({placeholders})"
            " ORDER BY species_id, CASE provider WHEN 'ioc-world-bird-list' THEN 0 ELSE 1 END,"
            " CASE status WHEN 'accepted' THEN 0 ELSE 1 END, provider",
            ids,
        ):
            taxon_id, scientific = int(row["species_id"]), str(row["scientific_name"])
            concepts.setdefault(taxon_id, (scientific, str(row["provider"]), None))
            authority = " ".join(str(row["authorship"] or "").split())
            if authority:
                authorities.setdefault((taxon_id, scientific.casefold()), authority)
        return {
            taxon_id: (scientific, provider, authorities.get((taxon_id, scientific.casefold())))
            for taxon_id, (scientific, provider, _none) in concepts.items()
        }

    @staticmethod
    def _chains(connection: sqlite3.Connection, taxon_ids: Iterable[int]) -> dict[int, list[int]]:
        """Each taxon and every taxon above it, nearest first, sharing one parent lookup across them."""
        parents: dict[int, Optional[int]] = {}

        def parent_of(taxon_id: int) -> Optional[int]:
            if taxon_id not in parents:
                row = connection.execute(
                    "SELECT parent_species_id FROM species WHERE species_id = ?", (taxon_id,)
                ).fetchone()
                parents[taxon_id] = row[0] if row else None
            return parents[taxon_id]

        chains: dict[int, list[int]] = {}
        for start in taxon_ids:
            chain: list[int] = []
            current: Optional[int] = int(start)
            while current is not None and current not in chain and len(chain) < _MAX_DEPTH:
                chain.append(current)
                current = parent_of(current)
            chains[int(start)] = chain
        return chains

    @classmethod
    def _seen_by_taxon(cls, connection: sqlite3.Connection, counts: Mapping[int, int]) -> dict[int, tuple[int, int]]:
        """Roll detection counts up the classification: each taxon gets its species seen and their detections.

        Walks up from each taxon seen here, a few dozen at most, rather than down from every taxon.
        Coarser-than-species identifications contribute to `seen_count` without inflating `seen_species`.
        """
        seen = {int(species_id): int(count) for species_id, count in counts.items() if count > 0}
        if not seen:
            return {}
        ranks = cls._ranks_map(connection, list(seen))
        rolled: dict[int, list[int]] = {}
        for species_id, chain in cls._chains(connection, seen).items():
            is_species = ranks.get(species_id) == "species"
            for taxon_id in chain:
                entry = rolled.setdefault(taxon_id, [0, 0])
                if is_species:
                    entry[0] += 1
                entry[1] += seen[species_id]
        return {taxon_id: (species, total) for taxon_id, (species, total) in rolled.items()}

    @staticmethod
    def _species_beneath(connection: sqlite3.Connection, taxon_id: int) -> int:
        """Species at or below a taxon: a species counts itself."""
        return int(
            connection.execute(
                "WITH RECURSIVE below(id, rank, depth) AS ("
                "  SELECT species_id, rank, 0 FROM species WHERE species_id = ?"
                "  UNION ALL SELECT s.species_id, s.rank, below.depth + 1 FROM species s"
                "  JOIN below ON s.parent_species_id = below.id WHERE below.depth < ?"
                ") SELECT COUNT(*) FROM below WHERE rank = 'species'",
                (taxon_id, _MAX_DEPTH),
            ).fetchone()[0]
        )

    def seen_by_taxon(self, counts: Mapping[int, int]) -> dict[int, tuple[int, int]]:
        connection = self._connect()
        if connection is None:
            return {}
        try:
            return self._seen_by_taxon(connection, counts)
        except sqlite3.Error as error:
            log.debug("Species catalogue unreadable for the taxonomy", error=str(error))
            return {}
        finally:
            connection.close()

    def seen_taxa(
        self, seen_ids: Iterable[int], *, language: Optional[str] = None, ranks: tuple[str, ...] = SEARCHABLE_RANKS
    ) -> list[NamedTaxon]:
        """The taxa of the given ranks at or above any species seen here, each with every name it answers to."""
        connection = self._connect()
        if connection is None:
            return []
        tag = normalize_language(language)
        try:
            chains = self._chains(connection, seen_ids)
            above = sorted({taxon_id for chain in chains.values() for taxon_id in chain})
            ranked: dict[int, str] = {}
            for start in range(0, len(above), 500):
                batch = above[start : start + 500]
                for row in connection.execute(
                    f"SELECT species_id, rank FROM species WHERE species_id IN ({','.join('?' * len(batch))})", batch
                ):
                    if str(row["rank"]) in ranks:
                        ranked[int(row["species_id"])] = str(row["rank"])
            ids = sorted(ranked)
            concepts = self._concepts(connection, ids)
            display = self._names(connection, ids, tag, concepts=concepts, ranks=ranked)
            searchable = self._searchable_names(connection, ids, tag, concepts=concepts, ranks=ranked)
        except sqlite3.Error as error:
            log.debug("Species catalogue unreadable for the taxonomy", error=str(error))
            return []
        finally:
            connection.close()
        taxa: list[NamedTaxon] = []
        for taxon_id in ids:
            scientific_name = concepts.get(taxon_id, ("", "", None))[0]
            if not scientific_name:
                continue
            name = _display_name(display.get(taxon_id), scientific_name)
            spoken = [_display_name(value, scientific_name) for value in searchable.get(taxon_id, [])]
            names = tuple(dict.fromkeys(value for value in [name, *spoken, scientific_name] if value))
            taxa.append(NamedTaxon(taxon_id, ranked[taxon_id], scientific_name, name, names))
        return taxa

    def members_beneath(self, taxon_id: int, candidates: Iterable[int]) -> set[int]:
        """The candidates that are the taxon or sit anywhere beneath it."""
        if not 0 < taxon_id < 2**63:
            return set()
        connection = self._connect()
        if connection is None:
            return set()
        try:
            if connection.execute("SELECT 1 FROM species WHERE species_id = ?", (taxon_id,)).fetchone() is None:
                return set()
            chains = self._chains(connection, candidates)
        except sqlite3.Error as error:
            log.debug("Species catalogue unreadable for the taxonomy", error=str(error))
            return set()
        finally:
            connection.close()
        return {species_id for species_id, chain in chains.items() if int(taxon_id) in chain}

    def ranks(self, taxon_ids: Iterable[int]) -> dict[int, str]:
        """The rank of each taxon the catalogue holds; an id it does not hold is left out."""
        ids = sorted({int(taxon_id) for taxon_id in taxon_ids if 0 < int(taxon_id) < 2**63})
        if not ids:
            return {}
        connection = self._connect()
        if connection is None:
            return {}
        try:
            found: dict[int, str] = {}
            for start in range(0, len(ids), 500):
                batch = ids[start : start + 500]
                for row in connection.execute(
                    f"SELECT species_id, rank FROM species WHERE species_id IN ({','.join('?' * len(batch))})", batch
                ):
                    found[int(row["species_id"])] = str(row["rank"])
            return found
        except sqlite3.Error as error:
            log.debug("Species catalogue unreadable for the taxonomy", error=str(error))
            return {}
        finally:
            connection.close()

    def display_names(
        self, taxon_ids: Iterable[int], *, language: Optional[str] = None
    ) -> dict[int, tuple[str, Optional[str]]]:
        """Each taxon's scientific name and common name in the reader's language, as a lineage names it."""
        ids = sorted({int(taxon_id) for taxon_id in taxon_ids if 0 < int(taxon_id) < 2**63})
        if not ids:
            return {}
        connection = self._connect()
        if connection is None:
            return {}
        try:
            concepts = self._concepts(connection, ids)
            names = self._names(connection, ids, normalize_language(language), concepts=concepts)
        except sqlite3.Error as error:
            log.debug("Species catalogue unreadable for the taxonomy", error=str(error))
            return {}
        finally:
            connection.close()
        return {
            taxon_id: (scientific, _display_name(names.get(taxon_id), scientific))
            for taxon_id, (scientific, _provider, _authorship) in concepts.items()
        }

    def members_by_taxon(self, species_ids: Iterable[int]) -> dict[int, list[int]]:
        """For every taxon at or above the given species, which of them sit beneath it.

        Walks up from each species, a few hundred at most, rather than down from every taxon.
        """
        connection = self._connect()
        if connection is None:
            return {}
        try:
            chains = self._chains(connection, species_ids)
        except sqlite3.Error as error:
            log.debug("Species catalogue unreadable for the taxonomy", error=str(error))
            return {}
        finally:
            connection.close()
        members: dict[int, list[int]] = {}
        for species_id, chain in chains.items():
            for taxon_id in chain:
                members.setdefault(taxon_id, []).append(species_id)
        return members

    def other_names(self, taxon_id: int, *, language: Optional[str] = None, limit: int = 40) -> Optional[OtherNames]:
        """A taxon's common names in the catalogue's other languages. None when the catalogue lacks the taxon.

        The reader's own language is left out: its name is already the one they read. Repeats
        that differ only in case are one name; within a language the preferred name leads.
        """
        if not 0 < taxon_id < 2**63:
            return None
        connection = self._connect()
        if connection is None:
            return None
        tag = normalize_language(language)
        try:
            rank_row = connection.execute("SELECT rank FROM species WHERE species_id = ?", (taxon_id,)).fetchone()
            if rank_row is None:
                return None
            rank = str(rank_row["rank"])
            rows = connection.execute(
                "SELECT language_tag, name, preferred, provider FROM species_names"
                " WHERE species_id = ? AND language_tag != ? ORDER BY language_tag, preferred DESC, name, id",
                (taxon_id, tag),
            ).fetchall()
            scientific = self._concepts(connection, [taxon_id]).get(taxon_id, ("", "", None))[0]
        except sqlite3.Error as error:
            log.debug("Species catalogue unreadable for the taxonomy", error=str(error))
            return None
        finally:
            connection.close()
        names: list[OtherName] = []
        seen: set[tuple[str, str]] = set()
        for row in rows:
            raw = vernacular_case(str(row["name"])) if row["provider"] == "google-speciesnet" else str(row["name"])
            name = _display_name(raw.strip(), scientific)
            if not name:
                continue
            key = (str(row["language_tag"]), name.casefold())
            if key in seen:
                continue
            seen.add(key)
            names.append(OtherName(language=key[0], name=name, preferred=bool(row["preferred"])))
        for lang, curated in sorted(higher_taxon_all_names(rank, scientific).items()):
            if lang == tag:
                continue
            key = (lang, curated.casefold())
            if key in seen:
                continue
            seen.add(key)
            names.append(OtherName(language=lang, name=curated, preferred=True))
        names.sort(key=lambda entry: (entry.language, not entry.preferred, entry.name))
        bound = max(1, int(limit))
        return OtherNames(
            names=tuple(names[:bound]),
            languages=len({name.language for name in names}),
            truncated=len(names) > bound,
        )

    def lineage(
        self, taxon_id: int, *, language: Optional[str] = None, seen: Optional[Mapping[int, int]] = None
    ) -> list[Taxon]:
        """The taxon and every taxon above it, from the root down. Empty when the catalogue lacks it."""
        connection = self._connect()
        if connection is None:
            return []
        tag = normalize_language(language)
        try:
            chain: list[sqlite3.Row] = []
            walked: set[int] = set()
            current: Optional[int] = int(taxon_id)
            while current is not None and current not in walked and len(chain) < _MAX_DEPTH:
                row = connection.execute(
                    "SELECT species_id, rank, parent_species_id FROM species WHERE species_id = ?", (current,)
                ).fetchone()
                if row is None:
                    break
                walked.add(current)
                chain.append(row)
                current = row["parent_species_id"]
            ids = [int(row["species_id"]) for row in chain]
            ranks = {int(row["species_id"]): str(row["rank"]) for row in chain}
            concepts = self._concepts(connection, ids)
            names = self._names(connection, ids, tag, concepts=concepts, ranks=ranks)
            counts = {taxon: self._species_beneath(connection, taxon) for taxon in ids}
            rolled = self._seen_by_taxon(connection, seen) if seen is not None else None
        except sqlite3.Error as error:
            log.debug("Species catalogue unreadable for the taxonomy", error=str(error))
            return []
        finally:
            connection.close()
        return [_with_seen(_taxon(row, names, concepts, counts), rolled) for row in reversed(chain)]

    def children(
        self,
        taxon_id: int,
        *,
        language: Optional[str] = None,
        limit: int = 500,
        seen: Optional[Mapping[int, int]] = None,
    ) -> list[Taxon]:
        """The taxa directly beneath one, in the source's order, each with how many species it holds."""
        connection = self._connect()
        if connection is None:
            return []
        tag = normalize_language(language)
        try:
            rows = connection.execute(
                "SELECT species_id, rank, parent_species_id FROM species WHERE parent_species_id = ?"
                " ORDER BY sequence IS NULL, sequence, species_id LIMIT ?",
                (int(taxon_id), max(1, min(int(limit), 5000))),
            ).fetchall()
            ids = [int(row["species_id"]) for row in rows]
            ranks = {int(row["species_id"]): str(row["rank"]) for row in rows}
            counts = {child: self._species_beneath(connection, child) for child in ids}
            concepts = self._concepts(connection, ids)
            names = self._names(connection, ids, tag, concepts=concepts, ranks=ranks)
            rolled = self._seen_by_taxon(connection, seen) if seen is not None else None
        except sqlite3.Error as error:
            log.debug("Species catalogue unreadable for the taxonomy", error=str(error))
            return []
        finally:
            connection.close()
        return [_with_seen(_taxon(row, names, concepts, counts), rolled) for row in rows]

    def resolve_taxon(
        self,
        scientific_name: str,
        *,
        rank: str,
        kingdom: Optional[str] = None,
    ) -> Optional[int]:
        """Resolve an accepted taxon at an explicit rank, optionally disambiguated by kingdom.

        Fails closed on ambiguity: a cross-kingdom homonym (such as bird genus Prunella vs plant
        genus Prunella) returns None unless `kingdom` narrows it to one taxon.
        """
        cleaned_name = str(scientific_name or "").strip()
        cleaned_rank = str(rank or "").strip().lower()
        if not cleaned_name or not cleaned_rank:
            return None
        connection = self._connect()
        if connection is None:
            return None
        try:
            candidates = {
                int(row["species_id"])
                for row in connection.execute(
                    "SELECT DISTINCT s.species_id FROM species s"
                    " JOIN species_concepts c ON c.species_id = s.species_id"
                    " WHERE LOWER(s.rank) = ? AND s.status = 'accepted'"
                    " AND c.scientific_name = ? COLLATE NOCASE",
                    (cleaned_rank, cleaned_name),
                )
            }
            if not candidates:
                candidates = {
                    int(row["species_id"])
                    for row in connection.execute(
                        "SELECT DISTINCT s.species_id FROM species s"
                        " JOIN species_aliases a ON a.species_id = s.species_id"
                        " WHERE LOWER(s.rank) = ? AND s.status = 'accepted'"
                        " AND a.resolution = 'resolved' AND a.alias = ? COLLATE NOCASE",
                        (cleaned_rank, cleaned_name),
                    )
                }
            if not candidates:
                return None
            if len(candidates) == 1 and not kingdom:
                return next(iter(candidates))
            if kingdom:
                wanted_kingdom = kingdom.strip().casefold()
                chains = self._chains(connection, candidates)
                all_ids = sorted({tid for chain in chains.values() for tid in chain})
                ranks_map = self._ranks_map(connection, all_ids)
                concepts = self._concepts(connection, all_ids)
                matched: list[int] = []
                for candidate_id in sorted(candidates):
                    chain = chains.get(candidate_id, [])
                    root_kingdom = next(
                        (
                            concepts.get(tid, ("", "", None))[0].casefold()
                            for tid in chain
                            if ranks_map.get(tid) == "kingdom"
                        ),
                        None,
                    )
                    if root_kingdom == wanted_kingdom:
                        matched.append(candidate_id)
                if len(matched) == 1:
                    return matched[0]
                return None
            return None
        except sqlite3.Error as error:
            log.debug("Species catalogue unreadable for taxon lookup", error=str(error))
            return None
        finally:
            connection.close()

    def search(
        self,
        query: str,
        *,
        language: Optional[str] = None,
        root_id: Optional[int] = None,
        limit: int = 20,
        seen: Optional[Mapping[int, int]] = None,
    ) -> TaxonSearchResult:
        """Find taxa by common name (reader's language or English), scientific name, or synonym.

        Common and scientific queries for the same organism always land on the same `taxon_id`.
        When `root_id` is given, only taxa at or beneath `root_id` are returned.
        """
        needle = normalize_search_text(query)
        if not needle:
            return TaxonSearchResult(hits=(), truncated=False)
        connection = self._connect()
        if connection is None:
            return TaxonSearchResult(hits=(), truncated=False)
        tag = normalize_language(language)
        bound = max(1, min(int(limit), 50))
        kind_priority: dict[MatchKind, int] = {"common": 0, "scientific": 1, "synonym": 2}
        # taxon_id -> (strength, kind_priority, matched_name, matched_kind)
        best: dict[int, tuple[int, int, str, MatchKind]] = {}

        def record(taxon_id: int, text: str, kind: MatchKind) -> None:
            strength = match_strength(needle, text)
            if strength is None:
                return
            candidate = (strength, kind_priority[kind], text, kind)
            existing = best.get(taxon_id)
            if existing is None or candidate[:2] < existing[:2]:
                best[taxon_id] = candidate

        try:
            sci_by_id: dict[int, str] = {}
            higher_by_rank_sci: dict[tuple[str, str], list[int]] = {}
            for row in connection.execute(
                "SELECT s.species_id, s.rank, c.scientific_name FROM species s"
                " JOIN species_concepts c ON c.species_id = s.species_id"
                " WHERE s.status = 'accepted'"
            ):
                taxon_id = int(row["species_id"])
                rank = str(row["rank"])
                scientific = str(row["scientific_name"])
                sci_by_id.setdefault(taxon_id, scientific)
                if rank != "species":
                    higher_by_rank_sci.setdefault((rank.lower(), scientific.casefold()), []).append(taxon_id)
                record(taxon_id, scientific, "scientific")

            for row in connection.execute(
                "SELECT a.species_id, a.alias FROM species_aliases a"
                " JOIN species s ON s.species_id = a.species_id"
                " WHERE a.resolution = 'resolved' AND a.species_id IS NOT NULL AND s.status = 'accepted'"
            ):
                record(int(row["species_id"]), str(row["alias"]), "synonym")

            for row in connection.execute(
                "SELECT n.species_id, n.name, n.provider FROM species_names n"
                " JOIN species s ON s.species_id = n.species_id"
                " WHERE n.language_tag IN (?, ?) AND s.status = 'accepted'",
                (tag, DEFAULT_LANGUAGE),
            ):
                taxon_id = int(row["species_id"])
                scientific = sci_by_id.get(taxon_id, "")
                raw = vernacular_case(str(row["name"])) if row["provider"] == "google-speciesnet" else str(row["name"])
                cleaned = _display_name(raw, scientific)
                if cleaned:
                    record(taxon_id, cleaned, "common")

            for row in connection.execute(
                "SELECT o.species_id, o.name FROM species_name_overrides o"
                " JOIN species s ON s.species_id = o.species_id"
                " WHERE o.language_tag IN ('', ?) AND s.status = 'accepted'",
                (tag,),
            ):
                cleaned = str(row["name"] or "").strip()
                if cleaned:
                    record(int(row["species_id"]), cleaned, "common")

            # Curated higher-rank vernacular names (so localized orders/families are searchable even on
            # catalogues built before a seed refresh).
            for rank, entries in load_higher_taxon_names().items():
                for scientific, locales in entries.items():
                    taxon_ids = higher_by_rank_sci.get((rank, scientific.casefold()))
                    if not taxon_ids:
                        continue
                    for lang in (tag, DEFAULT_LANGUAGE):
                        curated = locales.get(lang)
                        if curated:
                            for taxon_id in taxon_ids:
                                record(taxon_id, curated, "common")

            if not best:
                return TaxonSearchResult(hits=(), truncated=False)

            candidate_ids = sorted(best)
            if root_id is not None:
                chains = self._chains(connection, candidate_ids)
                candidate_ids = [tid for tid in candidate_ids if int(root_id) in chains.get(tid, ())]
                if not candidate_ids:
                    return TaxonSearchResult(hits=(), truncated=False)

            rolled = self._seen_by_taxon(connection, seen) if seen is not None else None

            # Fetch row metadata for candidates in batches.
            rows_by_id: dict[int, sqlite3.Row] = {}
            for start in range(0, len(candidate_ids), 500):
                batch = candidate_ids[start : start + 500]
                for row in connection.execute(
                    f"SELECT species_id, rank, parent_species_id FROM species"
                    f" WHERE species_id IN ({','.join('?' * len(batch))})",
                    batch,
                ):
                    rows_by_id[int(row["species_id"])] = row

            scored: list[tuple[int, int, int, str, int]] = []
            for taxon_id in candidate_ids:
                if taxon_id not in rows_by_id:
                    continue
                strength, _kp, matched_name, _mk = best[taxon_id]
                seen_count = rolled.get(taxon_id, (0, 0))[1] if rolled is not None else 0
                scored.append((strength, 0 if seen_count > 0 else 1, -seen_count, matched_name.casefold(), taxon_id))

            scored.sort()
            truncated = len(scored) > bound
            chosen_ids = [entry[4] for entry in scored[:bound]]
            ranks = {tid: str(rows_by_id[tid]["rank"]) for tid in chosen_ids}
            concepts = self._concepts(connection, chosen_ids)
            names = self._names(connection, chosen_ids, tag, concepts=concepts, ranks=ranks)
            counts = {tid: self._species_beneath(connection, tid) for tid in chosen_ids}
            hits = tuple(
                TaxonSearchHit(
                    taxon=_with_seen(_taxon(rows_by_id[tid], names, concepts, counts), rolled),
                    matched_name=best[tid][2],
                    matched_kind=best[tid][3],
                )
                for tid in chosen_ids
            )
            return TaxonSearchResult(hits=hits, truncated=truncated)
        except sqlite3.Error as error:
            log.debug("Species catalogue unreadable for taxonomy search", error=str(error))
            return TaxonSearchResult(hits=(), truncated=False)
        finally:
            connection.close()


taxonomy_tree = TaxonomyTree()
