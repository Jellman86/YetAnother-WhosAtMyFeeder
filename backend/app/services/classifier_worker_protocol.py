import json
from typing import Any, BinaryIO

from PIL import Image


_REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    "ready": ("worker_generation",),
    "heartbeat": ("worker_generation", "busy"),
    "result": ("worker_generation", "request_id", "work_id", "lease_token", "results"),
    "error": ("worker_generation", "request_id", "work_id", "lease_token", "error"),
    "retirement": ("worker_generation", "request_id", "work_id", "lease_token", "error_code", "error"),
    "runtime_recovery": ("worker_generation", "request_id", "work_id", "lease_token", "recovery"),
    "progress": (
        "worker_generation",
        "request_id",
        "work_id",
        "lease_token",
        "current_frame",
        "total_frames",
        "frame_score",
        "top_label",
    ),
    "classify": ("worker_generation", "request_id", "work_id", "lease_token", "image"),
    "classify_video": ("worker_generation", "request_id", "work_id", "lease_token", "video_path"),
    "shutdown": (),
}


# One limit for both ends of the newline-framed pipe. A classify request's JSON
# line names the picture, and its raw RGB bytes follow that line. Results can
# carry large diagnostics, so the ceiling is generous and enforced before
# anything is written: an oversized message fails one request instead of
# desynchronising the framing and killing the worker.
WORKER_PROTOCOL_STREAM_LIMIT_BYTES = 32 * 1024 * 1024
CLASSIFIER_IMAGE_CHANNELS = 3
# A 4K frame is about 25 MB of RGB and fits. Larger than this is refused
# before a single byte is written or allocated.
MAX_CLASSIFIER_IMAGE_DIMENSION = 8192
# Leave room for the JSON line that names the picture, so a frame at this
# size still fits the stream limit once its header is attached.
MAX_CLASSIFIER_IMAGE_BYTES = WORKER_PROTOCOL_STREAM_LIMIT_BYTES - 64 * 1024


def classifier_image_nbytes(width: int, height: int) -> int:
    """Byte length of one packed RGB frame, or a refusal if it cannot be sent."""
    if type(width) is not int or type(height) is not int:
        raise ValueError("Classifier image dimensions must be integers")
    if not 1 <= width <= MAX_CLASSIFIER_IMAGE_DIMENSION or not 1 <= height <= MAX_CLASSIFIER_IMAGE_DIMENSION:
        raise ValueError("Classifier image dimensions exceed their limit")
    size = width * height * CLASSIFIER_IMAGE_CHANNELS
    if size > MAX_CLASSIFIER_IMAGE_BYTES:
        raise ValueError("Classifier image exceeds its limit")
    return size


def frame_rgb_image(image: Image.Image) -> tuple[bytes, int, int]:
    """Packed RGB bytes for the worker pipe. Other modes are converted first."""
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    width, height = rgb.size
    raw = rgb.tobytes()
    if len(raw) != classifier_image_nbytes(width, height):
        raise ValueError("Classifier image byte length does not match its dimensions")
    return raw, width, height


def _require_image_header(value: Any) -> tuple[int, int]:
    if not isinstance(value, dict) or set(value) != {"width", "height"}:
        raise ValueError("Classifier image header is invalid")
    width, height = value["width"], value["height"]
    classifier_image_nbytes(width, height)
    return width, height


def encode_protocol_message(message: dict[str, Any]) -> bytes:
    payload = dict(message)
    image_rgb = payload.pop("image_rgb", None)
    if payload.get("type") == "classify":
        width, height = _require_image_header(payload.get("image"))
        expected = classifier_image_nbytes(width, height)
        if not isinstance(image_rgb, (bytes, bytearray)) or len(image_rgb) != expected:
            raise ValueError("Classifier image byte length does not match its dimensions")
    elif image_rgb is not None:
        raise ValueError("image bytes belong only on a classify request")
    encoded = (json.dumps(payload, separators=(",", ":"), sort_keys=True) + "\n").encode("utf-8")
    if len(encoded) > WORKER_PROTOCOL_STREAM_LIMIT_BYTES:
        raise ValueError(
            f"protocol message of {len(encoded)} bytes exceeds the protocol stream limit "
            f"({WORKER_PROTOCOL_STREAM_LIMIT_BYTES} bytes)"
        )
    if image_rgb is None:
        return encoded
    framed = encoded + bytes(image_rgb)
    if len(framed) > WORKER_PROTOCOL_STREAM_LIMIT_BYTES:
        raise ValueError(
            f"protocol message of {len(framed)} bytes exceeds the protocol stream limit "
            f"({WORKER_PROTOCOL_STREAM_LIMIT_BYTES} bytes)"
        )
    return framed


