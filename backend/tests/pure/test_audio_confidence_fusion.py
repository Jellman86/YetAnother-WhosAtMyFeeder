"""Pure unit tests for explainable BirdNET-Go audio+visual confidence fusion."""

import math
import pytest

from app.services.audio.confidence_fusion import (
    FUSION_FORMULA_VERSION,
    MAX_AGREEMENT_BOOST,
    MAX_DISAGREEMENT_PENALTY,
    VISUAL_FLOOR,
    AudioCallEvidence,
    VisualEvidence,
    classify_sensor_link,
    compute_confidence_fusion,
    temporal_proximity_weight,
)


def _visual(
    *,
    score: float = 0.72,
    species_id: int | None = 101,
    display_name: str = "European Robin",
    category_name: str | None = "Erithacus rubecula",
    scientific_name: str | None = "Erithacus rubecula",
    common_name: str | None = "European Robin",
    is_unknown: bool = False,
    manual_tagged: bool = False,
) -> VisualEvidence:
    return VisualEvidence(
        score=score,
        species_id=species_id,
        display_name=display_name,
        category_name=category_name,
        scientific_name=scientific_name,
        common_name=common_name,
        is_unknown=is_unknown,
        manual_tagged=manual_tagged,
    )


def _call(
    *,
    species: str = "European Robin",
    scientific_name: str | None = "Erithacus rubecula",
    species_id: int | None = 101,
    confidence: float = 0.90,
    offset_seconds: int = 10,
    birdnet_id: int | None = 1001,
    sensor_id: str | None = "BirdCam",
    source_name: str | None = "BirdCam",
) -> AudioCallEvidence:
    return AudioCallEvidence(
        species=species,
        scientific_name=scientific_name,
        species_id=species_id,
        confidence=confidence,
        offset_seconds=offset_seconds,
        birdnet_id=birdnet_id,
        sensor_id=sensor_id,
        source_name=source_name,
    )


def test_matching_audio_boosts_within_bounds_and_preserves_provenance():
    result = compute_confidence_fusion(
        visual=_visual(score=0.72),
        calls=[_call(confidence=0.90, offset_seconds=15)],
        mapping_value="BirdCam",
        window_seconds=300,
    )

    assert result.formula_version == FUSION_FORMULA_VERSION
    assert result.agreement_state == "agreement"
    assert result.visual_score == 0.72
    assert result.audio_score == 0.90
    assert result.fused_score > 0.72
    assert result.fused_score <= 0.99
    assert 0.0 < result.score_delta <= MAX_AGREEMENT_BOOST
    assert math.isclose(result.fused_score, result.visual_score + result.score_delta, abs_tol=1e-12)
    assert result.factors.match_basis == "species_id"
    assert result.factors.sensor_link_quality == "explicit"
    assert result.factors.sensor_link_weight == 1.0
    assert result.factors.time_delta_seconds == 15
    assert result.explanation_code == "agreement_boosted"
    assert result.selected_call is not None
    assert result.selected_call.confidence == 0.90


def test_canonical_species_id_matches_across_taxonomic_rename():
    """Corvus monedula and Coloeus monedula sharing species_id match canonically."""
    visual = _visual(
        score=0.70,
        species_id=555,
        display_name="Western Jackdaw",
        category_name="Coloeus monedula",
        scientific_name="Coloeus monedula",
        common_name="Western Jackdaw",
    )
    call = _call(
        species="Eurasian Jackdaw",
        scientific_name="Corvus monedula",
        species_id=555,
        confidence=0.88,
        offset_seconds=-5,
    )

    result = compute_confidence_fusion(visual=visual, calls=[call], mapping_value="mic-1", window_seconds=300)

    assert result.agreement_state == "agreement"
    assert result.factors.match_basis == "species_id"
    assert result.score_delta > 0.0


def test_distinct_canonical_species_ids_never_collide_on_alias_text():
    visual = _visual(score=0.74, species_id=101, display_name="Robin", scientific_name="Erithacus rubecula")
    call = _call(
        species="Robin", scientific_name="Turdus migratorius", species_id=202, confidence=0.92, offset_seconds=5
    )

    result = compute_confidence_fusion(visual=visual, calls=[call], mapping_value="mic-1", window_seconds=300)

    assert result.agreement_state == "disagreement"
    assert result.factors.match_basis == "none"
    assert result.score_delta < 0.0


