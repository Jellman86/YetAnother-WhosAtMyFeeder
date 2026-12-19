"""Bounded detector tensors and metadata; never pickle native-child output.

A message is one JSON line. Each array in its ``feeds`` or ``results`` is named
there by type and shape only, and its raw bytes follow the line in that order.
A detector input is 1.8 MB and crosses several times per video frame, so it is
never turned into text: that cost more time than half an NPU inference.
"""

import json
import math
from typing import Any, BinaryIO

import numpy as np

from app.services.classifier_worker_protocol import GPU_RUNTIME_FAILURE_CODES

MAX_HEADER_BYTES = 1024 * 1024
MAX_MESSAGE_BYTES = 48 * 1024 * 1024
MAX_ARRAY_BYTES = 32 * 1024 * 1024
MAX_ARRAYS = 16
MAX_DIMENSIONS = 5
DEVICE_FAILURE_CODES = frozenset(
    (
        *GPU_RUNTIME_FAILURE_CODES,
        "CL_DEVICE_NOT_AVAILABLE",
        "CL_OUT_OF_RESOURCES",
        "CL_OUT_OF_HOST_MEMORY",
        "CL_EXEC_STATUS_ERROR_FOR_EVENTS_IN_WAIT_LIST",
        "ZE_RESULT_ERROR_DEVICE_LOST",
    )
)
_ALLOWED_DTYPES = {"float16", "float32", "float64", "uint8", "int32", "int64"}


def _tensor_groups(message: dict[str, Any]) -> list[tuple[str, list[Any]]]:
    """The message's arrays in wire order, checked for structure and count."""
    groups: list[tuple[str, list[Any]]] = []
    for field, kind in (("feeds", dict), ("results", list)):
        if field not in message:
            continue
        group = message[field]
        if not isinstance(group, kind):
            raise ValueError(f"Detector {field} have the wrong structure")
        groups.append((field, list(group.values()) if isinstance(group, dict) else group))
    if sum(len(values) for _, values in groups) > MAX_ARRAYS:
        raise ValueError("Detector message has too many tensors")
    return groups


def _with_tensors(message: dict[str, Any], groups: list[tuple[str, list[Any]]]) -> dict[str, Any]:
    replaced = dict(message)
    for field, values in groups:
        replaced[field] = dict(zip(message[field], values)) if field == "feeds" else values
    return replaced


def _check_total(sizes: list[int]) -> None:
    if sum(sizes) > MAX_MESSAGE_BYTES:
        raise ValueError("Detector message exceeds its limit")


def array_bytes(value: np.ndarray) -> memoryview:
    """A contiguous array's own memory, without a copy."""
    return memoryview(value.reshape(-1).view(np.uint8))


def _describe_array(value: Any) -> dict[str, Any]:
    if (
        not isinstance(value, np.ndarray)
        or value.dtype.name not in _ALLOWED_DTYPES
        or value.nbytes > MAX_ARRAY_BYTES
        or value.ndim > MAX_DIMENSIONS
    ):
        raise ValueError("Detector tensor exceeds its contract")
    return {"dtype": value.dtype.name, "shape": list(value.shape)}


def _array_size(description: Any) -> int:
    if not isinstance(description, dict) or set(description) != {"dtype", "shape"}:
        raise ValueError("Invalid detector tensor description")
    dtype, shape = description["dtype"], description["shape"]
    if (
        not isinstance(dtype, str)
        or dtype not in _ALLOWED_DTYPES
        or not isinstance(shape, list)
        or len(shape) > MAX_DIMENSIONS
        or any(type(size) is not int or not 0 <= size <= MAX_ARRAY_BYTES for size in shape)
    ):
        raise ValueError("Detector tensor exceeds its contract")
    size = math.prod(shape) * np.dtype(dtype).itemsize
    if size > MAX_ARRAY_BYTES:
        raise ValueError("Detector tensor exceeds its contract")
    return size


def message_frames(message: dict[str, Any]) -> list[bytes | memoryview]:
    """Check the whole message before returning any of it, so a refusal sends nothing."""
    groups = _tensor_groups(message)
    descriptions = [(field, [_describe_array(value) for value in values]) for field, values in groups]
    arrays = [value for _, values in groups for value in values]
    _check_total([value.nbytes for value in arrays])
    header = json.dumps(_with_tensors(message, descriptions), allow_nan=False, separators=(",", ":")).encode() + b"\n"
    if len(header) > MAX_HEADER_BYTES:
        raise ValueError("Detector message exceeds its limit")
    # The name drops byte order, so every array is sent in this machine's own.
    return [header, *(array_bytes(np.ascontiguousarray(value, dtype=value.dtype.name)) for value in arrays)]


def parse_message(header: bytes) -> tuple[dict[str, Any], list[np.ndarray]]:
    """Return the message and, in wire order, its arrays for the reader to fill."""
    if not header or len(header) > MAX_HEADER_BYTES:
        raise ValueError("Detector message is missing or oversized")
    message = json.loads(header)
    if not isinstance(message, dict):
        raise ValueError("Expected detector object")
    groups = _tensor_groups(message)
    _check_total([_array_size(value) for _, values in groups for value in values])
    filled = [(field, [np.empty(value["shape"], dtype=value["dtype"]) for value in values]) for field, values in groups]
    return _with_tensors(message, filled), [array for _, arrays in filled for array in arrays]


def read_message(stream: BinaryIO) -> dict[str, Any]:
    message, arrays = parse_message(stream.readline(MAX_HEADER_BYTES + 1))
    for array in arrays:
        remaining = array_bytes(array)
        while remaining:
            count = stream.readinto(remaining)  # type: ignore[attr-defined]
            if not count:
                raise EOFError("Detector tensor was cut short")
            remaining = remaining[count:]
    return message


def write_message(stream: BinaryIO, message: dict[str, Any]) -> None:
    for frame in message_frames(message):
        stream.write(frame)
    stream.flush()


def validate_metadata(value: dict[str, Any]) -> None:
    """Reject malformed native metadata before the caller uses tensor ports."""
    if value.get("ready") is not True:
        raise ValueError("Detector is not ready")
    for direction in ("inputs", "outputs"):
        ports = value.get(direction)
        if not isinstance(ports, list) or not 1 <= len(ports) <= 16:
            raise ValueError("Invalid detector ports")
        for port in ports:
            if not isinstance(port, dict) or set(port) != {"name", "shape", "type"}:
                raise ValueError("Invalid detector port")
            if any(not isinstance(port[k], str) or not 1 <= len(port[k]) <= 256 for k in ("name", "type")):
                raise ValueError("Invalid detector port name or type")
            shape = port["shape"]
            if (
                not isinstance(shape, list)
                or len(shape) > 5
                or any(
                    not ((type(d) is int and -1 <= d <= 2**31) or (isinstance(d, str) and len(d) <= 128)) for d in shape
                )
            ):
                raise ValueError("Invalid detector port dimensions")
    providers = value.get("providers")
    if (
        not isinstance(providers, list)
        or not 1 <= len(providers) <= 8
        or any(not isinstance(p, str) or not 1 <= len(p) <= 128 for p in providers)
    ):
        raise ValueError("Invalid detector providers")
