import base64
import io

import numpy as np
from PIL import Image

from app.services.classifier_service import _progress_thumb


def _noisy_frame(width: int, height: int) -> Image.Image:
    pixels = np.random.default_rng(7).integers(0, 255, (height // 8, width // 8, 3), dtype=np.uint8)
    return Image.fromarray(pixels).resize((width, height))


def test_progress_thumb_is_sharp_enough_for_the_analysis_screen_and_leaves_the_frame_alone():
    frame = _noisy_frame(1920, 1080)

    thumb = Image.open(io.BytesIO(base64.b64decode(_progress_thumb(frame))))

    assert thumb.format == "JPEG"
    assert thumb.size == (320, 180)
    assert frame.size == (1920, 1080)


def test_progress_thumb_stays_small_enough_to_stream_every_frame():
    assert len(_progress_thumb(_noisy_frame(1600, 1200))) < 64 * 1024


def test_progress_thumb_never_enlarges_a_small_crop():
    thumb = Image.open(io.BytesIO(base64.b64decode(_progress_thumb(_noisy_frame(160, 120)))))

    assert thumb.size == (160, 120)