def test_species_name_fallback_matches_when_species_id_absent():
    visual = _visual(score=0.70, species_id=None, scientific_name="Cyanistes caeruleus", common_name="Blue Tit")
    call = _call(
        species="Blaumeise", scientific_name="Cyanistes caeruleus", species_id=None, confidence=0.85, offset_seconds=0
    )

    result = compute_confidence_fusion(visual=visual, calls=[call], mapping_value="mic-1", window_seconds=300)

    assert result.agreement_state == "agreement"
    assert result.factors.match_basis == "species_name"
    assert result.score_delta > 0.0


def test_disagreement_applies_small_bounded_caution_without_overriding_identity():
    borderline = compute_confidence_fusion(
        visual=_visual(score=0.50),
        calls=[
            _call(
                species="Blue Tit",
                scientific_name="Cyanistes caeruleus",
                species_id=202,
                confidence=0.95,
                offset_seconds=0,
            )
        ],
        mapping_value="BirdCam",
        window_seconds=300,
    )
    clear_photo = compute_confidence_fusion(
        visual=_visual(score=0.90),
        calls=[
            _call(
                species="Blue Tit",
                scientific_name="Cyanistes caeruleus",
                species_id=202,
                confidence=0.95,
                offset_seconds=0,
            )
        ],
        mapping_value="BirdCam",
        window_seconds=300,
    )

    assert borderline.agreement_state == "disagreement"
    assert -MAX_DISAGREEMENT_PENALTY <= borderline.score_delta < 0.0
    assert borderline.fused_score < borderline.visual_score
    assert borderline.explanation_code == "disagreement_discounted"

    # A clear visual capture in a multi-bird garden receives only a tiny nudge (< 2 pp).
    assert clear_photo.agreement_state == "disagreement"
    assert -0.02 <= clear_photo.score_delta < 0.0
    assert clear_photo.fused_score > 0.88


def test_matching_call_takes_precedence_over_other_species_in_same_window():
    calls = [
        _call(
            species="Blue Tit", scientific_name="Cyanistes caeruleus", species_id=202, confidence=0.98, offset_seconds=1
        ),
        _call(
            species="European Robin",
            scientific_name="Erithacus rubecula",
            species_id=101,
            confidence=0.80,
            offset_seconds=20,
        ),
    ]
    result = compute_confidence_fusion(
        visual=_visual(score=0.72),
        calls=calls,
        mapping_value="BirdCam",
        window_seconds=300,
    )

    assert result.agreement_state == "agreement"
    assert result.score_delta > 0.0
    assert result.factors.other_species_heard_count == 1
    assert result.selected_call is not None
    assert result.selected_call.species == "European Robin"


def test_distant_in_time_audio_decays_smoothly_to_zero_at_window_edge():
    close = compute_confidence_fusion(
        visual=_visual(score=0.72),
        calls=[_call(confidence=0.90, offset_seconds=10)],
        mapping_value="BirdCam",
        window_seconds=300,
    )
    mid = compute_confidence_fusion(
        visual=_visual(score=0.72),
        calls=[_call(confidence=0.90, offset_seconds=150)],
        mapping_value="BirdCam",
        window_seconds=300,
    )
    edge = compute_confidence_fusion(
        visual=_visual(score=0.72),
        calls=[_call(confidence=0.90, offset_seconds=300)],
        mapping_value="BirdCam",
        window_seconds=300,
    )
    outside = compute_confidence_fusion(
        visual=_visual(score=0.72),
        calls=[_call(confidence=0.90, offset_seconds=301)],
        mapping_value="BirdCam",
        window_seconds=300,
    )

    assert close.fused_score > mid.fused_score > edge.fused_score
    assert math.isclose(mid.factors.temporal_weight, 0.5, abs_tol=1e-9)
    assert edge.agreement_state == "agreement"
    assert edge.factors.temporal_weight == 0.0
    assert edge.score_delta == 0.0
    assert edge.explanation_code == "agreement_edge_of_window"
    assert outside.agreement_state == "no_audio"
    assert outside.score_delta == 0.0


