"""The rules that decide what an undone review decision writes back, and when it must refuse (#1179)."""

from app.config_models import BlockedSpeciesEntry
from app.utils.decision_undo import (
    DECISION_COLUMNS,
    CountedBirdChange,
    DecisionState,
    DecisionUndo,
    DecisionUndoLedger,
    added_ids,
    entry_relied_on,
    restored_columns,
    still_as_decided,
)

CHAFFINCH = {column: None for column in DECISION_COLUMNS} | {
    "display_name": "Common Chaffinch",
    "category_name": "Fringilla coelebs",
    "manual_tagged": 0,
    "is_hidden": 0,
    "score": 0.41,
}
SPARROW = CHAFFINCH | {"display_name": "Eurasian Tree Sparrow", "category_name": "Passer montanus", "manual_tagged": 1}


def state(columns=CHAFFINCH, *, choice=None, feedback=(), feedback_rows=(), rejections=()) -> DecisionState:
    return DecisionState(
        detection_id=7,
        columns=dict(columns),
        species_choice=choice,
        feedback_ids=frozenset(feedback),
        rejection_ids=frozenset(rejections),
        feedback_rows=tuple(feedback_rows),
    )


def undo(before: DecisionState, after: DecisionState, **extra) -> DecisionUndo:
    return DecisionUndo(token="t", event_id="ev", kind="identify", before=before, after=after, **extra)


def test_only_the_columns_the_decision_changed_are_written_back():
    decided = undo(state(), state(SPARROW))

    assert restored_columns(decided) == {
        "display_name": "Common Chaffinch",
        "category_name": "Fringilla coelebs",
        "manual_tagged": 0,
    }


def test_rows_the_decision_added_are_the_ones_after_it_and_not_before():
    assert added_ids(frozenset({1, 2}), frozenset({1, 2, 5})) == frozenset({5})
    assert added_ids(frozenset({1}), frozenset({1})) == frozenset()


def test_a_capture_reading_exactly_as_the_decision_left_it_can_be_undone():
    decided = undo(state(), state(SPARROW, feedback={3}))

    assert still_as_decided(decided, state(SPARROW, feedback={3}))


def test_any_later_change_to_a_field_a_row_or_the_counted_rows_refuses_the_undo():
    decided = undo(state(), state(SPARROW, feedback={3}, choice=("Passer montanus",)))
    after = decided.after

    video_finished = state(after.columns | {"video_classification_status": "completed"}, feedback={3})
    other_tab_pick = state(after.columns | {"display_name": "House Sparrow"}, feedback={3})
    another_correction_taught = state(after.columns, feedback={3, 4}, choice=after.species_choice)
    choice_rewritten = state(after.columns, feedback={3}, choice=("Passer domesticus",))

    for changed in (video_finished, other_tab_pick, another_correction_taught, choice_rewritten, None):
        assert not still_as_decided(decided, changed)

    # Even if SQLite reuses the exact same row id for a different feedback row, undo refuses.
    row_a = (3, "2026-12-30", "ev", "cam", "m", "A", "B", 0.7, "manual_tag")
    row_b = (3, "2026-12-30", "ev", "cam", "m", "A", "C", 0.7, "manual_tag")
    decided_rows = undo(state(), state(SPARROW, feedback={3}, feedback_rows=(row_a,)))
    assert still_as_decided(decided_rows, state(SPARROW, feedback={3}, feedback_rows=(row_a,)))
    assert not still_as_decided(decided_rows, state(SPARROW, feedback={3}, feedback_rows=(row_b,)))


def test_a_synced_counted_bird_must_still_read_as_the_sync_left_it():
    bird = CountedBirdChange(
        bird_id=4, prior_species="Unknown Bird", prior_manual=False, synced_species="Passer montanus"
    )
    decided = undo(state(), state(SPARROW), counted_bird=bird)

    assert still_as_decided(decided, state(SPARROW), counted_bird_now=("Passer montanus", True))
    assert not still_as_decided(decided, state(SPARROW), counted_bird_now=("Passer domesticus", True))
    assert not still_as_decided(decided, state(SPARROW), counted_bird_now=None)


def test_a_token_is_spent_once_and_cannot_be_used_on_another_capture():
    ledger = DecisionUndoLedger()
    token = ledger.issue(event_id="ev", kind="hide", before=state(), after=state(CHAFFINCH | {"is_hidden": 1}))

    assert ledger.take(token, event_id="other") is None
    taken = ledger.take(token, event_id="ev")
    assert taken is not None and taken.kind == "hide"
    assert ledger.take(token, event_id="ev") is None


