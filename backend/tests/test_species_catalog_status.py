"""Reporting the species catalogue's state and mapping coverage.

Phase 2 diagnostics: the Health surface reports which catalogue release is
active, how many species it holds, and how far each registered model
artifact's outputs are mapped. The activation check resolves a model checksum
directly against SQLite — the machinery that will gate model selection once
label-file authority is retired; until then its verdicts are advisory and
reported rather than enforced.
"""

import hashlib
import json
import sqlite3
import sys
from pathlib import Path

import pytest
from tests.catalog_mapping_fixture import rehash_mapping_fixture

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import build_species_catalog_seed as seed_builder  # noqa: E402

from app.services.species_catalog_status import SpeciesCatalogStatus  # noqa: E402

REFERENCE_SCHEMA = """
CREATE TABLE reference_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE taxon (id INTEGER PRIMARY KEY, scientific_name TEXT NOT NULL, common_name TEXT);
CREATE TABLE taxon_name (
    taxon_id INTEGER NOT NULL, locale TEXT NOT NULL, common_name TEXT NOT NULL,
    PRIMARY KEY (taxon_id, locale)
) WITHOUT ROWID;
"""


@pytest.fixture
def catalog(tmp_path):
    """A seed with two species and one artifact mapping four outputs, one of
    which is an unresolved gap."""
    pinned = hashlib.sha256(b"status ioc").hexdigest()
    reference = tmp_path / "reference.db"
    connection = sqlite3.connect(reference)
    try:
        connection.executescript(REFERENCE_SCHEMA)
        connection.execute("INSERT INTO reference_meta VALUES ('source_sha256', ?)", (pinned,))
        connection.executemany(
            "INSERT INTO taxon VALUES (?, ?, ?)",
            [(1, "Cyanistes caeruleus", "Eurasian Blue Tit"), (2, "Erithacus rubecula", "European Robin")],
        )
        connection.commit()
    finally:
        connection.close()

    manifest = tmp_path / "sources.json"
    manifest.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "frozen_on": "2026-08-19",
                "sources": [
                    {
                        "id": "ioc-world-bird-list",
                        "name": "IOC",
                        "role": "bird-vernacular-names",
                        "version": "14.2-test",
                        "url": "https://www.worldbirdnames.org/",
                        "licence": "CC-BY-3.0",
                        "citation": "IOC World Bird List.",
                        "redistribution": "bundled",
                        "content_sha256": pinned,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    mappings = tmp_path / "mappings.json"
    mappings.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "label_files": {
                    "labelsha-status": {
                        "label_format": "common_name",
                        "output_width": 4,
                        "outputs": [
                            {
                                "index": 0,
                                "kind": "species",
                                "label": "Eurasian blue tit",
                                "provider": "ioc-world-bird-list",
                                "taxon": "Cyanistes caeruleus",
                            },
                            {
                                "index": 1,
                                "kind": "species",
                                "label": "European robin",
                                "provider": "ioc-world-bird-list",
                                "taxon": "Erithacus rubecula",
                            },
                            {"index": 2, "kind": "unknown", "label": "Unknown"},
                            {
                                "index": 3,
                                "kind": "species",
                                "label": "Mystery bird",
                                "unresolved": "no catalogue identity",
                            },
                        ],
                    }
                },
                "artifacts": [
                    {
                        "artifact_id": "status_model",
                        "model_sha256": "a" * 64,
                        "labels_sha256": "labelsha-status",
                        "runtime": "onnx",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    path = tmp_path / "catalog.db"
    rehash_mapping_fixture(mappings)
    seed_builder.build(reference, path, manifest_path=manifest, model_mappings_path=mappings)
    return path


def test_status_reports_the_active_release_and_coverage(catalog):
    status = SpeciesCatalogStatus(catalog).status()

    assert status["available"] is True
    assert status["species_count"] == 2
    # The citation and licence travel with the version: the catalogue
    # redistributes work under CC BY terms, and an owner cannot attribute what
    # diagnostics never show them. `name` is not here because the seed builder
    # does not persist it, and a field that is always null is not provenance.
    assert status["active_release"]["sources"] == [
        {
            "id": "ioc-world-bird-list",
            "version": "14.2-test",
            "licence": "CC-BY-3.0",
            "citation": "IOC World Bird List.",
            "url": "https://www.worldbirdnames.org/",
        }
    ]

    artifacts = status["artifacts"]
    assert len(artifacts) == 1
    assert artifacts[0]["registry_id"] == "status_model"
    assert artifacts[0]["output_width"] == 4
    # Indices 0 and 1 are mapped species, index 2 is an explicitly declared
    # `Unknown` class, and only index 3 (`Mystery bird`) is an unresolved gap.
    assert artifacts[0]["mapped_outputs"] == 3
    assert artifacts[0]["declared_non_species"] == 1
    assert artifacts[0]["unresolved_outputs"] == 1
    assert artifacts[0]["structural_ready"] is True
    assert artifacts[0]["activation_verdict"] == "ready"
    assert artifacts[0]["taxonomy_complete"] is False
    assert artifacts[0]["complete"] is False


def test_a_missing_catalogue_reports_unavailable_without_raising(tmp_path):
    status = SpeciesCatalogStatus(tmp_path / "nowhere.db").status()

    assert status == {"available": False, "species_count": 0, "active_release": None, "artifacts": []}


class TestActivationCheck:
    def test_a_structurally_complete_artifact_is_ready_even_with_unresolved_taxonomy_gaps(self, catalog):
        """Structural integrity gates activation while taxonomy gaps stay visible diagnostics."""
        check = SpeciesCatalogStatus(catalog).activation_check("a" * 64, tensor_width=4)

        assert check["verdict"] == "ready"
        assert check["structural_ready"] is True
        assert check["registry_id"] == "status_model"
        assert check["output_width"] == 4
        assert check["rows_present"] == 4
        assert check["mapped_outputs"] == 3
        assert check["declared_non_species"] == 1
        assert check["unresolved_outputs"] == 1
        assert check["taxonomy_complete"] is False

    def test_declared_unknown_class_is_not_counted_as_unresolved(self, catalog):
        connection = sqlite3.connect(catalog)
        try:
            connection.execute("UPDATE model_output_taxa SET class_kind='species', species_id=2 WHERE output_index = 3")
            connection.commit()
        finally:
            connection.close()

        check = SpeciesCatalogStatus(catalog).activation_check("a" * 64, tensor_width=4)
        assert check["verdict"] == "ready"
        assert check["mapped_outputs"] == 4
        assert check["declared_non_species"] == 1
        assert check["unresolved_outputs"] == 0
        assert check["taxonomy_complete"] is True

        artifact = SpeciesCatalogStatus(catalog).status()["artifacts"][0]
        assert artifact["unresolved_outputs"] == 0
        assert artifact["declared_non_species"] == 1
        assert artifact["complete"] is True

    def test_missing_or_gappy_rows_fail_with_incomplete_rows(self, catalog):
        connection = sqlite3.connect(catalog)
        try:
            connection.execute("DELETE FROM model_output_taxa WHERE output_index = 3")
            connection.commit()
        finally:
            connection.close()

        check = SpeciesCatalogStatus(catalog).activation_check("a" * 64, tensor_width=4)
        assert check["verdict"] == "incomplete_rows"
        assert check["structural_ready"] is False
        assert check["rows_present"] == 3

    def test_blank_source_label_fails_with_incomplete_rows(self, catalog):
        connection = sqlite3.connect(catalog)
        try:
            connection.execute("UPDATE model_output_taxa SET source_label = '   ' WHERE output_index = 2")
            connection.commit()
        finally:
            connection.close()

        check = SpeciesCatalogStatus(catalog).activation_check("a" * 64, tensor_width=4)
        assert check["verdict"] == "incomplete_rows"
        assert check["structural_ready"] is False

    def test_garden_blank_label_on_mapped_species_is_ready_while_unmapped_or_non_garden_fails(self, catalog):
        connection = sqlite3.connect(catalog)
        try:
            # Non-garden artifact with blank label on a mapped species row must still fail.
            connection.execute("UPDATE model_output_taxa SET source_label = '' WHERE output_index = 0")
            connection.commit()
        finally:
            connection.close()
        non_garden = SpeciesCatalogStatus(catalog).activation_check("a" * 64, tensor_width=4)
        assert non_garden["verdict"] == "incomplete_rows"
        assert non_garden["structural_ready"] is False

        connection = sqlite3.connect(catalog)
        try:
            connection.execute(
                "UPDATE model_artifacts SET registry_id = 'garden/speciesnet-4.0.3a' WHERE model_sha256 = ?",
                ("a" * 64,),
            )
            connection.commit()
        finally:
            connection.close()
        garden_mapped = SpeciesCatalogStatus(catalog).activation_check("a" * 64, tensor_width=4)
        assert garden_mapped["verdict"] == "ready"
        assert garden_mapped["structural_ready"] is True

        # Unmapped unknown row with blank label still fails even on a garden artifact.
        connection = sqlite3.connect(catalog)
        try:
            connection.execute("UPDATE model_output_taxa SET source_label = '' WHERE output_index = 3")
            connection.commit()
        finally:
            connection.close()
        garden_unmapped = SpeciesCatalogStatus(catalog).activation_check("a" * 64, tensor_width=4)
        assert garden_unmapped["verdict"] == "incomplete_rows"
        assert garden_unmapped["structural_ready"] is False

    def test_tampered_labels_fail_with_checksum_mismatch(self, catalog, monkeypatch):
        from app.services import model_manager

        expected = hashlib.sha256(b"Eurasian blue tit\nEuropean robin\nUnknown\nMystery bird\n").hexdigest()
        monkeypatch.setattr(
            model_manager,
            "REMOTE_REGISTRY",
            [{"id": "status_model", "artifact_kind": "classifier", "sha256": "a" * 64, "labels_sha256": expected}],
        )
        assert SpeciesCatalogStatus(catalog).activation_check("a" * 64, tensor_width=4)["verdict"] == "ready"

        connection = sqlite3.connect(catalog)
        try:
            connection.execute("UPDATE model_output_taxa SET source_label = 'Tampered bird' WHERE output_index = 0")
            connection.commit()
        finally:
            connection.close()

        check = SpeciesCatalogStatus(catalog).activation_check("a" * 64, tensor_width=4)
        assert check["verdict"] == "checksum_mismatch"
        assert check["structural_ready"] is False

    def test_locally_derived_artifact_is_refused_as_unregistered(self, catalog):
        connection = sqlite3.connect(catalog)
        try:
            connection.execute(
                "UPDATE model_artifacts SET registry_id = 'local:owner_model' WHERE model_sha256 = ?", ("a" * 64,)
            )
            connection.commit()
        finally:
            connection.close()

        check = SpeciesCatalogStatus(catalog).activation_check("a" * 64, tensor_width=4)
        assert check["verdict"] == "unregistered"
        assert check["locally_derived"] is True
        assert check["structural_ready"] is False

    def test_a_tensor_width_mismatch_fails_the_check(self, catalog):
        check = SpeciesCatalogStatus(catalog).activation_check("a" * 64, tensor_width=1486)

        assert check["verdict"] == "width_mismatch"
        assert check["output_width"] == 4
        assert check["tensor_width"] == 1486
        assert check["structural_ready"] is False

    def test_an_unregistered_checksum_fails_the_check(self, catalog):
        check = SpeciesCatalogStatus(catalog).activation_check("f" * 64)

        assert check["verdict"] == "unregistered"

    def test_a_missing_catalogue_reports_unavailable(self, tmp_path):
        check = SpeciesCatalogStatus(tmp_path / "nowhere.db").activation_check("a" * 64)

        assert check["verdict"] == "unavailable"

    def test_all_committed_registry_artifacts_pass_structural_activation_check(self, tmp_path):
        assets = Path(__file__).resolve().parents[1] / "app" / "assets"
        reference = assets / "species_reference.db"
        col = assets / "col_nonbird_concepts.json"
        synonyms = assets / "col_bird_synonyms.json"
        mappings = assets / "model_output_mappings.json"
        if not (reference.is_file() and col.is_file() and mappings.is_file()):
            pytest.skip("bundled assets not present in this checkout")

        full_seed = tmp_path / "full_seed.db"
        seed_builder.build(
            reference,
            full_seed,
            col_concepts_path=col,
            bird_synonyms_path=synonyms if synonyms.is_file() else None,
            model_mappings_path=mappings,
        )
        status_svc = SpeciesCatalogStatus(full_seed)
        payload = status_svc.status()
        assert len(payload["artifacts"]) == 18

        by_id = {a["registry_id"]: a for a in payload["artifacts"]}
        for artifact in payload["artifacts"]:
            check = status_svc.activation_check(artifact["model_sha256"], tensor_width=artifact["output_width"])
            assert check["verdict"] == "ready", (artifact["registry_id"], check)
            assert check["structural_ready"] is True

        # Declared Unknown classes are not counted as unresolved gaps.
        assert by_id["small_birds/eu"]["declared_non_species"] == 1
        assert by_id["small_birds/eu"]["unresolved_outputs"] == 10
        assert by_id["flexivit_il_all"]["declared_non_species"] == 1
        assert by_id["flexivit_il_all"]["unresolved_outputs"] == 5
        assert by_id["rope_deit3_m14_arabian_peninsula"]["declared_non_species"] == 1
        assert by_id["rope_deit3_m14_arabian_peninsula"]["unresolved_outputs"] == 7
        # MobileNet has 1 background + 2 explicit hybrids = 3 declared non-species, 6 unresolved.
        assert by_id["mobilenet_v2_birds"]["declared_non_species"] == 3
        assert by_id["mobilenet_v2_birds"]["unresolved_outputs"] == 6


def test_the_health_payload_carries_the_catalogue(catalog, monkeypatch):
    from app import main as main_module
    from app.services import species_catalog_status as status_module

    monkeypatch.setattr(status_module, "species_catalog_status", SpeciesCatalogStatus(catalog))

    naming = main_module._naming_health()

    assert naming["species_catalog"]["available"] is True
    assert naming["species_catalog"]["species_count"] == 2


def test_a_malformed_source_manifest_degrades_gracefully(catalog):
    """The manifest column is free text; valid-but-wrong JSON must not crash
    the health path or hide a healthy catalogue."""
    connection = sqlite3.connect(catalog)
    try:
        connection.execute("UPDATE catalogue_releases SET source_manifest = '[]'")
        connection.commit()
    finally:
        connection.close()

    status = SpeciesCatalogStatus(catalog).status()

    assert status["available"] is True
    assert status["species_count"] == 2
    assert status["active_release"]["sources"] == []


def test_status_is_cached_until_the_file_changes(catalog):
    service = SpeciesCatalogStatus(catalog)
    first = service.status()

    connection = sqlite3.connect(catalog)
    try:
        connection.execute("INSERT INTO species (rank, status) VALUES ('species', 'accepted')")
        connection.commit()
    finally:
        connection.close()

    assert service.status()["species_count"] == first["species_count"] + 1
