"""Higher-rank taxonomy localization across all 9 locales and issue #1231 regression coverage."""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import build_species_catalog_seed as seed_builder  # noqa: E402
from app.auth import AuthContext, AuthLevel, get_auth_context_with_legacy  # noqa: E402
from app.main import app  # noqa: E402
from app.routers import taxonomy as taxonomy_router  # noqa: E402
from app.services.species_catalog_resolver import SpeciesCatalogResolver  # noqa: E402
from app.services.taxonomy_tree import TaxonomyTree  # noqa: E402
from tests.test_taxonomy_classification import _col_concepts, _id, _manifest, _reference  # noqa: E402

ASSETS = Path(__file__).resolve().parents[1] / "app" / "assets"


@pytest.fixture
def seed_with_speciesnet_placeholders(tmp_path):
    """A catalogue reproducing #1231: IOC English families + SpeciesNet English order/class/genus placeholders."""
    output = tmp_path / "species_catalog.db"
    seed_builder.build(
        _reference(tmp_path),
        output,
        manifest_path=_manifest(tmp_path),
        col_concepts_path=_col_concepts(tmp_path),
    )
    connection = sqlite3.connect(output)
    try:
        for sci, name in (
            ("Aves", "bird"),
            ("Passeriformes", "passeriformes order"),
            ("Parus", "parus species"),
        ):
            tid = connection.execute(
                "SELECT species_id FROM species_concepts WHERE scientific_name = ?", (sci,)
            ).fetchone()[0]
            connection.execute(
                "INSERT OR IGNORE INTO species_names"
                " (species_id, language_tag, name, name_kind, preferred, provider, source_release)"
                " VALUES (?, 'en', ?, 'vernacular', 0, 'google-speciesnet', '4.0.3')",
                (tid, name),
            )
        # Add Russian species name for Great Tit, mimicking IOC multilingual export.
        parus_major = connection.execute(
            "SELECT species_id FROM species_concepts WHERE scientific_name = 'Parus major'"
        ).fetchone()[0]
        connection.execute(
            "INSERT INTO species_names (species_id, language_tag, name, name_kind, preferred, provider, source_release)"
            " VALUES (?, 'ru', 'Большая синица', 'vernacular', 1, 'ioc-world-bird-list', '14.2')",
            (parus_major,),
        )
        connection.commit()
    finally:
        connection.close()
    return output


def test_issue_1231_russian_lineage_localizes_higher_ranks_and_drops_placeholders(
    seed_with_speciesnet_placeholders, monkeypatch
):
    tree = TaxonomyTree(seed_with_speciesnet_placeholders)
    resolver = SpeciesCatalogResolver(seed_with_speciesnet_placeholders)
    monkeypatch.setattr(taxonomy_router, "taxonomy_tree", tree)
    monkeypatch.setattr(taxonomy_router, "species_catalog_resolver", resolver)
    app.dependency_overrides[get_auth_context_with_legacy] = lambda: AuthContext(auth_level=AuthLevel.OWNER)
    try:
        client = TestClient(app)
        ru_resp = client.get(
            "/api/taxonomy/lineage",
            params={"scientific_name": "Parus major"},
            headers={"Accept-Language": "ru"},
        )
        assert ru_resp.status_code == 200
        ru_by_rank = {t["rank"]: t["name"] for t in ru_resp.json()["lineage"] if t["principal"]}
        assert ru_by_rank["kingdom"] == "Животные"
        assert ru_by_rank["phylum"] == "Хордовые"
        assert ru_by_rank["class"] == "Птицы"
        assert ru_by_rank["order"] == "Воробьинообразные"
        assert ru_by_rank["family"] == "Синицевые"
        assert ru_by_rank["genus"] is None
        assert ru_by_rank["species"] == "Большая синица"

        # English must show real English order name ("Perching Birds"), never "Passeriformes Order".
        en_resp = client.get(
            "/api/taxonomy/lineage",
            params={"scientific_name": "Parus major"},
            headers={"Accept-Language": "en"},
        )
        assert en_resp.status_code == 200
        en_by_rank = {t["rank"]: t["name"] for t in en_resp.json()["lineage"] if t["principal"]}
        assert en_by_rank["order"] == "Perching Birds"
        assert en_by_rank["family"] == "Tits, Chickadees"
        assert en_by_rank["genus"] is None
    finally:
        app.dependency_overrides.pop(get_auth_context_with_legacy, None)