def test_a_token_put_back_after_a_failed_write_can_be_used_again():
    ledger = DecisionUndoLedger()
    token = ledger.issue(event_id="ev", kind="confirm", before=state(), after=state(SPARROW))
    taken = ledger.take(token, event_id="ev")
    ledger.put_back(taken)

    assert ledger.take(token, event_id="ev") is taken


def test_the_ledger_keeps_only_the_newest_decisions():
    ledger = DecisionUndoLedger(capacity=2)
    first = ledger.issue(event_id="a", kind="identify", before=state(), after=state(SPARROW))
    second = ledger.issue(event_id="b", kind="identify", before=state(), after=state(SPARROW))
    third = ledger.issue(event_id="c", kind="identify", before=state(), after=state(SPARROW))

    assert ledger.take(first, event_id="a") is None
    assert ledger.take(second, event_id="b") is not None
    assert ledger.take(third, event_id="c") is not None


def test_tokens_are_unguessable_and_distinct():
    ledger = DecisionUndoLedger()
    tokens = {ledger.issue(event_id="ev", kind="identify", before=state(), after=state(SPARROW)) for _ in range(50)}

    assert len(tokens) == 50
    assert all(len(token) >= 22 for token in tokens)


def test_a_counted_bird_sync_joins_only_its_own_captures_decision():
    ledger = DecisionUndoLedger()
    token = ledger.issue(event_id="ev", kind="identify", before=state(), after=state(SPARROW))
    bird = CountedBirdChange(bird_id=4, prior_species=None, prior_manual=False, synced_species="Passer montanus")

    assert not ledger.attach_counted_bird(token, event_id="other", change=bird)
    assert ledger.attach_counted_bird(token, event_id="ev", change=bird)
    assert ledger.take(token, event_id="ev").counted_bird == bird


def test_a_retried_block_finds_the_decision_that_still_stands():
    ledger = DecisionUndoLedger()
    entry = BlockedSpeciesEntry(scientific_name="Passer montanus", common_name="Eurasian Tree Sparrow")
    after = state(CHAFFINCH | {"display_name": "Unknown Bird"}, rejections={9})
    token = ledger.issue(event_id="ev", kind="block", before=state(), after=after, added_blocked_entry=entry)

    assert ledger.standing_token(event_id="ev", kind="block", now=after) == token
    assert ledger.standing_token(event_id="ev", kind="block", now=state()) is None
    assert ledger.standing_token(event_id="ev", kind="identify", now=after) is None


def test_a_blocked_entry_is_relied_on_by_any_later_rejection_it_names():
    entry = BlockedSpeciesEntry(scientific_name="Passer montanus", common_name="Eurasian Tree Sparrow", taxa_id=13858)
    same_by_name = ("Passer montanus", BlockedSpeciesEntry(scientific_name="Passer montanus", common_name=None))
    same_by_taxon = ("Tree Sparrow", BlockedSpeciesEntry(scientific_name="Tree Sparrow", taxa_id=13858))
    other = ("Fringilla coelebs", BlockedSpeciesEntry(scientific_name="Fringilla coelebs", common_name="Chaffinch"))

    assert entry_relied_on(entry, [other, same_by_name])
    assert entry_relied_on(entry, [same_by_taxon])
    assert not entry_relied_on(entry, [other])
    assert not entry_relied_on(entry, [])


def test_a_deferral_the_decision_cleared_is_written_back():
    skipped = state(CHAFFINCH | {"review_deferred_at": "2026-12-01 09:00:00.000000"})
    decided = undo(skipped, state(SPARROW))

    assert restored_columns(decided)["review_deferred_at"] == "2026-12-01 09:00:00.000000"


def test_a_skip_after_the_decision_neither_refuses_the_undo_nor_is_overwritten():
    blocked = CHAFFINCH | {"display_name": "Unknown Bird"}
    decided = undo(state(), state(blocked, rejections={9}))
    skipped_since = state(blocked | {"review_deferred_at": "2026-12-01 09:05:00.000000"}, rejections={9})

    assert still_as_decided(decided, skipped_since)
    assert "review_deferred_at" not in restored_columns(decided)


def test_a_retried_block_still_finds_its_decision_after_a_skip():
    ledger = DecisionUndoLedger()
    entry = BlockedSpeciesEntry(scientific_name="Passer montanus", common_name="Eurasian Tree Sparrow")
    blocked = CHAFFINCH | {"display_name": "Unknown Bird"}
    after = state(blocked, rejections={9})
    token = ledger.issue(event_id="ev", kind="block", before=state(), after=after, added_blocked_entry=entry)
    skipped_since = state(blocked | {"review_deferred_at": "2026-12-01 09:05:00.000000"}, rejections={9})

    assert ledger.standing_token(event_id="ev", kind="block", now=skipped_since) == token
