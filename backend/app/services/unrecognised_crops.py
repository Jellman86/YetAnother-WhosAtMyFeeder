"""Which saved crops hold nothing that either model recognised, so they are evidence and not photos."""

import asyncio
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from app.config import settings
from app.services.photo_presence import is_doubtful_crop, shows_recognised_visitor
from app.services.species_reference import species_reference
from app.utils.canonical_species import should_hide_species_label
from app.utils.classifier_labels import normalize_classifier_label


def _name_key(value: str | None) -> str:
    return " ".join(normalize_classifier_label(value).replace("_", " ").split()).casefold()


async def unrecognised_crop_ids(
    candidates: Sequence[Mapping[str, Any]], *, visit_species: Iterable[str | None]
) -> frozenset[str]:
    """Crops of feeder parts, food or leaves: the finder doubted them and the species model named no visitor.

    The visit's own name counts as a visitor whatever animal it is, so naming a visit can bring its
    crops back. Without the bundled bird list a name cannot be judged, and the crop is kept.
    """
    doubtful = [candidate for candidate in candidates if is_doubtful_crop(candidate)]
    if not doubtful:
        return frozenset()
    own_names = {_name_key(name) for name in visit_species if name and not should_hide_species_label(name)}
    threshold = settings.classification.threshold

    def names_bird(label: str) -> bool:
        return (
            _name_key(label) in own_names
            or not species_reference.available
            or species_reference.lookup(label) is not None
        )

    def read() -> frozenset[str]:
        return frozenset(
            str(candidate.get("candidate_id") or "")
            for candidate in doubtful
            if not shows_recognised_visitor(candidate, threshold=threshold, names_bird=names_bird)
        )

    return await asyncio.to_thread(read)
