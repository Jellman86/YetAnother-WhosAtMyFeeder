"""One rule for which name to show a person for a species.

Species are grouped by catalogue identity, so two names for one bird count as
one bird. The name shown for that group used to be `MAX(display_name)`, which
is whichever name happened to sort last. Correct grouping with an arbitrary
label is half a feature, because the label is the part anyone actually reads.

The rule lives here, once, and is applied at read time. A locale-dependent name
is a rendering rather than a fact about the bird, so nothing here is ever
written back into a detection's identity.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Mapping, Optional

import structlog

log = structlog.get_logger()

DEFAULT_LANGUAGE = "en"


@dataclass(frozen=True)
class CatalogueNames:
    """What the catalogue knows about one species' names.

    `overrides` and `vernacular` are keyed by language tag; the empty tag in
    `overrides` is a rename the owner applied to every language at once.
    """

    overrides: Mapping[str, Optional[str]] = field(default_factory=dict)
    vernacular: Mapping[str, Optional[str]] = field(default_factory=dict)
    scientific: Optional[str] = None


@dataclass(frozen=True)
class SpeciesIdentityNames:
    """The name to show for one species, and its scientific name when the catalogue holds one."""

    display: Optional[str]
    scientific: Optional[str]
    # The catalogue identity the names belong to, when the caller resolved one.
    species_id: Optional[int] = None


@dataclass(frozen=True)
class SpeciesLanguageNames:
    """One species' names as seen from one language, for naming text another source wrote.

    `in_language` is the owner's rename or the catalogue's name in that language,
    and is None when neither exists. `stand_in` is what a reader of that
    language is shown instead: English, else the scientific name. `recorded` is
    every vernacular name the catalogue holds for the species, casefolded, so a
    name from elsewhere can be recognised as this species' name in some language.
    """

    in_language: Optional[str]
    stand_in: Optional[str]
    recorded: frozenset[str] = frozenset()


# Joining words stay lowercase inside a name, as the catalogue's cased names write them.
_JOINING_WORDS = frozenset({"and", "de", "in", "of", "on", "or", "the"})


def vernacular_case(name: str) -> str:
    """A model's all-lowercase common name, cased the way the catalogue's names are.

    SpeciesNet names animals in lowercase ("domestic dog"), while catalogue names are cased
    ("Eurasian Blackbird"). Each word is capitalised except joining words, and a hyphenated word
    only at its start ("White-tailed Deer"). A name with any capital letter is someone's choice
    and is left exactly as written.
    """
    if name != name.lower():
        return name
    words = name.split(" ")
    return " ".join(
        word if index > 0 and word in _JOINING_WORDS else word[:1].upper() + word[1:]
        for index, word in enumerate(words)
    )


def normalize_language(language: Optional[str]) -> str:
    """`  pt-BR ` and `PT` both mean the `pt` names the catalogue holds."""
    tag = str(language or "").strip().lower()
    if not tag:
        return DEFAULT_LANGUAGE
    return tag.split("-", 1)[0].split("_", 1)[0] or DEFAULT_LANGUAGE


def _clean(value: Optional[str]) -> Optional[str]:
    text = str(value or "").strip()
    return text or None


def choose_language_name(names: CatalogueNames, *, language: Optional[str]) -> Optional[str]:
    """The name genuinely held for this language: a rename for it, a rename for every language, then the catalogue's."""
    tag = normalize_language(language)
    for candidate in (names.overrides.get(tag), names.overrides.get(""), names.vernacular.get(tag)):
        cleaned = _clean(candidate)
        if cleaned:
            return cleaned
    return None


def choose_display_name(names: CatalogueNames, *, language: Optional[str]) -> Optional[str]:
    """The name to show, or None to leave the caller's own name alone.

    In order: what the owner renamed it to for this language, what they renamed
    it to for every language, the catalogue's name in this language, the
    catalogue's English name, then the scientific name.

    English is the stand-in because coverage is uneven and measurable: IOC 14.2
    names all 11,276 species in English and 10,210 in Italian, so a species with
    no Italian name is an ordinary case rather than an error.
    """
    in_language = choose_language_name(names, language=language)
    if in_language:
        return in_language
    for candidate in (names.vernacular.get(DEFAULT_LANGUAGE), names.scientific):
        cleaned = _clean(candidate)
        if cleaned:
            return cleaned
    return None


