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
import threading
from collections import OrderedDict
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
from app.utils.search_text import match_strength_normalized, normalize_search_text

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

#: Bounded per-(catalogue, language) search index entries kept in memory.
_SEARCH_CACHE_MAX = 3

_MATCH_KIND_PRIORITY: dict[str, int] = {"common": 0, "scientific": 1, "synonym": 2}


@dataclass(frozen=True)
class _SearchIndex:
    """Normalized in-memory search index for one (catalogue snapshot, language)."""

    #: (normalized_text, taxon_id, kind_priority, display_text, matched_kind)
    entries: tuple[tuple[str, int, int, str, MatchKind], ...]
    parent_by_id: dict[int, Optional[int]]
    rank_by_id: dict[int, str]
    accepted_ids: frozenset[int]
    species_count_by_id: dict[int, int]


def _catalog_version_token(path: Path) -> Optional[tuple[object, ...]]:
    """Cheap snapshot token that changes whenever the SQLite catalogue is written or replaced.

    Combines OS stat metadata with SQLite's 4-byte file-change counter (header bytes 24..28) and,
    when WAL mode is active, the WAL file's metadata and head/tail checksum bytes. This detects
    both rollback-journal commits (including same-length in-place UPDATEs within the same mtime
    tick) and WAL-mode commits across connections without opening a full scan.
    """
    try:
        st = path.stat()
    except OSError:
        return None
    change_counter = b""
    try:
        with path.open("rb") as handle:
            handle.seek(24)
            change_counter = handle.read(4)
    except OSError:
        return None
    wal_sig: Optional[tuple[object, ...]] = None
    wal_path = Path(f"{path}-wal")
    try:
        wst = wal_path.stat()
        wal_head = b""
        wal_tail = b""
        if wst.st_size > 0:
            with wal_path.open("rb") as wal_handle:
                wal_head = wal_handle.read(32)
                if wst.st_size > 32:
                    wal_handle.seek(max(0, wst.st_size - 24))
                    wal_tail = wal_handle.read(24)
        wal_sig = (wst.st_ino, wst.st_size, wst.st_mtime_ns, wal_head, wal_tail)
    except OSError:
        wal_sig = None
    return (st.st_ino, st.st_size, st.st_mtime_ns, change_counter, wal_sig)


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
    _search_cache: OrderedDict[tuple[Path, str], tuple[tuple[object, ...], _SearchIndex]] = OrderedDict()
    _search_cache_lock = threading.Lock()

    def __init__(self, path: Optional[Path] = None) -> None:
        self._path = path

    def _resolved_path(self) -> Path:
        if self._path is not None:
            return self._path.resolve()
        from app.services.species_catalog_store import default_catalog_path

        return default_catalog_path().resolve()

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

    def available(self) -> bool:
        """Whether the catalogue can be read at all, so an empty answer is never mistaken for an empty history."""
        connection = self._connect()
        if connection is None:
            return False
        try:
            connection.execute("SELECT 1 FROM species LIMIT 1").fetchone()
        except sqlite3.Error as error:
            log.debug("Species catalogue unreadable for the taxonomy", error=str(error))
            return False
        finally:
            connection.close()
        return True

    @staticmethod
    def _in_tree_order(rows: Iterable[sqlite3.Row]) -> list[sqlite3.Row]:
        """Parents before their children, siblings in the source's order. A taxon whose parent is not here is a root."""
        by_id = {int(row["species_id"]): row for row in rows}
        beneath: dict[Optional[int], list[sqlite3.Row]] = {}
        for taxon_id, row in by_id.items():
            parent = row["parent_species_id"]
            beneath.setdefault(parent if parent in by_id and parent != taxon_id else None, []).append(row)
        for siblings in beneath.values():
            siblings.sort(key=lambda row: (row["sequence"] is None, row["sequence"] or 0, int(row["species_id"])))
        ordered: list[sqlite3.Row] = []
        waiting = list(reversed(beneath.get(None, [])))
        while waiting:
            row = waiting.pop()
            ordered.append(row)
            waiting.extend(reversed(beneath.get(int(row["species_id"]), [])))
        return ordered

    @staticmethod
    def _species_counts(connection: sqlite3.Connection, taxon_ids: Iterable[int]) -> dict[int, int]:
        """Species at or beneath each taxon, from one pass over the catalogue rather than one walk per taxon."""
        wanted = set(taxon_ids)
        parents: dict[int, Optional[int]] = {}
        species: list[int] = []
        for row in connection.execute("SELECT species_id, rank, parent_species_id FROM species"):
            parents[int(row["species_id"])] = row["parent_species_id"]
            if row["rank"] == "species":
                species.append(int(row["species_id"]))
        counts = dict.fromkeys(wanted, 0)
        for species_id in species:
            current: Optional[int] = species_id
            for _step in range(_MAX_DEPTH):
                if current is None:
                    break
                if current in wanted:
                    counts[current] += 1
                current = parents.get(current)
        return counts

    def describe(self, taxon_ids: Iterable[int], *, language: Optional[str] = None) -> list[Taxon]:
        """Each taxon as a lineage states it, parents before children and siblings in the source's order."""
        ids = sorted({int(taxon_id) for taxon_id in taxon_ids if 0 < int(taxon_id) < 2**63})
        if not ids:
            return []
        connection = self._connect()
        if connection is None:
            return []
        tag = normalize_language(language)
        try:
            rows: list[sqlite3.Row] = []
            concepts: dict[int, tuple[str, str, Optional[str]]] = {}
            names: dict[int, str] = {}
            for start in range(0, len(ids), 500):
                batch = ids[start : start + 500]
                found = connection.execute(
                    "SELECT species_id, rank, parent_species_id, sequence FROM species"
                    f" WHERE species_id IN ({','.join('?' * len(batch))})",
                    batch,
                ).fetchall()
                rows.extend(found)
                held = [int(row["species_id"]) for row in found]
                ranks = {int(row["species_id"]): str(row["rank"]) for row in found}
                concepts.update(self._concepts(connection, held))
                names.update(self._names(connection, held, tag, concepts=concepts, ranks=ranks))
            counts = self._species_counts(connection, [int(row["species_id"]) for row in rows])
        except sqlite3.Error as error:
            log.debug("Species catalogue unreadable for the taxonomy", error=str(error))
            return []
        finally:
            connection.close()
        return [_taxon(row, names, concepts, counts) for row in self._in_tree_order(rows)]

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

    def beneath(self, taxon_id: int, *, language: Optional[str] = None, limit: int = 1000) -> Optional[list[Taxon]]:
        """Every taxon beneath one, parents before children, or None when there are more than `limit`.

        A group cut short would look like one with fewer species, so a large one is refused instead.
        """
        connection = self._connect()
        if connection is None:
            return []
        try:
            ids = [
                int(row["id"])
                for row in connection.execute(
                    "WITH RECURSIVE below(id, depth) AS ("
                    "  SELECT species_id, 1 FROM species WHERE parent_species_id = ?"
                    "  UNION ALL SELECT s.species_id, below.depth + 1 FROM species s"
                    "  JOIN below ON s.parent_species_id = below.id WHERE below.depth < ?"
                    ") SELECT id FROM below LIMIT ?",
                    (int(taxon_id), _MAX_DEPTH, limit + 1),
                )
            ]
        except sqlite3.Error as error:
            log.debug("Species catalogue unreadable for the taxonomy", error=str(error))
            return []
        finally:
            connection.close()
        return None if len(ids) > limit else self.describe(ids, language=language)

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

    @staticmethod
    def _build_search_index(connection: sqlite3.Connection, language: str) -> _SearchIndex:
        """Build a normalized in-memory search index and parent/count maps for one catalogue language."""
        parent_by_id: dict[int, Optional[int]] = {}
        rank_by_id: dict[int, str] = {}
        accepted_set: set[int] = set()
        for row in connection.execute("SELECT species_id, rank, status, parent_species_id FROM species"):
            tid = int(row["species_id"])
            rank = str(row["rank"])
            parent = row["parent_species_id"]
            parent_by_id[tid] = int(parent) if parent is not None else None
            rank_by_id[tid] = rank
            if str(row["status"]) == "accepted":
                accepted_set.add(tid)

        species_count_by_id: dict[int, int] = {}
        for tid, rank in rank_by_id.items():
            if rank != "species":
                continue
            cur: Optional[int] = tid
            visited: set[int] = set()
            while cur is not None and cur not in visited and len(visited) < _MAX_DEPTH:
                visited.add(cur)
                species_count_by_id[cur] = species_count_by_id.get(cur, 0) + 1
                cur = parent_by_id.get(cur)

        entries: list[tuple[str, int, int, str, MatchKind]] = []
        seen_keys: set[tuple[int, str, int]] = set()

        def add_entry(taxon_id: int, text: str, kind: MatchKind) -> None:
            norm = normalize_search_text(text)
            if not norm:
                return
            kp = _MATCH_KIND_PRIORITY[kind]
            key = (taxon_id, norm, kp)
            if key in seen_keys:
                return
            seen_keys.add(key)
            entries.append((norm, taxon_id, kp, text, kind))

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
            add_entry(taxon_id, scientific, "scientific")

        for row in connection.execute(
            "SELECT a.species_id, a.alias FROM species_aliases a"
            " JOIN species s ON s.species_id = a.species_id"
            " WHERE a.resolution = 'resolved' AND a.species_id IS NOT NULL AND s.status = 'accepted'"
        ):
            add_entry(int(row["species_id"]), str(row["alias"]), "synonym")

        for row in connection.execute(
            "SELECT n.species_id, n.name, n.provider FROM species_names n"
            " JOIN species s ON s.species_id = n.species_id"
            " WHERE n.language_tag IN (?, ?) AND s.status = 'accepted'",
            (language, DEFAULT_LANGUAGE),
        ):
            taxon_id = int(row["species_id"])
            scientific = sci_by_id.get(taxon_id, "")
            raw = vernacular_case(str(row["name"])) if row["provider"] == "google-speciesnet" else str(row["name"])
            cleaned = _display_name(raw, scientific)
            if cleaned:
                add_entry(taxon_id, cleaned, "common")

        for row in connection.execute(
            "SELECT o.species_id, o.name FROM species_name_overrides o"
            " JOIN species s ON s.species_id = o.species_id"
            " WHERE o.language_tag IN ('', ?) AND s.status = 'accepted'",
            (language,),
        ):
            cleaned = str(row["name"] or "").strip()
            if cleaned:
                add_entry(int(row["species_id"]), cleaned, "common")

        for rank, taxa in load_higher_taxon_names().items():
            for scientific, locales in taxa.items():
                taxon_ids = higher_by_rank_sci.get((rank, scientific.casefold()))
                if not taxon_ids:
                    continue
                for lang in (language, DEFAULT_LANGUAGE):
                    curated = locales.get(lang)
                    if curated:
                        for taxon_id in taxon_ids:
                            add_entry(taxon_id, curated, "common")

        return _SearchIndex(
            entries=tuple(entries),
            parent_by_id=parent_by_id,
            rank_by_id=rank_by_id,
            accepted_ids=frozenset(accepted_set),
            species_count_by_id=species_count_by_id,
        )

    def _get_search_index(self, language: str) -> tuple[Optional[_SearchIndex], Optional[sqlite3.Connection]]:
        """Return the cached search index for `(catalog_path, language)`, rebuilding on file change."""
        path = self._resolved_path()
        version = _catalog_version_token(path)
        if version is None:
            return None, None
        cache_key = (path, language)
        with self._search_cache_lock:
            cached = self._search_cache.get(cache_key)
            if cached is not None and cached[0] == version:
                self._search_cache.move_to_end(cache_key)
                return cached[1], None

        connection = self._connect()
        if connection is None:
            return None, None
        try:
            index = self._build_search_index(connection, language)
        except BaseException:
            connection.close()
            raise
        with self._search_cache_lock:
            self._search_cache[cache_key] = (version, index)
            self._search_cache.move_to_end(cache_key)
            while len(self._search_cache) > _SEARCH_CACHE_MAX:
                self._search_cache.popitem(last=False)
        return index, connection

    @staticmethod
    def _is_under_root(
        taxon_id: int,
        root_id: int,
        parent_by_id: Mapping[int, Optional[int]],
        memo: dict[int, bool],
    ) -> bool:
        trail: list[int] = []
        current: Optional[int] = taxon_id
        visited: set[int] = set()
        result = False
        while current is not None and current not in visited and len(visited) < _MAX_DEPTH:
            cached = memo.get(current)
            if cached is not None:
                result = cached
                break
            if current == root_id:
                result = True
                break
            visited.add(current)
            trail.append(current)
            current = parent_by_id.get(current)
        for node in trail:
            memo[node] = result
        return result

    @staticmethod
    def _seen_from_index(index: _SearchIndex, counts: Mapping[int, int]) -> dict[int, tuple[int, int]]:
        """Roll detection counts up the classification in memory using the cached parent/rank maps."""
        rolled: dict[int, list[int]] = {}
        for raw_id, raw_count in counts.items():
            count = int(raw_count)
            if count <= 0:
                continue
            taxon_id = int(raw_id)
            is_species = index.rank_by_id.get(taxon_id) == "species"
            current: Optional[int] = taxon_id
            visited: set[int] = set()
            while current is not None and current not in visited and len(visited) < _MAX_DEPTH:
                visited.add(current)
                entry = rolled.setdefault(current, [0, 0])
                if is_species:
                    entry[0] += 1
                entry[1] += count
                current = index.parent_by_id.get(current)
        return {tid: (species, total) for tid, (species, total) in rolled.items()}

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
        tag = normalize_language(language)
        bound = max(1, min(int(limit), 50))
        connection: Optional[sqlite3.Connection] = None
        try:
            index, connection = self._get_search_index(tag)
            if index is None:
                return TaxonSearchResult(hits=(), truncated=False)

            # taxon_id -> (strength, kind_priority, matched_name, matched_kind)
            best: dict[int, tuple[int, int, str, MatchKind]] = {}
            for norm, taxon_id, kp, text, kind in index.entries:
                if needle not in norm:
                    continue
                strength = match_strength_normalized(needle, norm)
                if strength is None:
                    continue
                existing = best.get(taxon_id)
                if existing is None or (strength, kp) < (existing[0], existing[1]):
                    best[taxon_id] = (strength, kp, text, kind)

            if not best:
                return TaxonSearchResult(hits=(), truncated=False)

            candidate_ids = sorted(best)
            if root_id is not None:
                target_root = int(root_id)
                memo: dict[int, bool] = {}
                candidate_ids = [
                    tid for tid in candidate_ids if self._is_under_root(tid, target_root, index.parent_by_id, memo)
                ]
                if not candidate_ids:
                    return TaxonSearchResult(hits=(), truncated=False)

            rolled = self._seen_from_index(index, seen) if seen is not None else None

            scored: list[tuple[int, int, int, str, int]] = []
            for taxon_id in candidate_ids:
                if taxon_id not in index.accepted_ids:
                    continue
                strength, _kp, matched_name, _mk = best[taxon_id]
                seen_count = rolled.get(taxon_id, (0, 0))[1] if rolled is not None else 0
                scored.append((strength, 0 if seen_count > 0 else 1, -seen_count, matched_name.casefold(), taxon_id))

            scored.sort()
            truncated = len(scored) > bound
            chosen_ids = [entry[4] for entry in scored[:bound]]
            if not chosen_ids:
                return TaxonSearchResult(hits=(), truncated=False)

            if connection is None:
                connection = self._connect()
                if connection is None:
                    return TaxonSearchResult(hits=(), truncated=False)

            ranks = {tid: index.rank_by_id[tid] for tid in chosen_ids}
            concepts = self._concepts(connection, chosen_ids)
            names = self._names(connection, chosen_ids, tag, concepts=concepts, ranks=ranks)
            hits = []
            for tid in chosen_ids:
                scientific_name, source, authorship = concepts.get(tid, ("", None, None))
                rank = ranks[tid]
                taxon = Taxon(
                    taxon_id=tid,
                    rank=rank,
                    scientific_name=scientific_name,
                    name=_display_name(names.get(tid), scientific_name),
                    source=source,
                    principal=rank in PRINCIPAL_RANKS,
                    parent_id=index.parent_by_id.get(tid),
                    species_count=index.species_count_by_id.get(tid, 0),
                    authorship=authorship,
                )
                hits.append(
                    TaxonSearchHit(
                        taxon=_with_seen(taxon, rolled),
                        matched_name=best[tid][2],
                        matched_kind=best[tid][3],
                    )
                )
            return TaxonSearchResult(hits=tuple(hits), truncated=truncated)
        except sqlite3.Error as error:
            log.debug("Species catalogue unreadable for taxonomy search", error=str(error))
            return TaxonSearchResult(hits=(), truncated=False)
        finally:
            if connection is not None:
                connection.close()


taxonomy_tree = TaxonomyTree()
