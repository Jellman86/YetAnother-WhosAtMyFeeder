"""Which photo choice the record's saved photograph is (#1131).

The strip marks one choice as the photograph in use, and that choice cannot be removed. Both
have to name the same photo. A photograph's source alone does not: an earlier photograph keeps
the source of the photo it was, which is often the camera's own snapshot, and several framings
can share one generated source. The owner's named choice, checked against the saved pixels,
decides first; older records fall back on the marked row and the pixels. When the evidence
cannot single one photo out, every photo it could be stays protected and none is marked.
"""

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
_CANDIDATE_SOURCE_PREFIXES = ("hq_candidate_", "video_evidence_")


@dataclass(frozen=True)
class SavedPhoto:
    """The photo choice in use, as the strip marks it and removal protects it."""

    #: The one candidate the saved photograph is; None for the camera's snapshot or when unclear.
    candidate_id: str | None
    #: Whether the camera's own snapshot (or an upload's own photo) is the photograph.
    as_recorded: bool
    #: Every candidate a removal must refuse while it may be the photograph.
    protected_candidate_ids: frozenset[str]


def _identity(candidate: Mapping[str, Any]) -> str:
    return str(candidate.get("candidate_id") or "")


def resolve_saved_photo(
    source: str | None,
    sidecar: Mapping[str, Any] | None,
    candidates: Iterable[Mapping[str, Any]],
) -> SavedPhoto:
    """Resolve the saved photograph's choice from its source, its sidecar and the candidate rows.

    ``sidecar`` is trusted only when it describes ``source``: the status and the sidecar are read
    separately, and a choice saved between the two reads must not pair new provenance with the
    old source.
    """
    rows = {_identity(candidate): candidate for candidate in candidates if _identity(candidate)}
    selected = {identity for identity, row in rows.items() if row.get("selected")}
    # The repository already refuses to remove a marked row; it stays protected here too.
    protected = set(selected)
    provenance: Mapping[str, Any] = (
        sidecar if isinstance(sidecar, Mapping) and source is not None and sidecar.get("source") == source else {}
    )
    saved_digest = str(provenance.get("image_sha256") or "") or None
    owner_choice = bool(provenance.get("manual_selection"))
    camera_source = source in AS_RECORDED_SOURCES

    def same_pixels(identity: str) -> bool:
        digest = rows[identity].get("content_sha256")
        return bool(saved_digest and digest and digest == saved_digest)

    def may_be_saved_pixels(identity: str) -> bool:
        digest = rows[identity].get("content_sha256")
        return not saved_digest or not digest or digest == saved_digest

    def candidate(identity: str) -> SavedPhoto:
        return SavedPhoto(identity, False, frozenset(protected | {identity}))

    def camera_snapshot() -> SavedPhoto:
        return SavedPhoto(None, True, frozenset(protected))

    if owner_choice and "manual_candidate_id" in provenance:
        chosen = provenance.get("manual_candidate_id")
        if chosen is None and camera_source:
            return camera_snapshot()
        if isinstance(chosen, str) and chosen in rows:
            if may_be_saved_pixels(chosen):
                return candidate(chosen)
            # The named row now holds other pixels. It stays protected while the evidence decides.
            protected.add(chosen)

    if camera_source and not owner_choice:
        # An automatic camera snapshot is the camera's photo, whatever copy of it a row also keeps.
        return camera_snapshot()

    # Older owner choices did not name their row; the marked row with the saved pixels is it.
    verified_selected = [identity for identity in selected if same_pixels(identity)]
    if len(verified_selected) == 1:
        return candidate(verified_selected[0])
    if camera_source:
        # Reverting to the camera's snapshot clears the marked row, so an unmarked copy of the
        # same pixels is not evidence that the owner chose that copy.
        return camera_snapshot()
    matching_pixels = [identity for identity in rows if same_pixels(identity)]
    if len(matching_pixels) == 1:
        return candidate(matching_pixels[0])
    if source is None:
        # Nothing is saved: the camera's snapshot is what the record shows, unless a row is marked.
        return SavedPhoto(None, not selected, frozenset(protected))
    if not source.startswith(_CANDIDATE_SOURCE_PREFIXES):
        return SavedPhoto(None, False, frozenset(protected))

    by_source = [
        identity
        for identity, row in rows.items()
        if str(row.get("snapshot_source") or "") == source and may_be_saved_pixels(identity)
    ]
    marked_by_source = [identity for identity in by_source if identity in selected]
    if len(marked_by_source) == 1:
        return candidate(marked_by_source[0])
    if len(by_source) == 1:
        return candidate(by_source[0])
    return SavedPhoto(None, False, frozenset(protected | set(by_source)))
