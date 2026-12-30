from datetime import datetime, timedelta, timezone

import pytest

from app.services.personalization_service import (
    FEEDBACK_SOURCE_MANUAL_TAG,
    FEEDBACK_SOURCE_VIDEO_CONSENSUS,
    PersonalizationService,
)


def _result(label: str, score: float, index: int = 0) -> dict:
    return {"label": label, "score": score, "index": index}


def _feedback(
    predicted: str,
    corrected: str,
    created_at: datetime,
    *,
    source: str = FEEDBACK_SOURCE_MANUAL_TAG,
    frigate_event: str | None = None,
) -> dict:
    row = {
        "predicted_label": predicted,
        "corrected_label": corrected,
        "created_at": created_at,
        "source": source,
    }
    if frigate_event is not None:
        row["frigate_event"] = frigate_event
    return row


def _score_for(results: list[dict], label: str) -> float:
    for row in results:
        if row["label"] == label:
            return float(row["score"])
    raise AssertionError(f"Label {label!r} not found in reranked results")


def test_whole_camera_view_scores_are_never_personalized():
    now = datetime(2026, 10, 11, tzinfo=timezone.utc)
    results = [
        dict(_result("A", 0.6), input_source="full_frame", input_is_cropped=False),
        dict(_result("B", 0.4), input_source="full_frame", input_is_cropped=False),
    ]
    feedback = [_feedback("A", "B", now) for _ in range(30)]
    assert PersonalizationService().rerank_with_feedback(results=results, feedback_rows=feedback, now=now) == results


def test_rerank_inactive_below_min_tags():
    now = datetime(2026, 2, 27, tzinfo=timezone.utc)
    service = PersonalizationService(min_feedback_tags=20)
    results = [_result("A", 0.6), _result("B", 0.3), _result("C", 0.1)]
    feedback_rows = [_feedback("A", "B", now - timedelta(days=1)) for _ in range(19)]

    reranked = service.rerank_with_feedback(
        results=results,
        feedback_rows=feedback_rows,
        raw_feedback_count=19,
        now=now,
    )

    assert reranked == results


def test_rerank_active_at_20_tags():
    now = datetime(2026, 2, 27, tzinfo=timezone.utc)
    service = PersonalizationService(min_feedback_tags=20)
    results = [_result("A", 0.55), _result("B", 0.35), _result("C", 0.10)]
    feedback_rows = [_feedback("A", "B", now - timedelta(days=1)) for _ in range(20)]

    reranked = service.rerank_with_feedback(
        results=results,
        feedback_rows=feedback_rows,
        raw_feedback_count=20,
        now=now,
    )

    assert reranked[0]["label"] == "B"
    assert _score_for(reranked, "B") > _score_for(reranked, "A")


def test_time_decay_prefers_recent_feedback():
    now = datetime(2026, 2, 27, tzinfo=timezone.utc)
    service = PersonalizationService(min_feedback_tags=20, half_life_days=30)
    results = [_result("A", 0.6), _result("B", 0.25), _result("C", 0.15)]

    feedback_rows = []
    feedback_rows.extend(_feedback("A", "B", now - timedelta(days=180)) for _ in range(20))
    feedback_rows.extend(_feedback("A", "C", now - timedelta(days=1)) for _ in range(20))

    reranked = service.rerank_with_feedback(
        results=results,
        feedback_rows=feedback_rows,
        raw_feedback_count=40,
        now=now,
    )

    assert _score_for(reranked, "C") > _score_for(reranked, "B")


def test_score_shift_capped():
    now = datetime(2026, 2, 27, tzinfo=timezone.utc)
    service = PersonalizationService(
        min_feedback_tags=20,
        half_life_days=30,
        max_relative_shift=0.35,
        max_absolute_shift=0.2,
    )
    results = [_result("A", 0.95), _result("B", 0.03), _result("C", 0.02)]
    feedback_rows = [_feedback("A", "B", now - timedelta(hours=1)) for _ in range(200)]

    reranked = service.rerank_with_feedback(
        results=results,
        feedback_rows=feedback_rows,
        raw_feedback_count=200,
        now=now,
    )

    original_a = _score_for(results, "A")
    reranked_a = _score_for(reranked, "A")

    assert (original_a - reranked_a) <= 0.2 + 1e-9


