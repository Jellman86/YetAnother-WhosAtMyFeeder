import pytest
import asyncio
import math
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime
from app.services.detection_service import DetectionService
from app.repositories.detection_repository import Detection


@pytest.fixture
def mock_deps():
    with (
        patch("app.services.detection_service.get_db") as mock_get_db,
        patch("app.services.detection_service.DetectionRepository") as MockRepo,
        patch("app.services.held_species.get_db", mock_get_db),
        patch("app.services.held_species.DetectionRepository", MockRepo),
        patch("app.services.detection_service.taxonomy_service") as mock_taxonomy,
        patch("app.services.detection_service.broadcaster") as mock_broadcaster,
        patch("app.services.detection_service.birdweather_service") as mock_birdweather,
        patch("app.services.audio.audio_service.audio_service") as mock_audio,
    ):
        mock_db = AsyncMock()
        mock_db.commit = AsyncMock()
        mock_get_db.return_value.__aenter__.return_value = mock_db

        mock_repo = MockRepo.return_value
        mock_repo.update_video_classification = AsyncMock()
        mock_repo.update_primary_classification = AsyncMock(return_value=True)
        mock_repo.has_unchanged_initial_label_from = AsyncMock(return_value=False)
        mock_taxonomy.get_names = AsyncMock(
            return_value={"scientific_name": "New Sci", "common_name": "New Common", "taxa_id": 123}
        )

        mock_broadcaster.broadcast = AsyncMock()
        mock_birdweather.report_detection = AsyncMock(return_value=True)
        mock_audio.correlate_species = AsyncMock(return_value=(False, None, None))

        yield {
            "db": mock_db,
            "repo": mock_repo,
            "taxonomy": mock_taxonomy,
            "broadcaster": mock_broadcaster,
            "birdweather": mock_birdweather,
            "audio": mock_audio,
        }


@pytest.mark.asyncio
async def test_apply_video_result_overrides_lower_score(mock_deps):
    classifier = MagicMock()
    service = DetectionService(classifier)

    # Mock existing detection with lower score
    existing = MagicMock(spec=Detection)
    existing.score = 0.5
    existing.display_name = "Old Name"
    existing.category_name = "Old Name"
    existing.detection_time = datetime.now()
    existing.camera_name = "cam1"
    existing.is_hidden = False
    existing.audio_species = None
    existing.audio_score = None
    existing.audio_confirmed = False
    existing.video_classification_label = "New Species"
    existing.video_classification_score = 0.9
    existing.video_classification_status = "completed"

    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=existing)

    await service.apply_video_result("event1", "New Species", 0.9, 5)

    # Verify update_video_classification was called
    mock_deps["repo"].update_video_classification.assert_called_once()

    mock_deps["repo"].update_primary_classification.assert_awaited_once()


@pytest.mark.asyncio
async def test_apply_video_result_persists_the_actual_input_source(mock_deps):
    service = DetectionService(MagicMock())
    existing = MagicMock(spec=Detection)
    existing.score = 0.5
    existing.display_name = "Unknown Bird"
    existing.category_name = "Unknown Bird"
    existing.scientific_name = None
    existing.common_name = None
    existing.sub_label = None
    existing.frigate_score = None
    existing.detection_time = datetime.now()
    existing.camera_name = "cam1"
    existing.is_hidden = False
    existing.manual_tagged = False
    existing.audio_species = None
    existing.audio_score = None
    existing.audio_confirmed = False
    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=existing)

    await service.apply_video_result(
        "event1",
        "Columba palumbus",
        0.82,
        123,
        video_input_source="frigate_hint_crop",
        video_diagnostics={"performance": {"decode_strategy": "sequential_forward"}},
    )

    assert mock_deps["repo"].update_video_classification.await_args.kwargs["input_source"] == "frigate_hint_crop"
    assert mock_deps["repo"].update_video_classification.await_args.kwargs["diagnostics"] == {
        "performance": {"decode_strategy": "sequential_forward"}
    }


@pytest.mark.asyncio
async def test_apply_video_result_records_analysis_without_replacing_manual_identity(mock_deps):
    service = DetectionService(MagicMock())
    existing = MagicMock(spec=Detection)
    existing.score = 0.41
    existing.display_name = "Wood Pigeon"
    existing.category_name = "Columba palumbus"
    existing.scientific_name = "Columba palumbus"
    existing.common_name = "Wood Pigeon"
    existing.sub_label = None
    existing.frigate_score = 0.91
    existing.detection_time = datetime.now()
    existing.camera_name = "cam1"
    existing.is_hidden = False
    existing.is_favorite = False
    existing.manual_tagged = True
    existing.audio_species = None
    existing.audio_score = None
    existing.audio_confirmed = False
    existing.video_classification_label = None
    existing.video_classification_score = None
    existing.video_classification_status = "pending"
    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=existing)

    applied = await service.apply_video_result(
        "event1",
        "Streptopelia decaocto",
        0.99,
        7,
    )

    assert applied is False
    mock_deps["repo"].update_video_classification.assert_awaited_once()
    mock_deps["repo"].update_primary_classification.assert_not_awaited()
    mock_deps["taxonomy"].get_names.assert_not_called()
    mock_deps["audio"].correlate_species.assert_not_called()


@pytest.mark.asyncio
async def test_apply_async_refinement_can_promote_without_completing_video_job(mock_deps):
    service = DetectionService(MagicMock())
    existing = MagicMock(spec=Detection)
    existing.score = 0.51
    existing.display_name = "Unknown Bird"
    existing.category_name = "Unknown Bird"
    existing.scientific_name = None
    existing.common_name = None
    existing.detection_time = datetime.now()
    existing.camera_name = "cam1"
    existing.is_hidden = False
    existing.is_favorite = False
    existing.manual_tagged = False
    existing.sub_label = None
    existing.frigate_score = None
    existing.video_classification_label = None
    existing.video_classification_score = None
    existing.video_classification_status = "processing"
    mock_deps["repo"].get_by_frigate_event = AsyncMock(side_effect=[existing, existing])

    applied = await service.apply_video_result(
        "event1",
        "Columba palumbus",
        0.82,
        123,
        persist_video_result=False,
    )

    assert applied is True
    mock_deps["repo"].update_video_classification.assert_not_awaited()
    mock_deps["repo"].update_primary_classification.assert_awaited_once()


@pytest.mark.asyncio
async def test_apply_video_result_re_evaluates_audio(mock_deps):
    classifier = MagicMock()
    service = DetectionService(classifier)

    # Mock existing detection with audio that didn't match old ID
    # But WILL match the new video ID
    existing = MagicMock(spec=Detection)
    existing.score = 0.5
    existing.display_name = "Unknown Bird"
    existing.category_name = "Unknown Bird"
    existing.detection_time = datetime.now()
    existing.camera_name = "cam1"
    existing.is_hidden = False
    existing.audio_species = "Blue Jay"
    existing.audio_score = 0.9
    existing.audio_confirmed = False
    existing.video_classification_label = "Blue Jay"
    existing.video_classification_score = 0.8
    existing.video_classification_status = "completed"

    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=existing)

    # Mock successful audio correlation
    mock_deps["audio"].correlate_species = AsyncMock(return_value=(True, "Blue Jay", 0.9))

    await service.apply_video_result("event1", "Blue Jay", 0.8, 10)

    # Verify audio correlation was called with the scientific name
    mock_deps["audio"].correlate_species.assert_called_once()
    assert mock_deps["audio"].correlate_species.await_args.kwargs["taxonomy"] == {
        "scientific_name": "New Sci",
        "common_name": "New Common",
    }

    assert mock_deps["repo"].update_primary_classification.await_args.kwargs["audio_confirmed"] is True


@pytest.mark.asyncio
async def test_apply_video_result_normalizes_birder_taxonomy_labels(mock_deps):
    classifier = MagicMock()
    service = DetectionService(classifier)

    existing = MagicMock(spec=Detection)
    existing.score = 0.1
    existing.display_name = "Unknown Bird"
    existing.category_name = "Unknown Bird"
    existing.sub_label = None
    existing.frigate_score = 0.0
    existing.detection_time = datetime.now()
    existing.camera_name = "cam1"
    existing.is_hidden = False
    existing.audio_species = None
    existing.audio_score = None
    existing.audio_confirmed = False
    existing.video_classification_label = None
    existing.video_classification_score = None
    existing.video_classification_status = "pending"

    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=existing)
    mock_deps["taxonomy"].get_names = AsyncMock(
        return_value={"scientific_name": "Panthera tigris", "common_name": "Tiger", "taxa_id": 321}
    )

    await service.apply_video_result(
        "event1",
        "04853_Animalia_Chordata_Mammalia_Carnivora_Felidae_Panthera_tigris",
        0.9,
        5,
    )

    mock_deps["repo"].update_video_classification.assert_called_once()
    assert mock_deps["repo"].update_video_classification.call_args.kwargs["label"] == "Panthera tigris"
    mock_deps["taxonomy"].get_names.assert_called_with("Panthera tigris", db=mock_deps["db"])


