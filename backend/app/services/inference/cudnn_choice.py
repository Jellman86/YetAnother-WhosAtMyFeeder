"""Which cuDNN build an NVIDIA card can run (#1242).

cuDNN 9.11 dropped Maxwell, Pascal and Volta (compute capability below 7.5): on those cards its
convolutions fail with "no kernel image" and inference falls back to the CPU. The image keeps a
current cuDNN for every newer card; an older card needs the last release that still carries its
kernels, which is fetched once, on first use, rather than shipped to every install.
"""

from dataclasses import dataclass
from typing import Literal, Sequence

CudnnChoice = Literal["bundled", "legacy", "unsupported"]

# The oldest card the bundled cuDNN serves, and the oldest any CUDA 12 runtime serves.
OLDEST_BUNDLED_CUDNN_CAPABILITY = (7, 5)
OLDEST_CUDA_12_CAPABILITY = (5, 0)
# The legacy library is built for CUDA 12; CUDA 13 dropped these cards outright.
LEGACY_CUDNN_CUDA_MAJOR = 12


@dataclass(frozen=True)
class CudnnWheel:
    url: str
    sha256: str
    size_bytes: int


@dataclass(frozen=True)
class LegacyCudnn:
    version: str
    wheels: dict[str, CudnnWheel]


# The last cuDNN with Maxwell, Pascal and Volta kernels, pinned by checksum.
LEGACY_CUDNN = LegacyCudnn(
    version="9.10.2.21",
    wheels={
        "x86_64": CudnnWheel(
            url=(
                "https://files.pythonhosted.org/packages/ba/51/"
                "e123d997aa098c61d029f76663dedbfb9bc8dcf8c60cbd6adbe42f76d049/"
                "nvidia_cudnn_cu12-9.10.2.21-py3-none-manylinux_2_27_x86_64.whl"
            ),
            sha256="949452be657fa16687d0930933f032835951ef0892b37d2d53824d1a84dc97a8",
            size_bytes=706_758_467,
        ),
        "aarch64": CudnnWheel(
            url=(
                "https://files.pythonhosted.org/packages/fa/41/"
                "e79269ce215c857c935fd86bcfe91a451a584dfc27f1e068f568b9ad1ab7/"
                "nvidia_cudnn_cu12-9.10.2.21-py3-none-manylinux_2_27_aarch64.whl"
            ),
            sha256="c9132cc3f8958447b4910a1720036d9eff5928cc3179b0a51fb6d167c6cc87d8",
            size_bytes=705_026_878,
        ),
    },
)

_MACHINE_ALIASES = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "aarch64", "aarch64": "aarch64"}


def choose_cudnn(capabilities: Sequence[tuple[int, int]], *, runtime_cuda_major: int | None) -> CudnnChoice:
    """The cuDNN every visible card can run: one older card puts them all on the legacy library,
    which still serves the newer ones."""
    if all(tuple(capability) >= OLDEST_BUNDLED_CUDNN_CAPABILITY for capability in capabilities):
        return "bundled"
    if runtime_cuda_major != LEGACY_CUDNN_CUDA_MAJOR:
        return "unsupported"
    if any(tuple(capability) < OLDEST_CUDA_12_CAPABILITY for capability in capabilities):
        return "unsupported"
    return "legacy"


def runtime_cuda_major(cuda_version: str | None) -> int | None:
    """The CUDA major version ONNX Runtime was built against, from its ``cuda_version``."""
    head = str(cuda_version or "").split(".", 1)[0]
    return int(head) if head.isdigit() else None


def legacy_cudnn_wheel_for(machine: str) -> CudnnWheel | None:
    return LEGACY_CUDNN.wheels.get(_MACHINE_ALIASES.get(machine.lower(), ""))
