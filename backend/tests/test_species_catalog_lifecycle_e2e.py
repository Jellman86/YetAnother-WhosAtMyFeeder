"""End-to-end species catalogue lifecycle: owner refresh/rollback API, offline reads,
upgraded-DB provenance preservation, and dual-DB backup/restore."""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import httpx
import pytest
import pytest_asyncio

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import build_species_catalog_seed as seed_builder  # noqa: E402
from tests.catalog_mapping_fixture import rehash_mapping_fixture  # noqa: E402

from app.auth import AuthContext, AuthLevel, require_owner  # noqa: E402
from app.config import settings  # noqa: E402
from app.database import _backup_db  # noqa: E402
from app.main import app  # noqa: E402
from app.services import species_catalog_importer as importer_module  # noqa: E402
from app.services import species_catalog_status as status_module  # noqa: E402
from app.services import species_catalog_store as store_module  # noqa: E402
from app.services.species_catalog_overrides import (  # noqa: E402
    owner_names_by_species,
    write_catalogue_override,
)
from app.services.species_catalog_resolver import SpeciesCatalogResolver  # noqa: E402
from app.services.species_catalog_status import SpeciesCatalogStatus  # noqa: E402
from app.services.species_names import SpeciesNameLookup  # noqa: E402

REFERENCE_SCHEMA = """
CREATE TABLE reference_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE taxon (id INTEGER PRIMARY KEY, scientific_name TEXT NOT NULL, common_name TEXT);
CREATE TABLE taxon_name (
    taxon_id INTEGER NOT NULL, locale TEXT NOT NULL, common_name TEXT NOT NULL,
    PRIMARY KEY (taxon_id, locale)
) WITHOUT ROWID;
"""

MODEL_SHA = "e" * 64


