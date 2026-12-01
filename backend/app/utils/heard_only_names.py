"""The name for a heard call the taxonomy cache cannot name, from its scientific name alone.

A species only ever heard gains no taxonomy cache row, since BirdNET-Go sends a
scientific name and ingest has nothing to look up (#1160). The common name it
sent is in whatever language BirdNET-Go is set to. The scientific name still
identifies the bird, so local stores can name it in the reader's language with
nothing reachable. The same names, and the catalogue's other names for the bird,
decide which heard species a search finds.
"""

from __future__ import annotations

from typing import Iterable, Mapping, Optional

from app.services.species_names import SpeciesLanguageNames

# A species' other names span every language the catalogue holds, so a short text is part of
# some name for nearly every bird. Below this length only the name on screen is searched.
MIN_OTHER_NAME_SEARCH_LENGTH = 3
# A text inside the other names of more species than this is too common to be a name.
MAX_SPECIES_BY_OTHER_NAMES = 20


def name_from_scientific_name(
    stored: str,
    *,
    catalogue: Optional[SpeciesLanguageNames],
    ebird_name: Optional[str],
) -> Optional[str]:
    """The name to show instead of `stored`, or None to keep it.

    In order: the catalogue's name in the reader's language (an owner's rename
    included), so the call reads as the species does everywhere else; the eBird
    store's name in that language, which covers a locale the catalogue does not;
    then English, but only when `stored` is recognisably this species' name in
    another language. An unrecognised name may already be in the reader's
    language, and replacing it with English would lose that.
    """
    if catalogue is not None and catalogue.in_language:
        return catalogue.in_language
    if ebird_name and ebird_name.strip():
        return ebird_name.strip()
    if catalogue is not None and catalogue.stand_in and stored.strip().casefold() in catalogue.recorded:
        return catalogue.stand_in
    return None


def species_named_by(
    text: str,
    *,
    shown: Mapping[str, Iterable[Optional[str]]],
    other: Mapping[str, Iterable[str]],
) -> frozenset[str]:
    """The species keys whose name contains `text`, casefolded.

    `shown` holds the names a species is shown under, which always count. `other` holds every
    other name the catalogue records for it, casefolded, which count only for a text of at least
    MIN_OTHER_NAME_SEARCH_LENGTH characters, and only while they add no more than
    MAX_SPECIES_BY_OTHER_NAMES species: past that the text is a fragment, not a name.
    """
    needle = text.strip().casefold()
    if not needle:
        return frozenset()
    matched = {key for key, names in shown.items() if any(name and needle in name.casefold() for name in names)}
    if len(needle) < MIN_OTHER_NAME_SEARCH_LENGTH:
        return frozenset(matched)
    by_other_name = {
        key for key, names in other.items() if key not in matched and any(needle in name for name in names)
    }
    if len(by_other_name) > MAX_SPECIES_BY_OTHER_NAMES:
        return frozenset(matched)
    return frozenset(matched | by_other_name)
