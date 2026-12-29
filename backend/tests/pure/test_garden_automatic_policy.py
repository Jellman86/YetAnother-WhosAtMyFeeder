"""Pure policy tests for automatic Garden naming and the small-crop detail gate."""

import math

import pytest

from app.models.garden import GardenAutomaticCheck, GardenPresenceMass
from app.services.garden_automatic_policy import (
    AUTOMATIC_NAMING_POLICY_VERSION,
    AUTO_NAMING_MIN_LONG_EDGE,
    AUTO_NAMING_REFERENCE_LONG_EDGE,
    AutomaticDecision,
    AutomaticPlan,
    automatic_check_dismisses,
    crop_sufficient_for_auto_naming,
    effective_crop_long_edge,
    finish_automatic_check,
    saved_check_dismisses,
)


def _box_for_pixels(
    width_px: float, height_px: float, frame_size: tuple[int, int]
) -> tuple[float, float, float, float]:
    frame_w, frame_h = frame_size
    return (0.1, 0.1, width_px / frame_w, height_px / frame_h)


def test_policy_constants_match_contract():
    assert AUTOMATIC_NAMING_POLICY_VERSION == 2
    assert AUTO_NAMING_MIN_LONG_EDGE == 64
    assert AUTO_NAMING_REFERENCE_LONG_EDGE == 1280


@pytest.mark.parametrize(
    ("crop_w", "crop_h"),
    [
        # Measured distant goat motion captures on 1280x720
        (26, 41),
        (29, 39),
        (31, 42),
        (33, 44),
        (34, 46),
        (36, 40),
        (38, 42),
        (40, 41),
        (42, 43),
        # Measured distant goat Frigate events on 1280x720
        (30, 30),
        (35, 33),
        (39, 34),
        (41, 34),
        # Distant cat trade-off on 1280x720
        (36, 48),
    ],
)
def test_small_distant_crops_are_held_for_owner_review(crop_w, crop_h):
    box = _box_for_pixels(crop_w, crop_h, (1280, 720))
    assert effective_crop_long_edge(box, (1280, 720)) == pytest.approx(max(crop_w, crop_h))
    assert not crop_sufficient_for_auto_naming(box, (1280, 720))
    plan = AutomaticPlan("animal", None, True)
    decision = finish_automatic_check(plan, "named", "bird_camera", crop_large_enough=False)
    assert decision == AutomaticDecision("animal", "crop_too_small", False)


@pytest.mark.parametrize(
    ("crop_w", "crop_h"),
    [
        # Closer cat, chicken, red fox, and dogs measured on 1280x720
        (67, 48),
        (57, 69),
        (84, 74),
        (83, 158),
        (202, 193),
    ],
)
def test_sufficient_crops_remain_eligible_for_automatic_naming(crop_w, crop_h):
    box = _box_for_pixels(crop_w, crop_h, (1280, 720))
    assert crop_sufficient_for_auto_naming(box, (1280, 720))
    plan = AutomaticPlan("animal", None, True)
    assert finish_automatic_check(plan, "named", "bird_camera", crop_large_enough=True) == AutomaticDecision(
        "animal", None, True
    )


def test_exact_longest_edge_boundaries():
    assert not crop_sufficient_for_auto_naming(_box_for_pixels(63.99, 40, (1280, 720)), (1280, 720))
    assert not crop_sufficient_for_auto_naming(_box_for_pixels(40, 63.99, (1280, 720)), (1280, 720))
    assert crop_sufficient_for_auto_naming(_box_for_pixels(64.0, 30, (1280, 720)), (1280, 720))
    assert crop_sufficient_for_auto_naming(_box_for_pixels(30, 64.0, (1280, 720)), (1280, 720))


def test_reference_scale_keeps_equivalent_normalized_boxes_consistent_across_hd_and_native_resolutions():
    box = _box_for_pixels(38, 45, (1280, 720))
    edge_720p = effective_crop_long_edge(box, (1280, 720))
    edge_native = effective_crop_long_edge(box, (2688, 1512))
    assert edge_720p == pytest.approx(45.0)
    assert edge_native == pytest.approx(45.0)
    assert not crop_sufficient_for_auto_naming(box, (2688, 1512))
    # Even an 80x64 pixel crop on a 2688x1512 native frame scales down to ~38.1 px at 1280 reference.
    native_goat = _box_for_pixels(80, 64, (2688, 1512))
    assert effective_crop_long_edge(native_goat, (2688, 1512)) == pytest.approx(80 * (1280 / 2688))
    assert not crop_sufficient_for_auto_naming(native_goat, (2688, 1512))
    # Portrait high-resolution frames scale by their longest edge too.
    portrait_box = _box_for_pixels(64, 80, (1512, 2688))
    assert effective_crop_long_edge(portrait_box, (1512, 2688)) == pytest.approx(80 * (1280 / 2688))
    assert not crop_sufficient_for_auto_naming(portrait_box, (1512, 2688))


