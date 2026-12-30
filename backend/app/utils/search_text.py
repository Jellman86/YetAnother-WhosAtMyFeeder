"""Pure text normalisation and ranking helpers for taxonomy and Explorer search."""

from __future__ import annotations

import re
import unicodedata

_SEPARATORS = re.compile(r"[\s\-_.,;:'’()/]+")


def normalize_search_text(value: str) -> str:
    """Case, accents and separators set aside, so "Mésange-charbonnière" is typed as "mesange charbonniere"."""
    decomposed = unicodedata.normalize("NFKD", value)
    bare = "".join(character for character in decomposed if not unicodedata.combining(character))
    return " ".join(_SEPARATORS.sub(" ", bare.casefold()).split())


def match_strength_normalized(query: str, normalized: str) -> int | None:
    """0 for the whole name, 1 for its start, 2 for the start of a later word, 3 anywhere; None for no match."""
    if not normalized or not query or query not in normalized:
        return None
    if normalized == query:
        return 0
    if normalized.startswith(query):
        return 1
    if f" {query}" in f" {normalized}":
        return 2
    return 3


def match_strength(query: str, name: str) -> int | None:
    """0 for the whole name, 1 for its start, 2 for the start of a later word, 3 anywhere; None for no match."""
    return match_strength_normalized(query, normalize_search_text(name))
