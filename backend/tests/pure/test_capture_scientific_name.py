"""A new capture keeps a scientific name only when one is known (#1166).

Known means a taxonomy lookup resolved it, or the model's own label encodes it:
the model declares a scientific label grammar, or the label's shape cannot be a
common name. A lookup that missed, timed out or failed is not evidence, and the
searched label is never stored as a scientific name.
"""

import pytest

from app.services.label_integrity import declared_label_format
from app.services.model_taxon_map import capture_scientific_name

MISS = {"scientific_name": "European Robin", "is_not_found": True}
TIMED_OUT: dict = {}


def test_a_resolved_lookup_supplies_the_scientific_name_whatever_the_label_format():
    resolved = {"scientific_name": "Erithacus rubecula", "common_name": "European Robin", "taxa_id": 13094}

    assert capture_scientific_name(resolved, "European Robin", label_format="common_name") == "Erithacus rubecula"
    assert capture_scientific_name(resolved, "European Robin", label_format=None) == "Erithacus rubecula"


@pytest.mark.parametrize("taxonomy", [MISS, TIMED_OUT, None], ids=["miss", "timeout", "error"])
def test_a_common_name_label_stores_no_scientific_name_when_nothing_resolves_it(taxonomy):
    assert capture_scientific_name(taxonomy, "European Robin", label_format="common_name") is None


@pytest.mark.parametrize("taxonomy", [MISS, TIMED_OUT], ids=["miss", "timeout"])
def test_a_detector_class_is_never_a_scientific_name(taxonomy):
    assert capture_scientific_name(taxonomy, "bird", label_format="detector_classes") is None


@pytest.mark.parametrize("taxonomy", [MISS, TIMED_OUT], ids=["miss", "timeout"])
def test_a_declared_binomial_label_is_its_own_scientific_name(taxonomy):
    assert capture_scientific_name(taxonomy, "Parus major", label_format="scientific_binomial") == "Parus major"


def test_a_declared_binomial_model_keeps_the_hybrid_name_in_its_published_label_file():
    assert (
        capture_scientific_name(TIMED_OUT, "Malus ×domestica", label_format="scientific_binomial") == "Malus ×domestica"
    )
    assert capture_scientific_name(TIMED_OUT, "Malus ×domestica", label_format=None) is None


@pytest.mark.parametrize("taxonomy", [MISS, TIMED_OUT], ids=["miss", "timeout"])
def test_a_declared_paired_label_gives_its_scientific_half(taxonomy):
    label = "Haemorhous cassinii (Cassin's Finch)"

    assert capture_scientific_name(taxonomy, label, label_format="scientific_paired_common") == "Haemorhous cassinii"


@pytest.mark.parametrize(
    "label",
    ["04815_Animalia_Chordata_Aves_Passeriformes_Paridae_Cyanistes_caeruleus", "Cyanistes caeruleus"],
    ids=["raw", "as-the-classifier-reports-it"],
)
def test_a_declared_hierarchy_label_gives_its_binomial_raw_or_as_the_classifier_reports_it(label):
    # The classifier hands out a hierarchy line already shortened to `Genus species`.
    assert capture_scientific_name(MISS, label, label_format="scientific_hierarchy") == "Cyanistes caeruleus"


def test_an_undeclared_bare_binomial_shape_is_not_trusted():
    # `African crake` wears the same shape as `Cyanistes caeruleus`.
    assert capture_scientific_name(TIMED_OUT, "Parus major", label_format=None) is None
    assert capture_scientific_name(TIMED_OUT, "African crake", label_format=None) is None


def test_an_undeclared_label_is_read_only_where_its_shape_cannot_be_a_common_name():
    hierarchy = "04815_Animalia_Chordata_Aves_Passeriformes_Paridae_Cyanistes_caeruleus"

    assert capture_scientific_name(TIMED_OUT, hierarchy, label_format=None) == "Cyanistes caeruleus"
    assert capture_scientific_name(MISS, "Haemorhous cassinii (Cassin's Finch)", label_format=None) == (
        "Haemorhous cassinii"
    )
    assert capture_scientific_name(MISS, "Lesser Goldfinch (Female/juvenile)", label_format=None) is None


def test_a_label_borrowed_from_frigate_carries_no_scientific_name():
    assert capture_scientific_name(TIMED_OUT, None, label_format="scientific_binomial") is None


def test_a_lookup_that_resolved_a_blank_name_falls_back_to_the_label_rule():
    assert capture_scientific_name({"scientific_name": "  "}, "Lesser Goldfinch", label_format="common_name") is None


REGISTRY = [
    {"id": "binomial_model", "label_format": "scientific_binomial", "sha256": "a" * 64},
    {
        "id": "family",
        "variants": [{"id": "family_small", "label_format": "scientific_paired_common"}],
        "label_format": "common_name",
    },
    {
        "id": "regional",
        "region_variants": {
            "eu": {"sha256": "b" * 64, "label_format": "common_name"},
            "na": {"sha256": "c" * 64, "label_format": "common_name"},
        },
    },
    {
        "id": "mixed_regions",
        "region_variants": {
            "eu": {"sha256": "d" * 64, "label_format": "common_name"},
            "world": {"sha256": "e" * 64, "label_format": "scientific_binomial"},
        },
    },
]


def test_the_declared_format_is_read_for_a_model_and_its_variants():
    assert declared_label_format("binomial_model", registry=REGISTRY) == "scientific_binomial"
    assert declared_label_format("family_small", registry=REGISTRY) == "scientific_paired_common"


def test_a_regional_model_reads_the_format_of_the_weights_that_produced_the_result():
    assert declared_label_format("mixed_regions", model_sha256="E" * 64, registry=REGISTRY) == "scientific_binomial"
    assert declared_label_format("mixed_regions", model_sha256="d" * 64, registry=REGISTRY) == "common_name"


def test_a_weights_checksum_can_identify_the_model_without_its_id():
    assert declared_label_format(None, model_sha256="a" * 64, registry=REGISTRY) == "scientific_binomial"
    assert declared_label_format(None, model_sha256="b" * 64, registry=REGISTRY) == "common_name"
    assert declared_label_format(None, model_sha256="e" * 64, registry=REGISTRY) == "scientific_binomial"


def test_a_result_uses_the_grammar_of_its_weights_even_if_the_supplied_id_disagrees():
    assert declared_label_format("binomial_model", model_sha256="b" * 64, registry=REGISTRY) == "common_name"


def test_an_unmatched_weights_checksum_cannot_borrow_a_format_from_a_model_id():
    assert declared_label_format("binomial_model", model_sha256="f" * 64, registry=REGISTRY) is None
    assert declared_label_format("regional", model_sha256="f" * 64, registry=REGISTRY) is None
    assert declared_label_format(None, model_sha256="f" * 64, registry=REGISTRY) is None


def test_a_regional_model_without_its_weights_checksum_uses_a_format_every_region_shares():
    assert declared_label_format("regional", registry=REGISTRY) == "common_name"
    assert declared_label_format("mixed_regions", registry=REGISTRY) is None
    assert declared_label_format("mixed_regions", model_sha256="f" * 64, registry=REGISTRY) is None


def test_a_model_outside_the_registry_declares_nothing():
    assert declared_label_format("sideloaded", registry=REGISTRY) is None
    assert declared_label_format("", registry=REGISTRY) is None
    assert declared_label_format(None, registry=REGISTRY) is None
