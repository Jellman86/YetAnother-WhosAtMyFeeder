"""Cross-sweep sidecar cache: unchanged .meta.json files are not read again."""

import os
import time
from unittest.mock import patch

import pytest

from app.services import media_cache as cache_module
from app.services import media_storage_service as storage_module
from app.services.media_storage_service import META_CACHE_YIELD_EVERY, MediaStorageService


@pytest.fixture
def cache_dirs(tmp_path, monkeypatch):
    snapshots = tmp_path / "snapshots"
    clips = tmp_path / "clips"
    previews = tmp_path / "previews"
    for directory in (snapshots, clips, previews):
        directory.mkdir()
    monkeypatch.setattr(cache_module, "SNAPSHOTS_DIR", snapshots)
    monkeypatch.setattr(cache_module, "CLIPS_DIR", clips)
    monkeypatch.setattr(cache_module, "PREVIEWS_DIR", previews)
    MediaStorageService._meta_event_id_cache.clear()
    yield snapshots, clips, previews
    MediaStorageService._meta_event_id_cache.clear()


def test_a_repeat_sweep_does_not_reread_an_unchanged_sidecar(cache_dirs):
    snapshots, _, _ = cache_dirs
    (snapshots / "variant_file.jpg").write_bytes(b"photo")
    meta = snapshots / "variant_file.jpg.meta.json"
    meta.write_text('{"event_id": "evt-meta"}', encoding="utf-8")
    reads: list[str] = []
    real = cache_module.cache_file_event_id

    def counting(path):
        reads.append(path.name)
        return real(path)

    with patch.object(cache_module, "cache_file_event_id", counting):
        first_sizes, first_files = MediaStorageService._inventory()
        second_sizes, _second_files = MediaStorageService._inventory()

    assert reads == ["variant_file.jpg.meta.json"]
    assert first_sizes == second_sizes
    assert set(first_sizes) == {"evt-meta"}
    assert len(first_files["evt-meta"]) == 2


def test_a_changed_sidecar_is_reread_and_a_removed_one_is_forgotten(cache_dirs):
    snapshots, _, _ = cache_dirs
    photo = snapshots / "variant_file.jpg"
    photo.write_bytes(b"photo")
    meta = snapshots / "variant_file.jpg.meta.json"
    meta.write_text('{"event_id": "evt-meta"}', encoding="utf-8")
    MediaStorageService._inventory()

    meta.write_text('{"event_id": "evt-renamed"}', encoding="utf-8")
    bumped = time.time() + 5
    # Same-length replacements can share a size. The mtime has to move too.
    os.utime(meta, (bumped, bumped))

    sizes, _files = MediaStorageService._inventory()
    assert set(sizes) == {"evt-renamed"}

    meta.unlink()
    sizes, files = MediaStorageService._inventory()
    assert set(sizes) == {"variant_file"}
    assert files["variant_file"] == [photo]
    assert MediaStorageService._meta_event_id_cache == {}


def test_a_long_scan_yields_briefly(cache_dirs, monkeypatch):
    snapshots, _, _ = cache_dirs
    (snapshots / "evt-1.jpg").write_bytes(b"a")
    (snapshots / "evt-2.jpg").write_bytes(b"b")
    slept: list[float] = []
    monkeypatch.setattr(storage_module, "META_CACHE_YIELD_EVERY", 1)
    monkeypatch.setattr(storage_module.time, "sleep", slept.append)

    MediaStorageService._inventory()

    assert slept
    assert all(pause == storage_module.META_CACHE_YIELD_SECONDS for pause in slept)
    assert META_CACHE_YIELD_EVERY == 5000
