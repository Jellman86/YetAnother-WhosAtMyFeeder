from datetime import datetime

import pytest

from app.database import get_db
from app.repositories.detection_repository import Detection, DetectionRepository
from app.models.classification_evidence import ClassificationEvidence


def detection(event: str, label: str, score: float = 0.8) -> Detection:
    return Detection(
        detection_time=datetime(2026, 10, 2),
        detection_index=1,
        score=score,
        display_name=label,
        category_name=label,
        scientific_name=label,
        frigate_event=event,
        camera_name="birdcam",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("insert_method", ["create", "upsert_if_higher_score", "insert_if_not_exists"])
async def test_initial_input_evidence_is_atomic_and_immutable(insert_method):
    async with get_db() as db:
        repo = DetectionRepository(db)
        event = f"input-evidence-{insert_method}"
        first = detection(event, "Dryobates pubescens")
        first.classification_input = ClassificationEvidence(source="frigate_snapshot_cropped", is_cropped=True)
        await getattr(repo, insert_method)(first)
        later = detection(event, "Baeolophus bicolor", 0.99)
        later.classification_input = ClassificationEvidence(source="full_frame", is_cropped=False)
        await repo.upsert_if_higher_score(later)
        current = await repo.get_by_frigate_event(event)
        assert current.classification_input == later.classification_input
        assert current.initial_classification_input == first.classification_input
        await repo.delete_by_frigate_event(event)
        await repo.create(detection(event, "Cardinalis cardinalis"))
        assert (await repo.get_by_frigate_event(event)).initial_classification_input is None


@pytest.mark.asyncio
async def test_whole_view_evidence_never_becomes_personalization_feedback_after_an_owner_choice():
    async with get_db() as db:
        repo = DetectionRepository(db)
        first = detection("whole-view-feedback", "Dryobates pubescens")
        first.classification_input = ClassificationEvidence(source="full_frame", is_cropped=False)
        await repo.create(first)
        await repo.confirm_manual_species_tag(frigate_event=first.frigate_event)
        current = await repo.get_by_frigate_event(first.frigate_event)
        assert current.classification_input.source == "owner_species_choice"
        assert current.initial_classification_input.is_whole_view
        assert not await repo.insert_classification_feedback(
            frigate_event=first.frigate_event,
            camera_name="birdcam",
            model_id="test-model",
            predicted_label="Dryobates pubescens",
            corrected_label="Baeolophus bicolor",
            predicted_score=0.8,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("insert_method", ["create", "upsert_if_higher_score", "insert_if_not_exists"])
async def test_initial_identity_survives_reingest_and_automatic_overturn(insert_method):
    event = f"original-identity-{insert_method}"
    async with get_db() as db:
        repo = DetectionRepository(db)
        await getattr(repo, insert_method)(detection(event, "Dryobates pubescens"))
        await repo.upsert_if_higher_score(detection(event, "Baeolophus bicolor", 0.97))
        current = await repo.get_by_frigate_event(event)
        assert current.category_name == "Baeolophus bicolor"
        assert await repo.get_initial_classification_labels(event) == ["Dryobates pubescens"]
        await repo.upsert_if_higher_score(detection(event, "Cardinalis cardinalis", 0.99))
        assert await repo.get_initial_classification_labels(event) == ["Dryobates pubescens"]


@pytest.mark.asyncio
async def test_legacy_identity_is_not_inferred_from_a_later_label():
    async with get_db() as db:
        repo = DetectionRepository(db)
        event = "legacy-unknown-initial-identity"
        await repo.create(detection(event, "Baeolophus bicolor"))
        # A migrated historical row has no first-classification evidence.
        await db.execute(
            "DELETE FROM detection_initial_classifications WHERE detection_id = (SELECT id FROM detections WHERE frigate_event = ?)",
            (event,),
        )
        await db.commit()
        await repo.upsert_if_higher_score(detection(event, "Cardinalis cardinalis", 0.99))
        assert await repo.get_initial_classification_labels(event) is None


@pytest.mark.asyncio
async def test_delete_and_new_capture_do_not_inherit_deleted_initial_evidence():
    async with get_db() as db:
        repo = DetectionRepository(db)
        event = "deleted-initial-identity"
        await repo.create(detection(event, "Dryobates pubescens"))
        await repo.delete_by_frigate_event(event)
        await repo.create(detection(event, "Baeolophus bicolor"))
        assert await repo.get_initial_classification_labels(event) == ["Baeolophus bicolor"]


@pytest.mark.asyncio
@pytest.mark.parametrize("decision", ["confirm", "change"])
@pytest.mark.parametrize("model_agrees", [True, False])
async def test_explicit_owner_species_choice_survives_requested_model_reclassification(decision, model_agrees):
    async with get_db() as db:
        repo = DetectionRepository(db)
        event = f"owner-choice-{decision}-{model_agrees}"
        await repo.create(detection(event, "Dryobates pubescens"))
        if decision == "confirm":
            await repo.confirm_manual_species_tag(frigate_event=event)
            expected = "Dryobates pubescens"
        else:
            expected = "Baeolophus bicolor"
            await repo.apply_manual_species_tag(
                frigate_event=event,
                display_name=expected,
                category_name=expected,
                scientific_name=expected,
                common_name=None,
                taxa_id=None,
                audio_confirmed=False,
                audio_species=None,
                audio_score=None,
            )
        await db.commit()
        assert await repo.get_owner_species_choice_labels(event) == [expected]
        model_label = expected if model_agrees else "Cardinalis cardinalis"
        await repo.update_primary_classification(
            frigate_event=event,
            display_name=model_label,
            category_name=model_label,
            score=0.99,
            detection_index=2,
            scientific_name=model_label,
            common_name=None,
            taxa_id=None,
            audio_confirmed=False,
            audio_species=None,
            audio_score=None,
            manual_override=True,
            confirmation_stands=model_agrees,
        )
        assert await repo.get_owner_species_choice_labels(event) == [expected]
        # The model naming another bird is not the owner confirming it.
        assert (await repo.get_by_frigate_event(event)).manual_tagged is model_agrees
        assert await repo.get_initial_classification_labels(event) == ["Dryobates pubescens"]


@pytest.mark.asyncio
async def test_borrowed_frigate_label_is_recorded_with_the_first_classification_only():
    async with get_db() as db:
        repo = DetectionRepository(db)
        borrowed = "borrowed-frigate-label"
        await repo.upsert_if_higher_score(
            detection(borrowed, "Cardinalis cardinalis", 0.7667), initial_label_source="frigate_sublabel"
        )
        assert await repo.get_initial_label_source(borrowed) == "frigate_sublabel"
        assert await repo.has_unchanged_initial_label_from(borrowed, "frigate_sublabel")

        # A later, better write that keeps the species is no longer the borrowed opinion.
        await repo.upsert_if_higher_score(detection(borrowed, "Cardinalis cardinalis", 0.93))
        assert await repo.get_initial_label_source(borrowed) == "frigate_sublabel"
        assert not await repo.has_unchanged_initial_label_from(borrowed, "frigate_sublabel")

        own = "own-classifier-label"
        await repo.upsert_if_higher_score(detection(own, "Baeolophus bicolor", 0.8))
        # An update never rewrites where the first label came from.
        await repo.upsert_if_higher_score(
            detection(own, "Cardinalis cardinalis", 0.9), initial_label_source="frigate_sublabel"
        )
        assert await repo.get_initial_label_source(own) is None
        assert not await repo.has_unchanged_initial_label_from(own, "frigate_sublabel")