@pytest.mark.asyncio
async def test_apply_video_result_does_not_override_known_species_with_lower_score(mock_deps):
    classifier = MagicMock()
    service = DetectionService(classifier)

    existing = MagicMock(spec=Detection)
    existing.score = 0.95
    existing.display_name = "Great Tit"
    existing.category_name = "Great Tit"
    existing.detection_time = datetime.now()
    existing.camera_name = "cam1"
    existing.is_hidden = False
    existing.audio_species = None
    existing.audio_score = None
    existing.audio_confirmed = False
    existing.video_classification_label = None
    existing.video_classification_score = None
    existing.video_classification_status = "pending"

    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=existing)

    await service.apply_video_result("event1", "Blue Jay", 0.40, 2)

    mock_deps["repo"].update_video_classification.assert_called_once()
    # No primary UPDATE should run when lower-confidence video result does not beat a known species
    primary_updates = [call for call in mock_deps["db"].execute.call_args_list if "UPDATE detections" in call.args[0]]
    assert primary_updates == []
    mock_deps["audio"].correlate_species.assert_not_called()


@pytest.mark.asyncio
async def test_apply_video_result_does_not_override_when_video_stays_below_floor(mock_deps):
    classifier = MagicMock()
    service = DetectionService(classifier)

    existing = MagicMock(spec=Detection)
    existing.score = 0.35
    existing.display_name = "Great Tit"
    existing.category_name = "Parus major"
    existing.sub_label = None
    existing.frigate_score = 0.6
    existing.detection_time = datetime.now()
    existing.camera_name = "cam1"
    existing.is_hidden = False
    existing.audio_species = None
    existing.audio_score = None
    existing.audio_confirmed = False
    existing.video_classification_label = None
    existing.video_classification_score = None
    existing.video_classification_status = "pending"

    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=existing)

    # Even for a low-confidence primary label, auto video should not promote a
    # candidate that never clears the classifier floor.
    await service.apply_video_result("event1", "Blue Jay", 0.39, 2)

    mock_deps["repo"].update_video_classification.assert_called_once()
    primary_updates = [call for call in mock_deps["db"].execute.call_args_list if "UPDATE detections" in call.args[0]]
    assert primary_updates == []
    mock_deps["audio"].correlate_species.assert_not_called()


@pytest.mark.asyncio
async def test_apply_video_result_overrides_low_confidence_primary_when_video_clears_floor(mock_deps):
    classifier = MagicMock()
    service = DetectionService(classifier)

    existing = MagicMock(spec=Detection)
    existing.score = 0.43
    existing.display_name = "Anna's Hummingbird"
    existing.category_name = "Calypte anna"
    existing.scientific_name = "Calypte anna"
    existing.common_name = "Anna's Hummingbird"
    existing.sub_label = None
    existing.frigate_score = 0.55
    existing.detection_time = datetime.now()
    existing.camera_name = "cam1"
    existing.is_hidden = False
    existing.audio_species = None
    existing.audio_score = None
    existing.audio_confirmed = False
    existing.video_classification_label = None
    existing.video_classification_score = None
    existing.video_classification_status = "pending"
    existing.frigate_event = "event1"
    existing.manual_tagged = False
    existing.is_favorite = False
    existing.video_classification_provider = None
    existing.video_classification_backend = None
    existing.video_classification_model_id = None
    existing.video_classification_timestamp = None

    updated = MagicMock(spec=Detection)
    updated.frigate_event = "event1"
    updated.display_name = "Ruby-throated Hummingbird"
    updated.category_name = "Archilochus colubris"
    updated.scientific_name = "Archilochus colubris"
    updated.common_name = "Ruby-throated Hummingbird"
    updated.taxa_id = 111
    updated.score = 0.434
    updated.detection_time = existing.detection_time
    updated.camera_name = existing.camera_name
    updated.is_hidden = False
    updated.is_favorite = False
    updated.manual_tagged = False
    updated.audio_confirmed = False
    updated.audio_species = None
    updated.audio_score = None
    updated.video_classification_label = "Archilochus colubris"
    updated.video_classification_score = 0.434
    updated.video_classification_status = "completed"
    updated.video_classification_provider = "cuda"
    updated.video_classification_backend = "onnxruntime"
    updated.video_classification_model_id = "rope_vit_b14_inat21"
    updated.video_classification_timestamp = datetime.now()

    mock_deps["repo"].get_by_frigate_event = AsyncMock(side_effect=[existing, updated])
    mock_deps["taxonomy"].get_names = AsyncMock(
        return_value={
            "scientific_name": "Archilochus colubris",
            "common_name": "Ruby-throated Hummingbird",
            "taxa_id": 111,
        }
    )

    await service.apply_video_result("event1", "Archilochus colubris", 0.434, 2)

    primary_update = mock_deps["repo"].update_primary_classification.await_args.kwargs
    assert primary_update["display_name"] == "Ruby-throated Hummingbird"
    assert primary_update["category_name"] == "Archilochus colubris"
    assert primary_update["score"] == 0.434
    mock_deps["broadcaster"].broadcast.assert_awaited()


@pytest.mark.asyncio
async def test_apply_video_result_keeps_unknown_when_auto_video_score_stays_below_configured_floor(mock_deps):
    classifier = MagicMock()
    service = DetectionService(classifier)

    existing = MagicMock(spec=Detection)
    existing.score = 0.28
    existing.display_name = "Unknown Bird"
    existing.category_name = "Unknown Bird"
    existing.scientific_name = None
    existing.common_name = None
    existing.sub_label = None
    existing.frigate_score = 0.8
    existing.detection_time = datetime.now()
    existing.camera_name = "cam1"
    existing.is_hidden = False
    existing.audio_species = None
    existing.audio_score = None
    existing.audio_confirmed = False
    existing.video_classification_label = None
    existing.video_classification_score = None
    existing.video_classification_status = "pending"

    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=existing)

    await service.apply_video_result("event1", "Poecile carolinensis", 0.1478, 2)

    mock_deps["repo"].update_video_classification.assert_called_once()
    primary_updates = [call for call in mock_deps["db"].execute.call_args_list if "UPDATE detections" in call.args[0]]
    assert primary_updates == []
    mock_deps["taxonomy"].get_names.assert_not_called()
    mock_deps["audio"].correlate_species.assert_not_called()


@pytest.mark.asyncio
async def test_apply_video_result_respects_frigate_sublabel_disagreement_guard(mock_deps):
    classifier = MagicMock()
    service = DetectionService(classifier)

    existing = MagicMock(spec=Detection)
    existing.score = 0.60
    existing.display_name = "Woodpigeon"
    existing.category_name = "Columba palumbus"
    existing.sub_label = "Columba palumbus"
    existing.frigate_score = 0.82
    existing.detection_time = datetime.now()
    existing.camera_name = "cam1"
    existing.is_hidden = False
    existing.audio_species = None
    existing.audio_score = None
    existing.audio_confirmed = False
    existing.video_classification_label = None
    existing.video_classification_score = None
    existing.video_classification_status = "pending"

    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=existing)

    # Video disagrees with Frigate sublabel and is not confident enough to force override.
    await service.apply_video_result("event1", "Aegithalos caudatus", 0.80, 3688)

    mock_deps["repo"].update_video_classification.assert_called_once()
    primary_updates = [call for call in mock_deps["db"].execute.call_args_list if "UPDATE detections" in call.args[0]]
    assert primary_updates == []
    mock_deps["audio"].correlate_species.assert_not_called()


@pytest.mark.asyncio
async def test_apply_video_result_does_not_treat_object_score_as_sublabel_confidence(mock_deps):
    service = DetectionService(MagicMock())
    existing = MagicMock(spec=Detection)
    existing.score = 0.60
    existing.display_name = "Woodpigeon"
    existing.category_name = "Columba palumbus"
    existing.scientific_name = "Columba palumbus"
    existing.common_name = "Wood Pigeon"
    existing.sub_label = "Columba palumbus"
    existing.frigate_score = 0.99
    existing.detection_time = datetime.now()
    existing.camera_name = "cam1"
    existing.is_hidden = False
    existing.is_favorite = False
    existing.manual_tagged = False
    existing.audio_species = None
    existing.audio_score = None
    existing.audio_confirmed = False
    existing.video_classification_label = None
    existing.video_classification_score = None
    existing.video_classification_status = "pending"
    mock_deps["repo"].get_by_frigate_event = AsyncMock(side_effect=[existing, existing])

    applied = await service.apply_video_result("event1", "Aegithalos caudatus", 0.91, 4)

    assert applied is True
    mock_deps["repo"].update_primary_classification.assert_awaited_once()