def test_lower_resolution_photos_are_never_artificially_upscaled():
    # 0.08 * 640 = 51.2 px (< 64), even though 0.08 * 1280 = 102.4 px.
    box = (0.1, 0.1, 0.08, 0.08)
    assert effective_crop_long_edge(box, (640, 480)) == pytest.approx(51.2)
    assert not crop_sufficient_for_auto_naming(box, (640, 480))
    # 0.10 * 640 = 64.0 px reaches the floor honestly.
    assert crop_sufficient_for_auto_naming((0.1, 0.1, 0.1, 0.08), (640, 480))


@pytest.mark.parametrize(
    ("box", "frame_size"),
    [
        ((0.1, 0.1, 0.2, 0.2), (0, 720)),
        ((0.1, 0.1, 0.2, 0.2), (1280, -1)),
        ((0.1, 0.1, 0.2, 0.2), (True, 720)),
        ((-0.01, 0.1, 0.2, 0.2), (1280, 720)),
        ((0.1, 0.1, 0.0, 0.2), (1280, 720)),
        ((0.9, 0.1, 0.2, 0.2), (1280, 720)),
        ((0.1, 0.9, 0.2, 0.2), (1280, 720)),
        ((0.1, 0.1, math.nan, 0.2), (1280, 720)),
        ((0.1, 0.1, math.inf, 0.2), (1280, 720)),
        ((0.1, 0.1, True, 0.2), (1280, 720)),
    ],
)
def test_invalid_geometry_or_frame_size_is_rejected(box, frame_size):
    with pytest.raises(ValueError):
        effective_crop_long_edge(box, frame_size)


def test_small_crop_preserves_privacy_threshold_bird_and_catalogue_semantics():
    animal = AutomaticPlan("animal", None, True)
    uncertain = AutomaticPlan("uncertain", "below_threshold", True)

    # Person evidence still revokes even on a tiny crop.
    assert finish_automatic_check(animal, "person", "bird_camera", crop_large_enough=False) == AutomaticDecision(
        "human_rejected", None, False
    )
    # Species below threshold still dismisses rather than entering Needs your call.
    assert finish_automatic_check(
        animal, "low_confidence", "bird_camera", crop_large_enough=False
    ) == AutomaticDecision("animal", "below_threshold", False)
    assert finish_automatic_check(
        uncertain, "low_confidence", "wild_bird", crop_large_enough=False
    ) == AutomaticDecision("uncertain", "below_threshold", False)
    # Unresolved below threshold still dismisses; above threshold keeps identity_unavailable.
    assert finish_automatic_check(
        animal, "unresolved", "bird_camera", score_below_threshold=True, crop_large_enough=False
    ) == AutomaticDecision("animal", "below_threshold", False)
    assert finish_automatic_check(
        animal, "unresolved", "bird_camera", score_below_threshold=False, crop_large_enough=False
    ) == AutomaticDecision("animal", "identity_unavailable", False)
    # Undeclared bird on uncertain photo keeps its bird route reason.
    assert finish_automatic_check(uncertain, "bird", "bird_camera", crop_large_enough=False) == AutomaticDecision(
        "uncertain", "bird_camera", False
    )
    assert finish_automatic_check(uncertain, "bird", "wild_bird", crop_large_enough=False) == AutomaticDecision(
        "uncertain", "wild_bird", False
    )
    # An uncertain presence photo whose species score qualified still hits crop_too_small when undersized.
    assert finish_automatic_check(uncertain, "named", "wild_bird", crop_large_enough=False) == AutomaticDecision(
        "animal", "crop_too_small", False
    )


def test_crop_too_small_never_dismisses_pending_captures():
    assert not automatic_check_dismisses("animal", "crop_too_small")
    check = GardenAutomaticCheck.model_construct(
        outcome="animal",
        checked_at="2026-12-20T12:00:00",
        policy_version=AUTOMATIC_NAMING_POLICY_VERSION,
        decision_reason="crop_too_small",
        naming_score=0.93,
        naming_threshold=0.8,
        mass=GardenPresenceMass(bird=0.0, animal=0.97, human=0.0, non_animal=0.02, other=0.01),
    )
    assert not saved_check_dismisses(check)
