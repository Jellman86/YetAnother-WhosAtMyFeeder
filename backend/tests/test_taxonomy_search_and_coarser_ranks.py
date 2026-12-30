"""Taxonomy tree search (common, scientific, synonym) and coarser-than-species lineage routes."""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import build_species_catalog_seed as seed_builder  # noqa: E402
from app.auth import AuthContext, AuthLevel, get_auth_context_with_legacy  # noqa: E402
from app.config import settings  # noqa: E402
from app.main import app  # noqa: E402
from app.routers import taxonomy as taxonomy_router  # noqa: E402
from app.services.species_catalog_resolver import SpeciesCatalogResolver  # noqa: E402
from app.services.taxonomy_tree import TaxonomyTree  # noqa: E402
from tests.test_col_nonbird_lineages import (  # noqa: E402
    _manifest_for,
    _mini_col_concepts,
    _mini_col_zip,
)
from tests.test_taxonomy_classification import _id, _reference  # noqa: E402


@pytest.fixture
def rich_seed(tmp_path):
    """Catalogue with birds, mammals, insects, cross-kingdom homonym Prunella, synonyms, and Russian names."""
    import build_col_nonbird_lineages as lineage_builder

    col_zip, col_sha = _mini_col_zip(tmp_path)
    concepts = _mini_col_concepts(tmp_path, col_sha)
    manifest = _manifest_for(tmp_path, col_sha)
    lineages = tmp_path / "col_nonbird_lineages.json"
    lineage_builder.build(
        col_zip, concepts, lineages, manifest_path=manifest, extra_class_names=("Mammalia", "Insecta")
    )

    output = tmp_path / "species_catalog.db"
    seed_builder.build(
        _reference(tmp_path),
        output,
        manifest_path=manifest,
        col_concepts_path=concepts,
        col_lineages_path=lineages,
    )
    with sqlite3.connect(output) as db:
        parus_major = _id(output, "Parus major")
        db.execute(
            "INSERT INTO species_names (species_id, language_tag, name, name_kind, preferred, provider, source_release)"
            " VALUES (?, 'ru', 'Большая синица', 'vernacular', 1, 'ioc-world-bird-list', '14.2')",
            (parus_major,),
        )
        db.execute(
            "INSERT INTO species_names (species_id, language_tag, name, name_kind, preferred, provider, source_release)"
            " VALUES (?, 'fr', 'Mésange charbonnière', 'vernacular', 1, 'ioc-world-bird-list', '14.2')",
            (parus_major,),
        )
        # Recorded synonym for Dunnock so synonym search lands on the exact same taxon.
        dunnock = _id(output, "Prunella modularis")
        db.execute(
            "INSERT INTO species_aliases (alias, alias_kind, species_id, resolution, source)"
            " VALUES ('Motacilla modularis', 'synonym', ?, 'resolved', 'catalogue-of-life')",
            (dunnock,),
        )
    return output


@pytest.fixture
def client(rich_seed, monkeypatch):
    tree = TaxonomyTree(rich_seed)
    resolver = SpeciesCatalogResolver(rich_seed)
    monkeypatch.setattr(taxonomy_router, "taxonomy_tree", tree)
    monkeypatch.setattr(taxonomy_router, "species_catalog_resolver", resolver)
    state = {"auth": AuthContext(auth_level=AuthLevel.OWNER)}
    app.dependency_overrides[get_auth_context_with_legacy] = lambda: state["auth"]
    try:
        test_client = TestClient(app)
        test_client.auth_state = state  # type: ignore[attr-defined]
        yield test_client
    finally:
        app.dependency_overrides.pop(get_auth_context_with_legacy, None)


def test_common_scientific_and_synonym_search_reach_the_same_taxon(client, rich_seed):
    dunnock_id = _id(rich_seed, "Prunella modularis")

    by_common = client.get("/api/taxonomy/search", params={"q": "Dunnock"})
    by_scientific = client.get("/api/taxonomy/search", params={"q": "Prunella modularis"})
    by_synonym = client.get("/api/taxonomy/search", params={"q": "Motacilla modularis"})

    assert by_common.status_code == 200
    assert by_scientific.status_code == 200
    assert by_synonym.status_code == 200
    assert by_common.headers.get("Cache-Control") == "private, no-store"

    assert by_common.json()["results"][0]["taxon"]["taxon_id"] == dunnock_id
    assert by_common.json()["results"][0]["matched_kind"] == "common"
    assert by_scientific.json()["results"][0]["taxon"]["taxon_id"] == dunnock_id
    assert by_scientific.json()["results"][0]["matched_kind"] == "scientific"
    assert by_synonym.json()["results"][0]["taxon"]["taxon_id"] == dunnock_id
    assert by_synonym.json()["results"][0]["matched_kind"] == "synonym"


