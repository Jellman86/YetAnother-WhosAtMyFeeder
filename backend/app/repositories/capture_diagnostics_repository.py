"""Async SQLite repository for bounded per-capture diagnostic trace steps."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from datetime import datetime, timedelta, timezone
import json
import sqlite3
from typing import Any

import aiosqlite

from app.models.capture_diagnostics import (
    CaptureDiagnosticKind,
    CaptureDiagnosticStage,
    CaptureDiagnosticStepStatus,
)
from app.services.capture_diagnostics_sanitizer import format_utc_z

MAX_STEPS_PER_CAPTURE = 64
DEFAULT_RETENTION_DAYS = 14
_DELETE_CHUNK_SIZE = 400


class CaptureDiagnosticsRepository:
    """Data access for the ``capture_diagnostic_traces`` table."""

    def __init__(self, db: aiosqlite.Connection) -> None:
        self.db = db

    async def _table_exists(self) -> bool:
        async with self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'capture_diagnostic_traces'"
        ) as cursor:
            return await cursor.fetchone() is not None

    async def record_step(
        self,
        capture_kind: CaptureDiagnosticKind,
        capture_id: str,
        *,
        stage: CaptureDiagnosticStage,
        status: CaptureDiagnosticStepStatus,
        title: str,
        summary: str | None = None,
        duration_ms: float | None = None,
        data_json: str = "{}",
        recorded_at: str | None = None,
        commit: bool = True,
    ) -> bool:
        """Persist one step up to ``MAX_STEPS_PER_CAPTURE + 1`` rows per capture.

        Storing one sentinel overflow row lets readers distinguish an exact
        64-step capture from one whose later steps were truncated while keeping
        storage strictly bounded per capture.
        """
        inserted = await self.record_steps(
            capture_kind,
            capture_id,
            [
                {
                    "stage": stage,
                    "status": status,
                    "title": title,
                    "summary": summary,
                    "duration_ms": duration_ms,
                    "data_json": data_json,
                    "recorded_at": recorded_at,
                }
            ],
            commit=commit,
        )
        return inserted > 0

    async def record_steps(
        self,
        capture_kind: CaptureDiagnosticKind,
        capture_id: str,
        steps: Sequence[dict[str, Any]],
        *,
        commit: bool = True,
    ) -> int:
        """Persist a batch of pre-sanitized steps for one capture within the per-capture cap."""
        if not capture_id or not steps:
            return 0
        async with self.db.execute(
            "SELECT COUNT(*) FROM capture_diagnostic_traces WHERE capture_kind = ? AND capture_id = ?",
            (capture_kind, capture_id),
        ) as cursor:
            row = await cursor.fetchone()
        existing_count = int(row[0]) if row else 0
        # Allow one extra row past MAX_STEPS_PER_CAPTURE so reads can set trace_truncated=True.
        remaining_slots = (MAX_STEPS_PER_CAPTURE + 1) - existing_count
        if remaining_slots <= 0:
            return 0

        to_insert = list(steps)[:remaining_slots]
        rows_to_write: list[tuple[Any, ...]] = []
        for item in to_insert:
            duration = item.get("duration_ms")
            if duration is not None:
                try:
                    duration = max(0.0, round(float(duration), 3))
                except (TypeError, ValueError):
                    duration = None
            rows_to_write.append(
                (
                    capture_kind,
                    capture_id,
                    format_utc_z(item.get("recorded_at")),
                    str(item["stage"]),
                    str(item["status"]),
                    str(item["title"]),
                    item.get("summary"),
                    duration,
                    str(item.get("data_json") or "{}"),
                )
            )
        await self.db.executemany(
            """
            INSERT INTO capture_diagnostic_traces
                (capture_kind, capture_id, recorded_at, stage, status, title, summary, duration_ms, data_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows_to_write,
        )
        if commit:
            await self.db.commit()
        return len(rows_to_write)

    async def list_steps(
        self,
        capture_kind: CaptureDiagnosticKind,
        capture_id: str,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Return chronological trace rows for a capture and whether recording was truncated."""
        if not capture_id:
            return [], False
        async with self.db.execute(
            """
            SELECT id, recorded_at, stage, status, title, summary, duration_ms, data_json
            FROM capture_diagnostic_traces
            WHERE capture_kind = ? AND capture_id = ?
            ORDER BY recorded_at ASC, id ASC
            LIMIT ?
            """,
            (capture_kind, capture_id, MAX_STEPS_PER_CAPTURE + 1),
        ) as cursor:
            rows = await cursor.fetchall()

        truncated = len(rows) > MAX_STEPS_PER_CAPTURE
        parsed: list[dict[str, Any]] = []
        for row in rows[:MAX_STEPS_PER_CAPTURE]:
            try:
                raw_data = json.loads(row[7]) if row[7] else {}
            except (TypeError, ValueError):
                raw_data = {}
            parsed.append(
                {
                    "id": f"trace:{row[0]}",
                    "timestamp": format_utc_z(row[1]),
                    "stage": row[2],
                    "status": row[3],
                    "title": row[4],
                    "summary": row[5],
                    "duration_ms": float(row[6]) if row[6] is not None else None,
                    "data": raw_data if isinstance(raw_data, dict) else {},
                }
            )
        return parsed, truncated

    async def delete_for_capture(
        self,
        capture_kind: CaptureDiagnosticKind,
        capture_id: str,
        *,
        commit: bool = False,
    ) -> int:
        """Delete all trace rows for one capture, optionally within a caller's transaction."""
        if not capture_id:
            return 0
        try:
            cursor = await self.db.execute(
                "DELETE FROM capture_diagnostic_traces WHERE capture_kind = ? AND capture_id = ?",
                (capture_kind, capture_id),
            )
            deleted = cursor.rowcount if cursor.rowcount and cursor.rowcount > 0 else 0
            await cursor.close()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc).lower():
                return 0
            raise
        if commit:
            await self.db.commit()
        return deleted

    async def delete_for_captures(
        self,
        capture_kind: CaptureDiagnosticKind,
        capture_ids: Collection[str],
        *,
        commit: bool = False,
    ) -> int:
        """Delete trace rows for many capture IDs in bounded chunks."""
        unique_ids = [cid for cid in dict.fromkeys(capture_ids) if cid]
        if not unique_ids:
            return 0
        deleted = 0
        try:
            for offset in range(0, len(unique_ids), _DELETE_CHUNK_SIZE):
                chunk = unique_ids[offset : offset + _DELETE_CHUNK_SIZE]
                placeholders = ",".join("?" for _ in chunk)
                cursor = await self.db.execute(
                    f"DELETE FROM capture_diagnostic_traces WHERE capture_kind = ? AND capture_id IN ({placeholders})",
                    [capture_kind, *chunk],
                )
                if cursor.rowcount and cursor.rowcount > 0:
                    deleted += cursor.rowcount
                await cursor.close()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc).lower():
                return 0
            raise
        if commit:
            await self.db.commit()
        return deleted

    async def delete_all_for_kind(
        self,
        capture_kind: CaptureDiagnosticKind,
        *,
        commit: bool = False,
    ) -> int:
        """Delete all trace rows for one capture kind (used on full history reset)."""
        try:
            cursor = await self.db.execute(
                "DELETE FROM capture_diagnostic_traces WHERE capture_kind = ?",
                (capture_kind,),
            )
            deleted = cursor.rowcount if cursor.rowcount and cursor.rowcount > 0 else 0
            await cursor.close()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc).lower():
                return 0
            raise
        if commit:
            await self.db.commit()
        return deleted

    async def prune_older_than(
        self,
        days: int = DEFAULT_RETENTION_DAYS,
        *,
        now: datetime | None = None,
        commit: bool = True,
    ) -> int:
        """Delete trace rows recorded more than ``days`` ago."""
        bounded_days = max(1, int(days))
        reference = now or datetime.now(timezone.utc)
        cutoff = format_utc_z(reference - timedelta(days=bounded_days))
        if not await self._table_exists():
            return 0
        cursor = await self.db.execute(
            "DELETE FROM capture_diagnostic_traces WHERE recorded_at < ?",
            (cutoff,),
        )
        deleted = cursor.rowcount if cursor.rowcount and cursor.rowcount > 0 else 0
        await cursor.close()
        if commit:
            await self.db.commit()
        return deleted

    async def list_recent_bird_candidates(self, limit: int) -> list[dict[str, Any]]:
        """Fetch bounded recent bird detections directly from ``detections``.

        Queries the source table directly so captures with zero trace rows or
        pruned traces still appear in owner recent capture diagnostics.
        """
        bounded_limit = max(1, min(100, int(limit)))
        async with self.db.execute(
            """
            SELECT frigate_event, detection_time, camera_name, display_name, category_name,
                   scientific_name, score, is_hidden, manual_tagged,
                   video_classification_status, video_classification_error,
                   video_result_blocked, reading_agreement
            FROM detections
            WHERE frigate_event IS NOT NULL AND TRIM(frigate_event) != ''
            ORDER BY detection_time DESC, id DESC
            LIMIT ?
            """,
            (bounded_limit,),
        ) as cursor:
            rows = await cursor.fetchall()
        return [
            {
                "capture_id": str(row[0]),
                "observed_at": row[1],
                "camera": str(row[2] or ""),
                "display_name": row[3],
                "category_name": row[4],
                "scientific_name": row[5],
                "score": float(row[6]) if row[6] is not None else None,
                "is_hidden": bool(row[7]),
                "manual_tagged": bool(row[8]),
                "video_classification_status": row[9],
                "video_classification_error": row[10],
                "video_result_blocked": bool(row[11]),
                "reading_agreement": row[12],
            }
            for row in rows
        ]

    async def list_recent_garden_candidates(self, limit: int) -> list[dict[str, Any]]:
        """Fetch bounded recent non-blocked Garden captures directly from ``garden_captures``.

        Reads only lightweight metadata columns (no image blobs, no filesystem checks)
        and excludes blocked/revoked tombstones.
        """
        bounded_limit = max(1, min(100, int(limit)))
        try:
            async with self.db.execute(
                """
                SELECT g.id, g.observed_at, g.camera, g.label, g.status,
                       (SELECT result_json FROM garden_identifications WHERE capture_id = g.id),
                       (SELECT source_json FROM garden_motion_sources WHERE capture_id = g.id),
                       (SELECT result_json FROM garden_automatic_checks WHERE capture_id = g.id),
                       (SELECT json_object('name', name, 'scientific_name', scientific_name)
                          FROM garden_owner_identifications WHERE capture_id = g.id),
                       (SELECT json_object(
                                   'source_label', source_label,
                                   'source_scientific_name', source_scientific_name,
                                   'source_score', source_score
                               )
                          FROM garden_domestic_routes WHERE capture_id = g.id)
                FROM garden_captures g
                WHERE g.status != 'blocked'
                ORDER BY g.observed_at DESC, g.id DESC
                LIMIT ?
                """,
                (bounded_limit,),
            ) as cursor:
                rows = await cursor.fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc).lower():
                return []
            raise
        return [
            {
                "capture_id": str(row[0]),
                "observed_at": row[1],
                "camera": str(row[2] or ""),
                "label": row[3],
                "status": str(row[4] or ""),
                "identification_json": row[5],
                "motion_source_json": row[6],
                "automatic_check_json": row[7],
                "owner_identification_json": row[8],
                "domestic_route_json": row[9],
            }
            for row in rows
        ]

    async def summarize_traces_for_captures(
        self,
        *,
        bird_ids: Sequence[str] = (),
        garden_ids: Sequence[str] = (),
    ) -> dict[tuple[CaptureDiagnosticKind, str], dict[str, Any]]:
        """Enrich bounded capture IDs with trace counts, recency, and issue flags in one batch query."""
        unique_birds = [cid for cid in dict.fromkeys(bird_ids) if cid]
        unique_garden = [cid for cid in dict.fromkeys(garden_ids) if cid]
        if not unique_birds and not unique_garden:
            return {}

        clauses: list[str] = []
        params: list[Any] = []
        if unique_birds:
            placeholders = ",".join("?" for _ in unique_birds)
            clauses.append(f"(capture_kind = 'bird' AND capture_id IN ({placeholders}))")
            params.extend(unique_birds)
        if unique_garden:
            placeholders = ",".join("?" for _ in unique_garden)
            clauses.append(f"(capture_kind = 'garden' AND capture_id IN ({placeholders}))")
            params.extend(unique_garden)

        sql = f"""
            SELECT capture_kind,
                   capture_id,
                   COUNT(*),
                   MAX(recorded_at),
                   MAX(CASE WHEN status IN ('error', 'fallback', 'veto') THEN 1 ELSE 0 END)
            FROM capture_diagnostic_traces
            WHERE {" OR ".join(clauses)}
            GROUP BY capture_kind, capture_id
        """
        try:
            async with self.db.execute(sql, params) as cursor:
                rows = await cursor.fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc).lower():
                return {}
            raise

        summaries: dict[tuple[CaptureDiagnosticKind, str], dict[str, Any]] = {}
        for row in rows:
            kind = str(row[0])
            if kind not in ("bird", "garden"):
                continue
            cid = str(row[1])
            count = min(int(row[2] or 0), MAX_STEPS_PER_CAPTURE)
            summaries[(kind, cid)] = {  # type: ignore[index]
                "recorded_steps_count": max(0, count),
                "last_recorded_at": format_utc_z(row[3]) if row[3] else None,
                "has_trace_issue": bool(row[4]),
            }
        return summaries
