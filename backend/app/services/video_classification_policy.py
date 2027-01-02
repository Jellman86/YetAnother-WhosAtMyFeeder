"""Pure temporal-consensus policy for video classification."""

from __future__ import annotations

import math
import statistics
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any, Iterable

import numpy as np


VIDEO_MIN_EVALUATED_FRAMES = 3
VIDEO_MIN_SUPPORTING_FRAMES = 2
VIDEO_CLASS_CONSENSUS_RATIO = 0.60
VIDEO_MIN_FRAME_SEPARATION_SECONDS = 0.25
VIDEO_SPARSE_POOL_MAX_FRAMES = 5

# Stricter consensus floor before a video correction may teach initial personalization.
VIDEO_FEEDBACK_MIN_SUPPORTING_FRAMES = 3
VIDEO_FEEDBACK_MIN_SUPPORT_RATIO = 0.75
VIDEO_FEEDBACK_MIN_CONFIDENCE = 0.70


@dataclass(frozen=True)
class TemporalClassEvidence:
    class_index: int
    score: float
    supporting_frame_count: int
    support_ratio: float
    pooled_frame_count: int


@dataclass(frozen=True)
class TemporalConsensus:
    winner_index: int
    score: float
    supporting_frame_count: int
    confident_frame_count: int
    evaluated_frame_count: int
    independent_frame_count: int
    required_supporting_frames: int
    ranked_classes: tuple[TemporalClassEvidence, ...]


@dataclass(frozen=True)
class TemporalConsensusAssessment:
    """Complete evidence summary, including conservative abstentions."""

    consensus: TemporalConsensus | None
    evaluated_frame_count: int
    independent_frame_count: int
    confident_frame_count: int
    required_supporting_frames: int
    ranked_classes: tuple[TemporalClassEvidence, ...]
    ranked_observations: tuple[TemporalClassEvidence, ...]
    reason: str


@dataclass(frozen=True)
class SourceTemporalConsensus:
    """Temporal evidence produced from one image representation per frame."""

    input_source: str
    consensus: TemporalConsensus | None


def build_temporal_consensus(
    frame_scores: Iterable[np.ndarray],
    *,
    minimum_frame_score: float,
    excluded_class_indices: set[int] | None = None,
    minimum_evaluated_frames: int = VIDEO_MIN_EVALUATED_FRAMES,
    frame_offsets_seconds: Iterable[float | None] | None = None,
) -> TemporalConsensus | None:
    """Return robust class evidence only when independent frames agree.

    Each sufficiently confident frame contributes one vote. Valid low-confidence
    frames prove that the source was evaluated, but do not vote against a species:
    a fleeting visitor should not need to occupy most of a retained visit clip.
    At least three frames must be evaluated and a class must own at least two
    votes plus 60% of the confident votes. The reported confidence is the median
    of up to the five strongest independent supporting moments, so one extreme
    frame cannot determine the result and a long tail of empty frames does not
    dilute brief, repeated evidence.
    """
    return assess_temporal_consensus(
        frame_scores,
        minimum_frame_score=minimum_frame_score,
        excluded_class_indices=excluded_class_indices,
        minimum_evaluated_frames=minimum_evaluated_frames,
        frame_offsets_seconds=frame_offsets_seconds,
    ).consensus


