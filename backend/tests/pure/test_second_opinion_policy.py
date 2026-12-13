"""Pure tests for second-opinion model configuration and species agreement logic (#804)."""

from app.services.second_opinion_policy import (
    SecondOpinionCandidateIdentity,
    SecondOpinionSubject,
    candidate_matches_subject,
    canonical_model_id,
    models_are_same,
    normalize_secondary_model_id,
    top_candidate_agrees,
)


def test_normalize_secondary_model_id_maps_blank_values_to_none():
    assert normalize_secondary_model_id(None) is None
    assert normalize_secondary_model_id("") is None
    assert normalize_secondary_model_id("   ") is None
    assert normalize_secondary_model_id("  convnext_large_inat21 ") == "convnext_large_inat21"


def test_canonical_model_id_maps_bundled_filename_to_mobilenet():
    assert canonical_model_id("model.tflite") == "mobilenet_v2_birds"
    assert canonical_model_id("MODEL.TFLITE") == "mobilenet_v2_birds"
    assert canonical_model_id("convnext_large_inat21") == "convnext_large_inat21"
    assert canonical_model_id(None) == ""


def test_models_are_same_detects_bundled_alias_and_exact_matches():
    assert models_are_same("model.tflite", "mobilenet_v2_birds") is True
    assert models_are_same("convnext_large_inat21", " convnext_large_inat21 ") is True
    assert models_are_same("small_birds", "convnext_large_inat21") is False
    assert models_are_same(None, "convnext_large_inat21") is False


def test_candidate_matches_subject_by_taxa_id_even_when_localized_names_differ():
    subject = SecondOpinionSubject(
        display_name="Blaumeise",
        category_name="Eurasian Blue Tit",
        scientific_name="Cyanistes caeruleus",
        common_name="Blaumeise",
        taxa_id=144854,
    )
    candidate = SecondOpinionCandidateIdentity(
        label="Cyanistes caeruleus",
        display_name="Eurasian Blue Tit",
        scientific_name="Cyanistes caeruleus",
        common_name="Eurasian Blue Tit",
        taxa_id=144854,
    )

    assert candidate_matches_subject(subject, candidate) is True


def test_candidate_matches_subject_by_catalogue_species_id_when_taxa_id_missing():
    subject = SecondOpinionSubject(
        display_name="Blue Tit",
        category_name="Blue Tit",
        species_id=4201,
    )
    candidate = SecondOpinionCandidateIdentity(
        label="Cyanistes caeruleus",
        display_name="Eurasian Blue Tit",
        species_id=4201,
    )

    assert candidate_matches_subject(subject, candidate) is True


def test_candidate_matches_subject_by_scientific_name_case_insensitively():
    subject = SecondOpinionSubject(
        display_name="European Robin",
        category_name="European Robin",
        scientific_name="Erithacus rubecula",
    )
    candidate = SecondOpinionCandidateIdentity(
        label="erithacus  rubecula",
        display_name="Rotkehlchen",
        scientific_name="ERITHACUS RUBECULA",
    )

    assert candidate_matches_subject(subject, candidate) is True


def test_candidate_matches_subject_by_common_name_when_taxonomy_ids_absent():
    subject = SecondOpinionSubject(
        display_name="Northern Cardinal",
        category_name="Northern Cardinal",
    )
    candidate = SecondOpinionCandidateIdentity(
        label="Northern Cardinal",
        display_name="Northern Cardinal",
        common_name="Northern Cardinal",
    )

    assert candidate_matches_subject(subject, candidate) is True


def test_candidate_does_not_match_when_species_differ():
    subject = SecondOpinionSubject(
        display_name="House Sparrow",
        category_name="House Sparrow",
        scientific_name="Passer domesticus",
        common_name="House Sparrow",
        taxa_id=13858,
    )
    candidate = SecondOpinionCandidateIdentity(
        label="Passer montanus",
        display_name="Eurasian Tree Sparrow",
        scientific_name="Passer montanus",
        common_name="Eurasian Tree Sparrow",
        taxa_id=13859,
    )

    assert candidate_matches_subject(subject, candidate) is False


def test_unknown_bird_subject_never_agrees_with_named_or_unknown_candidate():
    unknown_subject = SecondOpinionSubject(
        display_name="Unknown Bird",
        category_name="Unknown Bird",
    )
    named_candidate = SecondOpinionCandidateIdentity(
        label="Cyanistes caeruleus",
        display_name="Eurasian Blue Tit",
        scientific_name="Cyanistes caeruleus",
        common_name="Eurasian Blue Tit",
        taxa_id=144854,
    )
    unknown_candidate = SecondOpinionCandidateIdentity(
        label="background",
        display_name="Unknown Bird",
    )

    assert candidate_matches_subject(unknown_subject, named_candidate) is False
    assert candidate_matches_subject(unknown_subject, unknown_candidate) is False


def test_top_candidate_agrees_checks_only_first_candidate():
    subject = SecondOpinionSubject(
        display_name="European Robin",
        category_name="European Robin",
        scientific_name="Erithacus rubecula",
        taxa_id=12942,
    )
    first = SecondOpinionCandidateIdentity(
        label="Cyanistes caeruleus",
        display_name="Eurasian Blue Tit",
        scientific_name="Cyanistes caeruleus",
        taxa_id=144854,
    )
    second = SecondOpinionCandidateIdentity(
        label="Erithacus rubecula",
        display_name="European Robin",
        scientific_name="Erithacus rubecula",
        taxa_id=12942,
    )

    assert top_candidate_agrees(subject, []) is False
    assert top_candidate_agrees(subject, [first, second]) is False
    assert top_candidate_agrees(subject, [second, first]) is True