@pytest.mark.asyncio
async def test_save_detection_reads_a_binomial_models_label_when_taxonomy_lookup_times_out(mock_deps):
    classifier = MagicMock()
    service = DetectionService(classifier)

    async def _slow_taxonomy(_label):
        await asyncio.sleep(0.05)
        return {"scientific_name": "ShouldNotReach"}

    mock_deps["taxonomy"].get_names = AsyncMock(side_effect=_slow_taxonomy)
    mock_deps["repo"].upsert_if_higher_score = AsyncMock(return_value=(True, False))
    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=None)

    with (
        patch("app.services.detection_service.TAXONOMY_LOOKUP_TIMEOUT_SECONDS", 0.01),
        patch(
            "app.services.detection_service.create_background_task", side_effect=lambda coro, name=None: coro.close()
        ),
        patch("app.services.detection_service.log") as mock_log,
    ):
        changed, inserted = await service.save_detection(
            frigate_event="evt-tax-timeout",
            camera="cam1",
            start_time=1700000000,
            classification={"label": "Parus major", "score": 0.93, "index": 1, "model_id": "eva02_large_inat21"},
            frigate_score=0.88,
            sub_label=None,
        )

    assert changed is True
    assert inserted is True
    detection = mock_deps["repo"].upsert_if_higher_score.await_args.args[0]
    assert detection.scientific_name == "Parus major"
    assert detection.common_name is None
    assert detection.display_name == "Parus major"
    mock_log.warning.assert_any_call(
        "Taxonomy lookup timed out during detection save",
        label="Parus major",
        timeout_seconds=0.01,
    )


@pytest.mark.asyncio
async def test_save_detection_keeps_an_unresolved_common_name_as_the_capture_label(mock_deps):
    service = DetectionService(MagicMock())
    label = "Uncatalogued bird name"
    mock_deps["taxonomy"].get_names.return_value = {"scientific_name": label, "is_not_found": True}
    mock_deps["repo"].upsert_if_higher_score = AsyncMock(return_value=(True, False))
    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=None)

    with patch(
        "app.services.detection_service.create_background_task", side_effect=lambda coro, name=None: coro.close()
    ):
        await service.save_detection(
            frigate_event="unresolved-snapshot",
            camera="cam1",
            start_time=1700000000,
            classification={"label": label, "score": 0.93, "index": 1},
            frigate_score=0.88,
            sub_label=None,
        )

    stored = mock_deps["repo"].upsert_if_higher_score.await_args.args[0]
    assert stored.display_name == stored.category_name == label
    assert stored.scientific_name is None


@pytest.mark.asyncio
async def test_video_promotion_keeps_an_unresolved_common_name_as_the_capture_label(mock_deps):
    service = DetectionService(MagicMock())
    label = "Uncatalogued bird name"
    existing = Detection(
        detection_time=datetime.now(),
        detection_index=0,
        score=0.2,
        display_name="Unknown Bird",
        category_name="Unknown Bird",
        frigate_event="unresolved-video",
        camera_name="cam1",
    )
    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=existing)
    mock_deps["taxonomy"].get_names.return_value = {"scientific_name": label, "is_not_found": True}

    assert await service.apply_video_result(existing.frigate_event, label, 0.95, 1)

    stored = mock_deps["repo"].update_primary_classification.await_args.kwargs
    assert stored["display_name"] == stored["category_name"] == label
    assert stored["scientific_name"] is None
    assert mock_deps["audio"].correlate_species.await_args.kwargs["species_name"] == label


def _unresolved_video_capture(frigate_event: str) -> Detection:
    return Detection(
        detection_time=datetime.now(),
        detection_index=0,
        score=0.2,
        display_name="Unknown Bird",
        category_name="Unknown Bird",
        frigate_event=frigate_event,
        camera_name="cam1",
    )


async def _save_with_taxonomy(service: DetectionService, mock_deps, frigate_event: str, classification: dict):
    mock_deps["repo"].upsert_if_higher_score = AsyncMock(return_value=(True, False))
    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=None)
    with (
        patch("app.services.detection_service.TAXONOMY_LOOKUP_TIMEOUT_SECONDS", 0.01),
        patch(
            "app.services.detection_service.create_background_task", side_effect=lambda coro, name=None: coro.close()
        ),
    ):
        await service.save_detection(
            frigate_event=frigate_event,
            camera="cam1",
            start_time=1700000000,
            classification=classification,
            frigate_score=0.88,
            sub_label=None,
        )
    return mock_deps["repo"].upsert_if_higher_score.await_args.args[0]


async def _never_answers(_label, **_kwargs):
    await asyncio.sleep(0.05)
    return {"scientific_name": "ShouldNotReach"}


@pytest.mark.asyncio
async def test_a_timed_out_lookup_never_stores_a_common_name_label_as_the_scientific_name(mock_deps):
    mock_deps["taxonomy"].get_names = AsyncMock(side_effect=_never_answers)

    stored = await _save_with_taxonomy(
        DetectionService(MagicMock()),
        mock_deps,
        "timeout-common-name",
        {"label": "European Robin", "score": 0.93, "index": 1, "model_id": "eu_medium_focalnet_b"},
    )

    assert stored.display_name == stored.category_name == "European Robin"
    assert stored.scientific_name is None
    mock_deps["birdweather"].report_detection.assert_not_called()


@pytest.mark.asyncio
async def test_a_failed_lookup_never_stores_a_plumage_label_as_the_scientific_name(mock_deps):
    mock_deps["taxonomy"].get_names = AsyncMock(side_effect=RuntimeError("taxonomy service down"))
    label = "Lesser Goldfinch (Female/juvenile)"

    stored = await _save_with_taxonomy(
        DetectionService(MagicMock()),
        mock_deps,
        "failed-plumage-label",
        {"label": label, "score": 0.93, "index": 1, "model_id": "small_birds"},
    )

    assert stored.display_name == stored.category_name == label
    assert stored.scientific_name is None


@pytest.mark.asyncio
async def test_a_timed_out_lookup_does_not_trust_a_binomial_shape_from_an_undeclared_model(mock_deps):
    mock_deps["taxonomy"].get_names = AsyncMock(side_effect=_never_answers)

    stored = await _save_with_taxonomy(
        DetectionService(MagicMock()),
        mock_deps,
        "timeout-sideloaded",
        {"label": "African crake", "score": 0.93, "index": 1, "model_id": "sideloaded_model"},
    )

    assert stored.display_name == "African crake"
    assert stored.scientific_name is None


@pytest.mark.asyncio
async def test_a_lookup_miss_keeps_the_binomial_a_scientific_model_declares(mock_deps):
    mock_deps["taxonomy"].get_names.return_value = {"scientific_name": "Parus major", "is_not_found": True}

    stored = await _save_with_taxonomy(
        DetectionService(MagicMock()),
        mock_deps,
        "miss-binomial-model",
        {"label": "Parus major", "score": 0.93, "index": 1, "model_id": "eva02_large_inat21"},
    )

    assert stored.scientific_name == "Parus major"


@pytest.mark.asyncio
async def test_a_lookup_miss_keeps_the_binomial_a_hierarchy_model_reports(mock_deps):
    # The classifier hands out a hierarchy line already shortened to `Genus species`.
    mock_deps["taxonomy"].get_names.return_value = {"scientific_name": "Cyanistes caeruleus", "is_not_found": True}

    stored = await _save_with_taxonomy(
        DetectionService(MagicMock()),
        mock_deps,
        "miss-hierarchy-model",
        {"label": "Cyanistes caeruleus", "score": 0.93, "index": 1, "model_id": "rope_vit_b14_inat21"},
    )

    assert stored.scientific_name == "Cyanistes caeruleus"


@pytest.mark.parametrize(
    ("model_id", "label", "expected"),
    [
        ("eva02_large_inat21", "Parus major", "Parus major"),
        (
            "rope_vit_b14_inat21",
            "04815_Animalia_Chordata_Aves_Passeriformes_Paridae_Cyanistes_caeruleus",
            "Cyanistes caeruleus",
        ),
        ("mobilenet_v2_birds", "Ardea herodias occidentalis (Great White Heron)", "Ardea herodias occidentalis"),
    ],
)
@pytest.mark.asyncio
async def test_snapshot_ingest_reads_the_format_of_the_weights_that_ran(mock_deps, model_id, label, expected):
    from app.services.catalogue_labels import published_model_sha256

    service = DetectionService(MagicMock())
    mock_deps["taxonomy"].get_names = AsyncMock(side_effect=_never_answers)
    prediction, _ = service.filter_and_label(
        {"label": label, "score": 0.99, "index": 1, "model_sha256": published_model_sha256(model_id)},
        "offline-snapshot",
    )

    stored = await _save_with_taxonomy(service, mock_deps, "offline-snapshot", prediction)

    assert stored.scientific_name == expected
    assert mock_deps["birdweather"].report_detection.call_args.kwargs["scientific_name"] == expected


