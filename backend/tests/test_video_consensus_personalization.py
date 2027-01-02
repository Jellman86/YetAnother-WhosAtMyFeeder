"""End-to-end tests for video-consensus personalization feedback (#481)."""

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch
import uuid

import httpx
import pytest
import pytest_asyncio

from app.auth import AuthContext, AuthLevel, require_owner
from app.config import settings
from app.database import get_db
from app.main import app
from app.models.classification_evidence import ClassificationEvidence
from app.repositories.detection_repository import (
    INITIAL_LABEL_SOURCE_FRIGATE_SUBLABEL,
    Detection,
    DetectionRepository,
)
from app.services.detection_service import DetectionService
from app.services.personalization_service import (
    FEEDBACK_SOURCE_MANUAL_TAG,
    FEEDBACK_SOURCE_VIDEO_CONSENSUS,
    PersonalizationService,
)
from app.services.review_species_block import block_suggested_species

pytestmark = pytest.mark.usefixtures("history_pool")


@pytest_asyncio.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client


@pytest.fixture(autouse=True)
def reset_settings_and_overrides(monkeypatch):
    original_auth = settings.auth.enabled
    original_public = settings.public_access.enabled
    original_threshold = settings.classification.threshold
    original_min_conf = settings.classification.min_confidence
    original_blocked = list(settings.classification.blocked_species)
    original_blocked_labels = list(settings.classification.blocked_labels)
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.classification.threshold = 0.70
    settings.classification.min_confidence = 0.40
    yield
    settings.auth.enabled = original_auth
    settings.public_access.enabled = original_public
    settings.classification.threshold = original_threshold
    settings.classification.min_confidence = original_min_conf
    settings.classification.blocked_species = original_blocked
    settings.classification.blocked_labels = original_blocked_labels
    app.dependency_overrides.pop(require_owner, None)


def _make_detection(
    event_id: str,
    *,
    label: str = "Hairy Woodpecker",
    score: float = 0.74,
    camera: str = "feeder-north",
    model_id: str = "eva02_large_inat21",
    manual_tagged: bool = False,
    is_cropped: bool = True,
    input_source: str = "frigate_snapshot_cropped",
) -> Detection:
    return Detection(
        detection_time=datetime(2026, 12, 30, 10, 0, 0),
        detection_index=10,
        score=score,
        display_name=label,
        category_name=label,
        scientific_name="Leuconotopicus villosus" if label == "Hairy Woodpecker" else label,
        common_name=label,
        frigate_event=event_id,
        camera_name=camera,
        classification_model_id=model_id,
        manual_tagged=manual_tagged,
        classification_input=ClassificationEvidence(source=input_source, is_cropped=is_cropped),
    )


def _accepted_diagnostics(
    *,
    source: str = "frigate_hint_crop",
    supporting: int = 4,
    confident: int = 4,
    score: float = 0.88,
    label: str = "Downy Woodpecker",
    outcome: str = "accepted",
) -> dict:
    return {
        "version": 3,
        "outcome": outcome,
        "sources": {
            source: {
                "reason": "accepted" if outcome == "accepted" else "insufficient_class_agreement",
                "evaluated_frames": max(5, confident),
                "independent_frames": max(4, confident),
                "confident_frames": confident,
                "required_supporting_frames": 3,
                "top_candidates": [
                    {
                        "label": label,
                        "supporting_frames": supporting,
                        "support_ratio": round(supporting / max(1, confident), 4),
                        "median_score": score,
                        "pooled_frames": supporting,
                    }
                ],
            }
        },
    }


def _mock_classifier(model_id: str = "eva02_large_inat21") -> MagicMock:
    clf = MagicMock()
    clf._resolve_active_model_id.return_value = model_id
    return clf


async def _cleanup_events(*event_ids: str) -> None:
    async with get_db() as db:
        for event_id in event_ids:
            await db.execute("DELETE FROM classification_feedback WHERE frigate_event = ?", (event_id,))
            await db.execute("DELETE FROM detections WHERE frigate_event = ?", (event_id,))
        await db.commit()


async def _feedback_rows_for(event_id: str) -> list[tuple]:
    async with get_db() as db:
        async with db.execute(
            """
            SELECT camera_name, model_id, predicted_label, corrected_label, predicted_score, source
            FROM classification_feedback
            WHERE frigate_event = ?
            ORDER BY id ASC
            """,
            (event_id,),
        ) as cursor:
            return list(await cursor.fetchall())


@pytest.mark.asyncio
async def test_clear_video_consensus_overturning_initial_id_records_video_feedback():
    event_id = f"vc-clear-{uuid.uuid4().hex[:8]}"
    async with get_db() as db:
        await DetectionRepository(db).create(_make_detection(event_id))

    svc = DetectionService(_mock_classifier())
    try:
        with (
            patch(
                "app.services.detection_service._lookup_capture_taxonomy",
                new=AsyncMock(
                    return_value={
                        "scientific_name": "Dryobates pubescens",
                        "common_name": "Downy Woodpecker",
                        "taxa_id": 792988,
                    }
                ),
            ),
            patch(
                "app.services.audio.audio_service.audio_service.correlate_species",
                new=AsyncMock(return_value=(False, None, None)),
            ),
            patch.object(svc, "_broadcast_identification_update", new=AsyncMock()),
            patch(
                "app.services.garden_domestic_service.garden_domestic_service.move_renamed_detection",
                new=AsyncMock(return_value=None),
            ),
        ):
            applied = await svc.apply_video_result(
                frigate_event=event_id,
                video_label="Downy Woodpecker",
                video_score=0.88,
                video_index=12,
                video_model_id="eva02_large_inat21",
                video_input_source="frigate_hint_crop",
                video_diagnostics=_accepted_diagnostics(supporting=4, confident=5, score=0.88),
                video_consensus_evidence={
                    "temporal_supporting_frames": 4,
                    "temporal_confident_frames": 5,
                    "temporal_support_ratio": 0.8,
                    "score": 0.88,
                },
            )

        assert applied is True
        rows = await _feedback_rows_for(event_id)
        assert len(rows) == 1
        assert rows[0] == (
            "feeder-north",
            "eva02_large_inat21",
            "Hairy Woodpecker",
            "Downy Woodpecker",
            pytest.approx(0.74, rel=1e-6),
            FEEDBACK_SOURCE_VIDEO_CONSENSUS,
        )
    finally:
        await _cleanup_events(event_id)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("case", "kwargs"),
    [
        (
            "weak_majority_3_of_5",
            {
                "video_diagnostics": _accepted_diagnostics(supporting=3, confident=5, score=0.88),
                "video_consensus_evidence": {
                    "temporal_supporting_frames": 3,
                    "temporal_confident_frames": 5,
                    "temporal_support_ratio": 0.60,
                    "score": 0.88,
                },
            },
        ),
        (
            "only_two_supporting_frames",
            {
                "video_diagnostics": _accepted_diagnostics(supporting=2, confident=2, score=0.90),
                "video_consensus_evidence": {
                    "temporal_supporting_frames": 2,
                    "temporal_confident_frames": 2,
                    "temporal_support_ratio": 1.0,
                    "score": 0.90,
                },
            },
        ),
        (
            "snapshot_fallback",
            {
                "compare_snapshot": False,
                "video_diagnostics": None,
                "video_consensus_evidence": None,
            },
        ),
        (
            "standalone_reclassify_no_video_persist",
            {
                "persist_video_result": False,
                "video_diagnostics": _accepted_diagnostics(supporting=4, confident=4, score=0.90),
                "video_consensus_evidence": {
                    "temporal_supporting_frames": 4,
                    "temporal_confident_frames": 4,
                    "temporal_support_ratio": 1.0,
                    "score": 0.90,
                },
            },
        ),
        (
            "abstained_diagnostics",
            {
                "video_diagnostics": _accepted_diagnostics(supporting=4, confident=4, score=0.90, outcome="abstained"),
                "video_consensus_evidence": {
                    "temporal_supporting_frames": 4,
                    "temporal_confident_frames": 4,
                    "temporal_support_ratio": 1.0,
                    "score": 0.90,
                },
            },
        ),
        (
            "below_confidence_floor",
            {
                "video_score": 0.68,
                "video_diagnostics": _accepted_diagnostics(supporting=4, confident=4, score=0.68),
                "video_consensus_evidence": {
                    "temporal_supporting_frames": 4,
                    "temporal_confident_frames": 4,
                    "temporal_support_ratio": 1.0,
                    "score": 0.68,
                },
            },
        ),
    ],
)
async def test_video_feedback_not_recorded_when_consensus_gate_fails(case: str, kwargs: dict):
    event_id = f"vc-reject-{case}-{uuid.uuid4().hex[:6]}"
    async with get_db() as db:
        await DetectionRepository(db).create(_make_detection(event_id, score=0.60))

    svc = DetectionService(_mock_classifier())
    try:
        settings.classification.threshold = 0.65
        call_kwargs = {
            "frigate_event": event_id,
            "video_label": "Downy Woodpecker",
            "video_score": 0.88,
            "video_index": 12,
            "video_model_id": "eva02_large_inat21",
            "video_input_source": "frigate_hint_crop",
            **kwargs,
        }
        with (
            patch(
                "app.services.detection_service._lookup_capture_taxonomy",
                new=AsyncMock(
                    return_value={
                        "scientific_name": "Dryobates pubescens",
                        "common_name": "Downy Woodpecker",
                        "taxa_id": 792988,
                    }
                ),
            ),
            patch(
                "app.services.audio.audio_service.audio_service.correlate_species",
                new=AsyncMock(return_value=(False, None, None)),
            ),
            patch.object(svc, "_broadcast_identification_update", new=AsyncMock()),
            patch(
                "app.services.garden_domestic_service.garden_domestic_service.move_renamed_detection",
                new=AsyncMock(return_value=None),
            ),
        ):
            await svc.apply_video_result(**call_kwargs)

        assert await _feedback_rows_for(event_id) == []
    finally:
        await _cleanup_events(event_id)


