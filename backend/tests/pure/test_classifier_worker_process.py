import asyncio
import io
from unittest.mock import MagicMock

from PIL import Image

import pytest

from app.services.classifier_worker_process import ClassifierWorkerProcess, _build_default_classify_fn
from app.services.classifier_worker_protocol import (
    build_classify_request,
    build_classify_video_request,
    decode_protocol_message,
)


class _MemoryWriter:
    def __init__(self) -> None:
        self.messages: list[dict] = []
        self.closed = False

    def write(self, data: bytes) -> None:
        self.messages.append(decode_protocol_message(data))

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True


def test_default_worker_dispatches_wildlife_without_using_bird_model(monkeypatch):
    from app.services import classifier_service

    monkeypatch.delenv("YA_WAMF_CLASSIFIER_WORKER_TEST_MODE", raising=False)
    service = MagicMock()
    service.classify_wildlife.return_value = [{"label": "Fox", "score": 0.9}]
    monkeypatch.setattr(classifier_service, "ClassifierService", lambda **_: service)
    frame = Image.new("RGB", (8, 8), (1, 2, 3))
    classify = _build_default_classify_fn()
    result = classify(
        image_rgb=frame.tobytes(),
        width=8,
        height=8,
        camera_name=None,
        model_id=None,
        model_kind="wildlife",
        input_context={"is_cropped": True},
    )
    assert result[0]["label"] == "Fox"
    service.classify.assert_not_called()
    sent = service.classify_wildlife.call_args.args[0]
    assert sent.mode == "RGB"
    assert sent.size == frame.size
    assert sent.tobytes() == frame.tobytes()
    assert service.classify_wildlife.call_args.kwargs["input_context"] == {"is_cropped": True}


@pytest.mark.asyncio
async def test_worker_protocol_keeps_wildlife_request_kind_and_context():
    reader = asyncio.StreamReader()
    writer = _MemoryWriter()
    seen = []

    def classify(**kwargs):
        seen.append(kwargs)
        return [{"label": "Fox", "score": 0.9}]

    process = ClassifierWorkerProcess(reader=reader, writer=writer, classify_fn=classify, worker_generation=1)
    message = build_classify_request(
        worker_generation=1,
        request_id="req",
        work_id="work",
        lease_token=1,
        image_rgb=b"\x00\x00\x00",
        width=1,
        height=1,
        camera_name=None,
        model_id=None,
        model_kind="wildlife",
        input_context={"is_cropped": True},
    )
    reader.feed_data(process.encode_message(message))
    reader.feed_eof()
    await process.run()
    assert seen[0]["model_kind"] == "wildlife"
    assert seen[0]["input_context"] == {"is_cropped": True}
    assert writer.messages[-1]["results"][0]["label"] == "Fox"


class _SlowProgressWriter(_MemoryWriter):
    """Delays the first progress drain longer than the worker's progress-emit
    timeout so the timeout path is exercised, without a real-time wait."""

    def __init__(self, slow_drain_seconds: float = 0.2) -> None:
        super().__init__()
        self._slow_next_progress = True
        self._slow_drain_seconds = slow_drain_seconds
        self.slow_drain_done = asyncio.Event()

    async def drain(self) -> None:
        if self._slow_next_progress and self.messages and self.messages[-1].get("type") == "progress":
            self._slow_next_progress = False
            await asyncio.sleep(self._slow_drain_seconds)
            self.slow_drain_done.set()
            return None
        return None


async def _feed_lines(reader: asyncio.StreamReader, messages: list[dict]) -> None:
    for message in messages:
        reader.feed_data((await asyncio.to_thread(lambda: message)).__class__ and b"")


@pytest.mark.asyncio
async def test_classifier_worker_process_emits_ready_and_heartbeat():
    reader = asyncio.StreamReader()
    writer = _MemoryWriter()
    process = ClassifierWorkerProcess(
        reader=reader,
        writer=writer,
        classify_fn=lambda **_: [],
        worker_generation=9,
        heartbeat_interval_seconds=0.01,
    )

    task = asyncio.create_task(process.run())
    await asyncio.sleep(0.03)
    reader.feed_eof()
    await task

    assert writer.messages[0]["type"] == "ready"
    assert writer.messages[0]["worker_generation"] == 9
    assert any(message["type"] == "heartbeat" for message in writer.messages[1:])