def decode_protocol_message(raw: bytes | str) -> dict[str, Any]:
    try:
        decoded = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
        payload = json.loads(decoded)
    except Exception as exc:  # pragma: no cover - exercised by malformed payload test
        raise ValueError("invalid protocol message") from exc

    if not isinstance(payload, dict):
        raise ValueError("protocol message must be an object")

    message_type = payload.get("type")
    if not isinstance(message_type, str) or message_type not in _REQUIRED_FIELDS:
        raise ValueError("protocol message type is invalid")

    for field in _REQUIRED_FIELDS[message_type]:
        if field not in payload:
            raise ValueError(f"protocol message missing required field: {field}")

    if message_type == "classify":
        _require_image_header(payload["image"])

    return payload


def _read_exact(stream: BinaryIO, size: int) -> bytes:
    remaining = size
    chunks: list[bytes] = []
    while remaining:
        chunk = stream.read(remaining)
        if not chunk:
            raise EOFError("Classifier image was cut short")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def read_worker_message(stream: BinaryIO) -> dict[str, Any]:
    """One worker message. A classify request's RGB bytes follow its JSON line."""
    header = stream.readline(WORKER_PROTOCOL_STREAM_LIMIT_BYTES + 1)
    if not header:
        raise EOFError("Classifier worker message ended")
    if len(header) > WORKER_PROTOCOL_STREAM_LIMIT_BYTES:
        raise ValueError(
            f"protocol message of {len(header)} bytes exceeds the protocol stream limit "
            f"({WORKER_PROTOCOL_STREAM_LIMIT_BYTES} bytes)"
        )
    message = decode_protocol_message(header)
    if message["type"] != "classify":
        return message
    width, height = _require_image_header(message["image"])
    received = dict(message)
    received["image_rgb"] = _read_exact(stream, classifier_image_nbytes(width, height))
    return received


def build_ready_event(*, worker_generation: int, runtime: dict[str, Any] | None = None) -> dict[str, Any]:
    """The worker's first message: it has loaded its model and can take work.

    ``runtime`` names what the worker actually loaded (backend, provider,
    model id). The parent never loads a model in subprocess mode, so this is
    the only truthful source for what is classifying.
    """
    message: dict[str, Any] = {
        "type": "ready",
        "worker_generation": int(worker_generation),
    }
    if isinstance(runtime, dict) and runtime:
        message["runtime"] = dict(runtime)
    return message


def build_heartbeat_event(
    *,
    worker_generation: int,
    request_id: str | None = None,
    busy: bool = False,
) -> dict[str, Any]:
    message = {
        "type": "heartbeat",
        "worker_generation": int(worker_generation),
        "busy": bool(busy),
    }
    if request_id:
        message["request_id"] = str(request_id)
    return message


def build_result_event(
    *,
    worker_generation: int,
    request_id: str,
    work_id: str,
    lease_token: int,
    results: list[dict[str, Any]],
    runtime: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        **({"runtime": dict(runtime)} if runtime else {}),
        "type": "result",
        "worker_generation": int(worker_generation),
        "request_id": str(request_id),
        "work_id": str(work_id),
        "lease_token": int(lease_token),
        "results": list(results),
    }


def build_error_event(
    *,
    worker_generation: int,
    request_id: str,
    work_id: str,
    lease_token: int,
    error: str,
) -> dict[str, Any]:
    return {
        "type": "error",
        "worker_generation": int(worker_generation),
        "request_id": str(request_id),
        "work_id": str(work_id),
        "lease_token": int(lease_token),
        "error": str(error),
    }


def build_runtime_recovery_event(
    *,
    worker_generation: int,
    request_id: str,
    work_id: str,
    lease_token: int,
    recovery: dict[str, Any],
) -> dict[str, Any]:
    return {
        "type": "runtime_recovery",
        "worker_generation": int(worker_generation),
        "request_id": str(request_id),
        "work_id": str(work_id),
        "lease_token": int(lease_token),
        "recovery": dict(recovery),
    }


