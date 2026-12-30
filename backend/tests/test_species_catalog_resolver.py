"""Shadow-resolving inference through the catalogue beside the label path.

Phase 3 of the catalogue design: every new detection records which model
artifact and output index produced it, and gains a canonical `species_id`
only when the catalogue and the label path agree on the identity. A
disagreement is surfaced in diagnostics, never silently persisted; a missing
catalogue or unregistered model degrades to provenance-free detections
exactly as before.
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

from app.services.species_catalog_resolver import SpeciesCatalogResolver  # noqa: E402
from app.services.species_names import SpeciesNameLookup  # noqa: E402

REFERENCE_SCHEMA = """
CREATE TABLE reference_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE taxon (id INTEGER PRIMARY KEY, scientific_name TEXT NOT NULL, common_name TEXT);
CREATE TABLE taxon_name (
    taxon_id INTEGER NOT NULL, locale TEXT NOT NULL, common_name TEXT NOT NULL,
    PRIMARY KEY (taxon_id, locale)
) WITHOUT ROWID;
"""

MODEL_SHA = "d" * 64


@pytest.fixture
def catalog(tmp_path):
    """A catalogue mapping one artifact: blue tit, a synonym-resolved toad,
    a genuine non-species class, and one unresolved index."""
    ioc_pinned = hashlib.sha256(b"resolver ioc").hexdigest()
    col_pinned = hashlib.sha256(b"resolver col").hexdigest()

    reference = tmp_path / "reference.db"
    connection = sqlite3.connect(reference)
    try:
        connection.executescript(REFERENCE_SCHEMA)
        connection.execute("INSERT INTO reference_meta VALUES ('source_sha256', ?)", (ioc_pinned,))
        connection.execute("INSERT INTO taxon VALUES (1, 'Cyanistes caeruleus', 'Eurasian Blue Tit')")
        connection.commit()
    finally:
        connection.close()

    col = tmp_path / "col.json"
    col.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "source": {"id": "catalogue-of-life", "version": "COL26.7-test", "export_sha256": col_pinned},
                "concepts": [
                    {
                        "scientific_name": "Bufotes balearicus",
                        "kingdom": "Animalia",
                        "label_class": "Amphibia",
                        "col_id": "S1",
                        "col_status": "synonym",
                        "accepted_col_id": "A1",
                        "accepted_scientific_name": "Bufotes viridis",
                    }
                ],
                "unresolved": [],
            }
        ),
        encoding="utf-8",
    )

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
                        "content_sha256": ioc_pinned,
                    },
                    {
                        "id": "catalogue-of-life",
                        "name": "Catalogue of Life",
                        "role": "canonical-taxonomy",
                        "version": "COL26.7-test",
                        "url": "https://www.checklistbank.org/dataset/315777",
                        "licence": "CC-BY-4.0",
                        "citation": "Catalogue of Life, COL26.7.",
                        "redistribution": "build-input",
                        "content_sha256": col_pinned,
                    },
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
                    "labelsha-resolver": {
                        "label_format": "scientific_binomial",
                        "output_width": 4,
                        "outputs": [
                            {
                                "index": 0,
                                "kind": "species",
                                "label": "Cyanistes caeruleus",
                                "provider": "ioc-world-bird-list",
                                "taxon": "Cyanistes caeruleus",
                            },
                            {
                                "index": 1,
                                "kind": "species",
                                "label": "Bufotes balearicus",
                                "provider": "catalogue-of-life",
                                "taxon": "A1",
                            },
                            {"index": 2, "kind": "background", "label": "background"},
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
                        "artifact_id": "resolver_model",
                        "model_sha256": MODEL_SHA,
                        "labels_sha256": "labelsha-resolver",
                        "runtime": "onnx",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    path = tmp_path / "catalog.db"
    rehash_mapping_fixture(mappings)
    seed_builder.build(reference, path, manifest_path=manifest, col_concepts_path=col, model_mappings_path=mappings)
    return path


@pytest.fixture
def resolver(catalog):
    return SpeciesCatalogResolver(catalog)


def test_agreement_yields_the_canonical_identity(resolver):
    result = resolver.shadow_resolve(MODEL_SHA, 0, "Cyanistes caeruleus")

    assert result.verdict == "agree"
    assert result.species_id is not None
    assert result.model_artifact_id is not None
    assert result.model_output_index == 0


def test_reading_names_use_the_bound_catalogue_output_for_common_labels(catalog, resolver):
    from app.services.bird_summary_names import resolve_reading_names

    with sqlite3.connect(catalog) as db:
        db.execute("UPDATE model_output_taxa SET source_label = 'Blue Tit' WHERE output_index = 0")
        db.execute(
            "INSERT INTO species_names (species_id, language_tag, name, provider, source_release) "
            "SELECT species_id, 'de', 'Blaumeise', provider, source_release "
            "FROM species_concepts WHERE scientific_name = 'Cyanistes caeruleus'"
        )

    named = resolve_reading_names(
        [("Blue Tit", 0), ("Blue Tit", 2)], "de", resolver=resolver, lookup=SpeciesNameLookup(catalog)
    )

    assert named[("Blue Tit", 0)].display == "Blaumeise"
    assert named[("Blue Tit", 0)].scientific == "Cyanistes caeruleus"
    assert ("Blue Tit", 2) not in named


def test_a_recorded_synonym_counts_as_agreement(resolver):
    """The label path still says Bufotes balearicus; the catalogue knows that
    text as a synonym of the accepted identity, so it is the same bird."""
    result = resolver.shadow_resolve(MODEL_SHA, 1, "Bufotes balearicus")

    assert result.verdict == "agree"
    assert result.species_id is not None


def test_the_names_accepted_for_a_species_include_its_recorded_synonyms(resolver):
    accepted = resolver.accepted_scientific_names("Bufotes viridis")

    assert {"bufotes viridis", "bufotes balearicus"} <= accepted
    assert resolver.accepted_scientific_names("Bufotes balearicus") == accepted
    assert resolver.accepted_scientific_names("Not in the catalogue") == frozenset()
    assert resolver.accepted_scientific_names(None) == frozenset()


def test_a_disagreement_withholds_the_identity_and_is_counted(resolver):
    result = resolver.shadow_resolve(MODEL_SHA, 0, "Erithacus rubecula", event_id="evt-1")

    assert result.verdict == "mismatch"
    assert result.species_id is None
    assert result.model_artifact_id is not None
    assert result.model_output_index == 0

    stats = resolver.stats()
    assert stats["mismatches"] == 1
    assert stats["last_mismatch"]["event_id"] == "evt-1"
    assert stats["last_mismatch"]["label_scientific"] == "Erithacus rubecula"


def test_a_label_without_a_scientific_name_records_provenance_only(resolver):
    result = resolver.shadow_resolve(MODEL_SHA, 0, None)

    assert result.verdict == "unverified"
    assert result.species_id is None
    assert result.model_artifact_id is not None


def test_a_non_species_class_records_provenance_without_identity(resolver):
    result = resolver.shadow_resolve(MODEL_SHA, 2, None)

    assert result.verdict == "non_species"
    assert result.species_id is None
    assert result.model_output_index == 2


def test_an_unresolved_index_is_a_visible_gap(resolver):
    result = resolver.shadow_resolve(MODEL_SHA, 3, "Mystery bird")

    assert result.verdict == "unresolved_index"
    assert result.species_id is None
    assert result.model_artifact_id is not None


def test_an_unregistered_model_degrades_without_provenance(resolver):
    result = resolver.shadow_resolve("f" * 64, 0, "Cyanistes caeruleus")

    assert result.verdict == "unregistered"
    assert result.species_id is None
    assert result.model_artifact_id is None


def test_a_missing_catalogue_degrades_without_raising(tmp_path):
    missing = SpeciesCatalogResolver(tmp_path / "nowhere.db")

    result = missing.shadow_resolve(MODEL_SHA, 0, "Cyanistes caeruleus")

    assert result.verdict == "unavailable"
    assert result.species_id is None


def test_stats_track_agreements_and_expose_a_snapshot(resolver):
    resolver.shadow_resolve(MODEL_SHA, 0, "Cyanistes caeruleus")
    resolver.shadow_resolve(MODEL_SHA, 0, "Cyanistes Caeruleus")

    stats = resolver.stats()
    assert stats["agreements"] == 2
    assert stats["mismatches"] == 0


def test_a_models_species_outputs_are_its_vocabulary(resolver):
    """The model evaluation scores a model only on birds it can name, so it needs every output that is a
    species, keyed by output index; background and unresolved outputs name no bird."""
    blue_tit = resolver.shadow_resolve(MODEL_SHA, 0, "Cyanistes caeruleus").species_id
    toad = resolver.shadow_resolve(MODEL_SHA, 1, "Bufotes balearicus").species_id

    assert resolver.species_outputs(MODEL_SHA) == {0: blue_tit, 1: toad}
    assert resolver.species_outputs(MODEL_SHA.upper()) == {0: blue_tit, 1: toad}


def test_an_unregistered_model_or_missing_catalogue_has_no_known_vocabulary(resolver, tmp_path):
    assert resolver.species_outputs("f" * 64) is None
    assert resolver.species_outputs(None) is None
    assert SpeciesCatalogResolver(tmp_path / "nowhere.db").species_outputs(MODEL_SHA) is None


def test_a_models_unresolved_outputs_keep_their_own_labels(resolver):
    """An output the catalogue cannot identify may still be a bird; its label is all there is to go on."""
    assert resolver.unresolved_output_labels(MODEL_SHA) == ("Mystery bird",)
    assert resolver.unresolved_output_labels("f" * 64) is None


def test_speciesnet_duplicate_concept_does_not_shadow_authoritative_synonym(catalog):
    """A google-speciesnet concept carrying an older synonym must not make an IOC/CoL species ambiguous."""
    with sqlite3.connect(catalog) as db:
        db.execute("INSERT INTO species(species_id, rank, status) VALUES (7056, 'species', 'accepted')")
        db.execute(
            "INSERT INTO species_concepts(species_id, provider, provider_taxon_id, source_release, scientific_name) "
            "VALUES (7056, 'ioc-world-bird-list', 'Coloeus monedula', '14.2-test', 'Coloeus monedula')"
        )
        db.execute(
            "INSERT INTO species_aliases(alias, alias_kind, species_id, resolution, source) "
            "VALUES ('Corvus monedula', 'synonym', 7056, 'resolved', 'catalogue-of-life')"
        )
        # Shipped catalogue also carries a google-speciesnet concept under the older synonym.
        db.execute("INSERT INTO species(species_id, rank, status) VALUES (21899, 'species', 'accepted')")
        db.execute(
            "INSERT INTO species_concepts(species_id, provider, provider_taxon_id, source_release, scientific_name) "
            "VALUES (21899, 'google-speciesnet', 'sn-corvus-monedula', '2026', 'Corvus monedula')"
        )
        # Non-colliding google-speciesnet concept still resolves normally.
        db.execute("INSERT INTO species(species_id, rank, status) VALUES (21900, 'species', 'accepted')")
        db.execute(
            "INSERT INTO species_concepts(species_id, provider, provider_taxon_id, source_release, scientific_name) "
            "VALUES (21900, 'google-speciesnet', 'sn-only', '2026', 'Speciesnet unicus')"
        )
        # Two authoritative concepts sharing an alias remain genuinely ambiguous.
        db.execute("INSERT INTO species(species_id, rank, status) VALUES (7057, 'species', 'accepted')")
        db.execute(
            "INSERT INTO species_concepts(species_id, provider, provider_taxon_id, source_release, scientific_name) "
            "VALUES (7057, 'ioc-world-bird-list', 'Auth alpha', '14.2-test', 'Auth alpha')"
        )
        db.execute("INSERT INTO species(species_id, rank, status) VALUES (7058, 'species', 'accepted')")
        db.execute(
            "INSERT INTO species_concepts(species_id, provider, provider_taxon_id, source_release, scientific_name) "
            "VALUES (7058, 'catalogue-of-life', 'Auth beta', 'COL26.7-test', 'Auth beta')"
        )
        db.execute(
            "INSERT INTO species_aliases(alias, alias_kind, species_id, resolution, source) "
            "VALUES ('Shared homonym', 'synonym', 7057, 'resolved', 'catalogue-of-life')"
        )
        db.execute(
            "INSERT INTO species_aliases(alias, alias_kind, species_id, resolution, source) "
            "VALUES ('Shared homonym', 'synonym', 7058, 'resolved', 'catalogue-of-life')"
        )

    resolver = SpeciesCatalogResolver(catalog)
    assert resolver.resolve_scientific_name("Corvus monedula") == (7056, "resolved")
    assert resolver.resolve_scientific_name("Coloeus monedula") == (7056, "resolved")
    assert {"coloeus monedula", "corvus monedula"} <= resolver.accepted_scientific_names("Corvus monedula")
    assert resolver.resolve_scientific_name("Speciesnet unicus") == (21900, "resolved")
    assert resolver.resolve_scientific_name("Shared homonym") == (None, "ambiguous")
    assert resolver.accepted_scientific_names("Shared homonym") == frozenset()


def test_declared_unknown_class_is_non_species_and_excluded_from_unresolved_gaps(catalog):
    """Explicit model `Unknown` classes are declared non-species outputs, not taxonomy gaps."""
    with sqlite3.connect(catalog) as db:
        db.execute("UPDATE model_artifacts SET output_width = 5 WHERE model_sha256 = ?", (MODEL_SHA,))
        db.execute(
            "INSERT INTO model_output_taxa (model_artifact_id, output_index, class_kind, species_id, source_label)"
            " VALUES ((SELECT id FROM model_artifacts WHERE model_sha256 = ?), 4, 'unknown', NULL, 'Unknown')",
            (MODEL_SHA,),
        )
        db.commit()

    resolver = SpeciesCatalogResolver(catalog)
    assert resolver.shadow_resolve(MODEL_SHA, 4, None).verdict == "non_species"
    assert resolver.shadow_resolve(MODEL_SHA, 3, "Mystery bird").verdict == "unresolved_index"
    assert resolver.unresolved_output_labels(MODEL_SHA) == ("Mystery bird",)
    coverage = resolver.model_species_coverage(MODEL_SHA)
    assert coverage is not None
    assert coverage.unresolved_outputs == 1
