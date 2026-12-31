"""What an undone review decision writes back, and when it must refuse (#1179).

A decision is recorded as the capture's state read twice inside its own write transaction:
just before the write and just before the commit. Undo writes back only what differs between
the two, and only while the capture still reads exactly as the decision left it, so a newer
change made anywhere else is never overwritten.
"""

from collections import OrderedDict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
import secrets
from typing import Literal

from app.config_models import BlockedSpeciesEntry
from app.utils.blocked_species import is_blocked_species

# Every column a Needs your call decision can write, and the ones a later writer (another tab,
# a finished video result) changes. A difference in any of them means the capture moved on.
DECISION_COLUMNS: tuple[str, ...] = (
    "display_name",
    "category_name",
    "scientific_name",
    "common_name",
    "taxa_id",
    "species_id",
    "score",
    "detection_index",
    "model_artifact_id",
    "model_output_index",
    "classification_model_id",
    "classification_input_json",
    "audio_confirmed",
    "audio_species",
    "audio_score",
    "manual_tagged",
    "is_hidden",
    "held_for_review",
    "video_result_blocked",
    "video_classification_status",
    "video_classification_label",
    "video_classification_score",
    "video_classification_timestamp",
    "reading_agreement",
    "review_deferred_at",
)

# Where the capture waits in the queue, not what was decided about it. A decision that clears it
# gets it back on undo, but a skip made after the decision is not a change that refuses the undo,
# and an undo never takes that newer skip back.
QUEUE_ORDER_COLUMNS: frozenset[str] = frozenset({"review_deferred_at"})

DecisionKind = Literal["identify", "confirm", "hide", "block"]


@dataclass(frozen=True)
class DecisionState:
    """A capture's decision fields and the rows a decision adds or replaces for it."""

    detection_id: int
    columns: Mapping[str, object]
    species_choice: tuple[object, ...] | None
    feedback_ids: frozenset[int]
    rejection_ids: frozenset[int]
    feedback_rows: tuple[tuple[object, ...], ...] = ()


@dataclass(frozen=True)
class CountedBirdChange:
    """The one uncertain counted bird the dialog renamed along with the pick."""

    bird_id: int
    prior_species: str | None
    prior_manual: bool
    synced_species: str


@dataclass(frozen=True)
class DecisionUndo:
    token: str
    event_id: str
    kind: DecisionKind
    before: DecisionState
    after: DecisionState
    # Set only when this decision put the entry on the blocked list.
    added_blocked_entry: BlockedSpeciesEntry | None = None
    counted_bird: CountedBirdChange | None = None


def restored_columns(undo: DecisionUndo) -> dict[str, object]:
    """The prior value of every column the decision changed, and of no other."""
    return {
        column: undo.before.columns[column]
        for column in DECISION_COLUMNS
        if undo.before.columns[column] != undo.after.columns[column]
    }


def added_ids(before: frozenset[int], after: frozenset[int]) -> frozenset[int]:
    return after - before


def _as_decided(state: DecisionState) -> DecisionState:
    return replace(
        state, columns={column: value for column, value in state.columns.items() if column not in QUEUE_ORDER_COLUMNS}
    )


def _reads_as_decided(after: DecisionState, now: DecisionState | None) -> bool:
    """Whether the capture still reads as the decision left it, wherever it now waits in the queue."""
    return now is not None and _as_decided(now) == _as_decided(after)


def still_as_decided(
    undo: DecisionUndo, now: DecisionState | None, *, counted_bird_now: tuple[str | None, bool] | None = None
) -> bool:
    """Whether the capture, and any counted bird the pick renamed, still read as the decision left them."""
    if not _reads_as_decided(undo.after, now):
        return False
    if undo.counted_bird is None:
        return True
    return counted_bird_now == (undo.counted_bird.synced_species, True)


def entry_relied_on(entry: BlockedSpeciesEntry, later_rejections: Iterable[tuple[str, BlockedSpeciesEntry]]) -> bool:
    """Whether a block of another capture, made after this one, names the same species.

    That block found the species already blocked and added no entry of its own, so taking this
    entry off the list would leave the later block standing on nothing.
    """
    return any(
        is_blocked_species(
            blocked_labels=[],
            blocked_species=[entry],
            label=category,
            scientific_name=rejected.scientific_name,
            common_name=rejected.common_name,
            taxa_id=rejected.taxa_id,
        )
        for category, rejected in later_rejections
    )


class DecisionUndoLedger:
    """The recent decisions that can still be undone, held in the backend process.

    Bounded, and lost on restart: a token that is gone is refused, which writes nothing. The
    owner can still correct the capture by deciding again.
    """

    def __init__(self, capacity: int = 200) -> None:
        self._capacity = capacity
        self._entries: OrderedDict[str, DecisionUndo] = OrderedDict()

    def issue(
        self,
        *,
        event_id: str,
        kind: DecisionKind,
        before: DecisionState,
        after: DecisionState,
        added_blocked_entry: BlockedSpeciesEntry | None = None,
    ) -> str:
        token = secrets.token_urlsafe(24)
        self._remember(DecisionUndo(token, event_id, kind, before, after, added_blocked_entry))
        return token

    def take(self, token: str, *, event_id: str) -> DecisionUndo | None:
        """Spend a token. A token for another capture is refused and left in place."""
        undo = self._entries.get(token)
        if undo is None or undo.event_id != event_id:
            return None
        return self._entries.pop(token)

    def put_back(self, undo: DecisionUndo) -> None:
        """Return a token whose undo failed before writing, so it can be tried again."""
        self._remember(undo)

    def discard(self, token: str | None) -> None:
        if token:
            self._entries.pop(token, None)

    def attach_counted_bird(self, token: str, *, event_id: str, change: CountedBirdChange) -> bool:
        undo = self._entries.get(token)
        if undo is None or undo.event_id != event_id:
            return False
        self._entries[token] = replace(undo, counted_bird=change)
        return True

    def standing_token(self, *, event_id: str, kind: DecisionKind, now: DecisionState | None) -> str | None:
        """The newest decision of this kind the capture still reads as, for a retried request."""
        for undo in reversed(self._entries.values()):
            if undo.event_id == event_id and undo.kind == kind and _reads_as_decided(undo.after, now):
                return undo.token
        return None

    def _remember(self, undo: DecisionUndo) -> None:
        self._entries[undo.token] = undo
        self._entries.move_to_end(undo.token)
        while len(self._entries) > self._capacity:
            self._entries.popitem(last=False)