@pytest.mark.asyncio
async def test_a_frigate_sublabel_fallback_stores_no_scientific_name_when_the_lookup_times_out(mock_deps):
    mock_deps["taxonomy"].get_names = AsyncMock(side_effect=_never_answers)

    stored = await _save_with_taxonomy(
        DetectionService(MagicMock()),
        mock_deps,
        "timeout-frigate-fallback",
        {"label": "Parus major", "score": 0.93, "index": -1, "source": "frigate_fallback"},
    )

    assert stored.scientific_name is None


@pytest.mark.asyncio
async def test_video_promotion_never_stores_an_unresolved_common_name_as_the_scientific_name(mock_deps):
    existing = _unresolved_video_capture("video-unresolved-common")
    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=existing)
    mock_deps["taxonomy"].get_names.return_value = {}

    assert await DetectionService(MagicMock()).apply_video_result(
        existing.frigate_event, "European Robin", 0.95, 1, video_model_id="eu_medium_focalnet_b"
    )

    stored = mock_deps["repo"].update_primary_classification.await_args.kwargs
    assert stored["display_name"] == stored["category_name"] == "European Robin"
    assert stored["scientific_name"] is None
    assert mock_deps["audio"].correlate_species.await_args.kwargs["species_name"] == "European Robin"


@pytest.mark.asyncio
async def test_video_promotion_keeps_the_binomial_a_scientific_model_declares_on_a_miss(mock_deps):
    existing = _unresolved_video_capture("video-miss-binomial")
    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=existing)
    mock_deps["taxonomy"].get_names.return_value = {"scientific_name": "Parus major", "is_not_found": True}

    assert await DetectionService(MagicMock()).apply_video_result(
        existing.frigate_event, "Parus major", 0.95, 1, video_model_id="eva02_large_inat21"
    )

    assert mock_deps["repo"].update_primary_classification.await_args.kwargs["scientific_name"] == "Parus major"


@pytest.mark.parametrize(
    ("lookup_failure", "label", "model_id", "manual_override", "expected"),
    [
        (_never_answers, "European Robin", "eu_medium_focalnet_b", False, None),
        (RuntimeError("lookup failed"), "Parus major", "eva02_large_inat21", True, "Parus major"),
    ],
    ids=["promotion-after-timeout", "override-after-error"],
)
@pytest.mark.asyncio
async def test_video_identification_survives_taxonomy_failure(
    mock_deps, lookup_failure, label, model_id, manual_override, expected
):
    existing = _unresolved_video_capture("video-lookup-failure")
    if manual_override:
        existing.display_name = existing.category_name = "Wood Pigeon"
        existing.scientific_name = "Columba palumbus"
        existing.score = 0.99
    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=existing)
    mock_deps["taxonomy"].get_names = AsyncMock(side_effect=lookup_failure)

    with patch("app.services.detection_service.TAXONOMY_LOOKUP_TIMEOUT_SECONDS", 0.01):
        assert await DetectionService(MagicMock()).apply_video_result(
            existing.frigate_event, label, 0.95, 1, video_model_id=model_id, manual_tagged=manual_override
        )

    stored = mock_deps["repo"].update_primary_classification.await_args.kwargs
    assert stored["category_name"] == label
    assert stored["scientific_name"] == expected


@pytest.mark.parametrize("reading", ["snapshot", "video"])
@pytest.mark.asyncio
async def test_higher_score_for_same_label_keeps_and_broadcasts_known_taxonomy(monkeypatch, reading):
    from app.database import get_db
    from app.repositories.detection_repository import DetectionRepository

    taxonomy = AsyncMock(side_effect=_never_answers)
    monkeypatch.setattr("app.services.detection_service.taxonomy_service.get_names", taxonomy)
    monkeypatch.setattr("app.services.detection_service.TAXONOMY_LOOKUP_TIMEOUT_SECONDS", 0.01)
    monkeypatch.setattr(
        "app.services.audio.audio_service.audio_service.correlate_species",
        AsyncMock(return_value=(False, None, None)),
    )
    service = DetectionService(MagicMock())
    service.broadcaster = AsyncMock()
    event_id = f"same-label-{reading}"
    existing = Detection(
        detection_time=datetime.fromtimestamp(1700000000),
        detection_index=1,
        score=0.80,
        display_name="European Robin",
        category_name="European Robin",
        scientific_name="Erithacus rubecula",
        common_name="European Robin",
        taxa_id=13094,
        frigate_event=event_id,
        camera_name="cam1",
    )
    async with get_db() as db:
        assert await DetectionRepository(db).upsert_if_higher_score(existing) == (True, False)

    if reading == "snapshot":
        assert await service.save_detection(
            frigate_event=event_id,
            camera="cam1",
            start_time=1700000000,
            classification={"label": "European Robin", "score": 0.98, "index": 1},
            report_to_birdweather=False,
        ) == (True, False)
    else:
        assert await service.apply_video_result(event_id, "European Robin", 0.98, 1)

    saved = await service.get_detection_by_frigate_event(event_id)
    assert saved.score == pytest.approx(0.98)
    assert (saved.scientific_name, saved.common_name, saved.taxa_id) == (
        "Erithacus rubecula",
        "European Robin",
        13094,
    )
    public = service.broadcaster.broadcast.await_args.args[0]["data"]
    assert (public["scientific_name"], public["common_name"], public["taxa_id"]) == (
        "Erithacus rubecula",
        "European Robin",
        13094,
    )


@pytest.mark.asyncio
async def test_apply_video_result_blocks_variant_via_cached_taxonomy(mock_deps, monkeypatch):
    """Video promotion of a blocked species is caught even when the promoted label is a
    name variant, because the block check resolves taxonomy from the cache (issue #77)."""
    from app.config import settings
    from app.config_models import BlockedSpeciesEntry

    monkeypatch.setattr(settings.classification, "blocked_labels", [])
    monkeypatch.setattr(
        settings.classification,
        "blocked_species",
        [BlockedSpeciesEntry(scientific_name="Zenaida macroura", common_name="Mourning Dove", taxa_id=456)],
    )
    # The promoted label doesn't match the blocked entry by text; the cache resolves it.
    mock_deps["repo"].get_taxonomy_names = AsyncMock(
        return_value={"scientific_name": "Zenaida macroura", "common_name": "Mourning Dove", "taxa_id": 456}
    )

    existing = MagicMock(spec=Detection)
    existing.score = 0.3
    existing.display_name = "Unknown Bird"
    existing.category_name = "Unknown Bird"
    existing.detection_time = datetime.now()
    existing.camera_name = "cam1"
    existing.is_hidden = False
    existing.audio_species = None
    existing.audio_score = None
    existing.audio_confirmed = False
    existing.video_classification_label = None
    existing.video_classification_score = None
    existing.video_classification_status = "pending"
    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=existing)

    service = DetectionService(MagicMock())
    result = await service.apply_video_result("event1", "Turteltaube", 0.95, 5)

    # Recorded as completed-but-blocked, and NOT promoted to the blocked species.
    assert result is False
    assert mock_deps["repo"].update_video_classification.call_args.kwargs["blocked"] is True
    promotion = [c for c in mock_deps["db"].execute.call_args_list if "UPDATE detections" in c.args[0]]
    assert promotion == []


@pytest.mark.asyncio
async def test_save_detection_blocks_via_cache_when_live_taxonomy_fails(mock_deps, monkeypatch):
    """When the live taxonomy lookup fails, the block check still catches a blocked species
    by bridging identity through the taxonomy cache (issue #77 hardening)."""
    from app.config import settings
    from app.config_models import BlockedSpeciesEntry

    monkeypatch.setattr(settings.classification, "blocked_labels", [])
    monkeypatch.setattr(
        settings.classification,
        "blocked_species",
        [BlockedSpeciesEntry(scientific_name="Columba livia", common_name="Rock Pigeon", taxa_id=789)],
    )
    mock_deps["taxonomy"].get_names = AsyncMock(side_effect=RuntimeError("taxonomy service down"))
    mock_deps["repo"].get_taxonomy_names = AsyncMock(
        return_value={"scientific_name": "Columba livia", "common_name": "Rock Pigeon", "taxa_id": 789}
    )
    mock_deps["repo"].upsert_if_higher_score = AsyncMock(return_value=(True, True))
    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=None)

    service = DetectionService(MagicMock())
    changed, inserted = await service.save_detection(
        frigate_event="evt-blocked-variant",
        camera="cam1",
        start_time=1700000000,
        classification={"label": "Rock Dove", "score": 0.95, "index": 1},
        frigate_score=0.9,
        sub_label=None,
    )

    # The detection is blocked and never written.
    assert (changed, inserted) == (False, False)
    mock_deps["repo"].upsert_if_higher_score.assert_not_called()


