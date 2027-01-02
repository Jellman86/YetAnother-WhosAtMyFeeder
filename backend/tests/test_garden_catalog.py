import gzip
import hashlib
import json
import sqlite3

import pytest

from app.repositories.garden_catalog import GardenCatalog, read_shipped_package
from app.services.species_catalog_migrations import upgrade_catalog


@pytest.fixture
def catalogue(tmp_path):
    path = tmp_path / "catalog.db"
    upgrade_catalog(path)
    return GardenCatalog(path)


def test_package_is_checksum_bound_and_has_every_ordered_output():
    raw, checksum = read_shipped_package()
    assert hashlib.sha256(raw).hexdigest() == checksum
    payload = json.loads(raw)
    assert len(payload["outputs"]) == 2498
    assert set(payload["model_sha256"]) == {"4.0.3a", "4.0.3b"}


def test_catalogue_import_is_idempotent_and_outputs_share_canonical_identity(catalogue):
    catalogue.initialize()
    first = catalogue.load()
    catalogue.initialize()
    second = catalogue.load()
    assert first == second
    assert set(first["bindings"]) == {v["id"] for v in [*first["outputs"], *first["taxonomy"]]}
    with sqlite3.connect(catalogue.path) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        for variant in ("4.0.3a", "4.0.3b"):
            assert (
                db.execute(
                    "SELECT COUNT(*) FROM model_output_taxa t JOIN model_artifacts a ON a.id=t.model_artifact_id "
                    "WHERE a.model_sha256=?",
                    (first["model_sha256"][variant],),
                ).fetchone()[0]
                == 2498
            )


def test_existing_species_and_owner_names_are_preserved(catalogue):
    with sqlite3.connect(catalogue.path) as db:
        db.execute("INSERT INTO species(species_id,rank,status) VALUES (123,'species','accepted')")
        db.execute(
            "INSERT INTO species_concepts(species_id,provider,provider_taxon_id,source_release,scientific_name) "
            "VALUES (123,'test','fox','1','Vulpes vulpes')"
        )
        db.execute("INSERT INTO species_name_overrides(species_id,language_tag,name) VALUES (123,'','Our fox')")
    catalogue.initialize()
    bundle = catalogue.load()
    fox = next(t for t in bundle["taxonomy"] if t["ranks"][3:] == ["vulpes", "vulpes"])
    assert bundle["bindings"][fox["id"]] == 123
    with sqlite3.connect(catalogue.path) as db:
        assert db.execute("SELECT name FROM species_name_overrides").fetchall() == [("Our fox",)]


def test_ambiguous_name_never_selects_an_arbitrary_existing_species(catalogue):
    with sqlite3.connect(catalogue.path) as db:
        for identity in (1, 2):
            db.execute("INSERT INTO species(species_id,rank,status) VALUES (?,'species','accepted')", (identity,))
            db.execute(
                "INSERT INTO species_concepts(species_id,provider,provider_taxon_id,source_release,scientific_name) "
                "VALUES (?,'test',?,'1','Vulpes vulpes')",
                (identity, str(identity)),
            )
    catalogue.initialize()
    bundle = catalogue.load()
    fox = next(t for t in bundle["taxonomy"] if t["ranks"][3:] == ["vulpes", "vulpes"])
    assert bundle["bindings"][fox["id"]] is None


def test_tampered_package_is_refused_before_catalogue_writes(catalogue, tmp_path):
    raw, _ = read_shipped_package()
    data = json.loads(raw)
    data["outputs"].reverse()
    source = tmp_path / "altered.json.gz"
    source.write_bytes(gzip.compress(json.dumps(data).encode()))
    with pytest.raises(ValueError, match="checksum"):
        catalogue.initialize(source)
    with sqlite3.connect(catalogue.path) as db:
        assert db.execute("SELECT COUNT(*) FROM garden_model_packages").fetchone()[0] == 0


def test_existing_display_name_is_not_shadowed_by_lower_priority_model_name(catalogue):
    from app.services.species_names import SpeciesNameLookup

    with sqlite3.connect(catalogue.path) as db:
        db.execute("INSERT INTO species(species_id,rank,status) VALUES (123,'species','accepted')")
        db.execute(
            "INSERT INTO species_concepts(species_id,provider,provider_taxon_id,source_release,scientific_name) "
            "VALUES (123,'test','fox','1','Vulpes vulpes')"
        )
        db.execute(
            "INSERT INTO species_names(species_id,language_tag,name,name_kind,preferred,provider,source_release) "
            "VALUES (123,'en','Existing fox name','vernacular',1,'test','1')"
        )
    catalogue.initialize()
    assert SpeciesNameLookup(catalogue.path).display_names([123], language="en") == {123: "Existing fox name"}


