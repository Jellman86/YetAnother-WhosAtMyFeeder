"""Report the species catalogue's state, coverage, and activation readiness.

Phase 2/5 diagnostics and enforcement for the versioned species catalogue:
which release is active, how many species it holds, and how each registered
model artifact stands on two separate axes:

- **Structural integrity** (`activation_check`): whether a supported registry
  model checksum is registered as a non-`local:` artifact, carries a complete
  contiguous `0..output_width-1` output set with non-empty source labels,
  matches its published `labels_sha256` digest, and matches the runtime
  output tensor width when supplied. This check is enforced (fails closed) at
  model activation and load for supported registry models.
- **Taxonomic coverage** (`mapped_outputs`, `declared_non_species`,
  `unresolved_outputs`, `taxonomy_complete`): how many outputs resolve to a
  canonical species identity or an explicitly declared non-species class
  (`background`, `hybrid`, `aggregate`, or an explicitly declared `Unknown` /
  `Unidentified` model class) versus remaining honestly unresolved gaps. Gaps
  stay visible on Health diagnostics without blocking structurally valid models.

Read-only and fail-soft on status reads: a missing or unreadable catalogue
reports itself as unavailable and never raises into a health check.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Optional

import structlog

from app.services.catalogue_labels import registry_classifier_entry_for_sha256
from app.services.species_catalog_compatibility import LOCAL_REGISTRY_PREFIX
from app.services.species_catalog_migrations import default_catalog_path

log = structlog.get_logger()

#: Model classes explicitly named as unknown/unidentified in the model's own
#: output vocabulary (for example EU idx 638, IL idx 502, Arabian idx 664).
#: These are declared non-species outputs, not unresolved species taxonomy gaps.
DECLARED_UNKNOWN_LABELS = frozenset({"unknown", "unidentified"})
_DECLARED_NON_SPECIES_KINDS = frozenset({"background", "hybrid", "aggregate"})


def is_declared_non_species(class_kind: str, source_label: Optional[str]) -> bool:
    """Whether an output row is an explicitly declared non-species class."""
    kind = str(class_kind or "").strip().lower()
    if kind in _DECLARED_NON_SPECIES_KINDS:
        return True
    if kind == "unknown":
        return str(source_label or "").strip().casefold() in DECLARED_UNKNOWN_LABELS
    return False


def _sqlite_change_counter(path: Path) -> Optional[int]:
    """Read SQLite's 4-byte file change counter so same-size updates bust the cache."""
    try:
        with open(path, "rb") as handle:
            header = handle.read(28)
    except OSError:
        return None
    if len(header) < 28 or not header.startswith(b"SQLite format 3\x00"):
        return None
    return int.from_bytes(header[24:28], "big")


def _manifest_sources(source_manifest: object) -> list[dict[str, Any]]:
    """Pinned sources from a release's manifest, defensively.

    Carries the citation and licence as well as the version, because the
    catalogue redistributes work under CC BY terms and an owner cannot
    attribute what they are never shown. Every field is optional: the column
    is free text copied from bundles, and anything that is not the expected
    object shape yields an empty list rather than an exception on the health
    path.
    """
    try:
        payload = json.loads(str(source_manifest or ""))
    except ValueError:
        return []
    if not isinstance(payload, dict):
        return []
    sources = payload.get("sources")
    if not isinstance(sources, list):
        return []
    return [
        {
            "id": source.get("id"),
            "version": source.get("version"),
            "licence": source.get("licence"),
            "citation": source.get("citation"),
            "url": source.get("url"),
        }
        for source in sources
        if isinstance(source, dict)
    ]


_UNAVAILABLE_STATUS: dict[str, Any] = {
    "available": False,
    "species_count": 0,
    "active_release": None,
    "artifacts": [],
}


