"""Which cuDNN an NVIDIA card can run (#1242)."""

import pytest

from app.services.inference.cudnn_choice import (
    LEGACY_CUDNN,
    choose_cudnn,
    legacy_cudnn_wheel_for,
    runtime_cuda_major,
)


@pytest.mark.parametrize(
    "capabilities",
    [
        [],
        [(7, 5)],  # Turing, RTX 20-series
        [(8, 9)],  # Ada, RTX 40-series
        [(8, 6), (12, 0)],
    ],
)
def test_newer_cards_keep_the_bundled_cudnn(capabilities):
    assert choose_cudnn(capabilities, runtime_cuda_major=12) == "bundled"


@pytest.mark.parametrize(
    "capabilities",
    [
        [(6, 1)],  # Pascal, GTX 1080 Ti
        [(5, 2)],  # Maxwell, GTX 900-series
        [(7, 0)],  # Volta, Titan V
        [(8, 9), (6, 1)],  # one older card is enough: both run on the older library
    ],
)
def test_cards_cudnn_9_11_dropped_need_the_legacy_cudnn(capabilities):
    assert choose_cudnn(capabilities, runtime_cuda_major=12) == "legacy"


def test_a_runtime_beyond_cuda_12_cannot_serve_an_older_card():
    # CUDA 13 dropped Maxwell, Pascal and Volta itself, so no cuDNN brings them back.
    assert choose_cudnn([(6, 1)], runtime_cuda_major=13) == "unsupported"


def test_a_card_older_than_cuda_12_supports_is_unsupported():
    assert choose_cudnn([(3, 7)], runtime_cuda_major=12) == "unsupported"


def test_an_unknown_runtime_never_guesses_the_legacy_library():
    assert choose_cudnn([(6, 1)], runtime_cuda_major=None) == "unsupported"


@pytest.mark.parametrize(
    ("version", "major"),
    [("12.8", 12), ("12", 12), ("13.0", 13), ("", None), (None, None), ("unknown", None)],
)
def test_runtime_cuda_major_reads_the_onnx_runtime_build(version, major):
    assert runtime_cuda_major(version) == major


def test_the_legacy_wheel_is_pinned_by_checksum_for_each_platform():
    for machine in ("x86_64", "aarch64"):
        wheel = legacy_cudnn_wheel_for(machine)
        assert wheel is not None
        assert wheel.url.startswith("https://files.pythonhosted.org/")
        assert wheel.url.endswith(f"nvidia_cudnn_cu12-{LEGACY_CUDNN.version}-py3-none-manylinux_2_27_{machine}.whl")
        assert len(wheel.sha256) == 64
    assert legacy_cudnn_wheel_for("AMD64") == legacy_cudnn_wheel_for("x86_64")
    assert legacy_cudnn_wheel_for("riscv64") is None
