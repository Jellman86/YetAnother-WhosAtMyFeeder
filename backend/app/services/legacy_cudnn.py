"""Fetch, once, the cuDNN an older NVIDIA card needs (#1242).

Only an install whose card the bundled cuDNN no longer serves downloads it, so every other install
keeps a smaller image. The download is pinned by checksum, unpacked beside the persistent data and
only its cuDNN libraries are kept. Until it is in place CUDA reports why it is not in use.
"""

import asyncio
import hashlib
import json
import os
import platform
import shutil
import sys
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

import aiofiles
import httpx
import structlog

from app.services.inference.cudnn_choice import LEGACY_CUDNN, CudnnWheel, LegacyCudnn, legacy_cudnn_wheel_for

log = structlog.get_logger()

InstallState = Literal["missing", "downloading", "installing", "ready", "failed"]
InstallError = Literal[
    "unsupported_platform", "not_enough_space", "download_failed", "checksum_mismatch", "unpack_failed"
]

_WHEEL_LIBRARY_PREFIX = "nvidia/cudnn/lib/"
_MARKER = "installed.json"
# Unpacked, the libraries take about twice the download; keep room for both while unpacking.
_SPACE_FACTOR = 3
_CHUNK_BYTES = 1024 * 1024


@dataclass
class LegacyCudnnStatus:
    version: str
    state: InstallState = "missing"
    bytes_done: int = 0
    bytes_total: int = 0
    error: InstallError | None = None