def test_new_garden_species_has_canonical_parent_chain(catalogue):
    catalogue.initialize()
    bundle = catalogue.load()
    fox = next(t for t in bundle["taxonomy"] if t["ranks"][3:] == ["vulpes", "vulpes"])
    with sqlite3.connect(catalogue.path) as db:
        chain = db.execute(
            """WITH RECURSIVE lineage(id,parent,rank) AS (
            SELECT species_id,parent_species_id,rank FROM species WHERE species_id=? UNION ALL
            SELECT s.species_id,s.parent_species_id,s.rank FROM species s JOIN lineage l ON s.species_id=l.parent)
            SELECT rank FROM lineage""",
            (bundle["bindings"][fox["id"]],),
        ).fetchall()
    assert chain == [("species",), ("genus",), ("family",), ("order",), ("class",), ("kingdom",)]


def test_catalogue_migration_roundtrip_reuses_durable_species_and_model_identities(catalogue):
    from app.services.species_catalog_migrations import downgrade_catalog

    catalogue.initialize()
    before = catalogue.load()
    downgrade_catalog(catalogue.path)
    upgrade_catalog(catalogue.path)
    catalogue.initialize()
    assert catalogue.load() == before
    with sqlite3.connect(catalogue.path) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("SELECT COUNT(*) FROM model_artifacts").fetchone() == (2,)


def _ranks_up(path, species_id):
    with sqlite3.connect(path) as db:
        return db.execute(
            """WITH RECURSIVE lineage(id,parent,rank) AS (
            SELECT species_id,parent_species_id,rank FROM species WHERE species_id=? UNION ALL
            SELECT s.species_id,s.parent_species_id,s.rank FROM species s JOIN lineage l ON s.species_id=l.parent)
            SELECT rank FROM lineage""",
            (species_id,),
        ).fetchall()


def _existing_species_without_parent(path, species_id, scientific_name):
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO species(species_id,rank,status) VALUES (?,'species','accepted')", (species_id,))
        db.execute(
            "INSERT INTO species_concepts(species_id,provider,provider_taxon_id,source_release,scientific_name) "
            "VALUES (?,'catalogue-of-life',?,'COL26.7',?)",
            (species_id, str(species_id), scientific_name),
        )


def test_existing_species_without_a_parent_joins_its_garden_lineage(catalogue):
    _existing_species_without_parent(catalogue.path, 123, "Vulpes vulpes")
    catalogue.initialize()
    assert _ranks_up(catalogue.path, 123) == [
        ("species",),
        ("genus",),
        ("family",),
        ("order",),
        ("class",),
        ("kingdom",),
    ]


def test_an_initialised_catalogue_repairs_a_missing_parent_on_the_next_start(catalogue):
    catalogue.initialize()
    bundle = catalogue.load()
    fox = next(t for t in bundle["taxonomy"] if t["ranks"][3:] == ["vulpes", "vulpes"])
    fox_id = bundle["bindings"][fox["id"]]
    with sqlite3.connect(catalogue.path) as db:
        db.execute("UPDATE species SET parent_species_id=NULL WHERE species_id=?", (fox_id,))
    catalogue.initialize()
    assert _ranks_up(catalogue.path, fox_id)[:2] == [("species",), ("genus",)]
    assert catalogue.load() == bundle


def test_an_existing_parent_is_never_rewritten(catalogue):
    _existing_species_without_parent(catalogue.path, 123, "Vulpes vulpes")
    with sqlite3.connect(catalogue.path) as db:
        db.execute("INSERT INTO species(species_id,rank,status) VALUES (900,'genus','accepted')")
        db.execute("UPDATE species SET parent_species_id=900 WHERE species_id=123")
    catalogue.initialize()
    with sqlite3.connect(catalogue.path) as db:
        assert db.execute("SELECT parent_species_id FROM species WHERE species_id=123").fetchone() == (900,)


def test_a_garden_animal_lineage_reads_with_cased_names_and_no_placeholder_genus_name(catalogue):
    from app.services.taxonomy_tree import TaxonomyTree

    catalogue.initialize()
    bundle = catalogue.load()
    fox = next(t for t in bundle["taxonomy"] if t["ranks"][3:] == ["vulpes", "vulpes"])
    lineage = TaxonomyTree(catalogue.path).lineage(bundle["bindings"][fox["id"]], language="en")
    labels = {taxon.rank: (taxon.scientific_name, taxon.name) for taxon in lineage}
    assert labels["class"] == ("Mammalia", "Mammal")
    assert labels["genus"] == ("Vulpes", None)
    assert labels["species"] == ("Vulpes vulpes", "Red Fox")


