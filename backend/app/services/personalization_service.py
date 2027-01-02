from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timezone
import math
from typing import Optional

import structlog

from app.database import get_db
from app.services.classification_input_provenance import classification_evidence

log = structlog.get_logger()

FEEDBACK_SOURCE_MANUAL_TAG = "manual_tag"
FEEDBACK_SOURCE_VIDEO_CONSENSUS = "video_consensus"
VALID_FEEDBACK_SOURCES: frozenset[str] = frozenset({FEEDBACK_SOURCE_MANUAL_TAG, FEEDBACK_SOURCE_VIDEO_CONSENSUS})
MANUAL_TAG_FEEDBACK_WEIGHT = 1.0
VIDEO_CONSENSUS_FEEDBACK_WEIGHT = 0.35
VIDEO_CONSENSUS_MAX_SHIFT_SCALE = 0.65


def normalize_feedback_source(source: object) -> str:
    """Normalize stored feedback source strings, treating missing legacy values as manual_tag."""
    if source is None:
        return FEEDBACK_SOURCE_MANUAL_TAG
    text = str(source).strip().lower()
    return text or FEEDBACK_SOURCE_MANUAL_TAG


class PersonalizationService:
    def __init__(
        self,
        *,
        min_feedback_tags: int = 20,
        half_life_days: float = 30.0,
        max_relative_shift: float = 0.35,
        max_absolute_shift: float = 0.2,
        max_feedback_rows: int = 2000,
        video_consensus_weight: float = VIDEO_CONSENSUS_FEEDBACK_WEIGHT,
        video_consensus_max_shift_scale: float = VIDEO_CONSENSUS_MAX_SHIFT_SCALE,
    ):
        self.min_feedback_tags = max(1, int(min_feedback_tags))
        self.half_life_days = max(1.0, float(half_life_days))
        self.max_relative_shift = max(0.0, float(max_relative_shift))
        self.max_absolute_shift = max(0.0, float(max_absolute_shift))
        self.max_feedback_rows = max(50, int(max_feedback_rows))
        self.video_consensus_weight = min(
            MANUAL_TAG_FEEDBACK_WEIGHT,
            max(0.0, float(video_consensus_weight)),
        )
        self.video_consensus_max_shift_scale = min(
            1.0,
            max(0.0, float(video_consensus_max_shift_scale)),
        )
        self._decay_lambda = math.log(2.0) / self.half_life_days

    def source_weight(self, source: object) -> float:
        normalized = normalize_feedback_source(source)
        if normalized == FEEDBACK_SOURCE_MANUAL_TAG:
            return MANUAL_TAG_FEEDBACK_WEIGHT
        if normalized == FEEDBACK_SOURCE_VIDEO_CONSENSUS:
            return self.video_consensus_weight
        return 0.0

    async def rerank(
        self,
        *,
        camera_name: str,
        model_id: str,
        results: list[dict],
        now: Optional[datetime] = None,
        allowed_sources: Optional[Iterable[str]] = None,
    ) -> list[dict]:
        if not camera_name or not model_id or not results:
            return [dict(row) for row in results]

        if any((evidence := classification_evidence(row)) is not None and evidence.is_whole_view for row in results):
            return [dict(row) for row in results]

        labels = [str(row.get("label", "")).strip() for row in results if isinstance(row, dict)]
        labels = [label for label in labels if label]
        if not labels:
            return [dict(row) for row in results]

        normalized_allowed = (
            tuple(sorted({normalize_feedback_source(s) for s in allowed_sources}))
            if allowed_sources is not None
            else None
        )

        try:
            effective_feedback_count, feedback_rows = await self._load_feedback_rows(
                camera_name=camera_name,
                model_id=model_id,
                labels=labels,
                allowed_sources=normalized_allowed,
            )
        except Exception as exc:
            log.warning(
                "Personalization feedback lookup failed; returning base scores",
                camera_name=camera_name,
                model_id=model_id,
                error=str(exc),
            )
            return [dict(row) for row in results]

        return self.rerank_with_feedback(
            results=results,
            feedback_rows=feedback_rows,
            effective_feedback_count=effective_feedback_count,
            now=now,
            allowed_sources=normalized_allowed,
        )

    def rerank_with_feedback(
        self,
        *,
        results: list[dict],
        feedback_rows: list[dict],
        raw_feedback_count: Optional[int] = None,
        effective_feedback_count: Optional[float] = None,
        now: Optional[datetime] = None,
        allowed_sources: Optional[Iterable[str]] = None,
    ) -> list[dict]:
        reranked = [dict(row) for row in results if isinstance(row, dict)]
        if any((evidence := classification_evidence(row)) is not None and evidence.is_whole_view for row in reranked):
            return reranked
        if len(reranked) < 2:
            return reranked

        allowed_set = {normalize_feedback_source(s) for s in allowed_sources} if allowed_sources is not None else None

        # Owner corrections always take precedence over video feedback for the same detection.
        manual_event_ids = {
            str(row.get("frigate_event", "")).strip()
            for row in feedback_rows
            if normalize_feedback_source(row.get("source")) == FEEDBACK_SOURCE_MANUAL_TAG
            and str(row.get("frigate_event", "")).strip()
        }

        eligible_rows: list[tuple[dict, str, float]] = []
        for row in feedback_rows:
            source = normalize_feedback_source(row.get("source"))
            if allowed_set is not None and source not in allowed_set:
                continue
            event_id = str(row.get("frigate_event", "")).strip()
            if source == FEEDBACK_SOURCE_VIDEO_CONSENSUS and event_id and event_id in manual_event_ids:
                continue
            weight = self.source_weight(source)
            if weight <= 0.0:
                continue
            eligible_rows.append((row, source, weight))

        if effective_feedback_count is not None:
            effective_count = float(effective_feedback_count)
        elif raw_feedback_count is not None and allowed_set is None and len(feedback_rows) < int(raw_feedback_count):
            effective_count = float(raw_feedback_count)
        else:
            effective_count = sum(weight for _row, _source, weight in eligible_rows)

        if effective_count + 1e-9 < self.min_feedback_tags:
            return reranked

        now_utc = now or datetime.now(timezone.utc)
        if now_utc.tzinfo is None:
            now_utc = now_utc.replace(tzinfo=timezone.utc)

        score_by_label: dict[str, float] = {}
        label_order: dict[str, int] = {}
        for idx, row in enumerate(reranked):
            label = str(row.get("label", "")).strip()
            if not label:
                continue
            label_order.setdefault(label, idx)
            score_by_label[label] = float(row.get("score") or 0.0)

        label_set = set(label_order.keys())
        if len(label_set) < 2:
            return reranked

        manual_total_by_predicted: dict[str, float] = {}
        manual_pair_by_predicted_corrected: dict[tuple[str, str], float] = {}
        video_total_by_predicted: dict[str, float] = {}
        video_pair_by_predicted_corrected: dict[tuple[str, str], float] = {}

        for row, source, src_weight in eligible_rows:
            predicted = str(row.get("predicted_label", "")).strip()
            corrected = str(row.get("corrected_label", "")).strip()
            if predicted not in label_set or not corrected or predicted == corrected:
                continue

            created_at = self._parse_created_at(row.get("created_at"), now_utc)
            age_days = max(0.0, (now_utc - created_at).total_seconds() / 86400.0)
            decay_weight = math.exp(-self._decay_lambda * age_days)
            if decay_weight <= 0.0:
                continue

            if source == FEEDBACK_SOURCE_MANUAL_TAG:
                manual_total_by_predicted[predicted] = manual_total_by_predicted.get(predicted, 0.0) + decay_weight
                if corrected in label_set:
                    key = (predicted, corrected)
                    manual_pair_by_predicted_corrected[key] = (
                        manual_pair_by_predicted_corrected.get(key, 0.0) + decay_weight
                    )
            elif source == FEEDBACK_SOURCE_VIDEO_CONSENSUS:
                row_weight = src_weight * decay_weight
                video_total_by_predicted[predicted] = video_total_by_predicted.get(predicted, 0.0) + row_weight
                if corrected in label_set:
                    key = (predicted, corrected)
                    video_pair_by_predicted_corrected[key] = (
                        video_pair_by_predicted_corrected.get(key, 0.0) + row_weight
                    )

        if not manual_pair_by_predicted_corrected and not video_pair_by_predicted_corrected:
            return reranked

        adjustments: dict[str, float] = {label: 0.0 for label in label_set}
        labels_in_order = sorted(label_set, key=lambda label: label_order[label])
        for predicted in labels_in_order:
            base_score = max(0.0, score_by_label.get(predicted, 0.0))
            max_transferable = min(self.max_absolute_shift, base_score * self.max_relative_shift)
            if max_transferable <= 0.0:
                continue

            # Phase 1: owner corrections apply first at full existing caps, keeping manual-only
            # reranking identical to the prior baseline and preventing video rows from ever
            # opposing or outvoting an owner's correction for the same predicted label.
            manual_total = manual_total_by_predicted.get(predicted, 0.0)
            if manual_total > 0.0:
                transferred = 0.0
                for corrected in labels_in_order:
                    if corrected == predicted:
                        continue
                    pair_weight = manual_pair_by_predicted_corrected.get((predicted, corrected), 0.0)
                    if pair_weight <= 0.0:
                        continue
                    probability = pair_weight / manual_total
                    delta = max_transferable * probability
                    if delta <= 0.0:
                        continue
                    adjustments[corrected] += delta
                    transferred += delta
                adjustments[predicted] -= transferred
                continue

            # Phase 2: video consensus applies only for predicted labels with no owner corrections,
            # strictly bounded by video_consensus_max_shift_scale of the existing caps.
            video_total = video_total_by_predicted.get(predicted, 0.0)
            if video_total <= 0.0:
                continue
            video_transferable = max_transferable * self.video_consensus_max_shift_scale
            if video_transferable <= 0.0:
                continue

            transferred = 0.0
            for corrected in labels_in_order:
                if corrected == predicted:
                    continue
                pair_weight = video_pair_by_predicted_corrected.get((predicted, corrected), 0.0)
                if pair_weight <= 0.0:
                    continue
                probability = pair_weight / video_total
                delta = video_transferable * probability
                if delta <= 0.0:
                    continue
                adjustments[corrected] += delta
                transferred += delta

            adjustments[predicted] -= transferred

        for row in reranked:
            label = str(row.get("label", "")).strip()
            if not label:
                continue
            adjusted = float(row.get("score") or 0.0) + adjustments.get(label, 0.0)
            row["score"] = max(0.0, min(1.0, adjusted))

        reranked.sort(
            key=lambda row: (
                -float(row.get("score") or 0.0),
                label_order.get(str(row.get("label", "")), 10_000),
            )
        )
        return reranked

    @staticmethod
    def _eligible_feedback_where_sql(*, has_detections_table: bool) -> str:
        """Exclude video_consensus rows superseded by an owner-confirmed, hidden, or held detection, or a manual_tag row."""
        clauses = [
            """NOT (
                cf.source = 'video_consensus'
                AND cf.frigate_event IS NOT NULL
                AND EXISTS (
                    SELECT 1 FROM classification_feedback mf
                    WHERE mf.frigate_event = cf.frigate_event
                      AND mf.source = 'manual_tag'
                )
            )"""
        ]
        if has_detections_table:
            clauses.append(
                """NOT (
                    cf.source = 'video_consensus'
                    AND cf.frigate_event IS NOT NULL
                    AND EXISTS (
                        SELECT 1 FROM detections d
                        WHERE d.frigate_event = cf.frigate_event
                          AND (
                              COALESCE(d.manual_tagged, 0) = 1
                              OR COALESCE(d.is_hidden, 0) = 1
                              OR COALESCE(d.held_for_review, 0) = 1
                          )
                    )
                )"""
            )
        return " AND ".join(clauses)

    async def _load_feedback_rows(
        self,
        *,
        camera_name: str,
        model_id: str,
        labels: list[str],
        allowed_sources: tuple[str, ...] | None = None,
    ) -> tuple[float, list[dict]]:
        normalized_labels = sorted({str(label).strip() for label in labels if str(label).strip()})
        if not normalized_labels:
            return 0.0, []
        if allowed_sources is not None and not allowed_sources:
            return 0.0, []

        async with get_db() as db:
            async with db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name = 'classification_feedback' LIMIT 1"
            ) as cursor:
                table_exists = await cursor.fetchone()
            if not table_exists:
                return 0.0, []

            async with db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name = 'detections' LIMIT 1"
            ) as cursor:
                has_detections = (await cursor.fetchone()) is not None

            eligible_sql = self._eligible_feedback_where_sql(has_detections_table=has_detections)
            source_filter_sql = ""
            source_params: list[object] = []
            if allowed_sources is not None:
                source_placeholders = ",".join(["?"] * len(allowed_sources))
                source_filter_sql = (
                    f" AND COALESCE(NULLIF(TRIM(cf.source), ''), 'manual_tag') IN ({source_placeholders})"
                )
                source_params.extend(allowed_sources)

            async with db.execute(
                f"""
                SELECT COALESCE(SUM(
                    CASE
                        WHEN COALESCE(NULLIF(TRIM(cf.source), ''), 'manual_tag') = 'video_consensus' THEN ?
                        WHEN COALESCE(NULLIF(TRIM(cf.source), ''), 'manual_tag') = 'manual_tag' THEN ?
                        ELSE 0.0
                    END
                ), 0.0)
                FROM classification_feedback cf
                WHERE cf.camera_name = ?
                  AND cf.model_id = ?
                  AND {eligible_sql}
                  {source_filter_sql}
                """,
                [
                    self.video_consensus_weight,
                    MANUAL_TAG_FEEDBACK_WEIGHT,
                    camera_name,
                    model_id,
                    *source_params,
                ],
            ) as cursor:
                count_row = await cursor.fetchone()
            effective_feedback_count = float(count_row[0]) if count_row and count_row[0] is not None else 0.0
            if effective_feedback_count + 1e-9 < self.min_feedback_tags:
                return effective_feedback_count, []

            placeholders = ",".join(["?"] * len(normalized_labels))
            sources_to_fetch = (
                tuple(allowed_sources)
                if allowed_sources is not None
                else (FEEDBACK_SOURCE_MANUAL_TAG, FEEDBACK_SOURCE_VIDEO_CONSENSUS)
            )
            # Load each source with its own row budget so high video_consensus
            # volume can never evict older owner manual_tag corrections.
            rows: list[tuple] = []
            for source_name in sources_to_fetch:
                query = f"""
                    SELECT cf.created_at, cf.predicted_label, cf.corrected_label, cf.source, cf.frigate_event
                    FROM classification_feedback cf
                    WHERE cf.camera_name = ?
                      AND cf.model_id = ?
                      AND cf.predicted_label IN ({placeholders})
                      AND {eligible_sql}
                      AND COALESCE(NULLIF(TRIM(cf.source), ''), 'manual_tag') = ?
                    ORDER BY cf.created_at DESC
                    LIMIT ?
                """
                params: list[object] = [
                    camera_name,
                    model_id,
                    *normalized_labels,
                    source_name,
                    self.max_feedback_rows,
                ]
                async with db.execute(query, params) as cursor:
                    rows.extend(await cursor.fetchall())

        feedback_rows = [
            {
                "created_at": row[0],
                "predicted_label": row[1],
                "corrected_label": row[2],
                "source": row[3],
                "frigate_event": row[4],
            }
            for row in rows
        ]
        return effective_feedback_count, feedback_rows

    async def get_status_summary(self) -> dict:
        summary = {
            "personalization_min_feedback_tags": self.min_feedback_tags,
            "personalization_feedback_rows": 0,
            "personalization_manual_feedback_rows": 0,
            "personalization_video_feedback_rows": 0,
            "personalization_video_feedback_weight": self.video_consensus_weight,
            "personalization_active_camera_models": 0,
        }

        async with get_db() as db:
            async with db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name = 'classification_feedback' LIMIT 1"
            ) as cursor:
                table_exists = await cursor.fetchone()
            if not table_exists:
                return summary

            async with db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name = 'detections' LIMIT 1"
            ) as cursor:
                has_detections = (await cursor.fetchone()) is not None

            eligible_sql = self._eligible_feedback_where_sql(has_detections_table=has_detections)

            async with db.execute(
                f"""
                SELECT COALESCE(NULLIF(TRIM(cf.source), ''), 'manual_tag') AS normalized_source,
                       COUNT(*)
                FROM classification_feedback cf
                WHERE {eligible_sql}
                GROUP BY normalized_source
                """
            ) as cursor:
                source_rows = await cursor.fetchall()

            manual_count = 0
            video_count = 0
            for raw_source, count in source_rows:
                normalized = normalize_feedback_source(raw_source)
                count_int = int(count or 0)
                if normalized == FEEDBACK_SOURCE_MANUAL_TAG:
                    manual_count += count_int
                elif normalized == FEEDBACK_SOURCE_VIDEO_CONSENSUS:
                    video_count += count_int

            summary["personalization_manual_feedback_rows"] = manual_count
            summary["personalization_video_feedback_rows"] = video_count
            summary["personalization_feedback_rows"] = manual_count + video_count

            async with db.execute(
                f"""
                SELECT COUNT(*)
                FROM (
                    SELECT cf.camera_name, cf.model_id
                    FROM classification_feedback cf
                    WHERE {eligible_sql}
                    GROUP BY cf.camera_name, cf.model_id
                    HAVING SUM(
                        CASE
                            WHEN COALESCE(NULLIF(TRIM(cf.source), ''), 'manual_tag') = 'video_consensus' THEN ?
                            WHEN COALESCE(NULLIF(TRIM(cf.source), ''), 'manual_tag') = 'manual_tag' THEN ?
                            ELSE 0.0
                        END
                    ) + 1e-9 >= ?
                )
                """,
                (self.video_consensus_weight, MANUAL_TAG_FEEDBACK_WEIGHT, self.min_feedback_tags),
            ) as cursor:
                active_row = await cursor.fetchone()
            summary["personalization_active_camera_models"] = (
                int(active_row[0]) if active_row and active_row[0] is not None else 0
            )

        return summary

    @staticmethod
    def _parse_created_at(value, fallback_now: datetime) -> datetime:
        if isinstance(value, datetime):
            dt = value
        elif isinstance(value, str):
            text = value.strip()
            if text.endswith("Z"):
                text = text[:-1] + "+00:00"
            try:
                dt = datetime.fromisoformat(text)
            except ValueError:
                dt = fallback_now
        else:
            dt = fallback_now

        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)


personalization_service = PersonalizationService()
