"""Durable per-bird observations attached to one Frigate capture."""

from collections.abc import Iterable
from datetime import datetime
import asyncio
import json

import aiosqlite

from app.services.bird_observation_selection import BirdObservation, BirdObservationSelection
from app.utils.canonical_species import should_hide_species_label
from app.utils.species_aliases import looks_like_scientific_name
from app.config import settings
from app.services.counted_bird_identity import resolve_bird_identities, species_aliases_from_taxonomy
from app.services.species_catalog_resolver import species_catalog_resolver
from app.services.species_names import species_name_lookup
from app.services.species_reference import species_reference
from app.repositories.species_repository import SpeciesRepository

SUMMARY_EVENT_PAGE_SIZE = 400


def _resolve_catalogue_and_reference_names(
    labels: list[str],
    language: str,
) -> dict[str, tuple[str | None, str | None]]:
    """Offline fallback for scientific labels missing from taxonomy_cache (e.g. synonyms like Corvus monedula)."""
    resolved: dict[str, tuple[str | None, str | None]] = {}
    species_id_by_label: dict[str, int] = {}
    for label in labels:
        if not looks_like_scientific_name(label):
            continue
        species_id, status = species_catalog_resolver.resolve_scientific_name(label)
        if status == "resolved" and species_id is not None:
            species_id_by_label[label] = species_id

    if species_id_by_label:
        catalogue_names = species_name_lookup.resolve(species_id_by_label.values(), language=language)
        for label, species_id in species_id_by_label.items():
            entry = catalogue_names.get(species_id)
            if entry and (entry.display or entry.scientific):
                common = (
                    entry.display
                    if entry.display and entry.display.casefold() != (entry.scientific or "").casefold()
                    else None
                )
                resolved[label] = (entry.scientific, common)

    for label in labels:
        existing = resolved.get(label)
        if existing and existing[1]:
            continue
        if not looks_like_scientific_name(label):
            continue
        ref = species_reference.lookup(label, language)
        if ref:
            sci = ref.get("scientific_name") or (existing[0] if existing else None)
            common = ref.get("common_name") or (existing[1] if existing else None)
            if sci or common:
                resolved[label] = (sci, common)
    return resolved


async def resolve_display_names_for_labels(
    db: aiosqlite.Connection | object,
    labels: Iterable[str | None],
    language: str = "en",
) -> dict[str, tuple[str | None, str | None]]:
    """Resolve raw classifier/species labels to (scientific_name, common_name) without network I/O."""
    unique_labels = list(
        dict.fromkeys(
            text
            for raw in labels
            if isinstance(raw, str) and (text := raw.strip()) and not should_hide_species_label(text)
        )
    )
    if not unique_labels:
        return {}

    resolved: dict[str, tuple[str | None, str | None]] = {}
    if isinstance(db, aiosqlite.Connection):
        taxonomy = SpeciesRepository(db)
        for label in unique_labels:
            if not looks_like_scientific_name(label):
                continue
            hit = await taxonomy.lookup_taxonomy(label, language)
            if hit:
                scientific, common, _ = hit
                if scientific or common:
                    resolved[label] = (scientific, common)

    unresolved = [label for label in unique_labels if not (resolved.get(label) and resolved[label][1])]
    if unresolved:
        fallback = await asyncio.to_thread(_resolve_catalogue_and_reference_names, unresolved, language)
        for label, (sci, common) in fallback.items():
            prev_sci, prev_common = resolved.get(label, (None, None))
            resolved[label] = (prev_sci or sci, prev_common or common)

    return resolved


def events_condition(alias: str, events: list[str]) -> tuple[str, list[str]]:
    """A capture is one of these events; the list travels as one bound JSON value."""
    return f"{alias}.frigate_event IN (SELECT value FROM json_each(?))", [json.dumps(events)]