class SpeciesNameLookup:
    """Names for a handful of species, read on demand.

    Deliberately not loaded into memory the way the resolver's mappings are:
    the catalogue holds 98,932 names across nine languages, and a page shows
    one language and a few dozen species. One indexed query per read costs far
    less than holding all of it.

    Never raises into a read path. A catalogue that is absent or unreadable
    yields no names, and the caller keeps whatever name it already had.
    """

    def __init__(self, path: Optional[Path] = None) -> None:
        self._path = path

    def _resolved_path(self) -> Path:
        if self._path is not None:
            return Path(self._path)
        from app.services.species_catalog_store import default_catalog_path

        return default_catalog_path()

    def all_names(self, species_id: int) -> frozenset[str]:
        """Every vernacular name the catalogue records for one species, in every language, casefolded.

        For recognising a name as this species', not for display: an article retitled to another of
        the species' recorded names is still about it. Empty when the catalogue cannot be read.
        """
        try:
            connection = sqlite3.connect(f"file:{self._resolved_path()}?mode=ro", uri=True)
        except sqlite3.Error as error:
            log.debug("Species catalogue unavailable for naming", error=str(error))
            return frozenset()
        try:
            rows = connection.execute("SELECT name FROM species_names WHERE species_id = ?", (int(species_id),))
            return frozenset(str(name).casefold() for (name,) in rows if name)
        except sqlite3.Error as error:
            log.debug("Species catalogue unreadable for naming", error=str(error))
            return frozenset()
        finally:
            connection.close()

    def other_names(self, species_ids: Iterable[int]) -> dict[int, frozenset[str]]:
        """Every name the catalogue records for each species, casefolded, for finding it by any of them.

        Its vernacular names and the owner's renames in every language, its recorded scientific
        synonyms, and the names recorded for another catalogue entry filed under one of those
        synonyms: the garden model knows the jackdaw only as "eurasian jackdaw" under
        `Corvus monedula`, which the bird list records as a synonym of `Coloeus monedula`. A
        synonym recorded for more than one species is skipped, since it names neither for sure.
        This is for finding, never for identity: a stray match shows one more call in a search,
        where a wrong identity would rewrite history.
        One read of the catalogue for the whole set; species it does not hold are left out.
        """
        names_wanted = {int(value) for value in species_ids if value is not None}
        if not names_wanted:
            return {}
        wanted = sorted(names_wanted)
        placeholders = ",".join(["?"] * len(wanted))

        try:
            connection = sqlite3.connect(f"file:{self._resolved_path()}?mode=ro", uri=True)
        except sqlite3.Error as error:
            log.debug("Species catalogue unavailable for naming", error=str(error))
            return {}

        names: dict[int, set[str]] = {}
        try:
            for species_id, name in connection.execute(
                f"SELECT species_id, name FROM species_names WHERE species_id IN ({placeholders})"
                f" UNION ALL SELECT species_id, name FROM species_name_overrides WHERE species_id IN ({placeholders})",
                [*wanted, *wanted],
            ):
                if name and str(name).strip():
                    names.setdefault(int(species_id), set()).add(str(name).strip().casefold())

            synonym_owners: dict[str, set[int]] = {}
            for alias, species_id in connection.execute(
                "SELECT alias, species_id FROM species_aliases WHERE resolution = 'resolved'"
                " AND alias_kind = 'synonym' AND species_id IS NOT NULL AND alias COLLATE NOCASE IN"
                f" (SELECT alias FROM species_aliases WHERE species_id IN ({placeholders}))",
                wanted,
            ):
                synonym_owners.setdefault(str(alias).strip().casefold(), set()).add(int(species_id))
            synonyms = {
                alias: owner
                for alias, owners in synonym_owners.items()
                if alias and len(owners) == 1 and (owner := next(iter(owners))) in names_wanted
            }
            for alias, owner in synonyms.items():
                names.setdefault(owner, set()).add(alias)

            if synonyms:
                aliases = sorted(synonyms)
                for scientific, name in connection.execute(
                    "SELECT c.scientific_name, n.name FROM species_concepts c"
                    " JOIN species_names n ON n.species_id = c.species_id"
                    f" WHERE c.scientific_name COLLATE NOCASE IN ({','.join(['?'] * len(aliases))})",
                    aliases,
                ):
                    owner = synonyms.get(str(scientific).strip().casefold())
                    if owner is not None and name and str(name).strip():
                        names[owner].add(str(name).strip().casefold())
        except sqlite3.Error as error:
            log.debug("Species catalogue unreadable for naming", error=str(error))
            return {}
        finally:
            connection.close()

        return {species_id: frozenset(found) for species_id, found in names.items()}

    def display_names(self, species_ids: Iterable[int], *, language: Optional[str]) -> dict[int, str]:
        return {
            species_id: names.display
            for species_id, names in self.resolve(species_ids, language=language).items()
            if names.display
        }

    def resolve(self, species_ids: Iterable[int], *, language: Optional[str]) -> dict[int, SpeciesIdentityNames]:
        """The display and scientific name of each species the catalogue knows; others are left out."""
        wanted = {int(value) for value in species_ids if value is not None}
        if not wanted:
            return {}

        tag = normalize_language(language)
        placeholders = ",".join(["?"] * len(wanted))
        ids = list(wanted)

        try:
            connection = sqlite3.connect(f"file:{self._resolved_path()}?mode=ro", uri=True)
        except sqlite3.Error as error:
            log.debug("Species catalogue unavailable for naming", error=str(error))
            return {}

        try:
            overrides: dict[int, dict[str, Optional[str]]] = {}
            for species_id, language_tag, name in connection.execute(
                f"SELECT species_id, language_tag, name FROM species_name_overrides"
                f" WHERE species_id IN ({placeholders})",
                ids,
            ):
                overrides.setdefault(int(species_id), {})[str(language_tag or "")] = name

            vernacular: dict[int, dict[str, Optional[str]]] = {}
            # Only the language asked for and English, which is the stand-in.
            for species_id, language_tag, name in connection.execute(
                f"SELECT species_id, language_tag, name FROM species_names"
                f" WHERE species_id IN ({placeholders}) AND language_tag IN (?, ?)",
                [*ids, tag, DEFAULT_LANGUAGE],
            ):
                vernacular.setdefault(int(species_id), {})[str(language_tag or "")] = name

            scientific: dict[int, str] = {}
            for species_id, name in connection.execute(
                f"SELECT species_id, scientific_name FROM species_concepts WHERE species_id IN ({placeholders})",
                ids,
            ):
                scientific.setdefault(int(species_id), str(name))
        except sqlite3.Error as error:
            log.debug("Species catalogue unreadable for naming", error=str(error))
            return {}
        finally:
            connection.close()

        resolved: dict[int, SpeciesIdentityNames] = {}
        for species_id in wanted:
            chosen = choose_display_name(
                CatalogueNames(
                    overrides=overrides.get(species_id, {}),
                    vernacular=vernacular.get(species_id, {}),
                    scientific=scientific.get(species_id),
                ),
                language=tag,
            )
            if chosen or species_id in scientific:
                resolved[species_id] = SpeciesIdentityNames(display=chosen, scientific=scientific.get(species_id))
        return resolved

    def language_names(
        self, species_ids: Iterable[int], *, language: Optional[str], owner_names: bool = True
    ) -> dict[int, SpeciesLanguageNames]:
        """Each species' name in one language, its stand-in, and every name it is recorded under.

        One read of the catalogue for the whole set, so naming a page of rows
        costs the same as naming one. Species the catalogue does not hold are
        left out, and an unreadable catalogue yields nothing. `owner_names=False`
        leaves renames out, for what a species is called without one.
        """
        wanted = sorted({int(value) for value in species_ids if value is not None})
        if not wanted:
            return {}

        tag = normalize_language(language)
        placeholders = ",".join(["?"] * len(wanted))

        try:
            connection = sqlite3.connect(f"file:{self._resolved_path()}?mode=ro", uri=True)
        except sqlite3.Error as error:
            log.debug("Species catalogue unavailable for naming", error=str(error))
            return {}

        overrides: dict[int, dict[str, Optional[str]]] = {}
        vernacular: dict[int, dict[str, Optional[str]]] = {}
        recorded: dict[int, set[str]] = {}
        scientific: dict[int, str] = {}
        try:
            for species_id, language_tag, name in connection.execute(
                f"SELECT species_id, language_tag, name FROM species_name_overrides"
                f" WHERE species_id IN ({placeholders})",
                wanted,
            ):
                if not owner_names:
                    break
                overrides.setdefault(int(species_id), {})[str(language_tag or "")] = name

            for species_id, language_tag, name in connection.execute(
                f"SELECT species_id, language_tag, name FROM species_names WHERE species_id IN ({placeholders})",
                wanted,
            ):
                if not name:
                    continue
                recorded.setdefault(int(species_id), set()).add(str(name).casefold())
                if language_tag in (tag, DEFAULT_LANGUAGE):
                    vernacular.setdefault(int(species_id), {})[str(language_tag)] = name

            for species_id, name in connection.execute(
                f"SELECT species_id, scientific_name FROM species_concepts WHERE species_id IN ({placeholders})",
                wanted,
            ):
                scientific.setdefault(int(species_id), str(name))
        except sqlite3.Error as error:
            log.debug("Species catalogue unreadable for naming", error=str(error))
            return {}
        finally:
            connection.close()

        found: dict[int, SpeciesLanguageNames] = {}
        for species_id in wanted:
            if species_id not in scientific and species_id not in recorded and species_id not in overrides:
                continue
            names = CatalogueNames(
                overrides=overrides.get(species_id, {}),
                vernacular=vernacular.get(species_id, {}),
                scientific=scientific.get(species_id),
            )
            found[species_id] = SpeciesLanguageNames(
                in_language=choose_language_name(names, language=tag),
                stand_in=choose_display_name(names, language=DEFAULT_LANGUAGE),
                recorded=frozenset(recorded.get(species_id, set())),
            )
        return found


species_name_lookup = SpeciesNameLookup()
