"""A blocked species keeps only the identity it really has, and still blocks what it names.

A failed taxonomy lookup used to hand back the searched text as the scientific name, so a block was
saved as {"common_name": "Tristrams starling", "scientific_name": "Tristrams starling"} with no taxon
id (#1166). It looked canonical but named nothing. Such an entry now keeps its text as the common
name only, wherever it is read from, and blocking by that text keeps working.
"""

import json
from pathlib import Path

from app.config import Settings
from app.config_loader import load_settings_instance
from app.config_models import BlockedSpeciesEntry, normalize_blocked_species_entries
from app.utils.blocked_species import is_blocked_species

PLACEHOLDER = {"common_name": "Tristrams starling", "scientific_name": "Tristrams starling", "taxa_id": None}


def test_a_scientific_name_copied_from_the_common_name_is_dropped():
    entry = BlockedSpeciesEntry.model_validate(PLACEHOLDER)

    assert entry.scientific_name is None
    assert entry.common_name == "Tristrams starling"
    assert entry.taxa_id is None


def test_the_copy_is_recognised_whatever_its_case_or_spacing():
    entry = BlockedSpeciesEntry(scientific_name=" tristrams Starling ", common_name="Tristrams starling")

    assert entry.scientific_name is None
    assert entry.common_name == "Tristrams starling"


def test_cleaning_twice_changes_nothing():
    once = BlockedSpeciesEntry.model_validate(PLACEHOLDER)
    twice = BlockedSpeciesEntry.model_validate(once.model_dump())

    assert twice == once


def test_an_entry_with_a_taxon_id_keeps_both_names():
    entry = BlockedSpeciesEntry(scientific_name="Pica pica", common_name="Pica pica", taxa_id=13717)

    assert entry.scientific_name == "Pica pica"
    assert entry.common_name == "Pica pica"


def test_entries_with_different_names_are_untouched():
    entry = BlockedSpeciesEntry(scientific_name="Ptyonoprogne rupestris", common_name="Eurasian Crag Martin")

    assert entry.scientific_name == "Ptyonoprogne rupestris"
    assert entry.common_name == "Eurasian Crag Martin"


def test_the_cleaned_entry_still_blocks_its_label():
    blocked = normalize_blocked_species_entries([PLACEHOLDER])

    assert is_blocked_species(blocked_labels=[], blocked_species=blocked, label="Tristrams starling")
    assert is_blocked_species(
        blocked_labels=[], blocked_species=blocked, label="Song Thrush", common_name="Tristrams starling"
    )
    assert not is_blocked_species(blocked_labels=[], blocked_species=blocked, label="Song Thrush")


def test_a_saved_config_is_cleaned_when_it_is_loaded(tmp_path: Path):
    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps(
            {
                "frigate": {"frigate_url": "http://frigate:5000"},
                "classification": {
                    "blocked_species": [
                        PLACEHOLDER,
                        {"common_name": "Перепел", "scientific_name": "Coturnix coturnix", "taxa_id": 804},
                    ]
                },
            }
        ),
        encoding="utf-8",
    )

    loaded = load_settings_instance(Settings, config_path)

    assert [entry.model_dump() for entry in loaded.classification.blocked_species] == [
        {"scientific_name": None, "common_name": "Tristrams starling", "taxa_id": None},
        {"scientific_name": "Coturnix coturnix", "common_name": "Перепел", "taxa_id": 804},
    ]


GREAT_TIT = BlockedSpeciesEntry(scientific_name="Parus major", common_name="Great Tit", taxa_id=145252)


def test_an_entry_saved_in_english_still_blocks_a_russian_birdnet_go_call():
    # BirdNET-Go set to Russian sends its own common name with the scientific name, and no taxon id.
    assert is_blocked_species(
        blocked_labels=[],
        blocked_species=[GREAT_TIT],
        label="Большая синица",
        scientific_name="Parus major",
        common_name="Большая синица",
    )


def test_an_entry_saved_in_english_still_blocks_a_camera_label():
    for label in ("Parus major (Great Tit)", "Great Tit", "Parus major"):
        assert is_blocked_species(blocked_labels=[], blocked_species=[GREAT_TIT], label=label), label


def test_an_entry_saved_in_russian_before_the_change_still_blocks_an_english_capture():
    russian = BlockedSpeciesEntry(scientific_name="Parus major", common_name="Большая синица", taxa_id=145252)

    assert is_blocked_species(
        blocked_labels=[],
        blocked_species=[russian],
        label="Great Tit",
        scientific_name="Parus major",
        common_name="Great Tit",
        taxa_id=145252,
    )
