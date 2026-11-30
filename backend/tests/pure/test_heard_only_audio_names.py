"""Which name a heard call shows when the taxonomy cache cannot name it (#1160).

BirdNET-Go sends its common name in whatever language it is set to, and a
species only ever heard never gains a taxonomy cache row. Its scientific name
still identifies it, so the local catalogue and the eBird name store name it in
the reader's language without asking the network.
"""

from app.services.species_names import SpeciesLanguageNames
from app.utils.heard_only_names import name_from_scientific_name

RAVEN = SpeciesLanguageNames(
    in_language="Northern Raven",
    stand_in="Northern Raven",
    recorded=frozenset({"northern raven", "ворон", "渡鸦", "kolkrabe"}),
)


def test_the_catalogue_name_in_the_reader_language_wins():
    assert name_from_scientific_name("Ворон", catalogue=RAVEN, ebird_name="Common Raven") == "Northern Raven"


def test_the_ebird_store_names_it_when_the_catalogue_has_no_name_in_that_language():
    no_polish = SpeciesLanguageNames(in_language=None, stand_in=RAVEN.stand_in, recorded=RAVEN.recorded)

    assert name_from_scientific_name("Ворон", catalogue=no_polish, ebird_name="Kruk") == "Kruk"


def test_the_ebird_store_alone_names_a_species_the_catalogue_does_not_hold():
    assert name_from_scientific_name("Ворон", catalogue=None, ebird_name="Kruk") == "Kruk"


def test_english_stands_in_for_a_name_known_to_be_another_language():
    """A Polish reader with BirdNET-Go in Russian: English reads better than Russian."""
    no_polish = SpeciesLanguageNames(in_language=None, stand_in="Northern Raven", recorded=RAVEN.recorded)

    assert name_from_scientific_name("Ворон", catalogue=no_polish, ebird_name=None) == "Northern Raven"


def test_an_unrecognised_name_is_kept_since_it_may_already_be_the_reader_language():
    """BirdNET-Go in Polish and a Polish reader: its own name beats an English stand-in."""
    no_polish = SpeciesLanguageNames(in_language=None, stand_in="Northern Raven", recorded=RAVEN.recorded)

    assert name_from_scientific_name("Kruk", catalogue=no_polish, ebird_name=None) is None


def test_nothing_known_keeps_the_stored_name():
    assert name_from_scientific_name("Ворон", catalogue=None, ebird_name=None) is None
