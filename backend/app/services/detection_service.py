import aiosqlite
import structlog
from app.services.classification_input_provenance import classification_evidence
import os
import asyncio
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, NamedTuple
from app.config import settings
from app.models.classification_evidence import ClassificationEvidence
from app.repositories.detection_repository import INITIAL_LABEL_SOURCE_FRIGATE_SUBLABEL, Detection, DetectionRepository
from app.services.classifier_service import ClassifierService
from app.services.label_integrity import declared_label_format
from app.services.model_taxon_map import capture_scientific_name
from app.services.personalization_service import FEEDBACK_SOURCE_VIDEO_CONSENSUS
from app.services.second_opinion_policy import models_are_same
from app.services.species_catalog_resolver import ShadowResolution, species_catalog_resolver
from app.services.broadcaster import broadcaster
from app.services.range_filter import RangeCandidate, RangeDecision, decide_range_admission
from app.services.range_filter_service import range_filter_service
from app.services.reading_agreement import ReadingAgreement, compare_readings, reading_from_model_output
from app.services.detection_presenter import detection_model_provenance
from app.services.taxonomy.taxonomy_service import taxonomy_service
from app.services.birdweather_service import birdweather_service
from app.services.ha_weather import valid_illuminance_lux
from app.services.video_classification_policy import (
    extract_video_consensus_evidence,
    qualifies_for_video_consensus_feedback,
)
from app.utils.classifier_labels import normalize_classifier_label
from app.utils.owner_confirmation import BirdIdentity, is_same_bird
from app.utils.canonical_species import (
    UNKNOWN_BIRD_DISPLAY_LABEL,
    rewrite_label,
    should_hide_species_label,
    unknown_species_labels,
    user_facing_species_fields,
)
from app.services.held_captures import follow_hold_change
from app.services.held_species import SpeciesNames, is_held_species, with_cached_names
from app.utils.blocked_species import is_blocked_species
from app.utils.frigate import normalize_sub_label
from app.utils.api_datetime import serialize_api_datetime, utc_naive_from_timestamp
from app.utils.tasks import create_background_task
from app.database import get_db

log = structlog.get_logger()


_NON_MODEL_CLASSIFICATION_SOURCES = frozenset({"frigate_fallback", "audio_fallback"})


def _resolved_classification_model_id(classification: dict, shadow: ShadowResolution) -> str | None:
    """The classifier model id that produced a stored detection name (#1216).

    Returns ``None`` when the name came from a Frigate sublabel or audio fallback so
    non-model names are never attributed to a classifier. Prefers the catalogue's
    verified ``registry_id`` for ``shadow.model_artifact_id`` when present, falling
    back to the model id carried on the classification result so custom or
    unregistered models still record provenance.
    """
    source = str(classification.get("source") or "").strip().lower()
    if source in _NON_MODEL_CLASSIFICATION_SOURCES:
        return None
    if shadow.model_artifact_id is not None:
        resolved = species_catalog_resolver.model_id_for_artifact_id(shadow.model_artifact_id)
        if resolved:
            return resolved
    explicit = str(classification.get("model_id") or "").strip()
    return explicit or None


async def _catalog_shadow_resolution(
    classification: dict, scientific_name: str | None, frigate_event: str
) -> ShadowResolution:
    """Resolve the winning output through the catalogue beside the label path.

    Best-effort by design: any failure here degrades to a detection without
    canonical identity, never to a dropped detection.
    """
    output_index = classification.get("index")
    if not isinstance(output_index, int) or output_index < 0:
        return ShadowResolution(verdict="unavailable")
    # Only the checksum the producing model stamped on its result: the model loaded
    # now may have been switched in since this result was computed.
    model_sha256 = classification.get("model_sha256")
    if not isinstance(model_sha256, str) or not model_sha256:
        return ShadowResolution(verdict="unavailable")
    try:
        return await asyncio.to_thread(
            species_catalog_resolver.shadow_resolve,
            model_sha256,
            output_index,
            scientific_name,
            frigate_event,
        )
    except Exception as error:
        log.debug("Catalogue shadow resolution unavailable", event_id=frigate_event, error=str(error))
        return ShadowResolution(verdict="unavailable")


async def _catalog_identity_for_refinement(
    output_index: int | None,
    scientific_name: str | None,
    frigate_event: str,
    *,
    model_sha256: str | None,
) -> ShadowResolution:
    """Shadow-resolve a queued refinement result through the model that produced it.

    A video result can be applied after the owner switches models, or switches a
    regional model's region, which keeps its model id. Only the checksum carried
    with the result names the producing weights; without one, no provenance is
    recorded rather than borrowing the loaded model's.
    """
    if not isinstance(output_index, int) or output_index < 0:
        return ShadowResolution(verdict="unavailable")
    if not isinstance(model_sha256, str) or not model_sha256:
        return ShadowResolution(verdict="unavailable")
    try:
        return await asyncio.to_thread(
            species_catalog_resolver.shadow_resolve,
            model_sha256,
            output_index,
            scientific_name,
            frigate_event,
        )
    except Exception as error:
        log.debug("Catalogue refinement resolution unavailable", event_id=frigate_event, error=str(error))
        return ShadowResolution(verdict="unavailable")


async def _compare_with_snapshot_reading(
    repo: DetectionRepository,
    frigate_event: str,
    *,
    video_label: str,
    video_score: float,
    video_index: int,
    video_model_sha256: str | None,
) -> ReadingAgreement | None:
    """The video reading compared with the capture's snapshot reading (#804), or None when never compared.

    The comparison only informs the record; a failure leaves the readings uncompared and never
    stops the video reading from being recorded.
    """
    try:
        snapshot = await repo.get_snapshot_reading(frigate_event)
        if snapshot is None:
            return None
        # A name taken from Frigate's sub-label is Frigate's opinion, not a reading of this capture.
        if snapshot.label_source == INITIAL_LABEL_SOURCE_FRIGATE_SUBLABEL or should_hide_species_label(
            normalize_classifier_label(snapshot.label)
        ):
            return "cannot_compare"
        threshold = float(settings.classification.threshold or 0.0)
        floor = min(float(getattr(settings.classification, "min_confidence", 0.0) or 0.0), threshold)

        def compare() -> ReadingAgreement:
            first = reading_from_model_output(
                species_catalog_resolver,
                model_sha256=species_catalog_resolver.model_sha256_for_artifact_id(snapshot.model_artifact_id),
                output_index=snapshot.model_output_index,
                label=snapshot.label,
                score=snapshot.score,
            )
            second = reading_from_model_output(
                species_catalog_resolver,
                model_sha256=video_model_sha256,
                output_index=video_index,
                label=video_label,
                score=video_score,
            )
            return compare_readings(first, second, floor=floor)

        return await asyncio.to_thread(compare)
    except Exception as error:
        log.warning(
            "Snapshot and video readings could not be compared", event_id=frigate_event, error=type(error).__name__
        )
        return None


TAXONOMY_LOOKUP_TIMEOUT_SECONDS = max(0.5, float(os.getenv("TAXONOMY_LOOKUP_TIMEOUT_SECONDS", "3")))


async def _lookup_capture_taxonomy(
    label: str,
    *,
    operation: Literal["detection save", "video identification"],
    db: aiosqlite.Connection | None = None,
    model_sha256: str | None = None,
    output_index: int | None = None,
) -> dict:
    kwargs: dict[str, object] = {}
    if db is not None:
        kwargs["db"] = db
    if isinstance(model_sha256, str) and model_sha256 and type(output_index) is int and output_index >= 0:
        kwargs["model_sha256"] = model_sha256
        kwargs["output_index"] = output_index
    try:
        lookup = taxonomy_service.get_names(label, **kwargs)
        taxonomy = await asyncio.wait_for(lookup, timeout=TAXONOMY_LOOKUP_TIMEOUT_SECONDS)
    except TimeoutError:
        log.warning(
            f"Taxonomy lookup timed out during {operation}",
            label=label,
            timeout_seconds=TAXONOMY_LOOKUP_TIMEOUT_SECONDS,
        )
        return {}
    except Exception as exc:
        log.warning(f"Taxonomy lookup failed during {operation}", label=label, error=type(exc).__name__)
        return {}
    return taxonomy if isinstance(taxonomy, dict) else {}


