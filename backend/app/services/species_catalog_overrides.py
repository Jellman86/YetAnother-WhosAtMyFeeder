"""Record an owner's rename in the catalogue, against the species it names.

A rename is the one piece of naming an owner authored. It lived in
`taxonomy_cache.manual_common_name`, beside columns that are a cache of
provider answers and can be refetched at will, and it was keyed on a spelling
of a scientific name rather than on the species -- so a taxon that is renamed
upstream loses the name its owner gave it.

The catalogue has held `species_name_overrides` since its first migration, and
`choose_display_name` already prefers it over every other source. Nothing ever
wrote to it, which is why the same precedence had to be hand-rolled wherever a
name was chosen. This writes it.

Fail-soft throughout: a catalogue that is absent, unreadable, or does not hold
the species reports failure and changes nothing, and the caller keeps the
detection-database copy that the pre-3.0 compatibility readers still use.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any, Optional

import structlog

from app.services.species_catalog_migrations import default_catalog_path

log = structlog.get_logger()

#: The scope of a rename that names the bird rather than one translation of it.
#: Empty rather than NULL because SQLite treats NULLs as distinct, which would
#: make the table's uniqueness constraint unenforceable.
ALL_LANGUAGES = ""

_owner_names_cache_lock = threading.Lock()
_owner_names_cache: dict[Path, tuple[tuple[int, int] | None, dict[int, str]]] = {}


def _resolved_catalog_path(catalog_path: Optional[Path]) -> Path:
    return Path(catalog_path or default_catalog_path()).resolve()


def _catalog_stat_key(path: Path) -> Optional[tuple[int, int]]:
    try:
        stat = path.stat()
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_size)


def invalidate_owner_names_cache(catalog_path: Optional[Path] = None) -> None:
    """Drop cached catalogue overrides so the next off-loop read reloads them."""
    with _owner_names_cache_lock:
        if catalog_path is None:
            _owner_names_cache.clear()
        else:
            _owner_names_cache.pop(_resolved_catalog_path(catalog_path), None)


def cached_owner_names_by_species(catalog_path: Optional[Path] = None) -> Optional[dict[int, str]]:
    """In-memory copy of all-language catalogue overrides, or None if not yet warmed.

    Performs zero filesystem or SQLite I/O so busy read paths holding a pooled
    detection-database connection can consult it safely.
    """
    path = _resolved_catalog_path(catalog_path)
    with _owner_names_cache_lock:
        entry = _owner_names_cache.get(path)
        return dict(entry[1]) if entry is not None else None


def _open(catalog_path: Optional[Path], *, writable: bool) -> Optional[sqlite3.Connection]:
    """A catalogue connection that holds the override table, or None.

    Reads ask for a read-only handle rather than a write-capable one they do
    not need: the health surface counts renames on every poll, and taking a
    writable handle there would contend with an import and would fail outright
    on a catalogue mounted read-only, reporting nothing available when the data
    reads perfectly well.
    """
    path = Path(catalog_path or default_catalog_path())
    if not path.is_file():
        return None
    connection: Optional[sqlite3.Connection] = None
    try:
        if writable:
            connection = sqlite3.connect(path)
            connection.execute("PRAGMA foreign_keys = ON")
        else:
            connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        connection.execute("SELECT 1 FROM species_name_overrides LIMIT 1").fetchone()
    except sqlite3.Error:
        if connection is not None:
            connection.close()
        return None
    return connection


def write_catalogue_override(
    species_id: int,
    name: str,
    *,
    language_tag: str = ALL_LANGUAGES,
    overwrite: bool = True,
    catalog_path: Optional[Path] = None,
) -> bool:
    """Record `name` as the owner's name for this species. True when stored.

    `overwrite=False` fills a gap without touching a rename already recorded,
    which is what the migration from the detection database needs: it must
    never resurrect a name the owner has since changed or cleared.
    """
    cleaned = str(name or "").strip()
    if not cleaned or species_id is None:
        return False

    connection = _open(catalog_path, writable=True)
    if connection is None:
        return False
    on_conflict = (
        " ON CONFLICT (species_id, language_tag) DO UPDATE SET name = excluded.name, updated_at = CURRENT_TIMESTAMP"
        if overwrite
        else " ON CONFLICT (species_id, language_tag) DO NOTHING"
    )
    try:
        with connection:
            cursor = connection.execute(
                "INSERT INTO species_name_overrides (species_id, language_tag, name) VALUES (?, ?, ?)" + on_conflict,
                (int(species_id), str(language_tag or ALL_LANGUAGES), cleaned),
            )
            # With `DO NOTHING` a conflict writes no row, and the caller needs
            # to know that a rename was already there rather than assume it
            # stored one.
            written = (cursor.rowcount or 0) > 0
    except sqlite3.Error as error:
        # An unknown species is refused by the foreign key rather than stored
        # against nothing, which is the behaviour worth keeping.
        log.debug("Owner rename not recorded in the catalogue", species_id=species_id, error=str(error))
        return False
    finally:
        connection.close()
    if written:
        invalidate_owner_names_cache(catalog_path)
        owner_names_by_species(catalog_path)
        if catalog_path is None:
            from app.services.species_catalog_resolver import species_catalog_resolver

            if not species_catalog_resolver.is_loaded():
                species_catalog_resolver.warm_output_groups()
    return written


def clear_catalogue_override(
    species_id: int,
    *,
    language_tag: str = ALL_LANGUAGES,
    catalog_path: Optional[Path] = None,
) -> bool:
    """Remove the owner's name for this species. True when one was removed."""
    if species_id is None:
        return False

    connection = _open(catalog_path, writable=True)
    if connection is None:
        return False
    try:
        with connection:
            cursor = connection.execute(
                "DELETE FROM species_name_overrides WHERE species_id = ? AND language_tag = ?",
                (int(species_id), str(language_tag or ALL_LANGUAGES)),
            )
            removed = cursor.rowcount or 0
    except sqlite3.Error as error:
        log.debug("Owner rename not cleared in the catalogue", species_id=species_id, error=str(error))
        return False
    finally:
        connection.close()
    if removed > 0:
        invalidate_owner_names_cache(catalog_path)
        owner_names_by_species(catalog_path)
    return removed > 0