@pytest.mark.parametrize("lang", ["en", "de", "es", "fr", "it", "ja", "pt", "ru", "zh"])
def test_all_9_locales_get_localized_higher_rank_names(seed_with_speciesnet_placeholders, lang):
    tree = TaxonomyTree(seed_with_speciesnet_placeholders)
    lineage = tree.lineage(_id(seed_with_speciesnet_placeholders, "Parus major"), language=lang)
    by_rank = {t.rank: t.name for t in lineage if t.principal}
    for rank in ("kingdom", "phylum", "class", "order", "family"):
        assert by_rank[rank], f"Missing {rank} name for locale {lang}"
        assert "order" not in by_rank[rank].lower() or lang == "en"


def test_seed_builder_loads_localized_higher_rank_names_into_species_names(tmp_path):
    output = tmp_path / "seed_with_higher_names.db"
    seed_builder.build(
        _reference(tmp_path),
        output,
        manifest_path=_manifest(tmp_path),
        col_concepts_path=_col_concepts(tmp_path),
        higher_names_path=ASSETS / "higher_taxon_names.json",
    )
    tree = TaxonomyTree(output)
    paridae_id = _id(output, "Paridae")
    passeriformes_id = _id(output, "Passeriformes")

    # Stored directly in species_names so other_names() serves multilingual names for higher taxa too.
    other = tree.other_names(passeriformes_id, language="en")
    assert other is not None
    by_lang = {entry.language: entry.name for entry in other.names}
    assert by_lang["ru"] == "Воробьинообразные"
    assert by_lang["de"] == "Sperlingsvögel"
    assert by_lang["ja"] == "スズメ目"

    # IOC master English family name stays intact for Paridae.
    assert tree.lineage(paridae_id, language="en")[-1].name == "Tits, Chickadees"
    assert tree.lineage(paridae_id, language="ru")[-1].name == "Синицевые"


def test_owner_override_still_takes_precedence_over_higher_taxon_names(seed_with_speciesnet_placeholders):
    paridae_id = _id(seed_with_speciesnet_placeholders, "Paridae")
    with sqlite3.connect(seed_with_speciesnet_placeholders) as db:
        db.execute(
            "INSERT INTO species_name_overrides (species_id, language_tag, name) VALUES (?, 'ru', 'Мои синицы')",
            (paridae_id,),
        )
    tree = TaxonomyTree(seed_with_speciesnet_placeholders)
    assert tree.lineage(paridae_id, language="ru")[-1].name == "Мои синицы"


def test_all_ioc_bird_orders_and_families_have_complete_9_locale_names():
    from app.services.higher_taxon_names import SUPPORTED_LOCALES, higher_taxon_all_names

    ref = sqlite3.connect(f"file:{ASSETS / 'species_reference.db'}?mode=ro", uri=True)
    try:
        orders = [row[0] for row in ref.execute("SELECT DISTINCT order_name FROM taxon ORDER BY order_name")]
        families = [row[0] for row in ref.execute("SELECT name FROM family ORDER BY name")]
    finally:
        ref.close()

    assert len(orders) == 44
    assert len(families) == 254

    for order in orders:
        names = higher_taxon_all_names("order", order)
        assert set(names) == set(SUPPORTED_LOCALES), f"Incomplete locales for order {order}: {set(names)}"

    from tests.pure.test_higher_taxon_names import UNATTESTED_LOCALE_GAPS

    for family in families:
        names = higher_taxon_all_names("family", family)
        expected = set(SUPPORTED_LOCALES) - UNATTESTED_LOCALE_GAPS.get(("family", family), frozenset())
        assert set(names) == expected, f"Incomplete locales for family {family}: {set(names)}"
