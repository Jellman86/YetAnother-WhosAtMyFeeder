"""Curated vernacular names for higher-rank taxa across the application's 9 locales.

IOC World Bird List 14.2 provides localized species names and English family names,
and Catalogue of Life COL26.7 provides higher-rank concepts without multilingual
vernacular tables in the pinned export. This module loads the committed
`higher_taxon_names.json` asset so orders, families, classes, phyla, and kingdoms
render in English and all localized UI languages, while filtering out model
placeholder labels such as "Passeriformes Order" or "Parus species".
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Mapping, Optional

from app.services.species_names import DEFAULT_LANGUAGE, normalize_language

DEFAULT_HIGHER_NAMES_PATH = Path(__file__).resolve().parent.parent / "assets" / "higher_taxon_names.json"

SUPPORTED_LOCALES: tuple[str, ...] = ("en", "de", "es", "fr", "it", "ja", "pt", "ru", "zh")

#: Rank suffixes that model taxonomies (such as SpeciesNet) append to a Latin name
#: when they have no real vernacular name for a taxon.
_PLACEHOLDER_SUFFIXES: tuple[str, ...] = (
    "species",
    "genus",
    "family",
    "order",
    "class",
    "phylum",
    "kingdom",
)


def is_placeholder_vernacular(name: Optional[str], scientific_name: str) -> bool:
    """True when `name` is just "<scientific_name> <rank>" rather than a common name."""
    if not name or not scientific_name:
        return False
    folded_name = " ".join(name.casefold().split())
    folded_sci = " ".join(scientific_name.casefold().split())
    if not folded_name or not folded_sci:
        return False
    return any(folded_name == f"{folded_sci} {suffix}" for suffix in _PLACEHOLDER_SUFFIXES)


@lru_cache(maxsize=4)
def load_higher_taxon_names(path: Optional[Path] = None) -> dict[str, dict[str, dict[str, str]]]:
    """Load `{rank: {scientific_name: {lang: name}}}` from the bundled asset."""
    target = path or DEFAULT_HIGHER_NAMES_PATH
    if not target.is_file():
        return {}
    payload = json.loads(target.read_text(encoding="utf-8"))
    raw = payload.get("taxa") if isinstance(payload, dict) else None
    if not isinstance(raw, dict):
        return {}
    result: dict[str, dict[str, dict[str, str]]] = {}
    for rank, entries in raw.items():
        if not isinstance(entries, dict):
            continue
        rank_key = str(rank).strip().lower()
        bucket: dict[str, dict[str, str]] = {}
        for scientific, names in entries.items():
            if not isinstance(names, dict):
                continue
            cleaned = {
                normalize_language(lang): str(value).strip()
                for lang, value in names.items()
                if isinstance(value, str) and value.strip()
            }
            if cleaned:
                bucket[str(scientific).strip()] = cleaned
        if bucket:
            result[rank_key] = bucket
    return result


@lru_cache(maxsize=4)
def _casefold_index(path: Optional[Path] = None) -> dict[tuple[str, str], Mapping[str, str]]:
    catalog = load_higher_taxon_names(path)
    index: dict[tuple[str, str], Mapping[str, str]] = {}
    for rank, entries in catalog.items():
        for scientific, names in entries.items():
            index[(rank, scientific.casefold())] = names
    return index


def higher_taxon_name(
    rank: str,
    scientific_name: str,
    language: Optional[str],
    *,
    fallback_english: bool = False,
    path: Optional[Path] = None,
) -> Optional[str]:
    """Curated common name for a higher-rank taxon in `language` (or English if requested)."""
    if not rank or not scientific_name or rank.strip().lower() == "species":
        return None
    names = _casefold_index(path).get((rank.strip().lower(), scientific_name.strip().casefold()))
    if not names:
        return None
    tag = normalize_language(language)
    found = names.get(tag)
    if found:
        return found
    if fallback_english:
        return names.get(DEFAULT_LANGUAGE)
    return None


def higher_taxon_all_names(
    rank: str,
    scientific_name: str,
    *,
    path: Optional[Path] = None,
) -> dict[str, str]:
    """Every curated localized name recorded for a higher-rank taxon."""
    if not rank or not scientific_name or rank.strip().lower() == "species":
        return {}
    names = _casefold_index(path).get((rank.strip().lower(), scientific_name.strip().casefold()))
    return dict(names) if names else {}
