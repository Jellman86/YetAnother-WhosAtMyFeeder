"""Bind a model's output index to a taxon.

Every iNaturalist-derived model already carries the scientific name in its own
label, so this mapping is derivable from the model's own file with no external
source and no licence question. That takes the flagship model from the 57.9% a
redistributable name list can cover to every one of its 10,000 outputs.

It is built once from the label file at install, in the same step that verifies
`labels_sha256`, rather than read from that file on every detection. A label file
altered after download can then no longer put wrong species into history.

Keyed on the label file's digest rather than a model name: a republished model
with corrected labels is a different artifact and gets its own mapping.
"""

from __future__ import annotations

import os
import re
import unicodedata
import sqlite3
import threading
from pathlib import Path
from typing import Iterable, Mapping, Optional, Sequence

import structlog

log = structlog.get_logger()

#: `04815_Animalia_Chordata_Aves_Passeriformes_Paridae_Cyanistes_caeruleus`
_HIERARCHY = re.compile(r"^\d+(?:_[A-Za-z\-]+)+$")
#: `Genus species`. This shape cannot separate `Cyanistes caeruleus` from
#: `African crake`, so it is honoured only when the artifact declares that its
#: label file holds scientific names. Tested against the real label files, a
#: word-list of adjectives claimed 198 common names as scientific, and a
#: statistical discriminator separated the files by only a factor of two.
#: Neither is worth shipping when the alternative is to say so and resolve by
#: lookup instead.
#: The multiplication sign marks a hybrid epithet, such as Malus ×domestica.
_BINOMIAL = re.compile(r"^(?P<genus>[A-Z][a-z]+)\s+(?P<epithet>×?[a-z][a-z-]+)$")

