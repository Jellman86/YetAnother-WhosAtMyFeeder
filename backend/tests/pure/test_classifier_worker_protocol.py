import pytest

from app.services.classifier_worker_protocol import (
    build_classify_request,
    build_classify_video_request,
    build_error_event,
    build_heartbeat_event,
    build_progress_event,
    build_ready_event,
    build_runtime_recovery_event,
    build_result_event,
    decode_protocol_message,
    encode_protocol_message,
)


def test_classifier_worker_protocol_round_trips_ready_message():
    encoded = encode_protocol_message(build_ready_event(worker_generation=2))

    decoded = decode_protocol_message(encoded)

    assert decoded["type"] == "ready"
    assert decoded["worker_generation"] == 2


def test_classifier_worker_protocol_round_trips_heartbeat_message():
    encoded = encode_protocol_message(build_heartbeat_event(worker_generation=3, request_id="req-1", busy=True))

    decoded = decode_protocol_message(encoded)

    assert decoded["type"] == "heartbeat"
    assert decoded["worker_generation"] == 3
    assert decoded["request_id"] == "req-1"
    assert decoded["busy"] is True


def test_classifier_worker_protocol_round_trips_result_message():
    encoded = encode_protocol_message(
        build_result_event(
            worker_generation=4,
            request_id="req-2",
            work_id="live-9",
            lease_token=7,
            results=[{"label": "Robin", "score": 0.91}],
        )
    )

    decoded = decode_protocol_message(encoded)

    assert decoded["type"] == "result"
    assert decoded["work_id"] == "live-9"
    assert decoded["lease_token"] == 7
    assert decoded["results"][0]["label"] == "Robin"


def test_classifier_worker_protocol_round_trips_error_message():
    encoded = encode_protocol_message(
        build_error_event(
            worker_generation=5,
            request_id="req-3",
            work_id="background-2",
            lease_token=1,
            error="boom",
        )
    )

    decoded = decode_protocol_message(encoded)

    assert decoded["type"] == "error"
    assert decoded["error"] == "boom"


def test_classifier_worker_protocol_round_trips_runtime_recovery_message():
    encoded = encode_protocol_message(
        build_runtime_recovery_event(
            worker_generation=6,
            request_id="req-5",
            work_id="live-11",
            lease_token=3,
            recovery={
                "status": "recovered",
                "failed_backend": "openvino",
                "failed_provider": "GPU",
                "recovered_backend": "openvino",
                "recovered_provider": "intel_cpu",
                "detail": "invalid probabilities",
                "at": 123.0,
            },
        )
    )

    decoded = decode_protocol_message(encoded)

    assert decoded["type"] == "runtime_recovery"
    assert decoded["recovery"]["failed_provider"] == "GPU"
    assert decoded["recovery"]["recovered_provider"] == "intel_cpu"


def test_classifier_worker_protocol_rejects_malformed_message():
    with pytest.raises(ValueError, match="protocol message"):
        decode_protocol_message(b'{"hello":"world"}\n')


@pytest.mark.parametrize(
    ("mode", "color"),
    [("RGB", (12, 40, 90)), ("RGBA", (12, 40, 90, 200)), ("L", 180)],
)
def test_rgb_rgba_and_greyscale_frames_round_trip_as_packed_rgb(mode, color):
    from io import BytesIO

    from PIL import Image

    from app.services.classifier_worker_protocol import frame_rgb_image, read_worker_message

    frame = Image.new(mode, (6, 5), color)
    raw, width, height = frame_rgb_image(frame)
    message = build_classify_request(
        worker_generation=1,
        request_id="req",
        work_id="work",
        lease_token=1,
        image_rgb=raw,
        width=width,
        height=height,
        camera_name=None,
        model_id=None,
    )
    stream = BytesIO(encode_protocol_message(message))
    received = read_worker_message(stream)

    assert received["image"] == {"width": width, "height": height}
    assert received["image_rgb"] == frame.convert("RGB").tobytes()
    assert stream.read() == b""


def test_classifier_worker_protocol_builds_classify_request():
    message = build_classify_request(
        worker_generation=6,
        request_id="req-4",
        work_id="live-10",
        lease_token=2,
        image_rgb=b"\x0a\x0b\x0c",
        width=1,
        height=1,
        camera_name="front",
        model_id="default",
        input_context={"is_cropped": True},
    )

    assert message["type"] == "classify"
    assert message["request_id"] == "req-4"
    assert message["image"] == {"width": 1, "height": 1}
    assert message["image_rgb"] == b"\x0a\x0b\x0c"
    assert message["camera_name"] == "front"
    assert message["model_id"] == "default"
    assert message["input_context"]["is_cropped"] is True


