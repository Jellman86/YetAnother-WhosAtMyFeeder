"""The post-install selection gate on POST /api/models/{id}/activate.

An installed-but-unvalidated model must be rejected (409) through the API no
matter the caller; a validated (or grandfathered) model activates normally.
"""

import httpx
import pytest
import pytest_asyncio
from types import SimpleNamespace

from app.config import settings
from app.main import app
from app.models.ai_models import InstalledModel
from app.routers import models as models_router


@pytest_asyncio.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture(autouse=True)
def no_auth():
    original = settings.auth.enabled
    settings.auth.enabled = False
    yield
    settings.auth.enabled = original


def _installed(model_id: str, *, validated: bool) -> InstalledModel:
    return InstalledModel(
        id=model_id,
        path=f"/data/models/{model_id}/model.onnx",
        labels_path=f"/data/models/{model_id}/labels.txt",
        is_active=False,
        validated=validated,
        validation_reason="probe" if validated else "unvalidated",
    )


def _installed_crop_detector(model_id: str = "bird_crop_detector") -> SimpleNamespace:
    return SimpleNamespace(
        id=model_id,
        ready=True,
        reason="ready",
        validated=True,
        validation_reason="probe",
        metadata=SimpleNamespace(artifact_kind="crop_detector"),
    )


@pytest.fixture
def stub_activation(monkeypatch):
    """Neutralise the real activation side effects (settings write + classifier reload)
    so the tests exercise only the gate."""
    activated: dict = {}

    async def fake_activate(model_id: str) -> bool:
        activated["id"] = model_id
        return True

    async def fake_save(self):
        return None

    class _Stub:
        async def reload_bird_model(self):
            return None

    monkeypatch.setattr(models_router.model_manager, "activate_model", fake_activate)
    monkeypatch.setattr(type(settings), "save", fake_save)
    monkeypatch.setattr(models_router, "get_classifier", lambda: _Stub())
    return activated


@pytest.mark.asyncio
async def test_activate_unvalidated_model_is_blocked(client, monkeypatch, stub_activation):
    async def fake_installed():
        return [_installed("eva02_large_inat21", validated=False)]

    monkeypatch.setattr(models_router.model_manager, "list_installed_models", fake_installed)

    resp = await client.post("/api/models/eva02_large_inat21/activate")
    assert resp.status_code == 409, resp.text
    assert "validated" in resp.json()["detail"].lower()
    assert "id" not in stub_activation  # activation never ran


@pytest.mark.asyncio
async def test_activate_validated_model_succeeds(client, monkeypatch, stub_activation):
    async def fake_installed():
        return [_installed("small_birds", validated=True)]

    monkeypatch.setattr(models_router.model_manager, "list_installed_models", fake_installed)

    resp = await client.post("/api/models/small_birds/activate")
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "success"
    assert stub_activation["id"] == "small_birds"


@pytest.mark.asyncio
async def test_activate_rejects_crop_detector_artifact(client, monkeypatch, stub_activation):
    async def fake_installed():
        return [_installed_crop_detector()]

    monkeypatch.setattr(models_router.model_manager, "list_installed_models", fake_installed)

    resp = await client.post("/api/models/bird_crop_detector/activate")

    assert resp.status_code == 409, resp.text
    assert "classifier" in resp.json()["detail"].lower()
    assert "id" not in stub_activation


@pytest.mark.asyncio
async def test_activation_applies_the_verified_provider_only_after_model_activation(
    client, monkeypatch, stub_activation
):
    async def fake_installed():
        return [_installed("small_birds", validated=True)]

    monkeypatch.setattr(models_router.model_manager, "list_installed_models", fake_installed)
    monkeypatch.setattr(
        models_router,
        "activation_provider_recommendation",
        lambda _model_id, **_kwargs: "cuda",
    )
    original_provider = settings.classification.inference_provider
    try:
        resp = await client.post("/api/models/small_birds/activate")
        assert resp.status_code == 200, resp.text
        assert stub_activation["id"] == "small_birds"
        assert settings.classification.inference_provider == "cuda"
    finally:
        settings.classification.inference_provider = original_provider


@pytest.mark.asyncio
async def test_activation_resets_stale_explicit_provider_when_model_has_no_recommendation(
    client, monkeypatch, stub_activation
):
    async def fake_installed():
        return [_installed("small_birds", validated=True)]

    monkeypatch.setattr(models_router.model_manager, "list_installed_models", fake_installed)
    monkeypatch.setattr(
        models_router,
        "activation_provider_recommendation",
        lambda _model_id, **_kwargs: None,
    )
    original_provider = settings.classification.inference_provider
    try:
        settings.classification.inference_provider = "cuda"
        resp = await client.post("/api/models/small_birds/activate")
        assert resp.status_code == 200, resp.text
        assert stub_activation["id"] == "small_birds"
        assert settings.classification.inference_provider == "auto"
    finally:
        settings.classification.inference_provider = original_provider


