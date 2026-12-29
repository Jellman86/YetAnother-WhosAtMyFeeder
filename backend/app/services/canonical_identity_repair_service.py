import asyncio
import re
from datetime import datetime, timezone
from typing import Optional

import aiosqlite
import structlog

from app.config import settings
from app.database import get_db
from app.repositories.detection_repository import DetectionRepository
from app.services.model_output_mapping import model_output_mapping
from app.services.review_queue_cache import invalidate_review_queue_cache
from app.services.species_reference import species_reference
from app.services.taxonomy.taxonomy_service import taxonomy_service
from app.utils.canonical_species import should_hide_species_label


log = structlog.get_logger()
TAXONOMY_PROGRESS_STALLED_SECONDS = 120.0
_STARTUP_MAPPED_REPAIR_LIMIT = 500


def _preferred_display_name(
    *,
    scientific_name: Optional[str],
    common_name: Optional[str],
    fallback_display_name: str,
) -> str:
    """Choose a canonical stored display_name matching DetectionService's naming preference."""
    if settings.classification.display_common_names and common_name:
        return common_name
    if not settings.classification.display_common_names and scientific_name:
        return scientific_name
    return common_name or scientific_name or fallback_display_name


def _is_mapped_placeholder_scientific_name(row: dict, candidate_sci: str) -> bool:
    """True when an unresolved row kept a mapped raw model label as scientific_name (#1289)."""
    current_sci = str(row.get("scientific_name") or "").strip()
    if not current_sci or not candidate_sci or current_sci.casefold() == candidate_sci.casefold():
        return False
    if row.get("taxa_id") is not None or row.get("common_name"):
        return False
    mapped = model_output_mapping.resolve_taxon(current_sci)
    return bool(mapped and mapped.casefold() == candidate_sci.casefold())


def _is_raw_mapped_display_name(row: dict, candidate_sci: str) -> bool:
    """True when a non-manual row still holds a mapped raw model label in display_name (#1289)."""
    if row.get("manual_tagged"):
        return False
    category_name = str(row.get("category_name") or "").strip()
    display_name = str(row.get("display_name") or "").strip()
    if not category_name or not display_name or not candidate_sci:
        return False
    if display_name.casefold() != category_name.casefold():
        return False
    mapped = model_output_mapping.resolve_taxon(category_name)
    return bool(
        mapped and mapped.casefold() == candidate_sci.casefold() and mapped.casefold() != category_name.casefold()
    )


def _resolve_mapped_repair_plan(
    negative_names: list[str],
    detection_labels: list[str],
) -> tuple[list[str], list[tuple[str, str, Optional[str]]]]:
    """Pure/local-only resolution off the event loop: never touches the network."""
    stale_negatives: list[str] = []
    for name in negative_names:
        mapped = model_output_mapping.resolve_taxon(name)
        if mapped and mapped.casefold() != name.strip().casefold():
            stale_negatives.append(name)

    detection_repairs: list[tuple[str, str, Optional[str]]] = []
    for label in detection_labels:
        if should_hide_species_label(label):
            continue
        mapped = model_output_mapping.resolve_taxon(label)
        if not mapped or mapped.casefold() == label.strip().casefold():
            continue
        ref = species_reference.lookup(mapped)
        ref_common = str(ref.get("common_name") or "").strip() or None if ref else None
        detection_repairs.append((label, mapped, ref_common))

    return stale_negatives, detection_repairs