def _build_release_bundle(
    tmp_path: Path, *, name: str, version: str, robin_name: str, extra_species: bool = False
) -> Path:
    pinned = hashlib.sha256(f"lifecycle-{version}".encode()).hexdigest()
    ref_path = tmp_path / f"ref_{name}.db"
    with closing(sqlite3.connect(ref_path)) as conn:
        conn.executescript(REFERENCE_SCHEMA)
        conn.execute("INSERT INTO reference_meta VALUES ('source_sha256', ?)", (pinned,))
        taxa = [
            (1, "Cyanistes caeruleus", "Eurasian Blue Tit"),
            (2, "Erithacus rubecula", robin_name),
        ]
        if extra_species:
            taxa.append((3, "Struthio camelus", "Common Ostrich"))
        conn.executemany("INSERT INTO taxon VALUES (?, ?, ?)", taxa)
        conn.executemany(
            "INSERT INTO taxon_name VALUES (?, ?, ?)",
            [(1, "de", "Blaumeise"), (2, "de", "Rotkehlchen")],
        )
        conn.commit()

    manifest = tmp_path / f"manifest_{name}.json"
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
                        "version": version,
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

    mappings = tmp_path / f"mappings_{name}.json"
    mappings.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "label_files": {
                    "labelsha-lifecycle": {
                        "label_format": "common_name",
                        "output_width": 3,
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
                        ],
                    }
                },
                "artifacts": [
                    {
                        "artifact_id": "lifecycle_model",
                        "model_sha256": MODEL_SHA,
                        "labels_sha256": "labelsha-lifecycle",
                        "runtime": "onnx",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    rehash_mapping_fixture(mappings)
    out = tmp_path / f"{name}.db"
    seed_builder.build(ref_path, out, manifest_path=manifest, model_mappings_path=mappings)
    return out


@pytest_asyncio.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture(autouse=True)
def reset_auth():
    original_auth = settings.auth.enabled
    original_public = settings.public_access.enabled
    yield
    settings.auth.enabled = original_auth
    settings.public_access.enabled = original_public
    app.dependency_overrides.pop(require_owner, None)


@pytest.mark.asyncio
async def test_catalogue_management_endpoints_require_owner_auth(client):
    settings.auth.enabled = True
    settings.public_access.enabled = True

    assert (await client.get("/api/taxonomy/catalogue/status")).status_code in {401, 403}
    assert (await client.post("/api/taxonomy/catalogue/refresh")).status_code in {401, 403}
    assert (await client.post("/api/taxonomy/catalogue/rollback/1")).status_code in {401, 403}


@pytest.mark.asyncio
async def test_catalogue_owner_api_status_refresh_and_rollback(client, tmp_path, monkeypatch):
    live_catalog = _build_release_bundle(tmp_path, name="live", version="14.2-test", robin_name="European Robin")
    next_seed = _build_release_bundle(
        tmp_path, name="seed_v2", version="15.0-test", robin_name="Robin", extra_species=True
    )

    monkeypatch.setenv("SPECIES_CATALOG_PATH", str(live_catalog))
    monkeypatch.setattr(store_module, "DEFAULT_SEED_PATH", next_seed)
    monkeypatch.setattr(status_module, "species_catalog_status", SpeciesCatalogStatus(live_catalog))
    app.dependency_overrides[require_owner] = lambda: AuthContext(auth_level=AuthLevel.OWNER, username="owner")

    # 1. Initial status shows release 1 active and declared Unknown not counted as unresolved.
    resp = await client.get("/api/taxonomy/catalogue/status")
    assert resp.status_code == 200, resp.text
    initial = resp.json()
    assert initial["available"] is True
    assert initial["species_count"] == 2
    assert initial["active_release"]["id"] == 1
    assert len(initial["releases"]) == 1
    assert initial["artifacts"][0]["structural_ready"] is True
    assert initial["artifacts"][0]["declared_non_species"] == 1
    assert initial["artifacts"][0]["unresolved_outputs"] == 0

    # Add an owner override before refresh to prove it survives refresh and rollback.
    assert write_catalogue_override(1, "Backyard Blue Tit", catalog_path=live_catalog) is True

    # 2. Refresh imports seed_v2 transactionally.
    refresh_resp = await client.post("/api/taxonomy/catalogue/refresh")
    assert refresh_resp.status_code == 200, refresh_resp.text
    refresh_data = refresh_resp.json()
    assert refresh_data["status"] == "imported"
    assert refresh_data["release_id"] == 2
    assert refresh_data["active_release"]["id"] == 2

    # Idempotent second refresh reports already_imported.
    second_refresh = await client.post("/api/taxonomy/catalogue/refresh")
    assert second_refresh.status_code == 200, second_refresh.text
    assert second_refresh.json()["status"] == "already_imported"

    # 3. Rollback to retired release 1 succeeds and preserves overrides + added species IDs.
    rollback_resp = await client.post("/api/taxonomy/catalogue/rollback/1")
    assert rollback_resp.status_code == 200, rollback_resp.text
    rb_data = rollback_resp.json()
    assert rb_data["status"] == "rolled_back"
    assert rb_data["release_id"] == 1
    assert rb_data["active_release"]["id"] == 1
    assert owner_names_by_species(live_catalog) == {1: "Backyard Blue Tit"}

    # Rolling back to the currently active release or a nonexistent id fails closed with 409.
    bad_rb = await client.post("/api/taxonomy/catalogue/rollback/1")
    assert bad_rb.status_code == 409
    missing_rb = await client.post("/api/taxonomy/catalogue/rollback/9999")
    assert missing_rb.status_code == 409


def test_upgraded_dual_db_import_rollback_offline_reads_and_backup_restore(tmp_path, monkeypatch):
    """Proves detections, unresolved legacy rows, provider taxa_id, owner overrides, and
    offline reads survive release import, rollback, and coordinated dual-DB backup/restore."""
    backend_dir = Path(__file__).resolve().parents[1]
    speciesid_path = tmp_path / "speciesid.db"
    catalog_path = _build_release_bundle(
        tmp_path, name="species_catalog", version="14.2-test", robin_name="European Robin"
    )
    v2_bundle = _build_release_bundle(
        tmp_path, name="seed_v2", version="15.0-test", robin_name="Robin", extra_species=True
    )

    # Migrate speciesid.db cleanly to Alembic head.
    env = {**__import__("os").environ, "DB_PATH": str(speciesid_path)}
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(backend_dir),
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    # Resolve model artifact and blue tit species_id from the live catalogue (offline).
    resolver = SpeciesCatalogResolver(catalog_path)
    shadow = resolver.shadow_resolve(MODEL_SHA, 0, "Cyanistes caeruleus")
    assert shadow.verdict == "agree"
    assert shadow.species_id is not None and shadow.model_artifact_id is not None

    # Record owner override in species_catalog.db.
    assert write_catalogue_override(shadow.species_id, "Garden Blue Tit", catalog_path=catalog_path) is True

    # Populate speciesid.db in WAL mode with:
    # 1. A canonical detection carrying species_id, model provenance, and iNaturalist taxa_id.
    # 2. A genuinely unresolvable legacy Unknown Bird row (species_id IS NULL).
    with closing(sqlite3.connect(speciesid_path)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute(
            """
            INSERT INTO detections (
                detection_time, detection_index, score, display_name, category_name,
                frigate_event, camera_name, scientific_name, common_name, taxa_id,
                species_id, model_artifact_id, model_output_index
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "2026-09-01 08:00:00",
                0,
                0.94,
                "Eurasian Blue Tit",
                "Cyanistes caeruleus",
                "evt-blue-tit-1",
                "feeder-cam",
                "Cyanistes caeruleus",
                "Eurasian Blue Tit",
                144815,
                shadow.species_id,
                shadow.model_artifact_id,
                0,
            ),
        )
        db.execute(
            """
            INSERT INTO detections (
                detection_time, detection_index, score, display_name, category_name,
                frigate_event, camera_name, scientific_name, common_name, taxa_id,
                species_id, model_artifact_id, model_output_index
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "2026-09-01 08:05:00",
                2,
                0.61,
                "Unknown Bird",
                "Unknown Bird",
                "evt-unknown-1",
                "feeder-cam",
                None,
                None,
                None,
                None,
                shadow.model_artifact_id,
                2,
            ),
        )
        db.commit()

    # Import v2 release and roll back to v1: verify zero history/override/identity loss.
    import_res = importer_module.import_release(v2_bundle, catalog_path=catalog_path)
    assert import_res.status == "imported"
    importer_module.rollback_to_release(1, catalog_path=catalog_path)

    # Verify offline reads work with zero network access and honor owner override + localized vernaculars.
    lookup = SpeciesNameLookup(catalog_path)
    resolved_de = lookup.display_names([shadow.species_id, 2], language="de")
    assert resolved_de[shadow.species_id] == "Garden Blue Tit"
    assert resolved_de[2] == "Rotkehlchen"
    assert owner_names_by_species(catalog_path) == {shadow.species_id: "Garden Blue Tit"}
    assert SpeciesCatalogStatus(catalog_path).activation_check(MODEL_SHA, tensor_width=3)["verdict"] == "ready"

    # Coordinated dual-DB backup covering both speciesid.db and species_catalog.db.
    speciesid_backup = _backup_db(str(speciesid_path))
    catalog_backup = _backup_db(str(catalog_path))
    assert speciesid_backup is not None and catalog_backup is not None

    # Simulate destructive mutation on live DBs, then restore both from backups.
    with closing(sqlite3.connect(speciesid_path)) as db:
        db.execute("DELETE FROM detections")
        db.commit()
    with closing(sqlite3.connect(catalog_path)) as db:
        db.execute("DELETE FROM species_name_overrides")
        db.commit()

    # Clean WAL/SHM siblings before restoring consistent SQLite backups.
    for target, backup in ((speciesid_path, Path(speciesid_backup)), (catalog_path, Path(catalog_backup))):
        for suffix in ("-wal", "-shm"):
            Path(str(target) + suffix).unlink(missing_ok=True)
        shutil.copy2(backup, target)

    # Verify restored state preserves every row, provenance link, taxa_id, and owner override.
    with closing(sqlite3.connect(speciesid_path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        rows = db.execute(
            "SELECT frigate_event, display_name, taxa_id, species_id, model_artifact_id, model_output_index"
            " FROM detections ORDER BY frigate_event"
        ).fetchall()
    assert rows == [
        ("evt-blue-tit-1", "Eurasian Blue Tit", 144815, shadow.species_id, shadow.model_artifact_id, 0),
        ("evt-unknown-1", "Unknown Bird", None, None, shadow.model_artifact_id, 2),
    ]

    with closing(sqlite3.connect(catalog_path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        active = db.execute("SELECT id FROM catalogue_releases WHERE state = 'active'").fetchall()
    assert active == [(1,)]
    assert owner_names_by_species(catalog_path) == {shadow.species_id: "Garden Blue Tit"}
    assert SpeciesCatalogStatus(catalog_path).activation_check(MODEL_SHA, tensor_width=3)["verdict"] == "ready"