@pytest.mark.asyncio
async def test_activate_missing_model_is_404(client, monkeypatch, stub_activation):
    async def fake_installed():
        return [_installed("small_birds", validated=True)]

    monkeypatch.setattr(models_router.model_manager, "list_installed_models", fake_installed)

    resp = await client.post("/api/models/does_not_exist/activate")
    assert resp.status_code == 404, resp.text


@pytest.mark.asyncio
async def test_retired_model_actions_are_gone(client, monkeypatch, stub_activation):
    async def fake_installed():
        return [_installed("moganet_s_eu_common", validated=True)]

    monkeypatch.setattr(models_router.model_manager, "list_installed_models", fake_installed)

    for action in ("download", "validate", "activate"):
        resp = await client.post(f"/api/models/moganet_s_eu_common/{action}")
        assert resp.status_code == 410, (action, resp.text)
        assert "retired" in resp.json()["detail"].lower()

    assert "id" not in stub_activation


@pytest.mark.asyncio
async def test_validate_route_runs_probe_and_returns_result(client, monkeypatch):
    async def fake_installed():
        return [_installed("small_birds", validated=False)]

    async def fake_probe(model_id):
        return {"model_id": model_id, "ok": True, "provider": "cpu", "reason": "finite"}

    monkeypatch.setattr(models_router.model_manager, "list_installed_models", fake_installed)
    monkeypatch.setattr(models_router, "run_validation_probe", fake_probe)

    resp = await client.post("/api/models/small_birds/validate")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["model_id"] == "small_birds"
    assert body["provider_set"] is False


@pytest.mark.asyncio
async def test_validate_route_rejects_crop_detector_artifact(client, monkeypatch):
    async def fake_installed():
        return [_installed_crop_detector()]

    probe_called = False

    async def fake_probe(_model_id):
        nonlocal probe_called
        probe_called = True
        return {}

    monkeypatch.setattr(models_router.model_manager, "list_installed_models", fake_installed)
    monkeypatch.setattr(models_router, "run_validation_probe", fake_probe)

    resp = await client.post("/api/models/bird_crop_detector/validate")

    assert resp.status_code == 409, resp.text
    assert "classifier" in resp.json()["detail"].lower()
    assert probe_called is False


def test_model_manager_refuses_to_persist_crop_detector_as_active_classifier(monkeypatch):
    persisted: list[str] = []
    monkeypatch.setattr(models_router.model_manager, "_save_active_model_id", persisted.append)

    assert models_router.model_manager._activate_model_sync("bird_crop_detector") is False
    assert persisted == []


def test_model_manager_refuses_to_persist_retired_classifier(monkeypatch, tmp_path):
    retired_dir = tmp_path / "moganet_s_eu_common"
    retired_dir.mkdir(parents=True)
    (retired_dir / "model.onnx").write_bytes(b"retired")
    (retired_dir / "labels.txt").write_text("bird\n", encoding="utf-8")
    persisted: list[str] = []

    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))
    manager = models_router.model_manager.__class__()
    monkeypatch.setattr(manager, "_save_active_model_id", persisted.append)

    assert manager._activate_model_sync("moganet_s_eu_common") is False
    assert persisted == []


@pytest.mark.asyncio
async def test_validate_route_404_for_missing_model(client, monkeypatch):
    async def fake_installed():
        return []

    monkeypatch.setattr(models_router.model_manager, "list_installed_models", fake_installed)

    resp = await client.post("/api/models/nope/validate")
    assert resp.status_code == 404, resp.text


