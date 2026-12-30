import os
import json

import pytest

from app.config import settings
from app.services.model_manager import RETIRED_CLASSIFIER_MODEL_IDS, ModelManager


def test_swap_model_dirs_rolls_back_on_rename_failure(tmp_path, monkeypatch):
    manager = ModelManager()

    target_dir = tmp_path / "convnext_large_inat21"
    staged_dir = tmp_path / "convnext_large_inat21.download"
    target_dir.mkdir(parents=True, exist_ok=True)
    staged_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / "labels.txt").write_text("old-labels\n", encoding="utf-8")
    (staged_dir / "labels.txt").write_text("new-labels\n", encoding="utf-8")

    real_rename = os.rename
    staged_to_target_seen = {"value": False}

    def flaky_rename(src, dst):
        if os.path.abspath(src) == os.path.abspath(str(staged_dir)) and os.path.abspath(dst) == os.path.abspath(
            str(target_dir)
        ):
            staged_to_target_seen["value"] = True
            raise OSError("injected rename failure")
        return real_rename(src, dst)

    monkeypatch.setattr(os, "rename", flaky_rename)

    with pytest.raises(OSError):
        manager._swap_model_dirs(str(staged_dir), str(target_dir))

    assert staged_to_target_seen["value"] is True
    assert (target_dir / "labels.txt").read_text(encoding="utf-8") == "old-labels\n"


def test_validate_download_payload_requires_labels(tmp_path):
    manager = ModelManager()
    staged_dir = tmp_path / "mobilenet_v2_birds.download"
    staged_dir.mkdir(parents=True, exist_ok=True)
    (staged_dir / "model.tflite").write_bytes(b"fake-model")

    meta = {
        "id": "mobilenet_v2_birds",
        "runtime": "tflite",
        "labels_url": "https://example.invalid/labels.txt",
        "download_url": "https://example.invalid/model.tflite",
    }

    with pytest.raises(RuntimeError, match="labels.txt"):
        manager._validate_download_payload(meta, str(staged_dir), "model.tflite")


def test_validate_download_payload_requires_model_config(tmp_path):
    manager = ModelManager()
    staged_dir = tmp_path / "mobilenet_v2_birds.download"
    staged_dir.mkdir(parents=True, exist_ok=True)
    (staged_dir / "model.tflite").write_bytes(b"fake-model")
    (staged_dir / "labels.txt").write_text("label\n", encoding="utf-8")

    meta = {
        "id": "mobilenet_v2_birds",
        "runtime": "tflite",
        "labels_url": "https://example.invalid/labels.txt",
        "download_url": "https://example.invalid/model.tflite",
        "model_config_url": "https://example.invalid/model_config.json",
    }

    with pytest.raises(RuntimeError, match="model_config.json"):
        manager._validate_download_payload(meta, str(staged_dir), "model.tflite")


def test_validate_download_payload_requires_onnx_weights_when_configured(tmp_path):
    manager = ModelManager()
    staged_dir = tmp_path / "convnext_large_inat21.download"
    staged_dir.mkdir(parents=True, exist_ok=True)
    (staged_dir / "model.onnx").write_bytes(b"fake-onnx")
    (staged_dir / "labels.txt").write_text("label\n", encoding="utf-8")

    meta = {
        "id": "convnext_large_inat21",
        "runtime": "onnx",
        "labels_url": "https://example.invalid/labels.txt",
        "download_url": "https://example.invalid/model.onnx",
        "weights_url": "https://example.invalid/model.onnx.data",
    }

    with pytest.raises(RuntimeError, match="model.onnx.data"):
        manager._validate_download_payload(meta, str(staged_dir), "model.onnx")


def test_load_active_model_id_respects_selection(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))
    config_path = tmp_path / "active_model.json"
    config_path.write_text(json.dumps({"active_model_id": "eva02_large_inat21"}), encoding="utf-8")

    manager = ModelManager()
    assert manager.active_model_id == "eva02_large_inat21"


@pytest.mark.asyncio
async def test_reconcile_retired_selection_prefers_installed_convnext_large(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))
    active_path = tmp_path / "active_model.json"
    active_path.write_text(json.dumps({"active_model_id": "moganet_s_eu_common"}), encoding="utf-8")

    convnext_dir = tmp_path / "convnext_large_inat21"
    convnext_dir.mkdir()
    (convnext_dir / "model.onnx").write_bytes(b"convnext")
    (convnext_dir / "model.onnx.data").write_bytes(b"weights")
    (convnext_dir / "labels.txt").write_text("bird\n", encoding="utf-8")
    (convnext_dir / "model_config.json").write_text("{}", encoding="utf-8")

    saved: list[tuple[str, str]] = []

    async def fake_save(candidate):
        saved.append((candidate.classification.model, candidate.classification.inference_provider))

    monkeypatch.setattr(type(settings), "save", fake_save)
    monkeypatch.setattr(
        "app.services.model_manager.activation_provider_recommendation",
        lambda _model_id, **_kwargs: "intel_npu",
    )
    original_model = settings.classification.model
    original_provider = settings.classification.inference_provider
    try:
        settings.classification.model = "moganet_s_eu_common"
        settings.classification.inference_provider = "intel_gpu"
        manager = ModelManager()

        replacement = await manager.reconcile_retired_model_selection()

        assert replacement == "convnext_large_inat21"
        assert manager.active_model_id == "convnext_large_inat21"
        assert settings.classification.model == "convnext_large_inat21"
        assert settings.classification.inference_provider == "intel_npu"
        assert json.loads(active_path.read_text(encoding="utf-8")) == {"active_model_id": "convnext_large_inat21"}
        assert saved == [("convnext_large_inat21", "intel_npu")]
    finally:
        settings.classification.model = original_model
        settings.classification.inference_provider = original_provider