@pytest.mark.asyncio
async def test_video_feedback_never_recorded_for_unknown_sublabel_whole_view_or_same_species():
    events = [f"vc-elig-{i}-{uuid.uuid4().hex[:6]}" for i in range(4)]
    async with get_db() as db:
        repo = DetectionRepository(db)
        # 0: Unknown Bird initial ID
        await repo.create(_make_detection(events[0], label="Unknown Bird", score=0.45))
        # 1: Borrowed Frigate sublabel
        await repo.upsert_if_higher_score(
            _make_detection(events[1], label="Hairy Woodpecker", score=0.72),
            initial_label_source=INITIAL_LABEL_SOURCE_FRIGATE_SUBLABEL,
        )
        # 2: Whole-view initial classification
        await repo.create(
            _make_detection(
                events[2],
                label="Hairy Woodpecker",
                score=0.72,
                is_cropped=False,
                input_source="full_frame",
            )
        )
        # 3: Same species (video agrees with initial)
        await repo.create(_make_detection(events[3], label="Downy Woodpecker", score=0.72))

    svc = DetectionService(_mock_classifier())
    try:
        with (
            patch(
                "app.services.detection_service._lookup_capture_taxonomy",
                new=AsyncMock(
                    return_value={
                        "scientific_name": "Dryobates pubescens",
                        "common_name": "Downy Woodpecker",
                        "taxa_id": 792988,
                    }
                ),
            ),
            patch(
                "app.services.audio.audio_service.audio_service.correlate_species",
                new=AsyncMock(return_value=(False, None, None)),
            ),
            patch.object(svc, "_broadcast_identification_update", new=AsyncMock()),
            patch(
                "app.services.garden_domestic_service.garden_domestic_service.move_renamed_detection",
                new=AsyncMock(return_value=None),
            ),
        ):
            for event_id in events:
                await svc.apply_video_result(
                    frigate_event=event_id,
                    video_label="Downy Woodpecker",
                    video_score=0.90,
                    video_index=12,
                    video_model_id="eva02_large_inat21",
                    video_input_source="frigate_hint_crop",
                    video_diagnostics=_accepted_diagnostics(supporting=4, confident=4, score=0.90),
                    video_consensus_evidence={
                        "temporal_supporting_frames": 4,
                        "temporal_confident_frames": 4,
                        "temporal_support_ratio": 1.0,
                        "score": 0.90,
                    },
                )

        for event_id in events:
            assert await _feedback_rows_for(event_id) == [], f"Unexpected feedback row for {event_id}"
    finally:
        await _cleanup_events(*events)


@pytest.mark.asyncio
async def test_owner_precedence_blocks_video_feedback_and_manual_edits_withdraw_it(client: httpx.AsyncClient):
    owner_event = f"vc-owner-{uuid.uuid4().hex[:8]}"
    retag_event = f"vc-retag-{uuid.uuid4().hex[:8]}"
    confirm_event = f"vc-confirm-{uuid.uuid4().hex[:8]}"
    reject_event = f"vc-reject-sp-{uuid.uuid4().hex[:8]}"

    async with get_db() as db:
        repo = DetectionRepository(db)
        await repo.create(_make_detection(owner_event, manual_tagged=True))
        await repo.create(_make_detection(retag_event))
        await repo.create(_make_detection(confirm_event))
        await repo.create(_make_detection(reject_event))

    svc = DetectionService(_mock_classifier())
    try:
        with (
            patch(
                "app.services.detection_service._lookup_capture_taxonomy",
                new=AsyncMock(
                    return_value={
                        "scientific_name": "Dryobates pubescens",
                        "common_name": "Downy Woodpecker",
                        "taxa_id": 792988,
                    }
                ),
            ),
            patch(
                "app.services.audio.audio_service.audio_service.correlate_species",
                new=AsyncMock(return_value=(False, None, None)),
            ),
            patch.object(svc, "_broadcast_identification_update", new=AsyncMock()),
            patch(
                "app.services.garden_domestic_service.garden_domestic_service.move_renamed_detection",
                new=AsyncMock(return_value=None),
            ),
        ):
            # 1. Owner-confirmed detection never records video feedback (automatic OR Score again).
            for manual_reclassify in (False, True):
                await svc.apply_video_result(
                    frigate_event=owner_event,
                    video_label="Downy Woodpecker",
                    video_score=0.92,
                    video_index=12,
                    manual_tagged=manual_reclassify,
                    video_model_id="eva02_large_inat21",
                    video_input_source="frigate_hint_crop",
                    video_diagnostics=_accepted_diagnostics(supporting=4, confident=4, score=0.92),
                    video_consensus_evidence={
                        "temporal_supporting_frames": 4,
                        "temporal_confident_frames": 4,
                        "temporal_support_ratio": 1.0,
                        "score": 0.92,
                    },
                )
            assert await _feedback_rows_for(owner_event) == []

            # 2. Seed clear video feedback on retag_event, confirm_event, and reject_event.
            for event_id in (retag_event, confirm_event, reject_event):
                applied = await svc.apply_video_result(
                    frigate_event=event_id,
                    video_label="Downy Woodpecker",
                    video_score=0.91,
                    video_index=12,
                    video_model_id="eva02_large_inat21",
                    video_input_source="frigate_hint_crop",
                    video_diagnostics=_accepted_diagnostics(supporting=4, confident=4, score=0.91),
                    video_consensus_evidence={
                        "temporal_supporting_frames": 4,
                        "temporal_confident_frames": 4,
                        "temporal_support_ratio": 1.0,
                        "score": 0.91,
                    },
                )
                assert applied is True
                assert len(await _feedback_rows_for(event_id)) == 1

        # 3. Owner retags retag_event -> video_consensus withdrawn, manual_tag written.
        with (
            patch(
                "app.routers.events.taxonomy_service.get_names",
                new=AsyncMock(
                    return_value={
                        "scientific_name": "Melanerpes carolinus",
                        "common_name": "Red-bellied Woodpecker",
                        "taxa_id": 18205,
                    }
                ),
            ),
            patch(
                "app.routers.events.audio_service.correlate_species", new=AsyncMock(return_value=(False, None, None))
            ),
            patch("app.routers.events.broadcaster.broadcast", new=AsyncMock()),
        ):
            res = await client.patch(f"/api/events/{retag_event}", json={"display_name": "Red-bellied Woodpecker"})
            assert res.status_code == 200, res.text

        retag_rows = await _feedback_rows_for(retag_event)
        assert [row[5] for row in retag_rows] == [FEEDBACK_SOURCE_MANUAL_TAG]

        # 4. Owner confirms confirm_event -> video_consensus withdrawn.
        with patch("app.routers.events.broadcaster.broadcast", new=AsyncMock()):
            res_confirm = await client.patch(f"/api/events/{confirm_event}", json={"display_name": "Downy Woodpecker"})
            assert res_confirm.status_code == 200, res_confirm.text
        assert await _feedback_rows_for(confirm_event) == []

        # 5. Owner rejects/blocks suggested species on reject_event -> video_consensus withdrawn.
        async def _fake_persist_alongside(_live, _candidate, commit):
            await commit()

        with patch("app.services.review_species_block.persist_alongside", new=_fake_persist_alongside):
            blocked = await block_suggested_species(reject_event, "Downy Woodpecker")
            assert blocked is not None
        assert await _feedback_rows_for(reject_event) == []
    finally:
        await _cleanup_events(owner_event, retag_event, confirm_event, reject_event)