def test_sensor_link_quality_distinguishes_explicit_wildcard_and_unmapped():
    assert classify_sensor_link("BirdCam") == ("explicit", 1.0)
    assert classify_sensor_link("rtsp_1, rtsp_2") == ("explicit", 1.0)
    assert classify_sensor_link("*") == ("wildcard", 0.65)
    assert classify_sensor_link("BirdCam, *") == ("wildcard", 0.65)
    assert classify_sensor_link(None) == ("unmapped", 0.0)
    assert classify_sensor_link("   ") == ("unmapped", 0.0)

    explicit = compute_confidence_fusion(
        visual=_visual(score=0.72),
        calls=[_call(confidence=0.90, offset_seconds=10)],
        mapping_value="BirdCam",
        window_seconds=300,
    )
    wildcard = compute_confidence_fusion(
        visual=_visual(score=0.72),
        calls=[_call(confidence=0.90, offset_seconds=10)],
        mapping_value="*",
        window_seconds=300,
    )
    unmapped = compute_confidence_fusion(
        visual=_visual(score=0.72),
        calls=[],
        mapping_value=None,
        window_seconds=300,
        suppressed_by_mapping=2,
    )

    assert explicit.fused_score > wildcard.fused_score > unmapped.fused_score
    assert wildcard.factors.sensor_link_quality == "wildcard"
    assert unmapped.agreement_state == "unmapped_sensor"
    assert unmapped.score_delta == 0.0
    assert unmapped.fused_score == 0.72
    assert unmapped.factors.suppressed_by_mapping == 2
    assert unmapped.explanation_code == "unmapped_sensor_with_suppressed"


def test_missing_audio_silence_is_strictly_neutral():
    result = compute_confidence_fusion(
        visual=_visual(score=0.68),
        calls=[],
        mapping_value="BirdCam",
        window_seconds=300,
    )

    assert result.agreement_state == "no_audio"
    assert result.fused_score == 0.68
    assert result.score_delta == 0.0
    assert result.audio_score is None
    assert result.selected_call is None
    assert result.explanation_code == "no_audio"


@pytest.mark.parametrize("low_score", [0.0, 0.10, 0.20, VISUAL_FLOOR])
def test_strong_audio_cannot_rubber_stamp_very_low_visual_scores(low_score: float):
    result = compute_confidence_fusion(
        visual=_visual(score=low_score),
        calls=[_call(confidence=1.0, offset_seconds=0)],
        mapping_value="BirdCam",
        window_seconds=300,
    )

    assert result.agreement_state == "agreement"
    assert result.factors.visual_gate == 0.0
    assert result.score_delta == 0.0
    assert result.fused_score == low_score
    assert result.factors.boost_cap_reason == "visual_floor"
    assert result.explanation_code == "agreement_visual_floor"


def test_extreme_high_visual_scores_stay_bounded_and_never_inflate_to_certainty():
    near_cap = compute_confidence_fusion(
        visual=_visual(score=0.95),
        calls=[_call(confidence=1.0, offset_seconds=0)],
        mapping_value="BirdCam",
        window_seconds=300,
    )
    at_cap = compute_confidence_fusion(
        visual=_visual(score=0.99),
        calls=[_call(confidence=1.0, offset_seconds=0)],
        mapping_value="BirdCam",
        window_seconds=300,
    )
    above_cap = compute_confidence_fusion(
        visual=_visual(score=0.995),
        calls=[_call(confidence=1.0, offset_seconds=0)],
        mapping_value="BirdCam",
        window_seconds=300,
    )

    assert 0.95 < near_cap.fused_score < 0.99
    assert at_cap.fused_score == 0.99
    assert at_cap.score_delta == 0.0
    assert at_cap.explanation_code == "agreement_at_ceiling"
    assert above_cap.fused_score == 0.995
    assert above_cap.score_delta == 0.0