@pytest.mark.parametrize(
    "verdict",
    ["unavailable", "unregistered", "incomplete_rows", "checksum_mismatch", "width_mismatch"],
)
def test_registry_model_activation_fails_closed_when_catalogue_check_fails(monkeypatch, tmp_path, verdict):
    """Even when labels.txt exists on disk, a registry classifier cannot activate if structural catalogue check fails."""
    model_dir = tmp_path / "convnext_large_inat21"
    model_dir.mkdir(parents=True)
    (model_dir / "model.onnx").write_bytes(b"onnx")
    (model_dir / "labels.txt").write_text("Cyanistes caeruleus\n", encoding="utf-8")
    (model_dir / "model_config.json").write_text("{}", encoding="utf-8")
    persisted: list[str] = []

    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))
    meta = models_router.model_manager._get_registry_model_meta("convnext_large_inat21") or {}
    expected_sha = str(meta.get("sha256") or "")
    expected_weights_sha = str(meta.get("weights_sha256") or "")
    monkeypatch.setattr(
        "app.services.model_manager.artifact_digest",
        lambda path: expected_weights_sha if str(path).endswith(".data") else expected_sha,
    )
    monkeypatch.setattr(
        "app.services.species_catalog_status.species_catalog_status.activation_check",
        lambda _sha, **_kwargs: {"verdict": verdict, "structural_ready": False},
    )
    manager = models_router.model_manager.__class__()
    monkeypatch.setattr(manager, "_save_active_model_id", persisted.append)

    assert manager._activate_model_sync("convnext_large_inat21") is False
    assert persisted == []
    block = manager.consume_activation_block("convnext_large_inat21")
    assert block is not None and block["verdict"] == verdict


def test_bundled_mobilenet_activates_without_labels_txt_when_catalogue_is_ready(monkeypatch, tmp_path):
    """Bundled MobileNet must activate with no labels.txt when structural check is ready, and fail closed otherwise."""
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    bundled_dir = tmp_path / "bundled"
    bundled_dir.mkdir()
    (bundled_dir / "model.tflite").write_bytes(b"tflite")
    persisted: list[str] = []

    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(models_dir))
    monkeypatch.setattr("app.services.model_manager.BUNDLED_MODELS_DIR", str(bundled_dir))
    expected_sha = str(
        (models_router.model_manager._get_registry_model_meta("mobilenet_v2_birds") or {}).get("sha256") or ""
    )
    manager = models_router.model_manager.__class__()
    monkeypatch.setattr(manager, "_save_active_model_id", persisted.append)

    # Unstubbed digest: tampered/dummy on-disk weights fail closed even if catalogue is ready
    monkeypatch.setattr(
        "app.services.species_catalog_status.species_catalog_status.activation_check",
        lambda _sha, **_kwargs: {"verdict": "ready", "structural_ready": True},
    )
    assert manager._activate_model_sync("mobilenet_v2_birds") is False
    tamper_block = manager.consume_activation_block("mobilenet_v2_birds")
    assert tamper_block is not None
    assert tamper_block["verdict"] == "checksum_mismatch"
    assert tamper_block["reason"] == "installed_weights_checksum_mismatch"
    assert persisted == []

    # With matching weight digest, unavailable catalogue still blocks and ready catalogue activates
    monkeypatch.setattr("app.services.model_manager.artifact_digest", lambda _path: expected_sha)
    monkeypatch.setattr(
        "app.services.species_catalog_status.species_catalog_status.activation_check",
        lambda _sha, **_kwargs: {"verdict": "unavailable", "structural_ready": False},
    )
    assert manager._activate_model_sync("mobilenet_v2_birds") is False
    assert persisted == []

    monkeypatch.setattr(
        "app.services.species_catalog_status.species_catalog_status.activation_check",
        lambda _sha, **_kwargs: {"verdict": "ready", "structural_ready": True},
    )
    assert manager._activate_model_sync("mobilenet_v2_birds") is True
    assert persisted == ["mobilenet_v2_birds"]


def test_custom_non_registry_model_can_still_activate_without_registry_catalogue_entry(monkeypatch, tmp_path):
    """Owner-supplied custom models outside REMOTE_REGISTRY keep their compatibility activation path."""
    custom_dir = tmp_path / "owner_custom_classifier"
    custom_dir.mkdir(parents=True)
    (custom_dir / "model.onnx").write_bytes(b"custom-weights")
    (custom_dir / "labels.txt").write_text("European Robin\n", encoding="utf-8")
    persisted: list[str] = []

    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))
    monkeypatch.setattr(
        "app.services.species_catalog_status.species_catalog_status.activation_check",
        lambda _sha, **_kwargs: {"verdict": "unavailable", "structural_ready": False},
    )
    manager = models_router.model_manager.__class__()
    monkeypatch.setattr(manager, "_save_active_model_id", persisted.append)

    assert manager._activate_model_sync("owner_custom_classifier") is True
    assert persisted == ["owner_custom_classifier"]


