"""Pure decisions for one automatic Garden check: what it found and where the capture goes.

The service supplies the model's coarse presence outcome, the camera's bird watch and
the owner's settings, then the naming result; nothing here reads settings, storage or
the network.
"""

from dataclasses import dataclass
import math
from typing import Literal

from collections.abc import Sequence

from app.models.garden import GardenAutomaticCheck
from app.models.garden_motion import MotionSource
from app.services.garden_domestic_birds import GardenBirdRoute

AUTOMATIC_NAMING_POLICY_VERSION = 2
AUTO_NAMING_MIN_LONG_EDGE = 64
AUTO_NAMING_REFERENCE_LONG_EDGE = 1280

Outcome = Literal["animal", "bird", "non_animal", "uncertain", "human_rejected"]
DecisionReason = Literal[
    "below_threshold",
    "crop_too_small",
    "naming_disabled",
    "location_required",
    "identity_unavailable",
    "bird_camera",
    "wild_bird",
]
NamingResult = Literal["person", "named", "low_confidence", "bird", "unresolved"]


@dataclass(frozen=True)
class AutomaticPlan:
    outcome: Outcome
    decision_reason: DecisionReason | None
    run_naming: bool


@dataclass(frozen=True)
class AutomaticDecision:
    outcome: Outcome
    decision_reason: DecisionReason | None
    allow_naming: bool


def effective_crop_long_edge(
    box: tuple[float, float, float, float],
    frame_size: tuple[int, int],
) -> float:
    """Longest crop edge in pixels, scaled down to a 1280 px reference frame without upscaling."""
    if len(frame_size) != 2:
        raise ValueError("Frame size must be a (width, height) pair")
    width, height = frame_size
    if (
        isinstance(width, bool)
        or isinstance(height, bool)
        or not isinstance(width, int)
        or not isinstance(height, int)
        or width <= 0
        or height <= 0
    ):
        raise ValueError("Frame dimensions must be positive integers")
    if len(box) != 4:
        raise ValueError("Crop box must be a (x, y, width, height) tuple")
    x, y, box_w, box_h = box
    if any(
        isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in (x, y, box_w, box_h)
    ):
        raise ValueError("Crop box coordinates must be finite numbers")
    if min(x, y) < 0 or min(box_w, box_h) <= 0 or x + box_w > 1 or y + box_h > 1:
        raise ValueError("Crop box must lie within normalized [0, 1] bounds")
    scale = min(1.0, AUTO_NAMING_REFERENCE_LONG_EDGE / max(width, height))
    return max(box_w * width, box_h * height) * scale


def crop_sufficient_for_auto_naming(
    box: tuple[float, float, float, float],
    frame_size: tuple[int, int],
) -> bool:
    """Whether the tracked crop shows enough detail to assign an automatic species name."""
    return effective_crop_long_edge(box, frame_size) >= AUTO_NAMING_MIN_LONG_EDGE


def _naming_plan(outcome: Outcome, *, automatic_naming: bool, country_known: bool) -> AutomaticPlan:
    if not automatic_naming:
        return AutomaticPlan(outcome, "naming_disabled" if outcome == "animal" else None, False)
    if not country_known:
        return AutomaticPlan(outcome, "location_required", False)
    # Until a name is saved, an uncertain photo counts as below the naming threshold.
    return AutomaticPlan(outcome, "below_threshold" if outcome == "uncertain" else None, True)


def plan_automatic_check(
    presence: Outcome, bird_route: GardenBirdRoute, *, automatic_naming: bool, country_known: bool
) -> AutomaticPlan:
    """What to do before naming, from the coarse presence outcome.

    ``bird_route`` says what the top species result means if it is a bird. A declared
    domestic bird is an animal like a dog; any other bird is handed to bird detection
    on a camera watched for birds, or dismissed as a wild bird on a Garden-only one.
    """
    if presence in {"human_rejected", "non_animal"}:
        return AutomaticPlan(presence, None, False)
    if presence == "bird":
        if bird_route == "domestic_bird":
            return _naming_plan("animal", automatic_naming=automatic_naming, country_known=country_known)
        return AutomaticPlan("bird", bird_route, False)
    return _naming_plan(presence, automatic_naming=automatic_naming, country_known=country_known)


def finish_automatic_check(
    plan: AutomaticPlan,
    naming: NamingResult,
    bird_route: GardenBirdRoute,
    *,
    score_below_threshold: bool = False,
    crop_large_enough: bool = True,
) -> AutomaticDecision:
    """Combine the plan with the naming result from the same crop.

    ``score_below_threshold`` says whether the top species score missed the naming
    threshold; a name the catalogue cannot bind waits for a person only when it did not.
    ``crop_large_enough`` gates automatic naming when an otherwise qualifying animal
    crop has too little visual detail to name reliably.
    """
    if naming == "person":
        return AutomaticDecision("human_rejected", None, False)
    if naming == "named":
        if not crop_large_enough:
            return AutomaticDecision("animal", "crop_too_small", False)
        return AutomaticDecision("animal", None, True)
    if naming == "low_confidence":
        return AutomaticDecision(plan.outcome, "below_threshold", False)
    if plan.outcome == "uncertain":
        # The top species is a bird the owner does not keep, so the photo goes with birds.
        reason = bird_route if naming == "bird" and bird_route != "domestic_bird" else plan.decision_reason
        return AutomaticDecision("uncertain", reason, False)
    return AutomaticDecision(
        plan.outcome,
        "below_threshold" if score_below_threshold else "identity_unavailable",
        False,
    )


def automatic_check_dismisses(outcome: str, decision_reason: str | None) -> bool:
    """Whether a completed check moves a pending capture to Dismissed.

    The naming threshold is the owner's floor for what Garden shows: an animal or an
    uncertain photo whose species score misses it is dismissed, and stays restorable.
    """
    if outcome in {"bird", "non_animal"}:
        return True
    if decision_reason == "below_threshold":
        return outcome in {"animal", "uncertain"}
    return outcome == "uncertain" and decision_reason in {"bird_camera", "wild_bird"}


def saved_check_dismisses(check: GardenAutomaticCheck) -> bool:
    """Whether a saved check dismisses its capture under the current policy.

    Checks saved before an unbound low score counted as below the threshold carry
    ``identity_unavailable`` with the score that missed it.
    """
    if automatic_check_dismisses(check.outcome, check.decision_reason):
        return True
    return (
        check.decision_reason == "identity_unavailable"
        and check.naming_score is not None
        and check.naming_threshold is not None
        and check.naming_score < check.naming_threshold
    )


def at_blank_spot(source: MotionSource | None, blanks: Sequence[MotionSource]) -> bool:
    """Whether a candidate sits where a recent automatic check found nothing.

    Such a candidate is checked after the others, never skipped: a real animal can still
    stand in a spot where light or foliage fooled the detector before.
    """
    from app.services.garden_visit_grouping import same_position

    return source is not None and any(same_position(source, blank) for blank in blanks)