def test_monotonicity_and_boundedness_across_full_visual_range():
    grid = [i / 100.0 for i in range(101)]

    for mode in ("agreement", "disagreement", "no_audio"):
        calls = (
            [_call(confidence=0.95, offset_seconds=5)]
            if mode == "agreement"
            else [
                _call(
                    species="Blue Tit",
                    scientific_name="Cyanistes caeruleus",
                    species_id=202,
                    confidence=0.95,
                    offset_seconds=5,
                )
            ]
            if mode == "disagreement"
            else []
        )
        previous = -1.0
        for v in grid:
            res = compute_confidence_fusion(
                visual=_visual(score=v),
                calls=calls,
                mapping_value="BirdCam",
                window_seconds=300,
            )
            assert 0.0 <= res.fused_score <= 1.0
            assert res.fused_score > previous, f"Non-monotonic in {mode} at v={v}: {res.fused_score} <= {previous}"
            if mode == "agreement":
                assert 0.0 <= res.score_delta <= MAX_AGREEMENT_BOOST + 1e-12
            elif mode == "disagreement":
                assert -MAX_DISAGREEMENT_PENALTY - 1e-12 <= res.score_delta <= 0.0
            else:
                assert res.score_delta == 0.0
            previous = res.fused_score


def test_repeated_calls_do_not_compound_boost_beyond_single_best_call():
    single = compute_confidence_fusion(
        visual=_visual(score=0.70),
        calls=[_call(confidence=0.88, offset_seconds=10, birdnet_id=1)],
        mapping_value="BirdCam",
        window_seconds=300,
    )
    repeated = compute_confidence_fusion(
        visual=_visual(score=0.70),
        calls=[_call(confidence=0.88, offset_seconds=10, birdnet_id=i) for i in range(1, 15)],
        mapping_value="BirdCam",
        window_seconds=300,
    )

    assert repeated.fused_score == single.fused_score
    assert repeated.score_delta == single.score_delta


def test_manual_tagged_owner_confirmation_is_never_adjusted():
    matching = compute_confidence_fusion(
        visual=_visual(score=0.62, manual_tagged=True),
        calls=[_call(confidence=0.98, offset_seconds=2)],
        mapping_value="BirdCam",
        window_seconds=300,
    )
    conflicting = compute_confidence_fusion(
        visual=_visual(score=0.62, manual_tagged=True),
        calls=[
            _call(
                species="Blue Tit",
                scientific_name="Cyanistes caeruleus",
                species_id=202,
                confidence=0.98,
                offset_seconds=2,
            )
        ],
        mapping_value="BirdCam",
        window_seconds=300,
    )
    silent = compute_confidence_fusion(
        visual=_visual(score=0.62, manual_tagged=True),
        calls=[],
        mapping_value="BirdCam",
        window_seconds=300,
    )

    for res in (matching, conflicting, silent):
        assert res.agreement_state == "owner_confirmed"
        assert res.manual_tagged is True
        assert res.fused_score == 0.62
        assert res.score_delta == 0.0
    assert matching.explanation_code == "owner_confirmed_with_match"
    assert conflicting.explanation_code == "owner_confirmed_with_other"
    assert silent.explanation_code == "owner_confirmed"


def test_unknown_visual_never_boosts_or_penalizes():
    with_audio = compute_confidence_fusion(
        visual=_visual(
            score=0.45,
            species_id=None,
            display_name="Unknown Bird",
            scientific_name=None,
            common_name=None,
            is_unknown=True,
        ),
        calls=[_call(confidence=0.95, offset_seconds=0)],
        mapping_value="BirdCam",
        window_seconds=300,
    )
    without_audio = compute_confidence_fusion(
        visual=_visual(
            score=0.45,
            species_id=None,
            display_name="Unknown Bird",
            scientific_name=None,
            common_name=None,
            is_unknown=True,
        ),
        calls=[],
        mapping_value="BirdCam",
        window_seconds=300,
    )

    assert with_audio.agreement_state == "unknown_visual"
    assert with_audio.fused_score == 0.45
    assert with_audio.score_delta == 0.0
    assert with_audio.explanation_code == "unknown_visual_with_audio"
    assert with_audio.selected_call is not None

    assert without_audio.agreement_state == "unknown_visual"
    assert without_audio.fused_score == 0.45
    assert without_audio.score_delta == 0.0
    assert without_audio.explanation_code == "unknown_visual"