def test_filter_and_label_rejects_non_finite_score():
    service = DetectionService(MagicMock())

    result, reason = service.filter_and_label(
        {"label": "Blue Jay", "score": math.nan, "index": 4},
        "evt-invalid-score",
    )

    assert result is None
    assert reason == "invalid_score"


def test_filter_and_label_rejects_model_abstention_labels():
    service = DetectionService(MagicMock())

    result, reason = service.filter_and_label(
        {"label": "No detection", "score": 0.99, "index": 0},
        "evt-no-detection",
    )

    assert result is None
    assert reason == "abstention_label"


def test_select_usable_classification_skips_unknown_top1_for_known_candidate():
    service = DetectionService(MagicMock())

    result, reason = service.select_usable_classification(
        [
            {"label": "Unknown", "score": 0.99, "index": 0},
            {"label": "Blue Tit", "score": 0.93, "index": 12},
        ],
        "evt-known-second",
    )

    assert result == {"label": "Blue Tit", "score": 0.93, "index": 12}
    assert reason == "threshold_passed"


def test_select_usable_classification_reports_last_rejection_when_all_abstain():
    service = DetectionService(MagicMock())

    result, reason = service.select_usable_classification(
        [
            {"label": "Unknown", "score": 0.99, "index": 0},
            {"label": "No data", "score": 0.95, "index": 1},
        ],
        "evt-all-abstain",
    )

    assert result is None
    assert reason == "abstention_label"


def test_manual_reclassification_does_not_turn_a_below_threshold_species_into_unknown():
    service = DetectionService(MagicMock())

    with patch("app.services.detection_service.settings") as mock_settings:
        mock_settings.classification.unknown_bird_labels = ["Unknown Bird"]
        mock_settings.classification.blocked_labels = []
        mock_settings.classification.blocked_species = []
        mock_settings.classification.threshold = 0.7
        mock_settings.classification.min_confidence = 0.5
        mock_settings.classification.trust_frigate_sublabel = False

        result, reason = service.select_manual_reclassification(
            [{"label": "Thamnophis proximus", "score": 0.657, "index": 42}],
            "evt-manual-below-threshold",
        )

    assert result is None
    assert reason == "below_threshold"


def test_manual_reclassification_accepts_a_concrete_species_above_threshold():
    service = DetectionService(MagicMock())

    with patch("app.services.detection_service.settings") as mock_settings:
        mock_settings.classification.unknown_bird_labels = ["Unknown Bird"]
        mock_settings.classification.blocked_labels = []
        mock_settings.classification.blocked_species = []
        mock_settings.classification.threshold = 0.7
        mock_settings.classification.min_confidence = 0.5
        mock_settings.classification.trust_frigate_sublabel = False

        result, reason = service.select_manual_reclassification(
            [{"label": "Quiscalus quiscula", "score": 0.813, "index": 17}],
            "evt-manual-above-threshold",
        )

    assert result == {"label": "Quiscalus quiscula", "score": 0.813, "index": 17}
    assert reason == "threshold_passed"


def test_select_usable_classification_uses_trusted_frigate_sublabel_when_all_abstain():
    service = DetectionService(MagicMock())

    with patch("app.services.detection_service.settings") as mock_settings:
        mock_settings.classification.unknown_bird_labels = ["Unknown Bird"]
        mock_settings.classification.blocked_labels = []
        mock_settings.classification.blocked_species = []
        mock_settings.classification.threshold = 0.8
        mock_settings.classification.min_confidence = 0.4
        mock_settings.classification.trust_frigate_sublabel = True

        result, reason = service.select_usable_classification(
            [{"label": "Unknown", "score": 0.99, "index": 0}],
            "evt-trusted-sublabel",
            frigate_sub_label="Robin",
            frigate_score=0.98,
            frigate_sub_label_score=0.74,
        )

    assert result == {
        "label": "Robin",
        "score": 0.74,
        "index": -1,
        "source": "frigate_fallback",
        "input_source": "frigate_sublabel",
    }
    assert reason == "frigate_fallback"


def test_low_confidence_catchall_preserves_runtime_and_input_provenance():
    service = DetectionService(MagicMock())

    with patch("app.services.detection_service.settings") as mock_settings:
        mock_settings.classification.unknown_bird_labels = ["Unknown Bird"]
        mock_settings.classification.blocked_labels = []
        mock_settings.classification.blocked_species = []
        mock_settings.classification.threshold = 0.8
        mock_settings.classification.min_confidence = 0.4
        mock_settings.classification.trust_frigate_sublabel = False

        result, reason = service.filter_and_label(
            {
                "label": "Robin",
                "score": 0.65,
                "index": 4,
                "inference_provider": "intel_gpu",
                "inference_backend": "openvino",
                "model_id": "rope_vit_b14_inat21",
                "input_source": "snapshot_model_crop",
                "input_is_cropped": True,
            },
            "evt-low-confidence-provenance",
        )

    assert reason == "unknown_catchall"
    assert result is not None
    assert result["label"] == "Unknown Bird"
    assert result["input_source"] == "snapshot_model_crop"
    assert result["input_is_cropped"] is True
    assert result["inference_provider"] == "intel_gpu"
    assert result["inference_backend"] == "openvino"
    assert result["model_id"] == "rope_vit_b14_inat21"


def test_select_usable_classification_drops_results_below_absolute_floor():
    service = DetectionService(MagicMock())

    with patch("app.services.detection_service.settings") as mock_settings:
        mock_settings.classification.unknown_bird_labels = ["Unknown Bird"]
        mock_settings.classification.blocked_labels = []
        mock_settings.classification.blocked_species = []
        mock_settings.classification.threshold = 0.45
        mock_settings.classification.min_confidence = 0.4
        mock_settings.classification.trust_frigate_sublabel = False

        result, reason = service.select_usable_classification(
            [{"label": "Robin", "score": 0.12, "index": 4}],
            "evt-live-low-confidence",
        )

    assert result is None
    assert reason == "low_confidence"


def test_trusted_frigate_fallback_never_uses_object_detection_score_as_species_confidence():
    service = DetectionService(MagicMock())

    with patch("app.services.detection_service.settings") as mock_settings:
        mock_settings.classification.unknown_bird_labels = ["Unknown Bird"]
        mock_settings.classification.blocked_labels = []
        mock_settings.classification.blocked_species = []
        mock_settings.classification.threshold = 0.8
        mock_settings.classification.min_confidence = 0.4
        mock_settings.classification.trust_frigate_sublabel = True

        result, reason = service.select_usable_classification(
            [{"label": "Unknown", "score": 0.99, "index": 0}],
            "evt-object-score-is-not-species-score",
            frigate_sub_label="Robin",
            frigate_score=0.99,
            frigate_sub_label_score=0.67,
        )

    assert result is not None
    assert result["score"] == pytest.approx(0.67)
    assert reason == "frigate_fallback"


@pytest.mark.asyncio
async def test_save_detection_skips_structured_blocked_species_by_taxa_id(mock_deps):
    classifier = MagicMock()
    service = DetectionService(classifier)

    with (
        patch("app.services.detection_service.settings") as mock_settings,
        patch(
            "app.services.detection_service.create_background_task", side_effect=lambda coro, name=None: coro.close()
        ),
    ):
        mock_settings.classification.blocked_labels = []
        mock_settings.classification.blocked_species = [
            {
                "scientific_name": "Columba livia",
                "common_name": "Rock Pigeon",
                "taxa_id": 3017,
            }
        ]
        mock_settings.classification.display_common_names = True
        mock_settings.classification.threshold = 0.7
        mock_settings.classification.min_confidence = 0.4
        mock_deps["taxonomy"].get_names = AsyncMock(
            return_value={"scientific_name": "Columba livia", "common_name": "Rock Pigeon", "taxa_id": 3017}
        )

        changed, inserted = await service.save_detection(
            frigate_event="evt-blocked-save",
            camera="cam1",
            start_time=1700000000,
            classification={"label": "Rock Pigeon", "score": 0.93, "index": 1},
            frigate_score=0.88,
            sub_label=None,
        )

    assert changed is False
    assert inserted is False
    mock_deps["repo"].upsert_if_higher_score.assert_not_called()