class LegacyCudnnInstaller:
    def __init__(self, root: Path, release: LegacyCudnn = LEGACY_CUDNN, wheel: CudnnWheel | None = None) -> None:
        self._root = root
        self._release = release
        self._wheel = wheel
        self._lock = asyncio.Lock()
        self._status = LegacyCudnnStatus(version=release.version)

    @property
    def library_dir(self) -> Path:
        return self._root / f"cudnn-{self._release.version}"

    def _wheel_for_host(self) -> CudnnWheel | None:
        if self._wheel is not None:
            return self._wheel
        return legacy_cudnn_wheel_for(platform.machine()) if sys.platform.startswith("linux") else None

    def installed_dir(self) -> Path | None:
        """The unpacked libraries, when a finished install of the pinned download is in place."""
        wheel = self._wheel_for_host()
        marker = self.library_dir / _MARKER
        if wheel is None or not marker.is_file():
            return None
        try:
            recorded = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if recorded.get("sha256") != wheel.sha256:
            return None
        return self.library_dir

    def status(self) -> LegacyCudnnStatus:
        if self._status.state != "ready" and self.installed_dir() is not None:
            self._status = LegacyCudnnStatus(version=self._release.version, state="ready")
        return LegacyCudnnStatus(**asdict(self._status))

    async def install(self, client: httpx.AsyncClient) -> Path | None:
        """Download, verify and unpack the libraries; answers their folder, or None with the reason in status."""
        async with self._lock:
            existing = self.installed_dir()
            if existing is not None:
                self._status = LegacyCudnnStatus(version=self._release.version, state="ready")
                return existing
            wheel = self._wheel_for_host()
            if wheel is None:
                return self._fail("unsupported_platform")
            await asyncio.to_thread(self._root.mkdir, parents=True, exist_ok=True)
            free = (await asyncio.to_thread(shutil.disk_usage, self._root)).free
            if free < wheel.size_bytes * _SPACE_FACTOR:
                return self._fail("not_enough_space")

            download = self._root / f"cudnn-{self._release.version}.whl.partial"
            self._status = LegacyCudnnStatus(
                version=self._release.version, state="downloading", bytes_total=wheel.size_bytes
            )
            try:
                digest = await self._download(client, wheel, download)
            except (httpx.HTTPError, OSError) as exc:
                log.warning("Legacy cuDNN download failed", version=self._release.version, error=str(exc))
                await asyncio.to_thread(download.unlink, missing_ok=True)
                return self._fail("download_failed")
            if digest != wheel.sha256:
                log.warning("Legacy cuDNN download did not match its checksum", version=self._release.version)
                await asyncio.to_thread(download.unlink, missing_ok=True)
                return self._fail("checksum_mismatch")

            self._status.state = "installing"
            try:
                await asyncio.to_thread(self._unpack, download, wheel.sha256)
            except (OSError, zipfile.BadZipFile, ValueError) as exc:
                log.warning("Legacy cuDNN could not be unpacked", version=self._release.version, error=str(exc))
                return self._fail("unpack_failed")
            finally:
                await asyncio.to_thread(download.unlink, missing_ok=True)
            self._status = LegacyCudnnStatus(version=self._release.version, state="ready")
            log.info("Legacy cuDNN installed", version=self._release.version, directory=str(self.library_dir))
            return self.library_dir

    def _fail(self, error: InstallError) -> None:
        self._status = LegacyCudnnStatus(version=self._release.version, state="failed", error=error)
        return None

    async def _download(self, client: httpx.AsyncClient, wheel: CudnnWheel, target: Path) -> str:
        digest = hashlib.sha256()
        async with client.stream("GET", wheel.url, follow_redirects=True) as response:
            response.raise_for_status()
            async with aiofiles.open(target, "wb") as handle:
                async for chunk in response.aiter_bytes(_CHUNK_BYTES):
                    digest.update(chunk)
                    await handle.write(chunk)
                    self._status.bytes_done += len(chunk)
        return digest.hexdigest()

    def _unpack(self, download: Path, sha256: str) -> None:
        staging = self._root / f"cudnn-{self._release.version}.unpacking"
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True)
        written: list[str] = []
        with zipfile.ZipFile(download) as archive:
            for member in archive.infolist():
                name = member.filename
                if member.is_dir() or not name.startswith(_WHEEL_LIBRARY_PREFIX):
                    continue
                # Only a library sitting directly in the package's lib folder: the archive never
                # chooses a path outside the staging folder.
                filename = name[len(_WHEEL_LIBRARY_PREFIX) :]
                if "/" in filename or not filename.startswith("libcudnn"):
                    continue
                with archive.open(member) as source, (staging / filename).open("wb") as sink:
                    shutil.copyfileobj(source, sink, _CHUNK_BYTES)
                written.append(filename)
        if "libcudnn.so.9" not in written:
            shutil.rmtree(staging, ignore_errors=True)
            raise ValueError("download held no cuDNN libraries")
        (staging / _MARKER).write_text(
            json.dumps({"version": self._release.version, "sha256": sha256, "files": sorted(written)}),
            encoding="utf-8",
        )
        shutil.rmtree(self.library_dir, ignore_errors=True)
        staging.rename(self.library_dir)


legacy_cudnn = LegacyCudnnInstaller(Path(os.getenv("DATA_DIR", "/data")) / "runtime")

# A dropped connection is tried again; a full disk or a bad checksum is not, as retrying cannot help.
_RETRY_DELAYS_SECONDS = (60, 300)
_HTTP_TIMEOUT = httpx.Timeout(60.0, connect=15.0)


async def fetch_for_this_card_if_needed() -> None:
    """At start, on a card the bundled cuDNN cannot serve, fetch the one it needs and put CUDA to use."""
    from app.services.inference import runtimes
    from app.utils import cuda_runtime

    if runtimes.ort is None or legacy_cudnn.installed_dir() is not None:
        return
    if await asyncio.to_thread(cuda_runtime.host_cudnn_choice, runtimes.ort) != "legacy":
        return
    log.info("This NVIDIA card needs an older cuDNN; fetching it", version=LEGACY_CUDNN.version)
    installed = None
    async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
        for delay in (0, *_RETRY_DELAYS_SECONDS):
            if delay:
                await asyncio.sleep(delay)
            installed = await legacy_cudnn.install(client)
            if installed is not None or legacy_cudnn.status().error != "download_failed":
                break
    if installed is None:
        return
    from app.services.classifier_service import get_classifier

    classifier = get_classifier()
    await asyncio.to_thread(classifier._refresh_accel_caps, force=True)
    await classifier.reload_bird_model()
