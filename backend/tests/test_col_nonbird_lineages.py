"""Non-bird lineages from the pinned Catalogue of Life COL26.7 export.

The 7,865 resolved non-bird model classes and the non-bird Garden animal classes
all belong to real Catalogue of Life higher-rank concepts. Extracting their
ancestor chains from the same SHA-256 pinned ColDP archive keeps provenance
intact, shares the Animalia-to-Tetrapoda trunk with birds, keeps cross-kingdom
homonyms separate, and never invents missing ranks or divergence dates.
"""

import hashlib
import json
import sqlite3
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import build_species_catalog_seed as seed_builder  # noqa: E402
from app.repositories.garden_catalog import GardenCatalog  # noqa: E402
from app.services.species_catalog_importer import import_release  # noqa: E402
from app.services.species_provenance import load_source_manifest  # noqa: E402
from app.services.taxonomy_tree import TaxonomyTree  # noqa: E402
from tests.test_taxonomy_classification import _id, _manifest, _reference  # noqa: E402

ASSETS = Path(__file__).resolve().parents[1] / "app" / "assets"

COL_HEADER = "col:ID\tcol:parentID\tcol:status\tcol:rank\tcol:scientificName\tcol:authorship\n"


def _mini_col_zip(tmp_path: Path) -> tuple[Path, str]:
    rows = [
        # Shared Animalia -> Tetrapoda trunk matching COL_BIRD_LINEAGE
        ("CS5HF", "", "accepted", "domain", "Eukaryota", ""),
        ("N", "CS5HF", "accepted", "kingdom", "Animalia", ""),
        ("CH2", "N", "accepted", "phylum", "Chordata", ""),
        ("8V4V3", "CH2", "accepted", "subphylum", "Vertebrata", ""),
        ("8V4V5", "8V4V3", "accepted", "infraphylum", "Gnathostomata", ""),
        ("8VVWB", "8V4V5", "accepted", "parvphylum", "Osteichthyes", ""),
        ("9CK8W", "8VVWB", "accepted", "megaclass", "Tetrapoda", ""),
        ("V2", "9CK8W", "accepted", "class", "Aves", ""),
        # Mammal lineage with intermediate ranks
        ("6224G", "9CK8W", "accepted", "class", "Mammalia", "Linnaeus, 1758"),
        ("6226C", "6224G", "accepted", "subclass", "Theria", ""),
        ("LG", "6226C", "accepted", "infraclass", "Eutheria", ""),
        ("VS", "LG", "accepted", "order", "Carnivora", "Bowdich, 1821"),
        ("4CT", "VS", "accepted", "suborder", "Caniformia", ""),
        ("C3K84", "4CT", "accepted", "family", "Canidae", "Fischer, 1817"),
        ("87C5", "C3K84", "accepted", "genus", "Vulpes", "Frisch, 1775"),
        ("5BSG3", "87C5", "accepted", "species", "Vulpes vulpes", "(Linnaeus, 1758)"),
        # Insect lineage with a genuine missing order in COL (no invented rank)
        ("RT", "N", "accepted", "phylum", "Arthropoda", ""),
        ("L2655", "RT", "accepted", "subphylum", "Hexapoda", ""),
        ("H6", "L2655", "accepted", "class", "Insecta", ""),
        ("8MP9P", "H6", "accepted", "superfamily", "Blaberoidea", ""),
        ("8MPBB", "8MP9P", "accepted", "family", "Blaberidae", ""),
        ("8MSXF", "8MPBB", "accepted", "genus", "Panchlora", ""),
        ("4C9XD", "8MSXF", "accepted", "species", "Panchlora nivea", "(Linnaeus, 1758)"),
        # Plantae cross-kingdom homonym for bird genus Prunella
        ("P", "CS5HF", "accepted", "kingdom", "Plantae", ""),
        ("TP", "P", "accepted", "phylum", "Tracheophyta", ""),
        ("MG", "TP", "accepted", "class", "Magnoliopsida", ""),
        ("LM", "MG", "accepted", "order", "Lamiales", ""),
        ("LF", "LM", "accepted", "family", "Lamiaceae", ""),
        ("8W2QN", "LF", "accepted", "genus", "Prunella", "L."),
        ("PL1", "8W2QN", "accepted", "species", "Prunella vulgaris", "L."),
    ]
    zip_path = tmp_path / "col_mini.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        body = COL_HEADER + "".join("\t".join(r) + "\n" for r in rows)
        archive.writestr("NameUsage.tsv", body)
    return zip_path, hashlib.sha256(zip_path.read_bytes()).hexdigest()