@pytest.mark.asyncio
async def test_save_detection_treats_noncanonical_model_labels_as_unknown_bird(mock_deps):
    classifier = MagicMock()
    service = DetectionService(classifier)

    mock_deps["taxonomy"].get_names = AsyncMock(
        return_value={"scientific_name": "Life", "common_name": "Life", "taxa_id": 1}
    )
    mock_deps["repo"].upsert_if_higher_score = AsyncMock(return_value=(True, True))
    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=None)

    with patch(
        "app.services.detection_service.create_background_task", side_effect=lambda coro, name=None: coro.close()
    ):
        changed, inserted = await service.save_detection(
            frigate_event="evt-life-label",
            camera="cam1",
            start_time=1700000000,
            classification={"label": "Life (life)", "score": 0.93, "index": 1},
            frigate_score=0.88,
            sub_label=None,
        )

    assert changed is True
    assert inserted is True
    detection = mock_deps["repo"].upsert_if_higher_score.await_args.args[0]
    assert detection.display_name == "Unknown Bird"
    assert detection.category_name == "Life (life)"
    assert detection.scientific_name is None
    assert detection.common_name is None
    assert detection.taxa_id is None
    broadcast_payload = mock_deps["broadcaster"].broadcast.await_args.args[0]
    assert broadcast_payload["data"]["display_name"] == "Unknown Bird"
    assert broadcast_payload["data"]["category_name"] == "Unknown Bird"
    assert broadcast_payload["data"]["scientific_name"] is None
    assert broadcast_payload["data"]["common_name"] is None
    assert broadcast_payload["data"]["taxa_id"] is None
    assert broadcast_payload["data"]["timestamp"].endswith("Z")
    mock_deps["birdweather"].report_detection.assert_not_called()


@pytest.mark.asyncio
async def test_save_detection_broadcasts_explicit_utc_timestamp(mock_deps):
    classifier = MagicMock()
    service = DetectionService(classifier)

    mock_deps["taxonomy"].get_names = AsyncMock(
        return_value={"scientific_name": "Columba palumbus", "common_name": "Common Wood-Pigeon", "taxa_id": 3048}
    )
    mock_deps["repo"].upsert_if_higher_score = AsyncMock(return_value=(True, True))
    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=None)

    with patch(
        "app.services.detection_service.create_background_task", side_effect=lambda coro, name=None: coro.close()
    ):
        changed, inserted = await service.save_detection(
            frigate_event="evt-timestamp-z",
            camera="cam1",
            start_time=1774952605.446665,
            classification={"label": "Columba palumbus", "score": 0.93, "index": 1},
            frigate_score=0.88,
            sub_label=None,
        )

    assert changed is True
    assert inserted is True
    broadcast_payload = mock_deps["broadcaster"].broadcast.await_args.args[0]
    assert broadcast_payload["data"]["timestamp"] == "2026-03-31T10:23:25.446665Z"


@pytest.mark.asyncio
async def test_save_detection_blocks_hidden_noncanonical_label_when_unknown_bird_is_blocked(mock_deps):
    classifier = MagicMock()
    service = DetectionService(classifier)

    mock_deps["taxonomy"].get_names = AsyncMock(
        return_value={"scientific_name": "Life", "common_name": "Life", "taxa_id": 1}
    )

    with patch("app.services.detection_service.settings.classification.blocked_labels", ["Unknown Bird"]):
        changed, inserted = await service.save_detection(
            frigate_event="evt-life-blocked",
            camera="cam1",
            start_time=1700000000,
            classification={"label": "Life (life)", "score": 0.93, "index": 1},
            frigate_score=0.88,
            sub_label=None,
        )

    assert changed is False
    assert inserted is False
    mock_deps["repo"].upsert_if_higher_score.assert_not_called()
    mock_deps["broadcaster"].broadcast.assert_not_called()


@pytest.mark.asyncio
async def test_apply_video_result_does_not_override_known_species_with_hidden_noncanonical_label(mock_deps):
    classifier = MagicMock()
    service = DetectionService(classifier)

    existing = MagicMock(spec=Detection)
    existing.score = 0.2
    existing.display_name = "Great Tit"
    existing.category_name = "Parus major"
    existing.scientific_name = "Parus major"
    existing.common_name = "Great Tit"
    existing.sub_label = None
    existing.frigate_score = 0.0
    existing.detection_time = datetime.now()
    existing.camera_name = "cam1"
    existing.is_hidden = False
    existing.audio_species = None
    existing.audio_score = None
    existing.audio_confirmed = False
    existing.video_classification_label = None
    existing.video_classification_score = None
    existing.video_classification_status = "pending"

    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=existing)
    mock_deps["taxonomy"].get_names = AsyncMock(
        return_value={"scientific_name": "Life", "common_name": "Life", "taxa_id": 1}
    )

    await service.apply_video_result("event1", "Life (life)", 0.95, 2)

    mock_deps["repo"].update_video_classification.assert_called_once()
    primary_updates = [call for call in mock_deps["db"].execute.call_args_list if "UPDATE detections" in call.args[0]]
    assert primary_updates == []
    mock_deps["audio"].correlate_species.assert_not_called()


@pytest.mark.asyncio
async def test_apply_video_result_treats_auto_unknown_as_no_usable_species_result(mock_deps):
    classifier = MagicMock()
    service = DetectionService(classifier)

    existing = MagicMock(spec=Detection)
    existing.score = 0.05
    existing.display_name = "Unknown Bird"
    existing.category_name = "Unknown Bird"
    existing.scientific_name = None
    existing.common_name = None
    existing.sub_label = None
    existing.frigate_score = 0.0
    existing.detection_time = datetime.now()
    existing.camera_name = "cam1"
    existing.is_hidden = False
    existing.audio_species = None
    existing.audio_score = None
    existing.audio_confirmed = False
    existing.video_classification_label = None
    existing.video_classification_score = None
    existing.video_classification_status = "pending"

    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=existing)

    result_applied = await service.apply_video_result("event1", "Unknown", 0.99, 0)

    assert result_applied is False
    mock_deps["repo"].update_video_classification.assert_awaited_once()
    kwargs = mock_deps["repo"].update_video_classification.await_args.kwargs
    assert kwargs["label"] is None
    assert kwargs["score"] == pytest.approx(0.99)
    assert kwargs["status"] == "completed"
    primary_updates = [call for call in mock_deps["db"].execute.call_args_list if "UPDATE detections" in call.args[0]]
    assert primary_updates == []
    mock_deps["taxonomy"].get_names.assert_not_called()
    mock_deps["audio"].correlate_species.assert_not_called()


@pytest.mark.asyncio
async def test_apply_video_result_records_blocked_flag_and_skips_promotion(mock_deps):
    """When video label is blocked, video_result_blocked=True is stored but primary fields stay unchanged."""
    classifier = MagicMock()
    service = DetectionService(classifier)

    existing = MagicMock(spec=Detection)
    existing.score = 0.85
    existing.display_name = "House Sparrow"
    existing.category_name = "House Sparrow"
    existing.detection_time = datetime.now()
    existing.camera_name = "cam1"
    existing.is_hidden = False
    existing.audio_species = None
    existing.audio_score = None
    existing.audio_confirmed = False
    existing.video_classification_label = None
    existing.video_classification_score = None
    existing.video_classification_status = "pending"

    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=existing)

    with (
        patch("app.services.detection_service.settings") as mock_settings,
        patch(
            "app.services.detection_service.create_background_task", side_effect=lambda coro, name=None: coro.close()
        ),
    ):
        mock_settings.classification.blocked_labels = ["House Sparrow"]
        mock_settings.classification.blocked_species = []
        mock_settings.classification.min_detection_confidence = 0.6
        mock_settings.frigate.trust_frigate_sublabels = False

        await service.apply_video_result("event1", "House Sparrow", 0.92, 5)

    # update_video_classification must be called with blocked=True
    mock_deps["repo"].update_video_classification.assert_called_once()
    call_kwargs = mock_deps["repo"].update_video_classification.call_args.kwargs
    assert call_kwargs.get("blocked") is True

    # Primary species fields must NOT be updated (no UPDATE detections statement)
    primary_updates = [call for call in mock_deps["db"].execute.call_args_list if "UPDATE detections" in call.args[0]]
    assert primary_updates == []

    # No audio correlation or broadcast since we returned early
    mock_deps["audio"].correlate_species.assert_not_called()
    mock_deps["broadcaster"].broadcast.assert_not_called()


class TestCatalogRefinementResolution:
    """A refinement is attributed only to the model that produced it, carried with the result; the
    loaded model may have been switched (or its region changed, which keeps the model id) since."""

    @pytest.mark.asyncio
    async def test_a_result_resolves_through_its_producing_checksum(self, monkeypatch):
        from app.services import detection_service as module
        from app.services.species_catalog_resolver import ShadowResolution

        monkeypatch.setattr(
            module.species_catalog_resolver,
            "shadow_resolve",
            lambda sha, index, name, event: ShadowResolution(
                verdict="agree", species_id=5, model_artifact_id=3, model_output_index=index
            ),
        )

        result = await module._catalog_identity_for_refinement(7, "Cyanistes caeruleus", "evt", model_sha256="a" * 64)

        assert result.verdict == "agree"
        assert result.species_id == 5
        assert result.model_output_index == 7

    @pytest.mark.asyncio
    async def test_a_negative_index_never_resolves(self):
        from app.services import detection_service as module

        result = await module._catalog_identity_for_refinement(-1, "Cyanistes caeruleus", "evt", model_sha256="a" * 64)

        assert result.verdict == "unavailable"