async def _read_mapped_repair_candidates(db: aiosqlite.Connection) -> tuple[list[str], list[str]]:
    async with db.execute(
        "SELECT scientific_name FROM taxonomy_cache WHERE is_not_found = 1 LIMIT ?",
        (_STARTUP_MAPPED_REPAIR_LIMIT,),
    ) as cursor:
        negative_names = [str(row[0]) for row in await cursor.fetchall() if row[0]]

    async with db.execute(
        """SELECT DISTINCT category_name
           FROM detections
           WHERE COALESCE(manual_tagged, 0) = 0
             AND TRIM(COALESCE(category_name, '')) != ''
             AND (
                 scientific_name IS NULL
                 OR common_name IS NULL
                 OR taxa_id IS NULL
                 OR LOWER(scientific_name) = LOWER(category_name)
                 OR (
                     LOWER(display_name) = LOWER(category_name)
                     AND LOWER(display_name) != LOWER(scientific_name)
                     AND LOWER(display_name) != LOWER(common_name)
                 )
             )
           LIMIT ?""",
        (_STARTUP_MAPPED_REPAIR_LIMIT,),
    ) as cursor:
        detection_labels = [str(row[0]) for row in await cursor.fetchall() if row[0]]

    return negative_names, detection_labels


async def _apply_mapped_repair_plan(
    db: aiosqlite.Connection,
    stale_negatives: list[str],
    detection_repairs: list[tuple[str, str, Optional[str]]],
) -> dict[str, int]:
    negative_cleared = 0
    for name in stale_negatives:
        cursor = await db.execute(
            "DELETE FROM taxonomy_cache WHERE is_not_found = 1 AND scientific_name = ?",
            (name,),
        )
        negative_cleared += max(0, int(cursor.rowcount or 0))
        await cursor.close()

    detections_repaired = 0
    for category_name, mapped_sci, ref_common in detection_repairs:
        async with db.execute(
            """SELECT scientific_name, COALESCE(manual_common_name, common_name), taxa_id
               FROM taxonomy_cache
               WHERE LOWER(scientific_name) = LOWER(?) AND COALESCE(is_not_found, 0) = 0
               ORDER BY (taxa_id IS NOT NULL) DESC
               LIMIT 1""",
            (mapped_sci,),
        ) as cursor:
            cached = await cursor.fetchone()
        scientific_name = str(cached[0]) if cached and cached[0] else mapped_sci
        common_name = str(cached[1]) if cached and cached[1] else ref_common
        taxa_id = int(cached[2]) if cached and cached[2] is not None else None
        preferred_display = _preferred_display_name(
            scientific_name=scientific_name,
            common_name=common_name,
            fallback_display_name=category_name,
        )
        cursor = await db.execute(
            """UPDATE detections
               SET scientific_name = ?,
                   common_name = COALESCE(common_name, ?),
                   taxa_id = COALESCE(taxa_id, ?),
                   display_name = CASE
                       WHEN LOWER(display_name) = LOWER(?) THEN ?
                       ELSE display_name
                   END
               WHERE COALESCE(manual_tagged, 0) = 0
                 AND category_name = ?
                 AND (
                     scientific_name IS NULL
                     OR LOWER(scientific_name) = LOWER(?)
                     OR LOWER(scientific_name) = LOWER(?)
                     OR LOWER(scientific_name) = LOWER(?)
                 )
                 AND (
                     scientific_name IS NULL
                     OR LOWER(scientific_name) != LOWER(?)
                     OR (common_name IS NULL AND ? IS NOT NULL)
                     OR (taxa_id IS NULL AND ? IS NOT NULL)
                     OR (LOWER(display_name) = LOWER(?) AND display_name != ?)
                 )""",
            (
                scientific_name,
                common_name,
                taxa_id,
                category_name,
                preferred_display,
                category_name,
                category_name,
                mapped_sci,
                scientific_name,
                scientific_name,
                common_name,
                taxa_id,
                category_name,
                preferred_display,
            ),
        )
        detections_repaired += max(0, int(cursor.rowcount or 0))
        await cursor.close()

    await db.commit()
    if detections_repaired > 0:
        invalidate_review_queue_cache()
    return {
        "negative_cache_cleared": negative_cleared,
        "detections_repaired": detections_repaired,
    }


