"""Names for the species counted in a capture, as the visit's own name is shown.

A counted bird stores the classifier's label, usually a scientific name. Rows that list the
species in a capture need the reader's common name beside it, so each label is resolved
through the catalogue once per page. An unresolved label keeps no names and the row falls
back to the label itself.
"""

from __future__ import annotations

from typing import Iterable, Mapping, Optional

from app.config import settings
from app.services.localized_names import localized_names as localized_name_store
from app.services.model_output_mapping import model_output_mapping
from app.services.model_taxon_map import scientific_name_from_label
from app.services.species_catalog_resolver import SpeciesCatalogResolver, species_catalog_resolver
from app.services.species_names import (
    SpeciesIdentityNames,
    SpeciesNameLookup,
    normalize_language,
    species_name_lookup,
    vernacular_case,
)
from app.services.species_reference import species_reference
from app.utils.canonical_species import should_hide_species_label

_SQLITE_IN_CHUNK_SIZE = 500


def summary_labels(summaries: Mapping[str, dict]) -> list[str]:
    """Every distinct species label across the summaries, once, in a stable order."""
    labels: dict[str, str] = {}
    for summary in summaries.values():
        for entry in summary.get("species", []):
            label = str(entry.get("species") or "").strip()
            if label:
                labels.setdefault(label.casefold(), label)
    return sorted(labels.values(), key=str.casefold)


def resolve_label_names(
    labels: Iterable[str],
    language: Optional[str],
    *,
    resolver: SpeciesCatalogResolver = species_catalog_resolver,
    lookup: SpeciesNameLookup = species_name_lookup,
) -> dict[str, SpeciesIdentityNames]:
    """Catalogue names keyed by casefolded label. Synchronous: run it off the event loop."""
    identities: dict[str, int] = {}
    for label in labels:
        species_id, _status = resolver.resolve_scientific_name(label)
        if species_id is not None:
            identities[label.casefold()] = species_id
    names = lookup.resolve(identities.values(), language=language)
    resolved: dict[str, SpeciesIdentityNames] = {}
    for key, species_id in identities.items():
        found = names.get(species_id)
        if found:
            display = vernacular_case(found.display) if found.display else None
            resolved[key] = SpeciesIdentityNames(display=display, scientific=found.scientific, species_id=species_id)
    return resolved


def name_summaries(summaries: Mapping[str, dict], names: Mapping[str, SpeciesIdentityNames]) -> dict[str, dict]:
    """Copies of the summaries with each species' names and catalogue id beside its label."""
    named: dict[str, dict] = {}
    for event, summary in summaries.items():
        species = []
        for entry in summary.get("species", []):
            found = names.get(str(entry.get("species") or "").strip().casefold())
            species.append(
                {
                    **entry,
                    "common_name": found.display if found else None,
                    "scientific_name": found.scientific if found else None,
                    "species_id": found.species_id if found else None,
                }
            )
        named[event] = {**summary, "species": species}
    return named


def reading_lookup_label(label: str) -> str:
    """The name a reading is looked up by: the scientific name its label carries, else the label."""
    return scientific_name_from_label(label) or label.strip()


def _resolve_reading_scientific_name(label: str) -> tuple[str | None, str | None]:
    """Resolve a raw reading label locally to ``(scientific_name, fallback_english_common)``."""
    cleaned = label.strip()
    if not cleaned or should_hide_species_label(cleaned):
        return None, None
    scientific = scientific_name_from_label(cleaned) or model_output_mapping.resolve_taxon(cleaned)
    if scientific:
        return scientific, None
    ref = species_reference.lookup(cleaned)
    if ref and ref.get("scientific_name"):
        common = str(ref["common_name"]).strip() if ref.get("common_name") else None
        return str(ref["scientific_name"]).strip(), common or None
    return None, None


