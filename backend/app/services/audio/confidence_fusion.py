"""Explainable BirdNET-Go audio+visual confidence fusion (pure domain logic).

Combines visual bird classification evidence with correlated BirdNET-Go calls
without overwriting raw scores or overstating certainty. See
docs/plans/2026-12-30-explainable-audio-visual-confidence-fusion-design.md.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import math
import re
from typing import Literal, Sequence
import unicodedata

FUSION_FORMULA_VERSION = 1

# Visual trustworthiness gate: audio corroboration never rubber-stamps a weak visual guess.
VISUAL_FLOOR = 0.35
VISUAL_FULL = 0.65

# Bounded agreement boost parameters.
MAX_AGREEMENT_BOOST = 0.15
HEADROOM_FRACTION = 0.45
AGREEMENT_CEILING = 0.99

# Bounded disagreement caution parameters (asymmetric: nearby birds in a garden
# do not falsify a clear visual capture).
MAX_DISAGREEMENT_PENALTY = 0.08
DISAGREEMENT_UNCERTAINTY_FACTOR = 0.20

# Minimum adjustment (0.5 percentage points) required before wording describes a visible
# score change; smaller adjustments stay exact for monotonicity while wording stays neutral.
NEGLIGIBLE_DELTA_THRESHOLD = 0.005

# Sensor-camera link weights.
EXPLICIT_LINK_WEIGHT = 1.0
WILDCARD_LINK_WEIGHT = 0.65
UNMAPPED_LINK_WEIGHT = 0.0

FusionAgreementState = Literal[
    "agreement",
    "disagreement",
    "no_audio",
    "unmapped_sensor",
    "unknown_visual",
    "owner_confirmed",
]

SensorLinkQuality = Literal["explicit", "wildcard", "unmapped"]
SpeciesMatchBasis = Literal["species_id", "species_name", "none"]
BoostCapReason = Literal[
    "none",
    "visual_floor",
    "max_boost_cap",
    "headroom_cap",
    "ceiling_cap",
    "owner_confirmed",
    "unknown_visual",
    "unmapped_sensor",
    "no_audio",
    "disagreement",
]

FusionExplanationCode = Literal[
    "owner_confirmed",
    "owner_confirmed_with_match",
    "owner_confirmed_with_other",
    "unknown_visual",
    "unknown_visual_with_audio",
    "unmapped_sensor",
    "unmapped_sensor_with_suppressed",
    "no_audio",
    "no_audio_other_sensors",
    "agreement_boosted",
    "agreement_visual_floor",
    "agreement_edge_of_window",
    "agreement_at_ceiling",
    "disagreement_discounted",
    "disagreement_neutral",
]


@dataclass(frozen=True)
class VisualEvidence:
    """Raw visual classification inputs; never mutated by fusion."""

    score: float
    species_id: int | None = None
    display_name: str | None = None
    category_name: str | None = None
    scientific_name: str | None = None
    common_name: str | None = None
    is_unknown: bool = False
    manual_tagged: bool = False


@dataclass(frozen=True)
class AudioCallEvidence:
    """One visible BirdNET-Go call inside or near the correlation window."""

    species: str
    confidence: float
    offset_seconds: int
    scientific_name: str | None = None
    species_id: int | None = None
    birdnet_id: int | None = None
    sensor_id: str | None = None
    source_name: str | None = None


@dataclass(frozen=True)
class FusionFactors:
    """Structured breakdown of every input and weight behind a fused score."""

    visual_score: float
    visual_gate: float
    audio_score: float | None
    time_delta_seconds: int | None
    window_seconds: int
    temporal_weight: float
    sensor_link_quality: SensorLinkQuality
    sensor_link_weight: float
    correlation_quality: float
    effective_audio_evidence: float
    match_basis: SpeciesMatchBasis
    other_species_heard_count: int
    suppressed_by_mapping: int
    max_boost: float
    max_penalty: float
    boost_cap_reason: BoostCapReason


@dataclass(frozen=True)
class ConfidenceFusionResult:
    """Complete explainable fusion output for one visual capture."""

    formula_version: int
    agreement_state: FusionAgreementState
    visual_score: float
    audio_score: float | None
    fused_score: float
    score_delta: float
    manual_tagged: bool
    admission_policy: Literal["visual_only"]
    explanation_code: FusionExplanationCode
    explanation: str
    selected_call: AudioCallEvidence | None
    factors: FusionFactors
    selected_call_index: int | None = None


def clamp_unit(value: float) -> float:
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(numeric):
        return 0.0
    if numeric <= 0.0:
        return 0.0
    if numeric >= 1.0:
        return 1.0
    return numeric


_clamp_unit = clamp_unit


def _normalize_alias(value: str | None) -> str:
    if not isinstance(value, str):
        return ""
    normalized = unicodedata.normalize("NFKD", value).casefold()
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    normalized = re.sub(r"[_\-]+", " ", normalized)
    normalized = re.sub(r"[^\w\s]", " ", normalized, flags=re.UNICODE)
    return re.sub(r"\s+", " ", normalized).strip()


def _species_aliases(*values: str | None) -> frozenset[str]:
    return frozenset(alias for value in values if (alias := _normalize_alias(value)))


def classify_sensor_link(mapping_value: str | None) -> tuple[SensorLinkQuality, float]:
    """Classify the camera-to-microphone mapping link quality and its weight."""
    if not isinstance(mapping_value, str):
        return "unmapped", UNMAPPED_LINK_WEIGHT
    tokens = {token.strip().casefold() for token in re.split(r"[,\n;|]+", mapping_value) if token.strip()}
    if not tokens:
        return "unmapped", UNMAPPED_LINK_WEIGHT
    if "*" in tokens:
        return "wildcard", WILDCARD_LINK_WEIGHT
    return "explicit", EXPLICIT_LINK_WEIGHT


def temporal_proximity_weight(offset_seconds: int | float, window_seconds: int) -> float:
    """Raised half-cosine (Hann) temporal weight over [-window_seconds, +window_seconds]."""
    abs_delta = abs(float(offset_seconds))
    if not math.isfinite(abs_delta):
        return 0.0
    if window_seconds <= 0:
        return 1.0 if abs_delta == 0.0 else 0.0
    if abs_delta >= float(window_seconds):
        return 0.0
    return 0.5 * (1.0 + math.cos(math.pi * abs_delta / float(window_seconds)))


def visual_trust_gate(visual_score: float) -> float:
    """Ramp from 0 at VISUAL_FLOOR to 1 at VISUAL_FULL to block low-confidence rubber-stamping."""
    v = _clamp_unit(visual_score)
    if v <= VISUAL_FLOOR:
        return 0.0
    if v >= VISUAL_FULL:
        return 1.0
    return (v - VISUAL_FLOOR) / (VISUAL_FULL - VISUAL_FLOOR)


def audio_call_matches_visual(visual: VisualEvidence, call: AudioCallEvidence) -> SpeciesMatchBasis:
    """Match an audio call against a visual capture, preferring canonical species_id."""
    if visual.is_unknown:
        return "none"

    if (
        isinstance(visual.species_id, int)
        and not isinstance(visual.species_id, bool)
        and isinstance(call.species_id, int)
        and not isinstance(call.species_id, bool)
    ):
        return "species_id" if visual.species_id == call.species_id else "none"

    visual_aliases = _species_aliases(
        visual.display_name,
        visual.category_name,
        visual.scientific_name,
        visual.common_name,
    )
    audio_aliases = _species_aliases(call.species, call.scientific_name)
    if visual_aliases and audio_aliases and visual_aliases.intersection(audio_aliases):
        return "species_name"
    return "none"


def _distinct_species_key(call: AudioCallEvidence) -> str:
    if isinstance(call.species_id, int) and not isinstance(call.species_id, bool):
        return f"id:{call.species_id}"
    return f"name:{_normalize_alias(call.scientific_name) or _normalize_alias(call.species)}"


def _format_offset_phrase(offset_seconds: int | None) -> str:
    if offset_seconds is None:
        return "within the window"
    abs_sec = abs(int(offset_seconds))
    if abs_sec == 0:
        return "at the same moment"
    if abs_sec < 60:
        return f"{abs_sec} s away"
    minutes, seconds = divmod(abs_sec, 60)
    if seconds == 0:
        return f"{minutes} min away"
    return f"{minutes} min {seconds} s away"


def _rounded_percent(score: float) -> int:
    """Round a [0, 1] score to whole percentage points matching JS Math.round(score * 100)."""
    return math.floor(score * 100.0 + 0.5)


def _format_subpoint_percent(abs_delta: float) -> str:
    pct = abs_delta * 100.0
    return "<0.1%" if pct < 0.05 else f"{pct:.1f}%"


def build_fusion_explanation(
    *,
    explanation_code: FusionExplanationCode,
    species_name: str | None = None,
    offset_seconds: int | None = None,
    score_delta: float = 0.0,
) -> str:
    """Render a concise plain-language English explanation for API consumers."""
    species = species_name or "another species"
    offset = _format_offset_phrase(offset_seconds)
    abs_delta = abs(score_delta)
    delta_points = max(1, round(abs_delta * 100.0))
    delta_text = str(delta_points)
    point_word = "percentage point" if delta_points == 1 else "percentage points"
    short_point_word = "point" if delta_points == 1 else "points"
    is_subpoint = 0.0 < abs_delta < NEGLIGIBLE_DELTA_THRESHOLD
    subpoint_text = _format_subpoint_percent(abs_delta)

    templates: dict[FusionExplanationCode, str] = {
        "owner_confirmed": "Owner confirmed this species, so audio does not adjust the model score.",
        "owner_confirmed_with_match": (
            f"Owner confirmed this species, so the visual score is unchanged. A matching {species} call was also heard {offset}."
        ),
        "owner_confirmed_with_other": (
            f"Owner confirmed this species, so the visual score is unchanged. Nearby audio heard {species} {offset}."
        ),
        "unknown_visual": "The camera could not name this bird, so audio cannot confirm or adjust the score.",
        "unknown_visual_with_audio": (
            f"The camera could not name this bird, so nearby {species} audio is shown as context only and does not raise the score."
        ),
        "unmapped_sensor": "No microphone is linked to this camera, so the visual score stays unchanged.",
        "unmapped_sensor_with_suppressed": (
            "No microphone is linked to this camera, so the visual score stays unchanged. Nearby calls were heard on unlinked microphones."
        ),
        "no_audio": "No calls were heard inside the correlation window. Silence is neutral, so the visual score stays unchanged.",
        "no_audio_other_sensors": (
            "No calls were heard on this camera's linked microphone inside the correlation window. Nearby calls were heard only on other microphones, so the visual score stays unchanged."
        ),
        "agreement_boosted": (
            f"A matching {species} call heard {offset} supports the visual score, adding {subpoint_text} within the bounded cap."
            if is_subpoint
            else f"A matching {species} call heard {offset} supports the visual score, adding {delta_text} {point_word} within the bounded cap."
        ),
        "agreement_visual_floor": (
            f"A matching {species} call was heard {offset}, but the visual score is below the floor for audio to raise it."
        ),
        "agreement_edge_of_window": (
            f"A matching {species} call was heard {offset}, too far in time or too weak to raise the visual score."
        ),
        "agreement_at_ceiling": (
            f"A matching {species} call heard {offset} supports this visit; the visual score is already near or at the upper cap."
        ),
        "disagreement_discounted": (
            f"Nearby audio heard {species} {offset} rather than this species. The visual species stays unchanged with a small caution adjustment of {subpoint_text}."
            if is_subpoint
            else f"Nearby audio heard {species} {offset} rather than this species. The visual species stays unchanged with a small caution adjustment of {delta_text} {short_point_word}."
        ),
        "disagreement_neutral": (
            f"Nearby audio heard {species} {offset} rather than this species, too far in time or at a score boundary to adjust the score. The visual species stays unchanged."
        ),
    }
    return templates[explanation_code]


def compute_confidence_fusion(
    *,
    visual: VisualEvidence,
    calls: Sequence[AudioCallEvidence],
    mapping_value: str | None,
    window_seconds: int,
    suppressed_by_mapping: int = 0,
) -> ConfidenceFusionResult:
    """Compute an honest, bounded, explainable fused confidence score."""
    v = _clamp_unit(visual.score)
    gate = visual_trust_gate(v)
    bounded_window = max(0, int(window_seconds))
    suppressed = max(0, int(suppressed_by_mapping))
    link_quality, link_weight = classify_sensor_link(mapping_value)

    # Filter strictly to calls inside [-window, +window] and only when a sensor is linked.
    in_window: list[tuple[int, AudioCallEvidence, float, float, float, SpeciesMatchBasis]] = []
    if link_quality != "unmapped":
        for index, call in enumerate(calls):
            if abs(int(call.offset_seconds)) > bounded_window:
                continue
            c = _clamp_unit(call.confidence)
            t_weight = temporal_proximity_weight(call.offset_seconds, bounded_window)
            corr_quality = t_weight * link_weight
            eff_evidence = c * corr_quality
            basis = audio_call_matches_visual(visual, call)
            in_window.append((index, call, c, t_weight, eff_evidence, basis))

    matching = [entry for entry in in_window if entry[5] != "none"]
    non_matching = [entry for entry in in_window if entry[5] == "none"]
    other_species_count = len({_distinct_species_key(entry[1]) for entry in non_matching})

    def _pick_best(
        candidates: list[tuple[int, AudioCallEvidence, float, float, float, SpeciesMatchBasis]],
    ) -> tuple[int, AudioCallEvidence, float, float, float, SpeciesMatchBasis] | None:
        if not candidates:
            return None
        return max(
            candidates,
            key=lambda item: (
                item[4],  # highest effective audio evidence
                -abs(int(item[1].offset_seconds)),  # closest in time
                item[2],  # highest clamped audio confidence
                1 if item[1].birdnet_id is not None else 0,  # prefer servable spectrogram/clip
            ),
        )

    best_match = _pick_best(matching)
    best_other = _pick_best(non_matching)

    def _result(
        *,
        agreement_state: FusionAgreementState,
        fused_score: float,
        score_delta: float,
        explanation_code: FusionExplanationCode,
        selected: tuple[int, AudioCallEvidence, float, float, float, SpeciesMatchBasis] | None,
        boost_cap_reason: BoostCapReason,
    ) -> ConfidenceFusionResult:
        selected_index = selected[0] if selected is not None else None
        selected_audio_score = selected[2] if selected is not None else None
        # Normalize selected_call.confidence into [0, 1] so malformed stored values stay consistent
        # with audio_score and never fail response validation.
        selected_call = (
            replace(selected[1], confidence=selected_audio_score)
            if selected is not None and selected_audio_score is not None
            else None
        )
        selected_t_weight = selected[3] if selected is not None else 0.0
        selected_corr_quality = selected_t_weight * link_weight if selected is not None else 0.0
        selected_eff = selected[4] if selected is not None else 0.0
        selected_basis: SpeciesMatchBasis = selected[5] if selected is not None else "none"
        selected_delta_s = int(selected_call.offset_seconds) if selected_call is not None else None

        # Normalize signed zero so JSON payloads never emit -0.0.
        clean_delta = 0.0 if score_delta == 0.0 else score_delta
        clean_fused = _clamp_unit(fused_score)

        explanation = build_fusion_explanation(
            explanation_code=explanation_code,
            species_name=selected_call.species if selected_call is not None else None,
            offset_seconds=selected_delta_s,
            score_delta=clean_delta,
        )
        return ConfidenceFusionResult(
            formula_version=FUSION_FORMULA_VERSION,
            agreement_state=agreement_state,
            visual_score=v,
            audio_score=selected_audio_score,
            fused_score=clean_fused,
            score_delta=clean_delta,
            manual_tagged=bool(visual.manual_tagged),
            admission_policy="visual_only",
            explanation_code=explanation_code,
            explanation=explanation,
            selected_call=selected_call,
            selected_call_index=selected_index,
            factors=FusionFactors(
                visual_score=v,
                visual_gate=gate,
                audio_score=selected_audio_score,
                time_delta_seconds=selected_delta_s,
                window_seconds=bounded_window,
                temporal_weight=selected_t_weight,
                sensor_link_quality=link_quality,
                sensor_link_weight=link_weight,
                correlation_quality=selected_corr_quality,
                effective_audio_evidence=selected_eff,
                match_basis=selected_basis,
                other_species_heard_count=other_species_count,
                suppressed_by_mapping=suppressed,
                max_boost=MAX_AGREEMENT_BOOST,
                max_penalty=MAX_DISAGREEMENT_PENALTY,
                boost_cap_reason=boost_cap_reason,
            ),
        )

    # 1. Owner confirmation always stands untouched.
    if visual.manual_tagged:
        if best_match is not None:
            return _result(
                agreement_state="owner_confirmed",
                fused_score=v,
                score_delta=0.0,
                explanation_code="owner_confirmed_with_match",
                selected=best_match,
                boost_cap_reason="owner_confirmed",
            )
        if best_other is not None:
            return _result(
                agreement_state="owner_confirmed",
                fused_score=v,
                score_delta=0.0,
                explanation_code="owner_confirmed_with_other",
                selected=best_other,
                boost_cap_reason="owner_confirmed",
            )
        return _result(
            agreement_state="owner_confirmed",
            fused_score=v,
            score_delta=0.0,
            explanation_code="owner_confirmed",
            selected=None,
            boost_cap_reason="owner_confirmed",
        )

    # 2. Unknown visual detections never get boosted or penalized by nearby audio.
    if visual.is_unknown:
        if best_other is not None:
            return _result(
                agreement_state="unknown_visual",
                fused_score=v,
                score_delta=0.0,
                explanation_code="unknown_visual_with_audio",
                selected=best_other,
                boost_cap_reason="unknown_visual",
            )
        return _result(
            agreement_state="unknown_visual",
            fused_score=v,
            score_delta=0.0,
            explanation_code="unknown_visual",
            selected=None,
            boost_cap_reason="unknown_visual",
        )

    # 3. Unlinked camera cannot corroborate or contradict.
    if link_quality == "unmapped":
        return _result(
            agreement_state="unmapped_sensor",
            fused_score=v,
            score_delta=0.0,
            explanation_code="unmapped_sensor_with_suppressed" if suppressed > 0 else "unmapped_sensor",
            selected=None,
            boost_cap_reason="unmapped_sensor",
        )

    # 4. Agreement (matching species takes precedence over other birds heard nearby).
    if best_match is not None:
        _index, _call, _audio_c, t_weight, eff_evidence, _basis = best_match
        if gate <= 0.0:
            return _result(
                agreement_state="agreement",
                fused_score=v,
                score_delta=0.0,
                explanation_code="agreement_visual_floor",
                selected=best_match,
                boost_cap_reason="visual_floor",
            )
        headroom = max(0.0, AGREEMENT_CEILING - v)
        if headroom <= 0.0:
            return _result(
                agreement_state="agreement",
                fused_score=v,
                score_delta=0.0,
                explanation_code="agreement_at_ceiling",
                selected=best_match,
                boost_cap_reason="ceiling_cap",
            )
        if t_weight <= 0.0 or eff_evidence <= 0.0:
            return _result(
                agreement_state="agreement",
                fused_score=v,
                score_delta=0.0,
                explanation_code="agreement_edge_of_window",
                selected=best_match,
                boost_cap_reason="none",
            )
        headroom_cap = HEADROOM_FRACTION * headroom
        if headroom_cap <= MAX_AGREEMENT_BOOST:
            raw_cap = headroom_cap
            cap_reason: BoostCapReason = "headroom_cap"
        else:
            raw_cap = MAX_AGREEMENT_BOOST
            cap_reason = "max_boost_cap"
        delta = gate * eff_evidence * raw_cap
        fused = min(1.0, v + delta)
        actual_delta = fused - v
        uncapped_delta = gate * eff_evidence * MAX_AGREEMENT_BOOST
        if actual_delta >= NEGLIGIBLE_DELTA_THRESHOLD:
            explanation_code: FusionExplanationCode = "agreement_boosted"
        elif cap_reason == "headroom_cap" and uncapped_delta >= NEGLIGIBLE_DELTA_THRESHOLD:
            explanation_code = "agreement_at_ceiling"
        elif actual_delta > 0.0 and _rounded_percent(fused) != _rounded_percent(v):
            explanation_code = "agreement_boosted"
        else:
            explanation_code = "agreement_edge_of_window"
        return _result(
            agreement_state="agreement",
            fused_score=fused,
            score_delta=actual_delta,
            explanation_code=explanation_code,
            selected=best_match,
            boost_cap_reason=cap_reason,
        )

    # 5. Disagreement (only different species heard in window on linked sensors).
    if best_other is not None:
        _index, _call, _audio_c, t_weight, eff_evidence, _basis = best_other
        low_taper = min(1.0, v / VISUAL_FLOOR) if VISUAL_FLOOR > 0.0 else 1.0
        penalty_cap = min(MAX_DISAGREEMENT_PENALTY, DISAGREEMENT_UNCERTAINTY_FACTOR * (1.0 - v))
        delta = -(penalty_cap * eff_evidence * low_taper)
        fused = max(0.0, v + delta)
        actual_delta = fused - v
        if actual_delta < 0.0 and (
            abs(actual_delta) >= NEGLIGIBLE_DELTA_THRESHOLD or _rounded_percent(fused) != _rounded_percent(v)
        ):
            return _result(
                agreement_state="disagreement",
                fused_score=fused,
                score_delta=actual_delta,
                explanation_code="disagreement_discounted",
                selected=best_other,
                boost_cap_reason="disagreement",
            )
        return _result(
            agreement_state="disagreement",
            fused_score=fused,
            score_delta=actual_delta,
            explanation_code="disagreement_neutral",
            selected=best_other,
            boost_cap_reason="disagreement",
        )

    # 6. No calls heard on linked sensors (distinguish true silence from calls only on other mics).
    return _result(
        agreement_state="no_audio",
        fused_score=v,
        score_delta=0.0,
        explanation_code="no_audio_other_sensors" if suppressed > 0 else "no_audio",
        selected=None,
        boost_cap_reason="no_audio",
    )