def build_classify_request(
    *,
    worker_generation: int,
    request_id: str,
    work_id: str,
    lease_token: int,
    image_rgb: bytes,
    width: int,
    height: int,
    camera_name: str | None,
    model_id: str | None,
    input_context: dict[str, Any] | None = None,
    model_kind: str = "bird",
) -> dict[str, Any]:
    """A classify request. ``image_rgb`` is packed RGB and is not part of the JSON line."""
    expected = classifier_image_nbytes(width, height)
    if not isinstance(image_rgb, (bytes, bytearray)) or len(image_rgb) != expected:
        raise ValueError("Classifier image byte length does not match its dimensions")
    message = {
        "type": "classify",
        "worker_generation": int(worker_generation),
        "request_id": str(request_id),
        "work_id": str(work_id),
        "lease_token": int(lease_token),
        "image": {"width": width, "height": height},
        "image_rgb": bytes(image_rgb),
    }
    if model_kind not in {"bird", "wildlife"}:
        raise ValueError("unsupported classifier model kind")
    if model_kind != "bird":
        message["model_kind"] = model_kind
    if camera_name is not None:
        message["camera_name"] = str(camera_name)
    if model_id is not None:
        message["model_id"] = str(model_id)
    if input_context is not None:
        message["input_context"] = dict(input_context)
    return message


def build_classify_video_request(
    *,
    worker_generation: int,
    request_id: str,
    work_id: str,
    lease_token: int,
    video_path: str,
    stride: int = 5,
    max_frames: int | None = None,
    input_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    message = {
        "type": "classify_video",
        "worker_generation": int(worker_generation),
        "request_id": str(request_id),
        "work_id": str(work_id),
        "lease_token": int(lease_token),
        "video_path": str(video_path),
        "stride": int(stride),
    }
    if max_frames is not None:
        message["max_frames"] = int(max_frames)
    if input_context is not None:
        message["input_context"] = dict(input_context)
    return message


def build_progress_event(
    *,
    worker_generation: int,
    request_id: str,
    work_id: str,
    lease_token: int,
    current_frame: int,
    total_frames: int,
    frame_score: float,
    top_label: str,
    frame_thumb: str | None = None,
    frame_index: int | None = None,
    frame_offset_seconds: float | None = None,
    clip_total: int | None = None,
    model_name: str | None = None,
) -> dict[str, Any]:
    message = {
        "type": "progress",
        "worker_generation": int(worker_generation),
        "request_id": str(request_id),
        "work_id": str(work_id),
        "lease_token": int(lease_token),
        "current_frame": int(current_frame),
        "total_frames": int(total_frames),
        "frame_score": float(frame_score),
        "top_label": str(top_label),
    }
    if frame_thumb is not None:
        message["frame_thumb"] = str(frame_thumb)
    if frame_index is not None:
        message["frame_index"] = int(frame_index)
    if frame_offset_seconds is not None:
        message["frame_offset_seconds"] = float(frame_offset_seconds)
    if clip_total is not None:
        message["clip_total"] = int(clip_total)
    if model_name is not None:
        message["model_name"] = str(model_name)
    return message


def build_shutdown_request() -> dict[str, Any]:
    return {"type": "shutdown"}


# OpenCL codes that mean the GPU device/runtime itself failed, as opposed to
# a model returning unusable numbers. After one of these, the failed native
# objects in the worker cannot be trusted: reloading or even destroying them
# in the same process can abort natively. The worker reports the failure and
# exits instead (#721).
GPU_RUNTIME_FAILURE_CODES = (
    "CL_OUT_OF_RESOURCES",
    "CL_INVALID_EVENT",
    "CL_OUT_OF_HOST_MEMORY",
    "CL_MEM_OBJECT_ALLOCATION_FAILURE",
)

# Deliberate retirement is told apart from an ordinary crash by the
# retirement protocol message, never by this code alone; it only keeps the
# exit reason readable in supervisor metrics.
WORKER_RETIREMENT_EXIT_CODE = 3


class ClassifierWorkerRetirementError(RuntimeError):
    """The worker's GPU runtime failed at device level; retire this process.

    Raised inside an isolated worker instead of hot-swapping or cleaning up
    the failed model in-process. The worker sends a ``retirement`` protocol
    message carrying ``error_code`` before exiting, so the supervisor keeps
    the original cause even if the process then dies natively.
    """

    def __init__(self, *, error_code: str, detail: str) -> None:
        self.error_code = str(error_code)
        self.detail = str(detail)
        super().__init__(self.detail)


def build_retirement_event(
    *,
    worker_generation: int,
    request_id: str,
    work_id: str,
    lease_token: int,
    error_code: str,
    error: str,
) -> dict[str, Any]:
    return {
        "type": "retirement",
        "worker_generation": int(worker_generation),
        "request_id": str(request_id),
        "work_id": str(work_id),
        "lease_token": int(lease_token),
        "error_code": str(error_code),
        "error": str(error),
    }