async def repair_mapped_model_labels_in_db(db: aiosqlite.Connection) -> dict[str, int]:
    """Clear stale negative cache entries and fill unresolved detections for mapped model labels.

    Local-only, bounded, and idempotent: never touches network services or manual tags.
    """
    negative_names, detection_labels = await _read_mapped_repair_candidates(db)
    if not negative_names and not detection_labels:
        return {"negative_cache_cleared": 0, "detections_repaired": 0}
    stale_negatives, detection_repairs = await asyncio.to_thread(
        _resolve_mapped_repair_plan, negative_names, detection_labels
    )
    if not stale_negatives and not detection_repairs:
        return {"negative_cache_cleared": 0, "detections_repaired": 0}
    return await _apply_mapped_repair_plan(db, stale_negatives, detection_repairs)


async def repair_mapped_model_labels_in_short_holds() -> dict[str, int]:
    """Startup-safe mapped-label repair that holds pooled connections only to read and write."""
    async with get_db() as db:
        negative_names, detection_labels = await _read_mapped_repair_candidates(db)
    if not negative_names and not detection_labels:
        return {"negative_cache_cleared": 0, "detections_repaired": 0}
    stale_negatives, detection_repairs = await asyncio.to_thread(
        _resolve_mapped_repair_plan, negative_names, detection_labels
    )
    if not stale_negatives and not detection_repairs:
        return {"negative_cache_cleared": 0, "detections_repaired": 0}
    async with get_db() as db:
        return await _apply_mapped_repair_plan(db, stale_negatives, detection_repairs)