@pytest.mark.asyncio
async def test_classifier_worker_process_handles_classify_request():
    reader = asyncio.StreamReader()
    writer = _MemoryWriter()
    seen: list[tuple[str | None, str | None]] = []

    def _classify_fn(*, image_rgb: bytes, width: int, height: int, camera_name: str | None, model_id: str | None):
        seen.append((camera_name, model_id))
        assert (width, height, image_rgb) == (1, 1, b"\x00\x00\x00")
        return [{"label": "Robin", "score": 0.92}]

    process = ClassifierWorkerProcess(
        reader=reader,
        writer=writer,
        classify_fn=_classify_fn,
        worker_generation=10,
        heartbeat_interval_seconds=0.5,
    )

    task = asyncio.create_task(process.run())
    await asyncio.sleep(0)
    reader.feed_data(
        process.encode_message(
            build_classify_request(
                worker_generation=10,
                request_id="req-1",
                work_id="live-1",
                lease_token=4,
                image_rgb=b"\x00\x00\x00",
                width=1,
                height=1,
                camera_name="front",
                model_id="default",
            )
        )
    )
    await asyncio.sleep(0.05)
    reader.feed_eof()
    await task

    assert seen == [("front", "default")]
    assert any(message["type"] == "result" and message["results"][0]["label"] == "Robin" for message in writer.messages)


@pytest.mark.asyncio
async def test_classifier_worker_process_handles_classify_request_with_input_context_and_legacy_callback():
    reader = asyncio.StreamReader()
    writer = _MemoryWriter()
    seen: list[tuple[str | None, str | None]] = []

    def _classify_fn(*, image_rgb: bytes, width: int, height: int, camera_name: str | None, model_id: str | None):
        seen.append((camera_name, model_id))
        assert (width, height, image_rgb) == (1, 1, b"\x00\x00\x00")
        return [{"label": "Robin", "score": 0.92}]

    process = ClassifierWorkerProcess(
        reader=reader,
        writer=writer,
        classify_fn=_classify_fn,
        worker_generation=10,
        heartbeat_interval_seconds=0.5,
    )

    task = asyncio.create_task(process.run())
    await asyncio.sleep(0)
    reader.feed_data(
        process.encode_message(
            build_classify_request(
                worker_generation=10,
                request_id="req-1",
                work_id="live-1",
                lease_token=4,
                image_rgb=b"\x00\x00\x00",
                width=1,
                height=1,
                camera_name="front",
                model_id="default",
                input_context={"is_cropped": True},
            )
        )
    )
    await asyncio.sleep(0.05)
    reader.feed_eof()
    await task

    assert seen == [("front", "default")]
    assert any(message["type"] == "result" and message["results"][0]["label"] == "Robin" for message in writer.messages)


@pytest.mark.asyncio
async def test_classifier_worker_process_forwards_input_context_to_new_callback_signature():
    reader = asyncio.StreamReader()
    writer = _MemoryWriter()
    seen: list[dict | None] = []

    def _classify_fn(
        *, image_rgb: bytes, width: int, height: int, camera_name: str | None, model_id: str | None, input_context=None
    ):
        seen.append(input_context)
        assert (width, height, image_rgb) == (1, 1, b"\x00\x00\x00")
        return [{"label": "Robin", "score": 0.92}]

    process = ClassifierWorkerProcess(
        reader=reader,
        writer=writer,
        classify_fn=_classify_fn,
        worker_generation=10,
        heartbeat_interval_seconds=0.5,
    )

    task = asyncio.create_task(process.run())
    await asyncio.sleep(0)
    reader.feed_data(
        process.encode_message(
            build_classify_request(
                worker_generation=10,
                request_id="req-1",
                work_id="live-1",
                lease_token=4,
                image_rgb=b"\x00\x00\x00",
                width=1,
                height=1,
                camera_name="front",
                model_id="default",
                input_context={"is_cropped": True},
            )
        )
    )
    await asyncio.sleep(0.05)
    reader.feed_eof()
    await task

    assert seen[0]["is_cropped"] is True
    assert any(message["type"] == "result" and message["results"][0]["label"] == "Robin" for message in writer.messages)


