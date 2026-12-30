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


@pytest.mark.asyncio
async def test_rollback_with_missing_catalogue_creates_no_file_and_preserves_missing_guard(
    client, tmp_path, monkeypatch
):
    """P1-1: rollback against an absent or unopenable catalogue must never create a 0-byte DB
    that would later defeat ensure_catalog_ready()'s MISSING guard or leak a 500."""
    from app.services.species_catalog_store import CatalogState, ensure_catalog_ready

    seed = _build_release_bundle(tmp_path, name="seed", version="14.2-test", robin_name="European Robin")
    missing_catalog = tmp_path / "species_catalog.db"
    marker = tmp_path / "species_catalog.db.initialized"
    marker.write_text("initialised\n", encoding="utf-8")

    # Direct service call raises CatalogImportError without creating any file.
    with pytest.raises(importer_module.CatalogImportError):
        importer_module.rollback_to_release(1, catalog_path=missing_catalog)
    assert not missing_catalog.exists()

    # Unopenable path (directory) raises CatalogImportError, not raw sqlite3.OperationalError.
    with pytest.raises(importer_module.CatalogImportError):
        importer_module.rollback_to_release(1, catalog_path=tmp_path)

    # API route returns 503 (never 500) and leaves no file behind.
    monkeypatch.setenv("SPECIES_CATALOG_PATH", str(missing_catalog))
    app.dependency_overrides[require_owner] = lambda: AuthContext(auth_level=AuthLevel.OWNER, username="owner")
    resp = await client.post("/api/taxonomy/catalogue/rollback/1")
    assert resp.status_code == 503, resp.text
    assert not missing_catalog.exists()

    # Restart guard still recognises the catalogue as MISSING rather than seeding over a 0-byte stub.
    status = ensure_catalog_ready(catalog_path=missing_catalog, seed_path=seed)
    assert status.state == CatalogState.MISSING


@pytest.mark.asyncio
async def test_catalogue_refresh_returns_503_when_missing_and_409_on_failed_import(client, tmp_path, monkeypatch):
    """Refresh surfaces missing catalogue as 503 and failed bundle validation as 409."""
    app.dependency_overrides[require_owner] = lambda: AuthContext(auth_level=AuthLevel.OWNER, username="owner")

    # 1. Missing live catalogue -> 503.
    missing_catalog = tmp_path / "absent_catalog.db"
    seed = _build_release_bundle(tmp_path, name="good_seed", version="14.2-test", robin_name="European Robin")
    monkeypatch.setenv("SPECIES_CATALOG_PATH", str(missing_catalog))
    monkeypatch.setattr(store_module, "DEFAULT_SEED_PATH", seed)
    resp_503 = await client.post("/api/taxonomy/catalogue/refresh")
    assert resp_503.status_code == 503, resp_503.text
    assert not missing_catalog.exists()

    # 2. Tampered / corrupt seed bundle against an existing catalogue -> 409.
    live_catalog = _build_release_bundle(tmp_path, name="live_409", version="14.2-test", robin_name="European Robin")
    bad_seed = tmp_path / "bad_seed.db"
    bad_seed.write_bytes(b"not a sqlite database")
    monkeypatch.setenv("SPECIES_CATALOG_PATH", str(live_catalog))
    monkeypatch.setattr(store_module, "DEFAULT_SEED_PATH", bad_seed)
    monkeypatch.setattr(status_module, "species_catalog_status", SpeciesCatalogStatus(live_catalog))
    resp_409 = await client.post("/api/taxonomy/catalogue/refresh")
    assert resp_409.status_code == 409, resp_409.text


def test_import_and_rollback_rewarm_owner_names_cache(tmp_path):
    """Owner overrides cache must stay immediately warm (not None) after import and rollback."""
    from app.services.species_catalog_overrides import cached_owner_names_by_species

    live = _build_release_bundle(tmp_path, name="warm_live", version="14.2-test", robin_name="European Robin")
    v2 = _build_release_bundle(tmp_path, name="warm_v2", version="15.0-test", robin_name="Robin", extra_species=True)
    assert write_catalogue_override(1, "Feeder Tit", catalog_path=live) is True

    importer_module.import_release(v2, catalog_path=live)
    assert cached_owner_names_by_species(live) == {1: "Feeder Tit"}

    importer_module.rollback_to_release(1, catalog_path=live)
    assert cached_owner_names_by_species(live) == {1: "Feeder Tit"}


