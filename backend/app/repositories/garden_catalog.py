"""Checksum-bound garden outputs and geofences live in the species catalogue.

These synchronous SQLite operations run only in worker threads/processes.
Existing catalogue names, parents, releases and owner overrides are never rewritten;
a bound taxon with no parent at all is given the one its pinned taxonomy records.
"""

import gzip
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any

from app.models.garden import GardenSpecies
from app.services.species_catalog_migrations import default_catalog_path
from app.services.species_provenance import load_source_manifest, require_build_source, SourceProvenanceError

PACKAGE_PATH = Path(__file__).parents[1] / "assets" / "garden_speciesnet_4.0.3.json.gz"


def read_shipped_package(path: Path = PACKAGE_PATH) -> tuple[bytes, str]:
    raw = gzip.decompress(path.read_bytes())
    checksum = hashlib.sha256(raw).hexdigest()
    try:
        source = require_build_source(load_source_manifest(), "google-speciesnet", content_sha256=checksum)
    except SourceProvenanceError as error:
        raise ValueError("Garden package failed its source checksum or licence gate") from error
    if source.version != "4.0.3":
        raise ValueError("Unsupported garden package version")
    return raw, checksum


def taxon_identity(value: dict[str, Any]) -> tuple[str, str] | None:
    ranks = value["ranks"]
    if value["name"] == "animal":
        return "Animalia", "kingdom"
    if not ranks[0] or ranks[0] == "no cv result":
        return None
    for index, rank in reversed(list(enumerate(("class", "order", "family", "genus", "species")))):
        if ranks[index]:
            scientific = f"{ranks[3].capitalize()} {ranks[4]}" if index == 4 else ranks[index].capitalize()
            return scientific, rank
    return None


def _root_kingdom(db: sqlite3.Connection, species_id: int) -> str | None:
    """Walk parent links to find a taxon's kingdom, or None when unparented."""
    current: int | None = species_id
    walked: set[int] = set()
    while current is not None and current not in walked and len(walked) < 40:
        walked.add(current)
        row = db.execute("SELECT rank, parent_species_id FROM species WHERE species_id=?", (current,)).fetchone()
        if row is None:
            return None
        if str(row[0]) == "kingdom":
            concept = db.execute(
                "SELECT scientific_name FROM species_concepts WHERE species_id=? LIMIT 1", (current,)
            ).fetchone()
            return str(concept[0]) if concept else None
        current = row[1]
    return None


def _animalia_candidates(db: sqlite3.Connection, known: list[tuple[int]]) -> list[tuple[int]]:
    """SpeciesNet covers animals only, so never bind an animal taxon to a Plantae or Fungi homonym."""
    filtered: list[tuple[int]] = []
    for (species_id,) in known:
        kingdom = _root_kingdom(db, int(species_id))
        if kingdom is None or kingdom.casefold() == "animalia":
            filtered.append((species_id,))
    return filtered


def _output_source_label(taxon: dict[str, Any], identity: tuple[str, str] | None) -> str:
    """Use the scientific name when SpeciesNet ships a species output with a blank common name."""
    raw = str(taxon.get("name") or "")
    if raw.strip():
        return raw
    return identity[0] if identity else ""


def _repair_blank_output_labels(db: sqlite3.Connection, package: dict[str, Any]) -> None:
    """Backfill blank SpeciesNet output labels stored by earlier releases without touching mappings."""
    repairs = [
        (index, identity[0])
        for index, taxon in enumerate(package["outputs"])
        if not str(taxon.get("name") or "").strip() and (identity := taxon_identity(taxon)) is not None
    ]
    if not repairs:
        return
    for model_hash in package["model_sha256"].values():
        row = db.execute("SELECT id FROM model_artifacts WHERE model_sha256=?", (model_hash,)).fetchone()
        if row is None:
            continue
        artifact_id = int(row[0])
        for index, fallback in repairs:
            db.execute(
                "UPDATE model_output_taxa SET source_label=?"
                " WHERE model_artifact_id=? AND output_index=? AND TRIM(source_label)=''",
                (fallback, artifact_id, index),
            )