def test_temporal_weight_edge_cases():
    assert temporal_proximity_weight(0, 300) == 1.0
    assert temporal_proximity_weight(0, 0) == 1.0
    assert temporal_proximity_weight(1, 0) == 0.0
    assert temporal_proximity_weight(300, 300) == 0.0
    assert temporal_proximity_weight(-300, 300) == 0.0
    assert temporal_proximity_weight(400, 300) == 0.0


def test_monotonicity_in_audio_confidence_and_defensive_clamping():
    scores = [0.0, 0.25, 0.5, 0.75, 1.0]
    agree_fused = [
        compute_confidence_fusion(
            visual=_visual(score=0.70),
            calls=[_call(confidence=c, offset_seconds=10)],
            mapping_value="BirdCam",
            window_seconds=300,
        ).fused_score
        for c in scores
    ]
    assert agree_fused == sorted(agree_fused)
    assert agree_fused[-1] > agree_fused[0]

    disagree_fused = [
        compute_confidence_fusion(
            visual=_visual(score=0.55),
            calls=[
                _call(
                    species="Blue Tit",
                    scientific_name="Cyanistes caeruleus",
                    species_id=202,
                    confidence=c,
                    offset_seconds=10,
                )
            ],
            mapping_value="BirdCam",
            window_seconds=300,
        ).fused_score
        for c in scores
    ]
    assert disagree_fused == sorted(disagree_fused, reverse=True)
    assert disagree_fused[-1] < disagree_fused[0]

    # Non-finite or out-of-range inputs are defensively clamped into [0, 1].
    weird = compute_confidence_fusion(
        visual=_visual(score=float("nan")),
        calls=[_call(confidence=2.5, offset_seconds=0)],
        mapping_value="BirdCam",
        window_seconds=300,
    )
    assert 0.0 <= weird.visual_score <= 1.0
    assert 0.0 <= weird.fused_score <= 1.0
    assert weird.audio_score == 1.0
    assert weird.selected_call is not None
    assert weird.selected_call.confidence == 1.0

    negative_call = compute_confidence_fusion(
        visual=_visual(score=0.72),
        calls=[_call(confidence=-0.5, offset_seconds=5)],
        mapping_value="BirdCam",
        window_seconds=300,
    )
    assert negative_call.audio_score == 0.0
    assert negative_call.selected_call is not None
    assert negative_call.selected_call.confidence == 0.0


def test_linked_camera_with_calls_only_on_other_microphones_uses_explicit_explanation_code():
    result = compute_confidence_fusion(
        visual=_visual(score=0.72),
        calls=[],
        mapping_value="BirdCam",
        window_seconds=300,
        suppressed_by_mapping=2,
    )

    assert result.agreement_state == "no_audio"
    assert result.fused_score == 0.72
    assert result.score_delta == 0.0
    assert result.factors.sensor_link_quality == "explicit"
    assert result.factors.suppressed_by_mapping == 2
    assert result.explanation_code == "no_audio_other_sensors"
    assert "other microphones" in result.explanation.lower()


def test_negligible_deltas_below_half_point_never_claim_zero_point_adjustments():
    # Near window edge: positive delta is ~+0.0027 (< 0.005)
    near_edge_agree = compute_confidence_fusion(
        visual=_visual(score=0.72),
        calls=[_call(confidence=0.90, offset_seconds=270)],
        mapping_value="BirdCam",
        window_seconds=300,
    )
    assert 0.0 < near_edge_agree.score_delta < 0.005
    assert near_edge_agree.explanation_code == "agreement_edge_of_window"
    assert "0 percentage" not in near_edge_agree.explanation
    assert "0.0" not in near_edge_agree.explanation

    # Very high visual score with conflict: negative delta is ~-0.0038 (abs < 0.005)
    tiny_disagree = compute_confidence_fusion(
        visual=_visual(score=0.98),
        calls=[
            _call(
                species="Blue Tit",
                scientific_name="Cyanistes caeruleus",
                species_id=202,
                confidence=0.95,
                offset_seconds=0,
            )
        ],
        mapping_value="BirdCam",
        window_seconds=300,
    )
    assert -0.005 < tiny_disagree.score_delta < 0.0
    assert tiny_disagree.explanation_code == "disagreement_neutral"
    assert "0.0-point" not in tiny_disagree.explanation
    assert "0-point" not in tiny_disagree.explanation


