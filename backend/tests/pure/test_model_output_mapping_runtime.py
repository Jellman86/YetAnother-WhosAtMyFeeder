"""Pure tests for runtime model output mapping resolution (#1289)."""

import pytest

from app.services.model_output_mapping import (
    DEFAULT_MAPPINGS_PATH,
    ModelOutputMappingIndex,
    build_mapping_index,
    model_output_mapping,
)


def test_build_mapping_index_resolves_model_output_exact_and_normalized_common_names():
    payload = {
        "artifacts": [
            {
                "artifact_id": "eu_test",
                "model_sha256": "a" * 64,
                "labels_sha256": "b" * 64,
            }
        ],
        "label_files": {
            "b" * 64: {
                "label_format": "common_name",
                "output_width": 3,
                "outputs": [
                    {
                        "index": 0,
                        "kind": "species",
                        "label": "Krupers nuthatch",
                        "provider": "ioc-world-bird-list",
                        "taxon": "Sitta krueperi",
                    },
                    {
                        "index": 1,
                        "kind": "species",
                        "label": "Audouins gull",
                        "provider": "ioc-world-bird-list",
                        "taxon": "Ichthyaetus audouinii",
                    },
                    {
                        "index": 2,
                        "kind": "unknown",
                        "label": "Background",
                    },
                ],
            }
        },
    }

    tables = build_mapping_index(payload)
    index = ModelOutputMappingIndex(tables=tables)

    assert index.resolve_taxon("Krupers nuthatch") == "Sitta krueperi"
    assert index.resolve_taxon("krupers nuthatch") == "Sitta krueperi"
    assert index.resolve_taxon("Kruper's nuthatch") == "Sitta krueperi"
    assert index.resolve_taxon("Krüper's Nuthatch") == "Sitta krueperi"
    assert index.resolve_taxon("Krupers nuthatch", model_sha256="a" * 64, output_index=0) == "Sitta krueperi"
    assert index.resolve_taxon("Audouins gull", model_sha256="a" * 64, output_index=1) == "Ichthyaetus audouinii"
    assert index.resolve_taxon("Background") is None
    assert index.resolve_taxon("Not a known bird") is None


def test_build_mapping_index_ignores_non_ioc_opaque_ids_and_ambiguous_labels():
    payload = {
        "artifacts": [],
        "label_files": {
            "c" * 64: {
                "label_format": "scientific_binomial",
                "output_width": 1,
                "outputs": [
                    {
                        "index": 0,
                        "kind": "species",
                        "label": "Lumbricus terrestris",
                        "provider": "catalogue-of-life",
                        "taxon": "6R26F",
                    }
                ],
            },
            "d" * 64: {
                "label_format": "common_name",
                "output_width": 2,
                "outputs": [
                    {
                        "index": 0,
                        "kind": "species",
                        "label": "Ambiguous bird",
                        "provider": "ioc-world-bird-list",
                        "taxon": "Genus alpha",
                    },
                    {
                        "index": 1,
                        "kind": "species",
                        "label": "Ambiguous bird",
                        "provider": "ioc-world-bird-list",
                        "taxon": "Genus beta",
                    },
                ],
            },
        },
    }

    index = ModelOutputMappingIndex(tables=build_mapping_index(payload))

    assert index.resolve_taxon("Lumbricus terrestris") is None
    assert index.resolve_taxon("Ambiguous bird") is None


def test_build_mapping_index_does_not_override_explicit_scientific_name_in_paired_label():
    payload = {
        "artifacts": [],
        "label_files": {
            "e" * 64: {
                "label_format": "common_name",
                "output_width": 1,
                "outputs": [
                    {
                        "index": 0,
                        "kind": "species",
                        "label": "Goldcrest",
                        "provider": "ioc-world-bird-list",
                        "taxon": "Regulus regulus",
                    }
                ],
            }
        },
    }

    index = ModelOutputMappingIndex(tables=build_mapping_index(payload))

    assert index.resolve_taxon("Goldcrest") == "Regulus regulus"
    assert index.resolve_taxon("Goldcrest (Regulus ignicapilla)") is None


@pytest.mark.parametrize(
    ("label", "expected_taxon"),
    [
        ("Krupers nuthatch", "Sitta krueperi"),
        ("Kruper's nuthatch", "Sitta krueperi"),
        ("Audouins gull", "Ichthyaetus audouinii"),
        ("Bairds sandpiper", "Calidris bairdii"),
        ("Bonellis eagle", "Aquila fasciata"),
        ("Blyths pipit", "Anthus godlewskii"),
        ("Cettis warbler", "Cettia cetti"),
        ("Corys shearwater", "Calonectris borealis"),
        ("Cretzschmars bunting", "Emberiza caesia"),
        ("Tristrams starling", "Onychognathus tristramii"),
    ],
)
def test_shipped_model_output_mappings_resolve_dropped_apostrophe_labels(label, expected_taxon):
    if not DEFAULT_MAPPINGS_PATH.is_file():
        pytest.skip("bundled model_output_mappings.json absent")

    assert model_output_mapping.resolve_taxon(label) == expected_taxon


def test_missing_mappings_file_degrades_quietly(tmp_path):
    index = ModelOutputMappingIndex(path=tmp_path / "missing.json")

    assert index.resolve_taxon("Krupers nuthatch") is None