def _borrowed_cardinal() -> MagicMock:
    existing = MagicMock(spec=Detection)
    # Frigate's sub-label score, kept because YA-WAMF's own classifier stayed below threshold.
    existing.score = 0.7667
    existing.display_name = "Northern Cardinal"
    existing.category_name = "Cardinalis cardinalis"
    existing.scientific_name = "Cardinalis cardinalis"
    existing.common_name = "Northern Cardinal"
    existing.sub_label = "Cardinalis cardinalis"
    existing.frigate_score = 0.91
    existing.detection_time = datetime.now()
    existing.camera_name = "cam1"
    existing.is_hidden = False
    existing.is_favorite = False
    existing.manual_tagged = False
    existing.audio_species = None
    existing.audio_score = None
    existing.audio_confirmed = False
    existing.video_classification_label = None
    existing.video_classification_score = None
    existing.video_classification_status = "pending"
    return existing


@pytest.fixture
def default_thresholds(monkeypatch):
    from app.services.detection_service import settings

    monkeypatch.setattr(settings.classification, "threshold", 0.7)
    monkeypatch.setattr(settings.classification, "min_confidence", 0.4)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("borrowed", "video_score", "replaced"),
    [
        # Before: a 0.80 titmouse had to beat max(0.77, threshold + 0.20) against its own sub-label.
        (True, 0.80, True),
        (True, 0.65, False),
        # YA-WAMF's own agreeing label keeps the second-opinion guard.
        (False, 0.80, False),
    ],
)
async def test_video_result_replaces_a_borrowed_frigate_label_at_the_normal_threshold(
    mock_deps, default_thresholds, borrowed, video_score, replaced
):
    service = DetectionService(MagicMock())
    existing = _borrowed_cardinal()
    mock_deps["repo"].get_by_frigate_event = AsyncMock(side_effect=[existing, existing])
    mock_deps["repo"].has_unchanged_initial_label_from = AsyncMock(return_value=borrowed)

    applied = await service.apply_video_result("event1", "Baeolophus bicolor", video_score, 4)

    assert bool(applied) is replaced
    assert mock_deps["repo"].update_primary_classification.await_count == (1 if replaced else 0)
    mock_deps["repo"].has_unchanged_initial_label_from.assert_awaited_once_with("event1", "frigate_sublabel")


@pytest.mark.asyncio
async def test_borrowed_frigate_label_check_is_skipped_for_owner_requested_reclassification(
    mock_deps, default_thresholds
):
    service = DetectionService(MagicMock())
    existing = _borrowed_cardinal()
    mock_deps["repo"].get_by_frigate_event = AsyncMock(side_effect=[existing, existing])

    applied = await service.apply_video_result("event1", "Baeolophus bicolor", 0.5, 4, manual_tagged=True)

    assert applied is True
    mock_deps["repo"].has_unchanged_initial_label_from.assert_not_awaited()


def test_frigate_fallback_does_not_carry_the_classifiers_output_index(default_thresholds, monkeypatch):
    from app.services.detection_service import settings

    monkeypatch.setattr(settings.classification, "trust_frigate_sublabel", True)
    service = DetectionService(MagicMock())

    top, reason = service.filter_and_label(
        {"label": "Baeolophus bicolor", "score": 0.5, "index": 42},
        "event1",
        "Cardinalis cardinalis",
        0.91,
        0.7667,
    )

    assert reason == "frigate_fallback"
    assert top["label"] == "Cardinalis cardinalis"
    assert top["index"] == -1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("classification", "expected_source"),
    [
        (
            {"label": "Cardinalis cardinalis", "score": 0.7667, "index": -1, "source": "frigate_fallback"},
            "frigate_sublabel",
        ),
        ({"label": "Baeolophus bicolor", "score": 0.91, "index": 3}, None),
    ],
)
async def test_save_records_whether_the_first_label_was_borrowed_from_frigate(
    mock_deps, classification, expected_source
):
    service = DetectionService(MagicMock())
    mock_deps["repo"].upsert_if_higher_score = AsyncMock(return_value=(True, False))
    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=None)

    with patch(
        "app.services.detection_service.create_background_task", side_effect=lambda coro, name=None: coro.close()
    ):
        await service.save_detection(
            frigate_event="evt-source",
            camera="cam1",
            start_time=1700000000,
            classification=classification,
            frigate_score=0.91,
            sub_label="Cardinalis cardinalis",
        )

    assert mock_deps["repo"].upsert_if_higher_score.await_args.kwargs == {"initial_label_source": expected_source}


async def _save_live(service, score):
    with patch(
        "app.services.detection_service.create_background_task", side_effect=lambda coro, name=None: coro.close()
    ):
        return await service.save_detection(
            frigate_event="evt-birdweather",
            camera="cam1",
            start_time=1700000000,
            classification={"label": "Prunella modularis", "score": score, "index": 1},
            frigate_score=0.9,
        )


@pytest.mark.asyncio
async def test_a_live_sighting_is_reported_to_birdweather_once(mock_deps):
    service = DetectionService(MagicMock())
    mock_deps["taxonomy"].get_names = AsyncMock(
        return_value={"scientific_name": "Prunella modularis", "common_name": "Dunnock", "taxa_id": 3}
    )
    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=None)
    mock_deps["repo"].upsert_if_higher_score = AsyncMock(return_value=(True, False))
    await _save_live(service, 0.7)

    # A later frame of the same visit scoring higher updates the row; it is still one sighting.
    mock_deps["repo"].get_by_frigate_event = AsyncMock(
        return_value=MagicMock(scientific_name="Prunella modularis", held_for_review=False)
    )
    mock_deps["repo"].upsert_if_higher_score = AsyncMock(return_value=(False, True))
    mock_deps["repo"].claim_birdweather_report = AsyncMock(return_value=False)
    await _save_live(service, 0.9)

    mock_deps["birdweather"].report_detection.assert_called_once()
    assert mock_deps["birdweather"].report_detection.call_args.kwargs["confidence"] == 0.7


@pytest.mark.asyncio
async def test_a_visit_first_saved_as_unknown_is_reported_when_a_better_frame_names_it(mock_deps):
    service = DetectionService(MagicMock())
    mock_deps["taxonomy"].get_names = AsyncMock(
        return_value={"scientific_name": "Prunella modularis", "common_name": "Dunnock", "taxa_id": 3}
    )
    mock_deps["repo"].get_by_frigate_event = AsyncMock(
        return_value=MagicMock(scientific_name=None, held_for_review=False)
    )
    mock_deps["repo"].upsert_if_higher_score = AsyncMock(return_value=(False, True))

    await _save_live(service, 0.9)

    mock_deps["birdweather"].report_detection.assert_called_once()


@pytest.mark.parametrize("garden_enabled", [False, True])
@pytest.mark.parametrize("trust_frigate", [False, True])
def test_known_nonbird_is_terminal_without_borrowing_a_bird_runner_up(monkeypatch, garden_enabled, trust_frigate):
    from app.services import detection_service as module

    monkeypatch.setattr(module.settings.frigate, "garden_cameras", ["patiocam"] if garden_enabled else [])
    monkeypatch.setattr(module.settings.classification, "threshold", 0.7)
    monkeypatch.setattr(module.settings.classification, "trust_frigate_sublabel", trust_frigate)
    group = MagicMock(side_effect=lambda sha, index, label: "nonbird" if index == 4844 else "bird")
    monkeypatch.setattr(module.species_catalog_resolver, "cached_output_group", group)
    service = DetectionService(MagicMock())
    result, reason = service.select_usable_classification(
        [
            {"label": "Sciurus carolinensis", "score": 0.99, "index": 4844, "model_sha256": "a" * 64},
            {"label": "Erithacus rubecula", "score": 0.98, "index": 7, "model_sha256": "a" * 64},
        ],
        "evt-squirrel",
        "Erithacus rubecula",
    )
    assert result is None
    assert reason == "non_bird"
    group.assert_called_once_with("a" * 64, 4844, "Sciurus carolinensis")


@pytest.mark.parametrize("group", ["bird", "unknown"])
def test_unverified_or_bird_output_keeps_existing_admission(monkeypatch, group):
    from app.services import detection_service as module

    monkeypatch.setattr(module.species_catalog_resolver, "cached_output_group", lambda *args: group)
    result, reason = DetectionService(MagicMock()).filter_and_label(
        {"label": "Erithacus rubecula", "score": 0.99, "index": 1}, "evt-bird"
    )
    assert result["label"] == "Erithacus rubecula"
    assert reason.startswith("threshold_passed")


