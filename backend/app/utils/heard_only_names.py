"""The name for a heard call the taxonomy cache cannot name, from its scientific name alone.

A species only ever heard gains no taxonomy cache row, since BirdNET-Go sends a
scientific name and ingest has nothing to look up (#1160). The common name it
sent is in whatever language BirdNET-Go is set to. The scientific name still
identifies the bird, so local stores can name it in the reader's language with
nothing reachable.
"""

from __future__ import annotations

from typing import Optional

from app.services.species_names import SpeciesLanguageNames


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