@pytest.mark.asyncio
async def test_reconcile_retired_selection_uses_bundled_fallback_when_convnext_is_absent(tmp_path, monkeypatch):
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(models_dir))
    active_path = models_dir / "active_model.json"
    active_path.write_text(json.dumps({"active_model_id": "uniformer_s_eu_common"}), encoding="utf-8")

    bundled_dir = tmp_path / "bundled"
    bundled_dir.mkdir()
    (bundled_dir / "model.tflite").write_bytes(b"mobilenet")
    (bundled_dir / "labels.txt").write_text("bird\n", encoding="utf-8")
    monkeypatch.setattr("app.services.model_manager.BUNDLED_MODELS_DIR", str(bundled_dir))

    async def fake_save(_self):
        return None

    monkeypatch.setattr(type(settings), "save", fake_save)
    original_model = settings.classification.model
    original_provider = settings.classification.inference_provider
    try:
        settings.classification.model = "uniformer_s_eu_common"
        settings.classification.inference_provider = "intel_npu"
        manager = ModelManager()

        replacement = await manager.reconcile_retired_model_selection()

        assert replacement == "mobilenet_v2_birds"
        assert manager.active_model_id == "mobilenet_v2_birds"
        assert settings.classification.model == "mobilenet_v2_birds"
        assert settings.classification.inference_provider == "auto"
    finally:
        settings.classification.model = original_model
        settings.classification.inference_provider = original_provider


@pytest.mark.asyncio
async def test_reconcile_retired_selection_does_not_change_current_convnext_selection(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))
    (tmp_path / "active_model.json").write_text(
        json.dumps({"active_model_id": "convnext_large_inat21"}),
        encoding="utf-8",
    )
    save_called = False

    async def fake_save(_self):
        nonlocal save_called
        save_called = True

    monkeypatch.setattr(type(settings), "save", fake_save)
    original_model = settings.classification.model
    original_provider = settings.classification.inference_provider
    try:
        settings.classification.model = "convnext_large_inat21"
        settings.classification.inference_provider = "intel_npu"
        manager = ModelManager()

        replacement = await manager.reconcile_retired_model_selection()

        assert replacement is None
        assert manager.active_model_id == "convnext_large_inat21"
        assert settings.classification.inference_provider == "intel_npu"
        assert save_called is False
    finally:
        settings.classification.model = original_model
        settings.classification.inference_provider = original_provider


def test_resolve_models_dir_prefers_model_dir_env(tmp_path, monkeypatch):
    from app.services import model_manager as model_manager_module

    env_dir = tmp_path / "env-models"

    monkeypatch.setenv("MODEL_DIR", str(env_dir))
    monkeypatch.setattr(model_manager_module.os.path, "isdir", lambda path: path != "/data")
    real_join = os.path.join

    def fake_makedirs(path, exist_ok=False):
        if path == str(env_dir):
            return None
        raise AssertionError(f"unexpected makedirs path: {path}")

    monkeypatch.setattr(model_manager_module.os, "makedirs", fake_makedirs)
    monkeypatch.setattr(
        model_manager_module.os.path,
        "join",
        lambda *parts: real_join(*parts),
    )

    resolved = model_manager_module._resolve_models_dir()

    assert resolved == str(env_dir)


def test_resolve_models_dir_prefers_data_models_over_packaged_legacy_default(tmp_path, monkeypatch):
    from app.services import model_manager as model_manager_module

    monkeypatch.setenv("MODEL_DIR", "/app/data/models")
    monkeypatch.setattr(model_manager_module.os.path, "isdir", lambda path: path == "/data")
    real_join = os.path.join
    makedirs_calls = []

    def fake_makedirs(path, exist_ok=False):
        makedirs_calls.append(path)

    monkeypatch.setattr(model_manager_module.os.path, "join", real_join)
    monkeypatch.setattr(model_manager_module.os, "makedirs", fake_makedirs)

    resolved = model_manager_module._resolve_models_dir()

    assert resolved == os.path.abspath("/data/models")
    assert makedirs_calls and makedirs_calls[0] == os.path.abspath("/data/models")


def test_resolve_models_dir_falls_back_when_data_models_unwritable(tmp_path, monkeypatch):
    from app.services import model_manager as model_manager_module

    fallback_dir = tmp_path / "fallback-models"
    fallback_dir_abs = os.path.abspath(str(fallback_dir))

    monkeypatch.delenv("MODEL_DIR", raising=False)
    monkeypatch.setattr(model_manager_module.os.path, "isdir", lambda path: path == "/data")

    real_join = os.path.join

    def fake_join(*parts):
        if parts and parts[-1] == "../../data/models":
            return str(fallback_dir)
        return real_join(*parts)

    def fake_makedirs(path, exist_ok=False):
        if path == os.path.abspath("/data/models"):
            raise PermissionError("no write access")
        if path == fallback_dir_abs:
            return None
        raise AssertionError(f"unexpected makedirs path: {path}")

    monkeypatch.setattr(model_manager_module.os.path, "join", fake_join)
    monkeypatch.setattr(model_manager_module.os, "makedirs", fake_makedirs)

    resolved = model_manager_module._resolve_models_dir()

    assert resolved == fallback_dir_abs


