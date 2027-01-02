"""Pure tests for the video-consensus personalization feedback eligibility gate."""

import math

import pytest

from app.services.video_classification_policy import (
    VIDEO_FEEDBACK_MIN_CONFIDENCE,
    VIDEO_FEEDBACK_MIN_SUPPORTING_FRAMES,
    VIDEO_FEEDBACK_MIN_SUPPORT_RATIO,
    VideoConsensusFeedbackEvidence,
    extract_video_consensus_evidence,
    qualifies_for_video_consensus_feedback,
)


def test_accepts_clear_multi_frame_consensus_above_floor():
    evidence = VideoConsensusFeedbackEvidence(
        supporting_frames=3,
        confident_frames=3,
        support_ratio=1.0,
        score=0.84,
        outcome="accepted",
    )
    ok, reason = qualifies_for_video_consensus_feedback(evidence, min_confidence_floor=0.70)
    assert ok is True
    assert reason == "accepted"


def test_accepts_75_percent_agreement_with_at_least_three_supporting_frames():
    evidence = VideoConsensusFeedbackEvidence(
        supporting_frames=3,
        confident_frames=4,
        support_ratio=0.75,
        score=0.78,
        outcome="accepted",
    )
    ok, reason = qualifies_for_video_consensus_feedback(evidence, min_confidence_floor=0.70)
    assert ok is True
    assert reason == "accepted"


@pytest.mark.parametrize(
    ("supporting", "confident", "expected_reason"),
    [
        (1, 1, "insufficient_supporting_frames"),
        (2, 2, "insufficient_supporting_frames"),
        (2, 3, "insufficient_supporting_frames"),
        (3, 5, "weak_majority"),
        (4, 6, "weak_majority"),
        (5, 7, "weak_majority"),
    ],
)
def test_rejects_single_frame_two_frame_and_weak_majority_consensus(
    supporting: int,
    confident: int,
    expected_reason: str,
):
    evidence = VideoConsensusFeedbackEvidence(
        supporting_frames=supporting,
        confident_frames=confident,
        support_ratio=supporting / confident,
        score=0.91,
        outcome="accepted",
    )
    ok, reason = qualifies_for_video_consensus_feedback(evidence, min_confidence_floor=0.70)
    assert ok is False
    assert reason == expected_reason


def test_rejects_missing_evidence_and_abstention_and_rerank_overturn():
    assert qualifies_for_video_consensus_feedback(None, min_confidence_floor=0.70) == (False, "missing_evidence")

    abstained = VideoConsensusFeedbackEvidence(
        supporting_frames=4,
        confident_frames=4,
        support_ratio=1.0,
        score=0.90,
        outcome="abstained",
    )
    assert qualifies_for_video_consensus_feedback(abstained, min_confidence_floor=0.70) == (False, "abstained")

    reranked = VideoConsensusFeedbackEvidence(
        supporting_frames=4,
        confident_frames=4,
        support_ratio=1.0,
        score=0.90,
        outcome="accepted",
        personalized_rerank_overturned=True,
    )
    assert qualifies_for_video_consensus_feedback(reranked, min_confidence_floor=0.70) == (
        False,
        "personalized_rerank_overturned",
    )


def test_enforces_confidence_floor_and_rejects_non_finite_scores():
    base = VideoConsensusFeedbackEvidence(
        supporting_frames=4,
        confident_frames=4,
        support_ratio=1.0,
        score=0.69,
        outcome="accepted",
    )
    assert qualifies_for_video_consensus_feedback(base, min_confidence_floor=0.50) == (
        False,
        "below_confidence_floor",
    )

    above_default_below_configured = VideoConsensusFeedbackEvidence(
        supporting_frames=4,
        confident_frames=4,
        support_ratio=1.0,
        score=0.80,
        outcome="accepted",
    )
    assert qualifies_for_video_consensus_feedback(above_default_below_configured, min_confidence_floor=0.85) == (
        False,
        "below_confidence_floor",
    )

    nan_score = VideoConsensusFeedbackEvidence(
        supporting_frames=4,
        confident_frames=4,
        support_ratio=1.0,
        score=math.nan,
        outcome="accepted",
    )
    assert qualifies_for_video_consensus_feedback(nan_score, min_confidence_floor=0.70) == (
        False,
        "below_confidence_floor",
    )


