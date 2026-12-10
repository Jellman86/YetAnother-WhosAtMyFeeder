"""The legacy cuDNN an older NVIDIA card needs is fetched once, verified and unpacked safely (#1242)."""

import hashlib
import io
import json
import shutil
import zipfile
from collections import namedtuple

import httpx
import pytest

from app.services import legacy_cudnn as legacy_cudnn_module
from app.services.inference.cudnn_choice import CudnnWheel, LegacyCudnn
from app.services.legacy_cudnn import LegacyCudnnInstaller

WHEEL_URL = (
    "https://files.pythonhosted.org/packages/test/nvidia_cudnn_cu12-9.10.2.21-py3-none-manylinux_2_27_x86_64.whl"
)


def _wheel_bytes(extra: dict[str, bytes] | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("nvidia/cudnn/lib/libcudnn.so.9", b"main")
        archive.writestr("nvidia/cudnn/lib/libcudnn_engines_precompiled.so.9", b"engines")
        archive.writestr("nvidia/cudnn/include/cudnn.h", b"header")
        for name, body in (extra or {}).items():
            archive.writestr(name, body)
    return buffer.getvalue()


def _installer(tmp_path, body: bytes, *, sha256: str | None = None):
    wheel = CudnnWheel(url=WHEEL_URL, sha256=sha256 or hashlib.sha256(body).hexdigest(), size_bytes=len(body))
    installer = LegacyCudnnInstaller(tmp_path / "runtime", LegacyCudnn(version="9.10.2.21", wheels={}), wheel=wheel)
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(200, content=body)

    return installer, httpx.AsyncClient(transport=httpx.MockTransport(handler)), requests


@pytest.mark.asyncio
async def test_a_verified_download_leaves_only_the_cudnn_libraries(tmp_path):
    installer, client, requests = _installer(tmp_path, _wheel_bytes())

    async with client:
        directory = await installer.install(client)

    assert directory == installer.library_dir
    assert sorted(path.name for path in directory.iterdir()) == [
        "installed.json",
        "libcudnn.so.9",
        "libcudnn_engines_precompiled.so.9",
    ]
    assert installer.installed_dir() == directory
    assert installer.status().state == "ready"
    assert requests == [WHEEL_URL]
    assert not list((tmp_path / "runtime").glob("*.partial"))


@pytest.mark.asyncio
async def test_a_download_that_fails_its_checksum_is_discarded(tmp_path):
    installer, client, _ = _installer(tmp_path, _wheel_bytes(), sha256="0" * 64)

    async with client:
        assert await installer.install(client) is None

    status = installer.status()
    assert (status.state, status.error) == ("failed", "checksum_mismatch")
    assert installer.installed_dir() is None
    assert list((tmp_path / "runtime").iterdir()) == []


@pytest.mark.asyncio
async def test_an_archive_cannot_write_outside_the_library_folder(tmp_path):
    body = _wheel_bytes(
        {
            "nvidia/cudnn/lib/../../../../escaped.so": b"x",
            "nvidia/cudnn/lib/nested/libcudnn_evil.so.9": b"x",
            "../libcudnn_outside.so.9": b"x",
        }
    )
    installer, client, _ = _installer(tmp_path, body)

    async with client:
        directory = await installer.install(client)

    assert sorted(path.name for path in directory.iterdir()) == [
        "installed.json",
        "libcudnn.so.9",
        "libcudnn_engines_precompiled.so.9",
    ]
    assert not (tmp_path / "escaped.so").exists()
    assert not list(tmp_path.rglob("libcudnn_outside.so.9"))


@pytest.mark.asyncio
async def test_not_enough_space_says_so_without_downloading(tmp_path, monkeypatch):
    installer, client, requests = _installer(tmp_path, _wheel_bytes())
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(legacy_cudnn_module.shutil, "disk_usage", lambda _path: usage(10, 9, 1))

    async with client:
        assert await installer.install(client) is None

    assert (installer.status().state, installer.status().error) == ("failed", "not_enough_space")
    assert requests == []


@pytest.mark.asyncio
async def test_a_finished_install_is_reused_without_another_download(tmp_path):
    body = _wheel_bytes()
    installer, client, requests = _installer(tmp_path, body)
    async with client:
        await installer.install(client)
        await installer.install(client)

    assert requests == [WHEEL_URL]


def test_an_install_of_another_pinned_download_is_not_trusted(tmp_path):
    body = _wheel_bytes()
    installer, _, _ = _installer(tmp_path, body)
    installer.library_dir.mkdir(parents=True)
    (installer.library_dir / "installed.json").write_text(json.dumps({"sha256": "f" * 64}))

    assert installer.installed_dir() is None
    assert installer.status().state == "missing"


@pytest.mark.asyncio
async def test_a_download_the_network_drops_is_reported_and_cleaned_up(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("unreachable", request=request)

    body = _wheel_bytes()
    installer, _, _ = _installer(tmp_path, body)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert await installer.install(client) is None

    assert (installer.status().state, installer.status().error) == ("failed", "download_failed")
    assert not list((tmp_path / "runtime").glob("*.partial"))
    shutil.rmtree(tmp_path / "runtime", ignore_errors=True)


class _Classifier:
    def __init__(self, events):
        self.events = events

    def _refresh_accel_caps(self, *, force=False):
        self.events.append(("refresh", force))

    async def reload_bird_model(self):
        self.events.append(("reload",))


def _start_hook(monkeypatch, *, choice, install_results):
    from types import SimpleNamespace

    from app.services import classifier_service
    from app.services.inference import runtimes
    from app.utils import cuda_runtime

    events: list[tuple] = []
    results = list(install_results)

    class _Installer:
        def installed_dir(self):
            return None

        async def install(self, client):
            events.append(("install",))
            return results.pop(0)

        def status(self):
            return SimpleNamespace(error="download_failed")

    monkeypatch.setattr(runtimes, "ort", SimpleNamespace(cuda_version="12.8"))
    monkeypatch.setattr(cuda_runtime, "host_cudnn_choice", lambda runtime: choice)
    monkeypatch.setattr(legacy_cudnn_module, "legacy_cudnn", _Installer())
    monkeypatch.setattr(legacy_cudnn_module, "_RETRY_DELAYS_SECONDS", (0, 0))
    monkeypatch.setattr(classifier_service, "get_classifier", lambda: _Classifier(events))
    return events


@pytest.mark.asyncio
async def test_an_older_card_fetches_its_cudnn_then_brings_cuda_into_use(monkeypatch, tmp_path):
    events = _start_hook(monkeypatch, choice="legacy", install_results=[tmp_path])

    await legacy_cudnn_module.fetch_for_this_card_if_needed()

    # Re-detected and reloaded, so the workers start on the GPU without a restart.
    assert events == [("install",), ("refresh", True), ("reload",)]


@pytest.mark.asyncio
async def test_a_dropped_download_is_tried_again_a_bounded_number_of_times(monkeypatch, tmp_path):
    events = _start_hook(monkeypatch, choice="legacy", install_results=[None, None, tmp_path])

    await legacy_cudnn_module.fetch_for_this_card_if_needed()

    assert events == [("install",), ("install",), ("install",), ("refresh", True), ("reload",)]


@pytest.mark.asyncio
async def test_a_card_the_bundled_cudnn_serves_fetches_nothing(monkeypatch):
    events = _start_hook(monkeypatch, choice="bundled", install_results=[])

    await legacy_cudnn_module.fetch_for_this_card_if_needed()

    assert events == []