def test_localized_and_higher_rank_search_reach_the_same_taxon(client, rich_seed):
    parus_major_id = _id(rich_seed, "Parus major")
    paridae_id = _id(rich_seed, "Paridae")
    passeriformes_id = _id(rich_seed, "Passeriformes")

    # Localized species name (accent-insensitive French and Russian) reaches Parus major.
    fr_hit = client.get("/api/taxonomy/search", params={"q": "mesange charbonniere"}, headers={"Accept-Language": "fr"})
    ru_hit = client.get("/api/taxonomy/search", params={"q": "Большая синица"}, headers={"Accept-Language": "ru"})
    assert fr_hit.json()["results"][0]["taxon"]["taxon_id"] == parus_major_id
    assert ru_hit.json()["results"][0]["taxon"]["taxon_id"] == parus_major_id

    # Localized and English higher-rank names reach the exact same family and order taxon_id.
    ru_family = client.get("/api/taxonomy/search", params={"q": "Синицевые"}, headers={"Accept-Language": "ru"})
    sci_family = client.get("/api/taxonomy/search", params={"q": "Paridae"}, headers={"Accept-Language": "ru"})
    assert ru_family.json()["results"][0]["taxon"]["taxon_id"] == paridae_id
    assert sci_family.json()["results"][0]["taxon"]["taxon_id"] == paridae_id

    en_order = client.get("/api/taxonomy/search", params={"q": "Perching Birds"}, headers={"Accept-Language": "en"})
    ru_order = client.get("/api/taxonomy/search", params={"q": "Воробьинообразные"}, headers={"Accept-Language": "ru"})
    sci_order = client.get("/api/taxonomy/search", params={"q": "Passeriformes"}, headers={"Accept-Language": "en"})
    assert en_order.json()["results"][0]["taxon"]["taxon_id"] == passeriformes_id
    assert ru_order.json()["results"][0]["taxon"]["taxon_id"] == passeriformes_id
    assert sci_order.json()["results"][0]["taxon"]["taxon_id"] == passeriformes_id


def test_search_scoped_to_root_id_stays_inside_that_subtree(client, rich_seed):
    aves_id = _id(rich_seed, "Aves")
    bird_prunella_id = TaxonomyTree(rich_seed).lineage(_id(rich_seed, "Prunella modularis"))[-2].taxon_id
    plant_prunella_id = TaxonomyTree(rich_seed).lineage(_id(rich_seed, "Prunella vulgaris"))[-2].taxon_id

    scoped = client.get("/api/taxonomy/search", params={"q": "Prunella", "root_id": aves_id})
    assert scoped.status_code == 200
    found_ids = [hit["taxon"]["taxon_id"] for hit in scoped.json()["results"]]
    assert bird_prunella_id in found_ids
    assert plant_prunella_id not in found_ids
    assert _id(rich_seed, "Prunella vulgaris") not in found_ids


def test_search_bounds_and_guest_access_enforcement(client, monkeypatch):
    assert client.get("/api/taxonomy/search", params={"q": ""}).status_code == 422
    assert client.get("/api/taxonomy/search", params={"q": "   "}).status_code == 422
    assert client.get("/api/taxonomy/search", params={"q": "a\x00b"}).status_code == 422
    assert client.get("/api/taxonomy/search", params={"q": "x" * 101}).status_code == 422
    assert client.get("/api/taxonomy/search", params={"q": "p", "limit": 0}).status_code == 422
    assert client.get("/api/taxonomy/search", params={"q": "p", "limit": 51}).status_code == 422

    capped = client.get("/api/taxonomy/search", params={"q": "p", "limit": 2})
    assert capped.status_code == 200
    assert len(capped.json()["results"]) == 2
    assert capped.json()["truncated"] is True

    client.auth_state["auth"] = AuthContext(auth_level=AuthLevel.GUEST)
    monkeypatch.setattr(settings.public_access, "enabled", False)
    assert client.get("/api/taxonomy/search", params={"q": "Dunnock"}).status_code == 403