def _reportable_species(scientific_name: str | None) -> bool:
    return bool(scientific_name) and scientific_name != "Unknown Bird"


_THRESHOLD_REASONS = frozenset({"threshold_passed", "threshold_passed_with_sublabel_disagreement_guard"})


@dataclass(frozen=True)
class RangeSelection:
    """A selection with the range rule's decision, kept so a skip can be recorded."""

    top: dict | None
    reason: str | None
    decision: RangeDecision | None = None
    chosen: RangeCandidate | None = None


@dataclass(frozen=True)
class OwnerRequestIdentity:
    """What a visit was called, and whether by its owner, when they asked for a reclassification."""

    category_name: str | None
    owner_named: bool

    @classmethod
    def of(cls, detection: Detection) -> "OwnerRequestIdentity":
        return cls(detection.category_name, bool(detection.manual_tagged))

    def named_since(self, current: Detection) -> bool:
        return bool(current.manual_tagged) and self != OwnerRequestIdentity.of(current)


# A request restored after a restart: nobody can tell what the owner saw, so any name of theirs stands.
UNKNOWN_REQUEST_IDENTITY = OwnerRequestIdentity(None, False)


class NonBirdSaveRejection(NamedTuple):
    """Carry the admission decision while preserving two-value save callers."""

    changed: Literal[False] = False
    was_inserted: Literal[False] = False

    def __bool__(self) -> Literal[False]:
        return False


