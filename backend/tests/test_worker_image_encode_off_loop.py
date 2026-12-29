"""Framing an image for a classifier worker must not hold the event loop.

In subprocess mode every image goes to the worker as packed RGB bytes. Recording-frame
identification and backfill send the whole native frame; encoding that picture on the
event loop stalled SSE, MQTT and the API once per bird event.
"""

from __future__ import annotations

import threading

import pytest
from PIL import Image

from app.services.classifier_service import ClassifierService


class _RecordingSupervisor:
    def __init__(self) -> None:
        self.image_rgb: bytes | None = None
        self.width = 0
        self.height = 0

    async def classify(self, **kwargs):
        self.image_rgb = kwargs["image_rgb"]
        self.width = kwargs["width"]
        self.height = kwargs["height"]
        return [{"label": "Dunnock", "score": 0.9, "index": 0}]


@pytest.mark.asyncio
async def test_the_worker_image_is_framed_off_the_event_loop():
    service = ClassifierService()
    supervisor = _RecordingSupervisor()
    service._classifier_supervisor = supervisor
    loop_thread = threading.current_thread()
    framing_threads: list[threading.Thread] = []
    frame_image = service._frame_image_for_worker

    def recording_frame(image: Image.Image) -> tuple[bytes, int, int]:
        framing_threads.append(threading.current_thread())
        return frame_image(image)

    service._frame_image_for_worker = recording_frame
    frame = Image.new("RGB", (64, 36), (40, 120, 200))

    results = await service._run_supervised_inference("live", frame, "birdcam", None)

    assert results == [{"label": "Dunnock", "score": 0.9, "index": 0}]
    assert framing_threads and all(thread is not loop_thread for thread in framing_threads)
    assert (supervisor.width, supervisor.height) == frame.size
    assert supervisor.image_rgb == frame.tobytes()


@pytest.mark.parametrize(
    ("mode", "color"),
    [("RGB", (12, 80, 200)), ("RGBA", (12, 80, 200, 128)), ("L", 90)],
)
def test_worker_frames_are_packed_rgb(mode: str, color: tuple[int, ...] | int):
    frame = Image.new(mode, (5, 4), color)
    raw, width, height = ClassifierService()._frame_image_for_worker(frame)

    assert (width, height) == frame.size
    assert raw == frame.convert("RGB").tobytes()
    assert len(raw) == width * height * 3
