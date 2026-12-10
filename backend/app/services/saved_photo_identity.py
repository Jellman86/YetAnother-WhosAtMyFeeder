"""Resolve the saved photograph without updating the image, sidecar or candidate rows."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

AS_RECORDED_SOURCES = frozenset(
    {
        "frigate_snapshot",
        "frigate_snapshot_cropped",
        "frigate_snapshot_uncropped",
        "frigate_snapshot_unverified",
        "manual_upload",
    }
)


@dataclass(frozen=True)
class SavedPhoto:
    candidate_id: str | None
    #: True for the original, False for a different photograph, None if the original is still possible.
    as_recorded: bool | None
    protected_candidate_ids: frozenset[str]

    @property
    def protects_as_recorded(self) -> bool:
        return self.as_recorded is not False


def resolve_saved_photo(
    source: str | None,
    sidecar: Mapping[str, Any],
    candidates: Iterable[Mapping[str, Any]],
    *,
    saved_digest: str | None,
) -> SavedPhoto:
    """Use the digest of the saved file and a source checked against that file by the caller."""
    rows = {row["candidate_id"]: row for row in candidates if row.get("candidate_id")}
    selected = {identity for identity, row in rows.items() if row.get("selected")}
    # The repository also guards selected rows, even when the selection marker is stale.
    protected = set(selected)
    if saved_digest is None:
        return SavedPhoto(None, None if selected else True, frozenset(protected))

    trusted_source = source is not None and sidecar.get("source") == source
    owner_choice = bool(sidecar.get("manual_selection"))
    named = sidecar.get("manual_candidate_id") if owner_choice else None
    matches = {identity for identity, row in rows.items() if row.get("content_sha256") == saved_digest}
    camera_source = source in AS_RECORDED_SOURCES

    def candidate(identity: str) -> SavedPhoto:
        return SavedPhoto(identity, False, frozenset(protected | {identity}))

    if isinstance(named, str) and named in rows:
        if trusted_source and named in matches:
            return candidate(named)
        protected.add(named)

    if camera_source and (
        not owner_choice
        or (
            trusted_source
            and "manual_candidate_id" in sidecar
            and named is None
            and sidecar.get("image_sha256") == saved_digest
        )
    ):
        # A marked row holding the saved pixels is a stale copy of the photo on show. The saved file
        # keeps those pixels, so removing the copy cannot remove the photo in use (#1233).
        return SavedPhoto(None, True, frozenset(protected - matches))

    marked_matches = selected & matches
    if len(marked_matches) == 1:
        return candidate(next(iter(marked_matches)))

    unverified = {
        identity
        for identity, row in rows.items()
        if not row.get("content_sha256") and (source is None or row.get("snapshot_source") in (None, source))
    }
    possible = matches | unverified
    if camera_source:
        # An unnamed legacy choice can also be a revert with an unmarked copy of the original.
        original = None if possible or protected or named else True
        return SavedPhoto(None, original, frozenset(protected | possible))
    if len(matches) == 1 and source is not None:
        protected.update(unverified)
        return candidate(next(iter(matches)))
    if len(possible) == 1 and source is not None and named is None:
        identity = next(iter(possible))
        if rows[identity].get("snapshot_source") == source:
            return candidate(identity)
    return SavedPhoto(None, None if source is None else False, frozenset(protected | possible))