#: Every label grammar an artifact may declare. The registry declares one per
#: artifact; the shape of a line is never trusted to reveal it. The NABirds
#: files are the proof: `Lesser Goldfinch (Female/juvenile)` matches the paired
#: shape exactly, and reading it that way records a common name as a
#: scientific one.
LABEL_FORMATS = frozenset(
    {
        "scientific_hierarchy",
        "scientific_binomial",
        "scientific_paired_common",
        "common_name",
        "detector_classes",
    }
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS model_taxon_map (
    model_key       TEXT NOT NULL,
    output_index    INTEGER NOT NULL,
    scientific_name TEXT NOT NULL,
    source_label    TEXT NOT NULL,
    PRIMARY KEY (model_key, output_index)
);
CREATE TABLE IF NOT EXISTS model_taxon_coverage (
    model_key TEXT PRIMARY KEY,
    labels    INTEGER NOT NULL,
    mapped    INTEGER NOT NULL
);
"""


def _split_paired(text: str) -> Optional[tuple[str, str]]:
    """Split `left (right)` in linear time without backtracking regexes."""
    if not text or not text.endswith(")"):
        return None
    open_idx = text.find("(")
    if open_idx <= 0:
        return None
    left = text[:open_idx]
    if ")" in left:
        return None
    scientific = left.strip()
    if not scientific:
        return None
    common = text[open_idx + 1 : -1]
    if not common or "\n" in common:
        return None
    return scientific, common


def _strip_trailing_parenthetical(name: str) -> str:
    """Drop a single trailing `(...)` qualifier in linear time."""
    rstripped = name.rstrip()
    if not rstripped.endswith(")"):
        return name
    open_idx = rstripped.rfind("(")
    if open_idx < 0:
        return name
    if ")" in rstripped[open_idx + 1 : -1]:
        return name
    return rstripped[:open_idx].rstrip()


def scientific_name_from_label(label: Optional[str], *, label_format: Optional[str] = None) -> Optional[str]:
    """Read the scientific name out of a model label, or None if it carries none.

    The declared `label_format` decides how a line is read. Without a
    declaration (a model outside the registry) only two shapes are read: the
    iNaturalist hierarchy, which a common name cannot take, and the paired
    form when its left half is binomial-shaped. The bare paired shape alone
    proves nothing — the NABirds files showed `Lesser Goldfinch
    (Female/juvenile)` wearing it, and `Lesser Goldfinch` is not a scientific
    name — but `Haemorhous cassinii (Cassin's Finch)` announces itself by its
    lowercase epithet, and sideloaded Coral-style models rely on it.

    None is the honest answer everywhere else — including an unknown declared
    format, where guessing would defeat the declaration — and the caller
    resolves that label against a taxonomy instead.
    """
    if not isinstance(label, str):
        return None
    text = label.strip()
    if not text:
        return None

    if label_format is None:
        if _HIERARCHY.match(text):
            return _hierarchy_scientific(text)
        paired = _split_paired(text)
        if paired:
            left, _ = paired
            if _BINOMIAL.match(left):
                return left
        return None

    if label_format == "scientific_hierarchy":
        if _HIERARCHY.match(text):
            return _hierarchy_scientific(text)
        return None

    if label_format == "scientific_paired_common":
        paired = _split_paired(text)
        if paired:
            return paired[0]
        return None

    if label_format == "scientific_binomial":
        binomial = _BINOMIAL.match(text)
        if binomial:
            return f"{binomial.group('genus')} {binomial.group('epithet')}"
        return None

    return None


def capture_scientific_name(
    taxonomy: Optional[Mapping[str, object]],
    label: Optional[str],
    *,
    label_format: Optional[str],
) -> Optional[str]:
    """The scientific name a new capture may store, or None when none is known.

    Known means the lookup resolved it, or the producing model's label encodes it.
    A lookup that missed hands back the searched text, and one that timed out or
    failed hands back nothing; neither makes a common name scientific. Storing
    the label there instead would split the capture from its species' visits,
    raise a catalogue mismatch, and stop the identity repair from ever filling
    the real name in (#1166).

    `label` is None when the name was borrowed from Frigate rather than read by
    the model. A declared hierarchy model's labels reach a capture already
    shortened to `Genus species` by the classifier, so that shape is read too.
    """
    if taxonomy and not taxonomy.get("is_not_found"):
        resolved = str(taxonomy.get("scientific_name") or "").strip()
        if resolved:
            return resolved
    if label_format == "scientific_hierarchy":
        return scientific_name_from_label(label, label_format=label_format) or scientific_name_from_label(
            label, label_format="scientific_binomial"
        )
    return scientific_name_from_label(label, label_format=label_format)


def _hierarchy_scientific(text: str) -> Optional[str]:
    parts = text.split("_")
    if len(parts) < 3:
        return None
    genus, species = parts[-2], parts[-1]
    if not genus or not species:
        return None
    return f"{genus[:1].upper()}{genus[1:]} {species.lower()}"


_APOSTROPHES = str.maketrans("", "", "'\u2019")
_HYPHENS = re.compile(r"[-\u2010-\u2015]")
# American spellings the bird models are trained on, against the British ones IOC
# publishes. Whole words only: `Grayling` is a fish, not a grey anything.
_SPELLINGS = (
    (re.compile(r"\bgray\b"), "grey"),
    (re.compile(r"\bgrayish\b"), "greyish"),
    (re.compile(r"\bmustached\b"), "moustached"),
    (re.compile(r"\b(bi|multi|tri|uni|versi)?colored\b"), r"\1coloured"),
)
#: Explicit interspecific hybrid cross (`Genus epithet × epithet`, including the
#: literal `\xd7` escape used by Coral's iNaturalist bird label file). Deliberately
#: requires whitespace on both sides of the cross so botanical hybrid epithets like
#: `Malus ×domestica` remain binomial species labels.
_INTERSPECIFIC_HYBRID = re.compile(r"^[A-Z][a-z]+\s+[a-z][a-z-]+\s+(?:\u00d7|\\xd7)\s+[a-z][a-z-]+(?:\s*\(.*\))?$")


def is_interspecific_hybrid_label(label: Optional[str]) -> bool:
    """Whether a label explicitly names an interspecific hybrid cross."""
    if not isinstance(label, str):
        return False
    return bool(_INTERSPECIFIC_HYBRID.match(label.strip()))


def paired_common_name(label: Optional[str]) -> Optional[str]:
    """The bracketed half of a paired label, or None when there is no pair.

    Says nothing about whether that half is a common name: `Cassin's Finch`
    and `Female/juvenile` both live there. The caller decides by looking the
    text up, never by its shape.
    """
    if not isinstance(label, str):
        return None
    paired = _split_paired(label.strip())
    if not paired:
        return None
    return paired[1].strip() or None


def normalize_common_name(name: str) -> str:
    """Fold a common name to the form two sources can be compared in.

    Drops a trailing qualifier, apostrophes, and case, and collapses runs of
    whitespace, so `Cassin\u2019s Finch` and `Cassins finch` meet. A hyphen counts
    as a space and the American spelling of a colour counts as the British one, so
    `Western Screech-Owl` meets IOC's `Western Screech Owl` and `Gray Catbird` meets
    its `Grey Catbird`. Deliberately conservative: it never reorders or drops words,
    because `Great Grey Owl` and `Grey Great Owl` are not the same claim, and it
    folds spellings only as whole words, because `Grayling` is a fish. Accents fold
    too, so a label that lost them still finds `Kr\u00fcper\u2019s Nuthatch`.
    """
    stripped = _strip_trailing_parenthetical(name)
    decomposed = unicodedata.normalize("NFKD", stripped.translate(_APOSTROPHES).casefold())
    unaccented = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    folded = _HYPHENS.sub(" ", unaccented)
    for pattern, replacement in _SPELLINGS:
        folded = pattern.sub(replacement, folded)
    return " ".join(folded.split())


# Words too common to count as agreement between two bird names on their own.
_FILLER_WORDS = frozenset(
    {"common", "northern", "southern", "eastern", "western", "great", "greater", "lesser", "american", "european"}
)
_TRINOMIAL = re.compile(r"^([A-Z][a-z]+) ([a-z]+) ([a-z]+)(?:\s*\((.*)\))?$")


def subspecies_candidates(label: str) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """The two readings of a trinomial, and the common name the label carries.

    Returns `(elevated, parent, common)`. A trinomial can mean either the species
    IOC now recognises in its own right, `Anas crecca carolinensis` being IOC's
    `Anas carolinensis`, or a subspecies of its parent. Dropping the third epithet
    without checking would file an American Green-winged Teal as a Eurasian Teal.
    `elevated` is None when the third epithet repeats the second, which names no
    distinct species. The common name is taken to the end of the label, because
    `Circus cyaneus hudsonius (Northern Harrier (American))` nests its brackets and
    a non-greedy read would return nothing and silently lose the corroboration.
    """
    if not isinstance(label, str):
        return (None, None, None)
    match = _TRINOMIAL.match(label.strip())
    if not match:
        return (None, None, None)
    genus, species, subspecies, common = match.groups()
    elevated = f"{genus} {subspecies}" if subspecies != species else None
    return (elevated, f"{genus} {species}", (common or "").strip() or None)


def corroborates(catalogue_name: str, label_common_name: Optional[str]) -> bool:
    """Whether the catalogue's name for a species backs up the label's own name.

    Genus plus a subspecies epithet can land on an unrelated species, so the
    elevated reading is only taken when both names share a word that carries
    meaning. `Common` and `Northern` are shared by hundreds of birds and settle
    nothing on their own.
    """
    if not label_common_name:
        return False
    left = {w for w in normalize_common_name(catalogue_name).split() if w not in _FILLER_WORDS}
    right = {w for w in normalize_common_name(label_common_name).split() if w not in _FILLER_WORDS}
    return bool(left & right)


_GENUS_EPITHET = re.compile(r"^([A-Z][a-z]+) ([a-z]+)\b")


def shares_specific_epithet(label: str, catalogue_scientific_name: Optional[str]) -> bool:
    """Whether a label's scientific name and the catalogue's differ only by genus.

    IOC moves species between genera, so `Anas strepera` is now `Mareca strepera`
    and the label's scientific name resolves to nothing while its common name is
    still current. The epithet surviving the move is what separates a reassignment
    from two unrelated birds that happen to share an English name, so a label with
    no scientific half corroborates nothing.
    """
    if not isinstance(label, str) or not catalogue_scientific_name:
        return False
    if paired_common_name(label) is None:
        return False
    left = _GENUS_EPITHET.match(label.strip())
    right = _GENUS_EPITHET.match(catalogue_scientific_name.strip())
    if not left or not right:
        return False
    return left.group(2) == right.group(2) and left.group(1) != right.group(1)


def default_map_path() -> Path:
    configured = os.environ.get("DB_PATH")
    if configured:
        return Path(configured).expanduser().resolve().parent / "model_taxon_map.db"
    return Path("/data/model_taxon_map.db")


class ModelTaxonMap:
    """Output index to taxon, per model artifact. Never raises into naming."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self._path = Path(path) if path is not None else default_map_path()
        self._connection: Optional[sqlite3.Connection] = None
        self._lock = threading.Lock()
        self._access = threading.Lock()
        self._disabled = False

    def _parent_is_writable(self) -> bool:
        parent = self._path.parent
        return parent.is_dir() and os.access(parent, os.W_OK | os.X_OK)

    def _connect(self) -> Optional[sqlite3.Connection]:
        if self._disabled:
            return None
        if self._connection is not None:
            return self._connection
        with self._lock:
            if self._disabled:
                return None
            if self._connection is not None:
                return self._connection
            if not self._path.exists() and not self._parent_is_writable():
                log.info("Model taxon map unavailable; naming will use label text", path=str(self._path))
                self._disabled = True
                return None
            try:
                connection = sqlite3.connect(self._path, check_same_thread=False)
                connection.row_factory = sqlite3.Row
                connection.executescript(SCHEMA)
                connection.commit()
            except sqlite3.Error as error:
                log.warning("Model taxon map unusable; naming will use label text", error=str(error))
                self._disabled = True
                return None
            self._connection = connection
            return connection

    def build(
        self,
        model_key: str,
        labels: Sequence[str] | Iterable[str],
        *,
        label_format: Optional[str] = None,
    ) -> int:
        """Derive and store the mapping for one model artifact.

        The index is the label's position in the file, including labels that
        yield no scientific name, so a gap never shifts everything after it.
        """
        key = str(model_key or "").strip()
        if not key:
            return 0
        connection = self._connect()
        if connection is None:
            return 0

        ordered = list(labels)
        rows = []
        for index, label in enumerate(ordered):
            scientific = scientific_name_from_label(label, label_format=label_format)
            if scientific:
                rows.append((key, index, scientific, str(label).strip()))

        try:
            with self._access:
                connection.execute("DELETE FROM model_taxon_map WHERE model_key = ?", (key,))
                connection.executemany(
                    "INSERT INTO model_taxon_map (model_key, output_index, scientific_name, source_label)"
                    " VALUES (?, ?, ?, ?)",
                    rows,
                )
                connection.execute(
                    "INSERT INTO model_taxon_coverage (model_key, labels, mapped) VALUES (?, ?, ?)"
                    " ON CONFLICT (model_key) DO UPDATE SET labels = excluded.labels, mapped = excluded.mapped",
                    (key, len(ordered), len(rows)),
                )
                connection.commit()
        except sqlite3.Error as error:
            log.warning("Could not store model taxon map", model_key=key, error=str(error))
            return 0

        log.info("Model taxon map built", model_key=key, labels=len(ordered), mapped=len(rows))
        return len(rows)

    def add(self, model_key: str, entries: Sequence[tuple[int, str]], *, source: str = "label") -> int:
        """Add mappings for indices that have none, leaving existing ones alone.

        The label file is the better authority, so a row it supplied is never
        replaced by one resolved from a common name.
        """
        key = str(model_key or "").strip()
        if not key:
            return 0
        connection = self._connect()
        if connection is None:
            return 0

        rows = [
            (key, int(index), str(scientific).strip(), source)
            for index, scientific in entries
            if isinstance(index, int) and index >= 0 and str(scientific or "").strip()
        ]
        if not rows:
            return 0

        try:
            with self._access:
                connection.executemany(
                    "INSERT INTO model_taxon_map (model_key, output_index, scientific_name, source_label)"
                    " VALUES (?, ?, ?, ?) ON CONFLICT (model_key, output_index) DO NOTHING",
                    rows,
                )
                connection.execute(
                    "UPDATE model_taxon_coverage SET mapped ="
                    " (SELECT COUNT(*) FROM model_taxon_map WHERE model_key = ?) WHERE model_key = ?",
                    (key, key),
                )
                connection.commit()
        except sqlite3.Error as error:
            log.warning("Could not extend model taxon map", model_key=key, error=str(error))
            return 0
        return len(rows)

    def lookup(self, model_key: str, output_index: int) -> Optional[str]:
        key = str(model_key or "").strip()
        if not key or not isinstance(output_index, int) or output_index < 0:
            return None
        connection = self._connect()
        if connection is None:
            return None
        try:
            with self._access:
                row = connection.execute(
                    "SELECT scientific_name FROM model_taxon_map WHERE model_key = ? AND output_index = ?",
                    (key, output_index),
                ).fetchone()
        except sqlite3.Error as error:
            log.warning("Model taxon map lookup failed", error=str(error))
            return None
        return row["scientific_name"] if row else None

    def has(self, model_key: str) -> bool:
        return self.coverage(model_key)["labels"] > 0

    def coverage(self, model_key: str) -> dict[str, object]:
        key = str(model_key or "").strip()
        connection = self._connect()
        if connection is None or not key:
            return {"labels": 0, "mapped": 0, "complete": False}
        try:
            with self._access:
                row = connection.execute(
                    "SELECT labels, mapped FROM model_taxon_coverage WHERE model_key = ?", (key,)
                ).fetchone()
        except sqlite3.Error:
            return {"labels": 0, "mapped": 0, "complete": False}
        if not row:
            return {"labels": 0, "mapped": 0, "complete": False}
        labels = int(row["labels"])
        mapped = int(row["mapped"])
        return {"labels": labels, "mapped": mapped, "complete": labels > 0 and mapped == labels}


model_taxon_map = ModelTaxonMap()