@pytest.mark.asyncio
async def test_status_reports_sources_separately_and_reset_clears_each_independently(client: httpx.AsyncClient):
    prefix = f"vc-status-{uuid.uuid4().hex[:8]}"
    camera = f"cam-{prefix}"
    model_id = "eva02_large_inat21"
    app.dependency_overrides[require_owner] = lambda: AuthContext(auth_level=AuthLevel.OWNER, username="owner")

    async with get_db() as db:
        # 5 manual tags + 20 video consensus rows (effective = 5 + 7 = 12 < 20 -> NOT active yet).
        for idx in range(5):
            await db.execute(
                """
                INSERT INTO classification_feedback (
                    frigate_event, camera_name, model_id, predicted_label, corrected_label, predicted_score, source
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"{prefix}-m-{idx}",
                    camera,
                    model_id,
                    "Hairy Woodpecker",
                    "Downy Woodpecker",
                    0.72,
                    FEEDBACK_SOURCE_MANUAL_TAG,
                ),
            )
        for idx in range(20):
            await db.execute(
                """
                INSERT INTO classification_feedback (
                    frigate_event, camera_name, model_id, predicted_label, corrected_label, predicted_score, source
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"{prefix}-v-{idx}",
                    camera,
                    model_id,
                    "Hairy Woodpecker",
                    "Downy Woodpecker",
                    0.72,
                    FEEDBACK_SOURCE_VIDEO_CONSENSUS,
                ),
            )
        await db.commit()

    try:
        # Direct status summary check.
        summary = await PersonalizationService(min_feedback_tags=20).get_status_summary()
        assert summary["personalization_manual_feedback_rows"] >= 5
        assert summary["personalization_video_feedback_rows"] >= 20
        assert summary["personalization_feedback_rows"] == (
            summary["personalization_manual_feedback_rows"] + summary["personalization_video_feedback_rows"]
        )
        assert 0.0 < summary["personalization_video_feedback_weight"] < 1.0

        # HTTP status endpoint exposes both counts separately.
        status_resp = await client.get("/api/classifier/status")
        assert status_resp.status_code == 200, status_resp.text
        status_data = status_resp.json()
        assert status_data["personalization_manual_feedback_rows"] >= 5
        assert status_data["personalization_video_feedback_rows"] >= 20

        # Invalid source is rejected.
        bad_resp = await client.delete("/api/maintenance/feedback/clear?source=invalid")
        assert bad_resp.status_code == 422

        # Clear ONLY video_consensus -> manual_tag rows stay untouched!
        with patch("app.services.classifier_service.reload_classifier_out_of_band", new=AsyncMock()):
            clear_video = await client.delete("/api/maintenance/feedback/clear?source=video_consensus")
        assert clear_video.status_code == 200, clear_video.text
        clear_video_payload = clear_video.json()
        assert clear_video_payload["source"] == FEEDBACK_SOURCE_VIDEO_CONSENSUS
        assert clear_video_payload["deleted_count"] >= 20

        after_video_clear = await PersonalizationService(min_feedback_tags=20).get_status_summary()
        assert after_video_clear["personalization_video_feedback_rows"] == 0
        assert after_video_clear["personalization_manual_feedback_rows"] >= 5

        # Re-insert video rows, then clear ONLY manual_tag -> video rows stay untouched!
        async with get_db() as db:
            for idx in range(3):
                await db.execute(
                    """
                    INSERT INTO classification_feedback (
                        frigate_event, camera_name, model_id, predicted_label, corrected_label, predicted_score, source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"{prefix}-v2-{idx}",
                        camera,
                        model_id,
                        "Hairy Woodpecker",
                        "Downy Woodpecker",
                        0.72,
                        FEEDBACK_SOURCE_VIDEO_CONSENSUS,
                    ),
                )
            await db.commit()

        with patch("app.services.classifier_service.reload_classifier_out_of_band", new=AsyncMock()):
            clear_manual = await client.delete("/api/maintenance/feedback/clear?source=manual_tag")
        assert clear_manual.status_code == 200, clear_manual.text
        clear_manual_payload = clear_manual.json()
        assert clear_manual_payload["source"] == FEEDBACK_SOURCE_MANUAL_TAG
        assert clear_manual_payload["deleted_count"] >= 5

        after_manual_clear = await PersonalizationService(min_feedback_tags=20).get_status_summary()
        assert after_manual_clear["personalization_manual_feedback_rows"] == 0
        assert after_manual_clear["personalization_video_feedback_rows"] >= 3

        # Clear all clears the remaining video rows.
        with patch("app.services.classifier_service.reload_classifier_out_of_band", new=AsyncMock()):
            clear_all = await client.delete("/api/maintenance/feedback/clear")
        assert clear_all.status_code == 200, clear_all.text
        assert clear_all.json()["source"] == "all"
        assert clear_all.json()["deleted_count"] >= 3

        after_all_clear = await PersonalizationService(min_feedback_tags=20).get_status_summary()
        assert after_all_clear["personalization_feedback_rows"] == 0
    finally:
        async with get_db() as db:
            await db.execute("DELETE FROM classification_feedback WHERE frigate_event LIKE ?", (f"{prefix}-%",))
            await db.commit()


@pytest.mark.asyncio
async def test_read_time_guard_excludes_video_feedback_for_manual_tagged_detection():
    prefix = f"vc-guard-{uuid.uuid4().hex[:8]}"
    camera = f"cam-{prefix}"
    model_id = "eva02_large_inat21"
    events = [f"{prefix}-{i}" for i in range(60)]

    async with get_db() as db:
        repo = DetectionRepository(db)
        for event_id in events:
            await repo.create(_make_detection(event_id, camera=camera, model_id=model_id, manual_tagged=True))
            await db.execute(
                """
                INSERT INTO classification_feedback (
                    frigate_event, camera_name, model_id, predicted_label, corrected_label, predicted_score, source
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    camera,
                    model_id,
                    "Hairy Woodpecker",
                    "Downy Woodpecker",
                    0.72,
                    FEEDBACK_SOURCE_VIDEO_CONSENSUS,
                ),
            )
        await db.commit()

    try:
        svc = PersonalizationService(min_feedback_tags=20)
        results = [
            {"label": "Hairy Woodpecker", "score": 0.55, "index": 0},
            {"label": "Downy Woodpecker", "score": 0.35, "index": 1},
        ]
        reranked = await svc.rerank(camera_name=camera, model_id=model_id, results=results)
        assert reranked == results
    finally:
        await _cleanup_events(*events)


@pytest.mark.asyncio
async def test_video_feedback_deduplicates_and_withdraws_on_later_agreeing_video_and_skips_cross_model():
    dedup_event = f"vc-dedup-{uuid.uuid4().hex[:8]}"
    cross_model_event = f"vc-cross-{uuid.uuid4().hex[:8]}"

    async with get_db() as db:
        repo = DetectionRepository(db)
        await repo.create(
            _make_detection(dedup_event, label="Hairy Woodpecker", score=0.72, model_id="eva02_large_inat21")
        )
        await repo.create(
            _make_detection(cross_model_event, label="Hairy Woodpecker", score=0.72, model_id="small_birds")
        )

    svc = DetectionService(_mock_classifier())
    try:
        with (
            patch(
                "app.services.detection_service._lookup_capture_taxonomy",
                new=AsyncMock(
                    side_effect=lambda label, **_kw: {
                        "Downy Woodpecker": {
                            "scientific_name": "Dryobates pubescens",
                            "common_name": "Downy Woodpecker",
                            "taxa_id": 792988,
                        },
                        "Red-bellied Woodpecker": {
                            "scientific_name": "Melanerpes carolinus",
                            "common_name": "Red-bellied Woodpecker",
                            "taxa_id": 18205,
                        },
                        "Hairy Woodpecker": {
                            "scientific_name": "Leuconotopicus villosus",
                            "common_name": "Hairy Woodpecker",
                            "taxa_id": 792990,
                        },
                    }.get(label, {})
                ),
            ),
            patch(
                "app.services.audio.audio_service.audio_service.correlate_species",
                new=AsyncMock(return_value=(False, None, None)),
            ),
            patch.object(svc, "_broadcast_identification_update", new=AsyncMock()),
            patch(
                "app.services.garden_domestic_service.garden_domestic_service.move_renamed_detection",
                new=AsyncMock(return_value=None),
            ),
        ):
            # Cross-model video result does not attribute model A's mistake to model B.
            await svc.apply_video_result(
                frigate_event=cross_model_event,
                video_label="Downy Woodpecker",
                video_score=0.90,
                video_index=12,
                video_model_id="eva02_large_inat21",
                video_input_source="frigate_hint_crop",
                video_diagnostics=_accepted_diagnostics(supporting=4, confident=4, score=0.90),
                video_consensus_evidence={
                    "temporal_supporting_frames": 4,
                    "temporal_confident_frames": 4,
                    "temporal_support_ratio": 1.0,
                    "score": 0.90,
                },
            )
            assert await _feedback_rows_for(cross_model_event) == []

            # First video consensus records Hairy -> Downy.
            await svc.apply_video_result(
                frigate_event=dedup_event,
                video_label="Downy Woodpecker",
                video_score=0.86,
                video_index=12,
                video_model_id="eva02_large_inat21",
                video_input_source="frigate_hint_crop",
                video_diagnostics=_accepted_diagnostics(supporting=4, confident=4, score=0.86),
                video_consensus_evidence={
                    "temporal_supporting_frames": 4,
                    "temporal_confident_frames": 4,
                    "temporal_support_ratio": 1.0,
                    "score": 0.86,
                },
            )
            assert len(await _feedback_rows_for(dedup_event)) == 1

            # Second video consensus replaces (not duplicates) the row, still keyed to initial Hairy Woodpecker.
            await svc.apply_video_result(
                frigate_event=dedup_event,
                video_label="Red-bellied Woodpecker",
                video_score=0.91,
                video_index=15,
                video_model_id="eva02_large_inat21",
                video_input_source="frigate_hint_crop",
                video_diagnostics=_accepted_diagnostics(
                    supporting=4, confident=4, score=0.91, label="Red-bellied Woodpecker"
                ),
                video_consensus_evidence={
                    "temporal_supporting_frames": 4,
                    "temporal_confident_frames": 4,
                    "temporal_support_ratio": 1.0,
                    "score": 0.91,
                },
            )
            rows = await _feedback_rows_for(dedup_event)
            assert len(rows) == 1
            assert rows[0][2] == "Hairy Woodpecker"
            assert rows[0][3] == "Red-bellied Woodpecker"

            # A later video consensus agreeing with the initial species withdraws the prior video row.
            await svc.apply_video_result(
                frigate_event=dedup_event,
                video_label="Hairy Woodpecker",
                video_score=0.95,
                video_index=10,
                video_model_id="eva02_large_inat21",
                video_input_source="frigate_hint_crop",
                video_diagnostics=_accepted_diagnostics(
                    supporting=4, confident=4, score=0.95, label="Hairy Woodpecker"
                ),
                video_consensus_evidence={
                    "temporal_supporting_frames": 4,
                    "temporal_confident_frames": 4,
                    "temporal_support_ratio": 1.0,
                    "score": 0.95,
                },
            )
            assert await _feedback_rows_for(dedup_event) == []
    finally:
        await _cleanup_events(dedup_event, cross_model_event)


