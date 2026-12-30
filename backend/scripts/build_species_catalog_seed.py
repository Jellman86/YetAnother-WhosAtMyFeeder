"""Build the seed release of the species catalogue database.

The seed is the catalogue a fresh installation starts from: a fully migrated
`species_catalog.db` holding one *active* release built from the committed,
digest-verified `species_reference.db` (IOC World Bird List). The input is
admitted through the Phase 0 provenance gate — the reference's recorded source
digest must match the release `species_sources.json` pins — so the chain runs
manifest → reference → catalogue with no unpinned step.

The build is reproducible: rows are inserted in a deterministic order, the
release timestamp comes from the manifest's freeze date rather than the clock,
and the file is vacuumed, so the same input produces a byte-identical file and
the recorded digest can be checked rather than trusted.

Usage:
    python scripts/build_species_catalog_seed.py [--reference PATH] [--output PATH]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.services.species_catalog_migrations import upgrade_catalog  # noqa: E402
from app.services.species_catalog_release import release_content_digest  # noqa: E402
from app.services.model_output_groups import compile_output_groups  # noqa: E402
from app.services.species_provenance import (  # noqa: E402
    SourceProvenanceError,
    default_manifest_path,
    load_source_manifest,
    require_build_source,
)

SOURCE_NAME = "ioc-world-bird-list"
MASTER_SOURCE_NAME = "ioc-world-bird-list-master"
COL_SOURCE_NAME = "catalogue-of-life"

#: Catalogue of Life COL26.7's classification from Animalia down to Aves, as the
#: pinned release records it (ChecklistBank dataset 315777). Kept whole, including
#: the intermediate ranks, so nothing is invented or dropped; a view may collapse
#: the ranks it does not show.
COL_BIRD_LINEAGE: tuple[tuple[str, str, str], ...] = (
    ("N", "Animalia", "kingdom"),
    ("CH2", "Chordata", "phylum"),
    ("8V4V3", "Vertebrata", "subphylum"),
    ("8V4V5", "Gnathostomata", "infraphylum"),
    ("8VVWB", "Osteichthyes", "parvphylum"),
    ("9CK8W", "Tetrapoda", "megaclass"),
    ("V2", "Aves", "class"),
)
DEFAULT_REFERENCE = _BACKEND_DIR / "app" / "assets" / "species_reference.db"
DEFAULT_COL_CONCEPTS = _BACKEND_DIR / "app" / "assets" / "col_nonbird_concepts.json"
DEFAULT_COL_LINEAGES = _BACKEND_DIR / "app" / "assets" / "col_nonbird_lineages.json"
DEFAULT_HIGHER_NAMES = _BACKEND_DIR / "app" / "assets" / "higher_taxon_names.json"
DEFAULT_BIRD_SYNONYMS = _BACKEND_DIR / "app" / "assets" / "col_bird_synonyms.json"
DEFAULT_MODEL_MAPPINGS = _BACKEND_DIR / "app" / "assets" / "model_output_mappings.json"
DEFAULT_OUTPUT = _BACKEND_DIR / "app" / "assets" / "species_catalog_seed.db"
HIGHER_NAMES_PROVIDER = "yawamf-higher-taxa"
HIGHER_NAMES_RELEASE = "1"
_ENGLISH_TAG = "en"


def _reference_rows(
    reference_path: Path,
) -> tuple[dict[str, str], list[tuple[int, str, str | None]], dict[int, list], list[tuple], dict[str, str]]:
    """The reference's provenance metadata, taxa, localized names, classification and family names."""
    connection = sqlite3.connect(f"file:{reference_path}?mode=ro", uri=True)
    try:
        meta = dict(connection.execute("SELECT key, value FROM reference_meta").fetchall())
        taxa = connection.execute("SELECT id, scientific_name, common_name FROM taxon ORDER BY id").fetchall()
        names: dict[int, list] = {}
        for taxon_id, locale, name in connection.execute(
            "SELECT taxon_id, locale, common_name FROM taxon_name ORDER BY taxon_id, locale"
        ):
            names.setdefault(taxon_id, []).append((locale, name))
        columns = {row[1] for row in connection.execute("PRAGMA table_info(taxon)")}
        classification: list[tuple] = []
        families: dict[str, str] = {}
        if {"order_name", "family_name", "sequence"} <= columns:
            classification = connection.execute(
                "SELECT id, scientific_name, order_name, family_name, sequence FROM taxon ORDER BY id"
            ).fetchall()
            families = dict(connection.execute("SELECT name, common_name FROM family ORDER BY name").fetchall())
    finally:
        connection.close()
    return meta, taxa, names, classification, families


