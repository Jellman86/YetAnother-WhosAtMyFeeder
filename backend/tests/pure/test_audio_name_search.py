"""Which heard species a search or species filter finds by name (#1160, #1162).

The name a call is shown under always finds it. The catalogue's other names for
the species, in every language and under its recorded synonyms, find it too, but
only from a few characters and only while they pick out a handful of species: a
short or common text would otherwise match a name in some language for almost
every bird.
"""

from app.utils.heard_only_names import (
    MAX_SPECIES_BY_OTHER_NAMES,
    MIN_OTHER_NAME_SEARCH_LENGTH,
    species_named_by,
)

SHOWN = {
    "coloeus monedula": ["Western Jackdaw"],
    "corvus corax": ["Northern Raven", None],
}
OTHER = {
    "coloeus monedula": frozenset({"western jackdaw", "галка", "dohle", "eurasian jackdaw", "corvus monedula"}),
    "corvus corax": frozenset({"northern raven", "ворон", "渡鸦"}),
}


def test_the_shown_name_finds_a_species_at_any_length():
    assert species_named_by("ra", shown=SHOWN, other=OTHER) == {"corvus corax"}


def test_the_shown_name_is_compared_casefolded():
    assert species_named_by("WESTERN jack", shown=SHOWN, other=OTHER) == {"coloeus monedula"}


def test_a_recorded_synonym_name_finds_the_species():
    assert species_named_by("Eurasian Jackdaw", shown=SHOWN, other=OTHER) == {"coloeus monedula"}


def test_a_name_in_another_language_finds_the_species():
    assert species_named_by("Галка", shown=SHOWN, other=OTHER) == {"coloeus monedula"}


def test_another_name_shorter_than_the_minimum_finds_nothing():
    short = "渡鸦"
    assert len(short) < MIN_OTHER_NAME_SEARCH_LENGTH

    assert species_named_by(short, shown=SHOWN, other=OTHER) == frozenset()


def test_a_text_common_to_too_many_species_other_names_keeps_only_the_shown_matches():
    other = {f"species {index}": frozenset({f"vogel {index}"}) for index in range(1, MAX_SPECIES_BY_OTHER_NAMES + 2)}
    shown = {"species 0": ["Vogel Null"], **{key: [f"Bird {key}"] for key in other}}

    assert species_named_by("vogel", shown=shown, other=other) == {"species 0"}


def test_a_text_common_to_exactly_the_maximum_still_finds_them_all():
    other = {f"species {index}": frozenset({f"vogel {index}"}) for index in range(MAX_SPECIES_BY_OTHER_NAMES)}

    assert species_named_by("vogel", shown={}, other=other) == set(other)


def test_blank_text_finds_nothing():
    assert species_named_by("  ", shown=SHOWN, other=OTHER) == frozenset()