@pytest.mark.asyncio
async def test_video_classification_rerank_excludes_video_consensus_to_prevent_loop(monkeypatch):
    from app.services import classifier_service as classifier_service_module

    clf = classifier_service_module.ClassifierService.__new__(classifier_service_module.ClassifierService)
    clf._video_supervisor = None
    clf._video_executor = None
    clf._model_id_override = "eva02_large_inat21"

    base_results = [
        {"label": "Hairy Woodpecker", "score": 0.80, "index": 1, "temporal_supporting_frames": 4},
        {"label": "Downy Woodpecker", "score": 0.15, "index": 2, "temporal_supporting_frames": 1},
    ]
    clf.classify_video = MagicMock(return_value=base_results)
    monkeypatch.setattr(settings.classification, "personalized_rerank_enabled", True)

    mock_rerank = AsyncMock(
        return_value=[
            {"label": "Downy Woodpecker", "score": 0.55, "index": 2, "temporal_supporting_frames": 1},
            {"label": "Hairy Woodpecker", "score": 0.40, "index": 1, "temporal_supporting_frames": 4},
        ]
    )
    with patch.object(classifier_service_module.personalization_service, "rerank", new=mock_rerank):
        out = await clf._classify_video_async_impl(
            video_path="/tmp/fake.mp4",
            camera_name="feeder-north",
            model_id="eva02_large_inat21",
        )

    mock_rerank.assert_awaited_once()
    assert mock_rerank.await_args.kwargs["allowed_sources"] == (FEEDBACK_SOURCE_MANUAL_TAG,)
    assert out[0]["label"] == "Downy Woodpecker"
    assert out[0].get("personalized_rerank_overturned") is True
    assert out[0].get("temporal_raw_score") == pytest.approx(0.15)


@pytest.mark.asyncio
async def test_undo_after_rename_confirm_reject_and_hide_restores_video_consensus_despite_rowid_reuse(
    client: httpx.AsyncClient,
):
    """P1-1: Undo must remove a mistakenly inserted manual_tag even when SQLite reuses the deleted
    video_consensus row's id, and must restore the withdrawn video_consensus row cleanly."""
    rename_event = f"vc-undo-rename-{uuid.uuid4().hex[:8]}"
    confirm_event = f"vc-undo-confirm-{uuid.uuid4().hex[:8]}"
    reject_event = f"vc-undo-reject-{uuid.uuid4().hex[:8]}"
    hide_event = f"vc-undo-hide-{uuid.uuid4().hex[:8]}"
    other_event = f"vc-undo-other-{uuid.uuid4().hex[:8]}"

    async with get_db() as db:
        repo = DetectionRepository(db)
        for ev in (rename_event, confirm_event, reject_event, hide_event, other_event):
            await repo.create(_make_detection(ev, label="Downy Woodpecker", score=0.88))

    try:
        # 1. Rename where the video_consensus row has the HIGHEST id in classification_feedback so
        #    SQLite reuses that exact rowid for the newly inserted manual_tag row.
        async with get_db() as db:
            await db.execute(
                """
                INSERT INTO classification_feedback (
                    frigate_event, camera_name, model_id, predicted_label, corrected_label, predicted_score, source
                ) VALUES (?, 'feeder-north', 'eva02_large_inat21', 'Hairy Woodpecker', 'Downy Woodpecker', 0.74, ?)
                """,
                (rename_event, FEEDBACK_SOURCE_VIDEO_CONSENSUS),
            )
            await db.commit()
            cursor = await db.execute("SELECT id FROM classification_feedback WHERE frigate_event = ?", (rename_event,))
            original_id = (await cursor.fetchone())[0]

        with (
            patch(
                "app.routers.events.taxonomy_service.get_names",
                new=AsyncMock(
                    return_value={
                        "scientific_name": "Melanerpes carolinus",
                        "common_name": "Red-bellied Woodpecker",
                        "taxa_id": 18205,
                    }
                ),
            ),
            patch(
                "app.routers.events.audio_service.correlate_species", new=AsyncMock(return_value=(False, None, None))
            ),
            patch("app.routers.events.broadcaster.broadcast", new=AsyncMock()),
            patch("app.routers.events.batch_check_clips", new=AsyncMock(return_value={})),
        ):
            renamed = await client.patch(
                f"/api/events/{rename_event}",
                json={"display_name": "Red-bellied Woodpecker", "expected_category_name": "Downy Woodpecker"},
            )
            assert renamed.status_code == 200, renamed.text
            undo_token = renamed.json()["undo_token"]
            assert undo_token

            # Confirm SQLite indeed reused the rowid (or even if not, manual_tag replaced video_consensus).
            rows_after_rename = await _feedback_rows_for(rename_event)
            assert [r[5] for r in rows_after_rename] == [FEEDBACK_SOURCE_MANUAL_TAG]
            async with get_db() as db:
                cursor = await db.execute(
                    "SELECT id FROM classification_feedback WHERE frigate_event = ?", (rename_event,)
                )
                reused_id = (await cursor.fetchone())[0]
            assert reused_id == original_id

            undone = await client.post(f"/api/events/{rename_event}/undo-decision", json={"undo_token": undo_token})
            assert undone.status_code == 200, undone.text

        rows_after_undo = await _feedback_rows_for(rename_event)
        assert len(rows_after_undo) == 1
        assert rows_after_undo[0][5] == FEEDBACK_SOURCE_VIDEO_CONSENSUS
        assert rows_after_undo[0][2] == "Hairy Woodpecker"
        assert rows_after_undo[0][3] == "Downy Woodpecker"

        # 2. Confirm -> Undo restores video_consensus even if another event grabbed the freed id.
        async with get_db() as db:
            await db.execute(
                """
                INSERT INTO classification_feedback (
                    frigate_event, camera_name, model_id, predicted_label, corrected_label, predicted_score, source
                ) VALUES (?, 'feeder-north', 'eva02_large_inat21', 'Hairy Woodpecker', 'Downy Woodpecker', 0.74, ?)
                """,
                (confirm_event, FEEDBACK_SOURCE_VIDEO_CONSENSUS),
            )
            await db.commit()

        with (
            patch("app.routers.events.broadcaster.broadcast", new=AsyncMock()),
            patch("app.routers.events.batch_check_clips", new=AsyncMock(return_value={})),
        ):
            confirmed = await client.patch(
                f"/api/events/{confirm_event}",
                json={"display_name": "Downy Woodpecker", "expected_category_name": "Downy Woodpecker"},
            )
            assert confirmed.status_code == 200, confirmed.text
            confirm_token = confirmed.json()["undo_token"]
            assert await _feedback_rows_for(confirm_event) == []

            # Another event claims the freed max rowid before undo runs.
            async with get_db() as db:
                await db.execute(
                    """
                    INSERT INTO classification_feedback (
                        frigate_event, camera_name, model_id, predicted_label, corrected_label, predicted_score, source
                    ) VALUES (?, 'feeder-north', 'eva02_large_inat21', 'Blue Jay', 'Northern Cardinal', 0.75, ?)
                    """,
                    (other_event, FEEDBACK_SOURCE_VIDEO_CONSENSUS),
                )
                await db.commit()

            undone_confirm = await client.post(
                f"/api/events/{confirm_event}/undo-decision", json={"undo_token": confirm_token}
            )
            assert undone_confirm.status_code == 200, undone_confirm.text

        assert [r[5] for r in await _feedback_rows_for(confirm_event)] == [FEEDBACK_SOURCE_VIDEO_CONSENSUS]
        assert len(await _feedback_rows_for(other_event)) == 1

        # 3. Reject/block -> Undo restores video_consensus.
        async with get_db() as db:
            await db.execute(
                """
                INSERT INTO classification_feedback (
                    frigate_event, camera_name, model_id, predicted_label, corrected_label, predicted_score, source
                ) VALUES (?, 'feeder-north', 'eva02_large_inat21', 'Hairy Woodpecker', 'Downy Woodpecker', 0.74, ?)
                """,
                (reject_event, FEEDBACK_SOURCE_VIDEO_CONSENSUS),
            )
            await db.commit()

        async def _fake_persist_alongside(_live, _candidate, commit):
            await commit()

        with (
            patch("app.services.review_species_block.persist_alongside", new=_fake_persist_alongside),
            patch("app.services.review_decision_undo.persist_alongside", new=_fake_persist_alongside),
            patch("app.routers.events.broadcaster.broadcast", new=AsyncMock()),
            patch("app.routers.events.batch_check_clips", new=AsyncMock(return_value={})),
        ):
            blocked = await block_suggested_species(reject_event, "Downy Woodpecker")
            assert blocked is not None and blocked.undo_token
            assert await _feedback_rows_for(reject_event) == []
            undone_reject = await client.post(
                f"/api/events/{reject_event}/undo-decision", json={"undo_token": blocked.undo_token}
            )
            assert undone_reject.status_code == 200, undone_reject.text
        assert [r[5] for r in await _feedback_rows_for(reject_event)] == [FEEDBACK_SOURCE_VIDEO_CONSENSUS]

        # 4. Hide withdraws video_consensus (P2-8), and Undo of hide restores it cleanly.
        async with get_db() as db:
            await db.execute(
                """
                INSERT INTO classification_feedback (
                    frigate_event, camera_name, model_id, predicted_label, corrected_label, predicted_score, source
                ) VALUES (?, 'feeder-north', 'eva02_large_inat21', 'Hairy Woodpecker', 'Downy Woodpecker', 0.74, ?)
                """,
                (hide_event, FEEDBACK_SOURCE_VIDEO_CONSENSUS),
            )
            await db.commit()

        with (
            patch("app.routers.events.broadcaster.broadcast", new=AsyncMock()),
            patch("app.routers.events.batch_check_clips", new=AsyncMock(return_value={})),
        ):
            hidden = await client.post(f"/api/events/{hide_event}/hide", json={"hidden": True})
            assert hidden.status_code == 200, hidden.text
            hide_token = hidden.json()["undo_token"]
            assert await _feedback_rows_for(hide_event) == []
            undone_hide = await client.post(f"/api/events/{hide_event}/undo-decision", json={"undo_token": hide_token})
            assert undone_hide.status_code == 200, undone_hide.text
        assert [r[5] for r in await _feedback_rows_for(hide_event)] == [FEEDBACK_SOURCE_VIDEO_CONSENSUS]
    finally:
        await _cleanup_events(rename_event, confirm_event, reject_event, hide_event, other_event)