def test_video_consensus_requires_weighted_minimum_feedback_tags():
    now = datetime(2026, 12, 30, tzinfo=timezone.utc)
    service = PersonalizationService(min_feedback_tags=20)
    results = [_result("Hairy Woodpecker", 0.55), _result("Downy Woodpecker", 0.35), _result("Northern Flicker", 0.10)]

    # Twenty video consensus rows have lower weight than twenty owner corrections, so they stay inactive.
    twenty_video = [
        _feedback(
            "Hairy Woodpecker", "Downy Woodpecker", now - timedelta(days=1), source=FEEDBACK_SOURCE_VIDEO_CONSENSUS
        )
        for _ in range(20)
    ]
    assert service.rerank_with_feedback(results=results, feedback_rows=twenty_video, now=now) == results

    # Once effective weighted feedback clears min_feedback_tags, video consensus shifts toward the video answer.
    sixty_video = [
        _feedback(
            "Hairy Woodpecker", "Downy Woodpecker", now - timedelta(days=1), source=FEEDBACK_SOURCE_VIDEO_CONSENSUS
        )
        for _ in range(60)
    ]
    reranked = service.rerank_with_feedback(results=results, feedback_rows=sixty_video, now=now)
    assert reranked[0]["label"] == "Downy Woodpecker"
    assert _score_for(reranked, "Downy Woodpecker") > _score_for(reranked, "Hairy Woodpecker")


def test_manual_tag_outweighs_video_consensus_in_competition_and_shift_magnitude():
    now = datetime(2026, 12, 30, tzinfo=timezone.utc)
    service = PersonalizationService(min_feedback_tags=20)
    results = [_result("A", 0.60), _result("B", 0.20), _result("C", 0.20)]

    # Ten manual tags (weight 10.0) outweigh twenty video consensus rows (weight 7.0).
    competing = [
        *(_feedback("A", "B", now - timedelta(days=1), source=FEEDBACK_SOURCE_MANUAL_TAG) for _ in range(10)),
        *(_feedback("A", "C", now - timedelta(days=1), source=FEEDBACK_SOURCE_VIDEO_CONSENSUS) for _ in range(30)),
    ]
    # Add 10 manual tags for a different pair so effective count clears 20 regardless.
    competing.extend(_feedback("Z", "Y", now - timedelta(days=1), source=FEEDBACK_SOURCE_MANUAL_TAG) for _ in range(10))
    # Even 10 manual vs 20 video (10.0 > 7.0): check exact 10 vs 20.
    ten_vs_twenty = [
        *(_feedback("A", "B", now - timedelta(days=1), source=FEEDBACK_SOURCE_MANUAL_TAG) for _ in range(10)),
        *(_feedback("A", "C", now - timedelta(days=1), source=FEEDBACK_SOURCE_VIDEO_CONSENSUS) for _ in range(20)),
        *(_feedback("Z", "Y", now - timedelta(days=1), source=FEEDBACK_SOURCE_MANUAL_TAG) for _ in range(10)),
    ]
    comp_reranked = service.rerank_with_feedback(results=results, feedback_rows=ten_vs_twenty, now=now)
    assert _score_for(comp_reranked, "B") > _score_for(comp_reranked, "C")

    # Solo video shift is strictly smaller than solo manual shift and stays within existing caps.
    manual_only = [_feedback("A", "B", now - timedelta(hours=1), source=FEEDBACK_SOURCE_MANUAL_TAG) for _ in range(60)]
    video_only = [
        _feedback("A", "B", now - timedelta(hours=1), source=FEEDBACK_SOURCE_VIDEO_CONSENSUS) for _ in range(60)
    ]
    manual_reranked = service.rerank_with_feedback(results=results, feedback_rows=manual_only, now=now)
    video_reranked = service.rerank_with_feedback(results=results, feedback_rows=video_only, now=now)
    manual_shift = _score_for(results, "A") - _score_for(manual_reranked, "A")
    video_shift = _score_for(results, "A") - _score_for(video_reranked, "A")
    assert 0.0 < video_shift < manual_shift <= 0.2 + 1e-9