def test_garden_artifacts_report_complete_and_ready_on_new_and_existing_installs(catalogue):
    from app.services.species_catalog_status import SpeciesCatalogStatus

    catalogue.initialize()
    status_svc = SpeciesCatalogStatus(catalogue.path)
    artifacts = {a["registry_id"]: a for a in status_svc.status()["artifacts"]}
    assert set(artifacts) == {"garden/speciesnet-4.0.3a", "garden/speciesnet-4.0.3b"}
    for registry_id, artifact in artifacts.items():
        assert artifact["activation_verdict"] == "ready", (registry_id, artifact)
        assert artifact["structural_ready"] is True
        assert artifact["taxonomy_complete"] is True
        assert artifact["complete"] is True
        assert artifact["unresolved_outputs"] == 0

    with sqlite3.connect(catalogue.path) as db:
        before_mappings = db.execute(
            "SELECT model_artifact_id, output_index, class_kind, species_id"
            " FROM model_output_taxa ORDER BY model_artifact_id, output_index"
        ).fetchall()
        blank_count = db.execute("SELECT COUNT(*) FROM model_output_taxa WHERE TRIM(source_label) = ''").fetchone()[0]
        assert blank_count == 0

        # Simulate an install upgraded from v2.27.0 that already stored empty source_labels
        # for the four SpeciesNet outputs whose common name is blank.
        db.execute("UPDATE model_output_taxa SET source_label = '' WHERE output_index IN (59, 345, 1473, 1953)")
        db.commit()

    status_svc.invalidate()
    upgraded = {a["registry_id"]: a for a in status_svc.status()["artifacts"]}
    for registry_id, artifact in upgraded.items():
        assert artifact["activation_verdict"] == "ready", (registry_id, artifact)
        assert artifact["structural_ready"] is True
        assert artifact["taxonomy_complete"] is True
        assert artifact["complete"] is True

    # Re-initialising repairs the blank labels without changing any output-to-species mapping.
    catalogue.initialize()
    with sqlite3.connect(catalogue.path) as db:
        after_mappings = db.execute(
            "SELECT model_artifact_id, output_index, class_kind, species_id"
            " FROM model_output_taxa ORDER BY model_artifact_id, output_index"
        ).fetchall()
        assert after_mappings == before_mappings
        assert db.execute("SELECT COUNT(*) FROM model_output_taxa WHERE TRIM(source_label) = ''").fetchone()[0] == 0

        # A truly missing row or an unmapped row is still reported.
        id_a, id_b = (
            db.execute("SELECT id FROM model_artifacts WHERE registry_id = 'garden/speciesnet-4.0.3a'").fetchone()[0],
            db.execute("SELECT id FROM model_artifacts WHERE registry_id = 'garden/speciesnet-4.0.3b'").fetchone()[0],
        )
        db.execute("DELETE FROM model_output_taxa WHERE model_artifact_id = ? AND output_index = 59", (id_a,))
        db.execute(
            "UPDATE model_output_taxa SET class_kind = 'unknown', species_id = NULL"
            " WHERE model_artifact_id = ? AND output_index = 345",
            (id_b,),
        )
        db.commit()

    status_svc.invalidate()
    broken = {a["registry_id"]: a for a in status_svc.status()["artifacts"]}
    assert broken["garden/speciesnet-4.0.3a"]["activation_verdict"] == "incomplete_rows"
    assert broken["garden/speciesnet-4.0.3a"]["structural_ready"] is False
    assert broken["garden/speciesnet-4.0.3b"]["unresolved_outputs"] == 1
    assert broken["garden/speciesnet-4.0.3b"]["taxonomy_complete"] is False
    assert broken["garden/speciesnet-4.0.3b"]["complete"] is False

    # And an unmapped row with a blank label fails structural readiness too.
    with sqlite3.connect(catalogue.path) as db:
        db.execute(
            "UPDATE model_output_taxa SET source_label = '' WHERE model_artifact_id = ? AND output_index = 345",
            (id_b,),
        )
        db.commit()

    status_svc.invalidate()
    broken_blank = {a["registry_id"]: a for a in status_svc.status()["artifacts"]}
    assert broken_blank["garden/speciesnet-4.0.3b"]["activation_verdict"] == "incomplete_rows"
    assert broken_blank["garden/speciesnet-4.0.3b"]["structural_ready"] is False