def test_resolve_models_dir_uses_data_models_when_no_env_and_data_mounted(tmp_path, monkeypatch):
    """No MODEL_DIR env + /data is a directory → resolve to /data/models (the persistent volume path)."""
    from app.services import model_manager as model_manager_module

    monkeypatch.delenv("MODEL_DIR", raising=False)
    monkeypatch.setattr(model_manager_module.os.path, "isdir", lambda path: path == "/data")

    real_join = os.path.join

    makedirs_calls = []

    def fake_makedirs(path, exist_ok=False):
        makedirs_calls.append(path)

    monkeypatch.setattr(model_manager_module.os.path, "join", real_join)
    monkeypatch.setattr(model_manager_module.os, "makedirs", fake_makedirs)

    resolved = model_manager_module._resolve_models_dir()

    assert resolved == os.path.abspath("/data/models"), f"Expected /data/models, got {resolved!r}"
    assert makedirs_calls and makedirs_calls[0] == os.path.abspath("/data/models")


def test_maybe_migrate_legacy_models_dir_moves_packaged_default_into_persistent_dir(tmp_path, monkeypatch):
    from app.services import model_manager as model_manager_module

    legacy_dir = tmp_path / "legacy-models"
    target_dir = tmp_path / "persistent-models"
    legacy_model_dir = legacy_dir / "convnext_large_inat21"
    legacy_model_dir.mkdir(parents=True, exist_ok=True)
    target_dir.mkdir(parents=True, exist_ok=True)
    (legacy_model_dir / "model.onnx").write_bytes(b"onnx")
    (legacy_dir / "active_model.json").write_text('{"active_model_id":"convnext_large_inat21"}', encoding="utf-8")

    monkeypatch.setenv("MODEL_DIR", str(legacy_dir))
    monkeypatch.setattr(model_manager_module, "_PACKAGED_DEFAULT_MODEL_DIR", str(legacy_dir))
    monkeypatch.setattr(
        model_manager_module.os.path, "isdir", lambda path: str(path) in {"/data", str(legacy_dir), str(target_dir)}
    )

    model_manager_module._maybe_migrate_legacy_models_dir(str(target_dir))

    assert not (legacy_model_dir / "model.onnx").exists()
    assert not (legacy_dir / "active_model.json").exists()
    assert (target_dir / "convnext_large_inat21" / "model.onnx").exists()
    assert (target_dir / "active_model.json").exists()


def test_maybe_migrate_legacy_models_dir_does_not_override_conflicting_entries(tmp_path, monkeypatch):
    from app.services import model_manager as model_manager_module

    legacy_dir = tmp_path / "legacy-models"
    target_dir = tmp_path / "persistent-models"
    legacy_model_dir = legacy_dir / "convnext_large_inat21"
    target_model_dir = target_dir / "convnext_large_inat21"
    legacy_model_dir.mkdir(parents=True, exist_ok=True)
    target_model_dir.mkdir(parents=True, exist_ok=True)
    (legacy_model_dir / "model.onnx").write_bytes(b"legacy")
    (target_model_dir / "model.onnx").write_bytes(b"target")

    monkeypatch.setenv("MODEL_DIR", str(legacy_dir))
    monkeypatch.setattr(model_manager_module, "_PACKAGED_DEFAULT_MODEL_DIR", str(legacy_dir))
    monkeypatch.setattr(
        model_manager_module.os.path, "isdir", lambda path: str(path) in {"/data", str(legacy_dir), str(target_dir)}
    )

    model_manager_module._maybe_migrate_legacy_models_dir(str(target_dir))

    assert (legacy_model_dir / "model.onnx").read_bytes() == b"legacy"
    assert (target_model_dir / "model.onnx").read_bytes() == b"target"


def test_maybe_migrate_legacy_models_dir_merges_missing_entries_without_overwriting(tmp_path, monkeypatch):
    from app.services import model_manager as model_manager_module

    legacy_dir = tmp_path / "legacy-models"
    target_dir = tmp_path / "persistent-models"
    legacy_model_dir = legacy_dir / "convnext_large_inat21"
    target_model_dir = target_dir / "eva02_large_inat21"
    legacy_model_dir.mkdir(parents=True, exist_ok=True)
    target_model_dir.mkdir(parents=True, exist_ok=True)
    (legacy_model_dir / "model.onnx").write_bytes(b"legacy")
    (legacy_dir / "active_model.json").write_text('{"active_model_id":"convnext_large_inat21"}', encoding="utf-8")
    (target_model_dir / "model.onnx").write_bytes(b"target")

    monkeypatch.setenv("MODEL_DIR", str(legacy_dir))
    monkeypatch.setattr(model_manager_module, "_PACKAGED_DEFAULT_MODEL_DIR", str(legacy_dir))
    monkeypatch.setattr(
        model_manager_module.os.path, "isdir", lambda path: str(path) in {"/data", str(legacy_dir), str(target_dir)}
    )

    model_manager_module._maybe_migrate_legacy_models_dir(str(target_dir))

    assert not (legacy_model_dir / "model.onnx").exists()
    assert not (legacy_dir / "active_model.json").exists()
    assert (target_model_dir / "model.onnx").read_bytes() == b"target"
    assert (target_dir / "convnext_large_inat21" / "model.onnx").read_bytes() == b"legacy"
    assert (target_dir / "active_model.json").exists()


