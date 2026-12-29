"""Pure configuration and species-agreement logic for on-demand second opinions (#804)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.utils.canonical_species import should_hide_species_label

_SPACE_RE = re.compile(r"\s+")
_BUNDLED_MODEL_ALIASES = frozenset({"model.tflite"})
_BUNDLED_CANONICAL_MODEL_ID = "mobilenet_v2_birds"


def normalize_secondary_model_id(value: object) -> str | None:
    """Normalize a configured secondary model id, treating blank values as unset."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def canonical_model_id(model_id: str | None) -> str:
    """Return a canonical model id, resolving the bundled filename alias."""
    normalized = str(model_id or "").strip()
    if not normalized:
        return ""
    if normalized.lower() in _BUNDLED_MODEL_ALIASES:
        return _BUNDLED_CANONICAL_MODEL_ID
    return normalized


def models_are_same(first: str | None, second: str | None) -> bool:
    """Return True when two model ids refer to the same bird model."""
    left = canonical_model_id(first)
    right = canonical_model_id(second)
    return bool(left and right and left == right)


def _normalize_name(value: str | None) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return _SPACE_RE.sub(" ", text).casefold()


def _is_usable_species_name(value: str | None) -> bool:
    text = str(value or "").strip()
    return bool(text and not should_hide_species_label(text))


@dataclass(frozen=True)
class SecondOpinionSubject:
    """Stored species identity of the capture being checked."""

    display_name: str | None = None
    category_name: str | None = None
    scientific_name: str | None = None
    common_name: str | None = None
    taxa_id: int | None = None
    species_id: int | None = None


@dataclass(frozen=True)
class SecondOpinionCandidateIdentity:
    """Enriched species identity of one second-opinion candidate."""

    label: str | None = None
    display_name: str | None = None
    scientific_name: str | None = None
    common_name: str | None = None
    taxa_id: int | None = None
    species_id: int | None = None


def _subject_is_unknown(subject: SecondOpinionSubject) -> bool:
    if subject.taxa_id is not None or subject.species_id is not None:
        return False
    return not any(
        _is_usable_species_name(name)
        for name in (subject.scientific_name, subject.common_name, subject.display_name, subject.category_name)
    )


def _candidate_is_unknown(candidate: SecondOpinionCandidateIdentity) -> bool:
    if candidate.taxa_id is not None or candidate.species_id is not None:
        return False
    return not any(
        _is_usable_species_name(name)
        for name in (candidate.scientific_name, candidate.common_name, candidate.display_name, candidate.label)
    )


def candidate_matches_subject(
    subject: SecondOpinionSubject,
    candidate: SecondOpinionCandidateIdentity,
) -> bool:
    """Return True when a candidate names the same species as the stored capture."""
    if _subject_is_unknown(subject) or _candidate_is_unknown(candidate):
        return False

    if subject.species_id is not None and candidate.species_id is not None:
        return int(subject.species_id) == int(candidate.species_id)

    if subject.taxa_id is not None and candidate.taxa_id is not None:
        return int(subject.taxa_id) == int(candidate.taxa_id)

    subject_sci = _normalize_name(subject.scientific_name) if _is_usable_species_name(subject.scientific_name) else ""
    candidate_sci = (
        _normalize_name(candidate.scientific_name) if _is_usable_species_name(candidate.scientific_name) else ""
    )
    if subject_sci and candidate_sci:
        return subject_sci == candidate_sci

    subject_names = {
        _normalize_name(name)
        for name in (subject.scientific_name, subject.common_name, subject.display_name, subject.category_name)
        if _is_usable_species_name(name)
    }
    candidate_names = {
        _normalize_name(name)
        for name in (candidate.scientific_name, candidate.common_name, candidate.display_name, candidate.label)
        if _is_usable_species_name(name)
    }
    return bool(subject_names and candidate_names and not subject_names.isdisjoint(candidate_names))


def top_candidate_agrees(
    subject: SecondOpinionSubject,
    candidates: Sequence[SecondOpinionCandidateIdentity],
) -> bool:
    """Return True when the top second-opinion candidate matches the capture's species."""
    if not candidates:
        return False
    return candidate_matches_subject(subject, candidates[0])