def test_nonbird_group_does_not_reinterpret_the_unknown_catchall(monkeypatch):
    from app.services import detection_service as module

    monkeypatch.setattr(module.settings.classification, "threshold", 0.7)
    monkeypatch.setattr(module.settings.classification, "min_confidence", 0.4)
    monkeypatch.setattr(module.settings.classification, "trust_frigate_sublabel", False)
    lookup = MagicMock(return_value="nonbird")
    monkeypatch.setattr(module.species_catalog_resolver, "cached_output_group", lookup)
    result, reason = DetectionService(MagicMock()).filter_and_label(
        {"label": "Sciurus carolinensis", "score": 0.5, "index": 4844}, "evt-weak"
    )
    assert result["label"] == "Unknown Bird"
    assert reason == "unknown_catchall"
    lookup.assert_not_called()


@pytest.mark.asyncio
async def test_save_fresh_nonbird_guard_precedes_every_write_and_external_side_effect(mock_deps, monkeypatch):
    from app.services import detection_service as module

    lookup = MagicMock(return_value="nonbird")
    monkeypatch.setattr(module.species_catalog_resolver, "fresh_output_group", lookup)
    result = await DetectionService(MagicMock()).save_detection(
        frigate_event="evt-squirrel",
        camera="birdcam",
        start_time=1700000000,
        classification={"label": "Sciurus carolinensis", "score": 0.99, "index": 4844, "model_sha256": "a" * 64},
    )
    assert result == (False, False)
    lookup.assert_called_once_with("a" * 64, 4844, "Sciurus carolinensis")
    mock_deps["taxonomy"].get_names.assert_not_awaited()
    mock_deps["repo"].upsert_if_higher_score.assert_not_called()
    mock_deps["broadcaster"].broadcast.assert_not_awaited()
    mock_deps["birdweather"].report_detection.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("manual_reanalysis", [False, True])
@pytest.mark.parametrize("persist_video", [False, True])
async def test_refinement_records_completion_but_never_promotes_known_nonbird(
    mock_deps, monkeypatch, manual_reanalysis, persist_video
):
    from app.services import detection_service as module

    monkeypatch.setattr(module.species_catalog_resolver, "fresh_output_group", lambda *args: "nonbird")
    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=MagicMock(manual_tagged=False))
    result = await DetectionService(MagicMock()).apply_video_result(
        "evt-squirrel",
        "Sciurus carolinensis",
        0.99,
        4844,
        manual_tagged=manual_reanalysis,
        persist_video_result=persist_video,
        video_model_sha256="a" * 64,
    )
    assert not result
    assert isinstance(result, module.NonBirdSaveRejection)
    assert mock_deps["repo"].update_video_classification.await_count == int(persist_video)
    mock_deps["repo"].update_primary_classification.assert_not_awaited()
    mock_deps["broadcaster"].broadcast.assert_not_awaited()
    mock_deps["birdweather"].report_detection.assert_not_called()


def test_blocking_a_known_nonbird_cannot_make_selection_borrow_a_bird(monkeypatch):
    from app.services import detection_service as module

    monkeypatch.setattr(module.settings.classification, "threshold", 0.7)
    monkeypatch.setattr(module.settings.classification, "blocked_labels", ["Sciurus carolinensis"])
    monkeypatch.setattr(module.settings.classification, "trust_frigate_sublabel", True)
    monkeypatch.setattr(
        module.species_catalog_resolver,
        "cached_output_group",
        lambda sha, index, label: "nonbird" if index == 4844 else "bird",
    )
    assert DetectionService(MagicMock()).select_usable_classification(
        [
            {"label": "Sciurus carolinensis", "score": 0.99, "index": 4844},
            {"label": "Erithacus rubecula", "score": 0.01, "index": 2},
        ],
        "evt-blocked-squirrel",
        "Erithacus rubecula",
    ) == (None, "non_bird")


@pytest.mark.asyncio
async def test_cold_cache_blocked_winner_cannot_escape_through_borrowed_bird(mock_deps, monkeypatch):
    from app.services import detection_service as module

    monkeypatch.setattr(module.settings.classification, "threshold", 0.7)
    monkeypatch.setattr(module.settings.classification, "blocked_labels", ["Sciurus carolinensis"])
    monkeypatch.setattr(module.settings.classification, "trust_frigate_sublabel", True)
    monkeypatch.setattr(module.species_catalog_resolver, "cached_output_group", lambda *args: "unknown")
    monkeypatch.setattr(
        module.species_catalog_resolver,
        "fresh_output_group",
        lambda sha, index, label: "nonbird" if index == 4844 and label == "Sciurus carolinensis" else "unknown",
    )
    service = DetectionService(MagicMock())
    top, reason = service.select_usable_classification(
        [
            {"label": "Sciurus carolinensis", "score": 0.99, "index": 4844, "model_sha256": "a" * 64},
        ],
        "evt-cold",
        "Erithacus rubecula",
    )
    assert top["index"] == -1 and top.get("model_sha256") is None
    result = await service.save_detection(
        frigate_event="evt-cold", camera="birdcam", start_time=1700000000, classification=top
    )
    assert result == (False, False)
    mock_deps["taxonomy"].get_names.assert_not_awaited()
    mock_deps["repo"].upsert_if_higher_score.assert_not_called()


@pytest.mark.asyncio
async def test_refinement_rechecks_separate_skipped_winner_evidence(mock_deps, monkeypatch):
    from app.services import detection_service as module

    monkeypatch.setattr(
        module.species_catalog_resolver,
        "fresh_output_group",
        lambda sha, index, label: "nonbird" if index == 4844 else "bird",
    )
    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=MagicMock(manual_tagged=False))
    result = await DetectionService(MagicMock()).apply_video_result(
        "evt-cold",
        "Erithacus rubecula",
        0.99,
        2,
        video_model_sha256="a" * 64,
        admission_candidates=[{"model_sha256": "a" * 64, "index": 4844, "label": "Sciurus carolinensis"}],
    )
    assert not result
    assert isinstance(result, module.NonBirdSaveRejection)
    mock_deps["repo"].update_primary_classification.assert_not_awaited()


def test_selection_does_not_trust_incoming_skipped_candidate_metadata(monkeypatch):
    from app.services import detection_service as module

    monkeypatch.setattr(module.species_catalog_resolver, "cached_output_group", lambda *args: "bird")
    selected, _ = DetectionService(MagicMock()).select_usable_classification(
        [
            {
                "label": "Erithacus rubecula",
                "score": 0.99,
                "index": 1,
                "admission_candidates": [{"label": "Sciurus carolinensis", "index": 4844, "model_sha256": "a" * 64}],
            }
        ],
        "evt-injected",
    )
    assert "admission_candidates" not in selected


def _renamed_visit(manual_tagged=False):
    existing = MagicMock(spec=Detection)
    existing.score = 0.72
    existing.display_name = "Magpie"
    existing.category_name = "Pica pica"
    existing.scientific_name = "Pica pica"
    existing.common_name = "Magpie"
    existing.sub_label = None
    existing.frigate_score = 0.78
    existing.detection_time = datetime.now()
    existing.camera_name = "greenhousecam"
    existing.is_hidden = False
    existing.is_favorite = False
    existing.manual_tagged = manual_tagged
    existing.audio_species = None
    existing.audio_score = None
    existing.audio_confirmed = False
    existing.video_classification_label = None
    existing.video_classification_score = None
    existing.video_classification_status = "pending"
    return existing


@pytest.mark.asyncio
async def test_an_automatic_rename_asks_whether_the_visit_is_now_a_kept_bird(mock_deps):
    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=_renamed_visit())
    move = AsyncMock(return_value="capture-1")
    with patch("app.services.garden_domestic_service.garden_domestic_service.move_renamed_detection", move):
        applied = await DetectionService(MagicMock()).apply_video_result(
            "event1", "Gallus gallus", 0.99, 3632, persist_video_result=False
        )
    assert applied is True
    move.assert_awaited_once_with("event1")


@pytest.mark.asyncio
async def test_a_kept_bird_the_model_names_when_scored_again_is_asked_about_too(mock_deps):
    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=_renamed_visit())
    move = AsyncMock(return_value="capture-1")
    with patch("app.services.garden_domestic_service.garden_domestic_service.move_renamed_detection", move):
        applied = await DetectionService(MagicMock()).apply_video_result(
            "event1", "Gallus gallus", 0.99, 3632, manual_tagged=True
        )
    assert applied is True
    move.assert_awaited_once_with("event1")


@pytest.mark.asyncio
async def test_a_failed_move_to_garden_does_not_undo_or_fail_the_committed_rename(mock_deps):
    mock_deps["repo"].get_by_frigate_event = AsyncMock(return_value=_renamed_visit())
    move = AsyncMock(side_effect=RuntimeError("database is locked"))
    with patch("app.services.garden_domestic_service.garden_domestic_service.move_renamed_detection", move):
        applied = await DetectionService(MagicMock()).apply_video_result(
            "event1", "Gallus gallus", 0.99, 3632, persist_video_result=False
        )
    assert applied is True
    move.assert_awaited_once_with("event1")