class DetectionService:
    """
    Centralized service for processing and saving detections.

    Shared logic used by:
    - EventProcessor (real-time MQTT events)
    - BackfillService (historical API events)
    """

    def __init__(self, classifier: ClassifierService):
        self.classifier = classifier
        self.broadcaster = broadcaster

    async def is_known_nonbird(self, classification: dict) -> bool:
        # Skipped confident outputs remain admission evidence, never the
        # producer identity of a borrowed label or a lower-ranked bird.
        candidates = classification.get("admission_candidates", [])
        candidates = candidates if isinstance(candidates, list) else []
        for candidate in [classification, *candidates]:
            if not isinstance(candidate, dict):
                continue
            if (
                await asyncio.to_thread(
                    species_catalog_resolver.fresh_output_group,
                    candidate.get("model_sha256"),
                    candidate.get("index"),
                    candidate.get("label"),
                )
                == "nonbird"
            ):
                return True
        return False

    @staticmethod
    def _required_threshold(label: str, frigate_sub_label: str | None) -> tuple[float, str]:
        threshold = float(settings.classification.threshold or 0.0)
        sublabel = normalize_sub_label(frigate_sub_label)
        if (
            not settings.classification.trust_frigate_sublabel
            and sublabel
            and label
            and sublabel.casefold() != label.strip().casefold()
        ):
            return max(threshold, min(0.95, threshold + 0.20)), "threshold_passed_with_sublabel_disagreement_guard"
        return threshold, "threshold_passed"

    @staticmethod
    def _build_unknown_catchall(classification: dict, *, source: str) -> dict:
        """Preserve runtime provenance while hiding an untrusted species label."""
        return {
            "label": "Unknown Bird",
            "score": float(classification["score"]),
            "index": classification.get("index", -1),
            "source": source,
            **{
                key: classification[key]
                for key in (
                    "inference_provider",
                    "inference_backend",
                    "model_id",
                    "model_name",
                    "model_sha256",
                    "input_source",
                    "input_is_cropped",
                )
                if key in classification
            },
        }

    def filter_and_label(
        self,
        classification: dict,
        frigate_event: str,
        frigate_sub_label: str = None,
        frigate_score: float = None,
        frigate_sub_label_score: float = None,
    ) -> tuple[dict | None, str | None]:
        """
        Apply filtering and relabeling rules to a classification result.
        Returns (result_dict, reason_code).
        reason_code is populated when result is None (skip reason) or informative when result exists.
        """
        frigate_sub_label = normalize_sub_label(frigate_sub_label)
        top = classification
        try:
            score = float(top["score"])
        except (KeyError, TypeError, ValueError):
            log.warning("Invalid classification score", event_id=frigate_event, score=top.get("score"))
            return None, "invalid_score"
        if not math.isfinite(score) or not 0 <= score <= 1:
            log.warning(
                "Invalid classification probability", event_id=frigate_event, score=score, label=top.get("label")
            )
            return None, "invalid_score"
        top = {**top, "score": score}
        label = normalize_classifier_label(top["label"])
        top = {**top, "label": label}
        original_label = label

        # Relabel unknown bird classifications
        if label in settings.classification.unknown_bird_labels:
            log.info("Relabeled to Unknown Bird", original=label, event_id=frigate_event)
            label = "Unknown Bird"
            top = {**top, "label": label}

        if should_hide_species_label(label, extra_unknown_labels=unknown_species_labels()):
            log.info("Discarding classifier abstention label", label=label, event_id=frigate_event)
            return None, "abstention_label"

        # Determine effective minimum confidence (floor)
        # If user sets threshold lower than min_confidence, use threshold as floor
        effective_min = min(settings.classification.min_confidence, settings.classification.threshold)

        # Check minimum confidence floor
        below_min_confidence = score < effective_min

        # Check primary threshold, with stricter guard when Frigate sublabel disagrees
        # and Frigate trust is disabled.
        required_threshold, threshold_reason = self._required_threshold(original_label, frigate_sub_label)
        sublabel_disagrees = threshold_reason == "threshold_passed_with_sublabel_disagreement_guard"

        below_threshold = score < required_threshold

        if (
            not below_threshold
            and species_catalog_resolver.cached_output_group(top.get("model_sha256"), top.get("index"), top["label"])
            == "nonbird"
        ):
            return None, "non_bird"

        # Filter out blocked labels (case-insensitive).
        # Also check the parenthetical-stripped label (e.g. "Cassin's Finch (Adult Male)" →
        # "Cassin's Finch") so that users can block a species by its base name regardless of
        # the plumage/age variant the model outputs.  Also check the Frigate sub_label, which
        # is always the plain common name and may differ from the (possibly parenthetical-laden)
        # local-model label.
        if is_blocked_species(
            blocked_labels=settings.classification.blocked_labels,
            blocked_species=getattr(settings.classification, "blocked_species", []),
            label=label,
            extra_labels=[frigate_sub_label],
        ):
            log.debug("Filtered blocked label", label=label, event_id=frigate_event)
            return None, "blocked_label"

        if not below_threshold:
            return top, threshold_reason

        # Classification failed primary threshold - check if we can fall back to Frigate sublabel
        if settings.classification.trust_frigate_sublabel and frigate_sub_label:
            final_score = (
                frigate_sub_label_score
                if frigate_sub_label_score is not None
                else max(score, settings.classification.threshold)
            )

            # Frigate sublabel exists - use it as fallback regardless of confidence
            log.info(
                "Using Frigate sublabel as fallback",
                frigate_label=frigate_sub_label,
                yawamf_label=original_label,
                yawamf_score=score,
                final_score=final_score,
                event_id=frigate_event,
            )
            # The classifier's own output index belongs to a different label; carrying
            # it would attribute this borrowed species to a model output.
            return {
                "label": frigate_sub_label,
                "score": final_score,
                "index": -1,
                "source": "frigate_fallback",
                "input_source": "frigate_sublabel",
            }, "frigate_fallback"

        # Check for "Unknown Bird" catch-all (middle ground between min_confidence and threshold)
        if not below_min_confidence:
            log.info(
                "Low confidence detection, saving as Unknown",
                original=original_label,
                score=score,
                required_threshold=required_threshold,
                sublabel_disagrees=sublabel_disagrees,
                event_id=frigate_event,
            )
            return self._build_unknown_catchall(top, source="low_confidence_catchall"), "unknown_catchall"

        # No fallback available or below absolute floor
        if below_min_confidence:
            log.debug("Below minimum confidence", score=score, min=effective_min, event_id=frigate_event)
            return None, "low_confidence"
        else:
            # This branch implies (not below_min and below_threshold) which is handled by catch-all above
            # But just in case logic drifts:
            log.debug(
                "Below threshold", score=score, threshold=settings.classification.threshold, event_id=frigate_event
            )
            return None, "below_threshold"

    def select_usable_classification(
        self,
        classifications: list[dict],
        frigate_event: str,
        frigate_sub_label: str = None,
        frigate_score: float = None,
        frigate_sub_label_score: float = None,
    ) -> tuple[dict | None, str | None]:
        """Return the first classifier result that survives filtering, range rule included.

        Some model artifacts expose abstention classes such as "Unknown" or
        "No detection". Those classes are diagnostics, not useful species
        labels, so lower-ranked concrete species should still get a chance.
        """
        selection = self.select_with_range(
            classifications,
            frigate_event,
            frigate_sub_label,
            frigate_score,
            frigate_sub_label_score,
        )
        return selection.top, selection.reason

    def select_with_range(
        self,
        classifications: list[dict],
        frigate_event: str,
        frigate_sub_label: str = None,
        frigate_score: float = None,
        frigate_sub_label_score: float = None,
    ) -> RangeSelection:
        """Select as every other rule does, then apply the range rule to that choice (#696).

        A selection the range rule cannot judge (no active list, an unknown-bird
        catch-all, a label without an exact identity) passes unchanged. An
        out-of-range selection is replaced by the best in-range lower-ranked
        output that clears every other rule, or else set aside with the reason
        ``out_of_range``.
        """
        top, reason, index = self._select_unfiltered(
            classifications,
            frigate_event,
            frigate_sub_label,
            frigate_score,
            frigate_sub_label_score,
        )
        if top is None or reason == "unknown_catchall":
            return RangeSelection(top, reason)
        active = range_filter_service.active_list()
        if active is None:
            return RangeSelection(top, reason)

        selected = range_filter_service.candidate(top, admissible=True)
        alternatives: list[RangeCandidate] = []
        alternative_results: list[tuple[dict | None, str | None]] = []
        if index is not None and top.get("source") != "frigate_fallback":
            for classification in list(classifications or [])[index + 1 :]:
                clean = {key: value for key, value in classification.items() if key != "admission_candidates"}
                result, result_reason = self.filter_and_label(
                    clean, frigate_event, frigate_sub_label, frigate_score, frigate_sub_label_score
                )
                admissible = (
                    result is not None
                    and result_reason in _THRESHOLD_REASONS
                    and not should_hide_species_label(
                        result.get("label"), extra_unknown_labels=unknown_species_labels()
                    )
                )
                alternatives.append(range_filter_service.candidate(clean, admissible=admissible))
                alternative_results.append((result, result_reason))

        decision = decide_range_admission(
            [selected, *alternatives],
            active_list=active,
            threshold=float(settings.classification.threshold or 0.0),
        )
        if decision.outcome == "fallback" and decision.chosen_index is not None:
            chosen = alternatives[decision.chosen_index - 1]
            chosen_result, chosen_reason = alternative_results[decision.chosen_index - 1]
            fallback = {
                **(chosen_result or {}),
                "range_fallback": {
                    "original_label": selected.label,
                    "original_score": selected.score,
                    "original_species_id": selected.species_id,
                    "region_code": active.region_code,
                },
            }
            if top.get("admission_candidates"):
                fallback["admission_candidates"] = top["admission_candidates"]
            log.info(
                "Range filter replaced an out-of-range prediction",
                event_id=frigate_event,
                original=selected.label,
                chosen=chosen.label,
                region=active.region_code,
            )
            return RangeSelection(fallback, chosen_reason, decision, chosen)
        if decision.outcome == "skipped":
            log.info(
                "Range filter set aside an out-of-range prediction",
                event_id=frigate_event,
                label=selected.label,
                region=active.region_code,
            )
            return RangeSelection(None, "out_of_range", decision)
        return RangeSelection(top, reason, decision)

    async def record_range_skip(
        self,
        classifications: list[dict],
        frigate_event: str,
        frigate_sub_label: str | None = None,
        frigate_score: float | None = None,
        frigate_sub_label_score: float | None = None,
        *,
        camera: str | None,
        detected_at: datetime | None,
    ) -> None:
        """Remember a detection the range rule set aside, so a genuine vagrant can be recovered."""
        selection = self.select_with_range(
            classifications, frigate_event, frigate_sub_label, frigate_score, frigate_sub_label_score
        )
        decision = selection.decision
        if decision is None or decision.outcome != "skipped" or decision.original is None:
            return
        active = range_filter_service.current_list
        await range_filter_service.record_decision(
            frigate_event=frigate_event,
            outcome="skipped",
            original_label=decision.original.label,
            original_score=decision.original.score,
            original_species_id=decision.original.species_id,
            chosen_label=None,
            chosen_score=None,
            region_code=active.region_code if active else "",
            camera=camera,
            detected_at=detected_at,
        )

    def _select_unfiltered(
        self,
        classifications: list[dict],
        frigate_event: str,
        frigate_sub_label: str = None,
        frigate_score: float = None,
        frigate_sub_label_score: float = None,
    ) -> tuple[dict | None, str | None, int | None]:
        """Every admission rule except range; also returns which output was chosen (None for Frigate's)."""
        last_reason: str | None = None
        admission_candidates: list[dict] = []
        for position, classification in enumerate(classifications or []):
            classification = {key: value for key, value in classification.items() if key != "admission_candidates"}
            top, reason = self.filter_and_label(
                classification,
                frigate_event,
                frigate_sub_label,
                frigate_score,
                frigate_sub_label_score,
            )
            if top:
                if admission_candidates:
                    top = {**top, "admission_candidates": admission_candidates}
                return top, reason, position
            if reason == "blocked_label":
                label = normalize_classifier_label(classification["label"])
                threshold, _ = self._required_threshold(label, frigate_sub_label)
                if float(classification["score"]) >= threshold:
                    admission_candidates.append(
                        {
                            "model_sha256": classification.get("model_sha256"),
                            "index": classification.get("index"),
                            "label": label,
                        }
                    )
            if reason == "non_bird":
                return None, reason, None
            last_reason = reason
        fallback_label = normalize_sub_label(frigate_sub_label)
        if settings.classification.trust_frigate_sublabel and fallback_label:
            final_score = (
                frigate_sub_label_score
                if frigate_sub_label_score is not None
                else max(settings.classification.min_confidence, settings.classification.threshold)
            )
            return (
                {
                    "label": fallback_label,
                    "score": final_score,
                    "index": -1,
                    "source": "frigate_fallback",
                    "input_source": "frigate_sublabel",
                    **({"admission_candidates": admission_candidates} if admission_candidates else {}),
                },
                "frigate_fallback",
                None,
            )
        return None, last_reason, None

    def select_manual_reclassification(
        self,
        classifications: list[dict],
        frigate_event: str,
        frigate_sub_label: str = None,
        frigate_score: float = None,
        frigate_sub_label_score: float = None,
    ) -> tuple[dict | None, str | None]:
        """Select a concrete result that is safe to apply on explicit reanalysis.

        A click on "reclassify" authorizes a new model run, not a confidence-
        threshold bypass. The normal live path may retain a mid-confidence result
        as ``Unknown Bird``; applying that catch-all during a manual run would
        silently downgrade a known identification. Manual reanalysis therefore
        requires the same concrete, above-threshold species evidence as a normal
        promotion.
        """
        selected, reason = self.select_usable_classification(
            classifications,
            frigate_event,
            frigate_sub_label,
            frigate_score,
            frigate_sub_label_score,
        )
        if selected is None:
            return None, reason
        if should_hide_species_label(
            selected.get("label"),
            extra_unknown_labels=unknown_species_labels(),
        ):
            return None, "below_threshold" if reason == "unknown_catchall" else (reason or "abstention_label")
        return selected, reason

    async def _is_blocked_with_taxonomy(
        self,
        *,
        label: str,
        scientific_name: str | None = None,
        common_name: str | None = None,
        taxa_id: int | None = None,
        extra_labels: list[str] | None = None,
        repo: "DetectionRepository | None" = None,
    ) -> bool:
        """Blocked-species check that bridges name variants via the taxonomy cache.

        A species blocked under one name or ``taxa_id`` must still be caught when the
        incoming label is a different variant. When identity is incomplete — the live
        taxonomy lookup timed out, or a write path (e.g. video promotion) skipped
        enrichment — fill the gaps from the taxonomy cache (a local read that never hangs
        on the network) before deciding. Abstention / unknown labels are never enriched.
        """
        species = await with_cached_names(SpeciesNames(label, scientific_name, common_name, taxa_id), repo)
        return is_blocked_species(
            blocked_labels=settings.classification.blocked_labels,
            blocked_species=getattr(settings.classification, "blocked_species", []),
            label=label,
            scientific_name=species.scientific_name,
            common_name=species.common_name,
            taxa_id=species.taxa_id,
            extra_labels=list(extra_labels or []),
        )

    async def save_detection(
        self,
        frigate_event: str,
        camera: str,
        start_time: float,
        classification: dict,
        frigate_score: float = None,
        sub_label: str = None,
        audio_confirmed: bool = False,
        audio_species: str = None,
        audio_score: float = None,
        temperature: float = None,
        weather_condition: str = None,
        weather_cloud_cover: float = None,
        weather_wind_speed: float = None,
        weather_wind_direction: float = None,
        weather_precipitation: float = None,
        weather_rain: float = None,
        weather_snowfall: float = None,
        illuminance_lux: float | None = None,
        end_time: float | None = None,
        report_to_birdweather: bool = True,
    ) -> tuple[bool, bool]:
        """
        Save or update a detection in the database and broadcast the event.
        Returns (changed, was_inserted).

        ``report_to_birdweather`` is false for a replay of history: those sightings were
        reported when they happened, and BirdWeather keeps every submission as a new one.
        """
        try:
            score = float(classification["score"])
        except (KeyError, TypeError, ValueError):
            return False, False
        if not math.isfinite(score) or not 0 <= score <= 1:
            log.warning("Refusing to save invalid probability", event_id=frigate_event, score=score)
            return False, False
        if await self.is_known_nonbird(classification):
            log.info("Rejected known non-bird model result", event_id=frigate_event)
            return NonBirdSaveRejection()
        sub_label = normalize_sub_label(sub_label)

        # 1. Normalize names (Bidirectional Scientific <-> Common)
        label = rewrite_label(classification["label"])
        taxonomy = await _lookup_capture_taxonomy(
            label,
            operation="detection save",
            model_sha256=classification.get("model_sha256")
            if classification.get("source") != "frigate_fallback"
            else None,
            output_index=classification.get("index") if classification.get("source") != "frigate_fallback" else None,
        )
        common_name = taxonomy.get("common_name")
        taxa_id = taxonomy.get("taxa_id")

        # Preserve raw broad/non-species classifier labels in category_name for
        # diagnostics, but surface them to the rest of the app as Unknown Bird.
        if should_hide_species_label(label):
            scientific_name = None
            common_name = None
            taxa_id = None
        else:
            scientific_name = capture_scientific_name(
                taxonomy,
                classification["label"] if classification.get("source") != "frigate_fallback" else None,
                label_format=declared_label_format(
                    classification.get("model_id"), model_sha256=classification.get("model_sha256")
                ),
            )

        # Re-check blocked list against taxonomy-resolved canonical names so that
        # blocking by scientific name catches models that output common names and vice versa.
        extra_block_labels = [UNKNOWN_BIRD_DISPLAY_LABEL] if should_hide_species_label(label) else []
        if await self._is_blocked_with_taxonomy(
            label=label,
            scientific_name=scientific_name,
            common_name=common_name,
            taxa_id=taxa_id,
            extra_labels=extra_block_labels,
        ):
            log.debug(
                "Filtered blocked species via taxonomy",
                label=label,
                scientific_name=scientific_name,
                event_id=frigate_event,
            )
            return False, False

        # 2. Determine display name based on user preference
        display_name = label
        if should_hide_species_label(label):
            display_name = UNKNOWN_BIRD_DISPLAY_LABEL
        else:
            # Try localized name first if notification_language is non-English
            display_lang = getattr(settings.notifications, "notification_language", None)
            localized_name = None
            if display_lang and display_lang != "en" and taxa_id:
                try:
                    localized_name = await taxonomy_service.get_localized_common_name(taxa_id, display_lang)
                except Exception as exc:
                    log.debug(
                        "Localized display name lookup failed", taxa_id=taxa_id, lang=display_lang, error=str(exc)
                    )

            if localized_name:
                display_name = localized_name
            elif settings.classification.display_common_names and common_name:
                display_name = common_name
            elif not settings.classification.display_common_names and scientific_name:
                display_name = scientific_name

        shadow = await _catalog_shadow_resolution(classification, scientific_name, frigate_event)
        classification_model_id = _resolved_classification_model_id(classification, shadow)
        held_for_review = await is_held_species(
            SpeciesNames(
                label,
                scientific_name,
                common_name,
                taxa_id,
                species_id=shadow.species_id,
                other_names=(display_name, classification["label"]),
            )
        )

        async with get_db() as db:
            repo = DetectionRepository(db)

            category_name = classification["label"]
            timestamp = utc_naive_from_timestamp(start_time)

            detection = Detection(
                detection_time=timestamp,
                classification_input=classification_evidence(classification),
                detection_index=classification["index"],
                species_id=shadow.species_id,
                model_artifact_id=shadow.model_artifact_id,
                model_output_index=shadow.model_output_index,
                classification_model_id=classification_model_id,
                score=score,
                display_name=display_name,
                category_name=category_name,
                frigate_event=frigate_event,
                camera_name=camera,
                held_for_review=held_for_review,
                frigate_score=frigate_score,
                sub_label=sub_label,
                audio_confirmed=audio_confirmed,
                audio_species=audio_species,
                audio_score=audio_score,
                temperature=temperature,
                weather_condition=weather_condition,
                weather_cloud_cover=weather_cloud_cover,
                weather_wind_speed=weather_wind_speed,
                weather_wind_direction=weather_wind_direction,
                weather_precipitation=weather_precipitation,
                weather_rain=weather_rain,
                weather_snowfall=weather_snowfall,
                # Untrusted sensor input: anything but a finite in-range value is no reading.
                illuminance_lux=valid_illuminance_lux(illuminance_lux),
                scientific_name=scientific_name,
                common_name=common_name,
                taxa_id=taxa_id,
            )

            await repo.lock_for_write()
            previous = await repo.get_by_frigate_event(frigate_event)
            # BirdWeather hears of a visit once: from the first save that names a species.
            birdweather_due = (
                report_to_birdweather
                and _reportable_species(scientific_name)
                and not (previous and _reportable_species(previous.scientific_name))
            )
            # Atomic upsert: insert or update only if score is higher
            was_inserted, was_updated = await repo.upsert_if_higher_score(
                detection,
                birdweather_report_due=birdweather_due,
                initial_label_source=(
                    INITIAL_LABEL_SOURCE_FRIGATE_SUBLABEL
                    if classification.get("source") == "frigate_fallback"
                    else None
                ),
            )
            if end_time is not None:
                from app.repositories.visit_repository import VisitRepository

                await VisitRepository(db).save_event_bounds(frigate_event, start_time, end_time)
            changed = was_inserted or was_updated

            range_fallback = classification.get("range_fallback")
            if changed and isinstance(range_fallback, dict):
                await range_filter_service.record_decision(
                    frigate_event=frigate_event,
                    outcome="fallback",
                    original_label=str(range_fallback.get("original_label") or ""),
                    original_score=float(range_fallback.get("original_score") or 0.0),
                    original_species_id=range_fallback.get("original_species_id"),
                    chosen_label=str(classification.get("label") or ""),
                    chosen_score=score,
                    region_code=str(range_fallback.get("region_code") or ""),
                    camera=camera,
                    detected_at=timestamp,
                    db=db,
                )

            if changed:
                from app.services.review_queue_cache import invalidate_review_queue_cache

                invalidate_review_queue_cache()
                persisted = await repo.get_by_frigate_event(frigate_event) or detection
                left_history = bool(
                    persisted.held_for_review and previous and not previous.held_for_review and not previous.is_hidden
                )
                if previous and bool(previous.held_for_review) != bool(persisted.held_for_review):
                    await follow_hold_change(
                        repo, persisted, was_held=bool(previous.held_for_review), previous=previous
                    )
                log.info(
                    "Saved detection",
                    event_id=frigate_event,
                    species=display_name,
                    scientific=scientific_name,
                    score=score,
                    frigate_score=frigate_score,
                    audio_confirmed=audio_confirmed,
                    weather=weather_condition,
                )

                public_species = user_facing_species_fields(
                    display_name=persisted.display_name,
                    category_name=persisted.category_name,
                    scientific_name=persisted.scientific_name,
                    common_name=persisted.common_name,
                    taxa_id=persisted.taxa_id,
                )
                # NOTE: audio_species and common_name in this SSE payload are raw stored values
                # (potentially non-English from BirdNET-Go). Per-client localization is not
                # possible here — the broadcast is language-agnostic. Clients should re-fetch
                # via GET /events for localized names.
                model_id, model_name, model_artifact_id, model_output_index = detection_model_provenance(
                    classification_model_id=persisted.classification_model_id,
                    model_artifact_id=persisted.model_artifact_id,
                    model_output_index=persisted.model_output_index,
                )
                await self.broadcaster.broadcast(
                    {
                        "type": "detection",
                        "data": {
                            "frigate_event": frigate_event,
                            "display_name": public_species["display_name"],
                            "category_name": public_species["category_name"],
                            "scientific_name": public_species["scientific_name"],
                            "common_name": public_species["common_name"],
                            "taxa_id": public_species["taxa_id"],
                            "model_id": model_id,
                            "model_name": model_name,
                            "model_artifact_id": model_artifact_id,
                            "model_output_index": model_output_index,
                            "score": score,
                            "timestamp": serialize_api_datetime(timestamp),
                            "camera": camera,
                            "is_hidden": persisted.is_hidden,
                            "held_for_review": persisted.held_for_review,
                            "left_history": left_history,
                            "is_favorite": persisted.is_favorite,
                            "frigate_score": frigate_score,
                            "sub_label": sub_label,
                            "manual_tagged": persisted.manual_tagged,
                            **{
                                field: value.model_dump(mode="json")
                                if isinstance(value := getattr(persisted, field, None), ClassificationEvidence)
                                else None
                                for field in ("classification_input", "initial_classification_input")
                            },
                            "audio_confirmed": audio_confirmed,
                            "audio_species": audio_species,
                            "audio_score": audio_score,
                            "temperature": temperature,
                            "weather_condition": weather_condition,
                            "weather_cloud_cover": weather_cloud_cover,
                            "weather_wind_speed": weather_wind_speed,
                            "weather_wind_direction": weather_wind_direction,
                            "weather_precipitation": weather_precipitation,
                            "weather_rain": weather_rain,
                            "weather_snowfall": weather_snowfall,
                            "illuminance_lux": persisted.illuminance_lux,
                        },
                    }
                )

                # 3. Report to BirdWeather (if enabled). A better frame of the same visit updates the
                # row, and BirdWeather would count a second submission as a second sighting. A held
                # capture was saved as still owing its report, which follow_hold_change sends when the
                # owner or a later reading releases it.
                if birdweather_due and not persisted.held_for_review:
                    # Run in background to not block the main loop
                    create_background_task(
                        birdweather_service.report_detection(
                            scientific_name=scientific_name,
                            common_name=common_name,
                            confidence=score,
                            timestamp=timestamp,
                        ),
                        name=f"birdweather_report:{frigate_event}",
                    )

            return changed, was_inserted

    async def get_detection_by_frigate_event(self, frigate_event: str) -> Detection | None:
        """Fetch a detection by Frigate event ID."""
        async with get_db() as db:
            repo = DetectionRepository(db)
            return await repo.get_by_frigate_event(frigate_event)

    @staticmethod
    def _range_skips_result(
        *, label: str, score: float, index: int | None, model_sha256: str | None, owner_confirmed: bool
    ) -> bool:
        """Whether the range rule sets aside an asynchronous result for this visit (#696)."""
        decision = decide_range_admission(
            [
                range_filter_service.candidate(
                    {"label": label, "score": score, "index": index, "model_sha256": model_sha256},
                    admissible=True,
                )
            ],
            active_list=range_filter_service.active_list(),
            threshold=float(settings.classification.threshold or 0.0),
            owner_confirmed=owner_confirmed,
        )
        return decision.outcome == "skipped"

    async def automatic_species_refusal(
        self, *, label: str, score: float, index: int | None, model_sha256: str | None = None
    ) -> str | None:
        """Why ``apply_video_result`` would refuse to name a visit ``label`` automatically, or None.

        The same species gates the automatic write applies: Unknown or abstention labels,
        catalogued non-birds, blocked species and the range rule. Score and identity-specific
        gates are not judged here.
        """
        if should_hide_species_label(normalize_classifier_label(label)):
            return "unknown"
        if await self.is_known_nonbird({"model_sha256": model_sha256, "index": index, "label": label}):
            return "non_bird"
        if await self._is_blocked_with_taxonomy(label=label):
            return "blocked"
        if self._range_skips_result(
            label=label, score=score, index=index, model_sha256=model_sha256, owner_confirmed=False
        ):
            return "out_of_range"
        return None

    async def _broadcast_identification_update(
        self, frigate_event: str, updated: Detection, *, moved_to_garden: bool = False, left_history: bool = False
    ) -> None:
        """Tell open pages what a visit's identification reads now, and whether it just left for Garden.

        ``left_history`` says a capture that was in history now waits for the owner.
        """
        # NOTE: same SSE raw-name limitation as the detection broadcast above.
        public_species = user_facing_species_fields(
            display_name=updated.display_name,
            category_name=updated.category_name,
            scientific_name=updated.scientific_name,
            common_name=updated.common_name,
            taxa_id=updated.taxa_id,
        )
        model_id, model_name, model_artifact_id, model_output_index = detection_model_provenance(
            classification_model_id=updated.classification_model_id,
            model_artifact_id=updated.model_artifact_id,
            model_output_index=updated.model_output_index,
        )
        await self.broadcaster.broadcast(
            {
                "type": "detection_updated",
                "data": {
                    "frigate_event": frigate_event,
                    "display_name": public_species["display_name"],
                    "category_name": public_species["category_name"],
                    "score": updated.score,
                    "timestamp": serialize_api_datetime(updated.detection_time),
                    "camera": updated.camera_name,
                    "is_hidden": updated.is_hidden,
                    "held_for_review": updated.held_for_review,
                    "left_history": left_history,
                    "is_favorite": updated.is_favorite,
                    "manual_tagged": updated.manual_tagged,
                    **{
                        field: value.model_dump(mode="json")
                        if isinstance(value := getattr(updated, field, None), ClassificationEvidence)
                        else None
                        for field in ("classification_input", "initial_classification_input")
                    },
                    "audio_confirmed": updated.audio_confirmed,
                    "audio_species": updated.audio_species,
                    "audio_score": updated.audio_score,
                    "scientific_name": public_species["scientific_name"],
                    "common_name": public_species["common_name"],
                    "taxa_id": public_species["taxa_id"],
                    "model_id": model_id,
                    "model_name": model_name,
                    "model_artifact_id": model_artifact_id,
                    "model_output_index": model_output_index,
                    "video_classification_label": updated.video_classification_label,
                    "video_classification_score": updated.video_classification_score,
                    "video_classification_status": updated.video_classification_status,
                    "video_classification_provider": updated.video_classification_provider,
                    "video_classification_backend": updated.video_classification_backend,
                    "video_classification_model_id": updated.video_classification_model_id,
                    "video_classification_input_source": updated.video_classification_input_source,
                    "video_classification_timestamp": serialize_api_datetime(updated.video_classification_timestamp),
                    "moved_to_garden": moved_to_garden,
                },
            }
        )

    async def _announce_garden_move(self, frigate_event: str) -> None:
        """Say that a visit announced as visible a moment ago is now hidden, because Garden has it.

        Without this an open page keeps the visit in bird history and offers a Move to Garden that
        can only fail. The name and the move are already saved, so a failure here stays here.
        """
        try:
            async with get_db() as db:
                hidden = await DetectionRepository(db).get_by_frigate_event(frigate_event)
            if hidden:
                await self._broadcast_identification_update(frigate_event, hidden, moved_to_garden=True)
        except Exception as exc:
            log.warning(
                "Open pages were not told of a move to Garden", event_id=frigate_event, error=type(exc).__name__
            )

    async def apply_video_result(
        self,
        frigate_event: str,
        video_label: str,
        video_score: float,
        video_index: int,
        manual_tagged: bool = False,
        video_provider: str | None = None,
        video_backend: str | None = None,
        video_model_id: str | None = None,
        video_input_source: str | None = None,
        video_diagnostics: dict | None = None,
        video_consensus_evidence: Mapping[str, Any] | None = None,
        persist_video_result: bool = True,
        video_model_sha256: str | None = None,
        input_evidence: ClassificationEvidence | None = None,
        admission_candidates: list[dict] | None = None,
        range_fallback: dict | None = None,
        whole_frame_correction_of: ClassificationEvidence | None = None,
        compare_snapshot: bool = True,
        requested_for: OwnerRequestIdentity | None = None,
    ) -> bool | None | NonBirdSaveRejection:
        """
        Process a trustworthy asynchronous classification result.

        ``persist_video_result`` is false for standalone snapshot work and HQ crop consensus so
        they cannot mark a video job complete or replace its provenance. A video job that falls
        back to a snapshot records its completion with ``compare_snapshot`` false.

        ``whole_frame_correction_of`` is the whole-frame input an HQ crop consensus is
        correcting. That correction never touches a hidden visit, and the write applies only
        while the visit is still visible and still carries that input.

        ``requested_for`` is what the visit was called when the owner asked for this
        reclassification. If they named the bird themselves since, their name stands and the
        result is only recorded, as an automatic one would be.

        Override the primary ID when:
        - the action is an explicit/manual reclassification, or
        - the existing primary ID is an unknown-bird label, or
        - the video score clears a reliability gate for automated promotion.
        """
        known_nonbird = await self.is_known_nonbird(
            {
                "model_sha256": video_model_sha256,
                "index": video_index,
                "label": video_label,
                "admission_candidates": admission_candidates or [],
            }
        )
        async with get_db() as db:
            repo = DetectionRepository(db)
            existing = await repo.get_by_frigate_event(frigate_event)
            if not existing:
                log.warning("Cannot apply video result: event not found", event_id=frigate_event)
                return

            if manual_tagged and requested_for is not None and requested_for.named_since(existing):
                log.info("The owner named this visit after asking for a reclassification", event_id=frigate_event)
                manual_tagged = False

            # Check whether the video result is a blocked species. Resolve taxonomy
            # (from the cache) so a species blocked by scientific name or taxa_id is still
            # caught when video analysis promotes it under a different name variant — the
            # raw label alone can't be bridged to the blocked entry. Parenthetical-stripped
            # forms (e.g. "Cassin's Finch (Adult Male)") are handled by the matcher.
            is_blocked = known_nonbird or await self._is_blocked_with_taxonomy(
                label=video_label,
                extra_labels=[UNKNOWN_BIRD_DISPLAY_LABEL] if should_hide_species_label(video_label) else [],
                repo=repo,
            )

            normalized_video_label = normalize_classifier_label(video_label)
            hidden_video_label = should_hide_species_label(normalized_video_label)

            # 1. Video analysis updates its dedicated columns even when the result is blocked.
            # This marks the job as 'completed' so the stale watchdog and re-queue logic
            # don't pick it up again. HQ crop refinement deliberately leaves that state alone.
            reading_agreement: ReadingAgreement | None = None
            if persist_video_result:
                if compare_snapshot:
                    if hidden_video_label or known_nonbird:
                        reading_agreement = "cannot_compare"
                    else:
                        reading_agreement = await _compare_with_snapshot_reading(
                            repo,
                            frigate_event,
                            video_label=video_label,
                            video_score=video_score,
                            video_index=video_index,
                            video_model_sha256=video_model_sha256,
                        )
                await repo.update_video_classification(
                    frigate_event=frigate_event,
                    label=None if hidden_video_label and not manual_tagged else normalized_video_label,
                    score=video_score,
                    index=video_index,
                    status="completed",
                    provider=video_provider,
                    backend=video_backend,
                    model_id=video_model_id,
                    input_source=video_input_source,
                    diagnostics=video_diagnostics,
                    blocked=is_blocked,
                    reading_agreement=reading_agreement,
                )
                if compare_snapshot and not is_blocked and not hidden_video_label:
                    await self._withdraw_video_feedback_if_agrees_with_initial(
                        repo=repo,
                        frigate_event=frigate_event,
                        normalized_video_label=normalized_video_label,
                        reading_agreement=reading_agreement,
                    )

            if is_blocked:
                log.debug(
                    "Video result is ineligible for bird history; recorded but not promoted",
                    label=video_label,
                    event_id=frigate_event,
                )
                return NonBirdSaveRejection() if known_nonbird else False

            if getattr(existing, "manual_tagged", False) is True and not manual_tagged:
                log.info(
                    "Recorded automatic refinement without replacing manual identification",
                    event_id=frigate_event,
                    video_label=normalized_video_label,
                    video_score=video_score,
                )
                return False

            if whole_frame_correction_of is not None and getattr(existing, "is_hidden", False):
                log.info(
                    "Whole-frame correction skipped because the owner hid the visit",
                    event_id=frigate_event,
                    video_label=normalized_video_label,
                )
                return False

            if hidden_video_label and not manual_tagged:
                log.debug(
                    "Video analysis produced Unknown; recording completion without promotion",
                    event_id=frigate_event,
                    video_score=video_score,
                )
                return False

            # An explicit reclassification already chose an in-range result when it
            # selected this one; automatic refinements meet the rule here (#696).
            if self._range_skips_result(
                label=video_label,
                score=video_score,
                index=video_index,
                model_sha256=video_model_sha256,
                owner_confirmed=manual_tagged,
            ):
                log.info(
                    "Out-of-range refinement recorded without replacing the identification",
                    event_id=frigate_event,
                    video_label=normalized_video_label,
                )
                return False

            # 2. Only promote video results when they are trustworthy enough, but
            # always allow explicit/manual reclassifications and unknown-bird upgrades.
            existing_is_unknown = any(
                should_hide_species_label(candidate, extra_unknown_labels=unknown_species_labels())
                for candidate in (
                    getattr(existing, "display_name", None),
                    getattr(existing, "category_name", None),
                    getattr(existing, "scientific_name", None),
                    getattr(existing, "common_name", None),
                )
            )
            current_score = float(existing.score or 0.0)
            threshold = float(settings.classification.threshold or 0.0)
            min_confidence = float(getattr(settings.classification, "min_confidence", 0.0) or 0.0)
            effective_floor = min(min_confidence, threshold)
            # Allow auto video to rescue low-confidence primary IDs without
            # requiring the full promotion threshold when the existing label
            # never cleared that threshold in the first place.
            baseline_gate = threshold if current_score >= threshold else effective_floor
            base_required_score = max(current_score, baseline_gate)
            # A label borrowed from Frigate's sub-label is not YA-WAMF's identification:
            # its own classifier stayed below threshold, and the stored score is on
            # Frigate's model scale. Checking the sub-label against itself would add a
            # second-opinion guard to the very opinion under test, so a confident
            # YA-WAMF video result only has to clear the normal threshold.
            borrowed_frigate_label = (
                not manual_tagged
                and not existing_is_unknown
                and await repo.has_unchanged_initial_label_from(frigate_event, INITIAL_LABEL_SOURCE_FRIGATE_SUBLABEL)
            )
            if borrowed_frigate_label:
                base_required_score = threshold

            normalized_video_label = str(normalized_video_label or "").strip().casefold()
            normalized_sub_label = normalize_sub_label(getattr(existing, "sub_label", None))
            normalized_sub_label = normalized_sub_label.casefold() if normalized_sub_label else None
            sublabel_disagrees = bool(
                normalized_sub_label and normalized_video_label and normalized_sub_label != normalized_video_label
            )

            required_score = base_required_score
            override_reason = "score_gate_passed"
            if borrowed_frigate_label:
                override_reason = "replaces_borrowed_frigate_sublabel"
            elif sublabel_disagrees:
                disagreement_min_score = min(0.95, threshold + 0.20)
                required_score = max(required_score, disagreement_min_score)
                override_reason = "score_gate_passed_with_sublabel_disagreement"

            # Minimum confidence required to promote a video result onto an
            # Unknown-Bird detection.  Deliberately permissive (much lower than
            # the main threshold) so genuine identifications still get through,
            # but high enough to block noise-level scores (e.g. 0.05 from a
            # blank or corrupt frame) from replacing the Unknown label with an
            # implausible species.
            _UNKNOWN_UPGRADE_MIN_SCORE = 0.10

            if manual_tagged:
                should_override = True
                override_reason = "manual_tagged"
            elif existing_is_unknown:
                required_score = max(_UNKNOWN_UPGRADE_MIN_SCORE, effective_floor)
                should_override = video_score >= required_score
                override_reason = "existing_unknown"
            else:
                should_override = bool(video_score >= required_score)

            if should_override:
                new_species = rewrite_label(normalize_classifier_label(video_label))
                # Relabel unknown birds consistently
                if hidden_video_label or new_species in settings.classification.unknown_bird_labels:
                    new_species = "Unknown Bird"

                if hidden_video_label and not existing_is_unknown:
                    log.debug(
                        "Video analysis produced noncanonical label; refusing to downgrade known species",
                        event_id=frigate_event,
                        old_species=existing.display_name,
                        video_label=video_label,
                    )
                    return False

                log.info(
                    "Video analysis overriding primary identification",
                    event_id=frigate_event,
                    old_species=existing.display_name,
                    old_score=existing.score,
                    new_species=new_species,
                    new_score=video_score,
                    required_score=required_score,
                    reason=override_reason,
                )

                taxonomy = await _lookup_capture_taxonomy(
                    new_species,
                    operation="video identification",
                    db=db,
                    model_sha256=video_model_sha256,
                    output_index=video_index,
                )
                common_name = taxonomy.get("common_name")
                taxa_id = taxonomy.get("taxa_id")

                if new_species == UNKNOWN_BIRD_DISPLAY_LABEL:
                    scientific_name = None
                    common_name = None
                    taxa_id = None
                else:
                    scientific_name = capture_scientific_name(
                        taxonomy,
                        video_label,
                        label_format=declared_label_format(video_model_id, model_sha256=video_model_sha256),
                    )

                # Determine display name with localized lookup
                localized_name = None
                if taxa_id and settings.notifications.notification_language != "en":
                    try:
                        localized_name = await taxonomy_service.get_localized_common_name(
                            taxa_id, settings.notifications.notification_language, db=db
                        )
                    except Exception as exc:
                        log.debug(
                            "Localized display name lookup failed during reclassify", taxa_id=taxa_id, error=str(exc)
                        )

                if new_species == UNKNOWN_BIRD_DISPLAY_LABEL:
                    display_name = UNKNOWN_BIRD_DISPLAY_LABEL
                elif localized_name:
                    display_name = localized_name
                elif settings.classification.display_common_names and common_name:
                    display_name = common_name
                elif not settings.classification.display_common_names and scientific_name:
                    display_name = scientific_name
                else:
                    display_name = new_species

                # Re-evaluate audio confirmation against new species (robustly)
                from app.services.audio.audio_service import audio_service

                if new_species != UNKNOWN_BIRD_DISPLAY_LABEL:
                    audio_confirmed, audio_species, audio_score = await audio_service.correlate_species(
                        target_time=existing.detection_time,
                        species_name=scientific_name or new_species,
                        camera_name=existing.camera_name,
                        taxonomy={"scientific_name": scientific_name, "common_name": common_name},
                    )
                else:
                    audio_confirmed, audio_species, audio_score = False, None, None

                shadow = await _catalog_identity_for_refinement(
                    video_index, scientific_name, frigate_event, model_sha256=video_model_sha256
                )

                # Taxonomy lookup and audio correlation can outlast an owner's block.
                if is_blocked_species(
                    blocked_labels=settings.classification.blocked_labels,
                    blocked_species=settings.classification.blocked_species,
                    label=video_label,
                    scientific_name=scientific_name,
                    common_name=common_name,
                    taxa_id=taxa_id,
                ):
                    return False

                evidence = input_evidence or classification_evidence({"input_source": video_input_source})
                same_bird = is_same_bird(
                    BirdIdentity(
                        species_id=existing.species_id,
                        taxa_id=existing.taxa_id,
                        scientific_name=existing.scientific_name,
                        category_name=existing.category_name,
                        common_name=existing.common_name,
                    ),
                    BirdIdentity(
                        species_id=shadow.species_id,
                        taxa_id=taxa_id,
                        scientific_name=scientific_name,
                        category_name=new_species,
                        common_name=common_name,
                    ),
                )
                confirmation_stands = existing.manual_tagged is True and same_bird
                if (
                    confirmation_stands
                    and existing.classification_input is not None
                    and existing.classification_input.source == "owner_species_choice"
                ):
                    evidence = existing.classification_input

                # A capture the owner decided is never held again, and the same bird read again keeps
                # the state it had: marking or unmarking a species only affects new captures.
                if existing.manual_tagged:
                    new_held_for_review = False
                elif same_bird:
                    new_held_for_review = None
                else:
                    new_held_for_review = await is_held_species(
                        SpeciesNames(
                            video_label,
                            scientific_name,
                            common_name,
                            taxa_id,
                            species_id=shadow.species_id,
                            other_names=(new_species, display_name),
                        ),
                        repo,
                    )

                primary_updated = await repo.update_primary_classification(
                    frigate_event=frigate_event,
                    display_name=display_name,
                    category_name=new_species,
                    score=video_score,
                    detection_index=video_index,
                    scientific_name=scientific_name,
                    common_name=common_name,
                    taxa_id=taxa_id,
                    audio_confirmed=audio_confirmed,
                    audio_species=audio_species,
                    audio_score=audio_score,
                    manual_override=manual_tagged,
                    confirmation_stands=confirmation_stands,
                    held_for_review=new_held_for_review,
                    classification_input=evidence,
                    species_id=shadow.species_id,
                    model_artifact_id=shadow.model_artifact_id,
                    model_output_index=shadow.model_output_index,
                    classification_model_id=_resolved_classification_model_id({"model_id": video_model_id}, shadow),
                    whole_frame_correction_of=whole_frame_correction_of,
                    expected_category_name=existing.category_name,
                    expected_manual_tagged=bool(existing.manual_tagged),
                    withdraw_video_feedback=persist_video_result,
                )
                if not primary_updated:
                    log.info(
                        "Whole-frame correction skipped because the visit changed before the write"
                        if whole_frame_correction_of is not None
                        else "Primary refinement skipped because the identification changed",
                        event_id=frigate_event,
                        video_label=new_species,
                    )
                    return False

                will_be_held = bool(new_held_for_review) or (
                    new_held_for_review is None and bool(existing.held_for_review)
                )
                if persist_video_result and compare_snapshot and not will_be_held:
                    await self._record_video_consensus_feedback(
                        db=db,
                        repo=repo,
                        existing=existing,
                        frigate_event=frigate_event,
                        new_species=new_species,
                        video_score=video_score,
                        video_model_id=_resolved_classification_model_id({"model_id": video_model_id}, shadow)
                        or video_model_id,
                        video_input_source=video_input_source,
                        video_input_evidence=evidence,
                        video_diagnostics=video_diagnostics,
                        video_consensus_evidence=video_consensus_evidence,
                        reading_agreement=reading_agreement,
                        new_identity=BirdIdentity(
                            species_id=shadow.species_id,
                            taxa_id=taxa_id,
                            scientific_name=scientific_name,
                            category_name=new_species,
                            common_name=common_name,
                        ),
                        min_confidence_floor=max(threshold, min_confidence),
                    )
                if isinstance(range_fallback, dict):
                    await range_filter_service.record_decision(
                        frigate_event=frigate_event,
                        outcome="fallback",
                        original_label=str(range_fallback.get("original_label") or ""),
                        original_score=float(range_fallback.get("original_score") or 0.0),
                        original_species_id=range_fallback.get("original_species_id"),
                        chosen_label=new_species,
                        chosen_score=video_score,
                        region_code=str(range_fallback.get("region_code") or ""),
                        camera=existing.camera_name,
                        detected_at=existing.detection_time,
                        db=db,
                    )

                # Invalidate before SSE broadcast so Dashboard refreshes never read stale cache.
                from app.services.review_queue_cache import invalidate_review_queue_cache

                invalidate_review_queue_cache()
                # Broadcast the update
                updated = await repo.get_by_frigate_event(frigate_event)
                if updated:
                    was_held = bool(existing.held_for_review)
                    if was_held != bool(updated.held_for_review):
                        await follow_hold_change(repo, updated, was_held=was_held, previous=existing)
                    await self._broadcast_identification_update(
                        frigate_event,
                        updated,
                        left_history=bool(updated.held_for_review and not was_held and not existing.is_hidden),
                    )
            else:
                log.debug(
                    "Video analysis completed but did not override primary ID",
                    event_id=frigate_event,
                    current_score=current_score,
                    required_score=required_score,
                    threshold=threshold,
                    existing_is_unknown=existing_is_unknown,
                    sublabel_disagrees=sublabel_disagrees,
                    borrowed_frigate_label=borrowed_frigate_label,
                    sub_label=normalized_sub_label,
                    video_label=normalized_video_label,
                    manual_tagged=manual_tagged,
                    video_score=video_score,
                )
                from app.services.review_queue_cache import invalidate_review_queue_cache

                invalidate_review_queue_cache()
                return False
        # Only a promoted identification reaches this point. It runs after the database block,
        # so moving a renamed kept bird to Garden starts from the committed rename. The move itself
        # leaves alone a name the owner confirmed.
        from app.services.garden_domestic_service import garden_domestic_service

        # The rename is already saved; a failed move leaves the visit in bird history,
        # where Move to Garden still offers it, rather than failing the identification job.
        moved = False
        try:
            moved = await garden_domestic_service.move_renamed_detection(frigate_event) is not None
        except Exception as exc:
            log.warning(
                "Kept bird stayed in bird history after its rename",
                event_id=frigate_event,
                error=type(exc).__name__,
            )
        from app.services.review_queue_cache import invalidate_review_queue_cache

        invalidate_review_queue_cache()
        if moved:
            await self._announce_garden_move(frigate_event)
        return True

    async def _record_video_consensus_feedback(
        self,
        *,
        db: aiosqlite.Connection,
        repo: DetectionRepository,
        existing: Detection,
        frigate_event: str,
        new_species: str,
        video_score: float,
        video_model_id: str | None,
        video_input_source: str | None,
        video_input_evidence: ClassificationEvidence | None = None,
        video_diagnostics: Mapping[str, Any] | None,
        video_consensus_evidence: Mapping[str, Any] | None,
        reading_agreement: ReadingAgreement | None,
        new_identity: BirdIdentity,
        min_confidence_floor: float,
    ) -> bool:
        """Record low-weight personalization feedback when clear video consensus overturns an initial ID."""
        if getattr(existing, "manual_tagged", False) is True:
            return False

        resolved_video_evidence = video_input_evidence or classification_evidence({"input_source": video_input_source})
        if resolved_video_evidence is not None and resolved_video_evidence.is_whole_view:
            log.debug(
                "Skipping video consensus personalization feedback",
                event_id=frigate_event,
                reason="whole_view_video",
            )
            return False

        consensus_evidence = extract_video_consensus_evidence(
            video_consensus_evidence,
            video_diagnostics=video_diagnostics,
            video_input_source=video_input_source,
            video_score=video_score,
        )
        qualified, reason = qualifies_for_video_consensus_feedback(
            consensus_evidence,
            min_confidence_floor=min_confidence_floor,
        )
        if not qualified:
            log.debug(
                "Skipping video consensus personalization feedback",
                event_id=frigate_event,
                reason=reason,
            )
            return False

        try:
            if await repo.get_owner_species_choice_labels(frigate_event) is not None:
                return False

            snapshot_reading = await repo.get_snapshot_reading(frigate_event)
            initial_model_id: str | None = None
            if snapshot_reading is not None:
                if snapshot_reading.label_source == INITIAL_LABEL_SOURCE_FRIGATE_SUBLABEL:
                    return False
                predicted_label = normalize_classifier_label(snapshot_reading.label)
                predicted_score = snapshot_reading.score
                if snapshot_reading.model_artifact_id is not None:
                    initial_model_id = species_catalog_resolver.model_id_for_artifact_id(
                        snapshot_reading.model_artifact_id
                    )
                if not initial_model_id and not existing.video_classification_label:
                    initial_model_id = existing.classification_model_id
            else:
                if existing.video_classification_label:
                    return False
                if existing.classification_input is not None and (
                    existing.classification_input.is_whole_view
                    or existing.classification_input.source in {"frigate_sublabel", "owner_species_choice"}
                ):
                    return False
                predicted_label = normalize_classifier_label(existing.category_name or existing.display_name or "")
                predicted_score = existing.score
                initial_model_id = existing.classification_model_id

            corrected_label = normalize_classifier_label(new_species)
            extra_unknown = unknown_species_labels()
            if (
                not predicted_label
                or not corrected_label
                or should_hide_species_label(predicted_label, extra_unknown_labels=extra_unknown)
                or should_hide_species_label(corrected_label, extra_unknown_labels=extra_unknown)
            ):
                return False

            initial_identity = (
                BirdIdentity(category_name=predicted_label)
                if snapshot_reading is not None and existing.video_classification_label
                else BirdIdentity(
                    species_id=existing.species_id,
                    taxa_id=existing.taxa_id,
                    scientific_name=existing.scientific_name,
                    category_name=predicted_label,
                    common_name=existing.common_name,
                )
            )
            same_species = (
                reading_agreement == "agree"
                or predicted_label.casefold() == corrected_label.casefold()
                or is_same_bird(initial_identity, new_identity)
            )
            if same_species:
                await repo.delete_classification_feedback_for_event(
                    frigate_event,
                    source=FEEDBACK_SOURCE_VIDEO_CONSENSUS,
                    commit=True,
                )
                return False

            resolved_model_id = str(video_model_id or "").strip()
            if not resolved_model_id and self.classifier is not None:
                resolver = getattr(self.classifier, "_resolve_active_model_id", None)
                if callable(resolver):
                    resolved_model_id = str(resolver() or "").strip()
            if not resolved_model_id:
                resolved_model_id = str(initial_model_id or "").strip()
            if not resolved_model_id:
                return False

            if initial_model_id and not models_are_same(initial_model_id, resolved_model_id):
                log.debug(
                    "Skipping video consensus personalization feedback across different models",
                    event_id=frigate_event,
                    initial_model_id=initial_model_id,
                    video_model_id=resolved_model_id,
                )
                return False

            inserted = await repo.insert_classification_feedback(
                frigate_event=frigate_event,
                camera_name=existing.camera_name,
                model_id=resolved_model_id,
                predicted_label=predicted_label,
                corrected_label=corrected_label,
                predicted_score=predicted_score,
                source=FEEDBACK_SOURCE_VIDEO_CONSENSUS,
                expected_category_name=new_species,
                commit=True,
            )
            if inserted:
                log.info(
                    "Recorded video consensus personalization feedback",
                    event_id=frigate_event,
                    camera=existing.camera_name,
                    model_id=resolved_model_id,
                    predicted_label=predicted_label,
                    corrected_label=corrected_label,
                    supporting_frames=consensus_evidence.supporting_frames if consensus_evidence else None,
                    confident_frames=consensus_evidence.confident_frames if consensus_evidence else None,
                    video_score=round(video_score, 4),
                )
            return inserted
        except Exception as exc:
            log.warning(
                "Could not record video consensus personalization feedback",
                event_id=frigate_event,
                error=type(exc).__name__,
            )
            return False

    async def _withdraw_video_feedback_if_agrees_with_initial(
        self,
        *,
        repo: DetectionRepository,
        frigate_event: str,
        normalized_video_label: str,
        reading_agreement: ReadingAgreement | None,
    ) -> None:
        """Withdraw stale video_consensus rows whenever a newer video reading agrees with the initial ID."""
        try:
            agrees = reading_agreement == "agree"
            if not agrees and normalized_video_label:
                snapshot_reading = await repo.get_snapshot_reading(frigate_event)
                if (
                    snapshot_reading is not None
                    and snapshot_reading.label_source != INITIAL_LABEL_SOURCE_FRIGATE_SUBLABEL
                    and normalize_classifier_label(snapshot_reading.label).casefold()
                    == normalized_video_label.casefold()
                ):
                    agrees = True
            if agrees:
                await repo.delete_classification_feedback_for_event(
                    frigate_event,
                    source=FEEDBACK_SOURCE_VIDEO_CONSENSUS,
                    commit=True,
                )
        except Exception as exc:
            log.debug(
                "Could not check video consensus withdrawal on agreeing reading",
                event_id=frigate_event,
                error=type(exc).__name__,
            )