def test_strong_simultaneous_match_near_ceiling_reports_ceiling_not_edge_of_window():
    """P1-a: headroom-limited matches near 0.99 must report agreement_at_ceiling, not weak/distant."""
    near_cap_explicit = compute_confidence_fusion(
        visual=_visual(score=0.98),
        calls=[_call(confidence=0.95, offset_seconds=0)],
        mapping_value="BirdCam",
        window_seconds=300,
    )
    assert 0.0 < near_cap_explicit.score_delta < 0.005
    assert near_cap_explicit.factors.boost_cap_reason == "headroom_cap"
    assert near_cap_explicit.explanation_code == "agreement_at_ceiling"
    assert "too far in time" not in near_cap_explicit.explanation.lower()
    assert "near or at the upper cap" in near_cap_explicit.explanation.lower()

    near_cap_wildcard = compute_confidence_fusion(
        visual=_visual(score=0.97),
        calls=[_call(confidence=0.80, offset_seconds=0)],
        mapping_value="*",
        window_seconds=300,
    )
    assert 0.0 < near_cap_wildcard.score_delta < 0.005
    assert near_cap_wildcard.factors.boost_cap_reason == "headroom_cap"
    assert near_cap_wildcard.explanation_code == "agreement_at_ceiling"

    # Truly distant edge-of-window call at 0.98 still reports agreement_edge_of_window.
    distant_at_high_visual = compute_confidence_fusion(
        visual=_visual(score=0.98),
        calls=[_call(confidence=0.80, offset_seconds=290)],
        mapping_value="BirdCam",
        window_seconds=300,
    )
    assert distant_at_high_visual.explanation_code == "agreement_edge_of_window"


def test_sub_half_point_delta_crossing_rounding_boundary_agrees_with_explanation():
    # Agreement: 0.723 (72%) + ~0.00297 -> ~0.726 (73%), delta < 0.005 across rounding boundary.
    agree_cross = compute_confidence_fusion(
        visual=_visual(score=0.723),
        calls=[_call(confidence=0.90, offset_seconds=270)],
        mapping_value="BirdCam",
        window_seconds=300,
    )
    assert 0.0 < agree_cross.score_delta < 0.005
    assert math.floor(agree_cross.visual_score * 100.0 + 0.5) == 72
    assert math.floor(agree_cross.fused_score * 100.0 + 0.5) == 73
    assert agree_cross.explanation_code == "agreement_boosted"
    assert "too far" not in agree_cross.explanation.lower()
    assert "too weak" not in agree_cross.explanation.lower()
    assert "0.3%" in agree_cross.explanation
    assert "1 percentage point" not in agree_cross.explanation

    # Disagreement: 0.976 (98%) - ~0.00384 -> ~0.9722 (97%), delta > -0.005 across rounding boundary.
    disagree_cross = compute_confidence_fusion(
        visual=_visual(score=0.976),
        calls=[
            _call(
                species="Blue Tit",
                scientific_name="Cyanistes caeruleus",
                species_id=202,
                confidence=0.80,
                offset_seconds=0,
            )
        ],
        mapping_value="BirdCam",
        window_seconds=300,
    )
    assert -0.005 < disagree_cross.score_delta < 0.0
    assert math.floor(disagree_cross.visual_score * 100.0 + 0.5) == 98
    assert math.floor(disagree_cross.fused_score * 100.0 + 0.5) == 97
    assert disagree_cross.explanation_code == "disagreement_discounted"
    assert "to adjust the score" not in disagree_cross.explanation.lower()
    assert "0.4%" in disagree_cross.explanation
    assert "1 point" not in disagree_cross.explanation

    # Exact JS half-up boundary: 0.724 (72%) -> 0.7250+ (73% in JS Math.round).
    half_up_cross = compute_confidence_fusion(
        visual=_visual(score=0.724),
        calls=[_call(confidence=0.90, offset_seconds=280)],
        mapping_value="BirdCam",
        window_seconds=300,
    )
    assert 0.0 < half_up_cross.score_delta < 0.005
    assert math.floor(half_up_cross.visual_score * 100.0 + 0.5) == 72
    assert math.floor(half_up_cross.fused_score * 100.0 + 0.5) == 73
    assert half_up_cross.explanation_code == "agreement_boosted"
