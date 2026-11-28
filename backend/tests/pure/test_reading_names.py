"""A record's two readings are named the way every other bird is: by the catalogue, in the reader's language (#804)."""

from app.services.bird_summary_names import reading_lookup_label, reading_names
from app.services.species_names import SpeciesIdentityNames

MAGPIE = SpeciesIdentityNames(display="Elster", scientific="Pica pica", species_id=7)


def test_a_reading_the_catalogue_knows_takes_the_readers_names():
    named = reading_names("Pica pica", 0.68, MAGPIE)

    assert named == {"label": "Pica pica", "scientific_name": "Pica pica", "common_name": "Elster", "score": 0.68}


def test_labels_in_other_grammars_are_looked_up_by_their_scientific_name():
    assert reading_lookup_label("Pica pica (Eurasian Magpie)") == "Pica pica"
    assert reading_lookup_label("05000_Animalia_Chordata_Aves_Passeriformes_Corvidae_Pica_pica") == "Pica pica"
    assert reading_lookup_label("  Pica pica ") == "Pica pica"
    assert reading_names("Pica pica (Eurasian Magpie)", 0.7, MAGPIE)["common_name"] == "Elster"


def test_a_reading_the_catalogue_cannot_name_keeps_its_stored_names_or_its_label():
    assert reading_names(
        "Corvus corone", 0.98, None, stored_scientific="Corvus corone", stored_common="Carrion Crow"
    ) == {
        "label": "Corvus corone",
        "scientific_name": "Corvus corone",
        "common_name": "Carrion Crow",
        "score": 0.98,
    }
    assert reading_names("Garden blackbird", 0.5, None) == {
        "label": "Garden blackbird",
        "scientific_name": None,
        "common_name": None,
        "score": 0.5,
    }


def test_catalogue_names_keep_the_original_label_as_evidence():
    named = reading_names("Unusual label", 0.9, MAGPIE)

    assert named["common_name"] == "Elster"
    assert named["label"] == "Unusual label"