def _mini_col_concepts(tmp_path: Path, col_sha: str) -> Path:
    path = tmp_path / "col_nonbird_concepts.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "source": {"id": "catalogue-of-life", "version": "COL26.7", "export_sha256": col_sha},
                "concepts": [
                    {
                        "accepted_col_id": "5BSG3",
                        "accepted_scientific_name": "Vulpes vulpes",
                        "col_id": "5BSG3",
                        "col_status": "accepted",
                        "kingdom": "Animalia",
                        "label_class": "Mammalia",
                        "scientific_name": "Vulpes vulpes",
                    },
                    {
                        "accepted_col_id": "4C9XD",
                        "accepted_scientific_name": "Panchlora nivea",
                        "col_id": "4C9XD",
                        "col_status": "accepted",
                        "kingdom": "Animalia",
                        "label_class": "Insecta",
                        "scientific_name": "Panchlora nivea",
                    },
                    {
                        "accepted_col_id": "PL1",
                        "accepted_scientific_name": "Prunella vulgaris",
                        "col_id": "PL1",
                        "col_status": "accepted",
                        "kingdom": "Plantae",
                        "label_class": "Magnoliopsida",
                        "scientific_name": "Prunella vulgaris",
                    },
                ],
                "unresolved": [],
            }
        ),
        encoding="utf-8",
    )
    return path


