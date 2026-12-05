"""Pure rules for resolving which model named a detection (#1216)."""

from app.services.detection_presenter import detection_model_provenance


def test_explicit_classification_model_id_is_used_even_without_catalogue_artifact():
    model_id, model_name, artifact_id, output_index = detection_model_provenance(
        classification_model_id="bioclip25_inat9025",
        model_artifact_id=None,
        model_output_index=None,
        resolve_artifact_model_id=lambda _id: None,
    )
    assert model_id == "bioclip25_inat9025"
    assert model_name is not None and "BioCLIP" in model_name
    assert artifact_id is None
    assert output_index is None


def test_historical_detection_resolves_model_from_artifact_id():
    model_id, model_name, artifact_id, output_index = detection_model_provenance(
        classification_model_id=None,
        model_artifact_id=7,
        model_output_index=412,
        resolve_artifact_model_id=lambda aid: "small_birds/eu" if aid == 7 else None,
    )
    assert model_id == "small_birds/eu"
    assert model_name is not None and "(EU)" in model_name
    assert artifact_id == 7
    assert output_index == 412


def test_local_registry_prefix_is_stripped_when_resolving_from_artifact():
    model_id, model_name, artifact_id, output_index = detection_model_provenance(
        classification_model_id=None,
        model_artifact_id=9,
        model_output_index=12,
        resolve_artifact_model_id=lambda aid: "local:custom_feeder_v1" if aid == 9 else None,
    )
    assert model_id == "custom_feeder_v1"
    assert model_name == "custom_feeder_v1"
    assert artifact_id == 9
    assert output_index == 12


def test_non_model_detection_returns_all_none():
    assert detection_model_provenance(
        classification_model_id=None,
        model_artifact_id=None,
        model_output_index=None,
        resolve_artifact_model_id=lambda _id: "should_not_be_called",
    ) == (None, None, None, None)


def test_retired_or_custom_model_id_keeps_id_as_display_name():
    model_id, model_name, artifact_id, output_index = detection_model_provenance(
        classification_model_id="retired_custom_model_v2",
        model_artifact_id=None,
        model_output_index=None,
        resolve_artifact_model_id=lambda _id: None,
    )
    assert model_id == "retired_custom_model_v2"
    assert model_name == "retired_custom_model_v2"
    assert artifact_id is None
    assert output_index is None
