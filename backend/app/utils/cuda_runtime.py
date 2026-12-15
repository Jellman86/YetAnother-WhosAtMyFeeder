"""Prepare packaged CUDA libraries, including cuDNN's runtime-loaded DLLs."""

import ctypes
import functools
import importlib.util
import os
from pathlib import Path
import sys
import threading
from typing import Any, Literal

from app.services.inference.cudnn_choice import CudnnChoice, choose_cudnn, runtime_cuda_major

_loader_lock = threading.Lock()

# CUDA driver API attributes for a device's compute capability.
_CU_DEVICE_ATTRIBUTE_COMPUTE_CAPABILITY_MAJOR = 75
_CU_DEVICE_ATTRIBUTE_COMPUTE_CAPABILITY_MINOR = 76

CudnnUnavailableReason = Literal["legacy_cudnn_missing", "card_unsupported"]


class CudnnUnavailableError(RuntimeError):
    """No cuDNN this process may load can run the visible NVIDIA cards (#1242)."""

    def __init__(self, reason: CudnnUnavailableReason, message: str) -> None:
        super().__init__(message)
        self.reason = reason


@functools.cache
def cuda_compute_capabilities() -> list[tuple[int, int]]:
    """Compute capability of each NVIDIA card this process can see, from the driver itself."""
    for library_name in ("libcuda.so.1", "libcuda.so", "nvcuda.dll"):
        try:
            cuda = ctypes.CDLL(library_name)
        except OSError:
            continue
        count = ctypes.c_int(0)
        if cuda.cuInit(0) != 0 or cuda.cuDeviceGetCount(ctypes.byref(count)) != 0:
            return []
        capabilities: list[tuple[int, int]] = []
        for ordinal in range(count.value):
            device = ctypes.c_int(0)
            major = ctypes.c_int(0)
            minor = ctypes.c_int(0)
            if (
                cuda.cuDeviceGet(ctypes.byref(device), ordinal) == 0
                and cuda.cuDeviceGetAttribute(
                    ctypes.byref(major), _CU_DEVICE_ATTRIBUTE_COMPUTE_CAPABILITY_MAJOR, device
                )
                == 0
                and cuda.cuDeviceGetAttribute(
                    ctypes.byref(minor), _CU_DEVICE_ATTRIBUTE_COMPUTE_CAPABILITY_MINOR, device
                )
                == 0
            ):
                capabilities.append((major.value, minor.value))
        return capabilities
    return []


def host_cudnn_choice(runtime: Any) -> CudnnChoice:
    return choose_cudnn(
        cuda_compute_capabilities(), runtime_cuda_major=runtime_cuda_major(getattr(runtime, "cuda_version", None))
    )


def installed_legacy_cudnn_dir() -> Path | None:
    from app.services.legacy_cudnn import legacy_cudnn

    return legacy_cudnn.installed_dir()


def _packaged_nvidia_dll_directories() -> list[str]:
    try:
        namespace = importlib.util.find_spec("nvidia")
    except (ImportError, ValueError):
        return []
    roots = getattr(namespace, "submodule_search_locations", None) or []
    return sorted(
        {
            str(directory.resolve())
            for root in roots
            for directory in Path(root).glob("*/bin")
            if directory.is_dir() and any(directory.glob("*.dll"))
        }
    )


def preload_packaged_cuda_libraries(runtime: Any) -> None:
    """Keep cuDNN's secondary DLLs discoverable throughout Windows inference."""
    with _loader_lock:
        if sys.platform == "win32":
            existing = os.environ.get("PATH", "")
            known = {os.path.normpath(part).casefold() for part in existing.split(os.pathsep) if part}
            additions = [
                directory
                for directory in _packaged_nvidia_dll_directories()
                if os.path.normpath(directory).casefold() not in known
            ]
            if additions:
                # cuDNN uses LoadLibrary at inference time. Preloading its main
                # DLL or add_dll_directory alone does not resolve those modules.
                os.environ["PATH"] = os.pathsep.join([*additions, existing]) if existing else os.pathsep.join(additions)
        preload = getattr(runtime, "preload_dlls", None)
        if not callable(preload):
            return
        choice = host_cudnn_choice(runtime)
        if choice == "bundled":
            preload(directory="")
            return
        # A process keeps the first cuDNN it loads, so the bundled one stays out of any process
        # whose card it cannot serve: CUDA from the image, cuDNN only from a library that fits.
        preload(cuda=True, cudnn=False, directory="")
        if choice == "unsupported":
            raise CudnnUnavailableError(
                "card_unsupported", "No cuDNN for this image's CUDA version supports this NVIDIA card"
            )
        legacy_dir = installed_legacy_cudnn_dir()
        if legacy_dir is None:
            raise CudnnUnavailableError(
                "legacy_cudnn_missing", "This NVIDIA card needs an older cuDNN, which is not downloaded yet"
            )
        preload(cuda=False, cudnn=True, directory=str(legacy_dir))


def prevent_internal_cuda_fallback(session: Any) -> None:
    """Let the application's recovery policy handle a failed CUDA execution."""
    disable = getattr(session, "disable_fallback", None)
    if callable(disable):
        disable()


def verify_cuda_session_provider(session: Any) -> None:
    """A successful CPU retry must not be reported as successful CUDA inference."""
    providers = list(session.get_providers() or [])
    if not providers or providers[0] != "CUDAExecutionProvider":
        raise RuntimeError(f"ONNX Runtime provider changed from CUDA to {providers!r} during inference")