def assess_temporal_consensus(
    frame_scores: Iterable[np.ndarray],
    *,
    minimum_frame_score: float,
    excluded_class_indices: set[int] | None = None,
    minimum_evaluated_frames: int = VIDEO_MIN_EVALUATED_FRAMES,
    frame_offsets_seconds: Iterable[float | None] | None = None,
) -> TemporalConsensusAssessment:
    """Assess temporal evidence and retain why a source was rejected.

    Only frames that actually produced a score array count as evaluated. Frames
    closer than 250 ms are one correlated moment and the strongest observation
    represents that moment. This prevents adjacent decodes from manufacturing
    temporal support without making a fleeting subject occupy a fixed fraction
    of a long recording.
    """
    excluded = excluded_class_indices or set()
    minimum_score = min(1.0, max(0.0, float(minimum_frame_score)))
    required_evaluated_frames = max(VIDEO_MIN_EVALUATED_FRAMES, int(minimum_evaluated_frames))
    votes: list[tuple[int, float, float | None, int]] = []
    observations: list[tuple[int, float, float | None, int]] = []
    evaluated_count = 0

    offsets = list(frame_offsets_seconds) if frame_offsets_seconds is not None else []

    expected_size: int | None = None
    for ordinal, raw_scores in enumerate(frame_scores):
        scores = np.asarray(raw_scores, dtype=np.float64).reshape(-1)
        if scores.size == 0 or not np.all(np.isfinite(scores)):
            continue
        if expected_size is None:
            expected_size = int(scores.size)
        if scores.size != expected_size:
            continue
        evaluated_count += 1

        eligible_scores = scores.copy()
        for class_index in excluded:
            if 0 <= class_index < eligible_scores.size:
                eligible_scores[class_index] = -np.inf
        top_index = int(np.argmax(eligible_scores))
        top_score = float(eligible_scores[top_index])
        if not math.isfinite(top_score):
            continue
        raw_offset = offsets[ordinal] if ordinal < len(offsets) else None
        try:
            offset = float(raw_offset) if raw_offset is not None else None
        except (TypeError, ValueError):
            offset = None
        if offset is not None and (not math.isfinite(offset) or offset < 0):
            offset = None
        observations.append((top_index, top_score, offset, ordinal))
        if top_score < minimum_score:
            continue
        votes.append((top_index, top_score, offset, ordinal))

    def _independent(items: list[tuple[int, float, float | None, int]]) -> list[tuple[int, float]]:
        if not items:
            return []
        if not any(offset is not None for _class_index, _score, offset, _ordinal in items):
            return [(class_index, score) for class_index, score, _offset, _ordinal in items]

        selected: list[tuple[int, float, float | None, int]] = []
        for item in sorted(items, key=lambda value: (value[1], -value[3]), reverse=True):
            offset = item[2]
            if offset is None or all(
                selected_offset is None or abs(offset - selected_offset) >= VIDEO_MIN_FRAME_SEPARATION_SECONDS
                for _index, _score, selected_offset, _ordinal in selected
            ):
                selected.append(item)
        selected.sort(key=lambda value: value[3])
        return [(class_index, score) for class_index, score, _offset, _ordinal in selected]

    independent_observations = _independent(observations)
    independent_votes = _independent(votes)

    def _rank_evidence(
        items: list[tuple[int, float]],
        *,
        denominator: int,
    ) -> tuple[TemporalClassEvidence, ...]:
        counts = Counter(class_index for class_index, _score in items)
        evidence: list[TemporalClassEvidence] = []
        for class_index, support_count in counts.items():
            supporting_scores = sorted(
                (score for item_index, score in items if item_index == class_index),
                reverse=True,
            )
            pooled_scores = supporting_scores[:VIDEO_SPARSE_POOL_MAX_FRAMES]
            evidence.append(
                TemporalClassEvidence(
                    class_index=class_index,
                    score=float(statistics.median(pooled_scores)),
                    supporting_frame_count=support_count,
                    support_ratio=support_count / denominator,
                    pooled_frame_count=len(pooled_scores),
                )
            )
        evidence.sort(
            key=lambda item: (item.supporting_frame_count, item.score),
            reverse=True,
        )
        return tuple(evidence)

    ranked_evidence = _rank_evidence(independent_votes, denominator=max(1, len(independent_votes)))
    ranked_observations = _rank_evidence(
        independent_observations,
        denominator=max(1, len(independent_observations)),
    )

    required_support = max(
        VIDEO_MIN_SUPPORTING_FRAMES,
        math.ceil(len(independent_votes) * VIDEO_CLASS_CONSENSUS_RATIO),
    )
    if len(independent_observations) < required_evaluated_frames:
        return TemporalConsensusAssessment(
            consensus=None,
            evaluated_frame_count=evaluated_count,
            independent_frame_count=len(independent_observations),
            confident_frame_count=len(independent_votes),
            required_supporting_frames=required_support,
            ranked_classes=ranked_evidence,
            ranked_observations=ranked_observations,
            reason="insufficient_source_coverage",
        )
    if len(independent_votes) < VIDEO_MIN_SUPPORTING_FRAMES:
        return TemporalConsensusAssessment(
            consensus=None,
            evaluated_frame_count=evaluated_count,
            independent_frame_count=len(independent_observations),
            confident_frame_count=len(independent_votes),
            required_supporting_frames=required_support,
            ranked_classes=ranked_evidence,
            ranked_observations=ranked_observations,
            reason="insufficient_confident_frames",
        )

    winner = ranked_evidence[0]
    if winner.supporting_frame_count < required_support:
        return TemporalConsensusAssessment(
            consensus=None,
            evaluated_frame_count=evaluated_count,
            independent_frame_count=len(independent_observations),
            confident_frame_count=len(independent_votes),
            required_supporting_frames=required_support,
            ranked_classes=ranked_evidence,
            ranked_observations=ranked_observations,
            reason="insufficient_class_agreement",
        )

    consensus = TemporalConsensus(
        winner_index=winner.class_index,
        score=winner.score,
        supporting_frame_count=winner.supporting_frame_count,
        confident_frame_count=len(independent_votes),
        evaluated_frame_count=evaluated_count,
        independent_frame_count=len(independent_observations),
        required_supporting_frames=required_support,
        ranked_classes=ranked_evidence,
    )
    return TemporalConsensusAssessment(
        consensus=consensus,
        evaluated_frame_count=evaluated_count,
        independent_frame_count=len(independent_observations),
        confident_frame_count=len(independent_votes),
        required_supporting_frames=required_support,
        ranked_classes=ranked_evidence,
        ranked_observations=ranked_observations,
        reason="accepted",
    )