def test_extract_video_consensus_evidence_from_result_and_diagnostics():
    assert VIDEO_FEEDBACK_MIN_SUPPORTING_FRAMES >= 3
    assert VIDEO_FEEDBACK_MIN_SUPPORT_RATIO >= 0.75
    assert VIDEO_FEEDBACK_MIN_CONFIDENCE >= 0.70

    # Snapshot fallback result has no temporal fields.
    assert extract_video_consensus_evidence({"label": "Downy Woodpecker", "score": 0.92}) is None

    # Result with temporal consensus fields extracts cleanly.
    extracted = extract_video_consensus_evidence(
        {
            "label": "Downy Woodpecker",
            "score": 0.88,
            "input_source": "frigate_hint_crop",
            "temporal_supporting_frames": 4,
            "temporal_confident_frames": 5,
            "temporal_support_ratio": 0.8,
        },
        video_diagnostics={"outcome": "accepted"},
    )
    assert extracted == VideoConsensusFeedbackEvidence(
        supporting_frames=4,
        confident_frames=5,
        support_ratio=pytest.approx(0.8),
        score=0.88,
        outcome="accepted",
        personalized_rerank_overturned=False,
    )

    # Diagnostics-only extraction works when a caller provides diagnostics + source.
    from_diag = extract_video_consensus_evidence(
        None,
        video_diagnostics={
            "outcome": "accepted",
            "sources": {
                "frigate_hint_crop": {
                    "reason": "accepted",
                    "confident_frames": 4,
                    "top_candidates": [
                        {
                            "label": "Downy Woodpecker",
                            "supporting_frames": 3,
                            "support_ratio": 0.75,
                            "median_score": 0.82,
                        }
                    ],
                }
            },
        },
        video_input_source="frigate_hint_crop",
        video_score=0.82,
    )
    assert from_diag is not None
    assert qualifies_for_video_consensus_feedback(from_diag, min_confidence_floor=0.70) == (True, "accepted")

    # Abstained diagnostics always mark outcome='abstained'.
    abstained = extract_video_consensus_evidence(
        {
            "score": 0.88,
            "temporal_supporting_frames": 4,
            "temporal_confident_frames": 4,
        },
        video_diagnostics={"outcome": "abstained"},
    )
    assert abstained is not None
    assert abstained.outcome == "abstained"
    assert qualifies_for_video_consensus_feedback(abstained, min_confidence_floor=0.70) == (False, "abstained")


def test_confidence_floor_uses_raw_consensus_median_not_reranked_score():
    # Raw consensus median 0.62 was boosted to 0.82 by manual personalization; floor must check 0.62.
    from_raw_field = extract_video_consensus_evidence(
        {
            "label": "Downy Woodpecker",
            "score": 0.82,
            "temporal_raw_score": 0.62,
            "temporal_supporting_frames": 4,
            "temporal_confident_frames": 4,
            "temporal_support_ratio": 1.0,
        },
        video_diagnostics={"outcome": "accepted"},
        video_score=0.82,
    )
    assert from_raw_field is not None
    assert from_raw_field.score == pytest.approx(0.62)
    assert qualifies_for_video_consensus_feedback(from_raw_field, min_confidence_floor=0.70) == (
        False,
        "below_confidence_floor",
    )

    # Even without temporal_raw_score on the dict, diagnostics median_score takes precedence over reranked video_score.
    from_diag_median = extract_video_consensus_evidence(
        {
            "label": "Downy Woodpecker",
            "score": 0.82,
            "input_source": "frigate_hint_crop",
            "temporal_supporting_frames": 4,
            "temporal_confident_frames": 4,
            "temporal_support_ratio": 1.0,
        },
        video_diagnostics={
            "outcome": "accepted",
            "sources": {
                "frigate_hint_crop": {
                    "reason": "accepted",
                    "confident_frames": 4,
                    "top_candidates": [
                        {
                            "label": "Downy Woodpecker",
                            "supporting_frames": 4,
                            "support_ratio": 1.0,
                            "median_score": 0.62,
                        }
                    ],
                }
            },
        },
        video_input_source="frigate_hint_crop",
        video_score=0.82,
    )
    assert from_diag_median is not None
    assert from_diag_median.score == pytest.approx(0.62)
    assert qualifies_for_video_consensus_feedback(from_diag_median, min_confidence_floor=0.70) == (
        False,
        "below_confidence_floor",
    )


def test_whole_view_video_input_never_qualifies_for_video_consensus_feedback():
    by_arg = extract_video_consensus_evidence(
        {
            "label": "Downy Woodpecker",
            "score": 0.90,
            "temporal_supporting_frames": 4,
            "temporal_confident_frames": 4,
            "temporal_support_ratio": 1.0,
        },
        video_diagnostics={"outcome": "accepted"},
        video_input_source="full_frame",
        video_score=0.90,
    )
    assert qualifies_for_video_consensus_feedback(by_arg, min_confidence_floor=0.70) == (
        False,
        "whole_view_video",
    )

    by_result_flag = extract_video_consensus_evidence(
        {
            "label": "Downy Woodpecker",
            "score": 0.90,
            "input_source": "video_evidence_full_frame",
            "input_is_cropped": False,
            "temporal_supporting_frames": 4,
            "temporal_confident_frames": 4,
            "temporal_support_ratio": 1.0,
        },
        video_diagnostics={"outcome": "accepted"},
        video_score=0.90,
    )
    assert qualifies_for_video_consensus_feedback(by_result_flag, min_confidence_floor=0.70) == (
        False,
        "whole_view_video",
    )

    by_diag_source = extract_video_consensus_evidence(
        {
            "label": "Downy Woodpecker",
            "score": 0.90,
        },
        video_diagnostics={
            "outcome": "accepted",
            "sources": {
                "full_frame": {
                    "reason": "accepted",
                    "confident_frames": 4,
                    "top_candidates": [
                        {
                            "label": "Downy Woodpecker",
                            "supporting_frames": 4,
                            "support_ratio": 1.0,
                            "median_score": 0.90,
                        }
                    ],
                }
            },
        },
        video_score=0.90,
    )
    assert qualifies_for_video_consensus_feedback(by_diag_source, min_confidence_floor=0.70) == (
        False,
        "whole_view_video",
    )