def test_wrong_video_consensus_cannot_exceed_caps_and_agreements_never_weaken_owner():
    now = datetime(2026, 12, 30, tzinfo=timezone.utc)
    service = PersonalizationService(
        min_feedback_tags=20,
        half_life_days=30,
        max_relative_shift=0.35,
        max_absolute_shift=0.2,
    )
    high_conf = [_result("A", 0.95), _result("B", 0.03), _result("C", 0.02)]
    wrong_video = [
        _feedback("A", "B", now - timedelta(hours=1), source=FEEDBACK_SOURCE_VIDEO_CONSENSUS) for _ in range(500)
    ]
    reranked_wrong = service.rerank_with_feedback(results=high_conf, feedback_rows=wrong_video, now=now)
    assert (_score_for(high_conf, "A") - _score_for(reranked_wrong, "A")) < 0.2
    assert reranked_wrong[0]["label"] == "A"

    # Adding agreeing video rows must never weaken a manual-established shift.
    manual_rows = [_feedback("A", "B", now - timedelta(days=1), source=FEEDBACK_SOURCE_MANUAL_TAG) for _ in range(20)]
    manual_plus_video = manual_rows + [
        _feedback("A", "B", now - timedelta(days=1), source=FEEDBACK_SOURCE_VIDEO_CONSENSUS) for _ in range(40)
    ]
    results = [_result("A", 0.60), _result("B", 0.30), _result("C", 0.10)]
    only_manual_b = _score_for(service.rerank_with_feedback(results=results, feedback_rows=manual_rows, now=now), "B")
    combined_b = _score_for(
        service.rerank_with_feedback(results=results, feedback_rows=manual_plus_video, now=now), "B"
    )
    assert combined_b >= only_manual_b - 1e-12


def test_video_consensus_respects_decay_event_precedence_and_source_filter():
    now = datetime(2026, 12, 30, tzinfo=timezone.utc)
    service = PersonalizationService(min_feedback_tags=20, half_life_days=30)
    results = [_result("A", 0.60), _result("B", 0.25), _result("C", 0.15)]

    # Recent video consensus outweighs stale video consensus.
    decayed_video = [
        *(_feedback("A", "B", now - timedelta(days=180), source=FEEDBACK_SOURCE_VIDEO_CONSENSUS) for _ in range(30)),
        *(_feedback("A", "C", now - timedelta(days=1), source=FEEDBACK_SOURCE_VIDEO_CONSENSUS) for _ in range(30)),
    ]
    reranked_decay = service.rerank_with_feedback(results=results, feedback_rows=decayed_video, now=now)
    assert _score_for(reranked_decay, "C") > _score_for(reranked_decay, "B")

    # If both sources exist for the same frigate_event, manual_tag takes precedence and video_consensus is ignored.
    same_event_rows = [
        *(
            _feedback("A", "B", now - timedelta(days=1), source=FEEDBACK_SOURCE_MANUAL_TAG, frigate_event=f"e-{i}")
            for i in range(20)
        ),
        *(
            _feedback("A", "C", now - timedelta(days=1), source=FEEDBACK_SOURCE_VIDEO_CONSENSUS, frigate_event=f"e-{i}")
            for i in range(20)
        ),
    ]
    reranked_precedence = service.rerank_with_feedback(results=results, feedback_rows=same_event_rows, now=now)
    assert _score_for(reranked_precedence, "C") == pytest.approx(0.15, abs=1e-9)
    assert _score_for(reranked_precedence, "B") > 0.25

    # Filtering allowed_sources to manual_tag ignores video_consensus rows completely.
    video_only = [
        _feedback("A", "B", now - timedelta(days=1), source=FEEDBACK_SOURCE_VIDEO_CONSENSUS) for _ in range(60)
    ]
    assert (
        service.rerank_with_feedback(
            results=results,
            feedback_rows=video_only,
            now=now,
            allowed_sources=(FEEDBACK_SOURCE_MANUAL_TAG,),
        )
        == results
    )