def _frozen_on(manifest_path: Path | None) -> str:
    payload = json.loads((manifest_path or default_manifest_path()).read_text(encoding="utf-8"))
    frozen = str(payload.get("frozen_on") or "").strip()
    if not frozen:
        raise SystemExit("The source manifest records no frozen_on date; the seed timestamp must be deterministic")
    return f"{frozen}T00:00:00Z"


def _source_record(source) -> dict[str, object]:
    return {
        "id": source.id,
        "version": source.version,
        "licence": source.licence,
        "citation": source.citation,
        "url": source.url,
        "redistribution": source.redistribution,
        "content_sha256": source.content_sha256,
    }


def build(
    reference_path: Path,
    output_path: Path,
    *,
    manifest_path: Path | None = None,
    col_concepts_path: Path | None = None,
    col_lineages_path: Path | None = None,
    higher_names_path: Path | None = None,
    bird_synonyms_path: Path | None = None,
    model_mappings_path: Path | None = None,
) -> str:
    meta, taxa, names, classification, family_names = _reference_rows(reference_path)
    if not taxa:
        raise SystemExit(f"No taxa found in {reference_path}")

    manifest = load_source_manifest(manifest_path)
    try:
        source = require_build_source(manifest, SOURCE_NAME, content_sha256=str(meta.get("source_sha256") or ""))
    except SourceProvenanceError as error:
        raise SystemExit(f"Provenance gate refused the build: {error}") from error

    master_source = None
    if classification:
        try:
            master_source = require_build_source(
                manifest, MASTER_SOURCE_NAME, content_sha256=str(meta.get("master_source_sha256") or "")
            )
        except SourceProvenanceError as error:
            raise SystemExit(f"Provenance gate refused the build: {error}") from error

    col_source = None
    col_concepts: dict[str, object] = {}
    if col_concepts_path is not None:
        col_concepts = json.loads(Path(col_concepts_path).read_text(encoding="utf-8"))
        recorded = str((col_concepts.get("source") or {}).get("export_sha256") or "")
        try:
            col_source = require_build_source(manifest, COL_SOURCE_NAME, content_sha256=recorded)
        except SourceProvenanceError as error:
            raise SystemExit(f"Provenance gate refused the build: {error}") from error

    col_lineages: dict[str, object] = {}
    if col_lineages_path is not None:
        col_lineages = json.loads(Path(col_lineages_path).read_text(encoding="utf-8"))
        recorded = str((col_lineages.get("source") or {}).get("export_sha256") or "")
        try:
            lineage_source = require_build_source(manifest, COL_SOURCE_NAME, content_sha256=recorded)
        except SourceProvenanceError as error:
            raise SystemExit(f"Provenance gate refused the build: {error}") from error
        col_source = col_source or lineage_source

    generated_at = _frozen_on(manifest_path)
    sources = (
        [_source_record(source)]
        + ([_source_record(master_source)] if master_source else [])
        + ([_source_record(col_source)] if col_source else [])
    )
    source_manifest = json.dumps({"sources": sources}, sort_keys=True)

    if output_path.exists():
        output_path.unlink()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    upgrade_catalog(output_path)

    connection = sqlite3.connect(output_path)
    concept_species: dict[tuple[str, str], int] = {}
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        for species_id, (_, scientific, english) in enumerate(taxa, start=1):
            connection.execute(
                "INSERT INTO species (species_id, rank, status) VALUES (?, 'species', 'accepted')", (species_id,)
            )
            connection.execute(
                "INSERT INTO species_concepts"
                " (species_id, provider, provider_taxon_id, source_release, scientific_name)"
                " VALUES (?, ?, ?, ?, ?)",
                (species_id, source.id, scientific, source.version, scientific),
            )
            concept_species[(source.id, scientific)] = species_id

            localized = names.get(taxa[species_id - 1][0], [])
            rows = ([(_ENGLISH_TAG, english)] if english else []) + localized
            for language_tag, name in rows:
                connection.execute(
                    "INSERT INTO species_names"
                    " (species_id, language_tag, name, name_kind, preferred, provider, source_release)"
                    " VALUES (?, ?, ?, 'vernacular', 1, ?, ?)",
                    (species_id, language_tag, name, source.id, source.version),
                )

        # Bird synonyms, from the same pinned Catalogue of Life release that
        # supplies non-bird taxonomy. IOC keeps ownership of bird names; this
        # records only that a species has been called something else, which
        # IOC's multilingual export does not carry. Without it a renamed taxon
        # counts twice: BirdNET reports `Corvus monedula` where IOC 14.2 says
        # `Coloeus monedula`, and nothing joined them.
        if bird_synonyms_path is not None:
            synonyms = json.loads(Path(bird_synonyms_path).read_text(encoding="utf-8"))
            # Reuse the mapping the IOC pass already built rather than
            # reconstructing it, so the two cannot drift apart.
            by_accepted = {
                scientific.casefold(): species_id
                for (provider, scientific), species_id in concept_species.items()
                if provider == source.id
            }
            written = 0
            for entry in synonyms.get("synonyms") or []:
                alias = str(entry.get("alias") or "").strip()
                accepted = str(entry.get("accepted") or "").strip()
                species_id = by_accepted.get(accepted.casefold())
                # Fail closed: an alias naming a species this build does not
                # hold is dropped rather than attached to a guess.
                if not alias or species_id is None:
                    continue
                connection.execute(
                    "INSERT OR IGNORE INTO species_aliases (alias, alias_kind, species_id, resolution, source)"
                    " VALUES (?, 'synonym', ?, 'resolved', ?)",
                    (alias, species_id, "catalogue-of-life"),
                )
                written += 1
            print(f"  bird synonyms recorded: {written}", file=sys.stderr)

        if col_source is not None:
            next_species_id = len(taxa) + 1
            # Several model classes can resolve to one accepted taxon when the
            # taxonomy has lumped them since the model was trained; they share
            # one species identity, exactly as the design's mapping policy says.
            species_by_accepted_id: dict[str, int] = {}
            for entry in col_concepts.get("concepts") or []:
                species_id = species_by_accepted_id.get(entry["accepted_col_id"])
                if species_id is None:
                    species_id = next_species_id
                    next_species_id += 1
                    species_by_accepted_id[entry["accepted_col_id"]] = species_id
                    connection.execute(
                        "INSERT INTO species (species_id, rank, status) VALUES (?, 'species', 'accepted')",
                        (species_id,),
                    )
                    connection.execute(
                        "INSERT INTO species_concepts"
                        " (species_id, provider, provider_taxon_id, source_release, scientific_name, status)"
                        " VALUES (?, ?, ?, ?, ?, ?)",
                        (
                            species_id,
                            col_source.id,
                            entry["accepted_col_id"],
                            col_source.version,
                            entry["accepted_scientific_name"],
                            "accepted",
                        ),
                    )
                    concept_species[(col_source.id, entry["accepted_col_id"])] = species_id
                # A class resolved through a synonym keeps its label text
                # reachable: the alias records that Catalogue of Life reads
                # the label's name as this accepted taxon.
                if entry["col_status"] == "synonym":
                    connection.execute(
                        "INSERT INTO species_aliases (alias, alias_kind, species_id, resolution, source)"
                        " VALUES (?, 'synonym', ?, 'resolved', ?)",
                        (entry["scientific_name"], species_id, col_source.id),
                    )
            for entry in col_concepts.get("unresolved") or []:
                connection.execute(
                    "INSERT INTO species_aliases (alias, alias_kind, species_id, resolution, source)"
                    " VALUES (?, 'model_label', NULL, 'unresolved', ?)",
                    (entry["scientific_name"], col_source.id),
                )

        if classification:
            _insert_bird_classification(
                connection,
                classification=classification,
                family_names=family_names,
                ioc=source,
                master=master_source,
                col=col_source,
                first_free_id=connection.execute("SELECT COALESCE(MAX(species_id), 0) + 1 FROM species").fetchone()[0],
            )

        if col_lineages and col_source is not None:
            _insert_col_nonbird_classification(
                connection,
                col_lineages=col_lineages,
                col=col_source,
                first_free_id=connection.execute("SELECT COALESCE(MAX(species_id), 0) + 1 FROM species").fetchone()[0],
            )

        if higher_names_path is not None:
            _insert_higher_taxon_names(connection, higher_names_path=higher_names_path)

        if model_mappings_path is not None:
            mappings = json.loads(Path(model_mappings_path).read_text(encoding="utf-8"))
            groups = compile_output_groups(mappings)
            label_files = mappings.get("label_files") or {}
            for artifact in sorted(mappings.get("artifacts") or [], key=lambda a: str(a["artifact_id"])):
                entry = label_files.get(artifact["labels_sha256"])
                if entry is None:
                    raise SystemExit(
                        f"Mapping artifact '{artifact['artifact_id']}' references label file"
                        f" {artifact['labels_sha256']} which the mappings record does not carry"
                    )
                mapping_digest = hashlib.sha256()
                for row in entry["outputs"]:
                    mapping_digest.update(
                        f"{row['index']}|{row['kind']}|{row.get('provider', '')}"
                        f"|{row.get('taxon', '')}|{row['label']}\n".encode()
                    )
                cursor = connection.execute(
                    "INSERT INTO model_artifacts"
                    " (registry_id, model_sha256, mapping_set_sha256, output_width, runtime)"
                    " VALUES (?, ?, ?, ?, ?)",
                    (
                        artifact["artifact_id"],
                        artifact["model_sha256"],
                        mapping_digest.hexdigest(),
                        entry["output_width"],
                        artifact["runtime"],
                    ),
                )
                artifact_row_id = cursor.lastrowid
                for row in entry["outputs"]:
                    if "unresolved" in row:
                        # An output nothing could resolve still gets a row, so
                        # the catalogue knows what the model calls it even when
                        # it cannot say what it is. Without that the label text
                        # existed only in `labels.txt`, which is what stopped
                        # that file being retired.
                        #
                        # It is recorded as `unknown`, and coverage counts
                        # identified outputs rather than rows, so the artifact
                        # stays incomplete and unactivatable exactly as before.
                        connection.execute(
                            "INSERT INTO model_output_taxa"
                            " (model_artifact_id, output_index, class_kind, species_id, source_label, taxonomic_group)"
                            " VALUES (?, ?, 'unknown', NULL, ?, ?)",
                            (
                                artifact_row_id,
                                row["index"],
                                row["label"],
                                groups[artifact["model_sha256"]][row["index"]],
                            ),
                        )
                        continue
                    species_id = None
                    if row["kind"] == "species":
                        species_id = concept_species.get((row["provider"], row["taxon"]))
                        if species_id is None:
                            raise SystemExit(
                                f"Mapping for '{artifact['artifact_id']}' references concept"
                                f" ({row['provider']}, {row['taxon']}) which this catalogue does not hold;"
                                " regenerate model_output_mappings.json against the current sources"
                            )
                    connection.execute(
                        "INSERT INTO model_output_taxa"
                        " (model_artifact_id, output_index, class_kind, species_id, source_label, taxonomic_group)"
                        " VALUES (?, ?, ?, ?, ?, ?)",
                        (
                            artifact_row_id,
                            row["index"],
                            row["kind"],
                            species_id,
                            row["label"],
                            groups[artifact["model_sha256"]][row["index"]],
                        ),
                    )

        connection.execute(
            "INSERT INTO catalogue_releases"
            " (schema_version, source_manifest, content_sha256, generated_at, state)"
            " VALUES (2, ?, ?, ?, 'active')",
            (
                source_manifest,
                release_content_digest(
                    connection, schema_version=2, source_manifest=source_manifest, generated_at=generated_at
                ),
                generated_at,
            ),
        )
        connection.commit()
        connection.execute("VACUUM")
    finally:
        connection.close()

    digest = hashlib.sha256(output_path.read_bytes()).hexdigest()
    sidecar = output_path.with_suffix(output_path.suffix + ".sha256")
    sidecar.write_text(f"{digest}  {output_path.name}\n", encoding="utf-8")
    return digest