def test_coarser_than_species_lineage_lookup_resolves_explicit_rank_and_disambiguates_kingdom(client, rich_seed):
    # Without rank, bare genus lookup remains species-only (404).
    assert client.get("/api/taxonomy/lineage", params={"scientific_name": "Prunella"}).status_code == 404

    # With explicit rank and no kingdom, cross-kingdom homonym Prunella fails closed (404).
    assert (
        client.get("/api/taxonomy/lineage", params={"scientific_name": "Prunella", "rank": "genus"}).status_code == 404
    )

    # With explicit rank and kingdom=Animalia, bird genus Prunella resolves cleanly at genus rank.
    genus = client.get(
        "/api/taxonomy/lineage",
        params={"scientific_name": "Prunella", "rank": "genus", "kingdom": "Animalia"},
    )
    assert genus.status_code == 200
    ranks = [(t["rank"], t["scientific_name"]) for t in genus.json()["lineage"] if t["principal"]]
    assert ranks == [
        ("kingdom", "Animalia"),
        ("phylum", "Chordata"),
        ("class", "Aves"),
        ("order", "Passeriformes"),
        ("family", "Prunellidae"),
        ("genus", "Prunella"),
    ]

    # Unambiguous family lookup resolves cleanly at family rank without needing kingdom.
    family = client.get(
        "/api/taxonomy/lineage",
        params={"scientific_name": "Canidae", "rank": "family"},
    )
    assert family.status_code == 200
    assert [(t["rank"], t["scientific_name"]) for t in family.json()["lineage"] if t["principal"]] == [
        ("kingdom", "Animalia"),
        ("phylum", "Chordata"),
        ("class", "Mammalia"),
        ("order", "Carnivora"),
        ("family", "Canidae"),
    ]

    # Class and kingdom identifications resolve at their own rank without forcing a species leaf.
    mammal_class = client.get(
        "/api/taxonomy/lineage",
        params={"scientific_name": "Mammalia", "rank": "class"},
    )
    assert mammal_class.status_code == 200
    assert mammal_class.json()["lineage"][-1]["rank"] == "class"
    assert mammal_class.json()["lineage"][-1]["scientific_name"] == "Mammalia"


def test_search_caches_normalized_index_and_invalidates_on_catalogue_changes(rich_seed, monkeypatch):
    tree = TaxonomyTree(rich_seed)
    dunnock_id = _id(rich_seed, "Prunella modularis")
    builds = 0
    original_build = TaxonomyTree._build_search_index

    def counting_build(connection, language):
        nonlocal builds
        builds += 1
        return original_build(connection, language)

    monkeypatch.setattr(TaxonomyTree, "_build_search_index", staticmethod(counting_build))

    # First query builds the index once; repeated queries in the same language reuse it.
    first = tree.search("Dunnock", language="en")
    second = tree.search("Prunella", language="en", root_id=_id(rich_seed, "Aves"))
    assert first.hits[0].taxon.taxon_id == dunnock_id
    assert second.hits
    assert builds == 1

    # Inserting an owner override invalidates the cached index automatically.
    with sqlite3.connect(rich_seed) as db:
        db.execute(
            "INSERT INTO species_name_overrides (species_id, language_tag, name) VALUES (?, 'en', 'Hedge Accentor')",
            (dunnock_id,),
        )
    after_insert = tree.search("Hedge Accentor", language="en")
    assert after_insert.hits and after_insert.hits[0].taxon.taxon_id == dunnock_id
    assert builds == 2

    # Updating the override in place to a same-length string still invalidates cleanly.
    with sqlite3.connect(rich_seed) as db:
        db.execute(
            "UPDATE species_name_overrides SET name = 'Briar Accentor' WHERE species_id = ? AND language_tag = 'en'",
            (dunnock_id,),
        )
    after_update = tree.search("Briar Accentor", language="en")
    assert after_update.hits and after_update.hits[0].taxon.taxon_id == dunnock_id
    assert builds == 3