def test_manual_only_rerank_is_byte_for_byte_identical_to_prior_baseline():
    """Manual-only shifts must keep exact full-cap behavior even with 1 fresh tag or 20 aged tags."""
    now = datetime(2026, 12, 30, tzinfo=timezone.utc)
    service = PersonalizationService(
        min_feedback_tags=20,
        half_life_days=30,
        max_relative_shift=0.35,
        max_absolute_shift=0.2,
    )
    results = [_result("A", 0.60), _result("B", 0.25), _result("C", 0.15)]
    expected_transferable = min(0.2, 0.60 * 0.35)  # 0.20 exactly

    # Case 1: 1 fresh manual tag on A -> B (plus 19 on another species to clear min_feedback_tags).
    one_fresh = [
        _feedback("A", "B", now, source=FEEDBACK_SOURCE_MANUAL_TAG),
        *(_feedback("Z", "Y", now, source=FEEDBACK_SOURCE_MANUAL_TAG) for _ in range(19)),
    ]
    reranked_one = service.rerank_with_feedback(results=results, feedback_rows=one_fresh, now=now)
    assert _score_for(reranked_one, "A") == pytest.approx(0.60 - expected_transferable, abs=1e-12)
    assert _score_for(reranked_one, "B") == pytest.approx(0.25 + expected_transferable, abs=1e-12)

    # Case 2: 20 aged 90-day manual tags on A -> B (decayed sum = 20 * 0.125 = 2.5).
    twenty_aged = [_feedback("A", "B", now - timedelta(days=90), source=FEEDBACK_SOURCE_MANUAL_TAG) for _ in range(20)]
    reranked_aged = service.rerank_with_feedback(results=results, feedback_rows=twenty_aged, now=now)
    assert _score_for(reranked_aged, "A") == pytest.approx(0.60 - expected_transferable, abs=1e-12)
    assert _score_for(reranked_aged, "B") == pytest.approx(0.25 + expected_transferable, abs=1e-12)


def test_video_consensus_never_outvotes_or_opposes_even_a_single_owner_tag():
    now = datetime(2026, 12, 30, tzinfo=timezone.utc)
    service = PersonalizationService(
        min_feedback_tags=20,
        half_life_days=30,
        max_relative_shift=0.35,
        max_absolute_shift=0.2,
    )
    results = [_result("A", 0.60), _result("B", 0.20), _result("C", 0.20)]

    # Even 3 or 50 video consensus rows (A -> C) must never outvote 1 owner tag (A -> B).
    one_manual_vs_many_video = [
        _feedback("A", "B", now - timedelta(days=1), source=FEEDBACK_SOURCE_MANUAL_TAG),
        *(_feedback("A", "C", now - timedelta(days=1), source=FEEDBACK_SOURCE_VIDEO_CONSENSUS) for _ in range(50)),
        *(_feedback("Z", "Y", now - timedelta(days=1), source=FEEDBACK_SOURCE_MANUAL_TAG) for _ in range(19)),
    ]
    reranked = service.rerank_with_feedback(results=results, feedback_rows=one_manual_vs_many_video, now=now)
    assert _score_for(reranked, "B") == pytest.approx(0.40, abs=1e-12)
    assert _score_for(reranked, "C") == pytest.approx(0.20, abs=1e-12)
    assert _score_for(reranked, "A") == pytest.approx(0.40, abs=1e-12)

    # Even when the owner's manual correction targets a species outside current top-K candidates,
    # video consensus must not oppose the owner's correction on the same predicted label.
    owner_outside_topk = [
        _feedback("A", "D", now - timedelta(days=1), source=FEEDBACK_SOURCE_MANUAL_TAG),
        *(_feedback("A", "C", now - timedelta(days=1), source=FEEDBACK_SOURCE_VIDEO_CONSENSUS) for _ in range(60)),
        *(_feedback("Z", "Y", now - timedelta(days=1), source=FEEDBACK_SOURCE_MANUAL_TAG) for _ in range(19)),
    ]
    reranked_outside = service.rerank_with_feedback(results=results, feedback_rows=owner_outside_topk, now=now)
    assert reranked_outside == results

    # Video consensus still teaches a different predicted label that has no owner corrections.
    other_species = [
        *(_feedback("Z", "Y", now - timedelta(days=1), source=FEEDBACK_SOURCE_MANUAL_TAG) for _ in range(10)),
        *(_feedback("A", "B", now - timedelta(days=1), source=FEEDBACK_SOURCE_VIDEO_CONSENSUS) for _ in range(30)),
    ]
    reranked_other = service.rerank_with_feedback(results=results, feedback_rows=other_species, now=now)
    assert _score_for(reranked_other, "B") == pytest.approx(0.20 + 0.20 * 0.65, abs=1e-12)
    assert _score_for(reranked_other, "A") == pytest.approx(0.60 - 0.20 * 0.65, abs=1e-12)