def _insert_bird_classification(
    connection: sqlite3.Connection,
    *,
    classification: list[tuple],
    family_names: dict[str, str],
    ioc,
    master,
    col,
    first_free_id: int,
) -> None:
    """Give every bird its genus, family, order and class as catalogue taxa, and link each to its parent.

    Higher taxa are numbered after every species so the species keep the ids they always had.
    Birds take their order, family and genus from IOC, the same release that names them, and
    the ranks above from Catalogue of Life. Each rank sorts by IOC's sequence: its first species'.
    """
    next_id = first_free_id

    def add_taxon(rank: str, provider, provider_taxon_id: str, scientific: str, parent: int | None, sequence: int):
        nonlocal next_id
        taxon_id = next_id
        next_id += 1
        connection.execute(
            "INSERT INTO species (species_id, rank, status, parent_species_id, sequence)"
            " VALUES (?, ?, 'accepted', ?, ?)",
            (taxon_id, rank, parent, sequence),
        )
        connection.execute(
            "INSERT INTO species_concepts"
            " (species_id, provider, provider_taxon_id, source_release, scientific_name, status)"
            " VALUES (?, ?, ?, ?, ?, 'accepted')",
            (taxon_id, provider.id, provider_taxon_id, provider.version, scientific),
        )
        return taxon_id

    parent: int | None = None
    if col is not None:
        for position, (col_id, scientific, rank) in enumerate(COL_BIRD_LINEAGE):
            parent = add_taxon(rank, col, col_id, scientific, parent, position)
    birds = parent

    by_name = {
        str(scientific): species_id
        for species_id, scientific in connection.execute(
            "SELECT species_id, scientific_name FROM species_concepts WHERE provider = ?", (ioc.id,)
        )
    }
    first_sequence: dict[tuple[str, str], int] = {}
    for _, scientific, order, family, sequence in classification:
        genus = str(scientific).split(" ", 1)[0]
        for key in (("order", order), ("family", family), ("genus", genus)):
            first_sequence[key] = min(first_sequence.get(key, sequence), sequence)

    orders: dict[str, int] = {}
    families: dict[str, int] = {}
    genera: dict[str, int] = {}
    for _, scientific, order, family, sequence in sorted(classification, key=lambda row: row[4]):
        genus = str(scientific).split(" ", 1)[0]
        if order not in orders:
            orders[order] = add_taxon("order", ioc, order, order, birds, first_sequence[("order", order)])
        if family not in families:
            families[family] = add_taxon(
                "family", ioc, family, family, orders[order], first_sequence[("family", family)]
            )
            english = family_names.get(family)
            if english and master is not None:
                connection.execute(
                    "INSERT INTO species_names"
                    " (species_id, language_tag, name, name_kind, preferred, provider, source_release)"
                    " VALUES (?, ?, ?, 'vernacular', 1, ?, ?)",
                    (families[family], _ENGLISH_TAG, english, master.id, master.version),
                )
        if genus not in genera:
            genera[genus] = add_taxon("genus", ioc, genus, genus, families[family], first_sequence[("genus", genus)])
        species_id = by_name.get(str(scientific))
        if species_id is None:
            raise SystemExit(f"The classification names {scientific}, which the catalogue does not hold")
        connection.execute(
            "UPDATE species SET parent_species_id = ?, sequence = ? WHERE species_id = ?",
            (genera[genus], sequence, species_id),
        )
    print(
        f"  classification: {len(orders)} orders, {len(families)} families, {len(genera)} genera",
        file=sys.stderr,
    )