@pytest.mark.asyncio
async def test_stale_video_feedback_is_withdrawn_across_all_contradicting_or_reclassifying_runs():
    """P1-3: Withdraw stale video_consensus rows on (a) weak-majority reclassify back to initial,
    (b) snapshot reclassify back to initial, (c) weak-majority promotion to a third species, and
    (d) an agreeing video run that scores too low to promote."""
    ev_a = f"vc-stale-a-{uuid.uuid4().hex[:8]}"
    ev_b = f"vc-stale-b-{uuid.uuid4().hex[:8]}"
    ev_c = f"vc-stale-c-{uuid.uuid4().hex[:8]}"
    ev_d = f"vc-stale-d-{uuid.uuid4().hex[:8]}"

    async with get_db() as db:
        repo = DetectionRepository(db)
        for ev in (ev_a, ev_b, ev_c, ev_d):
            await repo.create(_make_detection(ev, label="Hairy Woodpecker", score=0.72, model_id="eva02_large_inat21"))

    svc = DetectionService(_mock_classifier())
    taxonomy_map = {
        "Downy Woodpecker": {
            "scientific_name": "Dryobates pubescens",
            "common_name": "Downy Woodpecker",
            "taxa_id": 792988,
        },
        "Hairy Woodpecker": {
            "scientific_name": "Leuconotopicus villosus",
            "common_name": "Hairy Woodpecker",
            "taxa_id": 792990,
        },
        "Red-bellied Woodpecker": {
            "scientific_name": "Melanerpes carolinus",
            "common_name": "Red-bellied Woodpecker",
            "taxa_id": 18205,
        },
    }
    try:
        with (
            patch(
                "app.services.detection_service._lookup_capture_taxonomy",
                new=AsyncMock(side_effect=lambda label, **_kw: taxonomy_map.get(label, {})),
            ),
            patch(
                "app.services.audio.audio_service.audio_service.correlate_species",
                new=AsyncMock(return_value=(False, None, None)),
            ),
            patch.object(svc, "_broadcast_identification_update", new=AsyncMock()),
            patch(
                "app.services.garden_domestic_service.garden_domestic_service.move_renamed_detection",
                new=AsyncMock(return_value=None),
            ),
        ):
            # Seed clear video consensus Hairy -> Downy on all 4 events.
            for ev in (ev_a, ev_b, ev_c, ev_d):
                applied = await svc.apply_video_result(
                    frigate_event=ev,
                    video_label="Downy Woodpecker",
                    video_score=0.90,
                    video_index=12,
                    video_model_id="eva02_large_inat21",
                    video_input_source="frigate_hint_crop",
                    video_diagnostics=_accepted_diagnostics(supporting=4, confident=4, score=0.90),
                    video_consensus_evidence={
                        "temporal_supporting_frames": 4,
                        "temporal_confident_frames": 4,
                        "temporal_support_ratio": 1.0,
                        "score": 0.90,
                    },
                )
                assert applied is True
                assert len(await _feedback_rows_for(ev)) == 1

            # (a) Owner-requested video reclassify back to initial species with weak 3/5 majority.
            await svc.apply_video_result(
                frigate_event=ev_a,
                video_label="Hairy Woodpecker",
                video_score=0.82,
                video_index=10,
                manual_tagged=True,
                video_model_id="eva02_large_inat21",
                video_input_source="frigate_hint_crop",
                video_diagnostics=_accepted_diagnostics(
                    supporting=3, confident=5, score=0.82, label="Hairy Woodpecker"
                ),
                video_consensus_evidence={
                    "temporal_supporting_frames": 3,
                    "temporal_confident_frames": 5,
                    "temporal_support_ratio": 0.60,
                    "score": 0.82,
                },
            )
            assert await _feedback_rows_for(ev_a) == []

            # (b) Owner-requested snapshot reclassify (persist_video_result=False) back to initial species.
            await svc.apply_video_result(
                frigate_event=ev_b,
                video_label="Hairy Woodpecker",
                video_score=0.85,
                video_index=10,
                manual_tagged=True,
                persist_video_result=False,
                video_model_id="eva02_large_inat21",
                video_input_source="frigate_snapshot_cropped",
            )
            assert await _feedback_rows_for(ev_b) == []

            # (c) Weak-majority video promotion (3/5 frames) to a third species.
            await svc.apply_video_result(
                frigate_event=ev_c,
                video_label="Red-bellied Woodpecker",
                video_score=0.93,
                video_index=15,
                video_model_id="eva02_large_inat21",
                video_input_source="frigate_hint_crop",
                video_diagnostics=_accepted_diagnostics(
                    supporting=3, confident=5, score=0.93, label="Red-bellied Woodpecker"
                ),
                video_consensus_evidence={
                    "temporal_supporting_frames": 3,
                    "temporal_confident_frames": 5,
                    "temporal_support_ratio": 0.60,
                    "score": 0.93,
                },
            )
            assert await _feedback_rows_for(ev_c) == []

            # (d) Agreeing video run scoring too low to promote (0.76 < current 0.90).
            promoted_d = await svc.apply_video_result(
                frigate_event=ev_d,
                video_label="Hairy Woodpecker",
                video_score=0.76,
                video_index=10,
                video_model_id="eva02_large_inat21",
                video_input_source="frigate_hint_crop",
                video_diagnostics=_accepted_diagnostics(
                    supporting=4, confident=4, score=0.76, label="Hairy Woodpecker"
                ),
                video_consensus_evidence={
                    "temporal_supporting_frames": 4,
                    "temporal_confident_frames": 4,
                    "temporal_support_ratio": 1.0,
                    "score": 0.76,
                },
            )
            assert promoted_d is False
            assert await _feedback_rows_for(ev_d) == []
    finally:
        await _cleanup_events(ev_a, ev_b, ev_c, ev_d)


@pytest.mark.asyncio
async def test_video_feedback_conditional_insert_and_delete_and_hidden_guards():
    """P2-4 and P2-8: Conditional insert rejects deleted/hidden/changed detections and
    delete_by_frigate_event withdraws video_consensus rows."""
    ev_deleted = f"vc-race-del-{uuid.uuid4().hex[:8]}"
    ev_hidden = f"vc-race-hid-{uuid.uuid4().hex[:8]}"
    ev_changed = f"vc-race-chg-{uuid.uuid4().hex[:8]}"
    ev_hard_del = f"vc-hard-del-{uuid.uuid4().hex[:8]}"

    async with get_db() as db:
        repo = DetectionRepository(db)
        await repo.create(_make_detection(ev_hidden, label="Downy Woodpecker", score=0.88))
        await repo.toggle_hidden(ev_hidden, hidden=True)
        await repo.create(_make_detection(ev_changed, label="Red-bellied Woodpecker", score=0.90))
        await repo.create(_make_detection(ev_hard_del, label="Downy Woodpecker", score=0.88))

        # Deleted / missing detection must not accept video_consensus feedback.
        assert not await repo.insert_classification_feedback(
            frigate_event=ev_deleted,
            camera_name="feeder-north",
            model_id="eva02_large_inat21",
            predicted_label="Hairy Woodpecker",
            corrected_label="Downy Woodpecker",
            predicted_score=0.72,
            source=FEEDBACK_SOURCE_VIDEO_CONSENSUS,
            expected_category_name="Downy Woodpecker",
        )
        # Hidden detection must not accept video_consensus feedback.
        assert not await repo.insert_classification_feedback(
            frigate_event=ev_hidden,
            camera_name="feeder-north",
            model_id="eva02_large_inat21",
            predicted_label="Hairy Woodpecker",
            corrected_label="Downy Woodpecker",
            predicted_score=0.72,
            source=FEEDBACK_SOURCE_VIDEO_CONSENSUS,
            expected_category_name="Downy Woodpecker",
        )
        # Detection whose category_name changed concurrently must not accept stale video_consensus feedback.
        assert not await repo.insert_classification_feedback(
            frigate_event=ev_changed,
            camera_name="feeder-north",
            model_id="eva02_large_inat21",
            predicted_label="Hairy Woodpecker",
            corrected_label="Downy Woodpecker",
            predicted_score=0.72,
            source=FEEDBACK_SOURCE_VIDEO_CONSENSUS,
            expected_category_name="Downy Woodpecker",
        )
        # Valid detection accepts video_consensus, then hard delete withdraws it.
        assert await repo.insert_classification_feedback(
            frigate_event=ev_hard_del,
            camera_name="feeder-north",
            model_id="eva02_large_inat21",
            predicted_label="Hairy Woodpecker",
            corrected_label="Downy Woodpecker",
            predicted_score=0.72,
            source=FEEDBACK_SOURCE_VIDEO_CONSENSUS,
            expected_category_name="Downy Woodpecker",
            commit=True,
        )
        assert len(await _feedback_rows_for(ev_hard_del)) == 1
        assert await repo.delete_by_frigate_event(ev_hard_del) is True
        assert await _feedback_rows_for(ev_hard_del) == []

    await _cleanup_events(ev_deleted, ev_hidden, ev_changed, ev_hard_del)