def owner_names_by_species(catalog_path: Optional[Path] = None) -> dict[int, str]:
    """Every name an owner gave a species for all languages. Empty when the catalogue cannot be read."""
    path = _resolved_catalog_path(catalog_path)
    stat_key = _catalog_stat_key(path)
    with _owner_names_cache_lock:
        cached = _owner_names_cache.get(path)
        if cached is not None and cached[0] == stat_key:
            return dict(cached[1])

    if stat_key is None:
        with _owner_names_cache_lock:
            _owner_names_cache[path] = (None, {})
        return {}

    connection = _open(catalog_path, writable=False)
    if connection is None:
        with _owner_names_cache_lock:
            _owner_names_cache[path] = (stat_key, {})
        return {}
    try:
        rows = connection.execute(
            "SELECT species_id, name FROM species_name_overrides WHERE language_tag = ?", (ALL_LANGUAGES,)
        )
        names = {int(species_id): str(name) for species_id, name in rows if str(name or "").strip()}
    except sqlite3.Error as error:
        log.debug("Owner renames not read from the catalogue", error=str(error))
        return {}
    finally:
        connection.close()
    with _owner_names_cache_lock:
        _owner_names_cache[path] = (stat_key, names)
    return dict(names)


def warm_owner_names_cache(catalog_path: Optional[Path] = None) -> dict[int, str]:
    """Load the catalogue override map off-loop so read paths never open the catalogue."""
    return owner_names_by_species(catalog_path)


def catalogue_override_count(catalog_path: Optional[Path] = None) -> Optional[int]:
    """How many renames the catalogue holds, or None if it cannot be read."""
    connection = _open(catalog_path, writable=False)
    if connection is None:
        return None
    try:
        return int(connection.execute("SELECT COUNT(*) FROM species_name_overrides").fetchone()[0])
    except sqlite3.Error:  # pragma: no cover - defensive
        return None
    finally:
        connection.close()


def override_summary(catalog_path: Optional[Path] = None) -> dict[str, Any]:
    count = catalogue_override_count(catalog_path)
    return {"available": count is not None, "overrides": count or 0}


async def migrate_cache_overrides(db, catalog_path: Optional[Path] = None) -> dict[str, Any]:
    """Copy renames from the detection database into the catalogue.

    One-way and gap-filling: a species the catalogue already has a rename for
    is left alone, so a name the owner has since changed or cleared is never
    resurrected by a later startup. A name whose spelling resolves to no single
    catalogue species is counted and left where it is, because the detection
    database keeps serving it through the compatibility readers.
    """
    import asyncio

    from app.services.species_catalog_resolver import species_catalog_resolver

    summary: dict[str, Any] = {"status": "complete", "migrated": 0, "already_present": 0, "unresolved": 0}
    try:
        async with db.execute(
            "SELECT scientific_name, manual_common_name FROM taxonomy_cache"
            " WHERE manual_common_name IS NOT NULL AND TRIM(manual_common_name) <> ''"
        ) as cursor:
            rows = await cursor.fetchall()
    except Exception as error:
        log.debug("Owner renames not read for migration", error=str(error))
        return {"status": "unavailable", "migrated": 0, "already_present": 0, "unresolved": 0}

    for scientific_name, manual_name in rows:
        species_id, reason = await asyncio.to_thread(species_catalog_resolver.resolve_scientific_name, scientific_name)
        if reason == "unavailable":
            return {**summary, "status": "unavailable"}
        if species_id is None:
            summary["unresolved"] += 1
            continue
        stored = await asyncio.to_thread(
            write_catalogue_override,
            species_id,
            manual_name,
            overwrite=False,
            catalog_path=catalog_path,
        )
        summary["migrated" if stored else "already_present"] += 1

    if summary["migrated"]:
        log.info("Owner renames recorded in the catalogue", **summary)
    return summary
