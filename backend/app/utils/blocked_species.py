from __future__ import annotations

from typing import Callable, Iterable, Sequence, TypeVar

from app.config_models import BlockedSpeciesEntry, normalize_blocked_species_entries
from app.utils.classifier_labels import collapse_classifier_label


def _normalized_text(value: str | None) -> str | None:
    text = str(value or "").strip()
    return text.casefold() if text else None


def _candidate_texts(values: Iterable[str | None]) -> set[str]:
    normalized: set[str] = set()
    for value in values:
        text = str(value or "").strip()
        if not text:
            continue
        normalized.add(text.casefold())
        collapsed = collapse_classifier_label(text, strategy="strip_trailing_parenthetical").strip()
        if collapsed:
            normalized.add(collapsed.casefold())
    return normalized


_Item = TypeVar("_Item")


def blocked_label_identity(label: str) -> str | None:
    return _normalized_text(collapse_classifier_label(label, strategy="strip_trailing_parenthetical"))


def blocked_species_identity(entry: BlockedSpeciesEntry) -> tuple[str, int | str | None]:
    if entry.taxa_id is not None:
        return "taxa", entry.taxa_id
    if entry.scientific_name:
        return "scientific", _normalized_text(entry.scientific_name)
    return "common", _normalized_text(entry.common_name)


def apply_blocked_list_edits(
    *,
    current: Sequence[_Item],
    loaded: Sequence[_Item],
    edited: Sequence[_Item],
    identity: Callable[[_Item], object] = lambda item: item,
) -> list[_Item]:
    """The saved list with only one editor's changes applied: what it removed since `loaded`, then what it added.

    A list changed elsewhere after the editor read it keeps that change, so a save never silently
    undoes a block, or re-blocks an undone one, that the editor did not touch.
    """
    loaded_identities = [identity(item) for item in loaded]
    edited_identities = [identity(item) for item in edited]
    removed = [item for item, key in zip(loaded, loaded_identities) if key not in edited_identities]
    # Remove only the entry the tab actually saw. Another writer may have replaced it with an alias.
    kept = [item for item in current if item not in removed]
    kept_identities = [identity(item) for item in kept]
    for item, key in zip(edited, edited_identities):
        if key not in loaded_identities and key not in kept_identities:
            kept.append(item)
            kept_identities.append(key)
    return kept


def normalize_blocked_species_list(entries: Sequence[BlockedSpeciesEntry | dict] | None) -> list[BlockedSpeciesEntry]:
    return normalize_blocked_species_entries(list(entries or []))


def matches_species_filter(
    *,
    labels: Sequence[str] | None,
    species_entries: Sequence[BlockedSpeciesEntry | dict] | None,
    label: str | None = None,
    scientific_name: str | None = None,
    common_name: str | None = None,
    taxa_id: int | None = None,
    extra_labels: Iterable[str | None] = (),
) -> bool:
    label_set = _candidate_texts(labels or [])
    candidate_text_set = _candidate_texts([label, scientific_name, common_name, *list(extra_labels)])

    if label_set.intersection(candidate_text_set):
        return True

    structured_entries = normalize_blocked_species_list(species_entries)
    if taxa_id is not None and any(
        entry.taxa_id == taxa_id for entry in structured_entries if entry.taxa_id is not None
    ):
        return True

    for entry in structured_entries:
        structured_texts = _candidate_texts([entry.scientific_name, entry.common_name])
        if structured_texts.intersection(candidate_text_set):
            return True

    return False


def is_blocked_species(
    *,
    blocked_labels: Sequence[str] | None,
    blocked_species: Sequence[BlockedSpeciesEntry | dict] | None,
    label: str | None = None,
    scientific_name: str | None = None,
    common_name: str | None = None,
    taxa_id: int | None = None,
    extra_labels: Iterable[str | None] = (),
) -> bool:
    return matches_species_filter(
        labels=blocked_labels,
        species_entries=blocked_species,
        label=label,
        scientific_name=scientific_name,
        common_name=common_name,
        taxa_id=taxa_id,
        extra_labels=extra_labels,
    )
