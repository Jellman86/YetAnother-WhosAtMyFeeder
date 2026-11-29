"""What an MQTT message on the refill topic may say, and the topic an owner may choose (#946)."""

import json
from datetime import datetime, timezone

import pytest

from app.config_models import FrigateSettings
from app.services.refill_mqtt import (
    MAX_PAYLOAD_BYTES,
    RefillMessageIgnored,
    normalize_refill_topic,
    parse_refill_message,
    reserved_mqtt_topics,
)


def message(body: object) -> bytes:
    return json.dumps(body).encode()


def test_an_empty_object_is_a_refill_now_of_no_camera():
    request = parse_refill_message(b"{}", retained=False)
    assert request.source == "mqtt"
    assert request.refilled_at is None
    assert request.camera_name is None
    assert request.note is None
    assert request.source_event_id is None


def test_every_field_is_read_from_a_full_message():
    request = parse_refill_message(
        message({"camera": "birdcam", "at": "2026-11-28T09:15:00+01:00", "id": "ha-ctx-1", "note": "Suet"}),
        retained=False,
    )
    assert request.camera_name == "birdcam"
    assert request.refilled_at == datetime(2026, 11, 28, 8, 15, tzinfo=timezone.utc)
    assert request.source_event_id == "ha-ctx-1"
    assert request.note == "Suet"


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        (b"", "empty"),
        (b"   ", "empty"),
        (b"PRESS", "not_json"),
        (b"\xff\xfe", "not_json"),
        (b"[]", "not_an_object"),
        (b'"refill"', "not_an_object"),
        (message({"camera": "birdcam", "cameras": "x"}), "unknown_field"),
        (message({"camera": 3}), "wrong_type"),
        (message({"id": 17}), "wrong_type"),
        (message({"note": ["a"]}), "wrong_type"),
        (message({"at": "2026-11-28 09:15"}), "unreadable_time"),
        (message({"at": 1764321300}), "wrong_type"),
        (b'{"id": "a", "id": "b"}', "duplicate_field"),
        (b"{" + b" " * MAX_PAYLOAD_BYTES + b"}", "too_large"),
    ],
)
def test_a_message_that_is_not_a_refill_is_ignored_with_a_reason(payload, reason):
    with pytest.raises(RefillMessageIgnored) as ignored:
        parse_refill_message(payload, retained=False)
    assert ignored.value.reason == reason


def test_a_retained_message_without_an_id_is_ignored_so_a_reconnect_cannot_record_it_again():
    with pytest.raises(RefillMessageIgnored) as ignored:
        parse_refill_message(message({"camera": "birdcam"}), retained=True)
    assert ignored.value.reason == "retained_without_id"


def test_a_retained_message_without_a_time_is_ignored_so_a_late_delivery_is_not_recorded_at_the_wrong_time():
    # A retained message reaches YA-WAMF whenever it next connects, perhaps hours after the refill.
    with pytest.raises(RefillMessageIgnored) as ignored:
        parse_refill_message(message({"id": "door-1732785300"}), retained=True)
    assert ignored.value.reason == "retained_without_time"


def test_a_retained_message_with_an_id_and_a_time_is_read_and_its_id_keeps_it_to_one_refill():
    request = parse_refill_message(message({"id": "door-1732785300", "at": "2026-11-28T09:15:00Z"}), retained=True)
    assert request.source_event_id == "door-1732785300"
    assert request.refilled_at == datetime(2026, 11, 28, 9, 15, tzinfo=timezone.utc)


def test_a_deeply_nested_message_within_the_size_limit_is_ignored_as_not_an_object():
    depth = MAX_PAYLOAD_BYTES // 2
    with pytest.raises(RefillMessageIgnored) as ignored:
        parse_refill_message(b"[" * depth + b"]" * depth, retained=False)
    assert ignored.value.reason == "not_an_object"


def test_the_reason_never_carries_the_payload():
    with pytest.raises(RefillMessageIgnored) as ignored:
        parse_refill_message(message({"secret-looking-key": "token-abc"}), retained=False)
    assert "token-abc" not in str(ignored.value)
    assert "secret-looking-key" not in str(ignored.value)


@pytest.mark.parametrize(("value", "expected"), [("", ""), ("  ", ""), (" yawamf/refill ", "yawamf/refill")])
def test_a_refill_topic_is_trimmed_and_empty_means_off(value, expected):
    assert normalize_refill_topic(value) == expected


@pytest.mark.parametrize(
    "value",
    ["yawamf/#", "yawamf/+/refill", "#", "$SYS/refill", "yawamf\x00refill", "a" * 201, "frigate/events"],
)
def test_a_refill_topic_that_would_hear_other_traffic_is_refused(value):
    with pytest.raises(ValueError):
        normalize_refill_topic(value, reserved=("frigate/events", "frigate/available", "birdnet/text"))


@pytest.mark.parametrize("value", ["frigate", "frigate/stats", "frigate/birdcam/bird/snapshot", "birdnet/garden/text"])
def test_a_refill_topic_inside_a_topic_tree_yawamf_reads_is_refused(value):
    # Frigate publishes stats, counts and snapshots under its own topic, and a BirdNET-Go topic can be a filter.
    with pytest.raises(ValueError):
        normalize_refill_topic(
            value,
            reserved=reserved_mqtt_topics(
                FrigateSettings(frigate_url="http://frigate:5000", audio_topic="birdnet/+/text")
            ),
        )


@pytest.mark.parametrize("value", ["yawamf/refill", "frigatecam/refill", "birdnet/refill"])
def test_a_refill_topic_beside_the_topics_yawamf_reads_is_kept(value):
    assert (
        normalize_refill_topic(value, reserved=reserved_mqtt_topics(FrigateSettings(frigate_url="http://frigate:5000")))
        == value
    )