@pytest.mark.asyncio
async def test_classifier_worker_process_emits_structured_error():
    reader = asyncio.StreamReader()
    writer = _MemoryWriter()

    def _classify_fn(**_kwargs):
        raise RuntimeError("broken")

    process = ClassifierWorkerProcess(
        reader=reader,
        writer=writer,
        classify_fn=_classify_fn,
        worker_generation=11,
        heartbeat_interval_seconds=0.5,
    )

    task = asyncio.create_task(process.run())
    await asyncio.sleep(0)
    reader.feed_data(
        process.encode_message(
            build_classify_request(
                worker_generation=11,
                request_id="req-2",
                work_id="live-2",
                lease_token=5,
                image_rgb=b"\x00\x00\x00",
                width=1,
                height=1,
                camera_name=None,
                model_id=None,
            )
        )
    )
    await asyncio.sleep(0.05)
    reader.feed_eof()
    await task

    assert any(message["type"] == "error" and message["error"] == "broken" for message in writer.messages)


@pytest.mark.asyncio
async def test_classifier_worker_process_emits_runtime_recovery_event():
    reader = asyncio.StreamReader()
    writer = _MemoryWriter()
    runtime_recovery = {"value": None}

    def _classify_fn(**_kwargs):
        runtime_recovery["value"] = {
            "status": "recovered",
            "failed_backend": "openvino",
            "failed_provider": "GPU",
            "recovered_backend": "openvino",
            "recovered_provider": "intel_cpu",
            "detail": "invalid probabilities",
            "at": 123.0,
            "diagnostics": {
                "output_summary": {
                    "nan_count": 10000,
                    "finite_count": 0,
                },
                "compile_properties": {
                    "INFERENCE_PRECISION_HINT": "f32",
                },
            },
        }
        return [{"label": "Robin", "score": 0.9}]

    process = ClassifierWorkerProcess(
        reader=reader,
        writer=writer,
        classify_fn=_classify_fn,
        worker_generation=12,
        heartbeat_interval_seconds=0.5,
        runtime_recovery_getter=lambda: runtime_recovery["value"],
    )

    task = asyncio.create_task(process.run())
    await asyncio.sleep(0)
    reader.feed_data(
        process.encode_message(
            build_classify_request(
                worker_generation=12,
                request_id="req-3",
                work_id="live-3",
                lease_token=6,
                image_rgb=b"\x00\x00\x00",
                width=1,
                height=1,
                camera_name="front",
                model_id="default",
            )
        )
    )
    await asyncio.sleep(0.05)
    reader.feed_eof()
    await task

    assert any(
        message["type"] == "runtime_recovery"
        and message["recovery"]["failed_provider"] == "GPU"
        and message["recovery"]["diagnostics"]["output_summary"]["nan_count"] == 10000
        for message in writer.messages
    )


@pytest.mark.asyncio
async def test_classifier_worker_process_handles_video_request_and_progress():
    reader = asyncio.StreamReader()
    writer = _MemoryWriter()
    seen_contexts = []

    def _classify_video_fn(
        *,
        video_path: str,
        stride: int,
        max_frames: int | None,
        progress_callback,
        input_context=None,
    ):
        assert video_path == "/tmp/demo.mp4"
        seen_contexts.append(input_context)
        progress_callback(1, 3, 0.7, "Robin", None, 0, 3, "bird", 0.75)
        return [{"label": "Robin", "score": 0.91, "index": 0}]

    process = ClassifierWorkerProcess(
        reader=reader,
        writer=writer,
        classify_fn=lambda **_: [],
        classify_video_fn=_classify_video_fn,
        worker_generation=13,
        heartbeat_interval_seconds=0.5,
    )

    task = asyncio.create_task(process.run())
    await asyncio.sleep(0)
    reader.feed_data(
        process.encode_message(
            build_classify_video_request(
                worker_generation=13,
                request_id="req-video",
                work_id="video-1",
                lease_token=7,
                video_path="/tmp/demo.mp4",
                stride=5,
                max_frames=3,
                input_context={"is_cropped": False, "event_id": "evt-video"},
            )
        )
    )
    await asyncio.sleep(0.05)
    reader.feed_eof()
    await task

    assert any(
        message["type"] == "progress" and message["top_label"] == "Robin" and message["frame_offset_seconds"] == 0.75
        for message in writer.messages
    )
    assert any(message["type"] == "result" and message["results"][0]["label"] == "Robin" for message in writer.messages)
    assert seen_contexts[0]["event_id"] == "evt-video"