def _manifest_for(tmp_path: Path, col_sha: str) -> Path:
    path = _manifest(tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    for source in payload["sources"]:
        if source["id"] == "catalogue-of-life":
            source["content_sha256"] = col_sha
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_extractor_walks_nonbird_ancestors_without_inventing_missing_ranks(tmp_path):
    import build_col_nonbird_lineages as lineage_builder

    col_zip, col_sha = _mini_col_zip(tmp_path)
    concepts = _mini_col_concepts(tmp_path, col_sha)
    manifest = _manifest_for(tmp_path, col_sha)
    output = tmp_path / "col_nonbird_lineages.json"

    payload = lineage_builder.build(
        col_zip, concepts, output, manifest_path=manifest, extra_class_names=("Mammalia", "Insecta")
    )

    assert payload["source"]["export_sha256"] == col_sha
    assert payload["counts"]["species_linked"] == 3
    assert payload["counts"]["missing_parents"] == 0
    assert payload["species_parents"] == {"4C9XD": "8MSXF", "5BSG3": "87C5", "PL1": "8W2QN"}
    taxa_by_id = {entry["col_id"]: entry for entry in payload["taxa"]}
    # Missing order on Panchlora nivea is kept as-is (Blaberidae -> Blaberoidea -> Insecta).
    assert taxa_by_id["8MPBB"]["parent_col_id"] == "8MP9P"
    assert taxa_by_id["8MP9P"]["parent_col_id"] == "H6"
    # Kingdoms stop at root (no domain row above kingdom).
    assert taxa_by_id["N"]["parent_col_id"] is None
    assert taxa_by_id["P"]["parent_col_id"] is None
    assert "CS5HF" not in taxa_by_id


def test_extractor_refuses_unpinned_col_export(tmp_path):
    import build_col_nonbird_lineages as lineage_builder

    col_zip, _ = _mini_col_zip(tmp_path)
    concepts = _mini_col_concepts(tmp_path, "a" * 64)
    manifest = _manifest_for(tmp_path, "b" * 64)

    with pytest.raises(SystemExit, match="[Pp]rovenance"):
        lineage_builder.build(col_zip, concepts, tmp_path / "out.json", manifest_path=manifest)


def test_seed_links_nonbird_species_to_animalia_and_keeps_homonyms_separate(tmp_path):
    import build_col_nonbird_lineages as lineage_builder

    col_zip, col_sha = _mini_col_zip(tmp_path)
    concepts = _mini_col_concepts(tmp_path, col_sha)
    manifest = _manifest_for(tmp_path, col_sha)
    lineages = tmp_path / "col_nonbird_lineages.json"
    lineage_builder.build(
        col_zip, concepts, lineages, manifest_path=manifest, extra_class_names=("Mammalia", "Insecta")
    )

    seed = tmp_path / "seed.db"
    seed_builder.build(
        _reference(tmp_path),
        seed,
        manifest_path=manifest,
        col_concepts_path=concepts,
        col_lineages_path=lineages,
    )

    tree = TaxonomyTree(seed)
    fox_lineage = tree.lineage(_id(seed, "Vulpes vulpes"))
    assert [(t.rank, t.scientific_name) for t in fox_lineage if t.principal] == [
        ("kingdom", "Animalia"),
        ("phylum", "Chordata"),
        ("class", "Mammalia"),
        ("order", "Carnivora"),
        ("family", "Canidae"),
        ("genus", "Vulpes"),
        ("species", "Vulpes vulpes"),
    ]
    assert fox_lineage[-1].authorship is None or isinstance(fox_lineage[-1].authorship, str)

    # Shared Animalia and Chordata rows between birds and mammals (no duplicates).
    bird_lineage = tree.lineage(_id(seed, "Prunella modularis"))
    assert fox_lineage[0].taxon_id == bird_lineage[0].taxon_id
    assert fox_lineage[1].taxon_id == bird_lineage[1].taxon_id

    # Genuine missing order in COL is preserved without inventing an order row.
    roach_lineage = tree.lineage(_id(seed, "Panchlora nivea"))
    assert [t.rank for t in roach_lineage if t.principal] == [
        "kingdom",
        "phylum",
        "class",
        "family",
        "genus",
        "species",
    ]

    # Plant Prunella and bird Prunella stay separate catalogue taxa.
    plant_lineage = tree.lineage(_id(seed, "Prunella vulgaris"))
    assert plant_lineage[0].scientific_name == "Plantae"
    assert plant_lineage[-2].scientific_name == "Prunella"
    assert bird_lineage[-2].scientific_name == "Prunella"
    assert plant_lineage[-2].taxon_id != bird_lineage[-2].taxon_id


def test_garden_catalog_binds_animalia_homonyms_and_keeps_chordata_lineage(tmp_path):
    import build_col_nonbird_lineages as lineage_builder

    col_zip, col_sha = _mini_col_zip(tmp_path)
    concepts = _mini_col_concepts(tmp_path, col_sha)
    manifest = _manifest_for(tmp_path, col_sha)
    lineages = tmp_path / "col_nonbird_lineages.json"
    lineage_builder.build(
        col_zip, concepts, lineages, manifest_path=manifest, extra_class_names=("Mammalia", "Insecta")
    )

    seed = tmp_path / "seed.db"
    seed_builder.build(
        _reference(tmp_path),
        seed,
        manifest_path=manifest,
        col_concepts_path=concepts,
        col_lineages_path=lineages,
    )

    garden = GardenCatalog(seed)
    garden.initialize()
    bundle = garden.load()

    # SpeciesNet bird genus `Prunella` must bind to IOC bird Prunella, never plant Prunella.
    prunella_sn = next(
        t for t in bundle["taxonomy"] if t["ranks"] == ["aves", "passeriformes", "prunellidae", "prunella", ""]
    )
    bird_genus_id = TaxonomyTree(seed).lineage(_id(seed, "Prunella modularis"))[-2].taxon_id
    assert bundle["bindings"][prunella_sn["id"]] == bird_genus_id

    # Red fox keeps its COL Chordata lineage back to Animalia.
    fox_sn = next(t for t in bundle["taxonomy"] if t["ranks"][3:] == ["vulpes", "vulpes"])
    fox_lineage = TaxonomyTree(seed).lineage(bundle["bindings"][fox_sn["id"]])
    assert [(t.rank, t.scientific_name) for t in fox_lineage if t.principal] == [
        ("kingdom", "Animalia"),
        ("phylum", "Chordata"),
        ("class", "Mammalia"),
        ("order", "Carnivora"),
        ("family", "Canidae"),
        ("genus", "Vulpes"),
        ("species", "Vulpes vulpes"),
    ]


def test_release_import_upgrades_existing_garden_mammal_lineage_without_duplicating_mammalia(tmp_path):
    import build_col_nonbird_lineages as lineage_builder

    col_zip, col_sha = _mini_col_zip(tmp_path)
    concepts = _mini_col_concepts(tmp_path, col_sha)
    manifest = _manifest_for(tmp_path, col_sha)
    lineages = tmp_path / "col_nonbird_lineages.json"
    lineage_builder.build(
        col_zip, concepts, lineages, manifest_path=manifest, extra_class_names=("Mammalia", "Insecta")
    )

    # Live install started from the older seed (no COL non-bird lineages) and initialised Garden.
    reference = _reference(tmp_path)
    live = tmp_path / "live.db"
    seed_builder.build(reference, live, manifest_path=manifest, col_concepts_path=concepts)
    GardenCatalog(live).initialize()

    # Now a newer seed release arrives carrying COL non-bird lineages.
    bundle = tmp_path / "bundle.db"
    seed_builder.build(
        reference,
        bundle,
        manifest_path=manifest,
        col_concepts_path=concepts,
        col_lineages_path=lineages,
    )
    result = import_release(bundle, live)
    assert result.status == "imported"

    with sqlite3.connect(live) as db:
        mammal_rows = db.execute(
            "SELECT DISTINCT s.species_id FROM species s JOIN species_concepts c USING(species_id)"
            " WHERE s.rank = 'class' AND c.scientific_name = 'Mammalia'"
        ).fetchall()
    assert len(mammal_rows) == 1

    fox_lineage = TaxonomyTree(live).lineage(_id(live, "Vulpes vulpes"))
    assert [(t.rank, t.scientific_name) for t in fox_lineage if t.principal][:3] == [
        ("kingdom", "Animalia"),
        ("phylum", "Chordata"),
        ("class", "Mammalia"),
    ]


def test_committed_col_lineages_asset_matches_manifest_and_links_all_nonbirds(tmp_path):
    lineages_path = ASSETS / "col_nonbird_lineages.json"
    assert lineages_path.is_file()
    payload = json.loads(lineages_path.read_text(encoding="utf-8"))
    sources = load_source_manifest()
    assert payload["source"]["export_sha256"] == sources["catalogue-of-life"].content_sha256
    assert payload["source"]["version"] == sources["catalogue-of-life"].version
    assert payload["counts"]["species_linked"] == 7865
    assert payload["counts"]["missing_parents"] == 0

    seed = tmp_path / "full_with_lineages.db"
    seed_builder.build(
        ASSETS / "species_reference.db",
        seed,
        col_concepts_path=ASSETS / "col_nonbird_concepts.json",
        col_lineages_path=lineages_path,
    )
    with sqlite3.connect(seed) as db:
        unparented_species = db.execute(
            "SELECT COUNT(*) FROM species WHERE rank = 'species' AND parent_species_id IS NULL"
        ).fetchone()[0]
    assert unparented_species == 0

    tree = TaxonomyTree(seed)
    for class_name, expected_phylum in (
        ("Mammalia", "Chordata"),
        ("Reptilia", "Chordata"),
        ("Amphibia", "Chordata"),
        ("Aves", "Chordata"),
        ("Insecta", "Arthropoda"),
        ("Arachnida", "Arthropoda"),
        ("Diplopoda", "Arthropoda"),
        ("Malacostraca", "Arthropoda"),
        ("Gastropoda", "Mollusca"),
    ):
        with sqlite3.connect(seed) as db:
            cid = db.execute(
                "SELECT s.species_id FROM species s JOIN species_concepts c USING(species_id)"
                " WHERE s.rank = 'class' AND c.scientific_name = ?",
                (class_name,),
            ).fetchone()[0]
        principal_names = [(t.rank, t.scientific_name) for t in tree.lineage(cid) if t.principal]
        assert principal_names == [
            ("kingdom", "Animalia"),
            ("phylum", expected_phylum),
            ("class", class_name),
        ]
