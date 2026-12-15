"""Runtime index of shipped model output labels to canonical IOC binomial taxa (#1289).

`backend/app/assets/model_output_mappings.json` maps known classifier outputs
(including common-name labels with dropped apostrophes such as "Krupers nuthatch"
or "Audouins gull") directly to their IOC World Bird List binomial scientific name.

Read-only and fail-soft: a missing or unreadable asset degrades to an empty index
so naming falls through unchanged.
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping, Optional

import structlog

from app.services.model_taxon_map import normalize_common_name, scientific_name_from_label
from app.utils.species_aliases import looks_like_scientific_name

log = structlog.get_logger()

DEFAULT_MAPPINGS_PATH = Path(__file__).resolve().parent.parent / "assets" / "model_output_mappings.json"

_IOC_PROVIDER = "ioc-world-bird-list"
_BINOMIAL = re.compile(r"^(?P<genus>[A-Z][a-z]+)\s+(?P<epithet>×?[a-z][a-z-]+)$")


@dataclass(frozen=True)
class _MappedOutput:
    taxon: str
    source_label: str


@dataclass(frozen=True)
class _MappingTables:
    by_model_output: Mapping[tuple[str, int], _MappedOutput]
    by_labels_output: Mapping[tuple[str, int], _MappedOutput]
    by_exact_label: Mapping[str, str]
    by_normalized_common_name: Mapping[str, str]


_EMPTY_TABLES = _MappingTables(
    by_model_output=MappingProxyType({}),
    by_labels_output=MappingProxyType({}),
    by_exact_label=MappingProxyType({}),
    by_normalized_common_name=MappingProxyType({}),
)


def _is_ioc_binomial_output(output: object) -> tuple[int, str, str] | None:
    if not isinstance(output, dict):
        return None
    if output.get("kind") != "species" or output.get("provider") != _IOC_PROVIDER:
        return None
    index = output.get("index")
    if type(index) is not int or index < 0:
        return None
    label = str(output.get("label") or "").strip()
    taxon = str(output.get("taxon") or "").strip()
    if not label or not taxon or not _BINOMIAL.match(taxon):
        return None
    return index, label, taxon


def _record_unambiguous(target: dict[str, Optional[str]], key: str, taxon: str) -> None:
    if not key:
        return
    if key not in target:
        target[key] = taxon
    elif target[key] != taxon:
        target[key] = None


def build_mapping_index(payload: Mapping[str, Any]) -> _MappingTables:
    """Build immutable lookup tables from a decoded model_output_mappings payload."""
    if not isinstance(payload, Mapping):
        return _EMPTY_TABLES

    raw_label_files = payload.get("label_files")
    if not isinstance(raw_label_files, Mapping):
        return _EMPTY_TABLES

    by_labels_output: dict[tuple[str, int], _MappedOutput] = {}
    exact_candidates: dict[str, Optional[str]] = {}
    norm_candidates: dict[str, Optional[str]] = {}
    outputs_by_labels_sha: dict[str, dict[int, _MappedOutput]] = {}

    for raw_sha, raw_file in raw_label_files.items():
        if not isinstance(raw_sha, str) or not isinstance(raw_file, Mapping):
            continue
        labels_sha = raw_sha.strip().lower()
        if not labels_sha:
            continue
        label_format = str(raw_file.get("label_format") or "").strip()
        raw_outputs = raw_file.get("outputs")
        if not isinstance(raw_outputs, list):
            continue
        file_entries: dict[int, _MappedOutput] = {}
        for output in raw_outputs:
            parsed = _is_ioc_binomial_output(output)
            if parsed is None:
                continue
            index, label, taxon = parsed
            entry = _MappedOutput(taxon=taxon, source_label=label)
            by_labels_output[(labels_sha, index)] = entry
            file_entries[index] = entry
            _record_unambiguous(exact_candidates, label.casefold(), taxon)
            if label_format == "common_name":
                _record_unambiguous(norm_candidates, normalize_common_name(label), taxon)
        if file_entries:
            outputs_by_labels_sha[labels_sha] = file_entries

    by_model_output: dict[tuple[str, int], _MappedOutput] = {}
    raw_artifacts = payload.get("artifacts")
    if isinstance(raw_artifacts, list):
        for artifact in raw_artifacts:
            if not isinstance(artifact, Mapping):
                continue
            model_sha = str(artifact.get("model_sha256") or "").strip().lower()
            labels_sha = str(artifact.get("labels_sha256") or "").strip().lower()
            if not model_sha or not labels_sha:
                continue
            file_entries = outputs_by_labels_sha.get(labels_sha)
            if not file_entries:
                continue
            for index, entry in file_entries.items():
                by_model_output[(model_sha, index)] = entry

    return _MappingTables(
        by_model_output=MappingProxyType(by_model_output),
        by_labels_output=MappingProxyType(by_labels_output),
        by_exact_label=MappingProxyType({k: v for k, v in exact_candidates.items() if v is not None}),
        by_normalized_common_name=MappingProxyType({k: v for k, v in norm_candidates.items() if v is not None}),
    )


def _label_matches_output(label: Optional[str], source_label: str) -> bool:
    if not isinstance(label, str) or not label.strip():
        return True
    cleaned = label.strip()
    if cleaned.casefold() == source_label.casefold():
        return True
    return normalize_common_name(cleaned) == normalize_common_name(source_label)


def _states_explicit_scientific_name(label: str) -> bool:
    if scientific_name_from_label(label) is not None:
        return True
    cleaned = label.strip()
    if cleaned.endswith(")") and "(" in cleaned:
        left, _, rest = cleaned.partition("(")
        if left.strip() and ")" not in left:
            right = rest[:-1].strip()
            if right and looks_like_scientific_name(right):
                return True
    return False


class ModelOutputMappingIndex:
    """Lazy, thread-safe reader for shipped model output to binomial taxon mappings."""

    def __init__(
        self,
        path: Path = DEFAULT_MAPPINGS_PATH,
        *,
        tables: Optional[_MappingTables] = None,
    ) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()
        self._tables: Optional[_MappingTables] = tables
        self._disabled = False

    @property
    def loaded(self) -> bool:
        return self._tables is not None or self._disabled

    def warmup(self) -> None:
        """Load the mapping index (intended to be called off the event loop)."""
        self._ensure_loaded()

    def _ensure_loaded(self) -> _MappingTables:
        if self._tables is not None:
            return self._tables
        if self._disabled:
            return _EMPTY_TABLES
        with self._lock:
            if self._tables is not None:
                return self._tables
            if self._disabled:
                return _EMPTY_TABLES
            if not self._path.is_file():
                log.info("Model output mappings not bundled; using label text directly", path=str(self._path))
                self._disabled = True
                return _EMPTY_TABLES
            try:
                payload = json.loads(self._path.read_text(encoding="utf-8"))
                self._tables = build_mapping_index(payload)
            except (OSError, ValueError, TypeError) as error:
                log.warning("Model output mappings unreadable; using label text directly", error=str(error))
                self._disabled = True
                return _EMPTY_TABLES
            return self._tables

    def resolve_taxon(
        self,
        label: Optional[str],
        *,
        model_sha256: Optional[str] = None,
        labels_sha256: Optional[str] = None,
        output_index: Optional[int] = None,
    ) -> Optional[str]:
        """Resolve a known model output or label to its unambiguous IOC binomial scientific name."""
        tables = self._ensure_loaded()
        text = label.strip() if isinstance(label, str) else ""

        if type(output_index) is int and output_index >= 0:
            if isinstance(model_sha256, str) and model_sha256.strip():
                entry = tables.by_model_output.get((model_sha256.strip().lower(), output_index))
                if entry is not None and _label_matches_output(text or None, entry.source_label):
                    return entry.taxon
            if isinstance(labels_sha256, str) and labels_sha256.strip():
                entry = tables.by_labels_output.get((labels_sha256.strip().lower(), output_index))
                if entry is not None and _label_matches_output(text or None, entry.source_label):
                    return entry.taxon

        if not text:
            return None

        exact = tables.by_exact_label.get(text.casefold())
        if exact is not None:
            return exact

        if _states_explicit_scientific_name(text):
            return None

        return tables.by_normalized_common_name.get(normalize_common_name(text))


model_output_mapping = ModelOutputMappingIndex()