@pytest.mark.asyncio
async def test_classifier_worker_process_accepts_keyword_progress_callback_arguments():
    reader = asyncio.StreamReader()
    writer = _MemoryWriter()

    def _classify_video_fn(*, video_path: str, stride: int, max_frames: int | None, progress_callback):
        assert video_path == "/tmp/demo.mp4"
        progress_callback(
            current_frame=1,
            total_frames=3,
            frame_score=0.7,
            top_label="Robin",
            frame_thumb=None,
            frame_index=0,
            clip_total=3,
            model_name="bird",
            frame_offset_seconds=0.5,
        )
        return [{"label": "Robin", "score": 0.91, "index": 0}]

    process = ClassifierWorkerProcess(
        reader=reader,
        writer=writer,
        classify_fn=lambda **_: [],
        classify_video_fn=_classify_video_fn,
        worker_generation=15,
        heartbeat_interval_seconds=0.5,
    )

    task = asyncio.create_task(process.run())
    await asyncio.sleep(0)
    reader.feed_data(
        process.encode_message(
            build_classify_video_request(
                worker_generation=15,
                request_id="req-video-keyword-progress",
                work_id="video-3",
                lease_token=9,
                video_path="/tmp/demo.mp4",
                stride=5,
                max_frames=3,
            )
        )
    )
    await asyncio.sleep(0.05)
    reader.feed_eof()
    await task

    assert any(
        message["type"] == "progress" and message["top_label"] == "Robin" and message["frame_offset_seconds"] == 0.5
        for message in writer.messages
    )
    assert any(message["type"] == "result" and message["results"][0]["label"] == "Robin" for message in writer.messages)
    assert not any(message["type"] == "error" for message in writer.messages)


@pytest.mark.asyncio
async def test_classifier_worker_process_does_not_fail_video_classification_when_progress_emit_is_slow():
    reader = asyncio.StreamReader()
    writer = _SlowProgressWriter()

    def _classify_video_fn(*, video_path: str, stride: int, max_frames: int | None, progress_callback):
        assert video_path == "/tmp/demo.mp4"
        progress_callback(1, 3, 0.7, "Robin", None, 0, 3, "bird")
        return [{"label": "Robin", "score": 0.91, "index": 0}]

    # Drain (0.2s) deliberately exceeds the injected progress-emit timeout (0.05s)
    # so the timeout path runs. Both are small, so the test does not rely on
    # wall-clock margins that shift under coverage instrumentation.
    process = ClassifierWorkerProcess(
        reader=reader,
        writer=writer,
        classify_fn=lambda **_: [],
        classify_video_fn=_classify_video_fn,
        worker_generation=14,
        heartbeat_interval_seconds=0.5,
        progress_emit_timeout_seconds=0.05,
    )

    task = asyncio.create_task(process.run())
    await asyncio.sleep(0)
    reader.feed_data(
        process.encode_message(
            build_classify_video_request(
                worker_generation=14,
                request_id="req-video-slow-progress",
                work_id="video-2",
                lease_token=8,
                video_path="/tmp/demo.mp4",
                stride=5,
                max_frames=3,
            )
        )
    )

    # Wait for completion by observing the result, not a fixed sleep, so the test
    # is deterministic regardless of execution speed. Bound the wait so a
    # regression fails fast instead of hanging.
    async def _wait_for_result() -> None:
        while not any(message["type"] == "result" for message in writer.messages):
            await asyncio.sleep(0.01)

    await asyncio.wait_for(_wait_for_result(), timeout=5)
    reader.feed_eof()
    await asyncio.wait_for(task, timeout=5)
    # Let the deliberately-slow progress emit finish so it is not left pending.
    await asyncio.wait_for(writer.slow_drain_done.wait(), timeout=5)

    assert any(message["type"] == "progress" for message in writer.messages)
    assert any(message["type"] == "result" and message["results"][0]["label"] == "Robin" for message in writer.messages)
    assert not any(message["type"] == "error" for message in writer.messages)