def _evaluate_artifact_rows(
    *,
    checksum: str,
    registry_id: str,
    output_width: int,
    mapping_set_sha256: Optional[str],
    rows: list[sqlite3.Row],
    tensor_width: Optional[int] = None,
    expected_mapping_set_sha256: Optional[str] = None,
) -> dict[str, Any]:
    locally_derived = str(registry_id or "").startswith(LOCAL_REGISTRY_PREFIX)
    is_garden_artifact = str(registry_id or "").startswith("garden/")
    rows_present = len(rows)

    species_outputs = 0
    declared_non_species = 0
    contiguous = output_width > 0 and rows_present == output_width
    labels: list[str] = []

    for expected_index, row in enumerate(rows):
        index = int(row["output_index"])
        class_kind = str(row["class_kind"] or "")
        species_id = row["species_id"]
        label = str(row["source_label"] or "").strip()

        if index != expected_index:
            contiguous = False
        if class_kind == "species" and species_id is None:
            contiguous = False
        if not label:
            # Earlier releases stored SpeciesNet's four blank common names verbatim as empty
            # source_labels on already-mapped species rows. Keep those ready while still failing
            # blank labels on unmapped rows or non-garden classifiers.
            if not (is_garden_artifact and class_kind == "species" and species_id is not None):
                contiguous = False
        else:
            labels.append(label)

        if class_kind == "species" and species_id is not None:
            species_outputs += 1
        elif is_declared_non_species(class_kind, label):
            declared_non_species += 1

    mapped_outputs = species_outputs + declared_non_species
    unresolved_outputs = max(0, output_width - mapped_outputs)
    taxonomy_complete = contiguous and unresolved_outputs == 0
    actual_labels_sha256 = (
        hashlib.sha256(("\n".join(labels) + "\n").encode("utf-8")).hexdigest() if contiguous else None
    )

    verdict = "ready"
    if locally_derived:
        verdict = "unregistered"
    elif not contiguous:
        verdict = "incomplete_rows"
    else:
        entry = registry_classifier_entry_for_sha256(checksum)
        expected_labels_sha256 = str(entry.get("labels_sha256") or "").strip().lower() if entry else ""
        if expected_labels_sha256 and actual_labels_sha256 != expected_labels_sha256:
            verdict = "checksum_mismatch"
        elif (
            expected_mapping_set_sha256
            and str(mapping_set_sha256 or "").strip().lower() != str(expected_mapping_set_sha256).strip().lower()
        ):
            verdict = "checksum_mismatch"
        elif tensor_width is not None and int(tensor_width) != output_width:
            verdict = "width_mismatch"

    result: dict[str, Any] = {
        "verdict": verdict,
        "model_sha256": checksum,
        "registry_id": registry_id,
        "output_width": output_width,
        "rows_present": rows_present,
        "mapped_outputs": mapped_outputs,
        "declared_non_species": declared_non_species,
        "unresolved_outputs": unresolved_outputs,
        "structural_ready": verdict == "ready",
        "taxonomy_complete": taxonomy_complete,
        "mapping_set_sha256": mapping_set_sha256,
        "labels_sha256": actual_labels_sha256,
    }
    if locally_derived:
        result["locally_derived"] = True
    if tensor_width is not None and verdict == "width_mismatch":
        result["tensor_width"] = int(tensor_width)
    return result