def select_temporal_source_consensus(
    source_consensuses: Iterable[SourceTemporalConsensus],
) -> SourceTemporalConsensus | None:
    """Choose a source only when every trustworthy representation agrees.

    Full frames, Frigate-box crops, and detector crops are alternate views of the
    same sampled frames, not independent votes. Each source must therefore reach
    temporal consensus on its own. If trustworthy sources disagree, abstaining is
    safer than choosing whichever transformation happened to be most confident.
    """
    candidates = [item for item in source_consensuses if item.consensus is not None]
    if not candidates:
        return None

    winner_indices = {item.consensus.winner_index for item in candidates if item.consensus is not None}
    if len(winner_indices) != 1:
        return None

    return max(
        candidates,
        key=lambda item: (
            item.consensus.supporting_frame_count / item.consensus.confident_frame_count,
            item.consensus.supporting_frame_count,
            item.consensus.score,
        ),
    )


def build_target_temporal_consensus(
    frame_scores: Iterable[np.ndarray],
    *,
    target_class_indices: set[int],
    minimum_frame_score: float,
    excluded_class_indices: set[int] | None = None,
    frame_offsets_seconds: Iterable[float | None] | None = None,
) -> TemporalConsensus | None:
    """Require repeated positive identification of the existing event species.

    Other birds can dominate a scene without disproving the tracked bird. Only
    crops whose top identification matches the target may support it; secondary
    logits, weak guesses and duplicate crops at one moment cannot lock it in.
    Nonmatching frames still count towards evaluated temporal coverage.
    """
    if not target_class_indices:
        return None
    target_scores: list[np.ndarray] = []
    for raw in frame_scores:
        scores = np.asarray(raw, dtype=np.float64).reshape(-1)
        if not scores.size or not np.all(np.isfinite(scores)) or int(np.argmax(scores)) in target_class_indices:
            target_scores.append(scores)
        else:
            target_scores.append(np.zeros_like(scores))
    consensus = build_temporal_consensus(
        target_scores,
        minimum_frame_score=max(0.6, minimum_frame_score),
        excluded_class_indices=excluded_class_indices,
        frame_offsets_seconds=frame_offsets_seconds,
    )
    return (
        replace(consensus, evaluated_frame_count=consensus.independent_frame_count) if consensus is not None else None
    )


