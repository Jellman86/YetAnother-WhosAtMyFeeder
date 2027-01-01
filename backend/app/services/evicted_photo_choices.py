"""Which saved photo choices of a visit may go once all its photographs are gone. Pure logic."""

from collections.abc import Collection, Iterable, Mapping
from typing import Any

_SCENE_MODES = ("frigate_hint_crop", "full_frame")


def _moment(row: Mapping[str, Any]) -> tuple[Any, Any]:
    return row["clip_variant"], row["frame_index"]


def unneeded_photo_choices(choices: Collection[Mapping[str, Any]], birds: Iterable[Mapping[str, Any]]) -> set[str]:
    """Ids of the choices that say nothing more once their files are deleted.

    A choice stays when it records something that outlives its file: the photograph that was in use,
    one the owner removed (so it stays removed if the photos are ever made again), and what names a
    counted bird. Counted birds are named again on every read, by matching their frame with the
    camera's crop or with the whole picture that was identified; a second choice holding the same
    picture makes that match ambiguous, so it stays too.
    """
    birds = list(birds)
    counted_ids = {bird["candidate_id"] for bird in birds}
    counted_moments = {_moment(bird) for bird in birds}
    counted_pictures = {
        choice["content_sha256"]
        for choice in choices
        if choice["source_mode"] == "full_frame" and _moment(choice) in counted_moments and choice["content_sha256"]
    }
    return {
        choice["candidate_id"]
        for choice in choices
        if not (
            choice["selected"]
            or choice["dismissed"]
            or choice["candidate_id"] in counted_ids
            or (
                choice["source_mode"] in _SCENE_MODES
                and (_moment(choice) in counted_moments or choice["content_sha256"] in counted_pictures)
            )
        )
    }