def _insert_col_nonbird_classification(
    connection: sqlite3.Connection,
    *,
    col_lineages: dict[str, object],
    col,
    first_free_id: int,
) -> None:
    """Attach Catalogue of Life higher-rank lineages to every resolved non-bird species and animal class.

    Reuses any COL higher taxon already created for birds (Animalia through Aves) so birds and
    non-bird animals share one trunk. Higher taxa are numbered after existing rows so species keep
    their durable ids. Missing ranks in COL stay absent rather than being invented.
    """
    col_to_species: dict[str, int] = {
        str(col_id): int(species_id)
        for col_id, species_id in connection.execute(
            "SELECT provider_taxon_id, species_id FROM species_concepts WHERE provider = ?",
            (col.id,),
        )
    }
    next_id = first_free_id
    added = 0

    taxa = list(col_lineages.get("taxa") or [])
    # Insert every higher taxon first so parent links can always resolve regardless of order.
    for entry in taxa:
        col_id = str(entry["col_id"])
        if col_id in col_to_species:
            authorship = str(entry.get("authorship") or "").strip() or None
            if authorship:
                connection.execute(
                    "UPDATE species_concepts SET authorship = COALESCE(authorship, ?)"
                    " WHERE provider = ? AND provider_taxon_id = ?",
                    (authorship, col.id, col_id),
                )
            continue
        taxon_id = next_id
        next_id += 1
        col_to_species[col_id] = taxon_id
        added += 1
        connection.execute(
            "INSERT INTO species (species_id, rank, status) VALUES (?, ?, 'accepted')",
            (taxon_id, str(entry["rank"])),
        )
        authorship = str(entry.get("authorship") or "").strip() or None
        connection.execute(
            "INSERT INTO species_concepts"
            " (species_id, provider, provider_taxon_id, source_release, scientific_name, authorship, status)"
            " VALUES (?, ?, ?, ?, ?, ?, 'accepted')",
            (taxon_id, col.id, col_id, col.version, str(entry["scientific_name"]), authorship),
        )

    # Order siblings alphabetically by scientific name within each COL parent so reads are stable.
    by_parent: dict[str, list[tuple[str, int]]] = {}
    for entry in taxa:
        parent_col_id = entry.get("parent_col_id")
        if not parent_col_id:
            continue
        parent_species_id = col_to_species.get(str(parent_col_id))
        child_species_id = col_to_species.get(str(entry["col_id"]))
        if parent_species_id is None or child_species_id is None or parent_species_id == child_species_id:
            continue
        by_parent.setdefault(str(parent_col_id), []).append(
            (str(entry["scientific_name"]).casefold(), child_species_id)
        )

    for parent_col_id, children in by_parent.items():
        parent_species_id = col_to_species[parent_col_id]
        for sequence, (_, child_species_id) in enumerate(sorted(children), start=1):
            connection.execute(
                "UPDATE species SET parent_species_id = ?, sequence = COALESCE(sequence, ?)"
                " WHERE species_id = ? AND parent_species_id IS NULL",
                (parent_species_id, sequence, child_species_id),
            )

    # Link every resolved non-bird species to its COL parent.
    species_names_by_col: dict[str, str] = {
        str(col_id): str(scientific)
        for col_id, scientific in connection.execute(
            "SELECT provider_taxon_id, scientific_name FROM species_concepts WHERE provider = ?",
            (col.id,),
        )
    }
    species_by_parent: dict[int, list[tuple[str, int]]] = {}
    species_parents = col_lineages.get("species_parents") or {}
    assert isinstance(species_parents, dict)
    for species_col_id, parent_col_id in species_parents.items():
        species_id = col_to_species.get(str(species_col_id))
        parent_species_id = col_to_species.get(str(parent_col_id))
        if species_id is None or parent_species_id is None or species_id == parent_species_id:
            continue
        scientific = species_names_by_col.get(str(species_col_id), str(species_col_id)).casefold()
        species_by_parent.setdefault(parent_species_id, []).append((scientific, species_id))

    linked = 0
    for parent_species_id, children in species_by_parent.items():
        for sequence, (_, species_id) in enumerate(sorted(children), start=1):
            cursor = connection.execute(
                "UPDATE species SET parent_species_id = ?, sequence = COALESCE(sequence, ?)"
                " WHERE species_id = ? AND parent_species_id IS NULL",
                (parent_species_id, sequence, species_id),
            )
            linked += cursor.rowcount

    print(f"  non-bird classification: {added} COL higher taxa, {linked} species linked", file=sys.stderr)


