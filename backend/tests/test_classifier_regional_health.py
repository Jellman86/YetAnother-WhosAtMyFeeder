"""Health checks verify the active regional variant checksum for family models."""

from __future__ import annotations

import threading
import types

import pytest

from app.services import classifier_service as cs_module
from app.services import model_manager as mm_module
from app.services import species_catalog_status as status_module
from app.services.catalogue_labels import published_model_sha256


def _make_subprocess_service(worker_state: dict[str, object]) -> cs_module.ClassifierService:
    svc = object.__new__(cs_module.ClassifierService)
    svc._models = {}
    svc._models_lock = threading.RLock()
    svc._image_execution_mode = "subprocess"
    svc._model_id_override = None
    svc._runtime_invalid_output_failures = 0
    svc._runtime_fallback_recoveries = 0
    svc._runtime_benchmarks = {}
    svc._inference_health = types.SimpleNamespace(snapshot=lambda: {"status": "ok"})
    svc._admission_metrics = lambda: {}
    svc._describe_live_image_health = lambda _m: {"status": "ok"}
    svc._describe_background_image_health = lambda _m: {"status": "ok", "background_throttled": False}
    svc._effective_runtime_recovery = lambda _m: None
    svc._crop_detector_status = lambda _m: {"cpu_fallback": {"active": False}}
    svc._get_supervisor_metrics = lambda: {
        "live": {"workers": 1, "circuit_open": False, "last_exit_reason": "", "runtime": dict(worker_state)},
        "background": {"workers": 0, "circuit_open": False, "last_exit_reason": ""},
    }
    return svc


@pytest.mark.parametrize("family_id", ["small_birds", "medium_birds"])
def test_subprocess_health_reports_wrong_or_old_regional_model_checksum(tmp_path, monkeypatch, family_id):
    eu_sha = published_model_sha256(family_id, region="eu")
    na_sha = published_model_sha256(family_id, region="na")
    assert eu_sha and na_sha and eu_sha != na_sha

    variant_dir = tmp_path / family_id / "eu"
    variant_dir.mkdir(parents=True)
    model_file = variant_dir / "model.onnx"
    model_file.write_bytes(b"regional-weights")
    (variant_dir / "model_config.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr(mm_module, "MODELS_DIR", str(tmp_path))
    monkeypatch.setattr(mm_module.settings.classification, "bird_model_region_override", "eu")
    monkeypatch.setattr(
        "app.services.catalogue_labels.catalogue_labels_for_model",
        lambda sha: ["Bird"] if sha == eu_sha else None,
    )
    monkeypatch.setattr(
        status_module.species_catalog_status,
        "activation_check",
        lambda sha, **_kwargs: (
            {"verdict": "ready", "structural_ready": True}
            if sha == eu_sha
            else {"verdict": "unregistered", "structural_ready": False}
        ),
    )
    monkeypatch.setattr(cs_module, "artifact_digest", lambda _path: eu_sha)

    mgr = mm_module.ModelManager()
    mgr.active_model_id = family_id
    monkeypatch.setattr(mm_module, "model_manager", mgr)

    # Worker running the other region's weights (or an outdated file) must be flagged.
    worker_state: dict[str, object] = {
        "model_id": family_id,
        "loaded": True,
        "error": None,
        "model_sha256": na_sha,
    }
    svc = _make_subprocess_service(worker_state)

    mismatch = svc.check_health()
    assert mismatch["status"] == "error", mismatch
    assert mismatch["models"]["bird"]["loaded"] is False
    assert family_id in str(mismatch["models"]["bird"]["error"])

    # Once the worker loads the active region's expected checksum, Health reports ok.
    worker_state["model_sha256"] = eu_sha
    healthy = svc.check_health()
    assert healthy["status"] == "ok", healthy
    assert healthy["models"].get("bird") is None


@pytest.mark.parametrize("family_id", ["small_birds", "medium_birds"])
def test_catalogue_error_checks_regional_variant_checksum_when_runtime_falls_back(tmp_path, monkeypatch, family_id):
    eu_sha = published_model_sha256(family_id, region="eu")
    assert eu_sha

    monkeypatch.setattr(mm_module, "MODELS_DIR", str(tmp_path))
    monkeypatch.setattr(mm_module.settings.classification, "bird_model_region_override", "eu")
    mgr = mm_module.ModelManager()
    mgr.active_model_id = family_id
    monkeypatch.setattr(mm_module, "model_manager", mgr)

    checked_shas: list[str] = []

    def fake_activation_check(sha: str, **_kwargs):
        checked_shas.append(sha)
        return {"verdict": "unavailable", "structural_ready": False}

    monkeypatch.setattr(status_module.species_catalog_status, "activation_check", fake_activation_check)

    svc = _make_subprocess_service({})
    error = svc._active_model_catalogue_error()

    assert checked_shas == [eu_sha]
    assert error is not None
    assert f"Species catalogue verification failed for active model {family_id} (unavailable)" in error