class CanonicalIdentityRepairService:
    _REPAIR_CANDIDATE_WHERE = """
        (
            scientific_name IS NULL
            OR common_name IS NULL
            OR taxa_id IS NULL
        )
    """

    def __init__(self) -> None:
        self._unknown_labels = {
            "unknown bird",
            *(
                str(label).strip().lower()
                for label in (settings.classification.unknown_bird_labels or [])
                if str(label).strip()
            ),
        }
        self._status = {
            "is_running": False,
            "processed": 0,
            "total": 0,
            "current_item": None,
            "error": None,
            "last_progress_at": None,
            "message": None,
        }

    def get_status(self) -> dict:
        status = dict(self._status)
        progress_state = "idle"
        message = str(status.get("message") or "").strip() or None
        seconds_since_progress = None
        last_progress_at = status.get("last_progress_at")
        if isinstance(last_progress_at, str) and last_progress_at.strip():
            try:
                observed_at = datetime.fromisoformat(last_progress_at)
                seconds_since_progress = round(
                    max(0.0, (datetime.now(timezone.utc) - observed_at).total_seconds()),
                    3,
                )
            except ValueError:
                seconds_since_progress = None

        if status.get("is_running"):
            progress_state = "running"
            if (
                isinstance(seconds_since_progress, (int, float))
                and seconds_since_progress >= TAXONOMY_PROGRESS_STALLED_SECONDS
            ):
                progress_state = "stalled"
                message = message or "Taxonomy repair is still running but progress appears stalled"
            else:
                message = message or "Taxonomy repair is running"
        elif status.get("error"):
            progress_state = "failed"
        elif status.get("current_item"):
            progress_state = "completed"

        status["progress_state"] = progress_state
        status["seconds_since_progress"] = seconds_since_progress
        status["message"] = message
        return status

    def _lookup_candidates(self, row: dict) -> list[str]:
        candidates: list[str] = []
        for raw in (row.get("scientific_name"), row.get("category_name"), row.get("display_name")):
            if not isinstance(raw, str):
                continue
            normalized = raw.strip()
            if not normalized or normalized.lower() in self._unknown_labels:
                continue
            if normalized not in candidates:
                candidates.append(normalized)
            match = re.match(r"^(.*?)\s*\((.*?)\)\s*$", normalized)
            if match:
                for group in (match.group(1).strip(), match.group(2).strip()):
                    if group and group.lower() not in self._unknown_labels and group not in candidates:
                        candidates.append(group)
        return candidates

    @staticmethod
    def _candidate_improves(row: dict, taxonomy: dict) -> bool:
        # A miss hands back the searched text as its scientific name; it names nothing (#1166).
        if not taxonomy or taxonomy.get("is_not_found"):
            return False

        candidate_taxa = taxonomy.get("taxa_id")
        candidate_sci = str(taxonomy.get("scientific_name") or "").strip()
        current_taxa = row.get("taxa_id")
        current_sci = str(row.get("scientific_name") or "").strip()

        placeholder_sci = _is_mapped_placeholder_scientific_name(row, candidate_sci)
        if current_taxa is not None and candidate_taxa is not None and current_taxa != candidate_taxa:
            return False
        if current_sci and candidate_sci and current_sci.lower() != candidate_sci.lower() and not placeholder_sci:
            return False

        return (
            ((not current_sci or placeholder_sci) and bool(candidate_sci))
            or (not row.get("common_name") and bool(taxonomy.get("common_name")))
            or (current_taxa is None and candidate_taxa is not None)
        )

    async def _fetch_batch(
        self,
        db: aiosqlite.Connection,
        *,
        batch_size: int,
        skipped_ids: set[int],
    ) -> list[dict]:
        params: list = []
        query = f"""
            SELECT id, display_name, category_name, scientific_name, common_name, taxa_id, COALESCE(manual_tagged, 0)
            FROM detections
            WHERE {self._REPAIR_CANDIDATE_WHERE}
        """
        if skipped_ids:
            placeholders = ",".join(["?"] * len(skipped_ids))
            query += f" AND id NOT IN ({placeholders})"
            params.extend(sorted(skipped_ids))
        query += """
            ORDER BY detection_time ASC, id ASC
            LIMIT ?
        """
        params.append(batch_size)
        async with db.execute(query, params) as cursor:
            rows = await cursor.fetchall()
        return [
            {
                "id": row[0],
                "display_name": row[1],
                "category_name": row[2],
                "scientific_name": row[3],
                "common_name": row[4],
                "taxa_id": row[5],
                "manual_tagged": bool(row[6]),
            }
            for row in rows
        ]

    async def _count_candidates(self, db: aiosqlite.Connection) -> int:
        async with db.execute(
            f"""
            SELECT COUNT(*)
            FROM detections
            WHERE {self._REPAIR_CANDIDATE_WHERE}
            """
        ) as cursor:
            row = await cursor.fetchone()
        return int(row[0] or 0) if row else 0

    async def _resolve_taxonomy(self, repo: DetectionRepository, db: aiosqlite.Connection, row: dict) -> dict:
        for candidate in self._lookup_candidates(row):
            cached = await repo.get_taxonomy_names(candidate)
            if self._candidate_improves(row, cached):
                return cached
            fetched = await taxonomy_service.get_names(candidate, db=db)
            if self._candidate_improves(row, fetched):
                return fetched
        return {}

    async def _update_row(self, db: aiosqlite.Connection, row: dict, taxonomy: dict) -> bool:
        assignments: list[str] = []
        params: list[object] = []

        candidate_sci = str(taxonomy.get("scientific_name") or "").strip()
        if (
            not row.get("scientific_name") or _is_mapped_placeholder_scientific_name(row, candidate_sci)
        ) and candidate_sci:
            assignments.append("scientific_name = ?")
            params.append(candidate_sci)

        candidate_common = str(taxonomy.get("common_name") or "").strip()
        if candidate_common and not row.get("common_name"):
            assignments.append("common_name = ?")
            params.append(candidate_common)

        candidate_taxa = taxonomy.get("taxa_id")
        if row.get("taxa_id") is None and candidate_taxa is not None:
            assignments.append("taxa_id = ?")
            params.append(candidate_taxa)

        if _is_raw_mapped_display_name(row, candidate_sci):
            effective_common = str(row.get("common_name") or candidate_common or "").strip() or None
            effective_sci = candidate_sci or str(row.get("scientific_name") or "").strip() or None
            current_display = str(row.get("display_name") or "")
            preferred_display = _preferred_display_name(
                scientific_name=effective_sci,
                common_name=effective_common,
                fallback_display_name=current_display,
            )
            if preferred_display and preferred_display != current_display:
                assignments.append("display_name = ?")
                params.append(preferred_display)

        if not assignments:
            return False

        await db.execute(
            f"""
            UPDATE detections
            SET {", ".join(assignments)}
            WHERE id = ?
            """,
            [*params, int(row["id"])],
        )
        return True

    async def _rebuild_rollups(self, repo: DetectionRepository, db: aiosqlite.Connection) -> int:
        oldest = await repo.get_oldest_detection_date()
        if oldest is None:
            return 0
        return await repo.rebuild_all_rollups(oldest.date(), datetime.utcnow().date())

    async def run(
        self,
        *,
        db: Optional[aiosqlite.Connection] = None,
        batch_size: int = 200,
    ) -> dict:
        own_connection = db is None
        if own_connection:
            async with get_db() as owned_db:
                return await self.run(db=owned_db, batch_size=batch_size)

        if not model_output_mapping.loaded:
            await asyncio.to_thread(model_output_mapping.warmup)

        repo = DetectionRepository(db)
        processed = 0
        updated = 0
        skipped_ids: set[int] = set()
        self._status = {
            "is_running": True,
            "processed": 0,
            "total": await self._count_candidates(db),
            "current_item": None,
            "error": None,
            "last_progress_at": datetime.now(timezone.utc).isoformat(),
            "message": "Taxonomy repair is running",
        }

        try:
            while True:
                rows = await self._fetch_batch(db, batch_size=batch_size, skipped_ids=skipped_ids)
                if not rows:
                    break

                batch_updated = 0
                for row in rows:
                    self._status["current_item"] = (
                        row.get("scientific_name")
                        or row.get("category_name")
                        or row.get("display_name")
                        or f"id:{row.get('id')}"
                    )
                    if not self._lookup_candidates(row):
                        skipped_ids.add(int(row["id"]))
                        processed += 1
                        self._status["processed"] = processed
                        self._status["last_progress_at"] = datetime.now(timezone.utc).isoformat()
                        continue

                    taxonomy = await self._resolve_taxonomy(repo, db, row)
                    if self._candidate_improves(row, taxonomy):
                        row_updated = await self._update_row(db, row, taxonomy)
                        if row_updated:
                            batch_updated += 1
                            updated += 1
                    else:
                        skipped_ids.add(int(row["id"]))
                    # Commit per row: the next lookup may be a slow network request, and an
                    # open write transaction across it blocks live detection saves, which
                    # give up after busy_timeout with "database is locked".
                    await db.commit()
                    processed += 1
                    self._status["processed"] = processed
                    self._status["last_progress_at"] = datetime.now(timezone.utc).isoformat()

                await db.commit()
                log.info(
                    "canonical_identity_repair_batch",
                    batch_size=len(rows),
                    batch_updated=batch_updated,
                    processed=processed,
                    updated=updated,
                )
                if batch_updated == 0 and len(rows) < batch_size:
                    break

            rollups_rebuilt = await self._rebuild_rollups(repo, db)
            if updated > 0:
                invalidate_review_queue_cache()
            summary = {
                "processed": processed,
                "updated": updated,
                "rollups_rebuilt": rollups_rebuilt,
            }
            self._status["current_item"] = "Completed"
            self._status["message"] = "Taxonomy repair completed"
            log.info("canonical_identity_repair_complete", **summary)
            return summary
        except Exception as exc:
            self._status["error"] = str(exc)
            self._status["message"] = str(exc)
            raise
        finally:
            self._status["is_running"] = False


canonical_identity_repair_service = CanonicalIdentityRepairService()