def test_classifier_worker_protocol_round_trips_classify_request_with_input_context():
    from io import BytesIO

    from app.services.classifier_worker_protocol import read_worker_message

    raw = b"\x0a\x00\x0a" * 4
    message = build_classify_request(
        worker_generation=6,
        request_id="req-4",
        work_id="live-10",
        lease_token=2,
        image_rgb=raw,
        width=2,
        height=2,
        camera_name="front",
        model_id="default",
        input_context={"is_cropped": False},
    )
    stream = BytesIO()
    stream.write(encode_protocol_message(message))
    stream.write(encode_protocol_message({"type": "shutdown"}))
    stream.seek(0)

    decoded = read_worker_message(stream)
    following = read_worker_message(stream)

    assert decoded["input_context"]["is_cropped"] is False
    assert decoded["image_rgb"] == raw
    assert following == {"type": "shutdown"}


def test_classifier_worker_protocol_round_trips_video_messages():
    request = build_classify_video_request(
        worker_generation=7,
        request_id="req-video",
        work_id="video-1",
        lease_token=9,
        video_path="/tmp/demo.mp4",
        stride=5,
        max_frames=12,
        input_context={"is_cropped": False, "event_id": "evt-video"},
    )
    progress = build_progress_event(
        worker_generation=7,
        request_id="req-video",
        work_id="video-1",
        lease_token=9,
        current_frame=3,
        total_frames=12,
        frame_score=0.81,
        top_label="Robin",
        frame_offset_seconds=1.25,
    )

    decoded_request = decode_protocol_message(encode_protocol_message(request))
    decoded_progress = decode_protocol_message(encode_protocol_message(progress))

    assert decoded_request["type"] == "classify_video"
    assert decoded_request["video_path"] == "/tmp/demo.mp4"
    assert decoded_request["input_context"]["event_id"] == "evt-video"
    assert decoded_progress["type"] == "progress"
    assert decoded_progress["current_frame"] == 3
    assert decoded_progress["top_label"] == "Robin"
    assert decoded_progress["frame_offset_seconds"] == 1.25


def test_stream_limit_is_a_shared_protocol_property():
    """Both ends of the pipe read newline-framed JSON, so both must share one
    generous limit. A high-quality snapshot is ~3MB of JPEG, ~4MB as base64 -
    the worker's old 4MB stdin limit sat exactly on that boundary, and the
    supervisor read responses with only 512KB, so a single large frame killed
    the worker with LimitOverrunError instead of failing one request (#305
    era hardening, observed live on 2026-08-29)."""
    import inspect

    from app.services import classifier_worker_client, classifier_worker_process
    from app.services.classifier_worker_protocol import WORKER_PROTOCOL_STREAM_LIMIT_BYTES

    assert WORKER_PROTOCOL_STREAM_LIMIT_BYTES >= 32 * 1024 * 1024

    assert classifier_worker_process.WORKER_PROTOCOL_STREAM_LIMIT_BYTES is WORKER_PROTOCOL_STREAM_LIMIT_BYTES
    spawn_source = inspect.getsource(classifier_worker_client.ClassifierWorkerClient._spawn_process)
    assert "limit=WORKER_PROTOCOL_STREAM_LIMIT_BYTES" in spawn_source
    assert "512 * 1024" not in spawn_source


def test_oversized_request_fails_cleanly_instead_of_poisoning_the_pipe():
    """A message that cannot fit the stream limit must be refused before it is
    written: half-written giant lines desynchronise the newline framing and
    take the worker down with them."""
    from io import BytesIO

    import pytest

    from app.services.classifier_worker_protocol import (
        WORKER_PROTOCOL_STREAM_LIMIT_BYTES,
        classifier_image_nbytes,
        encode_protocol_message,
        read_worker_message,
    )

    with pytest.raises(ValueError, match="exceeds"):
        classifier_image_nbytes(8000, 8000)
    with pytest.raises(ValueError, match="byte length"):
        build_classify_request(
            worker_generation=1,
            request_id="req",
            work_id="work",
            lease_token=1,
            image_rgb=b"\x00\x00",
            width=1,
            height=1,
            camera_name=None,
            model_id=None,
        )
    huge = {"type": "shutdown", "note": "x" * (WORKER_PROTOCOL_STREAM_LIMIT_BYTES + 1)}
    with pytest.raises(ValueError, match="exceeds the protocol stream limit"):
        encode_protocol_message(huge)

    frame = encode_protocol_message(
        build_classify_request(
            worker_generation=1,
            request_id="req",
            work_id="work",
            lease_token=1,
            image_rgb=b"\x01\x02\x03",
            width=1,
            height=1,
            camera_name=None,
            model_id=None,
        )
    )
    with pytest.raises(EOFError):
        read_worker_message(BytesIO(frame[:-1]))


def test_ready_event_carries_the_runtime_the_worker_loaded():
    from app.services.classifier_worker_protocol import decode_protocol_message, encode_protocol_message

    runtime = {"inference_backend": "openvino", "active_provider": "intel_npu", "model_id": "rope_vit_b14_inat21"}
    decoded = decode_protocol_message(encode_protocol_message(build_ready_event(worker_generation=3, runtime=runtime)))

    assert decoded["type"] == "ready"
    assert decoded["runtime"] == runtime


def test_ready_event_without_a_runtime_stays_as_it_was():
    assert "runtime" not in build_ready_event(worker_generation=1)
    assert "runtime" not in build_ready_event(worker_generation=1, runtime={})