@pytest.mark.asyncio
async def test_classifier_worker_process_reports_what_it_loaded_in_the_ready_event():
    reader = asyncio.StreamReader()
    writer = _MemoryWriter()
    process = ClassifierWorkerProcess(
        reader=reader,
        writer=writer,
        classify_fn=lambda **_: [],
        worker_generation=4,
        heartbeat_interval_seconds=0.01,
        runtime_identity_getter=lambda: {
            "inference_backend": "openvino",
            "active_provider": "intel_npu",
            "model_id": "rope_vit_b14_inat21",
        },
    )

    task = asyncio.create_task(process.run())
    await asyncio.sleep(0.02)
    reader.feed_eof()
    await task

    assert writer.messages[0]["type"] == "ready"
    assert writer.messages[0]["runtime"] == {
        "inference_backend": "openvino",
        "active_provider": "intel_npu",
        "model_id": "rope_vit_b14_inat21",
    }


@pytest.mark.asyncio
async def test_classifier_worker_process_still_reports_ready_when_the_identity_getter_fails():
    reader = asyncio.StreamReader()
    writer = _MemoryWriter()

    def _broken() -> dict:
        raise RuntimeError("no model manager here")

    process = ClassifierWorkerProcess(
        reader=reader,
        writer=writer,
        classify_fn=lambda **_: [],
        worker_generation=1,
        heartbeat_interval_seconds=0.01,
        runtime_identity_getter=_broken,
    )

    task = asyncio.create_task(process.run())
    await asyncio.sleep(0.02)
    reader.feed_eof()
    await task

    assert writer.messages[0]["type"] == "ready"
    assert "runtime" not in writer.messages[0]


@pytest.mark.asyncio
async def test_windows_worker_reads_pipe_as_bytes_without_proactor_file_descriptors(monkeypatch):
    from io import BytesIO
    from unittest.mock import AsyncMock
    import app.services.classifier_worker_process as module
    from app.services.classifier_worker_protocol import build_shutdown_request, encode_protocol_message

    monkeypatch.setattr(module.sys, "platform", "win32")
    stdin = BytesIO(encode_protocol_message(build_shutdown_request()))
    monkeypatch.setattr(module.sys, "stdin", type("Stdin", (), {"buffer": stdin})())
    connect = AsyncMock(side_effect=AssertionError("Windows CRT fd is not a native pipe handle"))
    monkeypatch.setattr(asyncio.get_running_loop(), "connect_read_pipe", connect)
    writer = _MemoryWriter()
    await asyncio.wait_for(module.run_worker_main(classify_fn=lambda **_: [], writer=writer), 1)
    assert writer.messages[0]["type"] == "ready"
    connect.assert_not_called()


@pytest.mark.asyncio
async def test_windows_pipe_reader_rejects_oversize_frame_without_unbounded_read(monkeypatch):
    import app.services.classifier_worker_process as module

    monkeypatch.setattr(module, "WORKER_PROTOCOL_STREAM_LIMIT_BYTES", 8)
    stream = io.BytesIO(b"123456789012345\n")
    reader = module._WindowsStdinReader(stream)
    with pytest.raises(ValueError, match="stream limit"):
        await reader.readline()
    assert stream.tell() == 9


@pytest.mark.asyncio
async def test_windows_pipe_reader_refuses_a_short_image():
    from app.services.classifier_worker_process import _WindowsStdinReader

    reader = _WindowsStdinReader(io.BytesIO(b"\x00\x01"))
    with pytest.raises(EOFError, match="cut short"):
        await reader.readexactly(3)