@pytest.mark.asyncio
async def test_video_feedback_volume_cannot_evict_owner_corrections():
    """Re-check finding 1: high video_consensus volume must not evict older manual_tag rows
    when PersonalizationService loads feedback with max_feedback_rows."""
    camera = f"cam-evict-{uuid.uuid4().hex[:6]}"
    model_id = "eva02_large_inat21"
    manual_events = [f"vc-man-{i}-{uuid.uuid4().hex[:6]}" for i in range(5)]
    video_events = [f"vc-vid-{i}-{uuid.uuid4().hex[:6]}" for i in range(55)]

    try:
        async with get_db() as db:
            repo = DetectionRepository(db)
            for idx, ev in enumerate(manual_events):
                await repo.create(_make_detection(ev, camera=camera, label="Species C", score=0.90))
                await db.execute(
                    """
                    INSERT INTO classification_feedback (
                        frigate_event, camera_name, model_id, predicted_label, corrected_label,
                        predicted_score, source, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now', ?))
                    """,
                    (
                        ev,
                        camera,
                        model_id,
                        "Species A",
                        "Species C",
                        0.60,
                        FEEDBACK_SOURCE_MANUAL_TAG,
                        f"-{20 + idx} hours",
                    ),
                )
            for idx, ev in enumerate(video_events):
                await repo.create(_make_detection(ev, camera=camera, label="Species B", score=0.90))
                await db.execute(
                    """
                    INSERT INTO classification_feedback (
                        frigate_event, camera_name, model_id, predicted_label, corrected_label,
                        predicted_score, source, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now', ?))
                    """,
                    (
                        ev,
                        camera,
                        model_id,
                        "Species A",
                        "Species B",
                        0.60,
                        FEEDBACK_SOURCE_VIDEO_CONSENSUS,
                        f"-{idx + 1} minutes",
                    ),
                )
            await db.commit()

        service = PersonalizationService(
            min_feedback_tags=5,
            max_feedback_rows=50,
        )
        reranked = await service.rerank(
            camera_name=camera,
            model_id=model_id,
            results=[
                {"label": "Species A", "score": 0.55},
                {"label": "Species B", "score": 0.45},
                {"label": "Species C", "score": 0.45},
            ],
        )
        assert reranked[0]["label"] == "Species C"
    finally:
        await _cleanup_events(*manual_events, *video_events)


@pytest.mark.asyncio
async def test_upsert_if_higher_score_withdraws_stale_video_feedback_on_species_change():
    """Re-check finding 2: upsert_if_higher_score changing category_name (e.g. backfill)
    must withdraw stale video_consensus feedback in the same transaction."""
    ev_changed = f"vc-upsert-chg-{uuid.uuid4().hex[:8]}"
    ev_same = f"vc-upsert-same-{uuid.uuid4().hex[:8]}"

    try:
        async with get_db() as db:
            repo = DetectionRepository(db)
            await repo.create(_make_detection(ev_changed, label="Downy Woodpecker", score=0.90))
            await repo.create(_make_detection(ev_same, label="Downy Woodpecker", score=0.90))
            assert await repo.insert_classification_feedback(
                frigate_event=ev_changed,
                camera_name="feeder-north",
                model_id="eva02_large_inat21",
                predicted_label="Hairy Woodpecker",
                corrected_label="Downy Woodpecker",
                predicted_score=0.72,
                source=FEEDBACK_SOURCE_VIDEO_CONSENSUS,
                expected_category_name="Downy Woodpecker",
                commit=True,
            )
            assert await repo.insert_classification_feedback(
                frigate_event=ev_same,
                camera_name="feeder-north",
                model_id="eva02_large_inat21",
                predicted_label="Hairy Woodpecker",
                corrected_label="Downy Woodpecker",
                predicted_score=0.72,
                source=FEEDBACK_SOURCE_VIDEO_CONSENSUS,
                expected_category_name="Downy Woodpecker",
                commit=True,
            )

            # Higher-score upsert changing species back to Hairy withdraws the stale video row.
            inserted, updated = await repo.upsert_if_higher_score(
                _make_detection(ev_changed, label="Hairy Woodpecker", score=0.95)
            )
            assert (inserted, updated) == (False, True)

            # Higher-score upsert preserving the same species keeps the valid video row.
            same_update = _make_detection(ev_same, label="Downy Woodpecker", score=0.95)
            inserted_same, updated_same = await repo.upsert_if_higher_score(same_update)
            assert (inserted_same, updated_same) == (False, True)

        assert await _feedback_rows_for(ev_changed) == []
        assert len(await _feedback_rows_for(ev_same)) == 1
    finally:
        await _cleanup_events(ev_changed, ev_same)


@pytest.mark.asyncio
async def test_delete_all_if_count_is_withdraws_video_feedback_only():
    """Re-check finding 5: full history reset withdraws video_consensus rows while preserving
    owner manual_tag rows unless cleared separately."""
    ev_vid = f"vc-reset-vid-{uuid.uuid4().hex[:8]}"
    ev_man = f"vc-reset-man-{uuid.uuid4().hex[:8]}"

    try:
        async with get_db() as db:
            repo = DetectionRepository(db)
            await repo.create(_make_detection(ev_vid, label="Downy Woodpecker", score=0.90))
            await repo.create(_make_detection(ev_man, label="European Robin", score=0.90))
            assert await repo.insert_classification_feedback(
                frigate_event=ev_vid,
                camera_name="feeder-north",
                model_id="eva02_large_inat21",
                predicted_label="Hairy Woodpecker",
                corrected_label="Downy Woodpecker",
                predicted_score=0.72,
                source=FEEDBACK_SOURCE_VIDEO_CONSENSUS,
                expected_category_name="Downy Woodpecker",
                commit=True,
            )
            assert await repo.insert_classification_feedback(
                frigate_event=ev_man,
                camera_name="feeder-north",
                model_id="eva02_large_inat21",
                predicted_label="House Sparrow",
                corrected_label="European Robin",
                predicted_score=0.72,
                source=FEEDBACK_SOURCE_MANUAL_TAG,
                commit=True,
            )
            deleted, _counted = await repo.delete_all_if_count_is(None)
            assert deleted is not None and deleted >= 2

        assert await _feedback_rows_for(ev_vid) == []
        assert len(await _feedback_rows_for(ev_man)) == 1
    finally:
        await _cleanup_events(ev_vid, ev_man)


