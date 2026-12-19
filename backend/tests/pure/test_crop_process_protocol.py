"""Pictures cross to the bird finder's process as plain bytes, inside strict limits."""

from io import BytesIO
import json

import numpy as np
import pytest

from app.services import crop_process_protocol as protocol
from app.services.crop_process_protocol import message_frames, read_message, write_message


def round_trip(*messages):
    stream = BytesIO()
    for message in messages:
        write_message(stream, message)
    stream.seek(0)
    return [read_message(stream) for _ in messages]


def wire(header, body=b""):
    return BytesIO(json.dumps(header).encode() + b"\n" + body)


def test_a_finder_picture_adds_almost_nothing_to_its_own_size():
    picture = np.zeros((1, 3, 384, 384), dtype=np.float32)
    sent = sum(len(frame) for frame in message_frames({"feeds": {"images": picture}}))
    assert picture.nbytes < sent < picture.nbytes + 256


@pytest.mark.parametrize("dtype", ["float16", "float32", "float64", "uint8", "int32", "int64"])
def test_every_supported_number_type_keeps_its_values_shape_and_type(dtype):
    value = np.arange(24, dtype=dtype).reshape(1, 2, 3, 4)
    [received] = round_trip({"results": [value]})
    assert received["results"][0].dtype == value.dtype
    assert received["results"][0].shape == value.shape
    assert np.array_equal(received["results"][0], value)


@pytest.mark.parametrize(
    "value",
    [
        np.asfortranarray(np.arange(12, dtype=np.float32).reshape(3, 4)),
        np.arange(24, dtype=np.float32).reshape(4, 6)[::2, ::-1],
        np.arange(6, dtype=">f4").reshape(2, 3),
        np.array(7, dtype=np.int64),
        np.empty((0, 4), dtype=np.float32),
    ],
    ids=["fortran", "strided", "big-endian", "scalar", "empty"],
)
def test_memory_layout_does_not_change_the_values_received(value):
    [received] = round_trip({"feeds": {"images": value}})
    assert received["feeds"]["images"].shape == value.shape
    assert np.array_equal(received["feeds"]["images"], value)


def test_not_a_number_and_infinity_survive_so_the_caller_can_reject_them():
    value = np.array([np.nan, np.inf, -np.inf], dtype=np.float32)
    [received] = round_trip({"results": [value]})
    assert np.array_equal(received["results"][0], value, equal_nan=True)


def test_received_arrays_can_be_written_to():
    [received] = round_trip({"results": [np.zeros(3, dtype=np.float32)]})
    received["results"][0][0] = 1


def test_picture_bytes_that_look_like_line_ends_do_not_split_messages():
    newlines = np.full((2, 5), ord("\n"), dtype=np.uint8)
    first, second, third = round_trip({"feeds": {"a": newlines, "b": newlines + 1}}, {"ready": True}, {"feeds": {}})
    assert np.array_equal(first["feeds"]["a"], newlines)
    assert np.array_equal(first["feeds"]["b"], newlines + 1)
    assert second == {"ready": True}
    assert third == {"feeds": {}}


def test_a_ready_message_keeps_its_description_of_the_model_outputs():
    ready = {"ready": True, "inputs": [], "outputs": [{"name": "dets", "shape": [1, 300, 4], "type": "tensor(float)"}]}
    assert round_trip(ready) == [ready]


@pytest.mark.parametrize(
    "value",
    [
        np.array([object()], dtype=object),
        np.array([1 + 2j]),
        np.zeros((1,) * 6, dtype=np.float32),
        np.broadcast_to(np.float32(0), (protocol.MAX_ARRAY_BYTES // 4 + 1,)),
        [1, 2, 3],
    ],
    ids=["object", "complex", "six-dimensions", "oversized", "not-an-array"],
)
def test_an_unsupported_array_is_refused_before_anything_is_sent(value):
    stream = BytesIO()
    with pytest.raises(ValueError):
        write_message(stream, {"results": [value]})
    assert stream.getvalue() == b""


@pytest.mark.parametrize(
    "tensor",
    [
        {"dtype": "float32", "shape": [2**40]},
        {"dtype": "float32", "shape": [2**62, 2**62, 0]},
        {"dtype": "object", "shape": [1]},
        {"dtype": "float32", "shape": [-1]},
        {"dtype": "float32", "shape": [True]},
        {"dtype": "float32", "shape": [1.0]},
        {"dtype": "float32", "shape": [1] * 6},
        {"dtype": "float32", "shape": 1},
        {"dtype": ["float32"], "shape": [1]},
        {"dtype": "float32"},
        {"dtype": "float32", "shape": [1], "extra": 1},
        "AAAA",
        None,
    ],
)
def test_a_malformed_or_oversized_description_is_refused_before_allocation(tensor, monkeypatch):
    monkeypatch.setattr(protocol.np, "empty", lambda *_a, **_k: pytest.fail("allocated an untrusted size"))
    with pytest.raises(ValueError):
        read_message(wire({"results": [tensor]}, b"\0" * 64))


def test_arrays_that_only_exceed_the_limit_together_are_refused(monkeypatch):
    monkeypatch.setattr(protocol, "MAX_MESSAGE_BYTES", 12)
    value = np.zeros(2, dtype=np.float32)
    with pytest.raises(ValueError):
        message_frames({"results": [value, value]})
    with pytest.raises(ValueError):
        read_message(wire({"results": [{"dtype": "float32", "shape": [2]}] * 2}, b"\0" * 16))


def test_too_many_arrays_are_refused():
    with pytest.raises(ValueError):
        read_message(wire({"results": [{"dtype": "uint8", "shape": [0]}] * 17}))


@pytest.mark.parametrize("header", [{"feeds": [1]}, {"results": {"a": 1}}, {"feeds": None}, [1], 3])
def test_a_message_with_the_wrong_structure_is_refused(header):
    with pytest.raises(ValueError):
        read_message(wire(header))


def test_a_picture_cut_short_is_an_error_and_never_a_partial_result():
    stream = BytesIO()
    write_message(stream, {"results": [np.ones(8, dtype=np.float32)]})
    with pytest.raises(EOFError):
        read_message(BytesIO(stream.getvalue()[:-1]))


@pytest.mark.parametrize("raw", [b"", b"not json\n", b"{" + b" " * 2**20 + b"}\n"])
def test_a_missing_unreadable_or_oversized_header_is_refused(raw):
    with pytest.raises(ValueError):
        read_message(BytesIO(raw))
