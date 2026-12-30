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