class SpeciesCatalogStatus:
    def __init__(self, path: Optional[Path] = None) -> None:
        self._path = path
        # The status answer changes only when a release is imported, rolled back,
        # or the file is replaced, while the health surface polls it every few
        # seconds; cache it keyed on the file's identity and SQLite change counter.
        self._lock = threading.Lock()
        self._cache_key: Optional[tuple[int, int, Optional[int]]] = None
        self._cache_value: Optional[dict[str, Any]] = None

    def _resolved_path(self) -> Path:
        return Path(self._path or default_catalog_path())

    def invalidate(self) -> None:
        """Drop the cached status snapshot after an explicit catalogue write."""
        with self._lock:
            self._cache_key = None
            self._cache_value = None

    def _connect(self) -> Optional[sqlite3.Connection]:
        path = self._resolved_path()
        if not path.is_file():
            return None
        try:
            connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
            connection.row_factory = sqlite3.Row
            connection.execute("SELECT 1 FROM catalogue_releases LIMIT 1").fetchone()
        except sqlite3.Error as error:
            log.warning("Species catalogue unreadable for status", path=str(path), error=str(error))
            return None
        return connection

    def status(self) -> dict[str, Any]:
        """The catalogue's active release, size, and per-artifact coverage.

        Cached on the file's (mtime, size, SQLite change counter): a poll pays
        one stat() plus a 28-byte header read until a write changes the file.
        """
        path = self._resolved_path()
        try:
            stat = path.stat()
            cache_key = (stat.st_mtime_ns, stat.st_size, _sqlite_change_counter(path))
        except OSError:
            return dict(_UNAVAILABLE_STATUS)

        with self._lock:
            if cache_key == self._cache_key and self._cache_value is not None:
                return dict(self._cache_value)
            value = self._compute_status()
            self._cache_key = cache_key
            self._cache_value = value
            return dict(value)

    def _compute_status(self) -> dict[str, Any]:
        connection = self._connect()
        if connection is None:
            return dict(_UNAVAILABLE_STATUS)
        try:
            release_columns = {row[1] for row in connection.execute("PRAGMA table_info(catalogue_releases)")}
            activated_column = "activated_at" if "activated_at" in release_columns else "NULL AS activated_at"
            release_row = connection.execute(
                f"SELECT id, source_manifest, generated_at, {activated_column}, content_sha256"
                " FROM catalogue_releases WHERE state = 'active'"
            ).fetchone()
            active_release: Optional[dict[str, Any]] = None
            if release_row:
                active_release = {
                    "id": int(release_row["id"]),
                    "generated_at": release_row["generated_at"],
                    "activated_at": release_row["activated_at"],
                    "content_sha256": release_row["content_sha256"],
                    "sources": _manifest_sources(release_row["source_manifest"]),
                }

            # Species, not every taxon: the catalogue also holds the genera, families and orders above them.
            species_count = connection.execute("SELECT COUNT(*) FROM species WHERE rank = 'species'").fetchone()[0]

            rows_by_artifact: dict[int, list[sqlite3.Row]] = {}
            for output_row in connection.execute(
                "SELECT model_artifact_id, output_index, class_kind, species_id, source_label"
                " FROM model_output_taxa ORDER BY model_artifact_id, output_index"
            ):
                rows_by_artifact.setdefault(int(output_row["model_artifact_id"]), []).append(output_row)

            artifacts: list[dict[str, Any]] = []
            for row in connection.execute(
                "SELECT id, registry_id, model_sha256, output_width, mapping_set_sha256"
                " FROM model_artifacts ORDER BY registry_id"
            ):
                artifact_id = int(row["id"])
                evaluation = _evaluate_artifact_rows(
                    checksum=str(row["model_sha256"] or "").strip().lower(),
                    registry_id=str(row["registry_id"] or ""),
                    output_width=int(row["output_width"] or 0),
                    mapping_set_sha256=row["mapping_set_sha256"],
                    rows=rows_by_artifact.get(artifact_id, []),
                )
                artifacts.append(
                    {
                        "registry_id": evaluation["registry_id"],
                        "model_sha256": row["model_sha256"],
                        "output_width": evaluation["output_width"],
                        "rows_present": evaluation["rows_present"],
                        "mapped_outputs": evaluation["mapped_outputs"],
                        "declared_non_species": evaluation["declared_non_species"],
                        "unresolved_outputs": evaluation["unresolved_outputs"],
                        "structural_ready": evaluation["structural_ready"],
                        "activation_verdict": evaluation["verdict"],
                        "taxonomy_complete": evaluation["taxonomy_complete"],
                        "complete": evaluation["taxonomy_complete"],
                    }
                )

            return {
                "available": True,
                "species_count": int(species_count),
                "active_release": active_release,
                "artifacts": artifacts,
            }
        except sqlite3.Error as error:
            log.warning("Species catalogue status query failed", error=str(error))
            return dict(_UNAVAILABLE_STATUS)
        finally:
            connection.close()

    def activation_check(
        self,
        model_sha256: str,
        tensor_width: Optional[int] = None,
        *,
        expected_mapping_set_sha256: Optional[str] = None,
    ) -> dict[str, Any]:
        """Verify structural catalogue readiness for a model checksum.

        Verdicts:
        - `ready`: registered non-`local:` artifact with complete contiguous
          `0..output_width-1` non-empty source labels, verified `labels_sha256`
          (for supported registry models), and matching `tensor_width` when given.
        - `unavailable`: catalogue missing or unreadable.
        - `unregistered`: checksum absent from `model_artifacts` or only present
          as a locally derived (`local:`) artifact.
        - `incomplete_rows`: missing/gappy indices, blank `source_label`, or
          non-positive output width.
        - `checksum_mismatch`: stored labels disagree with the registry's
          published `labels_sha256` (or `expected_mapping_set_sha256`).
        - `width_mismatch`: `tensor_width` differs from `output_width`.
        """
        checksum = str(model_sha256 or "").strip().lower()
        connection = self._connect()
        if connection is None:
            return {"verdict": "unavailable", "model_sha256": checksum, "structural_ready": False}
        try:
            row = connection.execute(
                "SELECT id, registry_id, output_width, mapping_set_sha256"
                " FROM model_artifacts WHERE LOWER(model_sha256) = ?",
                (checksum,),
            ).fetchone()
            if row is None:
                return {"verdict": "unregistered", "model_sha256": checksum, "structural_ready": False}

            output_rows = connection.execute(
                "SELECT output_index, class_kind, species_id, source_label"
                " FROM model_output_taxa WHERE model_artifact_id = ? ORDER BY output_index",
                (int(row["id"]),),
            ).fetchall()
        except sqlite3.Error as error:
            log.warning("Species catalogue activation check failed", error=str(error))
            return {"verdict": "unavailable", "model_sha256": checksum, "structural_ready": False}
        finally:
            connection.close()

        return _evaluate_artifact_rows(
            checksum=checksum,
            registry_id=str(row["registry_id"] or ""),
            output_width=int(row["output_width"] or 0),
            mapping_set_sha256=row["mapping_set_sha256"],
            rows=output_rows,
            tensor_width=tensor_width,
            expected_mapping_set_sha256=expected_mapping_set_sha256,
        )


species_catalog_status = SpeciesCatalogStatus()