def select_event_temporal_source_consensus(
    source_consensuses: Iterable[SourceTemporalConsensus],
    *,
    target_consensuses: Iterable[SourceTemporalConsensus],
    minimum_tracked_score: float = 0.6,
    tracked_observations: TemporalConsensusAssessment | None = None,
) -> SourceTemporalConsensus | None:
    """Prioritize tracked-object evidence, then a repeatedly identified event target.

    The Frigate crop locates the event's bird; a full-frame winner may identify
    a different visitor. Without either anchor, retain source disagreement
    abstention rather than claiming which bird triggered the event. When the
    tracked crops were seen but could not agree, a scene winner they never
    showed is another visitor, not the event's bird.
    """
    sources = list(source_consensuses)
    tracked = next(
        (
            item
            for item in sources
            if item.input_source == "frigate_hint_crop"
            and item.consensus is not None
            and item.consensus.score >= minimum_tracked_score
        ),
        None,
    )
    if tracked is not None:
        return tracked
    targets = [item for item in target_consensuses if item.consensus is not None]
    region = next(
        (
            item
            for item in sources
            if item.input_source == "frigate_region_crop"
            and item.consensus is not None
            and item.consensus.score >= minimum_tracked_score
        ),
        None,
    )
    if region is not None and any(item.consensus.winner_index != region.consensus.winner_index for item in targets):
        return None
    if targets:
        return max(targets, key=lambda item: (item.consensus.supporting_frame_count, item.consensus.score))
    selected = select_temporal_source_consensus(sources)
    if (
        selected is not None
        and tracked_observations is not None
        and tracked_observations.independent_frame_count >= VIDEO_MIN_SUPPORTING_FRAMES
        and all(
            item.class_index != selected.consensus.winner_index for item in tracked_observations.ranked_observations
        )
    ):
        return None
    return selected


@dataclass(frozen=True)
class VideoConsensusFeedbackEvidence:
    """Temporal support summary evaluated before recording video-taught personalization feedback."""

    supporting_frames: int
    confident_frames: int
    support_ratio: float
    score: float
    outcome: str | None = None
    personalized_rerank_overturned: bool = False
    is_whole_view: bool = False