def test_get_active_model_spec_resolves_family_variant_paths_and_metadata(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))

    family_dir = tmp_path / "small_birds"
    na_dir = family_dir / "na"
    eu_dir = family_dir / "eu"
    na_dir.mkdir(parents=True, exist_ok=True)
    eu_dir.mkdir(parents=True, exist_ok=True)
    (na_dir / "model.onnx").write_bytes(b"na")
    (na_dir / "labels.txt").write_text("na-label\n", encoding="utf-8")
    (eu_dir / "model.onnx").write_bytes(b"eu")
    (eu_dir / "labels.txt").write_text("eu-label\n", encoding="utf-8")

    manager = ModelManager()
    manager.active_model_id = "small_birds"

    original_country = settings.location.country
    original_override = settings.classification.bird_model_region_override
    settings.location.country = "US"
    settings.classification.bird_model_region_override = "auto"
    try:
        na_spec = manager.get_active_model_spec()
        assert na_spec["resolved_region"] == "na"
        assert na_spec["model_path"] == str(na_dir / "model.onnx")
        assert na_spec["labels_path"] == str(na_dir / "labels.txt")
        assert na_spec["input_size"] == 224
        assert na_spec["label_grouping"]["strategy"] == "strip_trailing_parenthetical"
        assert na_spec["supported_inference_providers"] == ["cpu", "intel_cpu"]
        assert na_spec["candidate_inference_providers"] == ["cpu", "intel_cpu", "intel_gpu"]
        assert na_spec["crop_generator"]["enabled"] is True
        assert na_spec["crop_generator"]["input_context"]["is_cropped"] is True

        eu_spec = manager.get_active_model_spec(override="eu")
        assert eu_spec["resolved_region"] == "eu"
        assert eu_spec["model_path"] == str(eu_dir / "model.onnx")
        assert eu_spec["labels_path"] == str(eu_dir / "labels.txt")
        assert eu_spec["input_size"] == 384
        assert "intel_cpu" in eu_spec["supported_inference_providers"]
        assert "intel_gpu" not in eu_spec["supported_inference_providers"]
        assert "intel_gpu" in eu_spec["candidate_inference_providers"]
        assert "intel_npu" in eu_spec["candidate_inference_providers"]
        assert eu_spec["crop_generator"]["enabled"] is False
    finally:
        settings.location.country = original_country
        settings.classification.bird_model_region_override = original_override


def test_get_active_model_spec_ignores_legacy_crop_override_over_manifest_default(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))

    family_dir = tmp_path / "small_birds"
    na_dir = family_dir / "na"
    na_dir.mkdir(parents=True, exist_ok=True)
    (na_dir / "model.onnx").write_bytes(b"na")
    (na_dir / "labels.txt").write_text("na-label\n", encoding="utf-8")

    manager = ModelManager()
    manager.active_model_id = "small_birds"

    original_country = settings.location.country
    original_override = settings.classification.bird_model_region_override
    original_crop_model_overrides = getattr(settings.classification, "crop_model_overrides", None)
    original_crop_source_overrides = getattr(settings.classification, "crop_source_overrides", None)
    settings.location.country = "US"
    settings.classification.bird_model_region_override = "auto"
    monkeypatch.setattr(settings.classification, "crop_model_overrides", {"small_birds": "off"}, raising=False)
    monkeypatch.setattr(
        settings.classification, "crop_source_overrides", {"small_birds": "high_quality"}, raising=False
    )
    try:
        spec = manager.get_active_model_spec()

        assert spec["resolved_region"] == "na"
        assert spec["crop_generator"]["enabled"] is True
        assert spec["crop_generator"]["source_preference"] == "high_quality"
    finally:
        settings.location.country = original_country
        settings.classification.bird_model_region_override = original_override
        if original_crop_model_overrides is None:
            try:
                delattr(settings.classification, "crop_model_overrides")
            except AttributeError:
                pass
        else:
            settings.classification.crop_model_overrides = original_crop_model_overrides
        if original_crop_source_overrides is None:
            try:
                delattr(settings.classification, "crop_source_overrides")
            except AttributeError:
                pass
        else:
            settings.classification.crop_source_overrides = original_crop_source_overrides


def test_get_active_model_spec_allows_temporary_diagnostic_crop_override(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))

    family_dir = tmp_path / "small_birds"
    na_dir = family_dir / "na"
    na_dir.mkdir(parents=True, exist_ok=True)
    (na_dir / "model.onnx").write_bytes(b"na")
    (na_dir / "labels.txt").write_text("na-label\n", encoding="utf-8")

    manager = ModelManager()
    manager.active_model_id = "small_birds"

    original_country = settings.location.country
    original_override = settings.classification.bird_model_region_override
    settings.location.country = "US"
    settings.classification.bird_model_region_override = "auto"
    manager._diagnostic_crop_model_overrides = {"small_birds.na": "off"}
    manager._diagnostic_crop_source_overrides = {"small_birds.na": "standard"}
    try:
        spec = manager.get_active_model_spec()

        assert spec["resolved_region"] == "na"
        assert spec["crop_generator"]["enabled"] is False
        assert spec["crop_generator"]["source_preference"] == "standard"
    finally:
        settings.location.country = original_country
        settings.classification.bird_model_region_override = original_override


def test_get_active_model_spec_preserves_crop_policy_when_detector_not_installed(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))

    family_dir = tmp_path / "small_birds"
    na_dir = family_dir / "na"
    na_dir.mkdir(parents=True, exist_ok=True)
    (na_dir / "model.onnx").write_bytes(b"na")
    (na_dir / "labels.txt").write_text("na-label\n", encoding="utf-8")

    manager = ModelManager()
    manager.active_model_id = "small_birds"

    original_country = settings.location.country
    original_override = settings.classification.bird_model_region_override
    settings.location.country = "US"
    settings.classification.bird_model_region_override = "auto"
    try:
        spec = manager.get_active_model_spec()
        detector_spec = manager.get_crop_detector_spec()

        assert spec["resolved_region"] == "na"
        assert spec["crop_generator"]["enabled"] is True
        assert detector_spec["enabled_for_runtime"] is False
        assert detector_spec["reason"] == "not_installed"
    finally:
        settings.location.country = original_country
        settings.classification.bird_model_region_override = original_override