def test_worker_runtime_identity_includes_bird_loaded_and_error(tmp_path):
    """P1-2: worker ready/result runtime identity must expose loaded=False and load error."""
    from types import SimpleNamespace
    from app.services.classifier_service import ClassifierService

    service = ClassifierService.__new__(ClassifierService)
    service._inference_backend = "tflite"
    service._active_inference_provider = "tflite"
    service._bird_crop_service = None
    service._resolve_active_model_id = lambda: "mobilenet_v2_birds"
    service._models = {
        "bird": SimpleNamespace(
            loaded=False,
            error="Species catalogue verification failed for registry model 350fcd8cf1df (unavailable)",
            model_path=str(tmp_path / "model.tflite"),
            labels_path=str(tmp_path / "labels.txt"),
        )
    }

    identity = service.runtime_identity()
    assert identity["loaded"] is False
    assert "unavailable" in str(identity["error"])


def test_subprocess_health_degrades_on_worker_or_active_catalogue_refusal(tmp_path, monkeypatch):
    """P1-2: Health must report error/degraded (never ok) when a registry classifier fails
    catalogue verification, both when a worker reports loaded=False and while idle."""
    from app.main import HealthFileReadings, build_health_payload
    from app.services.catalogue_labels import published_model_sha256
    from app.services.classifier_service import ClassifierService
    from app.services.health_problems import derive_measured_health_problems

    # Case 1: subprocess worker is alive (workers=1) but reports loaded=False with a catalogue error.
    service = ClassifierService()
    service._image_execution_mode = "subprocess"
    service._models.clear()
    monkeypatch.setattr(
        service,
        "_get_supervisor_metrics",
        lambda: {
            "live": {
                "workers": 1,
                "circuit_open": False,
                "last_exit_reason": None,
                "runtime": {
                    "model_id": "mobilenet_v2_birds",
                    "inference_backend": "tflite",
                    "active_provider": "tflite",
                    "loaded": False,
                    "error": "Species catalogue verification failed for registry model 350fcd8cf1df (checksum_mismatch)",
                },
            },
            "background": {"workers": 0, "circuit_open": False, "last_exit_reason": None},
        },
    )
    ml_health = service.check_health()
    assert ml_health["status"] == "error"
    assert ml_health["models"]["bird"]["loaded"] is False
    assert "checksum_mismatch" in str(ml_health["models"]["bird"]["error"])

    payload = build_health_payload(
        HealthFileReadings(
            ml=ml_health,
            naming={"species_catalog": {"available": False, "species_count": 0, "artifacts": []}},
            host={},
            process_memory={},
        )
    )
    assert payload["status"] == "degraded"
    problems = derive_measured_health_problems(payload, None, secrets=[])
    bird_problem = next((p for p in problems if p.id == "classifier_model_failed"), None)
    assert bird_problem is not None
    assert "catalogue" in bird_problem.action_hint.lower()

    # Case 2: subprocess mode idle (workers=0) with a real registry model file on disk whose catalogue fails.
    weights_file = tmp_path / "model.tflite"
    weights_file.write_bytes(b"simulated-registry-weights")
    registry_sha = published_model_sha256("mobilenet_v2_birds")
    assert registry_sha
    monkeypatch.setattr(
        service,
        "_get_supervisor_metrics",
        lambda: {
            "live": {"workers": 0, "circuit_open": False, "last_exit_reason": None},
            "background": {"workers": 0, "circuit_open": False, "last_exit_reason": None},
        },
    )
    monkeypatch.setattr(
        service,
        "_resolve_active_bird_model_spec",
        lambda: {
            "model_id": "mobilenet_v2_birds",
            "model_path": str(weights_file),
            "labels_path": str(tmp_path / "labels.txt"),
            "runtime": "tflite",
            "model_sha256": registry_sha,
        },
    )
    monkeypatch.setattr("app.services.classifier_service.artifact_digest", lambda _path: registry_sha)
    monkeypatch.setattr(
        "app.services.species_catalog_status.species_catalog_status.activation_check",
        lambda _sha, **_kwargs: {"verdict": "unavailable", "structural_ready": False},
    )
    idle_health = service.check_health()
    assert idle_health["status"] == "error"
    assert idle_health["models"]["bird"]["loaded"] is False
    assert "unavailable" in str(idle_health["models"]["bird"]["error"])