def test_cached_search_stays_fast_on_large_catalogue(tmp_path):
    import time

    db_path = tmp_path / "large_catalog.db"
    with sqlite3.connect(db_path) as db:
        db.executescript(
            """
            CREATE TABLE species (
                species_id INTEGER PRIMARY KEY,
                rank TEXT NOT NULL,
                status TEXT NOT NULL,
                parent_species_id INTEGER,
                sequence INTEGER
            );
            CREATE TABLE species_concepts (
                id INTEGER PRIMARY KEY,
                species_id INTEGER NOT NULL,
                provider TEXT NOT NULL,
                provider_taxon_id TEXT NOT NULL,
                source_release TEXT NOT NULL,
                scientific_name TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'accepted',
                authorship TEXT
            );
            CREATE TABLE species_names (
                id INTEGER PRIMARY KEY,
                species_id INTEGER NOT NULL,
                language_tag TEXT NOT NULL,
                name TEXT NOT NULL,
                name_kind TEXT NOT NULL,
                preferred INTEGER NOT NULL DEFAULT 0,
                provider TEXT NOT NULL,
                source_release TEXT NOT NULL
            );
            CREATE TABLE species_aliases (
                id INTEGER PRIMARY KEY,
                alias TEXT NOT NULL,
                alias_kind TEXT NOT NULL,
                species_id INTEGER,
                resolution TEXT NOT NULL,
                source TEXT NOT NULL
            );
            CREATE TABLE species_name_overrides (
                id INTEGER PRIMARY KEY,
                species_id INTEGER NOT NULL,
                language_tag TEXT NOT NULL,
                name TEXT NOT NULL
            );
            """
        )
        # 1 kingdom -> 1 phylum -> 1 class -> 10 orders -> 100 families -> 500 genera -> 5,000 species.
        species_rows = [
            (1, "kingdom", "accepted", None, 1),
            (2, "phylum", "accepted", 1, 1),
            (3, "class", "accepted", 2, 1),
        ]
        concept_rows = [
            (1, "catalogue-of-life", "1", "1", "Animalia"),
            (2, "catalogue-of-life", "2", "1", "Chordata"),
            (3, "catalogue-of-life", "3", "1", "Aves"),
        ]
        name_rows = []
        next_id = 10
        order_ids = []
        for o in range(10):
            oid = next_id
            next_id += 1
            order_ids.append(oid)
            species_rows.append((oid, "order", "accepted", 3, o + 1))
            concept_rows.append((oid, "ioc-world-bird-list", f"o{o}", "14.2", f"Orderform{o}es"))
        family_ids = []
        for f in range(100):
            fid = next_id
            next_id += 1
            family_ids.append(fid)
            species_rows.append((fid, "family", "accepted", order_ids[f % 10], f + 1))
            concept_rows.append((fid, "ioc-world-bird-list", f"f{f}", "14.2", f"Famili{f}dae"))
            name_rows.append((fid, "en", f"Songbirds Group {f}", "vernacular", 1, "ioc-world-bird-list", "14.2"))
        genus_ids = []
        for g in range(500):
            gid = next_id
            next_id += 1
            genus_ids.append(gid)
            species_rows.append((gid, "genus", "accepted", family_ids[g % 100], g + 1))
            concept_rows.append((gid, "ioc-world-bird-list", f"g{g}", "14.2", f"Genusalpha{g}"))
        for s in range(5000):
            sid = next_id
            next_id += 1
            species_rows.append((sid, "species", "accepted", genus_ids[s % 500], s + 1))
            concept_rows.append((sid, "ioc-world-bird-list", f"s{s}", "14.2", f"Genusalpha{s % 500} sp{s}"))
            name_rows.append((sid, "en", f"Painted Finch {s}", "vernacular", 1, "ioc-world-bird-list", "14.2"))
        db.executemany("INSERT INTO species VALUES (?, ?, ?, ?, ?)", species_rows)
        db.executemany(
            "INSERT INTO species_concepts (species_id, provider, provider_taxon_id, source_release, scientific_name)"
            " VALUES (?, ?, ?, ?, ?)",
            concept_rows,
        )
        db.executemany(
            "INSERT INTO species_names (species_id, language_tag, name, name_kind, preferred, provider, source_release)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            name_rows,
        )

    tree = TaxonomyTree(db_path)
    # Warm the cache once.
    warm = tree.search("Painted Finch 42", language="en", root_id=3)
    assert warm.hits and warm.hits[0].taxon.scientific_name == "Genusalpha42 sp42"

    # Subsequent broad and narrow queries must stay fast (well under 50ms each).
    start = time.perf_counter()
    for query in ("a", "finch", "Genusalpha12", "Songbirds Group 7", "Aves", "Painted Finch 999") * 2:
        res = tree.search(query, language="en", root_id=3, limit=15)
        assert res.hits
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    per_query_ms = elapsed_ms / 12
    assert per_query_ms < 50.0, f"Expected cached search < 50ms/query, got {per_query_ms:.1f}ms"
