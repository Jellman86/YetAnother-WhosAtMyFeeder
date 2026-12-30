"""Extract higher-rank lineages for non-bird species from the pinned Catalogue of Life.

The 7,865 resolved non-bird model classes in `col_nonbird_concepts.json` and the
non-bird animal classes used by Garden SpeciesNet all belong to accepted
Catalogue of Life taxa. This reads the exact SHA-256 pinned COL26.7 ColDP export
(admitted through the Phase 0 provenance gate) and writes
`backend/app/assets/col_nonbird_lineages.json`: every ancestor from each species
or animal class up to its kingdom, with intermediate ranks kept intact and
missing ranks never invented.

Usage:
    python scripts/build_col_nonbird_lineages.py --col /path/to/col26.7-coldp.zip
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
import zipfile
from collections import deque
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.services.species_provenance import (  # noqa: E402
    SourceProvenanceError,
    load_source_manifest,
    require_build_source,
)

SOURCE_NAME = "catalogue-of-life"
DEFAULT_CONCEPTS = _BACKEND_DIR / "app" / "assets" / "col_nonbird_concepts.json"
DEFAULT_OUTPUT = _BACKEND_DIR / "app" / "assets" / "col_nonbird_lineages.json"

#: Every class the Garden animal model emits, so Garden animals always join COL's
#: Animalia -> Phylum -> Class trunk even for species outside the 10k bird models.
GARDEN_ANIMAL_CLASSES: tuple[str, ...] = (
    "Amphibia",
    "Arachnida",
    "Aves",
    "Diplopoda",
    "Gastropoda",
    "Insecta",
    "Malacostraca",
    "Mammalia",
    "Reptilia",
)

_EXPECTED_COLUMNS = ("col:ID", "col:parentID", "col:status", "col:rank", "col:scientificName")
_ACCEPTED_STATUSES = frozenset({"accepted", "provisionally accepted"})
_INFRA_RANKS = frozenset({"species", "subspecies", "variety", "form", "cultivar", "strain"})
_MAX_DEPTH = 40


def _open_name_usage(archive: zipfile.ZipFile) -> io.TextIOWrapper:
    text = io.TextIOWrapper(archive.open("NameUsage.tsv"), encoding="utf-8")
    header = tuple(text.readline().rstrip("\n").split("\t")[: len(_EXPECTED_COLUMNS)])
    if header != _EXPECTED_COLUMNS:
        raise SystemExit(
            f"NameUsage.tsv columns changed: expected {_EXPECTED_COLUMNS} first, found {header};"
            " update the parser against the new export layout"
        )
    return text


def _scan_col_nodes(
    col_zip: Path,
    target_species_ids: set[str],
    extra_class_names: set[str],
) -> tuple[dict[str, tuple[str, str, str, str]], dict[str, list[str]]]:
    """Read target species rows and accepted higher-rank rows from the pinned ColDP export."""
    nodes: dict[str, tuple[str, str, str, str]] = {}
    class_candidates: dict[str, list[str]] = {}
    with zipfile.ZipFile(col_zip) as archive, _open_name_usage(archive) as text:
        for line in text:
            cols = line.rstrip("\n").split("\t")
            if len(cols) < len(_EXPECTED_COLUMNS):
                if line.strip():
                    raise SystemExit(f"Truncated NameUsage.tsv row: {line!r}")
                continue
            col_id, parent_id, status, rank, scientific = cols[0], cols[1], cols[2], cols[3], cols[4]
            authorship = cols[5].strip() if len(cols) > 5 else ""
            if col_id in target_species_ids:
                nodes[col_id] = (parent_id, rank, scientific, authorship)
            elif status in _ACCEPTED_STATUSES and rank not in _INFRA_RANKS:
                nodes[col_id] = (parent_id, rank, scientific, authorship)
                if rank == "class" and scientific in extra_class_names:
                    class_candidates.setdefault(scientific, []).append(col_id)
    return nodes, class_candidates


def _kingdom_of(col_id: str, nodes: dict[str, tuple[str, str, str, str]]) -> str | None:
    current: str | None = col_id
    walked: set[str] = set()
    while current and current not in walked and len(walked) < _MAX_DEPTH:
        walked.add(current)
        entry = nodes.get(current)
        if entry is None:
            return None
        parent_id, rank, scientific, _authorship = entry
        if rank == "kingdom":
            return scientific
        current = parent_id or None
    return None


def _topological_sort(higher: dict[str, dict[str, object]]) -> list[dict[str, object]]:
    """Order higher taxa from kingdoms down, tie-breaking deterministically by col_id."""
    children: dict[str | None, list[str]] = {}
    for col_id, entry in higher.items():
        parent_id = entry["parent_col_id"]
        assert parent_id is None or isinstance(parent_id, str)
        children.setdefault(parent_id if parent_id in higher else None, []).append(col_id)
    for bucket in children.values():
        bucket.sort()

    ordered: list[dict[str, object]] = []
    queue: deque[str] = deque(children.get(None, []))
    visited: set[str] = set()
    while queue:
        col_id = queue.popleft()
        if col_id in visited:
            continue
        visited.add(col_id)
        ordered.append(higher[col_id])
        queue.extend(children.get(col_id, []))

    for col_id in sorted(set(higher) - visited):
        ordered.append(higher[col_id])
    return ordered


def build(
    col_zip: Path,
    concepts_path: Path,
    output_path: Path,
    *,
    manifest_path: Path | None = None,
    extra_class_names: tuple[str, ...] = GARDEN_ANIMAL_CLASSES,
) -> dict[str, object]:
    export_digest = hashlib.sha256(col_zip.read_bytes()).hexdigest()
    try:
        source = require_build_source(load_source_manifest(manifest_path), SOURCE_NAME, content_sha256=export_digest)
    except SourceProvenanceError as error:
        raise SystemExit(f"Provenance gate refused the build: {error}") from error

    concepts_payload = json.loads(concepts_path.read_text(encoding="utf-8"))
    target_species_ids = {
        str(entry["accepted_col_id"])
        for entry in concepts_payload.get("concepts") or []
        if entry.get("accepted_col_id")
    }
    if not target_species_ids:
        raise SystemExit(f"No accepted COL concepts found in {concepts_path}")

    nodes, class_candidates = _scan_col_nodes(col_zip, target_species_ids, set(extra_class_names))

    extra_class_ids: set[str] = set()
    for class_name in sorted(extra_class_names):
        candidates = [
            col_id for col_id in class_candidates.get(class_name, []) if _kingdom_of(col_id, nodes) == "Animalia"
        ]
        if len(candidates) != 1:
            raise SystemExit(f"Expected one Animalia class concept for {class_name} in COL export, found {candidates}")
        extra_class_ids.add(candidates[0])

    higher: dict[str, dict[str, object]] = {}
    species_parents: dict[str, str] = {}
    missing_parents = 0

    def walk_up(start_id: str, *, include_start: bool) -> None:
        nonlocal missing_parents
        current: str | None = start_id
        walked: set[str] = set()
        while current and current not in walked and len(walked) < _MAX_DEPTH:
            walked.add(current)
            entry = nodes.get(current)
            if entry is None:
                missing_parents += 1
                return
            parent_id, rank, scientific, authorship = entry
            if include_start or current != start_id:
                parent_recorded = None if rank == "kingdom" else (parent_id or None)
                if parent_recorded is not None and parent_recorded not in nodes:
                    missing_parents += 1
                    parent_recorded = None
                record: dict[str, object] = {
                    "col_id": current,
                    "parent_col_id": parent_recorded,
                    "rank": rank,
                    "scientific_name": scientific,
                }
                if authorship:
                    record["authorship"] = authorship
                higher[current] = record
            if rank == "kingdom":
                return
            if not parent_id:
                return
            current = parent_id

    for species_col_id in sorted(target_species_ids):
        entry = nodes.get(species_col_id)
        if entry is None or not entry[0] or entry[0] not in nodes:
            missing_parents += 1
            continue
        species_parents[species_col_id] = entry[0]
        walk_up(species_col_id, include_start=False)

    for class_col_id in sorted(extra_class_ids):
        walk_up(class_col_id, include_start=True)

    ordered_taxa = _topological_sort(higher)
    payload: dict[str, object] = {
        "schema_version": 1,
        "source": {
            "id": source.id,
            "version": source.version,
            "doi": "10.48580/dgyhw",
            "export_sha256": export_digest,
            "licence": source.licence,
            "citation": source.citation,
        },
        "counts": {
            "higher_taxa": len(ordered_taxa),
            "species_linked": len(species_parents),
            "missing_parents": missing_parents,
        },
        "taxa": ordered_taxa,
        "species_parents": dict(sorted(species_parents.items())),
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--col", required=True, type=Path, help="Pinned COL ColDP export zip")
    parser.add_argument("--concepts", type=Path, default=DEFAULT_CONCEPTS)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    payload = build(args.col, args.concepts, args.output)
    counts = payload["counts"]
    assert isinstance(counts, dict)
    print(
        f"Wrote {args.output}: {counts['higher_taxa']} higher taxa, "
        f"{counts['species_linked']} species linked, {counts['missing_parents']} missing parents"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