def resolve_reading_names(
    readings: Iterable[tuple[str, int | None]],
    language: str,
    *,
    resolver: SpeciesCatalogResolver = species_catalog_resolver,
    lookup: SpeciesNameLookup = species_name_lookup,
) -> dict[tuple[str, int | None], SpeciesIdentityNames]:
    """Name a page of readings in one batch, including common-name-only model outputs."""
    tag = normalize_language(language)
    catalog_loaded = resolver.ensure_loaded()
    identities: dict[tuple[str, int | None], int] = {}
    fallback_sci: dict[tuple[str, int | None], tuple[str, str | None]] = {}

    for label, index in readings:
        cleaned = str(label or "").strip()
        if not cleaned or should_hide_species_label(cleaned):
            continue
        species_id: int | None = None
        if catalog_loaded:
            species_id = resolver.cached_species_id_for_recorded_output(index, cleaned)
            if species_id is None:
                species_id = resolver.cached_species_id_for_name(reading_lookup_label(cleaned))
        if species_id is not None:
            identities[(label, index)] = species_id
            continue

        sci, ref_en_common = _resolve_reading_scientific_name(cleaned)
        if not sci:
            continue
        if catalog_loaded:
            species_id = resolver.cached_species_id_for_name(sci)
            if species_id is not None:
                identities[(label, index)] = species_id
                fallback_sci[(label, index)] = (sci, ref_en_common)
                continue
        fallback_sci[(label, index)] = (sci, ref_en_common)

    resolved: dict[tuple[str, int | None], SpeciesIdentityNames] = {}
    needs_local_non_en: dict[tuple[str, int | None], tuple[str, str | None, int | None]] = {}

    if identities:
        catalog_ids = sorted(set(identities.values()))
        names: dict[int, object] = {}
        for start in range(0, len(catalog_ids), _SQLITE_IN_CHUNK_SIZE):
            chunk = catalog_ids[start : start + _SQLITE_IN_CHUNK_SIZE]
            names.update(lookup.resolve(chunk, language=tag))
        language_names_fn = getattr(lookup, "language_names", None)
        lang_names: dict[int, object] = {}
        if tag != "en" and callable(language_names_fn):
            for start in range(0, len(catalog_ids), _SQLITE_IN_CHUNK_SIZE):
                chunk = catalog_ids[start : start + _SQLITE_IN_CHUNK_SIZE]
                lang_names.update(language_names_fn(chunk, language=tag))
        for key, species_id in identities.items():
            found = names.get(species_id)
            if not found:
                # Preserve fallback_sci entry if the catalogue lookup missed this id.
                continue
            fallback_sci.pop(key, None)
            if tag != "en" and callable(language_names_fn):
                lang_entry = lang_names.get(species_id)
                if (lang_entry is None or not lang_entry.in_language) and found.scientific:
                    needs_local_non_en[key] = (found.scientific, found.display, species_id)
                    continue
            resolved[key] = SpeciesIdentityNames(
                display=found.display,
                scientific=found.scientific,
                species_id=species_id,
            )

    for key, (sci, ref_en_common) in fallback_sci.items():
        if tag != "en":
            needs_local_non_en[key] = (sci, ref_en_common, None)
        else:
            common = ref_en_common
            if not common:
                ref = species_reference.lookup(sci)
                if ref and ref.get("common_name"):
                    common = str(ref["common_name"]).strip() or None
            resolved[key] = SpeciesIdentityNames(display=common or sci, scientific=sci, species_id=None)

    if needs_local_non_en:
        sci_by_key = {sci.strip().casefold(): sci.strip() for sci, _fallback, _sid in needs_local_non_en.values()}
        localized_by_sci: dict[str, str] = {}

        configured = settings.ebird.locale
        ebird_locale = configured if normalize_language(configured) == tag else tag
        sci_values = list(sci_by_key.values())
        for start in range(0, len(sci_values), _SQLITE_IN_CHUNK_SIZE):
            chunk = sci_values[start : start + _SQLITE_IN_CHUNK_SIZE]
            ebird_hits = localized_name_store.lookup_many(chunk, ebird_locale)
            for sci_key, localized in ebird_hits.items():
                if localized:
                    localized_by_sci[sci_key] = localized

        still_missing = [sci_text for sci_key, sci_text in sci_by_key.items() if sci_key not in localized_by_sci]
        if still_missing:
            ref_hits = species_reference.localized_names_many(still_missing, tag)
            for sci_key, localized in ref_hits.items():
                if localized:
                    localized_by_sci[sci_key] = localized

        for key, (sci, fallback_display, species_id) in needs_local_non_en.items():
            sci_key = sci.strip().casefold()
            display = localized_by_sci.get(sci_key) or fallback_display
            if not display:
                ref = species_reference.lookup(sci)
                if ref and ref.get("common_name"):
                    display = str(ref["common_name"]).strip() or None
            resolved[key] = SpeciesIdentityNames(
                display=display or sci,
                scientific=sci,
                species_id=species_id,
            )

    return resolved


def reading_names(
    label: str,
    score: float,
    found: SpeciesIdentityNames | None,
    *,
    stored_scientific: Optional[str] = None,
    stored_common: Optional[str] = None,
    known_common_name: Optional[str] = None,
) -> dict:
    """A reading the catalogue cannot name keeps its stored names, with the label as a fallback.

    `known_common_name` is the name the rest of the app already shows this species by: the owner's
    rename, else the taxonomy cache's name, which can differ from the catalogue's.
    """
    if found:
        common = known_common_name or (vernacular_case(found.display) if found.display else None)
        return {"label": label, "scientific_name": found.scientific, "common_name": common, "score": score}
    common = known_common_name or stored_common
    return {"label": label, "scientific_name": stored_scientific, "common_name": common, "score": score}