class BirdObservationRepository:
    def __init__(self, db: aiosqlite.Connection) -> None:
        self.db = db

    async def list_for_event(self, frigate_event: str) -> list[dict]:
        async with self.db.execute(
            """SELECT id, frigate_event, bird_index, candidate_id, clip_variant, frame_index,
                      crop_box_json, detector_confidence, species, classifier_label,
                      classifier_score, manual_species, is_hidden
               FROM bird_observations WHERE frigate_event = ? ORDER BY bird_index""",
            (frigate_event,),
        ) as cursor:
            rows = await cursor.fetchall()
        return [
            {
                "id": row[0],
                "frigate_event": row[1],
                "bird_index": row[2],
                "candidate_id": row[3],
                "clip_variant": row[4],
                "frame_index": row[5],
                "crop_box": json.loads(row[6]),
                "detector_confidence": row[7],
                "species": row[8],
                "classifier_label": row[9],
                "classifier_score": row[10],
                "manual_species": bool(row[11]),
                "is_hidden": bool(row[12]),
            }
            for row in rows
        ]

    async def replace_generated(self, frigate_event: str, selection: BirdObservationSelection) -> bool:
        """Replace one analyzed frame; an empty retry never erases counted history."""
        if (
            selection.ambiguity_reason
            or not selection.birds
            or selection.clip_variant is None
            or selection.frame_index is None
        ):
            return False
        try:
            if self.db.in_transaction:
                # Repository callers may already own a write transaction. Reserve
                # writes without nesting BEGIN or releasing that caller's work.
                await self.db.execute("UPDATE bird_observations SET id = id WHERE 0")
            else:
                await self.db.execute("BEGIN IMMEDIATE")
            changed = await self._replace_generated_locked(frigate_event, selection)
            await self.db.commit()
            return changed
        except BaseException:
            await self.db.rollback()
            raise

    async def _replace_generated_locked(self, frigate_event: str, selection: BirdObservationSelection) -> bool:
        if selection.ambiguity_reason:
            return False
        existing = await self.list_for_event(frigate_event)
        manually_reviewed = [bird for bird in existing if bird["manual_species"] or bird["is_hidden"]]
        if manually_reviewed and any(
            bird["clip_variant"] != selection.clip_variant or bird["frame_index"] != selection.frame_index
            for bird in manually_reviewed
        ):
            return False

        # Resolve every location together: an owner-reviewed box must not steal
        # a weaker overlap before another generated box gets its exact match.
        weights = [[self._association_score(old, bird, selection) for old in existing] for bird in selection.birds]
        assignment = self._maximum_weight_assignment(weights)
        total_score = sum(
            weights[index][old_index] for index, old_index in enumerate(assignment) if old_index is not None
        )
        for index, old_index in enumerate(assignment):
            if old_index is None or not (existing[old_index]["manual_species"] or existing[old_index]["is_hidden"]):
                continue
            # Equal global alternatives cannot identify which physical bird owns
            # the correction. Keep this frame intact instead of guessing or duplicating it.
            alternative_weights = [list(row) for row in weights]
            alternative_weights[index][old_index] = 0.0
            alternative = self._maximum_weight_assignment(alternative_weights)
            alternative_score = sum(
                alternative_weights[new][old] for new, old in enumerate(alternative) if old is not None
            )
            if abs(total_score - alternative_score) <= 1e-9:
                return False

        remaining = list(existing)
        rows = []
        for bird_index, bird in enumerate(selection.birds):
            old_index = assignment[bird_index]
            matched = existing[old_index] if old_index is not None else None
            reviewed = matched if matched and (matched["manual_species"] or matched["is_hidden"]) else None
            if matched is not None:
                remaining.remove(matched)
            rows.append(
                (
                    matched["id"] if matched else None,
                    frigate_event,
                    bird_index,
                    bird.candidate_id,
                    selection.clip_variant,
                    selection.frame_index,
                    json.dumps(bird.box),
                    bird.detector_confidence,
                    reviewed["species"] if reviewed and reviewed["manual_species"] else bird.species,
                    bird.classifier_label,
                    bird.classifier_score,
                    int(bool(reviewed and reviewed["manual_species"])),
                    int(bool(reviewed and reviewed["is_hidden"])),
                )
            )
        for reviewed in remaining:
            if not (reviewed["manual_species"] or reviewed["is_hidden"]):
                continue
            rows.append(
                (
                    reviewed["id"],
                    frigate_event,
                    len(rows),
                    reviewed["candidate_id"],
                    reviewed["clip_variant"],
                    reviewed["frame_index"],
                    json.dumps(reviewed["crop_box"]),
                    reviewed["detector_confidence"],
                    reviewed["species"],
                    reviewed["classifier_label"],
                    reviewed["classifier_score"],
                    int(reviewed["manual_species"]),
                    int(reviewed["is_hidden"]),
                )
            )

        retained_ids = {row[0] for row in rows if row[0] is not None}
        await self.db.executemany(
            "DELETE FROM bird_observations WHERE frigate_event = ? AND id = ?",
            [(frigate_event, old["id"]) for old in existing if old["id"] not in retained_ids],
        )
        # Free the unique per-capture indices while reranking. Keeping matched
        # IDs lets an owner edit waiting behind this transaction target its bird.
        await self.db.execute(
            "UPDATE bird_observations SET bird_index = -id - 1 WHERE frigate_event = ?", (frigate_event,)
        )
        await self.db.executemany(
            """UPDATE bird_observations
               SET bird_index = ?, candidate_id = ?, clip_variant = ?, frame_index = ?, crop_box_json = ?,
                   detector_confidence = ?, species = ?, classifier_label = ?, classifier_score = ?,
                   manual_species = ?, is_hidden = ?, updated_at = CURRENT_TIMESTAMP
               WHERE frigate_event = ? AND id = ?""",
            [(*row[2:], row[1], row[0]) for row in rows if row[0] is not None],
        )
        await self.db.executemany(
            """INSERT INTO bird_observations
               (frigate_event, bird_index, candidate_id, clip_variant, frame_index, crop_box_json,
                detector_confidence, species, classifier_label, classifier_score, manual_species, is_hidden)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [row[1:] for row in rows if row[0] is None],
        )
        return True

    @classmethod
    def _association_score(cls, old: dict, bird: BirdObservation, selection: BirdObservationSelection) -> float:
        if old["clip_variant"] != selection.clip_variant or old["frame_index"] != selection.frame_index:
            return 0.0
        left, right = old["crop_box"], bird.box
        if cls._box_overlap(left, right) < 0.4:
            return 0.0
        intersection = max(0.0, min(left[2], right[2]) - max(left[0], right[0])) * max(
            0.0, min(left[3], right[3]) - max(left[1], right[1])
        )
        union = (left[2] - left[0]) * (left[3] - left[1]) + (right[2] - right[0]) * (right[3] - right[1]) - intersection
        return intersection / union if union > 0 else 0.0

    @staticmethod
    def _maximum_weight_assignment(weights: list[list[float]]) -> list[int | None]:
        """Rectangular Hungarian assignment with a zero-weight unmatched slot per new bird."""
        count = len(weights)
        if not count:
            return []
        old_count = len(weights[0])
        column_count = old_count + count
        costs = [[-value for value in row] + [0.0] * count for row in weights]
        row_potential = [0.0] * (count + 1)
        column_potential = [0.0] * (column_count + 1)
        matched_row = [0] * (column_count + 1)
        previous = [0] * (column_count + 1)
        for row in range(1, count + 1):
            matched_row[0] = row
            column = 0
            minimum = [float("inf")] * (column_count + 1)
            used = [False] * (column_count + 1)
            while True:
                used[column] = True
                current_row = matched_row[column]
                delta, next_column = float("inf"), 0
                for candidate in range(1, column_count + 1):
                    if used[candidate]:
                        continue
                    cost = (
                        costs[current_row - 1][candidate - 1] - row_potential[current_row] - column_potential[candidate]
                    )
                    if cost < minimum[candidate]:
                        minimum[candidate] = cost
                        previous[candidate] = column
                    if minimum[candidate] < delta:
                        delta, next_column = minimum[candidate], candidate
                for candidate in range(column_count + 1):
                    if used[candidate]:
                        row_potential[matched_row[candidate]] += delta
                        column_potential[candidate] -= delta
                    else:
                        minimum[candidate] -= delta
                column = next_column
                if matched_row[column] == 0:
                    break
            while column:
                predecessor = previous[column]
                matched_row[column] = matched_row[predecessor]
                column = predecessor
        assignment = [None] * count
        for column in range(1, old_count + 1):
            row = matched_row[column]
            if row and weights[row - 1][column - 1] > 0:
                assignment[row - 1] = column - 1
        return assignment

    @staticmethod
    def _box_overlap(left: list[float], right: tuple[float, float, float, float]) -> float:
        intersection = max(0.0, min(left[2], right[2]) - max(left[0], right[0])) * max(
            0.0, min(left[3], right[3]) - max(left[1], right[1])
        )
        left_area = max(0.0, left[2] - left[0]) * max(0.0, left[3] - left[1])
        right_area = max(0.0, right[2] - right[0]) * max(0.0, right[3] - right[1])
        smaller_area = min(left_area, right_area)
        return intersection / smaller_area if smaller_area > 0 else 0.0

    async def count_visible_between(self, start: datetime, end: datetime) -> dict[str, int]:
        async with self.db.execute(
            """SELECT COUNT(CASE WHEN b.is_hidden = 0 THEN 1 END), COUNT(DISTINCT b.frigate_event)
               FROM bird_observations b JOIN detections d ON d.frigate_event = b.frigate_event
               WHERE d.detection_time >= ? AND d.detection_time < ?
                 AND COALESCE(d.is_hidden, 0) = 0
                 AND COALESCE(d.held_for_review, 0) = 0""",
            (start.isoformat(sep=" "), end.isoformat(sep=" ")),
        ) as cursor:
            row = await cursor.fetchone()
        return {"birds": int(row[0] or 0), "captures": int(row[1] or 0)}

    async def resolved_for_events(self, frigate_events: list[str]) -> dict[str, list[dict]]:
        """Resolve stored crop evidence against current parent identity in bounded batches."""
        resolved: dict[str, list[dict]] = {}
        unique_events = list(dict.fromkeys(frigate_events))
        parent_fields = (
            "category_name",
            "scientific_name",
            "common_name",
            "display_name",
            "score",
            "manual_tagged",
            "classification_input_json",
        )
        for start in range(0, len(unique_events), SUMMARY_EVENT_PAGE_SIZE):
            page = unique_events[start : start + SUMMARY_EVENT_PAGE_SIZE]
            placeholders = ",".join("?" for _ in page)
            parent_columns = ",".join(f"d.{field} AS parent_{field}" for field in parent_fields)
            async with self.db.execute(
                f"""SELECT b.*, {parent_columns},
                    (SELECT i.classification_input_json FROM detection_initial_classifications i WHERE i.detection_id=d.id) AS initial_input_json FROM bird_observations b
                    JOIN detections d ON d.frigate_event=b.frigate_event
                    WHERE b.frigate_event IN ({placeholders}) ORDER BY b.bird_index""",
                page,
            ) as cursor:
                names = [column[0] for column in cursor.description]
                rows = [dict(zip(names, row, strict=True)) for row in await cursor.fetchall()]
            birds_by_event: dict[str, list[dict]] = {}
            parents = {}
            for bird in rows:
                event = bird["frigate_event"]
                parents[event] = {field: bird.pop(f"parent_{field}") for field in parent_fields}
                initial_input = bird.pop("initial_input_json")
                if initial_input:
                    try:
                        parents[event]["initial_classification_input"] = json.loads(initial_input)
                    except ValueError:
                        pass
                raw_input = parents[event].pop("classification_input_json")
                if raw_input:
                    try:
                        parents[event]["classification_input"] = json.loads(raw_input)
                    except ValueError:
                        parents[event]["classification_input"] = {}
                bird["crop_box"] = json.loads(bird.pop("crop_box_json"))
                birds_by_event.setdefault(event, []).append(bird)
            labels = {
                str(label).strip().lower()
                for bird in rows
                for label in (bird.get("species"), bird.get("classifier_label"))
                if label and not should_hide_species_label(label)
            }
            labels.update(
                str(label).strip().lower()
                for parent in parents.values()
                for field, label in parent.items()
                if field in parent_fields[:4] and label and not should_hide_species_label(label)
            )
            aliases = await self._cached_species_aliases(sorted(labels))
            hints: dict[str, list[dict]] = {}
            async with self.db.execute(
                f"""SELECT frigate_event, clip_variant, frame_index, crop_box_json, source_mode, content_sha256 FROM snapshot_candidates
                    WHERE frigate_event IN ({placeholders}) AND source_mode IN ('frigate_hint_crop','full_frame')""",
                page,
            ) as cursor:
                for event, variant, frame, box, mode, content_hash in await cursor.fetchall():
                    hints.setdefault(event, []).append(
                        {
                            "source_mode": mode,
                            "content_sha256": content_hash,
                            "clip_variant": variant,
                            "frame_index": frame,
                            "crop_box": json.loads(box) if box else None,
                        }
                    )
            for event, birds in birds_by_event.items():
                resolved[event] = resolve_bird_identities(
                    birds,
                    hints.get(event, []),
                    parents[event],
                    threshold=settings.classification.threshold,
                    species_aliases=aliases,
                )
        return resolved

    async def _cached_species_aliases(self, labels: list[str]) -> dict[str, str | None]:
        taxonomy = []
        # One cache lookup per label batch, shared by every capture on the page.
        # Three alias columns keep each batch below SQLite's legacy bind limit.
        for start in range(0, len(labels), 250):
            batch = labels[start : start + 250]
            placeholders = ",".join("?" for _ in batch)
            async with self.db.execute(
                f"""SELECT scientific_name, common_name, manual_common_name FROM taxonomy_cache
                    WHERE LOWER(scientific_name) IN ({placeholders})
                       OR LOWER(common_name) IN ({placeholders})
                       OR LOWER(manual_common_name) IN ({placeholders})""",
                batch * 3,
            ) as cursor:
                taxonomy.extend(await cursor.fetchall())
        return species_aliases_from_taxonomy(taxonomy)

    async def multiple_species_condition(
        self,
        alias: str = "d",
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        camera: str | None = None,
        hidden_only: bool = False,
        include_hidden: bool = False,
    ) -> tuple[str, list[str]]:
        matched = await self.multiple_species_events(
            start=start, end=end, camera=camera, hidden_only=hidden_only, include_hidden=include_hidden
        )
        return events_condition(alias, matched)

    async def multiple_species_events(
        self,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        camera: str | None = None,
        hidden_only: bool = False,
        include_hidden: bool = False,
    ) -> list[str]:
        """The captures holding two or more named species, by the counted-bird display's identities.

        Only captures with at least two visible boxes need identity resolution.
        Bounded batches avoid loading historical evidence at once; no inference runs.
        """
        matched: list[str] = []
        conditions = ["b.is_hidden = 0"]
        params: list = []
        if hidden_only:
            conditions.append("d.is_hidden = 1")
        elif not include_hidden:
            conditions.append("COALESCE(d.is_hidden, 0) = 0 AND COALESCE(d.held_for_review, 0) = 0")
        for bound, operator in ((start, ">="), (end, "<=")):
            if bound is not None:
                conditions.append(f"d.detection_time {operator} ?")
                params.append(bound.isoformat(sep=" "))
        if camera:
            conditions.append("d.camera_name = ?")
            params.append(camera)
        async with self.db.execute(
            f"""SELECT b.frigate_event FROM bird_observations b
                JOIN detections d ON d.frigate_event = b.frigate_event
                WHERE {" AND ".join(conditions)} GROUP BY b.frigate_event HAVING COUNT(*) >= 2""",
            params,
        ) as cursor:
            while rows := await cursor.fetchmany(SUMMARY_EVENT_PAGE_SIZE):
                summaries = await self.summaries_for_events([row[0] for row in rows])
                matched.extend(
                    event
                    for event, summary in summaries.items()
                    if len({entry["species"].strip().casefold() for entry in summary["species"]}) >= 2
                )
        return matched

    async def named_for_event(self, event: str, language: str = "en") -> list[dict]:
        birds = (await self.resolved_for_events([event])).get(event, [])
        labels: list[str] = []
        for bird in birds:
            label = bird.get("scientific_name") or (
                bird.get("species") if looks_like_scientific_name(bird.get("species")) else None
            )
            if label and not should_hide_species_label(label):
                labels.append(str(label).strip())
            classifier_label = bird.get("classifier_label")
            if (
                isinstance(classifier_label, str)
                and classifier_label.strip()
                and not should_hide_species_label(classifier_label)
            ):
                labels.append(classifier_label.strip())
        names = await resolve_display_names_for_labels(self.db, labels, language)
        for bird in birds:
            raw_label = bird.get("scientific_name") or (
                bird.get("species") if looks_like_scientific_name(bird.get("species")) else None
            )
            label = str(raw_label).strip() if isinstance(raw_label, str) else ""
            if label and label in names:
                scientific, common = names[label]
                if scientific:
                    bird["scientific_name"] = scientific
                if common:
                    bird["common_name"] = common
            raw_classifier = bird.get("classifier_label")
            classifier_key = str(raw_classifier).strip() if isinstance(raw_classifier, str) else ""
            if classifier_key and classifier_key in names and names[classifier_key][1]:
                bird["classifier_common_name"] = names[classifier_key][1]
        return birds

    async def summaries_for_events(self, frigate_events: list[str]) -> dict[str, dict]:
        """Per-capture totals from stored owner decisions; a capture without rows has no entry.

        No entry is not a measured zero: an empty count is never persisted. The join keeps
        the summary to current parents, so an orphaned row cannot describe a deleted capture.
        """
        events = await self.resolved_for_events(frigate_events)
        return {
            event: self._summarize(
                [(bird["species"], bool(bird["is_hidden"]), 1, bird["detector_confidence"] is None) for bird in birds]
            )
            for event, birds in events.items()
        }

    @staticmethod
    def _summarize(groups: list[tuple[str, bool, int, bool]]) -> dict:
        named: dict[str, int] = {}
        counted = unknown = excluded = 0
        for species, hidden, count, _ in groups:
            if hidden:
                excluded += count
                continue
            counted += count
            if should_hide_species_label(species):
                unknown += count
            else:
                named[species] = named.get(species, 0) + count
        return {
            "counted": counted,
            "unknown": unknown,
            "excluded": excluded,
            "species": [
                {"species": species, "count": count}
                for species, count in sorted(named.items(), key=lambda item: (-item[1], item[0]))
            ],
            "hint_only": all(hint_only for *_, hint_only in groups),
        }

    async def count_by_species_between(self, start: datetime, end: datetime) -> list[dict[str, int | str]]:
        async with self.db.execute(
            """SELECT b.species, COUNT(*)
               FROM bird_observations b JOIN detections d ON d.frigate_event = b.frigate_event
               WHERE d.detection_time >= ? AND d.detection_time < ?
                 AND COALESCE(d.is_hidden, 0) = 0 AND COALESCE(d.held_for_review, 0) = 0 AND b.is_hidden = 0
               GROUP BY b.species ORDER BY COUNT(*) DESC, b.species""",
            (start.isoformat(sep=" "), end.isoformat(sep=" ")),
        ) as cursor:
            rows = await cursor.fetchall()
        return [{"species": str(species), "birds": int(count)} for species, count in rows]

    async def set_species(self, frigate_event: str, bird_id: int, species: str) -> bool:
        await self.db.execute(
            """UPDATE bird_observations
               SET species = ?, manual_species = 1, updated_at = CURRENT_TIMESTAMP
               WHERE frigate_event = ? AND id = ?""",
            (species, frigate_event, bird_id),
        )
        async with self.db.execute("SELECT changes()") as cursor:
            row = await cursor.fetchone()
        await self.db.commit()
        return bool(row and row[0])

    async def species_state(self, frigate_event: str, bird_id: int) -> tuple[str | None, bool] | None:
        """A counted bird's species and whether the owner named it, or None when it is gone."""
        async with self.db.execute(
            "SELECT species, manual_species FROM bird_observations WHERE frigate_event = ? AND id = ?",
            (frigate_event, bird_id),
        ) as cursor:
            row = await cursor.fetchone()
        return (row[0], bool(row[1])) if row is not None else None

    async def restore_species(self, frigate_event: str, bird_id: int, species: str | None, manual: bool) -> None:
        """Put a counted bird's species back inside the caller's write transaction (#1179)."""
        await self.db.execute(
            """UPDATE bird_observations
               SET species = ?, manual_species = ?, updated_at = CURRENT_TIMESTAMP
               WHERE frigate_event = ? AND id = ?""",
            (species, int(manual), frigate_event, bird_id),
        )

    async def set_hidden(self, frigate_event: str, bird_id: int, hidden: bool) -> bool:
        await self.db.execute(
            """UPDATE bird_observations
               SET is_hidden = ?, updated_at = CURRENT_TIMESTAMP
               WHERE frigate_event = ? AND id = ?""",
            (int(hidden), frigate_event, bird_id),
        )
        async with self.db.execute("SELECT changes()") as cursor:
            row = await cursor.fetchone()
        await self.db.commit()
        return bool(row and row[0])
