"""A model's labels, read from the catalogue rather than its label file.

`labels.txt` is verified when a model is downloaded and never again, and every
inference since has trusted whatever is on disk. The catalogue holds a row per
output index carrying the model's own label, compiled from checksum-verified ordered
build sources, so the labels can come from there instead.

Deliberately conservative. Labels are taken from the catalogue only when it
holds a complete, contiguous set matching the model's declared output width
and, for registered artifacts, the ordered-name source digest.
Anything short of that returns nothing and the caller keeps reading the file, so
a model the catalogue does not know behaves exactly as it does today.

The two failure modes this refuses are the ones that would be silent: a short
mapping would truncate a model's classes, and a gap in the indices would shift
every label after it onto the wrong class.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import threading
from pathlib import Path
from typing import Any, Optional

import structlog

from app.services.species_catalog_compatibility import LOCAL_REGISTRY_PREFIX

log = structlog.get_logger()


def registry_classifier_entry_for_sha256(model_sha256: Optional[str]) -> Optional[dict[str, Any]]:
    """Return the supported registry classifier entry matching `model_sha256`, if any.

    Crop detectors live in `REMOTE_REGISTRY` too, under `artifact_kind='crop_detector'`,
    and are never mapped in the species catalogue; only classifier artifacts match here.
    """
    checksum = str(model_sha256 or "").strip().lower()
    if not checksum:
        return None
    from app.services.model_manager import REMOTE_REGISTRY

    for model in REMOTE_REGISTRY:
        if not isinstance(model, dict):
            continue
        if str(model.get("artifact_kind") or "classifier").strip().lower() != "classifier":
            continue
        entries = [model, *(model.get("region_variants") or {}).values(), *(model.get("variants") or [])]
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            if str(entry.get("sha256") or "").strip().lower() == checksum:
                return entry
    return None


def is_registry_classifier_sha256(model_sha256: Optional[str]) -> bool:
    """Whether `model_sha256` belongs to a supported classifier in `REMOTE_REGISTRY`."""
    return registry_classifier_entry_for_sha256(model_sha256) is not None


def published_model_sha256(model_id: str, region: Optional[str] = None) -> Optional[str]:
    """The checksum the registry publishes for a model's weights.

    Mirrors `label_integrity.published_labels_sha256`: region variants carry no
    id of their own, hanging off a parent under `region_variants`, so the caller
    has to say which one it means.
    """
    from app.services.model_manager import REMOTE_REGISTRY

    wanted = str(model_id or "").strip()
    if not wanted:
        return None
    region_key = str(region or "").strip().lower() or None

    def checksum(entry: object) -> Optional[str]:
        if not isinstance(entry, dict):
            return None
        value = str(entry.get("sha256") or "").strip().lower()
        return value or None

    for spec in REMOTE_REGISTRY:
        if not isinstance(spec, dict):
            continue
        if str(spec.get("id") or "") == wanted:
            if region_key:
                return checksum((spec.get("region_variants") or {}).get(region_key))
            return checksum(spec)
        for variant in spec.get("variants", []) or []:
            if isinstance(variant, dict) and str(variant.get("id") or "") == wanted:
                return checksum(variant)
    return None


def _catalogue_labels_for_model_uncached(
    model_sha256: Optional[str],
    *,
    catalog_path: Optional[Path] = None,
) -> Optional[list[str]]:
    """Labels in output order, or None to fall back to the label file.

    Never raises: a catalogue that is absent, unreadable or incomplete simply
    yields nothing, and the caller reads the file as it always has.
    """
    checksum = str(model_sha256 or "").strip().lower()
    if not checksum:
        return None

    if catalog_path is None:
        from app.services.species_catalog_store import default_catalog_path

        catalog_path = default_catalog_path()

    resolved_path = Path(catalog_path)
    if not resolved_path.is_file():
        return None
    try:
        connection = sqlite3.connect(f"{resolved_path.resolve().as_uri()}?mode=ro", uri=True)
    except sqlite3.Error:
        return None

    try:
        artifact = connection.execute(
            "SELECT id, output_width, registry_id FROM model_artifacts WHERE LOWER(model_sha256) = ?",
            (checksum,),
        ).fetchone()
        if artifact is None:
            return None
        artifact_id, output_width = int(artifact[0]), int(artifact[1] or 0)
        if output_width <= 0:
            return None
        # A locally derived mapping was read out of this model's own
        # `labels.txt`. Serving it back as catalogue labels would launder the
        # file this path exists to stop trusting, and would report a
        # verification that never happened.
        if str(artifact[2] or "").startswith(LOCAL_REGISTRY_PREFIX):
            return None

        rows = connection.execute(
            "SELECT output_index, source_label FROM model_output_taxa"
            " WHERE model_artifact_id = ? ORDER BY output_index",
            (artifact_id,),
        ).fetchall()
    except sqlite3.Error as error:
        log.debug("Species catalogue unreadable for labels", error=str(error))
        return None
    finally:
        connection.close()

    if len(rows) != output_width:
        return None
    labels: list[str] = []
    for expected_index, (index, label) in enumerate(rows):
        if int(index) != expected_index:
            return None
        text = str(label or "").strip()
        if not text:
            return None
        labels.append(text)

    # Completeness alone cannot detect an edited name or a permutation. The
    # registry's original ordered-name digest also binds catalogue text to the
    # checkpoint, without trusting a downloaded sidecar or a separate label file.
    entry = registry_classifier_entry_for_sha256(checksum)
    if entry is not None:
        expected = str(entry.get("labels_sha256") or "").strip().lower()
        actual = hashlib.sha256(("\n".join(labels) + "\n").encode("utf-8")).hexdigest()
        if expected and actual != expected:
            log.warning("Species catalogue output names failed checksum verification", model_sha256=checksum)
            return None
    return labels


# Successful lookups are reused while the catalogue file is unchanged. Status checks
# and inference both call this on the hot path, and each call otherwise opens the
# catalogue and reads every label row. Only a result that passed the completeness,
# ordering and checksum checks is cached. A miss is never cached, so a later
# successful read is still served. Callers always receive a fresh copy of the list.
_LABEL_CACHE_LOCK = threading.Lock()
_LABEL_CACHE_MAX_ENTRIES = 32
_LABEL_CACHE: dict[tuple[str, str], tuple[tuple, tuple[str, ...]]] = {}


def _sqlite_change_counter(path: Path) -> Optional[int]:
    """SQLite's file change counter, which moves on every committed write.

    A same-size update can leave the file's size and, on some filesystems, its
    timestamp unchanged. The counter at byte 24 of the database header still
    increments, and reading those bytes is much cheaper than parsing every label.
    """
    try:
        with open(path, "rb") as handle:
            header = handle.read(28)
    except OSError:
        return None
    if len(header) < 28 or not header.startswith(b"SQLite format 3\x00"):
        return None
    return int.from_bytes(header[24:28], "big")


def _catalogue_file_signature(path: Path) -> Optional[tuple]:
    """Identity of the catalogue file contents, or None if it cannot be stat'ed.

    Includes the rollback-journal and WAL siblings so a write in progress never
    matches a committed catalogue, and the SQLite change counter so a committed
    rewrite is visible even when size and mtime stay put.
    """
    try:
        stat_result = os.stat(path)
    except OSError:
        return None
    parts: list = [
        stat_result.st_dev,
        stat_result.st_ino,
        stat_result.st_mtime_ns,
        getattr(stat_result, "st_ctime_ns", 0),
        stat_result.st_size,
        _sqlite_change_counter(path),
    ]
    for suffix in ("-journal", "-wal"):
        try:
            extra = os.stat(str(path) + suffix)
            parts.extend((extra.st_mtime_ns, extra.st_size))
        except OSError:
            parts.extend((None, None))
    return tuple(parts)


def catalogue_labels_for_model(
    model_sha256: Optional[str],
    *,
    catalog_path: Optional[Path] = None,
) -> Optional[list[str]]:
    """Labels in output order, or None to fall back to the label file.

    Same arguments, return values and failure behaviour as the uncached lookup.
    A cached list is reused only while the catalogue file's signature is unchanged,
    and only if that signature is the same after the read as it was before.
    """
    checksum = str(model_sha256 or "").strip().lower()
    if not checksum:
        return _catalogue_labels_for_model_uncached(model_sha256, catalog_path=catalog_path)

    path = catalog_path
    if path is None:
        try:
            from app.services.species_catalog_store import default_catalog_path

            path = default_catalog_path()
        except Exception:
            return _catalogue_labels_for_model_uncached(model_sha256, catalog_path=catalog_path)
    try:
        path = Path(path)
        key = (os.path.abspath(str(path)), checksum)
    except (TypeError, ValueError, OSError):
        return _catalogue_labels_for_model_uncached(model_sha256, catalog_path=catalog_path)

    before = _catalogue_file_signature(path)
    if before is not None:
        with _LABEL_CACHE_LOCK:
            cached = _LABEL_CACHE.get(key)
        if cached is not None and cached[0] == before:
            return list(cached[1])

    labels = _catalogue_labels_for_model_uncached(model_sha256, catalog_path=path)

    if labels is not None and before is not None:
        # Only cache if the catalogue did not change while it was being read.
        if _catalogue_file_signature(path) == before:
            with _LABEL_CACHE_LOCK:
                if key in _LABEL_CACHE:
                    _LABEL_CACHE.pop(key, None)
                elif len(_LABEL_CACHE) >= _LABEL_CACHE_MAX_ENTRIES:
                    oldest_key = next(iter(_LABEL_CACHE))
                    _LABEL_CACHE.pop(oldest_key, None)
                _LABEL_CACHE[key] = (before, tuple(labels))
    elif before is None:
        with _LABEL_CACHE_LOCK:
            _LABEL_CACHE.pop(key, None)
    return list(labels) if labels is not None else None