def test_get_active_model_spec_prefers_installed_model_config(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))

    model_dir = tmp_path / "convnext_large_inat21"
    model_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / "model.onnx").write_bytes(b"onnx")
    (model_dir / "labels.txt").write_text("label\n", encoding="utf-8")
    (model_dir / "model_config.json").write_text(
        json.dumps(
            {
                "runtime": "onnx",
                "input_size": 512,
                "preprocessing": {
                    "resize_mode": "center_crop",
                    "crop_pct": 0.9,
                    "mean": [0.1, 0.2, 0.3],
                    "std": [0.4, 0.5, 0.6],
                },
                "supported_inference_providers": ["cpu"],
                "label_grouping": {"strategy": "strip_trailing_parenthetical"},
            }
        ),
        encoding="utf-8",
    )

    manager = ModelManager()
    manager.active_model_id = "convnext_large_inat21"

    spec = manager.get_active_model_spec()

    assert spec["input_size"] == 512
    assert spec["preprocessing"]["resize_mode"] == "center_crop"
    assert spec["preprocessing"]["crop_pct"] == pytest.approx(0.9)
    assert spec["preprocessing"]["mean"] == [0.1, 0.2, 0.3]
    # Provider safety is application-owned: an old installed sidecar may supply
    # artifact preprocessing, but it cannot hide providers validated by the
    # current registry.
    assert spec["supported_inference_providers"] == ["cpu", "cuda", "intel_cpu", "intel_npu"]
    assert spec["label_grouping"]["strategy"] == "strip_trailing_parenthetical"


def test_get_active_model_spec_uses_registry_crop_policy_over_installed_model_config(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))

    model_dir = tmp_path / "convnext_large_inat21"
    model_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / "model.onnx").write_bytes(b"onnx")
    (model_dir / "labels.txt").write_text("label\n", encoding="utf-8")
    (model_dir / "model_config.json").write_text(
        json.dumps(
            {
                "runtime": "onnx",
                "input_size": 512,
                "crop_generator": {
                    "enabled": True,
                    "input_context": {"is_cropped": True},
                },
            }
        ),
        encoding="utf-8",
    )

    manager = ModelManager()
    manager.active_model_id = "convnext_large_inat21"

    spec = manager.get_active_model_spec()

    assert spec["crop_generator"]["enabled"] is False
    assert spec["crop_generator"].get("input_context") is None


def test_get_active_model_spec_keeps_family_registry_crop_policy_authoritative(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))

    family_dir = tmp_path / "small_birds"
    na_dir = family_dir / "na"
    na_dir.mkdir(parents=True, exist_ok=True)
    (na_dir / "model.onnx").write_bytes(b"onnx")
    (na_dir / "labels.txt").write_text("label\n", encoding="utf-8")
    (na_dir / "model_config.json").write_text(
        json.dumps(
            {
                "runtime": "onnx",
                "input_size": 224,
                "crop_generator": {
                    "enabled": True,
                    "input_context": {"is_cropped": True},
                },
            }
        ),
        encoding="utf-8",
    )

    manager = ModelManager()
    manager.active_model_id = "small_birds"

    original_country = settings.location.country
    original_override = settings.classification.bird_model_region_override
    settings.location.country = "US"
    settings.classification.bird_model_region_override = "auto"
    try:
        spec = manager.get_active_model_spec()

        assert spec["resolved_region"] == "na"
        assert spec["crop_generator"]["enabled"] is True
        assert spec["crop_generator"]["input_context"]["is_cropped"] is True
        assert spec["crop_generator"]["source_preference"] == "high_quality"
    finally:
        settings.location.country = original_country
        settings.classification.bird_model_region_override = original_override


def test_get_active_model_spec_ignores_invalid_installed_model_config_fields(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))

    model_dir = tmp_path / "convnext_large_inat21"
    model_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / "model.onnx").write_bytes(b"onnx")
    (model_dir / "labels.txt").write_text("label\n", encoding="utf-8")
    (model_dir / "model_config.json").write_text(
        json.dumps(
            {
                "runtime": {"bad": "type"},
                "input_size": "not-an-int",
                "preprocessing": "not-a-dict",
                "supported_inference_providers": "cpu",
                "label_grouping": ["bad"],
            }
        ),
        encoding="utf-8",
    )

    manager = ModelManager()
    manager.active_model_id = "convnext_large_inat21"

    spec = manager.get_active_model_spec()

    assert spec["runtime"] == "onnx"
    assert spec["input_size"] == 384
    assert spec["preprocessing"]["resize_mode"] == "center_crop"
    # ConvNeXt Large remains globally excluded from Intel GPU, but its NPU path
    # is validated on Arrow Lake (see tests/pure/test_model_openvino_npu.py).
    assert spec["supported_inference_providers"] == ["cpu", "cuda", "intel_cpu", "intel_npu"]
    assert spec["label_grouping"] == {}


def test_get_active_model_spec_uses_registry_provider_policy_when_installed_sidecar_is_stale(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))

    model_dir = tmp_path / "eva02_large_inat21"
    model_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / "model.onnx").write_bytes(b"onnx")
    (model_dir / "labels.txt").write_text("label\n", encoding="utf-8")
    (model_dir / "model_config.json").write_text(
        json.dumps(
            {
                "runtime": "onnx",
                "supported_inference_providers": ["legacy_unsupported", "intel_cpu", "cpu"],
            }
        ),
        encoding="utf-8",
    )

    manager = ModelManager()
    manager.active_model_id = "eva02_large_inat21"

    spec = manager.get_active_model_spec()

    assert spec["supported_inference_providers"] == ["cpu", "cuda", "intel_cpu", "intel_npu"]
    assert spec["model_config_warnings"] == [
        "Installed model_config.json provider metadata is stale; current registry policy was applied "
        "(removed: legacy_unsupported; added: cuda, intel_npu)."
    ]
    assert spec["model_config_provider_warnings"] == spec["model_config_warnings"]
    assert spec["model_config_registry_unsupported_providers"] == ["legacy_unsupported"]
    assert spec["model_config_registry_missing_providers"] == ["cuda", "intel_npu"]