@pytest.mark.asyncio
async def test_held_capture_neither_stores_nor_counts_video_consensus_through_hold_and_undo(
    client: httpx.AsyncClient,
):
    """Fault 1: held captures never store video_consensus and never count existing ones while held,
    including when put on hold later or restored to hold by undo; owner decisions still count."""
    from app.config_models import BlockedSpeciesEntry

    original_held = list(settings.classification.held_species)
    camera = f"cam-held-{uuid.uuid4().hex[:6]}"
    model_id = "eva02_large_inat21"
    ev_renamed_to_held = f"vc-held-rename-{uuid.uuid4().hex[:8]}"
    ev_direct_held = f"vc-held-direct-{uuid.uuid4().hex[:8]}"
    ev_held_later = f"vc-held-later-{uuid.uuid4().hex[:8]}"
    ev_visible_control = f"vc-held-visible-{uuid.uuid4().hex[:8]}"

    try:
        settings.classification.held_species = [
            BlockedSpeciesEntry(
                scientific_name="Dryobates pubescens",
                common_name="Downy Woodpecker",
                taxa_id=792988,
            )
        ]

        async with get_db() as db:
            repo = DetectionRepository(db)
            await repo.create(_make_detection(ev_renamed_to_held, camera=camera, label="Hairy Woodpecker", score=0.72))
            await repo.create(
                Detection(
                    detection_time=datetime(2026, 12, 30, 10, 1, 0),
                    detection_index=12,
                    score=0.88,
                    display_name="Downy Woodpecker",
                    category_name="Downy Woodpecker",
                    scientific_name="Dryobates pubescens",
                    common_name="Downy Woodpecker",
                    taxa_id=792988,
                    frigate_event=ev_direct_held,
                    camera_name=camera,
                    classification_model_id=model_id,
                    held_for_review=True,
                    classification_input=ClassificationEvidence(source="frigate_snapshot_cropped", is_cropped=True),
                )
            )
            await repo.create(_make_detection(ev_held_later, camera=camera, label="Downy Woodpecker", score=0.88))
            await repo.create(_make_detection(ev_visible_control, camera=camera, label="Hairy Woodpecker", score=0.72))

        svc = DetectionService(_mock_classifier(model_id))
        with (
            patch(
                "app.services.detection_service._lookup_capture_taxonomy",
                new=AsyncMock(
                    side_effect=lambda label, **_kw: (
                        {
                            "scientific_name": "Dryobates pubescens",
                            "common_name": "Downy Woodpecker",
                            "taxa_id": 792988,
                        }
                        if label == "Downy Woodpecker"
                        else {
                            "scientific_name": "Cyanocitta cristata",
                            "common_name": "Blue Jay",
                            "taxa_id": 8229,
                        }
                    )
                ),
            ),
            patch(
                "app.services.audio.audio_service.audio_service.correlate_species",
                new=AsyncMock(return_value=(False, None, None)),
            ),
            patch.object(svc, "_broadcast_identification_update", new=AsyncMock()),
            patch(
                "app.services.garden_domestic_service.garden_domestic_service.move_renamed_detection",
                new=AsyncMock(return_value=None),
            ),
        ):
            # (a) Video renames capture to a held species -> capture waits for owner, NO lesson stored.
            applied_held = await svc.apply_video_result(
                frigate_event=ev_renamed_to_held,
                video_label="Downy Woodpecker",
                video_score=0.90,
                video_index=12,
                video_model_id=model_id,
                video_input_source="frigate_hint_crop",
                video_diagnostics=_accepted_diagnostics(supporting=4, confident=4, score=0.90),
                video_consensus_evidence={
                    "temporal_supporting_frames": 4,
                    "temporal_confident_frames": 4,
                    "temporal_support_ratio": 1.0,
                    "score": 0.90,
                },
            )
            assert applied_held is True
            async with get_db() as db:
                stored_held = await DetectionRepository(db).get_by_frigate_event(ev_renamed_to_held)
            assert stored_held is not None and stored_held.held_for_review is True
            assert await _feedback_rows_for(ev_renamed_to_held) == []

            # Control: ordinary visible cropped capture renamed to a non-held species still teaches.
            applied_vis = await svc.apply_video_result(
                frigate_event=ev_visible_control,
                video_label="Blue Jay",
                video_score=0.90,
                video_index=14,
                video_model_id=model_id,
                video_input_source="frigate_hint_crop",
                video_diagnostics=_accepted_diagnostics(supporting=4, confident=4, score=0.90, label="Blue Jay"),
                video_consensus_evidence={
                    "temporal_supporting_frames": 4,
                    "temporal_confident_frames": 4,
                    "temporal_support_ratio": 1.0,
                    "score": 0.90,
                },
            )
            assert applied_vis is True
            assert [r[5] for r in await _feedback_rows_for(ev_visible_control)] == [FEEDBACK_SOURCE_VIDEO_CONSENSUS]

        # (b) Direct repository insert also refuses held_for_review = 1.
        async with get_db() as db:
            repo = DetectionRepository(db)
            assert not await repo.insert_classification_feedback(
                frigate_event=ev_direct_held,
                camera_name=camera,
                model_id=model_id,
                predicted_label="Hairy Woodpecker",
                corrected_label="Downy Woodpecker",
                predicted_score=0.72,
                source=FEEDBACK_SOURCE_VIDEO_CONSENSUS,
                expected_category_name="Downy Woodpecker",
                commit=True,
            )
        assert await _feedback_rows_for(ev_direct_held) == []

        # (c) Existing video_consensus row is ignored as soon as the capture is put on hold later.
        async with get_db() as db:
            repo = DetectionRepository(db)
            assert await repo.insert_classification_feedback(
                frigate_event=ev_held_later,
                camera_name=camera,
                model_id=model_id,
                predicted_label="Hairy Woodpecker",
                corrected_label="Downy Woodpecker",
                predicted_score=0.72,
                source=FEEDBACK_SOURCE_VIDEO_CONSENSUS,
                expected_category_name="Downy Woodpecker",
                commit=True,
            )
            await db.execute("UPDATE detections SET held_for_review = 1 WHERE frigate_event = ?", (ev_held_later,))
            await db.commit()

        # Remove control event's feedback before checking personalization solely on ev_held_later.
        async with get_db() as db:
            await db.execute("DELETE FROM classification_feedback WHERE frigate_event = ?", (ev_visible_control,))
            await db.commit()

        p_svc = PersonalizationService(min_feedback_tags=1, video_consensus_weight=1.0)
        base_results = [
            {"label": "Hairy Woodpecker", "score": 0.55},
            {"label": "Downy Woodpecker", "score": 0.45},
        ]
        reranked_while_held = await p_svc.rerank(
            camera_name=camera,
            model_id=model_id,
            results=base_results,
        )
        assert reranked_while_held == base_results
        count_while_held, rows_while_held = await p_svc._load_feedback_rows(
            camera_name=camera,
            model_id=model_id,
            labels=["Hairy Woodpecker"],
        )
        assert count_while_held == 0.0
        assert rows_while_held == []

        # (d) Owner hides the held capture and clicks Undo -> capture is back on hold, still not counted.
        with (
            patch("app.routers.events.broadcaster.broadcast", new=AsyncMock()),
            patch("app.routers.events.batch_check_clips", new=AsyncMock(return_value={})),
        ):
            hidden = await client.post(f"/api/events/{ev_held_later}/hide", json={"hidden": True})
            assert hidden.status_code == 200, hidden.text
            undo_token = hidden.json()["undo_token"]
            assert undo_token

            undone = await client.post(f"/api/events/{ev_held_later}/undo-decision", json={"undo_token": undo_token})
            assert undone.status_code == 200, undone.text

        async with get_db() as db:
            restored = await DetectionRepository(db).get_by_frigate_event(ev_held_later)
        assert restored is not None and restored.held_for_review is True
        count_after_undo, rows_after_undo = await p_svc._load_feedback_rows(
            camera_name=camera,
            model_id=model_id,
            labels=["Hairy Woodpecker"],
        )
        assert count_after_undo == 0.0
        assert rows_after_undo == []

        # (e) After the owner decides (renames), their manual_tag decision is what counts.
        with (
            patch(
                "app.routers.events.taxonomy_service.get_names",
                new=AsyncMock(
                    return_value={
                        "scientific_name": "Melanerpes carolinus",
                        "common_name": "Red-bellied Woodpecker",
                        "taxa_id": 18205,
                    }
                ),
            ),
            patch(
                "app.routers.events.audio_service.correlate_species", new=AsyncMock(return_value=(False, None, None))
            ),
            patch("app.routers.events.broadcaster.broadcast", new=AsyncMock()),
            patch("app.routers.events.batch_check_clips", new=AsyncMock(return_value={})),
            patch("app.routers.events._get_active_model_id_for_feedback", return_value=model_id),
        ):
            renamed = await client.patch(
                f"/api/events/{ev_held_later}",
                json={"display_name": "Red-bellied Woodpecker", "expected_category_name": "Downy Woodpecker"},
            )
            assert renamed.status_code == 200, renamed.text

        rows_after_decision = await _feedback_rows_for(ev_held_later)
        assert [r[5] for r in rows_after_decision] == [FEEDBACK_SOURCE_MANUAL_TAG]
        expected_corrected = rows_after_decision[0][3]
        assert expected_corrected in {"Red-bellied Woodpecker", "Melanerpes carolinus"}
        count_after_decision, loaded_after_decision = await p_svc._load_feedback_rows(
            camera_name=camera,
            model_id=model_id,
            labels=["Downy Woodpecker"],
        )
        assert count_after_decision >= 1.0
        assert any(r["corrected_label"] == expected_corrected for r in loaded_after_decision)
    finally:
        settings.classification.held_species = original_held
        await _cleanup_events(ev_renamed_to_held, ev_direct_held, ev_held_later, ev_visible_control)


