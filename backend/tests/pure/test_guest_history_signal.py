import pytest

from app.services.guest_history_signal import (
    PUBLIC_HISTORY_CHANGED,
    PUBLIC_HISTORY_NARROWED,
    guest_history_signal,
)


@pytest.mark.parametrize(
    "message",
    [
        {"type": "detection_deleted", "data": {"frigate_event": "e1", "timestamp": "2026-11-28T10:00:00Z"}},
        {"type": "detection_deleted"},
        {"type": "detection_deleted", "data": "not-a-dict"},
        {"type": "detection_updated", "data": {"frigate_event": "e1", "is_hidden": True}},
        {"type": "audio_history_changed", "data": {"is_hidden": True}},
    ],
)
def test_a_delete_or_a_record_now_hidden_narrows_guest_history(message):
    assert guest_history_signal(message) == PUBLIC_HISTORY_NARROWED


@pytest.mark.parametrize(
    "message",
    [
        {"type": "detection", "data": {"frigate_event": "e1"}},
        {"type": "detection_updated", "data": {"frigate_event": "e1", "is_hidden": False}},
        {"type": "detection_updated", "data": {"frigate_event": "e1"}},
        {"type": "audio_history_changed"},
        {"type": "audio_history_changed", "data": {"is_hidden": False}},
    ],
)
def test_a_capture_an_unhide_or_another_update_only_changes_guest_history(message):
    assert guest_history_signal(message) == PUBLIC_HISTORY_CHANGED


@pytest.mark.parametrize(
    "data",
    [None, "hidden", ["is_hidden"], {"is_hidden": 1}, {"is_hidden": "true"}, {"is_hidden": None}],
)
def test_malformed_update_data_falls_back_to_a_plain_change(data):
    assert guest_history_signal({"type": "detection_updated", "data": data}) == PUBLIC_HISTORY_CHANGED


@pytest.mark.parametrize(
    "message",
    [
        {"type": "settings_updated", "data": {"changed_fields": ["public_access.enabled"]}},
        {"type": "garden_history_changed"},
        {"type": "unknown_future_owner_message", "data": {"is_hidden": True}},
        {"type": None},
        {"type": ["detection_deleted"]},
        {"type": {"owner": "private"}},
        {},
    ],
)
def test_messages_that_are_not_detection_history_have_no_history_signal(message):
    assert guest_history_signal(message) is None


@pytest.mark.parametrize("event_type", ["detection", "detection_updated"])
def test_a_capture_held_for_review_tells_a_guest_nothing(event_type):
    message = {"type": event_type, "data": {"frigate_event": "e1", "held_for_review": True, "is_hidden": False}}
    assert guest_history_signal(message) is None


@pytest.mark.parametrize("event_type", ["detection", "detection_updated"])
def test_a_capture_that_leaves_history_to_wait_for_the_owner_narrows_it(event_type):
    message = {"type": event_type, "data": {"held_for_review": True, "left_history": True}}
    assert guest_history_signal(message) == PUBLIC_HISTORY_NARROWED


@pytest.mark.parametrize(
    "message",
    [
        {"type": "detection_deleted", "data": {"frigate_event": "e1", "was_held": True}},
        {"type": "detection_updated", "data": {"held_for_review": False, "is_hidden": True, "was_held": True}},
    ],
)
def test_hiding_or_deleting_a_capture_that_was_waiting_tells_a_guest_nothing(message):
    assert guest_history_signal(message) is None


@pytest.mark.parametrize("was_held", [False, None, "true", 1])
def test_only_a_capture_known_to_have_waited_is_left_out_of_the_narrowing(was_held):
    deleted = {"type": "detection_deleted", "data": {"was_held": was_held}}
    hidden = {"type": "detection_updated", "data": {"is_hidden": True, "was_held": was_held}}
    assert guest_history_signal(deleted) == guest_history_signal(hidden) == PUBLIC_HISTORY_NARROWED


def test_a_released_capture_changes_guest_history():
    message = {"type": "detection_updated", "data": {"held_for_review": False, "left_history": False, "was_held": True}}
    assert guest_history_signal(message) == PUBLIC_HISTORY_CHANGED