def _link_missing_parents(db: sqlite3.Connection, package: dict[str, Any], bindings: dict[str, int | None]) -> None:
    """Give each bound taxon without a parent the nearest bound taxon above it in the package.

    Species another source added first (Catalogue of Life holds a few hundred animals with no
    higher ranks) would otherwise end their lineage at themselves.
    """
    taxa = {taxon["id"]: taxon for taxon in [*package["taxonomy"], *package["outputs"]]}
    by_key = {tuple(taxon["ranks"]): bindings.get(taxon["id"]) for taxon in taxa.values() if taxon_identity(taxon)}
    for taxon in taxa.values():
        species_id = bindings.get(taxon["id"])
        ranks = taxon["ranks"]
        if species_id is None or not any(ranks):
            continue
        depth = max(index for index, value in enumerate(ranks) if value)
        parent = next(
            (
                by_key[key]
                for size in range(depth, -1, -1)
                if (key := tuple(ranks[:size] + [""] * (5 - size))) in by_key and by_key[key] is not None
            ),
            None,
        )
        if parent is None or parent == species_id:
            continue
        db.execute(
            "UPDATE species SET parent_species_id=? WHERE species_id=? AND parent_species_id IS NULL",
            (parent, species_id),
        )


class GardenCatalog:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_catalog_path()

    def initialize(self, source: Path = PACKAGE_PATH) -> None:
        raw, checksum = read_shipped_package(source)
        package = json.loads(raw)
        if package["schema"] != 1 or len(package["outputs"]) != 2498:
            raise ValueError("Unexpected garden package output mapping")
        with sqlite3.connect(self.path, timeout=10) as db:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM garden_model_packages WHERE sha256=?", (checksum,)).fetchone():
                stored = dict(
                    db.execute(
                        "SELECT taxon_id,species_id FROM garden_taxon_bindings WHERE package_sha256=?", (checksum,)
                    )
                )
                _link_missing_parents(db, package, stored)
                _repair_blank_output_labels(db, package)
                return
            db.execute("INSERT INTO garden_model_packages(sha256,payload) VALUES (?,?)", (checksum, raw.decode()))
            bindings: dict[str, int | None] = {}
            # Three upstream output UUIDs differ from the taxonomy UUID for the
            # same full lineage. Preserve both source identities and resolve
            # their canonical identity by the same exact-name/rank rule.
            taxa = {taxon["id"]: taxon for taxon in [*package["taxonomy"], *package["outputs"]]}
            for taxon in taxa.values():
                identity = taxon_identity(taxon)
                species_id = None
                if identity:
                    scientific, rank = identity
                    source_identity = db.execute(
                        "SELECT c.species_id,c.scientific_name,s.rank,s.status FROM species_concepts c "
                        "JOIN species s USING(species_id) WHERE c.provider='google-speciesnet' "
                        "AND c.source_release='4.0.3' AND c.provider_taxon_id=?",
                        (taxon["id"],),
                    ).fetchone()
                    if source_identity:
                        if source_identity[1].casefold() != scientific.casefold() or source_identity[2:] != (
                            rank,
                            "accepted",
                        ):
                            raise ValueError("Existing garden source identity differs from its pinned taxonomy")
                        known = [(source_identity[0],)]
                    else:
                        known = _animalia_candidates(
                            db,
                            db.execute(
                                "SELECT DISTINCT c.species_id FROM species_concepts c JOIN species s USING(species_id) "
                                "WHERE c.scientific_name=? COLLATE NOCASE AND s.rank=? AND s.status='accepted'",
                                (scientific, rank),
                            ).fetchall(),
                        )
                    if len(known) == 1:
                        species_id = known[0][0]
                    elif not known:
                        species_id = db.execute(
                            "INSERT INTO species(rank,status) VALUES (?,'accepted')", (rank,)
                        ).lastrowid
                    if species_id is not None:
                        db.execute(
                            "INSERT INTO species_concepts(species_id,provider,provider_taxon_id,source_release,scientific_name) "
                            "VALUES (?,'google-speciesnet',?,'4.0.3',?) "
                            "ON CONFLICT(provider,source_release,provider_taxon_id) DO NOTHING",
                            (species_id, taxon["id"], scientific),
                        )
                        db.execute(
                            "INSERT OR IGNORE INTO species_names(species_id,language_tag,name,name_kind,preferred,provider,source_release) "
                            "SELECT ?,'en',?,'vernacular',0,'google-speciesnet','4.0.3' WHERE NOT EXISTS "
                            "(SELECT 1 FROM species_names WHERE species_id=? AND language_tag='en')",
                            (species_id, taxon["name"], species_id),
                        )
                bindings[taxon["id"]] = species_id
                db.execute(
                    "INSERT INTO garden_taxon_bindings(package_sha256,taxon_id,species_id) VALUES (?,?,?)",
                    (checksum, taxon["id"], species_id),
                )
            _link_missing_parents(db, package, bindings)
            mapping_hash = hashlib.sha256(json.dumps(package["outputs"], sort_keys=True).encode()).hexdigest()
            for variant, model_hash in package["model_sha256"].items():
                existing = db.execute(
                    "SELECT id,registry_id,mapping_set_sha256,output_width,runtime,model_version "
                    "FROM model_artifacts WHERE model_sha256=?",
                    (model_hash,),
                ).fetchone()
                expected_header = (f"garden/speciesnet-{variant}", mapping_hash, 2498, "onnx", variant)
                if existing and existing[1:] != expected_header:
                    raise ValueError("Existing garden artifact differs from its pinned mapping")
                artifact_id = (
                    existing[0]
                    if existing
                    else db.execute(
                        "INSERT INTO model_artifacts(registry_id,mapping_set_sha256,output_width,runtime,model_version,model_sha256) "
                        "VALUES (?,?,?,?,?,?)",
                        (*expected_header, model_hash),
                    ).lastrowid
                )
                rows = []
                for index, taxon in enumerate(package["outputs"]):
                    species_id = bindings[taxon["id"]]
                    identity = taxon_identity(taxon)
                    kind = ("species" if identity[1] == "species" else "aggregate") if identity else "background"
                    if identity and species_id is None:
                        kind = "unknown"
                    rows.append((index, kind, species_id, _output_source_label(taxon, identity)))
                if existing:
                    stored = db.execute(
                        "SELECT output_index,class_kind,species_id,source_label FROM model_output_taxa "
                        "WHERE model_artifact_id=? ORDER BY output_index",
                        (artifact_id,),
                    ).fetchall()
                    if len(stored) != len(rows):
                        raise ValueError("Existing garden output identities differ from their pinned mapping")
                    repairs: list[tuple[str, int, int]] = []
                    for current_row, expected_row in zip(stored, rows):
                        if current_row[:3] != expected_row[:3]:
                            raise ValueError("Existing garden output identities differ from their pinned mapping")
                        if current_row[3] != expected_row[3]:
                            raw_name = str(package["outputs"][expected_row[0]].get("name") or "")
                            if not str(current_row[3] or "").strip() and not raw_name.strip():
                                repairs.append((expected_row[3], artifact_id, expected_row[0]))
                            else:
                                raise ValueError("Existing garden output identities differ from their pinned mapping")
                    if repairs:
                        db.executemany(
                            "UPDATE model_output_taxa SET source_label=? WHERE model_artifact_id=? AND output_index=?",
                            repairs,
                        )
                else:
                    db.executemany(
                        "INSERT INTO model_output_taxa(model_artifact_id,output_index,class_kind,species_id,source_label) "
                        "VALUES (?,?,?,?,?)",
                        [(artifact_id, *row) for row in rows],
                    )

    def load(self) -> dict[str, Any]:
        expected = load_source_manifest()["google-speciesnet"].content_sha256
        with sqlite3.connect(f"file:{self.path}?mode=ro", uri=True) as db:
            row = db.execute("SELECT payload FROM garden_model_packages WHERE sha256=?", (expected,)).fetchone()
            if row is None or hashlib.sha256(row[0].encode()).hexdigest() != expected:
                raise ValueError("Garden catalogue package is missing or changed")
            bundle = json.loads(row[0])
            bundle["package_sha256"] = expected
            bundle["bindings"] = dict(
                db.execute("SELECT taxon_id,species_id FROM garden_taxon_bindings WHERE package_sha256=?", (expected,))
            )
            expected_ids = {v["id"] for v in [*bundle["taxonomy"], *bundle["outputs"]]}
            if set(bundle["bindings"]) != expected_ids:
                raise ValueError("Garden catalogue bindings are incomplete")
            return bundle

    def owner_species(
        self, species_id: int | None = None, *, query: str = "", language: str = "en", limit: int = 20
    ) -> list[GardenSpecies]:
        """Local complete animal species, never human/background or inferred higher taxa."""
        from app.services.garden_visitors import Taxon
        from app.services.species_names import SpeciesNameLookup, vernacular_case

        bundle = self.load()
        candidates = {}
        for value in bundle["outputs"]:
            taxon = Taxon(value["id"], value["name"], tuple(value["ranks"]))
            identity = taxon_identity(value)
            canonical = bundle["bindings"][value["id"]]
            if identity and identity[1] == "species" and taxon.animal and not taxon.human and canonical:
                if species_id is None or canonical == species_id:
                    candidates[canonical] = (value["name"], identity[0])
        names = SpeciesNameLookup(self.path).resolve(candidates, language=language)
        term = query.casefold().strip()
        results = []
        for canonical, (fallback, scientific) in candidates.items():
            localized = names.get(canonical)
            name = vernacular_case((localized.display if localized else None) or fallback)
            if not term or any(term in v.casefold() for v in (name, scientific, fallback)):
                results.append(GardenSpecies(species_id=canonical, name=name, scientific_name=scientific))
        return sorted(results, key=lambda v: (v.name.casefold(), v.species_id))[: max(1, min(limit, 50))]