@pytest.mark.asyncio
async def test_whole_view_video_reading_does_not_record_video_consensus_feedback():
    """Fault 2: uncropped/whole-view video readings never teach, while cropped video agreement
    on an ordinary visible capture still records and stays idempotent on replay."""
    ev_full_frame = f"vc-wv-full-{uuid.uuid4().hex[:8]}"
    ev_evidence_only = f"vc-wv-ev-{uuid.uuid4().hex[:8]}"
    ev_repo_guard = f"vc-wv-repo-{uuid.uuid4().hex[:8]}"
    ev_cropped_ok = f"vc-wv-crop-{uuid.uuid4().hex[:8]}"

    async with get_db() as db:
        repo = DetectionRepository(db)
        for ev in (ev_full_frame, ev_evidence_only, ev_cropped_ok):
            await repo.upsert_if_higher_score(
                _make_detection(
                    ev,
                    label="Hairy Woodpecker",
                    score=0.72,
                    is_cropped=True,
                    input_source="frigate_snapshot_cropped",
                )
            )
        await repo.create(
            _make_detection(
                ev_repo_guard,
                label="Downy Woodpecker",
                score=0.88,
                is_cropped=False,
                input_source="full_frame",
            )
        )

    svc = DetectionService(_mock_classifier())
    try:
        with (
            patch(
                "app.services.detection_service._lookup_capture_taxonomy",
                new=AsyncMock(
                    return_value={
                        "scientific_name": "Dryobates pubescens",
                        "common_name": "Downy Woodpecker",
                        "taxa_id": 792988,
                    }
                ),
            ),
            patch(
                "app.services.audio.audio_service.audio_service.correlate_species",
                new=AsyncMock(return_value=(False, None, None)),
            ),
            patch.object(svc, "_broadcast_identification_update", new=AsyncMock()),
            patch(
                "app.services.garden_domestic_service.garden_domestic_service.move_renamed_detection",
                new=AsyncMock(return_value=None),
            ),
        ):
            # (a) Cropped initial photo, whole-view video (video_input_source="full_frame") -> refused.
            applied_full = await svc.apply_video_result(
                frigate_event=ev_full_frame,
                video_label="Downy Woodpecker",
                video_score=0.90,
                video_index=12,
                video_model_id="eva02_large_inat21",
                video_input_source="full_frame",
                input_evidence=ClassificationEvidence(source="full_frame", is_cropped=False),
                video_diagnostics=_accepted_diagnostics(source="full_frame", supporting=4, confident=4, score=0.90),
                video_consensus_evidence={
                    "input_source": "full_frame",
                    "input_is_cropped": False,
                    "temporal_supporting_frames": 4,
                    "temporal_confident_frames": 4,
                    "temporal_support_ratio": 1.0,
                    "score": 0.90,
                },
            )
            assert applied_full is True
            assert await _feedback_rows_for(ev_full_frame) == []

            # (b) Whole-view input_evidence even without video_input_source="full_frame" -> refused.
            applied_ev = await svc.apply_video_result(
                frigate_event=ev_evidence_only,
                video_label="Downy Woodpecker",
                video_score=0.90,
                video_index=12,
                video_model_id="eva02_large_inat21",
                video_input_source=None,
                input_evidence=ClassificationEvidence(source="video_evidence_full_frame", is_cropped=False),
                video_diagnostics=_accepted_diagnostics(source="full_frame", supporting=4, confident=4, score=0.90),
                video_consensus_evidence={
                    "temporal_supporting_frames": 4,
                    "temporal_confident_frames": 4,
                    "temporal_support_ratio": 1.0,
                    "score": 0.90,
                },
            )
            assert applied_ev is True
            assert await _feedback_rows_for(ev_evidence_only) == []

            # (c) Cropped initial photo AND cropped video still teaches (and re-running stays idempotent).
            for _ in range(2):
                applied_crop = await svc.apply_video_result(
                    frigate_event=ev_cropped_ok,
                    video_label="Downy Woodpecker",
                    video_score=0.90,
                    video_index=12,
                    video_model_id="eva02_large_inat21",
                    video_input_source="frigate_hint_crop",
                    input_evidence=ClassificationEvidence(source="frigate_hint_crop", is_cropped=True),
                    video_diagnostics=_accepted_diagnostics(
                        source="frigate_hint_crop", supporting=4, confident=4, score=0.90
                    ),
                    video_consensus_evidence={
                        "input_source": "frigate_hint_crop",
                        "input_is_cropped": True,
                        "temporal_supporting_frames": 4,
                        "temporal_confident_frames": 4,
                        "temporal_support_ratio": 1.0,
                        "score": 0.90,
                    },
                )
                assert applied_crop is True
            assert len(await _feedback_rows_for(ev_cropped_ok)) == 1

        # (d) Direct repository insert rejects video_consensus when detection's current input is whole-view.
        async with get_db() as db:
            repo = DetectionRepository(db)
            assert not await repo.insert_classification_feedback(
                frigate_event=ev_repo_guard,
                camera_name="feeder-north",
                model_id="eva02_large_inat21",
                predicted_label="Hairy Woodpecker",
                corrected_label="Downy Woodpecker",
                predicted_score=0.72,
                source=FEEDBACK_SOURCE_VIDEO_CONSENSUS,
                expected_category_name="Downy Woodpecker",
                commit=True,
            )
        assert await _feedback_rows_for(ev_repo_guard) == []
    finally:
        await _cleanup_events(ev_full_frame, ev_evidence_only, ev_repo_guard, ev_cropped_ok)


@pytest.mark.asyncio
async def test_move_to_garden_and_cleanup_paths_withdraw_video_consensus_without_touching_manual_tag():
    """Fault 3: GardenRepository.move_detection_to_garden, DailyTotalsRepository.delete_lost_capture,
    and DailyTotalsRepository.seal_and_delete_older_than remove video_consensus in the same
    transaction while preserving manual_tag rows."""
    from datetime import timedelta, timezone

    from app.repositories.daily_totals_repository import DailyTotalsRepository
    from app.services.garden_domestic_service import garden_domestic_service

    original_beta = settings.system.beta_garden_animals
    original_domestic = list(settings.frigate.garden_domestic_birds)

    camera = f"cam-garden-{uuid.uuid4().hex[:6]}"
    ev_garden = f"vc-garden-{uuid.uuid4().hex[:8]}"
    ev_lost_vid = f"vc-lost-vid-{uuid.uuid4().hex[:8]}"
    ev_lost_man = f"vc-lost-man-{uuid.uuid4().hex[:8]}"
    ev_aged_vid = f"vc-aged-vid-{uuid.uuid4().hex[:8]}"
    ev_aged_man = f"vc-aged-man-{uuid.uuid4().hex[:8]}"

    old_time = datetime(2025, 1, 10, 9, 0, 0)
    cutoff = datetime(2025, 2, 1, 0, 0, 0)
    now = datetime(2025, 3, 1, 12, 0, 0, tzinfo=timezone.utc)

    try:
        settings.system.beta_garden_animals = True
        settings.frigate.garden_domestic_birds = ["chicken"]

        async with get_db() as db:
            repo = DetectionRepository(db)
            await repo.create(
                Detection(
                    detection_time=old_time,
                    detection_index=5,
                    score=0.92,
                    display_name="Gallus gallus",
                    category_name="Gallus gallus",
                    scientific_name="Gallus gallus",
                    common_name="Chicken",
                    frigate_event=ev_garden,
                    camera_name=camera,
                    classification_model_id="eva02_large_inat21",
                    classification_input=ClassificationEvidence(source="frigate_snapshot_cropped", is_cropped=True),
                )
            )
            await repo.create(_make_detection(ev_lost_vid, camera=camera, label="Downy Woodpecker", score=0.90))
            await repo.create(_make_detection(ev_lost_man, camera=camera, label="European Robin", score=0.90))
            aged_vid = _make_detection(ev_aged_vid, camera=camera, label="Downy Woodpecker", score=0.90)
            aged_vid.detection_time = old_time
            await repo.create(aged_vid)
            aged_man = _make_detection(ev_aged_man, camera=camera, label="European Robin", score=0.90)
            aged_man.detection_time = old_time
            await repo.create(aged_man)

            for ev, pred, corr, src in (
                (ev_garden, "Ring-necked Pheasant", "Gallus gallus", FEEDBACK_SOURCE_VIDEO_CONSENSUS),
                (ev_lost_vid, "Hairy Woodpecker", "Downy Woodpecker", FEEDBACK_SOURCE_VIDEO_CONSENSUS),
                (ev_lost_man, "House Sparrow", "European Robin", FEEDBACK_SOURCE_MANUAL_TAG),
                (ev_aged_vid, "Hairy Woodpecker", "Downy Woodpecker", FEEDBACK_SOURCE_VIDEO_CONSENSUS),
                (ev_aged_man, "House Sparrow", "European Robin", FEEDBACK_SOURCE_MANUAL_TAG),
            ):
                assert await repo.insert_classification_feedback(
                    frigate_event=ev,
                    camera_name=camera,
                    model_id="eva02_large_inat21",
                    predicted_label=pred,
                    corrected_label=corr,
                    predicted_score=0.72,
                    source=src,
                    expected_category_name=corr if src == FEEDBACK_SOURCE_VIDEO_CONSENSUS else None,
                    commit=True,
                )

        # (a) Move to Garden withdraws video_consensus in the same transaction; cleanup cannot resurrect it.
        with patch("app.services.garden_domestic_service.broadcaster.broadcast", new=AsyncMock()):
            moved = await garden_domestic_service.move_detection(ev_garden)
        assert moved is not None
        assert await _feedback_rows_for(ev_garden) == []

        # (b) Deleting a lost capture withdraws video_consensus but preserves manual_tag.
        async with get_db() as db:
            totals_repo = DailyTotalsRepository(db)
            assert await totals_repo.delete_lost_capture(ev_lost_vid, zone=timezone.utc, now=now) is True
            assert await totals_repo.delete_lost_capture(ev_lost_man, zone=timezone.utc, now=now) is True
        assert await _feedback_rows_for(ev_lost_vid) == []
        assert [r[5] for r in await _feedback_rows_for(ev_lost_man)] == [FEEDBACK_SOURCE_MANUAL_TAG]

        # (c) Retention age cleanup withdraws video_consensus for removed rows and preserves manual_tag.
        async with get_db() as db:
            totals_repo = DailyTotalsRepository(db)
            deleted = await totals_repo.seal_and_delete_older_than(
                cutoff + timedelta(days=1),
                zone=timezone.utc,
                now=now,
                preserve_favorites=False,
                species_floor=0,
            )
            assert deleted >= 3
        assert await _feedback_rows_for(ev_garden) == []
        assert await _feedback_rows_for(ev_aged_vid) == []
        assert [r[5] for r in await _feedback_rows_for(ev_aged_man)] == [FEEDBACK_SOURCE_MANUAL_TAG]

        p_svc = PersonalizationService(min_feedback_tags=1, video_consensus_weight=1.0)
        count_after, rows_after = await p_svc._load_feedback_rows(
            camera_name=camera,
            model_id="eva02_large_inat21",
            labels=["Ring-necked Pheasant", "Hairy Woodpecker"],
            allowed_sources=(FEEDBACK_SOURCE_VIDEO_CONSENSUS,),
        )
        assert count_after == 0.0
        assert rows_after == []
    finally:
        settings.system.beta_garden_animals = original_beta
        settings.frigate.garden_domestic_birds = original_domestic
        async with get_db() as db:
            await db.execute("DELETE FROM garden_captures WHERE frigate_event = ?", (ev_garden,))
            await db.execute(
                "DELETE FROM lost_captures WHERE frigate_event IN (?, ?)",
                (ev_lost_vid, ev_lost_man),
            )
            await db.execute("DELETE FROM species_daily_totals WHERE day = '2025-01-10'")
            await db.execute("DELETE FROM daily_totals_days WHERE day = '2025-01-10'")
            await db.commit()
        await _cleanup_events(ev_garden, ev_lost_vid, ev_lost_man, ev_aged_vid, ev_aged_man)