def _insert_higher_taxon_names(connection: sqlite3.Connection, *, higher_names_path: Path) -> None:
    """Populate localized vernacular names for higher-rank taxa from the curated asset.

    Never overwrites an existing preferred name for the same `(species_id, language_tag)` so
    IOC master English family names remain authoritative.
    """
    payload = json.loads(Path(higher_names_path).read_text(encoding="utf-8"))
    taxa_by_rank = payload.get("taxa") or {}
    if not isinstance(taxa_by_rank, dict):
        return

    lookup: dict[tuple[str, str], dict[str, str]] = {}
    for rank, entries in taxa_by_rank.items():
        if not isinstance(entries, dict):
            continue
        for scientific, langs in entries.items():
            if isinstance(langs, dict):
                lookup[(str(rank).strip().lower(), str(scientific).strip().casefold())] = {
                    str(lang).strip().lower(): str(value).strip()
                    for lang, value in langs.items()
                    if isinstance(value, str) and value.strip()
                }

    existing_preferred = {
        (int(species_id), str(language_tag))
        for species_id, language_tag in connection.execute(
            "SELECT species_id, language_tag FROM species_names WHERE preferred = 1"
        )
    }

    written = 0
    for species_id, rank, scientific in connection.execute(
        "SELECT DISTINCT s.species_id, s.rank, c.scientific_name"
        " FROM species s JOIN species_concepts c ON c.species_id = s.species_id"
        " WHERE s.rank != 'species' ORDER BY s.species_id"
    ):
        names = lookup.get((str(rank).strip().lower(), str(scientific).strip().casefold()))
        if not names:
            continue
        for language_tag, name in sorted(names.items()):
            if (int(species_id), language_tag) in existing_preferred:
                continue
            connection.execute(
                "INSERT OR IGNORE INTO species_names"
                " (species_id, language_tag, name, name_kind, preferred, provider, source_release)"
                " VALUES (?, ?, ?, 'vernacular', 1, ?, ?)",
                (int(species_id), language_tag, name, HIGHER_NAMES_PROVIDER, HIGHER_NAMES_RELEASE),
            )
            written += 1
    print(f"  higher taxon names: {written} localized entries", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, default=DEFAULT_REFERENCE)
    parser.add_argument("--col-concepts", type=Path, default=DEFAULT_COL_CONCEPTS)
    parser.add_argument("--col-lineages", type=Path, default=DEFAULT_COL_LINEAGES)
    parser.add_argument("--higher-names", type=Path, default=DEFAULT_HIGHER_NAMES)
    parser.add_argument("--bird-synonyms", type=Path, default=DEFAULT_BIRD_SYNONYMS)
    parser.add_argument("--model-mappings", type=Path, default=DEFAULT_MODEL_MAPPINGS)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    col_concepts = args.col_concepts if args.col_concepts.is_file() else None
    col_lineages = args.col_lineages if args.col_lineages.is_file() else None
    higher_names = args.higher_names if args.higher_names.is_file() else None
    bird_synonyms = args.bird_synonyms if args.bird_synonyms.is_file() else None
    model_mappings = args.model_mappings if args.model_mappings.is_file() else None
    digest = build(
        args.reference,
        args.output,
        col_concepts_path=col_concepts,
        col_lineages_path=col_lineages,
        higher_names_path=higher_names,
        bird_synonyms_path=bird_synonyms,
        model_mappings_path=model_mappings,
    )
    size_mb = args.output.stat().st_size / 1024 / 1024
    print(f"Wrote {args.output} ({size_mb:.2f} MB)")
    print(f"sha256 {digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
