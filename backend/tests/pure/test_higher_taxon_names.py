"""Pure verification of the curated 9-locale higher-rank vernacular names asset."""

from __future__ import annotations

import re

from app.services.higher_taxon_names import (
    SUPPORTED_LOCALES,
    higher_taxon_all_names,
    higher_taxon_name,
    is_placeholder_vernacular,
    load_higher_taxon_names,
)

SCRIPT_PATTERNS = {
    "ru": re.compile(r"[\u0400-\u04ff]"),
    "ja": re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]"),
    "zh": re.compile(r"[\u4e00-\u9fff]"),
}


def test_placeholder_vernacular_detector_catches_speciesnet_rank_placeholders():
    assert is_placeholder_vernacular("Parus species", "Parus") is True
    assert is_placeholder_vernacular("Passeriformes Order", "Passeriformes") is True
    assert is_placeholder_vernacular("Sciuridae Family", "Sciuridae") is True
    assert is_placeholder_vernacular("Mammalia Class", "Mammalia") is True
    assert is_placeholder_vernacular("Prunella genus", "Prunella") is True
    assert is_placeholder_vernacular("Tits, Chickadees", "Paridae") is False
    assert is_placeholder_vernacular("Perching Birds", "Passeriformes") is False
    assert is_placeholder_vernacular("Bird", "Aves") is False


def test_garden_animal_classes_orders_and_key_families_have_complete_9_locale_names():
    required = [
        ("kingdom", "Animalia"),
        ("kingdom", "Plantae"),
        ("kingdom", "Fungi"),
        ("phylum", "Chordata"),
        ("phylum", "Arthropoda"),
        ("phylum", "Mollusca"),
        ("class", "Aves"),
        ("class", "Mammalia"),
        ("class", "Reptilia"),
        ("class", "Amphibia"),
        ("class", "Insecta"),
        ("class", "Arachnida"),
        ("class", "Diplopoda"),
        ("class", "Gastropoda"),
        ("class", "Malacostraca"),
        ("order", "Carnivora"),
        ("order", "Rodentia"),
        ("order", "Artiodactyla"),
        ("order", "Lagomorpha"),
        ("order", "Eulipotyphla"),
        ("order", "Chiroptera"),
        ("order", "Primates"),
        ("order", "Squamata"),
        ("order", "Testudines"),
        ("order", "Anura"),
        ("family", "Canidae"),
        ("family", "Felidae"),
        ("family", "Mustelidae"),
        ("family", "Sciuridae"),
        ("family", "Cervidae"),
        ("family", "Erinaceidae"),
        ("family", "Leporidae"),
        ("family", "Procyonidae"),
        ("family", "Muridae"),
    ]
    for rank, scientific in required:
        names = higher_taxon_all_names(rank, scientific)
        assert set(names) == set(SUPPORTED_LOCALES), f"Missing locales for {rank} {scientific}"


def test_issue_1231_russian_and_english_examples_are_accurate():
    assert higher_taxon_name("class", "Aves", "ru") == "Птицы"
    assert higher_taxon_name("order", "Passeriformes", "ru") == "Воробьинообразные"
    assert higher_taxon_name("family", "Paridae", "ru") == "Синицевые"
    assert higher_taxon_name("order", "Passeriformes", "en") == "Perching Birds"
    assert higher_taxon_name("class", "Aves", "en") == "Birds"


def test_reviewed_bird_family_names_are_accurate_and_distinct():
    assert higher_taxon_name("family", "Climacteridae", "zh") == "短嘴旋木雀科"
    assert higher_taxon_name("family", "Neosittidae", "zh") == "澳鳾科"
    assert higher_taxon_name("family", "Cnemophilidae", "zh") == "短嘴极乐鸟科"
    assert higher_taxon_name("family", "Eulacestomatidae", "ja") != higher_taxon_name("family", "Falcunculidae", "ja")
    assert higher_taxon_name("family", "Maluridae", "es") == "Ratonas australianas"
    petroicidae_fr = higher_taxon_name("family", "Petroicidae", "fr")
    assert petroicidae_fr is not None and "cassicans" not in petroicidae_fr.lower()


def test_every_entry_is_clean_non_placeholder_and_uses_expected_script():
    catalog = load_higher_taxon_names()
    for rank, taxa in catalog.items():
        for scientific, locales in taxa.items():
            assert set(locales) == set(SUPPORTED_LOCALES), f"{rank} {scientific} missing locales"
            for lang, value in locales.items():
                assert isinstance(value, str) and value.strip() == value and value, (
                    f"Blank value: {rank} {scientific} {lang}"
                )
                assert "—" not in value, f"Em dash in {rank} {scientific} {lang}: {value}"
                assert not is_placeholder_vernacular(value, scientific), (
                    f"Placeholder in {rank} {scientific} {lang}: {value}"
                )
                if lang in SCRIPT_PATTERNS:
                    assert SCRIPT_PATTERNS[lang].search(value), (
                        f"Expected native script for {rank} {scientific} {lang}: {value}"
                    )