@pytest.mark.asyncio
async def test_activate_route_returns_409_when_catalogue_activation_check_fails(client, monkeypatch, tmp_path):
    """The API route surfaces a structural catalogue failure as 409 with a plain-English reason."""
    model_dir = tmp_path / "convnext_large_inat21"
    model_dir.mkdir(parents=True)
    (model_dir / "model.onnx").write_bytes(b"onnx")
    (model_dir / "labels.txt").write_text("Cyanistes caeruleus\n", encoding="utf-8")
    (model_dir / "model_config.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))
    meta = models_router.model_manager._get_registry_model_meta("convnext_large_inat21") or {}
    expected_sha = str(meta.get("sha256") or "")
    expected_weights_sha = str(meta.get("weights_sha256") or "")
    monkeypatch.setattr(
        "app.services.model_manager.artifact_digest",
        lambda path: expected_weights_sha if str(path).endswith(".data") else expected_sha,
    )
    monkeypatch.setattr(
        "app.services.species_catalog_status.species_catalog_status.activation_check",
        lambda _sha, **_kwargs: {"verdict": "checksum_mismatch", "structural_ready": False},
    )

    async def fake_installed():
        return [_installed("convnext_large_inat21", validated=True)]

    monkeypatch.setattr(models_router.model_manager, "list_installed_models", fake_installed)

    resp = await client.post("/api/models/convnext_large_inat21/activate")
    assert resp.status_code == 409, resp.text
    assert "checksum" in resp.json()["detail"].lower()


@pytest.mark.asyncio
async def test_activate_route_non_stubbed_real_sqlite_catalogue_and_on_disk_weight_hash(client, monkeypatch, tmp_path):
    """End-to-end activation gate against a real SQLite catalogue and real on-disk weight SHA-256."""
    import hashlib
    import json
    import sqlite3
    import sys
    from contextlib import closing
    from pathlib import Path

    scripts_dir = str(Path(__file__).resolve().parents[1] / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import build_species_catalog_seed as seed_builder
    from tests.catalog_mapping_fixture import rehash_mapping_fixture
    from app.services import species_catalog_status as status_module

    valid_weights = b"verified-onnx-model-weights-v1"
    valid_sha = hashlib.sha256(valid_weights).hexdigest()
    valid_external_weights = b"verified-onnx-external-data-v1"
    valid_weights_sha = hashlib.sha256(valid_external_weights).hexdigest()

    pinned = hashlib.sha256(b"activate-gate-ioc").hexdigest()
    ref_path = tmp_path / "ref.db"
    with closing(sqlite3.connect(ref_path)) as conn:
        conn.executescript(
            """
            CREATE TABLE reference_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE taxon (id INTEGER PRIMARY KEY, scientific_name TEXT NOT NULL, common_name TEXT);
            CREATE TABLE taxon_name (
                taxon_id INTEGER NOT NULL, locale TEXT NOT NULL, common_name TEXT NOT NULL,
                PRIMARY KEY (taxon_id, locale)
            ) WITHOUT ROWID;
            """
        )
        conn.execute("INSERT INTO reference_meta VALUES ('source_sha256', ?)", (pinned,))
        conn.executemany(
            "INSERT INTO taxon VALUES (?, ?, ?)",
            [(1, "Cyanistes caeruleus", "Eurasian Blue Tit"), (2, "Erithacus rubecula", "European Robin")],
        )
        conn.commit()

    manifest = tmp_path / "manifest.json"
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

    mappings = tmp_path / "mappings.json"
    mappings.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "label_files": {
                    "labelsha-activate": {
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
                        "model_sha256": valid_sha,
                        "runtime": "onnx",
                        "labels_sha256": "labelsha-activate",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    rehash_mapping_fixture(mappings)

    catalog_db = tmp_path / "species_catalog.db"
    seed_builder.build(
        ref_path,
        catalog_db,
        manifest_path=manifest,
        model_mappings_path=mappings,
    )

    models_dir = tmp_path / "models"
    model_dir = models_dir / "convnext_large_inat21"
    model_dir.mkdir(parents=True)
    model_file = model_dir / "model.onnx"
    model_file.write_bytes(valid_weights)
    external_weights_file = model_dir / "model.onnx.data"
    external_weights_file.write_bytes(valid_external_weights)
    (model_dir / "model_config.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr(settings.classification, "model", settings.classification.model)
    monkeypatch.setattr(
        settings.classification,
        "inference_provider",
        settings.classification.inference_provider,
    )
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(models_dir))
    real_status = status_module.SpeciesCatalogStatus(path=catalog_db)
    monkeypatch.setattr(status_module, "species_catalog_status", real_status)
    expected_labels_sha = hashlib.sha256(b"Eurasian Blue Tit\nEuropean Robin\nUnknown\n").hexdigest()
    monkeypatch.setattr(
        status_module,
        "registry_classifier_entry_for_sha256",
        lambda sha: (
            {
                "id": "convnext_large_inat21",
                "sha256": valid_sha,
                "labels_sha256": expected_labels_sha,
            }
            if str(sha or "").strip().lower() == valid_sha
            else None
        ),
    )
    monkeypatch.setattr(
        models_router.model_manager,
        "_get_registry_model_meta",
        lambda mid: (
            {
                "id": "convnext_large_inat21",
                "runtime": "onnx",
                "sha256": valid_sha,
                "weights_sha256": valid_weights_sha,
                "artifact_kind": "classifier",
            }
            if mid == "convnext_large_inat21"
            else None
        ),
    )
    monkeypatch.setattr(
        "app.services.catalogue_labels.catalogue_labels_for_model",
        lambda sha: ["Eurasian Blue Tit", "European Robin", "Unknown"] if sha == valid_sha else None,
    )
    persisted: list[str] = []
    monkeypatch.setattr(models_router.model_manager, "_save_active_model_id", persisted.append)

    async def fake_installed():
        return [_installed("convnext_large_inat21", validated=True)]

    async def fake_save(self):
        return None

    class _StubClassifier:
        async def reload_bird_model(self):
            return None

    monkeypatch.setattr(models_router.model_manager, "list_installed_models", fake_installed)
    monkeypatch.setattr(type(settings), "save", fake_save)
    monkeypatch.setattr(models_router, "get_classifier", lambda: _StubClassifier())

    # 1. Valid on-disk weights + intact real SQLite catalogue -> 200 OK
    resp_ok = await client.post("/api/models/convnext_large_inat21/activate")
    assert resp_ok.status_code == 200, resp_ok.text
    assert persisted == ["convnext_large_inat21"]

    # 2. Tampered on-disk weights while real SQLite catalogue is intact -> 409 checksum mismatch
    model_file.write_bytes(b"tampered-weights")
    resp_tampered_file = await client.post("/api/models/convnext_large_inat21/activate")
    assert resp_tampered_file.status_code == 409, resp_tampered_file.text
    assert "checksum" in resp_tampered_file.json()["detail"].lower()
    assert len(persisted) == 1

    # 2b. P2-2: Restore model.onnx, tamper external .onnx.data weights -> 409 checksum mismatch
    model_file.write_bytes(valid_weights)
    external_weights_file.write_bytes(b"tampered-external-weights")
    resp_tampered_external = await client.post("/api/models/convnext_large_inat21/activate")
    assert resp_tampered_external.status_code == 409, resp_tampered_external.text
    assert "checksum" in resp_tampered_external.json()["detail"].lower()
    assert len(persisted) == 1
    external_weights_file.write_bytes(valid_external_weights)

    # 3. Restore valid weights, tamper label in real SQLite -> 409 checksum_mismatch
    model_file.write_bytes(valid_weights)
    with closing(sqlite3.connect(catalog_db)) as conn:
        artifact_row = conn.execute(
            "SELECT id FROM model_artifacts WHERE model_sha256 = ?",
            (valid_sha,),
        ).fetchone()
        assert artifact_row is not None
        artifact_id = artifact_row[0]
        conn.execute(
            "UPDATE model_output_taxa SET source_label = 'Tampered Bird' "
            "WHERE model_artifact_id = ? AND output_index = 0",
            (artifact_id,),
        )
        conn.commit()
    real_status.invalidate()
    resp_tampered_db = await client.post("/api/models/convnext_large_inat21/activate")
    assert resp_tampered_db.status_code == 409, resp_tampered_db.text
    assert "checksum" in resp_tampered_db.json()["detail"].lower()

    # 4. Delete an output row in real SQLite -> 409 incomplete_rows
    with closing(sqlite3.connect(catalog_db)) as conn:
        conn.execute(
            "DELETE FROM model_output_taxa WHERE model_artifact_id = ? AND output_index = 2",
            (artifact_id,),
        )
        conn.commit()
    real_status.invalidate()
    resp_incomplete = await client.post("/api/models/convnext_large_inat21/activate")
    assert resp_incomplete.status_code == 409, resp_incomplete.text
    assert "incomplete" in resp_incomplete.json()["detail"].lower()

    # 5. Missing real SQLite file -> 409 unavailable
    catalog_db.unlink()
    real_status.invalidate()
    resp_missing = await client.post("/api/models/convnext_large_inat21/activate")
    assert resp_missing.status_code == 409, resp_missing.text
    assert "unavailable" in resp_missing.json()["detail"].lower()