def extract_video_consensus_evidence(
    result: Mapping[str, Any] | None,
    *,
    video_diagnostics: Mapping[str, Any] | None = None,
    video_input_source: str | None = None,
    video_score: float | None = None,
) -> VideoConsensusFeedbackEvidence | None:
    """Extract temporal consensus evidence from a video result or its diagnostics payload.

    Returns None when no temporal consensus fields exist (for example snapshot fallbacks or
    single-frame reclassifications).
    """
    outcome: str | None = None
    if isinstance(video_diagnostics, Mapping) and video_diagnostics.get("outcome") is not None:
        outcome = str(video_diagnostics.get("outcome")).strip().lower() or None

    personalized_rerank_overturned = bool(isinstance(result, Mapping) and result.get("personalized_rerank_overturned"))

    supporting: int | None = None
    confident: int | None = None
    support_ratio: float | None = None
    raw_score: float | None = None
    fallback_score: float | None = None
    result_label = str(result.get("label") or "").strip().casefold() if isinstance(result, Mapping) else ""

    if isinstance(result, Mapping):
        raw_supporting = result.get("temporal_supporting_frames")
        raw_confident = result.get("temporal_confident_frames")
        raw_ratio = result.get("temporal_support_ratio")
        explicit_raw_score = result.get("temporal_raw_score")
        result_score = result.get("score") if video_score is None else video_score

        if isinstance(raw_supporting, int) and not isinstance(raw_supporting, bool):
            supporting = raw_supporting
        if isinstance(raw_confident, int) and not isinstance(raw_confident, bool):
            confident = raw_confident
        if isinstance(raw_ratio, (int, float)) and not isinstance(raw_ratio, bool) and math.isfinite(float(raw_ratio)):
            support_ratio = float(raw_ratio)
        if isinstance(explicit_raw_score, (int, float)) and not isinstance(explicit_raw_score, bool):
            raw_score = float(explicit_raw_score)
        if isinstance(result_score, (int, float)) and not isinstance(result_score, bool):
            fallback_score = float(result_score)

    resolved_source_key = str(
        video_input_source or (result.get("input_source") if isinstance(result, Mapping) else "") or ""
    ).strip()

    if isinstance(video_diagnostics, Mapping):
        sources = video_diagnostics.get("sources")
        if isinstance(sources, Mapping):
            source_key = resolved_source_key
            source_diag = sources.get(source_key) if source_key else None
            if not isinstance(source_diag, Mapping):
                accepted_entries = [
                    (str(key).strip(), diag)
                    for key, diag in sources.items()
                    if isinstance(diag, Mapping) and str(diag.get("reason") or "").strip().lower() == "accepted"
                ]
                if len(accepted_entries) == 1:
                    source_key, source_diag = accepted_entries[0]
                    if source_key:
                        resolved_source_key = source_key
            if isinstance(source_diag, Mapping):
                diag_confident = source_diag.get("confident_frames")
                top_candidates = source_diag.get("top_candidates")
                first_candidate = (
                    top_candidates[0]
                    if isinstance(top_candidates, list) and top_candidates and isinstance(top_candidates[0], Mapping)
                    else None
                )
                if supporting is None and first_candidate is not None:
                    cand_supporting = first_candidate.get("supporting_frames")
                    if isinstance(cand_supporting, int) and not isinstance(cand_supporting, bool):
                        supporting = cand_supporting
                if confident is None and isinstance(diag_confident, int) and not isinstance(diag_confident, bool):
                    confident = diag_confident
                if support_ratio is None and first_candidate is not None:
                    cand_ratio = first_candidate.get("support_ratio")
                    if isinstance(cand_ratio, (int, float)) and not isinstance(cand_ratio, bool):
                        support_ratio = float(cand_ratio)
                # Prefer raw consensus median from diagnostics over any reranked video_score.
                if raw_score is None and first_candidate is not None:
                    cand_median = first_candidate.get("median_score")
                    cand_label = str(first_candidate.get("label") or "").strip().casefold()
                    if (
                        isinstance(cand_median, (int, float))
                        and not isinstance(cand_median, bool)
                        and (not result_label or not cand_label or cand_label == result_label)
                    ):
                        raw_score = float(cand_median)

    score = raw_score if raw_score is not None else fallback_score
    if supporting is None or confident is None:
        return None
    if score is None:
        if video_score is None:
            return None
        score = float(video_score)

    computed_ratio = (supporting / confident) if confident > 0 else 0.0
    if support_ratio is None or not math.isfinite(support_ratio):
        support_ratio = computed_ratio
    else:
        support_ratio = min(support_ratio, computed_ratio)

    from app.services.classification_input_provenance import classification_evidence

    is_whole_view = False
    for candidate_input in (
        dict(result) if isinstance(result, Mapping) else None,
        {"input_source": video_input_source} if video_input_source else None,
        {"input_source": resolved_source_key} if resolved_source_key else None,
    ):
        if candidate_input is None:
            continue
        parsed_input = classification_evidence(candidate_input)
        if parsed_input is not None and parsed_input.is_whole_view:
            is_whole_view = True
            break

    return VideoConsensusFeedbackEvidence(
        supporting_frames=supporting,
        confident_frames=confident,
        support_ratio=support_ratio,
        score=score,
        outcome=outcome,
        personalized_rerank_overturned=personalized_rerank_overturned,
        is_whole_view=is_whole_view,
    )


def qualifies_for_video_consensus_feedback(
    evidence: VideoConsensusFeedbackEvidence | None,
    *,
    min_confidence_floor: float,
) -> tuple[bool, str]:
    """Return whether video temporal consensus is strong enough to teach initial identification."""
    if evidence is None:
        return False, "missing_evidence"
    if evidence.is_whole_view:
        return False, "whole_view_video"
    if evidence.outcome is not None and evidence.outcome != "accepted":
        return False, "abstained"
    if evidence.personalized_rerank_overturned:
        return False, "personalized_rerank_overturned"
    if evidence.supporting_frames < VIDEO_FEEDBACK_MIN_SUPPORTING_FRAMES:
        return False, "insufficient_supporting_frames"
    if evidence.confident_frames < evidence.supporting_frames or evidence.confident_frames <= 0:
        return False, "invalid_frame_counts"
    effective_ratio = min(evidence.support_ratio, evidence.supporting_frames / evidence.confident_frames)
    if not math.isfinite(effective_ratio) or effective_ratio + 1e-9 < VIDEO_FEEDBACK_MIN_SUPPORT_RATIO:
        return False, "weak_majority"
    required_score = max(VIDEO_FEEDBACK_MIN_CONFIDENCE, float(min_confidence_floor or 0.0))
    if not math.isfinite(evidence.score) or evidence.score < required_score:
        return False, "below_confidence_floor"
    return True, "accepted"