@pytest.mark.asyncio
async def test_catalogue_refresh_reloads_refused_classifier_and_skips_when_healthy_noop(client, tmp_path, monkeypatch):
    """P1-2: POST /api/taxonomy/catalogue/refresh reloads the bird classifier after an import
    or when the active classifier was refused/unloaded, and skips reload on a healthy no-op."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    live_catalog = _build_release_bundle(tmp_path, name="reload_live", version="14.2-test", robin_name="European Robin")
    v2_seed = _build_release_bundle(
        tmp_path, name="reload_v2", version="15.0-test", robin_name="Robin", extra_species=True
    )

    monkeypatch.setenv("SPECIES_CATALOG_PATH", str(live_catalog))
    monkeypatch.setattr(store_module, "DEFAULT_SEED_PATH", v2_seed)
    monkeypatch.setattr(status_module, "species_catalog_status", SpeciesCatalogStatus(live_catalog))
    app.dependency_overrides[require_owner] = lambda: AuthContext(auth_level=AuthLevel.OWNER, username="owner")

    health_state = {"status": "error"}
    should_recover = {"value": True}

    async def _reload():
        if should_recover["value"]:
            health_state["status"] = "ok"
            fake_classifier.model_loaded = True

    reload_mock = AsyncMock(side_effect=_reload)
    fake_classifier = SimpleNamespace(
        reload_bird_model=reload_mock,
        check_health=lambda: dict(health_state),
        collect_health=AsyncMock(side_effect=lambda: dict(health_state)),
        model_loaded=False,
    )
    monkeypatch.setattr("app.services.classifier_service.get_classifier", lambda: fake_classifier)

    # 1. Importing a new release reloads the classifier and reports True when healthy after reload.
    resp1 = await client.post("/api/taxonomy/catalogue/refresh")
    assert resp1.status_code == 200, resp1.text
    assert resp1.json()["status"] == "imported"
    assert resp1.json()["classifier_reloaded"] is True
    assert reload_mock.await_count == 1

    # 2. Already imported, but classifier is unloaded/unhealthy -> reloads and reports True on recovery.
    health_state["status"] = "error"
    fake_classifier.model_loaded = False
    resp2 = await client.post("/api/taxonomy/catalogue/refresh")
    assert resp2.status_code == 200, resp2.text
    assert resp2.json()["status"] == "already_imported"
    assert resp2.json()["classifier_reloaded"] is True
    assert reload_mock.await_count == 2

    # 3. Already imported AND classifier is healthy -> no unnecessary reload.
    resp3 = await client.post("/api/taxonomy/catalogue/refresh")
    assert resp3.status_code == 200, resp3.text
    assert resp3.json()["status"] == "already_imported"
    assert resp3.json()["classifier_reloaded"] is False
    assert reload_mock.await_count == 2

    # 4. P2-4: If reload still leaves the classifier refused/unhealthy, report classifier_reloaded=False.
    health_state["status"] = "error"
    fake_classifier.model_loaded = False
    should_recover["value"] = False
    resp4 = await client.post("/api/taxonomy/catalogue/refresh")
    assert resp4.status_code == 200, resp4.text
    assert resp4.json()["status"] == "already_imported"
    assert resp4.json()["classifier_reloaded"] is False
    assert reload_mock.await_count == 3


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


@pytest.mark.asyncio
async def test_rollback_and_refresh_on_corrupt_catalogue_return_503_not_500(client, tmp_path, monkeypatch):
    """P2-1/P2-5: Corrupt live SQLite catalogue must raise CatalogImportError -> 503, never 500."""
    corrupt_catalog = tmp_path / "corrupt_species_catalog.db"
    corrupt_catalog.write_bytes(b"not-a-valid-sqlite-file-header-at-all")
    seed_bundle = _build_release_bundle(tmp_path, name="corrupt_seed", version="14.2-test", robin_name="European Robin")

    monkeypatch.setenv("SPECIES_CATALOG_PATH", str(corrupt_catalog))
    monkeypatch.setattr(store_module, "DEFAULT_SEED_PATH", seed_bundle)
    monkeypatch.setattr(status_module, "species_catalog_status", SpeciesCatalogStatus(corrupt_catalog))
    app.dependency_overrides[require_owner] = lambda: AuthContext(auth_level=AuthLevel.OWNER, username="owner")

    rb = await client.post("/api/taxonomy/catalogue/rollback/1")
    assert rb.status_code == 503, rb.text
    assert "unreadable" in rb.json()["detail"].lower()

    rf = await client.post("/api/taxonomy/catalogue/refresh")
    assert rf.status_code == 503, rf.text
    assert "unreadable" in rf.json()["detail"].lower()


def test_catalogue_paths_with_hash_character_work_for_status_and_labels(tmp_path):
    """P2-6: Catalogue paths containing '#' or '?' must open cleanly via RFC 8089 file URI escaping."""
    from app.services.catalogue_labels import catalogue_labels_for_model

    tricky_dir = tmp_path / "catalog#1?v=2"
    tricky_dir.mkdir(parents=True)
    seed_db = _build_release_bundle(tmp_path, name="hash_seed", version="14.2-test", robin_name="European Robin")
    target_db = tricky_dir / "species_catalog.db"
    shutil.copy2(seed_db, target_db)

    check = SpeciesCatalogStatus(target_db).activation_check(MODEL_SHA, tensor_width=3)
    assert check["verdict"] == "ready", check
    labels = catalogue_labels_for_model(MODEL_SHA, catalog_path=target_db)
    assert labels == ["Eurasian blue tit", "European robin", "Unknown"]


@pytest.mark.asyncio
async def test_registry_model_without_labels_txt_and_deleted_row_fails_closed_and_recovers(
    client, tmp_path, monkeypatch
):
    """P1-B end-to-end (no stubbing activation_check, hashing, or catalogue_labels):
    With a supported registry model on disk WITHOUT labels.txt and one mapping row deleted:
    - Activation returns 409 (not 404 Model not installed)
    - Active spec does not silently swap to bundled MobileNet
    - Validation probe reports catalogue failure and preserves saved provider eligibility
    - Health degrades to error (never reports ok for substitute MobileNet)
    - POST /api/taxonomy/catalogue/refresh repairs the mapping, reloads, and reports classifier_reloaded=True
    """
    from app.routers import models as models_router
    from app.services import catalogue_labels as catalogue_labels_module
    from app.services import model_manager as mm_module
    from app.services import model_validation as mv
    from app.services.classifier_service import ClassifierService

    convnext_weights = b"real-convnext-graph-bytes-for-p1b"
    convnext_data = b"real-convnext-external-weights-for-p1b"
    convnext_sha = hashlib.sha256(convnext_weights).hexdigest()
    convnext_weights_sha = hashlib.sha256(convnext_data).hexdigest()

    mobile_weights = b"real-bundled-mobilenet-bytes-for-p1b"
    mobile_sha = hashlib.sha256(mobile_weights).hexdigest()

    pinned = hashlib.sha256(b"p1b-ioc").hexdigest()
    ref_path = tmp_path / "p1b_ref.db"
    with closing(sqlite3.connect(ref_path)) as conn:
        conn.executescript(REFERENCE_SCHEMA)
        conn.execute("INSERT INTO reference_meta VALUES ('source_sha256', ?)", (pinned,))
        conn.executemany(
            "INSERT INTO taxon VALUES (?, ?, ?)",
            [(1, "Cyanistes caeruleus", "Eurasian Blue Tit"), (2, "Erithacus rubecula", "European Robin")],
        )
        conn.commit()

    manifest = tmp_path / "p1b_manifest.json"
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
                        "version": "14.2",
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

    mappings = tmp_path / "p1b_mappings.json"
    mappings.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "label_files": {
                    "labelsha-p1b": {
                        "label_format": "common_name",
                        "output_width": 3,
                        "outputs": [
                            {
                                "index": 0,
                                "kind": "species",
                                "label": "Eurasian Blue Tit",
                                "provider": "ioc-world-bird-list",
                                "taxon": "Cyanistes caeruleus",
                            },
                            {
                                "index": 1,
                                "kind": "species",
                                "label": "European Robin",
                                "provider": "ioc-world-bird-list",
                                "taxon": "Erithacus rubecula",
                            },
                            {"index": 2, "kind": "unknown", "label": "Unknown"},
                        ],
                    }
                },
                "artifacts": [
                    {
                        "artifact_id": "convnext_large_inat21",
                        "model_sha256": convnext_sha,
                        "runtime": "onnx",
                        "labels_sha256": "labelsha-p1b",
                    },
                    {
                        "artifact_id": "mobilenet_v2_birds",
                        "model_sha256": mobile_sha,
                        "runtime": "tflite",
                        "labels_sha256": "labelsha-p1b",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    rehash_mapping_fixture(mappings)

    seed_db = tmp_path / "seed_catalog.db"
    seed_builder.build(ref_path, seed_db, manifest_path=manifest, model_mappings_path=mappings)
    live_db = tmp_path / "live_catalog.db"
    shutil.copy2(seed_db, live_db)

    models_dir = tmp_path / "models"
    convnext_dir = models_dir / "convnext_large_inat21"
    convnext_dir.mkdir(parents=True)
    # Intentionally NO labels.txt in convnext_dir!
    (convnext_dir / "model.onnx").write_bytes(convnext_weights)
    (convnext_dir / "model.onnx.data").write_bytes(convnext_data)
    (convnext_dir / "model_config.json").write_text("{}", encoding="utf-8")

    bundled_dir = tmp_path / "bundled"
    bundled_dir.mkdir(parents=True)
    (bundled_dir / "model.tflite").write_bytes(mobile_weights)

    eval_dir = tmp_path / "eval_runs"
    eval_dir.mkdir()
    monkeypatch.setenv("YAWAMF_EVAL_RUNS_DIR", str(eval_dir))
    monkeypatch.setenv("YAWAMF_IMAGE_FLAVOR", "intel")
    monkeypatch.setenv("SPECIES_CATALOG_PATH", str(live_db))
    monkeypatch.setattr(store_module, "DEFAULT_SEED_PATH", seed_db)
    monkeypatch.setattr(mm_module, "MODELS_DIR", str(models_dir))
    monkeypatch.setattr(mm_module, "BUNDLED_MODELS_DIR", str(bundled_dir))
    real_status = SpeciesCatalogStatus(live_db)
    monkeypatch.setattr(status_module, "species_catalog_status", real_status)

    expected_labels_sha = hashlib.sha256(b"Eurasian Blue Tit\nEuropean Robin\nUnknown\n").hexdigest()
    fake_registry = {
        "convnext_large_inat21": {
            "id": "convnext_large_inat21",
            "name": "ConvNeXt Large",
            "description": "Test",
            "architecture": "ConvNeXt",
            "file_size_mb": 1.0,
            "accuracy_tier": "High",
            "inference_speed": "Medium",
            "runtime": "onnx",
            "artifact_kind": "classifier",
            "download_url": "https://models.test/convnext.onnx",
            "weights_url": "https://models.test/convnext.onnx.data",
            "model_config_url": "https://models.test/convnext.json",
            "sha256": convnext_sha,
            "weights_sha256": convnext_weights_sha,
            "labels_sha256": expected_labels_sha,
            "supported_inference_providers": ["cpu", "intel_gpu"],
        },
        "mobilenet_v2_birds": {
            "id": "mobilenet_v2_birds",
            "name": "MobileNet V2",
            "description": "Test",
            "architecture": "MobileNet",
            "file_size_mb": 1.0,
            "accuracy_tier": "Base",
            "inference_speed": "Fast",
            "runtime": "tflite",
            "artifact_kind": "classifier",
            "download_url": "https://models.test/mobile.tflite",
            "sha256": mobile_sha,
            "labels_sha256": expected_labels_sha,
            "supported_inference_providers": ["cpu"],
        },
    }
    monkeypatch.setattr(
        mm_module.model_manager,
        "_get_registry_model_meta",
        lambda mid: dict(fake_registry[mid]) if mid in fake_registry else None,
    )
    monkeypatch.setattr(
        catalogue_labels_module,
        "is_registry_classifier_sha256",
        lambda sha: str(sha or "").strip().lower() in {convnext_sha, mobile_sha},
    )
    monkeypatch.setattr(
        status_module,
        "registry_classifier_entry_for_sha256",
        lambda sha: (
            fake_registry["convnext_large_inat21"]
            if str(sha or "").strip().lower() == convnext_sha
            else (fake_registry["mobilenet_v2_birds"] if str(sha or "").strip().lower() == mobile_sha else None)
        ),
    )
    monkeypatch.setattr(
        catalogue_labels_module,
        "published_model_sha256",
        lambda mid, **_kw: fake_registry[mid]["sha256"] if mid in fake_registry else None,
    )
    monkeypatch.setattr(settings.classification, "model", "convnext_large_inat21")
    monkeypatch.setattr(settings.classification, "inference_provider", "auto")
    monkeypatch.setattr(mm_module.model_manager, "active_model_id", "convnext_large_inat21")
    monkeypatch.setattr(mm_module.model_manager, "_save_active_model_id", lambda _mid: None)

    async def fake_save(self):
        return None

    monkeypatch.setattr(type(settings), "save", fake_save)
    app.dependency_overrides[require_owner] = lambda: AuthContext(auth_level=AuthLevel.OWNER, username="owner")

    # Seed valid provider eligibility for convnext_large_inat21.
    mv.write_eligibility_entry(
        "convnext_large_inat21",
        ["cpu", "intel_gpu"],
        image_flavor="intel",
        artifact_sha256=convnext_sha,
    )

    # Delete ONE mapping row for convnext_large_inat21 while keeping MobileNet intact!
    with closing(sqlite3.connect(live_db)) as conn:
        art_id = conn.execute(
            "SELECT id FROM model_artifacts WHERE model_sha256 = ?",
            (convnext_sha,),
        ).fetchone()[0]
        conn.execute(
            "DELETE FROM model_output_taxa WHERE model_artifact_id = ? AND output_index = 2",
            (art_id,),
        )
        conn.commit()
    real_status.invalidate()

    # 1. Active model spec must NOT silently fall back to bundled MobileNet.
    active_spec = mm_module.model_manager.get_active_model_spec()
    assert active_spec["model_id"] == "convnext_large_inat21"

    # 2. Activation route must return 409 (catalogue incomplete), NOT 404 Model not installed.
    async def fake_installed():
        from app.models.ai_models import InstalledModel

        return [
            InstalledModel(
                id="convnext_large_inat21",
                path=str(convnext_dir / "model.onnx"),
                labels_path=str(convnext_dir / "labels.txt"),
                is_active=True,
                ready=False,
                reason="catalogue_unavailable",
                validated=True,
                validation_reason="device_sweep",
            )
        ]

    monkeypatch.setattr(models_router.model_manager, "list_installed_models", fake_installed)
    resp_act = await client.post("/api/models/convnext_large_inat21/activate")
    assert resp_act.status_code == 409, resp_act.text
    assert "incomplete" in resp_act.json()["detail"].lower()

    # 3. Validation probe must report catalogue refusal and preserve saved provider eligibility.
    val_result = await mv.run_validation_probe("convnext_large_inat21")
    assert val_result["ok"] is False
    assert "catalogue" in val_result["reason"].lower()
    assert "missing or incomplete" not in val_result["reason"].lower()
    assert mv.host_eligible_providers("convnext_large_inat21", artifact_sha256=convnext_sha) == [
        "cpu",
        "intel_gpu",
    ]

    # 4. Health must report error (even if workers claim MobileNet or idle ready).
    svc = object.__new__(ClassifierService)
    svc._models = {}
    svc._models_lock = __import__("threading").RLock()
    svc._image_execution_mode = "subprocess"
    svc._model_id_override = None
    svc._runtime_invalid_output_failures = 0
    svc._runtime_fallback_recoveries = 0
    svc._runtime_benchmarks = {}
    svc._inference_health = __import__("types").SimpleNamespace(snapshot=lambda: {"status": "ok"})
    svc._admission_metrics = lambda: {}
    svc._describe_live_image_health = lambda _m: {"status": "ok"}
    svc._describe_background_image_health = lambda _m: {"status": "ok", "background_throttled": False}
    svc._effective_runtime_recovery = lambda _m: None
    svc._crop_detector_status = lambda _m: {"cpu_fallback": {"active": False}}
    worker_state = {"model_id": "mobilenet_v2_birds", "loaded": True, "error": None}
    svc._get_supervisor_metrics = lambda: {
        "live": {"workers": 1, "circuit_open": False, "last_exit_reason": "", "runtime": dict(worker_state)},
        "background": {"workers": 0, "circuit_open": False, "last_exit_reason": ""},
    }

    health_before = svc.check_health()
    assert health_before["status"] == "error", health_before
    assert health_before["models"]["bird"]["loaded"] is False
    assert "convnext_large_inat21" in str(health_before["models"]["bird"]["error"])

    # 5. Repairing via POST /api/taxonomy/catalogue/refresh repairs the missing row and reloads convnext.
    reloads: list[str] = []

    async def _reload_bird():
        reloads.append(mm_module.model_manager.get_active_model_spec()["model_id"])
        worker_state["model_id"] = "convnext_large_inat21"
        worker_state["loaded"] = True
        worker_state["error"] = None

    async def _collect_health():
        return svc.check_health()

    svc.collect_health = _collect_health
    svc.reload_bird_model = _reload_bird
    monkeypatch.setattr("app.services.classifier_service.get_classifier", lambda: svc)

    resp_refresh = await client.post("/api/taxonomy/catalogue/refresh")
    assert resp_refresh.status_code == 200, resp_refresh.text
    body = resp_refresh.json()
    assert body["status"] == "already_imported"
    assert body["classifier_reloaded"] is True
    assert reloads == ["convnext_large_inat21"]
    assert svc.check_health()["status"] == "ok"

    # 6. After repair, activation of convnext_large_inat21 succeeds with 200.
    monkeypatch.setattr(models_router, "get_classifier", lambda: svc)
    resp_act_ok = await client.post("/api/models/convnext_large_inat21/activate")
    assert resp_act_ok.status_code == 200, resp_act_ok.text

    # 7. P2-e: Even if a worker reports the selected model_id string, a mismatched model_sha256
    #    (such as bundled MobileNet weights still loaded) must mark Health as error.
    worker_state["model_id"] = "convnext_large_inat21"
    worker_state["model_sha256"] = "0" * 64
    health_mismatch = svc.check_health()
    assert health_mismatch["status"] == "error", health_mismatch
    assert health_mismatch["models"]["bird"]["loaded"] is False

    # 8. P2-b: A degraded system (e.g. bird finder on CPU) with a healthy bird classifier
    #    must not needlessly reload on already_imported refresh, and must report
    #    classifier_reloaded=True when a real reload recovers the bird model while still degraded.
    worker_state["model_sha256"] = convnext_sha
    svc._crop_detector_status = lambda _m: {
        "cpu_fallback": {"active": True, "model_id": "rfdetr", "provider": "cpu", "reason": "test", "action": "test"}
    }
    assert svc.check_health()["status"] == "degraded"
    reloads.clear()
    resp_degraded_noop = await client.post("/api/taxonomy/catalogue/refresh")
    assert resp_degraded_noop.status_code == 200, resp_degraded_noop.text
    assert resp_degraded_noop.json()["classifier_reloaded"] is False
    assert reloads == []

    worker_state["loaded"] = False
    worker_state["error"] = "stale catalogue refusal"
    resp_degraded_recover = await client.post("/api/taxonomy/catalogue/refresh")
    assert resp_degraded_recover.status_code == 200, resp_degraded_recover.text
    assert resp_degraded_recover.json()["classifier_reloaded"] is True
    assert reloads == ["convnext_large_inat21"]