def test_get_active_model_spec_falls_back_to_registry_when_installed_provider_list_is_only_unsupported(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))

    model_dir = tmp_path / "eva02_large_inat21"
    model_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / "model.onnx").write_bytes(b"onnx")
    (model_dir / "labels.txt").write_text("label\n", encoding="utf-8")
    (model_dir / "model_config.json").write_text(
        json.dumps(
            {
                "runtime": "onnx",
                # Synthetic unsupported provider — exercises the
                # all-unsupported fallback path now that intel_gpu is in
                # the registry list.
                "supported_inference_providers": ["legacy_unsupported"],
            }
        ),
        encoding="utf-8",
    )

    manager = ModelManager()
    manager.active_model_id = "eva02_large_inat21"

    spec = manager.get_active_model_spec()

    assert spec["supported_inference_providers"] == ["cpu", "cuda", "intel_cpu", "intel_npu"]
    assert spec["model_config_warnings"] == [
        "Installed model_config.json provider metadata is stale; current registry policy was applied "
        "(removed: legacy_unsupported; added: cpu, cuda, intel_cpu, intel_npu)."
    ]


def test_get_active_model_spec_treats_host_gated_gpu_as_candidate_and_adds_new_safe_npu(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))

    model_dir = tmp_path / "convnext_large_inat21"
    model_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / "model.onnx").write_bytes(b"onnx")
    (model_dir / "labels.txt").write_text("label\n", encoding="utf-8")
    (model_dir / "model_config.json").write_text(
        json.dumps(
            {
                "runtime": "onnx",
                "supported_inference_providers": ["cpu", "cuda", "intel_cpu", "intel_gpu"],
            }
        ),
        encoding="utf-8",
    )

    manager = ModelManager()
    manager.active_model_id = "convnext_large_inat21"

    spec = manager.get_active_model_spec()

    assert spec["supported_inference_providers"] == ["cpu", "cuda", "intel_cpu", "intel_npu"]
    assert spec["candidate_inference_providers"] == [
        "cpu",
        "cuda",
        "intel_cpu",
        "intel_gpu",
        "intel_npu",
    ]
    assert spec.get("model_config_registry_unsupported_providers", []) == []
    assert spec["model_config_registry_missing_providers"] == ["intel_npu"]


def test_get_active_model_spec_disables_invalid_crop_generator_in_installed_model_config(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))

    model_dir = tmp_path / "convnext_large_inat21"
    model_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / "model.onnx").write_bytes(b"onnx")
    (model_dir / "labels.txt").write_text("label\n", encoding="utf-8")
    (model_dir / "model_config.json").write_text(
        json.dumps(
            {
                "runtime": "onnx",
                "input_size": 512,
                "crop_generator": {
                    "enabled": "nope",
                    "input_context": "bad",
                },
            }
        ),
        encoding="utf-8",
    )

    manager = ModelManager()
    manager.active_model_id = "convnext_large_inat21"

    spec = manager.get_active_model_spec()

    assert spec["crop_generator"]["enabled"] is False


@pytest.mark.asyncio
async def test_list_installed_models_includes_downloaded_family(monkeypatch, tmp_path):
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))

    family_dir = tmp_path / "small_birds" / "na"
    family_dir.mkdir(parents=True, exist_ok=True)
    (family_dir / "model.onnx").write_bytes(b"na")
    (family_dir / "labels.txt").write_text("na-label\n", encoding="utf-8")

    manager = ModelManager()
    manager.active_model_id = "small_birds"

    installed = await manager.list_installed_models()
    by_id = {model.id: model for model in installed}

    assert "small_birds" in by_id
    assert by_id["small_birds"].path == str(family_dir / "model.onnx")
    assert by_id["small_birds"].labels_path == str(family_dir / "labels.txt")
    assert by_id["small_birds"].is_active is True


@pytest.mark.asyncio
async def test_list_installed_models_includes_crop_detector_when_downloaded(monkeypatch, tmp_path):
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))

    detector_dir = tmp_path / "bird_crop_detector"
    detector_dir.mkdir(parents=True, exist_ok=True)
    (detector_dir / "model.onnx").write_bytes(b"detector")
    (detector_dir / "labels.txt").write_text("bird\n", encoding="utf-8")
    (detector_dir / "model_config.json").write_text("{}", encoding="utf-8")

    installed = await ModelManager().list_installed_models()
    by_id = {model.id: model for model in installed}

    assert "bird_crop_detector" in by_id
    assert by_id["bird_crop_detector"].path == str(detector_dir / "model.onnx")
    assert by_id["bird_crop_detector"].metadata is not None


@pytest.mark.asyncio
async def test_list_installed_models_hides_retired_models_without_deleting_assets(monkeypatch, tmp_path):
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))

    retired_id = "moganet_s_eu_common"
    retired_dir = tmp_path / retired_id
    retired_dir.mkdir(parents=True, exist_ok=True)
    model_path = retired_dir / "model.onnx"
    labels_path = retired_dir / "labels.txt"
    model_path.write_bytes(b"retired-model")
    labels_path.write_text("bird\n", encoding="utf-8")

    installed = await ModelManager().list_installed_models()

    assert retired_id in RETIRED_CLASSIFIER_MODEL_IDS
    assert retired_id not in {model.id for model in installed}
    assert model_path.read_bytes() == b"retired-model"
    assert labels_path.read_text(encoding="utf-8") == "bird\n"


def test_exact_crop_detector_spec_never_falls_back_to_fast(monkeypatch, tmp_path):
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))
    fast_dir = tmp_path / "bird_crop_detector"
    fast_dir.mkdir(parents=True)
    (fast_dir / "model.onnx").write_bytes(b"fast")
    (fast_dir / "model_config.json").write_text("{}", encoding="utf-8")

    manager = ModelManager()
    runtime_spec = manager.get_crop_detector_spec("accurate")
    exact_spec = manager.get_crop_detector_spec_by_model_id("bird_crop_detector_accurate_yolox_tiny")

    assert runtime_spec["model_id"] == "bird_crop_detector"
    assert runtime_spec["reason"] == "fallback_fast"
    assert exact_spec["model_id"] == "bird_crop_detector_accurate_yolox_tiny"
    assert exact_spec["healthy"] is False
    assert exact_spec["reason"] == "not_installed"


def test_crop_detector_spec_reports_missing_fallback_rather_than_masking_it(monkeypatch, tmp_path):
    """A fallback that is itself uninstalled must not be reported as a healthy fallback.

    Selecting the accurate tier falls back to the fast detector. When neither is
    installed, cropping is off entirely, and the reason has to say so instead of
    reporting ``fallback_fast`` as though the fallback had succeeded.
    """
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))

    spec = ModelManager().get_crop_detector_spec("accurate")

    assert spec["model_id"] == "bird_crop_detector"
    assert spec["resolved_tier"] == "fast"
    assert spec["installed"] is False
    assert spec["enabled_for_runtime"] is False
    assert spec["reason"] == "not_installed"


def test_crop_detector_spec_reports_incomplete_fallback_install(monkeypatch, tmp_path):
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))
    fast_dir = tmp_path / "bird_crop_detector"
    fast_dir.mkdir(parents=True)
    (fast_dir / "model.onnx").write_bytes(b"fast")

    spec = ModelManager().get_crop_detector_spec("accurate")

    assert spec["installed"] is True
    assert spec["enabled_for_runtime"] is False
    assert spec["reason"] == "config_missing"


def test_exact_crop_detector_spec_rejects_classifier():
    with pytest.raises(ValueError, match="Unknown crop detector"):
        ModelManager().get_crop_detector_spec_by_model_id("mobilenet_v2_birds")


@pytest.mark.asyncio
async def test_list_installed_models_reports_incomplete_classifier_install(monkeypatch, tmp_path):
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))

    missing_labels_dir = tmp_path / "convnext_large_inat21"
    missing_labels_dir.mkdir(parents=True, exist_ok=True)
    (missing_labels_dir / "model.onnx").write_bytes(b"onnx")
    (missing_labels_dir / "model_config.json").write_text("{}", encoding="utf-8")

    missing_config_dir = tmp_path / "eva02_large_inat21"
    missing_config_dir.mkdir(parents=True, exist_ok=True)
    (missing_config_dir / "model.onnx").write_bytes(b"onnx")
    (missing_config_dir / "labels.txt").write_text("label\n", encoding="utf-8")

    installed = await ModelManager().list_installed_models()
    by_id = {model.id: model for model in installed}

    assert by_id["convnext_large_inat21"].ready is False
    assert by_id["convnext_large_inat21"].reason == "catalogue_unavailable"
    assert by_id["eva02_large_inat21"].ready is False
    assert by_id["eva02_large_inat21"].reason == "config_missing"


@pytest.mark.asyncio
async def test_activate_model_rejects_incomplete_classifier_install(monkeypatch, tmp_path):
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))

    model_dir = tmp_path / "convnext_large_inat21"
    model_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / "model.onnx").write_bytes(b"onnx")

    manager = ModelManager()

    assert await manager.activate_model("convnext_large_inat21") is False
    assert manager.active_model_id != "convnext_large_inat21"


def test_get_active_model_spec_falls_back_to_bundled_model_with_registry_contract(monkeypatch, tmp_path):
    monkeypatch.setattr("app.services.model_manager.MODELS_DIR", str(tmp_path))

    bundled_dir = tmp_path / "bundled"
    bundled_dir.mkdir()
    (bundled_dir / "model.tflite").write_bytes(b"tflite")
    (bundled_dir / "labels.txt").write_text("bird\n", encoding="utf-8")
    (bundled_dir / "model_config.json").write_text(
        json.dumps(
            {
                "model_id": "mobilenet_v2_birds",
                "runtime": "tflite",
                "input_size": 224,
                "supported_inference_providers": ["cpu"],
                "preprocessing": {
                    "color_space": "RGB",
                    "resize_mode": "letterbox",
                    "padding_color": 128,
                    "normalization": "uint8",
                },
                "crop_generator": {"enabled": True},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr("app.services.model_manager.BUNDLED_MODELS_DIR", str(bundled_dir))

    model_dir = tmp_path / "convnext_large_inat21"
    model_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / "model.onnx").write_bytes(b"onnx")

    manager = ModelManager()
    manager.active_model_id = "convnext_large_inat21"

    spec = manager.get_active_model_spec()

    assert spec["model_id"] == "mobilenet_v2_birds"
    assert spec["model_path"] == str(bundled_dir / "model.tflite")
    assert spec["labels_path"] == str(bundled_dir / "labels.txt")
    assert spec["preprocessing"]["padding_color"] == 128
    assert spec["supported_inference_providers"] == ["cpu"]


@pytest.mark.asyncio
async def test_list_available_models_returns_models_sorted_by_sort_order(monkeypatch):
    from app.services import model_manager as model_manager_module

    monkeypatch.setattr(
        model_manager_module,
        "REMOTE_REGISTRY",
        list(reversed(model_manager_module.REMOTE_REGISTRY)),
    )

    models = await ModelManager().list_available_models()

    assert [model.id for model in models] == [
        "bird_crop_detector",
        "bird_crop_detector_accurate_yolox_tiny",
        "bird_crop_detector_accurate_rfdetr_nano",
        "mobilenet_v2_birds",
        "flexivit_il_all",
        "small_birds",
        "rope_vit_b14_inat21",
        "medium_birds",
        "eu_medium_focalnet_b",
        "convnext_large_inat21",
        "eva02_large_inat21",
        "dinov2_b14_inat21_metadata_336",
        "rope_vit_b14_inat21_336",
        "rope_vit_b14_eu_common_336",
        "rope_deit3_m14_arabian_peninsula",
        "naflex_so150m_eu_common",
        "naflex_so150m_il_all",
        "vit_parallel_s16_eu_common",
        "bioclip25_inat9025",
    ]
    assert [model.sort_order for model in models] == [
        5,
        6,
        7,
        10,
        13,
        14,
        17,
        18,
        19,
        20,
        30,
        *range(45, 53),
    ]


def test_build_download_progress_is_monotonic_across_onnx_phases():
    manager = ModelManager()

    model_progress = manager._build_download_progress("model", downloaded=100, total=100)
    weights_progress = manager._build_download_progress("weights", downloaded=0, total=100)
    labels_progress = manager._build_download_progress("labels", downloaded=1, total=1)

    assert model_progress == 80.0
    assert weights_progress == 80.0
    assert labels_progress == 99.0


@pytest.mark.asyncio
async def test_download_payload_writes_model_config(tmp_path):
    manager = ModelManager()
    progress = type("Progress", (), {"progress": 0.0})()
    updates: list[float] = []

    def update_download_status(_model_id, _progress):
        updates.append(float(_progress.progress))

    manager._update_download_status = update_download_status  # type: ignore[method-assign]

    class FakeStreamResponse:
        def __init__(self, content: bytes):
            self.content = content
            self.headers = {"content-length": str(len(content))}

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return None

        def raise_for_status(self):
            return None

        async def aiter_bytes(self):
            yield self.content

    class FakeResponse:
        def __init__(self, content: bytes):
            self.content = content

        def raise_for_status(self):
            return None

    class FakeClient:
        def stream(self, _method, url, follow_redirects=True):
            payloads = {
                "https://example.invalid/model.onnx": b"onnx",
            }
            return FakeStreamResponse(payloads[url])

        async def get(self, url, follow_redirects=True):
            payloads = {
                "https://example.invalid/labels.txt": b"label\n",
                "https://example.invalid/model_config.json": json.dumps(
                    {
                        "runtime": "onnx",
                        "input_size": 224,
                        "preprocessing": {"resize_mode": "center_crop"},
                    }
                ).encode("utf-8"),
            }
            return FakeResponse(payloads[url])

    staged_dir = tmp_path / "stage"
    staged_dir.mkdir(parents=True, exist_ok=True)
    meta = {
        "id": "test-model",
        "runtime": "onnx",
        "download_url": "https://example.invalid/model.onnx",
        "labels_url": "https://example.invalid/labels.txt",
        "model_config_url": "https://example.invalid/model_config.json",
    }

    await manager._download_payload_to_dir(
        client=FakeClient(),
        model_meta=meta,
        staged_dir=str(staged_dir),
        progress=progress,
        progress_model_id="test-model",
        progress_start=0.0,
        progress_end=100.0,
    )

    assert (staged_dir / "model_config.json").exists()
    assert (
        json.loads((staged_dir / "model_config.json").read_text(encoding="utf-8"))["preprocessing"]["resize_mode"]
        == "center_crop"
    )
    assert updates


@pytest.mark.asyncio
async def test_download_payload_synthesizes_model_config_when_sidecar_download_fails(tmp_path):
    manager = ModelManager()
    progress = type("Progress", (), {"progress": 0.0})()

    class FakeStreamResponse:
        def __init__(self, content: bytes):
            self.content = content
            self.headers = {"content-length": str(len(content))}

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return None

        def raise_for_status(self):
            return None

        async def aiter_bytes(self):
            yield self.content

    class FakeResponse:
        def __init__(self, content: bytes):
            self.content = content

        def raise_for_status(self):
            return None

    class FakeClient:
        def stream(self, _method, url, follow_redirects=True):
            return FakeStreamResponse(b"onnx")

        async def get(self, url, follow_redirects=True):
            if url.endswith("labels.txt"):
                return FakeResponse(b"label\n")
            raise RuntimeError("sidecar fetch failed")

    staged_dir = tmp_path / "stage"
    staged_dir.mkdir(parents=True, exist_ok=True)
    meta = {
        "id": "test-model",
        "runtime": "onnx",
        "input_size": 256,
        "download_url": "https://example.invalid/model.onnx",
        "labels_url": "https://example.invalid/labels.txt",
        "model_config_url": "https://example.invalid/model_config.json",
        "preprocessing": {
            "resize_mode": "center_crop",
            "crop_pct": 0.95,
            "mean": [0.1, 0.2, 0.3],
            "std": [0.4, 0.5, 0.6],
        },
        "supported_inference_providers": ["cpu"],
    }

    await manager._download_payload_to_dir(
        client=FakeClient(),
        model_meta=meta,
        staged_dir=str(staged_dir),
        progress=progress,
        progress_model_id="test-model",
        progress_start=0.0,
        progress_end=100.0,
    )

    config = json.loads((staged_dir / "model_config.json").read_text(encoding="utf-8"))
    assert config["input_size"] == 256
    assert config["preprocessing"]["resize_mode"] == "center_crop"
    assert config["supported_inference_providers"] == ["cpu"]
